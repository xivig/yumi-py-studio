"""YUMI Py engine - Test boot (QEMU).

Split out of yumi_gui.py (1.1.16) so the build compiles several
smaller modules in parallel. Code is unchanged; yumi_gui re-exports every
name, so yumi_gui.<name> still works.
"""
from .errlog import ignored
from .core import (  # noqa: F401
    IS_LINUX,
    IS_WINDOWS,
    List,
    Optional,
    PORTABLEEMU_DIR,
    Path,
    Tuple,
    _check_output,
    _popen,
    _portable_data_dir,
    _portable_exe_dir,
    json,
    os,
    queue,
    shutil,
    subprocess,
    sudo_script,
    sys,
    tempfile,
    threading,
)
from .drives import (  # noqa: F401
    _guard_volume,
)


# ═════════════════════════════════════════════════════════════════════════
# SECTION 9: TEST BOOT (QEMU)
# ═════════════════════════════════════════════════════════════════════════
def _qemu_install_hint() -> str:
    """Best-effort, distro-aware install command for when QEMU isn't found.
    Package manager presence is a reasonable proxy for distro family, but
    this is a convenience hint, not a guarantee - Linux packaging varies
    enough (e.g. split qemu-kvm/qemu-utils packages, AUR helpers, immutable
    distros) that this won't be right for everyone."""
    if IS_WINDOWS:
        return ("Make sure a PortableEMU\\qemu-windows folder is present "
                "at the root of the selected drive (e.g. "
                "F:\\PortableEMU\\qemu-windows\\qemu-system-x86_64.exe).\n"
                "Learn more / download: https://yumiusb.com/yumi_py")
    if shutil.which("dnf"):
        cmd = "sudo dnf install qemu-kvm"
    elif shutil.which("pacman"):
        cmd = "sudo pacman -S qemu-full"
    elif shutil.which("zypper"):
        cmd = "sudo zypper install qemu-kvm"
    elif shutil.which("apk"):
        cmd = "sudo apk add qemu-system-x86_64"
    elif shutil.which("apt") or shutil.which("apt-get"):
        cmd = "sudo apt install qemu-system-x86 qemu-kvm"
    else:
        cmd = "install qemu-system-x86_64 via your distro's package manager"
    return (f"Try: {cmd}\n\n"
            "For advanced setup (KVM permissions, alternate builds, etc.), "
            "see the QEMU setup guide at https://yumiusb.com/yumi_py/")


def _find_qemu_binary(drive_path: Optional[Path] = None) -> Optional[Path]:
    """Locate qemu-system-x86_64 across PATH, the selected drive's
    PortableEMU folder, an exe-adjacent PortableEMU folder, repo-local
    PortableEMU, cwd PortableEMU, and standard Windows install paths."""
    name = "qemu-system-x86_64.exe" if IS_WINDOWS else "qemu-system-x86_64"
    system_bin = shutil.which(name)
    if system_bin:
        return Path(system_bin)

    subdir = "qemu-windows" if IS_WINDOWS else "qemu-linux"
    candidates: List[Path] = []
    if drive_path is not None:
        candidates.append(Path(drive_path) / "PortableEMU" / subdir / name)

    # Works for source runs, PyInstaller onefile, and Nuitka onefile/standalone
    # (Nuitka sets __compiled__ in module globals, not on sys). Also check
    # parent dir so binaries built into dist\ still find repo-root PortableEMU.
    exe_dir = _portable_exe_dir()
    candidates.append(exe_dir / "PortableEMU" / subdir / name)
    candidates.append(exe_dir.parent / "PortableEMU" / subdir / name)
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        try:
            candidates.append(Path(sys.executable).resolve().parent / "PortableEMU" / subdir / name)
        except Exception:
            ignored()
    if sys.argv and sys.argv[0]:
        try:
            arg0_dir = Path(sys.argv[0]).resolve().parent
            candidates.append(arg0_dir / "PortableEMU" / subdir / name)
            candidates.append(arg0_dir.parent / "PortableEMU" / subdir / name)
        except Exception:
            ignored()
    candidates.append(PORTABLEEMU_DIR / subdir / name)
    try:
        candidates.append(Path.cwd() / "PortableEMU" / subdir / name)
    except Exception:
        ignored()

    if IS_WINDOWS:
        for env_key, rel in (
            ("ProgramFiles", Path("qemu") / name),
            ("ProgramFiles(x86)", Path("qemu") / name),
            ("LOCALAPPDATA", Path("Programs") / "qemu" / name),
            ("USERPROFILE", Path("scoop") / "apps" / "qemu" / "current" / name),
        ):
            base = os.environ.get(env_key)
            if base:
                candidates.append(Path(base) / rel)
        candidates.append(Path("C:/qemu") / name)

    seen = set()
    for bundled in candidates:
        key = str(bundled)
        if key in seen:
            continue
        seen.add(key)
        if bundled.is_file():
            return bundled
    return None


def _qemu_drive_escape(path) -> str:
    """Escape commas in a path passed to QEMU `-drive file=...`."""
    return str(path).replace(",", ",,")


def _find_ovmf_firmware(qemu_bin: Path) -> Optional[Path]:
    """Locate UEFI OVMF/EDK2 x86_64 firmware code image near `qemu_bin` or in
    standard system paths, returning None if unavailable."""
    qdir = qemu_bin.parent
    candidates = [
        qdir / "share" / "edk2-x86_64-code.fd",
        qdir / "share" / "qemu" / "edk2-x86_64-code.fd",
        qdir / "edk2-x86_64-code.fd",
        qdir / "OVMF_CODE.fd",
    ]
    if not IS_WINDOWS:
        candidates.extend([
            Path("/usr/share/OVMF/OVMF_CODE_4M.fd"),
            Path("/usr/share/OVMF/OVMF_CODE.fd"),
            Path("/usr/share/edk2/x64/OVMF_CODE.4m.fd"),
            Path("/usr/share/edk2/x64/OVMF_CODE.fd"),
            Path("/usr/share/qemu/OVMF.fd"),
        ])
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _image_boot_info(image_path: Path) -> dict:
    """Inspect extension and first 64 KiB of `image_path` to choose CD-ROM vs
    USB/disk attachment and BIOS vs UEFI firmware cleanly.

    Prevents attaching raw USB disk images (e.g. tails-*.img) as `-cdrom`,
    which fails in SeaBIOS with `Boot failed: Could not read from CDROM (code 0005)`
    followed by `No bootable device.`"""
    ext = image_path.suffix.lower()
    is_disk_ext = ext in (".img", ".raw", ".vhd", ".vhdx", ".qcow2", ".vmdk")
    fmt_map = {".vhd": "vpc", ".vhdx": "vhdx", ".qcow2": "qcow2", ".vmdk": "vmdk"}
    disk_format = fmt_map.get(ext, "raw")
    has_el_torito = False
    has_iso9660 = False
    has_gpt = False
    has_mbr_boot = False
    has_active_mbr_part = False

    try:
        with open(image_path, "rb") as f:
            head = f.read(65536)
        if len(head) >= 512:
            if head[510:512] == b"\x55\xaa":
                has_mbr_boot = any(head[i] != 0 for i in range(440))
                for p in range(4):
                    if head[446 + p * 16] == 0x80:
                        has_active_mbr_part = True
            if len(head) >= 520 and head[512:520] == b"EFI PART":
                has_gpt = True
            if len(head) >= 4104 and head[4096:4104] == b"EFI PART":
                has_gpt = True
        if len(head) >= 0x8830:
            has_iso9660 = (head[0x8001:0x8006] == b"CD001")
            has_el_torito = (
                head[0x8800:0x8806] == b"\x00CD001"
                and b"EL TORITO" in head[0x8806:0x8830]
            )
    except OSError:
        ignored()

    # Use CD-ROM only for genuine ISO9660/El Torito optical images (or plain .iso).
    use_cdrom = (ext == ".iso" and (has_el_torito or has_iso9660 or not (has_gpt or has_active_mbr_part))) or (
        not is_disk_ext and has_el_torito
    )
    prefer_uefi = has_gpt and not (has_el_torito or has_active_mbr_part)
    return {
        "use_cdrom": use_cdrom,
        "disk_format": disk_format,
        "prefer_uefi": prefer_uefi,
        "has_gpt": has_gpt,
        "has_el_torito": has_el_torito,
    }


def _find_qemu_img_binary(qemu_bin: Path) -> Optional[Path]:
    """qemu-img ships in the same folder as qemu-system-x86_64 in every
    PortableEMU/system-QEMU layout this app deals with, so this just checks
    there first instead of re-running _find_qemu_binary's whole drive/PATH
    search - falls back to PATH in case qemu-system-x86_64 was found there
    but qemu-img wasn't co-located for some reason (unusual, but cheap to
    handle)."""
    name = "qemu-img.exe" if IS_WINDOWS else "qemu-img"
    sibling = qemu_bin.parent / name
    if sibling.is_file():
        return sibling
    system_bin = shutil.which(name)
    return Path(system_bin) if system_bin else None


# A freshly qemu-img-created qcow2 is only a few hundred KB (just header +
# L1 table) until an OS is actually installed into it - qcow2 isn't
# preallocated, it grows as clusters get written. So a disk that exists but
# is still under this threshold almost certainly means an install was
# started and then cancelled/closed before it finished, not a real
# install. This is a heuristic (a genuinely minimal distro could in theory
# still land under it), not a guarantee - but far better than treating
# "file exists" alone as "OS is installed and bootable".
VM_DISK_MIN_INSTALLED_BYTES = 512 * 1024 * 1024  # 512 MiB


# Minimum virtual USB disk size when booting a disk image (.img/.raw/etc.) in
# QEMU. Raw USB images (e.g. Tails) are only ~1.5-4 GB on disk, so attaching
# the image directly makes the guest see a <8 GB stick even on a 32 GB drive.
USB_TEST_MIN_BYTES = 16 * 1024 * 1024 * 1024  # 16 GiB


def _image_virtual_bytes(image_path: Path, fmt: str, qemu_bin: Path) -> int:
    """Return the virtual disk size of `image_path` in bytes."""
    if fmt == "raw":
        try:
            return image_path.stat().st_size
        except OSError:
            return 0
    qemu_img = _find_qemu_img_binary(qemu_bin)
    if qemu_img:
        try:
            out = _check_output(
                [str(qemu_img), "info", "--output=json", str(image_path)],
                text=True, errors="replace", timeout=15,
            )
            data = json.loads(out)
            vsize = int(data.get("virtual-size") or 0)
            if vsize > 0:
                return vsize
        except Exception:
            ignored()
    try:
        return image_path.stat().st_size
    except OSError:
        return 0


def _resolve_usb_test_bytes(body: dict, drive_path: Optional[Path]) -> int:
    """Target virtual USB disk size in bytes, matching the drive when >= 16 GiB."""
    try:
        drive_bytes = int(body.get("drive_bytes") or 0)
    except (TypeError, ValueError):
        drive_bytes = 0
    if drive_bytes <= 0 and drive_path is not None:
        try:
            drive_bytes = shutil.disk_usage(str(drive_path)).total
        except OSError:
            drive_bytes = 0
    return max(USB_TEST_MIN_BYTES, drive_bytes)


def _prepare_usb_test_overlay(image_path: Path, fmt: str, qemu_bin: Path,
                              target_bytes: int, log) -> Optional[Path]:
    """Create a temporary resized qcow2 overlay backed by `image_path` when the
    image's virtual size is smaller than `target_bytes`, so USB-booted guests
    see a full-sized stick without modifying the image on the drive."""
    aligned_bytes = (target_bytes // (1024 * 1024)) * (1024 * 1024)
    if aligned_bytes <= 0:
        return None
    current_bytes = _image_virtual_bytes(image_path, fmt, qemu_bin)
    if current_bytes <= 0 or current_bytes >= aligned_bytes:
        return None
    qemu_img = _find_qemu_img_binary(qemu_bin)
    if not qemu_img:
        return None

    ovl_dir = Path(tempfile.mkdtemp(prefix="yumi-usbovl-"))
    ovl_path = ovl_dir / "bootusb.qcow2"
    try:
        _check_output(
            [str(qemu_img), "create", "-f", "qcow2",
             "-b", str(image_path), "-F", fmt, str(ovl_path)],
            text=True, errors="replace", timeout=30,
        )
        _check_output(
            [str(qemu_img), "resize", str(ovl_path), str(aligned_bytes)],
            text=True, errors="replace", timeout=30,
        )
        return ovl_path
    except Exception as exc:
        shutil.rmtree(ovl_dir, ignore_errors=True)
        log(f"Could not resize virtual USB overlay ({exc}); booting raw image size.", "warn")
        return None


def _vm_disk_installed(vm_disk: Path) -> bool:
    try:
        return vm_disk.is_file() and vm_disk.stat().st_size >= VM_DISK_MIN_INSTALLED_BYTES
    except OSError:
        return False


def _whpx_available() -> bool:
    """Check whether Windows Hypervisor Platform (WHPX) is usable by this
    process. Probing WinHvPlatform.dll directly is fast (<1ms), needs no
    elevation, and catches runtime access/hypervisor blocks that the DISM
    optional-feature check misses."""
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        whv = ctypes.WinDLL("WinHvPlatform.dll")
        whv.WHvGetCapability.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        whv.WHvGetCapability.restype = ctypes.c_long
        whv.WHvCreatePartition.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        whv.WHvCreatePartition.restype = ctypes.c_long
        whv.WHvDeletePartition.argtypes = [ctypes.c_void_p]
        whv.WHvDeletePartition.restype = ctypes.c_long

        present = ctypes.c_uint32(0)
        written = ctypes.c_uint32(0)
        hr = whv.WHvGetCapability(0, ctypes.byref(present), 4, ctypes.byref(written))
        if hr != 0 or not present.value:
            return False

        part = ctypes.c_void_p()
        hr = whv.WHvCreatePartition(ctypes.byref(part))
        if hr == 0:
            if part.value:
                whv.WHvDeletePartition(part)
            return True
        return False
    except OSError:
        return False
    except Exception:
        ignored()
    try:
        out = _check_output(
            ["powershell", "-NoProfile", "-Command",
             "(Get-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform).State"],
            text=True, errors="replace", timeout=15).strip()
        return out == "Enabled"
    except Exception:
        return False


_WHPX_PROBE_LOCK = threading.Lock()
_WHPX_ACCEL_CACHE: dict = {}


def _probe_windows_whpx_accel(qemu_bin: Path) -> Optional[List[str]]:
    """Verify WHPX actually boots x86 guest code and exits cleanly on this
    host/QEMU build before opening a GUI VM. Returns the working accel arg
    list (preferring QEMU 10's default kernel-irqchip=on, then off), or None
    if WHPX hangs or fails to boot."""
    if not IS_WINDOWS or not _whpx_available():
        return None
    key = str(qemu_bin)
    with _WHPX_PROBE_LOCK:
        if key in _WHPX_ACCEL_CACHE:
            cached = _WHPX_ACCEL_CACHE[key]
            return list(cached) if cached is not None else None

    # Tiny 16-bit MBR: enables interrupts (sti), waits for 2 BIOS PIT timer
    # ticks (IRQ0 -> BDA 0x0040:0x006C), prints "OK\n" to COM1 (0x3F8), and
    # exits via isa-debug-exit (0xF4). Verifies both guest execution AND
    # interrupt/timer delivery (so broken WHPX irqchip modes are caught too).
    code = bytes([
        0x31, 0xC0,             # xor ax, ax
        0x8E, 0xD8,             # mov ds, ax
        0xFB,                   # sti
        0xA1, 0x6C, 0x04,       # mov ax, [0x046C]
        0x89, 0xC3,             # mov bx, ax
        0xF4,                   # wait_tick: hlt
        0xA1, 0x6C, 0x04,       # mov ax, [0x046C]
        0x29, 0xD8,             # sub ax, bx
        0x3D, 0x02, 0x00,       # cmp ax, 2
        0x72, 0xF5,             # jb wait_tick (-11)
        0xFA,                   # cli
        0xBA, 0xF8, 0x03,       # mov dx, 0x3F8
        0xB0, 0x4F, 0xEE,       # out 'O'
        0xB0, 0x4B, 0xEE,       # out 'K'
        0xB0, 0x0A, 0xEE,       # out '\n'
        0xBA, 0xF4, 0x00,       # mov dx, 0x00F4
        0x66, 0x31, 0xC0,       # xor eax, eax
        0x66, 0xEF,             # out dx, eax
        0xF4, 0xEB, 0xFD,       # hlt; jmp -3
    ])
    mbr = code + b"\x00" * (510 - len(code)) + b"\x55\xAA"
    result: Optional[List[str]] = None

    tmp_dir = Path(tempfile.mkdtemp(prefix="yumi-whpx-probe-"))
    try:
        probe_img = tmp_dir / "probe.img"
        probe_img.write_bytes(mbr + b"\x00" * (1024 * 1024 - len(mbr)))
        # Only test whpx,kernel-irqchip=off: kernel-irqchip=on breaks PCI MSI
        # interrupt delivery in Linux guests (stalling at boot/splash).
        for cand in (["--accel", "whpx,kernel-irqchip=off"],):
            cmd = [
                str(qemu_bin), "-machine", "q35", *cand, "-cpu", "Nehalem",
                "-smp", "2", "-m", "128", "-display", "none", "-serial", "stdio",
                "-no-reboot", "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
                "-drive", f"file={_qemu_drive_escape(probe_img)},if=none,id=d0,format=raw,snapshot=on",
                "-device", "ide-hd,drive=d0,bus=ide.0,bootindex=0",
            ]
            proc = None
            try:
                proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace")
                out, _ = proc.communicate(timeout=3.0)
                if "OK" in (out or ""):
                    result = cand
                    break
            except subprocess.TimeoutExpired:
                if proc is not None:
                    try:
                        proc.kill()
                        proc.communicate(timeout=2)
                    except Exception:
                        ignored()
            except Exception:
                if proc is not None:
                    try:
                        proc.kill()
                        proc.communicate(timeout=2)
                    except Exception:
                        ignored()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    with _WHPX_PROBE_LOCK:
        _WHPX_ACCEL_CACHE[key] = list(result) if result is not None else None
    return list(result) if result is not None else None


def _resolve_accel(qemu_bin: Path, accel_mode: str, log=None) -> Tuple[List[str], bool]:
    """Choose working QEMU accelerator flags (`--accel ...`) and whether
    hardware acceleration is active."""
    def _emit(msg: str, typ: str = "log"):
        if log is not None:
            log(msg, typ)

    if accel_mode == "force software":
        _emit("Software emulation forced - this will be slow.", "warn")
        return ["--accel", "tcg,thread=multi"], False

    if accel_mode == "force hardware":
        if IS_WINDOWS:
            whpx_accel = _probe_windows_whpx_accel(qemu_bin) or ["--accel", "whpx,kernel-irqchip=off"]
            _emit(f"Using WHPX acceleration ({whpx_accel[-1]}).")
            return whpx_accel, True
        _emit("Using KVM acceleration.")
        return ["--accel", "kvm"], True

    if IS_WINDOWS:
        if _whpx_available():
            whpx_accel = _probe_windows_whpx_accel(qemu_bin)
            if whpx_accel is not None:
                _emit(f"Using WHPX acceleration ({whpx_accel[-1]}).")
                return whpx_accel, True
            _emit("WHPX froze or failed startup check on this host - "
                  "falling back to software emulation (TCG).", "warn")
        else:
            _emit("Windows Hypervisor Platform not available - falling back to "
                  "software emulation (will be slow).", "warn")
        return ["--accel", "tcg,thread=multi"], False

    if _kvm_usable():
        _emit("Using KVM acceleration.")
        return ["--accel", "kvm"], True
    _emit("/dev/kvm not available - falling back to software emulation "
          "(will be slow).", "warn")
    return ["--accel", "tcg,thread=multi"], False


def _kvm_usable() -> bool:
    dev = Path("/dev/kvm")
    return dev.exists() and os.access(dev, os.R_OK | os.W_OK)


def _qemu_supports_io_uring(qemu_bin: Path) -> bool:
    try:
        out = _check_output([str(qemu_bin), "-drive", "help"],
                             text=True, errors="replace", timeout=10)
        return "io_uring" in out
    except Exception:
        return False


def _qemu_display_args(qemu_bin: Path, display_mode: str = "auto") -> List[str]:
    """Choose the most responsive display backend supported by `qemu_bin`."""
    mode = (display_mode or "auto").lower()
    if mode in ("gtk", "sdl"):
        return ["-display", ("gtk,gl=on" if (mode == "gtk" and not IS_WINDOWS) else mode)]
    try:
        out = _check_output([str(qemu_bin), "-display", "help"],
                            text=True, errors="replace", timeout=10)
        backends = {ln.strip().lower() for ln in out.splitlines()}
    except Exception:
        backends = set()
    if IS_WINDOWS:
        if "gtk" in backends:
            return ["-display", "gtk"]
        return ["-display", "sdl"]
    if not backends or "gtk" in backends:
        return ["-display", "gtk,gl=on"]
    if "sdl" in backends:
        return ["-display", "sdl"]
    return ["-display", "gtk,gl=on"]


def _cpu_ram_autodetect(hw_available: Optional[bool] = None) -> Tuple[int, int]:
    if hw_available is None:
        hw_available = _whpx_available() if IS_WINDOWS else _kvm_usable()
    raw_cores = max(1, (os.cpu_count() or 2) - 1)
    # Cap default vCPUs at 4 (both for TCG software emulation and to avoid
    # Windows hybrid P/E-core WHPX scheduling deadlocks); users can still
    # raise it manually in Boot/VM Options.
    cores = min(4, raw_cores)
    total_mb = 4096
    if IS_WINDOWS:
        # Use native Win32 GlobalMemoryStatusEx (<0.1ms) instead of spawning
        # PowerShell Get-CimInstance on the UI thread (which can stall 1-15s).
        got = False
        try:
            import ctypes
            from ctypes import wintypes

            class _MEMSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD),
                    ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            ms = _MEMSTATUSEX()
            ms.dwLength = ctypes.sizeof(_MEMSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)) and ms.ullTotalPhys > 0:
                total_mb = int(ms.ullTotalPhys // (1024 * 1024))
                got = True
        except Exception:
            ignored()
        if not got:
            try:
                out = _check_output(
                    ["powershell", "-NoProfile", "-Command",
                     "[math]::Floor((Get-CimInstance Win32_ComputerSystem)."
                     "TotalPhysicalMemory/1MB)"],
                    text=True, errors="replace", timeout=8).strip()
                total_mb = int(out)
            except Exception:
                ignored()
    else:
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal"):
                        total_mb = int(line.split()[1]) // 1024
                        break
        except Exception:
            ignored()
    max_mem = 4096
    mem_mb = min(max_mem, (total_mb * 3) // 4)
    return cores, mem_mb


def _mount_iso_windows(iso_path: Path) -> Optional[str]:
    try:
        out = _check_output(
            ["powershell", "-NoProfile", "-Command",
             f'(Mount-DiskImage -ImagePath "{iso_path}" -PassThru | '
             f'Get-Volume).DriveLetter'],
            text=True, errors="replace", timeout=30).strip()
        return f"{out[0]}:\\" if out else None
    except Exception:
        return None


def _dismount_iso_windows(iso_path: Path):
    try:
        _popen(["powershell", "-NoProfile", "-Command",
                f'Dismount-DiskImage -ImagePath "{iso_path}"'],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).wait(timeout=30)
    except Exception:
        ignored()


def _mount_iso_linux(iso_path: Path, q: queue.Queue) -> Optional[str]:
    mnt = tempfile.mkdtemp(prefix="yumi-isomnt-")
    rc = sudo_script(f'mount -o loop,ro "{iso_path}" "{mnt}"\n', q)
    if rc != 0:
        shutil.rmtree(mnt, ignore_errors=True)
        return None
    return mnt


def _umount_iso_linux(mnt: str, q: queue.Queue):
    sudo_script(f'umount "{mnt}" 2>/dev/null || true\n', q)
    shutil.rmtree(mnt, ignore_errors=True)


def _extract_casper_kernel(iso_path: Path, q: queue.Queue) -> Optional[Tuple[Path, Path]]:
    """Copies /casper/vmlinuz + /casper/initrd out of a Debian/Ubuntu-family
    live ISO so we can boot with -kernel/-initrd/-append and inject
    'persistent' directly - bypassing the ISO's own embedded GRUB menu.
    That bypass matters: Ventoy's persistence only works because Ventoy's
    *own* bootloader adds the 'persistent' flag when you pick that option
    in Ventoy's menu. Booting the ISO straight via -cdrom skips that
    entirely, so casper never even looks for the attached persistence
    drive - it silently boots non-persistent regardless of what's
    attached. Returns None for non-casper distros (Fedora/Arch-family
    live systems use a different live-boot mechanism, not handled here)."""
    out_dir = Path(tempfile.mkdtemp(prefix="yumi-casper-"))
    mnt = None
    try:
        if IS_WINDOWS:
            drive = _mount_iso_windows(iso_path)
            if not drive:
                return None
            src = Path(drive) / "casper"
        else:
            mnt = _mount_iso_linux(iso_path, q)
            if not mnt:
                return None
            src = Path(mnt) / "casper"

        if not src.is_dir():
            return None

        kernel = src / "vmlinuz"
        initrd = next((src / n for n in
                       ("initrd.lz", "initrd.gz", "initrd", "initrd.img")
                       if (src / n).is_file()), None)
        if not kernel.is_file() or not initrd:
            return None

        dest_kernel = out_dir / "vmlinuz"
        dest_initrd = out_dir / "initrd"
        shutil.copy2(kernel, dest_kernel)
        shutil.copy2(initrd, dest_initrd)
        return dest_kernel, dest_initrd
    except Exception:
        return None
    finally:
        if IS_WINDOWS:
            _dismount_iso_windows(iso_path)
        elif mnt:
            _umount_iso_linux(mnt, q)


_ACTIVE_QEMU_LOCK = threading.Lock()
_ACTIVE_QEMU_PROCS: List[subprocess.Popen] = []


def terminate_active_qemu_procs() -> None:
    """Force-close any running local QEMU test/VM processes (e.g. on app exit)."""
    with _ACTIVE_QEMU_LOCK:
        procs = list(_ACTIVE_QEMU_PROCS)
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
        except Exception:
            ignored()


def _is_accel_init_error(qemu_lines: List[str]) -> bool:
    """True when QEMU output indicates hardware acceleration (WHPX/KVM) failed
    to initialize, so `auto` mode can fall back cleanly to TCG."""
    tokens = ("whpx", "kvm", "accelerator", "hypervisor", "irqchip")
    return any(tok in ln.lower() for ln in qemu_lines for tok in tokens)


def _write_qemu_diag(lines: List[str]) -> None:
    """Persist the latest QEMU launch command and output for troubleshooting."""
    try:
        p = _portable_data_dir() / "qemu_last.log"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8", errors="replace")
    except Exception:
        ignored()


def _run_qemu_session(
    qemu_bin: Path,
    accel: List[str],
    cores: int,
    mem_mb: int,
    tail_args: List[str],
    *,
    accel_mode: str,
    use_hw: bool,
    cancel_event: Optional[threading.Event],
    log,
    opened_msg: str,
) -> Tuple[int, Optional[int]]:
    """Run QEMU and wait for exit or cancellation, falling back to software
    emulation (TCG) if `auto` hardware acceleration fails to initialize."""
    cur_accel = list(accel)
    cur_hw = use_hw
    cur_cores = cores
    cur_mem = mem_mb

    while True:
        cpu_model = "host" if (cur_hw and IS_LINUX) else "Nehalem"
        cmd = [
            str(qemu_bin), "-machine", "q35", *cur_accel,
            "-cpu", cpu_model, "-smp", str(cur_cores), "-m", str(cur_mem),
            *tail_args,
        ]
        log(f"QEMU config: {' '.join(cur_accel)} | -cpu {cpu_model} -smp {cur_cores} -m {cur_mem}")
        _write_qemu_diag([f"CMD: {' '.join(cmd)}"])
        try:
            proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace")
        except Exception as exc:
            log(f"Failed to launch QEMU: {exc}", "error")
            return 1, None

        with _ACTIVE_QEMU_LOCK:
            _ACTIVE_QEMU_PROCS.append(proc)

        qemu_lines: List[str] = []

        def _read_qemu_out():
            if proc.stdout is None:
                return
            try:
                for ln in proc.stdout:
                    s = ln.rstrip()
                    if s:
                        qemu_lines.append(s)
            except Exception:
                ignored()

        reader = threading.Thread(target=_read_qemu_out, daemon=True)
        reader.start()

        if cur_hw == use_hw:
            log(opened_msg, pct=80)

        rc_proc: Optional[int] = None
        rc_final = 1
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            ignored()
                    rc_final = 2
                    break
                try:
                    rc_proc = proc.wait(timeout=0.3)
                    rc_final = 0 if rc_proc == 0 else 1
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            with _ACTIVE_QEMU_LOCK:
                if proc in _ACTIVE_QEMU_PROCS:
                    _ACTIVE_QEMU_PROCS.remove(proc)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    ignored()
            reader.join(timeout=1.5)
            _write_qemu_diag([f"CMD: {' '.join(cmd)}", f"RC: {rc_proc} (final={rc_final})", *qemu_lines[-30:]])

        if (rc_final == 1 and cur_hw and accel_mode == "auto"
                and _is_accel_init_error(qemu_lines)):
            log("Hardware acceleration failed to initialize - retrying with "
                "software emulation (TCG).", "warn")
            cur_accel = ["--accel", "tcg,thread=multi"]
            cur_hw = False
            cur_cores = min(cur_cores, 4)
            cur_mem = min(cur_mem, 4096)
            continue

        if rc_final == 1 and qemu_lines:
            for ln in qemu_lines[-6:]:
                log(f"QEMU: {ln}", "error")
        return rc_final, rc_proc


def run_test_boot_qemu(body: dict, q: queue.Queue):
    """Boots a single installed ISO directly in QEMU - the Python-native
    replacement for the old PortableEMU run-emu.cmd/launch.sh scripts.
    Auto-detects WHPX/KVM acceleration (kernel-irqchip=off on WHPX is
    required, not optional - kernel-irqchip=on has a long-standing QEMU/
    WHPX bug that breaks MSI interrupt delivery and hangs the VM), wires
    up any YUMI .rw/.persistence sidecar file as a virtio-blk drive, and
    for casper/Ubuntu-family ISOs extracts the kernel/initrd so
    persistence actually activates (see _extract_casper_kernel)."""
    def log(msg, typ="log", pct=None):
        d = {"type": typ, "text": msg}
        if pct is not None:
            d["pct"] = pct
        q.put(d)

    iso_path     = Path(body.get("iso_path", ""))
    drive_path   = Path(body["drive_path"]) if body.get("drive_path") else None
    persist_file = body.get("persist_file") or None
    cancel_event: Optional[threading.Event] = body.get("cancel_event")
    vga          = body.get("vga") or "std"
    accel_mode   = body.get("accel_mode") or "auto"
    boot_mode    = (body.get("boot_mode") or "auto").lower()
    display_mode = (body.get("display_mode") or "auto").lower()
    extra_append = body.get("extra_append") or ""
    rc_final = 1
    tmp_dirs: List[Path] = []

    if not iso_path.is_file():
        log("ISO/image file not found.", "error")
        q.put({"type": "done", "rc": 1})
        return

    # A persistence file on the drive is opened writable by the VM.
    if persist_file and drive_path is not None and not _guard_volume(body, drive_path, q):
        q.put({"type": "done", "rc": 1})
        return

    qemu_bin = _find_qemu_binary(drive_path)
    if not qemu_bin:
        log("qemu-system-x86_64 not found (checked PATH, PortableEMU, and standard installs). "
            + _qemu_install_hint(), "error")
        q.put({"type": "done", "rc": 1})
        return

    img_info = _image_boot_info(iso_path)
    ovmf_fw = _find_ovmf_firmware(qemu_bin)
    use_uefi = (boot_mode == "uefi") or (boot_mode == "auto" and img_info["prefer_uefi"] and ovmf_fw is not None)
    if boot_mode == "uefi" and not ovmf_fw:
        log("UEFI (OVMF) firmware not found next to QEMU - falling back to Legacy BIOS.", "warn")
        use_uefi = False

    accel, use_hw = _resolve_accel(qemu_bin, accel_mode, log=log)

    auto_cores, auto_mem = _cpu_ram_autodetect(hw_available=use_hw)
    cores  = body.get("cores")  or auto_cores
    mem_mb = body.get("mem_mb") or auto_mem
    log(f"CPU cores: {cores}, RAM: {mem_mb} MB | Firmware: {'UEFI' if use_uefi else 'Legacy BIOS'}", pct=10)

    kernel_args: List[str] = []
    disk_args: List[str] = []

    if persist_file and img_info["use_cdrom"]:
        log(f"Persistence file: {persist_file}", pct=25)
        kern = _extract_casper_kernel(iso_path, q)
        if cancel_event is not None and cancel_event.is_set():
            if kern:
                shutil.rmtree(kern[0].parent, ignore_errors=True)
            log("Cancelled.", "warn")
            q.put({"type": "done", "rc": 2})
            return
        if kern:
            kernel, initrd = kern
            tmp_dirs.append(kernel.parent)
            append_line = "boot=casper persistent"
            if extra_append:
                append_line += f" {extra_append}"
            kernel_args = ["-kernel", str(kernel), "-initrd", str(initrd),
                           "-append", append_line]
            log("Casper kernel/initrd extracted - persistence enabled.")
        else:
            log("Couldn't extract a casper kernel from this ISO (not an "
                "Ubuntu/Debian-family live image?) - booting normally. "
                "Persistence won't auto-activate; add 'persistent' "
                "manually at the boot menu if you want to try anyway.",
                "warn")

        aio = ("io_uring" if (IS_LINUX and _qemu_supports_io_uring(qemu_bin))
               else "threads")
        disk_args = [
            "-object", "iothread,id=io1",
            "-drive", f"file={_qemu_drive_escape(persist_file)},format=raw,if=none,id=rw0,"
                      f"cache=writeback,aio={aio}",
            "-device", "virtio-blk-pci,drive=rw0,iothread=io1",
        ]

    tail_args: List[str] = []
    if use_uefi and ovmf_fw:
        tail_args += ["-drive", f"if=pflash,format=raw,readonly=on,file={_qemu_drive_escape(ovmf_fw)}"]

    if img_info["use_cdrom"]:
        tail_args += [
            "-drive", f"file={_qemu_drive_escape(iso_path)},if=none,id=cd0,format=raw,media=cdrom,readonly=on",
            "-device", "ide-cd,drive=cd0,bus=ide.0,bootindex=0",
        ]
        if kernel_args:
            tail_args += kernel_args
        else:
            tail_args += ["-boot", "order=d"]
        tail_args += ["-usb", "-device", "usb-tablet"]
    else:
        # Disk image (.img/.raw/.vhd/.vhdx): attach as a removable USB disk so
        # SeaBIOS/OVMF boots MBR/GPT cleanly (without CDROM code 0005). When
        # the image is smaller than the USB stick (or <16 GiB), back it with a
        # temporary resized qcow2 overlay so guests that check USB stick size
        # (e.g. "use an 8GB stick") see the full stick capacity while writes
        # never touch the image on the drive.
        fmt = img_info["disk_format"]
        target_usb_bytes = _resolve_usb_test_bytes(body, drive_path)
        ovl_path = _prepare_usb_test_overlay(
            iso_path, fmt, qemu_bin, target_usb_bytes, log)
        if ovl_path is not None:
            tmp_dirs.append(ovl_path.parent)
            log(f"Detected disk image ({fmt}) - booting via {target_usb_bytes / (1024**3):.1f} GiB "
                "virtual USB disk (temporary overlay; image file stays untouched).")
            usb_drive_arg = f"file={_qemu_drive_escape(ovl_path)},if=none,id=bootusb,format=qcow2"
        else:
            log(f"Detected disk image ({fmt}) - booting via USB disk emulation (snapshot mode).")
            usb_drive_arg = f"file={_qemu_drive_escape(iso_path)},if=none,id=bootusb,format={fmt},snapshot=on"
        tail_args += [
            "-device", "qemu-xhci,id=xhci",
            "-drive", usb_drive_arg,
            "-device", "usb-storage,bus=xhci.0,drive=bootusb,removable=on,bootindex=0",
            "-device", "usb-tablet,bus=xhci.0",
            "-boot", "order=c",
        ]

    if vga == "std":
        vga_args = ["-vga", "std"]
    else:
        vga_args = ["-device", vga]
    tail_args += vga_args
    tail_args += [*_qemu_display_args(qemu_bin, display_mode),
                  "-netdev", "user,id=n1", "-device", "virtio-net,netdev=n1,romfile="]
    tail_args += disk_args

    try:
        log("Launching QEMU ...", pct=50)
        rc_final, rc_proc = _run_qemu_session(
            qemu_bin, accel, cores, mem_mb, tail_args,
            accel_mode=accel_mode, use_hw=use_hw,
            cancel_event=cancel_event, log=log,
            opened_msg="QEMU window opened - close it when you're done testing.",
        )
        if rc_proc is not None or rc_final == 2:
            log("Testing session ended." if rc_final == 0 else (
                "Cancelled." if rc_final == 2 else f"QEMU exited with code {rc_proc}."),
                "success" if rc_final == 0 else ("warn" if rc_final == 2 else "error"))
        q.put({"type": "done", "rc": rc_final})
    finally:
        for td in tmp_dirs:
            shutil.rmtree(td, ignore_errors=True)


def run_vm_boot_qemu(body: dict, q: queue.Queue):
    """Installs into (or boots from) a *persistent* per-ISO virtual disk -
    unlike run_test_boot_qemu, which only ever does a throwaway -cdrom live
    preview and discards everything on exit. The .vm.qcow2 disk is stored
    on the drive itself, right next to the ISO in the same category folder
    persistence .rw/.persistence sidecars already live in (see
    scan_installed_details), so it travels with the drive.

    First run for a given ISO creates the disk with qemu-img and boots the
    installer from the ISO (only device attached with bootindex=0 is the
    CD). Later runs against the same disk boot straight from it - and the
    ISO isn't attached at all on those runs, deliberately: relying on
    bootindex/-boot order=c,d to deprioritize an attached CD proved
    unreliable on q35 in practice, so the fix is to remove the second
    bootable device rather than keep tuning its priority. body["reset_disk"]
    discards an existing disk, and re-attaches the ISO, to start over
    instead of resuming.
    """
    def log(msg, typ="log", pct=None):
        d = {"type": typ, "text": msg}
        if pct is not None:
            d["pct"] = pct
        q.put(d)

    iso_path     = Path(body.get("iso_path", ""))
    drive_path   = Path(body["drive_path"]) if body.get("drive_path") else None
    vm_disk      = Path(body["vm_disk"])
    reset_disk   = bool(body.get("reset_disk"))
    disk_size_gb = int(body.get("disk_size_gb") or 40)
    cancel_event: Optional[threading.Event] = body.get("cancel_event")
    vga          = body.get("vga") or "std"
    accel_mode   = body.get("accel_mode") or "auto"
    boot_mode    = (body.get("boot_mode") or "auto").lower()
    display_mode = (body.get("display_mode") or "auto").lower()

    if not iso_path.is_file():
        log("ISO/image file not found.", "error")
        q.put({"type": "done", "rc": 1})
        return

    qemu_bin = _find_qemu_binary(drive_path)
    if not qemu_bin:
        log("qemu-system-x86_64 not found (checked PATH, PortableEMU, and standard installs). "
            + _qemu_install_hint(), "error")
        q.put({"type": "done", "rc": 1})
        return

    # The VM disk lives on the USB drive and may be deleted/recreated below.
    if drive_path is not None and not _guard_volume(body, drive_path, q):
        q.put({"type": "done", "rc": 1})
        return

    booting_installer = reset_disk or not _vm_disk_installed(vm_disk)
    if booting_installer:
        qemu_img = _find_qemu_img_binary(qemu_bin)
        if not qemu_img:
            log("qemu-img not found next to qemu-system-x86_64 - can't "
                "create a new VM disk.", "error")
            q.put({"type": "done", "rc": 1})
            return
        if vm_disk.exists():
            # qemu-img create has no force-overwrite flag - it'll sit
            # waiting on a stdin confirmation prompt that never comes if
            # the target already exists, so always clear it first. This
            # fires either for an explicit reset, or for a disk that
            # exists but never reached VM_DISK_MIN_INSTALLED_BYTES (an
            # install that was started and then cancelled/closed early).
            why = "existing" if reset_disk else "incomplete (below install-detection size threshold)"
            log(f"Discarding {why} VM disk: {vm_disk.name}", "warn")
            vm_disk.unlink(missing_ok=True)

        try:
            free_bytes = shutil.disk_usage(str(vm_disk.parent)).free
        except Exception:
            free_bytes = None
        if free_bytes is not None and free_bytes < 1 * 1024**3:
            log(f"Only {free_bytes / (1024**3):.1f} GB free on the drive. "
                "qcow2 grows on demand rather than reserving the full "
                f"{disk_size_gb} GB up front, but the install may still "
                "run out of room as it writes data.", "warn")

        vm_disk.parent.mkdir(parents=True, exist_ok=True)
        log(f"Creating {disk_size_gb} GB virtual disk: {vm_disk.name} ...", pct=10)
        try:
            proc = _popen([str(qemu_img), "create", "-f", "qcow2",
                           str(vm_disk), f"{disk_size_gb}G"],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, bufsize=1)
            for line in proc.stdout:
                stripped = line.rstrip()
                if stripped:
                    log(stripped)
            proc.wait()
            if proc.returncode != 0 or not vm_disk.is_file():
                log("qemu-img failed to create the virtual disk.", "error")
                q.put({"type": "done", "rc": 1})
                return
        except Exception as exc:
            log(f"Failed to run qemu-img: {exc}", "error")
            q.put({"type": "done", "rc": 1})
            return
    else:
        log(f"Reusing existing VM disk: {vm_disk.name}", pct=10)

    accel, use_hw = _resolve_accel(qemu_bin, accel_mode, log=log)

    auto_cores, auto_mem = _cpu_ram_autodetect(hw_available=use_hw)
    cores  = body.get("cores")  or auto_cores
    mem_mb = body.get("mem_mb") or auto_mem
    log(f"CPU cores: {cores}, RAM: {mem_mb} MB", pct=20)

    # Only attach the ISO when it's actually needed (installer boot / reset).
    # On a reuse boot there is exactly one bootable device present (the
    # disk), which sidesteps boot-order selection entirely rather than
    # relying on bootindex/order=c,d to correctly deprioritize the CD -
    # that selection has proven unreliable in practice on q35, so removing
    # the ambiguity is more robust than tuning it. Explicit bus= is
    # mandatory here, not optional: q35's built-in AHCI controller exposes
    # buses ide.0-ide.5, each supporting exactly ONE device (unlike legacy
    # IDE's master/slave pairs) - and -device ide-hd/ide-cd with no bus=
    # specified just grabs "the first bus it finds" rather than checking
    # whether it's already taken. With two such devices and neither given
    # a bus, that's a collision: one silently loses out and becomes
    # effectively invisible to the installer because it never reliably
    # gets its own AHCI port.
    img_info = _image_boot_info(iso_path)
    ovmf_fw = _find_ovmf_firmware(qemu_bin)
    use_uefi = (boot_mode == "uefi") or (boot_mode == "auto" and img_info["prefer_uefi"] and ovmf_fw is not None)
    if boot_mode == "uefi" and not ovmf_fw:
        log("UEFI (OVMF) firmware not found next to QEMU - falling back to Legacy BIOS.", "warn")
        use_uefi = False

    tail_args: List[str] = []
    if use_uefi and ovmf_fw:
        tail_args += ["-drive", f"if=pflash,format=raw,readonly=on,file={_qemu_drive_escape(ovmf_fw)}"]
    tail_args += [
        "-drive", f"file={_qemu_drive_escape(vm_disk)},if=none,id=hd0,format=qcow2",
        "-device", "ide-hd,drive=hd0,bus=ide.0,bootindex=0",
    ]
    if booting_installer:
        if img_info["use_cdrom"]:
            tail_args += [
                "-drive", f"file={_qemu_drive_escape(iso_path)},if=none,id=cd0,format=raw,media=cdrom,readonly=on",
                "-device", "ide-cd,drive=cd0,bus=ide.1,bootindex=1",
            ]
        else:
            fmt = img_info["disk_format"]
            tail_args += [
                "-drive", f"file={_qemu_drive_escape(iso_path)},if=none,id=cd0,format={fmt},snapshot=on",
                "-device", "ide-hd,drive=cd0,bus=ide.1,bootindex=1",
            ]

    if vga == "std":
        tail_args += ["-vga", "std"]
    else:
        tail_args += ["-device", vga]
    tail_args += [*_qemu_display_args(qemu_bin, display_mode),
                  "-netdev", "user,id=n1", "-device", "virtio-net,netdev=n1,romfile=",
                  "-usb", "-device", "usb-tablet"]

    log("Launching QEMU" + (" (installer boot)..." if booting_installer
                             else " (booting installed OS)..."), pct=50)
    rc_final, rc_proc = _run_qemu_session(
        qemu_bin, accel, cores, mem_mb, tail_args,
        accel_mode=accel_mode, use_hw=use_hw,
        cancel_event=cancel_event, log=log,
        opened_msg="QEMU window opened - close it when you're done.",
    )

    if rc_proc is not None or rc_final == 2:
        log("Session ended." if rc_final == 0 else (
            "Cancelled." if rc_final == 2 else f"QEMU exited with code {rc_proc}."),
            "success" if rc_final == 0 else ("warn" if rc_final == 2 else "error"))
    if rc_final == 0 and booting_installer:
        log(f"VM disk saved at {vm_disk} - click Install to VM again to "
            "boot straight into it next time.", "success")
    q.put({"type": "done", "rc": rc_final})


# Everything defined here, for yumi_gui's star import (names a failed
# optional import never bound are left out).
__all__ = [_n for _n in (
    '_qemu_install_hint',
    '_find_qemu_binary',
    '_find_ovmf_firmware',
    '_image_boot_info',
    '_find_qemu_img_binary',
    'VM_DISK_MIN_INSTALLED_BYTES',
    'USB_TEST_MIN_BYTES',
    '_image_virtual_bytes',
    '_resolve_usb_test_bytes',
    '_prepare_usb_test_overlay',
    '_vm_disk_installed',
    '_whpx_available',
    '_probe_windows_whpx_accel',
    '_resolve_accel',
    '_kvm_usable',
    '_qemu_supports_io_uring',
    '_cpu_ram_autodetect',
    'terminate_active_qemu_procs',
    '_mount_iso_windows',
    '_dismount_iso_windows',
    '_mount_iso_linux',
    '_umount_iso_linux',
    '_extract_casper_kernel',
    'run_test_boot_qemu',
    'run_vm_boot_qemu',
) if _n in globals()]
