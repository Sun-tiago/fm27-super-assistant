"""National-team support for managers who also run a national side.

fmsave's public API only exposes the club run by the first human manager: `managed_clubs()`
and `staff_candidates().appointments` drop any appointment whose team id is not in the club
index, and `tactics()` only returns blocks for the managed club's teams. FM stores a national
team appointment as an extra contract record on the human manager whose team id resolves to
no club, while its squad pool and tactics live in a team block of the tactics section that
fmsave's club walk deliberately skips.

This module reads those two pieces through the vendored fmsave internals, so the snapshot can
offer a switchable national team alongside the club.
"""
from __future__ import annotations

import json
import struct
from collections import Counter
from pathlib import Path

# synthetic club uid for national teams: above any real club uid (currently < 5M)
NAT_ID_BASE = 900_000_000

_nations_cache: dict | None = None


def nation_zh(database_id) -> str | None:
    """Chinese country name for an FM nation database id (from bundled data/nations.json)."""
    global _nations_cache
    if _nations_cache is None:
        try:
            from .paths import BUNDLE_DIR
            p = BUNDLE_DIR / "data" / "nations.json"
            _nations_cache = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            _nations_cache = {}
    try:
        return _nations_cache.get(str(int(database_id)))
    except Exception:
        return None


def manager_national_appointments(s) -> list[dict]:
    """Unresolved MANAGER contract/role records on the save's first human manager.

    Returns a list of dicts: team_id, job, wage, contract_start, contract_end, has_contract.
    Club appointments are excluded here because `managed_clubs()` already covers them.
    """
    info = s.info
    if getattr(info, "game", "") != "FM27":
        return []
    try:
        from fmsave.readers._common import GAME_DB_SECTION, HUMANS_SECTION
        from fmsave.readers.managed import first_human
        from fmsave.readers.staff import (
            find_staff_layouts, locate_human_header, _job_code, _SELECTOR_TEAM,
        )
        from fmsave.readers.contracts import (
            build_contract_decoder, CHAIN_RECORD_HAS_TERMS, CHAIN_RECORD_START,
            CHAIN_RECORD_END, CHAIN_RECORD_WAGE, CHAIN_RECORD_TEAM_ID,
        )
        from fmsave.models.staff import StaffJob
    except Exception:
        return []

    ctx = s._context
    try:
        s.clubs()
    except Exception:
        pass
    layouts = find_staff_layouts(info.section_schemas, info.build)
    sl, cl = layouts.staff, layouts.contracts

    with ctx.section(HUMANS_SECTION) as humans:
        human = first_human(humans, layouts.humans, info.file_name)
    if not human or human[1] is None:
        return []
    selector = human[1]

    out: list[dict] = []
    with ctx.section(GAME_DB_SECTION) as game_db:
        header = locate_human_header(game_db, selector, sl, require_unique=True)
        if header is None:
            return []
        try:
            decoder = build_contract_decoder(cl, ctx.club_index(), info.game_date, info.file_name)
        except Exception:
            return []
        tag = cl.tag
        needle = struct.pack("<I", selector)
        role_offset = sl.no_contract_selector_offset
        job_offset = sl.job_offset
        offer_offset = sl.offer_marker_offset
        manager_code = int(StaffJob.MANAGER)
        at = game_db.find(tag, header)
        while at != -1:
            selector_at = at + cl.selector_offset
            role_selector_at = at + (role_offset or 0)
            team_id = None
            job_code = None
            has_terms = False
            start = end = wage = None
            if (
                role_offset is not None
                and job_offset is not None
                and game_db.startswith(needle, role_selector_at)
                and game_db.startswith(sl.no_contract_lead, role_selector_at - len(sl.no_contract_lead))
            ):
                _, team_id = _SELECTOR_TEAM.unpack_from(game_db, role_selector_at)
                job_code = _job_code(game_db, role_selector_at, sl)
            elif (
                game_db.startswith(needle, selector_at)
                and at + cl.wage_offset + 4 <= len(game_db)
                and (offer_offset is None or not game_db.startswith(tag, selector_at + offer_offset))
            ):
                floor = max(header, at - sl.contract_header_search_bytes)
                try:
                    rec = decoder.decode_chain_record(game_db[floor:at + cl.wage_offset + 4], at - floor)
                except Exception:
                    rec = None
                if rec is not None and rec[CHAIN_RECORD_HAS_TERMS]:
                    team_id = rec[CHAIN_RECORD_TEAM_ID]
                    job_code = _job_code(game_db, selector_at, sl)
                    has_terms = True
                    start, end, wage = rec[CHAIN_RECORD_START], rec[CHAIN_RECORD_END], rec[CHAIN_RECORD_WAGE]
            if team_id is not None and job_code == manager_code:
                c_uid, _c_name = decoder.club_by_team_id.get(team_id, (None, None))
                if c_uid is None and all(x["team_id"] != int(team_id) for x in out):
                    out.append({
                        "team_id": int(team_id),
                        "job": job_code,
                        "wage": wage,
                        "has_contract": has_terms,
                        "contract_start": None if start is None else start.isoformat(),
                        "contract_end": None if end is None else end.isoformat(),
                    })
            at = game_db.find(tag, at + len(tag))
    return out


def extract_team_data(s, team_id: int, managed_uid: int | None) -> dict | None:
    """Read a manager's national-team block: squad/pool player uids and raw fmsave tactics."""
    info = s.info
    ctx = s._context
    try:
        from fmsave.readers._common import TACTICS_SECTION
        from fmsave.readers.tactics import find_tactics_layout, walk_tactic_blocks, build_tactic_tables
    except Exception:
        return None
    try:
        layout = find_tactics_layout(info.section_schemas.get(TACTICS_SECTION), info.build)
        with ctx.section(TACTICS_SECTION) as sec:
            blocks, counts = walk_tactic_blocks(sec, [int(team_id)], layout, info.file_name)
        if not blocks:
            return None
        block = blocks[0]
    except Exception:
        return None
    try:
        s.clubs()
        players = s.players()
        pr = ctx.player_records()
    except Exception:
        return None
    pos_map = pr.position_by_pindex
    uids = pr.uids

    def sel_uid(sel):
        if sel is None or sel == 0xFFFFFFFF:
            return None
        rp = pos_map.get(sel - 1)
        return None if rp is None else int(uids[rp])

    picks: list[int] = []
    for sel in block.selection_slots:
        u = sel_uid(sel)
        if u is not None and u not in picks:
            picks.append(u)
    pool: list[int] = []
    for sel in block.selectors:
        u = sel_uid(sel)
        if u is not None and u not in pool:
            pool.append(u)
    tactical_rows = []
    try:
        trows, _sp, _stats = build_tactic_tables(
            [block], ctx.club_index(), pr, players, managed_uid or 0, None, None, counts
        )
        tactical_rows = list(trows)
    except Exception:
        tactical_rows = []
    return {
        "team_id": int(team_id),
        "pool_uids": pool,
        "squad_uids": picks or pool,
        "called_up": bool(picks),
        "tactics_raw": tactical_rows,
    }


def infer_nation(s, player_uids: list[int], players_by_uid: dict) -> tuple[int | None, str | None]:
    """Majority nationality of the squad -> (save nation_id, Chinese country name)."""
    counts = Counter(players_by_uid[u].get("nation_id") for u in player_uids if u in players_by_uid)
    counts.pop(None, None)
    if not counts:
        return None, None
    nation_id = counts.most_common(1)[0][0]
    dbid = None
    try:
        for n in s.nations():
            if n.nation_id == nation_id:
                dbid = n.database_id
                break
    except Exception:
        pass
    return nation_id, nation_zh(dbid) if dbid is not None else None


def estimate_level(s, team_id: int, comp_names_fn) -> str:
    """Guess the side's level label from its competitions (国奥队 / U23 / U21 ...)."""
    try:
        comps = {c.id: c for c in s.competitions()}
        hits: list[str] = []
        for f in s.fixtures():
            if f.home_team_id != team_id and f.away_team_id != team_id:
                continue
            c = comps.get(f.competition_id)
            if c is not None and getattr(c, "database_id", None):
                nm = comp_names_fn(c.database_id)
                if nm:
                    hits.append(nm)
        joined = " ".join(hits)
        if "奥运" in joined or "奥林匹克" in joined:
            return "国奥队"
        for token, label in (("23岁", "U23"), ("21岁", "U21"), ("20岁", "U20"), ("19岁", "U19"), ("17岁", "U17")):
            if token in joined or label in joined:
                return label
    except Exception:
        pass
    return "国家队"
