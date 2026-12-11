"""Automated tests for disk safety guards, dry-run mode, formal job state machine,
crash recovery, power-loss/USB disconnect resilience, and ISO download management.
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import iso_resolver
import yumi_engine.imaging as imaging
import yumi_engine.job_state as job_state
import yumi_engine.jobs as jobs


def _drain(q: queue.Queue) -> list[dict]:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


class _HttpStream(io.BytesIO):
    def __init__(self, payload: bytes, *, status: int = 200, headers: dict | None = None, url: str = "https://mirror.example.org/distro.iso"):
        super().__init__(payload)
        self.status = status
        self.headers = {"Content-Length": str(len(payload)), **(headers or {})}
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class TestJobStateMachineAndAuditTrail(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = job_state.JobStateStore(self.root / "jobs_state.json")
        self.audit = job_state.AuditTrail(self.root / "audit.jsonl")

    def tearDown(self):
        self._tmp.cleanup()

    def test_valid_transitions_and_audit_trail(self):
        q = queue.Queue()
        tr = job_state.JobTracker("install_iso", q, target="USB:Linux-ISOs/ubuntu.iso", store=self.store, audit=self.audit)
        self.assertEqual(tr.state, job_state.JobPhase.QUEUED)
        with self.assertRaises(ValueError):
            tr.transition(job_state.JobPhase.COMPLETED)

        tr.transition(job_state.JobPhase.VALIDATING)
        tr.transition(job_state.JobPhase.PREPARING)
        tr.transition(job_state.JobPhase.EXECUTING)
        tr.transition(job_state.JobPhase.VERIFYING)
        tr.verified_sha256 = "a" * 64
        tr.transition(job_state.JobPhase.COMPLETED, "All verified")

        self.assertEqual(job_state.load_incomplete_jobs(self.store), [])
        entries = self.audit.read_recent()
        self.assertEqual(entries[-1]["state"], "COMPLETED")
        self.assertEqual(entries[-1]["verified_sha256"], "a" * 64)

    def test_crash_persistence_surfaces_incomplete_jobs(self):
        tr = job_state.JobTracker("download_iso", target="USB:ubuntu.iso", store=self.store, audit=self.audit)
        tr.transition(job_state.JobPhase.VALIDATING)
        tr.transition(job_state.JobPhase.PREPARING)
        tr.transition(job_state.JobPhase.EXECUTING)
        # Simulate crash without transitioning to a terminal state
        incomplete = job_state.load_incomplete_jobs(self.store)
        self.assertEqual(len(incomplete), 1)
        self.assertEqual(incomplete[0]["job_id"], tr.job_id)
        self.assertEqual(incomplete[0]["state"], "EXECUTING")

    def test_recovery_guidance_distinguishes_recoverable_and_irreversible(self):
        rec = job_state.recovery_guidance("install_iso", "failed")
        pre_wipe = job_state.recovery_guidance("wipe_drive", "failed", irreversible_reached=False)
        pre_prep = job_state.recovery_guidance("prepare_install", "failed", irreversible_reached=False)
        irrev = job_state.recovery_guidance("wipe_drive", "failed", irreversible_reached=True)
        self.assertIn("recoverable", rec.lower())
        self.assertNotIn("irreversible", pre_wipe.lower())
        self.assertIn("no disk contents changed", pre_wipe.lower())
        self.assertNotIn("irreversible", pre_prep.lower())
        self.assertIn("no disk contents changed", pre_prep.lower())
        self.assertIn("irreversible", irrev.lower())


class TestSafetyCapacityLayoutDryRunAndDisconnect(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.drive = self.root / "usb"
        (self.drive / "YUMI" / "Linux-ISOs").mkdir(parents=True)
        self.iso = self.root / "sample.iso"
        self.iso.write_bytes(b"ISO-PAYLOAD-1234567890" * 512)

    def tearDown(self):
        self._tmp.cleanup()

    def test_capacity_and_partition_layout_validation(self):
        ok, msg = job_state.validate_device_capacity(10 * 1024**3, 4 * 1024**3, operation="Flash")
        self.assertFalse(ok)
        self.assertIn("exceeds destination capacity", msg)

        lay_bad, why_bad = job_state.validate_partition_layout({"partitions": []}, expected_min_partitions=2)
        self.assertFalse(lay_bad)
        self.assertIn("expected at least 2 partition", why_bad.lower())

        lay_ok, _ = job_state.validate_partition_layout(
            {"partitions": [{"number": 1, "size": 1000}, {"number": 2, "size": 32}]},
            expected_min_partitions=2,
            expected_fstype="exfat",
            actual_fstype="exFAT",
        )
        self.assertTrue(lay_ok)

        # Native Windows/Linux layout helpers return List[Tuple[start, length]]
        self.assertTrue(
            job_state.validate_partition_layout(
                [(1048576, 16 * 1024**3)],
                expected_min_partitions=1,
            )[0]
        )
        self.assertTrue(
            job_state.validate_partition_layout(
                [(1048576, 16 * 1024**3), (16 * 1024**3 + 1048576, 32 * 1024**2)],
                expected_min_partitions=2,
            )[0]
        )
        self.assertFalse(job_state.validate_partition_layout([], expected_min_partitions=1)[0])
        self.assertFalse(job_state.validate_partition_layout(None, expected_min_partitions=1)[0])
        self.assertEqual(job_state.fingerprint_size_bytes({"size_bytes": 16 * 1024**3}), 16 * 1024**3)
        self.assertEqual(job_state.fingerprint_size_bytes({"size": 8 * 1024**3}), 8 * 1024**3)
        self.assertEqual(job_state.fingerprint_size_bytes({}), 0)

    def test_dry_run_mode_never_executes_writes(self):
        q = queue.Queue()
        with mock.patch("yumi_engine.jobs._guard_volume", return_value=True), \
             mock.patch("yumi_engine.jobs._ensure_drive_writable", return_value=True):
            jobs.run_install(
                {
                    "drive": str(self.drive),
                    "isoName": "sample.iso",
                    "isoPath": str(self.iso),
                    "category": "Linux-ISOs",
                    "distroName": "Sample",
                    "persistMb": 0,
                    "dry_run": True,
                },
                q,
            )
        msgs = _drain(q)
        self.assertTrue(any(m.get("type") == "dry_run" for m in msgs))
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs))
        self.assertFalse((self.drive / "YUMI" / "Linux-ISOs" / "sample.iso").exists())

        # Dry run wipe never invokes subprocess/diskpart
        q2 = queue.Queue()
        fake_fp = {"disk": 9, "size": 16 * 1024**3, "model": "MockUSB", "serial": "ABC"}
        with mock.patch("yumi_engine.jobs.IS_WINDOWS", True), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value=fake_fp), \
             mock.patch("yumi_engine.jobs._popen") as mock_popen:
            jobs.run_wipe({"device": "Z:", "dry_run": True, "fs": "exFAT", "label": "YUMI"}, q2)
        mock_popen.assert_not_called()
        msgs2 = _drain(q2)
        self.assertTrue(any(m.get("type") == "dry_run" and m.get("recoverable") is False for m in msgs2))
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs2))

    def test_usb_disconnect_and_pre_command_reconfirmation_abort(self):
        # 1. USB disconnect mid-copy cleans staging file and emits FAILED
        q = queue.Queue()
        real_open = open
        call_count = {"writes": 0}

        class _DisconnectingWriter:
            def __init__(self, f):
                self._f = f

            def write(self, data):
                call_count["writes"] += 1
                raise OSError(errno.ENODEV, "USB device unplugged mid-write")

            def flush(self):
                self._f.flush()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self._f.close()

        def patched_open(file, mode="r", *a, **kw):
            f = real_open(file, mode, *a, **kw)
            if "w" in mode and str(file).endswith(jobs.COPY_TMP_SUFFIX):
                return _DisconnectingWriter(f)
            return f

        with mock.patch("yumi_engine.jobs._guard_volume", return_value=True), \
             mock.patch("yumi_engine.jobs._ensure_drive_writable", return_value=True), \
             mock.patch("builtins.open", side_effect=patched_open):
            jobs.run_install(
                {
                    "drive": str(self.drive),
                    "isoName": "sample.iso",
                    "isoPath": str(self.iso),
                    "category": "Linux-ISOs",
                    "distroName": "Sample",
                    "persistMb": 0,
                },
                q,
            )

        msgs = _drain(q)
        states = [m.get("state") for m in msgs if m.get("type") == "job_state"]
        self.assertIn("EXECUTING", states)
        self.assertEqual(states[-1], "FAILED")
        self.assertFalse((self.drive / "YUMI" / "Linux-ISOs" / "sample.iso").exists())
        self.assertFalse((self.drive / "YUMI" / "Linux-ISOs" / ("sample.iso" + jobs.COPY_TMP_SUFFIX)).exists())

        # 2. Target disk changes between initial check and pre-command reconfirmation -> aborted cleanly
        q2 = queue.Queue()
        fake_fp = {"disk": 9, "size": 16 * 1024**3, "model": "MockUSB", "serial": "ABC"}
        with mock.patch("yumi_engine.jobs.IS_WINDOWS", False), \
             mock.patch("yumi_engine.jobs._device_is_boot_backing", return_value=False), \
             mock.patch("yumi_engine.jobs.YUMI2DISK") as mock_v2d, \
             mock.patch("yumi_engine.jobs._guard_job_target", side_effect=[fake_fp, None]), \
             mock.patch("yumi_engine.jobs.sudo_script") as mock_sudo:
            mock_v2d.exists.return_value = True
            mock_v2d.name = "Ventoy2Disk.sh"
            jobs.run_prepare({"device": "/dev/sdz", "mode": "install"}, q2)
        mock_sudo.assert_not_called()
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 1 for m in _drain(q2)))

    def test_independent_verification_catches_tampering_and_passes_cleanly(self):
        q = queue.Queue()
        with mock.patch("yumi_engine.jobs._guard_volume", return_value=True), \
             mock.patch("yumi_engine.jobs._ensure_drive_writable", return_value=True), \
             mock.patch("yumi_engine.jobs.check_volume", return_value=""):
            jobs.run_install(
                {
                    "drive": str(self.drive),
                    "isoName": "sample.iso",
                    "isoPath": str(self.iso),
                    "category": "Linux-ISOs",
                    "distroName": "Sample",
                    "persistMb": 0,
                    "verify": True,
                },
                q,
            )
        msgs = _drain(q)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs))
        dest_iso = self.drive / "YUMI" / "Linux-ISOs" / "sample.iso"
        ok, src_sha, dst_sha, _ = job_state.independent_verify_file(self.iso, dest_iso)
        self.assertTrue(ok)
        self.assertEqual(src_sha, dst_sha)

        # Flip one byte in written ISO and verify independent check fails
        corrupted = bytearray(dest_iso.read_bytes())
        corrupted[12] ^= 0xFF
        dest_iso.write_bytes(bytes(corrupted))
        ok_bad, _, _, err_bad = job_state.independent_verify_file(self.iso, dest_iso)
        self.assertFalse(ok_bad)
        self.assertIn("mismatch", err_bad.lower())


class TestIsoDownloadManagementAndMirrors(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.drive = self.root / "usb"
        (self.drive / "YUMI" / "Linux-ISOs").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_html_masquerade_and_source_health_check(self):
        html_bytes = b"<!DOCTYPE html><html><title>Wait 5 seconds</title></html>"
        self.assertTrue(iso_resolver.looks_like_html_payload(html_bytes, "application/octet-stream"))
        self.assertFalse(iso_resolver.looks_like_html_payload(b"\x00CD001\x01", "application/x-iso9660-image"))

        entry = {
            "type": "direct_file",
            "url": "https://bad.example.org/fake.iso",
            "mirrors": ["https://good.example.org/real.iso"],
        }

        def fake_open(url, timeout=15, method="GET", extra_headers=None):
            if "bad.example.org" in url:
                return _HttpStream(html_bytes, headers={"Content-Type": "text/html"}, url=url)
            return _HttpStream(b"ISO9660_BINARY" * 64, headers={"Content-Type": "application/octet-stream", "Accept-Ranges": "bytes", "Content-Range": "bytes 0-511/52428800"}, url=url)

        with mock.patch("iso_resolver._open", side_effect=fake_open):
            health = iso_resolver.check_source_health(entry)
        self.assertTrue(health["ok"])
        self.assertEqual(health["primary"]["url"], "https://good.example.org/real.iso")
        self.assertTrue(health["primary"]["supports_range"])

    def test_download_to_file_rejects_html_undersized_and_bad_hash(self):
        q = queue.Queue()
        part = self.drive / "YUMI" / "Linux-ISOs" / "test.iso.part"
        with mock.patch(
            "yumi_engine.jobs.urllib.request.urlopen",
            return_value=_HttpStream(b"<html>404 Error</html>", headers={"Content-Type": "text/html"}),
        ):
            with self.assertRaises(jobs.DownloadError):
                jobs.download_to_file("https://example.org/test.iso", part, q, label="test.iso")
        self.assertFalse(part.exists())

        # Reject undersized ISO when min_bytes set
        with mock.patch(
            "yumi_engine.jobs.urllib.request.urlopen",
            return_value=_HttpStream(b"BINARY" * 10, headers={"Content-Type": "application/octet-stream"}),
        ):
            with self.assertRaises(jobs.DownloadError):
                jobs.download_to_file("https://example.org/test.iso", part, q, label="test.iso", min_bytes=1024 * 1024)

        # Reject mismatched trusted SHA-256
        with mock.patch(
            "yumi_engine.jobs.urllib.request.urlopen",
            return_value=_HttpStream(b"BINARY_OK" * 64, headers={"Content-Type": "application/octet-stream"}),
        ):
            with self.assertRaises(jobs.DownloadError):
                jobs.download_to_file(
                    "https://example.org/test.iso",
                    part,
                    q,
                    label="test.iso",
                    expected_sha256="f" * 64,
                )

    def test_run_download_iso_falls_back_to_healthy_mirror_and_verifies_sha256(self):
        payload = b"REAL_ISO_STREAM_DATA_" * 128
        expected_sha = hashlib.sha256(payload).hexdigest()
        source_entry = {
            "type": "direct_file",
            "url": "https://mirror1.invalid/distro-26.iso",
            "mirrors": [{"type": "direct_file", "url": "https://mirror2.valid/distro-26.iso"}],
            "sha256": expected_sha,
            "min_bytes": 100,
        }

        def fake_urlopen(req, timeout=30, context=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "mirror1.invalid" in url:
                return _HttpStream(b"<!doctype html><html>Mirror down</html>", headers={"Content-Type": "text/html"})
            return _HttpStream(payload, headers={"Content-Type": "application/octet-stream"})

        q = queue.Queue()
        with mock.patch("yumi_engine.jobs._guard_volume", return_value=True), \
             mock.patch("yumi_engine.jobs._ensure_drive_writable", return_value=True), \
             mock.patch("yumi_engine.jobs.check_volume", return_value=""), \
             mock.patch("yumi_engine.jobs.sync_installed_txt", return_value=None), \
             mock.patch("yumi_engine.jobs.urllib.request.urlopen", side_effect=fake_urlopen):
            jobs.run_download_iso(
                {
                    "drive": str(self.drive),
                    "category": "Linux-ISOs",
                    "distroName": "Distro 26",
                    "persistMb": 0,
                    "sourceEntry": source_entry,
                },
                q,
            )

        msgs = _drain(q)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs), msgs)
        dest_iso = self.drive / "YUMI" / "Linux-ISOs" / "distro-26.iso"
        self.assertTrue(dest_iso.is_file())
        self.assertEqual(hashlib.sha256(dest_iso.read_bytes()).hexdigest(), expected_sha)

    def test_new_iso_resolver_types_and_catalog_coverage(self):
        import json as _json

        self.assertTrue(iso_resolver.has_download({"type": "page_link", "url": "https://a.example/dl", "pattern": "*.iso"}))
        self.assertTrue(iso_resolver.has_download({"type": "github_latest", "repo": "org/repo", "pattern": "*.iso"}))
        self.assertTrue(iso_resolver.has_download({"type": "json_field", "url": "https://a.example/api", "field": "url"}))
        self.assertFalse(iso_resolver.has_download({"type": "unsupported", "reason": "no_source"}))

        def fake_open(url, timeout=15, method="GET", extra_headers=None):
            if url == "https://dl.example/page":
                html = b'<a href="x-1.0.iso.sha256">sha</a><a href="files/x-2.0-amd64.iso">dl</a>'
                return _HttpStream(html, headers={"Content-Type": "text/html"}, url=url)
            if url == "https://api.github.com/repos/org/repo/releases/latest":
                body = _json.dumps({
                    "assets": [
                        {"name": "app-1.0.iso.sha256", "browser_download_url": "https://gh.example/app-1.0.iso.sha256"},
                        {"name": "app-1.0-x86_64.iso", "browser_download_url": "https://gh.example/app-1.0-x86_64.iso"},
                    ]
                }).encode("utf-8")
                return _HttpStream(body, headers={"Content-Type": "application/json"}, url=url)
            if url == "https://api.example/build":
                return _HttpStream(b'{"url": "https://cdn.example/pop-24.04.iso"}', headers={"Content-Type": "application/json"}, url=url)
            if url == "https://mirror.example/release/":
                return _HttpStream(b'<a href="/release/20261206/">20261206/</a><a href="other-1/">other-1/</a>', headers={"Content-Type": "text/html"}, url=url)
            if url == "https://mirror.example/release/20261206/":
                return _HttpStream(b'<a href="cld-20261206-x86_64.iso">cld</a>', headers={"Content-Type": "text/html"}, url=url)
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch("iso_resolver._open", side_effect=fake_open):
            self.assertEqual(
                iso_resolver.resolve({"type": "page_link", "url": "https://dl.example/page", "pattern": "x-*.iso"}),
                "https://dl.example/files/x-2.0-amd64.iso",
            )
            self.assertEqual(
                iso_resolver.resolve({"type": "github_latest", "repo": "org/repo", "pattern": "app-*.iso"}),
                "https://gh.example/app-1.0-x86_64.iso",
            )
            self.assertEqual(
                iso_resolver.resolve({"type": "json_field", "url": "https://api.example/build", "field": "url"}),
                "https://cdn.example/pop-24.04.iso",
            )
            self.assertEqual(
                iso_resolver.resolve({"type": "dirtree", "base": "https://mirror.example/release/", "pattern": "cld-*.iso", "max_hops": 1}),
                "https://mirror.example/release/20261206/cld-20261206-x86_64.iso",
            )

        repo_root = Path(__file__).resolve().parent.parent
        distros = _json.loads((repo_root / "distros.json").read_text(encoding="utf-8"))["distros"]
        sources = _json.loads((repo_root / "iso_sources.json").read_text(encoding="utf-8"))["entries"]
        self.assertEqual(set(sources.keys()), {d["name"] for d in distros})
        available = [name for name, entry in sources.items() if iso_resolver.has_download(entry)]
        self.assertGreaterEqual(len(available), 108)

    def test_extract_boot_image_from_zip_and_zip_slip_rejection(self):
        import zipfile

        dest = self.drive / "YUMI" / "System-Tools"
        dest.mkdir(parents=True, exist_ok=True)
        good_zip = dest / "mt86plus.iso.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("mt86plus_9.10_x86_64.iso", b"ISO_DATA" * 16)
            zf.writestr("README.txt", b"readme")

        out = jobs._extract_boot_image_from_zip(good_zip, dest)
        self.assertIsNotNone(out)
        self.assertEqual(out.name, "mt86plus_9.10_x86_64.iso")
        self.assertTrue(out.is_file())

        bad_zip = dest / "evil.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../../evil.iso", b"BAD")
        with self.assertRaises(RuntimeError):
            jobs._extract_boot_image_from_zip(bad_zip, dest)

    def test_wipe_drive_reconfirms_identity_validates_layout_and_handles_cancel(self):
        import threading

        # 1. Pre-clean identity shift aborts before diskpart runs
        q1 = queue.Queue()
        fake_fp = {"disk": 9, "size": 16 * 1024**3, "model": "MockUSB", "serial": "SER123"}
        with mock.patch("yumi_engine.jobs.IS_WINDOWS", True), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value=fake_fp), \
             mock.patch("yumi_engine.jobs._win32_lock_and_dismount_letter", return_value=None), \
             mock.patch("yumi_engine.jobs._check_target", return_value=(False, "Disk shifted", None)), \
             mock.patch("yumi_engine.jobs._popen") as mock_dp:
            jobs.run_wipe({"device": "Z:", "fs": "exFAT", "label": "YUMI"}, q1)
        mock_dp.assert_not_called()
        msgs1 = _drain(q1)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 1 for m in msgs1))

        # 2. Pre-set cancel_event stops wipe cleanly as rc=2 (CANCELLED) without calling diskpart
        ev = threading.Event()
        ev.set()
        q2 = queue.Queue()
        jobs.run_wipe({"device": "Z:", "cancel_event": ev}, q2)
        msgs2 = _drain(q2)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 2 for m in msgs2))

        # 3. Post-format empty partition layout fails closed
        q3 = queue.Queue()

        class _FakeProc:
            returncode = 0
            stdout = iter(["DiskPart succeeded.\n"])
            def wait(self): return 0

        with mock.patch("yumi_engine.jobs.IS_WINDOWS", True), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value=fake_fp), \
             mock.patch("yumi_engine.jobs._win32_lock_and_dismount_letter", return_value=None), \
             mock.patch("yumi_engine.jobs._check_target", return_value=(True, "ok", fake_fp)), \
             mock.patch("yumi_engine.jobs._wait_for_disk_volume", return_value=True), \
             mock.patch("yumi_engine.jobs._popen", return_value=_FakeProc()), \
             mock.patch("yumi_engine.jobs._windows_partition_layout", return_value=[]):
            jobs.run_wipe({"device": "Z:", "fs": "exFAT", "label": "YUMI"}, q3)
        msgs3 = _drain(q3)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 1 for m in msgs3))

        # 4. Real fingerprint ("size_bytes") and tuple layout pass wipe validation cleanly
        q4 = queue.Queue()
        real_fp = {"disk": "9", "size_bytes": 16 * 1024**3, "model": "MockUSB", "serial": "SER123"}

        class _FakeProcOk:
            returncode = 0
            def __init__(self):
                self.stdout = iter(["DiskPart succeeded.\n"])
            def wait(self): return 0

        with mock.patch("yumi_engine.jobs.IS_WINDOWS", True), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value=real_fp), \
             mock.patch("yumi_engine.jobs._win32_lock_and_dismount_letter", return_value=None), \
             mock.patch("yumi_engine.jobs._check_target", return_value=(True, "ok", real_fp)), \
             mock.patch("yumi_engine.jobs._wait_for_disk_volume", return_value=True), \
             mock.patch("yumi_engine.jobs._popen", side_effect=lambda *a, **kw: _FakeProcOk()), \
             mock.patch("yumi_engine.jobs._windows_partition_layout", return_value=[(1048576, 16 * 1024**3)]):
            jobs.run_wipe({"device": "Z:", "fs": "exFAT", "label": "YUMI"}, q4)
        msgs4 = _drain(q4)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs4), msgs4)

        # 5. Zero-byte capacity failure aborts before diskpart and never claims sectors were modified
        q5 = queue.Queue()
        zero_fp = {"disk": "9", "size_bytes": 0, "model": "MockUSB", "serial": "SER123"}
        with mock.patch("yumi_engine.jobs.IS_WINDOWS", True), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value=zero_fp), \
             mock.patch("yumi_engine.jobs._popen") as mock_dp5:
            jobs.run_wipe({"device": "Z:", "fs": "exFAT", "label": "YUMI"}, q5)
        mock_dp5.assert_not_called()
        msgs5 = _drain(q5)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 1 for m in msgs5))
        self.assertFalse(any("IRREVERSIBLE OPERATION" in (m.get("text") or "") for m in msgs5))

    def test_prepare_drive_uses_size_bytes_and_handles_prewrite_failure_cleanly(self):
        import zipfile
        tools_dir = self.root / "YUMI4Windows" / "tools"
        tools_dir.mkdir(parents=True)
        vzip = tools_dir / "ventoy-1.1.19-windows.zip"
        with zipfile.ZipFile(vzip, "w") as zf:
            zf.writestr("ventoy-1.1.19/Ventoy2Disk.exe", b"MZ")

        # 1. Real Windows fingerprint ("size_bytes") passes capacity check in dry-run
        q1 = queue.Queue()
        real_fp = {"disk": "9", "size_bytes": 16 * 1024**3, "model": "MockUSB", "serial": "SER123"}
        with mock.patch("yumi_engine.jobs.IS_WINDOWS", True), \
             mock.patch("yumi_engine.jobs.BASE_DIR", self.root), \
             mock.patch("yumi_engine.jobs.is_elevated", return_value=True), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value=real_fp), \
             mock.patch("yumi_engine.jobs.resolve_prepare_mode_ex", return_value=("install", "clean")):
            jobs.run_prepare({"device": "Z:", "mode": "install", "dry_run": True}, q1)
        msgs1 = _drain(q1)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs1), msgs1)

        # 2. Zero capacity fails cleanly before Ventoy2Disk without claiming irreversible disk modification
        q2 = queue.Queue()
        zero_fp = {"disk": "9", "size_bytes": 0, "model": "MockUSB", "serial": "SER123"}
        with mock.patch("yumi_engine.jobs.IS_WINDOWS", True), \
             mock.patch("yumi_engine.jobs.BASE_DIR", self.root), \
             mock.patch("yumi_engine.jobs.is_elevated", return_value=True), \
             mock.patch("yumi_engine.jobs._guard_job_target", return_value=zero_fp), \
             mock.patch("yumi_engine.jobs.resolve_prepare_mode_ex", return_value=("install", "clean")), \
             mock.patch("yumi_engine.jobs._popen") as mock_v2d:
            jobs.run_prepare({"device": "Z:", "mode": "install"}, q2)
        mock_v2d.assert_not_called()
        msgs2 = _drain(q2)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 1 for m in msgs2))
        self.assertFalse(any("IRREVERSIBLE OPERATION" in (m.get("text") or "") for m in msgs2))

    def test_restore_flash_and_clone_enforce_preclean_reconfirmation_and_cancel_state(self):
        import threading
        import yumi_engine.imaging as imaging

        img = self.root / "disk_img.bin"
        img.write_bytes(b"RAWIMAGE" * 4096)

        # 1. Pre-clean target shift aborts flash_image BEFORE _diskpart_clean_disk is called
        q_shift = queue.Queue()
        fake_fp = {"disk": 8, "size": 64 * 1024**2, "model": "MockFlash", "serial": "FLASH1"}
        with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
             mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
             mock.patch("yumi_engine.imaging._guard_job_target", side_effect=[fake_fp, None]), \
             mock.patch("yumi_engine.imaging._diskpart_clean_disk") as mock_clean:
            imaging.run_flash_image({"device": "8", "imgPath": str(img), "driveBytes": 64 * 1024**2}, q_shift)
        mock_clean.assert_not_called()
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 1 for m in _drain(q_shift)))

        # 2. Pre-clean serial shift aborts clone BEFORE _diskpart_clean_disk runs
        q_clone = queue.Queue()
        with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
             mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
             mock.patch("yumi_engine.imaging._guard_job_target", return_value=fake_fp), \
             mock.patch("yumi_engine.imaging._check_target", return_value=(True, "ok", fake_fp)), \
             mock.patch("yumi_engine.imaging._windows_disk_identity_by_index", return_value={"serial": "WRONG_DISK"}), \
             mock.patch("yumi_engine.imaging._diskpart_clean_disk") as mock_clean_clone:
            imaging.run_clone_drive(
                {
                    "srcDevice": "7",
                    "dstDevice": "8",
                    "srcBytes": 32 * 1024**2,
                    "dstBytes": 64 * 1024**2,
                    "expectedSerial": "EXPECTED123",
                },
                q_clone,
            )
        mock_clean_clone.assert_not_called()
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 1 for m in _drain(q_clone)))

        # 3. Mid-execution cancel_event records rc=2 (CANCELLED), never rc=0
        ev = threading.Event()
        ev.set()
        q_cancel = queue.Queue()
        with mock.patch("yumi_engine.imaging.IS_WINDOWS", True), \
             mock.patch("yumi_engine.imaging.is_elevated", return_value=True), \
             mock.patch("yumi_engine.imaging._guard_job_target", return_value=fake_fp):
            imaging.run_clone_drive(
                {"srcDevice": "7", "dstDevice": "8", "cancel_event": ev},
                q_cancel,
            )
        msgs_cancel = _drain(q_cancel)
        self.assertTrue(any(m.get("type") == "done" and m.get("rc") == 2 for m in msgs_cancel))
        self.assertFalse(any(m.get("type") == "done" and m.get("rc") == 0 for m in msgs_cancel))


if __name__ == "__main__":
    unittest.main()
