"""YUMI Py engine - Core: imports, paths, settings, platform and subprocess helpers, distro catalog, HTTPS.

Split out of yumi_gui.py (1.1.16) so the build compiles several
smaller modules in parallel. Code is unchanged; yumi_gui re-exports every
name, so yumi_gui.<name> still works.
"""
from .errlog import ignored
from .errlog import set_log_file as _errlog_set_file


from typing import Callable, Dict, List, Optional, Set, Tuple

import fnmatch
import hashlib
import json
import math
import os
import platform
import queue
import re
import secrets
import shlex
import shutil
import ssl
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from tkinter import (
    BooleanVar, END, Entry, IntVar, Listbox,
    PhotoImage, Scrollbar, StringVar, Text, Toplevel, filedialog, messagebox,
    ttk,
)
import tkinter as tk

# Pillow is only needed for the custom Ventoy boot-theme image picker (crop/
# resize an arbitrary user photo down to the fixed 1024x768 the stock theme
# ships at, plus an in-app preview via ImageTk). Everything else in the app
# is stdlib-only, so this stays an optional import - title/color-only theme
# customization still works without it, and the picker just disables the
# image button with an explanation if it's missing. Must be added to the
# Nuitka build's dependencies (build-onefile.bat / build-manylinux2014-inner.sh)
# for it to be available in packaged builds - see BUILD_NOTES near the
# CUSTOM_THEME section below.
try:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
    _PIL_AVAILABLE = True
except Exception:
    _PIL_AVAILABLE = False

# ═════════════════════════════════════════════════════════════════════════
# SECTION 1: STARTUP, PATHS & DIAGNOSTICS
# ═════════════════════════════════════════════════════════════════════════
# ── Paths ──────────────────────────────────────────────────────────────────────
# When running as a Nuitka --onefile binary, data files are embedded inside
# the binary and extracted to __nuitka_data_dir__ at startup.
def _get_base_dir() -> Path:
    data_dir = getattr(sys, "__nuitka_data_dir__", None)
    if data_dir:
        return Path(data_dir)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    if getattr(sys, "__compiled__", False):
        return Path(__file__).resolve().parent.parent
    return Path(__file__).resolve().parent.parent

BASE_DIR   = _get_base_dir()
YUMI4LINUX = BASE_DIR / "YUMI4Linux"
PORTABLEEMU_DIR = BASE_DIR / "PortableEMU"
# Auto-detect the bundled Ventoy directory - works regardless of version, and
# with Ventoy's own unmodified release: drop an extracted official
# ventoy-<version>-linux.tar.gz (or its extracted folder) into YUMI4Linux/
# as-is. Labeling, no-prompt and copying the theme and YUMI/ folder are done
# by run_prepare(), not by Ventoy's scripts.
def _ventoy_version_key(name: str) -> tuple:
    """Sort key so ventoy-1.1.18 > ventoy-1.1.9 (plain string sorting gets
    that wrong). Names with no version sort lowest."""
    m = re.search(r"ventoy-(\d+(?:\.\d+)*)", name, re.IGNORECASE)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()

def _unpack_ventoy_tarball(tb: Path) -> Optional[Path]:
    """Unpack Ventoy's official ventoy-<version>-linux.tar.gz (kept in
    YUMI4Linux/ exactly as downloaded) and return the extracted folder. Only
    needed when running from source: the build scripts unpack (and slim) it at
    build time, so a built binary never gets here. Goes next to the tarball,
    or - if that location is read-only - into the user's cache folder. It must
    be somewhere that can run programs: Ventoy's script runs its own tools and
    writes into its own folder."""
    m = re.match(r"(ventoy-\d+(?:\.\d+)*)-linux\.tar\.gz$", tb.name, re.IGNORECASE)
    if not m:
        return None
    dest_name = m.group(1)
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "yumi-py"
    for parent in (tb.parent, cache):
        target = parent / dest_name
        if (target / "Ventoy2Disk.sh").exists():
            return target
        tmp = parent / f".{dest_name}.extracting"
        try:
            parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir()
            with tarfile.open(tb, "r:gz") as tf:
                for member in tf.getmembers():
                    parts = Path(member.name).parts
                    # Ventoy's tarball has plain files/folders only; anything
                    # else (links, absolute paths, "..") means it isn't the
                    # real thing, so refuse rather than extract it.
                    if (member.name.startswith("/") or ".." in parts or not parts
                            or parts[0] != dest_name or not (member.isfile() or member.isdir())):
                        raise tarfile.TarError(f"unexpected entry {member.name!r}")
                if hasattr(tarfile, "data_filter"):
                    tf.extractall(tmp, filter="data")
                else:
                    tf.extractall(tmp)
            if not (tmp / dest_name / "Ventoy2Disk.sh").exists():
                raise tarfile.TarError("Ventoy2Disk.sh missing")
            shutil.rmtree(target, ignore_errors=True)
            (tmp / dest_name).rename(target)
            return target
        except (OSError, tarfile.TarError):
            continue
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return None

def _find_ventoy_dir(base: Path) -> Path:
    """Newest Ventoy under base (by version number): an extracted
    ventoy-<version> folder, or an official ventoy-<version>-linux.tar.gz
    that is newer than any extracted folder (it gets unpacked on first use)."""
    dirs = [c for c in base.glob("ventoy-*") if c.is_dir()]
    tars = [t for t in base.glob("ventoy-*-linux.tar.gz") if t.is_file()]
    best_dir = max(dirs, key=lambda c: (_ventoy_version_key(c.name), c.name), default=None)
    best_tar = max(tars, key=lambda t: (_ventoy_version_key(t.name), t.name), default=None)
    if best_tar and (not best_dir or _ventoy_version_key(best_tar.name) > _ventoy_version_key(best_dir.name)):
        unpacked = _unpack_ventoy_tarball(best_tar)
        if unpacked:
            return unpacked
    if best_dir:
        return best_dir
    return base / "ventoy-unknown"  # fallback - will fail gracefully later

def _find_ventoy_script(vdir: Path) -> Path:
    """Ventoy's own Ventoy2Disk.sh; falls back to the old modified
    YUMI2Disk.sh so an older hand-edited folder still works."""
    for name in ("Ventoy2Disk.sh", "YUMI2Disk.sh"):
        if (vdir / name).exists():
            return vdir / name
    return vdir / "Ventoy2Disk.sh"

VENTOY_DIR = _find_ventoy_dir(YUMI4LINUX)
YUMI2DISK  = _find_ventoy_script(VENTOY_DIR)   # name kept for older references
YUMIFILES  = BASE_DIR / "YUMI4Linux" / "YUMIFILES"

def _find_windows_ventoy_zip(tools_dir: Path) -> Optional[Path]:
    """Locate the bundled Ventoy-for-Windows zip directly, independent of any
    YUMI4Linux folder/version. YUMI4Linux is Linux-only payload (the Linux
    ventoy-<ver> binaries) and isn't otherwise touched on Windows, so
    tying the Windows zip lookup to a YUMI4Linux\\ventoy-<ver> folder name only
    forced bundling that whole (large) folder into Windows builds just to read
    a version string. Glob the actual file we use instead (newest version
    wins if more than one is present)."""
    matches = [m for m in tools_dir.glob("ventoy-*-windows.zip")]
    return max(matches, key=lambda m: (_ventoy_version_key(m.name), m.name)) if matches else None

IS_WINDOWS = platform.system() == "Windows"
IS_LINUX   = platform.system() == "Linux"


# ═════════════════════════════════════════════════════════════════════════
# SECTION 3: SETTINGS, PLATFORM & SUBPROCESS UTILITIES
# ═════════════════════════════════════════════════════════════════════════
# ── User settings (theme preference etc.) ───────────────────────────────────────
# Stored per-user (not in BASE_DIR) so it survives even when running the app
# straight off a read-only-mounted USB drive.
def _original_uid_gid() -> Optional[Tuple[int, int]]:
    """If this process is root because it was elevated from a normal user's
    session (via sudo or pkexec - see _relaunch_as_root_linux), return that
    user's (uid, gid). Used so config files we create while elevated can be
    handed back to the real user instead of staying root-owned, which would
    otherwise silently break settings persistence on the next unprivileged
    run. Returns None if not elevated (including a genuine root login,
    where there's no "original user" to hand anything back to)."""
    if IS_WINDOWS or os.geteuid() != 0:
        return None
    uid_s = os.environ.get("SUDO_UID") or os.environ.get("PKEXEC_UID")
    if not uid_s:
        return None
    try:
        uid = int(uid_s)
        gid_s = os.environ.get("SUDO_GID")
        if gid_s:
            gid = int(gid_s)
        else:
            import pwd
            gid = pwd.getpwuid(uid).pw_gid
        return uid, gid
    except Exception:
        return None


def _reclaim_ownership(path: Path) -> None:
    """Best-effort chown of path back to the pre-elevation user - see
    _original_uid_gid. No-op (not an error) if we're not elevated, or if
    the chown itself fails for any reason."""
    owner = _original_uid_gid()
    if owner:
        try:
            os.chown(path, *owner)
        except Exception:
            ignored()


def _real_user_home() -> Path:
    """Home folder of the person actually using the app. On Linux the app
    always re-launches itself as root (sudo/pkexec), and HOME / XDG_CONFIG_HOME
    then often point at /root - so settings would land in root's home instead
    of the user's. When elevated, look the original user up by uid instead."""
    owner = _original_uid_gid()
    if owner:
        try:
            import pwd
            return Path(pwd.getpwuid(owner[0]).pw_dir)
        except Exception:
            ignored()
    return Path.home()


def _user_data_dir() -> Path:
    if IS_WINDOWS:
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        d = Path(root) / "YUMI"
    else:
        if _original_uid_gid():
            root = str(_real_user_home() / ".config")   # ignore root's XDG_CONFIG_HOME
        else:
            root = os.environ.get("XDG_CONFIG_HOME") or str(_real_user_home() / ".config")
        d = Path(root) / "yumi"
    try:
        # Remember which folders don't exist yet: when elevated, mkdir()
        # creates them as root, and a root-owned ~/.config would break
        # every other app the real user runs. Hand each new one back.
        missing = [p for p in (d, *d.parents) if not p.exists()]
        d.mkdir(parents=True, exist_ok=True)
        for p in missing:
            _reclaim_ownership(p)
    except Exception:
        ignored()
    return d


# ── APP DATA (settings, logs, downloaded helpers, scratch space) ─────────
# Two modes:
#   - Normal (default): everything this app writes on its own behalf lives in
#     the per-user folder (%LOCALAPPDATA%\\YUMI, or ~/.config/yumi), and
#     scratch/staging uses the OS temp directory - which is usually a faster,
#     roomier disk than whatever the app itself was copied to.
#   - Portable: if a folder named "yumi_py_data" (or a file named
#     "portable.txt") sits next to the running executable, everything -
#     settings, log, downloads AND scratch space - lives in
#     <exe folder>/yumi_py_data instead, so the app can be run from any
#     machine from a USB drive without leaving anything in the host's user
#     profile. To go portable, just create that folder; delete it to go back.
# The folder is never created automatically, so a normal install leaves no
# clutter next to the exe (existing users who already have the folder simply
# stay portable).
def _portable_exe_dir() -> Path:
    """Directory containing the actual running executable/binary - not a
    temp extraction directory (PyInstaller's _MEIPASS, or a Nuitka onefile
    build's private per-process cache dir), which would vanish and start
    over empty on every single run, defeating the entire point of a
    portable settings/data folder. Mirrors _relaunch_cmd()'s handling of
    the same PyInstaller-vs-Nuitka-vs-unfrozen distinction (see that
    function's docstring for the full rationale, particularly why Nuitka
    onefile needs sys.argv[0] rather than sys.executable):
      - PyInstaller onefile: sys.executable IS the real, stable binary path.
      - Nuitka onefile: sys.argv[0] is Nuitka's own documented way to find
        "this onefile binary"; sys.executable is unreliable there.
      - Unfrozen (`python yumi_gui.py`): __file__ is the actual script
        location, so a dev checkout gets its data folder alongside the
        script instead of alongside whatever interpreter is running it.
    """
    nuitka_bin = os.environ.get("NUITKA_ONEFILE_BINARY")
    if nuitka_bin:
        return Path(nuitka_bin).resolve().parent
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    if "__compiled__" in globals() or getattr(sys, "__compiled__", False):
        return Path(sys.argv[0]).resolve().parent
    return Path(__file__).resolve().parent.parent


_PORTABLE_DATA_DIR_CACHE: Optional[Path] = None
_PORTABLE_MODE = False


def _portable_data_dir() -> Path:
    """Root folder for all of this app's own state (name kept for the many
    existing call sites). Portable mode (marker next to the exe, see the
    section comment above) -> <exe folder>/yumi_py_data; otherwise the
    per-user folder. If portable mode is requested but that folder isn't
    writable (Program Files without admin, a read-only ISO), falls back to the
    per-user folder so the app still runs. Cached after the first resolution
    so the writability probe only ever runs once per process."""
    global _PORTABLE_DATA_DIR_CACHE, _PORTABLE_MODE
    if _PORTABLE_DATA_DIR_CACHE is not None:
        return _PORTABLE_DATA_DIR_CACHE
    exe_dir = _portable_exe_dir()
    candidate = exe_dir / "yumi_py_data"
    wants_portable = candidate.is_dir() or (exe_dir / "portable.txt").is_file()
    if wants_portable:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_test"
            probe.write_text("")
            probe.unlink()
            _reclaim_ownership(candidate)   # created by root if portable.txt triggered it
            _PORTABLE_DATA_DIR_CACHE = candidate
            _PORTABLE_MODE = True
            return candidate
        except Exception:
            ignored()
    _PORTABLE_DATA_DIR_CACHE = _user_data_dir()
    return _PORTABLE_DATA_DIR_CACHE


SETTINGS_PATH = _portable_data_dir() / "yumi_settings.json"

# Portable mode only: redirects every tempfile.mkdtemp()/mkstemp() call in
# this file (VHD staging, ISO/casper extraction, PortableEMU staging,
# diskpart/signature scripts, etc.) into the portable folder instead of the OS
# temp directory - tempfile respects this global override for any call that
# doesn't pass its own dir=, so none of those call sites need to change. Worth
# knowing: staging for a large VHD/ISO then happens on whatever drive the app
# runs from - the tradeoff portability asks for. In normal mode the OS temp
# directory is left alone.
try:
    _portable_data_dir()
    if _PORTABLE_MODE:
        _portable_tmp_dir = _portable_data_dir() / "tmp"
        _portable_tmp_dir.mkdir(parents=True, exist_ok=True)
        tempfile.tempdir = str(_portable_tmp_dir)
except Exception:
    ignored()

# Errors the code deliberately carries on from (see errlog.py) are noted in
# errors.log in the app data folder.
try:
    _errlog_set_file(_portable_data_dir() / "errors.log", chown=_reclaim_ownership)
except Exception:
    pass

def load_settings() -> dict:
    if SETTINGS_PATH.exists():
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            ignored()
    return {}

def save_settings(**updates) -> None:
    """Merge `updates` into the on-disk settings file. Best-effort - a failed
    write (e.g. locked-down environment) shouldn't crash the app."""
    data = load_settings()
    data.update(updates)
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        _reclaim_ownership(SETTINGS_PATH)
    except Exception:
        ignored()

_SETTINGS = load_settings()

# ── Custom Ventoy boot-theme (saved default, applied to every drive) ───────────
# BUILD_NOTES: this section's image handling depends on Pillow (see the guarded
# import above). Add it to both Nuitka build scripts before shipping a build
# that exposes the image picker:
#   build-onefile.bat:              py -3.9 -m pip install --quiet --upgrade pillow
#   build-manylinux2014-inner.sh:   pip install --quiet --upgrade pillow
# Title/color-only customization has no such dependency.
#
# The stock theme.txt is a GRUB2 theme file (see
# YUMI4Linux/YUMIFILES/ventoy/theme/YUMI/theme.txt) - it points at a fixed
# 1024x768 background.png. Ventoy/GRUB2 doesn't rescale a mismatched image to
# fit, so anything we hand off to a drive has to already be exactly that size;
# we crop/resize on *upload* (once, in the settings dialog) rather than at
# every install.
CUSTOM_THEME_BG_W = 1024
CUSTOM_THEME_BG_H = 768
CUSTOM_THEME_BG_PATH = _portable_data_dir() / "custom_theme_background.png"

def get_custom_theme() -> Optional[dict]:
    """Returns the saved custom theme dict ({"title", "title_color",
    "has_image"}) or None if the user has never customized the boot theme
    (in which case every drive gets the stock YUMI theme unmodified)."""
    return _SETTINGS.get("custom_theme")

def save_custom_theme(title: Optional[str] = None,
                       title_color: Optional[str] = None,
                       image_path: Optional[Path] = None) -> None:
    """Merges into the saved custom theme. Passing image_path copies that
    file in (already cropped/resized by the settings dialog - see
    CustomThemeDialog) to CUSTOM_THEME_BG_PATH and records has_image=True.
    Only fields actually passed are changed; omit a field to leave it as-is."""
    current = dict(_SETTINGS.get("custom_theme") or {
        "title": "YUMI", "title_color": "#ffff00", "has_image": False,
    })
    if title is not None:
        current["title"] = title
    if title_color is not None:
        current["title_color"] = title_color
    if image_path is not None:
        shutil.copy2(str(image_path), str(CUSTOM_THEME_BG_PATH))
        _reclaim_ownership(CUSTOM_THEME_BG_PATH)
        current["has_image"] = True
    _SETTINGS["custom_theme"] = current
    save_settings(custom_theme=current)
    _invalidate_theme_cache()

def reset_custom_theme() -> None:
    """Removes the saved customization entirely - future installs go back
    to copying the stock YUMI theme untouched."""
    _SETTINGS.pop("custom_theme", None)
    save_settings(custom_theme=None)
    CUSTOM_THEME_BG_PATH.unlink(missing_ok=True)
    _invalidate_theme_cache()

# Built lazily the first time a drive is prepared after a theme change, then
# reused - rebuilding a full theme folder copy on every single Prepare would
# be wasted work when nothing's changed since the last install.
_THEME_CACHE_DIR: Optional[Path] = None

def _invalidate_theme_cache() -> None:
    global _THEME_CACHE_DIR
    _THEME_CACHE_DIR = None

def get_ventoy_theme_source_dir() -> Path:
    """Returns the ventoy/ folder that should be copied to a drive during
    Prepare - either the stock YUMIFILES/ventoy (no customization saved) or
    a cached copy with background.png swapped and theme.txt's title/color
    patched. Used identically by both the Windows and Linux prepare paths,
    so the theme.txt patching logic exists in exactly one place."""
    global _THEME_CACHE_DIR
    stock_dir = YUMIFILES / "ventoy"
    custom = get_custom_theme()
    if not custom:
        return stock_dir
    if _THEME_CACHE_DIR and _THEME_CACHE_DIR.exists():
        return _THEME_CACHE_DIR

    cache_dir = _portable_data_dir() / "theme_cache" / "ventoy"
    shutil.rmtree(cache_dir, ignore_errors=True)
    shutil.copytree(str(stock_dir), str(cache_dir))

    theme_txt = cache_dir / "theme" / "YUMI" / "theme.txt"
    try:
        text = theme_txt.read_text(encoding="utf-8")
        # Both fields are single-line `key: "value"` entries in the stock
        # file (see theme.txt) - replace the whole line rather than trying
        # to preserve whatever was there, so a previously-hand-edited value
        # doesn't survive as a stray duplicate.
        title = json.dumps(custom.get("title", "YUMI"))
        color = json.dumps(custom.get("title_color", "#ffff00"))
        text = re.sub(r'^title-text:\s*".*"$', f"title-text: {title}", text, flags=re.M)
        text = re.sub(r'^title-color:\s*".*"$', f"title-color: {color}", text, flags=re.M)
        theme_txt.write_text(text, encoding="utf-8")
    except Exception:
        ignored()  # fall back to stock title/color if the file didn't match expectations

    if custom.get("has_image") and CUSTOM_THEME_BG_PATH.exists():
        bg_dest = cache_dir / "theme" / "YUMI" / "background.png"
        try:
            shutil.copy2(str(CUSTOM_THEME_BG_PATH), str(bg_dest))
        except Exception:
            ignored()  # fall back to stock background.png if the copy failed

    _THEME_CACHE_DIR = cache_dir
    return cache_dir

def prepare_custom_theme_image(source_path: Path) -> Path:
    """Center-crops+resizes an arbitrary user image down to the fixed
    1024x768 the theme engine needs, writes it to a temp file, and returns
    that path (caller passes it to save_custom_theme's image_path param).
    Raises RuntimeError if Pillow isn't available."""
    if not _PIL_AVAILABLE:
        raise RuntimeError("Pillow is required for image customization but isn't installed.")
    img = Image.open(source_path).convert("RGB")
    src_w, src_h = img.size
    target_ratio = CUSTOM_THEME_BG_W / CUSTOM_THEME_BG_H
    src_ratio = src_w / src_h
    if src_ratio > target_ratio:
        # Source is wider than 4:3 - crop the sides
        new_w = int(src_h * target_ratio)
        x0 = (src_w - new_w) // 2
        img = img.crop((x0, 0, x0 + new_w, src_h))
    else:
        # Source is taller than 4:3 - crop top/bottom
        new_h = int(src_w / target_ratio)
        y0 = (src_h - new_h) // 2
        img = img.crop((0, y0, src_w, y0 + new_h))
    img = img.resize((CUSTOM_THEME_BG_W, CUSTOM_THEME_BG_H), Image.LANCZOS)
    tmp_path = Path(tempfile.mktemp(suffix=".png", prefix="yumi-theme-bg-"))
    img.save(tmp_path, "PNG")
    return tmp_path


def _set_windows_dpi_awareness() -> None:
    """Must run before the first Tk()/messagebox call. Without this,
    Windows treats the process as DPI-unaware and bitmap-stretches the
    whole app to fit the display's scale instead of letting Tk render
    natively at the higher resolution - blurry, and it also throws off
    what `tk scaling` reports later."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # per-monitor DPI aware
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()  # older Windows fallback
        except Exception:
            ignored()

# Self-hosted zip of the drive's PortableEMU\qemu-windows folder, offered as
# a download+extract when Test Boot can't find QEMU on Windows (see
# _find_qemu_binary / run_download_portableemu). Windows-only: Linux gets a
# package-manager install command instead, see _qemu_install_hint().
#
# NOTE: must use the ?cd_download= form, not /downloads/YUMI/<file> - the
# latter is yumiusb.com's "secure downloads" page (countdown timer, share
# buttons, etc.), which serves an HTML interstitial with a 200 status, not
# the file itself. download_to_file() has no way to know that isn't the
# real payload, so it happily saves the HTML page to disk and zipfile then
# fails with "File is not a zip file". The ?cd_download= endpoint returns
# the actual bytes with no client-side wait enforced server-side.
PORTABLEEMU_ZIP_URL = "https://yumiusb.com/?cd_download=YUMI/PortableEMU-qemu-windows.zip"

# ── Subprocess helpers (suppress console windows on Windows) ───────────────────
# On Windows, every subprocess.Popen/run/check_output must pass
# creationflags=CREATE_NO_WINDOW or a black cmd/PowerShell window will flash.
_WNOW = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0

# When frozen by PyInstaller (onefile or onedir), the bootloader points
# LD_LIBRARY_PATH at its own extracted/bundled libs directory so the frozen
# interpreter picks those up instead of the system's. It stashes whatever
# LD_LIBRARY_PATH was originally (possibly unset) in LD_LIBRARY_PATH_ORIG -
# but every subprocess we spawn still inherits the *bundled* value unless we
# restore it ourselves. That silently breaks external system tools like
# lsblk/udisksctl/mount (wrong libz/libtinfo/liblzma underneath them can
# make them exit non-zero or emit output our parsers choke on) - which is
# exactly why drive detection can work when run unfrozen but fail in the
# built binary. Only relevant on Linux; Windows subprocesses (wmic/
# PowerShell) aren't affected by this.
def _clean_subprocess_env() -> Optional[dict]:
    if IS_WINDOWS or not getattr(sys, "frozen", False):
        return None
    env = os.environ.copy()
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig:
        env["LD_LIBRARY_PATH"] = orig
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env

def _with_clean_env(kw: dict) -> dict:
    if "env" not in kw:
        clean = _clean_subprocess_env()
        if clean is not None:
            kw["env"] = clean
    return kw

def _popen(cmd, **kw) -> subprocess.Popen:
    """subprocess.Popen with CREATE_NO_WINDOW on Windows, sanitized LD_LIBRARY_PATH when frozen on Linux."""
    kw.setdefault("creationflags", _WNOW)
    kw = _with_clean_env(kw)
    return subprocess.Popen(cmd, **kw)

def _run(cmd, **kw) -> subprocess.CompletedProcess:
    """subprocess.run with CREATE_NO_WINDOW on Windows, sanitized LD_LIBRARY_PATH when frozen on Linux."""
    kw.setdefault("creationflags", _WNOW)
    kw = _with_clean_env(kw)
    return subprocess.run(cmd, **kw)

def _check_output(cmd, **kw) -> str:
    """subprocess.check_output with CREATE_NO_WINDOW on Windows, sanitized LD_LIBRARY_PATH when frozen on Linux."""
    kw.setdefault("creationflags", _WNOW)
    kw = _with_clean_env(kw)
    return subprocess.check_output(cmd, **kw)

def _uf(size: int) -> tuple:
    """Return a font tuple that renders Unicode symbols reliably cross-platform."""
    if IS_WINDOWS:
        return ("Segoe UI Emoji", size)
    return ("DejaVu Sans", size)

# ═════════════════════════════════════════════════════════════════════════
# SECTION 5: DISTRO CATALOG
# ═════════════════════════════════════════════════════════════════════════
# ── Load distros.json ──────────────────────────────────────────────────────────
def load_distros() -> Tuple[dict, list]:
    p = BASE_DIR / "distros.json"
    if p.exists():
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("categories", {}), data.get("distros", [])
    return {}, []

CATEGORIES, DISTROS = load_distros()

# Drag and drop of ISO files from Explorer / a file manager (see yumi_dragdrop.py).
# Optional: without it the Browse buttons work as before.
try:
    import yumi_dragdrop as dragdrop
except Exception:
    dragdrop = None

# ── Load iso_sources.json (separate from distros.json - see iso_resolver.py) ────
try:
    import iso_resolver
    # Share the app's CA-bundle-aware SSL context with the resolver (looked up when
    # called; _https_context is defined later in this module). Without it the -legacy build's
    # own OpenSSL has no usable CA path and every distro lookup fails certificate checks.
    iso_resolver.HTTPS_CONTEXT_FACTORY = lambda: _https_context()
except ImportError:
    iso_resolver = None

def load_iso_sources() -> dict:
    p = BASE_DIR / "iso_sources.json"
    if p.exists() and iso_resolver is not None:
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("entries", {})
    return {}

ISO_SOURCES = load_iso_sources()

_CATCH_ALL_RE = re.compile(r"^\*+(\.[a-z0-9]+)?$")

# Windows installer ISOs have no fixed naming, so their distros.json entries use a
# bare "*.iso" (fine for the Browse filter). For detecting a file's distro from its
# name those catch-alls are skipped; these name checks recognise the usual
# Microsoft / Media Creation Tool names instead ("Win11_24H2_English_x64.iso",
# "Windows10.iso", "en-us_windows_11_consumer_editions_...iso").
_WINDOWS_NAME_HINTS = (
    (re.compile(r"(^|[^a-z])win(dows)?[ _.-]*11([^0-9]|$)"), "Windows 11 Installer ISO"),
    (re.compile(r"(^|[^a-z])win(dows)?[ _.-]*10([^0-9]|$)"), "Windows 10 Installer ISO"),
)


def _is_catch_all(pattern: str) -> bool:
    """'*.iso', '*.img', '*' - a pattern that matches any file of a type and so
    says nothing about which distro a file is."""
    return bool(_CATCH_ALL_RE.match(pattern.strip().lower()))


_DISTRO_ALIASES = {
    "hbcd": "Hiren's BootCD PE",
    "strelec": "Sergei Strelec WinPE",
    "krd": "Kaspersky Rescue Disk (Antivirus Scanner)",
    "lmde": "Linux Mint Debian",
    "mt86": "Memtest86+ (Memory Testing Tool)",
    "ubcd": "Ultimate Boot CD (Diagnostics Tools) - BIOS ONLY",
    "riplinux": "Rip Linux (Recovery Distro) - BIOS ONLY",
}


def _distro_clean_slug(name: str) -> str:
    s = re.sub(r"\([^)]*\)", "", name or "")
    s = re.sub(r"\s*-\s*BIOS ONLY", "", s, flags=re.IGNORECASE)
    for suf in ("Installer ISO", "Enterprise", "Desktop", "LiveDisk", "Live"):
        s = re.sub(r"\b" + re.escape(suf) + r"\b", "", s, flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _pattern_stem_specificity(pat: str) -> int:
    """Count non-wildcard literal characters in a glob pattern's stem (ignoring
    the extension) so broad patterns like 'G*.iso' (1 literal char) never
    outrank specific patterns or distro-name token matches."""
    stem = Path(pat.strip().lower()).stem
    return len(re.sub(r"[*?\[\]]", "", stem))


def _match_distro_by_tokens(filename: str, category: str = "") -> Optional[dict]:
    """Match a filename to `DISTROS` by normalized distro name / alias tokens."""
    fname = Path(filename or "").name.lower()
    if not fname:
        return None
    cat_l = (category or "").strip().lower()
    norm_tokens = re.sub(r"[^a-z0-9]+", " ", Path(fname).stem).strip()
    token_set = set(norm_tokens.split())

    for alias_tok, target_name in _DISTRO_ALIASES.items():
        if alias_tok in token_set:
            for d in DISTROS:
                if d.get("name") == target_name:
                    return d

    best_tok: Optional[dict] = None
    best_tok_score: Optional[Tuple[int, int, int]] = None
    padded = f" {norm_tokens} "
    padded_compact = norm_tokens.replace(" ", "")
    for idx, d in enumerate(DISTROS):
        dname = d.get("name") or ""
        if dname in ("Windows 11 Installer ISO", "Windows 10 Installer ISO",
                     "Other Windows PE ISO", "Try an Unlisted ISO/IMG"):
            continue
        slug = _distro_clean_slug(dname)
        if not slug:
            continue
        compact = slug.replace(" ", "")
        if len(compact) < 3:
            continue
        if len(compact) == 3 and compact not in token_set:
            continue
        hit = (f" {slug} " in padded) or (len(compact) >= 5 and compact in padded_compact)
        if hit:
            same_cat = 1 if (cat_l and (d.get("cat") or "").lower() == cat_l) else 0
            score = (same_cat, len(compact), -idx)
            if best_tok_score is None or score > best_tok_score:
                best_tok_score = score
                best_tok = d
    return best_tok


def match_distro_by_filename(filename: str, category: str = "") -> Optional[dict]:
    """Return the best distros.json entry matching `filename` (optionally
    preferring `category`), or None if nothing matches.

    Catch-all patterns ('*.iso', '*.img') are skipped. Specific glob stems (>=3
    literal chars) are ranked by category affinity and stem length; Windows
    name hints and normalized distro-name tokens run before tiny wildcard stems
    (like 'G*.iso' or 'mx*.iso') so e.g. 'gparted.iso' matches GParted instead
    of GDATA Rescue CD."""
    fname = Path(filename or "").name.lower()
    if not fname:
        return None
    cat_l = (category or "").strip().lower()
    candidates = [fname]
    stem = Path(fname).stem
    if stem and Path(fname).suffix in (".vhdx", ".vhd", ".img", ".iso"):
        if not fname.endswith(".iso"):
            candidates.append(f"{stem}.iso")

    best_match: Optional[dict] = None
    best_score: Optional[Tuple[int, int, int]] = None
    weak_match: Optional[dict] = None
    weak_score: Optional[Tuple[int, int, int]] = None
    for idx, d in enumerate(DISTROS):
        same_cat = 1 if (cat_l and (d.get("cat") or "").lower() == cat_l) else 0
        for pat in d.get("pattern", "").split(";"):
            pat = pat.strip().lower()
            if not pat or _is_catch_all(pat):
                continue
            spec = _pattern_stem_specificity(pat)
            for cand in candidates:
                if fnmatch.fnmatch(cand, pat):
                    score = (same_cat, spec, -idx)
                    if spec >= 3:
                        if best_score is None or score > best_score:
                            best_score = score
                            best_match = d
                    else:
                        if weak_score is None or score > weak_score:
                            weak_score = score
                            weak_match = d
                    break
    if best_match is not None:
        return best_match

    if fname.endswith((".iso", ".vhd", ".vhdx")):
        for rx, name in _WINDOWS_NAME_HINTS:
            if rx.search(fname):
                for d in DISTROS:
                    if d.get("name") == name:
                        return d

    tok_match = _match_distro_by_tokens(filename, category=category)
    if tok_match is not None:
        return tok_match

    if weak_match is not None:
        # Only let 1-2 char globs like G*.iso match if the folder category agrees
        # (or no category is known and it isn't a G*.iso collision).
        weak_cat = (weak_match.get("cat") or "").lower()
        if not cat_l or weak_cat == cat_l:
            return weak_match
    return None


def match_distro_for_installed(filename: str, category: str = "",
                               recorded_distro: str = "") -> Optional[dict]:
    """Resolve an installed file on a YUMI drive to its `DISTROS` entry across
    all 132 distros:
      1. Exact recorded `distro_name` saved at install time (if still in DISTROS)
      2. Specificity-ranked pattern/Windows-hint/token match (`match_distro_by_filename`)
      3. Category catch-all fallback for Unlisted ISOs / Other Windows PE ISO"""
    if recorded_distro:
        rec_l = recorded_distro.strip().lower()
        for d in DISTROS:
            if (d.get("name") or "").lower() == rec_l:
                return d

    direct = match_distro_by_filename(filename, category=category)
    if direct is not None:
        return direct

    cat_l = (category or "").strip().lower()
    if cat_l == "unlisted isos":
        for d in DISTROS:
            if d.get("name") == "Try an Unlisted ISO/IMG":
                return d
    elif cat_l == "windows-pe":
        for d in DISTROS:
            if d.get("name") == "Other Windows PE ISO":
                return d
    return None


def sudo_script(script: str, q: queue.Queue,
                 line_callback: Optional[Callable[[str], None]] = None) -> int:
    """Write script to a temp file and run it with sudo/pkexec, streaming lines to q.

    Elevation strategy (Linux, non-root):
      1. Already root                 → run directly.
      2. sudo with cached credentials → sudo -E (passwordless, silent).
      3. pkexec available             → pkexec shows a native GUI auth dialog.
      4. sudo available, no cache     → prompt for password via a Tk dialog and
                                        feed it to sudo via stdin (-S flag).
      5. Nothing works               → error message with manual fallback hint.

    By default each output line is pushed to `q` as a plain {"type": "log"}
    message, same as always. Pass line_callback(line) for custom per-line
    handling (e.g. dd's "N bytes ... copied" progress lines) - it's called
    instead of the default log-push, and is expected to push whatever it
    wants to `q` itself.
    """
    def emit(line: str):
        if line_callback is not None:
            line_callback(line)
        else:
            q.put({"type": "log", "text": line})

    if IS_WINDOWS:
        q.put({"type": "error", "text": "sudo_script() is not supported on Windows."})
        return 1
    fd, tmp = tempfile.mkstemp(suffix=".sh", prefix="yumi-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/usr/bin/env bash\n")
            f.write(script)
        os.chmod(tmp, 0o700)

        if os.geteuid() == 0:
            # Already root - run directly.
            cmd = ["bash", tmp]
            proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, bufsize=1)
            for line in proc.stdout:
                emit(line.rstrip())
            proc.wait()
            return proc.returncode

        has_sudo   = bool(shutil.which("sudo"))
        has_pkexec = bool(shutil.which("pkexec"))

        # Try passwordless sudo first (cached credentials / NOPASSWD rule).
        if has_sudo:
            test = _run(["sudo", "-n", "true"], capture_output=True, timeout=3)
            if test.returncode == 0:
                cmd = ["sudo", "bash", tmp]
                proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, bufsize=1)
                for line in proc.stdout:
                    emit(line.rstrip())
                proc.wait()
                return proc.returncode

        # pkexec shows a native graphical auth dialog - no password handling needed.
        if has_pkexec:
            cmd = ["pkexec", "bash", tmp]
            proc = _popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, bufsize=1)
            for line in proc.stdout:
                emit(line.rstrip())
            proc.wait()
            return proc.returncode

        # sudo is available but needs a password - prompt via a Tk dialog.
        if has_sudo:
            # The dialog must run on the main thread; post a sentinel to the queue
            # so the GUI pump knows to call _ask_sudo_password and put the result
            # back. We use a threading.Event + shared list for the round-trip.
            pw_result: list = [None]
            pw_event = threading.Event()
            q.put({"type": "sudo_prompt", "result": pw_result, "event": pw_event})
            pw_event.wait(timeout=120)  # wait up to 2 min for user input
            password = pw_result[0]
            if password is None:
                q.put({"type": "error", "text": "Password prompt cancelled."})
                return 1
            # Feed password via stdin; sudo -S reads it, then runs the script.
            # Avoid -E so untrusted caller environment variables never reach root.
            proc = _popen(
                ["sudo", "-S", "bash", tmp],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )
            try:
                proc.stdin.write(password + "\n")
                proc.stdin.close()
            except BrokenPipeError:
                pass
            auth_failed = False
            for line in proc.stdout:
                stripped = line.rstrip()
                low_line = stripped.lower()
                if any(tok in low_line for tok in (
                    "sorry, try again",
                    "incorrect password",
                    "authentication failure",
                    "3 incorrect password attempts",
                )):
                    auth_failed = True
                # sudo echoes "[sudo] password for …" to stderr (merged here) -
                # suppress that line so it doesn't appear in the log panel.
                if low_line.startswith("[sudo]"):
                    continue
                emit(stripped)
            proc.wait()
            if proc.returncode != 0 and auth_failed:
                q.put({"type": "error", "text": "Incorrect password - operation cancelled."})
            return proc.returncode

        q.put({"type": "error",
               "text": "No sudo or pkexec found. Run: sudo ./yumi_py"})
        return 1
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            ignored()
OSIMG_DEFAULT_LABEL = "PLX-ROOT"


# Set by _https_context() on every call - not the exception itself (that's
# swallowed, same as before), just a short human-readable reason for
# whichever fallback tier ended up being used, so callers (download_to_file,
# _fetch_latest_version) can put *why* into their own error/log messages
# instead of the previous silent "except Exception: pass" that made this
# exact class of bug invisible - it degraded to the very same broken default
# context it was written to avoid, with nothing on stderr or in the app's
# own logs saying so.
_HTTPS_CONTEXT_DIAG = ""


def _https_context():
    """Build an SSL context with a CA bundle we can actually trust at runtime.

    Both Linux build scripts (build-onefile.sh, build-manylinux2014-inner.sh)
    compile Python from source, linked against the *build machine's* OpenSSL.
    That bakes in that machine's own default CA cert search path (e.g.
    /etc/ssl/certs on Ubuntu, a different path on the manylinux2014/CentOS-
    based container), which may not exist - or may exist but be empty of
    certs - on the end user's machine. That makes urlopen()'s default SSL
    context fail cert verification.

    Three tiers, each one only reached if the previous one didn't produce a
    usable context:

      1. certifi's bundled CA file (both build scripts add 'certifi' to
         their `uv pip install` line, and PyInstaller's --collect-data=certifi
         flag ships its cacert.pem). This is the one meant to carry the
         actual fix - if it's silently failing (missing from the frozen
         bundle, certifi.where() pointing at a path that didn't survive
         packaging, etc.) tier 2 is what stands between that failure and
         reproducing the original bug, so it's checked explicitly here
         rather than just letting the bare `import certifi` fail into the
         old broken default.
      2. A handful of well-known system CA bundle paths, checked directly on
         *this* (the end user's real) machine at runtime - not the build
         machine's baked-in OpenSSL default, which is a compile-time
         constant and may point somewhere that only ever existed inside the
         Docker build container.
      3. ssl.create_default_context() with no cafile - the original,
         possibly-broken behavior, as a last resort so a call site still
         gets *some* context object back rather than None.
    """
    global _HTTPS_CONTEXT_DIAG

    try:
        import certifi
        cafile = certifi.where()
        if cafile and os.path.isfile(cafile) and os.path.getsize(cafile) > 0:
            ctx = ssl.create_default_context(cafile=cafile)
            _HTTPS_CONTEXT_DIAG = f"certifi ({cafile})"
            return ctx
        _HTTPS_CONTEXT_DIAG = f"certifi imported but cafile unusable: {cafile!r}"
    except Exception as e:
        _HTTPS_CONTEXT_DIAG = f"certifi import/use failed: {e!r}"

    print(f"[_https_context] tier 1 (certifi) failed: {_HTTPS_CONTEXT_DIAG}", file=sys.stderr)

    for candidate in (
        "/etc/ssl/certs/ca-certificates.crt",  # Debian/Ubuntu/Mint
        "/etc/pki/tls/certs/ca-bundle.crt",    # RHEL/CentOS/Fedora
        "/etc/ssl/cert.pem",                   # Alpine, some others
        "/etc/ssl/ca-bundle.pem",              # openSUSE
        "/etc/pki/tls/cacert.pem",             # older RHEL-family
    ):
        if os.path.isfile(candidate):
            try:
                ctx = ssl.create_default_context(cafile=candidate)
                _HTTPS_CONTEXT_DIAG = f"system CA bundle ({candidate})"
                return ctx
            except Exception as e:
                print(f"[_https_context] tier 2 candidate {candidate} failed: {e!r}", file=sys.stderr)

    try:
        ctx = ssl.create_default_context()
        _HTTPS_CONTEXT_DIAG = "OpenSSL compiled-in default verify paths (no cafile found - likely to fail cert verification)"
        print(f"[_https_context] falling back to tier 3: {_HTTPS_CONTEXT_DIAG}", file=sys.stderr)
        return ctx
    except Exception as e:
        _HTTPS_CONTEXT_DIAG = f"create_default_context() itself raised: {e!r}"
        print(f"[_https_context] tier 3 failed too: {_HTTPS_CONTEXT_DIAG}", file=sys.stderr)
        return None


def _https_context_diag() -> str:
    """Which CA bundle the last _https_context() call settled on. A function,
    not the variable itself, so code in other modules always reads the
    current value (_https_context() reassigns it)."""
    return _HTTPS_CONTEXT_DIAG


# ── Windows admin helpers ──────────────────────────────────────────────────────
def _is_admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# Everything defined here, for yumi_gui's star import (names a failed
# optional import never bound are left out).
__all__ = [_n for _n in (
    'Callable',
    'Dict',
    'List',
    'Optional',
    'Set',
    'Tuple',
    'fnmatch',
    'hashlib',
    'json',
    'math',
    'os',
    'platform',
    'queue',
    're',
    'secrets',
    'shlex',
    'shutil',
    'ssl',
    'struct',
    'subprocess',
    'sys',
    'tarfile',
    'tempfile',
    'threading',
    'time',
    'urllib',
    'uuid',
    'zipfile',
    'Path',
    'unquote',
    'urlsplit',
    'BooleanVar',
    'END',
    'Entry',
    'IntVar',
    'Listbox',
    'PhotoImage',
    'Scrollbar',
    'StringVar',
    'Text',
    'Toplevel',
    'filedialog',
    'messagebox',
    'ttk',
    'tk',
    'Image',
    'ImageDraw',
    'ImageFilter',
    'ImageTk',
    '_PIL_AVAILABLE',
    '_get_base_dir',
    'BASE_DIR',
    'YUMI4LINUX',
    'PORTABLEEMU_DIR',
    '_ventoy_version_key',
    '_unpack_ventoy_tarball',
    '_find_ventoy_dir',
    '_find_ventoy_script',
    'VENTOY_DIR',
    'YUMI2DISK',
    'YUMIFILES',
    '_find_windows_ventoy_zip',
    'IS_WINDOWS',
    'IS_LINUX',
    '_original_uid_gid',
    '_reclaim_ownership',
    '_real_user_home',
    '_user_data_dir',
    '_portable_exe_dir',
    '_PORTABLE_DATA_DIR_CACHE',
    '_PORTABLE_MODE',
    '_portable_data_dir',
    'SETTINGS_PATH',
    '_portable_tmp_dir',
    'load_settings',
    'save_settings',
    '_SETTINGS',
    'CUSTOM_THEME_BG_W',
    'CUSTOM_THEME_BG_H',
    'CUSTOM_THEME_BG_PATH',
    'get_custom_theme',
    'save_custom_theme',
    'reset_custom_theme',
    '_THEME_CACHE_DIR',
    '_invalidate_theme_cache',
    'get_ventoy_theme_source_dir',
    'prepare_custom_theme_image',
    '_set_windows_dpi_awareness',
    'PORTABLEEMU_ZIP_URL',
    '_WNOW',
    '_clean_subprocess_env',
    '_with_clean_env',
    '_popen',
    '_run',
    '_check_output',
    '_uf',
    'load_distros',
    'CATEGORIES',
    'DISTROS',
    'dragdrop',
    'iso_resolver',
    'load_iso_sources',
    'ISO_SOURCES',
    '_CATCH_ALL_RE',
    '_WINDOWS_NAME_HINTS',
    '_is_catch_all',
    'match_distro_by_filename',
    'match_distro_for_installed',
    'sudo_script',
    'OSIMG_DEFAULT_LABEL',
    '_HTTPS_CONTEXT_DIAG',
    '_https_context',
    '_https_context_diag',
    '_is_admin',
) if _n in globals()]
