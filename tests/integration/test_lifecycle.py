"""Exercise the companion through Home Assistant's real entry and entity APIs."""

import asyncio
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tuya_local_extended import compat
from custom_components.tuya_local_extended.const import DOMAIN, UPSTREAM_DOMAIN
from custom_components.tuya_local_extended.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.tuya_local_extended.low_power.discovery import WakeHint
from custom_components.tuya_local_extended.low_power.state_machine import State
from custom_components.tuya_local_extended.low_power.transport import Error, ProbeResult
from custom_components.tuya_local_extended.manager import Runtime, cache_store

DEVICE_ID = "fake-sleep-sensor"
LOCAL_KEY = "example-key-only"
HOST = "192.0.2.33"
TEMP = "temperature"
HUMIDITY = "humidity"


@pytest.fixture(autouse=True)
def mock_transport(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Keep the I/O boundary mocked while testing the real lifecycle."""
    query = AsyncMock(return_value=ProbeResult(error=Error.UNREACHABLE))
    monkeypatch.setattr(
        "custom_components.tuya_local_extended.manager.async_probe", query
    )
    return query


@pytest.fixture
def mock_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow tests to deliver discovery hints without opening UDP sockets."""
    monkeypatch.setattr(
        "custom_components.tuya_local_extended.manager.Discovery.async_start",
        AsyncMock(),
    )


def make_entry(hass: HomeAssistant, **overrides: object) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        title="Sleeping test sensor",
        minor_version=1,
        data={
            "device_id": DEVICE_ID,
            "host": HOST,
            "local_key": LOCAL_KEY,
            "protocol": "3.4",
            "mappings": {TEMP: {"dp": 1, "scale": 0.1}, HUMIDITY: {"dp": 2}},
            "wake_on_discovery": False,
            "sleep_timeout": 300,
            "reconnect_min_interval": 600,
            "reconnect_max_interval": 600,
            **overrides,
        },
    )
    entry.add_to_hass(hass)
    return entry


def entity_id(hass: HomeAssistant, role: str) -> str:
    registered_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DEVICE_ID}:{role}"
    )
    assert registered_id is not None
    return registered_id


def sensor_state(hass: HomeAssistant, role: str) -> str:
    state = hass.states.get(entity_id(hass, role))
    assert state is not None
    return state.state


async def settle(hass: HomeAssistant) -> None:
    """Run due retry/expiry callbacks and finish the resulting entity updates."""
    for _ in range(3):
        await asyncio.sleep(0)
    await hass.async_block_till_done(wait_background_tasks=True)


def report(**values: object) -> ProbeResult:
    return ProbeResult(values, "3.4", authenticated=True)


async def test_offline_entry_migrates_without_fabricating_data(
    hass: HomeAssistant, mock_transport: AsyncMock
) -> None:
    entry = make_entry(hass, name="old field")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.minor_version == 2
    assert "name" not in entry.data
    assert entry.data["profile_id"] == "manual"
    assert entry.runtime_data.status.state is State.WAITING_FOR_FIRST_REPORT
    assert entry.runtime_data.status.cache.last_report is None
    assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE
    assert sensor_state(hass, HUMIDITY) == STATE_UNAVAILABLE
    diagnostic = er.async_get(hass).async_get(entity_id(hass, "last_report"))
    assert diagnostic is not None and diagnostic.disabled
    assert mock_transport.await_count == 1


async def test_disabled_entry_has_entities_without_local_communication(
    hass: HomeAssistant, mock_transport: AsyncMock
) -> None:
    entry = make_entry(hass, enabled=False)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    assert entry.runtime_data.status.state is State.DISABLED
    assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE
    assert mock_transport.await_count == 0


async def test_timer_expires_partial_updates_and_recovers_without_discovery(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, mock_transport: AsyncMock
) -> None:
    real_time = hass.loop.time
    offset = 0.0
    monkeypatch.setattr(hass.loop, "time", lambda: real_time() + offset)
    mock_transport.side_effect = [report(**{"1": -56, "2": 45}), report(**{"1": 120})]
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    assert float(sensor_state(hass, TEMP)) == -5.6
    assert float(sensor_state(hass, HUMIDITY)) == 45
    assert entry.runtime_data.status.state is State.AWAKE
    first_report = entry.runtime_data.status.cache.last_report

    offset = 301
    await settle(hass)
    assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE
    assert sensor_state(hass, HUMIDITY) == STATE_UNAVAILABLE
    assert entry.runtime_data.status.state is State.STALE
    assert entry.runtime_data.status.cache.last_report == first_report
    assert mock_transport.await_count == 1  # Timer expiry did not issue a probe.

    offset = 602
    await settle(hass)
    assert mock_transport.await_count == 2
    assert float(sensor_state(hass, TEMP)) == 12
    assert sensor_state(hass, HUMIDITY) == STATE_UNAVAILABLE
    assert entry.runtime_data.status.state is State.AWAKE


async def test_one_second_retry_catches_short_wake_without_discovery(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, mock_transport: AsyncMock
) -> None:
    real_time = hass.loop.time
    offset = 0.0
    monkeypatch.setattr(hass.loop, "time", lambda: real_time() + offset)
    entry = make_entry(hass, reconnect_min_interval=1, reconnect_max_interval=1)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE
    assert mock_transport.await_count == 1
    assert hass.data[DOMAIN].discovery is None

    offset = 0.5
    await settle(hass)
    assert mock_transport.await_count == 1

    mock_transport.return_value = report(**{"1": 236})
    offset = 1.15
    await settle(hass)
    assert mock_transport.await_count == 2
    assert mock_transport.await_args.args[-1] == HOST
    assert float(sensor_state(hass, TEMP)) == 23.6
    assert entry.runtime_data.status.state is State.AWAKE


async def test_legacy_entry_without_retry_settings_keeps_default_cadence(
    hass: HomeAssistant, mock_transport: AsyncMock
) -> None:
    entry = make_entry(hass)
    data = dict(entry.data)
    data.pop("reconnect_min_interval")
    data.pop("reconnect_max_interval")
    hass.config_entries.async_update_entry(entry, data=data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    settings = entry.runtime_data.settings
    assert (settings.reconnect_min_interval, settings.reconnect_max_interval) == (5, 60)
    assert mock_transport.await_count == 1


@pytest.mark.parametrize(
    ("failed_probe", "expected_state"),
    [
        (
            ProbeResult(protocol="3.4", error=Error.NO_DPS, authenticated=True),
            State.SLEEPING,
        ),
        (ProbeResult(error=Error.PROTOCOL), State.UNSUPPORTED_PROTOCOL),
    ],
)
async def test_probe_errors_leave_readings_available_for_the_full_hour(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    mock_transport: AsyncMock,
    failed_probe: ProbeResult,
    expected_state: State,
) -> None:
    real_time = hass.loop.time
    offset = 0.0
    monkeypatch.setattr(hass.loop, "time", lambda: real_time() + offset)
    mock_transport.return_value = report(**{"1": 228, "2": 45})
    entry = make_entry(hass, sleep_timeout=3600)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    status = entry.runtime_data.status
    first_report = status.cache.last_report
    assert first_report is not None

    mock_transport.return_value = failed_probe
    offset = 601
    await settle(hass)
    assert status.state is expected_state
    assert status.last_error == failed_probe.error
    assert status.cache.last_report == first_report
    assert status.cache.protocol == "3.4"

    offset = 3599
    await settle(hass)
    assert float(sensor_state(hass, TEMP)) == 22.8
    assert float(sensor_state(hass, HUMIDITY)) == 45
    probes = mock_transport.await_count

    offset = 3601
    await settle(hass)
    assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE
    assert sensor_state(hass, HUMIDITY) == STATE_UNAVAILABLE
    assert mock_transport.await_count == probes
    assert status.cache.last_report == first_report

    mock_transport.return_value = report(**{"1": 231})
    offset = 4201
    await settle(hass)
    assert float(sensor_state(hass, TEMP)) == 23.1
    assert sensor_state(hass, HUMIDITY) == STATE_UNAVAILABLE
    assert status.state is State.AWAKE and status.last_error is None
    assert status.cache.last_report != first_report


async def test_reload_restores_sleeping_state_and_preserves_entity_identity(
    hass: HomeAssistant, mock_transport: AsyncMock
) -> None:
    mock_transport.side_effect = [
        report(**{"1": 210, "2": 61, "8": "discard-me"}),
        ProbeResult(error=Error.UNREACHABLE),
    ]
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    old_entity_id = entity_id(hass, TEMP)
    old_report = entry.runtime_data.status.cache.last_report
    assert old_report is not None

    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert entity_id(hass, TEMP) == old_entity_id
    assert float(sensor_state(hass, TEMP)) == 21
    assert float(sensor_state(hass, HUMIDITY)) == 61
    assert entry.runtime_data.status.state is State.SLEEPING
    assert entry.runtime_data.status.cache.last_report == old_report

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    serialized_diagnostics = json.dumps(diagnostics, default=str)
    assert diagnostics["measurement_roles"] == [HUMIDITY, TEMP]
    assert diagnostics["last_report"] == old_report
    stored = await cache_store(hass, entry.entry_id).async_load()
    assert stored is not None and stored["last_report"] == old_report.isoformat()
    serialized_cache = json.dumps(stored)
    for value in (LOCAL_KEY, DEVICE_ID, "discard-me"):
        assert value not in serialized_cache
        assert value not in serialized_diagnostics
    assert HOST not in serialized_diagnostics


async def test_expired_restored_data_remains_unavailable(
    hass: HomeAssistant, mock_transport: AsyncMock
) -> None:
    mock_transport.side_effect = [
        report(**{"1": 230}),
        ProbeResult(error=Error.TIMEOUT),
    ]
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)

    store = cache_store(hass, entry.entry_id)
    record = await store.async_load()
    assert record is not None
    expired = datetime.now(UTC) - timedelta(hours=1)
    record["readings"][TEMP]["time"] = expired.isoformat()
    record["last_report"] = expired.isoformat()
    await store.async_save(record)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE
    assert entry.runtime_data.status.state is State.STALE
    assert entry.runtime_data.status.cache.last_report == expired
    assert entry.runtime_data.status.cache.readings[TEMP].value == 23


async def test_unload_waits_for_inflight_network_and_releases_ownership(
    hass: HomeAssistant, mock_transport: AsyncMock
) -> None:
    started = asyncio.Event()
    close_socket = asyncio.Event()

    async def blocked_probe(*args: object) -> ProbeResult:
        started.set()
        await close_socket.wait()
        return report(**{"1": 215})

    mock_transport.side_effect = blocked_probe
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await asyncio.wait_for(started.wait(), 3)
    runtime: Runtime = hass.data[DOMAIN]
    manager = runtime.devices[DEVICE_ID]
    unload = asyncio.create_task(hass.config_entries.async_unload(entry.entry_id))
    try:
        for _ in range(10):
            await asyncio.sleep(0)
            if entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS:
                break
        assert entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS
        assert not unload.done()
        assert DEVICE_ID in runtime.devices
    finally:
        close_socket.set()
        unloaded = await asyncio.wait_for(unload, 3)
    assert unloaded
    assert DEVICE_ID not in runtime.devices
    assert manager.status.cache.last_report is None
    assert manager._retry is None
    assert manager._expiry is None
    assert mock_transport.await_count == 1


async def test_ownership_waits_for_upstream_unload_and_reacts_to_signal(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, mock_transport: AsyncMock
) -> None:
    monkeypatch.setattr(
        compat,
        "async_get_integration",
        AsyncMock(
            return_value=SimpleNamespace(
                version=compat.SUPPORTED_UPSTREAM_VERSION,
                requirements=[compat.TINYTUYA_REQUIREMENT],
            )
        ),
    )
    upstream = MockConfigEntry(
        domain=UPSTREAM_DOMAIN,
        unique_id=DEVICE_ID,
        data={"device_id": DEVICE_ID, "type": "fake_sensor"},
        disabled_by=ConfigEntryDisabler.USER,
        state=ConfigEntryState.UNLOAD_IN_PROGRESS,
    )
    upstream.add_to_hass(hass)
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert entry.runtime_data.status.state is State.OWNERSHIP_CONFLICT
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"ownership_{entry.entry_id}")
    assert mock_transport.await_count == 0

    # Core emits the real entry-change signal when a successful unload finishes.
    upstream.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await settle(hass)
    assert entry.runtime_data.status.state is State.WAITING_FOR_FIRST_REPORT
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, f"ownership_{entry.entry_id}")
        is None
    )
    assert mock_transport.await_count == 1
    assert upstream.data == {"device_id": DEVICE_ID, "type": "fake_sensor"}
    assert upstream.disabled_by is ConfigEntryDisabler.USER


async def test_upstream_reservation_discards_an_inflight_companion_report(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, mock_transport: AsyncMock
) -> None:
    monkeypatch.setattr(
        compat,
        "async_get_integration",
        AsyncMock(
            return_value=SimpleNamespace(
                version=compat.SUPPORTED_UPSTREAM_VERSION,
                requirements=[compat.TINYTUYA_REQUIREMENT],
            )
        ),
    )
    upstream = MockConfigEntry(
        domain=UPSTREAM_DOMAIN,
        unique_id="other-device",
        data={"device_id": "other-device"},
    )
    upstream.add_to_hass(hass)
    started = asyncio.Event()
    close_socket = asyncio.Event()

    async def blocked_probe(*args: object) -> ProbeResult:
        started.set()
        await close_socket.wait()
        return report(**{"1": 215})

    mock_transport.side_effect = blocked_probe
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        await asyncio.wait_for(started.wait(), 3)
        hass.config_entries.async_update_entry(upstream, data={"device_id": DEVICE_ID})
        assert entry.runtime_data.status.state is State.OWNERSHIP_CONFLICT
    finally:
        close_socket.set()
    await settle(hass)
    assert mock_transport.await_count == 1
    assert entry.runtime_data.status.cache.last_report is None
    assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE


async def test_incompatible_upstream_is_untouched_and_generates_repair(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, mock_transport: AsyncMock
) -> None:
    monkeypatch.setattr(
        compat,
        "async_get_integration",
        AsyncMock(
            return_value=SimpleNamespace(
                version="9999.1.0", requirements=[compat.TINYTUYA_REQUIREMENT]
            )
        ),
    )
    upstream = MockConfigEntry(
        domain=UPSTREAM_DOMAIN,
        data={"device_id": "standard-switch"},
        state=ConfigEntryState.LOADED,
    )
    upstream.add_to_hass(hass)
    entry = make_entry(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert upstream.state is ConfigEntryState.LOADED
    assert upstream.data == {"device_id": "standard-switch"}
    assert ir.async_get(hass).async_get_issue(DOMAIN, "upstream_compatibility")
    assert mock_transport.await_count == 0


async def test_wake_hint_ignores_wrong_identity_and_coalesces_pending_probe(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    mock_transport: AsyncMock,
    mock_discovery: None,
) -> None:
    real_time = hass.loop.time
    offset = 0.0
    monkeypatch.setattr(hass.loop, "time", lambda: real_time() + offset)
    mock_transport.side_effect = [
        ProbeResult(error=Error.UNREACHABLE),
        report(**{"1": 198}),
    ]
    entry = make_entry(hass, wake_on_discovery=True, product_id="sensor-product")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert mock_transport.await_count == 1

    new_host = "192.0.2.99"
    offset = 1
    runtime: Runtime = hass.data[DOMAIN]
    runtime.wake_hint(WakeHint("wrong-device", new_host))
    runtime.wake_hint(WakeHint(DEVICE_ID, new_host, "wrong-product"))
    await settle(hass)
    assert mock_transport.await_count == 1
    assert entry.runtime_data.status.cache.last_report is None
    hint = WakeHint(DEVICE_ID, new_host, "sensor-product")
    runtime.wake_hint(hint)
    runtime.wake_hint(hint)
    await settle(hass)
    assert mock_transport.await_count == 2
    assert mock_transport.await_args.args[-1] == new_host
    assert entry.runtime_data.status.cache.host == new_host
    assert float(sensor_state(hass, TEMP)) == 19.8
    runtime.wake_hint(hint)
    await settle(hass)
    assert mock_transport.await_count == 2
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["wake_hints"] == 1
    assert diagnostics["last_wake_hint"] is not None


@pytest.mark.parametrize("expires_while_busy", [False, True])
async def test_wake_hint_during_active_probe_waits_for_socket_release(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    mock_transport: AsyncMock,
    mock_discovery: None,
    expires_while_busy: bool,
) -> None:
    real_time = hass.loop.time
    offset = 0.0
    monkeypatch.setattr(hass.loop, "time", lambda: real_time() + offset)
    started = asyncio.Event()
    release = asyncio.Event()
    new_host = "192.0.2.99"

    async def respond(
        _hass: HomeAssistant, _settings: object, host: str
    ) -> ProbeResult:
        if host == HOST:
            started.set()
            await release.wait()
            return ProbeResult(error=Error.TIMEOUT)
        assert host == new_host and release.is_set()
        return report(**{"1": 211})

    mock_transport.side_effect = respond
    entry = make_entry(hass, wake_on_discovery=True)
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        await asyncio.wait_for(started.wait(), 3)
        runtime: Runtime = hass.data[DOMAIN]
        hint = WakeHint(DEVICE_ID, new_host)
        runtime.wake_hint(hint)
        runtime.wake_hint(hint)
        await asyncio.sleep(0)
        assert mock_transport.await_count == 1
        assert entry.runtime_data.status.cache.last_report is None
        if expires_while_busy:
            offset = 5.15
    finally:
        release.set()

    await settle(hass)
    hosts = [call.args[-1] for call in mock_transport.await_args_list]
    if expires_while_busy:
        assert hosts == [HOST]
        assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE
    else:
        assert hosts == [HOST, new_host]
        assert float(sensor_state(hass, TEMP)) == 21.1


@pytest.mark.parametrize("recovers", [False, True])
async def test_wake_window_retries_until_valid_measurement_or_attempt_limit(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    mock_transport: AsyncMock,
    mock_discovery: None,
    recovers: bool,
) -> None:
    real_time = hass.loop.time
    offset = 0.0
    monkeypatch.setattr(hass.loop, "time", lambda: real_time() + offset)
    mock_transport.side_effect = [
        ProbeResult(error=Error.UNREACHABLE),
        ProbeResult(error=Error.TIMEOUT),
        report(**{"1": 221}) if recovers else report(**{"20": 11}),
        ProbeResult(error=Error.UNREACHABLE),
    ]
    entry = make_entry(hass, wake_on_discovery=True)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    runtime: Runtime = hass.data[DOMAIN]

    offset = 0.2
    runtime.wake_hint(WakeHint(DEVICE_ID, HOST))
    await settle(hass)
    assert mock_transport.await_count == 2
    assert entry.runtime_data.status.cache.last_report is None

    offset = 1.35
    await settle(hass)
    assert mock_transport.await_count == 3
    if recovers:
        assert float(sensor_state(hass, TEMP)) == 22.1
    else:
        assert sensor_state(hass, TEMP) == STATE_UNAVAILABLE

    offset = 2.5
    await settle(hass)
    assert mock_transport.await_count == (3 if recovers else 4)
    offset = 3.65
    await settle(hass)
    assert mock_transport.await_count == (3 if recovers else 4)
