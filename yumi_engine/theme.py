"""YUMI Py engine - Fonts, UI scaling and the color theme.

Split out of yumi_gui.py (1.1.16) so the build compiles several
smaller modules in parallel. Code is unchanged; yumi_gui re-exports every
name, so yumi_gui.<name> still works.
"""
from .errlog import ignored
from .core import (  # noqa: F401
    List,
    Optional,
    _SETTINGS,
    os,
)


# ═════════════════════════════════════════════════════════════════════════
# SECTION 4: FONTS, SCALING & COLOR THEME
# ═════════════════════════════════════════════════════════════════════════
# ── UI font resolution ──────────────────────────────────────────────────────
# "Segoe UI" doesn't exist outside Windows; on Linux Tk silently falls back
# to whatever generic sans is installed (often a low-quality bitmap font).
# Resolve the best available family per-platform once, at first use, by
# checking what's actually installed via tkinter.font.families().
_UI_FONT_FAMILY: Optional[str] = None
_MONO_FONT_FAMILY: Optional[str] = None

# Ordered by preference. The first entry that's actually installed wins.
_UI_FONT_CANDIDATES = [
    "Inter",                # modern geometric sans (preferred across Windows/Linux)
    "Segoe UI",            # Windows native
    "Noto Sans",            # ships with most modern distros
    "Ubuntu",                # Ubuntu/Pop!_OS default
    "Cantarell",            # GNOME default
    "Helvetica Neue",
    "Liberation Sans",      # near-metric-compatible Arial substitute, very common
    "DejaVu Sans",          # near-universal fallback on Linux
    "Helvetica",
    "Arial",
]
_MONO_FONT_CANDIDATES = [
    "Consolas",             # Windows native
    "JetBrains Mono",
    "Cascadia Code",
    "Fira Code",
    "Source Code Pro",
    "Ubuntu Mono",
    "DejaVu Sans Mono",     # near-universal fallback on Linux
    "Liberation Mono",
    "Courier New",
]

def _resolve_font_family(candidates: List[str], fallback: str) -> str:
    try:
        import tkinter.font as _tkfont
        installed = {f.lower() for f in _tkfont.families()}
        for name in candidates:
            if name.lower() in installed:
                return name
    except Exception:
        ignored()
    return fallback

def _init_fonts() -> None:
    """Must be called once a Tk root exists (tkinter.font needs a root)."""
    global _UI_FONT_FAMILY, _MONO_FONT_FAMILY
    if _UI_FONT_FAMILY is None:
        _UI_FONT_FAMILY = _resolve_font_family(_UI_FONT_CANDIDATES, "TkDefaultFont")
    if _MONO_FONT_FAMILY is None:
        _MONO_FONT_FAMILY = _resolve_font_family(_MONO_FONT_CANDIDATES, "TkFixedFont")

def UF(size: int, *style) -> tuple:
    """UI font tuple - replaces hardcoded ("Segoe UI", size, ...) everywhere.
    All call sites pass their own literal point size. FONT_SIZE_ADJUST is the
    fixed +1pt baseline bump already shipped; USER_SCALE (set from the About
    tab's UI Scale presets, 100% = this baseline) multiplies on top of that."""
    family = _UI_FONT_FAMILY or "TkDefaultFont"
    size = round((size + FONT_SIZE_ADJUST) * USER_SCALE)
    return (family, size, *style) if style else (family, size)

def MF(size: int, *style) -> tuple:
    """Monospace font tuple - replaces hardcoded ("Consolas", size, ...)."""
    family = _MONO_FONT_FAMILY or "TkFixedFont"
    size = round((size + FONT_SIZE_ADJUST) * USER_SCALE)
    return (family, size, *style) if style else (family, size)

# Fixed baseline bump (not user-adjustable) - the "notch up" already shipped.
FONT_SIZE_ADJUST = 1

# ── Display scale detection ─────────────────────────────────────────────────
# UF()/MF() fonts already scale correctly on their own - they're point-sized,
# and Tk converts points -> pixels using the display's DPI internally. This
# section is only for the things Tk does NOT auto-scale: fixed geometry()
# pixel sizes and the fixed subsample() divisors used for the base64/emoji
# icons. Never multiply a UF()/MF() size by _SCALE - that would double-scale
# the fonts on top of what Tk already does (USER_SCALE below is different -
# that's a user preference Tk has no way to know about on its own, so both
# fonts *and* scaled() pixel sizes deliberately apply it).
_SCALE: float = 1.0

# ── User-chosen UI scale ──────────────────────────────────────────────────────
# Independent of the DPI auto-detection above - fixed at 90% (100% = the
# shipped FONT_SIZE_ADJUST baseline, not the pre-bump literal sizes).
USER_SCALE: float = 0.9

def _detect_scale(root) -> float:
    """
    Best-effort UI scale factor relative to a normal 96-DPI display
    (1.0 = normal, 1.5 = 150%, 2.0 = 200%, ...). Tried in order of how
    trustworthy each signal actually is in practice:
    """
    # 1) An explicit desktop-environment override, if the user has one set.
    #    This is literally what they configured in their display settings,
    #    and is far more trustworthy than anything we can probe for -
    #    especially on Linux, see note in (2) below.
    for var in ("GDK_SCALE", "QT_SCALE_FACTOR"):
        val = os.environ.get(var)
        if val:
            try:
                return max(1.0, float(val))
            except ValueError:
                pass

    # 2) Tk's own scaling value. Tk derives this from the DPI the display
    #    server reports (Xft.dpi on X11), which is exactly what GNOME/KDE
    #    change when the user picks "200%" etc. in Settings - even when
    #    GDK_SCALE isn't set (GDK_SCALE is only exported into GTK-launched
    #    sessions, not into arbitrary processes started from a terminal,
    #    which is the common case here). Tk sets this to screen_DPI / 72.0
    #    at startup, so it's ~1.333 (not 1.0) at a normal 96 DPI -
    #    normalize against that baseline. Checked BEFORE the physical-mm
    #    method below because it reflects the user's *configured* scale,
    #    whereas physical DPI reflects the monitor's fixed hardware
    #    density and has no idea the user asked for 200%.
    try:
        raw = root.tk.call('tk', 'scaling')
        scale = raw / 1.3333333
        if 0.9 <= scale <= 4.0:
            return scale
    except Exception:
        ignored()

    # 3) Fall back to physical DPI computed from screen pixel dimensions
    #    vs. the physical size Tk reports in millimeters. Only useful when
    #    Xft.dpi/tk-scaling is left at its hardcoded 96-DPI default (no
    #    scaling configured at all) but the panel itself is high-density -
    #    e.g. an unconfigured HiDPI laptop panel.
    try:
        w_px, w_mm = root.winfo_screenwidth(), root.winfo_screenmmwidth()
        if w_mm > 0:
            dpi = w_px / (w_mm / 25.4)
            if dpi > 40:  # sane floor - guards against bogus 0/1mm reports
                scale = dpi / 96.0
                if 0.9 <= scale <= 4.0:
                    return scale
    except Exception:
        ignored()

    return 1.0

def _init_scale(root) -> None:
    """Call once, as soon as any Tk root exists. Safe to call again later
    (e.g. from a second root) - it just recomputes the same value."""
    global _SCALE
    _SCALE = max(1.0, min(3.0, _detect_scale(root)))

def scaled(px: int) -> int:
    """Scale a raw pixel value (padding, icon/sidebar widths) for the
    detected display density AND the user's chosen UI Scale preset. Do NOT
    use this on UF()/MF() font sizes - those already apply USER_SCALE
    themselves. For *window/dialog* geometry, use scaled_window() instead -
    see its docstring for why."""
    return round(px * _SCALE * USER_SCALE)

def scaled_window(px: int) -> int:
    """Like scaled(), but specifically for window/Toplevel geometry
    (minsize/geometry calls) - and deliberately never shrinks below the
    DPI-only baseline. A UI Scale preset under 100% is meant to shrink text
    and padding so more fits in the same window, not to shrink the window
    itself in lockstep - doing the latter was what clipped the nav bar and
    the About tab's rows at 90%, since the window got narrower while the
    text inside it only got slightly smaller. Scale presets over 100% still
    grow the window, since bigger text does need more room."""
    return round(px * _SCALE * max(1.0, USER_SCALE))

def scaled_subsample(divisor: int) -> int:
    """Shrink a fixed subsample() divisor on high-DPI displays (and for the
    user's UI Scale preset) so icons stay physically the same size instead
    of also shrinking with the higher pixel density."""
    return max(1, round(divisor / (_SCALE * USER_SCALE)))

# ── Colour palette (Windows 11 Dark Graphite + Electric Blue/Indigo) ──────────
C_DARK = {
    "bg":           "#10141E",
    "panel":        "#151C29",
    "panel2":       "#1A2231",
    "panel3":       "#222D40",
    "border":       "#273248",
    "border_hi":    "#818CF8",
    "accent":       "#568CFF",
    "accent_hi":    "#7BA6FF",
    "accent_soft":  "#182644",
    "accent2":      "#818CF8",
    "warn":         "#F59E0B",
    "warn_soft":    "#2B1E0A",
    "danger":       "#F87171",
    "danger_soft":  "#2D161B",
    "text":         "#F8FAFC",
    "yumi":         "#7BA6FF",
    "muted":        "#94A3B8",
    "success":      "#34D399",
    "success_soft": "#0E2A22",
    "usb":          "#818CF8",
    "usb_soft":     "#1C2042",
    "entry_bg":     "#0D111A",
}

C_LIGHT = {
    "bg":           "#f3f5f9",
    "panel":        "#ffffff",
    "panel2":       "#eaeff7",
    "panel3":       "#dce4f2",
    "border":       "#d6deeb",
    "border_hi":    "#4f46e5",
    "accent":       "#2563eb",
    "accent_hi":    "#1d4ed8",
    "accent_soft":  "#e0ecff",
    "accent2":      "#4f46e5",
    "warn":         "#b45309",
    "warn_soft":    "#fef3c7",
    "danger":       "#dc2626",
    "danger_soft":  "#fee2e2",
    "text":         "#0f172a",
    "yumi":         "#1d4ed8",
    "muted":        "#475569",
    "success":      "#059669",
    "success_soft": "#d1fae5",
    "usb":          "#4338ca",
    "usb_soft":     "#e0e7ff",
    "entry_bg":     "#ffffff",
}

# THEME is normally controlled from the About tab's Light/Dark toggle, which
# persists the choice to SETTINGS_PATH and restarts the app to apply it
# (a live in-place theme swap isn't reliable across every widget, and doesn't
# survive a compiled one-file binary relaunch anyway - restarting sidesteps
# both problems). "dark" is the default for first-run / no saved preference.
_THEMES = {"dark": C_DARK, "light": C_LIGHT}
THEME = _SETTINGS.get("theme", "dark")
if THEME not in _THEMES:
    THEME = "dark"
C = _THEMES[THEME]

CAT_ICONS = {
    # Plain Unicode BMP symbols - render reliably on Linux X11 via DejaVu/Noto
    "Linux-ISOs":         "●",   # ●  MEDIUM CIRCLE
    "Tiny-Distros":       "◆",   # ◆  BLACK DIAMOND
    "Anonymous-Browsers": "■",   # ■  BLACK SQUARE
    "AntiVirus-Utilities":"★",   # ★  BLACK STAR
    "System-Tools":       "▲",   # ▲  BLACK UP-POINTING TRIANGLE
    "Penetration-Testing":"☠",   # ☠  SKULL AND CROSSBONES
    "Windows-Installers": "□",   # □  WHITE SQUARE
    "Windows-PE":         "△",   # △  WHITE UP-POINTING TRIANGLE
    "Windows-On-VHD":     "◊",   # ◊  LOZENGE
    "Unlisted ISOs":      "○",   # ○  WHITE CIRCLE
}

CAT_COLORS = {
    "Linux-ISOs":         "#f59e42",
    "Tiny-Distros":       "#6ee7b7",
    "Anonymous-Browsers": "#818cf8",
    "AntiVirus-Utilities":"#f87171",
    "System-Tools":       "#4f8ef7",
    "Penetration-Testing":"#e879f9",
    "Windows-Installers": "#38bdf8",
    "Windows-PE":         "#fb923c",
    "Windows-On-VHD":     "#a3e635",
    "Unlisted ISOs":      "#94a3b8",
}


# Everything defined here, for yumi_gui's star import (names a failed
# optional import never bound are left out).
__all__ = [_n for _n in (
    '_UI_FONT_FAMILY',
    '_MONO_FONT_FAMILY',
    '_UI_FONT_CANDIDATES',
    '_MONO_FONT_CANDIDATES',
    '_resolve_font_family',
    '_init_fonts',
    'UF',
    'MF',
    'FONT_SIZE_ADJUST',
    '_SCALE',
    'USER_SCALE',
    '_detect_scale',
    '_init_scale',
    'scaled',
    'scaled_window',
    'scaled_subsample',
    'C_DARK',
    'C_LIGHT',
    '_THEMES',
    'THEME',
    'C',
    'CAT_ICONS',
    'CAT_COLORS',
) if _n in globals()]
