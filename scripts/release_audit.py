#!/usr/bin/env python3
"""Release integrity, third-party license, schema, and checksum audit tool for YUMI Py."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_LICENSES = (
    "YUMI-Copying.txt",
    "THIRD_PARTY_NOTICES.txt",
    "websockify-COPYING.txt",
)

REQUIRED_NOTICE_TOKENS = (
    "segno",
    "websockify",
    "pillow",
    "tkinterdnd2",
    "certifi",
    "zstandard",
    "novnc",
    "qemu",
    "ventoy",
    "wimlib",
    "cygwin",
)


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_versions(root: Path = ROOT) -> dict[str, str]:
    versions: dict[str, str] = {}
    gui_txt = (root / "yumi_gui.py").read_text(encoding="utf-8")
    m_gui = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', gui_txt, re.M)
    versions["yumi_gui.py"] = m_gui.group(1) if m_gui else ""

    paths_txt = (root / "yumi" / "config" / "paths.py").read_text(encoding="utf-8")
    m_paths = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', paths_txt, re.M)
    versions["yumi/config/paths.py"] = m_paths.group(1) if m_paths else ""

    pyproj_txt = (root / "pyproject.toml").read_text(encoding="utf-8")
    m_pyproj = re.search(r'^version\s*=\s*"([^"]+)"', pyproj_txt, re.M)
    versions["pyproject.toml"] = m_pyproj.group(1) if m_pyproj else ""

    chg_txt = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    m_chg = re.search(r"^##\s+(\d+\.\d+\.\d+)", chg_txt, re.M)
    versions["CHANGELOG.md"] = m_chg.group(1) if m_chg else ""
    return versions


def audit_repository(root: Path = ROOT) -> list[str]:
    """Return a list of audit errors (empty list means clean pass)."""
    errors: list[str] = []

    versions = read_versions(root)
    unique = {v for v in versions.values() if v}
    if len(unique) != 1 or any(not v for v in versions.values()):
        errors.append(f"Version mismatch across release metadata files: {versions}")

    for fname in REQUIRED_LICENSES:
        p = root / fname
        if not p.is_file() or p.stat().st_size == 0:
            errors.append(f"Missing or empty license/notice file: {fname}")

    notices_p = root / "THIRD_PARTY_NOTICES.txt"
    if notices_p.is_file():
        notices_low = notices_p.read_text(encoding="utf-8", errors="replace").lower()
        for tok in REQUIRED_NOTICE_TOKENS:
            if tok not in notices_low:
                errors.append(f"THIRD_PARTY_NOTICES.txt missing notice for {tok!r}")

    for jf in ("distros.json", "iso_sources.json"):
        jp = root / jf
        if not jp.is_file():
            errors.append(f"Missing required data file: {jf}")
            continue
        try:
            json.loads(jp.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"Invalid JSON in {jf}: {exc}")

    # Structural source presence checks (supplementary to behavioral tests in tests/)
    lan_txt = (root / "yumi_lan_share.py").read_text(encoding="utf-8", errors="replace")
    if ("token_urlsafe" not in lan_txt or "do_POST" not in lan_txt
            or "authorize_ws_upgrade" not in lan_txt
            or "validate_novnc_zip_archive" not in lan_txt):
        errors.append("yumi_lan_share.py missing token/POST/WebSocket auth or noVNC integrity validation")

    qemu_txt = (root / "fetch_qemu.py").read_text(encoding="utf-8", errors="replace")
    if "verify_sha256" not in qemu_txt or "validate_qemu_zip_archive" not in qemu_txt:
        errors.append("fetch_qemu.py missing SHA-256 or archive content validation")

    vtoy_txt = (root / "fetch_ventoy.py").read_text(encoding="utf-8", errors="replace")
    if "ChecksumError" not in vtoy_txt or "allow_unverified" not in vtoy_txt:
        errors.append("fetch_ventoy.py missing strict checksum policy")

    return errors


def write_checksums(dist_dir: Path, out_file: Path | None = None) -> Path:
    dist_dir = dist_dir.resolve()
    manifest = out_file or (dist_dir / "SHA256SUMS.txt")
    lines = []
    for p in sorted(dist_dir.rglob("*")):
        if not p.is_file() or p.resolve() == manifest.resolve():
            continue
        if p.name.endswith((".sha256", ".asc", ".sig")):
            continue
        rel = p.relative_to(dist_dir).as_posix()
        lines.append(f"{compute_sha256(p)}  {rel}")
    manifest.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return manifest


def verify_checksums(dist_dir: Path, manifest: Path | None = None) -> list[str]:
    dist_dir = dist_dir.resolve()
    manifest_p = manifest or (dist_dir / "SHA256SUMS.txt")
    if not manifest_p.is_file():
        return [f"Missing checksum manifest: {manifest_p}"]
    errors: list[str] = []
    entries = 0
    for line in manifest_p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if not m:
            continue
        entries += 1
        expected_sha, rel = m.group(1).lower(), m.group(2)
        target = (dist_dir / rel).resolve()
        try:
            target.relative_to(dist_dir)
        except ValueError:
            errors.append(f"Unsafe path in manifest: {rel}")
            continue
        if not target.is_file():
            errors.append(f"Missing artifact listed in manifest: {rel}")
            continue
        actual_sha = compute_sha256(target).lower()
        if not hmac.compare_digest(actual_sha, expected_sha):
            errors.append(f"SHA-256 mismatch for {rel}: expected {expected_sha}, got {actual_sha}")
    if entries == 0:
        errors.append(f"Checksum manifest {manifest_p} contains no entries")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit YUMI Py release readiness and artifact checksums.")
    ap.add_argument("--root", type=Path, default=ROOT, help="Repository root directory")
    ap.add_argument("--write-checksums", type=Path, default=None, help="Generate SHA256SUMS.txt in directory")
    ap.add_argument("--verify-checksums", type=Path, default=None, help="Verify SHA256SUMS.txt in directory")
    args = ap.parse_args()

    errors = audit_repository(args.root)
    if args.write_checksums is not None:
        manifest = write_checksums(args.write_checksums)
        print(f"Wrote release checksum manifest: {manifest}")
    if args.verify_checksums is not None:
        errors.extend(verify_checksums(args.verify_checksums))

    if errors:
        for err in errors:
            print(f"AUDIT ERROR: {err}", file=sys.stderr)
        return 1
    versions = read_versions(args.root)
    print(f"Release audit passed (version {versions.get('yumi_gui.py')}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
