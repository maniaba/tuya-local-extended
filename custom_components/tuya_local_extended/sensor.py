"""Read-only temperature, humidity, battery and communication sensors."""

from functools import partial

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ExtendedEntry
from .entity import CompanionEntity, EntityValue, read_measurement
from .models import Kind

_CLASSES = {
    Kind.TEMPERATURE: SensorDeviceClass.TEMPERATURE,
    Kind.HUMIDITY: SensorDeviceClass.HUMIDITY,
    Kind.BATTERY: SensorDeviceClass.BATTERY,
    Kind.BATTERY_STATUS: SensorDeviceClass.ENUM,
}


class CompanionSensor(CompanionEntity, SensorEntity):
    """Read a value projected from the manager."""

    @property
    def native_value(self) -> EntityValue:
        """Return the last published value."""
        return self._value


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ExtendedEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create only entities present in the configured mapping."""
    manager = entry.runtime_data
    sensors = []
    for mapping in manager.settings.mappings:
        if mapping.kind not in _CLASSES:
            continue
        sensor = CompanionSensor(
            manager, mapping.kind, partial(read_measurement, manager, mapping.kind)
        )
        sensor._attr_device_class = _CLASSES[mapping.kind]
        if mapping.choices:
            sensor._attr_options = list(mapping.choices)
        else:
            sensor._attr_state_class = SensorStateClass.MEASUREMENT
            sensor._attr_native_unit_of_measurement = mapping.unit or PERCENTAGE
        sensors.append(sensor)

    diagnostics = (
        (
            "last_report",
            lambda: manager.status.cache.last_report,
            SensorDeviceClass.TIMESTAMP,
            None,
        ),
        (
            "last_connection",
            lambda: manager.status.cache.last_contact,
            SensorDeviceClass.TIMESTAMP,
            None,
        ),
        ("connection_state", lambda: manager.status.state.value, None, None),
        (
            "sleep_timeout",
            lambda: manager.settings.sleep_timeout,
            SensorDeviceClass.DURATION,
            UnitOfTime.SECONDS,
        ),
        ("last_ip", lambda: manager.status.cache.host, None, None),
        ("validated_protocol", lambda: manager.status.cache.protocol, None, None),
        ("failed_connections", lambda: manager.status.failures, None, None),
        ("last_error", lambda: manager.status.last_error or "none", None, None),
    )
    for key, value, device_class, unit in diagnostics:
        sensor = CompanionSensor(manager, key, value)
        sensor._attr_entity_category = EntityCategory.DIAGNOSTIC
        sensor._attr_entity_registry_enabled_default = False
        sensor._attr_device_class = device_class
        sensor._attr_native_unit_of_measurement = unit
        sensors.append(sensor)
    async_add_entities(sensors)
