"""GUI application startup, elevation, and lifecycle entrypoint."""

from __future__ import annotations

from yumi_engine.errlog import ignored, recent as errlog_recent
from yumi_engine.core import *  # noqa: F401,F403
from yumi_engine.theme import *  # noqa: F401,F403
from yumi_engine.winraw import *  # noqa: F401,F403
from yumi_engine.drives import *  # noqa: F401,F403
from yumi_engine.imaging import *  # noqa: F401,F403
from yumi_engine.jobs import *  # noqa: F401,F403
from yumi_engine.testboot import *  # noqa: F401,F403
from yumi.config.paths import (
    APP_VERSION,
    AUTO_CHECK_FOR_UPDATES,
    PENDRIVELINUX_OS_URL,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_URL,
)
from yumi.ui.widgets import _configure_ttk_styles, _set_windows_app_id
from yumi.ui.dialogs import _show_license_dialog
from yumi.ui.main_window import YumiApp
from yumi.ui.system_helpers import (
    _fetch_latest_version, _is_root, _open_url, _open_url_worker,
    _parse_version, _relaunch_app, _relaunch_as_admin,
    _relaunch_as_root_linux, _relaunch_cmd, _url_fallback_message,
)


def main():
    # Must happen before any Tk()/messagebox call below, including the
    # admin-elevation prompt a few lines down.
    _set_windows_dpi_awareness()
    _set_windows_app_id()

    # Windows: request admin elevation if not already elevated.
    # Check this first - if we relaunch as admin, no point showing the
    # disclaimer twice (once now, once again after relaunch).
    if IS_WINDOWS and not _is_admin():
        answer = messagebox.askyesno(
            "Administrator required",
            "YUMI needs Administrator privileges to prepare drives and create "
            "persistence files.\n\nRestart as Administrator now?",
        )
        if answer:
            _relaunch_as_admin()
            return
        # User said no - continue without elevation (ISO copy still works)

    # Linux: mandatory, not opt-in - a Yes/No dialog with a silent
    # unprivileged fallback would defeat the point (declining, or mistyping
    # the password, just puts you back in today's "prompted again later
    # mid-operation" situation). So: always relaunch as root, retry on a
    # wrong password, and only fall through to running unprivileged if no
    # elevation method exists on this system at all.
    elif not IS_WINDOWS and not _is_root():
        # No intermediate messagebox here on purpose - pkexec/sudo show
        # their own native "Authentication required" dialog immediately
        # after this, which already makes clear elevated privileges are
        # being requested. A YUMI-authored heads-up first just added an
        # extra click in front of the real prompt.
        _relaunch_as_root_linux()
        return

    # Show license/disclaimer - must accept to continue
    if not _show_license_dialog():
        sys.exit(0)

    app = YumiApp()
    _configure_ttk_styles(app)

    def _on_app_close():
        # Stop any active local QEMU test/VM session or LAN Share headless VMs
        # so closing YUMI Py never leaves QEMU running or hangs shutdown.
        cancel_ev = getattr(app, "_job_cancel_event", None)
        if cancel_ev is not None:
            try:
                cancel_ev.set()
            except Exception:
                ignored()
        try:
            terminate_active_qemu_procs()
        except Exception:
            ignored()
        if getattr(app, "_lan_server", None):
            try:
                app._lan_server.stop()
            except Exception:
                ignored()
        app.destroy()
    app.protocol("WM_DELETE_WINDOW", _on_app_close)

    app.mainloop()

