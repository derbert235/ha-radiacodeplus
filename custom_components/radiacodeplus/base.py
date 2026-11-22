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
        self._attr_extra_state_attributes = self._identity_attributes()
        if coordinator.data is not None:
            self._apply_data(coordinator.data)

    def _identity_attributes(self) -> dict[str, object]:
        """Expose the detector identity (name, model, firmware, serial) as attributes."""
        info = self.coordinator.device_info
        return {
            "device_name": self.coordinator.device_name,
            "model": info.model if info else None,
            "firmware": info.firmware if info else None,
            "serial_number": info.serial if info else None,
            "bluetooth_address": self._entry.data.get("address"),
            "device_online": self.coordinator.last_update_success,
            "data_buf_records": self.coordinator.data_buf_records,
        }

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
            serial_number=info.serial if info else None,
            connections={("bluetooth", self._entry.data["address"])},
        )

    @property
    def available(self) -> bool:
        """Stay available while the detector sleeps: entities keep the last
        known values instead of disappearing from the dashboard."""
        return self.coordinator.data is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Apply the newest coordinator data and write the state."""
        data: RadiaCodeData | None = self.coordinator.data
        if data is not None and self.coordinator.last_update_success:
            self._apply_data(data)
        # Keep the identity attributes fresh (firmware/serial arrive with the
        # first successful connection), without dropping entity-specific
        # attributes such as the spectrum counts.
        attributes = self._identity_attributes()
        attributes.update(self._attr_extra_state_attributes or {})
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Handle an explicit update request (generic entity update service)."""
        await self.coordinator.async_request_refresh()

    def _apply_data(self, data: RadiaCodeData) -> None:
        """Apply the measurements to the entity. Overridden by subclasses."""
