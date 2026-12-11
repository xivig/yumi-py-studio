"""Cross-platform compatibility checks and modular GUI architecture smoke tests."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yumi
import yumi.app
import yumi.config
import yumi.services
import yumi.ui.dialogs
import yumi.ui.main_window
import yumi.ui.system_helpers
import yumi.ui.widgets
import yumi_engine.core as core
import yumi_engine.drives as drives
import yumi_gui


class TestCrossPlatformCompatibility(unittest.TestCase):
    def test_version_parsing_and_sudo_script_quoting(self):
        import queue
        self.assertEqual(yumi.ui.system_helpers._parse_version("1.1.17"), (1, 1, 17))
        self.assertEqual(yumi.ui.system_helpers._parse_version("1.1.18"), (1, 1, 18))
        self.assertEqual(yumi.ui.system_helpers._parse_version("1.1.19"), (1, 1, 19))
        self.assertEqual(yumi.ui.system_helpers._parse_version("1.10.2-rc1"), (1, 10, 2))
        q = queue.Queue()
        mock_proc = mock.MagicMock()
        mock_proc.stdout = iter(["ok\n"])
        mock_proc.returncode = 0
        mock_proc.wait.return_value = 0
        with mock.patch("yumi_engine.core.IS_WINDOWS", False), \
             mock.patch("yumi_engine.core.os.geteuid", return_value=0, create=True), \
             mock.patch("yumi_engine.core.os.chmod", create=True), \
             mock.patch("yumi_engine.core._popen", return_value=mock_proc):
            rc = core.sudo_script("echo hello\n", q)
        self.assertEqual(rc, 0)

    def test_drive_root_windows_and_posix_paths(self):
        with tempfile.TemporaryDirectory() as td:
            resolved = drives.drive_root(td)
            # Compare Windows 8.3 short paths vs long paths consistently
            self.assertEqual(os.path.normcase(os.path.realpath(resolved)), os.path.normcase(os.path.realpath(td)))

    def test_relaunch_cmd_and_clean_env_for_frozen_and_nuitka_exes(self):
        sh = yumi.ui.system_helpers
        with mock.patch.dict(os.environ, {
            "_MEIPASS": "C:\\Temp\\_MEI1",
            "_MEIPASS2": "C:\\Temp\\_MEI2",
            "NUITKA_ONEFILE_PARENT": "1234",
            "NUITKA_ONEFILE_BINARY": "C:\\Apps\\yumi_py.exe",
            "KEEP_VAR": "ok",
        }, clear=False):
            clean = sh._clean_relaunch_env()
            self.assertNotIn("_MEIPASS", clean)
            self.assertNotIn("_MEIPASS2", clean)
            self.assertNotIn("NUITKA_ONEFILE_PARENT", clean)
            self.assertNotIn("NUITKA_ONEFILE_BINARY", clean)
            self.assertEqual(clean.get("KEEP_VAR"), "ok")
            with mock.patch.object(sh.sys, "argv", ["ignored.py", "--demo"]):
                cmd = sh._relaunch_cmd()
                self.assertEqual(cmd, [os.path.abspath("C:\\Apps\\yumi_py.exe"), "--demo"])
                self.assertTrue(sh._is_frozen_binary())

        with mock.patch.dict(os.environ, {"NUITKA_ONEFILE_BINARY": ""}, clear=False):
            os.environ.pop("NUITKA_ONEFILE_BINARY", None)
            with mock.patch.object(sh.sys, "frozen", True, create=True), \
                 mock.patch.object(sh.sys, "executable", "C:\\Apps\\yumi_py.exe"), \
                 mock.patch.object(sh.sys, "argv", ["C:\\Apps\\yumi_py.exe"]):
                self.assertEqual(sh._relaunch_cmd(), [os.path.abspath("C:\\Apps\\yumi_py.exe")])
                self.assertTrue(sh._is_frozen_binary())


class TestRefactoredArchitectureAndHeadlessTkSmoke(unittest.TestCase):
    def test_yumi_gui_facade_preserves_key_public_symbols(self):
        self.assertEqual(yumi_gui.APP_VERSION, yumi.APP_VERSION)
        self.assertIs(yumi_gui.YumiApp, yumi.ui.main_window.YumiApp)
        self.assertIs(yumi_gui.PrepareDriveDialog, yumi.ui.dialogs.PrepareDriveDialog)
        self.assertIs(yumi_gui.styled_button, yumi.ui.widgets.styled_button)
        self.assertIs(yumi_gui.main, yumi.app.main)

    def test_headless_yumi_app_builds_and_tears_down_cleanly(self):
        try:
            import tkinter as tk
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except Exception as exc:
            self.skipTest(f"Tk display unavailable in this environment: {exc}")

        with mock.patch.dict(os.environ, {"YUMI_TEST_NO_WIZARD": "1"}), \
             mock.patch("yumi.ui.main_window.list_drives", return_value=[]):
            app = yumi.ui.main_window.YumiApp()
            app.withdraw()
            app.update_idletasks()
            # Verify Dashboard, collapsible sidebar, RoundedCard, and LAN Share toggle exist
            self.assertEqual(app.current_tab, "dashboard")
            self.assertIn("dashboard", app.panels)
            self.assertFalse(app._sidebar_collapsed)
            app.toggle_sidebar()
            self.assertTrue(app._sidebar_collapsed)
            app.toggle_sidebar()
            self.assertFalse(app._sidebar_collapsed)
            app.drives = [
                {
                    "device": "D:", "label": "D:", "fs": "NTFS",
                    "total_gb": 3686.0, "used_gb": 1200.0, "prepared": False,
                    "removable": False, "drive_type": "3", "model": "D:",
                },
                {
                    "device": "F:", "label": "YUMI", "fs": "EXFAT",
                    "total_gb": 57.3, "used_gb": 24.3, "prepared": True,
                    "removable": True, "drive_type": "2", "model": "YUMI",
                },
                {
                    "device": "I:", "label": "1TB SEAGATE HDD", "fs": "NTFS",
                    "total_gb": 931.5, "used_gb": 500.0, "prepared": False,
                    "removable": False, "drive_type": "3", "model": "1TB SEAGATE HDD",
                },
            ]
            app.selected_drive = app.drives[1]
            app._refresh_dashboard()
            self.assertEqual(app._dash_kpi_vals["drives"].cget("text"), "1")
            self.assertIn("2 fixed HDD/SSD", app._dash_kpi_subs["drives"].cget("text"))
            self.assertEqual(app._dash_drv_name.cget("text"), "YUMI")
            from yumi.ui.tabs.dashboard_tab import _classify_drive_bus
            self.assertEqual(_classify_drive_bus(app.drives[0]), ("HDD", False))
            self.assertEqual(_classify_drive_bus(app.drives[1]), ("USB", True))
            self.assertEqual(_classify_drive_bus(app.drives[2]), ("HDD", False))
            self.assertIn("dashboard", app._sb_nav_cards)
            self.assertIn("create", app._sb_nav_cards)
            self.assertTrue(hasattr(app, "theme_btn"))
            self.assertIsInstance(app._status_chip, yumi.ui.widgets.RoundedBadge)
            self.assertIsInstance(app._dash_status_pill, yumi.ui.widgets.RoundedBadge)
            with mock.patch("yumi.ui.tabs.about_tab.save_settings") as m_save, \
                 mock.patch("yumi.ui.tabs.about_tab._relaunch_app") as m_relaunch:
                app._toggle_theme()
                m_save.assert_called_once()
                m_relaunch.assert_called_once()

            # Verify LAN Share localhost toggle exists in refactored UI
            self.assertTrue(hasattr(app, "_lanshare_localhost_var"))
            self.assertFalse(app._lanshare_localhost_var.get())
            app.switch_tab("lanshare")
            app.switch_tab("about")
            app.switch_tab("create")
            app.switch_tab("dashboard")
            app.update_idletasks()
            app.destroy()

    def test_multi_scale_presets_and_theme_palettes(self):
        import yumi_engine.theme as theme_mod
        self.assertEqual(set(theme_mod.C_DARK.keys()), set(theme_mod.C_LIGHT.keys()))
        self.assertEqual(theme_mod.C_DARK["bg"], "#12161b")
        self.assertEqual(theme_mod.C_DARK["accent"], "#3d8bfd")
        try:
            import tkinter as tk
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except Exception as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

        for factor in ("1.0", "1.25", "1.5", "2.0"):
            with mock.patch.dict(os.environ, {"YUMI_TEST_NO_WIZARD": "1", "GDK_SCALE": factor}), \
                 mock.patch("yumi.ui.main_window.list_drives", return_value=[]):
                app = yumi.ui.main_window.YumiApp()
                app.withdraw()
                app.update_idletasks()
                self.assertGreater(app.winfo_reqwidth(), 200)
                self.assertGreater(app.winfo_reqheight(), 200)
                app.destroy()

    def test_destination_drive_picker_prioritizes_usb_and_selects_card(self):
        try:
            import tkinter as tk
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except Exception as exc:
            self.skipTest(f"Tk display unavailable in this environment: {exc}")

        fixed_drv = {
            "disk_num": "0", "device": "D:", "letters": ["D:"], "label": "D:",
            "fs": "NTFS", "total_gb": 3726.0, "removable": False, "unformatted": False,
        }
        usb_drv = {
            "disk_num": "6", "device": r"\\.\PhysicalDrive6", "letters": [], "label": "Disk 6",
            "fs": "RAW", "total_gb": 57.8, "removable": True, "unformatted": True,
        }
        src_drv = {
            "disk_num": "7", "device": r"\\.\PhysicalDrive7", "letters": ["E:"], "label": "YUMI",
            "fs": "EXFAT", "total_gb": 57.8, "removable": True, "unformatted": False,
        }
        with mock.patch.dict(os.environ, {"YUMI_TEST_NO_WIZARD": "1"}), \
             mock.patch("yumi.ui.main_window.list_drives", return_value=[]), \
             mock.patch("yumi.ui.tabs.tools_tab.list_drives", return_value=[fixed_drv, src_drv, usb_drv]), \
             mock.patch("yumi.ui.tabs.tools_tab._clone_dest_blocked_reason", return_value=""):
            app = yumi.ui.main_window.YumiApp()
            app.withdraw()
            def _confirm_modal():
                for w in app.winfo_children():
                    if isinstance(w, tk.Toplevel):
                        if hasattr(w, "_confirm_picker"):
                            w._confirm_picker()
                        else:
                            w.destroy()
            app.after(60, _confirm_modal)
            chosen = app._pick_destination_drive(src_drv)
            app.destroy()
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["disk_num"], "6")

    def test_studio_messagebox_replaces_native_alerts_and_confirms(self):
        try:
            import tkinter as tk
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except Exception as exc:
            self.skipTest(f"Tk display unavailable in this environment: {exc}")

        from yumi.ui import dialogs
        with mock.patch.dict(os.environ, {"YUMI_TEST_NO_WIZARD": "1"}), \
             mock.patch("yumi.ui.main_window.list_drives", return_value=[]):
            app = yumi.ui.main_window.YumiApp()
            app.withdraw()

            def _click(val):
                for w in app.winfo_children():
                    if isinstance(w, tk.Toplevel) and hasattr(w, "_studio_action"):
                        w._studio_action(val)

            app.after(60, lambda: _click(True))
            res_yes = dialogs.messagebox.askyesno(
                "Clone drive - this erases the destination",
                "Clone Bandhu (57.8 GB)\nonto Disk 6?\n\n"
                "This permanently erases everything on Disk 6 (F:), and replaces it. "
                "This cannot be undone.\n\nContinue?",
                icon="warning",
                parent=app,
            )
            self.assertTrue(res_yes)

            app.after(60, lambda: _click(False))
            res_no = dialogs.messagebox.askyesno("Confirm", "Proceed?", parent=app)
            self.assertFalse(res_no)

            app.after(60, lambda: _click("ok"))
            res_info = dialogs.messagebox.showinfo("Done", "All good.", parent=app)
            self.assertEqual(res_info, "ok")
            app.destroy()

    def test_all_ui_buttons_are_rounded_studio_pills(self):
        try:
            import tkinter as tk
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except Exception as exc:
            self.skipTest(f"Tk display unavailable in this environment: {exc}")

        from yumi.ui import widgets
        if not widgets._PIL_AVAILABLE:
            self.skipTest("PIL PhotoImage not available in test interpreter")

        with mock.patch.dict(os.environ, {"YUMI_TEST_NO_WIZARD": "1"}), \
             mock.patch("yumi.ui.main_window.list_drives", return_value=[]):
            app = yumi.ui.main_window.YumiApp()
            app.withdraw()
            app.update_idletasks()

            def _walk(w):
                yield w
                for child in w.winfo_children():
                    yield from _walk(child)

            raw_buttons = [
                w for w in _walk(app)
                if isinstance(w, tk.Button) and not hasattr(w, "_pill_imgs")
            ]
            self.assertEqual(
                raw_buttons, [],
                f"Found unrounded raw tk.Button widgets: {[w.cget('text') for w in raw_buttons]}",
            )

            # Verify dynamic text & disabled state resize pill images smoothly
            btn = widgets.styled_button(app, "Go", ghost=True, small=True)
            w_short = btn._init_pill_sz[0]
            btn.configure(text="Download PendriveLinux OS Very Long Label", state="disabled")
            self.assertGreater(btn._init_pill_sz[0], w_short)
            self.assertEqual(str(btn.cget("cursor")), "arrow")
            self.assertEqual(len(btn._pill_imgs), 3)
            btn.configure(text="Back", state="normal")
            self.assertEqual(str(btn.cget("cursor")), "hand2")
            app.destroy()

    def test_destination_picker_opens_immediately_when_list_drives_is_slow(self):
        import time
        import tkinter as tk
        try:
            app = yumi_gui.YumiApp()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        app.withdraw()
        src_drv = {
            "disk_num": "7", "device": "J:", "label": "Bandhu",
            "fs": "NTFS", "total_gb": 57.4, "removable": True,
        }
        usb_drv = {
            "disk_num": "6", "device": "F:", "label": "YUMI2",
            "fs": "FAT32", "total_gb": 57.8, "removable": True,
        }
        app.drives = []
        app.selected_drive = src_drv
        t_start = time.monotonic()
        open_elapsed = []
        seen_threads = []

        def _slow_list_drives(all_drives=False):
            seen_threads.append(mock.sentinel.worker if __import__("threading").current_thread().name != "MainThread" else "main")
            time.sleep(1.0)
            return [src_drv, usb_drv]

        def _poll_until_ready():
            wins = [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)]
            if not wins:
                app.after(10, _poll_until_ready)
                return
            if not open_elapsed:
                open_elapsed.append(time.monotonic() - t_start)
            w = wins[0]
            if not getattr(w, "_is_scan_applied", lambda: False)() and (time.monotonic() - t_start) < 3.5:
                app.after(20, _poll_until_ready)
                return
            w._confirm_picker()

        app.after(15, _poll_until_ready)
        with mock.patch("yumi.ui.tabs.tools_tab.list_drives", side_effect=_slow_list_drives):
            picked = app._pick_destination_drive(src_drv)
        app.destroy()
        self.assertTrue(open_elapsed, "Destination picker dialog did not appear immediately")
        self.assertLess(open_elapsed[0], 0.85, f"Modal creation blocked on 1.0s slow list_drives: {open_elapsed[0]:.3f}s")
        self.assertEqual(seen_threads, [mock.sentinel.worker], "list_drives must run off the MainThread")
        self.assertIsNotNone(picked)
        self.assertEqual(picked.get("disk_num"), "6")

    def test_blocking_click_handlers_use_background_offload(self):
        import threading
        import tkinter as tk
        try:
            app = yumi_gui.YumiApp()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        app.withdraw()
        try:
            src_drv = {
                "disk_num": "7", "device": "J:", "label": "Bandhu", "path": "J:\\",
                "fs": "NTFS", "total_gb": 57.4, "used_gb": 0.25, "removable": True,
                "has_ventoy": True, "has_yumi": True, "prepared": True,
            }
            dst_drv = {
                "disk_num": "6", "device": "F:", "label": "TargetUSB", "path": "F:\\",
                "fs": "EXFAT", "total_gb": 57.8, "removable": True,
            }
            app.selected_drive = src_drv
            bg_calls = []

            def _fake_bg(status_msg, work_fn, on_ready, on_error=None):
                bg_calls.append((status_msg, work_fn))

            with mock.patch.object(app, "_run_bg_action", side_effect=_fake_bg), \
                 mock.patch.object(app, "_pick_destination_drive", return_value=dst_drv):
                app.on_clone_click()
                with mock.patch("yumi.ui.tabs.tools_tab.filedialog.asksaveasfilename", return_value="C:/tmp/test.zip"):
                    app.on_backup_click()
                with mock.patch("yumi.ui.tabs.tools_tab.filedialog.askopenfilename", return_value="C:/tmp/test.iso"):
                    app.on_write_image_click()
                app.selected_drive = dict(src_drv, prepared=False)
                app.on_prepare_click()

            self.assertEqual(len(bg_calls), 4, f"Expected all 4 click handlers to use _run_bg_action, got {bg_calls}")

            # Verify the Clone work closure executes cleanly on both Windows and Linux paths
            fake_ident = {"size_gb": 57.8, "model": "USB", "serial": "123", "bus_type": "USB"}
            with mock.patch("yumi.ui.tabs.tools_tab.IS_WINDOWS", True), \
                 mock.patch("yumi_engine.drives._windows_disk_identity_by_index", return_value=fake_ident), \
                 mock.patch("yumi_engine.drives._target_protection_windows", return_value="ok"), \
                 mock.patch("yumi.ui.tabs.tools_tab._windows_disk_total_bytes", return_value=62_000_000_000), \
                 mock.patch("yumi.ui.tabs.tools_tab.detect_drive_systems", return_value=[]):
                clone_probe = bg_calls[0][1]()
            self.assertEqual(clone_probe["dst_device"], "6")
            self.assertEqual(clone_probe["id_prot"], (fake_ident, "ok"))

            with mock.patch("yumi.ui.tabs.tools_tab.IS_WINDOWS", False), \
                 mock.patch("yumi.ui.tabs.tools_tab._linux_disk_total_bytes", return_value=62_000_000_000), \
                 mock.patch("yumi.ui.tabs.tools_tab.detect_drive_systems", return_value=[]):
                clone_probe_lin = bg_calls[0][1]()
            self.assertEqual(clone_probe_lin["dst_device"], "F:")
            self.assertIsNone(clone_probe_lin["id_prot"])

            diag_threads = []
            diag = yumi.ui.dialogs.DiagnosticsDialog(app, ["line1"], drive=src_drv)
            with mock.patch("yumi.ui.dialogs.collect_diagnostics", side_effect=lambda *a, **kw: (diag_threads.append(threading.current_thread().name), "diag ok")[1]):
                diag._copy_diag()
                deadline = __import__("time").monotonic() + 2.0
                while not diag_threads and __import__("time").monotonic() < deadline:
                    app.update()
                    __import__("time").sleep(0.01)
            diag.destroy()
            self.assertTrue(diag_threads, "DiagnosticsDialog._copy_diag did not invoke collect_diagnostics")
            self.assertNotEqual(diag_threads[0], "MainThread", "collect_diagnostics must run off MainThread")
        finally:
            app.destroy()

    def test_bootstrap5_theme_tokens_and_icons_render_cleanly(self):
        import tkinter as tk
        import yumi_engine.theme as theme
        from yumi.ui import icons, widgets

        self.assertEqual(theme.C_DARK["bs_primary"], "#0d6efd")
        self.assertEqual(theme.C_LIGHT["bs_primary"], "#0d6efd")
        self.assertEqual(theme.C_DARK["bs_indigo"], "#6610f2")
        self.assertIn("Linux-ISOs", theme.CAT_BS_ICONS)

        try:
            app = yumi_gui.YumiApp()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        app.withdraw()
        try:
            for name in ("grid-1x2", "usb-plug", "magic", "activity", "sun", "moon-stars", "shield-check", "hdd-stack"):
                photo = icons.render_bs_icon(name, 16, "#ffffff", master=app)
                self.assertIsNotNone(photo, f"Failed to render Bootstrap Icon {name}")

            btn = widgets.styled_button(app, "Clone", variant="primary", icon="copy")
            self.assertEqual(btn.cget("text"), "Clone")
            self.assertEqual(len(btn._pill_imgs), 3)
            btn.configure(text="Clone Drive", icon="usb-plug")
            self.assertEqual(btn.cget("text"), "Clone Drive")

            alert = widgets.bs_alert(app, title="Bootstrap 5", text="Subtle alert body", kind="info")
            self.assertIsNotNone(alert.body)

            # Verify zero mapped rounded buttons are clipped across tabs and dialogs
            clipped = []

            def _scan_clipped(root_w):
                if isinstance(root_w, tk.Button) and root_w.winfo_ismapped():
                    if root_w.winfo_width() < root_w.winfo_reqwidth() - 2 or root_w.winfo_height() < root_w.winfo_reqheight() - 2:
                        clipped.append((root_w.cget("text"), root_w.winfo_width(), root_w.winfo_reqwidth(), root_w.winfo_height(), root_w.winfo_reqheight()))
                for ch in root_w.winfo_children():
                    _scan_clipped(ch)

            app.geometry("900x700")
            for tab in ("dashboard", "backup", "about"):
                app.switch_tab(tab)
                app.update_idletasks()
                app.update()
                _scan_clipped(app)

            diag = yumi.ui.dialogs.DiagnosticsDialog(app, ["log1"], drive=None)
            diag.update_idletasks()
            diag.update()
            _scan_clipped(diag)
            diag.destroy()

            wiz = yumi.ui.dialogs.FirstRunWizard(app, current_fs="EXFAT")
            wiz.update_idletasks()
            wiz.update()
            _scan_clipped(wiz)
            wiz.destroy()

            self.assertEqual(clipped, [], f"Clipped rounded buttons detected: {clipped}")
        finally:
            app.destroy()

    def test_autodl_picker_elite_ui_filters_and_adds_distros(self):
        import tkinter as tk

        try:
            app = yumi_gui.YumiApp()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        app.withdraw()
        try:
            app.selected_drive = {"device": "Z:", "path": "Z:\\", "prepared": True, "vol_id": None}
            with mock.patch.object(app, "_autodl_installed_distro_names", return_value=set()):
                app._open_autodl_picker()
            app.update_idletasks()
            app.update()

            pickers = [w for w in app.winfo_children() if isinstance(w, tk.Toplevel) and "Add Distros" in w.title()]
            self.assertEqual(len(pickers), 1)
            picker = pickers[0]

            # Verify zero clipped rounded buttons inside the Elite picker
            clipped = []

            def _scan_clipped(root_w):
                if isinstance(root_w, tk.Button) and root_w.winfo_ismapped():
                    if root_w.winfo_width() < root_w.winfo_reqwidth() - 2 or root_w.winfo_height() < root_w.winfo_reqheight() - 2:
                        clipped.append((root_w.cget("text"), root_w.winfo_width(), root_w.winfo_reqwidth()))
                for ch in root_w.winfo_children():
                    _scan_clipped(ch)

            _scan_clipped(picker)
            self.assertEqual(clipped, [], f"Clipped buttons in autodl picker: {clipped}")

            # Find search Entry and verify filtering works
            entries = []
            buttons = []

            def _walk(w):
                if isinstance(w, tk.Entry):
                    entries.append(w)
                elif isinstance(w, tk.Button):
                    buttons.append(w)
                for ch in w.winfo_children():
                    _walk(ch)

            _walk(picker)
            self.assertEqual(len(entries), 1)
            search_ent = entries[0]
            search_ent.delete(0, tk.END)
            search_ent.insert(0, "Linux Mint")
            picker.update_idletasks()
            picker.update()

            btn_by_text = {b.cget("text"): b for b in buttons}
            self.assertIn("Select Visible", btn_by_text)
            btn_by_text["Select Visible"].invoke()
            picker.update_idletasks()
            picker.update()

            # Should have selected Linux Mint & Linux Mint Debian (2 visible matches)
            add_btns = [b for b in buttons if b.cget("text").startswith("Add ")]
            self.assertTrue(add_btns)
            self.assertEqual(str(add_btns[0].cget("state")), "normal")
            add_btns[0].invoke()
            app.update_idletasks()
            app.update()

            queued_names = {it["name"] for it in app._autodl_queue}
            self.assertIn("Linux Mint", queued_names)
            self.assertIn("Linux Mint Debian", queued_names)
            self.assertFalse(picker.winfo_exists())
        finally:
            app.destroy()


if __name__ == "__main__":
    unittest.main()
