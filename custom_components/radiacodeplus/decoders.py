"""Pure decoders for RadiaCode DATA_BUF and SPECTRUM payloads.

These functions have no Home Assistant dependencies and are unit-testable
against recorded device captures (see tests/test_decoders.py).

Units:
- count_rate: counts per second
- dose_rate_rh / accumulated_dose_r: Roentgen (device native unit of the
  buffered record stream)
- temperature: degrees Celsius
- battery: percent (0-100)
"""

from __future__ import annotations

import struct
from typing import Any

# Record groups in the DATA_BUF stream (eid, gid)
GRP_REALTIME = 0
GRP_RAW_OR_DOSE = 1
GRP_DOSE_DB = 2
GRP_RARE = 3
GRP_USER = 4
GRP_SCHEDULE = 5
GRP_ACCEL = 6
GRP_EVENT = 7
GRP_RAW_CPS = 8
GRP_RAW_DOSE = 9


def decode_data_buf(data: bytes) -> dict[str, Any]:
    """Decode the DATA_BUF record stream and return the latest values found.

    The record layout is the same for all firmware generations (verified on
    RC-103 firmware 4.14 and RC-100 firmware 3.x): every record starts with
    seq/eid/gid/ts_offset, followed by group-specific fields.

    RealTimeData (gid 0): count_rate (cps), dose_rate (R/h), error values, flags.
    RareData (gid 3): duration, dose (R), temperature, charge level.
    DoseCounter (gid 4): accumulated dose in µR.
    """
    result: dict[str, Any] = {}
    pos = 0
    length = len(data)

    while length - pos >= 7:
        _seq, eid, gid, _ts_offset = struct.unpack("<BBBi", data[pos : pos + 7])
        pos += 7

        if eid != 0:
            # eid == 1 records are raw detector sample blocks; skip them.
            if eid == 1 and gid in (1, 2, 3):
                if length - pos < 6:
                    break
                samples, _ms = struct.unpack_from("<HI", data, pos)
                pos += 6 + {1: 8, 2: 16, 3: 14}[gid] * samples
                continue
            break

        if gid == GRP_REALTIME:
            if length - pos < 15:
                break
            count_rate, dose_rate_rh = struct.unpack_from("<ff", data, pos)
            pos += 15
            result["count_rate"] = count_rate
            result["dose_rate_rh"] = dose_rate_rh
        elif gid == GRP_RAW_OR_DOSE:
            if length - pos < 8:
                break
            raw_cps, raw_dose_rh = struct.unpack_from("<ff", data, pos)
            pos += 8
            result["raw_count_rate"] = raw_cps
            result["raw_dose_rate_rh"] = raw_dose_rh
        elif gid == GRP_DOSE_DB:
            if length - pos < 18:
                break
            pos += 18
        elif gid == GRP_RARE:
            if length - pos < 14:
                break
            # The temperature is an int16 centi-degrees value with a +20 degC
            # offset; "h" (int16) instead of "H" (uint16) is what the
            # 303Bryan/ha-radiacode clients use, so sub-zero temperatures
            # decode to plausible values instead of ~600 degC.
            duration, dose_r, temperature_raw, charge_raw, _flags = struct.unpack(
                "<IfhHH", data[pos : pos + 14]
            )
            pos += 14
            result["accumulated_duration_s"] = duration
            result["accumulated_dose_r"] = dose_r
            result["temperature"] = (temperature_raw - 2000) / 100.0
            # Always expose the charge level (0-100 %).  The firmware can
            # report 0 while the fuel gauge is uninitialised (e.g. USB
            # power); the coordinator caches the last known value and keeps
            # reporting it, the same policy as 303Bryan/ha-radiacode.
            result["battery"] = charge_raw / 100.0
        elif gid == GRP_USER:
            # GRP_DoseCounter on RC-103: uint32 accumulated dose in µR + flags.
            if length - pos < 6:
                break
            dose_ur, _flags = struct.unpack_from("<IH", data, pos)
            pos += 6
            result["accumulated_ur"] = float(dose_ur)
        elif gid == GRP_SCHEDULE:
            if length - pos < 18:
                break
            pos += 18
        elif gid == GRP_ACCEL:
            if length - pos < 6:
                break
            pos += 6
        elif gid == GRP_EVENT:
            if length - pos < 4:
                break
            pos += 4
        elif gid in (GRP_RAW_CPS, GRP_RAW_DOSE):
            if length - pos < 6:
                break
            pos += 6
        else:
            break

    return result


def decode_spectrum(data: bytes, format_version: int) -> dict[str, Any]:
    """Decode the SPECTRUM virtual string.

    Format 0: 128 x uint32 counts. Format 1: run-length encoded counts.
    Returns counts (list[int]), live_time (seconds) and the energy
    calibration coefficients a0, a1, a2 (keV).
    """
    if len(data) < 16:
        raise ValueError("spectrum payload too short")

    live_time, a0, a1, a2 = struct.unpack("<Ifff", data[:16])
    counts: list[int] = []

    if format_version == 0:
        body = data[16:]
        n = len(body) // 4
        counts = list(struct.unpack(f"<{n}I", body[: n * 4]))
    else:
        pos = 16
        last = 0
        while pos + 2 <= len(data):
            u16 = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            repeat = (u16 >> 4) & 0x0FFF
            vlen = u16 & 0x0F
            for _ in range(repeat):
                if vlen == 0:
                    value = 0
                elif vlen == 1:
                    if pos + 1 > len(data):
                        raise ValueError("truncated spectrum payload (vlen=1)")
                    value = struct.unpack_from("<B", data, pos)[0]
                    pos += 1
                elif vlen == 2:
                    if pos + 1 > len(data):
                        raise ValueError("truncated spectrum payload (vlen=2)")
                    value = last + struct.unpack_from("<b", data, pos)[0]
                    pos += 1
                elif vlen == 3:
                    if pos + 2 > len(data):
                        raise ValueError("truncated spectrum payload (vlen=3)")
                    value = last + struct.unpack_from("<h", data, pos)[0]
                    pos += 2
                elif vlen == 4:
                    if pos + 3 > len(data):
                        raise ValueError("truncated spectrum payload (vlen=4)")
                    a, b, c = struct.unpack_from("<BBb", data, pos)
                    pos += 3
                    value = last + ((c << 16) | (b << 8) | a)
                elif vlen == 5:
                    if pos + 4 > len(data):
                        raise ValueError("truncated spectrum payload (vlen=5)")
                    value = last + struct.unpack_from("<i", data, pos)[0]
                    pos += 4
                else:
                    raise ValueError(f"unsupported spectrum vlen={vlen}")
                last = value
                counts.append(value)

    return {
        "counts": counts,
        "live_time": float(live_time),
        "a0": a0,
        "a1": a1,
        "a2": a2,
    }


def channel_energy(channel: int, a0: float, a1: float, a2: float) -> float:
    """Convert a spectrum channel number to energy in keV."""
    return a0 + a1 * channel + a2 * channel * channel
