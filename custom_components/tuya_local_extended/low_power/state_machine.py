"""Connection and measurement state for a configured sleeping device."""

from datetime import datetime
from enum import StrEnum

from ..models import Settings, Value, Kind
from .cache import Cache


class State(StrEnum):
    """Diagnostic connection states."""

    WAITING_FOR_FIRST_REPORT = "waiting_for_first_report"
    CONNECTING = "connecting"
    AWAKE = "awake"
    SLEEPING = "sleeping"
    STALE = "stale"
    AUTHENTICATION_ERROR = "authentication_error"
    UNSUPPORTED_PROTOCOL = "unsupported_protocol"
    DISABLED = "disabled"
    OWNERSHIP_CONFLICT = "ownership_conflict"


_HARD_ERRORS = {
    "authentication": State.AUTHENTICATION_ERROR,
    "protocol": State.UNSUPPORTED_PROTOCOL,
    "key_or_protocol": State.UNSUPPORTED_PROTOCOL,
}


class DeviceState:
    """Track measurement freshness independently from transport events."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.cache = Cache(settings.mappings)
        self.state = (
            State.WAITING_FOR_FIRST_REPORT if settings.enabled else State.DISABLED
        )
        self.failures = 0
        self.last_error: str | None = None
        self.last_probe_reported = False

    def restore(self, record: object, now: datetime, monotonic: float) -> None:
        """Restore readings and derive the first connection state."""
        if self.settings.restore_last_state:
            self.cache.restore(record, now, monotonic, self.settings.protocol)
        if self.settings.enabled:
            self.state = self._idle_state(monotonic)

    def connecting(self) -> None:
        """Keep the first report distinct from ongoing retries."""
        if self.state is State.WAITING_FOR_FIRST_REPORT:
            self.state = State.CONNECTING

    def success(
        self,
        values: dict[str, object],
        protocol: str,
        host: str,
        now: datetime,
        monotonic: float,
    ) -> bool:
        """Record verified local contact and only mapped measurements."""
        self.cache.last_contact = now
        self.cache.protocol = protocol
        self.cache.host = host
        if not self.cache.merge(values, now, monotonic):
            self.state = self._idle_state(monotonic)
            self.failed("no_dps" if not values else "profile_mismatch", monotonic)
            return False
        self.failures = 0
        self.last_error = None
        self.last_probe_reported = True
        self.state = State.AWAKE
        return True

    def failed(self, category: str, monotonic: float) -> None:
        """Preserve cache history even when communication stops."""
        self.last_probe_reported = False
        self.failures = min(self.failures + 1, 1000000)
        if category in _HARD_ERRORS or self.state not in _HARD_ERRORS.values():
            self.last_error = category
            self.state = _HARD_ERRORS.get(category) or self._idle_state(monotonic)

    def resume(self, monotonic: float) -> None:
        """Resume after an ownership pause based on remaining cache age."""
        self.failures = 0
        self.last_error = None
        self.last_probe_reported = False
        self.state = self._idle_state(monotonic)

    def expire(self, monotonic: float) -> None:
        """Apply a scheduled expiry without making a network connection."""
        if self.state in (State.AWAKE, State.SLEEPING):
            if not self.cache.visible(monotonic, self.settings.sleep_timeout):
                self.state = State.STALE

    def visible(self, monotonic: float) -> dict[Kind, Value]:
        """Publish measurements only when allowed by freshness and policy."""
        if self.state in (
            State.DISABLED,
            State.OWNERSHIP_CONFLICT,
            State.AUTHENTICATION_ERROR,
        ):
            return {}
        # Protocol errors can be transient. Cached readings keep their own age.
        if not self.settings.preserve_last_state and not self.last_probe_reported:
            return {}
        return self.cache.visible(monotonic, self.settings.sleep_timeout)

    def _idle_state(self, monotonic: float) -> State:
        if self.cache.visible(monotonic, self.settings.sleep_timeout):
            return State.SLEEPING
        return State.STALE if self.cache.readings else State.WAITING_FOR_FIRST_REPORT
