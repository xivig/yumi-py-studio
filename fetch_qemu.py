#!/usr/bin/env python3
"""
PortableEMU (QEMU for Windows) setup helper for YUMI Py.

    fetch_qemu.py [--root DIR] [--drive PATH] [--check]

Downloads the official PortableEMU-qemu-windows.zip package and installs it into
PortableEMU/qemu-windows/ inside the repository root (or onto a selected USB
drive if --drive is provided) so QEMU Live Test and Install-to-VM work
immediately without a system-wide QEMU installation.
"""
import argparse
import hashlib
import hmac
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Optional

PORTABLEEMU_ZIP_URL = "https://yumiusb.com/?cd_download=YUMI/PortableEMU-qemu-windows.zip"
PORTABLEEMU_SHA256_URL = "https://yumiusb.com/?cd_download=YUMI/PortableEMU-qemu-windows.zip.sha256"
UA = {"User-Agent": "yumi-py-qemu/1.0"}

MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024       # 512 MiB cap for PortableEMU zip
MAX_UNCOMPRESSED_BYTES = 1536 * 1024 * 1024  # 1.5 GiB uncompressed zip-bomb cap

ALLOWED_QEMU_EXES = frozenset({
    "qemu-system-x86_64.exe",
    "qemu-system-x86_64w.exe",
    "qemu-system-i386.exe",
    "qemu-system-i386w.exe",
    "qemu-img.exe",
    "qemu-io.exe",
    "qemu-nbd.exe",
    "qemu-edid.exe",
    "qemu-ga.exe",
    "qemu-pr-helper.exe",
    "qemu-storage-daemon.exe",
})

DISALLOWED_ARCHIVE_EXTS = frozenset({
    ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe",
    ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp", ".scr",
    ".pif", ".hta", ".cpl", ".reg", ".com", ".lnk",
    ".pyd", ".sys", ".drv", ".ocx",
})

class _SafeQemuRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block redirect downgrades from HTTPS to HTTP or non-HTTP(S) schemes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_scheme = (urllib.parse.urlparse(req.full_url).scheme or "").lower()
        new_scheme = (urllib.parse.urlparse(newurl).scheme or "").lower()
        if new_scheme not in ("http", "https"):
            raise urllib.error.HTTPError(req.full_url, code, f"Blocked disallowed redirect scheme: {new_scheme!r}", headers, fp)
        if old_scheme == "https" and new_scheme != "https":
            raise urllib.error.HTTPError(req.full_url, code, "Blocked insecure HTTPS-to-HTTP redirect downgrade", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url_safe(req, timeout: int = 60):
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        return urllib.request.urlopen(req, timeout=timeout)
    return urllib.request.build_opener(_SafeQemuRedirectHandler()).open(req, timeout=timeout)

# Top-level helper files shipped in the upstream PortableEMU bundle outside
# qemu-windows/. Recognized so the official PortableEMU-qemu-windows.zip passes
# validation while scripts/unexpected executables anywhere else (and all of them
# inside qemu-windows/) remain rejected.
ALLOWED_BUNDLE_HELPER_PATHS = frozenset({
    "portableemu/run-emu.cmd",
    "portableemu/usbdriveinfo.exe",
})

_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")


class IntegrityError(RuntimeError):
    """Raised when archive integrity, size, contents, or signature verification fails."""


def find_existing_qemu(root: Path) -> Optional[Path]:
    """Return an already-available qemu-system-x86_64 binary, if any."""
    exe = "qemu-system-x86_64.exe" if os.name == "nt" else "qemu-system-x86_64"
    on_path = shutil.which(exe)
    if on_path:
        return Path(on_path)
    subdir = "qemu-windows" if os.name == "nt" else "qemu-linux"
    local = root / "PortableEMU" / subdir / exe
    if local.is_file():
        return local
    if os.name == "nt":
        for base in (
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("LOCALAPPDATA"),
        ):
            if not base:
                continue
            for rel in (Path("qemu") / exe, Path("Programs") / "qemu" / exe):
                cand = Path(base) / rel
                if cand.is_file():
                    return cand
    return None


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sha256_text(text: str) -> Optional[str]:
    m = _SHA256_RE.search(text or "")
    return m.group(1).lower() if m else None


def resolve_expected_sha256(url: str = PORTABLEEMU_ZIP_URL,
                            expected_sha256: Optional[str] = None,
                            sha256_url: Optional[str] = None) -> Optional[str]:
    if expected_sha256:
        parsed = parse_sha256_text(expected_sha256)
        if not parsed:
            raise IntegrityError(f"Invalid SHA-256 digest format: {expected_sha256!r}")
        return parsed
    env_sha = os.environ.get("YUMI_PORTABLEEMU_SHA256", "").strip()
    if env_sha:
        parsed = parse_sha256_text(env_sha)
        if not parsed:
            raise IntegrityError("YUMI_PORTABLEEMU_SHA256 is set but not a valid 64-hex SHA-256 digest.")
        return parsed
    probe_url = sha256_url
    if not probe_url and url == PORTABLEEMU_ZIP_URL:
        probe_url = PORTABLEEMU_SHA256_URL
    if probe_url:
        try:
            req = urllib.request.Request(probe_url, headers=UA)
            with _open_url_safe(req, timeout=15) as resp:
                raw = resp.read(4096).decode("utf-8", errors="ignore")
            parsed = parse_sha256_text(raw)
            if parsed:
                return parsed
        except Exception:
            return None
    return None


def verify_sha256(path: Path, expected_sha256: Optional[str], *,
                  allow_unverified: bool = False) -> str:
    actual = compute_sha256(path)
    if expected_sha256:
        expected = parse_sha256_text(expected_sha256)
        if not expected:
            raise IntegrityError(f"Invalid expected SHA-256 digest: {expected_sha256!r}")
        if not hmac.compare_digest(actual.lower(), expected):
            raise IntegrityError(
                f"SHA-256 mismatch for {path.name}: expected {expected}, got {actual}"
            )
        return actual
    if allow_unverified or os.environ.get("YUMI_ALLOW_UNVERIFIED_QEMU") == "1":
        return actual
    raise IntegrityError(
        "No trusted SHA-256 checksum is available for PortableEMU. "
        "Supply --sha256 / YUMI_PORTABLEEMU_SHA256, or pass --allow-unverified to override."
    )


def verify_authenticode_signature(exe_path: Path) -> tuple[bool, str, str]:
    """Verify Windows Authenticode signature on *exe_path* when running on Windows.

    Returns ``(ok_to_proceed, status, signer_subject)``.
    If a signature exists and is invalid/tampered (e.g. HashMismatch), returns ``False``.
    If unsigned or non-Windows, returns ``(True, "NotSigned"/"Skipped", "")`` so the
    caller still relies on mandatory SHA-256 verification.
    """
    if not exe_path.is_file():
        return False, "MissingFile", ""
    if os.name != "nt":
        return True, "SkippedNonWindows", ""
    ps_exe = shutil.which("powershell") or shutil.which("pwsh")
    if not ps_exe:
        return True, "PowerShellUnavailable", ""
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath $env:YUMI_SIG_TARGET; "
        "[pscustomobject]@{Status=$s.Status.ToString();"
        "Signer=if($s.SignerCertificate){$s.SignerCertificate.Subject}else{''}} | "
        "ConvertTo-Json -Compress"
    )
    env = dict(os.environ, YUMI_SIG_TARGET=str(exe_path))
    try:
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=15, env=env,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return False, "CheckError", ""
        data = json.loads(proc.stdout.strip())
        status = str(data.get("Status") or "Unknown")
        signer = str(data.get("Signer") or "")
        if status == "Valid":
            return True, status, signer
        if status == "NotSigned":
            return True, status, ""
        # Any broken signature (HashMismatch, UnknownError on tampered sig, NotTrusted) fails closed.
        return False, status, signer
    except Exception:
        return False, "CheckError", ""


def validate_qemu_zip_archive(
    zip_path: Path,
    *,
    required_exe: str = "qemu-system-x86_64.exe",
    allowed_exes: frozenset[str] = ALLOWED_QEMU_EXES,
    allowed_bundle_helpers: frozenset[str] = ALLOWED_BUNDLE_HELPER_PATHS,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> list[zipfile.ZipInfo]:
    """Inspect *zip_path* members BEFORE extraction, rejecting path traversal,
    symlinks, zip bombs, scripts, and unexpected executables."""
    if not zipfile.is_zipfile(zip_path):
        raise IntegrityError(f"File {zip_path.name} is not a valid ZIP archive.")

    total_size = 0
    saw_required = False
    infos: list[zipfile.ZipInfo] = []
    with zipfile.ZipFile(zip_path) as zf:
        bad_entry = zf.testzip()
        if bad_entry is not None:
            raise IntegrityError(f"Corrupt ZIP entry in {zip_path.name}: {bad_entry!r}")
        for info in zf.infolist():
            name = info.filename
            if not name or "\x00" in name:
                raise IntegrityError(f"Invalid archive member name: {name!r}")
            # Reject backslashes/drive letters, embedded ':' (ADS), and rooted paths before normalization
            if "\\" in name or ":" in name or name.startswith("/"):
                raise IntegrityError(f"Unsafe rooted, ADS, or backslash path in archive: {name!r}")
            parts = PurePosixPath(name).parts
            if any(p in ("..", "") for p in parts):
                # Allow trailing slash on directory entries only; posixpath rejects '..'
                clean = posixpath.normpath(name.rstrip("/"))
                if name.endswith("/"):
                    parts_check = PurePosixPath(clean).parts
                else:
                    parts_check = PurePosixPath(name).parts
                if any(p == ".." for p in parts_check):
                    raise IntegrityError(f"Path traversal member in archive: {name!r}")
            else:
                if ".." in PurePosixPath(name).parts:
                    raise IntegrityError(f"Path traversal member in archive: {name!r}")

            mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(mode):
                raise IntegrityError(f"Symlink member rejected in archive: {name!r}")

            if not info.is_dir():
                if info.file_size < 0:
                    raise IntegrityError(f"Negative file size for member {name!r}")
                total_size += info.file_size
                if total_size > max_uncompressed_bytes:
                    raise IntegrityError(
                        f"Archive uncompressed size exceeds {max_uncompressed_bytes} bytes limit."
                    )
                base_lower = PurePosixPath(name).name.lower()
                ext = Path(base_lower).suffix
                rel_lower = posixpath.normpath(name).lower()
                is_known_bundle_helper = rel_lower in allowed_bundle_helpers
                if ext in DISALLOWED_ARCHIVE_EXTS and not is_known_bundle_helper:
                    raise IntegrityError(f"Unexpected script/installer file in QEMU archive: {name!r}")
                if ext == ".exe" and base_lower not in allowed_exes and not is_known_bundle_helper:
                    raise IntegrityError(f"Unexpected executable in QEMU archive: {name!r}")
                if base_lower == required_exe.lower():
                    saw_required = True
            infos.append(info)

    if not saw_required:
        raise IntegrityError(f"{required_exe} was not found inside the downloaded archive.")
    return infos


def _extract_validated_zip(zip_path: Path, extract_dir: Path) -> None:
    validate_qemu_zip_archive(zip_path)
    extract_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = extract_dir.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        extract_members: list[zipfile.ZipInfo] = []
        for info in zf.infolist():
            target = (extract_dir / info.filename).resolve()
            try:
                target.relative_to(root_resolved)
            except ValueError as exc:
                raise IntegrityError(f"Archive path escapes extraction directory: {info.filename!r}") from exc
            if not info.is_dir() and posixpath.normpath(info.filename).lower() in ALLOWED_BUNDLE_HELPER_PATHS:
                continue
            extract_members.append(info)
        zf.extractall(extract_dir, members=extract_members)


def atomic_install_dir(src_dir: Path, dest: Path, required_file: str = "qemu-system-x86_64.exe") -> Path:
    """Atomically install *src_dir* to *dest*, keeping previous installation intact
    until the new staging copy passes verification."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = dest.parent / f".{dest.name}.staging-{os.getpid()}"
    backup = dest.parent / f".{dest.name}.bak-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    try:
        shutil.copytree(src_dir, staging)
        if not (staging / required_file).is_file():
            raise IntegrityError(f"Staged installation missing {required_file}")
        had_existing = dest.exists()
        if had_existing:
            shutil.move(str(dest), str(backup))
        try:
            shutil.move(str(staging), str(dest))
            installed_exe = dest / required_file
            if not installed_exe.is_file():
                raise IntegrityError(f"Installed destination missing {required_file}")
        except Exception:
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            if backup.exists():
                shutil.move(str(backup), str(dest))
            raise
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        return dest / required_file
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def install_portableemu(
    target_root: Path,
    url: str = PORTABLEEMU_ZIP_URL,
    *,
    expected_sha256: Optional[str] = None,
    sha256_url: Optional[str] = None,
    allow_unverified: bool = False,
    max_download_bytes: int = MAX_DOWNLOAD_BYTES,
    force: bool = False,
) -> Path:
    """Download PortableEMU-qemu-windows.zip, verify integrity and contents,
    and atomically install into `target_root / PortableEMU / qemu-windows`."""
    target_root = target_root.resolve()
    dest = target_root / "PortableEMU" / "qemu-windows"
    exe_name = "qemu-system-x86_64.exe"
    if not force and (dest / exe_name).is_file():
        print(f"PortableEMU already installed at {dest}")
        return dest / exe_name

    resolved_sha = resolve_expected_sha256(url, expected_sha256=expected_sha256, sha256_url=sha256_url)
    if not resolved_sha and not (allow_unverified or os.environ.get("YUMI_ALLOW_UNVERIFIED_QEMU") == "1"):
        raise IntegrityError(
            "No trusted SHA-256 checksum is available for PortableEMU. "
            "Supply --sha256 / YUMI_PORTABLEEMU_SHA256, or pass --allow-unverified to override."
        )

    tmp_dir = Path(tempfile.mkdtemp(prefix="yumi-qemu-"))
    tmp_zip = tmp_dir / "PortableEMU-qemu-windows.zip.part"
    try:
        print(f"Downloading {url} ...")
        req = urllib.request.Request(url, headers=UA)
        with _open_url_safe(req, timeout=120) as resp, open(tmp_zip, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            if total and total > max_download_bytes:
                raise IntegrityError(
                    f"Download size ({total} bytes) exceeds maximum allowed ({max_download_bytes} bytes)."
                )
            done = 0
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                done += len(chunk)
                if done > max_download_bytes:
                    raise IntegrityError(
                        f"Download aborted: exceeded maximum size of {max_download_bytes} bytes."
                    )
                out.write(chunk)
                if total:
                    pct = done * 100 // total
                    print(f"\r  PortableEMU-qemu-windows.zip: {pct}% ({done >> 20}/{total >> 20} MB)",
                          end="", flush=True)
        print()

        actual_sha = verify_sha256(tmp_zip, resolved_sha, allow_unverified=allow_unverified)
        if resolved_sha:
            print(f"Verified SHA-256: {actual_sha}")
        else:
            print(f"WARNING: Installing PortableEMU without SHA-256 checksum (allow_unverified=True); sha256={actual_sha}")

        extract_dir = tmp_dir / "extracted"
        print("Validating and extracting PortableEMU archive ...")
        _extract_validated_zip(tmp_zip, extract_dir)

        matches = list(extract_dir.rglob(exe_name))
        if not matches:
            raise IntegrityError(f"{exe_name} was not found inside the downloaded archive.")

        sig_ok, sig_status, sig_signer = verify_authenticode_signature(matches[0])
        if not sig_ok:
            raise IntegrityError(
                f"Publisher signature verification failed for {exe_name}: {sig_status} ({sig_signer})"
            )

        src_dir = matches[0].parent
        installed_exe = atomic_install_dir(src_dir, dest, required_file=exe_name)
        print(f"Installed QEMU to {installed_exe}")
        return installed_exe
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch and install PortableEMU (QEMU) for YUMI Py.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent,
                        help="Repository root directory (default: script directory)")
    parser.add_argument("--drive", type=Path, default=None,
                        help="Optional USB drive root to install PortableEMU onto instead of --root")
    parser.add_argument("--check", action="store_true",
                        help="Only check whether QEMU is already available; do not download")
    parser.add_argument("--sha256", type=str, default=None,
                        help="Trusted expected SHA-256 checksum for PortableEMU-qemu-windows.zip")
    parser.add_argument("--sha256-url", type=str, default=None,
                        help="Optional URL serving a SHA-256 checksum sidecar")
    parser.add_argument("--allow-unverified", action="store_true",
                        help="Allow installation without a SHA-256 checksum (offline/legacy fallback)")
    parser.add_argument("--force", action="store_true",
                        help="Reinstall even if QEMU binary already exists")
    args = parser.parse_args()

    target = args.drive if args.drive is not None else args.root
    existing = find_existing_qemu(target)
    if args.check:
        if existing:
            print(f"QEMU available: {existing}")
            return 0
        print("QEMU not found.")
        return 1

    if os.name != "nt" and args.drive is None:
        if existing:
            print(f"QEMU available: {existing}")
            return 0
        print("On Linux, install QEMU via your package manager (e.g. sudo apt install qemu-system-x86 qemu-kvm).",
              file=sys.stderr)
        return 1

    try:
        install_portableemu(
            target,
            expected_sha256=args.sha256,
            sha256_url=args.sha256_url,
            allow_unverified=args.allow_unverified,
            force=args.force,
        )
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
