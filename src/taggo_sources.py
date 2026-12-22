"""Where tags come from: iTunes, Apple Music, MusicBrainz, Genius, SoundCloud."""

import json
import re
import ssl
import time
import urllib.error

from taggo_base import (
    endpoint_on_hold, GENIUS_UA, http_bytes, _http_cache_get, http_get, http_json, JUNK_GENRES, off_ui,
    SilentDownloadLog, SOUNDCLOUD_CACHE,
)
from taggo_text import (
    base_title, canonical_album, clean_artist_name, labeled_year, loose_name, match_score,
    names_match, plain, release_year, strip_translit, titles_match, words,
)


def usable_genre(text):
    text = slash_genre(to_english_genre((text or "").strip()))
    if plain(text) in JUNK_GENRES:
        return ""
    if len(re.findall(r"[A-Za-z]", text)) < 2:
        return ""  # SoundCloud uploaders' own tags: 'V2', '</3' (R&B still passes)
    if re.search(r"[А-Яа-яЁё]", text):
        return ""
    return text


CANON_GENRE = {
    "hip hop rap": "Hip-Hop/Rap",
    "rap hip hop": "Hip-Hop/Rap",
    "hiphop rap": "Hip-Hop/Rap",
    "r b soul": "R&B/Soul",
    "rnb soul": "R&B/Soul",
    "rhythm and blues soul": "R&B/Soul",
    "drum and bass": "Drum & Bass",
    "drum bass": "Drum & Bass",
    "synth pop": "Synth-Pop",
    "k pop": "K-Pop",
    "j pop": "J-Pop",
    "lo fi": "Lo-Fi",
    "lofi": "Lo-Fi",
}


def slash_genre(text):
    text = (text or "").strip()
    if not text:
        return ""
    mapped = CANON_GENRE.get(plain(text.replace("&", " ")))
    if mapped:
        return mapped
    safe = re.sub(r"r\s*&\s*b", "\x00", text, flags=re.IGNORECASE)
    safe = re.sub(r"\s+&\s+", "/", safe)
    safe = re.sub(r"\s+and\s+", "/", safe, flags=re.IGNORECASE)
    safe = re.sub(r"\s*,\s*", "/", safe)
    safe = re.sub(r"\s*/\s*", "/", safe)
    safe = safe.replace("\x00", "R&B")
    parts = []
    seen = set()
    for part in safe.split("/"):
        part = re.sub(r"\s+", " ", part).strip(" -")
        if not part or part.casefold() in seen:
            continue
        seen.add(part.casefold())
        parts.append(part)
    return "/".join(parts)


GENRE_EN = {
    "альтернатива": "Alternative",
    "альтернативный": "Alternative",
    "альтернативный рок": "Alternative",
    "инди": "Indie",
    "инди рок": "Indie Rock",
    "инди поп": "Indie Pop",
    "хип хоп": "Hip-Hop/Rap",
    "хип хоп рэп": "Hip-Hop/Rap",
    "рэп": "Hip-Hop/Rap",
    "реп": "Hip-Hop/Rap",
    "русский рэп": "Hip-Hop/Rap",
    "русский хип хоп": "Hip-Hop/Rap",
    "поп": "Pop",
    "поп рок": "Pop Rock",
    "рок": "Rock",
    "хард рок": "Hard Rock",
    "панк": "Punk",
    "панк рок": "Punk",
    "метал": "Metal",
    "металл": "Metal",
    "танцевальная": "Dance",
    "танцевальная музыка": "Dance",
    "электроника": "Electronic",
    "электронная": "Electronic",
    "электронная музыка": "Electronic",
    "техно": "Techno",
    "хаус": "House",
    "дабстеп": "Dubstep",
    "эмбиент": "Ambient",
    "фонк": "Phonk",
    "дрилл": "Drill",
    "трэп": "Trap",
    "треп": "Trap",
    "соул": "R&B/Soul",
    "r b соул": "R&B/Soul",
    "рнб": "R&B/Soul",
    "джаз": "Jazz",
    "блюз": "Blues",
    "кантри": "Country",
    "классика": "Classical",
    "классическая": "Classical",
    "классическая музыка": "Classical",
    "саундтрек": "Soundtrack",
    "фолк": "Folk",
    "регги": "Reggae",
    "реггей": "Reggae",
    "латино": "Latin",
    "детская": "Children's Music",
    "детская музыка": "Children's Music",
    "мировая": "Worldwide",
    "авторская песня": "Singer/Songwriter",
    "шансон": "Chanson",
    "госпел": "Gospel",
    "христианская": "Christian",
    "комедия": "Comedy",
    "вокал": "Vocal",
}


def to_english_genre(text):
    text = (text or "").strip()
    if not text or not re.search(r"[А-Яа-яЁё]", text):
        return text
    mapped = GENRE_EN.get(plain(text))
    if mapped:
        return mapped
    parts = []
    for word in plain(text).split():
        if not re.search(r"[а-яё]", word):
            parts.append(word)
            continue
        eng = GENRE_EN.get(word)
        if not eng:
            return ""
        parts.append(eng)
    return " ".join(parts)


ALBUM_GENRE_CACHE = {}


SC_GENRE_CACHE = {}


def best_tag_name(tags):
    best = ""
    best_count = -1
    for tag in tags or []:
        if not isinstance(tag, dict):
            continue
        name = usable_genre(tag.get("name") or "")
        if not name:
            continue
        count = int(tag.get("count") or 0)
        if count >= best_count:
            best = name
            best_count = count
    return best


def itunes_genre(artist, title="", album=""):
    artist = strip_translit(artist or "")
    title = base_title(strip_translit(title or ""))
    album = canonical_album(album)
    want_artist = set(words(artist, drop_years=True))

    def from_items(items, require_title=False, require_album=False):
        for item in items:
            if require_title and not match_score(artist, title, item):
                continue
            got_artist = set(words(item.get("artist"), drop_years=True))
            if want_artist and got_artist and not (want_artist & got_artist):
                continue
            if require_album and album and item.get("album") and not names_match(item.get("album"), album):
                continue
            genre = usable_genre(item.get("genre"))
            if genre:
                return genre
        return ""

    try:
        if artist and title:
            genre = from_items(search_apple_music(artist, title), require_title=True)
            if genre:
                return genre
        if artist and album:
            genre = from_items(search_apple_music(artist, album), require_album=True)
            if genre:
                return genre
        if artist and title:
            genre = from_items(search_itunes(artist, title), require_title=True)
            if genre:
                return genre
        if artist and album:
            genre = from_items(
                itunes_songs({"term": f"{artist} {album}", "entity": "song", "limit": 15}),
                require_album=True,
            )
            if genre:
                return genre
        term = " ".join(part for part in (artist, album or title) if part)
        if term:
            genre = from_items(
                itunes_songs({"term": term, "entity": "album", "limit": 8}),
                require_album=bool(album),
            )
            if genre:
                return genre
    except Exception:
        return ""
    return ""


def itunes_artist_genre(artist, titles=(), album=""):
    """The artist's own genre on iTunes ('XXXTENTACION' -> 'Hip-Hop/Rap'): for an album that is
    only on SoundCloud, one genre for every track instead of a guess per track.
    Several artists share a name ('ROCKET': an Alternative band and four rappers): then only the one whose
    catalog has one of our titles or our album counts, else the only one with exactly our name, else the
    genre of at least 2 of 3 of them, else none: no genre is better than a coin toss."""
    artist = strip_translit(artist or "").strip()
    if not artist:
        return ""
    try:
        items = itunes_songs({"term": artist, "entity": "musicArtist", "limit": 10})
    except Exception:
        return ""
    same = [item for item in items if names_match(item.get("artist") or "", artist) and usable_genre(item.get("genre"))]
    if not same:
        return ""
    if len(same) == 1:
        return usable_genre(same[0].get("genre"))
    titles = [base_title(strip_translit(title or "")) for title in titles if title]
    album = canonical_album(album or "")
    if titles or album:
        for item in same:
            artist_id = item.get("artist_id")
            if not artist_id:
                continue
            try:
                payload = http_json(
                    "https://itunes.apple.com/lookup?"
                    + urllib.parse.urlencode({"id": artist_id, "entity": "song", "limit": 200})
                )
            except Exception:
                continue
            for song in payload.get("results", []):
                if song.get("wrapperType") != "track":
                    continue
                if any(titles_match(title, song.get("trackName") or "") for title in titles) or (
                    album and names_match(canonical_album(song.get("collectionName") or ""), album)
                ):
                    return usable_genre(item.get("genre"))
    # 'XXXTENTACION' and 'The WAV3 Xxxtentacion': the one with exactly our name
    exact = [item for item in same if plain(item.get("artist") or "") == plain(artist)]
    if len(exact) == 1:
        return usable_genre(exact[0].get("genre"))
    # nobody's catalog has our songs (JUMP SHOTS is on no store): the genre of a clear majority of the
    # artists with that name, 2 of 3 or more ('Cochise': six rappers, three rock bands)
    counts = {}
    for item in same:
        genre = usable_genre(item.get("genre"))
        counts[genre] = counts.get(genre, 0) + 1
    genre, count = max(counts.items(), key=lambda pair: pair[1])
    return genre if count * 3 >= len(same) * 2 else ""


def musicbrainz_genre(artist, title):
    if not artist and not title:
        return ""
    try:
        found = search_musicbrainz(artist, title)
    except Exception:
        return ""
    for item in found:
        if title and not titles_match(title, item.get("title")):
            continue
        if artist and not (set(words(artist, drop_years=True)) & set(words(item.get("artist"), drop_years=True))):
            continue
        genre = usable_genre(item.get("genre"))
        if genre:
            return genre
        mbid = item.get("mbid") or ""
        if not mbid:
            continue
        try:
            data = http_json(
                f"https://musicbrainz.org/ws/2/recording/{mbid}?inc=genres+tags&fmt=json"
            )
        except Exception:
            continue
        genre = best_tag_name(data.get("genres")) or best_tag_name(data.get("tags"))
        if genre:
            return genre
    return ""


def lookup_genre(artist, title="", album="", allow_soundcloud=True):
    album_name = canonical_album(album)
    album_key = (loose_name(artist), loose_name(album_name)) if album_name else None
    if album_key and album_key in ALBUM_GENRE_CACHE:
        return ALBUM_GENRE_CACHE[album_key]
    genre = itunes_genre(artist, title, album_name)
    if not genre:
        genre = musicbrainz_genre(artist, title or album_name)
    if genre:
        if album_key:
            ALBUM_GENRE_CACHE[album_key] = genre
        return genre
    if not title or not allow_soundcloud:
        return ""
    genre = soundcloud_genre(artist, title)
    return genre


def itunes_songs(params):
    url = "https://itunes.apple.com/search?" + urllib.parse.urlencode(params)
    payload = http_json(url)
    results = []
    for item in payload.get("results", []):
        artwork = (item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
        total = item.get("trackCount") or 0
        album_name = item.get("collectionName") or ""
        release = ""
        if total == 1 or re.search(r"(?:-\s*|\(\s*|\[\s*)single\b", album_name, re.IGNORECASE):
            release = "single"
        elif total > 1:
            release = "album"
        results.append(
            {
                "source": "iTunes",
                "artist": item.get("artistName") or "",
                "title": item.get("trackName") or "",
                "album": album_name,
                "year": (item.get("releaseDate") or "")[:4],
                "genre": item.get("primaryGenreName") or "",
                "cover": artwork,
                "track": str(item.get("trackNumber") or ""),
                "total": str(total or ""),
                "album_artist": item.get("collectionArtistName") or "",
                "release": release,
                "artist_id": item.get("artistId") or "",
            }
        )
    return results


def search_artist_catalog(artist):
    token = " ".join(words(artist, drop_years=True)[:3]) or (artist or "").strip()
    if not token:
        return []
    try:
        results = itunes_songs(
            {"term": token, "entity": "song", "attribute": "artistTerm", "limit": 200}
        )
    except Exception:
        results = []
    if results:
        return results
    try:
        return itunes_songs({"term": token, "entity": "song", "limit": 200})
    except Exception:
        return []


def search_itunes(artist, title):
    term = " ".join(part for part in (artist, title) if part)
    if not term:
        return []
    return itunes_songs({"term": term, "entity": "song", "limit": 30})


APPLE_TOKEN = {"value": "", "js": ""}


def apple_music_token(force=False):
    if APPLE_TOKEN["value"] and not force:
        return APPLE_TOKEN["value"]
    page = http_bytes("https://music.apple.com/ru", GENIUS_UA).decode("utf-8", "replace")
    found = re.search(r"/assets/(index~[a-z0-9]+\.js)", page)
    if not found:
        return ""
    js_name = found.group(1)
    script = http_bytes("https://music.apple.com/assets/" + js_name, GENIUS_UA).decode("utf-8", "replace")
    token = re.search(r'qa="(eyJ[^"]+)"', script)
    if not token:
        return ""
    APPLE_TOKEN["value"] = token.group(1)
    APPLE_TOKEN["js"] = js_name
    return APPLE_TOKEN["value"]


def apple_json(url):
    token = apple_music_token()
    if not token:
        return {}

    def fetch(bearer):
        headers = {
            "Authorization": "Bearer " + bearer,
            "Origin": "https://music.apple.com",
            "User-Agent": GENIUS_UA,
        }
        return json.loads(http_get(url, headers).decode())  # shared keep-alive pool, certificate fallback inside

    try:
        return off_ui(fetch, token)
    except urllib.error.HTTPError as exc:
        if exc.code != 401:
            raise
        fresh = apple_music_token(force=True)
        if not fresh:
            raise
        return off_ui(fetch, fresh)


def apple_song_item(song):
    attrs = song.get("attributes") or {}
    genre = ""
    for name in attrs.get("genreNames") or []:
        genre = usable_genre(name)
        if genre:
            break
    cover = ((attrs.get("artwork") or {}).get("url") or "").replace("{w}", "600").replace("{h}", "600")
    album_name = attrs.get("albumName") or ""
    total = attrs.get("trackCount") or 0
    release = ""
    if total == 1 or re.search(r"(?:-\s*|\(\s*|\[\s*)single\b", album_name, re.IGNORECASE):
        release = "single"
    elif total > 1:
        release = "album"
    return {
        "source": "Apple Music",
        "artist": attrs.get("artistName") or "",
        "title": attrs.get("name") or "",
        "album": album_name,
        "year": (attrs.get("releaseDate") or "")[:4],
        "genre": genre,
        "cover": cover,
        "track": str(attrs.get("trackNumber") or ""),
        "total": str(total or ""),
        "release": release,
    }


def search_apple_music(artist, title):
    term = " ".join(part for part in (artist, title) if part).strip()
    if not term:
        return []
    found = []
    seen = set()
    for store in ("ru", "us"):
        url = "https://amp-api.music.apple.com/v1/catalog/%s/search?%s" % (
            store,
            urllib.parse.urlencode({"term": term, "types": "songs", "limit": 25}),
        )
        try:
            payload = apple_json(url)
        except Exception:
            continue
        songs = (((payload.get("results") or {}).get("songs") or {}).get("data")) or []
        for song in songs:
            item = apple_song_item(song)
            key = (item["artist"].casefold(), item["title"].casefold(), item["album"].casefold())
            if not item["title"] or key in seen:
                continue
            seen.add(key)
            found.append(item)
        if found:
            break
    return found


def search_musicbrainz(artist, title):
    parts = []
    if title:
        parts.append('recording:"%s"' % title.replace('"', ""))
    if artist:
        parts.append('artist:"%s"' % artist.replace('"', ""))
    if not parts:
        return []
    url = "https://musicbrainz.org/ws/2/recording?" + urllib.parse.urlencode(
        {"query": " AND ".join(parts), "fmt": "json", "limit": 5}
    )
    payload = http_json(url)
    results = []
    for recording in payload.get("recordings", []):
        credit = recording.get("artist-credit") or []
        name = ""
        for part in credit:
            if isinstance(part, dict):
                name += (part.get("name") or "") + (part.get("joinphrase") or "")
        releases = recording.get("releases") or []
        chosen = None
        chosen_score = -1
        for release in releases:
            group = ((release.get("release-group") or {}).get("primary-type") or "").casefold()
            total = 0
            for medium in release.get("media") or []:
                total += int(medium.get("track-count") or 0)
            if not total:
                total = int(release.get("track-count") or 0)
            score = total
            if group == "album":
                score += 20
            elif group == "ep":
                score += 10
            elif group == "single":
                score -= 5
            if score > chosen_score:
                chosen = (release, total, group)
                chosen_score = score
        release, total, group = chosen if chosen else ({}, 0, "")
        year = (release.get("date") or "")[:4]
        # the fullest edition is often a later reissue (2025 vinyl of a 2017 album): the year is the
        # earliest edition of that same album, never the reissue's
        group_id = (release.get("release-group") or {}).get("id") or ""
        title_key = plain(release.get("title") or "")
        for other in releases:
            same = (group_id and ((other.get("release-group") or {}).get("id") or "") == group_id) or (
                title_key and plain(other.get("title") or "") == title_key
            )
            other_year = (other.get("date") or "")[:4]
            if same and other_year.isdigit() and len(other_year) == 4 and (
                not (year.isdigit() and len(year) == 4) or other_year < year
            ):
                year = other_year
        release_id = release.get("id") or ""
        cover = (
            f"https://coverartarchive.org/release/{release_id}/front-500"
            if release_id
            else ""
        )
        kind = "single" if group == "single" or total == 1 else ("album" if total > 1 or group == "album" else "")
        results.append(
            {
                "source": "MusicBrainz",
                "artist": name.strip(),
                "title": recording.get("title") or "",
                "album": release.get("title") or "",
                "year": year,
                "genre": best_tag_name(recording.get("genres") or recording.get("tags")),
                "cover": cover,
                "track": "",
                "total": str(total or ""),
                "release": kind,
                "mbid": recording.get("id") or "",
            }
        )
    return results


def genius_search_json(query, kind="song"):
    """Genius search answer shaped like /api/search/multi. When multi is rate-limited (429),
    the per-type search (/api/search/song, /artist, /album) answers instead: those have their own limit."""
    q = urllib.parse.urlencode({"q": query})
    multi = "https://genius.com/api/search/multi?" + q
    if not endpoint_on_hold(multi) or _http_cache_get((multi, GENIUS_UA)) is not None:
        try:
            return http_json(multi, GENIUS_UA)
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 503):
                raise
    payload = http_json("https://genius.com/api/search/%s?%s" % (kind, q), GENIUS_UA)
    sections = []
    for section in (payload.get("response") or {}).get("sections") or []:
        if section.get("type") != kind:
            continue
        for hit in section.get("hits") or []:
            if isinstance(hit.get("result"), dict):
                hit["result"].setdefault("_type", kind)
        sections.append(section)
    return {"response": {"sections": sections}}


def _search_genius_raw(artist, title, details=True, need=None):
    term = " ".join(part for part in (artist, title) if part)
    payload = genius_search_json(term, "song")
    songs = []
    seen = set()
    for section in payload.get("response", {}).get("sections", []):
        if section.get("type") not in ("song", "top_hit"):
            continue
        for hit in section.get("hits", []):
            result = hit.get("result") or {}
            if result.get("_type") != "song":
                continue
            song_id = result.get("id")
            if not song_id or song_id in seen:
                continue
            seen.add(song_id)
            songs.append(result)
            if len(songs) >= 6:
                break
        if len(songs) >= 6:
            break

    results = []
    for song in songs:
        cover = song.get("song_art_image_url") or ""
        album_name = ""
        album_path = ""
        search_album = song.get("album") or {}
        if isinstance(search_album, dict):
            album_name = search_album.get("name") or ""
            album_path = search_album.get("api_path") or ""
        else:
            search_album = {}
        year = release_year(song, search_album)
        album_year = ""
        lyrics_state = song.get("lyrics_state") or ""
        api_path = song.get("api_path") or ""
        if api_path and details and (need is None or need(song.get("title") or "")):
            try:
                detail = http_json("https://genius.com/api" + api_path, GENIUS_UA)
                info = detail.get("response", {}).get("song") or {}
                album = info.get("album") or {}
                album_name = album.get("name") or ""
                album_path = album.get("api_path") or ""
                cover = album.get("cover_art_url") or info.get("song_art_image_url") or cover
                found_year = release_year(info, album)
                if found_year:
                    year = found_year
                album_year = release_year(album)  # the album's own date, not the song's (a single may be earlier)
                if info.get("lyrics_state"):
                    lyrics_state = info.get("lyrics_state") or lyrics_state
            except Exception:
                pass
        results.append(
            {
                "source": "Genius",
                "artist": song.get("artist_names") or "",  # mix_artist_source
                "title": song.get("title") or "",
                "album": album_name,
                "year": year,
                "genre": "",
                "cover": cover,
                "track": "",
                "path": song.get("path") or "",
                "api_path": api_path,
                "album_path": album_path,
                "song_id": song.get("id"),
                "lyrics_state": lyrics_state,
                "album_year": album_year,
            }
        )
    return results


def enrich_genius_song(item):
    if not item or item.get("source") != "Genius":
        return item
    api_path = item.get("api_path") or ""
    if not api_path:
        return item
    if item.get("album") and item.get("year") and item.get("artist") and item.get("cover"):
        return item
    try:
        detail = http_json("https://genius.com/api" + api_path, GENIUS_UA)
    except Exception:
        return item
    info = detail.get("response", {}).get("song") or {}
    if not info:
        return item
    item = dict(item)
    album = info.get("album") or {}
    if album.get("name"):
        item["album"] = album.get("name") or ""
    if album.get("api_path"):
        item["album_path"] = album.get("api_path") or ""
    cover = album.get("cover_art_url") or info.get("song_art_image_url") or ""
    if cover:
        item["cover"] = cover
    found_year = release_year(info, album)
    if release_year(album):
        item["album_year"] = release_year(album)
    if found_year:
        item["year"] = found_year
    elif not item.get("year"):
        stated = labeled_year(info.get("title") or "")
        if stated:
            item["year"] = stated
    if info.get("artist_names"):
        item["artist"] = info.get("artist_names")  # mix_artist_source
    if info.get("title"):
        item["title"] = info.get("title")
    return item


def search_genius_albums(query):
    payload = genius_search_json(query, "album")
    albums = []
    seen = set()
    for section in payload.get("response", {}).get("sections", []):
        if section.get("type") != "album":
            continue
        for hit in section.get("hits", []):
            result = hit.get("result") or {}
            api_path = result.get("api_path") or ""
            if not api_path or api_path in seen:
                continue
            seen.add(api_path)
            albums.append(
                {
                    "name": result.get("name") or "",
                    "artist": result.get("primary_artist_names") or "",
                    "api_path": api_path,
                    "cover": result.get("cover_art_url") or "",
                }
            )
            if len(albums) >= 4:
                return albums
    return albums


def genius_album_tracks(api_path):
    detail = http_json("https://genius.com/api" + api_path, GENIUS_UA)
    album = detail.get("response", {}).get("album") or {}
    year = str((album.get("release_date_components") or {}).get("year") or "")
    cover = album.get("cover_art_url") or ""
    name = album.get("name") or ""
    artist = album.get("primary_artist_names") or ""
    tracks_payload = http_json("https://genius.com/api" + api_path + "/tracks?per_page=50", GENIUS_UA)
    items = []
    for track in tracks_payload.get("response", {}).get("tracks") or []:
        song = track.get("song") or {}
        title = song.get("title") or ""
        if not title:
            continue
        parts = song.get("release_date_components") or {}
        items.append(
            {
                "source": "Genius",
                "artist": song.get("artist_names") or artist,  # mix_artist_source
                "album_artist": artist,
                "title": title,
                "album": name,
                "year": year or str(parts.get("year") or ""),
                "genre": "",
                "cover": cover or song.get("song_art_image_url") or "",
                "track": str(track.get("number") or ""),
                # 'complete', 'incomplete' (the page is there, nobody typed the lyrics in), 'unreleased'
                "lyrics_state": "instrumental" if song.get("instrumental") else (song.get("lyrics_state") or ""),
            }
        )
    count = len(items)
    kind = "album" if count > 1 else "single"
    for item in items:
        item["total"] = str(count or "")
        item["release"] = kind
    return items


def genius_track_number(album_path, title, song_id=None):
    if not album_path:
        return ""
    loose = ""
    page = 1
    while page <= 4:
        url = "https://genius.com/api" + album_path + "/tracks?" + urllib.parse.urlencode(
            {"per_page": 50, "page": page}
        )
        try:
            payload = http_json(url, GENIUS_UA)
        except Exception:
            return loose
        tracks = payload.get("response", {}).get("tracks") or []
        if not tracks:
            break
        for index, track in enumerate(tracks):
            song = track.get("song") or {}
            raw = track.get("number")
            if raw in (None, "", 0, "0"):
                raw = (page - 1) * 50 + index + 1
            digits = re.search(r"\d+", str(raw))
            if not digits:
                continue
            number = str(int(digits.group(0)))
            if song_id and str(song.get("id")) == str(song_id):
                return number
            song_title = song.get("title") or ""
            if title and plain(song_title) == plain(title):
                return number
            if title and not loose and titles_match(title, song_title):
                loose = number
        if len(tracks) < 50:
            break
        page += 1
    return loose


def search_soundcloud(artist, title):
    query = " ".join(part for part in (clean_artist_name(artist) or artist, title) if part)
    if not query:
        return [], ""
    try:
        import yt_dlp
    except ImportError:
        return [], "нет yt-dlp"
    cached = SOUNDCLOUD_CACHE.get(query)
    if cached is not None:
        return [dict(item) for item in cached], ""
    # extract_flat: one search request instead of one more request per result (~0.5s instead of ~10s);
    # the search answer already holds title, uploader, artists, genres, date and artwork
    options = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "noplaylist": False,
        "extract_flat": "in_playlist",
        "logger": SilentDownloadLog(),
    }
    def lookup():
        with yt_dlp.YoutubeDL(options) as ydl:
            try:
                # yt-dlp sends a HEAD request per result to check the "original" artwork's extension
                # (~9 s a search). The search only needs t500x500, so this one extractor instance skips
                # "original"; the class is left alone, so downloads from SoundCloud keep the full artwork.
                search = ydl.get_info_extractor("SoundcloudSearch")
                search._ARTWORK_MAP = {k: v for k, v in search._ARTWORK_MAP.items() if k != "original"}
            except Exception:
                pass
            return ydl.extract_info("scsearch10:" + query, download=False)

    try:
        info = off_ui(lookup)
    except Exception as exc:
        return [], str(exc)
    results = []
    for entry in (info or {}).get("entries") or []:
        if not entry:
            continue
        cover = entry.get("thumbnail") or ""
        for thumb in entry.get("thumbnails") or []:
            url = thumb.get("url") or ""
            if "t500x500" in url or "-original." in url:
                cover = url
                break
        artists = ", ".join(str(a) for a in (entry.get("artists") or []) if a)
        name = entry.get("artist") or artists or entry.get("uploader") or entry.get("creator") or ""
        track = entry.get("track") or entry.get("title") or ""
        if " - " in track:
            left, right = track.split(" - ", 1)
            if not name or plain(left) in plain(name) or plain(name) in plain(left):
                name = name or left.strip()
                track = right.strip()
        uploaded = str(entry.get("upload_date") or "")
        if not uploaded and entry.get("timestamp"):
            try:
                uploaded = time.strftime("%Y%m%d", time.gmtime(int(entry["timestamp"])))
            except (TypeError, ValueError, OverflowError):
                uploaded = ""
        genres = entry.get("genres") or []
        genre = entry.get("genre") or (str(genres[0]) if genres else "")
        results.append(
            {
                "source": "SoundCloud",
                "artist": name.strip(),
                "title": track.strip(),
                "album": "",
                "year": uploaded[:4],
                "genre": genre,
                "cover": cover,
                "track": "",
            }
        )
    if info is not None:
        SOUNDCLOUD_CACHE[query] = [dict(item) for item in results]
    return results, ""


def soundcloud_genre(artist, title):
    title = base_title(strip_translit(title or ""))
    artist = strip_translit(artist or "")
    if not title:
        return ""
    key = (loose_name(artist), loose_name(title))
    if key in SC_GENRE_CACHE:
        return SC_GENRE_CACHE[key]
    found, _error = search_soundcloud(artist, title)
    genre = ""
    want = set(words(artist, drop_years=True))
    for item in found:
        if not titles_match(title, item.get("title")):
            continue
        got = set(words(item.get("artist"), drop_years=True))
        if want and got and not (want & got):
            continue
        genre = usable_genre(item.get("genre"))
        # an uploader's own name in the genre field ('BLACK KRAY'), not a genre
        if genre and set(words(genre, drop_years=True)) <= (want | got):
            genre = ""
        if genre:
            break
    SC_GENRE_CACHE[key] = genre
    return genre


WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}
