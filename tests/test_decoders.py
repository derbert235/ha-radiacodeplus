"""Unit tests for the pure protocol helpers and decoders.

Run with pytest (or directly: python3 tests/test_decoders.py).
"""

from __future__ import annotations

import importlib
import struct
import sys
import types
from pathlib import Path

# Import the integration modules without triggering the Home Assistant
# package __init__.py (which requires Home Assistant itself).
_PKG = "radiacodeplus_standalone"
_pkg_dir = Path(__file__).parent.parent / "custom_components" / "radiacodeplus"
_pkg_module = types.ModuleType(_PKG)
_pkg_module.__path__ = [str(_pkg_dir)]
sys.modules[_PKG] = _pkg_module

decoders = importlib.import_module(f"{_PKG}.decoders")
framing = importlib.import_module(f"{_PKG}.framing")

decode_data_buf = decoders.decode_data_buf
decode_spectrum = decoders.decode_spectrum
MAX_WRITE_CHUNK = framing.MAX_WRITE_CHUNK


build_request = framing.build_request


def test_request_framing() -> None:
    req = build_request(0x0826, struct.pack("<I", 0x0200), 0x80)
    assert req == struct.pack("<I", 8) + struct.pack("<HBB", 0x0826, 0, 0x80) + struct.pack("<I", 0x0200)
    assert len(req) == 4 + 4 + 4


def test_chunking_respects_18_bytes() -> None:
    payload = build_request(0x0826, struct.pack("<I", 0x0100), 0x81)
    chunks = [payload[i : i + MAX_WRITE_CHUNK] for i in range(0, len(payload), MAX_WRITE_CHUNK)]
    assert all(len(c) <= MAX_WRITE_CHUNK for c in chunks)
    assert b"".join(chunks) == payload


def _record(seq: int, eid: int, gid: int, ts: int) -> bytes:
    return struct.pack("<BBBi", seq, eid, gid, ts)


def test_decode_data_buf_modern() -> None:
    data = _record(1, 0, 0, 0) + struct.pack("<ffHHHB", 1.5, 0.0003, 10, 12, 0, 0)
    data += _record(2, 1, 1, 10) + struct.pack("<HI", 1, 50) + struct.pack("<Q", 1)
    data += _record(3, 0, 1, 20) + struct.pack("<ff", 1.4, 0.00028)
    data += _record(4, 0, 2, 25) + struct.pack("<IffHH", 600, 1.6, 0.00031, 12, 0)
    data += _record(5, 0, 4, 30) + struct.pack("<IffHH", 500, 1.5, 0.0003, 10, 0)
    data += _record(6, 0, 3, 40) + struct.pack("<IfHHH", 3600, 1.08e-4, 2250, 9800, 0)
    data += _record(7, 0, 7, 50) + struct.pack("<BBH", 1, 0, 0)
    data += _record(8, 0, 8, 60) + struct.pack("<fH", 1.45, 0)
    data += _record(9, 0, 9, 70) + struct.pack("<fH", 0.00029, 0)

    result = decode_data_buf(data)
    assert abs(result["count_rate"] - 1.5) < 1e-6
    assert abs(result["dose_rate_rh"] - 0.0003) < 1e-9
    assert abs(result["raw_dose_rate_rh"] - 0.00029) < 1e-9
    assert result["window_count"] == 500
    assert result["battery"] == 98.0
    assert result["temperature"] == 2.5
    assert abs(result["accumulated_dose_r"] - 1.08e-4) < 1e-9
    assert result["last_event"] == 1


def test_decode_data_buf_records_lists_every_record() -> None:
    data = _record(10, 0, 0, 0) + struct.pack("<ffHHHB", 2.0, 4e-5, 5, 6, 0, 0)
    data += _record(11, 1, 1, 5) + struct.pack("<HI", 2, 50) + struct.pack("<2Q", 1, 2)
    data += _record(12, 0, 3, 10) + struct.pack("<IfHHH", 60, 1e-5, 2300, 9100, 0)

    records = decoders.decode_data_buf_records(data)
    assert [r["seq"] for r in records] == [10, 11, 12]
    assert records[1]["gid"] == 1 and "count_rate" not in records[1]
    assert records[2]["battery"] == 91.0
    assert records[2]["temperature"] == 3.0


def test_decode_data_buf_seq_jump_stops() -> None:
    # A truncated/corrupt window must not produce garbage values.
    data = _record(10, 0, 0, 0) + struct.pack("<ffHHHB", 2.0, 4e-5, 5, 6, 0, 0)
    data += _record(13, 0, 0, 5) + struct.pack("<ffHHHB", 9.9, 9e-4, 1, 1, 0, 0)
    result = decode_data_buf(data)
    assert abs(result["count_rate"] - 2.0) < 1e-6


def test_decode_data_buf_sample_block_only() -> None:
    # Real RC-103 buffer: RealTimeData followed by a raw sample block only.
    data = _record(0x30, 0, 0, 338055336) + struct.pack("<ffHHHB", 6.191, 9e-6, 49, 164, 0x4040, 0)
    data += _record(0x31, 1, 1, 338061761) + struct.pack("<HI", 2, 50) + struct.pack("<2I", 1, 2)

    result = decode_data_buf(data)
    assert abs(result["count_rate"] - 6.191) < 1e-6
    assert abs(result["dose_rate_rh"] - 9e-6) < 1e-9


def test_decode_rare_data_charge_values() -> None:
    # A charge of 0 (fuel gauge uninitialised, e.g. USB power) must surface
    # as 0.0 % instead of being dropped: the coordinator keeps the last
    # known value, so the sensor never goes unknown after the first reading.
    data = _record(1, 0, 3, 0) + struct.pack("<IfhHH", 3600, 1.08e-4, 2250, 0, 0)
    result = decode_data_buf(data)
    assert result["battery"] == 0.0

    data = _record(2, 0, 3, 10) + struct.pack("<IfhHH", 3600, 1.08e-4, 2250, 5000, 0)
    assert decode_data_buf(data)["battery"] == 50.0

    data = _record(3, 0, 3, 20) + struct.pack("<IfhHH", 3600, 1.08e-4, 2250, 10000, 0)
    assert decode_data_buf(data)["battery"] == 100.0


def test_decode_rare_data_sub_zero_temperature() -> None:
    # raw 65036 is -500 as int16 -> (-500 - 2000)/100 = -25 degC.
    # (The old uint16 interpretation would have decoded ~630 degC.)
    data = _record(1, 0, 3, 0) + struct.pack("<IfhHH", 3600, 1.08e-4, -500, 5000, 0)
    result = decode_data_buf(data)
    assert result["temperature"] == -25.0
    assert result["battery"] == 50.0


def test_decode_spectrum_v0() -> None:
    counts = list(range(128))
    data = struct.pack("<Ifff", 60, 1.0, 2.0, 0.001) + struct.pack("<128I", *counts)
    spectrum = decode_spectrum(data, 0)
    assert spectrum["counts"] == counts
    assert spectrum["live_time"] == 60.0
    assert sum(spectrum["counts"]) == sum(range(128))


def test_decode_spectrum_v1_rle() -> None:
    # channel values: [0,0,5,7,10] via vlen=0, vlen=2(+5), vlen=2(+2), vlen=2(+3)
    body = struct.pack("<H", (2 << 4) | 0)          # two zeros
    body += struct.pack("<H", (1 << 4) | 2) + struct.pack("<b", 5)   # 0 -> 5
    body += struct.pack("<H", (1 << 4) | 2) + struct.pack("<b", 2)   # 5 -> 7
    body += struct.pack("<H", (1 << 4) | 2) + struct.pack("<b", 3)   # 7 -> 10
    data = struct.pack("<Ifff", 120, 0.5, 1.5, 0.0) + body
    spectrum = decode_spectrum(data, 1)
    assert spectrum["counts"] == [0, 0, 5, 7, 10]
    assert spectrum["live_time"] == 120.0


if __name__ == "__main__":
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK: {name}")
    print("All decoder tests passed.")
