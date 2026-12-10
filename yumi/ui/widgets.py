"""Reusable styled Tkinter/ttk UI widgets, scroll helpers, and spinners."""

from __future__ import annotations

from yumi_engine.errlog import ignored, recent as errlog_recent
from yumi_engine.core import *  # noqa: F401,F403
from yumi_engine.theme import *  # noqa: F401,F403
from yumi_engine.winraw import *  # noqa: F401,F403
from yumi_engine.drives import *  # noqa: F401,F403
from yumi_engine.imaging import *  # noqa: F401,F403
from yumi_engine.jobs import *  # noqa: F401,F403
from yumi_engine.testboot import *  # noqa: F401,F403
from yumi.config.paths import (
    APP_VERSION,
    AUTO_CHECK_FOR_UPDATES,
    PENDRIVELINUX_OS_URL,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_URL,
)

from yumi.ui.icons import bs_icon_rgba, draw_bs_icon, render_bs_icon

class RoundedBadge(tk.Label):
    """Anti-aliased capsule pill badge supporting dynamic text/bg/border updates."""

    def __init__(self, parent, text: str = "", bg: Optional[str] = None,
                 fg: Optional[str] = None, border: Optional[str] = None,
                 outer_bg: Optional[str] = None, font=None,
                 padx: int = 9, pady: int = 2, radius: Optional[int] = None,
                 highlightbackground: Optional[str] = None, **kw):
        try:
            pbg = outer_bg or parent.cget("bg")
        except Exception:
            pbg = C["bg"]
        if not (isinstance(pbg, str) and pbg.startswith("#")):
            pbg = C["bg"]
        self._outer_bg = pbg
        self._pill_fill = bg or C["panel2"]
        self._pill_brd = border or highlightbackground or C["border"]
        self._pill_font = font or UF(8, "bold")
        self._pill_px = padx
        self._pill_py = pady
        self._pill_rad = radius
        self._pill_img = None
        self._pill_text = text

        super().__init__(
            parent,
            text=text,
            fg=fg or C["text"],
            bg=pbg,
            font=self._pill_font,
            compound="center",
            bd=0,
            highlightthickness=0,
            **kw,
        )
        self._rebuild_pill()

    def _rebuild_pill(self):
        txt = self._pill_text or ""
        try:
            import tkinter.font as _tkfont
            fobj = _tkfont.Font(font=self._pill_font)
            tw = fobj.measure(txt) if txt else 0
            th = fobj.metrics("linespace")
        except Exception:
            tw = max(16, len(txt) * 7)
            th = 14
        w = max(scaled(24), tw + scaled(self._pill_px) * 2)
        h = max(scaled(20), th + scaled(self._pill_py) * 2)
        r = min(scaled(9) if self._pill_rad is None else self._pill_rad, max(4, h // 2 - 1))
        img = _make_round_rect_img(w, h, r, self._pill_fill, self._pill_brd,
                                   self._outer_bg, master=self)
        if img is not None:
            self._pill_img = img
            super().configure(image=img, bg=self._outer_bg, width=w, height=h)
        else:
            super().configure(image="", bg=self._pill_fill,
                              highlightthickness=1, highlightbackground=self._pill_brd)

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
        dirty = False
        if "text" in kw:
            new_t = str(kw["text"])
            if new_t != self._pill_text:
                self._pill_text = new_t
                dirty = True
        if "bg" in kw:
            self._pill_fill = kw.pop("bg") or C["panel2"]
            dirty = True
        if "background" in kw:
            self._pill_fill = kw.pop("background") or C["panel2"]
            dirty = True
        if "border" in kw:
            self._pill_brd = kw.pop("border") or C["border"]
            dirty = True
        if "highlightbackground" in kw:
            self._pill_brd = kw.pop("highlightbackground") or C["border"]
            dirty = True
        if "font" in kw:
            self._pill_font = kw["font"]
            dirty = True
        res = super().configure(**kw) if kw else None
        if dirty:
            self._rebuild_pill()
        return res

    config = configure


class DropPill(RoundedBadge):
    """A place to drop files that can also be clicked to browse."""

    def __init__(self, parent, text, command=None):
        super().__init__(
            parent, text=text, bg=C["panel2"], fg=C["accent"],
            border=C["border"], font=UF(9, "bold"),
            padx=11, pady=3, cursor="hand2",
        )
        self._flash_after = None
        if command:
            self.bind("<Button-1>", lambda e: command())
        self.bind("<Enter>", lambda e: self.configure(highlightbackground=C["accent"]))
        self.bind("<Leave>", lambda e: self.set_active(False))

    def set_active(self, on: bool):
        _drop_light(self, on)

    def flash(self, ms: int = 700):
        _drop_flash(self, ms)


def _drop_light(widget, on: bool):
    """Light / unlight a drop target's border (a DropPill, RoundedCard, or Frame)."""
    col = C["accent"] if on else C["border"]
    try:
        if hasattr(widget, "set_colors"):
            widget.set_colors(border=col)
        elif hasattr(getattr(widget, "master", None), "set_colors"):
            widget.master.set_colors(border=col)
        else:
            widget.configure(highlightbackground=col)
    except Exception:
        ignored()


def _drop_flash(widget, ms: int = 700):
    _drop_light(widget, True)
    prev = getattr(widget, "_yumi_flash_after", None)
    if prev:
        try:
            widget.after_cancel(prev)
        except Exception:
            ignored()
    try:
        widget._yumi_flash_after = widget.after(ms, lambda: _drop_light(widget, False))
    except Exception:
        ignored()


def _apply_window_chrome(win) -> None:
    """Apply dark titlebar and subtle rounded corners on Windows 10/11 when
    running in dark theme. Safe no-op on Linux or older Windows builds."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        if not hwnd:
            hwnd = win.winfo_id()
        dark_val = ctypes.c_int(1 if THEME == "dark" else 0)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win11 / Win10 20H1+), 19 (older Win10)
        for attr in (20, 19):
            try:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
            except Exception:
                pass
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2 (Windows 11)
        corner_round = ctypes.c_int(2)
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(corner_round), ctypes.sizeof(corner_round))
        except Exception:
            pass
    except Exception:
        ignored()


def _set_windows_app_id(app_id: str = "YUMI.Multiboot.Studio") -> None:
    """Register a dedicated Windows AppUserModelID before Tk() creation so the
    taskbar pins and renders YUMI's own exe/window icon instead of Python's or Tk's."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        ignored()


def _apply_windows_taskbar_icon(win, ico_path: Optional[Path] = None) -> None:
    """Bind the YUMI multi-size .ico (and embedded .exe icon fallback) directly onto
    the Win32 top-level window HWND via WM_SETICON so frozen Nuitka/PyInstaller
    .exe builds always show the crisp YUMI logo in the Windows taskbar and Alt-Tab."""
    if not IS_WINDOWS:
        return
    candidates = []
    if ico_path is not None:
        candidates.append(Path(ico_path))
    candidates.extend([
        BASE_DIR / "yumi.ico",
        Path(__file__).resolve().parent.parent.parent / "yumi.ico",
        _portable_exe_dir() / "yumi.ico",
    ])
    resolved_ico: Optional[Path] = next((c for c in candidates if c and c.is_file()), None)
    if resolved_ico is not None:
        try:
            win.iconbitmap(default=str(resolved_ico))
        except Exception:
            ignored()

    def _apply_win32_hicon():
        try:
            if not win.winfo_exists():
                return
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            win.update_idletasks()
            wid = win.winfo_id()
            # GA_ROOT = 2 resolves the actual top-level overlapped window HWND
            hwnd = user32.GetAncestor(wid, 2) or user32.GetParent(wid) or wid
            if not hwnd:
                return
            WM_SETICON = 0x0080
            ICON_SMALL, ICON_BIG = 0, 1
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            h_big = 0
            h_small = 0
            if resolved_ico is not None:
                cx_big = user32.GetSystemMetrics(11) or 32   # SM_CXICON
                cx_sm = user32.GetSystemMetrics(49) or 16    # SM_CXSMICON
                h_big = user32.LoadImageW(None, str(resolved_ico), IMAGE_ICON, cx_big, cx_big, LR_LOADFROMFILE)
                h_small = user32.LoadImageW(None, str(resolved_ico), IMAGE_ICON, cx_sm, cx_sm, LR_LOADFROMFILE)
            if not h_big:
                exe_src = os.environ.get("NUITKA_ONEFILE_BINARY") or (
                    sys.executable if getattr(sys, "frozen", False) else sys.argv[0]
                )
                if exe_src and Path(exe_src).is_file():
                    big_ptr = wintypes.HICON()
                    sm_ptr = wintypes.HICON()
                    cnt = ctypes.windll.shell32.ExtractIconExW(
                        str(exe_src), 0, ctypes.byref(big_ptr), ctypes.byref(sm_ptr), 1
                    )
                    if cnt > 0:
                        h_big = big_ptr.value or 0
                        h_small = sm_ptr.value or h_big
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
            if h_small or h_big:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small or h_big)
            win._win32_hicons = (h_big, h_small)
        except Exception:
            ignored()

    _apply_win32_hicon()
    try:
        win.after(60, _apply_win32_hicon)
    except Exception:
        ignored()


def _configure_ttk_styles(root) -> None:
    """Configure crisp, theme-matched ttk styles (Combobox, Scrollbar, Treeview,
    Progressbar) using the 'clam' theme so controls feel cohesive in both Dark
    and Light modes."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        ignored()

    _ui_font = UF(9)
    root.option_add("*Font", _ui_font)
    style.configure(".", font=_ui_font, background=C["bg"], foreground=C["text"])

    # Combobox (.form-select aesthetic)
    style.configure(
        "TCombobox",
        fieldbackground=C["entry_bg"],
        background=C["panel2"],
        foreground=C["text"],
        bordercolor=C["border"],
        lightcolor=C["border"],
        darkcolor=C["border"],
        selectbackground=C["accent_soft"],
        selectforeground=C.get("accent_text", C["text"]),
        arrowcolor=C["muted"],
        padding=(8, 5),
        relief="flat",
        font=_ui_font,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", C["entry_bg"]), ("disabled", C["panel"])],
        background=[("active", C["panel3"]), ("pressed", C["panel3"])],
        bordercolor=[("focus", C.get("bs_primary", C["accent"])), ("active", C["border_hi"])],
        arrowcolor=[("active", C["text"]), ("focus", C["accent"])],
    )
    root.option_add("*TCombobox*Listbox.background", C["panel"])
    root.option_add("*TCombobox*Listbox.foreground", C["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", C["accent_soft"])
    root.option_add("*TCombobox*Listbox.selectForeground", C["text"])

    # Scrollbars (slim, arrowless, theme-matched)
    style.layout("Vertical.TScrollbar", [
        ("Vertical.Scrollbar.trough", {
            "sticky": "ns",
            "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})],
        })
    ])
    style.layout("Horizontal.TScrollbar", [
        ("Horizontal.Scrollbar.trough", {
            "sticky": "ew",
            "children": [("Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})],
        })
    ])
    for orient in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(
            orient,
            troughcolor=C["bg"],
            background=C["panel3"],
            bordercolor=C["bg"],
            lightcolor=C["panel3"],
            darkcolor=C["panel3"],
            gripcount=0,
            borderwidth=0,
            relief="flat",
            width=scaled(7),
        )
        style.map(
            orient,
            background=[("active", C["border_hi"]), ("pressed", C["accent"])],
        )

    # Progressbar
    style.configure(
        "TProgressbar",
        troughcolor=C["panel2"],
        background=C["accent"],
        bordercolor=C["panel2"],
        lightcolor=C["accent"],
        darkcolor=C["accent"],
        borderwidth=0,
        thickness=scaled(6),
    )

    # Distro Treeview (Fix Tk 8.6.12 tag color mapping)
    def _fixed_map(option):
        return [
            elm for elm in style.map("Treeview", query_opt=option)
            if elm[:2] != ("!disabled", "!selected")
        ]

    style.map(
        "Treeview",
        foreground=_fixed_map("foreground"),
        background=_fixed_map("background"),
    )
    style.layout("Distro.Treeview", [
        ("Distro.Treeview.treearea", {"sticky": "nswe"})
    ])
    style.configure(
        "Distro.Treeview",
        background=C["panel"],
        fieldbackground=C["panel"],
        foreground=C["text"],
        bordercolor=C["panel"],
        lightcolor=C["panel"],
        darkcolor=C["panel"],
        borderwidth=0,
        relief="flat",
        rowheight=scaled(36),
        font=UF(10),
    )
    style.map(
        "Distro.Treeview",
        background=[("selected", C["accent_soft"])],
        foreground=[("selected", C.get("accent_text", C.get("accent_hi", C["accent"])))],
    )


def styled_scrollbar(parent, **kw):
    """Sleek theme-matched ttk.Scrollbar."""
    return ttk.Scrollbar(parent, **kw)


def styled_entry(parent, **kw):
    """Crisp flat Entry with a subtle hairline border that lights up on focus."""
    defaults = dict(
        bg=C["entry_bg"],
        fg=C["text"],
        insertbackground=C["text"],
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=C["border"],
        highlightcolor=C["accent"],
        font=UF(10),
    )
    defaults.update(kw)
    return tk.Entry(parent, **defaults)


class ModernScale(tk.Canvas):
    """Sleek rounded track + accent fill + circular thumb slider compatible
    with tk.Scale's variable, command, from_, to, resolution, get/set, and
    configure(state=...) API."""

    def __init__(self, parent, **kw):
        pbg = kw.pop("bg", None)
        if not pbg:
            try:
                pbg = parent.cget("bg")
            except Exception:
                pbg = C["panel"]
        if not (isinstance(pbg, str) and pbg.startswith("#")):
            pbg = C["panel"]
        self._from = float(kw.pop("from_", 0))
        self._to = float(kw.pop("to", 100))
        self._res = float(kw.pop("resolution", 1) or 1)
        self._var = kw.pop("variable", None)
        self._cmd = kw.pop("command", None)
        self._state = kw.pop("state", "normal")
        kw.pop("orient", None)
        kw.pop("fg", None)
        kw.pop("troughcolor", None)
        kw.pop("activebackground", None)
        kw.pop("highlightthickness", None)
        kw.pop("bd", None)
        kw.pop("relief", None)
        kw.pop("sliderrelief", None)
        kw.pop("width", None)
        kw.pop("sliderlength", None)
        kw.pop("showvalue", None)
        h = scaled(22)
        super().__init__(parent, height=h, bg=pbg, highlightthickness=0, bd=0,
                         cursor="hand2" if self._state == "normal" else "arrow", **kw)
        self._bg = pbg
        self._h = h
        self._hovered = False
        self._dragging = False
        self._val = float(self._var.get()) if self._var is not None else self._from
        self._syncing_var = False
        if self._var is not None:
            self._var.trace_add("write", self._on_var_write)
        self.bind("<Configure>", lambda _e: self._redraw(), add="+")
        self.bind("<Map>", lambda _e: self._redraw(), add="+")
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))

    def _snap(self, v: float) -> float:
        lo, hi = min(self._from, self._to), max(self._from, self._to)
        v = max(lo, min(hi, v))
        if self._res > 0:
            v = round((v - self._from) / self._res) * self._res + self._from
            v = max(lo, min(hi, v))
        return round(v, 6)

    def _on_var_write(self, *_a):
        if self._syncing_var or self._var is None:
            return
        try:
            nv = self._snap(float(self._var.get()))
            if nv != self._val:
                self._val = nv
                self._redraw()
        except Exception:
            pass

    def get(self):
        return self._val

    def set(self, val):
        nv = self._snap(float(val))
        if nv != self._val:
            self._val = nv
            if self._var is not None:
                self._syncing_var = True
                try:
                    self._var.set(int(nv) if self._res >= 1 and nv == int(nv) else nv)
                finally:
                    self._syncing_var = False
            self._redraw()

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
        if "state" in kw:
            self._state = kw.pop("state")
            super().configure(cursor="hand2" if self._state == "normal" else "arrow")
            self._redraw()
        if "bg" in kw:
            self._bg = kw["bg"]
        if kw:
            return super().configure(**kw)
        return None

    config = configure

    def _set_hover(self, on: bool):
        self._hovered = on
        self._redraw()

    def _val_from_x(self, x: float) -> float:
        w = max(self.winfo_width(), 20)
        pad = scaled(9)
        span = max(1, w - pad * 2)
        frac = max(0.0, min(1.0, (x - pad) / span))
        return self._snap(self._from + frac * (self._to - self._from))

    def _update_from_x(self, x: float):
        if self._state == "disabled":
            return
        nv = self._val_from_x(x)
        if nv != self._val:
            self._val = nv
            if self._var is not None:
                self._syncing_var = True
                try:
                    self._var.set(int(nv) if self._res >= 1 and nv == int(nv) else nv)
                finally:
                    self._syncing_var = False
            self._redraw()
            if self._cmd:
                try:
                    self._cmd(str(int(nv) if nv == int(nv) else nv))
                except Exception:
                    ignored()

    def _on_press(self, e):
        if self._state == "disabled":
            return
        self._dragging = True
        self._update_from_x(e.x)

    def _on_drag(self, e):
        if self._dragging and self._state != "disabled":
            self._update_from_x(e.x)

    def _on_release(self, _e):
        self._dragging = False
        self._redraw()

    def _redraw(self):
        w = self.winfo_width()
        h = max(self.winfo_height(), self._h)
        if w <= 12 or not self.winfo_ismapped():
            return
        self.delete("all")
        cy = h / 2
        pad = scaled(9)
        x0, x1 = pad, w - pad
        span = max(1, x1 - x0)
        denom = (self._to - self._from) or 1.0
        frac = max(0.0, min(1.0, (self._val - self._from) / denom))
        kx = x0 + frac * span
        tr_r = scaled(3)
        enabled = (self._state != "disabled")
        track_fill = C["panel2"]
        track_bd = C["border"]
        active_fill = C["accent"] if enabled else C["border"]
        self.create_line(x0, cy, x1, cy, width=tr_r * 2, capstyle="round",
                         fill=track_bd)
        self.create_line(x0, cy, x1, cy, width=max(2, tr_r * 2 - 2), capstyle="round",
                         fill=track_fill)
        if kx > x0 + 1:
            self.create_line(x0, cy, kx, cy, width=max(2, tr_r * 2 - 1), capstyle="round",
                             fill=active_fill)
        kr = scaled(7 if (self._hovered or self._dragging) and enabled else 6)
        knob_fill = "#ffffff" if enabled else C["panel3"]
        knob_outline = C["accent"] if enabled else C["border"]
        self.create_oval(kx - kr, cy - kr, kx + kr, cy + kr,
                         fill=knob_fill, outline=knob_outline, width=2)


def styled_scale(parent, **kw):
    """Modern rounded slider control with accent fill and circular thumb."""
    return ModernScale(parent, **kw)


def _tk_interp_root(master=None):
    """Return the Tk root owning `master` (or the current default root)."""
    if master is not None:
        try:
            return master._root()
        except Exception:
            pass
    return tk._default_root


def bs_badge_colors(kind: str = "secondary") -> Tuple[str, str, str]:
    """Return `(bg, fg, border)` following Bootstrap 5.3 subtle badge tokens."""
    k = str(kind or "secondary").lower()
    if k in ("primary", "accent"):
        return C["accent_soft"], C.get("accent_text", C["accent"]), C.get("accent_border", C["border_hi"])
    if k == "indigo":
        return C.get("accent2_soft", C["accent_soft"]), C.get("accent2", C["accent"]), C.get("accent_border", C["border_hi"])
    if k == "success":
        return C["success_soft"], C.get("success_text", C["success"]), C.get("success_border", C["success"])
    if k in ("warning", "warn"):
        return C["warn_soft"], C.get("warn_text", C["warn"]), C.get("warn_border", C["warn"])
    if k == "danger":
        return C["danger_soft"], C.get("danger_text", C["danger"]), C.get("danger_border", C["danger"])
    if k == "info":
        return C.get("info_soft", C["accent_soft"]), C.get("info_text", C.get("info", C["accent"])), C.get("info_border", C["border_hi"])
    return C["panel2"], C["muted"], C["border"]


def _make_round_rect_img(w: int, h: int, radius: int, fill_hex: str,
                         border_hex: Optional[str] = None,
                         outer_bg_hex: Optional[str] = None,
                         master=None,
                         icon_name: Optional[str] = None,
                         icon_color: Optional[str] = None,
                         icon_px: int = 14,
                         icon_pos: Optional[Tuple[int, int]] = None):
    """Render an anti-aliased rounded rectangle ImageTk.PhotoImage via PIL
    supersampling, optionally compositing a crisp Bootstrap Icon inside.
    Returns None if Pillow is unavailable."""
    if not _PIL_AVAILABLE or w < 4 or h < 4:
        return None
    root = _tk_interp_root(master)
    if root is None:
        return None
    cache = getattr(root, "_yumi_round_img_cache", None)
    if cache is None:
        cache = {}
        try:
            root._yumi_round_img_cache = cache
        except Exception:
            pass
    outer = outer_bg_hex or C["bg"]
    key = (w, h, radius, fill_hex, border_hex, outer, icon_name, icon_color, icon_px, icon_pos)
    cached = cache.get(key)
    if cached is not None:
        try:
            root.tk.call("image", "type", str(cached))
            return cached
        except tk.TclError:
            cache.pop(key, None)
    if len(cache) > 600:
        cache.clear()
    ss = 3
    sw, sh = w * ss, h * ss
    sr = max(2, radius * ss)
    try:
        outer_rgb = _hex_to_rgb(outer)
        fill_rgb = _hex_to_rgb(fill_hex)
    except Exception:
        return None
    img = Image.new("RGB", (sw, sh), outer_rgb)
    draw = ImageDraw.Draw(img)
    if border_hex and border_hex != fill_hex:
        try:
            border_rgb = _hex_to_rgb(border_hex)
            draw.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, fill=border_rgb)
            inset = ss
            inner_r = max(1, sr - inset)
            draw.rounded_rectangle(
                [inset, inset, sw - 1 - inset, sh - 1 - inset],
                radius=inner_r, fill=fill_rgb,
            )
        except Exception:
            draw.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, fill=fill_rgb)
    else:
        draw.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, fill=fill_rgb)
    img = img.resize((w, h), Image.LANCZOS)
    if icon_name:
        ic_rgba = bs_icon_rgba(icon_name, max(10, int(icon_px)), icon_color or "#ffffff")
        if ic_rgba is not None:
            ix, iy = icon_pos if icon_pos is not None else ((w - ic_rgba.width) // 2, (h - ic_rgba.height) // 2)
            base_rgba = img.convert("RGBA")
            base_rgba.alpha_composite(ic_rgba, dest=(max(2, int(ix)), max(1, int(iy))))
            img = base_rgba.convert("RGB")
    photo = ImageTk.PhotoImage(img, master=root)
    cache[key] = photo
    return photo


class GradientStrip(tk.Canvas):
    """Bootstrap 5 signature horizontal gradient accent bar (Primary -> Indigo)."""

    def __init__(self, parent, height: int = 3, color_a: Optional[str] = None,
                 color_b: Optional[str] = None, **kw):
        c_a = color_a or C.get("bs_primary", C["accent"])
        c_b = color_b or C.get("bs_indigo", C.get("accent2", C["usb"]))
        super().__init__(parent, height=max(1, height), bg=c_a, bd=0, highlightthickness=0, **kw)
        self._ca = _hex_to_rgb(c_a)
        self._cb = _hex_to_rgb(c_b)
        self._h = max(1, height)
        self._last_w = 0
        self.bind("<Configure>", lambda e: self._draw(e.width), add="+")

    def _draw(self, w: int):
        if w < 4 or w == self._last_w:
            return
        self._last_w = w
        self.delete("all")
        step = max(2, w // 48)
        r1, g1, b1 = self._ca
        r2, g2, b2 = self._cb
        for x in range(0, w, step):
            t = x / max(1, w - 1)
            color = f"#{int(r1 + (r2 - r1) * t):02x}{int(g1 + (g2 - g1) * t):02x}{int(b1 + (b2 - b1) * t):02x}"
            self.create_rectangle(x, 0, min(w, x + step), self._h, fill=color, outline="")


class RoundedCard(tk.Frame):
    """Panel container with smooth anti-aliased rounded corners and 1px hairline border."""

    def __init__(self, parent, *, bg: Optional[str] = None, border: Optional[str] = None,
                 outer_bg: Optional[str] = None, radius: Optional[int] = None,
                 pad: int = 3, padx: Optional[int] = None, pady: Optional[int] = None, **kw):
        try:
            pbg = outer_bg or parent.cget("bg")
        except Exception:
            pbg = C["bg"]
        if not (isinstance(pbg, str) and pbg.startswith("#")):
            pbg = C["bg"]
        fill = bg or C["panel"]
        brd = border or C["border"]
        super().__init__(parent, bg=pbg, bd=0, highlightthickness=0, **kw)
        self._outer_bg = pbg
        self._fill = fill
        self._border = brd
        self._radius = scaled(10) if radius is None else radius
        self._last_sz = (0, 0)
        self._bg_img = None

        self._canvas = tk.Canvas(self, bg=pbg, bd=0, highlightthickness=0)
        self._canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        px = max(pad, pad if padx is None else padx)
        py = max(pad, pad if pady is None else pady)
        self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
        self.body.pack(fill="both", expand=True, padx=px, pady=py)

        self.bind("<Configure>", lambda _e: self._schedule_redraw(), add="+")
        self.bind("<Map>", lambda _e: self._schedule_redraw(), add="+")

    def set_colors(self, *, fill: Optional[str] = None, border: Optional[str] = None):
        if fill:
            self._fill = fill
            try:
                self.body.configure(bg=fill)
            except Exception:
                ignored()
        if border:
            self._border = border
        self._last_sz = (0, 0)
        self._redraw()

    def _schedule_redraw(self):
        if getattr(self, "_redraw_pending", False):
            return
        self._redraw_pending = True
        try:
            self.after_idle(self._redraw)
        except Exception:
            self._redraw_pending = False

    def _redraw(self):
        self._redraw_pending = False
        try:
            w = self.winfo_width()
            h = self.winfo_height()
        except Exception:
            return
        if w < 10 or h < 10:
            return
        if abs(w - self._last_sz[0]) < 2 and abs(h - self._last_sz[1]) < 2:
            return
        self._last_sz = (w, h)
        r = min(self._radius, max(4, min(w, h) // 2 - 2))
        img = _make_round_rect_img(w, h, r, self._fill, self._border, self._outer_bg, master=self)
        cv = self._canvas
        cv.delete("all")
        if img is not None:
            self._bg_img = img
            cv.create_image(0, 0, anchor="nw", image=img)
        else:
            cv.create_rectangle(0, 0, w - 1, h - 1, fill=self._fill, outline=self._border)
        try:
            self.body.lift()
        except Exception:
            ignored()


class RoundedProgressBar(tk.Canvas):
    """Anti-aliased rounded pill progress bar with a `.bar` shim exposing
    `.place(relwidth=...)` and `.configure(bg=...)` for seamless drop-in use."""

    class _BarShim:
        def __init__(self, owner: "RoundedProgressBar"):
            self._owner = owner

        def place(self, relwidth: Optional[float] = None, **_kw):
            if relwidth is not None:
                self._owner.set_fraction(float(relwidth))

        def configure(self, bg: Optional[str] = None, **_kw):
            if bg is not None:
                self._owner.set_fill(bg)

        config = configure

    def __init__(self, parent, height: int = 7, track_color: Optional[str] = None,
                 fill_color: Optional[str] = None, outer_bg: Optional[str] = None, **kw):
        try:
            pbg = outer_bg or parent.cget("bg")
        except Exception:
            pbg = C["bg"]
        if not (isinstance(pbg, str) and pbg.startswith("#")):
            pbg = C["bg"]
        super().__init__(parent, height=height, bg=pbg, highlightthickness=0, bd=0, **kw)
        self._h = height
        self._outer_bg = pbg
        self._track = track_color or C["panel2"]
        self._fill = fill_color or C["accent"]
        self._frac = 0.0
        self._imgs: list = []
        self.bar = self._BarShim(self)
        self.bind("<Configure>", lambda _e: self._redraw(), add="+")
        self.bind("<Map>", lambda _e: self._redraw(), add="+")

    def set_fraction(self, frac: float):
        self._frac = max(0.0, min(1.0, frac))
        self._redraw()

    def set_fill(self, color: str):
        self._fill = color
        self._redraw()

    def _redraw(self):
        w = max(self.winfo_width(), 2)
        h = max(self.winfo_height(), self._h)
        if w <= 4 or not self.winfo_ismapped():
            return
        self.delete("all")
        self._imgs.clear()
        r = max(2, h // 2)
        bd = C.get("border_hi", C["border"])
        track_img = _make_round_rect_img(w, h, r, self._track, bd, self._outer_bg, master=self)
        if track_img is not None:
            self._imgs.append(track_img)
            self.create_image(0, 0, anchor="nw", image=track_img)
        else:
            self.create_rectangle(0, 0, w, h, fill=self._track, outline=bd)

        fw = int(round(w * self._frac))
        if fw > 2:
            fw = max(fw, min(w, h))
            if _PIL_AVAILABLE:
                fill_img = _make_round_rect_img(fw, h, r, self._fill, None, self._track, master=self)
                if fill_img is not None:
                    self._imgs.append(fill_img)
                    self.create_image(0, 0, anchor="nw", image=fill_img)
                    return
            self.create_rectangle(0, 0, fw, h, fill=self._fill, outline="")


class ToggleSwitch(tk.Frame):
    """Sleek modern pill toggle switch backed by a BooleanVar."""

    def __init__(self, parent, text: str, variable: BooleanVar,
                 command: Optional[Callable] = None, bg: Optional[str] = None):
        try:
            pbg = bg or parent.cget("bg")
        except Exception:
            pbg = C["panel"]
        super().__init__(parent, bg=pbg, cursor="hand2")
        self._var = variable
        self._command = command
        self._bg = pbg
        self._sw_w = scaled(36)
        self._sw_h = scaled(20)
        self._canvas = tk.Canvas(self, width=self._sw_w, height=self._sw_h,
                                 bg=pbg, highlightthickness=0, bd=0, cursor="hand2")
        self._canvas.pack(side="left")
        self._lbl = tk.Label(self, text=text, bg=pbg, fg=C["text"],
                             font=UF(9, "bold"), cursor="hand2")
        self._lbl.pack(side="left", padx=(8, 0))
        self._imgs: list = []

        for w_ in (self, self._canvas, self._lbl):
            w_.bind("<Button-1>", self._toggle)
        self._var.trace_add("write", lambda *_a: self._draw())
        self._draw()

    def _toggle(self, _e=None):
        self._var.set(not bool(self._var.get()))
        if self._command:
            self._command()

    def _draw(self):
        c = self._canvas
        c.delete("all")
        self._imgs.clear()
        on = bool(self._var.get())
        w, h = self._sw_w, self._sw_h
        r = h // 2
        track_fill = C["accent"] if on else C["panel2"]
        track_border = C["accent"] if on else C["border_hi"]
        img = _make_round_rect_img(w, h, r, track_fill, track_border, self._bg, master=self)
        if img is not None:
            self._imgs.append(img)
            c.create_image(0, 0, anchor="nw", image=img)
        else:
            c.create_rectangle(0, 0, w, h, fill=track_fill, outline=track_border)
        pad = max(2, scaled(3))
        d = h - pad * 2
        kx = (w - pad - d) if on else pad
        knob_color = "#ffffff" if on else C["muted"]
        if _PIL_AVAILABLE:
            ss = 3
            kimg = Image.new("RGBA", (d * ss, d * ss), (0, 0, 0, 0))
            ImageDraw.Draw(kimg).ellipse([0, 0, d * ss - 1, d * ss - 1], fill=_hex_to_rgb(knob_color))
            kimg = kimg.resize((d, d), Image.LANCZOS)
            kp = ImageTk.PhotoImage(kimg, master=_tk_interp_root(self))
            self._imgs.append(kp)
            c.create_image(kx, pad, anchor="nw", image=kp)
        else:
            c.create_oval(kx, pad, kx + d, pad + d, fill=knob_color, outline="")


def bs_alert(parent, title: str = "", text: str = "", kind: str = "info",
             icon: Optional[str] = None, outer_bg: Optional[str] = None,
             radius: Optional[int] = None):
    """Bootstrap 5 `.alert` rounded banner card with subtle tinted surface,
    matched subtle border, and crisp left Bootstrap Icon."""
    fill_c, fg_c, brd_c = bs_badge_colors(kind)
    card = RoundedCard(
        parent, bg=fill_c, border=brd_c,
        outer_bg=outer_bg or C["bg"],
        radius=scaled(10) if radius is None else radius,
        padx=scaled(12), pady=scaled(9), pad=3,
    )
    row = tk.Frame(card.body, bg=fill_c)
    row.pack(fill="x")
    default_icons = {
        "info": "info-circle",
        "primary": "info-circle",
        "accent": "info-circle",
        "success": "check-circle",
        "warning": "exclamation-triangle",
        "warn": "exclamation-triangle",
        "danger": "x-circle",
    }
    ic_name = icon or default_icons.get(str(kind).lower(), "info-circle")
    ic_cv = tk.Canvas(row, width=scaled(18), height=scaled(18), bg=fill_c, highlightthickness=0, bd=0)
    ic_cv.pack(side="left", anchor="n", padx=(0, scaled(10)), pady=(scaled(2), 0))
    draw_bs_icon(ic_cv, ic_name, fg_c, size=scaled(18))

    txt_box = tk.Frame(row, bg=fill_c)
    txt_box.pack(side="left", fill="x", expand=True)
    if title:
        tk.Label(txt_box, text=title, bg=fill_c, fg=fg_c, font=UF(9, "bold"),
                 anchor="w", justify="left").pack(fill="x")
    if text:
        body_lbl = tk.Label(txt_box, text=text, bg=fill_c, fg=C["text"],
                            font=UF(9), anchor="w", justify="left", wraplength=scaled(520))
        body_lbl.pack(fill="x", pady=(scaled(1) if title else 0, 0))
        txt_box.bind("<Configure>", lambda _e, lbl=body_lbl, box=txt_box: lbl.configure(
            wraplength=max(180, box.winfo_width() - 8)
        ), add="+")
    return card


def styled_button(parent, text, command=None, accent=False, danger=False,
                  success=False, ghost=False, pill: bool = True, small=False,
                  bold=False, variant: Optional[str] = None,
                  outline: bool = False, icon: Optional[str] = None, **kw):
    """Create a smooth rounded Bootstrap 5 Studio button with semantic variants,
    inline Bootstrap Icons (`bi-*`), hover states, disabled styling, and resize sync."""
    v = str(variant or "").lower()
    if not v:
        if danger:
            v = "danger"
        elif success:
            v = "success"
        elif accent:
            v = "primary"
        elif ghost:
            v = "outline-primary"
        else:
            v = "secondary"
    if outline and not v.startswith("outline-"):
        v = f"outline-{v}"

    if v == "primary":
        bg = C.get("bs_primary", "#0d6efd")
        fg = "#ffffff"
        hover_bg = C.get("bs_primary_hover", "#0b5ed7")
        border_c = C.get("bs_primary_border", bg)
        hover_border = C.get("accent_hi", hover_bg)
        dis_bg = _blend_hex(C["panel2"], bg, 0.25)
        dis_border = dis_bg
    elif v == "success":
        bg = C.get("bs_success", "#198754")
        fg = "#ffffff"
        hover_bg = C.get("bs_success_hover", "#157347")
        border_c = C.get("bs_success_border", bg)
        hover_border = hover_bg
        dis_bg = _blend_hex(C["panel2"], bg, 0.25)
        dis_border = dis_bg
    elif v == "danger":
        bg = C.get("bs_danger", "#dc3545")
        fg = "#ffffff"
        hover_bg = C.get("bs_danger_hover", "#bb2d3b")
        border_c = C.get("bs_danger_border", bg)
        hover_border = hover_bg
        dis_bg = _blend_hex(C["panel2"], bg, 0.22)
        dis_border = dis_bg
    elif v == "warning":
        bg = C.get("bs_warning", "#ffc107")
        fg = "#000000"
        hover_bg = C.get("bs_warning_hover", "#ffca2c")
        border_c = bg
        hover_border = hover_bg
        dis_bg = _blend_hex(C["panel2"], bg, 0.22)
        dis_border = dis_bg
    elif v == "info":
        bg = C.get("bs_info", "#0dcaf0")
        fg = "#000000"
        hover_bg = C.get("bs_info_hover", "#31d2f2")
        border_c = bg
        hover_border = hover_bg
        dis_bg = _blend_hex(C["panel2"], bg, 0.22)
        dis_border = dis_bg
    elif v.startswith("outline-"):
        sub_k = v.removeprefix("outline-")
        sub_fill, sub_fg, sub_brd = bs_badge_colors(sub_k)
        bg = sub_fill
        fg = sub_fg
        hover_bg = _blend_hex(sub_fill, C.get("bs_primary", C["accent"]), 0.22)
        border_c = sub_brd
        hover_border = C["accent"]
        dis_bg = C["panel"]
        dis_border = C["border"]
    else:  # Bootstrap 5 secondary button
        bg = C["panel2"] if THEME == "dark" else C["panel"]
        fg = C["text"]
        hover_bg = C["panel3"] if THEME == "dark" else C["panel2"]
        border_c = C["border_hi"] if THEME == "dark" else C["border_hi"]
        hover_border = C["accent"]
        dis_bg = C["panel"]
        dis_border = C["border"]

    pad = (16, 6) if (small and pill) else ((14, 6) if small else ((22, 9) if pill else (18, 9)))
    weight = "bold" if (bold or v in ("primary", "success", "danger", "warning", "info")) else "normal"
    btn_font = UF(9 if small else 10, weight)

    try:
        outer_bg = parent.cget("bg")
    except Exception:
        outer_bg = C["bg"]
    if not (isinstance(outer_bg, str) and outer_bg.startswith("#")):
        outer_bg = C["bg"]

    if _PIL_AVAILABLE:
        icon_px = scaled(13 if small else 15)
        icon_gap = scaled(8)

        def _layout_content(raw_txt: str, ic_name: Optional[str]):
            txt_s = str(raw_txt or "")
            try:
                import tkinter.font as _tkfont
                fobj = _tkfont.Font(font=btn_font)
                raw_w = fobj.measure(txt_s) if txt_s else 0
                line_h = fobj.metrics("linespace")
                sp_w = max(1.0, float(fobj.measure(" ") or 4))
            except Exception:
                raw_w = len(txt_s) * 7
                line_h = 15
                sp_w = 4.0

            if ic_name and txt_s:
                n_sp = max(2, math.ceil((icon_px + icon_gap) / sp_w))
                prefix = " " * n_sp
                disp = prefix + txt_s
                try:
                    pref_w = _tkfont.Font(font=btn_font).measure(prefix)
                    tot_span = _tkfont.Font(font=btn_font).measure(disp)
                except Exception:
                    pref_w = icon_px + icon_gap
                    tot_span = pref_w + raw_w
                w_m = max(scaled(40 if small else 58), int(tot_span) + pad[0] * 2)
                h_m = max(scaled(28 if small else 36), max(line_h, icon_px) + pad[1] * 2)
                return disp, w_m, h_m, int(tot_span), int(pref_w)
            elif ic_name:
                w_m = max(scaled(32 if small else 40), icon_px + pad[0] * 2)
                h_m = max(scaled(28 if small else 36), max(line_h, icon_px) + pad[1] * 2)
                return "", w_m, h_m, icon_px, 0
            else:
                w_m = max(scaled(34 if small else 52), raw_w + pad[0] * 2)
                h_m = max(scaled(28 if small else 36), line_h + pad[1] * 2)
                return txt_s, w_m, h_m, raw_w, 0

        def _pill_radius(rw: int, rh: int) -> int:
            max_r = max(5, min(rw, rh) // 2 - 1)
            if pill:
                return max_r
            return min(scaled(9 if small else 10), max_r)

        def _build_pill_imgs(rw: int, rh: int, master_w, raw_txt: str, ic_name: Optional[str]):
            r = _pill_radius(rw, rh)
            _, _, _, tot_span, pref_w = _layout_content(raw_txt, ic_name)
            if ic_name:
                if str(raw_txt or ""):
                    # Position icon safely to the left of raw_txt inside centered compound text
                    start_x = (rw - tot_span) / 2.0
                    ix = max(scaled(6), int(round(start_x + pref_w - icon_gap - icon_px)))
                else:
                    ix = (rw - icon_px) // 2
                iy = (rh - icon_px) // 2
                ipos = (ix, iy)
            else:
                ipos = None
            n_img = _make_round_rect_img(
                rw, rh, r, bg, border_c, outer_bg, master=master_w,
                icon_name=ic_name, icon_color=fg, icon_px=icon_px, icon_pos=ipos,
            )
            h_img = _make_round_rect_img(
                rw, rh, r, hover_bg, hover_border, outer_bg, master=master_w,
                icon_name=ic_name, icon_color=fg, icon_px=icon_px, icon_pos=ipos,
            )
            d_img = _make_round_rect_img(
                rw, rh, r, dis_bg, dis_border, outer_bg, master=master_w,
                icon_name=ic_name, icon_color=C["muted"], icon_px=icon_px, icon_pos=ipos,
            )
            return [n_img, h_img, d_img]

        raw_init = str(text or "")
        disp_init, init_w, init_h, _, _ = _layout_content(raw_init, icon)
        init_imgs = _build_pill_imgs(init_w, init_h, parent, raw_init, icon)
        init_state = str(kw.get("state", "normal"))
        start_img = init_imgs[2] if init_state == "disabled" and init_imgs[2] is not None else init_imgs[0]
        btn = tk.Button(
            parent,
            text=disp_init,
            command=command,
            image=start_img if start_img is not None else "",
            compound="center",
            bg=outer_bg,
            fg=fg,
            activebackground=outer_bg,
            activeforeground=fg,
            disabledforeground="#6c757d" if THEME == "dark" else "#9aa2ac",
            relief="flat",
            cursor="hand2" if init_state != "disabled" else "arrow",
            font=btn_font,
            padx=0,
            pady=0,
            bd=0,
            highlightthickness=0,
            **kw,
        )
        btn._pill_imgs = init_imgs
        btn._init_pill_sz = (init_w, init_h)
        btn._last_pill_sz = (init_w, init_h)
        btn._pill_hovered = False
        btn._raw_text = raw_init
        btn._btn_icon = icon

        _orig_configure = btn.configure
        _orig_cget = btn.cget

        def _pill_cget(key):
            if str(key) == "text":
                return getattr(btn, "_raw_text", "")
            return _orig_cget(key)

        btn.cget = _pill_cget

        def _select_active_img():
            try:
                st = str(_orig_cget("state"))
            except Exception:
                st = "normal"
            imgs = btn._pill_imgs
            if st == "disabled" and len(imgs) > 2 and imgs[2] is not None:
                return imgs[2]
            if btn._pill_hovered and imgs[1] is not None:
                return imgs[1]
            return imgs[0]

        def _sync_pill(w: int, h: int):
            rw = max(btn._init_pill_sz[0], w - 2)
            rh = max(btn._init_pill_sz[1], h - 2)
            imgs = _build_pill_imgs(rw, rh, btn, btn._raw_text, btn._btn_icon)
            if imgs[0] is not None and imgs[1] is not None:
                btn._pill_imgs = imgs
                img_sel = _select_active_img()
                if img_sel is not None:
                    _orig_configure(image=img_sel)

        def _pill_configure(cnf=None, **kwargs):
            merged = {}
            if isinstance(cnf, dict):
                merged.update(cnf)
            elif cnf is not None and not kwargs:
                return _orig_configure(cnf)
            merged.update(kwargs)

            icon_changed = "icon" in merged
            if icon_changed:
                btn._btn_icon = merged.pop("icon")
            text_changed = "text" in merged
            if text_changed:
                btn._raw_text = str(merged["text"] or "")

            if text_changed or icon_changed:
                disp, mw, mh, _, _ = _layout_content(btn._raw_text, btn._btn_icon)
                merged["text"] = disp
                btn._init_pill_sz = (mw, mh)

            res = _orig_configure(cnf, **kwargs) if (cnf is not None and kwargs and not text_changed and not icon_changed) else _orig_configure(**merged)

            if "state" in merged:
                st = str(merged["state"])
                if st == "disabled":
                    btn._pill_hovered = False
                _orig_configure(cursor="arrow" if st == "disabled" else "hand2")

            if text_changed or icon_changed:
                mw, mh = btn._init_pill_sz
                cur_w = max(mw, btn._last_pill_sz[0]) if btn.winfo_width() > mw + 4 else mw
                cur_h = max(mh, btn._last_pill_sz[1]) if btn.winfo_height() > mh + 4 else mh
                btn._last_pill_sz = (cur_w, cur_h)
                _sync_pill(cur_w, cur_h)
            elif "state" in merged:
                img_sel = _select_active_img()
                if img_sel is not None:
                    _orig_configure(image=img_sel)
            return res

        btn.configure = _pill_configure
        btn.config = _pill_configure

        def _on_cfg(e):
            if e.width <= 4 or e.height <= 4:
                return
            target_w = max(btn._init_pill_sz[0], e.width)
            target_h = max(btn._init_pill_sz[1], e.height)
            if abs(target_w - btn._last_pill_sz[0]) >= 2 or abs(target_h - btn._last_pill_sz[1]) >= 2:
                btn._last_pill_sz = (target_w, target_h)
                _sync_pill(target_w, target_h)

        def _on_enter(_e=None):
            try:
                if str(btn.cget("state")) != "disabled":
                    btn._pill_hovered = True
                    img_sel = _select_active_img()
                    if img_sel is not None:
                        _orig_configure(image=img_sel)
            except Exception:
                pass

        def _on_leave(_e=None):
            try:
                btn._pill_hovered = False
                img_sel = _select_active_img()
                if img_sel is not None:
                    _orig_configure(image=img_sel)
            except Exception:
                pass

        btn.bind("<Configure>", _on_cfg, add="+")
        btn.bind("<Enter>", _on_enter, add="+")
        btn.bind("<Leave>", _on_leave, add="+")
        return btn

    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        disabledforeground=C["muted"],
        relief="flat",
        cursor="hand2",
        font=btn_font,
        padx=pad[0],
        pady=pad[1],
        bd=0,
        highlightthickness=1,
        highlightbackground=border_c,
        highlightcolor=hover_border,
        **kw,
    )

    def _on_enter(_e=None):
        try:
            if str(btn.cget("state")) != "disabled":
                btn.configure(bg=hover_bg, highlightbackground=hover_border)
        except Exception:
            pass

    def _on_leave(_e=None):
        try:
            if str(btn.cget("state")) != "disabled":
                btn.configure(bg=bg, highlightbackground=border_c)
        except Exception:
            pass

    btn.bind("<Enter>", _on_enter, add="+")
    btn.bind("<Leave>", _on_leave, add="+")
    return btn

def _pointer_inside(widget) -> bool:
    """True if the mouse pointer is over `widget` or any widget inside it."""
    try:
        w = widget.winfo_containing(widget.winfo_pointerx(), widget.winfo_pointery())
    except Exception:      # e.g. over a combobox popdown Tk doesn't know as a widget
        return False
    while w is not None:
        if w is widget:
            return True
        w = getattr(w, "master", None)
    return False

def _attach_wheel_scroll(canvas) -> None:
    """Mouse-wheel scrolling for a scrollable canvas list, with the pointer anywhere over
    it - rows included - not only over the scrollbar. Safe on lists that are rebuilt."""
    def _wheel(e):
        try:
            if not canvas.winfo_exists() or canvas.yview() == (0.0, 1.0):
                return
        except Exception:
            return
        if e.num == 4:
            canvas.yview_scroll(-1, "units")
        elif e.num == 5:
            canvas.yview_scroll(1, "units")
        elif e.delta:
            canvas.yview_scroll(int(-1 * (e.delta / 120)) or (-1 if e.delta > 0 else 1), "units")

    def _bind(_e=None):
        canvas.bind_all("<MouseWheel>", _wheel)
        canvas.bind_all("<Button-4>", _wheel)
        canvas.bind_all("<Button-5>", _wheel)

    def _unbind(_e=None):
        if canvas.winfo_exists() and _pointer_inside(canvas):
            return          # moved onto a row inside the list - keep scrolling
        canvas.unbind_all("<MouseWheel>")
        canvas.unbind_all("<Button-4>")
        canvas.unbind_all("<Button-5>")

    canvas.bind("<Enter>", _bind, add="+")
    canvas.bind("<Leave>", _unbind, add="+")
    # A rebuilt list gets no <Enter> until the mouse moves: take the wheel now if needed.
    canvas.after_idle(lambda: canvas.winfo_exists() and _pointer_inside(canvas) and _bind())


def _make_scrollable_container(parent, bg: Optional[str] = None,
                               on_resize: Optional[Callable[[int], None]] = None):
    """Create a non-oscillating grid Canvas + slim vertical Scrollbar + inner
    Frame with debounced scrollregion updates and smooth wheel scrolling.
    Returns `(outer_frame, canvas, inner_frame, sync_fn)`."""
    bg_c = bg or C["bg"]
    outer = tk.Frame(parent, bg=bg_c)
    outer.pack(fill="both", expand=True)
    outer.grid_rowconfigure(0, weight=1)
    outer.grid_columnconfigure(0, weight=1)

    canvas = tk.Canvas(outer, bg=bg_c, highlightthickness=0, bd=0)
    vbar = styled_scrollbar(outer, command=canvas.yview)
    canvas.grid(row=0, column=0, sticky="nsew")
    vbar.grid(row=0, column=1, sticky="ns")
    vbar.grid_remove()
    canvas.configure(yscrollcommand=vbar.set)

    inner = tk.Frame(canvas, bg=bg_c)
    inner_win = canvas.create_window((0, 0), window=inner, anchor="nw")
    state = {"pending": False, "vbar_shown": False, "last_bbox": None, "last_w": None}

    def _apply_scroll():
        state["pending"] = False
        try:
            if not canvas.winfo_exists():
                return
            bbox = canvas.bbox("all")
            if bbox and bbox != state["last_bbox"]:
                state["last_bbox"] = bbox
                canvas.configure(scrollregion=bbox)
            content_h = (bbox[3] - bbox[1]) if bbox else 0
            avail_h = canvas.winfo_height()
            need = content_h > avail_h and avail_h > 1
            if need != state["vbar_shown"]:
                state["vbar_shown"] = need
                if need:
                    vbar.grid()
                else:
                    vbar.grid_remove()
                    canvas.yview_moveto(0)
        except Exception:
            pass

    def _schedule_scroll(_e=None):
        if state["pending"]:
            return
        state["pending"] = True
        try:
            canvas.after_idle(_apply_scroll)
        except Exception:
            state["pending"] = False

    inner.bind("<Configure>", _schedule_scroll)

    def _on_canvas_cfg(e):
        if e.width > 1 and e.width != state["last_w"]:
            state["last_w"] = e.width
            canvas.itemconfigure(inner_win, width=e.width)
            if on_resize is not None:
                try:
                    on_resize(e.width)
                except Exception:
                    ignored()
        _schedule_scroll()

    canvas.bind("<Configure>", _on_canvas_cfg)
    _attach_wheel_scroll(canvas)
    return outer, canvas, inner, _apply_scroll


def divider(parent, **kw):
    return tk.Frame(parent, bg=C["border"], height=1, **kw)

class ToolTip:
    """A small delayed hover tooltip for any Tk widget - a borderless
    Toplevel with a single wrapped Label in it, positioned just under the
    widget. Works the same for buttons, checkboxes, comboboxes, or plain
    labels; nothing tied to a specific widget type.

    Usage is fire-and-forget - `ToolTip(widget, "explanation")` binds its
    own <Enter>/<Leave>/<ButtonPress> handlers and manages its own
    lifetime, so the caller doesn't need to keep a reference around (see
    the add_tooltip() convenience wrapper below, which is the form used
    throughout this file).
    """
    DELAY_MS = 500
    WRAP_PX = 280

    def __init__(self, widget, text: str):
        self.widget = widget
        self.text = text
        self._after_id = None
        self._tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel_pending()
        self._after_id = self.widget.after(self.DELAY_MS, self._show)

    def _cancel_pending(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                ignored()
            self._after_id = None

    def _show(self):
        self._after_id = None
        if self._tip is not None or not self.widget.winfo_exists():
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        try:
            self._tip.wm_attributes("-topmost", True)
        except Exception:
            ignored()
        self._tip.wm_geometry(f"+{x}+{y}")
        border = tk.Frame(self._tip, bg=C["border"], bd=0)
        border.pack()
        tk.Label(border, text=self.text, bg=C["panel2"], fg=C["text"],
                font=UF(9), justify="left", wraplength=self.WRAP_PX,
                padx=8, pady=5).pack(padx=1, pady=1)

    def _hide(self, _event=None):
        self._cancel_pending()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                ignored()
            self._tip = None


def add_tooltip(widget, text: str) -> ToolTip:
    """Attach a hover tooltip to any widget. See ToolTip for details."""
    return ToolTip(widget, text)


def _hex_to_rgb(h: str) -> Tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _blend_hex(a_hex: str, b_hex: str, t: float) -> str:
    """Linearly interpolates between two "#RRGGBB" colors at fraction t
    (0 -> a_hex, 1 -> b_hex), returning a "#RRGGBB" string.

    This is the pure-Tk fallback Spinner/IconSpinnerButton's _tick()
    fall back to when Pillow isn't installed (_PIL_AVAILABLE is False)
    and _make_breath_frames() can't pre-render actual image frames - the
    breathing dot is then drawn as a plain Tk canvas oval whose fill
    color has to be stepped by hand each tick instead. Was called from
    both of those fallback branches but never actually defined, which
    only ever surfaces on a machine without Pillow (a Pillow install
    skips this code path entirely via the pre-rendered _frames list),
    crashing _start_refresh_spinner() -> refresh_drives() before the
    drive scan itself ever runs - so no Pillow looked like "drives
    stopped being detected", when really the scan never started."""
    a = _hex_to_rgb(a_hex)
    b = _hex_to_rgb(b_hex)
    r, g, bl = (round(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return f"#{r:02x}{g:02x}{bl:02x}"


_BREATH_FRAMES = 30  # frames per full grow-and-shrink breath cycle


def _make_breath_frames(size: int, accent_hex: str, bg_hex: str,
                         min_r_frac: float, max_r_frac: float,
                         supersample: int = 6, master=None):
    """Pre-renders one full "breath" cycle (dot growing+brightening then
    shrinking+dimming, sine-eased) as a list of ImageTk.PhotoImage
    frames, via Pillow: drawn at `supersample`x resolution, softened
    with a light Gaussian blur for a glow-y edge, then downsampled with
    LANCZOS. That downsample step is what actually anti-aliases the
    edge - Tk's own canvas shapes have no anti-aliasing at all, which
    is why the plain-Tk oval/arc versions of this widget looked jagged
    at small sizes. Returns [] if Pillow isn't available; callers fall
    back to a plain Tk-drawn circle in that case."""
    if not _PIL_AVAILABLE:
        return []
    root = _tk_interp_root(master)
    ss = size * supersample
    bg_rgb = _hex_to_rgb(bg_hex)
    accent_rgb = _hex_to_rgb(accent_hex)
    blur_radius = supersample / 2.2
    cx = cy = ss / 2
    frames = []
    for i in range(_BREATH_FRAMES):
        t = (math.sin(2 * math.pi * i / _BREATH_FRAMES) + 1) / 2
        r = (min_r_frac + (max_r_frac - min_r_frac) * t) * ss
        color = tuple(round(bg_rgb[k] + (accent_rgb[k] - bg_rgb[k]) * t) for k in range(3))
        img = Image.new("RGB", (ss, ss), bg_rgb)
        ImageDraw.Draw(img).ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
        img = img.resize((size, size), Image.LANCZOS)
        frames.append(ImageTk.PhotoImage(img, master=root))
    return frames


class Spinner(tk.Canvas):
    """A small, fixed-footprint "busy" indicator: a single dot that
    breathes - growing and brightening, then shrinking and fading back
    toward the background, on a smooth sine wave. An original soft
    glow-pulse look (not any particular brand's mark), rendered via
    Pillow (see _make_breath_frames) so the edge is genuinely
    anti-aliased rather than a raw, jagged Tk-canvas shape.

    Fixed canvas size regardless of idle/spinning state, so nothing
    beside it ever gets bumped. Fully blank while idle/stopped.

    Usage: create once, pack/place it wherever the old spinner text
    used to live (or right beside it), then call start()/stop() around
    the background work, same as the old _start_x_spinner()/
    _stop_x_spinner() pair.
    """

    TICK_MS = 35

    def __init__(self, parent, size: int = 18, color: str = None,
                 bg: str = None, **kw):
        self._size = size
        bg_color = bg or C["panel"]
        super().__init__(parent, width=size, height=size,
                          bg=bg_color, highlightthickness=0, **kw)
        self._color = color or C["accent"]
        self._bg_color = bg_color
        self._after_id = None
        self._frame_idx = 0
        self._frames: List = []
        # Pure-Tk fallback (used only if Pillow isn't available)
        self._min_r = size * 0.14
        self._max_r = size * 0.34
        self._dot_id = self.create_oval(
            size / 2 - self._min_r, size / 2 - self._min_r,
            size / 2 + self._min_r, size / 2 + self._min_r,
            fill=bg_color, outline="")
        self._image_id = None

    def start(self):
        """Idempotent - safe to call again while already spinning."""
        if self._after_id is not None:
            return
        if not self._frames:
            self._frames = _make_breath_frames(
                self._size, self._color, self._bg_color, 0.14, 0.34, master=self)
        self._frame_idx = 0
        self._tick()

    def _tick(self):
        if self._frames:
            if self._image_id is None:
                self._image_id = self.create_image(
                    self._size / 2, self._size / 2, image=self._frames[0])
            self.itemconfig(self._image_id, image=self._frames[self._frame_idx])
            self._frame_idx = (self._frame_idx + 1) % len(self._frames)
        else:
            t = (math.sin(2 * math.pi * self._frame_idx / _BREATH_FRAMES) + 1) / 2
            r = self._min_r + (self._max_r - self._min_r) * t
            cx = cy = self._size / 2
            self.coords(self._dot_id, cx - r, cy - r, cx + r, cy + r)
            self.itemconfig(self._dot_id, fill=_blend_hex(self._bg_color, self._color, t))
            self._frame_idx = (self._frame_idx + 1) % _BREATH_FRAMES
        self._after_id = self.after(self.TICK_MS, self._tick)

    def stop(self):
        if self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None
        if self._image_id is not None:
            self.delete(self._image_id)
            self._image_id = None
        r = self._min_r
        cx = cy = self._size / 2
        self.coords(self._dot_id, cx - r, cy - r, cx + r, cy + r)
        self.itemconfig(self._dot_id, fill=self._bg_color)


class IconSpinnerButton(tk.Canvas):
    """A small icon button that morphs in place into a Spinner-style
    breathing dot while busy, instead of swapping its text for ASCII
    spin frames. Since idle icon and busy dot are just two draw states
    of the same fixed-size canvas, the button never resizes and nothing
    beside it (e.g. the drive combobox) ever gets bumped around.

    Drop-in visual replacement for `styled_button(parent, icon, cmd,
    small=True)` in the specific case of a small square icon-only
    button that also needs a busy/spinning state.
    """

    TICK_MS = 35

    def __init__(self, parent, icon: str, command, size: int = 26, **kw):
        super().__init__(parent, width=size, height=size,
                          bg=kw.pop("bg", C["panel"]), highlightthickness=0,
                          cursor="hand2", **kw)
        self._size = size
        self._icon = icon
        self._command = command
        self._spinning = False
        self._after_id = None
        self._frame_idx = 0
        self._frames: List = []
        self._bg_id = None
        self._image_id = None
        self._draw_idle()
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", lambda _e: self._hover(True))
        self.bind("<Leave>", lambda _e: self._hover(False))

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
               x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.create_polygon(pts, smooth=True, **kw)

    def _hover(self, entering: bool):
        if self._spinning:
            return
        if getattr(self, "_idle_imgs", None):
            img = self._idle_imgs[1 if entering else 0]
            if self._image_id is not None and img is not None:
                self.itemconfig(self._image_id, image=img)
        elif self._bg_id is not None:
            self.itemconfig(self._bg_id, fill=C.get("panel3", C["border"]) if entering else C["panel2"])

    def _draw_idle(self):
        self.delete("all")
        self._image_id = None
        self._idle_imgs = []
        s = self._size
        try:
            outer_bg = self.cget("bg")
        except Exception:
            outer_bg = C["panel"]
        r = min(scaled(9), max(4, s // 2 - 2))
        brd = C.get("border_hi", C["border"])
        bs_ic = "arrow-repeat" if self._icon in ("↺", "⟳", "refresh", "arrow-repeat") else None
        ic_sz = max(12, int(s * 0.54))
        img_n = _make_round_rect_img(
            s, s, r, C["panel2"], brd, outer_bg, master=self,
            icon_name=bs_ic, icon_color=C["text"], icon_px=ic_sz,
        )
        img_h = _make_round_rect_img(
            s, s, r, C.get("panel3", C["border"]), C["accent"], outer_bg, master=self,
            icon_name=bs_ic, icon_color=C.get("accent_text", C["accent"]), icon_px=ic_sz,
        )
        if img_n is not None and img_h is not None:
            self._idle_imgs = [img_n, img_h]
            self._image_id = self.create_image(0, 0, anchor="nw", image=img_n)
            self._bg_id = None
            if bs_ic is None:
                self.create_text(s / 2, s / 2, text=self._icon, fill=C["text"], font=UF(10))
        else:
            self._bg_id = self._round_rect(1, 1, s - 1, s - 1, 7,
                                            fill=C["panel2"], outline=brd)
            self.create_text(s / 2, s / 2, text=self._icon, fill=C["text"],
                              font=UF(10))

    def _on_click(self, _event=None):
        if self._spinning:
            return
        if self._command:
            self._command()

    def start(self):
        """Idempotent - see Spinner.start()."""
        if self._spinning:
            return
        self._spinning = True
        self._frame_idx = 0
        self.configure(cursor="arrow")
        self.delete("all")
        s = self._size
        self._round_rect(1, 1, s - 1, s - 1, 6, fill=C["panel2"], outline="")
        self._frames = _make_breath_frames(s, C["accent"], C["panel2"], 0.11, 0.26, master=self)
        self._image_id = None
        self._tick()

    def _tick(self):
        s = self._size
        if self._frames:
            if self._image_id is None:
                self._image_id = self.create_image(s / 2, s / 2, image=self._frames[0])
            self.itemconfig(self._image_id, image=self._frames[self._frame_idx])
            self._frame_idx = (self._frame_idx + 1) % len(self._frames)
        else:
            t = (math.sin(2 * math.pi * self._frame_idx / _BREATH_FRAMES) + 1) / 2
            min_r, max_r = s * 0.11, s * 0.26
            r = min_r + (max_r - min_r) * t
            cx = cy = s / 2
            if self._image_id is None:
                self._image_id = self.create_oval(cx - r, cy - r, cx + r, cy + r,
                                                    fill=C["panel2"], outline="")
            self.coords(self._image_id, cx - r, cy - r, cx + r, cy + r)
            self.itemconfig(self._image_id, fill=_blend_hex(C["panel2"], C["accent"], t))
            self._frame_idx = (self._frame_idx + 1) % _BREATH_FRAMES
        self._after_id = self.after(self.TICK_MS, self._tick)

    def stop(self):
        self._spinning = False
        if self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None
        self.configure(cursor="hand2")
        self._draw_idle()



# ═════════════════════════════════════════════════════════════════════════
# SECTION 11: GUI — MAIN APPLICATION (YumiApp)
# ═════════════════════════════════════════════════════════════════════════
# ── Main Application ───────────────────────────────────────────────────────────

__all__ = [
    "DropPill",
    "_drop_light",
    "_drop_flash",
    "_apply_window_chrome",
    "_set_windows_app_id",
    "_apply_windows_taskbar_icon",
    "_configure_ttk_styles",
    "styled_scrollbar",
    "styled_entry",
    "ModernScale",
    "styled_scale",
    "_tk_interp_root",
    "_make_round_rect_img",
    "GradientStrip",
    "RoundedBadge",
    "RoundedCard",
    "RoundedProgressBar",
    "ToggleSwitch",
    "styled_button",
    "_pointer_inside",
    "_attach_wheel_scroll",
    "_make_scrollable_container",
    "divider",
    "ToolTip",
    "add_tooltip",
    "_hex_to_rgb",
    "_blend_hex",
    "_make_breath_frames",
    "bs_badge_colors",
    "bs_alert",
    "bs_icon_rgba",
    "render_bs_icon",
    "draw_bs_icon",
    "Spinner",
    "IconSpinnerButton",
]


