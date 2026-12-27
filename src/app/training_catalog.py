"""FM27 training session catalog (from game data, bundled as config/training_catalog.json)."""
from __future__ import annotations

import json
from functools import lru_cache

from .paths import CONFIG_DIR

CATALOG_FILE = CONFIG_DIR / "training_catalog.json"


@lru_cache(maxsize=1)
def load() -> dict:
    try:
        return json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"sessions": [], "by_code": {}, "categories": {}}


def session(code: int | None) -> dict | None:
    if code is None:
        return None
    return load().get("by_code", {}).get(str(int(code)))


def session_zh(code: int | None, fallback: str = "—") -> str:
    s = session(code)
    return (s or {}).get("zh") or fallback


def session_info(code: int) -> dict:
    s = session(code)
    if not s:
        return {"code": int(code), "zh": f"课程 {code}", "en": "", "category": "", "category_zh": "",
                "max_per_week": None, "effects": {}}
    return s
