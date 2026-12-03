"""Exercise wake polling, limits and reservation release."""

import asyncio
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant

from custom_components.tuya_local_extended import manager
from custom_components.tuya_local_extended.low_power.transport import Error, ProbeResult
from custom_components.tuya_local_extended.manager import CaptureResult, Runtime
from custom_components.tuya_local_extended.models import Settings

_SETTINGS = Settings.from_dict(
    {
        "device_id": "test_device",
        "host": "192.0.2.40",
        "local_key": "fixture_" + "test_key",
        "protocol": "3.4",
        "mappings": {"temperature": {"dp": 1}},
    }
)


async def test_capture_reserves_device_until_verified_dps(
    hass: HomeAssistant, monkeypatch
):
    runtime = Runtime(hass)
    started = asyncio.Event()
    ready = asyncio.Event()
    tried = 0

    async def reply(*_args):
        nonlocal tried
        tried += 1
        if tried == 1:
            started.set()
            await ready.wait()
            return ProbeResult(error=Error.TIMEOUT)
        return ProbeResult({"1": 300, "2": 24}, "3.4", authenticated=True)

    monkeypatch.setattr(manager, "async_probe", reply)
    monkeypatch.setattr(manager, "DPS_CAPTURE_INTERVAL", 0.005)
    task = asyncio.create_task(runtime.capture(_SETTINGS))
    await asyncio.wait_for(started.wait(), timeout=1)
    assert await runtime.test(_SETTINGS) is None
    assert await runtime.capture(_SETTINGS) == CaptureResult(None, 0)
    ready.set()
    result = await asyncio.wait_for(task, timeout=1)
    assert result == CaptureResult(
        ProbeResult({"1": 300, "2": 24}, "3.4", authenticated=True), 2
    )
    assert not runtime.testing and not runtime.devices


async def test_capture_expires_waiting_for_available_worker(hass, monkeypatch):
    runtime = Runtime(hass)
    runtime.slots = asyncio.Semaphore(0)
    probe = AsyncMock()
    monkeypatch.setattr(manager, "async_probe", probe)
    monkeypatch.setattr(manager, "DPS_CAPTURE_SECONDS", 0.01)
    assert await runtime.capture(_SETTINGS) == CaptureResult(
        ProbeResult(error=Error.TIMEOUT), 0
    )
    probe.assert_not_awaited()
    assert not runtime.testing


async def test_cancelled_capture_releases_its_reservation(hass, monkeypatch):
    runtime = Runtime(hass)
    started = asyncio.Event()

    async def stalled(*_args):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(manager, "async_probe", stalled)
    task = asyncio.create_task(runtime.capture(_SETTINGS))
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    assert not runtime.testing
