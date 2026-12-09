#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# Runs INSIDE the manylinux2014_x86_64 container. Not meant to be run directly
# on a host — invoked by build-manylinux2014.sh via `docker run`.
# ─────────────────────────────────────────────────────────────────────────────
set -e
SCRIPT_DIR="/io"
mkdir -p "$HOME"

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

# "-legacy" marks this as the manylinux2014/glibc-2.17-floor build, so it's
# never confused with a build produced on a newer/different base image.
BIN_NAME="yumi_py-${APP_VER}-legacy"

# See the matching comment in build-onefile.sh - this import is wrapped
# in try/except in yumi_gui.py so a missing file here won't fail the
# build, it'll just silently ship a binary with no Auto Download sources.
if [ ! -f "$SCRIPT_DIR/iso_resolver.py" ]; then
    echo "WARNING: iso_resolver.py not found in $SCRIPT_DIR - Auto Download will have no automatic sources in this build."
fi

echo "Container glibc: $(ldd --version | head -n1)"

# Ensure host-side outputs (.pybuild-manylinux/.venv-manylinux/build/dist, all written into this
# bind-mounted /io directory) end up owned by the invoking host user, not
# root - this script now runs as root inside the container (see the matching
# comment in build-manylinux2014.sh) specifically so Step 2 below can yum
# install the Xft/X11 dev headers, which uv's previous non-root, managed-
# Python-only setup never needed.
_chown_outputs_to_host() {
    if [ -n "${HOST_UID:-}" ] && [ -n "${HOST_GID:-}" ]; then
        chown -R "$HOST_UID:$HOST_GID" "$SCRIPT_DIR" 2>/dev/null || true
    fi
}
trap _chown_outputs_to_host EXIT

echo "Step 1: Installing uv via official installer (no host pip/apt dependency)..."
if ! command -v uv &>/dev/null; then
    if ! command -v curl &>/dev/null; then
        echo "ERROR: curl not found in manylinux2014 image — cannot install uv."
        exit 1
    fi
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
echo "  uv version: $(uv --version)"

echo "Step 2: Building OpenSSL, then Tcl/Tk 8.6.14 with Xft, then Python 3.11.9 against both..."
# Same "control the whole dependency chain ourselves" rationale as the
# Tcl/Tk build below, extended to OpenSSL after a real bundling gap: with
# no --with-openssl pin, Python's ./configure found *some* OpenSSL already
# present in the manylinux2014 image (these images bundle a modern OpenSSL
# internally for building wheels) and linked _ssl/_hashlib against it -
# libssl.so.3, which isn't a standard CentOS 7 system library (CentOS 7's
# own OpenSSL is 1.0.2, i.e. libssl.so.10) and lives somewhere PyInstaller's
# dependency scan didn't pick up, so it was never bundled into the onefile
# binary. Result: "ImportError: libssl.so.3: cannot open shared object
# file" on any host machine that doesn't happen to already have that exact
# library - it built and ran fine inside the container but broke the
# moment it left it. Building OpenSSL from source ourselves and pointing
# Python at it explicitly with --with-openssl removes the ambient/
# incidental dependency entirely, same as Tcl/Tk below.
OPENSSL_VER="3.0.15"
TCLTK_VER="8.6.14"
PY_SRC_VERSION="3.11.9"
# Its own folder, NOT the .pybuild/ that build-onefile.sh uses: Tcl bakes the
# configure prefix into libtcl, and in here this folder is mounted at /io, so a
# toolchain built here is only valid here. Sharing one folder made each script
# reject or break on the other's build (Tcl: "Can't find a usable init.tcl").
BUILD_DIR="$SCRIPT_DIR/.pybuild-manylinux"
PREFIX="$BUILD_DIR/opt"
CUSTOM_PY="$PREFIX/py/bin/python3.11"

NEED_BUILD=1
if [ -x "$CUSTOM_PY" ]; then
    if LD_LIBRARY_PATH="$PREFIX/lib:$PREFIX/py/lib:$LD_LIBRARY_PATH" "$CUSTOM_PY" -c "
import tkinter, subprocess, ssl
tkinter.Tcl()
so = __import__('_tkinter').__file__
out = subprocess.run(['ldd', so], capture_output=True, text=True).stdout
assert 'libXft.so' in out, 'cached build has no Xft linkage'
ssl_so = ssl._ssl.__file__
ssl_out = subprocess.run(['ldd', ssl_so], capture_output=True, text=True).stdout
assert '$PREFIX/lib' in ssl_out, 'cached _ssl is not linked against our own OpenSSL build'
baked = tkinter.Tcl().eval('::tcl::pkgconfig get libdir,runtime')
assert baked == '$PREFIX/lib', 'cached Tcl was configured for ' + baked
" &>/dev/null; then
        echo "  Cache hit: $CUSTOM_PY already built with a working Xft-enabled Tk - skipping rebuild."
        NEED_BUILD=0
    else
        echo "  Cached build in .pybuild-manylinux/ exists but failed verification - rebuilding from scratch."
        rm -rf "$PREFIX" "$SCRIPT_DIR/.venv-manylinux"
    fi
fi

if [ "$NEED_BUILD" -eq 1 ]; then
    echo "  Installing build dependencies via yum (CentOS 7 base)..."
    # NOTE: package names verified against the manylinux2014 image's CentOS
    # 7 / EPL repos as of this script's writing - if any of these have been
    # renamed/split in a newer manylinux2014 image revision, `yum install`
    # will fail loudly on the missing name rather than silently skip it.
    # perl/perl-core: needed by OpenSSL's Configure and `make install_sw`
    # (uses File::Copy, File::Compare, IPC::Cmd etc.) - CentOS 7's base
    # perl doesn't always include these as separate modules.
    # libjpeg-turbo-devel: Pillow treats libjpeg as a REQUIRED build
    # dependency (unlike most of its other image-format libs - libtiff,
    # libwebp, openjpeg, lcms2 - which its setup.py detects and silently
    # disables if missing rather than failing the build). uv pip install
    # has to build Pillow from source against our custom-compiled Python
    # here rather than grabbing a prebuilt wheel - newer Pillow releases
    # no longer publish manylinux2014/glibc-2.17-floor wheels at all, only
    # manylinux_2_28+ - so this header actually being present matters in
    # this container specifically, unlike a normal pip install elsewhere.
    yum install -y \
        perl perl-core \
        openssl-devel zlib-devel bzip2-devel readline-devel sqlite-devel \
        libffi-devel xz-devel ncurses-devel gdbm-devel libuuid-devel \
        libX11-devel libXext-devel libXScrnSaver-devel libXft-devel \
        fontconfig-devel freetype-devel libjpeg-turbo-devel wget

    mkdir -p "$BUILD_DIR" "$PREFIX"
    cd "$BUILD_DIR"

    echo "  Fetching OpenSSL $OPENSSL_VER source..."
    [ -f "openssl.tar.gz" ] || wget -q "https://github.com/openssl/openssl/archive/refs/tags/openssl-${OPENSSL_VER}.tar.gz" -O openssl.tar.gz
    rm -rf "openssl-openssl-${OPENSSL_VER}"
    tar xzf openssl.tar.gz

    echo "  Building OpenSSL $OPENSSL_VER..."
    SSL_LOG="$BUILD_DIR/openssl_build.log"
    (
        cd "openssl-openssl-${OPENSSL_VER}"
        ./config --prefix="$PREFIX" --openssldir="$PREFIX/ssl" shared
        make -j"$(nproc)"
        # install_sw (not plain "install"): skips man pages/docs, which is
        # all we need here and avoids some manylinux2014-image doc-tooling
        # gaps that plain "install" can hit.
        make install_sw
    ) >"$SSL_LOG" 2>&1
    if [ ! -f "$PREFIX/lib/libssl.so" ] && [ ! -f "$PREFIX/lib64/libssl.so" ]; then
        echo "ERROR: OpenSSL build failed. Log: $SSL_LOG"
        tail -30 "$SSL_LOG"
        exit 1
    fi
    # OpenSSL's own build sometimes installs to lib64/ rather than lib/
    # depending on the detected target - normalize so later steps (Tcl/Tk/
    # Python configure, LD_LIBRARY_PATH, PyInstaller) only ever need to look
    # in one place.
    if [ -d "$PREFIX/lib64" ] && [ ! -d "$PREFIX/lib" ]; then
        mv "$PREFIX/lib64" "$PREFIX/lib"
    elif [ -d "$PREFIX/lib64" ]; then
        cp -an "$PREFIX/lib64/." "$PREFIX/lib/" 2>/dev/null || true
    fi
    echo "  Build complete: $PREFIX/lib/libssl.so"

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
        echo "ERROR: Tk's own configure did NOT enable Xft in this container"
        echo "       (libXft-devel/fontconfig-devel/freetype-devel may not have"
        echo "       been detected correctly). Relevant configure output:"
        grep -iE 'xft|checking for X' "$TK_LOG"
        exit 1
    fi
    echo "  Confirmed: Tk configured with Xft support."

    echo "  Fetching CPython $PY_SRC_VERSION source..."
    [ -f "python.tar.gz" ] || wget -q "https://github.com/python/cpython/archive/refs/tags/v${PY_SRC_VERSION}.tar.gz" -O python.tar.gz
    rm -rf "cpython-${PY_SRC_VERSION}"
    tar xzf python.tar.gz

    echo "  Building Python $PY_SRC_VERSION against our custom OpenSSL + Tcl/Tk..."
    PY_LOG="$BUILD_DIR/py_build.log"
    (
        cd "cpython-${PY_SRC_VERSION}"
        TCLTK_CFLAGS="-I$PREFIX/include" TCLTK_LIBS="-L$PREFIX/lib -ltcl8.6 -ltk8.6" \
            ./configure --prefix="$PREFIX/py" --enable-shared --with-ensurepip=install \
            --with-openssl="$PREFIX" --with-openssl-rpath=auto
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
    if ! LD_LIBRARY_PATH="$PREFIX/lib:$PREFIX/py/lib" "$CUSTOM_PY" -c "
import ssl, subprocess
ssl_so = ssl._ssl.__file__
out = subprocess.run(['ldd', ssl_so], capture_output=True, text=True).stdout
assert '$PREFIX/lib' in out, '_ssl is not linked against our own OpenSSL build: ' + out
" &>/dev/null; then
        echo "ERROR: Python built, but _ssl is not linked against our own OpenSSL build."
        echo "       Check $PY_LOG and confirm --with-openssl was picked up (search for"
        echo "       'openssl' near the top of the configure output in that log)."
        exit 1
    fi
    cd "$SCRIPT_DIR"
    echo "  Build complete: $CUSTOM_PY"
fi

echo "Step 3: Provisioning venv from our custom-built Python (not managed)..."
# LD_LIBRARY_PATH must be exported BEFORE uv venv runs: uv has to execute
# CUSTOM_PY itself to inspect/validate it, and that binary is linked against
# our custom-built libpython3.11.so.1.0 (not a system copy) - without this
# in place first, uv's own invocation fails with "cannot open shared object
# file" before the venv is ever created. (Same ordering bug as build-onefile.sh
# originally hit.)
export LD_LIBRARY_PATH="$PREFIX/lib:$PREFIX/py/lib:$LD_LIBRARY_PATH"
export PYINSTALLER_PYTHON_LIBRARY="$(find "$PREFIX/py/lib" -name "libpython3.11.so*" | head -1)"

uv venv "$SCRIPT_DIR/.venv-manylinux" --python "$CUSTOM_PY" --python-preference only-system
source "$SCRIPT_DIR/.venv-manylinux/bin/activate"
echo "  Using: $(python3 --version) at $(command -v python3)"

echo "Step 4: Upgrading toolchain dependencies inside the clean workspace..."
# pillow powers the custom Ventoy boot-theme image picker (Settings ->
# Customize Ventoy Boot Menu). It's imported in a guarded try/except in
# yumi_gui.py so a build missing it still runs - the picker just disables
# itself.
uv pip install "setuptools<82.0.0" pyinstaller==5.13.2 certifi pillow
# websockify powers LAN Share (yumi_lan_share.py). Matches build-onefile.sh:
# --no-deps here is required, not optional - plain "pip/uv install websockify"
# also pulls in numpy, cryptography, redis, requests, cffi as declared
# dependencies, even though yumi_lan_share.py never uses any of them (numpy
# only speeds up an optional code path inside websockify itself; the rest
# are only used by websockify auth/token plugins this app never touches).
# See the --exclude-module flags on the PyInstaller invocation below for the
# second half of this fix (belt-and-suspenders: numpy is imported inside a
# bare try/except in websockify's own websocket.py, so PyInstaller's static
# analysis may bundle it anyway even with --no-deps here keeping it out of
# the venv).
uv pip install --no-deps websockify
# segno: pure-Python QR code generator (BSD, no dependencies) for the LAN Share
# "Phone access" QR codes. --no-deps for the same reason as websockify above.
uv pip install --no-deps segno

# Drag and drop of ISO files on Linux (XDND) comes from the tkdnd Tcl extension,
# which tkinterdnd2 ships prebuilt. Optional: if it can't be installed the app is
# built without it and keeps its Browse buttons (see yumi_dragdrop.py).
DND_FLAGS=()
if uv pip install "tkinterdnd2>=0.4,<0.5"; then
    DND_FLAGS=(--collect-all=tkinterdnd2)
    # libtkdnd links against libXcursor, which the image may not have. Installed
    # here, not in Step 2, because Step 2 is skipped on a cache hit and every
    # `docker run --rm` starts from a fresh container. Once it is present,
    # PyInstaller's dependency scan can bundle it; Step 5b verifies that.
    echo "  Installing tkdnd runtime dependencies via yum..."
    yum install -y libXcursor
else
    echo "  WARNING: tkinterdnd2 could not be installed - building without drag and drop."
fi

echo "Step 4b: Confirming Tkinter (with Xft) is actually usable in this interpreter..."
python3 -c "
import tkinter, subprocess
tkinter.Tcl()
so = __import__('_tkinter').__file__
out = subprocess.run(['ldd', so], capture_output=True, text=True).stdout
assert 'libXft.so' in out, 'Xft not linked - something is wrong with the build'
print('  tkinter OK:', tkinter.TkVersion, '- Xft confirmed linked')
"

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
if [ -d "$SCRIPT_DIR/YUMI4Linux" ]; then
    # Stage a copy and unpack Ventoy's official ventoy-<ver>-linux.tar.gz (kept in
    # YUMI4Linux/ exactly as downloaded); the tarball itself is never bundled.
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
        [ -d "$STAGED_YUMI4LINUX/$top" ] || tar -xzf "$tb" -C "$STAGED_YUMI4LINUX"
        rm -f "$tb"
        # Drop stale extracted ventoy-* folders (an older version left in the source
        # tree) so only the version matching the tarball is bundled.
        for stale in "$STAGED_YUMI4LINUX"/ventoy-*/; do
            [ -d "$stale" ] || continue
            [ "$(basename "$stale")" = "$top" ] || { echo "  Dropping stale $(basename "$stale")"; rm -rf "$stale"; }
        done
    done
    DATA_FLAGS+=("--add-data=$STAGED_YUMI4LINUX:YUMI4Linux")
fi
[ -f "$SCRIPT_DIR/YUMI-Copying.txt" ] && DATA_FLAGS+=("--add-data=YUMI-Copying.txt:.")
[ -f "$SCRIPT_DIR/THIRD_PARTY_NOTICES.txt" ] && DATA_FLAGS+=("--add-data=THIRD_PARTY_NOTICES.txt:.")
[ -f "$SCRIPT_DIR/websockify-COPYING.txt" ] && DATA_FLAGS+=("--add-data=websockify-COPYING.txt:.")

echo "Step 5: Executing PyInstaller standalone packaging pass..."
# NOT using --collect-all=tkinter (removed): that sweeps the "tkinter"
# PACKAGE's own site-packages directory tree, which is irrelevant now that
# this build uses a custom-prefix Tcl/Tk (TCL_LIBRARY/TK_LIBRARY live under
# $PREFIX/lib/tcl8.6 and tk8.6, entirely separate from site-packages) - see
# the matching comment in build-onefile.sh, same class of gap as the
# original libBLT bug. Relying instead on PyInstaller's own built-in hook
# for _tkinter (hooks/hook-_tkinter.py, applied automatically), which
# queries the actual interpreter being frozen via tkinter.Tcl().eval('info
# library') to find the real TCL_LIBRARY/TK_LIBRARY paths - correct for any
# Tcl/Tk layout, standard or custom.
#
# UPX (optional, on top of --strip below): see build-onefile.sh's matching
# comment for the full rationale - only compresses the smaller ancillary
# .so files (PIL/Pillow codecs, certifi's data, etc.), deliberately
# excluded from libpython3.11.so/libtcl8.6.so/libtk8.6.so and the onefile
# bootloader itself to avoid UPX's self-decompression stub hitting a
# W^X/RELRO-hardening failure in the interpreter's own shared library.
# This container is CentOS 7-based (yum, not apt) - upx isn't in the base
# image, so this only activates if a prior layer already added it via EPEL
# ('yum install -y epel-release && yum install -y upx').
UPX_BIN="$(command -v upx || true)"
UPX_FLAGS=()
if [ -n "$UPX_BIN" ]; then
    echo "  Found upx ($($UPX_BIN --version 2>&1 | head -n1)) - enabling for ancillary libs only."
    UPX_EXCLUDE_ARGS=(
        "--upx-exclude=libpython3.11.so*"
        "--upx-exclude=libtcl8.6.so*"
        "--upx-exclude=libtk8.6.so*"
        "--upx-exclude=${BIN_NAME}"
    )
    UPX_FLAGS=("--upx-dir=$(dirname "$UPX_BIN")" "${UPX_EXCLUDE_ARGS[@]}")
else
    echo "  upx not found in this container - skipping (add 'yum install -y epel-release && yum install -y upx' to enable; --strip below still applies regardless)."
fi

# --exclude-module=pkg_resources: nothing in the app uses it, but when it's
# bundled PyInstaller's startup hook imports it, and setuptools 80+ then prints
# a deprecation warning every time the app starts.
python3 -m PyInstaller \
    --exclude-module=pkg_resources \
    --onefile \
    --strip \
    "${UPX_FLAGS[@]}" \
    --name="${BIN_NAME}" \
    --hidden-import=tkinter \
    --hidden-import=tkinter.ttk \
    --hidden-import=tkinter.filedialog \
    --hidden-import=tkinter.messagebox \
    --hidden-import=tkinter.simpledialog \
    --hidden-import=ipaddress \
    --hidden-import=PIL \
    --hidden-import=PIL.Image \
    --hidden-import=PIL.ImageTk \
    --hidden-import=PIL._tkinter_finder \
    --collect-data=certifi \
    --hidden-import=certifi \
    --hidden-import=fetch_qemu \
    --hidden-import=yumi_lan_share \
    --collect-submodules=yumi_engine \
    --collect-submodules=yumi \
    --collect-submodules=websockify \
    --collect-submodules=segno \
    --exclude-module=numpy \
    --exclude-module=cryptography \
    --exclude-module=jwcrypto \
    --exclude-module=redis \
    --exclude-module=requests \
    --exclude-module=cffi \
    "${DND_FLAGS[@]}" \
    "${DATA_FLAGS[@]}" \
    --noconfirm \
    --clean \
    yumi_gui.py

echo "Step 5b/5c: Verifying the bundle against PyInstaller's real manifest..."
# Ported from build-onefile.sh after this exact class of bug shipped once
# already: Python's ./configure picking up an ambient OpenSSL inside the
# manylinux2014 image that never got bundled, producing a binary that ran
# fine inside the container but failed with "ImportError: libssl.so.3:
# cannot open shared object file" the moment it left it. This check catches
# ANY unresolved runtime dependency in the packed binaries, not just that
# specific one.
TOC_FILE="$SCRIPT_DIR/build/${BIN_NAME}/PKG-00.toc"
if [ -f "$TOC_FILE" ]; then
    python3 - "$TOC_FILE" << 'PYEOF'
import ast, os, subprocess, sys

toc_path = sys.argv[1]
with open(toc_path) as f:
    entries = ast.literal_eval(f.read())[2]

packed = {}
for dest_name, src_path, kind in entries:
    if kind in ('BINARY', 'EXTENSION') and src_path:
        packed[os.path.basename(dest_name)] = src_path

# certifi's cacert.pem is what _https_context() actually needs at runtime
# to avoid falling back to this container's broken/nonexistent-on-target
# OpenSSL default cert path (see the CERTIFICATE_VERIFY_FAILED bug this
# build previously shipped for noVNC/LAN Share downloads). --collect-data
# should pack this as a DATA entry - confirm it actually did, with a
# nonzero size, rather than finding out from a user's failed download.
cacert_entries = [
    (dest_name, src_path) for dest_name, src_path, kind in entries
    if kind == 'DATA' and dest_name.replace('\\', '/').endswith('certifi/cacert.pem')
]
if not cacert_entries:
    print("ERROR: certifi/cacert.pem was NOT found in the PyInstaller bundle manifest.")
    print("       _https_context() will silently fall back to the broken default CA")
    print("       path on the end user's machine (the exact bug this build fixed once")
    print("       already) - noVNC/PortableEMU/ISO downloads will fail with")
    print("       CERTIFICATE_VERIFY_FAILED. Check the --collect-data=certifi and")
    print("       --hidden-import=certifi flags and the 'uv pip install ... certifi' step.")
    sys.exit(1)
for dest_name, src_path in cacert_entries:
    size = os.path.getsize(src_path) if src_path and os.path.exists(src_path) else 0
    if size == 0:
        print(f"ERROR: {dest_name} was packed but is empty (0 bytes) - same failure mode as missing.")
        sys.exit(1)
    print(f"  OK: {dest_name} packed ({size} bytes).")

# Same allowlist as build-onefile.sh - see the comments there for the full
# rationale (base glibc/loader libs assumed present everywhere; core-X11-
# display-server libs deliberately left to the target system, same as
# PyInstaller's own default treatment of GLX/Wayland/Nvidia). The Xft/
# fontconfig/freetype font-rendering stack and OpenSSL are NOT in this list
# on purpose - both are built from source and bundled explicitly now, so a
# gap in either should still fail this check.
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

needed_by = {}
for dest_basename, src_path in packed.items():
    try:
        out = subprocess.run(['ldd', src_path], capture_output=True, text=True).stdout
    except FileNotFoundError:
        print("ERROR: 'ldd' not found in this container - cannot verify.")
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
    print("above installed system-wide (this is exactly the class of bug that")
    print("shipped once already with libssl.so.3).")
    print("Add the missing file(s) via --add-binary and rebuild before shipping.")
    sys.exit(1)
else:
    print(f"  OK: all {len(packed)} packed binaries resolve fully within the bundle"
          f" itself (excluding the base glibc/loader libs every Linux box has).")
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

OUTPUT="$SCRIPT_DIR/dist/${BIN_NAME}"
if [ -f "$OUTPUT" ]; then
    echo ""
    echo "Binary produced inside container. Max GLIBC symbol required:"
    strings "$OUTPUT" | grep -o 'GLIBC_[0-9.]*' | sort -V | uniq | tail -n1

    # Smoke test (only relevant if UPX was actually enabled above): the
    # CentOS 7 base image is x86_64, same arch as the binary just built, so
    # it CAN execute here in principle - yumi_gui.py has no headless
    # /--version mode, so this needs a virtual display via xvfb-run, which
    # this minimal build container almost certainly does not have
    # installed. Best-effort only: a missing xvfb-run here is NOT treated
    # as an error, since UPX is opt-in and off by default in this container
    # (see the "upx not found" message above). If UPX WAS enabled, verify
    # the binary launches on a real desktop (inside or outside this
    # container) before shipping.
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
                    echo "  Possible UPX/decompression failure - verify on a real desktop before shipping."
                fi
            else
                echo "  WARNING: could not launch binary under xvfb-run for the smoke test."
            fi
        else
            echo ""
            echo "NOTE: upx was enabled but this container has no xvfb-run, so the"
            echo "UPX-compressed binary could not be smoke-tested here. Launch"
            echo "$OUTPUT on a real desktop (or a host with Xvfb) before shipping."
        fi
    fi
else
    echo "ERROR: PyInstaller did not produce $OUTPUT"
    exit 1
fi
