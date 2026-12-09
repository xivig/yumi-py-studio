@echo off
setlocal enabledelayedexpansion
title YUMI GUI - PyInstaller Windows Build Script

for %%I in ("%~dp0..\..") do set "SCRIPT_DIR=%%~fI\"
set "SOURCE=%SCRIPT_DIR%yumi_gui.py"

if not exist "%SOURCE%" (
    echo ERROR: yumi_gui.py not found in %SCRIPT_DIR%
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
if not exist "!SCRIPT_DIR!yumi_engine\__init__.py" (
    echo ERROR: the yumi_engine folder is missing - it holds most of YUMI's code.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)

set "PY_CMD="
if defined YUMI_PY_CMD call :try_py "%YUMI_PY_CMD%"
if not defined PY_CMD call :try_py "py -3.9"
if not defined PY_CMD call :try_py "py -3"
if not defined PY_CMD call :try_py "python"
if not defined PY_CMD (
    echo ERROR: Python 3.9 or newer not found.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
goto :after_try_py

:try_py
%~1 -c "import sys; raise SystemExit(0 if sys.version_info[0]*100+sys.version_info[1]>=309 else 1)" >nul 2>nul
if not errorlevel 1 set "PY_CMD=%~1"
exit /b 0

:after_try_py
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
set "OUTPUT_NAME=yumi_py-!APP_VER!"
set "DIST_DIR=%SCRIPT_DIR%dist"
echo Building dist\!OUTPUT_NAME!.exe with PyInstaller ...

%PY_CMD% -m pip install --quiet --upgrade pyinstaller certifi zstandard pillow >nul 2>nul
%PY_CMD% -m pip install --quiet --upgrade --no-deps websockify segno >nul 2>nul

%PY_CMD% "%SCRIPT_DIR%fetch_ventoy.py" --windows --root "%SCRIPT_DIR%."
if errorlevel 1 (
    echo ERROR: no usable Ventoy Windows zip.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)

cd /d "%SCRIPT_DIR%"
if not exist "%DIST_DIR%" mkdir "%DIST_DIR%"
if exist "%DIST_DIR%\!OUTPUT_NAME!.exe" del "%DIST_DIR%\!OUTPUT_NAME!.exe"
%PY_CMD% -m PyInstaller ^
    --onefile ^
    --windowed ^
    --uac-admin ^
    --icon=yumi.ico ^
    --name="!OUTPUT_NAME!" ^
    --distpath=dist ^
    --clean ^
    --noconfirm ^
    --exclude-module=numpy ^
    --exclude-module=cryptography ^
    --exclude-module=jwcrypto ^
    --exclude-module=redis ^
    --collect-data=certifi ^
    --collect-submodules=yumi_engine ^
    --collect-submodules=yumi ^
    --collect-submodules=websockify ^
    --collect-submodules=segno ^
    --hidden-import=fetch_qemu ^
    --hidden-import=yumi_lan_share ^
    --hidden-import=yumi_dragdrop ^
    --hidden-import=iso_resolver ^
    --hidden-import=zstandard ^
    --hidden-import=PIL._tkinter_finder ^
    --hidden-import=PIL.Image ^
    --hidden-import=PIL.ImageDraw ^
    --hidden-import=PIL.ImageFilter ^
    --hidden-import=PIL.ImageTk ^
    --add-data="distros.json;." ^
    --add-data="iso_sources.json;." ^
    --add-data="YUMI-Copying.txt;." ^
    --add-data="THIRD_PARTY_NOTICES.txt;." ^
    --add-data="websockify-COPYING.txt;." ^
    --add-data="yumi_icon.png;." ^
    --add-data="yumi.ico;." ^
    --add-data="YUMI4Windows;YUMI4Windows" ^
    --add-data="YUMI4Linux\YUMIFILES;YUMI4Linux\YUMIFILES" ^
    yumi_gui.py

if exist "dist\!OUTPUT_NAME!.exe" (
    rmdir /s /q build >nul 2>nul
    del "!OUTPUT_NAME!.spec" >nul 2>nul
    echo Done: %CD%\dist\!OUTPUT_NAME!.exe
) else (
    echo ERROR: Build failed.
    if not defined YUMI_NO_PAUSE pause
    exit /b 1
)
if not defined YUMI_NO_PAUSE pause
endlocal
