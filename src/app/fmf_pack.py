"""FM27 training schedule (.fmf) archive writer / reader.

A training schedule archive holds one `.tsc` week record: 7 day blocks (Monday..Sunday),
3 session slots per day (FM27 internal session codes) plus one helper word.  The archive
itself is SI's plain (unencrypted) `.fmf` container: 26-byte header, zstd-compressed `.tsc`
payload, a 9-byte footer that the directory pointer overlaps, then a zstd directory with
one `.tsc` entry.

Layout mirrors the public notes in fm27-trainer (MIT) docs/TECHNICAL.md + app/src/fmf.rs.
"""
from __future__ import annotations

import struct
from pathlib import Path

try:  # Python 3.14+
    from compression import zstd  # type: ignore
except Exception:  # pragma: no cover
    from backports import zstd  # type: ignore

EMPTY_CODE = 0xFFFF          # "no session" marker in an exported week
HEADER_FIXED = b"\x11\x00\x00\x00\x00\x00\x00\x00\x03"
TSC_HEADER = bytes([3, 1, ord("c"), ord("s"), ord("t"), ord("."), 3, 0, 5, 1, 0, 0, 0, 1])


def _zstd_compress(data: bytes, level: int = 1) -> bytes:
    return zstd.compress(data, level=level)


def _zstd_decompress(data: bytes, limit: int = 1 << 20) -> bytes:
    out = zstd.decompress(data)
    if len(out) > limit:
        raise ValueError("fmf entry too large")
    return out


# ------------------------------------------------------------------ .tsc (a training week)
def encode_week(days: list[list[int]]) -> bytes:
    """days: 7 x 3 session codes (Monday..Sunday). None / -1 are written as EMPTY_CODE."""
    if len(days) != 7 or any(len(d) != 3 for d in days):
        raise ValueError("week must be 7 days x 3 slots")
    out = bytearray(TSC_HEADER)
    for d in days:
        block = bytearray([4, 0, 0, 0, 0, 0, 0, 0])
        for i, code in enumerate(d):
            c = EMPTY_CODE if code is None or code < 0 else int(code)
            struct.pack_into("<H", block, 1 + 2 * i, c)
        out += block
    return bytes(out)


def decode_week(tsc: bytes) -> list[list[int | None]]:
    if tsc[2:6] != b"cst.":
        raise ValueError("not a .tsc training week")
    body = tsc[14:70]
    if len(body) != 56:
        raise ValueError("incomplete training week")
    days: list[list[int | None]] = []
    for k in range(7):
        blk = body[k * 8:(k + 1) * 8]
        if blk[0] != 4 or blk[7] != 0:
            raise ValueError("invalid training day block")
        row: list[int | None] = []
        for i in range(3):
            (code,) = struct.unpack_from("<H", blk, 1 + 2 * i)
            row.append(code)
        days.append(row)
    return days


# ------------------------------------------------------------------ .fmf container
def build_fmf(days: list[list[int]], name: str = "") -> bytes:
    """Build a plain SI `.fmf` archive holding one weekly training schedule."""
    week = encode_week(days)
    payload = _zstd_compress(week, level=1)
    out = bytearray()
    out += b"\x02\x01fmf.\x08\x00\x00"            # 0..8
    out += b"\x00" * 8                              # 9..16: directory offset (filled below)
    out += HEADER_FIXED                             # 17..25
    out += payload
    offset = len(out) - 9                           # directory overlaps the last 9 payload bytes
    struct.pack_into("<Q", out, 9, offset)
    out += bytes([2, 1, ord("f"), ord("m"), ord("f"), ord("."), 8, 0, 0])
    # zstd directory (SI manifest): root string, file count, entry(name, ext, 5 x u64), dir count
    manifest = bytearray()
    root = name.encode("utf-8")
    manifest += struct.pack("<I", len(root)) + root
    manifest += struct.pack("<I", 1)                # one file
    manifest += struct.pack("<I", 0)                # entry name ""
    manifest += struct.pack("<I", 4) + b".tsc"
    manifest += struct.pack("<5Q", 0, len(payload), len(week), 0, 0)
    manifest += struct.pack("<I", 0)                # zero sub-directories
    out += _zstd_compress(bytes(manifest), level=1)
    return bytes(out)


def parse_fmf(data: bytes) -> dict:
    """Parse a plain `.fmf` archive -> {"week": 7x3 codes, "name": str}"."""
    if data[2:6] != b"fmf.":
        raise ValueError("not a plain fmf archive")
    idx_off = struct.unpack_from("<Q", data, 9)[0]
    if data[idx_off + 11:idx_off + 15] != b"fmf.":
        raise ValueError("invalid fmf directory")
    manifest = _zstd_decompress(data[idx_off + 18:], 256 * 1024)

    def rd_str(buf: bytes, pos: int):
        (n,) = struct.unpack_from("<I", buf, pos)
        pos += 4
        return buf[pos:pos + n].decode("utf-8", "replace"), pos + n

    root, pos = rd_str(manifest, 0)
    (nf,) = struct.unpack_from("<I", manifest, pos)
    pos += 4
    week = None
    name = ""
    for _ in range(nf):
        fname, pos = rd_str(manifest, pos)
        ext, pos = rd_str(manifest, pos)
        off, size, raw_len, _t1, _t2 = struct.unpack_from("<5Q", manifest, pos)
        pos += 40
        if ext.lower() != ".tsc":
            continue
        start = 26 + off
        rec = data[start:start + size]
        tsc = _zstd_decompress(rec, 1 << 16)
        if len(tsc) != raw_len:
            raise ValueError("incomplete schedule entry")
        week = decode_week(tsc)
        name = fname or root
    if week is None:
        raise ValueError("no .tsc entry in archive")
    return {"week": week, "name": name}


def write_fmf(path: Path, days: list[list[int]], name: str = "") -> dict:
    """Write a schedule archive and verify it by parsing it back."""
    data = build_fmf(days, name)
    parsed = parse_fmf(data)
    if parsed["week"] != [[int(c) for c in d] for d in days]:
        raise ValueError("fmf round-trip mismatch")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": str(path), "bytes": len(data)}
