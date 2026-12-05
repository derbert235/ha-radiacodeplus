"""Mock-End-to-End test of the RadiaCodePlus protocol layer.

Simulates a device that echoes requests and returns canned responses,
covering: framing, chunking, virtual strings, SFR batch reads with partial
validity flags, spectrum, DATA_BUF and firmware-generation detection.

Run: python3 tests/test_protocol_mock.py
"""

from __future__ import annotations

import asyncio
import importlib
import struct
import sys
import time
import types
from pathlib import Path

_PKG = "radiacodeplus_standalone"
_pkg_dir = Path(__file__).parent.parent / "custom_components" / "radiacodeplus"
_pkg_module = types.ModuleType(_PKG)
_pkg_module.__path__ = [str(_pkg_dir)]
sys.modules[_PKG] = _pkg_module

protocol = importlib.import_module(f"{_PKG}.protocol")
const = importlib.import_module(f"{_PKG}.const")

CONFIG_TEXT = "Model=RC-100\nSpecFormatVersion=0\n"
SPECTRUM_DATA = struct.pack("<Ifff", 60, 1.0, 2.0, 0.0) + struct.pack("<3I", 7, 42, 5)

# Current DATA_BUF record layout (verified on RC-103 firmware 4.14/4.15):
# RealTimeData (gid 0), raw sample block (eid 1), UserData (gid 4), RareData (gid 3).
DATA_BUF_BUF = (
    struct.pack("<BBBi", 1, 0, 0, 0) + struct.pack("<ffHHHB", 2.1, 3.0e-5, 5, 7, 0, 0)
    + struct.pack("<BBBi", 2, 1, 1, 10) + struct.pack("<HI", 1, 50) + struct.pack("<Q", 1)
    + struct.pack("<BBBi", 3, 0, 4, 20) + struct.pack("<IffHH", 1234, 2.1, 3.0e-5, 7, 0)
    + struct.pack("<BBBi", 4, 0, 3, 30) + struct.pack("<IfhHH", 3600, 1.08e-4, 2250, 9500, 0)
)

FULL_REGISTERS = {
    const.VSFR_CPS: 10,
    const.VSFR_DR_uR_h: 30,
    const.VSFR_DS_uR: 1000,
    const.VSFR_TEMP_degC: struct.unpack("<I", struct.pack("<f", 21.5))[0],
    const.VSFR_CR_LEV1_cp10s: 50,
    const.VSFR_CR_LEV2_cp10s: 200,
    const.VSFR_DR_LEV1_uR_h: 1000,
    const.VSFR_DR_LEV2_uR_h: 5000,
    const.VSFR_CR_UNITS: 0,
    # PWR (bit 0) + SOUND (bit 2); the LIGHT bit (3) is off.
    const.VSFR_DEVICE_CTRL: 5,
}

# RC-103 firmware 4.14: only the temperature register exists.
TEMP_ONLY_REGISTERS = {
    const.VSFR_TEMP_degC: struct.unpack("<I", struct.pack("<f", 23.16))[0],
}

# Firmware 3.x (RC-100): no VSFR registers at all.
NO_REGISTERS: dict[int, int] = {}


class FakeClient:
    """Minimal stand-in for BleakClient."""

    def __init__(self, device=None, registers=None, firmware=None, disconnected_callback=None):
        if registers is None:
            registers = getattr(device, "registers", FULL_REGISTERS)
        if firmware is None:
            firmware = getattr(device, "firmware", (4, 15))
        self.registers = registers
        self.firmware = firmware  # (major, minor)
        # A real device hands DATA_BUF out in ~1 KB windows; devices that carry
        # `data_buf_windows` replay those windows one read at a time.
        self._data_buf_windows = list(getattr(device, "data_buf_windows", None) or [])
        self._data_buf_repeat = getattr(device, "data_buf_repeat", False)
        self.data_buf_reads = 0
        self._disconnected_callback = disconnected_callback
        self._connected = False
        self.respond = True
        self.written: dict[int, int] = {}  # sfr_id -> last written uint32
        self._handler = None
        self._req_buf = b""

    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    def simulate_disconnect(self) -> None:
        """Model the BLE link dropping: state flip + the bleak callback."""
        self._connected = False
        if self._disconnected_callback is not None:
            self._disconnected_callback(self)

    async def start_notify(self, _uuid, handler) -> None:
        self._handler = handler

    async def stop_notify(self, _uuid) -> None:
        pass

    async def write_gatt_char(self, _uuid, data, response=False) -> None:
        self._req_buf += bytes(data)
        if not self.respond:
            return
        total = 4 + int.from_bytes(self._req_buf[:4], "little")
        if len(self._req_buf) < total:
            return
        request = self._req_buf[:total]
        self._req_buf = self._req_buf[total:]
        header = request[4:8]
        args = request[8:]
        command = int.from_bytes(header[:2], "little")
        payload = self._respond(command, args)
        framed = struct.pack("<I", len(header + payload)) + header + payload
        for i in range(0, len(framed), 18):
            self._handler(None, framed[i : i + 18])

    def _respond(self, command: int, args: bytes) -> bytes:
        if command == const.CMD_SET_EXCHANGE or command == const.CMD_SET_TIME:
            return b""

        if command == const.CMD_GET_STATUS:
            return struct.pack("<I", 0x0000_0001)

        if command == const.CMD_GET_VERSION:
            major, minor = self.firmware
            # uint8-length-prefixed date strings, as on the real device
            date = b"Jun  1 2024 12:00:00"
            return (
                struct.pack("<HH", minor, major)
                + struct.pack("<B", len(date))
                + date
                + struct.pack("<HH", minor, major)
                + struct.pack("<B", len(date))
                + date
            )

        if command == const.CMD_GET_SERIAL:
            return struct.pack("<I", 8) + struct.pack("<II", 0x12345678, 0xABCDEF00)

        if command == const.CMD_FW_SIGNATURE:
            filename = b"rc-100.bin"
            idstring = b"RadiaCode RC-100"
            return (
                struct.pack("<I", 0x1234)
                + struct.pack("<B", len(filename))
                + filename
                + struct.pack("<B", len(idstring))
                + idstring
            )

        if command == const.CMD_RD_VIRT_STRING:
            vs_id = struct.unpack("<I", args[:4])[0]
            if vs_id == const.VS_CONFIGURATION:
                data = CONFIG_TEXT.encode("cp1251")
            elif vs_id == const.VS_SFR_FILE:
                data = (
                    "0x8000:DR_LEV1_uR_h\n0x8001:DR_LEV2_uR_h\n"
                    "0x8024:TEMP_degC\n0x0500:DEVICE_CTRL\n"
                ).encode("ascii")
            elif vs_id == const.VS_TEXT_MESSAGE:
                data = b"RadiaCode RC-100"
            elif vs_id == const.VS_DATA_BUF:
                self.data_buf_reads += 1
                if self._data_buf_windows:
                    if self._data_buf_repeat:
                        data = self._data_buf_windows[0]
                    else:
                        data = self._data_buf_windows.pop(0)
                else:
                    data = DATA_BUF_BUF
            elif vs_id == const.VS_SPECTRUM:
                data = SPECTRUM_DATA
            else:
                return struct.pack("<II", 0, 0)
            return struct.pack("<II", 1, len(data)) + data

        if command == const.CMD_RD_VIRT_SFR_BATCH:
            count = struct.unpack("<I", args[:4])[0]
            ids = struct.unpack(f"<{count}I", args[4 : 4 + 4 * count])
            flags = 0
            values = []
            for index, sfr in enumerate(ids):
                if sfr in self.registers:
                    flags |= 1 << index
                    values.append(self.registers[sfr])
            return struct.pack("<I", flags) + struct.pack(f"<{len(values)}I", *values)

        if command == const.CMD_WR_VIRT_SFR:
            sfr_id = struct.unpack("<I", args[:4])[0]
            if len(args) >= 8:
                value = struct.unpack("<I", args[4:8])[0]
                self.written[sfr_id] = value
                if sfr_id in self.registers:
                    self.registers[sfr_id] = value
            return struct.pack("<I", 1)

        if command == const.CMD_WR_VIRT_STRING:
            return struct.pack("<I", 1)

        raise AssertionError(f"unexpected command {command:#06x}")

# A real device hands out DATA_BUF in windows of roughly one kilobyte. The
# RareData record (battery, accumulated dose) can sit in the *next* window,
# behind the big raw detector blocks - the drain loop has to walk forward.
DATA_BUF_WINDOW_1 = (
    struct.pack("<BBBi", 48, 0, 0, 0) + struct.pack("<ffHHHB", 8.2, 1.03e-5, 5, 7, 0, 0)
    + struct.pack("<BBBi", 49, 1, 1, 10)
    + struct.pack("<HI", 123, 5000)
    + b"\x00" * (123 * 8)
)
DATA_BUF_WINDOW_2 = (
    struct.pack("<BBBi", 50, 0, 3, 40) + struct.pack("<IfHHH", 3600, 1.08e-4, 4111, 8700, 0)
)


class FakeDevice:
    """Fake BLE device carrying registers, firmware and DATA_BUF windows."""

    def __init__(self, registers, firmware=(4, 15), data_buf_windows=None):
        self.registers = registers
        self.firmware = firmware
        self.data_buf_windows = data_buf_windows


async def run() -> None:
    protocol.BleakClient = FakeClient  # use the mock transport

    # --- Full real-time register set (firmware >= 4.8) ---
    client = protocol.RadiaCodeBLE(FakeClient(registers=FULL_REGISTERS))
    await client.connect()
    info = await client.probe()
    assert info.modern is True
    assert info.has_temperature is True
    assert info.firmware == "4.15", info.firmware
    assert info.serial == "12345678-ABCDEF00", info.serial
    assert info.model == "RadiaCode RC-100", info.model
    assert info.spectrum_format == 0
    assert info.alarm_limits == {"l1_cps": 5.0, "l2_cps": 20.0, "l1_urh": 1000.0, "l2_urh": 5000.0}
    assert info.has_device_ctrl is True

    readings = await client.read_realtime()
    assert readings["count_rate"] == 10.0
    assert readings["dose_rate_urh"] == 30.0
    assert readings["accumulated_ur"] == 1000.0
    assert abs(readings["temperature"] - 21.5) < 1e-6

    buf = await client.read_data_buf()
    assert abs(buf["count_rate"] - 2.1) < 1e-6
    assert abs(buf["dose_rate_rh"] - 3.0e-5) < 1e-9
    assert buf["window_count"] == 1234
    assert abs(buf["accumulated_dose_r"] - 1.08e-4) < 1e-9
    assert buf["battery"] == 95.0

    spectrum = await client.read_spectrum()
    assert spectrum.counts == [7, 42, 5]
    assert spectrum.total_counts == 54
    assert spectrum.peak_channel == 1
    assert abs(spectrum.peak_energy_kev - (1.0 + 2.0 * 1)) < 1e-9

    await client.reset_dose()
    await client.reset_spectrum()

    # DEVICE_CTRL: read, then read-modify-write that only touches the
    # LIGHT bit (bit 3) and preserves every other bit.
    assert await client.read_device_ctrl() == 5
    transport = client._client
    await client.set_light(True)
    assert transport.written[const.VSFR_DEVICE_CTRL] == 0b1101
    await client.set_light(False)
    assert transport.written[const.VSFR_DEVICE_CTRL] == 5
    assert await client.read_device_ctrl() == 5

    await client.disconnect()
    print("OK: real-time register path")

    # --- RC-103 firmware 4.14: DATA_BUF stream + TEMP_degC only ---
    client = protocol.RadiaCodeBLE(
        FakeClient(registers=TEMP_ONLY_REGISTERS, firmware=(4, 14))
    )
    await client.connect()
    info = await client.probe()
    assert info.modern is False
    assert info.has_temperature is True
    assert info.firmware == "4.14", info.firmware
    assert info.alarm_limits is None or all(v is None for v in info.alarm_limits.values())

    buf = await client.read_data_buf()
    assert abs(buf["count_rate"] - 2.1) < 1e-6
    assert abs(buf["dose_rate_rh"] - 3.0e-5) < 1e-9
    assert abs(buf["accumulated_dose_r"] - 1.08e-4) < 1e-9

    temperature = await client.read_temperature()
    assert abs(temperature - 23.16) < 1e-6

    # Firmware 4.14 does not expose the control register.
    assert info.has_device_ctrl is False
    assert await client.read_device_ctrl() is None
    try:
        await client.set_light(True)
        raise AssertionError("expected RadiaCodeError")
    except protocol.RadiaCodeError as err:
        assert "control register" in str(err)

    await client.disconnect()
    print("OK: DATA_BUF + temperature-only path")

    # --- DATA_BUF arrives in windows: RareData is in the second window ---
    client = protocol.RadiaCodeBLE(
        FakeDevice(TEMP_ONLY_REGISTERS, (4, 15), [DATA_BUF_WINDOW_1, DATA_BUF_WINDOW_2])
    )
    await client.connect()
    info = await client.probe()
    assert info.modern is False

    buf = await client.read_data_buf(max_chunks=3, delay=0)
    assert abs(buf["count_rate"] - 8.2) < 1e-6, buf
    assert buf["battery"] == 87.0, buf
    assert abs(buf["accumulated_dose_r"] - 1.08e-4) < 1e-9, buf
    assert abs(buf["temperature"] - 21.11) < 1e-6, buf
    assert buf["records"] == ["RealTimeData", "RawData", "RareData"], buf["records"]
    assert client._client.data_buf_reads == 2, f"expected 2 reads, got {client._client.data_buf_reads}"
    await client.disconnect()
    print("OK: DATA_BUF drain across windows")

    # --- DATA_BUF: window cut mid-block (real-world ~1 KB boundary) ---
    # Window 1 is truncated inside the big raw detector block, so RareData
    # sits in the *next* window.  The old seq heuristic bailed out after
    # window 1 and never saw it - byte equality must carry on.
    window_cut = DATA_BUF_WINDOW_1[:1000]
    client = protocol.RadiaCodeBLE(
        FakeDevice(TEMP_ONLY_REGISTERS, (4, 15), [window_cut, DATA_BUF_WINDOW_2])
    )
    await client.connect()
    info = await client.probe()
    assert info.modern is False

    buf = await client.read_data_buf(max_chunks=3, delay=0)
    assert abs(buf["count_rate"] - 8.2) < 1e-6, buf
    assert buf["battery"] == 87.0, buf
    assert abs(buf["accumulated_dose_r"] - 1.08e-4) < 1e-9, buf
    assert buf["records"] == ["RealTimeData", "RareData"], buf["records"]
    await client.disconnect()
    print("OK: DATA_BUF drain across a truncated window")

    # --- DATA_BUF: RareData deep behind a backlog of raw blocks ---
    # A whole minute of raw detector blocks (~12 KB) can sit in front of the
    # RareData record; the drain has to walk through all of them to reach it.
    def raw_window(seq: int, samples: int = 123) -> bytes:
        return (
            struct.pack("<BBBi", seq, 1, 1, 0)
            + struct.pack("<HI", samples, 5000)
            + b"\x00" * (samples * 8)
        )

    backlog = [raw_window(60 + i) for i in range(12)]
    backlog.append(
        struct.pack("<BBBi", 72, 0, 3, 40)
        + struct.pack("<IfHHH", 3600, 2.0e-4, 2150, 6200, 0)
    )
    client = protocol.RadiaCodeBLE(
        FakeDevice(TEMP_ONLY_REGISTERS, (4, 15), backlog)
    )
    await client.connect()
    buf = await client.read_data_buf(max_chunks=16, delay=0, max_seconds=30)
    assert buf["battery"] == 62.0, buf
    assert abs(buf["accumulated_dose_r"] - 2.0e-4) < 1e-9, buf
    assert abs(buf["temperature"] - 1.5) < 1e-6, buf
    assert client._client.data_buf_reads == 13, f"expected 13 reads, got {client._client.data_buf_reads}"
    await client.disconnect()
    print("OK: DATA_BUF drain reaches RareData deep in the backlog")

    # --- Firmware that replays the same window: the drain loop must stop early ---
    device = FakeDevice(TEMP_ONLY_REGISTERS, (4, 15), [DATA_BUF_WINDOW_1])
    device.data_buf_repeat = True
    client = protocol.RadiaCodeBLE(device)
    await client.connect()
    buf = await client.read_data_buf(max_chunks=3, delay=0)
    assert abs(buf["count_rate"] - 8.2) < 1e-6, buf
    assert client._client.data_buf_reads == 2, f"expected 2 reads, got {client._client.data_buf_reads}"
    await client.disconnect()
    print("OK: DATA_BUF replay window detected")

    # --- Firmware 3.x: no VSFR registers at all ---
    client = protocol.RadiaCodeBLE(FakeClient(registers=NO_REGISTERS, firmware=(3, 5)))
    await client.connect()
    info = await client.probe()
    assert info.modern is False
    assert info.has_temperature is False
    assert info.has_device_ctrl is False
    assert await client.read_temperature() is None
    buf = await client.read_data_buf()
    assert abs(buf["count_rate"] - 2.1) < 1e-6
    await client.disconnect()
    print("OK: legacy firmware path")

    # --- Dropped link: the in-flight request must fail fast (milliseconds),
    # not sit out the 10 s command timeout ---
    fake = FakeClient(registers=FULL_REGISTERS)
    rc = protocol.RadiaCodeBLE(fake, sync_time=False)
    await rc.connect()
    transport = rc._client
    assert rc.connected is True
    transport.respond = False  # device stops answering; the link is dropping
    task = asyncio.create_task(rc.read_temperature())
    await asyncio.sleep(0.1)
    assert not task.done()
    transport.simulate_disconnect()
    await asyncio.sleep(0.1)
    assert task.done()
    started = time.monotonic()
    try:
        await task
        raise AssertionError("expected RadiaCodeError after disconnect")
    except protocol.RadiaCodeError as err:
        assert time.monotonic() - started < 2.0, "fast fail took too long"
        assert "lost" in str(err)
    assert rc.connected is False
    await rc.disconnect()
    print("OK: disconnect fast-fail")

    print("All mock protocol tests passed.")


if __name__ == "__main__":
    asyncio.run(run())
