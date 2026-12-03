"""Coordinate bounded probes, cache persistence, ownership and entity updates."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store

from .compat import ownership
from .const import (
    DOMAIN,
    DPS_CAPTURE_INTERVAL,
    DPS_CAPTURE_SECONDS,
    MAX_CONCURRENT_PROBES,
)
from .low_power.discovery import Discovery, WakeHint
from .low_power.reconnect import retry_delay
from .low_power.state_machine import DeviceState, State
from .low_power.transport import Error, ProbeResult, async_probe
from .models import Settings
from .profiles.loader import Profile

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
WAKE_WINDOW_SECONDS = 5.0
WAKE_RETRY_INTERVAL = 1.0
MAX_WAKE_ATTEMPTS = 3


@dataclass(frozen=True, slots=True)
class InitialReport:
    """A fresh setup test that can seed a matching new config entry."""

    settings: Settings
    result: ProbeResult
    time: datetime
    monotonic: float


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """The best result and number of probes from one setup wake window."""

    result: ProbeResult | None
    attempts: int


@dataclass(slots=True)
class _WakeWindow:
    """A short read budget opened by an unauthenticated discovery hint."""

    host: str
    expires: float
    attempts: int = 0


def cache_store(hass: HomeAssistant, entry_id: str) -> Store[dict]:
    """Use an HA config-entry identifier for a private, versioned store."""
    return Store(
        hass, STORE_VERSION, f"{DOMAIN}.{entry_id}", private=True, atomic_writes=True
    )


class Runtime:
    """Shared limits and passive hints for companion entries."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.devices: dict[str, Manager] = {}
        self.testing: set[str] = set()
        self.initial_reports: dict[str, tuple[InitialReport, asyncio.TimerHandle]] = {}
        self.slots = asyncio.Semaphore(MAX_CONCURRENT_PROBES)
        self.discovery: Discovery | None = None
        self.discovery_lock = asyncio.Lock()

    @callback
    def wake_hint(self, hint: WakeHint) -> None:
        """Route a discovery hint only to the registered ID."""
        if manager := self.devices.get(hint.device_id):
            manager.wake_hint(hint)

    async def sync_discovery(self) -> None:
        """Run one optional passive listener while any enabled entry needs it."""
        async with self.discovery_lock:
            wanted = any(
                manager.settings.enabled and manager.settings.wake_on_discovery
                for manager in self.devices.values()
            )
            if wanted and self.discovery is None:
                discovery = Discovery(self.wake_hint)
                try:
                    await discovery.async_start()
                except OSError:
                    discovery.close()
                    _LOGGER.debug(
                        "Passive discovery unavailable. Using timed reconnection"
                    )
                else:
                    self.discovery = discovery
            elif not wanted and self.discovery is not None:
                self.discovery.close()
                self.discovery = None

    @callback
    def refresh_ownership(self) -> None:
        """React synchronously when an upstream reservation changes."""
        for manager in self.devices.values():
            manager.refresh_ownership()

    @callback
    def remember(self, report: InitialReport) -> None:
        """Retain a short-lived setup report until entry initialization."""
        device_id = report.settings.device_id
        self.take_report(device_id)
        timer = self.hass.loop.call_later(60, self.take_report, device_id)
        self.initial_reports[device_id] = report, timer

    @callback
    def take_report(self, device_id: str) -> InitialReport | None:
        """Consume a pending reading and release the corresponding timer."""
        pending = self.initial_reports.pop(device_id, None)
        if pending:
            report, timer = pending
            timer.cancel()
            return report
        return None

    @callback
    def _reserve_setup(self, device_id: str) -> bool:
        if device_id in self.testing or device_id in self.devices:
            return False
        if ownership(self.hass, device_id).conflict:
            return False
        self.testing.add(device_id)
        return True

    async def _probe_setup_device(self, settings: Settings) -> ProbeResult | None:
        device_id = settings.device_id
        if ownership(self.hass, device_id).conflict:
            return None
        result = await async_probe(self.hass, settings, settings.host)
        return None if ownership(self.hass, device_id).conflict else result

    async def test(self, settings: Settings) -> ProbeResult | None:
        """Probe an unowned device once, without registering background work."""
        if not self._reserve_setup(settings.device_id):
            return None
        try:
            async with self.slots:
                return await self._probe_setup_device(settings)
        finally:
            self.testing.discard(settings.device_id)

    async def capture(self, settings: Settings) -> CaptureResult:
        """Try short read-only probes while an unowned device wakes."""
        if not self._reserve_setup(settings.device_id):
            return CaptureResult(None, 0)
        settings = replace(
            settings,
            connection_timeout=min(settings.connection_timeout, DPS_CAPTURE_INTERVAL),
        )
        loop = self.hass.loop
        deadline = loop.time() + DPS_CAPTURE_SECONDS
        attempts = 0
        best = ProbeResult(error=Error.TIMEOUT)
        try:
            async with asyncio.timeout_at(deadline):
                while loop.time() < deadline:
                    async with self.slots:
                        if loop.time() >= deadline:
                            break
                        started = loop.time()
                        attempts += 1
                        result = await self._probe_setup_device(settings)
                    if result is None:
                        return CaptureResult(None, attempts)
                    if result.authenticated and result.values:
                        return CaptureResult(result, attempts)
                    if result.error is Error.AUTHENTICATION:
                        return CaptureResult(result, attempts)
                    if (
                        result.authenticated
                        or (
                            not best.authenticated
                            and result.error not in (Error.TIMEOUT, Error.UNREACHABLE)
                        )
                        or best.error is Error.TIMEOUT
                    ):
                        best = result
                    await asyncio.sleep(
                        max(0, started + DPS_CAPTURE_INTERVAL - loop.time())
                    )
        except TimeoutError:
            pass
        finally:
            self.testing.discard(settings.device_id)
        return CaptureResult(best, attempts)


class Manager:
    """One scheduled connection and one independent expiry timer per device."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        runtime: Runtime,
        settings: Settings,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.runtime = runtime
        self.settings = settings
        self.status = DeviceState(settings)
        self.profiles: tuple[Profile, ...] = ()
        self.profile_suggestions: tuple[str, ...] = ()
        self.store = cache_store(hass, entry.entry_id)
        self.listeners: set[Callable[[], None]] = set()
        self.running = False
        self.conflict = False
        self.wake_hints = 0
        self.last_wake_hint: datetime | None = None
        self._revision = 0
        self._last_wake_hint = float("-inf")
        self._verified_host = settings.host
        self._wake_window: _WakeWindow | None = None
        self._retry: asyncio.TimerHandle | None = None
        self._expiry: asyncio.TimerHandle | None = None
        self._task: asyncio.Task[None] | None = None
        self._dirty = False
        self._published_state: State | None = None

    async def async_restore(self) -> None:
        """Load persisted values before forwarding entities."""
        if not self.settings.restore_last_state:
            return
        try:
            record = await self.store.async_load()
        except OSError, ValueError, NotImplementedError:
            _LOGGER.debug("Measurement store could not be restored")
            return
        self.status.restore(record, datetime.now(UTC), self.hass.loop.time())
        if (
            isinstance(record, dict)
            and record.get("configured_host") == self.settings.host
            and self.status.cache.host
        ):
            self._verified_host = self.status.cache.host

    @callback
    def seed(self, report: InitialReport) -> None:
        """Use the actual reading time of a successful setup query."""
        if (
            report.settings == self.settings
            and self.settings.enabled
            and report.result.protocol == self.settings.protocol
            and report.result.authenticated
            and not ownership(self.hass, self.settings.device_id).conflict
        ):
            self.status.success(
                report.result.values,
                self.settings.protocol,
                self.settings.host,
                report.time,
                report.monotonic,
            )
            self._persist()

    @callback
    def start(self) -> None:
        """Start scheduling after platforms subscribe."""
        self.running = True
        self.refresh_ownership()
        if not self.conflict:
            ir.async_delete_issue(self.hass, DOMAIN, f"ownership_{self.entry.entry_id}")
        if self.settings.enabled and not self.conflict:
            delay = (
                self.settings.reconnect_max_interval
                if self.status.state is State.AWAKE
                else 0
            )
            self._schedule(delay)
        self._publish()

    async def async_stop(self) -> None:
        """Stop scheduling and drain the single bounded probe before unload."""
        self.running = False
        self._cancel_timers()
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
        if self._dirty:
            await self.store.async_save(self._consume_snapshot())

    @callback
    def refresh_ownership(self) -> None:
        """Pause this manager immediately when upstream reserves its device."""
        if not self.running or not self.settings.enabled:
            return
        conflict = ownership(self.hass, self.settings.device_id)
        if self.conflict == conflict.conflict:
            return
        self.conflict = conflict.conflict
        self._revision += 1
        issue_id = f"ownership_{self.entry.entry_id}"
        if self.conflict:
            self._cancel_timers()
            self.status.state = State.OWNERSHIP_CONFLICT
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="ownership_conflict",
            )
        else:
            self.status.resume(self.hass.loop.time())
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            self._schedule(0)
        self._publish()

    @callback
    def wake_hint(self, hint: WakeHint) -> None:
        """Queue a targeted wake probe even while an ordinary probe is active."""
        if (
            not self.running
            or self.conflict
            or not self.settings.enabled
            or not self.settings.wake_on_discovery
        ):
            return
        if hint.device_id != self.settings.device_id or (
            hint.product_id
            and self.settings.product_id
            and hint.product_id != self.settings.product_id
        ):
            return
        now = self.hass.loop.time()
        if now - self._last_wake_hint < max(
            WAKE_WINDOW_SECONDS, self.settings.reconnect_min_interval
        ):
            return
        self._last_wake_hint = now
        self.last_wake_hint = datetime.now(UTC)
        self.wake_hints += 1
        self._wake_window = _WakeWindow(hint.host, now + WAKE_WINDOW_SECONDS)
        if self._task is None:
            self._schedule(0)

    @callback
    def _cancel_timers(self) -> None:
        for handle in (self._retry, self._expiry):
            if handle is not None:
                handle.cancel()
        self._retry = self._expiry = None
        self._wake_window = None

    @callback
    def _schedule(self, delay: float) -> None:
        if not self.running or self.conflict:
            return
        if self._retry is not None:
            self._retry.cancel()
        self._retry = self.hass.loop.call_later(delay, self._launch)

    @callback
    def _launch(self) -> None:
        self._retry = None
        if self.running and not self.conflict and self._task is None:
            self._task = self.entry.async_create_background_task(
                self.hass, self._poll(), f"{DOMAIN} local probe", eager_start=False
            )

    async def _poll(self) -> None:
        revision = self._revision
        try:
            async with self.runtime.slots:
                if not self.running or revision != self._revision:
                    return
                self.refresh_ownership()
                if self.conflict:
                    return
                now = self.hass.loop.time()
                window = self._active_wake_window(now)
                host = self._verified_host if window is None else window.host
                settings = self.settings
                if window is not None:
                    window.attempts += 1
                    settings = replace(
                        settings,
                        connection_timeout=min(
                            settings.connection_timeout, window.expires - now
                        ),
                    )
                if host == self._verified_host:
                    self.status.connecting()
                    self._publish()
                result = await async_probe(self.hass, settings, host)
                if not self.running or revision != self._revision:
                    return
                self.refresh_ownership()
                if self.conflict:
                    return
                stamp = self.hass.loop.time()
                measured = False
                # A candidate discovered via unauthenticated UDP must not replace
                # the configured endpoint or change its error/availability state.
                if result.authenticated and result.protocol == self.settings.protocol:
                    if result.values and self.profiles:
                        suggestions = tuple(
                            profile.id
                            for profile in self.profiles
                            if profile.matches(self.settings.product_id, result.values)
                        )
                        if suggestions:
                            self.profile_suggestions = suggestions
                    self._verified_host = host
                    measured = self.status.success(
                        result.values, result.protocol, host, datetime.now(UTC), stamp
                    )
                    self._persist()
                elif host == self._verified_host:
                    self.status.failed(
                        result.error.value if result.error else "transport", stamp
                    )
                pending = self._wake_window
                if (
                    pending is not None
                    and pending.host == host
                    and (
                        measured
                        or (
                            pending is window
                            and result.error
                            in (Error.AUTHENTICATION, Error.KEY_OR_PROTOCOL)
                        )
                    )
                ):
                    self._wake_window = None
                if (
                    self.status.last_error in ("unreachable", "timeout")
                    and not self.settings.wake_on_discovery
                ):
                    self._verified_host = self.settings.host
                elif host == self._verified_host and self.status.failures >= 3:
                    self._verified_host = self.settings.host
                self._publish()
        finally:
            self._task = None
            if self.running and not self.conflict:
                self._schedule_next_probe()

    def _active_wake_window(self, now: float) -> _WakeWindow | None:
        window = self._wake_window
        if window is not None and (
            now >= window.expires or window.attempts >= MAX_WAKE_ATTEMPTS
        ):
            self._wake_window = None
        return self._wake_window

    @callback
    def _schedule_next_probe(self) -> None:
        now = self.hass.loop.time()
        if window := self._active_wake_window(now):
            delay = WAKE_RETRY_INTERVAL if window.attempts else 0
            if now + delay < window.expires:
                self._schedule(delay)
                return
            self._wake_window = None
        if self.status.state in (
            State.AWAKE,
            State.AUTHENTICATION_ERROR,
            State.UNSUPPORTED_PROTOCOL,
        ):
            delay = self.settings.reconnect_max_interval
        else:
            delay = retry_delay(
                self.status.failures,
                self.settings.reconnect_min_interval,
                self.settings.reconnect_max_interval,
            )
        self._schedule(delay)

    @callback
    def _expired(self) -> None:
        self._expiry = None
        self._publish()

    @callback
    def _publish(self) -> None:
        now = self.hass.loop.time()
        self.status.expire(now)
        if self.status.state is not self._published_state:
            _LOGGER.debug(
                "Low-power connection state changed to %s (error=%s)",
                self.status.state.value,
                self.status.last_error,
            )
            self._published_state = self.status.state
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        if self.running and not self.conflict:
            if (
                deadline := self.status.cache.next_expiry(
                    now, self.settings.sleep_timeout
                )
            ) is not None:
                self._expiry = self.hass.loop.call_at(deadline, self._expired)
        for listener in tuple(self.listeners):
            listener()

    @callback
    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Subscribe an entity to connection and freshness changes."""
        self.listeners.add(listener)
        return lambda: self.listeners.discard(listener)

    def _snapshot(self) -> dict:
        return {**self.status.cache.dump(), "configured_host": self.settings.host}

    def _persist(self) -> None:
        if self.settings.restore_last_state and not self._dirty:
            self._dirty = True
            self.store.async_delay_save(self._consume_snapshot, 30)

    @callback
    def _consume_snapshot(self) -> dict:
        self._dirty = False
        return self._snapshot()
