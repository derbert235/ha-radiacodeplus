#!/usr/bin/env python3
"""Dump raw protocol responses from a RadiaCode device for debugging.

Usage: python3 tools/debug_raw.py --address <MAC or CoreBluetooth UUID>
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import struct
import sys
import types
from pathlib import Path

_pkg_dir = Path(__file__).parent.parent / "custom_components" / "radiacodeplus"
_PKG = "radiacodeplus_standalone"
_mod = types.ModuleType(_PKG)
_mod.__path__ = [str(_pkg_dir)]
sys.modules[_PKG] = _mod

const = importlib.import_module(f"{_PKG}.const")
protocol = importlib.import_module(f"{_PKG}.protocol")


def hexdump(data: bytes, width: int = 16) -> str:
    lines = []
    for i in range(0, len(data), width):
        chunk = data[i : i + width]
        hexs = " ".join(f"{b:02x}" for b in chunk)
        ascii_ = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{i:06d}  {hexs:<48}  {ascii_}")
    return "\n".join(lines)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", required=True)
    args = parser.parse_args()

    client = protocol.RadiaCodeBLE(args.address)
    await client.connect()

    print("=== GET_VERSION (0x000A) raw ===")
    version = await client._execute(const.CMD_GET_VERSION)
    print(hexdump(version))
    if len(version) >= 4:
        a, b = struct.unpack("<HH", version[:4])
        print(f"first two uint16: {a}, {b}")

    print("\n=== FW_SIGNATURE (0x0101) raw ===")
    try:
        signature = await client._execute(const.CMD_FW_SIGNATURE)
        print(hexdump(signature))
    except Exception as err:
        print(f"error: {err}")

    print("\n=== SFR batch probe (CPS/DR/DS/TEMP) ===")
    ids = [
        const.VSFR_CPS,
        const.VSFR_DR_uR_h,
        const.VSFR_DS_uR,
        const.VSFR_TEMP_degC,
    ]
    try:
        resp = await client._execute(
            const.CMD_RD_VIRT_SFR_BATCH,
            struct.pack(f"<I{len(ids)}I", len(ids), *ids),
        )
        print(hexdump(resp))
        flags = struct.unpack("<I", resp[:4])[0]
        print(f"validity flags: {flags:#010b}")
        for i, rid in enumerate(ids):
            raw = struct.unpack("<I", resp[4 + 4 * i : 8 + 4 * i])[0]
            fl = struct.unpack("<f", struct.pack("<I", raw))[0]
            print(f"  {rid:#06x}: uint={raw} float={fl}")
    except Exception as err:
        print(f"error: {err}")

    print("\n=== DATA_BUF (VS 0x0100) raw ===")
    try:
        buf = await client._read_virtual_string(const.VS_DATA_BUF)
        print(f"length: {len(buf)}")
        print(hexdump(buf, width=12))
    except Exception as err:
        print(f"error: {err}")

    print("\n=== CONFIGURATION (VS 0x0002) raw ===")
    try:
        cfg = await client._read_virtual_string(const.VS_CONFIGURATION)
        print(cfg.decode("cp1251", "replace"))
    except Exception as err:
        print(f"error: {err}")

    await client.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
