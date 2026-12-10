"""Bootstrap Icons (bi-*) vector renderer for Tkinter/Pillow.

Renders crisp, 4x supersampled LANCZOS anti-aliased RGBA glyphs modeled after
Bootstrap Icons (16x16 coordinate grid) with per-interpreter caching and
graceful pure-Tk fallbacks when Pillow is unavailable.
"""

from __future__ import annotations

import math
from typing import Dict, Optional, Tuple

from yumi_engine.core import tk, _PIL_AVAILABLE

if _PIL_AVAILABLE:
    from PIL import Image, ImageDraw, ImageTk


_ICON_PHOTO_CACHES: Dict[int, Dict[Tuple[str, int, str], object]] = {}
_ICON_RGBA_CACHE: Dict[Tuple[str, int, str], object] = {}


def _parse_hex_rgba(color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    h = str(color or "#f8f9fa").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6:
        return (248, 249, 250, alpha)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


def _interp_root(widget=None):
    if widget is not None:
        try:
            return widget.winfo_toplevel()
        except Exception:
            pass
    return getattr(tk, "_default_root", None)


def _draw_bs_bitmap(name: str, px: int, color: str):
    """Render Bootstrap Icon *name* onto a *px*x*px* RGBA PIL Image via 4x supersampling."""
    if not _PIL_AVAILABLE:
        return None
    px = max(10, int(px))
    key = (str(name), px, str(color).lower())
    cached = _ICON_RGBA_CACHE.get(key)
    if cached is not None:
        return cached
    if len(_ICON_RGBA_CACHE) > 600:
        _ICON_RGBA_CACHE.clear()

    ss = 4
    s = float(px * ss)
    u = s / 16.0  # 1 unit = 1 Bootstrap Icon grid px
    w = max(2, int(round(1.35 * u)))
    wh = max(1, int(round(1.1 * u)))
    fg = _parse_hex_rgba(color, 255)
    fg_soft = _parse_hex_rgba(color, 64)
    img = Image.new("RGBA", (px * ss, px * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def pt(x: float, y: float) -> Tuple[float, float]:
        return (x * u, y * u)

    def poly(coords, fill=None, outline=None, width=w):
        pts = [pt(x, y) for x, y in coords]
        if fill is not None:
            d.polygon(pts, fill=fill)
        if outline is not None:
            for i in range(len(pts)):
                a, b = pts[i], pts[(i + 1) % len(pts)]
                d.line([a, b], fill=outline, width=width)

    def stroke(coords, width=w):
        pts = [pt(x, y) for x, y in coords]
        d.line(pts, fill=fg, width=width, joint="curve")

    def circle(cx: float, cy: float, r: float, fill=None, outline=None, width=w):
        box = [(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u]
        d.ellipse(box, fill=fill, outline=outline, width=width)

    def rrect(x0: float, y0: float, x1: float, y1: float, r: float = 1.6,
              fill=None, outline=None, width=w):
        d.rounded_rectangle(
            [x0 * u, y0 * u, x1 * u, y1 * u],
            radius=max(1, int(round(r * u))),
            fill=fill, outline=outline, width=width,
        )

    def dot(cx: float, cy: float, r: float = 0.9):
        circle(cx, cy, r, fill=fg)

    k = str(name or "disc").lower().removeprefix("bi-")

    if k in ("grid", "grid-1x2"):
        rrect(2.0, 2.0, 7.0, 9.0, 1.3, fill=fg_soft, outline=fg)
        rrect(9.0, 2.0, 14.0, 6.2, 1.3, fill=fg_soft, outline=fg)
        rrect(9.0, 7.8, 14.0, 14.0, 1.3, fill=fg_soft, outline=fg)
        rrect(2.0, 10.6, 7.0, 14.0, 1.1, fill=fg_soft, outline=fg)

    elif k in ("usb", "usb-symbol"):
        # bi-usb-symbol: crisp vertical trunk + circular base + diamond/square branches
        stroke([(8.0, 13.5), (8.0, 2.3)])
        stroke([(6.2, 4.2), (8.0, 2.0), (9.8, 4.2)])
        stroke([(8.0, 9.6), (4.2, 7.5), (4.2, 5.2)])
        stroke([(8.0, 8.2), (11.8, 6.4), (11.8, 4.6)])
        circle(8.0, 13.6, 1.4, fill=fg)
        circle(4.2, 4.7, 1.1, fill=fg)
        rrect(10.8, 3.6, 12.8, 5.6, 0.4, fill=fg)

    elif k in ("usb-plug", "usb-drive"):
        # bi-usb-drive-fill inspired body + metallic connector tip
        rrect(5.2, 1.6, 10.8, 4.8, 0.8, fill=fg_soft, outline=fg)
        rrect(4.0, 4.8, 12.0, 14.2, 1.8, fill=fg_soft, outline=fg)
        dot(6.7, 3.1, 0.55)
        dot(9.3, 3.1, 0.55)
        stroke([(6.2, 9.2), (9.8, 9.2)], width=wh)

    elif k in ("disc", "disc-fill"):
        circle(8.0, 8.0, 6.0, fill=fg_soft, outline=fg)
        circle(8.0, 8.0, 2.1, fill=None, outline=fg, width=wh)
        dot(8.0, 8.0, 0.65)

    elif k in ("hdd", "drive"):
        rrect(1.8, 4.2, 14.2, 12.2, 1.8, fill=fg_soft, outline=fg)
        stroke([(2.0, 9.2), (14.0, 9.2)], width=wh)
        dot(11.8, 10.7, 0.75)
        dot(9.5, 10.7, 0.65)

    elif k in ("hdd-stack", "server"):
        rrect(2.0, 2.2, 14.0, 7.0, 1.4, fill=fg_soft, outline=fg)
        rrect(2.0, 9.0, 14.0, 13.8, 1.4, fill=fg_soft, outline=fg)
        dot(11.8, 4.6, 0.7)
        dot(11.8, 11.4, 0.7)
        stroke([(4.2, 4.6), (7.5, 4.6)], width=wh)
        stroke([(4.2, 11.4), (7.5, 11.4)], width=wh)

    elif k == "layers":
        poly([(8.0, 2.0), (14.0, 5.2), (8.0, 8.4), (2.0, 5.2)], fill=fg_soft, outline=fg)
        stroke([(2.0, 8.2), (8.0, 11.4), (14.0, 8.2)])
        stroke([(2.0, 11.1), (8.0, 14.2), (14.0, 11.1)])

    elif k in ("plus-circle", "plus"):
        if k == "plus-circle":
            circle(8.0, 8.0, 6.0, fill=fg_soft, outline=fg)
        stroke([(8.0, 4.6), (8.0, 11.4)])
        stroke([(4.6, 8.0), (11.4, 8.0)])

    elif k == "collection":
        stroke([(4.0, 2.5), (12.0, 2.5)], width=wh)
        stroke([(2.8, 4.7), (13.2, 4.7)], width=wh)
        rrect(2.0, 6.8, 14.0, 13.8, 1.5, fill=fg_soft, outline=fg)

    elif k in ("cloud-arrow-down", "download"):
        if k == "cloud-arrow-down":
            stroke([(5.0, 10.0), (2.8, 10.0), (2.4, 7.6), (4.6, 6.3), (7.8, 4.2),
                    (11.3, 6.2), (13.4, 7.8), (13.0, 10.0), (11.0, 10.0)])
            stroke([(8.0, 7.2), (8.0, 13.5)])
            stroke([(5.6, 11.1), (8.0, 13.6), (10.4, 11.1)])
        else:
            stroke([(8.0, 2.2), (8.0, 10.8)])
            stroke([(5.2, 8.1), (8.0, 11.0), (10.8, 8.1)])
            stroke([(2.5, 11.2), (2.5, 13.6), (13.5, 13.6), (13.5, 11.2)])

    elif k == "upload":
        stroke([(8.0, 11.0), (8.0, 2.4)])
        stroke([(5.2, 5.1), (8.0, 2.2), (10.8, 5.1)])
        stroke([(2.5, 11.2), (2.5, 13.6), (13.5, 13.6), (13.5, 11.2)])

    elif k in ("broadcast", "wifi"):
        dot(8.0, 8.6, 1.2)
        d.arc([5.0 * u, 5.6 * u, 11.0 * u, 11.6 * u], 210, 330, fill=fg, width=wh)
        d.arc([2.6 * u, 3.2 * u, 13.4 * u, 14.0 * u], 205, 335, fill=fg, width=wh)
        stroke([(8.0, 9.8), (8.0, 14.0)], width=w)

    elif k == "terminal":
        rrect(1.8, 2.6, 14.2, 13.4, 1.8, fill=fg_soft, outline=fg)
        stroke([(4.4, 6.0), (7.0, 8.0), (4.4, 10.0)])
        stroke([(8.2, 10.2), (11.4, 10.2)])

    elif k in ("sliders", "gear", "settings"):
        if k == "sliders":
            for y, sx in ((4.0, 5.2), (8.0, 10.8), (12.0, 6.8)):
                stroke([(2.2, y), (13.8, y)], width=wh)
                circle(sx, y, 1.3, fill=fg)
        else:
            circle(8.0, 8.0, 4.4, fill=fg_soft, outline=fg)
            circle(8.0, 8.0, 1.7, fill=None, outline=fg, width=wh)
            for deg in range(0, 360, 45):
                rad = math.radians(deg)
                x0, y0 = 8.0 + 4.3 * math.cos(rad), 8.0 + 4.3 * math.sin(rad)
                x1, y1 = 8.0 + 6.1 * math.cos(rad), 8.0 + 6.1 * math.sin(rad)
                stroke([(x0, y0), (x1, y1)], width=w)

    elif k in ("sun", "sun-fill"):
        circle(8.0, 8.0, 3.3, fill=fg)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            stroke([
                (8.0 + 4.7 * math.cos(rad), 8.0 + 4.7 * math.sin(rad)),
                (8.0 + 6.4 * math.cos(rad), 8.0 + 6.4 * math.sin(rad)),
            ], width=wh)

    elif k in ("moon", "moon-stars"):
        # Clean crescent + two stars
        circle(7.6, 8.4, 5.2, fill=fg)
        # Cut inner moon arc using mask or clean crescent via background-transparent subtraction
        cut = Image.new("L", (px * ss, px * ss), 0)
        cd = ImageDraw.Draw(cut)
        cd.ellipse([(7.6 - 5.2) * u, (8.4 - 5.2) * u, (7.6 + 5.2) * u, (8.4 + 5.2) * u], fill=255)
        cd.ellipse([(9.8 - 4.4) * u, (6.2 - 4.4) * u, (9.8 + 4.4) * u, (6.2 + 4.4) * u], fill=0)
        img_moon = Image.new("RGBA", (px * ss, px * ss), (fg[0], fg[1], fg[2], 0))
        img_moon.putalpha(cut)
        img = Image.alpha_composite(img, img_moon)
        d = ImageDraw.Draw(img)
        dot(12.6, 3.2, 0.85)
        dot(13.6, 6.2, 0.55)

    elif k in ("magic", "stars"):
        # Bootstrap magic wand + sparkle
        stroke([(2.4, 13.6), (11.2, 4.8)], width=max(2, int(round(1.7 * u))))
        stroke([(12.4, 2.0), (12.4, 4.6)], width=wh)
        stroke([(11.1, 3.3), (13.7, 3.3)], width=wh)
        dot(5.0, 3.8, 0.75)
        dot(13.2, 9.8, 0.65)

    elif k in ("activity", "pulse"):
        stroke([(1.6, 8.2), (4.6, 8.2), (6.4, 3.2), (9.4, 12.8), (11.3, 8.2), (14.4, 8.2)])

    elif k == "bug":
        circle(8.0, 9.2, 3.8, fill=fg_soft, outline=fg)
        circle(8.0, 4.8, 1.8, fill=fg)
        stroke([(2.5, 6.8), (4.6, 8.0)])
        stroke([(2.2, 9.5), (4.2, 9.5)])
        stroke([(2.7, 12.4), (4.8, 11.2)])
        stroke([(13.5, 6.8), (11.4, 8.0)])
        stroke([(13.8, 9.5), (11.8, 9.5)])
        stroke([(13.3, 12.4), (11.2, 11.2)])

    elif k in ("shield-check", "shield-lock", "shield"):
        poly([(8.0, 1.6), (13.5, 3.6), (13.0, 8.8), (8.0, 14.3), (3.0, 8.8), (2.5, 3.6)],
             fill=fg_soft, outline=fg)
        if k == "shield-check":
            stroke([(5.5, 8.1), (7.3, 9.9), (10.8, 6.0)])
        elif k == "shield-lock":
            rrect(5.8, 7.2, 10.2, 10.6, 0.9, fill=fg)
            d.arc([6.5 * u, 5.1 * u, 9.5 * u, 8.1 * u], 180, 360, fill=fg, width=wh)

    elif k in ("check", "check-circle", "check-circle-fill"):
        circle(8.0, 8.0, 6.0, fill=fg if k == "check-circle-fill" else fg_soft, outline=fg)
        ck = (255, 255, 255, 255) if k == "check-circle-fill" else fg
        d.line([pt(4.8, 8.2), pt(7.1, 10.5), pt(11.4, 5.6)], fill=ck, width=w, joint="curve")

    elif k in ("x-circle", "x-circle-fill", "error"):
        circle(8.0, 8.0, 6.0, fill=fg_soft, outline=fg)
        stroke([(5.4, 5.4), (10.6, 10.6)])
        stroke([(10.6, 5.4), (5.4, 10.6)])

    elif k in ("exclamation-triangle", "warning"):
        poly([(8.0, 2.0), (14.2, 13.4), (1.8, 13.4)], fill=fg_soft, outline=fg)
        stroke([(8.0, 6.2), (8.0, 9.6)])
        dot(8.0, 11.5, 0.7)

    elif k in ("info-circle", "info"):
        circle(8.0, 8.0, 6.0, fill=fg_soft, outline=fg)
        dot(8.0, 5.0, 0.75)
        stroke([(8.0, 7.4), (8.0, 11.4)])

    elif k in ("question-circle", "question"):
        circle(8.0, 8.0, 6.0, fill=fg_soft, outline=fg)
        d.arc([5.8 * u, 4.4 * u, 10.2 * u, 8.2 * u], 190, 30, fill=fg, width=w)
        stroke([(9.5, 7.6), (8.0, 9.0), (8.0, 9.8)])
        dot(8.0, 11.6, 0.7)

    elif k in ("arrow-repeat", "refresh"):
        d.arc([2.4 * u, 2.4 * u, 13.6 * u, 13.6 * u], 25, 315, fill=fg, width=w)
        poly([(11.6, 3.0), (14.2, 3.4), (13.4, 6.0)], fill=fg)

    elif k == "arrow-up-circle":
        circle(8.0, 8.0, 6.0, fill=fg_soft, outline=fg)
        stroke([(8.0, 11.4), (8.0, 4.8)])
        stroke([(5.4, 7.4), (8.0, 4.7), (10.6, 7.4)])

    elif k == "arrow-right":
        stroke([(2.6, 8.0), (13.0, 8.0)])
        stroke([(9.4, 4.4), (13.2, 8.0), (9.4, 11.6)])

    elif k == "chevron-left":
        stroke([(10.2, 3.2), (5.4, 8.0), (10.2, 12.8)])

    elif k == "chevron-right":
        stroke([(5.8, 3.2), (10.6, 8.0), (5.8, 12.8)])

    elif k in ("folder2-open", "folder"):
        poly([(2.0, 3.4), (6.5, 3.4), (8.0, 5.0), (14.0, 5.0), (14.0, 12.8), (2.0, 12.8)],
             fill=fg_soft, outline=fg)

    elif k in ("copy", "clipboard", "clipboard-check"):
        rrect(4.5, 2.2, 11.5, 4.2, 0.8, fill=fg_soft, outline=fg)
        rrect(3.0, 3.4, 13.0, 14.0, 1.5, fill=fg_soft, outline=fg)
        if k == "clipboard-check":
            stroke([(5.5, 8.8), (7.3, 10.6), (10.8, 6.9)])
        else:
            stroke([(5.5, 7.4), (10.5, 7.4)], width=wh)
            stroke([(5.5, 10.0), (10.5, 10.0)], width=wh)

    elif k == "trash":
        stroke([(3.0, 4.2), (13.0, 4.2)])
        stroke([(6.2, 2.4), (9.8, 2.4)])
        rrect(4.0, 4.4, 12.0, 13.8, 1.2, fill=fg_soft, outline=fg)
        stroke([(6.4, 6.6), (6.4, 11.6)], width=wh)
        stroke([(9.6, 6.6), (9.6, 11.6)], width=wh)

    elif k == "play-fill":
        poly([(4.5, 3.0), (13.0, 8.0), (4.5, 13.0)], fill=fg, outline=fg)

    elif k == "pc-display":
        rrect(2.0, 2.4, 14.0, 10.6, 1.3, fill=fg_soft, outline=fg)
        stroke([(8.0, 10.8), (8.0, 13.5)])
        stroke([(5.0, 13.6), (11.0, 13.6)])

    elif k == "search":
        circle(7.0, 7.0, 4.4, fill=fg_soft, outline=fg)
        stroke([(10.3, 10.3), (13.8, 13.8)])

    elif k == "lightning-charge":
        poly([(9.4, 1.8), (3.8, 8.8), (7.8, 8.8), (6.6, 14.2), (12.2, 7.2), (8.2, 7.2)],
             fill=fg_soft, outline=fg)

    elif k == "windows":
        rrect(2.4, 2.6, 7.3, 7.4, 0.5, fill=fg)
        rrect(8.7, 2.6, 13.6, 7.4, 0.5, fill=fg)
        rrect(2.4, 8.6, 7.3, 13.4, 0.5, fill=fg)
        rrect(8.7, 8.6, 13.6, 13.4, 0.5, fill=fg)

    elif k == "qr-code":
        for rx, ry in ((2.2, 2.2), (9.4, 2.2), (2.2, 9.4)):
            rrect(rx, ry, rx + 4.4, ry + 4.4, 0.6, fill=None, outline=fg, width=wh)
            dot(rx + 2.2, ry + 2.2, 0.9)
        rrect(9.4, 9.4, 11.2, 11.2, 0.2, fill=fg)
        rrect(12.2, 12.2, 13.8, 13.8, 0.2, fill=fg)

    else:
        circle(8.0, 8.0, 5.5, fill=fg_soft, outline=fg)

    out = img.resize((px, px), Image.LANCZOS)
    _ICON_RGBA_CACHE[key] = out
    return out


def bs_icon_rgba(name: str, size: int = 16, color: str = "#f8f9fa"):
    """Return a crisp cached PIL RGBA image for Bootstrap Icon *name*."""
    return _draw_bs_bitmap(name, size, color)


def render_bs_icon(name: str, size: int = 16, color: str = "#f8f9fa", master=None):
    """Return a cached `ImageTk.PhotoImage` for Bootstrap Icon *name* bound cleanly
    to the active Tcl interpreter."""
    if not _PIL_AVAILABLE:
        return None
    root = _interp_root(master)
    if root is None:
        return None
    cache = _ICON_PHOTO_CACHES.setdefault(id(root), {})
    px = max(10, int(size))
    key = (str(name), px, str(color).lower())
    cached = cache.get(key)
    if cached is not None:
        try:
            root.tk.call("image", "type", str(cached))
            return cached
        except tk.TclError:
            cache.pop(key, None)
    if len(cache) > 600:
        cache.clear()
    rgba = _draw_bs_bitmap(name, px, color)
    if rgba is None:
        return None
    photo = ImageTk.PhotoImage(rgba, master=root)
    cache[key] = photo
    return photo


def draw_bs_icon(canvas: tk.Canvas, name: str, color: str, size: int = 18) -> None:
    """Render a crisp Bootstrap Icon onto *canvas*, falling back gracefully if Pillow
    is unavailable."""
    canvas.delete("all")
    px = max(10, int(size))
    photo = render_bs_icon(name, px, color, master=canvas)
    if photo is not None:
        canvas._bs_icon_img = photo  # prevent GC
        try:
            cw = int(float(canvas.cget("width") or px))
            ch = int(float(canvas.cget("height") or px))
        except Exception:
            cw, ch = px, px
        canvas.create_image(cw / 2.0, ch / 2.0, image=photo, anchor="center")
        return

    # Pure-Tk geometric fallback when Pillow isn't present
    s = float(px)
    p = s * 0.2
    canvas.create_oval(p, p, s - p, s - p, outline=color, width=max(1.5, s / 10.0))


__all__ = [
    "bs_icon_rgba",
    "render_bs_icon",
    "draw_bs_icon",
]
