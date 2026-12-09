"""Drive discovery, fingerprint verification, protection, and preparation service."""

from pathlib import Path
from typing import Optional

from yumi_engine.drives import (
    ALLOW_ERASE_MARKERS,
    DRIVE_LOCK_MARKERS,
    LOCK_MARKER_NAME,
    check_volume,
    detect_drive_systems,
    drive_prepared,
    drive_root,
    drive_status,
    fingerprint_mismatch,
    has_allow_erase_marker,
    installed_ventoy_version,
    list_drives,
    packaged_ventoy_version,
    resolve_prepare_mode,
    resolve_prepare_mode_ex,
    verify_fingerprint,
    volume_identity,
    volume_identity_mismatch,
)
from yumi_engine.job_state import (
    get_default_audit_trail,
    independent_verify_file,
    load_incomplete_jobs,
    recovery_guidance,
    validate_device_capacity,
    validate_partition_layout,
)
from yumi_engine.jobs import run_prepare, run_wipe


def is_protected_drive(drive_info: dict) -> bool:
    """Return True when a drive has a write-protection or lock marker."""
    if drive_info.get("protected") or drive_info.get("locked"):
        return True
    p = drive_info.get("path") or drive_info.get("device")
    if not p:
        return False
    root = drive_root(p)
    if not root:
        return False
    return any((root / marker).exists() for marker in DRIVE_LOCK_MARKERS)


__all__ = [
    "ALLOW_ERASE_MARKERS",
    "DRIVE_LOCK_MARKERS",
    "LOCK_MARKER_NAME",
    "check_volume",
    "detect_drive_systems",
    "drive_prepared",
    "drive_root",
    "drive_status",
    "fingerprint_mismatch",
    "get_default_audit_trail",
    "has_allow_erase_marker",
    "independent_verify_file",
    "installed_ventoy_version",
    "is_protected_drive",
    "list_drives",
    "load_incomplete_jobs",
    "packaged_ventoy_version",
    "recovery_guidance",
    "resolve_prepare_mode",
    "resolve_prepare_mode_ex",
    "run_prepare",
    "run_wipe",
    "validate_device_capacity",
    "validate_partition_layout",
    "verify_fingerprint",
    "volume_identity",
    "volume_identity_mismatch",
]
