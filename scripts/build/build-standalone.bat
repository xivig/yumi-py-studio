@echo off
setlocal enabledelayedexpansion
title YUMI GUI - Nuitka Windows Build Script

for %%I in ("%~dp0..\..") do set "SCRIPT_DIR=%%~fI\"
set "SOURCE=%SCRIPT_DIR%yumi_gui.py"

if not exist "%SOURCE%" (
    echo ERROR: yumi_gui.py not found in %SCRIPT_DIR%
    pause
    exit /b 1
)
:: !SCRIPT_DIR! (delayed expansion) so parens in the folder path can't break the block.
if not exist "!SCRIPT_DIR!yumi_engine\__init__.py" (
    echo ERROR: the yumi_engine folder is missing - it holds most of YUMI's code
    echo and must sit next to yumi_gui.py.
    pause
    exit /b 1
)

:: -- Verify Python 3.9+ --------------------------------------------------------
set "PY_CMD="
call :try_py "py -3.9"
if not defined PY_CMD call :try_py "py -3"
if not defined PY_CMD call :try_py "python"
if not defined PY_CMD (
    echo ERROR: Python 3.9 or newer not found. Install it and try again.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
goto :after_try_py

:try_py
%~1 -c "import sys; raise SystemExit(0 if sys.version_info[0]*100+sys.version_info[1]>=309 else 1)" >nul 2>nul
if not errorlevel 1 set "PY_CMD=%~1"
exit /b 0

:after_try_py
for /f "delims=" %%V in ('%PY_CMD% -c "import sys; print(sys.version.split()[0])"') do echo Using Python %%V (%PY_CMD%^)

:: -- Read APP_VERSION out of yumi_gui.py (single source of truth) -------------
:: so the exe's filename can never drift out of sync with the version the
:: running app reports in its title bar / About panel.
:: (Written out to a small temp .py file rather than a `py -c "..."` one-liner
:: because cmd.exe's own quote-counting parser -- which knows nothing about
:: Python string syntax -- gets confused by the nested quotes a one-liner
:: like that needs.)
set "VERPY=%TEMP%\_yumi_ver_%RANDOM%.py"
(
echo import sys
echo lines = [l for l in open(sys.argv[1], encoding='utf-8'^) if l.strip(^).startswith('APP_VERSION'^)]
echo ver = lines[0].split(chr(34^)^)[1] if lines else ''
echo print(ver^)
) > "%VERPY%"
set "APP_VER="
for /f "usebackq delims=" %%V in (`%PY_CMD% "%VERPY%" "%SOURCE%"`) do set "APP_VER=%%V"
del "%VERPY%" >nul 2>nul
if "!APP_VER!"=="" (
    echo ERROR: could not read APP_VERSION from %SOURCE%
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
echo Detected APP_VERSION: !APP_VER!
set "DIST_DIR=%SCRIPT_DIR%dist"
set "OUTPUT_EXE=yumi_py-!APP_VER!.exe"
set "STANDALONE_DIR=%DIST_DIR%\yumi_gui.dist"
set "OUTPUT_PATH=%STANDALONE_DIR%\!OUTPUT_EXE!"

:: -- Install/upgrade Nuitka silently ------------------------------------------
:: certifi is installed here (pip install) for the same reason it's in the
:: Linux builder scripts: _https_context() in yumi_gui.py prefers certifi's
:: CA bundle over the OS trust store. Without it, "Check for Updates" falls
:: back to Windows' own trust store, which on an unpatched/locked-down
:: Windows 10 box can be missing current roots and fail TLS verification
:: with a misleading generic "no internet connection" error rather than a
:: clear TLS failure. certifi sidesteps that dependency on the local
:: machine's cert store entirely.
:: NOTE: no --include-package-data=certifi flag needed below - Nuitka detects
:: the certifi.where() call in yumi_gui.py and bundles cacert.pem on its own.
:: Adding the flag too just bundles the same file twice, which Nuitka ignores
:: but warns about ("Duplicate data file 'certifi\cacert.pem' ... ignored").
%PY_CMD% -m pip install --quiet --upgrade nuitka ordered-set zstandard certifi >nul 2>nul

:: -- Check tkinter -------------------------------------------------------------
%PY_CMD% -c "import tkinter" >nul 2>nul
if %errorlevel% neq 0 (
    echo ERROR: tkinter missing from this Python installation.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)

:: -- Assemble data file flags --------------------------------------------------
:: All existence checks use single-line if (no parenthetical block) so that
:: parens in %SCRIPT_DIR% (e.g. "Downloads\yumi-py (1)\") never prematurely
:: close a block. Inside multi-line blocks, !SCRIPT_DIR! (delayed expansion)
:: is used for the same reason - it fires after block parsing.
set "DATA_FLAGS="
:: yumi_engine\ (the non-UI code, split out of yumi_gui.py so its modules
:: compile in parallel) is followed from yumi_gui.py's imports anyway; it's
:: named here too so nothing in it can be missed.
set DATA_FLAGS=!DATA_FLAGS! "--include-package=yumi_engine"
set DATA_FLAGS=!DATA_FLAGS! "--include-package=yumi"
set DATA_FLAGS=!DATA_FLAGS! "--include-module=fetch_qemu"

if exist "%SCRIPT_DIR%distros.json" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-data-files=!SCRIPT_DIR!distros.json=distros.json"
) else echo WARNING: distros.json not found - it will not be bundled.

if exist "%SCRIPT_DIR%iso_sources.json" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-data-files=!SCRIPT_DIR!iso_sources.json=iso_sources.json"
) else echo WARNING: iso_sources.json not found - Auto Download will have no automatic sources in this build.

if not exist "%SCRIPT_DIR%iso_resolver.py" echo WARNING: iso_resolver.py not found - Auto Download will have no automatic sources in this build ^(yumi_gui.py catches this import failing, so the build itself still succeeds^).

if exist "%SCRIPT_DIR%YUMI-Copying.txt" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-data-files=!SCRIPT_DIR!YUMI-Copying.txt=YUMI-Copying.txt"
) else echo WARNING: YUMI-Copying.txt not found - it will not be bundled.

if exist "%SCRIPT_DIR%yumi_icon.png" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-data-files=!SCRIPT_DIR!yumi_icon.png=yumi_icon.png"
) else echo WARNING: yumi_icon.png not found - the app window/header icon will fall back to the default Tk icon.

:: NOTE: PortableEMU/ (the bundled QEMU test-boot feature) is deliberately
:: NOT included in DATA_FLAGS here. _find_qemu_binary() in yumi_gui.py
:: already checks for a PortableEMU folder sitting next to the built exe
:: itself on disk, so it can be dropped in post-build without a rebuild -
:: embedding it via --include-raw-dir would add 130MB+ to this onefile exe
:: for a feature most users won't need. See _find_qemu_binary()'s docstring.

:: NOTE: --include-data-dir silently drops .exe/.dll/.py files from a directory tree
:: (Nuitka treats them as "data", not data, and ignores them with no warning).
:: YUMI4Windows\tools contains mke2fs.exe / wimlib-imagex.exe, and Ventoy zips may
:: contain binaries too, so we use --include-raw-dir instead, which copies the
:: folder byte-for-byte with no filtering at all.
if exist "%SCRIPT_DIR%YUMI4Windows" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-raw-dir=!SCRIPT_DIR!YUMI4Windows=YUMI4Windows"
) else echo WARNING: YUMI4Windows folder not found - it will not be bundled.

:: yumi_gui.py only touches YUMI4Linux\YUMIFILES on Windows (the YUMI boot-menu
:: theme assets it copies onto the drive). The rest of YUMI4Linux (Ventoy2Disk.sh,
:: the ventoy-<ver> Linux/aarch64/mips64el binaries, boot images) is Linux-only
:: and not used at runtime on Windows at all, so only YUMIFILES is bundled here
:: to keep the Windows binary footprint down.
if exist "%SCRIPT_DIR%YUMI4Linux\YUMIFILES" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-raw-dir=!SCRIPT_DIR!YUMI4Linux\YUMIFILES=YUMI4Linux\YUMIFILES"
) else echo WARNING: YUMI4Linux\YUMIFILES folder not found - the YUMI boot-menu theme will not be bundled, so prepared drives will keep the stock Ventoy theme.

if exist "%SCRIPT_DIR%yumi.ico" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-data-files=!SCRIPT_DIR!yumi.ico=yumi.ico"
)

if not exist "%SCRIPT_DIR%YUMI4Windows\tools\mke2fs.exe" echo WARNING: YUMI4Windows\tools\mke2fs.exe not found - persistence files will not be ext4-formatted.
if not exist "%SCRIPT_DIR%YUMI4Windows\tools\wimlib\wimlib-imagex.exe" echo WARNING: YUMI4Windows\tools\wimlib\wimlib-imagex.exe not found - VHD installs will use system DISM only.
if not exist "%SCRIPT_DIR%YUMI4Windows\AutoUnattend.xml" echo WARNING: YUMI4Windows\AutoUnattend.xml not found - VHD installs will skip unattended setup.

:: -- Fetch the latest official Ventoy for Windows ------------------------------
:: fetch_ventoy.py downloads Ventoy's own ventoy-<ver>-windows.zip into
:: YUMI4Windows\tools (SHA-256 checked, older zips removed). yumi_gui.py globs
:: that file at runtime, so no version string lives anywhere in this script.
:: Offline? An existing zip is reused with a warning. Set YUMI_VENTOY_VERSION
:: to pin a version, or YUMI_SKIP_VENTOY_FETCH=1 to skip the download.
if not exist "%SCRIPT_DIR%fetch_ventoy.py" (
    echo ERROR: fetch_ventoy.py not found in %SCRIPT_DIR%
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
%PY_CMD% "%SCRIPT_DIR%fetch_ventoy.py" --windows --root "%SCRIPT_DIR%."
if errorlevel 1 (
    echo ERROR: no usable Ventoy Windows zip - see messages above.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)

:: -- Build ---------------------------------------------------------------------
echo Building dist\yumi_gui.dist\%OUTPUT_EXE% ...
cd /d "%SCRIPT_DIR%"
if not exist "%DIST_DIR%" mkdir "%DIST_DIR%"
if exist "%STANDALONE_DIR%" rmdir /s /q "%STANDALONE_DIR%"

:: Use a single-line if for the existence test so that (1) or other parens in
:: %SCRIPT_DIR% cannot prematurely terminate a parenthetical block at parse time.
:: Inside the second if block, !SCRIPT_DIR! (delayed expansion) is used for the
:: same reason - delayed expansion fires after block parsing, so parens inside
:: the path are never seen as block delimiters.
set "ICON_FLAG="
if exist "%SCRIPT_DIR%yumi.ico" set "ICON_FLAG=found"
if defined ICON_FLAG (
    set ICON_FLAG="--windows-icon-from-ico=!SCRIPT_DIR!yumi.ico"
    echo Using icon: !SCRIPT_DIR!yumi.ico
) else (
    echo WARNING: yumi.ico not found - exe will use the generic Windows icon.
)

:: --lto=no: link-time optimization of a module the size of yumi_gui.py
:: takes a long time for no difference you'd notice in a GUI app.
%PY_CMD% -m nuitka ^
    --standalone ^
    --lto=no ^
    --enable-plugin=tk-inter ^
    --windows-console-mode=disable ^
    --windows-uac-admin ^
    --include-windows-runtime-dlls=no ^
    --windows-product-name="YUMI" ^
    --windows-company-name="YUMI Project" ^
    --windows-product-version="1.0.0.0" ^
    --windows-file-version="1.0.0.0" ^
    --windows-file-description="YUMI Multiboot USB Creator" ^
    !ICON_FLAG! ^
    --output-dir="%DIST_DIR%" ^
    --output-filename="%OUTPUT_EXE%" ^
    --assume-yes-for-downloads ^
    --show-progress ^
    --remove-output ^
    !DATA_FLAGS! ^
    "%SOURCE%"

if exist "%OUTPUT_PATH%" (
    echo.
    echo Done: %OUTPUT_PATH%
    echo Run as Administrator or it will prompt for UAC elevation automatically.
    echo.
    echo Tip: if you ever suspect files are missing from the bundle again,
    echo compare the resulting dist\yumi_gui.dist\YUMI4Windows folder file-for-file
    echo against the source YUMI4Windows folder ^(e.g. with a recursive dir /s /b
    echo or a diff tool^) before switching back to --onefile.
) else (
    echo.
    echo ERROR: Build failed - %OUTPUT_EXE% was not created.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
if not defined YUMI_NO_PAUSE pause
endlocal
