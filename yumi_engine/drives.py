"""YUMI Py engine - Drive detection, status, mount helpers and Ventoy version checks.

Split out of yumi_gui.py (1.1.16) so the build compiles several
smaller modules in parallel. Code is unchanged; yumi_gui re-exports every
name, so yumi_gui.<name> still works.
"""
from .errlog import ignored
from .wineject import eject_letter, leave_drive
from .core import (  # noqa: F401
    BASE_DIR,
    Callable,
    Dict,
    IS_WINDOWS,
    List,
    OSIMG_DEFAULT_LABEL,
    Optional,
    Path,
    Set,
    Tuple,
    VENTOY_DIR,
    _check_output,
    _find_windows_ventoy_zip,
    _run,
    json,
    os,
    queue,
    re,
    shlex,
    shutil,
    struct,
    subprocess,
    sys,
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


# ═════════════════════════════════════════════════════════════════════════
# SECTION 2: VENTOY VERSION CHECKING
# ═════════════════════════════════════════════════════════════════════════
# ── Ventoy version checking (installed-on-drive vs. bundled-with-build) ──
# See installed_ventoy_version() and packaged_ventoy_version() below for
# the two halves of the comparison; on_prepare_click() is what actually
# uses them.

_VENTOY_VERSION_RE = re.compile(r'set\s+VENTOY_VERSION\s*=\s*"([^"]+)"', re.IGNORECASE)
_VENTOY_PAYLOAD_VERSION_RE = re.compile(r"ventoy-([\d.]+)", re.IGNORECASE)


def _parse_ventoy_version_from_grub_cfg(text: str) -> Optional[str]:
    m = _VENTOY_VERSION_RE.search(text)
    return m.group(1) if m else None


def _read_grub_cfg_version(mount_root: Path) -> Optional[str]:
    cfg = mount_root / "grub" / "grub.cfg"
    try:
        if cfg.is_file():
            return _parse_ventoy_version_from_grub_cfg(cfg.read_text(errors="replace"))
    except OSError:
        ignored()
    return None


def _installed_ventoy_version_linux(d: dict) -> Optional[str]:
    """Reads the installed Ventoy version from VTOYEFI's grub.cfg (the
    small boot partition Ventoy's own update mode rewrites via a raw dd
    straight to the block device - bypassing the filesystem layer, so a
    desktop automounter's cached view of that partition can be stale
    right after an update). Tries our own brief, self-managed mount
    first for a guaranteed-fresh read; falls back to whatever's already
    mounted only if that fails."""
    device = d.get("device") or ""
    if not device:
        return None
    candidates = [f"{device}2", f"{device}p2"]

    for cand in candidates:
        if not Path(cand).exists():
            continue
        tmp_mnt = f"/mnt/yumi-vtoyefi-{Path(cand).name}"
        mounted_here = False
        try:
            os.makedirs(tmp_mnt, exist_ok=True)
            r = _run(["mount", "-o", "ro", cand, tmp_mnt],
                     capture_output=True, timeout=5)
            if r.returncode != 0:
                try:
                    os.rmdir(tmp_mnt)
                except OSError:
                    ignored()
                continue
            mounted_here = True
            v = _read_grub_cfg_version(Path(tmp_mnt))
            if v:
                return v
        except Exception:
            ignored()
        finally:
            if mounted_here:
                try:
                    _run(["umount", tmp_mnt], capture_output=True, timeout=5)
                except Exception:
                    ignored()
                try:
                    os.rmdir(tmp_mnt)
                except OSError:
                    ignored()

    for cand in candidates:
        mnt = _mountpoint_for_device(cand)
        if mnt:
            v = _read_grub_cfg_version(Path(mnt))
            if v:
                return v
    return None


def _installed_ventoy_version_windows(d: dict) -> Optional[str]:
    # 1. Cheap path: VTOYEFI already has a drive letter alongside the
    #    real data-partition letter.
    primary = (d.get("device") or "").rstrip("\\")
    for letter in (d.get("letters") or [primary]):
        letter = (letter or "").rstrip("\\")
        if not letter or letter == primary:
            continue
        v = _read_grub_cfg_version(Path(letter + "\\"))
        if v:
            return v

    # 2. Not lettered - read it via its \\?\Volume{GUID}\ path instead of
    #    assigning it one (which would flash a confusing extra "drive"
    #    into This PC for the user to notice).
    disk_num = d.get("disk_num")
    if not disk_num:
        return None
    try:
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"Get-Partition -DiskNumber {int(disk_num)} | "
             "Where-Object { $_.Size -lt 1GB } | Get-Volume | "
             "Select-Object Path | ConvertTo-Json -Compress"],
            text=True, errors="replace", timeout=15,
        ).strip()
    except Exception:
        return None
    if not out:
        return None
    try:
        payload = json.loads(out)
    except ValueError:
        return None
    if isinstance(payload, dict):
        payload = [payload]

    for vol in payload:
        vpath = vol.get("Path")
        if not vpath:
            continue
        v = _read_grub_cfg_version(Path(vpath))
        if v:
            return v
    return None


def installed_ventoy_version(d: dict) -> Optional[str]:
    """Best-effort read of the Ventoy version actually on this drive
    (from VTOYEFI's grub/grub.cfg), for comparison against
    packaged_ventoy_version(). None means unknown/not determinable - the
    drive isn't prepared yet, or the EFI partition couldn't be read -
    not necessarily "out of date"."""
    try:
        return _installed_ventoy_version_windows(d) if IS_WINDOWS \
            else _installed_ventoy_version_linux(d)
    except Exception:
        return None


def packaged_ventoy_version() -> Optional[str]:
    """Ventoy version bundled with this YUMI-Python build - parsed from
    the payload dir/zip name, not from inside the payload itself.
    Windows: YUMI4Windows/tools/ventoy-<version>-windows.zip (see
    _find_windows_ventoy_zip()). Linux: YUMI4Linux/ventoy-<version>/
    (see _find_ventoy_dir(), VENTOY_DIR above). Returns None if the
    payload is missing or was renamed to something that doesn't match
    the expected ventoy-<version> pattern."""
    if IS_WINDOWS:
        zip_path = _find_windows_ventoy_zip(BASE_DIR / "YUMI4Windows" / "tools")
        name = zip_path.name if zip_path else ""
    else:
        name = VENTOY_DIR.name
    m = _VENTOY_PAYLOAD_VERSION_RE.search(name)
    return m.group(1) if m else None


def _ventoy_ver_tuple(v: Optional[str]) -> Optional[tuple]:
    """'1.1.05' -> (1, 1, 5). None if v doesn't start with a dotted number."""
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def _ventoy_cmp(a: Optional[str], b: Optional[str]) -> Optional[int]:
    """-1 if a is older than b, 0 if equal, 1 if newer; None if either
    can't be parsed (unknown must never be treated as 'older' or 'newer')."""
    ta, tb = _ventoy_ver_tuple(a), _ventoy_ver_tuple(b)
    if ta is None or tb is None:
        return None
    n = max(len(ta), len(tb))
    ta += (0,) * (n - len(ta))
    tb += (0,) * (n - len(tb))
    return (ta > tb) - (ta < tb)

# ═════════════════════════════════════════════════════════════════════════
# SECTION 6: DRIVE DETECTION, STATUS & MOUNT HELPERS
# ═════════════════════════════════════════════════════════════════════════
# ── Drive detection ────────────────────────────────────────────────────────────

def _safe_drive_status(root: Path) -> dict:
    try:
        return drive_status(root)
    except Exception:
        return {"prepared": False, "can_update": False,
                "has_ventoy": False, "has_yumi": False, "org_root": None}

def _disk_usage(path: str) -> Tuple[float, float]:
    try:
        s = shutil.disk_usage(path)
        return round(s.used / 1024**3, 2), round(s.total / 1024**3, 2)
    except Exception:
        return 0, 0

def _windows_disk_num_map() -> Dict[str, str]:
    """Live map of every currently-assigned drive letter -> its physical
    disk number. Tries Get-Partition (PowerShell) first, falling back to
    the older wmic-based association query for older Windows builds -
    this used to be wmic-only, which fails soft here (returns an empty
    map, no exception) rather than raising, so on a system missing
    wmic.exe (removed by default on newer Windows builds) every one of
    this function's several callers - including detecting a drive's new
    letter after a fresh Ventoy install repartitions the disk - would
    silently see no candidates rather than an error pointing at why."""
    disk_num_map: Dict[str, str] = {}
    try:
        script = (
            "Get-Partition | Where-Object { $_.DriveLetter } | "
            "Select-Object DriveLetter,DiskNumber | ConvertTo-Json -Compress"
        )
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=8,
        ).strip()
        if out:
            payload = json.loads(out)
            if isinstance(payload, dict):
                payload = [payload]
            for row in payload:
                letter = str(row.get("DriveLetter") or "").strip().upper()
                disk_num = row.get("DiskNumber")
                if letter and disk_num is not None:
                    disk_num_map[f"{letter}:"] = str(disk_num)
    except Exception:
        disk_num_map = {}
    if disk_num_map:
        return disk_num_map
    try:
        assoc_out = _check_output(
            ["wmic", "path", "Win32_LogicalDiskToPartition", "get",
             "Antecedent,Dependent"],
            text=True, errors="replace", timeout=8,
        )
        for aline in assoc_out.splitlines():
            dm = re.search(r"Disk #(\d+)", aline, re.IGNORECASE)
            lm = re.search(r'LogicalDisk\.DeviceID="([A-Z]:)"', aline, re.IGNORECASE)
            if dm and lm:
                disk_num_map[lm.group(1).upper()] = dm.group(1)
    except Exception:
        ignored()
    return disk_num_map

def _windows_volume_info_win32(letter: str) -> Tuple[str, str, int]:
    """Fast in-process Win32 query returning (fs_type, label, total_bytes)
    for `letter` (e.g. 'D:'), or ('', '', 0) if inaccessible/unmounted.
    Suppresses Windows 'insert a disk / format disk' popups via
    SetThreadErrorMode."""
    if not IS_WINDOWS or not letter:
        return "", "", 0
    root = f"{letter[0].upper()}:\\"
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.LPWSTR, wintypes.DWORD]
        k32.GetDiskFreeSpaceExW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
        ]
        old_mode = wintypes.DWORD(0)
        try:
            k32.SetThreadErrorMode(0x0001 | 0x8000, ctypes.byref(old_mode))
            restore = True
        except Exception:
            restore = False
        try:
            vol_buf = ctypes.create_unicode_buffer(128)
            fs_buf = ctypes.create_unicode_buffer(64)
            if not k32.GetVolumeInformationW(root, vol_buf, 128, None,
                                             None, None, fs_buf, 64):
                return "", "", 0
            total_b = ctypes.c_uint64(0)
            k32.GetDiskFreeSpaceExW(root, None, ctypes.byref(total_b), None)
            return fs_buf.value.strip().upper(), vol_buf.value.strip(), int(total_b.value)
        finally:
            if restore:
                try:
                    k32.SetThreadErrorMode(old_mode.value, None)
                except Exception:
                    ignored()
    except Exception:
        return "", "", 0


def _is_vtoyefi_volume(fs_type: str, label: str, total_bytes: int) -> bool:
    """True when a volume looks like Ventoy's small VTOYEFI boot partition
    rather than the user's data partition (supports EXFAT, NTFS, and FAT32
    data partitions >= 128 MiB)."""
    if not fs_type:
        return True
    if label.upper() == "VTOYEFI":
        return True
    small = 0 < total_bytes < (128 * 1024 * 1024)
    if fs_type in ("FAT", "FAT12", "FAT16") and (total_bytes == 0 or small):
        return True
    if fs_type == "FAT32" and small:
        return True
    return False


def _windows_assign_data_letter(disk_num: int, use_diskpart: bool = False, log=None) -> None:
    """Best-effort nudge asking Windows to refresh disk `disk_num` and
    assign a drive letter to its large data partition (never VTOYEFI)."""
    if not use_diskpart:
        try:
            script = (
                f"Update-Disk -Number {disk_num} -ErrorAction SilentlyContinue; "
                f"Get-Partition -DiskNumber {disk_num} -ErrorAction SilentlyContinue | "
                "Where-Object { $_.Size -gt 128MB -and -not $_.DriveLetter } | "
                "Add-PartitionAccessPath -AssignDriveLetter -ErrorAction SilentlyContinue"
            )
            _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                 capture_output=True, text=True, timeout=15)
        except Exception as exc:
            if log:
                log(f"Could not refresh disk letter automatically: {exc}", "warn")
        return

    # Fallback: diskpart rescan + assign on partition 1 ONLY when partition 1
    # is larger than 128 MB so VTOYEFI can never be assigned by mistake.
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=".txt", prefix="yumiletter-")
        with os.fdopen(fd, "w", newline="") as f:
            f.write(f"rescan\r\nsel disk {disk_num}\r\nlist partition\r\nexit\r\n")
        res = _run(["diskpart", "/S", tmp_path], capture_output=True, text=True, timeout=20)
        part1_big = False
        for ln in (res.stdout or "").splitlines():
            m = re.search(r"Partition\s+1\b.*?\b(\d+)\s*(KB|MB|GB|TB)\b", ln, re.IGNORECASE)
            if m:
                val, unit = int(m.group(1)), m.group(2).upper()
                mult = {"KB": 1 / 1024, "MB": 1, "GB": 1024, "TB": 1024 * 1024}[unit]
                part1_big = (val * mult) >= 128
                break
        if part1_big:
            with open(tmp_path, "w", newline="") as f:
                f.write(f"sel disk {disk_num}\r\nsel part 1\r\nassign\r\nexit\r\n")
            _run(["diskpart", "/S", tmp_path], capture_output=True, text=True, timeout=20)
    except Exception as exc:
        if log:
            log(f"Could not assign a drive letter via diskpart: {exc}", "warn")
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                ignored()


def _windows_find_data_letter(disk_num, timeout: float = 30.0, log=None) -> str:
    """After a fresh Ventoy install, find the drive letter of the DATA partition
    (partition 1, the big exFAT/NTFS/FAT32 one) on physical disk `disk_num`.

    Looks the disk up by NUMBER (captured before the install) - never by the
    old drive letter, which Ventoy deletes and may reuse for the 32MB VTOYEFI
    partition. Waits for Windows to finish mounting the new volumes, skips the
    small VTOYEFI partition (while still allowing FAT32 data partitions >=128MB),
    and nudges Windows (Update-Disk / Add-PartitionAccessPath, then diskpart
    rescan + assign) if partition 1 hasn't been assigned a letter yet."""
    disk_num = str(disk_num)
    deadline = time.time() + timeout
    attempt = 0
    while True:
        attempt += 1
        seen: Set[str] = set()
        try:
            for ltr, dnum in _windows_disk_num_map().items():
                if dnum == disk_num:
                    seen.add(ltr.upper())
        except Exception:
            ignored()
        # Also query mounted volumes directly via Win32 bitmask + IOCTL so
        # stale PowerShell/WMIC caches or partially-mounted disks are caught.
        try:
            import ctypes
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if not (mask >> i) & 1:
                    continue
                ltr = f"{chr(65 + i)}:"
                if ltr in seen:
                    continue
                if _windows_letter_disk_num_ioctl(ltr) == disk_num:
                    seen.add(ltr)
        except Exception:
            ignored()

        data = []
        for ltr in sorted(seen):
            fs_type, label, total_b = _windows_volume_info_win32(ltr)
            if not fs_type:
                fs_type = _windows_letter_fstype(ltr)
            if _is_vtoyefi_volume(fs_type, label, total_b):
                continue  # VTOYEFI or not mounted/readable yet
            data.append(ltr)
        if data:
            return sorted(data)[0]
        if time.time() >= deadline:
            break
        if attempt == 3:
            _windows_assign_data_letter(int(disk_num), use_diskpart=False, log=log)
        elif attempt == 7:
            _windows_assign_data_letter(int(disk_num), use_diskpart=True, log=log)
        time.sleep(1.2)
    return ""


def _windows_letter_fstype(letter: str) -> str:
    """Filesystem type (e.g. 'FAT32', 'NTFS', '') for a drive letter: tries
    in-process Win32 GetVolumeInformationW first, then PowerShell Get-Volume,
    falling back to wmic on older Windows builds."""
    fs_win32, _, _ = _windows_volume_info_win32(letter)
    if fs_win32:
        return fs_win32
    try:
        script = (
            f"(Get-Volume -DriveLetter '{letter[0]}' "
            "-ErrorAction SilentlyContinue).FileSystem"
        )
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=6,
        ).strip()
        if out:
            return out.splitlines()[0].strip().upper()
    except Exception:
        ignored()
    try:
        out = _check_output(
            ["wmic", "logicaldisk", "where",
             f"DeviceID='{letter}'", "get", "FileSystem", "/value"],
            text=True, errors="replace", timeout=6,
        )
        for line in out.splitlines():
            if line.upper().startswith("FILESYSTEM="):
                return line.split("=", 1)[1].strip().upper()
    except Exception:
        ignored()
    return ""

def _windows_usb_disk_nums() -> Set[str]:
    """Return physical disk indexes Windows currently identifies as USB.

    Win32_LogicalDisk.DriveType is not a reliable removable-media test:
    many USB flash drives and USB SSDs are exposed as DriveType=3
    (fixed disk). Win32_DiskDrive.InterfaceType gives us the physical
    transport, while internal fixed disks remain excluded from the normal
    drive list.

    Best effort: callers retain the DriveType=2 fallback if this query
    cannot be completed.
    """
    try:
        script = (
            "Get-CimInstance Win32_DiskDrive | "
            "Select-Object Index,InterfaceType | ConvertTo-Json -Compress"
        )
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=8,
        ).strip()
        if not out:
            return set()
        payload = json.loads(out)
        if isinstance(payload, dict):
            payload = [payload]
        return {
            str(d.get("Index")).strip()
            for d in payload
            if d.get("Index") is not None
            and str(d.get("InterfaceType") or "").strip().upper() == "USB"
        }
    except Exception:
        return set()


def _path_is_dir(p: Path) -> bool:
    """Path.is_dir() that never raises. On Windows a lettered partition with no
    recognised filesystem (blank/RAW stick, WinError 1005) or an unresponsive
    device (WinError 31) raises from is_dir(); one bad letter must not abort
    the whole drive scan."""
    try:
        return p.is_dir()
    except (OSError, ValueError):
        return False


def _append_windows_drive(*args, **kwargs) -> None:
    """Add one lettered volume to the scan result. A problem with one volume
    must never take the other drives out of the list, so any error here just
    skips that volume."""
    try:
        _append_windows_drive_one(*args, **kwargs)
    except Exception:
        ignored()


def _append_windows_drive_one(
    drives: List[dict], seen: Set[str], disk_num_map: Dict[str, str],
    usb_disk_nums: Optional[Set[str]],
    dev_id: str, label: str, fs: str, size: int, free: int,
    drive_type: str = "", all_drives: bool = False,
) -> None:
    if not dev_id.endswith(":"):
        return
    key = dev_id.upper()
    if key in seen:
        return
    root = Path(dev_id + "\\")
    if not _path_is_dir(root):
        return
    # DriveType=2 means Windows considers the volume removable, but many
    # USB flash drives and USB SSDs are reported as DriveType=3 (fixed).
    # Prefer the physical disk's USB transport when we can map the volume
    # to a disk number, while retaining DriveType=2 as a compatibility
    # fallback if that mapping/query is unavailable.
    disk_num = disk_num_map.get(key, "")
    physical_usb = bool(disk_num and usb_disk_nums and disk_num in usb_disk_nums)
    if not physical_usb and (not disk_num or not usb_disk_nums):
        # The letter->disk map or the USB-disk query failed (they time
        # out while a RAW disk is attached, and wmic may be missing) -
        # ask the volume directly rather than silently dropping a USB
        # drive that Windows reports as DriveType=3.
        io_num, io_usb = _windows_letter_storage_info(dev_id)
        disk_num = disk_num or io_num
        physical_usb = bool(io_usb)
    removable = physical_usb or drive_type == "2"
    if not all_drives and not removable:
        return
    sys_drive    = os.environ.get("SystemDrive", "C:").rstrip("\\").upper() + ":"
    script_drive = str(BASE_DIR.resolve())[0].upper() + ":"
    if key in (sys_drive, script_drive):
        return
    seen.add(key)
    drives.append({
        "path":       dev_id + "\\",
        "label":      (label or dev_id).strip(),
        "fs":         (fs or "?").strip(),
        "total_gb":   round(size / 1024**3, 1) if size else 0,
        "used_gb":    round((size - free) / 1024**3, 1) if size else 0,
        "device":     dev_id,
        "disk_num":   disk_num,
        "mounted":    True,
        "drive_type": drive_type,
        "removable":  removable,
        **_safe_drive_status(root),
    })

def _list_drives_windows_ps(all_drives: bool = False) -> List[dict]:
    # Both queries folded into one PowerShell process rather than two
    # separate spawns. Uses Get-CimInstance rather than the older
    # Get-WmiObject/wmic combo - wmic is deprecated and removed by
    # default on newer Windows 11 builds, so this is a robustness fix as
    # much as a speed one for the primary (first-attempted) scan path.
    #
    # Win32_LogicalDiskToPartition's Antecedent/Dependent are typed CIM
    # references (Win32_DiskPartition REF / Win32_LogicalDisk REF), not
    # plain strings - unlike wmic's old text output, it's not safe to
    # assume how ConvertTo-Json would serialize the raw reference object.
    # Rather than guess, the calculated properties below (`@{n=...;
    # e={...}}`) resolve each reference to its .DeviceID *inside*
    # PowerShell and emit that as a plain string - so JSON parsing on the
    # Python side only ever has to deal with ordinary strings, no
    # assumptions about reference-object serialization shape needed.
    script = (
        "$disks = Get-CimInstance Win32_LogicalDisk | "
        "Select-Object DeviceID,VolumeName,FileSystem,Size,FreeSpace,DriveType;"
        "$phys = Get-CimInstance Win32_DiskDrive | "
        "Select-Object Index,InterfaceType;"
        "$assoc = Get-CimInstance Win32_LogicalDiskToPartition | "
        "Select-Object "
        "@{n='PartitionId';e={$_.Antecedent.DeviceID}},"
        "@{n='DriveLetter';e={$_.Dependent.DeviceID}};"
        "[PSCustomObject]@{Disks=$disks; Phys=$phys; Assoc=$assoc} | ConvertTo-Json -Compress -Depth 4"
    )
    out = _check_output(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        text=True, errors="replace", timeout=10,
    ).strip()
    if not out:
        return []
    payload = json.loads(out)
    raw = payload.get("Disks") or []
    if isinstance(raw, dict):
        raw = [raw]
    phys = payload.get("Phys") or []
    if isinstance(phys, dict):
        phys = [phys]
    usb_disk_nums = {
        str(d.get("Index")).strip()
        for d in phys
        if d.get("Index") is not None
        and str(d.get("InterfaceType") or "").strip().upper() == "USB"
    }
    assoc = payload.get("Assoc") or []
    if isinstance(assoc, dict):
        assoc = [assoc]

    disk_num_map: Dict[str, str] = {}
    for a in assoc:
        partition_id = str(a.get("PartitionId") or "")   # e.g. "Disk #0, Partition #1"
        letter = str(a.get("DriveLetter") or "").strip().upper()  # e.g. "C:"
        dm = re.search(r"Disk #(\d+)", partition_id, re.IGNORECASE)
        if dm and letter.endswith(":"):
            disk_num_map[letter] = dm.group(1)

    # Safety net: if the association query came back non-empty but
    # nothing parsed into a usable mapping (e.g. a PowerShell/CIM version
    # difference in how DeviceID resolves that wasn't accounted for
    # above), fall back to the older, separately-verified wmic-based
    # lookup rather than silently shipping every drive with no disk
    # number - that would quietly break "(Disk N)" labels and multi-
    # letter grouping (_dedupe_by_disk) without ever raising an error.
    if assoc and not disk_num_map:
        disk_num_map = _windows_disk_num_map()

    drives: List[dict] = []
    seen: Set[str] = set()
    for d in raw:
        dev_id     = (d.get("DeviceID") or "").strip()
        drive_type = str(d.get("DriveType") if d.get("DriveType") is not None else "")
        label      = (d.get("VolumeName") or "").strip()
        fs         = (d.get("FileSystem") or "?").strip()
        size       = int(d.get("Size") or 0)
        free       = int(d.get("FreeSpace") or 0)
        _append_windows_drive(drives, seen, disk_num_map, usb_disk_nums,
                              dev_id, label, fs, size, free, drive_type, all_drives)
    return drives

def _list_drives_windows_wmic(all_drives: bool = False) -> List[dict]:
    out = _check_output(
        ["wmic", "logicaldisk", "get",
         "DeviceID,VolumeName,FileSystem,Size,FreeSpace,DriveType"],
        text=True, errors="replace", timeout=8,
    )
    disk_num_map = _windows_disk_num_map()
    usb_disk_nums = _windows_usb_disk_nums()
    drives: List[dict] = []
    seen: Set[str] = set()
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if len(lines) < 2:
        return drives
    headers = lines[0].split()
    col = {name: idx for idx, name in enumerate(headers)}

    def col_val(parts: List[str], name: str, default: str = "") -> str:
        idx = col.get(name)
        if idx is None or idx >= len(parts):
            return default
        return parts[idx]

    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 3 or not parts[0].endswith(":"):
            continue
        dev_id = parts[0]
        try:
            if "DriveType" in col:
                drive_type = col_val(parts, "DriveType", "")
                fs = col_val(parts, "FileSystem", "?")
                free = int(col_val(parts, "FreeSpace", "0") or "0")
                size = int(col_val(parts, "Size", "0") or "0")
                label = col_val(parts, "VolumeName", "")
            else:
                drive_type = parts[1] if len(parts) > 5 else ""
                fs = parts[2] if len(parts) > 2 else "?"
                free = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
                size = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
                label = parts[5] if len(parts) > 5 else ""
        except ValueError:
            continue
        _append_windows_drive(drives, seen, disk_num_map, usb_disk_nums,
                              dev_id, label, fs, size, free, drive_type, all_drives)
    return drives

def _list_drives_windows_letters(all_drives: bool = False) -> List[dict]:
    disk_num_map = _windows_disk_num_map()
    usb_disk_nums = _windows_usb_disk_nums()
    drives: List[dict] = []
    seen: Set[str] = set()
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        dev_id = f"{letter}:"
        root = Path(dev_id + "\\")
        if not _path_is_dir(root):
            continue
        try:
            usage = shutil.disk_usage(root)
            size, free = usage.total, usage.free
        except OSError:
            size, free = 0, 0
        _append_windows_drive(drives, seen, disk_num_map, usb_disk_nums,
                              dev_id, letter, "?", size, free,
                              all_drives=all_drives)
    return drives

def _dedupe_by_disk(drives: List[dict]) -> List[dict]:
    """
    Collapse to one selectable entry per physical disk (by disk_num),
    matching the Linux behaviour of one entry per physical USB drive -
    and matching what classic YUMI.nsi did, which accumulated every
    drive letter on a disk and displayed "(Disk N)" with the data
    partition's volume label/size rather than whichever partition the
    OS happened to enumerate first.

    Picks the most useful partition per disk:
      1. Skip EFI/system partitions (VTOYEFI/EFI/ESP) when a better
         option exists on the same disk - those are tiny and 0-byte-
         looking, not what the user wants to target.
      2. Prefer a partition that already has YUMI/Ventoy on it.
      3. Otherwise prefer the largest partition (most likely the real
         data volume rather than a small hidden/recovery partition).
    All drive letters seen on that disk are accumulated onto the
    winning entry's "letters" list for display.

    Drives with no disk_num (couldn't be mapped) are kept as-is since
    we can't safely group them.
    """
    EFI_LABELS = {"VTOYEFI", "EFI", "ESP"}

    by_disk: Dict[str, List[dict]] = {}
    no_disk: List[dict] = []
    order: List[str] = []
    for d in drives:
        dnum = d.get("disk_num", "")
        if not dnum:
            no_disk.append(d)
            continue
        if dnum not in by_disk:
            by_disk[dnum] = []
            order.append(dnum)
        by_disk[dnum].append(d)

    def _is_efi(d: dict) -> bool:
        return (d.get("label") or "").strip().upper() in EFI_LABELS

    def _rank(d: dict) -> tuple:
        # Higher rank wins. (not-EFI, has-yumi-or-ventoy, size)
        return (
            0 if _is_efi(d) else 1,
            1 if (d.get("has_yumi") or d.get("has_ventoy")) else 0,
            d.get("total_gb", 0) or 0,
        )

    result: List[dict] = []
    for dnum in order:
        parts = by_disk[dnum]
        best = max(parts, key=_rank)
        letters = [(p.get("device") or p.get("path", "")).rstrip("\\")
                   for p in parts if p.get("device") or p.get("path")]
        best = dict(best)  # don't mutate the original
        best["letters"] = letters or [best.get("device", "")]
        result.append(best)
    result.extend(no_disk)
    return result

def _list_windows_raw_disks(all_drives: bool = False,
                             covered_disk_nums: Optional[Set[str]] = None) -> List[dict]:
    """Physical disks with no accessible lettered volume at all - either
    truly blank (no partition table, shown as "Not Initialized" in Disk
    Management) OR already partitioned but with a RAW/unformatted
    partition that Windows never assigned a drive letter to (e.g. a USB
    stick left mid-write, or one dd'd/zeroed outside Windows). Neither
    case shows up via the letter-keyed methods above (_list_drives_
    windows_ps/_wmic/_letters all key off Win32_LogicalDisk / drive
    letters), even though Ventoy2Disk.exe can target either case directly
    via /PhyDrive:N without needing an existing letter or filesystem.

    `covered_disk_nums` is the set of disk_num values already represented
    by a usable lettered drive from the scans above - any disk_num in
    that set is skipped here since it's already shown. Everything else
    (Partitions=0 blank disks, and Partitions>0 disks with no lettered
    partition) is reported as a RAW candidate rather than only the
    former, which used to leave partitioned-but-unformatted disks
    invisible everywhere.

    Best-effort: any failure just means no raw disks are shown, same as
    if none were connected - callers should not let this raise.
    """
    covered_disk_nums = covered_disk_nums or set()
    script = (
        "Get-CimInstance Win32_DiskDrive | "
        "Select-Object Index,Size,Partitions,InterfaceType | "
        "ConvertTo-Json -Compress"
    )
    out = _check_output(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        text=True, errors="replace", timeout=10,
    ).strip()
    if not out:
        return []
    payload = json.loads(out)
    if isinstance(payload, dict):
        payload = [payload]

    # Windows normally cannot assign a drive letter or expose a filesystem
    # name for ext2/ext3/ext4 volumes.  Such a disk therefore reaches this
    # physical-disk fallback even though it is already partitioned and
    # formatted.  Identify the standard Linux filesystem partition types so
    # we do not present an ext-formatted USB disk as literally "Unformatted".
    # This is display/diagnostic information only: the disk remains on the
    # existing phys_drive path below because Windows cannot safely access its
    # filesystem contents.
    linux_partition_disks: Set[str] = set()
    # Get-Partition is slow (Storage module load + full partition
    # enumeration), so only run it when some uncovered disk we'd actually
    # show already has a partition table - a blank disk can't hold ext*.
    def _might_be_linux(disk) -> bool:
        try:
            if str(disk.get("Index")) in covered_disk_nums:
                return False
            if int(disk.get("Size") or 0) <= 0 or int(disk.get("Partitions") or 0) <= 0:
                return False
            usb = str(disk.get("InterfaceType") or "").strip().upper() == "USB"
            return all_drives or usb
        except (TypeError, ValueError):
            return False
    need_linux = any(_might_be_linux(dk) for dk in payload)
    if need_linux:
        try:
            part_script = (
                "Get-Partition | "
                "Select-Object DiskNumber,PartitionNumber,GptType,MbrType | "
                "ConvertTo-Json -Compress"
            )
            part_out = _check_output(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", part_script],
                text=True, errors="replace", timeout=8,
            ).strip()
            if part_out:
                parts = json.loads(part_out)
                if isinstance(parts, dict):
                    parts = [parts]
                # Linux filesystem GUID used by GPT for ext2/ext3/ext4 and
                # other Linux filesystem partitions.  MBR type 0x83 is the
                # conventional Linux filesystem partition type and is commonly
                # used by ext2/ext3/ext4 on MBR-partitioned USB media.
                linux_fs_guid = "0fc63daf-8483-4772-8e79-3d69d8477de4"
                for part in parts:
                    disk_num = part.get("DiskNumber")
                    if disk_num is None:
                        continue
                    gpt_type = str(part.get("GptType") or "").strip().lower()
                    mbr_type = str(part.get("MbrType") or "").strip().lower()
                    if (gpt_type == linux_fs_guid
                            or mbr_type in ("131", "0x83", "83")):
                        linux_partition_disks.add(str(disk_num).strip())
        except Exception:
            # Failure to identify a Linux partition must not affect the existing
            # raw-disk detection path.  We simply fall back to its old behavior.
            linux_partition_disks = set()

    drives: List[dict] = []
    for disk in payload:
        try:
            idx  = disk.get("Index")
            size = int(disk.get("Size") or 0)
            partitions = int(disk.get("Partitions") or 0)
        except (TypeError, ValueError):
            continue
        if idx is None or size <= 0:
            continue
        if str(idx) in covered_disk_nums:
            continue  # already has a lettered/usable partition - not raw
        # Ventoy's own tool uses USB interface type as its primary signal
        # for "safe to show by default" (MediaType is unreliable - many
        # USB flash drives report as "Fixed hard disk media"), so match
        # that same heuristic here rather than inventing a new one.
        removable = str(disk.get("InterfaceType") or "").strip().upper() == "USB"
        if not all_drives and not removable:
            continue
        disk_num_str = str(idx).strip()
        linux_filesystem = disk_num_str in linux_partition_disks
        drives.append({
            "label":       f"Disk {idx}",
            # Windows cannot mount/read the Linux filesystem, so it has no
            # Win32_LogicalDisk entry to report here.  Keep the existing
            # internal RAW/unformatted path for safe PhysicalDrive handling,
            # but expose the known Linux partition type to the UI instead of
            # incorrectly calling the disk "Unformatted".
            "fs":          "Linux" if linux_filesystem else "RAW",
            "total_gb":    round(size / 1024**3, 1),
            "used_gb":     0,
            "device":      f"\\\\.\\PhysicalDrive{idx}",
            "phys_drive":  int(idx),
            "disk_num":    str(idx),
            "letters":     [],
            "mounted":     False,
            "removable":   removable,
            "unformatted": True,
            "linux_filesystem": linux_filesystem,
            "has_partition_table": partitions > 0,
            "has_yumi":    False,
            "has_ventoy":  False,
            "prepared":    False,
        })
    return drives

_script_dev_mnt_cache: Optional[Tuple[str, str]] = None

_WIN_DISK_PS_QUERY = (
    "$d = Get-CimInstance Win32_DiskDrive -Filter \"Index=$idx\"; "
    "if ($d) { "
    "$m = $null; "
    "try { $m = Get-CimInstance -Namespace root/Microsoft/Windows/Storage "
    "-ClassName MSFT_Disk -Filter \"Number=$idx\" -ErrorAction Stop } catch {}; "
    "[pscustomobject]@{ Index=$d.Index; Model=$d.Model; SerialNumber=$d.SerialNumber; "
    "Size=$d.Size; InterfaceType=$d.InterfaceType; MediaType=$d.MediaType; "
    "Partitions=$d.Partitions; Signature=$d.Signature; BusType=$m.BusType; "
    "IsBoot=$m.IsBoot; IsSystem=$m.IsSystem; Guid=$m.Guid; MSignature=$m.Signature } "
    "| ConvertTo-Json -Compress }"
)


def _parse_win_disk_json(d: dict) -> dict:
    """Normalise the JSON from _WIN_DISK_PS_QUERY. Keeps the original keys
    (model/serial/size_gb/interface/partitions) and adds size_bytes, bus (from
    MSFT_Disk, which sees a UASP USB SSD as USB where Win32_DiskDrive says
    SCSI), signature (MBR signature or GPT GUID) and is_boot/is_system
    (True/False, or None when MSFT_Disk wasn't available)."""
    size = int(d.get("Size") or 0)
    try:
        sig = int(d.get("MSignature") or d.get("Signature") or 0)
    except (TypeError, ValueError):
        sig = 0
    guid = str(d.get("Guid") or "").strip().strip("{}").lower()

    def _tri(v):
        return None if v is None else bool(v)

    return {
        "model":      (d.get("Model") or "").strip(),
        "serial":     (d.get("SerialNumber") or "").strip(),
        "size_gb":    round(size / 1024**3, 1),
        "size_bytes": size,
        "interface":  (d.get("InterfaceType") or "").strip(),
        "partitions": int(d.get("Partitions") or 0),
        "bus":        _win_bus_name(d.get("BusType")),
        "signature":  (f"{sig:08x}" if sig else guid),
        "is_boot":    _tri(d.get("IsBoot")),
        "is_system":  _tri(d.get("IsSystem")),
        "src":        "wmi",
    }


def _windows_disk_identity_and_protection(disk_num: int):
    """Return `(identity, prot)` for Windows `disk_num` in a single worker-safe call."""
    dn = int(disk_num)
    ident = _windows_disk_identity_by_index(dn)
    prot = (
        _target_protection_windows(dn, _fingerprint_from_identity(ident, dn), erase=False)
        if ident is not None
        else "unknown"
    )
    return ident, prot


def _windows_disk_identity_by_index(disk_num: int) -> Optional[dict]:
    """Fresh live WMI snapshot of a physical disk's identity - Model,
    SerialNumber, Size, InterfaceType/BusType, disk signature, boot/system
    flags. Used to pin exactly which physical disk a destructive operation is
    about to hit, re-queried at the last possible moment rather than trusted
    from an earlier scan that may now be stale. Returns None if the disk
    can't be found/queried at all - callers must treat that as "can't verify,
    don't proceed", never as "fine".
    """
    if IS_WINDOWS and _WIN_NATIVE_IDENTITY:
        native = _windows_identity_native(disk_num)
        if native is not None:
            return native
    script = f"$idx = {int(disk_num)}; " + _WIN_DISK_PS_QUERY
    try:
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=10,
        ).strip()
    except Exception:
        return None
    if not out:
        return None
    try:
        d = json.loads(out)
        if isinstance(d, list):
            d = d[0] if d else {}
        return _parse_win_disk_json(d)
    except Exception:
        return None


def _windows_disk_identity_by_letter_slow(letter: str) -> Tuple[Optional[int], Optional[dict]]:
    """Legacy two-step lookup (Get-Partition, then wmic fallback, then a
    second PowerShell for the identity). Kept only as a fallback for
    systems where the single CIM query in _windows_disk_identity_by_letter
    fails - it costs up to three process spawns and Get-Partition loads
    the Storage module and enumerates every partition on every disk."""
    letter = letter.rstrip("\\").upper()
    if not letter.endswith(":"):
        letter += ":"
    disk_num = None
    try:
        script = (
            f"Get-Partition | Where-Object {{ $_.DriveLetter -eq '{letter[0]}' }} | "
            "Select-Object -First 1 -ExpandProperty DiskNumber"
        )
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=8,
        ).strip()
        if out:
            disk_num = int(out.splitlines()[0].strip())
    except Exception:
        disk_num = None
    if disk_num is None:
        try:
            out = _check_output(
                ["wmic", "logicaldisk", "where", f"DeviceID='{letter}'",
                 "assoc", "/assocclass:Win32_LogicalDiskToPartition"],
                text=True, timeout=8, errors="replace", shell=False)
            m = re.search(r'Disk\s+#?(\d+)', out, re.IGNORECASE)
            if m:
                disk_num = int(m.group(1))
        except Exception:
            ignored()
    if disk_num is None:
        return None, None
    return disk_num, _windows_disk_identity_by_index(disk_num)


def _windows_disk_identity_by_letter(letter: str) -> Tuple[Optional[int], Optional[dict]]:
    """Resolves a drive letter (e.g. 'F:') straight to its physical disk
    index AND identity (model/serial/size/bus/signature/...) in ONE PowerShell
    spawn, via Win32_LogicalDiskToPartition + Win32_DiskDrive (+ MSFT_Disk)
    CIM queries. Always a fresh live lookup - never trusts a disk number
    captured at an earlier scan. Returns (disk_num, identity); either may be
    None. If the single-spawn query fails or returns nothing, falls back to
    the legacy path so behaviour on odd systems is unchanged.
    """
    letter = letter.rstrip("\\").upper()
    if not letter.endswith(":"):
        letter += ":"
    if not re.fullmatch(r"[A-Z]:", letter):
        return None, None
    if IS_WINDOWS and _WIN_NATIVE_IDENTITY:
        num = _windows_letter_disk_num_ioctl(letter)
        if num and str(num).isdigit():
            ident = _windows_disk_identity_by_index(int(num))
            if ident is not None:
                return int(num), ident
    script = (
        "$assoc = Get-CimInstance -Query \"ASSOCIATORS OF {Win32_LogicalDisk.DeviceID='"
        + letter + "'} WHERE AssocClass=Win32_LogicalDiskToPartition\" "
        "| Select-Object -First 1 DiskIndex; "
        "if ($assoc) { $idx = $assoc.DiskIndex; " + _WIN_DISK_PS_QUERY + " }"
    )
    try:
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=10,
        ).strip()
        if out:
            d = json.loads(out)
            if isinstance(d, list):
                d = d[0] if d else {}
            return int(d.get("Index")), _parse_win_disk_json(d)
    except Exception:
        ignored()
    return _windows_disk_identity_by_letter_slow(letter)




# ── Native (PowerShell-free) Windows disk identity + partition layout ────────
# Everything the guard needs from a physical disk, read straight through a
# query handle with three IOCTLs - no PowerShell/WMI process (faster, and it
# keeps working where PowerShell is restricted). If any step fails (e.g. the
# handle can't be opened without Administrator) callers fall back to the
# PowerShell/WMI query, and fingerprints remember which source they came from
# ("src") so the two are never compared field-for-field (see
# fingerprint_mismatch).
_IOCTL_DISK_GET_DRIVE_LAYOUT_EX = 0x00070050
_IOCTL_DISK_GET_PARTITION_INFO_EX = 0x00070048
_WIN_NATIVE_IDENTITY = True      # False: always use the PowerShell/WMI query


def _parse_drive_layout_ex(buf: bytes) -> Optional[dict]:
    """Parse DRIVE_LAYOUT_INFORMATION_EX (winioctl.h). Header = style(4),
    count(4), a 40-byte union (MBR signature | GPT disk GUID + usable range),
    then `count` PARTITION_INFORMATION_EX entries of 144 bytes each, whose
    StartingOffset / PartitionLength sit at +8 / +16. Returns None for anything
    that doesn't look right - callers treat that as "layout unknown"."""
    if buf is None or len(buf) < 48:
        return None
    style, count = struct.unpack_from("<II", buf, 0)
    if style > 2 or count > 4096:
        return None
    signature = ""
    if style == 0:
        sig = struct.unpack_from("<I", buf, 8)[0]
        signature = f"{sig:08x}" if sig else ""
    elif style == 1:
        signature = str(uuid.UUID(bytes_le=bytes(buf[8:24]))).lower()
    parts = []
    off = 48
    for _ in range(count):
        if off + 144 > len(buf):
            return None                       # truncated: can't trust any of it
        start, length = struct.unpack_from("<qq", buf, off + 8)
        if start < 0 or length < 0:
            return None
        if length > 0:                        # MBR reports 4 slots even if unused
            parts.append((start, length))
        off += 144
    return {"style": style, "signature": signature, "partitions": sorted(parts)}


def _handle_query_layout(h) -> Optional[dict]:
    """IOCTL_DISK_GET_DRIVE_LAYOUT_EX through an open handle (needs a handle
    opened with read access)."""
    for size in (64 * 1024, 1024 * 1024):
        try:
            out = h.ioctl_buffered(_IOCTL_DISK_GET_DRIVE_LAYOUT_EX, b"", size)
        except OSError as exc:
            if getattr(exc, "errno", None) in (122, 234):    # buffer too small: retry larger
                continue
            return None
        return _parse_drive_layout_ex(out)
    return None


def _windows_identity_native(disk_num, opener=None) -> Optional[dict]:
    """Same shape as _parse_win_disk_json() (plus src="native"), read through a
    read-only handle to \\\\.\\PhysicalDriveN. None if anything essential
    (identity, length) can't be read. is_boot/is_system are None here - the
    protection check gets those from the system/script drive's disk number."""
    opener = opener or _Win32RawHandle
    try:
        with opener(f"\\\\.\\PhysicalDrive{int(disk_num)}", writable=False) as h:
            ident = _handle_query_identity(h)
            length = _handle_query_length(h)
            layout = _handle_query_layout(h)
    except Exception:
        return None
    if ident is None or not length or length <= 0:
        return None
    bus = _win_bus_name(ident.get("bus_code")) or (ident.get("interface") or "")
    return {
        "model":      ident.get("model") or "",
        "serial":     ident.get("serial") or "",
        "size_gb":    round(length / 1024**3, 1),
        "size_bytes": int(length),
        "interface":  ident.get("interface") or "",
        "partitions": (len(layout["partitions"]) if layout else None),
        "bus":        bus,
        "signature":  (layout["signature"] if layout else ""),
        "is_boot":    None,
        "is_system":  None,
        "src":        "native",
    }


def _windows_partition_layout(disk_num, opener=None) -> Optional[List[Tuple[int, int]]]:
    """Sorted (start_byte, length_bytes) of every partition on a physical disk,
    or None if it can't be read."""
    opener = opener or _Win32RawHandle
    try:
        with opener(f"\\\\.\\PhysicalDrive{int(disk_num)}", writable=False) as h:
            layout = _handle_query_layout(h)
    except Exception:
        return None
    return list(layout["partitions"]) if layout else None


def _linux_partition_layout(device: str, sysfs: str = "/sys/class/block"
                            ) -> Optional[List[Tuple[int, int]]]:
    """Sorted (start_sector, size_sectors) of every partition of a whole disk,
    from sysfs (no root, no extra tools). None if it can't be read."""
    name = os.path.basename(str(device))
    base = os.path.join(sysfs, name)
    if not name or not os.path.isdir(base):
        return None
    parts: List[Tuple[int, int]] = []
    try:
        for entry in os.listdir(base):
            pdir = os.path.join(base, entry)
            if entry.startswith(name) and os.path.exists(os.path.join(pdir, "partition")):
                with open(os.path.join(pdir, "start")) as f:
                    start = int(f.read().strip())
                with open(os.path.join(pdir, "size")) as f:
                    size = int(f.read().strip())
                parts.append((start, size))
    except (OSError, ValueError):
        return None
    return sorted(parts)


def layout_changed(before: Optional[list], after: Optional[list]) -> str:
    """"" if the two partition layouts are identical (or either is unknown),
    else a short description of the difference."""
    if before is None or after is None:
        return ""
    b = [tuple(x) for x in before]
    a = [tuple(x) for x in after]
    if b == a:
        return ""
    if len(b) != len(a):
        return f"{len(b)} partition(s) before, {len(a)} after"
    return "a partition's position or size changed"


def _update_layout_verdict(before: Optional[list], after: Optional[list]) -> Tuple[str, str]:
    """(log_type, message) after an UPDATE: "" = fine, "warn" = couldn't
    check, "error" = the update changed the partition layout (it never should)."""
    if before is None:
        return "", ""
    if after is None:
        return "warn", ("Couldn't re-read the partition table afterwards to double-check "
                        "that the update left it unchanged.")
    why = layout_changed(before, after)
    if why:
        return "error", (f"The partition layout changed during an update ({why}). An update "
                         "should never do this - stop and check this drive before writing "
                         "anything else to it.")
    return "", ""


# ── Drive fingerprint + fail-closed target guard ──────────────────────────────
# ONE description of "which physical disk did the user confirm", captured when
# the user picks/confirms it and re-checked by the worker right before anything
# destructive happens. Every check here is FAIL-CLOSED: a field that was known
# at confirmation and can't be read (or differs) now blocks the job - "couldn't
# read it" is never treated as "it matches". Pure comparison logic lives in
# fingerprint_mismatch() so it can be unit-tested without any hardware.
#
# A fingerprint is a plain dict (it travels in the job body):
#   platform   "windows" | "linux"
#   disk       Windows: physical disk number (str); Linux: /dev/sdX
#   size_bytes whole-disk size
#   model, serial, wwn   as the OS reports them ("" if not exposed)
#   signature  MBR disk signature / GPT disk GUID / lsblk PTUUID ("" if none)
#   bus        "USB", "NVMe", "SATA", ... ("" if unknown)
#   is_boot / is_system  Windows only, True/False/None(unknown); not compared,
#              used for the protection check
_WIN_BUS_NAMES = {
    1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "1394", 5: "SSA", 6: "Fibre Channel",
    7: "USB", 8: "RAID", 9: "iSCSI", 10: "SAS", 11: "SATA", 12: "SD", 13: "MMC",
    14: "Virtual", 15: "File-backed virtual", 16: "Storage Spaces", 17: "NVMe",
    18: "SCM", 19: "UFS",
}
_EXTERNAL_BUSES = frozenset({"USB", "SD", "MMC", "1394"})


def _win_bus_name(code) -> str:
    try:
        return _WIN_BUS_NAMES.get(int(code), "")
    except (TypeError, ValueError):
        return ""


def _identity_bus(identity: Optional[dict]) -> str:
    """Best available transport name for a Windows disk identity. MSFT_Disk's
    BusType is authoritative (a USB SSD in UASP mode has InterfaceType "SCSI"
    but BusType "USB"); InterfaceType == "USB" is the fallback."""
    if not identity:
        return ""
    bus = (identity.get("bus") or "").strip()
    if bus:
        return bus
    if (identity.get("interface") or "").strip().upper() == "USB":
        return "USB"
    return ""


def _identity_is_usb(identity: Optional[dict]) -> bool:
    return _identity_bus(identity).upper() == "USB"


def _identity_transport_note(identity: Optional[dict]) -> str:
    """Text for the confirm dialog about how the disk is attached ("" = nothing
    to say). A loud warning only for a bus that is positively NOT external; a
    disk whose bus can't be determined gets a mild note instead, so legitimate
    USB drives are not cried wolf over (which trains people to click through)."""
    if not identity:
        return ""
    bus = _identity_bus(identity)
    if bus:
        if bus.upper() in _EXTERNAL_BUSES:
            return ""
        return (f"\u26a0 This disk is attached as {bus}, not USB - double-check "
                "this isn't an internal or system drive.")
    iface = (identity.get("interface") or "").strip()
    if iface:
        return (f"Note: Windows reports this disk's interface as \"{iface}\", so YUMI "
                "couldn't confirm it is on a USB port. USB drives in UASP mode show "
                "up this way, but double-check it isn't an internal drive.")
    return ""


def _fp_norm(v) -> str:
    return re.sub(r"\s+", "", str(v or "")).lower()


def _fp_norm_text(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip().lower()


def fingerprint_mismatch(expected: Optional[dict], live: Optional[dict]) -> str:
    """"" if `live` is still the disk described by `expected`, else a short
    human reason. Fail-closed: a field known at confirmation that is blank or
    different now is a mismatch."""
    if not expected:
        return "YUMI has no record of which drive you confirmed"
    if not live:
        return "the drive could not be read again"
    ed, ld = str(expected.get("disk") or ""), str(live.get("disk") or "")
    if ed and ld and ed != ld:
        return f"it is now {ld}, but {ed} was the drive you confirmed"
    es, ls = int(expected.get("size_bytes") or 0), int(live.get("size_bytes") or 0)
    if es:
        if not ls:
            return "its size can no longer be read"
        if abs(es - ls) > max(16 * 1024 * 1024, es // 200):
            return (f"its size changed ({ls / 1e9:.1f} GB now, "
                    f"{es / 1e9:.1f} GB when you confirmed it)")
    # Two different readers (native IOCTLs vs PowerShell/WMI) format serial and
    # model differently, so when the source differs only the source-independent
    # fields (disk, size, signature, bus) are compared. The source only changes
    # if the native read fails at verify time, which is rare.
    same_src = (expected.get("src") or "") == (live.get("src") or "")
    for key, what in (("serial", "serial number"), ("wwn", "WWN"),
                      ("signature", "disk signature")):
        if key == "serial" and not same_src:
            continue
        ev = _fp_norm(expected.get(key))
        if not ev:
            continue
        lv = _fp_norm(live.get(key))
        if not lv:
            return f"its {what} can no longer be read"
        if ev != lv:
            return f"its {what} no longer matches the drive you confirmed"
    em, lm = _fp_norm_text(expected.get("model")), _fp_norm_text(live.get("model"))
    if same_src:
        if em and not lm:
            return "its model name can no longer be read"
        if em and lm and em != lm:
            return "its model name changed"
        ep, lp = expected.get("partitions"), live.get("partitions")
        if isinstance(ep, int) and isinstance(lp, int) and ep != lp:
            return (f"its partition count changed ({lp} now, {ep} when you confirmed it)")
    eb, lb = _fp_norm(expected.get("bus")), _fp_norm(live.get("bus"))
    if eb:
        if not lb:
            return "its connection type can no longer be read"
        if eb != lb:
            return "its connection type changed"
    return ""


def verify_fingerprint(expected: Optional[dict], fetch: Callable[[], Optional[dict]],
                       attempts: int = 2, delay: float = 1.0
                       ) -> Tuple[bool, str, Optional[dict]]:
    """Fetch the live fingerprint and compare. One short retry absorbs a
    transient blank read (WMI/udev hiccup) without ever letting a real
    mismatch through. Returns (ok, reason, live)."""
    reason, live = "", None
    for i in range(max(1, attempts)):
        try:
            live = fetch()
        except Exception:
            live = None
        reason = fingerprint_mismatch(expected, live)
        if not reason:
            return True, "", live
        if i < attempts - 1:
            time.sleep(delay)
    return False, reason, live


def _fingerprint_from_identity(identity: dict, disk) -> dict:
    return {
        "platform":   "windows",
        "disk":       str(disk),
        "size_bytes": int(identity.get("size_bytes") or 0),
        "model":      identity.get("model") or "",
        "serial":     identity.get("serial") or "",
        "wwn":        "",
        "signature":  identity.get("signature") or "",
        "bus":        _identity_bus(identity),
        "partitions": identity.get("partitions"),
        "src":        identity.get("src") or "",
        "is_boot":    identity.get("is_boot"),
        "is_system":  identity.get("is_system"),
    }


def _windows_fingerprint(disk_num=None, letter: str = "") -> Optional[dict]:
    """Live fingerprint of a physical disk by number, or of the disk behind a
    drive letter. None if it can't be read right now."""
    if disk_num not in (None, ""):
        try:
            num = int(disk_num)
        except (TypeError, ValueError):
            return None
        ident = _windows_disk_identity_by_index(num)
    elif letter:
        num, ident = _windows_disk_identity_by_letter(letter)
    else:
        return None
    if ident is None or num in (None, ""):
        return None
    return _fingerprint_from_identity(ident, num)


# ── Linux fingerprints (lsblk, no extra dependencies) ────────────────────────
_LSBLK_FP_COLS = (
    "NAME,TYPE,PKNAME,SIZE,MODEL,SERIAL,WWN,PTUUID,TRAN,RM",
    "NAME,TYPE,PKNAME,SIZE,MODEL,SERIAL,TRAN,RM",
    "NAME,TYPE,SIZE,MODEL,SERIAL",
)


def _fp_from_lsblk_row(row: dict) -> dict:
    def _s(k):
        return str(row.get(k) or "").strip()
    try:
        size = int(_s("size") or 0)
    except ValueError:
        size = 0
    return {
        "platform":   "linux",
        "disk":       _s("name"),
        "size_bytes": size,
        "model":      _s("model"),
        "serial":     _s("serial"),
        "wwn":        _s("wwn"),
        "signature":  _s("ptuuid"),
        "bus":        _s("tran").upper(),
    }


def _linux_lsblk_rows(devices: Optional[List[str]] = None) -> List[dict]:
    """Top-level lsblk rows (whole devices), trying progressively smaller
    column sets so an old util-linux that lacks WWN/PTUUID still works."""
    for cols in _LSBLK_FP_COLS:
        try:
            out = _check_output(["lsblk", "-dJbp", "-o", cols] + list(devices or []),
                                text=True, timeout=6, stderr=subprocess.DEVNULL)
            return json.loads(out).get("blockdevices", []) or []
        except Exception:
            continue
    return []


def _linux_fingerprints_all() -> Dict[str, dict]:
    """device path -> fingerprint for every whole disk, in ONE lsblk call."""
    res: Dict[str, dict] = {}
    for row in _linux_lsblk_rows():
        if str(row.get("type") or "") == "disk" and row.get("name"):
            fp = _fp_from_lsblk_row(row)
            res[fp["disk"]] = fp
    return res


def _capture_fingerprint_linux(device: str) -> Optional[dict]:
    """Live fingerprint of the whole disk behind `device` (a partition is
    resolved to its parent disk)."""
    rows = _linux_lsblk_rows([device])
    if not rows:
        return None
    row = rows[0]
    if str(row.get("type") or "") == "part" and row.get("pkname"):
        rows = _linux_lsblk_rows([str(row["pkname"])])
        if not rows:
            return None
        row = rows[0]
    fp = _fp_from_lsblk_row(row)
    return fp if fp["disk"] else None


def _annotate_fingerprints_linux(drives: List[dict]) -> None:
    """Attach the scan-time fingerprint to each Linux drive dict as d["fp"], so
    whatever the user selects carries the identity they were shown."""
    if IS_WINDOWS:
        return
    fps = _linux_fingerprints_all()
    for d in drives:
        if "error" in d:
            continue
        fp = fps.get(d.get("device") or "")
        if fp:
            d["fp"] = fp


def _linux_identity_guard_snippet(device: str, fp: Optional[dict]) -> str:
    """Shell lines for the ROOT script, placed right after fail() is defined:
    re-checks size/serial/WWN of $DEV right before anything is written. The
    Python-side check runs BEFORE the pkexec/sudo prompt; this one runs after
    it, so a replug while the password dialog was open is still caught."""
    if not fp or not device:
        return ""
    qdev = shlex.quote(device)
    lines = [f"_GDEV={qdev}"]
    size = int(fp.get("size_bytes") or 0)
    if size:
        lines.append(
            f'[ "$(blockdev --getsize64 "$_GDEV" 2>/dev/null || echo 0)" = "{size}" ] || '
            'fail "$_GDEV is no longer the same size as the drive you confirmed - '
            'the device name may have changed. Nothing was changed."')
    for key, col, what in (("serial", "SERIAL", "serial number"), ("wwn", "WWN", "WWN")):
        v = re.sub(r"\s+", "", str(fp.get(key) or ""))
        if v:
            lines.append(
                f'[ "$(lsblk -dno {col} "$_GDEV" 2>/dev/null | head -n1 | tr -d "[:space:]")" = '
                f'{shlex.quote(v)} ] || fail "$_GDEV: the {what} no longer matches the drive you '
                'confirmed - the device name may have changed. Nothing was changed."')
    model_v = re.sub(r"\s+", " ", str(fp.get("model") or "")).strip().lower()
    if model_v:
        lines.append(
            f'[ "$(lsblk -dno MODEL "$_GDEV" 2>/dev/null | head -n1 | tr -s "[:space:]" " " | sed "s/^ //;s/ $//" | tr "[:upper:]" "[:lower:]")" = '
            f'{shlex.quote(model_v)} ] || fail "$_GDEV: the model no longer matches the drive you '
            'confirmed - the device name may have changed. Nothing was changed."')
    bus_v = re.sub(r"\s+", "", str(fp.get("bus") or "")).lower()
    if bus_v:
        lines.append(
            f'[ "$(lsblk -dno TRAN "$_GDEV" 2>/dev/null | head -n1 | tr -d "[:space:]" | tr "[:upper:]" "[:lower:]")" = '
            f'{shlex.quote(bus_v)} ] || fail "$_GDEV: the connection type no longer matches the drive you '
            'confirmed - the device name may have changed. Nothing was changed."')
    return "\n".join(lines)


def _inject_linux_guard(script: str, device: str, fp: Optional[dict]) -> str:
    """Insert the identity guard into a root script after its fail() helper
    (or, if it has none, after the first `set -...` line with one added)."""
    guard = _linux_identity_guard_snippet(device, fp)
    if not guard:
        return script
    lines = script.split("\n")
    for i, ln in enumerate(lines):
        if ln.startswith("fail()"):
            return "\n".join(lines[:i + 1] + [guard] + lines[i + 1:])
    for i, ln in enumerate(lines):
        if ln.startswith("set -"):
            return "\n".join(lines[:i + 1]
                             + ['fail() { echo "ERROR: $*" >&2; exit 1; }', guard]
                             + lines[i + 1:])
    return 'fail() { echo "ERROR: $*" >&2; exit 1; }\n' + guard + "\n" + script


# ── Protection (system disk / running-from disk / YUMIDRV marker) ────────────
def _windows_letters_on_disk(disk_num) -> List[str]:
    """Drive letters whose volume lives on physical disk `disk_num` - pure
    ctypes (no PowerShell)."""
    letters: List[str] = []
    if not IS_WINDOWS:
        return letters
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:
        return letters
    for i in range(26):
        if mask & (1 << i):
            ch = chr(ord("A") + i)
            try:
                if _windows_letter_disk_num_ioctl(f"{ch}:") == str(disk_num):
                    letters.append(f"{ch}:")
            except Exception:
                ignored()
    return letters


def _windows_protected_disks_strict() -> Optional[Set[str]]:
    """Disks Windows boots from or YUMI runs from, or None if that can't be
    determined (unlike _windows_protected_disk_nums(), which silently returns
    an empty set on failure - fine for hiding drives from a list, not for
    deciding whether to erase one)."""
    letters = {os.environ.get("SystemDrive", "C:")[:1].upper()}
    try:
        sd = str(BASE_DIR.resolve())
        if len(sd) >= 2 and sd[1] == ":" and sd[0].isalpha():
            letters.add(sd[0].upper())
    except Exception:
        ignored()
    found: Set[str] = set()
    for ch in letters:
        num = _windows_letter_disk_num_ioctl(f"{ch}:")
        if not num:
            return None
        found.add(str(num))
    found |= {str(x) for x in (_windows_protected_disk_nums_cache or ())}
    return found


def _target_protection_windows(disk_num, live_fp: Optional[dict], erase: bool) -> str:
    """"" if allowed, else "running" | "unknown" | "marker"."""
    live_fp = live_fp or {}
    strict = _windows_protected_disks_strict()
    if strict is not None and str(disk_num) in strict:
        return "running"
    if live_fp.get("is_boot") or live_fp.get("is_system"):
        return "running"
    if (strict is None and live_fp.get("is_boot") is None
            and live_fp.get("is_system") is None):
        return "unknown"
    if erase:
        for letter in _windows_letters_on_disk(disk_num):
            if _has_drive_lock_marker(letter + "\\"):
                return "marker"
    return ""


def _linux_mountpoints(device: str) -> List[str]:
    try:
        out = _check_output(["lsblk", "-nrpo", "MOUNTPOINT", device], text=True,
                            timeout=5, stderr=subprocess.DEVNULL)
    except Exception:
        return []
    return [ln.strip() for ln in out.splitlines() if ln.strip().startswith("/")]


def _linux_unmounted_partitions_have_marker(device: str) -> bool:
    """Looks for a YUMIDRV / UUIDRV / APPND file in partitions of `device` that
    aren't mounted (no automounter, app started via sudo), by mounting each one
    read-only for a moment. A partition that can't be mounted is skipped."""
    try:
        out = _check_output(["lsblk", "-nrpo", "NAME,TYPE,FSTYPE,MOUNTPOINT", device],
                            text=True, timeout=5, stderr=subprocess.DEVNULL)
    except Exception:
        return False
    for ln in out.splitlines():
        parts = ln.split(None, 3)
        if len(parts) < 3 or parts[1] != "part" or len(parts) == 4:
            continue                    # not a partition, or already mounted
        if parts[2].lower() not in ("vfat", "exfat", "ntfs", "ntfs3", "ext2", "ext3", "ext4"):
            continue
        tmp = ""
        try:
            tmp = tempfile.mkdtemp(prefix="yumi-lockcheck-")
            r = _run(["mount", "-o", "ro", parts[0], tmp], capture_output=True, timeout=5)
            if r.returncode != 0:
                continue
            try:
                if _has_drive_lock_marker(tmp):
                    return True
            finally:
                _run(["umount", tmp], capture_output=True, timeout=10)
        except Exception:
            continue
        finally:
            if tmp:
                try:
                    os.rmdir(tmp)
                except OSError:
                    ignored()
    return False


def _target_protection_linux(device: str, erase: bool) -> str:
    if _device_is_boot_backing(device):
        return "running"
    if erase:
        for mnt in _linux_mountpoints(device):
            if _has_drive_lock_marker(mnt):
                return "marker"
        if _linux_unmounted_partitions_have_marker(device):
            return "marker"
    return ""


# ── "What's on this drive?" - spot an installed OS before it gets erased ─────────
# Before Prepare, Wipe & Format, Write image and Copy-to-another-drive erase a
# drive, YUMI looks at what it holds and says so in plain words ("This drive
# appears to have Windows installed"). It reads only the partition table and the
# first bytes of each partition (no mounting), plus a few well-known files on
# partitions that are already mounted. Read-only, best effort, never blocks:
# anything it can't read simply isn't reported. It never replaces the hard
# protections (running system disk, YUMIDRV/UUIDRV/APPND files).

_GPT_TYPES = {
    "c12a7328-f81f-11d2-ba4b-00a0c93ec93b": "esp",
    "e3c9e316-0b5c-4db8-817d-f92df00215ae": "ms_reserved",
    "de94bba4-06d1-4d40-a16a-bfd50179d6ac": "win_recovery",
    "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7": "basic_data",
    "0fc63daf-8483-4772-8e79-3d69d8477de4": "linux_fs",
    "4f68bce3-e8cd-4db1-96e7-fbcaf984b709": "linux_root",
    "44479540-f297-41b2-9af7-d131d5f0458a": "linux_root",
    "b921b045-1df0-41c3-af44-4c6f280d3fae": "linux_root",
    "933ac7e1-2eb4-4f13-b844-0e14e2aef915": "linux_home",
    "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f": "linux_swap",
    "e6d6d379-f507-44c2-a23c-238f2a3df928": "linux_lvm",
    "a19d880f-05fc-4d3b-a006-743f0f84911e": "linux_raid",
    "ca7d7ccb-63ed-4c53-861c-1742536059cc": "luks",
    "bc13c2ff-59e6-4262-a352-b275fd6f7172": "linux_boot",
    "7c3457ef-0000-11aa-aa11-00306543ecac": "apfs",
    "48465300-0000-11aa-aa11-00306543ecac": "hfs",
    "426f6f74-0000-11aa-aa11-00306543ecac": "apple_boot",
    "21686148-6449-6e6f-744e-656564454649": "bios_boot",
}
_MBR_TYPES = {0x07: "ntfs_or_exfat", 0x27: "win_recovery", 0x83: "linux_fs", 0x82: "linux_swap",
              0x8E: "linux_lvm", 0xFD: "linux_raid", 0xAF: "hfs", 0xEF: "esp", 0x0B: "fat",
              0x0C: "fat", 0x0E: "fat", 0x06: "fat", 0x17: "hidden_ntfs", 0x00: "empty"}
# Boot-loader folders inside EFI\ on the startup (EFI system) partition -> system.
_EFI_VENDORS = {
    "microsoft": "Windows", "ubuntu": "Ubuntu", "debian": "Debian", "fedora": "Fedora",
    "opensuse": "openSUSE", "suse": "SUSE", "arch": "Arch Linux", "manjaro": "Manjaro",
    "pop": "Pop!_OS", "linuxmint": "Linux Mint", "centos": "CentOS", "rocky": "Rocky Linux",
    "almalinux": "AlmaLinux", "redhat": "Red Hat", "kali": "Kali Linux", "zorin": "Zorin OS",
    "elementary": "elementary OS", "neon": "KDE neon", "endeavouros": "EndeavourOS",
    "gentoo": "Gentoo", "void": "Void Linux", "nixos": "NixOS", "mx": "MX Linux",
    "pendrivelinux": "PendriveLinux OS", "refind": "", "boot": "", "tools": "",
}
_LINUX_FS = ("ext2", "ext3", "ext4", "btrfs", "xfs")


def _raw_read(dev_path: str, offset: int, size: int) -> bytes:
    """Read `size` bytes at `offset` from a whole-disk device. Reads are aligned to 4 KiB
    so Windows' \\\\.\\PhysicalDriveN (which only accepts sector-aligned I/O) works."""
    start = offset - (offset % 4096)
    end = offset + size
    end += (-end) % 4096
    fd = os.open(dev_path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        os.lseek(fd, start, os.SEEK_SET)
        buf = b""
        while len(buf) < end - start:
            chunk = os.read(fd, min(1 << 20, end - start - len(buf)))
            if not chunk:
                break
            buf += chunk
    finally:
        os.close(fd)
    return buf[offset - start: offset - start + size]


def _guid_le(b: bytes) -> str:
    if len(b) < 16:
        return ""
    d1 = int.from_bytes(b[0:4], "little"); d2 = int.from_bytes(b[4:6], "little")
    d3 = int.from_bytes(b[6:8], "little")
    return f"{d1:08x}-{d2:04x}-{d3:04x}-{b[8:10].hex()}-{b[10:16].hex()}"


def _read_partition_table(read) -> Tuple[str, List[dict]]:
    """(style, partitions) from the start of a disk. `read(offset, size)` reads the
    disk. Each partition: {"start": byte offset, "size": bytes, "type": key, "name": str}."""
    mbr = read(0, 512)
    if len(mbr) < 512 or mbr[510:512] != b"\x55\xaa":
        return "", []
    entries = [mbr[446 + i * 16: 462 + i * 16] for i in range(4)]
    if any(e[4] == 0xEE for e in entries):
        for sec in (512, 4096):
            hdr = read(sec, 92)
            if hdr[:8] != b"EFI PART":
                continue
            ent_lba = int.from_bytes(hdr[72:80], "little")
            n = min(int.from_bytes(hdr[80:84], "little"), 128)
            esz = int.from_bytes(hdr[84:88], "little") or 128
            raw = read(ent_lba * sec, n * esz)
            parts = []
            for i in range(n):
                e = raw[i * esz:(i + 1) * esz]
                if len(e) < 128 or not any(e[:16]):
                    continue
                first = int.from_bytes(e[32:40], "little")
                last = int.from_bytes(e[40:48], "little")
                guid = _guid_le(e[:16])
                parts.append({"start": first * sec, "size": max(0, last - first + 1) * sec,
                              "type": _GPT_TYPES.get(guid, "other"),
                              "name": e[56:128].decode("utf-16-le", "ignore").split("\x00")[0]})
            return "gpt", parts
        return "gpt", []
    parts = []
    for e in entries:
        t = e[4]
        lba = int.from_bytes(e[8:12], "little")
        cnt = int.from_bytes(e[12:16], "little")
        if t == 0 or not cnt:
            continue
        parts.append({"start": lba * 512, "size": cnt * 512,
                      "type": "extended" if t in (0x05, 0x0F, 0x85) else _MBR_TYPES.get(t, "other"),
                      "name": ""})
    return "mbr", parts


def _fs_signature(b: bytes) -> Tuple[str, str]:
    """(filesystem, label) from the first ~68 KiB of a partition."""
    def at(off, sig):
        return b[off:off + len(sig)] == sig
    if at(3, b"-FVE-FS-"):
        return "bitlocker", ""
    if at(0, b"LUKS\xba\xbe"):
        return "luks", ""
    if at(3, b"NTFS    "):
        return "ntfs", ""
    if at(3, b"EXFAT   "):
        return "exfat", ""
    if at(3, b"ReFS\x00\x00\x00\x00"):
        return "refs", ""
    if at(82, b"FAT32   "):
        return "fat32", b[71:82].decode("ascii", "ignore").strip()
    if at(54, b"FAT1") or at(54, b"FAT  "):
        return "fat", b[43:54].decode("ascii", "ignore").strip()
    if at(32, b"NXSB"):
        return "apfs", ""
    if b[1024:1026] in (b"H+", b"HX"):
        return "hfs", ""
    if at(1080, b"\x53\xef"):
        return "ext4", b[1144:1160].split(b"\x00")[0].decode("utf-8", "ignore")
    if at(0x10040, b"_BHRfS_M"):
        return "btrfs", b[0x1012b:0x1022b].split(b"\x00")[0].decode("utf-8", "ignore")
    if at(0, b"XFSB"):
        return "xfs", b[108:120].split(b"\x00")[0].decode("utf-8", "ignore")
    if at(4086, b"SWAPSPACE2"):
        return "swap", ""
    if at(0x8001, b"CD001"):
        return "iso9660", ""
    return "", ""


def _fat_efi_vendor_dirs(read, part_start: int) -> List[str]:
    """Names of the folders inside \\EFI on a FAT12/16/32 partition (long names included),
    read straight from the disk - the EFI system partition usually has no drive letter."""
    bs = read(part_start, 512)
    if len(bs) < 512 or bs[510:512] != b"\x55\xaa":
        return []
    bps = int.from_bytes(bs[11:13], "little")
    spc = bs[13]
    rsv = int.from_bytes(bs[14:16], "little")
    nfats = bs[16]
    root_ents = int.from_bytes(bs[17:19], "little")
    fatsz = int.from_bytes(bs[22:24], "little") or int.from_bytes(bs[36:40], "little")
    if bps not in (512, 1024, 2048, 4096) or not spc or not nfats or not fatsz:
        return []
    clus = bps * spc
    fat_off = part_start + rsv * bps
    root_dir_secs = (root_ents * 32 + bps - 1) // bps
    data_off = part_start + (rsv + nfats * fatsz + root_dir_secs) * bps
    fat32 = root_ents == 0
    fat_cache: Dict[int, bytes] = {}

    def next_cluster(c: int) -> int:
        width = 4 if fat32 else 2
        off = c * width
        blk = off // 4096
        if blk not in fat_cache:
            fat_cache[blk] = read(fat_off + blk * 4096, 4096)
        raw = fat_cache[blk][off % 4096: off % 4096 + width]
        v = int.from_bytes(raw, "little") & (0x0FFFFFFF if fat32 else 0xFFFF)
        return v

    def read_chain(c: int, limit: int = 64) -> bytes:
        out = b""
        for _ in range(limit):
            if c < 2 or c >= (0x0FFFFFF8 if fat32 else 0xFFF8):
                break
            out += read(data_off + (c - 2) * clus, clus)
            c = next_cluster(c)
        return out

    def entries(data: bytes):
        lfn: List[str] = []
        for i in range(0, len(data) - 31, 32):
            e = data[i:i + 32]
            if e[0] == 0:
                break
            if e[0] == 0xE5:
                lfn = []
                continue
            if e[11] == 0x0F:
                part = (e[1:11] + e[14:26] + e[28:32]).decode("utf-16-le", "ignore")
                lfn.insert(0, part.split("\x00")[0].replace("￿", ""))
                continue
            short = (e[0:8].decode("ascii", "ignore").strip()
                     + ("." + e[8:11].decode("ascii", "ignore").strip()
                        if e[8:11].strip() else ""))
            name = "".join(lfn) or short
            lfn = []
            cl = int.from_bytes(e[26:28], "little") | (int.from_bytes(e[20:22], "little") << 16)
            yield name, bool(e[11] & 0x10), cl

    if fat32:
        root = read_chain(int.from_bytes(bs[44:48], "little"))
    else:
        root = read(part_start + (rsv + nfats * fatsz) * bps, root_dir_secs * bps)
    for name, is_dir, cl in entries(root):
        if is_dir and name.upper() == "EFI":
            return [n for n, d_, _c in entries(read_chain(cl)) if d_ and n not in (".", "..")]
    return []


def _read_os_release(root: str) -> str:
    for rel in ("etc/os-release", "usr/lib/os-release"):
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
                vals = dict(ln.strip().split("=", 1) for ln in f if "=" in ln)
            return (vals.get("PRETTY_NAME") or vals.get("NAME") or "Linux").strip().strip('"')
        except Exception:
            continue
    return ""


_FS_SHOWN = {"ntfs": "NTFS", "exfat": "exFAT", "fat32": "FAT32", "fat": "FAT", "refs": "ReFS",
             "ext4": "ext2/3/4", "btrfs": "Btrfs", "xfs": "XFS", "apfs": "APFS", "hfs": "HFS+",
             "swap": "Linux swap", "bitlocker": "BitLocker", "luks": "LUKS",
             "iso9660": "ISO 9660"}


def _size_words(n: int) -> str:
    if not n:
        return ""
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    return f"{max(1, round(n / 1024 ** 2))} MB"


def _describe_partition(p: dict, fs: str, label: str) -> str:
    """'NTFS, 2.0 GB' / 'EFI system partition, 100 MB' / 'ext2/3/4 "data", 8.0 GB'."""
    if p.get("type") == "esp":
        kind = "EFI system partition"
    elif p.get("type") == "win_recovery":
        kind = "Windows recovery"
    elif fs:
        kind = _FS_SHOWN.get(fs, fs)
    else:
        kind = "no recognised file system"
    if label:
        kind += f' "{label}"'
    size = _size_words(p.get("size") or 0)
    return f"{kind}, {size}" if size else kind


def drive_main_part_start(d: Optional[dict]) -> Optional[int]:
    """Byte offset of drive d's own partition - the one with its drive letter /
    mount point, the only one YUMI looks inside. None if it can't be told."""
    if not d or "error" in d:
        return None
    try:
        if IS_WINDOWS:
            letter = str(d.get("device") or d.get("path") or "")[:2].upper()
            if len(letter) != 2 or letter[1] != ":":
                return None
            with _Win32RawHandle(f"\\\\.\\{letter}", writable=False) as h:
                out = h.ioctl_buffered(_IOCTL_DISK_GET_PARTITION_INFO_EX, b"", 144)
            # PARTITION_INFORMATION_EX: PartitionStyle(4), padding(4), StartingOffset(8)
            return struct.unpack_from("<q", out, 8)[0] if len(out) >= 16 else None
        name = os.path.basename(str(d.get("partition") or ""))
        if not name:
            return None
        with open(f"/sys/class/block/{name}/start") as f:
            return int(f.read().strip()) * 512
    except Exception:
        return None


def detect_drive_systems(disk, mounted_roots: Optional[List[str]] = None,
                         read=None, main_start: Optional[int] = None) -> List[dict]:
    """What the drive appears to hold, as a list of findings
    {"kind": windows|macos|linux|encrypted|image|setup|yumi_os|other_parts,
     "text": plain words,
     "system": True if erasing it would destroy an installed system or encrypted data}.
    `disk` is a Windows disk number or a Linux whole-disk device. `main_start` is the
    byte offset of the partition with the drive's letter / mount point (see
    drive_main_part_start); when given, the disk's other partitions are listed
    (other_parts), since Prepare and Wipe erase them too. Never raises."""
    findings: List[dict] = []
    try:
        if read is None:
            dev = (f"\\\\.\\PhysicalDrive{int(disk)}" if IS_WINDOWS else str(disk))
            read = lambda off, size: _raw_read(dev, off, size)     # noqa: E731
        style, parts = _read_partition_table(read)
    except Exception:
        style, parts = "", []
    roots = [r for r in (mounted_roots or []) if r]

    def add(kind, text, system, strong=None):
        # "strong" = definite or near-certain (a named system, a Windows recovery /
        # Linux root / APFS partition, encryption): erasing it means typing ERASE.
        # A guess (just a Linux-formatted partition) warns but doesn't ask.
        if not any(f["kind"] == kind for f in findings):
            findings.append({"kind": kind, "text": text, "system": system,
                             "strong": system if strong is None else strong})

    # Whole-disk ISO written straight to the drive (live / installer USB).
    try:
        if read(0x8001, 5) == b"CD001":
            add("image", "a bootable ISO image written directly to the drive (a live or "
                         "installer USB)", False)
    except Exception:
        ignored()

    fs_seen: List[Tuple[dict, str, str]] = []
    efi_systems: List[str] = []
    is_yumi = False
    for p in parts:
        fs, label = "", ""
        try:
            fs, label = _fs_signature(read(p["start"], 0x10230))
        except Exception:
            ignored()
        fs_seen.append((p, fs, label))
        if (fs in ("fat", "fat32") and label.upper() == "VTOYEFI") or p.get("name") == "VTOYEFI":
            is_yumi = True
        if p["type"] == "esp" or (fs in ("fat", "fat32") and p["size"] <= 2 * 1024 ** 3):
            try:
                for v in _fat_efi_vendor_dirs(read, p["start"]):
                    sysname = _EFI_VENDORS.get(v.lower())
                    if sysname and sysname not in efi_systems:
                        efi_systems.append(sysname)
            except Exception:
                ignored()

    types = {p["type"] for p in parts}
    fss = {fs for _p, fs, _l in fs_seen}
    big_ntfs = any(fs == "ntfs" and p["size"] >= 16 * 1024 ** 3 for p, fs, _l in fs_seen)

    # Files on partitions that are already mounted / have a letter.
    win_installed = win_setup = mac_installed = False
    linux_name = ""
    for r in roots:
        try:
            if os.path.isdir(os.path.join(r, "Windows", "System32")):
                win_installed = True
            if (os.path.isfile(os.path.join(r, "sources", "install.wim"))
                    or os.path.isfile(os.path.join(r, "sources", "install.esd"))):
                win_setup = True
            if os.path.isfile(os.path.join(r, "System", "Library", "CoreServices",
                                           "SystemVersion.plist")):
                mac_installed = True
            if not linux_name and os.path.isdir(os.path.join(r, "etc")):
                linux_name = _read_os_release(r)
        except Exception:
            ignored()

    # PendriveLinux OS that YUMI itself installed after its own partitions.
    plx = any(lbl == OSIMG_DEFAULT_LABEL for _p, _f, lbl in fs_seen)
    if is_yumi and plx:
        add("yumi_os", "PendriveLinux OS installed with YUMI", False)

    # Windows
    if win_installed or "ms_reserved" in types or "win_recovery" in types or (
            "Windows" in efi_systems and big_ntfs and not win_setup):
        why = []
        if win_installed:
            why.append("a Windows folder")
        if "win_recovery" in types:
            why.append("a Windows recovery partition")
        if "ms_reserved" in types:
            why.append("a Microsoft reserved partition")
        if "Windows" in efi_systems:
            why.append("Windows startup files")
        add("windows", "Windows installed" + (f" ({', '.join(why)})" if why else ""), True)
    elif win_setup:
        add("setup", "a Windows setup (installer) drive", False)

    # Linux
    linux_parts = (types & {"linux_root", "linux_swap", "linux_lvm", "linux_raid", "linux_boot"}
                   or fss & {"swap"})
    linux_efi = [s for s in efi_systems if s not in ("Windows", "PendriveLinux OS")]
    has_linux_fs = bool(fss & set(_LINUX_FS)) and not (is_yumi and plx and
                                                        sum(1 for f in fss if f in _LINUX_FS) == 1)
    if linux_name or (has_linux_fs and (linux_parts or linux_efi)):
        name = linux_name or (linux_efi[0] if linux_efi else "Linux")
        add("linux", f"{name} installed" if name != "Linux" else "a Linux system installed", True)
    elif has_linux_fs:
        add("linux", "a Linux-formatted partition (it may hold a Linux system or just files)",
            True, strong=False)

    # Mac
    if mac_installed or types & {"apfs", "hfs", "apple_boot"} or fss & {"apfs", "hfs"}:
        add("macos", "macOS installed" if mac_installed else
            "Mac-formatted partitions (APFS/HFS+) - it may be a Mac startup disk or a "
            "Time Machine backup", True)

    # Encrypted
    enc = [n for n, on in (("BitLocker", "bitlocker" in fss),
                           ("LUKS", "luks" in fss or "luks" in types)) if on]
    if enc:
        add("encrypted", f"encrypted partitions ({' / '.join(enc)}) - YUMI can't see what's on "
                         "them, but erasing them destroys the data", True)

    # Other partitions. YUMI only looks inside the one with the drive letter / mount
    # point, but Prepare and Wipe erase the whole disk. Informational only. Left out:
    # Ventoy's own boot partition, the Microsoft reserved placeholder (no files), the
    # PendriveLinux OS partition (reported above) and the partitions of a disk image
    # written to the drive (reported as an image).
    if (main_start is not None and not any(f["kind"] == "image" for f in findings)
            and any(p["start"] == main_start for p in parts)):
        others = []
        for p, fs, label in fs_seen:
            if p["start"] == main_start or p["type"] in ("ms_reserved", "empty"):
                continue
            if label.upper() == "VTOYEFI" or p.get("name") == "VTOYEFI":
                continue
            if is_yumi and label == OSIMG_DEFAULT_LABEL:
                continue
            others.append(_describe_partition(p, fs, label))
        if others:
            n = len(others)
            shown = "; ".join(others[:3]) + (f"; +{n - 3} more" if n > 3 else "")
            add("other_parts", f"{n} other partition{'s' if n > 1 else ''} ({shown}) that "
                               f"may hold files", False)
    return findings


def drive_mounted_roots(d: Optional[dict]) -> List[str]:
    """Mounted folders / drive letters of every partition on drive d's disk."""
    if not d:
        return []
    out: List[str] = []
    if IS_WINDOWS:
        num = d.get("disk_num") or d.get("phys_drive")
        letters = list(d.get("letters") or [])
        if num not in (None, ""):
            try:
                letters += _windows_letters_on_disk(num)
            except Exception:
                ignored()
        for l in letters:
            root = f"{str(l)[0].upper()}:\\"
            if root not in out:
                out.append(root)
    else:
        dev = d.get("device") or ""
        if dev:
            out = _linux_mountpoints(dev)
        if d.get("path") and d["path"] not in out:
            out.append(d["path"])
    return out


def drive_erase_scope(d: Optional[dict], roots: Optional[List[str]] = None) -> str:
    """The physical disk an erase covers, the way people can recognise it:
    "Disk 2 (E:, F:)" on Windows, "/dev/sdb (/media/lance/USB)" on Linux.
    Preparing or wiping erases the whole disk, not just the volume that was
    picked, and a drive letter alone hides that. `roots` are the mounted
    letters / folders of every partition on the disk (drive_mounted_roots);
    without them only the selected drive's own letter / mount point is named."""
    if not d or "error" in d:
        return "this drive"
    if IS_WINDOWS:
        num = d.get("disk_num") if d.get("disk_num") not in (None, "") else d.get("phys_drive")
        disk = f"Disk {num}" if num not in (None, "") else ""
        if roots is None:
            roots = list(d.get("letters") or []) or [str(d.get("device") or d.get("path") or "")]
        vols = []
        for r in roots:
            r = str(r)
            if len(r) >= 2 and r[1] == ":" and r[0].isalpha() and f"{r[0].upper()}:" not in vols:
                vols.append(f"{r[0].upper()}:")
    else:
        disk = str(d.get("device") or "")
        if roots is None:
            roots = [d["path"]] if d.get("path") else []
        vols = [str(r) for r in roots if r]
        vols = list(dict.fromkeys(vols))
    if vols:
        shown = ", ".join(vols[:4]) + (f", +{len(vols) - 4} more" if len(vols) > 4 else "")
        return f"{disk} ({shown})" if disk else shown
    return disk or "this drive"


# What else an erase takes with it, in each platform's own words: Windows users
# know volumes (drive letters); Linux users know partitions.
ERASE_ALSO = ("including any other volumes or partitions on it" if IS_WINDOWS
              else "including any other partitions on it")


def disk_erase_words(d: Optional[dict], roots: Optional[List[str]] = None) -> str:
    """'everything on Disk 2 (E:, F:), including any other volumes or partitions on
    it' - for every action that erases a whole disk (Prepare, Wipe & Format, Write
    image, Copy to another drive). Adding or removing ISOs only touches files on the
    drive's own letter / mount point; see drive_volume_name()."""
    return f"everything on {drive_erase_scope(d, roots)}, {ERASE_ALSO}"


def drive_volume_name(d: Optional[dict]) -> str:
    """The volume ISOs are added to / removed from: 'E:' on Windows, the mount
    point on Linux - the part of the disk those actions touch."""
    if not d:
        return "the drive"
    if IS_WINDOWS:
        r = str(d.get("device") or d.get("path") or "")
        return f"{r[0].upper()}:" if len(r) >= 2 and r[1] == ":" and r[0].isalpha() else "the drive"
    return str(d.get("path") or d.get("device") or "the drive")


def drive_disk_id(d: Optional[dict]):
    """The whole-disk id detect_drive_systems() takes for drive d, or None."""
    if not d or "error" in d:
        return None
    if IS_WINDOWS:
        num = d.get("disk_num") or d.get("phys_drive")
        return None if num in (None, "") else str(num)
    return d.get("device") or None


def systems_warning_lines(findings: List[dict]) -> List[str]:
    """Plain sentences for a confirmation dialog, most serious first."""
    lines = []
    for f in sorted(findings, key=lambda f: not f["system"]):
        if f["kind"] in ("setup", "image"):
            lines.append(f"This drive appears to be {f['text']}.")
        elif f["kind"] in ("yumi_os", "other_parts"):
            lines.append(f"This drive has {f['text']}.")
        else:
            lines.append(f"This drive appears to have {f['text']}.")
    return lines


def systems_short_names(findings: List[dict]) -> str:
    """"Windows and Fedora installed" - the systems in one short phrase."""
    names = [f["text"].split(" (")[0].split(" - ")[0] for f in findings if f.get("system")][:3]
    if names and all(n.endswith(" installed") for n in names):
        bare = [n[:-len(" installed")] for n in names]
        return (", ".join(bare[:-1]) + " and " + bare[-1] if len(bare) > 1 else bare[0]) + " installed"
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else (names[0] if names else "")


def systems_erase_sentence(findings: List[dict]) -> str:
    sys_ = [f for f in findings if f["system"]]
    if not sys_:
        return ""
    return ("Erasing it destroys that system and everything on it. If this is a computer's "
            "internal drive or a backup drive, cancel now.")


_PROTECTION_TEXT = {
    "running": "This is the drive Windows or YUMI is running from, so YUMI won't touch it.",
    "unknown": ("YUMI couldn't confirm that this isn't the drive the system is running "
                "from, so it won't touch it."),
    "marker":  ("This drive has a YUMIDRV, UUIDRV or APPND file in its main partition, which "
                "protects it from being erased. Delete that file if you really want to erase "
                "the drive."),
}


def _check_target(expected: Optional[dict], *, device: str = "", disk_num=None,
                  letter: str = "", erase: bool = True
                  ) -> Tuple[bool, str, Optional[dict]]:
    """The single pre-write gate: is this still the confirmed disk AND is it
    allowed to be changed? Returns (ok, reason, live_fingerprint)."""
    if not expected:
        return False, ("YUMI has no record of which drive you confirmed, so it won't "
                       "write to it. Refresh the drive list and try again."), None
    if IS_WINDOWS:
        if disk_num in (None, "") and not letter:
            return False, "Couldn't tell which physical disk this is. Nothing was changed.", None
        ok, why, live = verify_fingerprint(
            expected, lambda: _windows_fingerprint(disk_num=disk_num, letter=letter))
        shown = (f"Disk {disk_num}" if disk_num not in (None, "") else letter)
    else:
        if not device:
            return False, "Couldn't tell which drive this is. Nothing was changed.", None
        ok, why, live = verify_fingerprint(
            expected, lambda: _capture_fingerprint_linux(device))
        shown = device
    if not ok:
        return False, (f"{shown} is no longer the drive you confirmed: {why}. The drive "
                       "may have been unplugged and replugged. Nothing was changed - "
                       "refresh the drive list and try again."), live
    if IS_WINDOWS:
        prot = _target_protection_windows(live.get("disk"), live, erase)
    else:
        prot = _target_protection_linux(device, erase)
    if prot:
        return False, _PROTECTION_TEXT.get(prot, "This drive is protected."), live
    return True, "", live


def _physical_fp(fp: Optional[dict]) -> Optional[dict]:
    """The parts of a disk fingerprint that survive erasing it (disk number, size,
    model, serial, bus) - for re-checks after a clean/repartition, which change the
    disk signature and partition count."""
    if not fp:
        return fp
    return {k: v for k, v in fp.items() if k not in ("signature", "partitions")}


def _guard_job_target(body: dict, q: queue.Queue, *, key: str = "fingerprint",
                      device: str = "", disk_num=None, letter: str = "",
                      erase: bool = True) -> Optional[dict]:
    """Worker-side wrapper: runs _check_target() against body[key]. On
    failure it reports the error, finishes the job (rc=1) and returns None;
    the caller must simply `return`. On success returns the live fingerprint."""
    ok, reason, live = _check_target(body.get(key), device=device, disk_num=disk_num,
                                     letter=letter, erase=erase)
    if not ok:
        q.put({"type": "error", "text": reason})
        q.put({"type": "done", "rc": 1})
        return None
    return live


def _describe_target(fp: Optional[dict]) -> str:
    """One-line description for the log / bug reports (no serial numbers)."""
    if not fp:
        return "unknown drive"
    where = (f"Disk {fp.get('disk')}" if fp.get("platform") == "windows"
             else str(fp.get("disk") or "?"))
    gb = (fp.get("size_bytes") or 0) / 1024 ** 3
    bits = [where]
    if fp.get("model"):
        bits.append(f"\"{fp['model']}\"")
    if gb:
        bits.append(f"{gb:.1f} GB")
    if fp.get("bus"):
        bits.append(f"bus {fp['bus']}")
    return ", ".join(bits)


# ── Volume identity: is this still the drive the user picked? (file jobs) ──
# Whole-disk jobs are pinned to a disk fingerprint (above). Jobs that only write
# files (add/download/remove an ISO, VHD, PortableEMU, boot order, Installed.txt,
# ventoy.json, persistence, VM disks) carry the identity of the volume picked at
# the drive scan and refuse to write if a different volume is now at that letter
# or mount point. Fail-closed: a field known at pick time that can't be read now
# counts as a mismatch.
#
#   windows: volume (\\?\Volume{GUID}\), fs_serial (filesystem serial,
#            new on every format), product / serial (USB hardware IDs, when
#            the device reports them)
#   linux:   volume (filesystem UUID), partuuid
def _windows_volume_identity(letter: str) -> Optional[dict]:
    if not IS_WINDOWS or not re.fullmatch(r"[A-Za-z]:?", letter or ""):
        return None
    root = f"{letter[0].upper()}:\\"
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.GetVolumeNameForVolumeMountPointW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        k32.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.LPWSTR, wintypes.DWORD]
        old_mode = wintypes.DWORD(0)
        try:
            k32.SetThreadErrorMode(0x0001 | 0x8000, ctypes.byref(old_mode))
            restore = True
        except Exception:
            restore = False
        try:
            gbuf = ctypes.create_unicode_buffer(64)
            if not k32.GetVolumeNameForVolumeMountPointW(root, gbuf, 64):
                return None
            serial = wintypes.DWORD(0)
            fsbuf = ctypes.create_unicode_buffer(64)
            if not k32.GetVolumeInformationW(root, None, 0, ctypes.byref(serial),
                                             None, None, fsbuf, 64):
                return None
        finally:
            if restore:
                try:
                    k32.SetThreadErrorMode(old_mode.value, None)
                except Exception:
                    ignored()
    except Exception:
        return None
    hw = _windows_letter_storage_desc(root[:2]) or {}
    return {
        "platform":  "windows",
        "volume":    gbuf.value.strip().lower(),
        "fs_serial": f"{serial.value:08x}",
        "fs":        fsbuf.value.strip(),
        "product":   hw.get("product", ""),
        "serial":    hw.get("serial", ""),
    }


def _linux_mount_source(path: str) -> str:
    """Block device mounted at `path` (exact mount point), or ""."""
    try:
        want = os.path.realpath(path).rstrip("/") or "/"
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if "-" not in parts:
                    continue
                mnt = parts[4].replace("\\040", " ")
                if (os.path.realpath(mnt).rstrip("/") or "/") != want:
                    continue
                src = parts[parts.index("-") + 2]
                if src.startswith("/dev/"):
                    return os.path.realpath(src)
    except Exception:
        ignored()
    return ""


def _linux_volume_identity(path: str) -> Optional[dict]:
    if IS_WINDOWS or not path:
        return None
    dev = os.path.realpath(path) if str(path).startswith("/dev/") else _linux_mount_source(path)
    if not dev:
        return None

    def _link_to(dirname: str) -> str:
        try:
            for name in os.listdir(dirname):
                if os.path.realpath(os.path.join(dirname, name)) == dev:
                    return name
        except OSError:
            ignored()
        return ""

    uuid = _link_to("/dev/disk/by-uuid")
    partuuid = _link_to("/dev/disk/by-partuuid")
    if not uuid and not partuuid:
        # No udev symlinks (minimal / container systems) - ask lsblk.
        try:
            out = _check_output(["lsblk", "-ndo", "UUID,PARTUUID", "-P", dev],
                                text=True, timeout=5, stderr=subprocess.DEVNULL)
            m_u = re.search(r'(?<![A-Z])UUID="([^"]*)"', out)
            m_p = re.search(r'PARTUUID="([^"]*)"', out)
            uuid = m_u.group(1) if m_u else ""
            partuuid = m_p.group(1) if m_p else ""
        except Exception:
            ignored()
    if not uuid and not partuuid:
        return None
    return {"platform": "linux", "volume": uuid.lower(), "partuuid": partuuid.lower(),
            "source": dev}


def volume_identity(path_or_dev) -> Optional[dict]:
    """Identity of the volume at a drive letter / mount point / partition
    device, or None if it can't be read."""
    p = str(path_or_dev or "")
    if not p:
        return None
    if IS_WINDOWS:
        return _windows_volume_identity(p[:2]) if re.match(r"[A-Za-z]:", p) else None
    return _linux_volume_identity(p)


def volume_identity_mismatch(expected: Optional[dict], live: Optional[dict]) -> str:
    """"" if `live` is the volume described by `expected`, else a short reason."""
    if not expected:
        return "YUMI has no record of which drive this was started on"
    if not live:
        return "its volume can't be identified any more"
    if expected.get("platform") != live.get("platform"):
        return "it is a different kind of volume"
    for key, what in (("volume", "volume ID"), ("partuuid", "partition ID"),
                      ("fs_serial", "filesystem serial number"),
                      ("product", "device model"), ("serial", "device serial number")):
        ev = _fp_norm(expected.get(key))
        if not ev:
            continue
        lv = _fp_norm(live.get(key))
        if not lv:
            return f"its {what} can no longer be read"
        if ev != lv:
            return f"its {what} doesn't match"
    if not (_fp_norm(expected.get("volume")) or _fp_norm(expected.get("partuuid"))):
        return "YUMI has no record of which drive this was started on"
    return ""


def check_volume(expected: Optional[dict], path, tail: Optional[str] = None) -> str:
    """"" if the volume at `path` is still `expected`; else a full sentence
    to show the user. One short retry absorbs a transient read failure."""
    why = ""
    for i in range(2):
        why = volume_identity_mismatch(expected, volume_identity(path))
        if not why:
            return ""
        if i == 0 and expected:
            time.sleep(0.5)
    shown = str(path).rstrip("\\/") or str(path)
    return (f"{shown} is no longer the drive this was started on: {why}. The drive may have "
            "been swapped, reformatted or re-prepared. "
            + (tail or "Nothing was written to it - refresh the drive list and try again."))


def _guard_volume(body: dict, path, q: queue.Queue) -> bool:
    """Worker-side check for file jobs: True if `path` is still the volume in
    body["volumeId"]. On False the error has been reported; the caller finishes
    the job (rc=1) without writing anything."""
    why = check_volume(body.get("volumeId"), path)
    if why:
        q.put({"type": "error", "text": why})
        return False
    return True


def _plan_line(live: Optional[dict], requested: str, resolved: str,
               probe_state: Optional[bool], target: str) -> str:
    """The decision log line: what was asked, what YUMI found, what it will do."""
    probe = {True: "found", False: "not found", None: "unreadable"}[probe_state] \
        if probe_state in (True, False, None) else str(probe_state)
    flag = "update (/U)" if resolved == "update" else "fresh install (/I, ERASES the drive)"
    return (f"Plan: requested={requested}; existing YUMI/Ventoy on drive: {probe}; "
            f"will run: {flag}; target {target} = {_describe_target(live)}")


# Job functions whose body MUST carry the fingerprint of the confirmed drive
# (GUI refuses to start them without one; the worker re-verifies it).
_JOB_FP_KEYS = {
    "run_prepare":          "fingerprint",
    "run_wipe":             "fingerprint",
    "run_flash_image":      "fingerprint",
    "run_clone_drive":      "dstFingerprint",
    "run_osimage_install":  "fingerprint",
}

# Jobs that rewrite or read the whole drive. While one of these runs, queued copies and
# downloads hold off (they resume when it ends), and none of these starts while a copy
# or download is still writing to a drive.
_EXCLUSIVE_JOBS = frozenset(_JOB_FP_KEYS) | {"run_backup_drive"}


def _norm_letter(x) -> str:
    x = str(x or "").rstrip("\\/").upper()
    return x if x.endswith(":") else x + ":"


def _script_device_and_mount() -> Tuple[str, str]:
    """The block device/mountpoint backing the running script itself, so
    list_drives() can exclude it from the target list (never let the user
    pick the drive YUMI is currently running from). This can't change
    while the process is alive - BASE_DIR's underlying mount doesn't move
    at runtime - so it's resolved once and cached, instead of shelling
    out to `df` on every single list_drives() call. That matters more
    than it looks: list_drives() runs on every 1.5s background poll tick
    (see _poll_drive_changes), so an uncached df call here meant a
    subprocess spawn roughly every 1.5 seconds, forever, for a value
    that's fixed for the life of the process."""
    global _script_dev_mnt_cache
    if _script_dev_mnt_cache is not None:
        return _script_dev_mnt_cache
    script_dev, script_mnt = "", ""
    try:
        mp_out = _check_output(
            ["df", "--output=source,target", str(BASE_DIR)],
            text=True, timeout=3,
        ).splitlines()
        if len(mp_out) >= 2:
            parts = mp_out[1].strip().split()
            if len(parts) >= 2:
                script_dev = parts[0].strip()   # e.g. /dev/sdb1
                script_mnt = parts[1].strip().rstrip("/")  # strip trailing /
    except Exception:
        ignored()
    _script_dev_mnt_cache = (script_dev, script_mnt)
    return _script_dev_mnt_cache

def poll_drive_identities(all_drives: bool = False) -> Tuple[str, ...]:
    """Cheap, subprocess-minimal drive fingerprint for the 1.5s background
    poll (_poll_drive_changes) - detects a drive being plugged in or
    removed without paying for everything list_drives() computes (full
    labels, sizes, Windows disk-number mapping via PowerShell+wmic, and
    per-drive has_ventoy/has_yumi/prepared filesystem checks), almost all
    of which gets thrown away immediately since the poll only ever
    compares an identity tuple. Once a real change is confirmed, the
    normal full list_drives() scan still runs (see _apply_drive_poll_fp)
    to get the real labels/status for display.

    Windows: GetLogicalDrives()/GetDriveTypeW() are direct kernel32 calls
    via ctypes - no process spawn at all, versus the PowerShell + wmic
    spawns list_drives() needs for full detail. Microseconds instead of
    the several hundred ms (or more, under AV scanning) a process spawn
    costs.

    Linux: a slimmed lsblk call with 4 columns instead of 9, and no df
    call, no per-partition mountpoint resolution, no disk_usage() or
    drive_status() filesystem checks - still one process (lsblk itself
    can't be avoided without a subprocess-free equivalent), but a much
    lighter one.
    """
    if IS_WINDOWS:
        import ctypes
        DRIVE_REMOVABLE = 2
        try:
            mask = ctypes.windll.kernel32.GetLogicalDrives()
        except Exception:
            return ()
        letters = []
        for i in range(26):
            if not (mask & (1 << i)):
                continue
            letter = chr(ord("A") + i)
            if not all_drives:
                try:
                    drive_type = ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\")
                except Exception:
                    continue
                if drive_type != DRIVE_REMOVABLE:
                    continue
            letters.append(letter)
        return tuple(sorted(letters))
    else:
        try:
            out = _check_output(
                ["lsblk", "-J", "-o", "NAME,TYPE,RM,TRAN"],
                text=True, timeout=5,
            )
            data = json.loads(out)
        except Exception:
            return ()
        names = []
        for dev in data.get("blockdevices", []):
            if dev.get("type") != "disk":
                continue
            if _is_pseudo_disk(dev.get("name", "")):
                continue
            rm = str(dev.get("rm", "0")).strip() in ("1", "true")
            tran = (dev.get("tran") or "").strip().lower()
            if not all_drives and not (rm or tran in ("usb", "mmc")):
                continue
            names.append(dev.get("name", ""))
        return tuple(sorted(names))

def _format_drive_fp_id(ident: str) -> str:
    """Turns one poll_drive_identities() entry into a short human-readable
    label for the connect/disconnect toast - a bare letter or device name
    ("E", "sdb") isn't obviously a drive at a glance without the platform's
    usual decoration."""
    return f"{ident}:" if IS_WINDOWS else f"/dev/{ident}"


# Partitions we already tried and failed to automount this run. Prevents
# list_drives() from retrying (and re-spawning udisksctl/mount) for a
# drive that genuinely can't be mounted every time the poll loop notices
# it's still plugged in.
_failed_automount: set = set()

# Filesystem types that are never mountable as a normal data volume - no
# point burning several seconds on a udisksctl/mount attempt that's
# guaranteed to fail. Comes up constantly once "Show all drives" pulls in
# internal disks: swap partitions, LUKS-encrypted containers, and
# LVM/RAID members all show up unmounted with a real fstype, but none of
# them can be mounted directly.
_UNMOUNTABLE_FSTYPES = {"swap", "crypto_luks", "lvm2_member", "linux_raid_member"}

_PSEUDO_DISK_PREFIXES = ("zram", "ram", "nbd")


def _is_pseudo_disk(name: str) -> bool:
    """True for kernel pseudo block devices that are never a real drive:
    zram (compressed RAM swap), ram (brd RAM disks) and nbd (network block
    devices). lsblk reports them as TYPE "disk" with no transport, so they
    would otherwise slip through the "all drives" filter as a virtual disk."""
    n = (name or "").strip()
    return any(n.startswith(p) and n[len(p):].isdigit() for p in _PSEUDO_DISK_PREFIXES)


def _lsblk_size_to_gb(size_str: str) -> float:
    """Convert an lsblk human-readable SIZE value (e.g. '28.7G', '512M',
    '1.8T') to GB. Used for RAW/unformatted partitions and disks, which
    have no mounted filesystem for _disk_usage() to stat, so lsblk's own
    SIZE column is the only size info available."""
    s = (size_str or "").strip().upper()
    if not s:
        return 0.0
    mult = {"K": 1 / 1024**2, "M": 1 / 1024, "G": 1, "T": 1024, "P": 1024**2}
    unit = s[-1]
    try:
        if unit in mult:
            return round(float(s[:-1]) * mult[unit], 1)
        return round(float(s) / 1024**3, 1)  # bare byte count fallback
    except ValueError:
        return 0.0

def _try_automount(part_dev_path: str, part_name: str) -> str:
    """Best-effort mount of an unmounted partition discovered by
    list_drives(), so a freshly-plugged drive shows up even when nothing
    on the system (desktop automounter, udisks session, etc.) has already
    mounted it - e.g. headless boxes, minimal WMs, or the app launched via
    pkexec/sudo, where it doesn't inherit the logged-in user's udisks/GVFS
    session. Mirrors the same two fallback tiers drive_root() uses.
    Returns the mountpoint on success, "" on failure."""
    # 1. udisksctl - preferred, since it lets the desktop automounter
    #    (polkit/udisks) own the mount, with normal user permissions.
    #    Short timeout - a real mount attempt (successful or not) is
    #    normally sub-second; anything hanging past a couple seconds
    #    (e.g. polkit waiting on an auth dialog that will never come in
    #    a --no-user-interaction call) isn't going to succeed anyway, and
    #    this runs synchronously inside every affected list_drives() scan.
    if shutil.which("udisksctl"):
        try:
            r = _run(
                ["udisksctl", "mount", "--block-device", part_dev_path,
                 "--no-user-interaction"],
                capture_output=True, text=True, timeout=3,
            )
            if r.returncode == 0:
                m = re.search(r"at (.+?)\.?$", r.stdout.strip())
                if m:
                    mp = m.group(1).rstrip(".")
                    if os.path.isdir(mp):
                        return mp
        except Exception:
            ignored()
    # 2. Manual mount into a named dir under /mnt - last resort, needs
    #    root (fine, since drive-prep/write paths already assume that).
    tmp_mnt = f"/mnt/yumi-drive-{part_name}"
    try:
        os.makedirs(tmp_mnt, exist_ok=True)
        r = _run(["mount", part_dev_path, tmp_mnt],
                  capture_output=True, timeout=3)
        if r.returncode == 0:
            return tmp_mnt
        try:
            os.rmdir(tmp_mnt)
        except OSError:
            ignored()
    except Exception:
        ignored()
    return ""

_windows_protected_disk_nums_cache: Optional[Set[str]] = None

_BUSY_LETTERS: Set[str] = set()   # letters YUMI itself has in use mid-install (the VHD it fills)


def _windows_virtual_disk_nums() -> Set[str]:
    """Disk numbers of file-backed virtual disks (attached .vhd / .vhdx, bus
    type 15). They are images sitting on another drive, never a USB target -
    and Windows-on-VHD attaches one while it installs, so without this a drive
    refresh mid-install listed the half-filled VHD as a drive. Not cached:
    virtual disks come and go."""
    try:
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance -Namespace root/Microsoft/Windows/Storage "
             "-ClassName MSFT_Disk | Where-Object { $_.BusType -eq 15 } | "
             "ForEach-Object { $_.Number }"],
            text=True, errors="replace", timeout=8,
        )
    except Exception:
        return set()
    return {ln.strip() for ln in (out or "").splitlines() if ln.strip().isdigit()}


def _windows_protected_disk_nums() -> Set[str]:
    """Disk numbers that must never be offered as a target: the Windows
    system drive and whatever drive YUMI itself is running from.

    _append_windows_drive() already filters these out by drive letter for
    the normal lettered scan - but that means their disk_num never makes
    it into list_drives()'s "covered" set (built from the drives that
    scan actually returned), since the protected drive is never in that
    list to begin with. Without this, a protected disk that also happens
    to have a letterless partition (MSR reserved, WinRE recovery, EFI
    system partition - all normal on a GPT/UEFI Windows install) would
    incorrectly slip through the raw-disk scan as an "unformatted"
    target, even though the letter-level protection meant to keep it
    hidden entirely.

    Cached for the life of the process: neither the system drive nor the
    drive this script is running from can change while the process is
    alive (same rationale as _script_device_and_mount()'s caching), so
    there's no reason to spawn a fresh PowerShell process for this on
    every single list_drives() poll tick. Only a successful (non-empty)
    result is cached - if the lookup fails or comes back empty (e.g. a
    transient hiccup on the very first poll), it's retried on the next
    call rather than silently disabling this protection for the rest of
    the run.

    Best-effort: any failure just returns an empty set, same as if
    nothing needed protecting - callers should not let this raise.
    """
    global _windows_protected_disk_nums_cache
    if _windows_protected_disk_nums_cache:
        return _windows_protected_disk_nums_cache

    sys_drive    = os.environ.get("SystemDrive", "C:").rstrip("\\").upper() + ":"
    script_drive = str(BASE_DIR.resolve())[0].upper() + ":"
    wanted = {sys_drive, script_drive}
    protected: Set[str] = set()
    try:
        script = (
            "Get-Partition | Where-Object { $_.DriveLetter } | "
            "Select-Object DriveLetter,DiskNumber | ConvertTo-Json -Compress"
        )
        out = _check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            text=True, errors="replace", timeout=8,
        ).strip()
        if out:
            payload = json.loads(out)
            if isinstance(payload, dict):
                payload = [payload]
            for row in payload:
                letter = str(row.get("DriveLetter") or "").strip().upper()
                if letter and f"{letter}:" in wanted:
                    protected.add(str(row.get("DiskNumber")))
    except Exception:
        ignored()
    if not protected:
        # Fallback for older Windows builds / if the Storage module's
        # Get-Partition isn't available - same wmic-based letter->disk
        # lookup already relied on elsewhere as a fallback path.
        try:
            disk_num_map = _windows_disk_num_map()
            protected = {disk_num_map[k] for k in wanted if k in disk_num_map}
        except Exception:
            ignored()

    if protected:
        _windows_protected_disk_nums_cache = protected
    return protected

# -- Protecting the drive the system is running from ---------------------------
#
# YUMI Py is sometimes run from a live Linux booted *from* a YUMI/Ventoy drive.
# That drive must never be erased or have its boot partition rewritten while the
# system is running from it. Two protections, both shown as "[protected]" in the
# drive list and enforced before and inside every erase/update job:
#   * automatic: the physical disk(s) the running system is built on are worked
#     out from /proc/self/mountinfo + /sys (see _boot_backing_disks);
#   * manual:    a file named YUMIDRV or APPND (or the same with .txt) in the
#     drive's root marks any drive as protected - delete the file to lift it.
#     APPND is also what "Install OS image" writes: it means "this drive has a
#     native Linux system after Ventoy's partitions" (see run_osimage_install).
# Protected drives still work for adding/removing ISOs; only erase-type actions
# (Prepare/Format, Wipe & Format, restore/flash image) are blocked - plus
# updating Ventoy when the system is actually running from the drive.
#   * automatic lock: after a successful Prepare or Update YUMI writes a YUMIDRV file
#     itself (see _write_drive_lock_marker), so a prepared drive can't be erased by
#     mistake. UUIDRV is the same lock written by Universal USB Installer (UUI Py) and
#     is honoured here too. A drive whose only marker is such a lock still shows as an
#     ordinary prepared drive (d["lock_only"]); "[protected]" is kept for the running
#     system and for a drive holding an installed OS image (APPND).
DRIVE_LOCK_MARKERS = ("yumidrv", "yumidrv.txt", "uuidrv", "uuidrv.txt", "appnd", "appnd.txt")
OS_IMAGE_MARKERS   = ("appnd", "appnd.txt")
LOCK_MARKER_NAME   = "YUMIDRV"
LOCK_MARKER_TEXT   = (
    "This file protects this drive from being erased by YUMI.\n"
    "While it is here, Prepare Drive, Wipe & Format and the other whole-drive\n"
    "tools are turned off for this drive. Adding and removing ISOs and updating\n"
    "the bootloader still work.\n"
    "Delete this file if you really want to erase the drive.\n")

_PROC_MOUNTINFO   = "/proc/self/mountinfo"
_SYS_CLASS_BLOCK  = "/sys/class/block"
_SYS_DEV_BLOCK    = "/sys/dev/block"
# Where live systems mount the medium they booted from (casper, live-boot,
# dracut, archiso, ...). Each one found is resolved down to its physical disk.
_LIVE_MEDIUM_MOUNTS = (
    "/cdrom", "/run/live/medium", "/lib/live/mount/medium", "/run/initramfs/live",
    "/run/archiso/bootmnt", "/run/miso/bootmnt", "/live/image", "/mnt/live",
    "/run/media/live", "/media/cdrom",
)
_PROC_CMDLINE     = "/proc/cmdline"
_DEV_DISK         = "/dev/disk"
# Kernel/initramfs options that name the device the system booted from.
_CMDLINE_BOOT_KEYS = ("root", "live-media", "live_media", "img_dev", "from", "bootfrom",
                      "iso_dev", "isodev", "cdroot", "root_dev", "livemedia")
_boot_disks_cache: Optional[frozenset] = None
_boot_report_cache: str = ""


def _unescape_mountinfo(field: str) -> str:
    """/proc mounts escape space, tab, newline and backslash as \\040 etc."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def _read_mountinfo() -> List[dict]:
    mounts: List[dict] = []
    try:
        with open(_PROC_MOUNTINFO, encoding="utf-8", errors="replace") as f:
            for line in f:
                pre, sep, post = line.rstrip("\n").partition(" - ")
                if not sep:
                    continue
                a, b = pre.split(), post.split()
                if len(a) < 5 or len(b) < 2:
                    continue
                mounts.append({
                    "majmin": a[2], "mnt": _unescape_mountinfo(a[4]),
                    "fstype": b[0], "source": _unescape_mountinfo(b[1]),
                    "opts": " ".join(b[2:]),
                })
    except OSError:
        ignored()
    return mounts


def _dev_name_for_majmin(majmin: str) -> str:
    try:
        return os.path.basename(os.path.realpath(f"{_SYS_DEV_BLOCK}/{majmin}"))
    except OSError:
        return ""


def _dev_name_of_path(path: str) -> str:
    """Kernel name of the block device holding the filesystem `path` is on
    (e.g. 'sdb1'); '' if it has no ordinary block device (tmpfs, overlay...)."""
    try:
        st = os.stat(path)
        return _dev_name_for_majmin(f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}")
    except OSError:
        return ""


def _resolve_disks(dev: str, seen: Optional[set] = None) -> set:
    """The physical disk name(s) (e.g. {'sdb'}) a block device ultimately lives
    on: follows device-mapper/RAID members ('slaves'), loop devices to the file
    backing them, and partitions to their parent disk."""
    seen = set() if seen is None else seen
    if not dev or dev in seen:
        return set()
    seen.add(dev)
    base = os.path.join(_SYS_CLASS_BLOCK, dev)
    if not os.path.isdir(base):
        return set()
    out: set = set()
    slaves = os.path.join(base, "slaves")
    if os.path.isdir(slaves):                     # dm-*, md*: what they are stacked on
        for name in os.listdir(slaves):
            out |= _resolve_disks(name, seen)
        if out:
            return out
    backing = os.path.join(base, "loop", "backing_file")
    if os.path.exists(backing):                   # loopN: the disk holding its backing file
        try:
            with open(backing, encoding="utf-8", errors="replace") as f:
                out |= _resolve_disks(_dev_name_of_path(f.read().strip()), seen)
        except OSError:
            ignored()
        return out
    if os.path.exists(os.path.join(base, "partition")):   # sdb1 -> sdb
        return {os.path.basename(os.path.dirname(os.path.realpath(base)))}
    return {dev}                                  # a whole disk


def _ventoy_mapper_disks() -> set:
    """Ventoy boots an ISO through a device-mapper device named "ventoy"
    stacked on the USB disk. If one exists, that disk is the one we booted from
    - no matter where (or whether) the distro mounted the medium."""
    out: set = set()
    try:
        for name in os.listdir(_SYS_CLASS_BLOCK):
            if not name.startswith("dm-"):
                continue
            try:
                with open(os.path.join(_SYS_CLASS_BLOCK, name, "dm", "name"),
                          encoding="utf-8", errors="replace") as f:
                    if f.read().strip().lower().startswith("ventoy"):
                        out |= _resolve_disks(name)
            except OSError:
                continue
    except OSError:
        ignored()
    return out


def _cmdline_boot_disks() -> set:
    """Disks named by the kernel command line: root=/dev/sdb2, live-media=/dev/sdb1,
    root=live:UUID=..., LABEL=..., img_dev=..., etc."""
    out: set = set()
    try:
        with open(_PROC_CMDLINE, encoding="utf-8", errors="replace") as f:
            tokens = f.read().split()
    except OSError:
        return out
    for tok in tokens:
        key, sep, val = tok.partition("=")
        if not sep or key.lower() not in _CMDLINE_BOOT_KEYS:
            continue
        val = re.sub(r"^(live|block|cd|iso):", "", val, flags=re.IGNORECASE)
        dev = ""
        if val.startswith("/dev/"):
            dev = os.path.basename(os.path.realpath(val))
        else:
            kind, _, ident = val.partition("=")
            sub = {"uuid": "by-uuid", "label": "by-label", "partuuid": "by-partuuid",
                   "partlabel": "by-partlabel", "cdlabel": "by-label"}.get(kind.lower())
            if sub and ident:
                link = os.path.join(_DEV_DISK, sub, ident.replace("/", "\\x2f"))
                if os.path.exists(link):
                    dev = os.path.basename(os.path.realpath(link))
        if dev:
            out |= _resolve_disks(dev)
    return out


def _boot_backing_disks() -> frozenset:
    """Physical disks the running Linux system depends on (computed once; it
    can't change while we run): whatever holds /, the live boot medium if there
    is one, and - for an overlay/aufs root - the images and persistence files
    it is assembled from."""
    global _boot_disks_cache
    if _boot_disks_cache is not None:
        return _boot_disks_cache
    disks: set = set()
    if sys.platform.startswith("linux"):
        try:
            mounts = _read_mountinfo()
            mnt_by_path = sorted(mounts, key=lambda m: len(m["mnt"]), reverse=True)

            def _mount_holding(path: str) -> Optional[dict]:
                for m in mnt_by_path:
                    mp = m["mnt"].rstrip("/")
                    if path == m["mnt"] or path.startswith(mp + "/"):
                        return m
                return None

            def _add_mount(m: dict) -> None:
                # The major:minor in mountinfo is exact; the source path is only
                # a fallback (it can be a /dev/mapper/... symlink).
                found = _resolve_disks(_dev_name_for_majmin(m["majmin"]))
                if not found and m["source"].startswith("/dev/"):
                    found = _resolve_disks(os.path.basename(os.path.realpath(m["source"])))
                disks.update(found)

            for m in mounts:
                # The live medium of an ISO boot (e.g. through Ventoy) is an
                # iso9660/udf filesystem wherever the distro chose to mount it.
                if (m["mnt"] == "/" or m["mnt"] in _LIVE_MEDIUM_MOUNTS
                        or m["fstype"] in ("iso9660", "udf")):
                    _add_mount(m)
                if m["mnt"] == "/":
                    # overlay/aufs root: lowerdir=/a:/b, upperdir=..., br:/a=rw:/b=ro
                    for path in re.findall(r"(/[^:,=\s]*)", m["opts"]):
                        other = _mount_holding(path)
                        if other and other["mnt"] != "/":
                            _add_mount(other)
            disks |= _ventoy_mapper_disks()
            disks |= _cmdline_boot_disks()
        except Exception:
            ignored()
    _boot_disks_cache = frozenset(d for d in disks if d)
    return _boot_disks_cache


def _device_is_boot_backing(device: str) -> bool:
    """True if `device` (a /dev/... path of a disk or partition) is on a disk
    the running system depends on."""
    if IS_WINDOWS or not device:
        return False
    name = os.path.basename(os.path.realpath(device)) if device.startswith("/dev/") else device
    return bool(_resolve_disks(name) & _boot_backing_disks())


def _drive_lock_marker_name(root: str) -> Optional[str]:
    """Name of the protection file in `root` (the drive's main partition), or None. If the
    drive has an OS-image marker (APPND) as well as a plain lock, APPND wins: the drive is
    still described as holding an OS image."""
    found: Optional[str] = None
    try:
        with os.scandir(root) as it:
            for e in it:
                low = e.name.lower()
                if low in DRIVE_LOCK_MARKERS:
                    if low in OS_IMAGE_MARKERS:
                        return e.name
                    found = found or e.name
    except OSError as exc:
        # Unrecognized filesystem / RAW / transitioning / not-ready USB volumes
        # (WinError 1005, 21, 31, 1117) are normal states during formatting or
        # drive cleanup and should not spam errors.log.
        if getattr(exc, "winerror", None) not in (21, 31, 1005, 1117):
            ignored()
    return found


def _has_drive_lock_marker(root: str) -> bool:
    return _drive_lock_marker_name(root) is not None


def _write_drive_lock_marker(root, log) -> None:
    """After a successful Prepare / Update: write the YUMIDRV file that protects the drive
    from being erased, unless a marker of any kind is already there. Never fails the job -
    an unwritable drive only gets a warning, because the Prepare / Update itself worked."""
    try:
        found = _drive_lock_marker_name(str(root))
        if found:
            return
        path = os.path.join(str(root), LOCK_MARKER_NAME)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(LOCK_MARKER_TEXT)
        log(f"Added a {LOCK_MARKER_NAME} file to the drive. It protects the drive from being "
            "erased by Prepare Drive or Wipe & Format - delete it if you ever want to erase "
            "the drive.", "success")
    except OSError as e:
        log(f"Couldn't add the {LOCK_MARKER_NAME} protection file ({e}). The drive works, "
            "but it isn't locked against erasing.", "warn")


def _lock_marker_shell(mount_expr: str) -> str:
    """sh that writes the YUMIDRV file into `mount_expr` unless a marker is already there.
    Never fails the script: an unwritable drive only prints a warning."""
    text = LOCK_MARKER_TEXT.rstrip("\n").replace("'", "'\\''")
    return (
        f'    if ls -1 "{mount_expr}" 2>/dev/null | tr \'A-Z\' \'a-z\' | '
        f"grep -qxE '(yumidrv|uuidrv|appnd)(\\.txt)?'; then\n"
        f'        echo "Drive already has a protection file - leaving it as it is."\n'
        f"    elif printf '%s\\n' '{text}' > \"{mount_expr}/{LOCK_MARKER_NAME}\" 2>/dev/null; then\n"
        f'        echo "Added a {LOCK_MARKER_NAME} file to the drive. It protects the drive from '
        f'being erased by Prepare Drive or Wipe & Format - delete it if you ever want to erase the drive."\n'
        f'    else\n'
        f'        echo "WARNING: Could not add the {LOCK_MARKER_NAME} protection file - the drive '
        f'works, but it is not locked against erasing."\n'
        f'    fi\n')


def _plain_lock(d: Optional[dict]) -> bool:
    """True for a prepared drive whose only protection is the YUMIDRV / UUIDRV lock file
    written after Prepare / Update. It is an ordinary prepared drive that just can't be
    erased - it is not shown as "[protected]" (that is for the running system and for a
    drive holding an installed OS image)."""
    return bool(d and d.get("protected") == "marker" and d.get("lock_only")
                and d.get("prepared"))


# -- Wording for the status chip, Wipe & Format, the job timer and phases -------
# Plain functions so the words can be checked without a window (see tests/).

def _status_chip_words(d: Optional[dict], busy: bool = False) -> Tuple[str, str, str, str]:
    """(text, fg, bg, tooltip) for the chip beside "USB / Target Drive". fg/bg are
    theme keys in C. Empty text hides the chip."""
    if busy:
        return ("Working\u2026", "accent", "panel2",
                "A task is running. The drive list is locked until it finishes.")
    if not d or "error" in d:
        return ("", "muted", "panel", "")
    prot = d.get("protected")
    if prot == "running":
        return ("Protected", "warn", "panel2",
                "The system is running from this drive, so YUMI won't erase it or "
                "change its boot partition.")
    if prot and not _plain_lock(d):
        if prot == "marker" and not d.get("lock_only"):
            return ("Protected", "warn", "panel2",
                    "This drive holds an installed OS image (APPND file), so it can't be erased.")
        return ("Protected", "warn", "panel2", _PROTECTION_TEXT.get(prot, ""))
    if d.get("prepared"):
        tip = "This drive is set up for YUMI."
        if _plain_lock(d):
            name = d.get('protected_by') or 'YUMIDRV'
            tip += (f" It is locked against erasing by the {name} file in its main partition: "
                    "Prepare (fresh), Wipe & Format, Write image and Copy onto it are turned off. "
                    f"Adding and removing ISOs and updates still work. Delete the {name} file "
                    "to unlock it.")
        return ("Prepared", "success", "panel2", tip)
    return ("Not set up", "muted", "panel2",
            "This drive isn't set up for YUMI yet. Nothing changes until you confirm in "
            "the Prepare window.")


def _clone_dest_blocked_reason(d: Optional[dict]) -> str:
    """Why drive d can't be chosen as the destination of "Copy this drive to
    another drive" (which erases it), or "" if it can. Same rules as Wipe &
    Format: the running system's drive and drives with a YUMIDRV / UUIDRV /
    APPND file are never overwritten."""
    if not d or "error" in d:
        return ""
    prot = d.get("protected")
    if prot == "running":
        return "The system is running from this drive, so YUMI won't copy anything onto it."
    if prot == "marker":
        name = d.get("protected_by") or "YUMIDRV"
        if not d.get("lock_only"):
            return (f"This drive holds an installed OS image ({name} file), so it can't be "
                    f"overwritten. Delete the {name} file to allow it.")
        return (f"This drive is locked against erasing by the {name} file in its main "
                f"partition. Delete the {name} file to copy onto it.")
    if prot:
        return _PROTECTION_TEXT.get(prot, "This drive is protected.")
    return ""


def _wipe_disabled_reason(d: Optional[dict], busy: bool = False) -> str:
    """Why Wipe & Format is turned off for drive d, or "" when it's available."""
    if busy:
        return "Wipe & Format is turned off while another task is running."
    if not d or "error" in d:
        return ""
    prot = d.get("protected")
    if prot == "running":
        return ("Wipe & Format is turned off because the system is running from this drive.")
    if prot == "marker":
        name = d.get("protected_by") or "YUMIDRV"
        if not d.get("lock_only"):
            return ("Wipe & Format is turned off because this drive holds an installed OS "
                    f"image ({name} file). Delete the {name} file to turn it back on.")
        return (f"Wipe & Format is turned off because this drive has a {name} file in its "
                f"main partition. Delete the {name} file to turn it back on.")
    if prot:
        return "Wipe & Format is turned off: " + _PROTECTION_TEXT.get(prot, "this drive is protected.")
    return ""


# Items an OS or file system creates by itself in a drive's top folder. A drive
# holding only these is empty as far as its owner is concerned.
SYSTEM_ROOT_ITEMS = frozenset({
    "system volume information", "$recycle.bin", "recycler", "recycled",
    "lost+found", ".trashes", ".fseventsd", ".spotlight-v100", ".temporaryitems",
    ".documentrevisions-v100", ".ds_store", "._.ds_store", "desktop.ini",
    "thumbs.db", ".metadata_never_index", ".apdisk",
})


def root_has_user_files(path) -> Optional[bool]:
    """Whether a mounted drive's top folder holds anything besides what Windows,
    macOS or Linux put there by themselves (System Volume Information,
    $RECYCLE.BIN, lost+found, .Trashes, .Trash-1000, ...). None if it can't be
    read. A freshly formatted drive is False however much space its file system
    reports as used (NTFS's file table and journal are often 100-300 MB, ext4's
    journal 128 MB or more)."""
    if not path:
        return None
    try:
        with os.scandir(str(path)) as it:
            for e in it:
                n = e.name.lower()
                if n in SYSTEM_ROOT_ITEMS or n.startswith((".trash-", "._")):
                    continue
                return True
        return False
    except (OSError, ValueError, TypeError):
        return None


def drive_holds_files(d: dict) -> bool:
    """For the 'it may not be the drive you want' caution: the drive's top folder
    holds files of its own. Only when it can't be read (not mounted) does used
    space decide, and then only 0.5 GB or more counts."""
    has = root_has_user_files(d.get("path")) if not d.get("unformatted") else None
    if has is not None:
        return has
    return float(d.get("used_gb") or 0) >= 0.5


def _start_card_words(d: Optional[dict], findings: Optional[List[dict]] = None,
                      roots: Optional[List[str]] = None) -> dict:
    """What the Create tab's start card says for drive d (None = no drive chosen).

    The tone is an open door, not a push: a drive that isn't set up may be somebody's
    storage or backup drive, so the card says what setting it up does, says plainly
    that choosing another drive is fine, and never calls setup "needed". Returns
    {"title", "body", "notice", "step" (1 = choose a drive, 2 = prepare),
     "can_prepare", "cautious" (drive holds files / a system / other partitions, or
     isn't removable USB - the Prepare button is then outlined, not filled)}."""
    out = {"title": "", "body": "", "notice": "", "step": 1,
           "can_prepare": False, "cautious": False}
    if not d or "error" in d:
        out["title"] = "Choose a USB drive to get started"
        out["body"] = ("Plug in a USB drive, then choose it from the USB / Target Drive list "
                       "on the left.")
        return out
    prot = d.get("protected")
    if prot:
        out["title"] = "This drive is protected"
        out["body"] = (_PROTECTION_TEXT.get(prot, "YUMI won't erase this drive.") +
                       " Choose a different USB drive from the list on the left.")
        return out
    out["step"] = 2
    out["can_prepare"] = True
    out["title"] = "This drive isn't currently set up for YUMI"
    erase = (f"Preparing erases {disk_erase_words(d, roots)}. Nothing changes until you "
             "confirm.")
    systems = [f for f in (findings or []) if f.get("system")]
    if systems:
        names = systems_short_names(systems)
        out["cautious"] = True
        out["body"] = (f"\u26a0  This drive appears to have {names}. If this is a computer's "
                       "internal or backup drive, choose another drive from the list.")
        out["notice"] = (f"Preparing erases that system and {disk_erase_words(d, roots)}. "
                         "Nothing changes until you confirm.")
        return out
    used = float(d.get("used_gb") or 0)
    has_files = drive_holds_files(d)
    others = [f for f in (findings or []) if f.get("kind") == "other_parts"]
    why = []
    if has_files:
        why.append(f"already holds {used:.1f} GB of files" if used >= 0.1
                   else "already holds files")
    if others:
        why.append(f"has {others[0]['text']}")
    if not d.get("removable"):
        why.append("might not be a removable USB drive")
    if why:
        out["cautious"] = True
        out["body"] = (f"This drive {' and '.join(why)}, so make sure it's the one you want.")
        out["notice"] = erase + (" Copy anything you want to keep first." if has_files else "")
    else:
        out["body"] = ("Follow the steps below to set it up. If this isn't the drive you want "
                       "to use, choose another one from the list on the left.")
        out["notice"] = erase
    return out


def _fmt_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s_ = divmod(rem, 60)
    return f"{h}:{m:02d}:{s_:02d}" if h else f"{m}:{s_:02d}"


# Log text -> plain-words phase shown beside the timer. First match wins; a line that
# matches nothing leaves the current phase as it is.
_JOB_PHASES: List[Tuple["re.Pattern", str]] = [(re.compile(p, re.I), w) for p, w in [
    (r"checking|verif|fingerprint|identity", "Checking the drive"),
    (r"ventoy2disk|bootloader|installing ventoy|ventoy.*install", "Installing the bootloader"),
    (r"diskpart|partition", "Partitioning"),
    (r"format|mkfs|mkexfatfs|mkntfs", "Formatting"),
    (r"theme", "Copying the boot menu theme"),
    (r"yumidrv|protection file", "Locking the drive"),
    (r"label", "Setting the drive name"),
    (r"copying|writing|wrote|\bMB\b", "Copying"),
    (r"extract", "Extracting"),
    (r"download", "Downloading"),
]]


def _job_phase_for(text: str) -> str:
    for pat, words in _JOB_PHASES:
        if pat.search(text or ""):
            return words
    return ""


def _eject_drive(d: dict) -> Tuple[bool, str]:
    """Safely remove drive d. Returns (ok, message for the log). Never raises."""
    path = str(d.get("path") or "")
    try:
        if IS_WINDOWS:
            letter = (path or str(d.get("device") or ""))[:2]
            if len(letter) != 2 or letter[1] != ":":
                return False, "Couldn't tell which drive letter to eject."
            # Like "Safely Remove Hardware": eject the USB device itself, which
            # also works for drives Windows shows as "Local Disk" and says why
            # when something blocks it. Explorer's Eject verb below is the
            # fallback when that doesn't apply.
            leave_drive(letter)
            disk = str(d.get("disk_num") or "") or _windows_letter_storage_info(letter)[0]
            if disk:
                res = eject_letter(letter, disk, _run)
                if res is not None:
                    return res
            ps = ("(New-Object -ComObject Shell.Application).Namespace(17)"
                  f".ParseName('{letter}').InvokeVerb('Eject')")
            _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                 capture_output=True, text=True, timeout=30)
            for _ in range(20):
                if not os.path.exists(letter + "\\"):
                    return True, f"{letter} was ejected - it's safe to unplug the drive."
                time.sleep(0.5)
            return False, (f"Windows didn't eject {letter} (a file on it may still be open). "
                           "Close any windows using the drive and try again.")
        dev = str(d.get("device") or "")
        if not dev.startswith("/dev/"):
            return False, "Couldn't tell which device to eject."
        if not shutil.which("udisksctl"):
            return False, "Eject needs udisksctl (udisks2). Unmount the drive from your file manager instead."
        out = _check_output(["lsblk", "-nrpo", "NAME,MOUNTPOINT", dev], text=True,
                            timeout=10, stderr=subprocess.DEVNULL)
        for ln in out.splitlines():
            parts = ln.split(None, 1)
            if len(parts) == 2 and parts[1].startswith("/"):
                r = _run(["udisksctl", "unmount", "-b", parts[0]],
                         capture_output=True, text=True, timeout=60)
                if r.returncode != 0:
                    return False, (f"Couldn't unmount {parts[0]}: {(r.stderr or r.stdout).strip()} "
                                   "Close any windows using the drive and try again.")
        r = _run(["udisksctl", "power-off", "-b", dev], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return True, f"{dev} was unmounted - it's safe to unplug the drive."
        return True, f"{dev} was ejected - it's safe to unplug the drive."
    except Exception as e:
        return False, f"Eject failed: {e}"


def _annotate_protection(drives: List[dict]) -> None:
    """Sets d["protected"] to "running" (the system is running from this disk)
    or "marker" (a YUMIDRV file is in its root) on the drives that qualify."""
    boot = _boot_backing_disks() if not IS_WINDOWS else frozenset()
    for d in drives:
        if "error" in d or d.get("protected"):
            continue
        try:
            dev = d.get("device") or ""
            if boot and dev.startswith("/dev/") and _resolve_disks(os.path.basename(dev)) & boot:
                d["protected"] = "running"
            elif d.get("path"):
                name = _drive_lock_marker_name(d["path"])
                if name:
                    d["protected"] = "marker"
                    d["protected_by"] = name
                    d["lock_only"] = name.lower() not in OS_IMAGE_MARKERS
        except Exception:
            continue


def _windows_letter_storage_desc(dev_id: str) -> Optional[dict]:
    """The disk behind one drive letter ("E:"), asked of the volume directly via
    IOCTL_STORAGE_GET_DEVICE_NUMBER / IOCTL_STORAGE_QUERY_PROPERTY: no PowerShell
    or wmic (which can stall while a RAW disk is attached), no admin rights.

    Returns {"disk": "3" or "", "usb": True/False/None, "vendor", "product",
    "serial"} or None if the volume can't be opened. Letters that aren't on
    a disk (CD/DVD drives report DeviceNumber 0 too) get disk "" so they can
    never be mistaken for Disk 0."""
    if not IS_WINDOWS:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.DeviceIoControl.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        invalid = wintypes.HANDLE(-1).value

        class _SDN(ctypes.Structure):
            _fields_ = [("DeviceType", wintypes.DWORD),
                        ("DeviceNumber", wintypes.DWORD),
                        ("PartitionNumber", wintypes.DWORD)]

        # Access 0 = query metadata only; share read|write so we never
        # contend with whoever has the volume open.
        h = k32.CreateFileW(f"\\\\.\\{dev_id[0]}:", 0, 3, None, 3, 0, None)
        if h is None or h == invalid:
            return None
        try:
            out = {"disk": "", "usb": None, "vendor": "", "product": "", "serial": ""}
            sdn = _SDN()
            ret = wintypes.DWORD(0)
            ok = k32.DeviceIoControl(h, 0x002D1080, None, 0,
                                     ctypes.byref(sdn), ctypes.sizeof(sdn),
                                     ctypes.byref(ret), None)
            if ok and sdn.DeviceType == 7:          # FILE_DEVICE_DISK
                out["disk"] = str(sdn.DeviceNumber)
            # STORAGE_PROPERTY_QUERY {StorageDeviceProperty, PropertyStandardQuery}
            # -> STORAGE_DEVICE_DESCRIPTOR: VendorIdOffset @12, ProductIdOffset
            # @16, SerialNumberOffset @24, BusType @28 (BusTypeUsb = 7).
            query = (ctypes.c_ubyte * 12)()
            desc = (ctypes.c_ubyte * 1024)()
            ret = wintypes.DWORD(0)
            if k32.DeviceIoControl(h, 0x002D1400, ctypes.byref(query), 12,
                                   ctypes.byref(desc), 1024,
                                   ctypes.byref(ret), None) and ret.value >= 32:
                raw = bytes(desc[:ret.value])

                def _str_at(off_pos):
                    off = int.from_bytes(raw[off_pos:off_pos + 4], "little")
                    if not off or off >= len(raw):
                        return ""
                    end = raw.find(b"\0", off)
                    end = len(raw) if end < 0 else end
                    return raw[off:end].decode("ascii", "replace").strip()

                out["usb"] = int.from_bytes(raw[28:32], "little") == 7
                out["vendor"] = _str_at(12)
                out["product"] = _str_at(16)
                out["serial"] = _str_at(24)
            return out
        finally:
            k32.CloseHandle(h)
    except Exception:
        return None

def _windows_letter_storage_info(dev_id: str) -> Tuple[str, Optional[bool]]:
    """(disk number, is-USB) for one drive letter; ("", None) when unknown."""
    d = _windows_letter_storage_desc(dev_id)
    if not d:
        return "", None
    return d["disk"], d["usb"]

def _windows_letter_disk_num_ioctl(dev_id: str) -> str:
    """Physical disk number for one drive letter ("E:") via IOCTL, or ""."""
    return _windows_letter_storage_info(dev_id)[0]

def _windows_readable_letter_disk_nums() -> Tuple[Set[str], bool]:
    """(disk numbers with a readable lettered volume, complete) - per letter by
    IOCTL, independent of the PowerShell/wmic scans. The raw-disk scan skips
    these disks. complete is False if a readable removable letter couldn't be
    placed. A lettered RAW volume is left out, so its disk still shows as
    unformatted."""
    covered: Set[str] = set()
    complete = True
    if not IS_WINDOWS:
        return covered, complete
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.LPWSTR, wintypes.DWORD]
        k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        # Don't let Windows pop "insert a disk" / "format this disk" boxes.
        old_mode = wintypes.DWORD(0)
        try:
            k32.SetThreadErrorMode(0x0001 | 0x8000, ctypes.byref(old_mode))
            restore = True
        except Exception:
            restore = False
        try:
            mask = k32.GetLogicalDrives()
            for i in range(26):
                if not (mask >> i) & 1:
                    continue
                letter = f"{chr(65 + i)}:"
                if k32.GetDriveTypeW(letter + "\\") not in (2, 3):  # removable / fixed
                    continue
                fs_buf = ctypes.create_unicode_buffer(64)
                if not k32.GetVolumeInformationW(letter + "\\", None, 0, None,
                                                 None, None, fs_buf, 64):
                    continue                     # RAW / unreadable - not "covered"
                num = _windows_letter_disk_num_ioctl(letter)
                if num:
                    covered.add(num)
                elif k32.GetDriveTypeW(letter + "\\") == 2:
                    # An unplaced removable letter could make the raw scan list
                    # its stick twice. (Unmapped fixed letters - spanned/dynamic
                    # volumes - aren't USB, so the raw scan skips them anyway.)
                    complete = False
        finally:
            if restore:
                try:
                    k32.SetThreadErrorMode(old_mode.value, None)
                except Exception:
                    ignored()
    except Exception:
        return set(), False
    return covered, complete

def _list_drives_windows_resolve_unmapped(drives: List[dict]) -> None:
    """Fill in a missing disk_num on lettered drives (in place) using the
    IOCTL lookup above. The PowerShell/wmic letter->disk maps can come back
    empty or time out - notably while a disk with no readable filesystem is
    attached - and without a disk_num a lettered drive can't be recognised
    as already covered by the raw-disk scan."""
    for d in drives:
        if d.get("disk_num"):
            continue
        dev = (d.get("device") or d.get("path") or "").strip()
        if len(dev) >= 2 and dev[1] == ":":
            num = _windows_letter_disk_num_ioctl(dev)
            if num:
                d["disk_num"] = num

# ── Disks holding Windows (ported from UUI Py's drives.py) ──────────────────
# A disk holding Windows is left out of the drive list (Windows host:
# _windows_hidden_disks; Linux: _linux_disk_has_windows) - it is almost always a
# computer's own disk. A file named ALLOWERASE (any letter case, ".txt" too) in the
# top folder of any volume on that disk lists it again, for reusing a Windows To Go
# stick or an old Windows disk on purpose. Erasing it still means typing ERASE (the
# installed Windows is a strong finding, see detect_drive_systems). It never
# applies to the disk the running system is on.
_WINDOWS_SYSTEM_FILES = {"ntoskrnl.exe", "winload.exe", "winload.efi", "config"}


def _child_ci(parent: str, name: str) -> Optional[str]:
    """Path of the entry called `name` inside `parent`, ignoring case (NTFS
    is case-insensitive, but a Linux mount of it may not behave that way)."""
    direct = os.path.join(parent, name)
    if os.path.exists(direct):
        return direct
    try:
        with os.scandir(parent) as it:
            for e in it:
                if e.name.lower() == name.lower():
                    return e.path
    except OSError:
        ignored()
    return None


def has_windows_system(root) -> bool:
    """True if the mounted filesystem at `root` contains a Windows system
    (Windows\\System32 holding ntoskrnl.exe, winload.* or the config
    folder). If Windows\\System32 exists but can't be read, that counts as
    Windows: for a safety check, "can't tell" should hide the drive."""
    try:
        win = _child_ci(str(root), "Windows")
        if not win or not os.path.isdir(win):
            return False
        sys32 = _child_ci(win, "System32")
        if not sys32 or not os.path.isdir(sys32):
            return False
    except OSError:
        return False
    try:
        with os.scandir(sys32) as it:
            return any(e.name.lower() in _WINDOWS_SYSTEM_FILES for e in it)
    except OSError:
        return True


ALLOW_ERASE_MARKERS = ("allowerase", "allowerase.txt")


def has_allow_erase_marker(root) -> bool:
    """True if the top folder of the mounted volume at `root` has an ALLOWERASE file."""
    if not root:
        return False
    try:
        with os.scandir(str(root)) as it:
            return any(e.name.lower() in ALLOW_ERASE_MARKERS and e.is_file() for e in it)
    except OSError:
        return False


_WINDOWS_PROBE_FSTYPES = ("ntfs", "ntfs3", "ntfs-3g", "fuseblk")
_windows_probe_cache: Dict[Tuple[str, str, str], bool] = {}


def _probe_partition(part_path: str, part_name: str, mnt: str, check) -> Optional[bool]:
    """check(root) on this partition's files: uses its existing mount if it has
    one, otherwise mounts it read-only just long enough to look (root: mount;
    otherwise udisksctl, never asking for a password). None = couldn't tell."""
    if mnt:
        return check(Path(mnt))
    if os.geteuid() == 0:
        tmp_mnt = f"/mnt/yumi-winprobe-{part_name}"
        mounted = False
        try:
            os.makedirs(tmp_mnt, exist_ok=True)
            r = _run(["mount", "-o", "ro,noexec,nosuid,nodev", part_path, tmp_mnt],
                     capture_output=True, timeout=8)
            if r.returncode != 0:
                return None
            mounted = True
            return check(Path(tmp_mnt))
        except Exception:
            return None
        finally:
            if mounted:
                try:
                    _run(["umount", tmp_mnt], capture_output=True, timeout=8)
                except Exception:
                    ignored()
            try:
                os.rmdir(tmp_mnt)
            except OSError:
                ignored()
    if shutil.which("udisksctl"):
        mounted = False
        try:
            r = _run(["udisksctl", "mount", "--block-device", part_path,
                      "--options", "ro,noexec,nosuid,nodev", "--no-user-interaction"],
                     capture_output=True, text=True, timeout=8)
            if r.returncode != 0:
                return None
            mounted = True
            m = re.search(r"at (.+?)\.?$", r.stdout.strip())
            if not m or not os.path.isdir(m.group(1).rstrip(".")):
                return None
            return check(Path(m.group(1).rstrip(".")))
        except Exception:
            return None
        finally:
            if mounted:
                try:
                    _run(["udisksctl", "unmount", "--block-device", part_path,
                          "--no-user-interaction"], capture_output=True, timeout=8)
                except Exception:
                    ignored()
    return None


def _probe_partition_for_windows(part_path: str, part_name: str, mnt: str) -> Optional[bool]:
    """Does this NTFS partition hold a Windows system? None = couldn't tell."""
    return _probe_partition(part_path, part_name, mnt, has_windows_system)

def _linux_disk_has_windows(dev: dict, removable: bool) -> bool:
    """True if any NTFS partition of this lsblk disk entry holds a Windows
    system, in which case the whole disk is hidden. An NTFS partition that
    can't be inspected also hides the disk when it is a fixed (non-removable)
    one; an uninspectable removable stick stays listed, since NTFS data
    sticks are common and ordinary."""
    unverified = False
    for p in dev.get("children") or []:
        if (p.get("fstype") or "").strip().lower() not in _WINDOWS_PROBE_FSTYPES:
            continue
        part_path = f"/dev/{p['name']}"
        key = (part_path, (p.get("uuid") or ""), (p.get("size") or ""))
        res = _windows_probe_cache.get(key)
        if res is None:
            mnt = (p.get("mountpoint") or "").strip() or _mountpoint_for_device(part_path)
            res = _probe_partition_for_windows(part_path, p["name"], mnt)
            if res is not None:
                _windows_probe_cache[key] = res
        if res:
            return True
        if res is None:
            unverified = True
    return unverified and not removable


def _linux_disk_allows_erase(dev: dict) -> bool:
    """An ALLOWERASE file in the top folder of a mounted partition of this lsblk
    disk entry lists it even though it holds an installed system. Never for a disk
    the running system is on."""
    if _linux_disk_is_running(dev):
        return False
    try:
        boot = _boot_backing_disks()
        if not boot or _resolve_disks(dev.get("name", "")) & boot:
            return False             # unknown or the running system's disk: never
    except Exception:
        return False
    for p in dev.get("children") or []:
        mnt = (p.get("mountpoint") or "").strip() or _mountpoint_for_device(f"/dev/{p['name']}")
        if mnt and has_allow_erase_marker(mnt):
            return True
    return False


# Fail safe: this runs on every refresh, and while DISM or a big copy keeps the
# disks busy a lookup can time out or a folder read can hiccup. Before, that
# listed the Windows disk (its EFI partition as a "raw" disk, or the Windows
# volume itself when its disk number was missing). Now a volume once seen
# holding Windows stays hidden for the session while the same volume (letter +
# label + size) is attached, it is hidden by letter as well as by disk number,
# the raw-disk scan is skipped when a Windows volume's disk can't be told, and
# if the check fails outright the last answer is reused.
_WIN_SEEN: dict = {}                       # volume identity -> disk number ("" unknown)
_LAST_WIN_HIDDEN: Tuple[Set[str], Set[str]] = (set(), set())


def _win_vol_key(d: dict) -> tuple:
    return (str(d.get("device") or d.get("path") or "").rstrip("\\").upper(),
            (d.get("label") or "").strip(), d.get("total_gb") or 0)


def _windows_hidden(drives: List[dict]) -> Tuple[Set[str], Set[str], bool]:
    """Windows host: (letters, disk numbers, unsure) to leave out of the list -
    the disk the running Windows is on, and every disk with a lettered volume
    holding Windows, unless one of its volumes has an ALLOWERASE file (never the
    system disk). `unsure`: a Windows volume's disk number is unknown, so the
    caller skips the raw-disk scan this time."""
    sys_letter = os.environ.get("SystemDrive", "C:").rstrip("\\").upper()[:2]
    sys_disk, _ = _windows_letter_storage_info(sys_letter)
    hidden: Set[str] = {sys_disk} if sys_disk else set()
    letter_num: Dict[str, str] = {}
    allowed: Set[str] = set()
    unsure = False
    for d in drives:
        root = d.get("path") or ""
        if not root:
            continue
        key = _win_vol_key(d)
        letter = key[0]
        num = d.get("disk_num") or ""
        if key in _WIN_SEEN or has_windows_system(Path(root)):
            num = num or _WIN_SEEN.get(key, "") or _windows_letter_storage_info(letter)[0]
            _WIN_SEEN[key] = num
            letter_num[letter] = num
            if num:
                hidden.add(num)
            else:
                unsure = True
        if num and has_allow_erase_marker(root):
            allowed.add(num)
    if sys_disk:                  # can't tell which disk is the system's: no exceptions
        hidden = {n for n in hidden if n == sys_disk or n not in allowed}
    letters = {l for l, n in letter_num.items() if not n or n in hidden}
    return letters, hidden, unsure


def _windows_hidden_disks(drives: List[dict]) -> Set[str]:
    return _windows_hidden(drives)[1]


# ── Linux: disks left out of the drive list ─────────────────────────────────
# A drive list for making USB boot drives has no business offering a computer's
# own disks, and working out "the disk we booted from" can go wrong (a second
# Linux on another disk, a stale root= on the kernel command line). So, on
# Linux, a disk is left out when
#   * the running system is on it - something on it is mounted at /, /boot,
#     /boot/efi, /home, /usr, /var or as swap, or it is the boot disk found by
#     _boot_backing_disks; or
#   * it holds an installed operating system: Windows (see _linux_disk_has_windows),
#     Linux (an os-release file on one of its partitions, or a swap partition) or
#     macOS (an APFS / HFS+ partition). On a fixed disk, a Linux file system,
#     LVM or LUKS partition that can't be looked into counts too.
# An ALLOWERASE file in the top folder of any of its volumes lists an OS disk
# again; never one the running system is on. YUMI / UUI (Ventoy) drives are
# always listed - including the one PendriveLinux OS was booted from, which then
# shows as protected: ISOs can be added to it, it can't be erased.
_RUNNING_MOUNTS = ("/", "/boot", "/boot/efi", "/efi", "/home", "/usr", "/var", "[SWAP]")
_LINUX_PROBE_FSTYPES = ("ext2", "ext3", "ext4", "btrfs", "xfs", "f2fs", "jfs", "reiserfs")
_MACOS_FSTYPES = ("apfs", "hfsplus", "hfs")
_linux_probe_cache: dict = {}


def has_linux_system(root) -> bool:
    """True if the folder `root` (a mounted partition) is an installed Linux
    system's root: it has etc/os-release or usr/lib/os-release (also inside a
    btrfs '@' root subvolume)."""
    base = Path(str(root))
    for rel in ("etc/os-release", "usr/lib/os-release",
                "@/etc/os-release", "@/usr/lib/os-release", "@rootfs/etc/os-release"):
        try:
            if (base / rel).exists():
                return True
        except OSError:
            ignored()
    return False


def _is_ventoy_layout(dev: dict) -> bool:
    """A Ventoy disk - a YUMI / UUI drive: it has Ventoy's VTOYEFI partition."""
    return any((p.get("label") or "").strip().upper() == "VTOYEFI"
               for p in dev.get("children") or [])


def _linux_disk_is_running(dev: dict) -> bool:
    """The running system is on this lsblk disk entry."""
    for p in dev.get("children") or []:
        if (p.get("mountpoint") or "").strip() in _RUNNING_MOUNTS:
            return True
    try:
        return _device_is_boot_backing(f"/dev/{dev.get('name', '')}")
    except Exception:
        return False


def _linux_disk_os(dev: dict, removable: bool) -> str:
    """'Windows', 'Linux', 'macOS' or '' - the installed system on this lsblk disk
    entry, as far as can be told without asking for a password."""
    if _linux_disk_has_windows(dev, removable):
        return "Windows"
    unverified = False
    for p in dev.get("children") or []:
        fs = (p.get("fstype") or "").strip().lower()
        if fs in _MACOS_FSTYPES:
            return "macOS"
        if fs == "swap":
            return "Linux"
        if fs in ("lvm2_member", "crypto_luks"):
            unverified = True             # can't look inside without unlocking it
            continue
        if fs not in _LINUX_PROBE_FSTYPES:
            continue
        part_path = f"/dev/{p['name']}"
        key = (part_path, (p.get("uuid") or ""), (p.get("size") or ""))
        res = _linux_probe_cache.get(key)
        if res is None:
            mnt = (p.get("mountpoint") or "").strip() or _mountpoint_for_device(part_path)
            res = _probe_partition(part_path, p["name"], mnt, has_linux_system)
            if res is not None:
                _linux_probe_cache[key] = res
        if res:
            return "Linux"
        if res is None:
            unverified = True
    return "Linux" if (unverified and not removable) else ""


def _linux_disk_hidden(dev: dict, removable: bool) -> str:
    """Why this lsblk disk entry is left out of the list ('running', 'Windows',
    'Linux', 'macOS'), or '' to list it."""
    ventoy = _is_ventoy_layout(dev)
    if _linux_disk_is_running(dev):
        return "" if ventoy else "running"
    if ventoy:
        return ""
    os_name = _linux_disk_os(dev, removable)
    if os_name and not _linux_disk_allows_erase(dev):
        return os_name
    return ""


def list_drives(all_drives: bool = False) -> List[dict]:
    drives: List[dict] = []
    if IS_WINDOWS:
        for fn in (_list_drives_windows_ps,
                   _list_drives_windows_wmic,
                   _list_drives_windows_letters):
            try:
                drives = fn(all_drives)
            except Exception:
                drives = []
            if drives:
                break
        if drives:
            try:
                _list_drives_windows_resolve_unmapped(drives)
            except Exception:
                ignored()
        # Attached VHDs (Windows-on-VHD attaches one while it installs) are
        # never targets.
        virt_disks = _windows_virtual_disk_nums()
        if drives and (virt_disks or _BUSY_LETTERS):
            drives = [
                d for d in drives
                if (d.get("device") or "").rstrip("\\").upper() not in _BUSY_LETTERS
                and (d.get("disk_num") or "") not in virt_disks
            ]
        drives = _dedupe_by_disk(drives) if drives else []
        # Leave out disks holding Windows (the running system's disk included),
        # unless ALLOWERASE says otherwise - see _windows_hidden_disks.
        global _LAST_WIN_HIDDEN
        win_hidden: Set[str] = set()
        win_letters: Set[str] = set()
        win_unsure = False
        try:
            win_letters, win_hidden, win_unsure = _windows_hidden(drives)
            _LAST_WIN_HIDDEN = (set(win_letters), set(win_hidden))
        except Exception:
            # Never fail open: reuse the last answer, and keep raw disks out.
            win_letters, win_hidden = (set(x) for x in _LAST_WIN_HIDDEN)
            win_unsure = True
        drives = [d for d in drives
                  if (d.get("disk_num") or "") not in win_hidden
                  and _win_vol_key(d)[0] not in win_letters]
        # Disks with no accessible lettered volume never show up via the
        # letter-keyed methods above - this covers both truly blank
        # (no partition table) disks and disks that already have a
        # partition table but whose only partition(s) are RAW/unformatted
        # (so Windows never assigned them a letter). Merged in separately,
        # and moved ahead of the "no drives found" check below so a
        # system with nothing BUT a brand-new/RAW stick connected still
        # shows it instead of reporting no drives at all.
        try:
            covered = {d.get("disk_num") for d in drives if d.get("disk_num")}
            covered |= _windows_protected_disk_nums()
            covered |= win_hidden      # hidden Windows disks must not come back as raw disks
            covered |= virt_disks      # nor attached VHDs
            # Also count every disk with a readable lettered volume, checked
            # per letter by IOCTL - the scans above can be empty or partial
            # (PowerShell/CIM time out while a RAW disk is attached; wmic may
            # be missing), and a disk missing from "covered" would be listed
            # as "No readable filesystem".
            letter_covered, letters_ok = _windows_readable_letter_disk_nums()
            covered |= letter_covered
            # If a lettered drive still has no disk number, we can't tell
            # which physical disks are already shown, and the raw scan
            # would list them again as "no readable filesystem". Showing
            # the normal drives correctly matters more than surfacing a
            # RAW disk in that case, so skip it.
            if letters_ok and not win_unsure and all(d.get("disk_num") for d in drives):
                drives += _list_windows_raw_disks(all_drives, covered)
        except Exception:
            ignored()
        if not drives:
            return [{"error": "No drives found - enter path manually"}]
    else:
        try:
            out = _check_output(
                ["lsblk", "-J", "-o",
                 "NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINT,RM,TRAN,MODEL"],
                text=True, timeout=5,
            )
            data = json.loads(out)
            script_dev, script_mnt = _script_device_and_mount()

            for dev in data.get("blockdevices", []):
                if dev.get("type") != "disk":
                    continue
                if _is_pseudo_disk(dev.get("name", "")):
                    continue
                rm   = str(dev.get("rm", "0")).strip() in ("1", "true")
                tran = (dev.get("tran") or "").strip().lower()
                model = (dev.get("model") or "").strip()

                # Standard removable/USB/MMC detection
                is_usb = rm or tran in ("usb", "mmc")

                # With all_drives (what the app always asks for) every disk is
                # listed - internal SATA and NVMe too. Only real USB / SD drives
                # count as removable: an internal disk shown as removable would
                # skip the "might not be the drive you want" caution and the
                # typed-ERASE step. (VirtualBox passes USB sticks through as
                # SATA, so in a VM they are treated as internal - one extra step.)
                if not (is_usb or all_drives):
                    continue

                # Leave out the disk the running system is on and disks holding an
                # installed Windows / Linux / macOS (unless ALLOWERASE) - see
                # _linux_disk_hidden. YUMI / UUI drives are always listed.
                if _linux_disk_hidden(dev, is_usb):
                    continue
                parts = dev.get("children", [])
                if parts:
                    best_part = None
                    best_mnt  = ""
                    for p in parts:
                        mnt = (p.get("mountpoint") or "").strip()
                        lbl = (p.get("label") or "").strip().upper()
                        if lbl in ("VTOYEFI", "EFI", "ESP"):
                            continue
                        # Skip the root filesystem partition but NOT the live
                        # media mount - we want to show the booted-from YUMI drive
                        if mnt == "/":
                            continue
                        if best_part is None:
                            best_part = p
                            best_mnt  = mnt
                        elif mnt and not best_mnt:
                            best_part = p
                            best_mnt  = mnt
                    if best_part is None and parts:
                        for p in parts:
                            mnt = (p.get("mountpoint") or "").strip()
                            if not mnt or mnt != "/":
                                best_part = p
                                best_mnt  = mnt
                                break
                    if best_part is not None:
                        p      = best_part
                        mnt    = best_mnt
                        fstype = (p.get("fstype") or "").strip()
                        label  = (p.get("label") or dev.get("label") or "").strip()
                        display = label or dev["name"].upper()
                        if model:
                            display = f"{display} ({model})"

                        # Check /proc/mounts if lsblk shows no mountpoint
                        if not mnt:
                            mnt = _mountpoint_for_device(f"/dev/{p['name']}")
                        # Check our persistent named mount left by run_prepare
                        if not mnt:
                            persist = f"/mnt/yumi-drive-{p['name']}"
                            if os.path.ismount(persist):
                                mnt = persist

                        part_dev_path = f"/dev/{p['name']}"

                        # Not mounted anywhere yet - this is the common case
                        # for a drive that was just plugged in on a system
                        # with no desktop automounter (headless, minimal WM,
                        # or the app was launched via pkexec/sudo so it
                        # isn't riding the logged-in user's udisks/GVFS
                        # session). Without this, such a drive would never
                        # appear in the list at all - fstype/label are known
                        # from lsblk, but nothing actually mounted it - so
                        # try to mount it ourselves rather than skipping it.
                        # Only attempt this for filesystems we could actually
                        # use (skip bare/unformatted partitions - nothing to
                        # mount) and only once per partition per run so a
                        # drive that genuinely can't be mounted doesn't get
                        # retried on every poll tick.
                        if (not mnt and fstype
                                and fstype.lower() not in _UNMOUNTABLE_FSTYPES
                                and part_dev_path not in _failed_automount):
                            mnt = _try_automount(part_dev_path, p["name"])
                            if not mnt:
                                _failed_automount.add(part_dev_path)

                        # A RAW partition (no fstype at all, as opposed to
                        # a known-but-unmountable one like swap/LUKS/LVM)
                        # can't be automounted and will never gain a
                        # mountpoint - but it's still a perfectly valid
                        # Ventoy2Disk.sh target (which repartitions the
                        # whole disk on install), so surface it as an
                        # unformatted candidate instead of silently
                        # dropping the entire disk from the list.
                        if not mnt and not fstype:
                            running_from = bool(script_dev and part_dev_path == script_dev)
                            if running_from:
                                continue
                            drives.append({
                                "path":        "",
                                "label":       display,
                                "fs":          "RAW",
                                "total_gb":    _lsblk_size_to_gb(p.get("size", "")),
                                "used_gb":     0,
                                "device":      f"/dev/{dev['name']}",
                                "partition":   part_dev_path,
                                "mounted":     False,
                                "unformatted": True,
                                "size":        dev.get("size", "?"),
                                "model":       model,
                                "removable":   is_usb,
                                "prepared":    False, "can_update": False,
                                "has_ventoy":  False, "has_yumi": False,
                            })
                            continue

                        # Skip drives that aren't mounted - can't safely
                        # read status or write to them without mounting,
                        # and blockdevices (e.g. ISO loop sources) can't
                        # be mounted by the app.
                        if not mnt:
                            continue

                        # Safety: the drive the app is running from is shown
                        # but flagged protected (no erase/update - see
                        # _annotate_protection); you can still add ISOs to it.
                        # Check both by device path and by mountpoint being a
                        # parent of BASE_DIR.
                        running_from = False
                        if script_dev and part_dev_path == script_dev:
                            running_from = True
                        elif mnt and str(BASE_DIR).startswith(mnt.rstrip("/") + "/"):
                            running_from = True

                        used_gb, total_gb = _disk_usage(mnt)
                        drives.append({
                            **({"protected": "running"} if running_from else {}),
                            "path":      mnt,
                            "label":     display,
                            "fs":        fstype,
                            "total_gb":  total_gb,
                            "used_gb":   used_gb,
                            "device":    f"/dev/{dev['name']}",
                            "partition": part_dev_path,
                            "mounted":   True,
                            **_safe_drive_status(Path(mnt)),
                            "size":      dev.get("size", "?"),
                            "model":     model,
                            "removable": is_usb,
                        })
                else:
                    display = (dev.get("label") or dev["name"].upper())
                    if model:
                        display = f"{display} ({model})"
                    fstype = (dev.get("fstype") or "").strip()
                    drives.append({
                        "path":        "",
                        "label":       display,
                        "fs":          fstype or "RAW",
                        "total_gb":    _lsblk_size_to_gb(dev.get("size", "")),
                        "used_gb":     0,
                        "device":      f"/dev/{dev['name']}",
                        "partition":   "",
                        "mounted":     False,
                        "unformatted": not fstype,
                        "size":        dev.get("size", "?"),
                        "model":       model,
                        "removable":   is_usb,
                        "prepared":    False, "can_update": False,
                        "has_ventoy":  False, "has_yumi": False,
                    })
        except Exception as e:
            drives.append({"error": f"{type(e).__name__}: {e}"})
    try:
        _annotate_fingerprints_linux(drives)
    except Exception:
        ignored()
    try:
        _annotate_protection(drives)
    except Exception:
        ignored()
    try:
        _annotate_volume_ids(drives)
    except Exception:
        ignored()
    return drives


def _annotate_volume_ids(drives: List[dict]) -> None:
    """Attach the scan-time volume identity to each usable drive as
    d["vol_id"]. File jobs carry it so they can refuse a swapped drive (see
    volume_identity). Drives with no readable filesystem get none."""
    for d in drives:
        if not isinstance(d, dict) or "error" in d or d.get("unformatted"):
            continue
        src = d.get("partition") or d.get("path") or d.get("device") or ""
        if IS_WINDOWS:
            src = d.get("device") or d.get("path") or ""
        try:
            vid = volume_identity(src) if src else None
        except Exception:
            vid = None
        if vid:
            d["vol_id"] = vid


# ── Mountpoint / drive helpers ─────────────────────────────────────────────────

def _mountpoint_for_device(dev: str) -> str:
    try:
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[0] == dev:
                    return parts[1]
    except OSError:
        ignored()
    return ""

_temp_mounts: Dict[str, str] = {}

def drive_root(path_or_dev: str, readonly: bool = False) -> Optional[Path]:
    p = Path(path_or_dev)
    try:
        is_dir = p.is_dir()
    except OSError:
        # Raw/unformatted physical disks (e.g. \\.\PhysicalDrive3) have no
        # filesystem to stat - Windows can raise PermissionError (WinError
        # 31, "a device attached to the system is not functioning") here
        # instead of just returning False. Treat that the same as "not a
        # directory" rather than letting it propagate: unhandled, this used
        # to blow up the Tkinter callback that called drive_root() (see
        # on_drive_change), which - critically - aborted *before* it could
        # record the drive the user had just selected, silently leaving
        # the previously-selected drive as the active one.
        is_dir = False
    if is_dir:
        return p
    if not str(p).startswith("/dev/"):
        return None
    # 1. Already mounted - check /proc/mounts for the device and its partitions
    for candidate in (str(p), str(p) + "1", str(p) + "p1"):
        mnt = _mountpoint_for_device(candidate)
        if mnt:
            mp = Path(mnt)
            if mp.is_dir():
                return mp
    # 2. Check for our persistent named mount left by run_prepare
    for suffix in ("1", "p1", ""):
        devname = Path(str(p) + suffix).name
        persist = Path(f"/mnt/yumi-drive-{devname}")
        if persist.is_mount():
            return persist
    # 3. Try udisksctl - lets the desktop automounter own the mount path
    if shutil.which("udisksctl"):
        for part in (str(p) + "1", str(p) + "p1", str(p)):
            if not Path(part).exists():
                continue
            try:
                r = _run(
                    ["udisksctl", "mount", "--block-device", part,
                     "--no-user-interaction"],
                    capture_output=True, text=True, timeout=8,
                )
                if r.returncode == 0:
                    import re as _re
                    m = _re.search(r"at (.+?)\.?$", r.stdout.strip())
                    if m:
                        mp = Path(m.group(1).rstrip("."))
                        if mp.is_dir():
                            return mp
            except Exception:
                ignored()
    # 4. Manual mount fallback into a named temp dir
    for part in (str(p) + "1", str(p) + "p1"):
        part_path = Path(part)
        if not part_path.exists():
            continue
        tmp_mnt = f"/mnt/yumi-{'ro' if readonly else 'rw'}-{part_path.name}"
        try:
            os.makedirs(tmp_mnt, exist_ok=True)
            opts = "ro" if readonly else "rw"
            r = _run(["mount", "-o", opts, part, tmp_mnt],
                               capture_output=True, timeout=5)
            if r.returncode == 0:
                _temp_mounts[tmp_mnt] = part
                return Path(tmp_mnt)
            try:
                os.rmdir(tmp_mnt)
            except OSError:
                ignored()
        except Exception:
            ignored()
    return None

def drive_root_cleanup(drive: Path):
    key = str(drive)
    if key in _temp_mounts:
        try:
            _run(["umount", key], capture_output=True, timeout=5)
        except Exception:
            ignored()
        try:
            os.rmdir(key)
        except OSError:
            ignored()
        _temp_mounts.pop(key, None)

# Organizing-folder names YUMI recognizes at a drive's root. YUMI itself
# writes/reads under "YUMI/". Universal USB Installer (UUI) - our other
# multiboot tool, and a Ventoy-based drop-in the same way YUMI is - uses
# "UUI/" for the same purpose. A drive already prepared by either tool
# should be picked up as-is rather than only ever recognizing our own
# folder name; new/blank drives still default to "YUMI/".
ORG_ROOT_NAMES = ("YUMI", "UUI")

def _find_existing_org_root(drive: Path) -> Optional[Path]:
    """Return whichever organizing folder already exists on this drive
    (YUMI/ or UUI/), or None if neither is present yet (e.g. a bare
    Ventoy install with no organizing folder at all)."""
    for name in ORG_ROOT_NAMES:
        candidate = drive / name
        if candidate.is_dir():
            return candidate
    return None

def yumi_root(drive: Path) -> Path:
    existing = _find_existing_org_root(drive)
    return existing if existing is not None else drive / "YUMI"

# ISO/IMG/VHD(x) copies are written as <name>.copying and renamed when complete
# (downloads use .part the same way), so a cut-off copy never looks installed.
COPY_TMP_SUFFIX = ".copying"
INSTALLED_EXTS = (".iso", ".img", ".vhd", ".vhdx")

# Large copies to the USB drive (ISOs, VHDX) are flushed every FLUSH_EVERY_BYTES
# instead of once at the end. Otherwise the OS accepts the writes into memory
# much faster than a USB stick can store them: the progress bar and MB/s race to
# 100%, then "flushing" sits there for minutes while gigabytes drain to the stick
# (Linux can hold several GB unwritten). Flushing as it goes makes the progress
# and speed show what the stick is really doing, and the final flush quick. The
# total time is about the same.
FLUSH_EVERY_BYTES = 32 * 1024 * 1024


class ChunkedFlusher:
    """Call wrote(n) after each write and flush() once at the end."""

    def __init__(self, f, every: int = FLUSH_EVERY_BYTES):
        self.f = f
        self.every = every
        self.pending = 0
        self.can_sync = True

    def wrote(self, n: int):
        self.pending += n
        if self.pending >= self.every:
            self.flush()

    def flush(self):
        self.pending = 0
        self.f.flush()
        if not self.can_sync:
            return
        try:
            os.fsync(self.f.fileno())
        except OSError:
            self.can_sync = False         # file system without fsync: plain flush only
            return
        # What's on the stick no longer needs to sit in memory (Linux).
        if hasattr(os, "posix_fadvise"):
            try:
                os.posix_fadvise(self.f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            except OSError:
                ignored()

def installed_txt(drive: Path) -> Path:
    return yumi_root(drive) / "Installed.txt"

def read_installed(drive: Path) -> List[str]:
    p = installed_txt(drive)
    if not p.exists():
        return []
    return [l.strip() for l in p.read_text(encoding="utf-8", errors="replace")
            .splitlines() if l.strip()]

def write_installed(drive: Path, lines: List[str]):
    p = installed_txt(drive)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\r\n".join(lines) + ("\r\n" if lines else ""), encoding="utf-8")

def scan_installed(drive: Path) -> List[str]:
    """What is on the drive, as 'Category\\file' lines: every complete
    ISO/IMG/VHD(x) in YUMI/<category>/ (any letter case). The drive itself is the
    record - files added or deleted outside YUMI show up / disappear on their own,
    and a file still being copied or downloaded (.copying / .part) never counts.

    Installed.txt is not trusted for this (it can list files that were deleted in
    Explorer / a file manager). It is only used for the order: files it lists come
    first, in its order (the order they were added), then any others by name."""
    root = yumi_root(drive)
    found: List[str] = []
    try:
        if not root.is_dir():
            return []
        for cat_dir in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not cat_dir.is_dir():
                continue
            for f in sorted(cat_dir.iterdir(), key=lambda p: p.name.lower()):
                if (f.suffix.lower() in INSTALLED_EXTS and not f.name.startswith("._")
                        and f.is_file()):
                    found.append(f"{cat_dir.name}\\{f.name}")
    except OSError:
        ignored()
    try:
        order = {l.lower().replace("/", "\\"): i for i, l in enumerate(read_installed(drive))}
    except OSError:
        order = {}
    found.sort(key=lambda l: (0, order[l.lower()], "") if l.lower() in order else (1, 0, l.lower()))
    return found


# Installed.txt is rewritten from several worker threads (queued copies,
# downloads, removals). Its own lock - _ENTRY_LOCK is already held by some callers.
_INSTALLED_TXT_LOCK = threading.Lock()


def _distro_map_path(drive: Path) -> Path:
    return yumi_root(drive) / ".yumi_distros.json"


def read_distro_map(drive: Path) -> Dict[str, str]:
    """Read `{lower_rel_path: distro_name}` recorded on the drive, or {}."""
    p = _distro_map_path(drive)
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(raw, dict):
            return {
                str(k).replace("/", "\\").lower(): str(v)
                for k, v in raw.items()
                if k and v
            }
    except Exception:
        ignored()
    return {}


def record_installed_distro(drive: Path, category: str, filename: str,
                            distro_name: str) -> None:
    """Persist exact `distro_name` attribution for an installed file so every
    distro in `distros.json` reliably gets ticked on the drive."""
    if not drive or not filename or not distro_name:
        return
    key = f"{category}\\{filename}".replace("/", "\\").lower()
    p = _distro_map_path(drive)
    try:
        with _INSTALLED_TXT_LOCK:
            data = read_distro_map(drive)
            if data.get(key) == distro_name:
                return
            data[key] = distro_name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except OSError:
        ignored()


def _prune_distro_map(drive: Path, live_lines: List[str]) -> None:
    p = _distro_map_path(drive)
    if not p.is_file():
        return
    try:
        live = {l.replace("/", "\\").lower() for l in live_lines}
        data = read_distro_map(drive)
        kept = {k: v for k, v in data.items() if k in live}
        if kept != data:
            if kept:
                p.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
            else:
                p.unlink(missing_ok=True)
    except OSError:
        ignored()


def sync_installed_txt(drive: Path, log=None) -> bool:
    """Rewrite Installed.txt from what is on the drive (scan_installed). YUMI Py
    never reads it to decide what is installed; it is kept, in the same format as
    ever ('Category\\file' lines, CRLF), for the original YUMI, which still uses
    it - and this way it also corrects itself on drives where it had gone stale.
    Only writes when the content changes. Returns True if it wrote."""
    try:
        with _INSTALLED_TXT_LOCK:
            lines = scan_installed(drive)
            _prune_distro_map(drive, lines)
            if installed_txt(drive).exists() and read_installed(drive) == lines:
                return False
            write_installed(drive, lines)
        if log:
            log("Installed.txt updated (kept for the original YUMI).", "log")
        return True
    except OSError as e:
        if log:
            log(f"Couldn't update Installed.txt: {e}", "warn")
        return False

def _ventoy_persistence_backends(drive: Path) -> Dict[str, str]:
    """Map ventoy.json image path -> backend filename."""
    out: Dict[str, str] = {}
    try:
        vjp = ventoy_json_path(drive)
        if not vjp.exists():
            return out
        data = json.loads(vjp.read_text(encoding="utf-8", errors="replace"))
        for entry in data.get("persistence", []):
            if not isinstance(entry, dict):
                continue
            image   = entry.get("image", "")
            backend = entry.get("backend", "")
            if image and backend:
                out[image.replace("\\", "/")] = backend.rsplit("/", 1)[-1]
    except Exception:
        ignored()
    return out

def scan_installed_details(drive: Path) -> List[dict]:
    """Installed entries enriched with on-disk persistence sidecar detection."""
    persist_map = _ventoy_persistence_backends(drive)
    distro_map = read_distro_map(drive)
    results: List[dict] = []
    for line in scan_installed(drive):
        norm  = line.replace("/", "\\")
        parts = norm.split("\\", 1)
        cat   = parts[0] if len(parts) == 2 else "Linux-ISOs"
        fname = parts[1] if len(parts) == 2 else parts[0]
        stem  = Path(fname).stem
        backend = ""
        cat_dir = yumi_root(drive) / cat
        for ext in (".rw", ".persistence"):
            sidecar = cat_dir / f"{stem}{ext}"
            if sidecar.is_file():
                backend = f"{stem}{ext}"
                break
        if not backend:
            vimg = f"/YUMI/{cat}/{fname}"
            backend = persist_map.get(vimg, "")
        try:
            mtime = (cat_dir / fname).stat().st_mtime
        except OSError:
            mtime = 0
        results.append({
            "installedLine": norm,
            "category":      cat,
            "filename":      fname,
            "distro":        distro_map.get(norm.lower(), ""),
            "mtime": mtime,
            "persist":       bool(backend),
            "backendFile":   backend,
        })
    return results


# Sorting for the installed list (Manage Installed / Installed tab).
INSTALLED_SORTS = (
    ("name", "Name (A\u2013Z)"),
    ("name_desc", "Name (Z\u2013A)"),
    ("category", "Category"),
    ("newest", "Newest first"),
)


def _natural_name_key(s: str) -> list:
    """Case-insensitive, numbers compared as numbers: ubuntu-9 before ubuntu-10."""
    return [(0, int(t)) if t.isdigit() else (1, t)
            for t in re.split(r"(\d+)", (s or "").casefold()) if t != ""]


def sort_installed(items: List[dict], mode: str) -> List[dict]:
    """A sorted copy of scan_installed_details() entries. mode: one of the
    INSTALLED_SORTS keys; anything else sorts by name."""
    by_name = lambda e: (_natural_name_key(e.get("filename", "")),
                         _natural_name_key(e.get("category", "")))
    items = list(items)
    if mode == "name_desc":
        return sorted(items, key=by_name, reverse=True)
    if mode == "category":
        return sorted(items, key=lambda e: (_natural_name_key(e.get("category", "")),
                                            _natural_name_key(e.get("filename", ""))))
    if mode == "newest":
        items.sort(key=by_name)
        return sorted(items, key=lambda e: e.get("mtime") or 0, reverse=True)
    return sorted(items, key=by_name)


def filter_installed(items: List[dict], query: str) -> List[dict]:
    """Entries whose file name or folder contains every word of the query
    (letter case ignored). An empty query keeps everything."""
    words = (query or "").casefold().split()
    if not words:
        return list(items)
    out = []
    for e in items:
        hay = f"{e.get('filename', '')} {e.get('category', '')}".casefold()
        if all(w in hay for w in words):
            out.append(e)
    return out

def drive_status(drive: Path) -> dict:
    # Each check runs once and its result is reused (drive_prepared() and
    # drive_has_yumi_or_ventoy() would repeat them). This runs for every drive
    # on every scan, and a spun-down USB hard disk has to wake up to answer.
    vt = has_ventoy_bootloader(drive)

    org_dir = _find_existing_org_root(drive)
    yumi_is_dir = org_dir is not None
    yumi_nonempty = False
    if yumi_is_dir:
        try:
            yumi_nonempty = any(org_dir.iterdir())
        except OSError:
            ignored()

    return {
        "has_ventoy":  vt,
        "has_yumi":    yumi_is_dir,
        # Name of the organizing folder actually found on disk ("YUMI",
        # "UUI"), or None if neither exists yet (bare Ventoy / brand new
        # drive). Purely informational - yumi_root() does its own lookup.
        "org_root":    org_dir.name if org_dir is not None else None,
        # A drive is usable as soon as Ventoy is on it - the YUMI/UUI
        # organizing folder isn't required up front, it's created lazily
        # the first time something is added. This also means a drive
        # that already has Ventoy from elsewhere (a bare ventoy2disk
        # install, or one prepared by Universal USB Installer under
        # UUI/) is treated as ready to use immediately instead of
        # forcing a redundant re-prepare.
        "prepared":    vt,
        "can_update":  yumi_nonempty or vt,
    }

def probe_ventoy_bootloader(drive: Path, attempts: int = 1,
                            delay: float = 0.75) -> Optional[bool]:
    """Tri-state check for a Ventoy install on a mounted drive.

    True  - a non-empty <drive>/ventoy folder was read successfully.
    False - the drive root was read successfully and there is definitely no
            (or an empty) ventoy folder.
    None  - the answer could not be determined (drive asleep / not ready /
            transient I/O error on a USB-NVMe bridge, AV lock, ...).

    "I couldn't read it" is NOT the same as "it isn't there": callers that
    are about to do something destructive must treat None as unknown, never
    as False. Only unreadable results are retried (with a growing delay);
    a definitive True/False returns immediately.
    """
    attempts = max(1, int(attempts))
    for i in range(attempts):
        try:
            root = {e.name.lower(): e for e in os.scandir(drive)}
        except OSError:
            root = None
        if root is not None:
            ent = root.get("ventoy")
            if ent is None:
                return False
            try:
                is_dir = ent.is_dir()
            except OSError:
                is_dir = None
            if is_dir is False:
                return False
            if is_dir:
                try:
                    inner = [x.name for x in os.scandir(drive / ent.name)]
                except OSError:
                    inner = None
                if inner is not None:
                    return bool(inner)
        if i < attempts - 1:
            time.sleep(delay * (i + 1))
    return None

def has_ventoy_bootloader(drive: Path) -> bool:
    # UI/scan helper: a single quick look. An unreadable drive reports
    # "not prepared", which at worst shows the user an erase confirmation -
    # it never reaches a destructive path silently (see
    # resolve_prepare_mode(), which is what run_prepare() relies on).
    return probe_ventoy_bootloader(drive, attempts=1) is True

def has_yumi_folder(drive: Path) -> bool:
    return _find_existing_org_root(drive) is not None

def drive_prepared(drive: Path) -> bool:
    # See the "prepared" comment in drive_status() - Ventoy alone is
    # sufficient; the organizing folder (YUMI/ or UUI/) is optional and
    # created on demand.
    return has_ventoy_bootloader(drive)

def drive_has_yumi_or_ventoy(drive: Path) -> bool:
    org_dir = _find_existing_org_root(drive)
    if org_dir is not None:
        try:
            if any(org_dir.iterdir()):
                return True
        except OSError:
            ignored()
    return has_ventoy_bootloader(drive)


def resolve_prepare_mode_ex(drive: Path, requested: str) -> Tuple[str, Optional[bool]]:
    """resolve_prepare_mode() plus the raw probe result (True found / False
    definitely absent / None unreadable) so the caller can log what it saw."""
    state = probe_ventoy_bootloader(drive, attempts=4)
    if state:
        return "update", state
    if requested == "update":
        return "abort", state
    return "install", state


def resolve_prepare_mode(drive: Path, requested: str) -> str:
    """Decide what run_prepare() may do to a lettered drive.

    Returns "update", "install" or "abort".

    SAFETY RULE: a request for "update" can never become "install". Update
    is the only mode the user was told leaves their data alone (no erase
    prompt is shown for it), so if Ventoy can't be positively found again
    at execution time we stop instead of falling through to /I, which
    repartitions and erases the drive. (v1.1.11 turned a transient failed
    read of <drive>\\ventoy into a silent full wipe.)

    A request for "install" has already been through the erase
    confirmation; it is still downgraded to the non-destructive update when
    Ventoy is found on the drive.
    """
    return resolve_prepare_mode_ex(drive, requested)[0]

def ventoy_json_path(drive: Path) -> Path:
    v = drive / "ventoy" / "ventoy.json"
    if v.parent.exists():
        return v
    return yumi_root(drive) / "ventoy.json"

def is_elevated() -> bool:
    if IS_WINDOWS:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0


# ── Persistence helpers ────────────────────────────────────────────────────────
LEGACY_UBUNTU = ["buntu-16", "buntu-17", "buntu-18", "buntu-19"]
LEGACY_MINT   = ["mint-16",  "mint-17",  "mint-18",  "mint-19"]

def casper_label(distro_name: str, iso_name: str) -> str:
    if distro_name in ("Ubuntu", "Linux Lite"):
        return "casper-rw" if any(m in iso_name for m in LEGACY_UBUNTU) else "writable"
    if distro_name == "Linux Mint":
        return "casper-rw" if any(m in iso_name for m in LEGACY_MINT) else "writable"
    if distro_name in ("Kaspersky Rescue Disk (Antivirus Scanner)", "Zorin OS"):
        return "casper-rw"
    if distro_name == "MX Linux":
        return "MX-Persist"
    if distro_name in ("Debian Live", "Raspberry Pi Desktop",
                       "Clonezilla (Backup + Clone Tool)",
                       "Kali Linux (Penetration Testing)", "Linux Mint Debian"):
        return "persistence"
    if distro_name in ("Archlinux", "Fedora"):
        return "vtoycow"
    return "writable"

def backend_filename(iso_name: str, label: str) -> str:
    base = Path(iso_name).stem
    return f"{base}.persistence" if label == "persistence" else f"{base}.rw"

def create_zero_filled_file(path: Path, size_mb: int, q: Optional[queue.Queue] = None) -> None:
    """Create a non-sparse zero-filled file (Windows persistence; replaces dd)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    chunk = 1024 * 1024
    with open(path, "wb") as fp:
        for i in range(size_mb):
            fp.write(b"\x00" * chunk)
            if q is not None:
                pct = int((i + 1) / size_mb * 100)
                q.put({"type": "progress", "pct": pct,
                       "label": f"Writing persistence file ... {i+1}/{size_mb} MB"})


# Everything defined here, for yumi_gui's star import (names a failed
# optional import never bound are left out).
__all__ = [_n for _n in (
    '_VENTOY_VERSION_RE',
    '_VENTOY_PAYLOAD_VERSION_RE',
    '_parse_ventoy_version_from_grub_cfg',
    '_read_grub_cfg_version',
    '_installed_ventoy_version_linux',
    '_installed_ventoy_version_windows',
    'installed_ventoy_version',
    'packaged_ventoy_version',
    '_ventoy_ver_tuple',
    '_ventoy_cmp',
    '_safe_drive_status',
    '_disk_usage',
    '_windows_disk_num_map',
    '_windows_find_data_letter',
    '_windows_letter_fstype',
    '_windows_usb_disk_nums',
    '_path_is_dir',
    '_append_windows_drive',
    '_append_windows_drive_one',
    '_list_drives_windows_ps',
    '_list_drives_windows_wmic',
    '_list_drives_windows_letters',
    '_dedupe_by_disk',
    '_list_windows_raw_disks',
    '_script_dev_mnt_cache',
    '_WIN_DISK_PS_QUERY',
    '_parse_win_disk_json',
    '_windows_disk_identity_and_protection',
    '_windows_disk_identity_by_index',
    '_windows_disk_identity_by_letter_slow',
    '_windows_disk_identity_by_letter',
    '_IOCTL_DISK_GET_DRIVE_LAYOUT_EX',
    '_IOCTL_DISK_GET_PARTITION_INFO_EX',
    '_WIN_NATIVE_IDENTITY',
    '_parse_drive_layout_ex',
    '_handle_query_layout',
    '_windows_identity_native',
    '_windows_partition_layout',
    '_linux_partition_layout',
    'layout_changed',
    '_update_layout_verdict',
    '_WIN_BUS_NAMES',
    '_EXTERNAL_BUSES',
    '_win_bus_name',
    '_identity_bus',
    '_identity_is_usb',
    '_identity_transport_note',
    '_fp_norm',
    '_fp_norm_text',
    'fingerprint_mismatch',
    'verify_fingerprint',
    '_fingerprint_from_identity',
    '_windows_fingerprint',
    '_LSBLK_FP_COLS',
    '_fp_from_lsblk_row',
    '_linux_lsblk_rows',
    '_linux_fingerprints_all',
    '_capture_fingerprint_linux',
    '_annotate_fingerprints_linux',
    '_linux_identity_guard_snippet',
    '_inject_linux_guard',
    '_windows_letters_on_disk',
    '_windows_protected_disks_strict',
    '_target_protection_windows',
    '_linux_mountpoints',
    '_linux_unmounted_partitions_have_marker',
    '_target_protection_linux',
    '_GPT_TYPES',
    '_MBR_TYPES',
    '_EFI_VENDORS',
    '_LINUX_FS',
    '_raw_read',
    '_guid_le',
    '_read_partition_table',
    '_fs_signature',
    '_fat_efi_vendor_dirs',
    '_read_os_release',
    '_FS_SHOWN',
    '_size_words',
    '_describe_partition',
    'drive_main_part_start',
    'detect_drive_systems',
    'drive_mounted_roots',
    'drive_erase_scope',
    'ERASE_ALSO',
    'disk_erase_words',
    'drive_volume_name',
    'drive_disk_id',
    'systems_warning_lines',
    'systems_short_names',
    'systems_erase_sentence',
    '_PROTECTION_TEXT',
    '_check_target',
    '_physical_fp',
    '_guard_job_target',
    '_describe_target',
    '_windows_volume_identity',
    '_linux_mount_source',
    '_linux_volume_identity',
    'volume_identity',
    'volume_identity_mismatch',
    'check_volume',
    '_guard_volume',
    '_plan_line',
    '_JOB_FP_KEYS',
    '_EXCLUSIVE_JOBS',
    '_norm_letter',
    '_script_device_and_mount',
    'poll_drive_identities',
    '_format_drive_fp_id',
    '_failed_automount',
    '_UNMOUNTABLE_FSTYPES',
    '_PSEUDO_DISK_PREFIXES',
    '_is_pseudo_disk',
    '_lsblk_size_to_gb',
    '_try_automount',
    '_windows_protected_disk_nums_cache',
    '_BUSY_LETTERS',
    '_windows_virtual_disk_nums',
    '_windows_protected_disk_nums',
    'DRIVE_LOCK_MARKERS',
    'OS_IMAGE_MARKERS',
    'LOCK_MARKER_NAME',
    'LOCK_MARKER_TEXT',
    '_PROC_MOUNTINFO',
    '_SYS_CLASS_BLOCK',
    '_SYS_DEV_BLOCK',
    '_LIVE_MEDIUM_MOUNTS',
    '_PROC_CMDLINE',
    '_DEV_DISK',
    '_CMDLINE_BOOT_KEYS',
    '_boot_disks_cache',
    '_boot_report_cache',
    '_unescape_mountinfo',
    '_read_mountinfo',
    '_dev_name_for_majmin',
    '_dev_name_of_path',
    '_resolve_disks',
    '_ventoy_mapper_disks',
    '_cmdline_boot_disks',
    '_boot_backing_disks',
    '_device_is_boot_backing',
    '_drive_lock_marker_name',
    '_has_drive_lock_marker',
    '_write_drive_lock_marker',
    '_lock_marker_shell',
    '_plain_lock',
    '_status_chip_words',
    '_clone_dest_blocked_reason',
    '_wipe_disabled_reason',
    'SYSTEM_ROOT_ITEMS',
    'root_has_user_files',
    'drive_holds_files',
    '_start_card_words',
    '_fmt_elapsed',
    '_JOB_PHASES',
    '_job_phase_for',
    '_eject_drive',
    '_annotate_protection',
    '_windows_letter_storage_desc',
    '_windows_letter_storage_info',
    '_windows_letter_disk_num_ioctl',
    '_windows_readable_letter_disk_nums',
    '_list_drives_windows_resolve_unmapped',
    '_WINDOWS_SYSTEM_FILES',
    '_child_ci',
    'has_windows_system',
    'ALLOW_ERASE_MARKERS',
    'has_allow_erase_marker',
    '_WINDOWS_PROBE_FSTYPES',
    '_windows_probe_cache',
    '_probe_partition',
    '_probe_partition_for_windows',
    '_linux_disk_has_windows',
    '_linux_disk_allows_erase',
    '_WIN_SEEN',
    '_LAST_WIN_HIDDEN',
    '_win_vol_key',
    '_windows_hidden',
    '_windows_hidden_disks',
    '_RUNNING_MOUNTS',
    '_LINUX_PROBE_FSTYPES',
    '_MACOS_FSTYPES',
    '_linux_probe_cache',
    'has_linux_system',
    '_is_ventoy_layout',
    '_linux_disk_is_running',
    '_linux_disk_os',
    '_linux_disk_hidden',
    'list_drives',
    '_annotate_volume_ids',
    '_mountpoint_for_device',
    '_temp_mounts',
    'drive_root',
    'drive_root_cleanup',
    'ORG_ROOT_NAMES',
    '_find_existing_org_root',
    'yumi_root',
    'COPY_TMP_SUFFIX',
    'INSTALLED_EXTS',
    'FLUSH_EVERY_BYTES',
    'ChunkedFlusher',
    'installed_txt',
    'read_installed',
    'write_installed',
    'scan_installed',
    '_INSTALLED_TXT_LOCK',
    'read_distro_map',
    'record_installed_distro',
    'sync_installed_txt',
    '_ventoy_persistence_backends',
    'scan_installed_details',
    'INSTALLED_SORTS',
    '_natural_name_key',
    'sort_installed',
    'filter_installed',
    'drive_status',
    'probe_ventoy_bootloader',
    'has_ventoy_bootloader',
    'has_yumi_folder',
    'drive_prepared',
    'drive_has_yumi_or_ventoy',
    'resolve_prepare_mode_ex',
    'resolve_prepare_mode',
    'ventoy_json_path',
    'is_elevated',
    'LEGACY_UBUNTU',
    'LEGACY_MINT',
    'casper_label',
    'backend_filename',
    'create_zero_filled_file',
) if _n in globals()]
