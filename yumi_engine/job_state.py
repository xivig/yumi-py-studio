"""Formal job lifecycle state machine, crash-resilient persistence, safety
validators, independent verification helpers, and append-only audit trail.

This module complements ``yumi_engine.drives`` and ``yumi_engine.jobs`` so
disk-safety guards, post-format layout checks, recovery guidance, and job
state tracking live in a single cohesive unit.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import json
import os
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, Union

from yumi_engine.core import SETTINGS_PATH
from yumi_engine.errlog import ignored


class JobPhase(str, enum.Enum):
    QUEUED = "QUEUED"
    VALIDATING = "VALIDATING"
    PREPARING = "PREPARING"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


ACTIVE_PHASES = frozenset({
    JobPhase.QUEUED,
    JobPhase.VALIDATING,
    JobPhase.PREPARING,
    JobPhase.EXECUTING,
    JobPhase.VERIFYING,
})

TERMINAL_PHASES = frozenset({
    JobPhase.COMPLETED,
    JobPhase.FAILED,
    JobPhase.CANCELLED,
})

ALLOWED_TRANSITIONS: Dict[JobPhase, frozenset[JobPhase]] = {
    JobPhase.QUEUED: frozenset({JobPhase.VALIDATING, JobPhase.FAILED, JobPhase.CANCELLED}),
    JobPhase.VALIDATING: frozenset({JobPhase.PREPARING, JobPhase.FAILED, JobPhase.CANCELLED}),
    JobPhase.PREPARING: frozenset({JobPhase.EXECUTING, JobPhase.FAILED, JobPhase.CANCELLED}),
    JobPhase.EXECUTING: frozenset({JobPhase.VERIFYING, JobPhase.COMPLETED, JobPhase.FAILED, JobPhase.CANCELLED}),
    JobPhase.VERIFYING: frozenset({JobPhase.COMPLETED, JobPhase.FAILED, JobPhase.CANCELLED}),
    JobPhase.COMPLETED: frozenset(),
    JobPhase.FAILED: frozenset(),
    JobPhase.CANCELLED: frozenset(),
}

# Recoverability classification:
# True  -> failure leaves original drive/partition table intact (staging/temp files only)
# False -> modifies partition table or raw sectors; once started, rollback cannot undo disk writes
OPERATION_RECOVERABILITY: Dict[str, bool] = {
    "install_iso": True,
    "download_iso": True,
    "download_portableemu": True,
    "remove_iso": True,
    "backup_drive": True,
    "persistence_create": True,
    "prepare_update": True,
    "prepare_install": False,
    "wipe_drive": False,
    "flash_image": False,
    "clone_drive": False,
    "osimage_install": False,
    "vhd_install": True,
}


def is_operation_recoverable(operation: str) -> bool:
    return OPERATION_RECOVERABILITY.get(operation, False)


def recovery_guidance(
    operation: str,
    outcome: str = "failed",
    *,
    details: str = "",
    irreversible_reached: bool = False,
) -> str:
    """Return operation-specific rollback/recovery guidance that clearly separates
    recoverable staging failures from irreversible disk overwrites."""
    if outcome == "dry_run":
        kind = "recoverable" if OPERATION_RECOVERABILITY.get(operation, False) else "IRREVERSIBLE once writes begin"
        return f"Dry-run completed ({kind}); no disk sectors or files were modified."

    if operation == "download_iso":
        return (
            "Recoverable operation: any partial .part download is left on the drive cleanly so "
            "retrying resumes from the last byte offset (or delete the .part file to start fresh)."
        )
    if operation == "install_iso":
        return (
            "Recoverable operation: interrupted copies write only to a temporary .copying file "
            "which is removed automatically, leaving existing drive contents intact. Re-check "
            "USB cable stability / free space / FAT32 4 GiB limit and retry."
        )
    if operation == "backup_drive":
        return (
            "Recoverable operation: the source drive was only opened read-only and was not modified. "
            "Incomplete backup .img files are removed automatically."
        )
    if operation == "prepare_update":
        if irreversible_reached:
            return (
                "Bootloader files on VTOYEFI may be partially updated while your data partition "
                "remains untouched. Re-run 'Update YUMI Bootloader' once the drive settles."
            )
        return "Validation aborted before modifying the bootloader; the drive was left untouched."

    if outcome == "completed":
        return f"Operation completed cleanly ({operation})."

    if irreversible_reached:
        return (
            f"IRREVERSIBLE OPERATION ({operation}): partition tables or raw sectors were modified. "
            "YUMI cannot automatically roll back overwritten sectors on this disk. Do not write "
            "further data to the drive if you need file recovery; either restore from a prior "
            ".img backup, re-run the operation to completion, or run Wipe & Format before reuse."
        )

    extra = f" Details: {details}" if details else ""
    if outcome == "cancelled":
        return f"Cancelled before any destructive write ({operation}); no disk contents changed.{extra}"
    return f"Validation failed before any destructive write ({operation}); no disk contents changed.{extra}"


def _default_state_dir() -> Path:
    return Path(SETTINGS_PATH).parent


class AuditTrail:
    """Thread-safe append-only JSONL audit log for disk & download operations."""

    MAX_LOG_BYTES = 2 * 1024 * 1024  # rotate at 2 MiB to prevent unbounded growth

    def __init__(self, path: Optional[Path] = None):
        self.path = path or (_default_state_dir() / "operation_audit.jsonl")
        self._lock = threading.Lock()

    def record(
        self,
        *,
        job_id: str,
        operation: str,
        state: str,
        target: str = "",
        dry_run: bool = False,
        recoverable: Optional[bool] = None,
        source_sha256: str = "",
        verified_sha256: str = "",
        details: str = "",
        recovery_note: str = "",
    ) -> dict:
        entry = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "job_id": job_id,
            "operation": operation,
            "state": state,
            "recoverable": is_operation_recoverable(operation) if recoverable is None else bool(recoverable),
            "dry_run": bool(dry_run),
            "target": target,
            "source_sha256": source_sha256,
            "verified_sha256": verified_sha256,
            "details": details,
            "recovery_note": recovery_note,
        }
        line = json.dumps(entry, sort_keys=False) + "\n"
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size >= self.MAX_LOG_BYTES:
                    rotated = self.path.with_suffix(".jsonl.1")
                    os.replace(self.path, rotated)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                ignored()
        return entry

    def read_recent(self, limit: int = 50) -> List[dict]:
        if not self.path.is_file():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        out: List[dict] = []
        for raw in lines[-max(1, limit):]:
            try:
                out.append(json.loads(raw))
            except Exception:
                ignored()
        return out


_DEFAULT_AUDIT = AuditTrail()


def get_default_audit_trail() -> AuditTrail:
    return _DEFAULT_AUDIT


class JobCancelled(Exception):
    """Raised internally at cancellation checkpoints."""


class JobStateStore:
    """Persists active/recent job states across crashes so incomplete work can
    be inspected and resumed on restart."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path or (_default_state_dir() / "jobs_state.json")
        self._lock = threading.Lock()

    def _read_all(self) -> Dict[str, dict]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8", errors="replace"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_all(self, data: Dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def upsert(self, record: dict) -> None:
        with self._lock:
            data = self._read_all()
            # Bound history to most recent 100 jobs to avoid unbounded growth
            data[record["job_id"]] = record
            if len(data) > 100:
                oldest = sorted(data.values(), key=lambda r: r.get("updated_at", 0.0))
                for item in oldest[: len(data) - 100]:
                    data.pop(item.get("job_id"), None)
            try:
                self._write_all(data)
            except OSError:
                ignored()

    def load_incomplete_jobs(self) -> List[dict]:
        with self._lock:
            data = self._read_all()
        active_names = {p.value for p in ACTIVE_PHASES}
        return [r for r in data.values() if r.get("state") in active_names]


_DEFAULT_STORE = JobStateStore()


def load_incomplete_jobs(store: Optional[JobStateStore] = None) -> List[dict]:
    """Return jobs that remained in an active state (e.g. due to crash/power loss)."""
    return (store or _DEFAULT_STORE).load_incomplete_jobs()


class JobTracker:
    """Manages formal lifecycle transitions, cancellation checkpoints, temp-file
    cleanup, crash-state persistence, and operation audit logging for one job."""

    def __init__(
        self,
        operation: str,
        q: Optional[queue.Queue] = None,
        *,
        target: str = "",
        dry_run: bool = False,
        cancel_event: Optional[threading.Event] = None,
        store: Optional[JobStateStore] = None,
        audit: Optional[AuditTrail] = None,
        job_id: Optional[str] = None,
    ):
        self.job_id = job_id or uuid.uuid4().hex[:12]
        self.operation = operation
        self.q = q
        self.target = target
        self.dry_run = bool(dry_run)
        self.cancel_event = cancel_event
        self.store = store or _DEFAULT_STORE
        self.audit = audit or _DEFAULT_AUDIT
        self.state: JobPhase = JobPhase.QUEUED
        self.irreversible_reached: bool = False
        self.temp_paths: List[Path] = []
        self.source_sha256: str = ""
        self.verified_sha256: str = ""
        self.created_at = time.time()
        self.updated_at = self.created_at
        self._persist()
        self._audit("queued")

    def register_temp(self, path: Path) -> Path:
        p = Path(path)
        if p not in self.temp_paths:
            self.temp_paths.append(p)
        return p

    def cleanup_temps(self) -> List[str]:
        removed: List[str] = []
        for p in self.temp_paths:
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink()
                    removed.append(str(p))
            except OSError:
                ignored()
        return removed

    def mark_irreversible(self) -> None:
        self.irreversible_reached = True

    def transition(self, next_state: JobPhase, details: str = "") -> JobPhase:
        if isinstance(next_state, str):
            next_state = JobPhase(next_state)
        allowed = ALLOWED_TRANSITIONS.get(self.state, frozenset())
        if not (self.dry_run and self.state == JobPhase.VALIDATING and next_state == JobPhase.COMPLETED):
            if next_state not in allowed:
                raise ValueError(f"Invalid job transition {self.state.value} -> {next_state.value}")
        self.state = next_state
        self.updated_at = time.time()
        self._persist(details=details)
        if self.q is not None:
            self.q.put({
                "type": "job_state",
                "job_id": self.job_id,
                "operation": self.operation,
                "state": self.state.value,
                "recoverable": self.recoverable_now,
                "dry_run": self.dry_run,
                "details": details,
            })
        if self.state in TERMINAL_PHASES:
            note = recovery_guidance(
                self.operation,
                "completed" if self.state == JobPhase.COMPLETED else self.state.value.lower(),
                details=details,
                irreversible_reached=self.irreversible_reached,
            )
            self._audit(details=details, recovery_note=note)
        else:
            self._audit(details=details)
        return self.state

    @property
    def recoverable_now(self) -> bool:
        return is_operation_recoverable(self.operation) and not self.irreversible_reached

    def checkpoint(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise JobCancelled(f"{self.operation} cancelled at {self.state.value} checkpoint.")

    def _persist(self, details: str = "") -> None:
        self.store.upsert({
            "job_id": self.job_id,
            "operation": self.operation,
            "state": self.state.value,
            "recoverable": self.recoverable_now,
            "irreversible_reached": self.irreversible_reached,
            "dry_run": self.dry_run,
            "target": self.target,
            "details": details,
            "temp_paths": [str(p) for p in self.temp_paths],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        })

    def _audit(self, details: str = "", recovery_note: str = "") -> None:
        self.audit.record(
            job_id=self.job_id,
            operation=self.operation,
            state=self.state.value,
            target=self.target,
            dry_run=self.dry_run,
            recoverable=self.recoverable_now,
            source_sha256=self.source_sha256,
            verified_sha256=self.verified_sha256,
            details=details,
            recovery_note=recovery_note,
        )


def fingerprint_size_bytes(fp: Optional[dict]) -> int:
    """Return byte capacity from a Windows/Linux fingerprint dict (or 0 if unknown)."""
    if not isinstance(fp, dict):
        return 0
    for key in ("size_bytes", "size", "Size"):
        val = fp.get(key)
        if val not in (None, "", 0, "0"):
            try:
                parsed = int(val)
                if parsed > 0:
                    return parsed
            except (TypeError, ValueError):
                pass
    return 0


def validate_device_capacity(
    source_bytes: int,
    target_bytes: int,
    *,
    min_target_bytes: int = 0,
    reserve_bytes: int = 0,
    operation: str = "disk operation",
) -> Tuple[bool, str]:
    """Explicitly validate device capacity vs required bytes before disk operations."""
    if min_target_bytes and target_bytes <= 0:
        return False, f"{operation}: destination capacity could not be determined ({target_bytes} bytes)."
    if min_target_bytes and target_bytes < min_target_bytes:
        return False, (
            f"{operation}: target capacity ({target_bytes / (1024**2):.1f} MB) is below "
            f"minimum required ({min_target_bytes / (1024**2):.1f} MB)."
        )
    needed = max(0, int(source_bytes or 0)) + max(0, int(reserve_bytes or 0))
    if target_bytes > 0 and needed > target_bytes:
        deficit_mb = (needed - target_bytes) / (1024 * 1024)
        return False, (
            f"{operation}: required size ({needed / (1024**3):.2f} GB) exceeds destination "
            f"capacity ({target_bytes / (1024**3):.2f} GB) by {deficit_mb:.1f} MB."
        )
    return True, ""


def validate_partition_layout(
    layout: Optional[Union[dict, list, tuple]],
    *,
    expected_min_partitions: int = 1,
    expected_fstype: Optional[str] = None,
    actual_fstype: Optional[str] = None,
    require_nonempty_partition: bool = True,
) -> Tuple[bool, str]:
    """Validate partition table structure and filesystem after formatting/prepare."""
    if layout is None:
        return False, "Post-format validation failed: partition layout could not be read back."
    if isinstance(layout, dict):
        if not layout:
            return False, "Post-format validation failed: partition layout could not be read back."
        parts = layout.get("partitions")
        if parts is None:
            parts = layout.get("parts", [])
    elif isinstance(layout, (list, tuple)):
        parts = list(layout)
    else:
        return False, "Post-format validation failed: partition layout could not be read back."
    if len(parts) < expected_min_partitions:
        return False, (
            f"Post-format validation failed: expected at least {expected_min_partitions} "
            f"partition(s), found {len(parts)}."
        )

    def _part_size(p: Any) -> int:
        if isinstance(p, dict):
            return int(p.get("size") or p.get("length") or 0)
        if isinstance(p, (tuple, list)) and len(p) >= 2:
            return int(p[1] or 0)
        return 0

    if require_nonempty_partition and not any(_part_size(p) > 0 for p in parts):
        return False, "Post-format validation failed: all partitions report zero size."
    if expected_fstype:
        if not actual_fstype or not str(actual_fstype).strip():
            return False, (
                f"Post-format validation failed: expected filesystem {expected_fstype}, "
                "but actual filesystem could not be read back."
            )
        if expected_fstype.strip().lower() != actual_fstype.strip().lower():
            return False, (
                f"Post-format validation failed: expected filesystem {expected_fstype}, "
                f"found {actual_fstype}."
            )
    return True, ""


def compute_file_sha256(
    path: Path,
    *,
    block_size: int = 4 * 1024 * 1024,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return None
            buf = f.read(block_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def independent_verify_file(
    source_path: Path,
    written_path: Path,
    *,
    expected_sha256: Optional[str] = None,
    block_size: int = 4 * 1024 * 1024,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str, str, str]:
    """Independently re-open and verify written file contents against source or expected SHA-256.

    Returns ``(ok, source_sha256, verified_sha256, message)``.
    """
    src_p = Path(source_path)
    dst_p = Path(written_path)
    if not dst_p.is_file():
        return False, "", "", f"Written file missing for verification: {dst_p}"

    src_sha = (expected_sha256 or "").strip().lower()
    if not src_sha:
        if not src_p.is_file():
            return False, "", "", f"Source file missing for verification: {src_p}"
        if src_p.stat().st_size != dst_p.stat().st_size:
            return False, "", "", (
                f"Size mismatch after write: expected {src_p.stat().st_size} bytes, "
                f"found {dst_p.stat().st_size} bytes."
            )
        calc_src = compute_file_sha256(src_p, block_size=block_size, cancel_event=cancel_event)
        if calc_src is None:
            return False, "", "", "Verification cancelled."
        src_sha = calc_src

    dst_sha = compute_file_sha256(dst_p, block_size=block_size, cancel_event=cancel_event)
    if dst_sha is None:
        return False, src_sha, "", "Verification cancelled."

    if not hmac.compare_digest(src_sha, dst_sha):
        return False, src_sha, dst_sha, (
            f"Independent verification mismatch for {dst_p.name}: "
            f"expected SHA-256 {src_sha}, read back {dst_sha}."
        )
    return True, src_sha, dst_sha, f"Verified SHA-256: {dst_sha}"
