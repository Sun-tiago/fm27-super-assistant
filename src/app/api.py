"""Read-only API layer: computes views over the in-memory snapshot for HTTP routes."""
from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from datetime import date

from . import scoring, store
from .paths import APP_VERSION, SCOUT_DB

POS_GROUP_ZH = {"GK": "门将", "DEF": "后防", "MID": "中场", "ATT": "前场"}
GROUP_ORDER = ("GK", "DEF", "MID", "ATT")

# ---------------------------------------------------------------------------
# club-context realism (v1.6): budget + reputation aware transfer targets
# ---------------------------------------------------------------------------
REP_FACTOR_BASE = 1.05          # player's club reputation <= managed club rep * 1.05
REP_FACTOR_EXPIRING = 1.18      # contract <= 1 year: slightly bigger clubs may sell
REP_FACTOR_YOUTH = 1.15         # U22 youth/reserve players at slightly bigger clubs can be poached
REP_FACTOR_PLAYER = 1.05        # player's own reputation must also be within reach
STAFF_MAX_HIRE_AGE = 70         # free-agent/retired staff above this age are not realistic hires


def _club_rep(snap: dict, club_uid) -> int:
    if not club_uid:
        return 0
    c = (snap.get("clubs") or {}).get(club_uid)
    return int((c or {}).get("reputation") or 0)


def _realism_ctx(snap: dict, managed_uid=None, args: dict | None = None) -> dict:
    if managed_uid is None:
        managed_uid = _managed_uid(snap, args)
    club = (snap.get("clubs") or {}).get(managed_uid) if managed_uid else None
    budget = snap.get("budget") if managed_uid else None
    b = budget or {}
    return {
        "managed_uid": managed_uid,
        "club_short": (club or {}).get("short_zh") or "",
        "club_name": (club or {}).get("name_zh") or "",
        "club_rep": int((club or {}).get("reputation") or 0),
        "club_avg_ca": (club or {}).get("avg_ca"),
        "budget": b,
        "has_budget": bool(b),
        "transfer_budget": b.get("transfer_budget_remaining"),
        "wage_room": b.get("wage_room_weekly"),
    }


def _player_realism(p: dict, snap: dict, ctx: dict) -> dict:
    """Judge whether a player is a realistic / affordable target for the managed club.

    Three checks:
      * transfer value <= transfer budget remaining;
      * weekly wage <= weekly wage room;
      * player's current club reputation is within reach of the managed club
        (relaxed for expiring contracts and U22 youth/reserve players).
    Own-club players are always "realistic" (they are not transfer targets; target
    lists exclude the managed club separately).
    """
    empty = {"realistic": True, "affordable": True, "reasons": [], "club_rep": 0,
             "rep_ratio": 0.0, "value_over": 0, "wage_over": 0, "own_club": False,
             "value_unknown": False, "expiring": False}
    if not ctx or not ctx.get("managed_uid"):
        return empty
    own = p.get("club_uid") == ctx["managed_uid"]
    rep = _club_rep(snap, p.get("club_uid"))
    ctx_rep = ctx.get("club_rep") or 0
    tv = ctx.get("transfer_budget")
    room = ctx.get("wage_room")
    val = p.get("value")
    wage = p.get("wage")
    yrs = p.get("contract_years")
    expiring = yrs is not None and yrs <= 1.0
    youth = (p.get("team_slot") not in (0, None)) and (p.get("age") or 99) <= 22

    value_over = 0
    ok_value = True
    if tv is not None and val is not None:
        value_over = max(0, val - tv)
        ok_value = val <= tv
    wage_over = 0
    ok_wage = True
    if room is not None and wage is not None:
        r = max(0, room)
        wage_over = max(0, wage - r)
        ok_wage = wage <= r

    factor = REP_FACTOR_BASE
    if expiring:
        factor = max(factor, REP_FACTOR_EXPIRING)
    if youth:
        factor = max(factor, REP_FACTOR_YOUTH)
    rep_ok = True
    if ctx_rep > 0 and rep > 0:
        rep_ok = rep <= ctx_rep * factor
    player_rep = p.get("reputation_current") or 0
    player_rep_ok = True
    if ctx_rep > 0 and player_rep > 0:
        player_rep_ok = player_rep <= ctx_rep * factor * REP_FACTOR_PLAYER
    affordable = bool(ok_value and ok_wage)
    reasons = []
    if not ok_value:
        reasons.append("身价超预算")
    if not ok_wage:
        reasons.append("周薪超空间")
    if not rep_ok:
        reasons.append("俱乐部声望过高")
    elif not player_rep_ok:
        reasons.append("球员声望过高")
    if own:
        return {**empty, "own_club": True, "club_rep": rep, "affordable": affordable,
                "value_over": value_over, "wage_over": wage_over, "expiring": expiring,
                "rep_ratio": round(rep / ctx_rep, 2) if ctx_rep else 0.0}
    return {
        "realistic": bool(affordable and rep_ok and player_rep_ok),
        "affordable": affordable,
        "reasons": reasons,
        "club_rep": rep,
        "rep_ratio": round(rep / ctx_rep, 2) if ctx_rep else 0.0,
        "value_over": value_over,
        "wage_over": wage_over,
        "own_club": False,
        "value_unknown": val is None,
        "expiring": expiring,
    }


def _parse_date(s) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def _staff_realism_ctx(snap: dict, managed_uid=None, args: dict | None = None) -> dict:
    ctx = _realism_ctx(snap, managed_uid, args)
    gd = (snap.get("meta") or {}).get("game_date") or snap.get("game_date")
    ctx["game_date"] = _parse_date(gd)
    return ctx


def _staff_realism(s: dict, snap: dict, ctx: dict) -> dict:
    """Whether a member of staff is a realistic recruitment target for the managed club."""
    empty = {"realistic": True, "affordable": True, "reasons": [], "club_rep": 0,
             "rep_ratio": 0.0, "own_club": False, "contract_years": None, "expiring": False}
    if not ctx or not ctx.get("managed_uid"):
        return empty
    own = s.get("club_uid") == ctx["managed_uid"]
    if own:
        return {**empty, "own_club": True, "club_rep": _club_rep(snap, s.get("club_uid"))}
    rep = _club_rep(snap, s.get("club_uid"))
    ctx_rep = ctx.get("club_rep") or 0
    end = _parse_date(s.get("contract_end"))
    gd = ctx.get("game_date")
    years = None
    if end and gd:
        years = max(0.0, (end - gd).days / 365.25)
    expiring = years is not None and years <= 1.0
    factor = REP_FACTOR_EXPIRING if expiring else REP_FACTOR_BASE
    rep_ok = True
    if ctx_rep > 0 and rep > 0:
        rep_ok = rep <= ctx_rep * factor
    room = ctx.get("wage_room")
    wage = s.get("wage")
    ok_wage = True
    if room is not None and wage is not None:
        ok_wage = wage <= max(0, room)
    age_ok = (s.get("age") or 0) <= STAFF_MAX_HIRE_AGE
    reasons = []
    if not ok_wage:
        reasons.append("周薪超空间")
    if not rep_ok:
        reasons.append("所属俱乐部声望过高")
    if not age_ok:
        reasons.append("年龄偏大（可能已退役）")
    return {
        "realistic": bool(rep_ok and ok_wage and age_ok),
        "affordable": bool(ok_wage),
        "reasons": reasons,
        "club_rep": rep,
        "rep_ratio": round(rep / ctx_rep, 2) if ctx_rep else 0.0,
        "own_club": False,
        "contract_years": round(years, 2) if years is not None else None,
        "expiring": expiring,
    }

FORMATIONS = {
    "4-4-2": ["GK", "DL", "DC", "DC", "DR", "ML", "MC", "MC", "MR", "ST", "ST"],
    "4-2-3-1": ["GK", "DL", "DC", "DC", "DR", "DM", "DM", "AML", "AMC", "AMR", "ST"],
    "4-3-3": ["GK", "DL", "DC", "DC", "DR", "DM", "MC", "MC", "AML", "AMR", "ST"],
    "4-1-3-2": ["GK", "DL", "DC", "DC", "DR", "DM", "AML", "AMC", "AMR", "ST", "ST"],
    "5-3-2": ["GK", "WBL", "DC", "DC", "DC", "WBR", "DM", "MC", "MC", "ST", "ST"],
    "3-5-2": ["GK", "DC", "DC", "DC", "WBL", "DM", "MC", "MC", "WBR", "ST", "ST"],
    "4-4-1-1": ["GK", "DL", "DC", "DC", "DR", "ML", "MC", "MC", "MR", "AMC", "ST"],
    "5-2-1-2": ["GK", "WBL", "DC", "DC", "DC", "WBR", "DM", "DM", "AMC", "ST", "ST"],
}
DEFAULT_ROLE_FOR_POS = {
    "GK": "Goalkeeper", "DL": "Full-Back", "DR": "Full-Back", "DC": "Centre-Back", "WBL": "Wing-Back",
    "WBR": "Wing-Back", "DM": "Defensive Midfielder", "ML": "Winger", "MC": "Box-To-Box Midfielder",
    "MR": "Winger", "AML": "Inside Forward", "AMC": "Advanced Playmaker", "AMR": "Inside Forward", "ST": "Advanced Forward",
}
TAG_LIST = ["顶级新星", "高潜新秀", "成长型", "顶级即战力", "即战力", "同级顶尖", "高性价比",
            "合同年", "到期在即", "自由身", "伤缺中", "本队青训", "本国青训", "赛季高光", "精神属性突出", "速度型",
            "制空优势", "组织核心", "大心脏", "定位球专长", "多面手", "体能充沛", "伤病隐患", "双足均衡"]


def _int(v, default=None):
    try:
        return int(v)
    except Exception:
        return default


def _float(v, default=None):
    try:
        return float(v)
    except Exception:
        return default


def _foot_label(p) -> str:
    lf, rf = p.get("left_foot") or 0, p.get("right_foot") or 0
    if lf >= 15 and rf >= 15:
        return "双足"
    if lf > rf:
        return "左脚"
    return "右脚"


def _changes_map(snap: dict) -> dict | None:
    ch = snap.get("changes") or {}
    return ch.get("players") if ch.get("available") else None


NAT_ID_BASE = 900_000_000


def _is_nat_uid(uid) -> bool:
    try:
        return int(uid) >= NAT_ID_BASE
    except Exception:
        return False


def managed_teams(snap: dict) -> list[dict]:
    """The teams the manager runs (club first, then national sides if any)."""
    mt = snap.get("managed_teams")
    if mt:
        return mt
    m = snap.get("managed") or {}
    cl = (snap.get("clubs") or {}).get(m.get("club_uid")) if m else None
    if cl:
        return [{"id": f"club:{cl['uid']}", "kind": "club", "club_uid": cl["uid"], "team_id": None,
                 "name": cl.get("name_zh") or "", "short": cl.get("short_zh") or "", "league": "",
                 "is_national": False}]
    return []


def resolve_team(snap: dict, args: dict | None = None) -> dict | None:
    teams = managed_teams(snap)
    if not teams:
        return None
    want = (args or {}).get("team")
    if want:
        for t in teams:
            if want in (t.get("id"), str(t.get("club_uid")), str(t.get("team_id"))):
                return t
    return next((t for t in teams if t.get("kind") == "club"), teams[0])


def _managed_uid(snap: dict, args: dict | None = None) -> int | None:
    t = resolve_team(snap, args)
    return t.get("club_uid") if t else None


def _tactics_for(snap: dict, club_uid: int | None) -> list[dict]:
    tbc = snap.get("tactics_by_club") or {}
    if club_uid in tbc:
        return tbc[club_uid] or []
    if club_uid is not None and club_uid == _managed_uid(snap):
        return snap.get("tactics") or []
    return []


# ---------------------------------------------------------------------------
# rows
# ---------------------------------------------------------------------------

def player_row(p: dict, snap: dict, preset: str = "balanced", scope: str = "abs", managed_uid: int | None = None, changes: dict | None = None, rctx: dict | None = None) -> dict:
    lk = p.get("league_id")
    lg = (snap.get("leagues") or {}).get(lk) if lk else None
    all_stars = p["stars_abs"] if scope != "league" else p["stars_league"]
    stars = {"ready": all_stars.get("ready"), "potential": all_stars.get("potential"),
             "rec": all_stars.get(preset, all_stars.get("balanced"))}
    rec = p["preset_scores"].get(preset, p["preset_scores"].get("balanced", 0.0))
    d = changes.get(str(p["uid"])) if changes else None
    role_key = p.get("best_role")
    tags = p.get("tags") or []
    if _is_nat_uid(managed_uid):
        tags = [t for t in tags if t != "本队青训"]
    if rctx is None:
        rctx = _realism_ctx(snap, managed_uid)
    ri = _player_realism(p, snap, rctx)
    mclub = (snap.get("clubs") or {}).get(managed_uid) if managed_uid is not None else None
    managed_nation = mclub.get("nation_id") if mclub else None
    hg_club = p.get("hg_club")
    if hg_club is None:
        hg_club = bool(managed_uid is not None and managed_uid in (p.get("home_grown_clubs") or []))
    hg_nation = p.get("hg_nation")
    if hg_nation is None:
        hg_nation = bool(managed_nation is not None and managed_nation in (p.get("home_grown_nations") or []))
    loan_out = bool(p.get("on_loan") and managed_uid is not None
                    and p.get("loan_parent_uid") == managed_uid and p.get("club_uid") != managed_uid)
    loan_in = bool(p.get("on_loan") and managed_uid is not None
                   and p.get("club_uid") == managed_uid and p.get("loan_parent_uid") != managed_uid)
    offers = (snap.get("offers_by_uid") or {}).get(p["uid"]) or []
    return {
        "uid": p["uid"], "name": p["display_name"], "name_en": p["name_en"], "age": p["age"],
        "pos": p.get("best_pos"), "pos_zh": scoring.POSITIONS.get(p.get("best_pos") or "", "—"), "pos_group": p.get("pos_group"),
        "club_uid": p.get("club_uid"), "club": p.get("club_short") or p.get("club_name") or "自由身",
        "club_rep": ri.get("club_rep", 0),
        "league_id": lk, "league": lg["short"] if lg else "",
        "ca": p.get("ca"), "pa": p.get("pa"),
        "dca": (d or {}).get("ca"), "dpa": (d or {}).get("pa"), "moved": bool((d or {}).get("club_moved")),
        "role": scoring.ROLE_BY_KEY[role_key]["label"] if role_key in scoring.ROLE_BY_KEY else "—",
        "role_key": role_key, "role_score": p.get("best_role_score"),
        "ready": p.get("ready"), "potential": p.get("potential"), "score": rec,
        "stars": stars, "stars_abs": p["stars_abs"], "stars_league": p["stars_league"],
        "tags": tags, "value": p.get("value"), "value_state": p.get("value_state"),
        "wage": p.get("wage"), "contract_years": p.get("contract_years"), "contract_end": p.get("contract_end"),
        "injured": bool(p.get("injured")), "on_loan": bool(p.get("on_loan")),
        "loan_out": loan_out, "loan_in": loan_in,
        "free_agent": not bool(p.get("club_uid")),
        "loan_parent": p.get("loan_parent"), "loan_end": p.get("loan_end"), "loan_start": p.get("loan_start"),
        "offer_count": len(offers), "offer_kinds": sorted({o.get("kind") for o in offers}),
        "transfer_status": p.get("transfer_status") or {},
        "nation": p.get("nation_zh") or "", "second_nations": p.get("second_nations_zh") or [],
        "foot": _foot_label(p), "reason": scoring.localize_reason(p.get("reason") or ""),
        "active": bool(p.get("active")), "youth": bool(p.get("youth")),
        "squad_status": scoring.squad_status_zh(p.get("squad_status")),
        "hg": bool(hg_club), "hg_nation": bool(hg_nation),
        "home_grown_clubs": p.get("home_grown_clubs") or [],
        "home_grown_nations_zh": p.get("home_grown_nations_zh") or [],
        # club-context realism (v1.6)
        "realistic": bool(ri.get("realistic", True)),
        "affordable": bool(ri.get("affordable", True)),
        "unrealistic_reasons": ri.get("reasons") or [],
        "own_club": bool(ri.get("own_club")),
        "value_unknown": bool(ri.get("value_unknown")),
        "expiring": bool(ri.get("expiring")),
    }


def staff_row(s: dict, job: str | None = None, snap: dict | None = None, managed_uid: int | None = None,
              changes: dict | None = None, rctx: dict | None = None) -> dict:
    game_valid = None
    if job:
        cache = None
        if snap is not None:
            cache = snap.setdefault("staff_job_cache", {}).setdefault(job, {})
        sc = cache.get(s["uid"]) if cache is not None else None
        if sc is None:
            sc = scoring.score_for_job(s, job)
            if cache is not None:
                cache[s["uid"]] = sc
        total, game, custom, rating = sc.get("total"), sc.get("game"), sc.get("custom"), sc.get("rating")
        game_valid = sc.get("rating_valid")
        stars = scoring.stars_abs(total) if total is not None else 0.0
    else:
        total, game, custom, rating, stars = s.get("staff_score"), s.get("game_score"), s.get("custom_score"), s.get("game_rating"), s.get("stars_abs", 0)
        game_valid = s.get("game_rating_valid")
    d = changes.get(str(s["uid"])) if changes else None
    ri = {"realistic": True, "affordable": True, "reasons": [], "club_rep": 0, "own_club": False, "contract_years": None}
    if snap is not None:
        if rctx is None:
            rctx = _staff_realism_ctx(snap, managed_uid)
        ri = _staff_realism(s, snap, rctx)
    return {
        "uid": s["uid"], "name": s["display_name"], "name_en": s["name_en"], "age": s["age"],
        "job": s.get("job"), "job_label": s.get("job_label") or (scoring.JOBS_CFG["jobs"].get(job or "", {}) or {}).get("label") or "—",
        "score_job": job or s.get("job"),
        "score_job_label": (scoring.JOBS_CFG["jobs"].get(job or "", {}) or {}).get("label") or s.get("job_label") or "—",
        "job_category": s.get("job_category") or (scoring.JOBS_CFG["jobs"].get(job or "", {}) or {}).get("category") or "其他",
        "club_uid": s.get("club_uid"), "club": s.get("club_name") or "", "club_short": (snap["clubs"].get(s.get("club_uid"), {}).get("short_zh") if snap and s.get("club_uid") else "") or "",
        "club_rep": ri.get("club_rep", 0),
        "score": total, "game_rating": rating, "game_score": game, "custom_score": custom, "stars": stars,
        "game_rating_valid": bool(game_valid) if game_valid is not None else None,
        "tags": s.get("tags") or [], "wage": s.get("wage"), "contract_end": s.get("contract_end"),
        "free_agent": bool(s.get("free_agent") or not s.get("club_uid")), "has_contract": bool(s.get("has_contract")),
        "ca": s.get("ca"), "pa": s.get("pa"), "reason": s.get("reason") or "",
        "current_job_label": "自由身" if not s.get("job") else (s.get("job_label") or "—"),
        "pref_press": (s.get("preferences") or {}).get("trigger_press"),
        "pref_tempo": (s.get("preferences") or {}).get("tempo"),
        "pref_training": (s.get("preferences") or {}).get("hardness_of_training"),
        "dscore": (d or {}).get("ca"),
        # club-context realism (v1.6)
        "realistic": bool(ri.get("realistic", True)),
        "affordable": bool(ri.get("affordable", True)),
        "unrealistic_reasons": ri.get("reasons") or [],
        "own_club": bool(ri.get("own_club")),
        "expiring": bool(ri.get("expiring")),
        "contract_years": ri.get("contract_years"),
    }


# ---------------------------------------------------------------------------
# meta
# ---------------------------------------------------------------------------

def meta(engine) -> dict:
    return {
        "app_version": APP_VERSION,
        "attr_zh": scoring.ATTR_ZH,
        "staff_attr_zh": scoring.STAFF_ATTR_ZH,
        "positions": scoring.POSITIONS,
        "pos_groups": scoring.POS_GROUPS,
        "pos_group_zh": POS_GROUP_ZH,
        "roles": [{"key": r["key"], "label": r["label"], "group": r["group"], "positions": r["positions"]} for r in scoring.ROLES],
        "role_aliases": scoring.ROLE_ALIASES,
        "presets": [{"key": k, "label": v["label"], "desc": v["desc"], "weights": v["weights"]} for k, v in scoring.PRESETS.items()],
        "default_preset": scoring.DEFAULT_PRESET,
        "tags": TAG_LIST,
        "jobs": [{"job": j, "label": v["label"], "category": v["category"], "hireable": v["hireable"]}
                 for j, v in scoring.JOBS_CFG["jobs"].items() if v["hireable"]],
        "job_categories": scoring.JOBS_CFG["categories"],
        "formations": FORMATIONS,
        "tags_cfg": scoring.TAGS_CFG,
        "staff_scoring": {
            "model_weight": scoring.STAFF_MODEL_WEIGHT,
            "game_weight": scoring.STAFF_GAME_WEIGHT,
            "min_valid_rating": scoring.STAFF_MIN_VALID_RATING,
            "note": "综合评分 = 岗位适配分 × 75% + 游戏评级 × 25%（评级 0/1 按未评定处理）",
        },
        "realism_rules": {
            "rep_factor": REP_FACTOR_BASE,
            "rep_factor_expiring": REP_FACTOR_EXPIRING,
            "rep_factor_youth": REP_FACTOR_YOUTH,
            "rep_factor_player": REP_FACTOR_PLAYER,
            "staff_max_hire_age": STAFF_MAX_HIRE_AGE,
            "note": "身价 ≤ 转会预算 · 周薪 ≤ 周薪空间 · 俱乐部与球员声望在本队可及范围内",
        },
    }


# ---------------------------------------------------------------------------
# players list / rankings / search
# ---------------------------------------------------------------------------

SORT_KEYS = {"score", "ca", "pa", "role", "ready", "potential", "age", "value", "wage", "name", "growth", "gap", "cost", "contract"}


def query_players(snap: dict, args: dict, settings: dict) -> dict:
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    scope = args.get("star_scope") or settings.get("star_scope") or "abs"
    pool = args.get("pool") or "active"
    managed_uid = _managed_uid(snap, args)
    changes = _changes_map(snap)
    players = snap["players"]
    free_agent_only = str(args.get("free_agent", "")).lower() in ("1", "true", "yes", "on")

    if pool == "all":
        base = players
    elif pool == "women":
        base = [p for p in players if p.get("active") and p.get("female")]
    elif pool == "free":
        base = [p for p in players if not p.get("club_uid") and not p.get("female")]
    elif pool == "youth":
        base = [p for p in players if p.get("active") and p.get("youth") and not p.get("female")]
    else:
        base = [p for p in players if p.get("active") and not p.get("female")]
    if free_agent_only:
        # free agents have no club_uid and are excluded from the "active" pool
        base = [p for p in players if not p.get("club_uid") and not p.get("female")]
    hidden_active = sum(1 for p in players if not (p.get("active") and not p.get("female")))

    q = (args.get("q") or "").strip().lower()
    league = _int(args.get("league"))
    club = _int(args.get("club"))
    pos = (args.get("pos") or "").strip().upper()
    role = args.get("role") or None
    if role not in scoring.ROLE_BY_KEY:
        role = None
    age_min, age_max = _int(args.get("age_min")), _int(args.get("age_max"))
    ca_min, ca_max = _int(args.get("ca_min")), _int(args.get("ca_max"))
    pa_min, pa_max = _int(args.get("pa_min")), _int(args.get("pa_max"))
    gap_min = _int(args.get("gap_min"))
    value_max = _float(args.get("value_max"))
    wage_max = _float(args.get("wage_max"))
    contract_max = _float(args.get("contract_max"))
    exclude_club = _int(args.get("exclude_club"))
    foot = (args.get("foot") or "").strip()
    tags = [t.strip() for t in (args.get("tags") or "").split(",") if t.strip()]
    tag_mode = (args.get("tag_mode") or "and").lower()
    tagset = set(tags)
    realistic_only = str(args.get("realistic", "")).lower() in ("1", "true", "yes", "on")
    affordable_only = str(args.get("affordable", "")).lower() in ("1", "true", "yes", "on")
    # v1.12 transfer-related filters (loan / squad status / contract / offers / movement)
    loan_status = (args.get("loan_status") or "").strip().lower()
    squad_statuses = {s.strip() for s in (args.get("squad_status") or "").split(",") if s.strip()}
    expiring_only = str(args.get("expiring", "")).lower() in ("1", "true", "yes", "on")
    has_offer_only = str(args.get("has_offer", "")).lower() in ("1", "true", "yes", "on")
    moved_only = str(args.get("moved", "")).lower() in ("1", "true", "yes", "on")
    listed_status = (args.get("listed_status") or "").strip().lower()
    offers_by_uid = snap.get("offers_by_uid") or {}
    rctx = _realism_ctx(snap, managed_uid, args)
    realism_applied = bool((realistic_only or affordable_only) and managed_uid)
    hidden_unrealistic = 0

    out = []
    for p in base:
        if club is not None and p.get("club_uid") != club:
            continue
        if exclude_club is not None and p.get("club_uid") == exclude_club:
            continue
        if league is not None and p.get("league_id") != league:
            continue
        if pos:
            if pos in scoring.POS_GROUPS:
                if p.get("pos_group") != pos:
                    continue
            elif pos in scoring.POSITIONS:
                if p.get("best_pos") != pos:
                    continue
        if role:
            if role not in (p.get("role_scores") or {}):
                continue
        if age_min is not None and (p.get("age") or 0) < age_min:
            continue
        if age_max is not None and (p.get("age") or 99) > age_max:
            continue
        if ca_min is not None and (p.get("ca") or 0) < ca_min:
            continue
        if ca_max is not None and (p.get("ca") or 0) > ca_max:
            continue
        if pa_min is not None and (p.get("pa") or 0) < pa_min:
            continue
        if pa_max is not None and (p.get("pa") or 0) > pa_max:
            continue
        if gap_min is not None and ((p.get("pa") or 0) - (p.get("ca") or 0)) < gap_min:
            continue
        if value_max is not None and (p.get("value") is None or p["value"] > value_max):
            continue
        if wage_max is not None and (p.get("wage") is None or p["wage"] > wage_max):
            continue
        if contract_max is not None and (p.get("contract_years") is None or p["contract_years"] > contract_max):
            continue
        if foot:
            lf, rf = p.get("left_foot") or 0, p.get("right_foot") or 0
            if foot == "left" and not (lf >= 15 and lf > rf):
                continue
            if foot == "right" and not (rf >= 15 and rf > lf):
                continue
            if foot == "both" and not (lf >= 15 and rf >= 15):
                continue
        if tagset:
            pt = set(p.get("tags") or [])
            ok = tagset <= pt if tag_mode == "and" else bool(tagset & pt)
            if not ok:
                continue
        if q:
            hay = (p.get("name_zh") or "") + " " + (p.get("name_en") or "") + " " + (p.get("club_short") or "") + " " + (p.get("club_name") or "")
            if q not in hay.lower():
                continue
        if loan_status:
            on_loan = bool(p.get("on_loan"))
            is_out = bool(on_loan and managed_uid is not None
                          and p.get("loan_parent_uid") == managed_uid and p.get("club_uid") != managed_uid)
            if loan_status == "out" and not is_out:
                continue
            if loan_status == "in" and not (on_loan and not is_out):
                continue
            if loan_status == "on_loan" and not on_loan:
                continue
            if loan_status == "not_loan" and on_loan:
                continue
        if squad_statuses and p.get("squad_status") not in squad_statuses:
            continue
        if expiring_only and not (p.get("contract_years") is not None and p["contract_years"] <= 1.0):
            continue
        if has_offer_only and not offers_by_uid.get(p["uid"]):
            continue
        if moved_only and not ((changes or {}).get(str(p["uid"])) or {}).get("club_moved"):
            continue
        if listed_status:
            per = p.get("transfer_status") or {}
            if listed_status == "listed" and not per.get("listed"):
                continue
            if listed_status == "loan_listed" and not per.get("loan_listed"):
                continue
            if listed_status == "both" and not (per.get("listed") and per.get("loan_listed")):
                continue
        if realism_applied:
            ri = _player_realism(p, snap, rctx)
            if realistic_only and not ri["realistic"]:
                hidden_unrealistic += 1
                continue
            if affordable_only and not ri["affordable"]:
                hidden_unrealistic += 1
                continue
        out.append(p)

    sort = args.get("sort") or ("role" if role else "score")
    if sort not in SORT_KEYS:
        sort = "score"
    order = (args.get("order") or "desc").lower()
    desc = order != "asc"

    def sk(p):
        if sort == "score":
            v = p["preset_scores"].get(preset, 0)
        elif sort == "role":
            v = (p.get("role_scores") or {}).get(role) if role else p.get("best_role_score")
            v = v if v is not None else -1
        elif sort == "ca":
            v = p.get("ca") if p.get("ca") is not None else -1
        elif sort == "pa":
            v = p.get("pa") if p.get("pa") is not None else -1
        elif sort == "ready":
            v = p.get("ready") or 0
        elif sort == "potential":
            v = p.get("potential") or 0
        elif sort == "age":
            v = p.get("age") or 0
        elif sort == "value":
            v = p.get("value") if p.get("value") is not None else -1
        elif sort == "wage":
            v = p.get("wage") if p.get("wage") is not None else -1
        elif sort == "growth":
            v = p["features"].get("growth") or 0
        elif sort == "gap":
            v = (p.get("pa") or 0) - (p.get("ca") or 0)
        elif sort == "cost":
            v = p["features"].get("cost") if p["features"].get("cost") is not None else -1
        elif sort == "contract":
            v = p.get("contract_years") if p.get("contract_years") is not None else 99
        elif sort == "name":
            v = p.get("display_name") or ""
        else:
            v = p["preset_scores"].get(preset, 0)
        return v

    if sort == "name":
        out.sort(key=sk, reverse=not desc)
    else:
        out.sort(key=sk, reverse=desc)

    total = len(out)
    page_size = min(200, max(10, _int(args.get("page_size"), 50) or 50))
    page = max(1, _int(args.get("page"), 1) or 1)
    start = (page - 1) * page_size
    rows = [player_row(p, snap, preset, scope, managed_uid, changes, rctx) for p in out[start:start + page_size]]

    notes = []
    if pool == "active" and hidden_active:
        notes.append(f"范围：现役男足（有俱乐部 · 35 岁及以下）；已隐藏 {hidden_active} 名女足、退役及 35 岁以上球员")
    if realism_applied:
        tv = rctx.get("transfer_budget")
        room = rctx.get("wage_room")
        if rctx.get("has_budget"):
            btxt = f"转会预算 {_m(tv)} · 周薪空间 {_m(room)}/周"
        else:
            btxt = "声望范围"
        which = "现实目标" if realistic_only else "预算内球员"
        notes.append(f"{which} · {rctx.get('club_short') or '本队'}（声望 {rctx.get('club_rep') or '—'} · {btxt}）· 另隐藏 {hidden_unrealistic} 名不现实球员")
    note = "　|　".join(notes) if notes else None
    return {"total": total, "page": page, "page_size": page_size, "rows": rows, "preset": preset,
            "star_scope": scope, "note": note, "hidden_active": hidden_active,
            "realism_applied": realism_applied, "hidden_unrealistic": hidden_unrealistic,
            "realism_ctx": {"club_short": rctx.get("club_short"), "club_rep": rctx.get("club_rep"),
                            "transfer_budget": rctx.get("transfer_budget"), "wage_room": rctx.get("wage_room"),
                            "has_budget": rctx.get("has_budget")}}


# ---------------------------------------------------------------------------
# player detail / history / compare
# ---------------------------------------------------------------------------

def player_detail(snap: dict, uid: int, settings: dict, args: dict) -> dict | None:
    p_base = snap["players_by_uid"].get(uid)
    if not p_base:
        return None
    # lazy detail: heavy fields (attrs / season / personality / traits / top_roles) are not
    # kept in memory; fetch the full record from SQLite on demand.
    full = store.player_full(snap.get("id"), uid)
    p = {**p_base, **full} if full else p_base
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    managed_uid = _managed_uid(snap, args)
    lk = p.get("league_id")
    lg = (snap.get("leagues") or {}).get(lk) if lk else None
    c = snap["clubs"].get(p.get("club_uid")) if p.get("club_uid") else None
    d = (_changes_map(snap) or {}).get(str(uid))
    hist = store.player_history(uid)
    # squad best for group
    squad_best = None
    if managed_uid:
        peers = [x for x in snap["players_by_club"].get(managed_uid, []) if x.get("active") and x.get("pos_group") == p.get("pos_group")]
        if peers:
            squad_best = max(x.get("best_role_score") or 0 for x in peers)
    club_row = None
    if c:
        club_row = {"uid": c["uid"], "name": c["name_zh"], "short": c["short_zh"], "league": lg["short"] if lg else "",
                    "avg_ca": c.get("avg_ca"), "avg_age": c.get("avg_age")}
    rctx = _realism_ctx(snap, managed_uid, args)
    ri = _player_realism(p, snap, rctx)
    # save enum codes / legacy reason strings -> Chinese labels (works on older snapshots too)
    user_p = {**p,
              "squad_status": scoring.squad_status_zh(p.get("squad_status")),
              "reason": scoring.localize_reason(p.get("reason"))}
    if p.get("traits"):
        user_p["traits"] = [scoring.trait_zh(t) for t in p["traits"]]
    mclub = (snap.get("clubs") or {}).get(managed_uid) if managed_uid is not None else None
    managed_nation = mclub.get("nation_id") if mclub else None
    if "hg_club" not in user_p:
        user_p["hg_club"] = bool(managed_uid is not None and managed_uid in (p.get("home_grown_clubs") or []))
    if "hg_nation" not in user_p:
        user_p["hg_nation"] = bool(managed_nation is not None and managed_nation in (p.get("home_grown_nations") or []))
    if p.get("on_loan") and managed_uid is not None:
        user_p["loan_out"] = bool(p.get("loan_parent_uid") == managed_uid and p.get("club_uid") != managed_uid)
    return {
        "player": user_p, "club": club_row, "league": {"id": lk, "short": lg["short"] if lg else ""},
        "managed_uid": managed_uid, "preset": preset, "squad_best": squad_best,
        "change": d, "history": hist,
        "realism": ri, "realism_ctx": {"club_short": rctx.get("club_short"), "club_rep": rctx.get("club_rep"),
                                       "transfer_budget": rctx.get("transfer_budget"), "wage_room": rctx.get("wage_room")},
        "age_curve": round(scoring.age_curve(p.get("age") or 30, p.get("best_pos")), 2),
        "role_info": {k: {"label": scoring.ROLE_BY_KEY[k]["label"], "group": scoring.ROLE_BY_KEY[k]["group"],
                           "positions": scoring.ROLE_BY_KEY[k]["positions"]}
                      for k in (p.get("role_scores") or {}) if k in scoring.ROLE_BY_KEY},
        "star_labels": {"scope": "绝对星级 / 联赛内星级均为 0.5★ 步进"},
        "key_attrs": scoring.key_attrs_for(p),
        "role_label": (scoring.ROLE_BY_KEY[p["best_role"]]["label"] if p.get("best_role") in scoring.ROLE_BY_KEY else ""),
    }


def compare_players(snap: dict, uids: list[int], settings: dict, args: dict) -> dict:
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    managed_uid = _managed_uid(snap, args)
    changes = _changes_map(snap)
    rctx = _realism_ctx(snap, managed_uid, args)
    players = [snap["players_by_uid"].get(u) for u in uids]
    players = [p for p in players if p]
    out = []
    for p in players:
        full = store.player_full(snap.get("id"), p["uid"]) or {}
        pf = {**p, **full}
        out.append({
            "row": player_row(p, snap, preset, args.get("star_scope") or "abs", managed_uid, changes, rctx),
            "attrs": pf.get("attrs") or {}, "personality": pf.get("personality") or {}, "positions": pf.get("positions") or p.get("positions") or {},
            "role_scores": pf.get("role_scores") or p.get("role_scores") or {}, "top_roles": pf.get("top_roles") or [],
            "features": pf.get("features") or p.get("features") or {}, "preset_scores": pf.get("preset_scores") or p.get("preset_scores") or {},
            "season": pf.get("season") or {}, "traits": [scoring.trait_zh(t) for t in (pf.get("traits") or [])],
            "value": pf.get("value"), "wage": pf.get("wage"), "contract_years": pf.get("contract_years"),
            "height_cm": pf.get("height_cm"), "left_foot": pf.get("left_foot"), "right_foot": pf.get("right_foot"),
            "stars_abs": p["stars_abs"], "stars_league": p["stars_league"],
            "reason": scoring.localize_reason(pf.get("reason")), "tags": pf.get("tags") or [],
            "key_attrs": scoring.key_attrs_for(pf),
        })
    return {"players": out, "preset": preset}


# ---------------------------------------------------------------------------
# squads / overview / best XI
# ---------------------------------------------------------------------------

def _club_row(snap: dict, club: dict) -> dict:
    lid = club.get("league_id")
    lg = (snap.get("leagues") or {}).get(lid) if lid else None
    row = {"uid": club["uid"], "name": club["name_zh"], "short": club["short_zh"],
           "league_id": lid, "league": lg["short"] if lg else "", "reputation": club.get("reputation"),
           "last_league_position": club.get("last_league_position"),
           "avg_ca": club.get("avg_ca"), "avg_age": club.get("avg_age"), "max_ca": club.get("max_ca"),
           "n": club.get("n"), "value_sum": club.get("value_sum")}
    if club.get("is_national"):
        row.update({"is_national": True, "national_team_id": club.get("national_team_id"),
                    "nation": club.get("nation_zh") or "", "level": club.get("level") or "",
                    "league": club.get("level") or "国家队"})
    else:
        row["is_national"] = False
    return row


def _fallback_team_label(slot: int) -> str:
    if slot == 0:
        return "一线队"
    if slot == 1:
        return "U21"
    if slot == 2:
        return "U18"
    return f"梯队 {slot + 1}"


def _loan_out_players(snap: dict, club_uid: int) -> list[dict]:
    """Active players owned by `club_uid` but currently on loan at another club."""
    src = (snap.get("loan_out_by_club") or {}).get(club_uid) or []
    return [p for p in src if p.get("active")]


def club_teams(snap: dict, club_uid: int) -> list[dict]:
    """Squads/teams of a club with Chinese labels and active player counts."""
    club = snap["clubs"].get(club_uid) or {}
    if club.get("is_national"):
        return []
    allp = [p for p in snap["players_by_club"].get(club_uid, []) if p.get("active")]
    counts: dict[int, int] = {}
    for p in allp:
        slot = p.get("team_slot")
        slot = 0 if slot is None else int(slot)
        counts[slot] = counts.get(slot, 0) + 1
    meta: dict[int, dict] = {}
    for t in club.get("teams") or []:
        slot = t.get("slot")
        if slot is None:
            continue
        slot = int(slot)
        meta[slot] = {"slot": slot, "team_id": t.get("team_id"),
                      "label": t.get("label") or _fallback_team_label(slot)}
    for slot in counts:
        if slot not in meta:
            meta[slot] = {"slot": slot, "team_id": None, "label": _fallback_team_label(slot)}
    loans = _loan_out_players(snap, club_uid)
    if loans:
        meta[-1] = {"slot": -1, "team_id": None, "label": "外租球员"}
    out = []
    for slot in sorted(s for s in meta if s >= 0):
        item = dict(meta[slot])
        item["count"] = counts.get(slot, 0)
        out.append(item)
    if -1 in meta:
        item = dict(meta[-1])
        item["count"] = len(loans)
        out.append(item)
    return out


def _select_team_slots(args: dict | None, teams: list[dict]) -> list[int] | None:
    """Resolve requested team slots (multi-select); default is the first team + loan-outs."""
    if not teams:
        return None
    selectable = [t["slot"] for t in teams if (t.get("count") or 0) > 0]
    if not selectable:
        selectable = [t["slot"] for t in teams]
    pref = 0 if 0 in selectable else selectable[0]
    default = [pref] + ([-1] if (-1 in selectable and pref != -1) else [])
    raw = (args or {}).get("team_slots")
    if raw is None or raw == "":
        iy = str((args or {}).get("include_youth", "")).lower() in ("1", "true")
        if iy:
            return sorted(set(selectable))
        return default
    if isinstance(raw, (list, tuple, set)):
        parts = list(raw)
    else:
        parts = str(raw).split(",")
    req: list[int] = []
    for x in parts:
        try:
            req.append(int(str(x).strip()))
        except Exception:
            pass
    sel = sorted({s for s in req if s in selectable})
    return sel or default


def _squad_players(snap: dict, club_uid: int, include_youth: bool = False,
                   team_slots: list[int] | None = None) -> tuple[list[dict], list[dict]]:
    club = snap["clubs"].get(club_uid) or {}
    if club.get("is_national"):
        pool = list(snap["players_by_club"].get(club_uid, []))
        return pool, pool
    allp = [p for p in snap["players_by_club"].get(club_uid, []) if p.get("active")]
    loans = _loan_out_players(snap, club_uid)

    def _slot(p: dict) -> int:
        s = p.get("team_slot")
        return 0 if s is None else int(s)

    if not allp and not loans:
        return [], []
    if team_slots is None:
        if include_youth:
            combined = allp + loans
            return combined, combined
        first = [p for p in allp if _slot(p) == 0]
        if len(first) < 8:
            return allp, allp
        return first + loans, allp
    wanted = set(team_slots)
    selected = [p for p in allp if _slot(p) in wanted]
    if -1 in wanted:
        selected = selected + loans
    return selected, allp


def _required_slots(snap: dict) -> dict:
    """Slot count per position group from the user's first tactic (formation digits)."""
    tactics = snap.get("tactics") or []
    formation = tactics[0]["formation"] if tactics else "4-4-2"
    try:
        nums = [int(x) for x in formation.split("-") if x.isdigit()]
    except Exception:
        nums = [4, 4, 2]
    if len(nums) >= 4:
        return {"GK": 1, "DEF": nums[0], "MID": nums[1], "ATT": nums[2] + nums[3]}
    if len(nums) == 3:
        return {"GK": 1, "DEF": nums[0], "MID": nums[1], "ATT": nums[2]}
    return {"GK": 1, "DEF": 4, "MID": 4, "ATT": 2}


def _diagnose(snap: dict, squad: list[dict], managed_uid: int | None = None) -> dict:
    req = _required_slots(snap)
    out = {}
    for g in GROUP_ORDER:
        grp = [p for p in squad if p.get("pos_group") == g]
        grp_sorted = sorted(grp, key=lambda x: -(x.get("best_role_score") or 0))
        scores = [p.get("best_role_score") or 0 for p in grp]
        thr = 56.0 if g == "GK" else 62.0
        weak_best = 52.0 if g == "GK" else 58.0
        ready = [p for p in grp if (p.get("best_role_score") or 0) >= thr]
        avg_age = round(sum(p.get("age") or 0 for p in grp) / len(grp), 1) if grp else None
        best = round(scores[0], 1) if scores else 0.0
        second = round(scores[1], 1) if len(scores) > 1 else 0.0
        need = None
        if len(ready) < req.get(g, 0):
            need = req.get(g, 0) - len(ready)
        if best < weak_best:
            need = (need or 0) + 1
        out[g] = {"group": g, "zh": POS_GROUP_ZH[g], "count": len(grp), "ready_count": len(ready),
                  "required": req.get(g, 0), "best": best, "second": second, "avg_age": avg_age,
                  "avg_role": round(sum(scores) / len(scores), 1) if scores else 0.0,
                  "needs": need, "weak": bool(need),
                  "best_player": player_row(grp_sorted[0], snap, "balanced", "abs", managed_uid, _changes_map(snap)) if grp_sorted else None}
    return out


def _affordability(snap: dict, p: dict, budget: dict | None, club_is_managed: bool) -> tuple[bool | None, dict]:
    """Return (affordable, penalty_detail)."""
    if not club_is_managed or not budget:
        return None, {}
    tv = budget.get("transfer_budget_remaining")
    room = budget.get("wage_room_weekly")
    val = p.get("value")
    wage = p.get("wage")
    ok_value = True if (tv is None or val is None) else val <= tv
    ok_wage = True if (room is None or wage is None) else wage <= max(0, room)
    return bool(ok_value and ok_wage), {"value_over": (val - tv) if (tv is not None and val is not None and val > tv) else 0,
                                        "wage_over": (wage - room) if (room is not None and wage is not None and wage > max(0, room)) else 0,
                                        "ok_value": ok_value, "ok_wage": ok_wage}


def _cost_penalty(snap: dict, p: dict, budget: dict | None, club_is_managed: bool) -> float:
    if not club_is_managed or not budget:
        return 0.0
    pen = 0.0
    tv = budget.get("transfer_budget_remaining")
    room = budget.get("wage_room_weekly")
    if tv and p.get("value") and p["value"] > tv:
        pen += min(10.0, 10.0 * (p["value"] - tv) / max(tv, 1))
    if room is not None and p.get("wage") and p["wage"] > max(0, room):
        r = max(0, room)
        pen += min(8.0, 8.0 * (p["wage"] - r) / max(r if r > 0 else p["wage"], 1))
    elif room is not None and room <= 0 and p.get("wage") and p["wage"] > 0:
        pen += 8.0
    return pen


def _need_candidates(snap: dict, club_uid: int, group: str, diagnosis: dict, preset: str, scope: str,
                     budget: dict | None, club_is_managed: bool, limit: int = 12, managed_uid: int | None = None,
                     rctx: dict | None = None) -> tuple[list[dict], int]:
    """Realistic (budget + reputation aware) candidates for a weak position group.

    Returns (rows, total_realistic_count).  Unrealistic players are excluded for the
    managed club; when no budget is available only reputation is checked.
    """
    if managed_uid is None:
        managed_uid = _managed_uid(snap)
    if rctx is None:
        rctx = _realism_ctx(snap, managed_uid)
    changes = _changes_map(snap)
    squad_uids = {p["uid"] for p in snap["players_by_club"].get(club_uid, [])}
    base_best = diagnosis[group]["best"] if group in diagnosis else 0.0
    need_bonus = 3.0 if (diagnosis.get(group, {}).get("ready_count", 0) < diagnosis.get(group, {}).get("required", 0)) else 0.0
    if base_best < (52.0 if group == "GK" else 58.0):
        need_bonus += 5.0
    cands = []
    for p in snap["players"]:
        if not p.get("active") or p.get("female") or p["uid"] in squad_uids or p.get("pos_group") != group:
            continue
        if p.get("club_uid") == club_uid:
            continue
        if p.get("team_slot") not in (0, None) and p.get("age", 0) >= 23:
            continue
        ri = _player_realism(p, snap, rctx)
        if club_is_managed and not ri["realistic"]:
            continue
        d_role = (p.get("best_role_score") or 0) - base_best
        fit = p["preset_scores"].get(preset, 0) + 0.25 * d_role + need_bonus - _cost_penalty(snap, p, budget, club_is_managed)
        cands.append((fit, p, ri))
    cands.sort(key=lambda x: -x[0])
    total = len(cands)
    out = []
    for fit, p, ri in cands[:limit]:
        row = player_row(p, snap, preset, scope, managed_uid, changes, rctx)
        row["fit"] = round(fit, 1)
        row["delta_role"] = round((p.get("best_role_score") or 0) - base_best, 1)
        row["affordable"] = ri["affordable"]
        row["realistic"] = ri["realistic"]
        row["unrealistic_reasons"] = ri["reasons"]
        row["afford_detail"] = {"value_over": ri.get("value_over", 0), "wage_over": ri.get("wage_over", 0),
                                "ok_value": "身价超预算" not in ri["reasons"], "ok_wage": "周薪超空间" not in ri["reasons"]}
        out.append(row)
    return out, total


def _upgrade_candidates(snap: dict, club_uid: int, diagnosis: dict, preset: str, managed_uid: int,
                        rctx: dict) -> list[tuple]:
    """All realistic affordable upgrades over the squad's best role score per group."""
    squad_uids = {p["uid"] for p in snap["players_by_club"].get(club_uid, [])}
    cands = []
    for p in snap["players"]:
        if not p.get("active") or p.get("female") or p["uid"] in squad_uids or p.get("club_uid") == club_uid:
            continue
        g = p.get("pos_group")
        if g not in diagnosis:
            continue
        base_best = diagnosis[g]["best"]
        d_role = (p.get("best_role_score") or 0) - base_best
        if d_role < 1.0 or (p.get("best_role_score") or 0) < 55.0:
            continue
        ri = _player_realism(p, snap, rctx)
        if not ri["realistic"]:
            continue
        nb = 3.0 if diagnosis[g]["ready_count"] < diagnosis[g]["required"] else 0.0
        if base_best < (52.0 if g == "GK" else 58.0):
            nb += 5.0
        fit = p["preset_scores"].get(preset, 0) + 0.25 * d_role + nb
        cands.append((fit, p, ri, d_role))
    cands.sort(key=lambda x: -x[0])
    return cands


def _upgrade_row(snap: dict, p: dict, preset: str, scope: str, managed_uid: int, changes: dict | None,
                 rctx: dict, fit: float, ri: dict, d_role: float) -> dict:
    row = player_row(p, snap, preset, scope, managed_uid, changes, rctx)
    row["fit"] = round(fit, 1)
    row["delta_role"] = round(d_role, 1)
    row["affordable"] = ri["affordable"]
    row["realistic"] = ri["realistic"]
    row["unrealistic_reasons"] = ri["reasons"]
    return row


def _upgrade_targets(snap: dict, club_uid: int, diagnosis: dict, preset: str, scope: str,
                     managed_uid: int | None, limit: int = 40, rctx: dict | None = None,
                     cache_key=None) -> tuple[list[dict], int]:
    """Affordable, realistic upgrades over the current squad's best role score per group."""
    if managed_uid is None:
        managed_uid = _managed_uid(snap)
    if rctx is None:
        rctx = _realism_ctx(snap, managed_uid)
    changes = _changes_map(snap)
    cands = None
    cache = None
    if cache_key is not None:
        cache = snap.setdefault("_upgrade_cache", {})
        cands = cache.get(cache_key)
    if cands is None:
        cands = _upgrade_candidates(snap, club_uid, diagnosis, preset, managed_uid, rctx)
        if cache is not None:
            cache[cache_key] = cands
    total = len(cands)
    out = [_upgrade_row(snap, p, preset, scope, managed_uid, changes, rctx, fit, ri, d_role)
           for fit, p, ri, d_role in cands[:limit]]
    return out, total


def upgrade_targets_view(snap: dict, args: dict, settings: dict) -> dict:
    """Paginated realistic affordable upgrade targets for the managed club (球探 → 引援)."""
    managed_uid = _managed_uid(snap, args)
    club = snap["clubs"].get(managed_uid) if managed_uid else None
    if not club or club.get("is_national"):
        return {"rows": [], "total": 0, "page": 1, "page_size": 6, "pages": 0}
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    scope = args.get("star_scope") or settings.get("star_scope") or "abs"
    teams = club_teams(snap, managed_uid)
    team_slots = _select_team_slots(args, teams)
    squad, _allp = _squad_players(snap, managed_uid, team_slots=team_slots)
    diagnosis = _diagnose(snap, squad, managed_uid)
    rctx = _realism_ctx(snap, managed_uid, args)
    key = (managed_uid, preset, tuple(team_slots or ()))
    cache = snap.setdefault("_upgrade_cache", {})
    cands = cache.get(key)
    if cands is None:
        cands = _upgrade_candidates(snap, managed_uid, diagnosis, preset, managed_uid, rctx)
        cache[key] = cands
    total = len(cands)
    page_size = min(50, max(4, _int(args.get("page_size"), 6) or 6))
    page = max(1, _int(args.get("page"), 1) or 1)
    pages = max(1, (total + page_size - 1) // page_size)
    start = (page - 1) * page_size
    changes = _changes_map(snap)
    rows = [_upgrade_row(snap, p, preset, scope, managed_uid, changes, rctx, fit, ri, d_role)
            for fit, p, ri, d_role in cands[start:start + page_size]]
    return {"rows": rows, "total": total, "page": page, "page_size": page_size, "pages": pages,
            "preset": preset, "star_scope": scope, "club": _club_row(snap, club),
            "realism_ctx": {"club_short": rctx.get("club_short"), "club_rep": rctx.get("club_rep"),
                            "transfer_budget": rctx.get("transfer_budget"), "wage_room": rctx.get("wage_room"),
                            "has_budget": rctx.get("has_budget")}}


def _registration(squad: list[dict], managed_uid: int | None) -> dict:
    hg = [p for p in squad if managed_uid and managed_uid in (p.get("home_grown_clubs") or [])]
    u21 = [p for p in squad if (p.get("age") or 99) <= 21]
    return {"squad_size": len(squad), "home_grown": len(hg), "u21": len(u21),
            "non_hg": len(squad) - len(hg),
            "home_grown_names": [p["display_name"] for p in sorted(hg, key=lambda p: -(p.get("best_role_score") or 0))[:12]],
            "note": "仅按存档字段统计（本队青训=青训俱乐部含本队；≤21 岁），不代表具体联赛的报名规则"}


def _age_structure(squad: list[dict]) -> dict:
    b = {"≤21": 0, "22-25": 0, "26-29": 0, "30-32": 0, "33+": 0}
    for p in squad:
        a = p.get("age") or 0
        if a <= 21:
            b["≤21"] += 1
        elif a <= 25:
            b["22-25"] += 1
        elif a <= 29:
            b["26-29"] += 1
        elif a <= 32:
            b["30-32"] += 1
        else:
            b["33+"] += 1
    return b


def _wage_structure(squad: list[dict]) -> dict:
    rows = [(p, p.get("wage")) for p in squad if p.get("wage")]
    total = sum(w for _, w in rows)
    top = sorted(rows, key=lambda x: -x[1])[:5]
    return {"total_weekly": total, "median_weekly": statistics.median([w for _, w in rows]) if rows else None,
            "top": [{"uid": p["uid"], "name": p["display_name"], "wage": w, "role": scoring.ROLE_BY_KEY[p["best_role"]]["label"] if p.get("best_role") in scoring.ROLE_BY_KEY else "—",
                     "ca": p.get("ca"), "role_score": p.get("best_role_score")} for p, w in top]}


def _out_list(snap: dict, squad: list[dict], diagnosis: dict, preset: str, scope: str, club_is_managed: bool,
              managed_uid: int | None = None) -> list[dict]:
    if managed_uid is None:
        managed_uid = _managed_uid(snap)
    changes = _changes_map(snap)
    roles = [p.get("best_role_score") or 0 for p in squad]
    med_role = statistics.median(roles) if roles else 0
    wages = [p["wage"] for p in squad if p.get("wage")]
    med_wage = statistics.median(wages) if wages else 0
    out = []
    for p in squad:
        reasons = []
        age = p.get("age") or 0
        role = p.get("best_role_score") or 0
        g = p.get("pos_group")
        gbest = diagnosis.get(g, {}).get("best", 0) if g else 0
        wage = p.get("wage")
        yrs = p.get("contract_years")
        action = None
        if yrs is not None and yrs <= 1:
            reasons.append("合同剩余≤1年")
            action = "到期离队" if age >= 30 and role < gbest - 5 else "启动续约"
        if wage and med_wage and wage >= med_wage * 1.5 and role < med_role:
            reasons.append("薪资高于中位1.5倍")
            action = "转会出售" if action is None else action
        if age >= 30 and role < gbest - 4:
            reasons.append("30岁以上且角色分偏低")
            action = action or "考虑出售"
        if age <= 21 and ((p.get("pa") or 0) - (p.get("ca") or 0)) >= 15 and role < gbest - 3:
            reasons.append("≤21 岁且成长空间≥15")
            action = action or "外租锻炼"
        if not reasons:
            continue
        row = player_row(p, snap, preset, scope, managed_uid, changes)
        row["reasons"] = reasons
        row["action"] = action or "评估"
        out.append(row)
    order = {"到期离队": 0, "转会出售": 1, "考虑出售": 2, "外租锻炼": 3, "启动续约": 4, "评估": 5}
    out.sort(key=lambda r: (order.get(r["action"], 9), -(r.get("wage") or 0)))
    return out[:24]


def squad_view(snap: dict, club_uid: int, args: dict, settings: dict) -> dict | None:
    club = snap["clubs"].get(club_uid)
    if not club:
        return None
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    scope = args.get("star_scope") or settings.get("star_scope") or "abs"
    managed_uid = _managed_uid(snap, args)
    is_national = bool(club.get("is_national"))
    is_managed = club_uid == managed_uid
    budget = snap.get("budget") if (is_managed and not is_national) else None
    teams = [] if is_national else club_teams(snap, club_uid)
    team_slots = None if is_national else _select_team_slots(args, teams)
    include_youth = bool(team_slots and any(s != 0 for s in team_slots))
    squad, allp = _squad_players(snap, club_uid, team_slots=team_slots)
    # loaned-out players are listed with the squad but do not fill current squad needs
    loan_uids = {p["uid"] for p in _loan_out_players(snap, club_uid)}
    avail = [p for p in squad if p["uid"] not in loan_uids]
    changes = _changes_map(snap)
    rctx = _realism_ctx(snap, managed_uid, args)
    rows = [player_row(p, snap, preset, scope, managed_uid, changes, rctx) for p in squad]
    rows.sort(key=lambda r: (-(r.get("role_score") or 0), -(r.get("ca") or 0)))
    diagnosis = _diagnose(snap, avail, managed_uid)
    needs = {}
    needs_total = {}
    if not is_national:
        for g in GROUP_ORDER:
            if diagnosis[g]["weak"]:
                cands, ctotal = _need_candidates(snap, club_uid, g, diagnosis, preset, scope, budget, is_managed,
                                                 managed_uid=managed_uid, rctx=rctx)
                needs[g] = cands
                needs_total[g] = ctotal
    upgrade_targets, upgrade_total = ([], 0)
    if is_managed and not is_national:
        upgrade_targets, upgrade_total = _upgrade_targets(
            snap, club_uid, diagnosis, preset, scope, managed_uid, limit=10, rctx=rctx,
            cache_key=(club_uid, preset, tuple(team_slots or ())))
    total_wage = sum(p.get("wage") or 0 for p in squad)
    club_tactics = _tactics_for(snap, club_uid)
    summary = {
        "n": len(squad), "n_all": len(allp),
        "avg_age": round(sum(p.get("age") or 0 for p in squad) / len(squad), 1) if squad else None,
        "avg_ca": round(sum(p["ca"] for p in squad if p.get("ca") is not None) / max(1, sum(1 for p in squad if p.get("ca") is not None)), 1) if squad else None,
        "total_wage": total_wage,
        "weak_groups": [g for g in GROUP_ORDER if diagnosis[g]["weak"]],
        "formation": (club_tactics or [{}])[0].get("formation") if club_tactics else "4-4-2",
    }
    return {
        "club": _club_row(snap, club), "is_managed": is_managed, "is_national": is_national,
        "budget": budget, "preset": preset, "star_scope": scope,
        "include_youth": include_youth, "team_slots": team_slots, "teams": teams,
        "summary": summary, "rows": rows, "diagnosis": diagnosis, "needs": needs,
        "needs_total": needs_total, "upgrade_targets": upgrade_targets, "upgrade_total": upgrade_total,
        "realism_ctx": {"club_short": rctx.get("club_short"), "club_rep": rctx.get("club_rep"),
                        "transfer_budget": rctx.get("transfer_budget"), "wage_room": rctx.get("wage_room"),
                        "has_budget": rctx.get("has_budget")},
        "out_list": [] if is_national else _out_list(snap, avail, diagnosis, preset, scope, is_managed, managed_uid=managed_uid),
        "registration": _registration(squad, None if is_national else managed_uid),
        "age_structure": _age_structure(squad), "wage_structure": _wage_structure(squad),
        "changes": snap.get("changes") if is_managed else {"available": False},
        "tactics": [
            {"index": t["index"], "name": t["name"], "formation": t["formation"], "mentality_zh": t["mentality_zh"]}
            for t in club_tactics
        ],
    }


def _role_fit_for_pos(p: dict, pos: str) -> float:
    """Best role score among roles that can play `pos` (fallback: best_role_score)."""
    rs = p.get("role_scores") or {}
    best = None
    for k, v in rs.items():
        role = scoring.ROLE_BY_KEY.get(k)
        if role and pos in role["positions"]:
            if best is None or v > best:
                best = v
    if best is None:
        best = p.get("best_role_score") or 0.0
    return best


def _formation_slots(formation: str) -> list[dict]:
    codes = FORMATIONS.get(formation) or FORMATIONS["4-4-2"]
    slots = []
    for i, code in enumerate(codes):
        rk = DEFAULT_ROLE_FOR_POS.get(code)
        slots.append({"number": i, "pos": code, "pos_zh": scoring.POSITIONS.get(code, code), "pos_raw": code,
                      "role_in": rk, "role_in_raw": rk, "role_out": None, "role_out_raw": None,
                      "role_zh": scoring.ROLE_BY_KEY[rk]["label"] if rk in scoring.ROLE_BY_KEY else None})
    return slots


def best_xi(snap: dict, club_uid: int, args: dict, settings: dict) -> dict | None:
    club = snap["clubs"].get(club_uid)
    if not club:
        return None
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    scope = args.get("star_scope") or settings.get("star_scope") or "abs"
    managed_uid = _managed_uid(snap, args)
    changes = _changes_map(snap)
    is_national = bool(club.get("is_national"))
    teams = [] if is_national else club_teams(snap, club_uid)
    team_slots = None if is_national else _select_team_slots(args, teams)
    squad, allp = _squad_players(snap, club_uid, team_slots=team_slots)
    if not is_national:
        loan_uids = {p["uid"] for p in _loan_out_players(snap, club_uid)}
        squad = [p for p in squad if p["uid"] not in loan_uids]  # loaned-out players cannot start for us

    tactics = _tactics_for(snap, club_uid)
    formation_override = args.get("formation")
    tactic_idx = _int(args.get("tactic"), 0) or 0
    if formation_override and formation_override in FORMATIONS:
        tactic = {"index": -1, "name": f"预设阵型 {formation_override}", "style": "", "mentality": "", "mentality_zh": "",
                  "formation": formation_override, "slots": _formation_slots(formation_override)}
    elif tactics:
        tactic = tactics[min(max(0, tactic_idx), len(tactics) - 1)]
    else:
        tactic = {"index": 0, "name": "默认 4-4-2", "style": "", "mentality": "", "mentality_zh": "",
                  "formation": "4-4-2", "slots": _formation_slots("4-4-2")}

    used: set[int] = set()
    slots_out = []
    for sl in tactic["slots"]:
        role_key = sl.get("role_in") or sl.get("role_out")
        pos = sl.get("pos")
        cands = []
        for p in squad:
            if p["uid"] in used:
                continue
            fam = (p.get("positions") or {}).get(pos, 0) if pos else 0
            if pos and fam < scoring.FAME_MIN:
                continue
            rs = p.get("role_scores") or {}
            if role_key and role_key in rs:
                base = rs[role_key]
            elif pos:
                base = _role_fit_for_pos(p, pos)
            else:
                base = p.get("best_role_score") or 0
            score = base + min(20, fam) * 0.12 + (p["preset_scores"].get(preset, 0)) * 0.25
            if p.get("injured") or p.get("sus_suspended"):
                score -= 6.0
            cands.append((score, p))
        cands.sort(key=lambda x: -x[0])
        picks = cands[:3]
        starter = picks[0][1] if picks else None
        if starter:
            used.add(starter["uid"])
        row = lambda pp: player_row(pp, snap, preset, scope, managed_uid, changes) if pp else None  # noqa: E731
        slots_out.append({
            "number": sl["number"], "pos": pos, "pos_zh": sl.get("pos_zh") or scoring.POSITIONS.get(pos or "", ""),
            "role_key": role_key, "role_zh": sl.get("role_zh") or (scoring.ROLE_BY_KEY[role_key]["label"] if role_key in scoring.ROLE_BY_KEY else "通用"),
            "role_raw": sl.get("role_in_raw") or sl.get("role_out_raw") or "",
            "pos_filled": bool(sl.get("pos_filled")),
            "starter": row(starter),
            "starter_score": round(picks[0][0], 1) if picks else None,
            "backup": row(picks[1][1]) if len(picks) > 1 else None,
            "third": row(picks[2][1]) if len(picks) > 2 else None,
            "gap": starter is None or (picks and picks[0][0] < 55),
        })
    bench = sorted([p for p in squad if p["uid"] not in used], key=lambda p: -(p["preset_scores"].get(preset, 0)))[:8]
    return {
        "club": _club_row(snap, club),
        "tactic": {k: tactic.get(k) for k in ("index", "name", "style", "mentality_zh", "formation")},
        "tactics": [{"index": t["index"], "name": t["name"], "formation": t["formation"], "mentality_zh": t["mentality_zh"]} for t in tactics],
        "formations": list(FORMATIONS.keys()), "team_slots": team_slots,
        "slots": slots_out, "bench": [player_row(p, snap, preset, scope, managed_uid, changes) for p in bench],
        "preset": preset, "star_scope": scope,
    }


def overview(snap: dict, args: dict, settings: dict) -> dict:
    managed_uid = _managed_uid(snap, args)
    club_uid = _int(args.get("club")) or managed_uid
    club = snap["clubs"].get(club_uid) if club_uid else None
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    scope = args.get("star_scope") or settings.get("star_scope") or "abs"
    if not club:
        return {"has_club": False}
    is_national = bool(club.get("is_national"))
    sub_args = {"preset": preset, "star_scope": scope, "team": args.get("team"),
                "team_slots": args.get("team_slots"), "include_youth": args.get("include_youth"),
                "tactic": args.get("tactic"), "formation": args.get("formation")}
    sv = squad_view(snap, club_uid, sub_args, settings)
    xi = best_xi(snap, club_uid, sub_args, settings)
    ch = snap.get("changes") or {}
    ch_players = ch.get("players") if ch.get("available") else {}
    up, down, own_up, own_down = [], [], [], []
    own_ca = own_pa = own_moved = 0
    # "本队" CA changes follow the squad/team selection (e.g. first team only when only 一线队 is ticked)
    selected_uids = {r["uid"] for r in (sv.get("rows") or [])}
    selected_labels = "、".join(t["label"] for t in (sv.get("teams") or []) if t["slot"] in (sv.get("team_slots") or []))
    if ch_players:
        for uid_s, d in ch_players.items():
            p = snap["players_by_uid"].get(int(uid_s))
            if not p or not p.get("active"):
                continue
            is_own = (not is_national) and p.get("club_uid") == club_uid and p["uid"] in selected_uids
            if d.get("ca"):
                item = {"uid": p["uid"], "name": p["display_name"], "club": p["club_short"], "delta": d["ca"], "now": d.get("ca_now") or p.get("ca")}
                (up if d["ca"] > 0 else down).append(item)
                if is_own:
                    (own_up if d["ca"] > 0 else own_down).append(item)
            if is_own:
                if d.get("ca"):
                    own_ca += 1
                if d.get("pa"):
                    own_pa += 1
            if d.get("club_moved") and (d.get("club_from") == club_uid or d.get("club_to") == club_uid):
                own_moved += 1
        up.sort(key=lambda x: -x["delta"])
        down.sort(key=lambda x: x["delta"])
        own_up.sort(key=lambda x: -x["delta"])
        own_down.sort(key=lambda x: x["delta"])
    own_summary = {"ca_changed": own_ca, "pa_changed": own_pa, "moved": own_moved}
    cards = []
    advice = []
    weak = [g for g in GROUP_ORDER if sv["diagnosis"][g]["weak"]]
    if weak:
        g = weak[0]
        dg = sv["diagnosis"][g]
        cands = sv["needs"].get(g) or []
        aff = [c for c in cands if c.get("affordable") is not False]
        target = (aff or cands)[0] if cands else None
        sub_txt = f"可用 {dg['ready_count']}/{dg['required']} 人 · 候选 {len(cands)} 人（可负担 {len(aff)} 人）"
        if is_national:
            sub_txt = f"可用 {dg['ready_count']}/{dg['required']} 人 · 队内最佳角色分 {dg['best']:.0f}"
        cards.append({"kind": "weak", "title": "位置短板" if not is_national else "阵容短板", "value": f"{dg['zh']} · 最佳角色分 {dg['best']:.0f}",
                      "sub": sub_txt,
                      "action": {"type": "squad", "group": g}})
    else:
        cards.append({"kind": "weak", "title": "阵容完整度", "value": "各位置组均达标", "sub": "可用人数与角色分达到阈值", "action": None})
    cy = [r for r in sv["rows"] if r.get("contract_years") is not None and r["contract_years"] <= 1]
    if cy and not is_national:
        cards.append({"kind": "contract", "title": "合同年（≤1 年）", "value": f"{len(cy)} 人",
                      "sub": "、".join(r["name"] for r in cy[:3]) + (" 等" if len(cy) > 3 else ""),
                      "action": {"type": "outlist"}})
    if ch.get("available"):
        if not is_national:
            own_n = len(own_up) + len(own_down)
            scope_txt = selected_labels or "本队"
            if own_n:
                top_txt = (f"涨幅最高 {own_up[0]['name']} +{own_up[0]['delta']}" if own_up
                           else f"跌幅最大 {own_down[0]['name']} {own_down[0]['delta']}")
                cards.append({"kind": "changes", "title": "本月 CA 变化（本队）", "value": f"↑{len(own_up)} · ↓{len(own_down)}",
                              "sub": f"{scope_txt} · {top_txt}；全联赛 ↑{len(up)} · ↓{len(down)}", "action": {"type": "changes"}})
            else:
                cards.append({"kind": "changes", "title": "本月 CA 变化（本队）", "value": "↑0 · ↓0",
                              "sub": f"{scope_txt} 本月 CA 持平；全联赛 ↑{len(up)} · ↓{len(down)}", "action": {"type": "changes"}})
        elif up or down:
            cards.append({"kind": "changes", "title": "本月 CA 变化", "value": f"↑{len(up)} · ↓{len(down)}",
                          "sub": (f"涨幅最高 {up[0]['name']} +{up[0]['delta']}" if up else f"跌幅最大 {down[0]['name']} {down[0]['delta']}"),
                          "action": {"type": "changes"}})
        else:
            cards.append({"kind": "changes", "title": "月度快照", "value": "CA / PA 持平",
                          "sub": f"较上次快照（{ch.get('prev_game_date','上一个')}）能力值持平", "action": None})
    reg = sv["registration"]
    if not is_national:
        cards.append({"kind": "reg", "title": "本队青训", "value": f"{reg['home_grown']} 人", "sub": f"阵容 {reg['squad_size']} 人 · ≤21 岁 {reg['u21']} 人 · 非本队青训 {reg['non_hg']} 人", "action": {"type": "registration"}})
    budget = snap.get("budget") if (club_uid == managed_uid and not is_national) else None
    if budget and not is_national:
        tv = budget.get("transfer_budget_remaining")
        room = budget.get("wage_room_weekly")
        cards.append({"kind": "budget", "title": "预算余量", "value": f"转会 {_m(tv)}", "sub": f"周薪空间 {_m(room)}/周（预算 {_m(budget.get('wage_budget_weekly'))}，工资单 {_m(budget.get('wage_payroll_weekly'))}）", "action": None})

    # ---- prioritised action items (rendered as the "本期重点" panel)
    for gi, g in enumerate(weak[:2]):
        dg = sv["diagnosis"][g]
        cands = sv["needs"].get(g) or []
        aff = [c for c in cands if c.get("affordable") is not False]
        target = (aff or cands)[0] if cands else None
        detail = f"可用 {dg['ready_count']}/{dg['required']} 人 · 队内最佳角色分 {dg['best']:.1f}"
        if target and not is_national:
            value_txt = _m(target.get("value")) if target.get("value") is not None else "身价未知"
            detail += f" · 首选 {target['name']}（{target.get('club') or '自由身'}，角色分 {target['role_score']:.0f}，身价 {value_txt}）"
        advice.append({"level": "high", "tag": "补强", "title": f"{dg['zh']}位置补强",
                       "detail": detail, "metric": f"{dg['best']:.0f}",
                       "cta": "查看候选", "action": {"type": "needs", "group": g}})
    if not weak and not is_national:
        advice.append({"level": "ok", "tag": "阵容", "title": "四个位置组均达标",
                       "detail": "可用人数与角色分达到阈值，阵容结构稳定", "metric": "OK",
                       "cta": "查看阵容", "action": {"type": "squad"}})
    if cy and not is_national:
        names = "、".join(r["name"] for r in sorted(cy, key=lambda r: -(r.get("role_score") or 0))[:3])
        advice.append({"level": "high" if len(cy) >= 3 else "medium", "tag": "合同",
                       "title": f"{len(cy)} 名球员进入合同年",
                       "detail": f"{names}{' 等' if len(cy) > 3 else ''} · 合同剩余 1 年以内",
                       "metric": f"{len(cy)}", "cta": "查看续约建议", "action": {"type": "outlist"}})
    outs_all = sv.get("out_list") or [] if not is_national else []
    if outs_all:
        from collections import Counter
        cnt = Counter(r.get("action") or "评估" for r in outs_all)
        top_txt = " · ".join(f"{k} {v} 人" for k, v in cnt.most_common(3))
        advice.append({"level": "medium", "tag": "调整", "title": f"{len(outs_all)} 项阵容调整建议",
                       "detail": top_txt, "metric": f"{len(outs_all)}", "cta": "查看建议", "action": {"type": "outlist"}})
    if ch.get("available") and not is_national and (own_up or own_down):
        lead_txt = f"{own_up[0]['name']} +{own_up[0]['delta']}" if own_up else f"{own_down[0]['name']} {own_down[0]['delta']}"
        advice.append({"level": "low", "tag": "变化",
                       "title": f"本月 CA 上升 {len(own_up)} 人 · 下降 {len(own_down)} 人",
                       "detail": f"变化最大：{lead_txt}", "metric": f"↑{len(own_up)}", "cta": "查看变化", "action": {"type": "changes"}})
    return {
        "has_club": True, "club": sv["club"], "club_uid": club_uid, "is_managed": club_uid == managed_uid,
        "is_national": is_national, "managed_teams": managed_teams(snap), "team": resolve_team(snap, args),
        "budget": budget, "preset": preset, "star_scope": scope,
        "teams": sv.get("teams") or [], "team_slots": sv.get("team_slots"),
        "summary": sv["summary"], "diagnosis": sv["diagnosis"], "cards": cards, "advice": advice,
        "best_xi": xi, "changes": {"available": bool(ch.get("available")), "summary": snap["meta"].get("changes_summary") or {},
                                    "summary_own": own_summary, "scope_label": selected_labels,
                                    "up": up[:40], "down": down[:40],
                                    "up_own": own_up[:40], "down_own": own_down[:40],
                                    "counts": {"all_up": len(up), "all_down": len(down), "own_up": len(own_up), "own_down": len(own_down)}},
        "registration": reg, "tactics": sv["tactics"],
        "national_meta": ({k: club.get(k) for k in ("nation", "nation_zh", "level", "national_team_id", "is_national")} if is_national else {}),
    }


def _m(v) -> str:
    if v is None:
        return "—"
    try:
        v = float(v)
    except Exception:
        return str(v)
    if abs(v) >= 1_000_000:
        return f"{v/1_000_000:.2f}M"
    if abs(v) >= 1_000:
        return f"{v/1_000:.1f}K"
    return f"{v:.0f}"


# ---------------------------------------------------------------------------
# staff views
# ---------------------------------------------------------------------------

HIRE_JOBS = ["manager", "assistant_manager", "coach", "fitness_coach", "goalkeeping_coach", "set_piece_coach",
             "scout", "chief_scout", "loan_manager", "director_of_football", "technical_director",
             "head_of_youth_development", "physio", "head_physio", "doctor", "chief_doctor", "sports_scientist",
             "head_of_sports_science", "performance_analyst", "head_performance_analyst", "recruitment_analyst"]


def _staff_match(s: dict, q: str) -> bool:
    hay = (s.get("name_zh") or "") + " " + (s.get("name_en") or "") + " " + (s.get("club_name") or "")
    return q in hay.lower()


def _staff_hireable_candidate(s: dict) -> bool:
    """Exclude board members (chairperson/director/owner...) and jobless non-free-agents.

    Board rows carry placeholder 20/20 attributes in FM27 saves; scoring them as coaches
    or assistants produced bogus 100-point candidates.  Free agents (job=None, no club)
    remain eligible.
    """
    if s.get("is_human_manager"):
        return False
    job = s.get("job")
    if job:
        cfg = scoring.JOBS_CFG["jobs"].get(job)
        if cfg is not None and not cfg.get("hireable", True):
            return False
        if cfg is None and job != "unknown":
            return False
    else:
        if s.get("club_uid") and not s.get("free_agent"):
            return False
    return True


def staff_view(snap: dict, args: dict, settings: dict) -> dict:
    view = args.get("view") or "my"
    team = resolve_team(snap, args)
    managed_uid = team.get("club_uid") if team else _managed_uid(snap)
    club_uid = _int(args.get("club")) or managed_uid
    q = (args.get("q") or "").strip().lower()
    category = args.get("category") or ""
    staff = snap["staff"]
    changes = _changes_map(snap)
    if team and team.get("is_national") and view in ("my", "replace"):
        c = snap["clubs"].get(managed_uid)
        return {"view": view, "rows": [], "weak": [], "total": 0, "groups": [],
                "categories": scoring.JOBS_CFG["categories"], "club": _club_row(snap, c) if c else None,
                "is_national": True,
                "note": "国家队职员数据由存档提供；俱乐部职员请切换至俱乐部查看。"}
    rctx = _staff_realism_ctx(snap, managed_uid, args)
    if view == "my":
        rows = []
        for s in snap["staff_by_club"].get(club_uid, []):
            if not s.get("hireable") or s.get("is_human_manager"):
                continue
            if category and s.get("job_category") != category:
                continue
            if q and not _staff_match(s, q):
                continue
            rows.append(staff_row(s, None, snap, managed_uid, changes, rctx))
        rows.sort(key=lambda r: (HIRE_JOBS.index(r["job"]) if r.get("job") in HIRE_JOBS else 99, -(r.get("score") or 0)))
        # weak jobs: job with best score < 75
        cat_order = {c: i for i, c in enumerate(scoring.JOBS_CFG["categories"])}
        rows.sort(key=lambda r: (cat_order.get(r["job_category"], 99), HIRE_JOBS.index(r["job"]) if r.get("job") in HIRE_JOBS else 99, -(r.get("score") or 0)))
        weak = [r for r in rows if (r.get("score") or 0) < 75]
        return {"view": "my", "rows": rows, "weak": weak[:6], "total": len(rows),
                "categories": scoring.JOBS_CFG["categories"], "club": _club_row(snap, snap["clubs"][club_uid]) if club_uid in snap["clubs"] else None}

    if view == "replace":
        realistic_only = str(args.get("realistic", "1")).lower() not in ("0", "false", "no", "off")
        mine = [s for s in snap["staff_by_club"].get(club_uid, []) if s.get("hireable") and not s.get("is_human_manager")]
        jobs_present = []
        for s in mine:
            if s.get("job") and s["job"] not in jobs_present:
                jobs_present.append(s["job"])
        groups = []
        ri_cache: dict[int, dict] = {}
        for job in HIRE_JOBS:
            if job not in jobs_present:
                continue
            cur = sorted([s for s in mine if s.get("job") == job], key=lambda x: -(x.get("staff_score") or 0))
            cur_rows = [staff_row(s, None, snap, managed_uid, changes, rctx) for s in cur]
            best_cur = cur_rows[0]["score"] if cur_rows and cur_rows[0]["score"] is not None else 0
            cache = snap.setdefault("staff_job_cache", {}).setdefault(job, {})
            shortlist = []
            for s in staff:
                if s.get("club_uid") == club_uid or not _staff_hireable_candidate(s):
                    continue
                ri = ri_cache.get(s["uid"])
                if ri is None:
                    ri = _staff_realism(s, snap, rctx)
                    ri_cache[s["uid"]] = ri
                if realistic_only and not ri["realistic"]:
                    continue
                sc = cache.get(s["uid"])
                if sc is None:
                    sc = scoring.score_for_job(s, job)
                    cache[s["uid"]] = sc
                total = sc.get("total")
                if total is None or total <= best_cur:
                    continue
                shortlist.append((total, s, ri))
            shortlist.sort(key=lambda x: -x[0])
            cands = []
            for total, s, ri in shortlist[:6]:
                row = staff_row(s, job, snap, managed_uid, changes, rctx)
                row["delta"] = round((row["score"] or total) - best_cur, 1)
                row["realistic"] = ri["realistic"]
                row["unrealistic_reasons"] = ri["reasons"]
                cands.append(row)
            if cur_rows and (best_cur < 75 or cands):
                groups.append({"job": job, "job_label": scoring.JOBS_CFG["jobs"][job]["label"],
                               "category": scoring.JOBS_CFG["jobs"][job]["category"],
                               "current": cur_rows[:3], "best_current": best_cur,
                               "candidates": cands[:5], "candidates_total": len(shortlist)})
        return {"view": "replace", "groups": groups, "total": len(groups), "realistic_only": realistic_only,
                "realism_ctx": {"club_short": rctx.get("club_short"), "club_rep": rctx.get("club_rep"),
                                "transfer_budget": rctx.get("transfer_budget"), "wage_room": rctx.get("wage_room"),
                                "has_budget": rctx.get("has_budget")}}

    # hire view
    job = args.get("job") or "coach"
    if job not in scoring.JOBS_CFG["jobs"] or not scoring.JOBS_CFG["jobs"][job].get("hireable"):
        job = "coach"
    free_only = str(args.get("free_only", "0")).lower() in ("1", "true")
    realistic_only = str(args.get("realistic", "1")).lower() not in ("0", "false", "no", "off")
    exclude_club = _int(args.get("exclude_club")) or 0
    sort = args.get("sort") or "score"
    order = (args.get("order") or "desc").lower()
    rows = []
    hidden_unrealistic = 0
    for s in staff:
        if not _staff_hireable_candidate(s):
            continue
        if free_only and not (s.get("free_agent") or not s.get("club_uid")):
            continue
        if exclude_club and s.get("club_uid") == exclude_club:
            continue
        if q and not _staff_match(s, q):
            continue
        ri = _staff_realism(s, snap, rctx) if managed_uid else None
        if realistic_only and managed_uid and ri is not None and not ri["realistic"]:
            hidden_unrealistic += 1
            continue
        row = staff_row(s, job, snap, managed_uid, changes, rctx)
        if row["score"] is None:
            continue
        rows.append(row)
    desc = order != "asc"
    if sort == "game":
        rows.sort(key=lambda r: (r.get("game_score") if r.get("game_score") is not None else -1), reverse=desc)
    elif sort == "custom":
        rows.sort(key=lambda r: (r.get("custom_score") if r.get("custom_score") is not None else -1), reverse=desc)
    elif sort == "wage":
        rows.sort(key=lambda r: (r.get("wage") if r.get("wage") is not None else -1), reverse=desc)
    elif sort == "age":
        rows.sort(key=lambda r: r.get("age") or 0, reverse=desc)
    else:
        rows.sort(key=lambda r: (r.get("score") if r.get("score") is not None else -1), reverse=desc)
    # rank
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    # score distribution for guide
    total = len(rows)
    page_size = min(200, max(10, _int(args.get("page_size"), 50) or 50))
    page = max(1, _int(args.get("page"), 1) or 1)
    start = (page - 1) * page_size
    return {"view": "hire", "job": job, "job_label": scoring.JOBS_CFG["jobs"][job]["label"], "rows": rows[start:start + page_size],
            "total": total, "page": page, "page_size": page_size, "jobs": [j for j in HIRE_JOBS if j in scoring.JOBS_CFG["jobs"]],
            "free_only": free_only, "realistic_only": realistic_only, "hidden_unrealistic": hidden_unrealistic,
            "realism_ctx": {"club_short": rctx.get("club_short"), "club_rep": rctx.get("club_rep"),
                            "transfer_budget": rctx.get("transfer_budget"), "wage_room": rctx.get("wage_room"),
                            "has_budget": rctx.get("has_budget")}}


def staff_detail(snap: dict, uid: int, settings: dict, args: dict) -> dict | None:
    s_base = snap["staff_by_uid"].get(uid)
    if not s_base:
        return None
    # lazy detail: preferences / personality / scouting_knowledge live only in SQLite
    full = store.staff_full(snap.get("id"), uid)
    s = {**s_base, **full} if full else s_base
    # keep tags / reason recomputed on snapshot load (v1.6 scoring + v1.7 tag rules)
    s["tags"] = s_base.get("tags") or s.get("tags")
    s["reason"] = s_base.get("reason") or s.get("reason")
    managed_uid = _managed_uid(snap, args)
    rctx = _staff_realism_ctx(snap, managed_uid, args)
    job = args.get("job")
    # score for every hireable job (profile)
    prof = []
    for j in HIRE_JOBS:
        if j not in scoring.JOBS_CFG["jobs"]:
            continue
        r = scoring.score_for_job(s, j)
        if r["total"] is not None:
            prof.append({"job": j, "label": scoring.JOBS_CFG["jobs"][j]["label"],
                         "category": scoring.JOBS_CFG["jobs"][j]["category"], "total": r["total"],
                         "game": r["game"], "custom": r["custom"], "rating": r["rating"],
                         "rating_valid": r.get("rating_valid")})
    prof.sort(key=lambda x: -(x["total"] or 0))
    board_member = bool(s.get("job") and (scoring.JOBS_CFG["jobs"].get(s.get("job")) or {}).get("hireable") is False)
    if board_member:
        prof = []
    job_key = job if job in scoring.JOBS_CFG["jobs"] else s.get("job")
    fallback_best = False
    if not job_key and prof:
        job_key = prof[0]["job"]
        fallback_best = True
    comp = scoring.staff_components(s, job_key)
    if job in scoring.JOBS_CFG["jobs"] or (job_key and job_key != s.get("job")):
        sc = scoring.score_for_job(s, job_key) if job_key else {"total": None, "game": None, "custom": None, "rating": None}
    else:
        sc = {"total": comp["total"], "game": comp["game"], "custom": comp["custom"], "rating": comp["rating"],
              "rating_valid": comp["rating_valid"], "model_weight": comp["model_weight"], "game_weight": comp["game_weight"],
              "detail": comp["custom_detail"]}
    row = staff_row(s, job_key if job_key != s.get("job") else None, snap, managed_uid, None, rctx)
    # explainable breakdown for the current / requested / best-fit job
    parts = []
    if comp["custom"] is not None:
        parts.append(f"属性模型 {comp['model_weight']*100:.0f}% × {comp['custom']:.1f}")
    if comp["game"] is not None:
        parts.append(f"游戏评级 {comp['game_weight']*100:.0f}% × {comp['game']:.1f}（{comp['rating']}/20）")
    if comp["custom"] is not None and comp["game"] is None and comp["rating"] is not None:
        parts.append(f"游戏岗位评级为 {comp['rating']}，视为未评定/不可靠，不计入")
    scoring_info = {
        "job": job_key,
        "job_label": (scoring.JOBS_CFG["jobs"].get(job_key) or {}).get("label") or "—",
        "fallback_best": fallback_best,
        "template": comp["template"],
        "total": comp["total"],
        "custom": comp["custom"],
        "game": comp["game"],
        "rating": comp["rating"],
        "rating_valid": comp["rating_valid"],
        "model_weight": comp["model_weight"],
        "game_weight": comp["game_weight"],
        "fit": (comp["custom_detail"] or {}).get("fit"),
        "penalty": (comp["custom_detail"] or {}).get("penalty"),
        "weights": (comp["custom_detail"] or {}).get("weights") or {},
        "keys": (comp["custom_detail"] or {}).get("keys") or {},
        "explain": " + ".join(parts) + (f" = {comp['total']:.1f}" if comp["total"] is not None else ""),
        "note": ("董事会成员，不计入可聘职员评分。" if board_member else
                 (f"按最佳适配岗位「{scoring.JOBS_CFG['jobs'][job_key]['label']}」评分。" if fallback_best and job_key else ""))
                + (f" 当前按最佳适配岗位「{scoring.JOBS_CFG['jobs'][job_key]['label']}」展示。" if fallback_best and job_key and board_member else ""),
    }
    return {"staff": s, "row": row, "score": sc, "scoring": scoring_info, "profile": prof,
            "job_labels": scoring.JOBS_CFG["jobs"], "staff_attr_zh": scoring.STAFF_ATTR_ZH}


# ---------------------------------------------------------------------------
# leagues / clubs / search / changes / watchlist
# ---------------------------------------------------------------------------

def leagues_list(snap: dict) -> dict:
    out = []
    for g in snap.get("leagues", {}).values():
        out.append({"id": g["id"], "name": g["name"], "short": g["short"], "club_count": g["club_count"],
                    "avg_ca": g.get("avg_ca"), "dbid": g.get("dbid")})
    out.sort(key=lambda x: (-(x.get("avg_ca") or 0), x["name"]))
    return {"leagues": out}


def league_detail(snap: dict, league_id: int, args: dict, settings: dict) -> dict | None:
    lg = (snap.get("leagues") or {}).get(league_id)
    if not lg:
        return None
    preset = args.get("preset") or settings.get("default_preset") or scoring.DEFAULT_PRESET
    if preset not in scoring.PRESETS:
        preset = scoring.DEFAULT_PRESET
    scope = args.get("star_scope") or settings.get("star_scope") or "abs"
    managed_uid = _managed_uid(snap, args)
    changes = _changes_map(snap)
    table = []
    for r in sorted(lg.get("table") or [], key=lambda x: x.get("position") or 99):
        cu = r.get("club_uid")
        c = snap["clubs"].get(cu) if cu else None
        table.append({**{k: r.get(k) for k in ("position", "club_uid", "played", "won", "drawn", "lost", "gf", "ga", "points")},
                      "club": c["short_zh"] if c else (r.get("club_name") or ""), "club_name": c["name_zh"] if c else (r.get("club_name") or ""),
                      "avg_ca": c.get("avg_ca") if c else None, "avg_age": c.get("avg_age") if c else None,
                      "reputation": c.get("reputation") if c else None, "n": c.get("n") if c else 0,
                      "is_managed": cu == managed_uid})
    clubs = []
    for cu in lg["clubs"]:
        c = snap["clubs"].get(cu)
        if c:
            clubs.append({"uid": cu, "name": c["name_zh"], "short": c["short_zh"], "avg_ca": c.get("avg_ca"),
                          "avg_age": c.get("avg_age"), "max_ca": c.get("max_ca"), "reputation": c.get("reputation"),
                          "n": c.get("n"), "value_sum": c.get("value_sum")})
    clubs.sort(key=lambda x: -(x.get("avg_ca") or 0))
    # top players in league
    top = sorted([p for p in snap["players"] if p.get("active") and p.get("league_id") == league_id],
                 key=lambda p: -(p["preset_scores"].get(preset, 0)))[:12]
    return {"league": {"id": lg["id"], "name": lg["name"], "short": lg["short"], "club_count": lg["club_count"], "avg_ca": lg.get("avg_ca")},
            "table": table, "clubs": clubs, "top_players": [player_row(p, snap, preset, scope, managed_uid, changes) for p in top],
            "preset": preset, "star_scope": scope}


def quick_search(snap: dict, q: str, settings: dict, args: dict | None = None) -> dict:
    q = (q or "").strip().lower()
    if not q:
        return {"players": [], "staff": [], "clubs": [], "leagues": []}
    managed_uid = _managed_uid(snap, args)
    preset = settings.get("default_preset") or scoring.DEFAULT_PRESET
    scope = settings.get("star_scope") or "abs"
    changes = _changes_map(snap)
    pl = []
    for p in snap["players"]:
        if not p.get("active") or p.get("female"):
            continue
        if q in (p.get("name_zh") or "").lower() or q in (p.get("name_en") or "").lower():
            pl.append(p)
            if len(pl) >= 200:
                break
    pl.sort(key=lambda p: -(p["preset_scores"].get(preset, 0)))
    st = []
    for s in snap["staff"]:
        if s.get("is_human_manager") or not s.get("job") or not _staff_hireable_candidate(s):
            continue
        if q in (s.get("name_zh") or "").lower() or q in (s.get("name_en") or "").lower():
            st.append(s)
        if len(st) >= 50:
            break
    st.sort(key=lambda s: -(s.get("staff_score") or 0))
    cl = []
    for c in snap["clubs"].values():
        if not c.get("n"):
            continue
        if q in (c.get("name_zh") or "").lower() or q in (c.get("short_zh") or "").lower() or q in (c.get("name") or "").lower():
            cl.append(c)
        if len(cl) >= 100:
            break
    cl.sort(key=lambda c: -(c.get("reputation") or 0))
    lg = [g for g in snap.get("leagues", {}).values() if q in (g.get("short") or "").lower() or q in (g.get("name") or "").lower()]
    return {
        "players": [{"uid": p["uid"], "name": p["display_name"], "club": p["club_short"], "pos": p.get("best_pos"), "ca": p.get("ca"), "pa": p.get("pa")} for p in pl[:8]],
        "staff": [{"uid": s["uid"], "name": s["display_name"], "job": s.get("job_label"), "club": s.get("club_name") or "自由身"} for s in st[:5]],
        "clubs": [{"uid": c["uid"], "name": c["name_zh"], "short": c["short_zh"], "avg_ca": c.get("avg_ca")} for c in cl[:6]],
        "leagues": [{"id": g["id"], "short": g["short"]} for g in lg[:4]],
    }


def changes_view(snap: dict) -> dict:
    ch = snap.get("changes") or {}
    if not ch.get("available"):
        return {"available": False, "msg": "首次加载快照，暂无对比基准；下次刷新（或跨月自动刷新）后会生成 CA/PA/转会变化。"}
    players = ch.get("players") or {}
    up, down, moved, pa_changed = [], [], [], []
    for uid_s, d in players.items():
        p = snap["players_by_uid"].get(int(uid_s))
        if not p:
            continue
        item = {"uid": p["uid"], "name": p["display_name"], "club": p["club_short"], "age": p["age"],
                "pos": p.get("best_pos"), "ca": p.get("ca"), "pa": p.get("pa"),
                "role_score": p.get("best_role_score")}
        if d.get("ca"):
            it = {**item, "delta": d["ca"], "now": d.get("ca_now") or p.get("ca")}
            (up if d["ca"] > 0 else down).append(it)
        if d.get("pa"):
            pa_changed.append({**item, "delta": d["pa"], "now": d.get("pa_now") or p.get("pa")})
        if d.get("club_moved"):
            moved.append({**item, "from_uid": d.get("club_from"), "to_uid": d.get("club_to")})
    up.sort(key=lambda x: -x["delta"])
    down.sort(key=lambda x: x["delta"])
    pa_changed.sort(key=lambda x: -x["delta"])
    return {"available": True, "summary": snap["meta"].get("changes_summary") or {},
            "up": up[:40], "down": down[:40], "pa_changed": pa_changed[:30], "moved": moved[:30],
            "new": ch.get("new", 0), "removed": ch.get("removed", 0), "available_note": ""}


def watchlist_view(engine, args: dict | None = None) -> dict:
    snap = engine.snap
    wl = engine.watchlist_get()
    if not snap:
        return wl
    managed_uid = _managed_uid(snap, args)
    preset = engine.settings.get("default_preset") or scoring.DEFAULT_PRESET
    scope = engine.settings.get("star_scope") or "abs"
    changes = _changes_map(snap) or {}
    items = []
    for uid_s, it in wl["items"].items():
        uid = int(it["uid"])
        if it.get("type") == "staff":
            s = snap["staff_by_uid"].get(uid)
            if not s:
                items.append({**it, "missing": True})
                continue
            row = staff_row(s, it.get("job") if it.get("job") in scoring.JOBS_CFG["jobs"] else None, snap, managed_uid, None)
            items.append({**it, "missing": False, "row": row})
        else:
            p = snap["players_by_uid"].get(uid)
            if not p:
                items.append({**it, "missing": True})
                continue
            row = player_row(p, snap, preset, scope, managed_uid, changes)
            d = changes.get(uid_s)
            items.append({**it, "missing": False, "row": row, "change": d})
    order = {"清退": 0, "冬窗目标": 1, "待考察": 2, "青训": 3, "默认": 4}
    items.sort(key=lambda x: (-(x.get("priority") or 0), order.get(x.get("group") or "默认", 9), -(x.get("row", {}).get("score") or 0)))
    changed = [x for x in items if x.get("change") or (x.get("row") or {}).get("dca")]
    return {"groups": wl["groups"], "items": items, "changed_count": len(changed)}


# ---------------------------------------------------------------------------
# squads for other clubs reuse squad_view; squad list for league filter
# ---------------------------------------------------------------------------
