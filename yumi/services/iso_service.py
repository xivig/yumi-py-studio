"""ISO discovery, classification, and installed-distro mapping service."""

from pathlib import Path
from typing import List, Optional

from yumi_engine.core import (
    CATEGORIES,
    DISTROS,
    match_distro_by_filename,
    match_distro_for_installed,
)
from yumi_engine.drives import (
    filter_installed,
    read_installed,
    record_installed_distro,
    scan_installed,
    scan_installed_details,
    sort_installed,
    sync_installed_txt,
)


def find_matching_distro(filename: str) -> Optional[dict]:
    """Classify an ISO/IMG/VHD filename against ``DISTROS``."""
    return match_distro_by_filename(filename)


def find_matching_installed_distro(filename: str, category: str = "",
                                   distro_map: Optional[dict] = None) -> Optional[dict]:
    """Match an installed file back to its catalog entry using map + heuristics."""
    return match_distro_for_installed(filename, category, distro_map)


def installed_summary(drive_path: Path, query: str = "", sort_key: str = "name") -> List[dict]:
    """Return filtered and sorted installed entries for *drive_path*."""
    items = scan_installed_details(drive_path)
    if query:
        items = filter_installed(items, query)
    return sort_installed(items, sort_key)


__all__ = [
    "CATEGORIES",
    "DISTROS",
    "filter_installed",
    "find_matching_distro",
    "find_matching_installed_distro",
    "installed_summary",
    "read_installed",
    "record_installed_distro",
    "scan_installed",
    "scan_installed_details",
    "sort_installed",
    "sync_installed_txt",
]
