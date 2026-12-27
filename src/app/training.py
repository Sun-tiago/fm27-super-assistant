"""Training view: per-player training performance model, focus & intensity advice.

The save exposes no coach-rated training numbers on the supported FM27 layouts, so
"训练表现" is modelled from readable signals only:

* 职业态度 — 职业素养 / 决心 / 工作投入 / 雄心（personality + mental attributes）
* 身体状态 — 体能 / 比赛锐利度 / 体质 / 伤病倾向（伤缺时封顶）
* 成长势头 — 最近一次快照的 CA 变化 + 年龄段与成长空间

Recommendations come from the player's best role key attributes (config/roles.json
`keys` thresholds), mapped onto FM training units, plus intensity / weaker-foot /
mentor suggestions. `training_plan()` turns a player's row into the two values the
save actually stores per player: individual training intensity & weaker-foot training.
"""
from __future__ import annotations

from collections import Counter

from . import scoring, store
from .api import POS_GROUP_ZH, _managed_uid, _select_team_slots, _squad_players, _club_row, club_teams, _changes_map

# attribute -> FM training unit (Chinese)
TRAIN_UNIT_BY_ATTR = {
    "finishing": "射门", "long_shots": "射门", "penalty_taking": "射门", "heading": "射门",
    "off_the_ball": "进攻", "composure": "进攻",
    "passing": "传球", "vision": "传球", "crossing": "传球",
    "first_touch": "控球", "technique": "控球",
    "dribbling": "盘带", "flair": "盘带", "agility": "盘带", "balance": "盘带",
    "tackling": "防守", "marking": "防守", "positioning": "防守", "concentration": "防守", "anticipation": "防守",
    "pace": "身体", "acceleration": "身体", "stamina": "身体", "strength": "身体",
    "jumping_reach": "身体", "natural_fitness": "身体", "work_rate": "身体",
    "handling": "守门", "reflexes": "守门", "aerial_reach": "守门", "command_of_area": "守门",
    "communication": "守门", "kicking": "守门", "throwing": "守门", "one_on_ones": "守门",
    "punching": "守门", "rushing_out": "守门", "eccentricity": "守门",
    "corners": "定位球", "free_kick_taking": "定位球", "long_throws": "定位球",
    "decisions": "战术", "teamwork": "战术", "leadership": "战术", "bravery": "战术",
    "determination": "战术", "aggression": "战术", "important_matches": "战术", "consistency": "战术",
}
UNIT_ORDER = ["射门", "进攻", "传球", "控球", "盘带", "防守", "身体", "守门", "定位球", "战术"]

INTENSITY_SAVE = {"half": 0, "normal": 1, "double": 2, "automatic": 255}
INTENSITY_LABEL = {"half": "减量", "normal": "正常", "double": "加练", "automatic": "自动"}
INTENSITY_KEY_BY_CODE = {0: "half", 1: "normal", 2: "double", 255: "automatic"}
GK_UNIT_ATTRS = {
    "handling", "reflexes", "aerial_reach", "command_of_area", "communication", "kicking",
    "throwing", "one_on_ones", "punching", "rushing_out", "eccentricity",
    "positioning", "concentration", "anticipation", "decisions", "composure",
}


def _unit_for(attr: str, pos_group: str | None) -> str:
    if pos_group == "GK" and attr in GK_UNIT_ATTRS:
        return "守门"
    return TRAIN_UNIT_BY_ATTR.get(attr, "战术")

STATE_PRIORITY = {"injured": 0, "low": 1, "ok": 2, "good": 3, "great": 4}


def _clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, v))


def _f(v, default=None):
    try:
        if v is None or v == "":
            return default
        return float(v)
    except Exception:
        return default


def _i(v, default=None):
    try:
        return int(round(float(v)))
    except Exception:
        return default


def evaluate_player(p: dict, delta: dict | None = None) -> dict:
    """Model one player's training performance, state, focus and intensity advice."""
    changes = delta or {}
    attrs = p.get("attrs") or {}
    pers = p.get("personality") or {}

    def a(k, d=10.0):
        v = attrs.get(k)
        return float(v) if v is not None else d

    def pe(k, d=10.0):
        v = pers.get(k)
        return float(v) if v is not None else d

    age = int(p.get("age") or 30)
    ca = _i(p.get("ca"))
    pa = _i(p.get("pa"))
    gap = max(0, (pa or ca or 0) - (ca or 0))
    injured = bool(p.get("injured"))
    cond = _f(p.get("condition"), 90.0)
    sharp = _f(p.get("sharpness"), 70.0)
    morale = p.get("morale_raw")
    inj_hist = p.get("injury") or {}
    inj_hist_n = _i(inj_hist.get("history_count"), 0) or 0
    inj_major = _i(inj_hist.get("history_major"), 0) or 0
    season = p.get("season") or {}
    overall = season.get("overall") or {}
    minutes = int(overall.get("minutes") or 0)
    dca = _i(changes.get("ca")) if changes.get("ca") is not None else None

    # --- attitude (0-100)
    prof, det, wr, amb = pe("professionalism"), a("determination"), a("work_rate"), pe("ambition")
    attitude = _clamp((prof * 0.35 + det * 0.25 + wr * 0.20 + amb * 0.20) * 5.0)

    # --- body / recovery (0-100)
    nf, ip = a("natural_fitness"), a("injury_proneness")
    body = _clamp(cond * 0.40 + sharp * 0.25 + (nf * 5.0) * 0.20 + ((20.0 - ip) * 5.0) * 0.15)
    if injured:
        body = min(body, 25.0)

    # --- growth momentum (0-100)
    if dca is not None:
        growth = _clamp(55.0 + dca * 12.0, 15.0, 95.0)
    else:
        growth = 55.0
    if age <= 23 and gap >= 15:
        growth = min(100.0, growth + 6.0)

    score = round(attitude * 0.40 + body * 0.30 + growth * 0.30, 1)

    if injured:
        state = ("injured", "伤缺恢复")
    elif score >= 74:
        state = ("great", "表现优秀")
    elif score >= 62:
        state = ("good", "表现稳定")
    elif score >= 48:
        state = ("ok", "表现一般")
    else:
        state = ("low", "需要激活")

    # --- training focus: role-important attributes with the most room / biggest shortfall
    key_attrs = scoring.key_attrs_for(p)
    key_map = {k["key"]: k for k in key_attrs}
    role = scoring.ROLE_BY_KEY.get(p.get("best_role")) or {}
    weights = role.get("weights") or {}
    pos_group = p.get("pos_group")
    cands = []
    for attr, w in weights.items():
        v = attrs.get(attr)
        if v is None:
            continue
        v = float(v)
        t = key_map.get(attr, {}).get("target")
        short = max(0.0, float(t or 0.0) - v)
        room = max(0.0, 20.0 - v)
        prio = float(w) * room + short * 4.0 * float(w)
        status = "gap" if short > 0 else ("near" if room >= 6 else "hit")
        cands.append({"key": attr, "label": scoring.ATTR_ZH.get(attr, attr), "value": round(v, 1),
                      "target": (round(float(t), 1) if (t is not None and short > 0) else None),
                      "gap": round(short, 1), "room": round(room, 1), "weight": w,
                      "unit": _unit_for(attr, pos_group), "prio": prio, "status": status})
    cands.sort(key=lambda x: (-x["prio"], -x["weight"], x["value"]))
    veteran = age >= 31 and gap <= 6
    focus = [] if veteran else cands[:2]
    seen_units: list[str] = []
    for c in cands[:5]:
        if c["unit"] not in seen_units:
            seen_units.append(c["unit"])
    units = seen_units[:3] if not veteran else []
    if not units and key_attrs and not veteran:
        units = [_unit_for(key_attrs[0]["key"], pos_group)]

    # --- intensity recommendation
    if injured:
        intensity = {"key": "recover", "label": "免训恢复", "save_key": "half", "reason": "伤缺中，优先恢复与理疗；写入减量强度"}
    elif age >= 31 or cond < 85 or ip >= 15 or inj_major >= 2:
        why = []
        if age >= 31:
            why.append(f"年龄 {age}，控制负荷")
        if cond < 85:
            why.append(f"体能 {round(cond)}%，需要恢复")
        if ip >= 15:
            why.append("伤病倾向偏高")
        if inj_major >= 2:
            why.append("重伤记录较多")
        intensity = {"key": "half", "label": "减量", "save_key": "half", "reason": "；".join(why)}
    elif age <= 23 and gap >= 12 and attitude >= 65 and cond >= 88 and ip <= 12 and nf >= 11:
        intensity = {"key": "double", "label": "加练", "save_key": "double",
                     "reason": f"{age} 岁 · 成长空间 {gap} · 态度与体能达标"}
    else:
        intensity = {"key": "normal", "label": "正常", "save_key": "normal",
                     "reason": "负荷与成长需求平衡"}

    # --- weaker foot
    lf, rf = _i(p.get("left_foot"), 0) or 0, _i(p.get("right_foot"), 0) or 0
    weak_foot, strong_foot = min(lf, rf), max(lf, rf)
    wf_on = p.get("weaker_foot_training")
    wf_rec = bool((not wf_on) and weak_foot <= 10 and strong_foot >= 14 and age <= 22 and gap >= 10)
    weaker = {
        "recommend": wf_rec, "training_on": wf_on,
        "label": "逆足训练", "weak": weak_foot, "strong": strong_foot,
        "reason": (
            "已开启逆足训练" if wf_on else
            (f"逆足 {weak_foot} / 惯用脚 {strong_foot}，年龄 {age} 处于可塑阶段" if wf_rec else
             ("逆足已达标" if weak_foot >= 12 else "当前阶段以位置训练为主"))
        ),
    }

    # --- mentor suggestion
    mentor_rec = bool((prof < 10 or det < 10) and age <= 23)
    mentor = {"recommend": mentor_rec,
              "reason": (f"职业素养 {round(prof)} · 决心 {round(det)}，建议安排导师带教" if mentor_rec else "")}

    # --- advice line
    def _focus_txt(f):
        return f"{f['label']} {round(f['value'])}" + (f"→{round(f['target'])}" if f.get("target") is not None else "")

    if injured:
        advice = "伤缺恢复期：以恢复训练与理疗为主，恢复后先做减量强度"
    else:
        parts = []
        if focus:
            parts.append("重点练 " + "、".join(_focus_txt(f) for f in focus))
        elif veteran:
            parts.append("老将保持状态：角色训练与负荷管理为主")
        elif key_attrs:
            parts.append("角色关键属性达标，保持角色训练")
        if units:
            parts.append("训练组优先 " + "、".join(units[:2]))
        parts.append(f"强度{intensity['label']}")
        if wf_rec:
            parts.append("开启逆足训练")
        if mentor_rec:
            parts.append("安排导师带教")
        advice = "；".join(parts)

    cur_int_key = p.get("training_intensity")
    cur_int_label = INTENSITY_LABEL.get(cur_int_key, "自动") if cur_int_key else "自动"
    status_text = f"体能 {round(cond)}% · 锐利度 {round(sharp)}% · 职业素养 {round(prof)} · 决心 {round(det)}"
    if inj_hist_n:
        status_text += f" · 伤病史 {inj_hist_n} 次"

    return {
        "uid": p["uid"], "name": p.get("display_name") or p.get("name_zh") or p.get("name_en") or "",
        "name_en": p.get("name_en") or "", "age": age,
        "pos": p.get("best_pos"), "pos_zh": scoring.POSITIONS.get(p.get("best_pos") or "", "—"),
        "pos_group": p.get("pos_group"), "pos_group_zh": POS_GROUP_ZH.get(p.get("pos_group") or "", ""),
        "role_key": p.get("best_role"),
        "role": scoring.ROLE_BY_KEY[p["best_role"]]["label"] if p.get("best_role") in scoring.ROLE_BY_KEY else "—",
        "role_score": p.get("best_role_score"),
        "ca": ca, "pa": pa, "gap": gap,
        "nation": p.get("nation_zh") or "",
        "team_slot": p.get("team_slot"), "on_loan": bool(p.get("on_loan")),
        "score": score, "state": {"key": state[0], "label": state[1]},
        "parts": {"attitude": round(attitude, 1), "body": round(body, 1), "growth": round(growth, 1)},
        "focus": focus, "units": units,
        "key_attrs": key_attrs,
        "intensity": intensity, "weaker_foot": weaker, "mentor": mentor,
        "advice": advice, "status_text": status_text,
        "injured": injured,
        "condition": cond, "sharpness": sharp, "morale_raw": morale,
        "minutes": minutes, "dca": dca,
        "training_intensity": cur_int_key, "training_intensity_label": cur_int_label,
        "weaker_foot_training": wf_on,
        "weaker_foot_code": None,  # filled from the save when a patch is planned
        "professionalism": round(prof, 1), "determination": round(det, 1), "work_rate": round(wr, 1),
    }


def training_view(snap: dict, args: dict, settings: dict) -> dict:
    managed_uid = _managed_uid(snap, args)
    club = snap["clubs"].get(managed_uid) if managed_uid is not None else None
    if not club:
        return {"has_club": False, "rows": [], "teams": [], "team_slots": []}
    teams_all = club_teams(snap, managed_uid)
    teams = [t for t in teams_all if t["slot"] >= 0]  # loaned-out players train elsewhere
    team_slots = _select_team_slots(args, teams) or []
    squad, _all = _squad_players(snap, managed_uid, team_slots=team_slots)
    full_map = store.players_full_many(snap.get("id"), [p["uid"] for p in squad])
    changes = _changes_map(snap) or {}
    team_label = {t["slot"]: t["label"] for t in teams_all}
    rows = []
    for p in squad:
        full = full_map.get(p["uid"])
        rec = {**p, **(full or {})}
        row = evaluate_player(rec, changes.get(str(p["uid"])) if changes else None)
        row["team_label"] = team_label.get(0 if p.get("team_slot") is None else int(p.get("team_slot")), "—")
        rows.append(row)
    rows.sort(key=lambda r: (STATE_PRIORITY.get(r["state"]["key"], 9), r["score"], -(r.get("gap") or 0)))

    # ---- summary
    n = len(rows)
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None  # noqa: E731
    state_counts = Counter(r["state"]["key"] for r in rows)
    int_counts = Counter(r["intensity"]["label"] for r in rows)
    unit_counts: Counter = Counter()
    for r in rows:
        for u in r["units"][:2]:
            unit_counts[u] += 1
    units_top = [{"unit": u, "count": c} for u, c in sorted(unit_counts.items(), key=lambda kv: (-kv[1], UNIT_ORDER.index(kv[0]) if kv[0] in UNIT_ORDER else 99))][:5]
    summary = {
        "n": n,
        "avg_score": avg([r["score"] for r in rows]),
        "avg_attitude": avg([r["parts"]["attitude"] for r in rows]),
        "avg_body": avg([r["parts"]["body"] for r in rows]),
        "avg_growth": avg([r["parts"]["growth"] for r in rows]),
        "states": {k: state_counts.get(k, 0) for k in ("great", "good", "ok", "low", "injured")},
        "intensity_counts": {k: int_counts.get(k, 0) for k in ("加练", "正常", "减量", "免训恢复")},
        "units_top": units_top,
        "weaker_foot_n": sum(1 for r in rows if r["weaker_foot"]["recommend"]),
        "mentor_n": sum(1 for r in rows if r["mentor"]["recommend"]),
        "injured_n": state_counts.get("injured", 0),
        "template": "职业态度 40% · 身体状态 30% · 成长势头 30%",
    }
    # ---- team-level notes (短句，结论先行)
    notes = []
    if rows:
        notes.append(f"全队训练表现均值 {summary['avg_score']}，{summary['states']['great'] + summary['states']['good']} 人状态在线，{summary['states']['low'] + summary['states']['injured']} 人需要调整。")
        if summary["intensity_counts"]["加练"]:
            notes.append(f"{summary['intensity_counts']['加练']} 人具备加练条件，{summary['intensity_counts']['减量']} 人建议减量，{summary['intensity_counts']['免训恢复']} 人伤缺恢复。")
        if units_top:
            notes.append("重点训练组：" + "、".join(f"{u['unit']}（{u['count']} 人）" for u in units_top[:3]) + "。")
        if summary["weaker_foot_n"]:
            notes.append(f"{summary['weaker_foot_n']} 人适合开启逆足训练。")
        if summary["mentor_n"]:
            notes.append(f"{summary['mentor_n']} 人建议安排导师带教。")
    return {
        "has_club": True, "club": _club_row(snap, club), "teams": teams, "team_slots": team_slots,
        "summary": summary, "notes": notes, "rows": rows,
        "game_date": snap.get("game_date") or (snap.get("meta") or {}).get("game_date"), "changes_available": bool(changes),
    }


def training_plan(snap: dict, uids: list[int], args: dict, settings: dict, overrides: dict | None = None) -> dict:
    """Build the save-patch plan for the chosen players (individual or batch).

    `overrides` may carry per-uid explicit values from the UI:
      { "<uid>": {"intensity": "double"|"normal"|"half"|"auto", "weaker_foot": true|false} }
    Without an override the model's recommendation is used.
    """
    managed_uid = _managed_uid(snap, args)
    if managed_uid is None:
        return {"items": [], "error": "未识别到执教俱乐部"}
    want = [int(u) for u in uids]
    _squad, _ = _squad_players(snap, managed_uid, team_slots=_all_club_slots(snap, managed_uid))
    by_uid = {p["uid"]: p for p in _squad}
    full_map = store.players_full_many(snap.get("id"), want)
    changes = _changes_map(snap) or {}
    items = []
    for uid in want:
        p = by_uid.get(uid) or snap["players_by_uid"].get(uid)
        full = full_map.get(uid)
        if not p or not full:
            continue
        rec = {**p, **full}
        row = evaluate_player(rec, changes.get(str(uid)) if changes else None)
        ov = (overrides or {}).get(str(uid)) or {}
        int_key = ov.get("intensity")
        if int_key in ("rec", "", None):
            save_key = row["intensity"]["save_key"]
        elif int_key == "auto":
            save_key = "automatic"
        elif int_key in ("half", "normal", "double", "automatic"):
            save_key = int_key
        else:
            save_key = row["intensity"]["save_key"]
        wf = ov.get("weaker_foot")
        if wf is None and ov.get("weaker_foot_mode") == "rec":
            wf = None
        if wf is None:
            wf = True if row["weaker_foot"]["recommend"] and not row["weaker_foot"]["training_on"] else None
        items.append({
            "uid": uid, "name": row["name"], "age": row["age"], "role": row["role"],
            "recommend_intensity": row["intensity"]["label"],
            "intensity_save_key": save_key,
            "intensity_label": INTENSITY_LABEL.get(save_key or "", row["intensity"]["label"]),
            "intensity_code": INTENSITY_SAVE.get(save_key) if save_key else None,
            "weaker_foot": bool(wf) if wf is not None else None,
            "weaker_foot_recommend": row["weaker_foot"]["recommend"],
            "advice": row["advice"],
            "focus": row["focus"],
        })
    return {"items": items, "save_path": snap.get("save_path") or snap["meta"].get("save_path")}


def _all_club_slots(snap: dict, club_uid: int) -> list[int]:
    return [t["slot"] for t in club_teams(snap, club_uid) if t["slot"] >= 0 and (t.get("count") or 0) > 0] or [0]
