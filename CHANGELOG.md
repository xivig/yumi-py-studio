# YUMI Py changelog

## 1.1.17
- **Security (LAN Share)**:
  - **Authenticated HTTP(S) & WebSocket Relay**: Bound internal `websockify` exclusively to `127.0.0.1` (never `0.0.0.0`) and relayed noVNC console traffic through the authenticated `/websockify` endpoint on the main HTTP(S) server with per-session, short-lived, single-use `ws_token` credentials, LAN IP allowlist checks, and `409 Conflict` competing-client protection.
  - **HTTPS/TLS & Bootstrap Session Cookies**: Added `"Encrypt (HTTPS)"` mode (`use_tls` + automatic local TLS certificate generation via `ensure_local_tls_cert()`), `Secure` flag on session cookies over HTTPS, and single-use `?bootstrap=` tokens exchanged via `303` redirect for `HttpOnly; SameSite=Strict` cookies (rejected legacy `?token=` URL authentication).
  - **Pinned noVNC Supply-Chain Integrity**: Added pinned SHA-256 verification (`NOVNC_ARCHIVE_SHA256`), download/uncompressed size caps (`16 MiB` / `64 MiB`), zip-slip/symlink/executable validation (`validate_novnc_zip_archive()`), and atomic rollback installation in `make_fetch_novnc_job()`.
- **Release & Download Integrity**: Enforced strict `sha256.txt` verification in `fetch_ventoy.py` (with explicit `--allow-unverified` / offline override) and added SHA-256 verification, Authenticode checks, download/uncompressed size caps, pre-extraction zip member/binary validation, and atomic rollback installs in `fetch_qemu.py` / `yumi_engine/jobs.py`.
- **ISO Resolver & Downloads**: Added source health checks (`check_source_health`), HTML error-page detection (`looks_like_html_payload`), fallback mirror resolution, minimum ISO size checks, optional SHA-256 validation, and provenance logging.
- **Disk Safety, Reliability & Recovery**: Added formal `JobPhase` state machine (`JobTracker`), crash state persistence (`jobs_state.json`), append-only JSONL `AuditTrail`, `dry_run` preview mode, pre-clean/pre-command physical device identity reconfirmation across ISO install, Prepare, Wipe, Restore, Flash Image, and Clone Drive, capacity validation, cancellation checkpoints, post-format partition layout checks, independent SHA-256 read-back verification, and recoverable-vs-irreversible guidance.
- **Architecture & UX**: Modularized the GUI into the `yumi/` package (`app.py`, `config/`, `services/`, `ui/`), added hardware Drive Dashboard details, live Progress stage/verification badges, Pinorama-style `DiagnosticsDialog` (searchable logs & audit viewer with export), `FirstRunWizard`, compatibility badges, and keyboard shortcuts (`F5`, `Ctrl+F`, `Ctrl+D`, `Ctrl+1..8`).
- **Auto-Update Notification & Verified Self-Update**: Switched update checks (`yumi/services/update_service.py`) to GitHub Releases (`xivig/yumi-py-studio`), added a persistent header update notification pill (`⬆ Update v<ver>`), toast alerts, About tab repo description/status badge & `"Update Now…"` action, and an interactive update dialog with progress bar, `SHA256SUMS.txt` + PE/ELF header verification, and one-click download/install + relaunch.
- **Testing & CI/CD**: Added 59+ automated unit/integration/security tests (`tests/`) using mocks, loopback HTTP(S)/WebSocket clients, headless Tk, and disposable temp images, plus formal compatibility matrix (`docs/compatibility_matrix.md`), reproducible build guide (`docs/REPRODUCIBLE_BUILD.md`), release sanity audit tool (`scripts/release_audit.py`), and full GitHub Actions CI/CD building & publishing verified Windows (`build-onefile.bat`) and Linux (`build-onefile.sh`) binaries alongside unified `SHA256SUMS.txt`.

## 1.1.16
- Installed tab: sort by name, category or newest, and search by name or folder.
- Errors YUMI carries on from (a drive unplugged mid-scan, a busy file) are now noted in `errors.log` in YUMI's settings folder, and the latest ones are included in Copy diagnostics.
- Linux builds no longer print a "pkg_resources is deprecated" warning when YUMI starts.
- Eject (Windows) works like "Safely Remove Hardware": it now also works for USB drives Windows shows as "Local Disk", pauses YUMI's own drive checks while ejecting, and says what's blocking it (for example a File Explorer window) when Windows refuses.
- Fixed (Linux): links in YUMI didn't open in the built app. The browser now runs as you (not root, also when YUMI was started with pkexec) and without YUMI's bundled libraries.
- Faster Windows builds: the non-UI code moved into the `yumi_engine` folder (keep it next to `yumi_gui.py`), and the build compiles only the parts of Pillow YUMI uses.

## 1.1.15
- Disks holding Windows, Linux or macOS, and the disk the computer is running from, are hidden from the drive list. Put an `ALLOWERASE` file on a disk to list it anyway.
- All disks are listed on Linux, including NVMe drives in USB enclosures.
- Erasing a disk that holds an operating system, or isn't a removable USB drive, needs ERASE typed to confirm.
- Copies are flushed to the drive as they go, so the speed shown is real and the final "flushing" step is quick.
- More reliable drag and drop on Linux.
- Windows-on-VHD: finds the Windows image wherever it is, opens archives that hold the ISO, and supports split images. Windows X-Lite and Phoenix LiteOS files are recognized by name, including .7z / .zip / .rar.
- Windows: the VHD being installed, and Windows disks during heavy disk activity, no longer appear in the drive list.

## 1.1.14
- Fixed (Windows): after Prepare, YUMI could write to the wrong partition; a blank drive made every drive look unformatted; a CD/DVD drive could be mistaken for Disk 0.
- YUMI checks the drive is still the one you picked before every write, and stops if it was swapped or reformatted.
- Before erasing, YUMI names any installed system or encryption it finds on the drive.
- New "Get started" steps on the Create tab for a drive that isn't set up yet.
- Erase warnings name the whole disk and its partitions; Remove names only the volume it touches.
- Drag and drop ISO, IMG and VHD(x) files onto the Create or Add Multiple tab.
- Checks for a new version at startup (can be turned off in About).
- Fixed: unknown ISOs were detected as a Windows 11 installer. Alpine Linux added.
- Installed.txt is rebuilt from what's actually on the drive; an interrupted copy never looks installed.

## 1.1.13
- One task at a time: the drive picker and drive-changing buttons are locked while a job runs.
- Prepared drives get a YUMIDRV lock file that blocks Prepare and Wipe until it's deleted.
- Status chip next to the drive picker, elapsed time and plain-words progress, and a result card with next steps.
- Fixed: the mouse wheel didn't scroll several lists.
- Linux builds: the two build scripts no longer share a cache.

## 1.1.12
- Prepare and Update open one dialog: filesystem, reserved space (with a live preview), Secure Boot and the safety snapshot.
- Fixed: no way to change Secure Boot on an up-to-date drive.

## 1.1.11
- Settings and logs live in your user folder; portable mode supported.
- Drive Tools (was Backup/Restore): save a copy, write an image, copy to another drive, test boot.
- Rewritten Write image for Windows and Linux.
- Install PendriveLinux OS to the drive, with a choice of which menu boots first.
- Tabs appear only when the selected drive can use them.
- Protection against erasing the drive YUMI runs from. Build scripts fetch the latest Ventoy.

## 1.1.10
- Ventoy 1.1.18, using Ventoy's own release files.
- LAN Share QR codes for phones and tablets.
- Third-party license notices in About.

## 1.0.1 – 1.0.9
- Auto Download, Backup/Restore/Clone, QEMU test boot with persistence and VM disks, LAN Share boot from a browser, Light/Dark themes, automatic selection of a YUMI drive at startup, and Windows detection fixes for ext4 drives.
