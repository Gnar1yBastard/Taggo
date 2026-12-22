"""Files and downloads: folders, encoding, chapters and mix splitting, yt-dlp, MP4 atoms, covers."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
from pathlib import Path

from PyQt6.QtCore import QFile, QRectF, Qt
from PyQt6.QtGui import QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QMenu
from mutagen import File as MutagenFile
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp4 import MP4

import updater
from taggo_base import (
    AUDIO_SUFFIXES, CollectingDownloadLog, COVER_SIZE, explain_loader_error, GENIUS_UA,
    http_bytes, LoaderFailed, log_problem, MENU_STYLE, MP4_SUFFIXES, RoundedMask, TAG_KEYS,
    TEXT_ATOMS, tool_path,
)
from taggo_text import (
    chapter_people, peel_feat, plain, split_guests, strip_leading_artist,
)
from taggo_sources import (
    WINDOWS_RESERVED,
)


def safe_filename(text):
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if cleaned.split(".")[0].upper() in WINDOWS_RESERVED:
        cleaned += "_"  # 'CON' or 'NUL.m4a' cannot be a file on Windows
    return cleaned


def clean_channel(name):
    text = re.sub(r"\s*-\s*topic$", "", name or "", flags=re.IGNORECASE)
    text = re.sub(r"\s*vevo$", "", text, flags=re.IGNORECASE)
    return text.strip()


def release_folder_name(info):
    if not isinstance(info, dict):
        return "download"
    entries = info.get("entries")
    is_list = entries is not None or info.get("_type") in ("playlist", "multi_video")
    raw_channel = (info.get("channel") or info.get("uploader") or info.get("creator") or "").strip()
    channel = clean_channel(raw_channel)
    official = bool(re.search(r"topic$|vevo$", raw_channel, re.IGNORECASE))
    artist = (info.get("artist") or info.get("album_artist") or "").strip()
    if artist and channel and plain(clean_channel(artist)) == plain(channel):
        artist = channel if official else ""
    if is_list:
        title = (info.get("album") or info.get("playlist_title") or info.get("title") or "").strip()
        if not artist and " - " in title:
            left, right = title.split(" - ", 1)
            if plain(clean_channel(left)) != plain(channel) or official:
                artist = clean_channel(left) if official and plain(clean_channel(left)) == plain(channel) else left.strip()
                title = right.strip()
    else:
        album = (info.get("album") or "").strip()
        track = (info.get("track") or "").strip()
        raw = (info.get("title") or "").strip()
        if not artist and " - " in (raw or track):
            left, right = (raw or track).split(" - ", 1)
            left_clean = clean_channel(left)
            if plain(left_clean) != plain(channel) or official:
                artist = left_clean if official and plain(left_clean) == plain(channel) else left.strip()
                if not track:
                    track = right.strip()
        title = album or track or raw
        for prefix in (raw_channel, channel, artist):
            if prefix and title.casefold().startswith(prefix.casefold() + " - "):
                title = title[len(prefix) + 3:].strip()
                break
    artist = safe_filename(artist)
    title = safe_filename(title)
    if artist and title:
        if artist.casefold() == title.casefold() or title.casefold().startswith(artist.casefold() + " - "):
            return title[:120]
        return f"{artist} - {title}"[:120]
    return (title or artist or "download")[:120]


DOWNLOAD_AUDIO = AUDIO_SUFFIXES | {".webm", ".opus", ".mka", ".mkv", ".weba"}


def thumb_for(path: Path):
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        candidate = path.with_suffix(ext)
        if candidate.is_file() and candidate != path:
            return candidate
    return None


LOSSLESS_CODECS = {"flac", "alac", "wavpack", "ape", "tta"}


def audio_stream_info(path, ffmpeg=None):
    """(codec, kbps) of the first audio stream; kbps is 0 when the container does not say."""
    ffprobe = tool_path("ffprobe")
    if not ffprobe and ffmpeg:
        guess = Path(ffmpeg).with_name("ffprobe")
        ffprobe = str(guess) if guess.exists() else None
    if not ffprobe:
        return "", 0
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_name,bit_rate:format=bit_rate", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60,
        )
        data = json.loads(result.stdout or "{}")
    except Exception:
        return "", 0
    stream = (data.get("streams") or [{}])[0]
    codec = str(stream.get("codec_name") or "").lower()
    rate = stream.get("bit_rate") or (data.get("format") or {}).get("bit_rate") or 0
    try:
        kbps = int(round(int(rate) / 1000))
    except (TypeError, ValueError):
        kbps = 0
    return codec, kbps


def audio_plan(codec, kbps, chosen):
    """What to do with a downloaded file: ("copy", None) keeps the sound bit for bit,
    ("aac", rate) encodes once. Re-encoding AAC to a higher bitrate only makes the file bigger.
    chosen "320" is the "Максимум" setting."""
    best = str(chosen) == "320"
    want = int(chosen) if str(chosen).isdigit() else 320
    if codec == "aac" and (best or not kbps or kbps <= want + 16):
        return "copy", None
    if best:
        if codec in LOSSLESS_CODECS or codec.startswith("pcm_"):
            return "aac", "320"
        return "aac", "256"
    return "aac", str(want)


def split_bitrate(codec, kbps, chosen):
    """Cutting a mix needs one encode; match it to the source so 96k AAC does not become a 320k file."""
    if str(chosen) != "320":
        return str(chosen)
    if codec == "aac" and kbps:
        if kbps <= 100:
            return "128"
        if kbps <= 170:
            return "192"
    if codec in LOSSLESS_CODECS or codec.startswith("pcm_"):
        return "320"
    return "256"


def encode_m4a(src: Path, bitrate: str, ffmpeg: str, copy_audio=False):
    thumb = thumb_for(src)
    final = src.with_suffix(".m4a")
    temp = src.with_name(src.stem + ".encoding.m4a")
    if temp.exists():
        temp.unlink()
    cmd = [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if thumb:
        cmd += [
            "-i", str(thumb),
            "-map", "0:a:0", "-map", "1:0",
            "-c:v", "mjpeg", "-disposition:v:0", "attached_pic",
        ]
    else:
        cmd += ["-vn", "-map", "0:a:0"]
    if copy_audio:
        cmd += ["-c:a", "copy"]
    else:
        cmd += ["-c:a", "aac", "-b:a", f"{bitrate}k", "-ar", "48000"]
    cmd += [
        "-movflags", "+faststart", "-map_metadata", "0",
        "-f", "mp4", str(temp),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not temp.exists() or temp.stat().st_size == 0:
        if temp.exists():
            temp.unlink()
        detail = (result.stderr or "").strip().splitlines()
        raise RuntimeError(" ".join(detail[-3:]) if detail else "ffmpeg не смог собрать m4a")
    if src.resolve() != final.resolve() and final.exists():
        final.unlink()
    os.replace(temp, final)
    if src.exists() and src.resolve() != final.resolve():
        src.unlink()
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        extra = final.with_suffix(ext)
        if extra.is_file():
            extra.unlink()
    strip_junk_tags(final)
    return final


VIDEO_JUNK = re.compile(
    r"\s*[\[(]\s*(?:official\b[^)\]]*|(?:music\s+)?(?:audio|video|visuali[sz]er)|lyrics?(?:\s+video)?|hd|hq|4k|explicit)\s*[\])]",
    re.IGNORECASE,
)


def chapter_guests(title):
    """Guests a chapter names: '(ft. A & B)', 'feat. A', '(w/ A)', '(with A)'."""
    text = balance_brackets(title or "")
    found = []
    _main, feat = peel_feat(text)
    found += split_guests(feat)
    for part in re.findall(r"[\(\[]\s*(?:w/|with)\s+([^)\]]+)[\)\]]", text, flags=re.IGNORECASE):
        found += chapter_people(part)
    return [guest for guest in found if (guest or "").strip()]


def balance_brackets(title):
    """'Clutch (live intro' -> 'Clutch (live intro)': YouTube cuts the last ')' off chapters written
    'Title (note) - 0:00' (the time at the end of the line)."""
    text = (title or "").rstrip()
    for opening, closing in (("(", ")"), ("[", "]")):
        missing = text.count(opening) - text.count(closing)
        if missing > 0:
            text += closing * missing
    return text


def strip_video_junk(title):
    """'TOP FLOOR (feat. Travis Scott) [Official Audio]' -> 'TOP FLOOR (feat. Travis Scott)'.
    Only what a YouTube upload adds; '(Remix)', '(edit)', '(prod. X)' stay: in a mix they are part of the song."""
    text = VIDEO_JUNK.sub("", title or "")
    text = re.sub(r"\s+", " ", text).strip(" -")
    return text or (title or "").strip()


def _digit_clock_cut(text):
    """'Song 0312': a time written without a colon at the end. Returns the title without it, or None."""
    match = re.search(r"^(.*?)[.\s]+(\d{3,6})$", text or "")
    if match and match.group(1).strip():
        digits = match.group(2)
        if not re.fullmatch(r"(?:19|20)\d{2}", digits) and int(digits[-2:]) < 60:
            return match.group(1).strip(" .-")
    return None


def strip_chapter_clock(title, digits=True):
    text = (title or "").strip()
    text = re.sub(r"[\s.\-–—|]+(?:\d{1,2}:)?\d{1,2}:\d{2}\s*$", "", text).strip(" .-")
    if digits:
        cut = _digit_clock_cut(text)
        if cut:
            text = cut
    return text or (title or "").strip()


def digit_clock_mix(titles):
    """A mix whose chapters end with a time without a colon ('Song 0312'): only when most of them do.
    One 'zero to 220' among plain titles is the song's own name, not 2:20."""
    names = [strip_chapter_clock(t, digits=False) for t in titles or [] if (t or "").strip()]
    hits = sum(1 for name in names if _digit_clock_cut(name))
    return len(names) >= 2 and hits >= max(2, len(names) * 0.6)


TIMESTAMP_LINE = re.compile(
    r"^\s*[\[(]?\s*(?:(\d+):)?(\d+):(\d{2})\s*[\])]?(?:\s*[-–—|.]+\s*|\s+)(.+?)\s*$"
)


def chapters_from_description(description, duration=0):
    try:
        duration = float(duration or 0)
    except (TypeError, ValueError):
        duration = 0
    marks = []
    for raw in (description or "").splitlines():
        match = TIMESTAMP_LINE.match(raw.strip())
        if not match:
            continue
        hours = int(match.group(1) or 0)
        minutes = int(match.group(2))
        seconds = int(match.group(3))
        if seconds > 59:
            continue
        if match.group(1) is not None and minutes > 59:
            continue
        title = balance_brackets(strip_chapter_clock(match.group(4).strip(" -–—|."), digits=False))
        if len(title) < 2 or title.lower().startswith("http"):
            continue
        start = hours * 3600 + minutes * 60 + seconds
        if duration and start >= duration:
            continue
        marks.append((start, title))
    if len(marks) < 2:
        return []
    if digit_clock_mix([title for _start, title in marks]):
        marks = [(start, strip_chapter_clock(title)) for start, title in marks]
    marks.sort(key=lambda item: item[0])
    deduped = []
    seen = set()
    for start, title in marks:
        if start in seen:
            continue
        seen.add(start)
        deduped.append((start, title))
    if len(deduped) < 2:
        return []
    chapters = []
    for index, (start, title) in enumerate(deduped):
        end = deduped[index + 1][0] if index + 1 < len(deduped) else (duration or 0)
        if end and end - start < 1:
            continue
        chapters.append({
            "start_time": float(start),
            "end_time": float(end) if end else None,
            "title": title,
        })
    return chapters if len(chapters) >= 2 else []


def chapters_from_info(info):
    if not isinstance(info, dict):
        return []
    if info.get("entries") is not None or info.get("_type") in ("playlist", "multi_video"):
        return []
    native = []
    for chapter in info.get("chapters") or []:
        if not isinstance(chapter, dict):
            continue
        try:
            start = float(chapter.get("start_time") or 0)
        except (TypeError, ValueError):
            continue
        end = chapter.get("end_time")
        try:
            end = float(end) if end is not None else None
        except (TypeError, ValueError):
            end = None
        title = balance_brackets(strip_chapter_clock(str(chapter.get("title") or "").strip(), digits=False))
        native.append({"start_time": start, "end_time": end, "title": title})
    if digit_clock_mix([chapter["title"] for chapter in native]):
        for chapter in native:
            chapter["title"] = strip_chapter_clock(chapter["title"])
    if len(native) >= 2:
        return native
    try:
        duration = float(info.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    return chapters_from_description(info.get("description") or "", duration)


def meta_token(text):
    return re.sub(r"[\r\n=]", " ", text or "").strip()


def split_mix(src, chapters, bitrate, ffmpeg, album, on_progress):
    parsed = []
    for chapter in chapters:
        try:
            start = float(chapter.get("start_time") or 0)
        except (TypeError, ValueError):
            continue
        end = chapter.get("end_time")
        try:
            end = float(end) if end not in (None, "") else None
        except (TypeError, ValueError):
            end = None
        title = str(chapter.get("title") or "").strip() or f"Track {len(parsed) + 1}"
        parsed.append((start, end, title))
    usable = []
    for index, (start, end, title) in enumerate(parsed):
        if end is None or end <= start:
            end = parsed[index + 1][0] if index + 1 < len(parsed) else None
        if end is not None and end - start < 1:
            continue
        usable.append((start, end, title))
    total = len(usable)
    if total < 2:
        raise RuntimeError("В миксе нет кусков длиннее секунды, нечего резать.")
    made = []
    problems = []
    album_clean = meta_token(album)
    for index, (start, end, title) in enumerate(usable, start=1):
        on_progress(f"Нарезка {index}/{total}")
        stem = (safe_filename(title) or f"Track {index}")[:80]
        dest = src.with_name(f"{index:02d} {stem}.m4a")
        number = 2
        while dest.exists() or dest.resolve() == src.resolve():
            dest = src.with_name(f"{index:02d} {stem} {number}.m4a")
            number += 1
        length = None
        if end is not None and end > start:
            length = end - start
        cmd = [
            ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{start:.3f}",
            "-i", str(src),
        ]
        if length is not None:
            cmd += ["-t", f"{length:.3f}"]
        cmd += [
            "-vn", "-map", "0:a:0",
            "-c:a", "aac", "-b:a", f"{bitrate}k", "-ar", "48000",
            "-avoid_negative_ts", "make_zero",
        ]
        if length is not None:
            cmd += ["-af", f"atrim=start=0:end={length:.3f},asetpts=PTS-STARTPTS"]
        cmd += [
            "-movflags", "+faststart",
            "-map_metadata", "-1",
            "-metadata", f"title={meta_token(title)}",
            "-metadata", f"track={index}/{total}",
        ]
        if album_clean:
            cmd += ["-metadata", f"album={album_clean}"]
        cmd += ["-f", "mp4", str(dest)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0 or not dest.exists() or dest.stat().st_size == 0:
            if dest.exists():
                dest.unlink()
            detail = (result.stderr or "").strip().splitlines()
            problems.append(f"{title}: {' '.join(detail[-2:]) if detail else 'ffmpeg не разрезал'}")
            continue
        try:
            strip_junk_tags(dest)
        except Exception:
            pass
        made.append(dest)
    if not made:
        raise RuntimeError("Не получилось нарезать микс:\n" + "\n".join(problems[:8]))
    return made, problems


def write_mix_marker(folder, url, info, chapters, album, genre=""):  # mix_marker_io
    import json
    try:
        folder = Path(folder)
        titles = [str(c.get("title") or "").strip() for c in chapters]
        times = [[float(c.get("start_time") or 0), float(c.get("end_time") or 0)] for c in chapters]
        thumb = (info or {}).get("thumbnail") or ""
        cover_file = ""
        if thumb:
            try:
                data = http_bytes(thumb, GENIUS_UA)
                (folder / ".musictagger-cover.jpg").write_bytes(data)
                from PyQt6.QtGui import QImage
                from PyQt6.QtCore import Qt
                img = QImage.fromData(data)
                if not img.isNull():
                    side = min(img.width(), img.height())
                    sq = img.copy((img.width()-side)//2, (img.height()-side)//2, side, side).scaled(
                        1000, 1000, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    sq.save(str(folder / ".musictagger-cover-square.jpg"), "JPG", 92)
                    cover_file = ".musictagger-cover-square.jpg"
            except Exception:
                cover_file = ""
        meta = {"url": url, "source": (info or {}).get("title") or "",
                "chapters": titles, "chapter_times": times,
                "album": album or folder.name, "thumbnail": thumb,
                "cover_file": cover_file, "cover_source": "youtube",
                "description": (info or {}).get("description") or "",
                "upload_date": str((info or {}).get("upload_date") or "")}
        if genre:
            meta["genre"] = genre
        (folder / ".musictagger-mix").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return meta
    except Exception:
        return {}

def strip_youtube_radio(url):
    """A video link opened from YouTube's auto 'Mix' carries list=RD...: that is an endless radio
    of other songs, not the user's playlist. Keep only the video itself."""
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
    except Exception:
        return url
    host = parts.netloc.lower()
    if not ("youtube.com" in host or "youtu.be" in host):
        return url
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    names = {key for key, _value in query}
    radio = any(key == "list" and value.upper().startswith("RD") for key, value in query)
    has_video = "v" in names or "youtu.be" in host
    if not (radio and has_video):
        return url
    drop = {"list", "index", "start_radio", "pp", "rv"}
    kept = [(key, value) for key, value in query if key not in drop]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(kept)))


DOWNLOAD_PARALLEL = 8  # tracks waiting for YouTube at once; 16 was faster on one album but risks bot checks on big playlists


SOURCE_META_FILE = ".musictagger-source.json"


def remember_source_meta(store, status, number=0, total=0):
    """Clean track/artist that the site itself gives (YouTube Music, some SoundCloud) and the place in the
    playlist or album, keyed by file stem."""
    meta = status.get("info_dict") or {}
    name = status.get("filename") or meta.get("filepath") or meta.get("_filename") or ""
    track = str(meta.get("track") or "").strip()
    artists = [str(a).strip() for a in (meta.get("artists") or []) if str(a).strip()]
    if not artists and str(meta.get("artist") or "").strip():
        artists = [a.strip() for a in str(meta.get("artist")).split(",") if a.strip()]
    row = {"track": track, "artists": artists} if track and artists else {}
    try:
        number = int(number or meta.get("playlist_index") or meta.get("track_number") or 0)
        total = int(total or meta.get("n_entries") or meta.get("playlist_count") or 0)
    except (TypeError, ValueError):
        number = total = 0
    if number > 0:
        row["number"] = number
        if total >= number:
            row["total"] = total
    if name and row:
        store[Path(name).stem] = row


def save_source_meta(folder: Path, store):
    if not store:
        return
    path = folder / SOURCE_META_FILE
    try:
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        old = {}
    old.update(store)
    try:
        path.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as exc:
        log_problem("запись .musictagger-source", exc)


def source_entry(meta, path):
    """The download's entry for a file, also after «Переименовать» changed its name ('Кайф' became
    'YUNG TRAPPA - Кайф' or '09 YUNG TRAPPA - Кайф'): then the title part of the name, when exactly one
    entry has that title."""
    path = Path(path)
    entry = meta.get(path.stem)
    if isinstance(entry, dict) and entry:
        return entry
    stem = path.stem
    if " - " in stem:
        stem = stem.rsplit(" - ", 1)[1]
    key = plain(peel_feat(stem)[0])
    if not key:
        return {}
    found = [
        value for name, value in meta.items()
        if isinstance(value, dict) and plain(peel_feat(value.get("track") or name)[0]) == key
    ]
    return found[0] if len(found) == 1 else {}


def rename_source_meta(folder: Path, renames):
    """«Переименовать» moves each file's entry to its new name, so the album is still known after the tags
    are cleared. renames: {old stem: new stem}."""
    path = Path(folder) / SOURCE_META_FILE
    if not renames or not path.exists():
        return
    meta = load_source_meta(folder)
    changed = False
    for old, new in renames.items():
        if old in meta and old != new:
            meta[new] = meta.pop(old)
            changed = True
    if changed:
        try:
            path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as exc:
            log_problem("запись .musictagger-source", exc)


def load_source_meta(folder: Path):
    try:
        data = json.loads((Path(folder) / SOURCE_META_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def source_title_artist(entry):
    """('Flex', 'Playboi Carti feat. Leven Kali') from {'track': 'Flex', 'artists': ['Playboi Carti', 'Leven Kali']}."""
    title, guests = peel_feat(entry.get("track") or "")
    artists = list(entry.get("artists") or [])
    main = artists[0] if artists else ""
    feats = []
    for name in artists[1:] + split_guests(guests):
        if name and plain(name) not in {plain(x) for x in feats + [main]}:
            feats.append(name)
    artist = main + (" feat. " + ", ".join(feats) if feats else "")
    return title or (entry.get("track") or ""), artist


def square_cover_bytes(data):
    """YouTube art-track thumbnails are 16:9 with the square album art in the middle: cut it out."""
    ffmpeg = tool_path("ffmpeg")
    if not data or not ffmpeg:
        return data
    try:
        from PyQt6.QtGui import QImage
        image = QImage.fromData(bytes(data))
        if image.isNull() or image.height() == 0 or image.width() / image.height() < 1.3:
            return data
        result = subprocess.run(
            [ffmpeg, "-v", "error", "-i", "pipe:0", "-vf", "crop=ih:ih", "-q:v", "2", "-f", "mjpeg", "pipe:1"],
            input=bytes(data), capture_output=True,
        )
        return result.stdout or data
    except Exception:
        return data


def playlist_entry_urls(info):
    """Track links of a playlist from the flat probe; [] for a single track or video."""
    if not isinstance(info, dict) or info.get("_type") not in ("playlist", "multi_video"):
        return []
    urls = []
    for entry in info.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        link = entry.get("url") or entry.get("webpage_url") or ""
        if not link and entry.get("id") and "youtube" in str(entry.get("ie_key") or "").lower():
            link = "https://www.youtube.com/watch?v=" + str(entry["id"])
        if link and link not in urls:
            urls.append(link)
    return urls


def switch_ytdlp():
    """Use the newest installed yt-dlp without a restart. yt_dlp is only imported inside functions,
    so once the loaded modules are dropped the next import takes the new folder. Call only while
    no download is running. Returns the new version, or "" if nothing changed."""
    if "yt_dlp" not in sys.modules:
        updater.activate_ytdlp()
        return ""
    current = updater.active_ytdlp_version()
    if not updater.newer(updater.installed_ytdlp_version(), current) or not updater.activate_ytdlp():
        return ""
    import importlib
    for name in list(sys.modules):
        if name.split(".")[0] in ("yt_dlp", "yt_dlp_ejs"):
            del sys.modules[name]
    importlib.invalidate_caches()
    try:
        import yt_dlp
        got = yt_dlp.version.__version__
    except Exception as exc:
        updater.log(f"yt-dlp: не переключился без перезапуска ({exc})")
        return ""
    updater.log(f"yt-dlp: {current} -> {got} без перезапуска")
    return got


_FRESH_YTDLP = {"at": 0.0, "lock": threading.Lock()}


def fresh_ytdlp():
    """After a failed download: get a newer yt-dlp if PyPI has one. Asks PyPI at most every
    10 minutes, so a queue of failing links does not hammer it. Returns the newest installed version."""
    with _FRESH_YTDLP["lock"]:
        if time.time() - _FRESH_YTDLP["at"] >= 600:
            _FRESH_YTDLP["at"] = time.time()
            try:
                info = updater.check_ytdlp()
                if info.get("newer"):
                    updater.install_ytdlp(info)
            except Exception as exc:
                updater.log("yt-dlp после ошибки скачивания: " + (str(exc) or exc.__class__.__name__))
    return updater.installed_ytdlp_version()


def loader_may_be_stale(exc):
    """Failures a newer yt-dlp may fix: its own exceptions, or errors it reported while nothing came down."""
    return isinstance(exc, LoaderFailed) or type(exc).__module__.split(".")[0] == "yt_dlp"


# Folders that running downloads write into (or are about to replace): path key -> ids of their plans.
_CLAIMS = {}
_CLAIM_LOCK = threading.Lock()


def folder_key(path):
    """A path made comparable: macOS and Windows ignore letter case and the way «й» is composed."""
    text = str(Path(path).resolve())
    if sys.platform in ("darwin", "win32"):
        text = unicodedata.normalize("NFC", text).casefold()
    return Path(text)


def is_inside(child, parent):
    """child is parent itself or lies somewhere in it."""
    try:
        return folder_key(child).is_relative_to(folder_key(parent))
    except (OSError, RuntimeError, ValueError):
        return False


def _taken(path, plan):
    return bool(_CLAIMS.get(str(folder_key(path)), set()) - {id(plan)})


def folder_taken(path, plan):
    """Another download is writing into this folder right now, even if nothing has landed there yet."""
    with _CLAIM_LOCK:
        return _taken(path, plan)


def _claim(path, plan):
    _CLAIMS.setdefault(str(folder_key(path)), set()).add(id(plan))


def release_claims(plan):
    with _CLAIM_LOCK:
        for key in list(_CLAIMS):
            _CLAIMS[key].discard(id(plan))
            if not _CLAIMS[key]:
                del _CLAIMS[key]


def folder_has_content(path):
    try:
        return any(item.name != ".DS_Store" for item in Path(path).iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return False


def _make_numbered(path, mark=""):
    """A folder that did not exist a moment ago, made next to path: «Имя (2)», «Имя (3)»… mkdir itself
    takes the name, so two downloads never get the same one."""
    number = 1 if mark else 2
    while True:
        if mark:
            label = mark if number == 1 else f"{mark} {number}"
        else:
            label = str(number)
        candidate = path.with_name(f"{path.name} ({label})")
        try:
            candidate.mkdir(exist_ok=False)
            return candidate
        except FileExistsError:
            number += 1


def target_folder(wanted, plan, ask_existing):
    """(folder to download into, whether we made it). A folder that already holds something is asked about
    with ask_existing(path) -> "replace" | "copy" | "cancel". The answer stays in plan, so a second try
    of the same download goes to the same place without asking again."""
    if plan.get("work"):
        work = Path(plan["work"])
        if plan.get("final"):
            shutil.rmtree(work, ignore_errors=True)  # our own temporary folder: start it over
        work.mkdir(parents=True, exist_ok=True)
        return work, plan["made"]
    with _CLAIM_LOCK:
        if not _taken(wanted, plan) and not folder_has_content(wanted):
            made = not wanted.exists()
            wanted.mkdir(parents=True, exist_ok=True)
            _claim(wanted, plan)
            plan.update(work=str(wanted), made=made)
            return wanted, made
    choice = ask_existing(str(wanted))
    if choice not in ("replace", "copy"):
        raise RuntimeError("остановлено")
    with _CLAIM_LOCK:
        if choice == "replace":
            work = _make_numbered(wanted, "новая")
            _claim(wanted, plan)
            plan["final"] = str(wanted)
        else:
            work = _make_numbered(wanted)
        _claim(work, plan)
    plan.update(work=str(work), made=True)
    return work, True


def discard_replacement(plan):
    """A replacement that failed or was stopped: only its temporary folder goes, the old one stays."""
    if plan.pop("final", None) and plan.get("work"):
        shutil.rmtree(plan["work"], ignore_errors=True)


def finish_replacement(plan, blocked=""):
    """The new tracks are all down: put them in place of the old folder, which goes to the Trash.
    Returns (folder they are in now, note for the user). The folder is "" when they could only stay
    under the temporary name: the note then says where. blocked: why the old folder must not be touched."""
    final = Path(plan.pop("final"))  # from here on nothing may delete the new files
    work = Path(plan["work"])

    def move_new(*targets):
        for target in targets:
            try:
                if target is None:
                    number = 2
                    while final.with_name(f"{final.name} ({number})").exists():
                        number += 1
                    target = final.with_name(f"{final.name} ({number})")
                elif folder_has_content(target) or target.is_file():
                    continue
                os.rename(work, target)
                return target
            except OSError:
                continue
        return None

    def keep_old(why):
        saved = move_new(None)
        if saved is None:
            return "", f"{why} Старая папка не тронута, новая лежит в «{work}»."
        return str(saved), f"{why} Новая сохранена как «{saved.name}», старая папка не тронута."

    if plan.get("incomplete"):
        return keep_old("Скачалось не всё, поэтому старую папку не заменил.")
    if blocked:
        return keep_old(f"Заменить не вышло: {blocked}.")
    trashed = False
    if final.exists():
        try:
            result = QFile.moveToTrash(str(final))
            trashed = bool(result[0] if isinstance(result, tuple) else result)
        except Exception as exc:
            log_problem("перенос старой папки в Корзину", exc)
        if not trashed:
            return keep_old("Корзина недоступна, поэтому старую папку не удалил.")
    saved = move_new(final, None)
    gone = "Старая папка в Корзине, а " if trashed else ""
    if saved is None:
        return "", f"{gone}новую переименовать не вышло: она лежит в «{work}»."
    if saved != final:
        return str(saved), f"{gone}новая сохранена как «{saved.name}»."
    return str(saved), ""


def download_url(url, folder, on_progress, quality="320", cut_chapters=False, should_stop=None, fragments=4,
                 ask_existing=None, plan=None):
    url = strip_youtube_radio(url)
    report = on_progress

    def on_progress(message):
        try:
            report(message)
        except Exception:
            pass

    if "spotify.com" in url:
        raise RuntimeError("Spotify пока нельзя. Нужна ссылка SoundCloud или YouTube.")
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("Нет yt-dlp. В терминале, где (venv): pip install yt-dlp") from exc

    bitrate = quality if str(quality) in {"128", "192", "256", "320"} else "320"
    ffmpeg = tool_path("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("поставь ffmpeg командой: brew install ffmpeg")
    parent = Path(folder)
    parent.mkdir(parents=True, exist_ok=True)
    loader_log = CollectingDownloadLog()
    on_progress("Смотрю ссылку...")
    info = None
    try:
        with yt_dlp.YoutubeDL(
            {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "ignoreerrors": True, "logger": loader_log}
        ) as probe:
            info = probe.extract_info(url, download=False)
    except Exception:
        info = None
    destination = parent / release_folder_name(info)
    plan = {} if plan is None else plan
    if ask_existing is None:
        made_destination = not destination.exists()
        destination.mkdir(parents=True, exist_ok=True)
    else:
        destination, made_destination = target_folder(destination, plan, ask_existing)
    plan["incomplete"] = False
    shown = Path(plan.get("final") or destination).name  # never the temporary name
    on_progress("Папка " + shown)  # the queue row shows the album, not the first track

    source_meta = {}

    def hook(status):
        if should_stop and should_stop():
            raise RuntimeError("остановлено")
        if status.get("status") == "finished":
            remember_source_meta(source_meta, status)
        meta = status.get("info_dict") or {}
        title = meta.get("title") or ""
        index = meta.get("playlist_index")
        total = meta.get("n_entries") or meta.get("playlist_count")
        prefix = f"{index}/{total} " if index and total else ""
        got = status.get("downloaded_bytes") or 0
        total_bytes = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
        frac = (got / total_bytes) if total_bytes else 0
        try:
            index_no = int(index) if index else 0
            total_no = int(total) if total else 0
        except (TypeError, ValueError):
            index_no = total_no = 0
        if index_no and total_no:
            frac = ((index_no - 1) + frac) / total_no
        pct = int(max(0, min(99, round(frac * 100))))
        if status.get("status") == "downloading":
            on_progress("Качаю " + prefix + title + chr(31) + str(pct))
        elif status.get("status") == "finished":
            on_progress("Скачано " + prefix + title + chr(31) + "100")

    previews = []

    def skip_preview(meta, *args, **kwargs):
        # SoundCloud Go+ tracks without a subscription only give a 30-second clip
        if "preview" in str(meta.get("format_id") or "").lower():
            previews.append(str(meta.get("title") or meta.get("id") or "трек"))
            return "только 30-секундный отрывок"
        return None

    options = {
        "format": "bestaudio/best",
        "match_filter": skip_preview,
        "outtmpl": str(destination / "%(title)s.%(ext)s"),
        "ignoreerrors": True,
        "noplaylist": False,
        "nooverwrites": True,
        "writethumbnail": True,
        "addmetadata": True,
        "postprocessors": [{"key": "FFmpegMetadata"}],
        "concurrent_fragment_downloads": max(1, int(fragments or 1)),
        "buffersize": 1024 * 1024,
        "http_chunk_size": 10 * 1024 * 1024,
        "retries": 5,
        "fragment_retries": 5,
        "progress_hooks": [hook],
        "quiet": True,
        "no_warnings": True,
        "logger": loader_log,
        "ffmpeg_location": str(Path(ffmpeg).parent),
    }
    before = {item.name for item in destination.iterdir()}
    downloaded = None
    entries = playlist_entry_urls(info)
    if len(entries) >= 2:
        # YouTube makes every track wait ~20 s before it may be fetched ("as required by the site");
        # waiting for several tracks at once instead of one after another cuts an album from 6 to ~2 min
        total = len(entries)
        state = {"done": 0, "stopped": False}
        lock = threading.Lock()

        def entry_hook(status, number=0):
            if should_stop and should_stop():
                state["stopped"] = True
                raise RuntimeError("остановлено")
            if status.get("status") != "finished":
                return
            title = ((status.get("info_dict") or {}).get("title")) or ""
            remember_source_meta(source_meta, status, number, total)
            with lock:
                state["done"] += 1
                done_now = state["done"]
            on_progress(f"Качаю {done_now}/{total} {title}" + chr(31) + "100")

        def fetch_one(numbered):
            number, entry_url = numbered
            if state["stopped"] or (should_stop and should_stop()):
                return None
            one = dict(options)
            one["noplaylist"] = True
            one["progress_hooks"] = [lambda status, number=number: entry_hook(status, number)]
            one["concurrent_fragment_downloads"] = 1
            with yt_dlp.YoutubeDL(one) as single:
                got = single.extract_info(entry_url, download=True)
            if not got:
                plan["incomplete"] = True
            return got

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=DOWNLOAD_PARALLEL) as pool:
            list(pool.map(fetch_one, enumerate(entries, start=1)))
        if state["stopped"]:
            raise RuntimeError("остановлено")
    else:
        with yt_dlp.YoutubeDL(options) as ydl:
            downloaded = ydl.extract_info(url, download=True)
    save_source_meta(destination, source_meta)
    fresh = [
        item for item in destination.iterdir()
        if item.is_file() and item.name not in before and item.suffix.lower() in DOWNLOAD_AUDIO
    ]
    preview_note = ""
    if previews:
        names = ", ".join(previews[:5]) + (f" и ещё {len(previews) - 5}" if len(previews) > 5 else "")
        preview_note = (
            "ВНИМАНИЕ: SoundCloud отдаёт без подписки Go+ только 30-секундный отрывок, "
            f"такие треки не скачаны ({len(previews)}): {names}"
        )
    if not fresh:
        if made_destination:
            try:
                destination.rmdir()  # only if still empty: a failed link leaves no empty folder behind
            except OSError:
                pass
        if previews:
            raise RuntimeError(
                "Это трек SoundCloud Go+: без подписки отдаётся только 30-секундный отрывок, качать не стал."
                if len(previews) == 1 else preview_note
            )
        if loader_log.errors:
            reason, hopeless = explain_loader_error(loader_log.errors[0])
            raise (RuntimeError if hopeless else LoaderFailed)(f"Ничего не скачалось: {reason}")
        raise RuntimeError("Ничего не скачалось. Проверь ссылку или это уже лежит в папке.")
    if previews or loader_log.errors:
        plan["incomplete"] = True  # some track did not come down: not good enough to replace a folder
    if preview_note:
        on_progress(preview_note)
    if cut_chapters and len(fresh) == 1 and isinstance(downloaded, dict):
        chapters = chapters_from_info(downloaded)
        if len(chapters) >= 2:
            album = (downloaded.get("title") or fresh[0].stem or "").strip()
            channel = clean_channel(
                (downloaded.get("channel") or downloaded.get("uploader") or downloaded.get("creator") or "")
            )
            video_artist = (downloaded.get("artist") or downloaded.get("album_artist") or "").strip()
            album = strip_leading_artist(album, [video_artist, channel])
            src_codec, src_kbps = audio_stream_info(fresh[0], ffmpeg)
            made, cut_problems = split_mix(
                fresh[0], chapters, split_bitrate(src_codec, src_kbps, bitrate), ffmpeg, album, on_progress
            )
            src = fresh[0]
            if src.exists():
                src.unlink()
            for ext in (".jpg", ".jpeg", ".png", ".webp"):
                extra = src.with_suffix(ext)
                if extra.is_file():
                    extra.unlink()
            if cut_problems:
                plan["incomplete"] = True
                on_progress(f"Нарезано {len(made)}, не вышло: {len(cut_problems)}")
            write_mix_marker(destination, url, downloaded, chapters, album or shown)  # mix_marker_io
            on_progress("Микс настроен: порядок и обложка из YouTube")
            return str(destination)
        on_progress("Глав не нашёл, оставляю одним файлом")
    problems = []
    built = {"n": 0}
    built_lock = threading.Lock()

    def build_one(src):
        try:
            src_codec, src_kbps = audio_stream_info(src, ffmpeg)
            how, rate = audio_plan(src_codec, src_kbps, bitrate)
            encode_m4a(src, rate or bitrate, ffmpeg, copy_audio=(how == "copy"))
        except Exception as exc:
            problems.append(f"{src.name}: {exc}")
        with built_lock:
            built["n"] += 1
            now = built["n"]
        on_progress(f"Сборка {now}/{len(fresh)}")

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=DOWNLOAD_PARALLEL) as pool:  # each one is its own ffmpeg process
        list(pool.map(build_one, fresh))
    if problems:
        raise RuntimeError("Не все файлы собрались в выбранное качество:\n" + "\n".join(problems[:8]))
    return str(destination)


def iter_atoms(fileobj, start, end):
    pos = start
    while pos + 8 <= end:
        fileobj.seek(pos)
        header = fileobj.read(8)
        if len(header) < 8:
            return
        size = int.from_bytes(header[:4], "big")
        name = header[4:8]
        header_len = 8
        if size == 1:
            extra = fileobj.read(8)
            if len(extra) < 8:
                return
            size = int.from_bytes(extra, "big")
            header_len = 16
        elif size == 0:
            size = end - pos
        if size < header_len or pos + size > end:
            return
        yield name, pos + header_len, pos + size
        pos += size


def find_ilst(fileobj, start, end, in_meta=False, depth=0):
    if depth > 8:
        return None
    child_start = start + 4 if in_meta else start
    for name, atom_start, atom_end in iter_atoms(fileobj, child_start, end):
        if name == b"ilst":
            return atom_start, atom_end
        if name in {b"moov", b"udta", b"meta"}:
            found = find_ilst(fileobj, atom_start, atom_end, name == b"meta", depth + 1)
            if found:
                return found
    return None


def text_from_data(fileobj, start, end):
    for name, atom_start, atom_end in iter_atoms(fileobj, start, end):
        if name != b"data" or atom_end - atom_start < 8:
            continue
        fileobj.seek(atom_start)
        blob = fileobj.read(atom_end - atom_start)
        kind = int.from_bytes(blob[:4], "big") & 0xFFFFFF
        payload = blob[8:]
        if kind == 2:
            if payload.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = payload.decode("utf-16", errors="ignore")
            else:
                text = payload.decode("utf-16-be", errors="ignore")
        elif kind in (0, 1):
            text = payload.decode("utf-8", errors="ignore")
        else:
            continue
        text = text.replace("\x00", "").strip()
        if text:
            return text
    return ""


def track_pair_from_data(fileobj, start, end):
    for name, atom_start, atom_end in iter_atoms(fileobj, start, end):
        if name != b"data" or atom_end - atom_start < 12:
            continue
        fileobj.seek(atom_start)
        blob = fileobj.read(atom_end - atom_start)
        number = int.from_bytes(blob[10:12], "big") if len(blob) >= 12 else 0
        total = int.from_bytes(blob[12:14], "big") if len(blob) >= 14 else 0
        if number or total:
            return (str(number) if number else "", str(total) if total else "")
    return "", ""


def read_mp4_lenient(path):
    try:
        with open(path, "rb") as fileobj:
            fileobj.seek(0, os.SEEK_END)
            size = fileobj.tell()
            found = find_ilst(fileobj, 0, size)
            if not found:
                return None
            tags = {}
            for name, atom_start, atom_end in iter_atoms(fileobj, found[0], found[1]):
                if name == b"----":
                    label = ""
                    for child, child_start, child_end in iter_atoms(fileobj, atom_start, atom_end):
                        if child != b"name":
                            continue
                        fileobj.seek(child_start)
                        label = fileobj.read(child_end - child_start).decode("utf-8", "ignore").replace("\x00", "").strip()
                        break
                    label_key = re.sub(r"[\s_]+", "", label.upper())
                    mapped = {"ALBUM": "album", "GENRE": "genre", "YEAR": "date", "DATE": "date"}.get(label_key)
                    if mapped and mapped not in tags:
                        text = text_from_data(fileobj, atom_start, atom_end)
                        if text:
                            tags[mapped] = text[:4] if mapped == "date" else text
                    continue
                key = TEXT_ATOMS.get(name)
                if name == b"trkn":
                    number, total = track_pair_from_data(fileobj, atom_start, atom_end)
                    if number and "track" not in tags:
                        tags["track"] = number
                    if total and "total" not in tags:
                        tags["total"] = total
                    continue
                if not key or key in tags:
                    continue
                text = text_from_data(fileobj, atom_start, atom_end)
                if text:
                    tags[key] = text
    except Exception:
        return None
    artist = tags.get("artist") or tags.get("albumartist") or ""
    return (
        artist,
        tags.get("title", ""),
        tags.get("album", ""),
        tags.get("date", "")[:4],
        tags.get("genre", ""),
        tags.get("track", ""),
        tags.get("albumartist", ""),
        tags.get("total", ""),
    )


def cover_from_mp4(path):
    try:
        with open(path, "rb") as fileobj:
            fileobj.seek(0, os.SEEK_END)
            size = fileobj.tell()
            found = find_ilst(fileobj, 0, size)
            if not found:
                return None
            for name, atom_start, atom_end in iter_atoms(fileobj, found[0], found[1]):
                if name != b"covr":
                    continue
                for data_name, data_start, data_end in iter_atoms(fileobj, atom_start, atom_end):
                    if data_name != b"data" or data_end - data_start < 8:
                        continue
                    fileobj.seek(data_start)
                    image = fileobj.read(data_end - data_start)[8:]
                    if image.startswith((b"\xff\xd8", b"\x89PNG")):
                        return image
    except Exception:
        return None
    return None


def cover_from_mutagen(path):
    try:
        audio = MutagenFile(str(path))
    except Exception:
        return None
    if audio is None or audio.tags is None:
        return None
    tags = audio.tags
    if "covr" in tags and tags["covr"]:
        return bytes(tags["covr"][0])
    if hasattr(audio, "pictures") and audio.pictures:
        return audio.pictures[0].data
    for key in tags.keys():
        if str(key).startswith("APIC"):
            return tags[key].data
    return None


def cover_from_ffmpeg(path):
    ffmpeg = tool_path("ffmpeg")
    if not ffmpeg:
        return None
    fd, tmp_name = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        result = subprocess.run(
            [
                ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(path), "-map", "0:v:0", "-frames:v", "1", str(tmp),
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            return None
        return tmp.read_bytes()
    except Exception:
        return None
    finally:
        if tmp.exists():
            tmp.unlink()


def extract_cover(path):
    if path.suffix.lower() in MP4_SUFFIXES:
        data = cover_from_mp4(path)
        if data:
            return data
    data = cover_from_mutagen(path)
    if data:
        return data
    return cover_from_ffmpeg(path)


def embed_cover(path, image_bytes, tags):
    suffix = path.suffix.lower()
    if suffix in MP4_SUFFIXES:
        embed_mp4_ffmpeg(path, image_bytes, tags)
    elif suffix == ".mp3":
        embed_mp3(path, image_bytes)
    elif suffix == ".flac":
        embed_flac(path, image_bytes)
    else:
        raise RuntimeError("обложка для этого формата пока не поддерживается")
    strip_junk_tags(path)


def embed_mp4_ffmpeg(path, image_bytes, tags):
    ffmpeg = tool_path("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("поставь ffmpeg командой: brew install ffmpeg")
    image_suffix = ".png" if image_bytes.startswith(b"\x89PNG") else ".jpg"
    image_fd, image_name = tempfile.mkstemp(suffix=image_suffix)
    os.close(image_fd)
    image_path = Path(image_name)
    image_path.write_bytes(image_bytes)
    out_fd, out_name = tempfile.mkstemp(suffix=".m4a", dir=path.parent)
    os.close(out_fd)
    out_path = Path(out_name)
    cmd = [
        ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(path), "-i", str(image_path),
        "-map", "0:a:0", "-map", "1:v:0",
        "-c:a", "copy", "-c:v", "mjpeg",
        "-disposition:v:0", "attached_pic",
        "-map_metadata", "0",
    ]
    for key, value in zip(TAG_KEYS, tags):
        if value:
            cmd.extend(["-metadata", f"{key}={value}"])
        elif key == "genre":
            # -map_metadata keeps the old genre: one the table cleared (an uploader's name) has to go
            cmd.extend(["-metadata", "genre="])
    if len(tags) > 5 and tags[5]:
        total = tags[7] if len(tags) > 7 and tags[7] else ""
        shown = f"{tags[5]}/{total}" if total else tags[5]
        cmd.extend(["-metadata", f"track={shown}"])
    if len(tags) > 6 and tags[6]:
        cmd.extend(["-metadata", f"album_artist={tags[6]}"])
    cmd.extend(["-f", "mp4", str(out_path)])
    kept = {}
    try:  # ffmpeg drops freeform atoms (ARTISTS, KEY), sort names, iTunes ids and ratings: put them back after it
        old = MP4(str(path)).tags or {}
        given = ("\xa9ART", "\xa9nam", "\xa9alb", "\xa9day", "\xa9gen", "trkn", "aART", "covr")
        kept = {key: old[key] for key in old.keys() if key not in given}
    except Exception:
        kept = {}
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
            detail = (result.stderr or "").strip().splitlines()
            tail = detail[-3:] if detail else ["ffmpeg не смог записать обложку"]
            raise RuntimeError(" ".join(tail))
        os.replace(out_path, path)
        if kept:
            fresh = MP4(str(path))
            if fresh.tags is None:
                fresh.add_tags()
            for key, value in kept.items():
                if key not in fresh.tags:
                    fresh.tags[key] = value
            fresh.save()
    finally:
        if image_path.exists():
            image_path.unlink()
        if out_path.exists():
            out_path.unlink()


# Frames new in ID3 v2.4 that update_to_v23() would throw away. Sort names are read from v2.3 files too.
V24_KEPT = (
    "ASPI", "EQU2", "RVA2", "SEEK", "SIGN", "TDEN", "TDOR", "TDRL", "TDTG", "TMOO", "TPRO",
    "TSOA", "TSOP", "TSOT", "TSST",
)


def save_id3(tags, path):
    """Saves mp3 tags as ID3 v2.3 with the year in TYER/TDAT: Apple does not see the v2.4 TDRC there."""
    kept = [frame for name in V24_KEPT for frame in tags.getall(name)]
    date = tags.get("TDRC")
    tags.update_to_v23()
    for frame in kept:
        tags.add(frame)
    stamp = date.text[0] if date is not None and date.text else None
    if stamp is not None and stamp.year and stamp.month and not stamp.day:
        tags.add(date)  # v2.3 has no place for a month without a day: keep the full date next to TYER
    tags.save(path, v2_version=3)


def embed_mp3(path, image_bytes):
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    tags.delall("APIC")
    mime = "image/png" if image_bytes.startswith(b"\x89PNG") else "image/jpeg"
    tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=image_bytes))
    save_id3(tags, path)


def embed_flac(path, image_bytes):
    audio = FLAC(path)
    picture = Picture()
    picture.type = 3
    picture.mime = "image/png" if image_bytes.startswith(b"\x89PNG") else "image/jpeg"
    picture.data = image_bytes
    audio.clear_pictures()
    audio.add_picture(picture)
    audio.save()


def clear_cover(path):
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            return
        tags.delall("APIC")
        save_id3(tags, path)
    elif suffix == ".flac":
        audio = FLAC(path)
        audio.clear_pictures()
        audio.save()
    elif suffix in MP4_SUFFIXES:
        clear_mp4_cover(path)
    else:
        raise RuntimeError("обложку этого формата пока нельзя удалить")
    strip_junk_tags(path)


def clear_mp4_cover(path):
    ffmpeg = tool_path("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("поставь ffmpeg командой: brew install ffmpeg")
    fd, tmp_name = tempfile.mkstemp(suffix=".m4a", dir=path.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    cmd = [
        ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(path), "-map", "0:a:0", "-c", "copy", "-map_metadata", "0",
        "-f", "mp4", str(tmp),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            detail = (result.stderr or "").strip().splitlines()
            tail = detail[-3:] if detail else ["ffmpeg не смог убрать обложку"]
            raise RuntimeError(" ".join(tail))
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    try:
        audio = MP4(str(path))
        if audio.tags and "covr" in audio.tags:
            del audio.tags["covr"]
            audio.save()
    except Exception:
        pass


def rounded_cover(pixmap, size=None, radius=12):
    """Cover scaled for the side panel with smooth rounded corners (drawn at 2x for Retina)."""
    size = size or COVER_SIZE
    scale = 2
    fitted = pixmap.scaled(
        size * scale, size * scale,
        Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
    )
    out = QPixmap(fitted.size())
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(out.rect()), radius * scale, radius * scale)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, fitted)
    painter.end()
    out.setDevicePixelRatio(scale)
    return out


def prepare_menu(parent):
    menu = QMenu(parent)
    font = menu.font()
    font.setPointSize(13)
    menu.setFont(font)
    menu.setStyleSheet(MENU_STYLE)
    RoundedMask(menu)
    return menu


def atom_is_junk(key):
    text = str(key).casefold().replace("\xa9", "")
    tail = text.split(":")[-1].strip()
    names = {
        "cmt", "desc", "des", "ldes", "purl", "comment", "description", "synopsis",
        "podcastdesc", "podcast_desc", "too", "tool", "encoder", "encodedby", "encodingtool",
        "tsse", "tenc", "itunsmpb", "itunnorm", "itunpgap",
    }
    return text in names or tail in names or "podcast" in tail or tail in {"comment", "description", "too", "encoder"}


def strip_junk_tags(path: Path):
    suffix = path.suffix.lower()
    try:
        if suffix in MP4_SUFFIXES:
            audio = MP4(str(path))
            if not audio.tags:
                return
            changed = False
            for key in list(audio.tags.keys()):
                if atom_is_junk(key):
                    del audio.tags[key]
                    changed = True
            if changed:
                audio.save()
            return
        if suffix == ".mp3":
            try:
                tags = ID3(path)
            except ID3NoHeaderError:
                return
            tags.delall("COMM")
            tags.delall("TSSE")
            tags.delall("TENC")
            kept = []
            for frame in tags.getall("TXXX"):
                desc = (frame.desc or "").casefold()
                if atom_is_junk(desc) or "podcast" in desc:
                    continue
                kept.append(frame)
            tags.delall("TXXX")
            for frame in kept:
                tags.add(frame)
            save_id3(tags, path)
            return
        audio = MutagenFile(str(path), easy=True)
        if audio is None:
            return
        changed = False
        for key in ("comment", "description", "synopsis"):
            if key in audio:
                del audio[key]
                changed = True
        if changed:
            audio.save()
    except Exception:
        return
