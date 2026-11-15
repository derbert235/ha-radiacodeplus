"""Button entities for RadiaCodePlus (reset actions)."""

from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .base import RadiaCodeEntity
from .const import DOMAIN
from .coordinator import RadiaCodeCoordinator
from .protocol import RadiaCodeError

LOGGER = logging.getLogger(__name__)

BUTTONS = ("reset_dose", "reset_spectrum")


class RadiaCodeResetButton(RadiaCodeEntity, ButtonEntity):
    """A button that triggers a reset action on the device."""

    def __init__(
        self,
        coordinator: RadiaCodeCoordinator,
        entry: ConfigEntry,
        action: str,
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, entry, action)
        self._action = action
        self._attr_translation_key = action

    async def async_press(self) -> None:
        """Press the button."""
        try:
            if self._action == "reset_dose":
                await self._coordinator.reset_dose()
            elif self._action == "reset_spectrum":
                await self._coordinator.reset_spectrum()
        except RadiaCodeError as err:
            LOGGER.warning("Reset action failed: %s", err)
            raise HomeAssistantError(f"RadiaCode reset failed: {err}") from err


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the reset buttons."""
    coordinator: RadiaCodeCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        RadiaCodeResetButton(coordinator, entry, action) for action in BUTTONS
    )
