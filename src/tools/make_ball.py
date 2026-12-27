"""Generate the floating-ball bitmaps used by the native desktop overlay.

Output:
  assets/ball_icons.bin   (compressed premultiplied BGRA bitmaps: 2 states x 5 DPI steps)

The runtime (app/ball.py) only needs ctypes + zlib; Pillow is used here at build time.
Format (little endian):
  magic  b"FMBALL1\\x00"
  u16    record count
  per record: u8 variant (0 normal, 1 hover), u16 size_px, u32 payload_len, zlib(payload)
  payload = size_px * size_px * 4 bytes, top-down BGRA with premultiplied alpha.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "static" / "logo.png"
OUT = ROOT / "assets" / "ball_icons.bin"
PREVIEW = ROOT.parent / "work" / "ball_preview.png"

CANVAS = 88.0           # logical px (ball 64 + room for shadow / hover growth)
BALL_D = 64.0           # normal ball diameter (logical px)
HOVER_D = 70.0          # hover ball diameter (logical px)
SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)
SS = 4                  # supersample factor before the final downsample


def _render(scale: float, hover: bool) -> Image.Image:
    out_px = int(round(CANVAS * scale))
    hi = out_px * SS
    u = hi / CANVAS
    cx = cy = CANVAS / 2.0 * u
    radius = (HOVER_D if hover else BALL_D) / 2.0 * u

    canvas = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))

    # soft shadow
    shadow = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sr = radius + (1.0 if hover else 0.5) * u
    sd.ellipse((cx - sr, cy + 3.0 * u - sr, cx + sr, cy + 3.0 * u + sr), fill=(0, 0, 0, 96))
    shadow = shadow.filter(ImageFilter.GaussianBlur(4.5 * u))
    canvas = Image.alpha_composite(canvas, shadow)

    # hover glow (systemBlue halo)
    if hover:
        glow = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gr = radius + 3.2 * u
        gd.ellipse((cx - gr, cy + 1.0 * u - gr, cx + gr, cy + 1.0 * u + gr), fill=(10, 132, 255, 165))
        glow = glow.filter(ImageFilter.GaussianBlur(4.2 * u))
        canvas = Image.alpha_composite(canvas, glow)

    # circular logo fill
    logo = Image.open(LOGO).convert("RGBA")
    d_px = max(2, int(round(radius * 2)))
    logo = logo.resize((d_px, d_px), Image.LANCZOS)
    mask = Image.new("L", (d_px * 2, d_px * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, d_px * 2 - 1, d_px * 2 - 1), fill=255)
    mask = mask.resize((d_px, d_px), Image.LANCZOS)
    logo.putalpha(ImageChops.multiply(logo.getchannel("A"), mask))
    layer = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    layer.alpha_composite(logo, (int(round(cx - radius)), int(round(cy - radius))))
    canvas = Image.alpha_composite(canvas, layer)

    # white rim + hairline
    ring = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    rw = (2.8 if hover else 2.2) * u
    ro = radius + rw
    rd.ellipse((cx - ro, cy - ro, cx + ro, cy + ro), outline=(255, 255, 255, 245), width=int(round(rw)))
    ho = ro + 0.4 * u
    rd.ellipse((cx - ho, cy - ho, cx + ho, cy + ho), outline=(0, 0, 0, 46), width=max(1, int(round(0.45 * u))))
    canvas = Image.alpha_composite(canvas, ring)

    return canvas.resize((out_px, out_px), Image.LANCZOS)


def _premultiplied_bgra(img: Image.Image) -> bytes:
    raw = img.tobytes("raw", "BGRA")
    out = bytearray(len(raw))
    for i in range(0, len(raw), 4):
        b, g, r, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
        if a == 0:
            continue
        if a != 255:
            b = (b * a) // 255
            g = (g * a) // 255
            r = (r * a) // 255
        out[i], out[i + 1], out[i + 2], out[i + 3] = b, g, r, a
    return bytes(out)


def build() -> dict:
    records: list[tuple[int, int, bytes]] = []
    preview_imgs: list[Image.Image] = []
    for scale in SCALES:
        for variant in (0, 1):
            img = _render(scale, hover=(variant == 1))
            payload = _premultiplied_bgra(img)
            records.append((variant, img.width, zlib.compress(payload, 9)))
            if abs(scale - 1.5) < 1e-6:
                preview_imgs.append(img)
    blob = bytearray(b"FMBALL1\x00" + struct.pack("<H", len(records)))
    for variant, size, comp in records:
        blob += struct.pack("<BHI", variant, size, len(comp)) + comp
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(bytes(blob))

    # preview on light + dark backgrounds for visual inspection
    try:
        PREVIEW.parent.mkdir(parents=True, exist_ok=True)
        n, h = preview_imgs[0], preview_imgs[1]
        sheet = Image.new("RGBA", (n.width * 2 + 48, max(n.height, h.height) * 2 + 48), (245, 245, 247, 255))
        sheet.paste((28, 28, 30, 255), (0, sheet.height // 2, sheet.width, sheet.height // 2))
        sheet.alpha_composite(n, (16, 12))
        sheet.alpha_composite(h, (n.width + 28, 12))
        sheet.alpha_composite(n, (16, sheet.height // 2 + 12))
        sheet.alpha_composite(h, (n.width + 28, sheet.height // 2 + 12))
        sheet.save(PREVIEW)
    except Exception as exc:  # pragma: no cover
        print("preview skipped:", exc)
    return {"records": len(records), "bytes": len(blob), "path": str(OUT)}


if __name__ == "__main__":
    info = build()
    print(f"ball icons: {info['records']} bitmaps, {info['bytes']} bytes -> {info['path']}")
