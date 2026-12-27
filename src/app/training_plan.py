"""Community-tested FM27 training plan: weekly schedules, intensity bands, individual focus.

Scheme follows the FM-Arena / PlayGM community tests for FM27 (ZaZ, harvestgreen22, FM Portugal
summary):
  * weekly load: Conditioning + Attacking Ball Work (+ Build Up / Chance Creation / Pressing
    Intensity / Out Of Possession Shape), compressed into few training days
  * full rest the day after a match ("super rest"), rest on other free days
  * team training intensity: No pitch or gym work for very poor / poor / fair condition,
    Double Intensity for good / excellent
  * individual training focus: Quickness (速度) for outfield players, GK Shot Stopping for GKs;
    individual intensity stays Automatic
  * youth teams (U21 / U18): Light Conditioning + Conditioning + Attacking - Balanced

Session names/effects come from FM27's own training data (config/training_catalog.json);
weekly schedules can be exported as FM27 `.fmf` files into the game's `schedules` folder.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import training_catalog, scoring, store
from .paths import DEFAULT_GAMES_DIR
from . import fmf_pack

# FM27 internal session codes (see config/training_catalog.json)
PASSING = 0
BUILD_UP = 1
CHANCE = 2
PRESS = 5
OOPS = 7
ABW = 201          # Attacking Ball Work 进攻球感训练
ATT_BALANCED = 204  # Attacking - Balanced 进攻 - 均衡
REST = 300
LIGHT = 302
COND = 303         # Conditioning 体能
HEAVY = 304        # Heavy Conditioning 高强度体能训练
MATCH = 500

DAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

_R = [REST, REST, REST]

# 7 rows (Mon..Sun) x 3 slots
VARIANT_DEFS: list[dict] = [
    {
        "key": "match_sat", "name": "周六比赛周", "team": "一线队",
        "desc": "一周一赛（周六）。周一/周二、周四安排 9 节课程，周三/周五/周日全休；赛后次日为全休「超级恢复」。",
        "when": "本周只有一场周六比赛",
        "days": [
            [COND, ABW, BUILD_UP],
            [CHANCE, PRESS, OOPS],
            _R,
            [CHANCE, PRESS, OOPS],
            _R,
            [REST, REST, MATCH],
            _R,
        ],
    },
    {
        "key": "match_wed", "name": "周三比赛周", "team": "一线队",
        "desc": "一周一赛（周三）。周四为赛后全休「超级恢复」，周五/周六安排战术与球技课。",
        "when": "本周只有一场周三比赛",
        "days": [
            [COND, ABW, BUILD_UP],
            _R,
            [REST, REST, MATCH],
            _R,
            [CHANCE, PRESS, OOPS],
            [CHANCE, PRESS, OOPS],
            _R,
        ],
    },
    {
        "key": "match_wed_sat", "name": "一周双赛周", "team": "一线队",
        "desc": "周三 + 周六双赛。缩减为 4 节核心课程（体能 + 进攻球感训练 + 机会创造 + 压迫强度），比赛次日一律全休。",
        "when": "本周有周三、周六两场比赛",
        "days": [
            [COND, ABW, CHANCE],
            _R,
            [REST, REST, MATCH],
            _R,
            [PRESS, REST, REST],
            [REST, REST, MATCH],
            _R,
        ],
    },
    {
        "key": "no_match", "name": "无比赛周", "team": "一线队",
        "desc": "整周无比赛。保持 9 节课程（体能 + 进攻球感 + 机会创造×2 + 压迫强度×2 + 无球队形×2 + 进攻组织），间隔安排全休日。",
        "when": "本周没有比赛（或仅有友谊赛）",
        "days": [
            [COND, ABW, BUILD_UP],
            [CHANCE, PRESS, OOPS],
            _R,
            [CHANCE, PRESS, OOPS],
            _R,
            _R,
            _R,
        ],
    },
    {
        "key": "reduced", "name": "减量周", "team": "一线队",
        "desc": "伤病偏多或赛程密集时使用：仅 4 节课程（体能 + 进攻球感训练 + 机会创造 + 压迫强度），其余全休。",
        "when": "伤病增多 / 赛程密集 / 体能吃紧时临时替换",
        "days": [
            [COND, ABW, CHANCE],
            [PRESS, REST, REST],
            _R,
            _R,
            _R,
            _R,
            _R,
        ],
    },
    {
        "key": "preseason", "name": "季前体能周", "team": "一线队",
        "desc": "季前前两周以体能打底：高强度体能 + 体能 + 进攻球感训练，隔天休息；配合友谊赛拉比赛状态。",
        "when": "季前备战前 1–2 周",
        "days": [
            [HEAVY, COND, REST],
            [COND, ABW, REST],
            _R,
            [COND, ABW, REST],
            [HEAVY, COND, REST],
            _R,
            _R,
        ],
    },
    {
        "key": "youth", "name": "青训周（U21 / U18）", "team": "青训",
        "desc": "青训梯队使用：轻度体能训练 + 体能 + 进攻-均衡，每周 4 个训练日、每训练日 3 节。",
        "when": "U21 / U18 等青训梯队",
        "days": [
            [LIGHT, COND, ATT_BALANCED],
            [LIGHT, COND, ATT_BALANCED],
            _R,
            [LIGHT, COND, ATT_BALANCED],
            [LIGHT, COND, ATT_BALANCED],
            _R,
            _R,
        ],
    },
]

INTENSITY_BANDS = [
    {"key": "very_poor", "zh": "状况非常差", "color": "red", "setting": "no_work", "setting_zh": "不做安排（不安排场地 / 健身房训练）"},
    {"key": "poor", "zh": "状况差", "color": "red", "setting": "no_work", "setting_zh": "不做安排（不安排场地 / 健身房训练）"},
    {"key": "fair", "zh": "状况一般", "color": "orange", "setting": "no_work", "setting_zh": "不做安排（不安排场地 / 健身房训练）"},
    {"key": "good", "zh": "状况良好", "color": "green", "setting": "double", "setting_zh": "双倍强度"},
    {"key": "excellent", "zh": "状况优秀", "color": "green", "setting": "double", "setting_zh": "双倍强度"},
]

FOCUS_OUTFIELD = {"key": "quickness", "label": "速度", "en": "Quickness", "trains": "速度 + 爆发力"}
FOCUS_GK = {"key": "gk_shot_stopping", "label": "门将扑救", "en": "GK Shot Stopping", "trains": "门将扑救相关属性"}
FOCUS_ENDURANCE = {"key": "endurance", "label": "耐力", "en": "Endurance", "trains": "耐力 + 工作投入"}
FOCUS_RESISTANCE = {"key": "resistance", "label": "对抗", "en": "Resistance", "trains": "强壮 + 弹跳"}


def _render_day(codes: list[int], weekday_idx: int) -> dict:
    sess = []
    for c in codes:
        info = training_catalog.session_info(c)
        is_rest = c == REST
        is_match = c == MATCH
        sess.append({
            "code": c, "zh": info["zh"], "en": info.get("en") or info.get("name") or "",
            "cat": info.get("category_zh") or "", "rest": is_rest, "match": is_match,
        })
    return {"weekday": DAY_NAMES[weekday_idx], "sessions": sess,
            "rest_day": all(x["rest"] for x in sess), "match_day": any(x["match"] for x in sess)}


def _render_variant(defn: dict) -> dict:
    days = [_render_day(codes, i) for i, codes in enumerate(defn["days"])]
    n = sum(1 for d in days for s in d["sessions"] if not s["rest"] and not s["match"])
    train_days = sum(1 for d in days if not d["rest_day"] and not d["match_day"])
    match_days = [DAY_NAMES[i] for i, d in enumerate(days) if d["match_day"]]
    return {
        "key": defn["key"], "name": defn["name"], "team": defn["team"], "desc": defn["desc"],
        "when": defn["when"], "days": days, "session_count": n, "train_days": train_days,
        "match_days": match_days, "rest_days": sum(1 for d in days if d["rest_day"]),
        "codes": defn["days"],
    }


def variants() -> list[dict]:
    return [_render_variant(v) for v in VARIANT_DEFS]


def variant(key: str) -> dict | None:
    d = next((v for v in VARIANT_DEFS if v["key"] == key), None)
    return _render_variant(d) if d else None


# ------------------------------------------------------------------ fixture-aware week suggestion
def _parse_iso(s) -> date | None:
    try:
        return date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def suggest_weeks(snap: dict | None, n_weeks: int = 6) -> dict:
    snap = snap or {}
    meta = snap.get("meta") or {}
    gd = _parse_iso(snap.get("game_date") or meta.get("game_date"))
    fixtures = snap.get("fixtures") or []
    source = "snapshot" if fixtures else "assumed"
    weeks: list[dict] = []
    if gd is None:
        return {"source": "none", "game_date": None, "weeks": []}
    start = gd - timedelta(days=gd.weekday())
    for i in range(max(1, min(int(n_weeks), 12))):
        ws = start + timedelta(days=7 * i)
        we = ws + timedelta(days=6)
        ms = []
        for f in fixtures:
            fd = _parse_iso(f.get("date"))
            if fd and ws <= fd <= we:
                ms.append({"date": f.get("date"), "weekday": DAY_NAMES[fd.weekday()],
                           "opponent": f.get("opponent") or "对手", "home": bool(f.get("home")),
                           "venue": f.get("venue") or ("主" if f.get("home") else "客"),
                           "competition": f.get("competition") or ""})
        if source == "snapshot":
            if len(ms) >= 2:
                key, reason = "match_wed_sat", f"本周 {len(ms)} 场比赛"
            elif len(ms) == 1:
                wd = _parse_iso(ms[0]["date"]).weekday()
                if wd == 2:
                    key, reason = "match_wed", "周三比赛"
                else:
                    key, reason = "match_sat", f"{DAY_NAMES[wd]}比赛（按单赛模板）"
            else:
                key, reason = "no_match", "本周无比赛"
        else:
            key, reason = "match_sat", "当前快照未记录赛程，按周六比赛周默认"
        weeks.append({
            "week_start": ws.isoformat(), "week_end": we.isoformat(),
            "label": f"{ws.month:02d}-{ws.day:02d} ~ {we.month:02d}-{we.day:02d}",
            "week_index": i,
            "is_current": ws <= gd <= we,
            "matches": ms, "variant": key, "reason": reason,
        })
    return {"source": source, "game_date": gd.isoformat(), "weeks": weeks}


# ------------------------------------------------------------------ individual training focus
def _focus_for(p: dict) -> dict:
    is_gk = (p.get("pos_group") == "GK") or (p.get("best_pos") == "GK")
    if is_gk:
        return {**FOCUS_GK, "why": "门将统一设为「门将扑救」"}
    attrs = p.get("attrs") or {}
    try:
        pace = float(attrs.get("pace")) if attrs.get("pace") is not None else None
        acc = float(attrs.get("acceleration")) if attrs.get("acceleration") is not None else None
        st = float(attrs.get("stamina") or 0)
        wr = float(attrs.get("work_rate") or 0)
        strength = float(attrs.get("strength") or 0)
        jump = float(attrs.get("jumping_reach") or 0)
    except Exception:
        pace = acc = None
        st = wr = strength = jump = 0.0
    if pace is not None and acc is not None and pace >= 17 and acc >= 17:
        if strength < 14 or jump < 14:
            return {**FOCUS_RESISTANCE, "why": "速度 / 爆发已达 17+，可改「对抗」补强壮与弹跳"}
        if st < 14 or wr < 14:
            return {**FOCUS_ENDURANCE, "why": "速度 / 爆发已达 17+，可改「耐力」补耐力与工作投入"}
        return {**FOCUS_OUTFIELD, "why": "速度 / 爆发接近上限，可保持或按短板改「耐力 / 对抗」"}
    return {**FOCUS_OUTFIELD, "why": "非门将统一设为「速度」，练到速度 / 爆发力接近 19–20 再考虑切换"}


def individual_rows(snap: dict) -> list[dict]:
    managed = snap.get("managed") or {}
    club_uid = managed.get("club_uid")
    if not club_uid:
        return []
    club = (snap.get("clubs") or {}).get(club_uid) or {}
    slot_labels = {int(t.get("slot") or 0): (t.get("label") or "") for t in (club.get("teams") or [])}
    pool = [p for p in (snap.get("players_by_club") or {}).get(club_uid, []) if p.get("active")]
    loans = (snap.get("loan_out_by_club") or {}).get(club_uid) or []
    allp = pool + loans
    try:
        full_map = store.players_full_many(snap.get("id"), [p.get("uid") for p in allp if p.get("uid")])
    except Exception:
        full_map = {}
    seen = set()
    rows = []
    for p in allp:
        uid = p.get("uid")
        if uid in seen:
            continue
        seen.add(uid)
        full = full_map.get(uid) or {}
        attrs = full.get("attrs") or p.get("attrs") or {}
        pf = {**full, **p, "attrs": attrs}
        slot = p.get("team_slot")
        slot = 0 if slot is None else int(slot)
        team_label = "外租" if p.get("loan_out") else slot_labels.get(slot, "一线队" if slot == 0 else f"梯队 {slot}")
        f = _focus_for(pf)
        rows.append({
            "uid": uid, "name": p.get("display_name") or p.get("name_en") or "",
            "age": p.get("age"), "pos": p.get("best_pos"),
            "pos_zh": scoring.POSITIONS.get(p.get("best_pos") or "", p.get("best_pos") or "—"),
            "pos_group": p.get("pos_group"), "gk": (p.get("pos_group") == "GK"),
            "team_label": team_label, "ca": p.get("ca"), "pa": p.get("pa"),
            "pace": attrs.get("pace"), "acceleration": attrs.get("acceleration"),
            "stamina": attrs.get("stamina"), "work_rate": attrs.get("work_rate"),
            "focus_key": f["key"], "focus_zh": f["label"], "focus_en": f["en"],
            "focus_trains": f.get("trains") or "", "why": f["why"],
            "intensity": "自动",
        })
    order = {"一线队": 0, "U21": 1, "U18": 2, "外租": 9}
    rows.sort(key=lambda r: (order.get(r["team_label"], 5), -(r.get("ca") or 0)))
    return rows


def individual_summary(rows: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["focus_zh"]] = counts.get(r["focus_zh"], 0) + 1
    return {"total": len(rows), "focus_counts": counts, "intensity": "自动",
            "rule": "个人训练 → 汇总 → 「训练重点」：非门将设为「速度」，门将设为「门将扑救」；个人强度保持「自动」（跟随全队训练强度的体能分档）。"}


# ------------------------------------------------------------------ pack export
def schedules_dir():
    return DEFAULT_GAMES_DIR.parent / "schedules"


EXPORT_ORDER = ["no_match", "match_wed", "match_sat", "match_wed_sat", "reduced", "preseason", "youth"]
EXPORT_NAMES = {
    "no_match": "FM超级助手_无比赛周.fmf",
    "match_wed": "FM超级助手_周三比赛周.fmf",
    "match_sat": "FM超级助手_周六比赛周.fmf",
    "match_wed_sat": "FM超级助手_一周双赛周.fmf",
    "reduced": "FM超级助手_减量周.fmf",
    "preseason": "FM超级助手_季前体能周.fmf",
    "youth": "FM超级助手_青训周.fmf",
}

EXPORT_STEPS = [
    "打开游戏内「训练」→「概要」（日程表）→ 点击任意一周的「赛程重点」→「创建新计划」→ 左上角「日程」→「定制日程」→「载入」，选择对应的 .fmf 文件。",
    "按当周赛程选择周类型：无比赛周 / 周三比赛周 / 周六比赛周 / 一周双赛周；季前用「季前体能周」，U21/U18 用「青训周」，伤病或密集赛程改用「减量周」。",
    "训练强度：训练 → 训练强度 → 按体能状况五档设置：非常差 / 差 / 一般 = 不做安排，良好 / 优秀 = 双倍强度。",
    "个人训练：训练 → 个人训练 → 汇总 → 非门将「训练重点」设为「速度」，门将设为「门将扑救」；个人强度保持「自动」。",
    "建议在偏好设置里固定「周三 / 周六比赛日」，避免比赛日打乱已套用的周计划。",
]


def export_pack(snap: dict | None = None, out_dir: str | None = None) -> dict:
    dest = None
    if out_dir:
        from pathlib import Path as _P
        dest = _P(out_dir)
    else:
        dest = schedules_dir()
    files = []
    errors = []
    for key in EXPORT_ORDER:
        defn = next(v for v in VARIANT_DEFS if v["key"] == key)
        name = EXPORT_NAMES[key]
        try:
            res = fmf_pack.write_fmf(dest / name, defn["days"], name=name[:-4])
            files.append({"key": key, "variant": defn["name"], "name": name, "path": res["path"],
                          "bytes": res["bytes"],
                          "session_count": sum(1 for d in defn["days"] for c in d if c not in (REST,))})
        except Exception as e:  # pragma: no cover
            errors.append(f"{name}: {e}")
    return {"ok": bool(files) and not errors, "dir": str(dest), "files": files, "errors": errors,
            "steps": EXPORT_STEPS}


# ------------------------------------------------------------------ view
def plan_view(snap: dict | None, args: dict | None = None, settings: dict | None = None) -> dict:
    args = args or {}
    try:
        n_weeks = int(args.get("weeks") or 6)
    except Exception:
        n_weeks = 6
    snap = snap or {}
    ind = individual_rows(snap) if snap else []
    weeks = suggest_weeks(snap, n_weeks) if snap else {"source": "none", "game_date": None, "weeks": []}
    return {
        "game_date": (snap.get("game_date") or (snap.get("meta") or {}).get("game_date")),
        "scheme": {
            "name": "社区实测方案（ZaZ / harvestgreen22）",
            "source": "FM-Arena ZaZ 训练日程与赛后全休、爆棚 harvestgreen22 测试结论、FM Portugal 社区汇总",
            "principles": [
                "训练日集中在少数几天：体能 + 进攻球感训练为主，搭配 机会创造 / 压迫强度 / 无球队形 / 进攻组织；其余日子休息",
                "比赛次日全休（「超级恢复」），双赛周缩减为 4 节核心课程",
                "训练强度按体能状况分档：非常差 / 差 / 一般 不做安排，良好 / 优秀 双倍强度",
                "个人训练重点：非门将「速度」，门将「门将扑救」；个人强度保持自动",
            ],
        },
        "variants": variants(),
        "weeks": weeks.get("weeks") or [],
        "fixture_source": weeks.get("source"),
        "intensity": {
            "bands": INTENSITY_BANDS,
            "rule": "训练强度界面按体能状况从左到右（非常差 → 优秀）：不做安排、不做安排、不做安排、双倍强度、双倍强度。双倍强度不会显著增加受伤，训练受伤主要来自训练数量。",
            "note": "个人强度保持「自动」，由该分档自动决定双倍 / 不做安排，自动触发赛后一日休。",
        },
        "individual": {
            "rows": ind,
            "summary": individual_summary(ind),
            "focus_outfield": FOCUS_OUTFIELD,
            "focus_gk": FOCUS_GK,
            "options": [FOCUS_OUTFIELD, FOCUS_GK, FOCUS_ENDURANCE, FOCUS_RESISTANCE],
        },
        "schedules_dir": str(schedules_dir()),
        "export_steps": EXPORT_STEPS,
        "catalog": {"count": len(training_catalog.load().get("sessions") or []),
                    "categories": training_catalog.load().get("categories") or {}},
    }
