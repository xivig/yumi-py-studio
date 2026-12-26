"""Regression tests covering all v1.1.20 engineering audit remediations."""

from __future__ import annotations

import http.client
import json
import queue
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

import fetch_qemu
import fetch_ventoy
import yumi_engine.drives as drives
import yumi_engine.imaging as imaging
import yumi_engine.job_state as job_state
import yumi_engine.jobs as jobs
import yumi_lan_share as lan
from yumi.services import update_service


class _DummyProc:
    def poll(self):
        return None

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class TestPhase1ShellDiskpartAndRawWrite(unittest.TestCase):
    def test_safe_diskpart_label_and_fs_block_injection(self):
        evil_label = 'MYUSB"\r\nselect disk 0\r\nclean\r\n$(id)`uname`'
        cleaned = jobs._safe_diskpart_label(evil_label, "exFAT")
        self.assertNotIn("\r", cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn('"', cleaned)
        self.assertNotIn("$", cleaned)
        self.assertNotIn("`", cleaned)
        self.assertLessEqual(len(cleaned), 32)
        self.assertEqual(len(jobs._safe_diskpart_label("A" * 40, "FAT32")), 11)
        self.assertEqual(jobs._safe_diskpart_fs("ntfs\nclean"), "exfat")
        self.assertEqual(jobs._safe_diskpart_fs("FAT32"), "fat32")
        self.assertEqual(jobs._safe_diskpart_fs("NTFS"), "ntfs")

    def test_linux_wipe_and_reserved_scripts_use_shlex_quote_and_fail_on_errors(self):
        snippet = jobs._linux_format_reserved_space_script("/dev/sdb", 512, "exfat", "$(id)`whoami`")
        self.assertNotIn("$(id)", snippet)
        self.assertNotIn("`whoami`", snippet)

        captured = []
        q = queue.Queue()
        with mock.patch.object(jobs, "IS_WINDOWS", False), \
             mock.patch.object(jobs, "_device_is_boot_backing", return_value=False), \
             mock.patch.object(jobs, "_guard_job_target", return_value={"disk": "/dev/sdb", "size_bytes": 16 * 1024**3}), \
             mock.patch.object(jobs, "sudo_script", side_effect=lambda s, _q: (captured.append(s) or 0)), \
             mock.patch.object(jobs, "_linux_partition_layout", return_value=[]):
            jobs.run_wipe({"device": "/dev/sdb", "label": "LAB$(id)`x`", "fingerprint": {"disk": "/dev/sdb", "size_bytes": 16 * 1024**3}}, q)
        self.assertEqual(len(captured), 1)
        script = captured[0]
        self.assertNotIn("$(id)", script)
        self.assertNotIn("`x`", script)
        self.assertIn('|| fail "mkfs.exfat failed', script)
        self.assertIn('|| fail "parted failed', script)
        self.assertNotIn("umount -l", script)
        # Empty post-wipe layout must fail closed
        done_msgs = []
        while not q.empty():
            m = q.get()
            if m.get("type") == "done":
                done_msgs.append(m)
        self.assertEqual(done_msgs[-1]["rc"], 1)

    def test_linux_clone_uses_count_bytes_and_checks_dd_rc(self):
        captured = []
        q = queue.Queue()
        cap = 5 * 1024 * 1024 + 12345  # non-4MiB multiple
        with mock.patch.object(imaging, "IS_WINDOWS", False), \
             mock.patch.object(imaging.shutil, "which", return_value="/bin/dd"), \
             mock.patch.object(imaging, "_guard_job_target", return_value={"disk": "/dev/sdc", "size_bytes": cap * 2}), \
             mock.patch.object(imaging, "sudo_script", side_effect=lambda s, _q, *_a: (captured.append(s) or 0)):
            imaging.run_clone_drive({
                "srcDevice": "/dev/sdb",
                "dstDevice": "/dev/sdc",
                "srcBytes": cap,
                "dstBytes": cap * 2,
                "trimTrailing": False,
                "verify": True,
                "dstFingerprint": {"disk": "/dev/sdc", "size_bytes": cap * 2},
            }, q)
        self.assertEqual(len(captured), 1)
        s = captured[0]
        self.assertIn(f"count={cap} iflag=count_bytes", s)
        self.assertIn('DD_RC=$?', s)
        self.assertIn('readlink -f "$SRC"', s)

    def test_write_all_handles_short_and_zero_writes(self):
        class _ShortWriter:
            def __init__(self, step):
                self.step = step
                self.buf = bytearray()

            def write(self, data):
                if self.step == 0:
                    return 0
                chunk = data[:self.step]
                self.buf.extend(chunk)
                return len(chunk)

        w = _ShortWriter(3)
        n = imaging._write_all(w, b"abcdefghij")
        self.assertEqual(n, 10)
        self.assertEqual(bytes(w.buf), b"abcdefghij")

        with self.assertRaises(OSError):
            imaging._write_all(_ShortWriter(0), b"abc")


class TestPhase2LanShareHardening(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.base_dir = self.root / "base"
        (self.base_dir / "lan_share_components" / "novnc").mkdir(parents=True)
        (self.base_dir / "lan_share_components" / "novnc" / "vnc.html").write_text("<html>ok</html>", encoding="utf-8")
        self.drive = self.root / "drive"
        (self.drive / "YUMI" / "Linux-ISOs").mkdir(parents=True)
        (self.drive / "YUMI" / "Linux-ISOs" / "alpine.iso").write_bytes(b"ISO")
        self.logs = []
        self.srv = lan.LanShareServer(
            drive=self.drive,
            base_dir=self.base_dir,
            find_qemu_binary=lambda _d: Path("qemu-system-x86_64.exe"),
            cpu_ram_autodetect=lambda: (2, 1024),
            whpx_available=lambda: False,
            kvm_usable=lambda: False,
            scan_installed_details=lambda _d: [],
            yumi_root=lambda d: d / "YUMI",
            vm_disk_installed=lambda _p: False,
            extract_casper_kernel=lambda _p, _q: None,
            qemu_supports_io_uring=lambda _p: False,
            is_linux=False,
            popen=lambda *a, **kw: _DummyProc(),
            log=self.logs.append,
            localhost_only=True,
        )
        self.port = self.srv.start_http(localhost_only=True)

    def tearDown(self):
        self.srv.stop()
        self._tmp.cleanup()

    def _req(self, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            conn.close()

    def test_host_origin_csp_directory_listing_and_log_redaction(self):
        # Host header DNS rebinding blocked
        st_host, _, _ = self._req("GET", "/", headers={"Host": "evil.example:80"})
        self.assertEqual(st_host, 403)

        # Cross-origin WS upgrade blocked
        code_ori, _, _ = self.srv.authorize_ws_upgrade(
            ws_token="any",
            auth_token=self.srv.session_token,
            client_ip="127.0.0.1",
            origin="http://evil.example",
            host=f"127.0.0.1:{self.port}",
        )
        self.assertEqual(code_ori, 403)

        # Cross-origin POST /api/launch blocked
        st_csrf, _, _ = self._req(
            "POST", "/api/launch",
            headers={
                "X-YUMI-Token": self.srv.session_token,
                "Origin": "http://evil.example",
                "Content-Type": "application/json",
            },
            body=b'{"key":"x"}',
        )
        self.assertEqual(st_csrf, 403)

        # Directory listing disabled (403) + CSP header emitted
        (self.base_dir / "lan_share_components" / "novnc" / "subdir").mkdir()
        st_dir, hdrs, _ = self._req("GET", "/subdir/", headers={"X-YUMI-Token": self.srv.session_token})
        self.assertEqual(st_dir, 403)
        self.assertIn("Content-Security-Policy", hdrs)

        # Log redaction strips ws_token / bootstrap
        self._req("GET", "/websockify?ws_token=SECRET123&bootstrap=BOOT456",
                  headers={"X-YUMI-Token": self.srv.session_token})
        joined = "\n".join(self.logs)
        self.assertNotIn("SECRET123", joined)
        self.assertNotIn("BOOT456", joined)
        self.assertIn("[REDACTED]", joined)

    def test_rotate_token_invalidates_active_ws_tokens(self):
        stopped = []

        class _Proxy:
            def stop(self):
                stopped.append(True)

        sess = lan.VmSession(
            entry_key="k",
            qemu_proc=_DummyProc(),
            vnc_display=1,
            proxy=_Proxy(),
            ws_token="tok-abc",
            ws_active=True,
        )
        self.srv.sessions["k"] = sess
        old = self.srv.session_token
        new = self.srv.rotate_token()
        self.assertNotEqual(old, new)
        self.assertEqual(sess.ws_token, "")
        self.assertFalse(sess.ws_active)
        self.assertEqual(stopped, [True])


class TestPhase3DownloadAndArchiveHardening(unittest.TestCase):
    def test_update_url_rejects_substring_bypass_and_redirects(self):
        self.assertFalse(update_service.is_allowed_update_url("http://evil.invalid/?r=yumiusb.com"))
        self.assertFalse(update_service.is_allowed_update_url("https://evil.invalid/yumiusb.com"))
        self.assertTrue(update_service.is_allowed_update_url("https://yumiusb.com/yumi_py"))
        self.assertTrue(update_service.is_allowed_update_url("https://dl.yumiusb.com/file"))
        self.assertIsNone(update_service.fetch_latest_release(check_url="http://evil.invalid/?yumiusb.com"))

        rh = update_service._SafeUpdateRedirectHandler(allow_loopback_http=False)
        req = urllib.request.Request("https://github.com/xivig/yumi-py-studio/releases/latest")
        with self.assertRaises(urllib.error.HTTPError):
            rh.redirect_request(req, None, 302, "Found", {}, "http://github.com/downgrade")
        with self.assertRaises(urllib.error.HTTPError):
            rh.redirect_request(req, None, 302, "Found", {}, "https://attacker.invalid/x.exe")

    def test_fetch_qemu_rejects_ads_and_pyd_and_authenticode_error_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            zp = Path(td) / "bad_ads.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("qemu-windows/qemu-system-x86_64.exe", b"MZ")
                zf.writestr("qemu-windows/foo.dll:evilstream", b"x")
            with self.assertRaises(fetch_qemu.IntegrityError):
                fetch_qemu.validate_qemu_zip_archive(zp)

            zp2 = Path(td) / "bad_pyd.zip"
            with zipfile.ZipFile(zp2, "w") as zf:
                zf.writestr("qemu-windows/qemu-system-x86_64.exe", b"MZ")
                zf.writestr("qemu-windows/evil.pyd", b"x")
            with self.assertRaises(fetch_qemu.IntegrityError):
                fetch_qemu.validate_qemu_zip_archive(zp2)

            exe = Path(td) / "dummy.exe"
            exe.write_bytes(b"MZ")
            with mock.patch("os.name", "nt"), \
                 mock.patch("shutil.which", return_value="powershell"), \
                 mock.patch("subprocess.run", side_effect=RuntimeError("boom")):
                ok, status, _ = fetch_qemu.verify_authenticode_signature(exe)
                self.assertFalse(ok)
                self.assertEqual(status, "CheckError")

    def test_fetch_ventoy_rejects_zip_symlink_and_ads(self):
        with tempfile.TemporaryDirectory() as td:
            zp = Path(td) / "sym.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("ventoy/Ventoy2Disk.exe", b"MZ")
                zi = zipfile.ZipInfo("ventoy/link")
                zi.create_system = 3
                zi.external_attr = (0o120777 << 16)
                zf.writestr(zi, "/etc/passwd")
            with self.assertRaises(RuntimeError):
                fetch_ventoy.sanity_check(zp, "windows")

    def test_safe_zip_relpath_blocks_reserved_names_and_traversal(self):
        self.assertIsNone(imaging._safe_zip_relpath("CON.txt"))
        self.assertIsNone(imaging._safe_zip_relpath("sub/NUL"))
        self.assertIsNone(imaging._safe_zip_relpath("../evil.txt"))
        self.assertIsNone(imaging._safe_zip_relpath("C:\\evil.txt"))
        self.assertEqual(imaging._safe_zip_relpath("a\\b.txt"), "a/b.txt")
        self.assertEqual(imaging._safe_zip_relpath("YUMI/test.iso"), "YUMI/test.iso")


class TestPhase4GuardsAndState(unittest.TestCase):
    def test_fingerprint_mismatch_fails_closed_on_missing_bus(self):
        exp = {"disk": "1", "size_bytes": 10**10, "bus": "USB", "src": "native"}
        live = {"disk": "1", "size_bytes": 10**10, "bus": "", "src": "native"}
        self.assertIn("connection type", drives.fingerprint_mismatch(exp, live))

    def test_validate_partition_layout_fails_closed_on_missing_fstype(self):
        ok, msg = job_state.validate_partition_layout(
            [{"size": 1024 * 1024}], expected_min_partitions=1, expected_fstype="exfat", actual_fstype=None
        )
        self.assertFalse(ok)
        self.assertIn("could not be read back", msg)

    def test_linux_identity_guard_checks_model_and_bus(self):
        snip = drives._linux_identity_guard_snippet("/dev/sdb", {
            "size_bytes": 32000000000,
            "model": "SanDisk Extreme",
            "bus": "USB",
        })
        self.assertIn("MODEL", snip)
        self.assertIn("TRAN", snip)


if __name__ == "__main__":
    unittest.main()
