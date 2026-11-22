#!/usr/bin/env python3
"""Probe how the DATA_BUF record stream behaves on a live device.

The RC-103 with firmware 4.15 has no CPS/DR/DS registers: count rate, dose and
battery come from the buffered DATA_BUF stream. Battery and accumulated dose
live in "RareData" records (eid 0, gid 3) - this tool checks whether those
records are reachable at all, and whether a read drains the buffer or returns
the same window again.

Usage:
    python3 tools/databuf_probe.py                 # auto-scan, wait until awake
    python3 tools/databuf_probe.py --address <uuid>
    python3 tools/databuf_probe.py --reads 12 --gap 5
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import struct
import sys
import time
import types
from pathlib import Path

from bleak import BleakScanner

_PKG = "radiacodeplus_standalone"
_pkg_dir = Path(__file__).parent.parent / "custom_components" / "radiacodeplus"
_mod = types.ModuleType(_PKG)
_mod.__path__ = [str(_pkg_dir)]
sys.modules[_PKG] = _mod

const = importlib.import_module(f"{_PKG}.const")
protocol = importlib.import_module(f"{_PKG}.protocol")
decoders = importlib.import_module(f"{_PKG}.decoders")

GROUP_NAMES = {
    0: "RealTimeData",
    1: "RawData",
    2: "DoseRateDB",
    3: "RareData",
    4: "UserData",
    5: "ScheduleData",
    6: "AccelData",
    7: "Event",
    8: "RawCountRate",
    9: "RawDoseRate",
}


def records(data: bytes) -> list[tuple[int, int, int, int]]:
    """Walk the record stream and return (seq, eid, gid, ts) for each record."""
    out: list[tuple[int, int, int, int]] = []
    pos = 0
    while len(data) - pos >= 7:
        seq, eid, gid, ts = struct.unpack("<BBBi", data[pos : pos + 7])
        out.append((seq, eid, gid, ts))
        pos += 7
        if eid == 1 and gid in (1, 2, 3):
            if len(data) - pos < 6:
                break
            samples, _ms = struct.unpack_from("<HI", data, pos)
            pos += 6 + {1: 8, 2: 16, 3: 14}[gid] * samples
        elif gid == 0:
            pos += 15
        elif gid == 1:
            pos += 8
        elif gid in (2, 4, 5):
            pos += 16
        elif gid == 3:
            pos += 14
        elif gid == 6:
            pos += 6
        elif gid == 7:
            pos += 4
        elif gid in (8, 9):
            pos += 6
        else:
            break
    return out


async def find_device(address: str | None):
    devices = await BleakScanner.discover(timeout=15)
    for d in devices:
        name = (d.name or "").lower()
        uuids = [u.lower() for u in (getattr(d, "service_uuids", None) or [])]
        if address and d.address == address:
            return d
        if const.SERVICE_UUID in uuids or name.startswith(("radiacode", "rc-")):
            return d
    return None


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--address")
    parser.add_argument("--reads", type=int, default=10)
    parser.add_argument("--gap", type=float, default=5.0)
    parser.add_argument("--wait", type=float, default=300.0, help="max seconds to wait for the device to wake up")
    args = parser.parse_args()

    deadline = time.time() + args.wait
    device = None
    print("Waiting for the RadiaCode to advertise (press its button, or wait for HA to poll it) ...")
    while device is None and time.time() < deadline:
        device = await find_device(args.address)
        if device is None:
            await asyncio.sleep(5)
    if device is None:
        print("No RadiaCode found in range.")
        return 1

    print(f"Device: {device.address}  {device.name}")
    client = protocol.RadiaCodeBLE(device)
    try:
        await client.connect()
        info = await client.probe()
        print(f"Firmware {info.firmware}, real-time registers: {info.modern}")

        first_seq = None
        rare_seen = 0
        for i in range(1, args.reads + 1):
            data = await client._read_virtual_string(const.VS_DATA_BUF)
            recs = records(data)
            decoded = decoders.decode_data_buf(data)
            gids = ", ".join(f"{GROUP_NAMES.get(g, g)}(seq {s})" for s, _e, g, _t in recs) or "(empty)"
            print(
                f"read {i:2d}: {len(data):5d} bytes | {len(recs)} records | {gids} | "
                f"battery={decoded.get('battery')} accum_dose_r={decoded.get('accumulated_dose_r')} "
                f"cps={decoded.get('count_rate')}"
            )
            if any(g == 3 for _s, _e, g, _t in recs):
                rare_seen += 1
            if recs:
                if first_seq is not None and recs[0][0] == first_seq:
                    print("   -> firmware returns the SAME records again (buffer is not drained)")
                first_seq = recs[0][0]
            await asyncio.sleep(args.gap)

        print(f"\nRareData (gid 3) seen in {rare_seen} of {args.reads} reads.")
    except protocol.RadiaCodeError as err:
        print(f"Error: {err}")
        return 1
    finally:
        await client.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
