# -*- coding: utf-8 -*-
"""Live access to the running FM27 game (Windows only).

Reads the game's training calendar for the human manager's team straight from the fm.exe
process memory and can write future weeks of that calendar (same scope as the open-source
FM27 Trainer: 7 days x 3 session slots per week). Every write:
  * only touches days AFTER the current in-game date,
  * never touches match / travel days (500 / 402), locked slots (600) or unknown codes,
  * re-checks the week's current content first (abort if the game changed it),
  * verifies after writing and records an undo entry,
  * backs up the save file first (the on-disk .fm, when a save path is configured).
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import struct
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from .paths import DATA_DIR
from . import training_plan as tp
from . import training_catalog as tcat

_IS_WIN = os.name == "nt"

# ------------------------------------------------------------------ Win32 constants
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
STILL_ACTIVE = 259
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
LIST_MODULES_ALL = 0x03

# Training manager layout (measured on FM27 Windows; see research notes)
TB_WEEKS = 0x28
WEEK_DATE = 0x0C
WEEK_DAYS = 0x10

# Windows layout of staff / contract / team / club / finance objects
STAFF_CONTRACT = 0x1A8
STAFF_IDENTITY = 0x100
HUMAN_SHIFT = 0x340
CONTRACT_OWNER = 0x08
CONTRACT_TEAM = 0x10
TEAM_CLUB = 0x30
TEAM_PLAYERS = 0x38
CLUB_UID = 0x0C
CLUB_FINANCE = 0x150
CLUB_TEAMS = 0x18
TEAM_KIND = 0x28
TEAM_AGE_LIMIT = 0x2C
FIN_TRANSFER = 0x7C4
FIN_TOTAL_WAGE = 0x808
FIN_WAGE = 0x814
FIN_TICKET = 0x864
FIN_CORPORATE = (0x8A9, 0x8AD)

# Known builds: (PE id or None, label, date RVA, staff pair RVA, clubs pair RVA)
PROFILES = [
    ("PE-6B1BD38E-188FF000", "Steam 27.2.1 (27314995 系列)", 0x5884560, 0x58D9710, 0x58D9880),
    ("PE-6B132166-17FCC000", "Steam 27.2.0 (27154886)", 0x5883560, 0x58D8710, 0x58D8880),
    ("PE-6AFF57A2-1849A000", "Steam 27.1.1 (26797085)", 0x58268E0, 0x587B900, 0x587BA70),
    ("PE-6AF5C68F-18878000", "Steam (26620374)", 0x58268E0, 0x587B900, 0x587BA70),
    ("PE-6AF38E5C-185FA000", "Steam (26577676)", 0x57CA3B8, 0x5820858, 0x58209C8),
    ("PE-6AE8B5A4-17CB9000", "Steam (26385295)", 0x57CA3B8, 0x5820858, 0x58209C8),
    ("PE-6AE565AF-1821C000", "Steam (26340721)", 0x56AF378, 0x5705818, 0x5705988),
    (None, "Steam 27.2.1 (27314995)", 0x5884560, 0x58D9710, 0x58D9880),
    (None, "Steam 27.2.0 (27154886)", 0x5883560, 0x58D8710, 0x58D8880),
    (None, "Steam 27.1.1 (26797085)", 0x58268E0, 0x587B900, 0x587BA70),
    (None, "Steam (26577676)", 0x57CA3B8, 0x5820858, 0x58209C8),
    (None, "Steam (26340721)", 0x56AF378, 0x5705818, 0x5705988),
]

# Team kind byte -> label (0 first team, 10 U21, 12 U18 measured; others fallback)
TEAM_KIND_ZH = {0: "一线队", 10: "U21", 12: "U18", 22: "梯队 4"}

# Session codes accepted when writing (club trainings; same range the reference trainer allows,
# extended to the FM27 footballing-development sessions present in our catalog)
_WRITE_ALLOWED = set(range(0, 8)) | set(range(100, 109)) | set(range(200, 229)) | set(range(300, 305)) | set(range(400, 402))


class LiveError(Exception):
    """User-facing error from the live bridge."""


# ------------------------------------------------------------------ Win32 bindings
if _IS_WIN:
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _psapi = ctypes.WinDLL("psapi", use_last_error=True)

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.wintypes.DWORD), ("cntUsage", ctypes.wintypes.DWORD),
            ("th32ProcessID", ctypes.wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", ctypes.wintypes.DWORD), ("cntThreads", ctypes.wintypes.DWORD),
            ("th32ParentProcessID", ctypes.wintypes.DWORD), ("pcPriClassBase", ctypes.wintypes.LONG),
            ("dwFlags", ctypes.wintypes.DWORD), ("szExeFile", ctypes.wintypes.WCHAR * 260),
        ]

    class _MODULEINFO(ctypes.Structure):
        _fields_ = [("lpBaseOfDll", ctypes.c_void_p), ("SizeOfImage", ctypes.wintypes.DWORD),
                    ("EntryPoint", ctypes.c_void_p)]

    class _MBI(ctypes.Structure):
        _fields_ = [
            ("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
            ("AllocationProtect", ctypes.wintypes.DWORD), ("PartitionId", ctypes.wintypes.WORD),
            ("RegionSize", ctypes.c_size_t), ("State", ctypes.wintypes.DWORD),
            ("Protect", ctypes.wintypes.DWORD), ("Type", ctypes.wintypes.DWORD),
            ("_pad", ctypes.wintypes.DWORD),
        ]

    _k32.CreateToolhelp32Snapshot.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = ctypes.wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = ctypes.wintypes.BOOL
    _k32.Process32NextW.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32NextW.restype = ctypes.wintypes.BOOL
    _k32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
    _k32.OpenProcess.restype = ctypes.wintypes.HANDLE
    _k32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    _k32.CloseHandle.restype = ctypes.wintypes.BOOL
    _k32.ReadProcessMemory.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    _k32.ReadProcessMemory.restype = ctypes.wintypes.BOOL
    _k32.WriteProcessMemory.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    _k32.WriteProcessMemory.restype = ctypes.wintypes.BOOL
    _k32.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
    _k32.GetExitCodeProcess.restype = ctypes.wintypes.BOOL
    _k32.VirtualQueryEx.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t]
    _k32.VirtualQueryEx.restype = ctypes.c_size_t
    _psapi.EnumProcessModulesEx.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p),
                                            ctypes.wintypes.DWORD, ctypes.POINTER(ctypes.wintypes.DWORD),
                                            ctypes.wintypes.DWORD]
    _psapi.EnumProcessModulesEx.restype = ctypes.wintypes.BOOL
    _psapi.GetModuleFileNameExW.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p, ctypes.wintypes.LPWSTR,
                                            ctypes.wintypes.DWORD]
    _psapi.GetModuleFileNameExW.restype = ctypes.wintypes.DWORD
    _psapi.GetModuleInformation.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p,
                                            ctypes.POINTER(_MODULEINFO), ctypes.wintypes.DWORD]
    _psapi.GetModuleInformation.restype = ctypes.wintypes.BOOL


def supported() -> bool:
    return _IS_WIN


def _find_fm_pid() -> int | None:
    if not _IS_WIN:
        return None
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return None
    try:
        ent = _PROCESSENTRY32W()
        ent.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _k32.Process32FirstW(snap, ctypes.byref(ent)):
            return None
        while True:
            if ent.szExeFile.lower() == "fm.exe":
                return int(ent.th32ProcessID)
            if not _k32.Process32NextW(snap, ctypes.byref(ent)):
                return None
    finally:
        _k32.CloseHandle(snap)


# ------------------------------------------------------------------ helpers
def _is_ptr(p) -> bool:
    return p is not None and 0x10000 <= p < 0x800000000000 and p % 8 == 0


def _is_leap(y: int) -> bool:
    return (y % 4 == 0 and y % 100 != 0) or y % 400 == 0


def _doy_valid(year: int, doy: int) -> bool:
    return 1900 <= year <= 2200 and 1 <= doy <= (366 if _is_leap(year) else 365)


def _doy_to_iso(year: int, doy: int) -> str:
    return (date(year, 1, 1) + timedelta(days=doy - 1)).isoformat()


def _iso_to_doy(iso: str) -> tuple[int, int] | None:
    try:
        d = date.fromisoformat(iso[:10])
    except Exception:
        return None
    return d.year, (d - date(d.year, 1, 1)).days + 1


def _plus_days(year: int, doy: int, n: int) -> tuple[int, int]:
    d = date(year, 1, 1) + timedelta(days=doy - 1 + n)
    return d.year, (d - date(d.year, 1, 1)).days + 1


def known_code(c: int) -> bool:
    return (0 <= c <= 7 or 100 <= c <= 108 or 200 <= c <= 228 or 300 <= c <= 307
            or 400 <= c <= 402 or c == 500 or c == 600)


def _codes_from_days(days: list[list[int]]) -> list[int]:
    return [c for d in days for c in d]


def _week_ok_bytes(days_raw: bytes) -> bool:
    if len(days_raw) < 56:
        return False
    words = struct.unpack("<28H", days_raw[:56])
    codes = []
    for d in range(7):
        codes.extend(words[d * 4 + 1:d * 4 + 4])
    known = sum(1 for c in codes if known_code(c))
    nonzero = sum(1 for c in codes if known_code(c) and c != 0)
    return known * 3 >= len(codes) * 2 and nonzero >= 5


# ------------------------------------------------------------------ process memory access
class _Proc:
    """One attached fm.exe process with cached game_plugin image info."""

    def __init__(self, pid: int, write: bool):
        self.pid = pid
        self.write = write
        self.h = None
        self.base = 0
        self.size = 0
        self.pe_id = None
        self._open(write)

    def _open(self, write: bool) -> None:
        rights = PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
        if write:
            rights |= PROCESS_VM_WRITE | PROCESS_VM_OPERATION
        h = _k32.OpenProcess(rights, False, self.pid)
        if not h and write:
            h = _k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, self.pid)
            write = False
        if not h:
            raise LiveError("无法打开 fm.exe 进程（若游戏以管理员身份运行，请以管理员身份启动本工具）")
        self.h = h
        self.write = write
        self._load_modules()

    def _load_modules(self) -> None:
        arr = (ctypes.c_void_p * 2048)()
        need = ctypes.wintypes.DWORD(0)
        if not _psapi.EnumProcessModulesEx(self.h, arr, ctypes.sizeof(arr), ctypes.byref(need), LIST_MODULES_ALL):
            raise LiveError("无法枚举 fm.exe 模块")
        n = min(need.value // ctypes.sizeof(ctypes.c_void_p), 2048)
        gp = None
        for i in range(n):
            m = arr[i]
            nm = ctypes.create_unicode_buffer(1024)
            _psapi.GetModuleFileNameExW(self.h, ctypes.c_void_p(m), nm, 1024)
            if not nm.value.lower().endswith("game_plugin.dll"):
                continue
            mi = _MODULEINFO()
            if _psapi.GetModuleInformation(self.h, ctypes.c_void_p(m), ctypes.byref(mi), ctypes.sizeof(mi)):
                gp = (int(mi.lpBaseOfDll or 0), int(mi.SizeOfImage))
            break
        if not gp:
            raise LiveError("未找到 game_plugin.dll（游戏可能还在加载存档）")
        self.base, self.size = gp
        hdr = self.read(self.base, 0x400)
        if hdr and hdr[:2] == b"MZ":
            e = struct.unpack_from("<I", hdr, 0x3C)[0]
            if hdr[e:e + 4] == b"PE\0\0":
                stamp = struct.unpack_from("<I", hdr, e + 8)[0]
                soi = struct.unpack_from("<I", hdr, e + 24 + 56)[0]
                self.pe_id = f"PE-{stamp:08X}-{soi:X}"

    def alive(self) -> bool:
        if not self.h:
            return False
        code = ctypes.wintypes.DWORD(0)
        return bool(_k32.GetExitCodeProcess(self.h, ctypes.byref(code)) and code.value == STILL_ACTIVE)

    def close(self) -> None:
        if self.h:
            try:
                _k32.CloseHandle(self.h)
            except Exception:
                pass
        self.h = None

    def read(self, addr: int, n: int) -> bytes | None:
        if not self.h or addr <= 0 or n <= 0:
            return None
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t(0)
        ok = _k32.ReadProcessMemory(self.h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got))
        if not ok or got.value != n:
            return None
        return buf.raw

    def write_raw(self, addr: int, data: bytes) -> bool:
        if not self.h or not self.write:
            return False
        got = ctypes.c_size_t(0)
        ok = _k32.WriteProcessMemory(self.h, ctypes.c_void_p(addr), data, len(data), ctypes.byref(got))
        return bool(ok) and got.value == len(data)

    def u64(self, addr: int) -> int | None:
        b = self.read(addr, 8)
        return struct.unpack("<Q", b)[0] if b else None

    def u32(self, addr: int) -> int | None:
        b = self.read(addr, 4)
        return struct.unpack("<I", b)[0] if b else None

    def i32(self, addr: int) -> int | None:
        b = self.read(addr, 4)
        return struct.unpack("<i", b)[0] if b else None

    def u16(self, addr: int) -> int | None:
        b = self.read(addr, 2)
        return struct.unpack("<H", b)[0] if b else None

    def u8(self, addr: int) -> int | None:
        b = self.read(addr, 1)
        return b[0] if b else None

    def f32(self, addr: int) -> float | None:
        b = self.read(addr, 4)
        return struct.unpack("<f", b)[0] if b else None

    def fm_string(self, ptr: int) -> str | None:
        if not _is_ptr(ptr & ~7) or ptr == 0:
            return None
        n = self.u32(ptr)
        if not n or n > 1024:
            return None
        b = self.read(ptr + 4, n)
        if not b:
            return None
        try:
            return b.decode("utf-8")
        except Exception:
            return None

    # ---- regions & search
    def regions(self) -> list[tuple[int, int, int, int]]:
        out = []
        addr = 0x10000
        while addr < 0x800000000000:
            m = _MBI()
            r = _k32.VirtualQueryEx(self.h, ctypes.c_void_p(addr), ctypes.byref(m), ctypes.sizeof(m))
            if not r:
                break
            base = int(m.BaseAddress or 0)
            sz = int(m.RegionSize)
            if m.State == MEM_COMMIT and not (m.Protect & (PAGE_GUARD | PAGE_NOACCESS)):
                out.append((base, base + sz, m.Protect & 0xFF, m.Type))
            nxt = base + sz
            if nxt <= addr:
                break
            addr = nxt
        return out

    def heap_regions(self) -> list[tuple[int, int]]:
        img_lo, img_hi = self.base, self.base + self.size
        regs = []
        for lo, hi, prot, typ in self.regions():
            if typ != MEM_PRIVATE or prot not in (0x04, 0x08, 0x40, 0x80):
                continue
            if hi - lo > 8 << 30:
                continue
            if lo < img_hi and hi > img_lo:
                continue
            regs.append((lo, hi))
        return regs


# ------------------------------------------------------------------ runtime / session state
class _Runtime:
    def __init__(self):
        self.lock = threading.RLock()
        self.proc: _Proc | None = None
        self.statics_cache: dict | None = None
        self.chain_cache: dict | None = None
        self.locate_cache: dict[tuple[int, int], tuple[int, int]] = {}
        self.last_scan_sec = 0.0

    # ---- attach
    def ensure(self, write: bool = False) -> _Proc:
        if not _IS_WIN:
            raise LiveError("仅支持 Windows 上运行中的 FM27")
        pid = _find_fm_pid()
        if not pid:
            raise LiveError("未检测到运行中的 fm.exe，请先启动 Football Manager 27 并进入存档")
        p = self.proc
        if p and p.pid == pid and p.alive():
            if write and not p.write:
                p.close()
                self.proc = _Proc(pid, True)
                self.statics_cache = None
                self.chain_cache = None
            return self.proc
        if p:
            p.close()
        self.proc = _Proc(pid, write)
        self.statics_cache = None
        self.chain_cache = None
        return self.proc

    def _profile_for(self, p: _Proc) -> dict | None:
        profs = [x for x in PROFILES if x[0] == p.pe_id]
        profs += [x for x in PROFILES if x[0] is None]
        for pid_, label, date_rva, staff_rva, clubs_rva in profs:
            st = {"staff": p.base + staff_rva, "clubs": p.base + clubs_rva, "date": p.base + date_rva,
                  "label": label, "pe_id": p.pe_id}
            if self._statics_valid(p, st, deep=False):
                return st
        return None

    def _staff_list(self, p: _Proc, pair: int, maxn: int = 400000) -> list[int] | None:
        b = p.u64(pair)
        e = p.u64(pair + 8)
        if not _is_ptr(b) or not _is_ptr(e) or e <= b or (e - b) % 8 or (e - b) // 8 > maxn:
            return None
        n = (e - b) // 8
        data = p.read(b, n * 8)
        if data is None:
            return None
        return list(struct.unpack(f"<{n}Q", data))

    def _statics_valid(self, p: _Proc, st: dict, deep: bool) -> bool:
        staff = self._staff_list(p, st["staff"])
        if not staff:
            return False
        chain = self._find_chain_in(p, staff)
        if not chain:
            return False
        if deep:
            clubs = self._staff_list(p, st["clubs"], 400000)
            if not clubs or chain["club"] not in clubs:
                return False
        st["_chain"] = chain
        return True

    def statics(self) -> dict:
        p = self.ensure()
        if self.statics_cache and self.statics_cache.get("_pid") == p.pid and self.statics_cache.get("_base") == p.base:
            return self.statics_cache
        st = self._profile_for(p)
        if not st:
            raise LiveError(f"未知的游戏构建 {p.pe_id or '?'}：当前版本未收录该构建的内存布局")
        st = dict(st)
        st["_pid"] = p.pid
        st["_base"] = p.base
        self.statics_cache = st
        return st

    # ---- manager chain
    def _finance_ok(self, p: _Proc, f: int) -> bool:
        if not _is_ptr(f):
            return False
        ticket = p.f32(f + FIN_TICKET)
        if ticket is None or not (0.0 <= ticket <= 1000.0):
            return False
        corp = [p.u8(f + o) for o in FIN_CORPORATE]
        if not any(c is not None and 1 <= c <= 20 for c in corp):
            return False
        if p.i32(f + FIN_TRANSFER) is None:
            return False
        w = p.i32(f + FIN_WAGE)
        tw = p.i32(f + FIN_TOTAL_WAGE)
        if w is None or w < 0 or tw is None or tw < 0:
            return False
        return True

    def _check_candidate(self, p: _Proc, h: int) -> dict | None:
        if not _is_ptr(h):
            return None
        contract = p.u64(h + STAFF_CONTRACT + HUMAN_SHIFT)
        if not _is_ptr(contract):
            return None
        owner = p.u64(contract + CONTRACT_OWNER)
        if owner != h + STAFF_IDENTITY + HUMAN_SHIFT:
            return None
        team = p.u64(contract + CONTRACT_TEAM)
        if not _is_ptr(team):
            return None
        club = p.u64(team + TEAM_CLUB)
        if not _is_ptr(club):
            return None
        fin = p.u64(club + CLUB_FINANCE)
        if not _is_ptr(fin) or not self._finance_ok(p, fin):
            return None
        return {"human": h, "contract": contract, "team": team, "club": club, "finance": fin}

    def _find_chain_in(self, p: _Proc, staff: list[int]) -> dict | None:
        for cand in staff:
            c = self._check_candidate(p, cand)
            if c:
                return c
        return None

    def chain(self) -> dict:
        p = self.ensure()
        c = self.chain_cache
        if c and self._check_candidate(p, c["human"]):
            return c
        st = self.statics()
        staff = self._staff_list(p, st["staff"])
        c = self._find_chain_in(p, staff or [])
        if not c:
            raise LiveError("未找到人类主教练（请确认已载入存档并执教俱乐部）")
        c["club_uid"] = p.u32(c["club"] + CLUB_UID) or 0
        self.chain_cache = c
        return c

    def teams(self) -> tuple[dict, list[dict]]:
        """(chain, teams of the manager's club)."""
        p = self.ensure()
        c = self.chain()
        teams = []
        lst = self._ptr_list(p, c["club"] + CLUB_TEAMS, 64) or []
        for i, t in enumerate(lst):
            if p.u64(t + TEAM_CLUB) != c["club"]:
                continue
            kind = p.u8(t + TEAM_KIND)
            age = p.u8(t + TEAM_AGE_LIMIT)
            sq = self._ptr_list(p, t + TEAM_PLAYERS, 400) or []
            label = TEAM_KIND_ZH.get(kind, f"梯队 {i + 1}")
            if kind in (10, 12) and age and age < 100 and f"U{age}" not in label:
                label = f"U{age}"
            teams.append({"index": len(teams), "kind": kind if kind is not None else 0,
                          "age_limit": age if age is not None else 100,
                          "players": len(sq), "own": t == c["team"], "label": label, "_ptr": t})
        return c, teams

    def _ptr_list(self, p: _Proc, hdr: int, maxn: int) -> list[int] | None:
        b = p.u64(hdr)
        e = p.u64(hdr + 8)
        if b == 0 and e == 0:
            return []
        if not _is_ptr(b) or not _is_ptr(e) or e < b or (e - b) % 8 or (e - b) // 8 > maxn:
            return None
        n = (e - b) // 8
        if n == 0:
            return []
        data = p.read(b, n * 8)
        if data is None:
            return None
        lst = list(struct.unpack(f"<{n}Q", data))
        if not all(_is_ptr(x) for x in lst):
            return None
        return lst

    # ---- game date
    def game_date(self) -> tuple[int, int]:
        p = self.ensure()
        st = self.statics()
        raw = p.read(st["date"], 4)
        if not raw:
            raise LiveError("无法读取游戏内日期")
        w, y = struct.unpack("<HH", raw)
        doy = w & 0x1FF
        if not _doy_valid(y, doy):
            raise LiveError("游戏内日期无效（请先载入存档）")
        return y, doy

    # ---- training calendar
    def _read_week(self, p: _Proc, rec: int) -> dict | None:
        b = p.read(rec, 0x60)
        if not b:
            return None
        w0, y = struct.unpack_from("<HH", b, WEEK_DATE)
        doy = w0 & 0x1FF
        if not _doy_valid(y, doy):
            return None
        days = []
        for d in range(7):
            o = WEEK_DAYS + d * 8
            s1, s2, s3 = struct.unpack_from("<HHH", b, o + 2)
            days.append([s1, s2, s3])
        name = p.fm_string(struct.unpack_from("<Q", b, 0)[0])
        return {"addr": rec, "year": y, "doy": doy, "start": _doy_to_iso(y, doy),
                "days": days, "name": name, "raw_days": b[WEEK_DAYS:WEEK_DAYS + 56]}

    def _week_ok(self, p: _Proc, rec: int) -> bool:
        b = p.read(rec + WEEK_DATE, 0x60 - 0x0C)
        if not b or len(b) < 60:
            return False
        w0, y = struct.unpack_from("<HH", b, 0)
        doy = w0 & 0x1FF
        if not _doy_valid(y, doy) or not _is_ptr(rec):
            return False
        return _week_ok_bytes(b[4:])

    def week_list_at(self, p: _Proc, hdr: int) -> list[int] | None:
        b = p.u64(hdr)
        e = p.u64(hdr + 8)
        if not _is_ptr(b) or not _is_ptr(e) or e <= b or (e - b) % 8 or (e - b) // 8 > 2000:
            return None
        n = (e - b) // 8
        data = p.read(b, n * 8)
        if data is None:
            return None
        lst = list(struct.unpack(f"<{n}Q", data))
        if not lst or not all(_is_ptr(x) for x in lst):
            return None
        if not self._week_ok(p, lst[0]) or not self._week_ok(p, lst[-1]):
            return None
        if n >= 2:
            d0 = p.read(lst[0] + WEEK_DATE, 4)
            d1 = p.read(lst[1] + WEEK_DATE, 4)
            dl = p.read(lst[-1] + WEEK_DATE, 4)
            if not (d0 and d1 and dl):
                return None
            a = struct.unpack("<HH", d0); b2 = struct.unpack("<HH", d1); z = struct.unpack("<HH", dl)
            da = (a[1], a[0] & 0x1FF); db = (b2[1], b2[0] & 0x1FF); dz = (z[1], z[0] & 0x1FF)
            if not (da < db <= dz):
                return None
        return lst

    def _cache_file(self) -> Path:
        return DATA_DIR / "live_cal_cache.json"

    def _load_locate_cache(self) -> None:
        try:
            d = json.loads(self._cache_file().read_text(encoding="utf-8"))
            for it in d.get("items") or []:
                self.locate_cache[(int(it["pid"]), int(it["team"]))] = (int(it["block"]), int(it["delta"]))
        except Exception:
            pass

    def _save_locate_cache(self) -> None:
        try:
            items = [{"pid": k[0], "team": k[1], "block": v[0], "delta": v[1]} for k, v in self.locate_cache.items()]
            self._cache_file().write_text(json.dumps({"items": items}), encoding="utf-8")
        except Exception:
            pass

    def locate_calendar(self, team: int, force: bool = False) -> tuple[int, int]:
        p = self.ensure()
        key = (p.pid, team)
        if not force:
            if key not in self.locate_cache:
                self._load_locate_cache()
            hit = self.locate_cache.get(key)
            if hit:
                block, delta = hit
                if p.u64(block) == team and self.week_list_at(p, block + delta):
                    return block, delta
        t0 = time.time()
        found = self._scan_calendar(team)
        if not found:
            raise LiveError("未在本队找到训练日历（可能您不负责该队的训练，或游戏版本布局不同）")
        self.locate_cache[key] = found
        self._save_locate_cache()
        self.last_scan_sec = round(time.time() - t0, 1)
        return found

    def _scan_calendar(self, team: int, progress=None) -> tuple[int, int] | None:
        p = self.ensure()
        needle = struct.pack("<Q", team)
        hits: list[int] = []
        CHUNK = 8 << 20
        for lo, hi in p.heap_regions():
            a = lo
            while a < hi:
                n = min(CHUNK, hi - a)
                buf = p.read(a, n)
                if buf is not None:
                    pos = 0
                    while True:
                        i = buf.find(needle, pos)
                        if i < 0:
                            break
                        if i % 8 == 0:
                            hits.append(a + i)
                        pos = i + 1
                else:
                    # region has an unreadable page: try smaller slices
                    step = 0x20000
                    s = a
                    while s < a + n:
                        bb = p.read(s, min(step, a + n - s))
                        if bb:
                            pos = 0
                            while True:
                                i = bb.find(needle, pos)
                                if i < 0:
                                    break
                                if i % 8 == 0:
                                    hits.append(s + i)
                                pos = i + 1
                        s += step
                a += n
        # first pass: the measured offset 0x28
        fallback = None
        for a in hits:
            buf = p.read(a, 0x90)
            if not buf or len(buf) < 0x90:
                continue
            w = lambda o: struct.unpack_from("<Q", buf, o)[0]
            if not (_is_ptr(w(TB_WEEKS)) and w(TB_WEEKS + 8) > w(TB_WEEKS) and (w(TB_WEEKS + 8) - w(TB_WEEKS)) % 8 == 0):
                continue
            if self.week_list_at(p, a + TB_WEEKS):
                return a, TB_WEEKS
            if fallback is None:
                for d in range(0x08, 0x81, 8):
                    if d == TB_WEEKS:
                        continue
                    if _is_ptr(w(d)) and w(d + 8) > w(d) and (w(d + 8) - w(d)) % 8 == 0 and self.week_list_at(p, a + d):
                        fallback = (a, d)
                        break
        return fallback

    def weeks(self, team: int, force: bool = False) -> list[dict]:
        p = self.ensure()
        block, delta = self.locate_calendar(team, force=force)
        lst = self.week_list_at(p, block + delta)
        if not lst:
            raise LiveError("训练日历列表不可读")
        out = []
        for rec in lst:
            w = self._read_week(p, rec)
            if w:
                out.append(w)
        return out

    # ---- write
    def write_checked(self, addr: int, old: bytes, new: bytes) -> bool:
        p = self.ensure(write=True)
        cur = p.read(addr, len(old))
        if cur != old:
            raise LiveError("周日程内容已变化，请重新读取后再试（未写入任何内容）")
        if not p.write_raw(addr, new):
            raise LiveError("写入游戏内存失败（权限不足或被游戏保护）")
        back = p.read(addr, len(new))
        if back != new:
            raise LiveError("写入后校验失败，请撤销或重试")
        return True


_RT = _Runtime()


def _rt() -> _Runtime:
    return _RT


# ------------------------------------------------------------------ public helpers
def _public_team(t: dict) -> dict:
    return {k: v for k, v in t.items() if not k.startswith("_")}


def connection(settings: dict | None = None, write: bool = True) -> dict:
    """Lightweight connection info (no heap scan)."""
    if not supported():
        return {"ok": False, "error": "仅支持 Windows 上运行中的 FM27"}
    try:
        rt = _rt()
        with rt.lock:
            p = rt.ensure(write=write)
            c, teams = rt.teams()
            y, doy = rt.game_date()
            teams_pub = [_public_team(t) for t in teams]
            own_idx = next((t["index"] for t in teams if t["own"]), 0) if teams else 0
            return {
                "ok": True, "pid": p.pid, "build": p.pe_id, "write": p.write,
                "game_date": _doy_to_iso(y, doy), "year": y, "doy": doy,
                "club_uid": c.get("club_uid"), "teams": teams_pub,
                "own_team": own_idx, "can_write": bool(p.write),
            }
    except LiveError as e:
        return {"ok": False, "error": str(e)}


def _team_ptr(teams: list[dict], idx: int | None) -> dict | None:
    if not teams:
        return None
    if idx is None:
        idx = next((t["index"] for t in teams if t["own"]), 0)
    try:
        idx = int(idx)
    except Exception:
        idx = 0
    for t in teams:
        if t["index"] == idx:
            return t
    return teams[0]


def suggest_variant(days: list[list[int]], kind: int = 0) -> str:
    """Suggest a weekly template from the team's own calendar (match days = 500 slots)."""
    matches = [i for i, d in enumerate(days) if 500 in d]
    if kind in (10, 12):
        return "youth"
    if len(matches) >= 2:
        return "match_wed_sat"
    if len(matches) == 1:
        return "match_wed" if matches[0] == 2 else "match_sat"
    return "no_match"


def _week_payload(rt: _Runtime, p: _Proc, w: dict, today: tuple[int, int], team_kind: int) -> dict:
    days = w["days"]
    variant = suggest_variant(days, team_kind)
    day_info = []
    for i in range(7):
        y, doy = _plus_days(w["year"], w["doy"], i)
        dt = date.fromisoformat(_doy_to_iso(y, doy))
        old = days[i]
        if (y, doy) <= today:
            state, why = "past", "已过/今天"
        elif any(c in (500, 402) for c in old):
            state, why = "match", "比赛/出行日（保持）"
        elif any(not known_code(c) for c in old):
            state, why = "unknown", "含未知课程码（保持）"
        else:
            state, why = "writable", ""
        has_m = any(c == 500 for c in old)
        day_info.append({"date": dt.isoformat(), "weekday": tp.DAY_NAMES[i], "codes": old,
                         "codes_zh": [tcat.session_zh(c) for c in old],
                         "state": state, "reason": why, "match": has_m})
    is_current = (w["year"], w["doy"]) <= today <= _plus_days(w["year"], w["doy"], 6)
    return {
        "week_start": w["start"], "year": w["year"], "doy": w["doy"],
        "label": f"{w['start'][5:7]}-{w['start'][8:10]} ~ {(date.fromisoformat(w['start']) + timedelta(days=6)).strftime('%m-%d')}",
        "is_current": is_current, "variant": variant,
        "variant_name": next((v["name"] for v in tp.VARIANT_DEFS if v["key"] == variant), variant),
        "days": days, "day_info": day_info,
        "match_days": [tp.DAY_NAMES[i] for i in range(7) if any(c == 500 for c in days[i])],
        "name": w.get("name"),
        "writable": any(d["state"] == "writable" for d in day_info),
    }


def live_view(snap: dict | None, settings: dict | None, args: dict | None = None) -> dict:
    """Status + the team's training calendar from the running game."""
    args = args or {}
    conn = connection(settings)
    if not conn.get("ok"):
        return {"connected": False, "error": conn.get("error")}
    rt = _rt()
    with rt.lock:
        try:
            p = rt.ensure()
            c, teams = rt.teams()
            team = _team_ptr(teams, args.get("team"))
            if not team:
                raise LiveError("未找到可用的球队")
            today = rt.game_date()
            try:
                n_weeks = int(args.get("weeks") or 10)
            except Exception:
                n_weeks = 10
            n_weeks = max(2, min(n_weeks, 16))
            weeks_all = rt.weeks(team["_ptr"])
            # find the week containing today (or first future week)
            cur_i = None
            for i, w in enumerate(weeks_all):
                if (w["year"], w["doy"]) <= today <= _plus_days(w["year"], w["doy"], 6):
                    cur_i = i
                    break
            if cur_i is None:
                for i, w in enumerate(weeks_all):
                    if (w["year"], w["doy"]) > today:
                        cur_i = i
                        break
            sel = weeks_all[max(0, cur_i or 0): max(0, cur_i or 0) + n_weeks]
            weeks = [_week_payload(rt, p, w, today, team["kind"]) for w in sel]
            undo = _read_undo()
            return {
                "connected": True, "pid": p.pid, "build": p.pe_id, "can_write": bool(p.write),
                "game_date": _doy_to_iso(*today), "club_uid": c.get("club_uid"),
                "teams": [_public_team(t) for t in teams], "team": team["index"],
                "team_label": team["label"], "weeks": weeks,
                "total_weeks": len(weeks_all), "scan_seconds": rt.last_scan_sec,
                "undo": {"available": bool(undo and undo[-1].get("patches")),
                         "entry": _undo_summary(undo[-1]) if undo else None},
                "variants": [{"key": v["key"], "name": v["name"], "team": v["team"]} for v in tp.VARIANT_DEFS],
            }
        except LiveError as e:
            return {"connected": False, "error": str(e)}


def _variant_days(key: str) -> list[list[int]] | None:
    d = next((v for v in tp.VARIANT_DEFS if v["key"] == key), None)
    return [list(x) for x in d["days"]] if d else None


def compute_plan(year: int, doy: int, days: list[list[int]], target_days: list[list[int]], today: tuple[int, int]) -> dict:
    """Diff between a calendar week and target days; only future training days are changed."""
    out_days = []
    n_days = 0
    n_slots = 0
    for i in range(7):
        y, d = _plus_days(year, doy, i)
        old = list(days[i])
        new = list(target_days[i])
        dt = date.fromisoformat(_doy_to_iso(y, d))
        item = {"date": dt.isoformat(), "weekday": tp.DAY_NAMES[i], "old": old, "new": new,
                "old_zh": [tcat.session_zh(c) for c in old],
                "new_zh": [tcat.session_zh(c) for c in new],
                "final": list(old), "final_zh": [tcat.session_zh(c) for c in old],
                "action": "same", "changes": [], "reason": ""}
        if (y, d) <= today:
            item["action"], item["reason"] = "keep_past", "已过或今天，不修改"
        elif any(c in (500, 402) for c in old):
            item["action"], item["reason"] = "keep_match", "比赛/出行日，由游戏决定"
        elif any(not known_code(c) for c in old):
            item["action"], item["reason"] = "keep_unknown", "含未知课程码，保持原样"
        elif old == new:
            item["action"] = "same"
        elif any(c == 600 for c in old):
            item["action"], item["reason"] = "keep_locked", "不可训练锁定（600）"
        elif any(c not in _WRITE_ALLOWED for c in new):
            item["action"], item["reason"] = "invalid", "目标课程不在可写入范围"
        else:
            ch = [{"slot": sl, "old": old[sl], "new": new[sl]} for sl in range(3) if old[sl] != new[sl]]
            item["action"] = "change"
            item["final"] = new
            item["final_zh"] = item["new_zh"]
            item["changes"] = ch
            n_days += 1
            n_slots += len(ch)
        out_days.append(item)
    return {"days": out_days, "changed_days": n_days, "changed_slots": n_slots, "will_write": n_days > 0}


def _find_week(rt: _Runtime, team_idx, week_start: str) -> tuple[dict, dict]:
    c, teams = rt.teams()
    team = _team_ptr(teams, team_idx)
    if not team:
        raise LiveError("未找到可选的球队")
    y, doy = _iso_to_doy(week_start)
    weeks = rt.weeks(team["_ptr"])
    w = next((x for x in weeks if x["year"] == y and x["doy"] == doy), None)
    if not w:
        raise LiveError("该周不在游戏现有的训练日历中（游戏只保留有限周）")
    return team, w


def preview_week(snap: dict | None, settings: dict | None, body: dict | None) -> dict:
    body = body or {}
    rt = _rt()
    with rt.lock:
        try:
            p = rt.ensure()
            team, w = _find_week(rt, body.get("team"), body.get("week_start") or "")
            today = rt.game_date()
            vkey = body.get("variant") or suggest_variant(w["days"], team["kind"])
            target = _variant_days(vkey)
            if not target:
                raise LiveError("未知的周模板")
            plan = compute_plan(w["year"], w["doy"], w["days"], target, today)
            return {"ok": True, "week_start": w["start"], "variant": vkey,
                    "team": team["index"], "team_label": team["label"],
                    "game_date": _doy_to_iso(*today), "current": [x["old"] for x in plan["days"]],
                    **plan}
        except LiveError as e:
            return {"ok": False, "error": str(e)}


def _backup_dir() -> Path:
    return DATA_DIR / "live_backups"


def backup_save(settings: dict | None) -> str | None:
    sp = (settings or {}).get("save_path")
    if not sp:
        return None
    src = Path(sp)
    if not src.is_file():
        return None
    d = _backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dst = d / f"{stamp}_{src.name}"
    try:
        shutil.copy2(src, dst)
        return str(dst)
    except Exception:
        return None


def apply_week(snap: dict | None, settings: dict | None, body: dict | None) -> dict:
    body = body or {}
    rt = _rt()
    with rt.lock:
        try:
            p = rt.ensure(write=True)
            if not p.write:
                raise LiveError("当前进程只读：请以管理员身份启动本工具或游戏以允许写入")
            team, w = _find_week(rt, body.get("team"), body.get("week_start") or "")
            today = rt.game_date()
            exp = body.get("expected_days")
            if exp is not None:
                exp_n = [[int(x) for x in row] for row in exp]
                if exp_n != w["days"]:
                    raise LiveError("游戏内的该周日历已变化，请重新读取后再写")
            vkey = body.get("variant") or suggest_variant(w["days"], team["kind"])
            target = _variant_days(vkey)
            if not target:
                raise LiveError("未知的周模板")
            plan = compute_plan(w["year"], w["doy"], w["days"], target, today)
            if not plan["will_write"]:
                return {"ok": True, "applied_days": 0, "applied_slots": 0, "message": "该周没有需要修改的未来训练日",
                        "week_start": w["start"], "variant": vkey, "team_label": team["label"],
                        "backup": None, "verify": True}
            backup = backup_save(settings)
            patches = []
            try:
                for di, item in enumerate(plan["days"]):
                    if item["action"] != "change":
                        continue
                    addr = w["addr"] + WEEK_DAYS + di * 8 + 2
                    old_b = struct.pack("<3H", *item["old"])
                    new_b = struct.pack("<3H", *item["new"])
                    rt.write_checked(addr, old_b, new_b)
                    patches.append({"addr": hex(addr), "old": old_b.hex(), "new": new_b.hex(),
                                    "date": item["date"], "weekday": item["weekday"], "changes": item["changes"]})
            except LiveError:
                # put back the days written so far, then report the failure
                for pt in reversed(patches):
                    try:
                        rt.write_checked(int(pt["addr"], 16), bytes.fromhex(pt["new"]), bytes.fromhex(pt["old"]))
                    except Exception:
                        pass
                raise
            # verify whole week
            after = rt._read_week(p, w["addr"])
            if not after or after["days"] != [x["final"] for x in plan["days"]]:
                raise LiveError("写入后整周校验不一致，请立即使用撤销")
            entry = {
                "id": f"{int(time.time())}", "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "pid": p.pid,
                "team": team["index"], "team_label": team["label"], "week_start": w["start"], "variant": vkey,
                "backup": backup, "patches": patches,
            }
            _append_undo(entry)
            return {"ok": True, "applied_days": plan["changed_days"], "applied_slots": plan["changed_slots"],
                    "week_start": w["start"], "variant": vkey, "team_label": team["label"],
                    "backup": backup, "verify": True, "days": [x for x in plan["days"] if x["action"] == "change"],
                    "skipped": [{"date": x["date"], "weekday": x["weekday"], "reason": x["reason"]}
                                for x in plan["days"] if x["action"] not in ("change", "same")],
                    "message": f"已写入 {plan['changed_days']} 个训练日（{plan['changed_slots']} 节课程）"}
        except LiveError as e:
            return {"ok": False, "error": str(e)}


def _undo_file() -> Path:
    return DATA_DIR / "live_undo.json"


def _read_undo() -> list[dict]:
    try:
        d = json.loads(_undo_file().read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _write_undo(entries: list[dict]) -> None:
    try:
        _undo_file().write_text(json.dumps(entries[-20:], ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _append_undo(entry: dict) -> None:
    entries = _read_undo()
    entries.append(entry)
    _write_undo(entries)


def _undo_summary(e: dict) -> dict:
    return {"ts": e.get("ts"), "week_start": e.get("week_start"), "team_label": e.get("team_label"),
            "variant": e.get("variant"), "n_patches": len(e.get("patches") or []), "backup": e.get("backup")}


def undo_last(settings: dict | None = None) -> dict:
    rt = _rt()
    with rt.lock:
        try:
            entries = _read_undo()
            if not entries:
                raise LiveError("没有可撤销的写入记录")
            e = entries[-1]
            p = rt.ensure(write=True)
            if not p.write:
                raise LiveError("当前进程只读，无法撤销")
            if int(e.get("pid") or 0) != p.pid:
                raise LiveError("游戏进程已重启，无法撤销上次写入（地址已失效）")
            for pt in reversed(e.get("patches") or []):
                addr = int(pt["addr"], 16)
                old = bytes.fromhex(pt["old"])
                new = bytes.fromhex(pt["new"])
                cur = p.read(addr, len(new))
                if cur != new:
                    raise LiveError("游戏内存中的训练日程已变化，无法安全撤销（未改动任何内容）")
                if not p.write_raw(addr, old):
                    raise LiveError("撤销写入失败")
                back = p.read(addr, len(old))
                if back != old:
                    raise LiveError("撤销后校验失败")
            entries.pop()
            _write_undo(entries)
            return {"ok": True, "message": f"已撤销 {e.get('week_start')} 的写入（{len(e.get('patches') or [])} 个训练日）",
                    "week_start": e.get("week_start"), "team_label": e.get("team_label"),
                    "remaining": len(entries)}
        except LiveError as ex:
            return {"ok": False, "error": str(ex)}
