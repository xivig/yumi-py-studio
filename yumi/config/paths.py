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

APP_VERSION = "1.1.17"
UPDATE_CHECK_URL = "https://yumiusb.com/downloads/yumipyversion.txt"
UPDATE_DOWNLOAD_URL = "https://yumiusb.com/yumi_py/#download-yumi"
AUTO_CHECK_FOR_UPDATES = True
PENDRIVELINUX_OS_URL = "https://pendrivelinux.com/os"

__all__ = [
    "APP_VERSION",
    "AUTO_CHECK_FOR_UPDATES",
    "BASE_DIR",
    "IS_LINUX",
    "IS_WINDOWS",
    "OSIMG_DEFAULT_LABEL",
    "PENDRIVELINUX_OS_URL",
    "PORTABLEEMU_DIR",
    "PORTABLEEMU_ZIP_URL",
    "SETTINGS_PATH",
    "UPDATE_CHECK_URL",
    "UPDATE_DOWNLOAD_URL",
    "VENTOY_DIR",
    "YUMI2DISK",
    "YUMI4LINUX",
    "YUMIFILES",
    "yumi_root",
]
