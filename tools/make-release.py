#!/usr/bin/env python3
"""Make a code update for Taggo (level 2 in src/updater.py).

  venv/bin/python tools/make-release.py --init-key
      once: makes the signing key in ~/.taggo-release/ and prints the public half
      for PUBLIC_KEY_PEM in src/updater.py. Keep the private key safe and out of the repository.

  venv/bin/python tools/make-release.py --notes "что нового" [--only mac|win]
      --only: the update is offered on that system only (a fix for one system); the other keeps its
      version and gets the fix with the next update for both, since every update carries the whole code.
      --app mac=dist-app/Taggo-<v>-arm64.zip --app win=Taggo-<v>-setup.exe: the whole new build for that
      system, for a version that changes RUNTIME; the program then replaces itself by a button.
  venv/bin/python tools/make-release.py --add-app --app win=Taggo-<v>-setup.exe
      adds a build to dist/<version>/manifest.json made earlier (the Windows one is built later) and signs it
      again: upload manifest.json and manifest.json.sig once more, with the build file itself.
      packs src/ for the APP_VERSION written in src/updater.py into dist/<version>/:
      taggo-code-<version>.zip, manifest.json, manifest.json.sig.
      Upload all three to the GitHub release tagged v<version>.
"""

import argparse
import base64
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
KEY_DIR = Path.home() / ".taggo-release"
OLD_KEY_DIR = Path.home() / ".musictagger-release"  # before the rename
if OLD_KEY_DIR.is_dir() and not KEY_DIR.exists():
    OLD_KEY_DIR.rename(KEY_DIR)
KEY_FILE = KEY_DIR / "signing-key.pem"
SKIP_NAMES = {"__pycache__", ".DS_Store", "mix-fixes.json"}  # mix-fixes.json is the user's own learning


def read_constant(name):
    text = (SRC / "updater.py").read_text(encoding="utf-8")
    match = re.search(rf"^{name}\s*=\s*(.+)$", text, flags=re.MULTILINE)
    if not match:
        sys.exit(f"в updater.py нет {name}")
    return eval(match.group(1), {})  # a literal string or number


def init_key():
    from Cryptodome.PublicKey import ECC
    if KEY_FILE.exists():
        key = ECC.import_key(KEY_FILE.read_text())
        print("ключ уже есть:", KEY_FILE)
    else:
        KEY_DIR.mkdir(mode=0o700, exist_ok=True)
        key = ECC.generate(curve="Ed25519")
        KEY_FILE.write_text(key.export_key(format="PEM"))
        KEY_FILE.chmod(0o600)
        print("ключ создан:", KEY_FILE)
    print(key.public_key().export_key(format="PEM"))


def pack():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(SRC.rglob("*")):
            rel = path.relative_to(SRC)
            if any(part in SKIP_NAMES for part in rel.parts) or path.suffix == ".pyc" or not path.is_file():
                continue
            info = zipfile.ZipInfo(str(rel), date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    return data.getvalue()


def sign(body):
    from Cryptodome.PublicKey import ECC
    from Cryptodome.Signature import eddsa
    if not KEY_FILE.exists():
        sys.exit("нет ключа подписи: сначала --init-key")
    key = ECC.import_key(KEY_FILE.read_text())
    return base64.b64encode(eddsa.new(key, "rfc8032").sign(body)).decode("ascii")


SYSTEMS = {"mac": "darwin", "win": "win32"}


def app_entries(specs, repo, version):
    """{"darwin": {url, sha256, size}, ...} for --app mac=PATH / win=PATH."""
    entries = {}
    for spec in specs:
        system, _, path = spec.partition("=")
        if system not in SYSTEMS or not path:
            sys.exit(f"--app ждёт mac=ПУТЬ или win=ПУТЬ, а не {spec}")
        file = Path(path)
        if not file.is_file():
            sys.exit(f"нет файла {file}")
        digest = hashlib.sha256()
        with open(file, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        url = f"https://github.com/{repo}/releases/download/v{version}/{file.name}" if repo else file.name
        entries[SYSTEMS[system]] = {"url": url, "sha256": digest.hexdigest(), "size": file.stat().st_size}
        print(f"сборка {system}: {file.name} ({file.stat().st_size // (1024 * 1024)} МБ), залей её в релиз под этим именем")
    return entries


def write_signed(folder, manifest):
    body = json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8")
    (folder / "manifest.json").write_bytes(body)
    (folder / "manifest.json.sig").write_text(sign(body) + "\n", encoding="ascii")


def add_app(specs, out):
    version = read_constant("APP_VERSION")
    folder = Path(out) / version
    path = folder / "manifest.json"
    if not path.is_file():
        sys.exit(f"нет {path}: сначала обычный выпуск")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("runtimes", {"darwin": manifest.get("runtime"), "win32": manifest.get("runtime")}) != read_constant("RUNTIMES"):
        sys.exit("RUNTIMES в updater.py не совпадает с манифестом")
    manifest.setdefault("app", {}).update(app_entries(specs, read_constant("UPDATE_REPO"), version))
    write_signed(folder, manifest)
    print(f"манифест подписан заново: залей manifest.json и manifest.json.sig в релиз v{version} поверх старых")


def release(notes, out, only="", apps=()):
    version = read_constant("APP_VERSION")
    runtimes = read_constant("RUNTIMES")
    repo = read_constant("UPDATE_REPO")
    if "REPLACE_WITH_PUBLIC_KEY" in (SRC / "updater.py").read_text(encoding="utf-8"):
        sys.exit("в updater.py не вписан открытый ключ")
    archive = pack()
    name = f"taggo-code-{version}.zip"
    url = f"https://github.com/{repo}/releases/download/v{version}/{name}" if repo else name
    manifest = {
        "version": version,
        # programs before 1.0.8 read only "runtime": the highest one sends them after a new program
        # whenever either system needs one; newer ones read their own system in "runtimes"
        "runtime": max(runtimes.values()),
        "runtimes": runtimes,
        "notes": notes,
        "code": {"url": url, "sha256": hashlib.sha256(archive).hexdigest(), "size": len(archive)},
        "page": f"https://github.com/{repo}/releases/tag/v{version}" if repo else "",
    }
    if only:
        manifest["platforms"] = [SYSTEMS[only]]
    if apps:
        manifest["app"] = app_entries(apps, repo, version)
    folder = Path(out) / version
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(archive)
    write_signed(folder, manifest)
    print(f"готово: {folder}  ({len(archive) // 1024} КБ)" + (f", только для {only}" if only else ""))
    print(f"залей три файла в релиз v{version} на GitHub")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--init-key", action="store_true")
    parser.add_argument("--notes", default="")
    parser.add_argument("--out", default=str(ROOT / "dist"))
    parser.add_argument("--only", choices=sorted(SYSTEMS), default="", help="update for one system only")
    parser.add_argument("--app", action="append", default=[], metavar="mac=PATH", help="whole build for a system")
    parser.add_argument("--add-app", action="store_true", help="add --app builds to an existing manifest")
    args = parser.parse_args()
    if args.init_key:
        init_key()
    elif args.add_app:
        add_app(args.app, args.out)
    else:
        release(args.notes, args.out, args.only, args.app)


if __name__ == "__main__":
    main()
