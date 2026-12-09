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
    PENDRIVELINUX_OS_URL,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_URL,
)
from yumi.ui.widgets import *  # noqa: F401,F403
from yumi.ui.dialogs import *  # noqa: F401,F403
from yumi.ui.system_helpers import (
    _fetch_latest_version, _open_url, _parse_version, _relaunch_app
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
        ov = make_about_card("YUMI - Your Universal Multiboot Installer")
        tk.Label(ov,
                 text="YUMI is a tool for creating multiboot USB drives. It provides popular "
                      "Linux distribution info, including homepages and download links. "
                      "The tool allows for persistent file creation for saving changes and "
                      "restoring them on subsequent boots where applicable. ISOs are organised "
                      "into categories on the drive.",
                 bg=C["panel"], fg=C["muted"], font=UF(9),
                 justify="left", anchor="w", wraplength=540).pack(fill="x", padx=14, pady=(0, 8))

        tk.Label(ov, text="This standalone Python GUI is a port of YUMI exFAT. Usage is simple:",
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
        tk.Label(links_row, text="Source:", bg=C["panel"], fg=C["muted"],
                 font=UF(9)).pack(side="left")
        tk.Button(
            links_row, text="yumiusb.com/yumi_py/",
            bg=C["panel"], fg=C["accent"],
            activebackground=C["panel2"], activeforeground=C["accent2"],
            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
            font=UF(9, "underline"),
            command=lambda: _open_url("https://yumiusb.com/yumi_py/"),
        ).pack(side="left", padx=(4, 16))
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
        """Check yumiusb.com for a newer YUMI PY version.

        manual=True (user clicked "Check for Updates"): always reports a
        result, including "you're up to date" and network-failure messages.
        manual=False (silent startup check): stays quiet unless a newer
        version is actually available, mirroring the YUMI.nsi behavior where
        $RecentVersionDisplay only forces the "up to date" popup on demand.
        """
        if manual and hasattr(self, "_update_check_btn"):
            self._update_check_btn.configure(state="disabled", text="Checking…")

        def worker():
            latest = _fetch_latest_version()
            self._post_ui(self._on_update_check_result, latest, manual)

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_check_result(self, latest: str, manual: bool):
        if manual and hasattr(self, "_update_check_btn"):
            self._update_check_btn.configure(state="normal", text="Check for Updates")

        if not latest:
            if manual:
                messagebox.showwarning(
                    "Update check failed",
                    "Could not check for the latest version.\n\n"
                    "Please check your internet connection and try again.",
                )
            return

        if _parse_version(latest) <= _parse_version(APP_VERSION):
            if manual:
                messagebox.showinfo(
                    "Up to date",
                    f"You're currently using the most recent version of YUMI PY "
                    f"({APP_VERSION}).",
                )
            return

        if not manual:
            # Startup check: ask once per new version, and never on top of a
            # job that's already running.
            if load_settings().get("update_prompted_version") == latest:
                return
            if self._busy_message(False):
                return          # a task is running - ask on a later start instead
            save_settings(update_prompted_version=latest)

        go = messagebox.askyesno(
            "Update available",
            f"You're using YUMI PY {APP_VERSION}.\n\n"
            f"YUMI PY {latest} is available.\n\n"
            "Open the download page now?"
            + ("" if manual else "\n\n(You won't be asked again about this version. "
                                 "Check for Updates in the About tab always works.)"),
        )
        if go:
            _open_url(UPDATE_DOWNLOAD_URL)

