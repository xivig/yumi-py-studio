#!/usr/bin/env python3
"""
This file is part of YUMI

It is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 2 of the License, or
any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
GNU General Public License for more details. You should have received
a copy of the GNU General Public License along with it. If not, see
<https://www.gnu.org/licenses/>.
Copyright https://yumiusb.com (See YUMI-Copying.txt for more information,
Credits, and Licensing)

YUMI Py - Your Universal Multiboot Integrator: a Python/Tkinter app that
prepares a USB drive with Ventoy and adds ISOs, Windows-on-VHD and
PendriveLinux OS to it.

This entrypoint facade delegates the modular UI and services under ``yumi/``
and the core disk/imaging engine under ``yumi_engine/``, while re-exporting
all public symbols for backward compatibility.

Run: python3 yumi_gui.py
"""
from yumi_engine.errlog import ignored  # noqa: F401
from yumi_engine.errlog import recent as errlog_recent  # noqa: F401

from yumi_engine.core import *  # noqa: F401,F403
from yumi_engine.theme import *  # noqa: F401,F403
from yumi_engine.winraw import *  # noqa: F401,F403
from yumi_engine.drives import *  # noqa: F401,F403
from yumi_engine.imaging import *  # noqa: F401,F403
from yumi_engine.jobs import *  # noqa: F401,F403
from yumi_engine.testboot import *  # noqa: F401,F403

from yumi.config.paths import (  # noqa: F401
    AUTO_CHECK_FOR_UPDATES,
    PENDRIVELINUX_OS_URL,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_URL,
)

# Kept literal here so build scripts scanning APP_VERSION directly continue working.
APP_VERSION = "1.1.19"

from yumi.ui.widgets import *  # noqa: F401,F403
from yumi.ui.dialogs import *  # noqa: F401,F403
from yumi.ui.main_window import YumiApp  # noqa: F401
from yumi.ui.system_helpers import (  # noqa: F401
    _fetch_latest_version,
    _is_root,
    _open_url,
    _open_url_worker,
    _parse_version,
    _relaunch_app,
    _relaunch_as_admin,
    _relaunch_as_root_linux,
    _relaunch_cmd,
    _url_fallback_message,
)
from yumi.app import main  # noqa: F401

if __name__ == "__main__":
    main()
