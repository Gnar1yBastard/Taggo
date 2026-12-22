# PyInstaller recipe for Taggo.app. Build with:  tools/build-app.sh
# ffmpeg/ffprobe (our LGPL build) and deno are taken from build-deps/ (see tools/build-app.sh).
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"
DEPS = ROOT / "build-deps"
VERSION = re.search(r'^APP_VERSION = "([^"]+)"', (SRC / "updater.py").read_text(), re.M).group(1)

datas = [
    (str(SRC / "icons"), "icons"),
    (str(SRC / "placeholder.png"), "."),
    (str(SRC / "dj_worker.py"), "."),  # started with --dj-worker, needs to be a real file
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD-PARTY-NOTICES.md"), "."),
] + [(str(path), ".") for path in sorted(SRC.glob("mix-*.txt"))]
binaries = [
    (str(DEPS / "ffmpeg-out" / "bin" / "ffmpeg"), "bin"),
    (str(DEPS / "ffmpeg-out" / "bin" / "ffprobe"), "bin"),
    (str(DEPS / "deno-bin" / "deno"), "bin"),
]
hiddenimports = [
    "updater", "essentia", "essentia.standard", "numpy",
    *[path.stem for path in sorted(SRC.glob("taggo_*.py"))],  # the parts of main.py
    "Cryptodome.PublicKey.ECC", "Cryptodome.Signature.eddsa", "certifi",
]
for package in ("essentia", "yt_dlp_ejs", "certifi"):
    got_datas, got_binaries, got_hidden = collect_all(package)
    datas += got_datas
    binaries += got_binaries
    hiddenimports += got_hidden

a = Analysis(
    [str(SRC / "main.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest"],
    # kept as plain .py files, not packed: a downloaded newer yt-dlp or code update has to win
    # over them on sys.path (see updater.py)
    module_collection_mode={"yt_dlp": "py", "yt_dlp_ejs": "py", "updater": "py",
                            **{path.stem: "py" for path in SRC.glob("taggo_*.py")}},
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Taggo",
    console=False,
    argv_emulation=False,
    icon=str(ROOT / "resources" / "Taggo.icns"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="Taggo")
app = BUNDLE(
    coll,
    name="Taggo.app",
    icon=str(ROOT / "resources" / "Taggo.icns"),
    bundle_identifier="com.gnar1ybastard.taggo",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": "Taggo",
        "CFBundleName": "Taggo",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "15.0",  # the essentia build only runs on macOS 15+
        "LSApplicationCategoryType": "public.app-category.music",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "NSHumanReadableCopyright": "Taggo",
    },
)
