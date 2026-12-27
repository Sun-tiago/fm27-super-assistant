"""Windows desktop integration: chromeless Edge app window for the FM超级助手 workbench.

All functions are safe no-ops / graceful fallbacks on non-Windows or when Edge is missing.
No third-party dependencies (ctypes + stdlib only).
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .paths import DATA_DIR

APP_TITLE = "FM超级助手"

_IS_WIN = os.name == "nt" and sys.platform.startswith("win")

if _IS_WIN:
    try:
        import ctypes.wintypes as wt
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        # Explicit prototypes are required on 64-bit Windows (HWND is pointer-sized).
        _user32.IsWindowVisible.argtypes = [wt.HWND]; _user32.IsWindowVisible.restype = wt.BOOL
        _user32.GetWindowTextLengthW.argtypes = [wt.HWND]; _user32.GetWindowTextLengthW.restype = ctypes.c_int
        _user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]; _user32.GetWindowTextW.restype = ctypes.c_int
        _user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
        _user32.SetWindowPos.restype = wt.BOOL
        _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]; _user32.ShowWindow.restype = wt.BOOL
        _user32.SetForegroundWindow.argtypes = [wt.HWND]; _user32.SetForegroundWindow.restype = wt.BOOL
        _user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]; _user32.PostMessageW.restype = wt.BOOL
        _user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]; _user32.SystemParametersInfoW.restype = wt.BOOL
        _user32.GetSystemMetrics.argtypes = [ctypes.c_int]; _user32.GetSystemMetrics.restype = ctypes.c_int
        _user32.IsWindow.argtypes = [wt.HWND]; _user32.IsWindow.restype = wt.BOOL
        _user32.IsIconic.argtypes = [wt.HWND]; _user32.IsIconic.restype = wt.BOOL
        _user32.GetForegroundWindow.argtypes = []; _user32.GetForegroundWindow.restype = wt.HWND
        _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.c_void_p]; _user32.GetWindowThreadProcessId.restype = wt.DWORD
        _user32.BringWindowToTop.argtypes = [wt.HWND]; _user32.BringWindowToTop.restype = wt.BOOL
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _kernel32.GetCurrentThreadId.argtypes = []; _kernel32.GetCurrentThreadId.restype = wt.DWORD
        _user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]; _user32.AttachThreadInput.restype = wt.BOOL
        try:
            _user32.GetDpiForSystem.argtypes = []; _user32.GetDpiForSystem.restype = wt.UINT
        except Exception:
            pass

        # Per-monitor DPI awareness so window rectangles / positions are in physical pixels.
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                _user32.SetProcessDPIAware()
            except Exception:
                pass
    except Exception:  # pragma: no cover
        _IS_WIN = False
        _user32 = None
else:  # pragma: no cover
    _user32 = None

_EnumWindowsProc = None


def available() -> bool:
    return bool(_IS_WIN and _user32 is not None)


def _setup_enum():
    global _EnumWindowsProc
    if _EnumWindowsProc is None:
        from ctypes.wintypes import BOOL, HWND, LPARAM

        _EnumWindowsProc = ctypes.WINFUNCTYPE(BOOL, HWND, LPARAM)
    return _EnumWindowsProc


def _windows(include_hidden: bool = False) -> list[tuple[int, str]]:
    """Return [(hwnd, title)] for top-level windows (visible ones unless include_hidden)."""
    if not available():
        return []
    out: list[tuple[int, str]] = []
    proc = _setup_enum()

    def _cb(hwnd, lparam):
        try:
            if include_hidden or _user32.IsWindowVisible(hwnd):
                n = _user32.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    _user32.GetWindowTextW(hwnd, buf, n + 1)
                    title = buf.value
                    if title:
                        out.append((int(hwnd), title))
        except Exception:
            pass
        return True

    try:
        _user32.EnumWindows(proc(_cb), 0)
    except Exception:
        pass
    return out


def find_windows(substr: str, include_hidden: bool = False) -> list[int]:
    return [h for h, t in _windows(include_hidden=include_hidden) if substr in t]


def is_window(hwnd: int) -> bool:
    if not available() or not hwnd:
        return False
    try:
        return bool(_user32.IsWindow(wt.HWND(hwnd)))
    except Exception:
        return False


def is_minimized(hwnd: int) -> bool:
    if not available() or not hwnd:
        return False
    try:
        return bool(_user32.IsIconic(wt.HWND(hwnd)))
    except Exception:
        return False


def windows_state() -> dict:
    titles = [t for _, t in _windows()]
    return {
        "available": available(),
        "app_open": any(APP_TITLE in t for t in titles),
    }


def wait_window(substr: str, timeout: float = 22.0, poll: float = 0.25) -> int | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        hs = find_windows(substr)
        if hs:
            return hs[0]
        time.sleep(poll)
    return None


def force_foreground(hwnd: int) -> bool:
    """Bring a window to the foreground from a background process (thread-input dance)."""
    if not available() or not hwnd:
        return False
    try:
        u = _user32
        fg = u.GetForegroundWindow()
        cur_tid = _kernel32.GetCurrentThreadId()
        fg_tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = u.GetWindowThreadProcessId(wt.HWND(hwnd), None)
        attached: list[int] = []
        for tid in {int(fg_tid), int(tgt_tid)}:
            if tid and tid != int(cur_tid):
                try:
                    if u.AttachThreadInput(cur_tid, tid, True):
                        attached.append(tid)
                except Exception:
                    pass
        try:
            u.BringWindowToTop(wt.HWND(hwnd))
            u.SetForegroundWindow(wt.HWND(hwnd))
        finally:
            for tid in attached:
                try:
                    u.AttachThreadInput(cur_tid, tid, False)
                except Exception:
                    pass
        return True
    except Exception:
        return False


def raise_window(substr: str) -> bool:
    if not available():
        return False
    handles = find_windows(substr)
    if not handles:
        return False
    h = handles[0]
    try:
        SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW = 0x0002, 0x0001, 0x0040
        _user32.ShowWindow(wt.HWND(h), 9)  # SW_RESTORE
        _user32.SetWindowPos(wt.HWND(h), ctypes.c_void_p(0), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        force_foreground(h)
        return True
    except Exception:
        return False


def close_windows(substr: str, include_hidden: bool = True) -> int:
    if not available():
        return 0
    WM_CLOSE = 0x0010
    n = 0
    for h in find_windows(substr, include_hidden=include_hidden):
        try:
            _user32.PostMessageW(wt.HWND(h), WM_CLOSE, 0, 0)
            n += 1
        except Exception:
            pass
    return n


def hide_app_windows() -> list[int]:
    """Hide visible workbench windows without closing them (fast restore later)."""
    if not available():
        return []
    hidden: list[int] = []
    for h in find_windows(APP_TITLE):
        try:
            _user32.ShowWindow(wt.HWND(h), 0)  # SW_HIDE
            hidden.append(int(h))
        except Exception:
            pass
    return hidden


def show_app_windows(handles: list[int]) -> list[int]:
    """Restore previously hidden workbench windows and bring the last one to the front."""
    if not available():
        return []
    shown: list[int] = []
    for h in handles or []:
        try:
            if not _user32.IsWindow(wt.HWND(h)):
                continue
            if _user32.IsWindowVisible(wt.HWND(h)):
                shown.append(int(h))
                continue
            _user32.ShowWindow(wt.HWND(h), 9 if _user32.IsIconic(wt.HWND(h)) else 5)  # SW_RESTORE / SW_SHOW
            shown.append(int(h))
        except Exception:
            pass
    if shown:
        force_foreground(shown[-1])
    return shown


def close_all_windows() -> int:
    return close_windows(APP_TITLE, include_hidden=True)


# ------------------------------------------------------------------ geometry
def _work_area_dip() -> tuple[int, int, int, int]:
    """Primary monitor work area in device-independent pixels (96 dpi logical)."""
    if not available():
        return (0, 0, 1440, 900)
    try:
        rect = wt.RECT()  # type: ignore[name-defined]
        SPI_GETWORKAREA = 0x0030
        if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            l, t, r, b = rect.left, rect.top, rect.right, rect.bottom
        else:
            l, t, r, b = 0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)
        try:
            dpi = _user32.GetDpiForSystem()
        except Exception:
            dpi = 96
        scale = (dpi or 96) / 96.0
        if scale <= 0:
            scale = 1.0
        return (int(l / scale), int(t / scale), int(r / scale), int(b / scale))
    except Exception:
        return (0, 0, 1440, 900)


# ------------------------------------------------------------------ Edge
def edge_path() -> str | None:
    env = os.environ.get("SCOUT_EDGE_PATH")
    if env and Path(env).is_file():
        return env
    candidates = [
        r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
        r"C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    ]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(str(Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
    try:
        import winreg

        for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"),
                          (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")):
            try:
                with winreg.OpenKey(root, sub) as k:
                    val, _ = winreg.QueryValueEx(k, None)
                    if val and Path(val).is_file():
                        return str(val)
            except Exception:
                continue
    except Exception:
        pass
    for c in candidates:
        if Path(c).is_file():
            return c
    return shutil.which("msedge")


def profile_dir() -> Path:
    d = DATA_DIR / "edge-profile"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


def _launch_edge_app(url: str, width: int, height: int, x: int, y: int) -> bool:
    edge = edge_path()
    if not edge:
        return False
    args = [
        edge,
        f"--app={url}",
        f"--user-data-dir={profile_dir()}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=msEdgeSidebarV2,msEdgeUndoBar,msEdgeWallet,msEdgeShopping,msEdgeCollections,msEdgeWebCapture,msEdgeVerticalTabs,msEdgeWorkspaces,msEdgeCompress",
        "--hide-crash-restore-bubble",
        # light-weight: cap browser disk cache and disable Edge background/component downloads
        "--disk-cache-size=1048576",
        "--media-cache-size=1",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--no-service-autorun",
        "--no-pings",
        "--disable-domain-reliability",
        "--disable-breakpad",
        f"--window-size={int(width)},{int(height)}",
        f"--window-position={int(x)},{int(y)}",
    ]
    try:
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=0x00000008 if _IS_WIN else 0)
        return True
    except Exception:
        return False


def _open_fallback(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:
        pass


# ------------------------------------------------------------------ public launch helpers
def launch_app(port: int, hash_part: str = "", player_uid: int | None = None, staff_uid: int | None = None, wait: bool = False) -> dict:
    """Open the FM超级助手 workbench in a chromeless app window (fallback: default browser)."""
    url = f"http://127.0.0.1:{port}/"
    if player_uid:
        url += f"?open_player={int(player_uid)}#/players"
    elif staff_uid:
        url += f"?open_staff={int(staff_uid)}#/staff"
    elif hash_part:
        url += hash_part
    l, t, r, b = _work_area_dip()
    ww, wh = max(640, r - l), max(480, b - t)
    w = min(1500, ww - 48)
    h = min(960, wh - 48)
    x = l + max(0, (ww - w) // 2)
    y = t + max(0, (wh - h) // 2 - 10)
    if _launch_edge_app(url, w, h, x, y):
        if wait:
            wait_window(APP_TITLE, 22)
        return {"ok": True, "mode": "edge", "url": url, "width": w, "height": h, "x": x, "y": y}
    _open_fallback(url)
    return {"ok": True, "mode": "browser", "url": url}


def launch_app_async(port: int, hash_part: str = "", player_uid: int | None = None, staff_uid: int | None = None) -> None:
    threading.Thread(target=lambda: launch_app(port, hash_part=hash_part, player_uid=player_uid, staff_uid=staff_uid), name="open-app", daemon=True).start()


def desktop_info() -> dict:
    l, t, r, b = _work_area_dip()
    st = windows_state()
    return {
        "available": st["available"],
        "edge": bool(edge_path()),
        "app_open": st["app_open"],
        "profile": str(profile_dir()),
        "work_area": [l, t, r, b],
    }
