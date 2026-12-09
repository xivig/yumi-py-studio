"""Disk backup, clone, and OS image flashing service wrappers."""

import queue

from yumi_engine.imaging import (
    FAT32_FS_NAMES,
    FAT32_MAX_FILE_BYTES,
    run_backup_drive,
    run_clone_drive,
    run_flash_image,
)


def backup_drive(body: dict, q: queue.Queue) -> None:
    """Execute backup job via ``yumi_engine.imaging.run_backup_drive``."""
    run_backup_drive(body, q)


def clone_drive(body: dict, q: queue.Queue) -> None:
    """Execute clone job via ``yumi_engine.imaging.run_clone_drive``."""
    run_clone_drive(body, q)


def flash_image(body: dict, q: queue.Queue) -> None:
    """Execute raw image flash job via ``yumi_engine.imaging.run_flash_image``."""
    run_flash_image(body, q)


__all__ = [
    "FAT32_FS_NAMES",
    "FAT32_MAX_FILE_BYTES",
    "backup_drive",
    "clone_drive",
    "flash_image",
    "run_backup_drive",
    "run_clone_drive",
    "run_flash_image",
]
