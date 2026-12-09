"""Update checking, Linux/Windows browser URL opening, and elevation helpers."""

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


# ── Update check ────────────────────────────────────────────────────────────
def _parse_version(v: str) -> tuple:
    """Turn '1.10.2' into (1, 10, 2) for a numeric comparison. Falls back to
    an empty tuple for anything that doesn't look like a version number."""
    parts = re.split(r"[._-]", v.strip())
    out = []
    for p in parts:
        if p.isdigit():
            out.append(int(p))
        else:
            break
    return tuple(out)


def _fetch_latest_version(timeout: int = 6) -> str:
    """Download and return the latest version string from UPDATE_CHECK_URL,
    or '' on any failure (offline, timeout, 404, etc.)."""
    try:
        req = urllib.request.Request(
            UPDATE_CHECK_URL, headers={"User-Agent": "YUMI-GUI-Update-Check"}
        )
        ctx = _https_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        return raw.strip().splitlines()[0].strip() if raw.strip() else ""
    except Exception:
        return ""


# ── Linux browser fix ──────────────────────────────────────────────────────────
def _open_url(url: str) -> None:
    """Open a link in the user's browser (on a worker thread).

    Linux needs care: YUMI runs as root (via sudo or pkexec), and browsers
    refuse to run as root or can't reach the user's desktop session. The
    PyInstaller bundle's LD_LIBRARY_PATH would also leak into the browser and
    can break it. So the opener runs as the original user (SUDO_UID /
    PKEXEC_UID), with the bundle's library path removed and the user's
    HOME / XAUTHORITY / D-Bus session set. Same approach as UUI's _open_url."""
    if not url:
        return
    threading.Thread(target=_open_url_worker, args=(url,), daemon=True).start()


def _open_url_worker(url: str) -> None:
    import webbrowser
    if IS_WINDOWS:
        try:
            os.startfile(url)
            return
        except Exception:
            ignored()
        try:
            subprocess.Popen(["powershell", "-NoProfile", "-Command", f"Start-Process '{url}'"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=_WNOW)
            return
        except Exception:
            ignored()
    elif IS_LINUX:
        env = _clean_subprocess_env() or os.environ.copy()
        popen_kw = {}
        owner = _original_uid_gid()          # None unless root via sudo/pkexec
        if owner:
            import pwd
            uid, gid = owner
            try:
                pw = pwd.getpwuid(uid)
                groups = os.getgrouplist(pw.pw_name, gid)
            except Exception:
                pw, groups = None, [gid]
            runtime = f"/run/user/{uid}"
            if pw:
                env["HOME"] = pw.pw_dir
                env["USER"] = env["LOGNAME"] = pw.pw_name
                xauth = os.path.join(pw.pw_dir, ".Xauthority")
                if not env.get("XAUTHORITY") and os.path.exists(xauth):
                    env["XAUTHORITY"] = xauth
            env["XDG_RUNTIME_DIR"] = runtime
            if os.path.exists(f"{runtime}/bus"):
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"
            if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
                env["DISPLAY"] = ":0"
            # Run as the user (user/group/extra_groups need Python 3.9+), from
            # a folder they can read (not the root-only onefile extraction dir).
            popen_kw = dict(user=uid, group=gid, extra_groups=groups, cwd="/")
        for cmd in (["xdg-open", url], ["gio", "open", url],
                    ["sensible-browser", url], ["x-www-browser", url]):
            if not shutil.which(cmd[0], path=env.get("PATH")):
                continue
            try:
                proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=True, **popen_kw)
            except Exception:
                ignored()
                continue
            try:
                if proc.wait(timeout=3) == 0:
                    return
                # non-zero exit: try the next opener
            except subprocess.TimeoutExpired:
                return               # still running (browser starting) - success
        if owner:                    # don't fall back to a browser running as root
            _url_fallback_message(url)
            return
    try:
        if webbrowser.open_new_tab(url):
            return
    except Exception:
        ignored()
    _url_fallback_message(url)


def _url_fallback_message(url: str) -> None:
    messagebox.showinfo(
        "Open in browser",
        f"Could not launch a browser automatically.\n\nCopy this URL:\n{url}",
    )


_RELAUNCH_STRIP_ENV = (
    "_MEIPASS",
    "_MEIPASS2",
    "_PYI_ARCHIVE_FILE",
    "_PYI_SPLASH_IPC",
    "_PYI_PARENT_PROCESS_LEVEL",
    "NUITKA_ONEFILE_PARENT",
    "NUITKA_ONEFILE_BINARY",
    "NUITKA_ONEFILE_TEMP",
    "TCL_LIBRARY",
    "TK_LIBRARY",
)


def _clean_relaunch_env() -> dict:
    """Return an environment copy stripped of PyInstaller/Nuitka onefile temp vars
    so a newly spawned instance unpacks cleanly instead of reusing the dying parent's
    temp directory or parent bootstrapper PID."""
    env = os.environ.copy()
    for k in _RELAUNCH_STRIP_ENV:
        env.pop(k, None)
    return env


def _is_frozen_binary() -> bool:
    return bool(
        getattr(sys, "frozen", False)
        or "__compiled__" in globals()
        or getattr(sys, "__compiled__", False)
        or os.environ.get("NUITKA_ONEFILE_BINARY")
    )


def _relaunch_app() -> None:
    """Restart YUMI in a fresh process (used after the theme toggle, since
    THEME is resolved once at import time)."""
    try:
        args = _relaunch_cmd()
        clean_env = _clean_relaunch_env()
        if IS_WINDOWS:
            if _is_frozen_binary():
                # Scrub temp onefile vars from the current process env right before
                # handing off through ShellExecuteW so Explorer spawns an independent
                # instance cleanly outside any Nuitka/PyInstaller job object and
                # honors the exe's UAC manifest automatically.
                for k in _RELAUNCH_STRIP_ENV:
                    os.environ.pop(k, None)
                import ctypes
                params = " ".join(f'"{a}"' for a in args[1:])
                workdir = os.path.dirname(os.path.abspath(args[0])) or None
                rc = ctypes.windll.shell32.ShellExecuteW(
                    None, "open", args[0], params or None, workdir, 1
                )
                if rc <= 32:
                    rc = ctypes.windll.shell32.ShellExecuteW(
                        None, "runas", args[0], params or None, workdir, 1
                    )
                if rc <= 32:
                    raise OSError(f"ShellExecuteW failed with code {rc}")
            else:
                cflags = (
                    getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
                )
                try:
                    subprocess.Popen(args, env=clean_env, close_fds=True, creationflags=cflags)
                except OSError as exc:
                    winerr = getattr(exc, "winerror", None)
                    if winerr == 740:
                        import ctypes
                        params = " ".join(f'"{a}"' for a in args[1:])
                        ctypes.windll.shell32.ShellExecuteW(None, "runas", args[0], params, None, 1)
                    elif winerr == 5:
                        fallback_flags = (
                            getattr(subprocess, "DETACHED_PROCESS", 0)
                            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                        )
                        subprocess.Popen(args, env=clean_env, close_fds=True, creationflags=fallback_flags)
                    else:
                        raise
        else:
            subprocess.Popen(args, env=clean_env, close_fds=True)
    except Exception as e:
        messagebox.showwarning(
            "Restart needed",
            f"Couldn't restart automatically ({e}).\nPlease close and reopen YUMI "
            "to apply the new theme.",
        )
    sys.exit(0)


def _relaunch_as_admin() -> None:
    import ctypes
    args = _relaunch_cmd()
    params = " ".join(f'"{a}"' for a in args[1:])
    workdir = os.path.dirname(os.path.abspath(args[0])) or None
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", args[0], params or None, workdir, 1)
    if rc <= 32:
        messagebox.showwarning(
            "Elevation failed",
            f"UAC elevation failed (code {rc}). Try right-clicking and choosing "
            "'Run as administrator'.",
        )
    sys.exit(0)


def _is_root() -> bool:
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def _relaunch_cmd() -> List[str]:
    """The argv to re-invoke this same running program with."""
    nuitka_bin = os.environ.get("NUITKA_ONEFILE_BINARY")
    if nuitka_bin:
        return [os.path.abspath(nuitka_bin)] + sys.argv[1:]
    if getattr(sys, "frozen", False):
        return [os.path.abspath(sys.executable)] + sys.argv[1:]
    if "__compiled__" in globals() or getattr(sys, "__compiled__", False):
        return [os.path.abspath(sys.argv[0])] + sys.argv[1:]
    return [sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:]


def _relaunch_as_root_linux() -> None:
    """Re-exec the whole app as root, prompting for a password exactly once
    up front so nothing later in the session (drive prep, permission
    fixes, etc.) needs to ask again.

    Elevation strategy, in order:
      1. Cached/passwordless sudo (NOPASSWD rule or already-cached
         credentials) - silent, no dialog at all.
      2. pkexec - shows a native graphical password dialog. This is the
         important path for a desktop app: it works whether YUMI was
         launched from a terminal or by double-clicking a desktop icon,
         since it doesn't depend on a controlling terminal the way sudo's
         own prompt does.
      3. Plain sudo - falls back to sudo's own TTY password prompt. Only
         useful if there's a controlling terminal (e.g. launched via
         `./yumi_py` from a shell); if launched from a desktop icon with
         neither pkexec nor a cached sudo credential available, sudo has
         nowhere to prompt and will simply fail, same as it always would.

    os.execvp replaces this process outright in every case - there's no
    Python process left afterward to layer any additional prompting on
    top of sudo's/pkexec's own, and no risk of asking for the password
    twice.

    Both sudo and pkexec commonly reset $HOME to /root for the elevated
    process (sudo does this by default via the "always_set_home" sudoers
    setting even when -E is passed; pkexec always does it). Tk/X11 look
    up the X authentication cookie at $XAUTHORITY, falling back to
    $HOME/.Xauthority if that's unset - so once $HOME becomes /root,
    that fallback silently points at a file that doesn't exist, the X11
    connection is refused, and Tk throws trying to open its root window.
    The practical symptom is exactly "enter password, then it instantly
    closes with no visible error" (there's no console attached to a
    desktop-launched binary to show one). The fix is to explicitly
    forward the real DISPLAY/XAUTHORITY values into the elevated
    process ourselves rather than relying on HOME-relative fallbacks.
    """
    has_sudo = bool(shutil.which("sudo"))
    has_pkexec = bool(shutil.which("pkexec"))

    if not has_sudo and not has_pkexec:
        messagebox.showerror(
            "Elevation tool not found",
            "YUMI needs to run as root and requires sudo or pkexec to be "
            "installed.\n\nInstall one of them, or run YUMI manually as root.",
        )
        sys.exit(1)

    cmd = _relaunch_cmd()

    # Capture the *current* (pre-elevation) DISPLAY/XAUTHORITY so we can
    # hand them to the elevated process explicitly, regardless of what
    # HOME gets reset to. If XAUTHORITY isn't set at all, fall back to
    # the conventional ~/.Xauthority path for the real (pre-elevation)
    # user - root can read it fine (root bypasses file permissions), the
    # problem is only ever locating it once HOME points at /root instead.
    display = os.environ.get("DISPLAY", "")
    xauth = os.environ.get("XAUTHORITY") or str(Path.home() / ".Xauthority")

    # Best-effort extra safety net: explicitly allow the root user to
    # connect to this X session. Harmless no-op if xhost isn't installed
    # (e.g. a minimal/Wayland-only system) or the session doesn't use X11.
    if display and shutil.which("xhost"):
        try:
            _run(["xhost", "+SI:localuser:root"], capture_output=True, timeout=3)
        except Exception:
            ignored()

    def _env_wrap(base_cmd: List[str]) -> List[str]:
        """Prefix a command with `env DISPLAY=... XAUTHORITY=...` so the
        elevated process gets the real values no matter how HOME/env
        gets reset by sudo or pkexec."""
        assignments = []
        if display:
            assignments.append(f"DISPLAY={display}")
        if xauth:
            assignments.append(f"XAUTHORITY={xauth}")
        if not assignments:
            return base_cmd
        return ["env"] + assignments + base_cmd

    # 1. Passwordless sudo (cached credentials or a NOPASSWD rule) - no
    #    dialog needed at all.
    if has_sudo:
        try:
            test = _run(["sudo", "-n", "true"], capture_output=True, timeout=3)
        except Exception:
            test = None
        if test is not None and test.returncode == 0:
            try:
                os.execvp("sudo", ["sudo", "-E"] + _env_wrap(cmd))
            except OSError:
                ignored()  # fall through to the other strategies below

    # 2. pkexec - native GUI password dialog, no controlling terminal
    #    required. Preferred over sudo's TTY prompt for a desktop app.
    if has_pkexec:
        try:
            os.execvp("pkexec", ["pkexec"] + _env_wrap(cmd))
        except OSError:
            ignored()  # fall through to plain sudo below

    # 3. Plain sudo - relies on sudo's own TTY prompt, exactly like the
    #    user typing `sudo ./yumi_py` themselves in a terminal.
    if has_sudo:
        try:
            os.execvp("sudo", ["sudo"] + _env_wrap(cmd))
        except OSError as e:
            messagebox.showerror("Elevation failed", f"Could not run sudo: {e}")
            sys.exit(1)

    messagebox.showerror(
        "Elevation failed",
        "Could not elevate to root using pkexec or sudo.",
    )
    sys.exit(1)


