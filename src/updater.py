"""Updates for Taggo, in three levels (see RELEASE-TODO.md):

1. yt-dlp with its solver yt-dlp-ejs: taken from PyPI, kept in updates/ytdlp/<version>/ and put first
   on sys.path before yt_dlp is imported. Sites break yt-dlp every few weeks, so this one runs on its own.
2. The program's code (this folder): a zip from the GitHub release, described by manifest.json and
   signed with our ed25519 key. Kept in updates/code/<version>/ and started by boot() on the next launch.
   If the new code fails to start twice in a row, boot() goes back to the code inside the app.
3. A whole new app (new Python, Qt, essentia, ffmpeg): the manifest says so with a higher "runtime";
   for now the program only offers the release page.

Nothing in here imports Qt: boot() runs before the window exists.
"""

import hashlib
import io
import json
import os
import re
import runpy
import shutil
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

APP_VERSION = "1.0.0"
# Bump when the app around the code changes (Python, PyQt6, essentia, ffmpeg): code built for
# another runtime is never started by an older or newer app. Each system has its own number, so a new
# Mac build does not send Windows users after a new program they do not need (and the other way round).
RUNTIMES = {"darwin": 1, "win32": 1}
RUNTIME = RUNTIMES.get(sys.platform, max(RUNTIMES.values()))
# "owner/repo" of the program on GitHub; empty until the repository exists.
UPDATE_REPO = "Gnar1yBastard/Taggo"
# Public half of the release signing key (the private half stays with whoever makes releases).
PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAJkJ++0YYQaKRCL5WLlZYk/NbjGWCLyXy4cr7EeBt3uE=
-----END PUBLIC KEY-----"""

CHECK_EVERY = 20 * 3600
USER_AGENT = f"Taggo/{APP_VERSION} (updater)"
KEEP_FAILED_STARTS = 2


# ---------------------------------------------------------------- places and state

_HOME_MOVED = False


def home():
    custom = os.environ.get("MUSICTAGGER_HOME")
    if custom:
        return Path(custom)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "Taggo"
    support = Path.home() / "Library" / "Application Support"
    folder = support / "Taggo"
    global _HOME_MOVED
    if not _HOME_MOVED:
        _HOME_MOVED = True
        _move_old_home(support / "MusicTagger", folder)
    return folder


def _move_old_home(old, new):
    """Before the rename the folder was called MusicTagger: move it once, and fix the paths
    that state.json keeps inside it."""
    try:
        if new.exists() or not old.is_dir():
            return
        os.replace(old, new)
        state_file = new / "updates" / "state.json"
        if state_file.exists():
            text = state_file.read_text(encoding="utf-8")
            state_file.write_text(text.replace(json.dumps(str(old))[1:-1], json.dumps(str(new))[1:-1]), encoding="utf-8")
    except Exception:
        pass


def updates_dir():
    return home() / "updates"


def _state_path():
    return updates_dir() / "state.json"


def load_state():
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def update_state(**changes):
    state = load_state()
    state.update(changes)
    save_state(state)
    return state


def log(text):
    try:
        path = updates_dir() / "updates.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 512 * 1024:
            path.write_text("", encoding="utf-8")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.rstrip() + "\n")
    except Exception:
        pass


def version_tuple(text):
    parts = []
    for bit in re.split(r"[.\-+]", str(text or "")):
        match = re.match(r"\d+", bit)
        parts.append(int(match.group()) if match else 0)
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def newer(left, right):
    return version_tuple(left) > version_tuple(right)


def code_updates_enabled():
    """Code updates only replace a built app's code. Run from the project folder (the developer's copy)
    the code on disk is the one being worked on and must not be shadowed by a release."""
    return bool(getattr(sys, "frozen", False)) or os.environ.get("MUSICTAGGER_TEST_UPDATES") == "1"


def can_run_python():
    return not getattr(sys, "frozen", False)


# ---------------------------------------------------------------- network

def _ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def fetch(url, timeout=30, limit=200 * 1024 * 1024, progress=None):
    """Bytes of a URL (https:// or, for tests, file://). Certificates are checked: this is code we run."""
    if url.startswith("file://"):
        return Path(urllib.parse.unquote(urllib.parse.urlparse(url).path)).read_bytes()
    if not url.startswith("https://"):
        raise ValueError("обновления берутся только по https")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        total = int(response.headers.get("Content-Length") or 0)
        chunks = []
        got = 0
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
            if got > limit:
                raise ValueError("файл обновления слишком большой")
            if progress:
                try:
                    progress(got, total)
                except Exception:
                    pass
        return b"".join(chunks)


def fetch_json(url, timeout=20):
    return json.loads(fetch(url, timeout=timeout).decode("utf-8"))


# ---------------------------------------------------------------- level 1: yt-dlp

def _our_paths():
    root = str(updates_dir())
    return [entry for entry in sys.path if str(entry).startswith(root)]


def bundled_ytdlp_version():
    """yt-dlp that came with the app (not one of ours)."""
    try:
        from importlib import metadata
        ours = set(_our_paths())
        paths = [entry for entry in sys.path if entry not in ours]
        for dist in metadata.distributions(path=paths):
            if (dist.metadata.get("Name") or "").lower() == "yt-dlp":
                return dist.version
        # the built app carries yt_dlp without its package record: read the version from the module itself
        for entry in paths:
            found = _version_in_file(Path(entry) / "yt_dlp" / "version.py")
            if found:
                return found
    except Exception:
        pass
    return ""


def _ytdlp_record(state=None):
    state = load_state() if state is None else state
    record = state.get("ytdlp") or {}
    folder = Path(record.get("dir") or "")
    if not record.get("version") or not (folder / "yt_dlp").is_dir():
        return None
    return record


def activate_ytdlp():
    """Put our newer yt-dlp first on sys.path. Only helps while yt_dlp is not imported yet."""
    record = _ytdlp_record()
    if not record:
        return ""
    if not newer(record["version"], bundled_ytdlp_version()):
        return ""
    folder = str(Path(record["dir"]))
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return record["version"]


def active_ytdlp_version():
    module = sys.modules.get("yt_dlp")
    if module is not None:
        try:
            return module.version.__version__
        except Exception:
            pass
    record = _ytdlp_record()
    bundled = bundled_ytdlp_version()
    if record and newer(record["version"], bundled) and str(Path(record["dir"])) in sys.path:
        return record["version"]
    return bundled


def installed_ytdlp_version():
    """What the next launch will use."""
    record = _ytdlp_record()
    bundled = bundled_ytdlp_version()
    if record and newer(record["version"], bundled):
        return record["version"]
    return bundled


def _pick_wheel(release):
    for item in release.get("urls") or []:
        name = item.get("filename") or ""
        if item.get("packagetype") == "bdist_wheel" and name.endswith("-py3-none-any.whl"):
            return item
    return None


def check_ytdlp():
    """Latest yt-dlp on PyPI and the solver version it asks for."""
    data = fetch_json("https://pypi.org/pypi/yt-dlp/json")
    latest = (data.get("info") or {}).get("version") or ""
    ejs = ""
    for line in (data.get("info") or {}).get("requires_dist") or []:
        match = re.match(r"\s*yt-dlp-ejs\s*==\s*([\w.]+)", line)
        if match:
            ejs = match.group(1)
            break
    return {
        "latest": latest,
        "ejs": ejs,
        "current": installed_ytdlp_version(),
        "newer": bool(latest) and newer(latest, installed_ytdlp_version()),
        "wheel": _pick_wheel(data),
    }


def _ejs_wheel(version):
    url = f"https://pypi.org/pypi/yt-dlp-ejs/{version}/json" if version else "https://pypi.org/pypi/yt-dlp-ejs/json"
    data = fetch_json(url)
    return (data.get("info") or {}).get("version") or version, _pick_wheel(data)


def _download_wheel(wheel):
    if not wheel:
        raise ValueError("на PyPI нет подходящего файла")
    data = fetch(wheel["url"], timeout=60)
    want = ((wheel.get("digests") or {}).get("sha256") or "").lower()
    if not want or hashlib.sha256(data).hexdigest() != want:
        raise ValueError(f"{wheel.get('filename')}: контрольная сумма не сходится")
    return data


def _extract_wheel(data, folder):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for member in archive.namelist():
            target = (folder / member).resolve()
            if not str(target).startswith(str(folder.resolve()) + os.sep):
                raise ValueError("в архиве странные пути")
        archive.extractall(folder)


_YTDLP_CHECK = """
import sys
from pathlib import Path
folder = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(folder))
import yt_dlp, yt_dlp_ejs
for module in (yt_dlp, yt_dlp_ejs):
    if folder not in Path(module.__file__).resolve().parents:
        raise SystemExit("взят не тот " + module.__name__ + ": " + module.__file__)
print(yt_dlp.version.__version__)
"""


def _verify_ytdlp(folder, version):
    """Import the new yt-dlp in a separate process: a broken download never reaches the program.
    The built app has no separate python, so it runs itself through its --dj-worker entry,
    which every Taggo build has: it runs a given script and exits."""
    folder = Path(folder)
    got_file = _version_in_file(folder / "yt_dlp" / "version.py")
    # PyPI says 2026.12.6, yt-dlp itself says 2026.12.06: compare as numbers
    if version_tuple(got_file) != version_tuple(version) or not (folder / "yt_dlp_ejs").is_dir():
        raise ValueError(f"новый yt-dlp собран не полностью ({got_file or '?'} вместо {version})")
    script = folder.parent / (folder.name + "-check.py")
    script.write_text(_YTDLP_CHECK, encoding="utf-8")
    try:
        if can_run_python():
            command = [sys.executable, "-I", str(script), str(folder)]
        else:
            command = [sys.executable, "--dj-worker", str(script), str(folder)]
        extra = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW
        result = subprocess.run(command, capture_output=True, text=True, timeout=180,
                                stdin=subprocess.DEVNULL, **extra)
    finally:
        try:
            script.unlink()
        except OSError:
            pass
    got = ((result.stdout or "").strip().splitlines() or [""])[-1].strip()
    if result.returncode != 0 or version_tuple(got) != version_tuple(version):
        raise ValueError("новый yt-dlp не запускается: " + ((result.stderr or got).strip().splitlines() or ["?"])[-1])


def _version_in_file(path):
    try:
        match = re.search(r"""__version__\s*=\s*['"]([^'"]+)""", Path(path).read_text(encoding="utf-8"))
        return match.group(1) if match else ""
    except OSError:
        return ""


_YTDLP_INSTALL = threading.Lock()


def install_ytdlp(info=None):
    """Download and set up the newest yt-dlp with its solver. Returns the version, or "" if nothing to do."""
    # the daily check and a failed download may both decide to update at the same moment
    with _YTDLP_INSTALL:
        return _install_ytdlp(info)


def _install_ytdlp(info):
    info = info or check_ytdlp()
    if not info.get("newer"):
        return ""
    version = info["latest"]
    if not newer(version, installed_ytdlp_version()):
        return ""  # someone else installed it while we waited
    ejs_version, ejs_wheel = _ejs_wheel(info.get("ejs"))
    main_data = _download_wheel(info.get("wheel"))
    ejs_data = _download_wheel(ejs_wheel)
    root = updates_dir() / "ytdlp"
    root.mkdir(parents=True, exist_ok=True)
    final = root / version
    temp = root / (version + ".partial")
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True)
    try:
        _extract_wheel(main_data, temp)
        _extract_wheel(ejs_data, temp)
        _verify_ytdlp(temp, version)
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    shutil.rmtree(final, ignore_errors=True)
    os.replace(temp, final)
    state = load_state()
    previous = state.get("ytdlp") or {}
    state["ytdlp"] = {"version": version, "ejs": ejs_version, "dir": str(final), "installed": int(time.time())}
    if previous.get("dir") and previous.get("dir") != str(final):
        state["ytdlp_previous"] = previous
    save_state(state)
    _prune(root, keep={str(final), (state.get("ytdlp_previous") or {}).get("dir", "")})
    log(f"yt-dlp {version} (решатель {ejs_version}) установлен")
    return version


def rollback_ytdlp():
    state = load_state()
    previous = state.pop("ytdlp_previous", None)
    if previous and Path(previous.get("dir") or "").is_dir():
        state["ytdlp"] = previous
    else:
        state.pop("ytdlp", None)
    save_state(state)
    log("yt-dlp: откат на предыдущую версию")


def _prune(root, keep):
    try:
        for entry in root.iterdir():
            if entry.is_dir() and str(entry) not in keep:
                shutil.rmtree(entry, ignore_errors=True)
    except Exception:
        pass


# ---------------------------------------------------------------- level 2: the program's code

def manifest_url():
    custom = os.environ.get("MUSICTAGGER_UPDATE_URL")
    if custom:
        return custom
    if UPDATE_REPO:
        return f"https://github.com/{UPDATE_REPO}/releases/latest/download/manifest.json"
    return ""


def release_page():
    return f"https://github.com/{UPDATE_REPO}/releases/latest" if UPDATE_REPO else ""


def _public_key():
    from Cryptodome.PublicKey import ECC
    return ECC.import_key(PUBLIC_KEY_PEM)


def verify_signature(data, signature):
    from Cryptodome.Signature import eddsa
    import base64
    raw = base64.b64decode(signature.strip())
    eddsa.new(_public_key(), "rfc8032").verify(data, raw)  # raises ValueError when it does not match


def _fetch_signed(url):
    body = fetch(url, timeout=20, limit=1024 * 1024)
    signature = fetch(url + ".sig", timeout=20, limit=4096).decode("ascii", "replace")
    return body, signature


def _release_manifest_url(body):
    """The manifest of the exact release an (unchecked) manifest names, or ''."""
    if not UPDATE_REPO or os.environ.get("MUSICTAGGER_UPDATE_URL"):
        return ""
    try:
        version = str(json.loads(body.decode("utf-8")).get("version") or "")
    except Exception:
        return ""
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        return ""
    return f"https://github.com/{UPDATE_REPO}/releases/download/v{version}/manifest.json"


def check_code():
    """Read and check the signed manifest. Returns a dict with "status":
    "newer" (code update), "app" (needs a whole new app), "same", or "off" (not set up)."""
    url = manifest_url()
    if not url:
        return {"status": "off", "reason": "репозиторий обновлений ещё не подключён"}
    body, signature = _fetch_signed(url)
    try:
        verify_signature(body, signature)
    except Exception:
        # for a few minutes after a release GitHub's 'latest' links may serve the new manifest with the old
        # signature (or the other way round): take both again from that exact release, still checked
        exact = _release_manifest_url(body)
        if not exact or exact == url:
            raise ValueError("подпись обновления не сходится, ставить не буду")
        log(f"подпись по ссылке latest не сошлась, беру манифест прямо из релиза: {exact}")
        url = exact
        try:
            body, signature = _fetch_signed(url)
            verify_signature(body, signature)
        except Exception:
            raise ValueError("подпись обновления не сходится, ставить не буду")
    manifest = json.loads(body.decode("utf-8"))
    manifest["_url"] = url
    version = str(manifest.get("version") or "")
    state = load_state()
    have = APP_VERSION
    staged = (state.get("code") or {}).get("version") or ""
    if staged and newer(staged, have) and int((state.get("code") or {}).get("runtime") or 0) == RUNTIME:
        have = staged
    result = {"manifest": manifest, "version": version, "current": APP_VERSION, "staged": staged if have == staged else ""}
    if not version or not newer(version, have):
        result["status"] = "same"
    elif not for_this_system(manifest):
        # a fix for the other system only: skipped here, and safe to skip, since every update carries
        # the whole code and the next one for this system brings this fix along
        result["status"] = "same"
        result["reason"] = f"версия {version} только для другой системы"
    elif manifest_runtime(manifest) != RUNTIME:
        result["status"] = "app"
    elif version in (state.get("bad_code") or []):
        result["status"] = "same"
        result["reason"] = f"версия {version} у тебя уже не запустилась"
    elif not code_updates_enabled():
        result["status"] = "dev"
    else:
        result["status"] = "newer"
    return result


def manifest_runtime(manifest):
    """The runtime a manifest's code needs on this system: "runtimes" per system (1.0.8 and newer),
    else the single "runtime" every release has."""
    own = (manifest.get("runtimes") or {}).get(sys.platform)
    return int(own if own is not None else manifest.get("runtime") or 0)


def for_this_system(manifest):
    """A manifest may name the systems it is for ("platforms": ["darwin"] or ["win32"]); none named = all."""
    systems = manifest.get("platforms")
    return not systems or sys.platform in systems


def install_code(manifest, progress=None):
    """Download, check and stage the code from a signed manifest; it starts on the next launch."""
    code = manifest.get("code") or {}
    version = str(manifest.get("version") or "")
    if not version or not code.get("url") or not code.get("sha256"):
        raise ValueError("в описании обновления не хватает данных")
    if manifest_runtime(manifest) != RUNTIME:
        raise ValueError("эта версия требует новую сборку программы")
    url = urllib.parse.urljoin(manifest.get("_url") or manifest_url(), code["url"])
    data = fetch(url, timeout=60, limit=100 * 1024 * 1024, progress=progress)
    if hashlib.sha256(data).hexdigest() != str(code["sha256"]).lower():
        raise ValueError("архив обновления повреждён (контрольная сумма не сходится)")
    root = updates_dir() / "code"
    root.mkdir(parents=True, exist_ok=True)
    final = root / version
    temp = root / (version + ".partial")
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True)
    try:
        _extract_wheel(data, temp)
        for needed in ("main.py", "updater.py"):
            if not (temp / needed).is_file():
                raise ValueError(f"в архиве нет {needed}")
        if can_run_python():
            subprocess.run([sys.executable, "-I", "-m", "py_compile", str(temp / "main.py"), str(temp / "updater.py")],
                           check=True, capture_output=True, timeout=120)
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    shutil.rmtree(final, ignore_errors=True)
    os.replace(temp, final)
    state = load_state()
    previous = state.get("code") or {}
    state["code"] = {
        "version": version,
        "runtime": RUNTIME,
        "dir": str(final),
        "notes": manifest.get("notes") or "",
        "installed": int(time.time()),
    }
    state["starting"] = 0
    if previous.get("dir") and previous.get("dir") != str(final):
        state["code_previous"] = previous
    save_state(state)
    _prune(root, keep={str(final), (state.get("code_previous") or {}).get("dir", "")})
    log(f"код {version} подготовлен, запустится при следующем старте")
    return version


# ---------------------------------------------------------------- level 3: the whole program

def app_package(manifest):
    """The new build for this system from a signed manifest ("app": {"darwin": {url, sha256, size}, ...}), or None."""
    entry = (manifest.get("app") or {}).get(sys.platform) or {}
    return entry if entry.get("url") and entry.get("sha256") else None


def _mac_bundle():
    """/…/Taggo.app of the running program, or None."""
    exe = Path(sys.executable).resolve()
    bundle = exe.parents[2] if len(exe.parents) > 2 else None
    return bundle if bundle is not None and bundle.suffix == ".app" else None


def can_replace_app():
    """("", True) when this copy can swap itself for a new build, else (why not, False)."""
    if not getattr(sys, "frozen", False):
        return "это рабочая копия из папки проекта", False
    if sys.platform == "darwin":
        bundle = _mac_bundle()
        if bundle is None:
            return "не нашёл Taggo.app", False
        if "AppTranslocation" in str(bundle):
            return "программа запущена не из «Программ»: перетащи Taggo.app в «Программы»", False
        if not os.access(bundle.parent, os.W_OK) or not os.access(bundle, os.W_OK):
            return f"нет прав на запись в {bundle.parent}", False
        return "", True
    if sys.platform == "win32":
        folder = Path(sys.executable).resolve().parent
        if not any(folder.glob("unins*.exe")):
            return "программа распакована из архива, а не установлена: поставь новую версию установщиком", False
        return "", True
    return "эта система не поддерживается", False


def _download_to(url, target, sha256, limit, progress=None):
    """Stream a URL into a file, checking its size and checksum on the way."""
    digest = hashlib.sha256()
    if url.startswith("file://"):
        source = Path(urllib.parse.unquote(urllib.parse.urlparse(url).path))
        shutil.copyfile(source, target)
        digest.update(target.read_bytes())
    else:
        if not url.startswith("https://"):
            raise ValueError("обновления берутся только по https")
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        with urllib.request.urlopen(request, timeout=60, context=_ssl_context()) as response, open(target, "wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            got = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                got += len(chunk)
                if got > limit:
                    raise ValueError("файл обновления слишком большой")
                digest.update(chunk)
                out.write(chunk)
                if progress:
                    try:
                        progress(got, total)
                    except Exception:
                        pass
    if digest.hexdigest() != str(sha256).lower():
        raise ValueError("скачанная программа повреждена (контрольная сумма не сходится)")


def prepare_app(manifest, progress=None):
    """Download and check the new build; returns the folder it waits in. Nothing is replaced yet."""
    package = app_package(manifest)
    version = str(manifest.get("version") or "")
    if not package or not version:
        raise ValueError("в описании обновления нет сборки для этой системы")
    why, ok = can_replace_app()
    if not ok:
        raise ValueError(why)
    root = updates_dir() / "app"
    root.mkdir(parents=True, exist_ok=True)
    _prune(root, keep=set())
    folder = root / version
    folder.mkdir(parents=True)
    url = urllib.parse.urljoin(manifest.get("_url") or manifest_url(), package["url"])
    name = Path(urllib.parse.urlparse(url).path).name or "download"
    target = folder / name
    try:
        _download_to(url, target, package["sha256"], 1024 * 1024 * 1024, progress)
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/ditto", "-x", "-k", str(target), str(folder / "unpacked")], check=True,
                           capture_output=True, timeout=600)
            target.unlink()
            apps = list((folder / "unpacked").glob("*.app"))
            if len(apps) != 1:
                raise ValueError("в архиве нет Taggo.app")
            import plistlib
            info = plistlib.loads((apps[0] / "Contents" / "Info.plist").read_bytes())
            if str(info.get("CFBundleShortVersionString")) != version:
                raise ValueError(f"в архиве версия {info.get('CFBundleShortVersionString')}, а ждали {version}")
            check = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(apps[0])],
                                   capture_output=True, text=True, timeout=600)
            if check.returncode != 0:
                raise ValueError("подпись новой сборки не сходится: " + (check.stderr or "").strip()[:200])
            staged = apps[0]
        else:
            staged = target
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    update_state(app={"version": version, "path": str(staged), "prepared": int(time.time())})
    log(f"сборка {version} скачана и проверена: {staged}")
    return str(staged)


def _ps_quote(text):
    return "'" + str(text).replace("'", "''") + "'"


def replace_app_command(staged, pid=None, relaunch=True, trash=None):
    """The command that, once this program has quit, puts the new build in place and starts it.
    Mac: the old Taggo.app goes to the Trash (and comes back if the copy fails).
    Windows: the new installer runs silently over the installed copy."""
    pid = int(pid or os.getpid())
    logfile = updates_dir() / "updates.log"
    if sys.platform == "darwin":
        import shlex
        bundle = _mac_bundle()
        trash = Path(trash) if trash else Path.home() / ".Trash"
        old = trash / f"Taggo {APP_VERSION}.app"
        q = shlex.quote
        script = f"""
log() {{ echo "$(date '+%Y-%m-%d %H:%M:%S') $1" >> {q(str(logfile))}; }}
while kill -0 {pid} 2>/dev/null; do sleep 0.3; done
old={q(str(old))}
[ -e "$old" ] && old="${{old%.app}} $(date +%s).app"
if ! mv {q(str(bundle))} "$old"; then log "замена программы: не смог убрать старую"; {"open " + q(str(bundle)) if relaunch else "true"}; exit 1; fi
if ditto {q(str(staged))} {q(str(bundle))}; then
  log "программа заменена, старая в Корзине: $old"
  rm -rf {q(str(Path(staged).parent.parent))}
else
  rm -rf {q(str(bundle))}; mv "$old" {q(str(bundle))}
  log "замена программы не удалась, вернул старую"
fi
{"open " + q(str(bundle)) if relaunch else "true"}
"""
        return ["/bin/bash", "-c", script]
    if sys.platform == "win32":
        exe = Path(sys.executable).resolve()
        script = (
            f"try {{ Wait-Process -Id {pid} -ErrorAction SilentlyContinue }} catch {{}}; "
            f"$p = Start-Process -FilePath {_ps_quote(staged)} -ArgumentList '/SILENT','/SUPPRESSMSGBOXES','/NORESTART' -Wait -PassThru; "
            f"Add-Content -Encoding UTF8 -Path {_ps_quote(logfile)} -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' установщик закончил с кодом ' + $p.ExitCode); "
            + (f"Start-Process -FilePath {_ps_quote(exe)}" if relaunch else "")
        )
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", script]
    raise ValueError("эта система не поддерживается")


def _code_to_start(state):
    code = state.get("code") or {}
    if not code.get("version"):
        return None
    if int(code.get("runtime") or 0) != RUNTIME or not newer(code["version"], APP_VERSION):
        return None
    if code["version"] in (state.get("bad_code") or []):
        return None
    main_file = Path(code.get("dir") or "") / "main.py"
    return main_file if main_file.is_file() else None


def _give_up_on(state, version, why):
    bad = list(state.get("bad_code") or [])
    if version not in bad:
        bad.append(version)
    state["bad_code"] = bad
    state["starting"] = 0
    state["fallback_notice"] = {"version": version, "why": why}
    previous = state.pop("code_previous", None)
    if previous and previous.get("version") not in bad and Path(previous.get("dir") or "").is_dir():
        state["code"] = previous
    else:
        state.pop("code", None)
    save_state(state)
    log(f"код {version} не запустился ({why}), откат")


def boot(entry_file):
    """Called first thing by the main.py inside the app. Starts the staged newer code if there is one
    (that call never returns: the program runs and exits inside it); otherwise just returns."""
    try:
        activate_ytdlp()
    except Exception:
        pass
    os.environ.setdefault("MUSICTAGGER_ENTRY", str(Path(entry_file).resolve()))
    if os.environ.get("MUSICTAGGER_CODE_ACTIVE") or not code_updates_enabled():
        return
    try:
        state = load_state()
        main_file = _code_to_start(state)
        if main_file is None:
            return
        version = state["code"]["version"]
        if int(state.get("starting") or 0) >= KEEP_FAILED_STARTS:
            _give_up_on(state, version, "падала при запуске")
            return boot(entry_file)  # maybe the previous update is still fine
        state["starting"] = int(state.get("starting") or 0) + 1
        save_state(state)
    except Exception:
        log("boot: " + traceback.format_exc())
        return
    folder = str(main_file.parent)
    saved_path = list(sys.path)
    os.environ["MUSICTAGGER_CODE_ACTIVE"] = version
    for name in ("updater", "dj_worker"):
        sys.modules.pop(name, None)
    sys.path.insert(0, folder)
    try:
        runpy.run_path(str(main_file), run_name="__main__")
    except SystemExit:
        raise
    except Exception:
        log(f"код {version} упал при запуске:\n" + traceback.format_exc())
        os.environ.pop("MUSICTAGGER_CODE_ACTIVE", None)
        sys.path[:] = saved_path
        sys.modules.pop("updater", None)
        try:
            _give_up_on(load_state(), version, "ошибка при запуске")
        except Exception:
            pass
        return  # the app's own code carries on
    sys.exit(0)


def mark_started():
    """The window has been up for a while: the running code works, forget the start counter."""
    try:
        state = load_state()
        if state.get("starting"):
            state["starting"] = 0
            save_state(state)
    except Exception:
        pass


def take_fallback_notice():
    try:
        state = load_state()
        notice = state.pop("fallback_notice", None)
        if notice:
            save_state(state)
        return notice
    except Exception:
        return None


def restart_command():
    """How to start the program again after an update."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    entry = os.environ.get("MUSICTAGGER_ENTRY") or str(Path(__file__).with_name("main.py"))
    return [sys.executable, entry]


def check_due(state=None):
    state = load_state() if state is None else state
    return time.time() - float(state.get("last_check") or 0) >= CHECK_EVERY


def note_checked():
    update_state(last_check=int(time.time()))


# ---------------------------------------------------------------- user data next to the code

def data_dir():
    folder = home()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return folder
