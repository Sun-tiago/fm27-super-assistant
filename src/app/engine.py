"""Engine: snapshot state, refresh scheduler, settings and watchlist."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .paths import (DEFAULT_GAMES_DIR, SETTINGS_FILE, WATCHLIST_FILE, LOGS_DIR, APP_VERSION, DATA_DIR)
from . import housekeeping, store
from .ingest import ingest_save, copy_save_to_temp

import fmsave  # vendor path already added by ingest

log = logging.getLogger("scout.engine")
if not log.handlers:
    from logging.handlers import RotatingFileHandler

    _h = RotatingFileHandler(LOGS_DIR / "scout.log", maxBytes=256 * 1024, backupCount=1, encoding="utf-8")
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)

DEFAULT_SETTINGS = {
    "save_path": None,
    "refresh_mode": "month",      # month | always | manual
    "poll_interval": 5,
    "theme": "system",            # system | light | dark
    "default_preset": "balanced",
    "star_scope": "abs",          # abs | league
}
VALID_MODES = ("month", "always", "manual")
VALID_THEMES = ("system", "light", "dark")


def _norm(p: str | None) -> str:
    return os.path.normcase(os.path.abspath(p)) if p else ""


def read_game_date(path: str) -> str:
    last = None
    for _ in range(4):
        s = None
        try:
            s = fmsave.open(path)
            gd = s.info.game_date
            return gd.isoformat() if gd else ""
        except Exception as e:  # SaveChangedError while auto-saving etc.
            last = e
            time.sleep(0.25)
        finally:
            try:
                if s is not None:
                    s.close()
            except Exception:
                pass
    raise RuntimeError(f"无法读取游戏日期: {last}")


class Engine:
    def __init__(self):
        # light-weight design: clear stale caches / temp save copies (each ~100 MB) before loading
        try:
            self.cleanup_report = housekeeping.startup_cleanup()
            log.info("housekeeping startup: %s", self.cleanup_report)
        except Exception:
            self.cleanup_report = {}
        store.init_db()
        self.games_dir = DEFAULT_GAMES_DIR
        self.lock = threading.RLock()
        self.settings = self._load_settings()
        self.watchlist = self._load_watchlist()
        self.snap: dict | None = None
        self.subs: list[queue.Queue] = []
        self.refresh = {"running": False, "stage": "", "pct": 0, "error": None, "trigger": None, "started_at": None}
        self.pending: dict | None = None
        self.last_sig: tuple | None = None
        self.snap_sig: tuple | None = None
        self._stop = False
        self._load_latest()
        threading.Thread(target=self._watch_loop, name="scout-watch", daemon=True).start()
        if self.snap is None:
            self.start_refresh("auto")

    # ------------------------------------------------------------------ files
    def _load_settings(self) -> dict:
        st = dict(DEFAULT_SETTINGS)
        if SETTINGS_FILE.exists():
            try:
                st.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
            except Exception:
                pass
        return st

    def _save_settings(self) -> None:
        try:
            SETTINGS_FILE.write_text(json.dumps(self.settings, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            log.exception("save settings")

    def _load_watchlist(self) -> dict:
        wl = {"groups": ["默认", "冬窗目标", "待考察", "青训", "清退"], "items": {}}
        if WATCHLIST_FILE.exists():
            try:
                d = json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))
                wl.update(d)
            except Exception:
                pass
        return wl

    def _save_watchlist(self) -> None:
        try:
            WATCHLIST_FILE.write_text(json.dumps(self.watchlist, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            log.exception("save watchlist")

    # ------------------------------------------------------------------ saves
    def list_saves(self) -> list[dict]:
        out = []
        if self.games_dir.exists():
            for p in self.games_dir.glob("*.fm"):
                try:
                    st = p.stat()
                except OSError:
                    continue
                out.append({
                    "path": str(p), "name": p.name, "size": st.st_size, "size_mb": round(st.st_size / 1e6, 1),
                    "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    "mtime_ns": st.st_mtime_ns,
                    "is_backup": "backup" in p.name.lower(),
                    "selected": _norm(str(p)) == _norm(self.settings.get("save_path")),
                })
        out.sort(key=lambda x: -x["mtime_ns"])
        return out

    def default_save(self, saves: list[dict] | None = None) -> str | None:
        saves = saves if saves is not None else self.list_saves()
        for s in saves:
            if not s["is_backup"]:
                return s["path"]
        return saves[0]["path"] if saves else None

    def _load_latest(self) -> None:
        saves = self.list_saves()
        cur = self.settings.get("save_path")
        latest = store.latest_meta()
        chosen = None
        if cur and Path(cur).exists():
            chosen = cur
        elif latest and latest.get("save_path") and Path(latest["save_path"]).exists():
            chosen = latest["save_path"]
        else:
            chosen = self.default_save(saves)
        with self.lock:
            self.settings["save_path"] = chosen
        self._save_settings()
        if chosen and latest and _norm(chosen) == _norm(latest.get("save_path")):
            try:
                snap = store.load_snapshot(latest["id"])
                if snap:
                    with self.lock:
                        self._set_snap(snap)
                    self.snap_sig = self._sig(chosen)
                    self.last_sig = self.snap_sig
                    log.info("loaded snapshot %s (%s)", latest["id"], snap.get("game_date"))
                    try:
                        import gc
                        gc.collect()
                    except Exception:
                        pass
            except Exception:
                log.exception("load snapshot")
        if chosen:
            self.last_sig = self._sig(chosen) if self.snap is not None else None

    @staticmethod
    def _sig(path: str) -> tuple | None:
        try:
            st = os.stat(path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _set_snap(self, snap: dict) -> None:
        if snap.get("leagues"):
            snap["leagues"] = {int(k): v for k, v in snap["leagues"].items()}
        if snap.get("clubs"):
            snap["clubs"] = {int(k): v for k, v in snap["clubs"].items()}
        # Heavy detail-only fields stay in SQLite and are fetched on demand (lazy detail),
        # which roughly halves the server's resident memory.
        for p in snap.get("players") or []:
            store._slim_player(p)
        for s in snap.get("staff") or []:
            store._slim_staff(s)
        snap["players_by_uid"] = {p["uid"]: p for p in snap["players"]}
        snap["staff_by_uid"] = {s["uid"]: s for s in snap["staff"]}
        # Recompute staff scores on load so older snapshots pick up formula fixes
        # (v1.6) without re-parsing the save; attrs/job_ratings are kept in the slim records.
        try:
            from . import scoring as _scoring
            for _s in snap["staff"]:
                _scoring.compute_staff_scores(_s)
        except Exception:
            log.exception("recompute staff scores")
        pbc = defaultdict(list)
        for p in snap["players"]:
            if p.get("club_uid"):
                pbc[p["club_uid"]].append(p)
        snap["players_by_club"] = pbc
        # players loaned OUT to another club stay owned by the parent club (contract club);
        # save-side they sit in the borrowing club's squad, so index them by loan parent
        lob = defaultdict(list)
        for p in snap["players"]:
            pu = p.get("loan_parent_uid")
            if p.get("on_loan") and pu and p.get("club_uid") != pu:
                lob[pu].append(p)
        snap["loan_out_by_club"] = lob
        sbc = defaultdict(list)
        for s in snap["staff"]:
            if s.get("club_uid"):
                sbc[s["club_uid"]].append(s)
        snap["staff_by_club"] = sbc
        # national sides the manager also runs: pools + per-team tactics
        tbc: dict = {}
        if snap.get("managed") and snap["managed"].get("club_uid") in (snap.get("clubs") or {}):
            tbc[snap["managed"]["club_uid"]] = snap.get("tactics") or []
        nat_teams = snap.get("national_teams") or []
        for nt in nat_teams:
            nid = nt.get("club_uid")
            if nid is None:
                continue
            pool = []
            for u in (nt.get("squad_uids") or nt.get("pool_uids") or []):
                p = snap["players_by_uid"].get(u)
                if p is not None:
                    pool.append(p)
            if pool:
                snap["players_by_club"][nid] = pool
            tbc[nid] = nt.get("tactics") or []
        snap["tactics_by_club"] = tbc
        if not snap.get("managed_teams"):
            m = snap.get("managed") or {}
            cl = (snap.get("clubs") or {}).get(m.get("club_uid")) if m else None
            mt = []
            if cl:
                mt.append({"id": f"club:{cl['uid']}", "kind": "club", "club_uid": cl["uid"], "team_id": None,
                           "name": cl.get("name_zh") or "", "short": cl.get("short_zh") or "",
                           "league": "", "is_national": False})
            snap["managed_teams"] = mt
        snap.setdefault("national_teams", [])
        snap.setdefault("changes", {"available": False})
        snap.setdefault("staff_job_cache", {})
        # v1.12: active transfer/loan offers indexed by player uid
        offers_by_uid: dict[int, list[dict]] = {}
        for o in snap.get("offers") or []:
            offers_by_uid.setdefault(o.get("player_uid"), []).append(o)
        snap["offers_by_uid"] = offers_by_uid
        self.snap = snap

    def image_uid(self, kind: str, uid: int) -> int | None:
        """Map a snapshot record uid to the game Unique ID used by graphics packs.

        fmsave's `Player.uid` / `Staff.uid` is the id of the person stored just before
        the record, not the game's Unique ID; face packs are named by `unique_id`
        (same for clubs: crests use `Club.unique_id`). Unknown ids are passed through
        so callers that already hold a Unique ID keep working.
        """
        snap = self.snap
        if not snap:
            return uid
        if kind == "face":
            rec = (snap.get("players_by_uid") or {}).get(uid) or (snap.get("staff_by_uid") or {}).get(uid)
            if rec is not None:
                return rec.get("unique_id")
            return uid
        if kind == "club":
            rec = (snap.get("clubs") or {}).get(uid)
            if rec is not None:
                return rec.get("unique_id")
            return uid
        return uid

    # ------------------------------------------------------------------ refresh
    def _set_refresh(self, running: bool, stage: str, pct: int, error: str | None, trigger: str | None) -> None:
        with self.lock:
            self.refresh = {
                "running": running, "stage": stage, "pct": pct, "error": error, "trigger": trigger,
                "started_at": self.refresh.get("started_at") if running else None,
            }
        self.notify("status", self.status())

    def start_refresh(self, trigger: str = "manual") -> bool:
        with self.lock:
            if self.refresh["running"]:
                return False
            self.refresh = {"running": True, "stage": "准备刷新", "pct": 0, "error": None, "trigger": trigger,
                            "started_at": datetime.now().isoformat(timespec="seconds")}
        threading.Thread(target=self._refresh_worker, args=(trigger,), name="scout-refresh", daemon=True).start()
        self.notify("status", self.status())
        return True

    def _refresh_worker(self, trigger: str) -> None:
        tmp = None
        sp = self.settings.get("save_path")
        try:
            if not sp or not Path(sp).exists():
                raise RuntimeError("未找到存档文件，请在设置中选择存档")
            sig_start = self._sig(sp)

            def prog(stage: str, pct: int) -> None:
                self._set_refresh(True, stage, pct, None, trigger)

            self._set_refresh(True, "复制存档快照", 1, None, trigger)
            tmp, sha = copy_save_to_temp(sp)
            progress_cb = lambda stage, pct: prog(stage, min(96, pct))  # noqa: E731
            snap = ingest_save(tmp, progress=progress_cb, source_path=sp)
            prog("写入快照", 97)
            prev_id, prev_min = store.load_prev_min()
            snap_id, changes, meta = store.save_snapshot(snap, sha, prev_min, "refresh" if prev_id else "initial")
            snap["id"] = snap_id
            snap["created_at"] = meta.get("ingested_at") or datetime.now().isoformat(timespec="seconds")
            snap["changes"] = changes
            snap["save_sha"] = sha
            snap["meta"] = meta
            with self.lock:
                self._set_snap(snap)
                self.pending = None
                self.snap_sig = sig_start
                self.last_sig = sig_start
            log.info("refresh done: snap=%s date=%s players=%s staff=%s in %ss", snap_id, meta.get("game_date"),
                     meta["counts"]["players"], meta["counts"]["staff"], meta.get("duration_s"))
            self._set_refresh(False, "完成", 100, None, trigger)
            self.notify("data", {"version": snap_id, "game_date": meta.get("game_date")})
        except Exception as e:
            log.exception("refresh failed")
            self._set_refresh(False, "失败", 0, str(e), trigger)
        finally:
            if tmp is not None:
                try:
                    Path(tmp).unlink(missing_ok=True)
                except OSError:
                    pass

    def _watch_loop(self) -> None:
        while not self._stop:
            try:
                time.sleep(max(2, int(self.settings.get("poll_interval", 5))))
                with self.lock:
                    sp = self.settings.get("save_path")
                    running = self.refresh["running"]
                    snap = self.snap
                    mode = self.settings.get("refresh_mode", "month")
                if not sp or running or not os.path.exists(sp):
                    continue
                sig = self._sig(sp)
                if sig is None:
                    continue
                if self.last_sig is None:
                    self.last_sig = sig
                    continue
                if sig == self.last_sig:
                    continue
                self.last_sig = sig
                if snap is None:
                    self.start_refresh("auto")
                    continue
                if mode == "always":
                    self.start_refresh("auto-save")
                    continue
                try:
                    gd = read_game_date(sp)
                except Exception:
                    continue
                cur_month = (snap.get("game_date") or "")[:7]
                new_month = (gd or "")[:7]
                if mode == "month" and new_month and new_month != cur_month:
                    self.start_refresh("auto-month")
                else:
                    self.pending = {"game_date": gd, "detected_at": datetime.now().isoformat(timespec="seconds"), "mode": mode}
                    self.notify("status", self.status())
            except Exception:
                log.exception("watch loop")
                time.sleep(3)

    # ------------------------------------------------------------------ actions
    def select_save(self, path: str) -> dict:
        if not Path(path).exists():
            raise ValueError("存档不存在")
        with self.lock:
            self.settings["save_path"] = path
            self.pending = None
            self.last_sig = None
        self._save_settings()
        # load matching cached snapshot if available
        latest = store.latest_meta()
        if latest and _norm(latest.get("save_path")) == _norm(path):
            snap = store.load_snapshot(latest["id"])
            if snap:
                with self.lock:
                    self._set_snap(snap)
                self.snap_sig = self._sig(path)
                self.last_sig = self.snap_sig
                self.notify("data", {"version": snap["id"], "game_date": snap.get("game_date")})
                return {"loaded_from_cache": True}
        with self.lock:
            self.snap = None if (self.snap and _norm(self.snap.get("save_path") or "") != _norm(path)) else self.snap
        self.start_refresh("select-save")
        return {"loaded_from_cache": False}

    def update_settings(self, patch: dict) -> dict:
        with self.lock:
            for k in ("refresh_mode", "poll_interval", "theme", "default_preset", "star_scope"):
                if k in patch and patch[k] is not None:
                    if k == "refresh_mode" and patch[k] not in VALID_MODES:
                        continue
                    if k == "theme" and patch[k] not in VALID_THEMES:
                        continue
                    if k == "poll_interval":
                        try:
                            self.settings[k] = max(2, min(60, int(patch[k])))
                        except Exception:
                            pass
                        continue
                    self.settings[k] = patch[k]
        self._save_settings()
        self.notify("status", self.status())
        return self.settings

    # watchlist
    def watchlist_add(self, item: dict) -> dict:
        uid = str(item["uid"])
        now = datetime.now().isoformat(timespec="seconds")
        with self.lock:
            cur = self.watchlist["items"].get(uid)
            if cur:
                cur.update({k: item[k] for k in ("group", "note", "priority") if k in item})
            else:
                self.watchlist["items"][uid] = {
                    "uid": item["uid"], "type": item.get("type", "player"),
                    "group": item.get("group", "默认"), "note": item.get("note", ""),
                    "priority": item.get("priority", 0), "added_at": now,
                }
            self._save_watchlist()
        self.notify("status", self.status())
        return self.watchlist["items"][uid]

    def watchlist_remove(self, uid) -> None:
        with self.lock:
            self.watchlist["items"].pop(str(uid), None)
            self._save_watchlist()
        self.notify("status", self.status())

    def watchlist_get(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.watchlist, ensure_ascii=False))

    # SSE
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self.lock:
            self.subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.subs:
                self.subs.remove(q)

    def notify(self, event: str, payload) -> None:
        msg = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
        with self.lock:
            subs = list(self.subs)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        with self.lock:
            snap = self.snap
            refresh = dict(self.refresh)
            pending = self.pending
        out = {
            "app_version": APP_VERSION,
            "has_data": snap is not None,
            "data_version": snap.get("id") if snap else None,
            "refresh": refresh,
            "refresh_mode": self.settings.get("refresh_mode"),
            "poll_interval": self.settings.get("poll_interval"),
            "pending_new_save": pending,
            "saves": self.list_saves(),
            "save_path": self.settings.get("save_path"),
            "theme": self.settings.get("theme"),
            "default_preset": self.settings.get("default_preset"),
            "star_scope": self.settings.get("star_scope"),
            "games_dir": str(self.games_dir),
        }
        try:
            from . import overlay as _overlay

            out["overlay"] = _overlay.info()
        except Exception:
            out["overlay"] = {"enabled": False}
        if snap:
            meta = snap["meta"]
            out.update({
                "save_name": meta.get("save_name"),
                "game_date": meta.get("game_date") or snap.get("game_date"),
                "build": meta.get("build"),
                "db_version": meta.get("db_version"),
                "data_updated_at": snap.get("created_at") or meta.get("ingested_at"),
                "counts": meta.get("counts"),
                "warnings": meta.get("warnings") or [],
                "budget": snap.get("budget"),
                "managed": snap.get("managed"),
                "managed_teams": snap.get("managed_teams") or [],
                "changes_summary": (meta.get("changes_summary") or {}),
                "leagues": [{"id": g["id"], "name": g["name"], "short": g["short"], "club_count": g["club_count"], "avg_ca": g.get("avg_ca")}
                            for g in (snap.get("leagues") or {}).values()],
                "n_players_active": sum(1 for p in snap["players"] if p.get("active")),
                "n_staff": len(snap["staff"]),
            })
        return out

    def stop(self) -> None:
        self._stop = True
        try:
            housekeeping.cleanup_tmp(max_age=0.0)
            housekeeping.cleanup_temp_files()
        except Exception:
            pass
