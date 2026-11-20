"""Binary sensor entities (alarm levels) for RadiaCodePlus."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .base import RadiaCodeEntity
from .coordinator import RadiaCodeCoordinator, RadiaCodeData


class RadiaCodeAlarmBinarySensor(RadiaCodeEntity, BinarySensorEntity):
    """Alarm level 1 / 2 based on the device's configured thresholds."""

    def __init__(
        self,
        coordinator: RadiaCodeCoordinator,
        entry: ConfigEntry,
        level: int,
    ) -> None:
        """Initialize the binary sensor."""
        key = f"alarm_level_{level}"
        self._level = level
        super().__init__(coordinator, entry, key)
        self._attr_translation_key = key

    def _apply_data(self, data: RadiaCodeData) -> None:
        if self._level == 1:
            self._attr_is_on = data.alarm_level_1
        else:
            self._attr_is_on = data.alarm_level_2


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the alarm binary sensors.

    Always created (10 entities per device). If the firmware does not report
    alarm thresholds, the sensors simply stay in state "unknown" instead of
    missing from the entity list.
    """
    coordinator: RadiaCodeCoordinator = hass.data["radiacodeplus"][entry.entry_id]
    async_add_entities(
        RadiaCodeAlarmBinarySensor(coordinator, entry, level) for level in (1, 2)
    )
