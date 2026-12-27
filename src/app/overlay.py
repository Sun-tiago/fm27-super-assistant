"""Floating-ball overlay orchestration.

Owns the native ball window and the expand / collapse state machine:
  * collapsed: the app window is hidden (or closed) and the floating ball is on screen
  * expanded:  the app window is visible / focused and the ball is hidden
Positions and the last expanded state persist in DATA_DIR/overlay.json.

Thread model: BallWindow callbacks and HTTP requests may call expand()/collapse() from
any thread; all state changes are guarded by an RLock and window operations are executed
off the caller thread when they can block (Edge launch waits for its window).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

from . import desktop
from .ball import BallWindow, default_pos, supported as ball_supported
from .paths import OVERLAY_FILE

log = logging.getLogger("scout.overlay")

_MANAGER: "OverlayManager | None" = None


def current() -> "OverlayManager | None":
    return _MANAGER


def _ui_flag() -> bool:
    return str(os.environ.get("SCOUT_OVERLAY_UI", "")).lower() in ("1", "true", "yes")


def ui_enabled() -> bool:
    """True when the front-end should offer the 「收起为悬浮球」 control."""
    m = _MANAGER
    if m is not None and m.running:
        return True
    return _ui_flag()


def info() -> dict:
    m = _MANAGER
    if m is not None and m.running:
        return m.info()
    if _ui_flag():
        return {"enabled": True, "running": False, "collapsed": True, "ball": False, "expanded": False, "pos": None}
    return {"enabled": False, "running": False, "collapsed": False, "ball": False, "expanded": False, "pos": None}


def expand() -> dict:
    m = _MANAGER
    if m is not None and m.running:
        return m.expand()
    if _ui_flag():
        return {"ok": True, "logical": True, **info()}
    return {"ok": False, "error": "悬浮球模式未启用"}


def collapse() -> dict:
    m = _MANAGER
    if m is not None and m.running:
        return m.collapse()
    if _ui_flag():
        return {"ok": True, "logical": True, **info()}
    return {"ok": False, "error": "悬浮球模式未启用"}


def start_overlay(port: int, on_quit=None, use_ball: bool = True) -> "OverlayManager | None":
    """Create the manager + ball window in overlay (floating ball) mode."""
    global _MANAGER
    m = OverlayManager(port, on_quit=on_quit, use_ball=use_ball)
    if not m.start():
        return None
    _MANAGER = m
    return m


def stop_overlay() -> None:
    global _MANAGER
    m = _MANAGER
    _MANAGER = None
    if m is not None:
        try:
            m.stop()
        except Exception:
            pass


class OverlayManager:
    def __init__(self, port: int, on_quit=None, use_ball: bool = True):
        self.port = int(port)
        self.on_quit = on_quit
        self.use_ball = bool(use_ball)
        self._lock = threading.RLock()
        self._quit = threading.Event()
        self._ball: BallWindow | None = None
        self._hidden: list[int] = []
        self._expanded = False
        self._launching = False
        self._gen = 0
        self._state = self._load()
        self.running = False

    # ------------------------------------------------------------ state file
    def _load(self) -> dict:
        st: dict = {"version": 1, "x": None, "y": None, "expanded": False}
        try:
            if OVERLAY_FILE.exists():
                raw = json.loads(OVERLAY_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k in ("x", "y"):
                        v = raw.get(k)
                        st[k] = int(v) if isinstance(v, (int, float)) else None
                    st["expanded"] = bool(raw.get("expanded"))
        except Exception:
            log.exception("load overlay state")
        return st

    def _save(self) -> None:
        try:
            with self._lock:
                data = dict(self._state)
            tmp = OVERLAY_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(OVERLAY_FILE)
        except Exception:
            log.exception("save overlay state")

    # ------------------------------------------------------------ lifecycle
    def start(self) -> bool:
        if self.use_ball:
            if not (desktop.available() and ball_supported()):
                return False
            ball = BallWindow(x=self._state.get("x"), y=self._state.get("y"),
                              on_click=self._on_click, on_menu=self._on_menu, on_move=self._on_move)
            if not ball.start():
                log.error("floating ball failed to start: %s", ball._error)
                return False
            self._ball = ball
        self.running = True
        return True

    def begin(self) -> None:
        """Apply the remembered state right after startup."""
        if self._state.get("expanded"):
            self.expand(from_start=True)
        elif self._ball is not None:
            self._ball.show()

    def stop(self) -> None:
        self._quit.set()
        ball, self._ball = self._ball, None
        if ball is not None:
            try:
                ball.destroy()
            except Exception:
                log.exception("destroy ball")
        self.running = False

    # ------------------------------------------------------------ ball callbacks (ball thread)
    def _on_click(self) -> None:
        self.expand()

    def _on_move(self, x: int, y: int) -> None:
        with self._lock:
            self._state["x"], self._state["y"] = int(x), int(y)
        self._save()

    def _on_menu(self, action: str) -> None:
        if action == "expand":
            self.expand()
        elif action == "reset":
            self.reset_position()
        elif action == "quit":
            self.quit()

    # ------------------------------------------------------------ operations
    def info(self) -> dict:
        with self._lock:
            st = dict(self._state)
        b = self._ball
        pos = [b.x, b.y] if b is not None else ([st.get("x"), st.get("y")] if st.get("x") is not None else None)
        hidden_alive = False
        try:
            hidden_alive = any(desktop.is_window(h) for h in list(self._hidden))
        except Exception:
            pass
        return {
            "enabled": True,
            "running": bool(self.running),
            "expanded": bool(self._expanded),
            "collapsed": not self._expanded,
            "launching": bool(self._launching),
            "ball": bool(b is not None and b.visible),
            "ball_hwnd": int(b.hwnd) if b is not None else 0,
            "win_alive": bool(hidden_alive or desktop.find_windows(desktop.APP_TITLE)) if desktop.available() else False,
            "pos": pos,
        }

    def reset_position(self) -> dict:
        b = self._ball
        pos = None
        if b is not None:
            pos = default_pos(b.size)
            b.reset()
        with self._lock:
            if pos:
                self._state["x"], self._state["y"] = int(pos[0]), int(pos[1])
        self._save()
        return {"ok": True, **self.info()}

    def expand(self, from_start: bool = False) -> dict:
        focus_now = False
        with self._lock:
            if self._quit.is_set():
                return {"ok": False, "error": "应用正在退出"}
            if self._expanded:
                focus_now = True
            else:
                self._expanded = True
                self._launching = True
                self._gen += 1
                gen = self._gen
                self._state["expanded"] = True
        if focus_now:
            if desktop.available():
                desktop.raise_window(desktop.APP_TITLE)
            return {"ok": True, "already": True, **self.info()}
        self._save()
        if self._ball is not None:
            self._ball.hide()
        if desktop.available():
            threading.Thread(target=self._do_expand, args=(gen,), name="overlay-expand", daemon=True).start()
        else:
            with self._lock:
                self._launching = False
        return {"ok": True, **self.info()}

    def _do_expand(self, gen: int) -> None:
        try:
            with self._lock:
                cand = [h for h in self._hidden]
                self._hidden = []
            shown = desktop.show_app_windows(cand) if cand else []
            if not shown:
                info = desktop.launch_app(self.port, wait=True)
                if info.get("mode") != "edge":
                    log.warning("edge unavailable; opened default browser instead")
            with self._lock:
                stale = not (self._gen == gen and self._expanded)
                if not stale:
                    self._launching = False
            if stale:
                hidden = desktop.hide_app_windows()
                with self._lock:
                    for h in hidden:
                        if h not in self._hidden:
                            self._hidden.append(h)
        except Exception:
            log.exception("expand failed")
            with self._lock:
                if self._gen == gen:
                    self._launching = False
                    if self._expanded and desktop.available() and not desktop.find_windows(desktop.APP_TITLE):
                        self._expanded = False
                        self._state["expanded"] = False
                        if self._ball is not None:
                            self._ball.show()
                        try:
                            self._save()
                        except Exception:
                            pass

    def collapse(self) -> dict:
        with self._lock:
            if self._quit.is_set():
                return {"ok": False, "error": "应用正在退出"}
            if not self._expanded:
                if self._ball is not None:
                    self._ball.show()
                return {"ok": True, "already": True, **self.info()}
            self._expanded = False
            self._launching = False
            self._gen += 1
            self._state["expanded"] = False
        self._save()
        hidden = desktop.hide_app_windows() if desktop.available() else []
        with self._lock:
            keep = [h for h in self._hidden if desktop.is_window(h)]
            for h in hidden:
                if h not in keep:
                    keep.append(h)
            self._hidden = keep
        if self._ball is not None:
            self._ball.show()
        return {"ok": True, **self.info()}

    def quit(self) -> dict:
        with self._lock:
            if self._quit.is_set():
                return {"ok": True}
            self._quit.set()
            self._state["expanded"] = False
        self._save()
        self.stop()
        if desktop.available():
            try:
                desktop.close_all_windows()
            except Exception:
                pass
        if self.on_quit is not None:
            threading.Thread(target=self._do_quit, name="overlay-quit", daemon=True).start()
        return {"ok": True}

    def _do_quit(self) -> None:
        try:
            self.on_quit()
        except Exception:
            log.exception("quit callback failed")

    # ------------------------------------------------------------ monitor loop (main thread)
    def monitor(self, srv_thread: threading.Thread) -> None:
        """Block until the overlay quits or the HTTP server thread stops."""
        while not self._quit.is_set() and srv_thread.is_alive():
            try:
                if self._expanded and not self._launching and desktop.available():
                    visible = desktop.find_windows(desktop.APP_TITLE)
                    hidden_alive = any(desktop.is_window(h) for h in list(self._hidden))
                    if not visible and not hidden_alive:
                        log.info("app window closed -> back to floating ball")
                        self._window_closed()
            except Exception:
                log.exception("overlay monitor")
            time.sleep(0.35)

    def _window_closed(self) -> None:
        with self._lock:
            if not self._expanded or self._launching:
                return
            self._expanded = False
            self._gen += 1
            self._hidden = []
            self._state["expanded"] = False
        self._save()
        if self._ball is not None:
            self._ball.show()
