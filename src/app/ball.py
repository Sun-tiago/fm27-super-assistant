"""Native floating ball window for FM超级助手 (Win32 layered popup, ctypes + stdlib only).

The ball is an always-on-top, per-pixel transparent circular button: it stays out of the
taskbar / Alt-Tab list and never steals keyboard focus from the game.  It supports drag
to move, single click, hover highlight and a right-click menu.  All window operations are
marshalled onto the ball's own message-loop thread; callbacks fire on that thread.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import zlib
from pathlib import Path

from .paths import BALL_ICON_FILE

_IS_WIN = sys.platform.startswith("win")

CANVAS = 88.0  # logical canvas size of every bitmap (ball 64 + shadow / hover margin)

# ---------------------------------------------------------------- Win32 bindings
if _IS_WIN:
    from ctypes import wintypes as wt

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # Per-monitor DPI awareness so window / cursor / work-area coordinates are all
    # physical pixels and the right bitmap DPI step is picked (idempotent if already set).
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE),
            ("hbrBackground", wt.HANDLE), ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wt.LONG), ("y", wt.LONG)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
            ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
            ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
            ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
        ]

    class TRACKMOUSEEVENT(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD), ("hwndTrack", wt.HWND), ("dwHoverTime", wt.DWORD)]

    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wt.ATOM
    _user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    _user32.CreateWindowExW.restype = wt.HWND
    _user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.DestroyWindow.argtypes = [wt.HWND]
    _user32.DestroyWindow.restype = wt.BOOL
    _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wt.BOOL
    _user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    _user32.SetWindowPos.restype = wt.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    _user32.GetCursorPos.restype = wt.BOOL
    _user32.SetCapture.argtypes = [wt.HWND]
    _user32.SetCapture.restype = wt.HWND
    _user32.ReleaseCapture.argtypes = []
    _user32.ReleaseCapture.restype = wt.BOOL
    _user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    _user32.PostMessageW.restype = wt.BOOL
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    _user32.GetMessageW.restype = ctypes.c_int
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    _user32.DispatchMessageW.restype = LRESULT
    _kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wt.HMODULE
    _user32.GetDC.argtypes = [wt.HWND]
    _user32.GetDC.restype = wt.HDC
    _user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
    _user32.SystemParametersInfoW.restype = wt.BOOL
    _user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
                                            wt.HDC, ctypes.POINTER(POINT), wt.DWORD,
                                            ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
    _user32.UpdateLayeredWindow.restype = wt.BOOL
    _user32.SetCursor.argtypes = [wt.HANDLE]
    _user32.SetCursor.restype = wt.HANDLE
    _user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    _user32.LoadCursorW.restype = wt.HANDLE
    _user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
    _user32.TrackMouseEvent.restype = wt.BOOL
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wt.HMENU
    _user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    _user32.AppendMenuW.restype = wt.BOOL
    _user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wt.HWND, ctypes.c_void_p]
    _user32.TrackPopupMenu.restype = wt.BOOL
    _user32.DestroyMenu.argtypes = [wt.HMENU]
    _user32.DestroyMenu.restype = wt.BOOL
    _user32.SetForegroundWindow.argtypes = [wt.HWND]
    _user32.SetForegroundWindow.restype = wt.BOOL
    _user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]

    _gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    _gdi32.CreateCompatibleDC.restype = wt.HDC
    _gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFOHEADER), wt.UINT,
                                        ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
    _gdi32.CreateDIBSection.restype = wt.HBITMAP
    _gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
    _gdi32.SelectObject.restype = wt.HANDLE
    _gdi32.DeleteObject.argtypes = [wt.HANDLE]
    _gdi32.DeleteObject.restype = wt.BOOL
    _gdi32.DeleteDC.argtypes = [wt.HDC]
    _gdi32.DeleteDC.restype = wt.BOOL

    try:
        _user32.GetDpiForSystem.argtypes = []
        _user32.GetDpiForSystem.restype = wt.UINT
    except Exception:
        pass
    try:
        _user32.GetDpiForWindow.argtypes = [wt.HWND]
        _user32.GetDpiForWindow.restype = wt.UINT
    except Exception:
        pass

# messages / flags
WM_DESTROY = 0x0002
WM_NULL = 0x0000
WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_DISPLAYCHANGE = 0x007E
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CAPTURECHANGED = 0x0215
WM_MOUSELEAVE = 0x02A3
WM_APP = 0x8000
WM_BALL = WM_APP + 1

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
MA_NOACTIVATE = 3
ULW_ALPHA = 0x02
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
TME_LEAVE = 0x00000002
IDC_HAND = 32649
IDC_SIZEALL = 32646
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
SPI_GETWORKAREA = 0x0030

CMD_SHOW, CMD_HIDE, CMD_MOVE, CMD_RESET, CMD_DESTROY = 1, 2, 3, 4, 5

_CLASS_NAME = "FMScoutFloatingBall"
_WNDPROC_REF = None
_ACTIVE: "BallWindow | None" = None


def supported() -> bool:
    """True when the native floating ball can be created on this machine."""
    return bool(_IS_WIN and Path(BALL_ICON_FILE).is_file())


if _IS_WIN:
    HWND_TOPMOST = wt.HWND(-1)

    def _wndproc_dispatch(hwnd, msg, wparam, lparam):
        win = _ACTIVE
        if win is not None:
            try:
                handled, result = win._handle(msg, wparam, lparam)
                if handled:
                    return result
            except Exception:
                pass
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    _WNDPROC_REF = WNDPROC(_wndproc_dispatch)
else:  # pragma: no cover
    HWND_TOPMOST = None


# ---------------------------------------------------------------- bitmaps
class BallImages:
    """Premultiplied BGRA bitmaps exported by tools/make_ball.py."""

    def __init__(self, path: Path = BALL_ICON_FILE):
        raw = Path(path).read_bytes()
        if not raw.startswith(b"FMBALL1\x00"):
            raise ValueError("bad ball icon asset")
        (count,) = _unpack("<H", raw, 8)
        off = 10
        self.bitmaps: dict[tuple[int, int], bytes] = {}
        for _ in range(count):
            variant, size, n = _unpack("<BHI", raw, off)
            off += 7
            self.bitmaps[(variant, size)] = zlib.decompress(raw[off:off + n])
            off += n
        self.sizes = sorted({s for _, s in self.bitmaps})

    def pick(self, scale: float) -> int:
        want = CANVAS * max(1.0, scale)
        return min(self.sizes, key=lambda s: abs(s - want))

    def get(self, variant: int, size: int) -> bytes:
        return self.bitmaps[(variant, size)]


def _unpack(fmt: str, buf: bytes, off: int):
    import struct

    return struct.unpack_from(fmt, buf, off)


# ---------------------------------------------------------------- geometry helpers
def _dpi_scale() -> float:
    if not _IS_WIN:
        return 1.0
    try:
        dpi = _user32.GetDpiForSystem()
    except Exception:
        dpi = 96
    return max(1.0, (dpi or 96) / 96.0)


def work_area_phys() -> tuple[int, int, int, int]:
    """Primary monitor work area in physical pixels (process is per-monitor DPI aware)."""
    if not _IS_WIN:
        return (0, 0, 1440, 900)
    try:
        rect = wt.RECT()
        if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        pass
    return (0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1))


def virtual_screen() -> tuple[int, int, int, int]:
    if not _IS_WIN:
        return (0, 0, 1440, 900)
    try:
        vx = _user32.GetSystemMetrics(76)
        vy = _user32.GetSystemMetrics(77)
        vw = _user32.GetSystemMetrics(78)
        vh = _user32.GetSystemMetrics(79)
        if vw > 0 and vh > 0:
            return (vx, vy, vx + vw, vy + vh)
        w, h = _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)
        return (0, 0, w, h)
    except Exception:
        return (0, 0, 1440, 900)


def clamp_pos(x: int, y: int, size: int) -> tuple[int, int]:
    """Keep the whole ball canvas inside the virtual desktop."""
    vx0, vy0, vx1, vy1 = virtual_screen()
    x = max(vx0, min(int(x), max(vx0, vx1 - size)))
    y = max(vy0, min(int(y), max(vy0, vy1 - size)))
    return x, y


def default_pos(size: int) -> tuple[int, int]:
    """Dock near the right edge of the primary monitor, slightly below the middle."""
    l, t, r, b = work_area_phys()
    scale = size / CANVAS
    # visible ball edge sits ~8 logical px inside the right edge; canvas has a transparent margin
    x = r - int(round(76 * scale)) - int(round(8 * scale))
    y = t + int(round((b - t) * 0.58 - size / 2))
    return clamp_pos(x, y, size)


# ---------------------------------------------------------------- window
class BallWindow:
    """Thread-owning floating ball window.

    Callbacks (all invoked on the ball's message-loop thread):
      on_click()            single left click
      on_menu(action)       action in {"expand", "reset", "quit"}
      on_move(x, y)         drag finished (canvas top-left in physical px)
    """

    def __init__(self, x: int | None = None, y: int | None = None,
                 on_click=None, on_menu=None, on_move=None):
        self.on_click = on_click
        self.on_menu = on_menu
        self.on_move = on_move
        self._images = BallImages()
        self._scale = _dpi_scale()
        self._size = self._images.pick(self._scale)
        self._cur_variant: int | None = None
        self.x = 0
        self.y = 0
        if x is not None and y is not None:
            self.x, self.y = clamp_pos(int(x), int(y), self._size)
        else:
            self.x, self.y = default_pos(self._size)
        self._hwnd = 0
        self._visible = False
        self._hover = False
        self._down = False
        self._moved = False
        self._grab = (0, 0)
        self._tracking = False
        self._pending_xy: tuple[int, int] | None = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None
        self._dib_cache: dict[int, tuple[wt.HDC, wt.HBITMAP]] = {}
        self._memdc = None
        self._error: str | None = None

    # ---- public thread-safe API
    def start(self, timeout: float = 6.0) -> bool:
        if self._thread and self._thread.is_alive():
            return bool(self._hwnd)
        self._thread = threading.Thread(target=self._run, name="ball-window", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return bool(self._hwnd)

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def hwnd(self) -> int:
        return int(self._hwnd or 0)

    @property
    def size(self) -> int:
        return int(self._size)

    @property
    def visible(self) -> bool:
        return bool(self._visible)

    def show(self) -> None:
        self._post(CMD_SHOW)

    def hide(self) -> None:
        self._post(CMD_HIDE)

    def move_to(self, x: int, y: int) -> None:
        with self._lock:
            self._pending_xy = (int(x), int(y))
        self._post(CMD_MOVE)

    def reset(self) -> None:
        self._post(CMD_RESET)

    def destroy(self, timeout: float = 4.0) -> None:
        if not self._hwnd or not self.is_alive():
            return
        self._post(CMD_DESTROY)
        self._quit.wait(timeout)

    def _post(self, cmd: int, lparam: int = 0) -> bool:
        h = self._hwnd
        if not h:
            return False
        try:
            return bool(_user32.PostMessageW(h, WM_BALL, cmd, lparam))
        except Exception:
            return False

    # ---- message-loop thread
    def _run(self) -> None:
        global _WNDPROC_REF, _ACTIVE
        try:
            hinst = _kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.style = 0
            wc.lpfnWndProc = _WNDPROC_REF  # type: ignore[assignment]
            wc.cbClsExtra = 0
            wc.cbWndExtra = 0
            wc.hInstance = hinst
            wc.hIcon = None
            wc.hCursor = None
            wc.hbrBackground = None
            wc.lpszMenuName = None
            wc.lpszClassName = _CLASS_NAME
            wc.hIconSm = None
            if not _user32.RegisterClassExW(ctypes.byref(wc)):
                err = ctypes.get_last_error()
                if err not in (0, 1410):  # 1410 = class already exists
                    raise OSError(f"RegisterClassExW failed: {err}")
            ex = WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE
            hwnd = _user32.CreateWindowExW(ex, _CLASS_NAME, "FM超级助手悬浮球", WS_POPUP,
                                           int(self.x), int(self.y), int(self._size), int(self._size),
                                           None, None, hinst, None)
            if not hwnd:
                raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")
            self._hwnd = int(hwnd)
            _ACTIVE = self
            self._memdc = _gdi32.CreateCompatibleDC(None)
            self._apply_bitmap(0)
            self._ready.set()
            msg = wt.MSG()
            while True:
                r = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:
                    break
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:  # pragma: no cover
            self._error = str(exc)
            self._ready.set()
        finally:
            self._cleanup_gdi()
            self._hwnd = 0
            _ACTIVE = None
            self._quit.set()

    def _cleanup_gdi(self) -> None:
        try:
            for _, (hdc, hbmp) in list(self._dib_cache.items()):
                if hbmp:
                    _gdi32.DeleteObject(hbmp)
                if hdc:
                    _gdi32.DeleteDC(hdc)
            self._dib_cache.clear()
            if self._memdc:
                _gdi32.DeleteDC(self._memdc)
                self._memdc = None
        except Exception:
            pass

    def _dib(self, variant: int):
        key = variant
        if key in self._dib_cache:
            return self._dib_cache[key]
        payload = self._images.get(variant, self._size)
        hdc = _gdi32.CreateCompatibleDC(None)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = self._size
        bmi.biHeight = -self._size  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp:
            raise OSError("CreateDIBSection failed")
        ctypes.memmove(bits, payload, len(payload))
        _gdi32.SelectObject(hdc, hbmp)
        self._dib_cache[key] = (hdc, hbmp)
        return hdc, hbmp

    def _apply_bitmap(self, variant: int) -> None:
        if not self._hwnd:
            return
        hdc_src, _ = self._dib(variant)
        screen = _user32.GetDC(None)
        try:
            size = SIZE(int(self._size), int(self._size))
            src = POINT(0, 0)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            _user32.UpdateLayeredWindow(self._hwnd, screen, None, ctypes.byref(size),
                                        hdc_src, ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA)
        finally:
            if screen:
                _user32.ReleaseDC(None, screen)

    def _set_pos(self, x: int, y: int) -> None:
        x, y = clamp_pos(x, y, self._size)
        self.x, self.y = int(x), int(y)
        _user32.SetWindowPos(self._hwnd, HWND_TOPMOST, self.x, self.y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)

    def _set_variant(self, variant: int) -> None:
        if self._cur_variant == variant:
            return
        self._cur_variant = variant
        self._apply_bitmap(variant)

    def _cursor_pos(self) -> tuple[int, int]:
        pt = POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    # ---- window procedure
    def _handle(self, msg, wparam, lparam) -> tuple[bool, int]:
        """Return (handled, lresult); called on the ball message-loop thread."""
        if msg == WM_BALL:
            self._on_command(int(wparam))
            return True, 0
        if msg == WM_LBUTTONDOWN:
            self._on_down()
            return True, 0
        if msg == WM_MOUSEMOVE:
            self._on_move_msg()
            return True, 0
        if msg == WM_LBUTTONUP:
            self._on_up()
            return True, 0
        if msg == WM_RBUTTONUP:
            self._show_menu()
            return True, 0
        if msg == WM_MOUSELEAVE:
            self._tracking = False
            if not self._down:
                self._hover = False
                self._set_variant(0)
            return True, 0
        if msg == WM_CAPTURECHANGED:
            self._down = False
            return True, 0
        if msg == WM_SETCURSOR:
            cur = IDC_SIZEALL if self._down else IDC_HAND
            _user32.SetCursor(_user32.LoadCursorW(None, ctypes.c_void_p(cur)))
            return True, 1
        if msg == WM_MOUSEACTIVATE:
            return True, MA_NOACTIVATE
        if msg == WM_DISPLAYCHANGE:
            self._set_pos(self.x, self.y)
            return True, 0
        if msg == WM_DESTROY:
            _user32.PostQuitMessage(0)
            return True, 0
        return False, 0

    def _on_command(self, cmd: int) -> None:
        if cmd == CMD_SHOW:
            if self._visible:
                return
            self._set_pos(self.x, self.y)
            self._hover = False
            self._cur_variant = 0
            self._apply_bitmap(0)
            _user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            _user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                 SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
            self._visible = True
        elif cmd == CMD_HIDE:
            if not self._visible:
                return
            self._visible = False
            self._tracking = False
            self._hover = False
            self._down = False
            _user32.ShowWindow(self._hwnd, SW_HIDE)
        elif cmd == CMD_MOVE:
            with self._lock:
                xy = self._pending_xy
                self._pending_xy = None
            if xy:
                self._set_pos(xy[0], xy[1])
        elif cmd == CMD_RESET:
            self.x, self.y = default_pos(self._size)
            self._set_pos(self.x, self.y)
        elif cmd == CMD_DESTROY:
            self._visible = False
            _user32.DestroyWindow(self._hwnd)

    def _on_down(self) -> None:
        cx, cy = self._cursor_pos()
        self._grab = (cx - self.x, cy - self.y)
        self._down = True
        self._moved = False
        _user32.SetCapture(self._hwnd)

    def _on_move_msg(self) -> None:
        if self._down:
            cx, cy = self._cursor_pos()
            nx, ny = cx - self._grab[0], cy - self._grab[1]
            if not self._moved and (abs(nx - self.x) + abs(ny - self.y)) > 4:
                self._moved = True
                self._hover = False
                self._set_variant(0)
            if self._moved:
                self._set_pos(nx, ny)
            return
        if self._visible and not self._hover:
            self._hover = True
            self._set_variant(1)
            tme = TRACKMOUSEEVENT()
            tme.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
            tme.dwFlags = TME_LEAVE
            tme.hwndTrack = self._hwnd
            tme.dwHoverTime = 0
            _user32.TrackMouseEvent(ctypes.byref(tme))

    def _on_up(self) -> None:
        if not self._down:
            return
        _user32.ReleaseCapture()
        self._down = False
        if self._moved:
            self._moved = False
            if self.on_move:
                try:
                    self.on_move(int(self.x), int(self.y))
                except Exception:
                    pass
            return
        if self.on_click:
            try:
                self.on_click()
            except Exception:
                pass

    def _show_menu(self) -> None:
        if not self._hwnd:
            return
        cx, cy = self._cursor_pos()
        menu = _user32.CreatePopupMenu()
        if not menu:
            return
        try:
            _user32.AppendMenuW(menu, MF_STRING, 1, "展开应用")
            _user32.AppendMenuW(menu, MF_STRING, 2, "重置位置")
            _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(menu, MF_STRING, 3, "退出应用")
            _user32.SetForegroundWindow(self._hwnd)
            flags = TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY
            cmd = _user32.TrackPopupMenu(menu, flags, cx, cy, 0, self._hwnd, None)
            _user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        finally:
            _user32.DestroyMenu(menu)
        action = {1: "expand", 2: "reset", 3: "quit"}.get(int(cmd or 0))
        if action and self.on_menu:
            try:
                self.on_menu(action)
            except Exception:
                pass
