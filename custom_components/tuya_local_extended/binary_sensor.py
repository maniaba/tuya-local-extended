"""Low-battery and stale-data entities."""

from functools import partial

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ExtendedEntry
from .entity import CompanionEntity, read_measurement
from .low_power.state_machine import State
from .models import Kind


class CompanionBinarySensor(CompanionEntity, BinarySensorEntity):
    """Publish a validated boolean from the manager."""

    @property
    def is_on(self) -> bool | None:
        """Return the last published binary state."""
        return self._value if isinstance(self._value, bool) else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ExtendedEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add mapped low battery and opt-in stale diagnostic."""
    manager = entry.runtime_data
    stale = CompanionBinarySensor(
        manager, "data_stale", lambda: manager.status.state is State.STALE
    )
    stale._attr_entity_category = EntityCategory.DIAGNOSTIC
    stale._attr_entity_registry_enabled_default = False
    stale._attr_device_class = BinarySensorDeviceClass.PROBLEM
    entities = [stale]
    if Kind.LOW_BATTERY in manager.status.cache.mappings:
        battery = CompanionBinarySensor(
            manager,
            Kind.LOW_BATTERY,
            partial(read_measurement, manager, Kind.LOW_BATTERY),
        )
        battery._attr_device_class = BinarySensorDeviceClass.BATTERY
        entities.append(battery)
    async_add_entities(entities)
