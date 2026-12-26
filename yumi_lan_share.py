"""
yumi_lan_share.py — optional YUMI Py addon.

Serves ISOs/VM images already on a YUMI Py drive to other devices on the
local network, browser-side, via headless QEMU + VNC + websockify + noVNC.
Modeled on the DistroSea architecture: no custom kernel, no bare-metal
boot-hypervisor — QEMU runs headless and its VNC output is piped over
WebSockets into a browser <canvas>.

WHY THIS IS A SEPARATE MODULE (not part of yumi_gui.py):
  - Adds a runtime dependency (the `websockify` package, bundled at build
    time — see BUILD NOTES below) and a download-on-first-use dependency
    (noVNC's static JS/HTML client) that the base app doesn't otherwise
    need. This module is never imported at app startup — only when the
    user opens the LAN Share tab — so a build that never touches this
    feature never pays import cost for it.
  - Owns a different lifecycle than every other run_*() job in
    yumi_gui.py: long-lived HTTP server + QEMU child processes + in-thread
    proxy servers that all outlive the click that started them. Kept in
    its own file with its own supervisor/reaper rather than woven into
    YumiApp's fire-and-forget job-queue machinery.
  - Off by default. Gated by yumi_settings.json["lan_share_enabled"].

WHY WEBSOCKIFY RUNS IN-THREAD, NOT AS A SUBPROCESS:
  YUMI Py's Windows build is compiled with --windows-uac-admin, which means
  the compiled exe re-prompts for UAC elevation on *every* invocation of
  itself — including a subprocess re-exec of the exe as a "websockify
  worker". Worse: websockify's own connection loop spawns a fresh
  multiprocessing.Process per client past the first, which on a frozen exe
  means re-executing sys.executable again — same problem, one layer deeper.
  The fix used here: run websockify's WebSocketProxy directly as a Python
  thread inside the already-elevated main process, using its run_once=True
  mode (exactly one browser tab connects per VM session anyway, matching
  how this feature is actually used) so its own per-client multiprocessing
  path is never reached. The only wrinkle: WebSocketProxy.start_server()
  unconditionally calls signal.signal(), which raises off the main thread —
  handled by _ThreadSafeWebSocketProxy below.

PHONE ACCESS:
  The LAN Share tab shows the launcher address as a QR code for phones on
  the same network. QR codes use `segno` (pure Python, BSD, no
  dependencies); import is guarded so the feature degrades to "show the
  link" without it.

BUILD NOTES — the two build scripts use different tools, so different flags:

  Windows (build-onefile.bat, Nuitka onefile) — add to DATA_FLAGS:
      --include-module=yumi_lan_share
      --include-package=websockify
      --include-package=segno          (QR codes; pure Python)

  Linux (build-onefile.sh, PyInstaller via pyi-makespec) — add to the
  pyi-makespec invocation:
      --hidden-import=yumi_lan_share
      --collect-submodules=websockify
      --collect-submodules=segno       (QR codes; pure Python)

  Either way: websockify is pure Python (verified: no .pyd/.so in the
  wheel) and its only "heavy" dependency (numpy, for faster frame masking)
  is optional and wrapped in a try/except in websockify/websocket.py — safe
  to bundle without it. Its other optional deps (requests, jwcrypto, redis)
  are only imported inside specific *token/auth plugin* code paths this
  module never calls, so they don't need to be bundled either.
  See BUILD_NOTES.md for the exact line-by-line patch against both scripts.

INTEGRATION POINTS (see yumi_gui.py):
  - _find_qemu_binary(drive_path)      -> Optional[Path]
  - _cpu_ram_autodetect()              -> (cores, mem_mb)
  - _whpx_available() / _kvm_usable()  -> bool
  - IS_WINDOWS                         -> bool
  - scan_installed_details(drive)      -> List[dict]
  - yumi_root(drive)                   -> Path
  - load_settings() / save_settings()  -> same on-disk settings file
  - download_to_file(url, tmp_path, q) -> reused for fetching noVNC on
    first use, same pattern as run_download_portableemu().
"""

from __future__ import annotations
try:
    from yumi_engine.errlog import ignored
except ImportError:          # used without the yumi_engine folder
    def ignored(note=""):
        pass

import collections
import hashlib
import hmac
import http.cookies
import http.server
import ipaddress
import json
import os
import queue
import secrets
import select
import shutil
import signal
import socket
import socketserver
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

IS_WINDOWS = sys.platform.startswith("win")

NOVNC_RELEASE_URL = "https://github.com/novnc/noVNC/archive/refs/tags/v1.5.0.zip"
NOVNC_ARCHIVE_SHA256 = "e93303cf02c41657b9fd4248cf0696614c03e2ffb1f2195c0a83c7e020828134"
MAX_NOVNC_DOWNLOAD_BYTES = 16 * 1024 * 1024
MAX_NOVNC_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
NOVNC_DISALLOWED_EXTS = frozenset({
    ".exe", ".dll", ".bat", ".cmd", ".ps1", ".psm1", ".psd1",
    ".vbs", ".vbe", ".jse", ".wsf", ".wsh", ".msi", ".msp",
    ".scr", ".pif", ".hta", ".cpl", ".reg", ".com", ".lnk",
    ".so", ".dylib",
})

IDLE_REAP_SECONDS = 15 * 60   # kill a VM if no viewer reconnects within 15 min of the last one closing
MAX_CONCURRENT_SESSIONS = 2   # deliberately small - this is a USB stick's worth of RAM/CPU
SESSION_COOKIE_NAME = "yumi_lan_session"
DEFAULT_RATE_LIMIT_WINDOW = 60.0
DEFAULT_RATE_LIMIT_MAX = 120
DEFAULT_LAUNCH_RATE_LIMIT_MAX = 10
DEFAULT_BOOTSTRAP_TTL_SECONDS = 120.0
DEFAULT_WS_TOKEN_TTL_SECONDS = 60.0
MAX_LAUNCH_BODY_BYTES = 16384


def _redact_sensitive_text(text: str) -> str:
    """Redact sensitive query parameters (ws_token, bootstrap, token) from log lines."""
    import re as _re
    return _re.sub(
        r"([?&](?:ws_token|bootstrap|token)=)([^&\s\"']+)",
        r"\1[REDACTED]",
        str(text or ""),
        flags=_re.IGNORECASE,
    )


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_novnc_zip_archive(
    zip_path: Path,
    *,
    expected_sha256: Optional[str] = NOVNC_ARCHIVE_SHA256,
    allow_unverified: bool = False,
) -> str:
    """Validate SHA-256 checksum, zip structure, size, symlinks, paths, and disallowed binaries."""
    if not zip_path.is_file():
        raise RuntimeError(f"Missing noVNC archive: {zip_path}")
    actual_sha = _compute_sha256(zip_path).lower()
    if expected_sha256:
        exp = expected_sha256.strip().lower()
        if not hmac.compare_digest(actual_sha, exp):
            raise RuntimeError(
                f"noVNC SHA-256 verification failed: expected {exp}, got {actual_sha}"
            )
    elif not allow_unverified:
        raise RuntimeError("Trusted noVNC SHA-256 checksum required (allow_unverified=False)")

    if not zipfile.is_zipfile(zip_path):
        raise RuntimeError("Downloaded noVNC file is not a valid ZIP archive")

    total_uncompressed = 0
    has_vnc_html = False
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(mode):
                raise RuntimeError(f"Unsafe symlink entry in noVNC archive: {info.filename!r}")
            norm_name = info.filename.replace("\\", "/")
            if norm_name.startswith("/") or ".." in norm_name.split("/"):
                raise RuntimeError(f"Unsafe zip entry path in noVNC archive: {info.filename!r}")
            total_uncompressed += max(0, int(info.file_size))
            if total_uncompressed > MAX_NOVNC_UNCOMPRESSED_BYTES:
                raise RuntimeError("noVNC archive uncompressed size exceeds safety limit")
            if not info.is_dir():
                leaf = norm_name.rsplit("/", 1)[-1].lower()
                if leaf == "vnc.html":
                    has_vnc_html = True
                ext = ("." + leaf.rsplit(".", 1)[-1]) if "." in leaf else ""
                if ext in NOVNC_DISALLOWED_EXTS:
                    raise RuntimeError(f"Disallowed file type in noVNC archive: {info.filename!r}")
    if not has_vnc_html:
        raise RuntimeError("noVNC archive missing vnc.html")
    return actual_sha


# ---------------------------------------------------------------------------
# noVNC (static assets only) — runtime download, same pattern as PortableEMU
# ---------------------------------------------------------------------------

def components_dir(base_dir: Path) -> Path:
    d = base_dir / "lan_share_components"
    d.mkdir(parents=True, exist_ok=True)
    return d


def novnc_present(base_dir: Path) -> bool:
    return (components_dir(base_dir) / "novnc" / "vnc.html").is_file()


def make_fetch_novnc_job(base_dir: Path, download_to_file, DownloadError, DownloadCancelled,
                         expected_sha256: Optional[str] = NOVNC_ARCHIVE_SHA256,
                         allow_unverified: bool = False):
    """Returns a run_*(body, q)-shaped job function verifying SHA-256, archive contents,
    and performing atomic installation."""

    def job(body: dict, q) -> None:
        def log(msg, typ="log"):
            q.put({"type": typ, "text": msg})

        dest = components_dir(base_dir)
        tmp_dir = dest / "_tmp_download"
        tmp_dir.mkdir(exist_ok=True)
        novnc_dest = dest / "novnc"
        novnc_bak = dest / "novnc_bak"
        try:
            novnc_zip = tmp_dir / "novnc.zip.part"
            log("Downloading noVNC (browser VNC client)...")
            try:
                import inspect
                dl_kw = {"label": "noVNC", "cancel_event": body.get("cancel_event")}
                try:
                    sig = inspect.signature(download_to_file)
                    if "max_bytes" in sig.parameters:
                        dl_kw["max_bytes"] = MAX_NOVNC_DOWNLOAD_BYTES
                except (TypeError, ValueError):
                    pass
                download_to_file(NOVNC_RELEASE_URL, novnc_zip, q, **dl_kw)
            except DownloadCancelled:
                log("Cancelled.", "warn")
                q.put({"type": "done", "rc": 2})
                return
            except DownloadError as e:
                log(f"noVNC download failed: {e}", "error")
                q.put({"type": "done", "rc": 1})
                return

            if not zipfile.is_zipfile(novnc_zip):
                log("The download didn't return a valid zip file (possibly "
                    "an HTML page or error response instead). Try again, or "
                    f"grab it manually from {NOVNC_RELEASE_URL}", "error")
                q.put({"type": "done", "rc": 1})
                return

            log("Verifying noVNC SHA-256 checksum & archive safety...")
            sha = validate_novnc_zip_archive(
                novnc_zip,
                expected_sha256=expected_sha256,
                allow_unverified=allow_unverified,
            )
            log(f"Verified noVNC SHA-256: {sha}")

            log("Extracting noVNC...")
            extract_dir = tmp_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            extract_root = extract_dir.resolve()
            with zipfile.ZipFile(novnc_zip) as zf:
                for info in zf.infolist():
                    member_path = (extract_dir / info.filename).resolve()
                    try:
                        member_path.relative_to(extract_root)
                    except ValueError:
                        raise RuntimeError(f"Unsafe zip entry path in noVNC archive: {info.filename!r}")
                zf.extractall(extract_dir)
            top_entries = list(extract_dir.iterdir())
            if len(top_entries) != 1 or not top_entries[0].is_dir():
                raise RuntimeError("Unexpected noVNC archive layout (expected a single top-level directory)")
            extracted = top_entries[0]
            if not (extracted / "vnc.html").is_file():
                raise RuntimeError("Extracted noVNC root is missing vnc.html")

            # Atomic directory swap preserving prior working novnc until verified
            if novnc_bak.exists():
                shutil.rmtree(novnc_bak, ignore_errors=True)
            if novnc_dest.exists():
                shutil.move(str(novnc_dest), str(novnc_bak))
            try:
                shutil.move(str(extracted), str(novnc_dest))
                write_launcher_html(base_dir)
            except Exception:
                if novnc_dest.exists():
                    shutil.rmtree(novnc_dest, ignore_errors=True)
                if novnc_bak.exists():
                    shutil.move(str(novnc_bak), str(novnc_dest))
                raise
            finally:
                if novnc_bak.exists():
                    shutil.rmtree(novnc_bak, ignore_errors=True)

            log("noVNC installed.", "success")
            q.put({"type": "done", "rc": 0})
        except Exception as exc:
            log(f"noVNC setup failed: {exc}", "error")
            q.put({"type": "done", "rc": 1})
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return job


# ---------------------------------------------------------------------------
# In-thread websockify proxy (see module docstring for why not a subprocess)
# ---------------------------------------------------------------------------

def _import_websockify():
    """Deferred import - keeps `import yumi_lan_share` itself cheap for any
    caller that only wants e.g. components_dir()/novnc_present() without
    pulling in websockify."""
    from websockify.websocketproxy import WebSocketProxy
    return WebSocketProxy


class _ThreadSafeWebSocketProxy:
    """Wraps websockify's WebSocketProxy so start_server() can run on a
    background thread, bound strictly to 127.0.0.1 so remote clients can only
    reach VNC through the authenticated HTTP(S) /websockify relay."""

    def __init__(self, listen_port: int, target_host: str, target_port: int,
                 listen_host: str = "127.0.0.1",
                 log: Optional[Callable[[str], None]] = None):
        WebSocketProxy = _import_websockify()
        self.listen_host = "127.0.0.1" if listen_host in ("", "0.0.0.0", None) else listen_host
        self._impl = WebSocketProxy(
            listen_host=self.listen_host, listen_port=listen_port,
            target_host=target_host, target_port=target_port,
            run_once=True,      # single connection; HTTP relay enforces concurrency & auth
            daemon=False,
        )
        self._thread: Optional[threading.Thread] = None
        self._stopped = threading.Event()
        self._log = log or (lambda _msg: None)

    def start(self):
        def _run():
            real_signal = signal.signal
            signal.signal = lambda *a, **kw: None   # see class docstring
            try:
                self._impl.start_server()
            except SystemExit as exc:
                # websockify's own start_server() is written CLI-style and
                # calls sys.exit(...) directly on internal setup problems
                # rather than raising a normal exception - SystemExit is a
                # BaseException, not an Exception, so a plain
                # "except Exception" here (the previous version of this
                # code) never caught it: the thread died silently, nothing
                # was ever listening, and there was nothing to log.
                self._log("LAN Share: websockify proxy thread called "
                           f"sys.exit({exc.code!r}) during start_server() - "
                           "see above for any output it printed before exiting.")
            except BaseException:
                import traceback
                self._log("LAN Share: websockify proxy thread crashed:\n"
                           + traceback.format_exc())
            finally:
                signal.signal = real_signal
                self._stopped.set()
        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()

    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self):
        """run_once mode exits on its own once the single client
        disconnects; this just forces the listening socket closed so a
        session that's launched-but-never-connected-to doesn't linger."""
        try:
            self._impl.vmsg = lambda *a, **kw: None
        except Exception:
            ignored()
        # Closing via a throwaway connect unblocks the select() accept loop
        # promptly instead of waiting up to 1s for its own poll interval.
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.2)
                s.connect(("127.0.0.1", self._impl.listen_port))
        except Exception:
            ignored()


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _lan_ip() -> str:
    """Best-effort LAN-facing IP for the launcher URL. Doesn't send
    anything - opening a UDP socket to a public address just forces the OS
    to pick the outbound-facing interface."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def qr_matrix(text: str):
    """Rows of 0/1 ints for `text` as a QR code (error correction M), or None
    if `segno` isn't available. No quiet zone included."""
    try:
        import segno
    except ImportError:
        return None
    qr = segno.make(text, error="m", boost_error=False)
    return [[1 if c else 0 for c in row] for row in qr.matrix]


# ---------------------------------------------------------------------------
# Session + server
# ---------------------------------------------------------------------------

@dataclass
class VmSession:
    entry_key: str                 # e.g. "Linux-ISOs/ubuntu-26.04.iso"
    qemu_proc: subprocess.Popen
    vnc_display: int                # QEMU -vnc N -> real port is 5900+N
    boot_mode: str = "iso"          # "vm_disk" | "persistence" | "iso" - see LanShareServer.launch()
    tmp_dir: Optional[Path] = None  # casper kernel/initrd extraction dir (boot_mode == "persistence" only)
    started_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    proxy: Optional[_ThreadSafeWebSocketProxy] = None
    ws_port: Optional[int] = None
    session_id: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    ws_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    ws_token_expires_at: float = field(default_factory=lambda: time.time() + DEFAULT_WS_TOKEN_TTL_SECONDS)
    ws_active: bool = False
    ws_client_ip: str = ""

    def qemu_alive(self) -> bool:
        return self.qemu_proc.poll() is None


def _find_openssl_binary() -> Optional[str]:
    found = shutil.which("openssl")
    if found:
        return found
    if IS_WINDOWS:
        for cand in (
            r"C:\Program Files\Git\usr\bin\openssl.exe",
            r"C:\Program Files\Git\mingw64\bin\openssl.exe",
            r"C:\Program Files (x86)\Git\usr\bin\openssl.exe",
            r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe",
        ):
            if os.path.isfile(cand):
                return cand
    return None


def _cert_is_valid(cert_path: Path, key_path: Path, openssl_bin: str, hosts: Sequence[str] = ()) -> bool:
    """Return True if *cert_path* exists, is unexpired for >24h, and covers *hosts* when verifiable."""
    if not (cert_path.is_file() and key_path.is_file()):
        return False
    try:
        chk = subprocess.run(
            [openssl_bin, "x509", "-in", str(cert_path), "-checkend", "86400", "-noout"],
            capture_output=True, text=True, timeout=10,
        )
        if chk.returncode != 0:
            return False
        if hosts:
            txt = subprocess.run(
                [openssl_bin, "x509", "-in", str(cert_path), "-text", "-noout"],
                capture_output=True, text=True, timeout=10,
            )
            if txt.returncode == 0:
                body = txt.stdout or ""
                for h in hosts:
                    if h and h not in body:
                        return False
    except Exception:
        return True
    return True


def _restrict_key_permissions(key_path: Path) -> None:
    """Restrict TLS private key read permissions on POSIX and Windows."""
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        ignored()
    if IS_WINDOWS:
        try:
            user = os.environ.get("USERNAME", "")
            if user:
                subprocess.run(
                    ["icacls", str(key_path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    capture_output=True, timeout=10,
                )
        except Exception:
            ignored()


def ensure_local_tls_cert(cert_dir: Path, hosts: Sequence[str] = ("127.0.0.1", "localhost")) -> Optional[tuple[Path, Path]]:
    """Provision a local self-signed TLS certificate/key pair using OpenSSL when present."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "lan_share.crt"
    key_path = cert_dir / "lan_share.key"
    openssl_bin = _find_openssl_binary()
    if cert_path.is_file() and key_path.is_file():
        if not openssl_bin or _cert_is_valid(cert_path, key_path, openssl_bin, hosts):
            return cert_path, key_path
    if not openssl_bin:
        return None
    san_items = []
    for h in hosts:
        if not h:
            continue
        try:
            ipaddress.ip_address(h)
            san_items.append(f"IP:{h}")
        except ValueError:
            san_items.append(f"DNS:{h}")
    san_str = ",".join(dict.fromkeys(san_items)) or "IP:127.0.0.1,DNS:localhost"
    cmd_base = [
        openssl_bin, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(key_path), "-out", str(cert_path),
        "-days", "30", "-subj", "/CN=yumi-lan-share",
    ]
    for extra in (["-addext", f"subjectAltName={san_str}"], []):
        try:
            proc = subprocess.run(cmd_base + extra, capture_output=True, text=True, timeout=15)
            if proc.returncode == 0 and cert_path.is_file() and key_path.is_file():
                _restrict_key_permissions(key_path)
                return cert_path, key_path
        except Exception:
            ignored()
    return None


class _ReusableThreadingTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _normalize_client_ip(addr: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_lan_client_ip(addr: str, allowed_networks: Optional[Sequence] = None) -> bool:
    """Return True only when *addr* is loopback, link-local, RFC1918/ULA private,
    or explicitly within *allowed_networks*."""
    ip = _normalize_client_ip(addr)
    if ip is None:
        return False
    if allowed_networks:
        for net in allowed_networks:
            net_obj = ipaddress.ip_network(net, strict=False) if isinstance(net, str) else net
            if ip in net_obj:
                return True
        return False
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local)


class LanShareServer:
    """Owns: the launcher HTTP page, the pool of active VmSession objects,
    and the idle-reap thread. One instance lives for as long as the LAN
    Share tab is enabled for this run of the app."""

    def __init__(self, *, drive: Path, base_dir: Path,
                 find_qemu_binary: Callable[[Optional[Path]], Optional[Path]],
                 cpu_ram_autodetect: Callable[[], tuple],
                 whpx_available: Callable[[], bool],
                 kvm_usable: Callable[[], bool],
                 scan_installed_details: Callable[[Path], List[dict]],
                 yumi_root: Callable[[Path], Path],
                 vm_disk_installed: Callable[[Path], bool],
                 extract_casper_kernel: Callable[[Path, "queue.Queue"], Optional[tuple]],
                 qemu_supports_io_uring: Callable[[Path], bool],
                 is_linux: bool,
                 qemu_install_hint: Callable[[], str] = lambda: "Install QEMU first.",
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen,
                 log: Callable[[str], None] = print,
                 drive_guard: Optional[Callable[[], str]] = None,
                 resolve_accel: Optional[Callable[..., tuple]] = None,
                 localhost_only: bool = False,
                 auth_token: Optional[str] = None,
                 allowed_networks: Optional[Sequence] = None,
                 rate_limit_window: float = DEFAULT_RATE_LIMIT_WINDOW,
                 rate_limit_max: int = DEFAULT_RATE_LIMIT_MAX,
                 launch_rate_limit_max: int = DEFAULT_LAUNCH_RATE_LIMIT_MAX,
                 use_tls: bool = False,
                 tls_certfile: Optional[Path] = None,
                 tls_keyfile: Optional[Path] = None,
                 bootstrap_ttl: float = DEFAULT_BOOTSTRAP_TTL_SECONDS,
                 ws_token_ttl: float = DEFAULT_WS_TOKEN_TTL_SECONDS):
        self.drive = drive
        # "" while self.drive is still the volume LAN Share started on, else a
        # reason. VMs launched here write to the drive (VM disks, persistence).
        self._drive_guard = drive_guard
        self.base_dir = base_dir
        self._find_qemu_binary = find_qemu_binary
        self._cpu_ram_autodetect = cpu_ram_autodetect
        self._whpx_available = whpx_available
        self._kvm_usable = kvm_usable
        self._scan_installed_details = scan_installed_details
        self._yumi_root = yumi_root
        self._vm_disk_installed = vm_disk_installed
        self._extract_casper_kernel = extract_casper_kernel
        self._qemu_supports_io_uring = qemu_supports_io_uring
        self._is_linux = is_linux
        self._qemu_install_hint = qemu_install_hint
        self._popen = popen
        self.log = log
        self._resolve_accel = resolve_accel
        self.localhost_only = bool(localhost_only)
        self.bind_host = "127.0.0.1" if self.localhost_only else "0.0.0.0"
        self.allowed_networks = list(allowed_networks) if allowed_networks else None
        self.rate_limit_window = float(rate_limit_window)
        self.rate_limit_max = int(rate_limit_max)
        self.launch_rate_limit_max = int(launch_rate_limit_max)
        self.use_tls = bool(use_tls or (tls_certfile and tls_keyfile))
        self.tls_certfile = Path(tls_certfile) if tls_certfile else None
        self.tls_keyfile = Path(tls_keyfile) if tls_keyfile else None
        self.is_tls = False
        self.bootstrap_ttl = float(bootstrap_ttl)
        self.ws_token_ttl = float(ws_token_ttl)

        self._session_token: str = auth_token if auth_token else secrets.token_urlsafe(24)
        self._auth_active: bool = True
        self._bootstrap_tokens: Dict[str, float] = {}
        self._rate_lock = threading.Lock()
        self._rate_buckets: Dict[tuple, collections.deque] = {}

        self.sessions: Dict[str, VmSession] = {}
        self._lock = threading.Lock()
        self.http_port: Optional[int] = None
        self._httpd: Optional[socketserver.TCPServer] = None
        self._reaper_thread: Optional[threading.Thread] = None
        self._stopping = threading.Event()

    @property
    def session_token(self) -> str:
        return self._session_token if self._auth_active else ""

    def rotate_token(self) -> str:
        with self._lock:
            self._session_token = secrets.token_urlsafe(24)
            self._auth_active = True
            self._bootstrap_tokens.clear()
            for sess in self.sessions.values():
                sess.ws_token = ""
                sess.ws_active = False
                sess.ws_client_ip = ""
                if sess.proxy:
                    try:
                        sess.proxy.stop()
                    except Exception:
                        ignored()
            return self._session_token

    def verify_token(self, candidate: Optional[str]) -> bool:
        if not self._auth_active or not self._session_token or not candidate:
            return False
        return hmac.compare_digest(candidate, self._session_token)

    def issue_bootstrap_token(self, ttl_seconds: Optional[float] = None) -> str:
        ttl = self.bootstrap_ttl if ttl_seconds is None else float(ttl_seconds)
        code = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self._lock:
            self._bootstrap_tokens = {
                k: exp for k, exp in self._bootstrap_tokens.items() if exp > now
            }
            self._bootstrap_tokens[code] = now + max(1.0, ttl)
        return code

    def consume_bootstrap_token(self, candidate: Optional[str]) -> bool:
        if not self._auth_active or not candidate:
            return False
        now = time.monotonic()
        with self._lock:
            exp = self._bootstrap_tokens.pop(candidate, None)
        if exp is None or exp < now:
            return False
        return True

    def _allowed_hostnames(self) -> set[str]:
        allowed = {"127.0.0.1", "localhost", "::1"}
        if not self.localhost_only:
            lip = _lan_ip()
            if lip:
                allowed.add(lip.lower())
        return allowed

    def is_allowed_host_header(self, host_header: Optional[str]) -> bool:
        """Validate the HTTP Host header against expected hostnames and port (DNS-rebinding defense)."""
        if not host_header:
            return True  # internal/minimal HTTP/1.0 callers may omit Host
        raw = host_header.strip()
        if not raw:
            return False
        parsed = urllib.parse.urlparse(f"http://{raw}")
        host = (parsed.hostname or "").lower()
        if not host:
            return False
        try:
            port = parsed.port
        except ValueError:
            return False
        if port is not None and self.http_port and port != self.http_port:
            return False
        if host in self._allowed_hostnames():
            return True
        if not self.localhost_only and is_lan_client_ip(host, self.allowed_networks):
            return True
        return False

    def is_allowed_origin_header(self, origin_header: Optional[str], host_header: Optional[str] = None) -> bool:
        """Validate Origin against the server's expected scheme/host/port when present."""
        if not origin_header:
            return True
        origin = origin_header.strip()
        if origin.lower() == "null":
            return False
        parsed = urllib.parse.urlparse(origin)
        expected_scheme = "https" if self.is_tls else "http"
        if parsed.scheme.lower() != expected_scheme:
            return False
        o_host = (parsed.hostname or "").lower()
        if not o_host:
            return False
        try:
            o_port = parsed.port or (443 if expected_scheme == "https" else 80)
        except ValueError:
            return False
        if self.http_port and o_port != self.http_port:
            return False
        if host_header:
            hp = urllib.parse.urlparse(f"http://{host_header.strip()}")
            h_host = (hp.hostname or "").lower()
            if h_host and o_host != h_host:
                return False
        return o_host in self._allowed_hostnames() or (
            not self.localhost_only and is_lan_client_ip(o_host, self.allowed_networks)
        )

    def authorize_ws_upgrade(
        self,
        *,
        ws_token: Optional[str],
        auth_token: Optional[str],
        client_ip: str,
        origin: Optional[str] = None,
        host: Optional[str] = None,
    ) -> tuple[int, str, Optional[VmSession]]:
        if self._stopping.is_set() or not self._auth_active:
            return 503, "LAN Share server is shutting down", None
        if not is_lan_client_ip(client_ip, self.allowed_networks):
            return 403, "Access restricted to local network", None
        if host and not self.is_allowed_host_header(host):
            return 403, "Invalid Host header", None
        if origin and not self.is_allowed_origin_header(origin, host):
            return 403, "Cross-origin WebSocket upgrade rejected", None
        if not self.verify_token(auth_token):
            return 401, "Valid authenticated LAN Share session required for WebSocket", None
        if not ws_token:
            return 401, "Missing per-session WebSocket token", None
        now = time.time()
        with self._lock:
            matched: Optional[VmSession] = None
            for sess in self.sessions.values():
                if sess.ws_token and hmac.compare_digest(sess.ws_token, ws_token):
                    matched = sess
                    break
            if matched is None or not matched.qemu_alive():
                return 401, "Invalid or unknown WebSocket session token", None
            if now > matched.ws_token_expires_at:
                return 401, "Expired WebSocket session token", None
            if matched.ws_active:
                return 409, "A viewer is already connected to this VM console", None
            matched.ws_active = True
            matched.ws_client_ip = client_ip
            matched.last_seen = now
            # Single-use token: consume immediately on upgrade
            matched.ws_token = ""
            if not matched.proxy or not matched.proxy.alive():
                self._attach_proxy(matched)
            return 200, "OK", matched

    def release_ws_session(self, session: VmSession) -> None:
        with self._lock:
            session.ws_active = False
            session.ws_client_ip = ""
            session.last_seen = time.time()

    def _allow_rate(self, client_ip: str, bucket: str, limit: int) -> tuple[bool, int]:
        if limit <= 0 or self.rate_limit_window <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - self.rate_limit_window
        key = (client_ip, bucket)
        with self._rate_lock:
            dq = self._rate_buckets.setdefault(key, collections.deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(self.rate_limit_window - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0

    # -- catalog -------------------------------------------------------------

    def catalog(self) -> List[dict]:
        out = []
        for entry in self._scan_installed_details(self.drive):
            cat_dir = self._yumi_root(self.drive) / entry["category"]
            iso_path = cat_dir / entry["filename"]
            if not iso_path.is_file():
                continue
            vm_disk = cat_dir / f"{iso_path.stem}.vm.qcow2"
            vm_installed = vm_disk.is_file() and self._vm_disk_installed(vm_disk)
            # scan_installed_details() only returns the sidecar's bare
            # filename (see _ventoy_persistence_backends/scan_installed_details
            # in yumi_gui.py), always relative to this same category folder.
            backend_name = entry.get("backendFile") or ""
            backend_path = cat_dir / backend_name if backend_name else None
            persist_ok = bool(entry.get("persist")) and backend_path is not None and backend_path.is_file()
            out.append({
                "key": f'{entry["category"]}/{entry["filename"]}',
                "category": entry["category"],
                "filename": entry["filename"],
                "path": str(iso_path),
                "persist": persist_ok,
                "backend_file": str(backend_path) if persist_ok else "",
                "vm_disk": str(vm_disk) if vm_installed else "",
            })
        return out

    # -- HTTP + lifecycle ------------------------------------------------------

    def start_http(self, port: Optional[int] = None,
                   localhost_only: Optional[bool] = None) -> int:
        if localhost_only is not None:
            self.localhost_only = bool(localhost_only)
            self.bind_host = "127.0.0.1" if self.localhost_only else "0.0.0.0"
        if not self._auth_active or not self._session_token:
            self.rotate_token()
        self._stopping.clear()
        port = port if port is not None else _free_tcp_port()
        if port == 0:
            port = _free_tcp_port()
        server = self
        # Refresh the launcher page unconditionally so cached HTML stays current.
        write_launcher_html(self.base_dir)
        novnc_dir = components_dir(self.base_dir) / "novnc"

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **kw):
                self._pending_cookie_header: Optional[str] = None
                super().__init__(*a, directory=str(novnc_dir), **kw)

            def log_message(self, fmt, *args):
                server.log("[http] " + _redact_sensitive_text(fmt % args))

            def list_directory(self, path):
                self._json(403, {"ok": False, "error": "Directory listing disabled"})
                return None

            def end_headers(self):
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                    "connect-src 'self' ws: wss:; frame-ancestors 'self'; base-uri 'self'",
                )
                if self._pending_cookie_header:
                    self.send_header("Set-Cookie", self._pending_cookie_header)
                    self.send_header("Cache-Control", "no-store")
                    self._pending_cookie_header = None
                super().end_headers()

            def _client_ip(self) -> str:
                return self.client_address[0] if self.client_address else ""

            def _extract_token(self) -> Optional[str]:
                hdr = self.headers.get("X-YUMI-Token")
                if hdr:
                    return hdr.strip()
                auth = self.headers.get("Authorization", "")
                if auth.lower().startswith("bearer "):
                    return auth[7:].strip()
                raw_cookie = self.headers.get("Cookie", "")
                if raw_cookie:
                    jar = http.cookies.SimpleCookie()
                    try:
                        jar.load(raw_cookie)
                        if SESSION_COOKIE_NAME in jar:
                            return jar[SESSION_COOKIE_NAME].value
                    except http.cookies.CookieError:
                        pass
                return None

            def _session_cookie_header(self) -> str:
                secure = "; Secure" if server.is_tls else ""
                return (
                    f"{SESSION_COOKIE_NAME}={server._session_token}; "
                    f"HttpOnly; SameSite=Strict{secure}; Path=/"
                )

            def _guard_request(self, *, bucket: str = "http", limit: Optional[int] = None,
                               require_auth: bool = True) -> bool:
                client_ip = self._client_ip()
                if server._stopping.is_set() or not server._auth_active:
                    self._json(503, {"ok": False, "error": "LAN Share server is shutting down"})
                    return False
                if not is_lan_client_ip(client_ip, server.allowed_networks):
                    self._json(403, {"ok": False, "error": "Access restricted to local network"})
                    return False
                host_hdr = self.headers.get("Host")
                if host_hdr and not server.is_allowed_host_header(host_hdr):
                    self._json(403, {"ok": False, "error": "Invalid Host header"})
                    return False
                eff_limit = server.rate_limit_max if limit is None else limit
                ok_rate, retry_after = server._allow_rate(client_ip, bucket, eff_limit)
                if not ok_rate:
                    self._json(429, {"ok": False, "error": "Rate limit exceeded"},
                               extra_headers={"Retry-After": str(retry_after)})
                    return False
                if require_auth:
                    token = self._extract_token()
                    if not server.verify_token(token):
                        self._unauthorized(is_api=urllib.parse.urlparse(self.path).path.startswith("/api/"))
                        return False
                return True

            def _unauthorized(self, is_api: bool):
                if is_api:
                    self._json(
                        401,
                        {"ok": False, "error": "Unauthorized: valid session token required"},
                        extra_headers={"WWW-Authenticate": 'Bearer realm="YUMI LAN Share"'},
                    )
                    return
                body = b"401 Unauthorized: valid LAN Share session token required."
                self.send_response(401)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("WWW-Authenticate", 'Bearer realm="YUMI LAN Share"')
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _relay_websocket(self, session: VmSession):
                self.close_connection = True
                upstream: Optional[socket.socket] = None
                try:
                    # Wait briefly if loopback websockify thread is still binding
                    deadline = time.time() + 2.0
                    while True:
                        try:
                            upstream = socket.create_connection(("127.0.0.1", session.ws_port), timeout=5.0)
                            break
                        except OSError:
                            if time.time() >= deadline:
                                raise
                            time.sleep(0.05)

                    # Reconstruct HTTP/1.1 WebSocket upgrade handshake for loopback websockify.
                    # Strip ws_token query parameter and auth/origin headers before relaying.
                    req_lines = ["GET /websockify HTTP/1.1"]
                    has_host = False
                    for hk, hv in self.headers.items():
                        low = hk.lower()
                        if low in ("cookie", "x-yumi-token", "authorization", "x-yumi-ws-token", "origin"):
                            continue
                        if low == "host":
                            has_host = True
                            req_lines.append(f"Host: 127.0.0.1:{session.ws_port}")
                        else:
                            req_lines.append(f"{hk}: {hv}")
                    if not has_host:
                        req_lines.append(f"Host: 127.0.0.1:{session.ws_port}")
                    raw_req = ("\r\n".join(req_lines) + "\r\n\r\n").encode("latin-1", errors="ignore")
                    upstream.sendall(raw_req)

                    client_sock = self.connection
                    client_sock.settimeout(None)
                    upstream.settimeout(None)

                    while not server._stopping.is_set() and server._auth_active:
                        # Drain any buffered TLS plaintext before polling the underlying fd
                        while hasattr(client_sock, "pending") and client_sock.pending() > 0:
                            chunk = client_sock.recv(16384)
                            if not chunk:
                                return
                            upstream.sendall(chunk)
                        rlist, _, _ = select.select([client_sock, upstream], [], [], 1.0)
                        if not rlist:
                            continue
                        if client_sock in rlist:
                            chunk = client_sock.recv(16384)
                            if not chunk:
                                return
                            upstream.sendall(chunk)
                        if upstream in rlist:
                            chunk = upstream.recv(16384)
                            if not chunk:
                                return
                            client_sock.sendall(chunk)
                except Exception as exc:
                    server.log(f"[ws-relay] connection closed: {exc}")
                finally:
                    if upstream is not None:
                        try:
                            upstream.close()
                        except Exception:
                            ignored()
                    server.release_ws_session(session)

            # -- routing ---------------------------------------------------------
            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                path_only = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)

                if path_only == "/websockify":
                    if not self._guard_request(bucket="ws", limit=server.rate_limit_max, require_auth=False):
                        return
                    ws_tok = (qs.get("ws_token") or [None])[0] or self.headers.get("X-YUMI-WS-Token")
                    auth_tok = self._extract_token()
                    st_code, err_msg, session = server.authorize_ws_upgrade(
                        ws_token=ws_tok,
                        auth_token=auth_tok,
                        client_ip=self._client_ip(),
                        origin=self.headers.get("Origin"),
                        host=self.headers.get("Host"),
                    )
                    if st_code != 200 or session is None:
                        self._json(st_code, {"ok": False, "error": err_msg})
                        return
                    self._relay_websocket(session)
                    return

                # Single-use QR bootstrap exchange: trade ?bootstrap=... -> HttpOnly Secure cookie + 303 redirect
                if path_only == "/" and "bootstrap" in qs and qs["bootstrap"]:
                    if not self._guard_request(bucket="http", limit=server.rate_limit_max, require_auth=False):
                        return
                    code = qs["bootstrap"][0]
                    if not server.consume_bootstrap_token(code):
                        self._unauthorized(is_api=False)
                        return
                    self._pending_cookie_header = self._session_cookie_header()
                    next_loc = "/"
                    if "launch" in qs and qs["launch"]:
                        next_loc = "/?launch=" + urllib.parse.quote(qs["launch"][0], safe="")
                    self.send_response(303)
                    self.send_header("Location", next_loc)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if path_only.startswith("/api/launch"):
                    if not self._guard_request(bucket="http", limit=server.rate_limit_max):
                        return
                    self._json(
                        405,
                        {"ok": False, "error": "Method not allowed; use POST /api/launch"},
                        extra_headers={"Allow": "POST"},
                    )
                    return
                if not self._guard_request(bucket="http", limit=server.rate_limit_max):
                    return
                if path_only.startswith("/api/catalog"):
                    return self._api_catalog()
                if path_only == "/":
                    qs_raw = self.path[len(path_only):]
                    self.path = "/vnc_launcher.html" + qs_raw
                return super().do_GET()

            def do_POST(self):
                path_only = urllib.parse.urlparse(self.path).path
                if not path_only.startswith("/api/launch"):
                    if not self._guard_request(bucket="http", limit=server.rate_limit_max):
                        return
                    self._json(404, {"ok": False, "error": "Endpoint not found"})
                    return
                if not self._guard_request(bucket="launch", limit=server.launch_rate_limit_max):
                    return
                self._api_launch_post()

            def _json(self, status: int, payload: dict, extra_headers: Optional[dict] = None):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if extra_headers:
                    for hk, hv in extra_headers.items():
                        self.send_header(hk, hv)
                self.end_headers()
                self.wfile.write(body)

            def _api_catalog(self):
                self._json(200, {"items": server.catalog()})

            def _api_launch_post(self):
                origin = self.headers.get("Origin")
                if origin and not server.is_allowed_origin_header(origin, self.headers.get("Host")):
                    self._json(403, {"ok": False, "error": "Cross-origin launch request rejected"})
                    return
                try:
                    content_len = int(self.headers.get("Content-Length", "0") or "0")
                except ValueError:
                    self._json(400, {"ok": False, "error": "Invalid Content-Length"})
                    return
                if content_len < 0 or content_len > MAX_LAUNCH_BODY_BYTES:
                    self._json(413, {"ok": False, "error": "Request body too large"})
                    return
                if content_len <= 0:
                    self._json(400, {"ok": False, "error": "JSON request body required"})
                    return
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype and ctype != "application/json":
                    self._json(415, {"ok": False, "error": "Content-Type must be application/json"})
                    return
                raw = self.rfile.read(content_len)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._json(400, {"ok": False, "error": "Invalid JSON body"})
                    return
                if not isinstance(payload, dict):
                    self._json(400, {"ok": False, "error": "JSON object required"})
                    return
                key = str(payload.get("key") or "")
                if not key:
                    self._json(400, {"ok": False, "error": "Missing catalog entry key"})
                    return
                try:
                    session = server.launch(key)
                    ws_tok = session.ws_token
                    ws_path = f"websockify?ws_token={urllib.parse.quote(ws_tok, safe='')}"
                    self._json(200, {
                        "ok": True,
                        "ws_token": ws_tok,
                        "ws_path": ws_path,
                    })
                except RuntimeError as exc:
                    self._json(400, {"ok": False, "error": str(exc)})
                except Exception:
                    server.log("[api] launch failed unexpectedly")
                    self._json(500, {"ok": False, "error": "Internal launch error"})

        self._httpd = _ReusableThreadingTCPServer((self.bind_host, port), Handler)
        self._httpd.daemon_threads = True
        self.is_tls = False
        if self.use_tls:
            cert_p = self.tls_certfile
            key_p = self.tls_keyfile
            if not (cert_p and key_p and cert_p.is_file() and key_p.is_file()):
                hosts = ["127.0.0.1", "localhost"]
                if not self.localhost_only:
                    hosts.append(_lan_ip())
                pair = ensure_local_tls_cert(components_dir(self.base_dir) / "tls", hosts)
                if pair is None:
                    self._httpd.server_close()
                    self._httpd = None
                    raise RuntimeError("HTTPS requested but OpenSSL is unavailable to generate a certificate")
                cert_p, key_p = pair
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=str(cert_p), keyfile=str(key_p))
            self._httpd.socket = ctx.wrap_socket(self._httpd.socket, server_side=True)
            self.is_tls = True

        self.http_port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        self._reaper_thread = threading.Thread(target=self._reap_loop, daemon=True)
        self._reaper_thread.start()
        scheme = "https" if self.is_tls else "http"
        host = "127.0.0.1" if self.localhost_only else _lan_ip()
        self.log(f"LAN Share launcher page: {scheme}://{host}:{self.http_port}/ (bootstrap token redacted)")
        return self.http_port

    def lan_link(self) -> str:
        if not self.http_port or not self._auth_active or not self._session_token:
            return ""
        scheme = "https" if self.is_tls else "http"
        host = "127.0.0.1" if self.localhost_only else _lan_ip()
        code = self.issue_bootstrap_token()
        return f"{scheme}://{host}:{self.http_port}/?bootstrap={urllib.parse.quote(code, safe='')}"

    def stop(self):
        self._stopping.set()
        self._auth_active = False
        self._session_token = ""
        self._bootstrap_tokens.clear()
        with self._rate_lock:
            self._rate_buckets.clear()
        with self._lock:
            for session in list(self.sessions.values()):
                self._kill_session(session)
            self.sessions.clear()
        if self._httpd:
            try:
                self._httpd.shutdown()
            except Exception:
                ignored()
            try:
                self._httpd.server_close()
            except Exception:
                ignored()
            self._httpd = None
        self.http_port = None
        self.is_tls = False

    # -- session management ---------------------------------------------------

    def launch(self, entry_key: str) -> VmSession:
        with self._lock:
            existing = self.sessions.get(entry_key)
            if existing and existing.qemu_alive():
                if existing.ws_active:
                    raise RuntimeError("A browser viewer is already connected to this VM session.")
                existing.last_seen = time.time()
                existing.ws_token = secrets.token_urlsafe(24)
                existing.ws_token_expires_at = time.time() + self.ws_token_ttl
                if not existing.proxy or not existing.proxy.alive():
                    self._attach_proxy(existing)
                return existing

            if len([s for s in self.sessions.values() if s.qemu_alive()]) >= MAX_CONCURRENT_SESSIONS:
                raise RuntimeError(
                    f"Max {MAX_CONCURRENT_SESSIONS} concurrent LAN sessions reached. "
                    "Close one before starting another."
                )

            if self._drive_guard is not None:
                why = self._drive_guard()
                if why:
                    raise RuntimeError(why)

            catalog_by_key = {e["key"]: e for e in self.catalog()}
            entry = catalog_by_key.get(entry_key)
            if not entry:
                raise RuntimeError(f"Unknown catalog entry: {entry_key}")

            qemu_bin = self._find_qemu_binary(self.drive)
            if not qemu_bin:
                # Was hardcoded to "install PortableEMU first" - actively
                # wrong on a build where PortableEMU/qemu-linux is
                # deliberately never bundled (see build-manylinux2014-
                # inner.sh's own comments on that) - _find_qemu_binary()
                # falls back to a *system-installed* QEMU on PATH there,
                # so the actionable fix is a distro package, not
                # PortableEMU. _qemu_install_hint() (yumi_gui.py) already
                # knows how to give the right, distro-aware command for
                # that - this just surfaces it here too instead of a
                # second, Windows-flavored message that doesn't apply.
                raise RuntimeError(
                    "qemu-system-x86_64 not found.\n\n" + self._qemu_install_hint())

            def _drive_esc(p) -> str:
                return str(p).replace(",", ",,")

            display_num = self._next_free_vnc_display()
            cores, mem_mb = self._cpu_ram_autodetect()
            mem_mb = min(mem_mb, 4096)
            if self._resolve_accel is not None:
                accel, hw_ok = self._resolve_accel(
                    qemu_bin, "auto",
                    log=lambda msg, _typ="log": self.log(msg),
                )
            else:
                hw_ok = self._whpx_available() if IS_WINDOWS else self._kvm_usable()
                accel = (["--accel", "whpx,kernel-irqchip=off"] if (hw_ok and IS_WINDOWS)
                         else ["--accel", "kvm"] if hw_ok
                         else ["--accel", "tcg,thread=multi"])
            if not hw_ok:
                cores = min(cores, 4)
            cpu_model = "host" if (hw_ok and not IS_WINDOWS) else "Nehalem"
            base_prefix = [str(qemu_bin), "-machine", "q35", "-cpu", cpu_model]
            base_suffix = ["-smp", str(cores), "-m", str(mem_mb)]
            common_tail = [
                "-display", "none", "-vnc", f"127.0.0.1:{display_num}",
                "-netdev", "user,id=n1", "-device", "virtio-net,netdev=n1,romfile=",
                "-usb", "-device", "usb-tablet",
            ]

            tmp_dir: Optional[Path] = None

            if entry["vm_disk"]:
                # Mode A: an "Install to VM" disk already exists for this
                # ISO (see run_vm_boot_qemu in yumi_gui.py) - boot straight
                # from it, same as a local reuse boot. LAN Share never
                # *creates* a new VM disk (that installer path is left to
                # the local Install to VM flow) - only reuses one that's
                # already fully installed.
                boot_mode = "vm_disk"
                self.log(f"Booting installed VM disk for {entry_key}...")
                mode_args = base_suffix + [
                    "-drive", f"file={_drive_esc(entry['vm_disk'])},if=none,id=hd0,format=qcow2",
                    "-device", "ide-hd,drive=hd0,bus=ide.0,bootindex=0",
                ] + common_tail

            elif entry["persist"]:
                # Mode B: a Ventoy persistence sidecar (.rw/.persistence)
                # exists for this ISO. Mirrors run_test_boot_qemu's
                # persist_file path: casper kernel/initrd have to be
                # extracted and booted directly with -kernel/-initrd
                # /-append "persistent" - Ventoy's own bootloader is what
                # normally adds that flag, and booting the ISO straight
                # via -cdrom bypasses it entirely, so casper would silently
                # ignore the attached persistence drive without this.
                boot_mode = "persistence"
                self.log(f"Extracting casper kernel for {entry_key} (persistence boot)...")
                extraction_q: "queue.Queue" = queue.Queue()
                kern = self._extract_casper_kernel(Path(entry["path"]), extraction_q)
                mode_args = list(base_suffix) + ["-cdrom", _drive_esc(entry["path"])]
                if kern:
                    kernel, initrd = kern
                    tmp_dir = kernel.parent
                    mode_args += ["-kernel", str(kernel), "-initrd", str(initrd),
                                  "-append", "boot=casper persistent quiet splash"]
                else:
                    self.log(f"{entry_key}: not a casper/Ubuntu-family ISO (or "
                             "extraction failed) - booting live without persistence.")
                    boot_mode = "iso"
                # Persistence drive is attached below even on the
                # extraction-failed fallback above - harmless (an unused
                # virtio-blk device the ISO's own bootloader never looks
                # at without the casper 'persistent' kernel arg), simpler
                # than threading a second branch through the rest of this.
                aio = ("io_uring" if (self._is_linux and self._qemu_supports_io_uring(qemu_bin))
                       else "threads")
                mode_args += [
                    "-object", "iothread,id=io1",
                    "-drive", f"file={_drive_esc(entry['backend_file'])},format=raw,if=none,id=rw0,"
                              f"cache=writeback,aio={aio}",
                    "-device", "virtio-blk-pci,drive=rw0,iothread=io1",
                ] + common_tail

            else:
                # Mode C: plain live ISO or disk image, no persistence, no VM install.
                boot_mode = "iso"
                ext = Path(entry["path"]).suffix.lower()
                fmt_map = {".img": "raw", ".raw": "raw", ".vhd": "vpc",
                           ".vhdx": "vhdx", ".qcow2": "qcow2", ".vmdk": "vmdk"}
                if ext in fmt_map:
                    fmt = fmt_map[ext]
                    mode_args = base_suffix + [
                        "-device", "qemu-xhci,id=xhci",
                        "-drive", f"file={_drive_esc(entry['path'])},if=none,id=bootusb,format={fmt},snapshot=on",
                        "-device", "usb-storage,bus=xhci.0,drive=bootusb,removable=on,bootindex=0",
                        "-boot", "order=c",
                    ] + common_tail
                else:
                    mode_args = base_suffix + [
                        "-drive", f"file={_drive_esc(entry['path'])},if=none,id=cd0,format=raw,media=cdrom,readonly=on",
                        "-device", "ide-cd,drive=cd0,bus=ide.0,bootindex=0",
                    ] + common_tail

            self.log(f"Launching headless QEMU for {entry_key} "
                     f"[{boot_mode}] (VNC :{5900 + display_num})...")

            def _spawn_headless(cur_accel: List[str]):
                cmd = base_prefix + cur_accel + mode_args
                proc = self._popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, errors="replace",
                )
                lines: collections.deque = collections.deque(maxlen=30)

                def _drain():
                    out = getattr(proc, "stdout", None)
                    if out is None:
                        return
                    try:
                        for ln in out:
                            s = ln.rstrip()
                            if s:
                                lines.append(s)
                    except Exception:
                        ignored()

                reader = threading.Thread(target=_drain, daemon=True)
                reader.start()
                deadline = time.time() + 0.5
                while time.time() < deadline:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.05)
                if proc.poll() is not None:
                    reader.join(timeout=1.0)
                return proc, list(lines)

            qemu_proc, out_lines = _spawn_headless(accel)
            if qemu_proc.poll() is not None and hw_ok:
                accel_err = any(
                    tok in ln.lower()
                    for ln in out_lines
                    for tok in ("whpx", "kvm", "accelerator", "hypervisor", "irqchip")
                )
                if accel_err:
                    self.log("Hardware acceleration failed for headless QEMU - "
                             "retrying with software emulation (TCG).")
                    qemu_proc, out_lines = _spawn_headless(["--accel", "tcg,thread=multi"])

            if qemu_proc.poll() is not None:
                if tmp_dir:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                detail = "; ".join(out_lines[-4:]) if out_lines else f"exit code {qemu_proc.returncode}"
                raise RuntimeError(f"QEMU failed to start: {detail}")

            session = VmSession(entry_key=entry_key, qemu_proc=qemu_proc,
                                 vnc_display=display_num, boot_mode=boot_mode,
                                 tmp_dir=tmp_dir)
            self._attach_proxy(session)
            self.sessions[entry_key] = session
            return session

    def _attach_proxy(self, session: VmSession):
        ws_port = _free_tcp_port()
        proxy = _ThreadSafeWebSocketProxy(
            listen_port=ws_port, target_host="127.0.0.1",
            target_port=5900 + session.vnc_display,
            listen_host="127.0.0.1",
            log=self.log,
        )
        proxy.start()
        session.proxy = proxy
        session.ws_port = ws_port

    def _kill_session(self, session: VmSession):
        if session.proxy:
            session.proxy.stop()
        try:
            session.qemu_proc.terminate()
            session.qemu_proc.wait(timeout=5)
        except Exception:
            try:
                session.qemu_proc.kill()
            except Exception:
                ignored()
        if session.tmp_dir:
            shutil.rmtree(session.tmp_dir, ignore_errors=True)

    def _reap_loop(self):
        while not self._stopping.wait(30):
            with self._lock:
                for key, session in list(self.sessions.items()):
                    if not session.qemu_alive():
                        del self.sessions[key]
                        continue
                    viewer_gone = not (session.proxy and session.proxy.alive())
                    if viewer_gone and time.time() - session.last_seen > IDLE_REAP_SECONDS:
                        self.log(f"Idle timeout — stopping VM for {key}")
                        self._kill_session(session)
                        del self.sessions[key]

    def _next_free_vnc_display(self) -> int:
        n = 1
        while True:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.bind(("127.0.0.1", 5900 + n))
                return n
            except OSError:
                n += 1


# ---------------------------------------------------------------------------
# Minimal launcher page - written to components_dir()/novnc/ alongside the
# fetched noVNC assets on first successful fetch_novnc().
# ---------------------------------------------------------------------------

LAUNCHER_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>YUMI Py — LAN Share</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:system-ui,sans-serif;background:#14161a;color:#e8e8e8;margin:0;padding:24px}
@media(max-width:600px){body{padding:12px}.card{flex-wrap:wrap;gap:8px}button{padding:10px 18px}}
.card>div:first-child{min-width:0;overflow-wrap:anywhere}
h1{font-size:20px}
.card{background:#1e2126;border:1px solid #2c3037;border-radius:8px;padding:14px 18px;margin:10px 0;
      display:flex;justify-content:space-between;align-items:center}
.meta{color:#9aa0aa;font-size:13px;margin-top:2px}
.badge{margin-left:8px;font-size:12px;padding:2px 7px;border-radius:10px}
.badge-vm{background:#12331f;color:#34d399}
.badge-persist{background:#12233f;color:#5aa2ff}
button{background:#3b82f6;color:#fff;border:0;border-radius:6px;padding:8px 16px;cursor:pointer}
iframe{width:100%;height:80vh;border:0;border-radius:8px;margin-top:16px;display:none}
</style></head>
<body>
<h1>YUMI Py — Boot an ISO over the LAN</h1>
<div id="list"></div>
<iframe id="vnc"></iframe>
<script>
function badgeFor(item) {
  // Mirrors LanShareServer.launch()'s three modes: an installed VM disk
  // takes priority over persistence, which takes priority over a plain
  // live boot - this just reflects what Launch will actually do.
  if (item.vm_disk) return `<span class="badge badge-vm">Installed VM</span>`;
  if (item.persist) return `<span class="badge badge-persist">Persistence</span>`;
  return "";
}
function apiHeaders(extra) {
  return Object.assign({}, extra || {});
}
async function loadCatalog() {
  const res = await fetch(`/api/catalog`, {
    credentials: "same-origin",
    headers: apiHeaders(),
  });
  const data = await res.json();
  if (!res.ok) {
    document.getElementById("list").textContent = data.error || "Unauthorized";
    return;
  }
  const list = document.getElementById("list");
  list.innerHTML = "";
  for (const item of data.items) {
    const div = document.createElement("div");
    div.className = "card";
    const info = document.createElement("div");
    const title = document.createElement("div");
    title.textContent = item.filename;
    title.insertAdjacentHTML("beforeend", badgeFor(item));
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = item.category;
    info.append(title, meta);
    div.appendChild(info);
    const btn = document.createElement("button");
    btn.textContent = "Launch";
    btn.onclick = () => launch(item.key);
    div.appendChild(btn);
    list.appendChild(div);
  }
}
async function launch(key) {
  const res = await fetch(`/api/launch`, {
    method: "POST",
    credentials: "same-origin",
    headers: apiHeaders({"Content-Type": "application/json"}),
    body: JSON.stringify({key}),
  });
  const data = await res.json();
  if (!res.ok || !data.ok) { alert(data.error || "Launch failed"); return; }
  const frame = document.getElementById("vnc");
  const wsPort = location.port || (location.protocol === "https:" ? 443 : 80);
  const wsPath = data.ws_path || ("websockify?ws_token=" + encodeURIComponent(data.ws_token || ""));
  const encFlag = location.protocol === "https:" ? "&encrypt=1" : "";
  frame.src = `/vnc.html?autoconnect=true&resize=scale&port=${wsPort}${encFlag}&path=${encodeURIComponent(wsPath)}`;
  frame.style.display = "block";
  frame.scrollIntoView({behavior: "smooth"});
}
async function maybeAutoLaunch() {
  // Deep link from the desktop app's "Launch on LAN" button, which opens
  // this page with ?launch=<key> instead of launching locally itself -
  // keeps one single launch path (this page) rather than two.
  const key = new URLSearchParams(location.search).get("launch");
  if (key) await launch(key);
}
loadCatalog().then(maybeAutoLaunch);
</script>
</body></html>
"""


def write_launcher_html(base_dir: Path):
    path = components_dir(base_dir) / "novnc" / "vnc_launcher.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(LAUNCHER_HTML, encoding="utf-8")
