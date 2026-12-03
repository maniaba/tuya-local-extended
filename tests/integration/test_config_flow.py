"""GUI registration, local testing, ownership handoff and reconfiguration."""

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import (
    ConfigEntryDisabler,
    SOURCE_RECONFIGURE,
    SOURCE_USER,
)
from homeassistant.data_entry_flow import FlowResultType, InvalidData

from custom_components.tuya_local_extended.const import DOMAIN, UPSTREAM_DOMAIN
from custom_components.tuya_local_extended.low_power.transport import Error, ProbeResult

FAKE_KEY = "0123456789abcdef"
DEVICE = {
    "name": "Garden sensor",
    "device_id": "device_for_tests",
    "host": "192.0.2.18",
    "local_key": FAKE_KEY,
    "protocol": "3.4",
}
DPS = {"temperature": "1", "temperature_scale": 0.1, "humidity": "5"}


async def start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def continue_flow(hass, result, **data):
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def go_to_mapping(hass):
    result = await start(hass)
    assert set(result["menu_options"]) == {
        "smartlife",
        "add_sleeping",
        "extend_existing",
    }
    result = await continue_flow(hass, result, next_step_id="add_sleeping")
    result = await continue_flow(hass, result, **DEVICE)
    assert result["step_id"] == "profile"
    return await continue_flow(hass, result, profile_id="manual")


async def go_to_verification(hass, **options):
    result = await go_to_mapping(hass)
    result = await continue_flow(hass, result, **DPS)
    result = await continue_flow(hass, result, wake_on_discovery=False, **options)
    assert result["step_id"] == "verification"
    return result


async def test_manual_offline_registration_and_duplicate(hass):
    result = await go_to_verification(hass, enabled=False)
    assert "save_offline" in result["menu_options"]
    result = await continue_flow(hass, result, next_step_id="save_offline")
    assert "unverified" in result["description_placeholders"]["verification"]
    with patch("custom_components.tuya_local_extended.manager.async_probe") as probe:
        result = await continue_flow(hass, result, action="save")
        await hass.async_block_till_done()
    probe.assert_not_called()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.data["mappings"]["temperature"] == {
        "dp": "1",
        "scale": 0.1,
        "unit": "°C",
    }
    assert entry.data["mappings"]["humidity"] == {"dp": "5", "scale": 1.0}
    assert entry.unique_id == DEVICE["device_id"]

    result = await start(hass)
    result = await continue_flow(hass, result, next_step_id="add_sleeping")
    result = await continue_flow(hass, result, **DEVICE)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_invalid_key_mapping_and_timeout(hass):
    result = await start(hass)
    result = await continue_flow(hass, result, next_step_id="add_sleeping")
    result = await continue_flow(hass, result, **{**DEVICE, "local_key": "short"})
    assert result["errors"] == {"base": "invalid_key"}
    result = await continue_flow(hass, result, **DEVICE)
    result = await continue_flow(hass, result, profile_id="manual")
    result = await continue_flow(hass, result, temperature="1", humidity="1")
    assert result["errors"] == {"base": "invalid_mapping"}
    result = await continue_flow(hass, result, **DPS)
    result = await continue_flow(
        hass, result, reconnect_min_interval=30, reconnect_max_interval=10
    )
    assert result["errors"] == {"base": "invalid_backoff"}
    with pytest.raises(InvalidData):
        await continue_flow(hass, result, sleep_timeout=299)


@pytest.mark.parametrize(
    ("probe_result", "error", "can_save"),
    [
        (ProbeResult({"1": 196, "5": 45}, "3.4", authenticated=True), None, True),
        (ProbeResult(error=Error.AUTHENTICATION), "authentication", False),
        (ProbeResult(error=Error.UNREACHABLE), "unreachable", True),
        (ProbeResult(error=Error.TIMEOUT), "timeout", True),
        (ProbeResult(error=Error.KEY_OR_PROTOCOL), "key_or_protocol", False),
        (ProbeResult({}, "3.4", Error.NO_DPS, True), "no_dps", True),
        (ProbeResult({"1": 196}, "3.4", authenticated=True), "profile_mismatch", False),
    ],
)
async def test_local_connection_outcomes(hass, probe_result, error, can_save):
    result = await go_to_verification(hass, enabled=False)
    with patch(
        "custom_components.tuya_local_extended.manager.async_probe",
        AsyncMock(return_value=probe_result),
    ):
        result = await continue_flow(hass, result, next_step_id="test_connection")
    assert result["step_id"] == "confirm"
    assert result["errors"] == ({"base": error} if error else {})
    assert result["last_step"] is can_save


async def test_successful_test_seeds_measurement_without_reconnecting(hass):
    result = await go_to_verification(hass)
    probe = AsyncMock(
        return_value=ProbeResult({"1": 196, "5": 45}, "3.4", authenticated=True)
    )
    with patch("custom_components.tuya_local_extended.manager.async_probe", probe):
        result = await continue_flow(hass, result, next_step_id="test_connection")
        result = await continue_flow(hass, result, action="save")
        await hass.async_block_till_done()
    probe.assert_awaited_once()
    entry = result["result"]
    assert entry.runtime_data.status.cache.last_report is not None
    assert sorted(entry.runtime_data.status.visible(hass.loop.time()).values()) == [
        19.6,
        45.0,
    ]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_block_active_entry_then_import_disabled_entry(hass):
    entry = MockConfigEntry(
        domain=UPSTREAM_DOMAIN,
        title="Old sensor",
        unique_id=DEVICE["device_id"],
        data={
            "device_id": DEVICE["device_id"],
            "host": DEVICE["host"],
            "local_key": FAKE_KEY,
            "type": "example",
        },
        options={"protocol_version": 3.4},
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.tuya_local_extended.config_flow.async_incompatibility",
        AsyncMock(return_value=None),
    ):
        result = await start(hass)
        result = await continue_flow(hass, result, next_step_id="extend_existing")
        assert result["reason"] == "no_importable_entries"
        result = await start(hass)
        result = await continue_flow(hass, result, next_step_id="add_sleeping")
        result = await continue_flow(hass, result, **DEVICE)
        assert result["reason"] == "ownership_conflict"
        await hass.config_entries.async_set_disabled_by(
            entry.entry_id, ConfigEntryDisabler.USER
        )
        result = await start(hass)
        result = await continue_flow(hass, result, next_step_id="extend_existing")
        result = await continue_flow(hass, result, upstream_entry=entry.entry_id)
        assert FAKE_KEY not in str(result["data_schema"])
        result = await continue_flow(
            hass, result, name="New sensor", host=DEVICE["host"], protocol="3.4"
        )
        result = await continue_flow(hass, result, profile_id="example_thermometer")
        result = await continue_flow(
            hass, result, enabled=False, wake_on_discovery=False
        )
        result = await continue_flow(hass, result, next_step_id="save_offline")
        with patch(
            "custom_components.tuya_local_extended.async_incompatibility",
            AsyncMock(return_value=None),
        ):
            result = await continue_flow(hass, result, action="save")
            await hass.async_block_till_done()
    assert result["result"].data["profile_id"] == "example_thermometer"
    assert result["result"].data["local_key"] == FAKE_KEY
    assert entry.disabled_by is ConfigEntryDisabler.USER
    assert entry.data["type"] == "example"


async def test_options_and_reconfigure_without_creating_an_entry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Garden sensor",
        unique_id=DEVICE["device_id"],
        minor_version=2,
        data={
            **{k: v for k, v in DEVICE.items() if k != "name"},
            "mappings": {"temperature": {"dp": "1", "scale": 0.1}},
            "enabled": False,
            "wake_on_discovery": False,
            "profile_id": "manual",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "enabled": False,
            "wake_on_discovery": False,
            "sleep_timeout": 900,
            "reconnect_min_interval": 1,
            "reconnect_max_interval": 1,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.settings.sleep_timeout == 900
    assert entry.runtime_data.settings.reconnect_min_interval == 1
    assert entry.runtime_data.settings.reconnect_max_interval == 1
    assert not entry.runtime_data.settings.enabled

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    result = await continue_flow(
        hass, result, name="New name", host="192.0.2.4", protocol="3.5"
    )
    result = await continue_flow(hass, result, profile_id="keep")
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.title == "New name"
    assert entry.data["host"] == "192.0.2.4"
    assert entry.data["protocol"] == "3.5"
    assert entry.data["local_key"] == FAKE_KEY
    assert entry.runtime_data.settings.sleep_timeout == 900
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
