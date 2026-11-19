#!/usr/bin/env python3
"""Standalone tool to test RadiaCode devices over Bluetooth (no Home Assistant).

Usage:
    python3 tools/radiacode_test.py --scan            # list all nearby BLE devices
    python3 tools/radiacode_test.py                   # auto-scan for any RadiaCode
    python3 tools/radiacode_test.py --address <MAC or CoreBluetooth UUID>

Requires: pip install bleak
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import types
from pathlib import Path

from bleak import BleakScanner

# Import the integration as a package without requiring Home Assistant.
_PKG = "radiacodeplus_standalone"
_pkg_dir = Path(__file__).parent.parent / "custom_components" / "radiacodeplus"
_pkg_module = types.ModuleType(_PKG)
_pkg_module.__path__ = [str(_pkg_dir)]
sys.modules[_PKG] = _pkg_module

const = importlib.import_module(f"{_PKG}.const")
protocol = importlib.import_module(f"{_PKG}.protocol")

SERVICE_UUID = const.SERVICE_UUID
RadiaCodeBLE = protocol.RadiaCodeBLE
RadiaCodeError = protocol.RadiaCodeError


def is_radiacode(device) -> bool:
    name = (device.name or "").lower()
    # bleak 4.x exposes service_uuids directly; bleak 3.x only returns
    # OS-specific details in device.details. The name check is sufficient
    # for RadiaCode devices, which always advertise their name.
    service_uuids = [u.lower() for u in (getattr(device, "service_uuids", None) or [])]
    return SERVICE_UUID in service_uuids or name.startswith(("radiacode", "rc-"))


def rssi_of(device) -> str:
    """Best-effort RSSI, whatever this bleak version/OS provides."""
    rssi = getattr(device, "rssi", None)
    if rssi is None:
        details = getattr(device, "details", None)
        if isinstance(details, dict):
            rssi = details.get("RSSI")
        elif isinstance(details, tuple) and len(details) >= 3:
            # bleak 3.x on macOS: (service_uuids, name, rssi)
            rssi = details[2]
    return f"{rssi} dB" if rssi is not None else ""


async def scan_only(timeout: float) -> int:
    """List every BLE device in range and highlight RadiaCode detectors."""
    print(f"Scanning for {timeout:.0f} s ... (press the device button to wake it)")
    devices = await BleakScanner.discover(timeout=timeout)
    radiacode = [d for d in devices if is_radiacode(d)]
    print(f"{len(devices)} BLE device(s) in range:")
    for d in sorted(devices, key=lambda d: (not is_radiacode(d), d.address)):
        mark = "  ← RadiaCode" if is_radiacode(d) else ""
        print(f"  {d.address}  {d.name or '(unnamed)':<30} {rssi_of(d)}{mark}")
    if not radiacode:
        print(
            "\nNo RadiaCode advertising. The detector is asleep: press its button "
            "or connect the charger, then scan again."
        )
        return 1
    return 0


async def main() -> int:
    parser = argparse.ArgumentParser(description="Read a RadiaCode device via BLE")
    parser.add_argument("--address", help="Bluetooth address (MAC or CoreBluetooth UUID)")
    parser.add_argument("--cycles", type=int, default=5, help="number of read cycles")
    parser.add_argument(
        "--scan", action="store_true", help="only scan and list nearby BLE devices"
    )
    parser.add_argument(
        "--timeout", type=float, default=10.0, help="scan duration in seconds"
    )
    args = parser.parse_args()

    if args.scan:
        return await scan_only(args.timeout)

    address = args.address
    if address is None:
        print("Scanning for RadiaCode devices ...")
        devices = await BleakScanner.discover(timeout=10)
        candidates = [d for d in devices if is_radiacode(d)]
        if not candidates:
            print("No RadiaCode device found. Is it powered on and in range?")
            return 1
        for d in candidates:
            print(f"  {d.address}  {d.name}")
        address = candidates[0].address

    print(f"Connecting to {address} ...")
    client = RadiaCodeBLE(address)
    try:
        await client.connect()
        info = await client.probe()
        print(f"Model:     {info.model or 'RadiaCode'}")
        print(f"Serial:    {info.serial}")
        print(f"Firmware:  {info.firmware}  (real-time registers: {info.modern}, spectrum format: {info.spectrum_format})")
        if info.alarm_limits:
            print(f"Alarm limits: {json.dumps(info.alarm_limits)}")

        for _ in range(args.cycles):
            if info.modern:
                readings = await client.read_realtime()
            else:
                buf = await client.read_data_buf()
                readings = {
                    "count_rate": buf.get("count_rate"),
                    "dose_rate_urh": (buf.get("dose_rate_rh") or 0) * 1_000_000,
                    "accumulated_ur": buf.get("accumulated_ur"),
                    "temperature": buf.get("temperature"),
                }
                if readings["temperature"] is None and info.has_temperature:
                    readings["temperature"] = await client.read_temperature()
            battery = buf.get("battery") if not info.modern else None
            if info.modern:
                buf = await client.read_data_buf()
                battery = buf.get("battery")

            try:
                spectrum = await client.read_spectrum()
                total = spectrum.total_counts
                peak = spectrum.peak_channel
                peak_kev = round(spectrum.peak_energy_kev, 1)
                live = spectrum.live_time
            except RadiaCodeError as err:
                total = peak = peak_kev = live = None
                print(f"spectrum error: {err}")

            print(
                f"CPS: {readings['count_rate']} | "
                f"Dose: {readings['dose_rate_urh']} µR/h "
                f"({round((readings['dose_rate_urh'] or 0) / 100, 3)} µSv/h) | "
                f"Accum: {readings['accumulated_ur']} µR | "
                f"Temp: {readings['temperature']} °C | "
                f"Battery: {battery} % | "
                f"Spectrum: {total} counts ({peak_kev} keV peak, live {live} s)"
            )
            await asyncio.sleep(2)
    except RadiaCodeError as err:
        print(f"Error: {err}")
        return 1
    finally:
        await client.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
