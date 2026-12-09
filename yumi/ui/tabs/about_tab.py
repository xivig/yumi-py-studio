"""AboutTabMixin extracted from legacy monolithic yumi_gui.py."""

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
    GITHUB_REPO,
    PENDRIVELINUX_OS_URL,
    REPO_DESCRIPTION,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_URL,
)
from yumi.ui.widgets import *  # noqa: F401,F403
from yumi.ui.dialogs import *  # noqa: F401,F403
from yumi.ui.system_helpers import (
    _fetch_latest_version,
    _open_url,
    _parse_version,
    _relaunch_app,
    apply_downloaded_update,
    current_packaged_executable,
    download_verified_update,
    fetch_latest_release,
)


class AboutTabMixin:
    def _build_about_panel(self):
        f = self.panels["about"]

        hdr = tk.Frame(f, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(hdr, text="About & Settings", bg=C["bg"], fg=C["text"],
                 font=UF(13, "bold")).pack(side="left")
        divider(f).pack(fill="x", padx=18, pady=(10, 0))

        _scroll_outer, canvas, inner, _sync_scroll = _make_scrollable_container(f, bg=C["bg"])

        outer = tk.Frame(inner, bg=C["bg"])
        outer.pack(fill="both", expand=True, padx=18, pady=12)

        def make_about_card(title: str):
            c_outer = RoundedCard(outer, bg=C["panel"], border=C["border"],
                                  outer_bg=C["bg"], radius=scaled(10), pad=4)
            c_outer.pack(fill="x", pady=(0, 10))
            c = c_outer.body
            tk.Label(c, text=title, bg=C["panel"], fg=C["text"],
                     font=UF(10, "bold"), anchor="w").pack(fill="x", padx=14, pady=(10, 4))
            return c

        # ── Overview & Quick Start Card ──────────────────────────────────────
        ov = make_about_card("YUMI Py Studio - Universal Multiboot USB Creator")
        tk.Label(ov,
                 text=REPO_DESCRIPTION,
                 bg=C["panel"], fg=C["text"], font=UF(9, "bold"),
                 justify="left", anchor="w", wraplength=540).pack(fill="x", padx=14, pady=(0, 6))

        tk.Label(ov,
                 text="YUMI is a cross-platform tool for creating multiboot USB drives powered by "
                      "Ventoy and PendriveLinux. It supports persistence files, Windows-on-VHD, "
                      "verified ISO auto-downloads, Drive Tools (backup/restore/clone/wipe), QEMU "
                      "test booting, and authenticated LAN Share. Original YUMI Py design is "
                      "credited to the YUMI Project (yumiusb.com).",
                 bg=C["panel"], fg=C["muted"], font=UF(9),
                 justify="left", anchor="w", wraplength=540).pack(fill="x", padx=14, pady=(0, 8))

        tk.Label(ov, text="Quick steps to add distributions:",
                 bg=C["panel"], fg=C["muted"], font=UF(9),
                 justify="left", anchor="w").pack(fill="x", padx=14, pady=(0, 4))

        for step in (
            "1.  Select a USB drive from the sidebar",
            "2.  Choose a distro from the list",
            "3.  Browse to the ISO on your computer (optionally set a persistence file size)",
            '4.  Click "Add to USB Drive"',
        ):
            tk.Label(ov, text=step, bg=C["panel"], fg=C["text"],
                     font=UF(9), justify="left", anchor="w",
                     wraplength=540).pack(fill="x", padx=20, pady=1)

        links_row = tk.Frame(ov, bg=C["panel"])
        links_row.pack(fill="x", padx=14, pady=(10, 12))
        tk.Label(links_row, text="GitHub:", bg=C["panel"], fg=C["muted"],
                 font=UF(9)).pack(side="left")
        tk.Button(
            links_row, text=GITHUB_REPO,
            bg=C["panel"], fg=C["accent"],
            activebackground=C["panel2"], activeforeground=C["accent2"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            font=UF(9, "underline"),
            command=lambda: _open_url(f"https://github.com/{GITHUB_REPO}"),
        ).pack(side="left", padx=(4, 14))
        tk.Label(links_row, text="Upstream:", bg=C["panel"], fg=C["muted"],
                 font=UF(9)).pack(side="left")
        tk.Button(
            links_row, text="yumiusb.com/yumi_py/",
            bg=C["panel"], fg=C["accent"],
            activebackground=C["panel2"], activeforeground=C["accent2"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            font=UF(9, "underline"),
            command=lambda: _open_url("https://yumiusb.com/yumi_py/"),
        ).pack(side="left", padx=(4, 14))
        tk.Label(links_row, text="Enjoying YUMI?", bg=C["panel"], fg=C["muted"],
                 font=UF(9)).pack(side="left")
        tk.Button(
            links_row, text="Support us",
            bg=C["panel"], fg=C["accent"],
            activebackground=C["panel2"], activeforeground=C["accent2"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            font=UF(9, "underline"),
            command=lambda: _open_url("https://yumiusb.com/donate/"),
        ).pack(side="left", padx=(4, 0))

        # ── Privileges Card ──────────────────────────────────────────────────
        priv = make_about_card("Administrator / Root Privileges")
        tk.Label(priv, text="Running as Administrator / root is required for:",
                 bg=C["panel"], fg=C["muted"], font=UF(9), anchor="w").pack(fill="x", padx=14)

        if IS_WINDOWS:
            admin_steps = (
                "• Preparing (installing/updating) the YUMI bootloader on the drive",
                "• Installing distros and creating persistence files",
            )
            how = ("Right-click yumi_py.exe → Run as administrator, "
                   "or the app will prompt for UAC elevation automatically.")
        else:
            admin_steps = (
                "• Preparing (installing/updating) the YUMI bootloader on the drive",
                "• Mounting drives and creating persistence files",
            )
            how = (
                "The app will attempt to elevate automatically using sudo or pkexec. "
                "If prompted, enter your password in the terminal. "
                "To avoid repeated prompts, launch directly as root: sudo ./yumi_py"
            )

        for step in admin_steps:
            tk.Label(priv, text=step, bg=C["panel"], fg=C["text"],
                     font=UF(9), justify="left", anchor="w",
                     wraplength=540).pack(fill="x", padx=20, pady=1)

        tk.Label(priv, text=how, bg=C["panel"], fg=C["muted"],
                 font=UF(9, "italic"), justify="left", anchor="w",
                 wraplength=540).pack(fill="x", padx=14, pady=(6, 12))

        # ── Appearance & Boot Menu Card ──────────────────────────────────────
        app_card = make_about_card("Appearance & Boot Menu")
        theme_row = tk.Frame(app_card, bg=C["panel"])
        theme_row.pack(fill="x", padx=14, pady=(2, 8))
        tk.Label(theme_row, text="App Theme:", bg=C["panel"], fg=C["muted"],
                 font=UF(9), width=14, anchor="w").pack(side="left")
        other = "Light" if THEME == "dark" else "Dark"
        styled_button(theme_row, f"Switch to {other}", self._toggle_theme, small=True).pack(side="left")
        tk.Label(theme_row, text="(restarts YUMI to apply)", bg=C["panel"], fg=C["muted"],
                 font=UF(9, "italic")).pack(side="left", padx=(8, 0))

        vtheme_row = tk.Frame(app_card, bg=C["panel"])
        vtheme_row.pack(fill="x", padx=14, pady=(0, 12))
        tk.Label(vtheme_row, text="YUMI Boot Menu:", bg=C["panel"], fg=C["muted"],
                 font=UF(9), width=14, anchor="w").pack(side="left")
        custom = get_custom_theme()
        status = "Custom theme saved" if custom else "Using default YUMI theme"
        self._vtheme_status_lbl = tk.Label(
            vtheme_row, text=status, bg=C["panel"], fg=C["text"], font=UF(9, "bold"),
        )
        self._vtheme_status_lbl.pack(side="left")
        styled_button(vtheme_row, "Customize…", self._open_custom_theme_dialog, small=True).pack(
            side="left", padx=(10, 0))
        tk.Label(vtheme_row, text="(applies to future prepares)",
                 bg=C["panel"], fg=C["muted"], font=UF(8, "italic")).pack(side="left", padx=(8, 0))

        # ── Updates, Diagnostics & Licenses Card ─────────────────────────────
        upd_card = make_about_card("Updates, Diagnostics & Licenses")
        ver_row = tk.Frame(upd_card, bg=C["panel"])
        ver_row.pack(fill="x", padx=14, pady=(2, 6))
        tk.Label(ver_row, text=f"Version {APP_VERSION}", bg=C["panel"], fg=C["text"],
                 font=UF(9, "bold")).pack(side="left")
        self._update_check_btn = styled_button(
            ver_row, "Check for Updates",
            command=lambda: self.check_for_updates(manual=True),
            small=True,
        )
        self._update_check_btn.pack(side="left", padx=(12, 0))
        self._about_update_now_btn = styled_button(
            ver_row, "Update Now…",
            command=self._on_update_banner_click,
            success=True, small=True, bold=True,
        )
        self._about_update_status_lbl = tk.Label(
            upd_card, text="", bg=C["panel"], fg=C["success"], font=UF(9, "bold"), anchor="w",
        )
        diag_btn = styled_button(ver_row, "Copy diagnostics", self._on_copy_diagnostics, small=True)
        diag_btn.pack(side="left", padx=(8, 0))
        add_tooltip(diag_btn, "Copy version, system and selected-drive details (and the last log) to the "
                              "clipboard for a bug report.")
        if hasattr(self, "open_diagnostics_dialog"):
            styled_button(ver_row, "Diagnostics Explorer…", self.open_diagnostics_dialog, small=True).pack(side="left", padx=(8, 0))
        if hasattr(self, "open_setup_wizard"):
            styled_button(ver_row, "Setup Wizard…", self.open_setup_wizard, small=True).pack(side="left", padx=(8, 0))
        self._check_updates_var = BooleanVar(value=bool(_SETTINGS.get("check_updates_at_startup", True)))
        self._check_updates_var.trace_add(
            "write", lambda *_a: save_settings(check_updates_at_startup=bool(self._check_updates_var.get())))
        tk.Checkbutton(upd_card, text="Check for a new version when YUMI starts",
                       variable=self._check_updates_var, bg=C["panel"], fg=C["text"],
                       activebackground=C["panel"], activeforeground=C["text"],
                       selectcolor=C["panel2"], font=UF(9), bd=0, highlightthickness=0,
                       cursor="hand2", anchor="w").pack(anchor="w", padx=14, pady=(2, 8))

        lic_row = tk.Frame(upd_card, bg=C["panel"])
        lic_row.pack(fill="x", padx=14, pady=(0, 12))
        tk.Label(lic_row, text="Licenses:", bg=C["panel"], fg=C["muted"],
                 font=UF(9)).pack(side="left")
        for _label, _fname in (("YUMI license", "YUMI-Copying.txt"),
                               ("Third-party notices", "THIRD_PARTY_NOTICES.txt")):
            if (BASE_DIR / _fname).exists():
                styled_button(
                    lic_row, _label,
                    command=lambda n=_fname: self._show_text_file(BASE_DIR / n, n),
                    small=True,
                ).pack(side="left", padx=(8, 0))

    def _show_text_file(self, path, title):
        """Read-only viewer for a bundled text file (rendered in-app rather than
        handed to an external opener - same reasoning as the first-run
        disclaimer's license viewer: under sudo/pkexec the bundled file can
        be unreadable to an unprivileged opener)."""
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            messagebox.showerror(title, f"Could not read {title}:\n{e}")
            return
        win = tk.Toplevel(self)
        _apply_window_chrome(win)
        win.title(title)
        win.configure(bg=C["bg"])
        win.geometry(f"{scaled_window(700)}x{scaled_window(520)}")
        frame = tk.Frame(win, bg=C["panel"], highlightthickness=1,
                         highlightbackground=C["border"])
        frame.pack(fill="both", expand=True, padx=14, pady=(14, 10))
        sb = styled_scrollbar(frame)
        sb.pack(side="right", fill="y")
        txt = tk.Text(frame, wrap="word", bg=C["panel"], fg=C["text"], font=MF(9),
                      yscrollcommand=sb.set, relief="flat", bd=0, padx=12, pady=12)
        txt.insert("1.0", text)
        txt.configure(state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        sb.configure(command=txt.yview)
        styled_button(win, "Close", win.destroy).pack(pady=(0, 12))
        win.transient(self)

    def _open_custom_theme_dialog(self):
        CustomThemeDialog(self, on_saved=self._refresh_vtheme_status)

    def _refresh_vtheme_status(self):
        custom = get_custom_theme()
        self._vtheme_status_lbl.configure(
            text="Custom theme saved" if custom else "Using default YUMI theme"
        )

    def _toggle_theme(self, target_theme: Optional[str] = None):
        new_theme = target_theme or ("light" if THEME == "dark" else "dark")
        if new_theme == THEME:
            return
        busy = (self._job_queue is not None
                or getattr(self, "_autodl_active", False)
                or getattr(self, "_lanshare_proc", None) is not None)
        if busy and not messagebox.askyesno(
            "Switch theme",
            f"Switch to the {new_theme} theme?\n\n"
            "YUMI needs to restart to apply it - active transfers or "
            "unsaved progress will be stopped.",
        ):
            return
        save_settings(theme=new_theme)
        try:
            self.update_idletasks()
            self.withdraw()
        except Exception:
            ignored()
        _relaunch_app()

    def check_for_updates(self, manual: bool = False):
        """Check GitHub Releases for a newer YUMI Py Studio release.

        manual=True: always displays up-to-date or error dialogs.
        manual=False (startup check): stays silent when current/offline, and
        surfaces an in-app header pill + toast + optional modal when a newer
        release is found.
        """
        if manual and hasattr(self, "_update_check_btn"):
            self._update_check_btn.configure(state="disabled", text="Checking…")

        def worker():
            rel = fetch_latest_release()
            if not rel:
                ver = _fetch_latest_version()
                if ver:
                    rel = {
                        "version": ver,
                        "tag": f"v{ver.lstrip('vV')}",
                        "html_url": UPDATE_DOWNLOAD_URL,
                        "notes": "",
                        "asset_name": "",
                        "asset_url": "",
                        "asset_size": 0,
                        "checksum_url": "",
                    }
            self._post_ui(self._on_update_check_result, rel, manual)

        threading.Thread(target=worker, daemon=True).start()

    def _show_update_notification(self, release_info: dict, toast: bool = True) -> None:
        """Display persistent header pill & About card badge when an update is available."""
        self._latest_release_info = release_info
        ver = str(release_info.get("version") or "")
        if hasattr(self, "_update_banner_btn"):
            try:
                self._update_banner_btn.configure(text=f"⬆ Update v{ver}")
                if not self._update_banner_btn.winfo_manager():
                    self._update_banner_btn.pack(side="right", padx=(6, 0))
            except Exception:
                ignored()
        if hasattr(self, "_about_update_status_lbl"):
            try:
                self._about_update_status_lbl.configure(
                    text=f"New version available: v{ver} (current: v{APP_VERSION})",
                )
                if not self._about_update_status_lbl.winfo_manager():
                    self._about_update_status_lbl.pack(fill="x", padx=14, pady=(0, 4))
            except Exception:
                ignored()
        if hasattr(self, "_about_update_now_btn"):
            try:
                if not self._about_update_now_btn.winfo_manager():
                    self._about_update_now_btn.pack(side="left", padx=(8, 0))
            except Exception:
                ignored()
        if toast and hasattr(self, "_show_toast"):
            try:
                self._show_toast(
                    f"YUMI Py Studio v{ver} is available — click '⬆ Update v{ver}' to review & install.",
                    kind="success",
                )
            except Exception:
                ignored()

    def _on_update_banner_click(self):
        if self._latest_release_info:
            self._open_update_dialog(self._latest_release_info)
        else:
            self.check_for_updates(manual=True)

    def _on_update_check_result(self, release_info, manual: bool):
        if manual and hasattr(self, "_update_check_btn"):
            self._update_check_btn.configure(state="normal", text="Check for Updates")

        # Backwards-compat if anything invokes _on_update_check_result with a bare str
        if isinstance(release_info, str):
            release_info = (
                {
                    "version": release_info,
                    "tag": f"v{release_info.lstrip('vV')}",
                    "html_url": UPDATE_DOWNLOAD_URL,
                    "notes": "",
                    "asset_name": "",
                    "asset_url": "",
                    "asset_size": 0,
                    "checksum_url": "",
                }
                if release_info
                else None
            )

        latest = str((release_info or {}).get("version") or "")
        if not latest:
            if manual:
                messagebox.showwarning(
                    "Update check failed",
                    "Could not check for the latest release.\n\n"
                    "Please check your internet connection and try again.",
                )
            return

        if _parse_version(latest) <= _parse_version(APP_VERSION):
            if manual:
                messagebox.showinfo(
                    "Up to date",
                    f"You're currently using the most recent version of YUMI Py Studio "
                    f"({APP_VERSION}).",
                )
            return

        self._show_update_notification(release_info, toast=(not manual))

        if not manual:
            # Show the modal prompt at most once per version, never while a job is active
            # (the persistent top-bar notification pill remains clickable regardless).
            if load_settings().get("update_prompted_version") == latest:
                return
            if self._busy_message(False):
                return
            save_settings(update_prompted_version=latest)

        self._open_update_dialog(release_info)

    def _open_update_dialog(self, release_info: dict):
        """Show update details and provide verified one-click download/install or browser link."""
        latest = str(release_info.get("version") or "")
        html_url = str(release_info.get("html_url") or UPDATE_DOWNLOAD_URL)
        asset_name = str(release_info.get("asset_name") or "")
        asset_url = str(release_info.get("asset_url") or "")
        checksum_url = str(release_info.get("checksum_url") or "")
        notes = str(release_info.get("notes") or "").strip()
        pkg_exe = current_packaged_executable()

        win = tk.Toplevel(self)
        win.title(f"YUMI Py Studio Update — v{latest}")
        win.configure(bg=C["bg"])
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)

        card = tk.Frame(win, bg=C["panel"], highlightbackground=C["border"], highlightthickness=1)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        tk.Label(
            card,
            text=f"Update Available: v{latest}",
            bg=C["panel"], fg=C["text"], font=UF(12, "bold"), anchor="w",
        ).pack(fill="x", padx=16, pady=(14, 4))

        tk.Label(
            card,
            text=f"Installed: v{APP_VERSION}    →    Latest: v{latest}",
            bg=C["panel"], fg=C["success"], font=UF(9, "bold"), anchor="w",
        ).pack(fill="x", padx=16, pady=(0, 8))

        if asset_name and checksum_url:
            pkg_note = (
                f"Package: {asset_name} (SHA-256 verified via SHA256SUMS.txt)\n"
                + ("Click 'Download & Install' to apply the update and restart."
                   if pkg_exe else
                   "Running from source — click 'Download Binary' to save the verified build, "
                   "or run 'git pull' to update your source tree.")
            )
        elif asset_name:
            pkg_note = f"Package: {asset_name} (release page: {html_url})"
        else:
            pkg_note = f"Open the GitHub Release page to download v{latest}."

        tk.Label(
            card, text=pkg_note, bg=C["panel"], fg=C["muted"], font=UF(9),
            justify="left", anchor="w", wraplength=480,
        ).pack(fill="x", padx=16, pady=(0, 8))

        if notes:
            preview = "\n".join(notes.splitlines()[:8])
            if len(notes.splitlines()) > 8 or len(preview) > 500:
                preview = preview[:500].rstrip() + "…"
            notes_box = tk.Text(
                card, height=7, width=60, wrap="word",
                bg=C["panel2"], fg=C["text"], bd=0, highlightthickness=1,
                highlightbackground=C["border"], font=UF(8), padx=10, pady=8,
            )
            notes_box.insert("1.0", preview)
            notes_box.configure(state="disabled")
            notes_box.pack(fill="x", padx=16, pady=(0, 10))

        prog_lbl = tk.Label(card, text="", bg=C["panel"], fg=C["muted"], font=UF(8), anchor="w")
        prog_bar = ttk.Progressbar(card, mode="determinate", maximum=100)

        btn_row = tk.Frame(card, bg=C["panel"])
        btn_row.pack(fill="x", padx=16, pady=(6, 14))

        def _open_page():
            _open_url(html_url)
            win.destroy()

        def _start_download():
            install_btn.configure(state="disabled", text="Downloading…")
            open_btn.configure(state="disabled")
            later_btn.configure(state="disabled")
            prog_lbl.configure(text=f"Fetching SHA256SUMS.txt & {asset_name}…", fg=C["muted"])
            prog_lbl.pack(fill="x", padx=16, pady=(2, 2))
            prog_bar.pack(fill="x", padx=16, pady=(0, 8))

            def _on_prog(recv: int, total: int):
                pct = int((recv * 100) / max(1, total))
                self._post_ui(
                    lambda p=pct, r=recv: (
                        prog_bar.configure(value=min(100, p)),
                        prog_lbl.configure(text=f"Downloading {asset_name} ({r / 1048576:.1f} MiB)…"),
                    )
                )

            def _worker():
                try:
                    dest_dir = pkg_exe.parent if pkg_exe else (Path.home() / "Downloads")
                    res = download_verified_update(
                        release_info,
                        dest_dir=dest_dir,
                        progress_cb=_on_prog,
                        require_checksum=bool(checksum_url),
                    )
                    if pkg_exe is not None:
                        applied = apply_downloaded_update(res["path"], target_exe=pkg_exe, relaunch=True)
                    else:
                        applied = {"mode": "downloaded_only", "path": str(res["path"]), "restarting": False}

                    def _done_ui():
                        if applied.get("restarting"):
                            win.destroy()
                            self.after(200, self.destroy)
                        else:
                            prog_bar.configure(value=100)
                            prog_lbl.configure(
                                text=f"Verified & saved to {applied['path']}",
                                fg=C["success"],
                            )
                            open_btn.configure(state="normal")
                            later_btn.configure(state="normal", text="Close")

                    self._post_ui(_done_ui)
                except Exception as exc:
                    err_txt = str(exc)

                    def _err_ui():
                        prog_lbl.configure(text=f"Update failed: {err_txt}", fg=C["danger"])
                        install_btn.configure(
                            state="normal",
                            text="Download & Install" if pkg_exe else "Download Binary",
                        )
                        open_btn.configure(state="normal")
                        later_btn.configure(state="normal")

                    self._post_ui(_err_ui)

            threading.Thread(target=_worker, daemon=True).start()

        later_btn = styled_button(btn_row, "Later", win.destroy, small=True)
        later_btn.pack(side="right")
        open_btn = styled_button(btn_row, "Open Release Page", _open_page, small=True)
        open_btn.pack(side="right", padx=(0, 8))

        can_direct_download = bool(asset_url and checksum_url)
        install_label = "Download & Install" if pkg_exe else "Download Binary"
        install_btn = styled_button(btn_row, install_label, _start_download, success=True, small=True, bold=True)
        if can_direct_download:
            install_btn.pack(side="right", padx=(0, 8))

        win.update_idletasks()
        x = self.winfo_rootx() + max(20, (self.winfo_width() - win.winfo_width()) // 2)
        y = self.winfo_rooty() + max(20, (self.winfo_height() - win.winfo_height()) // 2)
        win.geometry(f"+{x}+{y}")

