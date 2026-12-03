"""Diagnostics without credentials, network addresses or identifiable readings."""

from homeassistant.core import HomeAssistant

from . import ExtendedEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ExtendedEntry
) -> dict:
    """Return operational data and omit input data wholesale."""
    manager = getattr(entry, "runtime_data", None)
    if manager is None:
        return {"entry_state": entry.state.name}
    state = manager.status
    return {
        "entry_state": entry.state.name,
        "connection_state": state.state.value,
        "validated_protocol": state.cache.protocol,
        "failures": state.failures,
        "last_error": state.last_error,
        "last_report": state.cache.last_report,
        "last_connection": state.cache.last_contact,
        "measurement_roles": sorted(state.cache.mappings),
        "sleep_timeout": manager.settings.sleep_timeout,
        "passive_discovery_running": manager.runtime.discovery is not None,
        "wake_hints": manager.wake_hints,
        "last_wake_hint": manager.last_wake_hint,
    }
