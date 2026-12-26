# YUMI Py Studio — Your Universal Multiboot Installer (v1.1.21)

> **Unofficial Community Fork & Enhanced Edition** based on official **YUMI Py v1.1.16** ([yumiusb.com/yumi_py](https://yumiusb.com/yumi_py/)).  
> Full credit for the original YUMI / YUMI Py architecture, Ventoy integration, PendriveLinux OS boot support, and distribution catalog belongs to the upstream **YUMI Project**.

A cross-platform Python/Tkinter multiboot USB creator powered by Ventoy with a Bootstrap 5-inspired Studio UI. Supports preparing drives, installing multiple Linux/Windows/utility ISOs, persistence files, Windows-on-VHD, PendriveLinux OS images, Auto Download, non-blocking Drive Tools (**Fast File Backup/Restore**, **Fast File Clone**, raw backup/restore/clone/wipe with physical device fingerprint safety checks), QEMU test booting, verified self-updates, and authenticated LAN Share.

## Requirements

- **Python 3.9+** with `tkinter`
- Optional packages (see `requirements.txt`):
  - `pillow` — Custom Ventoy boot menu background cropping/preview & anti-aliased spinner
  - `certifi` — Up-to-date CA bundle for HTTPS downloads and update checks
  - `zstandard` — `.img.zst` OS image decompression on Windows
  - `websockify` + `segno` — LAN Share browser VNC proxy and QR codes

## Running from Source

```bash
python yumi_gui.py
```

*(Note: Preparing drives, formatting persistence files, and raw disk operations require Administrator privileges on Windows or `root` via `sudo`/`pkexec` on Linux.)*

## Building Binaries

### Windows (`.exe`)

- **Fast one-file executable via PyInstaller** (no C compiler download required):
  ```bat
  scripts\build\build-pyinstaller.bat
  ```
  Outputs `dist\yumi_py-<version>.exe`.

- **One-file executable via Nuitka**:
  ```bat
  build-onefile.bat
  ```
  Outputs `dist\yumi_py-<version>.exe`. Set `YUMI_NO_PAUSE=1` to skip the final `pause` prompt in automated builds.

- **Standalone folder distribution via Nuitka**:
  ```bat
  scripts\build\build-standalone.bat
  ```
  Outputs `dist\yumi_gui.dist\yumi_py-<version>.exe`.

These scripts automatically detect Python 3.9+ (`py -3.9`, `py -3`, or `python`), fetch the latest official Windows Ventoy release via `fetch_ventoy.py`, install build dependencies, and package the application.

### Linux (Standalone binary via PyInstaller + Xft-enabled Python/Tk)

- **Ubuntu / Debian host**:
  ```bash
  bash build-onefile.sh
  ```
  Compiles Tcl/Tk 8.6.14 (with Xft font anti-aliasing) and Python 3.11.9 from source (cached in `.pybuild/`), fetches Linux Ventoy via `fetch_ventoy.py`, and outputs `dist/yumi_py-<version>`.

- **Legacy glibc 2.17 build via Docker (`manylinux2014`)**:
  ```bash
  bash scripts/build/build-manylinux2014.sh
  ```
  Outputs `dist/yumi_py-<version>-legacy`.

## Project Layout

- `yumi_gui.py` — Thin facade & build entrypoint re-exporting `yumi` and `yumi_engine` symbols
- `yumi/` — Modular application shell, configuration (`config/`), services (`services/`), UI widgets/dialogs/controllers (`ui/`), and Studio tabs (`ui/tabs/`)
- `yumi_engine/` — Core engine modules (`core.py`, `theme.py`, `drives.py`, `imaging.py`, `jobs.py`, `testboot.py`, `winraw.py`, `wineject.py`, `errlog.py`)
- `yumi_lan_share.py` — Authenticated local network QEMU + noVNC launcher server
- `yumi_dragdrop.py` — Drag-and-drop integration helpers
- `iso_resolver.py` & `iso_sources.json` — Auto Download source resolution
- `distros.json` — Supported distribution catalog
- `fetch_ventoy.py` — Official Ventoy release fetcher & strict SHA-256 verifier
- `fetch_qemu.py` — PortableEMU (QEMU for Windows) installer with SHA-256 & zip-slip validation into `PortableEMU/`
- `scripts/release_audit.py` — Release sanity audit (version consistency, license/notice presence, schema validation, key symbol checks, and `SHA256SUMS.txt` generator; supplements `tests/` behavioral security/safety suites)
- `tests/` — Automated unit, safety, LAN Share HTTP(S)/WebSocket security, compatibility matrix, and headless Tk verification suite (mocked block devices, loopback servers, and disposable temp images; see `docs/compatibility_matrix.md` for manual hardware boot scope)
- `YUMI4Windows/` & `YUMI4Linux/` — Platform tools and YUMI Ventoy boot theme assets

## QEMU Testing Setup

- **Windows**: Run `python fetch_qemu.py` to install PortableEMU into `PortableEMU/qemu-windows/`, or place `PortableEMU/qemu-windows/` on your USB drive (YUMI also offers automatic download in the **Installed** tab). Both `.iso` (CD-ROM) and `.img`/`.vhd`/`.vhdx` (USB disk snapshot + BIOS/UEFI OVMF auto-detection) images are supported.
- **Linux**: Install system QEMU (`sudo apt install qemu-system-x86 qemu-kvm` or your distro's equivalent).

## Key Highlights in Studio Edition

- **Bootstrap 5 Studio Interface & Icons**: Polished Dark and Light themes with rounded capsule buttons, status badges, non-blocking background probes, themed confirmation dialogs, prominent destination drive cards, Pinorama-style Diagnostics, First-Run Setup Wizard, and Drive Dashboard telemetry.
- **Fast File Backup, Restore & Clone**: File-level `.zip` backup/restore with SHA-256 manifests and **Fast File Clone** (skipping empty disk space on Ventoy/YUMI, single-partition, GPT/MSR, and small-EFI removable USB drives, backed by Win32 `SET_DRIVE_LAYOUT_EX` and double-buffered I/O) alongside full raw sector `.img` operations.
- **Safety-First Disk Protection**: Physical device fingerprint matching, capacity validation, post-format partition layout checks, `YUMIDRV`/`UUIDRV`/`APPND` locks, `dry_run` previews, crash-persistent `JobPhase` state, and append-only audit trails.
- **Verified Toolchain & Auto-Update**: Fail-closed `fetch_ventoy.py` and `fetch_qemu.py` (with explicit UI confirmation when upstream PortableEMU lacks a published `.sha256`, zip-slip/member checks, and atomic installs), plus in-app GitHub Releases auto-update with `SHA256SUMS.txt` and binary header verification.
- **Authenticated LAN Share**: Token-protected HTTP(S)/TLS browser VNC console with localhost-bound `websockify` relay, per-session WebSocket tokens, rate limiting, IP restrictions, and pinned noVNC integrity checks.

## Automated CI/CD & Releases

GitHub Actions (`.github/workflows/ci.yml`) runs syntax compilation, `scripts/release_audit.py`, and cross-platform tests on **Ubuntu** (`xvfb-run`) and **Windows** (Python 3.9–3.12) on every push and pull request. Pushing a `v*` tag (such as `v1.1.21`) or dispatching the workflow with `publish_release=true` builds `yumi_py-<version>.exe` (Windows Nuitka) and `yumi_py-<version>` (Linux PyInstaller + Xft Tk), generates Python dependency SBOMs, merges and verifies `SHA256SUMS.txt`, and publishes the GitHub Release assets automatically.

## Credits, Attribution & Licensing (GNU GPLv2)

This repository is an independent modified distribution (**v1.1.21**) forked from official **YUMI Py v1.1.16** (`https://yumiusb.com/yumi_py/`). In accordance with **GNU General Public License v2** (`license.txt` and `YUMI-Copying.txt`):

- **Original Work Credit**: All core YUMI / YUMI exFAT / YUMI Py design and original code remain credited to the YUMI Project (`https://yumiusb.com/yumi_py/`).
- **Major Modifications in v1.1.17 – v1.1.21** (see `CHANGELOG.md` for full details): Bootstrap 5-inspired Studio UI (`Dashboard`, collapsible `WORKSPACE` sidebar, rounded capsule controls, custom Bootstrap Icons & Light/Dark themes), `yumi/` package modularization, **Fast File Backup/Restore/Clone**, LAN Share HTTP(S)/TLS + localhost-only WebSocket relay security & pinned noVNC SHA-256 verification, strict QEMU & Ventoy SHA-256/archive validation, formal job state machine & operation audit trail, pre-clean/pre-command physical drive identity reconfirmation across destructive operations, verified GitHub Releases auto-updater, automated CI/CD multi-OS builds, and an automated mocked/loopback/temp-image verification suite (`tests/`).
- **License**: Distributed under the **GNU General Public License v2** (`license.txt`, `YUMI-Copying.txt`). Third-party component licenses and attributions are preserved in `THIRD_PARTY_NOTICES.txt` and `websockify-COPYING.txt`.
