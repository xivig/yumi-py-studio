"""Download orchestration, resume handling, and QEMU archive integrity checks."""

from typing import Optional

from yumi_engine.core import iso_resolver
from yumi_engine.job_state import load_incomplete_jobs
from yumi_engine.jobs import (
    DownloadCancelled,
    DownloadError,
    download_to_file,
    filename_from_url,
    run_download_iso,
    run_download_portableemu,
)


def resolve_iso_download(distro_id: str, url: str = "") -> Optional[dict]:
    """Resolve direct ISO URL/filename metadata via ``iso_resolver`` when available."""
    if not iso_resolver:
        return None
    fn = getattr(iso_resolver, "resolve_with_metadata", None) or getattr(iso_resolver, "resolve", None)
    if callable(fn):
        res = fn(distro_id) if isinstance(distro_id, dict) else fn({"type": "direct_file", "url": url})
        return res if isinstance(res, dict) else {"url": res}
    return None


def check_source_health(entry: dict, timeout: int = 15) -> dict:
    """Check whether a source entry and its fallback mirrors return binary content."""
    if not iso_resolver:
        return {"ok": False, "error": "iso_resolver unavailable", "candidates": []}
    fn = getattr(iso_resolver, "check_source_health", None)
    return fn(entry, timeout=timeout) if callable(fn) else {"ok": False, "error": "health check unsupported"}


__all__ = [
    "DownloadCancelled",
    "DownloadError",
    "check_source_health",
    "download_to_file",
    "filename_from_url",
    "load_incomplete_jobs",
    "resolve_iso_download",
    "run_download_iso",
    "run_download_portableemu",
]
