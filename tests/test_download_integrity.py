"""Automated tests for QEMU, Ventoy, and ISO download integrity policies."""

from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import tarfile
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

import fetch_qemu
import fetch_ventoy
import yumi_engine.jobs as jobs


def _build_zip(path: Path, entries: dict[str, bytes], symlinks: list[str] = ()) -> str:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, data in entries.items():
            zf.writestr(arcname, data)
        for sname in symlinks:
            zi = zipfile.ZipInfo(sname)
            zi.create_system = 3
            zi.external_attr = 0o120777 << 16  # symlink mode
            zf.writestr(zi, b"/etc/passwd")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fake_http_response(payload: bytes, status: int = 200):
    class _Resp(io.BytesIO):
        def __init__(self, b: bytes):
            super().__init__(b)
            self.status = status
            self.headers = {"Content-Length": str(len(b))}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    return _Resp(payload)


class TestQemuDownloadIntegrity(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_valid_zip_with_sha256_installs_atomically(self):
        zip_path = self.root / "good.zip"
        sha = _build_zip(zip_path, {
            "qemu-windows/qemu-system-x86_64.exe": b"MZ_NEW_QEMU",
            "qemu-windows/qemu-img.exe": b"MZ_QEMU_IMG",
            "qemu-windows/bios.bin": b"BIOS",
        })
        raw = zip_path.read_bytes()
        target = self.root / "dest"

        with mock.patch("fetch_qemu.urllib.request.urlopen", return_value=_fake_http_response(raw)), \
             mock.patch("fetch_qemu.verify_authenticode_signature", return_value=(True, "Valid", "Publisher")):
            exe = fetch_qemu.install_portableemu(target, url="https://example.invalid/qemu.zip", expected_sha256=sha)

        self.assertTrue(exe.is_file())
        self.assertEqual(exe.read_bytes(), b"MZ_NEW_QEMU")

    def test_missing_or_mismatched_sha256_fails_closed(self):
        zip_path = self.root / "good.zip"
        _build_zip(zip_path, {"qemu-windows/qemu-system-x86_64.exe": b"MZ_QEMU"})
        raw = zip_path.read_bytes()

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("YUMI_PORTABLEEMU_SHA256", None)
            os.environ.pop("YUMI_ALLOW_UNVERIFIED_QEMU", None)
            with self.assertRaises(fetch_qemu.IntegrityError):
                fetch_qemu.install_portableemu(self.root / "t1", url="https://example.invalid/qemu.zip")

        with mock.patch("fetch_qemu.urllib.request.urlopen", return_value=_fake_http_response(raw)):
            with self.assertRaises(fetch_qemu.IntegrityError):
                fetch_qemu.install_portableemu(
                    self.root / "t2",
                    url="https://example.invalid/qemu.zip",
                    expected_sha256="0" * 64,
                )

    def test_rejects_zip_slip_symlinks_and_unexpected_executables_before_extract(self):
        traversal_zip = self.root / "trav.zip"
        _build_zip(traversal_zip, {
            "qemu-windows/qemu-system-x86_64.exe": b"MZ",
            "../../evil.dll": b"BAD",
        })
        with self.assertRaises(fetch_qemu.IntegrityError):
            fetch_qemu.validate_qemu_zip_archive(traversal_zip)

        symlink_zip = self.root / "sym.zip"
        _build_zip(symlink_zip, {"qemu-windows/qemu-system-x86_64.exe": b"MZ"}, symlinks=["qemu-windows/link"])
        with self.assertRaises(fetch_qemu.IntegrityError):
            fetch_qemu.validate_qemu_zip_archive(symlink_zip)

        evil_exe_zip = self.root / "exe.zip"
        _build_zip(evil_exe_zip, {
            "qemu-windows/qemu-system-x86_64.exe": b"MZ",
            "qemu-windows/payload.exe": b"EVIL",
        })
        with self.assertRaises(fetch_qemu.IntegrityError):
            fetch_qemu.validate_qemu_zip_archive(evil_exe_zip)

        evil_bat_zip = self.root / "bat.zip"
        _build_zip(evil_bat_zip, {
            "qemu-windows/qemu-system-x86_64.exe": b"MZ",
            "qemu-windows/run.bat": b"@echo off",
        })
        with self.assertRaises(fetch_qemu.IntegrityError):
            fetch_qemu.validate_qemu_zip_archive(evil_bat_zip)

        # Even known upstream helper names must be rejected if misplaced inside
        # qemu-windows/ or anywhere outside their exact PortableEMU/ bundle root.
        for bad_rel in (
            "PortableEMU/qemu-windows/run-emu.cmd",
            "PortableEMU/qemu-windows/UsbDriveInfo.exe",
            "PortableEMU/other.cmd",
        ):
            bad_zip = self.root / f"misplaced_{Path(bad_rel).name}.zip"
            _build_zip(bad_zip, {
                "PortableEMU/qemu-windows/qemu-system-x86_64.exe": b"MZ",
                bad_rel: b"BAD",
            })
            with self.assertRaises(fetch_qemu.IntegrityError):
                fetch_qemu.validate_qemu_zip_archive(bad_zip)

    def test_official_portableemu_bundle_helpers_allowed_at_root_and_skipped_on_extract(self):
        zip_path = self.root / "official.zip"
        sha = _build_zip(zip_path, {
            "PortableEMU/run-emu.cmd": b"@echo off\r\n",
            "PortableEMU/UsbDriveInfo.exe": b"MZ_HELPER",
            "PortableEMU/launch.sh": b"#!/bin/sh\n",
            "PortableEMU/firmware/edk2-x86_64-code.fd": b"OVMF",
            "PortableEMU/qemu-windows/qemu-system-x86_64.exe": b"MZ_QEMU",
            "PortableEMU/qemu-windows/qemu-img.exe": b"MZ_IMG",
        })
        extract_dir = self.root / "extract_check"
        fetch_qemu._extract_validated_zip(zip_path, extract_dir)
        self.assertTrue((extract_dir / "PortableEMU" / "qemu-windows" / "qemu-system-x86_64.exe").is_file())
        self.assertFalse((extract_dir / "PortableEMU" / "run-emu.cmd").exists())
        self.assertFalse((extract_dir / "PortableEMU" / "UsbDriveInfo.exe").exists())

        raw = zip_path.read_bytes()
        target = self.root / "dest_official"
        with mock.patch("fetch_qemu.urllib.request.urlopen", return_value=_fake_http_response(raw)), \
             mock.patch("fetch_qemu.verify_authenticode_signature", return_value=(True, "NotSigned", "")):
            exe = fetch_qemu.install_portableemu(target, url="https://example.invalid/qemu.zip", expected_sha256=sha)
        self.assertTrue(exe.is_file())
        self.assertFalse((target / "PortableEMU" / "run-emu.cmd").exists())
        self.assertFalse((target / "PortableEMU" / "UsbDriveInfo.exe").exists())

    def test_max_download_size_and_atomic_rollback(self):
        # Test max download size guard
        big = b"A" * 2048
        with mock.patch("fetch_qemu.urllib.request.urlopen", return_value=_fake_http_response(big)):
            with self.assertRaises(fetch_qemu.IntegrityError):
                fetch_qemu.install_portableemu(
                    self.root / "cap",
                    url="https://example.invalid/qemu.zip",
                    expected_sha256=hashlib.sha256(big).hexdigest(),
                    max_download_bytes=512,
                )

        # Test rollback preserves previous working installation if replacement fails
        dest = self.root / "atomic_dest" / "PortableEMU" / "qemu-windows"
        dest.mkdir(parents=True)
        (dest / "qemu-system-x86_64.exe").write_bytes(b"PREVIOUS_WORKING")
        bad_src = self.root / "bad_src"
        bad_src.mkdir()
        with self.assertRaises(fetch_qemu.IntegrityError):
            fetch_qemu.atomic_install_dir(bad_src, dest)
        self.assertEqual((dest / "qemu-system-x86_64.exe").read_bytes(), b"PREVIOUS_WORKING")


class TestVentoyChecksumPolicy(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_ventoy_missing_checksum_fails_closed_unless_overridden(self):
        zip_path = self.root / "src_ventoy.zip"
        _build_zip(zip_path, {"ventoy-1.1.19/Ventoy2Disk.exe": b"MZ_VENTOY"})
        raw = zip_path.read_bytes()

        with mock.patch("fetch_ventoy.open_url", return_value=_fake_http_response(raw)):
            with self.assertRaises(fetch_ventoy.ChecksumError):
                fetch_ventoy.fetch_one(
                    "windows",
                    self.root / "out",
                    "ventoy-*-windows.zip",
                    "ventoy-{ver}-windows.zip",
                    "1.1.19",
                    "v1.1.19",
                    {},
                    "https://example.invalid",
                    allow_unverified=False,
                )

            out = fetch_ventoy.fetch_one(
                "windows",
                self.root / "out_ok",
                "ventoy-*-windows.zip",
                "ventoy-{ver}-windows.zip",
                "1.1.19",
                "v1.1.19",
                {},
                "https://example.invalid",
                allow_unverified=True,
            )
            self.assertTrue(out.is_file())

    def test_ventoy_tarball_rejects_traversal(self):
        tb = self.root / "evil.tar.gz"
        with tarfile.open(tb, "w:gz") as tf:
            info = tarfile.TarInfo("../escape.sh")
            data = b"#!/bin/sh\necho bad\n"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        with self.assertRaises(RuntimeError):
            fetch_ventoy.sanity_check(tb, "linux")


class TestDownloadToFileMaxBytes(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_download_to_file_rejects_oversized_response(self):
        q = queue.Queue()
        payload = b"X" * 4096
        with mock.patch("yumi_engine.jobs.urllib.request.urlopen", return_value=_fake_http_response(payload)):
            with self.assertRaises(jobs.DownloadError):
                jobs.download_to_file(
                    "https://example.invalid/huge.bin",
                    self.root / "huge.bin.part",
                    q,
                    label="huge.bin",
                    max_bytes=1024,
                )


if __name__ == "__main__":
    unittest.main()
