"""FM27 lang_db.dat archive reader / rebuilder (read-only source, write patched copy)."""
from __future__ import annotations
import struct, pathlib
import zstandard as zstd

MAGIC = bytes.fromhex("28b52ffd")


def extract_frames(raw: bytes) -> list[tuple[int, int, bytes]]:
    """Return [(offset, clen, decompressed)] for each zstd frame in raw (sequential)."""
    out = []
    pos = 0
    while pos < len(raw):
        nxt = raw.find(MAGIC, pos)
        if nxt < 0:
            break
        d = zstd.ZstdDecompressor().decompressobj()
        dec = d.decompress(raw[nxt:])
        consumed = len(raw) - nxt - len(d.unused_data)
        if not d.eof:
            raise ValueError(f"bad zstd frame at {nxt}")
        out.append((nxt, consumed, dec))
        pos = nxt + consumed
    return out


def parse_toc(toc: bytes):
    o = 0
    n = struct.unpack_from("<I", toc, o)[0]; o += 4
    title = toc[o:o + n]; o += n
    cnt = struct.unpack_from("<I", toc, o)[0]; o += 4
    entries = []
    for _ in range(cnt):
        l = struct.unpack_from("<I", toc, o)[0]; o += 4
        name = toc[o:o + l].decode(); o += l
        l2 = struct.unpack_from("<I", toc, o)[0]; o += 4
        ext = toc[o:o + l2].decode(); o += l2
        off, clen, ulen = struct.unpack_from("<QQQ", toc, o); o += 24
        tail = toc[o:o + 16]; o += 16
        entries.append({"name": name, "ext": ext, "off": off, "clen": clen, "ulen": ulen, "tail": tail})
    trailer = toc[o:]
    return title, entries, trailer


def serialize_toc(title: bytes, entries: list[dict], trailer: bytes) -> bytes:
    out = bytearray()
    out += struct.pack("<I", len(title)) + title + struct.pack("<I", len(entries))
    for e in entries:
        nb = e["name"].encode(); eb = e["ext"].encode()
        out += struct.pack("<I", len(nb)) + nb + struct.pack("<I", len(eb)) + eb
        out += struct.pack("<QQQ", e["off"], e["clen"], e["ulen"]) + e["tail"]
    out += trailer
    return bytes(out)


class Archive:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.raw = self.path.read_bytes()
        self.base = self.raw.find(MAGIC)
        # locate TOC frame: last zstd frame
        last = self.raw.rfind(MAGIC)
        self.toc_off = last
        # the TOC frame is preceded by 9-byte descriptor '02 01 fmf. 08 00 00'
        assert self.raw[last - 9:last] == b"\x02\x01fmf.\x08\x00\x00", self.raw[last - 9:last].hex()
        self.toc_desc_off = last - 9
        d = zstd.ZstdDecompressor().decompressobj()
        toc_raw = d.decompress(self.raw[last:])
        consumed = len(self.raw) - last - len(d.unused_data)
        assert last + consumed == len(self.raw)
        self.title, self.entries, self.trailer = parse_toc(toc_raw)
        self.toc_raw = toc_raw

    def member_bytes(self, name: str) -> bytes:
        e = next(x for x in self.entries if x["name"] == name)
        start = self.base + e["off"]
        chunk = self.raw[start:start + e["clen"]]
        d = zstd.ZstdDecompressor().decompressobj()
        dec = d.decompress(chunk)
        assert len(dec) == e["ulen"], (len(dec), e["ulen"])
        return dec

    @staticmethod
    def compress(data: bytes, level: int = 19) -> bytes:
        # original frames are single zstd frames with content size; level 19 close to original ratio
        c = zstd.ZstdCompressor(level=level, write_content_size=True, write_checksum=False, write_dict_id=False)
        return c.compress(data)

    def rebuild(self, replacements: dict[str, bytes], out_path, level: int = 19) -> dict:
        """Write a new archive with member payloads replaced. Returns stats."""
        prefix = bytearray(self.raw[:self.base])
        new_frames = []
        off = 0
        new_entries = []
        changed = []
        for e in self.entries:
            payload = replacements.get(e["name"])
            if payload is None:
                chunk = self.raw[self.base + e["off"]: self.base + e["off"] + e["clen"]]
                ulen = e["ulen"]
            else:
                chunk = self.compress(payload, level)
                ulen = len(payload)
                changed.append((e["name"], e["ulen"], ulen, e["clen"], len(chunk)))
            ne = dict(e)
            ne["off"] = off; ne["clen"] = len(chunk); ne["ulen"] = ulen
            new_entries.append(ne)
            new_frames.append(chunk)
            off += len(chunk)
        toc_bytes = serialize_toc(self.title, new_entries, self.trailer)
        toc_frame = self.compress(toc_bytes, level)
        out = bytearray(prefix)
        for chunk in new_frames:
            out += chunk
        out += b"\x02\x01fmf.\x08\x00\x00"
        toc_frame_off = len(out)
        out += toc_frame
        # header field at offset 21 = toc frame offset - 30
        struct.pack_into("<I", out, 21, toc_frame_off - 30)
        pathlib.Path(out_path).write_bytes(bytes(out))
        return {"members": len(new_entries), "changed": changed, "toc_frame_off": toc_frame_off,
                "toc_ulen": len(toc_bytes), "toc_clen": len(toc_frame), "size": len(out)}


# ---------- club table (1000002_3) ----------
def parse_clubs(b: bytes):
    """Yield records with byte spans. Format verified against all 100433 records."""
    u32 = lambda p: struct.unpack_from("<I", b, p)[0]
    pos = 12
    recs = []
    total = u32(8)
    while pos < len(b):
        start = pos
        rid = u32(pos); pos += 4
        f = {}
        for key in ("s1", "s2"):
            l = u32(pos); f[key + "_lp"] = pos; f[key] = (pos + 4, l); pos += 4 + l + 1
        for key in ("s3", "s4"):
            l = u32(pos); f[key + "_lp"] = pos; f[key] = (pos + 4, l); pos += 4 + l
        for key in ("s5", "s6"):
            l = u32(pos); f[key + "_lp"] = pos; f[key] = (pos + 4, l); pos += 4 + l + 1
        pos += 3
        l = u32(pos); f["s7_lp"] = pos; f["s7"] = (pos + 4, l); pos += 4 + l
        recs.append({"id": rid, "start": start, "end": pos, "f": f})
    assert len(recs) == total, (len(recs), total)
    return recs


def decode_club(b, r):
    f = r["f"]
    get = lambda k: b[f[k][0]: f[k][0] + f[k][1]].decode("utf-8", "replace")
    return {k: get(k) for k in ("s1", "s2", "s3", "s4", "s5", "s6", "s7")}


def rebuild_clubs(b: bytes, recs, new_names: dict[int, dict[str, str]], reorder_ok=True) -> bytes:
    """new_names: rec index -> {'s1': ..., 's2': ...}; rebuilds s1/s2 length prefixes in place."""
    out = bytearray()
    out += b[:12]
    for i, r in enumerate(recs):
        # slice original record bytes
        rb = bytearray(b[r["start"]:r["end"]])
        # local coordinates
        base = r["start"]
        repl = new_names.get(r["id"])
        if repl:
            # s2 first (later offsets) then s1; easiest rebuild from parts
            f = r["f"]
            parts = []
            cur = r["start"]
            for key in ("s1", "s2"):
                lp = f[key + "_lp"]
                parts.append(b[cur:lp])  # includes previous fields + this len
                data = repl.get(key, b[f[key][0]:f[key][0] + f[key][1]].decode("utf-8")).encode("utf-8")
                parts.append(struct.pack("<I", len(data)) + data + b[f[key][0] + f[key][1]: f[key][0] + f[key][1] + 1])
                cur = f[key][0] + f[key][1] + 1
            parts.append(b[cur:r["end"]])
            rb = b"".join(parts)
        out += rb
    return bytes(out)


# ---------- person names table (1000002person_names) ----------
def parse_persons(b: bytes):
    """Parse all 598492 name records; returns header, list of dict, footer."""
    u32 = lambda p: struct.unpack_from("<I", b, p)[0]
    recs = []
    pos = 8
    footer_start = len(b)
    while pos < len(b):
        start = pos
        if start == 8:
            rid = None
            lp = pos
            l = u32(pos); pos += 4
            if not (1 <= l <= 500) or pos + l + 4 > len(b):
                footer_start = start; break
        else:
            rid = int.from_bytes(b[pos:pos + 3], "little"); pos += 3
            lp = pos
            l = u32(pos); pos += 4
            if not (1 <= l <= 500) or pos + l + 4 > len(b):
                footer_start = start; break
        zh_start = pos
        zh_bytes = b[pos:pos + l]; pos += l
        U = u32(pos); pos += 4
        if U == 0:
            l2 = u32(pos); l2lp = pos; pos += 4
            if l2 > 500 or pos + l2 + 4 > len(b):
                footer_start = start; break
            en_start = pos
            pos += l2
        else:
            if U > 500 or pos + U + 4 > len(b):
                footer_start = start; break
            en_start = pos
            pos += U
            Z = u32(pos); pos += 4
            if Z != 0:
                pos -= 4  # Z was actually the first tail token
        # skip tail tokens
        ok = True
        while True:
            if pos + 4 > len(b):
                ok = False; break
            v = u32(pos); pos += 4
            if v == 0xFFFFFFFF:
                break
            if v == 0:
                h = u32(pos); pos += 4
                if h == 0xFFFFFFFF:
                    break
                if h == 0:
                    pos += 4; break
                break
            if v < 400 and pos + v <= len(b):
                pos += v
                continue
            break
        if not ok:
            footer_start = start; break
        recs.append({"rid": rid, "start": start, "lp": lp, "zh_span": (zh_start, l),
                     "en_span": (en_start, len(en_start) if False else (U if U else l2)),
                     "end": pos})
    return recs, footer_start


def rebuild_persons(b: bytes, recs, footer_start: int, new_zh: dict[int, str]) -> bytes:
    out = bytearray(b[:8])
    for i, r in enumerate(recs):
        start = r["start"]
        lp = r["lp"]
        zh_start, zh_len = r["zh_span"]
        if i in new_zh:
            data = new_zh[i].encode("utf-8")
            out += b[start:lp] + struct.pack("<I", len(data)) + data
            out += b[zh_start + zh_len: r["end"]]
        else:
            out += b[start:r["end"]]
    out += b[footer_start:]
    return bytes(out)
