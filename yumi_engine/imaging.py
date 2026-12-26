"""YUMI Py engine - Backup / restore / clone (raw drive imaging).

Split out of yumi_gui.py (1.1.16) so the build compiles several
smaller modules in parallel. Code is unchanged; yumi_gui re-exports every
name, so yumi_gui.<name> still works.
"""
import errno
import hmac
import struct
import zipfile
import zlib
from .errlog import ignored
from .job_state import (  # noqa: F401
    JobPhase,
    JobTracker,
    fingerprint_size_bytes,
    recovery_guidance,
    validate_device_capacity,
)
from .core import (  # noqa: F401
    BASE_DIR,
    Dict,
    IS_WINDOWS,
    List,
    Optional,
    Path,
    Tuple,
    _check_output,
    _popen,
    _run,
    hashlib,
    json,
    os,
    queue,
    re,
    secrets,
    shlex,
    shutil,
    subprocess,
    sudo_script,
    tempfile,
    threading,
    time,
    uuid,
)
from .winraw import (  # noqa: F401
    _Win32RawHandle,
    _handle_query_identity,
    _handle_query_length,
)
from .drives import (  # noqa: F401
    _check_target,
    _describe_target,
    _device_is_boot_backing,
    _guard_job_target,
    _inject_linux_guard,
    _linux_partition_layout,
    _physical_fp,
    _windows_disk_identity_by_index,
    _windows_letter_fstype,
    _windows_partition_layout,
    _windows_volume_info_win32,
    drive_root,
    is_elevated,
    yumi_root,
)


# ═════════════════════════════════════════════════════════════════════════
# SECTION 8: BACKUP / RESTORE / CLONE (raw drive imaging) & WIN32 RAW I/O
# ═════════════════════════════════════════════════════════════════════════
# ── Backup / Restore / Clone (full raw drive image) ────────────────────────────
#
# All three are a straight sector-for-sector copy of the *whole physical
# disk*, not just the data partition - that's deliberate: it's what "complete
# copy" means here. Partition table, bootloader, EFI partition, YUMI/Ventoy
# partition, everything comes along for free because a raw copy doesn't know
# or care about partition boundaries; it just reads/writes bytes. Restoring
# an image later recreates the disk exactly as it was, byte-for-byte.
#
# Linux uses the system's own `dd` (via the existing sudo/pkexec elevation
# flow) - it's on virtually every distro by default, so there's nothing to
# gain by replacing it. Windows does NOT bundle a separate dd.exe for this;
# instead _raw_block_copy() below does the sector copy with plain Python
# open()/read()/write() against \\.\PhysicalDriveN, since the app already
# runs elevated on Windows (see main()'s startup admin-relaunch) and Python's
# own file I/O on a device path talks straight to the same Win32
# CreateFile/ReadFile/WriteFile calls any raw-imaging tool would use.

def _format_eta(seconds: float) -> str:
    """Format a seconds count as a short human string ('45s', '3m 12s',
    '1h 05m'), or '' for a nonsensical/negative/NaN input."""
    if seconds != seconds or seconds < 0:  # NaN guard
        return ""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


class _TransferRate:
    """Smoothed throughput for a streaming transfer. Only counts bytes moved
    in *this* session (pass the resume offset as start_bytes), so a resumed
    download doesn't report an absurd speed/ETA, and uses an exponential
    moving average so the ETA doesn't jitter chunk to chunk."""
    def __init__(self, start_bytes: int = 0):
        self._t = time.monotonic()
        self._b = start_bytes
        self.rate = 0.0  # bytes/sec, 0.0 until there's enough data

    def update(self, done_bytes: int) -> float:
        now = time.monotonic()
        dt = now - self._t
        if dt >= 0.5:
            inst = (done_bytes - self._b) / dt
            self.rate = inst if self.rate == 0.0 else 0.3 * inst + 0.7 * self.rate
            self._t, self._b = now, done_bytes
        return self.rate


def _transfer_label(prefix: str, done: int, total: int, rate_bps: float) -> str:
    """'name ... 512/4096 MB (38 MB/s, 1m 34s left)'. Omits the speed until
    one is known and the ETA when the total size is unknown."""
    mb = 1024 * 1024
    size = f"{done // mb}/{total // mb} MB" if total else f"{done // mb} MB"
    if rate_bps <= 0:
        return f"{prefix} ... {size}"
    speed = f"{rate_bps / mb:.1f}" if rate_bps < 10 * mb else f"{rate_bps / mb:.0f}"
    eta = ""
    if total and total > done:
        e = _format_eta((total - done) / rate_bps)
        eta = f", {e} left" if e else ""
    return f"{prefix} ... {size} ({speed} MB/s{eta})"


def _fmt_size(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


def _not_enough_space(dest_dir: Path, need: int, replacing: int = 0) -> str:
    """'' if the drive has room for `need` bytes (minus a file that is about to be
    overwritten), else a user-facing error. Never blocks on a check that itself
    fails (e.g. a filesystem that can't report free space)."""
    try:
        free = shutil.disk_usage(str(dest_dir)).free
    except Exception:
        return ""
    need = max(0, need - replacing)
    if free >= need:
        return ""
    return (f"Not enough free space on the drive: {_fmt_size(need)} needed, "
            f"{_fmt_size(free)} free. Remove something first (Manage Installed tab).")


FAT32_MAX_FILE_BYTES = (4 * 1024 * 1024 * 1024) - 1  # 4,294,967,295 bytes (4 GiB - 1)
FAT32_FS_NAMES = frozenset(("FAT32", "FAT", "VFAT", "MSDOS"))


def _dest_fs_type(dest_path: Path) -> str:
    """Best-effort uppercase filesystem name ('FAT32', 'EXFAT', 'NTFS', 'VFAT', ...)
    for `dest_path`, or '' if unknown."""
    try:
        p = Path(dest_path)
    except Exception:
        return ""
    if IS_WINDOWS:
        drv = p.drive
        if len(drv) >= 2 and drv[1] == ":" and drv[0].isalpha():
            fs_type, _, _ = _windows_volume_info_win32(drv)
            if not fs_type:
                fs_type = _windows_letter_fstype(drv[:2])
            return (fs_type or "").strip().upper()
        try:
            anchor = p.resolve().anchor
        except Exception:
            anchor = drv
        if anchor and len(anchor) >= 2 and anchor[1] == ":" and anchor[0].isalpha():
            fs_type, _, _ = _windows_volume_info_win32(anchor)
            if not fs_type:
                fs_type = _windows_letter_fstype(anchor[:2])
            return (fs_type or "").strip().upper()
        return ""
    info = _linux_mount_info(p)
    return (info[1] or "").strip().upper() if info else ""


def _is_fat32_fs(dest_path: Path) -> bool:
    """True when `dest_path` resides on a FAT/FAT32/VFAT filesystem subject to
    the 4 GiB - 1 (4,294,967,295 byte) single-file size limit."""
    return _dest_fs_type(dest_path) in FAT32_FS_NAMES


def _fat32_file_limit_error(dest_dir: Path, file_bytes: int, label: str = "This file",
                            persist_mb: int = 0) -> str:
    """Return a clear user-facing error if `file_bytes` or the requested
    persistence file exceeds FAT32's 4 GiB - 1 single-file limit on `dest_dir`,
    or '' if allowed / non-FAT32."""
    if not _is_fat32_fs(dest_dir):
        return ""
    if file_bytes > FAT32_MAX_FILE_BYTES:
        return (
            f"FAT32 filesystem limit: {label} ({_fmt_size(file_bytes)}) exceeds FAT32's 4 GB "
            f"(4 GiB - 1) maximum single-file size. Format or prepare the drive as exFAT or NTFS "
            f"(Prepare Drive / Drive Tools) to copy files larger than 4 GB."
        )
    if persist_mb > 0 and persist_mb * 1024 * 1024 > FAT32_MAX_FILE_BYTES:
        return (
            f"FAT32 filesystem limit: Persistence file ({persist_mb} MB) exceeds FAT32's 4 GB "
            f"(4 GiB - 1) maximum single-file size. Set persistence under 4096 MB (e.g. 3584 MB), "
            f"or format or prepare the drive as exFAT or NTFS."
        )
    return ""


# Also captures dd's own transfer rate ("... copied, 12.3 s, 98.4 MB/s") so
# our progress label can show throughput and an ETA instead of just bytes -
# dd already computed the rate, no reason to make the user do the math.
_DD_BYTES_RE    = re.compile(r"^\s*(\d+)\s+bytes\b")
_DD_PROGRESS_RE = re.compile(
    r"^\s*(\d+)\s+bytes\b.*copied,\s*[\d.]+\s*s,\s*([\d.]+)\s*([kKmMgG]?)B/s")

def _make_dd_progress_callback(q: queue.Queue, total_bytes: int,
                                label_prefix: str = "Copying",
                                pct_range: Tuple[int, int] = (0, 100)):
    """line_callback for sudo_script() that turns GNU dd's status=progress
    lines ("1234567890 bytes ... copied, 12 s, 98 MB/s") into proper
    {"type": "progress"} messages instead of raw log text, computing a
    percentage against a known total size plus a rate/ETA using dd's own
    reported throughput. Lines that don't match dd's progress format are
    just logged as-is.

    pct_range lets a caller confine this dd's share of the bar to a
    sub-range (e.g. (0, 90)) instead of the full 0-100%, for scripts that
    run dd as just one step among several - see
    _make_persistence_progress_callback() for why that matters."""
    lo, hi = pct_range
    def callback(line: str):
        m = _DD_PROGRESS_RE.match(line)
        rate_bps = 0.0
        if m:
            copied = int(m.group(1))
            unit_mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}
            rate_bps = float(m.group(2)) * unit_mult.get(m.group(3).upper(), 1)
        else:
            m2 = _DD_BYTES_RE.match(line)
            if not m2:
                if line.strip():
                    q.put({"type": "log", "text": line})
                return
            copied = int(m2.group(1))
        done_mb  = copied // (1024 * 1024)
        rate_str = f" ({rate_bps / (1024*1024):.0f} MB/s)" if rate_bps else ""
        if total_bytes > 0:
            frac = max(0.0, min(1.0, copied / total_bytes))
            pct  = lo + int(frac * (hi - lo))
            total_mb = total_bytes // (1024 * 1024)
            eta_str = ""
            if rate_bps:
                eta_str = f", {_format_eta((total_bytes - copied) / rate_bps)} left"
            q.put({"type": "progress", "pct": pct,
                   "label": f"{label_prefix} ... {done_mb}/{total_mb} MB{rate_str}{eta_str}"})
        else:
            q.put({"type": "progress", "pct": lo,
                   "label": f"{label_prefix} ... {done_mb} MB{rate_str}"})
    return callback


# mke2fs, when its stdout isn't a real terminal (as here - we capture it
# through a pipe), skips its fancy in-place spinner and just prints one
# plain "<stage>: done" line per stage - no byte-level or percentage
# progress is available from it at all, unlike dd. So these stages just
# advance the bar by a fixed step each, rather than tracking real progress
# within a stage.
_MKE2FS_STAGES = (
    "Allocating group tables",
    "Writing inode tables",
    "Creating journal",
    "Writing superblocks and filesystem accounting information",
)
_MKE2FS_STAGE_RE = re.compile(
    r"^(" + "|".join(re.escape(s) for s in _MKE2FS_STAGES) + r")\b.*\bdone\b",
    re.IGNORECASE)


def _make_persistence_progress_callback(q: queue.Queue, total_bytes: int,
                                         label_prefix: str = "Creating persistence file"):
    """line_callback for sudo_script() covering the whole Linux persistence
    pipeline (dd zero-fill, then mke2fs) in one pass, as a single bar that
    only ever moves forward.

    dd's byte-accurate progress is scaled into 0-90% of the bar via
    _make_dd_progress_callback's pct_range. mke2fs's four stage-completion
    lines fill the remaining 90-100% in fixed 2.5%-wide steps, since
    mke2fs itself gives no finer-grained progress to work with here.
    Confining dd to 0-90% (rather than letting it reach 100% and then
    having mke2fs's stages restart from 90%) is what keeps the bar
    monotonic - dd finishing at 100% and then formatting appearing to
    "rewind" to 90% would look like the operation had gone backwards.
    """
    dd_cb = _make_dd_progress_callback(q, total_bytes, label_prefix, pct_range=(0, 90))
    stage_count = [0]
    def callback(line: str):
        if _DD_PROGRESS_RE.match(line) or _DD_BYTES_RE.match(line):
            dd_cb(line)
            return
        stripped = line.strip()
        if _MKE2FS_STAGE_RE.match(stripped):
            stage_count[0] = min(stage_count[0] + 1, len(_MKE2FS_STAGES))
            pct = 90 + int(stage_count[0] / len(_MKE2FS_STAGES) * 10)
            q.put({"type": "progress", "pct": pct,
                   "label": f"Formatting as ext4 ... step {stage_count[0]}/{len(_MKE2FS_STAGES)}"})
            return
        if stripped:
            q.put({"type": "log", "text": line})
    return callback


def _linux_mount_info(drive: Path) -> Optional[Tuple[str, str, str]]:
    """Return (device, fstype, options) for drive's filesystem from
    /proc/mounts, or None if it can't be determined. Matches the longest
    /proc/mounts entry whose mount point is drive or an ancestor of it, so
    this still works if drive_root() ever returns a subdirectory of the
    actual mount point rather than the mount point itself."""
    if IS_WINDOWS:
        return None
    try:
        drive_s = str(drive)
        best_mp, best = "", None
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 4:
                    continue
                dev    = parts[0]
                mp     = parts[1].replace("\\040", " ")
                fstype = parts[2]
                opts   = parts[3]
                if drive_s == mp or drive_s.startswith(mp.rstrip("/") + "/"):
                    if len(mp) > len(best_mp):
                        best_mp, best = mp, (dev, fstype, opts)
        return best
    except OSError:
        return None


# Filesystems with no real per-file Unix ownership - uid=/gid=/fmask=/dmask=
# are baked in at the original mount() call and generally aren't re-applied
# by a plain `mount -o remount`, so these need a full unmount+remount with
# the option baked in from the start, not just a chown.
_NO_OWNER_FILESYSTEMS = ("vfat", "exfat", "ntfs", "ntfs3", "fuseblk")

# Auto Download can run several queued items concurrently (see
# autodl_concurrency_var), and more than one of them can land on the same
# drive at once. Without serializing the elevation/remount path below, two
# threads hitting "needs elevation" for the same drive at the same moment
# would race to umount/mount it out from under each other - one succeeds,
# the other's umount fails with "device busy", surfacing as exactly the
# "prompted for password, then complains it could not remount" sequence.
# One lock per drive (not a single global lock) so unrelated drives are
# never blocked on each other's fixup.
_drive_writable_locks: Dict[str, threading.Lock] = {}
_drive_writable_locks_guard = threading.Lock()


def _get_drive_writable_lock(drive: Path) -> threading.Lock:
    key = str(drive)
    with _drive_writable_locks_guard:
        lock = _drive_writable_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _drive_writable_locks[key] = lock
        return lock


def _ensure_drive_writable(target_dir: Path, drive: Path, q: queue.Queue) -> bool:
    """Preflight check-and-fix for 'can the current user write here?' - call
    this once, before any actual read/write work, from every job function
    that writes under yumi_root(drive): ISO copies/downloads, Installed.txt,
    ventoy.json, persistence files, remove/cleanup, etc.

    Most removable-media mounts (vfat/exFAT via udisks2) are already owned
    by the logged-in user, so this is a fast no-op almost all the time - it
    only prompts for a password on drives where YUMI/ (or an ancestor of it)
    turns out to be unwritable: an ext4-formatted drive that got mounted
    without per-user ownership, or a vfat/exFAT drive mounted without a
    uid=/gid= option at all (which defaults to uid=0/root, not the current
    user - very possible with a manual `mount` or an unusual fstab entry;
    normal desktop auto-mount via udisks2 sets uid= correctly on its own and
    never hits this path).

    Two different fixes are attempted, in order, because "can't write"
    means something different depending on the filesystem:

    1. chown -R the yumi_root(drive) tree to the current user, then a plain
       `remount,rw`. Correct fix on filesystems with real per-file Unix
       ownership (ext4, btrfs, etc), and also covers the simple case of a
       drive that's genuinely just mounted read-only.

    2. If step 1 didn't grant write access AND /proc/mounts reports a
       filesystem type with no real per-file ownership (vfat/exFAT/ntfs),
       do a full unmount + remount at the same mount point with uid=/gid=
       explicitly set to the current user - preserving every other existing
       mount option (fmask, dmask, iocharset, errors, etc), just adding or
       replacing uid=/gid=. This is unmount+mount rather than `-o remount`
       specifically because these drivers generally don't re-apply
       uid=/gid=/fmask=/dmask= on a remount - only a fresh mount() call
       re-parses them.

    Neither of these can fix a drive that's read-only for a *hardware*
    reason (a physical write-protect switch, a failing drive that dropped
    to read-only at the block layer) - both attempts will fail cleanly in
    that case, which is reported accurately rather than blamed on
    "permissions".

    Returns True if target_dir is (now) writable. Returns False if
    elevation was needed and failed or was declined - callers should log
    a done/error message themselves and stop, since the right wording
    ("copy failed", "remove failed", etc.) is context-specific.
    """
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    needs_elevation = False
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        needs_elevation = True

    if not needs_elevation and not os.access(target_dir, os.W_OK):
        needs_elevation = True

    if not needs_elevation:
        return True

    if IS_WINDOWS:
        log(f"Permission denied writing to {target_dir}. "
            "Try running YUMI as Administrator.", "error")
        return False

    lock = _get_drive_writable_lock(drive)
    with lock:
        # Another concurrent job for this same drive (e.g. a second Auto
        # Download item that hit this same "needs elevation" branch a
        # moment earlier) may have already fixed write access while we
        # were waiting for this lock. Recheck before touching mount state
        # at all - critically, before any umount - so two jobs can never
        # both try to remount the same drive.
        if os.access(target_dir, os.W_OK):
            return True

        log("Permission denied - retrying with elevated privileges "
            "(you may be prompted for your password) ...")

        # Captured now, before elevation - inside a root-run script, `id -u`
        # would just report 0, not the actual invoking user.
        uid, gid = os.getuid(), os.getgid()
        root    = yumi_root(drive)
        dir_q   = json.dumps(str(target_dir))
        root_q  = json.dumps(str(root))
        drive_q = json.dumps(str(drive))

        # --- Attempt 1: chown (real-ownership filesystems) + plain remount,rw
        # (covers a simply-read-only mount). Cheap, no unmount needed.
        script = (
            f"mkdir -p {dir_q}\n"
            f"chown -R {uid}:{gid} {root_q} 2>/dev/null || true\n"
            f"mount -o remount,rw {drive_q} 2>/dev/null || true\n"
        )
        rc = sudo_script(script, q)
        if rc != 0:
            log(f"Could not gain write access to {target_dir}.", "error")
            return False

        if os.access(target_dir, os.W_OK):
            return True

        # --- Attempt 2: for vfat/exFAT/ntfs (no real per-file ownership), the
        # above was a no-op - uid=/gid= have to be baked in via a fresh mount,
        # not a remount. Rebuild the mount's existing option string with
        # uid=/gid= added/replaced, keeping everything else (fmask, dmask,
        # iocharset, errors=...) intact.
        info = _linux_mount_info(drive)
        if info and info[1] in _NO_OWNER_FILESYSTEMS:
            device, fstype, opts = info
            kept = [o for o in opts.split(",")
                    if o and not o.startswith(("uid=", "gid=", "ro"))]
            kept += [f"uid={uid}", f"gid={gid}", "rw"]
            new_opts = ",".join(kept)
            log(f"{drive} is {fstype}-formatted and wasn't mounted with a "
                f"uid= option (defaults to root-owned) - remounting with "
                f"uid={uid},gid={gid} ...", "warn")

            dev_q  = json.dumps(device)
            fst_q  = json.dumps(fstype)
            opts_q = json.dumps(new_opts)
            # Plain umount can fail with "target is busy" if something still
            # has an open handle on the drive (a file manager/thumbnailer
            # that auto-opened it, a terminal cd'd into it, etc). Rather than
            # failing outright, print what's holding it open (via fuser, if
            # available - harmless no-op if it isn't installed) so the
            # error is actionable, then fall back to a lazy unmount, which
            # detaches the mount point immediately so the remount below can
            # proceed right away even if the old handle takes a moment to
            # actually release.
            remount_script = (
                f"if ! umount {drive_q} 2>&1; then\n"
                f"  echo 'umount failed - checking what still has it open:'\n"
                f"  fuser -vm {drive_q} 2>&1 || true\n"
                f"  echo 'retrying with a lazy unmount...'\n"
                f"  umount -l {drive_q}\n"
                f"fi\n"
                f"mount -t {fst_q} -o {opts_q} {dev_q} {drive_q}\n"
            )
            rc2 = sudo_script(remount_script, q)
            if rc2 != 0:
                log(f"Could not remount {drive} with the needed options - it "
                    "may be busy (something has a file open on it, or a "
                    "terminal is cd'd into it). Close anything using the "
                    f"drive and try again, or run manually:\n"
                    f"  sudo umount {drive} && sudo mount -t {fstype} "
                    f"-o {new_opts} {device} {drive}", "error")
                return False

        if not os.access(target_dir, os.W_OK):
            still_ro = bool(_linux_mount_info(drive) and
                             "ro" in _linux_mount_info(drive)[2].split(","))
            if still_ro:
                log(f"{drive} is still mounted read-only after trying to fix "
                    "that. This usually means the device itself is hardware "
                    "write-protected - a locked SD card/USB write-protect "
                    "switch, or a drive that dropped to read-only after "
                    "detecting an error - rather than a permissions problem. "
                "Check for a physical write-protect switch, or run "
                "`dmesg | tail` after reconnecting the drive to check for "
                "a hardware error.", "error")
        else:
            log(f"Still no write access to {target_dir} after elevation. "
                "As a workaround, you can run YUMI itself with sudo for "
                "this session.", "error")
        return False
    return True


def _linux_disk_total_bytes(device: str) -> int:
    """Read a whole disk's exact byte size from sysfs (in 512-byte sectors).
    Unprivileged - /sys/class/block/*/size is world-readable - so this works
    without elevation, unlike actually opening the device node for I/O."""
    try:
        name = os.path.basename(device.rstrip("/"))
        size_file = Path(f"/sys/class/block/{name}/size")
        return int(size_file.read_text().strip()) * 512
    except Exception:
        return 0


def _windows_disk_total_bytes(disk_num) -> int:
    """Read a physical disk's exact byte size via Get-CimInstance
    (PowerShell), falling back to the older wmic-based query for older
    Windows builds. Deliberately Win32_DiskDrive (the whole physical
    disk), not Win32_LogicalDisk (a single partition) - a full raw
    backup needs the whole-disk size, which isn't tracked anywhere else
    (list_drives() only records the size of the data partition it
    displays).

    Was wmic-only until this - which fails soft (returns 0) rather than
    raising, so a system missing wmic.exe (removed by default on newer
    Windows builds) wouldn't see an error here, just a raw backup sized
    as 0 bytes."""
    try:
        script = (
            f"(Get-CimInstance Win32_DiskDrive -Filter \"Index={int(disk_num)}\").Size"
        )
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=8,
        ).strip()
        if out:
            return int(out.splitlines()[0].strip())
    except Exception:
        ignored()
    try:
        out = _check_output(
            ["wmic", "diskdrive", "where", f"Index={int(disk_num)}",
             "get", "Size", "/value"],
            text=True, errors="replace", timeout=8,
        )
        m = re.search(r"Size=(\d+)", out)
        return int(m.group(1)) if m else 0
    except Exception:
        return 0


def _is_win_device_path(path: str) -> bool:
    return IS_WINDOWS and str(path).startswith("\\\\.\\")
_FSCTL_LOCK_VOLUME     = 0x00090018
_FSCTL_DISMOUNT_VOLUME = 0x00090020
_IOCTL_DISK_UPDATE_PROPERTIES = 0x00070140


def _open_copy_endpoint(path: str, writable: bool):
    """Open one end of a raw copy - a \\\\.\\PhysicalDriveN / \\\\.\\<letter>:
    device path via _Win32RawHandle, or a plain image file via open(). Image
    file destinations are always freshly created ("wb"); device paths are
    always opened as an existing node (a physical drive/volume always
    exists, there's nothing to "create")."""
    if _is_win_device_path(path):
        return _Win32RawHandle(path, writable=writable)
    return open(path, "wb" if writable else "rb", buffering=0)


def _win32_lock_and_dismount_letter(letter: str, q: queue.Queue,
                                    quiet_missing: bool = False) -> Optional[_Win32RawHandle]:
    """Open \\\\.\\<letter>: and lock+dismount it so Windows will release its
    hold on the underlying physical disk. Returns the open handle - which
    must be kept open, and later closed, to keep the lock held - or None if
    the volume couldn't be opened at all."""
    letter = letter.rstrip("\\")
    if not letter.endswith(":"):
        letter += ":"
    try:
        h = _Win32RawHandle(f"\\\\.\\{letter}", writable=True)
    except OSError as exc:
        if not (quiet_missing and getattr(exc, "winerror", None) in (2, 3, 21)):
            q.put({"type": "log", "text": f"Couldn't open {letter} to dismount it: {exc}"})
        return None
    if not h.ioctl(_FSCTL_LOCK_VOLUME):
        q.put({"type": "log", "text": f"Couldn't lock {letter} - continuing anyway."})
    h.ioctl(_FSCTL_DISMOUNT_VOLUME)
    return h


def _write_all(fdst, data: bytes) -> int:
    """Write every byte of *data* to *fdst*, retrying short writes and failing
    closed if the underlying handle reports 0 bytes written."""
    total = len(data)
    if total == 0:
        return 0
    view = memoryview(data)
    sent = 0
    while sent < total:
        n = fdst.write(view[sent:].tobytes() if sent else data)
        if n is None:
            # File-like mock/wrapper returning None means all bytes accepted.
            return total
        n = int(n)
        if n <= 0:
            raise OSError(f"Short/zero write on raw destination ({sent}/{total} bytes written)")
        sent += n
    return sent


def _open_and_verify_raw_disk_handle(disk_num, expected_serial: str,
                                      expected_gb: float, q: queue.Queue
                                      ) -> Tuple[Optional["_Win32RawHandle"], str]:
    """Open \\\\.\\PhysicalDrive{disk_num} for writing and verify its
    identity through that SAME open handle, rather than by a separate WMI
    query keyed on the disk number (what the fingerprint check in
    _check_target() and the other last-second rechecks do).

    This is the strongest verification available here: once CreateFile
    succeeds, the returned HANDLE stays bound to that specific underlying
    device object for its entire lifetime - nothing that happens to disk
    numbers or drive letters afterward (a drive unplugged/replugged
    elsewhere, WMI/Explorer reassigning something) can make the handle
    silently start referring to a different disk. Re-querying by index
    right before a write only shrinks that race; holding a verified
    handle across the whole write eliminates it, because the handle IS
    the write target from here on - there's no path string left to
    re-resolve.

    Returns (handle, "") on success - caller owns the handle and must
    close it - or (None, reason) on failure, with the handle already
    closed if it was opened at all.
    """
    path = f"\\\\.\\PhysicalDrive{disk_num}"
    try:
        h = _Win32RawHandle(path, writable=True)
    except OSError as exc:
        return None, f"Could not open Disk {disk_num}: {exc}"

    def _fail(reason: str):
        try:
            h.close()
        except Exception:
            ignored()
        return None, reason

    try:
        used_wmi = False
        identity = _handle_query_identity(h)
        length   = _handle_query_length(h)
        if identity is not None and length is not None:
            live_gb = round(length / 1024**3, 1)
        else:
            # This device's driver doesn't support one of the IOCTLs above
            # (uncommon, but some virtual/RAID/card-reader stacks don't) -
            # fall back to the WMI-by-index check used elsewhere rather
            # than silently skipping verification. The handle is still
            # good to write through once this passes.
            used_wmi = True
            q.put({"type": "log", "text": f"Disk {disk_num}: handle-based "
                                            f"identity check unavailable, "
                                            f"falling back to WMI."})
            identity = _windows_disk_identity_by_index(disk_num)
            if identity is None:
                return _fail(f"Could not verify Disk {disk_num} before writing.")
            live_gb = identity.get("size_gb", 0)

        if expected_serial:
            live_serial = (identity.get("serial") or "").strip()
            if not live_serial:
                return _fail(f"Disk {disk_num}'s serial number could not be read "
                             f"back to verify it matches the confirmed drive. "
                             f"Refresh the drive list and try again.")
            if live_serial != expected_serial:
                return _fail(f"Disk {disk_num}'s serial number no longer matches "
                             f"the drive you confirmed - the disk numbering has "
                             f"shifted. Refresh the drive list and try again.")
        if expected_gb:
            if not live_gb:
                return _fail(f"Disk {disk_num}'s capacity could not be read "
                             f"back to verify it matches the confirmed drive. "
                             f"Refresh the drive list and try again.")
            if abs(live_gb - expected_gb) > max(0.5, expected_gb * 0.05):
                return _fail(f"Disk {disk_num} is {live_gb:.1f} GB, but the "
                             f"drive you confirmed was {expected_gb:.1f} GB - "
                             f"the disk numbering appears to have shifted. "
                             f"Refresh the drive list and try again.")
        if used_wmi:
            q.put({"type": "log",
                   "text": f"Disk {disk_num}: verified via WMI "
                           f"({identity.get('model') or 'disk'}, {live_gb:.1f} GB)."})
        return h, ""
    except Exception as exc:
        return _fail(f"Could not verify Disk {disk_num} before writing: {exc}")


# diskpart.exe often exits with the raw HRESULT of whatever Win32 error
# killed the script, rather than a plain 0/1 - e.g. 2147942421 decimal is
# 0x80070015, HRESULT_FROM_WIN32(ERROR_NOT_READY). diskpart's own blanket
# "Try running as Administrator" suggestion is wrong for most of these, so
# map the ones we actually see to accurate guidance. Also marks which are
# worth an automatic retry: ERROR_NOT_READY in particular is very often
# just the drive/card-reader still settling right after being selected,
# and clears up on its own within a couple seconds.
_DISKPART_HRESULT_HINTS = {
    0x80070015: (
        "The drive wasn't ready yet (still settling after being selected - "
        "common with USB card readers). Retrying...",
        True,
    ),
    0x80070005: (
        "Access denied - close any Explorer window, other program, or "
        "backup/antivirus tool that has the drive open, then try again.",
        False,
    ),
    0x80070013: (
        "The drive is write-protected (check for a physical lock switch on "
        "the card/drive, or its adapter).",
        False,
    ),
    0x8007001F: (
        "A device attached to the system is not functioning - try a "
        "different USB port, cable, or card reader.",
        False,
    ),
}

def _diskpart_rc_hint(rc: int) -> Tuple[str, bool]:
    """Returns (message, worth_retrying) for a diskpart.exe exit code.
    Falls back to a generic message for codes not in the table above."""
    entry = _DISKPART_HRESULT_HINTS.get(rc & 0xFFFFFFFF if rc < 0 else rc)
    if entry:
        return entry
    return (f"diskpart exited {rc}.", False)

def _diskpart_set_disk_offline(disk_num, offline: bool, q: queue.Queue) -> int:
    """Take a Windows FIXED physical disk offline (or back online) via
    diskpart. Only used for fixed (non-removable) disks - see
    _prepare_disk_for_raw_write for why.
    """
    diskpart_lines = [f"select disk {disk_num}",
                       "offline disk" if offline else "online disk", "exit"]
    fd, tmp_path = tempfile.mkstemp(suffix=".txt", prefix="yumidiskpart-")
    try:
        with os.fdopen(fd, "w", newline="") as f_:
            f_.write("\r\n".join(diskpart_lines) + "\r\n")
        proc = _run(["diskpart", "/S", tmp_path], capture_output=True,
                    text=True, timeout=60)
        return proc.returncode
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            ignored()


def _prepare_disk_for_raw_write(disk_num, letters: List[str], removable: bool,
                                 q: queue.Queue):
    """Get exclusive raw write access to a disk, using whichever strategy
    actually works for that disk - and this genuinely differs by disk type:

    Fixed disks: locking and dismounting every volume isn't enough - Windows'
    Partition Manager keeps its own exclusive hold at the disk level that
    per-volume locking doesn't release. diskpart's "offline disk" is what
    actually works here.

    Removable disks: Windows' Virtual Disk Service refuses to take removable
    media offline at all (VDS_E_DISK_REMOVEABLE, "The operation is not
    supported on removable media"). Locking and dismounting each volume
    directly - what Win32 Disk Imager, Rufus, and dd-for-Windows all do -
    works fine for removable media instead.

    Returns an opaque token to pass to _release_disk_after_raw_write once
    the raw write is done.
    """
    if not removable and disk_num and str(disk_num).isdigit():
        q.put({"type": "log",
               "text": f"Taking Disk {disk_num} offline to get raw write access ..."})
        off_rc = _diskpart_set_disk_offline(disk_num, True, q)
        if off_rc != 0:
            q.put({"type": "log",
                   "text": f"Could not take Disk {disk_num} offline (diskpart "
                           f"exited {off_rc}) - write may fail with an "
                           "access-denied error."})
        return ("offline", disk_num)

    if letters:
        q.put({"type": "log", "text": f"Dismounting {', '.join(letters)} to get raw write access ..."})
    handles = []
    for letter in letters or []:
        if not letter:
            continue
        h = _win32_lock_and_dismount_letter(letter, q, quiet_missing=True)
        if h is not None:
            handles.append(h)
    return ("locked", handles)


def _release_disk_after_raw_write(token, q: queue.Queue) -> None:
    kind, payload = token
    if kind == "offline":
        disk_num = payload
        q.put({"type": "log", "text": f"Bringing Disk {disk_num} back online ..."})
        _diskpart_set_disk_offline(disk_num, False, q)
    else:
        for h in payload:
            try:
                h.close()
            except Exception:
                ignored()


def _diskpart_clear_readonly(disk_num, q: queue.Queue) -> int:
    """Clear the disk-level read-only attribute via diskpart.

    Windows sometimes marks a disk read-only at the disk level - distinct
    from any per-volume read-only flag - after certain previous operations,
    some card-reader/enclosure drivers, or a Group Policy restriction. When
    that's set, WriteFile to \\\\.\\PhysicalDriveN fails with "Access is
    denied" even once every volume on the disk is locked and dismounted,
    and even from an elevated process. Clearing it is a harmless no-op when
    the flag isn't already set, so this always runs before a raw write to
    be safe - unlike diskpart's "offline disk", "attributes disk clear
    readonly" works fine on removable media too.
    """
    diskpart_lines = [f"select disk {disk_num}",
                       "attributes disk clear readonly", "exit"]
    fd, tmp_path = tempfile.mkstemp(suffix=".txt", prefix="yumireadonly-")
    try:
        with os.fdopen(fd, "w", newline="") as f_:
            f_.write("\r\n".join(diskpart_lines) + "\r\n")
        proc = _run(["diskpart", "/S", tmp_path], capture_output=True,
                    text=True, timeout=30)
        return proc.returncode
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            ignored()


def _wait_for_disk_volume(disk_num, timeout: float = 8.0, interval: float = 0.4) -> bool:
    """Poll until Windows has actually enumerated a volume on this disk, so
    a diskpart 'format' run right after has something to act on.

    diskpart's own "create partition primary" can report success before
    the corresponding volume is registered with the volume manager yet -
    a "format" issued immediately after (even in a later, separate
    diskpart invocation) can then fail with "There is no volume selected"
    purely from that race, not from anything wrong with the partition
    itself. This is a known, widely-reported diskpart timing issue, not
    specific to this app or this disk. See run_wipe, which calls this
    between creating the partition and formatting it.

    Returns True once a volume shows up, or False if the timeout elapses
    first - callers should still attempt the format either way rather
    than wait forever, so diskpart's own error (if any) surfaces normally.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            out = _check_output(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 f"(Get-Partition -DiskNumber {int(disk_num)} "
                 f"-ErrorAction SilentlyContinue | "
                 f"Get-Volume -ErrorAction SilentlyContinue).UniqueId"],
                text=True, errors="replace", timeout=5)
            if out.strip():
                return True
        except Exception:
            ignored()
        time.sleep(interval)
    return False


def _windows_disk_partition_style(disk_num) -> str:
    """Return 'GPT' or 'MBR' for a physical disk via PowerShell's Get-Disk,
    or '' if it can't be determined. Needed because diskpart's "uniqueid
    disk" wants a differently-shaped ID depending on which one it is - an
    8 hex-digit MBR signature vs a full GPT GUID - and passing the wrong
    shape fails outright."""
    try:
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"(Get-Disk -Number {int(disk_num)}).PartitionStyle"],
            text=True, errors="replace", timeout=8,
        )
        style = out.strip().upper()
        return style if style in ("GPT", "MBR") else ""
    except Exception:
        return ""


def _diskpart_regenerate_disk_signature(disk_num, q: queue.Queue) -> int:
    """Give the destination disk a fresh, unique disk signature/GUID via
    diskpart, right after a successful raw write.

    A raw image copy is byte-for-byte, which includes the source drive's
    MBR disk signature (or GPT disk/partition GUIDs). Windows uses that
    signature to track disks in the registry (HKLM\\SYSTEM\\MountedDevices)
    and expects every attached disk to have a unique one - if the
    destination ends up sharing a signature with another disk Windows has
    already seen (most obviously the original source drive, still attached
    right after a Clone, or another drive previously restored from the same
    image), Windows can take the newer one offline, reassign drive letters
    unpredictably, or prompt to initialize it as if unformatted (the "disk
    signature collision" warning in Disk Management).

    Note this needs an *explicit* new ID: diskpart's "uniqueid disk" with
    no ID given only *displays* the disk's current signature, it doesn't
    change it - a bare "uniqueid disk" silently does nothing useful here.
    So a fresh one is generated here instead and passed explicitly, shaped
    to match the disk's actual partition style (an 8 hex-digit signature
    for MBR, a GUID for GPT - the wrong shape is rejected outright). Falls
    back to trying MBR's format if the style can't be determined, since
    that's what this app's own Wipe & Format and most small USB images use.

    Also rescans both before AND after the change via diskpart, AND issues
    IOCTL_DISK_UPDATE_PROPERTIES directly against the physical drive
    afterward. The ID gets written to disk correctly either way - the
    problem is Windows' already-running Partition Manager/PnP layer keeps
    the *old* signature cached in memory once a disk has been "seen", and
    neither writing the new bytes nor diskpart's own "rescan" reliably
    forces it to re-read and notice the change (rescan mostly looks for
    disks/volumes appearing or disappearing, not for a known disk's
    on-disk contents having changed under it). IOCTL_DISK_UPDATE_PROPERTIES
    is the documented way to force that re-read on a specific disk right
    now - it's the same thing that happens automatically on a fresh PnP
    arrival, i.e. exactly what unplugging and replugging the drive was
    forcing the OS to do. Non-fatal if any of this fails - logged as a
    heads-up, not an error; the data on disk is correct regardless.
    """
    style = _windows_disk_partition_style(disk_num)
    if style == "GPT":
        new_id = "{" + str(uuid.uuid4()).upper() + "}"
    else:
        new_id = secrets.token_hex(4).upper()  # 8 hex digits, MBR signature shape

    diskpart_lines = ["rescan", f"select disk {disk_num}",
                       f"uniqueid disk ID={new_id}", "rescan", "exit"]
    fd, tmp_path = tempfile.mkstemp(suffix=".txt", prefix="yumisig-")
    try:
        with os.fdopen(fd, "w", newline="") as f_:
            f_.write("\r\n".join(diskpart_lines) + "\r\n")
        proc = _run(["diskpart", "/S", tmp_path], capture_output=True,
                    text=True, timeout=30)
        rc = proc.returncode
        # If the style guess was wrong (unknown style fell back to MBR but
        # the disk is actually GPT, or vice versa), diskpart rejects the ID
        # shape - retry once with the other shape before giving up.
        if rc != 0 and not style:
            alt_id = ("{" + str(uuid.uuid4()).upper() + "}"
                      if not new_id.startswith("{") else
                      secrets.token_hex(4).upper())
            alt_lines = ["rescan", f"select disk {disk_num}",
                         f"uniqueid disk ID={alt_id}", "rescan", "exit"]
            with open(tmp_path, "w", newline="") as f_:
                f_.write("\r\n".join(alt_lines) + "\r\n")
            proc2 = _run(["diskpart", "/S", tmp_path], capture_output=True,
                        text=True, timeout=30)
            rc = proc2.returncode
        _win32_update_disk_properties(disk_num, q)
        return rc
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            ignored()


def _win32_update_disk_properties(disk_num, q: queue.Queue) -> None:
    """Force Windows to re-read a physical disk's partition table/signature
    from the media right now, via IOCTL_DISK_UPDATE_PROPERTIES - the
    documented way to trigger the same re-read that normally only happens
    on a fresh PnP device arrival (i.e. what unplugging and replugging the
    drive was forcing). Best-effort and silent on failure: called right
    after _diskpart_regenerate_disk_signature, where the on-disk data is
    already correct regardless of whether the OS's live view updates
    immediately or needs a moment/replug to catch up.
    """
    if not IS_WINDOWS or not str(disk_num).isdigit():
        return
    phys = f"\\\\.\\PhysicalDrive{disk_num}"
    try:
        h = _Win32RawHandle(phys, writable=True)
    except OSError:
        return
    try:
        ok = h.ioctl(_IOCTL_DISK_UPDATE_PROPERTIES)
        q.put({"type": "log",
               "text": "Refreshed Windows' view of the disk."
                       if ok else
                       "Couldn't refresh Windows' view of the disk - it may "
                       "still show a signature collision until you unplug "
                       "and replug it."})
    finally:
        h.close()


def _copy_progress_label(copied: int, cap_bytes: int, elapsed: float,
                          label_prefix: str) -> Tuple[int, str]:
    """Shared by _raw_block_copy and _verify_raw_copy - builds the same
    "... X/Y MB (Z MB/s, ETA left)" label from a byte count and elapsed
    wall-clock time, so the copy and verify passes look consistent."""
    done_mb  = copied // (1024 * 1024)
    rate_bps = copied / elapsed if elapsed > 1.0 else 0.0
    rate_str = f" ({rate_bps / (1024*1024):.0f} MB/s)" if rate_bps else ""
    if cap_bytes:
        pct = max(0, min(100, int(copied / cap_bytes * 100)))
        total_mb = cap_bytes // (1024 * 1024)
        eta_str = ""
        if rate_bps:
            eta_str = f", {_format_eta((cap_bytes - copied) / rate_bps)} left"
        return pct, f"{label_prefix} ... {done_mb}/{total_mb} MB{rate_str}{eta_str}"
    return 0, f"{label_prefix} ... {done_mb} MB{rate_str}"


def _raw_block_copy(src_path: str, dst_path: str, q: queue.Queue, *,
                     cap_bytes: int = 0, label_prefix: str = "Copying",
                     block_size: int = 16 * 1024 * 1024,
                     compute_hash: bool = False,
                     cancel_event: Optional[threading.Event] = None,
                     dst_handle=None,
                     defer_head: Optional[bool] = None,
                     ) -> Tuple[int, int, Optional[str]]:
    """Sector-for-sector copy between two raw paths - a physical drive
    (\\\\.\\PhysicalDriveN), a volume (\\\\.\\<letter>:), or a plain image
    file - reporting progress (including a live transfer rate and ETA once
    it's had a second to measure one) to `q` as it goes. This is what backs
    Backup/Restore/Clone on Windows instead of bundling a separate dd.exe.

    `cap_bytes`, if given, stops the copy at that many bytes even if the
    source has more to give - used to avoid overrunning a smaller
    destination drive on restore/clone. The source's own EOF is always
    respected regardless.

    `compute_hash`, if True, hashes every chunk as it's read from the
    source (essentially free - the disk I/O dominates, not the hashing) and
    returns the digest, so a caller doing an opt-in verify pass can re-read
    the destination afterward and compare against this without needing a
    second read of the (possibly much larger, or no-longer-conveniently-
    accessible) source.

    `cancel_event`, if given, is checked after every chunk - if set, the
    copy stops where it is (whatever's been written so far stays written;
    there's no partial-chunk rollback) and returns rc=2 rather than 0/1, so
    the caller can tell "the user stopped this" apart from "this failed".

    `dst_handle`, if given, is an already-open _Win32RawHandle to write
    through instead of opening dst_path fresh - used by Restore/Clone on
    Windows so the handle that was identity-verified right before the
    write (see _open_and_verify_raw_disk_handle) is the SAME handle the
    write actually happens through, with no re-open/re-resolve step - and
    therefore no gap for the disk number to have drifted in - between
    verification and the write itself. Ownership stays with the caller:
    this function will not close a handle it didn't open itself, and
    dst_path is ignored when dst_handle is given.

    `defer_head`, when True (default for raw Windows physical-disk writes),
    defers writing the first chunk (sector 0 / MBR / GPT header) until all
    subsequent sectors have been written so Windows PnP cannot mount a
    newly-written partition mid-copy and reject later WriteFile calls with
    ERROR_ACCESS_DENIED (KB942448).

    Returns (returncode, bytes_copied, hex_digest_or_None). rc is 0 for a
    complete copy, 1 for an error, 2 for a user cancellation.
    """
    hasher = hashlib.sha256() if compute_hash else None
    copied = 0
    planned = 0
    last_pct = -1
    last_emit_t = 0.0
    start_t = time.time()
    fsrc = None
    fdst = dst_handle
    owns_dst = dst_handle is None
    use_defer = ((dst_handle is not None) or _is_win_device_path(dst_path)) if defer_head is None else bool(defer_head)
    reader_thread = None
    stop_reader = threading.Event()
    buf_q: queue.Queue = queue.Queue(maxsize=2)

    next_milestone = 25

    def _emit_progress():
        nonlocal last_pct, last_emit_t, next_milestone
        now = time.time()
        cur_pct = int(copied / cap_bytes * 100) if cap_bytes else 0
        emit = (now - last_emit_t) >= 0.5 or (bool(cap_bytes) and cur_pct != last_pct)
        if emit:
            pct, label = _copy_progress_label(copied, cap_bytes,
                                               now - start_t, label_prefix)
            last_pct, last_emit_t = pct, now
            q.put({"type": "progress", "pct": pct, "label": label})
            if cap_bytes and pct >= next_milestone and next_milestone < 100:
                q.put({"type": "log", "text": label})
                while next_milestone <= pct:
                    next_milestone += 25

    def _next_limit() -> int:
        if not cap_bytes:
            return block_size
        remaining = cap_bytes - planned
        return min(block_size, remaining) if remaining > 0 else 0

    def _start_reader(initial_chunk: Optional[bytes] = None):
        nonlocal reader_thread
        def _produce():
            try:
                if initial_chunk:
                    if hasher is not None:
                        hasher.update(initial_chunk)
                    while not stop_reader.is_set():
                        try:
                            buf_q.put(("data", initial_chunk), timeout=0.2)
                            break
                        except queue.Full:
                            continue
                while not stop_reader.is_set() and (cancel_event is None or not cancel_event.is_set()):
                    nxt = _next_limit()
                    if nxt <= 0:
                        break
                    chunk = fsrc.read(nxt)
                    if not chunk:
                        break
                    planned_add(len(chunk))
                    if hasher is not None:
                        hasher.update(chunk)
                    while not stop_reader.is_set():
                        try:
                            buf_q.put(("data", chunk), timeout=0.2)
                            break
                        except queue.Full:
                            continue
                buf_q.put(("eof", None))
            except Exception as exc:
                try:
                    buf_q.put(("err", exc), timeout=1.0)
                except Exception:
                    pass

        def planned_add(n: int):
            nonlocal planned
            planned += n

        reader_thread = threading.Thread(target=_produce, daemon=True)
        reader_thread.start()

    try:
        size_hint = f" ({cap_bytes / (1024**3):.1f} GB)" if cap_bytes >= 1024**3 else (
            f" ({cap_bytes // (1024 * 1024)} MB)" if cap_bytes >= 1024 * 1024 else ""
        )
        q.put({"type": "log", "text": f"{label_prefix} started{size_hint} ..."})
        fsrc = _open_copy_endpoint(src_path, writable=False)
        if fdst is None:
            fdst = _open_copy_endpoint(dst_path, writable=True)

        first_limit = _next_limit()
        first_chunk = fsrc.read(first_limit) if first_limit > 0 else b""
        if first_chunk:
            planned += len(first_chunk)
            if hasher is not None:
                hasher.update(first_chunk)

        second_chunk = b""
        if first_chunk and use_defer:
            nxt = _next_limit()
            if nxt > 0:
                second_chunk = fsrc.read(nxt)
                if second_chunk:
                    planned += len(second_chunk)

        if first_chunk and use_defer and second_chunk:
            # Skip sector 0..len(first_chunk) until the end so Windows never sees
            # an MBR/GPT partition table and mounts the volume mid-copy.
            fdst.seek(len(first_chunk))
            _start_reader(second_chunk)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    fdst.flush()
                    q.put({"type": "log", "text": f"{label_prefix} cancelled by user."})
                    return 2, copied, None
                kind, payload = buf_q.get()
                if kind == "eof":
                    break
                if kind == "err":
                    raise payload
                copied += _write_all(fdst, payload)
                _emit_progress()
            if cancel_event is not None and cancel_event.is_set():
                fdst.flush()
                q.put({"type": "log", "text": f"{label_prefix} cancelled by user."})
                return 2, copied, None
            fdst.seek(0)
            copied += _write_all(fdst, first_chunk)
            _emit_progress()
        elif first_chunk:
            _start_reader()
            copied += _write_all(fdst, first_chunk)
            _emit_progress()
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    fdst.flush()
                    q.put({"type": "log", "text": f"{label_prefix} cancelled by user."})
                    return 2, copied, None
                kind, payload = buf_q.get()
                if kind == "eof":
                    break
                if kind == "err":
                    raise payload
                copied += _write_all(fdst, payload)
                _emit_progress()
        fdst.flush()
    except Exception as exc:
        q.put({"type": "error", "text": f"{label_prefix} failed: {exc}"})
        return 1, copied, None
    finally:
        stop_reader.set()
        while True:
            try:
                buf_q.get_nowait()
            except queue.Empty:
                break
        if reader_thread is not None and reader_thread.is_alive():
            reader_thread.join(timeout=2.0)
        try:
            if fsrc is not None:
                fsrc.close()
        except Exception:
            ignored()
        if owns_dst and fdst is not None:
            try:
                fdst.close()
            except Exception:
                ignored()
    return 0, copied, (hasher.hexdigest() if hasher is not None else None)


def _verify_raw_copy(path: str, expected_hex: str, total_bytes: int,
                      q: queue.Queue, label_prefix: str = "Verifying",
                      block_size: int = 16 * 1024 * 1024,
                      cancel_event: Optional[threading.Event] = None
                      ) -> Optional[bool]:
    """Re-read `path` (a physical drive, volume, or plain file) and check
    its hash against `expected_hex` - the opt-in verification pass for
    Backup/Restore/Clone. Cheaper than a second full read of the source: the
    source's hash is already computed once, during the original copy (see
    _raw_block_copy's compute_hash), so this only has to read the
    destination back.

    Returns True on a match, False on a mismatch or read error (reported to
    `q` as an error either way), or None if `cancel_event` was set partway
    through - distinct from False so the caller can tell "the user stopped
    this" apart from "this actually failed".
    """
    hasher = hashlib.sha256()
    copied = 0
    last_pct = -1
    last_emit_t = 0.0
    start_t = time.time()
    f = None
    try:
        f = _open_copy_endpoint(path, writable=False)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                q.put({"type": "log", "text": f"{label_prefix} cancelled by user."})
                return None
            to_read = block_size
            if total_bytes:
                remaining = total_bytes - copied
                if remaining <= 0:
                    break
                to_read = min(block_size, remaining)
            chunk = f.read(to_read)
            if not chunk:
                break
            hasher.update(chunk)
            copied += len(chunk)

            now = time.time()
            cur_pct = int(copied / total_bytes * 100) if total_bytes else 0
            emit = (now - last_emit_t) >= 0.5 or (bool(total_bytes) and cur_pct != last_pct)
            if emit:
                pct, label = _copy_progress_label(copied, total_bytes,
                                                   now - start_t, label_prefix)
                last_pct, last_emit_t = pct, now
                q.put({"type": "progress", "pct": pct, "label": label})
    except Exception as exc:
        q.put({"type": "error", "text": f"{label_prefix} failed: {exc}"})
        return False
    finally:
        if f is not None:
            try:
                f.close()
            except Exception:
                ignored()

    match = hasher.hexdigest() == expected_hex
    if match:
        q.put({"type": "log", "text": "Verification passed - written data matches the source."})
    else:
        q.put({"type": "error",
               "text": "Verification FAILED - the data written to the destination does not "
                       "match the source. The copy may be corrupt; try again, ideally with a "
                       "different cable/port, or check the drive for errors."})
    return match



_BACKUP_MANIFEST_NAME = "__yumi_backup_manifest__.json"


_WIN_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _safe_zip_relpath(name: str) -> Optional[str]:
    """Return normalized safe relative POSIX path from a ZIP entry, or None if unsafe."""
    if not name or "\x00" in name:
        return None
    norm = name.replace("\\", "/").lstrip("/")
    if not norm or norm.endswith("/") or ":" in norm:
        return None
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    for p in parts:
        stem = p.split(".", 1)[0].upper()
        if stem in _WIN_RESERVED_NAMES:
            return None
    return "/".join(parts)


def inspect_zip_backup(zip_path: str) -> Optional[dict]:
    """Read YUMI fast-backup manifest / size summary from a .zip file, or None if unreadable."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            manifest = None
            total_bytes = 0
            file_count = 0
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if info.filename == _BACKUP_MANIFEST_NAME:
                    try:
                        manifest = json.loads(zf.read(info.filename).decode("utf-8"))
                    except Exception:
                        manifest = None
                    continue
                rel = _safe_zip_relpath(info.filename)
                if rel is not None:
                    total_bytes += int(info.file_size or 0)
                    file_count += 1
            if isinstance(manifest, dict) and manifest.get("format") == "yumi-file-backup-v1":
                return {
                    "format": "yumi-file-backup-v1",
                    "label": str(manifest.get("label") or "USB"),
                    "fs": str(manifest.get("fs") or "EXFAT").upper(),
                    "has_ventoy": bool(manifest.get("has_ventoy")),
                    "has_yumi": bool(manifest.get("has_yumi")),
                    "file_count": int(manifest.get("file_count") or file_count),
                    "total_bytes": int(manifest.get("total_bytes") or total_bytes),
                    "files": manifest.get("files") if isinstance(manifest.get("files"), dict) else {},
                }
            return {
                "format": "plain-zip",
                "label": "USB",
                "fs": "EXFAT",
                "has_ventoy": False,
                "has_yumi": False,
                "file_count": file_count,
                "total_bytes": total_bytes,
                "files": {},
            }
    except Exception:
        return None


def _run_fast_file_backup(body: dict, q: queue.Queue, tracker: JobTracker,
                          _finish_backup) -> Optional[bool]:
    """Save only actual files & folders from *src_root* into a .zip archive with SHA-256 manifest.

    Returns None if raw sector-by-sector backup should be used instead, or True once
    the backup job has finished (success, cancelled, or error).
    """
    img_path = str(body.get("imgPath") or "")
    wants_fast = bool(body.get("fastBackup")) or img_path.lower().endswith(".zip")
    if not wants_fast:
        return None

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    device = str(body.get("device") or "")
    src_path = str(body.get("srcPath") or "").strip()
    if not src_path:
        if IS_WINDOWS and device.isdigit():
            let = _win_disk_drive_letter(device)
            if let:
                src_path = f"{let}\\"
        elif not IS_WINDOWS and device:
            src_path = device

    src_root = drive_root(src_path, readonly=True) if src_path else None
    if src_root is None or not src_root.is_dir():
        if img_path.lower().endswith(".zip"):
            msg = "Fast file backup requires a mounted/readable filesystem; unformatted drives need a full .img backup."
            log(msg, "error")
            _finish_backup(1, msg)
            return True
        log("Fast Backup skipped (no mounted filesystem) - using full raw sector backup.", "warn")
        return None

    verify = bool(body.get("verify", True))
    dry_run = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")
    used_bytes, rel_files = _collect_tree_files(src_root)

    try:
        free_dst = shutil.disk_usage(str(Path(img_path).resolve().parent)).free
    except Exception:
        free_dst = 0
    if used_bytes and free_dst:
        cap_ok, cap_msg = validate_device_capacity(
            used_bytes, free_dst, operation="Fast File Backup"
        )
        if not cap_ok:
            log(cap_msg, "error")
            _finish_backup(1, cap_msg)
            return True

    if dry_run:
        plan = [
            f"Fast File Backup (.zip): {len(rel_files)} file(s), {used_bytes / 1024**3:.2f} GB used data (skips empty volume sectors)",
            f"Source root: {src_root}",
            f"Destination archive: {img_path}",
            f"Manifest & independent archive SHA-256 verify: {verify}",
        ]
        q.put({"type": "dry_run", "operation": "backup_drive", "recoverable": True, "plan": plan})
        for ln in plan:
            log(f"[DRY RUN] {ln}")
        log(recovery_guidance("backup_drive", "dry_run"))
        _finish_backup(0, "Dry-run validated")
        return True

    log(f"Fast Backup: archiving {len(rel_files)} file(s) ({used_bytes / 1024**3:.2f} GB used) "
        f"from {src_root} to {img_path} (skipping empty disk space) ...")

    dst_file = Path(img_path)
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    stage_path = dst_file.with_name(dst_file.name + ".part")
    tracker.transition(JobPhase.PREPARING, "Preparing staged archive output")
    tracker.register_temp(stage_path)

    tracker.transition(JobPhase.EXECUTING, f"Archiving {len(rel_files)} files to {img_path}")
    file_hashes: Dict[str, dict] = {}
    copied = 0
    last_pct = -1
    last_emit_t = 0.0
    start_t = time.time()
    chunk_sz = 4 * 1024 * 1024

    def _emit(prefix: str, done_b: int, tot_b: int, t0: float):
        nonlocal last_pct, last_emit_t
        now = time.time()
        pct = int(done_b / tot_b * 100) if tot_b else 100
        if (now - last_emit_t) >= 0.5 or pct != last_pct:
            pct, label = _copy_progress_label(done_b, tot_b, now - t0, prefix)
            last_pct, last_emit_t = pct, now
            q.put({"type": "progress", "pct": pct, "label": label})

    try:
        with zipfile.ZipFile(stage_path, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=1, allowZip64=True) as zf:
            for rel, fsize in rel_files:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("cancelled")
                sp = src_root / rel
                arcname = rel.replace("\\", "/")
                fh = hashlib.sha256()
                try:
                    st = sp.stat()
                    zinfo = zipfile.ZipInfo.from_file(sp, arcname)
                    zinfo.compress_type = zipfile.ZIP_DEFLATED
                    zinfo.file_size = int(st.st_size)
                except Exception:
                    zinfo = zipfile.ZipInfo(arcname)
                    zinfo.compress_type = zipfile.ZIP_DEFLATED
                with open(sp, "rb") as rf, zf.open(zinfo, "w", force_zip64=True) as zw:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise InterruptedError("cancelled")
                        buf = rf.read(chunk_sz)
                        if not buf:
                            break
                        zw.write(buf)
                        fh.update(buf)
                        copied += len(buf)
                        _emit("Backing up files", copied, used_bytes, start_t)
                file_hashes[arcname] = {"size": int(fsize), "sha256": fh.hexdigest()}

            looks_ventoy = (
                bool(body.get("srcHasVentoy"))
                or (src_root / "ventoy").is_dir()
                or (src_root / "YUMI").is_dir()
            )
            manifest = {
                "format": "yumi-file-backup-v1",
                "label": str(body.get("srcLabel") or "USB"),
                "fs": str(body.get("srcFs") or "EXFAT").upper(),
                "has_ventoy": looks_ventoy,
                "has_yumi": bool((src_root / "YUMI").is_dir()),
                "file_count": len(rel_files),
                "total_bytes": int(used_bytes),
                "files": file_hashes,
            }
            zf.writestr(_BACKUP_MANIFEST_NAME, json.dumps(manifest, indent=2))
    except InterruptedError:
        log("Fast backup cancelled - removing partial archive.", "warn")
        tracker.cleanup_temps()
        _finish_backup(2, "Cancelled during file backup")
        return True
    except Exception as exc:
        log(f"Fast backup failed: {exc}", "error")
        tracker.cleanup_temps()
        _finish_backup(1, str(exc))
        return True

    os.replace(str(stage_path), str(dst_file))

    # Hash final .zip for audit provenance
    arch_hash = hashlib.sha256()
    with open(dst_file, "rb") as af:
        while True:
            buf = af.read(chunk_sz)
            if not buf:
                break
            arch_hash.update(buf)
    tracker.source_sha256 = arch_hash.hexdigest()

    if verify:
        tracker.transition(JobPhase.VERIFYING, "Verifying archived files against source SHA-256 digests")
        log(f"Verifying archive ({len(file_hashes)} files) ...")
        v_done = 0
        last_pct = -1
        last_emit_t = 0.0
        v_t0 = time.time()
        try:
            with zipfile.ZipFile(dst_file, "r") as zf:
                for arcname, meta in file_hashes.items():
                    if cancel_event is not None and cancel_event.is_set():
                        log("Verification cancelled - the archive itself is complete, just unverified.", "warn")
                        _finish_backup(2, "Verification cancelled")
                        return True
                    vh = hashlib.sha256()
                    with zf.open(arcname, "r") as zr:
                        while True:
                            if cancel_event is not None and cancel_event.is_set():
                                raise InterruptedError("cancelled")
                            buf = zr.read(chunk_sz)
                            if not buf:
                                break
                            vh.update(buf)
                            v_done += len(buf)
                            _emit("Verifying archive", v_done, used_bytes, v_t0)
                    if vh.hexdigest() != meta["sha256"]:
                        msg = f"Archive verification FAILED for {arcname} (SHA-256 mismatch)."
                        log(msg, "error")
                        _finish_backup(1, msg)
                        return True
            tracker.verified_sha256 = tracker.source_sha256
            log("Archive verification passed - every file in the backup matches the drive.", "success")
        except InterruptedError:
            log("Verification cancelled - the archive itself is complete, just unverified.", "warn")
            _finish_backup(2, "Verification cancelled")
            return True
        except Exception as exc:
            msg = f"Archive verification failed: {exc}"
            log(msg, "error")
            _finish_backup(1, msg)
            return True

    arch_sz = dst_file.stat().st_size if dst_file.exists() else 0
    log(
        f"Fast Backup complete: {len(rel_files)} files ({used_bytes / 1024**3:.2f} GB) saved to "
        f"{img_path} ({arch_sz / (1024**2):.1f} MB archive).",
        "success",
    )
    _finish_backup(0, "Fast file backup completed")
    return True


def run_backup_drive(body: dict, q: queue.Queue):
    device       = body.get("device", "")
    img_path     = body.get("imgPath", "")
    total_bytes  = int(body.get("totalBytes", 0) or 0)
    verify       = bool(body.get("verify", True))
    dry_run      = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    tracker = JobTracker(
        "backup_drive",
        q,
        target=f"{device} -> {img_path}",
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def _finish_backup(rc_val: int, err_msg: str = ""):
        if rc_val == 0:
            tracker.transition(JobPhase.COMPLETED, err_msg or "Backup completed")
        elif rc_val == 2:
            tracker.transition(JobPhase.CANCELLED, err_msg or "Backup cancelled")
        else:
            log(recovery_guidance("backup_drive", "failed", details=err_msg), "warn")
            tracker.transition(JobPhase.FAILED, err_msg or f"Backup exited {rc_val}")
        q.put({"type": "done", "rc": rc_val})

    tracker.transition(JobPhase.VALIDATING, "Validating backup source drive and destination image path")
    if cancel_event is not None and cancel_event.is_set():
        return _finish_backup(2, "Cancelled before start")

    if not device or not img_path:
        log("Missing source drive or destination file.", "error")
        return _finish_backup(1, "Missing source drive or destination file")

    if _run_fast_file_backup(body, q, tracker, _finish_backup):
        return

    try:
        free_dst = shutil.disk_usage(str(Path(img_path).resolve().parent)).free
    except Exception:
        free_dst = 0
    if total_bytes and free_dst:
        cap_ok, cap_msg = validate_device_capacity(
            total_bytes, free_dst, operation="Backup Drive"
        )
        if not cap_ok:
            log(cap_msg, "error")
            return _finish_backup(1, cap_msg)

    if dry_run:
        plan = [
            f"Read-only source: {device} ({total_bytes} bytes)",
            f"Destination image: {img_path}",
            f"Independent SHA-256 read-back verify: {verify}",
        ]
        q.put({"type": "dry_run", "operation": "backup_drive", "recoverable": True, "plan": plan})
        for ln in plan:
            log(f"[DRY RUN] {ln}")
        log(recovery_guidance("backup_drive", "dry_run"))
        return _finish_backup(0, "Dry-run validated")

    if IS_WINDOWS:
        if not is_elevated():
            log("Administrator privileges are required to read a raw drive. "
                "Restart YUMI as Administrator and try again.", "error")
            return _finish_backup(1, "Administrator privileges required")

        phys = f"\\\\.\\PhysicalDrive{device}" if str(device).isdigit() else device
        log(f"Backing up {phys} to {img_path} ...")
        log("This is a full raw copy of the whole drive - it can take a "
            "while for large drives, and the file will end up the same "
            "size as the drive (not just the data actually used on it).")

        tracker.transition(JobPhase.PREPARING, "Preparing raw read and staging output")
        tracker.register_temp(Path(img_path))
        tracker.transition(JobPhase.EXECUTING, f"Streaming {phys} to {img_path}")
        rc, copied, src_hash = _raw_block_copy(
            phys, img_path, q, cap_bytes=total_bytes,
            label_prefix="Backing up", compute_hash=verify,
            cancel_event=cancel_event,
        )
        tracker.source_sha256 = src_hash or ""
        if rc == 2:
            log("Backup cancelled - the partial image file has been removed.", "warn")
            tracker.cleanup_temps()
            return _finish_backup(2, "Cancelled during copy")
        if rc == 0 and verify:
            tracker.transition(JobPhase.VERIFYING, "Re-reading backup image for independent verification")
            log("Verifying backup - re-reading the image file and comparing "
                "against the drive ...")
            match = _verify_raw_copy(img_path, src_hash, copied, q,
                                     label_prefix="Verifying",
                                     cancel_event=cancel_event)
            if match is None:
                log("Verification cancelled - the backup copy itself did "
                    "complete, it just hasn't been checked against the "
                    "drive.", "warn")
                return _finish_backup(2, "Verification cancelled")
            if not match:
                rc = 1
            else:
                tracker.verified_sha256 = src_hash or ""
        if rc == 0:
            log(f"Backup complete: {img_path}", "success")
        return _finish_backup(rc)

    # Linux
    if not shutil.which("dd"):
        log("dd not found on this system (normally part of coreutils, "
            "installed on virtually every Linux distro by default) - "
            "cannot back up.", "error")
        return _finish_backup(1, "dd missing")
    qdev = shlex.quote(str(device))
    qimg = shlex.quote(str(img_path))
    verify_block = ""
    if verify:
        verify_block = f"""\
echo "Verifying backup - re-reading the drive and image file and comparing ..."
HASH_SRC=$(sha256sum "$DEV" | cut -d' ' -f1)
HASH_DST=$(sha256sum "$IMG" | cut -d' ' -f1)
if [ "$HASH_SRC" = "$HASH_DST" ]; then
    echo "Verification passed - written data matches the source."
else
    echo "ERROR: Verification FAILED - the backup image does not match the drive. The copy may be corrupt; try again, ideally with a different cable/port, or check the drive for errors." >&2
    exit 1
fi
"""
    script = f"""\
set -uo pipefail
DEV={qdev}
IMG={qimg}
fail() {{ echo "ERROR: $*" >&2; exit 1; }}
echo "Backing up $DEV to $IMG ..."
echo "This is a full raw copy of the whole drive - it can take a while for"
echo "large drives, and the file will end up the same size as the drive"
echo "(not just the data actually used on it)."
dd if="$DEV" of="$IMG" bs=4M conv=fsync status=progress
DD_RC=$?
[ "$DD_RC" -eq 0 ] || fail "dd backup failed (exit $DD_RC)."
{verify_block}echo "Backup complete."
"""
    tracker.transition(JobPhase.EXECUTING, f"dd backup of {device} to {img_path}")
    rc = sudo_script(script, q, _make_dd_progress_callback(q, total_bytes, "Backing up"))
    if rc == 0:
        log(f"Backup complete: {img_path}", "success")
    else:
        log(f"Backup failed (exit {rc}).", "error")
    _finish_backup(rc)



# ── Flash ISO/IMG → whole drive (dedicated path) ─────────────────────────────
# Locking and dismounting volumes isn't enough on Windows: a partition without
# a drive letter (like a Ventoy stick's EFI partition) stays mounted and blocks
# writes, and removable disks can't be taken offline. So this does what
# raw-image writers do in practice: wipe the
# partition table first (`diskpart clean`), so there are NO volumes left to
# lock, dismount or offline - fixed or removable alike - then write the image
# through a single identity-verified handle, padding the final chunk to the
# sector size and checking every write was complete.

_FLASH_BLOCK = 4 * 1024 * 1024
_FLASH_ALIGN = 4096          # multiple of both 512- and 4096-byte sectors


def _diskpart_clean_disk(disk_num, q: queue.Queue, attempts: int = 3) -> int:
    """`diskpart clean` the disk (removes the partition table and so every
    volume on it), clearing the disk-level read-only flag first. Retries on
    the transient 'drive not ready' HRESULT that USB readers often return
    right after being selected. Returns 0 on success."""
    lines = [f"select disk {disk_num}", "attributes disk clear readonly",
             "clean", "exit"]
    rc = 1
    for attempt in range(1, attempts + 1):
        fd, tmp_path = tempfile.mkstemp(suffix=".txt", prefix="yumiclean-")
        try:
            with os.fdopen(fd, "w", newline="") as f_:
                f_.write("\r\n".join(lines) + "\r\n")
            proc = _run(["diskpart", "/S", tmp_path], capture_output=True,
                        text=True, timeout=120)
            rc = proc.returncode
        except Exception as exc:
            q.put({"type": "log", "text": f"diskpart failed to run: {exc}"})
            rc = 1
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                ignored()
        if rc == 0:
            return 0
        msg, retry = _diskpart_rc_hint(rc)
        q.put({"type": "log", "text": msg})
        if not retry or attempt == attempts:
            break
        time.sleep(2.0)
    return rc


def _flash_write_image(h, img_path: str, img_bytes: int, disk_bytes: int,
                       q: queue.Queue, cancel_event=None
                       ) -> Tuple[int, int, Optional[str]]:
    """Write img_path to the start of the raw disk handle `h`.
    Returns (rc, bytes_of_image_written, sha256_hex); rc 0 ok, 1 error,
    2 cancelled. Unlike _raw_block_copy this pads the final chunk with zeros
    up to the sector size (WriteFile on a raw disk rejects unaligned
    lengths, which broke any image whose size isn't a multiple of the sector
    size) and treats a short write as an error. When the image spans more
    than one block, the first block (sector 0 / MBR / GPT header) is written
    last so Windows PnP does not mount partitions mid-flash."""
    hasher = hashlib.sha256()
    copied = 0
    start_t = time.time()
    last_pct = -1
    try:
        h.seek(0)
        with open(img_path, "rb", buffering=0) as f:
            first_chunk = f.read(min(_FLASH_BLOCK, img_bytes)) if img_bytes > 0 else b""
            defer_first = bool(first_chunk) and len(first_chunk) < img_bytes
            if defer_first:
                hasher.update(first_chunk)
                read_pos = len(first_chunk)
                h.seek(len(first_chunk))
            else:
                read_pos = 0
                if first_chunk:
                    f.seek(0)

            while read_pos < img_bytes:
                if cancel_event is not None and cancel_event.is_set():
                    h.flush()
                    q.put({"type": "log", "text": "Flashing cancelled by user."})
                    return 2, copied, None
                chunk = f.read(min(_FLASH_BLOCK, img_bytes - read_pos))
                if not chunk:
                    raise OSError(f"image ended early at {read_pos} of {img_bytes} bytes")
                hasher.update(chunk)
                real = len(chunk)
                pad = (-real) % _FLASH_ALIGN
                if pad and disk_bytes and read_pos + real + pad > disk_bytes:
                    pad = (-real) % 512      # image runs right up to the end of the disk
                data = chunk + b"\0" * pad if pad else chunk
                wrote = h.write(data)
                if wrote != len(data):
                    raise OSError(f"short write ({wrote} of {len(data)} bytes) at offset {read_pos}")
                read_pos += real
                copied += real
                pct, label = _copy_progress_label(copied, img_bytes,
                                                  time.time() - start_t, "Flashing")
                if pct != last_pct:
                    last_pct = pct
                    q.put({"type": "progress", "pct": pct, "label": label})

            if defer_first:
                if cancel_event is not None and cancel_event.is_set():
                    h.flush()
                    q.put({"type": "log", "text": "Flashing cancelled by user."})
                    return 2, copied, None
                h.seek(0)
                wrote = h.write(first_chunk)
                if wrote != len(first_chunk):
                    raise OSError(f"short write ({wrote} of {len(first_chunk)} bytes) at offset 0")
                copied += len(first_chunk)
                pct, label = _copy_progress_label(copied, img_bytes,
                                                  time.time() - start_t, "Flashing")
                if pct != last_pct:
                    q.put({"type": "progress", "pct": pct, "label": label})
        h.flush()
    except Exception as exc:
        q.put({"type": "error", "text": f"Flashing failed at {copied // (1024 * 1024)} MB: {exc}"})
        return 1, copied, None
    return 0, copied, hasher.hexdigest()


def _flash_verify(phys: str, img_bytes: int, disk_bytes: int, expected_hex: str,
                  q: queue.Queue, cancel_event=None) -> Optional[bool]:
    """Read the image's byte range back through a SEPARATE read handle and
    compare hashes. Reads are rounded up to the sector size (and capped at
    the disk end) so a raw-disk read never gets an unaligned length."""
    hasher = hashlib.sha256()
    done = 0
    start_t = time.time()
    last_pct = -1
    try:
        with _Win32RawHandle(phys, writable=False) as r:
            while done < img_bytes:
                if cancel_event is not None and cancel_event.is_set():
                    q.put({"type": "log", "text": "Verification cancelled by user."})
                    return None
                need = min(_FLASH_BLOCK, img_bytes - done)
                to_read = need + ((-need) % _FLASH_ALIGN)
                if disk_bytes:
                    to_read = max(need, min(to_read, disk_bytes - done))
                chunk = r.read(to_read)
                if len(chunk) < need:
                    q.put({"type": "error", "text": f"Verification read came back short at {done} bytes."})
                    return False
                hasher.update(chunk[:need])
                done += need
                pct, label = _copy_progress_label(done, img_bytes,
                                                  time.time() - start_t, "Verifying")
                if pct != last_pct:
                    last_pct = pct
                    q.put({"type": "progress", "pct": pct, "label": label})
    except Exception as exc:
        q.put({"type": "error", "text": f"Verification failed: {exc}"})
        return False
    if hasher.hexdigest() == expected_hex:
        q.put({"type": "log", "text": "Verification passed - written data matches the image."})
        return True
    q.put({"type": "error",
           "text": "Verification FAILED - the drive does not match the image. Try again, "
                   "ideally with a different cable/port, or check the drive for errors."})
    return False


def _flash_linux_script(device: str, img_path: str, img_bytes: int, verify: bool) -> str:
    """Bash for flashing one image onto a whole disk. Every step is checked
    explicitly: the old shared restore script ran without `set -e` and ended
    on an `echo`, so a failed `dd` (e.g. "Device or resource busy") still
    exited 0 and the app reported success."""
    qdev = shlex.quote(device)
    qimg = shlex.quote(img_path)
    verify_block = ""
    if verify:
        verify_block = f"""
echo "@@PHASE verify"
echo "Verifying - re-reading the drive and comparing against the image ..."
blockdev --flushbufs "$DEV" 2>/dev/null || true      # drop cached blocks so we really read the media
dd if="$DEV" bs=4M iflag=count_bytes count="$SIZE" status=progress | cmp -n "$SIZE" - "$IMG"
VRC=("${{PIPESTATUS[@]}}")      # capture immediately - the next command resets PIPESTATUS
if [ "${{VRC[0]}}" -ne 0 ] || [ "${{VRC[1]}}" -ne 0 ]; then
    fail "Verification FAILED - the drive does not match the image. Try again, ideally with a different cable/port, or check the drive for errors."
fi
echo "Verification passed - written data matches the image."
"""
    return f"""\
set -uo pipefail
DEV={qdev}
IMG={qimg}
SIZE={int(img_bytes)}
fail() {{ echo "ERROR: $*" >&2; exit 1; }}

[ -b "$DEV" ] || fail "$DEV is not a block device."
[ "$(lsblk -dnro TYPE "$DEV" 2>/dev/null)" = "disk" ] || fail "$DEV is not a whole disk (it looks like a partition). Select the drive itself."
[ -r "$IMG" ] || fail "Can't read the image file: $IMG"
DEVSIZE=$(blockdev --getsize64 "$DEV" 2>/dev/null || echo 0)
if [ "$DEVSIZE" -gt 0 ] && [ "$SIZE" -gt "$DEVSIZE" ]; then
    fail "The image ($SIZE bytes) is larger than the drive ($DEVSIZE bytes)."
fi

echo "Releasing $DEV ..."
for ATTEMPT in 1 2 3; do
    MOUNTED=$(lsblk -nrpo NAME,MOUNTPOINT "$DEV" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1}}')
    [ -z "$MOUNTED" ] && break
    for PART in $MOUNTED; do umount "$PART" 2>/dev/null || true; done
    sleep 1
done
STILL=$(lsblk -nrpo NAME,MOUNTPOINT "$DEV" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1" -> "$2}}')
if [ -n "$STILL" ]; then
    echo "$STILL" >&2
    fail "Couldn't unmount everything on $DEV. Close file managers, terminals and programs using the drive, then try again."
fi

if command -v wipefs >/dev/null 2>&1; then
    # Clears old partition-table signatures, including a GPT backup header at the
    # END of the disk, which otherwise confuses the kernel after the new image lands.
    wipefs -a "$DEV" >/dev/null 2>&1 || echo "Note: couldn't clear old signatures (continuing)."
fi

echo "@@PHASE write"
echo "Flashing $IMG to $DEV ..."
echo "WARNING: EVERYTHING ON THE DESTINATION DISK WILL BE ERASED, INCLUDING ANY OTHER PARTITIONS ON IT."
# oflag=direct bypasses the page cache, so the progress bar reflects the real
# transfer rate instead of racing ahead and then stalling in sync.
dd if="$IMG" of="$DEV" bs=4M oflag=direct conv=fsync status=progress
DD_RC=$?
if [ "$DD_RC" -ne 0 ]; then
    echo "Direct write failed (exit $DD_RC); retrying without O_DIRECT ..."
    dd if="$IMG" of="$DEV" bs=4M conv=fsync status=progress
    DD_RC=$?
fi
[ "$DD_RC" -eq 0 ] || fail "dd failed (exit $DD_RC) - the drive may be partially written."

sync
blockdev --flushbufs "$DEV" 2>/dev/null || true
udevadm settle 2>/dev/null || true
blockdev --rereadpt "$DEV" 2>/dev/null || partprobe "$DEV" 2>/dev/null || true
{verify_block}
echo "Flash complete."
exit 0
"""


def _run_flash_image_linux(body: dict, q: queue.Queue):
    device    = body.get("device", "")
    img_path  = body.get("imgPath", "")
    img_bytes = int(body.get("totalBytes", 0) or 0)
    verify    = bool(body.get("verify", False))
    dry_run   = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")

    tracker = JobTracker(
        "flash_image",
        q,
        target=f"{img_path} -> {device}",
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def fail(msg, rc_val: int = 1):
        if rc_val == 2:
            q.put({"type": "warn", "text": msg})
            tracker.transition(JobPhase.CANCELLED, msg)
        else:
            q.put({"type": "error", "text": msg})
            q.put({"type": "warn", "text": recovery_guidance(
                "flash_image", "failed", details=msg,
                irreversible_reached=tracker.irreversible_reached,
            )})
            tracker.transition(JobPhase.FAILED, msg)
        q.put({"type": "done", "rc": rc_val})

    tracker.transition(JobPhase.VALIDATING, "Validating source image, destination identity, and capacity")
    if cancel_event is not None and cancel_event.is_set():
        return fail("Cancelled before execution.", rc_val=2)

    if not str(device).startswith("/dev/") or not img_path:
        return fail("Missing image file or destination drive.")
    if _device_is_boot_backing(device):
        return fail(f"{device} is the drive this system is running from - refusing to touch it.")
    if _guard_job_target(body, q, device=device, erase=True) is None:
        return fail("Target disk identity or protection check failed.")
    if not Path(img_path).is_file():
        return fail(f"Image file not found: {img_path}")
    for tool in ("dd", "lsblk", "blockdev"):
        if not shutil.which(tool):
            return fail(f"{tool} not found on this system - cannot flash.")
    if verify and not shutil.which("cmp"):
        return fail("cmp not found on this system - turn off \"Verify\" or install diffutils.")
    try:
        img_bytes = img_bytes or os.path.getsize(img_path)
    except OSError as exc:
        return fail(f"Couldn't read {img_path}: {exc}")

    if dry_run:
        plan = [
            f"Target: {device}",
            f"Source image: {img_path} ({img_bytes} bytes)",
            f"Unmount partitions, wipefs -a, dd raw write (oflag=direct), verify={verify}",
        ]
        q.put({"type": "dry_run", "operation": "flash_image", "recoverable": False, "plan": plan})
        for ln in plan:
            q.put({"type": "log", "text": f"[DRY RUN] {ln}"})
        q.put({"type": "log", "text": recovery_guidance("flash_image", "dry_run")})
        tracker.transition(JobPhase.COMPLETED, "Dry-run validated")
        q.put({"type": "done", "rc": 0})
        return

    # One callback that follows the script's "@@PHASE" markers so the same dd
    # progress lines are labelled "Flashing" during the write and "Verifying"
    # during the read-back.
    cbs = {"write": _make_dd_progress_callback(q, img_bytes, "Flashing"),
           "verify": _make_dd_progress_callback(q, img_bytes, "Verifying")}
    phase = ["write"]

    def line_cb(line: str):
        if line.startswith("@@PHASE "):
            phase[0] = line.split(None, 1)[1].strip()
            return
        if line.startswith("ERROR:"):
            q.put({"type": "error", "text": line[6:].strip()})
            return
        cbs.get(phase[0], cbs["write"])(line)

    tracker.transition(JobPhase.PREPARING, "Preparing root flash script")
    tracker.mark_irreversible()
    tracker.transition(JobPhase.EXECUTING, f"Flashing {img_path} to {device}")
    rc = sudo_script(_inject_linux_guard(
        _flash_linux_script(device, img_path, img_bytes, verify),
        device, body.get("fingerprint")), q, line_cb)
    if rc == 0:
        q.put({"type": "success", "text": "Flash complete. The drive is safe to remove once "
                                          "your desktop finishes mounting it."})
        tracker.transition(JobPhase.COMPLETED, "Flash completed")
    elif rc != 1:
        q.put({"type": "error", "text": f"Flash failed (exit {rc})."})
        tracker.transition(JobPhase.FAILED, f"Flash failed (exit {rc})")
    else:
        tracker.transition(JobPhase.FAILED, "Flash failed (exit 1)")
    q.put({"type": "done", "rc": rc})


_FLASH_COMPRESSED_EXTS = (".xz", ".gz", ".zst", ".zstd")


def _flash_open_decompressor(raw, low_name: str):
    """(readable, cleanup) that yields the unpacked bytes of the already-open
    compressed file `raw`. Reading from `raw` ourselves keeps raw.tell() usable
    as a progress meter for every format."""
    if low_name.endswith(".xz"):
        import lzma
        f = lzma.LZMAFile(raw, "rb")
        return f, f.close
    if low_name.endswith(".gz"):
        import gzip
        f = gzip.GzipFile(fileobj=raw, mode="rb")
        return f, f.close
    try:
        import zstandard  # type: ignore
        rd = zstandard.ZstdDecompressor().stream_reader(raw)
        return rd, rd.close
    except ImportError:
        pass
    exe = shutil.which("zstd")
    if not exe:
        for cand in (BASE_DIR / "YUMI4Windows" / "tools" / "zstd.exe", BASE_DIR / "zstd.exe"):
            if cand.is_file():
                exe = str(cand)
                break
    if not exe:
        raise RuntimeError("Unpacking .zst needs the 'zstandard' Python module "
                           "(pip install zstandard) or zstd.exe next to YUMI Py.")
    proc = _popen([exe, "-dc"], stdin=raw, stdout=subprocess.PIPE)

    def _close():
        try:
            proc.stdout.close()
        finally:
            proc.wait()
    return proc.stdout, _close


def _flash_unpack(src: str, tmp_dir: str, limit_bytes: int, q: queue.Queue,
                  cancel_event=None) -> Tuple[int, str, int]:
    """Decompress a .xz/.gz/.zst image into tmp_dir. Returns (rc, path, bytes):
    rc 0 ok, 1 error, 2 cancelled. Stops early with an error once the
    unpacked size passes limit_bytes (when > 0), so an image that can't fit
    the drive doesn't fill the disk first."""
    out = os.path.join(tmp_dir, "image.img")
    done = 0
    start_t = time.time()
    last_pct = -1
    close = None
    try:
        total_c = os.path.getsize(src)
        with open(src, "rb", buffering=0) as raw, open(out, "wb") as dst:
            dec, close = _flash_open_decompressor(raw, src.lower())
            try:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        q.put({"type": "log", "text": "Cancelled while unpacking - the drive was not touched."})
                        return 2, out, done
                    buf = dec.read(_FLASH_BLOCK)
                    if not buf:
                        break
                    dst.write(buf)
                    done += len(buf)
                    if limit_bytes and done > limit_bytes:
                        q.put({"type": "error",
                               "text": "The unpacked image is larger than the drive "
                                       f"({limit_bytes / 1024**3:.2f} GB). Choose a larger drive."})
                        return 1, out, done
                    # Progress by compressed bytes consumed (unpacked size isn't known up front).
                    try:
                        pct = min(99, int(raw.tell() * 100 / total_c)) if total_c else 0
                    except Exception:
                        pct = 0
                    if pct != last_pct:
                        last_pct = pct
                        q.put({"type": "progress", "pct": pct,
                               "label": f"Unpacking {done // (1024 * 1024)} MB"})
            finally:
                try:
                    close()
                except Exception:
                    ignored()
    except RuntimeError as exc:
        q.put({"type": "error", "text": str(exc)})
        return 1, out, done
    except OSError as exc:
        if getattr(exc, "errno", None) == 28 or isinstance(exc, FileNotFoundError):   # ENOSPC / missing
            q.put({"type": "error", "text": f"Couldn't unpack the image: {exc}. It needs free "
                                            "space on this computer equal to the unpacked image."})
        else:   # e.g. gzip.BadGzipFile is an OSError subclass
            q.put({"type": "error", "text": f"This file is damaged or isn't a valid compressed image: {exc}"})
        return 1, out, done
    except Exception as exc:      # lzma.LZMAError, zstandard.ZstdError, EOFError, gzip BadGzipFile ...
        q.put({"type": "error", "text": f"This file is damaged or isn't a valid compressed image: {exc}"})
        return 1, out, done
    if done == 0:
        q.put({"type": "error", "text": "The compressed file unpacked to nothing - it may be damaged or "
                                        "not a compressed image."})
        return 1, out, done
    return 0, out, done


def _run_restore_zip_backup(body: dict, q: queue.Queue):
    """Restore a file-only .zip backup onto a target drive without touching empty sectors."""
    device       = body.get("device", "")
    zip_path     = str(body.get("imgPath") or "")
    drive_bytes  = int(body.get("driveBytes", 0) or 0)
    verify       = bool(body.get("verify", True))
    dry_run      = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")
    expected_serial = body.get("expectedSerial", "")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    tracker = JobTracker(
        "flash_image",
        q,
        target=f"{zip_path} -> {device}",
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def _finish_zip(rc_val: int, err_msg: str = ""):
        if rc_val == 0:
            tracker.transition(JobPhase.COMPLETED, err_msg or "File restore completed")
        elif rc_val == 2:
            tracker.transition(JobPhase.CANCELLED, err_msg or "File restore cancelled")
        else:
            log(recovery_guidance("flash_image", "failed", details=err_msg,
                                  irreversible_reached=tracker.irreversible_reached), "warn")
            tracker.transition(JobPhase.FAILED, err_msg or f"Restore failed (rc={rc_val})")
        q.put({"type": "done", "rc": rc_val})

    tracker.transition(JobPhase.VALIDATING, "Inspecting backup archive and target drive")
    if cancel_event is not None and cancel_event.is_set():
        return _finish_zip(2, "Cancelled before start")
    if not device or not zip_path or not Path(zip_path).is_file():
        log("Missing target drive or backup archive.", "error")
        return _finish_zip(1, "Missing target drive or archive")

    summary = inspect_zip_backup(zip_path)
    if summary is None:
        log(f"Could not read backup archive: {zip_path}", "error")
        return _finish_zip(1, "Invalid backup archive")

    fp = _guard_job_target(
        body, q,
        disk_num=device if (IS_WINDOWS and str(device).isdigit()) else None,
        device="" if IS_WINDOWS else device,
        erase=True,
    )
    if fp is None:
        return _finish_zip(1, "Target drive identity or protection check failed")

    need_bytes = int(summary["total_bytes"] or 0)
    reserve = 96 * 1024 * 1024 if summary["has_ventoy"] else 32 * 1024 * 1024
    if drive_bytes and need_bytes > max(0, drive_bytes - reserve):
        msg = (f"Backup files need {need_bytes / 1024**3:.2f} GB, which exceeds "
               f"target usable capacity ({drive_bytes / 1024**3:.2f} GB).")
        log(msg, "error")
        return _finish_zip(1, msg)

    prep_fs = str(summary.get("fs") or "EXFAT").upper()
    if prep_fs in ("FAT", "FAT12", "FAT16", "VFAT", "FAT32"):
        prep_fs = "FAT32"
    elif prep_fs not in ("EXFAT", "NTFS", "FAT32", "EXT4"):
        prep_fs = "EXFAT"
    if IS_WINDOWS and prep_fs == "EXT4":
        prep_fs = "EXFAT"
    if IS_WINDOWS and prep_fs == "FAT32" and drive_bytes > 32 * 1024**3:
        prep_fs = "EXFAT"
    prep_label = _safe_volume_label(summary.get("label") or "USB", prep_fs)

    if dry_run:
        mode_desc = "YUMI/Ventoy install" if summary["has_ventoy"] else f"Quick-format ({prep_fs})"
        plan = [
            f"Fast File Restore (.zip): {mode_desc} + {summary['file_count']} files ({need_bytes / 1024**3:.2f} GB)",
            f"Target: {_describe_target(fp)}",
            f"Per-file SHA-256 verification: {verify}",
        ]
        q.put({"type": "dry_run", "operation": "flash_image", "recoverable": False, "plan": plan})
        for ln in plan:
            log(f"[DRY RUN] {ln}")
        log(recovery_guidance("flash_image", "dry_run"))
        return _finish_zip(0, "Dry-run validated")

    if IS_WINDOWS and not is_elevated():
        msg = "Administrator privileges are required to format and restore to a drive."
        log(msg, "error")
        return _finish_zip(1, msg)
    if not IS_WINDOWS and os.geteuid() != 0:
        msg = "Root privileges are required to partition and format the target drive."
        log(msg, "error")
        return _finish_zip(1, msg)

    tracker.transition(JobPhase.PREPARING, "Reconfirming target before preparing filesystem")
    if IS_WINDOWS and str(device).isdigit() and expected_serial:
        id_pre = _windows_disk_identity_by_index(int(device))
        if id_pre is None or (id_pre.get("serial") and id_pre["serial"] != expected_serial):
            msg = f"Disk {device} identity/serial mismatch before prepare. Aborting safely."
            log(msg, "error")
            return _finish_zip(1, msg)

    tracker.mark_irreversible()
    dst_root: Optional[Path] = None
    if summary["has_ventoy"]:
        log(f"Fast Restore: installing YUMI/Ventoy bootloader on {device} ...")
        from .jobs import run_prepare
        prep_body = {
            "mode": "install", "label": prep_label,
            "fs": prep_fs if prep_fs != "EXT4" else "EXFAT",
            "fingerprint": body.get("fingerprint"), "cancel_event": cancel_event,
        }
        if IS_WINDOWS and str(device).isdigit():
            prep_body["phys_drive"] = int(device)
        else:
            prep_body["device"] = device
        prep_q: queue.Queue = queue.Queue()
        prep_res = {"rc": 1, "device": None}
        t = threading.Thread(target=lambda: run_prepare(prep_body, prep_q), daemon=True)
        t.start()
        while True:
            msg = prep_q.get()
            if msg.get("type") == "done":
                prep_res["rc"] = int(msg.get("rc", 1))
                prep_res["device"] = msg.get("device")
                break
            q.put(msg)
        t.join(timeout=2.0)
        if prep_res["rc"] != 0:
            return _finish_zip(prep_res["rc"], "Ventoy bootloader prepare failed")
        cand = str(prep_res.get("device") or "")
        if IS_WINDOWS and cand:
            clean_c = cand.rstrip(":\\")
            if len(clean_c) == 1:
                cand = clean_c + ":\\"
        for _ in range(10):
            probe = cand or ((_win_disk_drive_letter(device) + "\\") if IS_WINDOWS else str(device))
            if probe:
                dst_root = drive_root(probe)
                if dst_root is not None and dst_root.is_dir():
                    break
            time.sleep(0.5)
    elif IS_WINDOWS and str(device).isdigit():
        log(f"Fast Restore: quick-formatting Disk {device} ({prep_fs}) ...")
        dst_letters = [l for l in (body.get("letters") or []) if l]
        _diskpart_clear_readonly(device, q)
        for letter in dst_letters:
            lh = _win32_lock_and_dismount_letter(letter, q, quiet_missing=True)
            if lh is not None:
                lh.close()
        if _run_diskpart_lines([f"sel disk {device}", "clean", "convert mbr", "create partition primary", "active", "exit"], q) != 0:
            return _finish_zip(1, f"Could not partition Disk {device}.")
        _wait_for_disk_volume(device)
        dst_ch = re.sub(r"[^A-Za-z]", "", str(dst_letters[0]))[:1].upper() if dst_letters else ""
        dp_fs = "fat32" if prep_fs == "FAT32" else prep_fs.lower()
        fmt_lines = [
            f"sel disk {device}", "sel partition 1",
            f'format fs={dp_fs} quick label="{prep_label}"',
            f"assign letter={dst_ch}" if dst_ch else "assign",
            "exit",
        ]
        if _run_diskpart_lines(fmt_lines, q) != 0:
            if not _win_ps_format_partition(device, 1, prep_fs, prep_label, q):
                return _finish_zip(1, f"Could not quick-format Disk {device}.")
            dst_ch = ""
        for _ in range(10):
            cand = f"{dst_ch}:" if dst_ch else _win_disk_drive_letter(device)
            if cand:
                dst_root = drive_root(f"{cand}\\")
                if dst_root is not None and dst_root.is_dir():
                    break
            time.sleep(0.5)
    else:
        log(f"Fast Restore: quick-formatting {device} ({prep_fs}) ...")
        qdst = shlex.quote(str(device))
        qlabel = shlex.quote(str(prep_label))
        mkfs_map = {
            "FAT32": ("fat32", f"mkfs.vfat -F 32 -n {qlabel}"),
            "EXFAT": ("ntfs", f"mkfs.exfat -n {qlabel}"),
            "NTFS": ("ntfs", f"mkfs.ntfs -Q -L {qlabel}"),
            "EXT4": ("ext4", f"mkfs.ext4 -F -L {qlabel}"),
        }
        ptype, mcmd = mkfs_map.get(prep_fs, mkfs_map["EXFAT"])
        script = (
            f"set -euo pipefail\n"
            f"fail() {{ echo \"ERROR: $*\" >&2; exit 1; }}\n"
            f"DEV={qdst}\n"
            f"for P in \"$DEV\"?*; do [ -b \"$P\" ] && umount \"$P\" 2>/dev/null || true; done\n"
            f"parted -s \"$DEV\" mklabel msdos mkpart primary {ptype} 1MiB 100% set 1 boot on\n"
            f"udevadm settle 2>/dev/null || sleep 1\n"
            f"PART=\"${{DEV}}1\"; [ -b \"$PART\" ] || PART=\"${{DEV}}p1\"\n"
            f"{mcmd} \"$PART\"\n"
        )
        script = _inject_linux_guard(script, str(device), body.get("fingerprint"))
        if sudo_script(script, q) != 0:
            return _finish_zip(1, f"Could not format {device}.")
        for _ in range(10):
            dst_root = drive_root(str(device))
            if dst_root is not None and dst_root.is_dir():
                break
            time.sleep(0.5)

    if dst_root is None:
        return _finish_zip(1, "Formatted drive cleanly, but the volume did not mount yet.")

    tracker.transition(JobPhase.EXECUTING, f"Restoring {summary['file_count']} files to {dst_root}")
    chunk_sz = 4 * 1024 * 1024
    copied = 0
    last_pct = -1
    last_emit_t = 0.0
    start_t = time.time()
    written_digests: Dict[str, str] = {}
    manifest_files = summary.get("files") or {}

    def _emit(prefix: str, done_b: int, tot_b: int, t0: float):
        nonlocal last_pct, last_emit_t
        now = time.time()
        pct = int(done_b / tot_b * 100) if tot_b else 100
        if (now - last_emit_t) >= 0.5 or pct != last_pct:
            pct, label = _copy_progress_label(done_b, tot_b, now - t0, prefix)
            last_pct, last_emit_t = pct, now
            q.put({"type": "progress", "pct": pct, "label": label})

    try:
        import stat as _stat
        dst_root_resolved = dst_root.resolve()
        has_strict_manifest = summary.get("format") == "yumi-file-backup-v1" and isinstance(manifest_files, dict)
        max_extract_bytes = max(need_bytes, int(drive_bytes or 0)) if (need_bytes or drive_bytes) else 0
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir() or info.filename == _BACKUP_MANIFEST_NAME:
                    continue
                if cancel_event is not None and cancel_event.is_set():
                    return _finish_zip(2, "Restore cancelled by user")
                mode = (info.external_attr >> 16) & 0o170000
                if _stat.S_ISLNK(mode):
                    msg = f"Unsafe symlink entry in backup archive: {info.filename!r}"
                    log(msg, "error")
                    return _finish_zip(1, msg)
                rel = _safe_zip_relpath(info.filename)
                if rel is None:
                    msg = f"Unsafe path in backup archive: {info.filename!r}"
                    log(msg, "error")
                    return _finish_zip(1, msg)
                if has_strict_manifest and rel not in manifest_files:
                    msg = f"Unexpected file not listed in backup manifest: {rel}"
                    log(msg, "error")
                    return _finish_zip(1, msg)
                dp = (dst_root / rel).resolve()
                try:
                    dp.relative_to(dst_root_resolved)
                except ValueError:
                    msg = f"Backup entry escapes destination root: {info.filename!r}"
                    log(msg, "error")
                    return _finish_zip(1, msg)
                dp.parent.mkdir(parents=True, exist_ok=True)
                fh = hashlib.sha256()
                with zf.open(info, "r") as zr, open(dp, "wb") as wf:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            return _finish_zip(2, "Restore cancelled by user")
                        buf = zr.read(chunk_sz)
                        if not buf:
                            break
                        copied += len(buf)
                        if max_extract_bytes and copied > max_extract_bytes:
                            msg = "Backup extraction exceeded allowed target capacity."
                            log(msg, "error")
                            return _finish_zip(1, msg)
                        wf.write(buf)
                        fh.update(buf)
                        _emit("Restoring files", copied, need_bytes, start_t)
                    wf.flush()
                got_hex = fh.hexdigest()
                meta = manifest_files.get(rel) or {}
                exp_hex = str(meta.get("sha256") or "").strip().lower()
                if has_strict_manifest and not exp_hex:
                    msg = f"Backup manifest missing SHA-256 digest for {rel}."
                    log(msg, "error")
                    return _finish_zip(1, msg)
                if exp_hex and not hmac.compare_digest(got_hex.lower(), exp_hex):
                    msg = f"Archive data mismatch while extracting {rel}."
                    log(msg, "error")
                    return _finish_zip(1, msg)
                written_digests[rel] = got_hex
        if has_strict_manifest:
            missing = [k for k in manifest_files if k not in written_digests]
            if missing:
                msg = f"Backup archive is missing {len(missing)} file(s) listed in manifest (e.g. {missing[0]})."
                log(msg, "error")
                return _finish_zip(1, msg)
    except Exception as exc:
        log(f"File restore failed: {exc}", "error")
        return _finish_zip(1, str(exc))

    if verify and written_digests:
        tracker.transition(JobPhase.VERIFYING, "Verifying restored files on target drive")
        log(f"Verifying {len(written_digests)} restored file(s) ...")
        v_done = 0
        last_pct = -1
        last_emit_t = 0.0
        v_t0 = time.time()
        for rel, exp_hex in written_digests.items():
            if cancel_event is not None and cancel_event.is_set():
                return _finish_zip(2, "Verification cancelled")
            vh = hashlib.sha256()
            try:
                with open(dst_root / rel, "rb") as rf:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            return _finish_zip(2, "Verification cancelled")
                        buf = rf.read(chunk_sz)
                        if not buf:
                            break
                        vh.update(buf)
                        v_done += len(buf)
                        _emit("Verifying files", v_done, need_bytes, v_t0)
            except Exception as exc:
                return _finish_zip(1, f"Verification read failed for {rel}: {exc}")
            if vh.hexdigest() != exp_hex:
                return _finish_zip(1, f"Verification FAILED for {rel} (SHA-256 mismatch).")
        log("File verification passed - all restored files match backup.", "success")

    log(f"Fast Restore complete ({len(written_digests)} files restored cleanly).", "success")
    _finish_zip(0, "Fast file restore completed")


def run_flash_image(body: dict, q: queue.Queue):
    """Flash an .iso/.img (or .xz/.gz/.zst-compressed one) onto a whole physical drive,
    or restore a fast file backup (.zip).
    A compressed image is first unpacked to a temporary file, then flashed and
    verified like any other image; the drive is not touched until the unpack
    has fully succeeded."""
    src = str(body.get("imgPath", "") or "")
    if src.lower().endswith(".zip"):
        return _run_restore_zip_backup(body, q)
    if not src.lower().endswith(_FLASH_COMPRESSED_EXTS):
        return _run_flash_image_inner(body, q)
    if not Path(src).is_file():
        q.put({"type": "error", "text": f"Image file not found: {src}"})
        q.put({"type": "done", "rc": 1})
        return
    tmp_dir = tempfile.mkdtemp(prefix="yumi-unpack-")
    try:
        q.put({"type": "log", "text": f"Unpacking {os.path.basename(src)} before writing ..."})
        rc, out, size = _flash_unpack(src, tmp_dir, int(body.get("driveBytes", 0) or 0),
                                         q, body.get("cancel_event"))
        if rc != 0:
            q.put({"type": "done", "rc": rc})
            return
        if size <= 0:
            q.put({"type": "error", "text": "The compressed file unpacked to nothing."})
            q.put({"type": "done", "rc": 1})
            return
        q.put({"type": "log", "text": f"Unpacked: {size / 1024**3:.2f} GB."})
        b = dict(body, imgPath=out, totalBytes=size,
                 imageName=body.get("imageName") or os.path.basename(src))
        return _run_flash_image_inner(b, q)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _run_flash_image_inner(body: dict, q: queue.Queue):
    """Flash an .iso/.img byte-for-byte onto a whole physical drive.
    Windows and Linux each have a dedicated path."""
    if not IS_WINDOWS:
        return _run_flash_image_linux(body, q)

    device       = body.get("device", "")
    img_path     = body.get("imgPath", "")
    img_bytes    = int(body.get("totalBytes", 0) or 0)
    drive_bytes  = int(body.get("driveBytes", 0) or 0)
    verify       = bool(body.get("verify", True))
    dry_run      = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")
    expected_serial = body.get("expectedSerial", "")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    tracker = JobTracker(
        "flash_image",
        q,
        target=f"{img_path} -> Disk {device}",
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def fail(msg, rc_val: int = 1):
        if rc_val == 2:
            log(msg, "warn")
            tracker.transition(JobPhase.CANCELLED, msg)
        else:
            log(msg, "error")
            log(recovery_guidance("flash_image", "failed", details=msg,
                                  irreversible_reached=tracker.irreversible_reached), "warn")
            tracker.transition(JobPhase.FAILED, msg)
        q.put({"type": "done", "rc": rc_val})

    tracker.transition(JobPhase.VALIDATING, "Validating source image, destination identity, and capacity")
    if cancel_event is not None and cancel_event.is_set():
        return fail("Cancelled before execution.", rc_val=2)

    if not str(device).isdigit() or not img_path:
        return fail("Missing image file or destination drive.")
    if not Path(img_path).is_file():
        return fail(f"Image file not found: {img_path}")
    if not is_elevated():
        return fail("Administrator privileges are required to write to a raw "
                    "drive. Restart YUMI as Administrator and try again.")
    try:
        img_bytes = img_bytes or os.path.getsize(img_path)
    except OSError as exc:
        return fail(f"Couldn't read {img_path}: {exc}")

    disk_num = int(device)
    phys = f"\\\\.\\PhysicalDrive{disk_num}"

    live_fp = _guard_job_target(body, q, disk_num=disk_num, erase=True)
    if live_fp is None:
        return fail("Target disk identity or protection check failed.")
    eff_drive_bytes = fingerprint_size_bytes(live_fp) or drive_bytes or 0
    if eff_drive_bytes:
        cap_ok, cap_msg = validate_device_capacity(
            img_bytes, eff_drive_bytes, min_target_bytes=16 * 1024 * 1024, operation="Flash Image"
        )
        if not cap_ok:
            return fail(cap_msg)

    if dry_run:
        plan = [
            f"Target: {_describe_target(live_fp)}",
            f"Source image: {img_path} ({img_bytes} bytes)",
            f"Clear partition table via diskpart clean, open {phys}, stream raw blocks",
            f"Independent SHA-256 read-back verification: {verify}",
        ]
        q.put({"type": "dry_run", "operation": "flash_image", "recoverable": False, "plan": plan})
        for ln in plan:
            log(f"[DRY RUN] {ln}")
        log(recovery_guidance("flash_image", "dry_run"))
        tracker.transition(JobPhase.COMPLETED, "Dry-run validated")
        q.put({"type": "done", "rc": 0})
        return

    log(f"Flash target: {_describe_target(live_fp)}")
    log(f"Flashing {img_path} to {phys} ...")
    log("WARNING: EVERYTHING ON THE DESTINATION DISK WILL BE ERASED, INCLUDING ANY OTHER PARTITIONS ON IT.", "warn")

    tracker.transition(JobPhase.PREPARING, "Reconfirming disk before clearing partition table")
    if cancel_event is not None and cancel_event.is_set():
        return fail("Cancelled before clearing partition table.", rc_val=2)
    if _guard_job_target(body, q, disk_num=disk_num, erase=True) is None:
        return fail("Pre-clean physical disk reconfirmation failed.")

    tracker.mark_irreversible()
    log(f"Clearing the partition table on Disk {disk_num} so Windows releases it ...")
    if _diskpart_clean_disk(disk_num, q) != 0:
        return fail(f"Could not clear Disk {disk_num} with diskpart. Close Explorer "
                    "windows or programs using the drive, then try again.")
    time.sleep(1.5)   # let PnP/volume manager settle after the clean

    # 3. Open ONE write handle and re-verify identity through it.
    handle, reason = None, ""
    for _ in range(6):
        handle, reason = _open_and_verify_raw_disk_handle(
            disk_num, expected_serial, eff_drive_bytes / (1024 ** 3) if eff_drive_bytes else 0, q)
        if handle is not None:
            break
        if "no longer matches" in reason or "appears to have shifted" in reason:
            break
        time.sleep(1.0)
    if handle is None:
        return fail(reason or f"Could not open Disk {disk_num} for writing.")

    rc = 1
    try:
        disk_len = _handle_query_length(handle) or eff_drive_bytes
        cap_ok, cap_msg = validate_device_capacity(
            img_bytes, disk_len, operation="Flash Image"
        )
        if not cap_ok:
            return fail(cap_msg)
        tracker.transition(JobPhase.EXECUTING, f"Streaming {img_path} to {phys}")
        rc, copied, src_hash = _flash_write_image(
            handle, img_path, img_bytes, disk_len, q, cancel_event)
        tracker.source_sha256 = src_hash or ""
        if rc == 2:
            log("Flash cancelled - the drive now holds a partial image, not its "
                "original contents. Flash again to completion, or use Wipe & "
                "Format, before relying on this drive.", "warn")
        elif rc == 0 and verify:
            tracker.transition(JobPhase.VERIFYING, "Independent read-back verification against image hash")
            log("Verifying - re-reading the drive and comparing against the image ...")
            ok = _flash_verify(phys, img_bytes, disk_len, src_hash, q, cancel_event)
            if ok is None:
                log("Verification cancelled - the flash itself completed, it just "
                    "hasn't been checked.", "warn")
                rc = 2
            elif not ok:
                rc = 1
            else:
                tracker.verified_sha256 = src_hash or ""
    finally:
        try:
            handle.close()
        except Exception:
            ignored()

    if rc == 0 and body.get("freshSignature"):
        log("Giving the drive a new disk ID so Windows doesn't confuse it with the original ...")
        try:
            _diskpart_regenerate_disk_signature(disk_num, q)
        except Exception as exc:
            log(f"Couldn't assign a new disk ID: {exc}", "warn")

    if rc != 2:
        # Make Windows notice the new partition layout right now.
        try:
            with _Win32RawHandle(phys, writable=False) as h2:
                h2.ioctl(_IOCTL_DISK_UPDATE_PROPERTIES)
        except Exception:
            ignored()
    if rc == 0:
        log("Flash complete. If Windows offers to format the drive, choose Cancel "
            "- that's just Windows not recognising the image's filesystem.", "success")
        tracker.transition(JobPhase.COMPLETED, "Flash completed and verified")
    elif rc == 2:
        tracker.transition(JobPhase.CANCELLED, "Flash or verification cancelled")
    else:
        log(recovery_guidance("flash_image", "failed", irreversible_reached=tracker.irreversible_reached), "warn")
        tracker.transition(JobPhase.FAILED, f"Flash failed (rc={rc})")
    q.put({"type": "done", "rc": rc})


_SMART_CLONE_SKIP_DIRS = {
    "system volume information",
    "$recycle.bin",
    "found.000",
    "lost+found",
    ".trashes",
}


def _collect_tree_files(root: Path) -> Tuple[int, List[Tuple[str, int]]]:
    """Walk *root* skipping OS metadata folders and return (total_bytes, [(rel_path, size), ...])."""
    total = 0
    items: List[Tuple[str, int]] = []
    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d.lower() not in _SMART_CLONE_SKIP_DIRS)
        cur_p = Path(cur)
        for fn in sorted(files):
            fp = cur_p / fn
            try:
                st = fp.stat()
            except OSError:
                continue
            rel = str(fp.relative_to(root))
            total += int(st.st_size)
            items.append((rel, int(st.st_size)))
    return total, items


def _smart_copy_tree(
    src_root: Path,
    dst_root: Path,
    rel_files: List[Tuple[str, int]],
    total_bytes: int,
    q: queue.Queue,
    *,
    verify: bool = True,
    cancel_event: Optional[threading.Event] = None,
    chunk_size: int = 4 * 1024 * 1024,
) -> int:
    """Copy *rel_files* from *src_root* to *dst_root* with smooth progress and optional SHA-256 verification."""
    copied = 0
    last_pct = -1
    last_emit_t = 0.0
    start_t = time.time()
    digests: Dict[str, Tuple[str, int]] = {}

    def _emit(prefix: str, done_b: int, tot_b: int, t0: float):
        nonlocal last_pct, last_emit_t
        now = time.time()
        pct = int(done_b / tot_b * 100) if tot_b else 100
        if (now - last_emit_t) >= 0.5 or pct != last_pct:
            pct, label = _copy_progress_label(done_b, tot_b, now - t0, prefix)
            last_pct, last_emit_t = pct, now
            q.put({"type": "progress", "pct": pct, "label": label})

    for rel, fsize in rel_files:
        if cancel_event is not None and cancel_event.is_set():
            q.put({"type": "log", "text": "Fast clone cancelled by user."})
            return 2
        sp = src_root / rel
        dp = dst_root / rel
        dp.parent.mkdir(parents=True, exist_ok=True)
        fh = hashlib.sha256() if verify else None
        partial = False
        try:
            with open(sp, "rb") as rf, open(dp, "wb") as wf:
                partial = True
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("cancelled")
                    buf = rf.read(chunk_size)
                    if not buf:
                        break
                    wf.write(buf)
                    if fh is not None:
                        fh.update(buf)
                    copied += len(buf)
                    _emit("Cloning files", copied, total_bytes, start_t)
                wf.flush()
            partial = False
            try:
                shutil.copystat(str(sp), str(dp))
            except Exception:
                ignored()
            if fh is not None:
                digests[rel] = (fh.hexdigest(), fsize)
        except InterruptedError:
            if partial:
                try:
                    dp.unlink(missing_ok=True)
                except Exception:
                    ignored()
            q.put({"type": "log", "text": "Fast clone cancelled by user."})
            return 2
        except Exception as exc:
            if partial:
                try:
                    dp.unlink(missing_ok=True)
                except Exception:
                    ignored()
            q.put({"type": "error", "text": f"Failed copying {rel}: {exc}"})
            return 1

    if verify and digests:
        q.put({"type": "log", "text": f"Verifying {len(digests)} copied file(s) ..."})
        v_done = 0
        last_pct = -1
        last_emit_t = 0.0
        v_t0 = time.time()
        for rel, (expected_hex, _sz) in digests.items():
            dp = dst_root / rel
            vh = hashlib.sha256()
            try:
                with open(dp, "rb") as rf:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            q.put({"type": "log", "text": "Verification cancelled by user."})
                            return 2
                        buf = rf.read(chunk_size)
                        if not buf:
                            break
                        vh.update(buf)
                        v_done += len(buf)
                        _emit("Verifying files", v_done, total_bytes, v_t0)
            except Exception as exc:
                q.put({"type": "error", "text": f"Verification read failed for {rel}: {exc}"})
                return 1
            if vh.hexdigest() != expected_hex:
                q.put({"type": "error", "text": f"Verification FAILED for {rel} (SHA-256 mismatch)."})
                return 1
        q.put({"type": "log", "text": "File verification passed - all copied files match the source."})
    return 0


def _mbr_trimmed_clone_bytes(src_path: str, cap_bytes: int, src_device: str,
                             q: queue.Queue) -> int:
    """For non-GPT (MBR) raw disks with large unallocated space at the end, trim copy at last partition end."""
    if not cap_bytes:
        return cap_bytes
    try:
        with _open_copy_endpoint(src_path, writable=False) as f:
            head = f.read(1024)
        if len(head) >= 520 and head[512:520] == b"EFI PART":
            return cap_bytes  # GPT places its backup header at the final sectors of the disk
    except Exception:
        return cap_bytes

    max_end = 0
    try:
        if IS_WINDOWS and str(src_device).isdigit():
            parts = _windows_partition_layout(int(src_device))
            if parts:
                max_end = max(int(start) + int(length) for start, length in parts)
        elif not IS_WINDOWS and src_device:
            parts = _linux_partition_layout(src_device)
            if parts:
                max_end = max((int(start_sec) + int(size_sec)) * 512 for start_sec, size_sec in parts)
    except Exception:
        return cap_bytes

    if max_end > 0:
        margin = 4 * 1024 * 1024
        trimmed = min(cap_bytes, max_end + margin)
        if trimmed < cap_bytes - 64 * 1024 * 1024:
            q.put({"type": "log",
                   "text": f"Trimming unallocated trailing space: cloning "
                           f"{trimmed / 1024**3:.1f} GB instead of {cap_bytes / 1024**3:.1f} GB."})
            return trimmed
    return cap_bytes


def _run_diskpart_lines(lines: List[str], q: queue.Queue, timeout: int = 30) -> int:
    """Execute a list of diskpart script lines with retry on transient readiness errors."""
    fd_, tmp_path_ = tempfile.mkstemp(suffix=".txt", prefix="yumidiskpart-")
    try:
        with os.fdopen(fd_, "w", newline="") as f_:
            f_.write("\r\n".join(lines) + "\r\n")
        rc_ = 1
        for attempt in range(1, 4):
            proc = _popen(
                ["diskpart", "/S", tmp_path_],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )
            for line in proc.stdout:
                stripped = line.rstrip()
                if stripped:
                    q.put({"type": "log", "text": stripped})
            proc.wait(timeout=timeout)
            rc_ = proc.returncode
            if rc_ == 0:
                return 0
            hint, retryable = _diskpart_rc_hint(rc_)
            if retryable and attempt < 3:
                q.put({"type": "warn", "text": f"{hint} (attempt {attempt}/3)"})
                time.sleep(2.5)
                continue
            q.put({"type": "error", "text": hint})
            return rc_
        return rc_
    finally:
        try:
            os.unlink(tmp_path_)
        except OSError:
            ignored()


def _win_disk_drive_letter(disk_num, part_num: Optional[int] = None) -> str:
    """Return assigned Windows drive letter (e.g. 'F:') for Disk *disk_num*, or ''.

    When *part_num* is None, prefers the largest lettered partition so a small
    EFI System Partition is never picked over the main data volume.
    """
    try:
        filt = f"$_.PartitionNumber -eq {int(part_num)}" if part_num is not None else "$_.DriveLetter"
        cmd = (
            f"(Get-Partition -DiskNumber {int(disk_num)} -ErrorAction SilentlyContinue | "
            f"Where-Object {{ $_.DriveLetter -and ({filt}) }} | "
            f"Sort-Object Size -Descending | Select-Object -First 1 -ExpandProperty DriveLetter)"
        )
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            text=True, errors="replace", timeout=8,
        ).strip().upper()
        ch = re.sub(r"[^A-Z]", "", out)[:1]
        return f"{ch}:" if ch else ""
    except Exception:
        return ""


def _safe_volume_label(label: str, fs: str) -> str:
    """Return a diskpart/mkfs-safe volume label bounded by filesystem limits."""
    cleaned = re.sub(r'[^A-Za-z0-9 _.-]+', "", str(label or "USB")).strip() or "USB"
    return cleaned[:11] if fs.upper() == "FAT32" else cleaned[:32]


def _copy_mbr_bootcode_if_bios(src_disk: str, dst_disk: str, src_root: Path,
                                dst_letter: str, q: queue.Queue) -> None:
    """Copy MBR bootstrap bytes (0..440) when source is MBR BIOS-bootable, preserving dst partition table."""
    if not IS_WINDOWS or not (str(src_disk).isdigit() and str(dst_disk).isdigit()):
        return
    bios_markers = ("bootmgr", "ntldr", "grldr", "ldlinux.sys")
    has_bios = (
        any((src_root / m).exists() for m in bios_markers)
        or any((src_root / d).is_dir() for d in ("boot", "isolinux", "syslinux"))
    )
    if not has_bios:
        return
    try:
        with _Win32RawHandle(f"\\\\.\\PhysicalDrive{src_disk}", writable=False) as hs:
            src_head = hs.read(1024)
        if len(src_head) < 1024 or src_head[512:520] == b"EFI PART" or src_head[510:512] != b"\x55\xAA":
            return
        lock_h = _win32_lock_and_dismount_letter(dst_letter, q, quiet_missing=True) if dst_letter else None
        try:
            with _Win32RawHandle(f"\\\\.\\PhysicalDrive{dst_disk}", writable=True) as hd:
                dst_mbr = hd.read(512)
                if len(dst_mbr) == 512 and dst_mbr[510:512] == b"\x55\xAA":
                    patched = src_head[:440] + dst_mbr[440:512]
                    hd.seek(0)
                    hd.write(patched)
                    hd.flush()
                    q.put({"type": "log", "text": "Copied MBR bootstrap code for BIOS boot compatibility."})
        finally:
            if lock_h is not None:
                lock_h.close()
    except Exception:
        ignored()


_AUX_PART_MAX_BYTES = 512 * 1024 * 1024


def _inspect_source_partitions(src_device: str, parts: Optional[List[Tuple[int, int]]]) -> dict:
    """Inspect source partition headers on Windows/Linux without altering anything.

    Returns a dict:
      disk_style: 'mbr' | 'gpt' | ''
      has_vtoyefi: bool
      aux_fat: Optional[Tuple[int, int, str]]   # (start, length, kind: 'efi'|'fat')
      unsupported_multi: bool
    """
    info = {
        "disk_style": "",
        "has_vtoyefi": False,
        "aux_fat": None,
        "unsupported_multi": False,
    }
    if not parts or len(parts) <= 1:
        return info

    # Determine the single largest partition as main data volume; all others are auxiliary.
    main_idx = max(range(len(parts)), key=lambda idx: parts[idx][1])
    aux_entries = [(idx, parts[idx][0], parts[idx][1]) for idx in range(len(parts)) if idx != main_idx]
    total_aux = sum(length for _, _, length in aux_entries)
    if any(length > _AUX_PART_MAX_BYTES for _, _, length in aux_entries) or total_aux > _AUX_PART_MAX_BYTES:
        info["unsupported_multi"] = True
        return info

    if IS_WINDOWS and str(src_device).isdigit():
        try:
            with _Win32RawHandle(f"\\\\.\\PhysicalDrive{int(src_device)}", writable=False) as hs:
                head = hs.read(1024)
                if len(head) >= 520 and head[512:520] == b"EFI PART":
                    info["disk_style"] = "gpt"
                elif len(head) >= 512 and head[510:512] == b"\x55\xAA":
                    info["disk_style"] = "mbr"
                fat_helpers = []
                for _idx, p_start, p_len in aux_entries:
                    hs.seek(p_start)
                    bsec = hs.read(512)
                    if not bsec or not any(bsec):
                        continue  # Empty / MSR partition (no filesystem)
                    if 20 * 1024 * 1024 <= p_len <= 64 * 1024 * 1024 and b"VTOYEFI" in bsec:
                        info["has_vtoyefi"] = True
                        return info
                    if len(bsec) >= 512 and bsec[510:512] == b"\x55\xAA":
                        tag = bsec[54:90].upper()
                        if b"FAT" in tag or b"EFI" in tag:
                            kind = "efi" if (b"EFI" in tag or info["disk_style"] == "gpt") else "fat"
                            fat_helpers.append((p_start, p_len, kind))
                        else:
                            # Non-FAT boot/OS auxiliary partition (e.g. ext2/ext4 /boot) -> keep raw safety
                            info["unsupported_multi"] = True
                            return info
                if len(fat_helpers) > 1:
                    info["unsupported_multi"] = True
                    return info
                if len(fat_helpers) == 1:
                    info["aux_fat"] = fat_helpers[0]
                return info
        except Exception:
            # Couldn't open raw device (e.g. test mock / unprivileged) -> allow if tiny (<= 128 MB) MSR/VTOYEFI check
            for _idx, _p_start, p_len in aux_entries:
                if p_len > 128 * 1024 * 1024:
                    info["unsupported_multi"] = True
                    return info
            return info

    # Linux / POSIX path: check lsblk partition labels & fstypes
    if not IS_WINDOWS and src_device:
        try:
            out = _check_output(
                ["lsblk", "-J", "-b", "-o", "NAME,FSTYPE,LABEL,SIZE", str(src_device)],
                text=True, timeout=6,
            )
            data = json.loads(out)
            devs = data.get("blockdevices") or []
            children = devs[0].get("children", []) if devs else []
            non_main = sorted(children, key=lambda c: int(c.get("size") or 0))[:-1]
            fat_helpers = []
            for p_idx, ch in enumerate(non_main):
                sz = int(ch.get("size") or 0)
                lbl = str(ch.get("label") or "").strip().upper()
                fs = str(ch.get("fstype") or "").strip().lower()
                if lbl == "VTOYEFI" and 20 * 1024 * 1024 <= sz <= 64 * 1024 * 1024:
                    info["has_vtoyefi"] = True
                    return info
                if not fs:
                    continue  # MSR / BIOS-boot empty partition
                if fs in ("vfat", "fat16", "fat32", "msdos"):
                    if p_idx < len(aux_entries):
                        fat_helpers.append((aux_entries[p_idx][1], sz, "efi" if lbl in ("EFI", "ESP") else "fat"))
                    else:
                        info["unsupported_multi"] = True
                        return info
                else:
                    info["unsupported_multi"] = True
                    return info
            if len(fat_helpers) > 1:
                info["unsupported_multi"] = True
                return info
            if len(fat_helpers) == 1:
                info["aux_fat"] = fat_helpers[0]
            return info
        except Exception:
            pass
    info["unsupported_multi"] = True
    return info


def _copy_raw_partition_slice(src_path: str, src_offset: int, dst_path: str,
                              dst_offset: int, length: int, q: queue.Queue,
                              dst_letter: str = "") -> bool:
    """Copy a small auxiliary partition (e.g. EFI/UEFI:NTFS <= 512 MB) raw bytes cleanly."""
    lock_h = _win32_lock_and_dismount_letter(dst_letter, q, quiet_missing=True) if (IS_WINDOWS and dst_letter) else None
    try:
        with _open_copy_endpoint(src_path, writable=False) as rf, \
             _open_copy_endpoint(dst_path, writable=True) as wf:
            rf.seek(src_offset)
            buf_sz = 4 * 1024 * 1024
            first_head = rf.read(min(4096, length))
            remaining = length - len(first_head)
            if first_head and remaining > 0:
                wf.seek(dst_offset + len(first_head))
                while remaining > 0:
                    chunk = rf.read(min(buf_sz, remaining))
                    if not chunk:
                        break
                    wf.write(chunk)
                    remaining -= len(chunk)
            if first_head:
                wf.seek(dst_offset)
                wf.write(first_head)
            wf.flush()
        return True
    except Exception as exc:
        q.put({"type": "warn", "text": f"Auxiliary boot partition copy warning: {exc}"})
        return False
    finally:
        if lock_h is not None:
            lock_h.close()


_GPT_EFI_TYPE_GUID = uuid.UUID("C12A7328-F81F-11D2-BA4B-00A0C93EC93B")
_GPT_BASIC_DATA_GUID = uuid.UUID("EBD0A0A2-B9E5-4433-87C0-68B6B72699C7")
_IOCTL_DISK_CREATE_DISK = 0x0007C058
_IOCTL_DISK_SET_DRIVE_LAYOUT_EX = 0x00070054


def _build_gpt_layout_blobs(
    total_sectors: int,
    part_specs: List[Tuple[int, int, str, str]],
) -> dict:
    """Build protective MBR + primary/backup GPT headers & entry arrays (512B sectors).

    *part_specs*: [(first_lba, last_lba_inclusive, kind ('efi'|'data'), label), ...]
    """
    if total_sectors < 2048:
        raise ValueError("Disk too small for GPT layout")
    first_usable = 34
    last_usable = total_sectors - 34

    pmbr = bytearray(512)
    prot_sectors = min(0xFFFFFFFF, total_sectors - 1)
    pmbr[446:462] = struct.pack(
        "<B3BB3BII",
        0x00, 0x00, 0x02, 0x00, 0xEE, 0xFF, 0xFF, 0xFF, 1, prot_sectors,
    )
    pmbr[510:512] = b"\x55\xAA"

    entries = bytearray(128 * 128)
    for idx, (f_lba, l_lba, kind, label) in enumerate(part_specs):
        if idx >= 128:
            break
        t_guid = _GPT_EFI_TYPE_GUID if kind == "efi" else _GPT_BASIC_DATA_GUID
        u_guid = uuid.uuid4()
        u_name = (label or ("EFI system partition" if kind == "efi" else "Basic data partition"))
        name_bytes = u_name.encode("utf-16-le")[:72].ljust(72, b"\x00")
        attrs = 0
        off = idx * 128
        entries[off:off + 128] = struct.pack(
            "<16s16sQQQ72s",
            t_guid.bytes_le, u_guid.bytes_le, int(f_lba), int(l_lba), attrs, name_bytes,
        )

    entries_bytes = bytes(entries)
    entries_crc = zlib.crc32(entries_bytes) & 0xFFFFFFFF
    disk_guid = uuid.uuid4()

    def _mk_hdr(my_lba: int, alt_lba: int, ent_lba: int) -> bytes:
        hdr0 = struct.pack(
            "<8sIIIIQQQQ16sQIII",
            b"EFI PART", 0x00010000, 92, 0, 0,
            my_lba, alt_lba, first_usable, last_usable,
            disk_guid.bytes_le, ent_lba, 128, 128, entries_crc,
        )
        hcrc = zlib.crc32(hdr0) & 0xFFFFFFFF
        hdr = hdr0[:16] + struct.pack("<I", hcrc) + hdr0[20:]
        return hdr.ljust(512, b"\x00")

    return {
        "pmbr": bytes(pmbr),
        "primary_hdr": _mk_hdr(1, total_sectors - 1, 2),
        "entries": entries_bytes,
        "backup_hdr": _mk_hdr(total_sectors - 1, 1, total_sectors - 33),
        "backup_entries_offset": (total_sectors - 33) * 512,
        "backup_hdr_offset": (total_sectors - 1) * 512,
    }


def _build_mbr_layout_blob(
    total_sectors: int,
    part_specs: List[Tuple[int, int, int, bool]],
) -> bytes:
    """Build a standard 512-byte MBR partition sector.

    *part_specs*: [(first_lba, num_sectors, part_type, active), ...]
    """
    mbr = bytearray(512)
    sig = int.from_bytes(secrets.token_bytes(4), "little") or 0x59554D49
    mbr[440:444] = struct.pack("<I", sig)
    for idx, (f_lba, n_sec, ptype, active) in enumerate(part_specs[:4]):
        off = 446 + idx * 16
        boot = 0x80 if active else 0x00
        mbr[off:off + 16] = struct.pack(
            "<B3BB3BII",
            boot, 0xFE, 0xFF, 0xFF, ptype & 0xFF, 0xFE, 0xFF, 0xFF,
            min(0xFFFFFFFF, int(f_lba)),
            min(0xFFFFFFFF, min(int(n_sec), max(1, total_sectors - int(f_lba)))),
        )
    mbr[510:512] = b"\x55\xAA"
    return bytes(mbr)


def _build_win32_create_disk_and_layout_ex(
    total_sectors: int,
    use_gpt: bool,
    part_specs: list,
) -> Tuple[bytes, bytes]:
    """Build Win32 IOCTL_DISK_CREATE_DISK and IOCTL_DISK_SET_DRIVE_LAYOUT_EX payloads.

    For *use_gpt*=True: *part_specs* items are (first_lba, last_lba_inclusive, kind, label).
    For *use_gpt*=False: *part_specs* items are (first_lba, num_sectors, mbr_type, active).
    """
    disk_guid = uuid.uuid4()
    if use_gpt:
        create_buf = struct.pack("<I16sI", 1, disk_guid.bytes_le, 128)
        first_usable = 34 * 512
        usable_len = max(0, (total_sectors - 67) * 512)
        hdr = struct.pack("<II16sqqII", 1, len(part_specs), disk_guid.bytes_le, first_usable, usable_len, 128, 0)
        parts_buf = bytearray()
        for pno, (f_lba, l_lba, kind, label) in enumerate(part_specs, start=1):
            t_guid = _GPT_EFI_TYPE_GUID if kind == "efi" else _GPT_BASIC_DATA_GUID
            u_guid = uuid.uuid4()
            u_name = (label or ("EFI system partition" if kind == "efi" else "Basic data partition"))
            name_bytes = u_name.encode("utf-16-le")[:72].ljust(72, b"\x00")
            start_b = int(f_lba) * 512
            len_b = (int(l_lba) - int(f_lba) + 1) * 512
            parts_buf += struct.pack(
                "<IIqqIBBH16s16sQ72s",
                1, 0, start_b, len_b, pno, 1, 0, 0,
                t_guid.bytes_le, u_guid.bytes_le, 0, name_bytes,
            )
        return create_buf, hdr + bytes(parts_buf)

    sig = int.from_bytes(secrets.token_bytes(4), "little") or 0x59554D49
    create_buf = struct.pack("<II", 0, sig) + b"\x00" * 16
    hdr = struct.pack("<III", 0, len(part_specs), sig) + b"\x00" * 36
    parts_buf = bytearray()
    for pno, (f_lba, n_sec, ptype, active) in enumerate(part_specs, start=1):
        start_b = int(f_lba) * 512
        len_b = int(n_sec) * 512
        u_guid = uuid.uuid4()
        mbr_union = struct.pack("<BBBBI16s", ptype & 0xFF, 1 if active else 0, 1, 1, int(f_lba), u_guid.bytes_le)
        mbr_union = mbr_union.ljust(112, b"\x00")
        parts_buf += struct.pack("<IIqqIBBH", 0, 0, start_b, len_b, pno, 1, 0, 0) + mbr_union
    return create_buf, hdr + bytes(parts_buf)


def _patch_gpt_append_tail_partition(
    primary_hdr: bytes,
    entries_buf: bytes,
    tail_lba0: int,
    tail_lba1: int,
    kind: str,
    label: str = "EFI system partition",
) -> dict:
    """Append a 2nd GPT partition into slot 1 while preserving Partition 1 intact."""
    if len(primary_hdr) < 512 or primary_hdr[0:8] != b"EFI PART":
        raise ValueError("Invalid primary GPT header")
    _, rev, hdr_sz, _, _, my_lba, alt_lba, first_u, last_u, disk_guid_b, ent_lba, num_ent, ent_sz, _ = struct.unpack_from(
        "<8sIIIIQQQQ16sQIII", primary_hdr, 0
    )
    if tail_lba1 > last_u or tail_lba0 < first_u or tail_lba1 < tail_lba0:
        raise ValueError(f"Tail LBA range {tail_lba0}..{tail_lba1} out of usable GPT bounds {first_u}..{last_u}")

    ent_arr = bytearray(entries_buf)
    t_guid = _GPT_EFI_TYPE_GUID if kind == "efi" else _GPT_BASIC_DATA_GUID
    u_guid = uuid.uuid4()
    name_b = label.encode("utf-16-le")[:72].ljust(72, b"\x00")
    off = ent_sz  # slot 1
    ent_arr[off:off + 128] = struct.pack(
        "<16s16sQQQ72s",
        t_guid.bytes_le, u_guid.bytes_le, int(tail_lba0), int(tail_lba1), 0, name_b,
    )
    new_entries = bytes(ent_arr)
    new_ecrc = zlib.crc32(new_entries) & 0xFFFFFFFF
    ent_sectors = (num_ent * ent_sz + 511) // 512

    def _rebuild(m_lba: int, a_lba: int, e_lba: int) -> bytes:
        h0 = struct.pack(
            "<8sIIIIQQQQ16sQIII",
            b"EFI PART", rev, hdr_sz, 0, 0,
            m_lba, a_lba, first_u, last_u,
            disk_guid_b, e_lba, num_ent, ent_sz, new_ecrc,
        )
        hc = zlib.crc32(h0[:hdr_sz]) & 0xFFFFFFFF
        return (h0[:16] + struct.pack("<I", hc) + h0[20:]).ljust(512, b"\x00")

    return {
        "entries": new_entries,
        "primary_hdr": _rebuild(my_lba, alt_lba, ent_lba),
        "primary_hdr_offset": int(my_lba) * 512,
        "primary_entries_offset": int(ent_lba) * 512,
        "backup_hdr": _rebuild(alt_lba, my_lba, alt_lba - ent_sectors),
        "backup_hdr_offset": int(alt_lba) * 512,
        "backup_entries_offset": int(alt_lba - ent_sectors) * 512,
    }


def _patch_mbr_append_tail_partition(
    mbr_sector: bytes,
    tail_lba0: int,
    tail_sectors: int,
    ptype: int,
) -> bytes:
    """Write slot 1 (2nd primary partition) into an existing 512B MBR sector untouched at slot 0."""
    if len(mbr_sector) < 512 or mbr_sector[510:512] != b"\x55\xAA":
        raise ValueError("Invalid MBR sector")
    buf = bytearray(mbr_sector[:512])
    buf[462:478] = struct.pack(
        "<B3BB3BII",
        0x00, 0xFE, 0xFF, 0xFF, ptype & 0xFF, 0xFE, 0xFF, 0xFF,
        min(0xFFFFFFFF, int(tail_lba0)),
        min(0xFFFFFFFF, int(tail_sectors)),
    )
    return bytes(buf)


def _append_windows_tail_partition(
    src_device: str,
    dst_device: str,
    dst_letters: List[str],
    dst_removable: bool,
    aux_fat: Tuple[int, int, str],
    q: queue.Queue,
    mounted_letter: str = "",
) -> bool:
    """Append the <=512 MB auxiliary partition after Partition 1 cleanly via Win32 raw handles.

    Runs *after* Partition 1 has been created, formatted, and populated by diskpart so
    Microsoft VDS never rejects a 2nd partition on removable USB flash drives.
    """
    log = lambda m, t="log": q.put({"type": t, "text": m})
    aux_start, aux_len, aux_kind = aux_fat
    letters = list(dst_letters or [])
    if mounted_letter:
        ml = mounted_letter.rstrip("\\/")
        if ml and ml not in letters:
            letters.insert(0, ml)

    dst_phys = f"\\\\.\\PhysicalDrive{dst_device}"
    src_phys = f"\\\\.\\PhysicalDrive{src_device}"
    token = _prepare_disk_for_raw_write(dst_device, letters, dst_removable, q)
    try:
        with _Win32RawHandle(dst_phys, writable=True) as hd:
            disk_bytes = _handle_query_length(hd) or 0
            total_sectors = disk_bytes // 512
            if total_sectors < 4096:
                log("Destination disk too small to append boot partition.", "warn")
                return False

            align = 2048
            aux_sectors = ((max(align, (aux_len + 511) // 512) + align - 1) // align) * align

            hd.seek(512)
            p_hdr = hd.read(512)
            is_gpt = len(p_hdr) == 512 and p_hdr[0:8] == b"EFI PART"

            if is_gpt:
                ent_lba, num_ent, ent_sz = struct.unpack_from("<QII", p_hdr, 72)
                last_usable = struct.unpack_from("<Q", p_hdr, 48)[0]
                hd.seek(ent_lba * 512)
                ent_bytes = hd.read(num_ent * ent_sz)
                p1_last_lba = struct.unpack_from("<Q", ent_bytes, 40)[0]
                tail_lba0 = ((p1_last_lba + 1 + align - 1) // align) * align
                tail_lba1 = tail_lba0 + aux_sectors - 1
                if tail_lba1 > last_usable:
                    log("Insufficient trailing space on destination for EFI partition.", "warn")
                    return False
                copy_len = min(aux_len, (tail_lba1 - tail_lba0 + 1) * 512)
                log(f"Copying {copy_len / (1024**2):.1f} MB {aux_kind.upper()} boot partition after data volume ...")
                with _open_copy_endpoint(src_phys, writable=False) as rf:
                    rf.seek(aux_start)
                    hd.seek(tail_lba0 * 512)
                    rem = copy_len
                    while rem > 0:
                        chunk = rf.read(min(4 * 1024 * 1024, rem))
                        if not chunk:
                            break
                        if len(chunk) % 512:
                            chunk = chunk + b"\x00" * (512 - (len(chunk) % 512))
                        hd.write(chunk)
                        rem -= len(chunk)
                patched = _patch_gpt_append_tail_partition(
                    p_hdr, ent_bytes, tail_lba0, tail_lba1, aux_kind,
                    "EFI system partition" if aux_kind == "efi" else "FAT boot partition",
                )
                hd.seek(patched["backup_entries_offset"])
                hd.write(patched["entries"])
                hd.seek(patched["backup_hdr_offset"])
                hd.write(patched["backup_hdr"])
                hd.seek(patched["primary_entries_offset"])
                hd.write(patched["entries"])
                hd.seek(patched["primary_hdr_offset"])
                hd.write(patched["primary_hdr"])
            else:
                hd.seek(0)
                mbr = hd.read(512)
                p1_lba, p1_sec = struct.unpack_from("<II", mbr, 454)
                tail_lba0 = ((p1_lba + p1_sec + align - 1) // align) * align
                if tail_lba0 + aux_sectors > total_sectors - 1:
                    log("Insufficient trailing space on destination for boot partition.", "warn")
                    return False
                copy_len = min(aux_len, aux_sectors * 512)
                log(f"Copying {copy_len / (1024**2):.1f} MB {aux_kind.upper()} boot partition after data volume ...")
                with _open_copy_endpoint(src_phys, writable=False) as rf:
                    rf.seek(aux_start)
                    hd.seek(tail_lba0 * 512)
                    rem = copy_len
                    while rem > 0:
                        chunk = rf.read(min(4 * 1024 * 1024, rem))
                        if not chunk:
                            break
                        if len(chunk) % 512:
                            chunk = chunk + b"\x00" * (512 - (len(chunk) % 512))
                        hd.write(chunk)
                        rem -= len(chunk)
                ptype = 0xEF if aux_kind == "efi" else 0x0C
                new_mbr = _patch_mbr_append_tail_partition(mbr, tail_lba0, aux_sectors, ptype)
                hd.seek(0)
                hd.write(new_mbr)

            hd.flush()
            hd.ioctl(_IOCTL_DISK_UPDATE_PROPERTIES)
        return True
    except Exception as exc:
        log(f"Could not append auxiliary boot partition: {exc}", "warn")
        return False
    finally:
        _release_disk_after_raw_write(token, q)


def _create_windows_two_partition_fast_clone_layout(
    src_device: str,
    dst_device: str,
    dst_letters: List[str],
    dst_removable: bool,
    disk_style: str,
    aux_fat: Tuple[int, int, str],
    aux_first: bool,
    prep_fs: str,
    fat32_cap_mb: int,
    q: queue.Queue,
) -> Optional[Tuple[int, int]]:
    """Create a 2-partition GPT/MBR layout directly via Win32 raw handles.

    Avoids Windows DiskPart Virtual Disk Service rejecting a 2nd partition on a
    removable USB flash drive ("The operation is not supported on a non-empty
    removable disk"). Also streams the small <=512 MB auxiliary partition raw
    bytes before bringing the partition table online.

    Returns (aux_part_num, main_part_num) on success, or None on failure.
    """
    log = lambda m, t="log": q.put({"type": t, "text": m})
    aux_start, aux_len, aux_kind = aux_fat
    if _run_diskpart_lines([f"sel disk {dst_device}", "clean", "exit"], q) != 0:
        return None
    time.sleep(0.5)

    dst_phys = f"\\\\.\\PhysicalDrive{dst_device}"
    src_phys = f"\\\\.\\PhysicalDrive{src_device}"
    token = _prepare_disk_for_raw_write(dst_device, dst_letters, dst_removable, q)
    try:
        with _Win32RawHandle(dst_phys, writable=True) as hd:
            disk_bytes = _handle_query_length(hd) or 0
            if disk_bytes < 64 * 1024 * 1024:
                log(f"Disk {dst_device} size unavailable or too small for 2-partition Fast Clone.", "error")
                return None
            total_sectors = disk_bytes // 512
            align = 2048  # 1 MiB
            aux_sectors = ((aux_len + 512 - 1) // 512)
            # Round aux size up to 1 MiB boundary for clean Windows alignment
            aux_sectors = ((max(align, aux_sectors) + align - 1) // align) * align
            use_gpt = (disk_style == "gpt" and aux_kind == "efi")
            max_usable_end = (((total_sectors - (34 if use_gpt else 1)) // align) * align) - 1

            if aux_first:
                aux_lba0 = align
                aux_lba1 = aux_lba0 + aux_sectors - 1
                main_lba0 = aux_lba1 + 1
                if fat32_cap_mb:
                    cap_end = main_lba0 + (fat32_cap_mb * 2048) - 1
                    main_lba1 = min(max_usable_end, cap_end)
                else:
                    main_lba1 = max_usable_end
                aux_part_num, main_part_num = 1, 2
            else:
                main_lba0 = align
                if fat32_cap_mb:
                    cap_end = main_lba0 + (fat32_cap_mb * 2048) - 1
                    main_lba1 = min(max_usable_end - aux_sectors, cap_end)
                else:
                    main_lba1 = max_usable_end - aux_sectors
                aux_lba0 = main_lba1 + 1
                aux_lba1 = aux_lba0 + aux_sectors - 1
                main_part_num, aux_part_num = 1, 2

            if main_lba1 <= main_lba0 + align:
                log("Destination too small for auxiliary + main partition.", "error")
                return None

            copy_len = min(aux_len, (aux_lba1 - aux_lba0 + 1) * 512)
            log(f"Copying {copy_len / (1024**2):.1f} MB {aux_kind.upper()} boot partition ...")
            with _open_copy_endpoint(src_phys, writable=False) as rf:
                rf.seek(aux_start)
                hd.seek(aux_lba0 * 512)
                rem = copy_len
                while rem > 0:
                    chunk = rf.read(min(4 * 1024 * 1024, rem))
                    if not chunk:
                        break
                    if len(chunk) % 512:
                        chunk = chunk + b"\x00" * (512 - (len(chunk) % 512))
                    hd.write(chunk)
                    rem -= len(chunk)

            if use_gpt:
                specs = (
                    [(aux_lba0, aux_lba1, "efi", "EFI system partition"),
                     (main_lba0, main_lba1, "data", "Basic data partition")]
                    if aux_first else
                    [(main_lba0, main_lba1, "data", "Basic data partition"),
                     (aux_lba0, aux_lba1, "efi", "EFI system partition")]
                )
                specs_ioctl = specs
            else:
                aux_type = 0xEF if aux_kind == "efi" else 0x0C
                main_type = 0x0C if prep_fs == "FAT32" else 0x07
                specs_mbr = (
                    [(aux_lba0, aux_lba1 - aux_lba0 + 1, aux_type, True),
                     (main_lba0, main_lba1 - main_lba0 + 1, main_type, False)]
                    if aux_first else
                    [(main_lba0, main_lba1 - main_lba0 + 1, main_type, True),
                     (aux_lba0, aux_lba1 - aux_lba0 + 1, aux_type, False)]
                )
                specs_ioctl = specs_mbr

            ioctl_ok = False
            try:
                c_buf, l_buf = _build_win32_create_disk_and_layout_ex(total_sectors, use_gpt, specs_ioctl)
                hd.ioctl_buffered(_IOCTL_DISK_CREATE_DISK, c_buf, 0)
                hd.ioctl_buffered(_IOCTL_DISK_SET_DRIVE_LAYOUT_EX, l_buf, 0)
                ioctl_ok = True
            except Exception as io_exc:
                log(f"Kernel layout IOCTL note ({io_exc}); writing GPT/MBR directly ...", "log")

            if not ioctl_ok:
                if use_gpt:
                    gpt = _build_gpt_layout_blobs(total_sectors, specs)
                    hd.seek(gpt["backup_entries_offset"])
                    hd.write(gpt["entries"])
                    hd.seek(gpt["backup_hdr_offset"])
                    hd.write(gpt["backup_hdr"])
                    hd.seek(2 * 512)
                    hd.write(gpt["entries"])
                    hd.seek(512)
                    hd.write(gpt["primary_hdr"])
                    hd.seek(0)
                    hd.write(gpt["pmbr"])
                else:
                    mbr = _build_mbr_layout_blob(total_sectors, specs_mbr)
                    hd.seek(0)
                    hd.write(mbr)

            hd.flush()
            hd.ioctl(_IOCTL_DISK_UPDATE_PROPERTIES)
    except Exception as exc:
        log(f"Direct multi-partition layout write failed: {exc}", "error")
        return None
    finally:
        _release_disk_after_raw_write(token, q)

    # Rescan Windows storage cache so PnP & VDS register the new partitions immediately.
    try:
        _run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"Update-Disk -Number {int(dst_device)} -ErrorAction SilentlyContinue; "
             f"Update-HostStorageCache -ErrorAction SilentlyContinue"],
            capture_output=True, text=True, timeout=15,
        )
    except Exception:
        ignored()
    _wait_for_disk_volume(dst_device, timeout=10.0)
    time.sleep(0.8)
    return aux_part_num, main_part_num


def _win_ps_format_partition(disk_num, part_num: int, fs: str, label: str, q: queue.Queue) -> bool:
    """PowerShell / format.com fallback to format an existing partition and ensure a drive letter."""
    safe_fs = "FAT32" if fs.upper() == "FAT32" else ("NTFS" if fs.upper() == "NTFS" else "exFAT")
    safe_lbl = _safe_volume_label(label, fs).replace("'", "")
    cmd = (
        f"Update-Disk -Number {int(disk_num)} -ErrorAction SilentlyContinue; "
        f"Update-HostStorageCache -ErrorAction SilentlyContinue; "
        f"$p = Get-Partition -DiskNumber {int(disk_num)} -PartitionNumber {int(part_num)} -ErrorAction Stop; "
        f"if (-not $p.DriveLetter) {{ "
        f"  $p | Add-PartitionAccessPath -AssignDriveLetter -ErrorAction SilentlyContinue; "
        f"  Start-Sleep -Milliseconds 600; "
        f"  $p = Get-Partition -DiskNumber {int(disk_num)} -PartitionNumber {int(part_num)} -ErrorAction Stop "
        f"}}; "
        f"try {{ "
        f"  $p | Format-Volume -FileSystem {safe_fs} -NewFileSystemLabel '{safe_lbl}' -Confirm:$false -ErrorAction Stop | Out-Null; "
        f"  Write-Output 'PS_FORMAT_OK' "
        f"}} catch {{ "
        f"  if ($p.DriveLetter) {{ "
        f"    $dl = \"$($p.DriveLetter):\"; "
        f"    & cmd /c format $dl /FS:{safe_fs} /Q /V:\"{safe_lbl}\" /Y; "
        f"    if ($LASTEXITCODE -eq 0) {{ Write-Output 'CMD_FORMAT_OK'; exit 0 }} "
        f"  }}; "
        f"  throw "
        f"}}"
    )
    try:
        r = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                 capture_output=True, text=True, timeout=45)
        if r.stdout and r.stdout.strip():
            q.put({"type": "log", "text": r.stdout.strip()})
        if r.returncode == 0:
            return True
        if r.stderr and r.stderr.strip():
            q.put({"type": "warn", "text": r.stderr.strip()})
        return False
    except Exception as exc:
        q.put({"type": "warn", "text": f"PowerShell format fallback error: {exc}"})
        return False


def _try_fast_ventoy_clone(body: dict, q: queue.Queue, tracker: JobTracker,
                           _finish_clone) -> Optional[bool]:
    """Run fast file-level clone (without copying empty disk sectors) when eligible.

    Handles:
      1. YUMI / Ventoy prepared drives (including bare Ventoy disks with VTOYEFI).
      2. Single-partition formatted drives (FAT32 / exFAT / NTFS / ext4).
      3. Data drives paired with small auxiliary partitions (GPT MSR, <=512 MB EFI/FAT
         boot helpers such as UEFI:NTFS) without copying gigabytes of empty sectors.

    Returns None when fallback to sector-by-sector raw clone is appropriate, or
    True once the clone job has finished (success, cancel, or pre/post failure).
    """
    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    if not body.get("fastClone"):
        return None
    if not IS_WINDOWS and os.geteuid() != 0:
        log("Fast Clone requires root mount access on Linux - falling back to raw clone.", "warn")
        return None

    src_device = str(body.get("srcDevice") or "")
    src_path = str(body.get("srcPath") or "").strip()
    if not src_path:
        if IS_WINDOWS and src_device.isdigit():
            let = _win_disk_drive_letter(src_device)
            if let:
                src_path = f"{let}\\"
        elif not IS_WINDOWS and src_device:
            src_path = src_device
    if not src_path:
        log("Fast Clone skipped (source drive has no mounted volume) - using raw sector clone.", "warn")
        return None
    src_root = drive_root(src_path, readonly=True)
    if src_root is None or not src_root.is_dir():
        log(f"Fast Clone skipped (could not access filesystem at {src_path}) - using raw sector clone.", "warn")
        return None

    looks_ventoy = bool(body.get("srcHasVentoy")) or (src_root / "ventoy").is_dir() or (src_root / "YUMI").is_dir()
    dst_device = body.get("dstDevice", "")
    dst_bytes = int(body.get("dstBytes", 0) or 0)
    verify = bool(body.get("verify", True))
    dry_run = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")

    aux_fat: Optional[Tuple[int, int, str]] = None
    disk_style = ""
    parts: Optional[List[Tuple[int, int]]] = None
    if not looks_ventoy:
        try:
            parts = (_windows_partition_layout(int(src_device))
                     if (IS_WINDOWS and src_device.isdigit())
                     else (_linux_partition_layout(src_device) if src_device else None))
        except Exception:
            parts = None
        if parts is not None and len(parts) > 1:
            part_info = _inspect_source_partitions(src_device, parts)
            if part_info["has_vtoyefi"]:
                looks_ventoy = True
                log("Detected Ventoy VTOYEFI partition - using Fast Ventoy Clone.")
            elif part_info["unsupported_multi"]:
                log("Source has multiple large/OS partitions - using trimmed sector-by-sector clone.")
                return None
            else:
                aux_fat = part_info.get("aux_fat")
                disk_style = part_info.get("disk_style", "")
                if aux_fat is not None:
                    log(f"Detected small auxiliary {aux_fat[2].upper()} boot partition "
                        f"({aux_fat[1] / (1024**2):.1f} MB) - using Fast File Clone (skipping empty disk space).")
                else:
                    log("Detected auxiliary metadata/MSR partition - using Fast File Clone (skipping empty disk space).")

    prep_fs = str(body.get("srcFs") or "EXFAT").strip().upper()
    if prep_fs in ("FAT", "FAT12", "FAT16", "VFAT", "FAT32"):
        prep_fs = "FAT32"
    elif prep_fs not in ("EXFAT", "NTFS", "FAT32", "EXT4"):
        prep_fs = "EXFAT"
    if IS_WINDOWS and prep_fs == "EXT4":
        log("Source filesystem is EXT4 on Windows - using sector-by-sector clone.", "warn")
        return None
    prep_label = _safe_volume_label(str(body.get("srcLabel") or ("YUMI" if looks_ventoy else "USB")), prep_fs)

    used_bytes, rel_files = _collect_tree_files(src_root)
    aux_bytes = aux_fat[1] if aux_fat is not None else 0
    reserve_overhead = (96 * 1024 * 1024 if looks_ventoy else 32 * 1024 * 1024) + aux_bytes
    if dst_bytes and used_bytes > max(0, dst_bytes - reserve_overhead):
        msg = (f"Source files need {used_bytes / 1024**3:.1f} GB, which exceeds "
               f"destination usable capacity ({dst_bytes / 1024**3:.1f} GB).")
        log(msg, "error")
        _finish_clone(1, msg)
        return True

    # Windows diskpart cannot format FAT32 volumes > 32 GB (32768 MB).
    fat32_cap_mb = 0
    if not looks_ventoy and IS_WINDOWS and prep_fs == "FAT32" and dst_bytes > 32 * 1024**3:
        has_boot_dir = (src_root / "efi").is_dir() or (src_root / "boot").is_dir()
        if has_boot_dir and used_bytes <= 30 * 1024**3:
            fat32_cap_mb = 32000
            log("Destination exceeds Windows 32 GB FAT32 format limit - capping bootable FAT32 partition to 32 GB.")
        else:
            prep_fs = "EXFAT"
            prep_label = _safe_volume_label(prep_label, prep_fs)
            log("Source is FAT32 on a >32 GB disk - formatting destination as exFAT for Fast Clone.")

    if dry_run:
        kind = "YUMI/Ventoy bootloader install" if looks_ventoy else f"Quick-format ({prep_fs})"
        if aux_fat is not None:
            kind += f" + {aux_fat[1] / (1024**2):.1f} MB {aux_fat[2].upper()} boot partition"
        plan = [
            f"Fast Clone mode: {kind} + {len(rel_files)} files ({used_bytes / 1024**3:.2f} GB) — no empty volume sectors copied",
            f"Destination: Disk {dst_device}",
            f"Per-file SHA-256 verification: {verify}",
        ]
        q.put({"type": "dry_run", "operation": "clone_drive", "recoverable": False, "plan": plan})
        for ln in plan:
            log(f"[DRY RUN] {ln}")
        log(recovery_guidance("clone_drive", "dry_run"))
        _finish_clone(0, "Dry-run validated")
        return True

    tracker.transition(JobPhase.PREPARING, "Reconfirming destination identity before fast clone")
    expected_serial = body.get("expectedSerial", "")
    if IS_WINDOWS and str(dst_device).isdigit():
        ok_pre, why_pre, _ = _check_target(body.get("dstFingerprint"), disk_num=dst_device, erase=True)
        if not ok_pre:
            log(why_pre, "error")
            _finish_clone(1, why_pre)
            return True
        if expected_serial:
            id_pre = _windows_disk_identity_by_index(int(dst_device))
            if id_pre is None or (id_pre.get("serial") and id_pre["serial"] != expected_serial):
                msg = f"Disk {dst_device} identity/serial mismatch before prepare. Aborting safely."
                log(msg, "error")
                _finish_clone(1, msg)
                return True

    tracker.mark_irreversible()
    dst_root: Optional[Path] = None

    if looks_ventoy:
        log(f"Fast Clone: preparing Ventoy bootloader and copying {len(rel_files)} files "
            f"({used_bytes / (1024**3):.2f} GB) instead of full empty disk ...")
        from .jobs import run_prepare

        prep_body = {
            "mode": "install",
            "label": prep_label,
            "fs": prep_fs if prep_fs != "EXT4" else "EXFAT",
            "nosb": bool(body.get("srcNosb", False)),
            "fingerprint": body.get("dstFingerprint"),
            "cancel_event": cancel_event,
        }
        if IS_WINDOWS and str(dst_device).isdigit():
            prep_body["phys_drive"] = int(dst_device)
        else:
            prep_body["device"] = dst_device

        prep_q: queue.Queue = queue.Queue()
        prep_res = {"rc": 1, "device": None}

        def _run_prep():
            run_prepare(prep_body, prep_q)

        t = threading.Thread(target=_run_prep, daemon=True)
        t.start()
        while True:
            msg = prep_q.get()
            if msg.get("type") == "done":
                prep_res["rc"] = int(msg.get("rc", 1))
                prep_res["device"] = msg.get("device")
                break
            q.put(msg)
        t.join(timeout=2.0)

        if prep_res["rc"] != 0:
            _finish_clone(prep_res["rc"], "Fast clone bootloader prepare step failed")
            return True

        candidates = []
        if prep_res.get("device"):
            d_dev = str(prep_res["device"])
            candidates.append(f"{d_dev}:\\" if (IS_WINDOWS and len(d_dev.rstrip(":\\")) == 1) else d_dev)
        if not IS_WINDOWS and dst_device:
            candidates.append(str(dst_device))
        for _ in range(10):
            if IS_WINDOWS and str(dst_device).isdigit() and not candidates:
                live_l = _win_disk_drive_letter(dst_device)
                if live_l:
                    candidates.append(f"{live_l}\\")
            for cand in candidates:
                dst_root = drive_root(cand)
                if dst_root is not None and dst_root.is_dir():
                    break
            if dst_root is not None:
                break
            time.sleep(0.5)
        if dst_root is None and IS_WINDOWS and str(dst_device).isdigit():
            _run_diskpart_lines([f"sel disk {dst_device}", "sel partition 1", "assign", "exit"], q)
            live_l = _win_disk_drive_letter(dst_device)
            if live_l:
                dst_root = drive_root(f"{live_l}\\")
    elif IS_WINDOWS and str(dst_device).isdigit():
        log(f"Fast Clone: quick-formatting Disk {dst_device} ({prep_fs}) and copying {len(rel_files)} files "
            f"({used_bytes / (1024**3):.2f} GB) instead of full empty disk ...")
        dst_letters = [l for l in (body.get("dstLetters") or []) if l]
        _diskpart_clear_readonly(dst_device, q)
        for letter in dst_letters:
            pre_lock = _win32_lock_and_dismount_letter(letter, q, quiet_missing=True)
            if pre_lock is not None:
                pre_lock.close()

        # Strategy for Windows removable disks: create & format ONLY Partition 1 (main
        # data volume) while leaving unallocated space at the end if aux_fat is present.
        # That keeps DiskPart / VDS strictly single-partition (eliminating 0x8004255B and
        # 0x8004255C errors on removable USB sticks). After copying files cleanly, we
        # append the <=512 MB EFI/FAT partition at the tail via raw GPT/MBR patch.
        use_gpt = False
        main_size_clause = f" size={fat32_cap_mb}" if fat32_cap_mb else ""
        if aux_fat is not None:
            aux_start, aux_len, aux_kind = aux_fat
            aux_mb = max(1, (aux_len + 1024 * 1024 - 1) // (1024 * 1024))
            dst_mb = (dst_bytes // (1024 * 1024)) if dst_bytes else 0
            if dst_mb > aux_mb + 48:
                main_mb = min(fat32_cap_mb, dst_mb - aux_mb - 8) if fat32_cap_mb else (dst_mb - aux_mb - 8)
                main_size_clause = f" size={main_mb}"
                use_gpt = (disk_style == "gpt" and aux_kind == "efi")
            else:
                aux_fat = None

        create_lines = [
            f"sel disk {dst_device}",
            "clean",
            "convert gpt" if use_gpt else "convert mbr",
            f"create partition primary{main_size_clause}",
        ]
        if not use_gpt:
            create_lines.append("active")
        create_lines.append("exit")

        rc_fmt = _run_diskpart_lines(create_lines, q)
        if rc_fmt != 0:
            _finish_clone(1, f"Could not partition Disk {dst_device} for file-only clone.")
            return True
        _wait_for_disk_volume(dst_device)

        dst_ch = re.sub(r"[^A-Za-z]", "", str(dst_letters[0]))[:1].upper() if dst_letters else ""
        assign_line = f"assign letter={dst_ch}" if dst_ch else "assign"
        dp_fs = "fat32" if prep_fs == "FAT32" else prep_fs.lower()
        format_lines = [
            f"sel disk {dst_device}",
            "sel partition 1",
            f'format fs={dp_fs} quick label="{prep_label}"',
            assign_line,
            "exit",
        ]
        rc_fmt = _run_diskpart_lines(format_lines, q)
        if rc_fmt != 0:
            log("DiskPart partition format failed - retrying via PowerShell Format-Volume ...", "warn")
            if _win_ps_format_partition(dst_device, 1, prep_fs, prep_label, q):
                rc_fmt = 0
                dst_ch = ""
        if rc_fmt != 0:
            _finish_clone(1, f"Could not quick-format Disk {dst_device} as {prep_fs}.")
            return True
        assigned = f"{dst_ch}:" if dst_ch else _win_disk_drive_letter(dst_device, part_num=1)
        if assigned and not use_gpt:
            _copy_mbr_bootcode_if_bios(src_device, str(dst_device), src_root, assigned, q)
        for _ in range(10):
            cand = assigned or _win_disk_drive_letter(dst_device, part_num=1)
            if cand:
                dst_root = drive_root(f"{cand}\\")
                if dst_root is not None and dst_root.is_dir():
                    break
            live_let = _win_disk_drive_letter(dst_device, part_num=1)
            if live_let and live_let != cand:
                dst_root = drive_root(f"{live_let}\\")
                if dst_root is not None and dst_root.is_dir():
                    break
            time.sleep(0.5)
    elif not IS_WINDOWS and dst_device:
        # Linux root path: partition + mkfs (+ tiny aux FAT partition if present) + copy used files only
        log(f"Fast Clone: quick-formatting {dst_device} ({prep_fs}) and copying {len(rel_files)} files ...")
        qdst = shlex.quote(str(dst_device))
        qlabel = shlex.quote(str(prep_label))
        qsrc_dev = shlex.quote(str(src_device))
        mkfs_map = {
            "FAT32": ("fat32", f"mkfs.vfat -F 32 -n {qlabel}"),
            "EXFAT": ("ntfs", f"mkfs.exfat -n {qlabel}"),
            "NTFS": ("ntfs", f"mkfs.ntfs -Q -L {qlabel}"),
            "EXT4": ("ext4", f"mkfs.ext4 -F -L {qlabel}"),
        }
        part_type, mkfs_cmd = mkfs_map.get(prep_fs, mkfs_map["EXFAT"])
        if aux_fat is not None:
            aux_start, aux_len, aux_kind = aux_fat
            aux_mb = max(1, (aux_len + 1024 * 1024 - 1) // (1024 * 1024))
            dst_mb = max(aux_mb + 32, (dst_bytes // (1024 * 1024)) if dst_bytes else 1024)
            main_part = max(parts, key=lambda p: p[1]) if parts else (0, 0)
            aux_first = aux_start < main_part[0]
            if aux_first:
                aux_end_mb = 1 + aux_mb
                script = (
                    f"set -euo pipefail\n"
                    f"fail() {{ echo \"ERROR: $*\" >&2; exit 1; }}\n"
                    f"DEV={qdst}\n"
                    f"for P in \"$DEV\"?*; do [ -b \"$P\" ] && umount \"$P\" 2>/dev/null || true; done\n"
                    f"parted -s \"$DEV\" mklabel msdos "
                    f"mkpart primary fat32 1MiB {aux_end_mb}MiB "
                    f"mkpart primary {part_type} {aux_end_mb}MiB 100% set 2 boot on\n"
                    f"udevadm settle 2>/dev/null || sleep 1\n"
                    f"PA=\"${{DEV}}1\"; [ -b \"$PA\" ] || PA=\"${{DEV}}p1\"\n"
                    f"PM=\"${{DEV}}2\"; [ -b \"$PM\" ] || PM=\"${{DEV}}p2\"\n"
                    f"{mkfs_cmd} \"$PM\"\n"
                    f"dd if={qsrc_dev} of=\"$PA\" bs=4M skip={int(aux_start)} "
                    f"count={int(aux_len)} iflag=skip_bytes,count_bytes 2>/dev/null || true\n"
                )
            else:
                main_end_mb = dst_mb - aux_mb - 2
                script = (
                    f"set -euo pipefail\n"
                    f"fail() {{ echo \"ERROR: $*\" >&2; exit 1; }}\n"
                    f"DEV={qdst}\n"
                    f"for P in \"$DEV\"?*; do [ -b \"$P\" ] && umount \"$P\" 2>/dev/null || true; done\n"
                    f"parted -s \"$DEV\" mklabel msdos "
                    f"mkpart primary {part_type} 1MiB {main_end_mb}MiB set 1 boot on "
                    f"mkpart primary fat32 {main_end_mb}MiB 100%\n"
                    f"udevadm settle 2>/dev/null || sleep 1\n"
                    f"P1=\"${{DEV}}1\"; [ -b \"$P1\" ] || P1=\"${{DEV}}p1\"\n"
                    f"P2=\"${{DEV}}2\"; [ -b \"$P2\" ] || P2=\"${{DEV}}p2\"\n"
                    f"{mkfs_cmd} \"$P1\"\n"
                    f"dd if={qsrc_dev} of=\"$P2\" bs=4M skip={int(aux_start)} "
                    f"count={int(aux_len)} iflag=skip_bytes,count_bytes 2>/dev/null || true\n"
                )
        else:
            script = (
                f"set -euo pipefail\n"
                f"fail() {{ echo \"ERROR: $*\" >&2; exit 1; }}\n"
                f"DEV={qdst}\n"
                f"for P in \"$DEV\"?*; do [ -b \"$P\" ] && umount \"$P\" 2>/dev/null || true; done\n"
                f"parted -s \"$DEV\" mklabel msdos mkpart primary {part_type} 1MiB 100% set 1 boot on\n"
                f"udevadm settle 2>/dev/null || sleep 1\n"
                f"PART=\"${{DEV}}1\"\n"
                f"[ -b \"$PART\" ] || PART=\"${{DEV}}p1\"\n"
                f"{mkfs_cmd} \"$PART\"\n"
            )
        script = _inject_linux_guard(script, str(dst_device), body.get("dstFingerprint"))
        rc_fmt = sudo_script(script, q)
        if rc_fmt != 0:
            _finish_clone(1, f"Could not quick-format {dst_device} as {prep_fs}.")
            return True
        for _ in range(10):
            dst_root = drive_root(str(dst_device))
            if dst_root is not None and dst_root.is_dir():
                break
            time.sleep(0.5)

    if dst_root is None:
        msg = "Destination formatted cleanly, but the partition did not mount yet."
        log(msg, "error")
        _finish_clone(1, msg)
        return True

    tracker.transition(JobPhase.EXECUTING, f"Fast copying {len(rel_files)} files to {dst_root}")
    rc = _smart_copy_tree(
        src_root, dst_root, rel_files, used_bytes, q,
        verify=verify, cancel_event=cancel_event,
    )
    if rc == 0 and aux_fat is not None and IS_WINDOWS and str(dst_device).isdigit():
        dst_rem = bool(body.get("dstRemovable", True))
        dst_letters_cur = [l for l in (body.get("dstLetters") or []) if l]
        mounted_l = str(dst_root).rstrip("\\/")
        if not _append_windows_tail_partition(
            src_device, str(dst_device), dst_letters_cur, dst_rem, aux_fat, q, mounted_letter=mounted_l,
        ):
            msg = "Auxiliary boot partition could not be appended after file clone; destination may not boot."
            log(msg, "error")
            _finish_clone(1, msg)
            return True
    if rc == 0:
        log(f"Fast Clone complete ({len(rel_files)} files copied cleanly, skipped empty disk space).", "success")
    _finish_clone(rc)
    return True


def run_clone_drive(body: dict, q: queue.Queue):
    """Clone one physical drive directly onto another."""
    src_device   = body.get("srcDevice", "")
    dst_device   = body.get("dstDevice", "")
    src_bytes    = int(body.get("srcBytes", 0) or 0)
    dst_bytes    = int(body.get("dstBytes", 0) or 0)
    verify       = bool(body.get("verify", True))
    dry_run      = bool(body.get("dry_run", False))
    cancel_event = body.get("cancel_event")

    def log(msg, typ="log"):
        q.put({"type": typ, "text": msg})

    tracker = JobTracker(
        "clone_drive",
        q,
        target=f"{src_device} -> {dst_device}",
        dry_run=dry_run,
        cancel_event=cancel_event,
    )

    def _finish_clone(rc_val: int, err_msg: str = ""):
        if rc_val == 0:
            tracker.transition(JobPhase.COMPLETED, err_msg or "Clone completed")
        elif rc_val == 2:
            tracker.transition(JobPhase.CANCELLED, err_msg or "Clone cancelled")
        else:
            log(recovery_guidance("clone_drive", "failed", details=err_msg,
                                  irreversible_reached=tracker.irreversible_reached), "warn")
            tracker.transition(JobPhase.FAILED, err_msg or f"Clone failed (rc={rc_val})")
        q.put({"type": "done", "rc": rc_val})

    tracker.transition(JobPhase.VALIDATING, "Validating clone source, destination, and capacity")
    if cancel_event is not None and cancel_event.is_set():
        return _finish_clone(2, "Cancelled before start")

    if not src_device or not dst_device:
        log("Missing source or destination drive.", "error")
        return _finish_clone(1, "Missing source or destination drive")

    if body.get("dstBlocked"):
        log(body["dstBlocked"] + " Nothing was changed.", "error")
        return _finish_clone(1, body["dstBlocked"])

    dst_fp = _guard_job_target(
        body, q, key="dstFingerprint",
        device="" if IS_WINDOWS else dst_device,
        disk_num=dst_device if (IS_WINDOWS and str(dst_device).isdigit()) else None,
        erase=True,
    )
    if dst_fp is None:
        return _finish_clone(1, "Destination identity or protection check failed")

    if _try_fast_ventoy_clone(body, q, tracker, _finish_clone):
        return

    if src_bytes and dst_bytes and src_bytes > dst_bytes and not body.get("allowTruncate"):
        cap_ok, cap_msg = validate_device_capacity(src_bytes, dst_bytes, operation="Clone Drive")
        if not cap_ok:
            log(cap_msg + " Pass allowTruncate=True to cap copy to destination size.", "error")
            return _finish_clone(1, cap_msg)

    cap_bytes = min(src_bytes, dst_bytes) if (src_bytes and dst_bytes) else (dst_bytes or src_bytes)
    if body.get("trimTrailing", True):
        src_probe = (f"\\\\.\\PhysicalDrive{src_device}"
                     if (IS_WINDOWS and str(src_device).isdigit()) else src_device)
        cap_bytes = _mbr_trimmed_clone_bytes(src_probe, cap_bytes, src_device, q)

    if dry_run:
        plan = [
            f"Source: {src_device} ({src_bytes} bytes)",
            f"Destination: {_describe_target(dst_fp)} (cap_bytes={cap_bytes})",
            f"Independent SHA-256 read-back verification: {verify}",
        ]
        q.put({"type": "dry_run", "operation": "clone_drive", "recoverable": False, "plan": plan})
        for ln in plan:
            log(f"[DRY RUN] {ln}")
        log(recovery_guidance("clone_drive", "dry_run"))
        return _finish_clone(0, "Dry-run validated")

    if IS_WINDOWS:
        if not is_elevated():
            msg = ("Administrator privileges are required for raw drive "
                   "access. Restart YUMI as Administrator and try again.")
            log(msg, "error")
            return _finish_clone(1, msg)

        src_phys = f"\\\\.\\PhysicalDrive{src_device}" if str(src_device).isdigit() else src_device
        dst_phys = f"\\\\.\\PhysicalDrive{dst_device}" if str(dst_device).isdigit() else dst_device
        log(f"Cloning {src_phys} to {dst_phys} ...")
        log("WARNING: EVERYTHING ON THE DESTINATION DISK WILL BE ERASED, INCLUDING ANY OTHER PARTITIONS ON IT.", "warn")

        # Reconfirm physical destination identity & serial BEFORE any partition clean.
        tracker.transition(JobPhase.PREPARING, "Reconfirming destination physical identity before clean")
        if cancel_event is not None and cancel_event.is_set():
            return _finish_clone(2, "Cancelled before clean")
        expected_serial = body.get("expectedSerial", "")
        if str(dst_device).isdigit():
            _ok_pre, _why_pre, _ = _check_target(
                body.get("dstFingerprint"), disk_num=dst_device, erase=True
            )
            if not _ok_pre:
                log(_why_pre, "error")
                return _finish_clone(1, _why_pre)
            if expected_serial:
                id_pre = _windows_disk_identity_by_index(int(dst_device))
                if id_pre is None:
                    msg = f"Could not re-verify Disk {dst_device} before cleaning. Refusing to proceed."
                    log(msg, "error")
                    return _finish_clone(1, msg)
                if id_pre.get("serial") and id_pre["serial"] != expected_serial:
                    msg = (f"Disk {dst_device}'s serial number no longer matches "
                           f"the destination drive you confirmed - numbering shifted.")
                    log(msg, "error")
                    return _finish_clone(1, msg)

        tracker.mark_irreversible()
        dst_letters = [l for l in (body.get("dstLetters") or []) if l]
        if str(dst_device).isdigit():
            _diskpart_clear_readonly(dst_device, q)
            for letter in dst_letters:
                pre_lock = _win32_lock_and_dismount_letter(letter, q)
                if pre_lock is not None:
                    pre_lock.close()
            log(f"Clearing the partition table on Disk {dst_device} ...")
            if _diskpart_clean_disk(dst_device, q) != 0:
                msg = (f"Could not clear Disk {dst_device} with diskpart. Close Explorer "
                       "windows or programs using that drive, then try again. Nothing was copied.")
                log(msg, "error")
                return _finish_clone(1, msg)
            time.sleep(1.5)

        dst_removable = bool(body.get("dstRemovable", True))
        token = _prepare_disk_for_raw_write(dst_device, dst_letters, dst_removable, q)

        if str(dst_device).isdigit():
            _ok, _why, _ = _check_target(_physical_fp(body.get("dstFingerprint")),
                                         disk_num=dst_device, erase=False)
            if not _ok:
                _release_disk_after_raw_write(token, q)
                log(_why, "error")
                return _finish_clone(1, _why)

        # Last-second serial re-check right before streaming raw blocks.
        if expected_serial and str(dst_device).isdigit():
            identity = _windows_disk_identity_by_index(int(dst_device))
            if identity is None:
                _release_disk_after_raw_write(token, q)
                msg = (f"Could not re-verify Disk {dst_device} right before "
                       f"writing. Refusing to proceed for safety.")
                log(msg, "error")
                return _finish_clone(1, msg)
            if identity["serial"] and identity["serial"] != expected_serial:
                _release_disk_after_raw_write(token, q)
                msg = (f"Disk {dst_device}'s serial number no longer matches "
                       f"the destination drive you confirmed - the disk "
                       f"numbering has shifted. Refresh the drive list and try again.")
                log(msg, "error")
                return _finish_clone(1, msg)

        dst_handle = None
        if str(dst_device).isdigit():
            reason = ""
            for _ in range(6):
                dst_handle, reason = _open_and_verify_raw_disk_handle(
                    dst_device, expected_serial,
                    dst_bytes / (1024 ** 3) if dst_bytes else 0, q,
                )
                if dst_handle is not None:
                    break
                if "no longer matches" in reason or "appears to have shifted" in reason:
                    break
                time.sleep(1.0)
            if dst_handle is None:
                _release_disk_after_raw_write(token, q)
                msg = reason or f"Could not open Disk {dst_device} for writing."
                log(msg, "error")
                return _finish_clone(1, msg)

        try:
            tracker.transition(JobPhase.EXECUTING, f"Cloning {src_phys} -> {dst_phys}")
            try:
                rc, copied, src_hash = _raw_block_copy(
                    src_phys, dst_phys, q, cap_bytes=cap_bytes,
                    label_prefix="Cloning", compute_hash=verify,
                    cancel_event=cancel_event, dst_handle=dst_handle,
                )
            finally:
                if dst_handle is not None:
                    try:
                        dst_handle.close()
                    except Exception:
                        ignored()
                    dst_handle = None
            tracker.source_sha256 = src_hash or ""
            if rc == 2:
                log("Clone cancelled - the destination drive is now in an "
                    "inconsistent state (a partial write, not its original "
                    "contents). Run Clone again to completion, or use "
                    "Wipe & Format, before relying on this drive.", "warn")
            elif rc == 0 and verify:
                tracker.transition(JobPhase.VERIFYING, "Independent read-back verification of cloned drive")
                log("Verifying clone - re-reading the destination drive and "
                    "comparing against the source ...")
                match = _verify_raw_copy(dst_phys, src_hash, copied, q,
                                         label_prefix="Verifying",
                                         cancel_event=cancel_event)
                if match is None:
                    log("Verification cancelled - the clone copy itself did "
                        "complete, it just hasn't been checked against the "
                        "source.", "warn")
                    rc = 2
                elif not match:
                    rc = 1
                else:
                    tracker.verified_sha256 = src_hash or ""
            if rc != 2 and str(dst_device).isdigit():
                log("Assigning a new disk signature to the destination "
                    "drive to avoid a collision with the source drive ...")
                _diskpart_regenerate_disk_signature(dst_device, q)
        finally:
            _release_disk_after_raw_write(token, q)

        if rc == 0:
            log("Clone complete.", "success")
        return _finish_clone(rc)

    # Linux
    if not shutil.which("dd"):
        msg = ("dd not found on this system (normally part of coreutils, "
               "installed on virtually every Linux distro by default) - "
               "cannot clone.")
        log(msg, "error")
        return _finish_clone(1, msg)
    qsrc = shlex.quote(str(src_device))
    qdst = shlex.quote(str(dst_device))
    count_flag = f" count={int(cap_bytes)} iflag=count_bytes" if cap_bytes else ""
    verify_block = ""
    if verify:
        # Hash only the range actually copied on both sides, so a smaller-
        # than-source destination (already warned about separately) doesn't
        # trivially "fail" verification for bytes that were never copied.
        verify_block = f"""\
echo "Verifying clone - re-reading the destination drive and comparing against the source ..."
HASH_SRC=$(head -c {int(cap_bytes)} "$SRC" | sha256sum | cut -d' ' -f1)
HASH_DST=$(head -c {int(cap_bytes)} "$DST" | sha256sum | cut -d' ' -f1)
if [ "$HASH_SRC" = "$HASH_DST" ]; then
    echo "Verification passed - written data matches the source."
else
    echo "ERROR: Verification FAILED - the destination does not match the source. The copy may be corrupt; try again, ideally with a different cable/port, or check the drive for errors." >&2
    exit 1
fi
"""
    script = f"""\
set -uo pipefail
SRC={qsrc}
DST={qdst}
fail() {{ echo "ERROR: $*" >&2; exit 1; }}
[ "$(readlink -f "$SRC")" != "$(readlink -f "$DST")" ] || fail "Source and destination are the same device."
[ "$(lsblk -dnro TYPE "$DST" 2>/dev/null)" = "disk" ] || fail "$DST is not a whole disk."
echo "Unmounting $DST partitions ..."
for ATTEMPT in 1 2 3; do
    MOUNTED=$(lsblk -nrpo NAME,MOUNTPOINT "$DST" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1}}')
    [ -z "$MOUNTED" ] && break
    for PART in $MOUNTED; do umount "$PART" 2>/dev/null || true; done
    sleep 1
done
STILL=$(lsblk -nrpo NAME,MOUNTPOINT "$DST" 2>/dev/null | awk 'NF>=2 && $2 != "" {{print $1" -> "$2}}')
[ -z "$STILL" ] || {{ echo "$STILL" >&2; fail "Couldn't unmount everything on $DST. Close programs using it and try again. Nothing was copied."; }}
# Clear every old partition table / signature, including a GPT backup header at
# the end of the disk, so no old (hidden) partition survives past the copied range.
if command -v wipefs >/dev/null 2>&1; then
    wipefs -a "$DST" >/dev/null 2>&1 || echo "Note: couldn't clear old signatures (continuing)."
fi
echo "Cloning $SRC to $DST ..."
echo "WARNING: EVERYTHING ON THE DESTINATION DISK WILL BE ERASED, INCLUDING ANY OTHER PARTITIONS ON IT."
dd if="$SRC" of="$DST" bs=4M conv=fsync status=progress{count_flag}
DD_RC=$?
[ "$DD_RC" -eq 0 ] || fail "dd clone failed (exit $DD_RC) - the destination may be partially written."
sync
{verify_block}echo "Clone complete."
"""
    tracker.transition(JobPhase.PREPARING, "Preparing root clone script")
    if _guard_job_target(body, q, key="dstFingerprint", device=dst_device, erase=True) is None:
        return _finish_clone(1, "Pre-execution identity reconfirmation failed")
    tracker.mark_irreversible()
    tracker.transition(JobPhase.EXECUTING, f"Cloning {src_device} -> {dst_device}")
    script = _inject_linux_guard(script, dst_device, body.get("dstFingerprint"))
    rc = sudo_script(script, q, _make_dd_progress_callback(q, cap_bytes, "Cloning"))
    if rc == 0:
        log("Clone complete.", "success")
    else:
        log(f"Clone failed (exit {rc}).", "error")
    _finish_clone(rc)


# Everything defined here, for yumi_gui's star import (names a failed
# optional import never bound are left out).
__all__ = [_n for _n in (
    '_format_eta',
    '_TransferRate',
    '_transfer_label',
    '_fmt_size',
    '_not_enough_space',
    'FAT32_MAX_FILE_BYTES',
    'FAT32_FS_NAMES',
    '_dest_fs_type',
    '_is_fat32_fs',
    '_fat32_file_limit_error',
    '_DD_BYTES_RE',
    '_DD_PROGRESS_RE',
    '_make_dd_progress_callback',
    '_MKE2FS_STAGES',
    '_MKE2FS_STAGE_RE',
    '_make_persistence_progress_callback',
    '_linux_mount_info',
    '_NO_OWNER_FILESYSTEMS',
    '_drive_writable_locks',
    '_drive_writable_locks_guard',
    '_get_drive_writable_lock',
    '_ensure_drive_writable',
    '_linux_disk_total_bytes',
    '_windows_disk_total_bytes',
    '_is_win_device_path',
    '_FSCTL_LOCK_VOLUME',
    '_FSCTL_DISMOUNT_VOLUME',
    '_IOCTL_DISK_UPDATE_PROPERTIES',
    '_open_copy_endpoint',
    '_win32_lock_and_dismount_letter',
    '_open_and_verify_raw_disk_handle',
    '_DISKPART_HRESULT_HINTS',
    '_diskpart_rc_hint',
    '_diskpart_set_disk_offline',
    '_prepare_disk_for_raw_write',
    '_release_disk_after_raw_write',
    '_diskpart_clear_readonly',
    '_wait_for_disk_volume',
    '_windows_disk_partition_style',
    '_diskpart_regenerate_disk_signature',
    '_win32_update_disk_properties',
    '_copy_progress_label',
    '_raw_block_copy',
    '_verify_raw_copy',
    'inspect_zip_backup',
    'run_backup_drive',
    '_FLASH_BLOCK',
    '_FLASH_ALIGN',
    '_diskpart_clean_disk',
    '_flash_write_image',
    '_flash_verify',
    '_flash_linux_script',
    '_run_flash_image_linux',
    '_FLASH_COMPRESSED_EXTS',
    '_flash_open_decompressor',
    '_flash_unpack',
    'run_flash_image',
    '_run_flash_image_inner',
    'run_clone_drive',
) if _n in globals()]
