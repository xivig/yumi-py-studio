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
        with mock.patch("yumi_engine.testboot._probe_windows_whpx_accel", return_value=None), \
             mock.patch("yumi_engine.testboot._kvm_usable", return_value=False):
            flags, hw_active = testboot._resolve_accel(fake_bin, "auto")
        self.assertEqual(flags, ["--accel", "tcg,thread=multi"])
        self.assertFalse(hw_active)

        with mock.patch("yumi_engine.testboot._probe_windows_whpx_accel", return_value=["--accel", "whpx,kernel-irqchip=off"]), \
             mock.patch("yumi_engine.testboot._kvm_usable", return_value=False):
            flags_whpx, hw_whpx = testboot._resolve_accel(fake_bin, "force hardware")
        self.assertEqual(flags_whpx, ["--accel", "whpx,kernel-irqchip=off"])
        self.assertTrue(hw_whpx)

    def test_is_accel_init_error_detection(self):
        self.assertTrue(testboot._is_accel_init_error(["failed to initialize WHPX: Access is denied"]))
        self.assertTrue(testboot._is_accel_init_error(["Could not access KVM kernel module"]))
        self.assertFalse(testboot._is_accel_init_error(["cdrom boot ok"]))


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

    def test_query_token_sets_httponly_cookie_and_launch_enforces_post(self):
        st, hdrs, _ = self._req("GET", f"/?token={self.srv.session_token}")
        self.assertEqual(st, 200)
        set_cookie = next((v for k, v in hdrs.items() if k.lower() == "set-cookie"), "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)

        # GET /api/launch must be rejected with 405 Method Not Allowed
        st_get_launch, hdrs_get, _ = self._req(
            "GET",
            "/api/launch?key=Linux-ISOs/alpine.iso",
            headers={"Authorization": f"Bearer {self.srv.session_token}"},
        )
        self.assertEqual(st_get_launch, 405)
        self.assertEqual(hdrs_get.get("Allow"), "POST")

        # POST /api/launch succeeds with valid token and binds proxy to 127.0.0.1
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
            self.assertEqual(self.srv.sessions["Linux-ISOs/alpine.iso"].proxy.listen_host, "127.0.0.1")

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
