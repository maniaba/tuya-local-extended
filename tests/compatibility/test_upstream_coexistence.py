"""Exercise the companion with a genuine, unmodified upstream checkout."""

import asyncio
import importlib
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import tinytuya
import yaml
from homeassistant import loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest import MonkeyPatch, fixture, skip
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tuya_local_extended import compat, manager
from custom_components.tuya_local_extended.compat import (
    SUPPORTED_UPSTREAM_COMMIT,
    SUPPORTED_UPSTREAM_VERSION,
    TINYTUYA_REQUIREMENT,
)
from custom_components.tuya_local_extended.low_power.transport import ProbeResult

UPSTREAM = "tuya_local"
DOMAIN = "tuya_local_extended"
SWITCH_ID = "switch-test-device"
SENSOR_ID = "sensor-test-device"
TEST_KEY = "test-key-16bytes"


def test_published_matrix_matches_runtime_compatibility_guard() -> None:
    """Keep the declared release and tested commit aligned with runtime."""
    matrix_path = Path(__file__).resolve().parents[2] / "compatibility.yaml"
    matrix = yaml.safe_load(matrix_path.read_text(encoding="utf-8"))
    (stable,) = matrix["supported_versions"]
    assert stable["version"] == SUPPORTED_UPSTREAM_VERSION
    assert stable["commit"] == SUPPORTED_UPSTREAM_COMMIT
    assert TINYTUYA_REQUIREMENT == f"tinytuya=={stable['tinytuya']}"


@fixture
def upstream_checkout(monkeypatch: MonkeyPatch) -> Path:
    value = os.environ.get("TUYA_LOCAL_TEST_CHECKOUT")
    if value is None:
        skip("Set TUYA_LOCAL_TEST_CHECKOUT to run against an upstream checkout")
    checkout = Path(value).resolve()
    assert (checkout / "custom_components" / UPSTREAM / "manifest.json").is_file()
    monkeypatch.syspath_prepend(str(checkout))
    return checkout


async def test_upstream_switch_survives_companion_lifecycle(
    upstream_checkout: Path, hass: HomeAssistant, monkeypatch: MonkeyPatch
) -> None:
    """Keep registry IDs and the upstream communication and options behavior."""
    loader.async_clear_custom_components_cache(hass)
    upstream = importlib.import_module(f"custom_components.{UPSTREAM}")
    device_module = importlib.import_module(f"custom_components.{UPSTREAM}.device")
    flow = importlib.import_module(f"custom_components.{UPSTREAM}.config_flow")
    methods = {
        name: getattr(device_module.TuyaLocalDevice, name)
        for name in (
            "async_refresh",
            "_reset_cached_state",
            "_rotate_api_protocol_version",
        )
    }
    monkeypatch.setattr(upstream, "async_start_discovery", AsyncMock())
    monkeypatch.setattr(device_module.TuyaLocalDevice, "start", Mock())
    status = Mock(return_value={"dps": {"1": True}})

    class UpstreamDevice(tinytuya.Device):
        def status(self) -> dict[str, object]:
            return status()

    monkeypatch.setattr(
        device_module, "tinytuya", SimpleNamespace(Device=UpstreamDevice)
    )

    switch_entry = MockConfigEntry(
        domain=UPSTREAM,
        title="Standard switch",
        unique_id=SWITCH_ID,
        version=flow.ConfigFlowHandler.VERSION,
        minor_version=flow.ConfigFlowHandler.MINOR_VERSION,
        data={
            "device_id": SWITCH_ID,
            "host": "192.0.2.1",
            "local_key": TEST_KEY,
            "poll_only": True,
            "protocol_version": "auto",
            "type": "simple_switch",
        },
    )
    switch_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(switch_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    (switch_entity,) = er.async_entries_for_config_entry(
        registry, switch_entry.entry_id
    )
    entity_id = switch_entity.entity_id
    assert hass.states.get(entity_id).state == "on"
    assert switch_entity.device_id is not None
    switch_record = devices.async_get(switch_entity.device_id)
    assert switch_record is not None
    assert (UPSTREAM, SWITCH_ID) in switch_record.identifiers
    existing_config = dict(switch_entry.data)
    existing_options = dict(switch_entry.options)
    switch = hass.data[UPSTREAM][SWITCH_ID]["device"]
    upstream_integration = await loader.async_get_integration(hass, UPSTREAM)
    if upstream_integration.version != SUPPORTED_UPSTREAM_VERSION:
        assert await compat.async_incompatibility(hass) == "unvalidated_version"
        # Evaluate the candidate after startup safely rejects it. Production
        # keeps the supported release until the matrix is reviewed.
        monkeypatch.setattr(
            compat, "SUPPORTED_UPSTREAM_VERSION", str(upstream_integration.version)
        )

    received = asyncio.Event()

    async def report(*_args: object) -> ProbeResult:
        received.set()
        return ProbeResult(values={"1": 235}, protocol="3.4", authenticated=True)

    monkeypatch.setattr(manager, "async_probe", report)
    companion_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Companion sensor",
        unique_id=SENSOR_ID,
        version=1,
        minor_version=2,
        data={
            "device_id": SENSOR_ID,
            "host": "192.0.2.2",
            "local_key": TEST_KEY,
            "protocol": "3.4",
            "mappings": {"temperature": {"dp": "1", "scale": 0.1, "unit": "°C"}},
            "profile_id": "manual",
            "enabled": True,
            "wake_on_discovery": False,
        },
    )
    companion_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(companion_entry.entry_id)
    await asyncio.wait_for(received.wait(), timeout=5)
    await hass.async_block_till_done()
    companion_entities = er.async_entries_for_config_entry(
        registry, companion_entry.entry_id
    )
    assert any(
        (state := hass.states.get(entity.entity_id)) is not None
        and state.state == "23.5"
        for entity in companion_entities
    )

    assert hass.data[UPSTREAM][SWITCH_ID]["device"] is switch
    assert hass.states.get(entity_id).state == "on"
    assert dict(switch_entry.data) == existing_config
    assert dict(switch_entry.options) == existing_options

    for name, original in methods.items():
        assert getattr(device_module.TuyaLocalDevice, name) is original

    options = await hass.config_entries.options.async_init(switch_entry.entry_id)
    assert options["type"] == FlowResultType.FORM
    assert options["step_id"] == "user"

    status.side_effect = OSError("simulated connection loss")
    await switch.async_refresh()
    assert not switch.has_returned_state
    assert switch.get_property("1") is None

    switch._api_protocol_working = False
    original_protocol = switch._api.version
    status.side_effect = [OSError("simulated protocol mismatch"), {"dps": {"1": False}}]
    await switch.async_refresh()
    assert switch._api.version != original_protocol
    assert switch.has_returned_state
    assert switch.get_property("1") is False

    assert await hass.config_entries.async_unload(companion_entry.entry_id)
    assert switch_entry.state is ConfigEntryState.LOADED
    assert registry.async_get(entity_id) is switch_entity
    assert devices.async_get(switch_record.id) is switch_record
    assert dict(switch_entry.data) == existing_config
    assert dict(switch_entry.options) == existing_options

    with monkeypatch.context() as incompatible:
        incompatible.setitem(upstream_integration.manifest, "version", "2099.1.0")
        assert not await hass.config_entries.async_setup(companion_entry.entry_id)
        assert companion_entry.state is ConfigEntryState.SETUP_ERROR
        assert switch_entry.state is ConfigEntryState.LOADED
        assert ir.async_get(hass).async_get_issue(DOMAIN, "upstream_compatibility")
