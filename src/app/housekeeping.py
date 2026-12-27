"""Runtime housekeeping: keep the disk footprint small by clearing caches / temp files.

Called at startup (before loading data / opening Edge) and at shutdown.  All operations are
best-effort: any missing path or locked file is silently skipped so a cleanup problem can
never break the app.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path

from .paths import DATA_DIR, LOGS_DIR

TMP_DIR = DATA_DIR / "tmp"
EDGE_PROFILE = DATA_DIR / "edge-profile"
LEGACY_EDGE_PROFILE = DATA_DIR / "edge-profile-assistant"
MAX_LOG_BYTES = 256 * 1024

# Edge/Chromium cache folders inside the dedicated app profile (safe to delete: they are
# rebuilt on demand and contain no user prefs; Local Storage / Session Storage are kept).
_EDGE_CACHE_RELS = (
    # renderer / network caches
    "Default/Cache",
    "Default/Code Cache",
    "Default/GPUCache",
    "Default/DawnGraphiteCache",
    "Default/DawnWebGPUCache",
    "Default/Service Worker/CacheStorage",
    "Default/Service Worker/ScriptCache",
    "Default/Shared Dictionary",
    "ShaderCache",
    "GrShaderCache",
    "GraphiteDawnCache",
    # Edge bloat downloaded for the dedicated profile (AI models, wallet, shopping, etc.)
    "component_crx_cache",
    "ProvenanceData",
    "ProvenanceDataTensors",
    "Subresource Filter",
    "Edge Wallet",
    "Edge Entity Extraction",
    "Edge Shopping",
    "EdgeLanguageDetectionModel",
    "Speech Recognition",
    "Safe Browsing",
    "hyphen-data",
    "Typosquatting",
    "ZxcvbnData",
    "GPUPersistentCache",
    "BrowserMetrics",
    "Edge Sidebar",
    "Edge Signal Triggers",
    "Crashpad",
)


def _rm_tree(p: Path) -> bool:
    """Delete a directory tree (or file), returning True when something was removed."""
    try:
        if not p.exists():
            return False
        shutil.rmtree(p, ignore_errors=True)
        return not p.exists()
    except Exception:
        return False


def _rm_file(p: Path, min_age: float = 0.0) -> int:
    """Delete a single file if older than `min_age` seconds; return bytes freed."""
    try:
        st = p.stat()
        if min_age > 0 and (time.time() - st.st_mtime) < min_age:
            return 0
        size = st.st_size
        p.unlink()
        return size
    except Exception:
        return 0


def cleanup_tmp(max_age: float = 120.0) -> dict:
    """Remove stale save copies left in DATA_DIR/tmp (each is ~100 MB).

    `max_age` protects the file currently being written by a running refresh.
    """
    removed, freed = 0, 0
    try:
        if TMP_DIR.exists():
            for p in TMP_DIR.iterdir():
                if p.is_file():
                    n = _rm_file(p, min_age=max_age)
                    if n:
                        removed += 1
                        freed += n
                elif p.is_dir():
                    if max_age <= 0 or (time.time() - p.stat().st_mtime) > max_age:
                        if _rm_tree(p):
                            removed += 1
    except Exception:
        pass
    return {"files": removed, "bytes": freed}


def cleanup_edge_caches() -> dict:
    """Delete legacy assistant profile + browser cache folders of the app's Edge profile."""
    removed, freed = 0, 0
    try:
        if LEGACY_EDGE_PROFILE.exists():
            def _size(t: Path) -> int:
                total = 0
                for root, _dirs, files in os.walk(t):
                    for f in files:
                        try:
                            total += os.path.getsize(os.path.join(root, f))
                        except OSError:
                            pass
                return total

            before = _size(LEGACY_EDGE_PROFILE)
            if _rm_tree(LEGACY_EDGE_PROFILE):
                removed += 1
                freed += before
        for rel in _EDGE_CACHE_RELS:
            d = EDGE_PROFILE / rel
            if d.exists():
                try:
                    before = sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(d) for f in fs) if d.is_dir() else d.stat().st_size
                except Exception:
                    before = 0
                if _rm_tree(d):
                    removed += 1
                    freed += before
        # Chromium crash/update leftovers inside the profile root
        for pat in ("Crashpad/metrics", "ShaderCache", "BrowserMetrics", "Default/Edge Translation Cache"):
            d = EDGE_PROFILE / pat
            if d.exists() and _rm_tree(d):
                removed += 1
    except Exception:
        pass
    return {"dirs": removed, "bytes": freed}


def cleanup_python_temp(max_age_hours: float = 24.0) -> dict:
    """Delete stale PyInstaller `_MEI*` folders created by an earlier crash of this app."""
    removed, freed = 0, 0
    marker_rel = ("static", "super_assistant.js")
    try:
        base = Path(tempfile.gettempdir())
        cutoff = time.time() - max_age_hours * 3600
        for d in base.glob("_MEI*"):
            try:
                if not d.is_dir() or d.stat().st_mtime > cutoff:
                    continue
                # only touch bundles that clearly belong to this app
                if not (d / marker_rel[0] / marker_rel[1]).exists():
                    continue
                size = 0
                for root, _dirs, files in os.walk(d):
                    for f in files:
                        try:
                            size += os.path.getsize(os.path.join(root, f))
                        except OSError:
                            pass
                if _rm_tree(d):
                    removed += 1
                    freed += size
            except Exception:
                continue
    except Exception:
        pass
    return {"dirs": removed, "bytes": freed}


def cleanup_temp_files() -> dict:
    """Remove leftover *.tmp files in DATA_DIR (e.g. runtime.tmp / settings tmp)."""
    removed, freed = 0, 0
    try:
        for p in DATA_DIR.glob("*.tmp"):
            n = _rm_file(p, min_age=30.0)
            if n:
                removed += 1
                freed += n
    except Exception:
        pass
    return {"files": removed, "bytes": freed}


def trim_logs(max_bytes: int = MAX_LOG_BYTES) -> dict:
    """Cap launcher.log / scout.log size (keep the newest tail)."""
    trimmed = 0
    for name in ("launcher.log",):
        p = LOGS_DIR / name
        try:
            if p.exists() and p.stat().st_size > max_bytes:
                data = p.read_bytes()
                tail = data[-(max_bytes // 2):]
                # start at a clean line boundary
                idx = tail.find(b"\n")
                if idx > 0:
                    tail = tail[idx + 1:]
                p.write_bytes(tail)
                trimmed += 1
        except Exception:
            pass
    return {"files": trimmed}


def startup_cleanup() -> dict:
    """Run all cleanup steps at app startup; returns a summary dict for logging."""
    res = {}
    res["tmp"] = cleanup_tmp(max_age=120.0)
    res["edge"] = cleanup_edge_caches()
    res["temp"] = cleanup_temp_files()
    res["pyinstaller"] = cleanup_python_temp(max_age_hours=24.0)
    res["logs"] = trim_logs()
    res["freed_bytes"] = sum(v.get("bytes", 0) for v in res.values() if isinstance(v, dict))
    return res


def shutdown_cleanup() -> dict:
    """Aggressive cleanup on clean exit: remove every save copy in tmp and browser caches."""
    res = {}
    res["tmp"] = cleanup_tmp(max_age=0.0)
    res["edge"] = cleanup_edge_caches()
    res["temp"] = cleanup_temp_files()
    res["freed_bytes"] = sum(v.get("bytes", 0) for v in res.values() if isinstance(v, dict))
    return res
