"""Automated tests for QEMU boot orchestration and LAN Share server security."""

from __future__ import annotations

import http.client
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yumi_engine.testboot as testboot
import yumi_lan_share as lan


class _DummyProc:
    def poll(self):
        return None

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class TestQemuBootHelpers(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_resolve_accel_falls_back_cleanly(self):
        fake_bin = self.root / "qemu-system-x86_64.exe"
        with mock.patch("yumi_engine.testboot.IS_WINDOWS", True), \
             mock.patch("yumi_engine.testboot._whpx_available", return_value=True), \
             mock.patch("yumi_engine.testboot._probe_windows_whpx_accel", return_value=None):
            flags, hw_active = testboot._resolve_accel(fake_bin, "auto")
        self.assertEqual(flags, ["--accel", "tcg,thread=multi"])
        self.assertFalse(hw_active)

        with mock.patch("yumi_engine.testboot.IS_WINDOWS", True), \
             mock.patch("yumi_engine.testboot._probe_windows_whpx_accel", return_value=["--accel", "whpx,kernel-irqchip=off"]):
            flags_whpx, hw_whpx = testboot._resolve_accel(fake_bin, "force hardware")
        self.assertEqual(flags_whpx, ["--accel", "whpx,kernel-irqchip=off"])
        self.assertTrue(hw_whpx)

        with mock.patch("yumi_engine.testboot.IS_WINDOWS", False), \
             mock.patch("yumi_engine.testboot._kvm_usable", return_value=False):
            flags_lin, hw_lin = testboot._resolve_accel(fake_bin, "auto")
        self.assertEqual(flags_lin, ["--accel", "tcg,thread=multi"])
        self.assertFalse(hw_lin)

        with mock.patch("yumi_engine.testboot.IS_WINDOWS", False):
            flags_kvm, hw_kvm = testboot._resolve_accel(fake_bin, "force hardware")
        self.assertEqual(flags_kvm, ["--accel", "kvm"])
        self.assertTrue(hw_kvm)

    def test_is_accel_init_error_detection(self):
        self.assertTrue(testboot._is_accel_init_error(["failed to initialize WHPX: Access is denied"]))
        self.assertTrue(testboot._is_accel_init_error(["Could not access KVM kernel module"]))
        self.assertFalse(testboot._is_accel_init_error(["cdrom boot ok"]))

    def test_ensure_qemu_then_prompts_when_sha256_missing_and_uses_verified_when_present(self):
        from yumi.ui.tabs.installed_tab import InstalledTabMixin

        class _Harness(InstalledTabMixin):
            def __init__(self):
                self.started = []

            def _vol_id_for_path(self, _p):
                return {"vol": "1"}

            def _run_bg_action(self, _msg, work_fn, on_ready, on_error=None):
                on_ready(work_fn())

            def _start_job(self, target, body, **kw):
                self.started.append((target, body))

        # 1) Upstream SHA-256 missing + user declines unverified override -> no job launched
        h1 = _Harness()
        with mock.patch("yumi.ui.tabs.installed_tab._find_qemu_binary", return_value=None), \
             mock.patch("yumi.ui.tabs.installed_tab.IS_WINDOWS", True), \
             mock.patch("yumi.ui.tabs.installed_tab.messagebox.askyesno", side_effect=[True, False]), \
             mock.patch("fetch_qemu.resolve_expected_sha256", return_value=None):
            h1._ensure_qemu_then(self.root, lambda: None)
        self.assertEqual(h1.started, [])

        # 2) Upstream SHA-256 missing + user explicitly confirms unverified -> allow_unverified=True
        h2 = _Harness()
        with mock.patch("yumi.ui.tabs.installed_tab._find_qemu_binary", return_value=None), \
             mock.patch("yumi.ui.tabs.installed_tab.IS_WINDOWS", True), \
             mock.patch("yumi.ui.tabs.installed_tab.messagebox.askyesno", side_effect=[True, True]), \
             mock.patch("fetch_qemu.resolve_expected_sha256", return_value=None):
            h2._ensure_qemu_then(self.root, lambda: None)
        self.assertEqual(len(h2.started), 1)
        self.assertIsNone(h2.started[0][1]["expected_sha256"])
        self.assertTrue(h2.started[0][1]["allow_unverified"])

        # 3) Trusted SHA-256 configured -> passes expected_sha256 and allow_unverified=False
        h3 = _Harness()
        sha = "a" * 64
        with mock.patch("yumi.ui.tabs.installed_tab._find_qemu_binary", return_value=None), \
             mock.patch("yumi.ui.tabs.installed_tab.IS_WINDOWS", True), \
             mock.patch("yumi.ui.tabs.installed_tab.messagebox.askyesno", side_effect=[True]) as m_ask, \
             mock.patch("fetch_qemu.resolve_expected_sha256", return_value=sha):
            h3._ensure_qemu_then(self.root, lambda: None)
        self.assertEqual(m_ask.call_count, 1)
        self.assertEqual(h3.started[0][1]["expected_sha256"], sha)
        self.assertFalse(h3.started[0][1]["allow_unverified"])


class TestLanShareSecurity(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.base_dir = self.root / "base"
        (self.base_dir / "lan_share_components" / "novnc").mkdir(parents=True)
        (self.base_dir / "lan_share_components" / "novnc" / "vnc.html").write_text("<html>ok</html>", encoding="utf-8")

        self.drive = self.root / "drive"
        (self.drive / "YUMI" / "Linux-ISOs").mkdir(parents=True)
        (self.drive / "YUMI" / "Linux-ISOs" / "alpine.iso").write_bytes(b"ALPINE_ISO")

        self.srv = lan.LanShareServer(
            drive=self.drive,
            base_dir=self.base_dir,
            find_qemu_binary=lambda _d: Path("qemu-system-x86_64.exe"),
            cpu_ram_autodetect=lambda: (2, 1024),
            whpx_available=lambda: False,
            kvm_usable=lambda: False,
            scan_installed_details=lambda _d: [{
                "category": "Linux-ISOs",
                "filename": "alpine.iso",
                "persist": False,
                "backendFile": "",
            }],
            yumi_root=lambda d: d / "YUMI",
            vm_disk_installed=lambda _p: False,
            extract_casper_kernel=lambda _p, _q: None,
            qemu_supports_io_uring=lambda _p: False,
            is_linux=False,
            popen=lambda *a, **kw: _DummyProc(),
            log=lambda _m: None,
            localhost_only=True,
            rate_limit_window=60.0,
            rate_limit_max=20,
            launch_rate_limit_max=2,
        )
        self.port = self.srv.start_http(localhost_only=True)

    def tearDown(self):
        self.srv.stop()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, headers=None, body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def test_requires_random_token_on_catalog_root_and_launch(self):
        self.assertGreaterEqual(len(self.srv.session_token), 24)
        self.assertEqual(self.srv.bind_host, "127.0.0.1")
        self.assertIn("127.0.0.1", self.srv.lan_link())

        st_root, _, _ = self._req("GET", "/")
        self.assertEqual(st_root, 401)

        st_cat, _, _ = self._req("GET", "/api/catalog")
        self.assertEqual(st_cat, 401)

        st_bad, _, _ = self._req("GET", "/api/catalog", headers={"X-YUMI-Token": "wrong-token"})
        self.assertEqual(st_bad, 401)

        st_ok, _, raw_ok = self._req("GET", "/api/catalog", headers={"X-YUMI-Token": self.srv.session_token})
        self.assertEqual(st_ok, 200)
        self.assertEqual(len(json.loads(raw_ok)["items"]), 1)

    def test_bootstrap_cookie_exchange_rejects_url_session_token_and_enforces_post(self):
        # Long-lived ?token= in URL query must be rejected
        st_url_tok, _, _ = self._req("GET", f"/?token={self.srv.session_token}")
        self.assertEqual(st_url_tok, 401)

        # Short-lived ?bootstrap= issues HttpOnly SameSite=Strict cookie + 303 redirect and is single-use
        link = self.srv.lan_link()
        self.assertIn("?bootstrap=", link)
        self.assertNotIn(self.srv.session_token, link)
        boot_path = "/" + link.split("/", 3)[3]
        st, hdrs, _ = self._req("GET", boot_path)
        self.assertEqual(st, 303)
        self.assertEqual(hdrs.get("Location"), "/")
        set_cookie = next((v for k, v in hdrs.items() if k.lower() == "set-cookie"), "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)

        # Replaying the same bootstrap token must fail with 401
        st_replay, _, _ = self._req("GET", boot_path)
        self.assertEqual(st_replay, 401)

        # Cookie works for authenticated GET /
        cookie_kv = set_cookie.split(";", 1)[0]
        st_home, _, _ = self._req("GET", "/", headers={"Cookie": cookie_kv})
        self.assertEqual(st_home, 200)

        # GET /api/launch must be rejected with 405 Method Not Allowed
        st_get_launch, hdrs_get, _ = self._req(
            "GET",
            "/api/launch?key=Linux-ISOs/alpine.iso",
            headers={"Authorization": f"Bearer {self.srv.session_token}"},
        )
        self.assertEqual(st_get_launch, 405)
        self.assertEqual(hdrs_get.get("Allow"), "POST")

        # POST /api/launch returns ws_token + ws_path and binds websockify strictly to 127.0.0.1
        class _FakeWsProxy:
            def __init__(self, listen_host, listen_port, target_host, target_port, **_kw):
                self.listen_host = listen_host
                self.listen_port = listen_port
                self.vmsg = None

            def start_server(self):
                pass

        with mock.patch("yumi_lan_share._import_websockify", return_value=_FakeWsProxy), \
             mock.patch("yumi_lan_share._ThreadSafeWebSocketProxy.start"):
            st_post, _, raw_post = self._req(
                "POST",
                "/api/launch",
                headers={
                    "X-YUMI-Token": self.srv.session_token,
                    "Content-Type": "application/json",
                },
                body=json.dumps({"key": "Linux-ISOs/alpine.iso"}).encode(),
            )
            self.assertEqual(st_post, 200, raw_post.decode("utf-8", errors="replace"))
            payload = json.loads(raw_post)
            self.assertTrue(payload["ok"])
            self.assertIn("ws_token", payload)
            self.assertTrue(payload["ws_path"].startswith("websockify?ws_token="))
            self.assertNotIn("ws_port", payload)
            self.assertEqual(self.srv.sessions["Linux-ISOs/alpine.iso"].proxy.listen_host, "127.0.0.1")

    def test_websocket_auth_expired_token_ip_restriction_competing_client_and_relay(self):
        import socket
        import threading
        import time

        # Start an echo socket acting as localhost-bound websockify backend
        backend = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        backend.bind(("127.0.0.1", 0))
        backend.listen(4)
        ws_port = backend.getsockname()[1]

        class _LiveDummyProxy:
            def __init__(self, listen_host, listen_port, target_host, target_port, **_kw):
                self.listen_host = listen_host
                self.listen_port = listen_port
            def alive(self):
                return True
            def stop(self):
                pass

        sess = lan.VmSession(
            entry_key="Linux-ISOs/alpine.iso",
            qemu_proc=_DummyProc(),
            vnc_display=1,
            proxy=_LiveDummyProxy("127.0.0.1", ws_port, "127.0.0.1", 5901),
            ws_port=ws_port,
            ws_token="valid-ws-tok",
            ws_token_expires_at=time.time() + 120,
        )
        self.srv.sessions["Linux-ISOs/alpine.iso"] = sess

        try:
            # 1. Unauthenticated HTTP session -> 401
            st_no_auth, _, _ = self._req("GET", "/websockify?ws_token=valid-ws-tok")
            self.assertEqual(st_no_auth, 401)

            # 2. Authenticated HTTP session with wrong ws_token -> 401
            st_bad_ws, _, _ = self._req(
                "GET", "/websockify?ws_token=wrong-ws-tok",
                headers={"X-YUMI-Token": self.srv.session_token},
            )
            self.assertEqual(st_bad_ws, 401)

            # 3. Unauthorized public IP rejected (403)
            code_ip, _, _ = self.srv.authorize_ws_upgrade(
                ws_token="valid-ws-tok",
                auth_token=self.srv.session_token,
                client_ip="8.8.8.8",
            )
            self.assertEqual(code_ip, 403)

            # 4. Expired ws_token rejected (401)
            sess.ws_token_expires_at = time.time() - 10
            code_exp, _, _ = self.srv.authorize_ws_upgrade(
                ws_token="valid-ws-tok",
                auth_token=self.srv.session_token,
                client_ip="127.0.0.1",
            )
            self.assertEqual(code_exp, 401)

            # 5. Valid ws_token + valid HTTP auth relays through HTTP server and blocks competing client (409)
            sess.ws_token_expires_at = time.time() + 120

            def _serve_backend():
                conn, _ = backend.accept()
                req = conn.recv(4096)
                if b"Upgrade: websocket" in req:
                    conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\nPING")
                time.sleep(0.35)
                conn.close()

            bt = threading.Thread(target=_serve_backend, daemon=True)
            bt.start()

            raw_cli = socket.create_connection(("127.0.0.1", self.port), timeout=3)
            raw_cli.sendall(
                f"GET /websockify?ws_token=valid-ws-tok HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"X-YUMI-Token: {self.srv.session_token}\r\n\r\n".encode("ascii")
            )
            banner = raw_cli.recv(4096)
            self.assertIn(b"101 Switching Protocols", banner)

            # While active, competing client must receive 409 Conflict (even with a fresh token attempt)
            sess.ws_token = "competing-tok"
            st_409, _, _ = self._req(
                "GET", "/websockify?ws_token=competing-tok",
                headers={"X-YUMI-Token": self.srv.session_token},
            )
            self.assertEqual(st_409, 409)
            raw_cli.close()
        finally:
            backend.close()

    def test_novnc_download_integrity_and_atomic_rollback(self):
        import hashlib
        import queue
        import shutil
        import zipfile

        base2 = self.root / "novnc_base"
        existing_novnc = base2 / "lan_share_components" / "novnc"
        existing_novnc.mkdir(parents=True)
        (existing_novnc / "vnc.html").write_text("OLD_WORKING", encoding="utf-8")

        good_zip = self.root / "good_novnc.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("noVNC-1.5.0/vnc.html", "<html>NEW_OK</html>")
            zf.writestr("noVNC-1.5.0/app/ui.js", "console.log('ok');")
        good_sha = hashlib.sha256(good_zip.read_bytes()).hexdigest()

        bad_zip = self.root / "bad_novnc.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("noVNC-1.5.0/vnc.html", "<html>BAD</html>")
            zf.writestr("noVNC-1.5.0/evil.exe", "MZ")

        # Unexpected .exe rejected and previous installation preserved
        q = queue.Queue()
        job_bad = lan.make_fetch_novnc_job(
            base2,
            lambda _u, dst, _q, **_kw: shutil.copy2(bad_zip, dst),
            RuntimeError, KeyboardInterrupt,
            expected_sha256=None, allow_unverified=True,
        )
        job_bad({}, q)
        self.assertEqual((existing_novnc / "vnc.html").read_text(encoding="utf-8"), "OLD_WORKING")

        # SHA-256 mismatch fails closed
        job_hash = lan.make_fetch_novnc_job(
            base2,
            lambda _u, dst, _q, **_kw: shutil.copy2(good_zip, dst),
            RuntimeError, KeyboardInterrupt,
            expected_sha256="0" * 64,
        )
        q2 = queue.Queue()
        job_hash({}, q2)
        self.assertEqual((existing_novnc / "vnc.html").read_text(encoding="utf-8"), "OLD_WORKING")

        # Matching SHA-256 installs cleanly
        job_ok = lan.make_fetch_novnc_job(
            base2,
            lambda _u, dst, _q, **_kw: shutil.copy2(good_zip, dst),
            RuntimeError, KeyboardInterrupt,
            expected_sha256=good_sha,
        )
        q3 = queue.Queue()
        job_ok({}, q3)
        self.assertEqual((existing_novnc / "vnc.html").read_text(encoding="utf-8"), "<html>NEW_OK</html>")

    def test_tls_https_mode_sets_https_link_and_secure_cookie(self):
        import shutil
        import ssl
        cert_pair = lan.ensure_local_tls_cert(self.root / "certs", ("127.0.0.1", "localhost"))
        if cert_pair is None:
            self.skipTest("OpenSSL CLI unavailable in this test environment")
        cert_p, key_p = cert_pair
        tls_srv = lan.LanShareServer(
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
            log=lambda _m: None,
            localhost_only=True,
            use_tls=True,
            tls_certfile=cert_p,
            tls_keyfile=key_p,
        )
        try:
            tport = tls_srv.start_http(localhost_only=True)
            link = tls_srv.lan_link()
            self.assertTrue(link.startswith("https://"))
            boot_path = "/" + link.split("/", 3)[3]
            ctx = ssl._create_unverified_context()
            conn = http.client.HTTPSConnection("127.0.0.1", tport, timeout=3, context=ctx)
            conn.request("GET", boot_path)
            resp = conn.getresponse()
            resp.read()
            hdrs = dict(resp.getheaders())
            conn.close()
            self.assertEqual(resp.status, 303)
            sc = next((v for k, v in hdrs.items() if k.lower() == "set-cookie"), "")
            self.assertIn("Secure", sc)
            self.assertIn("HttpOnly", sc)
        finally:
            tls_srv.stop()

    def test_rate_limit_ip_allowlist_and_shutdown_token_invalidation(self):
        # Launch rate limit is 2 in test config -> 3rd attempt must return 429
        headers = {
            "X-YUMI-Token": self.srv.session_token,
            "Content-Type": "application/json",
        }
        body = json.dumps({"key": "missing.iso"}).encode()
        self.assertEqual(self._req("POST", "/api/launch", headers=headers, body=body)[0], 400)
        self.assertEqual(self._req("POST", "/api/launch", headers=headers, body=body)[0], 400)
        st_429, hdrs_429, _ = self._req("POST", "/api/launch", headers=headers, body=body)
        self.assertEqual(st_429, 429)
        self.assertIn("Retry-After", hdrs_429)

        # Network restriction rejects public non-LAN IPs
        self.assertTrue(lan.is_lan_client_ip("127.0.0.1"))
        self.assertTrue(lan.is_lan_client_ip("192.168.1.42"))
        self.assertTrue(lan.is_lan_client_ip("::ffff:10.0.0.5"))
        self.assertFalse(lan.is_lan_client_ip("8.8.8.8"))

        # Shutdown invalidates token and link
        old_token = self.srv.session_token
        self.srv.stop()
        self.assertEqual(self.srv.session_token, "")
        self.assertEqual(self.srv.lan_link(), "")
        self.assertFalse(self.srv.verify_token(old_token))


if __name__ == "__main__":
    unittest.main()
