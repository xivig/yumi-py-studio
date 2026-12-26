"""GitHub Releases update checking, SHA-256 verification, and safe self-update helpers."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Optional

from yumi.config.paths import (
    APP_VERSION,
    IS_LINUX,
    IS_WINDOWS,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_URL,
)
from yumi_engine.core import _WNOW, _https_context

MAX_UPDATE_BYTES = 256 * 1024 * 1024  # 256 MiB hard cap on downloaded release binary
MAX_CHECKSUM_BYTES = 256 * 1024       # 256 KiB cap on SHA256SUMS.txt / release JSON

_ALLOWED_UPDATE_HOSTS = {
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "yumiusb.com",
}


class _SafeUpdateRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block redirect downgrades and redirects to unallowlisted hosts."""

    def __init__(self, allow_loopback_http: bool = False):
        self.allow_loopback_http = bool(allow_loopback_http)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_allowed_update_url(newurl, allow_loopback_http=self.allow_loopback_http):
            raise urllib.error.HTTPError(
                req.full_url, code, f"Blocked redirect to untrusted update URL: {newurl}", headers, fp
            )
        old_scheme = (urllib.parse.urlparse(req.full_url).scheme or "").lower()
        new_scheme = (urllib.parse.urlparse(newurl).scheme or "").lower()
        if old_scheme == "https" and new_scheme != "https":
            raise urllib.error.HTTPError(
                req.full_url, code, "Blocked insecure HTTPS-to-HTTP redirect downgrade", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_update_url(req, timeout: int, ctx, allow_loopback_http: bool = False):
    handlers = [_SafeUpdateRedirectHandler(allow_loopback_http=allow_loopback_http)]
    host = (urllib.parse.urlparse(req.full_url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        # Never route loopback requests (e.g. local test servers) through HTTP_PROXY.
        handlers.append(urllib.request.ProxyHandler({}))
    if ctx is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def parse_version(v: str) -> tuple:
    """Turn 'v1.10.2' or '1.10.2' into (1, 10, 2) for numeric comparison."""
    s = str(v or "").strip()
    if s.lower().startswith("v"):
        s = s[1:].strip()
    parts = re.split(r"[._-]", s)
    out = []
    for p in parts:
        if p.isdigit():
            out.append(int(p))
        else:
            break
    return tuple(out)


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    """Return True when *candidate* represents a strictly newer version than *current*."""
    c_t = parse_version(candidate)
    cur_t = parse_version(current)
    return bool(c_t and cur_t and c_t > cur_t)


def is_allowed_update_url(url: str, allow_loopback_http: bool = False) -> bool:
    """Validate that an update URL uses HTTPS on an expected host."""
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https":
        if host in _ALLOWED_UPDATE_HOSTS or host.endswith(".yumiusb.com"):
            return True
        return allow_loopback_http and host in ("127.0.0.1", "localhost")
    if allow_loopback_http and parsed.scheme == "http" and host in ("127.0.0.1", "localhost"):
        return True
    return False


def parse_sha256_manifest(text: str, asset_name: str) -> str:
    """Extract the lowercase 64-hex SHA-256 digest matching *asset_name* from SHA256SUMS.txt."""
    target = Path(str(asset_name or "")).name
    if not target:
        return ""
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)$", line)
        if not m:
            continue
        digest, fname = m.group(1).lower(), Path(m.group(2).strip()).name
        if fname == target:
            return digest
    return ""


def _select_platform_asset(assets: list, version: str, is_windows: bool = IS_WINDOWS, is_linux: bool = IS_LINUX) -> dict:
    """Choose the best matching binary asset dict and SHA256SUMS asset from release JSON."""
    bin_asset: Optional[dict] = None
    checksum_asset: Optional[dict] = None
    ver_clean = str(version or "").lstrip("vV")
    for a in assets or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        low = name.lower()
        if low == "sha256sums.txt":
            checksum_asset = a
            continue
        if is_windows:
            if low.endswith(".exe") and (ver_clean in low or low.startswith("yumi_py")):
                bin_asset = a
        elif is_linux:
            if low.startswith("yumi_py") and not any(
                low.endswith(ext) for ext in (".exe", ".txt", ".sha256", ".sig", ".asc", ".zip", ".tar.gz")
            ):
                if "legacy" not in low or bin_asset is None:
                    bin_asset = a
    return {
        "asset_name": str((bin_asset or {}).get("name") or ""),
        "asset_url": str((bin_asset or {}).get("browser_download_url") or ""),
        "asset_size": int((bin_asset or {}).get("size") or 0),
        "checksum_url": str((checksum_asset or {}).get("browser_download_url") or ""),
    }


def fetch_latest_release(
    timeout: int = 8,
    check_url: str = UPDATE_CHECK_URL,
    is_windows: bool = IS_WINDOWS,
    is_linux: bool = IS_LINUX,
    allow_loopback_http: bool = False,
) -> Optional[Dict[str, object]]:
    """Query *check_url* (GitHub Releases API JSON or plain-text fallback) for latest release info."""
    try:
        if not is_allowed_update_url(check_url, allow_loopback_http=allow_loopback_http):
            return None
        req = urllib.request.Request(
            check_url,
            headers={
                "User-Agent": f"YUMI-Py-Studio/{APP_VERSION}",
                "Accept": "application/vnd.github+json, text/plain",
            },
        )
        ctx = _https_context()
        with _open_update_url(req, timeout=timeout, ctx=ctx, allow_loopback_http=allow_loopback_http) as resp:
            raw = resp.read(MAX_CHECKSUM_BYTES + 1)
        if len(raw) > MAX_CHECKSUM_BYTES:
            return None
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            return None

        if text.startswith("{"):
            data = json.loads(text)
            if data.get("draft") or data.get("prerelease"):
                return None
            tag = str(data.get("tag_name") or "").strip()
            version = tag[1:] if tag.lower().startswith("v") else tag
            if not parse_version(version):
                return None
            html_url = str(data.get("html_url") or UPDATE_DOWNLOAD_URL).strip()
            notes = str(data.get("body") or "").strip()
            sel = _select_platform_asset(data.get("assets") or [], version, is_windows=is_windows, is_linux=is_linux)
            return {
                "version": version,
                "tag": tag or f"v{version}",
                "html_url": html_url,
                "notes": notes,
                **sel,
            }

        first_line = text.splitlines()[0].strip()
        version = first_line[1:] if first_line.lower().startswith("v") else first_line
        if not parse_version(version):
            return None
        return {
            "version": version,
            "tag": first_line,
            "html_url": UPDATE_DOWNLOAD_URL,
            "notes": "",
            "asset_name": "",
            "asset_url": "",
            "asset_size": 0,
            "checksum_url": "",
        }
    except Exception:
        return None


def current_packaged_executable() -> Optional[Path]:
    """Return Path to the current frozen/Nuitka executable if packaged, else None (source checkout)."""
    is_nuitka = "__compiled__" in globals() or bool(getattr(sys, "__nuitka_binary_dir", ""))
    is_frozen = bool(getattr(sys, "frozen", False)) or is_nuitka
    if not is_frozen:
        return None
    try:
        return Path(sys.executable).resolve()
    except Exception:
        return Path(sys.executable)


def _validate_binary_header(path: Path, is_windows: bool = IS_WINDOWS) -> None:
    """Verify downloaded executable starts with PE ('MZ') or ELF magic and is not HTML."""
    head = path.read_bytes()[:64] if path.exists() else b""
    low = head.lstrip().lower()
    if low.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"{")):
        raise RuntimeError("Downloaded payload appears to be an HTML/JSON response rather than an executable.")
    if is_windows and not head.startswith(b"MZ"):
        raise RuntimeError("Downloaded Windows update is missing a valid PE executable header.")
    if not is_windows and not head.startswith(b"\x7fELF"):
        raise RuntimeError("Downloaded Linux update is missing a valid ELF executable header.")


def download_verified_update(
    release_info: Dict[str, object],
    dest_dir: Optional[Path] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    is_windows: bool = IS_WINDOWS,
    allow_loopback_http: bool = False,
    require_checksum: bool = True,
) -> Dict[str, object]:
    """Download the platform binary from *release_info* and verify SHA-256 via SHA256SUMS.txt."""
    asset_url = str(release_info.get("asset_url") or "").strip()
    asset_name = Path(str(release_info.get("asset_name") or "")).name
    checksum_url = str(release_info.get("checksum_url") or "").strip()
    if not asset_url or not asset_name:
        raise RuntimeError("This release has no downloadable binary asset for the current platform.")
    if not is_allowed_update_url(asset_url, allow_loopback_http=allow_loopback_http):
        raise RuntimeError(f"Blocked untrusted update download URL: {asset_url}")

    ctx = _https_context()
    expected_sha256 = str(release_info.get("sha256") or "").strip().lower()
    if not expected_sha256 and checksum_url:
        if not is_allowed_update_url(checksum_url, allow_loopback_http=allow_loopback_http):
            raise RuntimeError(f"Blocked untrusted checksum URL: {checksum_url}")
        req_sum = urllib.request.Request(checksum_url, headers={"User-Agent": f"YUMI-Py-Studio/{APP_VERSION}"})
        with _open_update_url(req_sum, timeout=15, ctx=ctx, allow_loopback_http=allow_loopback_http) as rsum:
            raw_sum = rsum.read(MAX_CHECKSUM_BYTES + 1)
        if len(raw_sum) > MAX_CHECKSUM_BYTES:
            raise RuntimeError("SHA256SUMS.txt exceeds safety size limit.")
        expected_sha256 = parse_sha256_manifest(raw_sum.decode("utf-8", errors="replace"), asset_name)

    if require_checksum and not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise RuntimeError(f"Release did not provide a valid SHA-256 checksum for {asset_name}.")

    target_dir = Path(dest_dir) if dest_dir else Path(tempfile.mkdtemp(prefix="yumi-update-"))
    target_dir.mkdir(parents=True, exist_ok=True)
    staged_path = target_dir / f".{asset_name}.download"
    final_path = target_dir / asset_name

    req_bin = urllib.request.Request(asset_url, headers={"User-Agent": f"YUMI-Py-Studio/{APP_VERSION}"})
    hasher = hashlib.sha256()
    received = 0
    try:
        with _open_update_url(req_bin, timeout=60, ctx=ctx, allow_loopback_http=allow_loopback_http) as resp:
            cl_raw = resp.headers.get("Content-Length") or "0"
            try:
                total = int(cl_raw)
            except ValueError:
                total = int(release_info.get("asset_size") or 0)
            if total > MAX_UPDATE_BYTES:
                raise RuntimeError(f"Update exceeds maximum allowed size ({MAX_UPDATE_BYTES} bytes).")
            with open(staged_path, "wb") as out:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > MAX_UPDATE_BYTES:
                        raise RuntimeError("Update download exceeded maximum allowed size.")
                    out.write(chunk)
                    hasher.update(chunk)
                    if progress_cb is not None:
                        progress_cb(received, max(total, received))

        actual_sha256 = hasher.hexdigest().lower()
        if expected_sha256 and not hmac.compare_digest(actual_sha256, expected_sha256):
            raise RuntimeError(
                f"SHA-256 verification failed for {asset_name} "
                f"(expected {expected_sha256[:12]}..., got {actual_sha256[:12]}...)."
            )
        _validate_binary_header(staged_path, is_windows=is_windows)
        if not is_windows:
            os.chmod(staged_path, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
        os.replace(staged_path, final_path)
    except Exception:
        try:
            staged_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise

    return {
        "path": final_path,
        "sha256": actual_sha256,
        "verified": bool(expected_sha256),
        "bytes": received,
    }


def apply_downloaded_update(
    downloaded_path: Path,
    target_exe: Optional[Path] = None,
    relaunch: bool = True,
    is_windows: bool = IS_WINDOWS,
) -> Dict[str, object]:
    """Install a verified update executable over *target_exe* (or prepare relaunch)."""
    src = Path(downloaded_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Update binary not found: {src}")

    pkg_exe = Path(target_exe).resolve() if target_exe else current_packaged_executable()
    if pkg_exe is None:
        return {"mode": "downloaded_only", "path": str(src), "restarting": False}

    if is_windows:
        dest = pkg_exe.parent / src.name
        if dest.resolve() != src:
            shutil.copy2(src, dest)
        if relaunch:
            env = dict(os.environ)
            env["YUMI_UPD_PID"] = str(os.getpid())
            env["YUMI_UPD_EXE"] = str(dest)
            ps_cmd = (
                "try { Wait-Process -Id ([int]$env:YUMI_UPD_PID) -Timeout 20 -ErrorAction SilentlyContinue } catch {}; "
                "Start-Sleep -Milliseconds 300; "
                "Start-Process -FilePath $env:YUMI_UPD_EXE"
            )
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_WNOW,
            )
        return {"mode": "windows_launch_new", "path": str(dest), "restarting": bool(relaunch)}

    # POSIX / Linux: atomic rename over the running executable is supported directly
    os.chmod(src, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    backup = pkg_exe.with_name(f".{pkg_exe.name}.bak")
    staged_same_fs = pkg_exe.with_name(f".{pkg_exe.name}.new")
    shutil.copy2(src, staged_same_fs)
    os.chmod(staged_same_fs, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    if pkg_exe.exists():
        shutil.copy2(pkg_exe, backup)
    os.replace(staged_same_fs, pkg_exe)
    # Retain backup until caller/next successful start confirms the new binary is healthy.
    if relaunch:
        env = dict(os.environ)
        for k in ("LD_LIBRARY_PATH", "TCL_LIBRARY", "TK_LIBRARY", "_MEIPASS2"):
            env.pop(k, None)
        subprocess.Popen([str(pkg_exe)], env=env, start_new_session=True)
    return {"mode": "linux_atomic_replace", "path": str(pkg_exe), "restarting": bool(relaunch)}


__all__ = [
    "MAX_UPDATE_BYTES",
    "apply_downloaded_update",
    "current_packaged_executable",
    "download_verified_update",
    "fetch_latest_release",
    "is_allowed_update_url",
    "is_newer_version",
    "parse_sha256_manifest",
    "parse_version",
]
