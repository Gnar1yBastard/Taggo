"""Lyrics from Genius."""

import json
import re
import time
from pathlib import Path

from mutagen import File as MutagenFile

from taggo_base import (
    GENIUS_UA, http_bytes, http_json, MP4_SUFFIXES,
)
from taggo_text import (
    artist_overlaps, base_title, credit_has_name, dash_to_paren, is_placement_note, main_credit,
    norm_phrase, note_without_artist, paren_bits, peel_feat, phrase_close, plain,
    same_mix_title, split_guests, squeezed, strip_media_ext, strip_translit, titles_match,
    VERSION_NOTE_WORDS,
)
from taggo_sources import (
    _search_genius_raw,
)

# what the last lyrics search learned: "instrumental", "unreleased", "empty" or ""
_LYRICS_NOTE = ""


def direct_mp4_lyrics(artist, title):
    raw = strip_media_ext(title or "").strip()
    if "(" in raw or "[" in raw or len(squeezed(raw)) < 12:
        return ""
    who = re.sub(r"[^0-9A-Za-z]+", "", main_credit(artist) or artist or "")
    song = re.sub(r"[^0-9A-Za-z]+", "", raw).lower()
    if not who or not song:
        return ""
    artist_bit = who[:1].upper() + who[1:].lower()
    for url in (
        f"https://genius.com/{artist_bit}-{song}mp4-lyrics",
        f"https://genius.com/{who}-{song}mp4-lyrics",
    ):
        try:
            html = http_bytes(url, GENIUS_UA).decode("utf-8", "replace")
        except Exception:
            continue
        if "data-lyrics-container" not in html:
            continue
        text = lyrics_from_html(html)
        if text:
            return text
    return ""


def lyrics_from_html(html):
    global _LYRICS_NOTE
    import html as htmlmod
    page_blob = (html or "").casefold()
    page_says_instrumental = (
        "this song is an instrumental" in page_blob
        or re.search(r"this song is an[\s\S]{0,160}instrumental", page_blob) is not None
        or re.search(r'"instrumental"\s*:\s*true', page_blob) is not None
        or re.search(r'"lyrics_state"\s*:\s*"instrumental"', page_blob) is not None
    )

    blocks = []
    needle = 'data-lyrics-container="true"'
    start = 0
    while True:
        idx = html.find(needle, start)
        if idx < 0:
            break
        tag_start = html.rfind("<div", start, idx)
        if tag_start < 0:
            start = idx + len(needle)
            continue
        open_end = html.find(">", idx)
        if open_end < 0:
            break
        pos = open_end + 1
        depth = 1
        while pos < len(html) and depth:
            next_open = html.find("<div", pos)
            next_close = html.find("</div>", pos)
            if next_close < 0:
                break
            if 0 <= next_open < next_close:
                depth += 1
                pos = next_open + 4
            else:
                depth -= 1
                if depth == 0:
                    blocks.append(html[open_end + 1:next_close])
                pos = next_close + 6
        start = max(pos, idx + len(needle))
    if not blocks:
        return ""
    text = "\n".join(blocks)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(div|span|a|p|h1|h2|h3)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = htmlmod.unescape(text)
    text = text.replace("\xa0", " ")
    lines = []
    for raw in text.splitlines():
        line = re.sub(r"[ \t]+", " ", raw).strip()
        if not line:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        folded = line.casefold()
        if re.fullmatch(r"\d+\s+contributors?", folded):
            continue
        if "contributor" in folded and "[" not in line and len(line) < 80:
            continue
        if re.fullmatch(r".{1,80} lyrics", folded) and "[" not in line:
            continue
        if re.search(r"текст\s+(?:к\s+)?песни", folded):
            continue
        if folded in {"embed", "you might also like", "see more", "read more", "read less", "less", "cancel"}:
            continue
        lines.append(line)
    while lines and lines[-1] == "":
        lines.pop()
    while lines and lines[0] == "":
        lines.pop(0)
    header = re.compile(r"^\[[^\[\]\n]{1,80}\]$")
    for index, line in enumerate(lines):
        if header.match(line):
            lines = lines[index:]
            break
    while lines and lines[0] == "":
        lines.pop(0)
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not cleaned or "contributor" in cleaned.casefold() and "[" not in cleaned and len(cleaned) < 80:
        if page_says_instrumental:
            _LYRICS_NOTE = "instrumental"
        return ""
    _LYRICS_NOTE = ""
    return cleaned


MIX_NUM_TO_DIGIT = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
                    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}


MIX_DIGIT_TO_NUM = {v: k for k, v in MIX_NUM_TO_DIGIT.items()}


def _mix_title_variants(title):
    words_in = (title or "").split()
    if not words_in:
        return []
    left, right = [], []
    for w in words_in:
        key = plain(w)
        left.append(MIX_NUM_TO_DIGIT.get(key, w))
        right.append(MIX_DIGIT_TO_NUM.get(key, w))
    out = []
    for cand in (" ".join(left), " ".join(right)):
        if cand and cand != title and cand not in out:
            out.append(cand)
    return out


def camel_spaced(title):
    text = (title or "").replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"(?<=[a-zа-яё])(?=[A-ZА-ЯЁ])", " ", text)
    text = re.sub(r"(?<=[A-ZА-ЯЁ])(?=[A-ZА-ЯЁ][a-zа-яё])", " ", text)
    text = re.sub(r"[,/_]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if text and " " in text and text != (title or "").strip():
        return text
    return ""


def search_genius(artist, title, details=True):
    # the song page (album, year, cover) only for songs whose title fits: collect_results throws
    # the others away right after the search, so their pages were wasted requests (~6 per search)
    need = (lambda got: titles_match(title, got)) if (title or "").strip() else None
    items = list(_search_genius_raw(artist, title, details=details, need=need) or [])
    seen = {i.get("path") or i.get("title") for i in items}
    variants = list(_mix_title_variants(title))
    spaced = camel_spaced(title)
    if spaced and spaced not in variants:
        variants.append(spaced)
    for variant in variants:
        try:
            extra = _search_genius_raw(artist, variant, details=details, need=need)
        except Exception:
            continue
        for it in extra or []:
            key = it.get("path") or it.get("title")
            if key in seen:
                continue
            seen.add(key)
            items.append(it)
        time.sleep(0.04)
    return items


def paren_note_match(query, got, artist=""):
    """1 when the found title carries the same version note as the query, e.g. (Solo) vs (Fakemink Solo)."""
    _q_out, q_in = paren_bits(query)
    _g_out, g_in = paren_bits(got)
    q_notes = {note_without_artist(part, artist) for part in q_in}
    g_notes = {note_without_artist(part, artist) for part in g_in}
    return 1 if q_notes == g_notes else 0


def lyrics_title_rank(query, got, artist=""):
    q_out, q_in = paren_bits(query)
    g_out, g_in = paren_bits(got)
    exact = phrase_close(query, got)
    swap = False
    if len(q_in) == 1 and len(g_in) == 1:
        swap = phrase_close(q_out, g_in[0]) and phrase_close(q_in[0], g_out)
    q_notes = [note_without_artist(part, artist) for part in q_in]
    clean_out = phrase_close(q_out, g_out) and all(
        note_without_artist(part, artist) in q_notes for part in g_in
    )
    inside_hit = False
    if not g_in:
        for part in q_in:
            if len(norm_phrase(part).replace(" ", "")) < 4:
                continue
            if phrase_close(part, g_out):
                inside_hit = True
    paren_holds = False
    if not q_in and len(norm_phrase(query).split()) >= 2:
        for part in g_in:
            if phrase_close(query, part):
                paren_holds = True
    if not (exact or swap or clean_out or inside_hit or paren_holds):
        return None
    return (
        1 if exact else 0,
        1 if swap else 0,
        1 if clean_out else 0,
        1 if paren_holds else 0,
        1 if inside_hit else 0,
    )


def lyrics_search_queries(title):
    queries = []

    def add(text):
        text = re.sub(r"\s+", " ", (text or "")).strip(" -")
        if text and text not in queries:
            queries.append(text)

    add(title)
    outside, parts = paren_bits(title)
    add(outside)
    for part in parts:
        if outside and is_placement_note(part):
            continue  # '(interlude)' is no other name to search for
        add(part)
        if outside:
            add(f"{part} ({outside})")
    for text in list(queries):
        if re.search(r"\band\b", text, re.IGNORECASE):
            add(re.sub(r"\band\b", "&", text, flags=re.IGNORECASE))
        if "&" in text:
            add(text.replace("&", "and"))
    return queries


def lyrics_alt_name_ok(query, got, artist=""):
    """'Piguet Drip' -> 'Piguet Drip (Sessions)', 'Christian Mingle' -> 'Christian Mingle (Rockstar Rap)':
    same main title, the page only adds another name. Version notes (Solo Edit, Live, Remix...) do not count."""
    q_out, q_in = paren_bits(query)
    g_out, g_in = paren_bits(got)
    if not g_in or not phrase_close(q_out, g_out):
        return False
    q_notes = {note_without_artist(part, artist) for part in q_in}
    g_notes = {note_without_artist(part, artist) for part in g_in}
    if not q_notes <= g_notes:
        return False
    for note in g_notes - q_notes:
        if set(note.split()) & (VERSION_NOTE_WORDS | {"remix", "remixed", "mix", "freestyle", "snippet"}):
            return False
    return True


def guest_in_credit(guest, credit):
    """'rxpeso' is credited in 'Playboi Carti (Ft. RX PESO)'."""
    if artist_overlaps(guest, credit):
        return True
    flat = squeezed(guest)
    return len(flat) >= 4 and flat in squeezed(credit)


def lyric_lines(text):
    return sum(1 for line in (text or "").splitlines() if line.strip() and not line.strip().startswith("["))


def _genius_lyrics_impl(artist, title):
    artist = strip_translit(artist or "")
    raw_title = strip_translit(title or "")
    title = dash_to_paren(base_title(raw_title))
    # '(with G Herbo)' and 'feat. RX PESO' are guest credits, not part of the name
    guests = [g.strip() for g in re.findall(r"[\(\[]\s*with\s+([^)\]]+)[\)\]]", title, flags=re.I)]
    guests += split_guests(peel_feat(raw_title)[1])
    title = re.sub(r"\s*[\(\[]\s*with\s+[^)\]]+[\)\]]", "", title, flags=re.I).strip()
    if not title:
        return ""
    found = []
    seen = set()
    queries = list(lyrics_search_queries(title))
    for lyrics_q in list(queries):
        # Genius search finds 'i promise u' for 'i promise you' but nothing for 'i promise you!'
        soft = re.sub(r"\s+", " ", re.sub(r"[!¡?]+", " ", lyrics_q)).strip()
        if soft and soft not in queries:
            queries.append(soft)
    for lyrics_q in queries:
        try:
            batch = search_genius(artist, lyrics_q, details=False)
        except Exception:
            continue
        for item in batch or []:
            key = item.get("path") or item.get("title")
            if key in seen:
                continue
            seen.add(key)
            found.append(item)
        time.sleep(0.04)
    ranked = []
    for item in found:
        got_title = item.get("title") or ""
        who = item.get("artist") or ""
        rank = lyrics_title_rank(title, got_title, artist)
        overlap = artist_overlaps(artist, who)
        if rank is None:
            # another name for the same song, only from the same artist and only as a fallback
            if artist.strip() and overlap and lyrics_alt_name_ok(title, got_title, artist):
                rank = (-1, 0, 0, 0, 0)
            else:
                continue
        if not overlap and not rank[0]:
            continue
        if artist.strip() and not overlap and not credit_has_name(who, artist):
            # same title by someone else ('Light Switch' by Charlie Puth for a Juice WRLD track)
            continue
        version = paren_note_match(title, got_title, artist) if rank[0] >= 0 else 0
        score = 1 if overlap else 0
        if guests and any(guest_in_credit(guest, who) for guest in guests):
            score = 2  # the page credits the guest from '(with X)'
        ranked.append(((rank[0], version) + tuple(rank[1:]), score, item))
    if not ranked and artist.strip():
        # 'Woah (A Take)' / '(B Take)' / '(C Take)': which one is in the file is unknown,
        # they share the song, so take the most complete one rather than nothing
        main = paren_bits(title)[0]
        takes = []
        for item in found:
            got_main, got_notes = paren_bits(item.get("title") or "")
            if not got_notes or not phrase_close(main, got_main):
                continue
            if not artist_overlaps(artist, item.get("artist") or ""):
                continue
            if all(re.fullmatch(r"(?:[a-z0-9]\s+)?take(?:\s+[a-z0-9])?", norm_phrase(n)) for n in got_notes):
                takes.append(item)
        best_take, best_lines = "", 0
        for item in takes[:4]:
            path = item.get("path") or ""
            if not path:
                continue
            try:
                html = http_bytes("https://genius.com" + ("" if path.startswith("/") else "/") + path,
                                  GENIUS_UA).decode("utf-8", "replace")
            except Exception:
                continue
            text = lyrics_from_html(html)
            if lyric_lines(text) > best_lines:
                best_take, best_lines = text, lyric_lines(text)
        return best_take
    if not ranked:
        return ""
    ranked.sort(key=lambda row: (row[1] if guests else 0, row[0], row[1]), reverse=True)

    def page_text(item):
        song_path = item.get("path") or ""
        if not song_path:
            return "", False
        if not song_path.startswith("/"):
            song_path = "/" + song_path
        try:
            html = http_bytes("https://genius.com" + song_path, GENIUS_UA).decode("utf-8", "replace")
        except Exception:
            return "", False
        return lyrics_from_html(html), "lyrics from snippet" in html.casefold()

    best_text = ""
    best_item = None
    for _rank, _overlap, item in ranked[:4]:
        text, snippet = page_text(item)
        if not text:
            continue
        if snippet and best_text:
            continue
        best_text, best_item = text, item
        if not snippet:
            break
        time.sleep(0.04)
    if best_text and lyric_lines(best_text) < 25:
        # a short scrap ('Piguet Drip', 13 lines) next to the full song by the same artist
        # ('Piguet Drip (Sessions)', 131 lines): take the full one
        main = paren_bits(title)[0]
        for _rank, score, item in ranked[:6]:
            if item is best_item or not score:
                continue
            if not phrase_close(main, paren_bits(item.get("title") or "")[0]):
                continue
            text, snippet = page_text(item)
            if text and not snippet and lyric_lines(text) >= max(25, 3 * lyric_lines(best_text)):
                best_text = text
                break
    best_text = best_text.replace("\u2005", " ").replace("\u2009", " ")
    best_text = best_text.replace("\u202f", " ").replace("\u200b", "")
    return best_text


def genius_piece(text, drop_hyphen=False):
    text = (text or "").replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    if drop_hyphen:
        text = text.replace("-", "")
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[’']", "", text)
    text = re.sub(r"[,.!?]", "", text)
    text = re.sub(r"[^0-9a-zа-яё]+", "-", text)
    return re.sub(r"-+", "-", text).strip("-")


def unfold_genius(html):
    import html as htmlmod
    text = html or ""
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    text = text.replace("\\n", " ").replace("\\/", "/")
    return htmlmod.unescape(text).casefold()


def genius_blob_state(blob):
    blob = blob or ""
    if re.search(r'"instrumental"\s*:\s*true', blob):
        return "instrumental"
    if re.search(r'"lyrics_state"\s*:\s*"instrumental"', blob):
        return "instrumental"
    if re.search(r"this song is an[\s\S]{0,200}instrumental", blob):
        return "instrumental"
    if re.search(r'"lyrics_state"\s*:\s*"unreleased"', blob):
        return "unreleased"
    return ""


def genius_direct_lyrics(artist, title):
    global _LYRICS_NOTE
    who = main_credit(artist) or (artist or "")
    name = genius_piece(who, drop_hyphen=True)
    if not name or not (title or "").strip():
        return ""
    pieces = []
    for drop in (True, False):
        bit = genius_piece(title, drop_hyphen=drop)
        if bit and bit not in pieces:
            pieces.append(bit)
    want = genius_piece(title, drop_hyphen=True).replace("-", "")
    for bit in pieces:
        url = f"https://genius.com/{name}-{bit}-lyrics"
        try:
            html = http_bytes(url, GENIUS_UA).decode("utf-8", "replace")
        except Exception:
            continue
        blob = unfold_genius(html)
        flat = re.sub(r"[^0-9a-zа-яё]+", "", blob)
        if want and want not in flat:
            continue
        state = genius_blob_state(blob)
        if state == "instrumental":
            _LYRICS_NOTE = "instrumental"
            return ""
        text = lyrics_from_html(html)
        if plain(text) in {"this song is an instrumental", "instrumental"}:
            _LYRICS_NOTE = "instrumental"
            return ""
        if text:
            return text
        found = re.search(r'"api_path"\s*:\s*"(/songs/\d+)"', html)
        if found:
            try:
                detail = http_json("https://genius.com/api" + found.group(1), GENIUS_UA)
                state = genius_blob_state(unfold_genius(json.dumps(detail)))
            except Exception:
                state = ""
        if state == "instrumental":
            _LYRICS_NOTE = "instrumental"
            return ""
        if state == "unreleased":
            _LYRICS_NOTE = "unreleased"
            return ""
        _LYRICS_NOTE = "empty"
        return ""
    return ""


def genius_lyrics_gap(artist, title):
    global _LYRICS_NOTE
    artist = strip_translit(artist or "")
    title = base_title(strip_translit(title or ""))
    if not title:
        return ""
    try:
        found = search_genius(artist, title, details=False)
    except Exception:
        return ""
    best = None
    best_rank = -1
    for item in found or []:
        who = item.get("artist") or ""
        if not (credit_has_name(who, artist) or artist_overlaps(artist, who)):
            continue
        got = item.get("title") or ""
        if squeezed(title) == squeezed(got):
            rank = 3
        elif same_mix_title(title, got):
            rank = 2
        else:
            continue
        if rank > best_rank:
            best, best_rank = item, rank
    if not best:
        return ""
    state = (best.get("lyrics_state") or "").casefold()
    if not state and best.get("api_path"):
        try:
            detail = http_json("https://genius.com/api" + best.get("api_path"), GENIUS_UA)
            info = detail.get("response", {}).get("song") or {}
            if info.get("instrumental") is True:
                state = "instrumental"
            else:
                state = (info.get("lyrics_state") or "").casefold()
        except Exception:
            state = ""
    if state == "instrumental":
        _LYRICS_NOTE = "instrumental"
        return ""
    page = best.get("path") or ""
    if page and not page.startswith("/"):
        page = "/" + page
    text = ""
    if page:
        try:
            html = http_bytes("https://genius.com" + page, GENIUS_UA).decode("utf-8", "replace")
            text = lyrics_from_html(html)
        except Exception:
            text = ""
    if plain(text) == "this song is an instrumental":
        text = ""
        _LYRICS_NOTE = "instrumental"
    if text:
        return text
    if state == "unreleased":
        _LYRICS_NOTE = "unreleased"
    elif _LYRICS_NOTE != "instrumental":
        _LYRICS_NOTE = "empty"
    return ""


def genius_lyrics(artist, title):  # mix_lyrics_main
    out = _genius_lyrics_impl(artist, title)
    if not out:
        main = re.split(r"\s*(?:feat\.?|ft\.?|,|&)\s*", str(artist or ""), flags=re.I)[0].strip()
        if main and main != str(artist or "").strip():
            out = _genius_lyrics_impl(main, title)
    return out


def file_artist_tag(path: Path):
    """The artist really stored in the file (no album-artist fallback)."""
    try:
        audio = MutagenFile(str(path), easy=True)
        values = (audio.get("artist") if audio is not None else None) or []
        return str(values[0]).strip() if values else ""
    except Exception:
        return ""


def read_lyrics(path: Path):
    try:
        audio = MutagenFile(str(path))
    except Exception:
        return ""
    if audio is None or audio.tags is None:
        return ""
    tags = audio.tags
    if path.suffix.lower() in MP4_SUFFIXES:
        value = tags.get("\xa9lyr")
        if value:
            return str(value[0])
    for key in tags.keys():
        if str(key).startswith("USLT"):
            return str(tags[key])
    if hasattr(tags, "get"):
        value = tags.get("LYRICS") or tags.get("lyrics")
        if value:
            return str(value[0] if isinstance(value, list) else value)
    return ""
