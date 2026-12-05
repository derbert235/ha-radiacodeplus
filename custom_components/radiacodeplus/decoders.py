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

# Human readable names, used for the "records" diagnostic the coordinator
# exposes as an entity attribute.
GROUP_NAMES = {
    GRP_REALTIME: "RealTimeData",
    GRP_RAW_OR_DOSE: "RawData",
    GRP_DOSE_DB: "DoseRateDB",
    GRP_RARE: "RareData",
    GRP_USER: "UserData",
    GRP_SCHEDULE: "ScheduleData",
    GRP_ACCEL: "AccelData",
    GRP_EVENT: "Event",
    GRP_RAW_CPS: "RawCountRate",
    GRP_RAW_DOSE: "RawDoseRate",
}


def _decode_data_buf_records_impl(data: bytes) -> tuple[list[dict[str, Any]], bool]:
    """Decode the DATA_BUF record stream into one dict per record.

    Records are returned in the order the firmware stores them, oldest first
    (the sequence number increases with position). Splitting the stream into
    records lets the caller merge several reads: the firmware only hands out
    about one kilobyte of the buffer per request, so the RareData record
    (battery, accumulated dose) can sit behind the large raw detector blocks.

    Record layout (cross-checked with the cdump/radiacode reference decoder,
    firmware 4.14/4.15, RC-103 and RC-100): header ``seq, eid, gid, ts_offset``
    followed by group-specific fields. The ts offset is in units of 10 ms.

    - gid 0 RealTimeData ``<ffHHHB``: count_rate (cps), dose_rate (R/h)
    - gid 1 RawData ``<ff``: raw count rate and dose rate
    - gid 2 DoseRateDB ``<IffHH``: window count, count rate, dose rate
    - gid 3 RareData ``<IfhHH``: duration, dose (R), temperature, charge
    - gid 4 UserData ``<IffHH``: count, count rate, dose rate (dose counter)
    - gid 5 ScheduleData ``<IffHH``
    - gid 6 AccelData ``<HHH``
    - gid 7 Event ``<BBH``
    - gid 8/9 RawCountRate / RawDoseRate ``<fH``
    - eid 1 gid 1/2/3: raw detector sample blocks (skipped)
    """
    records: list[dict[str, Any]] = []
    pos = 0
    length = len(data)
    next_seq: int | None = None
    truncated = False

    while length - pos >= 7:
        seq, eid, gid, ts_offset = struct.unpack("<BBBi", data[pos : pos + 7])
        pos += 7

        # Records are appended in sequence order; a seq jump means the window
        # is corrupted or truncated, so stop rather than mis-parsing.
        if next_seq is not None and seq != next_seq:
            truncated = True
            break
        next_seq = (seq + 1) % 256

        if eid == 1:
            # Raw detector sample blocks: uint32 sample count + samples. They
            # carry no values but still occupy a sequence number, so keep them
            # in the list to let callers check that the next window continues.
            if gid in (1, 2, 3):
                if length - pos < 6:
                    truncated = True
                    break
                samples, _ms = struct.unpack_from("<HI", data, pos)
                body = 6 + {1: 8, 2: 16, 3: 14}[gid] * samples
                if length - pos < body:
                    truncated = True
                    break
                pos += body
                records.append({"seq": seq, "eid": eid, "gid": gid, "ts_offset": ts_offset})
                continue
            truncated = True
            break

        record: dict[str, Any] = {"seq": seq, "eid": eid, "gid": gid, "ts_offset": ts_offset}

        if gid == GRP_REALTIME:
            if length - pos < 15:
                truncated = True
                break
            count_rate, dose_rate_rh, _c_err, _d_err, _flags, rt_flags = struct.unpack_from(
                "<ffHHHB", data, pos
            )
            pos += 15
            record["count_rate"] = count_rate
            record["dose_rate_rh"] = dose_rate_rh
            record["realtime_flags"] = rt_flags
        elif gid == GRP_RAW_OR_DOSE:
            if length - pos < 8:
                truncated = True
                break
            raw_cps, raw_dose_rh = struct.unpack_from("<ff", data, pos)
            pos += 8
            record["raw_count_rate"] = raw_cps
            record["raw_dose_rate_rh"] = raw_dose_rh
        elif gid in (GRP_DOSE_DB, GRP_USER, GRP_SCHEDULE):
            # DoseRateDB / UserData / ScheduleData share the same layout (16 bytes).
            if length - pos < 16:
                truncated = True
                break
            count, count_rate, dose_rate_rh, _err, _flags = struct.unpack_from(
                "<IffHH", data, pos
            )
            pos += 16
            if gid in (GRP_DOSE_DB, GRP_USER):
                record["count_rate"] = count_rate
                record["dose_rate_rh"] = dose_rate_rh
                record["window_count"] = count
        elif gid == GRP_RARE:
            if length - pos < 14:
                truncated = True
                break
            duration, dose_r, temperature_raw, charge_raw, flags = struct.unpack(
                "<IfhHH", data[pos : pos + 14]
            )
            pos += 14
            record["accumulated_duration_s"] = duration
            record["accumulated_dose_r"] = dose_r
            # The gauge is signed: e.g. -25.0 deg C is stored as (2000 - 2500)
            # wrapped into uint16 and read back as a negative int16.
            record["temperature"] = (temperature_raw - 2000) / 100.0
            # The fuel gauge reports 0 while uninitialised (e.g. on AC power).
            # A zero is a valid reading, so pass it through; the coordinator
            # gates implausible values and keeps the last known reading.
            record["battery"] = charge_raw / 100.0
            # Flags: bit 0x2000 indicates charging (verified against the
            # reference decoder and field observations).
            record["flags"] = flags
            record["charging"] = bool(flags & 0x2000)
        elif gid == GRP_ACCEL:
            if length - pos < 6:
                truncated = True
                break
            pos += 6
        elif gid == GRP_EVENT:
            if length - pos < 4:
                truncated = True
                break
            event, _param, _flags = struct.unpack_from("<BBH", data, pos)
            pos += 4
            record["last_event"] = event
        elif gid in (GRP_RAW_CPS, GRP_RAW_DOSE):
            if length - pos < 6:
                truncated = True
                break
            value, _flags = struct.unpack_from("<fH", data, pos)
            pos += 6
            if gid == GRP_RAW_CPS:
                record["raw_count_rate"] = value
            else:
                record["raw_dose_rate_rh"] = value
        else:
            truncated = True
            break

        records.append(record)

    return records, truncated


def decode_data_buf_records(data: bytes) -> list[dict[str, Any]]:
    """Decode the DATA_BUF record stream into one dict per record.

    Kept for backwards compatibility; see :func:`decode_data_buf_records_full`
    for the richer return value (complete records + truncation flag).
    """
    records, _ = _decode_data_buf_records_impl(data)
    return records


def decode_data_buf_records_full(data: bytes) -> tuple[list[dict[str, Any]], bool]:
    """Decode the DATA_BUF stream; returns (records, truncated).

    ``records`` only holds records whose body fits inside the window.  The
    ``truncated`` flag is True when the window ended inside a record or the
    stream is inconsistent - i.e. the next window continues mid-record and
    the visible part of that record is unrecoverable from this window alone.
    """
    return _decode_data_buf_records_impl(data)


def decode_data_buf(data: bytes) -> dict[str, Any]:
    """Merge one DATA_BUF chunk into the latest values found (newest record wins)."""
    result: dict[str, Any] = {}
    for record in decode_data_buf_records(data):
        for key, value in record.items():
            if key in ("seq", "eid", "gid", "ts_offset"):
                continue
            result[key] = value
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
