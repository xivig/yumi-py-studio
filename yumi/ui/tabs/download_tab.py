"""DownloadTabMixin extracted from legacy monolithic yumi_gui.py."""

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
from yumi.ui.widgets import *  # noqa: F401,F403
from yumi.ui.dialogs import *  # noqa: F401,F403
from yumi.ui.system_helpers import (
    _fetch_latest_version, _open_url, _parse_version
)


class DownloadTabMixin:
    def _autodl_drive_key(self, d: Optional[dict]) -> str:
        """Stable identity for a drive dict, so queued items can remember
        which physical drive they belong to even after self.drives gets
        rebuilt wholesale on every refresh (same fields refresh_drives()
        already uses to re-match a drive across a refresh)."""
        if not d:
            return ""
        return d.get("device") or d.get("partition") or d.get("path") or ""

    def _vol_id_for_path(self, path) -> Optional[dict]:
        """Scan-time volume identity of the listed drive at `path` (the
        selected drive first), or None."""
        want = str(path or "").rstrip("\\/").lower()
        cands = [self.selected_drive] + list(getattr(self, "drives", None) or [])
        for d in cands:
            if not isinstance(d, dict):
                continue
            for k in ("path", "device", "partition"):
                if want and str(d.get(k) or "").rstrip("\\/").lower() == want:
                    return d.get("vol_id")
        return None

    @staticmethod
    def _bind_item_to_drive(item: dict, d: Optional[dict]) -> None:
        """Pin a queued Add Multiple / Auto Download item to the volume behind its
        drive right now, so it can't be written to a different stick that later
        appears at the same letter / mount point. See volume_identity()."""
        item["volume_id"] = (d or {}).get("vol_id")

    def _autodl_find_ready_drive(self, key: str) -> Optional[dict]:
        """Look up the current drive dict matching a queued item's
        drive_key - fresh, not from self.selected_drive - so a download
        started while viewing drive A never gets silently redirected onto
        whatever drive happens to be selected by the time a slot opens up.
        Returns None (and the caller just leaves the item queued) if that
        drive isn't currently present or hasn't been prepared."""
        if not key:
            return None
        for d in self.drives:
            if self._autodl_drive_key(d) == key and d.get("prepared"):
                return d
        return None

    def _autodl_refresh_visibility(self):
        """Show only the queue rows that belong to the currently selected
        drive. Rows for other drives are just unpacked, not destroyed -
        their downloads/installs (if active) keep running on their worker
        threads untouched, and they reappear exactly as they were the next
        time that drive is reselected."""
        if not hasattr(self, "_autodl_queue"):
            return
        current_key = self._autodl_drive_key(self.selected_drive)
        for item in self._autodl_queue:
            if item.get("drive_key") == current_key:
                item["row"].pack(fill="x", pady=2, padx=2)
            else:
                item["row"].pack_forget()
        self._update_autodl_empty_hint()

    def _build_autodl_panel(self):
        f = self.panels["autodl"]
        self._autodl_queue: List[dict] = []
        self._autodl_active: Dict[int, tuple] = {}
        self._autodl_by_id: Dict[int, dict] = {}
        self._autodl_running = False
        self._autodl_pending_log: List[tuple] = []
        self._autodl_panel_busy = False
        self._autodl_seen_partials: Set[str] = set()
        self._autodl_scanned_drive_keys: Set[str] = set()

        hdr = tk.Frame(f, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(hdr, text="Auto Download & Install", bg=C["bg"], fg=C["text"],
                 font=UF(13, "bold")).pack(side="left")
        styled_button(hdr, "Add Distros…", self._open_autodl_picker,
                      accent=True, small=True, icon="plus-circle").pack(side="right")
        divider(f).pack(fill="x", padx=18, pady=(10, 0))

        outer = tk.Frame(f, bg=C["bg"])
        outer.pack(fill="both", expand=True, padx=18, pady=10)

        n_available = sum(1 for e in ISO_SOURCES.values()
                          if iso_resolver and iso_resolver.has_download(e))
        tk.Label(outer, text=(
            f"Pick distros with a working automatic source ({n_available} available). "
            "Each ISO streams straight onto the selected drive. "
            "No local copy is kept. Partial downloads resume automatically if interrupted."
        ), bg=C["bg"], fg=C["muted"], font=UF(9), wraplength=540,
                justify="left").pack(fill="x", pady=(0, 10))

        list_area = tk.Frame(outer, bg=C["bg"])
        list_area.pack(fill="both", expand=True)
        self._autodl_canvas = tk.Canvas(list_area, bg=C["bg"], highlightthickness=0)
        _attach_wheel_scroll(self._autodl_canvas)
        scroll = styled_scrollbar(list_area, command=self._autodl_canvas.yview)
        scroll.pack(side="right", fill="y")
        self._autodl_canvas.pack(side="left", fill="both", expand=True)
        self._autodl_canvas.configure(yscrollcommand=scroll.set)
        self.autodl_rows_inner = tk.Frame(self._autodl_canvas, bg=C["bg"])
        autodl_window_id = self._autodl_canvas.create_window(
            (0, 0), window=self.autodl_rows_inner, anchor="nw")
        self.autodl_rows_inner.bind(
            "<Configure>",
            lambda e: self._autodl_canvas.configure(scrollregion=self._autodl_canvas.bbox("all")),
        )
        self._autodl_canvas.bind(
            "<Configure>",
            lambda e: self._autodl_canvas.itemconfig(autodl_window_id, width=e.width))
        self.autodl_empty_lbl = tk.Label(
            self.autodl_rows_inner, text="No distros queued yet. Click 'Add Distros…' to pick some.",
            bg=C["bg"], fg=C["muted"], font=UF(10),
        )
        self.autodl_empty_lbl.pack(pady=24)

        bottom = tk.Frame(outer, bg=C["bg"])
        bottom.pack(fill="x", pady=(10, 0))
        self.autodl_start_btn = styled_button(bottom, "Start", self._autodl_start, accent=True, icon="play-fill")
        self.autodl_start_btn.pack(side="left")
        add_tooltip(self.autodl_start_btn,
                    "Begin downloading every distro queued for the selected "
                    "drive. Also resumes anything that failed or was "
                    "cancelled earlier. Other drives' queues are untouched.")
        autodl_clear_btn = styled_button(bottom, "Clear Queue", self._autodl_clear, small=True, icon="trash")
        autodl_clear_btn.pack(side="left", padx=(8, 0))
        add_tooltip(autodl_clear_btn,
                    "Remove everything queued for the selected drive only, "
                    "including cancelling any of its downloads in progress. "
                    "Other drives' queues keep running. Partially-downloaded "
                    "files are left on the drive and will resume if you add "
                    "the same distro again.")

        conc = tk.Frame(bottom, bg=C["bg"])
        conc.pack(side="right")
        conc_lbl = tk.Label(conc, text="Concurrent downloads:", bg=C["bg"], fg=C["muted"],
                font=UF(9))
        conc_lbl.pack(side="left")
        self.autodl_concurrency_var = tk.StringVar(
            value=self._saved_concurrency("autodl_concurrency"))
        conc_combo = ttk.Combobox(conc, textvariable=self.autodl_concurrency_var,
                    values=["1", "2", "3", "4"], width=3,
                    state="readonly")
        conc_combo.pack(side="left", padx=(6, 0))
        conc_combo.bind("<<ComboboxSelected>>", lambda e: save_settings(
            autodl_concurrency=int(self.autodl_concurrency_var.get())))
        conc_tip = ("How many ISOs to download at the same time. Higher is "
                    "faster on a good connection, but since every download "
                    "writes straight to this one USB drive, too many at "
                    "once can actually slow things down on slower drives - "
                    "try 1 if downloads seem to crawl.")
        add_tooltip(conc_lbl, conc_tip)
        add_tooltip(conc_combo, conc_tip)

    def _autodl_installed_distro_names(self) -> Set[str]:
        """Names of distros that already have an ISO on the selected drive
        (from Installed.txt plus a live scan of the YUMI folder), so the
        picker doesn't offer to re-download something that's already there."""
        d = self.selected_drive
        if not d:
            return set()
        names: Set[str] = set(self._installed_distro_names(d))
        drive = drive_root(d.get("path", d.get("device", "")))
        if not drive:
            return names
        distro_map = read_distro_map(drive)
        for entry in scan_installed(drive):
            norm = entry.replace("/", "\\")
            parts = norm.split("\\", 1)
            cat = parts[0] if len(parts) == 2 else ""
            iso_name = parts[-1]
            rec = distro_map.get(norm.lower(), "")
            match = match_distro_for_installed(iso_name, category=cat, recorded_distro=rec)
            if match:
                names.add(match["name"])
        return names

    def _autodl_scan_for_resumable(self):
        """Scan `yumi_root(drive)` for `.part` files on a background thread so
        selecting a slow USB drive never blocks the UI thread."""
        d = self.selected_drive
        if not d:
            return
        drive_arg = d.get("path", d.get("device", ""))
        current_key = self._autodl_drive_key(d)
        self._autodl_scan_token = getattr(self, "_autodl_scan_token", 0) + 1
        token = self._autodl_scan_token
        seen_snapshot = set(self._autodl_seen_partials)

        def work():
            drive = drive_root(drive_arg)
            if not drive:
                return
            root = yumi_root(drive)
            if not root.is_dir():
                return
            try:
                part_files = sorted(root.rglob("*.part"))
            except OSError:
                return
            found = []
            for part_path in part_files:
                key = str(part_path)
                if key in seen_snapshot:
                    continue
                iso_name = part_path.name[:-len(".part")]
                match = match_distro_by_filename(iso_name)
                if not match:
                    continue
                source_entry = ISO_SOURCES.get(match["name"])
                if not (iso_resolver and iso_resolver.has_download(source_entry)):
                    continue
                try:
                    have_mb = part_path.stat().st_size // (1024 * 1024)
                except OSError:
                    have_mb = 0
                found.append((key, match, have_mb))
            if not found:
                return

            def apply():
                if token != getattr(self, "_autodl_scan_token", 0):
                    return
                if self._autodl_drive_key(self.selected_drive) != current_key:
                    return
                already_queued = {it["name"] for it in self._autodl_queue
                                  if it.get("drive_key") == current_key}
                for key, match, have_mb in found:
                    if key in self._autodl_seen_partials:
                        continue
                    self._autodl_seen_partials.add(key)
                    if match["name"] in already_queued:
                        continue
                    note = (f"Resuming from a previous session ({have_mb} MB already downloaded)"
                            if have_mb else "Resuming from a previous session")
                    self._add_autodl_row(match, resume_note=note)
                    already_queued.add(match["name"])

            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _autodl_source_badge(source_entry: Optional[dict]) -> str:
        t = (source_entry or {}).get("type", "")
        return {
            "dirtree": "Mirror",
            "github_latest": "GitHub",
            "sourceforge_latest": "SourceForge",
            "page_link": "Official Page",
            "json_field": "Official API",
            "direct_file": "Direct",
        }.get(t, "Auto")

    def _open_autodl_picker(self):
        win = tk.Toplevel(self)
        _apply_window_chrome(win)
        win.title("Add Distros to Auto Download")
        win.configure(bg=C["bg"])
        win.geometry(f"{scaled_window(680)}x{scaled_window(700)}")
        win.minsize(scaled_window(520), scaled_window(480))
        win.transient(self)
        win.grab_set()

        current_key = self._autodl_drive_key(self.selected_drive)
        already_queued = {it["name"] for it in self._autodl_queue
                          if it.get("drive_key") == current_key}
        already_installed = self._autodl_installed_distro_names()
        downloadable = [d for d in DISTROS
                        if iso_resolver and iso_resolver.has_download(ISO_SOURCES.get(d["name"]))
                        and d["name"] not in already_queued
                        and d["name"] not in already_installed]

        # ── Header ────────────────────────────────────────────────────────────
        hdr_card = RoundedCard(
            win, bg=C["panel"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(12), padx=scaled(14), pady=scaled(12), pad=2,
        )
        hdr_card.pack(fill="x", padx=scaled(16), pady=(scaled(14), scaled(10)))
        hdr = hdr_card.body

        ico_box = RoundedCard(
            hdr, bg=C["accent_soft"], border=C["accent"], outer_bg=C["panel"],
            radius=scaled(10), padx=scaled(8), pady=scaled(8), pad=2,
        )
        ico_box.pack(side="left", padx=(0, scaled(12)))
        ico_cv = tk.Canvas(ico_box.body, width=scaled(20), height=scaled(20),
                           bg=C["accent_soft"], highlightthickness=0, bd=0)
        ico_cv.pack()
        draw_bs_icon(ico_cv, "cloud-arrow-down", C["accent"], size=scaled(20))

        title_col = tk.Frame(hdr, bg=C["panel"])
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(title_col, text="Select Distros to Download", bg=C["panel"], fg=C["text"],
                 font=UF(12, "bold"), anchor="w").pack(fill="x")
        tk.Label(title_col, text="Stream verified ISOs straight onto your prepared YUMI drive.",
                 bg=C["panel"], fg=C["muted"], font=UF(9), anchor="w").pack(fill="x", pady=(1, 0))

        avail_badge = RoundedBadge(
            hdr, text=f"{len(downloadable)} available",
            bg=C["accent_soft"], fg=C["accent"], border=C["accent"],
            outer_bg=C["panel"], font=UF(8, "bold"), padx=10, pady=3,
        )
        avail_badge.pack(side="right", padx=(scaled(10), 0))

        # ── Search bar ────────────────────────────────────────────────────────
        placeholder = "Search distros, categories, or descriptions…"
        search_var = tk.StringVar()
        search_card = RoundedCard(
            win, bg=C["entry_bg"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(10), padx=0, pady=0, pad=1,
        )
        search_card.pack(fill="x", padx=scaled(16), pady=(0, scaled(10)))
        sbar = search_card.body
        scv = tk.Canvas(sbar, width=scaled(18), height=scaled(18),
                        bg=C["entry_bg"], highlightthickness=0, bd=0)
        scv.pack(side="left", padx=(scaled(10), scaled(6)), pady=scaled(7))
        draw_bs_icon(scv, "search", C["muted"], size=scaled(15))
        search_entry = tk.Entry(
            sbar, textvariable=search_var, bg=C["entry_bg"], fg=C["muted"],
            insertbackground=C["text"], relief="flat", font=UF(10), bd=0,
        )
        search_entry.pack(side="left", fill="x", expand=True, ipady=scaled(6))
        search_clear = tk.Label(
            sbar, text="\u2715", bg=C["entry_bg"], fg=C["muted"],
            font=UF(9), cursor="hand2", padx=scaled(10),
        )
        search_entry.insert(0, placeholder)

        def _query_text() -> str:
            q = search_var.get().strip()
            return "" if q == placeholder else q.lower()

        def _on_search_in(_e=None):
            search_card.set_colors(border=C["accent"])
            if search_entry.get() == placeholder:
                search_entry.delete(0, END)
            search_entry.configure(fg=C["text"])

        def _on_search_out(_e=None):
            search_card.set_colors(border=C["border"])
            if not search_entry.get().strip():
                search_entry.delete(0, END)
                search_entry.insert(0, placeholder)
                search_entry.configure(fg=C["muted"])

        search_entry.bind("<FocusIn>", _on_search_in)
        search_entry.bind("<FocusOut>", _on_search_out)
        search_clear.bind("<Button-1>", lambda _e: (search_var.set(""), search_entry.focus_set()))

        # ── Category filter chips ─────────────────────────────────────────────
        cat_counts: Dict[str, int] = {}
        for d in downloadable:
            c = d.get("cat", "Linux-ISOs")
            cat_counts[c] = cat_counts.get(c, 0) + 1

        cat_wrap = tk.Frame(win, bg=C["bg"])
        cat_wrap.pack(fill="x", padx=scaled(16), pady=(0, scaled(8)))
        active_cat = {"id": "all"}
        chip_widgets: Dict[str, object] = {}
        chip_order: List[object] = []

        class _PickerChip(tk.Canvas):
            def __init__(self, parent, cid: str, label_txt: str, dot_hex: Optional[str], active: bool = False):
                self._cid = cid
                self._label = label_txt
                self._dot_hex = dot_hex
                self._active = active
                self._hovered = False
                self._imgs: list = []
                try:
                    import tkinter.font as _tkfont
                    f_bold = _tkfont.Font(font=UF(8, "bold"))
                    tw = f_bold.measure(label_txt)
                    th = f_bold.metrics("linespace")
                except Exception:
                    tw, th = max(36, len(label_txt) * 7), 14
                dot_sp = scaled(11) if dot_hex else 0
                cw = max(scaled(44), tw + scaled(20) + dot_sp)
                ch = max(scaled(25), th + scaled(8))
                super().__init__(parent, width=cw, height=ch, bg=C["bg"],
                                 highlightthickness=0, bd=0, cursor="hand2")
                self._cw, self._ch = cw, ch
                self._draw()
                self.bind("<Button-1>", lambda _e: _select_cat(self._cid))
                self.bind("<Enter>", lambda _e: self._set_hover(True))
                self.bind("<Leave>", lambda _e: self._set_hover(False))

            def set_active(self, on: bool):
                if self._active != on:
                    self._active = on
                    self._draw()

            def _set_hover(self, on: bool):
                if self._hovered != on:
                    self._hovered = on
                    if not self._active:
                        self._draw()

            def _draw(self):
                self.delete("all")
                self._imgs.clear()
                w, h = self._cw, self._ch
                r = max(4, h // 2)
                dot_c = self._dot_hex or C["accent"]
                if self._active:
                    if self._dot_hex:
                        fill_c = _blend_hex(C["panel"], dot_c, 0.22 if THEME == "dark" else 0.14)
                        border_c = dot_c
                        fg_c = C["text"] if THEME == "dark" else _blend_hex(dot_c, "#000000", 0.45)
                    else:
                        fill_c = C["accent"]
                        border_c = C["accent"]
                        fg_c = "#ffffff"
                    fnt = UF(8, "bold")
                elif self._hovered:
                    fill_c, border_c, fg_c = C["panel2"], C.get("border_hi", C["accent"]), C["text"]
                    fnt = UF(8, "normal")
                else:
                    fill_c, border_c, fg_c = C["panel"], C["border"], C["muted"]
                    fnt = UF(8, "normal")

                img = _make_round_rect_img(w, h, r, fill_c, border_c, C["bg"], master=self)
                if img is not None:
                    self._imgs.append(img)
                    self.create_image(0, 0, anchor="nw", image=img)
                else:
                    self.create_rectangle(1, 1, w - 1, h - 1, fill=fill_c, outline=border_c)

                if self._dot_hex:
                    dr = scaled(3.2)
                    cx = scaled(11) + dr
                    cy = h / 2
                    dc = dot_c if (self._active or self._hovered) else _blend_hex(fill_c, dot_c, 0.78)
                    self.create_oval(cx - dr, cy - dr, cx + dr, cy + dr, fill=dc, outline="")
                    self.create_text(cx + dr + scaled(6), cy, text=self._label, fill=fg_c, font=fnt, anchor="w")
                else:
                    self.create_text(w / 2, h / 2, text=self._label, fill=fg_c, font=fnt, anchor="center")

        def _reflow_chips(_e=None):
            avail_w = cat_wrap.winfo_width()
            if avail_w <= 10:
                avail_w = scaled(630)
            gx, gy = scaled(6), scaled(6)
            x, y, row_h = 0, 0, 0
            for chp in chip_order:
                cw, ch = chp._cw, chp._ch
                if x > 0 and x + cw > avail_w:
                    x = 0
                    y += row_h + gy
                    row_h = 0
                chp.place(x=x, y=y, width=cw, height=ch)
                x += cw + gx
                row_h = max(row_h, ch)
            total_h = y + row_h
            if total_h > 0 and cat_wrap.winfo_reqheight() != total_h:
                cat_wrap.configure(height=total_h)

        all_chp = _PickerChip(cat_wrap, "all", f"All ({len(downloadable)})", None, active=True)
        chip_widgets["all"] = all_chp
        chip_order.append(all_chp)
        for cat_id, cat_info in CATEGORIES.items():
            cnt = cat_counts.get(cat_id, 0)
            if not cnt:
                continue
            lbl = cat_info.get("label", cat_id)
            chp = _PickerChip(cat_wrap, cat_id, f"{lbl} ({cnt})", CAT_COLORS.get(cat_id, C["accent"]))
            chip_widgets[cat_id] = chp
            chip_order.append(chp)
        cat_wrap.bind("<Configure>", _reflow_chips)

        # ── Toolbar: count + quick bulk toggles ───────────────────────────────
        toolbar = tk.Frame(win, bg=C["bg"])
        toolbar.pack(fill="x", padx=scaled(16), pady=(0, scaled(6)))
        showing_lbl = tk.Label(toolbar, text="", bg=C["bg"], fg=C["muted"], font=UF(8))
        showing_lbl.pack(side="left")

        # ── Scrollable card list ──────────────────────────────────────────────
        list_outer_box = RoundedCard(
            win, bg=C["bg"], border=C["border"], outer_bg=C["bg"],
            radius=scaled(10), padx=scaled(6), pady=scaled(6), pad=1,
        )
        list_outer_box.pack(fill="both", expand=True, padx=scaled(16))

        desc_labels: List[tk.Label] = []

        def _sync_wrap(width: int):
            wl = max(scaled(240), width - scaled(96))
            for lbl in desc_labels:
                try:
                    if lbl.winfo_exists():
                        lbl.configure(wraplength=wl)
                except Exception:
                    pass

        _, canvas, inner, schedule_scroll = _make_scrollable_container(
            list_outer_box.body, bg=C["bg"], on_resize=_sync_wrap,
        )

        # ── Footer ────────────────────────────────────────────────────────────
        divider(win).pack(fill="x", padx=scaled(16), pady=(scaled(10), 0))
        pick_bottom = tk.Frame(win, bg=C["bg"])
        pick_bottom.pack(fill="x", padx=scaled(16), pady=scaled(12))

        sel_badge = RoundedBadge(
            pick_bottom, text="0 selected", bg=C["panel2"], fg=C["muted"],
            border=C["border"], outer_bg=C["bg"], font=UF(8, "bold"), padx=10, pady=4,
        )
        sel_badge.pack(side="left")

        add_btn = styled_button(
            pick_bottom, "Add Selected", lambda: add_selected(),
            accent=True, bold=True, icon="plus-circle", state="disabled",
        )
        add_btn.pack(side="right")
        styled_button(pick_bottom, "Cancel", win.destroy).pack(side="right", padx=(0, scaled(8)))

        # ── Pre-build all distro cards once for instant filtering ─────────────
        row_items: List[dict] = []
        check_vars: Dict[str, tk.BooleanVar] = {}

        def _draw_checkbox(cv: tk.Canvas, checked: bool, card_bg: str):
            cv.delete("all")
            cv.configure(bg=card_bg)
            sz = scaled(20)
            if checked:
                draw_bs_icon(cv, "check-circle-fill", C["accent"], size=scaled(18))
            else:
                box = scaled(16)
                pad = (sz - box) // 2
                img = _make_round_rect_img(
                    box, box, scaled(5), C["panel2"], C.get("border_hi", C["border"]),
                    card_bg, master=cv,
                )
                if img is not None:
                    cv._chk_img = img
                    cv.create_image(sz / 2.0, sz / 2.0, image=img, anchor="center")
                else:
                    cv.create_rectangle(pad, pad, sz - pad, sz - pad,
                                        outline=C.get("border_hi", C["border"]), fill=C["panel2"])

        def _style_row(ri: dict):
            checked = ri["var"].get()
            hovered = ri["hovered"]
            if checked:
                bg_c = _blend_hex(C["panel"], C["accent"], 0.14 if THEME == "dark" else 0.09)
                brd_c = C["accent"]
            elif hovered:
                bg_c = C["panel2"]
                brd_c = C.get("border_hi", C["accent"])
            else:
                bg_c = C["panel"]
                brd_c = C["border"]
            ri["card"].configure(bg=bg_c, highlightbackground=brd_c)
            for w in ri["bg_widgets"]:
                w.configure(bg=bg_c)
            _draw_checkbox(ri["chk_cv"], checked, bg_c)

        def _update_selection_ui():
            n_sel = sum(1 for v in check_vars.values() if v.get())
            if n_sel:
                sel_badge.configure(
                    text=f"{n_sel} distro{'s' if n_sel != 1 else ''} selected",
                    bg=C["accent_soft"], fg=C["accent"], border=C["accent"],
                )
                add_btn.configure(
                    text=f"Add {n_sel} Distro{'s' if n_sel != 1 else ''}",
                    state="normal",
                )
            else:
                sel_badge.configure(
                    text="0 selected",
                    bg=C["panel2"], fg=C["muted"], border=C["border"],
                )
                add_btn.configure(text="Add Selected", state="disabled")

        def _toggle_row(ri: dict):
            ri["var"].set(not ri["var"].get())
            _style_row(ri)
            _update_selection_ui()

        for d in downloadable:
            name = d["name"]
            cat_id = d.get("cat", "Linux-ISOs")
            cat_label = CATEGORIES.get(cat_id, {}).get("label", cat_id)
            cat_c = CAT_COLORS.get(cat_id, C["accent"])
            cat_fg = cat_c if THEME == "dark" else _blend_hex(cat_c, "#0f172a", 0.45)
            cat_pill_bg = _blend_hex(C["panel2"], cat_c, 0.16 if THEME == "dark" else 0.12)

            src_entry = ISO_SOURCES.get(name)
            src_label = self._autodl_source_badge(src_entry)
            persist_type = d.get("persist", "NULL")
            has_persist = bool(persist_type and persist_type != "NULL") and cat_id != "Windows-On-VHD"
            desc_raw = (d.get("description") or "").strip()
            if len(desc_raw) > 130:
                desc_raw = desc_raw[:127].rstrip() + "…"

            var = check_vars.setdefault(name, tk.BooleanVar(value=False))

            card = tk.Frame(inner, bg=C["panel"], highlightthickness=1,
                            highlightbackground=C["border"], cursor="hand2")
            stripe = tk.Frame(card, bg=cat_c, width=scaled(4))
            stripe.pack(side="left", fill="y")

            body = tk.Frame(card, bg=C["panel"], cursor="hand2")
            body.pack(side="left", fill="both", expand=True, padx=scaled(10), pady=scaled(8))

            chk_cv = tk.Canvas(body, width=scaled(20), height=scaled(20),
                               bg=C["panel"], highlightthickness=0, bd=0, cursor="hand2")
            chk_cv.pack(side="left", padx=(0, scaled(10)))

            text_col = tk.Frame(body, bg=C["panel"], cursor="hand2")
            text_col.pack(side="left", fill="both", expand=True)

            top_row = tk.Frame(text_col, bg=C["panel"], cursor="hand2")
            top_row.pack(fill="x")
            name_lbl = tk.Label(top_row, text=name, bg=C["panel"], fg=C["text"],
                                font=UF(10, "bold"), anchor="w", cursor="hand2")
            name_lbl.pack(side="left")

            pills_row = tk.Frame(top_row, bg=C["panel"], cursor="hand2")
            pills_row.pack(side="right")

            tk.Label(
                pills_row, text=cat_label, bg=cat_pill_bg, fg=cat_fg,
                font=UF(7, "bold"), padx=scaled(6), pady=scaled(1),
            ).pack(side="left", padx=(scaled(4), 0))

            if has_persist:
                p_bg = C["success_soft"]
                p_fg = C["success"]
                tk.Label(
                    pills_row, text="Persistence", bg=p_bg, fg=p_fg,
                    font=UF(7, "bold"), padx=scaled(6), pady=scaled(1),
                ).pack(side="left", padx=(scaled(4), 0))

            tk.Label(
                pills_row, text=src_label, bg=C["panel2"], fg=C["muted"],
                font=UF(7), padx=scaled(6), pady=scaled(1),
            ).pack(side="left", padx=(scaled(4), 0))

            bg_widgets = [body, text_col, top_row, name_lbl, pills_row]
            if desc_raw:
                desc_lbl = tk.Label(
                    text_col, text=desc_raw, bg=C["panel"], fg=C["muted"],
                    font=UF(8), anchor="w", justify="left", wraplength=scaled(520), cursor="hand2",
                )
                desc_lbl.pack(fill="x", pady=(scaled(2), 0))
                desc_labels.append(desc_lbl)
                bg_widgets.append(desc_lbl)

            ri = {
                "distro": d,
                "name": name,
                "cat": cat_id,
                "search_blob": f"{name} {cat_label} {src_label} {desc_raw}".lower(),
                "var": var,
                "hovered": False,
                "card": card,
                "chk_cv": chk_cv,
                "bg_widgets": bg_widgets,
                "visible": False,
            }
            _style_row(ri)

            def _bind_recursive(widget, info=ri):
                widget.bind("<Button-1>", lambda _e, r=info: _toggle_row(r))

            for w in [card, stripe, body, chk_cv, text_col, top_row, name_lbl, pills_row] + (
                [desc_lbl] if desc_raw else []
            ):
                _bind_recursive(w)

            def _on_enter(_e, r=ri):
                if not r["hovered"]:
                    r["hovered"] = True
                    _style_row(r)

            def _on_leave(_e, r=ri):
                if _pointer_inside(r["card"]):
                    return
                if r["hovered"]:
                    r["hovered"] = False
                    _style_row(r)

            card.bind("<Enter>", _on_enter)
            card.bind("<Leave>", _on_leave)
            row_items.append(ri)

        empty_msg = (
            "All downloadable distros are already queued or installed on this drive."
            if not downloadable else
            "No distros match your current search or category filter."
        )
        empty_lbl = tk.Label(inner, text=empty_msg, bg=C["bg"], fg=C["muted"],
                             font=UF(9), pady=scaled(28))

        def _apply_filter(*_a):
            q_raw = search_var.get()
            if q_raw and q_raw != placeholder:
                search_entry.configure(fg=C["text"])
                if not search_clear.winfo_manager():
                    search_clear.pack(side="right")
            else:
                search_clear.pack_forget()

            ft = _query_text()
            sel_cat = active_cat["id"]
            shown = 0
            for ri in row_items:
                ok = (sel_cat == "all" or ri["cat"] == sel_cat) and (not ft or ft in ri["search_blob"])
                if ok:
                    if not ri["visible"]:
                        ri["card"].pack(fill="x", padx=scaled(2), pady=scaled(3))
                        ri["visible"] = True
                    shown += 1
                else:
                    if ri["visible"]:
                        ri["card"].pack_forget()
                        ri["visible"] = False

            if shown == 0:
                if not empty_lbl.winfo_manager():
                    empty_lbl.pack(fill="x")
            else:
                empty_lbl.pack_forget()

            showing_lbl.configure(
                text=f"Showing {shown} of {len(downloadable)} downloadable distros"
                if downloadable else "No additional distros to add"
            )
            avail_badge.configure(
                text=f"{shown} shown" if (ft or sel_cat != "all") else f"{len(downloadable)} available"
            )
            canvas.yview_moveto(0)
            schedule_scroll()

        def _select_cat(cid: str):
            active_cat["id"] = cid
            for k, chp in chip_widgets.items():
                chp.set_active(k == cid)
            _apply_filter()

        def _select_visible():
            for ri in row_items:
                if ri["visible"] and not ri["var"].get():
                    ri["var"].set(True)
                    _style_row(ri)
            _update_selection_ui()

        def _clear_selection():
            for ri in row_items:
                if ri["var"].get():
                    ri["var"].set(False)
                    _style_row(ri)
            _update_selection_ui()

        styled_button(toolbar, "Clear", _clear_selection, small=True, outline=True).pack(side="right")
        styled_button(toolbar, "Select Visible", _select_visible, small=True, outline=True).pack(
            side="right", padx=(0, scaled(6)),
        )

        search_var.trace_add("write", _apply_filter)
        _apply_filter()
        _update_selection_ui()

        def add_selected():
            chosen = [d for d in downloadable if check_vars.get(d["name"], tk.BooleanVar()).get()]
            if not chosen:
                return
            for d in chosen:
                self._add_autodl_row(d)
                self._autodl_log(self._autodl_queue[-1], "Queued - press Start to begin downloading.")
            win.destroy()
            self._autodl_update_summary()

        def _on_escape(_e=None):
            if _query_text():
                search_var.set("")
                return
            win.destroy()

        win.bind("<Escape>", _on_escape)
        win.bind("<Control-f>", lambda _e: (search_entry.focus_set(), search_entry.select_range(0, END)))
        win.bind("<Return>", lambda _e: add_selected() if sum(1 for v in check_vars.values() if v.get()) else None)
        win.protocol("WM_DELETE_WINDOW", win.destroy)

        try:
            win.update_idletasks()
            _reflow_chips()
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            rw = self.winfo_width() or scaled(960)
            rh = self.winfo_height() or scaled(720)
            ww, wh = win.winfo_width(), win.winfo_height()
            x = max(20, rx + (rw - ww) // 2)
            y = max(20, ry + (rh - wh) // 2)
            win.geometry(f"+{x}+{y}")
        except Exception:
            ignored()

        search_entry.focus_set()

    def _add_autodl_row(self, distro: dict, resume_note: Optional[str] = None):
        category     = distro.get("cat", "Linux-ISOs")
        persist_type = distro.get("persist", "NULL")
        is_vhd       = category == "Windows-On-VHD"
        supports_persist = bool(persist_type and persist_type != "NULL") and not is_vhd

        item = {
            "name": distro["name"], "distro": distro, "category": category,
            "persist_type": persist_type,
            "persist_var": tk.BooleanVar(value=False),
            "persist_size_var": tk.StringVar(
                value="16384" if persist_type == "live" else "4096"),
            "source_entry": ISO_SOURCES.get(distro["name"]),
            "state": "queued_dl",
            # Which physical drive this item belongs to - captured now so
            # it stays put even if a different drive gets selected later
            # (see _autodl_refresh_visibility and _autodl_find_ready_drive).
            "drive_key": self._autodl_drive_key(self.selected_drive),
            "volume_id": (self.selected_drive or {}).get("vol_id"),
        }

        row = tk.Frame(self.autodl_rows_inner, bg=C["panel"],
                       highlightthickness=1, highlightbackground=C["border"])
        row.pack(fill="x", pady=3, padx=2)
        cat_c = CAT_COLORS.get(category, C["accent"])
        tk.Frame(row, bg=cat_c, width=4).pack(side="left", fill="y")
        row_body = tk.Frame(row, bg=C["panel"])
        row_body.pack(side="left", fill="both", expand=True, pady=7)

        top = tk.Frame(row_body, bg=C["panel"])
        top.pack(fill="x", padx=10)
        icon = CAT_ICONS.get(category, "•")
        tk.Label(top, text=f"{icon}  {distro['name']}", bg=C["panel"], fg=C["text"],
                 font=UF(10, "bold"), anchor="w").pack(side="left", fill="x", expand=True)
        remove_btn = styled_button(top, "✕", command=lambda: self._remove_autodl_row(item),
                                   small=True, danger=True)
        remove_btn.pack(side="right")
        item["remove_btn"] = remove_btn
        add_tooltip(remove_btn, "Remove this distro from the queue")
        retry_btn = styled_button(top, "↻", command=lambda: self._retry_autodl_row(item),
                                  small=True)
        item["retry_btn"] = retry_btn
        add_tooltip(retry_btn, "Retry just this download")

        cat_label = CATEGORIES.get(category, {}).get("label", category)
        cat_row = tk.Frame(row_body, bg=C["panel"])
        cat_row.pack(fill="x", padx=10, pady=(2, 0))
        tk.Label(cat_row, text=cat_label, bg=C["panel"], fg=C["muted"],
                font=UF(9), anchor="w").pack(side="left", fill="x", expand=True)

        if supports_persist:
            opts = tk.Frame(cat_row, bg=C["panel"])
            opts.pack(side="right")
            persist_chk = tk.Checkbutton(opts, text="Persistence", variable=item["persist_var"],
                          bg=C["panel"], fg=C["text"], activebackground=C["panel"],
                          activeforeground=C["text"],
                          selectcolor=C["panel2"], font=UF(9), bd=0,
                          highlightthickness=0, cursor="hand2")
            persist_chk.pack(side="left")
            add_tooltip(persist_chk,
                        "Set aside space on the drive to save files and "
                        "settings between boots, instead of resetting every "
                        "time like a normal live USB.")
            size_opts = (("8192", "8 GB"), ("16384", "16 GB"), ("32768", "32 GB")) \
                if persist_type == "live" \
                else (("1024", "1 GB"), ("2048", "2 GB"), ("4096", "4 GB"),
                      ("8192", "8 GB"), ("16384", "16 GB"), ("32768", "32 GB"))
            size_menu = ttk.Combobox(opts, textvariable=item["persist_size_var"],
                                     values=[v for v, _ in size_opts],
                                     width=7, state="readonly")
            size_menu.pack(side="left", padx=(6, 0))
            tk.Label(opts, text="MB", bg=C["panel"], fg=C["muted"],
                    font=UF(9)).pack(side="left", padx=(3, 0))

        bar_bg = tk.Frame(row_body, bg=C["panel2"], height=5)
        bar_bg.pack(fill="x", padx=10, pady=(6, 0))
        bar_bg.pack_propagate(False)
        bar_fg = tk.Frame(bar_bg, bg=C["accent"], height=5)
        bar_fg.place(x=0, y=0, relheight=1, relwidth=0)
        status_lbl = tk.Label(row_body, text=(resume_note or "Queued for download"),
                              bg=C["panel"], fg=C["muted"], font=UF(8))
        status_lbl.pack(anchor="w", padx=10, pady=(3, 0))

        item.update({"row": row, "bar_fg": bar_fg, "status_lbl": status_lbl})
        self._autodl_queue.append(item)
        self._update_autodl_empty_hint()

    def _autodl_partials_for(self, items) -> List[Tuple[dict, Path]]:
        """(item, .part path) pairs for partial downloads on each item's drive.

        Uses the same filename -> distro matching as _autodl_scan_for_resumable,
        so "has a partial" here means exactly "this would be re-queued next
        launch". Only files that match one of the given items are returned -
        never a blanket *.part sweep. A drive that isn't currently present
        just yields nothing (there's nothing to find or delete)."""
        found: List[Tuple[dict, Path]] = []
        roots: Dict[str, Optional[Path]] = {}
        for item in items:
            key = item.get("drive_key")
            if key not in roots:
                d = self._autodl_find_ready_drive(key)
                drive = drive_root(d.get("path", d.get("device", ""))) if d else None
                roots[key] = yumi_root(drive) if drive else None
            root = roots[key]
            if not root or not root.is_dir():
                continue
            if check_volume(item.get("volume_id"), root.parent if root.name in ORG_ROOT_NAMES
                            else root):
                continue    # a different stick is at that letter now - not its partials
            try:
                candidates = list(root.rglob("*.part"))
            except OSError:
                continue
            for part_path in candidates:
                match = match_distro_by_filename(part_path.name[:-len(".part")])
                if match and match["name"] == item["name"]:
                    found.append((item, part_path))
        return found

    @staticmethod
    def _fmt_partial_size(paths) -> str:
        total = 0
        for p in paths:
            try:
                total += p.stat().st_size
            except OSError:
                ignored()
        if total >= 1024 ** 3:
            return f"{total / 1024 ** 3:.1f} GB"
        return f"{max(1, total // (1024 * 1024))} MB"

    def _autodl_delete_partials(self, partials: List[Path], threads=(), tries: int = 0):
        """Delete .part files, first waiting (without blocking the UI) for any
        cancelled download workers to finish - on Windows a file still open
        by the worker can't be deleted."""
        if tries < 50 and any(t.is_alive() for t in threads):
            self.after(200, lambda: self._autodl_delete_partials(partials, threads, tries + 1))
            return
        deleted, failed = 0, []
        for p in partials:
            try:
                p.unlink()
                deleted += 1
            except FileNotFoundError:
                pass
            except OSError as e:
                failed.append((p, e))
        if deleted:
            self._autodl_log(None, f"Deleted {deleted} partial download file(s).", "success")
        for p, e in failed:
            self._autodl_log(None, f"Couldn't delete {p.name} ({e}). Close anything using it "
                                   "and delete it by hand, or it will be offered for resume "
                                   "next time YUMI starts.", "warn")
        self._autodl_update_summary()

    def _remove_autodl_row(self, item: dict):
        if item["state"] not in ("queued_dl", "done", "error"):
            return  # don't yank something actively downloading/installing
        partials = [p for _, p in self._autodl_partials_for([item])] \
            if item["state"] != "done" else []
        delete_partials = False
        if partials:
            ans = messagebox.askyesnocancel(
                "Remove from queue",
                f"{item['name']} has a partial download on the drive "
                f"({self._fmt_partial_size(partials)}).\n\n"
                "Yes - delete the partial file too.\n"
                "No - keep it. It will be offered for resume again the next "
                "time YUMI starts.\n"
                "Cancel - leave it in the queue.")
            if ans is None:
                return
            delete_partials = bool(ans)
        item["row"].destroy()
        self._autodl_queue.remove(item)
        self._update_autodl_empty_hint()
        self._autodl_log(item, "Removed from the queue.", "warn")
        if delete_partials:
            self._autodl_delete_partials(partials)
        self._autodl_update_summary()

    def _retry_autodl_row(self, item: dict):
        """Requeue just this one item after a failure - doesn't touch
        anything else in the queue, unlike Start (which requeues every
        pending/errored item). The partial file from the failed attempt,
        if any, is left in place so download_to_file resumes it rather
        than starting over."""
        if item["state"] != "error":
            return
        item["state"] = "queued_dl"
        item["last_error"] = ""
        if self._autodl_drive_key(self.selected_drive) == item.get("drive_key"):
            self._bind_item_to_drive(item, self.selected_drive)
        item["status_lbl"].configure(text="Queued for download", fg=C["muted"])
        item["bar_fg"].configure(bg=C["accent"])
        item["bar_fg"].place(relwidth=0)
        item["retry_btn"].pack_forget()
        self._autodl_log(item, "Retrying.")
        self._autodl_update_summary()
        if self._autodl_running:
            return  # the pump will pick this item up on its own next cycle
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Select a USB drive first.")
            return
        if not d.get("prepared"):
            messagebox.showwarning("Drive not prepared",
                                   "Prepare this drive with YUMI first (see the drive panel).")
            return
        self._autodl_running = True
        self._autodl_pump()

    def _update_autodl_empty_hint(self):
        current_key = self._autodl_drive_key(self.selected_drive)
        visible = [it for it in self._autodl_queue if it.get("drive_key") == current_key]
        if visible:
            self.autodl_empty_lbl.pack_forget()
        elif self._autodl_queue:
            # Other drives have items queued/running - just none for this one.
            self.autodl_empty_lbl.configure(
                text="Nothing queued for this drive. Click 'Add Distros…' to pick some.")
            self.autodl_empty_lbl.pack(pady=20)
        else:
            self.autodl_empty_lbl.configure(
                text="No distros queued yet. Click 'Add Distros…' to pick some.")
            self.autodl_empty_lbl.pack(pady=20)

    def _autodl_clear(self):
        # Only touch items belonging to the drive currently selected -
        # cancelling and clearing every drive's queue just because one was
        # in view would undo work on drives the person isn't even looking
        # at right now. Each worker checks its own cancel_event between
        # chunks (see download_to_file) and leaves its .part file in place
        # when it notices, so this is safe even for an active download.
        current_key = self._autodl_drive_key(self.selected_drive)
        to_clear = [it for it in self._autodl_queue
                    if it.get("drive_key") == current_key and it["state"] != "done"]
        partials = [p for _, p in self._autodl_partials_for(to_clear)]
        delete_partials = False
        if partials:
            ans = messagebox.askyesnocancel(
                "Clear Queue",
                f"{len(partials)} of the queued downloads "
                f"{'has' if len(partials) == 1 else 'have'} partial files on the drive "
                f"({self._fmt_partial_size(partials)} total).\n\n"
                "Yes - clear the queue and delete the partial files.\n"
                "No - clear the queue but keep the partial files. They will be "
                "offered for resume again the next time YUMI starts.\n"
                "Cancel - leave the queue as it is.")
            if ans is None:
                return
            delete_partials = bool(ans)
        # Worker threads of cancelled downloads, so deletion can wait for
        # them to release their .part file.
        threads = [self._autodl_active[id(it)][0] for it in to_clear
                   if id(it) in self._autodl_active]
        remaining = []
        cleared = 0
        for item in list(self._autodl_queue):
            if item.get("drive_key") != current_key:
                remaining.append(item)
                continue
            ev = item.get("cancel_event")
            if ev is not None:
                ev.set()
            self._autodl_active.pop(id(item), None)
            self._autodl_by_id.pop(id(item), None)
            item["row"].destroy()
            cleared += 1
        self._autodl_queue[:] = remaining
        self._update_autodl_empty_hint()
        if cleared:
            if delete_partials:
                self._autodl_log(None, f"Cleared {cleared} download(s) from the queue.", "warn")
                self._autodl_delete_partials(partials, threads)
            elif partials:
                self._autodl_log(None, f"Cleared {cleared} download(s) from the queue. Partial files "
                                       "were kept and will be offered for resume again next time "
                                       "YUMI starts.", "warn")
            else:
                self._autodl_log(None, f"Cleared {cleared} download(s) from the queue.", "warn")
        self._autodl_update_summary()

    def _autodl_start(self):
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Select a USB drive first.")
            return
        if not d.get("prepared"):
            messagebox.showwarning("Drive not prepared",
                                   "Prepare this drive with YUMI first (see the drive panel).")
            return
        current_key = self._autodl_drive_key(d)
        pending = [it for it in self._autodl_queue
                   if it.get("drive_key") == current_key
                   and it["state"] in ("queued_dl", "error")]
        if not pending:
            messagebox.showinfo("Auto Download",
                                 "Nothing to queue (all is progressing or already finished).")
            return
        self._autodl_log(None, f"Starting: {len(pending)} download(s) in the queue "
                               f"({self.autodl_concurrency_var.get()} at a time).")
        for it in pending:
            it["state"] = "queued_dl"
            self._bind_item_to_drive(it, d)
            it["status_lbl"].configure(text="Queued for download", fg=C["muted"])
            it["bar_fg"].configure(bg=C["accent"])
            it["bar_fg"].place(relwidth=0)
            if it.get("retry_btn"):
                it["retry_btn"].pack_forget()

        # The pump loop is shared across every drive's queue (it just skips
        # items whose drive isn't currently ready - see
        # _autodl_find_ready_drive), so if it's already ticking for another
        # drive's downloads there's no need to kick off a second one.
        if not self._autodl_running:
            self._autodl_running = True
            self._autodl_pump()

    def _autodl_kick(self):
        """Make sure the shared download pump is running (no dialogs; see _autodl_start)."""
        if not self._autodl_running:
            self._autodl_running = True
            self._hints_shown = set()
            self._autodl_pump()

    def _autodl_panel_free(self) -> bool:
        """The bottom progress panel is ours unless a one-off job (install, prepare, ...) is running
        or has only just finished (so its result isn't wiped before it can be read)."""
        return (self._job_queue is None
                and time.time() - getattr(self, "_job_finished_at", 0) > 8)

    def _autodl_log(self, item: Optional[dict], text: str, typ: str = "log"):
        """Queue a line for the progress log; it's written as soon as the panel is free.
        item=None for a line about the queue as a whole."""
        if text:
            prefix = f"[{item['name']}] " if item else ""
            # tagged with the item's drive so another drive's lines wait for that drive
            # to be selected (None = about the queue as a whole, shown anywhere)
            self._autodl_pending_log.append(
                (prefix + text, typ, item.get("drive_key") if item else None))

    def _autodl_update_summary(self):
        """Refresh the progress panel + Add Multiple strip. Never raises: this runs inside the
        download pump's timer loop, and an exception here would stop the pump rescheduling itself."""
        try:
            self._autodl_update_summary_impl()
        except Exception:
            import traceback
            traceback.print_exc()

    def _autodl_update_summary_impl(self):
        # Progress panel + strip reflect the selected drive only (see _autodl_drive_key)
        cur_key = self._autodl_drive_key(self.selected_drive)
        items = [it for it in self._autodl_queue if it.get("drive_key") == cur_key]
        my_log = [e for e in self._autodl_pending_log if e[2] in (None, cur_key)]
        active = [it for it in items if it["state"] == "downloading"]
        queued = [it for it in items if it["state"] == "queued_dl"]
        done = [it for it in items if it["state"] == "done"]
        failed = [it for it in items if it["state"] == "error"]
        self._update_downloads_strip(active, queued, done, failed)
        if not self._autodl_panel_free():
            return
        finished_all = len(done) + len(failed)
        if not getattr(self, "_autodl_panel_busy", False) and (active or queued or my_log):
            self._clear_progress()                 # take over the panel from whatever was last shown
            self._autodl_panel_busy = True
            # A fresh take-over = a fresh run: only downloads finished from here on
            # count toward the bar, and it starts from empty again.
            self._autodl_prog_base = finished_all
            self._autodl_prog_hw = 0
            self._autodl_prog_shown = None
        if not getattr(self, "_autodl_panel_busy", False):
            return
        for text, typ, _k in my_log:
            self._prog_append(text, typ, None)
        self._autodl_pending_log[:] = [e for e in self._autodl_pending_log if e not in my_log]
        if active or queued:
            title = f"Downloads: {len(active)} active, {len(queued)} queued"
            if self._autodl_max_conc() > 1:
                # Several downloads report at once, so the bar shows progress of the whole
                # batch: finished downloads count as 100%, active ones as their current %,
                # queued ones as 0, out of everything in this run. It never moves backwards
                # within a run - a single download's own progress can restart, and files
                # added mid-run grow the total.
                # Each row still shows its own bar and detail.
                base = min(getattr(self, "_autodl_prog_base", 0), finished_all)
                finished = finished_all - base
                total = finished + len(active) + len(queued)
                part = sum(max(0, min(100, it.get("pct") or 0)) for it in active)
                overall = int((finished * 100 + part) / total) if total else 0
                overall = self._autodl_prog_hw = max(getattr(self, "_autodl_prog_hw", 0),
                                                     min(100, overall))
                text = f"{overall}%  {finished} of {total} done"
            else:
                # One at a time: that download's own progress and detail, as before.
                pcts = [it.get("pct") for it in active if it.get("pct") is not None]
                overall = int(sum(pcts) / len(pcts)) if pcts else 0
                lead = active[0]["status_lbl"].cget("text") if active else "Waiting to start\u2026"
                text = (f"{overall}%  " if pcts else "") + (lead if len(lead) <= 70 else lead[:67] + "\u2026")
            self._autodl_show_progress(title, C["text"], overall / 100, C["accent"], text)
        elif not (done or failed):
            # queue emptied (cleared/removed) - leave the log lines, drop the bar and counts
            self._autodl_show_progress("Downloads: queue empty", C["muted"], 0.0, C["accent"], "")
            self._autodl_panel_busy = False
        else:
            ok = not failed
            self._autodl_show_progress(
                f"Downloads finished: {len(done)} done" + (f", {len(failed)} failed" if failed else ""),
                C["success"] if ok else C["danger"], 1.0,
                C["success"] if ok else C["danger"], "")
            self._autodl_panel_busy = False

    def _autodl_max_conc(self) -> int:
        try:
            n = int(self.autodl_concurrency_var.get())
        except (ValueError, AttributeError):
            return 2
        return n if n in (1, 2, 3, 4) else 2

    def _autodl_show_progress(self, title: str, title_fg: str, rel: float, bar_color: str, text: str):
        """Writes the download summary into the progress panel, touching only what changed.
        The pump calls this every 200 ms; rewriting identical values still makes Tk redraw
        the widgets, which shows up as flicker."""
        shown = getattr(self, "_autodl_prog_shown", None) or {}
        new = {"title": (title, title_fg), "bar": (round(rel, 3), bar_color), "text": text}
        if shown.get("title") != new["title"]:
            self._prog_title_lbl.configure(text=title, fg=title_fg)
        if shown.get("bar") != new["bar"]:
            self._prog_bar.configure(bg=bar_color)
            self._prog_bar.place(relwidth=rel)
        if shown.get("text") != new["text"]:
            self._set_prog_pct_text(text)
        self._autodl_prog_shown = new

    def _queue_indicator_tick(self):
        """Every 500 ms: refresh the Create-tab queue strip and the count badges on the
        'Add Multiple' / 'Auto Download' tab buttons, so it's obvious from any tab that
        several files are downloading or being copied. Never raises, always reschedules."""
        try:
            # Auto Download items belong to one drive each (drive_key); only count the
            # ones for the drive currently selected, so the tab badge / Create strip
            # don't show another drive's queue as if it were this one's.
            _cur_key = self._autodl_drive_key(self.selected_drive)
            dl = [it for it in getattr(self, "_autodl_queue", [])
                  if it.get("drive_key") == _cur_key]
            dl_active = [it for it in dl if it.get("state") == "downloading"]
            dl_queued = [it for it in dl if it.get("state") == "queued_dl"]
            dl_failed = [it for it in dl if it.get("state") == "error"]
            dl_done = [it for it in dl if it.get("state") == "done"]
            cp = [it for it in getattr(self, "_drop_queue", [])
                  if it.get("drive_key") == _cur_key]
            cp_running = [it for it in cp if it.get("state") == "running"]
            cp_queued = [it for it in cp if it.get("state") == "queued"]
            cp_failed = [it for it in cp if it.get("state") == "error"]
            cp_done = [it for it in cp if it.get("state") == "done"]

            self._refresh_tab_strip()       # queue/LAN work started or finished: keep its tab reachable

            # tab badges (only touch the button when the text really changes)
            inst_list = (self.selected_drive or {}).get("_installed") or []
            for tab, base, n in (("autodl", "Auto Download", len(dl_active) + len(dl_queued)),
                                 ("addqueue", "Add Multiple", len(cp_running) + len(cp_queued)),
                                 ("installed", "Installed", len(inst_list))):
                btn = self.tab_btns.get(tab)
                if btn is not None:
                    want = f"{base} ({n})" if n else base
                    if btn.cget("text") != want:
                        btn.configure(text=want)

            # Create-tab strip
            def _part(label, a, q, d, fl, active_word):
                bits = [f"{n} {w}" for n, w in ((len(a), active_word), (len(q), "queued"),
                                                (len(d), "done"), (len(fl), "failed")) if n]
                return f"{label}: " + ", ".join(bits) if bits else ""
            segs = [x for x in (
                _part("\u2b07 Downloads", dl_active, dl_queued, dl_done, dl_failed, "downloading"),
                _part("Copying to drive", cp_running, cp_queued, cp_done, cp_failed, "running")) if x]
            strip = getattr(self, "_create_strip", None)
            if strip is not None:
                if not segs:
                    if strip.winfo_manager():
                        strip.pack_forget()
                else:
                    names = [it["name"] for it in dl_active + cp_running + dl_queued + cp_queued][:2]
                    more = len(dl_active) + len(cp_running) + len(dl_queued) + len(cp_queued) - len(names)
                    text = "   |   ".join(segs)
                    if names:
                        text += "  -  " + ", ".join(names) + (f" +{more} more" if more > 0 else "")
                    if self._create_strip_lbl.cget("text") != text:
                        self._create_strip_lbl.configure(text=text)
                    # "View queue" goes to whichever queue has live work
                    self._queue_strip_target = ("addqueue"
                                                if (cp_running or cp_queued) and not (dl_active or dl_queued)
                                                else "autodl")
                    if not strip.winfo_manager():
                        strip.pack(fill="x", padx=16, pady=(10, 0), before=self._create_strip_anchor)
        except Exception:
            ignored()
        finally:
            self.after(500, self._queue_indicator_tick)

    def _update_downloads_strip(self, active, queued, done, failed):
        """The 'Downloads' strip on the Add Multiple tab (hidden while the queue is empty)."""
        strip = getattr(self, "_dl_strip", None)
        if strip is None:
            return
        _cur_key = self._autodl_drive_key(self.selected_drive)
        _mine = lambda lst: [it for it in lst if it.get("drive_key") == _cur_key]
        active, queued, done, failed = _mine(active), _mine(queued), _mine(done), _mine(failed)
        total = len(active) + len(queued) + len(done) + len(failed)
        if not total:
            strip.pack_forget()
            return
        parts = []
        for n, word in ((len(active), "downloading"), (len(queued), "queued"),
                        (len(done), "done"), (len(failed), "failed")):
            if n:
                parts.append(f"{n} {word}")
        names = [it["name"] for it in active + queued][:3]
        text = "\u2b07 Downloads: " + ", ".join(parts)
        if names:
            text += "  -  " + ", ".join(names) + ("\u2026" if len(active) + len(queued) > 3 else "")
        if self._dl_strip_lbl.cget("text") != text:
            self._dl_strip_lbl.configure(text=text)
        if not strip.winfo_manager():          # not packed yet (winfo_ismapped is false on hidden tabs)
            strip.pack(fill="x", pady=(0, 10), before=self.drop_zone)

    def _autodl_download_worker(self, item: dict, job_q: "queue.Queue"):
        """Runs on a worker thread - must not touch Tk. Streams the ISO
        straight into the drive's category folder (no local cache) and
        finalizes the install entry in one pass, via the exact same
        run_download_iso used by the single-distro 'Download' button, so
        batch downloads can't drift from that flow."""
        body = {
            "drive":      item["drive_path"],
            "category":   item["category"],
            "distroName": item["name"],
            "persistMb":  int(item["persist_size_var"].get())
                          if item["persist_var"].get() else 0,
            "sourceEntry": item["source_entry"],
            "cancel_event": item.get("cancel_event"),
            "volumeId":   item.get("volume_id"),
        }
        try:
            run_download_iso(body, job_q)
        except Exception as e:
            job_q.put({"type": "error", "text": f"Unexpected error: {e}"})
            job_q.put({"type": "done", "rc": 1})
        finally:
            item["iso_name"] = body.get("isoName", item.get("iso_name", ""))

    def _autodl_pump(self):
        if not self._autodl_running:
            return

        # 1. Drain messages from every currently-active download.
        for item_id, (thread, job_q) in list(self._autodl_active.items()):
            item = self._autodl_by_id.get(item_id)
            try:
                while True:
                    msg = job_q.get_nowait()
                    t = msg.get("type")
                    if t == "sudo_prompt":
                        # an elevation prompt from a worker (Linux, drive mounted unwritable)
                        msg["result"][0] = _ask_sudo_password()
                        msg["event"].set()
                        continue
                    if t == "progress":
                        pct = msg.get("pct")
                        if pct is not None:
                            item["bar_fg"].place(relwidth=max(0, min(100, pct)) / 100)
                            item["pct"] = pct
                        item["status_lbl"].configure(text=msg.get("label", "Downloading..."), fg=C["muted"])
                    elif t == "log":
                        item["status_lbl"].configure(text=msg.get("text", ""), fg=C["muted"])
                        self._autodl_log(item, msg.get("text", ""), "log")
                    elif t in ("success", "warn"):
                        self._autodl_log(item, msg.get("text", ""), t)
                    elif t == "error":
                        item["last_error"] = msg.get("text", "")
                        self._autodl_log(item, msg.get("text", ""), "error")
                    elif t == "done":
                        rc = msg.get("rc", 1)
                        del self._autodl_active[item_id]
                        item["cancel_event"] = None
                        self._autodl_log(item, {0: "Finished.", 2: "Cancelled - will resume if retried."}.get(
                            rc, "Failed."), {0: "success", 2: "warn"}.get(rc, "error"))
                        if rc == 0:
                            self.after(300, self._refresh_installed_after_change)
                            item["state"] = "done"
                            item["bar_fg"].configure(bg=C["success"])
                            item["bar_fg"].place(relwidth=1.0)
                            item["status_lbl"].configure(text="Done", fg=C["success"])
                            if item.get("retry_btn"):
                                item["retry_btn"].pack_forget()
                        elif rc == 2:
                            # Cancelled (currently only via Clear Queue, which
                            # destroys the row right after this anyway) - the
                            # .part file was left in place, so this is
                            # resumable, not a failure. Requeue rather than
                            # mark as an error needing a manual retry click.
                            item["state"] = "queued_dl"
                            item["bar_fg"].configure(bg=C["accent"])
                            item["status_lbl"].configure(text="Cancelled - will resume", fg=C["muted"])
                            if item.get("retry_btn"):
                                item["retry_btn"].pack_forget()
                        else:
                            item["state"] = "error"
                            item["status_lbl"].configure(
                                text=item.get("last_error", "Download failed"), fg=C["danger"])
                            item["bar_fg"].configure(bg=C["danger"])
                            if item.get("retry_btn"):
                                item["retry_btn"].pack(side="right", padx=(0, 4), before=item["remove_btn"])
                        break
            except queue.Empty:
                pass

        # 2. Fill any free download slots. Each slot streams its ISO onto
        # whichever drive that item was actually queued for - resolved
        # fresh here via drive_key, not from self.selected_drive, so
        # switching drives in the dropdown never redirects an already-
        # queued item onto the wrong drive, and items queued for different
        # drives can proceed independently of what's currently selected.
        # An item whose drive isn't currently present/prepared is just
        # skipped for now (left queued) rather than starting on the wrong
        # drive or erroring out.
        try:
            max_conc = int(self.autodl_concurrency_var.get())
        except ValueError:
            max_conc = 2
        while len(self._autodl_active) < max_conc and not self._exclusive_job_running():
            nxt = None
            target_drive = None
            for it in self._autodl_queue:
                if it["state"] != "queued_dl":
                    continue
                target_drive = self._autodl_find_ready_drive(it.get("drive_key"))
                if target_drive:
                    nxt = it
                    break
            if not nxt:
                break
            nxt["drive_path"] = target_drive.get("path", target_drive.get("device", ""))
            nxt["state"] = "downloading"
            nxt["cancel_event"] = threading.Event()
            nxt["status_lbl"].configure(text="Starting download…", fg=C["muted"])
            job_q: queue.Queue = queue.Queue()
            t = threading.Thread(target=self._autodl_download_worker, args=(nxt, job_q), daemon=True)
            self._autodl_active[id(nxt)] = (t, job_q)
            self._autodl_by_id[id(nxt)] = nxt
            t.start()

        self._autodl_update_summary()
        still_going = bool(self._autodl_active) or any(
            it["state"] == "queued_dl" for it in self._autodl_queue)
        if still_going:
            self.after(200, self._autodl_pump)
        else:
            self._autodl_running = False
            self._refresh_drives_and_status()

