"""Read-only access to Tuya Local's installed manifest and entry data."""

from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import IntegrationNotFound, async_get_integration

from ..const import UPSTREAM_DOMAIN
from ..low_power.transport import TINYTUYA_VERSION, is_supported

SUPPORTED_UPSTREAM_VERSION = "2026.11.2"
SUPPORTED_UPSTREAM_COMMIT = "9f3493f0a76384c6d2b1297bab41ac5c8cb550b8"
TINYTUYA_REQUIREMENT = f"tinytuya=={TINYTUYA_VERSION}"


async def async_incompatibility(hass: HomeAssistant) -> str | None:
    """Allow standalone use and reject unvalidated coexistence contracts."""
    if not is_supported():
        return "incompatible_transport"
    try:
        upstream = await async_get_integration(hass, UPSTREAM_DOMAIN)
    except IntegrationNotFound:
        return (
            "unknown"
            if hass.config_entries.async_entries(UPSTREAM_DOMAIN, include_ignore=False)
            else None
        )
    if upstream.version != SUPPORTED_UPSTREAM_VERSION:
        return "unvalidated_version"
    if TINYTUYA_REQUIREMENT not in upstream.requirements:
        return "incompatible_transport"
    return None


def _entry_data(entry: ConfigEntry) -> dict[str, Any]:
    return {**entry.data, **entry.options}


@callback
def importable_entries(hass: HomeAssistant) -> dict[str, ConfigEntry]:
    """List disabled, fully unloaded standalone upstream entries."""
    return {
        entry.entry_id: entry
        for entry in hass.config_entries.async_entries(
            UPSTREAM_DOMAIN, include_ignore=False
        )
        if entry.disabled_by is not None
        and entry.state is ConfigEntryState.NOT_LOADED
        and _entry_data(entry).get("device_id")
        and not _entry_data(entry).get("device_cid")
    }


def import_seed(entry: ConfigEntry) -> dict[str, Any]:
    """Snapshot connection fields without mutating or probing upstream."""
    data = _entry_data(entry)
    protocol = str(data.get("protocol_version", ""))
    return {
        "name": entry.title,
        "device_id": data.get("device_id"),
        "host": data.get("host"),
        "local_key": data.get("local_key"),
        "protocol": protocol,
    }


@dataclass(frozen=True, slots=True)
class Ownership:
    """Result of inspecting active upstream config entries."""

    conflict: bool
    reason: str | None = None


@callback
def ownership(hass: HomeAssistant, device_id: str) -> Ownership:
    """Reserve configured IDs, including gateways used by upstream subdevices."""
    for entry in hass.config_entries.async_entries(
        UPSTREAM_DOMAIN, include_ignore=False
    ):
        if entry.disabled_by is not None and entry.state is ConfigEntryState.NOT_LOADED:
            continue
        data = _entry_data(entry)
        known_id = data.get("device_id")
        if device_id != known_id and device_id != entry.unique_id:
            if not isinstance(known_id, str) or not known_id:
                return Ownership(True, "unrecognized_upstream_entry")
            continue
        return Ownership(True, "active_upstream_entry")
    return Ownership(False)
