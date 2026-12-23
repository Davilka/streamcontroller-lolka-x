#!/usr/bin/env python3
"""Regenerate the Lolka X icon set.

The original icon set was inherited from DiscordSC and carried the Discord
logo watermark (plus Discord's blurple).  This script replaces the watermark
with the Lolka X mascot silhouette, swaps the blurple brand colour for Lolka
pink, rebuilds the server-status badge icons, the selector icon and the store
thumbnail.  Functional glyphs and state colours (red = muted/deafened,
green = active, grey = disconnected) are kept intact.

Usage:  python3 tools/generate_icons.py [--check]
        --check : render to a temp directory and write a contact sheet instead
                  of modifying assets/.
"""
from __future__ import annotations

import math
import os
import sys
from collections import Counter

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
TOOLS = os.path.join(ROOT, "tools")
MASCOT_MASK = os.path.join(TOOLS, "lolka_mascot_mask.png")

LOLKA_PINK = (253, 87, 168)
LOLKA_PINK_DARK = (205, 56, 128)
BLURPLE = (88, 101, 242)
BLURPLE_DARK = (54, 72, 241)
BLURPLE_LIGHT = (190, 196, 255)
LOLKA_PINK_LIGHT = (255, 196, 226)


def _lum(rgb) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _load_mascot():
    m = Image.open(MASCOT_MASK).convert("RGBA")
    return m.crop(m.getbbox())


MASCOT = _load_mascot()


def _mascot_layer(target_w: int | None = None, target_h: int | None = None,
                  color=(255, 255, 255), opacity: int = 255) -> Image.Image:
    m = MASCOT
    scale = 1.0
    if target_w is not None:
        scale = min(scale, target_w / m.width) if False else target_w / m.width
    if target_h is not None:
        s_h = target_h / m.height
        scale = min(scale, s_h) if target_w is not None else s_h
    w = max(1, int(round(m.width * scale)))
    h = max(1, int(round(m.height * scale)))
    m = m.resize((w, h), Image.Resampling.LANCZOS)
    layer = Image.new("RGBA", (w, h), tuple(color) + (0,))
    alpha = m.getchannel("A")
    if opacity != 255:
        alpha = alpha.point(lambda v: int(v * opacity / 255))
    layer.putalpha(alpha)
    return layer


def _paste_center(canvas: Image.Image, layer: Image.Image, cx: float, cy: float, dx: float = 0, dy: float = 0):
    x = int(round(cx - layer.width / 2 + dx))
    y = int(round(cy - layer.height / 2 + dy))
    canvas.paste(layer, (x, y), layer)


def _most_common(im: Image.Image, min_count: int):
    arr = np.array(im.convert("RGBA"))
    flat = [tuple(p) for p in arr.reshape(-1, 4)]
    counts = Counter(flat)
    return [(c, n) for c, n in counts.most_common() if n >= min_count]


def _map_bg(bg):
    if bg[:3] == BLURPLE:
        return LOLKA_PINK
    return bg[:3]


def _map_wm(bg, wm):
    if wm is None:
        return None
    if bg[:3] == BLURPLE or wm[:3] == BLURPLE_DARK:
        return LOLKA_PINK_DARK
    return wm[:3]


def _replace_watermark(im: Image.Image, bg, wm, bg_new, wm_new) -> Image.Image:
    """Extract glyph layer (un-blending it from bg/wm) and redraw over Lolka mascot."""
    arr = np.array(im.convert("RGBA")).astype(np.float32)
    rgb = arr[..., :3]
    a0 = arr[..., 3]
    bgv = np.array(bg[:3], dtype=np.float32)
    wmv = np.array(wm[:3], dtype=np.float32) if wm is not None else bgv
    dbg = ((rgb - bgv) ** 2).sum(-1)
    dwm = ((rgb - wmv) ** 2).sum(-1)
    base = np.where((dbg <= dwm)[..., None], bgv, wmv)

    d = 255.0 - base
    ratio = np.where(d >= 12.0, (rgb - base) / np.maximum(d, 1.0), 0.0)
    alpha = np.clip(ratio.max(-1), 0.0, 1.0)
    diff = rgb - base
    # ignore tiny noise around the flat base colours
    alpha = np.where(diff.max(-1) <= 5.0, 0.0, alpha)
    safe = np.maximum(alpha, 1e-3)[..., None]
    glyph_rgb = np.clip(base + diff / safe, 0.0, 255.0)
    glyph_rgb = np.where((alpha > 0)[..., None], glyph_rgb, 0.0)
    glyph = np.concatenate([glyph_rgb, (alpha * 255.0)[..., None]], axis=-1).astype(np.uint8)

    canvas = Image.new("RGBA", im.size, tuple(bg_new) + (255,))
    # mascot watermark: bottom-left, slightly cropped at the bottom like the original
    w = int(im.width * 0.70)
    layer = _mascot_layer(target_w=w, color=wm_new)
    x = int(im.width * 0.10) - 25  # shifted 25 px left of the original placement
    y = im.height - layer.height + int(im.height * 0.04)
    canvas.paste(layer, (x, y), layer)

    glyph_img = Image.fromarray(glyph, "RGBA")
    canvas.alpha_composite(glyph_img)
    # keep original transparency where the source had it
    if (a0 < 255).any():
        alpha_out = np.minimum(np.array(canvas.getchannel("A")), a0.astype(np.uint8))
        canvas.putalpha(Image.fromarray(alpha_out))
    return canvas


def _process_flat_icon(im: Image.Image) -> Image.Image:
    common = _most_common(im, 400)
    if not common:
        return im
    bg = common[0][0]
    bg_l = _lum(bg[:3])
    wm = None
    for c, n in common[1:]:
        if c[3] > 200 and n >= 1500 and _lum(c[:3]) < bg_l - 12:
            wm = c
            break
    bg_new = _map_bg(bg)
    wm_new = _map_wm(bg, wm) or tuple(int(v * 0.72) for v in bg_new)
    return _replace_watermark(im, bg, wm, bg_new, wm_new)


def _circle_mask(size: int, bbox, supersample: int = 4) -> Image.Image:
    w, h = size
    big = Image.new("L", (w * supersample, h * supersample), 0)
    d = ImageDraw.Draw(big)
    x0, y0, x1, y1 = bbox
    d.ellipse([x0 * supersample, y0 * supersample, (x1 + 1) * supersample, (y1 + 1) * supersample], fill=255)
    return big.resize((w, h), Image.Resampling.LANCZOS)


def _process_status_icon(im: Image.Image, disconnected: bool) -> Image.Image:
    common = _most_common(im, 1000)
    bg = common[0][0]
    light = common[1][0]
    bg_new = _map_bg(bg)
    # circle bounds from non-background pixels
    arr = np.array(im.convert("RGBA")).astype(np.int32)
    nonbg = np.abs(arr[..., :3] - np.array(bg[:3], dtype=np.int32)).sum(-1) > 30
    ys, xs = np.where(nonbg)
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
    w, h = im.size
    cmask = _circle_mask((w, h), bbox)

    canvas = Image.new("RGBA", (w, h), tuple(bg_new) + (255,))
    circle = Image.new("RGBA", (w, h), tuple(light[:3]) + (0,))
    circle.putalpha(cmask)
    canvas.alpha_composite(circle)

    # mascot (cut out of the circle, filled with the background colour)
    d = bbox[2] - bbox[0] + 1
    m = _mascot_layer(target_w=int(d * 0.60), color=bg_new)
    cx = (bbox[0] + bbox[2]) / 2
    cy = (bbox[1] + bbox[3]) / 2
    _paste_center(canvas, m, cx, cy, dy=d * 0.02)
    return canvas


def _process_action_server_status(im: Image.Image) -> Image.Image:
    w, h = im.size
    bbox = (0, 0, w - 1, h - 1)
    cmask = _circle_mask((w, h), bbox)
    canvas = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    white = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    white.putalpha(cmask)
    canvas.alpha_composite(white)

    # cut the mascot out: alpha = circle_alpha * (1 - mascot_alpha)
    m = _mascot_layer(target_w=int(w * 0.58), color=(255, 255, 255))
    mmask = Image.new("L", (w, h), 0)
    x = int(w / 2 - m.width / 2)
    y = int(h / 2 - m.height / 2 + h * 0.02)
    mmask.paste(m.getchannel("A"), (x, y))
    c = np.array(canvas.getchannel("A")).astype(np.float32)
    k = np.array(mmask).astype(np.float32) / 255.0
    out_a = c * (1.0 - k)
    canvas.putalpha(Image.fromarray(np.clip(out_a, 0, 255).astype(np.uint8)))
    # force white rgb
    r, g, b, a = canvas.split()
    canvas = Image.merge("RGBA", (Image.new("L", (w, h), 255), Image.new("L", (w, h), 255),
                                 Image.new("L", (w, h), 255), a))
    return canvas


def _process_selector_icon(im: Image.Image) -> Image.Image:
    w, h = im.size
    canvas = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    m = _mascot_layer(target_h=int(h * 0.95), color=(255, 255, 255))
    _paste_center(canvas, m, w / 2, h / 2)
    return canvas


def _process_badge(im: Image.Image) -> Image.Image:
    arr = np.array(im.convert("RGBA"))
    mapping = {
        BLURPLE: LOLKA_PINK,
        BLURPLE_DARK: LOLKA_PINK_DARK,
        BLURPLE_LIGHT: LOLKA_PINK_LIGHT,
    }
    rgb = arr[..., :3].astype(np.int32)
    for src, dst in mapping.items():
        m = (rgb == np.array(src, dtype=np.int32)).all(-1)
        arr[m, :3] = dst
    return Image.fromarray(arr, "RGBA")


def _font(size: int, bold: bool = True):
    candidates = [
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def _make_thumbnail() -> Image.Image:
    W, H = 1000, 360
    img = Image.new("RGBA", (W, H), LOLKA_PINK + (255,))
    # subtle darker band for depth
    band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    bd.polygon([(0, H), (0, int(H * 0.72)), (W, int(H * 0.38)), (W, H)], fill=LOLKA_PINK_DARK + (110,))
    img.alpha_composite(band)

    m = _mascot_layer(target_h=int(H * 0.72), color=(255, 255, 255))
    _paste_center(img, m, 200, H / 2, dy=8)

    d = ImageDraw.Draw(img)
    tx, ty = 380, 40
    max_title_w = W - tx - 36
    title_size = 168
    title_font = _font(title_size)
    while title_size > 80:
        title_font = _font(title_size)
        box = d.textbbox((0, 0), "Lolka X", font=title_font)
        if box[2] - box[0] <= max_title_w:
            break
        title_size -= 4
    title_box = d.textbbox((0, 0), "Lolka X", font=title_font)
    title_h = title_box[3] - title_box[1]
    sub_font = _font(44, bold=False)
    sub_y = ty + title_h + 28
    d.text((tx + 6, ty + 6), "Lolka X", font=title_font, fill=LOLKA_PINK_DARK + (255,))
    d.text((tx, ty), "Lolka X", font=title_font, fill=(255, 255, 255, 255))
    d.text((tx + 5, sub_y + 5), "StreamController plugin", font=sub_font, fill=LOLKA_PINK_DARK + (255,))
    d.text((tx, sub_y), "StreamController plugin", font=sub_font, fill=(255, 255, 255, 255))
    return img


def main():
    check = "--check" in sys.argv
    src_dir = ASSETS
    if "--source" in sys.argv:
        src_dir = sys.argv[sys.argv.index("--source") + 1]
    out_dir = None
    if check:
        out_dir = "/tmp/opencode/lolka_icons_out"
        os.makedirs(out_dir, exist_ok=True)

    def out_path(name: str) -> str:
        return os.path.join(out_dir, name) if out_dir else os.path.join(ASSETS, name)

    specials = {
        "server_status.png": lambda im: _process_status_icon(im, False),
        "server_status_disconnected.png": lambda im: _process_status_icon(im, True),
        "action-server-status.png": _process_action_server_status,
        "icon.png": _process_selector_icon,
        "thumbnail.png": lambda im: _make_thumbnail(),
    }
    badges = {"user_count_badge.png", "user_count_over_100.png", "user_count_over_1000.png"}
    # action-*.png are plain white glyphs on transparency (no Discord mark) — keep as is
    skipped_prefixes = ("action-",)

    for name in sorted(os.listdir(src_dir)):
        if not name.endswith(".png"):
            continue
        path = os.path.join(src_dir, name)
        im = Image.open(path).convert("RGBA")
        if name in specials:
            new = specials[name](im)
        elif name in badges:
            new = _process_badge(im)
        elif name.startswith(skipped_prefixes):
            continue
        elif im.size == (256, 256):
            new = _process_flat_icon(im)
        else:
            continue
        new.save(out_path(name))
        print("wrote", name, new.size)

    thumb = Image.open(out_path("thumbnail.png"))
    thumb.save(os.path.join(ROOT, "store", "Thumbnail.png") if not check else os.path.join(out_dir, "Thumbnail.png"))

    if check:
        # contact sheet
        files = sorted(f for f in os.listdir(out_dir) if f.endswith(".png") and f != "thumbnail.png" and f != "Thumbnail.png")
        cols, cell = 6, 200
        rows = math.ceil(len(files) / cols)
        sheet = Image.new("RGBA", (cols * cell, rows * (cell + 18)), (90, 90, 90, 255))
        dd = ImageDraw.Draw(sheet)
        for i, f in enumerate(files):
            im = Image.open(os.path.join(out_dir, f))
            im.thumbnail((cell - 8, cell - 8))
            x = (i % cols) * cell + (cell - im.width) // 2
            y = (i // cols) * (cell + 18) + (cell - im.height) // 2
            sheet.alpha_composite(im, (x, y))
            dd.text(((i % cols) * cell + 4, (i // cols) * (cell + 18) + cell + 2), f"{f} {Image.open(os.path.join(out_dir, f)).size}",
                    fill=(255, 255, 255, 255))
        sheet.convert("RGB").save(os.path.join(out_dir, "sheet.png"))
        print("check sheet:", os.path.join(out_dir, "sheet.png"))
    else:
        thumb.save(os.path.join(ROOT, "store", "Thumbnail.png"))
        print("done")


if __name__ == "__main__":
    main()
