#!/bin/bash
# Build our own lightweight essentia for the macOS app and put it into venv/ in place of the PyPI wheel.
# The PyPI wheel carries ~40 libraries (old FFmpeg with x264/x265, FFTW, SDL, TagLib…), several under GPL;
# Taggo only needs KeyExtractor and RhythmExtractor2013 on audio it decodes itself, so none of them.
# This build has no external libraries at all: KissFFT (BSD, inside essentia) instead of FFTW,
# Eigen headers (MPL-2.0) only at compile time. Results match the wheel and essentia.js (Windows).
#
# Needs: Homebrew eigen and pkgconf (brew install eigen pkgconf), Xcode command line tools.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
PY="$ROOT/venv/bin/python"
COMMIT=df27f949d7827a43b4afc216fd5c788454b0f8a4   # MTG/essentia master, 2026-11-18
SRC=build-deps/essentia-src
export PATH=/opt/homebrew/bin:$PATH

if [ ! -d "$SRC" ]; then
  git clone https://github.com/MTG/essentia.git "$SRC"
fi
git -C "$SRC" fetch --depth 1 origin "$COMMIT" 2>/dev/null || true
git -C "$SRC" checkout -q "$COMMIT"

cd "$SRC"
PYTHON="$PY" "$PY" waf distclean >/dev/null 2>&1 || true
# HumDetector and TruePeakDetector need libsamplerate (Resample), which this build leaves out
PYTHON="$PY" "$PY" waf configure --mode=release --with-python --lightweight= --fft=KISS \
  --ignore-algos=HumDetector,TruePeakDetector --prefix="$ROOT/build-deps/essentia-shared"
PYTHON="$PY" "$PY" waf build -j"$(sysctl -n hw.ncpu)"
PYTHON="$PY" "$PY" waf install
cd "$ROOT"

# one self-contained package: libessentia.dylib next to the extension, found through @loader_path
PKG=build-deps/essentia-pkg/essentia
mkdir -p build-deps/essentia-pkg
ditto build-deps/essentia-shared/lib/python3.12/site-packages/essentia "$PKG"
cp build-deps/essentia-shared/lib/libessentia.dylib "$PKG/"
SO=$(ls "$PKG"/_essentia*.so)
OLD=$(otool -L "$SO" | awk '/libessentia.dylib/{print $1}')
install_name_tool -id @loader_path/libessentia.dylib "$PKG/libessentia.dylib"
install_name_tool -change "$OLD" @loader_path/libessentia.dylib "$SO"
codesign -f -s - "$PKG/libessentia.dylib" "$SO"

# into the venv (the PyPI wheel, if still there, is moved aside, not deleted)
SP=venv/lib/python3.12/site-packages
if [ -d "$SP/essentia/.dylibs" ]; then
  mkdir -p backups/essentia-pypi
  mv "$SP"/essentia "$SP"/essentia-*.dist-info backups/essentia-pypi/
fi
ditto "$PKG" "$SP/essentia"
(cd /tmp && "$PY" -c "import essentia.standard as es; print('essentia', __import__('essentia').__version__, 'готова')")
