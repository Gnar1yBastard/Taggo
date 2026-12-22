# PyInstaller recipe for Taggo on Windows. Build with:  tools\build-windows.ps1  (on Windows)
# ffmpeg.exe / ffprobe.exe (BtbN LGPL build) and deno.exe are put into build-deps-win\bin by that script.
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"
BIN = ROOT / "build-deps-win" / "bin"

datas = [
    (str(SRC / "icons"), "icons"),
    (str(SRC / "placeholder.png"), "."),
    (str(SRC / "dj_worker.py"), "."),
    (str(SRC / "essentia_js"), "essentia_js"),  # DJ mode: essentia as WebAssembly, run by deno
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD-PARTY-NOTICES.md"), "."),
] + [(str(path), ".") for path in sorted(SRC.glob("mix-*.txt"))]
binaries = [(str(BIN / name), "bin") for name in ("ffmpeg.exe", "ffprobe.exe", "deno.exe")]
hiddenimports = ["updater", "Cryptodome.PublicKey.ECC", "Cryptodome.Signature.eddsa", "certifi",
                 *[path.stem for path in sorted(SRC.glob("taggo_*.py"))]]  # the parts of main.py
for package in ("yt_dlp_ejs", "certifi"):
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
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "essentia", "numpy"],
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
    icon=str(ROOT / "resources" / "Taggo.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="Taggo")
