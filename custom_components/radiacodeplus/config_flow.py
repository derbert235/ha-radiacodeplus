"""Config flow for the RadiaCodePlus integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithConfigEntry,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback

from .const import (
    CONF_BATTERY_INTERVAL,
    CONF_DOSE_UNIT,
    CONF_NAME,
    CONF_POLL_INTERVAL,
    CONF_SPECTRUM_INTERVAL,
    CONF_SYNC_TIME,
    DEFAULT_BATTERY_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_SPECTRUM_INTERVAL,
    DOMAIN,
    DOSE_UNIT_UR,
    DOSE_UNIT_USV,
    MAX_BATTERY_INTERVAL,
    MAX_POLL_INTERVAL,
    MAX_SPECTRUM_INTERVAL,
    MIN_BATTERY_INTERVAL,
    MIN_POLL_INTERVAL,
    MIN_SPECTRUM_INTERVAL,
    SERVICE_UUID,
)

LOGGER = logging.getLogger(__name__)

_MANUAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ADDRESS): str,
        vol.Optional(CONF_NAME, default=""): str,
        vol.Optional(CONF_POLL_INTERVAL, default=DEFAULT_POLL_INTERVAL): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_POLL_INTERVAL, max=MAX_POLL_INTERVAL)
        ),
    }
)


def _is_radiacode(advertisement: BluetoothServiceInfoBleak) -> bool:
    """Match all RadiaCode-10x advertisements (RC-100, RC-101, RC-103, ...)."""
    name = (advertisement.name or "").lower()
    return SERVICE_UUID in advertisement.service_uuids or name.startswith(
        ("radiacode", "rc-", "rc1", "rc2", "rc3")
    )


class RadiaCodePlusConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for RadiaCodePlus."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._discovery_address: str | None = None
        self._discovery_name: str = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> RadiaCodePlusOptionsFlow:
        """Return the options flow handler."""
        return RadiaCodePlusOptionsFlow(config_entry)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle automatic discovery via Home Assistant's Bluetooth stack."""
        await self.async_set_unique_id(discovery_info.address.lower())
        self._abort_if_unique_id_configured()

        # BLE devices rotate their advertised address (RRA) and different OS/
        # adapters report different addresses. If the same detector is seen
        # under a new address, refresh the existing entry instead of creating
        # a duplicate that competes for the one allowed BLE connection.
        name = (discovery_info.name or "").lower()
        if name:
            for entry in self._existing_entries():
                entry_names = {
                    entry.data.get(CONF_NAME, "").lower(),
                    (entry.title or "").lower(),
                }
                if name in entry_names:
                    if (
                        entry.data.get(CONF_ADDRESS, "").lower()
                        != discovery_info.address.lower()
                    ):
                        LOGGER.info(
                            "RadiaCode %s discovered under new address %s, "
                            "updating the existing entry",
                            name,
                            discovery_info.address,
                        )
                        self.hass.config_entries.async_update_entry(
                            entry,
                            data={
                                **entry.data,
                                CONF_ADDRESS: discovery_info.address,
                            },
                        )
                    return self.async_abort(reason="already_configured")

        self._discovery_address = discovery_info.address
        self._discovery_name = discovery_info.name or "RadiaCode"
        self.context["title_placeholders"] = {"name": self._discovery_name}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask the user to confirm the discovered device."""
        if user_input is not None:
            return self._create_entry(
                address=self._discovery_address,
                name=user_input.get(CONF_NAME) or self._discovery_name,
                poll_interval=user_input.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
            )

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_NAME, default=self._discovery_name): str,
                    vol.Optional(
                        CONF_POLL_INTERVAL, default=DEFAULT_POLL_INTERVAL
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_POLL_INTERVAL, max=MAX_POLL_INTERVAL),
                    ),
                }
            ),
            description_placeholders={"name": self._discovery_name},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle manual setup (useful with ESPHome Bluetooth proxies)."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip()
            await self.async_set_unique_id(address.lower())
            self._abort_if_unique_id_configured()
            return self._create_entry(
                address=address,
                name=user_input.get(CONF_NAME) or "RadiaCode",
                poll_interval=user_input.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
            )

        already_known = [
            (info.address, info.name)
            for info in async_discovered_service_info(self.hass, connectable=True)
            if _is_radiacode(info)
            and not self._entry_already_configured(info.address)
        ]
        if already_known:
            description = "\n".join(f"{name} ({address})" for address, name in already_known)
        else:
            description = ""

        return self.async_show_form(
            step_id="user",
            data_schema=_MANUAL_SCHEMA,
            description_placeholders={"known_devices": description},
        )

    def _entry_already_configured(self, address: str) -> bool:
        return any(
            entry.data.get(CONF_ADDRESS, "").lower() == address.lower()
            for entry in self._existing_entries()
        )

    def _existing_entries(self) -> list[Any]:
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        ]

    def _create_entry(self, address: str, name: str, poll_interval: int) -> ConfigFlowResult:
        return self.async_create_entry(
            title=name,
            data={
                CONF_ADDRESS: address,
                CONF_NAME: name,
                CONF_POLL_INTERVAL: poll_interval,
            },
        )


class RadiaCodePlusOptionsFlow(OptionsFlowWithConfigEntry):
    """Handle integration options (poll intervals, dose unit, time sync)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_POLL_INTERVAL,
                        default=current.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=MIN_POLL_INTERVAL, max=MAX_POLL_INTERVAL)),
                    vol.Optional(
                        CONF_SPECTRUM_INTERVAL,
                        default=current.get(CONF_SPECTRUM_INTERVAL, DEFAULT_SPECTRUM_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SPECTRUM_INTERVAL, max=MAX_SPECTRUM_INTERVAL)),
                    vol.Optional(
                        CONF_BATTERY_INTERVAL,
                        default=current.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=MIN_BATTERY_INTERVAL, max=MAX_BATTERY_INTERVAL)),
                    vol.Optional(
                        CONF_DOSE_UNIT,
                        default=current.get(CONF_DOSE_UNIT, DOSE_UNIT_USV),
                    ): vol.In([DOSE_UNIT_USV, DOSE_UNIT_UR]),
                    vol.Optional(
                        CONF_SYNC_TIME,
                        default=current.get(CONF_SYNC_TIME, True),
                    ): bool,
                }
            ),
        )
