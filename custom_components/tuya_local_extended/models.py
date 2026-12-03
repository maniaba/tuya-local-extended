"""Validated connection settings and read-only measurement mappings."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from ipaddress import IPv4Address, ip_address
import re
from typing import Any, TypeGuard

from .const import (
    DEFAULT_CONNECTION_TIMEOUT,
    DEFAULT_RECONNECT_MAX,
    DEFAULT_RECONNECT_MIN,
    DEFAULT_SLEEP_TIMEOUT,
    MAX_SLEEP_TIMEOUT,
    MIN_RECONNECT_INTERVAL,
    MIN_SLEEP_TIMEOUT,
    PROTOCOLS,
)

_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_DPS = re.compile(r"[1-9][0-9]{0,2}")


class ValidationError(ValueError):
    """Carry a stable form error code without including user data."""


class Kind(StrEnum):
    """Supported read-only entity roles."""

    TEMPERATURE = "temperature"
    HUMIDITY = "humidity"
    BATTERY = "battery"
    BATTERY_STATUS = "battery_status"
    LOW_BATTERY = "low_battery"


Value = float | str | bool


def validate_host(host: object) -> str:
    """Accept a unicast IPv4 address or a DNS hostname."""
    if not isinstance(host, str):
        raise ValidationError("invalid_host")
    host = host.strip().lower()
    try:
        address = ip_address(host)
    except ValueError:
        if (
            len(host) > 253
            or not all(
                _LABEL.fullmatch(label) for label in host.removesuffix(".").split(".")
            )
            or all(part.isdecimal() for part in host.removesuffix(".").split("."))
        ):
            raise ValidationError("invalid_host") from None
        return host
    if (
        not isinstance(address, IPv4Address)
        or address.is_multicast
        or address.is_unspecified
        or int(address) == 0xFFFFFFFF
    ):
        raise ValidationError("invalid_host")
    return str(address)


def _is_numeric(value: object) -> TypeGuard[int | float]:
    return type(value) in (int, float)


def _number(value: object, low: float, high: float, error: str) -> float:
    if not _is_numeric(value) or not low <= value <= high:
        raise ValidationError(error)
    return float(value)


def _integer(value: object, low: int, high: int, error: str) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValidationError(error)
    return value


def _flag(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if type(value) is not bool:
        raise ValidationError("invalid_settings")
    return value


@dataclass(frozen=True, slots=True)
class Mapping:
    """A scaled, typed Tuya datapoint."""

    kind: Kind
    dp: str
    scale: float = 1.0
    unit: str | None = None
    choices: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, kind: str, data: dict[str, Any]) -> Mapping:
        """Validate a mapping shared by GUI and YAML profiles."""
        try:
            role = Kind(kind)
        except ValueError:
            raise ValidationError("invalid_mapping") from None
        if not isinstance(data, dict) or set(data) - {"dp", "scale", "unit", "choices"}:
            raise ValidationError("invalid_mapping")
        dp = data.get("dp")
        if (
            type(dp) not in (str, int)
            or not _DPS.fullmatch(str(dp))
            or int(str(dp)) > 255
        ):
            raise ValidationError("invalid_mapping")
        numeric = role in (Kind.TEMPERATURE, Kind.HUMIDITY, Kind.BATTERY)
        if not numeric and "scale" in data:
            raise ValidationError("invalid_mapping")
        if role != Kind.TEMPERATURE and "unit" in data:
            raise ValidationError("invalid_mapping")
        scale = _number(data.get("scale", 1), 0.000001, 1000000, "invalid_mapping")
        unit = data.get("unit", "°C") if role == Kind.TEMPERATURE else None
        if role == Kind.TEMPERATURE and unit not in ("°C", "°F"):
            raise ValidationError("invalid_mapping")
        choices = data.get("choices", [])
        if role == Kind.BATTERY_STATUS:
            if (
                not isinstance(choices, list)
                or not 1 <= len(choices) <= 20
                or any(
                    not isinstance(option, str) or not 1 <= len(option) <= 40
                    for option in choices
                )
                or len(set(choices)) != len(choices)
            ):
                raise ValidationError("invalid_mapping")
        elif "choices" in data:
            raise ValidationError("invalid_mapping")
        return cls(role, str(dp), scale, unit, tuple(choices))

    def as_dict(self) -> dict[str, Any]:
        """Serialize the user-confirmed mapping."""
        data: dict[str, Any] = {"dp": self.dp}
        if self.kind in (Kind.TEMPERATURE, Kind.HUMIDITY, Kind.BATTERY):
            data["scale"] = self.scale
        if self.unit is not None:
            data["unit"] = self.unit
        if self.choices:
            data["choices"] = list(self.choices)
        return data

    def decode(self, raw: object) -> Value | None:
        """Return a quality-checked measurement, or None for invalid data."""
        if self.kind == Kind.LOW_BATTERY:
            return raw if type(raw) is bool else None
        if self.kind == Kind.BATTERY_STATUS:
            return raw if isinstance(raw, str) and raw in self.choices else None
        if not _is_numeric(raw) or not -1e12 <= raw <= 1e12:
            return None
        value = round(raw * self.scale, 8)
        if self.kind in (Kind.HUMIDITY, Kind.BATTERY) and not 0 <= value <= 100:
            return None
        return value


def parse_mappings(data: object) -> tuple[Mapping, ...]:
    """Validate a nonempty collection with unique datapoint assignments."""
    if not isinstance(data, dict) or not 1 <= len(data) <= len(Kind):
        raise ValidationError("invalid_mapping")
    mappings = tuple(Mapping.from_dict(role, value) for role, value in data.items())
    if len({mapping.dp for mapping in mappings}) != len(mappings):
        raise ValidationError("invalid_mapping")
    return mappings


@dataclass(frozen=True, slots=True)
class Settings:
    """Effective settings for one config entry."""

    device_id: str
    host: str
    local_key: str = field(repr=False)
    protocol: str
    mappings: tuple[Mapping, ...]
    product_id: str | None = None
    enabled: bool = True
    sleep_timeout: int = DEFAULT_SLEEP_TIMEOUT
    connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT
    reconnect_min_interval: int = DEFAULT_RECONNECT_MIN
    reconnect_max_interval: int = DEFAULT_RECONNECT_MAX
    preserve_last_state: bool = True
    restore_last_state: bool = True
    wake_on_discovery: bool = True
    allow_offline_setup: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        """Validate user and restored configuration inputs."""
        device_id = data.get("device_id")
        if not isinstance(device_id, str) or not _ID.fullmatch(device_id):
            raise ValidationError("invalid_device_id")
        key = data.get("local_key")
        if not isinstance(key, str):
            raise ValidationError("invalid_key")
        try:
            valid_key = len(key.encode("latin-1")) == 16
        except UnicodeError:
            valid_key = False
        if not valid_key:
            raise ValidationError("invalid_key")
        protocol = data.get("protocol")
        if protocol not in PROTOCOLS:
            raise ValidationError("invalid_protocol")
        product_id = data.get("product_id") or None
        if product_id is not None and (
            not isinstance(product_id, str) or not _ID.fullmatch(product_id)
        ):
            raise ValidationError("invalid_product_id")
        minimum = _integer(
            data.get("reconnect_min_interval", DEFAULT_RECONNECT_MIN),
            MIN_RECONNECT_INTERVAL,
            600,
            "invalid_backoff",
        )
        maximum = _integer(
            data.get("reconnect_max_interval", DEFAULT_RECONNECT_MAX),
            minimum,
            3600,
            "invalid_backoff",
        )
        return cls(
            device_id=device_id,
            host=validate_host(data.get("host")),
            local_key=key,
            protocol=protocol,
            mappings=parse_mappings(data.get("mappings")),
            product_id=product_id,
            enabled=_flag(data, "enabled", True),
            sleep_timeout=_integer(
                data.get("sleep_timeout", DEFAULT_SLEEP_TIMEOUT),
                MIN_SLEEP_TIMEOUT,
                MAX_SLEEP_TIMEOUT,
                "invalid_timeout",
            ),
            connection_timeout=_number(
                data.get("connection_timeout", DEFAULT_CONNECTION_TIMEOUT),
                0.5,
                10,
                "invalid_connection_timeout",
            ),
            reconnect_min_interval=minimum,
            reconnect_max_interval=maximum,
            preserve_last_state=_flag(data, "preserve_last_state", True),
            restore_last_state=_flag(data, "restore_last_state", True),
            wake_on_discovery=_flag(data, "wake_on_discovery", True),
            allow_offline_setup=_flag(data, "allow_offline_setup", True),
        )


def is_finite_number(value: object) -> TypeGuard[int | float]:
    """Test persisted numeric fields without accepting bool or oversized ints."""
    return _is_numeric(value) and -1e18 <= value <= 1e18
