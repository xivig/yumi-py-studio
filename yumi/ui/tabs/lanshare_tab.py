"""LanShareTabMixin extracted from legacy monolithic yumi_gui.py."""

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


class LanShareTabMixin:
    _LANSHARE_QR_PX = 200
    _lan_mod = None

    def _build_lanshare_panel(self):
        f = self.panels["lanshare"]
        self._lan_server = None
        self._lan_catalog_rows = []

        hdr = tk.Frame(f, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 0))
        tk.Label(hdr, text="LAN Share", bg=C["bg"], fg=C["text"],
                 font=UF(13, "bold")).pack(side="left")
        self._lanshare_status_lbl = RoundedBadge(
            hdr, text="Not running", bg=C["panel2"], fg=C["muted"],
            border=C["border"], outer_bg=C["bg"],
            font=UF(8, "bold"), padx=10, pady=3)
        self._lanshare_status_lbl.pack(side="right")
        divider(f).pack(fill="x", padx=18, pady=(10, 0))

        _scroll_outer, canvas, inner, _sync_scroll = _make_scrollable_container(f, bg=C["bg"])

        note = (
            "Boots ISOs already on the selected drive inside a headless QEMU VM "
            "that other devices on your local network can view and control from "
            "a plain browser tab - no VNC client or software install needed on "
            "the other device. Scan the QR code below to open it on a phone. "
            "Uses the drive selected in the sidebar."
        )
        tk.Label(inner, text=note, bg=C["bg"], fg=C["muted"], font=UF(9),
                 wraplength=540, justify="left", anchor="w").pack(
            fill="x", padx=18, pady=(10, 10))

        # ── Start/stop box ───────────────────────────────────────────────────
        ctrl_outer = RoundedCard(inner, bg=C["panel"], border=C["border"],
                                 outer_bg=C["bg"], radius=scaled(10), pad=4)
        ctrl_outer.pack(fill="x", padx=18, pady=(0, 10))
        ctrl_box = ctrl_outer.body
        tk.Label(ctrl_box, text="Server", bg=C["panel"], fg=C["text"],
                 font=UF(10, "bold")).pack(anchor="w", padx=14, pady=(10, 4))

        row = tk.Frame(ctrl_box, bg=C["panel"])
        row.pack(fill="x", padx=14, pady=(0, 8))
        self._lanshare_start_btn = styled_button(
            row, "Start LAN Share", self._on_lanshare_start_click, accent=True, icon="broadcast")
        self._lanshare_start_btn.pack(side="left")
        self._lanshare_stop_btn = styled_button(
            row, "Stop", self._on_lanshare_stop_click, danger=True, small=True, icon="x-circle")
        add_tooltip(self._lanshare_stop_btn,
                    "Stops the launcher page and closes any VMs currently "
                    "running for other devices on the network.")
        self._lanshare_localhost_var = tk.BooleanVar(value=False)
        self._lanshare_localhost_cb = tk.Checkbutton(
            row, text="Localhost only (127.0.0.1)",
            variable=self._lanshare_localhost_var,
            bg=C["panel"], fg=C["text"], selectcolor=C["panel2"],
            activebackground=C["panel"], activeforeground=C["text"],
            font=UF(9), highlightthickness=0, bd=0)
        self._lanshare_localhost_cb.pack(side="left", padx=(12, 0))
        add_tooltip(self._lanshare_localhost_cb,
                    "Bind only to 127.0.0.1 (this PC only) instead of your LAN IP.")
        self._lanshare_tls_var = tk.BooleanVar(value=True)
        self._lanshare_tls_cb = tk.Checkbutton(
            row, text="Encrypt (HTTPS)",
            variable=self._lanshare_tls_var,
            bg=C["panel"], fg=C["text"], selectcolor=C["panel2"],
            activebackground=C["panel"], activeforeground=C["text"],
            font=UF(9), highlightthickness=0, bd=0)
        self._lanshare_tls_cb.pack(side="left", padx=(12, 0))
        add_tooltip(self._lanshare_tls_cb,
                    "Use HTTPS with a locally generated self-signed TLS certificate and Secure cookies.")

        url_outer = RoundedCard(ctrl_box, bg=C["panel2"], border=C["border"],
                                outer_bg=C["panel"], radius=scaled(8), pad=3)
        url_outer.pack(fill="x", padx=14, pady=(0, 12))
        url_row = url_outer.body
        tk.Label(url_row, text="URL", bg=C["panel2"], fg=C["muted"],
                 font=UF(8, "bold")).pack(side="left", padx=(10, 8), pady=6)
        self._lanshare_url_lbl = tk.Label(
            url_row, text="—", bg=C["panel2"], fg=C["accent"], font=MF(9),
            cursor="hand2")
        self._lanshare_url_lbl.pack(side="left", pady=6)
        self._lanshare_url_lbl.bind(
            "<Button-1>",
            lambda _e: self._lanshare_current_link()
            and _open_url(self._lanshare_current_link()))
        add_tooltip(self._lanshare_url_lbl,
                    "Click to open, or visit this on another device on the "
                    "same network (phone, laptop, etc.) to see and launch "
                    "ISOs from this drive.")

        # ── Phone access: QR code for the same-network address ───────────────
        acc_outer = RoundedCard(inner, bg=C["panel"], border=C["border"],
                                outer_bg=C["bg"], radius=scaled(10), pad=4)
        acc_outer.pack(fill="x", padx=18, pady=(0, 10))
        acc_box = acc_outer.body
        tk.Label(acc_box, text="Phone Access", bg=C["panel"], fg=C["text"],
                 font=UF(10, "bold")).pack(anchor="w", padx=14, pady=(10, 2))
        acc_body = tk.Frame(acc_box, bg=C["panel"])
        acc_body.pack(fill="x", padx=14, pady=(6, 12))
        qr_wrap = tk.Frame(acc_body, bg="#ffffff", highlightthickness=1,
                           highlightbackground=C["border"], padx=4, pady=4)
        qr_wrap.pack(side="left", anchor="n")
        self._lanshare_qr_canvas = tk.Canvas(
            qr_wrap, width=self._LANSHARE_QR_PX, height=self._LANSHARE_QR_PX,
            bg="#ffffff", highlightthickness=0)
        self._lanshare_qr_canvas.pack()
        acc_right = tk.Frame(acc_body, bg=C["panel"])
        acc_right.pack(side="left", fill="both", expand=True, padx=(14, 0))
        self._lanshare_access_msg = tk.Label(
            acc_right, text="", bg=C["panel"], fg=C["muted"], font=UF(9),
            wraplength=300, justify="left", anchor="w")
        self._lanshare_access_msg.pack(fill="x")
        self._lanshare_access_link = tk.Label(
            acc_right, text="", bg=C["panel"], fg=C["accent"], font=MF(8),
            wraplength=300, justify="left", anchor="w", cursor="hand2")
        self._lanshare_access_link.pack(fill="x", pady=(8, 0))
        self._lanshare_access_link.bind(
            "<Button-1>", lambda _e: self._lanshare_current_link()
            and _open_url(self._lanshare_current_link()))

        # ── Catalog ──────────────────────────────────────────────────────────
        cat_hdr = tk.Frame(inner, bg=C["bg"])
        cat_hdr.pack(fill="x", padx=18, pady=(6, 4))
        tk.Label(cat_hdr, text="Available on this drive", bg=C["bg"],
                  fg=C["text"], font=UF(10, "bold")).pack(side="left")
        styled_button(cat_hdr, "Refresh", self._refresh_lanshare_catalog,
                      small=True, icon="arrow-repeat").pack(side="right")

        self._lanshare_list_frame = tk.Frame(inner, bg=C["bg"])
        self._lanshare_list_frame.pack(fill="both", expand=True, padx=18, pady=(2, 14))
        tk.Label(self._lanshare_list_frame,
                 text="Start LAN Share to see what's on the selected drive.",
                 bg=C["bg"], fg=C["muted"], font=UF(9)).pack(pady=20)

        self._lanshare_set_running(False)

    def _lanshare_set_running(self, running: bool):
        self._post_ui(self._lanshare_refresh_access)
        if hasattr(self, "_lanshare_localhost_cb"):
            self._lanshare_localhost_cb.configure(
                state="disabled" if running else "normal")
        if hasattr(self, "_lanshare_tls_cb"):
            self._lanshare_tls_cb.configure(
                state="disabled" if running else "normal")
        if running:
            self._lanshare_start_btn.pack_forget()
            self._lanshare_stop_btn.pack(side="left")
            s_bg, s_fg, s_brd = bs_badge_colors("success")
            self._lanshare_status_lbl.configure(
                text="Running", fg=s_fg, bg=s_bg,
                highlightbackground=s_brd)
        else:
            self._lanshare_stop_btn.pack_forget()
            self._lanshare_start_btn.pack(side="left")
            self._lanshare_status_lbl.configure(
                text="Not running", fg=C["muted"], bg=C["panel2"],
                highlightbackground=C["border"])
            self._lanshare_url_lbl.configure(text="—")
            self._lanshare_base_url = None

    def _on_lanshare_start_click(self):
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive selected", "Select a drive first.")
            return
        drive_path = Path(d.get("path") or d.get("device", ""))

        if not load_settings().get("lan_share_enabled"):
            if not messagebox.askyesno(
                "Enable LAN Share",
                "This starts a local web server so other devices on your "
                "network can boot ISOs from this drive in their browser. "
                "If an ISO already has a persistence file or an installed "
                "VM disk, LAN Share reuses it automatically.\n\n"
                "It downloads noVNC (a small open-source browser VNC client) "
                "on first use, and only listens on your local network.\n\n"
                "Note: don't Test Boot or Install to VM the same ISO locally "
                "while it's also running over LAN Share - both would write "
                "to the same persistence/VM disk file at once and could "
                "corrupt it.\n\n"
                "Enable it now?"):
                return
            save_settings(lan_share_enabled=True)

        # QEMU check reuses the exact same flow Test Boot/Install to VM use.
        self._ensure_qemu_then(drive_path, lambda: self._lanshare_ensure_novnc(drive_path))

    def _lanshare_ensure_novnc(self, drive_path: Path):
        # Both build scripts deliberately --exclude-module=numpy (it's not a
        # real dependency - websockify's websocket.py only imports it inside
        # a bare try/except to speed up an optional HyBi code path; without
        # it websockify just falls back to a pure-Python implementation).
        # That fallback is harmless, but websockify still fires a UserWarning
        # on import when numpy's absent, and since this app never installs
        # numpy on purpose, that warning is permanent noise rather than a
        # signal of anything actually wrong - suppress it here, right before
        # the only place yumi_lan_share (and transitively websockify) gets
        # imported, rather than blanket-suppressing warnings app-wide.
        import warnings
        warnings.filterwarnings(
            "ignore", category=UserWarning,
            message=r".*numpy.*HyBi protocol will be slower.*",
        )
        import yumi_lan_share as lan
        base_dir = _portable_data_dir()
        if lan.novnc_present(base_dir):
            self._lanshare_go_live(lan, base_dir, drive_path)
            return

        # _start_job() calls fn(body, q) with a real queue.Queue and invokes
        # on_done() with NO arguments once a "done" message comes through (see
        # _poll_job) - so success/failure here is read back by re-checking
        # novnc_present() rather than via an rc argument that doesn't exist.
        job = lan.make_fetch_novnc_job(base_dir, download_to_file, DownloadError, DownloadCancelled)

        def _after_download():
            if lan.novnc_present(base_dir):
                self._lanshare_go_live(lan, base_dir, drive_path)
            # else: the job already logged why it failed in the progress panel

        self._start_job(
            job, {}, title="Setting up LAN Share (downloading noVNC)…",
            cancelable=True, on_done=_after_download,
        )

    def _lanshare_go_live(self, lan, base_dir: Path, drive_path: Path):
        _lan_vol = self._vol_id_for_path(drive_path)
        localhost_only = bool(getattr(self, "_lanshare_localhost_var", None)
                              and self._lanshare_localhost_var.get())
        wants_tls = bool(getattr(self, "_lanshare_tls_var", None) and self._lanshare_tls_var.get())
        cert_pair = None
        effective_tls = False
        if wants_tls:
            hosts = ["127.0.0.1", "localhost"]
            if not localhost_only:
                hosts.append(lan._lan_ip())
            cert_pair = lan.ensure_local_tls_cert(lan.components_dir(base_dir) / "tls", hosts)
            if cert_pair is None:
                # Never silently downgrade from HTTPS to plaintext HTTP on a LAN.
                if not messagebox.askyesno(
                    "HTTPS Unavailable — Insecure HTTP Warning",
                    "Encrypt (HTTPS) is enabled, but OpenSSL could not be found to "
                    "generate a local TLS certificate.\n\n"
                    "Starting without HTTPS exposes session cookies, launcher traffic, "
                    "and browser console data on your local network in plaintext.\n\n"
                    "Do you want to continue in INSECURE HTTP mode anyway? "
                    "(Choose No to cancel and install OpenSSL or bind to 127.0.0.1.)",
                    icon="warning",
                ):
                    self._lanshare_log("LAN Share cancelled: HTTPS requested but OpenSSL is unavailable.")
                    return
                self._lanshare_log("WARNING: User explicitly opted into INSECURE plaintext HTTP mode (OpenSSL unavailable).")
                effective_tls = False
            else:
                effective_tls = True
        self._lan_server = lan.LanShareServer(
            drive=drive_path,
            drive_guard=lambda: check_volume(_lan_vol, drive_path),
            base_dir=base_dir,
            find_qemu_binary=_find_qemu_binary,
            cpu_ram_autodetect=_cpu_ram_autodetect,
            whpx_available=_whpx_available,
            kvm_usable=_kvm_usable,
            scan_installed_details=scan_installed_details,
            yumi_root=yumi_root,
            vm_disk_installed=_vm_disk_installed,
            extract_casper_kernel=_extract_casper_kernel,
            qemu_supports_io_uring=_qemu_supports_io_uring,
            is_linux=IS_LINUX,
            qemu_install_hint=_qemu_install_hint,
            popen=_popen,
            log=self._lanshare_log,
            resolve_accel=_resolve_accel,
            localhost_only=localhost_only,
            use_tls=effective_tls,
            tls_certfile=cert_pair[0] if cert_pair else None,
            tls_keyfile=cert_pair[1] if cert_pair else None,
        )
        self._lan_mod = lan
        self._lan_server.start_http(localhost_only=localhost_only)
        url = self._lan_server.lan_link()
        self._lanshare_base_url = url
        self._lanshare_url_lbl.configure(text=url)
        self._lanshare_set_running(True)
        self._refresh_lanshare_catalog()

    def _on_lanshare_stop_click(self):
        if self._lan_server:
            self._lan_server.stop()
            self._lan_server = None
        self._lanshare_set_running(False)
        for child in self._lanshare_list_frame.winfo_children():
            child.destroy()
        tk.Label(self._lanshare_list_frame,
                 text="Start LAN Share to see what's on the selected drive.",
                 bg=C["bg"], fg=C["muted"], font=UF(9)).pack(pady=20)

    def _lanshare_current_link(self) -> str:
        srv = self._lan_server
        return srv.lan_link() if srv else ""

    def _lanshare_draw_qr(self, text: str):
        cv = self._lanshare_qr_canvas
        px = self._LANSHARE_QR_PX
        cv.delete("all")
        matrix = self._lan_mod.qr_matrix(text) if (text and self._lan_mod) else None
        if not matrix:
            cv.create_text(px // 2, px // 2, fill="#888888", font=UF(9), justify="center",
                           text="—" if not text else "QR unavailable\n(use the link)")
            return
        n, quiet = len(matrix), 4
        cell = max(1, px // (n + 2 * quiet))
        off = (px - cell * n) // 2          # QR stays black-on-white in both themes so it scans
        for r, row in enumerate(matrix):
            for c, dark in enumerate(row):
                if dark:
                    x, y = off + c * cell, off + r * cell
                    cv.create_rectangle(x, y, x + cell, y + cell, fill="#000000", width=0)

    def _lanshare_refresh_access(self):
        if not hasattr(self, "_lanshare_access_msg"):
            return
        link = self._lanshare_current_link()
        if not self._lan_server:
            msg = "Start LAN Share to get a code to scan."
        elif getattr(self._lan_server, "localhost_only", False):
            msg = ("Localhost-only mode (127.0.0.1): accessible only from "
                   "this PC with the active session token.")
        else:
            msg = ("On the same Wi-Fi/network as this computer: scan to open the "
                   "launcher on a phone or tablet (session token included). If it "
                   "can't connect, allow YUMI Py through the firewall for private networks.")
        self._lanshare_access_msg.configure(text=msg)
        self._lanshare_access_link.configure(text=link)
        self._lanshare_draw_qr(link)

    def _lanshare_log(self, msg: str):
        # Route into the same always-visible progress log the rest of the app
        # uses, so LAN Share activity shows up in the familiar place.
        self._post_ui(self._prog_append, msg, "log", None)

    def _refresh_lanshare_catalog(self):
        for child in self._lanshare_list_frame.winfo_children():
            child.destroy()

        if not self._lan_server:
            tk.Label(self._lanshare_list_frame,
                     text="Start LAN Share to see what's on the selected drive.",
                     bg=C["bg"], fg=C["muted"], font=UF(9)).pack(pady=20)
            return

        items = self._lan_server.catalog()
        if not items:
            tk.Label(self._lanshare_list_frame, text="Nothing installed on this drive yet.",
                     bg=C["bg"], fg=C["muted"], font=UF(9)).pack(pady=20)
            return

        for entry in items:
            row = tk.Frame(self._lanshare_list_frame, bg=C["panel"],
                            highlightthickness=1, highlightbackground=C["border"])
            row.pack(fill="x", pady=(0, 8))
            cat_c = CAT_COLORS.get(entry["category"], C["accent"])
            tk.Frame(row, bg=cat_c, width=4).pack(side="left", fill="y")
            label = tk.Frame(row, bg=C["panel"])
            label.pack(side="left", fill="x", expand=True, padx=12, pady=9)
            tk.Label(label, text=entry["filename"], bg=C["panel"], fg=C["text"],
                     font=UF(9, "bold"), anchor="w").pack(fill="x")
            sub_row = tk.Frame(label, bg=C["panel"])
            sub_row.pack(fill="x", pady=(2, 0))
            tk.Label(sub_row, text=entry["category"], bg=C["panel"], fg=C["muted"],
                     font=UF(8), anchor="w").pack(side="left")
            if entry["vm_disk"]:
                badge_text, badge_fg, badge_bg = "Installed VM (boots existing OS)", C["success"], C["success_soft"]
            elif entry["persist"]:
                badge_text, badge_fg, badge_bg = "Persistence enabled", C["accent"], C["accent_soft"]
            else:
                badge_text, badge_fg, badge_bg = "", C["muted"], C["panel2"]
            if badge_text:
                tk.Label(sub_row, text=badge_text, bg=badge_bg, fg=badge_fg,
                         font=UF(8, "bold"), padx=6, pady=0).pack(side="left", padx=(8, 0))
            styled_button(row, "Launch on LAN",
                          lambda e=entry: self._on_lanshare_launch_click(e),
                          small=True).pack(side="right", padx=12)

    def _on_lanshare_launch_click(self, entry: dict):
        # Opens the launcher page itself with a fresh single-use bootstrap token,
        # deep-linked to auto-launch this entry.
        fresh_url = self._lanshare_current_link()
        if not fresh_url:
            messagebox.showerror("Not running", "Start LAN Share first.")
            return
        from urllib.parse import quote
        sep = "&" if "?" in fresh_url else "?"
        _open_url(f"{fresh_url}{sep}launch={quote(entry['key'], safe='')}")

