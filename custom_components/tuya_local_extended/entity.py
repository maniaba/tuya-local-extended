"""Shared push entity for a single companion measurement or diagnostic."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .manager import Manager
from .models import Kind, Value

type EntityValue = Value | datetime | int | None


class CompanionEntity(Entity):
    """Publish meaningful entity changes from a single manager."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, manager: Manager, key: str, read_value: Callable[[], EntityValue]
    ) -> None:
        self.manager = manager
        self._attr_unique_id = f"{manager.settings.device_id}:{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, manager.settings.device_id)},
            name=manager.entry.title,
        )
        self._read_value = read_value
        self._value: EntityValue = None

    @callback
    def _handle_change(self) -> None:
        old = self._value, self.available
        self._read()
        if old != (self._value, self.available):
            self.async_write_ha_state()

    def _read(self) -> None:
        self._value = self._read_value()
        self._attr_available = self._value is not None

    async def async_added_to_hass(self) -> None:
        """Subscribe after registry initialization."""
        await super().async_added_to_hass()
        self._read()
        self.async_on_remove(self.manager.subscribe(self._handle_change))


def read_measurement(manager: Manager, kind: Kind) -> EntityValue:
    """Return the currently visible measurement for a single role."""
    return manager.status.visible(manager.hass.loop.time()).get(kind)
