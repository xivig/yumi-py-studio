"""Automated tests for disposable-file backup/restore, clone, and partitioning helpers.

Safety: zero tests ever touch real physical disks or host volumes. All block I/O
operates strictly on temporary files inside ``tempfile.TemporaryDirectory``.
"""

from __future__ import annotations

import hashlib
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yumi_engine.imaging as imaging
import yumi_engine.jobs as jobs


class TestBackupAndRestoreDisposableFiles(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.source_disk = self.root / "disposable_src_disk.img"
        self.backup_img = self.root / "disposable_backup.img"
        self.restored_disk = self.root / "disposable_restored_disk.img"

        pattern = (b"YUMI-SECTOR-HEADER-0123456789ABCDEF" * 32)
        self.payload = pattern * 64  # ~70 KiB deterministic disk image
        self.source_disk.write_bytes(self.payload)
        self.restored_disk.write_bytes(b"\x00" * len(self.payload))

    def tearDown(self):
        self._tmp.cleanup()

    def test_raw_block_copy_and_verify_roundtrip(self):
        q = queue.Queue()
        rc, dst_bytes, sha_hex = imaging._raw_block_copy(
            str(self.source_disk),
            str(self.backup_img),
            q,
            cap_bytes=len(self.payload),
            label_prefix="Backup",
            block_size=4096,
            compute_hash=True,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(dst_bytes, len(self.payload))
        expected_sha = hashlib.sha256(self.payload).hexdigest()
        self.assertEqual(sha_hex, expected_sha)
        self.assertEqual(hashlib.sha256(self.backup_img.read_bytes()).hexdigest(), expected_sha)

        # Verify restored image against backup file
        rc_res, restored_bytes, _ = imaging._raw_block_copy(
            str(self.backup_img),
            str(self.restored_disk),
            q,
            cap_bytes=len(self.payload),
            label_prefix="Restore",
            block_size=4096,
        )
        self.assertEqual(rc_res, 0)
        self.assertEqual(restored_bytes, len(self.payload))
        ok = imaging._verify_raw_copy(
            str(self.restored_disk),
            expected_sha,
            len(self.payload),
            q,
            label_prefix="Verify",
            block_size=4096,
        )
        self.assertTrue(ok)

        # Corrupt one byte in restored disposable image and confirm verification fails
        corrupted = bytearray(self.restored_disk.read_bytes())
        corrupted[100] ^= 0xFF
        self.restored_disk.write_bytes(bytes(corrupted))
        mismatch = imaging._verify_raw_copy(
            str(self.restored_disk),
            expected_sha,
            len(self.payload),
            q,
            label_prefix="Verify",
            block_size=4096,
        )
        self.assertFalse(mismatch)


class TestPartitioningAndFormattingPlans(unittest.TestCase):
    def test_linux_reserved_space_script_and_windows_layout_parsing(self):
        script = jobs._linux_format_reserved_space_script("/dev/sdz", 2048, "exfat", "MYOS")
        self.assertIn("/dev/sdz", script)
        self.assertIn("MYOS", script)
        self.assertIn("mkfs", script.lower())

        sample_payload = {
            "Partitions": [
                {"PartitionNumber": 1, "Offset": 1048576, "Size": 28 * 1024**3, "DriveLetter": "H", "Guid": None},
                {"PartitionNumber": 2, "Offset": 28 * 1024**3 + 1048576, "Size": 32 * 1024**2, "DriveLetter": None, "Guid": None},
            ]
        }
        parsed = jobs._osimg_win_parse_layout(sample_payload)
        self.assertEqual(len(parsed["partitions"]), 2)

    def test_run_prepare_mocked_never_touches_disk(self):
        q = queue.Queue()
        with tempfile.TemporaryDirectory() as td, \
             mock.patch("yumi_engine.jobs.drive_root", return_value=Path(td)), \
             mock.patch("yumi_engine.jobs.verify_fingerprint", return_value=(True, "", {})), \
             mock.patch("yumi_engine.jobs.check_volume", return_value=""), \
             mock.patch("yumi_engine.jobs.resolve_prepare_mode_ex", return_value=("update", True)), \
             mock.patch("yumi_engine.jobs._device_is_boot_backing", return_value=False), \
             mock.patch("yumi_engine.jobs.sync_installed_txt", return_value=0), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value={"size": 16 * 1024**3}), \
             mock.patch("yumi_engine.jobs.is_elevated", return_value=True), \
             mock.patch("yumi_engine.jobs._find_windows_ventoy_zip", return_value=None), \
             mock.patch("yumi_engine.jobs.YUMI2DISK", Path(td) / "missing_Ventoy2Disk.sh"), \
             mock.patch("yumi_engine.jobs._find_ventoy2disk", return_value=None):
            jobs.run_prepare({"drive": "X:\\", "device": "/dev/sdz", "mode": "update", "fs": "exfat"}, q)

        msgs = []
        while not q.empty():
            msgs.append(q.get_nowait())
        done = [m for m in msgs if m.get("type") == "done"]
        self.assertTrue(done)
        self.assertEqual(done[-1].get("rc"), 1)


if __name__ == "__main__":
    unittest.main()
