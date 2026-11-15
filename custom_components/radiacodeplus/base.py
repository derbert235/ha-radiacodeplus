"""Shared base entity for RadiaCodePlus entities."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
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
        self._attr_has_entity_name = True
        if coordinator.data is not None:
            self._apply_data(coordinator.data)

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device registry information."""
        info = self.coordinator.device_info
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.unique_id)},
            name=self.coordinator.device_name,
            manufacturer=MANUFACTURER,
            model=info.model if info else None,
            sw_version=info.firmware if info else None,
            connections={("bluetooth", self._entry.data["address"])},
        )

    @property
    def available(self) -> bool:
        """Available as soon as the coordinator has valid data."""
        return self.coordinator.last_update_success and self.coordinator.data is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Apply the newest coordinator data and write the state."""
        data: RadiaCodeData | None = self.coordinator.data
        if data is not None and self.coordinator.last_update_success:
            self._apply_data(data)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Handle an explicit update request (generic entity update service)."""
        await self.coordinator.async_request_refresh()

    def _apply_data(self, data: RadiaCodeData) -> None:
        """Apply the measurements to the entity. Overridden by subclasses."""
