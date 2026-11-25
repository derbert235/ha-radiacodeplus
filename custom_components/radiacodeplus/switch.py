"""Switch entities for RadiaCodePlus (indicator LED)."""

from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .base import RadiaCodeEntity
from .const import DEV_CTRL_LIGHT, DOMAIN
from .coordinator import RadiaCodeCoordinator, RadiaCodeData
from .protocol import RadiaCodeError

LOGGER = logging.getLogger(__name__)


class RadiaCodeLightSwitch(RadiaCodeEntity, SwitchEntity):
    """Switch for the radiation / transmit indicator LED.

    Only created on devices whose firmware exposes the DEVICE_CTRL
    register (detected during the connection probe).  The state is the
    LIGHT bit of that register; turning the switch on or off performs a
    read-modify-write that preserves all other control bits.
    """

    _attr_translation_key = "indicator_led"

    def __init__(
        self,
        coordinator: RadiaCodeCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, entry, "indicator_led")

    @property
    def icon(self) -> str:
        """Reflect the LED state in the icon."""
        return "mdi:led-on" if self.is_on else "mdi:led-off"

    def _apply_data(self, data: RadiaCodeData) -> None:
        ctrl = data.device_ctrl
        self._attr_is_on = bool(ctrl & DEV_CTRL_LIGHT) if ctrl is not None else None

    async def async_turn_on(self, **kwargs: object) -> None:
        """Turn the indicator LED on."""
        try:
            await self.coordinator.set_light(True)
        except RadiaCodeError as err:
            LOGGER.warning("Could not turn the indicator LED on: %s", err)
            raise HomeAssistantError(
                f"Could not turn the indicator LED on: {err}"
            ) from err

    async def async_turn_off(self, **kwargs: object) -> None:
        """Turn the indicator LED off."""
        try:
            await self.coordinator.set_light(False)
        except RadiaCodeError as err:
            LOGGER.warning("Could not turn the indicator LED off: %s", err)
            raise HomeAssistantError(
                f"Could not turn the indicator LED off: {err}"
            ) from err


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the indicator LED switch (firmware-dependent)."""
    coordinator: RadiaCodeCoordinator = hass.data[DOMAIN][entry.entry_id]
    info = coordinator.device_info
    if info is None or not info.has_device_ctrl:
        return
    async_add_entities([RadiaCodeLightSwitch(coordinator, entry)])
