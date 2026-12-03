"""Freshness, values, restored timestamps and protocol errors."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.tuya_local_extended.low_power.reconnect import retry_delay
from custom_components.tuya_local_extended.low_power.state_machine import (
    DeviceState,
    State,
)
from custom_components.tuya_local_extended.models import Kind, Settings, ValidationError

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def settings(**overrides):
    data = {
        "device_id": "test_sensor",
        "host": "sensor.example",
        "local_key": "0123456789abcdef",
        "protocol": "3.4",
        "sleep_timeout": 300,
        "mappings": {
            "temperature": {"dp": 1, "scale": 0.1, "unit": "°F"},
            "humidity": {"dp": 5, "scale": 0.1},
            "battery": {"dp": 6},
            "battery_status": {"dp": 7, "choices": ["low", "middle", "high"]},
            "low_battery": {"dp": 8},
        },
        **overrides,
    }
    return Settings.from_dict(data)


def test_lifecycle_partial_updates_and_recovery():
    state = DeviceState(settings())
    assert state.state is State.WAITING_FOR_FIRST_REPORT
    assert state.visible(0) == {}
    state.connecting()
    assert state.state is State.CONNECTING
    assert state.success(
        {"1": -123, "5": 475, "6": 57, "7": "middle", "8": False},
        "3.4",
        "192.0.2.8",
        NOW,
        0,
    )
    assert state.state is State.AWAKE
    assert state.visible(0) == {
        Kind.TEMPERATURE: -12.3,
        Kind.HUMIDITY: 47.5,
        Kind.BATTERY: 57,
        Kind.BATTERY_STATUS: "middle",
        Kind.LOW_BATTERY: False,
    }
    assert state.success(
        {"5": 600, "7": "estimated", "6": 110, "1": True, "8": 0},
        "3.4",
        "192.0.2.8",
        NOW + timedelta(seconds=100),
        100,
    )
    assert state.cache.next_expiry(100, 300) == 300
    assert state.cache.readings[Kind.TEMPERATURE].timestamp == NOW
    assert state.cache.readings[Kind.HUMIDITY].timestamp == NOW + timedelta(seconds=100)
    state.failed("timeout", 101)
    assert state.state is State.SLEEPING
    assert state.visible(299)[Kind.TEMPERATURE] == -12.3
    state.expire(300)
    assert state.visible(300) == {Kind.HUMIDITY: 60}
    assert state.state is State.SLEEPING
    state.expire(400)
    assert state.state is State.STALE
    assert state.visible(400) == {}
    assert state.success(
        {"1": 199}, "3.4", "192.0.2.8", NOW + timedelta(seconds=401), 401
    )
    assert state.state is State.AWAKE and state.failures == 0
    assert state.visible(401) == {Kind.TEMPERATURE: 19.9}


@pytest.mark.parametrize(
    ("error", "expected", "visible"),
    [
        ("authentication", State.AUTHENTICATION_ERROR, {}),
        ("protocol", State.UNSUPPORTED_PROTOCOL, {Kind.TEMPERATURE: 1.1}),
        ("key_or_protocol", State.UNSUPPORTED_PROTOCOL, {Kind.TEMPERATURE: 1.1}),
    ],
)
def test_connection_error_and_measurement_visibility(error, expected, visible):
    state = DeviceState(settings())
    state.success({"1": 11}, "3.4", "192.0.2.8", NOW, 0)
    state.failed(error, 1)
    assert state.state is expected
    assert state.visible(1) == visible
    assert state.cache.readings[Kind.TEMPERATURE].value == 1.1
    assert state.cache.last_report == NOW
    state.failed("timeout", 2)
    assert state.state is expected and state.last_error == error
    assert state.visible(299) == visible
    assert state.visible(300) == {}
    assert state.success({"1": 12}, "3.4", "192.0.2.8", NOW, 3)
    assert state.state is State.AWAKE


def test_cache_restoration_keeps_utc_time_and_uses_monotonic_age():
    original = DeviceState(settings())
    original.success({"1": -8}, "3.4", "192.0.2.8", NOW, 4000)
    dump = original.cache.dump()
    assert "local_key" not in dump
    restored = DeviceState(settings())
    restored.restore(dump, NOW + timedelta(seconds=100), 12)
    assert restored.state is State.SLEEPING
    assert restored.visible(211) == {Kind.TEMPERATURE: -0.8}
    restored.expire(212)
    assert restored.state is State.STALE
    assert restored.cache.last_report == NOW

    expired = DeviceState(settings())
    expired.restore(dump, NOW + timedelta(hours=1), 0)
    assert expired.visible(0) == {}
    assert expired.state is State.STALE

    future = DeviceState(settings())
    future.restore(dump, NOW - timedelta(hours=1), 0)
    assert future.state is State.WAITING_FOR_FIRST_REPORT
    assert future.cache.last_contact is None


@pytest.mark.parametrize(
    "record", [None, "broken", {"readings": 4}, {"last_contact": "2026-11-01T00:00:00"}]
)
def test_corrupt_or_missing_cache_is_empty(record):
    state = DeviceState(settings())
    state.restore(record, NOW, 0)
    assert not state.cache.readings and state.cache.last_contact is None


def test_restore_disabled_or_mapping_changed():
    original = DeviceState(settings())
    original.success({"1": 20}, "3.4", "192.0.2.8", NOW, 0)
    dump = original.cache.dump()
    for new_settings in (
        settings(restore_last_state=False),
        settings(preserve_last_state=False),
        settings(mappings={"temperature": {"dp": 1, "scale": 1}}),
        settings(enabled=False),
    ):
        state = DeviceState(new_settings)
        state.restore(dump, NOW, 0)
        assert state.visible(0) == {}
        if not new_settings.enabled:
            assert state.state is State.DISABLED


def test_contact_is_not_a_measurement():
    state = DeviceState(settings())
    assert not state.success({}, "3.4", "192.0.2.8", NOW, 0)
    assert state.cache.last_contact == NOW
    assert state.cache.last_report is None
    assert state.last_error == "no_dps"
    assert not state.success({"1": "unexpected"}, "3.4", "192.0.2.8", NOW, 0)
    assert state.last_error == "profile_mismatch"


def test_retry_delay_is_bounded_and_adaptive():
    def delay(failures):
        return retry_delay(failures, 5, 60, jitter=lambda low, high: (low + high) / 2)

    assert delay(0) == 5
    assert 5 < delay(1) < delay(2) < delay(3) < delay(4) <= 60
    assert delay(10000) == delay(4)


@pytest.mark.parametrize(
    "overrides",
    [
        {"reconnect_min_interval": 0},
        {"reconnect_min_interval": 8, "reconnect_max_interval": 3},
        {"sleep_timeout": 299},
        {"sleep_timeout": 86401},
        {"host": "999.999.0.1"},
        {"host": "224.0.0.1"},
        {"protocol": "auto"},
        {"local_key": "too-short"},
        {"mappings": {"humidity": {"dp": 1}, "battery": {"dp": 1}}},
    ],
)
def test_bad_connection_or_mapping_settings(overrides):
    with pytest.raises(ValidationError):
        settings(**overrides)
