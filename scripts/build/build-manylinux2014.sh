#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# YUMI GUI — Linux Build via manylinux2014 Docker Container
# Run this on your Ubuntu 18.04 host. It launches a manylinux2014_x86_64
# container (CentOS 7 base, glibc 2.17) and builds yumi_py inside it, so the
# resulting binary's glibc floor is guaranteed by the container, not the host.
# Requirements: docker
# Usage: bash build-manylinux2014.sh
# ─────────────────────────────────────────────────────────────────────────────
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="quay.io/pypa/manylinux2014_x86_64"

if ! command -v docker &>/dev/null; then
    echo "ERROR: docker is required but not found on this host."
    echo "Install it first: https://docs.docker.com/engine/install/ubuntu/"
    exit 1
fi

if [ ! -f "$SCRIPT_DIR/yumi_gui.py" ]; then
    echo "ERROR: yumi_gui.py not found in $SCRIPT_DIR"
    exit 1
fi
if [ ! -f "$SCRIPT_DIR/yumi_engine/__init__.py" ]; then
    echo "ERROR: the yumi_engine folder is missing from $SCRIPT_DIR - it holds most of"
    echo "YUMI's code and must sit next to yumi_gui.py."
    exit 1
fi

if [ ! -f "$SCRIPT_DIR/scripts/build/build-manylinux2014-inner.sh" ]; then
    echo "ERROR: scripts/build/build-manylinux2014-inner.sh not found in $SCRIPT_DIR"
    exit 1
fi

# Fetch the latest official Ventoy on the host (the container's Python has no CA
# bundle guarantee). Same behavior as build-onefile.sh: SHA-256 checked, offline
# reuses an existing tarball, YUMI_VENTOY_VERSION pins, YUMI_SKIP_VENTOY_FETCH=1 skips.
if [ ! -f "$SCRIPT_DIR/fetch_ventoy.py" ]; then
    echo "ERROR: fetch_ventoy.py not found in $SCRIPT_DIR"
    exit 1
fi
python3 "$SCRIPT_DIR/fetch_ventoy.py" --linux --root "$SCRIPT_DIR" || { echo "ERROR: could not get Ventoy - see above."; exit 1; }

echo "Pulling $IMAGE (CentOS 7 / glibc 2.17)..."
docker pull "$IMAGE"

# Clean host-side leftovers from previous legacy runs before mounting in.
# .pybuild-manylinux/ is deliberately NOT included here - it's the custom
# OpenSSL/Tcl-Tk/Python build cache (see build-manylinux2014-inner.sh's Step 2),
# and rebuilding all three from source takes real time. It is separate from
# .pybuild/ (build-onefile.sh's cache) because Tcl bakes in its build path, which
# is /io in here. Only the legacy artifacts are removed from build/ and dist/, so
# running this never deletes the normal build's yumi_py-<version> output.
rm -rf "$SCRIPT_DIR/.venv-manylinux" "$SCRIPT_DIR/.docker-home" "$SCRIPT_DIR/.build_staging" \
       "$SCRIPT_DIR"/build/yumi_py-*-legacy "$SCRIPT_DIR"/dist/yumi_py-*-legacy* \
       "$SCRIPT_DIR"/yumi_py-*-legacy.spec

# Runs as root inside the container now (rather than -u $(id -u):$(id -g))
# because the Xft-enabled Tcl/Tk build below needs `yum install` for X11/
# Xft/fontconfig/freetype dev headers, and yum needs root. HOST_UID/HOST_GID
# are passed through so build-manylinux2014-inner.sh can chown everything
# it creates in the mounted /io volume back to you at the end - otherwise
# .pybuild-manylinux/, .venv-manylinux/, build/, and dist/ would all end up root-owned on the
# host, since they're written into a bind-mounted directory rather than the
# container's own filesystem.
echo "Building inside $IMAGE as root (for yum install), UID $(id -u):$(id -g) on host..."
docker run --rm \
    -v "$SCRIPT_DIR":/io \
    -w /io \
    -e HOME=/io/.docker-home \
    -e HOST_UID="$(id -u)" \
    -e HOST_GID="$(id -g)" \
    "$IMAGE" \
    bash /io/scripts/build/build-manylinux2014-inner.sh

# .docker-home is only scratch space for uv's cache/install — safe to remove
rm -rf "$SCRIPT_DIR/.docker-home"

# Same version extraction as build-manylinux2014-inner.sh, just done here on
# the host so this script can report the correct (versioned) output path.
APP_VER=$(sed -n 's/^APP_VERSION[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$SCRIPT_DIR/yumi_gui.py" | head -n1)
BIN_NAME="yumi_py-${APP_VER}-legacy"
OUTPUT="$SCRIPT_DIR/dist/${BIN_NAME}"
if [ -f "$OUTPUT" ]; then
    SIZE=$(du -h "$OUTPUT" | cut -f1)
    echo ""
    echo "Done: $OUTPUT ($SIZE)"
    # Deliberately not "sudo ./dist/${BIN_NAME}" here - launching under sudo
    # directly skips yumi_gui.py's own _relaunch_as_root_linux() entirely
    # (that only runs once already executing as a normal user), which means
    # none of its DISPLAY/XAUTHORITY/Wayland env-forwarding gets a chance to
    # run and you're back to relying on the invoking shell's own sudo config.
    echo "Run: ./dist/${BIN_NAME}"
    echo "(let it self-elevate via its own sudo/pkexec logic - don't run it"
    echo "under sudo directly, or its DISPLAY/XAUTHORITY forwarding is skipped)"
else
    echo ""
    echo "ERROR: Build failed — standalone binary was not created."
    exit 1
fi
