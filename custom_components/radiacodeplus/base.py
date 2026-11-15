"""Shared base entity for RadiaCodePlus entities."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import RadiaCodeCoordinator, RadiaCodeData


class RadiaCodeEntity(CoordinatorEntity[RadiaCodeCoordinator]):
    """Base class: availability + device registry for all entities."""

    def __init__(
        self,
        coordinator: RadiaCodeCoordinator,
        entry: ConfigEntry,
        entity_key: str,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._entry = entry
        self._key = entity_key
        self._attr_unique_id = f"{entry.entry_id}-{entity_key}"

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device registry information."""
        info = self._coordinator.device_info
        return DeviceInfo(
            identifiers={(DOMAIN, self._coordinator.unique_id)},
            name=self._coordinator.device_name,
            manufacturer=MANUFACTURER,
            model=info.model if info else None,
            sw_version=info.firmware if info else None,
            connections={("bluetooth", self._entry.data["address"])},
        )

    async def async_update(self) -> None:
        """Refresh the entity state whenever the coordinator updates."""
        data: RadiaCodeData | None = self._coordinator.data
        if data is None or not self._coordinator.last_update_success:
            self._attr_available = False
            return
        self._attr_available = True
        self._update_state(data)

    def _update_state(self, data: RadiaCodeData) -> None:
        """Update the entity state; implemented by subclasses."""
        raise NotImplementedError
