"""Automated release readiness, license audit, CI config, and checksum manifest tests."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import socketserver
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from scripts import release_audit
from yumi.services import update_service

ROOT = Path(__file__).resolve().parent.parent


class TestReleaseAuditAndCompliance(unittest.TestCase):
    def test_repository_release_audit_passes_cleanly(self):
        errors = release_audit.audit_repository(ROOT)
        self.assertEqual(errors, [], f"Release audit failures: {errors}")

    def test_ci_workflow_and_requirements_present(self):
        ci_path = ROOT / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci_path.is_file())
        ci_text = ci_path.read_text(encoding="utf-8")
        self.assertIn("build-windows:", ci_text)
        self.assertIn("build-linux:", ci_text)
        self.assertIn("build-onefile.bat", ci_text)
        self.assertIn("build-onefile.sh", ci_text)
        self.assertIn("release:", ci_text)
        self.assertTrue((ROOT / "requirements.txt").is_file())
        self.assertTrue((ROOT / "requirements-dev.txt").is_file())
        self.assertTrue((ROOT / "docs" / "REPRODUCIBLE_BUILD.md").is_file())
        self.assertTrue((ROOT / "docs" / "compatibility_matrix.md").is_file())

    def test_checksum_manifest_write_verify_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as td:
            dist_dir = Path(td)
            artifact = dist_dir / "yumi_py-1.1.17.exe"
            artifact.write_bytes(b"MOCK_RELEASE_BINARY_PAYLOAD")
            manifest = release_audit.write_checksums(dist_dir)
            self.assertTrue(manifest.is_file())
            self.assertEqual(release_audit.verify_checksums(dist_dir), [])

            # Tamper artifact bytes -> verification must fail closed
            artifact.write_bytes(b"TAMPERED_BINARY")
            errs = release_audit.verify_checksums(dist_dir)
            self.assertTrue(errs)
            self.assertIn("mismatch", errs[0].lower())

    def test_update_service_github_release_verify_and_fail_closed(self):
        pe_payload = b"MZ" + (b"\x90" * 1024)
        elf_payload = b"\x7fELF" + (b"\x00" * 1024)
        pe_sha = hashlib.sha256(pe_payload).hexdigest()
        elf_sha = hashlib.sha256(elf_payload).hexdigest()
        sums_txt = f"{pe_sha}  yumi_py-9.9.9.exe\n{elf_sha}  yumi_py-9.9.9\n".encode("utf-8")

        class _H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/releases/latest":
                    port = self.server.server_address[1]
                    body = json.dumps({
                        "tag_name": "v9.9.9",
                        "html_url": "https://github.com/xivig/yumi-py-studio/releases/tag/v9.9.9",
                        "body": "Security & CI release notes.",
                        "assets": [
                            {"name": "yumi_py-9.9.9.exe", "size": len(pe_payload), "browser_download_url": f"http://127.0.0.1:{port}/yumi_py-9.9.9.exe"},
                            {"name": "yumi_py-9.9.9", "size": len(elf_payload), "browser_download_url": f"http://127.0.0.1:{port}/yumi_py-9.9.9"},
                            {"name": "SHA256SUMS.txt", "size": len(sums_txt), "browser_download_url": f"http://127.0.0.1:{port}/SHA256SUMS.txt"},
                        ],
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/yumi_py-9.9.9.exe":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(pe_payload)))
                    self.end_headers()
                    self.wfile.write(pe_payload)
                elif self.path == "/yumi_py-9.9.9":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(elf_payload)))
                    self.end_headers()
                    self.wfile.write(elf_payload)
                elif self.path == "/SHA256SUMS.txt":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(sums_txt)))
                    self.end_headers()
                    self.wfile.write(sums_txt)
                elif self.path == "/bad_sums.txt":
                    bad = f"{'0' * 64}  yumi_py-9.9.9.exe\n".encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(bad)))
                    self.end_headers()
                    self.wfile.write(bad)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, fmt, *args):
                pass

        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), _H) as srv:
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                rel_win = update_service.fetch_latest_release(
                    check_url=f"http://127.0.0.1:{port}/releases/latest",
                    is_windows=True, is_linux=False, allow_loopback_http=True,
                )
                self.assertEqual(rel_win["version"], "9.9.9")
                self.assertEqual(rel_win["asset_name"], "yumi_py-9.9.9.exe")
                self.assertTrue(update_service.is_newer_version(rel_win["version"], "1.1.17"))

                rel_lin = update_service.fetch_latest_release(
                    check_url=f"http://127.0.0.1:{port}/releases/latest",
                    is_windows=False, is_linux=True, allow_loopback_http=True,
                )
                self.assertEqual(rel_lin["asset_name"], "yumi_py-9.9.9")

                with tempfile.TemporaryDirectory() as td:
                    res = update_service.download_verified_update(
                        rel_win, dest_dir=Path(td), is_windows=True, allow_loopback_http=True,
                    )
                    self.assertTrue(res["verified"])
                    self.assertEqual(res["sha256"], pe_sha)
                    self.assertTrue(Path(res["path"]).is_file())

                    # Linux atomic replace verification without spawning relaunch
                    lin_res = update_service.download_verified_update(
                        rel_lin, dest_dir=Path(td), is_windows=False, allow_loopback_http=True,
                    )
                    installed_lin = Path(td) / "installed_yumi"
                    installed_lin.write_bytes(b"\x7fELF" + b"old")
                    applied = update_service.apply_downloaded_update(
                        lin_res["path"], target_exe=installed_lin, relaunch=False, is_windows=False,
                    )
                    self.assertEqual(applied["mode"], "linux_atomic_replace")
                    self.assertEqual(installed_lin.read_bytes(), elf_payload)

                    # Tampered checksum -> must fail closed
                    bad_rel = dict(rel_win, checksum_url=f"http://127.0.0.1:{port}/bad_sums.txt")
                    with self.assertRaises(RuntimeError) as ctx:
                        update_service.download_verified_update(
                            bad_rel, dest_dir=Path(td), is_windows=True, allow_loopback_http=True,
                        )
                    self.assertIn("sha-256", str(ctx.exception).lower())
            finally:
                srv.shutdown()

    def test_update_notification_banner_populates_ui_without_crash(self):
        import yumi_gui
        with mock.patch.dict(os.environ, {"YUMI_TEST_NO_WIZARD": "1"}), \
             mock.patch("yumi.ui.main_window.list_drives", return_value=[]), \
             mock.patch.object(yumi_gui.YumiApp, "check_for_updates", lambda self, manual=False: None):
            app = yumi_gui.YumiApp()
            try:
                app._show_update_notification({"version": "9.9.9", "tag": "v9.9.9"}, toast=False)
                self.assertIn("9.9.9", app._update_banner_btn.cget("text"))
                self.assertIn("9.9.9", app._about_update_status_lbl.cget("text"))
                self.assertTrue(app._update_banner_btn.winfo_manager())
                self.assertTrue(app._about_update_now_btn.winfo_manager())
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main()
