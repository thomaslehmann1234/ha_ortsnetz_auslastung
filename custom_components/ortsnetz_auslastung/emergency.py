"""Explicit backup-power status mapping; missing telemetry never means off."""

from .const import (
    CONF_EMERGENCY_POWER_ACTIVE_STATES,
    CONF_EMERGENCY_POWER_ENABLED,
    CONF_EMERGENCY_POWER_ENTITY,
    CONF_EMERGENCY_POWER_INACTIVE_STATES,
    CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR,
    DEFAULT_EMERGENCY_ACTIVE_STATES,
    DEFAULT_EMERGENCY_INACTIVE_STATES,
)

UNKNOWN_STATES = {"", "unknown", "unavailable", "none"}


def status_values(values: list[str]) -> set[str]:
    """Compare explicit states without depending on capitalization or whitespace."""
    return {value.strip().casefold() for value in values}


def emergency_entity(data: dict) -> str | None:
    """Keep existing binary-sensor configurations enabled until explicitly disabled."""
    entity = data.get(CONF_EMERGENCY_POWER_ENTITY)
    return entity if data.get(CONF_EMERGENCY_POWER_ENABLED, bool(entity)) else None


def emergency_status(data: dict, value: str | None) -> bool | None:
    entity = emergency_entity(data)
    if not entity or value is None:
        return None
    state = value.strip().casefold()
    if state in UNKNOWN_STATES:
        return None
    if entity.startswith("binary_sensor."):
        active = {"on": True, "off": False}.get(state)
        if active is not None and data.get(CONF_EMERGENCY_POWER_INVERT_BINARY_SENSOR, False):
            return not active
        return active
    active = status_values(data.get(CONF_EMERGENCY_POWER_ACTIVE_STATES, DEFAULT_EMERGENCY_ACTIVE_STATES))
    inactive = status_values(data.get(CONF_EMERGENCY_POWER_INACTIVE_STATES, DEFAULT_EMERGENCY_INACTIVE_STATES))
    if state in active and state not in inactive:
        return True
    if state in inactive and state not in active:
        return False
    return None
