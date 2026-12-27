"""FM超级助手 (FM27 external scout workbench) entry point (server + desktop window).

Usage:
  python run.py                  start server + open workbench app window (contains the 球探 page)
  python run.py --no-browser     headless: start server only (no window)
  python run.py --port 8765      preferred port (auto-increments if busy)
  python run.py --stop           stop the running instance and close its windows
  python run.py --version        print version
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
VENDOR = ROOT / "vendor"
if VENDOR.exists() and str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

from app.paths import DEFAULT_PORT, DATA_DIR, LOGS_DIR, APP_VERSION, FROZEN  # noqa: E402

RUNTIME = DATA_DIR / "runtime.json"
LOG_FILE = LOGS_DIR / "launcher.log"


def _log(msg: str) -> None:
    try:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n"
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
        # keep launcher log small (<= 256 KB)
        if LOG_FILE.stat().st_size > 256 * 1024:
            data = LOG_FILE.read_bytes()
            tail = data[-(128 * 1024):]
            idx = tail.find(b"\n")
            if idx > 0:
                tail = tail[idx + 1:]
            LOG_FILE.write_bytes(tail)
    except Exception:
        pass
    try:
        if not FROZEN:
            print(msg)
    except Exception:
        pass


def _read_runtime() -> dict | None:
    try:
        if RUNTIME.exists():
            return json.loads(RUNTIME.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _local_opener():
    """urllib opener that never routes 127.0.0.1 through system/HTTP(S)_PROXY settings."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _live_instance() -> tuple[dict, dict] | None:
    """Return (runtime, status) when a previous server is alive and responsive."""
    rt = _read_runtime()
    if not rt or not rt.get("port"):
        return None
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{rt['port']}/api/status",
            headers={"X-Scout-Token": rt.get("token", "")},
        )
        with _local_opener().open(req, timeout=1.8) as r:
            data = json.loads(r.read().decode("utf-8"))
        return rt, data
    except Exception:
        return None


def _write_runtime(port: int, token: str) -> None:
    payload = {
        "port": port,
        "url": f"http://127.0.0.1:{port}/",
        "token": token,
        "pid": os.getpid(),
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": APP_VERSION,
        "frozen": FROZEN,
        "data_dir": str(DATA_DIR),
    }
    tmp = RUNTIME.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(RUNTIME)
    except Exception:
        try:
            RUNTIME.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass


def _cleanup_runtime() -> None:
    try:
        if RUNTIME.exists():
            rt = json.loads(RUNTIME.read_text(encoding="utf-8"))
            if rt.get("pid") == os.getpid():
                RUNTIME.unlink()
    except Exception:
        pass


def stop_running() -> int:
    from app import desktop

    rt = _read_runtime()
    live = _live_instance()
    closed = 0
    if live:
        # close Edge windows first, then give Edge a moment to release profile files so the
        # shutdown cleanup can actually delete its caches
        try:
            closed = desktop.close_all_windows()
        except Exception:
            pass
        time.sleep(1.8)
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{rt['port']}/api/shutdown",
                method="POST",
                data=b"{}",
                headers={"X-Scout-Token": rt.get("token", ""), "Content-Type": "application/json"},
            )
            with _local_opener().open(req, timeout=3) as r:
                _log(f"shutdown requested: {r.status}")
        except Exception as e:
            _log(f"shutdown request failed: {e}")
        time.sleep(1.1)
    else:
        # stale runtime or dead process: still clean up lingering windows
        try:
            closed = desktop.close_all_windows()
        except Exception:
            pass
        try:
            if RUNTIME.exists():
                RUNTIME.unlink()
        except Exception:
            pass
        _log("没有发现正在运行的实例")
        return 0
    _log(f"stopped (windows closed: {closed})")
    return 0


def _start_server(port: int):
    from app.engine import Engine
    from app.server import create_server

    engine = Engine()
    srv, token, actual_port = create_server(engine, port)
    _write_runtime(actual_port, token)
    thread = threading.Thread(target=srv.serve_forever, name="scout-http", daemon=True)
    thread.start()
    return engine, srv, token, actual_port, thread


def _shutdown(engine, srv) -> None:
    try:
        engine.stop()
    except Exception:
        pass
    try:
        srv.server_close()
    except Exception:
        pass
    _cleanup_runtime()
    # give Edge processes a moment to release profile locks, then clear caches / temp files
    try:
        time.sleep(0.8)
        from app import housekeeping

        housekeeping.shutdown_cleanup()
    except Exception:
        pass


def _monitor_until_windows_close(srv_thread: threading.Thread) -> None:
    """Exit the background server when all Scout Edge windows have been closed."""
    from app import desktop

    if not desktop.available() or not desktop.edge_path():
        # browser fallback: no reliable window handle, keep running until shutdown/stop
        while srv_thread.is_alive():
            time.sleep(0.6)
        return
    started = time.time()
    seen = False
    empty_since: float | None = None
    while srv_thread.is_alive():
        try:
            st = desktop.windows_state()
            any_open = bool(st.get("app_open"))
        except Exception:
            any_open = False
        if any_open:
            seen = True
            empty_since = None
        else:
            if seen:
                if empty_since is None:
                    empty_since = time.time()
                elif time.time() - empty_since > 1.6:
                    _log("all desktop windows closed -> exiting")
                    break
            elif time.time() - started > 120:
                _log("window never appeared -> exiting")
                break
        time.sleep(0.7)


def _headless(port: int) -> None:
    engine, srv, token, actual_port, thread = _start_server(port)
    _log(f"FM超级助手 {APP_VERSION} 已启动：http://127.0.0.1:{actual_port}/  (Ctrl+C 退出)")
    try:
        while thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        _log("正在退出…")
    finally:
        _shutdown(engine, srv)


def _post_local(rt: dict, path: str, timeout: float = 5.0) -> dict:
    """POST {} to a local API endpoint of an already running instance."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{rt['port']}{path}",
        method="POST",
        data=b"{}",
        headers={"X-Scout-Token": rt.get("token", ""), "Content-Type": "application/json"},
    )
    with _local_opener().open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _overlay_disabled_by_env() -> bool:
    return str(os.environ.get("SCOUT_NO_OVERLAY", "")).lower() in ("1", "true", "yes")


def _desktop_mode(port: int) -> None:
    from app import desktop

    engine, srv, token, actual_port, thread = _start_server(port)
    ov = None
    if desktop.available() and desktop.edge_path() and not _overlay_disabled_by_env():
        # floating-ball overlay mode: starts collapsed (ball only) unless last session was expanded
        from app import overlay as overlay_mod

        def _stop_server():
            try:
                srv.shutdown()
            except Exception:
                pass

        ov = overlay_mod.start_overlay(actual_port, on_quit=_stop_server)
    if ov is not None:
        _log(f"overlay (floating ball) mode: port={actual_port}")
        try:
            ov.begin()
            ov.monitor(thread)
        except KeyboardInterrupt:
            pass
        finally:
            try:
                desktop.close_all_windows()
            except Exception:
                pass
            try:
                ov.stop()
            except Exception:
                pass
            try:
                overlay_mod.stop_overlay()
            except Exception:
                pass
            _shutdown(engine, srv)
            try:
                from app import housekeeping

                housekeeping.cleanup_edge_caches()
                housekeeping.cleanup_tmp(max_age=0.0)
            except Exception:
                pass
            _log("desktop session ended (floating ball)")
        return
    info = desktop.launch_app(actual_port)
    _log(f"app window: mode={info.get('mode')} size={info.get('width')}x{info.get('height')} port={actual_port}")
    try:
        _monitor_until_windows_close(thread)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            desktop.close_all_windows()
        except Exception:
            pass
        _shutdown(engine, srv)
        try:
            from app import housekeeping

            housekeeping.cleanup_edge_caches()
            housekeeping.cleanup_tmp(max_age=0.0)
        except Exception:
            pass
        _log("desktop session ended")


def main() -> None:
    ap = argparse.ArgumentParser(description="FM超级助手 — FM27 外置球探工作台")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-browser", action="store_true", help="仅运行后台服务，不打开任何窗口")
    ap.add_argument("--server-only", action="store_true", help="同 --no-browser")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--version", action="store_true")
    args = ap.parse_args()

    if args.stop:
        raise SystemExit(stop_running())
    if args.version:
        print(APP_VERSION)
        return

    from app import desktop

    if args.no_browser or args.server_only:
        _headless(args.port)
        return

    live = _live_instance()

    # default: single workbench window (球探 is a page inside it)
    if live:
        rt, _st = live
        # a running floating-ball instance: bring the app back from the ball
        try:
            res = _post_local(rt, "/api/desktop/expand")
            if res.get("ok") and not res.get("logical"):
                _log(f"existing instance expanded (port={rt['port']})")
                return
        except Exception:
            pass
        if desktop.edge_path() and desktop.available():
            wst = desktop.windows_state()
            if wst.get("app_open"):
                desktop.raise_window(desktop.APP_TITLE)
                _log(f"app window already open; focused port={rt['port']}")
            else:
                info = desktop.launch_app(rt["port"])
                _log(f"app window attached to running server port={rt['port']} mode={info.get('mode')}")
        else:
            webbrowser.open(f"http://127.0.0.1:{rt['port']}/")
        return
    _desktop_mode(args.port)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            with open(LOGS_DIR / "launcher_error.log", "a", encoding="utf-8") as f:
                f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} ====\n{traceback.format_exc()}\n")
        except Exception:
            pass
        raise
