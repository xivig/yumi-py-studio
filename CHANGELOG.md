# YUMI Py changelog

## 1.1.21
- **Security Audit Hardening — Shell, `diskpart`, & Raw-Write Safety**:
  - Replaced all 16 `json.dumps()` shell-quoting sites in `yumi_engine/jobs.py` and `yumi_engine/imaging.py` with `shlex.quote()` and eliminated raw label/device interpolations inside bash `echo` lines (including `{safe_label}` in `_linux_format_reserved_space_script`).
  - Added `_safe_diskpart_label()` and `_safe_diskpart_fs()` allowlists across `run_wipe`, `_windows_format_reserved_space`, and `run_vhd_install`.
  - Replaced lazy `umount -l` with bounded `umount` + live mount checks in Linux `run_wipe`/`run_prepare`, added explicit failure checks after `wipefs`/`parted`/`fdisk`/`mkfs`/`dd`, added same-device protection, and fixed Linux `run_clone_drive` `cap_bytes // 4 MiB` truncation using `iflag=count_bytes`.
  - Added `_write_all()` in `_raw_block_copy()` to loop on short writes and fail closed on zero-byte writes.
- **LAN Share Hardening (`yumi_lan_share.py`, `yumi/ui/tabs/lanshare_tab.py`)**:
  - Eliminated silent HTTPS-to-HTTP downgrade when OpenSSL is absent (now prompts explicitly before starting plaintext HTTP).
  - Added `Host` and `Origin` allowlist validation for HTTP, `POST /api/launch`, and WebSocket upgrades; stripped `Origin` and `?ws_token=` before relaying to loopback `websockify`.
  - Redacted `ws_token`/`bootstrap`/`token` from HTTP logs and startup messages, reduced `DEFAULT_WS_TOKEN_TTL_SECONDS` to `60s`, invalidated active WS tokens/relays on `rotate_token()`, disabled directory listings (`403`), added `Content-Security-Policy`, enforced JSON `Content-Type` and body on `POST /api/launch`, added TLS cert expiry/SAN checks + Windows `icacls` key ACL hardening, and escaped commas on `-cdrom`.
- **Download, Update, Archive & Disk-Guard Integrity**:
  - Fixed the `yumiusb.com` substring bypass in `yumi/services/update_service.py`, added HTTPS redirect-downgrade/host-allowlist handlers across `update_service.py`, `fetch_qemu.py`, `fetch_ventoy.py`, and `download_to_file()`, bypassed `HTTP_PROXY` for loopback URLs, switched update hash comparison to `hmac.compare_digest()`, and retained Linux `.bak` backups on self-update.
  - Added `zf.testzip()`, ADS (`:`), and `.pyd`/`.sys`/`.drv`/`.ocx` checks and fail-closed Authenticode error handling in `fetch_qemu.py`; added special-node/FIFO, ZIP-symlink, ADS, and uncompressed-size checks to `fetch_ventoy.py`; replaced unverified `urlretrieve` / blind `extractall()` in `run_vhd_install()` and Windows `run_prepare()`.
  - Wrapped `_run_flash_image_linux()` and `run_vhd_install()` in `JobTracker`, avoided hardcoded `B:` / `Win11` label collision in `run_vhd_install()`, hardened `_run_restore_zip_backup()` with strict manifest/symlink/reserved-name/`relative_to()` checks (plus `hmac` import fix), failed closed on missing serial/size/bus/fstype/post-wipe layouts and aux partition append failures, removed `-E` from `sudo_script()`, separated sudo auth errors from script exit `1`, added 2 MiB audit-log rotation, PID+UUID state temp files, and eager `SetFilePointerEx` typing.
- **CI/CD, Builds, Compliance & Tests**:
  - Added Python `3.9` and `3.10` to `.github/workflows/ci.yml` and generated Python dependency SBOM JSON manifests in Windows/Linux build jobs.
  - Pinned build installs in `build-onefile.bat` (`requirements.txt`) and `build-onefile.sh` (adding `zstandard`), fixed Windows executable version metadata (`!APP_VER!.0`), updated `YUMI-Copying.txt` and `THIRD_PARTY_NOTICES.txt` (adding `wimlib`, `cygwin1.dll`/`cyggcc_s-1.dll`, persistence image templates, and GPLv2/LGPLv3 commercial-distribution guidance), and added 13 regression tests in `tests/test_audit_remediations.py`.
- **Updated Brand Icon & Windows ICO**:
  - Regenerated `yumi_icon.png` (`64×64` RGBA), `docs/assets/icon.png` (`164×164` RGBA), and multi-size `yumi.ico` (`16`–`256` RGBA) from `xivig-yumi.png`.

## 1.1.20
- **Expanded Auto Download & Install Catalog (108 Distributions)**:
  - Extended `iso_resolver.py` with `page_link`, `github_latest`, and `json_field` resolvers alongside improved `dirtree` path-prefix/breadcrumb safety, sidecar filtering, and `dir_pattern` subdirectory matching.
  - Added 52 live-verified distribution sources in `iso_sources.json` (expanding Auto Download and the Install menu's `Download ISO…` support from 56 to 108 distributions, including Ubuntu Server, Linux Mint / LMDE, CentOS Stream, Rocky Linux, AlmaLinux, Fedora Server, OpenSUSE, Arch Linux, CachyOS, EndeavourOS, Garuda, KDE Neon, Manjaro, NixOS, Nobara, ParrotOS, POP!_OS, Proxmox, Solus, Tails, TrueNAS, Void Linux, Zorin OS, Rescuezilla, SystemRescue, Ultimate Boot CD, Hiren's BootCD PE, Memtest86+, and more).
  - Added safe `.zip` boot image extraction (`_extract_boot_image_from_zip` with Zip-Slip and symlink guards) in `yumi_engine/jobs.py` so zipped ISO releases such as `Memtest86+` unpack directly into bootable images on the drive.
- **Elite Studio Auto Download Picker (`yumi/ui/tabs/download_tab.py`)**:
  - Redesigned the `Add Distros` selection dialog with a Studio header card, styled search bar (`Ctrl+F` focus, `Escape` clear/close), live category filter chips with counts, pre-built hover/selected distro cards with category color stripes, persistence/source badges, anti-aliased checkboxes, and `Select Visible` / `Clear` bulk controls.
- **Windows Nuitka Build Script (`build-onefile.bat`)**:
  - Added `:detect_runtime_dlls` to automatically enable `--include-windows-runtime-dlls=yes` when Visual Studio's `VC\Redist\MSVC` contains `vcruntime140.dll`, falling back to `=no` when absent (with `YUMI_INCLUDE_RUNTIME_DLLS` override support).

## 1.1.19
- **Bootstrap 5 Studio UI & Responsive Layout**:
  - Redesigned theme palettes (`yumi_engine/theme.py`) with Bootstrap 5 design tokens (`bs_primary`, `bs_indigo`, semantic alert/badge/button styles) across both Dark and Light modes, paired with custom vector-drawn Bootstrap Icons (`yumi/ui/icons.py`).
  - Standardized all application buttons and Diagnostics filter controls into smooth rounded capsule pills (`pill=True`, `RoundedBadge`) with consistent icon spacing, padding, and dialog footers.
  - Replaced native Windows/OS `messagebox` popups with Elite Studio themed dialogs (`yumi/ui/dialogs.py`) and redesigned the Clone destination picker with prominent selectable drive cards.
  - Eliminated UI-thread stalls by offloading disk identity/protection probes, drive sizing, and destination discovery into background workers across `on_clone_click`, `on_backup_click`, `on_write_image_click`, and `on_prepare_click`, and isolated the progress header (`_build_progress_panel` / `_fit_prog_pct_text`) so left labels never overlap right-side controls on narrow or Linux X11/Xvfb layouts.
- **Fast File Clone, Fast File Backup & Windows Multi-Partition Reliability**:
  - Added **Fast File Clone** (`yumi_engine/imaging.py`) for Ventoy/YUMI drives, standard single-partition drives, and GPT/MSR or small auxiliary EFI drives — copying only active files instead of cloning blank disk sectors, backed by 16 MiB double-buffered I/O and MBR tail-trim.
  - Resolved Windows VDS error `2147755356` on removable multi-partition disks by cleaning/formatting Partition 1 first via Win32 `IOCTL_DISK_SET_DRIVE_LAYOUT_EX` (with `DiskPart` rescan, `format.com`, and PowerShell `Format-Volume` fallbacks) before appending the EFI tail partition.
  - Added **Fast File Backup** (`.zip` archive with SHA-256 manifest) and **Fast File Restore** alongside sector-level raw `.img` backup and restore.
  - Fixed Python 3.10/3.11 f-string compatibility in `yumi_engine/imaging.py`, restored `_windows_disk_identity_and_protection` compatibility in `yumi_engine/drives.py`, and suppressed expected `WinError 1005` noise on RAW volumes.
- **PortableEMU (QEMU) Download & Verification**:
  - Updated `InstalledTabMixin._ensure_qemu_then` (`yumi/ui/tabs/installed_tab.py`) to check `fetch_qemu.resolve_expected_sha256` off-thread; prompts the user with an explicit warning when upstream publishes no `.sha256` file and passes `allow_unverified=True` only on approval while keeping `fetch_qemu.py` fail-closed by default, and fixed the recovery hint in `yumi/ui/dialogs.py`.
  - Updated `validate_qemu_zip_archive` and `_extract_validated_zip` in `fetch_qemu.py` to recognize exact top-level upstream helper entries (`PortableEMU/run-emu.cmd`, `PortableEMU/UsbDriveInfo.exe`) and skip extracting them onto disk while continuing to reject scripts and unexpected executables everywhere else.
- **CI/CD & Automated Verification**:
  - Fixed Linux X11 CI test compatibility in `test_diagnostics_and_wizard_dialogs_open_cleanly` and expanded `test_blocking_click_handlers_use_background_offload` to verify both Windows and Linux clone-probe paths cleanly across `ubuntu-latest` and `windows-latest`, alongside automated `CHANGELOG.md` notes extraction during GitHub Release publishing.

## 1.1.18
- **Disk Capacity & Post-Format Validation**:
  - Fixed `run_prepare`, `run_wipe`, and `_run_flash_image_inner` reading `live_fp.get("size")` instead of `"size_bytes"` (which caused `destination capacity could not be determined (0 bytes)` on real Windows and Linux drives); added `fingerprint_size_bytes()` in `yumi_engine/job_state.py`.
  - Fixed `validate_partition_layout()` and Windows `run_prepare` post-layout verification to accept `list`/`tuple` partition layouts returned by `_windows_partition_layout` and `_linux_partition_layout`.
  - Fixed `recovery_guidance()` falsely emitting `IRREVERSIBLE OPERATION` when `wipe_drive`, `prepare_install`, `flash_image`, or `clone_drive` fail during pre-write validation before `irreversible_reached` is set.
- **Raw Drive Cloning & Flashing (Windows)**:
  - Fixed `[Errno 5] WriteFile failed: Access is denied.` during `run_clone_drive` caused by Windows PnP mounting the newly-written MBR partition mid-copy: `_raw_block_copy` (on raw Windows devices/handles) and `_flash_write_image` now defer writing block 0 (sector 0 / MBR / GPT header) until all remaining blocks are written.
  - Updated `run_clone_drive` to lock/dismount `dstLetters` prior to `diskpart clean` and write through a single identity-verified handle from `_open_and_verify_raw_disk_handle`.
- **UI & Diagnostics Polish**:
  - Fixed progress bar header text overlap in `yumi/ui/main_window.py` and `yumi/ui/controllers/job_controller.py` by packing right-side controls (`Timer`, `Cancel`, `Copy log`, `Diagnostics…`) first in a dedicated container, eliding `_prog_pct_lbl` to fit available pixel width, and removing duplicate stage text from the timer label.
  - Fixed `RoundedCard._redraw` in `yumi/ui/widgets.py` calling `cv.lower(self.body)` (which spammed `errors.log` with `TclError: invalid boolean operator in tag search expression`) to use `self.body.lift()`.
  - Fixed `_read_appnd` in `yumi_engine/jobs.py` logging `FileNotFoundError` to `errors.log` when optional `APPND` markers are absent.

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
