"""Generate the FM超级助手 app icon (football + scout lens) with Pillow.

Outputs:
  assets/fm27scout.ico           (exe / window icon, multi-size)
  assets/fm27scout_preview.png   (1024px preview)
  static/logo.png                (in-app logo, 512px)
  static/favicon.ico             (browser favicon, multi-size)
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
S = 2048  # supersampled canvas


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def lerp_angle(a, b, t):
    d = (b - a) % 360
    if d > 180:
        d -= 360
    return a + d * t


def reg_polygon(cx, cy, r, n, rot_deg):
    pts = []
    for i in range(n):
        ang = math.radians(rot_deg + i * 360.0 / n)
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def draw_icon() -> Image.Image:
    # ---------------- background: squircle with blue gradient + soft light
    bg = Image.new("RGB", (S, S), (0, 90, 220))
    px = bg.load()
    top, bottom = (46, 152, 255), (0, 74, 196)
    for y in range(S):
        t = y / (S - 1)
        # slight diagonal shading
        c0 = lerp(top, bottom, t)
        for x in range(0, S, 4):
            k = (x / (S - 1)) * 0.16
            c = lerp(c0, (0, 42, 132), k)
            for dx in range(4):
                if x + dx < S:
                    px[x + dx, y] = c
    # soft top-left light (blurred ellipse, fades inside canvas so no hard edges)
    bg_img = bg.convert("RGBA")
    gl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gl)
    gd.ellipse((-S * 0.35, -S * 0.55, S * 0.78, S * 0.55), fill=(255, 255, 255, 96))
    gl = gl.filter(ImageFilter.GaussianBlur(S * 0.11))
    bg_img = Image.alpha_composite(bg_img, gl)

    # rounded-square mask (iOS-like superellipse approximated with large radius)
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    radius = int(S * 0.225)
    md.rounded_rectangle((0, 0, S - 1, S - 1), radius=radius, fill=255)

    art = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(art)

    # ---------------- football (white ball with navy pattern)
    bx, by, br = S * 0.415, S * 0.405, S * 0.285
    navy = (10, 32, 66, 255)
    white = (250, 251, 253, 255)

    # soft shadow under the ball
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.ellipse((bx - br * 0.95, by + br * 0.55, bx + br * 1.05, by + br * 1.18), fill=(4, 26, 70, 96))
    sh = sh.filter(ImageFilter.GaussianBlur(S * 0.035))
    art = Image.alpha_composite(art, sh)
    d = ImageDraw.Draw(art)

    d.ellipse((bx - br, by - br, bx + br, by + br), fill=white)

    # ball pattern clipped to the ball circle
    ball_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(ball_mask).ellipse((bx - br, by - br, bx + br, by + br), fill=255)
    pat = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pat)
    # central pentagon (point up)
    cp_r = br * 0.27
    d_rot = -90.0
    central = reg_polygon(bx, by, cp_r, 5, d_rot)
    pd.polygon(central, fill=navy)
    # five outer pentagons clipped by the ball circle
    for i in range(5):
        ang = d_rot + 36 + i * 72
        rad = math.radians(ang)
        ox = bx + math.cos(rad) * br * 1.02
        oy = by + math.sin(rad) * br * 1.02
        outer = reg_polygon(ox, oy, br * 0.33, 5, ang + 180)
        pd.polygon(outer, fill=navy)
    # seams from central pentagon vertices toward outer pentagon gaps
    for i in range(5):
        v1 = central[i]
        ang = d_rot + i * 72 + 36
        rad = math.radians(ang)
        ex = bx + math.cos(rad) * br * 0.86
        ey = by + math.sin(rad) * br * 0.86
        pd.line([v1, (ex, ey)], fill=navy, width=int(br * 0.018))
    # subtle highlight on the upper-left of the ball
    hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hl)
    hd.ellipse((bx - br * 0.86, by - br * 0.92, bx + br * 0.06, by + br * 0.02), fill=(255, 255, 255, 90))
    hl = hl.filter(ImageFilter.GaussianBlur(S * 0.02))
    pat = Image.alpha_composite(pat, hl)
    # apply pattern only inside ball
    pat_clipped = Image.composite(pat, Image.new("RGBA", (S, S), (0, 0, 0, 0)), ball_mask)
    art = Image.alpha_composite(art, pat_clipped)
    d = ImageDraw.Draw(art)
    # ball rim
    d.ellipse((bx - br, by - br, bx + br, by + br), outline=(12, 36, 72, 255), width=int(br * 0.035))

    # ---------------- scout magnifier (gold)
    mx, my, mr = S * 0.64, S * 0.635, S * 0.155
    ring_w = int(mr * 0.30)
    gold = (255, 197, 61, 255)
    gold_dark = (214, 136, 0, 255)
    lens = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lens)
    ld.ellipse((mx - mr, my - mr, mx + mr, my + mr), fill=(255, 255, 255, 58))
    art = Image.alpha_composite(art, lens.filter(ImageFilter.GaussianBlur(2)))
    d = ImageDraw.Draw(art)

    # handle first (round caps)
    hx1, hy1 = mx + math.cos(math.radians(45)) * mr, my + math.sin(math.radians(45)) * mr
    hx2, hy2 = mx + math.cos(math.radians(45)) * mr * 2.28, my + math.sin(math.radians(45)) * mr * 2.28
    hw = int(mr * 0.30)
    # handle shadow
    sh2 = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh2).line([(hx1 + 14, hy1 + 18), (hx2 + 14, hy2 + 18)], fill=(4, 26, 70, 90), width=hw + 12)
    art = Image.alpha_composite(art, sh2.filter(ImageFilter.GaussianBlur(S * 0.012)))
    d = ImageDraw.Draw(art)
    d.line([(hx1, hy1), (hx2, hy2)], fill=gold, width=hw)
    for (cx_, cy_) in ((hx1, hy1), (hx2, hy2)):
        d.ellipse((cx_ - hw / 2, cy_ - hw / 2, cx_ + hw / 2, cy_ + hw / 2), fill=gold)
    # handle highlight
    d.line([(hx1 - 8, hy1 - 10), (hx2 - 8, hy2 - 10)], fill=(255, 226, 140, 170), width=max(4, hw // 5))

    # ring: dark rim + gold ring + highlight
    d.ellipse((mx - mr - 6, my - mr - 6, mx + mr + 6, my + mr + 6), outline=gold_dark, width=ring_w + 10)
    d.ellipse((mx - mr, my - mr, mx + mr, my + mr), outline=gold, width=ring_w)
    # ring highlight arc (upper-left)
    arc_box = (mx - mr + ring_w * 0.42, my - mr + ring_w * 0.42, mx + mr - ring_w * 0.42, my + mr - ring_w * 0.42)
    d.arc(arc_box, start=198, end=292, fill=(255, 236, 170, 235), width=max(4, ring_w // 5))

    # small compass star inside the lens (scout / discovery cue)
    sx, sy, sr = mx - mr * 0.02, my - mr * 0.02, mr * 0.46
    star_pts = []
    for i in range(8):
        rr = sr if i % 2 == 0 else sr * 0.36
        ang = math.radians(-90 + i * 45)
        star_pts.append((sx + rr * math.cos(ang), sy + rr * math.sin(ang)))
    d.polygon(star_pts, fill=(255, 255, 255, 235))
    d.ellipse((sx - sr * 0.12, sy - sr * 0.12, sx + sr * 0.12, sy + sr * 0.12), fill=gold)

    # ---------------- finalize: background + art, clipped to squircle
    full = Image.alpha_composite(bg_img, art)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(full, (0, 0), mask)
    return out


def main() -> None:
    icon = draw_icon()
    assets = ROOT / "assets"
    static = ROOT / "static"
    assets.mkdir(exist_ok=True)
    static.mkdir(exist_ok=True)

    icon.resize((1024, 1024), Image.LANCZOS).save(assets / "fm27scout_preview.png")
    icon.resize((512, 512), Image.LANCZOS).save(static / "logo.png")

    ico_sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    icon.resize((256, 256), Image.LANCZOS).save(assets / "fm27scout.ico", format="ICO", sizes=ico_sizes)
    icon.resize((64, 64), Image.LANCZOS).save(static / "favicon.ico", format="ICO", sizes=[(64, 64), (48, 48), (32, 32), (16, 16)])
    print("icon written:", (static / "logo.png").stat().st_size, (static / "favicon.ico").stat().st_size, (assets / "fm27scout.ico").stat().st_size)


if __name__ == "__main__":
    main()
