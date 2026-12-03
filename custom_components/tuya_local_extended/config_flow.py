"""GUI setup, offline confirmation, connection test and reconfiguration."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping as MappingABC
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any

import probatio as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from . import ENTRY_MINOR_VERSION, ENTRY_VERSION, runtime_for
from .cloud_setup import CloudDevice, SmartLifeError, SmartLifeSetup
from .compat import async_incompatibility, import_seed, importable_entries, ownership
from .const import (
    DEFAULT_CONNECTION_TIMEOUT,
    DEFAULT_RECONNECT_MAX,
    DEFAULT_RECONNECT_MIN,
    DEFAULT_SLEEP_TIMEOUT,
    DOMAIN,
    DPS_CAPTURE_SECONDS,
    MAX_SLEEP_TIMEOUT,
    MIN_RECONNECT_INTERVAL,
    MIN_SLEEP_TIMEOUT,
    PROTOCOLS,
)
from .dps_prompt import DpsValue, mapping_prompt, sanitize_datapoints
from .manager import CaptureResult, InitialReport
from .models import Kind, Settings, ValidationError
from .profiles.loader import Profile, load_profiles

_PASSWORD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)
_DEFAULTS = {
    "enabled": True,
    "sleep_timeout": DEFAULT_SLEEP_TIMEOUT,
    "connection_timeout": DEFAULT_CONNECTION_TIMEOUT,
    "reconnect_min_interval": DEFAULT_RECONNECT_MIN,
    "reconnect_max_interval": DEFAULT_RECONNECT_MAX,
    "preserve_last_state": True,
    "restore_last_state": True,
    "wake_on_discovery": True,
    "allow_offline_setup": True,
}
_TYPES = {
    "connection_timeout": vol.All(vol.Coerce(float), vol.Range(min=0.5, max=10)),
    "sleep_timeout": vol.All(
        int, vol.Range(min=MIN_SLEEP_TIMEOUT, max=MAX_SLEEP_TIMEOUT)
    ),
    "reconnect_min_interval": vol.All(
        int, vol.Range(min=MIN_RECONNECT_INTERVAL, max=600)
    ),
    "reconnect_max_interval": vol.All(
        int, vol.Range(min=MIN_RECONNECT_INTERVAL, max=3600)
    ),
}


def _connection_schema(
    values: MappingABC[str, Any], *, saved: bool, immutable: bool
) -> vol.Schema:
    fields = {
        vol.Required("name"): str,
        vol.Required("host"): str,
        vol.Required("protocol", default="3.3"): vol.In(PROTOCOLS),
        vol.Optional("product_id"): str,
    }
    if not immutable:
        fields[vol.Required("device_id")] = str
    key = vol.Optional if saved else vol.Required
    public_values = {
        field: value
        for field, value in values.items()
        if field != "local_key"
        and value is not None
        and (field != "protocol" or value in PROTOCOLS)
    }
    return vol.Schema(
        {
            **{
                type(marker)(
                    marker.schema,
                    description={"suggested_value": public_values[marker.schema]},
                )
                if marker.schema in public_values
                else marker: validator
                for marker, validator in fields.items()
            },
            key("local_key"): _PASSWORD,
        }
    )


def _settings_schema(values: MappingABC[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(key, default=values.get(key, default)): _TYPES.get(key, bool)
            for key, default in _DEFAULTS.items()
        }
    )


def _matches_role_type(kind: Kind, value: DpsValue) -> bool:
    if kind is Kind.LOW_BATTERY:
        return type(value) is bool
    if kind is Kind.BATTERY_STATUS:
        return isinstance(value, str) and value != "[redacted]"
    return type(value) in (int, float)


def _datapoint_selector(
    kind: Kind, captured: dict[str, DpsValue]
) -> type[str] | selector.SelectSelector:
    choices = [
        selector.SelectOptionDict(value=dp, label=f"DP {dp} — {value}")
        for dp, value in sorted(captured.items(), key=lambda item: int(item[0]))
        if _matches_role_type(kind, value)
    ]
    if not choices:
        return str
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=choices,
            mode=selector.SelectSelectorMode.DROPDOWN,
            custom_value=True,
        )
    )


def _mapping_schema(
    values: dict[str, dict], captured: dict[str, DpsValue]
) -> vol.Schema:
    fields: dict[vol.Marker, Any] = {}
    for kind in Kind:
        existing = values.get(kind, {})
        fields[
            vol.Optional(
                kind.value, description={"suggested_value": existing.get("dp", "")}
            )
        ] = _datapoint_selector(kind, captured)
        if kind in (Kind.TEMPERATURE, Kind.HUMIDITY, Kind.BATTERY):
            fields[
                vol.Required(f"{kind}_scale", default=existing.get("scale", 1.0))
            ] = vol.Coerce(float)
    fields[
        vol.Required(
            "temperature_unit", default=values.get("temperature", {}).get("unit", "°C")
        )
    ] = vol.In(("°C", "°F"))
    fields[
        vol.Required(
            "battery_choices",
            default=",".join(
                values.get("battery_status", {}).get(
                    "choices", ["low", "middle", "high"]
                )
            ),
        )
    ] = str
    return vol.Schema(fields)


def _manual_mappings(user_input: dict[str, Any]) -> dict[str, dict]:
    mappings: dict[str, dict] = {}
    for kind in Kind:
        if not (dp := user_input.get(kind.value, "").strip()):
            continue
        data: dict[str, Any] = {"dp": dp}
        if kind in (Kind.TEMPERATURE, Kind.HUMIDITY, Kind.BATTERY):
            data["scale"] = user_input[f"{kind}_scale"]
        if kind is Kind.TEMPERATURE:
            data["unit"] = user_input["temperature_unit"]
        elif kind is Kind.BATTERY_STATUS:
            data["choices"] = [
                choice.strip() for choice in user_input["battery_choices"].split(",")
            ]
        mappings[kind] = data
    return mappings


class ExtendedFlow(ConfigFlow, domain=DOMAIN):
    """Register manually or transfer ownership from a disabled upstream entry."""

    VERSION = ENTRY_VERSION
    MINOR_VERSION = ENTRY_MINOR_VERSION

    def __init__(self) -> None:
        self._draft: dict[str, Any] = {}
        self._profiles: dict[str, Profile] = {}
        self._profile_errors: tuple[str, ...] = ()
        self._profiles_loaded = False
        self._origin: str | None = None
        self._reconfigure: ConfigEntry | None = None
        self._connection_result = "untested"
        self._suggestions: tuple[str, ...] = ()
        self._initial_report: InitialReport | None = None
        self._smartlife = SmartLifeSetup()
        self._smartlife_challenge: tuple[str, str] | None = None
        self._cloud_devices: dict[str, CloudDevice] = {}
        self._cloud_selected = False
        self._capture_task: asyncio.Task[CaptureResult] | None = None
        self._captured: dict[str, DpsValue] = {}
        self._capture_report: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how to register a low-power device."""
        if await async_incompatibility(self.hass):
            return self.async_abort(reason="upstream_compatibility")
        return self.async_show_menu(
            step_id="user",
            menu_options=["smartlife", "add_sleeping", "extend_existing"],
        )

    def _smartlife_form(self, error: str | None = None) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="smartlife",
            data_schema=vol.Schema({vol.Required("user_code"): _PASSWORD}),
            errors={"base": error} if error else {},
        )

    async def async_step_smartlife(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start a one-time Smart Life authorization."""
        if user_input is None:
            return self._smartlife_form()
        user_code = user_input["user_code"].strip()
        try:
            token = await self.hass.async_add_executor_job(
                self._smartlife.request_code, user_code
            )
        except SmartLifeError as error:
            return self._smartlife_form(str(error))
        self._smartlife_challenge = user_code, token
        return await self.async_step_smartlife_scan()

    async def async_step_smartlife_scan(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Exchange QR authorization and discard the challenge after use."""
        challenge = self._smartlife_challenge
        if challenge is None:
            return self._smartlife_form()
        if user_input is None:
            return self.async_show_form(
                step_id="smartlife_scan",
                data_schema=vol.Schema(
                    {
                        vol.Optional("qr_code"): selector.QrCodeSelector(
                            selector.QrCodeSelectorConfig(
                                data=f"tuyaSmart--qrLogin?token={challenge[1]}",
                                scale=5,
                                error_correction_level=selector.QrErrorCorrectionLevel.QUARTILE,
                            )
                        )
                    }
                ),
            )
        self._smartlife_challenge = None
        try:
            devices = await self.hass.async_add_executor_job(
                self._smartlife.devices, *challenge
            )
        except SmartLifeError as error:
            return self._smartlife_form(str(error))
        if not devices:
            return self.async_abort(reason="cloud_no_devices")
        self._cloud_devices = {device.device_id: device for device in devices}
        return await self.async_step_smartlife_device()

    async def async_step_smartlife_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Copy only the chosen device's local credentials into the draft."""
        if user_input is not None:
            device = self._cloud_devices[user_input["cloud_device"]]
            self._cloud_devices.clear()
            self._cloud_selected = True
            self._draft = {
                "name": device.name,
                "device_id": device.device_id,
                "local_key": device.local_key,
                "product_id": device.product_id,
            }
            return await self.async_step_connection()
        return self.async_show_form(
            step_id="smartlife_device",
            data_schema=vol.Schema(
                {
                    vol.Required("cloud_device"): vol.In(
                        {
                            device_id: f"{device.name} ({device_id[-8:]})"
                            for device_id, device in self._cloud_devices.items()
                        }
                    )
                }
            ),
        )

    async def async_step_add_sleeping(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start manual connection entry."""
        return await self.async_step_connection(user_input)

    async def async_step_extend_existing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Import settings only after an upstream entry is unloaded."""
        entries = importable_entries(self.hass)
        if not entries:
            return self.async_abort(reason="no_importable_entries")
        if user_input is not None:
            self._origin = user_input["upstream_entry"]
            if self._origin not in entries:
                return self.async_abort(reason="ownership_conflict")
            self._draft = import_seed(entries[self._origin])
            return await self.async_step_connection()
        options = {entry_id: entry.title for entry_id, entry in entries.items()}
        return self.async_show_form(
            step_id="extend_existing",
            data_schema=vol.Schema({vol.Required("upstream_entry"): vol.In(options)}),
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit connection parameters and mappings while keeping the entry ID."""
        self._reconfigure = self._get_reconfigure_entry()
        self._draft = {"name": self._reconfigure.title, **self._reconfigure.data}
        manager = getattr(self._reconfigure, "runtime_data", None)
        if manager is not None:
            self._suggestions = manager.profile_suggestions
        return await self.async_step_connection(user_input)

    async def async_step_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate connection details without starting a socket."""
        errors = {}
        if user_input is not None:
            proposed = {**self._draft, **user_input}
            if not user_input.get("local_key") and "local_key" in self._draft:
                proposed["local_key"] = self._draft["local_key"]
            proposed["product_id"] = proposed.get("product_id") or None
            name = proposed["name"].strip()
            try:
                if not 1 <= len(name) <= 100:
                    raise ValidationError("invalid_name")
                Settings.from_dict(
                    {
                        **proposed,
                        "mappings": {"temperature": {"dp": 1}}
                        if not proposed.get("mappings")
                        else proposed["mappings"],
                    }
                )
            except ValidationError as error:
                errors["base"] = str(error)
            else:
                self._draft = {**proposed, "name": name}
                self._captured.clear()
                self._capture_report.clear()
                if self._reconfigure is None:
                    self._suggestions = ()
                    await self.async_set_unique_id(proposed["device_id"])
                    self._abort_if_unique_id_configured()
                    if ownership(self.hass, proposed["device_id"]).conflict:
                        return self.async_abort(reason="ownership_conflict")
                return await self.async_step_profile()
        return self.async_show_form(
            step_id="connection",
            data_schema=_connection_schema(
                self._draft,
                saved=bool(self._draft.get("local_key")),
                immutable=(
                    self._reconfigure is not None
                    or self._origin is not None
                    or self._cloud_selected
                ),
            ),
            description_placeholders={
                "cloud_note": (
                    "The Device ID and local key were supplied by Smart Life. "
                    "Enter the device's local address and choose its protocol."
                    if self._cloud_selected
                    else ""
                )
            },
            errors=errors,
        )

    async def async_step_profile(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose a profile explicitly, or configure individual datapoints."""
        if not self._profiles_loaded:
            folder = Path(self.hass.config.path(DOMAIN, "devices"))
            (
                self._profiles,
                self._profile_errors,
            ) = await self.hass.async_add_executor_job(load_profiles, folder)
            self._profiles_loaded = True
        choices = {"manual": "Manual DPS mapping"}
        if self._reconfigure is not None:
            choices["keep"] = "Keep the saved mapping"
        else:
            choices["_capture"] = "Read datapoints from device"
        product = self._draft.get("product_id")
        for profile_id, profile in self._profiles.items():
            if not product or not profile.products or product in profile.products:
                choices[profile_id] = (
                    f"{profile.name} (suggested mapping)"
                    if profile_id in self._suggestions
                    else profile.name
                )
        if user_input is not None:
            choice = user_input["profile_id"]
            if choice == "manual":
                self._draft["profile_id"] = "manual"
                return await self.async_step_mapping()
            if choice == "_capture":
                return await self.async_step_dps_capture()
            if choice != "keep":
                profile = self._profiles[choice]
                self._draft["profile_id"] = profile.id
                self._draft["mappings"] = {
                    m.kind: m.as_dict() for m in profile.mappings
                }
            return await self._mapping_ready()
        suggested = [
            profile_id for profile_id in self._suggestions if profile_id in choices
        ]
        default = "keep" if "keep" in choices else "manual"
        if (
            default == "manual"
            and not self._draft.get("mappings")
            and len(suggested) == 1
        ):
            default = suggested[0]
        return self.async_show_form(
            step_id="profile",
            data_schema=vol.Schema(
                {vol.Required("profile_id", default=default): vol.In(choices)}
            ),
            description_placeholders={
                "profile_errors": ", ".join(self._profile_errors[:5]) or "None",
                "profile_suggestions": ", ".join(
                    self._profiles[profile_id].name for profile_id in suggested
                )
                or "None",
            },
        )

    async def async_step_dps_capture(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show progress while probing the device during a wake window."""
        if self._capture_task is None:
            if not self._still_owns():
                return self.async_abort(reason="ownership_conflict")
            settings = Settings.from_dict(
                {
                    **self._draft,
                    "mappings": self._draft.get("mappings")
                    or {"temperature": {"dp": 1}},
                }
            )
            self._capture_task = self.hass.async_create_task(
                runtime_for(self.hass).capture(settings),
                f"{DOMAIN} capture datapoints",
                eager_start=False,
            )
        if not self._capture_task.done():
            return self.async_show_progress(
                step_id="dps_capture",
                progress_action="dps_wait",
                description_placeholders={"seconds": str(DPS_CAPTURE_SECONDS)},
                progress_task=self._capture_task,
            )
        capture = self._capture_task.result()
        self._capture_task = None
        self._set_capture_report(capture)
        return self.async_show_progress_done(next_step_id="dps_result")

    def _set_capture_report(self, capture: CaptureResult) -> None:
        result = capture.result
        protocol = self._draft["protocol"]
        verified = bool(result and result.authenticated and result.protocol == protocol)
        self._captured = {}
        self._suggestions = ()
        error: str | None = (result.error or "no_dps") if result else "device_busy"
        if result is not None and verified:
            self._captured = sanitize_datapoints(
                result.values,
                secrets=tuple(
                    self._draft.get(field) or ""
                    for field in (
                        "device_id",
                        "host",
                        "local_key",
                        "name",
                        "product_id",
                    )
                ),
            )
            if self._captured:
                error = None
                self._suggestions = tuple(
                    profile.id
                    for profile in self._profiles.values()
                    if profile.suggests(self._draft.get("product_id"), result.values)
                )
        self._capture_report = {
            "locally_verified": verified,
            "protocol": protocol if verified else None,
            "error": error,
            "datapoints": self._captured,
            "transport": {"attempted_protocol": protocol, "attempts": capture.attempts},
        }

    async def async_step_dps_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a sanitized local result and a copyable mapping prompt."""
        if not self._still_owns():
            return self.async_abort(reason="ownership_conflict")
        if user_input is not None:
            action = user_input["action"]
            if action == "retry":
                return await self.async_step_dps_capture()
            if action == "profile":
                return await self.async_step_profile()
            if action == "connection":
                return await self.async_step_connection()
            self._draft["profile_id"] = "manual"
            return await self.async_step_mapping()

        fields: dict[vol.Marker, Any] = {}
        if self._captured:
            fields[
                vol.Optional(
                    "mapping_prompt",
                    default=mapping_prompt(self._draft["protocol"], self._captured),
                )
            ] = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
        fields[
            vol.Required(
                "action", default="profile" if self._suggestions else "mapping"
            )
        ] = vol.In(
            {
                "mapping": "Continue to manual mapping",
                "retry": "Read the device again",
                "profile": "Review suggested profiles"
                if self._suggestions
                else "Return to profile selection",
                "connection": "Edit connection details",
            }
        )
        error = self._capture_report.get("error")
        return self.async_show_form(
            step_id="dps_result",
            data_schema=vol.Schema(fields),
            description_placeholders={
                "status": "Received verified datapoints."
                if self._captured
                else "No shareable datapoints received.",
                "datapoints": json.dumps(self._capture_report, indent=2),
            },
            errors={"base": error} if error else {},
        )

    async def async_step_mapping(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect a manual mapping with no guessed DPS IDs."""
        errors = {}
        values = self._draft.get("mappings", {})
        if user_input is not None:
            values = _manual_mappings(user_input)
            try:
                Settings.from_dict({**self._draft, "mappings": values})
            except ValidationError as error:
                errors["base"] = str(error)
            else:
                self._draft["mappings"] = values
                return await self._mapping_ready()
        return self.async_show_form(
            step_id="mapping",
            data_schema=_mapping_schema(values, self._captured),
            errors=errors,
        )

    async def _mapping_ready(self) -> ConfigFlowResult:
        if self._reconfigure is not None:
            name, data = self._entry_payload()
            return self.async_update_reload_and_abort(
                self._reconfigure, data=data, title=name
            )
        return await self.async_step_sleep_settings()

    async def async_step_sleep_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure cache lifetime and retry policy."""
        errors = {}
        if user_input is not None:
            try:
                Settings.from_dict({**self._draft, **user_input})
            except ValidationError as error:
                errors["base"] = str(error)
            else:
                self._draft.update(user_input)
                return await self.async_step_verification()
        return self.async_show_form(
            step_id="sleep_settings",
            data_schema=_settings_schema(user_input or self._draft),
            errors=errors,
        )

    async def async_step_verification(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer a local test and the explicitly enabled offline path."""
        choices = ["test_connection"]
        if self._draft["allow_offline_setup"]:
            choices.append("save_offline")
        return self.async_show_menu(step_id="verification", menu_options=choices)

    def _still_owns(self) -> bool:
        if self._origin is not None and self._origin not in importable_entries(
            self.hass
        ):
            return False
        return not ownership(self.hass, self._draft["device_id"]).conflict

    async def async_step_test_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Test a device once, with a bounded authenticated local query."""
        if not self._still_owns():
            return self.async_abort(reason="ownership_conflict")
        settings = Settings.from_dict(self._draft)
        result = await runtime_for(self.hass).test(settings)
        self._initial_report = None
        if not self._still_owns():
            return self.async_abort(reason="ownership_conflict")
        if result is None:
            self._connection_result = "device_busy"
        elif result.authenticated and result.values:
            self._suggestions = tuple(
                profile.id
                for profile in self._profiles.values()
                if profile.suggests(settings.product_id, result.values)
            )
            verified = all(
                m.decode(result.values.get(m.dp)) is not None for m in settings.mappings
            )
            self._connection_result = "success" if verified else "profile_mismatch"
            if verified:
                self._initial_report = InitialReport(
                    settings, result, datetime.now(UTC), self.hass.loop.time()
                )
        else:
            self._connection_result = result.error.value if result.error else "no_dps"
        return await self.async_step_confirm()

    async def async_step_save_offline(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow explicit registration without any network activity."""
        if not self._draft["allow_offline_setup"]:
            return await self.async_step_verification()
        self._connection_result = "untested"
        return await self.async_step_confirm(user_input)

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the exact connection outcome before registration."""
        allow_save = self._connection_result == "success" or (
            self._draft["allow_offline_setup"]
            and self._connection_result
            in {"untested", "timeout", "unreachable", "no_dps"}
        )
        if user_input is not None:
            action = user_input["action"]
            if action == "save" and allow_save:
                if not self._still_owns():
                    return self.async_abort(reason="ownership_conflict")
                self._abort_if_unique_id_configured()
                name, data = self._entry_payload()
                if (
                    self._connection_result == "success"
                    and self._initial_report is not None
                ):
                    if self.hass.loop.time() - self._initial_report.monotonic <= 60:
                        runtime_for(self.hass).remember(self._initial_report)
                return self.async_create_entry(title=name, data=data)
            if action == "profile":
                return await self.async_step_profile()
            if action == "connection":
                return await self.async_step_connection()
            return await self.async_step_verification()
        choices = {
            "retry": "Return to connection testing",
            "profile": "Change profile or DPS mapping",
            "connection": "Change connection settings",
        }
        if allow_save:
            choices["save"] = "Save device"
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({vol.Required("action"): vol.In(choices)}),
            description_placeholders={
                "suggestions": ", ".join(self._suggestions) or "None",
                "verification": (
                    "The local response supplied valid values for the selected mapping."
                    if self._connection_result == "success"
                    else "The selected mapping is unverified."
                ),
            },
            errors={"base": self._connection_result}
            if self._connection_result not in ("success", "untested")
            else {},
            last_step=allow_save,
        )

    def _entry_payload(self) -> tuple[str, dict[str, Any]]:
        data = {key: value for key, value in self._draft.items() if key != "name"}
        return self._draft["name"], data

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        """Return the options flow for an existing entry."""
        return ExtendedOptionsFlow()


class ExtendedOptionsFlow(OptionsFlowWithReload):
    """Edit per-device behavior without replacing entities."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate and apply runtime options."""
        values = {**self.config_entry.data, **self.config_entry.options}
        errors = {}
        if user_input is not None:
            values.update(user_input)
            try:
                Settings.from_dict(values)
            except ValidationError as error:
                errors["base"] = str(error)
            else:
                return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init", data_schema=_settings_schema(values), errors=errors
        )
