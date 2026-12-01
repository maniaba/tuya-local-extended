"""Per-measurement expiry and versioned cache serialization."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json

from ..models import (
    Kind,
    Mapping,
    Value,
    is_finite_number,
    validate_host,
    ValidationError,
)


def parse_timestamp(value: object, now: datetime) -> datetime | None:
    """Accept historical timezone-aware timestamps and reject future values."""
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is not None and timestamp <= now:
            return timestamp.astimezone(UTC)
    except ValueError, OverflowError:
        pass
    return None


def _fingerprint(mapping: Mapping) -> str:
    return hashlib.sha256(
        json.dumps(mapping.as_dict(), sort_keys=True).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class Reading:
    """A verified raw value and original timestamp with an in-process age."""

    raw: Value
    value: Value
    timestamp: datetime
    monotonic: float


class Cache:
    """Store independent expiry times for each mapped value."""

    def __init__(self, mappings: Iterable[Mapping]) -> None:
        self.mappings = {mapping.kind: mapping for mapping in mappings}
        self.readings: dict[Kind, Reading] = {}
        self.last_report: datetime | None = None
        self.last_contact: datetime | None = None
        self.host: str | None = None
        self.protocol: str | None = None

    def merge(self, values: dict[str, object], now: datetime, monotonic: float) -> bool:
        """Merge acceptable values from a verified response."""
        accepted = False
        for kind, mapping in self.mappings.items():
            raw = values.get(mapping.dp)
            value = mapping.decode(raw)
            if value is not None and isinstance(raw, (int, float, str)):
                self.readings[kind] = Reading(raw, value, now, monotonic)
                accepted = True
        if accepted:
            self.last_report = now
        return accepted

    def visible(self, now: float, timeout: int) -> dict[Kind, Value]:
        """Return only independently fresh measurements."""
        return {
            kind: reading.value
            for kind, reading in self.readings.items()
            if now < reading.monotonic + timeout
        }

    def next_expiry(self, now: float, timeout: int) -> float | None:
        """Return the next availability deadline, expressed in monotonic time."""
        return min(
            (
                r.monotonic + timeout
                for r in self.readings.values()
                if now < r.monotonic + timeout
            ),
            default=None,
        )

    def dump(self) -> dict:
        """Create a detached JSON-ready record with only mapped measurements."""
        return {
            "readings": {
                kind: {
                    "raw": reading.raw,
                    "time": reading.timestamp.isoformat(),
                    "mapping": _fingerprint(self.mappings[kind]),
                }
                for kind, reading in self.readings.items()
            },
            "last_report": self.last_report.isoformat() if self.last_report else None,
            "last_contact": self.last_contact.isoformat()
            if self.last_contact
            else None,
            "host": self.host,
            "protocol": self.protocol,
        }

    def restore(
        self, record: object, now: datetime, monotonic: float, protocol: str
    ) -> None:
        """Restore valid cache fields without changing their original age."""
        if not isinstance(record, dict):
            return
        readings = record.get("readings")
        if isinstance(readings, dict):
            for kind, mapping in self.mappings.items():
                item = readings.get(kind)
                if not isinstance(item, dict) or item.get("mapping") != _fingerprint(
                    mapping
                ):
                    continue
                raw = item.get("raw")
                if not isinstance(raw, (str, bool)) and not is_finite_number(raw):
                    continue
                value = mapping.decode(raw)
                stamp = parse_timestamp(item.get("time"), now)
                if value is not None and stamp is not None:
                    self.readings[kind] = Reading(
                        raw, value, stamp, monotonic - (now - stamp).total_seconds()
                    )
        self.last_report = max(
            (row.timestamp for row in self.readings.values()), default=None
        )
        self.last_contact = parse_timestamp(record.get("last_contact"), now)
        if self.last_contact is not None and record.get("protocol") == protocol:
            self.protocol = protocol
            try:
                self.host = validate_host(record.get("host"))
            except ValidationError:
                pass
