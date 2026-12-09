"""CreateTabMixin extracted from legacy monolithic yumi_gui.py."""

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


class CreateTabMixin:
    _START_STEPS = (
        ("Choose a drive", "Pick your USB drive from the USB / Target Drive list on the left."),
        ("Prepare it", "Click Prepare Drive\u2026 on the left. It installs the YUMI boot "
                       "menu - you'll choose the options and confirm first."),
        ("Add distros", "Pick one from the list and browse for or download its ISO, drag and "
                        "drop ISO files, or add several at once in Add Multiple."),
    )

    def _build_create_panel(self):
        f = self.panels["create"]

        # Queue status strip (downloads + copies in progress); packed on demand by
        # _queue_indicator_tick() so it only takes space while there's something to report.
        self._create_strip = tk.Frame(f, bg=C["panel"], highlightthickness=1,
                                      highlightbackground=C["border"])
        self._create_strip_lbl = tk.Label(self._create_strip, text="", bg=C["panel"], fg=C["text"],
                                          font=UF(9), anchor="w", justify="left", wraplength=520)
        self._create_strip_lbl.pack(side="left", fill="x", expand=True, padx=10, pady=6)
        self._create_strip_btn = styled_button(
            self._create_strip, "View queue", lambda: self.switch_tab(self._queue_strip_target),
            small=True)
        self._create_strip_btn.pack(side="right", padx=8, pady=4)
        self._queue_strip_target = "autodl"

        # Short note shown for a few seconds once a drive has just been prepared, saying
        # which tabs appeared. (A drive that isn't set up gets the start card instead.)
        self._prep_note = tk.Frame(f, bg=C["success_soft"], highlightthickness=1,
                                   highlightbackground=C["success"])
        tk.Frame(self._prep_note, bg=C["success"], width=3).pack(side="left", fill="y")
        self._prep_note_lbl = tk.Label(self._prep_note, text="", bg=C["success_soft"], fg=C["text"],
                                       font=UF(9), anchor="w", justify="left", wraplength=480)
        self._prep_note_lbl.pack(side="left", fill="x", expand=True, padx=10, pady=7)
        def _rewrap(_e=None):
            self._prep_note_lbl.configure(wraplength=max(200, self._prep_note.winfo_width() - 44))
        self._prep_note.bind("<Configure>", _rewrap, add="+")
        self._prep_note_rewrap = _rewrap
        # disk id -> detect_drive_systems() result from the last background look
        self._sys_findings: Dict[str, List[dict]] = {}
        self._prep_note_seen_unprepared: Set[str] = set()
        self._prep_note_after = None

        # The queue strip and the "drive is ready" note pack themselves just above this
        # (an always-packed, zero-height marker, so it works whichever view is showing).
        self._create_strip_anchor = tk.Frame(f, bg=C["bg"], height=0)
        self._create_strip_anchor.pack(fill="x")

        body = tk.Frame(f, bg=C["bg"])
        self._create_body = body
        self._build_start_card(f)

        self._create_loading = tk.Label(f, text="Looking for USB drives\u2026", bg=C["bg"],
                                        fg=C["muted"], font=UF(10))

        guide = tk.Frame(body, bg=C["bg"])
        guide.pack(fill="x", padx=18, pady=(14, 0))
        self._create_guide = guide
        guide_top = tk.Frame(guide, bg=C["bg"])
        guide_top.pack(fill="x")
        tk.Label(guide_top, text="Choose a Distribution", bg=C["bg"], fg=C["text"],
                 font=UF(12, "bold"), anchor="w").pack(side="left")
        self._distro_count_lbl = tk.Label(
            guide_top, text="", bg=C["panel2"], fg=C["muted"],
            font=UF(8, "bold"), padx=8, pady=1,
            highlightthickness=1, highlightbackground=C["border"])
        self._distro_count_lbl.pack(side="right")

        guide_row = tk.Frame(guide, bg=C["bg"])
        guide_row.pack(fill="x", pady=(2, 0))
        self._create_hint = tk.Label(guide_row, text="", bg=C["bg"], fg=C["muted"],
                                     font=UF(9), anchor="w", justify="left")
        self._create_hint.pack(side="left", fill="x", expand=True)
        guide_row.bind("<Configure>", lambda e: self._create_hint.configure(
            wraplength=max(200, e.width - (self._create_drop_pill.winfo_reqwidth() + 16
                                           if self._create_drop_pill.winfo_manager() else 0))),
            add="+")

        search_card = RoundedCard(
            body, bg=C["entry_bg"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(10), padx=0, pady=0, pad=1,
        )
        search_card.pack(fill="x", padx=18, pady=(10, 0))
        bar = search_card.body
        icon_size = 20
        icon_canvas = tk.Canvas(bar, width=icon_size, height=icon_size,
                                bg=C["entry_bg"], highlightthickness=0)
        icon_canvas.pack(side="left", padx=(10, 6), pady=6)
        m = 3
        icon_canvas.create_oval(m, m, icon_size - 7, icon_size - 7,
                                outline=C["muted"], width=2)
        icon_canvas.create_line(icon_size - 8, icon_size - 8,
                                icon_size - 2, icon_size - 2,
                                fill=C["muted"], width=2)
        search_entry = tk.Entry(bar, textvariable=self.search_var,
                                bg=C["entry_bg"], fg=C["muted"],
                                insertbackground=C["text"], relief="flat",
                                font=UF(10), bd=0)
        search_entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.search_entry = search_entry
        search_clear = tk.Label(bar, text="\u2715", bg=C["entry_bg"], fg=C["muted"],
                                font=UF(9), cursor="hand2", padx=10)
        self._create_search_clear = search_clear

        def _clear_search(_e=None):
            self.search_var.set("")
            search_entry.focus_set()

        search_clear.bind("<Button-1>", _clear_search)
        search_entry.bind("<Escape>", lambda _e: self.search_var.set(""))

        self._create_drop_pill = DropPill(guide_row, "\u2193  Drop ISO files here",
                                          command=self._pick_and_add_files)
        self._create_drop_anchor = self._create_hint
        add_tooltip(self._create_drop_pill,
                    "Drop .iso, .img, .vhd or .vhdx files here (or click to pick them). "
                    "Each file's distro is detected from its name and the files are added "
                    "to the selected drive one after another.")
        search_entry.insert(0, "Search distros…")

        def _on_search_in(_e=None):
            search_card.set_colors(border=C["accent"])
            if search_entry.get() == "Search distros…":
                search_entry.delete(0, END)
            search_entry.configure(fg=C["text"])

        def _on_search_out(_e=None):
            search_card.set_colors(border=C["border"])
            if not search_entry.get().strip():
                search_entry.delete(0, END)
                search_entry.insert(0, "Search distros…")
                search_entry.configure(fg=C["muted"])

        search_entry.bind("<FocusIn>", _on_search_in)
        search_entry.bind("<FocusOut>", _on_search_out)

        def _on_search_write(*_a):
            q = self.search_var.get()
            if q and q != "Search distros…":
                search_entry.configure(fg=C["text"])
                if not search_clear.winfo_manager():
                    search_clear.pack(side="right")
            else:
                search_clear.pack_forget()
            self.render_distro_list()

        self.search_var.trace_add("write", _on_search_write)

        cat_wrap = tk.Frame(body, bg=C["bg"])
        cat_wrap.pack(fill="x", padx=18, pady=(10, 0))

        self._cat_btns: Dict[str, object] = {}
        _cat_chip_order: List[object] = []

        class _CatChip(tk.Canvas):
            """Anti-aliased capsule filter pill with category color dot."""

            def __init__(self, parent, cid: str, label_txt: str, dot_hex: Optional[str],
                         on_click, active: bool = False):
                self._cid = cid
                self._label = label_txt
                self._dot_hex = dot_hex
                self._on_click = on_click
                self._active = active
                self._hovered = False
                self._imgs: list = []

                try:
                    import tkinter.font as _tkfont
                    f_bold = _tkfont.Font(font=UF(8, "bold"))
                    txt_w = f_bold.measure(label_txt)
                    txt_h = f_bold.metrics("linespace")
                except Exception:
                    txt_w, txt_h = max(36, len(label_txt) * 7), 14

                pad_x = scaled(11)
                dot_space = scaled(12) if dot_hex else 0
                w = max(scaled(44), txt_w + pad_x * 2 + dot_space)
                h = max(scaled(26), txt_h + scaled(9))
                super().__init__(parent, width=w, height=h, bg=C["bg"],
                                 highlightthickness=0, bd=0, cursor="hand2")
                self._cw = w
                self._ch = h
                self._draw()
                self.bind("<Button-1>", lambda _e: self._on_click(self._cid))
                self.bind("<Enter>", lambda _e: self._set_hover(True))
                self.bind("<Leave>", lambda _e: self._set_hover(False))

            def set_active(self, active: bool):
                if self._active != active:
                    self._active = active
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
                        alpha = 0.22 if THEME == "dark" else 0.14
                        fill_c = _blend_hex(C["panel"], dot_c, alpha)
                        border_c = dot_c
                        fg_c = C["text"] if THEME == "dark" else _blend_hex(dot_c, "#000000", 0.45)
                    else:
                        fill_c = C["accent"]
                        border_c = C["accent"]
                        fg_c = "#ffffff"
                    fnt = UF(8, "bold")
                elif self._hovered:
                    fill_c = C["panel2"]
                    border_c = C.get("border_hi", C["accent"])
                    fg_c = C["text"]
                    fnt = UF(8, "normal")
                else:
                    fill_c = C["panel"]
                    border_c = C["border"]
                    fg_c = C["muted"]
                    fnt = UF(8, "normal")

                pill_img = _make_round_rect_img(w, h, r, fill_c, border_c, C["bg"], master=self)
                if pill_img is not None:
                    self._imgs.append(pill_img)
                    self.create_image(0, 0, anchor="nw", image=pill_img)
                else:
                    self.create_rectangle(1, 1, w - 1, h - 1, fill=fill_c, outline=border_c)

                if self._dot_hex:
                    dr = scaled(3.5)
                    cx = scaled(12) + dr
                    cy = h / 2
                    dc = dot_c if (self._active or self._hovered) else _blend_hex(fill_c, dot_c, 0.78)
                    self.create_oval(cx - dr, cy - dr, cx + dr, cy + dr, fill=dc, outline="")
                    tx = cx + dr + scaled(6)
                    self.create_text(tx, cy, text=self._label, fill=fg_c, font=fnt, anchor="w")
                else:
                    self.create_text(w / 2, h / 2, text=self._label, fill=fg_c, font=fnt, anchor="center")

        all_chip = _CatChip(cat_wrap, "all", "All Distros", None, self.set_cat, active=True)
        self._cat_btns["all"] = all_chip
        _cat_chip_order.append(all_chip)

        for cat_id, cat_info in CATEGORIES.items():
            if IS_LINUX and cat_id == "Windows-On-VHD":
                continue  # VHD installs require Windows - hide on Linux
            lbl = cat_info.get("label", cat_id)
            dot_c = CAT_COLORS.get(cat_id, C["accent"])
            chip = _CatChip(cat_wrap, cat_id, lbl, dot_c, self.set_cat, active=False)
            self._cat_btns[cat_id] = chip
            _cat_chip_order.append(chip)

        def _reflow_cats(_e=None):
            avail_w = cat_wrap.winfo_width()
            if avail_w <= 10:
                avail_w = max(200, body.winfo_width() - scaled(36))
            gx, gy = scaled(6), scaled(6)
            x, y, row_h = 0, 0, 0
            for chip in _cat_chip_order:
                cw, ch = chip._cw, chip._ch
                if x > 0 and x + cw > avail_w:
                    x = 0
                    y += row_h + gy
                    row_h = 0
                chip.place(x=x, y=y, width=cw, height=ch)
                x += cw + gx
                row_h = max(row_h, ch)
            total_h = y + row_h
            if total_h > 0 and cat_wrap.winfo_reqheight() != total_h:
                cat_wrap.configure(height=total_h)

        cat_wrap.bind("<Configure>", _reflow_cats)
        self.update_idletasks()
        _reflow_cats()
        self.after(0, _reflow_cats)

        # Framed Rounded Distro Table (Treeview) with crisp header bar
        list_card = RoundedCard(
            body, bg=C["panel"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(10), padx=0, pady=0, pad=1,
        )
        list_card.pack(fill="both", expand=True, padx=18, pady=(10, 10))
        list_frame = list_card.body

        tbl_hdr = tk.Frame(list_frame, bg=C["panel2"])
        tbl_hdr.pack(fill="x")
        tk.Label(tbl_hdr, text="DISTRIBUTION", bg=C["panel2"], fg=C["muted"],
                 font=UF(7, "bold"), anchor="w").pack(side="left", fill="x", expand=True, padx=(14, 0), pady=5)
        tk.Label(tbl_hdr, text="CATEGORY", bg=C["panel2"], fg=C["muted"],
                 font=UF(7, "bold"), anchor="e", width=18).pack(side="right", padx=(0, 18), pady=5)
        tk.Label(tbl_hdr, text="PERSISTENCE", bg=C["panel2"], fg=C["muted"],
                 font=UF(7, "bold"), anchor="e", width=14).pack(side="right", padx=(0, 8), pady=5)
        divider(list_frame).pack(fill="x")

        tbl_body = tk.Frame(list_frame, bg=C["panel"])
        tbl_body.pack(fill="both", expand=True)
        scrollbar = styled_scrollbar(tbl_body, orient="vertical")
        scrollbar.pack(side="right", fill="y", padx=(0, 1), pady=1)

        tree = ttk.Treeview(
            tbl_body,
            columns=("name", "persist", "cat"),
            show="",
            height=5,
            selectmode="browse",
            style="Distro.Treeview",
            yscrollcommand=scrollbar.set,
        )
        tree.column("name", anchor="w", stretch=True, minwidth=180)
        tree.column("persist", anchor="e", stretch=False, width=scaled(115))
        tree.column("cat", anchor="e", stretch=False, width=scaled(150))
        tree.pack(side="left", fill="both", expand=True, padx=(2, 0), pady=2)
        scrollbar.config(command=tree.yview)

        even_bg = C["panel"]
        odd_bg = _blend_hex(C["panel"], C["bg"], 0.45)
        hover_bg = C["panel2"]
        tree.tag_configure("even", background=even_bg, foreground=C["text"])
        tree.tag_configure("odd", background=odd_bg, foreground=C["text"])
        tree.tag_configure("hover", background=hover_bg, foreground=C["text"])
        tree.tag_configure("even_inst", background=even_bg, foreground=C["success"])
        tree.tag_configure("odd_inst", background=odd_bg, foreground=C["success"])
        tree.tag_configure("hover_inst", background=hover_bg, foreground=C["success"])

        self._distro_tree = tree
        self._distro_hover_iid = None
        self._distro_installed_iids: Set[str] = set()
        self._rendered_installed_distros: Optional[Set[str]] = None

        def _row_base_tag(iid_str: str) -> str:
            idx = int(iid_str)
            base = "even" if idx % 2 == 0 else "odd"
            return f"{base}_inst" if iid_str in self._distro_installed_iids else base

        def _on_tree_motion(e):
            iid = tree.identify_row(e.y)
            prev = self._distro_hover_iid
            if iid == prev:
                return
            if prev and tree.exists(prev):
                tree.item(prev, tags=(_row_base_tag(prev),))
            self._distro_hover_iid = iid or None
            if iid and tree.exists(iid):
                htag = "hover_inst" if iid in self._distro_installed_iids else "hover"
                tree.item(iid, tags=(htag,))

        def _on_tree_leave(_e=None):
            prev = self._distro_hover_iid
            if prev and tree.exists(prev):
                tree.item(prev, tags=(_row_base_tag(prev),))
            self._distro_hover_iid = None

        tree.bind("<Motion>", _on_tree_motion)
        tree.bind("<Leave>", _on_tree_leave)
        tree.bind("<<TreeviewSelect>>", self.on_distro_select)
        tree.bind("<Double-Button-1>", self.on_distro_open_url)

        class _TreeListCompat:
            def curselection(_s):
                sel = tree.selection()
                return (int(sel[0]),) if sel else ()
            def selection_clear(_s, *_a):
                tree.selection_remove(tree.selection())
            def selection_set(_s, idx):
                iid = str(idx)
                if tree.exists(iid):
                    tree.selection_set(iid)
                    tree.focus(iid)
            def see(_s, idx):
                iid = str(idx)
                if tree.exists(iid):
                    tree.see(iid)
            def delete(_s, *_a):
                tree.delete(*tree.get_children())

        self.distro_listbox = _TreeListCompat()
        self._distro_items: List[dict] = []
        self.render_distro_list()

        # Elevated Rounded Distro Inspector Card
        detail_outer = RoundedCard(body, bg=C["panel"], border=C["border"],
                                   outer_bg=C["bg"], radius=scaled(10), pad=4)
        detail_outer.pack(fill="x", padx=18, pady=(0, 10))
        detail = detail_outer.body

        self.detail_swatch = tk.Frame(detail, bg=C["border"], width=4)
        self.detail_swatch.pack(side="left", fill="y", padx=(2, 0), pady=2)

        detail_body = tk.Frame(detail, bg=C["panel"])
        detail_body.pack(side="left", fill="both", expand=True)

        # ── Name row: icon + name + persistence badge ────────────────────────
        name_row = tk.Frame(detail_body, bg=C["panel"])
        name_row.pack(fill="x", padx=12, pady=(10, 0))
        self.detail_cat_icon = tk.Label(name_row, text="", bg=C["panel"], fg=C["muted"],
                                        font=UF(13))
        self.detail_cat_icon.pack(side="left", padx=(0, 6))
        self.detail_name = tk.Label(name_row, text="Select a distro above",
                                    bg=C["panel"], fg=C["text"],
                                    font=UF(11, "bold"))
        self.detail_name.pack(side="left", anchor="w")
        self.detail_persist_badge = RoundedBadge(
            name_row, text="", bg=C["success_soft"], fg=C["success"],
            border=C["success"], outer_bg=C["panel"],
            font=UF(8, "bold"), padx=8, pady=2)
        self.detail_installed_badge = RoundedBadge(
            name_row, text="\u2713 Included on drive", bg=C["success_soft"], fg=C["success"],
            border=C["success"], outer_bg=C["panel"],
            font=UF(8, "bold"), padx=8, pady=2)

        # ── Meta row: category pill + pattern + links ────────────────────────
        meta_row = tk.Frame(detail_body, bg=C["panel"])
        meta_row.pack(fill="x", padx=12, pady=(5, 0))
        self.detail_cat = RoundedBadge(
            meta_row, text="", bg=C["panel2"], fg=C["text"],
            border=C["border"], outer_bg=C["panel"],
            font=UF(8, "bold"), padx=8, pady=2)
        self.detail_pattern = tk.Label(meta_row, text="", bg=C["panel"], fg=C["muted"],
                                       font=MF(8))
        self.detail_pattern.pack(side="left")

        links_row = tk.Frame(detail_body, bg=C["panel"])
        links_row.pack(fill="x", padx=12, pady=(6, 0))
        self._detail_dl_url: str = ""
        self._detail_hp_url: str = ""
        self.detail_hp = tk.Button(
            links_row, text="", bg=C["panel"], fg=C["muted"],
            activebackground=C["panel2"], activeforeground=C["text"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            font=UF(9),
            command=self.on_open_homepage,
        )
        self.detail_hp.pack(side="left")
        self.detail_hp.bind("<Enter>", lambda _e: self.detail_hp.configure(fg=C["text"]), add="+")
        self.detail_hp.bind("<Leave>", lambda _e: self.detail_hp.configure(fg=C["muted"]), add="+")
        self.detail_link_sep = tk.Label(links_row, text="", bg=C["panel"], fg=C["muted"],
                                        font=UF(9))
        self.detail_link_sep.pack(side="left")
        self.detail_dl = tk.Button(
            links_row, text="", bg=C["panel"], fg=C["accent"],
            activebackground=C["panel2"], activeforeground=C["accent2"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            font=UF(9, "bold"),
            command=self.on_open_download,
        )
        self.detail_dl.pack(side="left")
        self.detail_dl.bind("<Enter>", lambda _e: self.detail_dl.configure(fg=C.get("accent_hi", C["accent2"])), add="+")
        self.detail_dl.bind("<Leave>", lambda _e: self.detail_dl.configure(fg=C["accent"]), add="+")

        self.detail_desc = tk.Label(detail_body, text="", bg=C["panel"], fg=C["muted"],
                                    font=UF(9), wraplength=540,
                                    justify="left", anchor="w")
        self.detail_desc.pack(fill="x", padx=12, pady=(4, 4))
        self.detail_compat = tk.Label(detail_body, text="", bg=C["panel2"], fg=C["accent"],
                                      font=UF(8, "bold"), wraplength=540, justify="left",
                                      anchor="w", padx=8, pady=3)
        self.detail_compat.pack(fill="x", padx=12, pady=(0, 10))

        self._apply_create_view(None)
        self._refresh_create_hint()

    def _build_start_card(self, parent):
        """The card shown on the Create tab in place of the distro picker until the
        selected drive is a YUMI drive."""
        P = C["panel"]
        card_outer = RoundedCard(parent, bg=P, border=C["border"],
                                 outer_bg=C["bg"], radius=scaled(12), pad=4)
        self._start_card = card_outer
        card = card_outer.body
        tk.Frame(card, bg=C["accent"], width=3).pack(side="left", fill="y", padx=(2, 0), pady=4)
        inner = tk.Frame(card, bg=P)
        inner.pack(side="left", fill="both", expand=True, padx=24, pady=(20, 22))
        badge = RoundedBadge(
            inner, text="GET STARTED", bg=C["accent_soft"],
            fg=C.get("accent_hi", C["accent"]) if THEME == "dark" else C["accent"],
            border=C.get("border_hi", C["accent"]), outer_bg=P,
            font=UF(8, "bold"), padx=9, pady=2)
        badge.pack(anchor="w")
        self._start_title = tk.Label(inner, text="", bg=P, fg=C["text"], font=UF(15, "bold"),
                                     anchor="w", justify="left")
        self._start_title.pack(anchor="w", pady=(8, 0))
        self._start_body = tk.Label(inner, text="", bg=P, fg=C["muted"], font=UF(10),
                                    anchor="w", justify="left")
        self._start_body.pack(anchor="w", fill="x", pady=(4, 14))

        steps = tk.Frame(inner, bg=P)
        steps.pack(fill="x", pady=(0, 14))
        self._start_step_widgets = []
        for n, (title, desc) in enumerate(self._START_STEPS, start=1):
            row = tk.Frame(steps, bg=C["panel2"], highlightthickness=1,
                           highlightbackground=C["border"])
            row.pack(fill="x", pady=4)
            row_in = tk.Frame(row, bg=C["panel2"])
            row_in.pack(fill="x", padx=12, pady=9)
            num = tk.Label(row_in, text=str(n), width=3, bg=C["panel"], fg=C["muted"],
                           font=UF(9, "bold"), pady=3)
            num.pack(side="left", anchor="n", padx=(0, 12))
            txt = tk.Frame(row_in, bg=C["panel2"])
            txt.pack(side="left", fill="x", expand=True)
            t = tk.Label(txt, text=title, bg=C["panel2"], fg=C["text"], font=UF(10, "bold"), anchor="w")
            t.pack(anchor="w")
            dsc = tk.Label(txt, text=desc, bg=C["panel2"], fg=C["muted"], font=UF(9), anchor="w",
                           justify="left")
            dsc.pack(anchor="w", fill="x", pady=(1, 0))
            self._start_step_widgets.append((num, t, dsc))

        notice_slot = tk.Frame(inner, bg=P)
        notice_slot.pack(fill="x")
        self._start_notice = tk.Frame(notice_slot, bg=C["warn_soft"], highlightthickness=1,
                                      highlightbackground=C["warn"])
        tk.Frame(self._start_notice, bg=C["warn"], width=3).pack(side="left", fill="y")
        self._start_notice_lbl = tk.Label(self._start_notice, text="", bg=C["warn_soft"], fg=C["text"],
                                          font=UF(9), anchor="w", justify="left")
        self._start_notice_lbl.pack(side="left", fill="x", expand=True, padx=12, pady=8)

        cta_row = tk.Frame(inner, bg=P)
        cta_row.pack(fill="x", pady=(14, 0))
        self._start_prep_btn = styled_button(
            cta_row, "Prepare Selected Drive\u2026", self.on_prepare_click, accent=True)
        self._start_prep_btn.pack(side="left")

        def _rewrap(_e=None):
            w = max(260, card.winfo_width() - 80)
            self._start_title.configure(wraplength=w)
            self._start_body.configure(wraplength=w)
            self._start_notice_lbl.configure(wraplength=w - 20)
            for _n, _t, dsc in self._start_step_widgets:
                dsc.configure(wraplength=w - 64)
        card.bind("<Configure>", _rewrap, add="+")

    def _refresh_start_card(self, d: Optional[dict]):
        if not hasattr(self, "_start_card"):
            return
        disk = drive_disk_id(d)
        w = _start_card_words(d, getattr(self, "_sys_findings", {}).get(disk),
                              getattr(self, "_disk_roots", {}).get(disk))
        self._start_title.configure(text=w["title"])
        self._start_body.configure(text=w["body"])
        # Steps: done ones get a check, the current one is highlighted.
        for n, (num, t, dsc) in enumerate(self._start_step_widgets, start=1):
            if n < w["step"]:
                num.configure(text="\u2713", bg=C["success"], fg="#062116" if THEME == "dark" else "#ffffff")
                t.configure(fg=C["muted"])
            elif n == w["step"]:
                num.configure(text=str(n), bg=C["accent"], fg="#ffffff")
                t.configure(fg=C["text"])
            else:
                num.configure(text=str(n), bg=C["panel"], fg=C["muted"])
                t.configure(fg=C["text"])
        if w["notice"]:
            self._start_notice_lbl.configure(text=w["notice"])
            if not self._start_notice.winfo_manager():
                self._start_notice.pack(fill="x", pady=(2, 0))
        else:
            self._start_notice.pack_forget()
        btn = getattr(self, "_start_prep_btn", None)
        if btn is not None:
            if w.get("can_prepare"):
                if not btn.winfo_manager():
                    btn.pack(side="left")
            else:
                btn.pack_forget()

    def _apply_create_view(self, d: Optional[dict]):
        """Distro picker for a YUMI drive; the start card for anything else."""
        if not hasattr(self, "_create_body"):
            return
        if not getattr(self, "_drives_scanned", False):
            # First drive scan still running: a quiet line, not the start card.
            self._start_card.pack_forget()
            self._create_body.pack_forget()
            if not self._create_loading.winfo_manager():
                self._create_loading.pack(anchor="w", padx=20, pady=(18, 0))
            return
        self._create_loading.pack_forget()
        prepared = bool(d and "error" not in d and d.get("prepared"))
        if prepared:
            if self._start_card.winfo_manager():
                self._start_card.pack_forget()
            if not self._create_body.winfo_manager():
                self._create_body.pack(fill="both", expand=True)
            return
        if self._create_body.winfo_manager():
            self._create_body.pack_forget()
            self._reset_distro_pick()
        self._refresh_start_card(d)
        if not self._start_card.winfo_manager():
            self._start_card.pack(fill="x", padx=16, pady=(14, 0))

    def _refresh_create_hint(self):
        """The one-line guidance above the distro list on a YUMI drive. Before a
        distro is picked it says how to start (pick from the list, or drop ISO files
        when drag and drop works); after, it points at the next step on the left."""
        lbl = getattr(self, "_create_hint", None)
        if lbl is None:
            return
        d = getattr(self, "selected_distro", None)
        dnd = bool(getattr(self, "_dnd_backend", ""))
        if d:
            name = d.get("name", "this distro")
            src = ISO_SOURCES.get(name)
            can_dl = iso_resolver is not None and iso_resolver.has_download(src)
            if d.get("cat") == "Windows-On-VHD":
                text = f"Next: browse for the {name} ISO on the left and choose the VHD size."
            elif can_dl:
                text = (f"Next: browse for the {name} ISO on the left, or let YUMI download "
                        "it for you.")
            elif (d.get("dl") or "").strip() and (d.get("dl") or "").strip().upper() != "NONE":
                text = (f"Next: browse for the {name} ISO on the left. Use the Download link "
                        "below if you don't have it yet.")
            else:
                text = f"Next: browse for the {name} ISO on the left."
        elif dnd:
            text = ("Pick one from the list below, then add its ISO on the left - or drag and "
                    "drop ISO files onto this window.")
        else:
            text = "Pick one from the list below, then add its ISO on the left."
        lbl.configure(text=text)

    def _reset_distro_pick(self):
        """Forget the distro picked on the Create tab and hide its sidebar controls
        (Browse / Download ISO, persistence, VHD size) - they need a YUMI drive."""
        self.selected_distro = None
        self.iso_path = ""
        try:
            self.distro_listbox.selection_clear(0, END)
        except Exception:
            ignored()
        for sec in ("iso_sec", "persist_sec", "vhd_sec", "install_sec"):
            w = getattr(self, sec, None)
            if w is not None:
                w.pack_forget()
        try:
            if hasattr(self, "iso_label"):
                self.iso_label.configure(text="No file selected", fg=C["muted"])
            if hasattr(self, "_iso_box_card"):
                self._iso_box_card.set_colors(border=C["border"])
            elif hasattr(self, "_iso_box"):
                self._iso_box.configure(highlightbackground=C["border"])
            self.detail_swatch.configure(bg=C["border"])
            self.detail_cat_icon.configure(text="")
            self.detail_name.configure(text="Select a distro above")
            self.detail_persist_badge.pack_forget()
            self.detail_installed_badge.pack_forget()
            self.detail_cat.pack_forget()
            self._detail_hp_url = ""
            self._detail_dl_url = ""
            for lbl in (self.detail_cat, self.detail_pattern, self.detail_desc,
                        self.detail_hp, self.detail_link_sep, self.detail_dl):
                lbl.configure(text="")
        except Exception:
            ignored()
        self._refresh_create_hint()

    def set_cat(self, cat_id: str):
        self.cat_filter.set(cat_id)
        for cid, chip in self._cat_btns.items():
            chip.set_active(cid == cat_id)
        self.render_distro_list()

    def _unlisted_drive_entries(self, d: Optional[dict] = None) -> List[dict]:
        """Synthetic catalog entries for every unlisted/unrecognized ISO, IMG,
        or VHD(x) currently on `d` (defaults to `self.selected_drive`), so
        clicking All Distros or Unlisted shows every individual unlisted image
        instead of only the single 'Try an Unlisted ISO/IMG' placeholder."""
        drv = d if d is not None else getattr(self, "selected_drive", None)
        installed = (drv or {}).get("_installed") or ()
        known_names = {(x.get("name") or "").lower() for x in DISTROS}
        seen_keys: set = set()
        out: List[dict] = []
        for item in installed:
            if not isinstance(item, dict):
                continue
            fname = (item.get("filename") or "").strip()
            cat = (item.get("category") or "").strip()
            rec = (item.get("distro") or "").strip()
            if not fname:
                continue
            matched = match_distro_for_installed(fname, category=cat, recorded_distro=rec)
            is_unlisted = (
                matched is None
                or matched.get("name") == "Try an Unlisted ISO/IMG"
                or (cat.lower() == "unlisted isos" and rec.lower() in ("", "try an unlisted iso/img"))
            )
            if not is_unlisted:
                continue
            key = (cat.lower(), fname.lower())
            if key in seen_keys:
                continue
            seen_keys.add(key)
            label = fname if fname.lower() not in known_names else f"{fname} ({cat or 'Unlisted'})"
            out.append({
                "name": label,
                "pattern": f"*{Path(fname).suffix or '.iso'}",
                "dl": "",
                "persist": "casper" if item.get("persist") else "NULL",
                "cat": "Unlisted ISOs",
                "hp": "",
                "official": "",
                "section": "Unlisted Bootable ISO/IMG files",
                "description": (
                    f"Unlisted bootable image currently on the selected drive "
                    f"({cat or 'Unlisted ISOs'}\\{fname})."
                ),
                "_unlisted_item": item,
                "_actual_cat": cat or "Unlisted ISOs",
            })
        return out

    def _installed_distro_names(self, d: Optional[dict] = None) -> set:
        """Return the set of `DISTROS[i]['name']` (plus unlisted drive entry
        names) values that match ISOs/VHDs already included on `d`."""
        drv = d if d is not None else getattr(self, "selected_drive", None)
        installed = (drv or {}).get("_installed") or ()
        names: set = set()
        for item in installed:
            if not isinstance(item, dict):
                continue
            fname = (item.get("filename") or "").strip()
            cat = (item.get("category") or "").strip()
            rec = (item.get("distro") or "").strip()
            if not fname:
                continue
            matched = match_distro_for_installed(fname, category=cat, recorded_distro=rec)
            if matched is not None:
                names.add(matched["name"])
        for u in self._unlisted_drive_entries(drv):
            names.add(u["name"])
        return names

    def _refresh_distro_ticks(self, d: Optional[dict] = None):
        """Re-render the distro list only when the set of already-included distros
        for the active drive changes, and sync the detail inspector badge."""
        if not hasattr(self, "_distro_tree"):
            return
        cur_names = self._installed_distro_names(d)
        if cur_names != getattr(self, "_rendered_installed_distros", None):
            self.render_distro_list(installed_names=cur_names)
        sel_d = getattr(self, "selected_distro", None)
        if hasattr(self, "detail_installed_badge"):
            if sel_d and sel_d.get("name") in cur_names:
                if not self.detail_installed_badge.winfo_manager():
                    self.detail_installed_badge.pack(side="right", padx=(6, 0))
            else:
                self.detail_installed_badge.pack_forget()

    def render_distro_list(self, installed_names: Optional[set] = None):
        query = self.search_var.get().lower().strip()
        if query == "search distros…":
            query = ""
        cat = self.cat_filter.get()
        unlisted_entries = self._unlisted_drive_entries()
        if installed_names is None:
            installed_names = self._installed_distro_names()
        self._rendered_installed_distros = set(installed_names)
        prev_selected = getattr(self, "selected_distro", None)
        catalog = list(DISTROS) + unlisted_entries
        self._distro_items = []
        for d in catalog:
            if cat != "all" and d.get("cat") != cat:
                continue
            if query:
                hay = (d.get("name", "") + " " + d.get("_actual_cat", "")).lower()
                if query not in hay:
                    continue
            self._distro_items.append(d)
        self._distro_hover_iid = None
        self._distro_installed_iids = set()
        tree = self._distro_tree
        tree.delete(*tree.get_children())
        restore_iid = None
        restore_obj = None
        for idx, d in enumerate(self._distro_items):
            cat_id = d.get("cat", "")
            icon = CAT_ICONS.get(cat_id, "•")
            cat_label = CATEGORIES.get(cat_id, {}).get("label", cat_id)
            has_persist = bool(d.get("persist") and d["persist"] != "NULL")
            persist_flag = (("💾 Persistence" if IS_WINDOWS else "⊙ Persistence")
                            if has_persist else "")
            included = d["name"] in installed_names
            iid = str(idx)
            if included:
                self._distro_installed_iids.add(iid)
            base_tag = "even" if idx % 2 == 0 else "odd"
            tag = f"{base_tag}_inst" if included else base_tag
            display_name = f"  {icon}   {d['name']}   \u2713" if included else f"  {icon}   {d['name']}"
            tree.insert(
                "", "end", iid=iid,
                values=(display_name, persist_flag, f"{cat_label}  "),
                tags=(tag,),
            )
            if prev_selected is d or (
                prev_selected and d.get("_unlisted_item")
                and prev_selected.get("_unlisted_item") is not None
                and prev_selected.get("name") == d.get("name")
            ):
                restore_iid = iid
                restore_obj = d
        if restore_iid is not None:
            self.selected_distro = restore_obj
            self._restoring_distro_sel = restore_obj
            tree.selection_set(restore_iid)
            tree.focus(restore_iid)
            self.after_idle(lambda: setattr(self, "_restoring_distro_sel", None))
        if hasattr(self, "_distro_count_lbl"):
            n = len(self._distro_items)
            total = len(catalog)
            txt = f"{n} distros" if n == total else f"{n} of {total}"
            self._distro_count_lbl.configure(text=txt)

    def on_distro_select(self, event=None):
        sel = self.distro_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx >= len(self._distro_items):
            return
        d = self._distro_items[idx]
        if getattr(self, "_restoring_distro_sel", None) is d:
            self._restoring_distro_sel = None
            return
        self._restoring_distro_sel = None
        self.selected_distro = d
        # Clear progress panel on new selection
        self._clear_progress()
        cat_label = CATEGORIES.get(d.get("cat", ""), {}).get("label", d.get("cat", ""))
        cat_id    = d.get("cat", "")
        cat_color = CAT_COLORS.get(cat_id, C["muted"])
        cat_icon  = CAT_ICONS.get(cat_id, "•")
        cat_fg = cat_color if THEME == "dark" else _blend_hex(cat_color, "#0f172a", 0.48)
        self.detail_swatch.configure(bg=cat_color)
        self.detail_cat_icon.configure(text=cat_icon, fg=cat_fg)
        self.detail_name.configure(text=d["name"])
        self.detail_cat.configure(text=cat_label, bg=C["panel2"], fg=cat_fg)
        if not self.detail_cat.winfo_manager():
            self.detail_cat.pack(side="left", before=self.detail_pattern, padx=(0, 10))
        self.detail_pattern.configure(text=d.get("pattern", ""))
        has_persist = bool(d.get("persist") and d["persist"] != "NULL") and cat_id != "Windows-On-VHD"
        if has_persist:
            self.detail_persist_badge.configure(text="Persistence Supported")
            if not self.detail_persist_badge.winfo_manager():
                self.detail_persist_badge.pack(side="right")
        else:
            self.detail_persist_badge.pack_forget()
        if hasattr(self, "detail_installed_badge"):
            if d.get("name") in self._installed_distro_names():
                if not self.detail_installed_badge.winfo_manager():
                    self.detail_installed_badge.pack(side="right", padx=(6, 0))
            else:
                self.detail_installed_badge.pack_forget()
        # Homepage link
        raw_hp = (d.get("hp") or "").strip()
        self._detail_hp_url = "" if raw_hp.upper() == "NONE" else raw_hp
        self.detail_hp.configure(text="↗ Homepage" if self._detail_hp_url else "")
        # Download link ("NONE" in distros.json means no official download link)
        raw_dl = (d.get("dl") or "").strip()
        self._detail_dl_url = "" if raw_dl.upper() == "NONE" else raw_dl
        # Separator dot
        both = bool(self._detail_hp_url) and bool(self._detail_dl_url)
        self.detail_link_sep.configure(text="  ·  " if both else "")
        self.detail_dl.configure(text="↓ Download" if self._detail_dl_url else "")
        # Description & compatibility summary
        self.detail_desc.configure(text=d.get("description", ""))
        persist_type = d.get("persist", "NULL")
        is_vhd_cat   = d.get("cat", "") == "Windows-On-VHD"
        boot_mode_txt = "UEFI VHD boot" if is_vhd_cat else "Legacy BIOS + UEFI GPT/MBR"
        persist_txt = (
            f"Persistence ({persist_type})"
            if (persist_type and persist_type != "NULL" and not is_vhd_cat)
            else ("VHD resizable disk" if is_vhd_cat else "Live / installer ISO")
        )
        sel_drv = getattr(self, "selected_drive", None) or {}
        fs_warn = ""
        if "FAT32" in str(sel_drv.get("fs") or "").upper():
            fs_warn = "  ·  ⚠ Selected drive is FAT32 (4 GB single-file limit)"
        if hasattr(self, "detail_compat"):
            self.detail_compat.configure(
                text=f"Compatibility: {boot_mode_txt}  ·  {persist_txt}{fs_warn}",
                fg=C["warn"] if fs_warn else C["accent"],
            )
        # Show Browse section (1)
        self.iso_sec.pack(fill="x", padx=14, pady=(8, 0))
        self._refresh_create_hint()

        # Show Download ISO button only if we have a working resolver entry
        self._current_source_entry = ISO_SOURCES.get(d["name"])
        if iso_resolver is not None and iso_resolver.has_download(self._current_source_entry):
            self.download_iso_btn.pack(fill="x", pady=(6, 0))
        else:
            self.download_iso_btn.pack_forget()

        # Show/hide Persistence section (2) - always start unchecked
        persist_type = d.get("persist", "NULL")
        is_vhd_cat   = d.get("cat", "") == "Windows-On-VHD"
        # VHD distros use their own size slider - suppress persistence section
        supports_persist = bool(persist_type and persist_type != "NULL") and not is_vhd_cat
        self._persist_type = persist_type  # "live", "casper", "vtoycow", "NULL"
        if supports_persist:
            self.persist_sec.pack(fill="x", padx=14, pady=(4, 0))
        else:
            self.persist_sec.pack_forget()
        self.persist_var.set(False)
        self._update_persist_row()

        # Show/hide VHD size section
        if is_vhd_cat:
            self.vhd_sec.pack(fill="x", padx=14, pady=(4, 0))
            self._on_vhd_slider()
        else:
            self.vhd_sec.pack_forget()

        # Hide Add button until an ISO is selected
        self.install_sec.pack_forget()

    def on_open_homepage(self, event=None):
        url = self._detail_hp_url
        if url and url.upper() != "NONE":
            _open_url(url)

    def on_open_download(self, event=None):
        url = self._detail_dl_url
        if url and url.upper() != "NONE":
            _open_url(url)

    def on_distro_open_url(self, event=None):
        url = self._detail_dl_url or self._detail_hp_url
        if url and url.upper() != "NONE":
            _open_url(url)

    def _ci_glob(self, pattern: str) -> str:
        """Expands each letter in a glob pattern into a [lL] bracket
        class, e.g. "*.iso" -> "*.[iI][sS][oO]", so the file-picker's own
        filter matches a file regardless of case (ISOFILE.ISO, isofile.iso,
        IsoFile.Iso, ...).

        Windows-only no-op: NTFS/FAT filenames are already case-
        insensitive, so a plain "*.iso" filter already matches
        "FILE.ISO" there without any help - and worse, Windows' native
        file dialog doesn't support bracket-class globs at all, so
        passing one would make the filter match nothing instead of
        helping. Linux's Tk/GTK file chooser is the one that actually
        needs this - its filter is case-sensitive by default and does
        support bracket classes."""
        if IS_WINDOWS:
            return pattern
        return "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in pattern)

    def browse_iso(self):
        # Build filetypes from selected distro's pattern if available
        if self.selected_distro and self.selected_distro.get("pattern"):
            raw = self.selected_distro["pattern"]
            patterns = " ".join(self._ci_glob(p.strip()) for p in raw.split(";") if p.strip())
            filetypes = [(f"{self.selected_distro['name']} files", patterns),
                         ("All files", "*.*")]
        else:
            patterns = " ".join(self._ci_glob(p) for p in ("*.iso", "*.img", "*.vhdx"))
            filetypes = [("ISO images", patterns), ("All files", "*.*")]
        path = filedialog.askopenfilename(
            title="Select ISO file",
            filetypes=filetypes,
        )
        if path:
            self.iso_path = path
            name = Path(path).name
            self.iso_label.configure(text=name, fg=C["text"])
            if hasattr(self, "_iso_box_card"):
                self._iso_box_card.set_colors(border=C["accent"])
            elif hasattr(self, "_iso_box"):
                self._iso_box.configure(highlightbackground=C["accent"])
            if not self.selected_distro:
                self._auto_match_distro(name)
            # Show Add to USB Drive button (3) now that an ISO is chosen
            self.install_sec.pack(fill="x", padx=14, pady=(8, 0))

    def on_download_iso_click(self):
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Select a USB drive first.")
            return
        distro = self.selected_distro
        if not distro:
            messagebox.showwarning("No distro", "Select a distro from the list.")
            return
        source_entry = getattr(self, "_current_source_entry", None) or ISO_SOURCES.get(distro["name"])
        if not iso_resolver or not iso_resolver.has_download(source_entry):
            messagebox.showwarning("No download available",
                                   f"No working download source is configured for "
                                   f"{distro['name']}. Use 'Browse for ISO…' instead.")
            return
        if not d.get("prepared"):
            messagebox.showwarning("Drive not prepared",
                                   "Prepare this drive with YUMI first (see the drive panel), "
                                   "then come back to download the ISO.")
            return

        category  = distro.get("cat", "Linux-ISOs")
        persistMb = (int(self.persist_live_var.get())
                     if getattr(self, "_persist_type", "casper") == "live"
                     else self.persist_mb_var.get()
                     ) if self.persist_var.get() else 0

        # Queue it on the shared download queue (the same one the Auto Download tab uses) instead
        # of running one blocking job, so more distros can be picked right away.
        key = self._autodl_drive_key(d)
        for it in self._autodl_queue:
            if (it.get("drive_key") == key and it["name"] == distro["name"]
                    and it["state"] in ("queued_dl", "downloading")):
                messagebox.showinfo("Already queued",
                                    f"{distro['name']} is already in the download queue for this drive.")
                return
        # Same check the Auto Download picker uses - catch it here, before a row is
        # queued and a mirror lookup is made, rather than failing in the worker.
        if distro["name"] in self._autodl_installed_distro_names():
            messagebox.showinfo("Already on the drive",
                                f"{distro['name']} is already installed on this drive.\n\n"
                                "Remove it first if you want to download it again.")
            return
        self._add_autodl_row(distro)
        item = self._autodl_queue[-1]
        if persistMb:
            item["persist_var"].set(True)
            item["persist_size_var"].set(str(persistMb))
        ahead = sum(1 for it in self._autodl_queue
                    if it is not item and it["state"] in ("queued_dl", "downloading"))
        self._autodl_log(item, "Added to the download queue" +
                         (f" ({ahead} ahead of it)." if ahead else " - starting."))
        self._autodl_kick()
        self._autodl_update_summary()
        # brief confirmation on the button itself; it stays usable so more can be queued
        try:
            self.download_iso_btn.configure(text="\u2713 Added to download queue")
            self.after(1800, lambda: self.download_iso_btn.configure(text="\u2b07 Download ISO\u2026"))
        except Exception:
            ignored()

    def _auto_match_distro(self, filename: str):
        # Same rules as the queue and drag and drop: catch-all "*.iso" patterns
        # don't count, so an ISO that isn't in the list leaves the selection alone
        # instead of jumping to "Windows 11 Installer ISO".
        d = match_distro_by_filename(filename)
        if d is None:
            return
        self.selected_distro = d
        for attempt in range(2):
            for i, item in enumerate(self._distro_items):
                if item is d:
                    self.distro_listbox.selection_clear(0, END)
                    self.distro_listbox.selection_set(i)
                    self.distro_listbox.see(i)
                    self.on_distro_select()
                    return
            if attempt == 0:
                self.set_cat("all")
                self.render_distro_list()

