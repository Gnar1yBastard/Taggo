"""DJ mode (key and BPM) and writing tags into files."""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
from pathlib import Path

from mutagen import File as MutagenFile
from mutagen.id3 import (
    COMM,
    ID3,
    ID3NoHeaderError,
    TALB,
    TBPM,
    TCOM,
    TCMP,
    TCON,
    TCOP,
    TDRC,
    TEXT,
    TIT1,
    TIT2,
    TIT3,
    TKEY,
    TLAN,
    TPE1,
    TPE2,
    TPOS,
    TPUB,
    TRCK,
    TSRC,
    TXXX,
    USLT,
)
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm

from taggo_base import (
    EXTRA_FIELDS, http_json, log_problem, MP4_SUFFIXES, tool_path,
)
from taggo_text import (
    artist_overlaps, base_title, credit_people, ID3_FRAME_ID, main_credit, plain, split_slash, titles_match,
    VA_NAMES,
)
from taggo_media import (
    atom_is_junk, save_id3, square_cover_bytes,
)


def deezer_bpm(artist, title):
    """Second opinion on tempo: Deezer's public API has a bpm for part of its catalog (0 = unknown)."""
    if not (title or "").strip():
        return 0.0
    query = " ".join(part for part in (main_credit(artist) or artist, base_title(title)) if part)
    try:
        payload = http_json("https://api.deezer.com/search?" + urllib.parse.urlencode({"q": query, "limit": 5}))
    except Exception:
        return 0.0
    for item in payload.get("data") or []:
        found_artist = ((item.get("artist") or {}).get("name")) or ""
        if not titles_match(title, item.get("title") or ""):
            continue
        if artist and not artist_overlaps(artist, found_artist):
            continue
        try:
            track = http_json("https://api.deezer.com/track/%s" % int(item.get("id")))
            return float(track.get("bpm") or 0)
        except Exception:
            return 0.0
    return 0.0


DJ_WORKERS = 4


def analyze_many(paths, on_done=None, workers=DJ_WORKERS):
    """Key and BPM for many files: split over a few worker processes (dj_worker.py), one essentia each."""
    paths = [str(path) for path in paths]
    if not paths:
        return {}
    ffmpeg = tool_path("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("поставь ffmpeg командой: brew install ffmpeg")
    script = str(Path(__file__).with_name("dj_worker.py"))
    count = max(1, min(int(workers), len(paths)))
    chunks = [paths[i::count] for i in range(count)]
    results = {}
    lock = threading.Lock()

    def run_chunk(chunk):
        command = [sys.executable, "--dj-worker", script] if getattr(sys, "frozen", False) else [sys.executable, script]
        proc = subprocess.Popen(
            [*command, ffmpeg, *chunk],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            env=dict(os.environ, MUSICTAGGER_DENO=tool_path("deno") or ""),
        )
        for line in proc.stdout:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            with lock:
                results[row.get("path")] = row
                done = len(results)
            if on_done:
                on_done(done, len(paths))
        proc.wait()

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=count) as pool:
        list(pool.map(run_chunk, chunks))
    for path in paths:
        results.setdefault(path, {"path": path, "error": "анализ не ответил"})
    return results


def bpm_disagrees(ours, theirs):
    """True when two tempos are not the same beat: off by more than 3% even after halving/doubling."""
    if not ours or not theirs:
        return False
    return abs(ours - theirs) / theirs > 0.03


MODE_MARK_FILE = ".musictagger-mode"


TAG_MODE_KEYS = ("album", "playlist", "mix", "dj")


def remember_folder_mode(folder, mode):
    """The mode a folder was downloaded with, so "Найти теги" later opens on the same one."""
    if mode not in TAG_MODE_KEYS:
        return
    try:
        (Path(folder) / MODE_MARK_FILE).write_text(mode, encoding="utf-8")
    except Exception:
        pass


def folder_mode(folder):
    try:
        mode = (Path(folder) / MODE_MARK_FILE).read_text(encoding="utf-8").strip()
    except Exception:
        return ""
    return mode if mode in TAG_MODE_KEYS else ""


def write_key_bpm(path: Path, camelot, bpm, genre=""):
    """DJ mode on tracks that already have their tags: adds key (Camelot) and BPM, and the genre only if the
    file has none. Touches nothing else."""
    suffix = path.suffix.lower()
    tempo = int(round(bpm)) if bpm else 0
    if suffix in MP4_SUFFIXES:
        audio = MP4(str(path))
        if audio.tags is None:
            audio.add_tags()
        if camelot:
            audio["----:com.apple.iTunes:KEY"] = [MP4FreeForm(camelot.encode("utf-8"))]
        if tempo:
            audio["tmpo"] = [tempo]
        if genre and not any(str(value).strip() for value in audio.tags.get("\xa9gen") or []):
            audio["\xa9gen"] = [genre]
        audio.save()
        return
    if suffix == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        if genre and not any(str(value).strip() for frame in tags.getall("TCON") for value in frame.text):
            tags.setall("TCON", [TCON(encoding=3, text=genre)])
        if camelot:
            tags.setall("TKEY", [TKEY(encoding=3, text=camelot)])
        if tempo:
            tags.setall("TBPM", [TBPM(encoding=3, text=str(tempo))])
        save_id3(tags, path)
        return
    audio = MutagenFile(str(path), easy=True)
    if audio is None:
        raise RuntimeError("этот формат нельзя записать")
    if tempo:
        try:
            audio["bpm"] = str(tempo)
        except Exception as exc:
            log_problem("запись BPM", exc)
    if camelot:
        try:
            audio["initialkey"] = camelot
        except Exception as exc:
            log_problem("запись тональности", exc)
    if genre and not str((audio.get("genre") or [""])[0]).strip():
        try:
            audio["genre"] = genre
        except Exception as exc:
            log_problem("запись жанра", exc)
    audio.save()


def write_dj_tags(path: Path, title, artist, camelot, bpm, square=False, number=0, total=0, genre=""):
    """DJ mode keeps only title, artist, genre, track number, cover, key (Camelot) and BPM; everything else is
    removed. The genre is there for rekordbox's Genre column."""
    suffix = path.suffix.lower()
    tempo = int(round(bpm)) if bpm else 0
    number = int(number or 0)
    total = int(total or 0) if int(total or 0) >= number else 0
    if suffix in MP4_SUFFIXES:
        audio = MP4(str(path))
        if audio.tags is None:
            audio.add_tags()
        cover = list(audio.tags.get("covr") or [])
        if square and cover:
            cut = square_cover_bytes(bytes(cover[0]))
            if cut and cut != bytes(cover[0]):
                cover = [MP4Cover(cut, imageformat=MP4Cover.FORMAT_JPEG)]
        audio.tags.clear()
        if title:
            audio["\xa9nam"] = [title]
        if artist:
            audio["\xa9ART"] = [artist]
        if genre:
            audio["\xa9gen"] = [genre]
        if number:
            audio["trkn"] = [(number, total)]
        if cover:
            audio["covr"] = cover
        if camelot:
            audio["----:com.apple.iTunes:KEY"] = [MP4FreeForm(camelot.encode("utf-8"))]
        if tempo:
            audio["tmpo"] = [tempo]
        audio.save()
        return
    if suffix == ".mp3":
        try:
            old = ID3(path)
            pictures = old.getall("APIC")
        except ID3NoHeaderError:
            pictures = []
        tags = ID3()
        if title:
            tags.add(TIT2(encoding=3, text=title))
        if artist:
            tags.add(TPE1(encoding=3, text=artist))
        if genre:
            tags.add(TCON(encoding=3, text=genre))
        if number:
            tags.add(TRCK(encoding=3, text=f"{number}/{total}" if total else str(number)))
        if camelot:
            tags.add(TKEY(encoding=3, text=camelot))
        if tempo:
            tags.add(TBPM(encoding=3, text=str(tempo)))
        for picture in pictures:
            tags.add(picture)
        save_id3(tags, path)
        return
    audio = MutagenFile(str(path), easy=True)
    if audio is None:
        raise RuntimeError("этот формат нельзя записать")
    for key in list(audio.keys()):
        del audio[key]
    if title:
        audio["title"] = title
    if artist:
        audio["artist"] = artist
    if genre:
        audio["genre"] = genre
    if number:
        audio["tracknumber"] = f"{number}/{total}" if total else str(number)
    if tempo:
        audio["bpm"] = str(tempo)
    audio.save()
    if camelot:
        raw = MutagenFile(str(path))
        try:
            raw["INITIALKEY"] = camelot
            raw["KEY"] = camelot
            raw.save()
        except Exception as exc:
            log_problem("запись тональности (KEY/INITIALKEY)", exc)


ARTISTS_ATOM = "----:com.apple.iTunes:ARTISTS"


def write_credit_tags(path: Path, artist, album_artist):
    """ARTISTS: every artist of the track on its own, the way MusicBrainz Picard writes it, so Plex, Jellyfin,
    Navidrome, foobar2000, MusicBee or Symfonium put the track on each artist's page, like Spotify. Music and
    rekordbox do not read it: there the one line ARTIST stays as it is.
    The compilation flag (cpil, TCMP, COMPILATION) only when the album artist is Various Artists: the source
    said so or it was typed in by hand. An empty album artist leaves the flag alone: a compilation bought in
    iTunes may carry it with no album artist at all."""
    many = credit_people(artist) if artist else []
    compilation = plain(album_artist) in VA_NAMES if (album_artist or "").strip() else None
    suffix = path.suffix.lower()
    if suffix in MP4_SUFFIXES:
        audio = MP4(str(path))
        if audio.tags is None:
            audio.add_tags()
        if many:
            audio[ARTISTS_ATOM] = [MP4FreeForm(name.encode("utf-8")) for name in many]
        elif ARTISTS_ATOM in audio:
            del audio[ARTISTS_ATOM]
        if compilation:
            audio["cpil"] = True
        elif compilation is False and "cpil" in audio:
            del audio["cpil"]
        audio.save()
        return
    if suffix == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.delall("TXXX:ARTISTS")
        if many:
            tags.add(TXXX(encoding=3, desc="ARTISTS", text=many))  # ID3 v2.3 joins them with '/', as Picard does
        if compilation:
            tags.delall("TCMP")
            tags.add(TCMP(encoding=3, text="1"))
        elif compilation is False:
            tags.delall("TCMP")
        save_id3(tags, path)
        return
    audio = MutagenFile(str(path))
    if audio is None or audio.tags is None or isinstance(audio.tags, ID3):
        return  # WAV / AIFF: ARTIST is enough
    try:
        if many:
            audio["ARTISTS"] = many
        elif "ARTISTS" in audio:
            del audio["ARTISTS"]
        if compilation:
            audio["COMPILATION"] = ["1"]
        elif compilation is False and "COMPILATION" in audio:
            del audio["COMPILATION"]
        audio.save()
    except Exception as exc:
        log_problem("запись ARTISTS / сборника", exc)


def write_lyrics(path: Path, text: str):
    text = (text or "").strip()
    suffix = path.suffix.lower()
    if suffix in MP4_SUFFIXES:
        audio = MP4(str(path))
        if audio.tags is None:
            audio.add_tags()
        if text:
            audio["\xa9lyr"] = [text]
        elif "\xa9lyr" in audio:
            del audio["\xa9lyr"]
        audio.save()
        return
    if suffix == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.delall("USLT")
        if text:
            tags.add(USLT(encoding=3, lang="eng", desc="", text=text))
        save_id3(tags, path)
        return
    audio = MutagenFile(str(path), easy=True)
    if audio is None:
        raise RuntimeError("этот формат пока не поддерживает текст")
    if text:
        audio["lyrics"] = text
    elif "lyrics" in audio:
        del audio["lyrics"]
    audio.save()


ID3_TO_NAME = {
    "TIT2": "TITLE",
    "TPE1": "ARTIST",
    "TPE2": "ALBUMARTIST",
    "TALB": "ALBUM",
    "TDRC": "YEAR",
    "TYER": "YEAR",
    "TCON": "GENRE",
    "TRCK": "TRACK",
    "TCOM": "COMPOSER",
    "TPOS": "DISCNUMBER",
    "TBPM": "BPM",
    "TIT1": "CONTENTGROUP",
    "TIT3": "SUBTITLE",
    "TPE3": "CONDUCTOR",
    "TPE4": "REMIXER",
    "TEXT": "LYRICIST",
    "TCOP": "COPYRIGHT",
    "TPUB": "PUBLISHER",
    "TSRC": "ISRC",
    "TLAN": "LANGUAGE",
    "TKEY": "KEY",
}


NAME_ALIASES = {
    "UNSYNCEDLYRICS": "LYRICS",
    "TRACKNUMBER": "TRACK",
    "DATE": "YEAR",
    "ALBUM ARTIST": "ALBUMARTIST",
    "DISC": "DISCNUMBER",
    "COVERART": "COVER",
    "APIC": "COVER",
    "TCMP": "COMPILATION",
    "CPIL": "COMPILATION",
}


MP4_BY_NAME = {
    "ARTIST": "\xa9ART",
    "TITLE": "\xa9nam",
    "ALBUM": "\xa9alb",
    "ALBUMARTIST": "aART",
    "YEAR": "\xa9day",
    "GENRE": "\xa9gen",
    "COMPOSER": "\xa9wrt",
    "COMMENT": "\xa9cmt",
    "LYRICS": "\xa9lyr",
}


MP4_BY_ATOM = {value: key for key, value in MP4_BY_NAME.items()}


def canonical_field(name):
    key = re.sub(r"[\s_]+", "", (name or "").strip().upper())
    return NAME_ALIASES.get(key, key)


def frame_text(frame):
    if not hasattr(frame, "text"):
        return str(frame)
    text = frame.text
    if isinstance(text, list):
        return "\n".join(str(part) for part in text if str(part).strip())
    return str(text)


def id3_frame(name, value):
    key = canonical_field(name)
    if key == "ARTIST":
        return TPE1(encoding=3, text=value)
    if key == "TITLE":
        return TIT2(encoding=3, text=value)
    if key == "ALBUM":
        return TALB(encoding=3, text=value)
    if key == "ALBUMARTIST":
        return TPE2(encoding=3, text=value)
    if key == "YEAR":
        return TDRC(encoding=3, text=value)
    if key == "GENRE":
        return TCON(encoding=3, text=value)
    if key == "TRACK":
        return TRCK(encoding=3, text=value)
    if key == "COMPOSER":
        return TCOM(encoding=3, text=value)
    if key == "DISCNUMBER":
        return TPOS(encoding=3, text=value)
    if key == "BPM":
        return TBPM(encoding=3, text=value)
    if key == "CONTENTGROUP":
        return TIT1(encoding=3, text=value)
    if key == "SUBTITLE":
        return TIT3(encoding=3, text=value)
    if key == "LYRICIST":
        return TEXT(encoding=3, text=value)
    if key == "COPYRIGHT":
        return TCOP(encoding=3, text=value)
    if key == "PUBLISHER":
        return TPUB(encoding=3, text=value)
    if key == "ISRC":
        return TSRC(encoding=3, text=value)
    if key == "LANGUAGE":
        return TLAN(encoding=3, text=value)
    if key == "KEY":
        return TKEY(encoding=3, text=value)
    if key == "COMMENT":
        return COMM(encoding=3, lang="eng", desc="", text=value)
    if key == "LYRICS":
        return USLT(encoding=3, lang="eng", desc="", text=value)
    if key == "COVER":
        return None
    return TXXX(encoding=3, desc=name.strip() or "TXXX", text=value)


def clean_extra(name, value):
    text = str(value or "").strip()
    if name in {"DISCNUMBER", "BPM"}:
        number, _total = split_slash(text)
        return number
    return text


def same_tag(label, want, got):
    if (want or "") == (got or ""):
        return True
    if label in {"YEAR", "TRACK", "TOTALTRACKS", "DISCNUMBER", "BPM"}:
        left = re.search(r"\d+", want or "")
        right = re.search(r"\d+", got or "")
        return bool(left and right and int(left.group()) == int(right.group()))
    return False


def combine_tags(path, core):
    core = list(core or [])
    if len(core) < 8:
        core.extend([""] * (8 - len(core)))
    core = core[:8]
    if not EXTRA_FIELDS:
        return tuple(core)
    extras = extra_map(path)
    return tuple(core + [extras.get(name, "") for name in EXTRA_FIELDS])


def extra_values(values):
    found = {}
    for offset, name in enumerate(EXTRA_FIELDS):
        index = 8 + offset
        found[name] = values[index].strip() if index < len(values) and values[index] else ""
    return found


def extra_map(path: Path):
    result = {name: "" for name in EXTRA_FIELDS}
    suffix = path.suffix.lower()
    try:
        if suffix == ".mp3":
            tags = ID3(path)
            for name, fid in ID3_FRAME_ID.items():
                frame = tags.get(fid)
                if frame:
                    result[name] = clean_extra(name, frame_text(frame))
            return result
        if suffix in MP4_SUFFIXES:
            audio = MP4(str(path))
            tags = audio.tags or {}
            if tags.get("\xa9wrt"):
                result["COMPOSER"] = str(tags["\xa9wrt"][0]).strip()
            if tags.get("\xa9grp"):
                result["CONTENTGROUP"] = str(tags["\xa9grp"][0]).strip()
            if tags.get("cprt"):
                result["COPYRIGHT"] = str(tags["cprt"][0]).strip()
            if tags.get("disk"):
                pair = tags["disk"][0]
                number = pair[0] if isinstance(pair, tuple) else pair
                result["DISCNUMBER"] = clean_extra("DISCNUMBER", number)
            if tags.get("tmpo"):
                result["BPM"] = clean_extra("BPM", tags["tmpo"][0])
            for key, values in tags.items():
                if not str(key).startswith("----") or not values:
                    continue
                name = canonical_field(str(key).split(":")[-1])
                if name not in result or result[name]:
                    continue
                raw = values[0]
                if isinstance(raw, MP4FreeForm):
                    text = bytes(raw).decode("utf-8", "replace")
                elif isinstance(raw, (bytes, bytearray)):
                    text = bytes(raw).decode("utf-8", "replace")
                else:
                    text = str(raw)
                result[name] = clean_extra(name, text)
            return result
        audio = MutagenFile(str(path))
        if audio is None or audio.tags is None:
            return result
        tags = audio.tags
        for name in EXTRA_FIELDS:
            for key in (name, name.lower(), name.upper()):
                if key not in tags:
                    continue
                value = tags[key]
                if isinstance(value, list):
                    value = value[0] if value else ""
                text = clean_extra(name, value)
                if text:
                    result[name] = text
                    break
    except Exception:
        return result
    return result


def write_extra_fields(path: Path, values):
    if not EXTRA_FIELDS:
        return
    extras = extra_values(values)
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        changed = False
        for name, fid in ID3_FRAME_ID.items():
            text = extras.get(name, "").strip() if name in EXTRA_FIELDS else ""
            if not text:
                continue
            frame = id3_frame(name, text)
            if frame is not None:
                tags.delall(fid)
                tags.add(frame)
                changed = True
        if changed:
            save_id3(tags, path)
        return
    if suffix in MP4_SUFFIXES:
        audio = MP4(str(path))
        if audio.tags is None:
            audio.add_tags()
        bpm = clean_extra("BPM", extras.get("BPM", ""))
        try:
            number = round(float(bpm.replace(",", "."))) if bpm else 0
        except ValueError:
            number = 0
        if number > 0:
            audio["tmpo"] = [number]
        freeform = [name for name in EXTRA_FIELDS if name != "BPM"]
        for name in freeform:
            key = "----:com.apple.iTunes:" + name
            text = extras.get(name, "").strip()
            if text:
                audio[key] = [MP4FreeForm(text.encode("utf-8"))]
        audio.save()
        return
    audio = MutagenFile(str(path))
    if audio is None or audio.tags is None:
        return
    changed = False
    for name, text in extras.items():
        if not text:
            continue
        if isinstance(audio.tags, ID3):  # WAV / AIFF keep ID3 frames, not free-text keys
            frame = id3_frame(name, text)
            if frame is None:
                continue
            audio.tags.delall(ID3_FRAME_ID[name])
            audio.tags.add(frame)
        else:
            audio[name] = [text]
        changed = True
    if changed:
        audio.save()


# The window of all tags. Each reader gives (key in the file, rows the window shows for it): saving then
# rewrites only the fields that were edited, and everything else stays in the file exactly as it was.


def _id3_rows(tags):
    entries = []
    for key in tags.keys():
        frame = tags[key]
        fid = getattr(frame, "FrameID", "")
        if fid in {"APIC", "TSSE", "TENC", "COMM"} or (fid != "USLT" and not hasattr(frame, "text")):
            continue
        if fid == "TXXX":
            name = frame.desc or "TXXX"
        elif fid == "USLT":
            name = "LYRICS"
        elif fid == "TCMP":
            name = "COMPILATION"
        else:
            name = ID3_TO_NAME.get(fid, fid)
        if atom_is_junk(name):
            continue
        if fid == "TRCK":
            number, total = split_slash(frame_text(frame))
            rows = [("TRACK", number)] if number else []
            if total:
                rows.append(("TOTALTRACKS", total))
        else:
            rows = [(name, frame_text(frame))]
        entries.append((key, rows))
    return entries


def _mp4_rows(tags):
    entries = []
    for key, values in tags.items():
        if key == "covr" or atom_is_junk(key):
            continue
        if isinstance(values, bool):  # cpil, pgap: a bare flag, not a list
            if key == "cpil":
                entries.append((key, [("COMPILATION", "1")] if values else []))
            else:
                entries.append((key, [(key, "1" if values else "0")]))
            continue
        if key == "trkn" and values:
            pair = values[0]
            if isinstance(pair, tuple):
                number = pair[0]
                total = pair[1] if len(pair) > 1 else 0
            else:
                number, total = pair, 0
            rows = [("TRACK", str(number))] if number else []
            if total:
                rows.append(("TOTALTRACKS", str(total)))
            entries.append((key, rows))
            continue
        name = MP4_BY_ATOM.get(key) or {"tmpo": "BPM", "disk": "DISCNUMBER"}.get(key)
        freeform = str(key).startswith("----")
        if name is None and freeform:
            name = str(key).split(":")[-1]
        elif name is None:
            name = str(key).replace("\xa9", "")
        if atom_is_junk(name):
            continue
        rows = []
        for value in values:
            if isinstance(value, tuple):  # disk: (number, total)
                value = "%s/%s" % value if len(value) > 1 and value[1] else value[0]
            if isinstance(value, (bytes, bytearray)):
                if not freeform:
                    continue
                value = bytes(value).decode("utf-8", "replace")  # KEY and other freeform text atoms
            rows.append((name, str(value)))
        entries.append((key, rows))
    return entries


def _other_rows(tags):
    entries = []
    for key in tags.keys():
        if str(key).startswith("APIC") or str(key) in {"covr", "metadata_block_picture"}:
            continue
        if atom_is_junk(key):
            continue
        value = tags[key]
        values = value if isinstance(value, list) else [value]
        rows = [(str(key).upper(), str(part)) for part in values if str(part).strip()]
        entries.append((key, rows))
    return entries


def read_extended(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        try:
            entries = _id3_rows(ID3(path))
        except ID3NoHeaderError:
            entries = []
    elif suffix in MP4_SUFFIXES:
        entries = _mp4_rows(MP4(str(path)).tags or {})
    else:
        audio = MutagenFile(str(path))
        entries = _other_rows(audio.tags) if audio is not None and audio.tags is not None else []
    return [row for _key, rows in entries for row in rows]


def _field_group(name):
    """Rows that live in one place in the file: track and total tracks, BPM and tmpo, disc and disk."""
    key = canonical_field(name)
    return {"TOTALTRACKS": "TRACK", "TRACKTOTAL": "TRACK", "TMPO": "BPM", "DISK": "DISCNUMBER"}.get(key, key)


def _grouped(pairs):
    groups = {}
    for name, value in pairs:
        if canonical_field(name) != "COVER" and str(value).strip():
            groups.setdefault(_field_group(name), []).append((name.strip(), str(value)))
    return groups


def _take_changed(tags, entries, changed):
    """Removes what the edited fields were stored in; returns group -> [(key, old value)] to write them back alike."""
    taken = {}
    for key, rows in entries:
        groups = [_field_group(name) for name, _value in rows]
        if groups and groups[0] in changed:
            taken.setdefault(groups[0], []).append((key, tags[key]))
            del tags[key]
    return taken


def _track_pair(rows):
    number = total = ""
    for name, value in rows:
        if canonical_field(name) == "TRACK":
            left, right = split_slash(value)
            number = left or number
            total = right or total
        else:
            digits = re.search(r"\d+", value)
            total = str(int(digits.group())) if digits else total
    return number, total


def _flag_on(rows):
    return rows[-1][1].strip().lower() not in {"0", "false", "no", "нет"}


def _write_id3(tags, entries, changed, new):
    taken = _take_changed(tags, entries, changed)
    for group in changed:
        rows = new.get(group)
        if not rows:
            continue
        if group == "TRACK":
            number, total = _track_pair(rows)
            if number or total:
                tags.add(TRCK(encoding=3, text=f"{number}/{total}" if total else number))
            continue
        if group == "COMPILATION":
            if _flag_on(rows):
                tags.add(TCMP(encoding=3, text="1"))
            continue
        old = taken[group][0][1] if group in taken else None
        frames = {}
        for name, value in rows:
            if old is not None and old.FrameID not in {"TXXX", "USLT"}:
                frame = type(old)(encoding=3, text=value)  # TPE3, TSOP… stay the frame they were
            else:
                frame = id3_frame(name, value)
            if frame is None:
                continue
            first = frames.get(frame.HashKey)
            if first is not None and isinstance(first.text, list):
                first.text = first.text + frame.text
            else:
                frames[frame.HashKey] = frame
        for frame in frames.values():
            tags.add(frame)


def _write_mp4(tags, entries, changed, new):
    taken = _take_changed(tags, entries, changed)
    for group in changed:
        rows = new.get(group)
        if not rows:
            continue
        value = rows[-1][1]
        if group == "TRACK":
            number, total = _track_pair(rows)
            if (number or total) and (number.isdigit() or not number):
                tags["trkn"] = [(int(number or 0), int(total) if total.isdigit() else 0)]
                continue
        if group == "COMPILATION":
            if _flag_on(rows):
                tags["cpil"] = True
            continue
        if group == "BPM":
            digits = re.search(r"\d+(?:[.,]\d+)?", value)
            if digits:
                tags["tmpo"] = [round(float(digits.group().replace(",", ".")))]
            continue
        if group == "DISCNUMBER":
            digits = re.search(r"(\d+)(?:\s*/\s*(\d+))?", value)
            if digits:
                tags["disk"] = [(int(digits.group(1)), int(digits.group(2) or 0))]
            continue
        values = [text for _name, text in rows]
        atom = MP4_BY_NAME.get(group)
        if atom:
            tags[atom] = values
            continue
        key, old = taken[group][0] if group in taken else ("", None)
        if key and not key.startswith("----"):  # ©grp, cprt, sort names, iTunes numbers: same atom, same type
            if isinstance(old, bool):
                tags[key] = _flag_on(rows)
            elif old and isinstance(old[0], int):
                numbers = [int(text) for text in values if text.strip().isdigit()]
                if numbers:
                    tags[key] = numbers
            else:
                tags[key] = values
            continue
        if not key:
            key = "----:com.apple.iTunes:" + (rows[0][0] or "TAG")
        tags[key] = [MP4FreeForm(text.encode("utf-8")) for text in values]


def _write_other(audio, entries, changed, new):
    taken = _take_changed(audio.tags, entries, changed)
    for group in changed:
        rows = new.get(group)
        if not rows:
            continue
        keys = [key for key, _old in taken.get(group, [])]
        if group == "TRACK":
            number, total = _track_pair(rows)
            total_key = next((key for key in keys if canonical_field(key) in {"TOTALTRACKS", "TRACKTOTAL"}), "")
            if total and (total_key or not number):
                audio[total_key or "tracktotal"] = [total]
                total = ""
            if number:
                audio["tracknumber"] = [f"{number}/{total}" if total else number]
            continue
        targets = {}
        for name, value in rows:
            if name.lower() in keys:
                target = name.lower()
            elif keys:
                target = keys[0]
            else:
                target = {"YEAR": "date", "COMPILATION": "compilation"}.get(group, name)
            targets.setdefault(target, []).append(value)
        for target, values in targets.items():
            audio[target] = values


def write_extended(path: Path, pairs):
    """Saves the window of all tags, then brings ARTISTS in line with ARTIST and the compilation flag with
    the album artist."""
    new = _grouped(pairs)
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        entries = _id3_rows(tags)
    elif suffix in MP4_SUFFIXES:
        audio = MP4(str(path))
        if audio.tags is None:
            audio.add_tags()
        entries = _mp4_rows(audio.tags)
    else:
        audio = MutagenFile(str(path))
        if audio is None:
            raise RuntimeError("этот формат нельзя записать")
        entries = _other_rows(audio.tags) if audio.tags is not None else []
    old = _grouped(row for _key, rows in entries for row in rows)
    changed = [group for group in {**old, **new} if old.get(group) != new.get(group)]
    if changed:
        if suffix == ".mp3":
            _write_id3(tags, entries, changed, new)
            save_id3(tags, path)
        elif suffix in MP4_SUFFIXES:
            _write_mp4(audio.tags, entries, changed, new)
            audio.save()
        else:
            if audio.tags is None:
                audio.add_tags()
            _write_other(audio, entries, changed, new)
            audio.save()
    artist = ", ".join(value.replace("\n", ", ") for _name, value in new.get("ARTIST", []))
    album_artist = new["ALBUMARTIST"][0][1] if "ALBUMARTIST" in new else ""
    write_credit_tags(path, artist, album_artist)


def clear_file_tags(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        try:
            ID3(path).delete()
        except ID3NoHeaderError:
            return
        return
    if suffix in MP4_SUFFIXES:
        try:
            audio = MP4(str(path))
            audio.delete()
            return
        except Exception:
            ffmpeg = tool_path("ffmpeg")
            if not ffmpeg:
                raise
            fd, tmp_name = tempfile.mkstemp(suffix=".m4a", dir=path.parent)
            os.close(fd)
            tmp = Path(tmp_name)
            cmd = [
                ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(path), "-map", "0:a:0", "-c", "copy", "-map_metadata", "-1",
                "-f", "mp4", str(tmp),
            ]
            try:
                result = subprocess.run(cmd, capture_output=True, text=True)
                if result.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
                    detail = (result.stderr or "").strip().splitlines()
                    raise RuntimeError(" ".join(detail[-3:]) if detail else "ffmpeg не смог очистить теги")
                os.replace(tmp, path)
            finally:
                if tmp.exists():
                    tmp.unlink()
            return
    audio = MutagenFile(str(path))
    if audio is None:
        raise RuntimeError("этот формат нельзя очистить")
    if hasattr(audio, "clear_pictures"):
        audio.clear_pictures()
    if audio.tags is not None:
        for key in list(audio.keys()):
            del audio[key]
    audio.save()


KNOWN_TAG_FIELDS = (
    "ARTIST", "TITLE", "ALBUM", "ALBUMARTIST", "YEAR", "GENRE", "TRACK",
    "DISCNUMBER", "COMPOSER", "COMMENT", "LYRICS", "BPM", "CONTENTGROUP",
    "SUBTITLE", "LYRICIST", "COPYRIGHT", "PUBLISHER", "ISRC", "LANGUAGE", "KEY",
    "TOTALTRACKS",
)
