"""Self-check for the FM超级助手 tool.

Usage:
  python tools/selfcheck.py            # offline checks (modules + configs + latest snapshot)
  python tools/selfcheck.py --http     # also hit the running HTTP API (uses data/runtime.json)

Exit code 0 = all passed.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

PASS = 0
FAIL = 0
SKIP = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}" + (f"  ({detail})" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  ({detail})" if detail else ""))


def skip(name: str, detail: str = "") -> None:
    """Skip checks that need data generated from the user's own FM27 install/save."""
    global SKIP
    SKIP += 1
    print(f"  [SKIP] {name}" + (f"  ({detail})" if detail else ""))


def offline() -> None:
    print("== offline checks ==")
    from app import scoring, store, api
    from app.paths import NAMES_DB, SCOUT_DB, CONFIG_DIR

    try:
        NATIONS_MAP = json.loads((CONFIG_DIR / "nations_zh.json").read_text(encoding="utf-8"))
        NATIONS_OK = isinstance(NATIONS_MAP, dict) and bool(NATIONS_MAP)
    except Exception:
        NATIONS_MAP, NATIONS_OK = {}, False

    # config sanity
    check("roles count == 28", len(scoring.ROLES) == 28, str(len(scoring.ROLES)))
    keys = [r["key"] for r in scoring.ROLES]
    check("role keys unique", len(keys) == len(set(keys)))
    check("preset weights sum to 1", all(abs(sum(p["weights"].values()) - 1.0) < 1e-6 for p in scoring.PRESETS.values()))
    check("tag config loaded", "wonderkid" in scoring.TAGS_CFG)
    check("jobs config has >= 20 hireable", sum(1 for j in scoring.JOBS_CFG["jobs"].values() if j.get("hireable")) >= 20)
    if not NAMES_DB.exists():
        skip("names.sqlite checks", "未找到 data/names.sqlite：先运行 python tools/build_names.py <lang_db.dat> 生成（见 README「首次使用前准备」）")
    else:
        check("names.sqlite exists", True, f"{NAMES_DB.stat().st_size/1e6:.1f} MB")
        from app import names
        names._ensure()
        check("names dict > 350k persons", names.stats()["persons"] > 350_000, str(names.stats()))
        check("sample name 萨卡", names.person_zh("Bukayo Saka") in ("布卡约·萨卡", "萨卡"), names.person_zh("Bukayo Saka"))
        check("sample club 布莱克本", names.club_zh(612)[0].startswith("布莱克本"), names.club_zh(612)[0])

    # snapshot check (use Engine so indexes like players_by_club are built)
    try:
        meta = store.latest_meta()
    except Exception:  # fresh clone: empty/new sqlite has no tables yet
        meta = None
    if not meta:
        skip("snapshot checks", "尚无存档快照：先启动工具（python run.py）刷新一次你的存档，再运行 selfcheck")
        return
    check("snapshot exists", True)
    from app.engine import Engine
    eng = Engine()
    deadline = time.time() + 60
    while eng.snap is None and not eng.refresh.get("error") and time.time() < deadline:
        time.sleep(0.3)
    snap = eng.snap
    check("snapshot loads", snap is not None and len(snap["players"]) > 30_000, f"{len(snap['players']) if snap else 0} players")
    if not snap:
        return
    leagues = snap.get("leagues") or {}
    check("leagues loaded", len(leagues) >= 5, f"{len(leagues)} leagues")
    check("league keys int-able", all(isinstance(k, int) for k in leagues))
    p0 = snap["players"][0]
    for k in ("uid", "display_name", "ca", "pa", "positions", "role_scores", "preset_scores", "stars_abs", "stars_league", "tags", "reason"):
        check(f"player has field {k}", k in p0)
    check("lazy memory: detail-only fields not held in RAM", all(k not in p0 for k in ("attrs", "season", "personality", "traits", "top_roles")))
    # graphics mapping: face/crest files are named by game unique_id, not record uid
    from app import graphics
    check("players carry game unique_id", sum(1 for p in snap["players"] if p.get("unique_id")) > 30_000)
    sp = next((p for p in snap["players"] if p.get("unique_id") and graphics.resolve("face", p["unique_id"])), None)
    if sp:
        check("image uid maps player record uid -> unique_id", eng.image_uid("face", sp["uid"]) == sp["unique_id"], f"{sp['uid']} -> {sp['unique_id']}")
    sc = next((c for c in (snap.get("clubs") or {}).values() if c.get("unique_id") and graphics.resolve("club", c["unique_id"])), None)
    if sc:
        check("image uid maps club record uid -> unique_id", eng.image_uid("club", sc["uid"]) == sc["unique_id"], f"{sc['uid']} -> {sc['unique_id']}")
    check("all role scores <= 100", all((v or 0) <= 100.01 for p in snap["players"] for v in (p.get("role_scores") or {}).values()))
    check("active male pool exists", sum(1 for p in snap["players"] if p.get("active") and not p.get("female")) > 20_000)
    # ensure no outfield player has GK role (sample 2000)
    bad = 0
    for p in snap["players"][:3000]:
        if "Goalkeeper" in (p.get("role_scores") or {}) and (p.get("positions") or {}).get("GK", 0) < 9:
            bad += 1
    check("role eligibility respects position familiarity", bad == 0, str(bad))

    # api-level checks (offline)
    settings = dict(eng.settings)
    pd0 = api.player_detail(snap, p0["uid"], settings, {})
    pl0 = (pd0 or {}).get("player") or {}
    check("lazy detail loads attrs/personality/season/traits",
          all(k in pl0 for k in ("attrs", "personality", "season", "traits", "role_scores", "top_roles"))
          and len(pl0.get("attrs") or {}) > 0 and len(pl0.get("personality") or {}) > 0 and len(pl0.get("season") or {}) > 0
          and isinstance(pl0.get("traits"), list) and len((pd0 or {}).get("role_info") or {}) > 0)
    cmp0 = api.compare_players(snap, [p0["uid"], snap["players"][1]["uid"]], settings, {})
    check("compare carries detail fields (lazy)", bool(cmp0["players"][0].get("attrs")) and bool(cmp0["players"][0].get("personality")))
    q = api.query_players(snap, {"page_size": "10", "sort": "score"}, settings)
    check("query_players returns rows", q.get("total", 0) > 1000 and len(q["rows"]) == 10)
    top = q["rows"][0]
    check("top player is Haaland/Yamal", top["name"] in ("埃尔林·哈兰德", "拉明·亚马尔"), top["name"])
    qw = api.query_players(snap, {"page_size": "5", "age_max": 21, "pa_min": 150, "gap_min": 20, "sort": "growth"}, settings)
    check("prospect (新星) filter works", qw["total"] > 50 and all(r["age"] <= 21 and r["pa"] >= 150 for r in qw["rows"]))
    # v1.7: precise tiered tags (not every youngster is a top prospect)
    tg_tags = [t for t in (api.TAG_LIST or [])]
    check("v1.7 tag system has tiered prospects", all(x in tg_tags for x in ("顶级新星", "高潜新秀", "成长型")) and "小妖" not in tg_tags)
    cnt = {}
    for _p in snap["players"]:
        if _p.get("active"):
            for _t in (_p.get("tags") or []):
                cnt[_t] = cnt.get(_t, 0) + 1
    n_act = sum(1 for _p in snap["players"] if _p.get("active"))
    check("top prospect tag is selective", 0 < cnt.get("顶级新星", 0) < n_act * 0.01 and cnt.get("高潜新秀", 0) < n_act * 0.05,
          f"顶级新星 {cnt.get('顶级新星', 0)} / 高潜新秀 {cnt.get('高潜新秀', 0)} of {n_act}")
    # v1.7.1: save enum codes shown in the UI are translated to Chinese (no raw snake_case)
    check("squad status codes localised", scoring.squad_status_zh("important_player") == "重要球员" and scoring.squad_status_zh("star_player") == "核心球员")
    check("trait codes localised", scoring.trait_zh("DIVES_INTO_TACKLES") == "倒地铲抢" and len(scoring.TRAIT_ZH) == 16
          and not any(re.search(r"[A-Za-z_]", v) for v in scoring.TRAIT_ZH.values()))
    check("legacy reason wording normalised", "Role" not in scoring.localize_reason("角色分 80｜PA170/CA150/20岁")
          and "CA 150 · PA 170 · 20岁" in scoring.localize_reason("角色分 80｜PA170/CA150/20岁"))
    check("legacy slang tags removed", not any(k in cnt for k in ("小妖", "空霸", "玻璃人", "铁人", "精神怪兽", "大场面先生", "同档超模")))
    qn = api.query_players(snap, {"page_size": "5"}, settings)
    check("female excluded by default", "女足" in (qn.get("note") or "") and all("女" not in r["club"] for r in q["rows"][:10]))
    # v1.6: club-context realism (budget + reputation) and upgrade targets
    qr = api.query_players(snap, {"page_size": "10", "sort": "score", "realistic": "1"}, settings)
    check("realistic filter applied for managed club", qr.get("realism_applied") is True and qr["total"] < q["total"],
          f"{qr['total']} vs {q['total']}, hidden {qr.get('hidden_unrealistic')}")
    check("realistic filter excludes Haaland/Mbappe/Yamal",
          not any(r["name"] in ("埃尔林·哈兰德", "基利安·姆巴佩", "拉明·亚马尔") for r in qr["rows"]),
          str([r["name"] for r in qr["rows"][:3]]))
    check("realistic rows are realistic/own club", all(r["realistic"] or r["own_club"] for r in qr["rows"]))
    qa = api.query_players(snap, {"page_size": "10", "sort": "score", "affordable": "1"}, settings)
    check("affordable filter rows are affordable", qa.get("realism_applied") is True and all(r["affordable"] or r["own_club"] for r in qa["rows"]))
    qf = api.query_players(snap, {"page_size": "10", "sort": "score", "foot": "left", "age_min": "20", "age_max": "25", "ca_max": "160"}, settings)
    check("extended filters (foot/age range/CA max) work", qf["total"] > 0 and all(r["age"] <= 25 and r["ca"] <= 160 and r["foot"] == "左脚" for r in qf["rows"]))
    # v1.12: transfer-related filters
    ql = api.query_players(snap, {"page_size": "10", "loan_status": "on_loan"}, settings)
    check("loan_status=on_loan returns only loaned players", ql["total"] > 0 and all(r["on_loan"] for r in ql["rows"]), str(ql["total"]))
    qln = api.query_players(snap, {"page_size": "10", "loan_status": "not_loan"}, settings)
    check("loan_status=not_loan excludes loaned players", qln["total"] > 0 and all(not r["on_loan"] for r in qln["rows"]) and qln["total"] + ql["total"] == q["total"],
          f"{qln['total']} + {ql['total']} = {q['total']}")
    qs = api.query_players(snap, {"page_size": "10", "squad_status": "核心球员,冗余球员"}, settings)
    check("squad_status multi-select works", qs["total"] > 0 and all(r["squad_status"] in ("核心球员", "冗余球员") for r in qs["rows"]), str(qs["total"]))
    qfa = api.query_players(snap, {"page_size": "10", "free_agent": "1"}, settings)
    check("free_agent filter returns clubless players", qfa["total"] > 0 and all(r["free_agent"] for r in qfa["rows"]), str(qfa["total"]))
    qex = api.query_players(snap, {"page_size": "10", "expiring": "1"}, settings)
    check("expiring filter returns contract<=1y players", qex["total"] > 0 and all(r["contract_years"] is not None and r["contract_years"] <= 1.0 for r in qex["rows"]), str(qex["total"]))
    qof = api.query_players(snap, {"page_size": "10", "has_offer": "1"}, settings)
    check("has_offer filter works (empty on no active bids)", qof["total"] == 0 or all(r["offer_count"] > 0 for r in qof["rows"]), str(qof["total"]))
    qmv = api.query_players(snap, {"page_size": "10", "moved": "1"}, settings)
    check("moved filter works", qmv["total"] >= 0 and all(r["moved"] for r in qmv["rows"]), str(qmv["total"]))
    check("player_row exposes transfer fields", all(k in q["rows"][0] for k in ("free_agent", "offer_count", "offer_kinds", "transfer_status", "loan_in", "loan_out")))
    # v1.13: 挂牌/租借标签筛选（合同 e39 位掩码 bit0=挂牌 bit1=租借）
    _sample = dict(snap["players"][0])
    _players = []
    for _i, (_l, _ll) in enumerate([(0, 0), (1, 0), (0, 1), (1, 1)]):
        _p = dict(_sample)
        _p["uid"] = 900000 + _i
        _p["active"] = True
        _p["female"] = False
        _p["transfer_status"] = {"listed": bool(_l), "loan_listed": bool(_ll), "not_for_sale": False, "raw": _l + 2 * _ll}
        _players.append(_p)
    _ts_snap = dict(snap)
    _ts_snap["players"] = _players
    _ts_snap["players_by_uid"] = {p["uid"]: p for p in _players}
    _ts_snap["players_by_club"] = {}
    _ts_snap["offers_by_uid"] = {}
    _qlist = api.query_players(_ts_snap, {"page_size": "50", "listed_status": "listed"}, settings)
    _qloan = api.query_players(_ts_snap, {"page_size": "50", "listed_status": "loan_listed"}, settings)
    _qboth = api.query_players(_ts_snap, {"page_size": "50", "listed_status": "both"}, settings)
    check("listed_status=listed filters listed bit", _qlist["total"] == 2 and all(r["transfer_status"]["listed"] for r in _qlist["rows"]), str(_qlist["total"]))
    check("listed_status=loan_listed filters loan bit", _qloan["total"] == 2 and all(r["transfer_status"]["loan_listed"] for r in _qloan["rows"]), str(_qloan["total"]))
    check("listed_status=both filters both bits", _qboth["total"] == 1 and _qboth["rows"][0]["transfer_status"]["raw"] == 3, str(_qboth["total"]))
    tg = api.upgrade_targets_view(snap, {"page": "1", "page_size": "6"}, settings)
    tg2 = api.upgrade_targets_view(snap, {"page": "2", "page_size": "6"}, settings)
    check("upgrade targets paginated", tg["total"] > 6 and len(tg["rows"]) == 6 and tg["pages"] > 1
          and [r["uid"] for r in tg["rows"]] != [r["uid"] for r in tg2["rows"]],
          f"{tg['total']} targets, page {tg['page']}/{tg['pages']}")
    check("upgrade targets exclude Haaland/Mbappe and are realistic",
          not any(r["name"] in ("埃尔林·哈兰德", "基利安·姆巴佩") for r in tg["rows"])
          and all(r["realistic"] for r in tg["rows"]))
    meta_v16 = api.meta(eng)
    check("meta exposes v1.6 staff scoring + realism rules",
          abs(meta_v16["staff_scoring"]["model_weight"] - 0.75) < 1e-6
          and meta_v16["staff_scoring"]["game_weight"] == 0.25
          and meta_v16["realism_rules"]["rep_factor"] == 1.05)
    ov = api.overview(snap, {}, settings)
    # v1.7.2: per-team selection drives squad and "本队" CA changes
    _club_uid = (snap.get("managed") or {}).get("club_uid") or 612
    _teams = api.club_teams(snap, _club_uid)
    check("club exposes labelled squads (一线队 / U21 / U18 …)", len(_teams) >= 1 and _teams[0]["slot"] == 0 and _teams[0]["label"] == "一线队"
          and all(t.get("label") for t in _teams), str([(t["slot"], t["label"], t["count"]) for t in _teams]))
    _sv0 = api.squad_view(snap, _club_uid, {}, settings)
    _sv01 = api.squad_view(snap, _club_uid, {"team_slots": "0,1"}, settings)
    _loans = api._loan_out_players(snap, _club_uid)
    _loan_uids = {p["uid"] for p in _loans}
    _n_loans = len(_loans)
    _n0 = sum(1 for p in snap["players_by_club"].get(_club_uid, []) if p.get("active") and (p.get("team_slot") in (0, None)))
    _n01 = sum(1 for p in snap["players_by_club"].get(_club_uid, []) if p.get("active") and (p.get("team_slot") in (0, 1, None)))
    _exp_default = [0] + ([-1] if _n_loans else [])
    check("squad defaults to first team (+ loaned-out group when present)",
          _sv0.get("team_slots") == _exp_default and len(_sv0["rows"]) == _n0 + _n_loans
          and _sv01.get("team_slots") == [0, 1] and len(_sv01["rows"]) == _n01,
          f"default {len(_sv0['rows'])}/{_n0}+{_n_loans}, 0+1 {len(_sv01['rows'])}/{_n01}")
    if _n_loans:
        _lt = next((t for t in _sv0.get("teams") or [] if t["slot"] == -1), None)
        _loan_rows = [r for r in _sv0["rows"] if r.get("loan_out")]
        check("loaned-out group exposed as slot -1 with 外租 rows",
              bool(_lt) and _lt["label"] == "外租球员" and _lt["count"] == _n_loans and len(_loan_rows) == _n_loans
              and all(r.get("club") and r.get("loan_end") for r in _loan_rows),
              f"slot -1 count={_lt['count'] if _lt else None} rows={len(_loan_rows)}")
        _sv_no_loan = api.squad_view(snap, _club_uid, {"team_slots": "0"}, settings)
        check("unchecking loaned-out group leaves first team only",
              len(_sv_no_loan["rows"]) == _n0 and not any(r.get("loan_out") for r in _sv_no_loan["rows"]) and len(_sv_no_loan.get("teams") or []) >= 1)
        _xi = api.best_xi(snap, _club_uid, {}, settings)
        _xi_uids = {s[k]["uid"] for s in _xi["slots"] for k in ("starter", "backup", "third") if s.get(k)}
        check("loaned-out players excluded from best XI", not (_xi_uids & _loan_uids), f"overlap={len(_xi_uids & _loan_uids)}")
    _ov0 = api.overview(snap, {}, settings)
    _ov01 = api.overview(snap, {"team_slots": "0,1"}, settings)
    _ch_snap = api._changes_map(snap) or {}
    _own0 = [x["uid"] for x in (_ov0["changes"]["up_own"] + _ov0["changes"]["down_own"])]
    _own01 = [x["uid"] for x in (_ov01["changes"]["up_own"] + _ov01["changes"]["down_own"])]
    _exp_label0 = "一线队、外租球员" if _n_loans else "一线队"
    check("overview own CA changes follow selected squads",
          all((snap["players_by_uid"][u].get("team_slot") in (0, None)) or (u in _loan_uids) for u in _own0)
          and all((snap["players_by_uid"][u].get("team_slot") in (0, 1, None)) for u in _own01)
          and _ov0["changes"]["scope_label"] == _exp_label0 and "U21" in (_ov01["changes"]["scope_label"] or ""),
          f"{len(_own0)} -> {len(_own01)} ({_ov0['changes']['scope_label']} / {_ov01['changes']['scope_label']})")

    # v1.8: nationality, youth qualification tags, key attributes, training model
    check("nation name map bundled", NATIONS_OK and len(NATIONS_MAP) >= 250, f"{len(NATIONS_MAP)} nations")
    check("tag list includes 本国青训", "本国青训" in api.TAG_LIST)
    _tp = {"age": 18, "pa": 120, "ca": 100, "attrs": {}, "personality": {}, "features": {}, "home_grown_clubs": [], "hg_club": False, "hg_nation": True}
    _tt = scoring.compute_tags(_tp, _club_uid)
    check("youth tag: 本国青训 when nation-grown only", "本国青训" in _tt and "本队青训" not in _tt, str(_tt))
    _tp["hg_club"] = True
    _tt2 = scoring.compute_tags(_tp, _club_uid)
    check("youth tag: 本队青训 when club-grown", "本队青训" in _tt2 and "本国青训" not in _tt2, str(_tt2))
    _kp = {"best_role": "Poacher", "attrs": {"finishing": 16, "composure": 8}}
    _ka = scoring.key_attrs_for(_kp)
    _ka_map = {k["key"]: k for k in _ka}
    check("key_attrs_for marks role key attributes with target/status/gap",
          _ka_map["finishing"]["status"] == "hit" and _ka_map["composure"]["status"] == "near"
          and _ka_map["composure"]["gap"] == 2.0 and all("label" in k and "target" in k for k in _ka), str([(k["key"], k["status"], k["gap"]) for k in _ka]))
    _pr = api.player_row(snap["players"][0], snap, settings.get("default_preset", "balanced"), "abs", _club_uid, None, None)
    check("player_row exposes nation / youth / loan fields", all(k in _pr for k in ("nation", "second_nations", "hg", "hg_nation", "loan_out", "loan_in", "loan_end")), str({k: _pr.get(k) for k in ("nation", "hg", "hg_nation", "loan_out")}))
    _pd = api.player_detail(snap, _pr["uid"], settings, {})
    check("player_detail returns key attributes list", isinstance(_pd.get("key_attrs"), list) and len(_pd.get("key_attrs") or []) >= 1 and "role_label" in _pd,
          f"{len(_pd.get('key_attrs') or [])} keys, role={_pd.get('role_label')}")
    from app import training as training_mod
    _young = {
        "uid": 900001, "display_name": "测试新星", "age": 19, "ca": 100, "pa": 160, "best_role": "Poacher",
        "pos_group": "ATT", "best_pos": "ST", "positions": {"ST": 18},
        "attrs": {"finishing": 10, "composure": 8, "off_the_ball": 14, "pace": 14, "acceleration": 14, "first_touch": 13,
                  "anticipation": 13, "heading": 10, "dribbling": 12, "long_shots": 11, "determination": 15, "work_rate": 15,
                  "natural_fitness": 14, "injury_proneness": 6},
        "personality": {"professionalism": 16, "ambition": 15, "pressure": 12, "loyalty": 10, "sportsmanship": 10, "temperament": 10, "controversy": 5, "adaptability": 10},
        "left_foot": 8, "right_foot": 16, "condition": 97.0, "sharpness": 80.0, "injured": False, "weaker_foot_training": False,
        "season": {"overall": {"minutes": 900}},
    }
    _ev = training_mod.evaluate_player(_young, None)
    check("training model: young high-PA prospect -> 加练 + focus + weaker foot",
          _ev["intensity"]["key"] == "double" and _ev["intensity"]["save_key"] == "double" and len(_ev["focus"]) == 2
          and _ev["units"] and _ev["weaker_foot"]["recommend"] is True and _ev["score"] >= 62,
          f"score={_ev['score']} state={_ev['state']['label']} int={_ev['intensity']['label']} focus={[f['label'] for f in _ev['focus']]} wf={_ev['weaker_foot']['recommend']}")
    _old = dict(_young, uid=900002, age=33, ca=150, pa=155, condition=99.0, injured=False)
    _ev2 = training_mod.evaluate_player(_old, None)
    check("training model: veteran -> 减量 + role maintenance", _ev2["intensity"]["key"] == "half" and _ev2["focus"] == [] and "老将" in _ev2["advice"],
          f"{_ev2['intensity']['label']} advice={_ev2['advice'][:40]}")
    _inj = dict(_young, uid=900003, injured=True)
    _ev3 = training_mod.evaluate_player(_inj, None)
    check("training model: injured -> 免训恢复 (writes half intensity)", _ev3["state"]["key"] == "injured" and _ev3["intensity"]["key"] == "recover" and _ev3["intensity"]["save_key"] == "half")
    _tv = training_mod.training_view(snap, {}, settings)
    _ts = _tv["summary"]
    check("training view returns rows + summary",
          _ts["n"] == len(_tv["rows"]) and _ts["n"] > 5 and _ts["avg_score"] is not None and len(_tv["rows"][0]["focus"]) + 1 >= 1
          and all(k in _tv["rows"][0] for k in ("score", "state", "parts", "intensity", "weaker_foot", "units", "advice")),
          f"n={_ts['n']} avg={_ts['avg_score']} states={_ts['states']} int={_ts['intensity_counts']}")
    _tp_plan = training_mod.training_plan(snap, [r["uid"] for r in _tv["rows"][:3]], {}, settings, {})
    _tpi = _tp_plan.get("items") or []
    check("training plan maps rows to save values",
          len(_tpi) == 3 and all(i.get("intensity_save_key") in ("half", "normal", "double", "automatic", None) for i in _tpi)
          and all(isinstance(i.get("weaker_foot"), (bool, type(None))) for i in _tpi), str([(i["name"], i["intensity_save_key"], i["weaker_foot"]) for i in _tpi]))
    from app import savepatch as _sp
    check("savepatch intensity codes map as documented",
          _sp.INTENSITY_BYTES == {"half": 0, "normal": 1, "double": 2, "automatic": 255}
          and _sp.WEAKER_FOOT_BIT == 0x20 and callable(_sp.patch_save_copy) and callable(_sp.locate_training_blocks))
    check("overview has club & best XI", ov.get("has_club") and len(ov["best_xi"]["slots"]) == 11)
    adv = ov.get("advice") or []
    check("overview carries prioritised advice", len(adv) >= 2 and all(a.get("title") and a.get("level") in ("high", "medium", "low", "ok") for a in adv),
          str([(a.get("level"), a.get("title")) for a in adv[:3]]))
    check("advice primary item carries an action", bool(adv and adv[0].get("action") and adv[0].get("cta")))
    out_actions = {r.get("action") for r in (ov.get("out_list") or [])}
    check("out-list actions use precise wording", not any(x in out_actions for x in ("不续约", "外租", "可出售", "续约谈判")))
    xi = ov["best_xi"]["slots"]
    check("XI goalkeeper is a real GK", xi[0]["pos"] == "GK" and (xi[0]["starter"] or {}).get("pos") == "GK", str((xi[0]["starter"] or {}).get("name")))
    check("XI no duplicate starters", len({s["starter"]["uid"] for s in xi if s["starter"]}) == len([s for s in xi if s["starter"]]))

    sv = api.squad_view(snap, 612, {}, settings)
    check("squad rows > 15", len(sv["rows"]) > 15, str(len(sv["rows"])))
    check("squad club league resolved", sv["club"]["league"] != "", sv["club"]["league"])
    st = api.staff_view(snap, {"view": "my"}, settings)
    check("my staff non-empty", st["total"] > 20, str(st["total"]))
    check("staff scores have both tracks", all("game_rating" in r and "custom_score" in r for r in st["rows"][:5]))
    # v1.6 staff scoring: attribute model 75% + valid game rating 25%; 0/1 rating = unrated
    invalid_n = sum(1 for s in snap["staff"] if s.get("game_rating_valid") is False and s.get("game_rating") is not None)
    check("staff rating 0/1 treated as unrated", invalid_n > 100, str(invalid_n))
    scored = next((s for s in snap["staff"] if s.get("job") and s.get("game_rating_valid") and s.get("custom_score") is not None and s.get("game_score") is not None), None)
    if scored:
        expect = round(0.75 * scored["custom_score"] + 0.25 * scored["game_score"], 1)
        check("staff total = 75% model + 25% game", abs(scored["staff_score"] - expect) <= 0.11, f"{scored['staff_score']} vs {expect}")
    unrated = next((s for s in snap["staff"] if s.get("job") and s.get("game_rating_valid") is False and s.get("custom_score") is not None), None)
    if unrated:
        check("unrated staff score uses attribute model only", abs(unrated["staff_score"] - unrated["custom_score"]) <= 0.11,
              f"{unrated['display_name']} rating={unrated['game_rating']} custom={unrated['custom_score']} total={unrated['staff_score']}")
    hire = api.staff_view(snap, {"view": "hire", "job": "assistant_manager", "page_size": "20"}, settings)
    board_jobs = {"chairperson", "director", "managing_director", "owner", "president"}
    check("hire view excludes board members", len(hire["rows"]) > 0 and not any(r.get("job") in board_jobs for r in hire["rows"]),
          str([r.get("job") for r in hire["rows"][:3]]))
    check("hire view defaults to realistic candidates", hire.get("realistic_only") is True and all(r["realistic"] or r["own_club"] for r in hire["rows"]))
    check("hire view excludes 70+ / likely retired free agents", all((r.get("age") or 0) <= 70 for r in hire["rows"]),
          str([(r["name"], r["age"]) for r in hire["rows"][:3]]))
    hire_all = api.staff_view(snap, {"view": "hire", "job": "assistant_manager", "realistic": "0", "page_size": "200"}, settings)
    check("all-candidates view ignores realism filter for inspection",
          len(hire_all["rows"]) > 0 and any(not r["realistic"] for r in hire_all["rows"]),
          str([(r["name"], r["age"], r["realistic"]) for r in hire_all["rows"][:3]]))
    sd = api.staff_detail(snap, hire["rows"][0]["uid"], settings, {"job": "assistant_manager"})
    sd_sc = (sd or {}).get("scoring", {})
    expect_mw = 0.75 if sd_sc.get("rating_valid") else 1.0
    check("staff detail has explainable scoring breakdown",
          sd and "explain" in sd_sc and "属性模型" in sd_sc["explain"]
          and abs(sd_sc.get("model_weight", -1) - expect_mw) < 1e-6, sd_sc.get("explain"))
    t0 = time.time()
    rep = api.staff_view(snap, {"view": "replace"}, settings)
    t1 = time.time()
    rep2 = api.staff_view(snap, {"view": "replace"}, settings)
    t2 = time.time()
    check("replace view works", len(rep["groups"]) > 0, f"{len(rep['groups'])} groups, 1st {t1-t0:.2f}s, 2nd {t2-t1:.2f}s")
    check("replace 2nd call fast", (t2 - t1) < 0.8, f"{t2-t1:.2f}s")
    check("replace candidates are realistic and not board",
          rep.get("realistic_only") is True and all(c.get("realistic") for g in rep["groups"] for c in g["candidates"])
          and not any(c.get("job") in board_jobs for g in rep["groups"] for c in g["candidates"])
          and all((c.get("age") or 0) <= 70 for g in rep["groups"] for c in g["candidates"]))
    ch = api.changes_view(snap)
    check("changes view shape", "available" in ch)
    lg = api.leagues_list(snap)
    check("leagues list has 英超", any(x["short"] == "英超联赛" for x in lg["leagues"]))
    lid = next((x["id"] for x in lg["leagues"] if x["short"] == "英超联赛"), lg["leagues"][0]["id"])
    ld = api.league_detail(snap, lid, {}, settings)
    check("league detail table has 20 clubs", ld and len(ld["table"]) == 20, str(len(ld["table"]) if ld else 0))
    comp = api.compare_players(snap, [q["rows"][0]["uid"], q["rows"][1]["uid"]], settings, {})
    check("compare returns 2 players", len(comp["players"]) == 2)

    # ---------------- v1.9 floating ball overlay (offline logic checks)
    from app import ball as ball_mod, overlay
    from app.paths import BALL_ICON_FILE, OVERLAY_FILE, STATIC_DIR

    check("ball icon asset bundled", BALL_ICON_FILE.is_file())
    imgs = ball_mod.BallImages(BALL_ICON_FILE)
    check("ball bitmaps cover 5 DPI steps x 2 states", len(imgs.bitmaps) == 10 and imgs.sizes == [88, 110, 132, 154, 176], str(imgs.sizes))
    check("ball picks nearest DPI bitmap", imgs.pick(1.0) == 88 and imgs.pick(1.25) == 110 and imgs.pick(1.5) == 132 and imgs.pick(1.75) == 154 and imgs.pick(2.0) == 176)
    raw0 = imgs.get(0, 88)
    a_center = raw0[(44 * 88 + 44) * 4 + 3]
    a_corner = raw0[3]
    check("ball bitmap opaque centre & transparent corner (premultiplied BGRA)", len(raw0) == 88 * 88 * 4 and a_center == 255 and a_corner == 0, f"center={a_center} corner={a_corner}")
    bx, by = ball_mod.clamp_pos(99999, -50, 110)
    vx0, vy0, vx1, vy1 = ball_mod.virtual_screen()
    check("ball position clamped to screen", vx0 <= bx <= vx1 - 110 and vy0 <= by <= vy1 - 110, f"{(bx, by)}")
    dx, dy = ball_mod.default_pos(110)
    check("ball default position inside screen", dx >= vx0 and dy >= vy0 and dx <= vx1 - 110 and dy <= vy1 - 110, f"{(dx, dy)}")
    check("ball supported on Windows", ball_mod.supported() is True)
    oi = overlay.info()
    check("overlay info disabled by default (headless)", oi.get("enabled") is False and "collapsed" in oi)
    check("overlay state file lives in data dir", str(OVERLAY_FILE).replace("\\", "/").endswith("overlay.json"))
    check("overlay collapse/expand graceful when disabled", overlay.collapse().get("ok") is False and overlay.expand().get("ok") is False)
    js_src = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    check("front-end collapse button wired to overlay + API", "btn-collapse" in js_src and "/desktop/collapse" in js_src and "st.overlay" in js_src)
    _age_cell = next((ln for ln in js_src.splitlines() if 'cols.includes("age")' in ln and "<td" in ln), "")
    _ca_cell = next((ln for ln in js_src.splitlines() if 'cols.includes("ca")' in ln and "<td" in ln), "")
    check("player table: CA delta sits in CA cell, age shows plain age",
          bool(_age_cell) and "deltaSpan" not in _age_cell and "dca" not in _age_cell
          and bool(_ca_cell) and "deltaSpan(r.dca)" in _ca_cell,
          f"age={'dca' in _age_cell} ca_delta={'deltaSpan(r.dca)' in _ca_cell}")
    srv_src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    check("server exposes desktop collapse/expand endpoints", "/api/desktop/collapse" in srv_src and "/api/desktop/expand" in srv_src)
    run_src = (ROOT / "run.py").read_text(encoding="utf-8")
    check("launcher starts overlay (floating ball) mode", "start_overlay" in run_src and "/api/desktop/expand" in run_src)

    # ---------------- v1.10 training plan center (community scheme + .fmf pack)
    from app import training_plan as tp, fmf_pack, training_catalog

    cat = training_catalog.load()
    if not cat.get("sessions"):
        skip("training catalog checks", "未找到 config/training_catalog.json：先运行 python tools/build_training_catalog.py <training.fmf> 生成（见 README「首次使用前准备」）")
        return
    check("training catalog bundled: 59 sessions / 59 codes", len(cat["sessions"]) == 59 and len(cat["by_code"]) == 59)
    check("catalog codes map key sessions", training_catalog.session_zh(303) == "体能" and training_catalog.session_zh(201) == "进攻球感训练"
          and training_catalog.session_zh(204) == "进攻 - 均衡" and training_catalog.session_zh(500) == "比赛")
    vs = tp.variants()
    check("7 weekly templates (周六/周三/双赛/无比赛/减量/季前/青训)",
          [v["key"] for v in vs] == ["match_sat", "match_wed", "match_wed_sat", "no_match", "reduced", "preseason", "youth"],
          [v["key"] for v in vs])
    m_sat = next(v for v in vs if v["key"] == "match_sat")
    check("周六比赛周: 9 sessions, match on Saturday, full rest after match & midweek",
          m_sat["session_count"] == 9 and m_sat["days"][5]["match_day"] and m_sat["days"][6]["rest_day"] and m_sat["days"][2]["rest_day"],
          (m_sat["session_count"], m_sat["train_days"]))
    m_dbl = next(v for v in vs if v["key"] == "match_wed_sat")
    check("一周双赛周: 4 core sessions, 2 match days",
          m_dbl["session_count"] == 4 and sum(1 for d in m_dbl["days"] if d["match_day"]) == 2)
    youth = next(v for v in vs if v["key"] == "youth")
    check("青训周: 轻度体能 + 体能 + 进攻-均衡",
          sorted({s["zh"] for d in youth["days"] for s in d["sessions"] if not s["rest"] and not s["match"]}) == sorted(["轻度体能训练", "体能", "进攻 - 均衡"]))
    check("intensity bands: 3 no-work + 2 double",
          [b["setting"] for b in tp.INTENSITY_BANDS] == ["no_work", "no_work", "no_work", "double", "double"])
    check("individual focus rule: 速度 / 门将扑救 / high pace -> 对抗",
          tp._focus_for({"pos_group": "DEF", "attrs": {"pace": 14, "acceleration": 15}})["label"] == "速度"
          and tp._focus_for({"pos_group": "GK", "attrs": {}})["label"] == "门将扑救"
          and tp._focus_for({"pos_group": "DEF", "attrs": {"pace": 18, "acceleration": 18, "strength": 10, "jumping_reach": 10}})["label"] == "对抗")
    _fmf = fmf_pack.build_fmf(tp.VARIANT_DEFS[0]["days"], "t")
    _pf = fmf_pack.parse_fmf(_fmf)
    check("fmf archive round-trip (header + directory + tsc week)",
          _fmf[:9] == b"\x02\x01fmf.\x08\x00\x00" and _pf["week"] == [list(d) for d in tp.VARIANT_DEFS[0]["days"]] and len(_fmf) > 100)
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _td:
        _exp = tp.export_pack(snap, out_dir=_td)
        _okw = bool(_exp["ok"]) and len(_exp["files"]) == 7
        for f in _exp["files"]:
            defn = next(v for v in tp.VARIANT_DEFS if v["key"] == f["key"])
            parsed = fmf_pack.parse_fmf(Path(f["path"]).read_bytes())
            if parsed["week"] != [list(d) for d in defn["days"]]:
                _okw = False
        check("training pack export writes 7 verified .fmf files", _okw, f"{len(_exp['files'])} files, {_exp['errors']}")
        check("export filenames carry FM超级助手 prefix", all(f["name"].startswith("FM超级助手_") for f in _exp["files"]))
    _fake_snap = {"game_date": "2030-09-03", "fixtures": [
        {"date": "2030-09-04", "home": True, "opponent": "A", "competition": "英超联赛"},
        {"date": "2030-09-07", "home": False, "opponent": "B", "competition": "英超联赛"},
        {"date": "2030-09-11", "home": True, "opponent": "C", "competition": "联赛杯"},
        {"date": "2030-09-21", "home": True, "opponent": "D", "competition": "英超联赛"},
    ]}
    _sw = tp.suggest_weeks(_fake_snap, 3)["weeks"]
    check("fixture-aware week suggestion: 双赛 / 周三单赛 / 周六单赛",
          [_w["variant"] for _w in _sw] == ["match_wed_sat", "match_wed", "match_sat"], [_w["variant"] for _w in _sw])
    _pv = tp.plan_view(snap, {}, settings)
    check("training plan view shape (scheme/variants/weeks/intensity/individual)",
          bool(_pv["scheme"]["name"]) and len(_pv["variants"]) == 7 and len(_pv["intensity"]["bands"]) == 5 and len(_pv["individual"]["rows"]) > 20,
          f"ind={len(_pv['individual']['rows'])}")
    _ir = _pv["individual"]["rows"]
    check("individual rows carry real pace/acceleration attributes and 自动 intensity",
          any(r["pace"] is not None for r in _ir) and all(r["intensity"] == "自动" for r in _ir))
    srv_src2 = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    check("server exposes training plan + export-pack, save-copy endpoint retired",
          "/api/training/plan" in srv_src2 and "/api/training/export-pack" in srv_src2 and "/api/training/apply" in srv_src2
          and "savepatch.patch_save_copy" not in srv_src2)
    js_src2 = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    check("training page rebuilt as plan center without save-copy actions",
          "训练计划中心" in js_src2 and "/training/export-pack" in js_src2 and "/training/apply" not in js_src2 and "#tr-apply" not in js_src2)

    # ---------------- v1.11 live training calendar (running FM27 memory)
    from app import game_live as gl

    check("live bridge: session code set + write-allowed set",
          gl.known_code(0) and gl.known_code(500) and gl.known_code(600) and not gl.known_code(999)
          and 303 in gl._WRITE_ALLOWED and 700 not in gl._WRITE_ALLOWED
          and 500 not in gl._WRITE_ALLOWED and 402 not in gl._WRITE_ALLOWED and 600 not in gl._WRITE_ALLOWED)
    check("live bridge: variant suggestion from match days",
          gl.suggest_variant([[0, 1, 2], [4, 5, 6], [300, 500, 300], [300, 300, 300], [4, 5, 6], [402, 500, 402], [300, 300, 300]]) == "match_wed_sat"
          and gl.suggest_variant([[0, 1, 2], [4, 5, 6], [300, 500, 300], [300, 300, 300], [4, 5, 6], [3, 7, 200], [300, 300, 300]]) == "match_wed"
          and gl.suggest_variant([[0, 1, 2], [4, 5, 6], [300, 300, 300], [300, 300, 300], [4, 5, 6], [300, 500, 300], [300, 300, 300]]) == "match_sat"
          and gl.suggest_variant([[0, 1, 2], [4, 5, 6], [300, 300, 300], [300, 300, 300], [4, 5, 6], [3, 7, 200], [300, 300, 300]]) == "no_match"
          and gl.suggest_variant([[0, 1, 2]] * 7, kind=10) == "youth")
    # fake week: Monday = doy 100 of 2031; today = doy 101 => Monday is past, Tue..Sun future
    _w = [[300, 300, 300], [300, 500, 300], [402, 500, 402], [300, 300, 300], [600, 300, 300], [300, 300, 300], [300, 300, 300]]
    _t = [[303, 201, 1], [303, 201, 1], [303, 201, 1], [303, 201, 1], [303, 201, 1], [303, 201, 1], [303, 201, 1]]
    _pl = gl.compute_plan(2031, 100, _w, _t, (2031, 100))
    _act = [x["action"] for x in _pl["days"]]
    check("compute_plan protects past/match/locked days and only writes future training days",
          _act == ["keep_past", "keep_match", "keep_match", "change", "keep_locked", "change", "change"]
          and _pl["changed_days"] == 3 and _pl["changed_slots"] == 9 and _pl["will_write"],
          str(_act))
    _pl2 = gl.compute_plan(2031, 100, _w, _w, (2031, 100))
    check("compute_plan reports no change when the week already matches", _pl2["changed_days"] == 0 and not _pl2["will_write"])
    _pl3 = gl.compute_plan(2031, 100, [[300, 300, 300]] * 7, [[500, 300, 300]] + [[300, 300, 300]] * 6, (2031, 99))
    check("compute_plan refuses to write match/locked codes into training slots", _pl3["days"][0]["action"] == "invalid" and not _pl3["will_write"])
    _pl4 = gl.compute_plan(2031, 100, [[300, 300, 300]] * 7, [[303, 201, 1]] * 7, (2031, 99))
    check("compute_plan keeps unknown legacy codes untouched", gl.compute_plan(2031, 100, [[999, 300, 300]] + [[300, 300, 300]] * 6, [[303, 201, 1]] * 7, (2031, 99))["days"][0]["action"] == "keep_unknown"
          and _pl4["changed_days"] == 7 and _pl4["days"][3]["old_zh"][0] == "休息")
    srv_src3 = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    check("server exposes live training endpoints",
          all(x in srv_src3 for x in ("/api/training/live", "/api/training/live/preview", "/api/training/live/apply", "/api/training/live/undo"))
          and "game_live.live_view" in srv_src3 and "game_live.apply_week" in srv_src3 and "game_live.undo_last" in srv_src3)
    js_src3 = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    check("training page has live FM27 section wired to endpoints (preview / two-step apply / undo)",
          "实时写入运行中的 FM27" in js_src3 and "/training/live" in js_src3 and "/training/live/preview" in js_src3
          and "/training/live/apply" in js_src3 and "/training/live/undo" in js_src3 and "data-live-apply-confirm" in js_src3
          and "trLiveInnerHtml" in js_src3)
    gl_src = (ROOT / "app" / "game_live.py").read_text(encoding="utf-8")
    check("live bridge keeps safety rails in code (backup, undo log, write checked, future-only)",
          "backup_save" in gl_src and "live_undo.json" in gl_src and "write_checked" in gl_src and "live_backups" in gl_src
          and "已过或今天，不修改" in gl_src and "比赛/出行日，由游戏决定" in gl_src)


def http() -> None:
    print("== http checks ==")
    import urllib.error
    import urllib.request

    rt_path = ROOT / "data" / "runtime.json"
    if not rt_path.exists():
        skip("runtime.json exists (server running)", "先启动服务（python run.py --no-browser），再运行 selfcheck --http")
        return
    check("runtime.json exists (server running)", True)
    rt = json.loads(rt_path.read_text(encoding="utf-8"))
    base = f"http://127.0.0.1:{rt['port']}"

    def get(path, token=True, raw=False):
        h = {"X-Scout-Token": rt["token"]} if token else {}
        r = urllib.request.Request(base + path, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                b = resp.read()
                return resp.status, (b if raw else json.loads(b.decode("utf-8")))
        except urllib.error.HTTPError as e:
            return e.code, None

    s, html = get("/", token=False, raw=True)
    check("GET / serves injected index", s == 200 and b"__TOKEN_VALUE__" not in html and b"window.__SCOUT_TOKEN__" in html)
    check("API rejects missing token", get("/api/status", token=False)[0] == 401)
    s, st = get("/api/status")
    check("GET /api/status ok", s == 200 and st.get("has_data") is True)
    for path in ("/api/meta", "/api/overview", "/api/squad", "/api/bestxi", "/api/players?page_size=5", "/api/staff?view=my",
                 "/api/staff?view=hire&job=coach&page_size=5", "/api/staff?view=replace", "/api/targets?page=1&page_size=6",
                 "/api/players?realistic=1&page_size=5", "/api/players?affordable=1&page_size=5",
                 "/api/leagues", "/api/changes", "/api/watchlist", "/api/search?q=a"):
        s, _ = get(path)
        check(f"GET {path}", s == 200, str(s))
    s, html = get("/ranking", token=False, raw=True)
    check("GET /ranking", s == 200 and len(html) > 300)
    s, html = get("/assistant", token=False, raw=True)
    check("standalone /assistant page removed", s == 404, str(s))
    s, _ = get("/static/super_assistant.js", token=False, raw=True)
    check("GET /static/super_assistant.js", s == 200)
    s, _ = get("/static/super_assistant.css", token=False, raw=True)
    check("GET /static/super_assistant.css", s == 200)
    s, html = get("/", token=False, raw=True)
    check("index loads 球探 module + FM超级助手 title", b"super_assistant.js" in html and b"super_assistant.css" in html and "FM超级助手".encode() in html)
    s, st = get("/api/desktop/state")
    check("GET /api/desktop/state", s == 200 and "available" in st and "assistant_open" not in st)
    s, _ = get("/api/desktop/topmost", token=True, raw=False)
    check("desktop topmost endpoint removed", s in (404, 401), str(s))
    s, _ = get("/favicon.ico", token=False, raw=True)
    check("GET /favicon.ico", s == 200)
    s, _ = get("/static/logo.png", token=False, raw=True)
    check("GET /static/logo.png", s == 200)
    check("API image rejects missing token", get("/api/img/club/612", token=False)[0] == 401)
    s, body = get("/api/img/club/612", raw=True)
    check("GET /api/img/club/612 (graphics optional)", s in (200, 404) and (s != 200 or body[:4] == b"\x89PNG"), str(s))


if __name__ == "__main__":
    offline()
    if "--http" in sys.argv:
        http()
    print(f"\nRESULT: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    raise SystemExit(0 if FAIL == 0 else 1)
