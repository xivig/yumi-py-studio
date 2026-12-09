"""Automated release readiness, license audit, CI config, and checksum manifest tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts import release_audit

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


if __name__ == "__main__":
    unittest.main()
