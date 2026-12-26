#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# YUMI GUI — Linux Universal Standalone Binary Script
# Builds a fully self-contained Python 3.11 + Tcl/Tk 8.6.14, COMPILED FROM
# SOURCE TOGETHER by this script, with Xft/FreeType anti-aliased font support
# enabled in Tk. Neither this host's system Python nor its system Tk are
# used at all — this sidesteps two separate problems:
#
#   1. Using the HOST'S SYSTEM Python + Tk (for Xft) has a hard runtime
#      dependency on libBLT on at least one build host - the binary worked
#      under sudo but failed for a normal user with "ImportError:
#      libBLT.2.5.so.8.6: cannot open shared object file", and extensive
#      remote debugging never isolated the exact mechanism.
#   2. uv's MANAGED/PORTABLE Python sidesteps libBLT entirely (confirmed
#      working both with and without sudo), but its bundled Tcl/Tk has no
#      Xft support at all - fonts render as jagged old X11 bitmap fonts.
#
# This script builds Tcl/Tk 8.6.14 from source with Xft enabled, THEN
# compiles Python 3.11.9 from source directly against that specific build,
# so there's no ABI guessing between a separately-built Tk and whatever
# Tcl/Tk version a managed Python happens to bundle.
#
# Runtime dependency chain (verified via ldd on the built _tkinter.so):
# libtcl8.6.so, libtk8.6.so (ours, bundled explicitly) -> libXft,
# libfontconfig, libfreetype, libXrender, libexpat, libpng16, libbz2,
# libbrotlidec/libbrotlicommon (font-rendering stack - bundled explicitly,
# since these vary enough across distros that depending on the target
# machine's own copies isn't safe) -> libX11, libXext, libxcb, libXau,
# libXdmcp, libXss (core X11 display-server libs - deliberately LEFT to the
# system, same as PyInstaller's own default treatment of GLX/Wayland/Nvidia
# libs: virtually guaranteed present on any machine that can run an X11 GUI
# app at all, and a bundled copy mismatched with the target's own X server
# can break worse than relying on the system's).
#
# COST: this compiles Python AND Tcl/Tk from source, which takes several
# minutes the first time. Results are cached in .pybuild/ across runs -
# delete that directory to force a clean rebuild (e.g. after bumping the
# pinned versions below).
#
# Requirements: build-essential and X11/Xft/fontconfig/freetype dev headers
# (the script will apt-install what's missing — needs sudo the first time).
# Usage: bash build-onefile.sh
# ─────────────────────────────────────────────────────────────────────────────
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE}")" && pwd)"

if [ ! -f "$SCRIPT_DIR/yumi_gui.py" ]; then
    echo "ERROR: yumi_gui.py not found in $SCRIPT_DIR"
    exit 1
fi
if [ ! -f "$SCRIPT_DIR/yumi_engine/__init__.py" ]; then
    echo "ERROR: the yumi_engine folder is missing from $SCRIPT_DIR - it holds most of"
    echo "YUMI's code and must sit next to yumi_gui.py."
    exit 1
fi

if [ ! -f "$SCRIPT_DIR/yumi_lan_share.py" ]; then
    echo "ERROR: yumi_lan_share.py not found in $SCRIPT_DIR - required by"
    echo "the --hidden-import=yumi_lan_share flag below (LAN Share feature)."
    exit 1
fi

# Pull the single source of truth for the version string straight out of
# yumi_gui.py (APP_VERSION = "x.y.z") so the binary's filename can never
# drift out of sync with the version the running app reports.
APP_VER=$(sed -n 's/^APP_VERSION[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$SCRIPT_DIR/yumi_gui.py" | head -n1)
if [ -z "$APP_VER" ]; then
    echo "ERROR: could not read APP_VERSION from $SCRIPT_DIR/yumi_gui.py"
    exit 1
fi
echo "Detected APP_VERSION: $APP_VER"
OUTPUT="$SCRIPT_DIR/dist/yumi_py-${APP_VER}"

# See the matching comment in build-manylinux2014-inner.sh - this import
# is wrapped in try/except in yumi_gui.py so a missing file here won't
# fail the build, it'll just silently ship a binary with no Auto
# Download sources.
if [ ! -f "$SCRIPT_DIR/iso_resolver.py" ]; then
    echo "WARNING: iso_resolver.py not found in $SCRIPT_DIR - Auto Download will have no automatic sources in this build."
fi

# Clean up any old broken virtual environments or temporary staging structures.
# .pybuild/ is intentionally NOT wiped here - it holds the cached custom
# Python+Tcl/Tk build (see Step 2's cache-hit check below); delete it manually to
# force a clean rebuild. build/ and dist/ keep anything from build-manylinux2014.sh
# (the *-legacy files): only this script's own yumi_py-<version> output is cleared.
rm -rf "$SCRIPT_DIR/.venv" "$SCRIPT_DIR/.build_staging"
for _d in "$SCRIPT_DIR/build" "$SCRIPT_DIR/dist"; do
    [ -d "$_d" ] && find "$_d" -maxdepth 1 -name 'yumi_py*' ! -name '*-legacy*' -exec rm -rf {} + 2>/dev/null
done
rm -f "$SCRIPT_DIR"/yumi_py*.spec

echo "Step 1: Instantly fetching official 'uv' binary using host tools..."
if ! command -v uv &>/dev/null; then
    echo "  Installing uv..."
    if command -v curl &>/dev/null; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    else
        python3 -m pip install --quiet --user uv || sudo apt install -y uv || snap install uv --classic
    fi
fi

export PATH="$HOME/.local/bin:$PATH"
echo "  uv version: $(uv --version)"

echo "Step 2: Building Tcl/Tk 8.6.14 with Xft, then Python 3.11.9 against it..."
TCLTK_VER="8.6.14"
PY_SRC_VERSION="3.11.9"
BUILD_DIR="$SCRIPT_DIR/.pybuild"
PREFIX="$BUILD_DIR/opt"
CUSTOM_PY="$PREFIX/py/bin/python3.11"

# Cache hit: skip the whole source-build if a previous run already produced
# a working interpreter with Xft-enabled Tk. Delete .pybuild/ to force a
# clean rebuild (e.g. after bumping TCLTK_VER/PY_SRC_VERSION above).
NEED_BUILD=1
if [ -x "$CUSTOM_PY" ]; then
    if LD_LIBRARY_PATH="$PREFIX/lib:$PREFIX/py/lib:$LD_LIBRARY_PATH" "$CUSTOM_PY" -c "
import tkinter, subprocess
tkinter.Tcl()
so = __import__('_tkinter').__file__
out = subprocess.run(['ldd', so], capture_output=True, text=True).stdout
assert 'libXft.so' in out, 'cached build has no Xft linkage'
# Tcl bakes the directory it was configured with into libtcl. A toolchain built
# somewhere else (e.g. inside the manylinux container, where this folder is /io)
# still passes tkinter.Tcl() from the build tree - Tcl finds its library relative
# to the executable - but fails as soon as it runs from the venv (Step 3b).
baked = tkinter.Tcl().eval('::tcl::pkgconfig get libdir,runtime')
assert baked == '$PREFIX/lib', 'cached Tcl was configured for ' + baked
" &>/dev/null; then
        echo "  Cache hit: $CUSTOM_PY already built with a working Xft-enabled Tk - skipping rebuild."
        NEED_BUILD=0
    else
        echo "  Cached build in .pybuild/ exists but failed verification (broken, or built for a"
        echo "  different path, e.g. by an older build-manylinux2014.sh) - rebuilding from scratch."
        # Start clean: the Tcl/Tk steps below only check that the .so files exist, so
        # leftovers from the bad build would otherwise be kept and reused.
        rm -rf "$PREFIX" "$SCRIPT_DIR/.venv"
    fi
fi

if [ "$NEED_BUILD" -eq 1 ]; then
    echo "  Installing build dependencies (needs sudo)..."
    sudo apt update -qq
    sudo apt install -y build-essential wget \
        libssl-dev zlib1g-dev libbz2-dev libreadline-dev libsqlite3-dev \
        libffi-dev liblzma-dev libncurses5-dev libgdbm-dev uuid-dev \
        libx11-dev libxext-dev libxss-dev libxft-dev libfontconfig1-dev libfreetype6-dev

    mkdir -p "$BUILD_DIR" "$PREFIX"
    cd "$BUILD_DIR"

    echo "  Fetching Tcl/Tk $TCLTK_VER source..."
    [ -f "tcl.tar.gz" ] || wget -q "https://github.com/tcltk/tcl/archive/refs/tags/core-${TCLTK_VER//./-}.tar.gz" -O tcl.tar.gz
    [ -f "tk.tar.gz" ]  || wget -q "https://github.com/tcltk/tk/archive/refs/tags/core-${TCLTK_VER//./-}.tar.gz" -O tk.tar.gz
    rm -rf "tcl-core-${TCLTK_VER//./-}" "tk-core-${TCLTK_VER//./-}"
    tar xzf tcl.tar.gz
    tar xzf tk.tar.gz

    echo "  Building Tcl $TCLTK_VER..."
    TCL_LOG="$BUILD_DIR/tcl_build.log"
    (
        cd "tcl-core-${TCLTK_VER//./-}/unix"
        ./configure --prefix="$PREFIX" --enable-shared --enable-threads
        make -j"$(nproc)"
        make install
    ) >"$TCL_LOG" 2>&1
    if [ ! -f "$PREFIX/lib/libtcl8.6.so" ]; then
        echo "ERROR: Tcl build failed. Log: $TCL_LOG"
        tail -30 "$TCL_LOG"
        exit 1
    fi

    echo "  Building Tk $TCLTK_VER with Xft (checking it's actually enabled)..."
    TK_LOG="$BUILD_DIR/tk_build.log"
    (
        cd "tk-core-${TCLTK_VER//./-}/unix"
        ./configure --prefix="$PREFIX" --enable-shared --enable-threads --with-tcl="$PREFIX/lib"
        make -j"$(nproc)"
        make install
    ) >"$TK_LOG" 2>&1
    if [ ! -f "$PREFIX/lib/libtk8.6.so" ]; then
        echo "ERROR: Tk build failed. Log: $TK_LOG"
        tail -30 "$TK_LOG"
        exit 1
    fi
    if ! grep -q "checking whether to use xft... yes" "$TK_LOG"; then
        echo "ERROR: Tk's own configure did NOT enable Xft on this build host"
        echo "       (libxft-dev/libfontconfig1-dev/libfreetype6-dev may not have"
        echo "       been detected correctly). Relevant configure output:"
        grep -iE 'xft|checking for X' "$TK_LOG"
        exit 1
    fi
    echo "  Confirmed: Tk configured with Xft support."

    echo "  Fetching CPython $PY_SRC_VERSION source..."
    [ -f "python.tar.gz" ] || wget -q "https://github.com/python/cpython/archive/refs/tags/v${PY_SRC_VERSION}.tar.gz" -O python.tar.gz
    rm -rf "cpython-${PY_SRC_VERSION}"
    tar xzf python.tar.gz

    echo "  Building Python $PY_SRC_VERSION against our custom Tcl/Tk..."
    PY_LOG="$BUILD_DIR/py_build.log"
    (
        cd "cpython-${PY_SRC_VERSION}"
        TCLTK_CFLAGS="-I$PREFIX/include" TCLTK_LIBS="-L$PREFIX/lib -ltcl8.6 -ltk8.6" \
            ./configure --prefix="$PREFIX/py" --enable-shared --with-ensurepip=install
        make -j"$(nproc)"
        make install
    ) >"$PY_LOG" 2>&1
    if [ ! -x "$CUSTOM_PY" ]; then
        echo "ERROR: Python build failed. Log: $PY_LOG"
        tail -30 "$PY_LOG"
        exit 1
    fi
    if ! LD_LIBRARY_PATH="$PREFIX/lib:$PREFIX/py/lib" "$CUSTOM_PY" -c "import tkinter; tkinter.Tcl()" &>/dev/null; then
        echo "ERROR: Python built, but 'import tkinter; tkinter.Tcl()' fails against it."
        echo "       Check $PY_LOG for the _tkinter build step."
        exit 1
    fi
    cd "$SCRIPT_DIR"
    echo "  Build complete: $CUSTOM_PY"
fi

echo "Step 3: Provisioning venv from our custom-built Python (not system, not managed)..."
# LD_LIBRARY_PATH must be exported BEFORE uv venv runs: uv has to execute
# CUSTOM_PY itself to inspect/validate it, and that binary is linked against
# our custom-built libpython3.11.so.1.0 (not a system copy), so without this
# in place first uv's own invocation fails with "cannot open shared object
# file" before the venv is ever created.
export LD_LIBRARY_PATH="$PREFIX/lib:$PREFIX/py/lib:$LD_LIBRARY_PATH"
# Inside the venv the interpreter is .venv/bin/python3, so Tcl/Tk can no longer find
# their script libraries relative to the executable ("Can't find a usable init.tcl").
# Point them at the real ones explicitly.
export TCL_LIBRARY="$PREFIX/lib/tcl8.6"
export TK_LIBRARY="$PREFIX/lib/tk8.6"
export PYINSTALLER_PYTHON_LIBRARY="$(find "$PREFIX/py/lib" -name "libpython3.11.so*" | head -1)"

uv venv "$SCRIPT_DIR/.venv" --python "$CUSTOM_PY" --python-preference only-system
source "$SCRIPT_DIR/.venv/bin/activate"
echo "  Using: $(python3 --version) at $(command -v python3)"

echo "Step 3b: Confirming Tkinter (with Xft) is actually usable in this interpreter..."
python3 -c "
import tkinter, subprocess
tkinter.Tcl()
so = __import__('_tkinter').__file__
out = subprocess.run(['ldd', so], capture_output=True, text=True).stdout
assert 'libXft.so' in out, 'Xft not linked - something is wrong with the build'
print('  tkinter OK:', tkinter.TkVersion, '- Xft confirmed linked')
"

echo "Step 4: Upgrading toolchain dependencies inside the clean workspace..."
# Pinned to the same PyInstaller version already confirmed working (both
# with and without sudo) on this managed-Python path via
# build-manylinux2014-inner.sh, rather than introducing an unrelated
# variable at the same time as the Python-source switch.
#
# certifi is required here for the same reason it's in
# build-manylinux2014-inner.sh: yumi_gui.py's
# _https_context() prefers certifi's CA bundle over the OS trust store for
# "Check for Updates". Without it, that falls back to whatever trust store the
# end user's Linux distro happens to have, which can be stale on older/minimal
# systems and fail TLS verification with a misleading generic "no internet
# connection" error rather than a clear TLS failure.
# pillow powers the custom Ventoy boot-theme image picker (Settings ->
# Customize Ventoy Boot Menu). It's imported in a guarded try/except in
# yumi_gui.py so a build missing it still runs - the picker just disables
# itself - but ship it so the feature actually works in packaged builds.
uv pip install "setuptools<82.0.0" pyinstaller==5.13.2 "tkinterdnd2>=0.3.0" "certifi>=2024.0" "Pillow>=10.0,<12.0" "zstandard>=0.22,<1.0"
# --no-deps matters here: plain "pip/uv install websockify" also pulls in
# numpy, cryptography, redis, requests, cffi, etc. as declared dependencies,
# even though yumi_lan_share.py never uses any of them (numpy speeds up an
# optional code path inside websockify itself; the rest are only used by
# websockify auth/token plugins this app never touches). numpy alone is
# ~70MB unpacked - see the --exclude-module flags on the PyInstaller
# invocation below for the second half of this fix (belt-and-suspenders:
# numpy is imported inside a bare try/except in websockify's own
# websocket.py, and PyInstaller's static analysis can't know that import
# will fail at runtime, so it may bundle numpy anyway even with --no-deps
# here keeping it out of the venv).
uv pip install --no-deps "websockify>=0.11,<1.0"
# segno: pure-Python QR code generator (BSD, no dependencies) for the LAN Share
# "Phone access" QR codes. --no-deps for the same reason as websockify above.
uv pip install --no-deps "segno>=1.6,<2.0"

# Pre-compute data flags as individual array elements for safe PyInstaller flag mapping
# NOTE: PortableEMU/qemu-linux (the bundled QEMU test-boot feature) is
# deliberately NOT bundled here, on purpose, for two reasons:
#   1) it's dynamically linked against ~35 shared libraries and needs
#      glibc 2.38+ - it's effectively a copy of one distro's own package,
#      not portable across distros the way the Windows build is.
#   2) PyInstaller --onefile re-extracts its bundle to a fresh temp dir on
#      EVERY launch (unlike Nuitka's cached onefile-tempdir-spec), so even
#      a trimmed copy would add real startup latency on every run.
# _find_qemu_binary() in yumi_gui.py looks up the system's installed QEMU
# via PATH instead - see _qemu_install_hint() for the per-distro install
# messaging shown when it's missing.

DATA_FLAGS=("--add-data=distros.json:.")
[ -f "$SCRIPT_DIR/iso_sources.json" ]  && DATA_FLAGS+=("--add-data=iso_sources.json:.")
[ -f "$SCRIPT_DIR/yumi_icon.png" ] && DATA_FLAGS+=("--add-data=yumi_icon.png:.")

# YUMI4Linux/ventoy-*/tool/ ships Ventoy2Disk (the host-side installer GUI,
# not anything related to what target arch a USB gets prepared for) built
# for x86_64, aarch64, i386, and mips64el separately. A PyInstaller onefile
# binary is itself architecture-specific - the frozen Python interpreter,
# Tcl/Tk, and bootloader only run on the arch they were built on - so an
# x86_64 build can never execute the aarch64/i386/mips64el copies anyway.
# Bundling all four was pure dead weight (~2.8MB of binaries that can never
# run) rather than something the app actually needed. Staging a filtered
# copy that keeps only the *host's own* arch means this same script stays
# correct if it's ever run on an actual aarch64/etc. build host later,
# rather than needing separate hardcoded logic per target.
HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
    x86_64)            VENTOY_ARCH="x86_64" ;;
    aarch64|arm64)      VENTOY_ARCH="aarch64" ;;
    i386|i486|i586|i686) VENTOY_ARCH="i386" ;;
    mips64el)            VENTOY_ARCH="mips64el" ;;
    *) echo "  WARNING: unrecognized host arch '$HOST_ARCH' - keeping all Ventoy tool arches bundled."
       VENTOY_ARCH="" ;;
esac

# Fetch the latest official Ventoy (ventoy-<ver>-linux.tar.gz into YUMI4Linux/) so
# nobody has to keep it current by hand. SHA-256 checked, older tarballs removed;
# offline with a tarball already present just warns and reuses it.
# YUMI_VENTOY_VERSION=x.y.zz pins a version; YUMI_SKIP_VENTOY_FETCH=1 skips the download.
python3 "$SCRIPT_DIR/fetch_ventoy.py" --linux --root "$SCRIPT_DIR" || { echo "ERROR: could not get Ventoy - see above."; exit 1; }

if [ -d "$SCRIPT_DIR/YUMI4Linux" ]; then
    # Always build from a staged copy: Ventoy's official ventoy-<ver>-linux.tar.gz is
    # kept in YUMI4Linux/ exactly as downloaded and unpacked HERE (never bundled
    # itself, never unpacked at runtime in the built app).
    STAGED_YUMI4LINUX="$SCRIPT_DIR/.build_staging/YUMI4Linux"
    rm -rf "$SCRIPT_DIR/.build_staging"
    mkdir -p "$SCRIPT_DIR/.build_staging"
    cp -r "$SCRIPT_DIR/YUMI4Linux" "$STAGED_YUMI4LINUX"
    for tb in "$STAGED_YUMI4LINUX"/ventoy-*-linux.tar.gz; do
        [ -f "$tb" ] || continue
        top=$(tar -tzf "$tb" | sed -e 's#^\./##' -e '/^$/d' | cut -d/ -f1 | sed -n '1p')   # entries are './ventoy-X/...'
        case "$top" in
            ventoy-*) ;;
            *) echo "ERROR: $tb doesn't look like an official Ventoy linux tarball (top folder '$top')"; exit 1 ;;
        esac
        if [ ! -d "$STAGED_YUMI4LINUX/$top" ]; then
            echo "  Unpacking $(basename "$tb") ..."
            tar -xzf "$tb" -C "$STAGED_YUMI4LINUX"
        fi
        rm -f "$tb"
        # Drop stale extracted ventoy-* folders (an older version left in the source
        # tree) so only the version matching the tarball is bundled.
        for stale in "$STAGED_YUMI4LINUX"/ventoy-*/; do
            [ -d "$stale" ] || continue
            [ "$(basename "$stale")" = "$top" ] || { echo "  Dropping stale $(basename "$stale")"; rm -rf "$stale"; }
        done
    done
    if [ -n "$VENTOY_ARCH" ]; then
        echo "Step 4b: Staging YUMI4Linux with only the '$VENTOY_ARCH' Ventoy tool arch (host: $HOST_ARCH)..."
        for arch_dir in "$STAGED_YUMI4LINUX"/ventoy-*/tool/*/; do
            [ -d "$arch_dir" ] || continue
            arch_name="$(basename "$arch_dir")"
            if [ "$arch_name" != "$VENTOY_ARCH" ]; then
                rm -rf "$arch_dir"
            fi
        done
        BEFORE_SIZE=$(du -sh "$SCRIPT_DIR/YUMI4Linux" 2>/dev/null | cut -f1)
        AFTER_SIZE=$(du -sh "$STAGED_YUMI4LINUX" 2>/dev/null | cut -f1)
        echo "  YUMI4Linux: $BEFORE_SIZE -> $AFTER_SIZE after arch filtering"

        # Ventoy ships three alternate desktop-GUI frontends for Ventoy2Disk
        # (.gtk2/.gtk3/.qt5) alongside the CLI path this app actually drives
        # (Ventoy2Disk.sh, called with explicit flags - confirmed by grep,
        # neither yumi_gui.py nor Ventoy2Disk.sh itself ever reference
        # .gtk2/.gtk3/.qt5 anywhere). PyInstaller's binary/data reclassification
        # step still detects these as real ELF executables (even though they're
        # only present via --add-data) and resolves THEIR dependency chains too
        # - which drags in a full, otherwise-unused GTK3 + Qt5 + ICU desktop
        # stack (~77MB raw: libgtk-3, libQt5Gui/Widgets/Core, libicudata, and
        # everything beneath them) purely because these three files are sitting
        # in the bundled tree, never because anything in this app calls them.
        # Removing them here is what actually keeps the binary's size sane;
        # arch filtering alone only removes ~2.8MB in comparison.
        # Version-agnostic on purpose: the ventoy-<version> folder is Ventoy's
        # own official linux.tar.gz, extracted as-is (whatever version that
        # is) - nothing in it is hand-edited, so nothing here may hardcode a
        # version. Also drops Ventoy's own GUI/web frontends, which the app
        # never runs (it only drives Ventoy2Disk.sh with explicit flags).
        REMOVED_GUI_SIZE=0
        for vdir in "$STAGED_YUMI4LINUX"/ventoy-*/; do
            [ -d "$vdir" ] || continue
            for gui_variant in gtk2 gtk3 qt5; do
                f="${vdir}tool/$VENTOY_ARCH/Ventoy2Disk.$gui_variant"
                if [ -f "$f" ]; then
                    REMOVED_GUI_SIZE=$((REMOVED_GUI_SIZE + $(stat -c%s "$f")))
                    rm -f "$f"
                fi
            done
            for extra in "${vdir}"WebUI "${vdir}"VentoyGUI.* "${vdir}"VentoyWeb.sh "${vdir}"VentoyPlugson.sh "${vdir}"VentoyVlnk.sh; do
                if [ -e "$extra" ]; then
                    REMOVED_GUI_SIZE=$((REMOVED_GUI_SIZE + $(du -sb "$extra" | cut -f1)))
                    rm -rf "$extra"
                fi
            done
        done
        if [ "$REMOVED_GUI_SIZE" -gt 0 ]; then
            echo "  Removed unused Ventoy2Disk .gtk2/.gtk3/.qt5 GUI frontends"\
                 "($((REMOVED_GUI_SIZE / 1024)) KB) - only Ventoy2Disk.sh (CLI) is ever invoked."
        fi

        DATA_FLAGS+=("--add-data=$STAGED_YUMI4LINUX:YUMI4Linux")
    else
        DATA_FLAGS+=("--add-data=$STAGED_YUMI4LINUX:YUMI4Linux")
    fi
fi

[ -f "$SCRIPT_DIR/YUMI-Copying.txt" ] && DATA_FLAGS+=("--add-data=YUMI-Copying.txt:.")
[ -f "$SCRIPT_DIR/THIRD_PARTY_NOTICES.txt" ] && DATA_FLAGS+=("--add-data=THIRD_PARTY_NOTICES.txt:.")
[ -f "$SCRIPT_DIR/websockify-COPYING.txt" ] && DATA_FLAGS+=("--add-data=websockify-COPYING.txt:.")

echo "Step 4c: Locating the Linux tkdnd shared library to bundle explicitly..."
# Dynamically locate the .so file regardless of its specific version string
TKDND_SO=$(python3 -c "
import tkinterdnd2, os, glob
base_dir = os.path.join(os.path.dirname(tkinterdnd2.__file__), 'tkdnd', 'linux-x64')
matches = glob.glob(os.path.join(base_dir, 'libtkdnd*.so'))
if matches:
    print(matches[0])
else:
    print('')
")

if [ -z "$TKDND_SO" ] || [ ! -f "$TKDND_SO" ]; then
    echo "ERROR: expected tkdnd .so not found in tkinterdnd2/tkdnd/linux-x64/"
    echo "       Check tkinterdnd2's actual install layout with: pip show -f tkinterdnd2"
    exit 1
fi
echo "  Found: $TKDND_SO"

echo "Step 5: Building via PyInstaller..."
# NOT using --collect-all=tkinter here: that sweeps the "tkinter" PACKAGE's
# own site-packages directory tree, which is irrelevant for a custom-prefix
# Tcl/Tk like ours (TCL_LIBRARY/TK_LIBRARY live under $PREFIX/lib/tcl8.6 and
# tk8.6, entirely separate from site-packages) - this is the same class of
# gap that caused the original libBLT bug. Instead we rely on PyInstaller's
# own built-in hook for _tkinter (hooks/hook-_tkinter.py, applied
# automatically, no flag needed), which queries the ACTUAL interpreter being
# frozen via tkinter.Tcl().eval('info library') to find the real TCL_LIBRARY/
# TK_LIBRARY paths and bundles those directories - correct for any Tcl/Tk
# layout, standard or custom, because it asks the interpreter directly
# instead of assuming a fixed location.
#
# UPX (optional, on top of --strip below): only compresses the SMALLER
# ancillary .so files this build packs (PIL/Pillow's imaging codecs, the
# tkdnd .so, websockify/certifi's pure-Python data, etc.) via
# --upx-exclude on everything else. Deliberately NOT applied to
# libpython3.11.so, libtcl8.6.so, or libtk8.6.so: UPX wraps a binary in a
# self-decompressing stub that has to unpack itself into memory before
# anything can run against it, and there's a known failure class where
# that trips W^X/RELRO-hardening on some kernels specifically for the
# interpreter's own shared library and libs loaded very early via dlopen -
# a segfault there means the app never starts at all on that one user's
# machine, which is a far worse outcome than shipping a few extra MB.
UPX_BIN="$(command -v upx || true)"
UPX_FLAGS=()
if [ -n "$UPX_BIN" ]; then
    echo "  Found upx ($($UPX_BIN --version 2>&1 | head -n1)) - enabling for ancillary libs only."
    UPX_EXCLUDE_ARGS=(
        "--upx-exclude=libpython3.11.so*"
        "--upx-exclude=libtcl8.6.so*"
        "--upx-exclude=libtk8.6.so*"
        "--upx-exclude=yumi_py-${APP_VER}"
    )
    UPX_FLAGS=("--upx-dir=$(dirname "$UPX_BIN")" "${UPX_EXCLUDE_ARGS[@]}")
else
    echo "  upx not found - skipping (install via 'sudo apt install upx-ucl' for smaller ancillary-lib size; --strip below still applies regardless)."
fi

# --exclude-module=pkg_resources: nothing in the app uses it, but when it's
# bundled PyInstaller's startup hook imports it, and setuptools 80+ then prints
# a deprecation warning every time the app starts.
python3 -m PyInstaller \
    --exclude-module=pkg_resources \
    --onefile \
    --strip \
    "${UPX_FLAGS[@]}" \
    --name="yumi_py-${APP_VER}" \
    --hidden-import=tkinter \
    --hidden-import=tkinter.ttk \
    --hidden-import=tkinter.filedialog \
    --hidden-import=tkinter.messagebox \
    --hidden-import=tkinter.simpledialog \
    --hidden-import=ipaddress \
    --collect-submodules=tkinterdnd2 \
    --collect-data=certifi \
    --hidden-import=fetch_qemu \
    --hidden-import=yumi_lan_share \
    --collect-submodules=yumi_engine \
    --collect-submodules=yumi \
    --collect-submodules=websockify \
    --collect-submodules=segno \
    --hidden-import=PIL \
    --hidden-import=PIL.Image \
    --hidden-import=PIL.ImageTk \
    --hidden-import=PIL._tkinter_finder \
    --exclude-module=numpy \
    --exclude-module=cryptography \
    --exclude-module=jwcrypto \
    --exclude-module=redis \
    --exclude-module=requests \
    --exclude-module=cffi \
    --add-binary="${TKDND_SO}:tkinterdnd2/tkdnd/linux-x64" \
    "${DATA_FLAGS[@]}" \
    --specpath "$SCRIPT_DIR" \
    --noconfirm \
    --clean \
    yumi_gui.py

echo "Step 5b/5c: Verifying the bundle against PyInstaller's real manifest..."
# Same verification this script has carried since the libBLT investigation -
# still worth keeping even though the managed-Python path isn't expected to
# hit that specific class of bug, since it catches ANY unresolved runtime
# dependency, not just BLT specifically.
TOC_FILE="$SCRIPT_DIR/build/yumi_py-${APP_VER}/PKG-00.toc"
if [ -f "$TOC_FILE" ]; then
    python3 - "$TOC_FILE" << 'PYEOF'
import ast, os, subprocess, sys

toc_path = sys.argv[1]
with open(toc_path) as f:
    entries = ast.literal_eval(f.read())[2]

# Every BINARY/EXTENSION PyInstaller decided to pack: dest basename -> real
# source path (source path still exists on this build host right now).
packed = {}
for dest_name, src_path, kind in entries:
    if kind in ('BINARY', 'EXTENSION') and src_path:
        packed[os.path.basename(dest_name)] = src_path

# Libraries PyInstaller deliberately never bundles on Linux, by its own
# documented design (see PyInstaller/depend/dylib.py _unix_excludes) - not
# an oversight, an intentional choice: base glibc/loader libs are assumed
# present on every Linux box, and libxcb/GLX/EGL/Wayland/NVIDIA-driver libs
# are tied tightly enough to the target machine's own display server and
# GPU driver that bundling a mismatched copy can break things worse than
# relying on the system's own copy. Anything in this set is expected to
# show up as "unresolved" and is not a real gap.
#
# The core-X11-display-server group below (libX11/libXext/libXss/libxcb/
# libXau/libXdmcp/libbsd/libmd) is added here for the same reason, specific
# to this Xft-enabled Tk build: these are what libtk8.6.so itself links
# against for actually talking to the X server (see the header comment's
# verified ldd output). They're deliberately NOT bundled and NOT flagged as
# missing - virtually guaranteed present on any machine that can run an X11
# GUI app at all (if it can't, no GUI app runs there regardless of what this
# binary ships), and a bundled copy mismatched with the target's own X
# server is exactly the kind of thing that breaks worse than relying on the
# system's. The Xft/fontconfig/freetype font-rendering stack is NOT in this
# list on purpose - those DO get bundled explicitly (varies enough across
# distros that depending on the target's own copies isn't safe), so a gap
# there should still fail this check.
BASE_SYSTEM_ALLOWLIST_PATTERNS = [
    r'linux-vdso\.so(\..*)?', r'ld-linux(-x86-64)?\.so(\..*)?',
    r'libc\.so(\..*)?', r'libdl\.so(\..*)?', r'libm\.so(\..*)?',
    r'libpthread\.so(\..*)?', r'librt\.so(\..*)?', r'libthread_db\.so(\..*)?',
    r'libBrokenLocale\.so(\..*)?', r'libanl\.so(\..*)?', r'libcidn\.so(\..*)?',
    r'libcrypt\.so(\..*)?', r'libnsl\.so(\..*)?', r'libnss_.*\.so(\..*)?',
    r'libresolv\.so(\..*)?', r'libutil\.so(\..*)?',
    r'libE?(Open)?GLX?(ESv1_CM|ESv2)?(dispatch)?\.so(\..*)?',
    r'libdrm\.so(\..*)?', r'nvidia_drv\.so', r'libglxserver_nvidia\.so(\..*)?',
    r'libnvidia-egl-(gbm|wayland)\.so(\..*)?',
    r'libnvidia-(cfg|compiler|e?glcore|glsi|glvkspirv|rtcore|allocator|tls|ml)\.so(\..*)?',
    r'lib(EGL|GLX)_nvidia\.so(\..*)?', r'libcuda\.so(\..*)?',
    r'libcudadebugger\.so(\..*)?', r'libxcb\.so(\..*)?', r'libxcb-dri.*\.so(\..*)?',
    r'libwayland.*\.so(\..*)?',
    r'libX11\.so(\..*)?', r'libXext\.so(\..*)?', r'libXss\.so(\..*)?',
    r'libXau\.so(\..*)?', r'libXdmcp\.so(\..*)?',
    r'libbsd\.so(\..*)?', r'libmd\.so(\..*)?',
]
import re
def is_allowlisted(libname):
    return any(re.fullmatch(p, libname) for p in BASE_SYSTEM_ALLOWLIST_PATTERNS)

needed_by = {}   # basename -> set of packed files that need it
for dest_basename, src_path in packed.items():
    try:
        out = subprocess.run(['ldd', src_path], capture_output=True, text=True).stdout
    except FileNotFoundError:
        print("ERROR: 'ldd' not found on this build host - cannot verify.")
        sys.exit(1)
    for line in out.splitlines():
        line = line.strip()
        if '=>' in line:
            libname = line.split('=>')[0].strip()
            needed_by.setdefault(libname, set()).add(dest_basename)
        elif line.endswith('not found'):
            libname = line.split()[0].strip()
            needed_by.setdefault(libname, set()).add(dest_basename)

missing = {
    lib: needers for lib, needers in needed_by.items()
    if lib not in packed and not is_allowlisted(lib)
}

print("Step 5b result:")
if missing:
    for lib, needers in sorted(missing.items()):
        print(f"  MISSING: {lib} is needed by {', '.join(sorted(needers))}"
              f" but is NOT among the {len(packed)} files this build packs.")
    print("")
    print("ERROR: the binary was still produced, but it WILL fail on a user's")
    print("machine that doesn't happen to already have the library/libraries")
    print("above installed system-wide.")
    print("Add the missing file(s) via --add-binary and rebuild before shipping.")
    sys.exit(1)
else:
    print(f"  OK: all {len(packed)} packed binaries resolve fully within the bundle"
          f" itself (excluding the base glibc/loader libs every Linux box has).")

def is_entry_point(name):
    return (
        '.cpython-' in name
        or name.startswith('libpython3.')
        or 'tkdnd' in name.lower()
    )

print("Step 5c result:")
suspect = []
for dest_basename, src_path in packed.items():
    if dest_basename in needed_by and any(
        n != dest_basename for n in needed_by[dest_basename]
    ):
        continue  # something else genuinely needs this one
    if is_entry_point(dest_basename):
        continue  # entry point, not expected to be NEEDED by anything else
    try:
        size = os.path.getsize(src_path)
    except OSError:
        size = 0
    suspect.append((size, dest_basename))

suspect.sort(reverse=True)
if suspect:
    total = sum(s for s, _ in suspect)
    print(f"  {len(suspect)} packed file(s) nothing in the bundle references"
          f" ({total/1024/1024:.1f} MB total). Some may be dlopen'd by name"
          f" (e.g. optional Tcl packages) rather than linked - verify against"
          f" the actual feature before removing, don't assume:")
    for size, name in suspect[:25]:
        print(f"    {size/1024:8.1f} KB  {name}")
    if len(suspect) > 25:
        print(f"    ... and {len(suspect) - 25} more")
else:
    print("  Clean: every packed .so is either an entry point or a real dependency of one.")
PYEOF
    PY_STATUS=$?
    if [ "$PY_STATUS" -ne 0 ]; then
        exit 1
    fi
else
    echo "  WARNING: expected manifest $TOC_FILE not found - skipping verification."
    echo "  (PyInstaller's internal layout may have changed - do not treat this"
    echo "  build as verified until that's investigated.)"
fi

if [ -f "$OUTPUT" ]; then
    SIZE=$(du -h "$OUTPUT" | cut -f1)
    echo ""
    echo "Done: $OUTPUT ($SIZE)"
    echo "Run: ./dist/yumi_py-${APP_VER}"
    echo ""
    echo "Note: this binary is built against a Python + Tcl/Tk compiled from"
    echo "source together by this script (not this host's system Tk, not a"
    echo "managed/portable Python's non-Xft Tk) - it has no dependency on"
    echo "system-installed Tk/BLT at all, and Tk was built with Xft enabled"
    echo "for anti-aliased fonts. Test both with and without sudo before"
    echo "shipping - the font-rendering libs (Xft/fontconfig/freetype/etc)"
    echo "are bundled explicitly; core X11 display libs (libX11 and similar)"
    echo "are deliberately left to the target system, same as PyInstaller's"
    echo "own default treatment of GLX/Wayland/Nvidia libs."

    # Smoke test: --strip is very low-risk, but UPX wraps the packed
    # binaries in a self-decompressing stub, and that class of failure
    # (segfault on first launch on some kernel/hardening combos) wouldn't
    # show up anywhere above - PyInstaller reports success even if the
    # result can't actually start. yumi_gui.py has no headless/--version
    # mode, so this launches the real onefile binary under a virtual
    # display, gives it a few seconds to get through Python/Tcl/Tk startup
    # and reach its main loop, then kills it - a clean SIGTERM/no-crash
    # within that window is enough to prove the UPX-compressed libs
    # decompressed and initialized correctly. This is NOT a full functional
    # test (no drive/root-only paths, LAN Share, or drag-and-drop are
    # exercised).
    if [ -n "$UPX_BIN" ]; then
        if command -v xvfb-run &>/dev/null; then
            echo ""
            echo "Smoke-testing the UPX-compressed binary under Xvfb..."
            if timeout 15 xvfb-run -a "$OUTPUT" &
            then
                SMOKE_PID=$!
                sleep 5
                if kill -0 "$SMOKE_PID" 2>/dev/null; then
                    echo "  OK: binary is still running after 5s (reached the Tk main loop) - killing test instance."
                    kill "$SMOKE_PID" 2>/dev/null || true
                    wait "$SMOKE_PID" 2>/dev/null || true
                else
                    SMOKE_STATUS=0
                    wait "$SMOKE_PID" 2>/dev/null || SMOKE_STATUS=$?
                    echo "  WARNING: binary exited on its own within 5s (status $SMOKE_STATUS)."
                    echo "  This may be a genuine UPX/decompression failure, OR an unrelated"
                    echo "  early exit (e.g. a startup dialog needing real interaction)."
                    echo "  Re-run with UPX disabled (uninstall/rename upx) and compare before shipping."
                fi
            else
                echo "  WARNING: could not launch binary under xvfb-run for the smoke test."
            fi
        else
            echo ""
            echo "WARNING: upx was used but 'xvfb-run' is not installed, so the UPX-compressed"
            echo "binary could NOT be smoke-tested here (no headless display available)."
            echo "Install it ('sudo apt install xvfb') or manually launch $OUTPUT on a real"
            echo "desktop session before shipping - UPX corruption would show up as an"
            echo "immediate crash or silent exit on first launch."
        fi
    fi
else
    echo ""
    echo "ERROR: Build failed — standalone binary was not created."
    exit 1
fi
