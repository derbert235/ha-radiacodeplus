"""Pure request framing helpers (unit-testable, no HA/bleak dependency)."""

from __future__ import annotations

import struct

MAX_WRITE_CHUNK = 18  # the device only accepts writes of at most 18 bytes


def build_request(command: int, args: bytes, seq: int) -> bytes:
    """Build a full BLE request for one protocol command.

    Layout: uint32 total length, uint16 command id, uint8 zero, uint8
    sequence number (0x80 + n % 32), then the command arguments.
    """
    header = struct.pack("<HBB", command, 0, seq)
    request = header + args
    return struct.pack("<I", len(request)) + request


def split_for_write(data: bytes) -> list[bytes]:
    """Split a request into the <= 18-byte chunks the device expects."""
    return [data[i : i + MAX_WRITE_CHUNK] for i in range(0, len(data), MAX_WRITE_CHUNK)]
