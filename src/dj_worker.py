"""DJ mode analysis in its own process: key (Camelot) and BPM for each file given on the command line.

Prints one JSON line per file: {"path", "camelot", "key", "bpm", "strength", "error"}.
Run as a separate process so several files are analysed at once without sharing essentia between threads.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# a worker of a windowed program has no console: its ffmpeg/deno must not open one each
QUIET = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW
ESSENTIA_JS = Path(__file__).with_name("essentia_js")

CAMELOT_MINOR = {8: "1A", 3: "2A", 10: "3A", 5: "4A", 0: "5A", 7: "6A",
                 2: "7A", 9: "8A", 4: "9A", 11: "10A", 6: "11A", 1: "12A"}
CAMELOT_MAJOR = {11: "1B", 6: "2B", 1: "3B", 8: "4B", 3: "5B", 10: "6B",
                 5: "7B", 0: "8B", 7: "9B", 2: "10B", 9: "11B", 4: "12B"}
PITCH_CLASS = {"C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3, "E": 4, "F": 5, "F#": 6, "GB": 6,
               "G": 7, "G#": 8, "AB": 8, "A": 9, "A#": 10, "BB": 10, "B": 11}
ANALYSIS_SECONDS = 600


def camelot_key(note, scale):
    pitch = PITCH_CLASS.get(str(note or "").strip().upper())
    if pitch is None:
        return ""
    table = CAMELOT_MINOR if str(scale).lower().startswith("min") else CAMELOT_MAJOR
    return table[pitch]


def load_essentia():
    import numpy
    import essentia
    essentia.log.infoActive = False
    essentia.log.warningActive = False
    import essentia.standard as estd
    return numpy, estd


def analyze(path, ffmpeg, numpy, estd):
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-t", str(ANALYSIS_SECONDS), "-i", str(path),
         "-ac", "1", "-ar", "44100", "-f", "f32le", "-"],
        capture_output=True, **QUIET,
    )
    audio = numpy.frombuffer(result.stdout or b"", dtype=numpy.float32).copy()
    if audio.size < 44100 * 5:
        raise RuntimeError("не смог прочитать звук")
    note, scale, strength = estd.KeyExtractor(profileType="edmm")(audio)  # best of 11 profiles on a 15-track rap check (2026-12-07)
    bpm = estd.RhythmExtractor2013(method="multifeature")(audio)[0]
    return {
        "camelot": camelot_key(note, scale),
        "key": f"{note}{'m' if str(scale).startswith('min') else ''}",
        "bpm": float(bpm or 0),
        "strength": float(strength or 0),
    }


def deno_path(ffmpeg):
    found = os.environ.get("MUSICTAGGER_DENO") or ""
    if found and os.path.isfile(found):
        return found
    for name in ("deno.exe", "deno") if sys.platform == "win32" else ("deno",):
        beside = Path(ffmpeg).with_name(name)  # the app keeps ffmpeg and deno in one folder
        if beside.is_file():
            return str(beside)
    return shutil.which("deno") or ""


def essentia_js_ready(ffmpeg):
    return (ESSENTIA_JS / "analyze.js").is_file() and bool(deno_path(ffmpeg))


class EssentiaJS:
    """The same essentia compiled to WebAssembly, run by deno: for systems without native essentia (Windows)."""

    def __init__(self, ffmpeg):
        self.ffmpeg = ffmpeg
        self.folder = tempfile.mkdtemp(prefix="taggo-dj-")
        env = dict(os.environ, DENO_NO_UPDATE_CHECK="1", DENO_NO_PROMPT="1")
        self.proc = subprocess.Popen(
            [deno_path(ffmpeg), "run", "--quiet", "--no-prompt", f"--allow-read={ESSENTIA_JS},{self.folder}",
             str(ESSENTIA_JS / "analyze.js")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", env=env, **QUIET,
        )

    def analyze(self, path):
        raw = os.path.join(self.folder, "audio.f32")
        result = subprocess.run(
            [self.ffmpeg, "-nostdin", "-v", "error", "-t", str(ANALYSIS_SECONDS), "-i", str(path),
             "-ac", "1", "-ar", "44100", "-f", "f32le", "-y", raw],
            capture_output=True, **QUIET,
        )
        try:
            if result.returncode != 0 or not os.path.isfile(raw) or os.path.getsize(raw) < 44100 * 5 * 4:
                raise RuntimeError("не смог прочитать звук")
            self.proc.stdin.write(json.dumps({"raw": raw}) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        finally:
            try:
                os.remove(raw)
            except OSError:
                pass
        if not line:
            raise RuntimeError("анализатор essentia.js не ответил")
        reply = json.loads(line)
        if reply.get("error"):
            raise RuntimeError(reply["error"])
        return {
            "camelot": camelot_key(reply.get("key"), reply.get("scale")),
            "key": f"{reply.get('key')}{'m' if str(reply.get('scale')).startswith('min') else ''}",
            "bpm": float(reply.get("bpm") or 0),
            "strength": float(reply.get("strength") or 0),
        }

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.folder, ignore_errors=True)


def main(argv):
    ffmpeg, paths = argv[0], argv[1:]
    try:
        numpy, estd = load_essentia()
        analyse = lambda path: analyze(path, ffmpeg, numpy, estd)  # noqa: E731
        finish = lambda: None  # noqa: E731
    except Exception:
        if not essentia_js_ready(ffmpeg):
            for path in paths:
                print(json.dumps({"path": path, "error": "нет анализатора: ни essentia, ни deno с essentia.js"}), flush=True)
            return
        engine = EssentiaJS(ffmpeg)
        analyse, finish = engine.analyze, engine.close
    try:
        for path in paths:
            try:
                row = analyse(path)
                row["path"] = path
            except Exception as exc:
                row = {"path": path, "error": str(exc) or exc.__class__.__name__}
            print(json.dumps(row), flush=True)  # ASCII only: the reading side may not use UTF-8 (Windows)
    finally:
        finish()


if __name__ == "__main__":
    main(sys.argv[1:])
