"""Build config/training_catalog.json from the installed FM27 game data.

Source: <FM27 install>/data/game_simulation/training.fmf -> training_sessions.jsb (59 sessions,
literal names / categories / weekly limits / effects shown in the game's session info).

Usage:
  python tools/build_training_catalog.py [path-to-training.fmf]

The output is bundled with the app so the runtime never needs the game install.
"""
from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "config" / "training_catalog.json"

DEFAULT_CANDIDATES = [
    *(
        [Path(os.environ["FM27_DIR"]) / "data" / "game_simulation" / "training.fmf"]
        if os.environ.get("FM27_DIR")
        else []
    ),
    Path(r"C:\Program Files (x86)\Steam\steamapps\common\Football Manager 27\data\game_simulation\training.fmf"),
    Path(r"C:\Program Files\Steam\steamapps\common\Football Manager 27\data\game_simulation\training.fmf"),
]

ZH_SESSIONS = {
    "Passing Style": "传球风格",
    "Build Up": "进攻组织",
    "Chance Creation": "机会创造",
    "In Possession Shape": "持球队形",
    "Line of Engagement": "遭遇线",
    "Pressing Intensity": "压迫强度",
    "Pressing Trap": "压迫陷阱",
    "Out Of Possession Shape": "无球队形",
    "Press Avoidance": "避压",
    "Ball Progression": "球权推进",
    "Final Third": "最后三区",
    "Defensive Block": "防守块",
    "Defensive Positioning": "防守站位",
    "Defensive Engagement": "防守逼抢",
    "Corners": "角球",
    "Free Kicks": "任意球",
    "Penalties": "点球",
    "Individual Development": "个人发展",
    "Attacking Ball Work": "进攻球感训练",
    "Defensive Ball Work": "防守球感训练",
    "Possession Ball Work": "控球球感训练",
    "Attacking - Balanced": "进攻 - 均衡",
    "Attacking - Patient": "进攻 - 耐心",
    "Attacking - Direct": "进攻 - 直接",
    "Attacking - Wings": "进攻 - 边路",
    "Defending - Balanced": "防守 - 均衡",
    "Defending - Engaged": "防守 - 主动上抢",
    "Defending - Disengaged": "防守 - 回收",
    "Defending - Wide": "防守 - 边路",
    "Theory - Attacking Shadow Play": "理论 - 进攻演练",
    "Theory - Defensive Shadow Play": "理论 - 防守演练",
    "Technical - Chance Creation": "技术 - 创造机会",
    "Technical - Chance Conversion": "技术 - 机会把握",
    "Technical - Ball Retention": "技术 - 控球",
    "Technical - Ground Defence": "技术 - 地面防守",
    "Technical - Aerial Defence": "技术 - 高空防守",
    "Transition - Restrict": "转换 - 限制",
    "Transition - Press": "转换 - 压迫",
    "Transition - Progress": "转换 - 推进",
    "GK - Balanced": "门将 - 均衡",
    "GK - Shot Stopping": "门将 - 扑救",
    "GK - Handling": "门将 - 接球",
    "GK - One On Ones": "门将 - 单刀",
    "GK - Distribution": "门将 - 出球",
    "Set Pieces - Delivery": "定位球 - 输送",
    "Set Pieces - Penalties": "定位球 - 点球",
    "Rest": "休息",
    "Recovery": "恢复",
    "Light Conditioning": "轻度体能训练",
    "Conditioning": "体能",
    "Heavy Conditioning": "高强度体能训练",
    "Rest (IM)": "休息（国队）",
    "Recovery (IM)": "恢复（国队）",
    "Light Conditioning (IM)": "轻度体能训练（国队）",
    "Team Bonding": "球队配合",
    "Community Outreach": "社区活动",
    "Travel": "出行",
    "Match": "比赛",
    "Not Available": "不可用",
}

ZH_CATEGORY = {
    "Tactical Understanding": "战术理解",
    "Match Preparation": "比赛准备",
    "Footballing Development": "球技培养",
    "Physical & Recovery": "身体与恢复",
    "Extra-Curricular": "额外活动",
    "Match": "比赛",
}


class Reader:
    def __init__(self, buf: bytes):
        self.b = buf
        self.p = 0

    def u8(self) -> int:
        v = self.b[self.p]
        self.p += 1
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.b, self.p)[0]
        self.p += 4
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.b, self.p)[0]
        self.p += 4
        return v

    def raw(self, n: int) -> bytes:
        v = self.b[self.p:self.p + n]
        self.p += n
        return v


def jsb_value(r: Reader):
    t = r.u8()
    ty = t & 0xF
    n = t >> 4
    if ty == 0xA:
        cnt = r.u32() if n == 0 else n - 1
        out = {}
        for _ in range(cnt):
            kl = r.u8()
            k = r.raw(kl).decode("utf-8")
            out[k] = jsb_value(r)
        return out
    if ty == 0x9:
        cnt = r.u32() if n == 0 else n - 1
        return [jsb_value(r) for _ in range(cnt)]
    if ty == 0x8:
        ln = r.u32() if n == 0 else n - 1
        return r.raw(ln).decode("utf-8", "replace")
    if ty == 0x1:
        return bool(n)
    if ty == 0x2:
        return r.i32() if n == 0 else n - 8
    if ty == 0x7:
        return struct.unpack("<d", r.raw(8))[0] if n == 0 else (n - 1) / 2
    raise ValueError(f"unknown jsb type byte 0x{t:02x} at {r.p - 1}")


def unpack_fmf_entry(path: Path, entry_name: str) -> bytes:
    """Extract one entry (e.g. training_sessions.jsb) from an unencrypted .fmf archive."""
    from backports import zstd  # Python 3.13 backports module available in this environment; stdlib `compression.zstd` also works

    d = path.read_bytes()
    assert d[2:6] == b"fmf.", "expected unencrypted fmf archive"
    idx_off = struct.unpack_from("<Q", d, 9)[0]
    manifest = zstd.decompress(d[idx_off + 18:])

    def rd_str(buf, pos):
        n = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        return buf[pos:pos + n].decode("utf-8", "replace"), pos + n

    def rd_dir(buf, pos, prefix, out):
        nf = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        for _ in range(nf):
            name, pos = rd_str(buf, pos)
            ext, pos = rd_str(buf, pos)
            off, size, raw, _t1, _t2 = struct.unpack_from("<QQQqq", buf, pos)
            pos += 40
            out.append((prefix + name + ext, off, size, raw))
        nd = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        for _ in range(nd):
            name, pos = rd_str(buf, pos)
            pos = rd_dir(buf, pos, prefix + name + "/", out)
        return pos

    root, pos = rd_str(manifest, 0)
    files: list[tuple[str, int, int, int]] = []
    rd_dir(manifest, pos, "", files)
    for name, off, size, _raw in files:
        if name == entry_name or name.endswith("/" + entry_name) or name == root + "/" + entry_name:
            return zstd.decompress(d[26 + off:26 + off + size])
    raise SystemExit(f"{entry_name} not found in {path}: {[f[0] for f in files]}")


def build(src: Path | None = None) -> dict:
    src = src or next((p for p in DEFAULT_CANDIDATES if p.is_file()), None)
    if not src or not Path(src).is_file():
        raise SystemExit(
            "training.fmf not found\n"
            "Usage: python tools/build_training_catalog.py <path-to-training.fmf>\n"
            "  (or set FM27_DIR to the Football Manager 27 install folder)\n"
            "Example: C:\\Program Files (x86)\\Steam\\steamapps\\common\\Football Manager 27\\"
            "data\\game_simulation\\training.fmf"
        )
    raw = unpack_fmf_entry(Path(src), "training_sessions.jsb")
    arr = jsb_value(Reader(raw))["data_array"]
    sessions = []
    for idx, it in enumerate(arr):
        name = it["name"]
        zh = ZH_SESSIONS.get(name, name)
        sessions.append({
            "idx": idx,
            "name": name,
            "zh": zh,
            "category": it["category"],
            "category_zh": ZH_CATEGORY.get(it["category"], it["category"]),
            "max_per_week": it.get("max_sessions_per_week"),
            "effects": {
                "condition": it.get("condition", 0),
                "fatigue": it.get("fatigue", 0),
                "happiness": it.get("happiness", 0),
                "injuries": it.get("injuries", 0),
                "sharpness": it.get("sharpness", 0),
            },
        })
    # Internal session codes: 0-7 tactical, 100-108 match prep, 200-228 development,
    # 300-307 physical/recovery (+ IM variants), 400-402 extra, 500 match, 600 blocked.
    def code_of(i: int) -> int | None:
        if 0 <= i <= 7:
            return i
        if 8 <= i <= 16:
            return 100 + (i - 8)
        if 17 <= i <= 45:
            return 200 + (i - 17)
        if 46 <= i <= 53:
            return 300 + (i - 46)
        if 54 <= i <= 56:
            return 400 + (i - 54)
        if i == 57:
            return 500
        if i == 58:
            return 600
        return None

    by_code = {}
    for s in sessions:
        c = code_of(s["idx"])
        s["code"] = c
        if c is not None:
            by_code[str(c)] = s
    catalog = {
        "source": "FM27 game data training/training_sessions (59 sessions)",
        "game_build": "27.2.1",
        "categories": ZH_CATEGORY,
        "sessions": sessions,
        "by_code": by_code,
    }
    return catalog


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    cat = build(src)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(cat, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT}: {len(cat['sessions'])} sessions, {len(cat['by_code'])} codes, {OUT.stat().st_size} bytes")
