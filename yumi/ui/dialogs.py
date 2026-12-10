"""Modal dialogs, friendly error hints, diagnostics, and license viewer."""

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

_tk_native_messagebox = messagebox


class _StudioMessageBox:
    """Elite Studio-themed replacement for tkinter.messagebox matching YUMI's dark/light palette."""

    _DESTRUCTIVE_RE = re.compile(
        r"\b(erase|erases|erased|overwrite|wipe|cannot be undone|permanently|destroy)\b",
        re.I,
    )

    def _run_dialog(
        self,
        title: str,
        message: str,
        *,
        kind: str = "info",
        buttons: str = "ok",
        icon: Optional[str] = None,
        default=None,
        parent=None,
    ):
        root = parent or getattr(tk, "_default_root", None)
        if root is None:
            fn_map = {
                ("info", "ok"): _tk_native_messagebox.showinfo,
                ("warning", "ok"): _tk_native_messagebox.showwarning,
                ("error", "ok"): _tk_native_messagebox.showerror,
                ("question", "yesno"): _tk_native_messagebox.askyesno,
                ("question", "okcancel"): _tk_native_messagebox.askokcancel,
                ("question", "yesnocancel"): _tk_native_messagebox.askyesnocancel,
            }
            fn = fn_map.get((kind, buttons), _tk_native_messagebox.showinfo)
            kw = {}
            if icon is not None:
                kw["icon"] = icon
            return fn(title, message, **kw)

        eff_kind = (icon or kind or "info").lower()
        msg_str = str(message or "").strip()
        is_destructive = (eff_kind == "error") or bool(self._DESTRUCTIVE_RE.search(msg_str))

        if eff_kind == "error":
            tone_c, soft_c, badge_txt, bs_icon = C["danger"], C["danger_soft"], "ERROR", "x-circle"
        elif is_destructive and buttons != "ok":
            tone_c, soft_c, badge_txt, bs_icon = C["danger"], C["danger_soft"], "DESTRUCTIVE ACTION", "exclamation-triangle"
        elif eff_kind == "warning":
            tone_c, soft_c, badge_txt, bs_icon = C["warn"], C["warn_soft"], "WARNING", "exclamation-triangle"
        elif eff_kind == "question" or buttons in ("yesno", "okcancel", "yesnocancel"):
            tone_c, soft_c, badge_txt, bs_icon = C["accent"], C["accent_soft"], "CONFIRMATION", "question-circle"
        else:
            tone_c, soft_c, badge_txt, bs_icon = C["accent"], C["accent_soft"], "NOTICE", "info-circle"

        dlg = Toplevel(root)
        _apply_window_chrome(dlg)
        dlg.title(str(title or "YUMI"))
        dlg.configure(bg=C["bg"])
        dlg.resizable(False, False)
        try:
            dlg.transient(root)
        except Exception:
            ignored()
        dlg.grab_set()

        card = RoundedCard(
            dlg, bg=C["panel"], border=tone_c,
            outer_bg=C["bg"], radius=scaled(12), padx=scaled(16), pady=scaled(14), pad=4,
        )
        card.pack(fill="both", expand=True, padx=scaled(16), pady=scaled(16))

        content = tk.Frame(card.body, bg=C["panel"])
        content.pack(fill="both", expand=True)

        # Header row: Bootstrap Icon badge + dialog title + Bootstrap pill badge
        hdr = tk.Frame(content, bg=C["panel"])
        hdr.pack(fill="x", pady=(0, scaled(10)))

        ico_box = RoundedCard(
            hdr, bg=soft_c, border=tone_c, outer_bg=C["panel"],
            radius=scaled(10), padx=scaled(7), pady=scaled(7), pad=2,
        )
        ico_box.pack(side="left", padx=(0, scaled(10)))
        cv = tk.Canvas(ico_box.body, width=scaled(20), height=scaled(20), bg=soft_c, highlightthickness=0, bd=0)
        cv.pack()
        draw_bs_icon(cv, bs_icon, tone_c, size=scaled(20))

        tk.Label(
            hdr, text=str(title or "YUMI"), bg=C["panel"], fg=C["text"],
            font=UF(11, "bold"), anchor="w", justify="left", wraplength=scaled(300),
        ).pack(side="left", fill="x", expand=True)

        RoundedBadge(
            hdr, text=badge_txt, bg=soft_c, fg=tone_c, border=tone_c,
            outer_bg=C["panel"], font=UF(7, "bold"), padx=9, pady=3,
        ).pack(side="right", padx=(scaled(10), 0))

        # Split message into lead headline + optional secondary warning/detail block
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", msg_str) if p.strip()]
        if not paragraphs:
            paragraphs = [""]

        lead_txt = paragraphs[0]
        tk.Label(
            content, text=lead_txt, bg=C["panel"], fg=C["text"],
            font=UF(10, "bold" if len(paragraphs) > 1 else "normal"),
            justify="left", anchor="w", wraplength=scaled(450),
        ).pack(fill="x", pady=(0, scaled(8) if len(paragraphs) > 1 else scaled(4)))

        if len(paragraphs) > 1:
            detail_txt = "\n\n".join(paragraphs[1:])
            detail_bg = soft_c if is_destructive else C["panel2"]
            detail_brd = tone_c if is_destructive else C["border"]
            detail_box = RoundedCard(
                content, bg=detail_bg, border=detail_brd,
                outer_bg=C["panel"], radius=scaled(9), padx=scaled(12), pady=scaled(9), pad=2,
            )
            detail_box.pack(fill="x", pady=(0, scaled(6)))
            tk.Label(
                detail_box.body, text=detail_txt, bg=detail_bg,
                fg=(C["text"] if is_destructive else C["muted"]),
                font=UF(9), justify="left", anchor="w", wraplength=scaled(430),
            ).pack(fill="x")

        # Action footer
        default_ret = "ok" if buttons == "ok" else (False if buttons in ("yesno", "okcancel") else None)
        state = {"val": default_ret}

        def _finish(val):
            state["val"] = val
            try:
                dlg.destroy()
            except Exception:
                ignored()

        btn_row = tk.Frame(content, bg=C["panel"])
        btn_row.pack(fill="x", pady=(scaled(12), 0))

        if buttons == "ok":
            ok_btn = styled_button(
                btn_row, "OK", lambda: _finish("ok"),
                danger=(eff_kind == "error"), accent=(eff_kind != "error"), bold=True,
            )
            ok_btn.pack(side="right")
            ret_action = lambda _e=None: _finish("ok")
            esc_action = lambda _e=None: _finish("ok")
        elif buttons == "yesnocancel":
            styled_button(btn_row, "Cancel", lambda: _finish(None)).pack(side="right")
            styled_button(btn_row, "No", lambda: _finish(False)).pack(side="right", padx=(0, scaled(8)))
            styled_button(
                btn_row, "Yes", lambda: _finish(True),
                danger=is_destructive, accent=(not is_destructive), bold=True,
            ).pack(side="right", padx=(0, scaled(8)))
            ret_action = lambda _e=None: _finish(False if str(default).lower() == "no" else True)
            esc_action = lambda _e=None: _finish(None)
        else:
            pos_lbl = "Yes" if buttons == "yesno" else "OK"
            neg_lbl = "No" if buttons == "yesno" else "Cancel"
            styled_button(btn_row, neg_lbl, lambda: _finish(False)).pack(side="right")
            styled_button(
                btn_row, pos_lbl, lambda: _finish(True),
                danger=is_destructive, accent=(not is_destructive), bold=True,
            ).pack(side="right", padx=(0, scaled(8)))
            ret_action = lambda _e=None: _finish(False if str(default).lower() == "no" else True)
            esc_action = lambda _e=None: _finish(False)

        dlg._studio_action = _finish
        dlg.bind("<Return>", ret_action)
        dlg.bind("<Escape>", esc_action)
        dlg.protocol("WM_DELETE_WINDOW", esc_action)

        # Center cleanly on parent window
        try:
            dlg.update_idletasks()
            rx = root.winfo_rootx()
            ry = root.winfo_rooty()
            rw = root.winfo_width() or scaled(700)
            rh = root.winfo_height() or scaled(500)
            dw = dlg.winfo_reqwidth()
            dh = dlg.winfo_reqheight()
            x = max(20, rx + (rw - dw) // 2)
            y = max(20, ry + (rh - dh) // 2)
            dlg.geometry(f"+{x}+{y}")
        except Exception:
            ignored()

        try:
            dlg.focus_force()
        except Exception:
            ignored()

        dlg.wait_window()
        return state["val"]

    def showinfo(self, title="Info", message="", parent=None, **kw):
        return self._run_dialog(title, message, kind="info", buttons="ok", icon=kw.get("icon"), parent=parent)

    def showwarning(self, title="Warning", message="", parent=None, **kw):
        return self._run_dialog(title, message, kind="warning", buttons="ok", icon=kw.get("icon"), parent=parent)

    def showerror(self, title="Error", message="", parent=None, **kw):
        return self._run_dialog(title, message, kind="error", buttons="ok", icon=kw.get("icon"), parent=parent)

    def askyesno(self, title="Confirm", message="", parent=None, **kw):
        return bool(self._run_dialog(
            title, message, kind="question", buttons="yesno",
            icon=kw.get("icon"), default=kw.get("default"), parent=parent,
        ))

    def askokcancel(self, title="Confirm", message="", parent=None, **kw):
        return bool(self._run_dialog(
            title, message, kind="question", buttons="okcancel",
            icon=kw.get("icon"), default=kw.get("default"), parent=parent,
        ))

    def askyesnocancel(self, title="Confirm", message="", parent=None, **kw):
        return self._run_dialog(
            title, message, kind="question", buttons="yesnocancel",
            icon=kw.get("icon"), default=kw.get("default"), parent=parent,
        )


messagebox = _StudioMessageBox()



# ═════════════════════════════════════════════════════════════════════════
# SECTION 11b: FRIENDLY ERROR HINTS, DIAGNOSTICS, OS IMAGE PRE-CHECK
# ═════════════════════════════════════════════════════════════════════════
# Known failure messages -> one plain-language "what to try". First match wins.
# Messages that already tell the user what to do (e.g. "restart as Administrator")
# deliberately don't match here, so a hint is never just a repeat.
_ERROR_HINTS: List[Tuple["re.Pattern", str]] = [(re.compile(p, re.I), h) for p, h in [
    (r"access is denied|permission denied|winerror 5\b|errno 13|operation not permitted",
     "Windows or the system blocked access. Run YUMI Py as Administrator (right-click > Run as "
     "administrator); on Linux approve the password prompt."),
    (r"sharing violation|used by another process|resource busy|is in use|winerror 32\b",
     "Something is still using the drive. Close File Explorer / file manager windows and any program "
     "that opened files on it (backup, antivirus, disk tools), then try again."),
    (r"no space left|disk full|errno 28|there is not enough space",
     "The drive (or the temporary folder) is full — or, on a FAT32 drive, a single file exceeded "
     "FAT32's 4 GB limit (reformat/prepare the drive as exFAT or NTFS for >4 GB ISOs)."),
    (r"no trusted sha-?256 checksum is configured|no trusted checksum",
     "No upstream SHA-256 file was published for this package. Approve the prompt in the UI to continue "
     "with archive/signature validation, or set YUMI_PORTABLEEMU_SHA256 / install QEMU manually."),
    (r"verification failed|does not match|checksum|sha-?256|hash mismatch",
     "What was written or downloaded doesn't match the original. Try another USB port or stick, and "
     "download the file again if it came from the internet."),
    (r"404 not found|http error 404",
     "That download link has moved. Click 'Check for Updates', or download the ISO yourself and add it "
     "with 'Add ISO' from a file."),
    (r"timed out|timeout|connection (reset|refused|aborted)|name or service not known|getaddrinfo|"
     r"urlopen error|certificate|network is unreachable|temporary failure in name resolution|"
     r"http error 5\d\d",
     "Network problem. Check your internet connection (and any VPN, proxy or firewall) and try again."),
    (r"numbering (has |appears to have )?(changed|shifted)|renumbered|disk numbering",
     "The disk numbers changed. Unplug other USB drives, click Refresh, and select the drive again."),
    (r"write.?protect|read-only file system",
     "The drive is write-protected (look for a lock switch on the stick) or mounted read-only."),
    (r"createfile failed|could not open the partition|cannot open \\\\\.\\",
     "Windows couldn't open the disk. Make sure no other program is using the drive, re-plug it, and "
     "try again."),
    (r"diskpart could not",
     "Windows refused to change the partitions. Re-plug the drive, check it isn't write-protected, and "
     "try again."),
    (r"no such file or directory.*/dev/|device not found|is not a block device|drive.*(unplugged|removed)",
     "The drive disappeared. Re-plug it, click Refresh, and try again."),
]]


def friendly_hint(text: str) -> Optional[str]:
    """One plain-language suggestion for a known error message, or None."""
    for rx, hint in _ERROR_HINTS:
        if rx.search(text or ""):
            return hint
    return None


def collect_diagnostics(drive: Optional[dict] = None, log_text: str = "", max_log_lines: int = 200) -> str:
    """A paste-able block for bug reports: versions, system, admin state, the selected drive
    (never serial numbers), and the end of the progress log. The home folder is masked."""
    lines = [f"YUMI Py {APP_VERSION}",
             f"Ventoy (bundled): {packaged_ventoy_version() or 'unknown'}",
             f"System: {platform.platform()} ({platform.machine()})",
             f"Python: {sys.version.split()[0]}{' (frozen build)' if getattr(sys, 'frozen', False) else ''}"]
    try:
        elevated = bool(_is_admin()) if IS_WINDOWS else os.geteuid() == 0
    except Exception:
        elevated = None
    lines.append(f"Elevated: {elevated}")
    if drive:
        lines.append("Selected drive:")
        for k in ("label", "fs", "total_gb", "used_gb", "device", "disk_num", "removable", "has_ventoy",
                  "has_yumi", "prepared", "protected"):
            if k in drive:
                lines.append(f"  {k}: {drive.get(k)}")
        try:
            lines.append(f"  installed Ventoy: {installed_ventoy_version(drive) or 'unknown'}")
        except Exception:
            ignored()
        if IS_WINDOWS and str(drive.get("disk_num") or "").isdigit():
            ident = _windows_disk_identity_by_index(int(drive["disk_num"]))
            if ident:
                lines.append(f"  model: {ident.get('model')}  interface: {ident.get('interface')}  "
                             f"bus: {_identity_bus(ident) or 'unknown'}  "
                             f"size: {ident.get('size_gb')} GB  partitions: {ident.get('partitions')}  "
                             f"system disk: {ident.get('is_system')}  boot disk: {ident.get('is_boot')}")
        elif not IS_WINDOWS and isinstance(drive.get("fp"), dict):
            fp = drive["fp"]
            lines.append(f"  model: {fp.get('model')}  bus: {fp.get('bus') or 'unknown'}  "
                         f"size: {round((fp.get('size_bytes') or 0) / 1024**3, 1)} GB")
    else:
        lines.append("Selected drive: none")
    tail = [l for l in (log_text or "").splitlines() if l.strip()][-max_log_lines:]
    if tail:
        lines += ["", f"--- last {len(tail)} log lines ---"] + tail
    noted = errlog_recent(20)
    if noted:
        lines += ["", f"--- last {len(noted)} ignored errors (errors.log) ---"] + noted
    out = "\n".join(lines)
    try:
        home = str(Path.home())
        if home and len(home) > 3:
            out = out.replace(home, "~")
    except Exception:
        ignored()
    return out


class _ForwardReader:
    """Read-only, forward-only view of a stream, so a compressed image can be inspected
    without unpacking it to disk."""

    def __init__(self, fobj):
        self.f = fobj
        self.pos = 0

    def read(self, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            chunk = self.f.read(n - len(out))
            if not chunk:
                break
            out += chunk
        self.pos += len(out)
        return bytes(out)

    def skip_to(self, off: int, tick: Optional[Callable[[], None]] = None) -> bool:
        while self.pos < off:
            got = self.read(min(OSIMG_WIN_CHUNK, off - self.pos))
            if not got:
                return False
            if tick:
                tick()
        return True


def _osimg_probe_image(path: str, label: str, tick: Optional[Callable[[], None]] = None) -> dict:
    """Look inside an OS image (.img, or .gz/.xz/.zst without unpacking it to disk) and find the
    ext4 partition labeled `label`. Returns {"found": bool, "root_size": bytes, "root_start": bytes}.
    Reads only as far as the root partition's superblock."""
    import io
    if path.lower().endswith((".gz", ".xz", ".zst", ".zstd")):
        fobj, close = _osimg_open_decompressed(path)
    else:
        fobj = open(path, "rb")
        close = fobj.close
    try:
        rd = _ForwardReader(fobj)
        head = rd.read(OSIMG_WIN_MIB)
        parts = sorted(_osimg_image_partitions(io.BytesIO(head)))
        for start, size in parts:
            off = start + 1024
            if off + 264 <= len(head):
                sb = head[off:off + 264]
            else:
                if off < rd.pos:                       # straddles the end of the buffered head
                    sb = head[off:] + rd.read(off + 264 - rd.pos)
                else:
                    if not rd.skip_to(off, tick):
                        break
                    sb = rd.read(264)
            if _osimg_ext_label_from_sb(sb) == label:
                return {"found": True, "root_size": size, "root_start": start}
        return {"found": False, "root_size": 0, "root_start": 0}
    finally:
        close()


# ═════════════════════════════════════════════════════════════════════════
# SECTION 12: GUI — DIALOGS (Progress, License)
# ═════════════════════════════════════════════════════════════════════════
# ── Progress dialog ────────────────────────────────────────────────────────────

# ── Prepare / Update drive dialog ──────────────────────────────────────────────

class PrepareDriveDialog(Toplevel):
    """Modal "Set up this drive" (fresh install, erases the drive) or "Update the
    YUMI bootloader" (leaves the data partition alone) dialog.

    It replaces the old always-visible sidebar "Drive Options" block and the
    stacked yes/no confirmations: the options now sit in the same place as the
    confirmation, so they are seen right before the drive is erased.

    `vars_` holds the app's shared Tk variables (keys: nosb, fs, reserve,
    reserve_fs, snap). The dialog edits local copies and only writes them back
    when the user confirms, so Cancel changes nothing. `result` is True once
    confirmed.
    """

    FS_HELP = {
        "EXFAT": "Works on Windows, macOS and Linux with no 4 GB file limit. Best for most people.",
        "NTFS":  "Windows-native. Linux and macOS may only be able to read it without extra drivers.",
        "FAT32": "Works almost everywhere, but a single file can't be larger than 4 GB (many ISOs are).",
    }
    PRESET_GB = (8, 16, 32, 64, 128, 256)
    OSIMG_MIN_GB = 6.0
    BOOT_PART_GB = 0.032          # Ventoy's VTOYEFI partition
    # What must stay for ISOs: the hard floor fits one large ISO (Windows ~5-7 GB) with
    # headroom for a second small one; below WARN_DATA_GB the drive holds only a couple.
    MIN_DATA_GB = 8.0
    WARN_DATA_GB = 16.0
    AVG_ISO_GB = 4.5

    def __init__(self, parent, mode: str, name: str, detail: str, total_gb: float,
                 vars_: dict, removable: bool = True, confirm_token: str = "",
                 unreadable: bool = False, version_text: str = "", note_text: str = "",
                 action_text: str = "", findings: Optional[List[dict]] = None,
                 erase_scope: str = "this drive"):
        super().__init__(parent)
        _apply_window_chrome(self)
        self.result = False
        self._vars = vars_
        self._install = (mode == "install")
        self._total = float(total_gb or 0)
        # ERASE is typed when the drive doesn't look like removable USB, or holds an
        # installed Windows / Linux / macOS or encrypted partitions (strong findings).
        strong = any(f.get("system") and f.get("strong", True) for f in (findings or []))
        self._token = ((confirm_token or "").strip()
                       if (self._install and (not removable or strong)) else "")

        self.title("Set up this drive" if self._install else "Update the YUMI bootloader")
        self.configure(bg=C["bg"])
        tk.Frame(self, bg=C["warn"] if self._install else C["accent"], height=2).pack(fill="x")
        self.resizable(False, False)
        try:
            self.transient(parent)
        except Exception:
            ignored()
        wrap = scaled(520)

        self.v_fs    = StringVar(value=vars_["fs"].get())
        self.v_res   = StringVar(value=(vars_["reserve"].get() or "0"))
        self.v_resfs = StringVar(value=vars_["reserve_fs"].get())
        self.v_sb    = BooleanVar(value=not vars_["nosb"].get())    # checked = Secure Boot supported
        self.v_confirm = StringVar()
        # Largest reserve that still leaves MIN_DATA_GB for ISOs (0 when the drive size is unknown).
        self._maxgb = (float(max(0, int(self._total - self.BOOT_PART_GB - self.MIN_DATA_GB)))
                       if self._total else 0.0)
        self._synced = 0.0       # slider position we last set from code (see _on_scale)
        try:   # a remembered reserve from a bigger drive must not carry over
            if self._total and float(self.v_res.get() or 0) > self._maxgb:
                self.v_res.set("0")
        except ValueError:
            self.v_res.set("0")

        def label(parent_, text, fg=None, bold=False, size=9, pady=(0, 0), padx=20, **kw):
            lb = tk.Label(parent_, text=text, bg=parent_.cget("bg"), fg=fg or C["text"],
                          font=UF(size, "bold") if bold else UF(size), justify="left",
                          anchor="w", wraplength=wrap, **kw)
            lb.pack(fill="x", padx=padx, pady=pady)
            return lb

        label(self, "Set up this drive for YUMI" if self._install else "Update the YUMI bootloader",
              bold=True, size=13, pady=(16, 6))

        rec_banner_bg = C["danger_soft"] if self._install else C["accent_soft"]
        rec_banner_fg = C["danger"] if self._install else C["accent"]
        rec_text = (
            "⚠ IRREVERSIBLE OPERATION: Repartitioning & formatting overwrites sectors on the selected disk."
            if self._install else
            "✓ RECOVERABLE UPDATE: Only Ventoy EFI bootloader files change; your ISO partition stays intact."
        )
        rec_box = tk.Frame(self, bg=rec_banner_bg, highlightthickness=1, highlightbackground=rec_banner_fg)
        rec_box.pack(fill="x", padx=20, pady=(0, 8))
        tk.Label(rec_box, text=rec_text, bg=rec_banner_bg, fg=rec_banner_fg,
                 font=UF(8, "bold"), anchor="w", wraplength=wrap - 16).pack(fill="x", padx=10, pady=5)

        # ── What drive is this? ───────────────────────────────────────────────
        card_outer = RoundedCard(self, bg=C["panel"], border=C["border"],
                                 outer_bg=C["bg"], radius=scaled(10), pad=4)
        card_outer.pack(fill="x", padx=20)
        card = card_outer.body
        tk.Frame(card, bg=C["danger"] if self._install else C["accent"], width=4).pack(
            side="left", fill="y", padx=(2, 0), pady=2)
        card_body = tk.Frame(card, bg=C["panel"])
        card_body.pack(side="left", fill="both", expand=True)
        label(card_body, name, bold=True, size=10, pady=(10, 0), padx=12)
        if detail:
            label(card_body, detail, fg=C["muted"], padx=12)
        if self._install:
            for i, line in enumerate(systems_warning_lines(findings or [])):
                label(card_body, ("\u26a0  " if i == 0 else "") + line, fg=C["warn"], bold=True,
                      pady=(4, 0), padx=12)
            if any(f.get("system") for f in (findings or [])):
                label(card_body, systems_erase_sentence(findings), fg=C["warn"], padx=12)
            label(card_body, f"Everything on {erase_scope} will be erased, {ERASE_ALSO}. "
                        "This cannot be undone.",
                  fg=C["danger"], bold=True, pady=(4, 0), padx=12)
            if unreadable:
                label(card_body, "YUMI can't read a filesystem on this drive, but it may still hold data "
                            "(for example, an image written to it).", fg=C["warn"], padx=12)
            if not removable:
                label(card_body, "This doesn't look like a removable USB drive. Make sure it isn't an "
                            "internal or system disk.", fg=C["warn"], bold=True, padx=12)
        else:
            if version_text:
                label(card_body, version_text, padx=12, pady=(2, 0))
            label(card_body, "Your ISOs and persistence files are not touched.", fg=C["muted"], padx=12)
            if note_text:
                label(card_body, note_text, fg=C["muted"], padx=12)
        tk.Frame(card_body, bg=C["panel"], height=8).pack()

        # ── Options (fresh install only) ──────────────────────────────────────
        if self._install:
            label(self, "Storage filesystem", bold=True, pady=(14, 2))
            frow = tk.Frame(self, bg=C["bg"])
            frow.pack(fill="x", padx=20)
            self.fs_menu = ttk.Combobox(frow, textvariable=self.v_fs, state="readonly", width=8,
                                        font=UF(9), values=["EXFAT", "NTFS", "FAT32"])
            self.fs_menu.pack(side="left")
            self.fs_help = tk.Label(frow, text="", bg=C["bg"], fg=C["muted"], font=UF(9),
                                    justify="left", anchor="w", wraplength=wrap - scaled(100))
            self.fs_help.pack(side="left", padx=(10, 0), fill="x", expand=True)

            label(self, "Reserved space", bold=True, pady=(14, 0))
            label(self, "Set aside space at the end of the drive that isn't used for ISOs. "
                        "You can't change this later without erasing the drive.",
                  fg=C["muted"], pady=(0, 4))
            rrow = tk.Frame(self, bg=C["bg"])
            rrow.pack(fill="x", padx=20)
            vcmd = (self.register(
                lambda s: re.fullmatch(r"\d{0,4}(\.\d{0,2})?", s) is not None), '%P')
            self.res_entry = styled_entry(rrow, textvariable=self.v_res, width=6,
                                          validate="key", validatecommand=vcmd)
            self.res_entry.pack(side="left", ipady=4, ipadx=4)
            tk.Label(rrow, text="GB", bg=C["bg"], fg=C["muted"], font=UF(9)).pack(
                side="left", padx=(4, 10))
            presets = [("None", "0")]
            presets += [(f"{g} GB", str(g)) for g in self.PRESET_GB
                        if not self._maxgb or g <= self._maxgb][:4]
            if self._maxgb >= 32:
                presets.append(("Half", f"{int(self._maxgb // 2)}"))
            for txt, val in presets:
                styled_button(rrow, txt, lambda v=val: self.v_res.set(v), small=True).pack(
                    side="left", padx=(0, 4))
            self.res_scale = None
            if self._maxgb >= 2:
                step = 1 if self._maxgb <= 256 else (4 if self._maxgb <= 1024 else 16)
                top = int(self._maxgb // step * step)    # Tk rounds "to" up to a multiple of the step
                self.res_scale = styled_scale(
                    self, from_=0, to=top, resolution=step, bg=C["bg"],
                    command=self._on_scale)
                self.res_scale.pack(fill="x", padx=20, pady=(6, 0))
                ends = tk.Frame(self, bg=C["bg"])
                ends.pack(fill="x", padx=20)
                tk.Label(ends, text="0", bg=C["bg"], fg=C["muted"], font=UF(8)).pack(side="left")
                tk.Label(ends, text=f"{top} GB (or type any size)", bg=C["bg"], fg=C["muted"],
                         font=UF(8)).pack(side="right")
            self.layout_lbl = label(self, "", pady=(6, 0))
            self.data_lbl = label(self, "", fg=C["muted"])
            self.osimg_lbl = label(self, "", fg=C["muted"])
            self.err_lbl = label(self, "", fg=C["danger"], bold=True)

            self.resfs_box = tk.Frame(self, bg=C["bg"])
            self.resfs_box.pack(fill="x", padx=20)
            self.resfs_row = tk.Frame(self.resfs_box, bg=C["bg"])
            tk.Label(self.resfs_row, text="Format the reserved space as", bg=C["bg"],
                     fg=C["text"], font=UF(9)).pack(side="left")
            ttk.Combobox(self.resfs_row, textvariable=self.v_resfs, state="readonly", width=8,
                         font=UF(9), values=RESERVE_FS_CHOICES).pack(side="left", padx=(6, 8))
            tk.Label(self.resfs_row, text="NONE leaves it unallocated for you to use later.",
                     bg=C["bg"], fg=C["muted"], font=UF(9)).pack(side="left")

        # ── Secure Boot (install and update) ──────────────────────────────────
        label(self, "Secure Boot", bold=True, pady=(14, 0))
        tk.Checkbutton(self, text="Support Secure Boot (recommended)", variable=self.v_sb,
                       bg=C["bg"], fg=C["text"], activebackground=C["bg"],
                       activeforeground=C["text"], selectcolor=C["panel2"], font=UF(9), bd=0,
                       highlightthickness=0).pack(anchor="w", padx=18)
        label(self, "On: the drive can boot PCs that have Secure Boot enabled (you may be asked to "
                    "enroll a key on first boot). Off: it only boots when Secure Boot is turned "
                    "off in the PC's firmware.", fg=C["muted"])

        # ── Type-to-confirm for drives that don't look like removable USB ─────
        self.confirm_entry = None
        if self._token:
            label(self, f"This drive holds a system or encrypted data, or isn't a removable "
                        f"USB drive. To erase it, type  {self._token}  below:",
                  fg=C["warn"], bold=True, pady=(14, 2))
            self.confirm_entry = styled_entry(self, textvariable=self.v_confirm, width=24)
            self.confirm_entry.pack(anchor="w", padx=20, ipady=4, ipadx=6)

        # ── Buttons ───────────────────────────────────────────────────────────
        btns = tk.Frame(self, bg=C["bg"])
        btns.pack(fill="x", padx=20, pady=(16, 16))
        if self._install:
            self.go_btn = styled_button(btns, "Erase and set up", self._go, danger=True)
        else:
            self.go_btn = styled_button(btns, action_text or "Update", self._go, accent=True)
        self.go_btn.pack(side="right")
        self.cancel_btn = styled_button(btns, "Cancel", self._cancel)
        self.cancel_btn.pack(side="right", padx=(0, 8))

        for var in (self.v_fs, self.v_res, self.v_confirm):
            var.trace_add("write", self._refresh)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.bind("<Return>", self._on_return)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self._refresh()

        self.update_idletasks()
        try:
            rx = parent.winfo_rootx() + parent.winfo_width() // 2 - self.winfo_width() // 2
            ry = parent.winfo_rooty() + parent.winfo_height() // 2 - self.winfo_height() // 2
            self.geometry(f"+{max(0, rx)}+{max(0, ry)}")
        except Exception:
            ignored()
        try:
            self.grab_set()
        except Exception:
            ignored()
        # Destructive: focus starts on Cancel. Non-destructive update: on the action.
        try:
            (self.confirm_entry or (self.cancel_btn if self._install else self.go_btn)).focus_set()
        except Exception:
            ignored()

    def _on_scale(self, val):
        # Tk runs a Scale's command later (at idle), also for programmatic set() calls, so a
        # flag can't tell "user dragged it" from "we moved it to match the typed number".
        # Compare with the position we last set from code instead: a typed 41 on a 4 GB-step
        # slider (which rests at 40) must not be overwritten by the slider's own rounding.
        v = float(val)
        if v == self._synced:
            return
        self._synced = v
        self.v_res.set(str(int(v)))

    def _reserve_gb(self) -> Optional[float]:
        raw = self.v_res.get().strip()
        if raw in ("", "."):
            return 0.0
        try:
            return max(0.0, float(raw))
        except ValueError:
            return None

    def _refresh(self, *_):
        ok = True
        if self._install:
            self.fs_help.configure(text=self.FS_HELP.get(self.v_fs.get(), ""))
            gb = self._reserve_gb()
            err = ""
            if gb is None:
                err, gb = "Enter the reserved space as a number of GB.", 0.0
            elif self._total and gb > self._maxgb + 1e-9:
                err = (f"Keep at least {self.MIN_DATA_GB:g} GB for your ISOs - "
                       f"the most you can reserve on this drive is {int(self._maxgb)} GB.")
            if self._total:
                data = max(0.0, self._total - gb - self.BOOT_PART_GB)
                layout = (f"ISOs and files: about {data:.1f} GB   \u00b7   Reserved: {gb:g} GB   "
                          f"\u00b7   Boot: 32 MB")
            else:
                layout = f"Reserved: {gb:g} GB at the end of the drive."
            self.layout_lbl.configure(text=layout)
            if self._total:
                n = int(data // self.AVG_ISO_GB)
                if data < self.WARN_DATA_GB:
                    self.data_lbl.configure(
                        text=f"Only room for about {n} typical ISO{'s' if n != 1 else ''}"
                             + (" - consider reserving less." if gb > 0 else " (small drive)."),
                        fg=C["warn"])
                else:
                    self.data_lbl.configure(
                        text=f"Room for roughly {n} typical ISOs (about {self.AVG_ISO_GB:g} GB each).",
                        fg=C["muted"])
            else:
                self.data_lbl.configure(text="")
            if getattr(self, "res_scale", None) is not None:
                self.res_scale.set(min(gb, self._maxgb))
                self._synced = float(self.res_scale.get())
            if gb >= self.OSIMG_MIN_GB:
                self.osimg_lbl.configure(text="✓ Enough room for the OS Image tab (PendriveLinux OS).",
                                         fg=C["success"])
            else:
                self.osimg_lbl.configure(
                    text="The OS Image tab (PendriveLinux OS) needs at least 6 GB reserved.",
                    fg=C["muted"])
            self.err_lbl.configure(text=err)
            if err and not self.err_lbl.winfo_manager():
                self.err_lbl.pack(fill="x", padx=20, before=self.resfs_box)
            elif not err and self.err_lbl.winfo_manager():
                self.err_lbl.pack_forget()
            ok = not err
            if gb > 0:
                if not self.resfs_row.winfo_manager():
                    self.resfs_row.pack(fill="x", pady=(8, 0))
            elif self.resfs_row.winfo_manager():
                self.resfs_row.pack_forget()
        if self._token and self.v_confirm.get().strip().upper() != self._token.upper():
            ok = False
        try:
            self.go_btn.configure(state="normal" if ok else "disabled")
        except Exception:
            ignored()

    def _on_return(self, _e=None):
        w = self.focus_get()
        if isinstance(w, tk.Button):
            w.invoke()

    def _cancel(self):
        self.result = False
        self.destroy()

    def _go(self):
        if str(self.go_btn.cget("state")) == "disabled":
            return
        v = self._vars
        v["nosb"].set(not self.v_sb.get())
        if self._install:
            v["fs"].set(self.v_fs.get())
            v["reserve"].set(self.v_res.get().strip() or "0")
            v["reserve_fs"].set(self.v_resfs.get())
        self.result = True
        self.destroy()


class ProgressDialog(Toplevel):
    def __init__(self, parent, title: str):
        super().__init__(parent)
        _apply_window_chrome(self)
        self.title(title)
        self.configure(bg=C["bg"])
        self.resizable(True, True)
        self.geometry(f"{scaled_window(640)}x{scaled_window(400)}")
        self.grab_set()

        tk.Label(self, text=title, bg=C["bg"], fg=C["text"],
                 font=UF(11, "bold")).pack(padx=16, pady=(14, 4), anchor="w")
        self.progress_lbl = tk.Label(self, text="", bg=C["bg"], fg=C["muted"],
                                     font=UF(9))
        self.progress_lbl.pack(padx=16, anchor="w")
        self.pbar = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.pbar.pack(fill="x", padx=16, pady=(6, 0))

        log_frame = tk.Frame(self, bg=C["panel"], highlightthickness=1,
                             highlightbackground=C["border"])
        log_frame.pack(fill="both", expand=True, padx=16, pady=10)
        sb = styled_scrollbar(log_frame)
        sb.pack(side="right", fill="y")
        self.log_text = tk.Text(log_frame, bg=C["panel"], fg=C["text"],
                                relief="flat", bd=0, font=MF(9),
                                padx=10, pady=8,
                                yscrollcommand=sb.set, state="disabled")
        self.log_text.pack(fill="both", expand=True)
        sb.config(command=self.log_text.yview)

        self.log_text.tag_configure("success", foreground=C["success"])
        self.log_text.tag_configure("error",   foreground=C["danger"])
        self.log_text.tag_configure("warn",    foreground=C["warn"])
        self.log_text.tag_configure("log",     foreground=C["text"])

        self.close_btn = styled_button(self, "Close", self.destroy, small=True)
        self.close_btn.pack(pady=(0, 12))
        self.close_btn.configure(state="disabled")

    def append(self, text: str, typ: str = "log", pct: Optional[int] = None):
        if pct is not None:
            self.pbar["value"] = pct
            self.progress_lbl.configure(text=f"{pct}%")
        if text:
            self.log_text.configure(state="normal")
            tag = typ if typ in ("success", "error", "warn") else "log"
            self.log_text.insert(END, text + "\n", tag)
            self.log_text.see(END)
            self.log_text.configure(state="disabled")
        if typ == "done":
            self.pbar["value"] = 100
            self.close_btn.configure(state="normal")
            self.progress_lbl.configure(text="Done.")


class CustomThemeDialog(Toplevel):
    """Lets the user set a saved-default Ventoy boot menu title/color/
    background image (see save_custom_theme / get_ventoy_theme_source_dir).
    Any image picked is center-cropped and resized to CUSTOM_THEME_BG_W x
    CUSTOM_THEME_BG_H before saving, with a live preview of the crop."""

    PREVIEW_W = 320  # 1024x768 scaled down 1:3.2 for the on-screen preview

    def __init__(self, parent, on_saved: Optional[Callable] = None):
        super().__init__(parent)
        _apply_window_chrome(self)
        self.on_saved = on_saved
        self._pending_image_path: Optional[Path] = None
        self._preview_photo = None

        self.title("Customize YUMI Boot Menu")
        self.configure(bg=C["bg"])
        self.resizable(False, False)
        self.grab_set()

        outer = tk.Frame(self, bg=C["bg"])
        outer.pack(fill="both", expand=True, padx=18, pady=18)

        tk.Label(outer, text="Customize YUMI Boot Menu", bg=C["bg"], fg=C["text"],
                 font=UF(12, "bold")).pack(anchor="w")
        tk.Label(outer,
                 text="Saved once, applied to every drive you prepare from now on.",
                 bg=C["bg"], fg=C["muted"], font=UF(9)).pack(anchor="w", pady=(2, 12))

        custom = get_custom_theme() or {}

        # Title text
        title_row = tk.Frame(outer, bg=C["bg"])
        title_row.pack(fill="x", pady=(0, 8))
        tk.Label(title_row, text="Boot menu title:", bg=C["bg"], fg=C["muted"],
                 font=UF(9), width=16, anchor="w").pack(side="left")
        self.title_var = StringVar(value=custom.get("title", "YUMI"))
        styled_entry(title_row, textvariable=self.title_var, width=24, font=UF(9)).pack(
            side="left", ipady=3, ipadx=4)

        # Title color
        color_row = tk.Frame(outer, bg=C["bg"])
        color_row.pack(fill="x", pady=(0, 12))
        tk.Label(color_row, text="Title color (hex):", bg=C["bg"], fg=C["muted"],
                 font=UF(9), width=16, anchor="w").pack(side="left")
        self.color_var = StringVar(value=custom.get("title_color", "#ffff00"))
        styled_entry(color_row, textvariable=self.color_var, width=10, font=MF(9)).pack(
            side="left", ipady=3, ipadx=4)
        self.color_swatch = tk.Frame(color_row, width=24, height=24,
                                      bg=self._safe_color(self.color_var.get()),
                                      highlightthickness=1, highlightbackground=C["border"])
        self.color_swatch.pack(side="left", padx=(8, 0))
        self.color_var.trace_add("write", lambda *_: self._update_swatch())

        # Background image
        img_hdr = tk.Frame(outer, bg=C["bg"])
        img_hdr.pack(fill="x")
        tk.Label(img_hdr, text=f"Background image ({CUSTOM_THEME_BG_W}x{CUSTOM_THEME_BG_H}):",
                 bg=C["bg"], fg=C["muted"], font=UF(9)).pack(side="left")

        preview_h = int(self.PREVIEW_W * CUSTOM_THEME_BG_H / CUSTOM_THEME_BG_W)
        self.preview_canvas = tk.Canvas(
            outer, width=self.PREVIEW_W, height=preview_h,
            bg=C["panel"], highlightthickness=1, highlightbackground=C["border"],
        )
        self.preview_canvas.pack(pady=(6, 6))

        btn_row = tk.Frame(outer, bg=C["bg"])
        btn_row.pack(fill="x")
        choose_btn = styled_button(btn_row, "Choose Image...", self._choose_image, small=True)
        choose_btn.pack(side="left")
        if not _PIL_AVAILABLE:
            choose_btn.configure(state="disabled")
            tk.Label(outer, text="Pillow isn't installed in this environment - "
                                  "image customization is unavailable, but title/color still work.",
                     bg=C["bg"], fg=C["warn"], font=UF(8, "italic"),
                     wraplength=self.PREVIEW_W).pack(anchor="w", pady=(2, 0))

        self._load_initial_preview(custom)

        # Save / Reset / Cancel
        tk.Frame(outer, bg=C["border"], height=1).pack(fill="x", pady=(12, 10))
        action_row = tk.Frame(outer, bg=C["bg"])
        action_row.pack(fill="x")
        styled_button(action_row, "Save", self._save, success=True).pack(side="left")
        styled_button(action_row, "Reset to Default", self._reset).pack(side="left", padx=(8, 0))
        styled_button(action_row, "Cancel", self.destroy).pack(side="right")

    def _safe_color(self, value: str) -> str:
        """Tk raises on an invalid color string - fall back to the stock
        yellow rather than letting a bad hex typed mid-edit crash the swatch.
        Queries validity via this dialog's own winfo_rgb rather than
        spinning up a scratch Toplevel() - that was leaving a real blank
        window on screen (never destroyed) every time this ran, which with
        _update_swatch firing on every keystroke meant one extra window
        per character typed into the color field."""
        try:
            self.winfo_rgb(value)
            return value
        except Exception:
            return "#ffff00"

    def _update_swatch(self):
        self.color_swatch.configure(bg=self._safe_color(self.color_var.get()))

    def _load_initial_preview(self, custom: dict):
        if custom.get("has_image") and CUSTOM_THEME_BG_PATH.exists():
            self._show_preview(CUSTOM_THEME_BG_PATH)
        else:
            stock_bg = YUMIFILES / "ventoy" / "theme" / "YUMI" / "background.png"
            if stock_bg.exists():
                self._show_preview(stock_bg)

    def _show_preview(self, image_path: Path):
        if not _PIL_AVAILABLE:
            return
        preview_h = int(self.PREVIEW_W * CUSTOM_THEME_BG_H / CUSTOM_THEME_BG_W)
        img = Image.open(image_path).convert("RGB").resize(
            (self.PREVIEW_W, preview_h), Image.LANCZOS
        )
        self._preview_photo = ImageTk.PhotoImage(img)
        self.preview_canvas.delete("all")
        self.preview_canvas.create_image(0, 0, anchor="nw", image=self._preview_photo)

    def _choose_image(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="Choose a background image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.gif"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            cropped = prepare_custom_theme_image(Path(path))
        except Exception as e:
            messagebox.showerror("Image error", f"Couldn't process that image:\n{e}", parent=self)
            return
        self._pending_image_path = cropped
        self._show_preview(cropped)

    def _save(self):
        title = self.title_var.get().strip() or "YUMI"
        color = self.color_var.get().strip() or "#ffff00"
        try:
            self.winfo_rgb(color)
        except Exception:
            messagebox.showerror("Invalid color", f"'{color}' isn't a valid hex color.", parent=self)
            return
        save_custom_theme(title=title, title_color=color, image_path=self._pending_image_path)
        if self._pending_image_path:
            Path(self._pending_image_path).unlink(missing_ok=True)
        if self.on_saved:
            self.on_saved()
        self.destroy()

    def _reset(self):
        if not messagebox.askyesno(
            "Reset boot menu theme",
            "Remove the custom title/color/image and go back to the default "
            "YUMI boot theme for future installs?",
            parent=self,
        ):
            return
        reset_custom_theme()
        if self.on_saved:
            self.on_saved()
        self.destroy()


# ═════════════════════════════════════════════════════════════════════════
# SECTION 13: APP ENTRY POINT, UPDATE CHECK & ELEVATION HELPERS
# ═════════════════════════════════════════════════════════════════════════
# ── Entry point ────────────────────────────────────────────────────────────────

def _show_license_dialog() -> bool:
    """
    Show a brief disclaimer before the app starts. The GPL only requires
    the license to accompany the program and be available to the user -
    not a click-through ceremony - so this keeps it short with a link to
    the full text rather than forcing a scroll-to-bottom read.
    Returns True if the user clicks Continue, False if they decline/close.

    Shown on every launch - Accept is required to run - unless the user
    ticked "Don't show this again" on a previous Accept, which stores
    disclaimer_accepted in SETTINGS_PATH (see load_settings()/save_settings()
    near BASE_DIR). Accepting WITHOUT the box ticked is for this run only,
    so the notice is not silently dismissed forever by a single click.
    """
    if _SETTINGS.get("disclaimer_accepted"):
        return True

    _set_windows_app_id()
    root = tk.Tk(className="YUMI")
    _init_fonts()  # resolve UI/mono font families now that a Tk root exists
    _init_scale(root)  # resolve display scale now that a Tk root exists
    _configure_ttk_styles(root)
    _apply_window_chrome(root)
    root.title("YUMI")
    try:
      if IS_WINDOWS:
        _apply_windows_taskbar_icon(root, BASE_DIR / "yumi.ico")
      else:
        icon_path = BASE_DIR / "yumi_icon.png"
        if icon_path.exists():
          _disclaimer_icon = PhotoImage(file=str(icon_path))
          root.iconphoto(True, _disclaimer_icon)
    except Exception:
        ignored()
    # Start at a reasonable default size; this gets replaced below with the
    # window's *actual* required size once content is laid out, so the
    # buttons can never end up pushed outside a stale hardcoded geometry
    # if fonts render larger than expected (e.g. HiDPI/scaling mismatches).
    root.geometry(f"{scaled_window(480)}x{scaled_window(320)}")
    root.configure(bg=C["bg"])
    root.resizable(False, False)

    accepted = {"value": False}

    body = tk.Frame(root, bg=C["bg"])
    body.pack(fill="both", expand=True, padx=24, pady=20)

    tk.Label(
        body, text="YUMI Disclaimer",
        bg=C["bg"], fg=C["text"], font=UF(13, "bold"),
    ).pack(anchor="w")

    notice = (
        "This tool is provided as-is, with no warranty of any kind. "
        "By continuing, you accept full responsibility for any data "
        "loss or damage that may result from its use.\n\n"
        "The YUMI core is free, open-source software released under the GNU "
        "GPL. It bundles Ventoy, 7-Zip, mke2fs, and dd, each under "
        "their own open-source license."
    )
    tk.Label(
        body, text=notice, bg=C["bg"], fg=C["text"],
        font=UF(10), justify="left", wraplength=430,
    ).pack(anchor="w", pady=(12, 0))

    license_path = BASE_DIR / "YUMI-Copying.txt"
    if license_path.exists():
        def _show_license_text(path=license_path, title="YUMI-Copying.txt"):
            # Read and display the license in-app instead of shelling out to
            # an external opener/browser. On Linux, when YUMI is run via
            # sudo/pkexec, BASE_DIR (and this file) live in the root-owned
            # PyInstaller onefile extraction dir (/tmp/_MEIxxxxxx, mode 0700).
            # _open_url() correctly drops privileges to the real desktop user
            # before calling xdg-open, but that means an unprivileged xdg-open
            # can't read a root-only temp file -> "permission denied". Reading
            # the file ourselves (still running as root/this process) and
            # rendering it in a Tk Text widget sidesteps that entirely, and
            # satisfies the GPL requirement that the license be available
            # without forcing a scroll-to-bottom click-through ceremony.
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except Exception as e:
                messagebox.showerror("License", f"Could not read license file:\n{e}")
                return

            win = Toplevel(root)
            _apply_window_chrome(win)
            win.title(title)
            win.configure(bg=C["bg"])
            win.geometry(f"{scaled_window(660)}x{scaled_window(500)}")

            frame = tk.Frame(win, bg=C["panel"], highlightthickness=1,
                             highlightbackground=C["border"])
            frame.pack(fill="both", expand=True, padx=14, pady=(14, 10))

            scrollbar = styled_scrollbar(frame)
            scrollbar.pack(side="right", fill="y")

            txt_widget = Text(
                frame, wrap="word", bg=C["panel"], fg=C["text"],
                font=MF(9),
                yscrollcommand=scrollbar.set, relief="flat", bd=0,
                padx=12, pady=12,
            )
            txt_widget.insert("1.0", text)
            txt_widget.configure(state="disabled")
            txt_widget.pack(side="left", fill="both", expand=True)
            scrollbar.configure(command=txt_widget.yview)

            styled_button(win, "Close", win.destroy).pack(pady=(0, 12))

            win.transient(root)
            win.grab_set()

        link = styled_button(
            body, "View full license (YUMI-Copying.txt)", _show_license_text,
            ghost=True, small=True,
        )
        link.pack(anchor="w", pady=(10, 0))

    notices_path = BASE_DIR / "THIRD_PARTY_NOTICES.txt"
    if license_path.exists() and notices_path.exists():
        styled_button(
            body, "Third-party notices (THIRD_PARTY_NOTICES.txt)",
            lambda: _show_license_text(notices_path, "THIRD_PARTY_NOTICES.txt"),
            ghost=True, small=True,
        ).pack(anchor="w", pady=(6, 0))

    btn_row = tk.Frame(body, bg=C["bg"])
    btn_row.pack(fill="x", side="bottom", pady=(20, 0))

    # Packed after btn_row (both side="bottom") so it sits just above the
    # buttons: Accept is the only thing that proceeds; this box only decides
    # whether the notice is shown again next launch.
    dont_show = tk.BooleanVar(value=False)
    tk.Checkbutton(
        body, text="Don't show this again", variable=dont_show,
        bg=C["bg"], fg=C["text"], activebackground=C["bg"],
        activeforeground=C["text"], selectcolor=C["panel2"],
        highlightthickness=0, bd=0, font=UF(10), cursor="hand2",
    ).pack(anchor="w", side="bottom", pady=(14, 0))

    def _on_accept():
        accepted["value"] = True
        if dont_show.get():
            save_settings(disclaimer_accepted=True)
        root.destroy()

    styled_button(btn_row, "Accept", _on_accept, accent=True).pack(side="right")
    styled_button(btn_row, "Cancel", root.destroy).pack(side="right", padx=(0, 8))

    root.protocol("WM_DELETE_WINDOW", root.destroy)  # closing = decline

    # Resize to whatever the widgets actually need once laid out, so a
    # scaling/DPI mismatch can never leave the Accept/Cancel buttons
    # clipped outside a stale fixed-size window. Floor at the original
    # default size (never shrink below it), and cap at the screen size.
    root.update_idletasks()
    req_w = max(scaled_window(480), root.winfo_reqwidth() + scaled(16))
    req_h = max(scaled_window(320), root.winfo_reqheight() + scaled(16))
    req_w = min(req_w, root.winfo_screenwidth() - 40)
    req_h = min(req_h, root.winfo_screenheight() - 80)
    root.geometry(f"{req_w}x{req_h}")

    root.eval('tk::PlaceWindow . center')
    root.mainloop()

    return accepted["value"]


class DiagnosticsDialog(Toplevel):
    """Searchable diagnostics, error classification, and operation audit explorer."""

    def __init__(self, parent, log_lines: List[str], drive: Optional[dict] = None):
        super().__init__(parent)
        _apply_window_chrome(self)
        self.title("Diagnostics & Operation History")
        self.configure(bg=C["bg"])
        self.geometry(f"{scaled_window(860)}x{scaled_window(590)}")
        self.minsize(scaled_window(660), scaled_window(450))
        self._drive = drive
        self._raw_log_lines = list(log_lines)
        self._mode_var = StringVar(value="logs")
        self._level_var = StringVar(value="ALL")
        self._search_var = StringVar()

        hdr = tk.Frame(self, bg=C["panel"])
        hdr.pack(fill="x")
        tk.Frame(hdr, bg=C["accent"], height=2).pack(fill="x")
        top = tk.Frame(hdr, bg=C["panel"])
        top.pack(fill="x", padx=16, pady=(10, 8))
        tk.Label(top, text="Diagnostics, Log Search & Operation History",
                 bg=C["panel"], fg=C["text"], font=UF(12, "bold")).pack(side="left")

        mode_row = tk.Frame(top, bg=C["panel"])
        mode_row.pack(side="right")
        self._btn_logs = styled_button(mode_row, "Session Logs", lambda: self._set_mode("logs"), small=True, accent=True)
        self._btn_logs.pack(side="left", padx=(0, 6))
        self._btn_audit = styled_button(mode_row, "Operation Audit History", lambda: self._set_mode("audit"), small=True)
        self._btn_audit.pack(side="left")

        bar = tk.Frame(self, bg=C["bg"])
        bar.pack(fill="x", padx=16, pady=(8, 6))
        tk.Label(bar, text="Filter:", bg=C["bg"], fg=C["muted"], font=UF(9)).pack(side="left")
        self._search_entry = styled_entry(bar, textvariable=self._search_var, width=28)
        self._search_entry.pack(side="left", padx=(6, 10), ipady=3)
        self._search_var.trace_add("write", lambda *_: self._refresh_view())

        self._level_btns: Dict[str, RoundedBadge] = {}
        lvl_tones = {
            "ALL": "primary",
            "ERROR": "danger",
            "WARN": "warning",
            "SUCCESS": "success",
        }

        def _pick_level(val: str):
            self._level_var.set(val)
            self._sync_level_pills()
            self._refresh_view()

        def _sync_level_pills():
            cur = self._level_var.get()
            for name, badge in self._level_btns.items():
                if name == cur:
                    bg_c, fg_c, brd_c = bs_badge_colors(lvl_tones[name])
                else:
                    bg_c, fg_c, brd_c = C["panel2"], C["muted"], C["border"]
                badge.configure(bg=bg_c, fg=fg_c, highlightbackground=brd_c)

        self._sync_level_pills = _sync_level_pills
        for lvl in ("ALL", "ERROR", "WARN", "SUCCESS"):
            rb = RoundedBadge(
                bar, text=lvl, bg=C["panel2"], fg=C["muted"], border=C["border"],
                outer_bg=C["bg"], font=UF(8, "bold"), padx=11, pady=4, cursor="hand2",
            )
            rb.pack(side="left", padx=3)
            rb.bind("<Button-1>", lambda _e, v=lvl: _pick_level(v))
            self._level_btns[lvl] = rb
        _sync_level_pills()

        # Pack bottom footer BEFORE expanding body_outer so footer buttons are never clipped
        foot = tk.Frame(self, bg=C["bg"])
        foot.pack(side="bottom", fill="x", padx=16, pady=(4, 14))
        self._count_lbl = tk.Label(foot, text="", bg=C["bg"], fg=C["muted"], font=UF(9))
        self._count_lbl.pack(side="left")
        styled_button(foot, "Close", self.destroy, small=True, icon="x-circle").pack(side="right")
        styled_button(foot, "Export Report…", self._export_report, small=True, accent=True, icon="download").pack(side="right", padx=(0, 8))
        styled_button(foot, "Copy Diagnostics", self._copy_diag, small=True, icon="copy").pack(side="right", padx=(0, 8))
        styled_button(foot, "Refresh", self._refresh_view, small=True, icon="arrow-repeat").pack(side="right", padx=(0, 8))

        body_outer = RoundedCard(self, bg=C["panel"], border=C["border"],
                                 outer_bg=C["bg"], radius=scaled(10), pad=4)
        body_outer.pack(fill="both", expand=True, padx=16, pady=(2, 8))
        body = body_outer.body
        sb = styled_scrollbar(body)
        sb.pack(side="right", fill="y")
        self._text = tk.Text(
            body, bg=C["entry_bg"], fg=C["text"], relief="flat", bd=0,
            font=MF(9), padx=10, pady=8, wrap="word", height=12, yscrollcommand=sb.set,
        )
        self._text.pack(fill="both", expand=True)
        sb.config(command=self._text.yview)
        self._text.tag_configure("ERROR", foreground=C["danger"])
        self._text.tag_configure("WARN", foreground=C["warn"])
        self._text.tag_configure("SUCCESS", foreground=C["success"])
        self._text.tag_configure("HINT", foreground=C["accent"])
        self._text.tag_configure("LOG", foreground=C["text"])

        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Control-f>", lambda _e: self._search_entry.focus_set())
        self._refresh_view()

    def _set_mode(self, mode: str):
        self._mode_var.set(mode)
        self._refresh_view()

    def _classify_line(self, line: str) -> str:
        low = line.lower()
        if any(k in low for k in ("error", "failed", "mismatch", "denied", "cannot ", "refused", "fatal")):
            return "ERROR"
        if any(k in low for k in ("warn", "cancelled", "irreversible", "limit", "falling back")):
            return "WARN"
        if any(k in low for k in ("done", "success", "verified", "installed", "complete", "✓")):
            return "SUCCESS"
        return "LOG"

    def _refresh_view(self):
        q = self._search_var.get().strip().lower()
        lvl_filter = self._level_var.get()
        mode = self._mode_var.get()
        self._text.configure(state="normal")
        self._text.delete("1.0", END)
        shown = 0

        if mode == "logs":
            for ln in self._raw_log_lines:
                cls = self._classify_line(ln)
                if lvl_filter != "ALL" and cls != lvl_filter:
                    continue
                if q and q not in ln.lower():
                    continue
                self._text.insert(END, f"[{cls}] {ln}\n", cls)
                if cls == "ERROR":
                    hint = friendly_hint(ln)
                    if hint:
                        self._text.insert(END, f"   → Recovery: {hint}\n", "HINT")
                shown += 1
        else:
            from yumi_engine.job_state import get_default_audit_trail
            entries = list(reversed(get_default_audit_trail().read_recent(200)))
            for item in entries:
                st = str(item.get("state", "LOG"))
                cls = "ERROR" if st == "FAILED" else ("WARN" if st == "CANCELLED" else ("SUCCESS" if st == "COMPLETED" else "LOG"))
                if lvl_filter != "ALL" and cls != lvl_filter:
                    continue
                rec_tag = "Recoverable" if item.get("recoverable") else "IRREVERSIBLE"
                dry_tag = " [DRY-RUN]" if item.get("dry_run") else ""
                summary = (
                    f"{item.get('timestamp','')} | {item.get('operation','')}{dry_tag} | "
                    f"{st} ({rec_tag}) | target={item.get('target','')}"
                )
                if item.get("verified_sha256"):
                    summary += f" | sha256={item['verified_sha256'][:16]}…"
                if item.get("details"):
                    summary += f" | {item['details']}"
                if q and q not in summary.lower() and q not in str(item.get("recovery_note", "")).lower():
                    continue
                self._text.insert(END, summary + "\n", cls)
                if item.get("recovery_note"):
                    self._text.insert(END, f"   → {item['recovery_note']}\n", "HINT")
                shown += 1

        if shown == 0:
            self._text.insert(END, "No matching entries.\n", "LOG")
        self._text.configure(state="disabled")
        self._count_lbl.configure(text=f"Showing {shown} {'log lines' if mode == 'logs' else 'audit entries'}")

    def _copy_diag(self):
        if getattr(self, "_diag_busy", False):
            return
        self._diag_busy = True
        try:
            self.configure(cursor="watch")
        except Exception:
            pass
        raw = "\n".join(self._raw_log_lines)
        drv = dict(self._drive) if self._drive else None

        def _work():
            try:
                report = collect_diagnostics(drv, raw)
            except Exception as exc:
                report = f"Diagnostics error: {exc}\n\n{raw}"

            def _done():
                self._diag_busy = False
                try:
                    if not self.winfo_exists():
                        return
                    self.configure(cursor="")
                    self.clipboard_clear()
                    self.clipboard_append(report)
                except Exception:
                    return
                messagebox.showinfo("Diagnostics Copied", "Diagnostics report copied to clipboard.", parent=self)

            try:
                self.after(0, _done)
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _export_report(self):
        if getattr(self, "_diag_busy", False):
            return
        from yumi_engine.job_state import get_default_audit_trail
        out = filedialog.asksaveasfilename(
            parent=self,
            title="Export Diagnostics Report",
            defaultextension=".txt",
            initialfile="yumi-diagnostics-report.txt",
            filetypes=[("Text report", "*.txt"), ("JSON report", "*.json"), ("All files", "*.*")],
        )
        if not out:
            return
        self._diag_busy = True
        try:
            self.configure(cursor="watch")
        except Exception:
            pass
        raw_lines = list(self._raw_log_lines)
        drv = dict(self._drive) if self._drive else None

        def _work():
            err = None
            try:
                diag_txt = collect_diagnostics(drv, "\n".join(raw_lines))
                if out.lower().endswith(".json"):
                    payload = {
                        "diagnostics": diag_txt,
                        "logs": raw_lines,
                        "audit": get_default_audit_trail().read_recent(200),
                    }
                    Path(out).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
                else:
                    audit_lines = [
                        f"{e.get('timestamp')} | {e.get('operation')} | {e.get('state')} | {e.get('target')} | {e.get('details')}"
                        for e in get_default_audit_trail().read_recent(100)
                    ]
                    txt = (
                        diag_txt
                        + "\n\n=== Operation Audit History ===\n"
                        + ("\n".join(audit_lines) if audit_lines else "(none)")
                        + "\n"
                    )
                    Path(out).write_text(txt, encoding="utf-8")
            except Exception as exc:
                err = exc

            def _done():
                self._diag_busy = False
                try:
                    if not self.winfo_exists():
                        return
                    self.configure(cursor="")
                except Exception:
                    return
                if err is not None:
                    messagebox.showerror("Export Failed", str(err), parent=self)
                else:
                    messagebox.showinfo("Exported", f"Diagnostics report saved to:\n{out}", parent=self)

            try:
                self.after(0, _done)
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True).start()


class FirstRunWizard(Toplevel):
    """3-step first-run onboarding and safety defaults setup wizard."""

    def __init__(self, parent, *, current_fs: str = "EXFAT", on_finish: Optional[Callable[[dict], None]] = None):
        super().__init__(parent)
        _apply_window_chrome(self)
        self.title("Welcome to YUMI Py — Setup Wizard")
        self.configure(bg=C["bg"])
        self.resizable(False, False)
        self._on_finish = on_finish
        self._step = 0
        self.completed = False

        settings = load_settings()
        self.v_fs = StringVar(value=current_fs if current_fs in ("EXFAT", "NTFS", "FAT32") else "EXFAT")
        self.v_verify_default = BooleanVar(value=bool(settings.get("verify_default", True)))
        self.v_updates = BooleanVar(value=bool(settings.get("check_updates_at_startup", True)))

        tk.Frame(self, bg=C["accent"], height=2).pack(fill="x")
        self._hdr_lbl = tk.Label(self, text="", bg=C["bg"], fg=C["text"], font=UF(13, "bold"), anchor="w")
        self._hdr_lbl.pack(fill="x", padx=20, pady=(14, 2))
        self._sub_lbl = tk.Label(self, text="", bg=C["bg"], fg=C["muted"], font=UF(9), anchor="w")
        self._sub_lbl.pack(fill="x", padx=20, pady=(0, 10))

        # Pack footer nav BEFORE expanding body so buttons never clip off the bottom
        nav = tk.Frame(self, bg=C["bg"])
        nav.pack(side="bottom", fill="x", padx=20, pady=(4, 16))
        self._back_btn = styled_button(nav, "Back", self._prev, small=True, icon="chevron-left")
        self._back_btn.pack(side="left")
        self._next_btn = styled_button(nav, "Next", self._next, accent=True, icon="arrow-right")
        self._next_btn.pack(side="right")
        styled_button(nav, "Skip", self._skip, small=True).pack(side="right", padx=(0, 8))

        wiz_outer = RoundedCard(self, bg=C["panel"], border=C["border"],
                                outer_bg=C["bg"], radius=scaled(10), pad=4)
        wiz_outer.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        self._body = wiz_outer.body

        self.bind("<Escape>", lambda _e: self._skip())
        self._render_step()
        self.update_idletasks()
        wiz_w = max(scaled_window(580), self.winfo_reqwidth() + scaled(8))
        wiz_h = max(scaled_window(420), self.winfo_reqheight() + scaled(14))
        self.geometry(f"{wiz_w}x{wiz_h}")

    def _clear_body(self):
        for w in self._body.winfo_children():
            w.destroy()

    def _render_step(self):
        self._clear_body()
        inner = tk.Frame(self._body, bg=C["panel"])
        inner.pack(fill="both", expand=True, padx=16, pady=14)

        if self._step == 0:
            self._hdr_lbl.configure(text="Step 1 of 3 · Safe Drive Workflow")
            self._sub_lbl.configure(text="How YUMI Py protects your internal disks and data")
            for bullet in (
                "• Physical disk identity (model, size & serial) is re-verified immediately before destructive writes.",
                "• Recoverable tasks (ISO copy/download) use staging files; Prepare/Wipe/Flash warn clearly before erasing.",
                "• Use Dry Run (Preview) anytime in Drive Tools or Prepare before committing disk changes.",
            ):
                tk.Label(inner, text=bullet, bg=C["panel"], fg=C["text"], font=UF(9),
                         wraplength=490, justify="left", anchor="w").pack(fill="x", pady=4)
        elif self._step == 1:
            self._hdr_lbl.configure(text="Step 2 of 3 · Default Filesystem & Verification")
            self._sub_lbl.configure(text="Recommended defaults for new multiboot USB drives")
            tk.Label(inner, text="Preferred USB filesystem for new prepares:",
                     bg=C["panel"], fg=C["muted"], font=UF(9)).pack(anchor="w", pady=(2, 4))
            ttk.Combobox(inner, textvariable=self.v_fs, state="readonly", width=12,
                         values=["EXFAT", "NTFS", "FAT32"]).pack(anchor="w", pady=(0, 8))
            tk.Label(inner, text="Tip: exFAT supports files larger than 4 GB (Windows 11, Ubuntu, Fedora ISOs).",
                     bg=C["panel"], fg=C["accent"], font=UF(8), wraplength=490, justify="left").pack(anchor="w")
            tk.Checkbutton(
                inner, text="Verify written images & backups against SHA-256 read-back by default",
                variable=self.v_verify_default, bg=C["panel"], fg=C["text"],
                selectcolor=C["panel2"], activebackground=C["panel"], font=UF(9),
                highlightthickness=0, bd=0,
            ).pack(anchor="w", pady=(12, 0))
        else:
            self._hdr_lbl.configure(text="Step 3 of 3 · Updates & Keyboard Shortcuts")
            self._sub_lbl.configure(text="Quick navigation shortcuts and startup preferences")
            tk.Checkbutton(
                inner, text="Check for YUMI Py updates at startup",
                variable=self.v_updates, bg=C["panel"], fg=C["text"],
                selectcolor=C["panel2"], activebackground=C["panel"], font=UF(9),
                highlightthickness=0, bd=0,
            ).pack(anchor="w", pady=(2, 10))
            tk.Label(
                inner,
                text="Keyboard shortcuts:  F5 Refresh Drives  ·  Ctrl+F Search Catalog  ·  Ctrl+D Diagnostics  ·  Ctrl+1..8 Switch Tabs",
                bg=C["panel2"], fg=C["text"], font=MF(8), wraplength=490, justify="left", padx=10, pady=8,
            ).pack(fill="x", pady=(4, 0))

        self._back_btn.configure(state="normal" if self._step > 0 else "disabled")
        self._next_btn.configure(
            text="Finish" if self._step == 2 else "Next",
            icon="check-circle" if self._step == 2 else "arrow-right",
        )

    def _prev(self):
        if self._step > 0:
            self._step -= 1
            self._render_step()

    def _next(self):
        if self._step < 2:
            self._step += 1
            self._render_step()
            return
        prefs = {
            "prep_fs": self.v_fs.get(),
            "verify_default": bool(self.v_verify_default.get()),
            "check_updates_at_startup": bool(self.v_updates.get()),
            "first_run_completed": True,
        }
        save_settings(**prefs)
        self.completed = True
        if self._on_finish:
            self._on_finish(prefs)
        self.destroy()

    def _skip(self):
        save_settings(first_run_completed=True)
        self.destroy()


__all__ = [
    "_ERROR_HINTS",
    "friendly_hint",
    "collect_diagnostics",
    "_ForwardReader",
    "_osimg_probe_image",
    "PrepareDriveDialog",
    "ProgressDialog",
    "CustomThemeDialog",
    "DiagnosticsDialog",
    "FirstRunWizard",
    "_show_license_dialog",
    "_StudioMessageBox",
    "messagebox",
]



