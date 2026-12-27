"""Local HTTP server: static SPA + JSON API + SSE (127.0.0.1 only, token protected)."""
from __future__ import annotations

import json
import logging
import mimetypes
import queue
import secrets
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import api, desktop, game_live, graphics, overlay, scoring, store, training, training_plan
from .paths import STATIC_DIR, DATA_DIR, APP_VERSION, HOST, DEFAULT_PORT

log = logging.getLogger("scout.server")
if not log.handlers:
    import os
    from .paths import LOGS_DIR
    _h = logging.FileHandler(LOGS_DIR / "scout.log", encoding="utf-8")
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)


def _q(args: dict, key: str, default=None):
    v = args.get(key)
    return v[0] if v else default


class Handler(BaseHTTPRequestHandler):
    server_version = "FMScout/" + APP_VERSION
    protocol_version = "HTTP/1.1"
    engine = None
    token = ""

    def log_message(self, fmt, *args):  # silence default stderr spam
        return

    # ---------------------------------------------------------------- helpers
    def _headers(self, status: int, ctype: str, length: int | None = None, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()

    def _json(self, obj, status: int = 200):
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(data))
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _error(self, status: int, msg: str):
        self._json({"error": msg}, status)

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost", "[::1]")

    def _token_ok(self, args: dict, allow_query: bool = False) -> bool:
        if (self.headers.get("X-Scout-Token") or "") == self.token:
            return True
        if allow_query and _q(args, "token") == self.token:
            return True
        return False

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return any(origin.startswith(f"http://{h}:") or origin == f"http://{h}" for h in ("127.0.0.1", "localhost"))

    def _body_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > 2_000_000:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ---------------------------------------------------------------- routes
    def do_GET(self):
        try:
            if not self._host_ok():
                return self._error(403, "forbidden host")
            u = urlparse(self.path)
            path = u.path
            args = parse_qs(u.query, keep_blank_values=True)
            if path in ("/", "/ranking", "/index.html"):
                return self._serve_page("index.html")
            if path.startswith("/static/"):
                return self._serve_static(path[len("/static/"):])
            if path == "/favicon.ico":
                return self._serve_static("favicon.ico")
            if path.startswith("/api/img/"):
                return self._serve_image(path, args)
            if path.startswith("/api/"):
                if not self._token_ok(args, allow_query=(path == "/api/events")):
                    return self._error(401, "unauthorized")
                return self._handle_api_get(path, args)
            return self._error(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            log.error("GET %s failed: %s\n%s", self.path, e, traceback.format_exc())
            return self._error(500, f"{type(e).__name__}: {e}")

    def do_POST(self):
        try:
            if not self._host_ok() or not self._origin_ok():
                return self._error(403, "forbidden")
            u = urlparse(self.path)
            args = parse_qs(u.query, keep_blank_values=True)
            if u.path.startswith("/api/"):
                if not self._token_ok(args):
                    return self._error(401, "unauthorized")
                return self._handle_api_post(u.path, args, self._body_json())
            return self._error(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            log.error("POST %s failed: %s\n%s", self.path, e, traceback.format_exc())
            return self._error(500, f"{type(e).__name__}: {e}")

    def do_DELETE(self):
        try:
            if not self._host_ok() or not self._origin_ok():
                return self._error(403, "forbidden")
            u = urlparse(self.path)
            args = parse_qs(u.query, keep_blank_values=True)
            if u.path.startswith("/api/") and self._token_ok(args):
                if u.path == "/api/watchlist":
                    uid = _q(args, "uid")
                    if uid:
                        self.engine.watchlist_remove(uid)
                    return self._json({"ok": True})
                return self._error(404, "not found")
            return self._error(401, "unauthorized")
        except Exception as e:
            return self._error(500, f"{type(e).__name__}: {e}")

    def _schedule_shutdown(self, delay: float = 0.3):
        def _stop():
            time.sleep(delay)
            try:
                self.server.shutdown()
            except Exception:
                pass

        threading.Thread(target=_stop, daemon=True).start()

    # ---------------------------------------------------------------- images (graphics packs)
    def _serve_image(self, path: str, args: dict):
        if not self._token_ok(args, allow_query=True):
            return self._error(401, "unauthorized")
        parts = path.split("/")
        # /api/img/<club|face>/<uid>
        if len(parts) != 5 or parts[3] not in ("club", "face") or not parts[4].isdigit():
            return self._error(404, "not found")
        req_id = int(parts[4])
        # The UI addresses images with snapshot record uids; graphics packs are named by
        # the game's stable Unique ID (players/staff and clubs both differ from record uid).
        img_id = self.engine.image_uid(parts[3], req_id) if self.engine is not None else req_id
        if img_id is None:
            return self._error(404, "image not found")
        p, ctype = graphics.serve_path(parts[3], int(img_id))
        if not p:
            return self._error(404, "image not found")
        try:
            data = p.read_bytes()
        except Exception:
            return self._error(404, "image unreadable")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------------------------------------------------------------- static
    def _serve_page(self, filename: str):
        p = STATIC_DIR / filename
        try:
            html = p.read_text(encoding="utf-8")
        except Exception:
            return self._error(500, f"{filename} missing")
        html = html.replace("__TOKEN_VALUE__", self.token).replace("__APP_VERSION__", APP_VERSION)
        data = html.encode("utf-8")
        self._headers(200, "text/html; charset=utf-8", len(data))
        self.wfile.write(data)

    def _serve_static(self, rel: str):
        rel = rel.split("?")[0]
        target = (STATIC_DIR / rel).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            return self._error(404, "not found")
        data = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        self._headers(200, ctype, len(data))
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------------------------------------------------------------- API GET
    def _snap(self) -> dict | None:
        return self.engine.snap

    def _handle_api_get(self, path: str, args: dict):
        eng = self.engine
        settings = eng.settings
        snap = self._snap()
        a = {k: v[0] for k, v in args.items() if v}

        if path == "/api/status":
            return self._json(eng.status())
        if path == "/api/saves":
            return self._json({"saves": eng.list_saves(), "games_dir": str(eng.games_dir), "selected": settings.get("save_path")})
        if path == "/api/meta":
            return self._json(api.meta(eng))
        if path == "/api/desktop/state":
            info = desktop.desktop_info()
            info["port"] = self.server.server_address[1]
            info["overlay"] = overlay.info()
            info["collapse_available"] = overlay.ui_enabled()
            return self._json(info)
        if path == "/api/events":
            return self._sse()
        if path == "/api/config":
            return self._json({"settings": {k: settings.get(k) for k in ("refresh_mode", "poll_interval", "theme", "default_preset", "star_scope")},
                               "data_dir": str(DATA_DIR), "db_size": store.db_size(), "app_version": APP_VERSION})
        if path == "/api/changes":
            return self._json(api.changes_view(snap) if snap else {"available": False, "available_note": "暂无数据"})
        if path == "/api/watchlist":
            return self._json(api.watchlist_view(eng, a))
        if path == "/api/search":
            return self._json(api.quick_search(snap, a.get("q", ""), settings, a) if snap else {"players": [], "staff": [], "clubs": [], "leagues": []})
        if path == "/api/leagues":
            return self._json(api.leagues_list(snap) if snap else {"leagues": []})
        if path.startswith("/api/leagues/"):
            lid = int(path.rsplit("/", 1)[1])
            return self._json(api.league_detail(snap, lid, a, settings) if snap else {"error": "no data"})
        if path.startswith("/api/league/"):
            lid = int(path.rsplit("/", 1)[1])
            d = api.league_detail(snap, lid, a, settings) if snap else None
            return self._json(d) if d else self._error(404, "league not found")
        if path.startswith("/api/club/"):
            uid = int(path.rsplit("/", 1)[1])
            c = snap["clubs"].get(uid) if snap else None
            if not c:
                return self._error(404, "club not found")
            return self._json({"club": api._club_row(snap, c), "squad": api.squad_view(snap, uid, a, settings)})
        if path.startswith("/api/history/"):
            uid = int(path.rsplit("/", 1)[1])
            return self._json({"history": store.player_history(uid)})
        if path.startswith("/api/player/"):
            uid = int(path.rsplit("/", 1)[1])
            d = api.player_detail(snap, uid, settings, a) if snap else None
            return self._json(d) if d else self._error(404, "player not found")
        if path.startswith("/api/staff/"):
            uid = int(path.rsplit("/", 1)[1])
            d = api.staff_detail(snap, uid, settings, a) if snap else None
            return self._json(d) if d else self._error(404, "staff not found")
        if not snap:
            return self._error(503, "数据尚未就绪，请稍候（正在解析存档）")

        if path == "/api/overview":
            return self._json(api.overview(snap, a, settings))
        if path == "/api/training":
            return self._json(training.training_view(snap, a, settings))
        if path == "/api/training/plan":
            return self._json(training_plan.plan_view(snap, a, settings))
        if path == "/api/training/live":
            if str(a.get("probe") or "") in ("1", "true"):
                return self._json(game_live.connection(settings))
            return self._json(game_live.live_view(snap, settings, a))
        if path == "/api/training/live/undo":
            return self._json(game_live.undo_last(settings))
        if path == "/api/squad":
            club = api._int(a.get("club")) or api._managed_uid(snap, a)
            d = api.squad_view(snap, club, a, settings)
            return self._json(d) if d else self._error(404, "club not found")
        if path == "/api/bestxi":
            club = api._int(a.get("club")) or api._managed_uid(snap, a)
            d = api.best_xi(snap, club, a, settings)
            return self._json(d) if d else self._error(404, "club not found")
        if path == "/api/players":
            return self._json(api.query_players(snap, a, settings))
        if path == "/api/targets":
            return self._json(api.upgrade_targets_view(snap, a, settings))
        if path == "/api/staff":
            return self._json(api.staff_view(snap, a, settings))
        if path == "/api/compare":
            uids = [int(x) for x in (a.get("uids") or "").split(",") if x.strip().isdigit()][:4]
            return self._json(api.compare_players(snap, uids, settings, a))
        return self._error(404, "unknown endpoint")

    # ---------------------------------------------------------------- API POST
    def _handle_api_post(self, path: str, args: dict, body: dict):
        eng = self.engine
        settings = eng.settings
        if path == "/api/refresh":
            started = eng.start_refresh("manual")
            return self._json({"started": started, "status": eng.status()})
        if path == "/api/shutdown":
            self._schedule_shutdown()
            return self._json({"ok": True, "message": "shutting down"})
        if path == "/api/desktop/collapse":
            res = overlay.collapse()
            if not res.get("ok"):
                return self._error(400, res.get("error") or "悬浮球模式未启用")
            return self._json(res)
        if path == "/api/desktop/expand":
            res = overlay.expand()
            if not res.get("ok"):
                return self._error(400, res.get("error") or "悬浮球模式未启用")
            return self._json(res)
        if path == "/api/desktop/close":
            n = desktop.close_all_windows()
            return self._json({"ok": True, "closed": n})
        if path == "/api/desktop/quit":
            m = overlay.current()
            if m is not None and m.running:
                m.quit()
                return self._json({"ok": True, "message": "quitting"})
            try:
                desktop.close_all_windows()
            except Exception:
                pass
            self._schedule_shutdown()
            return self._json({"ok": True, "message": "quitting"})
        if path == "/api/select-save":
            p = body.get("path")
            if not p:
                return self._error(400, "path required")
            try:
                res = eng.select_save(p)
            except Exception as e:
                return self._error(400, str(e))
            return self._json({"ok": True, **res, "status": eng.status()})
        if path == "/api/config":
            s = eng.update_settings(body or {})
            return self._json({"ok": True, "settings": {k: s.get(k) for k in ("refresh_mode", "poll_interval", "theme", "default_preset", "star_scope")}})
        if path == "/api/watchlist":
            action = (body or {}).get("action", "add")
            if action == "remove":
                eng.watchlist_remove(body.get("uid"))
                return self._json({"ok": True, "watchlist": api.watchlist_view(eng, a)})
            if not body.get("uid"):
                return self._error(400, "uid required")
            item = eng.watchlist_add(body)
            return self._json({"ok": True, "item": item, "watchlist": api.watchlist_view(eng, a)})
        if path == "/api/training/export-pack":
            body = body or {}
            snap = eng.snap
            out_dir = body.get("dir")
            try:
                res = training_plan.export_pack(snap, out_dir=out_dir)
            except Exception as e:
                log.exception("training export-pack failed")
                return self._error(400, f"导出训练包失败：{e}")
            if not res.get("ok"):
                return self._error(400, "导出训练包失败：" + "；".join(res.get("errors") or ["未知错误"]))
            return self._json(res)
        if path == "/api/training/live/preview":
            return self._json(game_live.preview_week(eng.snap, settings, body or {}))
        if path == "/api/training/live/apply":
            res = game_live.apply_week(eng.snap, settings, body or {})
            return self._json(res) if res.get("ok") else self._error(400, res.get("error") or "写入失败")
        if path == "/api/training/live/undo":
            res = game_live.undo_last(settings)
            return self._json(res) if res.get("ok") else self._error(400, res.get("error") or "撤销失败")
        if path == "/api/training/apply":
            return self._error(410, "已移除生成存档副本功能，请改用「导出训练包 / 实时写入」")
        return self._error(404, "unknown endpoint")

    # ---------------------------------------------------------------- SSE
    def _sse(self):
        eng = self.engine
        q = eng.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            init = f"event: status\ndata: {json.dumps(eng.status(), ensure_ascii=False, default=str)}\n\n"
            self.wfile.write(init.encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15)
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            eng.unsubscribe(q)
            self.close_connection = True


def create_server(engine, port: int = DEFAULT_PORT, token: str | None = None) -> tuple[ThreadingHTTPServer, str, int]:
    token = token or secrets.token_urlsafe(24)
    cls = type("BoundHandler", (Handler,), {"engine": engine, "token": token})
    last_err = None
    for p in range(port, port + 25):
        try:
            srv = ThreadingHTTPServer((HOST, p), cls)
            srv.daemon_threads = True
            return srv, token, p
        except OSError as e:
            last_err = e
            continue
    raise RuntimeError(f"no free port near {port}: {last_err}")
