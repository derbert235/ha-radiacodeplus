"""Data coordinator that polls a RadiaCode device over Bluetooth LE."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ADDRESS,
    CONF_DOSE_UNIT,
    CONF_NAME,
    CONF_POLL_INTERVAL,
    CONF_SPECTRUM_INTERVAL,
    CONF_SYNC_TIME,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_SPECTRUM_INTERVAL,
    DEV_CTRL_LIGHT,
    DOMAIN,
    DOSE_UNIT_USV,
    MAX_BACKOFF_INTERVAL,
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
    device_ctrl: int | None = None  # DEVICE_CTRL register (indicator LED bit)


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

        self._client: RadiaCodeBLE | None = None
        self._device_info: DeviceInfo | None = None
        self._cycle = 0
        # Last known battery level (from RareData); kept across cycles and
        # reconnections because a detector's battery does not go stale.
        self._battery: float | None = None
        # Communication failures in a row, used to back off the poll rate.
        self._consecutive_failures = 0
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
        # Back off the poll rate after repeated communication failures so a
        # flaky or powered-off device is not hammered with GATT reconnects.
        interval = poll_interval
        if self._consecutive_failures >= 2:
            interval = min(interval * 2 ** min(self._consecutive_failures - 1, 3), MAX_BACKOFF_INTERVAL)
        self.update_interval = timedelta(seconds=interval)
        self._spectrum_interval = int(
            options.get(CONF_SPECTRUM_INTERVAL, DEFAULT_SPECTRUM_INTERVAL)
        )
        self._dose_unit = options.get(CONF_DOSE_UNIT, DOSE_UNIT_USV)
        self._sync_time = options.get(CONF_SYNC_TIME, True)
        self._spectrum_every = max(1, round(self._spectrum_interval / poll_interval))

        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self._address, connectable=True
        )
        if ble_device is None:
            self._consecutive_failures += 1
            if self._client is not None:
                await self._client.disconnect()
                self._client = None
            raise UpdateFailed(
                f"Device {self._address} is not in range or powered off"
            )

        if self._client is None:
            client = RadiaCodeBLE(ble_device, sync_time=self._sync_time)
            try:
                await client.connect()
                info = await client.probe()
            except RadiaCodeError as err:
                await client.disconnect()
                self._consecutive_failures += 1
                raise UpdateFailed(
                    f"Could not connect to the device: {err}"
                ) from err
            self._client = client
            self._device_info = info
            LOGGER.info(
                "Connected to %s (serial %s, firmware %s)",
                info.model or self._device_name,
                info.serial,
                info.firmware,
            )

        try:
            data = await self._collect()
        except RadiaCodeError as err:
            LOGGER.debug("Connection to device lost: %s", err)
            if self._client is not None:
                await self._client.disconnect()
                self._client = None
            self._consecutive_failures += 1
            raise UpdateFailed(f"Communication with the device failed: {err}") from err

        self._consecutive_failures = 0
        return data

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
            battery=self._battery,
            spectrum=self._cached.spectrum,
            alarm_level_1=self._cached.alarm_level_1,
            alarm_level_2=self._cached.alarm_level_2,
            device_ctrl=self._cached.device_ctrl,
        )

        if info.modern:
            realtime = await client.read_realtime()
            data.count_rate = realtime["count_rate"]
            data.dose_rate_urh = realtime["dose_rate_urh"]
            data.accumulated_dose_ur = realtime["accumulated_ur"]
            data.temperature = realtime["temperature"]
            buffered = await client.read_data_buf()
        else:
            # Firmware without real-time registers (e.g. RC-103 fw 4.14,
            # RC-100 fw 3.x): count rate, dose and temperature come from
            # DATA_BUF.
            buffered = await client.read_data_buf()
            if buffered.get("count_rate") is not None:
                data.count_rate = buffered["count_rate"]
            if buffered.get("dose_rate_rh") is not None:
                data.dose_rate_urh = buffered["dose_rate_rh"] * _R_TO_UR
            if buffered.get("accumulated_ur") is not None:
                # GRP_DoseCounter already stores microRoentgen.
                data.accumulated_dose_ur = buffered["accumulated_ur"]
            elif buffered.get("accumulated_dose_r") is not None:
                data.accumulated_dose_ur = buffered["accumulated_dose_r"] * _R_TO_UR
            if buffered.get("temperature") is not None:
                data.temperature = buffered["temperature"]
            elif info.has_temperature:
                data.temperature = await client.read_temperature()

        # RareData records in DATA_BUF are the only battery source on every
        # firmware generation.  Accept every reading, including 0 % (the
        # fuel gauge can be uninitialised, e.g. on USB power); only values
        # above 150 % are treated as truncated-stream garbage and skipped.
        # The last known value is kept and re-reported on cycles without a
        # new RareData record, so the battery never becomes unknown once a
        # reading arrived.
        battery = buffered.get("battery")
        if battery is not None and battery <= 150:
            self._battery = battery
            data.battery = self._battery

        if info.has_device_ctrl:
            raw_ctrl = await client.read_device_ctrl()
            if raw_ctrl is not None:
                data.device_ctrl = raw_ctrl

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

    async def set_light(self, on: bool) -> None:
        """Turn the radiation / tx indicator LED on or off."""
        if self._client is None or not self._client.connected:
            raise RadiaCodeError("Device is not connected")
        await self._client.set_light(on)
        # Update the cached register in place (coordinator.data is the same
        # object) and let the entities re-read it immediately.
        if self._cached.device_ctrl is not None:
            self._cached.device_ctrl = (
                self._cached.device_ctrl | DEV_CTRL_LIGHT
                if on
                else self._cached.device_ctrl & ~DEV_CTRL_LIGHT
            )
            self.async_update_listeners()

    async def shutdown(self) -> None:
        """Disconnect the BLE client."""
        if self._client is not None:
            await self._client.disconnect()
            self._client = None
