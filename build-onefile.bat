@echo off
setlocal enabledelayedexpansion
title YUMI GUI - Nuitka Windows Build Script

set "SCRIPT_DIR=%~dp0"
set "SOURCE=%SCRIPT_DIR%yumi_gui.py"

if not exist "%SOURCE%" (
    echo ERROR: yumi_gui.py not found in %SCRIPT_DIR%
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
:: !SCRIPT_DIR! (delayed expansion) so parens in the folder path can't break the block.
if not exist "!SCRIPT_DIR!yumi_engine\__init__.py" (
    echo ERROR: the yumi_engine folder is missing - it holds most of YUMI's code
    echo and must sit next to yumi_gui.py.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)

:: -- Verify Python 3.9+ --------------------------------------------------------
set "PY_CMD="
if defined YUMI_PY_CMD call :try_py "%YUMI_PY_CMD%"
if not defined PY_CMD call :try_py "py -3.9"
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
set "OUTPUT_PATH=%DIST_DIR%\!OUTPUT_EXE!"

:: -- Install/verify Nuitka and pinned runtime dependencies -------------------
echo Installing/verifying Nuitka and build dependencies...
%PY_CMD% -m pip install --quiet nuitka ordered-set >nul 2>nul
if exist "%SCRIPT_DIR%requirements.txt" (
    %PY_CMD% -m pip install --quiet -r "%SCRIPT_DIR%requirements.txt" >nul 2>nul
) else (
    %PY_CMD% -m pip install --quiet "Pillow>=10.0,<12.0" "certifi>=2024.0" "zstandard>=0.22,<1.0" >nul 2>nul
    %PY_CMD% -m pip install --quiet --no-deps "websockify>=0.11,<1.0" "segno>=1.6,<2.0" >nul 2>nul
)

:: -- Check tkinter -------------------------------------------------------------
%PY_CMD% -c "import tkinter" >nul 2>nul
if %errorlevel% neq 0 (
    echo ERROR: tkinter missing from this Python installation.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)

:: -- Assemble data file flags --------------------------------------------------
set "DATA_FLAGS="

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
for %%F in (THIRD_PARTY_NOTICES.txt websockify-COPYING.txt) do (
    if exist "%SCRIPT_DIR%%%F" (
        set DATA_FLAGS=!DATA_FLAGS! "--include-data-files=!SCRIPT_DIR!%%F=%%F"
    ) else echo WARNING: %%F not found - it will not be bundled.
)

if exist "%SCRIPT_DIR%yumi_icon.png" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-data-files=!SCRIPT_DIR!yumi_icon.png=yumi_icon.png"
) else echo WARNING: yumi_icon.png not found - the app window/header icon will fall back to the default Tk icon.

set DATA_FLAGS=!DATA_FLAGS! "--include-package=yumi_engine"
set DATA_FLAGS=!DATA_FLAGS! "--include-package=yumi"
set DATA_FLAGS=!DATA_FLAGS! "--include-module=fetch_qemu"
set DATA_FLAGS=!DATA_FLAGS! "--include-module=yumi_lan_share"
set DATA_FLAGS=!DATA_FLAGS! "--include-package=websockify"
set DATA_FLAGS=!DATA_FLAGS! "--include-package=segno"
set DATA_FLAGS=!DATA_FLAGS! "--include-module=zstandard"

for %%M in (Image ImageDraw ImageFilter ImageTk PngImagePlugin JpegImagePlugin BmpImagePlugin GifImagePlugin) do (
    set DATA_FLAGS=!DATA_FLAGS! "--include-module=PIL.%%M"
)

set DATA_FLAGS=!DATA_FLAGS! "--nofollow-import-to=numpy"
set DATA_FLAGS=!DATA_FLAGS! "--nofollow-import-to=cryptography"
set DATA_FLAGS=!DATA_FLAGS! "--nofollow-import-to=jwcrypto"
set DATA_FLAGS=!DATA_FLAGS! "--nofollow-import-to=redis"

if exist "%SCRIPT_DIR%YUMI4Windows" (
    set DATA_FLAGS=!DATA_FLAGS! "--include-raw-dir=!SCRIPT_DIR!YUMI4Windows=YUMI4Windows"
) else echo WARNING: YUMI4Windows folder not found - it will not be bundled.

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
echo Building dist\%OUTPUT_EXE% ...
cd /d "%SCRIPT_DIR%"
if not exist "%DIST_DIR%" mkdir "%DIST_DIR%"
if exist "%OUTPUT_PATH%" del "%OUTPUT_PATH%"

set "ICON_FLAG="
if exist "%SCRIPT_DIR%yumi.ico" set "ICON_FLAG=found"
if defined ICON_FLAG (
    set ICON_FLAG="--windows-icon-from-ico=!SCRIPT_DIR!yumi.ico"
    echo Using icon: !SCRIPT_DIR!yumi.ico
) else (
    echo WARNING: yumi.ico not found - exe will use the generic Windows icon.
)

call :detect_runtime_dlls
echo Runtime DLL policy: !RUNTIME_DLL_FLAG!

%PY_CMD% -m nuitka ^
    --onefile ^
    --lto=no ^
    --enable-plugin=tk-inter ^
    --windows-console-mode=disable ^
    --windows-uac-admin ^
    !RUNTIME_DLL_FLAG! ^
    --windows-product-name="YUMI" ^
    --windows-company-name="YUMI Project" ^
    --windows-product-version="!APP_VER!.0" ^
    --windows-file-version="!APP_VER!.0" ^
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
    echo Tip: if you ever suspect files are missing from the bundle again, rerun
    echo this script's nuitka command with --mode=standalone instead of --onefile,
    echo then compare the resulting yumi_gui.dist\YUMI4Windows folder file-for-file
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
exit /b 0

:detect_runtime_dlls
set "RUNTIME_DLL_FLAG=--include-windows-runtime-dlls=no"
if /i "%YUMI_INCLUDE_RUNTIME_DLLS%"=="no" exit /b 0
if /i "%YUMI_INCLUDE_RUNTIME_DLLS%"=="yes" (
    set "RUNTIME_DLL_FLAG=--include-windows-runtime-dlls=yes"
    exit /b 0
)
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" exit /b 0
for /f "usebackq delims=" %%P in (`"%VSWHERE%" -latest -property installationPath -products * -prerelease 2^>nul`) do (
    for /f "delims=" %%D in ('dir /b /s "%%~P\VC\Redist\MSVC\vcruntime140.dll" 2^>nul') do (
        set "RUNTIME_DLL_FLAG=--include-windows-runtime-dlls=yes"
    )
)
exit /b 0
