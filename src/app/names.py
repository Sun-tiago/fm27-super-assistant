"""Chinese name dictionary (built from the localized FM27 lang_db.dat).

Self-contained: reads scout/data/names.sqlite only. Never touches the game
directory at runtime. Lookup order for person names:
  1. exact English name match (case-insensitive)
  2. token-by-token translation joined with "·"
  3. fall back to the original English name
"""

from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path

import json
from .paths import NAMES_DB, CONFIG_DIR

_CJK = re.compile(r"[\u4e00-\u9fff]")

_lock = threading.Lock()
_loaded = False
_persons: dict[str, str] = {}
_persons_lower: dict[str, str] = {}
_clubs: dict[int, tuple[str, str]] = {}
_comps: dict[int, tuple[str, str, str]] = {}
_tok_over: dict[str, str] = {}
_full_over: dict[str, str] = {}


def _ensure() -> None:
    global _loaded
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        if not NAMES_DB.exists():
            raise FileNotFoundError(
                f"names.sqlite missing: {NAMES_DB}\n"
                "请先用本机 FM27 的 lang_db.dat 生成中文名库：python tools/build_names.py <lang_db.dat 路径>"
                "（详见 README「首次使用前准备」）"
            )
        ov_path = CONFIG_DIR / "name_overrides.json"
        if ov_path.exists():
            ov = json.loads(ov_path.read_text(encoding="utf-8"))
            _tok_over.update(ov.get("tokens") or {})
            _full_over.update(ov.get("full") or {})
        con = sqlite3.connect(NAMES_DB)
        for en, zh in con.execute("SELECT en, zh FROM persons"):
            _persons[en] = zh
        _persons_lower = {k.lower(): v for k, v in _persons.items()}
        for uid, full, short in con.execute("SELECT unique_id, full, short FROM clubs"):
            _clubs[int(uid)] = (full, short)
        for dbid, name, short, code in con.execute("SELECT dbid, name, short, code FROM comps"):
            _comps[int(dbid)] = (name, short, code or "")
        con.close()
        _loaded = True


def has_cjk(s: str | None) -> bool:
    return bool(s) and bool(_CJK.search(s))


def reload() -> None:
    global _loaded
    with _lock:
        _persons.clear()
        _persons_lower.clear()
        _clubs.clear()
        _comps.clear()
        _loaded = False


def _lookup_token(tok: str) -> str | None:
    if not tok:
        return None
    if tok in _tok_over:
        return _tok_over[tok]
    if tok.lower() in _tok_over:
        return _tok_over[tok.lower()]
    v = _persons.get(tok) or _persons_lower.get(tok.lower())
    if v and has_cjk(v):
        return v
    # hyphenated / apostrophe names: try parts
    if "-" in tok or "'" in tok or "\u2019" in tok:
        parts = re.split(r"[-'\u2019]", tok)
        out = []
        for p in parts:
            if not p:
                continue
            pv = _persons.get(p) or _persons_lower.get(p.lower())
            out.append(pv if pv and has_cjk(pv) else p)
        if any(has_cjk(x) for x in out):
            joiner = "-" if "-" in tok else "\u2019"
            return joiner.join(out)
    return None


def person_zh(name_en: str | None) -> str:
    """Translate an English person name to Chinese (fallback: original)."""
    _ensure()
    if not name_en:
        return ""
    name = name_en.strip()
    if not name:
        return ""
    if has_cjk(name):
        return name
    if name in _full_over:
        return _full_over[name]
    v = _persons.get(name) or _persons_lower.get(name.lower())
    if v and has_cjk(v):
        return v
    tokens = name.split()
    if not tokens:
        return name
    out: list[str] = []
    hits = 0
    for t in tokens:
        tv = _lookup_token(t)
        if tv and has_cjk(tv):
            hits += 1
            out.append(tv)
        else:
            out.append(t)
    if hits == 0:
        return name
    if len(tokens) == 1:
        return out[0]
    # merge duplicated/overlapping compound surnames (e.g. 圣克鲁斯 + 克鲁斯 -> 圣克鲁斯)
    merged: list[str] = []
    for x in out:
        if merged:
            prev = merged[-1]
            if x == prev:
                continue
            if len(x) >= 2 and len(prev) >= 2 and (prev.endswith(x) or x.endswith(prev)):
                merged[-1] = prev if len(prev) >= len(x) else x
                continue
        merged.append(x)
    return "·".join(merged)


def club_zh(unique_id: int | None, fallback_full: str = "", fallback_short: str = "") -> tuple[str, str]:
    _ensure()
    if unique_id is not None and int(unique_id) in _clubs:
        full, short = _clubs[int(unique_id)]
        return full, short
    full = fallback_full or fallback_short or ""
    short = fallback_short or full
    return full, short


def comp_zh(dbid: int | None, fallback: str = "") -> tuple[str, str]:
    """Return (full, short) cleaned competition names."""
    _ensure()
    if dbid is not None and int(dbid) in _comps:
        full, short, _code = _comps[int(dbid)]
        return _clean_comp(full), _clean_comp(short)
    return fallback, fallback


def _clean_comp(s: str) -> str:
    s = s.strip()
    # strip leading sponsored quotes like “Jupiler”比甲联赛 (keep apostrophes inside)
    s = re.sub(r"^[\u201c\"][^\u201d\"]*[\u201d\"]\s*", "", s)
    return s.strip()


def stats() -> dict[str, int]:
    _ensure()
    return {"persons": len(_persons), "clubs": len(_clubs), "comps": len(_comps)}
