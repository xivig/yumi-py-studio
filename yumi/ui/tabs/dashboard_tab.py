"""Dashboard hub tab matching the Windows 11 Multiboot USB Studio experience."""

from __future__ import annotations

from yumi_engine.core import *  # noqa: F401,F403
from yumi_engine.theme import *  # noqa: F401,F403
from yumi_engine.jobs import AuditTrail
from yumi.ui.widgets import (  # noqa: F401,F403
    GradientStrip, RoundedBadge, RoundedCard, RoundedProgressBar,
    _attach_wheel_scroll, _blend_hex, add_tooltip, scaled, styled_button,
    styled_scrollbar,
)


def _fmt_bytes(num_bytes: float) -> str:
    n = max(0.0, float(num_bytes or 0))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            return f"{int(n)} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


def _classify_drive_bus(drv: dict) -> tuple[str, bool]:
    """Return (bus_badge, is_usb_removable) from real drive metadata."""
    bus_raw = str(drv.get("bus") or drv.get("bus_type") or "").strip().upper()
    model_raw = str(drv.get("model") or drv.get("label") or "").upper()
    media_raw = str(drv.get("media_type") or "").upper()
    removable = bool(drv.get("removable")) or str(drv.get("drive_type") or "") == "2"

    if "NVME" in bus_raw:
        return ("NVMe", False)
    if "USB" in bus_raw or removable:
        return ("USB", True)
    if "SSD" in model_raw or "SSD" in media_raw:
        return ("SSD", False)
    return ("HDD", False)


def _draw_lucide_glyph(canvas: tk.Canvas, kind: str, color: str, size: int = 20):
    """Draw a crisp Lucide-style vector glyph onto a small transparent canvas."""
    canvas.delete("all")
    s = float(size)
    p = s * 0.18
    mid = s / 2.0
    w = max(1.5, s / 12.0)

    if kind == "grid":
        g = s * 0.14
        box = (s - 2 * p - g) / 2.0
        for ry in (p, p + box + g):
            for rx in (p, p + box + g):
                canvas.create_rectangle(rx, ry, rx + box, ry + box, outline=color, width=w)
    elif kind == "usb":
        # Central trunk + prongs + circle/square nodes
        canvas.create_line(mid, s - p, mid, p * 1.15, fill=color, width=w, capstyle="round")
        canvas.create_line(mid - 2.5, p * 1.4, mid, p * 0.9, mid + 2.5, p * 1.4,
                           fill=color, width=w, joinstyle="round", capstyle="round")
        canvas.create_line(mid, s * 0.56, p * 1.25, s * 0.36, fill=color, width=w, capstyle="round")
        canvas.create_line(mid, s * 0.66, s - p * 1.25, s * 0.44, fill=color, width=w, capstyle="round")
        r = max(1.8, s * 0.08)
        canvas.create_oval(mid - r, s - p - r, mid + r, s - p + r, outline=color, width=w)
    elif kind == "disc":
        canvas.create_oval(p, p, s - p, s - p, outline=color, width=w)
        r_in = s * 0.14
        canvas.create_oval(mid - r_in, mid - r_in, mid + r_in, mid + r_in, outline=color, width=w)
    elif kind == "drive":
        canvas.create_rectangle(p, s * 0.28, s - p, s * 0.76, outline=color, width=w)
        canvas.create_line(p, s * 0.58, s - p, s * 0.58, fill=color, width=w)
        r = max(1.2, s * 0.05)
        canvas.create_oval(s - p * 1.8 - r, s * 0.67 - r, s - p * 1.8 + r, s * 0.67 + r,
                           fill=color, outline="")
    elif kind == "check":
        canvas.create_oval(p, p, s - p, s - p, outline=color, width=w)
        canvas.create_line(s * 0.34, s * 0.52, s * 0.46, s * 0.64, s * 0.68, s * 0.38,
                           fill=color, width=w, capstyle="round", joinstyle="round")
    elif kind == "layers":
        canvas.create_polygon(mid, p, s - p, s * 0.38, mid, s * 0.56, p, s * 0.38,
                              outline=color, fill="", width=w)
        canvas.create_line(p, s * 0.54, mid, s * 0.72, s - p, s * 0.54,
                           fill=color, width=w, joinstyle="round", capstyle="round")
        canvas.create_line(p, s * 0.69, mid, s * 0.87, s - p, s * 0.69,
                           fill=color, width=w, joinstyle="round", capstyle="round")
    elif kind == "terminal":
        canvas.create_rectangle(p, s * 0.22, s - p, s * 0.78, outline=color, width=w)
        canvas.create_line(s * 0.30, s * 0.42, s * 0.44, s * 0.52, s * 0.30, s * 0.62,
                           fill=color, width=w, capstyle="round", joinstyle="round")
        canvas.create_line(s * 0.50, s * 0.62, s * 0.68, s * 0.62,
                           fill=color, width=w, capstyle="round")


class DashboardTabMixin:
    """Renders the Windows 11-inspired Studio Dashboard overview tab."""

    def _build_dashboard_panel(self):
        f = self.panels["dashboard"]

        canvas = tk.Canvas(f, bg=C["bg"], highlightthickness=0, bd=0)
        vbar = styled_scrollbar(f, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        vbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(canvas, bg=C["bg"])
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfig(win_id, width=e.width),
        )
        _attach_wheel_scroll(canvas)

        pad_x = scaled(20)

        # ── Top header row ───────────────────────────────────────────────────
        hdr = tk.Frame(inner, bg=C["bg"])
        hdr.pack(fill="x", padx=pad_x, pady=(scaled(16), scaled(12)))
        hdr_left = tk.Frame(hdr, bg=C["bg"])
        hdr_left.pack(side="left", fill="x", expand=True)
        tk.Label(hdr_left, text="Dashboard", bg=C["bg"], fg=C["text"],
                 font=UF(15, "bold")).pack(anchor="w")
        tk.Label(hdr_left, text="Manage your multiboot workspace, drives, backups and live boot tests",
                 bg=C["bg"], fg=C["muted"], font=UF(9)).pack(anchor="w", pady=(2, 0))

        self._dash_status_pill = RoundedBadge(
            hdr, text="●  System ready", bg=_blend_hex(C["bg"], C["success"], 0.14),
            fg=C["success"], border=_blend_hex(C["bg"], C["success"], 0.45),
            outer_bg=C["bg"], font=UF(8, "bold"), padx=10, pady=4,
        )
        self._dash_status_pill.pack(side="right", anchor="n")

        # ── Hero Banner Card ─────────────────────────────────────────────────
        hero_fill = _blend_hex(C["panel"], C["accent"], 0.16 if THEME == "dark" else 0.08)
        hero_border = _blend_hex(C["border"], C["accent"], 0.45)
        hero_card = RoundedCard(
            inner, bg=hero_fill, border=hero_border,
            outer_bg=C["bg"], radius=scaled(12), padx=0, pady=0,
        )
        hero_card.pack(fill="x", padx=pad_x, pady=(0, scaled(12)))
        GradientStrip(hero_card.body, height=3).pack(fill="x")

        hero_row = tk.Frame(hero_card.body, bg=hero_fill)
        hero_row.pack(fill="x", padx=scaled(18), pady=scaled(16))

        hero_left = tk.Frame(hero_row, bg=hero_fill)
        hero_left.pack(side="left", fill="x", expand=True)

        badge_bg = _blend_hex(hero_fill, C["accent"], 0.25)
        RoundedBadge(
            hero_left, text="YOUR MULTIBOOT WORKSPACE",
            bg=badge_bg, fg=C["accent"], border=hero_border,
            outer_bg=hero_fill, font=UF(7, "bold"), padx=9, pady=3,
        ).pack(anchor="w")
        tk.Label(
            hero_left, text="One USB. Endless possibilities.",
            bg=hero_fill, fg=C["text"], font=UF(15, "bold"),
        ).pack(anchor="w", pady=(8, 2))
        tk.Label(
            hero_left, text="Create, manage, back up and QEMU-test bootable drives from one workspace.",
            bg=hero_fill, fg=C["muted"], font=UF(9),
        ).pack(anchor="w", pady=(0, scaled(12)))

        cta_row = tk.Frame(hero_left, bg=hero_fill)
        cta_row.pack(anchor="w")
        styled_button(
            cta_row, "Create multiboot  \u2192",
            lambda: self.switch_tab("create"), accent=True,
        ).pack(side="left")
        styled_button(
            cta_row, "Diagnostics", self.open_diagnostics_dialog, small=True,
        ).pack(side="left", padx=(8, 0))

        # Right hero USB tile
        tile_bg = _blend_hex(hero_fill, C["accent"], 0.24)
        tile_card = RoundedCard(
            hero_row, bg=tile_bg, border=hero_border,
            outer_bg=hero_fill, radius=scaled(12), padx=scaled(16), pady=scaled(16),
        )
        tile_card.pack(side="right", padx=(scaled(14), 0))
        usb_glyph = tk.Canvas(tile_card.body, width=scaled(42), height=scaled(42),
                              bg=tile_bg, highlightthickness=0, bd=0)
        usb_glyph.pack()
        _draw_lucide_glyph(usb_glyph, "usb", C["accent"], size=scaled(42))

        # ── 2x2 KPI Metric Cards ─────────────────────────────────────────────
        kpi_grid = tk.Frame(inner, bg=C["bg"])
        kpi_grid.pack(fill="x", padx=pad_x, pady=(0, scaled(12)))
        kpi_grid.grid_columnconfigure(0, weight=1, uniform="kpi")
        kpi_grid.grid_columnconfigure(1, weight=1, uniform="kpi")

        self._dash_kpi_vals: Dict[str, tk.Label] = {}
        self._dash_kpi_subs: Dict[str, tk.Label] = {}

        kpi_specs = [
            ("drives", "Connected drives", "0", "Scanning removable USB targets", "usb", C["accent"], 0, 0),
            ("isos", "ISO collection", str(len(DISTROS)), "Supported distributions & installers", "disc", C["accent2"], 0, 1),
            ("capacity", "Total capacity", "—", "Combined detected drive space", "drive", C["success"], 1, 0),
            ("last_op", "Last operation", "Ready", "No destructive actions run yet", "check", C["success"], 1, 1),
        ]
        for key, title, init_val, init_sub, icon_kind, icon_col, r, c in kpi_specs:
            card = RoundedCard(
                kpi_grid, bg=C["panel"], border=C["border"],
                outer_bg=C["bg"], radius=scaled(10), padx=scaled(14), pady=scaled(11),
            )
            pad_r = (0, scaled(6)) if c == 0 else (scaled(6), 0)
            pad_b = (0, scaled(10)) if r == 0 else (0, 0)
            card.grid(row=r, column=c, sticky="nsew", padx=pad_r, pady=pad_b)

            top_r = tk.Frame(card.body, bg=C["panel"])
            top_r.pack(fill="x")
            tk.Label(top_r, text=title, bg=C["panel"], fg=C["muted"],
                     font=UF(9)).pack(side="left")
            ic = tk.Canvas(top_r, width=scaled(20), height=scaled(20),
                           bg=C["panel"], highlightthickness=0, bd=0)
            ic.pack(side="right")
            _draw_lucide_glyph(ic, icon_kind, icon_col, size=scaled(20))

            val_lbl = tk.Label(card.body, text=init_val, bg=C["panel"], fg=C["text"],
                               font=UF(15, "bold"), anchor="w")
            val_lbl.pack(fill="x", pady=(6, 1))
            sub_lbl = tk.Label(card.body, text=init_sub, bg=C["panel"], fg=C["muted"],
                               font=UF(8), anchor="w")
            sub_lbl.pack(fill="x")
            self._dash_kpi_vals[key] = val_lbl
            self._dash_kpi_subs[key] = sub_lbl

        # ── Connected USB Drive Card ─────────────────────────────────────────
        tk.Label(inner, text="Connected USB drives", bg=C["bg"], fg=C["text"],
                 font=UF(11, "bold")).pack(anchor="w", padx=pad_x, pady=(2, scaled(8)))

        drv_card = RoundedCard(
            inner, bg=C["panel"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(10), padx=scaled(16), pady=scaled(14),
        )
        drv_card.pack(fill="x", padx=pad_x, pady=(0, scaled(14)))

        drv_top = tk.Frame(drv_card.body, bg=C["panel"])
        drv_top.pack(fill="x")
        drv_ic = tk.Canvas(drv_top, width=scaled(22), height=scaled(22),
                           bg=C["panel"], highlightthickness=0, bd=0)
        drv_ic.pack(side="left", padx=(0, scaled(10)))
        _draw_lucide_glyph(drv_ic, "usb", C["accent"], size=scaled(22))

        drv_titles = tk.Frame(drv_top, bg=C["panel"])
        drv_titles.pack(side="left", fill="x", expand=True)
        self._dash_drv_name = tk.Label(
            drv_titles, text="No USB drive selected", bg=C["panel"], fg=C["text"],
            font=UF(10, "bold"), anchor="w",
        )
        self._dash_drv_name.pack(fill="x")
        self._dash_drv_meta = tk.Label(
            drv_titles, text="Insert a USB drive or choose a target in the sidebar",
            bg=C["panel"], fg=C["muted"], font=UF(8), anchor="w",
        )
        self._dash_drv_meta.pack(fill="x", pady=(1, 0))

        self._dash_drv_badge = RoundedBadge(
            drv_top, text="Idle", bg=C["panel2"], fg=C["muted"],
            border=C["border"], outer_bg=C["panel"], font=UF(8, "bold"), padx=10, pady=3,
        )
        self._dash_drv_badge.pack(side="right", anchor="n")

        self._dash_drv_bar = RoundedProgressBar(
            drv_card.body, height=8, outer_bg=C["panel"],
            track_color=C["bg"], fill_color=C["accent"],
        )
        self._dash_drv_bar.pack(fill="x", pady=(scaled(12), scaled(6)))

        drv_usage = tk.Frame(drv_card.body, bg=C["panel"])
        drv_usage.pack(fill="x", pady=(0, scaled(10)))
        self._dash_drv_used = tk.Label(
            drv_usage, text="0 GB used", bg=C["panel"], fg=C["muted"], font=UF(8),
        )
        self._dash_drv_used.pack(side="left")
        self._dash_drv_free = tk.Label(
            drv_usage, text="0 GB free", bg=C["panel"], fg=C["muted"], font=UF(8),
        )
        self._dash_drv_free.pack(side="right")

        self._dash_manage_btn = styled_button(
            drv_card.body, "Manage drive", self._on_dashboard_manage_drive,
        )
        self._dash_manage_btn.pack(fill="x")

        # ── Quick Actions 2x2 Grid ───────────────────────────────────────────
        tk.Label(inner, text="Quick actions", bg=C["bg"], fg=C["text"],
                 font=UF(11, "bold")).pack(anchor="w", padx=pad_x, pady=(0, scaled(8)))

        qa_grid = tk.Frame(inner, bg=C["bg"])
        qa_grid.pack(fill="x", padx=pad_x, pady=(0, scaled(14)))
        qa_grid.grid_columnconfigure(0, weight=1, uniform="qa")
        qa_grid.grid_columnconfigure(1, weight=1, uniform="qa")

        qa_specs = [
            ("Add ISO", "Install single or multiple bootable ISOs", "disc",
             lambda: self.switch_tab("create"), 0, 0),
            ("Create USB", "Prepare or update Ventoy bootloader on target drive", "layers",
             self._on_dashboard_prepare, 0, 1),
            ("Backup drive", "Create verified drive backup, clone or raw write", "drive",
             lambda: self.switch_tab("backup"), 1, 0),
            ("Test boot", "Launch selected USB drive in QEMU virtual machine", "terminal",
             self._on_dashboard_testboot, 1, 1),
        ]
        for title, tip, icon_kind, cmd, r, c in qa_specs:
            qcard = RoundedCard(
                qa_grid, bg=C["panel"], border=C["border"],
                outer_bg=C["bg"], radius=scaled(10), padx=scaled(14), pady=scaled(12),
            )
            pad_r = (0, scaled(6)) if c == 0 else (scaled(6), 0)
            pad_b = (0, scaled(10)) if r == 0 else (0, 0)
            qcard.grid(row=r, column=c, sticky="nsew", padx=pad_r, pady=pad_b)
            add_tooltip(qcard, tip)

            qic = tk.Canvas(qcard.body, width=scaled(22), height=scaled(22),
                            bg=C["panel"], highlightthickness=0, bd=0)
            qic.pack(anchor="w")
            _draw_lucide_glyph(qic, icon_kind, C["accent"], size=scaled(22))

            qlbl = tk.Label(qcard.body, text=title, bg=C["panel"], fg=C["text"],
                            font=UF(10, "bold"), anchor="w")
            qlbl.pack(anchor="w", pady=(8, 2))
            qopen = tk.Label(qcard.body, text="Open  \u2197", bg=C["panel"], fg=C["muted"],
                             font=UF(8), anchor="w")
            qopen.pack(anchor="w")

            def _bind_qa(widget, fn=cmd, card_ref=qcard):
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _e: fn())
                widget.bind("<Enter>", lambda _e: card_ref.set_colors(border=C["accent"]))
                widget.bind("<Leave>", lambda _e: card_ref.set_colors(border=C["border"]))

            for w_ in (qcard, qcard.body, qic, qlbl, qopen):
                _bind_qa(w_)

        # Multi-drive selector strip (compact clickable cards for all connected drives)
        self._dash_drives_strip = tk.Frame(inner, bg=C["bg"])
        self._dash_drives_strip.pack(fill="x", padx=pad_x, pady=(0, scaled(12)))

        # ── Recent Activity ("Done") Card ────────────────────────────────────
        act_hdr = tk.Frame(inner, bg=C["bg"])
        act_hdr.pack(fill="x", padx=pad_x, pady=(0, scaled(8)))
        tk.Label(act_hdr, text="Recent activity", bg=C["bg"], fg=C["text"],
                 font=UF(11, "bold")).pack(side="left")
        act_link = tk.Label(act_hdr, text="Open diagnostics  \u2197", bg=C["bg"], fg=C["accent"],
                            font=UF(8, "bold"), cursor="hand2")
        act_link.pack(side="right")
        act_link.bind("<Button-1>", lambda _e: self.open_diagnostics_dialog())

        self._dash_done_card = RoundedCard(
            inner, bg=C["panel"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(10), padx=scaled(14), pady=scaled(10),
        )
        self._dash_done_card.pack(fill="x", padx=pad_x, pady=(0, scaled(18)))
        self._dash_done_list = tk.Frame(self._dash_done_card.body, bg=C["panel"])
        self._dash_done_list.pack(fill="x")

        self._refresh_dashboard()

    def _on_dashboard_manage_drive(self):
        d = getattr(self, "selected_drive", None)
        if d and "error" not in d and d.get("prepared"):
            self.switch_tab("installed")
        else:
            self.switch_tab("create")

    def _on_dashboard_prepare(self):
        d = getattr(self, "selected_drive", None)
        if d and "error" not in d and hasattr(self, "on_prepare_click"):
            self.on_prepare_click()
        else:
            self.switch_tab("create")

    def _on_dashboard_testboot(self):
        d = getattr(self, "selected_drive", None)
        if d and "error" not in d and d.get("prepared") and hasattr(self, "on_qemu_drive_click"):
            self.on_qemu_drive_click()
        elif d and "error" not in d and hasattr(self, "switch_tab") and "installed" in getattr(self, "_visible_tabs", ()):
            self.switch_tab("installed")
        else:
            self.switch_tab("create")

    def _refresh_dashboard(self):
        """Sync KPI cards and Connected USB card with live drive and audit state."""
        if not hasattr(self, "_dash_kpi_vals"):
            return
        drives = [d for d in (getattr(self, "drives", None) or []) if isinstance(d, dict) and "error" not in d]
        sel = getattr(self, "selected_drive", None)
        if sel and "error" in sel:
            sel = None

        usb_drives = [d for d in drives if _classify_drive_bus(d)[1]]
        fixed_count = len(drives) - len(usb_drives)
        self._dash_kpi_vals["drives"].configure(
            text=str(len(usb_drives)) if (usb_drives or not fixed_count) else "0"
        )
        if usb_drives and fixed_count:
            drv_sub = f"{len(usb_drives)} USB · {fixed_count} fixed HDD/SSD"
        elif usb_drives:
            drv_sub = f"{sum(1 for d in usb_drives if d.get('prepared'))} prepared for multiboot"
        elif fixed_count:
            drv_sub = f"0 USB · {fixed_count} fixed HDD/SSD shown"
        else:
            drv_sub = "Plug in a USB flash drive to get started"
        self._dash_kpi_subs["drives"].configure(text=drv_sub)

        inst_n = len(getattr(self, "_installed", None) or [])
        self._dash_kpi_vals["isos"].configure(text=str(len(DISTROS)))
        self._dash_kpi_subs["isos"].configure(
            text=f"{inst_n} installed on selected drive" if sel else "Built-in verified ISO catalog"
        )

        cap_pool = usb_drives if usb_drives else drives
        total_b = sum(
            int(d.get("size_bytes") or (float(d.get("total_gb") or 0) * (1024 ** 3)))
            for d in cap_pool
        )
        self._dash_kpi_vals["capacity"].configure(
            text=_fmt_bytes(total_b) if total_b > 0 else "—"
        )

        try:
            recent_ops = AuditTrail.recent(limit=1)
        except Exception:
            recent_ops = []
        if recent_ops:
            rec = recent_ops[0]
            outcome = str(rec.get("status") or rec.get("outcome") or "Recorded").title()
            action = str(rec.get("action") or "Operation")
            self._dash_kpi_vals["last_op"].configure(
                text=outcome,
                fg=C["success"] if outcome.lower() in ("ok", "success", "completed", "succeeded")
                else (C["danger"] if "fail" in outcome.lower() else C["text"]),
            )
            self._dash_kpi_subs["last_op"].configure(text=action[:42])
        else:
            self._dash_kpi_vals["last_op"].configure(text="Ready", fg=C["success"])
            self._dash_kpi_subs["last_op"].configure(text="Safety verification active")

        # Selected / primary drive summary (prefer selected drive, or first USB drive)
        drv = sel or (usb_drives[0] if usb_drives else (drives[0] if drives else None))
        if drv:
            title = self._format_drive_label(drv) if hasattr(self, "_format_drive_label") else str(drv.get("device") or drv)
            model = str(drv.get("model") or drv.get("label") or title)
            total = int(drv.get("size_bytes") or (float(drv.get("total_gb") or 0) * (1024 ** 3)))
            if drv.get("free_bytes") is not None:
                free = int(drv.get("free_bytes") or 0)
                used = max(0, total - free) if total > 0 else 0
            else:
                used = int(float(drv.get("used_gb") or 0) * (1024 ** 3))
                free = max(0, total - used) if total > 0 else 0
            bus, _is_usb = _classify_drive_bus(drv)
            fs = str(drv.get("fs") or "—")
            prep = bool(drv.get("prepared"))

            self._dash_drv_name.configure(text=model)
            self._dash_drv_meta.configure(
                text=f"{_fmt_bytes(total) if total else '?'} · {bus} · {fs}"
            )
            if drv.get("protected"):
                self._dash_drv_badge.configure(
                    text="Protected", bg=_blend_hex(C["panel"], C["warn"], 0.16),
                    fg=C["warn"], highlightbackground=C["warn"],
                )
            elif prep:
                self._dash_drv_badge.configure(
                    text="Ready", bg=_blend_hex(C["panel"], C["success"], 0.16),
                    fg=C["success"], highlightbackground=C["success"],
                )
            else:
                self._dash_drv_badge.configure(
                    text="Needs Prepare", bg=_blend_hex(C["panel"], C["accent"], 0.14),
                    fg=C["accent"], highlightbackground=C["border"],
                )
            pct = (used / total) if total > 0 else 0.0
            self._dash_drv_bar.set_fraction(pct)
            self._dash_drv_used.configure(text=f"{_fmt_bytes(used)} used")
            self._dash_drv_free.configure(text=f"{_fmt_bytes(free)} free")
            self._dash_manage_btn.configure(
                text="Manage drive" if prep else "Go to Create tab"
            )
        else:
            self._dash_drv_name.configure(text="No USB drive detected")
            self._dash_drv_meta.configure(text="Insert a removable USB drive and click Refresh")
            self._dash_drv_badge.configure(
                text="No drive", bg=C["panel2"], fg=C["muted"], highlightbackground=C["border"],
            )
            self._dash_drv_bar.set_fraction(0.0)
            self._dash_drv_used.configure(text="0 GB used")
            self._dash_drv_free.configure(text="0 GB free")
            self._dash_manage_btn.configure(text="Open Create workspace")

        # Clickable multi-drive cards (2-column grid, accurate USB vs HDD/NVMe/SSD tags)
        if hasattr(self, "_dash_drives_strip"):
            for child in self._dash_drives_strip.winfo_children():
                child.destroy()
            if len(drives) > 1 or (drives and sel):
                self._dash_drives_strip.grid_columnconfigure(0, weight=1, uniform="drvpill")
                self._dash_drives_strip.grid_columnconfigure(1, weight=1, uniform="drvpill")
                sel_dev = str((sel or {}).get("device") or "")
                shown_drives = drives[:6]
                for idx, d_item in enumerate(shown_drives):
                    dev = str(d_item.get("device") or f"Disk {idx}")
                    is_sel = (dev == sel_dev)
                    bus_tag, is_usb_drv = _classify_drive_bus(d_item)
                    d_total = int(d_item.get("size_bytes") or (float(d_item.get("total_gb") or 0) * (1024 ** 3)))
                    d_lbl = str(d_item.get("model") or d_item.get("label") or dev)[:24]
                    p_fill = C["panel3"] if is_sel else C["panel"]
                    p_brd = C["accent"] if is_sel else C["border"]
                    pill_card = RoundedCard(
                        self._dash_drives_strip, bg=p_fill, border=p_brd,
                        outer_bg=C["bg"], radius=scaled(9), padx=scaled(10), pady=scaled(7),
                    )
                    r_idx, c_idx = divmod(idx, 2)
                    pad_r = (0, scaled(6)) if c_idx == 0 else (scaled(6), 0)
                    pill_card.grid(row=r_idx, column=c_idx, sticky="ew", padx=pad_r, pady=(0, scaled(8)))

                    row_p = tk.Frame(pill_card.body, bg=p_fill)
                    row_p.pack(fill="x")
                    tag_bg = C["accent_soft"] if is_usb_drv else C["panel2"]
                    tag_fg = C["accent"] if is_usb_drv else C["muted"]
                    RoundedBadge(
                        row_p, text=bus_tag, bg=tag_bg, fg=tag_fg,
                        border=C["accent"] if is_usb_drv else C["border"],
                        outer_bg=p_fill, font=UF(7, "bold"), padx=8, pady=2,
                    ).pack(side="left", padx=(0, 8))
                    info_p = tk.Frame(row_p, bg=p_fill)
                    info_p.pack(side="left", fill="x", expand=True)
                    tk.Label(info_p, text=d_lbl, bg=p_fill, fg=C["text"],
                             font=UF(8, "bold"), anchor="w").pack(fill="x")
                    tk.Label(info_p, text=f"{_fmt_bytes(d_total) if d_total else '?'} · {dev}",
                             bg=p_fill, fg=C["muted"], font=UF(7), anchor="w").pack(fill="x")

                    def _select_this(_e=None, target_idx=idx):
                        if hasattr(self, "drive_combo"):
                            try:
                                self.drive_combo.current(target_idx)
                                self.on_drive_change()
                            except Exception:
                                pass

                    for w_ in pill_card.winfo_children() + [pill_card, pill_card.body, row_p, info_p] + row_p.winfo_children() + info_p.winfo_children():
                        w_.configure(cursor="hand2")
                        w_.bind("<Button-1>", _select_this)

        # Recent activity feed ("Done")
        if hasattr(self, "_dash_done_list"):
            for child in self._dash_done_list.winfo_children():
                child.destroy()
            try:
                ops = AuditTrail.recent(limit=5)
            except Exception:
                ops = []
            if not ops:
                tk.Label(
                    self._dash_done_list,
                    text="No recorded disk operations yet. Actions appear here with verification status.",
                    bg=C["panel"], fg=C["muted"], font=UF(8), anchor="w",
                ).pack(fill="x", pady=4)
            else:
                for rec in ops:
                    r_row = tk.Frame(self._dash_done_list, bg=C["panel"])
                    r_row.pack(fill="x", pady=3)
                    act_raw = str(rec.get("action") or "TASK").upper()
                    badge_txt = act_raw.split()[0][:10]
                    st_raw = str(rec.get("status") or rec.get("outcome") or "").lower()
                    b_bg = C["danger_soft"] if "fail" in st_raw else (C["success_soft"] if st_raw in ("ok", "success", "completed", "succeeded") else C["accent_soft"])
                    b_fg = C["danger"] if "fail" in st_raw else (C["success"] if st_raw in ("ok", "success", "completed", "succeeded") else C["accent2"])
                    RoundedBadge(
                        r_row, text=badge_txt, bg=b_bg, fg=b_fg,
                        border=b_fg, outer_bg=C["panel"],
                        font=UF(7, "bold"), padx=8, pady=2,
                    ).pack(side="left", padx=(0, 10))
                    desc = str(rec.get("target") or rec.get("device") or rec.get("detail") or act_raw)
                    tk.Label(r_row, text=desc[:54], bg=C["panel"], fg=C["text"],
                             font=UF(8), anchor="w").pack(side="left", fill="x", expand=True)
                    ts_txt = str(rec.get("ts") or rec.get("time") or "")
                    tk.Label(r_row, text=ts_txt[:19], bg=C["panel"], fg=C["muted"],
                             font=UF(7)).pack(side="right")


__all__ = ["DashboardTabMixin", "_draw_lucide_glyph"]
