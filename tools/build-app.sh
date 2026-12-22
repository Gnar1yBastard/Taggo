#!/bin/bash
# Build Taggo.app into dist-app/ and pack it as dist-app/Taggo-<version>-arm64.zip (for updates)
# and dist-app/Taggo-<version>.dmg (the installer people download). The .dmg needs dmgbuild in venv.
# Needs build-deps/ffmpeg-out/bin/{ffmpeg,ffprobe} (our LGPL build) and build-deps/deno-bin/deno.
set -euo pipefail
cd "$(dirname "$0")/.."
for need in build-deps/ffmpeg-out/bin/ffmpeg build-deps/ffmpeg-out/bin/ffprobe build-deps/deno-bin/deno; do
  [ -x "$need" ] || { echo "нет $need (см. RELEASE-TODO.md, сборка .app)"; exit 1; }
done
version=$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' src/updater.py)
rm -rf build-app dist-app
venv/bin/pyinstaller tools/taggo.spec --distpath dist-app --workpath build-app --noconfirm --log-level WARN
app=dist-app/Taggo.app
# PyInstaller signs ad hoc; sign the whole bundle again so the added binaries are covered
codesign --force --deep --sign - "$app"
"$app/Contents/MacOS/Taggo" --selftest
# the zip is what the program itself downloads for a whole-app update; the .dmg is for people
ditto -c -k --keepParent "$app" "dist-app/Taggo-$version-arm64.zip"
QT_QPA_PLATFORM=offscreen venv/bin/python tools/dmg/make_background.py >/dev/null
venv/bin/dmgbuild -s tools/dmg/dmg-settings.py -D app="$app" "Taggo" "dist-app/Taggo-$version.dmg"
hdiutil verify -quiet "dist-app/Taggo-$version.dmg"
du -sh "$app" "dist-app/Taggo-$version-arm64.zip" "dist-app/Taggo-$version.dmg"
