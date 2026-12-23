#!/usr/bin/env python3
"""Renders store-pages/lolka-x-deck.png — the store thumbnail for the demo page."""
from __future__ import annotations

import os
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
OUT = os.path.join(ROOT, "store-pages", "lolka-x-deck.png")

PINK = (253, 87, 168)
PINK_DARK = (205, 56, 128)

ICONS = [
    ["mute.png", "deafen.png", "push_to_talk.png", "input_voice_activity.png", "notifications_base.png"],
    ["text_channel.png", "voice_channel.png", "soundboard.png", "server_status.png", "call_mixer.png"],
]


def _font(size: int, bold: bool = True):
    for p in (
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def _rounded(im: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=radius, fill=255)
    out = im.convert("RGBA").copy()
    out.putalpha(mask)
    return out


def main():
    W, H = 1000, 360
    img = Image.new("RGBA", (W, H), PINK + (255,))
    band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(band).polygon([(0, H), (0, int(H * 0.72)), (W, int(H * 0.38)), (W, H)], fill=PINK_DARK + (110,))
    img.alpha_composite(band)

    d = ImageDraw.Draw(img)
    tx, ty = 44, 70
    tile, gap = 94, 9
    gx = W - 22 - (5 * tile + 4 * gap)
    gy = (H - (2 * tile + gap)) // 2
    max_text_w = gx - tx - 18

    def fit(text, start_size, min_size, bold=True):
        size = start_size
        font = _font(size, bold)
        while size > min_size:
            box = d.textbbox((0, 0), text, font=font)
            if box[2] - box[0] <= max_text_w:
                break
            size -= 2
            font = _font(size, bold)
        return font

    title = "Lolka X Deck"
    sub1 = "StreamController page"
    sub2 = "10 actions for your deck"
    title_font = fit(title, 80, 48, True)
    sub_font = fit(sub2, 30, 18, False)
    tb = d.textbbox((0, 0), title, font=title_font)
    title_h = tb[3] - tb[1]
    d.text((tx + 5, ty + 5), title, font=title_font, fill=PINK_DARK + (255,))
    d.text((tx, ty), title, font=title_font, fill=(255, 255, 255, 255))
    sy = ty + title_h + 30
    d.text((tx + 4, sy + 4), sub1, font=sub_font, fill=PINK_DARK + (255,))
    d.text((tx, sy), sub1, font=sub_font, fill=(255, 255, 255, 255))
    sy2 = sy + (sub_font.size + 12)
    d.text((tx + 4, sy2 + 4), sub2, font=sub_font, fill=PINK_DARK + (255,))
    d.text((tx, sy2), sub2, font=sub_font, fill=(255, 255, 255, 255))
    for row, icons in enumerate(ICONS):
        for col, name in enumerate(icons):
            src = Image.open(os.path.join(ASSETS, name)).convert("RGBA").resize((tile, tile), Image.Resampling.LANCZOS)
            icon = _rounded(src, 18)
            x = gx + col * (tile + gap)
            y = gy + row * (tile + gap)
            shadow = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
            ImageDraw.Draw(shadow).rounded_rectangle([0, 0, tile - 1, tile - 1], radius=18, fill=(0, 0, 0, 70))
            img.alpha_composite(shadow, (x + 3, y + 3))
            img.alpha_composite(icon, (x, y))

    img.convert("RGB").save(OUT)
    print("wrote", OUT, img.size)


if __name__ == "__main__":
    main()
