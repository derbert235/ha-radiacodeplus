"""Data coordinator that polls a RadiaCode device over Bluetooth LE."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ADDRESS,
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
    DOSE_UNIT_USV,
)
from .protocol import DeviceInfo, RadiaCodeBLE, RadiaCodeError, SpectrumData

LOGGER = logging.getLogger(__name__)

# Raw DATA_BUF dose values are in Roentgen; convert to µR (1 R = 1e6 µR).
_R_TO_UR = 1_000_000.0


@dataclass
class RadiaCodeData:
    """Latest measurements from one device."""

    count_rate: float | None = None
    dose_rate_urh: float | None = None
    accumulated_dose_ur: float | None = None
    temperature: float | None = None
    battery: float | None = None
    spectrum: SpectrumData | None = None
    alarm_level_1: bool | None = None
    alarm_level_2: bool | None = None


class RadiaCodeCoordinator(DataUpdateCoordinator[RadiaCodeData]):
    """Poll the device every `poll_interval` seconds."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Set up the coordinator for one config entry."""
        self._entry = entry
        self._address = entry.data[CONF_ADDRESS]
        self._device_name = entry.data.get(CONF_NAME) or "RadiaCode"
        self._sync_time = entry.options.get(CONF_SYNC_TIME, True)
        self._dose_unit = entry.options.get(CONF_DOSE_UNIT, DOSE_UNIT_USV)

        poll_interval = int(
            entry.options.get(
                CONF_POLL_INTERVAL,
                entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
            )
        )
        self._spectrum_interval = int(
            entry.options.get(CONF_SPECTRUM_INTERVAL, DEFAULT_SPECTRUM_INTERVAL)
        )
        self._battery_interval = int(
            entry.options.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL)
        )

        self._client: RadiaCodeBLE | None = None
        self._device_info: DeviceInfo | None = None
        self._cycle = 0
        self._last_battery_read = 0.0
        self._cached = RadiaCodeData()
        self._spectrum_every = max(1, round(self._spectrum_interval / poll_interval))

        super().__init__(
            hass,
            LOGGER,
            name=f"{DOMAIN} ({self._device_name})",
            update_interval=timedelta(seconds=poll_interval),
        )

    @property
    def device_name(self) -> str:
        return self._device_name

    @property
    def device_info(self) -> DeviceInfo | None:
        return self._device_info

    @property
    def unique_id(self) -> str:
        return (self._device_info and self._device_info.serial) or self._address.lower()

    @property
    def dose_unit(self) -> str:
        return self._dose_unit

    async def _async_update_data(self) -> RadiaCodeData:
        """Fetch a fresh set of measurements."""
        # Apply option changes (poll interval etc.) without a full reload.
        options = self._entry.options
        poll_interval = int(
            options.get(
                CONF_POLL_INTERVAL,
                self._entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
            )
        )
        self.update_interval = timedelta(seconds=poll_interval)
        self._spectrum_interval = int(
            options.get(CONF_SPECTRUM_INTERVAL, DEFAULT_SPECTRUM_INTERVAL)
        )
        self._battery_interval = int(
            options.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL)
        )
        self._dose_unit = options.get(CONF_DOSE_UNIT, DOSE_UNIT_USV)
        self._sync_time = options.get(CONF_SYNC_TIME, True)
        self._spectrum_every = max(1, round(self._spectrum_interval / poll_interval))

        # Read the address from the entry every cycle: discovery under a
        # rotated BLE address updates entry.data without a reload.
        address = self._entry.data.get(CONF_ADDRESS, self._address)
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, address, connectable=True
        )
        if ble_device is None:
            if self._client is not None:
                await self._client.disconnect()
                self._client = None
            raise UpdateFailed(
                f"Device {address} is not in range or powered off"
            )

        if self._client is None:
            client = RadiaCodeBLE(ble_device, sync_time=self._sync_time)
            await client.connect()
            info = await client.probe()
            self._client = client
            self._device_info = info
            LOGGER.info(
                "Connected to %s (serial %s, firmware %s)",
                info.model or self._device_name,
                info.serial,
                info.firmware,
            )

        try:
            return await self._collect()
        except RadiaCodeError as err:
            LOGGER.debug("Connection to device lost: %s", err)
            if self._client is not None:
                await self._client.disconnect()
                self._client = None
            raise UpdateFailed(f"Communication with the device failed: {err}") from err

    async def _collect(self) -> RadiaCodeData:
        """Read one update cycle and merge it into the cached data."""
        client = self._client
        assert client is not None
        info = self._device_info or client.info

        data = RadiaCodeData(
            count_rate=self._cached.count_rate,
            dose_rate_urh=self._cached.dose_rate_urh,
            accumulated_dose_ur=self._cached.accumulated_dose_ur,
            temperature=self._cached.temperature,
            battery=self._cached.battery,
            spectrum=self._cached.spectrum,
            alarm_level_1=self._cached.alarm_level_1,
            alarm_level_2=self._cached.alarm_level_2,
        )

        if info.modern:
            realtime = await client.read_realtime()
            data.count_rate = realtime["count_rate"]
            data.dose_rate_urh = realtime["dose_rate_urh"]
            data.accumulated_dose_ur = realtime["accumulated_ur"]
            data.temperature = realtime["temperature"]

            # Some firmware (e.g. 4.15 RC-103) exposes CPS but not the dose
            # registers - top up dose, accumulated dose and battery from the
            # buffered DATA_BUF stream.
            if (
                data.dose_rate_urh is None
                or data.accumulated_dose_ur is None
                or data.battery is None
            ):
                buffered = await client.read_data_buf()
                if data.dose_rate_urh is None and buffered.get("dose_rate_rh") is not None:
                    data.dose_rate_urh = buffered["dose_rate_rh"] * _R_TO_UR
                if (
                    data.accumulated_dose_ur is None
                    and buffered.get("accumulated_dose_r") is not None
                ):
                    data.accumulated_dose_ur = buffered["accumulated_dose_r"] * _R_TO_UR
                if data.battery is None and buffered.get("battery") is not None:
                    data.battery = buffered["battery"]
            else:
                now = time.monotonic()
                if now - self._last_battery_read >= self._battery_interval:
                    self._last_battery_read = now
                    buffered = await client.read_data_buf()
                    if buffered.get("battery") is not None:
                        data.battery = buffered["battery"]
        else:
            # Firmware without real-time registers (e.g. RC-103 fw 4.14/4.15,
            # RC-100 fw 3.x): count rate, dose and battery come from DATA_BUF.
            buffered = await client.read_data_buf()
            if buffered.get("count_rate") is not None:
                data.count_rate = buffered["count_rate"]
            if buffered.get("dose_rate_rh") is not None:
                data.dose_rate_urh = buffered["dose_rate_rh"] * _R_TO_UR
            if buffered.get("accumulated_dose_r") is not None:
                data.accumulated_dose_ur = buffered["accumulated_dose_r"] * _R_TO_UR
            if buffered.get("battery") is not None:
                now = time.monotonic()
                if now - self._last_battery_read >= self._battery_interval:
                    self._last_battery_read = now
                    data.battery = buffered["battery"]
            if buffered.get("temperature") is not None:
                data.temperature = buffered["temperature"]
            elif info.has_temperature:
                data.temperature = await client.read_temperature()

        if self._cycle % self._spectrum_every == 0:
            try:
                data.spectrum = await client.read_spectrum()
            except RadiaCodeError as err:
                LOGGER.debug("Could not read spectrum: %s", err)
        self._cycle += 1

        limits = info.alarm_limits
        if limits:
            data.alarm_level_1 = (
                (data.dose_rate_urh is not None and limits["l1_urh"] is not None
                 and data.dose_rate_urh >= limits["l1_urh"])
                or (data.count_rate is not None and limits["l1_cps"] is not None
                    and data.count_rate >= limits["l1_cps"])
            )
            data.alarm_level_2 = (
                (data.dose_rate_urh is not None and limits["l2_urh"] is not None
                 and data.dose_rate_urh >= limits["l2_urh"])
                or (data.count_rate is not None and limits["l2_cps"] is not None
                    and data.count_rate >= limits["l2_cps"])
            )

        LOGGER.debug(
            "Update: count_rate=%s cps, dose_rate=%s µR/h, accumulated=%s µR, "
            "temp=%s °C, battery=%s %%, alarm1=%s, alarm2=%s",
            data.count_rate,
            data.dose_rate_urh,
            data.accumulated_dose_ur,
            data.temperature,
            data.battery,
            data.alarm_level_1,
            data.alarm_level_2,
        )
        self._cached = data
        return data

    async def reset_dose(self) -> None:
        """Reset the accumulated dose counter on the device."""
        if self._client is None or not self._client.connected:
            raise RadiaCodeError("Device is not connected")
        await self._client.reset_dose()
        self._cached.accumulated_dose_ur = 0.0

    async def reset_spectrum(self) -> None:
        """Reset the spectrum accumulator on the device."""
        if self._client is None or not self._client.connected:
            raise RadiaCodeError("Device is not connected")
        await self._client.reset_spectrum()
        self._cached.spectrum = None

    async def shutdown(self) -> None:
        """Disconnect the BLE client."""
        if self._client is not None:
            await self._client.disconnect()
            self._client = None
