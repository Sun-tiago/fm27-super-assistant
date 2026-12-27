"""Build data/names.sqlite from the localized FM27 lang_db.dat.

Usage:
  python tools/build_names.py [path/to/lang_db.dat]
  (or set the environment variable FM27_LANG_DB to the lang_db.dat path)

Sources (all in the game's lang_db.dat, simplified-Chinese block 1000002):
  * 1000002_3            clubs   (id -> full name, short name)
  * 1000002person_names  person names (598k rows, English -> Chinese)
  * 1000002_25           competitions (id -> name, short, code)

The game must be closed when running this (reads ~96 MB, takes ~15 s).
The generated database is self-contained: the scout tool never reads the game
directory again, so Steam file verification cannot break the Chinese names.
"""

from __future__ import annotations

import os
import sqlite3
import struct
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import fmlib  # noqa: E402

DEFAULT_LANG_DB_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Steam\steamapps\common\Football Manager 27\shared\data\database\db\2700\2700_fm\lang_db.dat"),
    Path(r"C:\Program Files\Steam\steamapps\common\Football Manager 27\shared\data\database\db\2700\2700_fm\lang_db.dat"),
]
OUT = ROOT / "data" / "names.sqlite"


def parse_comps(b25: bytes) -> dict[int, tuple[str, str, str]]:
    def rd_str(buf: bytes, off: int) -> tuple[str, int]:
        (n,) = struct.unpack_from("<I", buf, off)
        off += 4
        return buf[off : off + n].decode("utf-8", "replace"), off + n

    (cnt,) = struct.unpack_from("<I", b25, 8)
    o = 12
    out: dict[int, tuple[str, str, str]] = {}
    for _ in range(cnt):
        (dbid,) = struct.unpack_from("<I", b25, o)
        o += 4
        name, o = rd_str(b25, o)
        o += 1
        short, o = rd_str(b25, o)
        o += 1
        code, o = rd_str(b25, o)
        o += 1
        out[dbid] = (name, short or name, code)
    return out


def main() -> None:
    if len(sys.argv) > 1:
        lang_db = Path(sys.argv[1])
    elif os.environ.get("FM27_LANG_DB"):
        lang_db = Path(os.environ["FM27_LANG_DB"])
    else:
        lang_db = next((p for p in DEFAULT_LANG_DB_CANDIDATES if p.is_file()), DEFAULT_LANG_DB_CANDIDATES[0])
    t0 = time.time()
    if not lang_db.exists():
        raise SystemExit(
            f"lang_db.dat not found: {lang_db}\n"
            "Usage: python tools/build_names.py <path-to-lang_db.dat>   (or set FM27_LANG_DB)\n"
            "Example: C:\\Program Files (x86)\\Steam\\steamapps\\common\\Football Manager 27\\"
            "shared\\data\\database\\db\\2700\\2700_fm\\lang_db.dat"
        )
    ar = fmlib.Archive(str(lang_db))

    # --- clubs -------------------------------------------------------------
    cb = ar.member_bytes("1000002_3")
    crecs = fmlib.parse_clubs(cb)
    clubs: dict[int, tuple[str, str]] = {}
    for r in crecs:
        d = fmlib.decode_club(cb, r)
        if d["s1"]:
            clubs[r["id"]] = (d["s1"], d["s2"] or d["s1"])
    print(f"clubs: {len(clubs)} ({time.time() - t0:.1f}s)")

    # --- person names ------------------------------------------------------
    pb = ar.member_bytes("1000002person_names")
    precs, _footer = fmlib.parse_persons(pb)
    variants: dict[str, Counter] = defaultdict(Counter)
    for r in precs:
        zs, zl = r["zh_span"]
        es, el = r["en_span"]
        zh = pb[zs : zs + zl].decode("utf-8", "replace").strip()
        en = pb[es : es + el].decode("utf-8", "replace").strip()
        if not zh or not en:
            continue
        variants[en][zh] += 1

    def choose(c: Counter) -> str:
        # most frequent, then shortest, then lexicographic – deterministic
        return sorted(c.items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))[0][0]

    persons = {en: choose(c) for en, c in variants.items()}
    print(f"persons: {len(persons)} distinct English names from {len(precs)} rows ({time.time() - t0:.1f}s)")

    # --- competitions ------------------------------------------------------
    comps = parse_comps(ar.member_bytes("1000002_25"))
    print(f"competitions: {len(comps)} ({time.time() - t0:.1f}s)")

    # --- write sqlite ------------------------------------------------------
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.executescript(
        """
        CREATE TABLE persons(en TEXT PRIMARY KEY, zh TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE clubs(unique_id INTEGER PRIMARY KEY, full TEXT NOT NULL, short TEXT NOT NULL);
        CREATE TABLE comps(dbid INTEGER PRIMARY KEY, name TEXT NOT NULL, short TEXT NOT NULL, code TEXT);
        """
    )
    con.executemany("INSERT INTO persons(en, zh) VALUES (?, ?)", persons.items())
    con.executemany("INSERT INTO clubs(unique_id, full, short) VALUES (?, ?, ?)",
                    ((k, v[0], v[1]) for k, v in clubs.items()))
    con.executemany("INSERT INTO comps(dbid, name, short, code) VALUES (?, ?, ?, ?)",
                    ((k, v[0], v[1], v[2]) for k, v in comps.items()))
    con.commit()
    con.execute("VACUUM")
    con.close()
    tmp.replace(OUT)
    print(f"wrote {OUT} ({OUT.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
