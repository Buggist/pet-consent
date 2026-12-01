"""Build the tray icons from the uploaded avatar.

Tray slots are tiny (16/20 px) and Windows draws neighbouring app icons as
*filled* squares (WeChat = green, DSH = navy circle). A transparent icon with
only the character in it therefore reads as much smaller than its neighbours,
so every icon gets a filled rounded-square plate that uses the whole slot.

    python tools/make_tray_icons.py            # write the real icons
    python tools/make_tray_icons.py --preview  # also write comparison sheets

The plate colour is picked for contrast against the dark taskbar; the state is
carried by a thin ring in the state colour (plus a corner dot at 24 px+).
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "assets" / "icons" / "avatar-transparent.png"
OUT = ROOT / "assets" / "icons"
FONT = "C:/Windows/Fonts/msyh.ttc"

FACE_BOX = (380, 450, 1120, 1190)
FACE_TIGHT = (455, 545, 1060, 1150)
HEAD_BOX = (300, 300, 1250, 1250)

STATE_COLORS = {
    "idle": (46, 204, 113, 255),
    "granted": (231, 76, 60, 255),
    "waiting": (241, 196, 15, 255),
    "paused": (241, 196, 15, 255),
}

# Filled plate so the icon occupies the whole tray slot like its neighbours.
PLATES = {
    "light": ((247, 250, 255), (208, 223, 243)),
    "dark": ((28, 44, 78), (47, 95, 168)),
}
PLATE = "light"


def _plate_shape(size: int) -> Image.Image:
    """Rounded-square alpha mask that fills the icon canvas."""
    mask = Image.new("L", (size, size), 0)
    radius = max(3, int(size * 0.22))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius, fill=255)
    return mask


def _plate_fill(size: int, variant: str) -> Image.Image:
    top, bottom = PLATES[variant]
    fill = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(fill)
    for y in range(size):
        t = y / max(1, size - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        draw.line((0, y, size, y), fill=(*color, 255))
    fill.putalpha(_plate_shape(size))
    return fill


def icon(art: Image.Image, state: str, size: int = 256, variant: str = PLATE) -> Image.Image:
    canvas = _plate_fill(size, variant)
    # A visible plate border around the character keeps the square silhouette
    # even when the artwork itself is busy (16px slots).
    inset = max(2, int(size * 0.10))
    inner = size - inset * 2
    character = art.resize((inner, inner), Image.LANCZOS)
    canvas.alpha_composite(character, (inset, inset))

    draw = ImageDraw.Draw(canvas)
    ring = STATE_COLORS.get(state, STATE_COLORS["idle"])
    width = 1 if size <= 20 else 2
    radius = max(3, int(size * 0.22))
    draw.rounded_rectangle(
        (width / 2, width / 2, size - 1 - width / 2, size - 1 - width / 2),
        radius,
        outline=ring,
        width=width,
    )
    if size >= 20:
        # Corner badge reads at a glance without stealing space from the face.
        # Sized to match (and slightly beat) the status bubbles other apps use,
        # and allowed to overlap the plate border.
        dot = max(6, int(round(size * 0.34)))
        x0 = size - dot - 1
        y0 = size - dot - 1
        draw.ellipse((x0 - 1, y0 - 1, x0 + dot + 1, y0 + dot + 1), fill=(24, 34, 52, 255))
        draw.ellipse((x0, y0, x0 + dot, y0 + dot), fill=ring)
    return canvas


def build(preview: bool = False) -> None:
    src = Image.open(SRC).convert("RGBA")
    face = src.crop(FACE_TIGHT)
    head = src.crop(HEAD_BOX)

    for state in STATE_COLORS:
        for size in (16, 20):
            icon(face, state, 256).resize((size, size), Image.LANCZOS).save(
                OUT / f"tray_{state}_{size}.png"
            )
        for size in (24, 32, 48, 64):
            icon(head, state, 256).resize((size, size), Image.LANCZOS).save(
                OUT / f"tray_{state}_{size}.png"
            )

    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        art = face if size <= 20 else head
        icon(art, "idle", 256).resize((size, size), Image.LANCZOS).save(
            OUT / f"app_icon_{size}.png"
        )
    icon(head, "idle", 256).save(
        OUT / "app.ico",
        format="ICO",
        sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"wrote tray icons (plate={PLATE})")

    if preview:
        sheet = compare_sheet()
        sheet.save(OUT / "tray_compare.png")
        print("wrote tray_compare.png")


def compare_sheet() -> Image.Image:
    """Actual-size strip on taskbar colours, plus a 6x zoom underneath."""
    font = ImageFont.truetype(FONT, 13)
    width, height = 760, 560
    sheet = Image.new("RGBA", (width, height), (32, 32, 32, 255))
    draw = ImageDraw.Draw(sheet)

    def strip(variant: str, y: int, label: str) -> None:
        draw.text((20, y), label, font=font, fill=(210, 220, 235, 255))
        # Fake taskbar row: neighbour icons as filled squares for scale.
        bar = Image.new("RGBA", (width - 40, 44), (32, 32, 32, 255))
        bd = ImageDraw.Draw(bar)
        for i, color in enumerate(((7, 193, 96), (40, 60, 110), (240, 240, 240))):
            bd.rounded_rectangle((8 + i * 52, 6, 44 + i * 52, 38), 8, fill=(*color, 255))
        bd.rounded_rectangle((8 + 3 * 52, 6, 44 + 3 * 52, 38), 8, fill=(90, 90, 90, 255))
        bd.text((8 + 3 * 52, 16), "others", font=font, fill=(200, 200, 200, 255))
        x = 8 + 4 * 52 + 20
        for size in (16, 20, 24):
            ico = icon(
                Image.open(SRC).convert("RGBA").crop(FACE_TIGHT if size <= 20 else HEAD_BOX),
                "idle",
                256,
                variant,
            ).resize((size, size), Image.LANCZOS)
            bar.alpha_composite(ico, (x, 22 - size // 2))
            x += size + 26
        sheet.alpha_composite(bar, (20, y + 20))

        x = 24
        zy = y + 74
        for size in (16, 20, 24, 32):
            ico = icon(
                Image.open(SRC).convert("RGBA").crop(FACE_TIGHT if size <= 20 else HEAD_BOX),
                "granted" if size == 20 else "idle",
                256,
                variant,
            ).resize((size, size), Image.LANCZOS)
            big = ico.resize((size * 5, size * 5), Image.NEAREST)
            sheet.alpha_composite(big, (x, zy))
            draw.text((x, zy + size * 5 + 4), f"{size}px", font=font, fill=(150, 165, 185, 255))
            x += size * 5 + 26

    strip("light", 10, "浅色底片（白到浅蓝渐变）")
    strip("dark", 285, "深色底片（navy 蓝渐变）")
    return sheet


if __name__ == "__main__":
    build(preview="--preview" in sys.argv)
