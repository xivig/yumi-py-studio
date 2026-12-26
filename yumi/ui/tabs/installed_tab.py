"""InstalledTabMixin extracted from legacy monolithic yumi_gui.py."""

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


class InstalledTabMixin:
    def _build_installed_panel(self):
        f = self.panels["installed"]
        hdr = tk.Frame(f, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 0))
        hdr_txt = tk.Frame(hdr, bg=C["bg"])
        hdr_txt.pack(side="left", fill="x", expand=True)
        tk.Label(hdr_txt, text="Installed on Drive", bg=C["bg"], fg=C["text"],
                 font=UF(13, "bold")).pack(anchor="w")
        tk.Label(hdr_txt, text="Manage, test boot in QEMU, or remove images on the selected drive.",
                 bg=C["bg"], fg=C["muted"], font=UF(9)).pack(anchor="w", pady=(1, 0))
        styled_button(hdr, "Refresh", self.refresh_installed, small=True, icon="arrow-repeat").pack(side="right", anchor="n")

        tools = tk.Frame(f, bg=C["bg"])
        tools.pack(fill="x", padx=18, pady=(10, 0))
        tk.Label(tools, text="Search", bg=C["bg"], fg=C["muted"],
                 font=UF(9)).pack(side="left", padx=(0, 6))
        self.installed_search_var = StringVar()
        inst_search_card = RoundedCard(
            tools, bg=C["entry_bg"], border=C["border"],
            outer_bg=C["bg"], radius=scaled(9), padx=4, pady=0, pad=1,
        )
        inst_search_card.pack(side="left")
        inst_sc = tk.Canvas(inst_search_card.body, width=scaled(16), height=scaled(16),
                            bg=C["entry_bg"], highlightthickness=0, bd=0)
        inst_sc.pack(side="left", padx=(6, 4))
        draw_bs_icon(inst_sc, "search", C["muted"], size=scaled(14))
        ent = tk.Entry(
            inst_search_card.body, textvariable=self.installed_search_var, width=22,
            bg=C["entry_bg"], fg=C["text"], insertbackground=C["text"],
            relief="flat", bd=0, font=UF(9),
        )
        ent.pack(side="left", ipady=4, ipadx=4)
        ent.bind("<FocusIn>", lambda _e: inst_search_card.set_colors(border=C["accent"]))
        ent.bind("<FocusOut>", lambda _e: inst_search_card.set_colors(border=C["border"]))
        self.installed_search_entry = ent
        self._search_clear = tk.Label(tools, text="\u2715", bg=C["bg"], fg=C["muted"],
                                      font=UF(9), cursor="hand2", padx=6)
        self._search_clear.bind("<Button-1>", lambda e: self.installed_search_var.set(""))
        ent.bind("<Escape>", lambda e: self.installed_search_var.set(""))
        self._search_count = tk.Label(tools, text="", bg=C["bg"], fg=C["muted"], font=UF(9))
        self._search_count.pack(side="left", padx=(6, 0))
        self._search_after = None
        self.installed_search_var.trace_add("write", lambda *a: self._on_installed_search())
        add_tooltip(ent, "Type part of a name or folder to show only matching items.")

        self._sort_labels = dict(INSTALLED_SORTS)
        saved = _SETTINGS.get("installed_sort", "name")
        self._installed_sort = saved if saved in self._sort_labels else "name"
        self.installed_sort_var = StringVar(value=self._sort_labels[self._installed_sort])
        sort_combo = ttk.Combobox(tools, textvariable=self.installed_sort_var, state="readonly",
                                  values=list(self._sort_labels.values()),
                                  width=max(len(v) for v in self._sort_labels.values()))
        sort_combo.pack(side="right")
        sort_combo.bind("<<ComboboxSelected>>", self._on_installed_sort)
        tk.Label(tools, text="Sort by", bg=C["bg"], fg=C["muted"],
                 font=UF(9)).pack(side="right", padx=(0, 6))
        divider(f).pack(fill="x", padx=18, pady=(10, 0))
        self.installed_frame = tk.Frame(f, bg=C["bg"])
        self.installed_frame.pack(fill="both", expand=True, padx=18, pady=10)
        tk.Label(self.installed_frame, text="Select a drive to see installed ISOs.",
                 bg=C["bg"], fg=C["muted"], font=UF(10)).pack(pady=30)

    def _refresh_installed_after_change(self):
        """Use after a job that modified the drive (install/remove) so the
        cached _installed list (and Ready/used-space status) reflects the
        change asynchronously without freezing the UI thread."""
        d = self.selected_drive
        if d:
            self._refresh_drive_data_async(d)
        else:
            self.refresh_installed()

    def _on_installed_search(self):
        """Redraw shortly after typing stops (the rows are rebuilt each time)."""
        q = self.installed_search_var.get().strip()
        if q:
            if not self._search_clear.winfo_manager():
                self._search_clear.pack(side="left", before=self._search_count)
        else:
            self._search_clear.pack_forget()
        if self._search_after is not None:
            try:
                self.after_cancel(self._search_after)
            except Exception:
                ignored()
        self._search_after = self.after(150, self._search_redraw)

    def _search_redraw(self):
        self._search_after = None
        self.refresh_installed()

    def _set_search_count(self, shown: int, total: int):
        q = self.installed_search_var.get().strip() if hasattr(self, "installed_search_var") else ""
        if not hasattr(self, "_search_count"):
            return
        self._search_count.configure(
            text="" if not q or not total else (f"{shown} of {total}" if shown else "No matches"))

    def _on_installed_sort(self, event=None):
        label = self.installed_sort_var.get()
        mode = next((k for k, v in self._sort_labels.items() if v == label), "name")
        if mode == self._installed_sort:
            return
        self._installed_sort = mode
        _SETTINGS["installed_sort"] = mode
        save_settings(installed_sort=mode)
        self.refresh_installed()

    def refresh_installed(self):
        for widget in self.installed_frame.winfo_children():
            widget.destroy()
        self._set_search_count(0, 0)

        d = self.selected_drive
        try:
            self._refresh_distro_ticks(d)
        except Exception:
            ignored()
        def _empty_state(msg: str):
            card = RoundedCard(
                self.installed_frame, bg=C["panel"], border=C["border"],
                outer_bg=C["bg"], radius=scaled(10), padx=scaled(16), pady=scaled(24),
            )
            card.pack(fill="x", pady=(10, 0))
            tk.Label(card.body, text=msg, bg=C["panel"], fg=C["muted"],
                     font=UF(10)).pack(fill="x")

        if not d:
            _empty_state("Select a drive on the left to see installed ISOs.")
            return

        details = d.get("_installed")
        if details is None:
            _empty_state("Drive not mounted or not accessible.")
            return

        if not details:
            _empty_state("No ISOs installed on this drive yet — pick one in the Create tab.")
            return

        query = self.installed_search_var.get() if hasattr(self, "installed_search_var") else ""
        shown = filter_installed(sort_installed(details, getattr(self, "_installed_sort", "name")),
                                 query)
        self._set_search_count(len(shown), len(details))
        if not shown:
            _empty_state("Nothing here matches your search.")
            return

        name_labels: list[tk.Label] = []

        def _on_installed_resize(width_px: int):
            wrap = max(80, width_px - scaled(24))
            for lbl in name_labels:
                if lbl.winfo_exists():
                    lbl.configure(wraplength=wrap)

        _inst_outer, canvas, inner, _sync_inst_scroll = _make_scrollable_container(
            self.installed_frame, bg=C["bg"], on_resize=_on_installed_resize)

        drive_path = Path(d.get("path") or d.get("device", ""))

        for item in shown:
            cat   = item["category"]
            fname = item["filename"]
            entry = item["installedLine"]
            icon  = CAT_ICONS.get(cat, "\u25cb")
            cat_c = CAT_COLORS.get(cat, C["accent"])
            row   = tk.Frame(inner, bg=C["panel"],
                             highlightthickness=1, highlightbackground=C["border"])
            row.pack(fill="x", pady=3)
            tk.Frame(row, bg=cat_c, width=4).pack(side="left", fill="y")
            row_body = tk.Frame(row, bg=C["panel"])
            row_body.pack(side="left", fill="both", expand=True, pady=8)

            # ── Top line: icon + filename (+ persist pill), category pill ───
            top = tk.Frame(row_body, bg=C["panel"])
            top.pack(fill="x", padx=12)

            label_text = f"{icon}  {fname}"
            tk.Label(top, text=cat, bg=C["panel2"], fg=C["muted"],
                     font=UF(8, "bold"), padx=7, pady=1).pack(side="right", padx=(8, 0))
            if item.get("persist"):
                p_txt = ("💾 Persistence" if IS_WINDOWS else "⊙ Persistence")
                tk.Label(top, text=p_txt, bg=C["success_soft"], fg=C["success"],
                         font=UF(8, "bold"), padx=7, pady=1).pack(side="right", padx=(6, 0))
            name_lbl = tk.Label(top, text=label_text, bg=C["panel"], fg=C["text"],
                                 font=UF(10, "bold"), anchor="w", justify="left")
            name_lbl.pack(side="left", fill="x", expand=True)
            name_labels.append(name_lbl)

            # ── Bottom line: action buttons, right-aligned ───────────────────
            actions = tk.Frame(row_body, bg=C["panel"])
            actions.pack(fill="x", padx=12, pady=(8, 0))

            _rm = self._lockable(styled_button(actions, "✕ Remove",
                          command=lambda e=entry: self.do_remove(e),
                          danger=True, small=True))
            _rm.pack(side="right")
            if getattr(self, "_job_ui_locked", False):
                _rm.configure(state="disabled")

            vm_disk   = yumi_root(drive_path) / cat / f"{Path(fname).stem}.vm.qcow2"
            vm_label  = "💿 Boot HD Image" if _vm_disk_installed(vm_disk) else "🖥 Install to VM"
            styled_button(actions, vm_label,
                          command=lambda it=item: self.on_vm_boot_click(it),
                          small=True).pack(side="right", padx=(0, 6))
            styled_button(actions, "▶ Run in QEMU",
                          command=lambda it=item: self.on_run_qemu_click(it),
                          small=True).pack(side="right", padx=(0, 6))

        # Prime the wraplength/width immediately - <Configure> won't have
        # fired yet on first build, and canvas.winfo_width() is still the
        # 1x1 default until the window has been drawn at least once.
        self.installed_frame.update_idletasks()
        _on_installed_resize(max(200, canvas.winfo_width()))
        _sync_inst_scroll()

    def _vm_options_dialog(self, item: dict, default_cores: int, default_mem: int,
                           vm_exists: bool) -> Optional[dict]:
        """Same shape as _boot_options_dialog, for the persistent
        Install-to-VM flow: adds a disk-size field (only meaningful while
        creating a fresh .vm.qcow2) and, when one already exists for this
        ISO, a way to discard it and reinstall instead of always silently
        resuming it."""
        dlg = Toplevel(self)
        _apply_window_chrome(dlg)
        dlg.title(f"VM Options - {item['filename']}")
        dlg.configure(bg=C["bg"])
        dlg.resizable(False, False)
        dlg.grab_set()

        body = tk.Frame(dlg, bg=C["bg"])
        body.pack(padx=20, pady=16, fill="both")

        status_text = ("An existing VM disk was found for this ISO - it "
                       "will boot straight into the installed OS." if vm_exists else
                       "No completed VM install found for this ISO (or one "
                       "was started and left unfinished) - a fresh disk "
                       "will be created and the installer will boot from "
                       "the ISO.")
        tk.Label(body, text=status_text, bg=C["bg"], fg=C["muted"], font=UF(9),
                 wraplength=340, justify="left").pack(fill="x", pady=(0, 10))

        def row(label_text):
            r = tk.Frame(body, bg=C["bg"])
            r.pack(fill="x", pady=5)
            tk.Label(r, text=label_text, bg=C["bg"], fg=C["text"],
                     font=UF(10), width=16, anchor="w").pack(side="left")
            return r

        r0 = row("Disk size (GB):")
        size_var = StringVar(value="40")
        size_entry = styled_entry(r0, textvariable=size_var, width=8)
        size_entry.pack(side="left", ipady=3, ipadx=4)

        reset_var = BooleanVar(value=False)
        if vm_exists:
            size_entry.configure(state="disabled")

            def _on_reset_toggle():
                size_entry.configure(state="normal" if reset_var.get() else "disabled")

            r_reset = tk.Frame(body, bg=C["bg"])
            r_reset.pack(fill="x", pady=(0, 8))
            tk.Checkbutton(r_reset, text="Discard existing VM disk and reinstall from scratch",
                          variable=reset_var, command=_on_reset_toggle,
                          bg=C["bg"], fg=C["text"], activebackground=C["bg"],
                          selectcolor=C["panel2"], bd=0, highlightthickness=0,
                          font=UF(9), cursor="hand2").pack(side="left")

        vga_var = StringVar(value="std")
        r1 = row("Video device:")
        ttk.Combobox(r1, textvariable=vga_var, state="readonly", width=16,
                     values=["std", "virtio-vga", "qxl"]).pack(side="left")

        accel_var = StringVar(value="auto")
        r2 = row("Acceleration:")
        ttk.Combobox(r2, textvariable=accel_var, state="readonly", width=16,
                     values=["auto", "force hardware", "force software"]).pack(side="left")

        fw_var = StringVar(value="auto")
        r_fw = row("Boot firmware:")
        ttk.Combobox(r_fw, textvariable=fw_var, state="readonly", width=16,
                     values=["auto", "bios", "uefi"]).pack(side="left")

        disp_var = StringVar(value="auto")
        r_disp = row("Display:")
        ttk.Combobox(r_disp, textvariable=disp_var, state="readonly", width=16,
                     values=["auto", "gtk", "sdl"]).pack(side="left")

        cores_var = StringVar(value=str(default_cores))
        r3 = row("CPU cores:")
        styled_entry(r3, textvariable=cores_var, width=8).pack(side="left", ipady=3, ipadx=4)

        mem_var = StringVar(value=str(default_mem))
        r4 = row("RAM (MB):")
        styled_entry(r4, textvariable=mem_var, width=10).pack(side="left", ipady=3, ipadx=4)

        result = {"ok": False}

        def _launch(event=None):
            result["ok"] = True
            dlg.destroy()

        def _cancel(event=None):
            dlg.destroy()

        btn_row = tk.Frame(dlg, bg=C["bg"])
        btn_row.pack(fill="x", padx=20, pady=(4, 16))
        styled_button(btn_row, "Launch", _launch, accent=True).pack(side="right")
        styled_button(btn_row, "Cancel", _cancel).pack(side="right", padx=(0, 8))

        dlg.bind("<Return>", _launch)
        dlg.bind("<Escape>", _cancel)
        dlg.wait_window()

        if not result["ok"]:
            return None

        try:
            cores = max(1, int(cores_var.get()))
        except ValueError:
            cores = default_cores
        try:
            mem_mb = max(256, int(mem_var.get()))
        except ValueError:
            mem_mb = default_mem
        try:
            disk_size_gb = max(4, int(size_var.get()))
        except ValueError:
            disk_size_gb = 40

        return {
            "vga":          vga_var.get(),
            "accel_mode":   accel_var.get(),
            "boot_mode":    fw_var.get(),
            "display_mode": disp_var.get(),
            "cores":        cores,
            "mem_mb":       mem_mb,
            "disk_size_gb": disk_size_gb,
            "reset_disk":   reset_var.get(),
        }

    def _boot_options_dialog(self, item: dict, default_cores: int, default_mem: int) -> Optional[dict]:
        """Lets adjustable per-boot QEMU options be tuned instead of hardcoded -
        different ISOs have already needed different video devices/kernel
        params (see: Ubuntu 26.04 vs older releases), so exposing these
        avoids another round of code changes for the next distro quirk."""
        dlg = Toplevel(self)
        _apply_window_chrome(dlg)
        dlg.title(f"Boot Options - {item['filename']}")
        dlg.configure(bg=C["bg"])
        dlg.resizable(False, False)
        dlg.grab_set()

        body = tk.Frame(dlg, bg=C["bg"])
        body.pack(padx=20, pady=16, fill="both")

        def row(label_text):
            r = tk.Frame(body, bg=C["bg"])
            r.pack(fill="x", pady=5)
            tk.Label(r, text=label_text, bg=C["bg"], fg=C["text"],
                     font=UF(10), width=16, anchor="w").pack(side="left")
            return r

        vga_var = StringVar(value="std")
        r1 = row("Video device:")
        ttk.Combobox(r1, textvariable=vga_var, state="readonly", width=16,
                     values=["std", "virtio-vga", "qxl"]).pack(side="left")

        accel_var = StringVar(value="auto")
        r2 = row("Acceleration:")
        ttk.Combobox(r2, textvariable=accel_var, state="readonly", width=16,
                     values=["auto", "force hardware", "force software"]).pack(side="left")

        fw_var = StringVar(value="auto")
        r_fw = row("Boot firmware:")
        ttk.Combobox(r_fw, textvariable=fw_var, state="readonly", width=16,
                     values=["auto", "bios", "uefi"]).pack(side="left")
        add_tooltip(r_fw, "Auto selects Legacy BIOS or UEFI (OVMF) from image headers")

        disp_var = StringVar(value="auto")
        r_disp = row("Display:")
        ttk.Combobox(r_disp, textvariable=disp_var, state="readonly", width=16,
                     values=["auto", "gtk", "sdl"]).pack(side="left")

        cores_var = StringVar(value=str(default_cores))
        r3 = row("CPU cores:")
        styled_entry(r3, textvariable=cores_var, width=8).pack(side="left", ipady=3, ipadx=4)

        mem_var = StringVar(value=str(default_mem))
        r4 = row("RAM (MB):")
        styled_entry(r4, textvariable=mem_var, width=10).pack(side="left", ipady=3, ipadx=4)

        append_var = StringVar(value="")
        r5 = row("Extra kernel params:")
        styled_entry(r5, textvariable=append_var, width=28).pack(side="left", ipady=3, ipadx=4)
        add_tooltip(r5, "Appended to the boot command line, e.g. nomodeset")

        persist_var = BooleanVar(value=bool(item.get("persist")))
        if item.get("persist"):
            r6 = tk.Frame(body, bg=C["bg"])
            r6.pack(fill="x", pady=(8, 0))
            tk.Checkbutton(r6, text="Use persistence file", variable=persist_var,
                          bg=C["bg"], fg=C["text"], activebackground=C["bg"],
                          selectcolor=C["panel2"], bd=0, highlightthickness=0,
                          font=UF(9), cursor="hand2").pack(side="left")

        result = {"ok": False}

        def _launch(event=None):
            result["ok"] = True
            dlg.destroy()

        def _cancel(event=None):
            dlg.destroy()

        btn_row = tk.Frame(dlg, bg=C["bg"])
        btn_row.pack(fill="x", padx=20, pady=(4, 16))
        styled_button(btn_row, "Launch", _launch, accent=True).pack(side="right")
        styled_button(btn_row, "Cancel", _cancel).pack(side="right", padx=(0, 8))

        dlg.bind("<Return>", _launch)
        dlg.bind("<Escape>", _cancel)
        dlg.wait_window()

        if not result["ok"]:
            return None

        try:
            cores = max(1, int(cores_var.get()))
        except ValueError:
            cores = default_cores
        try:
            mem_mb = max(256, int(mem_var.get()))
        except ValueError:
            mem_mb = default_mem

        return {
            "vga":         vga_var.get(),
            "accel_mode":  accel_var.get(),
            "boot_mode":   fw_var.get(),
            "display_mode": disp_var.get(),
            "cores":       cores,
            "mem_mb":      mem_mb,
            "extra_append": append_var.get().strip(),
            "use_persist": persist_var.get(),
        }

    def _ensure_qemu_then(self, drive_path: Path, on_ready):
        """Runs on_ready() once qemu-system-x86_64 is confirmed available
        for drive_path - either right away, or after successfully walking
        the user through the Windows download-and-install flow. Shared by
        Test Boot, Install to VM, and LAN Share."""
        if _find_qemu_binary(drive_path):
            on_ready()
            return
        if IS_WINDOWS:
            if not messagebox.askyesno(
                "QEMU not found",
                "No qemu-system-x86_64 was found on your PATH or on the "
                "selected drive.\n\n"
                f"Download QEMU (~150 MB) and install it to "
                f"{drive_path}\\PortableEMU\\qemu-windows now?",
            ):
                return

            def _resolve_sha():
                import fetch_qemu
                env_allow = os.environ.get("YUMI_ALLOW_UNVERIFIED_QEMU") == "1"
                sha = fetch_qemu.resolve_expected_sha256(PORTABLEEMU_ZIP_URL)
                return sha, env_allow

            def _launch_download(res):
                expected_sha, env_allow = res
                allow_unverified = bool(env_allow)
                if not expected_sha and not allow_unverified:
                    if not messagebox.askyesno(
                        "No published SHA-256 checksum for PortableEMU",
                        "yumiusb.com does not publish a SHA-256 checksum for "
                        "PortableEMU-qemu-windows.zip.\n\n"
                        "If you continue, YUMI Py will still enforce strict ZIP validation "
                        "(blocking path traversal, scripts, and unexpected executables), "
                        "download size limits, Authenticode checks when signed, and atomic installation.\n\n"
                        "Download PortableEMU without a SHA-256 checksum?",
                        icon="warning",
                    ):
                        return
                    allow_unverified = True

                def _on_portableemu_done():
                    # Re-check rather than trust rc: the job already logged
                    # the specific failure reason if any, this just decides
                    # whether to auto-continue into the options dialog.
                    if _find_qemu_binary(drive_path):
                        on_ready()

                self._start_job(run_download_portableemu, {
                    "drive_path": str(drive_path),
                    "volumeId":   self._vol_id_for_path(drive_path),
                    "expected_sha256": expected_sha,
                    "allow_unverified": allow_unverified,
                }, title="Downloading PortableEMU (QEMU)…",
                   on_done=_on_portableemu_done, cancelable=True)

            if hasattr(self, "_run_bg_action"):
                self._run_bg_action("Checking PortableEMU checksum availability…", _resolve_sha, _launch_download)
            else:
                _launch_download(_resolve_sha())
            return
        messagebox.showwarning(
            "QEMU not found",
            "No qemu-system-x86_64 was found on your PATH or on the "
            "selected drive's PortableEMU folder.\n\n" + _qemu_install_hint(),
        )

    def on_run_qemu_click(self, item: dict):
        d = self.selected_drive
        if not d:
            return
        drive_path = Path(d.get("path") or d.get("device", ""))
        cat_dir    = yumi_root(drive_path) / item["category"]
        iso_path   = cat_dir / item["filename"]
        persist_file = (str(cat_dir / item["backendFile"])
                        if item.get("persist") else None)

        if not iso_path.is_file():
            messagebox.showwarning("ISO not found",
                                   f"Couldn't find {iso_path} - is the drive still connected?")
            return

        drive_bytes = int(round(float(d.get("total_gb") or 0) * (1024 ** 3)))

        self._ensure_qemu_then(
            drive_path,
            lambda: self._launch_qemu_boot(
                item, iso_path, drive_path, persist_file, drive_bytes))

    def on_vm_boot_click(self, item: dict):
        d = self.selected_drive
        if not d:
            return
        drive_path = Path(d.get("path") or d.get("device", ""))
        cat_dir    = yumi_root(drive_path) / item["category"]
        iso_path   = cat_dir / item["filename"]

        if not iso_path.is_file():
            messagebox.showwarning("ISO not found",
                                   f"Couldn't find {iso_path} - is the drive still connected?")
            return

        vm_disk = cat_dir / f"{iso_path.stem}.vm.qcow2"
        self._ensure_qemu_then(
            drive_path,
            lambda: self._launch_vm_boot(item, iso_path, drive_path, vm_disk))

    def _launch_vm_boot(self, item: dict, iso_path: Path, drive_path: Path, vm_disk: Path):
        default_cores, default_mem = _cpu_ram_autodetect()
        vm_exists = _vm_disk_installed(vm_disk)
        opts = self._vm_options_dialog(item, default_cores, default_mem, vm_exists)
        if opts is None:
            return

        self._start_job(run_vm_boot_qemu, {
            "iso_path":     str(iso_path),
            "drive_path":   str(drive_path),
            "volumeId":     self._vol_id_for_path(drive_path),
            "vm_disk":      str(vm_disk),
            "reset_disk":   opts["reset_disk"],
            "disk_size_gb": opts["disk_size_gb"],
            "vga":          opts["vga"],
            "accel_mode":   opts["accel_mode"],
            "boot_mode":    opts["boot_mode"],
            "display_mode": opts["display_mode"],
            "cores":        opts["cores"],
            "mem_mb":       opts["mem_mb"],
        }, title=f"{'Installing' if (opts['reset_disk'] or not vm_exists) else 'Booting'} "
                 f"{item['filename']} in a VM…",
           on_done=self.refresh_installed, cancelable=True)

    def _launch_qemu_boot(self, item: dict, iso_path: Path, drive_path: Path,
                          persist_file: Optional[str], drive_bytes: int = 0):
        default_cores, default_mem = _cpu_ram_autodetect()
        opts = self._boot_options_dialog(item, default_cores, default_mem)
        if opts is None:
            return

        self._start_job(run_test_boot_qemu, {
            "iso_path": str(iso_path),
            "drive_path": str(drive_path),
            "drive_bytes": drive_bytes,
            "volumeId": self._vol_id_for_path(drive_path),
            "persist_file": persist_file if opts["use_persist"] else None,
            "vga": opts["vga"],
            "accel_mode": opts["accel_mode"],
            "boot_mode": opts["boot_mode"],
            "display_mode": opts["display_mode"],
            "cores": opts["cores"],
            "mem_mb": opts["mem_mb"],
            "extra_append": opts["extra_append"],
        }, title=f"Booting {item['filename']} in QEMU…", cancelable=True)

    def do_remove(self, entry: str):
        if self._refuse_if_busy(False):
            return
        d = self.selected_drive
        ok = messagebox.askyesno(
            "Confirm removal",
            f"Remove {Path(entry.replace(chr(92), '/')).name} from {drive_volume_name(d)}?\n\n"
            "Only this file (and its persistence file, if it has one) is deleted, and its "
            "entry goes from the boot menu. Your other ISOs and files stay as they are.")
        if not ok:
            return
        drive_path = d.get("path") or d.get("device", "")
        self._start_job(run_remove, {"drive": drive_path, "entry": entry,
                                     "volumeId": (d or {}).get("vol_id")},
                        title=f"Removing {entry}…", on_done=self._refresh_installed_after_change)

