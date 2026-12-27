"""Shared paths and constants for the scout tool (python script or frozen exe)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    # PyInstaller onefile: bundled read-only resources live in _MEIPASS,
    # runtime data (SQLite snapshot, settings, logs, Edge profile) lives in LOCALAPPDATA.
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", str(Path(sys.executable).resolve().parent))).resolve()
    APP_DIR = BUNDLE_DIR / "app"
    SCOUT_DIR = BUNDLE_DIR
    # legacy folder name kept so existing snapshots/watchlist/settings carry over after the app rename
    _default_data = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "FM27Scout"
else:
    APP_DIR = Path(__file__).resolve().parent
    SCOUT_DIR = APP_DIR.parent
    BUNDLE_DIR = SCOUT_DIR
    _default_data = SCOUT_DIR / "data"

DATA_DIR = Path(os.environ.get("SCOUT_DATA_DIR") or _default_data)
CONFIG_DIR = BUNDLE_DIR / "config"
ASSETS_DIR = BUNDLE_DIR / "assets"
STATIC_DIR = BUNDLE_DIR / "static"
BALL_ICON_FILE = ASSETS_DIR / "ball_icons.bin"
TOOLS_DIR = BUNDLE_DIR / "tools"
LOGS_DIR = DATA_DIR / "logs"
VENDOR_DIR = BUNDLE_DIR / "vendor"

NAMES_DB = BUNDLE_DIR / "data" / "names.sqlite"
SCOUT_DB = DATA_DIR / "scout.sqlite"
SETTINGS_FILE = DATA_DIR / "settings.json"
OVERLAY_FILE = DATA_DIR / "overlay.json"
WATCHLIST_FILE = DATA_DIR / "watchlist.json"
SNAPSHOT_DIR = DATA_DIR / "snapshots"

DEFAULT_GAMES_DIR = Path(
    os.environ.get("SCOUT_GAMES_DIR")
    or (Path.home() / "Documents" / "Sports Interactive" / "Football Manager 27" / "games")
)

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
APP_VERSION = "1.13.1"
SCHEMA_VERSION = 1

# keep this many snapshots in SQLite for month-to-month history / diffs
KEEP_SNAPSHOTS = 6

# players older than this or without a club are treated as non-active by default
ACTIVE_MAX_AGE = 35

for d in (DATA_DIR, LOGS_DIR, SNAPSHOT_DIR):
    d.mkdir(parents=True, exist_ok=True)
