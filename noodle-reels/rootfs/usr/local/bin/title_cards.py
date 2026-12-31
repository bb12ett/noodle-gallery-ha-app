#!/usr/bin/env python3
"""16 distinct animated MP4 title-card generators for Noodle Reels.

Renders crisp per-frame motion graphics in pure Python + Pillow (zero browser bloat)
and pipes raw RGB frames straight into FFmpeg (supporting VAAPI / QSV / libx264).
"""

from __future__ import annotations

import io
import math
import random
import subprocess
import textwrap
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

FPS = 30

FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
FONT_REG_CANDIDATES = [
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

ALL_STYLES = [
    "globe_zoom",
    "photo_wall",
    "polaroid_stack",
    "split_collage",
    "spotlight_filmstrip",
    "hero_blur",
    "ken_burns_duo",
    "aperture_iris",
    "floating_cards",
    "horizon_dawn",
    "calendar_flip",
    "bokeh_dream",
    "postcard_stamp",
    "radial_burst",
    "kinetic_type",
    "curtain_reveal",
]

STYLE_BY_KIND: dict[str, list[str]] = {
    "trip": ["globe_zoom", "postcard_stamp", "photo_wall", "split_collage", "floating_cards", "horizon_dawn", "hero_blur", "ken_burns_duo"],
    "holiday": ["bokeh_dream", "postcard_stamp", "calendar_flip", "polaroid_stack", "spotlight_filmstrip", "curtain_reveal", "hero_blur"],
    "season": ["horizon_dawn", "curtain_reveal", "spotlight_filmstrip", "photo_wall", "bokeh_dream", "kinetic_type", "hero_blur"],
    "event": ["radial_burst", "calendar_flip", "photo_wall", "split_collage", "kinetic_type", "floating_cards", "aperture_iris"],
    "weekly": ["split_collage", "calendar_flip", "floating_cards", "polaroid_stack", "hero_blur", "ken_burns_duo"],
    "monthly": ["calendar_flip", "split_collage", "photo_wall", "floating_cards", "spotlight_filmstrip", "kinetic_type"],
    "yearly": ["photo_wall", "kinetic_type", "curtain_reveal", "spotlight_filmstrip", "bokeh_dream", "aperture_iris"],
    "person": ["polaroid_stack", "floating_cards", "aperture_iris", "hero_blur", "ken_burns_duo", "bokeh_dream"],
    "together": ["ken_burns_duo", "polaroid_stack", "bokeh_dream", "floating_cards", "horizon_dawn", "hero_blur"],
    "pets": ["radial_burst", "polaroid_stack", "floating_cards", "photo_wall", "aperture_iris", "split_collage"],
    "favourites": ["spotlight_filmstrip", "aperture_iris", "curtain_reveal", "bokeh_dream", "kinetic_type", "hero_blur"],
    "throwback": ["polaroid_stack", "postcard_stamp", "kinetic_type", "spotlight_filmstrip", "calendar_flip", "photo_wall"],
    "theme": ["horizon_dawn", "split_collage", "kinetic_type", "aperture_iris", "radial_burst", "floating_cards"],
    "album": ALL_STYLES,
}


def pick_style(reel_kind: str, recent_styles: list[str]) -> str:
    pool = STYLE_BY_KIND.get(reel_kind, ALL_STYLES)
    fresh = [s for s in pool if s not in recent_styles[-5:]]
    if not fresh:
        fresh = [s for s in ALL_STYLES if s not in recent_styles[-5:]] or list(pool)
    return random.choice(fresh)


def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = FONT_BOLD_CANDIDATES if bold else FONT_REG_CANDIDATES
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _cover(img: Image.Image, w: int, h: int, zoom: float = 1.0) -> Image.Image:
    iw, ih = img.size
    if iw <= 0 or ih <= 0:
        return Image.new("RGB", (w, h), (15, 23, 42))
    scale = max(w / iw, h / ih) * max(1.0, zoom)
    nw, nh = max(w, int(round(iw * scale))), max(h, int(round(ih * scale)))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    x0 = (nw - w) // 2
    y0 = (nh - h) // 2
    return resized.crop((x0, y0, x0 + w, y0 + h))


def _load_images(raw_list: list[bytes], w: int, h: int) -> list[Image.Image]:
    imgs: list[Image.Image] = []
    for data in raw_list:
        try:
            im = Image.open(io.BytesIO(data)).convert("RGB")
            imgs.append(im)
        except Exception:
            continue
    if not imgs:
        grad = Image.new("RGB", (w, h), (15, 23, 42))
        d = ImageDraw.Draw(grad)
        for y in range(h):
            t = y / max(1, h - 1)
            d.line([(0, y), (w, y)], fill=(int(15 + 30 * t), int(23 + 45 * t), int(42 + 70 * t)))
        imgs.append(grad)
    return imgs


def _wrap(title: str, w: int) -> list[str]:
    max_chars = 14 if w < 1400 else 24
    return textwrap.wrap(title.strip(), width=max_chars)[:3] or [title.strip()]


def _draw_centered_text(
    base: Image.Image,
    title: str,
    subtitle: str,
    badge: str,
    progress: float,
    y_center: float | None = None,
    accent: tuple[int, int, int] = (251, 191, 36),
    pill: bool = False,
) -> None:
    w, h = base.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    a_title = int(255 * _ease_out(min(1.0, progress / 0.45)))
    a_bar = int(255 * _ease_out(max(0.0, min(1.0, (progress - 0.15) / 0.35))))
    a_sub = int(255 * _ease_out(max(0.0, min(1.0, (progress - 0.25) / 0.4))))
    slide = int((1.0 - _ease_out(min(1.0, progress / 0.55))) * (48 if w < 1400 else 36))

    lines = _wrap(title, w)
    t_size = 78 if w < 1400 else 86
    s_size = 34 if w < 1400 else 36
    b_size = 24 if w < 1400 else 26
    f_title = _font(t_size, bold=True)
    f_sub = _font(s_size, bold=False)
    f_badge = _font(b_size, bold=True)

    line_h = int(t_size * 1.18)
    total_th = len(lines) * line_h
    yc = int(h * 0.52 if y_center is None else y_center) + slide

    max_lw = max(draw.textlength(ln, font=f_title) for ln in lines)
    if pill and a_title > 5:
        pad_x, pad_y = 48, 36
        bx0 = w // 2 - int(max_lw // 2) - pad_x
        bx1 = w // 2 + int(max_lw // 2) + pad_x
        by0 = yc - total_th // 2 - pad_y - (44 if badge else 0)
        by1 = yc + total_th // 2 + pad_y + 72
        draw.rounded_rectangle(
            [bx0, by0, bx1, by1],
            radius=32,
            fill=(15, 23, 42, int(a_title * 0.78)),
            outline=(*accent, int(a_title * 0.55)),
            width=3,
        )

    if badge and a_title > 5:
        bt = badge.upper()
        bw = draw.textlength(bt, font=f_badge)
        px0 = w // 2 - int(bw // 2) - 22
        px1 = w // 2 + int(bw // 2) + 22
        py0 = yc - total_th // 2 - 64
        py1 = py0 + 44
        draw.rounded_rectangle([px0, py0, px1, py1], radius=22, fill=(*accent, int(a_title * 0.92)))
        draw.text((w // 2, (py0 + py1) // 2), bt, font=f_badge, fill=(15, 23, 42, a_title), anchor="mm")

    cur_y = yc - total_th // 2 + line_h // 2
    for ln in lines:
        draw.text((w // 2 + 3, cur_y + 4), ln, font=f_title, fill=(0, 0, 0, int(a_title * 0.65)), anchor="mm")
        draw.text((w // 2, cur_y), ln, font=f_title, fill=(255, 255, 255, a_title), anchor="mm")
        cur_y += line_h

    if a_bar > 5:
        bar_w = int((140 if w < 1400 else 180) * _ease_out(max(0.0, min(1.0, (progress - 0.15) / 0.4))))
        by = yc + total_th // 2 + 18
        draw.rounded_rectangle([w // 2 - bar_w // 2, by, w // 2 + bar_w // 2, by + 6], radius=3, fill=(*accent, a_bar))

    if subtitle and a_sub > 5:
        sy = yc + total_th // 2 + 54
        draw.text((w // 2 + 2, sy + 2), subtitle, font=f_sub, fill=(0, 0, 0, int(a_sub * 0.65)), anchor="mm")
        draw.text((w // 2, sy), subtitle, font=f_sub, fill=(226, 232, 240, a_sub), anchor="mm")

    base.paste(Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB"))


def _apply_vignette(img: Image.Image, strength: float = 0.55) -> Image.Image:
    w, h = img.size
    mask = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(mask)
    for y in range(0, h, 8):
        t = abs((y / max(1, h - 1)) - 0.5) * 2.0
        alpha = int(255 * strength * (0.28 + 0.72 * (t ** 1.4)))
        d.rectangle([0, y, w, y + 8], fill=(8, 12, 24, alpha))
    return Image.alpha_composite(img.convert("RGBA"), mask).convert("RGB")


def _fade_edges(img: Image.Image, fi: int, total: int) -> Image.Image:
    # No fade-in from black on frame 0 so Noodle Gallery / Immich video thumbnails are never black!
    fade_out = min(1.0, (total - 1 - fi) / 14.0)
    mult = max(0.0, fade_out)
    if mult >= 0.999:
        return img
    return ImageEnhance.Brightness(img).enhance(mult)


# ---------------------------------------------------------------------------
# 16 Animated Style Renderers
# ---------------------------------------------------------------------------

def _style_hero_blur(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    hero = ctx["imgs"][0]
    frame = _cover(hero, w, h, zoom=1.0 + 0.08 * p)
    frame = _apply_vignette(ImageEnhance.Brightness(frame).enhance(0.72), 0.62)
    _draw_centered_text(frame, ctx["title"], ctx["subtitle"], f"{ctx['count']} MOMENTS", p, accent=(251, 191, 36))
    return frame


def _style_photo_wall(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    cols, rows = (3, 4) if w < 1400 else (4, 3)
    gap = 12
    cw = (w - gap * (cols + 1)) // cols
    ch = (h - gap * (rows + 1)) // rows
    canvas = Image.new("RGB", (w, h), (10, 14, 24))
    drift = int(p * 26)
    imgs = ctx["imgs"]
    tiles = ctx["tiles_wall"]
    for r in range(rows):
        for c in range(cols):
            idx = r * cols + c
            appear = _ease_out(max(0.0, min(1.0, (p - idx * 0.03) / 0.35)))
            if appear <= 0.02:
                continue
            tile = tiles[idx % len(tiles)]
            tw = max(4, int(cw * (0.86 + 0.14 * appear)))
            th = max(4, int(ch * (0.86 + 0.14 * appear)))
            x = gap + c * (cw + gap) + (cw - tw) // 2
            y = gap + r * (ch + gap) + (ch - th) // 2 + (drift if c % 2 == 0 else -drift) // 2
            t_img = tile.resize((tw, th), Image.Resampling.BILINEAR)
            if appear < 0.99:
                t_img = ImageEnhance.Brightness(t_img).enhance(appear)
            canvas.paste(t_img, (x, y))
    canvas = ImageEnhance.Brightness(canvas).enhance(1.0 - 0.42 * _ease_out(min(1.0, p * 1.4)))
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], f"{ctx['count']} MOMENTS", p, accent=(56, 189, 248), pill=True)
    return canvas


def _style_polaroid_stack(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (28, 25, 23))
    bg = _cover(ctx["imgs"][0], w, h, zoom=1.05).filter(ImageFilter.GaussianBlur(28))
    canvas = Image.blend(canvas, ImageEnhance.Brightness(bg).enhance(0.45), 0.75)

    n = min(4, len(ctx["imgs"]))
    specs = [(-11, -0.14, -0.12), (9, 0.16, -0.05), (-6, -0.10, 0.04), (4, 0.06, -0.02)]
    pw = int(w * (0.56 if w < 1400 else 0.28))
    ph = int(pw * 1.05)
    for i in range(n):
        t = _ease_out(max(0.0, min(1.0, (p - i * 0.10) / 0.35)))
        if t <= 0.01:
            continue
        ang, ox, oy = specs[i % len(specs)]
        card = Image.new("RGBA", (pw + 34, ph + 90), (248, 246, 240, 255))
        pic = _cover(ctx["imgs"][i], pw, ph)
        card.paste(pic, (17, 17))
        rot = card.rotate(ang + (1 - t) * 14, expand=True, resample=Image.Resampling.BICUBIC)
        cx = int(w * (0.5 + ox)) - rot.width // 2
        cy = int(h * (0.34 + oy) - (1 - t) * 260) - rot.height // 2
        shadow = Image.new("RGBA", rot.size, (0, 0, 0, 110))
        canvas_rgba = canvas.convert("RGBA")
        canvas_rgba.alpha_composite(shadow, (cx + 10, cy + 14))
        canvas_rgba.alpha_composite(rot, (cx, cy))
        canvas = canvas_rgba.convert("RGB")
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "", p, y_center=h * 0.76, accent=(251, 146, 60), pill=True)
    return canvas


def _style_split_collage(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (15, 23, 42))
    strips = 3
    if w < 1400:
        sh = h // strips
        for i in range(strips):
            t = _ease_out(max(0.0, min(1.0, (p - i * 0.08) / 0.42)))
            pic = _cover(ctx["imgs"][i % len(ctx["imgs"])], w, sh - 8, zoom=1.0 + 0.05 * p)
            x = int((1 - t) * (w if i % 2 == 0 else -w))
            canvas.paste(pic, (x, i * sh + 4))
    else:
        sw = w // strips
        for i in range(strips):
            t = _ease_out(max(0.0, min(1.0, (p - i * 0.08) / 0.42)))
            pic = _cover(ctx["imgs"][i % len(ctx["imgs"])], sw - 8, h, zoom=1.0 + 0.05 * p)
            y = int((1 - t) * (h if i % 2 == 0 else -h))
            canvas.paste(pic, (i * sw + 4, y))
    canvas = ImageEnhance.Brightness(canvas).enhance(0.76)
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], f"{ctx['count']} MOMENTS", p, accent=(244, 114, 182), pill=True)
    return canvas


def _style_spotlight_filmstrip(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (12, 12, 16))
    strip_h = int(h * (0.30 if w < 1400 else 0.44))
    strip_y = (h - strip_h) // 2
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, strip_y - 36, w, strip_y + strip_h + 36], fill=(24, 24, 30))
    for sx in range(0, w + 48, 48):
        ox = (sx - int(p * 180)) % (w + 48) - 24
        draw.rounded_rectangle([ox, strip_y - 26, ox + 26, strip_y - 10], radius=4, fill=(63, 63, 70))
        draw.rounded_rectangle([ox, strip_y + strip_h + 10, ox + 26, strip_y + strip_h + 26], radius=4, fill=(63, 63, 70))
    fw = int(strip_h * 0.85)
    scroll = int(p * (fw + 18) * 1.4)
    for i in range(6):
        x = i * (fw + 18) - scroll + 40
        if x + fw < 0 or x > w:
            continue
        pic = _cover(ctx["imgs"][i % len(ctx["imgs"])], fw, strip_h)
        canvas.paste(pic, (x, strip_y))
    canvas = _apply_vignette(ImageEnhance.Brightness(canvas).enhance(0.68), 0.7)
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "FILM REEL", p, accent=(251, 191, 36))
    return canvas


def _style_globe_zoom(ctx: dict) -> Image.Image:
    """Animated dark-mode wireframe globe with glowing great-circle route arc & pin."""
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (7, 13, 28))
    draw = ImageDraw.Draw(canvas, "RGBA")

    # Starfield backdrop
    for sx, sy, sr in ctx["stars"]:
        draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(203, 213, 225, 110))

    home = ctx.get("home_coords") or (51.51, -0.13)
    dest = ctx.get("dest_coords") or (28.1, -15.4)
    lat1, lon1 = home
    lat2, lon2 = dest
    # Smoothly interpolate view center from home toward destination
    t_cam = _ease_in_out(min(1.0, p / 0.75))
    c_lat = lat1 + (lat2 - lat1) * t_cam
    c_lon = lon1 + (lon2 - lon1) * t_cam
    base_r = int(min(w, h) * 0.36)
    r = int(base_r * (0.95 + 0.30 * t_cam))
    cx, cy = w // 2, int(h * (0.37 if w < 1400 else 0.44))

    # Globe sphere glow + fill
    draw.ellipse([cx - r - 18, cy - r - 18, cx + r + 18, cy + r + 18], fill=(14, 165, 233, 35))
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(15, 28, 56, 255), outline=(56, 189, 248, 170), width=3)

    def proj(lat: float, lon: float) -> tuple[float, float, bool]:
        phi = math.radians(lat)
        lam = math.radians(lon - c_lon)
        phi0 = math.radians(c_lat)
        cos_c = math.sin(phi0) * math.sin(phi) + math.cos(phi0) * math.cos(phi) * math.cos(lam)
        x = cx + r * math.cos(phi) * math.sin(lam)
        y = cy - r * (math.cos(phi0) * math.sin(phi) - math.sin(phi0) * math.cos(phi) * math.cos(lam))
        return x, y, cos_c > 0

    # Latitude & longitude grid lines
    for glat in range(-60, 75, 20):
        pts = []
        for glon in range(-180, 185, 10):
            x, y, vis = proj(glat, glon)
            if vis:
                pts.append((x, y))
            elif len(pts) > 1:
                draw.line(pts, fill=(56, 189, 248, 55), width=2)
                pts = []
        if len(pts) > 1:
            draw.line(pts, fill=(56, 189, 248, 55), width=2)
    for glon in range(-180, 180, 20):
        pts = []
        for glat in range(-80, 85, 8):
            x, y, vis = proj(glat, glon)
            if vis:
                pts.append((x, y))
            elif len(pts) > 1:
                draw.line(pts, fill=(56, 189, 248, 55), width=2)
                pts = []
        if len(pts) > 1:
            draw.line(pts, fill=(56, 189, 248, 55), width=2)

    # Animated great-circle route arc
    arc_steps = 40
    max_step = max(1, int(arc_steps * _ease_out(min(1.0, p / 0.65))))
    arc_pts = []
    for k in range(max_step + 1):
        f = k / arc_steps
        la = lat1 + (lat2 - lat1) * f
        lo = lon1 + (lon2 - lon1) * f
        x, y, vis = proj(la, lo)
        if vis:
            lift = math.sin(f * math.pi) * (r * 0.16)
            arc_pts.append((x, y - lift))
    if len(arc_pts) > 1:
        draw.line(arc_pts, fill=(251, 191, 36, 235), width=5)

    hx, hy, hvis = proj(lat1, lon1)
    if hvis:
        draw.ellipse([hx - 7, hy - 7, hx + 7, hy + 7], fill=(148, 163, 184, 255))
    dx, dy, dvis = proj(lat2, lon2)
    if dvis:
        pulse = 12 + int(16 * ((p * 2.5) % 1.0))
        draw.ellipse([dx - pulse, dy - pulse, dx + pulse, dy + pulse], outline=(251, 191, 36, 160), width=3)
        draw.ellipse([dx - 10, dy - 10, dx + 10, dy + 10], fill=(251, 191, 36, 255), outline=(255, 255, 255, 255), width=2)

    # Small floating preview photo circle in bottom corner after arrival
    if p > 0.35 and ctx["imgs"]:
        pa = _ease_out((p - 0.35) / 0.4)
        ds = int(min(w, h) * 0.18)
        thumb = _cover(ctx["imgs"][0], ds, ds)
        mask = Image.new("L", (ds, ds), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, ds, ds], fill=int(255 * pa))
        tx, ty = w - ds - 54, h - ds - 64
        draw.ellipse([tx - 4, ty - 4, tx + ds + 4, ty + ds + 4], outline=(251, 191, 36, int(220 * pa)), width=3)
        canvas.paste(thumb, (tx, ty), mask)

    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "TRIP", p, y_center=h * (0.74 if w < 1400 else 0.78), accent=(56, 189, 248))
    return canvas


def _style_ken_burns_duo(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    a = _cover(ctx["imgs"][0], w, h, zoom=1.0 + 0.08 * p)
    b = _cover(ctx["imgs"][min(1, len(ctx["imgs"]) - 1)], w, h, zoom=1.08 - 0.08 * p)
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    split = int(w * (0.45 + 0.10 * _ease_in_out(p)))
    d.polygon([(split - 90, 0), (w, 0), (w, h), (split + 90, h)], fill=255)
    canvas = Image.composite(b, a, mask)
    ImageDraw.Draw(canvas).line([(split - 90, 0), (split + 90, h)], fill=(251, 191, 36), width=8)
    canvas = _apply_vignette(ImageEnhance.Brightness(canvas).enhance(0.75), 0.55)
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "", p, accent=(251, 191, 36), pill=True)
    return canvas


def _style_aperture_iris(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (10, 12, 18))
    hero = _cover(ctx["imgs"][0], w, h, zoom=1.06 - 0.06 * p)
    rad = int(math.hypot(w, h) * 0.62 * _ease_out(min(1.0, p / 0.55)))
    mask = Image.new("L", (w, h), 0)
    cx, cy = w // 2, h // 2
    ImageDraw.Draw(mask).ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=255)
    canvas = Image.composite(hero, canvas, mask)
    d = ImageDraw.Draw(canvas, "RGBA")
    if 20 < rad < max(w, h):
        d.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=(251, 191, 36, 220), width=6)
    canvas = _apply_vignette(ImageEnhance.Brightness(canvas).enhance(0.75), 0.6)
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "HIGHLIGHTS", p, accent=(251, 191, 36))
    return canvas


def _style_floating_cards(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    bg = _cover(ctx["imgs"][0], w, h, zoom=1.04).filter(ImageFilter.GaussianBlur(26))
    canvas = ImageEnhance.Brightness(bg).enhance(0.45).convert("RGBA")
    cw, ch = int(w * (0.40 if w < 1400 else 0.22)), int(h * (0.24 if w < 1400 else 0.36))
    pos = [
        (0.24, 0.24, 1.0),
        (0.76, 0.28, -0.8),
        (0.26, 0.78, -0.7),
        (0.74, 0.76, 0.9),
    ]
    for i, (fx, fy, dir_) in enumerate(pos):
        t = _ease_out(max(0.0, min(1.0, (p - i * 0.08) / 0.45)))
        bob = math.sin(p * math.pi * 2 + i) * 10
        x = int(w * fx) - cw // 2
        y = int(h * fy + bob + (1 - t) * 80 * dir_) - ch // 2
        pic = _cover(ctx["imgs"][i % len(ctx["imgs"])], cw, ch).convert("RGBA")
        mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, cw, ch], radius=24, fill=int(240 * t))
        border = Image.new("RGBA", (cw + 6, ch + 6), (0, 0, 0, 0))
        ImageDraw.Draw(border).rounded_rectangle([0, 0, cw + 5, ch + 5], radius=26, outline=(255, 255, 255, int(190 * t)), width=3)
        canvas.alpha_composite(border, (x - 3, y - 3))
        canvas.paste(pic, (x, y), mask)
    out = canvas.convert("RGB")
    _draw_centered_text(out, ctx["title"], ctx["subtitle"], "", p, accent=(56, 189, 248), pill=True)
    return out


def _style_horizon_dawn(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (15, 23, 42))
    d = ImageDraw.Draw(canvas)
    for y in range(0, h, 4):
        t = y / max(1, h - 1)
        r = int(20 + 210 * (t ** 1.7))
        g = int(24 + 100 * (t ** 1.8))
        b = int(60 + 50 * (1 - t))
        d.rectangle([0, y, w, y + 4], fill=(min(255, r), min(255, g), min(255, b)))
    pw, ph = int(w * (0.76 if w < 1400 else 0.44)), int(h * (0.36 if w < 1400 else 0.48))
    pic = _cover(ctx["imgs"][0], pw, ph, zoom=1.0 + 0.06 * p)
    t_rise = _ease_out(min(1.0, p / 0.5))
    x = (w - pw) // 2
    y = int(h * 0.16 + (1 - t_rise) * 70)
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, pw, ph], radius=34, fill=255)
    canvas.paste(pic, (x, y), mask)
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "", p, y_center=h * 0.72, accent=(253, 224, 71))
    return canvas


def _style_calendar_flip(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    bg = _cover(ctx["imgs"][0], w, h, zoom=1.05).filter(ImageFilter.GaussianBlur(22))
    canvas = ImageEnhance.Brightness(bg).enhance(0.45).convert("RGBA")
    d = ImageDraw.Draw(canvas)

    bw = int(min(w, h) * 0.34)
    bh = int(bw * 1.05)
    bx, by = (w - bw) // 2, int(h * (0.20 if w < 1400 else 0.16))
    t = _ease_out(min(1.0, p / 0.45))
    ch = max(10, int(bh * t))
    d.rounded_rectangle([bx, by, bx + bw, by + ch], radius=28, fill=(248, 250, 252, 245))
    d.rounded_rectangle([bx, by, bx + bw, by + max(10, int(ch * 0.28))], radius=28, fill=(239, 68, 68, 255))
    if t > 0.55:
        month_tok = ctx["subtitle"].split(" ")[-2].upper()[:3] if len(ctx["subtitle"].split(" ")) >= 2 else "NEW"
        year_tok = ctx["subtitle"].split(" ")[-1][:4]
        d.text((w // 2, by + int(bh * 0.14)), month_tok, font=_font(int(bw * 0.15)), fill=(255, 255, 255, 255), anchor="mm")
        d.text((w // 2, by + int(bh * 0.62)), year_tok, font=_font(int(bw * 0.27)), fill=(15, 23, 42, 255), anchor="mm")
    out = canvas.convert("RGB")
    _draw_centered_text(out, ctx["title"], ctx["subtitle"], "", p, y_center=h * (0.68 if w < 1400 else 0.72), accent=(248, 113, 113))
    return out


def _style_bokeh_dream(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = _cover(ctx["imgs"][0], w, h, zoom=1.0 + 0.06 * p)
    canvas = ImageEnhance.Brightness(canvas).enhance(0.55).convert("RGBA")
    orbs = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(orbs)
    for ox, oy, rad, col, spd in ctx["orbs"]:
        cy = (oy - p * spd * h) % (h + rad * 2) - rad
        d.ellipse([ox - rad, cy - rad, ox + rad, cy + rad], fill=(*col, 55))
    orbs = orbs.filter(ImageFilter.GaussianBlur(14))
    out = Image.alpha_composite(canvas, orbs).convert("RGB")
    _draw_centered_text(out, ctx["title"], ctx["subtitle"], f"{ctx['count']} MOMENTS", p, accent=(253, 224, 71))
    return out


def _style_postcard_stamp(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (24, 30, 44))
    cw, ch = int(w * (0.86 if w < 1400 else 0.62)), int(h * (0.48 if w < 1400 else 0.64))
    card = Image.new("RGBA", (cw, ch), (250, 247, 238, 255))
    d = ImageDraw.Draw(card)
    # Airmail border stripes
    for sx in range(0, cw, 36):
        col = (220, 38, 38, 220) if (sx // 36) % 2 == 0 else (37, 99, 235, 220)
        d.rectangle([sx, 0, sx + 22, 14], fill=col)
        d.rectangle([sx, ch - 14, sx + 22, ch], fill=col)
    pic = _cover(ctx["imgs"][0], cw - 48, int(ch * 0.68))
    card.paste(pic, (24, 32))
    # Postmark stamp
    if p > 0.35:
        sa = int(210 * _ease_out((p - 0.35) / 0.3))
        d.ellipse([cw - 140, 48, cw - 36, 152], outline=(185, 28, 28, sa), width=4)
        d.text((cw - 88, 100), "AIR", font=_font(24), fill=(185, 28, 28, sa), anchor="mm")
    t = _ease_out(min(1.0, p / 0.45))
    rot = card.rotate(-4 + (1 - t) * 10, expand=True, resample=Image.Resampling.BICUBIC)
    canvas_rgba = canvas.convert("RGBA")
    cx, cy = (w - rot.width) // 2, int(h * 0.42 - (1 - t) * 180) - rot.height // 2
    canvas_rgba.alpha_composite(rot, (cx, cy))
    out = canvas_rgba.convert("RGB")
    _draw_centered_text(out, ctx["title"], ctx["subtitle"], "", p, y_center=h * (0.78 if w < 1400 else 0.80), accent=(239, 68, 68))
    return out


def _style_radial_burst(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (30, 27, 75))
    d = ImageDraw.Draw(canvas, "RGBA")
    cx, cy = w // 2, int(h * (0.37 if w < 1400 else 0.42))
    max_r = int(math.hypot(w, h))
    rays = 16
    for i in range(rays):
        a0 = i * (2 * math.pi / rays) + p * 0.6
        a1 = a0 + math.pi / rays
        d.polygon(
            [(cx, cy), (cx + max_r * math.cos(a0), cy + max_r * math.sin(a0)), (cx + max_r * math.cos(a1), cy + max_r * math.sin(a1))],
            fill=(99, 102, 241, 70),
        )
    ds = int(min(w, h) * 0.46 * _ease_out(min(1.0, p / 0.4)))
    if ds > 10:
        pic = _cover(ctx["imgs"][0], ds, ds)
        mask = Image.new("L", (ds, ds), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, ds, ds], fill=255)
        d.ellipse([cx - ds // 2 - 8, cy - ds // 2 - 8, cx + ds // 2 + 8, cy + ds // 2 + 8], fill=(253, 224, 71, 255))
        canvas.paste(pic, (cx - ds // 2, cy - ds // 2), mask)
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "", p, y_center=h * (0.74 if w < 1400 else 0.80), accent=(253, 224, 71))
    return canvas


def _style_kinetic_type(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    canvas = Image.new("RGB", (w, h), (15, 23, 42))
    d = ImageDraw.Draw(canvas, "RGBA")
    big_word = ctx["title"].split(" ")[0].upper()[:12]
    f_big = _font(180 if w < 1400 else 220, bold=True)
    for row in range(6):
        shift = int(p * 180) * (1 if row % 2 == 0 else -1)
        y = int(row * (h / 5.5)) + 20
        d.text((w // 2 + shift, y), f"{big_word}  {big_word}", font=f_big, fill=(51, 65, 85, 115), anchor="mm")
    pw, ph = int(w * (0.72 if w < 1400 else 0.42)), int(h * (0.34 if w < 1400 else 0.46))
    pic = _cover(ctx["imgs"][0], pw, ph, zoom=1.0 + 0.05 * p)
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, pw, ph], radius=28, fill=255)
    canvas.paste(pic, ((w - pw) // 2, int(h * 0.22)), mask)
    _draw_centered_text(canvas, ctx["title"], ctx["subtitle"], "", p, y_center=h * 0.72, accent=(45, 212, 191), pill=True)
    return canvas


def _style_curtain_reveal(ctx: dict) -> Image.Image:
    w, h, p = ctx["w"], ctx["h"], ctx["p"]
    hero = _cover(ctx["imgs"][0], w, h, zoom=1.05 - 0.05 * p)
    hero = _apply_vignette(ImageEnhance.Brightness(hero).enhance(0.75), 0.58)
    open_t = _ease_in_out(min(1.0, p / 0.55))
    panel_w = int((w // 2) * (1.0 - open_t))
    d = ImageDraw.Draw(hero)
    if panel_w > 2:
        d.rectangle([0, 0, panel_w, h], fill=(15, 23, 42))
        d.rectangle([w - panel_w, 0, w, h], fill=(15, 23, 42))
        d.rectangle([panel_w - 6, 0, panel_w, h], fill=(251, 191, 36))
        d.rectangle([w - panel_w, 0, w - panel_w + 6, h], fill=(251, 191, 36))
    _draw_centered_text(hero, ctx["title"], ctx["subtitle"], f"{ctx['count']} MOMENTS", p, accent=(251, 191, 36))
    return hero


RENDERERS: dict[str, Callable[[dict], Image.Image]] = {
    "hero_blur": _style_hero_blur,
    "photo_wall": _style_photo_wall,
    "polaroid_stack": _style_polaroid_stack,
    "split_collage": _style_split_collage,
    "spotlight_filmstrip": _style_spotlight_filmstrip,
    "globe_zoom": _style_globe_zoom,
    "ken_burns_duo": _style_ken_burns_duo,
    "aperture_iris": _style_aperture_iris,
    "floating_cards": _style_floating_cards,
    "horizon_dawn": _style_horizon_dawn,
    "calendar_flip": _style_calendar_flip,
    "bokeh_dream": _style_bokeh_dream,
    "postcard_stamp": _style_postcard_stamp,
    "radial_burst": _style_radial_burst,
    "kinetic_type": _style_kinetic_type,
    "curtain_reveal": _style_curtain_reveal,
}


def render_animated_title_card(
    out_path: Path,
    style: str,
    title: str,
    subtitle: str,
    count: int,
    thumb_bytes: list[bytes],
    duration: float,
    width: int,
    height: int,
    enc_name: str,
    enc_opts: list[str],
    home_coords: tuple[float, float] | None = None,
    dest_coords: tuple[float, float] | None = None,
) -> None:
    """Render an animated title card MP4 using the selected style."""
    renderer = RENDERERS.get(style, _style_hero_blur)
    imgs = _load_images(thumb_bytes, width, height)
    total_frames = max(15, int(round(duration * FPS)))

    # Precompute heavy resized assets once per card for fast frame streaming
    cols, rows = (3, 4) if width < 1400 else (4, 3)
    cw, ch = (width - 12 * (cols + 1)) // cols, (height - 12 * (rows + 1)) // rows
    rng = random.Random(hash(title) & 0xFFFFFFFF)
    ctx = {
        "w": width,
        "h": height,
        "title": title,
        "subtitle": subtitle,
        "count": count,
        "imgs": imgs,
        "home_coords": home_coords,
        "dest_coords": dest_coords,
        "tiles_wall": [_cover(imgs[i % len(imgs)], cw, ch) for i in range(cols * rows)],
        "stars": [(rng.randint(0, width), rng.randint(0, height), rng.randint(1, 3)) for _ in range(90)],
        "orbs": [
            (
                rng.randint(0, width),
                rng.randint(0, height),
                rng.randint(45, 110),
                rng.choice([(253, 224, 71), (251, 146, 60), (244, 114, 182), (56, 189, 248)]),
                rng.uniform(0.08, 0.22),
            )
            for _ in range(18)
        ],
    }

    pre: list[str] = []
    vf = "format=yuv420p"
    if enc_name == "h264_vaapi":
        pre = ["-vaapi_device", "/dev/dri/renderD128"]
        vf = "format=nv12,hwupload"
    elif enc_name == "h264_qsv":
        vf = "format=nv12"

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *pre,
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(FPS), "-i", "-",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration:.2f}",
        "-vf", vf,
        *enc_opts,
        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
        "-shortest", str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for fi in range(total_frames):
            # Start p slightly above 0 on frame 0 so even animated reveals show a bright poster frame as the thumbnail
            ctx["p"] = 0.0 if fi > 0 else 0.72
            if fi > 0:
                ctx["p"] = fi / max(1, total_frames - 1)
            frame = renderer(ctx)
            frame = _fade_edges(frame, fi, total_frames)
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
    stderr = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
    if proc.wait() != 0:
        raise RuntimeError(f"FFmpeg title card ({style}) failed:\n{stderr[-500:]}")
