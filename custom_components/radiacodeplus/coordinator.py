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
        # Communication failures in a row, used to back off the poll rate.
        self._consecutive_failures = 0
        self._cached = RadiaCodeData()
        self._spectrum_every = max(1, round(self._spectrum_interval / poll_interval))
        # DATA_BUF is handed out in ~1 KB chunks; drain a few of them while
        # battery/accumulated dose (RareData records) are still unknown.
        # RareData is written about once per minute and can sit behind the
        # large raw detector blocks, so we read several windows to increase
        # the chance of finding it.
        self._buffer_chunks = 5
        # Record groups the device actually sent with the last DATA_BUF read -
        # handy for diagnosing missing battery/accumulated dose values.
        self._last_records: list[str] = []
        self._rare_misses = 0
        # One-time battery diagnostic: SFR_FILE + SYS_STATUS + deeper DATA_BUF drain.
        self._diag_done = False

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

    @property
    def data_buf_records(self) -> list[str]:
        """Record groups the device sent with the last DATA_BUF read."""
        return list(self._last_records)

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
        # flaky or powered-off device is not hammered with GATT reconnects;
        # the first successful cycle restores the configured interval.
        interval = poll_interval
        if self._consecutive_failures >= 2:
            interval = min(
                interval * 2 ** min(self._consecutive_failures - 1, 3),
                MAX_BACKOFF_INTERVAL,
            )
        self.update_interval = timedelta(seconds=interval)
        self._spectrum_interval = int(
            options.get(CONF_SPECTRUM_INTERVAL, DEFAULT_SPECTRUM_INTERVAL)
        )
        self._dose_unit = options.get(CONF_DOSE_UNIT, DOSE_UNIT_USV)
        self._sync_time = options.get(CONF_SYNC_TIME, True)
        self._spectrum_every = max(1, round(self._spectrum_interval / poll_interval))

        # Read the address from the entry every cycle: discovery under a
        # rotated BLE address updates entry.data without a reload.
        # habluetooth keys its advertisement history on the adapter-reported
        # address, which is upper-case both for colon MACs (BlueZ, macOS
        # use_bdaddr) and CoreBluetooth UUIDs; normalize a user-typed
        # lower-case address so the lookup cannot miss on case.
        address = self._entry.data.get(CONF_ADDRESS, self._address).upper()
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, address, connectable=True
        )
        if ble_device is None:
            self._consecutive_failures += 1
            if self._client is not None:
                await self._client.disconnect()
                self._client = None
            raise UpdateFailed(
                f"Device {address} is not in range or powered off"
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
            battery=self._cached.battery,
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

        # DATA_BUF is the buffered record stream: RealTimeData (count rate, dose
        # rate) and the RareData record (accumulated dose, battery). Firmware
        # without the CPS/DR/DS registers (RC-103 fw 4.14/4.15, RC-100 fw 3.x)
        # reports everything through it, and battery is *only* ever reported by
        # RareData - on every firmware generation.
        #
        # The buffer is read on every cycle, not only when a value is missing:
        # RareData is written about once a minute, so a battery_interval gate
        # (0.4.2) would let the battery reading go stale.  The option is kept
        # in the options dialog for compatibility but no longer throttles reads.
        # The last known values are carried over in `data` and stay visible
        # until a new record arrives.
        needs_buffer = True

        if needs_buffer:
            # RareData is written about once a minute and can sit behind the
            # large raw detector blocks, so drain a few 1 KB windows while the
            # battery/accumulated dose values are still missing.
            hunt = data.battery is None or data.accumulated_dose_ur is None
            buffered = await client.read_data_buf(
                max_chunks=self._buffer_chunks if hunt else 1
            )
            # On firmware without the real-time registers DATA_BUF is the only
            # source, so its values always win. Otherwise they only fill the gaps.
            if buffered.get("records"):
                self._last_records = buffered["records"]
            if (not info.modern or data.count_rate is None) and buffered.get("count_rate") is not None:
                data.count_rate = buffered["count_rate"]
            if (not info.modern or data.dose_rate_urh is None) and buffered.get("dose_rate_rh") is not None:
                data.dose_rate_urh = buffered["dose_rate_rh"] * _R_TO_UR
            if (not info.modern or data.accumulated_dose_ur is None) and buffered.get("accumulated_dose_r") is not None:
                data.accumulated_dose_ur = buffered["accumulated_dose_r"] * _R_TO_UR
            # RareData is the only battery source on every firmware
            # generation.  A 0 % reading is valid (the fuel gauge is
            # uninitialised, e.g. on USB power) and is applied; only values
            # above 150 % are truncated-stream garbage.  The last known value
            # is carried over in `data` (initialized from self._cached above)
            # and stays visible on cycles without a new RareData record.
            battery = buffered.get("battery")
            if battery is not None:
                if battery <= 150:
                    data.battery = battery
                    # Log the charging status if available.
                    charging = buffered.get("charging")
                    if charging is not None:
                        LOGGER.debug(
                            "RareData: battery=%.1f%%, charging=%s",
                            battery,
                            charging,
                        )
                else:
                    LOGGER.debug(
                        "Discarding implausible battery reading (%.1f %%); "
                        "keeping the last known value",
                        battery,
                    )
            if data.temperature is None and buffered.get("temperature") is not None:
                data.temperature = buffered["temperature"]

            if hunt and data.battery is None and data.accumulated_dose_ur is None:
                self._rare_misses += 1
                LOGGER.debug(
                    "No RareData record in the DATA_BUF window yet - the device "
                    "writes battery/accumulated dose about once a minute, so the "
                    "last known values stay visible until then."
                )
                if self._rare_misses == 1 or self._rare_misses % 10 == 0:
                    LOGGER.info(
                        "Device sent no RareData record (%s polls so far); battery and "
                        "accumulated dose stay unknown. Records seen: %s. Try a shorter "
                        "poll interval or wake the device with its button.",
                        self._rare_misses,
                        self._last_records,
                    )
                # One-time battery diagnostic: check SFR_FILE, SYS_STATUS, and
                # do a deeper DATA_BUF drain to see if RareData is reachable.
                if not self._diag_done and self._client is not None:
                    self._diag_done = True
                    try:
                        diag = await self._client.diagnose_battery_sources()
                        LOGGER.info(
                            "Battery diagnostic: SFR_FILE=%s, SYS_STATUS=%s, RareData=%s",
                            "available" if diag.get("sfr_file") else "unavailable",
                            diag.get("sys_status"),
                            diag.get("rare_data"),
                        )
                        if diag.get("sfr_file"):
                            LOGGER.debug(
                                "SFR_FILE content (first 500 chars): %s",
                                diag["sfr_file"][:500],
                            )
                    except Exception as e:
                        LOGGER.debug("Battery diagnostic failed: %s", e)
            elif data.battery is not None or data.accumulated_dose_ur is not None:
                self._rare_misses = 0

        if data.temperature is None and info.has_temperature:
            data.temperature = await client.read_temperature()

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
