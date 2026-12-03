"""Exercise optional Smart Life onboarding through Home Assistant's GUI flow."""

from threading import get_ident
from unittest.mock import AsyncMock, Mock, patch

import probatio as vol
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tuya_local_extended.cloud_setup import (
    CloudDevice,
    SmartLifeError,
    SmartLifeSetup,
)
from custom_components.tuya_local_extended.const import DOMAIN, UPSTREAM_DOMAIN

USER_CODE = "TstC83"
QR_TOKEN = "test-qr-token"
LOCAL_KEY = "fixture_" + "key_only"
OTHER_KEY = "fixture_" + "key_else"
SENSOR = CloudDevice("cloud_fixture_sensor", "Garden sensor", LOCAL_KEY, "test_product")
OTHER = CloudDevice("cloud_fixture_other", "Hall sensor", OTHER_KEY)


@pytest.fixture
async def smartlife_backend(monkeypatch):
    """Supply two cloud devices without account access or live network calls."""
    loop_thread = get_ident()

    request = Mock(return_value=QR_TOKEN)
    devices = Mock(return_value=(SENSOR, OTHER))

    # The Home Assistant harness executes bare Mock targets inline.
    def request_code(_setup, user_code):
        assert get_ident() != loop_thread
        return request(user_code)

    def list_devices(_setup, user_code, qr_token):
        assert get_ident() != loop_thread
        return devices(user_code, qr_token)

    monkeypatch.setattr(SmartLifeSetup, "request_code", request_code)
    monkeypatch.setattr(SmartLifeSetup, "devices", list_devices)
    return request, devices


async def advance(hass, result, **data):
    """Submit a form or select an option through the data-entry flow manager."""
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def open_smartlife(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert "smartlife" in result["menu_options"]
    return await advance(hass, result, next_step_id="smartlife")


async def open_device_selector(hass):
    result = await open_smartlife(hass)
    result = await advance(hass, result, user_code=USER_CODE)
    assert result["step_id"] == "smartlife_scan"
    result = await advance(hass, result)
    assert result["step_id"] == "smartlife_device"
    return result


async def connection_details(hass, result):
    return await advance(
        hass, result, name=SENSOR.name, host="192.0.2.33", protocol="3.4"
    )


async def test_smartlife_discovery_then_offline_local_registration(
    hass, smartlife_backend
):
    request, devices = smartlife_backend
    form = await open_smartlife(hass)
    assert form["step_id"] == "smartlife"
    request.assert_not_called()
    assert not hass.config_entries.async_entries(DOMAIN)

    scan = await advance(hass, form, user_code=USER_CODE)
    assert scan["step_id"] == "smartlife_scan"
    ((qr_field, qr),) = scan["data_schema"].schema.items()
    assert qr_field.schema == "qr_code"
    assert qr.serialize()["selector"]["qr_code"]["data"] == (
        f"tuyaSmart--qrLogin?token={QR_TOKEN}"
    )
    assert USER_CODE not in str(qr.serialize())
    assert LOCAL_KEY not in str(qr.serialize())
    devices.assert_not_called()

    choices = await advance(hass, scan)
    assert choices["step_id"] == "smartlife_device"
    request.assert_called_once_with(USER_CODE)
    devices.assert_called_once_with(USER_CODE, QR_TOKEN)
    assert not hass.config_entries.async_entries(DOMAIN)
    assert LOCAL_KEY not in str(choices)
    assert OTHER_KEY not in str(choices)
    assert USER_CODE not in str(choices)
    assert QR_TOKEN not in str(choices)

    connection = await advance(hass, choices, cloud_device=SENSOR.device_id)
    assert connection["step_id"] == "connection"
    fields = {marker.schema: marker for marker in connection["data_schema"].schema}
    assert "device_id" not in fields
    assert fields["name"].description["suggested_value"] == SENSOR.name
    assert fields["product_id"].description["suggested_value"] == SENSOR.product_id
    assert isinstance(fields["local_key"], vol.Optional)
    assert not fields["local_key"].description
    key_selector = connection["data_schema"].schema[fields["local_key"]]
    assert key_selector.serialize()["selector"]["text"]["type"] == "password"
    assert LOCAL_KEY not in str(connection)
    with pytest.raises(InvalidData):
        await advance(
            hass,
            connection,
            name=SENSOR.name,
            host="192.0.2.33",
            protocol="3.4",
            device_id=OTHER.device_id,
        )

    profile = await connection_details(hass, connection)
    assert profile["step_id"] == "profile"
    mapping = await advance(hass, profile, profile_id="manual")
    sleep = await advance(hass, mapping, temperature="1", temperature_scale=0.1)
    verification = await advance(hass, sleep, enabled=False, wake_on_discovery=False)
    confirmation = await advance(hass, verification, next_step_id="save_offline")
    assert LOCAL_KEY not in str(confirmation)
    with patch("custom_components.tuya_local_extended.manager.async_probe") as probe:
        created = await advance(hass, confirmation, action="save")
        await hass.async_block_till_done()
    probe.assert_not_called()
    assert created["type"] is FlowResultType.CREATE_ENTRY
    entry = created["result"]
    assert entry.title == SENSOR.name
    assert entry.unique_id == SENSOR.device_id
    assert entry.data["local_key"] == LOCAL_KEY
    assert entry.data["product_id"] == SENSOR.product_id
    assert entry.data["host"] == "192.0.2.33"
    assert entry.data["protocol"] == "3.4"
    assert entry.data["mappings"]["temperature"]["scale"] == 0.1
    assert USER_CODE not in str(entry.data)
    assert QR_TOKEN not in str(entry.data)
    assert OTHER_KEY not in str(entry.data)
    assert OTHER.device_id not in str(entry.data)


@pytest.mark.parametrize(
    ("existing_domain", "reason"),
    [(DOMAIN, "already_configured"), (UPSTREAM_DOMAIN, "ownership_conflict")],
)
async def test_smartlife_device_ownership_rules(
    hass, smartlife_backend, existing_domain, reason
):
    existing = MockConfigEntry(
        domain=existing_domain,
        title="Configured sensor",
        unique_id=SENSOR.device_id,
        data={"device_id": SENSOR.device_id},
    )
    existing.add_to_hass(hass)
    with patch(
        "custom_components.tuya_local_extended.config_flow.async_incompatibility",
        AsyncMock(return_value=None),
    ):
        choices = await open_device_selector(hass)
        result = await advance(hass, choices, cloud_device=SENSOR.device_id)
        assert result["step_id"] == "connection"
        result = await connection_details(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert hass.config_entries.async_entries(existing_domain) == [existing]


async def test_qr_request_failure_can_be_retried(hass, smartlife_backend):
    request, devices = smartlife_backend
    request.side_effect = [SmartLifeError("cloud_unavailable"), QR_TOKEN]
    form = await open_smartlife(hass)
    failed = await advance(hass, form, user_code=USER_CODE)
    assert failed["step_id"] == "smartlife"
    assert failed["errors"] == {"base": "cloud_unavailable"}
    assert USER_CODE not in str(failed)
    assert not hass.config_entries.async_entries(DOMAIN)
    devices.assert_not_called()

    retried = await advance(hass, failed, user_code=USER_CODE)
    assert retried["step_id"] == "smartlife_scan"
    assert request.call_count == 2


async def test_failed_scan_starts_a_fresh_qr_challenge(hass, smartlife_backend):
    request, devices = smartlife_backend
    new_token = "replacement-qr-token"
    request.side_effect = [QR_TOKEN, new_token]
    devices.side_effect = [SmartLifeError("cloud_login_failed"), (SENSOR,)]
    form = await open_smartlife(hass)
    scan = await advance(hass, form, user_code=USER_CODE)
    failed = await advance(hass, scan)
    assert failed["step_id"] == "smartlife"
    assert failed["errors"] == {"base": "cloud_login_failed"}
    assert USER_CODE not in str(failed)
    assert QR_TOKEN not in str(failed)
    assert not hass.config_entries.async_entries(DOMAIN)

    scan = await advance(hass, failed, user_code=USER_CODE)
    choices = await advance(hass, scan)
    assert choices["step_id"] == "smartlife_device"
    assert devices.call_args_list[0].args == (USER_CODE, QR_TOKEN)
    assert devices.call_args_list[1].args == (USER_CODE, new_token)


async def test_no_eligible_cloud_devices_aborts_registration(hass, smartlife_backend):
    _, devices = smartlife_backend
    devices.return_value = ()
    form = await open_smartlife(hass)
    scan = await advance(hass, form, user_code=USER_CODE)
    result = await advance(hass, scan)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cloud_no_devices"
    assert not hass.config_entries.async_entries(DOMAIN)
