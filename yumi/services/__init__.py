"""Service facade layer cleanly decoupling UI from yumi_engine operations."""

from yumi.services.backup_service import backup_drive, clone_drive, flash_image
from yumi.services.download_service import (
    DownloadCancelled,
    DownloadError,
    download_to_file,
    filename_from_url,
    resolve_iso_download,
)
from yumi.services.drive_service import (
    check_volume,
    detect_drive_systems,
    drive_prepared,
    drive_status,
    fingerprint_mismatch,
    list_drives,
    verify_fingerprint,
)
from yumi.services.iso_service import (
    find_matching_distro,
    find_matching_installed_distro,
    installed_summary,
    scan_installed,
    scan_installed_details,
)

__all__ = [
    "DownloadCancelled",
    "DownloadError",
    "backup_drive",
    "check_volume",
    "clone_drive",
    "detect_drive_systems",
    "download_to_file",
    "drive_prepared",
    "drive_status",
    "filename_from_url",
    "find_matching_distro",
    "find_matching_installed_distro",
    "fingerprint_mismatch",
    "flash_image",
    "installed_summary",
    "list_drives",
    "resolve_iso_download",
    "scan_installed",
    "scan_installed_details",
    "verify_fingerprint",
]
