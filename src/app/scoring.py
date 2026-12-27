"""Scoring kernel: player roles, preset scores, dual star scales, tags, staff dual-track."""
from __future__ import annotations

import bisect
import json
import math
import re
from datetime import date

from .paths import CONFIG_DIR, ACTIVE_MAX_AGE

ROLES_CFG = json.loads((CONFIG_DIR / "roles.json").read_text(encoding="utf-8"))
PRESETS_CFG = json.loads((CONFIG_DIR / "presets.json").read_text(encoding="utf-8"))
TAGS_CFG = json.loads((CONFIG_DIR / "tags.json").read_text(encoding="utf-8"))
STAFF_CFG = json.loads((CONFIG_DIR / "staff_roles.json").read_text(encoding="utf-8"))
JOBS_CFG = json.loads((CONFIG_DIR / "jobs.json").read_text(encoding="utf-8"))

POSITIONS = ROLES_CFG["positions"]          # code -> zh label
POS_GROUPS = ROLES_CFG["groups"]            # group -> [codes]
POS_TO_GROUP = {code: g for g, codes in POS_GROUPS.items() for code in codes}
FAME_MIN = 9  # position familiarity (1-20) needed to count as "can play this position"
ROLES = ROLES_CFG["roles"]
ROLE_BY_KEY = {r["key"]: r for r in ROLES}
PRESETS = PRESETS_CFG["presets"]
DEFAULT_PRESET = PRESETS_CFG.get("default", "balanced")
PRESET_KEYS = list(PRESETS.keys())

# alias of game tactic role names -> our role key
ROLE_ALIASES = {
    "Centre Forward": "Advanced Forward",
    "Channel Forward": "Advanced Forward",
    "Covering Centre-Back": "Centre-Back",
    "Stopper Centre-Back": "Centre-Back",
    "Pressing Central Midfielder": "Box-To-Box Midfielder",
    "Tracking Winger": "Winger",
    "Wide Playmaker": "Inverted Winger",
    "Raumdeuter": "Shadow Striker",
    "Complete Forward": "Advanced Forward",
    "False Nine": "Deep-Lying Forward",
    "Trequartista": "Attacking Midfielder",
    "Enganche": "Advanced Playmaker",
    "Regista": "Deep-Lying Playmaker",
    "Half Back": "Anchor",
    "Segundo Volante": "Box-To-Box Midfielder",
    "Roaming Playmaker": "Advanced Playmaker",
    "Carrilero": "Box-To-Box Midfielder",
    "Central Midfielder": "Box-To-Box Midfielder",
    "Defensive Winger": "Winger",
    "Sweeper": "Centre-Back",
    "Libero": "Ball-Playing Centre-Back",
    "Inverted Full-Back": "Inverted Wing-Back",
}


# ---------------------------------------------------------------------------
# Chinese labels for save enum codes shown in the UI
# ---------------------------------------------------------------------------
SQUAD_STATUS_ZH = {
    "star_player": "核心球员",
    "important_player": "重要球员",
    "regular_starter": "常规首发",
    "squad_player": "轮换球员",
    "impact_sub": "替补奇兵",
    "fringe_player": "边缘球员",
    "emergency_backup": "紧急替补",
    "breakthrough_prospect": "突破新秀",
    "future_prospect": "储备新秀",
    "youngster": "青年球员",
    "b_team_regular": "B队主力",
    "first_choice_goalkeeper": "主力门将",
    "cup_goalkeeper": "杯赛门将",
    "domestic_cup_goalkeeper": "国内杯赛门将",
    "continental_cup_goalkeeper": "洲际杯赛门将",
    "backup": "替补门将",
    "goalkeeper_emergency_backup": "紧急门将替补",
    "surplus_to_requirements": "冗余球员",
    "unknown": "未知",
}

TRAIT_ZH = {
    "RUNS_WITH_BALL_DOWN_LEFT": "左路带球推进",
    "RUNS_WITH_BALL_DOWN_RIGHT": "右路带球推进",
    "RUNS_WITH_BALL_THROUGH_CENTRE": "中路带球推进",
    "MOVES_INTO_CHANNELS": "跑入空当",
    "GETS_FORWARD_WHENEVER_POSSIBLE": "积极前插",
    "TRIES_KILLER_BALLS_OFTEN": "常传威胁球",
    "SHOOTS_FROM_DISTANCE": "喜好远射",
    "LIKES_TO_TRY_TO_BEAT_OFFSIDE_TRAP": "喜好反越位",
    "COMES_DEEP_TO_GET_BALL": "回撤接球",
    "DICTATES_TEMPO": "掌控节奏",
    "KNOCKS_BALL_PAST_OPPONENT": "趟球过人",
    "AVOIDS_USING_WEAKER_FOOT": "回避逆足",
    "DIVES_INTO_TACKLES": "倒地铲抢",
    "TRIES_LONG_RANGE_PASSES": "尝试长传",
    "RUNS_WITH_BALL_OFTEN": "频繁带球",
    "CROSSES_EARLY": "提前传中",
}


def squad_status_zh(value: str | None) -> str | None:
    """Translate raw save squad-status codes; already-translated values pass through."""
    if value is None:
        return None
    return SQUAD_STATUS_ZH.get(value, value)


def trait_zh(value: str | None) -> str | None:
    """Translate raw trait codes; already-translated values pass through."""
    if value is None:
        return None
    return TRAIT_ZH.get(value, value)


_LEGACY_ROLE_RE = re.compile(r"(^|｜)Role ")
_LEGACY_CPA_RE = re.compile(r"PA(\d+)/CA(\d+)/(\d+)岁")


def localize_reason(text: str | None) -> str | None:
    """Normalise reasons written by older snapshots (Role / PA-CA slashes) to Chinese labels."""
    if not text:
        return text
    text = _LEGACY_ROLE_RE.sub(r"\1角色分 ", text)
    text = _LEGACY_CPA_RE.sub(r"CA \2 · PA \1 · \3岁", text)
    return text


def resolve_role(role_name: str | None) -> str | None:
    if not role_name:
        return None
    if role_name in ROLE_BY_KEY:
        return role_name
    return ROLE_ALIASES.get(role_name)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _shortfall(deficit: int) -> float:
    if deficit <= 0:
        return 0.0
    return {1: 0.5, 2: 1.5, 3: 3.5, 4: 6.0}.get(deficit, 9.0)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def age_curve(age: int, best_pos: str | None) -> float:
    a = age or 30
    if best_pos in ("GK", "DC"):
        a -= 2  # late bloomers
    if a <= 19:
        return 1.0
    if a <= 21:
        return 0.95
    if a <= 23:
        return 0.85
    if a <= 25:
        return 0.70
    if a <= 27:
        return 0.50
    if a <= 29:
        return 0.30
    if a <= 31:
        return 0.15
    return 0.05


def _role_score_one(p: dict, role: dict) -> tuple[float, str, int] | None:
    positions = p["positions"]
    best_pos = None
    best_fam = 0
    for pos in role["positions"]:
        fam = positions.get(pos, 0) or 0
        if fam >= FAME_MIN and fam > best_fam:
            best_fam = fam
            best_pos = pos
    if best_fam < FAME_MIN or best_pos is None:
        return None
    attrs = p["attrs"]
    num = 0.0
    den = 0.0
    for a, wt in role["weights"].items():
        v = attrs.get(a)
        if v is None:
            continue
        num += wt * (_clamp(v, 0, 20) / 20.0)
        den += wt
    if den <= 0:
        return None
    fit = 100.0 * num / den
    pen = 0.0
    for a, cond in (role.get("keys") or {}).items():
        v = attrs.get(a)
        if v is None:
            continue
        d = cond["t"] - v
        if d > 0:
            pen += cond.get("p", 1.0) * _shortfall(int(d))
    pen = min(15.0, pen)
    fam_factor = 0.60 + 0.40 * (min(20, best_fam) / 20.0)
    score = (fit - pen) * fam_factor
    fp = role.get("foot_pref")
    if fp and best_pos:
        lf = p.get("left_foot") or 0
        rf = p.get("right_foot") or 0
        if fp == "opposite":
            if best_pos.endswith("R") and lf >= 13:
                score += 1.5
            elif best_pos.endswith("L") and rf >= 13:
                score += 1.5
        else:  # same foot
            if best_pos.endswith("R") and rf >= 15:
                score += 1.0
            elif best_pos.endswith("L") and lf >= 15:
                score += 1.0
    tb = 0.0
    tmap = role.get("traits") or {}
    for t in p.get("traits") or ():
        if t in tmap:
            tb += tmap[t]
    score = _clamp(score + _clamp(tb, -2.5, 2.5), 0.0, 100.0)
    return score, best_pos, best_fam


def compute_player_base(p: dict) -> None:
    """Fill role scores + base feature scores into the player dict (in place)."""
    role_scores: dict[str, float] = {}
    role_pos: dict[str, str] = {}
    for role in ROLES:
        res = _role_score_one(p, role)
        if res is None:
            continue
        score, pos, _fam = res
        role_scores[role["key"]] = round(score, 1)
        role_pos[role["key"]] = pos
    if role_scores:
        ranked = sorted(role_scores.items(), key=lambda kv: (-kv[1], kv[0]))
        best_key, best_score = ranked[0]
        best_pos = role_pos[best_key]
    else:
        ranked = []
        best_key, best_score, best_pos = None, 0.0, None
    p["role_scores"] = role_scores
    p["role_pos"] = role_pos
    p["best_role"] = best_key
    p["best_role_score"] = round(best_score, 1)
    p["best_pos"] = best_pos
    p["pos_group"] = POS_TO_GROUP.get(best_pos) if best_pos else None
    p["top_roles"] = [{"key": k, "label": ROLE_BY_KEY[k]["label"], "score": s} for k, s in ranked[:3]]

    attrs = p["attrs"]
    personal = p["personality"]

    def attr(k, default=10.0):
        v = attrs.get(k)
        return float(v) if v is not None else default

    def pers(k, default=10.0):
        v = personal.get(k)
        return float(v) if v is not None else default

    ca = max(0.0, min(200.0, float(p.get("ca") or 0)))
    pa = max(ca, float(p.get("pa") or ca))
    growth_room = max(0.0, pa - ca)
    g = age_curve(p.get("age") or 30, best_pos)
    growth = _clamp(growth_room * g * 1.25, 0.0, 100.0)

    mental20 = (
        0.20 * pers("professionalism")
        + 0.20 * attr("determination")
        + 0.15 * attr("consistency")
        + 0.15 * attr("important_matches")
        + 0.10 * pers("pressure")
        + 0.10 * pers("ambition")
        + 0.05 * pers("temperament")
        + 0.05 * (20.0 - pers("controversy"))
    )
    durability20 = (
        0.45 * (20.0 - attr("injury_proneness"))
        + 0.25 * attr("natural_fitness")
        + 0.20 * attr("stamina")
        + 0.10 * attr("strength")
    )
    physical20 = sum(attr(k) for k in ("pace", "acceleration", "agility", "balance", "jumping_reach", "strength")) / 6.0

    features = {
        "role": round(best_score, 1),
        "ca": round(ca / 2.0, 1),
        "growth": round(growth, 1),
        "mental": round(_clamp(mental20 * 5.0, 0, 100), 1),
        "durability": round(_clamp(durability20 * 5.0, 0, 100), 1),
        "physical": round(_clamp(physical20 * 5.0, 0, 100), 1),
        "cost": None,
    }
    p["features"] = features

    ready = 0.50 * best_score + 0.40 * (ca / 2.0) + 0.10 * features["mental"]
    # ceiling score: current quality + remaining growth (equals Ready when PA == CA)
    potential = ready + 0.20 * growth_room + 0.25 * growth
    p["ready"] = round(_clamp(ready, 0, 100), 1)
    p["potential"] = round(_clamp(potential, 0, 100), 1)

    # annual cost (for efficiency feature & budget UI)
    wage = p.get("wage")
    value = p.get("value")
    end = p.get("contract_end")
    years = None
    if end:
        try:
            gd = p.get("_game_date")
            y, m, d = (int(x) for x in end.split("-")) if isinstance(end, str) else (end.year, end.month, end.day)
            end_date = date(y, m, d)
            gd = gd if isinstance(gd, date) else date.fromisoformat(gd) if gd else date.today()
            years = max(0.0, (end_date - gd).days / 365.25)
        except Exception:
            years = None
    p["contract_years"] = round(years, 2) if years is not None else None
    annual = None
    if value and value > 0 or wage:
        annual = ((value or 0) / max(1.0, years if years is not None else 1.0)) + 52.0 * (wage or 0)
    p["annual_cost"] = round(annual, 0) if annual else None


def efficiency_raw(p: dict) -> float | None:
    f = p["features"]
    if p.get("annual_cost") is None:
        return None
    cost_m = p["annual_cost"] / 1_000_000.0
    return (0.55 * f["role"] + 0.30 * f["growth"] + 0.15 * f["mental"]) / (cost_m + 0.8)


def compute_cost_feature(players: list[dict]) -> None:
    """Fill features['cost'] with percentile (0-100) of efficiency among players with known cost."""
    vals = []
    for p in players:
        if not p["active"]:
            continue
        e = efficiency_raw(p)
        p["_eff"] = e
        if e is not None:
            vals.append(e)
    vals.sort()
    n = len(vals)
    for p in players:
        e = p.get("_eff")
        if e is None or n == 0:
            p["features"]["cost"] = None
        else:
            pct = bisect.bisect_left(vals, e) / max(1, n - 1)
            p["features"]["cost"] = round(_clamp(pct * 100.0, 0, 100), 1)


def preset_score(p: dict, preset: str) -> float:
    w = PRESETS[preset]["weights"]
    f = p["features"]
    total = 0.0
    wsum = 0.0
    for k, wt in w.items():
        if wt <= 0:
            continue
        v = f.get(k)
        if v is None:
            continue
        total += wt * v
        wsum += wt
    if wsum <= 0:
        return 0.0
    return round(_clamp(total / wsum, 0, 100), 1)


def compute_preset_scores(players: list[dict]) -> None:
    for p in players:
        p["preset_scores"] = {k: preset_score(p, k) for k in PRESET_KEYS}


# ---------------------------------------------------------------------------
# stars
# ---------------------------------------------------------------------------

def stars_abs(score: float | None) -> float:
    """Absolute 0.5★–5★ mapping over 0–100 score (used by staff; numeric fixed bands)."""
    if score is None:
        return 0.0
    s = score
    if s >= 88:
        return 5.0
    if s >= 82:
        return 4.5
    if s >= 75:
        return 4.0
    if s >= 68:
        return 3.5
    if s >= 60:
        return 3.0
    if s >= 52:
        return 2.5
    if s >= 44:
        return 2.0
    if s >= 36:
        return 1.5
    if s >= 28:
        return 1.0
    return 0.5


def _half(x: float) -> float:
    return max(0.5, min(5.0, round(x * 2.0) / 2.0))


def _pct(sorted_vals: list[float], v: float) -> float:
    """Percentile (0..1) of v in a sorted list, ties split evenly."""
    n = len(sorted_vals)
    if n <= 1:
        return 0.5
    lo = bisect.bisect_left(sorted_vals, v)
    hi = bisect.bisect_right(sorted_vals, v)
    return ((lo + hi) / 2.0) / n


_STAR_BANDS = [(0.990, 5.0), (0.970, 4.5), (0.930, 4.0), (0.870, 3.5), (0.770, 3.0),
               (0.630, 2.5), (0.460, 2.0), (0.300, 1.5), (0.150, 1.0)]


def _star_from_pct(pct: float) -> float:
    """Percentile 0..1 -> 0.5★..5★. 5★ = top 1%, 4.5★ = top 3%, 4★ = top 7% ..."""
    for th, star in _STAR_BANDS:
        if pct >= th:
            return star
    return 0.5


def compute_dual_stars(players: list[dict], managed_club_uid: int | None) -> None:
    """Fill stars_abs (percentile among ALL active players) and stars_league (within own league + position group).

    Metrics: ready, potential and every preset score.  Both star dicts use the same keys.
    """
    metric_keys = ["ready", "potential"] + PRESET_KEYS

    def vals_of(p: dict) -> dict:
        d = {"ready": p["ready"], "potential": p["potential"]}
        for k in PRESET_KEYS:
            d[k] = p["preset_scores"][k]
        return d

    glob_list: dict[str, list[float]] = {k: [] for k in metric_keys}
    league_list: dict[tuple, dict[str, list[float]]] = {}
    group_list: dict[str, dict[str, list[float]]] = {}
    for p in players:
        if not p["active"]:
            continue
        vv = vals_of(p)
        group = p.get("pos_group") or "MID"
        for k, v in vv.items():
            glob_list[k].append(v)
            group_list.setdefault(group, {kk: [] for kk in metric_keys})[k].append(v)
            lk = p.get("league_id")
            if lk:
                league_list.setdefault((lk, group), {kk: [] for kk in metric_keys})[k].append(v)
    for d in glob_list.values():
        d.sort()
    for d in group_list.values():
        for arr in d.values():
            arr.sort()
    for d in league_list.values():
        for arr in d.values():
            arr.sort()

    # 同档超模 buckets: (group, ca//5) -> sorted role scores
    ca_buckets: dict[tuple, list[float]] = {}
    for p in players:
        if not p["active"]:
            continue
        ca_buckets.setdefault(((p.get("pos_group") or "MID"), int((p.get("ca") or 0) // 5)), []).append(p["best_role_score"])
    for k in ca_buckets:
        ca_buckets[k].sort()

    for p in players:
        vv = vals_of(p)
        group = p.get("pos_group") or "MID"
        lk = p.get("league_id")
        src = league_list.get((lk, group)) if lk else None
        if src is not None and len(src["ready"]) < 8:
            src = None
        if src is None:
            src = group_list.get(group) or glob_list
        p["stars_abs"] = {k: _star_from_pct(_pct(glob_list[k], v)) for k, v in vv.items()}
        p["stars_league"] = {k: _star_from_pct(_pct(src[k], v)) for k, v in vv.items()}
        p["_superstar"] = False
        if p["active"]:
            arr = ca_buckets.get((group, int((p.get("ca") or 0) // 5)))
            if arr and len(arr) >= 10:
                threshold = arr[int(len(arr) * 0.90)]
                if p["best_role_score"] >= threshold and p["best_role_score"] >= 60:
                    p["_superstar"] = True


def compute_tags(p: dict, managed_club_uid: int | None) -> list[str]:
    """Precise, tiered tags. Prospect tags have three strict tiers so only elite
    youngsters receive the top label; descriptive tags use explicit thresholds."""
    cfg = TAGS_CFG
    tags: list[str] = []
    attrs = p["attrs"]
    pers = p["personality"]

    def a(k, d=10.0):
        v = attrs.get(k)
        return float(v) if v is not None else d

    def pe(k, d=10.0):
        v = pers.get(k)
        return float(v) if v is not None else d

    age = p.get("age") or 40
    pa = p.get("pa") or 0
    ca = p.get("ca") or 0
    gap = pa - ca
    ready = p.get("ready") or 0
    # --- prospect tiers: 顶级新星 > 高潜新秀 > 成长型
    ep, wk, dv = cfg["elite_prospect"], cfg["wonderkid"], cfg["developing"]
    if age <= ep["max_age"] and pa >= ep["min_pa"] and gap >= ep["min_gap"]:
        tags.append("顶级新星")
    elif age <= wk["max_age"] and pa >= wk["min_pa"] and gap >= wk["min_gap"]:
        tags.append("高潜新秀")
    elif age <= dv["max_age"] and pa >= dv["min_pa"] and gap >= dv["min_gap"]:
        tags.append("成长型")
    # --- current ability
    if ready >= cfg["elite_ready"]:
        tags.append("顶级即战力")
    elif ready >= cfg["ready"]:
        tags.append("即战力")
    if p.get("_superstar"):
        tags.append("同级顶尖")
    cost = p["features"].get("cost")
    if cost is not None and cost >= cfg["value"]:
        tags.append("高性价比")
    # --- market / status
    yrs = p.get("contract_years")
    if yrs is not None:
        if yrs <= cfg["contract_year"]:
            tags.append("合同年")
        if yrs <= cfg["free_soon"]:
            tags.append("到期在即")
    if not p.get("club_uid"):
        tags.append("自由身")
    if p.get("injured"):
        tags.append("伤缺中")
    hg_club = p.get("hg_club")
    if hg_club is None:
        hg_club = managed_club_uid is not None and managed_club_uid in (p.get("home_grown_clubs") or [])
    if hg_club:
        tags.append("本队青训")
    elif p.get("hg_nation"):
        tags.append("本国青训")
    # --- season output
    ss = p.get("season") or {}
    ov = ss.get("overall") or {}
    rating = ov.get("average_rating")
    minutes = ov.get("minutes") or 0
    dg = cfg["data_good"]
    if rating is not None and rating >= dg["rating"] and minutes >= dg["minutes"]:
        tags.append("赛季高光")
    # --- attribute profiles
    if (pe("professionalism") + a("determination") + a("consistency") + a("important_matches")) / 4.0 >= cfg["mental_elite"]:
        tags.append("精神属性突出")
    if a("pace") + a("acceleration") >= cfg["speed"]:
        tags.append("速度型")
    ae = cfg["aerial"]
    if a("heading") + a("jumping_reach") >= ae["heading_jumping"] and (p.get("height_cm") or 0) >= ae["min_height"]:
        tags.append("制空优势")
    if a("passing") + a("vision") + a("technique") >= cfg["playmaker"]:
        tags.append("组织核心")
    bg = cfg["big_game"]
    if a("important_matches") >= bg["important_matches"] and pe("pressure") >= bg["pressure"]:
        tags.append("大心脏")
    if a("free_kick_taking") + a("corners") >= cfg["set_piece"]:
        tags.append("定位球专长")
    if a("versatility") >= cfg["versatility"]:
        tags.append("多面手")
    fm = cfg["fitness"]
    if a("natural_fitness") >= fm["natural_fitness"] and a("injury_proneness") <= fm["injury_proneness"]:
        tags.append("体能充沛")
    if a("injury_proneness") >= cfg["injury_prone"]:
        tags.append("伤病隐患")
    lf = p.get("left_foot") or 0
    rf = p.get("right_foot") or 0
    if lf >= cfg["balanced_feet"] and rf >= cfg["balanced_feet"]:
        tags.append("双足均衡")
    return tags


def make_reason(p: dict, managed_club_uid: int | None, squad_best: dict | None = None) -> str:
    """Build a compact, explainable Chinese reason string."""
    parts: list[str] = []
    best_role = p.get("best_role")
    if best_role and best_role in ROLE_BY_KEY:
        label = ROLE_BY_KEY[best_role]["label"]
        pos = p.get("best_pos")
        pos_zh = POSITIONS.get(pos or "", "")
        foot = ""
        lf, rf = p.get("left_foot") or 0, p.get("right_foot") or 0
        if lf >= 15 and rf < 15:
            foot = "左脚"
        elif rf >= 15 and lf < 15:
            foot = "右脚"
        elif lf >= 15 and rf >= 15:
            foot = "双足"
        parts.append(f"{foot}{pos_zh} · {label}")
    attrs = p["attrs"]
    if best_role and best_role in ROLE_BY_KEY:
        w = ROLE_BY_KEY[best_role]["weights"]
        top = sorted(w.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        top_txt = "/".join(f"{_attr_zh(k)}{attrs.get(k, 0):.0f}" for k, _ in top if attrs.get(k) is not None)
        if top_txt:
            parts.append(top_txt)
    role_score = p.get("best_role_score") or 0
    delta_txt = ""
    if squad_best and p.get("pos_group") in squad_best:
        d = role_score - squad_best[p["pos_group"]]
        d_txt = "持平" if abs(d) < 0.5 else f"{'+' if d >= 0 else ''}{d:.0f}"
        delta_txt = f"（同位置组队内最佳 {squad_best[p['pos_group']]:.0f}，{d_txt}）"
    parts.append(f"角色分 {role_score:.0f}{delta_txt}")
    parts.append(f"CA {p.get('ca')} · PA {p.get('pa')} · {p.get('age')}岁")
    pers = p["personality"]
    parts.append(f"职业{pers.get('professionalism', 0):.0f} 稳定{attrs.get('consistency', 0):.0f}")
    # weaknesses: key attrs below threshold
    weak = []
    if best_role and best_role in ROLE_BY_KEY:
        for k, cond in (ROLE_BY_KEY[best_role].get("keys") or {}).items():
            v = attrs.get(k)
            if v is not None and v < cond["t"]:
                weak.append(f"{_attr_zh(k)}{v:.0f}")
    if p.get("injured"):
        weak.append("伤病中")
    if weak:
        parts.append("短板：" + "、".join(weak[:3]))
    extra = []
    if p.get("contract_years") is not None and p["contract_years"] <= 1:
        extra.append("合同年")
    if p.get("value") and p.get("value_state") != "ok":
        extra.append("身价未知")
    if extra:
        parts.append("、".join(extra))
    return "｜".join(parts)


ATTR_ZH = {
    "crossing": "传中", "dribbling": "盘带", "finishing": "射门", "heading": "头球", "long_shots": "远射",
    "marking": "盯人", "off_the_ball": "无球", "passing": "传球", "penalty_taking": "点球", "tackling": "抢断",
    "vision": "视野", "handling": "手控球", "aerial_reach": "制空", "command_of_area": "指挥防守",
    "communication": "沟通", "kicking": "大脚开球", "throwing": "手抛球", "anticipation": "预判",
    "decisions": "决断", "one_on_ones": "一对一", "positioning": "位置感", "reflexes": "反应",
    "first_touch": "停球", "technique": "技术", "flair": "花活", "corners": "角球", "teamwork": "团队",
    "work_rate": "工作投入", "long_throws": "界外球", "eccentricity": "神经刀", "rushing_out": "出击",
    "punching": "击球", "acceleration": "爆发", "free_kick_taking": "任意球", "strength": "力量",
    "stamina": "耐力", "pace": "速度", "jumping_reach": "弹跳", "leadership": "领导力",
    "dirtiness": "肮脏", "balance": "平衡", "bravery": "勇敢", "consistency": "稳定性",
    "aggression": "侵略性", "agility": "灵活", "important_matches": "大赛", "injury_proneness": "伤病倾向",
    "versatility": "多面性", "natural_fitness": "体质", "determination": "决心", "composure": "镇定",
    "concentration": "集中",
}


def _attr_zh(k: str) -> str:
    return ATTR_ZH.get(k, k)


def key_attrs_for(p: dict) -> list[dict]:
    """Key attributes of the player's best role with the role's target threshold.

    status: `hit` (meets target) · `near` (within 2 points) · `gap` (needs work).
    """
    role_key = p.get("best_role")
    role = ROLE_BY_KEY.get(role_key) if role_key else None
    keys = (role or {}).get("keys") or {}
    attrs = p.get("attrs") or {}
    out: list[dict] = []
    for k, cond in keys.items():
        v = attrs.get(k)
        if v is None:
            continue
        t = float(cond.get("t", 10))
        v = float(v)
        status = "hit" if v >= t else ("near" if v >= t - 2 else "gap")
        out.append({
            "key": k, "label": ATTR_ZH.get(k, k), "value": round(v, 1), "target": t,
            "weight": float(cond.get("p", 1.0)), "status": status,
            "gap": round(max(0.0, t - v), 1),
        })
    out.sort(key=lambda x: (-x["weight"], -x["gap"], x["value"]))
    return out


# ---------------------------------------------------------------------------
# staff scoring: attribute model (primary) + game job_ratings (secondary)
#
# FM27 saves store `job_ratings_*` on a 0-20 editor scale.  In real saves a large
# share of staff (including many active managers/coaches/scouts with excellent
# attributes) carry the placeholder value 1, which is not a real "1/20" rating.
# Treating it as 1/20 used to drag a 82-point attribute profile down to ~36.
# v1.6 therefore:
#   - treats rating 0/1 as "not rated" (missing) instead of a real low rating;
#   - gives the attribute template 75% and a valid game rating 25% (was 60/40);
#   - exposes the breakdown so the UI can explain every score.
# ---------------------------------------------------------------------------
STAFF_MODEL_WEIGHT = 0.75
STAFF_GAME_WEIGHT = 0.25
STAFF_MIN_VALID_RATING = 2  # 0/1 = placeholder / not rated in FM27 saves


def staff_template_weights(template: str) -> tuple[dict, dict]:
    t = STAFF_CFG["templates"].get(template) or {}
    return t.get("weights") or {}, t.get("keys") or {}


def _staff_custom_score(attrs: dict, template: str | None) -> tuple[float | None, dict]:
    """Attribute-template score 0-100 plus component details (weights, raw fit, penalty)."""
    if not template:
        return None, {}
    w, keys = staff_template_weights(template)
    num = 0.0
    den = 0.0
    for a, wt in w.items():
        v = attrs.get(a)
        if v is None:
            continue
        num += wt * (_clamp(v, 0, 20) / 20.0)
        den += wt
    if den <= 0:
        return None, {}
    fit = 100.0 * num / den
    pen = 0.0
    for a, cond in keys.items():
        v = attrs.get(a)
        if v is None:
            continue
        d = cond["t"] - v
        if d > 0:
            pen += cond.get("p", 1.0) * _shortfall(int(d))
    pen = min(15.0, pen)
    return round(_clamp(fit - pen, 0, 100), 1), {"fit": round(fit, 1), "penalty": round(pen, 1), "weights": w, "keys": keys}


def staff_components(s: dict, job: str | None = None) -> dict:
    """Compute the dual-track staff score and return a full, explainable breakdown.

    When `job` is given the person is scored *as if hired for that job*; otherwise
    his current job is used.
    """
    job_key = job or s.get("job")
    job_cfg = JOBS_CFG["jobs"].get(job_key) if job_key else None
    attrs = s.get("attrs") or {}
    template = (job_cfg or {}).get("template")
    rating_field = (job_cfg or {}).get("rating")

    custom, custom_detail = _staff_custom_score(attrs, template)

    raw_rating = None
    if rating_field:
        raw_rating = (s.get("job_ratings") or {}).get(rating_field)
        if raw_rating is not None:
            raw_rating = int(raw_rating)
    game_valid = raw_rating is not None and raw_rating >= STAFF_MIN_VALID_RATING
    gr = raw_rating if game_valid else None
    game_score = round(gr * 5.0, 1) if gr is not None else None

    if game_score is not None and custom is not None:
        total = STAFF_MODEL_WEIGHT * custom + STAFF_GAME_WEIGHT * game_score
        used_game_w, used_model_w = STAFF_GAME_WEIGHT, STAFF_MODEL_WEIGHT
    elif custom is not None:
        total = custom
        used_game_w, used_model_w = 0.0, 1.0
    elif game_score is not None:
        total = game_score
        used_game_w, used_model_w = 1.0, 0.0
    else:
        total = None
        used_game_w, used_model_w = 0.0, 0.0

    return {
        "job": job_key,
        "template": template,
        "custom": custom,
        "custom_detail": custom_detail,
        "rating": raw_rating,
        "rating_valid": bool(game_valid),
        "game": game_score,
        "total": round(total, 1) if total is not None else None,
        "model_weight": used_model_w,
        "game_weight": used_game_w,
    }


def compute_staff_scores(s: dict) -> None:
    job = s.get("job")
    job_cfg = JOBS_CFG["jobs"].get(job) if job else None
    attrs = s.get("attrs") or {}
    template = (job_cfg or {}).get("template")
    comp = staff_components(s)
    gr = comp["rating"]
    game_score = comp["game"]
    custom = comp["custom"]
    total = comp["total"]

    s["game_rating"] = gr
    s["game_rating_valid"] = comp["rating_valid"]
    s["game_score"] = game_score
    s["custom_score"] = custom
    s["staff_score"] = round(total, 1) if total is not None else 0.0
    s["stars_abs"] = stars_abs(total) if total is not None else 0.0
    s["job_label"] = (job_cfg or {}).get("label") or (job or "").replace("_", " ").title() or "—"
    s["job_category"] = (job_cfg or {}).get("category") or "其他"
    s["hireable"] = bool((job_cfg or {}).get("hireable", True)) and bool(job)

    tags = []
    if not s.get("club_uid"):
        tags.append("自由身")

    def a(k, d=10.0):
        v = attrs.get(k)
        return float(v) if v is not None else d

    if a("tactical_knowledge") >= 16:
        tags.append("战术素养")
    if a("tactical") >= 16:
        tags.append("战术训练")
    if a("technical") >= 16 and a("tactical") >= 14:
        tags.append("技术训练")
    if a("working_with_youngsters") >= 16 and a("judging_player_potential") >= 14:
        tags.append("青训培养")
    if a("judging_player_ability") >= 16 and a("judging_player_potential") >= 16:
        tags.append("球员评估")
    if a("negotiating") >= 16:
        tags.append("转会谈判")
    if a("physiotherapy") >= 17:
        tags.append("理疗能力")
    if a("analysing_data") >= 16:
        tags.append("数据分析")
    if a("fitness") >= 17 or a("sports_science") >= 17:
        tags.append("运动科学")
    s["tags"] = tags
    # short reason
    parts = [s.get("job_label") or "—"]
    if custom is not None:
        top = sorted(staff_template_weights(template)[0].items(), key=lambda kv: -kv[1])[:2]
        top_txt = "/".join(f"{_staff_attr_zh(k)} {a(k):.0f}" for k, _ in top if attrs.get(k) is not None)
        if top_txt:
            parts.append(top_txt)
    if comp["total"] is not None:
        parts.append(f"综合 {comp['total']:.0f}")
    s["reason"] = "｜".join(parts)


STAFF_ATTR_ZH = {
    "adaptability": "适应力", "goalkeeping": "守门", "judging_player_ability": "判断能力",
    "judging_player_potential": "判断潜力", "people_management": "人员管理", "motivating": "激励",
    "physiotherapy": "理疗", "tactical_knowledge": "战术知识", "attacking": "进攻训练", "defending": "防守训练",
    "fitness": "体能训练", "possession": "控球训练", "technical": "技术训练", "tactical": "战术训练",
    "analysing_data": "数据分析", "sports_science": "运动科学", "negotiating": "谈判",
    "judging_staff_ability": "判断职员", "set_pieces": "定位球", "authority": "权威",
    "working_with_youngsters": "青训培养", "determination": "决心",
}


def score_for_job(s: dict, job: str | None) -> dict:
    """Score a staff record as if hired for `job` (same formula as compute_staff_scores)."""
    job_cfg = JOBS_CFG["jobs"].get(job) if job else None
    if not job_cfg:
        return {"total": None, "game": None, "custom": None, "rating": None, "rating_valid": False,
                "model_weight": 0.0, "game_weight": 0.0, "detail": {}}
    comp = staff_components(s, job)
    return {"total": comp["total"], "game": comp["game"], "custom": comp["custom"], "rating": comp["rating"],
            "rating_valid": comp["rating_valid"], "model_weight": comp["model_weight"],
            "game_weight": comp["game_weight"], "detail": comp["custom_detail"]}


def _staff_attr_zh(k: str) -> str:
    return STAFF_ATTR_ZH.get(k, k)
