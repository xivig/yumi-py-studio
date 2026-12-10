"""MultiTabMixin extracted from legacy monolithic yumi_gui.py."""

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


class MultiTabMixin:
    def _build_addqueue_panel(self):
        f = self.panels["addqueue"]
        self._drop_queue: List[dict] = []
        self._drop_running = False
        self._drop_drive_path = ""

        hdr = tk.Frame(f, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(hdr, text="Add Multiple ISO / IMG / VHD(x) Files", bg=C["bg"], fg=C["text"],
                 font=UF(13, "bold")).pack(side="left")
        styled_button(hdr, "Browse for files…", self._browse_multiple_isos,
                      accent=True, small=True, icon="folder2-open").pack(side="right")
        divider(f).pack(fill="x", padx=18, pady=(10, 0))

        outer = tk.Frame(f, bg=C["bg"])
        outer.pack(fill="both", expand=True, padx=18, pady=10)

        # ── Browse zone ────────────────────────────────────────────────────────
        zone_note = ("Browse and select any ISO / IMG / VHD(x) files you'd like to add.\n"
                     "They'll appear below and install cleanly in a queue.")
        self.drop_zone_card = RoundedCard(
            outer, bg=C["panel"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(12), padx=0, pady=0, pad=2,
        )
        self.drop_zone_card.pack(fill="x", pady=(0, 10))
        self.drop_zone = self.drop_zone_card.body
        self.drop_zone.configure(cursor="hand2")
        self._dl_strip = tk.Frame(outer, bg=C["panel"], highlightthickness=1,
                                  highlightbackground=C["border"])
        self._dl_strip_lbl = tk.Label(self._dl_strip, text="", bg=C["panel"], fg=C["text"],
                                      font=UF(9), anchor="w", justify="left", wraplength=400)
        self._dl_strip_lbl.pack(side="left", fill="x", expand=True, padx=10, pady=6)
        styled_button(self._dl_strip, "View queue", lambda: self.switch_tab("autodl"),
                      small=True).pack(side="right", padx=8, pady=4)
        folder_img = render_bs_icon("folder2-open", scaled(22), C["accent"], master=self.drop_zone)
        if folder_img:
            self.drop_zone_lbl = tk.Label(
                self.drop_zone, image=folder_img, text=f"  {zone_note}",
                compound="left",
                bg=C["panel"], fg=C["muted"], font=UF(10), pady=24, justify="center",
            )
            self.drop_zone_lbl.image = folder_img
            self._drop_zone_prefix = "  "
        else:
            icon_char = "+"
            self._drop_zone_prefix = f"{icon_char}  "
            self.drop_zone_lbl = tk.Label(
                self.drop_zone, text=f"{icon_char}  {zone_note}",
                bg=C["panel"], fg=C["muted"], font=UF(10), pady=24, justify="center",
            )
        self.drop_zone_lbl.pack(fill="x")
        for w in (self.drop_zone, self.drop_zone_lbl):
            w.bind("<Button-1>", lambda e: self._browse_multiple_isos())
            w.bind("<Enter>", lambda _e: (self.drop_zone_card.set_colors(fill=C["panel2"], border=C["accent"]),
                                          self.drop_zone_lbl.configure(bg=C["panel2"], fg=C["text"])))
            w.bind("<Leave>", lambda _e: (self.drop_zone_card.set_colors(fill=C["panel"], border=C["border"]),
                                          self.drop_zone_lbl.configure(bg=C["panel"], fg=C["muted"])))

        # ── Queue list ─────────────────────────────────────────────────────────
        list_area = tk.Frame(outer, bg=C["bg"])
        list_area.pack(fill="both", expand=True)

        self._drop_canvas = tk.Canvas(list_area, bg=C["bg"], highlightthickness=0)
        _attach_wheel_scroll(self._drop_canvas)
        drop_scroll = styled_scrollbar(list_area, command=self._drop_canvas.yview)
        drop_scroll.pack(side="right", fill="y")
        self._drop_canvas.pack(side="left", fill="both", expand=True)
        self._drop_canvas.configure(yscrollcommand=drop_scroll.set)
        self.drop_rows_inner = tk.Frame(self._drop_canvas, bg=C["bg"])
        drop_window_id = self._drop_canvas.create_window(
            (0, 0), window=self.drop_rows_inner, anchor="nw")
        self.drop_rows_inner.bind(
            "<Configure>",
            lambda e: self._drop_canvas.configure(scrollregion=self._drop_canvas.bbox("all")),
        )
        self._drop_canvas.bind(
            "<Configure>",
            lambda e: self._drop_canvas.itemconfig(drop_window_id, width=e.width))

        self.drop_empty_lbl = tk.Label(
            self.drop_rows_inner, text="No files queued yet. Click above or 'Browse for files…' to begin.",
            bg=C["bg"], fg=C["muted"], font=UF(10),
        )
        self.drop_empty_lbl.pack(pady=24)

        # ── Bottom action bar ──────────────────────────────────────────────────
        bottom = tk.Frame(outer, bg=C["bg"])
        bottom.pack(fill="x", pady=(10, 0))
        self.drop_add_all_btn = styled_button(
            bottom, "Add All to Drive", self._process_drop_queue, accent=True,
        )
        self.drop_add_all_btn.pack(side="left")
        styled_button(bottom, "Clear Queue", self._clear_drop_queue,
                      small=True).pack(side="left", padx=(8, 0))

        dconc = tk.Frame(bottom, bg=C["bg"])
        dconc.pack(side="right")
        dconc_lbl = tk.Label(dconc, text="Concurrent operations:", bg=C["bg"], fg=C["muted"],
                             font=UF(9))
        dconc_lbl.pack(side="left")
        self.drop_concurrency_var = tk.StringVar(
            value=self._saved_concurrency("drop_concurrency"))
        dconc_combo = ttk.Combobox(dconc, textvariable=self.drop_concurrency_var,
                                   values=["1", "2", "3", "4"], width=3, state="readonly")
        dconc_combo.pack(side="left", padx=(6, 0))
        dconc_combo.bind("<<ComboboxSelected>>", lambda e: self._on_drop_concurrency_changed())
        dconc_tip = ("How many queued files are copied to the drive at the same time. "
                     "Every file is written to this one USB drive, so on a slower drive "
                     "a high number can make each copy slower - try 1 if the progress "
                     "bars crawl. Changing it while the queue is running takes effect "
                     "right away.")
        add_tooltip(dconc_lbl, dconc_tip)
        add_tooltip(dconc_combo, dconc_tip)

    @staticmethod
    def _saved_concurrency(key: str) -> str:
        """Remembered 'how many at once' choice ("1".."4"), default "2"."""
        try:
            n = int(load_settings().get(key, 2))
        except (TypeError, ValueError):
            n = 2
        return str(n if n in (1, 2, 3, 4) else 2)

    def _drop_max_conc(self) -> int:
        try:
            n = int(self.drop_concurrency_var.get())
        except (ValueError, AttributeError):
            return 2
        return n if n in (1, 2, 3, 4) else 2

    def _on_drop_concurrency_changed(self):
        save_settings(drop_concurrency=self._drop_max_conc())
        self._drop_pump()               # raised mid-run -> start more right away

    def _enable_drag_and_drop(self, attempt: int = 1):
        if dragdrop is None:
            return
        self._dnd_backend = dragdrop.install(self, self._on_files_dropped,
                                             on_hover=self._on_drag_hover)
        if not self._dnd_backend:
            # On Windows the frame window may not exist yet this early - try again.
            if IS_WINDOWS and attempt < 5:
                self.after(600, lambda: self._enable_drag_and_drop(attempt + 1))
            return
        try:
            self._create_drop_pill.pack(side="right", padx=(8, 0), anchor="n",
                                        before=self._create_drop_anchor)
            self._refresh_create_hint()
            self.drop_zone_lbl.configure(
                text=getattr(self, "_drop_zone_prefix", "") +
                "Drop ISO/IMG/VHD(x) files here, or click to browse.\n"
                "They'll appear below and run in a queue.")
        except Exception:
            ignored()

    def _drop_targets(self) -> list:
        return [w for w in (getattr(self, "_create_drop_pill", None),
                            getattr(self, "drop_zone", None)) if w is not None]

    def _drop_target_at(self, x, y):
        for w in self._drop_targets():
            try:
                if not w.winfo_ismapped():
                    continue
                wx, wy = w.winfo_rootx(), w.winfo_rooty()
                if wx <= x < wx + w.winfo_width() and wy <= y < wy + w.winfo_height():
                    return w
            except Exception:
                continue
        return None

    def _tab_drop_target(self):
        """The target that stands for "this tab" when a drop lands anywhere on it."""
        tab = getattr(self, "current_tab", "")
        if tab == "create":
            return getattr(self, "_create_drop_pill", None)
        if tab == "addqueue":
            return getattr(self, "drop_zone", None)
        return None

    def _on_drag_hover(self, x=None, y=None):
        """Files are being dragged over the window (Linux reports this; Windows'
        drop message for an elevated window has no hover): light up the target
        that would take them - the one under the pointer, else this tab's."""
        target = None
        if x is not None:
            target = self._drop_target_at(x, y) or self._tab_drop_target()
        # The file manager reports the pointer many times a second while dragging:
        # repaint only when the lit target changes.
        if target is getattr(self, "_dnd_lit", None) and x is not None:
            return
        self._dnd_lit = target
        for w in self._drop_targets():
            _drop_light(w, w is target)

    def _pick_and_add_files(self):
        """Clicking the Create tab's drop pill: pick files, then the same as dropping them."""
        paths = filedialog.askopenfilenames(
            title="Select ISO/IMG/VHD(x) files",
            filetypes=[("Bootable images", "*.iso *.img *.vhd *.vhdx"), ("All files", "*.*")])
        if paths:
            self._on_files_dropped(list(paths) if not isinstance(paths, str) else [paths])

    def _on_files_dropped(self, paths, x_root=None, y_root=None):
        """Files dropped on the window (or picked with the Create tab's drop pill).

        Add Multiple tab: queued; "Add All to Drive" starts them, as with Browse.
        Create tab: queued and started right away on the selected (YUMI) drive -
        but only when every file was recognised. If any wasn't, nothing starts:
        Add Multiple opens so the rows can be checked (an unrecognised file goes
        in Linux-ISOs). Either way the message says what each file was detected as."""
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except Exception:
            ignored()
        self._on_drag_hover()          # clear any hover highlight
        tab = getattr(self, "current_tab", "")
        files, other = dragdrop.split_dropped(paths) if dragdrop else (list(paths), [])
        if tab not in ("create", "addqueue"):
            self._show_toast("Drop ISO files on the Create tab or the Add Multiple tab.")
            return
        if not files:
            messagebox.showinfo(
                "YUMI",
                "Only .iso, .img, .vhd and .vhdx files can be added. Folders and other "
                "files are skipped.")
            return
        d = self.selected_drive
        if not d or "error" in d:
            messagebox.showwarning("YUMI", "Please select a USB drive first.")
            return
        if not d.get("prepared"):
            messagebox.showinfo(
                "YUMI",
                "This drive isn't set up for YUMI, so files can't be added to it yet. "
                "Prepare it first, or choose a different drive.")
            return
        target = (self._drop_target_at(x_root, y_root) if x_root is not None else None) \
            or self._tab_drop_target()
        if target is not None:
            _drop_flash(target)
        new_items: list = []
        try:
            added = self._queue_files(files, collect=new_items)
        except Exception as exc:
            messagebox.showerror("YUMI", f"Could not queue the dropped files: {exc}")
            return
        if not added:
            return
        skipped = f" {len(other)} other item(s) skipped." if other else ""
        unknown = [it for it in new_items if not it.get("distro")]
        known = [it for it in new_items if it.get("distro")]

        def detected(items, limit=3):
            parts = [f"{it['distro']['name']} \u2192 "
                     f"{CATEGORIES.get(it['category'], {}).get('label', it['category'])}"
                     for it in items[:limit]]
            more = f", +{len(items) - limit} more" if len(items) > limit else ""
            return ", ".join(parts) + more

        linux_lbl = CATEGORIES.get("Linux-ISOs", {}).get("label", "Linux-ISOs")
        not_recognised = (f" {len(unknown)} not recognised (will go in {linux_lbl})."
                          if unknown else "")
        if tab == "addqueue":
            self._show_toast(
                (f"Queued: {detected(known)}." if known else f"Queued {added} file(s).")
                + not_recognised + skipped)
            return
        if unknown:
            self.switch_tab("addqueue")
            self._show_toast(
                f"{len(unknown)} file(s) weren't recognised and will go in {linux_lbl}. "
                f"Check the list, then press Add All to Drive. Nothing has started yet."
                f"{skipped}", kind="warn")
            return
        # Every file recognised: start just these, on this drive, one queue run.
        for it in new_items:
            it["go"] = True
            self._bind_item_to_drive(it, d)
        self._drop_running = True
        waiting = self._exclusive_job_running()
        self._drop_pump()
        if waiting:
            self._show_toast(f"Queued: {detected(known)}. They start when the current "
                             f"job finishes.{skipped}")
        else:
            self._show_toast(f"Adding {detected(known)}.{skipped} Open Add Multiple to "
                             "see or stop them.")

    def _browse_multiple_isos(self):
        paths = filedialog.askopenfilenames(
            title="Select ISO/IMG/VHD(x) files",
            filetypes=[("Bootable images", "*.iso *.img *.vhd *.vhdx"), ("All files", "*.*")],
        )
        if paths:
            self._queue_files(paths)

    def _drop_already_on_drive(self, path: Path) -> bool:
        """True if this exact filename is already in its category folder on the
        selected drive. Just a convenience pre-check - run_install() still guards
        the destination when the job actually starts."""
        d = self.selected_drive
        if not d:
            return False
        try:
            drive = drive_root(d.get("path", d.get("device", "")))
            if not drive:
                return False
            distro = match_distro_by_filename(path.name)
            category = distro.get("cat", "Linux-ISOs") if distro else "Linux-ISOs"
            return (yumi_root(drive) / category / path.name).exists()
        except Exception:
            return False

    def _queue_files(self, paths, collect: Optional[list] = None) -> int:
        """Queue files on Add Multiple for the selected drive. Returns how many
        rows were added; the new row items are appended to `collect` if given."""
        valid_ext = {".iso", ".img", ".vhd", ".vhdx"}
        added, skipped = 0, 0
        on_drive: List[str] = []
        for raw in paths:
            path = Path(raw)
            if not path.is_file() or path.suffix.lower() not in valid_ext:
                skipped += 1
                continue
            _k = self._autodl_drive_key(self.selected_drive)
            if any(item["path"] == str(path) and item.get("drive_key") == _k
                   for item in self._drop_queue):
                continue
            if self._drop_already_on_drive(path):
                on_drive.append(path.name)
                continue
            item = self._add_drop_row(path)
            if collect is not None:
                collect.append(item)
            added += 1
        if added and self.drop_empty_lbl.winfo_manager():
            self.drop_empty_lbl.pack_forget()
        if added and self._drop_running:
            # files added while this drive's run is going join that run
            _k = self._autodl_drive_key(self.selected_drive)
            if self._drop_drive_active(_k):
                for it in self._drop_queue:
                    if it.get("drive_key") == _k and it["state"] == "queued":
                        it["go"] = True
                        self._bind_item_to_drive(it, self.selected_drive)
            self._drop_pump()
        if skipped or on_drive:
            lines = []
            if skipped:
                lines.append(f"{skipped} selected item(s) weren't .iso/.img/.vhd/.vhdx files and were skipped.")
            if on_drive:
                shown = "\n".join(f"  \u2022 {n}" for n in on_drive[:10])
                more = f"\n  ...and {len(on_drive) - 10} more" if len(on_drive) > 10 else ""
                lines.append(f"Already on the drive (remove first to re-add):\n{shown}{more}")
            messagebox.showwarning("Some files skipped", "\n\n".join(lines))
        return added

    def _add_drop_row(self, path: Path):
        distro       = match_distro_by_filename(path.name)
        category     = distro.get("cat", "Linux-ISOs") if distro else "Linux-ISOs"
        persist_type = distro.get("persist", "NULL") if distro else "NULL"
        is_vhd       = category == "Windows-On-VHD"
        supports_persist = bool(persist_type and persist_type != "NULL") and not is_vhd

        item = {
            "path": str(path), "name": path.name, "distro": distro,
            "category": category, "persist_type": persist_type,
            "persist_var": tk.BooleanVar(value=False),
            "persist_size_var": tk.StringVar(
                value="16384" if persist_type == "live" else "4096"),
            "state": "queued",
            # Each Add Multiple file belongs to the drive that was selected when it was added
            "drive_key": self._autodl_drive_key(self.selected_drive),
            "drive_path": (self.selected_drive or {}).get("path", (self.selected_drive or {}).get("device", "")),
            "volume_id": (self.selected_drive or {}).get("vol_id"),
            "go": False,                      # set by "Add All to Drive" for that drive
        }

        row = tk.Frame(self.drop_rows_inner, bg=C["panel"],
                       highlightthickness=1, highlightbackground=C["border"])
        row.pack(fill="x", pady=3, padx=2)
        cat_c = CAT_COLORS.get(category, C["accent"])
        tk.Frame(row, bg=cat_c, width=4).pack(side="left", fill="y")
        row_body = tk.Frame(row, bg=C["panel"])
        row_body.pack(side="left", fill="both", expand=True, pady=7)

        top = tk.Frame(row_body, bg=C["panel"])
        top.pack(fill="x", padx=10)
        icon = CAT_ICONS.get(category, "•")
        tk.Label(top, text=f"{icon}  {path.name}", bg=C["panel"], fg=C["text"],
                 font=UF(10, "bold"), anchor="w").pack(side="left", fill="x", expand=True)
        remove_btn = styled_button(top, "✕", command=lambda: self._remove_drop_row(item),
                                   small=True, danger=True)
        remove_btn.pack(side="right")
        item["remove_btn"] = remove_btn

        cat_row = tk.Frame(row_body, bg=C["panel"])
        cat_row.pack(fill="x", padx=10, pady=(2, 0))
        cat_label = CATEGORIES.get(category, {}).get("label", category)
        match_txt = distro["name"] if distro else "Not recognized - will use Linux-ISOs"
        tk.Label(cat_row, text=f"{cat_label}  ·  {match_txt}", bg=C["panel"], fg=C["muted"],
                 font=UF(9), anchor="w").pack(side="left", fill="x", expand=True)

        if supports_persist:
            opts = tk.Frame(cat_row, bg=C["panel"])
            opts.pack(side="right")
            persist_chk2 = tk.Checkbutton(opts, text="Persistence", variable=item["persist_var"],
                          bg=C["panel"], fg=C["text"], activebackground=C["panel"],
                          activeforeground=C["text"],
                          selectcolor=C["panel2"], font=UF(9), bd=0,
                          highlightthickness=0, cursor="hand2")
            persist_chk2.pack(side="left")
            add_tooltip(persist_chk2,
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
        status_lbl = tk.Label(row_body, text="Queued", bg=C["panel"], fg=C["muted"], font=UF(8))
        status_lbl.pack(anchor="w", padx=10, pady=(3, 0))

        item.update({"row": row, "bar_fg": bar_fg, "status_lbl": status_lbl})
        self._drop_queue.append(item)
        return item

    def _update_prep_note(self, d: Optional[dict]):
        """Create tab for drive d: the distro picker or the start card (see
        _apply_create_view), plus a short note once a drive that wasn't a YUMI drive
        earlier this session has just been prepared."""
        try:
            self._apply_create_view(d)
        except Exception:
            ignored()
        note = getattr(self, "_prep_note", None)
        if note is None:
            return
        key = self._autodl_drive_key(d)
        after_id = getattr(self, "_prep_note_after", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except Exception:
                ignored()
            self._prep_note_after = None
        if not d or "error" in d or not key:
            note.pack_forget()
            return
        if not d.get("prepared"):
            note.pack_forget()
            if not d.get("protected"):
                self._prep_note_seen_unprepared.add(key)
            return
        if key in self._prep_note_seen_unprepared:
            # It was not a YUMI drive earlier this session and now is: say what appeared.
            self._prep_note_seen_unprepared.discard(key)
            self._prep_note_lbl.configure(
                text="\u2713  Drive is ready. Add distros below. Add Multiple, Auto Download, "
                     "Installed and LAN Share are now available too.")
            self.after_idle(self._prep_note_rewrap)
            if not note.winfo_manager():
                note.pack(fill="x", padx=16, pady=(10, 0), before=self._create_strip_anchor)
            self._prep_note_after = self.after(9000, note.pack_forget)
        else:
            note.pack_forget()

    def _drop_drive_active(self, key: str) -> bool:
        """True while a run is going for this drive (a started item is queued/running)."""
        return any(it.get("drive_key") == key and it.get("go")
                   and it["state"] in ("queued", "running") for it in self._drop_queue)

    def _drop_refresh_visibility(self):
        """Show only the Add Multiple rows that belong to the selected drive (rows for
        other drives are just unpacked; their copies keep running)."""
        if not hasattr(self, "_drop_queue") or not hasattr(self, "drop_add_all_btn"):
            return
        key = self._autodl_drive_key(self.selected_drive)
        for it in self._drop_queue:
            if it.get("drive_key") == key:
                it["row"].pack(fill="x", pady=2, padx=2)
            else:
                it["row"].pack_forget()
        mine = [it for it in self._drop_queue if it.get("drive_key") == key]
        if mine and self.drop_empty_lbl.winfo_manager():
            self.drop_empty_lbl.pack_forget()
        self._update_drop_empty_hint()
        self.drop_add_all_btn.configure(
            state="disabled" if self._drop_drive_active(key) else "normal")

    def _remove_drop_row(self, item: dict):
        if item.get("state") == "running":
            return  # don't yank a row out from under an in-progress copy
        item["row"].destroy()
        self._drop_queue.remove(item)
        self._update_drop_empty_hint()

    def _clear_drop_queue(self):
        key = self._autodl_drive_key(self.selected_drive)
        mine = [it for it in self._drop_queue if it.get("drive_key") == key]
        if any(item.get("state") == "running" for item in mine):
            messagebox.showwarning("Busy", "Wait for the current copies to finish first.")
            return
        for item in mine:
            item["row"].destroy()
            self._drop_queue.remove(item)
        self._update_drop_empty_hint()

    def _update_drop_empty_hint(self):
        key = self._autodl_drive_key(self.selected_drive)
        if (not any(it.get("drive_key") == key for it in self._drop_queue)
                and not self.drop_empty_lbl.winfo_manager()):
            self.drop_empty_lbl.pack(pady=20)

    def _process_drop_queue(self):
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Please select a drive first.")
            return
        if self._exclusive_job_running():
            self._refuse_if_busy(False)
            return
        key = self._autodl_drive_key(d)
        pending = [it for it in self._drop_queue
                   if it["state"] == "queued" and it.get("drive_key") == key]
        if not pending:
            messagebox.showinfo("Add Multiple", "Nothing queued to add.")
            return
        self.drop_add_all_btn.configure(state="disabled")
        # Each file goes to the drive it was queued for, even if another drive is
        # selected while it runs (and files queued mid-run join the run).
        for it in pending:
            it["go"] = True
            self._bind_item_to_drive(it, d)
        self._drop_running = True
        self._drop_pump()

    def _drop_pump(self):
        """Keeps up to 'Concurrent operations' copies running at once: starts
        queued files until the limit is reached and ends the run when nothing
        is running and nothing more can start. Safe to call repeatedly (a copy
        ended, files were queued mid-run, or the setting changed).

        Why this is safe to run in parallel: each copy has its own worker
        thread and progress queue, the shared Installed.txt / ventoy.json /
        persistence updates take _ENTRY_LOCK, and drive remounts are
        serialized per drive. One file never starts while another with the
        same category+name is running - they would write the same destination
        file; the later one then fails with "already on the drive" as it
        always has when run alone."""
        if not self._drop_running:
            return
        running = [it for it in self._drop_queue if it["state"] == "running"]
        if self._exclusive_job_running():
            # A whole-drive job (Prepare, Wipe, restore, ...) is running: start nothing new.
            # _poll_job calls this again when that job ends.
            self._drop_refresh_visibility()
            return
        limit = self._drop_max_conc()
        while len(running) < limit:
            busy = {(it["category"], it["name"]) for it in running}
            nxt = next((it for it in self._drop_queue
                        if it["state"] == "queued" and it.get("go")
                        and (it["category"], it["name"]) not in busy), None)
            if nxt is None:
                break
            self._start_drop_item(nxt)
            running.append(nxt)
        if not running:
            self._drop_running = False
            self._refresh_drives_and_status()
        self._drop_refresh_visibility()

    def _start_drop_item(self, item: dict):
        item["state"] = "running"
        item["remove_btn"].configure(state="disabled")
        item["status_lbl"].configure(text="Starting…", fg=C["muted"])

        distro = item["distro"]
        body = {
            "drive":      item.get("drive_path") or self._drop_drive_path,
            "isoName":    item["name"],
            "category":   item["category"],
            "distroName": distro["name"] if distro else Path(item["name"]).stem,
            "isoPath":    item["path"],
            "persistMb":  int(item["persist_size_var"].get())
                          if item["persist_var"].get() else 0,
            "volumeId":   item.get("volume_id"),
        }

        job_q: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: self._run_install_job(body, job_q),
                         daemon=True).start()
        self._poll_drop_item(item, job_q)

    def _run_install_job(self, body: dict, job_q: "queue.Queue"):
        """Runs on a worker thread - must not touch Tk."""
        try:
            run_install(body, job_q)
        except Exception as exc:
            job_q.put({"type": "error", "text": f"Unexpected error: {exc}"})
            job_q.put({"type": "done", "rc": 1})

    def _poll_drop_item(self, item: dict, job_q: "queue.Queue"):
        try:
            while True:
                msg = job_q.get_nowait()
                t = msg.get("type")
                if t == "progress":
                    pct = max(0, min(100, msg.get("pct", 0)))
                    item["bar_fg"].place(relwidth=pct / 100)
                    item["status_lbl"].configure(text=msg.get("label", f"{pct}%"), fg=C["muted"])
                elif t == "error":
                    item["last_error"] = msg.get("text", "").strip()
                    item["status_lbl"].configure(text=msg.get("text", "Error"), fg=C["danger"])
                elif t == "done":
                    ok = msg.get("rc", 1) == 0
                    item["state"] = "done" if ok else "error"
                    item["bar_fg"].configure(bg=C["success"] if ok else C["danger"])
                    if ok:
                        item["bar_fg"].place(relwidth=1.0)
                    fail_text = item.get("last_error") or "Failed (no error message reported)"
                    item["status_lbl"].configure(
                        text="Done" if ok else fail_text,
                        fg=C["success"] if ok else C["danger"],
                    )
                    item["remove_btn"].configure(state="normal")
                    self.after(300, self._drop_pump)
                    return
        except queue.Empty:
            pass
        self.after(100, lambda: self._poll_drop_item(item, job_q))

