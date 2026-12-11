"""Application version constants and resolved directory paths."""

from yumi_engine.core import (
    BASE_DIR,
    IS_LINUX,
    IS_WINDOWS,
    OSIMG_DEFAULT_LABEL,
    PORTABLEEMU_DIR,
    PORTABLEEMU_ZIP_URL,
    SETTINGS_PATH,
    VENTOY_DIR,
    YUMI2DISK,
    YUMI4LINUX,
    YUMIFILES,
)
from yumi_engine.drives import yumi_root

APP_VERSION = "1.1.20"
GITHUB_REPO = "xivig/yumi-py-studio"
REPO_DESCRIPTION = (
    "Cross-platform multiboot USB creator (Ventoy + PendriveLinux) — "
    "YUMI Py Studio Edition with Bootstrap 5 Studio UI, Fast File Clone/Backup, "
    "hardened LAN Share, strict download & disk identity verification, and "
    "automated Windows/Linux CI/CD releases."
)
UPDATE_CHECK_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
UPDATE_DOWNLOAD_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
AUTO_CHECK_FOR_UPDATES = True
PENDRIVELINUX_OS_URL = "https://pendrivelinux.com/os"

__all__ = [
    "APP_VERSION",
    "AUTO_CHECK_FOR_UPDATES",
    "BASE_DIR",
    "GITHUB_REPO",
    "IS_LINUX",
    "IS_WINDOWS",
    "OSIMG_DEFAULT_LABEL",
    "PENDRIVELINUX_OS_URL",
    "PORTABLEEMU_DIR",
    "PORTABLEEMU_ZIP_URL",
    "REPO_DESCRIPTION",
    "SETTINGS_PATH",
    "UPDATE_CHECK_URL",
    "UPDATE_DOWNLOAD_URL",
    "VENTOY_DIR",
    "YUMI2DISK",
    "YUMI4LINUX",
    "YUMIFILES",
    "yumi_root",
]
