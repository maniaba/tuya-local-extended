"""Set up and unload independently owned Tuya sensors."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
)
from homeassistant.const import CONF_NAME, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .compat import async_incompatibility
from .const import DOMAIN, UPSTREAM_DOMAIN
from .manager import Manager, Runtime, cache_store
from .models import Settings, ValidationError
from .profiles.loader import load_profiles

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)
ENTRY_VERSION = 1
ENTRY_MINOR_VERSION = 2

type ExtendedEntry = ConfigEntry[Manager]


@callback
def runtime_for(hass: HomeAssistant) -> Runtime:
    """Get shared limits even when a config flow precedes integration setup."""
    runtime = hass.data.get(DOMAIN)
    if runtime is None:
        runtime = hass.data[DOMAIN] = Runtime(hass)
    return runtime


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Watch upstream ownership without importing or modifying the integration."""
    runtime = runtime_for(hass)

    @callback
    def entry_changed(change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if entry.domain == UPSTREAM_DOMAIN:
            runtime.refresh_ownership()

    unsubscribe = async_dispatcher_connect(
        hass, SIGNAL_CONFIG_ENTRY_CHANGED, entry_changed
    )

    async def stop(event: Event) -> None:
        unsubscribe()
        for device_id in tuple(runtime.initial_reports):
            runtime.take_report(device_id)
        if runtime.discovery is not None:
            runtime.discovery.close()
        await asyncio.gather(
            *(manager.async_stop() for manager in runtime.devices.values())
        )

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ExtendedEntry) -> bool:
    """Restore cache and set up entities without waiting for a network response."""
    if await async_incompatibility(hass):
        ir.async_create_issue(
            hass,
            DOMAIN,
            "upstream_compatibility",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="upstream_compatibility",
        )
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="upstream_compatibility"
        )
    ir.async_delete_issue(hass, DOMAIN, "upstream_compatibility")
    try:
        settings = Settings.from_dict({**entry.data, **entry.options})
    except ValidationError:
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="invalid_settings"
        ) from None
    runtime = runtime_for(hass)
    if settings.device_id in runtime.devices or settings.device_id in runtime.testing:
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="device_busy")
    manager = Manager(hass, entry, runtime, settings)
    runtime.devices[settings.device_id] = manager
    entry.runtime_data = manager
    setup_ok = False
    try:
        await manager.async_restore()
        if report := runtime.take_report(settings.device_id):
            manager.seed(report)
        if settings.product_id:
            profiles, _ = await hass.async_add_executor_job(
                load_profiles, Path(hass.config.path(DOMAIN, "devices"))
            )
            manager.profiles = tuple(
                profile
                for profile in profiles.values()
                if settings.product_id in profile.products
            )
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        await runtime.sync_discovery()
        manager.start()
        setup_ok = True
    finally:
        if not setup_ok:
            runtime.devices.pop(settings.device_id, None)
            await manager.async_stop()
            await runtime.sync_discovery()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ExtendedEntry) -> bool:
    """Unload entities and drain any bounded connection before releasing ownership."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    manager = entry.runtime_data
    await manager.async_stop()
    manager.runtime.devices.pop(manager.settings.device_id, None)
    await manager.runtime.sync_discovery()
    ir.async_delete_issue(hass, DOMAIN, f"ownership_{entry.entry_id}")
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ExtendedEntry) -> None:
    """Remove only this companion entry's measurement store."""
    await cache_store(hass, entry.entry_id).async_remove()
    ir.async_delete_issue(hass, DOMAIN, f"ownership_{entry.entry_id}")


async def async_migrate_entry(hass: HomeAssistant, entry: ExtendedEntry) -> bool:
    """Accept version one entries and fill in missing alpha metadata."""
    if entry.version != ENTRY_VERSION:
        return False
    if entry.minor_version < ENTRY_MINOR_VERSION:
        data = dict(entry.data)
        data.setdefault("profile_id", "manual")
        data.pop(CONF_NAME, None)
        hass.config_entries.async_update_entry(
            entry, data=data, minor_version=ENTRY_MINOR_VERSION
        )
    return True
