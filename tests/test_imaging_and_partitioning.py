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

    def test_raw_block_copy_defer_head_writes_sector_zero_last_and_protects_cancel(self):
        class _RecordingEndpoint:
            def __init__(self, buf: bytearray):
                self.buf = buf
                self.pos = 0
                self.write_offsets: list[int] = []
                self.flushed = False

            def seek(self, pos: int):
                self.pos = pos

            def write(self, data: bytes) -> int:
                self.write_offsets.append(self.pos)
                end = self.pos + len(data)
                if end > len(self.buf):
                    self.buf.extend(b"\x00" * (end - len(self.buf)))
                self.buf[self.pos:end] = data
                self.pos = end
                return len(data)

            def flush(self):
                self.flushed = True

            def close(self):
                pass

        q = queue.Queue()
        buf = bytearray(len(self.payload))
        ep = _RecordingEndpoint(buf)
        rc, copied, sha_hex = imaging._raw_block_copy(
            str(self.source_disk),
            "ignored",
            q,
            cap_bytes=len(self.payload),
            label_prefix="Clone",
            block_size=4096,
            compute_hash=True,
            dst_handle=ep,
            defer_head=True,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(copied, len(self.payload))
        self.assertEqual(sha_hex, hashlib.sha256(self.payload).hexdigest())
        self.assertEqual(bytes(buf), self.payload)
        self.assertGreater(len(ep.write_offsets), 1)
        self.assertEqual(ep.write_offsets[0], 4096)
        self.assertEqual(ep.write_offsets[-1], 0)
        self.assertTrue(ep.flushed)

        # Cancelled mid-copy: sector 0 must still be zeros (uncommitted)
        import threading
        ev = threading.Event()
        buf2 = bytearray(len(self.payload))

        class _CancellingEndpoint(_RecordingEndpoint):
            def write(self, data: bytes) -> int:
                res = super().write(data)
                ev.set()
                return res

        ep2 = _CancellingEndpoint(buf2)
        rc2, copied2, sha2 = imaging._raw_block_copy(
            str(self.source_disk),
            "ignored",
            queue.Queue(),
            cap_bytes=len(self.payload),
            label_prefix="Clone",
            block_size=4096,
            compute_hash=True,
            cancel_event=ev,
            dst_handle=ep2,
            defer_head=True,
        )
        self.assertEqual(rc2, 2)
        self.assertIsNone(sha2)
        self.assertEqual(bytes(buf2[:4096]), b"\x00" * 4096)
        self.assertNotIn(0, ep2.write_offsets)

    def test_flash_write_image_defers_sector_zero_for_multiblock_images(self):
        img = self.root / "multiblock.img"
        payload = (b"BOOT-MBR-AND-PART-" * 2048) + (b"TAIL-DATA-" * 1024)
        img.write_bytes(payload)
        buf = bytearray(len(payload) + 4096)
        write_offsets: list[int] = []

        class _FakeHandle:
            def __init__(self):
                self.pos = 0
            def seek(self, pos: int):
                self.pos = pos
            def write(self, data: bytes) -> int:
                write_offsets.append(self.pos)
                end = self.pos + len(data)
                buf[self.pos:end] = data
                self.pos = end
                return len(data)
            def flush(self):
                pass

        with mock.patch("yumi_engine.imaging._FLASH_BLOCK", 4096), \
             mock.patch("yumi_engine.imaging._FLASH_ALIGN", 512):
            rc, written, sha_hex = imaging._flash_write_image(
                _FakeHandle(), str(img), len(payload), len(buf), queue.Queue()
            )
        self.assertEqual(rc, 0)
        self.assertEqual(written, len(payload))
        self.assertEqual(sha_hex, hashlib.sha256(payload).hexdigest())
        self.assertEqual(bytes(buf[:len(payload)]), payload)
        self.assertGreater(len(write_offsets), 1)
        self.assertEqual(write_offsets[0], 4096)
        self.assertEqual(write_offsets[-1], 0)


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

    def test_drive_lock_marker_ignores_raw_volume_winerror_1005(self):
        from yumi_engine import drives
        err_1005 = OSError(22, "The volume does not contain a recognized file system.")
        err_1005.winerror = 1005
        with mock.patch("yumi_engine.drives.os.scandir", side_effect=err_1005), \
             mock.patch("yumi_engine.drives.ignored") as mock_ign:
            self.assertIsNone(drives._drive_lock_marker_name("F:\\"))
        mock_ign.assert_not_called()

    def test_wmi_fallback_handle_and_raw_block_copy_emit_logs(self):
        fake_h = mock.MagicMock()
        q = queue.Queue()
        with mock.patch("yumi_engine.imaging._Win32RawHandle", return_value=fake_h), \
             mock.patch("yumi_engine.imaging._handle_query_identity", return_value=None), \
             mock.patch("yumi_engine.imaging._handle_query_length", return_value=None), \
             mock.patch("yumi_engine.imaging._windows_disk_identity_by_index", return_value={
                 "model": "USB Test Disk", "serial": "SER123", "size_gb": 16.0,
             }):
            h, reason = imaging._open_and_verify_raw_disk_handle(6, "SER123", 16.0, q)
        self.assertIs(h, fake_h)
        self.assertEqual(reason, "")
        logs = []
        while not q.empty():
            m = q.get_nowait()
            if m.get("type") == "log":
                logs.append(m.get("text", ""))
        self.assertTrue(any("falling back to WMI" in t for t in logs))
        self.assertTrue(any("verified via WMI" in t for t in logs))

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "copy_src.bin"
            dst = Path(td) / "copy_dst.bin"
            src.write_bytes(b"ABCD" * 2048)
            q2 = queue.Queue()
            rc, copied, _ = imaging._raw_block_copy(
                str(src), str(dst), q2, cap_bytes=8192, block_size=2048,
                label_prefix="Cloning", defer_head=False,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(copied, 8192)
        msgs = []
        while not q2.empty():
            msgs.append(q2.get_nowait())
        self.assertTrue(any(m.get("type") == "log" and "Cloning started" in m.get("text", "") for m in msgs))
        self.assertTrue(any(m.get("type") == "progress" for m in msgs))

    def test_double_buffered_raw_copy_with_defer_head_and_mbr_tail_trim(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "disk_src.bin"
            dst = Path(td) / "disk_dst.bin"
            payload = (b"BOOTMBR!" * 512) + (b"DATAPAYLOAD_" * 1500)
            src.write_bytes(payload)
            q = queue.Queue()
            rc, copied, digest = imaging._raw_block_copy(
                str(src), str(dst), q, cap_bytes=len(payload), block_size=4096,
                compute_hash=True, label_prefix="Cloning", defer_head=True,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(copied, len(payload))
            self.assertEqual(dst.read_bytes(), payload)
            import hashlib
            self.assertEqual(digest, hashlib.sha256(payload).hexdigest())

            # MBR disk with trailing unallocated space gets trimmed; GPT disk stays full length
            mbr_img = Path(td) / "mbr.bin"
            mbr_img.write_bytes(b"\x00" * 1024)
            q_trim = queue.Queue()
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.imaging._windows_partition_layout", return_value=[(1048576, 1024**3)]):
                trimmed = imaging._mbr_trimmed_clone_bytes(str(mbr_img), 64 * 1024**3, "7", q_trim)
            self.assertEqual(trimmed, 1048576 + 1024**3 + 4 * 1024 * 1024)

            gpt_img = Path(td) / "gpt.bin"
            gpt_img.write_bytes((b"\x00" * 512) + b"EFI PART" + (b"\x00" * 504))
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.imaging._windows_partition_layout", return_value=[(1048576, 1024**3)]):
                untrimmed = imaging._mbr_trimmed_clone_bytes(str(gpt_img), 64 * 1024**3, "7", q_trim)
            self.assertEqual(untrimmed, 64 * 1024**3)

    def test_fast_ventoy_clone_copies_used_files_and_verifies_without_raw_disk_copy(self):
        with tempfile.TemporaryDirectory() as td:
            src_dir = Path(td) / "src_usb"
            dst_dir = Path(td) / "dst_usb"
            (src_dir / "ventoy").mkdir(parents=True)
            (src_dir / "YUMI" / "Linux-ISOs").mkdir(parents=True)
            (src_dir / "System Volume Information").mkdir(parents=True)
            (src_dir / "ventoy" / "ventoy.json").write_text('{"theme":{}}', encoding="utf-8")
            (src_dir / "YUMI" / "Linux-ISOs" / "alpine.iso").write_bytes(b"ISO_DATA_" * 4096)
            (src_dir / "System Volume Information" / "skip.bin").write_bytes(b"SKIP_ME")
            dst_dir.mkdir(parents=True)

            def _fake_prepare(prep_body, prep_q):
                prep_q.put({"type": "log", "text": "Mock Ventoy installed on destination"})
                prep_q.put({"type": "done", "rc": 0, "device": str(dst_dir)})

            q = queue.Queue()
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
                 mock.patch("yumi_engine.imaging._guard_job_target", return_value={"size_bytes": 32 * 1024**3}), \
                 mock.patch("yumi_engine.imaging._check_target", return_value=(True, "", {})), \
                 mock.patch("yumi_engine.imaging._windows_disk_identity_by_index", return_value={"serial": "SER_DST", "size_gb": 32.0}), \
                 mock.patch("yumi_engine.imaging._raw_block_copy") as mock_raw, \
                 mock.patch("yumi_engine.jobs.run_prepare", side_effect=_fake_prepare):
                imaging.run_clone_drive({
                    "srcDevice": "7", "dstDevice": "6",
                    "srcBytes": 128 * 1024**3, "dstBytes": 32 * 1024**3,
                    "srcPath": str(src_dir), "srcHasVentoy": True,
                    "srcFs": "EXFAT", "srcLabel": "YUMI",
                    "fastClone": True, "verify": True, "expectedSerial": "SER_DST",
                }, q)

            mock_raw.assert_not_called()
            self.assertEqual(
                (dst_dir / "YUMI" / "Linux-ISOs" / "alpine.iso").read_bytes(),
                (src_dir / "YUMI" / "Linux-ISOs" / "alpine.iso").read_bytes(),
            )
            self.assertFalse((dst_dir / "System Volume Information" / "skip.bin").exists())
            msgs = []
            while not q.empty():
                msgs.append(q.get_nowait())
            done = [m for m in msgs if m.get("type") == "done"]
            self.assertTrue(done and done[-1].get("rc") == 0)

    def test_fast_general_filesystem_clone_formats_and_copies_files_only(self):
        with tempfile.TemporaryDirectory() as td:
            src_dir = Path(td) / "src_plain"
            dst_dir = Path(td) / "dst_plain"
            (src_dir / "Docs").mkdir(parents=True)
            (src_dir / "Docs" / "notes.txt").write_bytes(b"FILE_ONLY_CLONE_" * 512)
            dst_dir.mkdir(parents=True)

            q = queue.Queue()
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
                 mock.patch("yumi_engine.imaging._guard_job_target", return_value={"size_bytes": 32 * 1024**3}), \
                 mock.patch("yumi_engine.imaging._windows_partition_layout", return_value=[(1048576, 64 * 1024**3)]), \
                 mock.patch("yumi_engine.imaging._check_target", return_value=(True, "", {})), \
                 mock.patch("yumi_engine.imaging._windows_disk_identity_by_index", return_value={"serial": "SER_DST", "size_gb": 32.0}), \
                 mock.patch("yumi_engine.imaging._diskpart_clear_readonly", return_value=0), \
                 mock.patch("yumi_engine.imaging._run_diskpart_lines", return_value=0) as mock_dp, \
                 mock.patch("yumi_engine.imaging._wait_for_disk_volume", return_value=True), \
                 mock.patch("yumi_engine.imaging._win_disk_drive_letter", return_value="Z:"), \
                 mock.patch("yumi_engine.imaging._copy_mbr_bootcode_if_bios"), \
                 mock.patch("yumi_engine.imaging._raw_block_copy") as mock_raw, \
                 mock.patch("yumi_engine.imaging.drive_root", side_effect=lambda p, readonly=False: src_dir if str(p) == str(src_dir) else dst_dir):
                imaging.run_clone_drive({
                    "srcDevice": "7", "dstDevice": "6",
                    "srcBytes": 128 * 1024**3, "dstBytes": 32 * 1024**3,
                    "srcPath": str(src_dir), "srcHasVentoy": False,
                    "srcFs": "EXFAT", "srcLabel": "DATAUSB",
                    "fastClone": True, "verify": True, "expectedSerial": "SER_DST",
                }, q)

            mock_raw.assert_not_called()
            self.assertEqual(mock_dp.call_count, 2)
            self.assertEqual(
                (dst_dir / "Docs" / "notes.txt").read_bytes(),
                (src_dir / "Docs" / "notes.txt").read_bytes(),
            )
            msgs = []
            while not q.empty():
                msgs.append(q.get_nowait())
            done = [m for m in msgs if m.get("type") == "done"]
            self.assertTrue(done and done[-1].get("rc") == 0)

    def test_fast_clone_gpt_msr_plus_data_skips_full_raw_copy(self):
        """GPT disks with a 16 MB MSR partition + main data volume must Fast Clone files only."""
        with tempfile.TemporaryDirectory() as td:
            src_dir = Path(td) / "src_gpt"
            dst_dir = Path(td) / "dst_gpt"
            src_dir.mkdir(parents=True)
            dst_dir.mkdir(parents=True)
            (src_dir / "payload.bin").write_bytes(b"BANDHU_200MB_" * 1024)

            gpt_parts = [
                (17408, 16 * 1024 * 1024),              # 16 MB MSR (empty)
                (16 * 1024 * 1024 + 65536, 58 * 1024**3),  # 58 GB Data
            ]
            part_info = {"disk_style": "gpt", "has_vtoyefi": False, "aux_fat": None, "unsupported_multi": False}

            q = queue.Queue()
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
                 mock.patch("yumi_engine.imaging._guard_job_target", return_value={"size_bytes": 58 * 1024**3}), \
                 mock.patch("yumi_engine.imaging._windows_partition_layout", return_value=gpt_parts), \
                 mock.patch("yumi_engine.imaging._inspect_source_partitions", return_value=part_info), \
                 mock.patch("yumi_engine.imaging._check_target", return_value=(True, "", {})), \
                 mock.patch("yumi_engine.imaging._windows_disk_identity_by_index", return_value={"serial": "SER6", "size_gb": 57.8}), \
                 mock.patch("yumi_engine.imaging._diskpart_clear_readonly", return_value=0), \
                 mock.patch("yumi_engine.imaging._run_diskpart_lines", return_value=0), \
                 mock.patch("yumi_engine.imaging._wait_for_disk_volume", return_value=True), \
                 mock.patch("yumi_engine.imaging._win_disk_drive_letter", return_value="Z:"), \
                 mock.patch("yumi_engine.imaging._copy_mbr_bootcode_if_bios"), \
                 mock.patch("yumi_engine.imaging._raw_block_copy") as mock_raw, \
                 mock.patch("yumi_engine.imaging.drive_root", side_effect=lambda p, readonly=False: src_dir if str(p) == str(src_dir) else dst_dir):
                imaging.run_clone_drive({
                    "srcDevice": "7", "dstDevice": "6",
                    "srcBytes": 58 * 1024**3, "dstBytes": 58 * 1024**3,
                    "srcPath": str(src_dir), "srcHasVentoy": False,
                    "srcFs": "FAT32", "srcLabel": "BANDHU",
                    "fastClone": True, "verify": True, "expectedSerial": "SER6",
                }, q)

            mock_raw.assert_not_called()
            self.assertEqual((dst_dir / "payload.bin").read_bytes(), (src_dir / "payload.bin").read_bytes())
            msgs = []
            while not q.empty():
                msgs.append(q.get_nowait())
            done = [m for m in msgs if m.get("type") == "done"]
            self.assertTrue(done and done[-1].get("rc") == 0)

    def test_fast_clone_small_fat_helper_and_bare_vtoyefi_detection(self):
        """Small <=512 MB FAT helper partitions clone alongside files without copying 58 GB empty volume."""
        with tempfile.TemporaryDirectory() as td:
            src_dir = Path(td) / "src_rufus"
            dst_dir = Path(td) / "dst_rufus"
            src_dir.mkdir(parents=True)
            dst_dir.mkdir(parents=True)
            (src_dir / "boot.dat").write_bytes(b"BOOT_" * 512)

            rufus_parts = [
                (1048576, 57 * 1024**3),
                (57 * 1024**3 + 1048576, 1024 * 1024),  # 1 MB UEFI:NTFS helper
            ]
            part_info = {
                "disk_style": "mbr",
                "has_vtoyefi": False,
                "aux_fat": (57 * 1024**3 + 1048576, 1024 * 1024, "fat"),
                "unsupported_multi": False,
            }

            q = queue.Queue()
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
                 mock.patch("yumi_engine.imaging._guard_job_target", return_value={"size_bytes": 58 * 1024**3}), \
                 mock.patch("yumi_engine.imaging._windows_partition_layout", return_value=rufus_parts), \
                 mock.patch("yumi_engine.imaging._inspect_source_partitions", return_value=part_info), \
                 mock.patch("yumi_engine.imaging._append_windows_tail_partition", return_value=True) as mock_append, \
                 mock.patch("yumi_engine.imaging._check_target", return_value=(True, "", {})), \
                 mock.patch("yumi_engine.imaging._windows_disk_identity_by_index", return_value={"serial": "SER6", "size_gb": 57.8}), \
                 mock.patch("yumi_engine.imaging._diskpart_clear_readonly", return_value=0), \
                 mock.patch("yumi_engine.imaging._run_diskpart_lines", return_value=0), \
                 mock.patch("yumi_engine.imaging._wait_for_disk_volume", return_value=True), \
                 mock.patch("yumi_engine.imaging._win_disk_drive_letter", return_value="Z:"), \
                 mock.patch("yumi_engine.imaging._copy_mbr_bootcode_if_bios"), \
                 mock.patch("yumi_engine.imaging._raw_block_copy") as mock_raw, \
                 mock.patch("yumi_engine.imaging.drive_root", side_effect=lambda p, readonly=False: src_dir if str(p) == str(src_dir) else dst_dir):
                imaging.run_clone_drive({
                    "srcDevice": "7", "dstDevice": "6",
                    "srcBytes": 58 * 1024**3, "dstBytes": 58 * 1024**3,
                    "srcPath": str(src_dir), "srcHasVentoy": False,
                    "srcFs": "NTFS", "srcLabel": "BANDHU",
                    "fastClone": True, "verify": True, "expectedSerial": "SER6",
                }, q)

            mock_raw.assert_not_called()
            mock_append.assert_called_once()
            self.assertEqual((dst_dir / "boot.dat").read_bytes(), (src_dir / "boot.dat").read_bytes())

            # Multi-OS (>512 MB second partition) must still safely require sector-by-sector clone
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True):
                big_multi = imaging._inspect_source_partitions("7", [(1048576, 4 * 1024**3), (5 * 1024**3, 8 * 1024**3)])
            self.assertTrue(big_multi["unsupported_multi"])

    def test_gpt_and_mbr_binary_layout_builders_are_valid(self):
        import struct
        import zlib
        total_sectors = (512 * 1024 * 1024) // 512
        gpt = imaging._build_gpt_layout_blobs(
            total_sectors,
            [(2048, 2048 + 260 * 2048 - 1, "efi", "EFI system partition"),
             (2048 + 260 * 2048, total_sectors - 4096, "data", "Basic data partition")],
        )
        self.assertEqual(len(gpt["pmbr"]), 512)
        self.assertEqual(gpt["pmbr"][510:512], b"\x55\xAA")
        self.assertEqual(gpt["pmbr"][450], 0xEE)
        ph = gpt["primary_hdr"]
        self.assertEqual(ph[:8], b"EFI PART")
        expected_ecrc = zlib.crc32(gpt["entries"]) & 0xFFFFFFFF
        self.assertEqual(struct.unpack_from("<I", ph, 88)[0], expected_ecrc)
        zeroed = ph[:16] + b"\x00\x00\x00\x00" + ph[20:92]
        self.assertEqual(struct.unpack_from("<I", ph, 16)[0], zlib.crc32(zeroed) & 0xFFFFFFFF)
        bh = gpt["backup_hdr"]
        self.assertEqual(bh[:8], b"EFI PART")
        self.assertEqual(struct.unpack_from("<Q", bh, 24)[0], total_sectors - 1)

        mbr = imaging._build_mbr_layout_blob(
            total_sectors,
            [(2048, 100000, 0x07, True), (102048, 2048, 0xEF, False)],
        )
        self.assertEqual(len(mbr), 512)
        self.assertEqual(mbr[510:512], b"\x55\xAA")
        self.assertEqual(mbr[446], 0x80)
        self.assertEqual(mbr[450], 0x07)
        self.assertEqual(mbr[466], 0xEF)

        # Verify Win32 IOCTL_DISK_CREATE_DISK & IOCTL_DISK_SET_DRIVE_LAYOUT_EX struct sizes (48 + 2*144 = 336)
        cbuf_gpt, lbuf_gpt = imaging._build_win32_create_disk_and_layout_ex(
            total_sectors, True,
            [(2048, 2048 + 260 * 2048 - 1, "efi", "EFI system partition"),
             (2048 + 260 * 2048, total_sectors - 4096, "data", "Basic data partition")],
        )
        self.assertEqual(len(cbuf_gpt), 24)
        self.assertEqual(len(lbuf_gpt), 48 + 2 * 144)
        parsed_gpt = imaging.drives._parse_drive_layout_ex(lbuf_gpt) if hasattr(imaging, "drives") else __import__("yumi_engine.drives", fromlist=["_parse_drive_layout_ex"])._parse_drive_layout_ex(lbuf_gpt)
        self.assertEqual(parsed_gpt["style"], 1)
        self.assertEqual(len(parsed_gpt["partitions"]), 2)

        # Verify tail GPT & MBR partition patchers preserve partition 1 and append slot 1
        gpt_single = imaging._build_gpt_layout_blobs(
            total_sectors, [(2048, 200000, "data", "Basic data partition")]
        )
        patched_gpt = imaging._patch_gpt_append_tail_partition(
            gpt_single["primary_hdr"], gpt_single["entries"],
            200704, 200704 + 260 * 2048 - 1, "efi", "EFI system partition",
        )
        self.assertEqual(patched_gpt["entries"][:128], gpt_single["entries"][:128])
        self.assertEqual(struct.unpack_from("<Q", patched_gpt["entries"], 128 + 32)[0], 200704)
        self.assertEqual(patched_gpt["backup_hdr"][:8], b"EFI PART")

        mbr_single = imaging._build_mbr_layout_blob(total_sectors, [(2048, 100000, 0x07, True)])
        patched_mbr = imaging._patch_mbr_append_tail_partition(mbr_single, 102400, 2048, 0xEF)
        self.assertEqual(patched_mbr[:462], mbr_single[:462])
        self.assertEqual(patched_mbr[466], 0xEF)
        cbuf_mbr, lbuf_mbr = imaging._build_win32_create_disk_and_layout_ex(
            total_sectors, False,
            [(2048, 100000, 0x07, True), (102048, 2048, 0xEF, False)],
        )
        self.assertEqual(len(cbuf_mbr), 24)
        self.assertEqual(len(lbuf_mbr), 48 + 2 * 144)

    def test_fast_file_backup_zip_and_restore_skip_empty_volume(self):
        """File-only .zip backup archives actual files+manifest without reading raw sectors, and restores cleanly."""
        with tempfile.TemporaryDirectory() as td:
            src_dir = Path(td) / "src_usb"
            dst_dir = Path(td) / "dst_usb"
            svi_dir = src_dir / "System Volume Information"
            (src_dir / "Docs").mkdir(parents=True)
            svi_dir.mkdir(parents=True)
            dst_dir.mkdir(parents=True)
            payload = b"BACKUP_FILE_CONTENT_" * 512
            (src_dir / "Docs" / "notes.txt").write_bytes(payload)
            (svi_dir / "skip.bin").write_bytes(b"NOPE" * 100)
            zip_out = Path(td) / "bandhu-backup.zip"

            q_bk = queue.Queue()
            with mock.patch("yumi_engine.imaging._raw_block_copy") as mock_raw, \
                 mock.patch("yumi_engine.imaging.drive_root", return_value=src_dir):
                imaging.run_backup_drive({
                    "device": "7",
                    "imgPath": str(zip_out),
                    "totalBytes": 58 * 1024**3,
                    "fastBackup": True,
                    "srcPath": str(src_dir),
                    "srcFs": "NTFS",
                    "srcLabel": "BANDHU",
                    "srcHasVentoy": False,
                    "verify": True,
                }, q_bk)

            mock_raw.assert_not_called()
            self.assertTrue(zip_out.is_file())
            summary = imaging.inspect_zip_backup(str(zip_out))
            self.assertIsNotNone(summary)
            self.assertEqual(summary["format"], "yumi-file-backup-v1")
            self.assertEqual(summary["file_count"], 1)
            self.assertIn("Docs/notes.txt", summary["files"])

            q_rs = queue.Queue()
            with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
                 mock.patch("yumi_engine.imaging._guard_job_target", return_value={"size_bytes": 58 * 1024**3}), \
                 mock.patch("yumi_engine.imaging._windows_disk_identity_by_index", return_value={"serial": "SER6"}), \
                 mock.patch("yumi_engine.imaging._diskpart_clear_readonly", return_value=0), \
                 mock.patch("yumi_engine.imaging._run_diskpart_lines", return_value=0), \
                 mock.patch("yumi_engine.imaging._wait_for_disk_volume", return_value=True), \
                 mock.patch("yumi_engine.imaging._win_disk_drive_letter", return_value="Z:"), \
                 mock.patch("yumi_engine.imaging.drive_root", return_value=dst_dir):
                imaging.run_flash_image({
                    "device": "6",
                    "imgPath": str(zip_out),
                    "driveBytes": 58 * 1024**3,
                    "verify": True,
                    "expectedSerial": "SER6",
                }, q_rs)

            self.assertEqual((dst_dir / "Docs" / "notes.txt").read_bytes(), payload)
            self.assertFalse((dst_dir / "__yumi_backup_manifest__.json").exists())
            msgs = []
            while not q_rs.empty():
                msgs.append(q_rs.get_nowait())
            done = [m for m in msgs if m.get("type") == "done"]
            self.assertTrue(done and done[-1].get("rc") == 0)

            # ZipSlip path check
            self.assertIsNone(imaging._safe_zip_relpath("../evil.txt"))
            self.assertIsNone(imaging._safe_zip_relpath("C:\\evil.txt"))
            self.assertEqual(imaging._safe_zip_relpath("/Docs\\ok.txt"), "Docs/ok.txt")


if __name__ == "__main__":
    unittest.main()
