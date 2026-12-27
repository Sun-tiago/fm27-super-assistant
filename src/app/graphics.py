"""Resolve club crests, player/staff portraits from the user's FM graphics packs.

Packs installed under:
  Documents/Sports Interactive/Football Manager 27/graphics/logos/*/Clubs/Normal/612_club.png
  Documents/Sports Interactive/Football Manager 27/graphics/players/*/28122643.png
  Documents/Sports Interactive/Football Manager 27/graphics/faces/*/28122643.png

Files are streamed read-only on demand; nothing is copied into the app data dir.
When a pack is missing or an id has no image, the API returns 404 and the UI
falls back to its letter/initial tile.
"""
from __future__ import annotations

import mimetypes
import os
import threading
from pathlib import Path

_DEFAULT_ROOT = Path.home() / "Documents" / "Sports Interactive" / "Football Manager 27" / "graphics"

_lock = threading.Lock()
_ready = False
_logo_dirs: list[Path] = []
_face_dirs: list[Path] = []
_cache: dict[tuple[str, int], Path | None] = {}

_LOGO_SUFFIXES = ("_club.png", "_club.webp", "_club.jpg", "_club.jpeg", ".png", ".webp", ".jpg", ".jpeg")
_FACE_SUFFIXES = (".png", ".webp", ".jpg", ".jpeg")


def graphics_root() -> Path:
    env = os.environ.get("SCOUT_GRAPHICS_DIR")
    if env:
        return Path(env)
    home = Path.home()
    candidates = [
        _DEFAULT_ROOT,
        home / "OneDrive" / "Documents" / "Sports Interactive" / "Football Manager 27" / "graphics",
    ]
    for c in candidates:
        if c.is_dir():
            return c
    return _DEFAULT_ROOT


def _init_dirs() -> None:
    global _ready, _logo_dirs, _face_dirs
    if _ready:
        return
    with _lock:
        if _ready:
            return
        root = graphics_root()
        logos: list[Path] = []
        base = root / "logos"
        if base.is_dir():
            try:
                for pack in sorted(base.iterdir()):
                    if not pack.is_dir():
                        continue
                    for sub in ("Clubs/Normal", "Clubs/Alternatives", "Clubs/Retro", "Clubs/Fantasy"):
                        d = pack / sub
                        if d.is_dir():
                            logos.append(d)
            except Exception:
                pass
        faces: list[Path] = []
        # newer update packs first, then the large megapack
        for sub in ("faces", "players"):
            b = root / sub
            if b.is_dir():
                try:
                    for pack in sorted(b.iterdir()):
                        if pack.is_dir():
                            faces.append(pack)
                except Exception:
                    pass
        _logo_dirs = logos
        _face_dirs = faces
        _ready = True


def resolve(kind: str, uid: int) -> Path | None:
    """kind: 'club' (crest) or 'face' (player / staff portrait)."""
    try:
        uid = int(uid)
    except Exception:
        return None
    key = (kind, uid)
    with _lock:
        if key in _cache:
            return _cache[key]
    _init_dirs()
    found: Path | None = None
    if kind == "club":
        for d in _logo_dirs:
            for suf in _LOGO_SUFFIXES:
                p = d / f"{uid}{suf}"
                try:
                    if p.is_file():
                        found = p
                        break
                except OSError:
                    pass
            if found:
                break
    elif kind == "face":
        for d in _face_dirs:
            for suf in _FACE_SUFFIXES:
                p = d / f"{uid}{suf}"
                try:
                    if p.is_file():
                        found = p
                        break
                except OSError:
                    pass
            if found:
                break
    with _lock:
        if len(_cache) > 60000:
            _cache.clear()
        _cache[key] = found
    return found


def serve_path(kind: str, uid: int) -> tuple[Path | None, str | None]:
    p = resolve(kind, uid)
    if not p:
        return None, None
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return p, ctype


def info() -> dict:
    _init_dirs()
    root = graphics_root()
    return {
        "root": str(root),
        "exists": root.is_dir(),
        "logo_dirs": len(_logo_dirs),
        "face_dirs": len(_face_dirs),
    }
