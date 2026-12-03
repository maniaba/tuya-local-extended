"""Exercise setup-time local datapoint capture through Home Assistant's GUI flow."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tuya_local_extended import runtime_for
from custom_components.tuya_local_extended.const import DOMAIN, UPSTREAM_DOMAIN
from custom_components.tuya_local_extended.low_power.transport import Error, ProbeResult
from custom_components.tuya_local_extended.manager import CaptureResult, Runtime

LOCAL_KEY = "fixture_" + "key_only"
DEVICE = {
    "device_id": "dps_capture_fixture",
    "name": "Capture sensor",
    "host": "192.0.2.25",
    "local_key": LOCAL_KEY,
    "protocol": "3.4",
}
READINGS = {
    "1": 214,
    "2": 58,
    "3": LOCAL_KEY,
    "4": DEVICE["host"],
    "5": DEVICE["device_id"],
    "6": True,
    "7": "middle",
}
SUCCESS = CaptureResult(ProbeResult(READINGS, "3.4", authenticated=True), 2)


async def advance(hass, result, **data):
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def open_profile(hass):
    menu = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    connection = await advance(hass, menu, next_step_id="add_sleeping")
    profile = await advance(hass, connection, **DEVICE)
    assert profile["step_id"] == "profile"
    return profile


async def open_capture(hass):
    profile = await open_profile(hass)
    progress = await advance(hass, profile, profile_id="_capture")
    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    assert progress["step_id"] == "dps_capture"
    return progress


async def completed_capture(hass, progress):
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(progress["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "dps_result"
    return result


def mapping_prompt(result):
    for marker, field in result["data_schema"].schema.items():
        if marker.schema == "mapping_prompt":
            assert field.serialize()["selector"]["text"]["multiline"] is True
            return (marker.description or {}).get("suggested_value") or marker.default()
    raise AssertionError("The capture result has no mapping prompt")


async def test_capture_shows_results_without_creating_entries_or_guessing_mapping(
    hass, hass_storage, monkeypatch, caplog
):
    started = asyncio.Event()
    release = asyncio.Event()

    async def capture(_runtime, settings):
        assert settings.device_id == DEVICE["device_id"]
        assert settings.local_key == LOCAL_KEY
        started.set()
        await release.wait()
        return SUCCESS

    monkeypatch.setattr(Runtime, "capture", capture)
    registrations = dr.async_get(hass), er.async_get(hass)
    old_devices = set(registrations[0].devices)
    old_entities = set(registrations[1].entities)
    old_storage = set(hass_storage)
    progress = await open_capture(hass)
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        assert LOCAL_KEY not in str(progress)
        assert not hass.config_entries.async_entries(DOMAIN)
    finally:
        release.set()
    result = await completed_capture(hass, progress)
    prompt = mapping_prompt(result)
    assert "214" in prompt
    assert "58" in prompt
    assert "[redacted]" in prompt
    assert LOCAL_KEY not in prompt
    assert DEVICE["host"] not in prompt
    assert DEVICE["device_id"] not in prompt
    report = json.loads(result["description_placeholders"]["datapoints"])
    assert report["locally_verified"] is True
    assert report["transport"]["attempts"] == 2
    assert report["datapoints"] == {
        **READINGS,
        "3": "[redacted]",
        "4": "[redacted]",
        "5": "[redacted]",
    }
    assert LOCAL_KEY not in str(result)
    assert LOCAL_KEY not in caplog.text
    assert not hass.config_entries.async_entries(DOMAIN)
    assert set(registrations[0].devices) == old_devices
    assert set(registrations[1].entities) == old_entities
    assert set(hass_storage) == old_storage
    assert not runtime_for(hass).initial_reports

    form = await advance(hass, result, action="mapping")
    assert form["step_id"] == "mapping"
    fields = {marker.schema: marker for marker in form["data_schema"].schema}
    for kind, options in (
        ("temperature", ("1", "2")),
        ("humidity", ("1", "2")),
        ("low_battery", ("6",)),
        ("battery_status", ("7",)),
    ):
        assert not fields[kind].description["suggested_value"]
        selector = form["data_schema"].schema[fields[kind]]
        select = selector.serialize()["selector"]["select"]
        assert tuple(option["value"] for option in select["options"]) == options
        assert select["custom_value"] is True
    form = await advance(
        hass, form, temperature="1", temperature_scale=0.1, humidity="2"
    )
    assert form["step_id"] == "sleep_settings"
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize(
    "failure",
    [
        ProbeResult(error=Error.TIMEOUT),
        ProbeResult(READINGS, "3.4", Error.AUTHENTICATION),
    ],
)
async def test_failed_capture_can_retry_and_return_to_profiles(
    hass, monkeypatch, failure
):
    capture = AsyncMock(side_effect=[CaptureResult(failure, 5), SUCCESS])
    monkeypatch.setattr(Runtime, "capture", capture)
    progress = await open_capture(hass)
    failed = await completed_capture(hass, progress)
    assert failed["errors"] == {"base": failure.error}
    assert LOCAL_KEY not in str(failed)
    assert all(
        marker.schema != "mapping_prompt" for marker in failed["data_schema"].schema
    )
    assert not hass.config_entries.async_entries(DOMAIN)

    progress = await advance(hass, failed, action="retry")
    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    result = await completed_capture(hass, progress)
    assert "214" in mapping_prompt(result)
    assert capture.await_count == 2

    profile = await advance(hass, result, action="profile")
    assert profile["step_id"] == "profile"
    assert not runtime_for(hass).initial_reports
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_aborting_flow_cancels_capture(hass, monkeypatch):
    started = asyncio.Event()
    finished = asyncio.Event()

    async def capture(_runtime, _settings):
        started.set()
        try:
            await asyncio.Future()
        finally:
            finished.set()

    monkeypatch.setattr(Runtime, "capture", capture)
    progress = await open_capture(hass)
    await asyncio.wait_for(started.wait(), timeout=5)
    hass.config_entries.flow.async_abort(progress["flow_id"])
    await asyncio.wait_for(finished.wait(), timeout=5)
    await hass.async_block_till_done()
    assert not hass.config_entries.async_entries(DOMAIN)
    assert not runtime_for(hass).initial_reports


def add_upstream_entry(hass):
    existing = MockConfigEntry(
        domain=UPSTREAM_DOMAIN,
        title="Owned by Tuya Local",
        unique_id=DEVICE["device_id"],
        data={"device_id": DEVICE["device_id"]},
    )
    existing.add_to_hass(hass)
    return existing


async def test_capture_checks_upstream_ownership_before_probing(hass, monkeypatch):
    profile = await open_profile(hass)
    existing = add_upstream_entry(hass)
    capture = AsyncMock(return_value=SUCCESS)
    monkeypatch.setattr(Runtime, "capture", capture)

    result = await advance(hass, profile, profile_id="_capture")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "ownership_conflict"
    capture.assert_not_awaited()
    assert hass.config_entries.async_entries(UPSTREAM_DOMAIN) == [existing]
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_upstream_can_take_ownership_while_capture_is_running(hass, monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()

    async def capture(_runtime, _settings):
        started.set()
        await release.wait()
        return SUCCESS

    monkeypatch.setattr(Runtime, "capture", capture)
    progress = await open_capture(hass)
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        existing = add_upstream_entry(hass)
    finally:
        release.set()
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(progress["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "ownership_conflict"
    assert hass.config_entries.async_entries(UPSTREAM_DOMAIN) == [existing]
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_changing_connection_drops_previous_capture_suggestions(
    hass, monkeypatch
):
    monkeypatch.setattr(Runtime, "capture", AsyncMock(return_value=SUCCESS))
    progress = await open_capture(hass)
    result = await completed_capture(hass, progress)
    connection = await advance(hass, result, action="connection")
    assert connection["step_id"] == "connection"
    profile = await advance(
        hass, connection, **{**DEVICE, "device_id": "different_fixture_sensor"}
    )
    form = await advance(hass, profile, profile_id="manual")
    fields = {
        marker.schema: validator
        for marker, validator in form["data_schema"].schema.items()
    }
    assert fields["temperature"] is str
    assert fields["humidity"] is str
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_capture_suggests_th05_profile_for_explicit_selection(hass, monkeypatch):
    capture = AsyncMock(
        return_value=CaptureResult(
            ProbeResult({"1": 235, "2": 65, "3": "middle"}, "3.4", authenticated=True),
            1,
        )
    )
    monkeypatch.setattr(Runtime, "capture", capture)
    result = await completed_capture(hass, await open_capture(hass))

    action, actions = next(
        (marker, field)
        for marker, field in result["data_schema"].schema.items()
        if marker.schema == "action"
    )
    assert action.default() == "profile"
    assert actions.container["profile"] == "Review suggested profiles"
    assert "mapping" in actions.container

    profile = await advance(hass, result, action="profile")
    assert profile["step_id"] == "profile"
    ((profile_id, candidates),) = profile["data_schema"].schema.items()
    assert profile_id.schema == "profile_id"
    assert profile_id.default() == "th05_wifi"
    assert candidates.container["th05_wifi"] == (
        "TH05 Wi-Fi temperature and humidity (suggested mapping)"
    )
    assert "manual" in candidates.container
    assert not hass.config_entries.async_entries(DOMAIN)

    sleep_settings = await advance(hass, profile, profile_id="th05_wifi")
    assert sleep_settings["step_id"] == "sleep_settings"
    assert not hass.config_entries.async_entries(DOMAIN)
    capture.assert_awaited_once()
