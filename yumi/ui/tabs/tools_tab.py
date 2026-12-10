"""ToolsTabMixin extracted from legacy monolithic yumi_gui.py."""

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


class ToolsTabMixin:
    def _build_osimage_panel(self):
        """OS Image tab: everything about a PendriveLinux OS image living on
        the Ventoy drive - installing it into the partition after Ventoy's,
        and choosing whether its menu or the YUMI menu opens first at boot."""
        f = self.panels["osimage"]

        hdr = tk.Frame(f, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(hdr, text="OS Image", bg=C["bg"], fg=C["text"],
                 font=UF(13, "bold")).pack(side="left")
        divider(f).pack(fill="x", padx=18, pady=(10, 0))

        _scroll_outer, canvas, inner, _sync_scroll = _make_scrollable_container(f, bg=C["bg"])

        note_banner = bs_alert(
            inner,
            title="Reserved space required",
            text="Uses the drive selected in the sidebar. The drive must be prepared with YUMI first, "
                 "with 'Reserve space (GB)' set to what the OS needs (the image's size plus about 20%).",
            kind="info",
            outer_bg=C["bg"],
        )
        note_banner.pack(fill="x", padx=18, pady=(10, 6))

        outer = tk.Frame(inner, bg=C["bg"])
        outer.pack(fill="both", expand=True, padx=18, pady=(4, 12))

        inst_outer = RoundedCard(outer, bg=C["panel"], border=C["border"],
                                 outer_bg=C["bg"], radius=scaled(10), pad=4)
        inst_outer.pack(fill="x", pady=(0, 10))
        inst_box = inst_outer.body
        tk.Label(inst_box, text="Installed on the selected drive", bg=C["panel"], fg=C["text"],
                 font=UF(10, "bold")).pack(anchor="w", padx=14, pady=(10, 2))
        self._osimg_installed_lbl = tk.Label(inst_box, text="", bg=C["panel"], fg=C["text"], font=UF(9),
                                             wraplength=540, justify="left", anchor="w")
        self._osimg_installed_lbl.pack(anchor="w", padx=14, fill="x")
        self._osimg_installed_note = tk.Label(inst_box, text="", bg=C["panel"], fg=C["muted"], font=UF(9),
                                              wraplength=540, justify="left", anchor="w")
        self._osimg_installed_note.pack(anchor="w", padx=14, pady=(2, 10), fill="x")
        self._osimg_check_id = 0

        osimg_outer = RoundedCard(outer, bg=C["panel"], border=C["border"],
                                  outer_bg=C["bg"], radius=scaled(10), pad=4)
        osimg_outer.pack(fill="x", pady=(0, 10))
        osimg_box = osimg_outer.body
        tk.Label(osimg_box, text="Install OS image (PendriveLinux) \u2192 YUMI drive", bg=C["panel"],
                 fg=C["text"], font=UF(10, "bold")).pack(anchor="w", padx=14, pady=(10, 2))
        osimg_text = ("Copies the system out of a PendriveLinux .img (or .img.zst/.xz/.gz) into a partition "
                      "after YUMI's partitions - in the space left by 'Reserve space (GB)' - and adds it to the YUMI "
                      "menu (press F6). YUMI keeps the boot code; your ISOs and files are not touched, "
                      "only that last partition is created or replaced. Adds an APPND file that protects "
                      "the drive from being erased.")
        if IS_WINDOWS:
            osimg_text += ("\n\nOn Windows the OS partition is copied byte for byte (needs Administrator), so the "
                           "image must include the plx-ventoy-firstboot unit (see OS-side/README.txt): Windows "
                           "can't edit files inside the system, so the system adapts itself at boot.")
        tk.Label(osimg_box, text=osimg_text,
                 bg=C["panel"], fg=C["muted"], font=UF(9), wraplength=540, justify="left",
                 anchor="w").pack(anchor="w", padx=14, fill="x")
        osimg_btn_row = tk.Frame(osimg_box, bg=C["panel"])
        osimg_btn_row.pack(anchor="w", fill="x", padx=14, pady=(10, 12))
        self._lockable(styled_button(osimg_btn_row, "Install OS Image to Selected Drive\u2026",
                                     self.on_install_os_image_click, accent=True, icon="hdd-stack")).pack(side="left")
        tk.Label(osimg_btn_row, text="Don't have the image?", bg=C["panel"], fg=C["muted"],
                 font=UF(9)).pack(side="left", padx=(14, 0))
        get_os = styled_button(
            osimg_btn_row, "Download PendriveLinux OS",
            lambda: _open_url(PENDRIVELINUX_OS_URL),
            ghost=True, small=True, icon="download",
        )
        get_os.pack(side="left", padx=(8, 0))
        add_tooltip(get_os, "Opens pendrivelinux.com/os. Download pendrivelinux-os.img.xz and "
                            "pick it here as it is - no need to unpack it.")

        boot_outer = RoundedCard(outer, bg=C["panel"], border=C["border"],
                                 outer_bg=C["bg"], radius=scaled(10), pad=4)
        boot_outer.pack(fill="x", pady=(0, 10))
        boot_box = boot_outer.body
        tk.Label(boot_box, text="At boot, open first: YUMI menu or OS menu", bg=C["panel"], fg=C["text"],
                 font=UF(10, "bold")).pack(anchor="w", padx=14, pady=(10, 2))
        tk.Label(boot_box,
                 text="For a drive with an installed OS (see above). 'OS menu first' opens the OS entries at "
                      "boot and starts the first one after the countdown - press Esc during the countdown "
                      "for the YUMI menu (any key, or Esc when this build has no boot stub). 'YUMI menu first' is the "
                      "normal behavior: the OS is listed in the YUMI menu and in the F6 menu. Uses the "
                      "menu's own settings in ventoy.json.",
                 bg=C["panel"], fg=C["muted"], font=UF(9), wraplength=540, justify="left",
                 anchor="w").pack(anchor="w", padx=14, fill="x")
        self._boot_first_var = tk.StringVar(value="yumi")
        self._boot_timeout_var = tk.StringVar(value="5")
        row = tk.Frame(boot_box, bg=C["panel"])
        row.pack(fill="x", padx=14, pady=(8, 0))
        for label_, val in (("YUMI menu first", "yumi"), ("OS menu first, with a countdown of", "os")):
            tk.Radiobutton(row, text=label_, variable=self._boot_first_var, value=val, bg=C["panel"],
                           fg=C["text"], activebackground=C["panel"], selectcolor=C["panel2"],
                           font=UF(9), bd=0, highlightthickness=0, cursor="hand2").pack(side="left", padx=(0, 6))
            if val == "os":
                tk.Spinbox(row, from_=2, to=60, width=3, textvariable=self._boot_timeout_var, font=UF(9),
                           bg=C["entry_bg"], fg=C["text"], buttonbackground=C["panel2"],
                           insertbackground=C["text"], relief="flat",
                           highlightthickness=1, highlightbackground=C["border"]).pack(side="left", padx=(2, 4))
                tk.Label(row, text="seconds", bg=C["panel"], fg=C["muted"], font=UF(9)).pack(side="left")
        self._boot_first_status = tk.Label(boot_box, text="", bg=C["panel"], fg=C["muted"], font=UF(9),
                                           wraplength=540, justify="left", anchor="w")
        self._boot_first_status.pack(anchor="w", padx=14, pady=(6, 0), fill="x")
        brow = tk.Frame(boot_box, bg=C["panel"])
        brow.pack(anchor="w", padx=14, pady=(8, 12))
        self._lockable(styled_button(brow, "Apply to Selected Drive", self.on_boot_first_apply, accent=True, icon="check-circle")).pack(side="left")
        styled_button(brow, "Read from Drive", self._boot_toggle_refresh, icon="arrow-repeat").pack(side="left", padx=(8, 0))

    def _build_backup_panel(self):
        f = self.panels["backup"]

        hdr = tk.Frame(f, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(hdr, text="Drive Tools", bg=C["bg"], fg=C["text"],
                 font=UF(13, "bold")).pack(side="left")
        divider(f).pack(fill="x", padx=18, pady=(10, 0))

        _scroll_outer, canvas, inner, _sync_scroll = _make_scrollable_container(f, bg=C["bg"])

        self.verify_backup_var = BooleanVar(value=bool(_SETTINGS.get("verify_default", True)))
        self.fast_backup_var   = BooleanVar(value=True)
        self.verify_write_var  = BooleanVar(value=True)
        self.verify_clone_var  = BooleanVar(value=bool(_SETTINGS.get("verify_default", True)))
        self.fast_clone_var    = BooleanVar(value=True)
        self.new_disk_id_var   = BooleanVar(value=False)
        self.tools_dry_run_var = BooleanVar(value=False)
        self._dt_backup_size_var = tk.StringVar(value="")

        # ── Target drive banner ────────────────────────────────────────────────
        banner_outer = RoundedCard(inner, bg=C["panel"], border=C["border"],
                                   outer_bg=C["bg"], radius=scaled(10), pad=4)
        banner_outer.pack(fill="x", padx=18, pady=(12, 6))
        banner = banner_outer.body
        tk.Frame(banner, bg=C["accent"], width=4).pack(side="left", fill="y", padx=(2, 0), pady=2)
        banner_body = tk.Frame(banner, bg=C["panel"])
        banner_body.pack(side="left", fill="both", expand=True)
        tk.Label(banner_body, text="TARGET DRIVE", bg=C["panel"], fg=C["accent"],
                 font=UF(8, "bold")).pack(anchor="w", padx=12, pady=(8, 0))
        self._dt_drive_lbl = tk.Label(banner_body, text="No drive selected", bg=C["panel"],
                                      fg=C["text"], font=UF(11, "bold"), anchor="w",
                                      justify="left", wraplength=520)
        self._dt_drive_lbl.pack(anchor="w", fill="x", padx=12)
        self._dt_drive_sub = tk.Label(banner_body, text="Choose a drive from the list on the left.",
                                      bg=C["panel"], fg=C["muted"], font=UF(9), anchor="w",
                                      justify="left", wraplength=520)
        self._dt_drive_sub.pack(anchor="w", fill="x", padx=12, pady=(0, 8))

        outer = tk.Frame(inner, bg=C["bg"])
        outer.pack(fill="both", expand=True, padx=18, pady=(4, 12))

        # ── Quick-Action Hub (O&O DiskImage-style tiles) + Dry-Run bar ────────
        hub_outer = RoundedCard(outer, bg=C["panel"], border=C["border"],
                                outer_bg=C["bg"], radius=scaled(10), pad=4)
        hub_outer.pack(fill="x", pady=(0, 10))
        hub = hub_outer.body
        hub_top = tk.Frame(hub, bg=C["panel"])
        hub_top.pack(fill="x", padx=14, pady=(10, 6))
        tk.Label(hub_top, text="Quick Operations", bg=C["panel"], fg=C["text"],
                 font=UF(10, "bold")).pack(side="left")
        dry_cb = tk.Checkbutton(
            hub_top, text="Dry Run Preview (validate plan only, zero disk writes)",
            variable=self.tools_dry_run_var, bg=C["panel"], fg=C["accent"],
            activebackground=C["panel"], activeforeground=C["accent"],
            selectcolor=C["panel2"], font=UF(8, "bold"), bd=0, highlightthickness=0,
            cursor="hand2",
        )
        dry_cb.pack(side="right")
        add_tooltip(dry_cb, "When enabled, Backup, Restore/Flash, Clone, and Wipe run full "
                            "capacity & safety validation and log the plan without modifying any disk.")

        tile_grid = tk.Frame(hub, bg=C["panel"])
        tile_grid.pack(fill="x", padx=12, pady=(0, 12))
        tile_grid.columnconfigure(0, weight=1, uniform="hubtile")
        tile_grid.columnconfigure(1, weight=1, uniform="hubtile")

        def make_tile(r: int, c: int, title: str, sub: str, badge: str, tone: str, cmd,
                      btn_text: Optional[str] = None, icon: Optional[str] = None):
            tf_outer = RoundedCard(tile_grid, bg=C["panel2"], border=C["border"],
                                   outer_bg=C["panel"], radius=scaled(9), pad=4, cursor="hand2")
            tf_outer.grid(row=r, column=c, sticky="nsew", padx=4, pady=4)
            tf_in = tk.Frame(tf_outer.body, bg=C["panel2"])
            tf_in.pack(fill="both", expand=True, padx=10, pady=8)
            th = tk.Frame(tf_in, bg=C["panel2"])
            th.pack(fill="x")
            tk.Label(th, text=title, bg=C["panel2"], fg=C["text"],
                     font=UF(9, "bold"), anchor="w").pack(side="left")
            b_bg, b_fg, b_brd = bs_badge_colors(tone)
            RoundedBadge(
                th, text=badge, bg=b_bg, fg=b_fg, border=b_brd,
                outer_bg=C["panel2"], font=UF(7, "bold"), padx=7, pady=1,
            ).pack(side="right")
            tk.Label(tf_in, text=sub, bg=C["panel2"], fg=C["muted"], font=UF(8),
                     wraplength=240, justify="left", anchor="w").pack(fill="x", pady=(3, 6))
            btn_lbl = btn_text if btn_text is not None else (title.split()[0] + "…")
            btn = styled_button(tf_in, btn_lbl, cmd,
                                accent=(tone == "success"), danger=(tone == "danger"), small=True, icon=icon)
            btn.pack(anchor="w")
            self._lockable(btn)

        make_tile(0, 0, "Backup drive", "Save full raw .img copy with SHA-256 verify",
                  "SAFE", "success", self.on_backup_click, btn_text="Backup", icon="download")
        make_tile(0, 1, "Restore / Write", "Restore saved backup or flash .iso/.img to USB",
                  "ERASES DISK", "danger", self.on_write_image_click, icon="upload")
        make_tile(1, 0, "Clone drive", "Duplicate selected drive directly onto second disk",
                  "ERASES OTHER", "danger", self.on_clone_click, icon="copy")
        make_tile(1, 1, "Diagnostics & Recovery", "Search logs, error recovery hints & audit history",
                  "REPORTS", "accent", getattr(self, "open_diagnostics_dialog", self._refresh_tools_audit_history),
                  icon="activity")

        def make_card(title, tag_text, tag_tone, desc):
            box_outer = RoundedCard(outer, bg=C["panel"], border=C["border"],
                                    outer_bg=C["bg"], radius=scaled(10), pad=4)
            box_outer.pack(fill="x", pady=(0, 10))
            box = box_outer.body
            head = tk.Frame(box, bg=C["panel"])
            head.pack(fill="x", padx=14, pady=(10, 2))
            tk.Label(head, text=title, bg=C["panel"], fg=C["text"],
                     font=UF(10, "bold")).pack(side="left")
            tag_fg = C.get(tag_tone, tag_tone)
            tag_bg = C.get(f"{tag_tone}_soft", C["panel2"])
            RoundedBadge(
                head, text=tag_text, bg=tag_bg, fg=tag_fg,
                border=tag_fg, outer_bg=C["panel"],
                font=UF(7, "bold"), padx=8, pady=2,
            ).pack(side="right")
            if desc:
                tk.Label(box, text=desc, bg=C["panel"], fg=C["muted"], font=UF(9),
                         wraplength=540, justify="left", anchor="w").pack(
                    anchor="w", fill="x", padx=14)
            return box

        def make_check(parent, text, var, command=None):
            tk.Checkbutton(parent, text=text, variable=var, command=command, bg=C["panel"], fg=C["text"],
                           activebackground=C["panel"], activeforeground=C["text"],
                           selectcolor=C["panel2"], font=UF(9), bd=0, highlightthickness=0,
                           cursor="hand2", anchor="w", justify="left", wraplength=520).pack(
                anchor="w", padx=14, pady=(5, 0))

        # ── 1. Save a copy ─────────────────────────────────────────────────────
        save_box = make_card(
            "Save a copy of this drive", "SAFE · READ-ONLY", "success",
            "Saves files & folders as a compact .zip backup (fast), or a full "
            "sector-by-sector .img copy you can restore later.")
        tk.Label(save_box, textvariable=self._dt_backup_size_var, bg=C["panel"],
                 fg=C["muted"], font=UF(9), anchor="w", justify="left").pack(
            anchor="w", padx=14)
        make_check(save_box,
                   "Fast backup — save files & folders only as .zip (skips empty disk space)",
                   self.fast_backup_var,
                   command=self._refresh_tools_backup_size)
        make_check(save_box, "Check the saved file afterwards (verifies files or full image)",
                   self.verify_backup_var)
        self._lockable(styled_button(save_box, "Save Copy…", self.on_backup_click,
                      accent=True, icon="download")).pack(anchor="w", padx=14, pady=(10, 12))

        # ── 2. Write an image ──────────────────────────────────────────────────
        write_box = make_card(
            "Write an image or restore backup", "ERASES THE WHOLE DISK", "danger",
            "Writes an .iso/.img (or .xz/.gz/.zst) disk image, or restores a .zip file backup "
            "saved above onto this drive.")
        hint_row = tk.Frame(write_box, bg=C["panel"])
        hint_row.pack(anchor="w", fill="x", padx=14, pady=(6, 0))
        go_create = styled_button(
            hint_row, "Go to Create",
            lambda: self.switch_tab("create"),
            ghost=True, small=True, icon="arrow-right",
        )
        go_create.pack(side="right", padx=(8, 0))
        hint_lbl = tk.Label(hint_row, text="Want to keep your YUMI drive and add an ISO alongside "
                                           "the others instead?", bg=C["panel"], fg=C["muted"],
                            font=UF(9), wraplength=320, justify="left", anchor="w")
        hint_lbl.pack(side="left", fill="x", expand=True)
        hint_row.bind("<Configure>", lambda _e, lbl=hint_lbl, row=hint_row, b=go_create: lbl.configure(
            wraplength=max(140, row.winfo_width() - max(80, b.winfo_reqwidth()) - 18)
        ), add="+")
        make_check(write_box, "Check the drive afterwards (recommended)", self.verify_write_var)
        if IS_WINDOWS:
            make_check(write_box,
                       "Give the drive a new disk ID afterwards (only when restoring a copy "
                       "while the original drive is still plugged in)", self.new_disk_id_var)
        self._lockable(styled_button(write_box, "Choose Image…", self.on_write_image_click, icon="upload")).pack(
            anchor="w", padx=14, pady=(10, 12))

        # ── 3. Clone ───────────────────────────────────────────────────────────
        clone_box = make_card(
            "Copy this drive to another drive", "ERASES THE OTHER DISK", "danger",
            "Copies this drive straight onto a second drive, with no file in between.")
        make_check(clone_box,
                   "Fast clone — format & copy used files only (skips empty disk space)",
                   self.fast_clone_var)
        make_check(clone_box, "Check the copy afterwards (verifies files or full sectors)",
                   self.verify_clone_var)
        self._lockable(styled_button(clone_box, "Choose Other Drive…", self.on_clone_click, icon="copy")).pack(
            anchor="w", padx=14, pady=(10, 12))

        # ── Wipe & Format ──────────────────────────────────────────────────────
        wipe_box = make_card(
            "Wipe and reformat this drive", "ERASES THE WHOLE DISK", "danger",
            "Erases the whole disk - " + ERASE_ALSO.replace("including ", "") + " too - and formats it "
            "from scratch as one plain drive "
            "(no YUMI). Use it when a drive is corrupted or won't prepare, or you want a "
            "clean start. Not needed for normal use - Prepare Drive already sets up a "
            "drive for YUMI.")
        self.wipe_btn = styled_button(wipe_box, "Wipe & Format", self.on_wipe_click, danger=True, icon="trash")
        self.wipe_btn.pack(anchor="w", padx=14, pady=(10, 12))
        self._wipe_btn_tip = add_tooltip(self.wipe_btn, "")
        self._refresh_wipe_btn_state()

        # ── Operation & Backup History + Diagnostics ──────────────────────────
        hist_box = make_card(
            "Backup & Operation Audit History", "AUDIT TRAIL", "accent",
            "Recent backups, restores, wipes, and verification digests recorded cleanly on disk.")
        self._hist_list_lbl = tk.Label(
            hist_box, text="No recorded disk operations yet.",
            bg=C["panel"], fg=C["muted"], font=MF(8), anchor="w", justify="left", wraplength=540)
        self._hist_list_lbl.pack(fill="x", padx=14, pady=(6, 8))
        hbtn_row = tk.Frame(hist_box, bg=C["panel"])
        hbtn_row.pack(fill="x", padx=14, pady=(0, 12))
        styled_button(hbtn_row, "Refresh History", self._refresh_tools_audit_history, small=True, icon="arrow-repeat").pack(side="left")
        if hasattr(self, "open_diagnostics_dialog"):
            styled_button(hbtn_row, "Open Diagnostics Explorer…", self.open_diagnostics_dialog, small=True, accent=True, icon="activity").pack(side="left", padx=(8, 0))
        self._refresh_tools_audit_history()

        self._update_drive_tools_banner(self.selected_drive)

    def _refresh_tools_audit_history(self):
        lbl = getattr(self, "_hist_list_lbl", None)
        if lbl is None:
            return
        from yumi_engine.job_state import get_default_audit_trail
        rows = get_default_audit_trail().read_recent(8)
        if not rows:
            lbl.configure(text="No recorded disk operations yet.")
            return
        lines = []
        for r in reversed(rows[-5:]):
            sha = f" · sha256={r['verified_sha256'][:12]}…" if r.get("verified_sha256") else ""
            rec = "Recoverable" if r.get("recoverable") else "Irreversible"
            lines.append(f"• {r.get('timestamp','')}  [{r.get('state','')}]  {r.get('operation','')} ({rec})  {r.get('target','')}{sha}")
        lbl.configure(text="\n".join(lines))

    def _update_drive_tools_banner(self, d: Optional[dict]):
        """Keep the Drive Tools target banner (and the backup-size hint) in
        step with the drive selected in the sidebar. Uses only fields already
        on the drive dict - no disk I/O, so it's safe to call on every
        selection change."""
        if not hasattr(self, "_dt_drive_lbl"):
            return
        if not d:
            self._dt_drive_lbl.configure(text="No drive selected", fg=C["warn"])
            self._dt_drive_sub.configure(text="Choose a drive from the list on the left.")
            self._dt_backup_size_var.set("")
            return
        try:
            name = self._format_drive_label(d)
        except Exception:
            name = d.get("label") or d.get("device") or "Selected drive"
        total = d.get("total_gb", 0) or 0
        if d.get("prepared"):
            kind = "YUMI multiboot drive"
        elif d.get("has_yumi"):
            kind = "YUMI drive (needs prepare)"
        elif d.get("unformatted"):
            kind = "no readable filesystem"
        else:
            kind = "no YUMI setup"
        size_txt = f"{total:.1f} GB" if total else "size unknown"
        self._dt_drive_lbl.configure(text=name, fg=C["text"])
        self._dt_drive_sub.configure(
            text=f"{size_txt}  ·  {kind}  ·  change it from the list on the left")
        self._refresh_tools_backup_size(d)

    def _refresh_tools_backup_size(self, d: Optional[dict] = None):
        if d is None:
            d = getattr(self, "selected_drive", None)
        if not d:
            self._dt_backup_size_var.set("")
            return
        total = float(d.get("total_gb") or 0)
        used = float(d.get("used_gb") or 0)
        has_fs = bool(d.get("path")) and str(d.get("fs") or "").upper() not in ("", "RAW", "?")
        fast = bool(getattr(self, "fast_backup_var", None) and self.fast_backup_var.get())
        if fast and (has_fs or d.get("prepared") or d.get("has_ventoy")):
            if used > 0 and total > 0:
                self._dt_backup_size_var.set(
                    f"Fast Backup (.zip): ~{used:.2f} GB of files & folders "
                    f"(skips {max(0.0, total - used):.1f} GB empty space)."
                )
            elif total > 0:
                self._dt_backup_size_var.set(
                    f"Fast Backup (.zip): files & folders only (skips empty {total:.1f} GB volume space)."
                )
            else:
                self._dt_backup_size_var.set("Fast Backup (.zip): files & folders only.")
        else:
            self._dt_backup_size_var.set(
                f"Full raw image (.img): ~{total:.1f} GB — the whole drive size, "
                "not just the data on it." if total else "")

    def _kick_system_scan(self, d: Optional[dict]):
        """Look at what the selected drive holds in the background, so the Create-tab
        card can say "appears to have Windows installed" before Prepare is clicked."""
        disk = drive_disk_id(d)
        if not disk or (d or {}).get("prepared"):
            return
        # Once per drive as it looks now - not on every background drive poll.
        sig = (disk, d.get("total_gb"), d.get("label"), d.get("fs"), d.get("unformatted"))
        seen = self.__dict__.setdefault("_sys_scanned", set())
        if sig in seen:
            return
        seen.add(sig)

        def worker():
            # Mounted letters / folders of every partition on the disk: read here, not
            # on the UI thread (per-letter disk queries on Windows, lsblk on Linux).
            roots = drive_mounted_roots(d)
            found = detect_drive_systems(disk, roots, main_start=drive_main_part_start(d))
            def apply():
                self._sys_findings[disk] = found
                self.__dict__.setdefault("_disk_roots", {})[disk] = roots
                if drive_disk_id(self.selected_drive) == disk:
                    try:
                        self._update_prep_note(self.selected_drive)
                    except Exception:
                        ignored()
            try:
                self._post_ui(apply)
            except Exception:
                ignored()
        threading.Thread(target=worker, daemon=True).start()

    def _systems_scan_sync(self, d: Optional[dict]) -> List[dict]:
        """Background-safe scan of operating systems / partitions on *d*.
        Updates `_sys_findings` cache without touching any Tk widget."""
        disk = drive_disk_id(d)
        if not disk:
            return []
        roots = drive_mounted_roots(d)
        res = detect_drive_systems(disk, roots, main_start=drive_main_part_start(d))
        try:
            self._sys_findings[disk] = res
        except Exception:
            ignored()
        return res

    def _systems_now(self, d: Optional[dict], timeout: float = 8.0) -> List[dict]:
        """Fresh look at drive d right before it's erased (the drive may have changed
        since it was selected). Keeps the window responsive while it reads; falls back
        to the last background result if the read takes too long."""
        disk = drive_disk_id(d)
        if not disk:
            return []
        roots = drive_mounted_roots(d)
        box: Dict[str, List[dict]] = {}
        done = threading.Event()

        def worker():
            box["r"] = detect_drive_systems(disk, roots, main_start=drive_main_part_start(d))
            done.set()
        threading.Thread(target=worker, daemon=True).start()
        try:
            self.configure(cursor="watch")
        except Exception:
            ignored()
        end = time.time() + timeout
        while not done.is_set() and time.time() < end:
            try:
                self.update_idletasks()     # repaint only - no clicks while we read
            except Exception:
                break
            time.sleep(0.02)
        try:
            self.configure(cursor="")
        except Exception:
            ignored()
        if "r" in box:
            self._sys_findings[disk] = box["r"]
            return box["r"]
        return self._sys_findings.get(disk, [])

    def _confirm_systems_typed(self, d: Optional[dict], findings: List[dict], action: str) -> bool:
        """Extra step before an erase: the user types ERASE when the disk holds an
        installed Windows, Linux or macOS or encrypted partitions (strong findings,
        see detect_drive_systems), or when it isn't a removable USB drive (most
        likely a computer's internal or backup disk). True to go ahead."""
        systems = [f for f in findings if f.get("system")]
        strong = [f for f in systems if f.get("strong", True)]
        not_removable = not (d or {}).get("removable", True)
        if not strong and not not_removable:
            return True
        dlg = Toplevel(self)
        _apply_window_chrome(dlg)
        dlg.title("Are you sure?")
        dlg.configure(bg=C["bg"])
        dlg.resizable(False, False)
        dlg.grab_set()
        try:
            dlg.transient(self)
        except Exception:
            ignored()
        name = (d or {}).get("label") or (d or {}).get("device") or "this drive"
        parts = []
        if systems:
            parts.append("\n".join(systems_warning_lines(systems)))
        if not_removable:
            parts.append(f"{name} doesn't look like a removable USB drive. It may be a "
                         "computer's internal or backup drive.")
        parts.append(f"Everything on {drive_erase_scope(d)} will be erased. "
                     f"Type ERASE to {action}.")
        msg = "\n\n".join(parts)
        warn_box = tk.Frame(dlg, bg=C["danger_soft"], highlightthickness=1,
                            highlightbackground=C["danger"])
        warn_box.pack(fill="x", padx=20, pady=(18, 12))
        tk.Frame(warn_box, bg=C["danger"], width=4).pack(side="left", fill="y")
        tk.Label(warn_box, text=msg, bg=C["danger_soft"], fg=C["text"], font=UF(10), justify="left",
                 wraplength=scaled(450)).pack(side="left", padx=12, pady=10, anchor="w")
        v = StringVar()
        ent = styled_entry(dlg, textvariable=v, font=UF(11), width=16)
        ent.pack(padx=20, pady=(0, 12), anchor="w", ipady=4, ipadx=6)
        ent.focus_set()
        res = {"ok": False}
        row = tk.Frame(dlg, bg=C["bg"])
        row.pack(fill="x", padx=20, pady=(0, 16))

        def go(_e=None):
            if v.get().strip().upper() == "ERASE":
                res["ok"] = True
                dlg.destroy()
            else:
                ent.configure(highlightbackground=C["danger"])
        go_btn = styled_button(row, "Erase", go, danger=True)
        go_btn.configure(state="disabled")
        go_btn.pack(side="right")
        styled_button(row, "Cancel", dlg.destroy).pack(side="right", padx=(0, 8))
        v.trace_add("write", lambda *_a: go_btn.configure(
            state="normal" if v.get().strip().upper() == "ERASE" else "disabled"))
        dlg.bind("<Return>", go)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        self.wait_window(dlg)
        return res["ok"]

    def _choice_dialog(self, title: str, message: str, choices) -> Optional[int]:
        """Modal dialog with explicit, task-named buttons (a stock yes/no box
        can't say 'Add ISO instead'). `choices` is a list of (label, style)
        with style 'accent', 'danger' or None; the first is focused. Returns
        the index clicked, or None if the dialog was closed/Escaped."""
        dlg = Toplevel(self)
        _apply_window_chrome(dlg)
        dlg.title(title)
        dlg.configure(bg=C["bg"])
        dlg.resizable(False, False)
        try:
            dlg.transient(self)
        except Exception:
            ignored()
        dlg.grab_set()
        tk.Label(dlg, text=message, bg=C["bg"], fg=C["text"], font=UF(10),
                 justify="left", wraplength=scaled(460)).pack(padx=20, pady=(16, 12))
        result = {"i": None}

        def pick(i):
            result["i"] = i
            dlg.destroy()

        row = tk.Frame(dlg, bg=C["bg"])
        row.pack(pady=(0, 16))
        for i, (text, style) in enumerate(choices):
            b = styled_button(row, text, lambda i=i: pick(i),
                              accent=(style == "accent"), danger=(style == "danger"))
            b.pack(side="left", padx=6)
            if i == 0:
                b.focus_set()
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.update_idletasks()
        try:
            rx = self.winfo_rootx() + self.winfo_width() // 2 - dlg.winfo_width() // 2
            ry = self.winfo_rooty() + self.winfo_height() // 2 - dlg.winfo_height() // 2
            dlg.geometry(f"+{rx}+{ry}")
        except Exception:
            ignored()
        self.wait_window(dlg)
        return result["i"]

    def _selected_drive_device_only(self):
        """Return (device_id, display_label) from cached `self.selected_drive`
        metadata without running blocking disk-size or WMI calls."""
        d = self.selected_drive
        if not d:
            return None, ""
        label = d.get("label") or d.get("device") or d.get("path") or "the drive"
        if IS_WINDOWS:
            disk_num = d.get("disk_num", "")
            if not disk_num:
                return None, label
            return str(disk_num), label
        device = d.get("device", "")
        if not device:
            return None, label
        return device, label

    def _selected_drive_device_and_size(self):
        """Returns (device_id, total_bytes, display_label) for the drive
        selected in the sidebar, using the whole-physical-disk byte size
        (not the data partition size list_drives() normally shows), or
        (None, 0, "") if nothing usable is selected."""
        d = self.selected_drive
        if not d:
            return None, 0, ""
        label = d.get("label") or d.get("device") or d.get("path") or "the drive"
        if IS_WINDOWS:
            disk_num = d.get("disk_num", "")
            if not disk_num:
                return None, 0, label
            total = _windows_disk_total_bytes(disk_num)
            return str(disk_num), total, label
        device = d.get("device", "")
        if not device:
            return None, 0, label
        total = _linux_disk_total_bytes(device)
        return device, total, label

    def on_backup_click(self):
        if self._refuse_if_busy(True):
            return
        device, label = self._selected_drive_device_only()
        if not device:
            messagebox.showwarning(
                "No drive",
                "Please select a drive first" if not self.selected_drive else
                "Couldn't determine the physical disk for the selected drive.",
            )
            return

        src_drive = dict(self.selected_drive or {})
        fast_req = bool(getattr(self, "fast_backup_var", None) and self.fast_backup_var.get())
        src_has_ventoy = bool(src_drive.get("has_ventoy") or src_drive.get("has_yumi") or src_drive.get("prepared"))
        src_fs_upper = str(src_drive.get("fs") or "").upper()
        src_has_fs = bool(src_drive.get("path")) and src_fs_upper not in ("", "RAW", "?")
        use_fast_default = fast_req and (src_has_ventoy or src_has_fs)
        used_gb = float(src_drive.get("used_gb") or 0.0)

        _safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(label)).strip("_") or "drive"
        if use_fast_default:
            dest = filedialog.asksaveasfilename(
                title="Save files & folders backup as",
                defaultextension=".zip",
                initialfile=f"yumi-backup-{_safe}-{time.strftime('%Y-%m-%d')}.zip",
                filetypes=[("Fast file backup (*.zip)", "*.zip"), ("Full raw disk image (*.img)", "*.img"), ("All files", "*.*")],
            )
        else:
            dest = filedialog.asksaveasfilename(
                title="Save a copy of this drive as",
                defaultextension=".img",
                initialfile=f"yumi-backup-{_safe}-{time.strftime('%Y-%m-%d')}.img",
                filetypes=[("Disk image (*.img)", "*.img"), ("Fast file backup (*.zip)", "*.zip"), ("All files", "*.*")],
            )
        if not dest:
            return

        is_zip = dest.lower().endswith(".zip")

        def _probe_backup():
            dev_resolved, total_bytes, lbl_resolved = self._selected_drive_device_and_size()
            dest_dir = os.path.dirname(dest) or "."
            free = shutil.disk_usage(dest_dir).free
            return dev_resolved or device, total_bytes, lbl_resolved or label, free

        def _after_probe(res):
            dev_resolved, total_bytes, lbl_resolved, free = res
            need_bytes = int(used_gb * (1024**3)) if is_zip else total_bytes
            if need_bytes > 0 and free < need_bytes:
                if not messagebox.askyesno(
                    "Low disk space",
                    f"The destination has {free / (1024**3):.2f} GB free, but "
                    f"{lbl_resolved} needs ~{need_bytes / (1024**3):.2f} GB. The backup "
                    f"will likely fail partway through.\n\nContinue anyway?",
                ):
                    return

            is_dry = bool(getattr(self, "tools_dry_run_var", None) and self.tools_dry_run_var.get())
            dry_note = "\n\n[DRY RUN ACTIVE] Plan will be validated and logged without writing a backup file." if is_dry else ""
            if is_zip:
                used_txt = f"~{used_gb:.2f} GB" if used_gb > 0 else "actual files & folders only"
                prompt_txt = (
                    f"Back up files & folders on {lbl_resolved} ({used_txt}) to:\n{dest}\n\n"
                    f"Skips empty disk space and saves directly as a verified .zip archive. Continue?{dry_note}"
                )
            else:
                size_txt = f"{total_bytes / (1024**3):.1f} GB" if total_bytes else "unknown size"
                prompt_txt = (
                    f"Back up {lbl_resolved} ({size_txt}) to:\n{dest}\n\n"
                    f"This reads the entire drive sector-by-sector and can take a while. Continue?{dry_note}"
                )
            if not messagebox.askyesno(
                ("Fast file backup" if is_zip else "Back up drive") + (" (Dry Run)" if is_dry else ""),
                prompt_txt,
            ):
                return

            self._start_job(run_backup_drive, {
                "device": dev_resolved, "imgPath": dest, "totalBytes": total_bytes,
                "fastBackup": is_zip,
                "srcPath": src_drive.get("path", ""),
                "srcHasVentoy": src_has_ventoy,
                "srcFs": src_drive.get("fs", "EXFAT"),
                "srcLabel": src_drive.get("label", "USB"),
                "verify": self.verify_backup_var.get(),
                "dry_run": is_dry,
            }, title=("Backing up files (Dry Run)…" if is_dry and is_zip else
                      "Backing up files…" if is_zip else
                      "Backing up drive (Dry Run)…" if is_dry else "Backing up drive…"),
               cancelable=IS_WINDOWS or is_zip,
               on_done=self._refresh_tools_audit_history)

        self._run_bg_action("Checking drive capacity…", _probe_backup, _after_probe)

    @staticmethod
    def _lookup_backup_provenance(img_path: str) -> str:
        from yumi_engine.job_state import get_default_audit_trail
        target_norm = os.path.normcase(os.path.abspath(img_path))
        for entry in reversed(get_default_audit_trail().read_recent(200)):
            if entry.get("operation") == "backup_drive" and entry.get("state") == "COMPLETED":
                tgt = str(entry.get("target") or "")
                sha = entry.get("verified_sha256") or entry.get("source_sha256") or ""
                if sha and target_norm in os.path.normcase(tgt):
                    return f"\n\n✓ Verified backup provenance: SHA-256 {sha[:16]}… ({entry.get('timestamp','')})"
        return ""

    def _osimg_status_refresh(self, verify: bool = True):
        """Fill the 'Installed on the selected drive' box. The text comes from the drive's APPND
        marker; with verify=True the partition after Ventoy's is also checked (in a thread - on
        Windows that means a PowerShell call) and the result shown underneath."""
        if not hasattr(self, "_osimg_installed_lbl"):
            return
        self._osimg_check_id += 1
        my_id = self._osimg_check_id
        d = self.selected_drive or {}
        path = d.get("path")
        if not path or not os.path.isdir(path):
            self._osimg_installed_lbl.configure(text="Select a YUMI drive (mounted) to see what is installed.")
            self._osimg_installed_note.configure(text="")
            return
        info = get_installed_osimage(path)
        if not info:
            self._osimg_installed_lbl.configure(text="No OS image is installed on this drive.")
            self._osimg_installed_note.configure(text="")
            return
        lines = [info["title"]]
        if info["image"]:
            lines.append(f"Image: {info['image']}")
        if info["installed"]:
            lines.append(f"Installed: {info['installed']}")
        if not info["has_menu"]:
            lines.append("The YUMI boot menu entry for it is missing - install again to restore it.")
        self._osimg_installed_lbl.configure(text="\n".join(lines))
        self._osimg_installed_note.configure(text="Checking the drive\u2026" if verify else "", fg=C["muted"])
        if not verify:
            return

        def work():
            try:
                if IS_WINDOWS:
                    found = (_osimg_inspect_drive_windows(int(d["disk_num"]))
                             if str(d.get("disk_num") or "").isdigit() else None)
                else:
                    found = _osimg_inspect_drive(d.get("device") or "") if (d.get("device") or "").startswith("/dev/") else None
            except Exception:
                found = None

            def apply():
                if my_id != self._osimg_check_id:      # drive changed / newer check started
                    return
                if not found or not found.get("vtoyefi"):
                    self._osimg_installed_note.configure(text="Couldn't verify the OS partition.", fg=C["muted"])
                    return
                parts = found["after"]
                if not parts:
                    self._osimg_installed_note.configure(
                        text="No partition was found after YUMI's partitions - the OS may have been removed, or the "
                             "drive prepared again. Install again to restore it.", fg=C["warn"])
                    return
                part = next((p for p in parts if p["label"] == OSIMG_DEFAULT_LABEL), parts[0])
                self._osimg_installed_note.configure(
                    text=f"OS partition present after YUMI's partitions ({part['size'] / 1e9:.1f} GB).", fg=C["success"])
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def _boot_toggle_refresh(self):
        """Show (and select in the radio buttons) what the selected drive is set to."""
        if not hasattr(self, "_boot_first_status"):
            return
        d = self.selected_drive or {}
        path = d.get("path")
        if not path or not os.path.isdir(path):
            self._boot_first_status.configure(text="Select a YUMI drive (mounted) to see its setting.")
            return
        info = get_boot_first(path)
        if info["error"]:
            self._boot_first_status.configure(text=info["error"])
            return
        if info["mode"] == "custom":
            text = "This drive's ventoy.json sets its own default image; that is left alone."
        elif info["mode"] == "os":
            self._boot_first_var.set("os")
            text = f"Currently: the OS menu opens first ({info['timeout'] or '?'}-second countdown)."
            if info["timeout"]:
                self._boot_timeout_var.set(str(info["timeout"]))
        else:
            self._boot_first_var.set("yumi")
            text = "Currently: the YUMI menu opens first."
        if not info["has_os"]:
            text += " No OS entries were found on this drive yet."
        self._boot_first_status.configure(text=text)

    def on_boot_first_apply(self):
        if self._refuse_if_busy(False):
            return
        d = self.selected_drive
        if not d or not d.get("path"):
            messagebox.showwarning("No drive", "Select a YUMI drive (with its main partition mounted) first.")
            return
        mode = self._boot_first_var.get()
        if _has_os_entries(d["path"]) and _osimg_stub_needs_download(d["path"]):
            # The boot stub has to be downloaded first: do it as a background job.
            self._start_job(run_set_boot_first,
                            {"data_path": d["path"], "mode": mode, "timeout": self._boot_timeout_var.get(),
                             "volumeId": d.get("vol_id")},
                            title="Setting the boot order…", on_done=self._boot_toggle_refresh)
            return
        why = check_volume(d.get("vol_id"), d["path"])
        if why:
            messagebox.showwarning("Boot menu order", why)
            return
        ok, msg = set_boot_first(d["path"], mode, self._boot_timeout_var.get())
        (messagebox.showinfo if ok else messagebox.showwarning)("Boot menu order", msg)
        self._boot_toggle_refresh()

    def on_install_os_image_click(self):
        if self._refuse_if_busy(True):
            return
        if IS_WINDOWS:
            self._on_install_os_image_click_windows()
            return
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Please select a drive first.")
            return
        if d.get("protected") == "running":
            messagebox.showwarning("Drive in use",
                                   "This is the drive the system is running from - it can't be repartitioned.")
            return
        device = d.get("device") or ""
        if not (d.get("has_ventoy") and device.startswith("/dev/")):
            messagebox.showwarning(
                "Prepare the drive first",
                "The selected drive isn't a YUMI drive yet. Prepare it with YUMI first, with "
                "'Reserve space (GB)' set to what the OS needs (the image's size plus about 20%).")
            return
        d = dict(d)

        def _after_inspect(info):
            if not info["vtoyefi"]:
                messagebox.showwarning("Not a YUMI drive", "No YUMI boot partition (VTOYEFI) found on that drive.")
                return
            replace_part = ""
            if len(info["after"]) > 1 and not any(p["label"] == OSIMG_DEFAULT_LABEL for p in info["after"]):
                messagebox.showwarning("Which partition?",
                                       "There is more than one partition after YUMI's partitions and none is labeled "
                                       f"{OSIMG_DEFAULT_LABEL}, so it isn't clear which one to use. Remove the extra "
                                       "partitions first.")
                return
            path = filedialog.askopenfilename(
                title="Select the PendriveLinux OS image",
                filetypes=[("Disk images", "*.img *.img.zst *.img.xz *.img.gz *.zst *.xz *.gz"),
                           ("All files", "*.*")])
            if not path:
                return

            def _after_probe(summary):
                if info["after"]:
                    tgt = next((p for p in info["after"] if p["label"] == OSIMG_DEFAULT_LABEL), info["after"][0])
                    what = (f"The partition {tgt['node']} ({tgt['fstype'] or 'unformatted'}, "
                            f"{tgt['size'] / 1e9:.1f} GB, label '{tgt['label'] or '-'}') after YUMI's partitions will be "
                            "ERASED and replaced with the OS.")
                    nonlocal_replace = tgt["node"]
                else:
                    what = "A new partition will be created in the free space after YUMI's partitions."
                    nonlocal_replace = replace_part
                if not messagebox.askyesno(
                        "Install OS image",
                        f"Install {Path(path).name} on {d.get('label') or device}?\n\n{what}\n{summary}\n\n"
                        "Your ISOs and files on the drive's main partition are not touched, and YUMI keeps "
                        "the boot code. When it's done, boot the drive, press F6 in the YUMI menu and choose "
                        "the new entry.\n\nContinue?"):
                    return
                self._start_job(run_osimage_install, {
                    "device": device, "data_path": d["path"], "image": path,
                    "label": OSIMG_DEFAULT_LABEL, "replace_part": nonlocal_replace,
                    "fingerprint": self._fp_for_device(device, d),
                }, title="Installing OS image…",
                                 on_done=lambda: (self._refresh_drives_and_status(),
                                                  self.after(1500, self._osimg_status_refresh)))

            self._osimg_precheck_async(path, None, _after_probe)

        self._run_bg_action("Inspecting drive partitions…", lambda: _osimg_inspect_drive(device), _after_inspect)

    def _on_install_os_image_click_windows(self):
        """Windows flow for 'Install OS Image to Selected Drive' (raw partition copy, no WSL)."""
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Please select a drive first.")
            return
        if d.get("protected") == "running":
            messagebox.showwarning("Drive in use",
                                   "This is the drive the system is running from - it can't be repartitioned.")
            return
        disk_num = d.get("disk_num")
        if not (d.get("has_ventoy") and disk_num):
            messagebox.showwarning(
                "Prepare the drive first",
                "The selected drive isn't a YUMI drive yet. Prepare it with YUMI first, with "
                "'Reserve space (GB)' set to what the OS needs (the image's size plus about 20%).")
            return
        if not d.get("path"):
            messagebox.showwarning("Drive not available", "The drive's main partition isn't available in Windows.")
            return
        if not _is_admin():
            messagebox.showwarning("Administrator needed",
                                   "Installing the OS image writes to the disk directly. Close YUMI Py and "
                                   "start it as Administrator.")
            return
        d = dict(d)

        def _inspect_win():
            return (
                _osimg_inspect_drive_windows(int(disk_num)),
                _windows_disk_identity_and_protection(int(disk_num)),
            )

        def _after_inspect(res):
            info, id_prot = res
            if not info["vtoyefi"]:
                messagebox.showwarning("Not a YUMI drive", "No YUMI boot partition (VTOYEFI) found on that drive.")
                return
            replace_part = ""
            if len(info["after"]) > 1:
                messagebox.showwarning("Which partition?",
                                       "There is more than one partition after YUMI's partitions, so it isn't clear which one "
                                       "to use. Remove the extra partitions first (Disk Management).")
                return
            path = filedialog.askopenfilename(
                title="Select the PendriveLinux OS image",
                filetypes=[("Disk images", "*.img *.img.zst *.img.xz *.img.gz *.zst *.xz *.gz"),
                           ("All files", "*.*")])
            if not path:
                return

            def _after_probe(summary):
                if info["after"]:
                    tgt = info["after"][0]
                    what = (f"The partition after YUMI's partitions ({tgt['fstype'] or 'unrecognized'}, "
                            f"{tgt['size'] / 1e9:.1f} GB, label '{tgt['label'] or '-'}') will be ERASED and "
                            "replaced with the OS.")
                    warn = "The partition after YUMI's partitions will be ERASED and replaced. THIS CANNOT BE UNDONE."
                    nonlocal_replace = tgt["node"]
                else:
                    what = "A new partition will be created in the free space after YUMI's partitions."
                    warn = ("A new partition is created after YUMI's partitions. Your ISOs and files on the main partition "
                            "are not touched.")
                    nonlocal_replace = replace_part
                if not messagebox.askyesno(
                        "Install OS image",
                        f"Install {Path(path).name} on {d.get('label') or d.get('device')}?\n\n{what}\n{summary}\n\n"
                        "Your ISOs and files on the drive's main partition are not touched, and YUMI keeps the "
                        "boot code. When it's done, boot the drive, press F6 in the YUMI menu and choose the "
                        "new entry.\n\nContinue?"):
                    return
                confirmed, serial = self._confirm_exact_drive_windows(
                    int(disk_num), 0, f"install {Path(path).name} after YUMI's partitions on this drive",
                    data_loss_warning=warn, silent_if_usb=True, preloaded_identity_prot=id_prot)
                if not confirmed:
                    return
                self._start_job(run_osimage_install, {
                    "disk_num": disk_num, "data_path": d["path"], "image": path,
                    "label": OSIMG_DEFAULT_LABEL, "replace_part": nonlocal_replace, "expected_serial": serial,
                    "fingerprint": self._fp_for_disk(disk_num),
                }, title="Installing OS image…",
                                 on_done=lambda: (self._refresh_drives_and_status(),
                                                  self.after(1500, self._osimg_status_refresh)))

            self._osimg_precheck_async(path, info["free_bytes"], _after_probe)

        self._run_bg_action("Inspecting drive partitions…", _inspect_win, _after_inspect)

    def _on_copy_diagnostics(self):
        """Gather diagnostics off the UI thread, then copy them to the clipboard
        so slow PowerShell/Ventoy queries never freeze the window."""
        if getattr(self, "_diag_collecting", False):
            return
        self._diag_collecting = True
        btn = getattr(self, "_prog_copy_btn", None)
        if btn is not None:
            btn.configure(state="disabled", text="Copying…")
        try:
            log_text = self._prog_log.get("1.0", END)
        except Exception:
            log_text = ""
        d = dict(self.selected_drive) if self.selected_drive else None

        def work():
            try:
                text = collect_diagnostics(d, log_text)
            except Exception as exc:
                text = f"YUMI Py {APP_VERSION}\nDiagnostics error: {exc}\n\n{log_text}"

            def done():
                self._diag_collecting = False
                if btn is not None:
                    btn.configure(state="normal", text="Copy log")
                try:
                    self.clipboard_clear()
                    self.clipboard_append(text)
                    self.update_idletasks()
                except Exception:
                    ignored()
                messagebox.showinfo(
                    "Copied",
                    "Diagnostics copied to the clipboard - paste them into your bug report or email.\n\n"
                    "They include versions, your system, the selected drive's details and the recent "
                    "log. Disk serial numbers are not included.")

            self._post_ui(done)

        threading.Thread(target=work, daemon=True).start()

    def _osimg_precheck_async(self, path: str, free_bytes: Optional[int], on_ready) -> None:
        """Non-blocking background check for PendriveLinux OS image files before touching the drive."""
        def _probe():
            return _osimg_probe_image(path, OSIMG_DEFAULT_LABEL)

        def _on_ok(probe):
            if not probe["found"]:
                messagebox.showwarning(
                    "Not a PendriveLinux OS image",
                    f"No partition labeled {OSIMG_DEFAULT_LABEL} was found inside "
                    f"{Path(path).name}, so this doesn't look like a PendriveLinux OS image.",
                )
                return
            size = probe["root_size"]
            if free_bytes is not None:
                if size > free_bytes:
                    messagebox.showerror(
                        "Not enough room",
                        f"The OS needs {size / 1e9:.1f} GB but only {free_bytes / 1e9:.1f} GB is "
                        "free after YUMI's partitions.\n\nPrepare the drive again with a larger "
                        "'Reserve space (GB)' - this erases the whole disk.",
                    )
                    return
                on_ready(f"The OS needs {size / 1e9:.1f} GB; {free_bytes / 1e9:.1f} GB is available on the drive.")
                return
            on_ready(f"The OS partition in this image is {size / 1e9:.1f} GB.")

        def _on_err(exc):
            messagebox.showwarning(
                "Can't read the image",
                f"Couldn't read {Path(path).name}:\n{exc}\n\n"
                + (friendly_hint(str(exc)) or "Check that the file isn't damaged or still downloading."),
            )

        self._run_bg_action(f"Inspecting {Path(path).name}…", _probe, _on_ok, _on_err)

    def _osimg_precheck(self, path: str, free_bytes: Optional[int]) -> Optional[str]:
        """Look inside the chosen OS image before touching the drive. Returns a one-line summary
        for the confirm dialog, or None after telling the user why it can't go ahead.
        free_bytes: space available after Ventoy's partitions, when known (Windows)."""
        self.configure(cursor="watch")
        self.update_idletasks()
        try:
            probe = _osimg_probe_image(path, OSIMG_DEFAULT_LABEL, self.update_idletasks)
        except Exception as exc:
            messagebox.showwarning("Can't read the image",
                                   f"Couldn't read {Path(path).name}:\n{exc}\n\n"
                                   + (friendly_hint(str(exc)) or "Check that the file isn't damaged or still downloading."))
            return None
        finally:
            self.configure(cursor="")
        if not probe["found"]:
            messagebox.showwarning("Not a PendriveLinux OS image",
                                   f"No partition labeled {OSIMG_DEFAULT_LABEL} was found inside "
                                   f"{Path(path).name}, so this doesn't look like a PendriveLinux OS image.")
            return None
        size = probe["root_size"]
        if free_bytes is not None:
            if size > free_bytes:
                messagebox.showerror("Not enough room",
                                     f"The OS needs {size / 1e9:.1f} GB but only {free_bytes / 1e9:.1f} GB is "
                                     "free after YUMI's partitions.\n\nPrepare the drive again with a larger "
                                     "'Reserve space (GB)' - this erases the whole disk.")
                return None
            return f"The OS needs {size / 1e9:.1f} GB; {free_bytes / 1e9:.1f} GB is available on the drive."
        return f"The OS partition in this image is {size / 1e9:.1f} GB."

    def _check_image_fits(self, img_bytes: int, drive_bytes: int, label: str) -> bool:
        """Block an image that clearly won't fit; just ask about one that is
        only slightly over. WMI/sysfs's reported size and the bytes actually
        readable off the same drive can differ a little (CHS rounding,
        reserved sectors), e.g. when restoring a copy onto the drive it came
        from, so zero tolerance would wrongly block the most obvious case."""
        SIZE_SLOP_BYTES = 32 * 1024 * 1024  # 32 MB
        if drive_bytes and img_bytes > drive_bytes + SIZE_SLOP_BYTES:
            messagebox.showerror(
                "Image too large",
                f"This image is {img_bytes / (1024**3):.2f} GB, but {label} is "
                f"only {drive_bytes / (1024**3):.2f} GB. It won't fit - choose "
                "a larger drive or a smaller image.",
            )
            return False
        if drive_bytes and img_bytes > drive_bytes:
            return bool(messagebox.askyesno(
                "Slightly different reported size",
                f"The image ({img_bytes / (1024**3):.2f} GB) is very slightly "
                f"larger than {label}'s reported size "
                f"({drive_bytes / (1024**3):.2f} GB) - this is normal and "
                "usually just rounding between how different tools report a "
                "drive's size, especially if this image came from this same "
                "drive. Continue?",
            ))
        return True

    def on_write_image_click(self):
        """One entry point for 'put an image on this drive' - flashing an .iso
        or .img, or restoring a copy saved with 'Save a copy'. Both are the
        same byte-for-byte whole-drive write (run_flash_image)."""
        if self._refuse_if_busy(True):
            return
        if self._refuse_if_protected(True, "writing an image onto it"):
            return
        device, label = self._selected_drive_device_only()
        if not device:
            messagebox.showwarning(
                "No drive",
                "Please select a drive first" if not self.selected_drive else
                "Couldn't determine the physical disk for the selected drive.",
            )
            return

        src = filedialog.askopenfilename(
            title="Choose an image or fast .zip backup to write/restore",
            filetypes=[("Images & Backups", "*.iso *.img *.zip *.xz *.gz *.zst"),
                       ("Fast file backup (*.zip)", "*.zip"),
                       ("ISO image", "*.iso"),
                       ("Disk image", "*.img"),
                       ("Compressed image", "*.xz *.gz *.zst *.zstd"),
                       ("All files", "*.*")],
        )
        if not src:
            return

        d_snapshot = dict(self.selected_drive or {})
        is_zip = src.lower().endswith(".zip")
        compressed = (not is_zip) and src.lower().endswith(_FLASH_COMPRESSED_EXTS)
        name = os.path.basename(src)

        def _probe_write():
            dev_resolved, drive_bytes, lbl_resolved = self._selected_drive_device_and_size()
            dev_final = dev_resolved or device
            lbl_final = lbl_resolved or label
            img_bytes = os.path.getsize(src)
            zinfo = None
            if is_zip:
                from yumi_engine.imaging import inspect_zip_backup
                zinfo = inspect_zip_backup(src)
                if zinfo is not None:
                    img_bytes = int(zinfo.get("total_bytes") or img_bytes)
            findings = self._systems_scan_sync(d_snapshot)
            id_prot = (
                _windows_disk_identity_and_protection(int(dev_final))
                if (IS_WINDOWS and str(dev_final).isdigit())
                else None
            )
            provenance = self._lookup_backup_provenance(src)
            return {
                "device": dev_final,
                "drive_bytes": drive_bytes,
                "label": lbl_final,
                "img_bytes": img_bytes,
                "zinfo": zinfo,
                "findings": findings,
                "id_prot": id_prot,
                "provenance": provenance,
            }

        def _after_probe(res):
            dev_final = res["device"]
            drive_bytes = res["drive_bytes"]
            lbl_final = res["label"]
            img_bytes = res["img_bytes"]
            if is_zip and res["zinfo"] is None:
                messagebox.showerror("Restore backup", f"Could not read {name} as a .zip backup.")
                return
            if not compressed and not self._check_image_fits(img_bytes, drive_bytes, lbl_final):
                return

            is_iso = (os.path.splitext(src)[0] if compressed else src).lower().endswith(".iso")
            findings = res["findings"]
            sys_txt = "\n".join(systems_warning_lines(findings))
            if any(f.get("system") for f in findings):
                sys_txt += "\n" + systems_erase_sentence(findings)
            sys_txt = (sys_txt + "\n\n") if sys_txt else ""
            is_yumi_drive = bool(d_snapshot.get("prepared") or d_snapshot.get("has_yumi"))
            erases = disk_erase_words(d_snapshot, drive_mounted_roots(d_snapshot)) + (
                " - its YUMI menu and every ISO already added too" if is_yumi_drive else "")

            already_confirmed = False
            if is_iso and is_yumi_drive:
                choice = self._choice_dialog(
                    "Add this ISO instead?",
                    sys_txt + f"{lbl_final} is a YUMI multiboot drive.\n\n"
                    f"Writing {name} to it would erase {erases}.\n\n"
                    "To keep the drive and add this ISO alongside the others, "
                    "use Create instead.",
                    [("Add ISO Instead", "accent"), ("Erase Drive and Write", "danger"),
                     ("Cancel", None)])
                if choice == 0:
                    self.switch_tab("create")
                    return
                if choice != 1:
                    return
                already_confirmed = True

            if not already_confirmed:
                extra = res["provenance"]
                if compressed:
                    extra += ("\n\nThe image will be unpacked to a temporary file first, "
                              "so this needs free space on this computer equal to the "
                              "unpacked image.")
                if is_iso and drive_bytes and drive_bytes > img_bytes + (1024 ** 3):
                    extra += ("\n\nThe rest of the drive will be left empty after writing - "
                              "that's normal for a single ISO.")
                is_dry_preview = bool(getattr(self, "tools_dry_run_var", None) and self.tools_dry_run_var.get())
                if is_dry_preview:
                    extra += "\n\n[DRY RUN ACTIVE] Safe preview only — no sectors will be overwritten."
                confirm = self._choice_dialog(
                    ("Preview image write (Dry Run)?" if is_dry_preview else "Erase this drive and write the image?"),
                    sys_txt + f"Write {name} ({img_bytes / (1024**3):.2f} GB"
                    f"{', compressed' if compressed else ''}) to:\n\n    {lbl_final}\n\n"
                    f"{'Dry-run checks capacity and identity without touching disk.' if is_dry_preview else f'This permanently erases {erases}. It cannot be undone.'}{extra}",
                    [("Cancel", None), ("Run Dry-Run Preview" if is_dry_preview else "Erase Drive and Write", "accent" if is_dry_preview else "danger")])
                if confirm != 1:
                    return
            is_dry_write = bool(getattr(self, "tools_dry_run_var", None) and self.tools_dry_run_var.get())
            if not is_dry_write and not self._confirm_systems_typed(d_snapshot, findings, f"erase it and write {name}"):
                return

            expected_serial = ""
            if IS_WINDOWS and str(dev_final).isdigit():
                confirmed, expected_serial = self._confirm_exact_drive_windows(
                    int(dev_final), drive_bytes / (1024**3) if drive_bytes else 0,
                    f"write {name} onto this drive", silent_if_usb=True,
                    preloaded_identity_prot=res["id_prot"])
                if not confirmed:
                    return

            self._start_job(run_flash_image, {
                "device": dev_final, "imgPath": src, "totalBytes": img_bytes,
                "driveBytes": drive_bytes,
                "letters": d_snapshot.get("letters", []),
                "removable": d_snapshot.get("removable", True),
                "verify": self.verify_write_var.get(),
                "dry_run": is_dry_write,
                "imageName": name,
                "freshSignature": bool(IS_WINDOWS and self.new_disk_id_var.get()),
                "expectedSerial": expected_serial,
                "fingerprint": self._fp_for_device(dev_final),
            }, title=("Previewing image write (Dry Run)…" if is_dry_write else "Writing image to drive…"),
               on_done=lambda: (self._refresh_drives_and_status(), self._refresh_tools_audit_history()),
               cancelable=IS_WINDOWS)

        self._run_bg_action(
            f"Inspecting {name} and target drive…",
            _probe_write,
            _after_probe,
            lambda exc: messagebox.showerror("Write image", f"Couldn't read {src}:\n{exc}"),
        )

    def _pick_destination_drive(self, exclude: dict) -> Optional[dict]:
        """Non-blocking modal visual card picker for a second physical drive (clone destination).
        Opens immediately using cached drives/loading banner, then populates live `list_drives(all_drives=True)`
        results from a background worker thread without stalling the Tk event loop."""
        exclude_key = (exclude.get("disk_num") if IS_WINDOWS else exclude.get("device")) or ""

        def _filter_and_sort(raw_list):
            seen = set()
            raw_candidates = []
            for d in raw_list or []:
                if not isinstance(d, dict) or d.get("error"):
                    continue
                key = (d.get("disk_num") if IS_WINDOWS else d.get("device")) or ""
                if key and key == exclude_key:
                    continue
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                raw_candidates.append(d)
            paired = [(d, _clone_dest_blocked_reason(d)) for d in raw_candidates]
            paired.sort(key=lambda item: (
                bool(item[1]),
                not bool(item[0].get("removable", False)),
                str(item[0].get("disk_num") or item[0].get("device") or ""),
            ))
            return [p[0] for p in paired], [p[1] for p in paired]

        initial_raw = getattr(self, "drives", None) or []
        init_cands, init_blks = _filter_and_sort(initial_raw)

        state = {
            "candidates": [],
            "blocked": [],
            "sel_idx": 0,
            "scanning": True,
            "scan_seq": 1,
            "applied_seq": 0,
            "user_picked": False,
            "live_raw": None,
            "err": None,
            "done": False,
        }

        def _kick_worker(seq: int):
            def _scan_worker():
                try:
                    live = list_drives(all_drives=True)
                    err = None
                except Exception as exc:
                    live = None
                    err = exc
                if seq == state["scan_seq"]:
                    state["live_raw"] = live
                    state["err"] = err
                    state["done"] = True
            threading.Thread(target=_scan_worker, daemon=True).start()

        # Start scanning off-thread immediately while Tk constructs the modal
        _kick_worker(1)

        dlg = Toplevel(self)
        _apply_window_chrome(dlg)
        dlg.title("Choose destination drive")
        dlg.configure(bg=C["bg"])
        dlg.resizable(False, False)
        dlg.grab_set()

        src_desc = self._format_drive_label(exclude) if exclude else "Selected source"

        # ── Top header + danger notice ────────────────────────────────────────
        hdr_card = tk.Frame(dlg, bg=C["danger_soft"], highlightthickness=1,
                            highlightbackground=C["danger"])
        hdr_card.pack(fill="x", padx=scaled(18), pady=(scaled(14), scaled(10)))
        tk.Frame(hdr_card, bg=C["danger"], width=scaled(4)).pack(side="left", fill="y")
        hdr_body = tk.Frame(hdr_card, bg=C["danger_soft"])
        hdr_body.pack(side="left", fill="both", expand=True, padx=scaled(12), pady=scaled(10))
        hdr_top = tk.Frame(hdr_body, bg=C["danger_soft"])
        hdr_top.pack(fill="x")
        tk.Label(hdr_top, text="Copy onto which destination drive?",
                 bg=C["danger_soft"], fg=C["text"], font=UF(11, "bold"),
                 anchor="w").pack(side="left")
        src_pill = tk.Label(hdr_top, text=f"SOURCE: {src_desc[:42]}",
                            bg=C["panel2"], fg=C["muted"], font=UF(8, "bold"),
                            padx=scaled(8), pady=scaled(2))
        src_pill.pack(side="right", padx=(scaled(8), 0))
        tk.Label(
            hdr_body,
            text="Everything on the selected destination drive will be permanently erased — "
                 "the whole disk, " + ERASE_ALSO + ".",
            bg=C["danger_soft"], fg=C["muted"], font=UF(9),
            justify="left", anchor="w", wraplength=scaled(560),
        ).pack(fill="x", pady=(scaled(3), 0))

        # ── Scrollable card container ─────────────────────────────────────────
        list_wrap = tk.Frame(dlg, bg=C["bg"])
        list_wrap.pack(fill="both", expand=True, padx=scaled(18), pady=(0, scaled(8)))

        row_h_est = scaled(68)
        init_h = min(scaled(370), max(scaled(160), max(2, len(init_cands)) * row_h_est + scaled(8)))
        canvas = tk.Canvas(list_wrap, bg=C["bg"], bd=0, highlightthickness=0,
                           width=scaled(610), height=init_h)
        sb = styled_scrollbar(list_wrap, command=canvas.yview)
        cards_host = tk.Frame(canvas, bg=C["bg"])
        win_id = canvas.create_window((0, 0), window=cards_host, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)

        def _sync_scroll(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfigure(win_id, width=canvas.winfo_width())

        cards_host.bind("<Configure>", _sync_scroll)
        canvas.bind("<Configure>", _sync_scroll)

        card_refs: List[dict] = []

        def _on_wheel(ev):
            if len(state["candidates"]) > 5:
                canvas.yview_scroll(int(-1 * (ev.delta / 120)), "units")

        dlg.bind("<MouseWheel>", _on_wheel)

        # Bottom live selection bar + buttons created before callbacks
        sel_bar = tk.Frame(dlg, bg=C["panel2"], highlightthickness=1,
                           highlightbackground=C["border"])
        sel_bar.pack(fill="x", padx=scaled(18), pady=(0, scaled(12)))
        sel_bar_lbl = tk.Label(
            sel_bar, text="Scanning connected drives in background…",
            bg=C["panel2"], fg=C["muted"],
            font=UF(9, "bold"), anchor="w", justify="left", wraplength=scaled(580),
        )
        sel_bar_lbl.pack(fill="x", padx=scaled(12), pady=scaled(8))

        def _drive_key(d: dict) -> str:
            return str((d.get("disk_num") if IS_WINDOWS else d.get("device")) or "")

        def _drive_meta(d: dict, blk: str):
            is_rem = bool(d.get("removable", False))
            is_raw = bool(d.get("unformatted", False))
            disk_id = (f"Disk {d['disk_num']}" if IS_WINDOWS and d.get("disk_num")
                       else str(d.get("device") or ""))
            letters = ", ".join(d.get("letters") or [])
            title = str(d.get("label") or disk_id or "Drive")
            if letters and letters not in title:
                title = f"{letters}  {title}" if title != disk_id else f"{letters} ({disk_id})"
            fs_txt = str(d.get("fs") or ("RAW" if is_raw else "Unknown"))
            if is_raw and fs_txt.upper() in ("RAW", ""):
                fs_txt = "Unformatted / RAW"
            gb = d.get("total_gb")
            size_txt = f"{gb:.1f} GB" if isinstance(gb, (int, float)) and gb else ""
            parts_meta = [p for p in (disk_id, fs_txt, "USB Removable" if is_rem else "Internal / Fixed Disk") if p]
            if blk:
                parts_meta.append(blk)
            elif d.get("has_ventoy") or d.get("has_yumi"):
                parts_meta.append("YUMI / Ventoy prepared")
            sub = "  •  ".join(parts_meta)

            if blk:
                tag_txt, tag_fg, tag_bg = "PROTECTED", C["danger"], C["danger_soft"]
            elif is_rem and is_raw:
                tag_txt, tag_fg, tag_bg = "USB • RAW", C["success"], C["success_soft"]
            elif is_rem:
                tag_txt, tag_fg, tag_bg = "USB REMOVABLE", C["accent"], C["accent_soft"]
            else:
                tag_txt, tag_fg, tag_bg = "FIXED DISK", C["warn"], C["warn_soft"]
            return title, sub, size_txt, tag_txt, tag_fg, tag_bg, is_rem

        def _render_cards():
            cands = state["candidates"]
            blks = state["blocked"]
            if not cands or not card_refs:
                return
            cur = max(0, min(state["sel_idx"], len(cands) - 1))
            state["sel_idx"] = cur
            for i, ref in enumerate(card_refs):
                is_sel = (i == cur)
                blk = blks[i]
                is_rem = ref["is_rem"]
                if blk:
                    bg = C["panel"]
                    brd = C["danger"] if is_sel else C["border"]
                    stripe = C["muted"]
                    bw = 2 if is_sel else 1
                    ind_txt, ind_fg = "🔒", C["muted"]
                    sel_badge_txt = ""
                elif is_sel:
                    bg = C["accent_soft"] if is_rem else C["danger_soft"]
                    brd = C["accent"] if is_rem else C["danger"]
                    stripe = brd
                    bw = 2
                    ind_txt, ind_fg = "●", brd
                    sel_badge_txt = "✓ SELECTED TARGET"
                else:
                    bg = C["panel"]
                    brd = C["border"]
                    stripe = C["success"] if is_rem else C["warn"]
                    bw = 1
                    ind_txt, ind_fg = "○", C["muted"]
                    sel_badge_txt = ""

                ref["card"].configure(bg=bg, highlightbackground=brd, highlightthickness=bw)
                ref["stripe"].configure(bg=stripe)
                ref["body"].configure(bg=bg)
                ref["top"].configure(bg=bg)
                ref["ind"].configure(text=ind_txt, fg=ind_fg, bg=bg)
                ref["title"].configure(bg=bg, fg=(C["muted"] if blk else C["text"]))
                ref["size"].configure(bg=bg, fg=(brd if is_sel else (C["muted"] if blk else C["text"])))
                ref["sub"].configure(bg=bg, fg=(C["text"] if (is_sel and not blk) else C["muted"]))
                if sel_badge_txt:
                    ref["sel_pill"].configure(
                        text=sel_badge_txt,
                        bg=brd,
                        fg=("#ffffff" if THEME == "light" else "#081220"),
                    )
                    if not ref["sel_pill"].winfo_manager():
                        ref["sel_pill"].pack(side="right", padx=(scaled(6), 0))
                else:
                    ref["sel_pill"].pack_forget()

            d_cur = cands[cur]
            blk_cur = blks[cur]
            t_cur = card_refs[cur]["title_txt"]
            sz_cur = card_refs[cur]["size_txt"]
            scan_suffix = "   (Scanning all disks…)" if state["scanning"] else ""
            if blk_cur:
                sel_bar.configure(bg=C["danger_soft"], highlightbackground=C["danger"])
                sel_bar_lbl.configure(
                    bg=C["danger_soft"], fg=C["danger"],
                    text=f"Blocked: {t_cur} ({sz_cur}) cannot be overwritten — {blk_cur}{scan_suffix}",
                )
            elif d_cur.get("removable", False):
                sel_bar.configure(bg=C["accent_soft"], highlightbackground=C["accent"])
                sel_bar_lbl.configure(
                    bg=C["accent_soft"], fg=C["text"],
                    text=f"✓ Target ready: {t_cur} ({sz_cur}) — USB removable drive will be erased and overwritten.{scan_suffix}",
                )
            else:
                sel_bar.configure(bg=C["warn_soft"], highlightbackground=C["warn"])
                sel_bar_lbl.configure(
                    bg=C["warn_soft"], fg=C["warn"],
                    text=f"⚠ Caution: {t_cur} ({sz_cur}) is a FIXED / INTERNAL disk — verify carefully before continuing!{scan_suffix}",
                )

            try:
                dlg.update_idletasks()
                c_h = max(1, cards_host.winfo_height())
                y0 = card_refs[cur]["card"].winfo_y()
                y1 = y0 + card_refs[cur]["card"].winfo_height()
                top_f, bot_f = canvas.yview()
                if y0 < top_f * c_h:
                    canvas.yview_moveto(y0 / c_h)
                elif y1 > bot_f * c_h:
                    canvas.yview_moveto(max(0.0, (y1 - canvas.winfo_height()) / c_h))
            except Exception:
                ignored()

        def _select(idx: int, user_action: bool = False):
            if 0 <= idx < len(state["candidates"]):
                if user_action:
                    state["user_picked"] = True
                state["sel_idx"] = idx
                _render_cards()

        result = {"drive": None}

        def _ok(event=None):
            cands = state["candidates"]
            blks = state["blocked"]
            if not cands:
                return
            i = state["sel_idx"]
            if i < 0 or i >= len(cands):
                return
            if blks[i]:
                messagebox.showwarning("Protected drive", blks[i], parent=dlg)
                return
            result["drive"] = cands[i]
            dlg.destroy()

        def _cancel(event=None):
            dlg.destroy()

        btn_row = tk.Frame(dlg, bg=C["bg"])
        btn_row.pack(fill="x", padx=scaled(18), pady=(0, scaled(16)))
        ok_btn = styled_button(btn_row, "Select Destination Drive", _ok, danger=True, bold=True)
        ok_btn.pack(side="right")
        styled_button(btn_row, "Cancel", _cancel).pack(side="right", padx=(0, scaled(8)))
        rescan_btn = styled_button(btn_row, "Rescan", lambda: _start_scan())
        rescan_btn.pack(side="left")

        def _populate_cards(cands, blks, is_scanning_placeholder=False):
            prev_key = None
            if state["user_picked"] and 0 <= state["sel_idx"] < len(state["candidates"]):
                prev_key = _drive_key(state["candidates"][state["sel_idx"]])
            for child in cards_host.winfo_children():
                try:
                    child.destroy()
                except Exception:
                    ignored()
            card_refs.clear()
            state["candidates"] = list(cands)
            state["blocked"] = list(blks)

            if len(cands) > 5:
                if not sb.winfo_manager():
                    sb.pack(side="right", fill="y", padx=(scaled(4), 0))
            else:
                sb.pack_forget()
            vis_h = min(scaled(370), max(scaled(150), max(2, len(cands)) * row_h_est + scaled(8)))
            canvas.configure(height=vis_h)

            if is_scanning_placeholder:
                ph = tk.Frame(cards_host, bg=C["panel"], highlightthickness=1, highlightbackground=C["border"])
                ph.pack(fill="x", pady=scaled(12))
                tk.Label(ph, text="Scanning connected drives…",
                         bg=C["panel"], fg=C["text"], font=UF(10, "bold"),
                         anchor="w").pack(fill="x", padx=scaled(14), pady=(scaled(12), scaled(4)))
                tk.Label(ph, text="Checking USB removable disks, RAW media, and other attached drives in background.",
                         bg=C["panel"], fg=C["muted"], font=UF(9),
                         anchor="w", wraplength=scaled(540), justify="left").pack(fill="x", padx=scaled(14), pady=(0, scaled(12)))
                sel_bar.configure(bg=C["panel2"], highlightbackground=C["border"])
                sel_bar_lbl.configure(bg=C["panel2"], fg=C["muted"], text="Scanning all drives — please wait…")
                try:
                    ok_btn.configure(state="disabled")
                except Exception:
                    ignored()
                _sync_scroll()
                return

            if not cands:
                ph = tk.Frame(cards_host, bg=C["panel"], highlightthickness=1, highlightbackground=C["border"])
                ph.pack(fill="x", pady=scaled(12))
                err_txt = state.get("err")
                msg_title = "Scan failed" if err_txt else "No other drives found to clone to"
                msg_sub = (str(err_txt) if err_txt else
                           "Connect a second USB drive and click Rescan.")
                tk.Label(ph, text=msg_title,
                         bg=C["panel"], fg=C["warn"] if not err_txt else C["danger"], font=UF(10, "bold"),
                         anchor="w").pack(fill="x", padx=scaled(14), pady=(scaled(12), scaled(4)))
                tk.Label(ph, text=msg_sub,
                         bg=C["panel"], fg=C["muted"], font=UF(9),
                         anchor="w", wraplength=scaled(540), justify="left").pack(fill="x", padx=scaled(14), pady=(0, scaled(12)))
                sel_bar.configure(bg=C["panel2"], highlightbackground=C["border"])
                sel_bar_lbl.configure(bg=C["panel2"], fg=C["muted"], text="No available destination drive.")
                try:
                    ok_btn.configure(state="disabled")
                except Exception:
                    ignored()
                _sync_scroll()
                return

            try:
                ok_btn.configure(state="normal")
            except Exception:
                ignored()

            chosen_idx = None
            if prev_key:
                chosen_idx = next((idx for idx, cd in enumerate(cands) if _drive_key(cd) == prev_key), None)
            if chosen_idx is None:
                chosen_idx = next((idx for idx, b in enumerate(blks) if not b), 0)
            state["sel_idx"] = chosen_idx

            for i, d in enumerate(cands):
                title_txt, sub_txt, size_txt, tag_txt, tag_fg, tag_bg, is_rem = _drive_meta(d, blks[i])
                card = tk.Frame(cards_host, bg=C["panel"], highlightthickness=1,
                                highlightbackground=C["border"],
                                cursor=("arrow" if blks[i] else "hand2"))
                card.pack(fill="x", pady=scaled(4))

                stripe = tk.Frame(card, bg=C["border"], width=scaled(5))
                stripe.pack(side="left", fill="y")

                body = tk.Frame(card, bg=C["panel"])
                body.pack(side="left", fill="both", expand=True, padx=scaled(12), pady=scaled(8))

                top = tk.Frame(body, bg=C["panel"])
                top.pack(fill="x")

                ind = tk.Label(top, text="○", bg=C["panel"], fg=C["muted"], font=UF(11, "bold"))
                ind.pack(side="left", padx=(0, scaled(8)))

                title_lbl = tk.Label(top, text=title_txt, bg=C["panel"], fg=C["text"],
                                     font=UF(10, "bold"), anchor="w")
                title_lbl.pack(side="left")

                type_pill = tk.Label(top, text=tag_txt, bg=tag_bg, fg=tag_fg,
                                     font=UF(7, "bold"), padx=scaled(7), pady=scaled(2))
                type_pill.pack(side="left", padx=(scaled(10), 0))

                size_lbl = tk.Label(top, text=size_txt, bg=C["panel"], fg=C["text"],
                                    font=UF(10, "bold"), anchor="e")
                size_lbl.pack(side="right")

                sel_pill = tk.Label(top, text="✓ SELECTED TARGET", bg=C["accent"], fg="#ffffff",
                                    font=UF(7, "bold"), padx=scaled(7), pady=scaled(2))

                sub_lbl = tk.Label(body, text=sub_txt, bg=C["panel"], fg=C["muted"],
                                   font=UF(8), anchor="w", justify="left")
                sub_lbl.pack(fill="x", padx=(scaled(20), 0), pady=(scaled(2), 0))

                for w in (card, stripe, body, top, ind, title_lbl, type_pill, size_lbl, sel_pill, sub_lbl):
                    w.bind("<Button-1>", lambda _e, idx=i: _select(idx, user_action=True))
                    if not blks[i]:
                        w.bind("<Double-Button-1>", lambda _e, idx=i: (_select(idx, user_action=True), _ok()))

                card_refs.append({
                    "card": card, "stripe": stripe, "body": body, "top": top,
                    "ind": ind, "title": title_lbl, "size": size_lbl,
                    "sub": sub_lbl, "sel_pill": sel_pill,
                    "is_rem": is_rem, "title_txt": title_txt, "size_txt": size_txt,
                })

            _render_cards()
            _sync_scroll()

        def _apply_finished_scan(seq: int):
            if seq != state["scan_seq"] or state["applied_seq"] == seq or not state["done"]:
                return
            state["scanning"] = False
            state["applied_seq"] = seq
            try:
                rescan_btn.configure(state="normal")
            except Exception:
                ignored()
            if state["err"] is not None:
                _populate_cards([], [])
                return
            live_cands, live_blks = _filter_and_sort(state["live_raw"])
            _populate_cards(live_cands, live_blks)

        def _poll_scan(seq: int):
            try:
                if not dlg.winfo_exists():
                    return
            except Exception:
                return
            if seq != state["scan_seq"] or state["applied_seq"] == seq:
                return
            if not state["done"]:
                dlg.after(8, lambda s=seq: _poll_scan(s))
                return
            _apply_finished_scan(seq)

        def _start_scan(already_running: bool = False):
            if not already_running:
                state["scan_seq"] += 1
                state["scanning"] = True
                state["done"] = False
                state["live_raw"] = None
                state["err"] = None
                _kick_worker(state["scan_seq"])
            seq = state["scan_seq"]
            try:
                rescan_btn.configure(state="disabled")
            except Exception:
                ignored()
            if not state["candidates"] and not state["done"]:
                _populate_cards([], [], is_scanning_placeholder=True)
            elif state["candidates"] and not state["done"]:
                _render_cards()
            if state["done"]:
                _apply_finished_scan(seq)
            else:
                dlg.after(5, lambda s=seq: _poll_scan(s))

        if init_cands and not state["done"]:
            _populate_cards(init_cands, init_blks)
        _start_scan(already_running=True)

        def _ok_sync_and_confirm(event=None):
            if state["done"] and state["applied_seq"] != state["scan_seq"]:
                _apply_finished_scan(state["scan_seq"])
            return _ok(event)

        dlg._confirm_picker = _ok_sync_and_confirm
        dlg._is_scan_applied = lambda: state["applied_seq"] == state["scan_seq"]

        dlg.bind("<Up>", lambda _e: _select(max(0, state["sel_idx"] - 1), user_action=True))
        dlg.bind("<Down>", lambda _e: _select(min(max(0, len(state["candidates"]) - 1), state["sel_idx"] + 1), user_action=True))
        dlg.bind("<Return>", _ok_sync_and_confirm)
        dlg.bind("<Escape>", _cancel)
        dlg.wait_window()
        return result["drive"]

    def on_clone_click(self):
        if self._refuse_if_busy(True):
            return
        src_device, src_label = self._selected_drive_device_only()
        if not src_device:
            messagebox.showwarning(
                "No drive",
                "Please select a source drive first" if not self.selected_drive else
                "Couldn't determine the physical disk for the selected drive.",
            )
            return

        src_drive = dict(self.selected_drive or {})
        dest_drive = self._pick_destination_drive(src_drive)
        if not dest_drive:
            return
        dest_drive = dict(dest_drive)

        dst_device_quick = (
            dest_drive.get("disk_num", "") if IS_WINDOWS else dest_drive.get("device", "")
        )
        dst_label = dest_drive.get("label") or dst_device_quick or "the destination drive"
        if not dst_device_quick:
            messagebox.showerror("Clone drive",
                                  "Couldn't determine the physical disk for that drive.")
            return

        def _probe_clone():
            src_dev_res, src_bytes, src_lbl_res = self._selected_drive_device_and_size()
            if IS_WINDOWS:
                dst_device = dest_drive.get("disk_num", "")
                dst_bytes = _windows_disk_total_bytes(dst_device) if dst_device else 0
                id_prot = _windows_disk_identity_and_protection(int(dst_device)) if str(dst_device).isdigit() else None
            else:
                dst_device = dest_drive.get("device", "")
                dst_bytes = _linux_disk_total_bytes(dst_device) if dst_device else 0
                id_prot = None
            findings = self._systems_scan_sync(dest_drive)
            return {
                "src_device": src_dev_res or src_device,
                "src_bytes": src_bytes,
                "src_label": src_lbl_res or src_label,
                "dst_device": dst_device,
                "dst_bytes": dst_bytes,
                "findings": findings,
                "id_prot": id_prot,
            }

        def _after_probe(res):
            s_device = res["src_device"]
            src_bytes = res["src_bytes"]
            s_label = res["src_label"]
            dst_device = res["dst_device"]
            dst_bytes = res["dst_bytes"]
            findings = res["findings"]

            if not dst_device:
                messagebox.showerror("Clone drive",
                                      "Couldn't determine the physical disk for that drive.")
                return

            fast_clone = bool(getattr(self, "fast_clone_var", None) and self.fast_clone_var.get())
            src_has_ventoy = bool(src_drive.get("has_ventoy") or src_drive.get("has_yumi") or src_drive.get("prepared"))
            src_fs_upper = str(src_drive.get("fs") or "").upper()
            src_has_fs = bool(src_drive.get("path")) and src_fs_upper not in ("", "RAW", "?")
            used_gb = float(src_drive.get("used_gb") or 0.0)
            if src_bytes and dst_bytes and dst_bytes < src_bytes:
                if fast_clone and (src_has_ventoy or src_has_fs) and used_gb * (1024**3) < max(0, dst_bytes - 128 * 1024 * 1024):
                    pass
                else:
                    if not messagebox.askyesno(
                        "Destination is smaller",
                        f"{dst_label} ({dst_bytes / (1024**3):.1f} GB) is smaller than "
                        f"{s_label} ({src_bytes / (1024**3):.1f} GB). The clone will be "
                        "truncated at the end of the destination drive and may not boot "
                        "or mount correctly.\n\nContinue anyway?",
                        icon="warning",
                    ):
                        return

            if fast_clone and (src_has_ventoy or src_has_fs):
                total_txt = f"{src_bytes / (1024**3):.1f} GB" if src_bytes else "unknown size"
                if used_gb > 0:
                    size_txt = f"{used_gb:.2f} GB used of {total_txt} — Fast Clone: files only"
                else:
                    size_txt = f"used files only of {total_txt} — Fast Clone"
            else:
                size_txt = f"{src_bytes / (1024**3):.1f} GB" if src_bytes else "unknown size"
            sys_txt = "\n".join(systems_warning_lines(findings)).replace("This drive", dst_label, 1)
            if any(f.get("system") for f in findings):
                sys_txt += "\n" + systems_erase_sentence(findings)
            if not messagebox.askyesno(
                "Clone drive - this erases the destination",
                (sys_txt + "\n\n" if sys_txt else "") +
                f"Clone {s_label} ({size_txt})\nonto {dst_label}?\n\n"
                f"This permanently erases {disk_erase_words(dest_drive, drive_mounted_roots(dest_drive))}, "
                "and replaces it with the source drive's contents. This cannot be undone."
                "\n\nContinue?",
                icon="warning",
            ):
                return
            if not self._confirm_systems_typed(dest_drive, findings, f"copy {s_label} onto it"):
                return

            expected_serial = ""
            if IS_WINDOWS and str(dst_device).isdigit():
                confirmed, expected_serial = self._confirm_exact_drive_windows(
                    int(dst_device), dst_bytes / (1024**3) if dst_bytes else 0,
                    f"clone {s_label} onto this drive",
                    data_loss_warning=(f"EVERYTHING ON DISK {dst_device} WILL BE PERMANENTLY "
                                       "ERASED, INCLUDING ANY OTHER VOLUMES OR PARTITIONS ON IT, "
                                       "AND OVERWRITTEN WITH THE SOURCE DRIVE'S CONTENTS. THIS "
                                       "CANNOT BE UNDONE."),
                    silent_if_usb=True,
                    preloaded_identity_prot=res["id_prot"])
                if not confirmed:
                    return

            is_dry_clone = bool(getattr(self, "tools_dry_run_var", None) and self.tools_dry_run_var.get())
            self._start_job(run_clone_drive, {
                "srcDevice": s_device, "dstDevice": dst_device,
                "srcBytes": src_bytes, "dstBytes": dst_bytes,
                "srcPath": src_drive.get("path", ""),
                "srcHasVentoy": src_has_ventoy,
                "srcFs": src_drive.get("fs", "EXFAT"),
                "srcLabel": src_drive.get("label", "YUMI"),
                "fastClone": fast_clone,
                "dstLetters": dest_drive.get("letters", []),
                "dstRemovable": dest_drive.get("removable", True),
                "verify": self.verify_clone_var.get(),
                "dry_run": is_dry_clone,
                "expectedSerial": expected_serial,
                "dstFingerprint": self._fp_for_device(dst_device, dest_drive),
                "dstBlocked": _clone_dest_blocked_reason(dest_drive),
            }, title=("Previewing drive clone (Dry Run)…" if is_dry_clone else "Cloning drive…"),
               on_done=lambda: (self._refresh_drives_and_status(), self._refresh_tools_audit_history()),
               cancelable=True)

        self._run_bg_action("Inspecting source and destination drives…", _probe_clone, _after_probe)

