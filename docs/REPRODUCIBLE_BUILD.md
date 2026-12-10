# Reproducible Build & Release Verification Guide (YUMI Py v1.1.18)

## 1. Prerequisites
- Python 3.11 or 3.12 with Tkinter (`python -m tkinter` opens cleanly).
- Install pinned dependencies:
  ```bash
  pip install -r requirements-dev.txt
  ```
- Optional compiler toolchain for Windows Nuitka builds: MSVC Build Tools (14.3+) or MinGW64 (`build-onefile.bat` / `build-standalone.bat`).

## 2. Pre-Build Security & Test Verification
Run the audit and full non-destructive automated test suite before every build:
```bash
python -m compileall -q yumi yumi_engine tests yumi_gui.py yumi_lan_share.py fetch_qemu.py fetch_ventoy.py iso_resolver.py scripts
python scripts/release_audit.py
python -m pytest -v
# or without pytest:
python -m unittest discover -s tests -v
```

## 3. Verifying Third-Party Toolchains (Ventoy & QEMU)
- **Ventoy**: `fetch_ventoy.py` verifies downloads against Ventoy's official `sha256.txt` and fails closed if missing or mismatched.
  - To pin a specific release: `set YUMI_VENTOY_VERSION=1.1.19` (Windows) / `export YUMI_VENTOY_VERSION=1.1.19` (Linux).
  - Controlled offline build (pre-verified archive in `YUMI4Windows\tools` or `YUMI4Linux`): set `YUMI_SKIP_VENTOY_FETCH=1`.
- **PortableEMU (QEMU)**: `fetch_qemu.py` enforces SHA-256 verification (`--sha256` or `YUMI_PORTABLEEMU_SHA256`), download size caps, ZIP entry/binary validation, and atomic rollback install.

## 4. Building Release Binaries (Outputs to `dist/`)
- **Windows (Nuitka one-file EXE)**:
  ```cmd
  build-onefile.bat
  ```
  Outputs `dist\yumi_py-1.1.18.exe` with `yumi`, `yumi_engine`, `fetch_qemu`, and required assets bundled.
- **Windows (Nuitka standalone folder)**:
  ```cmd
  scripts\build\build-standalone.bat
  ```
  Outputs `dist\yumi_gui.dist\yumi_py-1.1.18.exe`.
- **Windows (PyInstaller one-file EXE)**:
  ```cmd
  scripts\build\build-pyinstaller.bat
  ```
- **Linux**:
  ```bash
  ./build-onefile.sh
  # or portable manylinux2014 Docker build:
  ./scripts/build/build-manylinux2014.sh
  ```

## 5. Checksum Manifest & Signing
Generate and verify `dist/SHA256SUMS.txt` for distribution releases:
```bash
python scripts/release_audit.py --write-checksums dist
python scripts/release_audit.py --verify-checksums dist
```
Before publishing, sign release executables (Authenticode on Windows / GPG detached signature for `SHA256SUMS.txt` on Linux) and run the hardware compatibility tests documented in `docs/compatibility_matrix.md`.

## 6. Automated GitHub Actions CI/CD (`.github/workflows/ci.yml`)
- **Automated Tests (`test`)**: Runs on every push (`main`/`master`/`v*`) and pull request across `ubuntu-latest` (under `xvfb-run`) and `windows-latest` on Python 3.11 & 3.12 (`compileall`, `scripts/release_audit.py`, and `pytest -v`).
- **Windows & Linux Builds (`build-windows`, `build-linux`)**: Automatically run after `test` succeeds on non-PR pushes (and manual `workflow_dispatch`), building `dist/yumi_py-<version>.exe` via `build-onefile.bat` (Nuitka) and `dist/yumi_py-<version>` via `build-onefile.sh` (PyInstaller + source-built Xft Tcl/Tk), generating verified SHA-256 manifests and uploading workflow artifacts.
- **Release Publishing (`release`)**: Automatically merges Windows + Linux `SHA256SUMS.txt`, verifies checksums (`sha256sum -c`), and creates/updates the GitHub Release assets on `v*` tag pushes or manual `workflow_dispatch` with `publish_release=true`.
