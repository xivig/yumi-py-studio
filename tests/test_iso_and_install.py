"""Automated tests for ISO detection, interrupted installs, FAT32 limits, and persistence."""

from __future__ import annotations

import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yumi_engine.core as core
import yumi_engine.drives as drives
import yumi_engine.imaging as imaging
import yumi_engine.jobs as jobs


def _drain_q(q: queue.Queue) -> list[dict]:
    items = []
    while True:
        try:
            items.append(q.get_nowait())
        except queue.Empty:
            return items


class TestIsoDetectionAndClassification(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_match_distro_common_filenames(self):
        ubuntu = core.match_distro_by_filename("ubuntu-24.04.1-desktop-amd64.iso")
        self.assertIsNotNone(ubuntu)
        self.assertIn("ubuntu", ubuntu["name"].lower())

        gparted = core.match_distro_by_filename("gparted-live-1.6.0-10-amd64.iso")
        self.assertIsNotNone(gparted)
        self.assertIn("gparted", gparted["name"].lower())

    def test_scan_installed_details_handles_catalog_and_unlisted(self):
        yroot = drives.yumi_root(self.root)
        cat_dir = yroot / "Linux-ISOs"
        cat_dir.mkdir(parents=True)
        iso_file = cat_dir / "gparted-live-1.6.0-amd64.iso"
        iso_file.write_bytes(b"ISO9660_PLACEHOLDER")
        unlisted_dir = yroot / "Unlisted-ISOs"
        unlisted_dir.mkdir(parents=True)
        (unlisted_dir / "custom-rescue-2026.iso").write_bytes(b"CUSTOM_ISO")

        details = drives.scan_installed_details(self.root)
        names = {d["filename"] for d in details}
        self.assertIn("gparted-live-1.6.0-amd64.iso", names)
        self.assertIn("custom-rescue-2026.iso", names)


class TestInterruptedInstallAndFat32Limits(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.drive = self.root / "usb"
        (self.drive / "YUMI").mkdir(parents=True)
        self.src_iso = self.root / "ubuntu-24.04-desktop-amd64.iso"
        self.src_iso.write_bytes(b"DUMMY_ISO_BYTES" * 1024)

    def tearDown(self):
        self._tmp.cleanup()

    def test_interrupted_install_removes_partial_file(self):
        q = queue.Queue()

        def failing_copy(*_args, **_kwargs):
            # Simulate partial .yumi-copy file created before failure
            part = self.drive / "YUMI" / "Linux-ISOs" / (self.src_iso.name + drives.COPY_TMP_SUFFIX)
            part.parent.mkdir(parents=True, exist_ok=True)
            part.write_bytes(b"HALF_WRITTEN")
            raise OSError("Simulated I/O disconnect")

        with mock.patch("yumi_engine.jobs._guard_volume", return_value=True), \
             mock.patch("yumi_engine.jobs.check_volume", return_value=""), \
             mock.patch("yumi_engine.jobs._ensure_drive_writable"), \
             mock.patch("yumi_engine.jobs.shutil.copy2", side_effect=failing_copy):
            jobs.run_install(
                {
                    "drive": str(self.drive),
                    "iso": str(self.src_iso),
                    "category": "Linux-ISOs",
                    "distroName": "Ubuntu Desktop",
                    "persistMb": 0,
                },
                q,
            )

        msgs = _drain_q(q)
        done = [m for m in msgs if m.get("type") == "done"]
        self.assertTrue(done and done[-1]["rc"] != 0)
        final_iso = self.drive / "YUMI" / "Linux-ISOs" / self.src_iso.name
        part_iso = self.drive / "YUMI" / "Linux-ISOs" / (self.src_iso.name + drives.COPY_TMP_SUFFIX)
        self.assertFalse(final_iso.exists())
        self.assertFalse(part_iso.exists())

    def test_fat32_4gb_single_file_limit_error(self):
        with mock.patch("yumi_engine.imaging._is_fat32_fs", return_value=True):
            err = jobs._fat32_file_limit_error(
                self.drive,
                imaging.FAT32_MAX_FILE_BYTES + 1024,
                label="Win11.iso",
                persist_mb=0,
            )
            self.assertIn("FAT32", err)

            ok = jobs._fat32_file_limit_error(
                self.drive,
                1024 * 1024,
                label="tiny.iso",
                persist_mb=0,
            )
            self.assertEqual(ok, "")


class TestPersistenceCreation(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "YUMI" / "Linux-ISOs").mkdir(parents=True)
        (self.root / "ventoy").mkdir(parents=True)
        self.iso = self.root / "ubuntu.iso"
        self.iso.write_bytes(b"UBUNTU_PAYLOAD" * 512)

    def tearDown(self):
        self._tmp.cleanup()

    def test_finalize_install_entry_writes_ventoy_persistence_json(self):
        dest_dir = self.root / "YUMI" / "Linux-ISOs"
        dest_iso = dest_dir / "ubuntu-24.04.iso"
        dest_iso.write_bytes(b"ISO_OK")
        backend = dest_dir / drives.backend_filename("ubuntu-24.04.iso", ".dat")
        drives.create_zero_filled_file(backend, 1)
        self.assertTrue(backend.is_file())
        self.assertEqual(backend.stat().st_size, 1024 * 1024)

        q = queue.Queue()
        fake_proc = mock.MagicMock()
        fake_proc.stdin = mock.MagicMock()
        fake_proc.stdout = iter([])
        fake_proc.returncode = 0
        with mock.patch("yumi_engine.jobs.check_volume", return_value=""), \
             mock.patch("yumi_engine.jobs.sync_installed_txt", return_value=None), \
             mock.patch("yumi_engine.jobs._popen", return_value=fake_proc):
            jobs._finalize_install_entry(
                self.root,
                dest_dir,
                "Linux-ISOs",
                "ubuntu-24.04.iso",
                "Ubuntu",
                1,
                q,
            )

        msgs = _drain_q(q)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs), msgs)
        vj = json.loads(drives.ventoy_json_path(self.root).read_text(encoding="utf-8"))
        entries = vj.get("persistence", [])
        self.assertTrue(any(e.get("image", "").endswith("ubuntu-24.04.iso") for e in entries if isinstance(e, dict)))


if __name__ == "__main__":
    unittest.main()
