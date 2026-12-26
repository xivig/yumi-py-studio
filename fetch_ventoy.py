#!/usr/bin/env python3
"""
Build-time helper: fetch the latest official Ventoy release so the build
scripts never need a hand-updated copy.

    fetch_ventoy.py [--root DIR] [--linux] [--windows]

Downloads Ventoy's own, unmodified release archives:
    YUMI4Linux/ventoy-<ver>-linux.tar.gz
    YUMI4Windows/tools/ventoy-<ver>-windows.zip
(neither flag = both). Older ventoy-*-linux.tar.gz / ventoy-*-windows.zip files
are removed once the new one is verified. Extracted ventoy-<ver> folders are
left alone here; the Linux build scripts drop any that don't match the
tarball when they stage the build.

How "latest" is found: GitHub redirects /releases/latest to /releases/tag/<tag>,
so no API (and no rate limit) is involved; the JSON API is only a fallback.
Every download is checked against the release's sha256.txt when it has one.

Environment:
    YUMI_VENTOY_VERSION=1.1.18        pin a version instead of taking the latest
    YUMI_SKIP_VENTOY_FETCH=1          controlled offline fallback (use existing local archives)
    YUMI_ALLOW_UNVERIFIED_VENTOY=1    allow release without published sha256.txt entry (not recommended)

New releases require a valid sha256.txt checksum match by default and fail closed
if checksum verification is missing or mismatches. Standard library only.
"""
import argparse
import hashlib
import hmac
import json
import os
import posixpath
import re
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

RELEASES = "https://github.com/ventoy/Ventoy/releases"
API_LATEST = "https://api.github.com/repos/ventoy/Ventoy/releases/latest"
UA = {"User-Agent": "yumi-py-build/1.0"}
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024


class ChecksumError(RuntimeError):
    """A download that doesn't match Ventoy's published hash is never a reason to
    quietly fall back to an older local copy - fail the build instead."""


def vkey(name):
    m = re.search(r"ventoy-(\d+(?:\.\d+)*)", name, re.IGNORECASE)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


class _SafeVentoyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that downgrade HTTPS to HTTP or switch to non-HTTP(S) schemes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_scheme = (urllib.parse.urlparse(req.full_url).scheme or "").lower()
        new_scheme = (urllib.parse.urlparse(newurl).scheme or "").lower()
        if new_scheme not in ("http", "https"):
            raise urllib.error.HTTPError(req.full_url, code, f"Blocked disallowed redirect scheme: {new_scheme!r}", headers, fp)
        if old_scheme == "https" and new_scheme != "https":
            raise urllib.error.HTTPError(req.full_url, code, "Blocked insecure HTTPS-to-HTTP redirect downgrade", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        return urllib.request.urlopen(req, timeout=timeout)
    opener = urllib.request.build_opener(_SafeVentoyRedirectHandler())
    return opener.open(req, timeout=timeout)


def latest_tag(releases_url):
    pinned = os.environ.get("YUMI_VENTOY_VERSION", "").strip().lstrip("v")
    if pinned:
        return None, pinned  # tag resolved later (v-prefixed or not)
    try:
        with open_url(releases_url + "/latest") as r:
            m = re.search(r"/tag/([^/?#]+)$", r.geturl())
            if m:
                tag = m.group(1)
                return tag, tag.lstrip("v")
    except Exception as e:
        print(f"  (redirect lookup failed: {e}; trying the API)")
    with open_url(API_LATEST) as r:
        tag = json.load(r)["tag_name"]
    return tag, tag.lstrip("v")


def read_sha256(releases_url, tag):
    try:
        with open_url(f"{releases_url}/download/{tag}/sha256.txt") as r:
            text = r.read(1024 * 1024).decode("utf-8", "replace")
    except Exception:
        return {}
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*([0-9a-fA-F]{64})\s+\*?(\S+)", line)
        if m:
            out[PurePosixPath(m.group(2)).name] = m.group(1).lower()
    return out


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest, expected_sha, *, allow_unverified: bool = False,
             max_bytes: int = MAX_DOWNLOAD_BYTES):
    if not expected_sha and not allow_unverified:
        raise ChecksumError(
            f"Refusing to download {dest.name} without a trusted SHA-256 checksum."
        )
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    try:
        with open_url(url, timeout=120) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            if total and total > max_bytes:
                raise ChecksumError(
                    f"{dest.name} size ({total} bytes) exceeds maximum allowed ({max_bytes} bytes)."
                )
            done = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                done += len(chunk)
                if done > max_bytes:
                    raise ChecksumError(
                        f"{dest.name} exceeded maximum download size ({max_bytes} bytes)."
                    )
                f.write(chunk)
                h.update(chunk)
                if total:
                    print(f"\r  {dest.name}: {done * 100 // total}% ({done >> 20}/{total >> 20} MB)",
                          end="", flush=True)
        print()
        actual_sha = h.hexdigest().lower()
        if expected_sha and not hmac.compare_digest(actual_sha, expected_sha.lower()):
            raise ChecksumError(
                f"SHA-256 mismatch for {dest.name} (got {actual_sha}, expected {expected_sha})"
            )
        part.replace(dest)
    finally:
        if part.exists():
            part.unlink()


def _validate_archive_member_path(name: str) -> None:
    if not name or "\x00" in name:
        raise RuntimeError(f"Invalid empty or NUL archive entry name: {name!r}")
    if "\\" in name or ":" in name or name.startswith("/"):
        raise RuntimeError(f"Unsafe rooted/ADS/backslash path in Ventoy archive: {name!r}")
    norm = posixpath.normpath(name.rstrip("/"))
    if ".." in PurePosixPath(norm).parts or ".." in PurePosixPath(name).parts:
        raise RuntimeError(f"Path traversal member in Ventoy archive: {name!r}")


def sanity_check(path, kind):
    """Structural and member-safety check that this is really Ventoy's archive."""
    if kind == "linux":
        names = []
        total_bytes = 0
        with tarfile.open(path, "r:gz") as tf:
            for member in tf.getmembers():
                clean = member.name.replace("./", "", 1) if member.name.startswith("./") else member.name
                _validate_archive_member_path(clean)
                if member.isdev() or member.ischr() or member.isblk() or member.isfifo():
                    raise RuntimeError(f"Unsafe special device/FIFO entry in Ventoy archive: {member.name!r}")
                if member.issym() or member.islnk():
                    link = member.linkname or ""
                    if link.startswith("/") or ".." in PurePosixPath(link).parts:
                        raise RuntimeError(f"Unsafe link target in Ventoy archive: {member.name!r} -> {link!r}")
                total_bytes += max(0, int(getattr(member, "size", 0) or 0))
                if total_bytes > MAX_UNCOMPRESSED_BYTES:
                    raise RuntimeError("Ventoy Linux archive uncompressed size exceeds safety limit")
                names.append(clean)
        if not any(re.match(r"ventoy-[\d.]+/Ventoy2Disk\.sh$", n) for n in names):
            raise RuntimeError(f"{path.name} doesn't look like an official Ventoy Linux tarball")
    else:
        import stat as _stat
        total_bytes = 0
        with zipfile.ZipFile(path) as zf:
            if zf.testzip() is not None:
                raise RuntimeError(f"{path.name} is corrupt")
            for info in zf.infolist():
                _validate_archive_member_path(info.filename)
                mode = (info.external_attr >> 16) & 0o170000
                if _stat.S_ISLNK(mode):
                    raise RuntimeError(f"Unsafe symlink entry in Ventoy Windows archive: {info.filename!r}")
                total_bytes += max(0, int(info.file_size))
                if total_bytes > MAX_UNCOMPRESSED_BYTES:
                    raise RuntimeError("Ventoy Windows archive uncompressed size exceeds safety limit")
            if not any(n.lower().endswith("ventoy2disk.exe") for n in zf.namelist()):
                raise RuntimeError(f"{path.name} doesn't look like an official Ventoy Windows zip")


def local_best(folder, pattern):
    found = [p for p in folder.glob(pattern) if p.is_file()]
    return max(found, key=lambda p: (vkey(p.name), p.name), default=None)


def fetch_one(kind, folder, pattern, name_tpl, ver, tag, shas, releases_url,
              *, allow_unverified: bool = False):
    folder.mkdir(parents=True, exist_ok=True)
    fname = name_tpl.format(ver=ver)
    target = folder / fname
    expected_sha = shas.get(fname)
    if not expected_sha and not allow_unverified:
        raise ChecksumError(
            f"No trusted SHA-256 listed in sha256.txt for {fname}. "
            "Refusing to install unverified release (use --allow-unverified or "
            "YUMI_SKIP_VENTOY_FETCH=1 for controlled offline fallback)."
        )

    if target.exists():
        try:
            if expected_sha:
                actual = compute_sha256(target)
                if not hmac.compare_digest(actual.lower(), expected_sha.lower()):
                    raise ChecksumError(
                        f"Existing {fname} failed SHA-256 check (got {actual}, expected {expected_sha})"
                    )
            sanity_check(target, kind)
            print(f"  {fname} is already present and verified.")
            return target
        except Exception as e:
            print(f"  Existing {fname} is unusable ({e}); re-downloading.")
            target.unlink()

    print(f"  Downloading {fname} ...")
    download(
        f"{releases_url}/download/{tag}/{fname}",
        target,
        expected_sha,
        allow_unverified=allow_unverified,
    )
    if not expected_sha:
        print(f"  WARNING: {fname} accepted under --allow-unverified without SHA-256.")
    try:
        sanity_check(target, kind)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    for old in folder.glob(pattern):
        if old.is_file() and old != target:
            print(f"  Removing older {old.name}")
            old.unlink()
    return target


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--linux", action="store_true")
    ap.add_argument("--windows", action="store_true")
    ap.add_argument("--allow-unverified", action="store_true",
                    help="Explicitly override missing sha256.txt entry (not recommended)")
    ap.add_argument("--releases-url", default=RELEASES, help=argparse.SUPPRESS)
    a = ap.parse_args()
    allow_unverified = bool(
        a.allow_unverified or os.environ.get("YUMI_ALLOW_UNVERIFIED_VENTOY") == "1"
    )
    want_linux = a.linux or not a.windows
    want_win = a.windows or not a.linux
    root = Path(a.root)

    jobs = []
    if want_linux:
        jobs.append(("linux", root / "YUMI4Linux", "ventoy-*-linux.tar.gz", "ventoy-{ver}-linux.tar.gz"))
    if want_win:
        jobs.append(("windows", root / "YUMI4Windows" / "tools", "ventoy-*-windows.zip", "ventoy-{ver}-windows.zip"))

    online_ok = False
    errors = []
    if os.environ.get("YUMI_SKIP_VENTOY_FETCH"):
        print("Ventoy: YUMI_SKIP_VENTOY_FETCH is set - controlled offline fallback using local files.")
    else:
        print("Ventoy: checking the latest official release ...")
        try:
            tag, ver = latest_tag(a.releases_url)
            if tag is None:  # pinned version: tags are normally "v<ver>"
                tag = "v" + ver
            print(f"  Using Ventoy {ver} (release {tag})")
            shas = read_sha256(a.releases_url, tag)
            for kind, folder, pattern, tpl in jobs:
                fetch_one(
                    kind, folder, pattern, tpl, ver, tag, shas, a.releases_url,
                    allow_unverified=allow_unverified,
                )
            online_ok = True
        except ChecksumError as e:
            print(f"ERROR: {e}")
            return 2
        except Exception as e:
            errors.append(str(e))
            print(f"  WARNING: could not fetch Ventoy: {e}")

    status = 0
    for kind, folder, pattern, tpl in jobs:
        best = local_best(folder, pattern)
        if best is None and kind == "linux":
            # An already-extracted ventoy-<ver> folder is also usable.
            if any(d.is_dir() for d in folder.glob("ventoy-*")):
                print(f"  Using the extracted ventoy-* folder already in {folder}.")
                continue
        if best is None:
            print(f"ERROR: no Ventoy {kind} archive in {folder} and none could be downloaded.")
            status = 1
        else:
            note = "" if online_ok else "  (not refreshed - network fetch skipped/failed)"
            print(f"  Ventoy {kind}: {best.name}{note}")
    return status


if __name__ == "__main__":
    sys.exit(main())
