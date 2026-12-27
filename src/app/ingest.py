"""Parse an FM27 save with the vendored fmsave into normalized structures."""
from __future__ import annotations

import dataclasses
import json
import re
import sys
import time
import warnings
from datetime import date, datetime
from pathlib import Path

from .paths import VENDOR_DIR, APP_VERSION, SCHEMA_VERSION, CONFIG_DIR
from . import names, scoring

if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

import fmsave  # noqa: E402

warnings.filterwarnings("ignore")

try:
    _NATIONS_PATH = CONFIG_DIR / "nations_zh.json"
    NATIONS_ZH: dict[int, str] = (
        {int(k): v for k, v in json.loads(_NATIONS_PATH.read_text(encoding="utf-8")).items()}
        if _NATIONS_PATH.exists() else {}
    )
except Exception:
    NATIONS_ZH = {}

_TEAM_AGE_RE = re.compile(r"(\d{2})\s*岁以下|U\s*(\d{2})", re.I)


def _team_label(slot: int, comp_names: list[str]) -> str:
    """Human label for a club squad slot (一线队 / U21 / U18 / 预备队 …).

    Age-group labels are inferred from the competitions the team plays (e.g. an English
    side in the "21岁以下超级联赛" is U21).  Clubs whose fixtures name no age group fall
    back to conventional reserve/youth wording instead of guessing an age.
    """
    if slot == 0:
        return "一线队"
    ages: list[int] = []
    for nm in comp_names:
        for m in _TEAM_AGE_RE.finditer(nm or ""):
            try:
                v = int(m.group(1) or m.group(2))
            except Exception:
                continue
            if 13 <= v <= 23:
                ages.append(v)
    if ages:
        counts: dict[int, int] = {}
        for a in ages:
            counts[a] = counts.get(a, 0) + 1
        return f"U{max(counts, key=lambda a: (counts[a], -a))}"
    if slot == 1:
        return "预备队"
    if slot == 2:
        return "青年队"
    return f"梯队 {slot + 1}"


POS_FROM_SAVE = {
    "goalkeeper": "GK",
    "defender_left": "DL",
    "defender_centre": "DC",
    "defender_right": "DR",
    "wing_back_left": "WBL",
    "wing_back_right": "WBR",
    "wingback_left": "WBL",
    "wingback_right": "WBR",
    "defensive_midfielder": "DM",
    "midfielder_left": "ML",
    "midfielder_centre": "MC",
    "midfielder_right": "MR",
    "attacking_midfielder_left": "AML",
    "attacking_midfielder_centre": "AMC",
    "attacking_midfielder_right": "AMR",
    "striker_centre": "ST",
    "striker_left": "ST",
    "striker_right": "ST",
    "unknown": None,
}

MENTALITY_ZH = {
    "very_defensive": "极度防守", "defensive": "防守", "cautious": "谨慎", "balanced": "平衡",
    "positive": "积极", "attacking": "进攻", "very_attacking": "全力进攻",
}

SEASON_FIELDS = [
    "starts", "substitute_appearances", "minutes", "rated_appearances", "average_rating",
    "player_of_the_match", "goals", "assists", "expected_goals", "expected_assists",
    "shots", "shots_on_target", "key_passes", "progressive_passes", "passes_attempted",
    "passes_completed", "dribbles", "tackles_completed", "interceptions", "pressures_completed",
    "aerial_challenges_attempted", "headers_won", "yellow_cards", "red_cards", "clean_sheets",
]


def _name_of(v) -> str | None:
    if v is None:
        return None
    lab = getattr(v, "label", v)
    n = getattr(lab, "name", None)
    if n is not None:
        return str(n).lower()
    s = str(lab)
    if "." in s:
        s = s.split(".")[-1]
    return s.lower()


def _iso(d) -> str | None:
    if d is None:
        return None
    if isinstance(d, (date, datetime)):
        return d.isoformat()[:10]
    return str(d)


def _num(v, default=None):
    if v is None:
        return default
    try:
        return float(v)
    except Exception:
        return default


def _clean_comp_candidate(name: str) -> bool:
    """Return True if the competition name looks like a senior domestic league."""
    if not name:
        return False
    bad = ("岁以下", "u19", "u21", "u18", "u20", "青年", "预备", "友谊", "杯", "欧冠", "欧联", "欧洲联赛",
           "联盟杯", "亚冠", "解放者", "世界杯", "欧洲杯", "预选", "锦标赛", "奥运会", "季前", "联赛杯",
           "超级杯", "社区盾", "国际杯", "欧会", "南美", "北美", "加勒比", "亚洲", "非洲", "女", "欧国", "协会")
    low = name.lower()
    if any(b in low for b in bad):
        return False
    return "联赛" in name or "甲级" in name or "乙级" in name or "超级" in name or "冠军" in name


def _tactic_dict(t) -> dict:
    """Convert an fmsave Tactic row (club or national block) into the snapshot format."""
    slots = []
    for sl in t.slots:
        pos_raw = None
        for src in (sl.in_possession_positions, sl.out_of_possession_positions):
            if src:
                pos_raw = _name_of(src[0])
                break
        pos_code = POS_FROM_SAVE.get(pos_raw or "unknown")
        role_in_raw = sl.in_possession_role
        role_out_raw = sl.out_of_possession_role
        rk_in = scoring.resolve_role(role_in_raw)
        slots.append({
            "number": sl.number,
            "pos": pos_code,
            "pos_raw": pos_raw,
            "role_in": rk_in,
            "role_in_raw": role_in_raw,
            "role_out": scoring.resolve_role(role_out_raw),
            "role_out_raw": role_out_raw,
            "role_zh": scoring.ROLE_BY_KEY[rk_in]["label"] if rk_in else None,
        })
    m = re.search(r"(\d)\s*[-–]\s*(\d)\s*[-–]\s*(\d)(?:\s*[-–]\s*(\d))?", t.name or "")
    digits = [int(x) for x in m.groups() if x] if m else None
    known_def = sum(1 for sl in slots if sl["pos"] in ("DL", "DC", "DR", "WBL", "WBR"))
    unknown_slots = [sl for sl in slots if sl["pos"] is None]
    if digits and unknown_slots:
        need = max(0, digits[0] - known_def)
        dc_count = sum(1 for sl in slots if sl["pos"] == "DC")
        order = ["WBL", "WBR", "DL", "DR"] if dc_count >= 3 else ["DL", "DR", "WBL", "WBR"]
        for sl, code in zip(unknown_slots, order[:need]):
            sl["pos"] = code
            sl["pos_filled"] = True
    for sl in slots:
        sl["pos_zh"] = scoring.POSITIONS.get(sl["pos"] or "", "未知")
    def_cnt = sum(1 for sl in slots if sl["pos"] in ("DL", "DC", "DR", "WBL", "WBR"))
    mid_cnt = sum(1 for sl in slots if sl["pos"] in ("DM", "ML", "MC", "MR"))
    att_cnt = sum(1 for sl in slots if sl["pos"] in ("AML", "AMC", "AMR"))
    st_cnt = sum(1 for sl in slots if sl["pos"] == "ST")
    computed = [x for x in (def_cnt, mid_cnt, att_cnt, st_cnt) if x > 0]
    formation = "-".join(str(x) for x in computed) if computed else ""
    if digits and not any(sl.get("pos_filled") for sl in slots) and len(digits) >= 3:
        formation = "-".join(str(x) for x in digits)
    ment = _name_of(t.mentality) or ""
    return {
        "index": t.index,
        "name": t.name or f"战术 {t.index + 1}",
        "style": t.style_name or "",
        "mentality": ment,
        "mentality_zh": MENTALITY_ZH.get(ment, ment),
        "formation": formation,
        "slots": sorted(slots, key=lambda x: x["number"]),
    }


def copy_save_to_temp(save_path: str | Path) -> tuple[Path, str]:
    """Copy the save to a private temp file (retrying if the game writes during the copy).

    Always parse a copy: reading the live file while FM auto-saves raises
    SaveChangedError inside fmsave and partially written files are corrupt.
    """
    import hashlib
    import os
    import time

    from .paths import DATA_DIR

    tmp_dir = DATA_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    src = Path(save_path)
    dst = tmp_dir / f"snap_{os.getpid()}.fm"
    last_err = None
    for _attempt in range(4):
        try:
            st1 = src.stat()
            h = hashlib.sha256()
            with open(src, "rb") as fi, open(dst, "wb") as fo:
                while True:
                    chunk = fi.read(8 << 20)
                    if not chunk:
                        break
                    fo.write(chunk)
                    h.update(chunk)
            st2 = src.stat()
            if st1.st_size == st2.st_size and st1.st_mtime_ns == st2.st_mtime_ns and dst.stat().st_size == st1.st_size:
                return dst, h.hexdigest()
            last_err = "存档在复制期间发生变化"
        except Exception as e:  # pragma: no cover
            last_err = str(e)
        time.sleep(0.7)
    try:
        if dst.exists():
            dst.unlink()
    except OSError:
        pass
    raise RuntimeError(f"无法稳定读取存档（游戏可能正在保存）: {last_err}")


def ingest_save(save_path: str | Path, progress=None, source_path: str | None = None) -> dict:
    """Parse the save and return a snapshot dict (see build_snapshot_fields)."""

    def prog(stage: str, pct: int = 0):
        if progress:
            try:
                progress(stage, pct)
            except Exception:
                pass

    t0 = time.time()
    save_path = Path(save_path)
    prog("读取存档", 2)
    s = fmsave.open(str(save_path))
    info = s.info
    game_date = info.game_date
    gd_iso = _iso(game_date)
    warnings_list: list[str] = []

    # ---------------- managed club -----------------------------------------
    prog("识别执教俱乐部", 4)
    managed_list = list(s.managed_clubs())
    managed = None
    managed_uid = None
    if managed_list:
        m = managed_list[0]
        managed = {
            "club_uid": m.club_uid,
            "club_name": m.club_name,
            "club_short_name": m.club_short_name,
            "manager_name": m.manager_name,
            "manager_staff_uid": m.manager_staff_uid,
        }
        managed_uid = m.club_uid

    # ---------------- clubs -------------------------------------------------
    prog("解析俱乐部", 6)
    clubs: dict[int, dict] = {}
    for c in s.clubs():
        uid = c.uid
        zh_full, zh_short = names.club_zh(c.unique_id, c.name or "", c.short_name or "")
        raw_teams = [t for t in (getattr(c, "teams", None) or ()) if not getattr(t, "is_affiliate", False)]
        if not raw_teams:
            raw_teams = list(getattr(c, "teams", None) or ())
        teams_meta = [{"slot": int(t.slot), "team_id": t.team_id, "label": "一线队" if t.slot == 0 else None}
                      for t in raw_teams if getattr(t, "slot", None) is not None]
        teams_meta.sort(key=lambda x: x["slot"])
        clubs[uid] = {
            "uid": uid,
            "unique_id": c.unique_id,
            "name": c.name or "",
            "short_name": c.short_name or "",
            "name_zh": zh_full,
            "short_zh": zh_short,
            "nation_id": c.nation_id,
            "reputation": c.reputation,
            "last_league_position": c.last_league_position,
            "gender": _name_of(c.gender),
            "teams": teams_meta,
        }

    if managed and managed_uid in clubs:
        managed["club_name"] = clubs[managed_uid]["name_zh"]
        managed["club_short_name"] = clubs[managed_uid]["short_zh"]

    # ---------------- nations (save-local id -> game db id -> Chinese name) -
    nation_db: dict[int, int] = {}
    try:
        for nrow in s.nations():
            try:
                nation_db[int(nrow.nation_id)] = int(nrow.database_id)
            except Exception:
                continue
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"nations: {type(e).__name__}")

    def _nation_zh(nid) -> str | None:
        if nid is None:
            return None
        return NATIONS_ZH.get(nation_db.get(int(nid)))

    managed_nation_id = clubs.get(managed_uid, {}).get("nation_id") if managed_uid in clubs else None

    # ---------------- additional managed teams (national side) --------------
    prog("识别国家队任职", 4)
    national_appts: list[dict] = []
    try:
        if managed_uid is not None:
            from . import national as national_mod
            national_appts = national_mod.manager_national_appointments(s)
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"national_appointments: {type(e).__name__}")

    # ---------------- competitions & league tables -------------------------
    prog("构建联赛与积分榜", 10)
    comps_by_id = {}
    for c in s.competitions():
        comps_by_id[c.id] = c

    # ---------------- club squad labels (U21 / U18 / reserve …) ------------
    multi_team_ids = {t["team_id"] for c in clubs.values() if len(c.get("teams") or []) > 1
                      for t in c["teams"] if t.get("team_id") is not None}
    if multi_team_ids:
        try:
            comps_by_team: dict[int, set[int]] = {}
            for f in s.fixtures():
                cid = f.competition_id
                if cid is None:
                    continue
                for tid in (f.home_team_id, f.away_team_id):
                    if tid in multi_team_ids:
                        comps_by_team.setdefault(tid, set()).add(cid)
            comp_name_cache: dict[int, str] = {}
            for club in clubs.values():
                for t in club.get("teams") or []:
                    slot = t.get("slot") or 0
                    if slot == 0:
                        t["label"] = "一线队"
                        continue
                    cnames = []
                    for cid in comps_by_team.get(t.get("team_id"), ()):
                        if cid not in comp_name_cache:
                            comp = comps_by_id.get(cid)
                            nm = ""
                            if comp is not None and comp.database_id is not None:
                                full, short = names.comp_zh(comp.database_id, fallback="")
                                nm = full or short or ""
                            comp_name_cache[cid] = nm
                        if comp_name_cache[cid]:
                            cnames.append(comp_name_cache[cid])
                    t["label"] = _team_label(slot, cnames)
        except Exception as e:  # pragma: no cover
            warnings_list.append(f"team_labels: {type(e).__name__}")
    leagues: dict[int, dict] = {}
    club_league: dict[int, int] = {}
    league_tables_ignored = 0
    for tab in s.league_tables():
        rows = tab.rows
        if len(rows) < 6:
            league_tables_ignored += 1
            continue
        comp = comps_by_id.get(tab.competition_id)
        dbid = comp.database_id if comp else None
        full, short = names.comp_zh(dbid, fallback=f"赛事#{tab.competition_id}")
        if dbid is None or not _clean_comp_candidate(short) or not _clean_comp_candidate(full):
            league_tables_ignored += 1
            continue
        cuids = [r.club_uid for r in rows if r.club_uid]
        if len(cuids) < 6:
            league_tables_ignored += 1
            continue
        lid = tab.competition_id
        table_rows = []
        for r in rows:
            cu = r.club_uid
            cname = clubs.get(cu, {}).get("short_zh") if cu else None
            table_rows.append({
                "position": r.position, "club_uid": cu, "club_name": cname or r.club_short_name or "",
                "team_id": r.team_id, "played": r.played, "won": r.won, "drawn": r.drawn, "lost": r.lost,
                "gf": r.goals_for, "ga": r.goals_against, "points": r.points,
            })
        lg = leagues.setdefault(lid, {
            "id": lid, "name": full, "short": short, "dbid": dbid, "clubs": [], "table": [],
        })
        lg["table"].extend(table_rows)
        lg["clubs"] = sorted(set(lg["clubs"]) | set(cuids))
        lg["_rows"] = max(lg.get("_rows", 0), len(rows))

    # choose a single senior domestic league per club
    cand: dict[int, list[dict]] = {}
    for lg in leagues.values():
        for cu in lg["clubs"]:
            cand.setdefault(cu, []).append(lg)
    for cu, lgs in cand.items():
        lgs.sort(key=lambda g: (abs(len(g["clubs"]) - 20), -(g.get("_rows") or 0), g["id"]))
        best = lgs[0]
        club_league[cu] = best["id"]
    for lg in leagues.values():
        lg.pop("_rows", None)
        lg["clubs"].sort()

    # ---------------- finances / budget ------------------------------------
    prog("读取财政预算", 12)
    budget = None
    try:
        fin_rows = [f for f in s.finances() if f.club_uid == managed_uid]
        if fin_rows:
            fin_rows.sort(key=lambda f: f.month)
            f = fin_rows[-1]
            room = None
            if f.wage_budget_weekly is not None and f.wage_payroll_weekly is not None:
                room = f.wage_budget_weekly - f.wage_payroll_weekly
            budget = {
                "month": _iso(f.month),
                "balance": f.balance,
                "transfer_budget_remaining": f.transfer_budget_remaining,
                "transfer_budget_allocated": f.transfer_budget_allocated,
                "wage_budget_weekly": f.wage_budget_weekly,
                "wage_payroll_weekly": f.wage_payroll_weekly,
                "wage_room_weekly": room,
            }
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"finances: {type(e).__name__}")

    # ---------------- tactics ----------------------------------------------
    prog("读取战术", 14)
    tactics = []
    try:
        trows = [t for t in s.tactics() if t.team_slot == 0 and (managed_uid is None or t.club_uid == managed_uid)]
        for t in trows:
            tactics.append(_tactic_dict(t))
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"tactics: {type(e).__name__}")

    # ---------------- season stats -----------------------------------------
    prog("解析赛季数据", 18)
    season_agg: dict[int, dict[str, dict]] = {}
    try:
        for row in s.player_season_stats():
            kind = _name_of(row.kind)
            if kind not in ("overall", "league"):
                continue
            uid = row.player_uid
            minutes = row.minutes or 0
            cur = season_agg.setdefault(uid, {}).get(kind)
            if cur is not None and (cur.get("minutes") or 0) >= minutes:
                continue
            rec = {k: getattr(row, k, None) for k in SEASON_FIELDS}
            rec["matches"] = (row.starts or 0) + (row.substitute_appearances or 0)
            season_agg[uid][kind] = rec
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"season_stats: {type(e).__name__}")

    # ---------------- injuries ---------------------------------------------
    prog("解析伤病与停赛", 20)
    inj_current: set[int] = set()
    inj_hist: dict[int, list] = {}
    try:
        for r in s.injuries():
            kind = _name_of(r.kind)
            uid = r.player_uid
            if uid is None:
                continue
            if kind == "typed":
                inj_current.add(uid)
            elif kind == "history":
                inj_hist.setdefault(uid, []).append(r)
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"injuries: {type(e).__name__}")

    # ---------------- players ----------------------------------------------
    prog("解析球员", 24)
    # dataclass fields of Attributes are discovered from the first player
    players: list[dict] = []
    attr_names: list[str] = []
    pos_names: list[str] = []
    pers_names: list[str] = []
    raw_players = list(s.players())
    if raw_players:
        attr_names = [f.name for f in dataclasses.fields(raw_players[0].attributes)]
        pos_names = [f.name for f in dataclasses.fields(raw_players[0].positions)]
        pers_names = [f.name for f in dataclasses.fields(raw_players[0].personality)]

    for idx, p in enumerate(raw_players):
        if idx and idx % 5000 == 0:
            prog(f"解析球员 {idx}/{len(raw_players)}", 24 + int(36 * idx / max(1, len(raw_players))))
        cu = p.club_uid
        cd = clubs.get(cu) if cu else None
        name_en = (p.common_name or p.name or p.full_name or "").strip()
        name_zh = names.person_zh(name_en)
        if name_zh == name_en and p.full_name and p.full_name != name_en:
            alt = names.person_zh(p.full_name)
            if alt != p.full_name:
                name_zh = alt
        attrs = {}
        if p.attributes is not None:
            for k in attr_names:
                v = getattr(p.attributes, k, None)
                if v is not None:
                    attrs[k] = v
        positions = {}
        if p.positions is not None:
            for k in pos_names:
                v = getattr(p.positions, k, None)
                if v:
                    positions[k.upper() if k != "stc" else "ST"] = v
        personality = {}
        for k in pers_names:
            v = getattr(p.personality, k, None) if p.personality is not None else None
            personality[k] = v if v is not None else 10
        traits = []
        for t in p.traits or ():
            tn = _name_of(t)
            if tn and tn != "unknown":
                traits.append(scoring.trait_zh(tn.upper()))
        tv_state = _name_of(p.transfer_value_state) or ""
        tv = p.transfer_value if (tv_state == "ok" and p.transfer_value and p.transfer_value > 0) else None
        contract = p.contract
        wage = contract.wage if contract else None
        c_end = _iso(contract.end) if contract else None
        squad_status = scoring.squad_status_zh(_name_of(contract.squad_status)) if contract else None
        contract_kind = _name_of(contract.kind) if contract else None
        # e39 位掩码：bit0=挂牌(Transfer Listed)，bit1=租借(Loan Listed)
        # 由受控差分存档坐实：皮克林 租借->无租借 时 e39 2->0；
        # 卢卡·马特利同时挂牌+租借 e39=3。
        e39 = (contract.unknown.get("e39") if contract else None) or 0
        transfer_status = {
            "listed": bool(e39 & 1),
            "loan_listed": bool(e39 & 2),
            "not_for_sale": False,
            "raw": e39,
        }
        inj = None
        if p.uid in inj_current:
            inj = {"current": True}
        hist = inj_hist.get(p.uid) or []
        hist_major = sum(1 for r in hist if (getattr(r, "severity", None) == "major" or getattr(r, "severity_code", 0) == 3))
        hist_dates = sorted(_iso(getattr(r, "date", None)) for r in hist if getattr(r, "date", None))
        rec = {
            "uid": p.uid,
            "unique_id": p.unique_id,
            "name_en": name_en,
            "name_zh": name_zh,
            "display_name": name_zh if names.has_cjk(name_zh) else name_en,
            "age": p.age if p.age is not None else 30,
            "birth_date": _iso(p.birth_date),
            "nation_id": p.nation_id,
            "second_nations": list(p.second_nation_ids or ()),
            "height_cm": p.height_cm,
            "left_foot": p.left_foot,
            "right_foot": p.right_foot,
            "traits": traits,
            "attrs": attrs,
            "positions": positions,
            "personality": personality,
            "ca": p.ability.current if p.ability is not None else None,
            "pa": p.ability.potential if p.ability is not None else None,
            "reputation_current": p.reputation.current if p.reputation is not None else None,
            "reputation_world": p.reputation.world if p.reputation is not None else None,
            "club_uid": cu,
            "club_name": (cd["name_zh"] if cd else (p.club_name or "")),
            "club_short": (cd["short_zh"] if cd else (p.club_short_name or "")),
            "team_id": p.team_id,
            "team_slot": p.team_slot,
            "join_date": _iso(p.club_join_date),
            "value": tv,
            "value_state": tv_state,
            "wage": wage,
            "contract_end": c_end,
            "contract_kind": contract_kind,
            "squad_status": squad_status,
            "transfer_status": transfer_status,
            "on_loan": bool(p.on_loan),
            "loan_parent": p.loan_parent_club_name,
            "loan_parent_uid": p.loan_parent_club_uid,
            "loan_start": _iso(p.loan_start),
            "loan_end": _iso(p.loan_end),
            "nation_zh": _nation_zh(p.nation_id),
            "second_nations_zh": [z for z in (_nation_zh(x) for x in (p.second_nation_ids or ())) if z],
            "home_grown_nations": list(p.home_grown_nation_ids or ()),
            "home_grown_nations_zh": [z for z in (_nation_zh(x) for x in (p.home_grown_nation_ids or ())) if z],
            "weaker_foot_training": (None if p.weaker_foot_training is None else bool(p.weaker_foot_training)),
            "training_intensity": p.individual_training_intensity,
            "home_grown_clubs": list(p.home_grown_club_uids or ()),
            "sus_suspended": bool(p.suspensions),
            "condition": round((p.raw_condition or 0) / 100.0, 1) if p.raw_condition is not None else None,
            "sharpness": round((p.raw_match_sharpness or 0) / 100.0, 1) if p.raw_match_sharpness is not None else None,
            "morale_raw": p.raw_morale,
            "season": season_agg.get(p.uid) or {},
            "injured": p.uid in inj_current,
            "injury": inj or ({"history_count": len(hist), "history_major": hist_major, "history_last": hist_dates[-1] if hist_dates else None} if hist else None),
            "league_id": club_league.get(cu) if cu else None,
            "female": bool(cd and cd.get("gender") == "women"),
            "_game_date": gd_iso,
        }
        rec["active"] = bool(cu) and (rec["age"] or 99) <= 35
        rec["youth"] = rec["team_slot"] in (1, 2, 3)
        # youth qualification relative to the managed club / its league nation
        rec["hg_club"] = bool(managed_uid is not None and managed_uid in (p.home_grown_club_uids or ()))
        rec["hg_nation"] = bool(managed_nation_id is not None and managed_nation_id in (p.home_grown_nation_ids or ()))
        scoring.compute_player_base(rec)
        del rec["_game_date"]
        players.append(rec)

    prog("计算评分与星级", 62)
    # order matters: cost feature -> preset scores -> dual stars -> tags/reason
    scoring.compute_cost_feature(players)
    scoring.compute_preset_scores(players)
    scoring.compute_dual_stars(players, managed_uid)

    # squad best per position group for reason text
    squad_best: dict[str, float] = {}
    if managed_uid is not None:
        for p in players:
            if p["club_uid"] == managed_uid and p.get("pos_group"):
                g = p["pos_group"]
                squad_best[g] = max(squad_best.get(g, 0.0), p["best_role_score"] or 0.0)
    for p in players:
        p["tags"] = scoring.compute_tags(p, managed_uid)
        p["reason"] = scoring.make_reason(p, managed_uid, squad_best)
        p.pop("_eff", None)
        p.pop("_superstar", None)

    # ---------------- national teams (dual-role managers) ------------------
    national_teams: list[dict] = []
    if national_appts:
        prog("解析国家队数据", 66)
        by_uid = {p["uid"]: p for p in players}
        from . import national as national_mod
        for appt in national_appts:
            tid = int(appt["team_id"])
            try:
                tdata = national_mod.extract_team_data(s, tid, managed_uid)
                if not tdata:
                    continue
                pool_uids = [u for u in tdata["pool_uids"] if u in by_uid]
                squad_uids = [u for u in tdata["squad_uids"] if u in by_uid] or pool_uids
                if not squad_uids:
                    continue
                nid = national_mod.NAT_ID_BASE + tid
                nation_id, nation = national_mod.infer_nation(s, squad_uids, by_uid)
                level = national_mod.estimate_level(s, tid, lambda dbid: names.comp_zh(dbid)[0])
                if level == "国家队":
                    display = f"{nation}国家队" if nation else f"国家队 #{tid}"
                else:
                    display = f"{nation}{level}" if nation else f"{level} #{tid}"
                pool_players = [by_uid[u] for u in squad_uids]
                ages = [p["age"] for p in pool_players if p.get("age")]
                cas = [p["ca"] for p in pool_players if p.get("ca") is not None]
                top_p = max((p for p in pool_players if p.get("ca") is not None), key=lambda p: p["ca"], default=None)
                clubs[nid] = {
                    "uid": nid, "unique_id": None, "name": display, "short_name": display,
                    "name_zh": display, "short_zh": display,
                    "nation_id": nation_id, "nation_zh": nation or "",
                    "reputation": None, "last_league_position": None, "gender": "men",
                    "is_national": True, "national_team_id": tid, "level": level,
                    "n": len(pool_players),
                    "avg_age": round(sum(ages) / len(ages), 1) if ages else None,
                    "avg_ca": round(sum(cas) / len(cas), 1) if cas else None,
                    "max_ca": max(cas) if cas else 0,
                    "max_ca_uid": top_p["uid"] if top_p else None,
                    "best_role": round(max((p.get("best_role_score") or 0) for p in pool_players), 1) if pool_players else 0,
                    "best_role_uid": None,
                    "value_sum": sum(p.get("value") or 0 for p in pool_players),
                    "league_id": None,
                }
                nat_tactics = [_tactic_dict(t) for t in tdata["tactics_raw"]]
                national_teams.append({
                    "club_uid": nid, "team_id": tid, "kind": "national",
                    "name": display, "short": display,
                    "nation_id": nation_id, "nation": nation or "", "level": level,
                    "pool_uids": pool_uids, "squad_uids": squad_uids,
                    "called_up": bool(tdata["called_up"]),
                    "tactics": nat_tactics,
                    "appointment": appt,
                })
            except Exception as e:  # pragma: no cover
                warnings_list.append(f"national_team_{tid}: {type(e).__name__}")

    # ---------------- transfer / loan offers (v1.12) ------------------------
    prog("解析转会报价", 70)
    offers: list[dict] = []
    try:
        for o in s.transfer_offers():
            offers.append({
                "kind": "transfer", "player_uid": o.player_uid,
                "buyer_uid": o.buyer_club_uid, "seller_uid": o.seller_club_uid,
                "buyer": o.buyer_club_name, "seller": o.seller_club_name,
                "fee": o.fee, "status": _name_of(o.status),
                "submitted_on": _iso(o.submitted_on),
            })
        for o in s.loan_offers():
            offers.append({
                "kind": "loan", "player_uid": o.player_uid,
                "borrower_uid": o.borrower_club_uid, "lender_uid": o.lender_club_uid,
                "borrower": o.borrower_club_name, "lender": o.lender_club_name,
                "status": _name_of(o.status),
            })
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"offers: {type(e).__name__}")

    # ---------------- staff -------------------------------------------------
    prog("解析职员", 72)
    staff: list[dict] = []
    try:
        raw_staff = list(s.staff())
        cand_rows = list(s.staff_candidates())
    except Exception as e:  # pragma: no cover
        raw_staff, cand_rows = [], []
        warnings_list.append(f"staff: {type(e).__name__}")

    def _sk(v) -> list:
        out = []
        for k in (v or ()):
            out.append({"nation_id": getattr(k, "nation_id", None), "level": getattr(k, "raw_knowledge", None)})
        return out

    def _first_fields(attr_name: str) -> list[str]:
        for st in raw_staff:
            obj = getattr(st, attr_name, None)
            if obj is not None:
                return [f.name for f in dataclasses.fields(obj)]
        return []

    staff_attr_names = _first_fields("attributes")
    staff_pref_names = _first_fields("preferences")
    staff_rating_names = _first_fields("job_ratings")

    staff_pers_names = ["adaptability", "ambition", "loyalty", "pressure", "professionalism",
                        "sportsmanship", "temperament", "controversy"]

    def _staff_attrs(obj) -> dict:
        out = {}
        if getattr(obj, "attributes", None) is None:
            return out
        for k in staff_attr_names:
            v = getattr(obj.attributes, k, None)
            if v is not None:
                out[k] = float(v)
        return out

    # determine scale per attribute across staff rows (some 1-20, some 0-100)
    max_seen: dict[str, float] = {}
    temp = []
    for st in raw_staff:
        a = _staff_attrs(st)
        temp.append(a)
        for k, v in a.items():
            if v > max_seen.get(k, 0):
                max_seen[k] = v
    for c in cand_rows:
        a = _staff_attrs(c)
        for k, v in a.items():
            if v > max_seen.get(k, 0):
                max_seen[k] = v
    scales = {k: (5.0 if max_seen.get(k, 20) > 20 else 1.0) for k in staff_attr_names}

    def norm_attrs(a: dict) -> dict:
        return {k: round(min(20.0, max(0.0, v / scales.get(k, 1.0))), 1) for k, v in a.items()}

    def _pers(obj) -> dict:
        out = {}
        pers = getattr(obj, "personality", None)
        for k in staff_pers_names:
            v = getattr(pers, k, None) if pers is not None else None
            out[k] = v if v is not None else 10
        return out

    def _prefs(obj) -> dict:
        out = {}
        prefs = getattr(obj, "preferences", None)
        if prefs is None:
            return out
        for k in staff_pref_names:
            v = getattr(prefs, k, None)
            if v is not None:
                out[k] = v
        return out

    def _ratings(obj) -> dict:
        out = {}
        ratings = getattr(obj, "job_ratings", None)
        if ratings is None:
            return out
        for k in staff_rating_names:
            v = getattr(ratings, k, None)
            out[k] = v if v is not None else 0
        return out

    staff_uids = set()
    staff_seen: dict[int, dict] = {}
    for st, a in zip(raw_staff, temp):
        cu = st.club_uid
        cd = clubs.get(cu) if cu else None
        name_en = (st.common_name or st.name or st.full_name or "").strip()
        name_zh = names.person_zh(name_en)
        job = _name_of(st.job)
        rec = {
            "uid": st.uid, "unique_id": st.unique_id,
            "name_en": name_en, "name_zh": name_zh, "display_name": name_zh if names.has_cjk(name_zh) else name_en,
            "age": st.age, "birth_date": _iso(st.birth_date), "nation_id": st.nation_id,
            "club_uid": cu, "club_name": (cd["name_zh"] if cd else (st.club_name or "")),
            "team_slot": st.team_slot,
            "job": job, "job_code": getattr(st.job, "raw", None) if st.job else None,
            "secondary_job": _name_of(st.secondary_job),
            "is_human_manager": bool(st.is_human_manager),
            "listed_club_uid": st.listed_club_uid, "in_club_lists": bool(st.in_club_lists),
            "has_contract": bool(st.has_contract), "wage": st.wage,
            "contract_end": _iso(st.contract_end),
            "ca": st.ability.current if st.ability is not None else None,
            "pa": st.ability.potential if st.ability is not None else None,
            "attrs": norm_attrs(a), "personality": _pers(st), "preferences": _prefs(st),
            "job_ratings": _ratings(st), "scouting_knowledge": _sk(st.scouting_knowledge),
            "free_agent": False, "source": "staff",
        }
        staff_uids.add(st.uid)
        prev = staff_seen.get(rec["uid"])
        if prev is not None:
            # fmsave can list one person twice when they hold two posts (e.g. club + national
            # team); keep the single record tied to the managed club / club lists.
            prefer_new = (rec["in_club_lists"] or rec["club_uid"] == managed_uid) and not (prev["in_club_lists"] or prev["club_uid"] == managed_uid)
            if prefer_new:
                staff_seen[rec["uid"]] = rec
            continue
        staff_seen[rec["uid"]] = rec
    staff = list(staff_seen.values())

    # merge free-agent staff candidates that are not in staff()
    fa_count = 0
    try:
        for c in cand_rows:
            emp = _name_of(getattr(c, "employment", None))
            if emp != "free_agent" or c.uid in staff_uids:
                continue
            name_en = (c.common_name or c.name or c.full_name or "").strip()
            name_zh = names.person_zh(name_en)
            rec = {
                "uid": c.uid, "unique_id": c.unique_id,
                "name_en": name_en, "name_zh": name_zh, "display_name": name_zh if names.has_cjk(name_zh) else name_en,
                "age": c.age, "birth_date": _iso(c.birth_date), "nation_id": c.nation_id,
                "club_uid": None, "club_name": "", "team_slot": None,
                "job": None, "job_code": None, "secondary_job": None,
                "is_human_manager": bool(c.is_human_manager),
                "listed_club_uid": None, "in_club_lists": False,
                "has_contract": False, "wage": None, "contract_end": None,
                "ca": c.ability.current if c.ability is not None else None,
                "pa": c.ability.potential if c.ability is not None else None,
                "attrs": norm_attrs(_staff_attrs(c)), "personality": _pers(c), "preferences": _prefs(c),
                "job_ratings": _ratings(c), "scouting_knowledge": _sk(getattr(c, "scouting_knowledge", None)),
                "free_agent": True, "source": "candidate",
            }
            staff_uids.add(c.uid)
            staff.append(rec)
            fa_count += 1
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"staff_candidates: {type(e).__name__}")

    prog("计算职员评分", 84)
    for srec in staff:
        scoring.compute_staff_scores(srec)
        srec["free_agent"] = srec["free_agent"] or not srec.get("club_uid")

    # ---------------- club aggregates --------------------------------------
    prog("汇总俱乐部数据", 92)
    club_counts: dict[int, dict] = {}
    for p in players:
        cu = p["club_uid"]
        if not cu:
            continue
        c = club_counts.get(cu)
        if c is None:
            c = club_counts[cu] = {"n": 0, "age_sum": 0, "ca_sum": 0, "ca_n": 0, "max_ca": 0, "max_ca_uid": None,
                                   "value_sum": 0, "best_role": 0, "best_role_uid": None}
        if p["active"] and p.get("team_slot") == 0:
            c["n"] += 1
            c["age_sum"] += p["age"] or 0
            if p["ca"] is not None:
                c["ca_sum"] += p["ca"]
                c["ca_n"] += 1
                if p["ca"] > c["max_ca"]:
                    c["max_ca"] = p["ca"]
                    c["max_ca_uid"] = p["uid"]
            c["value_sum"] += p.get("value") or 0
            if (p["best_role_score"] or 0) > c["best_role"]:
                c["best_role"] = p["best_role_score"] or 0
                c["best_role_uid"] = p["uid"]
    for cu, c in club_counts.items():
        if c["n"] == 0:
            continue
        cd = clubs.get(cu)
        if cd is not None:
            cd["n"] = c["n"]
            cd["avg_age"] = round(c["age_sum"] / c["n"], 1) if c["n"] else None
            cd["avg_ca"] = round(c["ca_sum"] / c["ca_n"], 1) if c["ca_n"] else None
            cd["max_ca"] = c["max_ca"]
            cd["max_ca_uid"] = c["max_ca_uid"]
            cd["best_role"] = round(c["best_role"], 1)
            cd["best_role_uid"] = c["best_role_uid"]
            cd["value_sum"] = c["value_sum"]
            cd["league_id"] = club_league.get(cu)
    for cu, cd in clubs.items():
        cd.setdefault("n", 0)
        cd.setdefault("avg_age", None)
        cd.setdefault("avg_ca", None)
        cd.setdefault("max_ca", 0)
        cd.setdefault("max_ca_uid", None)
        cd.setdefault("best_role", 0)
        cd.setdefault("best_role_uid", None)
        cd.setdefault("value_sum", 0)
        cd.setdefault("league_id", club_league.get(cu))

    # league aggregates
    for lg in leagues.values():
        members = [clubs[u] for u in lg["clubs"] if u in clubs]
        ca_vals = [c["avg_ca"] for c in members if c.get("avg_ca") is not None]
        lg["club_count"] = len(lg["clubs"])
        lg["avg_ca"] = round(sum(ca_vals) / len(ca_vals), 1) if ca_vals else None

    # managed teams list (club + national sides) for the UI switcher
    managed_teams: list[dict] = []
    if managed and managed_uid in clubs:
        c = clubs[managed_uid]
        lg = leagues.get(c.get("league_id")) or {}
        managed_teams.append({
            "id": f"club:{managed_uid}", "kind": "club", "club_uid": managed_uid,
            "team_id": None, "name": c.get("name_zh") or "", "short": c.get("short_zh") or "",
            "league": lg.get("short") or "", "is_national": False,
        })
    for nt in national_teams:
        managed_teams.append({
            "id": f"nat:{nt['team_id']}", "kind": "national", "club_uid": nt["club_uid"],
            "team_id": nt["team_id"], "name": nt["name"], "short": nt["short"],
            "nation": nt.get("nation") or "", "level": nt.get("level") or "",
            "league": nt.get("level") or "", "is_national": True,
        })

    # upcoming fixtures of the managed club's first team (training week planner)
    upcoming_fixtures: list[dict] = []
    try:
        gd0 = date.fromisoformat(str(gd_iso)[:10]) if gd_iso else None
        club_t = clubs.get(managed_uid) if managed_uid else None
        first_team_id = None
        if club_t:
            first_team_id = next((t.get("team_id") for t in (club_t.get("teams") or [])
                                  if int(t.get("slot") or 0) == 0), None)
        if gd0 and first_team_id is not None:
            team_owner: dict[int, int] = {}
            for cuid, cd in clubs.items():
                for t in cd.get("teams") or []:
                    tid = t.get("team_id")
                    if tid is not None:
                        team_owner[int(tid)] = cuid
            comp_cache_fx: dict[int, str] = {}
            fx_rows = []
            for f in s.fixtures():
                fd = f.date
                if fd is None or fd < gd0:
                    continue
                if first_team_id not in (f.home_team_id, f.away_team_id):
                    continue
                is_home = f.home_team_id == first_team_id
                opp_uid = f.away_club_uid if is_home else f.home_club_uid
                if opp_uid is None:
                    opp_uid = team_owner.get(int(f.away_team_id if is_home else f.home_team_id))
                oc = clubs.get(opp_uid) if opp_uid else None
                opp = (oc.get("short_zh") or oc.get("name_zh") or "") if oc else ""
                cid = f.competition_id
                cname = ""
                if cid is not None:
                    if cid not in comp_cache_fx:
                        comp = comps_by_id.get(cid)
                        if comp is not None and comp.database_id is not None:
                            full, short = names.comp_zh(comp.database_id, fallback="")
                            comp_cache_fx[cid] = short or full or ""
                        else:
                            comp_cache_fx[cid] = ""
                    cname = comp_cache_fx[cid]
                fx_rows.append({"date": fd.isoformat(), "home": bool(is_home),
                                "opponent": opp or "对手", "competition": cname,
                                "venue": "主" if is_home else "客"})
            fx_rows.sort(key=lambda x: x["date"])
            upcoming_fixtures = fx_rows[:14]
    except Exception as e:  # pragma: no cover
        warnings_list.append(f"fixtures: {type(e).__name__}")

    prog("写入快照", 96)
    meta = {
        "app_version": APP_VERSION,
        "schema_version": SCHEMA_VERSION,
        "save_path": str(source_path or save_path),
        "save_name": info.save_name,
        "build": info.build,
        "db_version": info.db_version,
        "game_date": gd_iso,
        "ingested_at": datetime.now().isoformat(timespec="seconds"),
        "duration_s": round(time.time() - t0, 1),
        "tags_version": 3,
        "counts": {"players": len(players), "staff": len(staff), "free_agents": fa_count, "clubs": len(clubs),
                   "leagues": len(leagues), "tactics": len(tactics), "national_teams": len(national_teams)},
        "warnings": warnings_list,
        "teams": sorted({p["team_slot"] for p in players if p.get("team_slot") is not None}),
    }
    return {
        "meta": meta,
        "players": players,
        "staff": staff,
        "clubs": clubs,
        "leagues": leagues,
        "tactics": tactics,
        "budget": budget,
        "managed": managed,
        "managed_teams": managed_teams,
        "national_teams": national_teams,
        "fixtures": upcoming_fixtures,
        "offers": offers,
    }
