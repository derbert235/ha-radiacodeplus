"""Bleak-based protocol client for RadiaCode-10x Bluetooth LE devices.

Wire protocol (reverse engineered, same framing as the official
radiacode Python library):

Request:  <uint32 length> <uint16 command> <uint8 0> <uint8 seq> <args>
          written to the WRITE characteristic in chunks of <= 18 bytes.

Response: sent back on the NOTIFY characteristic, first fragment carries a
          uint32 total length (header + payload), remaining fragments are
          continuation bytes. The 4-byte request header is echoed back.

Command layer: GET_VERSION/GET_SERIAL/SET_TIME plus virtual strings
(RD_VIRT_STRING) and virtual registers (RD_VIRT_SFR_BATCH / WR_VIRT_SFR).
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import re
import struct
from dataclasses import dataclass, field
from typing import Any

from bleak import BleakClient

try:  # bleak < 3.0
    from bleak.exceptions import BleakConnectionError, BleakError
except ImportError:  # bleak >= 3.0
    from bleak import BleakError

    BleakConnectionError = BleakError

from .const import (
    CMD_FW_SIGNATURE,
    CMD_GET_SERIAL,
    CMD_GET_VERSION,
    CMD_RD_VIRT_SFR_BATCH,
    CMD_RD_VIRT_STRING,
    CMD_SET_EXCHANGE,
    CMD_SET_TIME,
    CMD_WR_VIRT_SFR,
    CMD_WR_VIRT_STRING,
    COMMAND_TIMEOUT,
    DEV_CTRL_LIGHT,
    EXCHANGE_MAGIC,
    NOTIFY_UUID,
    VS_CONFIGURATION,
    VS_DATA_BUF,
    VS_SFR_FILE,
    VSFR_CR_LEV1_cp10s,
    VSFR_CR_LEV2_cp10s,
    VSFR_CR_UNITS,
    VSFR_CPS,
    VSFR_DEVICE_CTRL,
    VSFR_DOSE_RESET,
    VSFR_DR_LEV1_uR_h,
    VSFR_DR_LEV2_uR_h,
    VSFR_DR_uR_h,
    VSFR_DS_uR,
    VSFR_SYS_STATUS,
    VSFR_TEMP_degC,
    VS_SPECTRUM,
    WRITE_UUID,
)
from .decoders import (
    GROUP_NAMES,
    channel_energy,
    decode_data_buf_records_full,
    decode_spectrum,
)
from .framing import build_request, split_for_write

LOGGER = logging.getLogger(__name__)

MIN_MODERN_FIRMWARE = (4, 8)


def _client_is_connected(client: Any) -> bool:
    """bleak < 3.0 exposes ``is_connected`` as a method, bleak >= 3.0 as a property."""
    value = client.is_connected
    return bool(value()) if callable(value) else bool(value)


class RadiaCodeError(Exception):
    """Protocol or transport error."""


class RadiaCodeTimeout(RadiaCodeError):
    """The device did not answer a command in time."""


@dataclass
class DeviceInfo:
    """Static device identity collected during session init."""

    serial: str | None = None
    model: str | None = None
    boot_version: tuple[int, int] = (0, 0)
    target_version: tuple[int, int] = (0, 0)
    modern: bool = True  # firmware with CPS/DR/DS registers
    has_temperature: bool = False  # TEMP_degC VSFR available
    has_device_ctrl: bool = False  # DEVICE_CTRL VSFR (indicator LED switch)
    spectrum_format: int = 0
    alarm_limits: dict[str, float | None] | None = None

    @property
    def firmware(self) -> str:
        return f"{self.target_version[0]}.{self.target_version[1]}"


@dataclass
class SpectrumData:
    """Decoded energy spectrum."""

    counts: list[int] = field(default_factory=list)
    live_time: float = 0.0
    a0: float = 0.0
    a1: float = 0.0
    a2: float = 0.0

    @property
    def total_counts(self) -> int:
        return sum(self.counts)

    @property
    def peak_channel(self) -> int:
        if not self.counts:
            return 0
        return max(range(len(self.counts)), key=self.counts.__getitem__)

    @property
    def peak_energy_kev(self) -> float:
        return channel_energy(self.peak_channel, self.a0, self.a1, self.a2)


def _parse_len_string(data: bytes, pos: int) -> tuple[str, int]:
    """Read a uint8-length-prefixed string starting at pos."""
    if pos >= len(data):
        return "", pos
    slen = data[pos]
    return data[pos + 1 : pos + 1 + slen].decode("ascii", "replace"), pos + 1 + slen



class RadiaCodeBLE:
    """Async BLE client for one RadiaCode device."""

    def __init__(self, ble_device: Any, sync_time: bool = True) -> None:
        self._device = ble_device
        self._client: BleakClient | None = None
        self._seq = 0
        self._lock = asyncio.Lock()
        self._resp_size = 0
        self._resp_buf = b""
        self._future: asyncio.Future | None = None
        self._sync_time = sync_time
        self.info = DeviceInfo()

    @property
    def connected(self) -> bool:
        return self._client is not None and _client_is_connected(self._client)

    async def connect(self) -> None:
        """Open the GATT connection and run the session handshake."""
        client = BleakClient(self._device, disconnected_callback=self._on_disconnect)
        try:
            await client.connect()
        except (BleakConnectionError, BleakError) as err:
            raise RadiaCodeError(f"Could not connect to device: {err}") from err

        self._client = client
        try:
            await client.start_notify(NOTIFY_UUID, self._on_notify)
            await self._initialize()
        except BaseException:
            await self.disconnect()
            raise

    def _on_disconnect(self, *args: Any) -> None:
        """bleak transport callback: the GATT connection was dropped.

        bleak schedules this in the event loop (bleak < 3.0 calls it with no
        argument, bleak >= 3.0 passes the client object).  The device can
        drop the link at any moment without warning, so fail any pending
        request immediately instead of letting it sit out the full command
        timeout, and reset the notification reassembly state.  The
        coordinator discards the client and reconnects on the next cycle.
        """
        LOGGER.debug("Bluetooth connection to the device was dropped")
        if self._future is not None and not self._future.done():
            self._future.set_exception(
                RadiaCodeError("Connection to the device was lost")
            )
        self._resp_size = 0
        self._resp_buf = b""

    async def disconnect(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            if _client_is_connected(client):
                try:
                    await client.stop_notify(NOTIFY_UUID)
                except (BleakError, ValueError):
                    pass
                await client.disconnect()
        except Exception:  # noqa: BLE001 - best-effort teardown
            LOGGER.debug("Error while disconnecting", exc_info=True)

    # ---------------------------------------------------------------------
    # Notification reassembly
    # ---------------------------------------------------------------------
    def _on_notify(self, _characteristic: Any, data: bytearray) -> None:
        chunk = bytes(data)
        if self._resp_size == 0:
            if len(chunk) < 4:
                return
            self._resp_size = 4 + struct.unpack("<I", chunk[:4])[0]
            self._resp_buf = chunk[4:]
        else:
            self._resp_buf += chunk
        self._resp_size -= len(chunk)
        if self._resp_size <= 0 and self._future is not None and not self._future.done():
            payload = self._resp_buf
            self._resp_buf = b""
            self._resp_size = 0
            self._future.set_result(payload)

    # ---------------------------------------------------------------------
    # Command layer
    # ---------------------------------------------------------------------
    async def _execute(self, command: int, args: bytes = b"", timeout: float = COMMAND_TIMEOUT) -> bytes:
        async with self._lock:
            if not self.connected:
                raise RadiaCodeError("Connection is closed")

            seq = 0x80 + self._seq
            self._seq = (self._seq + 1) % 32
            header = struct.pack("<HBB", command, 0, seq)
            full = build_request(command, args, seq)

            self._resp_size = 0
            self._resp_buf = b""
            loop = asyncio.get_running_loop()
            self._future = loop.create_future()

            try:
                for chunk in split_for_write(full):
                    await self._client.write_gatt_char(WRITE_UUID, chunk, response=False)
                payload = await asyncio.wait_for(self._future, timeout)
            except asyncio.TimeoutError as err:
                raise RadiaCodeTimeout(
                    f"Device did not answer command 0x{command:04x} within {timeout}s"
                ) from err
            except BleakError as err:
                raise RadiaCodeError(f"Bluetooth transport error: {err}") from err

            if payload[:4] != header:
                raise RadiaCodeError(
                    f"Unexpected response header for command 0x{command:04x}: {payload[:4].hex()}"
                )
            return payload[4:]

    async def _read_virtual_string(self, vs_id: int) -> bytes:
        resp = await self._execute(CMD_RD_VIRT_STRING, struct.pack("<I", vs_id))
        if len(resp) < 8:
            raise RadiaCodeError(f"Short response for virtual string {vs_id:#06x}")
        retcode, flen = struct.unpack("<II", resp[:8])
        if retcode != 1:
            raise RadiaCodeError(f"Virtual string {vs_id:#06x} returned retcode {retcode}")
        data = resp[8:]
        # Firmware quirk: some firmware appends a trailing NUL byte.
        if len(data) == flen + 1 and data[-1] == 0x00:
            data = data[:-1]
        if len(data) != flen:
            raise RadiaCodeError(
                f"Virtual string {vs_id:#06x}: expected {flen} bytes, got {len(data)}"
            )
        return data

    async def _read_sfr_batch(self, ids: list[int]) -> list[int | None]:
        """Batch-read VSFRs; returns None for registers the device lacks."""
        payload = struct.pack(f"<I{len(ids)}I", len(ids), *ids)
        resp = await self._execute(CMD_RD_VIRT_SFR_BATCH, payload)
        if len(resp) < 4:
            raise RadiaCodeError("Short response from SFR batch read")
        flags = struct.unpack("<I", resp[:4])[0]
        values: list[int | None] = []
        pos = 4
        for index in range(len(ids)):
            if flags & (1 << index):
                if pos + 4 > len(resp):
                    raise RadiaCodeError("SFR batch response truncated")
                values.append(struct.unpack("<I", resp[pos : pos + 4])[0])
                pos += 4
            else:
                values.append(None)
        return values

    async def _write_sfr(self, sfr_id: int, data: bytes = b"") -> None:
        resp = await self._execute(CMD_WR_VIRT_SFR, struct.pack("<I", sfr_id) + data)
        if len(resp) < 4 or struct.unpack("<I", resp[:4])[0] != 1:
            raise RadiaCodeError(f"Writing register {sfr_id:#06x} failed")

    # ---------------------------------------------------------------------
    # Session handshake
    # ---------------------------------------------------------------------
    async def _initialize(self) -> None:
        await self._execute(CMD_SET_EXCHANGE, EXCHANGE_MAGIC)

        if self._sync_time:
            now = datetime.datetime.now()
            payload = struct.pack(
                "<BBBBBBBB",
                now.day,
                now.month,
                now.year - 2000,
                0,
                now.second,
                now.minute,
                now.hour,
                0,
            )
            try:
                await self._execute(CMD_SET_TIME, payload)
            except RadiaCodeError:
                LOGGER.debug("Could not sync device clock", exc_info=True)

        version = await self._execute(CMD_GET_VERSION)
        if len(version) < 4:
            raise RadiaCodeError("Unexpected firmware version response")
        boot_minor, boot_major = struct.unpack("<HH", version[:4])
        pos = 4
        _boot_date, pos = _parse_len_string(version, pos)
        target_major, target_minor = boot_major, boot_minor
        if len(version) >= pos + 4:
            target_minor, target_major = struct.unpack("<HH", version[pos : pos + 4])
        else:
            LOGGER.debug("Firmware version response truncated, using boot version")

        info = DeviceInfo(
            boot_version=(boot_major, boot_minor),
            target_version=(target_major, target_minor),
        )
        info.modern = (target_major, target_minor) >= MIN_MODERN_FIRMWARE

        try:
            serial_resp = await self._execute(CMD_GET_SERIAL)
            serial_len = struct.unpack("<I", serial_resp[:4])[0]
            groups = [
                struct.unpack_from("<I", serial_resp, 4 + 4 * i)[0]
                for i in range(serial_len // 4)
            ]
            info.serial = "-".join(f"{g:08X}" for g in groups)
        except RadiaCodeError:
            info.serial = None

        try:
            signature = await self._execute(CMD_FW_SIGNATURE)
            pos = 4
            filename, pos = _parse_len_string(signature, pos)
            idstring, pos = _parse_len_string(signature, pos)
            match = re.search(r"RC[-_ ]?(\d{2,3})", filename + " " + idstring, re.IGNORECASE)
            if match:
                info.model = f"RadiaCode RC-{match.group(1)}"
        except RadiaCodeError:
            pass

        self.info = info

    async def _load_spectrum_format(self) -> None:
        try:
            config = (await self._read_virtual_string(VS_CONFIGURATION)).decode("cp1251", "replace")
        except (RadiaCodeError, UnicodeDecodeError):
            config = ""
        for line in config.splitlines():
            if line.startswith("SpecFormatVersion"):
                try:
                    self.info.spectrum_format = int(line.split("=")[1])
                except (ValueError, IndexError):
                    self.info.spectrum_format = 0
                break

    async def _load_alarm_limits(self) -> None:
        ids = [
            VSFR_CR_LEV1_cp10s,
            VSFR_CR_LEV2_cp10s,
            VSFR_DR_LEV1_uR_h,
            VSFR_DR_LEV2_uR_h,
            VSFR_CR_UNITS,
        ]
        try:
            values = await self._read_sfr_batch(ids)
        except RadiaCodeError:
            self.info.alarm_limits = None
            return
        count_multiplier = 60 if values[4] else 1
        limits = {
            "l1_cps": values[0] / 10.0 * count_multiplier if values[0] is not None else None,
            "l2_cps": values[1] / 10.0 * count_multiplier if values[1] is not None else None,
            "l1_urh": float(values[2]) if values[2] is not None else None,
            "l2_urh": float(values[3]) if values[3] is not None else None,
        }
        # No register available at all -> no alarm sensors.
        self.info.alarm_limits = limits if any(v is not None for v in limits.values()) else None

    # ---------------------------------------------------------------------
    # Measurements
    # ---------------------------------------------------------------------
    async def probe(self) -> DeviceInfo:
        """Finish the handshake: spectrum format, modern-vs-legacy probe."""
        await self._load_spectrum_format()

        try:
            values = await self._read_sfr_batch(
                [VSFR_CPS, VSFR_DR_uR_h, VSFR_DS_uR, VSFR_TEMP_degC, VSFR_DEVICE_CTRL]
            )
        except RadiaCodeError:
            self.info.modern = False
            self.info.has_temperature = False
            self.info.has_device_ctrl = False
            return self.info

        # CPS present => the device has the real-time VSFR register set.
        self.info.modern = values[0] is not None
        self.info.has_temperature = values[3] is not None
        self.info.has_device_ctrl = values[4] is not None
        if not self.info.modern:
            LOGGER.info(
                "Device firmware %s lacks real-time registers, using DATA_BUF",
                self.info.firmware,
            )
        # Alarm thresholds may exist even without the real-time registers.
        await self._load_alarm_limits()

        return self.info

    async def read_realtime(self) -> dict[str, float]:
        """Read count rate, dose rate, accumulated dose and temperature."""
        raw = await self._read_sfr_batch(
            [VSFR_CPS, VSFR_DR_uR_h, VSFR_DS_uR, VSFR_TEMP_degC]
        )
        temperature = (
            struct.unpack("<f", struct.pack("<I", raw[3]))[0]
            if raw[3] is not None
            else None
        )
        return {
            "count_rate": float(raw[0]) if raw[0] is not None else None,
            "dose_rate_urh": float(raw[1]) if raw[1] is not None else None,
            "accumulated_ur": float(raw[2]) if raw[2] is not None else None,
            "temperature": temperature,
        }

    async def read_temperature(self) -> float | None:
        """Read the device temperature from the TEMP_degC register."""
        raw = await self._read_sfr_batch([VSFR_TEMP_degC])
        if raw[0] is None:
            return None
        return struct.unpack("<f", struct.pack("<I", raw[0]))[0]

    async def read_device_ctrl(self) -> int | None:
        """Read the DEVICE_CTRL register (uint32 bitfield), or None if absent."""
        values = await self._read_sfr_batch([VSFR_DEVICE_CTRL])
        return values[0]

    async def read_sfr_file(self) -> str | None:
        """Read the SFR_FILE virtual string (VS 0x101).

        The device exposes a directory of all available SFRs with their
        addresses, sizes, and types.  This is a diagnostic that may reveal
        a battery-related SFR we don't know about yet.
        """
        try:
            data = await self._read_virtual_string(VS_SFR_FILE)
            return data.decode("cp1251", errors="replace")
        except RadiaCodeError:
            return None

    async def read_sys_status(self) -> int | None:
        """Read the SYS_STATUS register (0xFFFF000B).

        This system register may contain battery/charging status bits.
        Returns None if the register is not available.
        """
        values = await self._read_sfr_batch([VSFR_SYS_STATUS])
        return values[0]

    async def diagnose_battery_sources(self) -> dict[str, Any]:
        """Diagnose all possible battery sources on the device.

        Returns a dict with:
        - sfr_file: the SFR_FILE content (or None)
        - sys_status: the SYS_STATUS register value (or None)
        - rare_data: the last RareData record from DATA_BUF (or None)
        """
        result: dict[str, Any] = {
            "sfr_file": None,
            "sys_status": None,
            "rare_data": None,
        }

        # 1. Read SFR_FILE to discover available SFRs
        try:
            result["sfr_file"] = await self.read_sfr_file()
        except Exception as e:
            LOGGER.debug("SFR_FILE read failed: %s", e)

        # 2. Read SYS_STATUS register
        try:
            result["sys_status"] = await self.read_sys_status()
        except Exception as e:
            LOGGER.debug("SYS_STATUS read failed: %s", e)

        # 3. Read DATA_BUF and look for RareData
        try:
            buf = await self.read_data_buf(max_chunks=5, delay=0.5)
            if buf.get("battery") is not None:
                result["rare_data"] = {
                    "battery": buf.get("battery"),
                    "accumulated_dose_r": buf.get("accumulated_dose_r"),
                    "temperature": buf.get("temperature"),
                }
        except Exception as e:
            LOGGER.debug("DATA_BUF read failed: %s", e)

        return result

    async def set_light(self, on: bool) -> None:
        """Turn the radiation / tx indicator LED on or off.

        Read-modify-write of the full uint32 register, the same recipe as
        the RadiaCode Arduino library's ``setLightOn``: only the LIGHT bit
        changes, all other device-control bits (power, sound, vibration and
        reserved) are preserved.
        """
        raw = await self.read_device_ctrl()
        if raw is None:
            raise RadiaCodeError("Device does not support the control register")
        value = raw | DEV_CTRL_LIGHT if on else raw & ~DEV_CTRL_LIGHT
        await self._write_sfr(VSFR_DEVICE_CTRL, struct.pack("<I", value))

    async def read_data_buf(self, max_chunks: int = 1, delay: float = 1.0) -> dict[str, Any]:
        """Read the buffered measurement stream and return the latest values.

        The firmware answers with about one kilobyte of records per request and
        hands out the next window on the following request. Battery and
        accumulated dose live in the RareData record, which the device writes
        only about once a minute and which can sit behind the large raw detector
        sample blocks - draining a few windows in a row makes them reachable.
        If the device answers with the same window again, the loop stops.
        """
        # The firmware hands out one ~1 KB window per request and keeps
        # repeating the same window once the buffer has been drained.
        # Each window is decoded as its own complete record stream: merging
        # concatenated windows would let a record's declared body size
        # overshoot the window boundary and discard the records that follow
        # it (including RareData).  Byte equality is the reliable "nothing
        # new" signal; a sequence heuristic breaks on mid-window boundaries.
        merged: dict[str, Any] = {}
        seen: list[str] = []
        prev_data: bytes | None = None

        for _ in range(max(1, max_chunks)):
            try:
                data = await self._read_virtual_string(VS_DATA_BUF)
            except RadiaCodeError:
                break

            # The firmware keeps repeating the same window once the buffer
            # has been drained - stop at byte equality.
            if data == prev_data:
                break
            prev_data = data

            records, _truncated = decode_data_buf_records_full(data)
            for record in records:
                name = GROUP_NAMES.get(record["gid"], f"group {record['gid']}")
                if name not in seen:
                    seen.append(name)
                for key, value in record.items():
                    if key in ("seq", "eid", "gid", "ts_offset"):
                        continue
                    merged[key] = value  # chunks arrive oldest first

            # RareData carries battery and accumulated dose; stop early once
            # a complete RareData record is visible.
            if merged.get("battery") is not None and merged.get("accumulated_dose_r") is not None:
                break
            if max_chunks > 1 and delay:
                await asyncio.sleep(delay)

        if seen:
            merged["records"] = seen
        return merged

    async def read_spectrum(self) -> SpectrumData:
        data = await self._read_virtual_string(VS_SPECTRUM)
        decoded = decode_spectrum(data, self.info.spectrum_format)
        return SpectrumData(
            counts=decoded["counts"],
            live_time=decoded["live_time"],
            a0=decoded["a0"],
            a1=decoded["a1"],
            a2=decoded["a2"],
        )

    async def reset_dose(self) -> None:
        await self._write_sfr(VSFR_DOSE_RESET)

    async def reset_spectrum(self) -> None:
        resp = await self._execute(CMD_WR_VIRT_STRING, struct.pack("<II", VS_SPECTRUM, 0))
        if len(resp) < 4 or struct.unpack("<I", resp[:4])[0] != 1:
            raise RadiaCodeError("Spectrum reset failed")
