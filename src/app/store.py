"""SQLite persistence for snapshots, history and month-to-month diffs."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import zlib
from datetime import datetime
from pathlib import Path

from .paths import SCOUT_DB, KEEP_SNAPSHOTS

_lock = threading.Lock()
_j = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":"))  # noqa: E731

# Heavy player fields that are only needed by the detail / compare views.  They stay in
# SQLite (compressed) and are lazily fetched on demand, which keeps the in-memory
# snapshot roughly 2x smaller; the stored snapshot is unchanged functionally.
PLAYER_DETAIL_KEYS = ("attrs", "season", "personality", "traits", "role_pos", "top_roles")
# Staff fields kept only in SQLite (not needed by list/ranking views)
STAFF_DETAIL_KEYS = ("preferences", "personality", "scouting_knowledge")
COMPRESS_LEVEL = 6
TAGS_VERSION = 4


def _dump_blob(obj) -> bytes:
    """Serialize a snapshot record as zlib-compressed JSON (5-8x smaller on disk)."""
    return zlib.compress(_j(obj).encode("utf-8"), COMPRESS_LEVEL)


def _intern_dict(pairs):
    """object_pairs_hook that interns keys: role/position/attr key strings are shared by
    tens of thousands of records, so interning cuts Python string overhead noticeably."""
    d = {}
    for k, v in pairs:
        d[sys.intern(k) if type(k) is str else k] = v
    return d


def _load_blob(blob, intern_keys: bool = False):
    """Load a JSON record stored either as compressed BLOB (new) or TEXT (legacy)."""
    if isinstance(blob, (bytes, bytearray, memoryview)):
        raw = zlib.decompress(bytes(blob)).decode("utf-8")
    else:
        raw = blob
    if intern_keys:
        return json.loads(raw, object_pairs_hook=_intern_dict)
    return json.loads(raw)


def _migrate_compress(con: sqlite3.Connection) -> None:
    """One-time in-place compression of an existing legacy TEXT snapshot database."""
    try:
        row = con.execute("SELECT typeof(json) FROM players LIMIT 1").fetchone()
        if not row or row[0] != "text":
            return
        for table in ("players", "staff", "clubs"):
            while True:
                rows = con.execute(
                    f"SELECT snap_id, uid, json FROM {table} WHERE typeof(json)='text' LIMIT 1500"  # noqa: S608
                ).fetchall()
                if not rows:
                    break
                con.executemany(
                    f"UPDATE {table} SET json=? WHERE snap_id=? AND uid=?",  # noqa: S608
                    [(zlib.compress(j.encode("utf-8"), COMPRESS_LEVEL), sid, uid) for sid, uid, j in rows],
                )
                con.commit()
        rows = con.execute("SELECT snap_id, key, json FROM aux WHERE typeof(json)='text'").fetchall()
        if rows:
            con.executemany(
                "UPDATE aux SET json=? WHERE snap_id=? AND key=?",
                [(zlib.compress(j.encode("utf-8"), COMPRESS_LEVEL), sid, k) for sid, k, j in rows],
            )
            con.commit()
        try:
            con.execute("VACUUM")
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        con.commit()
    except Exception:
        # migration is best-effort; legacy TEXT rows remain readable via _load_blob
        try:
            con.rollback()
        except Exception:
            pass


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(SCOUT_DB, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    return con


def init_db() -> None:
    con = _connect()
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS snaps(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            game_date TEXT,
            save_path TEXT,
            save_sha TEXT,
            meta_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS players(snap_id INTEGER, uid INTEGER, json TEXT, PRIMARY KEY(snap_id, uid));
        CREATE TABLE IF NOT EXISTS staff(snap_id INTEGER, uid INTEGER, json TEXT, PRIMARY KEY(snap_id, uid));
        CREATE TABLE IF NOT EXISTS clubs(snap_id INTEGER, uid INTEGER, json TEXT, PRIMARY KEY(snap_id, uid));
        CREATE TABLE IF NOT EXISTS aux(snap_id INTEGER, key TEXT, json TEXT, PRIMARY KEY(snap_id, key));
        CREATE TABLE IF NOT EXISTS player_min(
            snap_id INTEGER, uid INTEGER, ca INTEGER, pa INTEGER, club_uid INTEGER, value INTEGER, age INTEGER, active INTEGER,
            PRIMARY KEY(snap_id, uid)
        );
        """
    )
    con.commit()
    try:
        _migrate_compress(con)
    except Exception:
        pass
    try:
        _prune_history(con)
    except Exception:
        pass
    con.close()


def _prune_history(con: sqlite3.Connection) -> None:
    """Trim old snapshot history rows (keeps only the newest KEEP_SNAPSHOTS)."""
    ids = [r[0] for r in con.execute("SELECT id FROM snaps ORDER BY id DESC").fetchall()]
    old = ids[KEEP_SNAPSHOTS:]
    if not old:
        return
    for sid in old:
        for t in ("player_min", "players", "staff", "clubs", "aux"):
            con.execute(f"DELETE FROM {t} WHERE snap_id=?", (sid,))  # noqa: S608
        con.execute("DELETE FROM snaps WHERE id=?", (sid,))
    con.commit()
    try:
        con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass


def compute_changes(players: list[dict], prev_min: dict[int, tuple] | None) -> dict:
    """Compare current players with the previous snapshot's minimal rows."""
    if not prev_min:
        return {"available": False}
    cur = {}
    changed: dict[str, dict] = {}
    for p in players:
        uid = p["uid"]
        cur[uid] = (p.get("ca"), p.get("pa"), p.get("club_uid"), p.get("value"), p.get("age"), 1 if p.get("active") else 0)
    for uid, row in cur.items():
        prev = prev_min.get(uid)
        if prev is None:
            continue
        ca, pa, club, value, age, _act = row
        pca, ppa, pclub, pvalue, page, _pact = prev
        d = {}
        if ca is not None and pca is not None and ca != pca:
            d["ca"] = ca - pca
            d["ca_now"] = ca
        if pa is not None and ppa is not None and pa != ppa:
            d["pa"] = pa - ppa
            d["pa_now"] = pa
        if club != pclub:
            d["club_moved"] = 1
            d["club_from"] = pclub
            d["club_to"] = club
        if value is not None and pvalue is not None and value != pvalue:
            d["value"] = value - pvalue
        if d:
            changed[str(uid)] = d
    removed = sum(1 for uid in prev_min if uid not in cur)
    new = sum(1 for uid in cur if uid not in prev_min)
    return {"available": True, "players": changed, "removed": removed, "new": new}


def save_snapshot(snap: dict, save_sha: str, prev_min: dict[int, tuple] | None, source_save: str) -> int:
    """Persist a snapshot atomically; returns new snap id."""
    meta = dict(snap["meta"])
    changes = compute_changes(snap["players"], prev_min)
    meta["changes_summary"] = {
        "available": changes.get("available", False),
        "ca_changed": sum(1 for v in (changes.get("players") or {}).values() if "ca" in v),
        "pa_changed": sum(1 for v in (changes.get("players") or {}).values() if "pa" in v),
        "moved": sum(1 for v in (changes.get("players") or {}).values() if v.get("club_moved")),
        "new": changes.get("new", 0),
        "removed": changes.get("removed", 0),
    }
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        con = _connect()
        try:
            cur = con.cursor()
            cur.execute(
                "INSERT INTO snaps(created_at, game_date, save_path, save_sha, meta_json) VALUES (?,?,?,?,?)",
                (now, meta.get("game_date"), str(snap["meta"].get("save_path")), save_sha, _j(meta)),
            )
            snap_id = cur.lastrowid
            cur.executemany(
                "INSERT INTO players(snap_id, uid, json) VALUES (?,?,?)",
                ((snap_id, p["uid"], _dump_blob(p)) for p in snap["players"]),
            )
            cur.executemany(
                "INSERT INTO staff(snap_id, uid, json) VALUES (?,?,?)",
                ((snap_id, s["uid"], _dump_blob(s)) for s in snap["staff"]),
            )
            cur.executemany(
                "INSERT INTO clubs(snap_id, uid, json) VALUES (?,?,?)",
                ((snap_id, int(u), _dump_blob(c)) for u, c in snap["clubs"].items()),
            )
            aux = {
                "leagues": snap["leagues"],
                "tactics": snap["tactics"],
                "budget": snap["budget"],
                "managed": snap["managed"],
                "managed_teams": snap.get("managed_teams") or [],
                "national_teams": snap.get("national_teams") or [],
                "fixtures": snap.get("fixtures") or [],
                "offers": snap.get("offers") or [],
                "changes": changes,
                "source_save": source_save,
            }
            cur.executemany(
                "INSERT INTO aux(snap_id, key, json) VALUES (?,?,?)",
                ((snap_id, k, _dump_blob(v)) for k, v in aux.items()),
            )
            cur.executemany(
                "INSERT INTO player_min(snap_id, uid, ca, pa, club_uid, value, age, active) VALUES (?,?,?,?,?,?,?,?)",
                ((snap_id, p["uid"], p.get("ca"), p.get("pa"), p.get("club_uid"), p.get("value"), p.get("age"),
                  1 if p.get("active") else 0) for p in snap["players"]),
            )
            con.commit()
            # Keep only the newest FULL snapshot; older snapshots keep just metadata + player_min
            # (used for month-to-month diffs and CA trajectories).  Rows are zlib-compressed,
            # so a full snapshot is ~45 MB instead of ~220 MB.
            freed = con.execute("SELECT COUNT(*) FROM players WHERE snap_id<>?", (snap_id,)).fetchone()[0]
            if freed:
                for t in ("players", "staff", "clubs", "aux"):
                    con.execute(f"DELETE FROM {t} WHERE snap_id<>?", (snap_id,))  # noqa: S608
            ids = [r[0] for r in con.execute("SELECT id FROM snaps ORDER BY id DESC").fetchall()]
            for old in ids[KEEP_SNAPSHOTS:]:
                for t in ("player_min", "players", "staff", "clubs", "aux"):
                    con.execute(f"DELETE FROM {t} WHERE snap_id=?", (old,))  # noqa: S608
                con.execute("DELETE FROM snaps WHERE id=?", (old,))
            con.commit()
            if freed:
                try:
                    con.execute("VACUUM")
                except Exception:
                    pass
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            return snap_id, changes, meta
        finally:
            con.close()


def _aux(con: sqlite3.Connection, snap_id: int) -> dict:
    return {k: _load_blob(v) for k, v in con.execute("SELECT key, json FROM aux WHERE snap_id=?", (snap_id,))}


def _slim_player(d: dict) -> dict:
    for k in PLAYER_DETAIL_KEYS:
        d.pop(k, None)
    return d


def _slim_staff(d: dict) -> dict:
    for k in STAFF_DETAIL_KEYS:
        d.pop(k, None)
    return d


def migrate_tags(snap_id: int, con: sqlite3.Connection, meta: dict) -> int:
    """Recompute player tags in place for snapshots written by older tag rules (v1.7).

    Full player detail (attrs / season / personality) lives in the compressed SQLite rows,
    so the migration can run without re-parsing the save file.  Runs once per snapshot.
    """
    from . import scoring

    # managed club is stored under aux(key='managed') in current schema; fall back to meta
    managed_uid = (meta.get("managed") or {}).get("club_uid")
    managed_nation = None
    try:
        row_m = con.execute("SELECT json FROM aux WHERE snap_id=? AND key='managed'", (snap_id,)).fetchone()
        if row_m:
            m = _load_blob(row_m[0]) or {}
            managed_uid = m.get("club_uid") or managed_uid
        if managed_uid is not None:
            row_c = con.execute("SELECT json FROM clubs WHERE snap_id=? AND uid=?", (snap_id, int(managed_uid))).fetchone()
            if row_c:
                managed_nation = (_load_blob(row_c[0]) or {}).get("nation_id")
    except Exception:
        pass
    rows = con.execute("SELECT uid, json FROM players WHERE snap_id=?", (snap_id,)).fetchall()
    upd = []
    for uid, blob in rows:
        rec = _load_blob(blob)
        if not isinstance(rec, dict):
            continue
        old = list(rec.get("tags") or [])
        rec["_superstar"] = ("同档超模" in old) or ("同级顶尖" in old)
        # youth qualification flags (v1.8): derive for snapshots written before the fields existed
        if "hg_club" not in rec:
            rec["hg_club"] = bool(managed_uid is not None and managed_uid in (rec.get("home_grown_clubs") or []))
        if "hg_nation" not in rec:
            rec["hg_nation"] = bool(managed_nation is not None and managed_nation in (rec.get("home_grown_nations") or []))
        try:
            rec["tags"] = scoring.compute_tags(rec, managed_uid)
        except Exception:
            continue
        rec.pop("_superstar", None)
        upd.append((_dump_blob(rec), snap_id, uid))
    if upd:
        con.executemany("UPDATE players SET json=? WHERE snap_id=? AND uid=?", upd)
    meta["tags_version"] = TAGS_VERSION
    con.execute("UPDATE snaps SET meta_json=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), snap_id))
    con.commit()
    return len(upd)


def load_snapshot(snap_id: int, slim: bool = True) -> dict | None:
    con = _connect()
    try:
        row = con.execute("SELECT id, created_at, game_date, save_path, save_sha, meta_json FROM snaps WHERE id=?", (snap_id,)).fetchone()
        if not row:
            return None
        # only the newest snapshot keeps full player/staff/club rows
        newest = con.execute("SELECT MAX(id) FROM snaps").fetchone()[0]
        if newest is not None and int(snap_id) != int(newest):
            return None
        meta = json.loads(row[5])
        if int(meta.get("tags_version") or 0) < TAGS_VERSION:
            migrate_tags(snap_id, con, meta)
        if slim:
            players = [_slim_player(_load_blob(v, intern_keys=True)) for (v,) in con.execute("SELECT json FROM players WHERE snap_id=?", (snap_id,))]
        else:
            players = [_load_blob(v) for (v,) in con.execute("SELECT json FROM players WHERE snap_id=?", (snap_id,))]
        if slim:
            staff = [_slim_staff(_load_blob(v, intern_keys=True)) for (v,) in con.execute("SELECT json FROM staff WHERE snap_id=?", (snap_id,))]
        else:
            staff = [_load_blob(v) for (v,) in con.execute("SELECT json FROM staff WHERE snap_id=?", (snap_id,))]
        clubs = {int(u): _load_blob(v, intern_keys=True) for u, v in con.execute("SELECT uid, json FROM clubs WHERE snap_id=?", (snap_id,))}
        aux = _aux(con, snap_id)
        return {
            "id": snap_id,
            "created_at": row[1],
            "game_date": row[2],
            "save_path": row[3],
            "save_sha": row[4],
            "meta": meta,
            "players": players,
            "staff": staff,
            "clubs": clubs,
            **aux,
        }
    finally:
        con.close()


def player_full(snap_id: int | None, uid: int) -> dict | None:
    """Fetch the complete stored player record (incl. attrs/season/traits) from SQLite."""
    if not snap_id:
        return None
    con = _connect()
    try:
        row = con.execute("SELECT json FROM players WHERE snap_id=? AND uid=?", (int(snap_id), int(uid))).fetchone()
        return _load_blob(row[0]) if row else None
    finally:
        con.close()


def staff_full(snap_id: int | None, uid: int) -> dict | None:
    if not snap_id:
        return None
    con = _connect()
    try:
        row = con.execute("SELECT json FROM staff WHERE snap_id=? AND uid=?", (int(snap_id), int(uid))).fetchone()
        return _load_blob(row[0]) if row else None
    finally:
        con.close()


def players_full_many(snap_id: int | None, uids) -> dict[int, dict]:
    """Bulk variant of `player_full` using one connection (used by the training view)."""
    if not snap_id or not uids:
        return {}
    uids = [int(u) for u in uids]
    con = _connect()
    try:
        out: dict[int, dict] = {}
        for i in range(0, len(uids), 150):
            chunk = uids[i:i + 150]
            marks = ",".join("?" * len(chunk))
            rows = con.execute(
                f"SELECT uid, json FROM players WHERE snap_id=? AND uid IN ({marks})",  # noqa: S608
                (int(snap_id), *chunk),
            ).fetchall()
            for uid, blob in rows:
                out[int(uid)] = _load_blob(blob)
        return out
    finally:
        con.close()


def latest_meta() -> dict | None:
    con = _connect()
    try:
        row = con.execute("SELECT id, created_at, game_date, save_path, save_sha, meta_json FROM snaps ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return None
        return {"id": row[0], "created_at": row[1], "game_date": row[2], "save_path": row[3], "save_sha": row[4],
                "meta": json.loads(row[5])}
    finally:
        con.close()


def load_prev_min() -> tuple[int | None, dict[int, tuple]]:
    """Return (prev_snap_id, {uid: min-row}) for the latest persisted snapshot."""
    con = _connect()
    try:
        row = con.execute("SELECT id FROM snaps ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return None, {}
        sid = row[0]
        out = {}
        for uid, ca, pa, club, value, age, active in con.execute(
            "SELECT uid, ca, pa, club_uid, value, age, active FROM player_min WHERE snap_id=?", (sid,)
        ):
            out[uid] = (ca, pa, club, value, age, active)
        return sid, out
    finally:
        con.close()


def list_snaps() -> list[dict]:
    con = _connect()
    try:
        out = []
        for sid, created, gd, sp, meta_json in con.execute(
            "SELECT id, created_at, game_date, save_path, meta_json FROM snaps ORDER BY id DESC"
        ):
            m = json.loads(meta_json)
            out.append({"id": sid, "created_at": created, "game_date": gd, "save_path": sp,
                        "save_name": m.get("save_name"), "changes_summary": m.get("changes_summary")})
        return out
    finally:
        con.close()


def prune_all_but_latest() -> None:
    con = _connect()
    try:
        row = con.execute("SELECT id FROM snaps ORDER BY id DESC LIMIT 1 OFFSET 1").fetchone()
        if not row:
            return
        cutoff = row[0]
        for t in ("players", "staff", "clubs", "aux", "player_min"):
            con.execute(f"DELETE FROM {t} WHERE snap_id<=?", (cutoff,))  # noqa: S608
        con.execute("DELETE FROM snaps WHERE id<=?", (cutoff,))
        con.commit()
    finally:
        con.close()


def clear_all() -> None:
    con = _connect()
    try:
        for t in ("players", "staff", "clubs", "aux", "player_min", "snaps"):
            con.execute(f"DELETE FROM {t}")  # noqa: S608
        con.commit()
    finally:
        con.close()


def db_size() -> int:
    total = 0
    for p in (SCOUT_DB, Path(str(SCOUT_DB) + "-wal"), Path(str(SCOUT_DB) + "-shm")):
        if p.exists():
            total += p.stat().st_size
    return total


def player_history(uid: int) -> list[dict]:
    con = _connect()
    try:
        rows = con.execute(
            """SELECT s.id, s.game_date, m.ca, m.pa, m.club_uid, m.value, m.age
               FROM player_min m JOIN snaps s ON s.id = m.snap_id
               WHERE m.uid=? ORDER BY s.id""",
            (uid,),
        ).fetchall()
        return [{"snap_id": r[0], "game_date": r[1], "ca": r[2], "pa": r[3], "club_uid": r[4], "value": r[5], "age": r[6]}
                for r in rows]
    finally:
        con.close()
