"""Main application window composing tab mixins and job/drive orchestration."""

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
from yumi.ui.controllers.job_controller import JobControllerMixin
from yumi.ui.tabs.dashboard_tab import DashboardTabMixin, _draw_lucide_glyph
from yumi.ui.tabs.create_tab import CreateTabMixin
from yumi.ui.tabs.multi_tab import MultiTabMixin
from yumi.ui.tabs.download_tab import DownloadTabMixin
from yumi.ui.tabs.installed_tab import InstalledTabMixin
from yumi.ui.tabs.tools_tab import ToolsTabMixin
from yumi.ui.tabs.lanshare_tab import LanShareTabMixin
from yumi.ui.tabs.about_tab import AboutTabMixin


class YumiApp(
    DashboardTabMixin,
    CreateTabMixin,
    MultiTabMixin,
    DownloadTabMixin,
    InstalledTabMixin,
    ToolsTabMixin,
    LanShareTabMixin,
    AboutTabMixin,
    JobControllerMixin,
    tk.Tk,
):
    _TAB_ORDER = ("dashboard", "create", "addqueue", "autodl", "installed", "osimage", "backup", "lanshare", "about")
    _TABS_ALWAYS = frozenset({"dashboard", "create", "backup", "about"})
    _VTOY_VER_TTL_OK = 300
    _VTOY_VER_TTL_FAIL = 20

    def __init__(self):
        _set_windows_app_id()
        super().__init__(className="YUMI")
        _init_fonts()  # resolve UI/mono font families now that a Tk root exists
        _init_scale(self)  # resolve display scale now that a Tk root exists
        _configure_ttk_styles(self)
        _apply_window_chrome(self)
        self.title(f"YUMI - Your Universal Multiboot Installer (v{APP_VERSION})")
        self.configure(bg=C["bg"])
        # Sidebar holds: drive section (~130px) + drive info (~110px) +
        # prepare button (~60px) + iso/persist/install sections (~160px) +
        # dividers/padding (~40px) = ~500px min height. Header sizes itself
        # to content now (~52-64px depending on scale).
        # Base sizes are for a normal-DPI display; scaled() adjusts them for
        # the detected display density AND the user's UI Scale preset (see
        # _detect_scale/USER_SCALE above).
        #
        # Never open (or let the user shrink below) something bigger than the
        # actual screen - a 125% UI Scale preset on a 1366x768 laptop would
        # otherwise request a taller window than the desktop itself. Floor at
        # a smaller hard minimum so the layout still has room to work with;
        # the sidebar is scrollable (see _build_sidebar) so content beyond
        # that floor is reachable even when squeezed.
        FLOOR_W, FLOOR_H = 800, 640
        desired_w, desired_h = scaled_window(980), scaled_window(820)
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        max_w = max(FLOOR_W, screen_w - 40)   # leave a little breathing room
        max_h = max(FLOOR_H, screen_h - 80)   # leave room for taskbar/dock
        win_w = min(desired_w, max_w)
        win_h = min(desired_h, max_h)
        self.minsize(min(scaled_window(FLOOR_W), win_w), min(scaled_window(FLOOR_H), win_h))
        self.geometry(f"{win_w}x{win_h}")

        # State
        self.drives:          List[dict]  = []
        self.selected_drive:  Optional[dict] = None
        self.current_tab:     str = "create"
        self.selected_distro: Optional[dict] = None
        self.iso_path:        str         = ""
        self.search_var       = StringVar()
        self.cat_filter       = StringVar(value="all")
        self.persist_var      = BooleanVar(value=False)
        self.persist_mb_var   = IntVar(value=4096)
        self.persist_live_var = StringVar(value="8192")   # for live/Debian zip picker
        self.vhd_size_mb_var  = IntVar(value=30000)       # Windows-On-VHD size
        self.vtoy_nosb_var    = BooleanVar(value=False)   # False = Secure Boot support ON (default)
        # One setting for every task that overwrites a drive (Prepare, Write image).
        # Last-used drive options. They are edited in PrepareDriveDialog (shown by
        # Prepare / Update) and remembered between runs.
        _fs0 = str(_SETTINGS.get("prep_fs", "EXFAT")).upper()
        self.vtoy_fs_var      = StringVar(value=_fs0 if _fs0 in ("EXFAT", "NTFS", "FAT32") else "EXFAT")
        _r0 = str(_SETTINGS.get("prep_reserve_gb", "0"))
        self.vtoy_reserve_var = StringVar(
            value=_r0 if _r0 and re.fullmatch(r"\d{0,4}(\.\d{0,2})?", _r0) else "0")
        _rf0 = str(_SETTINGS.get("prep_reserve_fs", "NONE")).upper()
        self.vtoy_reserve_fs_var = StringVar(value=_rf0 if _rf0 in RESERVE_FS_CHOICES else "NONE")
        self._detail_dl_url   = ""
        self._detail_hp_url   = ""
        # Cheap - parsed from the bundled payload's dir/zip name, not
        # read from inside it - so fine to compute once up front. Used
        # by on_prepare_click()'s Update path to show what version is
        # about to be written, alongside installed_ventoy_version()'s
        # (comparatively expensive) read of what's on the drive now.
        self.packaged_ventoy_ver = packaged_ventoy_version()
        # Installed-Ventoy-on-selected-drive cache, so selecting a drive (or
        # any _update_drive_info refresh) doesn't re-mount its EFI partition
        # every time. {drive_key: (installed_or_None, expires_at)}. The
        # generation counter lets a prepare job invalidate reads still in
        # flight; the in-flight set stops duplicate concurrent reads.
        self._vtoy_ver_cache = {}
        self._vtoy_ver_inflight = set()
        self._vtoy_ver_gen = 0

        # Load icon (used for window icon and header logo)
        self._icon_image = None
        self._icon_thumb = None
        try:
            icon_path = BASE_DIR / "yumi_icon.png"
            if icon_path.exists():
                self._icon_image = PhotoImage(file=str(icon_path), master=self)
                if not IS_WINDOWS:
                    self.iconphoto(True, self._icon_image)
                # Scale down for header: 64px / 2 = 32px fits the 36px slot
                # cleanly at normal DPI. scaled_subsample() shrinks the
                # divisor on high-DPI displays so this stays ~32 *physical*
                # pixels instead of shrinking further with the pixel density.
                sub = scaled_subsample(2)
                self._icon_thumb = self._icon_image.subsample(sub, sub)
            if IS_WINDOWS:
                _apply_windows_taskbar_icon(self, BASE_DIR / "yumi.ico")
        except Exception:
            ignored()

        # Pre-render emoji icons from NotoColorEmoji.ttf (Linux only, pure stdlib)
        self._emoji_imgs: dict = self._load_emoji_imgs()

        self._build_ui()
        try:
            self.after(100, self.refresh_drives)
        except Exception:
            ignored()
        # Quiet new-version check a few seconds after startup (turned off by
        # AUTO_CHECK_FOR_UPDATES or the About tab's checkbox).
        if AUTO_CHECK_FOR_UPDATES and _SETTINGS.get("check_updates_at_startup", True):
            self.after(3000, lambda: self.check_for_updates(manual=False))

        self._session_log_lines: List[str] = []
        self._bind_keyboard_shortcuts()
        self._job_queue: Optional[queue.Queue] = None
        self._job_cancel_event: Optional[threading.Event] = None
        self._poll_job()
        if not _SETTINGS.get("first_run_completed", False) and not os.environ.get("YUMI_TEST_NO_WIZARD"):
            try:
                self.after(600, self.open_setup_wizard)
            except Exception:
                ignored()

        # Live drive insert/removal detection - see _poll_drive_changes.
        # Runs independently of the manual refresh button and of toggling
        # "Show all drives" (which already triggers its own refresh_drives()
        # directly via the checkbox's command).
        self._drive_poll_fp: Optional[tuple] = None
        self._drive_poll_pending_fp: Optional[tuple] = None
        self._drive_poll_scanning: bool = False
        self.after(3000, self._poll_drive_changes)

        # Drag and drop of ISO files (see yumi_dragdrop.py), once the window exists
        # on screen. Without it the Browse buttons work as before.
        self._dnd_backend = ""
        self.after(400, self._enable_drag_and_drop)

        # Bumped on every refresh_drives() call and stamped onto that call's
        # background scan; _apply_drive_scan() drops any result whose stamp
        # doesn't match the latest, so a slow scan can never clobber the UI
        # with stale data after a newer scan has already landed.
        self._drive_scan_token: int = 0

        # Drive-scan results are handed from the background worker thread to
        # the main thread through this queue rather than by calling
        # self.after() directly from that thread. Calling Tk methods from a
        # non-main thread depends on the underlying Tcl build being
        # thread-safe about it - some Tcl/Tk builds handle it fine, but it's
        # not guaranteed, and a build where it silently no-ops (rather than
        # raising) is exactly the kind of bug that's invisible until you
        # trace it. Routing through a plain queue.Queue, drained only by a
        # poller that the main thread itself scheduled, sidesteps that
        # entirely regardless of the Tcl build's threading behavior.
        self._drive_scan_queue: "queue.Queue" = queue.Queue()
        self._poll_drive_scan_queue()
        self._drive_data_token: int = 0
        self._drive_data_queue: "queue.Queue" = queue.Queue()
        self._poll_drive_data_queue()
        self._ui_queue: "queue.Queue" = queue.Queue()
        self._poll_ui_queue()

        # Set from a job's "done" message (see _poll_job) when the job
        # reports the device it actually ended up acting on - notably
        # run_prepare, where Ventoy's fresh-install repartitioning can get
        # the drive reassigned to a different letter mid-job (e.g. H: →
        # F:). Consumed once by _refresh_drives_and_status so the drive
        # that was just prepared stays selected instead of the refresh
        # falling back to whatever now happens to be first in the list.
        self._last_job_device: Optional[str] = None
        # Set by _apply_drive_scan on every scan - True if match_device (or
        # "nothing to match") was satisfied, False if a specific target
        # device was requested but not found in that scan's results yet.
        self._last_match_found: bool = True
        # True while _refresh_drives_and_status/_refresh_drives_poll is
        # working through its post-job reselect retries (see there for why
        # _poll_drive_changes must stay out of the way during this window).
        self._post_job_settling: bool = False

        # self.refresh_btn (an IconSpinnerButton) spins in place while a
        # background scan (refresh_drives()) is in flight - covers a
        # manual click AND a poller-triggered refresh, since both go
        # through refresh_drives(). See _start_refresh_spinner()'s
        # docstring. The widget owns its own animation state now, so
        # there's nothing to track here.

        # Toast notifications (see _show_toast) for drives appearing/
        # disappearing - fired from _apply_drive_poll_fp, which already has
        # the confirmed-identity-change fingerprint. None until the poller's
        # first confirmed reading, specifically so app startup (where every
        # already-plugged-in drive is "new" from an empty baseline) doesn't
        # fire a connected toast for each one.
        self._active_toasts: List[tk.Toplevel] = []

    def _load_emoji_imgs(self) -> dict:
        """
        Extract emoji PNGs directly from NotoColorEmoji.ttf (pure stdlib, no Pillow).
        Returns a dict mapping emoji char -> tk.PhotoImage, or {} if unavailable.
        Only runs on Linux; on Windows emoji render natively in tkinter labels.
        """
        if not IS_LINUX:
            return {}

        import struct
        from pathlib import Path as _Path

        FONT_PATHS = [
            "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
            "/usr/share/fonts/noto/NotoColorEmoji.ttf",
            "/usr/share/fonts/NotoColorEmoji.ttf",
        ]
        font_path = next((_Path(p) for p in FONT_PATHS if _Path(p).exists()), None)
        if font_path is None:
            return {}

        try:
            data = font_path.read_bytes()

            # Parse table directory
            num_tables = struct.unpack_from('>H', data, 4)[0]
            tables: Dict[str, Tuple[int, int]] = {}
            for i in range(num_tables):
                tag, _, offset, length = struct.unpack_from('>4sIII', data, 12 + i * 16)
                tables[tag.decode('ascii', errors='replace')] = (offset, length)

            if 'CBDT' not in tables or 'CBLC' not in tables or 'cmap' not in tables:
                return {}

            cbdt_off = tables['CBDT'][0]
            cblc_off = tables['CBLC'][0]
            cmap_off = tables['cmap'][0]

            # Build list of cmap subtables
            num_sub = struct.unpack_from('>H', data, cmap_off + 2)[0]
            subtables = []
            for i in range(num_sub):
                pid, eid, off = struct.unpack_from('>HHI', data, cmap_off + 4 + i * 8)
                subtables.append((pid, eid, cmap_off + off))

            def glyph_id(cp: int) -> Optional[int]:
                for _, _, off in subtables:
                    if struct.unpack_from('>H', data, off)[0] == 12:
                        n_groups = struct.unpack_from('>I', data, off + 12)[0]
                        for g in range(n_groups):
                            s, e, sg = struct.unpack_from('>III', data, off + 16 + g * 12)
                            if s <= cp <= e:
                                return sg + (cp - s)
                return None

            # Parse CBLC first bitmap size table
            size_off = cblc_off + 8
            index_tables_off = struct.unpack_from('>I', data, size_off)[0]
            num_index_tables = struct.unpack_from('>I', data, size_off + 8)[0]

            def extract_png(gid: int) -> Optional[bytes]:
                for t in range(num_index_tables):
                    entry_off = size_off + index_tables_off + t * 8
                    first_g, last_g, add_off = struct.unpack_from('>HHI', data, entry_off)
                    if not (first_g <= gid <= last_g):
                        continue
                    sub_off = entry_off + add_off
                    _, _, img_data_off = struct.unpack_from('>HHI', data, sub_off)
                    idx = gid - first_g
                    off_a = struct.unpack_from('>I', data, sub_off + 8 + idx * 4)[0]
                    off_b = struct.unpack_from('>I', data, sub_off + 8 + (idx + 1) * 4)[0]
                    chunk = data[cbdt_off + img_data_off + off_a:
                                 cbdt_off + img_data_off + off_b]
                    png_pos = chunk.find(b'\x89PNG')
                    if png_pos >= 0:
                        return chunk[png_pos:]
                return None

            # Glyphs are 136x128px - subsample(6) → ~22x21px, fits inline
            # icons at normal DPI. scaled_subsample() shrinks the divisor on
            # high-DPI displays so these stay the same physical size instead
            # of shrinking further with the pixel density.
            SUBSAMPLE = scaled_subsample(6)
            result: dict = {}
            emojis = ('🐧', '🐾', '🕵️', '🛡️', '🔧', '💀', '🪟', '🛠️', '💾', '📦', '🔍', '📂')
            for emoji in emojis:
                cp = ord(emoji[0])  # first codepoint handles ZWJ sequences gracefully
                gid = glyph_id(cp)
                if gid is None:
                    continue
                png_bytes = extract_png(gid)
                if png_bytes is None:
                    continue
                try:
                    img = PhotoImage(data=png_bytes)
                    img = img.subsample(SUBSAMPLE, SUBSAMPLE)
                    result[emoji] = img
                except Exception:
                    continue

            return result

        except Exception:
            return {}

    def _build_ui(self):
        # Signature Bootstrap 5 Primary -> Indigo gradient accent rule across window chrome.
        GradientStrip(self, height=4).pack(fill="x")

        # No fixed height on purpose: the header sizes itself to its content,
        # so the nav buttons aren't clipped when UI Scale makes fonts bigger.
        header = tk.Frame(self, bg=C["panel"])
        header.pack(fill="x")

        logo_frame = tk.Frame(header, bg=C["panel"], cursor="hand2")
        logo_frame.pack(side="left", padx=(18, 12), pady=(10, 10), anchor="center")
        go_home = lambda e=None: _open_url("https://yumiusb.com/yumi_py/")
        if self._icon_thumb:
            logo_icon = tk.Label(logo_frame, image=self._icon_thumb, bg=C["panel"], cursor="hand2")
        else:
            logo_icon = tk.Canvas(logo_frame, width=scaled(28), height=scaled(28),
                                  bg=C["panel"], highlightthickness=0, bd=0, cursor="hand2")
            draw_bs_icon(logo_icon, "usb-plug", C.get("bs_primary", C["accent"]), size=scaled(26))
        logo_icon.pack(side="left", padx=(0, 10))
        brand_txt = tk.Frame(logo_frame, bg=C["panel"], cursor="hand2")
        brand_txt.pack(side="left")
        brand_top = tk.Frame(brand_txt, bg=C["panel"], cursor="hand2")
        brand_top.pack(anchor="w")
        title_lbl = tk.Label(brand_top, text="YUMI", bg=C["panel"], fg=C["yumi"],
                              font=UF(16, "bold"), cursor="hand2")
        title_lbl.pack(side="left")
        v_bg, v_fg, v_brd = bs_badge_colors("primary")
        version_lbl = RoundedBadge(
            brand_top, text=f"v{APP_VERSION}",
            bg=v_bg, fg=v_fg, border=v_brd,
            outer_bg=C["panel"], font=UF(7, "bold"),
            padx=8, pady=2, cursor="hand2",
        )
        version_lbl.pack(side="left", padx=(8, 0))
        sub_lbl = tk.Label(brand_txt, text="Multiboot USB Studio", bg=C["panel"],
                           fg=C["muted"], font=UF(8), cursor="hand2")
        sub_lbl.pack(anchor="w")
        for w in (logo_frame, logo_icon, brand_txt, brand_top, title_lbl, version_lbl, sub_lbl):
            w.bind("<Button-1>", go_home)
        add_tooltip(title_lbl, "Visit the YUMI project page")

        # Right toolbar in header: Bootstrap 5 icon utility buttons + Dark/Light toggle
        right_hdr = tk.Frame(header, bg=C["panel"])
        right_hdr.pack(side="right", padx=(4, 16), pady=8, anchor="center")

        self.theme_btn = styled_button(
            right_hdr,
            "Light" if THEME == "dark" else "Dark",
            self._toggle_theme,
            small=True,
            icon=("sun" if THEME == "dark" else "moon-stars"),
        )
        self.theme_btn.pack(side="right", padx=(6, 0))
        add_tooltip(self.theme_btn, "Toggle between Bootstrap Dark and Light themes")

        styled_button(
            right_hdr, "Diagnostics", self.open_diagnostics_dialog, small=True, icon="activity",
        ).pack(side="right", padx=(6, 0))
        styled_button(
            right_hdr, "Setup Wizard", self.open_setup_wizard, small=True, icon="magic",
        ).pack(side="right")

        self._latest_release_info = None
        self._update_banner_btn = styled_button(
            right_hdr, "Update", self._on_update_banner_click,
            success=True, small=True, bold=True, icon="arrow-up-circle",
        )
        add_tooltip(self._update_banner_btn, "A new verified YUMI Py Studio release is available")

        self.tab_btns: Dict[str, object] = {}
        self._tab_slots: Dict[str, object] = {}
        self._tab_bars: Dict[str, object] = {}

        divider(self).pack(fill="x")

        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True)

        self._sidebar_collapsed = False
        self._sidebar_full_w = scaled(296)
        self._sidebar_rail_w = scaled(44)

        self.sidebar = tk.Frame(body, bg=C["panel"], width=self._sidebar_full_w)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        self._build_scrollable_sidebar()

        self._sidebar_div = divider(body)
        self._sidebar_div.pack(side="left", fill="y")

        self._sidebar_rail = tk.Frame(body, bg=C["panel"], width=self._sidebar_rail_w)
        self._sidebar_rail.pack_propagate(False)
        rail_btn = styled_button(
            self._sidebar_rail, "", self.toggle_sidebar, small=True, bold=True, icon="chevron-right",
        )
        rail_btn.pack(fill="x", padx=4, pady=(12, 8))
        add_tooltip(rail_btn, "Expand target drive sidebar (Ctrl+B)")
        tk.Label(self._sidebar_rail, text="U\nS\nB", bg=C["panel"], fg=C["muted"],
                 font=UF(8, "bold")).pack(pady=(6, 0))

        self.main_area = tk.Frame(body, bg=C["bg"])
        self.main_area.pack(side="left", fill="both", expand=True)

        # Packed bottom-first (side="bottom") so it claims the bottom strip
        # of main_area permanently - the tab panels below (packed via
        # switch_tab with the default side="top") always end up filling
        # whatever's left above it, regardless of switch order.
        self._build_progress_panel(self.main_area)

        self.panels: Dict[str, tk.Frame] = {}
        for tab in ("dashboard", "create", "addqueue", "autodl", "installed", "osimage", "backup", "lanshare", "about"):
            f = tk.Frame(self.main_area, bg=C["bg"])
            self.panels[tab] = f

        self._build_dashboard_panel()
        self._build_create_panel()
        self._build_addqueue_panel()
        self._build_autodl_panel()
        self._build_installed_panel()
        self._build_osimage_panel()
        self._build_backup_panel()
        self._build_lanshare_panel()
        self.after(500, self._queue_indicator_tick)   # Create-tab strip + tab-button count badges
        self._build_about_panel()
        self.switch_tab("dashboard")

    def _build_progress_panel(self, parent):
        """Docked progress & activity console at the bottom of the main workspace."""
        divider(parent).pack(fill="x", side="bottom")
        dock = tk.Frame(parent, bg=C["panel"])
        dock.pack(fill="x", side="bottom")
        self.progress_sec = tk.Frame(dock, bg=C["panel"])
        self.progress_sec.pack(fill="x", padx=14, pady=(7, 10))

        title_row = tk.Frame(self.progress_sec, bg=C["panel"])
        title_row.pack(fill="x", pady=(0, 4))
        # Pack right-side controls first in their own container, and place left
        # controls inside a propagate-disabled container so long labels can never
        # overlap or push out Timer/Cancel/Copy/Diag on narrow or Linux X11 layouts.
        right_box = tk.Frame(title_row, bg=C["panel"])
        right_box.pack(side="right", padx=(6, 0))
        self._prog_right_box = right_box
        self._prog_diag_btn = styled_button(
            right_box, "Diagnostics…", self.open_diagnostics_dialog, small=True)
        self._prog_diag_btn.pack(side="right", padx=(4, 0))
        add_tooltip(self._prog_diag_btn, "Open searchable logs, error classification, operation audit history & export (Ctrl+D).")
        self._prog_copy_btn = styled_button(
            right_box, "Copy log", self._on_copy_diagnostics, small=True)
        self._prog_copy_btn.pack(side="right", padx=(4, 0))
        self._prog_timer_lbl = tk.Label(right_box, text="", bg=C["panel"], fg=C["muted"], font=UF(8))
        add_tooltip(self._prog_copy_btn,
                    "Copy this log plus your version, system and drive details to the clipboard, "
                    "ready to paste into a bug report.")
        self._prog_cancel_btn = styled_button(
            right_box, "Cancel", self._on_cancel_job_click, danger=True, small=True)
        add_tooltip(self._prog_cancel_btn,
                    "Stop this operation now. The drive is left however far "
                    "the copy got to - for Restore/Clone that means it "
                    "likely needs to be run again (or Wipe & Format) before "
                    "it's usable.")

        left_box = tk.Frame(title_row, bg=C["panel"], height=scaled(28))
        left_box.pack(side="left", fill="both", expand=True)
        left_box.pack_propagate(False)
        self._prog_left_box = left_box
        right_box.bind(
            "<Configure>",
            lambda e, lb=left_box: lb.configure(height=max(scaled(26), e.height)) if e.height > 1 else None,
            add="+",
        )

        self._prog_status_dot = tk.Canvas(left_box, width=scaled(15), height=scaled(15),
                                          bg=C["panel"], highlightthickness=0, bd=0)
        self._prog_status_dot.pack(side="left", padx=(0, 6))
        draw_bs_icon(self._prog_status_dot, "activity", C["muted"], size=scaled(14))
        _orig_dot_cfg = self._prog_status_dot.configure

        def _dot_cfg(cnf=None, **kw):
            if isinstance(cnf, dict):
                kw = {**cnf, **kw}
            fg_col = kw.pop("fg", kw.pop("foreground", None))
            if fg_col is not None:
                try:
                    draw_bs_icon(self._prog_status_dot, "activity", fg_col, size=scaled(14))
                except Exception:
                    ignored()
            if kw:
                return _orig_dot_cfg(**kw)
            return None

        self._prog_status_dot.configure = _dot_cfg
        self._prog_status_dot.config = _dot_cfg
        self._prog_title_lbl = tk.Label(left_box, text="Activity & Progress",
                                        bg=C["panel"], fg=C["text"],
                                        font=UF(9, "bold"))
        self._prog_title_lbl.pack(side="left")
        self._prog_stage_lbl = RoundedBadge(
            left_box, text="IDLE", bg=C["panel2"], fg=C["muted"],
            border=C["border"], outer_bg=C["panel"], font=UF(7, "bold"), padx=6, pady=2,
        )
        self._prog_stage_lbl.pack(side="left", padx=(6, 0))
        self._prog_verify_lbl = RoundedBadge(
            left_box, text="", bg=C["panel2"], fg=C["muted"],
            border=C["border"], outer_bg=C["panel"], font=UF(7, "bold"), padx=6, pady=2,
        )
        self._prog_pct_lbl = tk.Label(left_box, text="Idle",
                                      bg=C["panel"], fg=C["muted"],
                                      font=UF(8, "bold"), anchor="w", width=1)
        self._prog_pct_lbl.pack(side="left", padx=(6, 0), fill="x", expand=True)
        self._prog_pct_lbl.bind("<Configure>", lambda _e: self._fit_prog_pct_text(), add="+")
        # Outcome card with next steps, shown when a job ends (see _show_finish_card).
        self._finish_card = tk.Frame(self.progress_sec, bg=C["panel2"], highlightthickness=1,
                                     highlightbackground=C["border"])
        pbar = RoundedProgressBar(self.progress_sec, height=scaled(9),
                                  track_color=C["panel2"], fill_color=C["accent"],
                                  outer_bg=C["panel"])
        pbar.pack(fill="x", pady=(2, 6))
        self._prog_bar_frame = pbar
        self._prog_bar = pbar.bar

        log_card = RoundedCard(self.progress_sec, bg=C["entry_bg"], border=C["border"],
                               outer_bg=C["panel"], radius=scaled(9), pad=4)
        log_card.pack(fill="x")
        log_box = log_card.body
        log_sb = styled_scrollbar(log_box, command=lambda *a: self._prog_log.yview(*a))
        log_sb.pack(side="right", fill="y", padx=(0, 1), pady=1)
        self._prog_log = tk.Text(log_box, bg=C["entry_bg"], fg=C["text"],
                                 relief="flat", bd=0, font=MF(8),
                                 height=3, state="normal",
                                 padx=8, pady=5, wrap="word",
                                 yscrollcommand=log_sb.set)
        self._prog_log.pack(side="left", fill="x", expand=True)
        self._prog_log.tag_configure("error",   foreground=C["danger"])
        self._prog_log.tag_configure("success", foreground=C["success"])
        self._prog_log.tag_configure("warn",    foreground=C["warn"])
        self._prog_log.tag_configure("log",     foreground=C["text"])
        self._prog_log.tag_configure("muted",   foreground=C["muted"])
        self._prog_log.insert("1.0", "Ready — select a drive and distribution to get started.\n", "muted")
        self._prog_log.configure(state="disabled")
        self._prog_has_placeholder = True

    def _build_scrollable_sidebar(self):
        """Wraps the sidebar content (built by _build_sidebar) in a
        Canvas + Scrollbar so nothing becomes unreachable."""
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(0, weight=1)
        self.sidebar.grid_columnconfigure(0, weight=1)

        canvas = tk.Canvas(self.sidebar, bg=C["panel"], highlightthickness=0, bd=0)
        vbar = styled_scrollbar(self.sidebar, command=canvas.yview)
        canvas.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        vbar.grid_remove()
        canvas.configure(yscrollcommand=vbar.set)

        self.sidebar_inner = tk.Frame(canvas, bg=C["panel"])
        inner_window = canvas.create_window((0, 0), window=self.sidebar_inner, anchor="nw")

        sb_state = {"pending": False, "vbar_shown": False, "last_bbox": None, "last_w": None}

        def _apply_sidebar_scroll():
            sb_state["pending"] = False
            try:
                if not canvas.winfo_exists():
                    return
                bbox = canvas.bbox("all")
                if bbox and bbox != sb_state["last_bbox"]:
                    sb_state["last_bbox"] = bbox
                    canvas.configure(scrollregion=bbox)
                content_h = (bbox[3] - bbox[1]) if bbox else 0
                avail_h = canvas.winfo_height()
                need_vbar = content_h > avail_h and avail_h > 1
                if need_vbar != sb_state["vbar_shown"]:
                    sb_state["vbar_shown"] = need_vbar
                    if need_vbar:
                        vbar.grid()
                    else:
                        vbar.grid_remove()
                        canvas.yview_moveto(0)
            except Exception:
                pass

        def _update_sidebar_scroll(_e=None):
            if sb_state["pending"]:
                return
            sb_state["pending"] = True
            try:
                canvas.after_idle(_apply_sidebar_scroll)
            except Exception:
                sb_state["pending"] = False

        self.sidebar_inner.bind("<Configure>", _update_sidebar_scroll)

        def _on_canvas_configure(e):
            if e.width > 1 and e.width != sb_state["last_w"]:
                sb_state["last_w"] = e.width
                canvas.itemconfig(inner_window, width=e.width)
            _update_sidebar_scroll()
        canvas.bind("<Configure>", _on_canvas_configure)

        def _wheel(e):
            if e.num == 4:
                canvas.yview_scroll(-1, "units")
            elif e.num == 5:
                canvas.yview_scroll(1, "units")
            else:
                canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        def _bind_wheel(_e=None):
            canvas.bind_all("<MouseWheel>", _wheel)
            canvas.bind_all("<Button-4>", _wheel)
            canvas.bind_all("<Button-5>", _wheel)
        def _unbind_wheel(_e=None):
            if _pointer_inside(canvas):
                return
            canvas.unbind_all("<MouseWheel>")
            canvas.unbind_all("<Button-4>")
            canvas.unbind_all("<Button-5>")
        canvas.bind("<Enter>", _bind_wheel)
        canvas.bind("<Leave>", _unbind_wheel)

        self._build_sidebar()
        # Bootstrap 5 subtle-success Drive Protection footer pinned cleanly at bottom of sidebar.
        prot_footer = tk.Frame(self.sidebar, bg=C["panel"])
        prot_footer.grid(row=1, column=0, columnspan=2, sticky="ew", padx=14, pady=(4, 12))
        s_bg, s_fg, s_brd = bs_badge_colors("success")
        prot_card = RoundedCard(
            prot_footer, bg=s_bg, border=s_brd,
            outer_bg=C["panel"], radius=scaled(9), padx=10, pady=8,
        )
        prot_card.pack(fill="x")
        prot_hdr = tk.Frame(prot_card.body, bg=s_bg)
        prot_hdr.pack(fill="x")
        prot_ic = tk.Canvas(prot_hdr, width=scaled(14), height=scaled(14),
                            bg=s_bg, highlightthickness=0, bd=0)
        prot_ic.pack(side="left", padx=(0, 6))
        draw_bs_icon(prot_ic, "shield-check", s_fg, size=scaled(14))
        tk.Label(prot_hdr, text="Drive protection", bg=s_bg,
                 fg=s_fg, font=UF(8, "bold"), anchor="w").pack(side="left")
        tk.Label(prot_card.body, text="Physical disk & lock safety enabled",
                 bg=s_bg, fg=C["muted"], font=UF(7), anchor="w").pack(fill="x", pady=(2, 0))
        self.update_idletasks()
        _apply_sidebar_scroll()

    def toggle_sidebar(self):
        """Collapse or expand the target drive sidebar cleanly."""
        if not hasattr(self, "_sidebar_rail"):
            return
        self._sidebar_collapsed = not self._sidebar_collapsed
        if self._sidebar_collapsed:
            self.sidebar.pack_forget()
            self._sidebar_rail.pack(side="left", fill="y", before=self._sidebar_div)
        else:
            self._sidebar_rail.pack_forget()
            self.sidebar.pack(side="left", fill="y", before=self._sidebar_div)

    def _build_sidebar(self):
        sb = self.sidebar_inner

        # ── Bootstrap 5 .nav-pills Workspace rail ─────────────────────────────
        ws_sec = tk.Frame(sb, bg=C["panel"])
        ws_sec.pack(fill="x", padx=14, pady=(12, 4))
        ws_hdr = tk.Frame(ws_sec, bg=C["panel"])
        ws_hdr.pack(fill="x", pady=(0, 4))
        tk.Label(ws_hdr, text="WORKSPACE", bg=C["panel"], fg=C["muted"],
                 font=UF(7, "bold")).pack(side="left")
        collapse_btn = styled_button(
            ws_hdr, "", self.toggle_sidebar, small=True, bold=True, icon="chevron-left",
        )
        collapse_btn.pack(side="right")
        add_tooltip(collapse_btn, "Collapse sidebar (Ctrl+B)")

        self._sb_nav_cards: Dict[str, dict] = {}
        self._sb_nav_order = [
            ("dashboard", "grid-1x2", "Dashboard"),
            ("create", "plus-circle", "Create Multiboot"),
            ("addqueue", "collection", "Add Multiple"),
            ("autodl", "cloud-arrow-down", "Auto Download"),
            ("installed", "usb-drive", "Installed"),
            ("osimage", "hdd-stack", "OS Image"),
            ("backup", "hdd", "Backup & Restore"),
            ("lanshare", "broadcast", "LAN Share"),
            ("about", "sliders", "Settings & About"),
        ]
        for tab_id, glyph, title in self._sb_nav_order:
            nc = RoundedCard(
                ws_sec, bg=C["panel"], border=C["panel"],
                outer_bg=C["panel"], radius=scaled(8), padx=10, pady=6, pad=1,
            )
            row_n = tk.Frame(nc.body, bg=C["panel"])
            row_n.pack(fill="x")
            ic_n = tk.Canvas(row_n, width=scaled(16), height=scaled(16),
                             bg=C["panel"], highlightthickness=0, bd=0)
            ic_n.pack(side="left", padx=(0, 9))
            draw_bs_icon(ic_n, glyph, C["muted"], size=scaled(16))
            lbl_n = tk.Label(row_n, text=title, bg=C["panel"], fg=C["muted"],
                             font=UF(8, "bold"), anchor="w")
            lbl_n.pack(side="left", fill="x", expand=True)

            def _on_nav_enter(_e=None, t=tab_id):
                if getattr(self, "current_tab", "") == t:
                    return
                meta = self._sb_nav_cards.get(t)
                if not meta:
                    return
                hv_bg = C["panel2"]
                meta["card"].set_colors(fill=hv_bg, border=C["border"])
                meta["row"].configure(bg=hv_bg)
                meta["icon"].configure(bg=hv_bg)
                meta["lbl"].configure(bg=hv_bg, fg=C["text"])
                draw_bs_icon(meta["icon"], meta["glyph"], C["text"], size=scaled(16))

            def _on_nav_leave(_e=None, t=tab_id):
                if getattr(self, "current_tab", "") == t:
                    return
                meta = self._sb_nav_cards.get(t)
                if not meta:
                    return
                meta["card"].set_colors(fill=C["panel"], border=C["panel"])
                meta["row"].configure(bg=C["panel"])
                meta["icon"].configure(bg=C["panel"])
                meta["lbl"].configure(bg=C["panel"], fg=C["muted"])
                draw_bs_icon(meta["icon"], meta["glyph"], C["muted"], size=scaled(16))

            for w_ in (nc, nc.body, row_n, ic_n, lbl_n):
                w_.configure(cursor="hand2")
                w_.bind("<Button-1>", lambda _e, t=tab_id: self.switch_tab(t))
                w_.bind("<Enter>", _on_nav_enter, add="+")
                w_.bind("<Leave>", _on_nav_leave, add="+")
            self._sb_nav_cards[tab_id] = {
                "card": nc, "row": row_n, "icon": ic_n, "lbl": lbl_n, "glyph": glyph,
            }
            # Expose workspace label via tab_btns so badge counters update cleanly
            self.tab_btns[tab_id] = lbl_n
        self._refresh_tab_strip()

        divider(sb).pack(fill="x", padx=14, pady=(8, 4))

        sec = tk.Frame(sb, bg=C["panel"])
        sec.pack(fill="x", padx=14, pady=(8, 8))
        hdr = tk.Frame(sec, bg=C["panel"])
        hdr.pack(fill="x")
        tk.Label(hdr, text="TARGET DRIVE", bg=C["panel"], fg=C["muted"],
                 font=UF(8, "bold")).pack(side="left")
        # Status chip: Prepared / Not set up / Protected / Working...
        self._status_chip = RoundedBadge(
            hdr, text="", bg=C["panel2"], fg=C["muted"],
            border=C["border"], outer_bg=C["panel"], font=UF(8, "bold"), padx=8, pady=2,
        )
        self._status_chip_tip = add_tooltip(self._status_chip, "")

        row = tk.Frame(sec, bg=C["panel"])
        row.pack(fill="x", pady=(6, 0))
        self.drive_combo = ttk.Combobox(row, state="readonly", font=UF(9),
                                         style="Drive.TCombobox")
        self.drive_combo.pack(side="left", fill="x", expand=True)
        self.drive_combo.bind("<<ComboboxSelected>>", self.on_drive_change)
        refresh_btn = IconSpinnerButton(row, "↺", self.refresh_drives, size=28)
        refresh_btn.pack(side="left", padx=(6, 0))
        add_tooltip(refresh_btn, "Rescan for connected drives")
        self.refresh_btn = refresh_btn

        # Drive hardware summary card with dynamic rounded border + status accent
        info_card_outer = RoundedCard(sb, bg=C["panel2"], border=C["border"],
                                      outer_bg=C["panel"], radius=scaled(10), pad=4)
        info_card_outer.pack(fill="x", padx=14, pady=(2, 10))
        self._drive_info_card = info_card_outer
        info_card = info_card_outer.body
        self._drive_card_stripe = tk.Frame(info_card, bg=C["border"], width=3)
        self._drive_card_stripe.pack(side="left", fill="y", padx=(2, 0), pady=2)
        info_inner = tk.Frame(info_card, bg=C["panel2"])
        info_inner.pack(side="left", fill="both", expand=True)
        info = tk.Frame(info_inner, bg=C["panel2"])
        info.pack(fill="x", padx=10, pady=(8, 6))
        self._drive_info_val_lbls: Dict[str, tk.Label] = {}
        for attr in ("Model", "Bus", "Label", "Filesystem", "Size", "Protection", "Status"):
            row2 = tk.Frame(info, bg=C["panel2"])
            row2.pack(fill="x", pady=1)
            tk.Label(row2, text=attr, bg=C["panel2"], fg=C["muted"],
                     font=UF(9), width=10, anchor="w").pack(side="left")
            var = StringVar(value="-")
            val_font = (UF(9, "bold") if attr in ("Status", "Filesystem", "Protection")
                        else (MF(9) if attr == "Size" else UF(9)))
            val_lbl = tk.Label(row2, textvariable=var, bg=C["panel2"], fg=C["text"],
                               font=val_font, anchor="w")
            val_lbl.pack(side="left", fill="x", expand=True)
            self._drive_info_val_lbls[attr.lower()] = val_lbl
            setattr(self, f"drive_{attr.lower()}_var", var)

        bar_frame = tk.Frame(info_inner, bg=C["panel2"])
        bar_frame.pack(fill="x", padx=10, pady=(2, 9))
        drive_pbar = RoundedProgressBar(bar_frame, height=scaled(7),
                                        track_color=C["bg"], fill_color=C["accent"],
                                        outer_bg=C["panel2"])
        drive_pbar.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.drive_bar = drive_pbar.bar
        self.drive_pct_var = StringVar(value="0%")
        tk.Label(bar_frame, textvariable=self.drive_pct_var, bg=C["panel2"],
                 fg=C["muted"], font=MF(8, "bold")).pack(side="left")

        prep = tk.Frame(sb, bg=C["panel"])
        prep.pack(fill="x", padx=14, pady=(0, 10))
        self.prep_frame = prep

        prep_row = tk.Frame(prep, bg=C["panel"])
        prep_row.pack(fill="x")
        self.prep_chk = styled_button(prep_row, "Prepare Drive\u2026",
                                      command=self.on_prepare_click, bold=True, icon="shield-check")
        self.prep_chk.pack(side="left", fill="x", expand=True)

        self.prep_chk_spinner = Spinner(prep_row, size=14, bg=C["panel"])
        self.prep_chk_spinner.pack(side="left", padx=(6, 0))

        self.prep_ver_lbl = tk.Label(prep_row, text="", bg=C["panel"], fg=C["success"],
                                     font=UF(9, "bold"), anchor="w", justify="left",
                                     wraplength=235)

        add_tooltip(self.prep_chk,
                    "Install the YUMI bootloader on this drive so distros can be added. "
                    "For a drive that isn't set up yet, the whole disk is erased first - "
                    "every volume or partition on it (you'll be asked to confirm); a drive "
                    "that's already a YUMI drive is just updated.")
        self.prep_hint = tk.Label(prep, text="", bg=C["panel"], fg=C["muted"],
                                  font=UF(8), wraplength=240, justify="left")
        self.prep_hint.pack(anchor="w", pady=(6, 0))
        self.prep_retry_lbl = tk.Label(prep, text="Retry reading version", bg=C["panel"],
                                       fg=C["accent"], font=UF(9, "underline"),
                                       cursor="hand2")
        self.prep_retry_lbl.bind("<Button-1>", lambda _e: self._retry_vtoy_version())
        self.prep_reinstall_lbl = tk.Label(prep, text="Reinstall / change Secure Boot\u2026",
                                           bg=C["panel"], fg=C["accent"],
                                           font=UF(9, "underline"), cursor="hand2")
        self.prep_reinstall_lbl.bind("<Button-1>", lambda _e: self.on_prepare_click())
        add_tooltip(self.prep_reinstall_lbl,
                    "Rewrites the bootloader on this drive (your ISOs are not touched) - "
                    "for repairs, or to switch Secure Boot support on or off.")

        divider(sb).pack(fill="x", padx=14, pady=(2, 4))

        # ── (1) Browse for ISO - hidden until distro selected ────────────────
        self.iso_sec = tk.Frame(sb, bg=C["panel"])
        tk.Label(self.iso_sec, text="1 · SOURCE IMAGE", bg=C["panel"], fg=C["muted"],
                 font=UF(8, "bold")).pack(anchor="w", pady=(0, 4))
        iso_card = RoundedCard(self.iso_sec, bg=C["panel2"], border=C["border"],
                               outer_bg=C["panel"], radius=scaled(8), pad=4)
        iso_card.pack(fill="x", pady=(0, 6))
        iso_box = iso_card.body
        self._iso_box_card = iso_card
        self._iso_box = iso_box
        self.iso_label = tk.Label(iso_box, text="No file selected", bg=C["panel2"],
                                  fg=C["muted"], font=UF(9),
                                  wraplength=230, justify="left", anchor="w")
        self.iso_label.pack(fill="x", padx=9, pady=7)
        self.browse_btn = styled_button(self.iso_sec, "Browse for ISO…", self.browse_iso, accent=True, icon="folder2-open")
        self.browse_btn.pack(fill="x")
        self.download_iso_btn = styled_button(self.iso_sec, "Download ISO…",
                                               self.on_download_iso_click, accent=False, icon="cloud-arrow-down")
        add_tooltip(self.download_iso_btn,
                    "Adds this distro to the download queue and starts it. You can keep picking "
                    "more distros while it downloads - progress shows below, and the Auto Download "
                    "and Add Multiple tabs show the whole queue.")

        # ── (2) Create Persistence - hidden until distro selected + supports it
        self.persist_sec = tk.Frame(sb, bg=C["panel"])
        self.persist_chk = ToggleSwitch(self.persist_sec, "Create persistence",
                                        variable=self.persist_var,
                                        command=self._update_persist_row,
                                        bg=C["panel"])
        self.persist_chk.pack(anchor="w", pady=(2, 2))
        add_tooltip(self.persist_chk,
                    "Set aside space on the drive to save files and "
                    "settings between boots, instead of resetting every "
                    "time like a normal live USB.")
        self.persist_row = tk.Frame(self.persist_sec, bg=C["panel"])
        self.persist_row.pack(fill="x", pady=(4, 0))

        # ── Continuous slider (casper / writable / vtoycow) ───────────────────
        self.persist_slider_frame = tk.Frame(self.persist_row, bg=C["panel"])
        self.persist_slider_frame.pack(fill="x")
        self.persist_size_lbl = tk.Label(self.persist_slider_frame, text="Size: 4096 MB (4 GB)",
                                         bg=C["panel"], fg=C["accent"], font=UF(9, "bold"))
        self.persist_size_lbl.pack(anchor="w")
        self.persist_slider = styled_scale(
            self.persist_slider_frame,
            variable=self.persist_mb_var,
            from_=512, to=32768,
            resolution=512,
            bg=C["panel"],
            command=self._on_persist_slider,
        )
        self.persist_slider.pack(fill="x", pady=(4, 0))

        # ── Fixed size picker (live/Debian zip method) ────────────────────────
        self.persist_live_frame = tk.Frame(self.persist_row, bg=C["panel"])
        tk.Label(self.persist_live_frame, text="Persistence size:",
                 bg=C["panel"], fg=C["muted"], font=UF(9)).pack(anchor="w")
        for label, val in (("8 GB", "8192"), ("16 GB", "16384"), ("32 GB", "32768")):
            tk.Radiobutton(
                self.persist_live_frame, text=label,
                variable=self.persist_live_var, value=val,
                bg=C["panel"], fg=C["text"], activebackground=C["panel"],
                selectcolor=C["panel2"], font=UF(9),
                bd=0, highlightthickness=0, cursor="hand2",
                command=self._update_persist_row,
            ).pack(anchor="w", padx=(8, 0))

        # ── VHD size (shown only for Windows-On-VHD distros) ─────────────────
        self.vhd_sec = tk.Frame(sb, bg=C["panel"])
        tk.Label(self.vhd_sec, text="VHD SIZE",
                 bg=C["panel"], fg=C["muted"], font=UF(8, "bold")).pack(anchor="w")
        vhd_row = tk.Frame(self.vhd_sec, bg=C["panel"])
        vhd_row.pack(fill="x", pady=(2, 0))
        self.vhd_size_lbl = tk.Label(vhd_row, text="30000 MB (~30 GB)",
                                     bg=C["panel"], fg=C["accent"],
                                     font=UF(9, "bold"))
        self.vhd_size_lbl.pack(anchor="w")
        self.vhd_slider = styled_scale(
            self.vhd_sec,
            variable=self.vhd_size_mb_var,
            from_=10000, to=128000,
            resolution=1000,
            bg=C["panel"],
            command=self._on_vhd_slider,
        )
        self.vhd_slider.pack(fill="x", pady=(4, 0))

        # ── (3) Add to USB Drive - hidden until ISO is selected ───────────────
        self.install_sec = tk.Frame(sb, bg=C["panel"])
        self.install_btn = styled_button(self.install_sec, "Add to USB Drive",
                                         self.do_install, success=True, icon="lightning-charge")
        self.install_btn.pack(fill="x", pady=(4, 12))

    def _tabs_wanted(self) -> Set[str]:
        d = self.selected_drive
        prepared = bool(d and "error" not in d and d.get("prepared"))
        want = set(self._TABS_ALWAYS)
        if prepared:
            want |= {"addqueue", "autodl", "installed", "lanshare"}
            if getattr(self, "_osimg_tab_ok", False):
                want.add("osimage")
        else:
            # Never take away a tab that holds work in progress for THIS drive: queued/running
            # downloads and copies tagged with the selected drive (work belonging to other
            # drives must not keep these tabs open here), or a LAN Share server's Stop button.
            _cur_key = self._autodl_drive_key(d)
            def _busy(queue_, states):
                return any(isinstance(it, dict) and it.get("state") in states
                           and it.get("drive_key") == _cur_key for it in (queue_ or []))
            if (_busy(getattr(self, "_autodl_queue", None), ("downloading", "queued_dl"))
                    or _busy(getattr(self, "_drop_queue", None), ("running", "queued"))):
                want |= {"addqueue", "autodl"}
            if getattr(self, "_lan_server", None):
                want.add("lanshare")
        return want

    def _refresh_tab_strip(self):
        """Lay out the sidebar workspace nav items for the current drive. Cheap and idempotent:
        does nothing unless the set of visible tabs changed. If the open tab just went away
        (the drive became unprepared), fall back to Create."""
        if not getattr(self, "_sb_nav_cards", None):
            return
        want = self._tabs_wanted()
        if want == getattr(self, "_visible_tabs", None):
            return
        self._visible_tabs = want
        self._sync_sidebar_nav(want=want, active_tab=getattr(self, "current_tab", "dashboard"))
        if getattr(self, "panels", None) and self.current_tab not in want:
            self.switch_tab("create")

    def _sync_sidebar_nav(self, want: Optional[Set[str]] = None, active_tab: Optional[str] = None):
        cards = getattr(self, "_sb_nav_cards", None)
        if not cards:
            return
        allowed = want if want is not None else self._tabs_wanted()
        cur = active_tab or getattr(self, "current_tab", "dashboard")
        for t, _g, _lbl in self._sb_nav_order:
            meta = cards[t]
            card = meta["card"]
            card.pack_forget()
        for t, _g, _lbl in self._sb_nav_order:
            if t not in allowed:
                continue
            meta = cards[t]
            is_act = (t == cur)
            if is_act:
                bg_c = C.get("bs_primary", C["accent"])
                brd_c = C.get("bs_primary_border", bg_c)
                fg_c = "#ffffff"
            else:
                bg_c = C["panel"]
                brd_c = C["panel"]
                fg_c = C["muted"]
            meta["card"].set_colors(fill=bg_c, border=brd_c)
            meta["row"].configure(bg=bg_c)
            meta["icon"].configure(bg=bg_c)
            meta["lbl"].configure(bg=bg_c, fg=fg_c)
            draw_bs_icon(meta["icon"], meta["glyph"], fg_c, size=scaled(16))
            meta["card"].pack(fill="x", pady=1)

    def _apply_osimage_tab_visibility(self, visible: bool):
        """Record whether the selected drive can take an OS image (enough reserved space) and
        update the strip; the tab still needs a prepared drive to be shown."""
        self._osimg_tab_ok = bool(visible)
        self._refresh_tab_strip()

    def _osimg_tab_refresh(self, d: Optional[dict]):
        """Decide whether the OS Image tab is offered for the selected drive: only a YUMI drive
        prepared with at least OSIMG_MIN_RESERVED_BYTES (6 GB) of reserved space. The check reads
        the drive's partition layout, so it runs in a worker thread; the tab keeps its current
        state until the answer arrives (no flicker), and a stale answer for a drive that is no
        longer selected is dropped."""
        if not hasattr(self, "tab_btns"):
            return
        self._osimg_tab_token = getattr(self, "_osimg_tab_token", 0) + 1
        token = self._osimg_tab_token
        if not d or "error" in d:
            self._apply_osimage_tab_visibility(False)
            return
        if IS_WINDOWS and not d.get("has_ventoy"):
            self._apply_osimage_tab_visibility(False)       # not a YUMI drive - nothing to inspect
            return

        def worker():
            reserved = _osimg_reserved_bytes(d)

            def apply():
                if token != self._osimg_tab_token:
                    return
                self._apply_osimage_tab_visibility(reserved >= OSIMG_MIN_RESERVED_BYTES)
            try:
                self._post_ui(apply)
            except Exception:
                ignored()
        threading.Thread(target=worker, daemon=True).start()

    def switch_tab(self, tab: str):
        if getattr(self, "_visible_tabs", None) is not None and tab not in self._visible_tabs:
            self._refresh_tab_strip()                   # the drive may have just changed
            if tab not in self._visible_tabs:
                tab = "create"                          # never show a panel whose tab is hidden
        self.current_tab = tab
        self._sync_sidebar_nav(active_tab=tab)
        for t, panel in self.panels.items():
            if t == tab:
                panel.pack(fill="both", expand=True)
            else:
                panel.pack_forget()
        if tab == "dashboard":
            try:
                self._refresh_dashboard()
            except Exception:
                ignored()
        elif tab == "installed":
            self.refresh_installed()
        elif tab == "osimage":
            try:
                self._boot_toggle_refresh()
                self._osimg_status_refresh()
            except Exception:
                ignored()

    @staticmethod
    def _format_drive_label(d: dict) -> str:
        """
        Build a combobox label that identifies the physical disk the way
        classic YUMI's installer did: drive letter(s) + "(Disk N)" on
        Windows, /dev/sdX (+ partition) on Linux. Falls back gracefully
        if disk_num / device info wasn't resolvable.
        """
        name = (d.get("label") or "?").strip()
        fs   = d.get("fs", "?") or "?"
        size = d.get("total_gb", 0) or 0

        if d.get("unformatted"):
            if IS_WINDOWS:
                disk_num = d.get("disk_num", d.get("phys_drive", "?"))
                if d.get("linux_filesystem"):
                    return f"Disk {disk_num}  (Linux filesystem, {size:.1f}GB)"
                return f"Disk {disk_num}  (No readable filesystem, {size:.1f}GB)"
            ident = d.get("partition") or d.get("device") or "?"
            return f"{ident}  (No readable filesystem, {size:.1f}GB)"

        if IS_WINDOWS:
            letters = d.get("letters") or [(d.get("device") or d.get("path", "")).rstrip("\\")]
            letter_str = " ".join(l for l in letters if l) or "?"
            disk_num = d.get("disk_num", "")
            ident = f"{letter_str} (Disk {disk_num})" if disk_num else letter_str
        else:
            dev  = d.get("device", "")            # e.g. /dev/sdb
            part = d.get("partition", "")          # e.g. /dev/sdb1
            ident = part or dev or "?"

        label = f"{ident}  {name}  ({fs}, {size:.1f}GB)"
        if not d.get("prepared") and not d.get("protected"):
            label += "  - not a YUMI drive"
        if d.get("protected") == "running":
            label += "  [running from - protected]"
        elif d.get("protected"):
            label += "  [protected]"
        return label

    @staticmethod
    def _drive_fingerprint(drives: List[dict]) -> tuple:
        """Cheap identity snapshot of the currently visible drive set - just
        enough to notice a drive was plugged in or removed, without redoing
        all the label/status formatting work refresh_drives() does. Compared
        between polls; a change triggers a real refresh_drives() call."""
        keys = []
        for d in drives:
            if d.get("error"):
                continue
            if IS_WINDOWS:
                keys.append(d.get("disk_num") or d.get("device") or d.get("path", ""))
            else:
                keys.append(d.get("device") or d.get("path", ""))
        return tuple(sorted(keys))

    def _start_refresh_spinner(self):
        """Animates the sidebar's ↺ refresh button while a background
        drive scan (refresh_drives()) is in flight - covers both a
        manual click and a poller-triggered refresh (_apply_drive_poll_fp
        below), since both go through refresh_drives(). Disables the
        button for the duration too, since clicking it again mid-scan
        would just bump _drive_scan_token and abandon the in-flight
        result anyway.

        refresh_btn is an IconSpinnerButton: its busy state is a
        fixed-size, anti-aliased breathing dot drawn in place of the
        icon (see _make_breath_frames), so - unlike the old ASCII
        "|/-\\" text-swap approach - the button never changes size and
        the combobox next to it never gets bumped.

        start()/stop() on the widget are already idempotent, matching
        the no-op-if-already-spinning behavior this used to hand-roll
        here (a poller-triggered refresh can land while a manual click's
        scan is still in flight, before the first result has come back)."""
        self.refresh_btn.start()

    def _stop_refresh_spinner(self):
        self.refresh_btn.stop()

    def _show_toast(self, message: str, kind: str = "info"):
        """Small, non-modal, auto-dismissing notification card in the
        bottom-right corner of the main window."""
        color = {"success": C["success"], "warn": C["warn"]}.get(kind, C["accent"])

        toast = tk.Toplevel(self)
        toast.overrideredirect(True)
        try:
            toast.attributes("-topmost", True)
        except tk.TclError:
            pass
        toast.configure(bg=C["border"])

        card = tk.Frame(toast, bg=C["panel2"])
        card.pack(fill="both", expand=True, padx=1, pady=1)
        stripe = tk.Frame(card, bg=color, width=4)
        stripe.pack(side="left", fill="y")
        lbl = tk.Label(card, text=message, bg=C["panel2"], fg=C["text"],
                       font=UF(9, "bold"), padx=14, pady=10,
                       wraplength=scaled(280), justify="left")
        lbl.pack(side="left")

        toast.update_idletasks()
        w, h = toast.winfo_reqwidth(), toast.winfo_reqheight()
        margin = scaled(16)
        stack_offset = sum(t.winfo_reqheight() + scaled(8) for t in self._active_toasts)
        x = self.winfo_x() + self.winfo_width() - w - margin
        y = self.winfo_y() + self.winfo_height() - h - margin - stack_offset
        toast.geometry(f"{w}x{h}+{x}+{y}")

        self._active_toasts.append(toast)

        def dismiss(_event=None):
            if toast in self._active_toasts:
                self._active_toasts.remove(toast)
            try:
                toast.destroy()
            except tk.TclError:
                pass

        toast.after(3500, dismiss)
        for w_ in (toast, card, stripe, lbl):
            w_.bind("<Button-1>", dismiss)

    def _poll_drive_changes(self):
        """Background poll for drives being plugged in or unplugged, so the
        sidebar list updates on its own instead of requiring the manual ↺
        button. Skipped while a job is running - a backup/restore/clone may
        be holding exclusive locks or an offline disk mid-operation, and
        there's no value in refreshing the list while that's in progress
        anyway (see _refresh_drives_and_status, which already does a
        deliberate refresh once the job finishes).

        Also skipped while _refresh_drives_and_status/_refresh_drives_poll
        is running its post-job settle retries (self._post_job_settling).
        That sequence passes match_device so it can reselect a drive that
        got reassigned a new letter (e.g. after Ventoy's fresh install) -
        without this guard, this independent timer fires on its own
        ~1.5s cadence (the same cadence _refresh_drives_poll uses for its
        retries) and can kick off its own untargeted refresh_drives() call
        in between. Both calls share self._drive_scan_token, and only the
        most-recently-*started* scan's result is ever applied - so an
        untargeted scan started after the targeted one wins the race
        regardless of which one is actually correct, discards the correct
        match, and falls back to reselecting whatever now happens to be
        first in the list.

        Skips starting a new scan if the previous one hasn't returned yet
        (see _drive_poll_scanning) - even the lightweight identity scan
        this uses (poll_drive_identities - see its docstring for why it's
        much cheaper than a full list_drives() call) still means a
        subprocess on Linux (lsblk), so without this guard a short
        interval could let scans pile up under load. The timer itself
        still fires on schedule either way; only the actual scan is
        skipped when one's already running.
        """
        if (self._job_queue is None and not self._drive_poll_scanning
                and not self._post_job_settling and not getattr(self, "_ejecting", False)):
            self._drive_poll_scanning = True

            def worker():
                try:
                    fp = poll_drive_identities(all_drives=True)
                except Exception:
                    fp = None
                self._post_ui(self._apply_drive_poll_fp, fp)

            threading.Thread(target=worker, daemon=True).start()
        self.after(1500, self._poll_drive_changes)

    def _apply_drive_poll_fp(self, fp: Optional[tuple]):
        """Runs on the main thread with the result of a background
        _poll_drive_changes() scan. fp is None if that scan raised."""
        self._drive_poll_scanning = False
        if fp is None:
            return
        if self._drive_poll_fp is None:
            self._drive_poll_fp = fp  # first run - just establish baseline
        elif fp != self._drive_poll_fp and fp == self._drive_poll_pending_fp:
            # Same new state seen twice - confirmed, not just USB
            # enumeration settling mid-plug. fp is already just a tuple
            # of drive letters (Windows) or disk names (Linux) - see
            # poll_drive_identities()'s docstring - so a plain set diff
            # against the previous confirmed reading is enough to know
            # exactly what appeared/disappeared, with no need to wait
            # for the full refresh_drives() scan below to get labels.
            old, new = set(self._drive_poll_fp), set(fp)
            for ident in sorted(new - old):
                self._show_toast(f"USB drive connected: {_format_drive_fp_id(ident)}",
                                  kind="success")
            for ident in sorted(old - new):
                self._show_toast(f"USB drive removed: {_format_drive_fp_id(ident)}",
                                  kind="warn")
            self._drive_poll_fp = fp
            self.refresh_drives()
        self._drive_poll_pending_fp = fp

    def refresh_drives(self, on_done: Optional[Callable[[], None]] = None,
                       match_device: Optional[str] = None):
        """Rescan for connected drives without blocking the UI thread.

        list_drives() shells out to PowerShell/WMI on Windows (or lsblk on
        Linux), which can take anywhere from a few hundred ms to several
        seconds. Running that directly on the Tk mainloop thread would
        freeze the whole window - including unrelated controls like the
        "Show all drives" checkbox - for the entire duration. Instead the
        scan runs in a background thread and its result is applied on the
        main thread via self.after(), the same handoff pattern _poll_job()
        already uses for job output.

        If on_done is given, it's called on the main thread once the scan
        has been applied to the UI - use this instead of assuming
        refresh_drives() itself has finished by the time it returns, since
        it now returns immediately.

        match_device, if given, overrides the usual "reselect whatever was
        previously selected" behavior - use this when a job (e.g. Prepare
        Drive) reports it ended up acting on a different device than what
        was selected (Ventoy can reassign the drive letter on a fresh
        install), so the refresh reselects the drive that was actually
        prepared instead of falling back to the first one in the list.
        """
        self._start_refresh_spinner()
        self._drive_scan_token += 1
        token = self._drive_scan_token

        def worker(token=token):
            try:
                drives = list_drives(all_drives=True)
            except Exception as e:
                drives = [{"error": f"Drive scan failed - {type(e).__name__}: {e}"}]
            self._drive_scan_queue.put((token, drives, on_done, match_device))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_drive_scan_queue(self):
        """Runs on the main thread every 100ms - drains _drive_scan_queue
        (filled by refresh_drives()'s background worker) and applies each
        result via _apply_drive_scan. See the comment above the queue's
        creation in __init__ for why results are handed off through a
        queue instead of the worker calling self.after() directly."""
        try:
            while True:
                token, drives, on_done, match_device = self._drive_scan_queue.get_nowait()
                self._apply_drive_scan(token, drives, on_done, match_device)
        except queue.Empty:
            pass
        self.after(100, self._poll_drive_scan_queue)

    def _apply_drive_scan(self, token: int, drives: List[dict],
                           on_done: Optional[Callable[[], None]] = None,
                           match_device: Optional[str] = None):
        """Runs on the main thread - applies a background list_drives()
        result to the UI. Ignored if a newer scan was started meanwhile
        (token mismatch) so a slow scan can never overwrite a more recent
        one that happened to finish first."""
        # Stopped unconditionally, before the token check below - this
        # runs for every scan result the queue delivers, including a
        # stale/superseded one, so the spinner can never get stuck running
        # past whenever the NEXT result (of any kind) arrives. See
        # _start_refresh_spinner()'s docstring.
        self._stop_refresh_spinner()
        if token != self._drive_scan_token:
            return
        self._drives_scanned = True      # the Create tab stops saying "Looking for USB drives"

        # Remember which device was selected so we can restore it after
        # refresh - unless the caller told us to look for a specific device
        # instead (match_device), which takes priority.
        prev_device = match_device or ""
        if not prev_device and self.selected_drive:
            prev_device = (self.selected_drive.get("device") or
                           self.selected_drive.get("partition") or
                           self.selected_drive.get("path", ""))

        self.drives = drives
        valid  = [d for d in self.drives if "error" not in d]
        labels = [self._format_drive_label(d) for d in valid]
        self.drive_combo["values"] = labels
        # Widen the popdown listbox to fit the longest label right now,
        # rather than trying to catch it right before the dropdown opens -
        # see _size_drive_combo_popdown's docstring for why.
        self._size_drive_combo_popdown()

        if not labels:
            scan_error = next((d.get("error") for d in self.drives if d.get("error")), None)
            self.drive_combo.set(scan_error or "No drives found")
            self.selected_drive = None
            self._update_drive_info(None)
            # A caller waiting on a specific target_device (e.g. Ventoy's
            # reassigned letter) needs to know we found nothing, not just
            # that the combo is empty - see match_found below.
            self._last_match_found = not match_device
            if on_done:
                on_done()
            return

        # Re-select the previously chosen drive by matching device path
        restore_idx  = 0
        match_found  = not match_device  # no explicit target => nothing to match
        if prev_device:
            for i, d in enumerate(valid):
                if (d.get("device") == prev_device or
                        d.get("partition") == prev_device or
                        d.get("path") == prev_device):
                    restore_idx = i
                    match_found = True
                    break
        elif not match_device:
            # Genuine first-launch case: nothing was previously selected
            # and no specific target is being waited for (that's the
            # match_device flow below, e.g. Ventoy reassigning a letter
            # mid-install - untouched here so its own fallback-to-0
            # retry signal keeps working). Three-tier default instead of
            # always landing on whatever enumerates first (often the
            # system's own boot drive):
            #   1. First drive already organized as YUMI.
            #   2. Failing that, first drive prepared under anything else
            #      (UUI-Python's own folder, or a bare Ventoy install with
            #      no organizing folder at all - org_root is None but
            #      prepared is still True, see drive_status()).
            #   3. Failing that, whatever's first on the list, prepared
            #      or not - the previous, only behavior.
            found = next((i for i, d in enumerate(valid)
                          if d.get("prepared") and d.get("org_root") == "YUMI"), None)
            if found is None:
                found = next((i for i, d in enumerate(valid) if d.get("prepared")), None)
            restore_idx = found if found is not None else 0

        # Tells the caller (_refresh_drives_poll) whether the target drive
        # was found or we fell back to index 0 because it hasn't appeared yet
        # (e.g. Ventoy moved it from H: to F:), so it keeps polling until it does.
        self._last_match_found = match_found

        self.drive_combo.current(restore_idx)
        self.on_drive_change()
        if on_done:
            on_done()

    def _post_ui(self, fn: Callable, *args, **kw) -> None:
        """Schedule a callback to run safely on the Tk main thread via _ui_queue
        so background worker threads never call Tcl/Tk methods off-thread."""
        q_ui = getattr(self, "_ui_queue", None)
        if q_ui is not None:
            q_ui.put((fn, args, kw))

    def _run_bg_action(self, status_msg: str, work_fn: Callable,
                       on_ready: Callable, on_error: Optional[Callable] = None) -> None:
        """Run blocking hardware/I/O inspection *work_fn* off the Tk thread so the UI
        stays responsive, then invoke *on_ready(result)* on the main thread."""
        if getattr(self, "_bg_ui_pending", False):
            return
        self._bg_ui_pending = True
        try:
            self.configure(cursor="watch")
        except Exception:
            ignored()
        if status_msg and hasattr(self, "set_status"):
            try:
                self.set_status(status_msg)
            except Exception:
                ignored()

        def _worker():
            try:
                res = work_fn()
                err = None
            except Exception as exc:
                res = None
                err = exc

            def _finish():
                self._bg_ui_pending = False
                try:
                    if not self.winfo_exists():
                        return
                    self.configure(cursor="")
                except Exception:
                    return
                if err is not None:
                    if on_error is not None:
                        on_error(err)
                    else:
                        messagebox.showerror("Operation failed", str(err))
                else:
                    on_ready(res)

            self._post_ui(_finish)

        threading.Thread(target=_worker, daemon=True).start()

    def _poll_ui_queue(self):
        """Drain background-posted UI callbacks on the main thread."""
        q_ui = getattr(self, "_ui_queue", None)
        if q_ui is not None:
            for _ in range(40):
                try:
                    fn, args, kw = q_ui.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn(*args, **kw)
                except Exception:
                    ignored()
        self.after(16, self._poll_ui_queue)

    def _refresh_drive_data_async(self, d: Optional[dict],
                                  on_done: Optional[Callable[[], None]] = None):
        """Run _refresh_drive_data(d) on a background worker thread so slow USB
        flush/enumeration after an install or drive switch never stalls the Tk
        main loop ('Not Responding')."""
        if not d:
            if on_done:
                on_done()
            return
        self._drive_data_token += 1
        token = self._drive_data_token
        snap = dict(d)

        def worker(tok=token, target=d, copy_d=snap, cb=on_done):
            try:
                self._refresh_drive_data(copy_d)
            except Exception:
                ignored()
            self._drive_data_queue.put((tok, target, copy_d, cb))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_drive_data_queue(self):
        """Drain background _refresh_drive_data results safely on the Tk main thread."""
        try:
            while True:
                tok, target, copy_d, cb = self._drive_data_queue.get_nowait()
                if tok != self._drive_data_token:
                    continue
                target.update(copy_d)
                if target is self.selected_drive:
                    self._update_drive_info(target)
                    self.refresh_installed()
                if cb:
                    cb()
        except queue.Empty:
            pass
        self.after(100, self._poll_drive_data_queue)

    def _refresh_drive_data(self, d: dict):
        """
        Mount the drive ONCE, gather both status fields and the installed-ISO
        list, then unmount. Storing the installed list on d["_installed"]
        means refresh_installed() can just render from it instead of doing
        its own separate mount - switching drives in quick succession used to
        chain multiple mount/unmount cycles on the same device, which on
        Linux (where mounting goes through udisksctl/automount) could race
        and momentarily show data left over from the previous drive.
        """
        root_path = d.get("path") or d.get("device", "")
        root = drive_root(root_path, readonly=True) if root_path else None
        if not root:
            d["_installed"] = None  # sentinel: drive not accessible
            return
        try:
            d.update(drive_status(root))
            used_gb, total_gb = _disk_usage(str(root))
            d["used_gb"]    = used_gb
            d["total_gb"]   = total_gb
            d["path"]       = str(root)
            d["_installed"] = scan_installed_details(root)
        finally:
            drive_root_cleanup(root)

    def _size_drive_combo_popdown(self, event=None):
        """Widen the drive Combobox's dropdown *list* to fit its longest
        entry, without touching the Combobox's own on-screen width (which
        stays fixed to fit the sidebar).

        ttk's internal ttk::combobox::PlacePopdown proc is what actually
        decides the popdown's on-screen size - and it sets the popdown
        toplevel's geometry to the combobox's own on-screen width via a
        literal `wm geometry` call, full stop. Configuring the internal
        listbox's -width (the previous approach here) does nothing useful:
        the toplevel is still clamped to the combobox's width regardless of
        what the listbox itself would prefer, so long drive labels stayed
        clipped no matter how wide the listbox was told to be.

        The one thing PlacePopdown *does* add on top of the combobox's own
        width is its -postoffset style option, so that's the lever this
        uses instead - widening just the popdown by however many pixels
        the longest entry needs beyond the combobox's own width, without
        changing the combobox's on-screen width at all.

        This relies on Tk 8.6.11+: earlier Tk had a core bug where
        PlacePopdown looked up -postoffset on the literal style name
        "TCombobox" rather than the combobox's own -style, which would
        have widened every combobox's popdown in the app instead of just
        this one (see the "Drive.TCombobox" dedicated-style comment where
        self.drive_combo is created). On Tk 8.6.11+, PlacePopdown looks up
        -postoffset on the combobox's actual style, so scoping it to
        "Drive.TCombobox" only affects this dropdown. On older Tk this
        quietly no-ops back to the combobox-matched default width.

        Called right after the drive list is (re)populated rather than
        bound to the click/keypress that opens the dropdown: opening a
        Combobox's popdown enters Tk's own internal (and not reliably
        pre-emptable) event handling for that click, so racing it with a
        same-event handler isn't dependable. Setting -postoffset ahead of
        time sidesteps that entirely - by the time anything actually opens
        the dropdown, PlacePopdown reads a -postoffset that's already
        correct.
        """
        combo = self.drive_combo
        values = combo.cget("values")
        if not values:
            return
        try:
            import tkinter.font as _tkfont
            font = _tkfont.Font(font=combo.cget("font"))
            longest_px = max(font.measure(v) for v in values)
            combo.update_idletasks()
            own_px = combo.winfo_width()
            if own_px <= 1:
                # Not realized/mapped yet - fall back to the configured
                # character width instead of a bogus 0/1px measurement.
                avg_char_px = font.measure("0") or 8
                own_px = int(combo.cget("width") or 0) * avg_char_px
            # +24px covers the popdown's internal padding and scrollbar so
            # the longest label doesn't still brush up against them.
            extra_px = max(0, (longest_px + 24) - own_px)
            style_name = combo.cget("style") or "TCombobox"
            combo.tk.call("ttk::style", "configure", style_name,
                          "-postoffset", f"0 0 {extra_px} 0")
        except tk.TclError:
            pass  # Popdown internals changed in this Tk build - fail quiet,

    def on_drive_change(self, event=None):
        idx   = self.drive_combo.current()
        valid = [d for d in self.drives if "error" not in d]
        if 0 <= idx < len(valid):
            d = valid[idx]
            # Record the selection FIRST. _refresh_drive_data() below does
            # real I/O (mounting, stat-ing the device) and can fail in ways
            # not fully controlled (e.g. raw/unformatted disks raising
            # OS-level errors) - if that happens after self.selected_drive
            # is already set to d, at worst the drive's cached info is
            # stale; the app still knows the user selected d. Assigning it
            # only after a successful refresh would instead leave
            # self.selected_drive on the previous drive while the combobox
            # visually shows the new one - meaning Prepare Drive (and
            # anything else) could silently act on the wrong, stale-
            # selected drive.
            self.selected_drive = d
            # Update UI immediately with known drive metadata, then refresh deep
            # USB status/installed list off the UI thread so the window stays snappy.
            self._refresh_drive_data_async(d)
        else:
            self.selected_drive = None
        self._update_drive_info(self.selected_drive)
        self._kick_system_scan(self.selected_drive)
        self.refresh_installed()
        # Auto Download queue rows are tagged with the drive they were
        # queued for; every drive change re-filters which rows are shown
        # (see _autodl_refresh_visibility) so switching drives never mixes
        # one drive's queue into another's - items for other drives just
        # keep running/waiting untouched underneath.
        self._autodl_refresh_visibility()
        self._drop_refresh_visibility()
        # Rescan for resumable .part files whenever a person actually picks
        # something from the dropdown (event is a real <<ComboboxSelected>>
        # Event object in that case) - always safe to re-run since each
        # .part file is only ever offered once (_autodl_seen_partials).
        #
        # refresh_drives() also calls this method on app startup and on
        # every periodic hotplug poll, with event=None. We still want the
        # very first time a given drive becomes selected - notably the
        # programmatic selection at startup - to trigger a scan (otherwise
        # a drive with a partial download sits there showing nothing in
        # Auto Download, and clicking Start reports "nothing queued", until
        # the person happens to reselect it via a real click). But we don't
        # want every silent background poll re-triggering a scan of a drive
        # that's already been checked, since that could surface a new row
        # while the person is looking at an unrelated tab. So: scan once
        # automatically per drive key (tracked in
        # _autodl_scanned_drive_keys), then only rescan that same drive
        # again on a deliberate reselect.
        current_key = self._autodl_drive_key(self.selected_drive)
        if event is not None:
            self._autodl_scan_for_resumable()
            if current_key:
                self._autodl_scanned_drive_keys.add(current_key)
        elif current_key and current_key not in self._autodl_scanned_drive_keys:
            self._autodl_scanned_drive_keys.add(current_key)
            self._autodl_scan_for_resumable()

    def _update_drive_info(self, d: Optional[dict]):
        try:
            self._refresh_status_chip(d)
            self._refresh_wipe_btn_state(d)
        except Exception:
            ignored()
        try:
            self._osimg_status_refresh(verify=False)       # cheap: just the APPND marker
        except Exception:
            ignored()
        try:
            self._update_drive_tools_banner(d)
        except Exception:
            ignored()
        try:
            self._update_prep_note(d)
        except Exception:
            ignored()
        try:
            self._osimg_tab_refresh(d)
        except Exception:
            ignored()
        try:
            self._refresh_tab_strip()
        except Exception:
            ignored()
        try:
            self._refresh_distro_ticks(d)
        except Exception:
            ignored()
        try:
            self._refresh_dashboard()
        except Exception:
            ignored()
        if d is None:
            for attr in ("model", "bus", "label", "filesystem", "size", "protection", "status"):
                var_obj = getattr(self, f"drive_{attr}_var", None)
                if var_obj is not None:
                    var_obj.set("-")
            self.drive_bar.place(relwidth=0)
            self.drive_pct_var.set("0%")
            self._show_prep_widget("button")
            self.prep_chk.configure(text="Prepare Drive", fg=C["muted"])
            self.prep_hint.configure(text="")
            for k_lbl in ("filesystem", "protection", "status"):
                _lbl = getattr(self, "_drive_info_val_lbls", {}).get(k_lbl)
                if _lbl is not None:
                    _lbl.configure(fg=C["text"])
            return

        model_txt = (d.get("model") or d.get("device") or "-").strip()
        if len(model_txt) > 22:
            model_txt = model_txt[:20] + "…"
        self.drive_model_var.set(model_txt)
        bus_txt = d.get("bus") or ("Removable USB" if d.get("removable") else "Fixed / External")
        self.drive_bus_var.set(str(bus_txt))
        self.drive_label_var.set(d.get("label", "-"))
        _fs_val = d.get("fs", "-")
        self.drive_filesystem_var.set(_fs_val)
        _fs_lbl = getattr(self, "_drive_info_val_lbls", {}).get("filesystem")
        if _fs_lbl is not None:
            _fsu = str(_fs_val or "").upper()
            _fs_fg = (C["warn"] if "FAT32" in _fsu or _fsu == "FAT"
                      else (C["success"] if _fsu in ("EXFAT", "NTFS") else C["text"]))
            _fs_lbl.configure(fg=_fs_fg)
        _prot_lbl = getattr(self, "_drive_info_val_lbls", {}).get("protection")
        _why_wipe = _wipe_disabled_reason(d, busy=False)
        if _why_wipe:
            self.drive_protection_var.set("Locked / Protected")
            if _prot_lbl is not None:
                _prot_lbl.configure(fg=C["warn"])
        else:
            self.drive_protection_var.set("Writable (guarded)")
            if _prot_lbl is not None:
                _prot_lbl.configure(fg=C["success"])
        _st_lbl = getattr(self, "_drive_info_val_lbls", {}).get("status")
        if _st_lbl is not None:
            _st_lbl.configure(fg=C["success"] if d.get("prepared") else (C["danger"] if d.get("unformatted") else C["text"]))
        total = d.get("total_gb", 0)
        used  = d.get("used_gb", 0)
        self.drive_size_var.set(f"{used:.1f} / {total:.1f} GB" if total else "-")

        if d.get("prepared"):
            # Ventoy is present - drive is usable. org_root reflects
            # whichever organizing folder was actually found (YUMI/,
            # UUI/ from Universal USB Installer, or none yet on a bare
            # Ventoy install, in which case YUMI/ will be created lazily
            # on first add).
            org = d.get("org_root")
            self.drive_status_var.set(f"Ready ({org})" if org and org != "YUMI" else "Ready")
        elif d.get("has_yumi"):
            self.drive_status_var.set(f"{d.get('org_root') or 'YUMI'} - needs prepare")
        elif d.get("unformatted"):
            if d.get("partition"):
                self.drive_status_var.set("No readable filesystem")
            else:
                self.drive_status_var.set("No readable filesystem - not partitioned")
        else:
            self.drive_status_var.set("Not prepared")

        pct = (used / total) if total else 0
        bar_color = C["danger"] if pct >= 0.95 else (C["warn"] if pct >= 0.80 else C["accent"])
        self.drive_bar.configure(bg=bar_color)
        self.drive_bar.place(relwidth=min(pct, 1.0))
        self.drive_pct_var.set(f"{int(pct*100)}%")

        if d.get("prepared"):
            self.prep_chk.configure(text="Update", fg=C["text"])
            # Decides whether the Update button or just the installed
            # version is shown (reads the version on a worker thread).
            self._refresh_vtoy_version_ui(d)
            # (prep_hint is set by _apply_vtoy_version_ui above.)
        else:
            self._show_prep_widget("button")
            self.prep_chk.configure(text="Prepare Drive\u2026", fg=C["text"])
            self.prep_hint.configure(
                text=f"Only needed if you want to use this drive with YUMI. It erases "
                     f"everything on {drive_erase_scope(d)}. You'll choose the options and "
                     "confirm first.\n\n"
                     "Add Multiple, Auto Download, Installed, OS Image and LAN Share appear once it is prepared.")

    def _on_vhd_slider(self, val=None):
        mb = self.vhd_size_mb_var.get()
        gb = mb / 1024
        self.vhd_size_lbl.configure(text=f"{mb} MB (~{gb:.0f} GB)")

    def _on_persist_slider(self, val=None):
        mb = self.persist_mb_var.get()
        gb = mb / 1024
        if gb >= 1:
            self.persist_size_lbl.configure(text=f"Size: {mb} MB ({gb:.1f} GB)")
        else:
            self.persist_size_lbl.configure(text=f"Size: {mb} MB")

    def _update_persist_row(self):
        enabled    = self.persist_var.get()
        state      = "normal" if enabled else "disabled"
        persist_type = getattr(self, "_persist_type", "casper")
        use_live   = (persist_type == "live")  # Debian-style: zip picker

        if use_live:
            # Show radio picker, hide continuous slider
            self.persist_slider_frame.pack_forget()
            if enabled:
                self.persist_live_frame.pack(fill="x")
            else:
                self.persist_live_frame.pack_forget()
        else:
            # Show continuous slider, hide radio picker
            self.persist_live_frame.pack_forget()
            self.persist_slider_frame.pack(fill="x")
            self.persist_slider.configure(state=state)
            self._on_persist_slider()

    def _confirm_exact_drive_windows(self, disk_num, cached_gb: float,
                                      action_desc: str,
                                      extra_lines: Optional[list] = None,
                                      data_loss_warning: Optional[str] = "disk",
                                      silent: bool = False,
                                      silent_if_usb: bool = False,
                                      preloaded_identity_prot: Optional[Tuple[Optional[dict], str]] = None,
                                      ) -> Tuple[bool, str]:
        """Live, last-moment identity check + confirmation dialog for a
        destructive Windows disk operation, shared by Prepare/Restore/Clone.

        Re-queries `disk_num` right now (not from whenever the drive list
        was last scanned) and shows the user what's actually there before
        anything destructive happens - model, size, interface, serial, and
        a loud warning if the interface doesn't look like USB (see below).
        Blocks (returns False) rather than proceeding if the disk can't be
        verified or its size has drifted well outside what was selected.

        extra_lines: optional caller-supplied context lines shown above the
        live identity (e.g. the drive's current volume label/letter, for
        Wipe/Prepare-update) - a second, human-recognizable anchor on top
        of the technical identity check ("yes, that's the stick I labeled
        MYUSB"), not itself part of the safety verification.

        data_loss_warning: explicit statement of what's about to happen to
        the drive's data, shown in the dialog itself rather than trusted to
        an earlier, separate confirmation the user may have already clicked
        through several steps ago (a label prompt, a destination picker, a
        size-mismatch warning, etc.) - this is the last checkpoint right
        before the write, so it restates it here regardless. Pass a
        different wording for operations where "erased" isn't quite right
        (e.g. Clone's destination is erased *and* overwritten with the
        source's contents), or None for operations that don't erase
        existing data (e.g. Prepare's Update mode, which only rewrites the
        small boot partition).

        silent: skip the interactive "is this correct?" dialog and treat a
        passed verification as automatic confirmation - for operations
        where nothing destructive happens and there's no real decision for
        the user to make (Prepare's Update mode). The disk-not-found and
        size-drift checks above still run and still block via an error
        dialog on failure; only the "please confirm" prompt is skipped.

        Returns (confirmed, serial) - serial is "" if the disk doesn't
        expose one over WMI (some USB bridge chips don't); callers should
        still proceed in that case, just without the strongest check.
        """
        if preloaded_identity_prot is not None:
            identity, prot = preloaded_identity_prot
        else:
            identity = _windows_disk_identity_by_index(disk_num)
            prot = None
        if identity is None:
            messagebox.showerror(
                "Could not verify drive",
                f"Could not re-check Disk {disk_num} right now. Refusing "
                "to proceed for safety - refresh the drive list and try again.")
            return False, ""
        if cached_gb and identity["size_gb"] and abs(identity["size_gb"] - cached_gb) > max(0.5, cached_gb * 0.05):
            messagebox.showerror(
                "Drive numbering changed",
                f"Disk {disk_num} is now {identity['size_gb']:.1f} GB, but "
                f"the drive you selected was {cached_gb:.1f} GB. The disk "
                "numbering appears to have shifted - refresh the drive "
                "list and try again.")
            return False, ""
        # What the user is confirming, pinned: handed to the worker, which
        # re-verifies it right before anything is written (see _check_target).
        fp = _fingerprint_from_identity(identity, disk_num)
        # The system disk / the disk YUMI runs from is refused outright - for
        # every action, including a silent Update.
        if prot is None:
            prot = _target_protection_windows(disk_num, fp, erase=False)
        if prot in ("running", "unknown"):
            messagebox.showerror("Drive is protected",
                                 _PROTECTION_TEXT[prot] + "\n\nNothing was changed.")
            return False, ""

        def _accept() -> Tuple[bool, str]:
            self.__dict__.setdefault("_confirm_fps", {})[str(disk_num)] = fp
            return True, identity["serial"]

        if silent:
            return _accept()
        # The caller already showed its own confirmation. The live identity,
        # size-drift and protection checks above still ran; only repeat the
        # prompt when the disk is NOT positively on a USB bus (BusType from
        # MSFT_Disk, so a USB SSD in UASP mode - InterfaceType "SCSI" - counts
        # as USB), so an internal disk is never waved through on the strength
        # of the first dialog alone.
        if silent_if_usb and _identity_is_usb(identity):
            return _accept()
        bus = _identity_bus(identity)
        confirm_lines = list(extra_lines) if extra_lines else []
        confirm_lines += [
            f"Disk {disk_num}: {identity['model'] or '(unknown model)'}",
            "Size: " + f"{identity['size_gb']:.1f} GB"
            + (f"   Connection: {bus}" if bus else
               (f"   Interface: {identity['interface']}" if identity['interface'] else "")),
        ]
        if identity["serial"]:
            confirm_lines.append(f"Serial: {identity['serial']}")
        note = _identity_transport_note(identity)
        if note:
            confirm_lines.append("\n" + note)
        if data_loss_warning == "disk":         # the default: the whole disk is erased
            data_loss_warning = (f"EVERYTHING ON DISK {disk_num} WILL BE PERMANENTLY ERASED, "
                                 "INCLUDING ANY OTHER VOLUMES OR PARTITIONS ON IT. THIS CANNOT "
                                 "BE UNDONE.")
        if data_loss_warning:
            confirm_lines.append(f"\n\u26a0 {data_loss_warning}")
        ok = messagebox.askyesno(
            "Confirm drive",
            f"About to {action_desc}:\n\n"
            + "\n".join(confirm_lines) +
            "\n\nIs this the correct drive?\n\nReady to Proceed?",
            icon="warning",
        )
        if not ok:
            return False, identity["serial"]
        return _accept()

    def _confirm_exact_drive_windows_by_letter(self, letter: str, cached_disk_num,
                                                 action_desc: str,
                                                 extra_lines: Optional[list] = None,
                                                 data_loss_warning: Optional[str] = "disk",
                                                 silent: bool = False,
                                                 silent_if_usb: bool = False,
                                                 preloaded_letter_tuple: Optional[Tuple[Optional[int], Optional[dict], Optional[str]]] = None,
                                                 ) -> Tuple[bool, int, str]:
        """Same as _confirm_exact_drive_windows, but starting from a drive
        letter (e.g. 'F:') instead of a disk number - resolves the letter
        to a physical disk index live first (never trusts a disk number
        captured at an earlier scan), then re-verifies and confirms that
        disk the same way. Returns (confirmed, disk_num, serial) - disk_num
        is None if the letter couldn't be resolved right now.

        cached_disk_num is the disk number captured whenever the drive
        list was last scanned (d.get("disk_num")), compared directly
        against the live-resolved one to catch the letter having been
        reassigned to a different physical disk since. This intentionally
        does NOT compare sizes the way _confirm_exact_drive_windows does
        for the raw-disk path: the drive letter's cached size is its
        filesystem/partition capacity, which is always smaller than
        Win32_DiskDrive's whole-disk size (it's missing Ventoy's ~32MB
        EFI partition, any reserved space, and filesystem overhead) - that
        comparison would flag a false mismatch on nearly every normal
        drive. A direct disk-number comparison sidesteps that entirely.

        silent: see _confirm_exact_drive_windows - used for Prepare's
        Update mode, where nothing destructive happens (only the small
        boot partition is rewritten; the data partition is untouched) and
        resolve_prepare_mode() has already independently re-verified this
        exact drive currently has an existing YUMI/Ventoy install on it
        before update mode is even chosen - so the disk-number check here
        still runs and still blocks on a mismatch, but there's no real
        decision left for the user to make.
        """
        if preloaded_letter_tuple is not None:
            disk_num, identity, pre_prot = preloaded_letter_tuple
        else:
            disk_num, identity = _windows_disk_identity_by_letter(letter)
            pre_prot = None
        if disk_num is None or identity is None:
            messagebox.showerror(
                "Could not verify drive",
                f"Could not re-check {letter} right now. Refusing to "
                "proceed for safety - refresh the drive list and try again.")
            return False, None, ""
        try:
            cached_num = int(cached_disk_num) if cached_disk_num not in (None, "") else None
        except (TypeError, ValueError):
            cached_num = None
        if cached_num is not None and cached_num != disk_num:
            messagebox.showerror(
                "Drive numbering changed",
                f"{letter} is now on Disk {disk_num}, but it was on Disk "
                f"{cached_num} when the drive list was last scanned. The "
                "disk numbering appears to have shifted - refresh the "
                "drive list and try again.")
            return False, None, ""
        confirmed, serial = self._confirm_exact_drive_windows(
            disk_num, 0, action_desc, extra_lines=extra_lines,
            data_loss_warning=data_loss_warning, silent=silent,
            silent_if_usb=silent_if_usb,
            preloaded_identity_prot=((identity, pre_prot) if pre_prot is not None else None))
        if confirmed:
            fp = self.__dict__.get("_confirm_fps", {}).get(str(disk_num))
            if fp:
                self.__dict__.setdefault("_confirm_fps_by_letter", {})[_norm_letter(letter)] = fp
        return confirmed, disk_num, serial

    def _fp_for_disk(self, disk_num) -> Optional[dict]:
        return self.__dict__.get("_confirm_fps", {}).get(str(disk_num))

    def _fp_for_letter(self, letter) -> Optional[dict]:
        return self.__dict__.get("_confirm_fps_by_letter", {}).get(_norm_letter(letter))

    def _fp_for_drive(self, d: Optional[dict]) -> Optional[dict]:
        """Fingerprint for a drive dict (Prepare/Wipe). Windows: the one captured
        by the confirm step; Linux: the one captured at scan time."""
        d = d or {}
        if not IS_WINDOWS:
            return d.get("fp")
        if d.get("unformatted") and d.get("phys_drive") not in (None, ""):
            return self._fp_for_disk(d.get("phys_drive"))
        return self._fp_for_letter(d.get("device", d.get("path", "")))

    def _fp_for_device(self, device, drive: Optional[dict] = None) -> Optional[dict]:
        """Fingerprint for a raw device (Windows disk number / Linux /dev path)."""
        if IS_WINDOWS:
            return self._fp_for_disk(device)
        d = drive or self.selected_drive or {}
        fp = d.get("fp")
        return fp if fp and str(d.get("device") or "") == str(device) else None

    def _refuse_if_protected(self, erase: bool, action: str) -> bool:
        """True (after telling the user why) if the selected drive is protected
        from `action`. erase=True: the action destroys the drive's contents
        (blocked for every protected drive). erase=False: it only rewrites the
        boot partition (blocked just while the system is running from it)."""
        d = self.selected_drive or {}
        why = d.get("protected")
        if not why or (not erase and why != "running"):
            return False
        if why == "running":
            messagebox.showwarning(
                "Drive in use",
                f"This is the drive the system is running from, so {action} is "
                "blocked - it would break the running system.\n\n"
                "You can still add and remove ISOs on it.")
        else:
            name = d.get("protected_by") or "YUMIDRV"
            what = ("an installed OS image (the APPND file)" if not d.get("lock_only")
                    else f"a {name} file")
            messagebox.showwarning(
                "Protected drive",
                f"This drive is locked against erasing: its main partition has {what}, "
                f"so {action} is blocked.\n\n"
                f"Delete the {name} file first if you really want to do this. Adding and "
                "removing ISOs and updating the bootloader still work.")
        return True

    def on_prepare_click(self, after_done=None):
        if self._refuse_if_busy(True):
            return
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Please select a drive first.")
            return
        mode = "update" if d.get("prepared") else "install"
        if mode == "install":
            if self._refuse_if_protected(True, "preparing (erasing) it"):
                return
        elif self._refuse_if_protected(False, "updating YUMI on it"):
            return

        if mode == "install":
            def _scan_install():
                findings = self._systems_scan_sync(d)
                pre_id_prot = None
                pre_letter_tup = None
                if IS_WINDOWS and d.get("unformatted"):
                    dn = d.get("phys_drive")
                    ident = _windows_disk_identity_by_index(dn) if dn not in (None, "") else None
                    prot = _target_protection_windows(dn, _fingerprint_from_identity(ident, dn), erase=False) if ident is not None else "unknown"
                    pre_id_prot = (ident, prot)
                elif IS_WINDOWS:
                    dev = d.get("device", d.get("path", ""))
                    dn, ident = _windows_disk_identity_by_letter(dev)
                    prot = _target_protection_windows(dn, _fingerprint_from_identity(ident, dn), erase=False) if (dn is not None and ident is not None) else "unknown"
                    pre_letter_tup = (dn, ident, prot)
                return findings, pre_id_prot, pre_letter_tup

            def _after_scan_install(res):
                findings, pre_id_prot, pre_letter_tup = res
                if not self._prepare_drive_dialog(d, "install", findings=findings):
                    return
                expected_serial = ""
                if IS_WINDOWS and d.get("unformatted"):
                    action = "erase and prepare this drive"
                    confirmed, expected_serial = self._confirm_exact_drive_windows(
                        d.get("phys_drive"), d.get("total_gb", 0), action,
                        silent_if_usb=True, preloaded_identity_prot=pre_id_prot)
                    if not confirmed:
                        return
                elif IS_WINDOWS:
                    device = d.get("device", d.get("path", ""))
                    cur_label = d.get("label", "").strip()
                    extra = [f"Currently: {device} \"{cur_label}\""] if cur_label else []
                    confirmed, _disk_num, expected_serial = self._confirm_exact_drive_windows_by_letter(
                        device, d.get("disk_num", ""), "erase and prepare this drive",
                        extra_lines=extra, silent_if_usb=True, preloaded_letter_tuple=pre_letter_tup)
                    if not confirmed:
                        return
                self._start_prepare_job(d, mode, expected_serial, on_done=after_done)

            self._run_bg_action("Inspecting drive before prepare…", _scan_install, _after_scan_install)
            return

        # Update mode: run identity re-check + installed Ventoy check on worker thread cleanly
        self._start_prep_chk_spinner()

        def worker():
            pre_letter_tup = None
            if IS_WINDOWS:
                dev = d.get("device", d.get("path", ""))
                dn, ident = _windows_disk_identity_by_letter(dev)
                prot = _target_protection_windows(dn, _fingerprint_from_identity(ident, dn), erase=False) if (dn is not None and ident is not None) else "unknown"
                pre_letter_tup = (dn, ident, prot)
            try:
                installed = installed_ventoy_version(d)
            except Exception:
                installed = None
            try:
                data_state = (probe_ventoy_bootloader(Path(d.get("path") or ""), attempts=4)
                              if d.get("path") else None)
            except Exception:
                data_state = None
            self._post_ui(self._continue_update_after_version_check,
                          d, mode, pre_letter_tup, installed, data_state)

        threading.Thread(target=worker, daemon=True).start()

    def _continue_update_after_version_check(self, d: dict, mode: str,
                                              pre_letter_or_serial,
                                              installed: Optional[str],
                                              data_state: Optional[bool] = True):
        """Runs on the main thread once on_prepare_click()'s background
        installed_ventoy_version() read completes."""
        self._stop_prep_chk_spinner()

        expected_serial = ""
        if IS_WINDOWS and isinstance(pre_letter_or_serial, tuple):
            device = d.get("device", d.get("path", ""))
            confirmed, _disk_num, expected_serial = self._confirm_exact_drive_windows_by_letter(
                device, d.get("disk_num", ""), "", data_loss_warning=None, silent=True,
                preloaded_letter_tuple=pre_letter_or_serial)
            if not confirmed:
                return
        elif isinstance(pre_letter_or_serial, str):
            expected_serial = pre_letter_or_serial

        if not installed:
            # Backstop: never update a drive we can't confirm has Ventoy.
            messagebox.showerror(
                "YUMI",
                "Couldn't read a bootloader version from this drive, so it won't be updated.\n\n"
                "If this drive doesn't have Ventoy on it, use Prepare Drive (Wipe & Format) instead.")
            return

        if data_state is not True:
            messagebox.showerror(
                "YUMI",
                "YUMI can't read the existing YUMI/Ventoy files on this drive right now "
                "(it may be asleep or briefly unreadable), so the update was not started "
                "and nothing was changed.\n\nUnplug and replug the drive, wait a few "
                "seconds, then try again."
                if data_state is None else
                "The YUMI/Ventoy files that were on this drive aren't there anymore, so the "
                "update was not started and nothing was changed.\n\nUse Prepare Drive "
                "(Wipe & Format) if you want to set this drive up again.")
            return

        if not self._prepare_drive_dialog(d, "update", installed, self.packaged_ventoy_ver):
            return
        self._start_prepare_job(d, mode, expected_serial)

    def _prepare_drive_dialog(self, d: dict, mode: str, installed: Optional[str] = None,
                              packaged: Optional[str] = None,
                              findings: Optional[List[dict]] = None) -> bool:
        """Show PrepareDriveDialog for `d`. True when the user confirmed; the chosen
        options are then in the shared vtoy_* variables (and remembered)."""
        dev = d.get("device", d.get("path", "")) or ""
        if IS_WINDOWS and d.get("unformatted") and d.get("phys_drive") not in (None, ""):
            dev = f"Disk {d.get('phys_drive')}"
        total = d.get("total_gb", 0) or 0
        name = self._format_drive_label(d).split("  - not a YUMI")[0].strip() or dev
        # Secure Boot support always starts at its default (on) - the choice is per
        # run, never carried over from a previous drive or session.
        self.vtoy_nosb_var.set(False)
        vars_ = {"nosb": self.vtoy_nosb_var, "fs": self.vtoy_fs_var,
                 "reserve": self.vtoy_reserve_var, "reserve_fs": self.vtoy_reserve_fs_var}
        if mode == "install":
            bits = [dev, f"{total:.1f} GB" if total else ""]
            if not d.get("unformatted"):
                bits.append(f"{(d.get('used_gb', 0) or 0):.1f} GB used")
            dlg = PrepareDriveDialog(
                self, "install", name, "   \u00b7   ".join(b for b in bits if b), total, vars_,
                removable=bool(d.get("removable", True)), confirm_token="ERASE",
                unreadable=bool(d.get("unformatted")), findings=findings or [],
                erase_scope=drive_erase_scope(d, drive_mounted_roots(d)))
        else:
            cmp = _ventoy_cmp(installed, packaged)
            if packaged and cmp is not None and cmp < 0:
                vt = f"Installed: {installed}   \u2192   Bundled: {packaged}"
                action = "Update"
            elif packaged and cmp == 0:
                vt = f"Installed: {installed} (already current)"
                action = "Reinstall"
            elif packaged and cmp is not None and cmp > 0:
                vt = (f"Installed: {installed} is NEWER than the bundled {packaged}. "
                      "Continuing will replace it with the older bundled version.")
                action = "Replace"
            else:
                vt = f"Installed: {installed}" + (f"   Bundled: {packaged}" if packaged else "")
                action = "Update"
            org = d.get("org_root")
            note = (f"This drive's {org}/ theme and label are left as they are."
                    if org and org != "YUMI" else "The YUMI theme and config files are refreshed too.")
            dlg = PrepareDriveDialog(
                self, "update", name, "   \u00b7   ".join(b for b in (dev, f"{total:.1f} GB" if total else "") if b),
                total, vars_, version_text=vt, note_text=note, action_text=action)
        self.wait_window(dlg)
        if not dlg.result:
            return False
        try:
            if mode == "install":
                save_settings(prep_fs=self.vtoy_fs_var.get(),
                              prep_reserve_gb=self.vtoy_reserve_var.get(),
                              prep_reserve_fs=self.vtoy_reserve_fs_var.get())
        except Exception:
            ignored()
        return True

    def _reserve_mb_value(self) -> str:
        """The 'Reserve space (GB)' box converted to the whole MB (MiB) that
        the prepare job and Ventoy's own -r/R: flags take. Blank, zero or
        unparsable text means no reserved space ("0")."""
        raw = self.vtoy_reserve_var.get().strip()
        try:
            mb = int(round(float(raw) * 1024))
        except ValueError:
            return "0"
        return str(max(mb, 0))

    def _start_prepare_job(self, d: dict, mode: str, expected_serial: str, on_done=None):
        # The job rewrites the boot partition: drop every cached read and
        # orphan any read still in flight so nothing stale is shown after.
        self._vtoy_ver_gen += 1
        self._vtoy_ver_cache.clear()
        self._vtoy_ver_inflight.clear()
        body = {
            "device":     d.get("device", d.get("path", "")),
            "mode":       mode,
            "label":      "YUMI",
            "nosb":       self.vtoy_nosb_var.get(),
            "fs":         self.vtoy_fs_var.get(),
            "reserve_mb": self._reserve_mb_value(),
            "reserve_fs": self.vtoy_reserve_fs_var.get(),
            "expectedSerial": expected_serial,
            "fingerprint": self._fp_for_drive(d),
            # Organizing folder detected on the last scan ("YUMI", "UUI",
            # or None) - lets run_prepare recognize an update on a drive
            # that isn't ours (e.g. prepared by Universal USB Installer)
            # and leave its theme/label alone rather than overwriting them
            # with YUMI's own. Re-verified live against the disk on
            # Windows right before writing; used as-is on Linux since the
            # drive isn't mounted yet at that point in the flow.
            "org_root":   d.get("org_root"),
        }
        if d.get("unformatted"):
            body["phys_drive"]        = d.get("phys_drive")
        self._start_job(run_prepare, body,
           title=f"{'Updating' if mode=='update' else 'Preparing'} Drive…",
           on_done=on_done or self._refresh_drives_and_status)

    def _vtoy_ver_key(self, d: dict) -> tuple:
        return (self._autodl_drive_key(d), d.get("total_gb"))

    def _show_prep_widget(self, which: str, text: str = ""):
        """Swap what occupies the prep row: "button" (prep_chk),
        "label" (static version text) or "checking" (label + spinner)."""
        sp = self.prep_chk_spinner
        if self.prep_retry_lbl.winfo_manager():
            self.prep_retry_lbl.pack_forget()
        if self.prep_reinstall_lbl.winfo_manager():
            self.prep_reinstall_lbl.pack_forget()
        if which == "button":
            sp.stop()
            if self.prep_ver_lbl.winfo_manager():
                self.prep_ver_lbl.pack_forget()
            if not self.prep_chk.winfo_manager():
                self.prep_chk.pack(side="left", fill="x", expand=True, before=sp)
            return
        self.prep_ver_lbl.configure(text=text)
        if self.prep_chk.winfo_manager():
            self.prep_chk.pack_forget()
        if not self.prep_ver_lbl.winfo_manager():
            self.prep_ver_lbl.pack(side="left", fill="x", expand=True, before=sp)
        if which == "checking":
            sp.start()
        else:
            sp.stop()

    def _refresh_vtoy_version_ui(self, d: dict):
        """Called from _update_drive_info for a prepared drive. Uses the
        cached installed version if fresh, otherwise reads it on a worker
        thread (a mount on Linux / PowerShell on Windows - too slow for
        the Tk thread) and applies the result when it arrives."""
        key = self._vtoy_ver_key(d)
        ent = self._vtoy_ver_cache.get(key)
        if ent and time.time() < ent[1]:
            self._apply_vtoy_version_ui(d, ent[0])
            return
        if self._job_queue is not None:
            # Never touch the drive's boot partition mid-job; the job's
            # own completion refresh calls _update_drive_info again.
            self._show_prep_widget("label", "Bootloader version: checking after current task\u2026")
            self.prep_hint.configure(text="")
            return
        self._show_prep_widget("checking", "Checking bootloader version\u2026")
        self.prep_hint.configure(text="")
        if key in self._vtoy_ver_inflight:
            return
        self._vtoy_ver_inflight.add(key)
        gen = self._vtoy_ver_gen

        def worker():
            try:
                installed = installed_ventoy_version(d)
            except Exception:
                installed = None
            self._post_ui(self._vtoy_ver_done, key, gen, installed)

        threading.Thread(target=worker, daemon=True).start()

    def _vtoy_ver_done(self, key: tuple, gen: int, installed: Optional[str]):
        self._vtoy_ver_inflight.discard(key)
        if gen != self._vtoy_ver_gen:
            return          # a prepare job started meanwhile - result may be stale
        ttl = self._VTOY_VER_TTL_OK if installed else self._VTOY_VER_TTL_FAIL
        self._vtoy_ver_cache[key] = (installed, time.time() + ttl)
        cur = self.selected_drive
        if cur and cur.get("prepared") and self._vtoy_ver_key(cur) == key:
            self._apply_vtoy_version_ui(cur, installed)

    def _apply_vtoy_version_ui(self, d: dict, installed: Optional[str]):
        """Update button only when the drive's Ventoy is OLDER than the
        bundled one; otherwise just show the installed version. If the
        installed version can't be read, there is NO button (fail closed):
        we can't confirm the drive has Ventoy, so a retry link is shown
        instead."""
        packaged = self.packaged_ventoy_ver
        cmp = _ventoy_cmp(installed, packaged)
        org = d.get("org_root")
        if org and org != "YUMI":
            how = f"Update bootloader only.\nThis drive's {org}/ theme and label\nare left as-is."
        else:
            how = "Update bootloader\nand YUMI theme on this drive."

        if installed and (not packaged or cmp is not None and cmp >= 0):
            if not packaged:
                txt = f"Bootloader {installed} installed"
            elif cmp == 0:
                txt = f"Bootloader {installed} installed \u2713 up to date"
            else:
                txt = f"Bootloader {installed} installed (newer than bundled {packaged})"
            self._show_prep_widget("label", txt)
            self.prep_hint.configure(text="")
            if packaged and cmp == 0:
                self.prep_reinstall_lbl.pack(anchor="w", pady=(2, 0))
            return

        if installed and cmp is not None and cmp < 0:
            self._show_prep_widget("button")
            self.prep_chk.configure(text="Update", fg=C["text"])
            self.prep_hint.configure(
                text=f"Bootloader {installed} on drive; {packaged} available\n{how}")
            return

        # Installed version unknown (or unparsable): never offer Update -
        # we can't confirm this drive actually has Ventoy on it.
        self._show_prep_widget("label", "Bootloader version unknown")
        self.prep_hint.configure(
            text="Couldn't read the bootloader on this drive,\nso Update is unavailable.")
        self.prep_retry_lbl.pack(anchor="w", pady=(2, 0))

    def _retry_vtoy_version(self):
        d = self.selected_drive
        if not d or not d.get("prepared"):
            return
        self._vtoy_ver_cache.pop(self._vtoy_ver_key(d), None)
        self._refresh_vtoy_version_ui(d)

    def _start_prep_chk_spinner(self):
        """Animates prep_chk_spinner (a fixed-size, anti-aliased
        breathing dot - see Spinner/_make_breath_frames - next to the
        button just clicked) while installed_ventoy_version() runs in
        the background - see on_prepare_click()'s update-mode branch.

        prep_chk's own label is set once to a static "Checking
        version…" here rather than being rewritten every animation tick
        with ASCII "|/-\\" frames - that per-tick text change was what
        used to bump the " | " divider and "Wipe & Format" button next
        to it; a single one-time label change plus a same-size dot
        spinner in its own reserved slot doesn't."""
        self._prep_chk_prev_text = self.prep_chk.cget("text")
        self.prep_chk.configure(text="Checking version…", state="disabled")
        self.prep_chk_spinner.start()

    def _stop_prep_chk_spinner(self):
        self.prep_chk_spinner.stop()
        self.prep_chk.configure(text=self._prep_chk_prev_text, state="normal")

    def _refresh_drives_and_status(self, post_callback=None):
        """Kick off polling - waits for udev to settle before refreshing."""
        # Grab (and clear) any device the just-finished job reported acting
        # on - e.g. run_prepare reporting a Ventoy-reassigned drive letter -
        # so the poll below reselects that drive rather than whatever was
        # selected before the job started. Cleared immediately so an
        # unrelated later refresh never reuses a stale target.
        target_device = self._last_job_device
        self._last_job_device = None
        # Held True for the duration of the retry sequence below - see
        # _poll_drive_changes for why the independent periodic poll timer
        # must stay out of the way until this settles.
        self._post_job_settling = True
        # Backstop: normally after_scan() below clears this once the retry
        # sequence finishes. But if this scan's token gets superseded by
        # some unrelated refresh_drives() call in the meantime (e.g. the
        # user hits the manual refresh button or toggles "Show all
        # drives"), _apply_drive_scan() drops it without ever calling
        # on_done - after_scan() would never run, leaving this stuck True
        # and the periodic poll permanently disabled. Force it clear well
        # after the retry sequence's own ~14s ceiling would have finished.
        self.after(20000, lambda: setattr(self, "_post_job_settling", False))
        self.after(1500, self._refresh_drives_poll, 0, post_callback, target_device)

    def _refresh_drives_poll(self, attempt: int, post_callback=None,
                             target_device: Optional[str] = None):
        """Poll list_drives until the partition appears mounted (max ~14 s).
        refresh_drives() now scans in the background, so the rest of this
        step runs as its on_done callback rather than right after calling
        it."""
        def after_scan():
            retrying = False
            try:
                d = self.selected_drive
                try:
                    mounted = d and bool(d.get("path") and Path(d["path"]).is_dir())
                except OSError:
                    mounted = False
                # If we were told to find a specific target_device (e.g.
                # Ventoy reassigned H: -> F:), don't stop just because
                # *some* drive ended up selected and mounted - that's often
                # index 0's unrelated drive, picked as a silent fallback
                # because F: hadn't shown up in list_drives() yet. Keep
                # polling until the target itself is actually found (or we
                # time out).
                target_missing = bool(target_device) and not self._last_match_found
                if (not mounted or target_missing) and attempt < 8:
                    retrying = True
                    self.after(1500, self._refresh_drives_poll, attempt + 1,
                               post_callback, target_device)
                    return
                # Mounted (or timed out) - do a final deep status re-read off the UI thread
                if d:
                    self._refresh_drive_data_async(d, on_done=post_callback)
                else:
                    self.refresh_installed()
                    if post_callback:
                        post_callback()
            finally:
                # Retry sequence is done (or we're mid-retry and a further
                # after_scan call is already scheduled to re-check this) -
                # either way it's now safe to let the independent periodic
                # poll (_poll_drive_changes) resume. Wrapped in finally so
                # an unexpected exception anywhere above can't leave this
                # stuck True and permanently disable that poll.
                if not retrying:
                    self._post_job_settling = False

        self.refresh_drives(on_done=after_scan, match_device=target_device)

    def _drive_pending_work(self, d: Optional[dict]):
        """(auto-download items, Add Multiple items) for drive d that a wipe would orphan:
        anything queued or downloading, and copies not yet started. Finished items and copies
        already running are left alone."""
        key = self._autodl_drive_key(d)
        dl = [it for it in getattr(self, "_autodl_queue", [])
              if it.get("drive_key") == key and it.get("state") != "done"]
        cp = [it for it in getattr(self, "_drop_queue", [])
              if it.get("drive_key") == key and it.get("state") == "queued"]
        return dl, cp

    def _clear_pending_work_for_wipe(self, d: Optional[dict]) -> int:
        """Drop drive d's queued downloads/copies because its contents are being erased. Active
        downloads are cancelled (their partial files die with the wipe); other drives' queues
        are untouched."""
        dl, cp = self._drive_pending_work(d)
        for item in dl:
            ev = item.get("cancel_event")
            if ev is not None:
                ev.set()
            self._autodl_active.pop(id(item), None)
            self._autodl_by_id.pop(id(item), None)
            try:
                item["row"].destroy()
            except Exception:
                ignored()
            if item in self._autodl_queue:
                self._autodl_queue.remove(item)
        for item in cp:
            try:
                item["row"].destroy()
            except Exception:
                ignored()
            if item in self._drop_queue:
                self._drop_queue.remove(item)
        if dl or cp:
            self._update_autodl_empty_hint()
            self._update_drop_empty_hint()
            self._autodl_update_summary()
            self._refresh_tab_strip()
        return len(dl) + len(cp)

    def on_wipe_click(self):
        if self._refuse_if_busy(True):
            return
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Please select a drive first.")
            return
        if self._refuse_if_protected(True, "wiping & formatting it"):
            return
        if d.get("unformatted"):
            messagebox.showwarning(
                "Unformatted drive",
                "This disk has no partitions yet. Use Prepare Drive first "
                "to partition and format it.",
            )
            return

        label_dlg = Toplevel(self)
        label_dlg.title("Wipe & Format")
        label_dlg.configure(bg=C["bg"])
        label_dlg.resizable(False, False)
        label_dlg.grab_set()
        label_var = tk.StringVar(value="USB")

        tk.Label(label_dlg,
                 text="Wipe & format drive as exFAT\n\nVolume label (max 11 chars):",
                 bg=C["bg"], fg=C["text"], font=UF(10), justify="left").pack(padx=20, pady=(16, 6))
        lbl_entry = Entry(label_dlg, textvariable=label_var,
                          bg=C["entry_bg"], fg=C["text"], insertbackground=C["text"],
                          font=UF(11), width=16, relief="flat", bd=4)
        lbl_entry.pack(padx=20, pady=(0, 12))
        lbl_entry.focus_set()
        lbl_entry.icursor("end")

        result = {"go": False, "label": "USB"}

        def _validate_label(val):
            import re as _re
            return bool(val) and len(val) <= 11 and not _re.search(r'[\\/:*?"<>|]', val)

        btn_row = tk.Frame(label_dlg, bg=C["bg"])
        btn_row.pack(pady=(0, 16))

        def _go(event=None):
            lbl = label_var.get().strip() or "USB"
            if not _validate_label(lbl):
                messagebox.showwarning("Invalid label",
                                       "Label must be 1–11 characters and contain no \\ / : * ? \" < > |",
                                       parent=label_dlg)
                return
            result["label"] = lbl
            result["go"] = True
            label_dlg.destroy()

        def _cancel(event=None):
            label_dlg.destroy()

        styled_button(btn_row, "Cancel", _cancel, small=True).pack(side="left", padx=6)
        styled_button(btn_row, "Wipe & Format", _go, danger=True, small=True).pack(side="left", padx=6)

        label_dlg.bind("<Return>", _go)
        label_dlg.bind("<Escape>", _cancel)
        label_dlg.update_idletasks()
        try:
            rx = self.winfo_rootx() + self.winfo_width()  // 2 - label_dlg.winfo_width()  // 2
            ry = self.winfo_rooty() + self.winfo_height() // 2 - label_dlg.winfo_height() // 2
            label_dlg.geometry(f"+{rx}+{ry}")
        except Exception:
            ignored()
        self.wait_window(label_dlg)

        if not result["go"]:
            return

        drive_name = d.get("label") or d.get("device") or d.get("path") or "the drive"
        device = d.get("device", d.get("path", ""))

        def _scan_wipe():
            findings = self._systems_scan_sync(d)
            pre_letter_tup = None
            if IS_WINDOWS:
                dn, ident = _windows_disk_identity_by_letter(device)
                prot = _target_protection_windows(dn, _fingerprint_from_identity(ident, dn), erase=False) if (dn is not None and ident is not None) else "unknown"
                pre_letter_tup = (dn, ident, prot)
            return findings, pre_letter_tup

        def _after_scan_wipe(res):
            findings, pre_letter_tup = res
            sys_lines = systems_warning_lines(findings)
            if any(f.get("system") for f in findings):
                sys_lines.append(systems_erase_sentence(findings))

            disk_num = d.get("disk_num", "")
            expected_serial = ""
            if IS_WINDOWS:
                cur_label = d.get("label", "").strip()
                extra = list(sys_lines)
                extra += [f"Currently: {device} \"{cur_label}\""] if cur_label else []
                _dl, _cp = self._drive_pending_work(d)
                if _dl or _cp:
                    extra.append(f"{len(_dl) + len(_cp)} queued download/copy item(s) for this "
                                 "drive will be cleared.")
                confirmed, disk_num, expected_serial = self._confirm_exact_drive_windows_by_letter(
                    device, d.get("disk_num", ""),
                    f"wipe and format this drive as exFAT with label \"{result['label']}\"",
                    extra_lines=extra, preloaded_letter_tuple=pre_letter_tup)
                ok = confirmed
            else:
                _dl, _cp = self._drive_pending_work(d)
                _n = len(_dl) + len(_cp)
                _q = (f"\n\n{_n} queued download/copy item(s) for this drive will be cleared."
                      if _n else "")
                ok = messagebox.askyesno(
                    "Confirm wipe",
                    ("\n".join(sys_lines) + "\n\n" if sys_lines else "") +
                    f"This permanently erases {disk_erase_words(d, drive_mounted_roots(d))}.\n\n"
                    f"The disk is then formatted as one exFAT drive with label "
                    f"\"{result['label']}\"." + _q + "\n\n"
                    "This cannot be undone. Are you sure?",
                    icon="warning",
                )
            if not ok:
                return
            if not self._confirm_systems_typed(d, findings, "wipe and format it"):
                return
            _cleared = self._clear_pending_work_for_wipe(d)
            if _cleared:
                self._autodl_log(None, f"Cleared {_cleared} queued item(s) for the drive being wiped.", "warn")

            is_dry_wipe = bool(getattr(self, "tools_dry_run_var", None) and self.tools_dry_run_var.get())
            self._start_job(run_wipe, {
                "device":         device,
                "diskNum":        disk_num,
                "expectedSerial": expected_serial,
                "fingerprint":    self._fp_for_drive(d),
                "label":          result["label"],
                "fs":             "exFAT",
                "dry_run":        is_dry_wipe,
            }, title=("Previewing wipe (Dry Run)…" if is_dry_wipe else "Wiping & formatting drive…"),
               on_done=self.refresh_drives)

        self._run_bg_action("Scanning drive before wipe…", _scan_wipe, _after_scan_wipe)

    def do_install(self):
        if self._refuse_if_busy(False):
            return
        d = self.selected_drive
        if not d:
            messagebox.showwarning("No drive", "Select a USB drive first.")
            return
        if not d.get("prepared"):
            # Same flow as the Prepare Drive button (protected-drive checks, options +
            # confirmation dialog, live identity re-check), then carry on with the install.
            self.on_prepare_click(after_done=lambda: self._refresh_drives_and_status(
                post_callback=self.do_install))
            return
        if not self.iso_path:
            messagebox.showwarning("No ISO", "Browse for an ISO file first.")
            return
        if not self.selected_distro:
            messagebox.showwarning("No distro",
                                   "Select a distro from the list (or select 'Unlisted ISOs').")
            return

        distro   = self.selected_distro
        iso_name = Path(self.iso_path).name
        category = distro.get("cat", "Linux-ISOs")

        if category == "Windows-On-VHD":
            self._start_job(run_vhd_install, {
                "drive":      d.get("path") or d.get("device", ""),
                "volumeId":   d.get("vol_id"),
                "isoName":    iso_name,
                "isoPath":    self.iso_path,
                "distroName": distro.get("name", ""),
                "vhdSizeMb":  self.vhd_size_mb_var.get(),
            }, title=f"Installing {iso_name} to VHD…",
               on_done=self._refresh_installed_after_change)
        else:
            self._start_job(run_install, {
                "drive":      d.get("path") or d.get("device", ""),
                "volumeId":   d.get("vol_id"),
                "isoName":    iso_name,
                "category":   category,
                "distroName": distro.get("name", ""),
                "isoPath":    self.iso_path,
                "persistMb":  (int(self.persist_live_var.get())
                               if getattr(self, "_persist_type", "casper") == "live"
                               else self.persist_mb_var.get()
                               ) if self.persist_var.get() else 0,
            }, title=f"Installing {iso_name}…",
               on_done=self._refresh_installed_after_change)

    def _bind_keyboard_shortcuts(self):
        """Keyboard navigation shortcuts for accessibility and fast workflows."""
        self.bind("<F5>", lambda _e: self.refresh_drives())
        self.bind("<Control-b>", lambda _e: self.toggle_sidebar())
        self.bind("<Control-B>", lambda _e: self.toggle_sidebar())
        self.bind("<Control-d>", lambda _e: self.open_diagnostics_dialog())
        self.bind("<Control-D>", lambda _e: self.open_diagnostics_dialog())
        self.bind("<Control-f>", lambda _e: self._focus_active_search())
        self.bind("<Control-F>", lambda _e: self._focus_active_search())
        for idx in range(1, 10):
            self.bind(f"<Control-Key-{idx}>", lambda _e, n=idx - 1: self._switch_tab_index(n))

    def _focus_active_search(self):
        tab = getattr(self, "current_tab", "create")
        if tab == "create" and hasattr(self, "search_entry"):
            self.search_entry.focus_set()
        elif tab == "installed" and hasattr(self, "installed_search_entry"):
            self.installed_search_entry.focus_set()

    def _switch_tab_index(self, idx: int):
        tabs = list(self._tabs_wanted())
        if 0 <= idx < len(tabs):
            self.switch_tab(tabs[idx])

    def open_diagnostics_dialog(self):
        lines = list(getattr(self, "_session_log_lines", []))
        if not lines and hasattr(self, "_prog_log"):
            try:
                raw = self._prog_log.get("1.0", END).strip()
                lines = [ln for ln in raw.splitlines() if ln.strip()]
            except Exception:
                lines = []
        DiagnosticsDialog(self, lines, drive=self.selected_drive)

    def open_setup_wizard(self):
        def _apply_prefs(prefs: dict):
            fs = str(prefs.get("prep_fs") or "").upper()
            if fs in ("EXFAT", "NTFS", "FAT32"):
                self.vtoy_fs_var.set(fs)
            if hasattr(self, "verify_backup_var") and "verify_default" in prefs:
                self.verify_backup_var.set(bool(prefs["verify_default"]))
            if hasattr(self, "_check_updates_var") and "check_updates_at_startup" in prefs:
                self._check_updates_var.set(bool(prefs["check_updates_at_startup"]))

        FirstRunWizard(self, current_fs=self.vtoy_fs_var.get(), on_finish=_apply_prefs)


