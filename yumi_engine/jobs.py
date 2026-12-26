"""YUMI Py engine - Install, prepare and wipe job runners.

Split out of yumi_gui.py (1.1.16) so the build compiles several
smaller modules in parallel. Code is unchanged; yumi_gui re-exports every
name, so yumi_gui.<name> still works.
"""
import errno
import hashlib
import hmac
from .errlog import ignored
from .job_state import (  # noqa: F401
    AuditTrail,
    JobCancelled,
    JobPhase,
    JobStateStore,
    JobTracker,
    compute_file_sha256,
    fingerprint_size_bytes,
    get_default_audit_trail,
    independent_verify_file,
    load_incomplete_jobs,
    recovery_guidance,
    validate_device_capacity,
    validate_partition_layout,
)
from .core import (  # noqa: F401
    BASE_DIR,
    Callable,
    Entry,
    IS_WINDOWS,
    List,
    OSIMG_DEFAULT_LABEL,
    Optional,
    PORTABLEEMU_ZIP_URL,
    Path,
    Toplevel,
    Tuple,
    VENTOY_DIR,
    YUMI2DISK,
    YUMIFILES,
    _check_output,
    _find_windows_ventoy_zip,
    _https_context,
    _https_context_diag,
    _is_admin,
    _popen,
    _portable_data_dir,
    _run,
    get_ventoy_theme_source_dir,
    json,
    os,
    queue,
    re,
    shlex,
    shutil,
    ssl,
    struct,
    subprocess,
    sudo_script,
    sys,
    tempfile,
    threading,
    time,
    tk,
    unquote,
    urllib,
    urlsplit,
    zipfile,
)
try:
    from .core import iso_resolver  # noqa: F401
except ImportError:
    pass
from .theme import (  # noqa: F401
    C,
    UF,
)
from .winraw import (  # noqa: F401
    _Win32RawHandle,
)
from .drives import (  # noqa: F401
    COPY_TMP_SUFFIX,
    ChunkedFlusher,
    ERASE_ALSO,
    _BUSY_LETTERS,
    _check_target,
    _describe_target,
    _device_is_boot_backing,
    _find_existing_org_root,
    _guard_job_target,
    _guard_volume,
    _inject_linux_guard,
    _linux_partition_layout,
    _lock_marker_shell,
    _physical_fp,
    _plan_line,
    _update_layout_verdict,
    _windows_disk_identity_by_index,
    _windows_disk_num_map,
    _windows_find_data_letter,
    _windows_fingerprint,
    _windows_partition_layout,
    _windows_protected_disk_nums,
    _write_drive_lock_marker,
    backend_filename,
    casper_label,
    check_volume,
    create_zero_filled_file,
    drive_root,
    is_elevated,
    record_installed_distro,
    resolve_prepare_mode_ex,
    sync_installed_txt,
    ventoy_json_path,
    verify_fingerprint,
    yumi_root,
)
from .imaging import (  # noqa: F401
    FAT32_MAX_FILE_BYTES,
    _FSCTL_DISMOUNT_VOLUME,
    _FSCTL_LOCK_VOLUME,
    _TransferRate,
    _diskpart_rc_hint,
    _ensure_drive_writable,
    _fat32_file_limit_error,
    _is_fat32_fs,
    _make_persistence_progress_callback,
    _not_enough_space,
    _transfer_label,
    _wait_for_disk_volume,
    _win32_lock_and_dismount_letter,
)


# ═════════════════════════════════════════════════════════════════════════
# SECTION 7: INSTALL, PREPARE & WIPE JOB RUNNERS
# (run_vhd_install, run_install, run_download_iso, run_remove, run_prepare,
#  run_wipe - the worker-thread jobs launched from the GUI)
# ═════════════════════════════════════════════════════════════════════════
# ── sudo helper (Linux only) ───────────────────────────────────────────────────
def _ask_sudo_password(prompt: str = "This action requires administrator (sudo) privileges.\n\nEnter your password:") -> Optional[str]:
    """Show a Tk password dialog on the calling thread and return the entered
    password, or None if the user cancelled. Must be called from the main thread."""
    result: list = [None]
    dlg = Toplevel()
    dlg.title("Administrator Password")
    dlg.resizable(False, False)
    dlg.configure(bg=C["bg"])
    dlg.grab_set()

    tk.Label(dlg, text=prompt, bg=C["bg"], fg=C["text"],
             font=UF(10), justify="left", wraplength=340).pack(padx=20, pady=(18, 8))

    entry = Entry(dlg, show="•", bg=C["entry_bg"], fg=C["text"],
                  insertbackground=C["text"], font=UF(11), width=28,
                  relief="flat", bd=4)
    entry.pack(padx=20, pady=(0, 14))
    entry.focus_set()

    btn_row = tk.Frame(dlg, bg=C["bg"])
    btn_row.pack(pady=(0, 16))

    def _ok(event=None):
        result[0] = entry.get()
        dlg.destroy()

    def _cancel(event=None):
        dlg.destroy()

    tk.Button(btn_row, highlightthickness=0, text="Cancel", command=_cancel,
              bg=C["panel2"], fg=C["muted"], relief="flat",
              font=UF(10), padx=12, pady=4).pack(side="left", padx=6)
    tk.Button(btn_row, highlightthickness=0, text="OK", command=_ok,
              bg=C["accent"], fg=C["bg"], relief="flat",
              font=UF(10, "bold"), padx=12, pady=4).pack(side="left", padx=6)

    dlg.bind("<Return>", _ok)
    dlg.bind("<Escape>", _cancel)

    # Centre over the root window
    dlg.update_idletasks()
    try:
        root = dlg.nametowidget(".")
        rx = root.winfo_rootx() + root.winfo_width() // 2 - dlg.winfo_width() // 2
        ry = root.winfo_rooty() + root.winfo_height() // 2 - dlg.winfo_height() // 2
        dlg.geometry(f"+{rx}+{ry}")
    except Exception:
        ignored()

    dlg.wait_window()
    return result[0]


# ── Windows Ventoy helper ──────────────────────────────────────────────────────
def _find_ventoy2disk(tmp_dir: Path) -> Optional[Path]:
    """Locate Ventoy2Disk.exe - prefer top-level (not altexe/)."""
    for vdir in sorted(tmp_dir.glob("ventoy-*")):
        for name in ("Ventoy2Disk.exe", "Ventoy2Disk_X64.exe"):
            candidate = vdir / name
            if candidate.is_file():
                return candidate
    for name in ("Ventoy2Disk.exe", "Ventoy2Disk_X64.exe"):
        for candidate in tmp_dir.rglob(name):
            if "altexe" not in candidate.parts:
                return candidate
    for name in ("Ventoy2Disk.exe", "Ventoy2Disk_X64.exe"):
        for candidate in tmp_dir.rglob(name):
            return candidate
    return None


# ── Job runners ────────────────────────────────────────────────────────────────

_INSTALL_IMAGE_NAMES = ("install.wim", "install.esd", "install.swm")


def _find_install_image(root: Path) -> Optional[Path]:
    """The Windows image in an extracted ISO or archive: install.wim, install.esd
    or the first part of a split install.swm, in any letter case. A Windows ISO
    keeps it in sources\\; an archive may hold the ISO's files one folder down.
    Prefers one in a folder named "sources", then .wim over .esd over .swm, then the
    shallowest."""
    found = []
    try:
        for p in root.rglob("*"):
            if p.name.lower() in _INSTALL_IMAGE_NAMES and p.is_file():
                found.append(p)
    except OSError:
        ignored()
    if not found:
        return None
    rank = {n: i for i, n in enumerate(_INSTALL_IMAGE_NAMES)}
    return min(found, key=lambda p: (p.parent.name.lower() != "sources",
                                     rank[p.name.lower()], len(p.relative_to(root).parts)))


def _safe_diskpart_label(label: str, fs: str = "") -> str:
    """Return a diskpart/mkfs-safe volume label free of newlines, quotes, and shell metacharacters."""
    cleaned = re.sub(r"[^A-Za-z0-9 _.-]+", "", str(label or "YUMI")).strip() or "YUMI"
    return cleaned[:11] if str(fs or "").strip().upper() == "FAT32" else cleaned[:32]


def _safe_diskpart_fs(fs: str) -> str:
    """Restrict filesystem passed to diskpart format commands to an explicit allowlist."""
    norm = str(fs or "exFAT").strip().upper()
    if norm in ("FAT", "FAT32", "VFAT"):
        return "fat32"
    if norm == "NTFS":
        return "ntfs"
    return "exfat"


def _pick_free_drive_letter(preferred: str = "B") -> Optional[str]:
    """Return an unused Windows drive letter (preferring *preferred*, skipping A/B/C fallbacks safely)."""
    used = set()
    if IS_WINDOWS:
        try:
            import ctypes
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if mask & (1 << i):
                    used.add(chr(ord("A") + i))
        except Exception:
            ignored()
    candidates = [preferred.upper()] + [ch for ch in "ZYXWVUTSRQPONMLKJIHGFEDB" if ch != preferred.upper()]
    for ch in candidates:
        if ch.isalpha() and ch not in used and f"{ch}:" not in _BUSY_LETTERS:
            return ch
    return None


def _safe_zip_extract(zip_path: Path, dest_dir: Path, *, max_uncompressed_bytes: int = 512 * 1024 * 1024) -> None:
    """Validate ZIP integrity, member paths, symlinks, ADS, and total uncompressed size before extracting."""
    import stat as _stat
    if not zipfile.is_zipfile(zip_path):
        raise RuntimeError(f"Not a valid ZIP archive: {zip_path.name}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = dest_dir.resolve()
    total_size = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"Corrupt entry in archive {zip_path.name}: {bad!r}")
        members = []
        for info in zf.infolist():
            name = info.filename
            if not name or "\x00" in name:
                raise RuntimeError(f"Invalid archive member name: {name!r}")
            if "\\" in name or name.startswith("/") or ":" in name:
                raise RuntimeError(f"Unsafe path in archive {zip_path.name}: {name!r}")
            parts = [p for p in name.replace("\\", "/").split("/") if p]
            if any(p == ".." for p in parts):
                raise RuntimeError(f"Path traversal in archive {zip_path.name}: {name!r}")
            mode = (info.external_attr >> 16) & 0o170000
            if _stat.S_ISLNK(mode):
                raise RuntimeError(f"Unsafe symlink in archive {zip_path.name}: {name!r}")
            if not info.is_dir():
                total_size += max(0, int(info.file_size))
                if total_size > max_uncompressed_bytes:
                    raise RuntimeError(f"Archive {zip_path.name} exceeds uncompressed safety limit ({max_uncompressed_bytes} bytes)")
            target = (dest_dir / name).resolve()
            try:
                target.relative_to(root_resolved)
            except ValueError as exc:
                raise RuntimeError(f"Archive entry escapes target directory: {name!r}") from exc
            members.append(info)
        zf.extractall(dest_dir, members=members)


class _SafeHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that downgrade HTTPS to HTTP or switch to non-HTTP(S) schemes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_scheme = (urlsplit(req.full_url).scheme or "").lower()
        new_scheme = (urlsplit(newurl).scheme or "").lower()
        if new_scheme not in ("http", "https"):
            raise urllib.error.HTTPError(req.full_url, code, f"Blocked redirect to disallowed scheme: {new_scheme!r}", headers, fp)
        if old_scheme == "https" and new_scheme != "https":
            raise urllib.error.HTTPError(req.full_url, code, "Blocked insecure HTTPS-to-HTTP redirect downgrade", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url_safe(req, timeout: int = 30, context=None):
    # Respect unittest mocks replacing urllib.request.urlopen while enforcing
    # redirect downgrade protection against real stdlib urlopen.
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        return urllib.request.urlopen(req, timeout=timeout, context=context)
    handlers = [_SafeHttpsRedirectHandler()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    opener = urllib.request.build_opener(*handlers)
    return opener.open(req, timeout=timeout)


def _inner_isos(root: Path) -> List[Path]:
    """ISO files inside an extracted archive, largest first - many Windows builds
    (X-Lite, Tiny11, ...) are shipped as a .7z / .zip / .rar holding the ISO."""
    try:
        isos = [p for p in root.rglob("*") if p.suffix.lower() == ".iso" and p.is_file()]
    except OSError:
        return []
    return sorted(isos, key=lambda p: p.stat().st_size, reverse=True)


def run_vhd_install(body: dict, q: queue.Queue):
    """
    Install a Windows-On-VHD distro (Phoenix LiteOS / Windows X-Lite).
    Matches NSIS InstallDistro.nsh VHD path:
      1. Ensure ventoy_vhdboot.img is on the drive
      2. Create .vhdx via diskpart, attach, format NTFS, find drive letter
      3. Extract ISO with 7zG.exe
      4. Apply install.wim/.esd via DISM (preferred) or wimlib-imagex
      5. Copy AutoUnattend.xml to VHD root
      6. Detach VHD, copy .vhdx to drive, update Installed.txt, clean up
    Windows-only - diskpart/DISM require Windows.
    """
    drive_path  = body.get("drive", "")
    iso_name    = body.get("isoName", "")
    iso_source  = body.get("isoPath", "")
    distro_name = body.get("distroName", "")
    vhd_size_mb = int(body.get("vhdSizeMb", 30000))
    category    = "Windows-On-VHD"

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    if not IS_WINDOWS:
        log("VHD install is only supported on Windows.", "error")
        q.put({"type": "done", "rc": 1})
        return

    if not is_elevated():
        log("Administrator privileges are required for VHD install.", "error")
        log("Right-click yumi_py.exe → Run as administrator.", "warn")
        q.put({"type": "done", "rc": 1})
        return

    drive = drive_root(drive_path)
    if not drive:
        log(f"Drive path not found: {drive_path}", "error")
        q.put({"type": "done", "rc": 1})
        return

    if not _guard_volume(body, drive, q):
        q.put({"type": "done", "rc": 1})
        return

    if not iso_source or not Path(iso_source).is_file():
        log(f"ISO not found: {iso_source}", "error")
        q.put({"type": "done", "rc": 1})
        return

    TOOLS        = BASE_DIR / "YUMI4Windows" / "tools"
    seven_zip    = TOOLS / "7zG.exe"
    wimlib       = TOOLS / "wimlib" / "wimlib-imagex.exe"
    unattend_src = BASE_DIR / "YUMI4Windows" / "AutoUnattend.xml"
    vhdboot_url  = "https://github.com/ventoy/vhdiso/releases/latest/download/ventoy_vhdboot.zip"

    iso_stem   = Path(iso_name).stem
    vhdx_name  = f"{iso_stem}.vhdx"
    dest_dir   = yumi_root(drive) / category
    dest_vhdx  = dest_dir / vhdx_name
    ventoy_dir = drive / "ventoy"
    vhdboot    = ventoy_dir / "ventoy_vhdboot.img"

    if dest_vhdx.exists() and not body.get("forceReplace"):
        log(f"{category}\\{vhdx_name} is already on the drive. Remove it first!", "error")
        q.put({"type": "done", "rc": 1})
        return

    tmp_dir  = Path(tempfile.mkdtemp(prefix="yumi-vhd-"))
    vhdx_tmp = tmp_dir / vhdx_name
    diskpart_create = tmp_dir / "create_vhd.txt"
    diskpart_detach = tmp_dir / "detach_vhd.txt"
    vhd_label = _safe_diskpart_label(body.get("vhdLabel") or "Win11", "NTFS")
    vhd_letter_pref = _pick_free_drive_letter("B")
    if not vhd_letter_pref:
        log("No free Windows drive letter available to attach VHDX.", "error")
        q.put({"type": "done", "rc": 1})
        return
    vhd_busy_tag = f"{vhd_letter_pref}:"
    vhdx_copying: Optional[Path] = None   # the .copying file while the VHDX goes to the drive
    tracker = JobTracker(
        "vhd_install",
        q,
        target=f"{iso_name} -> {dest_vhdx}",
        cancel_event=body.get("cancel_event"),
    )
    tracker.transition(JobPhase.VALIDATING, "Preparing Windows-on-VHD workspace")

    def detach_vhd():
        """Best-effort VHD detach - called on both success and failure paths."""
        try:
            _run(["diskpart", "/S", str(diskpart_detach)], capture_output=True, timeout=60)
        except Exception:
            ignored()
        _BUSY_LETTERS.discard(vhd_busy_tag)

    try:
        # ── Step 1: ventoy_vhdboot.img ────────────────────────────────────────
        if not vhdboot.exists():
            log("Downloading ventoy_vhdboot.zip ...")
            ventoy_dir.mkdir(parents=True, exist_ok=True)
            zip_tmp = tmp_dir / "ventoy_vhdboot.zip"
            expected_vhdboot_sha = str(body.get("vhdboot_sha256") or os.environ.get("YUMI_VHDBOOT_SHA256") or "").strip()
            try:
                download_to_file(
                    vhdboot_url,
                    zip_tmp,
                    q,
                    label="ventoy_vhdboot.zip",
                    cancel_event=body.get("cancel_event"),
                    max_bytes=64 * 1024 * 1024,
                    expected_sha256=expected_vhdboot_sha or None,
                )
            except DownloadCancelled:
                tracker.transition(JobPhase.CANCELLED, "ventoy_vhdboot download cancelled")
                q.put({"type": "done", "rc": 2})
                return
            except DownloadError as exc:
                log(f"ventoy_vhdboot.zip download failed: {exc}", "error")
                tracker.transition(JobPhase.FAILED, str(exc))
                q.put({"type": "done", "rc": 1})
                return
            log("Validating and extracting ventoy_vhdboot.zip ...")
            _safe_zip_extract(zip_tmp, tmp_dir / "vhdboot", max_uncompressed_bytes=128 * 1024 * 1024)
            # Path inside zip: ventoy_vhdboot/Win10Based/ventoy_vhdboot.img
            img_src = (tmp_dir / "vhdboot" / "ventoy_vhdboot"
                       / "Win10Based" / "ventoy_vhdboot.img")
            if not img_src.exists():
                found = list((tmp_dir / "vhdboot").rglob("ventoy_vhdboot.img"))
                if not found:
                    log("ventoy_vhdboot.img not found in downloaded zip.", "error")
                    tracker.transition(JobPhase.FAILED, "ventoy_vhdboot.img missing")
                    q.put({"type": "done", "rc": 1})
                    return
                img_src = found[0]
            shutil.copy2(img_src, vhdboot)
            log(f"ventoy_vhdboot.img installed to {vhdboot}", "success")
        else:
            log("ventoy_vhdboot.img already present.")

        # ── Step 2: Write diskpart scripts ────────────────────────────────────
        diskpart_create.write_text(
            f'create vdisk file="{vhdx_tmp}" type=expandable maximum={vhd_size_mb}\n'
            f'select vdisk file="{vhdx_tmp}"\n'
            f'attach vdisk\n'
            f'create par pri\n'
            f'assign letter={vhd_letter_pref}\n'
            f'format fs=ntfs quick label="{vhd_label}"\n'
            f'active\n'
            f'exit\n',
            encoding="utf-8",
        )
        diskpart_detach.write_text(
            f'select vdisk file="{vhdx_tmp}"\n'
            f'detach vdisk\n'
            f'exit\n',
            encoding="utf-8",
        )

        # ── Step 3: Create and attach VHDX ────────────────────────────────────
        log(f"Creating {vhd_size_mb} MB VHDX (letter {vhd_letter_pref}:) ...")
        _BUSY_LETTERS.add(vhd_busy_tag)
        tracker.transition(JobPhase.EXECUTING, f"Creating VHDX on {vhd_letter_pref}:")
        r = _run(["diskpart", "/S", str(diskpart_create)],
                 capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            log(f"diskpart create failed:\n{r.stdout}\n{r.stderr}", "error")
            tracker.transition(JobPhase.FAILED, "diskpart create failed")
            q.put({"type": "done", "rc": 1})
            return
        log("VHDX created and attached.", "success")

        # ── Step 4: Confirm assigned VHD drive letter ─────────────────────────
        vhd_letter = vhd_letter_pref
        if not Path(f"{vhd_letter}:\\").exists():
            log(f"Expected VHD drive letter {vhd_letter}:\\ was not mounted after diskpart attach.", "error")
            detach_vhd()
            tracker.transition(JobPhase.FAILED, f"VHD letter {vhd_letter}: missing")
            q.put({"type": "done", "rc": 1})
            return
        vhd_drive = Path(f"{vhd_letter}:\\")
        log(f"VHD attached as {vhd_letter}:\\", "success")

        # ── Step 5: Extract ISO ───────────────────────────────────────────────
        extract_dir = tmp_dir / "iso_contents"
        extract_dir.mkdir()
        if not seven_zip.exists():
            log(f"7zG.exe not found at {seven_zip} - cannot extract ISO.", "error")
            detach_vhd()
            q.put({"type": "done", "rc": 1})
            return

        log(f"Extracting {iso_name} ...")
        r3 = _popen(
            [str(seven_zip), "x", str(iso_source), f"-o{extract_dir}", "-y"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        for line in r3.stdout:
            line = line.rstrip()
            if line:
                log(line)
        r3.wait()
        if r3.returncode not in (0, 1):  # 7z returns 1 for warnings, 0 for ok
            log(f"7z extraction failed (exit {r3.returncode}).", "error")
            detach_vhd()
            q.put({"type": "done", "rc": 1})
            return
        log("ISO extracted.", "success")

        # Copy AutoUnattend.xml into extracted ISO dir
        if unattend_src.exists():
            shutil.copy2(unattend_src, extract_dir / "unattend.xml")
            log("Copied AutoUnattend.xml to ISO dir.")

        # ── Step 6: Apply install.wim / install.esd / install.swm ─────────────
        img_file = _find_install_image(extract_dir)
        if img_file is None:
            # An archive holding the ISO (common for custom Windows builds): open it too.
            inner = _inner_isos(extract_dir)
            if inner:
                inner_iso = inner[0]
                inner_dir = extract_dir / "_inner_iso"
                inner_dir.mkdir(exist_ok=True)
                log(f"{iso_name} holds {inner_iso.name} - extracting that ISO too ...")
                r4 = _popen(
                    [str(seven_zip), "x", str(inner_iso), f"-o{inner_dir}", "-y"],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                )
                for line in r4.stdout:
                    line = line.rstrip()
                    if line:
                        log(line)
                r4.wait()
                if r4.returncode not in (0, 1):
                    log(f"7z extraction of {inner_iso.name} failed (exit {r4.returncode}).",
                        "error")
                    detach_vhd()
                    q.put({"type": "done", "rc": 1})
                    return
                try:
                    inner_iso.unlink()            # free the space before applying
                except OSError:
                    ignored()
                img_file = _find_install_image(inner_dir)
        if img_file is None:
            try:
                top = sorted(p.name for p in extract_dir.iterdir())[:12]
            except OSError:
                top = []
            log(f"No Windows image (install.wim, install.esd or install.swm) found in "
                f"{iso_name}. This doesn't look like a Windows install ISO, or an archive "
                f"holding one." + (f" It contains: {', '.join(top)}" if top else ""), "error")
            detach_vhd()
            q.put({"type": "done", "rc": 1})
            return
        log(f"Found {img_file.relative_to(extract_dir)}.")
        # A split image (install.swm, install2.swm, ...) needs all its parts named.
        swm_pattern = (str(img_file.parent / (img_file.stem + "*.swm"))
                       if img_file.suffix.lower() == ".swm" else "")

        dism = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "Dism.exe"

        if dism.exists():
            # Query image info - show available indexes
            log(f"Querying {img_file.name} ...")
            ri = _run([str(dism), "/Get-ImageInfo", f"/imagefile:{img_file}"],
                      capture_output=True, text=True, timeout=60)
            for line in ri.stdout.splitlines():
                if any(k in line for k in ("Index", "Name", "Description", "Size")):
                    log(f"  {line.strip()}")

            log(f"Applying {img_file.name} index 1 to {vhd_letter}:\\ via DISM ...")
            log("This may take several minutes ...")
            rw = _popen(
                [str(dism), "/Apply-Image",
                 f"/ImageFile:{img_file}", "/index:1",
                 f"/ApplyDir:{vhd_letter}:\\"]
                + ([f"/SWMFile:{swm_pattern}"] if swm_pattern else []),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            for line in rw.stdout:
                line = line.rstrip()
                if line:
                    log(line)
                    if line.strip().endswith("%"):
                        try:
                            pct = int(line.strip().rstrip("%").split()[-1])
                            q.put({"type": "progress", "pct": pct,
                                   "label": f"Applying image ... {pct}%"})
                        except ValueError:
                            pass
            rw.wait()
            if rw.returncode != 0:
                log(f"DISM apply failed (exit {rw.returncode}).", "error")
                detach_vhd()
                q.put({"type": "done", "rc": 1})
                return

        elif wimlib.exists():
            log(f"DISM not found - using wimlib to apply {img_file.name} ...")
            rw = _popen(
                [str(wimlib), "apply", str(img_file), "1", f"{vhd_letter}:\\"]
                + ([f"--ref={swm_pattern}"] if swm_pattern else []),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            for line in rw.stdout:
                line = line.rstrip()
                if line:
                    log(line)
            rw.wait()
            if rw.returncode != 0:
                log(f"wimlib apply failed (exit {rw.returncode}).", "error")
                detach_vhd()
                q.put({"type": "done", "rc": 1})
                return
        else:
            log("Neither DISM (System32\\Dism.exe) nor wimlib-imagex.exe found.", "error")
            detach_vhd()
            tracker.transition(JobPhase.FAILED, "Neither DISM nor wimlib-imagex found")
            q.put({"type": "done", "rc": 1})
            return

        log("Image applied successfully.", "success")

        # ── Step 7: Copy AutoUnattend.xml to VHD root ─────────────────────────
        if unattend_src.exists():
            try:
                shutil.copy2(unattend_src, vhd_drive / "unattend.xml")
                log("Copied AutoUnattend.xml to VHD root.")
            except Exception as e:
                log(f"AutoUnattend.xml copy to VHD root failed: {e}", "warn")

        # ── Step 8: Detach VHD ────────────────────────────────────────────────
        log("Detaching VHD ...")
        detach_vhd()
        log("VHD detached.", "success")

        # ── Step 9: Copy .vhdx to USB drive ──────────────────────────────────
        # Building the VHD takes a while - re-check the drive before copying.
        why = check_volume(body.get("volumeId"), drive,
                           tail="The VHD was built but not copied to it - refresh the drive "
                                "list and try again.")
        if why:
            raise RuntimeError(why)
        dest_dir.mkdir(parents=True, exist_ok=True)
        vhdx_size = vhdx_tmp.stat().st_size
        fat32_err = _fat32_file_limit_error(dest_dir, vhdx_size, label=vhdx_name)
        if fat32_err:
            raise RuntimeError(fat32_err)
        _old_vhdx = dest_vhdx.stat().st_size if dest_vhdx.exists() else 0
        space_err = _not_enough_space(dest_dir, vhdx_size + 16 * 1024 * 1024, _old_vhdx)
        if space_err:
            raise RuntimeError(space_err)
        log(f"Copying {vhdx_name} to USB drive ...")
        chunk     = 4 * 1024 * 1024
        copied    = 0
        # Copied as <name>.vhdx.copying and renamed once complete (see run_install).
        vhdx_copying = dest_vhdx.with_name(dest_vhdx.name + COPY_TMP_SUFFIX)
        with open(vhdx_tmp, "rb") as src, open(vhdx_copying, "wb") as dst:
            flusher = ChunkedFlusher(dst)
            while True:
                buf = src.read(chunk)
                if not buf:
                    break
                dst.write(buf)
                flusher.wrote(len(buf))
                copied += len(buf)
                if vhdx_size > 0:
                    pct = int(copied / vhdx_size * 100)
                    q.put({"type": "progress", "pct": pct,
                           "label": f"Copying VHDX ... "
                                    f"{copied // (1024*1024)}/{vhdx_size // (1024*1024)} MB"})
            flusher.flush()
        if dest_vhdx.exists():                # forceReplace
            dest_vhdx.unlink()
        vhdx_copying.replace(dest_vhdx)
        vhdx_copying = None
        log(f"Copied {vhdx_name} → {dest_vhdx}", "success")

        # ── Step 10: Update Installed.txt (rewritten from the drive) ───────────
        record_installed_distro(drive, "Windows-On-VHD", vhdx_name, distro_name)
        sync_installed_txt(drive, log)

    except Exception as e:
        log(f"VHD install error: {e}", "error")
        if vhdx_copying is not None:
            try:
                vhdx_copying.unlink()
            except OSError:
                ignored()
        detach_vhd()
        tracker.transition(JobPhase.FAILED, str(e))
        q.put({"type": "done", "rc": 1})
        return
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    log("Done.", "success")
    tracker.transition(JobPhase.COMPLETED, "VHD install completed")
    q.put({"type": "done", "rc": 0})


def run_install(body: dict, q: queue.Queue):
    drive_path   = body.get("drive", "")
    iso_name     = body.get("isoName", "")
    category     = body.get("category", "Linux-ISOs")
    distro_name  = body.get("distroName", "")
    persist_mb   = int(body.get("persistMb", 0))
    iso_source   = body.get("isoPath", "")
    dry_run      = bool(body.get("dry_run", False))
    verify       = bool(body.get("verify", True))
    cancel_event = body.get("cancel_event")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    tracker = JobTracker(
        "install_iso",
        q,
        target=f"{drive_path}:{category}/{iso_name}",
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def _fail(msg: str, typ: str = "error") -> None:
        log(msg, typ)
        log(recovery_guidance("install_iso", "failed", details=msg), "warn")
        if tracker.state not in (JobPhase.COMPLETED, JobPhase.FAILED, JobPhase.CANCELLED):
            tracker.transition(JobPhase.FAILED, msg)
        q.put({"type": "done", "rc": 1})

    try:
        tracker.transition(JobPhase.VALIDATING, "Validating target drive and source ISO")
        tracker.checkpoint()

        drive = drive_root(drive_path)
        if not drive:
            return _fail(f"Drive path not found or not mounted: {drive_path}")

        if not _guard_volume(body, drive, q):
            return _fail("Volume identity guard refused target.", "warn")

        dest_dir = yumi_root(drive) / category
        if not _ensure_drive_writable(dest_dir, drive, q):
            return _fail("Destination drive is not writable.")
        dest_iso = dest_dir / iso_name

        if dest_iso.exists() and not body.get("forceReplace"):
            return _fail(f"{category}\\{iso_name} is already on the drive. Remove it first!")

        if not iso_source or not Path(iso_source).is_file():
            return _fail(f"ISO source not found at: {iso_source}")

        try:
            src_size = Path(iso_source).stat().st_size
            _need = src_size + max(0, persist_mb) * 1024 * 1024 + 16 * 1024 * 1024
            _old  = dest_iso.stat().st_size if dest_iso.exists() else 0
            free_avail = shutil.disk_usage(str(dest_dir)).free + _old
        except OSError:
            src_size, _need, _old, free_avail = 0, 0, 0, 0

        cap_ok, cap_msg = validate_device_capacity(
            src_size,
            free_avail,
            reserve_bytes=max(0, persist_mb) * 1024 * 1024 + 16 * 1024 * 1024,
            operation=f"ISO install ({iso_name})",
        )
        if not cap_ok and free_avail:
            return _fail(cap_msg)

        fat32_err = _fat32_file_limit_error(dest_dir, src_size, label=iso_name, persist_mb=persist_mb)
        if fat32_err:
            return _fail(fat32_err)
        space_err = _not_enough_space(dest_dir, _need, _old)
        if space_err:
            return _fail(space_err)

        if dry_run:
            plan = [
                f"Verify source ISO: {iso_source} ({src_size} bytes)",
                f"Copy via staging file: {dest_dir / (iso_name + COPY_TMP_SUFFIX)}",
                f"Atomically promote to: {dest_iso}",
                f"Update Installed.txt and persistence ({persist_mb} MB)",
            ]
            q.put({"type": "dry_run", "operation": "install_iso", "recoverable": True, "plan": plan})
            for step_line in plan:
                log(f"[DRY RUN] {step_line}")
            log(recovery_guidance("install_iso", "dry_run"))
            tracker.transition(JobPhase.COMPLETED, "Dry-run validated")
            q.put({"type": "done", "rc": 0})
            return

        tracker.transition(JobPhase.PREPARING, "Preparing temporary staging path")
        tracker.checkpoint()
        log(f"Copying {iso_name} to {dest_dir} ...")
        tmp_copy = tracker.register_temp(dest_dir / (iso_name + COPY_TMP_SUFFIX))
        copied = 0
        src_hasher = hashlib.sha256()

        tracker.transition(JobPhase.EXECUTING, f"Streaming {iso_name}")
        try:
            chunk = 4 * 1024 * 1024
            meter = _TransferRate()
            with open(iso_source, "rb") as src, open(tmp_copy, "wb") as dst:
                flusher = ChunkedFlusher(dst)
                while True:
                    tracker.checkpoint()
                    buf = src.read(chunk)
                    if not buf:
                        break
                    src_hasher.update(buf)
                    dst.write(buf)
                    flusher.wrote(len(buf))
                    copied += len(buf)
                    if src_size > 0:
                        pct  = int(copied / src_size * 100)
                        rate = meter.update(copied)
                        q.put({"type": "progress", "pct": pct,
                               "label": _transfer_label("Copying ISO", copied, src_size, rate)})
                flusher.flush()
            tracker.source_sha256 = src_hasher.hexdigest()
            try:
                shutil.copystat(iso_source, tmp_copy)
            except OSError:
                ignored()
            if dest_iso.exists():
                dest_iso.unlink()
            tmp_copy.replace(dest_iso)
            log(f"Copied {iso_name} -> {dest_iso}", "success")
        except JobCancelled:
            tracker.cleanup_temps()
            log(f"Copy of {iso_name} cancelled - partial file removed.", "warn")
            tracker.transition(JobPhase.CANCELLED, "Cancelled by user during copy")
            q.put({"type": "done", "rc": 2})
            return
        except Exception as e:
            tracker.cleanup_temps()
            if (getattr(e, "errno", None) == errno.ENOSPC and _is_fat32_fs(dest_dir)
                    and (src_size > FAT32_MAX_FILE_BYTES or copied + chunk > FAT32_MAX_FILE_BYTES)):
                msg = (_fat32_file_limit_error(dest_dir, max(src_size, copied), label=iso_name)
                       or f"{iso_name} hit FAT32's 4 GB single-file limit.")
                return _fail(f"Copy failed: {msg} The partial file was removed.")
            return _fail(f"Copy failed: {e} - the partial file was removed.")

        if verify:
            tracker.transition(JobPhase.VERIFYING, f"Verifying written bytes of {iso_name}")
            ok_v, _s_sha, d_sha, v_msg = independent_verify_file(
                Path(iso_source),
                dest_iso,
                expected_sha256=tracker.source_sha256,
                cancel_event=cancel_event,
            )
            tracker.verified_sha256 = d_sha
            if not ok_v:
                if cancel_event is not None and cancel_event.is_set():
                    tracker.transition(JobPhase.CANCELLED, "Verification cancelled")
                    q.put({"type": "done", "rc": 2})
                    return
                return _fail(v_msg)
            log(f"Independent read-back check passed ({v_msg}).", "success")

        with _ENTRY_LOCK:
            _finalize_install_entry(drive, dest_dir, category, iso_name, distro_name, persist_mb, q,
                                    expected_vol=body.get("volumeId"))
        tracker.transition(JobPhase.COMPLETED, f"Installed {iso_name}")
    except JobCancelled:
        tracker.cleanup_temps()
        tracker.transition(JobPhase.CANCELLED, "Cancelled at checkpoint")
        q.put({"type": "done", "rc": 2})


# Downloads from the queue run concurrently with each other and with installs; they all end by
# editing the same Installed.txt / ventoy.json / persistence files on the drive. One at a time.
_ENTRY_LOCK = threading.Lock()


def _finalize_install_entry(drive: Path, dest_dir: Path, category: str, iso_name: str,
                             distro_name: str, persist_mb: int, q: queue.Queue,
                             expected_vol: Optional[dict] = None):
    """
    Shared tail end of "get an ISO onto the drive": record it in
    Installed.txt, then create persistence + update ventoy.json if
    requested. Used by both run_install (Browse-for-ISO flow, source is a
    local file that just got copied) and run_download_iso (source is a
    freshly-downloaded file) so the two flows can't drift apart.
    """
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    # The copy/download can take minutes - re-check the drive before touching
    # Installed.txt, persistence or ventoy.json.
    why = check_volume(expected_vol, drive,
                       tail=f"{iso_name} was not added to Installed.txt and no persistence "
                            "or ventoy.json change was made. Refresh the drive list and check "
                            "both drives.")
    if why:
        log(why, "error")
        q.put({"type": "done", "rc": 1})
        return

    record_installed_distro(drive, category, iso_name, distro_name)
    sync_installed_txt(drive, log)

    if persist_mb > 0:
        label        = casper_label(distro_name, iso_name)
        backend      = backend_filename(iso_name, label)
        persist_path = dest_dir / backend

        try:
            if IS_WINDOWS:
                TOOLS      = BASE_DIR / "YUMI4Windows" / "tools"
                mke2fs_exe = TOOLS / "mke2fs.exe"
                # Fallback: when running as a compiled .exe, also check next to
                # the executable itself (useful if mke2fs.exe is shipped alongside
                # yumi_py.exe rather than embedded in the Nuitka data dir).
                if not mke2fs_exe.exists():
                    _exe_dir   = Path(sys.executable).resolve().parent
                    _fallbacks = [
                        _exe_dir / "YUMI4Windows" / "tools" / "mke2fs.exe",
                        _exe_dir / "mke2fs.exe",
                    ]
                    for _fb in _fallbacks:
                        if _fb.exists():
                            mke2fs_exe = _fb
                            TOOLS      = _fb.parent
                            break

                if label == "persistence":
                    # ── Debian-style: extract pre-made ext4 image from zip ────
                    # Matches NSIS CasperScript: pick the smallest zip that fits
                    # the requested size, extract persistence.persistence, rename.
                    if persist_mb <= 8192:
                        zip_name  = "8gpersistence.zip"
                        zip_label = "8 GB"
                    elif persist_mb <= 16384:
                        zip_name  = "16gpersistence.zip"
                        zip_label = "16 GB"
                    else:
                        zip_name  = "32gpersistence.zip"
                        zip_label = "32 GB"

                    zip_path = TOOLS / zip_name
                    if not zip_path.exists():
                        log(f"{zip_name} not found at {zip_path} - cannot create persistence.",
                            "error")
                        raise FileNotFoundError(zip_path)

                    log(f"Extracting {zip_label} persistence image ({zip_name}) ...")
                    q.put({"type": "progress", "pct": 0,
                           "label": f"Extracting {zip_label} persistence image ..."})
                    with zipfile.ZipFile(zip_path) as zf:
                        # The zip contains a single file: persistence.persistence
                        inner = zf.namelist()[0]
                        total_bytes = zf.getinfo(inner).file_size
                        extracted   = 0
                        chunk       = 4 * 1024 * 1024
                        with zf.open(inner) as src, open(persist_path, "wb") as dst:
                            while True:
                                buf = src.read(chunk)
                                if not buf:
                                    break
                                dst.write(buf)
                                extracted += len(buf)
                                if total_bytes > 0:
                                    pct = int(extracted / total_bytes * 100)
                                    done_mb  = extracted  // (1024 * 1024)
                                    total_mb = total_bytes // (1024 * 1024)
                                    q.put({"type": "progress", "pct": pct,
                                           "label": f"Extracting persistence ... {done_mb}/{total_mb} MB"})

                    log(f"Persistence image extracted: {persist_path}", "success")

                else:
                    # ── casper-rw / writable / MX-Persist / vtoycow ──────────
                    # Create zero-filled file then format with mke2fs.exe
                    abs_path = str(persist_path.resolve())
                    log(f"Creating {persist_mb} MB persistence file ...")
                    try:
                        create_zero_filled_file(persist_path, persist_mb, q)
                        log(f"Raw file created: {abs_path}", "success")
                    except Exception as fe:
                        log(f"Persistence file creation failed: {fe}", "error")
                        raise

                    if mke2fs_exe.exists():
                        log(f"Formatting as ext4 with label {label!r} ...")
                        mk_proc = _popen(
                            [str(mke2fs_exe), "-t", "ext4", "-F", "-L", label, abs_path],
                            cwd=str(TOOLS),
                            stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1,
                        )
                        mk_proc.stdin.write("\n")
                        mk_proc.stdin.close()
                        for line in mk_proc.stdout:
                            line = line.rstrip()
                            if line:
                                log(line)
                        mk_proc.wait()
                        if mk_proc.returncode == 0:
                            log(f"Formatted {abs_path}", "success")
                        else:
                            log(f"mke2fs exited {mk_proc.returncode}", "warn")
                    else:
                        log(f"mke2fs.exe not found - file created but not formatted as ext4. "
                            f"Expected at: {TOOLS / 'mke2fs.exe'}", "warn")

            else:  # Linux
                script = f"""\
set -uo pipefail
echo "Creating {persist_mb} MiB persistence ({label}) ..."
dd if=/dev/zero of={json.dumps(str(persist_path))} bs=1M count={persist_mb} status=progress 2>&1
mke2fs -t ext4 -F -L {json.dumps(label)} {json.dumps(str(persist_path))} 2>&1
"""
                if label == "persistence":
                    script += f"""\
PTMP=$(mktemp -d)
mount -o loop {json.dumps(str(persist_path))} "$PTMP"
echo "/ union" > "$PTMP/persistence.conf"
umount "$PTMP"; rmdir "$PTMP"
"""
                script += 'echo "Persistence ready."\n'
                progress_cb = _make_persistence_progress_callback(
                    q, persist_mb * 1024 * 1024, label_prefix="Creating persistence file")
                rc = sudo_script(script, q, line_callback=progress_cb)
                if rc != 0:
                    log(f"Persistence script exited {rc}", "warn")

            # Update ventoy.json
            try:
                vjp  = ventoy_json_path(drive)
                data = None
                if vjp.exists():
                    raw = vjp.read_text(encoding="utf-8", errors="replace").strip()
                    if raw:
                        try:
                            data = json.loads(raw)
                        except json.JSONDecodeError:
                            log("ventoy.json is malformed - resetting to defaults.", "warn")
                if data is None:
                    data = {"persistence": [{"": ""}, {}]}
                pers    = data.setdefault("persistence", [{"": ""}, {}])
                image   = f"/YUMI/{category}/{iso_name}"
                bk_path = f"/YUMI/{category}/{backend}"
                pers    = [p for p in pers if not (
                    isinstance(p, dict) and p.get("image") == image)]
                pers.append({"image": image, "backend": bk_path})
                data["persistence"] = pers
                vjp.parent.mkdir(parents=True, exist_ok=True)
                vjp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                log("Updated ventoy.json", "success")
            except Exception as e:
                log(f"ventoy.json update failed: {e}", "warn")

        except Exception as e:
            log(f"Persistence error: {e}", "warn")

    log("Done.", "success")
    q.put({"type": "done", "rc": 0})


def _extract_boot_image_from_zip(zip_path: Path, dest_dir: Path, force_replace: bool = False) -> Optional[Path]:
    """If ``zip_path`` contains a bootable ``.iso`` or ``.img``, extract the
    largest one safely into ``dest_dir`` and return its path (or ``None`` if
    the archive has no bootable image)."""
    if not zipfile.is_zipfile(zip_path):
        return None
    with zipfile.ZipFile(zip_path, "r") as zf:
        candidates = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue  # skip symlinks
            parts = Path(info.filename).parts
            if not parts or Path(info.filename).is_absolute() or ".." in parts:
                raise RuntimeError(f"Unsafe archive entry path: {info.filename}")
            leaf = Path(info.filename).name
            if leaf.lower().endswith((".iso", ".img")):
                candidates.append((info.file_size, info, leaf))
        if not candidates:
            return None
        _, best_info, out_name = max(candidates, key=lambda item: item[0])
        out_path = dest_dir / out_name
        if out_path.exists() and not force_replace:
            raise RuntimeError(f"{out_name} already exists on the drive. Remove it first!")
        tmp_out = out_path.with_name(out_path.name + ".part")
        try:
            with zf.open(best_info, "r") as src, open(tmp_out, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            tmp_out.replace(out_path)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
        return out_path


def run_download_iso(body: dict, q: queue.Queue):
    """
    Resolve a distro's configured source (plus any fallback mirrors), validate
    response headers/content (rejecting HTML masquerades and undersized stubs),
    optionally verify SHA-256 checksums, stream straight onto the drive's .part
    file with HTTP Range resume, and run _finalize_install_entry.
    """
    drive_path   = body.get("drive", "")
    category     = body.get("category", "Linux-ISOs")
    distro_name  = body.get("distroName", "")
    persist_mb   = int(body.get("persistMb", 0))
    source_entry = body.get("sourceEntry", {})
    dry_run      = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    tracker = JobTracker(
        "download_iso",
        q,
        target=f"{drive_path}:{category}/{distro_name}",
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def _fail(msg: str) -> None:
        log(msg, "error")
        log(recovery_guidance("download_iso", "failed", details=msg), "warn")
        if tracker.state not in (JobPhase.COMPLETED, JobPhase.FAILED, JobPhase.CANCELLED):
            tracker.transition(JobPhase.FAILED, msg)
        q.put({"type": "done", "rc": 1})

    try:
        tracker.transition(JobPhase.VALIDATING, f"Validating drive and resolving mirrors for {distro_name}")
        tracker.checkpoint()

        drive = drive_root(drive_path)
        if not drive:
            return _fail(f"Drive path not found or not mounted: {drive_path}")

        if not _guard_volume(body, drive, q):
            return _fail("Volume identity guard refused target.")

        dest_dir = yumi_root(drive) / category
        if not _ensure_drive_writable(dest_dir, drive, q):
            return _fail("Destination drive is not writable.")

        log(f"Looking up current download and mirrors for {distro_name} ...")
        try:
            resolve_cands_fn = getattr(iso_resolver, "resolve_candidates", None)
            if callable(resolve_cands_fn):
                candidates = resolve_cands_fn(source_entry)
            else:
                direct = iso_resolver.resolve(source_entry)
                candidates = [{"url": direct, "method": source_entry.get("type", ""), "source_host": urlsplit(direct).hostname or "", "mirror_index": 0, "sha256": source_entry.get("sha256", ""), "min_bytes": int(source_entry.get("min_bytes") or 0)}]
        except iso_resolver.ResolveError as e:
            log(f"Couldn't find a working download for {distro_name}: {e}", "error")
            log("Try 'Browse for ISO...' instead, or use the distro's homepage link.", "warn")
            tracker.transition(JobPhase.FAILED, str(e))
            q.put({"type": "done", "rc": 1})
            return
        except Exception as e:
            return _fail(f"Unexpected error resolving download: {e}")

        primary_url = candidates[0]["url"]
        iso_name = filename_from_url(primary_url)
        if iso_name:
            log(f"Found {iso_name} (host: {candidates[0].get('source_host') or 'unknown'}).")
        if not iso_name:
            return _fail(f"Couldn't determine a filename from {primary_url}")

        dest_iso = dest_dir / iso_name
        if dest_iso.exists() and not body.get("forceReplace"):
            return _fail(f"{category}\\{iso_name} is already on the drive. Remove it first!")

        try:
            free_bytes = shutil.disk_usage(str(dest_dir)).free
        except Exception:
            free_bytes = None

        if dry_run:
            plan = [
                f"Resolved {len(candidates)} candidate mirror(s); primary={primary_url}",
                f"Destination: {dest_iso}",
                f"Persistence reserve: {persist_mb} MB",
            ]
            q.put({"type": "dry_run", "operation": "download_iso", "recoverable": True, "plan": plan})
            for ln in plan:
                log(f"[DRY RUN] {ln}")
            log(recovery_guidance("download_iso", "dry_run"))
            tracker.transition(JobPhase.COMPLETED, "Dry-run validated")
            q.put({"type": "done", "rc": 0})
            return

        tracker.transition(JobPhase.PREPARING, "Re-verifying volume before download")
        tracker.checkpoint()
        if not _guard_volume(body, drive, q):
            return _fail("Volume identity guard refused target.")

        tmp_iso = dest_iso.with_suffix(dest_iso.suffix + ".part")
        tracker.transition(JobPhase.EXECUTING, f"Downloading {iso_name}")
        last_err: Optional[Exception] = None
        verified_digest = ""

        for idx, meta in enumerate(candidates):
            cand_url = meta["url"]
            cand_name = filename_from_url(cand_url) or iso_name
            host = meta.get("source_host") or (urlsplit(cand_url).hostname or "")
            log(f"Source provenance [mirror {idx + 1}/{len(candidates)}]: {host} ({meta.get('method') or 'direct'}) -> {cand_url}")
            expected_sha = (body.get("expected_sha256") or meta.get("sha256") or "").strip().lower() or None
            default_min = 1024 * 1024 if cand_name.lower().endswith(".iso") else 0
            min_bytes = int(body.get("min_bytes") if body.get("min_bytes") is not None else (meta.get("min_bytes") or default_min))

            try:
                verified_digest = download_to_file(
                    cand_url,
                    tmp_iso,
                    q,
                    label=cand_name,
                    free_bytes=free_bytes,
                    cancel_event=cancel_event,
                    reserve_bytes=max(0, persist_mb) * 1024 * 1024,
                    expected_sha256=expected_sha,
                    min_bytes=min_bytes,
                ) or ""
                iso_name = cand_name
                dest_iso = dest_dir / iso_name
                last_err = None
                break
            except DownloadCancelled:
                log(f"{cand_name} download cancelled - partial file kept, will resume if retried.", "warn")
                body["isoName"] = cand_name
                tracker.transition(JobPhase.CANCELLED, "Download cancelled by user (.part preserved)")
                q.put({"type": "done", "rc": 2})
                return
            except DownloadError as exc:
                last_err = exc
                if idx + 1 < len(candidates):
                    log(f"Mirror {idx + 1} failed ({exc}); trying fallback mirror ...", "warn")
                    continue

        if last_err is not None:
            return _fail(f"Download failed: {last_err}")

        tracker.transition(JobPhase.VERIFYING, f"Verifying downloaded file {iso_name}")
        if verified_digest:
            tracker.verified_sha256 = verified_digest
            log(f"SHA-256 verified for {iso_name}: {verified_digest}", "success")
        tmp_iso.replace(dest_iso)
        log(f"Downloaded {iso_name} -> {dest_iso}", "success")

        if dest_iso.suffix.lower() == ".zip":
            extracted = _extract_boot_image_from_zip(dest_iso, dest_dir, force_replace=bool(body.get("forceReplace")))
            if extracted is not None:
                dest_iso.unlink(missing_ok=True)
                dest_iso = extracted
                iso_name = extracted.name
                log(f"Extracted boot image {iso_name} -> {dest_iso}", "success")

        body["isoName"] = iso_name
        with _ENTRY_LOCK:
            _finalize_install_entry(drive, dest_dir, category, iso_name, distro_name, persist_mb, q,
                                    expected_vol=body.get("volumeId"))
        tracker.transition(JobPhase.COMPLETED, f"Downloaded and installed {iso_name}")
    except JobCancelled:
        tracker.transition(JobPhase.CANCELLED, "Cancelled by user")
        q.put({"type": "done", "rc": 2})
    except Exception as e:
        _fail(f"Download failed: {e}")


def run_download_portableemu(body: dict, q: queue.Queue):
    """
    Windows-only. Downloads PORTABLEEMU_ZIP_URL and installs its
    qemu-windows folder onto the selected drive at
    <drive>\\PortableEMU\\qemu-windows\\ - see _find_qemu_binary(), which is
    where that path gets checked at Test Boot time.

    The zip's exact internal layout isn't assumed (whether it's zipped from
    inside PortableEMU\\, from inside qemu-windows\\, or something else) -
    after extracting, this searches for qemu-system-x86_64.exe and copies
    *its containing folder* onto the drive as PortableEMU\\qemu-windows.
    Same defensive approach as _find_ventoy2disk() uses for the Ventoy zip,
    which also doesn't assume a fixed internal zip layout.
    """
    drive_path = body.get("drive_path", "")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    drive = drive_root(drive_path)
    if not drive:
        log(f"Drive path not found or not mounted: {drive_path}", "error")
        q.put({"type": "done", "rc": 1})
        return

    if not _guard_volume(body, drive, q):
        q.put({"type": "done", "rc": 1})
        return

    try:
        free_bytes = shutil.disk_usage(str(drive)).free
    except Exception:
        free_bytes = None

    tmp_dir = Path(tempfile.mkdtemp(prefix="yumi-portableemu-"))
    tmp_zip = tmp_dir / "PortableEMU-qemu-windows.zip.part"
    try:
        import fetch_qemu

        max_bytes = int(body.get("max_download_bytes") or fetch_qemu.MAX_DOWNLOAD_BYTES)
        allow_unverified = bool(body.get("allow_unverified", False))
        url = str(body.get("url") or PORTABLEEMU_ZIP_URL).strip()
        _u_parsed = urlsplit(url)
        if _u_parsed.scheme.lower() != "https" and not (
            _u_parsed.scheme.lower() == "http" and (_u_parsed.hostname or "").lower() in ("127.0.0.1", "localhost")
        ):
            log(f"PortableEMU download refused: insecure or disallowed URL scheme in {url}", "error")
            q.put({"type": "done", "rc": 1})
            return
        expected_sha = fetch_qemu.resolve_expected_sha256(
            url,
            expected_sha256=body.get("expected_sha256"),
            sha256_url=body.get("sha256_url"),
        )
        if not expected_sha and not (
            allow_unverified or os.environ.get("YUMI_ALLOW_UNVERIFIED_QEMU") == "1"
        ):
            log(
                "PortableEMU download refused: no trusted SHA-256 checksum is configured "
                "(set YUMI_PORTABLEEMU_SHA256 or pass expected_sha256 / allow_unverified=True).",
                "error",
            )
            q.put({"type": "done", "rc": 1})
            return

        log("Downloading PortableEMU (QEMU for Windows) ...")
        try:
            download_to_file(url, tmp_zip, q,
                              label="PortableEMU-qemu-windows.zip",
                              free_bytes=free_bytes,
                              cancel_event=body.get("cancel_event"),
                              max_bytes=max_bytes)
        except DownloadCancelled:
            log("PortableEMU download cancelled.", "warn")
            q.put({"type": "done", "rc": 2})
            return
        except DownloadError as e:
            log(f"Download failed: {e}", "error")
            q.put({"type": "done", "rc": 1})
            return

        actual_sha = fetch_qemu.verify_sha256(
            tmp_zip, expected_sha, allow_unverified=allow_unverified
        )
        if expected_sha:
            log(f"Verified PortableEMU SHA-256: {actual_sha}")
        else:
            log(f"Warning: PortableEMU installed with allow_unverified=True (sha256={actual_sha})", "warn")

        log("Validating and extracting PortableEMU-qemu-windows.zip ...")
        extract_dir = tmp_dir / "extracted"
        fetch_qemu._extract_validated_zip(tmp_zip, extract_dir)

        name = "qemu-system-x86_64.exe"
        matches = list(extract_dir.rglob(name))
        if not matches:
            log(f"{name} not found inside the downloaded zip - it may be "
                "corrupt, or the hosted zip's contents changed. Try again, "
                "or get it manually: https://yumiusb.com/yumi_py", "error")
            q.put({"type": "done", "rc": 1})
            return

        sig_ok, sig_status, sig_signer = fetch_qemu.verify_authenticode_signature(matches[0])
        if not sig_ok:
            log(f"PortableEMU signature verification failed: {sig_status} ({sig_signer})", "error")
            q.put({"type": "done", "rc": 1})
            return

        qemu_windows_src = matches[0].parent
        dest = drive / "PortableEMU" / "qemu-windows"
        why = check_volume(body.get("volumeId"), drive)
        if why:
            log(why, "error")
            q.put({"type": "done", "rc": 1})
            return

        fetch_qemu.atomic_install_dir(qemu_windows_src, dest, required_file=name)
        log(f"QEMU installed atomically to {dest}", "success")
        q.put({"type": "done", "rc": 0})
    except Exception as e:
        log(f"PortableEMU install failed: {e}", "error")
        q.put({"type": "done", "rc": 1})
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class DownloadError(Exception):
    """A download failed in a way where the partial file should NOT be kept
    (e.g. 404 - resuming garbage later would just make things worse)."""


class DownloadCancelled(Exception):
    """The user cancelled a download in progress (see cancel_event on
    download_to_file). Deliberately NOT a DownloadError - callers treat a
    cancellation as neither success nor failure, e.g. it shouldn't get
    logged as an error or count against a distro as "broken"."""


_WINDOWS_ILLEGAL_CHARS = re.compile(r'[<>:"|?*]')


def filename_from_url(url: str) -> str:
    """
    Extract a clean, filesystem-safe filename from a resolved download URL.

    Mirror redirects - SourceForge's in particular - often tack tracking
    query params onto the real filename, e.g.:
      .../bodhi-7.0.0-64.iso?viasf=1&fid=8a58a5ee54383bf4&e=...&st=...
    Taking everything after the last '/' (query string included) produces
    an illegal Windows path - the bare '?' is enough to raise
    "[Errno 22] Invalid argument" the moment you try to open() it, which is
    exactly what was happening. Parse the URL properly and only look at
    the path component; then strip any other characters Windows forbids
    in filenames, just in case a different mirror embeds something else.
    """
    path = urlsplit(url).path
    segments = [s for s in path.rstrip("/").split("/") if s]
    name = segments[-1] if segments else ""
    # SourceForge's un-redirected URL shape is .../files/<real-name>/download -
    # if url resolution ever stops one hop early and lands here instead of
    # the final mirror URL, the real filename is one segment further back.
    if name.lower() == "download" and len(segments) >= 2:
        name = segments[-2]
    name = unquote(name)
    name = _WINDOWS_ILLEGAL_CHARS.sub("_", name)
    return name


def download_to_file(url: str, tmp_path: Path, q: queue.Queue, label: str = "",
                      free_bytes: Optional[int] = None,
                      cancel_event: Optional[threading.Event] = None,
                      reserve_bytes: int = 0,
                      max_bytes: Optional[int] = None,
                      min_bytes: Optional[int] = None,
                      expected_sha256: Optional[str] = None) -> Optional[str]:
    """
    Stream `url` into `tmp_path`, resuming from wherever tmp_path left off
    if it already exists (e.g. app was closed mid-download, or a previous
    attempt failed on a flaky connection). Progress is reported on `q` the
    same way every other job in this app reports it, so this drops straight
    into _poll_job / _poll_drop_item / the new batch-download poller alike.

    `cancel_event`, if given, is checked after every chunk - if set, the
    .part file is left exactly where it is (same as any other interrupted
    download, so a later retry just resumes it) and DownloadCancelled is
    raised, distinct from DownloadError so callers can tell "the user
    stopped this" apart from "this failed".

    On failure: leaves the .part file in place (so a retry can resume)
    UNLESS the server gave a definitive "this isn't coming back" response
    (404/403/410), in which case it's removed and DownloadError is raised
    so the caller knows not to bother retrying automatically.

    A 416 (Range Not Satisfiable) on the resume request means the .part
    file already on disk is at or past the server's actual size for this
    URL - most commonly because a previous run's rename-into-place step
    failed *after* the download itself had already finished (see the
    os.replace() call at each caller, which is what that failure mode used
    to be). Rather than surfacing that as an opaque HTTP error, this
    confirms the .part's size against the Content-Range the server returns
    with the 416 (RFC 7233: "bytes */<complete-length>") and either treats
    it as already-complete, or clears a genuinely stale/mismatched leftover
    so the next attempt starts clean instead of looping on the same 416.
    """
    label = label or tmp_path.name
    resume_from = tmp_path.stat().st_size if tmp_path.exists() else 0

    _ua_for = getattr(iso_resolver, "user_agent_for", None)
    headers = {"User-Agent": _ua_for(url) if _ua_for else
               getattr(iso_resolver, "USER_AGENT", "YUMI-Py-Downloader/1.0 Python-urllib")}
    if resume_from > 0:
        headers["Range"] = f"bytes={resume_from}-"

    req = urllib.request.Request(url, headers=headers)

    try:
        resp = _open_url_safe(req, timeout=30, context=_https_context())
    except urllib.error.HTTPError as e:
        if e.code == 416:
            cr = e.headers.get("Content-Range", "") if e.headers else ""
            total = None
            if "/" in cr:
                try:
                    total = int(cr.rsplit("/", 1)[-1])
                except ValueError:
                    total = None
            if total is not None and resume_from == total:
                q.put({"type": "log", "text": f"{label} was already fully downloaded."})
                if min_bytes and resume_from < min_bytes:
                    tmp_path.unlink(missing_ok=True)
                    raise DownloadError(f"{label}: file size ({resume_from} bytes) is below expected minimum ({min_bytes} bytes).")
                if expected_sha256:
                    actual_416 = compute_file_sha256(tmp_path, cancel_event=cancel_event)
                    if not actual_416 or not hmac.compare_digest(actual_416.lower(), expected_sha256.strip().lower()):
                        tmp_path.unlink(missing_ok=True)
                        raise DownloadError(f"{label}: SHA-256 mismatch on resumed file (expected {expected_sha256}, got {actual_416})")
                    return actual_416
                return compute_file_sha256(tmp_path, cancel_event=cancel_event) if expected_sha256 else None
            # Stale/mismatched leftover (e.g. a different resolved mirror
            # or an older build) - drop it so the caller's retry starts
            # clean instead of hitting the same 416 forever.
            tmp_path.unlink(missing_ok=True)
            raise DownloadError(f"{label}: had a stale partial download on disk - "
                                 f"cleared it, safe to retry now") from e
        if e.code in (404, 403, 410):
            tmp_path.unlink(missing_ok=True)
            raise DownloadError(f"HTTP {e.code} - {label} isn't available at that URL anymore") from e
        raise DownloadError(f"HTTP {e.code} fetching {label}") from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLCertVerificationError):
            raise DownloadError(
                f"{label}: {e.reason} (CA bundle used: {_https_context_diag() or 'unknown'})"
            ) from e
        raise DownloadError(f"{label}: {e.reason}") from e

    with resp:
        content_type = (resp.headers.get("Content-Type") or "") if getattr(resp, "headers", None) else ""
        is_binary_dl = label.lower().endswith((".iso", ".img", ".zip", ".7z", ".rar", ".tar.gz", ".img.xz", ".img.gz", ".img.zst")) or ".iso" in label.lower()
        sniff_fn = getattr(iso_resolver, "looks_like_html_payload", None)
        if is_binary_dl and callable(sniff_fn) and sniff_fn(b"", content_type):
            tmp_path.unlink(missing_ok=True)
            raise DownloadError(
                f"{label}: server returned HTML ({content_type}) instead of the binary image."
            )
        if resume_from > 0 and resp.status == 206:
            # Server honored the Range request. Content-Range looks like
            # "bytes 12345-999999/1000000" - the bit after '/' is the total.
            cr = resp.headers.get("Content-Range", "")
            total_bytes = int(cr.rsplit("/", 1)[-1]) if "/" in cr else 0
            mode = "ab"
            downloaded = resume_from
            q.put({"type": "log", "text": f"Resuming {label} from "
                                           f"{resume_from // (1024*1024)} MB..."})
        else:
            # No Range support (200 OK on a Range request means the server
            # ignored it and is sending the whole file from byte 0 again) -
            # or this is a fresh download. Either way, start clean.
            if resume_from > 0:
                q.put({"type": "log", "text": f"{label}'s source doesn't support "
                                               f"resuming - restarting from 0."})
            total_bytes = int(resp.headers.get("Content-Length", 0) or 0)
            mode = "wb"
            downloaded = 0

        if min_bytes and total_bytes and total_bytes < min_bytes:
            tmp_path.unlink(missing_ok=True)
            raise DownloadError(
                f"{label}: server reported size ({total_bytes} bytes) smaller than minimum expected ({min_bytes} bytes)."
            )

        # reserve_bytes = space needed AFTER the download (e.g. the persistence file
        # that gets created next), so it fails now instead of after a multi-GB transfer.
        _need = (total_bytes - downloaded) + max(0, reserve_bytes)
        fat32_err = _fat32_file_limit_error(
            tmp_path.parent, total_bytes, label=label,
            persist_mb=max(0, reserve_bytes) // (1024 * 1024))
        if fat32_err:
            raise DownloadError(fat32_err)
        if max_bytes is not None and total_bytes and total_bytes > max_bytes:
            raise DownloadError(
                f"{label} size ({total_bytes} bytes) exceeds maximum allowed ({max_bytes} bytes)"
            )
        if free_bytes is not None and total_bytes and free_bytes < _need:
            _extra = (f" (including {reserve_bytes / (1024**3):.1f} GB for the persistence file)"
                      if reserve_bytes else "")
            raise DownloadError(
                f"Not enough free space: need {_need / (1024**3):.1f} GB more{_extra}, "
                f"have {free_bytes / (1024**3):.1f} GB")

        size_txt = (f" ({total_bytes / (1024**3):.1f} GB)" if total_bytes >= 1024**3
                    else f" ({total_bytes / (1024**2):.1f} MB)" if total_bytes else "")
        q.put({"type": "log", "text": f"Downloading {label}{size_txt} ..."})
        chunk = 4 * 1024 * 1024
        meter = _TransferRate(start_bytes=downloaded)
        first_chunk_checked = False
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_path, mode) as dst:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    q.put({"type": "log", "text": f"{label} cancelled by user."})
                    raise DownloadCancelled(label)
                buf = resp.read(chunk)
                if not buf:
                    break
                if not first_chunk_checked:
                    first_chunk_checked = True
                    if mode == "wb" and is_binary_dl and callable(sniff_fn) and sniff_fn(buf[:512], content_type):
                        dst.close()
                        tmp_path.unlink(missing_ok=True)
                        raise DownloadError(
                            f"{label}: URL delivered an HTML page instead of a binary image."
                        )
                try:
                    dst.write(buf)
                except OSError as e:
                    if (getattr(e, "errno", None) == errno.ENOSPC and _is_fat32_fs(tmp_path.parent)
                            and downloaded + len(buf) > FAT32_MAX_FILE_BYTES):
                        raise DownloadError(
                            _fat32_file_limit_error(tmp_path.parent, downloaded + len(buf), label=label)
                            or str(e)) from e
                    raise
                downloaded += len(buf)
                if max_bytes is not None and downloaded > max_bytes:
                    raise DownloadError(
                        f"{label} exceeded maximum allowed download size ({max_bytes} bytes)"
                    )
                rate = meter.update(downloaded)
                pct = int(downloaded / total_bytes * 100) if total_bytes > 0 else None
                q.put({"type": "progress", "pct": pct,
                       "label": _transfer_label(label, downloaded, total_bytes, rate)})

    if total_bytes and downloaded < total_bytes:
        # Connection dropped mid-stream. Leave the .part file exactly where
        # it is - next call will pick up the Range header from here.
        raise DownloadError(f"{label}: connection dropped at "
                             f"{downloaded // (1024*1024)}/{total_bytes // (1024*1024)} MB "
                             f"(safe to retry - it'll resume)")
    if min_bytes and downloaded < min_bytes:
        tmp_path.unlink(missing_ok=True)
        raise DownloadError(
            f"{label}: downloaded file size ({downloaded} bytes) is below minimum expected ({min_bytes} bytes)."
        )
    if expected_sha256:
        actual = compute_file_sha256(tmp_path, cancel_event=cancel_event)
        if not actual or not hmac.compare_digest(actual.lower(), expected_sha256.strip().lower()):
            tmp_path.unlink(missing_ok=True)
            raise DownloadError(
                f"{label}: SHA-256 mismatch (expected {expected_sha256}, got {actual})"
            )
        return actual
    return None




def run_remove(body: dict, q: queue.Queue):
    drive_path     = body.get("drive", "")
    entry          = body.get("entry", "")
    remove_persist = bool(body.get("removePersist", True))

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    drive = drive_root(drive_path)
    if not drive:
        log(f"Drive not found: {drive_path}", "error")
        q.put({"type": "done", "rc": 1})
        return

    if not _guard_volume(body, drive, q):
        q.put({"type": "done", "rc": 1})
        return

    if not _ensure_drive_writable(yumi_root(drive), drive, q):
        q.put({"type": "done", "rc": 1})
        return

    rel    = entry.replace("\\", os.sep)
    target = yumi_root(drive) / rel
    if target.exists():
        target.unlink()
        log(f"Removed {target}", "success")
    else:
        log(f"File not found (may already be removed): {target}", "warn")

    sync_installed_txt(drive, log)

    parts = entry.replace("/", "\\").split("\\")
    if len(parts) == 2:
        cat, iso = parts
        label       = casper_label(body.get("distroName", ""), iso)
        backend     = backend_filename(iso, label)
        persist     = yumi_root(drive) / cat / backend
        alt_backend = Path(iso).stem + (".rw" if backend.endswith(".persistence") else ".persistence")
        alt_persist = yumi_root(drive) / cat / alt_backend

        removed_backend = None
        for p_path, p_name in [(persist, backend), (alt_persist, alt_backend)]:
            if p_path.exists():
                if remove_persist:
                    p_path.unlink()
                    log(f"Removed sidecar {p_path}", "success")
                    removed_backend = p_name
                else:
                    log(f"Sidecar left on disk: {p_path}", "warn")

        if removed_backend and remove_persist:
            try:
                vjp = ventoy_json_path(drive)
                if vjp.exists():
                    data    = json.loads(vjp.read_text(encoding="utf-8"))
                    image   = f"/YUMI/{cat}/{iso}"
                    bk_path = f"/YUMI/{cat}/{removed_backend}"
                    pers = [p for p in data.get("persistence", [])
                            if not (p.get("image") == image and
                                    p.get("backend") == bk_path)]
                    data["persistence"] = pers or [{"": ""}, {}]
                    vjp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                    log("Updated ventoy.json", "success")
            except Exception as e:
                log(f"ventoy.json update failed: {e}", "warn")

    q.put({"type": "done", "rc": 0})


# ── Reserved-space auto-format ──────────────────────────────────────────────
# Ventoy's own -R/-r flag just leaves the tail of the disk unallocated -
# neither Ventoy2Disk.exe nor Ventoy2Disk.sh will partition or format it
# (Ventoy2Disk.sh has no filesystem-select flag there at all; per Ventoy's
# own docs the intent is that the user partitions it manually afterward).
# These two helpers turn that manual step into an automatic one, run right
# after Ventoy2Disk reports success on a fresh install. "NONE" leaves the
# space unallocated.
#
# EXT4 is Linux-only: Windows has no native ext4 reader, so a Windows-
# formatted ext4 partition would be unreadable from Windows Explorer with
# no indication why - RESERVE_FS_CHOICES is platform-filtered below so the
# option simply isn't offered on a Windows build, rather than offering it
# with a caveat.
RESERVE_FS_CHOICES = ["NONE", "EXFAT", "NTFS"] + ([] if IS_WINDOWS else ["EXT4"])

def _windows_format_reserved_space(disk_num: str, fs: str, label: str, q: queue.Queue) -> int:
    """Creates a partition in Disk {disk_num}'s remaining unallocated space
    (the area Ventoy2Disk's /R: flag reserved) and formats it as `fs`
    (EXFAT or NTFS - the only two RESERVE_FS_CHOICES offers on Windows;
    EXT4 is Linux-only, see RESERVE_FS_CHOICES). Returns an exit code;
    0 means success. Mirrors the create-then-format diskpart split used
    elsewhere in this file (see the sibling "Wipe & Format" flow) -
    format right after create hits a real diskpart race where the new
    volume isn't registered yet.
    """
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    def _run_diskpart_lines(lines) -> int:
        fd_, tmp_path_ = tempfile.mkstemp(suffix=".txt", prefix="yumireserve-")
        try:
            with os.fdopen(fd_, "w", newline="") as f_:
                f_.write("\r\n".join(lines) + "\r\n")
            for attempt in range(1, 4):
                proc = _popen(["diskpart", "/S", tmp_path_],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, bufsize=1)
                out_lines = []
                for line in proc.stdout:
                    stripped = line.rstrip()
                    if stripped:
                        out_lines.append(stripped)
                        log(stripped)
                proc.wait()
                if proc.returncode == 0:
                    return 0
                hint, retryable = _diskpart_rc_hint(proc.returncode)
                if retryable and attempt < 3:
                    log(f"{hint} (attempt {attempt}/3)", "warn")
                    time.sleep(3)
                    continue
                log(hint, "error")
                return proc.returncode
        finally:
            try:
                os.unlink(tmp_path_)
            except OSError:
                ignored()

    log(f"Formatting reserved space on Disk {disk_num} as {fs} ...")

    # "create partition primary" with no size argument consumes all
    # remaining unallocated space on the disk - safe here specifically
    # because the reserved space Ventoy2Disk's /R: left behind is the
    # *only* unallocated space on the disk at this point (fresh install,
    # single storage partition + VTOYEFI already created before this).
    create_lines = [f"sel disk {disk_num}", "create partition primary", "exit"]
    rc = _run_diskpart_lines(create_lines)
    if rc != 0:
        return rc

    if not _wait_for_disk_volume(disk_num):
        log("Windows hasn't registered the new partition's volume yet - proceeding anyway.", "warn")

    # Determine the newly created partition's index (the highest-numbered
    # one - it was just created) rather than assuming "3", since a drive
    # with Secure Boot support etc. could already have more than the
    # usual 2 partitions before this step.
    list_lines = [f"sel disk {disk_num}", "list partition", "exit"]
    fd_, tmp_path_ = tempfile.mkstemp(suffix=".txt", prefix="yumireserve-")
    try:
        with os.fdopen(fd_, "w", newline="") as f_:
            f_.write("\r\n".join(list_lines) + "\r\n")
        proc = _popen(["diskpart", "/S", tmp_path_], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True, bufsize=1)
        listing = proc.stdout.read()
        proc.wait()
    finally:
        try:
            os.unlink(tmp_path_)
        except OSError:
            ignored()
    part_nums = [int(m) for m in re.findall(r"Partition\s+(\d+)", listing)]
    if not part_nums:
        log("Could not determine the new partition's number from diskpart output.", "error")
        return 1
    new_part = max(part_nums)

    safe_fs = _safe_diskpart_fs(fs)
    safe_label = _safe_diskpart_label(label, safe_fs)
    format_lines = [f"sel disk {disk_num}", f"sel partition {new_part}",
                     f'format fs={safe_fs} quick label="{safe_label}"',
                     "assign", "exit"]
    rc = _run_diskpart_lines(format_lines)
    if rc != 0:
        return rc

    log(f"Reserved space formatted as {fs}.", "success")
    return 0


def _linux_format_reserved_space_script(device: str, reserve_mb: int, fs: str, label: str) -> str:
    """Returns a bash snippet (to be appended to the same root-elevated
    script that runs Ventoy2Disk.sh) that partitions and formats the tail
    `reserve_mb` MiB of `device` - the space Ventoy2Disk.sh's own -r flag
    left unallocated. Mirrors the create-then-format split used on
    Windows for the same underlying reason: some tools want the kernel to
    have re-read the partition table before formatting the new node."""
    qdev   = shlex.quote(str(device))
    safe_label = _safe_diskpart_label(label, fs)
    qlabel = shlex.quote(safe_label)
    fs_l   = fs.lower()

    if fs_l == "ext4":
        mkfs_cmd = f'mke2fs -t ext4 -F -L {qlabel} "$NEWPART"'
    elif fs_l == "exfat":
        mkfs_cmd = (
            'if command -v mkfs.exfat >/dev/null 2>&1; then\n'
            f'    mkfs.exfat -n {qlabel} "$NEWPART"\n'
            'elif command -v mkexfatfs >/dev/null 2>&1; then\n'
            f'    mkexfatfs -n {qlabel} "$NEWPART"\n'
            'else\n'
            '    echo "ERROR: mkfs.exfat not found. Install exfatprogs or exfat-utils." >&2\n'
            '    exit 1\n'
            'fi'
        )
    elif fs_l == "ntfs":
        mkfs_cmd = (
            'if command -v mkfs.ntfs >/dev/null 2>&1; then\n'
            f'    mkfs.ntfs -f -L {qlabel} "$NEWPART"\n'
            'else\n'
            '    echo "ERROR: mkfs.ntfs not found. Install ntfs-3g (provides mkfs.ntfs)." >&2\n'
            '    exit 1\n'
            'fi'
        )
    else:
        return ""  # NONE / unrecognized - leave it unallocated, unchanged behavior

    return f"""
echo "Partitioning reserved space ({reserve_mb} MiB) as {fs} ..."
if command -v parted >/dev/null 2>&1; then
    parted -s {qdev} mkpart primary -- -{reserve_mb}MiB 100% 2>&1
else
    echo "ERROR: parted not found - can't partition the reserved space." >&2
fi
partprobe {qdev} 2>/dev/null || blockdev --rereadpt {qdev} 2>/dev/null || true
udevadm settle --timeout=5 2>/dev/null || true
sleep 1
NEWPART=$(lsblk -lnpo NAME {qdev} | tail -1)
if [ -z "$NEWPART" ] || [ "$NEWPART" = {qdev} ]; then
    echo "ERROR: could not identify the newly created partition - leaving reserved space unformatted." >&2
else
    echo "Formatting $NEWPART as {fs} (label: {safe_label}) ..."
    {mkfs_cmd}
    if [ $? -eq 0 ]; then
        echo "Reserved space formatted as {fs}."
    else
        echo "Formatting reserved space failed - it may be left unformatted." >&2
    fi
fi
"""


def run_prepare(body: dict, q: queue.Queue):
    device         = body.get("device", "")
    phys_drive     = body.get("phys_drive")  # set only for unformatted/raw disks
    mode           = body.get("mode", "install")
    requested_mode = mode   # never allowed to go update -> install below
    label          = body.get("label", "YUMI")
    nosb           = bool(body.get("nosb", False))
    fs             = body.get("fs", "EXFAT").upper()
    reserve_mb     = str(body.get("reserve_mb", "0")).strip()
    reserve_fs     = str(body.get("reserve_fs", "NONE")).strip().upper()
    body_org_root  = body.get("org_root")
    dry_run        = bool(body.get("dry_run", False))
    cancel_event   = body.get("cancel_event")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    op_name = "prepare_update" if requested_mode == "update" else "prepare_install"
    tracker = JobTracker(
        op_name,
        q,
        target=str(device or f"Disk {phys_drive}"),
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def _finish_prep(rc_val: int, dev_out: Optional[str] = None, err_msg: str = ""):
        if rc_val == 0:
            tracker.transition(JobPhase.COMPLETED, err_msg or "Prepare completed")
        elif rc_val == 2:
            tracker.transition(JobPhase.CANCELLED, err_msg or "Cancelled")
        else:
            log(recovery_guidance(op_name, "failed", details=err_msg,
                                  irreversible_reached=tracker.irreversible_reached), "warn")
            tracker.transition(JobPhase.FAILED, err_msg or f"Exited {rc_val}")
        payload = {"type": "done", "rc": rc_val}
        if dev_out is not None:
            payload["device"] = dev_out
        q.put(payload)

    tracker.transition(JobPhase.VALIDATING, "Validating target drive safety and capacity")
    if cancel_event is not None and cancel_event.is_set():
        return _finish_prep(2, err_msg="Cancelled before execution")

    # Never erase or rewrite the disk the running system is built on (Linux).
    if not IS_WINDOWS and _device_is_boot_backing(device):
        msg = f"{device} is the drive this system is running from - refusing to touch it."
        log(msg, "error")
        return _finish_prep(1, err_msg=msg)

    live_fp = None       # live fingerprint of the target, for the decision log
    probe_state = None   # what resolve_prepare_mode_ex() saw (Windows lettered drives)
    layout_before = None # partition layout before an UPDATE, to prove it was left alone
    if not IS_WINDOWS:
        # Same-disk pin + protection, fail-closed: /dev/sdX can be a different
        # disk after a replug. (The root script re-checks size/serial too.)
        live_fp = _guard_job_target(body, q, device=device, erase=(requested_mode != "update"))
        if live_fp is None:
            return _finish_prep(1, err_msg="Target identity guard failed")
        res_mb_val = int(reserve_mb) if reserve_mb.isdigit() else 0
        cap_ok, cap_msg = validate_device_capacity(
            0,
            fingerprint_size_bytes(live_fp),
            min_target_bytes=256 * 1024 * 1024,
            reserve_bytes=(0 if mode == "update" else res_mb_val * 1024 * 1024 + 64 * 1024 * 1024),
            operation="Prepare Drive",
        )
        if not cap_ok:
            log(cap_msg, "error")
            return _finish_prep(1, err_msg=cap_msg)
        log(_plan_line(live_fp, requested_mode, requested_mode, "n/a", device))
        if dry_run:
            plan = [
                f"Target: {_describe_target(live_fp)}",
                f"Mode: {'update (-u)' if mode == 'update' else f'fresh install (-I, reserve={res_mb_val} MiB, fs={fs})'}",
                f"Label: {label}, SecureBoot: {not nosb}",
            ]
            q.put({"type": "dry_run", "operation": op_name, "recoverable": (mode == "update"), "plan": plan})
            for ln in plan:
                log(f"[DRY RUN] {ln}")
            log(recovery_guidance(op_name, "dry_run"))
            return _finish_prep(0, err_msg="Dry-run validated")

    if IS_WINDOWS:
        if not is_elevated():
            msg = "Administrator privileges are required for YUMI bootloader install/update."
            log(msg, "error")
            log("Restart as Administrator: right-click yumi_py.exe → Run as administrator.", "warn")
            return _finish_prep(1, err_msg=msg)

        TOOLS      = BASE_DIR / "YUMI4Windows" / "tools"
        ventoy_zip = _find_windows_ventoy_zip(TOOLS)
        if not ventoy_zip:
            msg = f"No ventoy-*-windows.zip found in {TOOLS}."
            log(msg, "error")
            return _finish_prep(1, err_msg=msg)

        tmp_dir = Path(tempfile.mkdtemp(prefix="yumi-ventoy-"))
        try:
            log(f"Extracting {ventoy_zip.name} ...")
            _safe_zip_extract(ventoy_zip, tmp_dir, max_uncompressed_bytes=512 * 1024 * 1024)

            v2d = _find_ventoy2disk(tmp_dir)
            if not v2d:
                msg = "Ventoy2Disk.exe not found in zip."
                log(msg, "error")
                return _finish_prep(1, err_msg=msg)

            pre_org_root_name = None  # set below for the lettered-drive case
            if phys_drive is not None:
                # Unformatted disk (RAW) - no drive letter exists, whether
                # because there's no partition table at all or because the
                # existing partition has no recognized filesystem - so
                # there's nothing on disk for resolve_prepare_mode() to
                # inspect and no ambiguity about which mode to use: a disk
                # with no accessible filesystem is always a fresh install.
                if mode == "update":
                    msg = (
                        f"Disk {phys_drive} has no accessible filesystem, so it can't be updated. "
                        "Nothing was changed."
                    )
                    log(msg, "error")
                    return _finish_prep(1, err_msg=msg)

                live_fp = _guard_job_target(body, q, disk_num=phys_drive, erase=True)
                if live_fp is None:
                    return _finish_prep(1, err_msg="Physical drive identity guard failed")
                probe_state = "n/a"
                drive_letter = None
                drive_path   = None
                log(f"Targeting Disk {phys_drive} directly (no drive letter yet - unformatted).")
            else:
                drive_letter = device.rstrip("/\\")
                if not drive_letter.endswith(":"):
                    drive_letter += ":"

                live_fp = _guard_job_target(body, q, letter=drive_letter,
                                            erase=(requested_mode != "update"))
                if live_fp is None:
                    return _finish_prep(1, err_msg="Drive letter identity guard failed")

                drive_path = Path(drive_letter + "\\")
                pre_org_root = _find_existing_org_root(drive_path)
                pre_org_root_name = pre_org_root.name if pre_org_root else None
                resolved, probe_state = resolve_prepare_mode_ex(drive_path, mode)
                if resolved == "abort":
                    msg = (
                        f"Could not confirm the existing YUMI/Ventoy install on {drive_letter}. "
                        "Update cancelled - NOTHING was changed."
                    )
                    log(msg, "error")
                    return _finish_prep(1, err_msg=msg)
                if resolved != mode:
                    if resolved == "install":
                        log("No existing YUMI install detected - using fresh install (/I).", "warn")
                        log("WARNING: Fresh install will repartition the drive and erase data!", "warn")
                    else:
                        log("Existing YUMI install detected - using update mode (/U).", "log")
                    mode = resolved

            res_mb_val = int(reserve_mb) if reserve_mb.isdigit() else 0
            cap_ok, cap_msg = validate_device_capacity(
                0,
                fingerprint_size_bytes(live_fp),
                min_target_bytes=256 * 1024 * 1024,
                reserve_bytes=(0 if mode == "update" else res_mb_val * 1024 * 1024 + 64 * 1024 * 1024),
                operation="Prepare Drive",
            )
            if not cap_ok:
                log(cap_msg, "error")
                return _finish_prep(1, err_msg=cap_msg)

            if dry_run:
                plan = [
                    f"Target: {_describe_target(live_fp)}",
                    f"Command: {v2d.name} VTOYCLI {'/U' if mode == 'update' else '/I'}",
                    f"FS={fs}, Reserve={res_mb_val} MiB ({reserve_fs}), Label={label}, NOSB={nosb}",
                ]
                q.put({"type": "dry_run", "operation": op_name, "recoverable": (mode == "update"), "plan": plan})
                for ln in plan:
                    log(f"[DRY RUN] {ln}")
                log(recovery_guidance(op_name, "dry_run"))
                return _finish_prep(0, drive_letter, err_msg="Dry-run validated")

            vtoy_dir  = v2d.parent
            done_file = vtoy_dir / "cli_done.txt"
            log_file  = vtoy_dir / "cli_log.txt"
            done_file.unlink(missing_ok=True)
            log_file.unlink(missing_ok=True)

            flag = "/U" if mode == "update" else "/I"
            if requested_mode == "update" and flag != "/U":
                # Defence in depth: whatever happened above, an update request
                # must never reach Ventoy as a destructive install.
                msg = ("Internal safety check: refusing to run a fresh install (/I) for an "
                       "update request. Nothing was changed.")
                log(msg, "error")
                return _finish_prep(1, err_msg=msg)
            log(_plan_line(live_fp, requested_mode, mode, probe_state,
                           drive_letter or f"Disk {phys_drive}"))
            if phys_drive is not None:
                cmd_parts = [str(v2d), "VTOYCLI", flag,
                             f"/PhyDrive:{phys_drive}", "/NOUSBCheck"]
            else:
                cmd_parts = [str(v2d), "VTOYCLI", flag,
                             f"/Drive:{drive_letter}", "/NOUSBCheck"]

            # /NOSB governs which bootloader files get written into the
            # fixed 32MB VTOYEFI partition - that partition's contents are
            # rewritten on every update (that's what "update" actually
            # touches), so it isn't tied to a fresh repartition the way
            # /FS: and /R: are. Apply it regardless of mode.
            if nosb:
                cmd_parts.append("/NOSB")
                log("Secure Boot support disabled (/NOSB)")

            # ── Ventoy options - install only (/FS:, /R:) ─────────────────────
            # On update (/U) Ventoy2Disk ignores partitioning flags; /FS: and
            # /R: require a destructive install to take effect. Match NSIS behaviour:
            # pass no extra args on update.
            reserve_mb_int = 0  # captured here for the post-install auto-format step below
            if mode != "update":
                if fs and fs != "EXFAT":
                    cmd_parts.append(f"/FS:{fs}")
                    log(f"Storage filesystem: {fs}")
                else:
                    log("Storage filesystem: EXFAT (default)")
                if reserve_mb and reserve_mb != "0":
                    try:
                        reserve_mb_int = int(reserve_mb)
                        cmd_parts.append(f"/R:{reserve_mb}")
                        log(f"Reserving {reserve_mb} MB at end of disk")
                    except ValueError:
                        log(f"Invalid reserve value '{reserve_mb}' - ignored", "warn")
            else:
                log("Update mode - filesystem/reserve options apply to fresh install only.")

            # Re-verify IMMEDIATELY before launching Ventoy: the probe retries and
            # option handling above can take a while, and Ventoy resolves
            # the drive itself from the moment it starts.
            tracker.transition(JobPhase.PREPARING, "Reconfirming target before Ventoy2Disk")
            live_fp = _guard_job_target(
                body, q,
                **({"disk_num": phys_drive} if phys_drive is not None else {"letter": drive_letter}),
                erase=(requested_mode != "update"))
            if live_fp is None:
                return _finish_prep(1, err_msg="Pre-execution identity reconfirmation failed")
            if mode == "update":
                layout_before = _windows_partition_layout(int(live_fp["disk"]))

            tracker.mark_irreversible()
            tracker.transition(JobPhase.EXECUTING, f"Running {v2d.name} ({flag})")
            log(f"Running: {' '.join(cmd_parts)}")

            proc = _popen(
                cmd_parts, cwd=str(vtoy_dir),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )

            stdout_lines: List[str] = []
            def _reader():
                for ln in proc.stdout:
                    ln = ln.rstrip()
                    if ln:
                        stdout_lines.append(ln)
                        q.put({"type": "log", "text": ln})
            reader = threading.Thread(target=_reader, daemon=True)
            reader.start()

            deadline  = time.time() + 300
            last_size = 0
            while time.time() < deadline:
                time.sleep(1)
                if log_file.exists():
                    try:
                        txt       = log_file.read_text(errors="replace")
                        lines_txt = txt.splitlines()
                        for ln in lines_txt[last_size:]:
                            if ln.strip():
                                q.put({"type": "log", "text": ln})
                        last_size = len(lines_txt)
                    except Exception:
                        ignored()
                if done_file.exists():
                    time.sleep(0.5)
                    break
                if proc.poll() is not None:
                    time.sleep(0.5)
                    break
            else:
                log("Bootloader install timed out after 300 s.", "error")
                proc.kill()
                q.put({"type": "done", "rc": 1})
                return

            reader.join(timeout=5)
            proc.wait()
            rc_proc = proc.returncode

            if done_file.exists():
                try:
                    done_txt = done_file.read_text(errors="replace").strip()
                    rc = int(done_txt) if done_txt.lstrip("-").isdigit() else rc_proc
                except Exception:
                    rc = rc_proc
                done_file.unlink(missing_ok=True)
            else:
                rc = rc_proc

            if rc == 0 and mode == "update":
                # An update only rewrites the boot partition's contents; the partition
                # table must come out exactly as it went in.
                _kind, _msg = _update_layout_verdict(
                    layout_before, _windows_partition_layout(int(live_fp["disk"])))
                if _kind:
                    log(_msg, _kind)
                if _kind == "error":
                    rc = 1

            if rc == 0:
                if phys_drive is not None:
                    log(f"YUMI bootloader installed on Disk {phys_drive}.", "success")
                else:
                    log(f"YUMI bootloader {'updated' if mode == 'update' else 'installed'} on {drive_letter}.", "success")

                # ── Detect drive letter after fresh install ─────────────────
                # Ventoy repartitions the disk on a fresh install (/I), which causes
                # Windows to assign (or reassign, e.g. F: → E:) drive letters.  The
                # timestamped detail lines go to Ventoy's log FILE, not to stdout, so
                # we must search log_file content rather than stdout_lines.  We also
                # check stdout_lines as a belt-and-suspenders fallback.
                if mode != "update":
                    # Ventoy repartitions the disk, so the letter picked in the GUI
                    # may now belong to the VTOYEFI partition, or to nothing. Find
                    # the data partition by physical disk NUMBER (known from before
                    # the install), never by the old letter, and never accept the
                    # small FAT VTOYEFI partition.
                    try:
                        disk_for_letter = phys_drive if phys_drive is not None else live_fp.get("disk")
                    except Exception:
                        disk_for_letter = phys_drive
                    new_letter = ""
                    if disk_for_letter not in (None, ""):
                        log("Waiting for Windows to mount the new partitions ...")
                        new_letter = _windows_find_data_letter(disk_for_letter, log=log)
                    if new_letter:
                        if drive_letter and new_letter.upper() != drive_letter.upper():
                            log(f"Drive letter reassigned by the installer: {drive_letter} → {new_letter}", "warn")
                        elif not drive_letter:
                            log(f"Drive letter assigned: {new_letter}", "success")
                        drive_letter = new_letter
                        drive_path   = Path(drive_letter + "\\")
                    else:
                        drive_letter = drive_letter if phys_drive is None else None
                        drive_path   = None  # unknown: never write to a letter that may be VTOYEFI

                # Before the theme copy, lock file, label and reserved-space format,
                # prove the letter is on the disk just prepared (same number, size,
                # model, serial, bus; signature and partition count change on install).
                if drive_path is not None and drive_letter and live_fp:
                    _phys = {k: v for k, v in live_fp.items()
                             if k not in ("signature", "partitions")}
                    _ok, _why, _ = verify_fingerprint(
                        _phys, lambda: _windows_fingerprint(letter=drive_letter))
                    if not _ok:
                        log(f"The bootloader is installed on {_describe_target(live_fp)}, but "
                            f"{drive_letter} is not on that disk ({_why}). Skipped the theme "
                            f"copy, lock file and volume label so nothing is written to the "
                            f"wrong drive. Refresh the drive list and run Update on the "
                            f"drive to finish setting it up.", "error")
                        drive_path = None
                        rc = 1

                foreign_update = (mode == "update"
                                  and pre_org_root_name not in (None, "YUMI"))
                if drive_path and foreign_update:
                    log(f"Drive is already organized under {pre_org_root_name}/ "
                        f"(not a YUMI drive) - leaving its theme and "
                        f"volume label untouched. Only the bootloader "
                        f"itself was updated.", "log")
                elif drive_path:
                    yumi_dest = drive_path / "ventoy"
                    yumi_dest.mkdir(exist_ok=True)
                    try:
                        # dirs_exist_ok=True requires Python 3.8+ - copy manually for 3.6 compat
                        # get_ventoy_theme_source_dir() returns the stock YUMIFILES/ventoy
                        # unless the user has saved a custom boot theme (title/color/
                        # background), in which case it returns a cached folder with
                        # theme.txt and background.png already swapped in.
                        src_ventoy = str(get_ventoy_theme_source_dir())
                        dst_ventoy = str(yumi_dest)
                        for item in Path(src_ventoy).rglob("*"):
                            rel = item.relative_to(src_ventoy)
                            dst_item = Path(dst_ventoy) / rel
                            if item.is_dir():
                                dst_item.mkdir(parents=True, exist_ok=True)
                            else:
                                dst_item.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(str(item), str(dst_item))
                        # Only create a fresh YUMI/ folder if this drive
                        # doesn't already have an organizing folder (YUMI/
                        # or UUI/) - a drive already prepared by Universal
                        # USB Installer keeps its existing UUI/ folder
                        # instead of getting an empty YUMI/ alongside it.
                        yumi_root(drive_path).mkdir(exist_ok=True)
                        log("YUMI theme copied.", "success")
                    except Exception as e:
                        log(f"Theme copy warning: {e}", "warn")
                    _write_drive_lock_marker(drive_path, log)
                    try:
                        _run(
                            ["cmd", "/c", "label", drive_letter, label],
                            capture_output=True, text=True, timeout=15,
                        )
                        log(f"Volume label set to {label}.", "success")
                    except Exception as e:
                        log(f"Label warning: {e}", "warn")

                    # Reserved-space auto-format - only meaningful on a fresh
                    # install (Ventoy2Disk ignores /R: on update, so there's
                    # nothing reserved to format) with an actual choice made.
                    if (mode != "update" and reserve_mb_int > 0
                            and reserve_fs not in ("", "NONE")):
                        if reserve_fs not in RESERVE_FS_CHOICES:
                            log(f"Unrecognized reserve filesystem '{reserve_fs}' - "
                                f"leaving reserved space unallocated.", "warn")
                        else:
                            # The disk verified above - never re-derived from
                            # a letter, which may have moved.
                            disk_num = str((live_fp or {}).get("disk") or "") or None
                            if not disk_num:
                                log("Could not determine the disk number for the "
                                    "reserved-space format step - leaving it unallocated.", "warn")
                            else:
                                # Reserved partition gets its own fixed
                                # "Extended" label rather than reusing the
                                # main drive label - they're two separate
                                # volumes and should read that way in
                                # Explorer/Disk Management.
                                _windows_format_reserved_space(disk_num, reserve_fs, "Extended", q)
                else:
                    # Ventoy2Disk reported success but we couldn't work out
                    # which letter it ended up on - skip the theme copy/label
                    # steps rather than crash on a None path. The drive is
                    # still usable; the user can rerun Prepare (now that it
                    # has a letter, the normal /Drive: path will pick it up)
                    # or copy the YUMI theme in manually.
                    log("Bootloader install succeeded but no drive letter was found - "
                        "skipping theme copy/label. Check Disk Management; "
                        "you may need to assign a letter or rerun Prepare.", "warn")
            else:
                log(f"Bootloader installer reported failure (exit code {rc}).", "error")
                if log_file.exists():
                    try:
                        tail = log_file.read_text(errors="replace").strip().splitlines()
                        for ln in tail[-8:]:
                            if ln.strip():
                                log(ln, "error")
                    except Exception:
                        ignored()
                hint = ("Update failed - the drive may not be prepared yet. Try Prepare Drive first."
                        if mode == "update"
                        else "Try running as Administrator if not already.")
                log(hint, "warn")

            if rc == 0:
                tracker.transition(JobPhase.VERIFYING, "Validating post-prepare partition layout")
                try:
                    post_disk = int((live_fp or {}).get("disk")) if (live_fp or {}).get("disk") is not None else None
                    if post_disk is not None:
                        post_layout = _windows_partition_layout(post_disk)
                        ok_lay, why_lay = validate_partition_layout(
                            post_layout,
                            expected_min_partitions=2,
                        )
                        if not ok_lay:
                            log(why_lay, "error")
                            rc = 1
                        else:
                            part_count = (
                                len(post_layout.get("partitions") or post_layout.get("parts") or [])
                                if isinstance(post_layout, dict)
                                else len(post_layout or [])
                            )
                            log(f"Partition layout verified ({part_count} partitions present).", "success")
                except Exception as exc:
                    log(f"Partition layout verification skipped: {exc}", "warn")

            _finish_prep(rc, drive_letter)
            return
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return

    # Linux path
    if not YUMI2DISK.exists():
        msg = (f"Ventoy2Disk.sh not found in {VENTOY_DIR} - put an extracted official "
               f"ventoy-<version>-linux.tar.gz folder in YUMI4Linux/.")
        log(msg, "error")
        return _finish_prep(1, err_msg=msg)

    flag    = "-u" if mode == "update" else "-I"
    safe_label = _safe_diskpart_label(label, fs)
    qdev    = shlex.quote(str(device))
    qlabel  = shlex.quote(safe_label)
    qscript = shlex.quote(str(YUMI2DISK))
    qdir    = shlex.quote(str(VENTOY_DIR))

    # Ventoy2Disk.sh's own CLI (per its usage text / VentoyWorker.sh):
    #   -r SIZE_MiB   preserve space at the bottom of the disk (only for install)
    #   -s/-S         enable/disable secure boot support (default is enabled) -
    #                 unlike -r/-g/-n this is NOT install-only, it applies on
    #                 update too (the VTOYEFI boot partition gets rewritten
    #                 either way).
    # There is no filesystem-select flag at all on Linux - Ventoy always uses
    # exFAT for the 1st partition here; per Ventoy's own docs the only way to
    # change that is to reformat manually after install/update.
    extra_flags: List[str] = []
    if nosb:
        extra_flags.append("-S")
        log("Secure Boot support disabled (-S)")

    if mode != "update":
        if reserve_mb and reserve_mb != "0":
            try:
                reserve_mb_int = int(reserve_mb)
                extra_flags += ["-r", str(reserve_mb_int)]
                log(f"Reserving {reserve_mb_int} MB at end of disk")
            except ValueError:
                reserve_mb_int = 0
                log(f"Invalid reserve value '{reserve_mb}' - ignored", "warn")
        else:
            reserve_mb_int = 0
        if fs and fs != "EXFAT":
            log(f"Storage filesystem: Ventoy2Disk.sh has no filesystem option "
                f"on Linux - the partition will be exFAT. Reformat it to {fs} "
                f"manually afterward if you need that.", "warn")
    else:
        reserve_mb_int = 0
        if reserve_mb and reserve_mb != "0":
            log("Update mode - reserved space applies to fresh install only.")

    qextra = " ".join(extra_flags)

    # Reserved-space auto-format - built now (Python-side) rather than
    # inline in the heredoc below, so RESERVE_FS_CHOICES validation and
    # the mkfs-command dispatch live in one place shared with the Windows
    # path (see _linux_format_reserved_space_script's docstring).
    reserve_format_script = ""
    if mode != "update" and reserve_mb_int > 0 and reserve_fs not in ("", "NONE"):
        if reserve_fs not in RESERVE_FS_CHOICES:
            log(f"Unrecognized reserve filesystem '{reserve_fs}' - "
                f"leaving reserved space unallocated.", "warn")
        else:
            # Reserved partition gets its own fixed "Extended" label
            # rather than reusing the main drive label - see the matching
            # comment on the Windows side above.
            reserve_format_script = _linux_format_reserved_space_script(
                device, reserve_mb_int, reserve_fs, "Extended")

    # See the "org_root" comment in on_prepare_click()/run_prepare() above -
    # an update on a drive that's already organized under something other
    # than YUMI/ (currently just Universal USB Installer's UUI/) should
    # leave that drive's existing Ventoy theme/config alone rather than
    # overwriting it with YUMI's own. (Label is a non-issue here already:
    # Ventoy only applies -L during the format step, which update mode
    # never runs.)
    foreign_update = (mode == "update"
                       and body_org_root not in (None, "YUMI"))
    qforeign = "1" if foreign_update else "0"

    _lock_sh = _lock_marker_shell("$VDRIVE_MOUNTPOINT")
    script = f"""\
set -uo pipefail
DEV={qdev}
fail() {{ echo "ERROR: $*" >&2; exit 1; }}
for ATTEMPT in 1 2 3; do
    MOUNTED=$(lsblk -nrpo NAME,MOUNTPOINT "$DEV" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1}}')
    [ -z "$MOUNTED" ] && break
    for PART in $MOUNTED; do umount "$PART" 2>/dev/null || true; done
    sleep 1
done
STILL=$(lsblk -nrpo NAME,MOUNTPOINT "$DEV" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1" -> "$2}}')
if [ -n "$STILL" ]; then
    echo "$STILL" >&2
    fail "Could not unmount all partitions on $DEV. Close programs using it and retry."
fi
cd {qdir}
if [ "{flag}" = "-I" ] && [ "{'1' if ' -n' in (' ' + str(qextra)) else '0'}" = "0" ] \
        && command -v wipefs >/dev/null 2>&1; then
    # Destructive install only (never with Ventoy's non-destructive -n): clear
    # whole-disk signatures past Ventoy's own 32 KiB wipe - e.g. the ISO9660 mark
    # at byte 32769 of a stick an ISO was written to, or a GPT backup header.
    wipefs -a "$DEV" >/dev/null 2>&1 || true
fi
echo "Running: {YUMI2DISK.name} {flag} {qextra} -L {safe_label} $DEV"
# Ventoy asks "Continue? (y/n)" then "Double-check. Continue? (y/n)" (update:
# just the first) - the GUI already confirmed with the user, so answer both.
printf 'y\\ny\\n' | bash {qscript} {flag} {qextra} -L {qlabel} "$DEV" 2>&1
STATUS=$?
[ $STATUS -eq 0 ] && echo "YUMI bootloader {'updated' if mode == 'update' else 'installed'} on $DEV." \\
                  || {{ echo "ERROR: {YUMI2DISK.name} exited $STATUS" >&2; exit $STATUS; }}

FOREIGN_UPDATE={qforeign}

partprobe {qdev} 2>/dev/null || blockdev --rereadpt {qdev} 2>/dev/null || true
udevadm settle --timeout=5 2>/dev/null || true
{reserve_format_script}
PART=""
for CANDIDATE in {qdev}1 {qdev}p1; do
    [ -b "$CANDIDATE" ] && PART="$CANDIDATE" && break
done
[ -z "$PART" ] && PART={qdev}

VDRIVE_MOUNTPOINT=""
_YUMI_DID_MOUNT=0

if [ -b "$PART" ]; then
    # 1. Wait up to 5 s for udev/automounter to mount it
    for _WAIT in 1 2 3 4 5; do
        VDRIVE_MOUNTPOINT=$(lsblk -no MOUNTPOINT "$PART" 2>/dev/null | grep -v '^$' | head -1 || true)
        [ -n "$VDRIVE_MOUNTPOINT" ] && break
        sleep 1
        udevadm settle --timeout=2 2>/dev/null || true
    done

    # 2. Try udisksctl so the desktop automounter owns the mountpoint
    if [ -z "$VDRIVE_MOUNTPOINT" ] && command -v udisksctl >/dev/null 2>&1; then
        # $SUDO_USER is only set when elevation happened via classic `sudo`
        # (e.g. the whole app was launched with `sudo ./yumi_py`, which sets
        # it once at the top and every child process inherits it). When the
        # app is run normally and this one operation got elevated via the
        # pkexec GUI password prompt instead, $SUDO_USER is never set at all
        # - pkexec sets $PKEXEC_UID instead. Falling back to "root" here (the
        # old behavior) meant udisksctl tried to mount using root's own
        # (nonexistent) session bus, which fails, and the script fell
        # through to a root-owned ad-hoc mount at /mnt/yumi-drive-* that the
        # desktop doesn't recognize as the same drive - hence needing a
        # physical replug to get a normal automount afterward.
        _REAL_USER="${{SUDO_USER:-}}"
        if [ -z "$_REAL_USER" ] && [ -n "${{PKEXEC_UID:-}}" ]; then
            _REAL_USER=$(id -un "${{PKEXEC_UID}}" 2>/dev/null || true)
        fi
        _REAL_UID=$(id -u "${{_REAL_USER:-root}}" 2>/dev/null || echo 0)
        _UDISKS_OUT=$(DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$_REAL_UID/bus" \
                      sudo -u "${{_REAL_USER:-root}}" \
                      udisksctl mount --block-device "$PART" --no-user-interaction 2>&1 || true)
        echo "$_UDISKS_OUT"
        VDRIVE_MOUNTPOINT=$(echo "$_UDISKS_OUT" | grep -oP '(?<=at ).*' | head -1 | tr -d '.' || true)
    fi

    # 3. Persistent named mount - stays mounted after script exits so the GUI sees it
    if [ -z "$VDRIVE_MOUNTPOINT" ]; then
        _DEVNAME=$(basename "$PART")
        VDRIVE_MOUNTPOINT="/mnt/yumi-drive-$_DEVNAME"
        mkdir -p "$VDRIVE_MOUNTPOINT"
        if mount "$PART" "$VDRIVE_MOUNTPOINT" 2>/dev/null; then
            echo "Mounted $PART at $VDRIVE_MOUNTPOINT (persistent)"
            _YUMI_DID_MOUNT=1
        else
            echo "Could not mount $PART -- skipping theme copy" >&2
            rmdir "$VDRIVE_MOUNTPOINT" 2>/dev/null || true
            VDRIVE_MOUNTPOINT=""
        fi
    fi
fi

if [ -n "$VDRIVE_MOUNTPOINT" ]; then
    if [ "$FOREIGN_UPDATE" = "1" ]; then
        echo "Drive is already organized under a non-YUMI folder (not a YUMI drive) - leaving its theme untouched. Only the bootloader itself was updated."
    else
        echo "Copying YUMI theme files to $VDRIVE_MOUNTPOINT/ventoy/ ..."
        mkdir -p "$VDRIVE_MOUNTPOINT/ventoy/theme"
        cp -r {json.dumps(str(get_ventoy_theme_source_dir()))}/. "$VDRIVE_MOUNTPOINT/ventoy/" 2>/dev/null || true
        # Only create a fresh YUMI/ folder if this drive doesn't already have
        # an organizing folder - a drive already prepared by Universal USB
        # Installer keeps its existing UUI/ folder instead of getting an
        # empty YUMI/ alongside it.
        if [ ! -d "$VDRIVE_MOUNTPOINT/YUMI" ] && [ ! -d "$VDRIVE_MOUNTPOINT/UUI" ]; then
            mkdir -p "$VDRIVE_MOUNTPOINT/YUMI"
        fi
        echo "YUMI theme copied."
{_lock_sh}    fi
    echo "YUMI_MOUNT=$VDRIVE_MOUNTPOINT"
fi
# Intentionally NOT unmounting - drive stays mounted so the GUI detects it immediately.
"""
    def _prep_line(line: str):
        if line.startswith("ERROR:"):
            q.put({"type": "error", "text": line[6:].strip()})
        else:
            q.put({"type": "log", "text": line})

    tracker.transition(JobPhase.PREPARING, "Reconfirming target before Linux Ventoy2Disk")
    if _guard_job_target(body, q, device=device, erase=(requested_mode != "update")) is None:
        return _finish_prep(1, err_msg="Pre-execution identity reconfirmation failed")
    tracker.mark_irreversible()
    tracker.transition(JobPhase.EXECUTING, f"Executing {YUMI2DISK.name} {flag}")
    script = _inject_linux_guard(script, device, body.get("fingerprint"))
    layout_before = _linux_partition_layout(device) if mode == "update" else None
    rc = sudo_script(script, q, _prep_line)
    if rc == 0:
        tracker.transition(JobPhase.VERIFYING, "Validating post-prepare partition layout")
        post_layout = _linux_partition_layout(device)
        if mode == "update":
            _kind, _msg = _update_layout_verdict(layout_before, post_layout)
            if _kind:
                log(_msg, _kind)
            if _kind == "error":
                rc = 1
        elif post_layout:
            ok_lay, why_lay = validate_partition_layout(post_layout, expected_min_partitions=2)
            if not ok_lay:
                log(why_lay, "error")
                rc = 1
    _finish_prep(rc)


# -- Install a Linux OS image onto a Ventoy drive ("APPND") -------------------
#
# Takes a raw disk image of a label-addressed Debian-style system (built for
# PendriveLinux OS: root filesystem labeled PLX-ROOT, everything referenced by
# label) and copies its root filesystem into a partition AFTER Ventoy's two
# partitions - in the space Ventoy2Disk's "reserve" option leaves, or a
# partition that is already there. Ventoy keeps owning the MBR/boot code, so
# nothing of the OS's own bootloader is installed (and an OS update can't
# overwrite Ventoy's). The system is booted from a menu entry written to
# ventoy/ventoy_grub.cfg on the data partition (Ventoy's menu-extension file;
# press F6 in the Ventoy menu). A file named APPND in the data partition's root
# marks the drive (see DRIVE_LOCK_MARKERS).
OSIMG_BEGIN = "# >>> YUMI-APPND begin - generated by YUMI Py; edits between these markers are overwritten >>>"
OSIMG_END   = "# <<< YUMI-APPND end <<<"


def _osimg_clean(text: str, keep: str = r"A-Za-z0-9 ._()+,:/@-") -> str:
    """Make text safe to put inside a double-quoted GRUB string."""
    return re.sub(rf"[^{keep}]", "", text or "").strip()


def _osimg_grub_block(title: str, label: str, kernels: List[str], symlinks: bool,
                      extra_cmdline: str = "") -> str:
    """The ventoy_grub.cfg menu entries for the installed system. With the
    /vmlinuz + /initrd.img symlinks Debian maintains, the main entry follows
    kernel updates by itself; older kernels are listed by name. The yumi class comes
    first so the theme shows icons/yumi.png (GRUB uses the first class that has an
    icon); debian/linux remain as fallbacks for themes without it."""
    title = _osimg_clean(title) or "Linux"
    label = re.sub(r"[^A-Za-z0-9_.-]", "", label) or OSIMG_DEFAULT_LABEL
    extra = _osimg_clean(extra_cmdline, r"A-Za-z0-9 ._=,:/@-")
    base = f"root=LABEL={label} rw rootwait"

    def entry(name: str, kernel: str, initrd: str, opts: str) -> str:
        return (
            f'menuentry "{name}" --class={OSIMG_STUB_ICON_CLASS} --class=debian --class=linux {{\n'
            "    insmod part_msdos\n    insmod part_gpt\n    insmod ext2\n"
            f"    search --no-floppy --label {label} --set=root\n"
            f"    linux {kernel} {base} {opts}\n"
            f"    initrd {initrd}\n}}\n"
        )

    quiet = f"quiet {extra}".strip()
    out = [OSIMG_BEGIN]
    if symlinks:
        out.append(entry(title, "/vmlinuz", "/initrd.img", quiet))
        out.append(entry(f"{title} - safe graphics", "/vmlinuz", "/initrd.img", f"nomodeset {extra}".strip()))
        older = kernels[1:3]
    else:
        older = kernels[:3]
        if kernels:
            v = kernels[0]
            out.append(entry(title, f"/boot/vmlinuz-{v}", f"/boot/initrd.img-{v}", quiet))
            out.append(entry(f"{title} - safe graphics", f"/boot/vmlinuz-{v}", f"/boot/initrd.img-{v}",
                             f"nomodeset {extra}".strip()))
            older = kernels[1:3]
    for v in older:
        v = re.sub(r"[^A-Za-z0-9._+~-]", "", v)
        out.append(entry(f"{title} (kernel {v})", f"/boot/vmlinuz-{v}", f"/boot/initrd.img-{v}", quiet))
    out.append(OSIMG_END)
    return "\n".join(out) + "\n"


def _osimg_merge_cfg(existing: str, block: str) -> str:
    """Put `block` into the text of ventoy_grub.cfg: replace our previous
    block if there is one, otherwise append - the user's own entries around it
    are left alone."""
    if OSIMG_BEGIN in existing and OSIMG_END in existing:
        a = existing.index(OSIMG_BEGIN)
        b = existing.index(OSIMG_END, a) + len(OSIMG_END)
        return existing[:a] + block.rstrip("\n") + "\n" + existing[b:].lstrip("\n")
    if existing and not existing.endswith("\n"):
        existing += "\n"
    return existing + ("\n" if existing.strip() else "") + block


def _osimg_inspect_drive(device: str) -> dict:
    """What is on `device` after Ventoy's partitions (no root needed):
    {"vtoyefi": bool, "after": [{"node","label","fstype","size"}], "pttype": str}."""
    info = {"vtoyefi": False, "after": [], "pttype": "", "free_bytes": 0}
    try:
        out = subprocess.run(
            ["lsblk", "-J", "-b", "-p", "-o", "NAME,TYPE,LABEL,FSTYPE,SIZE,PTTYPE", device],
            capture_output=True, text=True, timeout=10).stdout
        node = json.loads(out)["blockdevices"][0]
    except Exception:
        return info
    info["pttype"] = node.get("pttype") or ""
    parts = []
    for ch in node.get("children") or []:
        name = os.path.basename(ch["name"])
        try:
            start = int(Path(f"/sys/class/block/{name}/start").read_text())
        except (OSError, ValueError):
            start = 0
        parts.append((start, ch))
    parts.sort(key=lambda t: t[0])
    for _start, ch in parts:                 # lsblk's label/fstype come from udev; ask the device if it has none
        if not ch.get("label"):
            try:
                ch["label"] = subprocess.run(["blkid", "-p", "-o", "value", "-s", "LABEL", ch["name"]],
                                             capture_output=True, text=True, timeout=10).stdout.strip()
            except Exception:
                ignored()
        if not ch.get("fstype"):
            try:
                ch["fstype"] = subprocess.run(["blkid", "-p", "-o", "value", "-s", "TYPE", ch["name"]],
                                              capture_output=True, text=True, timeout=10).stdout.strip()
            except Exception:
                ignored()
    vstart, vsize = None, 0
    for start, ch in parts:
        if (ch.get("label") or "") == "VTOYEFI":
            info["vtoyefi"], vstart, vsize = True, start, int(ch.get("size") or 0)
    if vstart is not None:
        # Everything after VTOYEFI - the space Ventoy's reserve option set aside, whether it
        # is still unallocated or already holds a partition. /sys "start" is in 512-byte units.
        info["free_bytes"] = max(0, int(node.get("size") or 0) - (vstart * 512 + vsize)
                                 - 2 * 1024 * 1024)
        for start, ch in parts:
            if start > vstart:
                info["after"].append({"node": ch["name"], "label": ch.get("label") or "",
                                      "fstype": ch.get("fstype") or "", "size": int(ch.get("size") or 0)})
    return info


def _write_appnd(data_path: str, title: str, label: str, image_name: str) -> None:
    lines = ["# Written by YUMI Py (Install OS image). The presence of this file marks the drive as",
             "# holding a native Linux system after YUMI's partitions, and protects it from being",
             "# erased. Delete the file to lift the protection.",
             f"title={title}", f"label={label}", f"image={image_name}",
             f"installed={time.strftime('%Y-%m-%d %H:%M:%S')}"]
    with open(os.path.join(data_path, "APPND"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


# -- Boot stub: lists the installed OS in the MAIN menu ------------------------
#
# Stock Ventoy only lists real files in its main menu; custom entries
# (ventoy_grub.cfg) live in the F6 menu. PendriveLinux-boot.iso is a tiny boot
# ISO (built by make-boot-stub.sh) whose only job is to start the PendriveLinux
# OS on this same drive (the partition labeled PLX-ROOT after YUMI's partitions).
# It is copied into the drive's organizing folder, where Ventoy lists it like
# any ISO; ventoy.json gives it a friendly name (menu_alias) and an icon
# (menu_class). It is also what "OS first" sets as Ventoy's default image, so
# any key during the countdown shows the normal menu. Without the file
# everything falls back to the F6 entries.
#
# The stub is NOT shipped with YUMI Py. It is downloaded the first time a drive
# needs it (an OS image install, or applying "At boot, open first") and kept in
# YUMI's data folder so later drives get it without another download. A copy in
# YUMI4Linux/YUMIFILES/ (a custom build) is still used in preference.
OSIMG_STUB_SOURCE_NAME = "PendriveLinux-boot.iso"
OSIMG_STUB_DOWNLOAD_URL = "https://pendrivelinux.com/downloads/PendriveLinux-boot.iso"
# Sanity limits for a downloaded stub (the real one is a few MB): anything outside
# them, or without an ISO 9660 signature, is discarded instead of put on the drive.
OSIMG_STUB_MIN_BYTES = 1 * 1024 * 1024
OSIMG_STUB_MAX_BYTES = 256 * 1024 * 1024
# The leading "00" makes Ventoy (which sorts its list by file name) put it first.
OSIMG_STUB_FILE_NAME = "00 PendriveLinux OS (installed).iso"
OSIMG_STUB_ALIAS = "PendriveLinux OS"
# Icon class -> theme/YUMI/icons/<class>.png in the boot menu theme.
OSIMG_STUB_ICON_CLASS = "yumi"
OSIMG_STUB_CLASS_KEY = "PendriveLinux OS (installed)"


class _ScaledQueue:
    """Wraps a job queue so a sub-task that reports 0-100% progress (a download) stays
    inside [lo, hi] of the job's own bar - at the end of an install the bar is already
    at ~99% and must not jump back to 0."""

    def __init__(self, q, lo: int, hi: int):
        self.q, self.lo, self.hi = q, lo, hi

    def put(self, msg, *args, **kwargs):
        if isinstance(msg, dict) and msg.get("type") == "progress":
            pct = msg.get("pct")
            msg = dict(msg)
            msg["pct"] = self.lo if pct is None else self.lo + int(
                (self.hi - self.lo) * max(0, min(100, pct)) / 100)
        self.q.put(msg, *args, **kwargs)


def _osimg_stub_valid(path: Path) -> bool:
    """A plausible boot ISO: sane size and the ISO 9660 "CD001" signature."""
    try:
        size = path.stat().st_size
        if not (OSIMG_STUB_MIN_BYTES <= size <= OSIMG_STUB_MAX_BYTES):
            return False
        with open(path, "rb") as f:
            f.seek(0x8001)
            return f.read(5) == b"CD001"
    except OSError:
        return False


def _osimg_stub_cache_dirs() -> List[Path]:
    """Where a downloaded stub is kept, best first: YUMI's data folder (the user
    folder, or the portable folder), then the temp folder."""
    return [_portable_data_dir() / "cache", Path(tempfile.gettempdir()) / "yumi-py"]


def _osimg_stub_source() -> Optional[Path]:
    """A local, valid copy of PendriveLinux-boot.iso: one shipped in
    YUMI4Linux/YUMIFILES/ (custom builds) or the one downloaded earlier. None if there
    is neither - see _osimg_download_stub()."""
    shipped = YUMIFILES / OSIMG_STUB_SOURCE_NAME
    if shipped.is_file():
        return shipped
    for d in _osimg_stub_cache_dirs():
        cached = d / OSIMG_STUB_SOURCE_NAME
        if cached.is_file() and _osimg_stub_valid(cached):
            return cached
    return None


def _osimg_stub_needs_download(data_path: str) -> bool:
    """True if putting the stub on this drive would have to go to the network: there is
    no local copy and the drive doesn't have one either."""
    return _osimg_stub_source() is None and not _osimg_stub_installed(data_path)


def _osimg_stub_rel_path(data_path: str) -> str:
    """Where Ventoy sees the stub on the drive: /<organizing folder>/<name>.iso"""
    return "/" + yumi_root(Path(data_path)).name + "/" + OSIMG_STUB_FILE_NAME


def _osimg_stub_dest(data_path: str) -> Path:
    return Path(data_path, *_osimg_stub_rel_path(data_path).strip("/").split("/"))


def _osimg_stub_installed(data_path: str) -> bool:
    return _osimg_stub_dest(data_path).is_file()


def _osimg_download_stub(q=None, pct_range: Tuple[int, int] = (99, 99)) -> Optional[Path]:
    """Download PendriveLinux-boot.iso into the cache folder; returns its path, or None
    (after logging why). Uses download_to_file(), so it gets the app's CA-bundle
    handling, and is only renamed into place once it passes _osimg_stub_valid() - a
    dropped connection or an HTML error page never becomes a "stub"."""
    if q is None:
        q = queue.Queue()               # nobody listening: messages are simply dropped
    sq = _ScaledQueue(q, *pct_range)

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    dest = part = None
    for cache in _osimg_stub_cache_dirs():
        try:
            cache.mkdir(parents=True, exist_ok=True)
            probe = cache / (OSIMG_STUB_SOURCE_NAME + ".part")
            with open(probe, "ab"):
                pass
            dest, part = cache / OSIMG_STUB_SOURCE_NAME, probe
            break
        except OSError:
            continue
    if dest is None or part is None:
        log("Could not download the boot stub: there is no writable folder to keep it in.", "warn")
        return None

    log("Downloading the PendriveLinux boot stub (PendriveLinux-boot.iso) ...")
    try:
        try:
            free = shutil.disk_usage(str(dest.parent)).free
        except OSError:
            free = None
        download_to_file(OSIMG_STUB_DOWNLOAD_URL, part, sq, label=OSIMG_STUB_SOURCE_NAME,
                         free_bytes=free)
        if not _osimg_stub_valid(part):
            part.unlink(missing_ok=True)
            raise DownloadError("the downloaded file is not a valid boot ISO")
        os.replace(part, dest)
        log(f"Downloaded the boot stub ({dest.stat().st_size / (1024 * 1024):.1f} MB).", "success")
        return dest
    except (DownloadError, DownloadCancelled, OSError, ValueError, AttributeError) as exc:
        log(f"Could not download the boot stub: {exc}. Check your internet connection; "
            "it will be tried again the next time it is needed.", "warn")
        return None


def _osimg_install_stub(data_path: str, q=None, pct_range: Tuple[int, int] = (99, 99)) -> bool:
    """Make sure the boot stub is on the drive, downloading it first if this machine
    doesn't have it yet. True if the drive has a stub afterwards; False if it doesn't
    (e.g. offline) - callers fall back to the F6 menu."""
    dest = _osimg_stub_dest(data_path)
    src = _osimg_stub_source()
    if src is None:
        if dest.is_file():              # already on the drive from an earlier install
            return True
        src = _osimg_download_stub(q, pct_range)
        if src is None:
            return False
    size = src.stat().st_size
    if dest.is_file() and dest.stat().st_size == size:
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        free = shutil.disk_usage(str(dest.parent)).free
    except OSError:
        free = None
    if free is not None and free < size + (dest.stat().st_size if dest.is_file() else 0) + 1024 * 1024:
        if q is not None:
            q.put({"type": "warn", "text": "Not enough free space on the drive for the boot stub "
                                            f"({size / (1024 * 1024):.1f} MB)."})
        return dest.is_file()
    tmp = dest.with_name(dest.name + ".part")     # not *.iso, so Ventoy never lists a half copy
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            ignored()
    return True


def _osimg_apply_stub_appearance(cfg: dict, data_path: str) -> None:
    """Give the stub a friendly menu name and icon in a ventoy.json dict, replacing
    entries we wrote before and leaving the user's own entries alone."""
    img = _osimg_stub_rel_path(data_path)
    for key, mine in (("menu_alias", lambda e: e.get("image") == img),
                      ("menu_class", lambda e: e.get("key") == OSIMG_STUB_CLASS_KEY)):
        cur = cfg.get(key)
        cur = cur if isinstance(cur, list) else []
        cur = [e for e in cur if not (isinstance(e, dict) and mine(e))]
        if key == "menu_alias":
            cur.append({"image": img, "alias": OSIMG_STUB_ALIAS})
        else:
            cur.append({"key": OSIMG_STUB_CLASS_KEY, "class": OSIMG_STUB_ICON_CLASS})
        cfg[key] = cur


def _osimg_ensure_stub_appearance(data_path: str) -> bool:
    """Write the stub's name/icon into ventoy.json (backed up once). False if the
    file couldn't be read or written; it is then left untouched."""
    path = os.path.join(data_path, "ventoy", "ventoy.json")
    cfg, err = _read_ventoy_json(path)
    if err or cfg is None:
        return False
    try:
        if os.path.exists(path) and not os.path.exists(path + ".yumi-bak"):
            shutil.copyfile(path, path + ".yumi-bak")
        _osimg_apply_stub_appearance(cfg, data_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
    except OSError:
        return False
    return True


def _osimg_add_stub(data_path: str, q: queue.Queue) -> bool:
    """Install-time step: copy the stub and write its name/icon. Never fails the
    install - the OS is still bootable from the F6 menu. True if the stub is in place."""
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})
    try:
        if not _osimg_install_stub(data_path, q):
            log("The boot stub (PendriveLinux-boot.iso) could not be added, so the OS is only listed in "
                "the YUMI F6 menu, not in its main menu. It will be downloaded and added the next time "
                "you press Apply under 'At boot, open first' (needs internet).", "warn")
            return False
        if not _osimg_ensure_stub_appearance(data_path):
            log("The OS was added, but its menu name and icon could not be written to ventoy.json.", "warn")
        return True
    except OSError as exc:
        log(f"Could not copy the boot stub to the drive: {exc}", "warn")
        return False


def _osimg_start_hint(data_path: str) -> str:
    if _osimg_stub_installed(data_path):
        return ("To start it: boot the drive and pick \"PendriveLinux OS\" in the YUMI menu (it is also in the "
                "F6 menu), or use 'At boot, open first' to start it automatically.")
    return "To start it: boot the drive, press F6 in the YUMI menu and pick the entry."


# -- Which menu opens first: the OS entries or the YUMI (Ventoy) menu ----------
#
# Pure stock Ventoy: setting "VTOY_DEFAULT_IMAGE": "F6>0" in ventoy/ventoy.json
# makes Ventoy open its F6 extension menu (the OS entries from
# ventoy/ventoy_grub.cfg) at boot, and VTOY_MENU_TIMEOUT is the countdown before
# the first entry boots. Esc during the countdown drops into the normal Ventoy
# menu. Without the setting the Ventoy menu opens and F6 reaches the OS entries.
# Only ventoy.json is edited (plus a tiny ventoy/yumi_boot.json remembering a
# timeout the user already had), so this works on Windows and Linux alike.
BOOT_FIRST_OS_VALUE = "F6>0"


def _is_our_default(value: str, data_path: str) -> bool:
    """Is a VTOY_DEFAULT_IMAGE value one that set_boot_first() writes?"""
    return value == BOOT_FIRST_OS_VALUE or value == _osimg_stub_rel_path(data_path)


def _read_appnd(data_path: str) -> dict:
    out: dict = {}
    appnd_path = os.path.join(data_path, "APPND")
    if not os.path.isfile(appnd_path):
        return out
    try:
        with open(appnd_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    out[k.strip()] = v.strip()
    except OSError:
        ignored()
    return out


def _has_os_entries(data_path: str) -> bool:
    try:
        with open(os.path.join(data_path, "ventoy", "ventoy_grub.cfg"), encoding="utf-8", errors="replace") as f:
            return OSIMG_BEGIN in f.read()
    except OSError:
        return False


def get_installed_osimage(data_path: str) -> Optional[dict]:
    """What this drive's APPND marker / boot entries say is installed, or None.
    {"title","label","image","installed","has_menu"}; cheap (two small file reads)."""
    if not data_path or not os.path.isdir(data_path):
        return None
    info = _read_appnd(data_path)
    has_menu = _has_os_entries(data_path)
    if not info and not has_menu:
        return None
    return {"title": info.get("title") or "PendriveLinux", "label": info.get("label") or "",
            "image": info.get("image") or "", "installed": info.get("installed") or "",
            "has_menu": has_menu}


def _read_ventoy_json(path: str):
    """(config dict, error text). A missing file is an empty config; one that
    isn't valid JSON is an error (Ventoy would ignore all of it anyway)."""
    if not os.path.exists(path):
        return {}, ""
    try:
        with open(path, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as exc:
        return None, (f"ventoy.json can't be read ({exc}). Fix its syntax first - a "
                      "ventoy.json with errors is ignored, and it won't be modified.")
    if not isinstance(cfg, dict):
        return None, "ventoy.json doesn't contain a JSON object, so it won't be modified."
    return cfg, ""


def get_boot_first(data_path: str) -> dict:
    """{"mode": "os"|"yumi"|"custom", "timeout": int|None, "has_os": bool, "error": str}."""
    info = {"mode": "yumi", "timeout": None, "has_os": _has_os_entries(data_path), "error": ""}
    cfg, err = _read_ventoy_json(os.path.join(data_path, "ventoy", "ventoy.json"))
    if err:
        info["error"] = err
        return info
    control = cfg.get("control") if isinstance(cfg.get("control"), list) else []
    for entry in control:
        if not isinstance(entry, dict):
            continue
        if "VTOY_DEFAULT_IMAGE" in entry:
            v = str(entry["VTOY_DEFAULT_IMAGE"])
            info["mode"] = "os" if _is_our_default(v, data_path) else "custom"
        if "VTOY_MENU_TIMEOUT" in entry:
            try:
                info["timeout"] = int(str(entry["VTOY_MENU_TIMEOUT"]))
            except ValueError:
                pass
    return info


def set_boot_first(data_path: str, mode: str, timeout: int = 5, q=None):
    """Returns (ok, message). mode "os": open the OS entries first with a
    `timeout`-second countdown; "yumi": open the normal Ventoy menu first."""
    if mode not in ("os", "yumi"):
        return False, "Unknown mode."
    try:
        timeout = max(2, min(60, int(timeout)))
    except (TypeError, ValueError):
        return False, "The countdown must be a number of seconds (2-60)."
    vdir = os.path.join(data_path, "ventoy")
    path = os.path.join(vdir, "ventoy.json")
    state_path = os.path.join(vdir, "yumi_boot.json")
    cfg, err = _read_ventoy_json(path)
    if err:
        return False, err
    control = cfg.get("control")
    if control is None:
        control = []
    if not isinstance(control, list):
        return False, "ventoy.json has a 'control' entry that isn't a list, so it won't be modified."

    def find(key):
        return next((i for i, e in enumerate(control) if isinstance(e, dict) and key in e), -1)

    di, ti = find("VTOY_DEFAULT_IMAGE"), find("VTOY_MENU_TIMEOUT")
    cur = str(control[di]["VTOY_DEFAULT_IMAGE"]) if di >= 0 else ""
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}

    if mode == "os":
        if not _has_os_entries(data_path):
            return False, ("There are no OS menu entries on this drive yet - install an OS image first "
                           "(Install OS image), then choose this.")
        if cur and not _is_our_default(cur, data_path):
            return False, (f"ventoy.json already sets its own default image ({cur}). Remove that first, "
                           "or this setting would replace it.")
        try:
            have_stub = _osimg_install_stub(data_path, q, (5, 95)) or _osimg_stub_installed(data_path)
        except OSError:
            have_stub = _osimg_stub_installed(data_path)
        default_value = _osimg_stub_rel_path(data_path) if have_stub else BOOT_FIRST_OS_VALUE
        if di >= 0:
            control[di]["VTOY_DEFAULT_IMAGE"] = default_value
        else:
            control.append({"VTOY_DEFAULT_IMAGE": default_value})
        if not state.get("timeout_ours"):              # remember what was there, once
            state["timeout_prev"] = str(control[ti]["VTOY_MENU_TIMEOUT"]) if ti >= 0 else None
        state["timeout_ours"] = True
        if ti >= 0:
            control[ti]["VTOY_MENU_TIMEOUT"] = str(timeout)
        else:
            control.append({"VTOY_MENU_TIMEOUT": str(timeout)})
        if have_stub:
            msg = (f"Done. The drive starts the OS automatically after {timeout} seconds. Press any key "
                   "during the countdown to stop it and pick something else from the normal menu - the OS "
                   f"is listed there as \"{OSIMG_STUB_FILE_NAME}\".")
        else:
            msg = (f"Done. The OS menu now opens first with a {timeout}-second countdown, then boots its "
                   "first entry. Press Esc during the countdown to get the YUMI menu. (The boot stub, "
                   "PendriveLinux-boot.iso, could not be downloaded, so the OS is only in the F6 menu - "
                   "connect to the internet and press Apply again to add it.)")
    else:
        if cur and not _is_our_default(cur, data_path):
            return True, "The YUMI menu already opens first. (Your own default-image setting was left alone.)"
        if di >= 0:
            control.pop(di)
        ti = find("VTOY_MENU_TIMEOUT")
        if state.get("timeout_ours") and ti >= 0:
            prev = state.get("timeout_prev")
            if prev is None:
                control.pop(ti)
            else:
                control[ti]["VTOY_MENU_TIMEOUT"] = str(prev)
        state = {}
        try:
            if _has_os_entries(data_path):
                _osimg_install_stub(data_path, q, (5, 95))   # keep the OS listed in the main menu in this mode too
        except OSError:
            ignored()
        if _osimg_stub_installed(data_path):
            msg = "Done. The YUMI menu opens first; the OS is listed there and in the F6 menu."
        else:
            msg = "Done. The YUMI menu opens first; press F6 for the OS menu."

    if _osimg_stub_installed(data_path):
        _osimg_apply_stub_appearance(cfg, data_path)
    if control:
        cfg["control"] = control
    else:
        cfg.pop("control", None)
    try:
        os.makedirs(vdir, exist_ok=True)
        if os.path.exists(path) and not os.path.exists(path + ".yumi-bak"):
            shutil.copyfile(path, path + ".yumi-bak")
        if cfg or os.path.exists(path):
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
                f.write("\n")
        if state:
            with open(state_path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(state, f)
        elif os.path.exists(state_path):
            os.unlink(state_path)
    except OSError as exc:
        return False, f"Couldn't write to the drive: {exc}"
    return True, msg


def run_set_boot_first(body: dict, q: queue.Queue):
    """Job form of set_boot_first() (body: data_path, mode, timeout) so the boot stub
    can be downloaded in the background, with progress, instead of freezing the window."""
    if not _guard_volume(body, body.get("data_path", ""), q):
        q.put({"type": "done", "rc": 1})
        return
    ok, msg = set_boot_first(body.get("data_path", ""), body.get("mode", "yumi"),
                             body.get("timeout", 5), q)
    q.put({"type": "success" if ok else "error", "text": msg})
    q.put({"type": "done", "rc": 0 if ok else 1})


def _osimg_script(device: str, image: str, label: str, src_label: str, replace_part: str) -> str:
    """Root bash script: make room after Ventoy's partitions, format it ext4,
    copy the image's root filesystem into it, and neutralize the pieces of
    the system that would otherwise rewrite the disk. Prints lines starting
    with "YUMI-" for the caller to read (see run_osimage_install)."""
    q = json.dumps
    return f"""
set -u
DEV={q(device)}; IMG={q(image)}; WANT_LABEL={q(label)}; SRC_LABEL={q(src_label)}; REPLACE_PART={q(replace_part)}
MNT_SRC=$(mktemp -d /tmp/yumi-osimg-src.XXXXXX); MNT_DST=$(mktemp -d /tmp/yumi-osimg-dst.XXXXXX)
LOOP=""; TMPIMG=""
cleanup() {{
    sync
    mountpoint -q "$MNT_DST" && umount "$MNT_DST"
    mountpoint -q "$MNT_SRC" && umount "$MNT_SRC"
    [ -n "$LOOP" ] && losetup -d "$LOOP" 2>/dev/null
    [ -n "$TMPIMG" ] && rm -f "$TMPIMG"
    rmdir "$MNT_SRC" "$MNT_DST" 2>/dev/null
}}
trap cleanup EXIT
fail() {{ echo "ERROR: $*" >&2; exit 1; }}
settle() {{ command -v udevadm >/dev/null 2>&1 && udevadm settle --timeout=10 2>/dev/null; sleep 1; true; }}
# Labels are read straight from the device (blkid -p), not from udev's database.
lbl() {{ blkid -p -o value -s LABEL "$1" 2>/dev/null; }}
# On a minimal system without udev a new partition can exist in sysfs but have no /dev node yet.
mknode() {{
    local mm; mm=$(cat "/sys/class/block/$1/dev" 2>/dev/null) || return 1
    if [ -b "/dev/$1" ]; then
        # a node that already matches is left alone; a stale one (device numbers changed) is replaced
        [ "$(( 0x$(stat -c %t "/dev/$1") )):$(( 0x$(stat -c %T "/dev/$1") ))" = "$mm" ] && return 0
        rm -f "/dev/$1"
    fi
    mknod "/dev/$1" b "${{mm%%:*}}" "${{mm##*:}}" 2>/dev/null
}}
DISKNAME=$(basename "$(readlink -f "$DEV")")

[ -b "$DEV" ] || fail "$DEV is not a block device."
case "$(lsblk -dno TYPE "$DEV" 2>/dev/null)" in disk|loop) ;; *) fail "$DEV is not a whole disk." ;; esac
VEFI=""
for pf in /sys/class/block/"$DISKNAME"/*/partition; do
    [ -e "$pf" ] || continue
    pn=$(basename "$(dirname "$pf")")
    mknode "$pn"
    [ "$(lbl "/dev/$pn")" = VTOYEFI ] && VEFI=/dev/$pn
done
[ -n "$VEFI" ] || fail "This drive has no YUMI boot (VTOYEFI) partition - prepare it with YUMI first."
VEFI_START=$(cat "/sys/class/block/$(basename "$VEFI")/start")
VEFI_SIZE=$(cat "/sys/class/block/$(basename "$VEFI")/size")
VEFI_END=$((VEFI_START + VEFI_SIZE))
echo "PROGRESS 2"

# --- partitions after YUMI's partitions: reuse / replace one, or make a new one in the free space
AFTER=()
for pf in /sys/class/block/"$DISKNAME"/*/partition; do
    [ -e "$pf" ] || continue
    pn=$(basename "$(dirname "$pf")")
    mknode "$pn"
    [ "$(cat "/sys/class/block/$pn/start")" -gt "$VEFI_START" ] && AFTER+=("/dev/$pn")
done
TARGET=""
if [ ${{#AFTER[@]}} -gt 0 ]; then
    for p in "${{AFTER[@]}}"; do
        [ "$(lbl "$p")" = "$WANT_LABEL" ] && TARGET=$p
    done
    if [ -z "$TARGET" ]; then
        [ ${{#AFTER[@]}} -eq 1 ] || fail "There is more than one partition after YUMI's partitions and none is labeled $WANT_LABEL - not sure which to use."
        TARGET=${{AFTER[0]}}
    fi
    [ "$(readlink -f "$TARGET")" = "$(readlink -f "$REPLACE_PART")" ] || fail "$TARGET already exists but was not confirmed for replacement."
    findmnt -rn -S "$TARGET" >/dev/null && {{ umount "$TARGET" || fail "$TARGET is in use and could not be unmounted."; }}
    TARGET_BYTES=$(blockdev --getsize64 "$TARGET")
else
    START=$(( (VEFI_END + 2047) / 2048 * 2048 ))
    DISK_SECTORS=$(cat "/sys/class/block/$DISKNAME/size")
    PT=$(blkid -p -o value -s PTTYPE "$DEV" 2>/dev/null)
    TAIL=0; [ "$PT" = gpt ] && TAIL=34
    TARGET_BYTES=$(( (DISK_SECTORS - START - TAIL) * 512 ))
    [ "$TARGET_BYTES" -gt 0 ] || TARGET_BYTES=0
fi

# --- the image: unpack if compressed, attach read-only, find its root partition
case "$IMG" in
    *.zst|*.zstd) DEC="zstd -dc" ;;
    *.xz)         DEC="xz -dc" ;;
    *.gz)         DEC="gzip -dc" ;;
    *)            DEC="" ;;
esac
if [ -n "$DEC" ]; then
    command -v "${{DEC%% *}}" >/dev/null 2>&1 || fail "'${{DEC%% *}}' is needed to unpack this image but is not installed."
    TMPIMG=$(mktemp "${{TMPDIR:-/var/tmp}}/yumi-osimg.XXXXXX")
    echo "Unpacking the compressed image (this can take a few minutes) ..."
    # pipefail: without it the pipeline's status is dd's alone, so a truncated/corrupt archive
    # (or a missing decompressor) would look like success and leave a short/empty image.
    ( set -o pipefail; $DEC "$IMG" | dd of="$TMPIMG" bs=4M conv=sparse status=none ) &
    DP=$!
    while kill -0 "$DP" 2>/dev/null; do
        echo "YUMI-UNPACK $(( $(stat -c %s "$TMPIMG" 2>/dev/null || echo 0) / 1048576 ))"
        sleep 2
    done
    wait "$DP" || fail "Could not unpack the image (is the file complete, and is there enough free space in ${{TMPDIR:-/var/tmp}}?)."
    IMG="$TMPIMG"
fi
echo "PROGRESS 8"
LOOP=$(losetup -rfP --show "$IMG") || fail "Could not attach the image file."
settle
# Some kernels/containers don't scan the partitions at attach time: ask again.
ls /sys/class/block/"$(basename "$LOOP")"/*/partition >/dev/null 2>&1 || {{ partprobe "$LOOP" 2>/dev/null || partx -a "$LOOP" 2>/dev/null; settle; }}
ROOTP=""
for pf in /sys/class/block/"$(basename "$LOOP")"/*/partition; do
    [ -e "$pf" ] || continue
    pn=$(basename "$(dirname "$pf")")
    mknode "$pn"
    [ "$(lbl "/dev/$pn")" = "$SRC_LABEL" ] && {{ ROOTP=/dev/$pn; break; }}
done
[ -n "$ROOTP" ] || fail "No partition labeled $SRC_LABEL inside the image - this doesn't look like a PendriveLinux OS image."
mount -o ro "$ROOTP" "$MNT_SRC" || fail "Could not mount the image's root filesystem."
[ -f "$MNT_SRC/etc/os-release" ] || fail "The image's root filesystem has no /etc/os-release."
OSNAME=$(sed -n 's/^PRETTY_NAME=//p' "$MNT_SRC/etc/os-release" | head -n1 | tr -d '"')
USED=$(df -B1 --output=used "$MNT_SRC" | tail -n1 | tr -d ' ')
NEED=$(( USED + USED / 6 + 268435456 ))
echo "Image: ${{OSNAME:-Linux}} - uses $((USED / 1048576)) MB, needs about $((NEED / 1048576)) MB on the drive."
if [ "$TARGET_BYTES" -lt "$NEED" ]; then
    fail "Not enough room: $((TARGET_BYTES / 1048576)) MB available after YUMI's partitions, $((NEED / 1048576)) MB needed. Prepare the drive again with a larger 'Reserve space' (this erases the whole disk)."
fi

# --- never end up with two filesystems labeled the same (the system finds / by label)
# (every block device is probed directly: blkid's cache can remember devices that are gone)
for sysd in /sys/class/block/*; do
    dn=$(basename "$sysd")
    [ -b "/dev/$dn" ] || continue
    case "$dn" in "$(basename "$LOOP")"|"$(basename "$LOOP")"p*) continue ;; esac
    [ "/dev/$dn" = "${{TARGET:-/nonexistent}}" ] && continue
    [ "$(lbl "/dev/$dn")" = "$WANT_LABEL" ] && fail "Another device (/dev/$dn) already has the label $WANT_LABEL - unplug it (or relabel it) first, or the system could boot the wrong one."
done
echo "PROGRESS 10"

if [ -z "$TARGET" ]; then
    echo "Creating a partition in the free space after YUMI's partitions ($((TARGET_BYTES / 1048576)) MB) ..."
    parted -s "$DEV" mkpart primary ext4 "${{START}}s" 100% || fail "Could not create the partition."
    partprobe "$DEV" 2>/dev/null || blockdev --rereadpt "$DEV" 2>/dev/null
    settle
    for pf in /sys/class/block/"$DISKNAME"/*/partition; do
        [ -e "$pf" ] || continue
        pn=$(basename "$(dirname "$pf")")
        [ "$(cat "/sys/class/block/$pn/start")" -ge "$START" ] && {{ mknode "$pn"; TARGET=/dev/$pn; }}
    done
    [ -b "${{TARGET:-}}" ] || fail "The new partition did not appear - unplug and replug the drive and try again."
fi
echo "Formatting $TARGET as ext4 (label $WANT_LABEL) ..."
mke2fs -q -t ext4 -F -m 1 -L "$WANT_LABEL" "$TARGET" || fail "Formatting failed."
mount "$TARGET" "$MNT_DST" || fail "Could not mount the new partition."

echo "Copying the system ..."
if command -v rsync >/dev/null 2>&1; then
    rsync -aHAXx --numeric-ids --info=progress2 --exclude='/boot/efi/*' --exclude='/lost+found' "$MNT_SRC"/ "$MNT_DST"/ || fail "Copying failed."
else
    echo "rsync not found - using tar (no progress shown)"
    (cd "$MNT_SRC" && tar -cf - --one-file-system --numeric-owner --xattrs --acls --exclude=./boot/efi/'*' --exclude=./lost+found .) \\
        | (cd "$MNT_DST" && tar -xpf - --numeric-owner --xattrs --acls) || fail "Copying failed."
fi
echo "PROGRESS 96"

# --- keep the system from rewriting this drive's partition table or boot code
install -d -m 755 "$MNT_DST/var/lib/plx" "$MNT_DST/etc/systemd/system"
: > "$MNT_DST/var/lib/plx/vtoy-mode"                       # plx-sync-esp (grub-install), plx-grow-root, plx-disk-setup all stand down
echo "root partition on a Ventoy drive (installed by YUMI Py)" > "$MNT_DST/var/lib/plx/ventoy-extracted"
rm -f "$MNT_DST/var/lib/plx/disk-setup-pending"
UNIT="$MNT_DST/etc/systemd/system/plx-vtoy-host.service" # would try to unmount the root at shutdown
[ -e "$UNIT" ] && [ ! -L "$UNIT" ] && mv "$UNIT" "$UNIT.yumi-orig"
ln -sf /dev/null "$UNIT"
[ -f "$MNT_DST/etc/fstab" ] && sed -i 's|^\\(LABEL=PLX-EFI[[:space:]].*\\)$|# no EFI system partition on a Ventoy drive: \\1|' "$MNT_DST/etc/fstab"

# --- report what to put in the menu
echo "YUMI-PART $TARGET"
echo "YUMI-OSNAME ${{OSNAME:-Linux}}"
for k in "$MNT_DST"/boot/vmlinuz-*; do
    [ -e "$k" ] || continue
    v=${{k##*/vmlinuz-}}
    [ -e "$MNT_DST/boot/initrd.img-$v" ] && echo "YUMI-KERNEL $v"
done | sort -rV
if [ -L "$MNT_DST/vmlinuz" ] && [ -L "$MNT_DST/initrd.img" ]; then echo "YUMI-SYMLINKS 1"; else echo "YUMI-SYMLINKS 0"; fi
echo "PROGRESS 100"
exit 0
"""


# -- Windows: install an OS image by copying its root partition raw -------------
#
# Windows can't read or write ext4, so nothing is mounted or rsynced here.
# Instead the image's root partition (the one whose ext4 label is PLX-ROOT) is
# copied as raw bytes:
#   1. unpack the image (.zst/.xz/.gz) to a temp file (a plain .img is read in place),
#   2. read its MBR/GPT in plain Python and find the PLX-ROOT partition,
#   3. create a Linux-typed partition of exactly that size after Ventoy's VTOYEFI
#      partition with diskpart (or replace the one from an earlier install),
#   4. write the bytes into it through the partition's device, then read them
#      back and compare a SHA-256,
#   5. write the Ventoy menu entry + APPND marker (plain files on the exFAT partition).
# Nothing inside the copied system can be edited from Windows, so the system has
# to recognise by itself that it lives on a Ventoy drive: the menu entry adds
# plx.ventoy=1 to the kernel command line, and the OS image must contain the
# plx-ventoy-firstboot unit (see OS-side/README.txt). The menu entry uses
# Debian/Ubuntu's /vmlinuz and /initrd.img symlinks, so it follows kernel updates.
OSIMG_WIN_MIB = 1024 * 1024
OSIMG_WIN_CHUNK = 4 * OSIMG_WIN_MIB
OSIMG_WIN_ALIGN = 4096            # pad the last chunk to this (covers 512e and 4Kn disks)
OSIMG_WIN_TAIL = 2 * OSIMG_WIN_MIB  # keep clear of the GPT backup table at the disk's end
OSIMG_EXT_MAGIC = 0xEF53
OSIMG_LINUX_GPT_GUID = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
OSIMG_MBR_LINUX_ID = "83"
OSIMG_WIN_CMDLINE = "plx.ventoy=1"


def _osimg_open_decompressed(src: str):
    """(file-like, cleanup) for a .gz/.xz/.zst/.zstd file."""
    low = src.lower()
    if low.endswith(".gz"):
        import gzip
        f = gzip.open(src, "rb")
        return f, f.close
    if low.endswith(".xz"):
        import lzma
        f = lzma.open(src, "rb")
        return f, f.close
    try:
        import zstandard  # type: ignore
        raw = open(src, "rb")
        rd = zstandard.ZstdDecompressor().stream_reader(raw)

        def _close():
            rd.close()
            raw.close()
        return rd, _close
    except ImportError:
        pass
    exe = shutil.which("zstd")
    if not exe:
        for cand in (BASE_DIR / "YUMI4Windows" / "tools" / "zstd.exe", BASE_DIR / "zstd.exe"):
            if cand.is_file():
                exe = str(cand)
                break
    if not exe:
        raise RuntimeError("Unpacking .zst needs the 'zstandard' Python module (pip install zstandard) "
                           "or zstd.exe next to YUMI Py.")
    proc = _popen([exe, "-dc", src], stdout=subprocess.PIPE)

    def _close():
        try:
            proc.stdout.close()
        finally:
            proc.wait()
    return proc.stdout, _close


def _osimg_prepare_image(src: str, tmp_dir: str, progress: Callable[[str], None]) -> str:
    """Path of a raw .img for `src` (unpacked into tmp_dir when it is compressed)."""
    if not src.lower().endswith((".gz", ".xz", ".zst", ".zstd")):
        return src
    out = os.path.join(tmp_dir, "os-image.img")
    fobj, close = _osimg_open_decompressed(src)
    done = 0
    try:
        with open(out, "wb") as dst:
            while True:
                buf = fobj.read(OSIMG_WIN_CHUNK)
                if not buf:
                    break
                dst.write(buf)
                done += len(buf)
                progress(f"Unpacking the image ... {done // OSIMG_WIN_MIB} MB")
    finally:
        close()
    return out


def _osimg_read_at(f, off: int, n: int) -> bytes:
    f.seek(off)
    return f.read(n)


def _osimg_image_partitions(f) -> List[Tuple[int, int]]:
    """(start_bytes, size_bytes) of every partition in a disk image (GPT, else MBR)."""
    for ss in (512, 4096):
        hdr = _osimg_read_at(f, ss, 92)
        if hdr[:8] == b"EFI PART":
            entries_lba = struct.unpack_from("<Q", hdr, 72)[0]
            count = struct.unpack_from("<I", hdr, 80)[0]
            esize = struct.unpack_from("<I", hdr, 84)[0]
            raw = _osimg_read_at(f, entries_lba * ss, count * esize)
            out = []
            for i in range(count):
                e = raw[i * esize:(i + 1) * esize]
                if len(e) < 48 or e[:16] == b"\0" * 16:
                    continue
                first, last = struct.unpack_from("<QQ", e, 32)
                if last >= first:
                    out.append((first * ss, (last - first + 1) * ss))
            return out
    mbr = _osimg_read_at(f, 0, 512)
    out = []
    if mbr[510:512] == b"\x55\xaa":
        for i in range(4):
            e = mbr[446 + 16 * i:446 + 16 * (i + 1)]
            lba, sectors = struct.unpack_from("<II", e, 8)
            if sectors and e[4] not in (0x00, 0x05, 0x0F, 0x85, 0xEE):
                out.append((lba * 512, sectors * 512))
    return out


def _osimg_ext_label_from_sb(sb: bytes) -> Optional[str]:
    """Volume label from a 264-byte ext superblock slice, or None if it isn't ext2/3/4."""
    if len(sb) < 264 or struct.unpack_from("<H", sb, 0x38)[0] != OSIMG_EXT_MAGIC:
        return None
    return sb[0x78:0x88].split(b"\0")[0].decode("utf-8", "replace")


def _osimg_find_root_partition(img_path: str, label: str) -> Optional[Tuple[int, int]]:
    with open(img_path, "rb") as f:
        for start, size in _osimg_image_partitions(f):
            if _osimg_ext_label_from_sb(_osimg_read_at(f, start + 1024, 264)) == label:
                return start, size
    return None


def _osimg_win_disk_path(disk_num: int) -> str:
    return rf"\\.\PhysicalDrive{int(disk_num)}"


def _osimg_win_parse_layout(payload: dict) -> dict:
    """Normalise Get-Disk/Get-Partition JSON into
    {"style","size","partitions":[{"number","offset","size"}] sorted by offset}."""
    parts = payload.get("Partitions") or []
    if isinstance(parts, dict):
        parts = [parts]
    norm = [{"number": int(p.get("PartitionNumber")), "offset": int(p.get("Offset")),
             "size": int(p.get("Size"))} for p in parts]
    norm.sort(key=lambda p: p["offset"])
    return {"style": str(payload.get("Style") or ""), "size": int(payload.get("Size") or 0),
            "partitions": norm}


def _osimg_win_layout(disk_num: int) -> dict:
    n = int(disk_num)
    script = (f"$d = Get-Disk -Number {n}; "
              f"$p = Get-Partition -DiskNumber {n} | Select-Object PartitionNumber,Offset,Size; "
              "[pscustomobject]@{Style=$d.PartitionStyle.ToString();Size=$d.Size;Partitions=@($p)} "
              "| ConvertTo-Json -Depth 4 -Compress")
    out = _check_output(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                        text=True, errors="replace", timeout=30).strip()
    payload = json.loads(out) if out else None
    if not isinstance(payload, dict):
        raise RuntimeError(f"Could not read the layout of Disk {n}.")
    return _osimg_win_parse_layout(payload)


def _osimg_win_read_raw(disk_num: int, offset: int, length: int) -> bytes:
    """Read `length` bytes (sector-aligned `offset`/`length`) from the physical disk."""
    h = _Win32RawHandle(_osimg_win_disk_path(disk_num), writable=False)
    try:
        h.seek(offset)
        return h.read(length)
    finally:
        h.close()


def _osimg_win_find_vtoyefi(disk_num: int, layout: dict) -> Optional[dict]:
    """The Ventoy EFI partition: 16-128 MB, with the label VTOYEFI in its FAT boot sector."""
    for p in reversed(layout["partitions"]):
        if 16 * OSIMG_WIN_MIB <= p["size"] <= 128 * OSIMG_WIN_MIB:
            try:
                sec = _osimg_win_read_raw(disk_num, p["offset"], OSIMG_WIN_ALIGN)
            except OSError:
                continue
            if b"VTOYEFI" in sec[:128]:
                return p
    return None


# The OS Image tab is only offered on a YUMI drive that was prepared with at least 6 GB of
# reserved space (Ventoy's reserve option; the "Reserve space (GB)" box is GB x 1024 MiB).
# A little slack is allowed for partition alignment and the GPT backup table at the disk's end,
# so a drive reserved at exactly 6 GB isn't rejected by a few MiB.
OSIMG_MIN_RESERVED_BYTES = 6 * 1024 ** 3 - 128 * 1024 ** 2


def _osimg_reserved_bytes(d: dict) -> int:
    """Bytes available after Ventoy's partitions on the drive `d` (the space reserved when it was
    prepared - unallocated or already in use), or 0 if it isn't a YUMI/Ventoy drive or can't be
    read. Does disk I/O (lsblk / PowerShell) - call it from a worker thread."""
    try:
        if IS_WINDOWS:
            disk_num = d.get("disk_num")
            if not (d.get("has_ventoy") and str(disk_num).isdigit()):
                return 0
            layout = _osimg_win_layout(int(disk_num))
            efi = _osimg_win_find_vtoyefi(int(disk_num), layout)
            if efi is None and not _is_admin():
                # Reading VTOYEFI's label needs Administrator. Without it, fall back to Ventoy's
                # fixed layout (data partition, then a small EFI partition) so the tab can still
                # be offered; the installer itself re-checks with raw reads before writing.
                parts = layout["partitions"]
                if len(parts) >= 2 and 16 * OSIMG_WIN_MIB <= parts[1]["size"] <= 128 * OSIMG_WIN_MIB:
                    efi = parts[1]
            if efi is None:
                return 0
            return max(0, layout["size"] - (efi["offset"] + efi["size"]) - OSIMG_WIN_TAIL)
        device = d.get("device") or ""
        if not device.startswith("/dev/"):
            return 0
        return int(_osimg_inspect_drive(device).get("free_bytes", 0))
    except Exception:
        return 0


def _osimg_inspect_drive_windows(disk_num: int) -> dict:
    """Windows counterpart of _osimg_inspect_drive: {"vtoyefi", "after": [{"node","label",
    "fstype","size"}], "pttype", "free_bytes"}. "node" is the Windows partition number
    as a string; ext4 labels are read straight from each partition's superblock."""
    info = {"vtoyefi": False, "after": [], "pttype": "", "free_bytes": 0}
    try:
        layout = _osimg_win_layout(disk_num)
        info["pttype"] = layout["style"].lower()
        efi = _osimg_win_find_vtoyefi(disk_num, layout)
    except Exception:
        return info
    if not efi:
        return info
    info["vtoyefi"] = True
    efi_end = efi["offset"] + efi["size"]
    for p in layout["partitions"]:
        if p["offset"] <= efi["offset"]:
            continue
        label, fstype = "", ""
        try:
            sec = _osimg_win_read_raw(disk_num, p["offset"], 2 * OSIMG_WIN_ALIGN)   # superblock is at +1024
            lab = _osimg_ext_label_from_sb(sec[1024:1024 + 264])
            if lab is not None:
                fstype, label = "ext4", lab
        except OSError:
            ignored()
        info["after"].append({"node": str(p["number"]), "label": label, "fstype": fstype, "size": p["size"]})
    info["free_bytes"] = max(0, layout["size"] - efi_end - OSIMG_WIN_TAIL)
    return info


def _osimg_win_diskpart(lines: List[str], log) -> int:
    fd, path = tempfile.mkstemp(suffix=".txt", prefix="yumi-dp-")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write("\n".join(lines) + "\n")
        proc = _run(["diskpart", "/s", path], capture_output=True, text=True, timeout=180)
        for ln in (proc.stdout or "").splitlines():
            if ln.strip():
                log(ln.strip())
        return proc.returncode
    finally:
        try:
            os.remove(path)
        except OSError:
            ignored()


def _osimg_win_open_target(disk_num: int, part: dict, log, wait: int = 20):
    """(handle, base) for the new partition: its own device (offsets start at 0), else the
    physical disk with `base` = the partition's byte offset."""
    ppath = rf"\\?\GLOBALROOT\Device\Harddisk{int(disk_num)}\Partition{part['number']}"
    last = None
    for _ in range(wait):
        try:
            return _Win32RawHandle(ppath, writable=True), 0
        except OSError as exc:
            last = exc
            time.sleep(1)
    log(f"Could not open the partition device ({last}); using the physical disk instead.", "warn")
    return _Win32RawHandle(_osimg_win_disk_path(disk_num), writable=True), part["offset"]


def _osimg_win_write(h, base: int, img: str, start: int, size: int, progress) -> str:
    """Copy [start, start+size) of the image to the target at `base`; returns its sha256."""
    import hashlib
    hs = hashlib.sha256()
    done = 0
    h.seek(base)
    with open(img, "rb") as f:
        f.seek(start)
        while done < size:
            buf = f.read(min(OSIMG_WIN_CHUNK, size - done))
            if not buf:
                raise OSError("The image ended early.")
            hs.update(buf)
            done += len(buf)
            pad = (-len(buf)) % OSIMG_WIN_ALIGN
            h.write(buf + b"\0" * pad if pad else buf)
            progress(done, size)
    h.flush()
    return hs.hexdigest()


def _osimg_win_verify(h, base: int, size: int, want: str, progress) -> bool:
    import hashlib
    hs = hashlib.sha256()
    done = 0
    h.seek(base)
    while done < size:
        n = min(OSIMG_WIN_CHUNK, size - done)
        buf = h.read(n + (-n) % OSIMG_WIN_ALIGN)[:n]
        if len(buf) < n:
            return False
        hs.update(buf)
        done += n
        progress(done, size)
    return hs.hexdigest() == want


def _osimg_write_menu(data_path: str, image: str, label: str, q: queue.Queue, extra_cmdline: str) -> bool:
    """Write the OS entries into ventoy/ventoy_grub.cfg + the APPND marker. The entries use
    the /vmlinuz and /initrd.img symlinks (the Windows copy can't be inspected for kernels)."""
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})
    try:
        cfg_dir = os.path.join(data_path, "ventoy")
        os.makedirs(cfg_dir, exist_ok=True)
        cfg = os.path.join(cfg_dir, "ventoy_grub.cfg")
        try:
            with open(cfg, encoding="utf-8", errors="replace") as f:
                existing = f.read()
        except OSError:
            existing = ""
        block = _osimg_grub_block("PendriveLinux", label, [], True, extra_cmdline)
        with open(cfg, "w", encoding="utf-8", newline="\n") as f:
            f.write(_osimg_merge_cfg(existing, block))
        _write_appnd(data_path, "PendriveLinux", label, os.path.basename(image))
    except OSError as exc:
        log(f"The system was copied, but writing the boot menu entry failed: {exc}", "error")
        return False
    _osimg_add_stub(data_path, q)
    return True


def _run_osimage_install_windows(body: dict, q: queue.Queue):
    """body: disk_num, data_path (e.g. "E:\\\\"), image, label, replace_part ("" or the number of
    the partition after Ventoy's the user agreed to erase), expected_serial."""
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    def prog(pct, text=""):
        q.put({"type": "progress", "pct": int(pct), "label": text, "text": ""})

    def done(rc):
        q.put({"type": "done", "rc": rc})

    try:
        disk = int(body.get("disk_num"))
    except (TypeError, ValueError):
        log("Could not tell which physical disk this is.", "error"); done(1); return
    data_path = str(body.get("data_path", ""))
    image = body.get("image", "")
    label = body.get("label") or OSIMG_DEFAULT_LABEL
    replace = str(body.get("replace_part") or "")

    if not _is_admin():
        log("Administrator rights are required - restart YUMI Py as Administrator.", "error"); done(1); return
    if _guard_job_target(body, q, disk_num=disk, erase=False) is None:
        return
    if str(disk) in _windows_protected_disk_nums():
        log(f"Disk {disk} is the system disk or the drive this app runs from - refusing to touch it.",
            "error"); done(1); return
    if not (image and os.path.isfile(image)):
        log("Image file not found.", "error"); done(1); return
    if not (data_path and os.path.isdir(data_path)):
        log("The drive's main partition isn't available.", "error"); done(1); return
    serial = body.get("expected_serial", "")
    if serial:
        ident = _windows_disk_identity_by_index(disk)
        if ident is None or (ident["serial"] and ident["serial"] != serial):
            log("Disk numbering has shifted since you confirmed - refresh the drive list and try again.",
                "error"); done(1); return
    if _windows_disk_num_map().get(os.path.abspath(image)[:2].upper()) == str(disk):
        log("The image file is stored on the drive you're installing to. A partition is created and "
            "written on that disk, so the image must be somewhere else.", "error"); done(1); return

    tmp = tempfile.mkdtemp(prefix="yumi-osimg-")
    new = None
    try:
        log(f"Preparing {os.path.basename(image)} ...")
        try:
            img = _osimg_prepare_image(image, tmp, lambda m: prog(5, m))
        except Exception as exc:
            log(f"Could not unpack the image: {exc}", "error"); done(1); return
        root = _osimg_find_root_partition(img, OSIMG_DEFAULT_LABEL)
        if not root:
            log(f"No partition labeled {OSIMG_DEFAULT_LABEL} inside the image - this doesn't look like a "
                "PendriveLinux OS image.", "error"); done(1); return
        r_start, r_size = root
        log(f"Root partition in the image: {r_size // OSIMG_WIN_MIB} MB.")
        prog(10, "Checking the drive")

        layout = _osimg_win_layout(disk)
        efi = _osimg_win_find_vtoyefi(disk, layout)
        if not efi:
            log("This disk has no YUMI boot (VTOYEFI) partition - prepare it with YUMI first.", "error")
            done(1); return
        efi_end = efi["offset"] + efi["size"]
        after = [p for p in layout["partitions"] if p["offset"] > efi["offset"]]
        if after and (len(after) != 1 or not replace or str(after[0]["number"]) != replace):
            log("A partition after YUMI's partitions already exists and wasn't confirmed for replacement "
                "(or there is more than one) - nothing was changed.", "error"); done(1); return
        new_offset = (efi_end + OSIMG_WIN_MIB - 1) // OSIMG_WIN_MIB * OSIMG_WIN_MIB
        free = layout["size"] - new_offset - OSIMG_WIN_TAIL
        if free < r_size:
            log(f"Not enough room: {max(free, 0) // OSIMG_WIN_MIB} MB free after YUMI's partitions, "
                f"{r_size // OSIMG_WIN_MIB} MB needed. Prepare the drive again with a larger "
                "'Reserve space' (this erases the whole disk).", "error"); done(1); return

        # (re)create the partition, sized to the image's root partition
        size_mb = (r_size + OSIMG_WIN_MIB - 1) // OSIMG_WIN_MIB
        ptype = OSIMG_LINUX_GPT_GUID if layout["style"].upper() == "GPT" else OSIMG_MBR_LINUX_ID
        script = [f"select disk {disk}"]
        if after:
            script += [f"select partition {replace}", "delete partition override"]
        script += [f"create partition primary offset={new_offset // 1024} size={size_mb}",
                   f"set id={ptype} override"]
        log("Creating the partition ...")
        prog(12, "Creating the partition")
        rc = _osimg_win_diskpart(script, log)
        time.sleep(2)
        for p in _osimg_win_layout(disk)["partitions"]:
            if p["offset"] > efi["offset"] and p["size"] >= r_size:
                new = p
        if rc != 0 or not new:
            log("diskpart could not create the partition (see messages above).", "error"); done(1); return

        # write, then read back through a fresh handle and compare
        h, base = _osimg_win_open_target(disk, new, log)
        try:
            h.ioctl(_FSCTL_LOCK_VOLUME)          # a failure is fine: nothing is mounted there
            h.ioctl(_FSCTL_DISMOUNT_VOLUME)
            log("Copying the system (this can take a while) ...")
            want = _osimg_win_write(h, base, img, r_start, r_size,
                                    lambda d, t: prog(15 + 75 * d / t, f"Copying the system ... {int(100 * d / t)}%"))
        finally:
            h.close()
        log("Verifying what was written ...")
        h, base = _osimg_win_open_target(disk, new, log)
        try:
            ok = _osimg_win_verify(h, base, r_size, want,
                                   lambda d, t: prog(90 + 9 * d / t, f"Verifying ... {int(100 * d / t)}%"))
        finally:
            h.close()
        if not ok:
            log("Verification failed - the data read back does not match. The new partition is not usable; "
                "try again (or use a different USB port or stick).", "error"); done(1); return
    except Exception as exc:
        log(f"OS image install failed: {type(exc).__name__}: {exc}", "error"); done(1); return
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    log("Finishing up: writing the boot menu entry ...")
    if not _osimg_write_menu(data_path, image, label, q, OSIMG_WIN_CMDLINE):
        done(1); return
    log(f"Installed PendriveLinux on Disk {disk}, partition {new['number']}.", "success")
    log(_osimg_start_hint(data_path), "success")
    log("The OS image must contain the plx-ventoy-firstboot unit (OS-side folder) - a Windows install can't edit "
        "files inside the system, so the system switches off its own disk tools itself at boot.", "log")
    log("An APPND file was added to the drive's main partition: it protects the drive from being erased "
        "(delete it to lift that).", "log")
    done(0)


def run_osimage_install(body: dict, q: queue.Queue):
    """Install a Linux OS image onto a Ventoy drive (see the block comment
    above OSIMG_BEGIN). body: device (whole disk), data_path (mounted Ventoy
    data partition), image, label, replace_part (an existing partition after
    Ventoy's that the user agreed to erase, or "")."""
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    def done(rc):
        q.put({"type": "done", "rc": rc})

    device = body.get("device", "")
    data_path = body.get("data_path", "")
    image = body.get("image", "")
    label = body.get("label") or OSIMG_DEFAULT_LABEL
    if IS_WINDOWS:
        _run_osimage_install_windows(body, q); return
    if _device_is_boot_backing(device):
        log(f"{device} is the drive this system is running from - refusing to touch it.", "error"); done(1); return
    if _guard_job_target(body, q, device=device, erase=False) is None:
        return
    if not (image and os.path.isfile(image)):
        log("Image file not found.", "error"); done(1); return
    if not (data_path and os.path.isdir(data_path)):
        log("The drive's main partition isn't mounted - mount it (open the drive in your file manager) and try again.",
            "error"); done(1); return
    if not os.access(data_path, os.W_OK):
        log("The drive's main partition isn't writable.", "error"); done(1); return

    res = {"kernels": [], "symlinks": False, "osname": "", "part": ""}

    def on_line(line: str):
        line = line.strip()
        if not line:
            return
        m = re.match(r"PROGRESS (\d+)$", line)
        if m:
            q.put({"type": "progress", "pct": int(m.group(1)), "text": ""}); return
        if line.startswith("YUMI-UNPACK "):
            q.put({"type": "progress", "pct": 5,
                   "label": f"Unpacking the image ... {line.split(' ', 1)[1]} MB", "text": ""}); return
        if line.startswith("YUMI-KERNEL "):
            res["kernels"].append(line.split(" ", 1)[1]); return
        if line.startswith("YUMI-SYMLINKS "):
            res["symlinks"] = line.endswith("1"); return
        if line.startswith("YUMI-OSNAME "):
            res["osname"] = line.split(" ", 1)[1]; return
        if line.startswith("YUMI-PART "):
            res["part"] = line.split(" ", 1)[1]; return
        m = re.search(r"(\d+)%", line)
        if m and "xfr#" in line:               # rsync --info=progress2
            q.put({"type": "progress", "pct": 10 + int(int(m.group(1)) * 0.85), "text": ""}); return
        q.put({"type": "error" if line.startswith("ERROR:") else "log", "text": line})

    log(f"Installing {os.path.basename(image)} after YUMI's partitions on {device} ...")
    rc = sudo_script(_inject_linux_guard(
                         _osimg_script(device, image, label, OSIMG_DEFAULT_LABEL, body.get("replace_part", "")),
                         device, body.get("fingerprint")),
                     q, line_callback=on_line)
    if rc != 0:
        log("The OS image was not installed (see messages above). Your YUMI partitions and files were not touched.",
            "error")
        done(rc or 1); return

    if not res["kernels"] and not res["symlinks"]:
        log("The system was copied, but no kernel (/boot/vmlinuz-* with a matching initrd.img-*) was found in it, "
            "so no YUMI menu entry could be made.", "error")
        done(1); return
    try:
        title = res["osname"] or "Linux"
        cfg_dir = os.path.join(data_path, "ventoy")
        os.makedirs(cfg_dir, exist_ok=True)
        cfg = os.path.join(cfg_dir, "ventoy_grub.cfg")
        try:
            with open(cfg, encoding="utf-8", errors="replace") as f:
                existing = f.read()
        except OSError:
            existing = ""
        block = _osimg_grub_block(title, label, res["kernels"], res["symlinks"])
        with open(cfg, "w", encoding="utf-8", newline="\n") as f:
            f.write(_osimg_merge_cfg(existing, block))
        _write_appnd(data_path, title, label, os.path.basename(image))
        _osimg_add_stub(data_path, q)
        try:
            os.sync()
        except Exception:
            ignored()
    except OSError as exc:
        log(f"The system was copied, but writing the boot menu entry failed: {exc}", "error")
        done(1); return
    log(f"Installed {title} on {res['part']}.", "success")
    log(_osimg_start_hint(data_path), "success")
    log("An APPND file was added to the drive's main partition: it protects the drive from being erased "
        "(delete it to lift that).", "log")
    done(0)


def run_wipe(body: dict, q: queue.Queue):
    device       = body.get("device", "")
    dry_run      = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    tracker = JobTracker(
        "wipe_drive",
        q,
        target=str(device),
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def _finish_wipe(rc_val: int, err_msg: str = ""):
        if rc_val == 0:
            tracker.transition(JobPhase.COMPLETED, err_msg or "Wipe completed")
        elif rc_val == 2:
            tracker.transition(JobPhase.CANCELLED, err_msg or "Cancelled")
        else:
            log(recovery_guidance("wipe_drive", "failed", details=err_msg,
                                  irreversible_reached=tracker.irreversible_reached), "warn")
            tracker.transition(JobPhase.FAILED, err_msg or f"Exited {rc_val}")
        q.put({"type": "done", "rc": rc_val})

    tracker.transition(JobPhase.VALIDATING, "Validating wipe target safety and capacity")
    if cancel_event is not None and cancel_event.is_set():
        return _finish_wipe(2, err_msg="Cancelled before wipe")

    if not IS_WINDOWS and _device_is_boot_backing(device):
        msg = f"{device} is the drive this system is running from - refusing to touch it."
        q.put({"type": "error", "text": msg})
        return _finish_wipe(1, err_msg=msg)

    if IS_WINDOWS:
        drive_letter = device.replace("/", "").replace("\\", "").rstrip()
        if not drive_letter.endswith(":"):
            drive_letter += ":"
        letter_only = drive_letter[0]
        label = _safe_diskpart_label(body.get("label", "YUMI"), body.get("fs", "exFAT"))
        fs    = _safe_diskpart_fs(body.get("fs", "exFAT"))

        live_fp = _guard_job_target(body, q, letter=drive_letter, erase=True)
        if live_fp is None:
            return _finish_wipe(1, err_msg="Drive target identity check failed")
        cap_ok, cap_msg = validate_device_capacity(
            0, fingerprint_size_bytes(live_fp), min_target_bytes=64 * 1024 * 1024, operation="Wipe Drive"
        )
        if not cap_ok:
            log(cap_msg, "error")
            return _finish_wipe(1, err_msg=cap_msg)
        disk_num = int(live_fp["disk"])
        log(f"Wipe target: {drive_letter} = {_describe_target(live_fp)}")

        if dry_run:
            plan = [
                f"Target: {drive_letter} = {_describe_target(live_fp)}",
                f"diskpart: select disk {disk_num}; clean; convert mbr; create partition primary; active",
                f"diskpart: format fs={fs} quick label={label}; assign letter={letter_only}",
            ]
            q.put({"type": "dry_run", "operation": "wipe_drive", "recoverable": False, "plan": plan})
            for ln in plan:
                log(f"[DRY RUN] {ln}")
            log(recovery_guidance("wipe_drive", "dry_run"))
            return _finish_wipe(0, err_msg="Dry-run validated")

        # Split into two diskpart scripts rather than one, with a wait in
        # between - see _wait_for_disk_volume for why: running "format"
        # in the same script right after "create partition primary" hits
        # a real (and widely-reported, not app-specific) diskpart race
        # where the new partition's volume isn't registered with Windows'
        # volume manager yet, so "format" fails with "There is no volume
        # selected" even though the partition itself was created fine.
        # diskpart's own scripting language has no wait/sleep command, so
        # the pause has to happen here in Python, between two separate
        # diskpart invocations, rather than as a line in the script.
        create_lines = [
            f"sel disk {disk_num}",
            "clean",
            "convert mbr",
            "create partition primary",
            "active",
            "exit",
        ]
        format_lines = [
            f"sel disk {disk_num}",
            "sel partition 1",
            f'format fs={fs} quick label="{label}"',
            f"assign letter={letter_only}",
            "exit",
        ]

        def _run_diskpart_script(lines, max_attempts=3):
            """Write `lines` to a temp .txt and run `diskpart /S` against
            it, retrying (with backoff) on exit codes _diskpart_rc_hint
            marks as worth retrying. Returns the final exit code."""
            fd_, tmp_path_ = tempfile.mkstemp(suffix=".txt", prefix="yumiparts-")
            try:
                with os.fdopen(fd_, "w", newline="") as f_:
                    f_.write("\r\n".join(lines) + "\r\n")
                rc_ = 1
                for attempt in range(1, max_attempts + 1):
                    proc = _popen(
                        ["diskpart", "/S", tmp_path_],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, bufsize=1)
                    _t_dp = time.time()
                    for line in proc.stdout:
                        stripped = line.rstrip()
                        if stripped:
                            q.put({"type": "log",
                                   "text": f"[+{time.time() - _t_dp:4.1f}s] {stripped}"})
                    proc.wait()
                    rc_ = proc.returncode
                    if rc_ == 0:
                        return 0
                    hint, retryable = _diskpart_rc_hint(rc_)
                    if retryable and attempt < max_attempts:
                        log(f"{hint} (attempt {attempt}/{max_attempts})", "warn")
                        time.sleep(3)
                        continue
                    log(hint, "error")
                    return rc_
                return rc_
            finally:
                try:
                    os.unlink(tmp_path_)
                except OSError:
                    ignored()

        log(f"Running diskpart on Disk {disk_num} (letter {letter_only}:) ...")
        log("WARNING: EVERYTHING ON THE WHOLE DISK WILL BE ERASED, " + ERASE_ALSO.upper() + ".", "warn")
        # Lock and dismount the volume before diskpart touches the disk -
        # mirrors _prepare_disk_for_raw_write, which already does this for
        # raw writes on removable media because Explorer, antivirus, or
        # Search indexing can be holding a handle on the volume right after
        # it mounts, and diskpart's own open for "clean" can't get an
        # exclusive lock over that. Without this, "clean" was failing with
        # a plain Access is denied and no automatic way to recover short of
        # the user manually closing whatever had it open.
        #
        # Lock+dismount only to knock out stale handles (Explorer/AV/Search),
        # then RELEASE the lock before diskpart starts. Holding it open
        # while diskpart ran made diskpart's own "clean" wait on our handle
        # (it has to lock those same volumes) - a multi-second stall right
        # after the diskpart banner. The volume is already dismounted, so
        # nothing is left holding it; if "clean" still fails (e.g. Access
        # denied because something re-opened the volume), retry once with
        # the lock held.
        vol_lock = _win32_lock_and_dismount_letter(drive_letter, q)
        if vol_lock is not None:
            vol_lock.close()
            vol_lock = None
        def _still_target(after_clean: bool) -> bool:
            # diskpart selects the disk by NUMBER - prove that number is still the
            # confirmed disk right before each script runs.
            exp = _physical_fp(live_fp) if after_clean else body.get("fingerprint")
            ok_, why_, _ = _check_target(exp, disk_num=disk_num, erase=not after_clean)
            if not ok_:
                log(why_, "error")
            return ok_

        try:
            tracker.transition(JobPhase.PREPARING, "Locking volume and reconfirming target")
            if not _still_target(False):
                return _finish_wipe(1, err_msg="Pre-clean identity reconfirmation failed")
            tracker.mark_irreversible()
            tracker.transition(JobPhase.EXECUTING, f"Cleaning and formatting Disk {disk_num} as {fs}")
            rc = _run_diskpart_script(create_lines) if _still_target(False) else 1
            if rc != 0 and _still_target(False):
                log("diskpart could not clean the disk - retrying with the "
                    "volume held locked ...", "warn")
                vol_lock = _win32_lock_and_dismount_letter(drive_letter, q)
                rc = _run_diskpart_script(create_lines)
            if rc == 0:
                if not _wait_for_disk_volume(disk_num):
                    log("Windows hasn't registered the new partition's "
                        "volume yet - proceeding anyway.", "warn")
                if vol_lock is not None:   # must not block format either
                    vol_lock.close()
                    vol_lock = None
                rc = _run_diskpart_script(format_lines) if _still_target(True) else 1
            if rc == 0:
                tracker.transition(JobPhase.VERIFYING, "Validating post-format partition layout")
                post_layout = _windows_partition_layout(disk_num)
                ok_lay, why_lay = validate_partition_layout(
                    post_layout,
                    expected_min_partitions=1,
                )
                if not ok_lay:
                    log(why_lay, "error")
                    rc = 1
                else:
                    log(f"Drive wiped, formatted as {fs}, and partition layout verified.", "success")
            _finish_wipe(rc)
        finally:
            if vol_lock is not None:
                vol_lock.close()
        return

    # Linux path
    if not device:
        log("No device specified.", "error")
        return _finish_wipe(1, err_msg="No device specified")
    live_fp = _guard_job_target(body, q, device=device, erase=True)
    if live_fp is None:
        return _finish_wipe(1, err_msg="Drive target identity check failed")
    cap_ok, cap_msg = validate_device_capacity(
        0, fingerprint_size_bytes(live_fp), min_target_bytes=64 * 1024 * 1024, operation="Wipe Drive"
    )
    if not cap_ok:
        log(cap_msg, "error")
        return _finish_wipe(1, err_msg=cap_msg)
    log(f"Wipe target: {_describe_target(live_fp)}")
    if dry_run:
        plan = [
            f"Target: {_describe_target(live_fp)}",
            f"wipefs -a {device}; parted -s {device} mklabel msdos mkpart primary 1MiB 100%",
            f"mkfs.exfat on first partition with label {body.get('label', 'YUMI')}",
        ]
        q.put({"type": "dry_run", "operation": "wipe_drive", "recoverable": False, "plan": plan})
        for ln in plan:
            log(f"[DRY RUN] {ln}")
        log(recovery_guidance("wipe_drive", "dry_run"))
        return _finish_wipe(0, err_msg="Dry-run validated")

    qdev   = shlex.quote(str(device))
    label  = _safe_diskpart_label(body.get("label", "YUMI"), "EXFAT")
    qlabel = shlex.quote(label)
    script = f"""\
set -uo pipefail
DEV={qdev}
fail() {{ echo "ERROR: $*" >&2; exit 1; }}

# ── Unmount all partitions (covers sda1, nvme0n1p1, mmcblk0p1) ───────────────
echo "Unmounting $DEV partitions ..."
for ATTEMPT in 1 2 3; do
    MOUNTED=$(lsblk -nrpo NAME,MOUNTPOINT "$DEV" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1}}')
    [ -z "$MOUNTED" ] && break
    for PART in $MOUNTED; do umount "$PART" 2>/dev/null || true; done
    sleep 1
done
STILL=$(lsblk -nrpo NAME,MOUNTPOINT "$DEV" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1" -> "$2}}')
if [ -n "$STILL" ]; then
    echo "$STILL" >&2
    fail "Could not unmount all partitions on $DEV. Close programs using it and try again."
fi

# ── Wipe existing partition table / filesystem signatures ─────────────────────
echo "Wiping partition table on $DEV ..."
if command -v wipefs >/dev/null 2>&1; then
    wipefs -a "$DEV" 2>&1 || fail "wipefs failed on $DEV."
else
    dd if=/dev/zero of="$DEV" bs=1M count=1 conv=fsync 2>/dev/null || fail "Failed wiping start of $DEV."
    SIZE=$(blockdev --getsize64 "$DEV" 2>/dev/null || echo 0)
    if [ "$SIZE" -gt 2097152 ]; then
        dd if=/dev/zero of="$DEV" bs=1M count=1 seek=$(( SIZE/1048576 - 1 )) conv=fsync 2>/dev/null || fail "Failed wiping end of $DEV."
    fi
fi

# ── Create new MBR partition table with a single primary partition ────────────
echo "Creating new MBR partition table ..."
if command -v parted >/dev/null 2>&1; then
    parted -s "$DEV" mklabel msdos mkpart primary 1MiB 100% 2>&1 || fail "parted failed on $DEV."
elif command -v fdisk >/dev/null 2>&1; then
    printf 'o\\nn\\np\\n1\\n\\n\\nw\\n' | fdisk "$DEV" 2>&1 || fail "fdisk failed on $DEV."
else
    fail "Neither parted nor fdisk found."
fi

partprobe "$DEV" 2>/dev/null || blockdev --rereadpt "$DEV" 2>/dev/null || true
udevadm settle --timeout=10 2>/dev/null || true
sleep 2

# ── Locate the new partition (sda→sda1, nvme0n1→nvme0n1p1, mmcblk0→mmcblk0p1)
PART=""
for CANDIDATE in "${{DEV}}1" "${{DEV}}p1"; do
    [ -b "$CANDIDATE" ] && PART="$CANDIDATE" && break
done
if [ -z "$PART" ]; then
    fail "Could not find partition on $DEV after partitioning."
fi
echo "Partition: $PART"

# ── Format as exFAT ──────────────────────────────────────────────────────────
echo "Formatting $PART as exFAT (label: {label}) ..."
if command -v mkfs.exfat >/dev/null 2>&1; then
    mkfs.exfat -n {qlabel} "$PART" 2>&1 || fail "mkfs.exfat failed on $PART."
elif command -v mkexfatfs >/dev/null 2>&1; then
    mkexfatfs -n {qlabel} "$PART" 2>&1 || fail "mkexfatfs failed on $PART."
else
    echo "ERROR: mkfs.exfat not found. Install exfatprogs or exfat-utils:" >&2
    echo "  Ubuntu/Debian: sudo apt install exfatprogs" >&2
    echo "  Fedora:        sudo dnf install exfatprogs" >&2
    echo "  Arch:          sudo pacman -S exfatprogs" >&2
    exit 1
fi

echo "Drive wiped and formatted as exFAT."
"""
    tracker.transition(JobPhase.PREPARING, "Preparing root wipe script")
    if _guard_job_target(body, q, device=device, erase=True) is None:
        return _finish_wipe(1, err_msg="Pre-execution identity reconfirmation failed")
    tracker.mark_irreversible()
    tracker.transition(JobPhase.EXECUTING, f"Wiping and formatting {device}")
    script = _inject_linux_guard(script, device, body.get("fingerprint"))
    rc = sudo_script(script, q)
    if rc == 0:
        tracker.transition(JobPhase.VERIFYING, "Validating post-wipe partition layout")
        post_lay = _linux_partition_layout(device)
        ok_lay, why_lay = validate_partition_layout(post_lay, expected_min_partitions=1)
        if not ok_lay:
            log(why_lay, "error")
            rc = 1
    _finish_wipe(rc)


# Everything defined here, for yumi_gui's star import (names a failed
# optional import never bound are left out).
__all__ = [_n for _n in (
    '_ask_sudo_password',
    '_find_ventoy2disk',
    '_INSTALL_IMAGE_NAMES',
    '_find_install_image',
    '_inner_isos',
    'run_vhd_install',
    'run_install',
    '_ENTRY_LOCK',
    '_finalize_install_entry',
    'run_download_iso',
    'run_download_portableemu',
    'DownloadError',
    'DownloadCancelled',
    '_WINDOWS_ILLEGAL_CHARS',
    'filename_from_url',
    'download_to_file',
    'run_remove',
    'RESERVE_FS_CHOICES',
    '_windows_format_reserved_space',
    '_linux_format_reserved_space_script',
    'run_prepare',
    'OSIMG_BEGIN',
    'OSIMG_END',
    '_osimg_clean',
    '_osimg_grub_block',
    '_osimg_merge_cfg',
    '_osimg_inspect_drive',
    '_write_appnd',
    'OSIMG_STUB_SOURCE_NAME',
    'OSIMG_STUB_DOWNLOAD_URL',
    'OSIMG_STUB_MIN_BYTES',
    'OSIMG_STUB_MAX_BYTES',
    'OSIMG_STUB_FILE_NAME',
    'OSIMG_STUB_ALIAS',
    'OSIMG_STUB_ICON_CLASS',
    'OSIMG_STUB_CLASS_KEY',
    '_ScaledQueue',
    '_osimg_stub_valid',
    '_osimg_stub_cache_dirs',
    '_osimg_stub_source',
    '_osimg_stub_needs_download',
    '_osimg_stub_rel_path',
    '_osimg_stub_dest',
    '_osimg_stub_installed',
    '_osimg_download_stub',
    '_osimg_install_stub',
    '_osimg_apply_stub_appearance',
    '_osimg_ensure_stub_appearance',
    '_osimg_add_stub',
    '_osimg_start_hint',
    'BOOT_FIRST_OS_VALUE',
    '_is_our_default',
    '_read_appnd',
    '_has_os_entries',
    'get_installed_osimage',
    '_read_ventoy_json',
    'get_boot_first',
    'set_boot_first',
    'run_set_boot_first',
    '_osimg_script',
    'OSIMG_WIN_MIB',
    'OSIMG_WIN_CHUNK',
    'OSIMG_WIN_ALIGN',
    'OSIMG_WIN_TAIL',
    'OSIMG_EXT_MAGIC',
    'OSIMG_LINUX_GPT_GUID',
    'OSIMG_MBR_LINUX_ID',
    'OSIMG_WIN_CMDLINE',
    '_osimg_open_decompressed',
    '_osimg_prepare_image',
    '_osimg_read_at',
    '_osimg_image_partitions',
    '_osimg_ext_label_from_sb',
    '_osimg_find_root_partition',
    '_osimg_win_disk_path',
    '_osimg_win_parse_layout',
    '_osimg_win_layout',
    '_osimg_win_read_raw',
    '_osimg_win_find_vtoyefi',
    'OSIMG_MIN_RESERVED_BYTES',
    '_osimg_reserved_bytes',
    '_osimg_inspect_drive_windows',
    '_osimg_win_diskpart',
    '_osimg_win_open_target',
    '_osimg_win_write',
    '_osimg_win_verify',
    '_osimg_write_menu',
    '_run_osimage_install_windows',
    'run_osimage_install',
    'run_wipe',
) if _n in globals()]
