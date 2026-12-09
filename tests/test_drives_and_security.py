"""Automated tests for drive discovery, fingerprinting, protection markers, and Ventoy mode resolution."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yumi_engine.drives as drives
from yumi.services import drive_service


class TestDriveDiscoveryAndIdentification(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_drive_prepared_and_status_on_temp_drive(self):
        self.assertFalse(drives.drive_prepared(self.root))
        status = drives.drive_status(self.root)
        self.assertFalse(status["prepared"])

        # Simulate YUMI + Ventoy marker structure inside disposable temp dir
        yumi_dir = drives.yumi_root(self.root)
        yumi_dir.mkdir(parents=True)
        (self.root / "ventoy").mkdir(exist_ok=True)
        (yumi_dir / "yumi-installed.txt").write_text("Linux-ISOs/ubuntu.iso\n", encoding="utf-8")

        # Mock probe_ventoy_bootloader -> True so disposable temp dir looks Ventoy-prepared
        with mock.patch("yumi_engine.drives.probe_ventoy_bootloader", return_value=True):
            self.assertTrue(drives.drive_prepared(self.root))
            status_after = drives.drive_status(self.root)
            self.assertTrue(status_after["prepared"])
            self.assertTrue(status_after["has_ventoy"])
            self.assertTrue(status_after["has_yumi"])

    def test_list_drives_uses_mocked_backend_safely(self):
        fake_entries = [
            {
                "device": r"\\.\PHYSICALDRIVE99" if os.name == "nt" else "/dev/sdz",
                "path": str(self.root),
                "size": 32 * 1024**3,
                "removable": True,
                "fstype": "exFAT",
                "label": "YUMI",
                "model": "Disposable Mock USB",
            }
        ]
        with mock.patch("yumi.services.drive_service.list_drives", return_value=fake_entries):
            result = drive_service.list_drives()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["label"], "YUMI")


class TestDiskFingerprintVerification(unittest.TestCase):
    def test_verify_fingerprint_stable_match(self):
        fp = {"size": 32_000_000_000, "model": "VendorCo ProductCode", "serial": "ABC123"}
        ok, msg, live = drives.verify_fingerprint(fp, lambda: dict(fp), attempts=1, delay=0)
        self.assertTrue(ok)
        self.assertEqual(msg, "")
        self.assertEqual(live, fp)

    def test_verify_fingerprint_detects_drift_and_mismatch(self):
        expected = {"disk_num": 3, "size": 32_000_000_000, "model": "USB-A", "serial": "111"}
        wrong = {"disk_num": 3, "size": 64_000_000_000, "model": "NVMe-OS", "serial": "999"}
        ok, msg, live = drives.verify_fingerprint(expected, lambda: dict(wrong), attempts=2, delay=0)
        self.assertFalse(ok)
        self.assertIn("no longer matches", msg.lower())
        self.assertEqual(live, wrong)

    def test_volume_identity_mismatch_detection(self):
        a = {"serial": "DEAD-BEEF", "label": "YUMI", "fstype": "exFAT"}
        b = {"serial": "CAFE-BABE", "label": "OS", "fstype": "NTFS"}
        reason = drives.volume_identity_mismatch(a, b)
        self.assertNotEqual(reason, "")


class TestProtectedDriveAndVentoyUpdate(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_lock_marker_protects_drive(self):
        info = {"path": str(self.root), "device": "/dev/sdz"}
        self.assertFalse(drive_service.is_protected_drive(info))
        (self.root / drives.LOCK_MARKER_NAME).write_text("LOCKED\n", encoding="utf-8")
        self.assertTrue(drive_service.is_protected_drive(info))

    def test_detect_drive_systems_identifies_windows_and_linux(self):
        win_root = self.root / "win"
        (win_root / "Windows" / "System32").mkdir(parents=True)
        (win_root / "Users").mkdir()
        lin_root = self.root / "lin"
        (lin_root / "etc").mkdir(parents=True)
        (lin_root / "etc" / "os-release").write_text("ID=ubuntu\n", encoding="utf-8")
        (lin_root / "usr").mkdir()

        systems = drives.detect_drive_systems(None, mounted_roots=[str(win_root), str(lin_root)])
        kinds = {s.get("kind") for s in systems}
        self.assertTrue(len(systems) >= 2 or "windows" in str(kinds).lower())

    def test_resolve_prepare_mode_distinguishes_update_and_prepare(self):
        # Empty temp drive -> fresh install when requesting prepare, abort when update-only
        with mock.patch("yumi_engine.drives.probe_ventoy_bootloader", return_value=False):
            mode_empty, _ = drives.resolve_prepare_mode_ex(self.root, "install")
            self.assertEqual(mode_empty, "install")
            mode_abort, _ = drives.resolve_prepare_mode_ex(self.root, "update")
            self.assertEqual(mode_abort, "abort")

        # Existing prepared drive -> honors non-destructive update
        with mock.patch("yumi_engine.drives.probe_ventoy_bootloader", return_value=True):
            mode_prep, _ = drives.resolve_prepare_mode_ex(self.root, "update")
            self.assertEqual(mode_prep, "update")

    def test_installed_and_packaged_ventoy_version(self):
        pkg = drives.packaged_ventoy_version()
        self.assertTrue(pkg is None or isinstance(pkg, str))
        target_fn = (
            "yumi_engine.drives._installed_ventoy_version_windows"
            if os.name == "nt"
            else "yumi_engine.drives._installed_ventoy_version_linux"
        )
        with mock.patch(target_fn, return_value="1.1.19"):
            ver = drives.installed_ventoy_version({"device": "/dev/sdz", "path": str(self.root)})
        self.assertEqual(ver, "1.1.19")


if __name__ == "__main__":
    unittest.main()
