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

# ── Colour palette (Bootstrap 5.3 Dark & Light Theme Tokens) ──────────────────
C_DARK = {
    "bg":            "#12161b",
    "panel":         "#1b2026",
    "panel2":        "#212529",
    "panel3":        "#2b3035",
    "border":        "#343a40",
    "border_hi":     "#495057",
    "accent":        "#3d8bfd",
    "accent_hi":     "#6ea8fe",
    "accent_soft":   "#031633",
    "accent_text":   "#6ea8fe",
    "accent_border": "#084298",
    "accent2":       "#8540f5",
    "accent2_soft":  "#1f0c47",
    "warn":          "#ffc107",
    "warn_soft":     "#332701",
    "warn_text":     "#ffda6a",
    "warn_border":   "#997404",
    "danger":        "#ea5b68",
    "danger_soft":   "#2c0b0e",
    "danger_text":   "#ea868f",
    "danger_border": "#842029",
    "info":          "#3dd5f3",
    "info_soft":     "#032830",
    "info_text":     "#6edff6",
    "info_border":   "#087990",
    "text":          "#f8f9fa",
    "yumi":          "#6ea8fe",
    "muted":         "#adb5bd",
    "success":       "#20c997",
    "success_soft":  "#051b11",
    "success_text":  "#75b798",
    "success_border":"#0f5132",
    "usb":           "#6ea8fe",
    "usb_soft":      "#031633",
    "entry_bg":      "#15191f",
    # Authentic Bootstrap 5 solid button fills (.btn-primary / .btn-success / .btn-danger)
    "bs_primary":        "#0d6efd",
    "bs_primary_hover":  "#0b5ed7",
    "bs_primary_border": "#0a58ca",
    "bs_indigo":         "#6610f2",
    "bs_success":        "#198754",
    "bs_success_hover":  "#157347",
    "bs_success_border": "#146c43",
    "bs_danger":         "#dc3545",
    "bs_danger_hover":   "#bb2d3b",
    "bs_danger_border":  "#b02a37",
    "bs_warning":        "#ffc107",
    "bs_warning_hover":  "#ffca2c",
    "bs_info":           "#0dcaf0",
    "bs_info_hover":     "#31d2f2",
}

C_LIGHT = {
    "bg":            "#f8f9fa",
    "panel":         "#ffffff",
    "panel2":        "#eef1f5",
    "panel3":        "#e2e6ea",
    "border":        "#dee2e6",
    "border_hi":     "#adb5bd",
    "accent":        "#0d6efd",
    "accent_hi":     "#0b5ed7",
    "accent_soft":   "#cfe2ff",
    "accent_text":   "#052c65",
    "accent_border": "#9ec5fe",
    "accent2":       "#6610f2",
    "accent2_soft":  "#e0cffc",
    "warn":          "#997404",
    "warn_soft":     "#fff3cd",
    "warn_text":     "#664d03",
    "warn_border":   "#ffe69c",
    "danger":        "#dc3545",
    "danger_soft":   "#f8d7da",
    "danger_text":   "#58151c",
    "danger_border": "#f1aeb5",
    "info":          "#0aa2c0",
    "info_soft":     "#cff4fc",
    "info_text":     "#055160",
    "info_border":   "#9eeaf9",
    "text":          "#212529",
    "yumi":          "#0d6efd",
    "muted":         "#6c757d",
    "success":       "#198754",
    "success_soft":  "#d1e7dd",
    "success_text":  "#0a3622",
    "success_border":"#a3cfbb",
    "usb":           "#0d6efd",
    "usb_soft":      "#cfe2ff",
    "entry_bg":      "#ffffff",
    "bs_primary":        "#0d6efd",
    "bs_primary_hover":  "#0b5ed7",
    "bs_primary_border": "#0a58ca",
    "bs_indigo":         "#6610f2",
    "bs_success":        "#198754",
    "bs_success_hover":  "#157347",
    "bs_success_border": "#146c43",
    "bs_danger":         "#dc3545",
    "bs_danger_hover":   "#bb2d3b",
    "bs_danger_border":  "#b02a37",
    "bs_warning":        "#ffc107",
    "bs_warning_hover":  "#ffca2c",
    "bs_info":           "#0dcaf0",
    "bs_info_hover":     "#31d2f2",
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

CAT_BS_ICONS = {
    "Linux-ISOs":          "terminal",
    "Tiny-Distros":        "lightning-charge",
    "Anonymous-Browsers":  "shield-lock",
    "AntiVirus-Utilities": "shield-check",
    "System-Tools":        "sliders",
    "Penetration-Testing": "bug",
    "Windows-Installers":  "windows",
    "Windows-PE":          "pc-display",
    "Windows-On-VHD":      "hdd-stack",
    "Unlisted ISOs":       "disc",
}

CAT_COLORS = {
    "Linux-ISOs":         "#fd7e14",   # bs-orange
    "Tiny-Distros":       "#20c997",   # bs-teal
    "Anonymous-Browsers": "#6610f2",   # bs-indigo
    "AntiVirus-Utilities":"#dc3545",   # bs-red
    "System-Tools":       "#0d6efd",   # bs-blue
    "Penetration-Testing":"#d63384",   # bs-pink
    "Windows-Installers": "#0dcaf0",   # bs-cyan
    "Windows-PE":         "#ffc107",   # bs-yellow
    "Windows-On-VHD":     "#198754",   # bs-green
    "Unlisted ISOs":      "#adb5bd",   # bs-gray-500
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
    'CAT_BS_ICONS',
    'CAT_COLORS',
) if _n in globals()]
