"""Create an adjusted COPY of an FM27 save (the original save is never modified).

Only two per-player training values are patched inside the `game_db` section:

* individual training intensity byte — located at `training_trailer - 15`:
    0 = half (减量), 1 = normal (正常), 2 = double (加练), 0xFF = automatic (自动)
* weaker-foot training flag — located at `training_trailer - 10`, bit 0x20

The save is a zstd-frame container: a 26-byte header, frames, and a trailing directory
(zstd-compressed) listing each frame's relative offset / compressed size / decompressed
size. Rebuilding therefore means: recompress the patched `game_db` frame, shift the
following bytes, rewrite the directory entries and the trailer pointer in the header.
All other frames (including unlisted regions) are copied byte-for-byte.
"""
from __future__ import annotations

import os
import shutil
import struct
import time
import uuid
from dataclasses import replace
from pathlib import Path

from fmsave import _container as C
from fmsave._scan import read_length_prefixed_string, read_u32

try:  # Python 3.14+
    from compression import zstd  # type: ignore
except Exception:  # pragma: no cover - normal on 3.13 builds
    from backports import zstd  # type: ignore

from .paths import DATA_DIR
from .ingest import copy_save_to_temp  # noqa: F401  (re-exported for callers)

GAME_DB = "game_db"
INTENSITY_BYTES = {"half": 0, "normal": 1, "double": 2, "automatic": 255}
INTENSITY_KEYS = {0: "half", 1: "normal", 2: "double", 255: "automatic"}
WEAKER_FOOT_BIT = 0x20
TRAINER_BLOCK_NAME = "training_man"  # not patched: team calendar layout unsupported on 27.2.1


# --------------------------------------------------------------------------- locate
def _training_trailer() -> bytes:
    """Bytes of the individual-training date trailer used by fmsave to find each block."""
    from fmsave.readers.players import _TRAINING_DATE_TRAILER

    return _TRAINING_DATE_TRAILER


def locate_training_blocks(save_path: str | Path) -> dict[int, dict]:
    """Map player uid -> byte offsets of the intensity / flags fields inside `game_db`."""
    import fmsave
    from fmsave.readers._common import GAME_DB_SECTION

    trailer = _training_trailer()
    out: dict[int, dict] = {}
    s = fmsave.open(str(save_path))
    try:
        ctx = s._context
        with ctx.section(GAME_DB_SECTION) as gd:
            recs = ctx.player_records()
            ext = recs.layout.decode_extent
            offs = recs.record_offsets
            n = len(offs)
            for pos, uid in enumerate(recs.uids):
                if uid in out:
                    continue
                off = offs[pos]
                nxt = offs[pos + 1] if pos + 1 < n else len(gd)
                start = off + ext
                if start >= nxt:
                    continue
                i = gd.find(trailer, start + 15, nxt)
                if i < 0:
                    continue
                int_off, flags_off = i - 15, i - 10
                if int_off <= off or flags_off <= off or flags_off >= nxt:
                    continue
                out[int(uid)] = {"trailer": i, "intensity": int_off, "flags": flags_off}
    finally:
        try:
            s.close()
        except Exception:
            pass
    return out


# --------------------------------------------------------------------------- container
def _zstd_compress(data: bytes, level: int = 3) -> bytes:
    return zstd.compress(data, level=level)


def _decompress(data: bytes, expected: int, name: str) -> bytes:
    return C.decompress_frame(data, expected_size=expected, cap=max(expected, 1) + 1024,
                              what=name, file_name="save")


def _dir_payload_parts(index: C.ContainerIndex, raw: bytes) -> tuple[bytes, bytes, tuple[C.DirectoryEntry, ...], bytes]:
    """Split the directory payload into (prefix, entries_blob_region, entries, tail)."""
    tb = raw[index.trailer_offset:]
    payload = C.decompress_frame(tb[C.TRAILER_HEADER_SIZE:], expected_size=None,
                                 cap=C.MAX_TRAILER_DECOMPRESSED_BYTES, what="directory", file_name="save")
    _name, cur = read_length_prefixed_string(payload, 0, C.MAX_SAVE_NAME_BYTES)
    prefix_end = cur + 4
    o = prefix_end
    parsed: list[C.DirectoryEntry] = []
    for e in index.entries:
        nl = read_u32(payload, o)
        nm = payload[o + 4:o + 4 + nl].decode("ascii")
        o += 4 + nl
        el = read_u32(payload, o)
        ex = payload[o + 4:o + 4 + el].decode("ascii")
        o += 4 + el
        rel, csize, dsize, t1, t2 = struct.unpack_from("<5Q", payload, o)
        o += 40
        parsed.append(C.DirectoryEntry(name=nm, extension=ex, frame_offset=C.FRAME_BASE + rel,
                                       compressed_size=csize, decompressed_size=dsize, trailing_values=(t1, t2)))
    tail = payload[o:]
    return payload[:prefix_end], payload[prefix_end:o], tuple(parsed), tail


def _serialize_entries(entries) -> bytes:
    buf = bytearray()
    for e in entries:
        nb = e.name.encode("ascii")
        eb = e.extension.encode("ascii")
        buf += struct.pack("<I", len(nb)) + nb
        buf += struct.pack("<I", len(eb)) + eb
        buf += struct.pack("<5Q", e.frame_offset - C.FRAME_BASE, e.compressed_size,
                           e.decompressed_size, e.trailing_values[0], e.trailing_values[1])
    return bytes(buf)


# --------------------------------------------------------------------------- copy & verify
def _stable_copy(source: Path, dest: Path, attempts: int = 4) -> None:
    last = None
    for _ in range(attempts):
        try:
            st1 = source.stat()
            shutil.copyfile(source, dest)
            st2 = source.stat()
            if (st1.st_size == st2.st_size and st1.st_mtime_ns == st2.st_mtime_ns
                    and dest.stat().st_size == st1.st_size):
                return
            last = "存档在复制期间发生变化"
        except Exception as e:  # pragma: no cover
            last = str(e)
        time.sleep(0.6)
    raise RuntimeError(f"无法稳定读取存档（游戏可能正在保存）: {last}")


def default_dest_path(source_path: str | Path, when: str | None = None) -> Path:
    src = Path(source_path)
    stamp = when or time.strftime("%Y%m%d-%H%M%S")
    base = src.stem
    dest = src.with_name(f"{base} (训练调整 {stamp}).fm")
    k = 1
    while dest.exists():
        dest = src.with_name(f"{base} (训练调整 {stamp}-{k}).fm")
        k += 1
    return dest


def patch_save_copy(source_path: str | Path, dest_path: str | Path, changes: dict[int, dict],
                    progress=None, level: int = 3) -> dict:
    """Write a patched new save file at `dest_path`; never touches `source_path`.

    changes: { uid: {"intensity": "half"|"normal"|"double"|"automatic"|None,
                     "weaker_foot": bool|None} }
    """
    t0 = time.time()

    def prog(stage: str, pct: int = 0):
        if progress:
            try:
                progress(stage, pct)
            except Exception:
                pass

    source = Path(source_path)
    dest = Path(dest_path)
    if not source.exists():
        raise FileNotFoundError(f"存档不存在：{source}")
    if dest.resolve() == source.resolve():
        raise ValueError("目标文件不能覆盖原存档")
    dest.parent.mkdir(parents=True, exist_ok=True)

    tmp_copy = DATA_DIR / "tmp" / f"patch_{os.getpid()}_{uuid.uuid4().hex[:8]}.fm"
    tmp_out = dest.with_suffix(dest.suffix + ".part")
    try:
        prog("复制存档", 5)
        _stable_copy(source, tmp_copy)
        raw = bytearray(tmp_copy.read_bytes())

        prog("读取存档目录", 12)
        index = C.read_index(str(tmp_copy))
        gd_entry = index.sections.get("game_db")
        if gd_entry is None:
            raise RuntimeError("存档中未找到 game_db 章节")
        try:
            prefix, _old_blob, entries, tail = _dir_payload_parts(index, raw)
            entries = tuple(entries)
        except Exception:
            entries = index.entries
            prefix = tail = b""
        if not prefix:
            raise RuntimeError("无法解析存档目录")

        prog("定位球员训练数据", 20)
        blocks = locate_training_blocks(tmp_copy)
        gd = bytearray(C.read_section(index, GAME_DB))

        prog("写入调整", 30)
        applied, skipped, missing = [], [], []
        for uid_s, ch in changes.items():
            uid = int(uid_s)
            blk = blocks.get(uid)
            if not blk:
                missing.append(uid)
                continue
            int_key = ch.get("intensity")
            wf = ch.get("weaker_foot")
            before_int = gd[blk["intensity"]]
            before_flags = gd[blk["flags"]]
            after_int, after_flags = before_int, before_flags
            if int_key is not None:
                if int_key not in INTENSITY_BYTES:
                    raise ValueError(f"无效的训练强度：{int_key}")
                after_int = INTENSITY_BYTES[int_key]
            if wf is not None:
                after_flags = (before_flags | WEAKER_FOOT_BIT) if wf else (before_flags & ~WEAKER_FOOT_BIT)
            if after_int == before_int and after_flags == before_flags:
                skipped.append({"uid": uid, "reason": "已是目标设置"})
                continue
            gd[blk["intensity"]] = after_int
            gd[blk["flags"]] = after_flags
            applied.append({
                "uid": uid,
                "intensity_before": INTENSITY_KEYS.get(before_int, before_int),
                "intensity_after": INTENSITY_KEYS.get(after_int, after_int),
                "weaker_foot_before": bool(before_flags & WEAKER_FOOT_BIT),
                "weaker_foot_after": bool(after_flags & WEAKER_FOOT_BIT),
            })
        if not applied:
            raise RuntimeError("没有需要写入的改动（目标设置与存档现状一致）")

        prog("重建存档", 45)
        gd_bytes = bytes(gd)
        new_frame = _zstd_compress(gd_bytes, level=level)
        # sanity: our compressed frame must decompress back to the exact bytes
        if _decompress(new_frame, len(gd_bytes), "game_db") != gd_bytes:
            raise RuntimeError("压缩校验失败")
        old_frame = raw[gd_entry.frame_offset:gd_entry.frame_end]
        delta = len(new_frame) - len(old_frame)

        entries_sorted = sorted(entries, key=lambda e: e.frame_offset)
        parts: list[bytes] = []
        cursor = C.HEADER_SIZE
        shift = 0
        new_entries = []
        seen_gd = False
        for e in entries_sorted:
            parts.append(bytes(raw[cursor:e.frame_offset]))
            cursor = e.frame_offset
            frame = bytes(raw[e.frame_offset:e.frame_end])
            if e.name == GAME_DB and e.extension == ".dat" and not seen_gd:
                frame = new_frame
                seen_gd = True
                new_e = replace(e, frame_offset=e.frame_offset + shift, compressed_size=len(frame),
                                decompressed_size=len(gd_bytes))
                shift += delta
            else:
                new_e = replace(e, frame_offset=e.frame_offset + shift, compressed_size=len(frame))
            parts.append(frame)
            cursor = e.frame_end
            new_entries.append(new_e)
        if not seen_gd:
            raise RuntimeError("目录中缺少 game_db 条目")
        parts.append(bytes(raw[cursor:index.trailer_offset]))

        new_trailer_offset = index.trailer_offset + delta
        old_payload = prefix + _old_blob + tail
        new_payload = prefix + _serialize_entries(new_entries) + tail
        trailer_hdr = bytes(raw[index.trailer_offset:index.trailer_offset + C.TRAILER_HEADER_SIZE])
        assert trailer_hdr[:len(C.FILE_MAGIC)] == C.FILE_MAGIC
        new_trailer = trailer_hdr + _zstd_compress(new_payload, level=3)

        header = bytearray(raw[:C.HEADER_SIZE])
        struct.pack_into("<Q", header, C.TRAILER_POINTER_AT, new_trailer_offset - C.TRAILER_POINTER_AT)
        out = bytes(header) + b"".join(parts) + new_trailer

        prog("写入新存档", 80)
        with open(tmp_out, "wb") as fo:
            fo.write(out)
            fo.flush()
            os.fsync(fo.fileno())
        os.replace(tmp_out, dest)

        prog("校验新存档", 90)
        v = verify_patched(dest, changes, expect_players=len(blocks) > 0)
        res = {
            "ok": True, "dest": str(dest), "source": str(source),
            "applied": applied, "skipped": skipped, "missing_uids": missing,
            "old_size": len(raw), "new_size": len(out), "delta_bytes": delta,
            "seconds": round(time.time() - t0, 1), "verify": v,
        }
        prog("完成", 100)
        return res
    finally:
        for p in (tmp_copy, tmp_out):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass


def verify_patched(path: str | Path, changes: dict[int, dict] | None = None, expect_players: bool = True) -> dict:
    """Re-open the patched save and check container, player pass and the patched bytes."""
    import fmsave

    path = str(path)
    out = {"container_ok": False, "players_ok": False, "n_players": None, "bytes_ok": False, "mismatch": []}
    try:
        idx = C.read_index(path)
        out["container_ok"] = idx.sections.get("game_db") is not None
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
        return out
    blocks = locate_training_blocks(path)
    if changes:
        bad = []
        gd = C.read_section(idx, GAME_DB)
        for uid_s, ch in changes.items():
            uid = int(uid_s)
            blk = blocks.get(uid)
            if not blk:
                bad.append({"uid": uid, "why": "no_block"})
                continue
            if ch.get("intensity") is not None and gd[blk["intensity"]] != INTENSITY_BYTES[ch["intensity"]]:
                bad.append({"uid": uid, "why": "intensity"})
            if ch.get("weaker_foot") is not None and bool(gd[blk["flags"]] & WEAKER_FOOT_BIT) != bool(ch["weaker_foot"]):
                bad.append({"uid": uid, "why": "weaker_foot"})
        out["mismatch"] = bad
        out["bytes_ok"] = not bad
    else:
        out["bytes_ok"] = True
    if expect_players:
        try:
            s = fmsave.open(path)
            try:
                ps = list(s.players())
                out["n_players"] = len(ps)
                out["players_ok"] = len(ps) > 1000
            finally:
                try:
                    s.close()
                except Exception:
                    pass
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"
    return out
