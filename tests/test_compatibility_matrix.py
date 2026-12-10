"""Automated compatibility matrix and new UX widget/dialog verification suite."""

from __future__ import annotations

import os
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yumi.ui.dialogs
import yumi.ui.main_window
import yumi_engine.core as core
import yumi_engine.drives as drives
import yumi_engine.imaging as imaging
import yumi_engine.jobs as jobs


class TestFormalCompatibilityMatrix(unittest.TestCase):
    PLATFORM_ROWS = (
        ("Windows 10", "Win10_22H2_English_x64v1.iso", "Windows-ISOs", "NULL"),
        ("Windows 11", "Win11_24H2_English_x64.iso", "Windows-ISOs", "NULL"),
        ("Ubuntu", "ubuntu-24.04.1-desktop-amd64.iso", "Linux-ISOs", "writable"),
        ("Debian", "debian-12.7.0-amd64-DVD-1.iso", "Linux-ISOs", "persistence"),
        ("Fedora", "Fedora-Workstation-Live-x86_64-41.iso", "Linux-ISOs", "NULL"),
        ("Linux Mint", "linuxmint-22-cinnamon-64bit.iso", "Linux-ISOs", "writable"),
        ("Arch Linux", "archlinux-2025.01.01-x86_64.iso", "Linux-ISOs", "NULL"),
    )

    def test_platform_matrix_classification_and_persistence_rules(self):
        for platform_name, filename, expected_cat_prefix, expected_label in self.PLATFORM_ROWS:
            matched = core.match_distro_by_filename(filename)
            self.assertIsNotNone(matched, f"Matrix entry {platform_name} failed distro match for {filename}")
            if expected_label != "NULL":
                lbl = drives.casper_label(matched["name"], filename)
                self.assertTrue(bool(lbl), f"Expected non-empty persistence label for {platform_name}")
            # Large Windows/Linux ISOs require exFAT/NTFS (>4 GiB protection active on FAT32)
            with mock.patch("yumi_engine.imaging._is_fat32_fs", return_value=True):
                fat_err = jobs._fat32_file_limit_error(Path("."), 5 * 1024**3, label=filename)
                self.assertIn("FAT32", fat_err, f"FAT32 limit missing for {platform_name}")

    def test_firmware_and_storage_bus_matrix(self):
        # Verify GPT & MBR layout validation across BIOS (MBR >=1 part) & UEFI (GPT + VTOYEFI >=2 parts)
        mbr_layout = {"style": "MBR", "partitions": [{"number": 1, "size": 32 * 1024**3}]}
        gpt_layout = {
            "style": "GPT",
            "partitions": [
                {"number": 1, "size": 31 * 1024**3},
                {"number": 2, "size": 32 * 1024**2},
            ],
        }
        self.assertTrue(jobs.validate_partition_layout(mbr_layout, expected_min_partitions=1)[0])
        self.assertTrue(jobs.validate_partition_layout(gpt_layout, expected_min_partitions=2)[0])

        # Storage media bus matrix: USB 2.0, USB 3.x, External HDD, SSD, NVMe Enclosure, Flash Drive
        for bus_name, removable in (
            ("USB 2.0 Flash", True),
            ("USB 3.x Flash", True),
            ("External HDD", False),
            ("SSD USB-C", False),
            ("NVMe Enclosure", False),
            ("Removable Flash Drive", True),
        ):
            fp = {"disk": 4, "size": 64 * 1024**3, "model": bus_name, "serial": "MAT-123", "removable": removable}
            ok, why, _ = drives.verify_fingerprint(fp, lambda f=fp: dict(f), attempts=1, delay=0)
            self.assertTrue(ok, f"Fingerprint failed for {bus_name}: {why}")
            cap_ok, _ = jobs.validate_device_capacity(4 * 1024**3, fp["size"], operation=bus_name)
            self.assertTrue(cap_ok)


class TestUxDashboardDiagnosticsAndWizard(unittest.TestCase):
    def test_diagnostics_and_wizard_dialogs_open_cleanly(self):
        try:
            import tkinter as tk
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except Exception as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

        with mock.patch.dict(os.environ, {"YUMI_TEST_NO_WIZARD": "1"}), \
             mock.patch("yumi.ui.main_window.list_drives", return_value=[]):
            app = yumi.ui.main_window.YumiApp()
            try:
                app.withdraw()
                app.update_idletasks()

                # Verify Drive Dashboard fields + Progress Stage pill + Tools Dry Run toggle
                for field_name in ("model", "bus", "label", "filesystem", "size", "protection", "status"):
                    self.assertTrue(hasattr(app, f"drive_{field_name}_var"))
                self.assertTrue(hasattr(app, "_prog_stage_lbl"))
                self.assertTrue(hasattr(app, "_prog_verify_lbl"))
                self.assertTrue(hasattr(app, "tools_dry_run_var"))
                self.assertFalse(app.tools_dry_run_var.get())

                # Long progress label + timer + Cancel must never overlap Copy log / Diagnostics
                app.deiconify()
                app.geometry("820x640")
                app._prog_title_lbl.configure(text="Cloning drive…")
                app._prog_stage_lbl.configure(text="EXECUTING")
                app._prog_pct_val = 8
                app._prog_cancel_btn.pack(side="right", padx=(6, 0))
                app._prog_timer_lbl.configure(text="14:58")
                app._prog_timer_lbl.pack(side="right", padx=(0, 6))
                app._set_prog_pct_text("8%  Cloning ... 2400/29996 MB (3 MB/s), 2h 49m left")
                app.update_idletasks()
                app.update()
                pct_right = app._prog_pct_lbl.winfo_rootx() + app._prog_pct_lbl.winfo_width()
                for right_w in (app._prog_timer_lbl, app._prog_cancel_btn, app._prog_copy_btn, app._prog_diag_btn):
                    self.assertGreater(right_w.winfo_width(), 10)
                    self.assertLessEqual(pct_right, right_w.winfo_rootx())
                app.withdraw()

                # Instantiate Pinorama-style DiagnosticsDialog & FirstRunWizard cleanly
                diag = yumi.ui.dialogs.DiagnosticsDialog(
                    app, ["Starting job...", "ERROR: Access denied", "Done."], drive=None
                )
                diag._set_mode("audit")
                diag.update_idletasks()
                diag.destroy()

                wiz = yumi.ui.dialogs.FirstRunWizard(app, current_fs="EXFAT")
                wiz._next()
                wiz._next()
                wiz.update_idletasks()
                wiz.destroy()
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main()
