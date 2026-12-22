"""Titles, artist credits and genres: cleaning, comparing and shaping names."""

import re
from pathlib import Path

from mutagen.mp4 import MP4, MP4FreeForm

from taggo_base import (
    MP4_SUFFIXES,
)


def leading_index(stem):
    match = re.match(r"^(\d{2,3})\s+\S", stem or "")
    if not match:
        return 0
    return int(match.group(1))


def split_filename(stem):
    raw = stem or ""
    stripped = re.sub(r"^\d{1,3}[\s._-]+", "", raw)
    stem = stripped if " - " in stripped else raw
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", stem.strip()


def clean_title(title):
    text = re.sub(
        r"\s*[\[(][^)\]]*(?:spotify|soundcloud|youtube|official|audio|video|lyric|prod|remix|vers|version|edit|radio)[^)\]]*[\])]",
        "",
        title or "",
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", text).strip(" -")


KEEP_PAREN = re.compile(
    r"\b(?:feat|ft|prod|remix|mix|edit|version|vers|live|radio|acoustic|instrumental|bonus|deluxe|remaster|sped|slowed|nightcore|cover)\b",
    re.IGNORECASE,
)


def strip_translit(text):
    if not text or not re.search(r"[А-Яа-яЁё]", text):
        return text

    def drop(match):
        inner = match.group(1).strip()
        if re.search(r"[А-Яа-яЁё]", inner) or KEEP_PAREN.search(inner):
            return match.group(0)
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .,'’\-/]*", inner):
            return ""
        return match.group(0)

    cleaned = re.sub(r"\s*[\(\[]([^)\]]+)[\)\]]", drop, text)
    return re.sub(r"\s+", " ", cleaned).strip(" -")


def _plain_raw(text):
    text = (text or "").replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    return re.sub(r"[^0-9a-zа-яё]+", " ", text.casefold()).strip()


def squeezed(text):
    return plain(text).replace(" ", "")


def edit_one(left, right):
    if not left or not right or left == right:
        return False
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    if len(left) > len(right):
        left, right = right, left
    index = 0
    skipped = False
    for ch in right:
        if index < len(left) and left[index] == ch:
            index += 1
        elif skipped:
            return False
        else:
            skipped = True
    return index == len(left)


def words(text, drop_years=False):
    skip = {"the", "a", "an", "feat", "ft", "va", "vault", "official", "audio", "video"}
    found = []
    for word in plain(text).split():
        if word in skip or (drop_years and word.isdigit()):
            continue
        found.append(word)
    return found


def base_title(text):
    cleaned = re.sub(
        r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring)\s+[^)\]]+[\)\]]|\s+(?:feat\.?|ft\.?|featuring)\s+.+$",
        "",
        text or "",
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip(" -")


def canonical_album(text):
    text = strip_translit(text or "")
    text = re.sub(r"\s*-\s*(?:ep|single|album)\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*[\(\[]\s*(?:ep|single|album)\s*[\)\]]", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip(" -")


FEAT_MARK = re.compile(
    r"\s*(?:[\(\[]\s*)?(?:feat\.?|ft\.?|featuring)\s+([^)\]\n]+?)(?:[\)\]])?\s*$",
    re.IGNORECASE,
)


VA_NAMES = {"various artists", "va", "various", "сборник"}


ID3_FRAME_ID = {
    "COMPOSER": "TCOM",
    "DISCNUMBER": "TPOS",
    "BPM": "TBPM",
    "CONTENTGROUP": "TIT1",
    "SUBTITLE": "TIT3",
    "LYRICIST": "TEXT",
    "COPYRIGHT": "TCOP",
    "PUBLISHER": "TPUB",
    "ISRC": "TSRC",
    "LANGUAGE": "TLAN",
    "KEY": "TKEY",
}


def person_key(name):
    """One key per person however a source spells them: 'RX PESO', 'rxpeso', 'Rx Peso' are one rapper."""
    return re.sub(r"\s+", "", plain((name or "").replace("$", "s")))  # '$ki Mask' is 'Ski Mask'


def common_spellings(lines):
    """person key -> the spelling most lines of an album use ('Ski Mask the Slump God' 4 times beats
    '$ki Mask The Slump God' once): one album, one way to write each artist."""
    counts = {}
    for line in lines:
        for person in credit_people(line):
            counts.setdefault(person_key(person), {})
            counts[person_key(person)][person] = counts[person_key(person)].get(person, 0) + 1
    return {key: max(spellings.items(), key=lambda pair: pair[1])[0] for key, spellings in counts.items()}


def respell_people(text, spelling):
    out = text or ""
    for person in credit_people(out):
        want = spelling.get(person_key(person))
        if want and want != person and person in out:
            out = out.replace(person, want)
    return out


def credit_people(text):
    text = strip_translit(text or "")
    main, guests = peel_feat(text)
    people = []
    seen = set()
    for person in split_guests(([main] if main else []) + list(guests)):
        key = person_key(person)
        if not key or key in seen:
            continue
        seen.add(key)
        people.append(person)
    return people


def single_name(text):
    if plain(text) in VA_NAMES:
        return "Various Artists"
    people = credit_people(text)
    if len(people) == 1 and plain(people[0]) not in VA_NAMES:
        return people[0]
    return ""


def render_credit(people, main, style):
    guests = [person for person in people if person_key(person) != person_key(main)]
    if not main:
        return ", ".join(people)
    if not guests:
        return main
    if style == "amp":
        if len(guests) == 1:
            return f"{main} & {guests[0]}"
        return f"{main}, {', '.join(guests[:-1])} & {guests[-1]}"
    return f"{main} feat. {', '.join(guests)}"


def credit_style(lines):
    feat = other = 0
    for line in lines:
        if re.search(r"\b(?:feat\.?|ft\.?|featuring)\b", line or "", re.IGNORECASE):
            feat += 1
        elif re.search(r"\s(?:&|x)\s|,", line or ""):
            other += 1
    if feat and feat >= other:
        return "feat"
    if other and not feat:
        return "amp"
    return "feat"


def album_main_name(entries):
    score = {}
    label = {}

    def add(name, points):
        key = plain(name)
        if not key or key in VA_NAMES:
            return
        score[key] = score.get(key, 0) + points
        label.setdefault(key, name)

    for artist, hint in entries:
        if plain(hint) in VA_NAMES:
            return "Various Artists"
        hinted = single_name(hint)
        if hinted and hinted != "Various Artists":
            add(hinted, 5)
        raw_main, raw_guests = peel_feat(strip_translit(artist or ""))
        one = single_name(raw_main)
        if raw_guests and one:
            add(one, 3)
        else:
            for person in credit_people(artist):
                add(person, 1)
    if not score:
        return ""
    ranking = sorted(score, key=score.get, reverse=True)
    if len(ranking) > 1 and score[ranking[0]] == score[ranking[1]]:
        return ""
    return label[ranking[0]]


def align_credit(artist, album_artist, siblings, style_lines=None):
    entries = [(artist, album_artist)]
    sibling_lines = []
    for item in siblings or []:
        if isinstance(item, dict):
            other_artist = item.get("artist") or ""
            other_hint = item.get("album_artist") or ""
        else:
            other_artist = item[0] if item else ""
            other_hint = item[1] if len(item) > 1 else ""
        if other_artist or other_hint:
            entries.append((other_artist, other_hint))
        if other_artist:
            sibling_lines.append(other_artist)
    main = album_main_name(entries)
    if main == "Various Artists":
        return artist, "Various Artists"
    people = credit_people(artist)
    if not main:
        hinted = single_name(album_artist)
        if hinted and hinted != "Various Artists":
            return artist, hinted
        if len(people) == 1:
            return people[0], people[0]
        return artist, ""
    lines = sibling_lines if style_lines is None else list(style_lines)
    style = credit_style(lines)
    if people and any(plain(person) == plain(main) for person in people) and len(people) > 1:
        return render_credit(people, main, style), main
    if len(people) == 1:
        return people[0], main
    return artist, main


def people_for_credit(preferred, fallback):
    first = credit_people(preferred)
    second = credit_people(fallback)
    if len(first) >= len(second) and first:
        return first
    return second or first


def prefer_album_artist(current, primary):
    if plain(current) in VA_NAMES or plain(primary) in VA_NAMES:
        return "Various Artists"
    current_one = single_name(current)
    if current_one and current_one != "Various Artists":
        return current_one
    primary_one = single_name(primary)
    if primary_one and primary_one != "Various Artists":
        people = credit_people(current)
        if not people or any(plain(primary_one) == plain(person) for person in people):
            return primary_one
    return current or ""


def shape_credits(artist, title, album, track, total, hinted_album_artist="", release=""):
    artist = strip_translit(artist or "")
    title = strip_translit(title or "")
    album = canonical_album(album or "")
    title_main, title_guests = peel_feat(title)
    people = credit_people(artist)
    seen = {person_key(person) for person in people}
    for guest in split_guests(title_guests):
        if person_key(guest) and person_key(guest) not in seen:
            seen.add(person_key(guest))
            people.append(guest)
    hint = single_name(hinted_album_artist)
    # a joint album ('PHARAOH & Boulevard Depo'): the first of the pair is the album artist, the track keeps
    # the pair, other guests go after feat.
    group = [] if hint or peel_feat(strip_translit(hinted_album_artist or ""))[1] else credit_people(hinted_album_artist)
    group_keys = {plain(person) for person in group}
    group_line = ""
    if hint == "Various Artists":
        album_artist = "Various Artists"
        main = ""
    elif hint and any(plain(hint) == plain(person) for person in people):
        main = hint
        album_artist = hint
    elif len(group) > 1 and group_keys <= {plain(person) for person in people}:
        main = ""
        pair = re.sub(r"\s+", " ", strip_translit(hinted_album_artist)).strip()
        album_artist = group[0]
        guests = [person for person in people if plain(person) not in group_keys]
        group_line = pair + (" feat. " + ", ".join(guests) if guests else "")
    else:
        raw_main, raw_guests = peel_feat(artist)
        one = single_name(raw_main)
        if raw_guests and one:
            main = one
            album_artist = one
        elif len(people) == 1:
            main = people[0]
            album_artist = people[0]
        elif one and len(credit_people(artist)) == 1:
            # 'XXXTENTACION' + 'One Minute (feat. Kanye West)': one artist, the guest came from the title
            main = one
            album_artist = hint or one
        else:
            main = ""
            album_artist = hint or ""
    if group_line:
        display = group_line
    elif main and len(people) > 1 and any(plain(main) == plain(person) for person in people):
        display = render_credit(people, main, "feat")
    elif main and len(people) <= 1:
        display = main
    else:
        display = artist
    if display:
        # whoever was only in the title ('(feat. Craig Xen)') goes after feat., never lost
        shown = {person_key(person) for person in credit_people(display)}
        missing = [person for person in people if person_key(person) not in shown]
        if missing:
            display += (", " if peel_feat(display)[1] else " feat. ") + ", ".join(missing)
    total_n = int(total) if str(total).isdigit() else 0
    track_digits = re.search(r"\d+", str(track or ""))
    track_n = int(track_digits.group()) if track_digits else 0
    kind = (release or "").casefold()
    album_key = loose_name(album)
    title_key = loose_name(title_main)
    if kind == "album" or total_n > 1:
        single = False
    elif kind == "single" or total_n == 1 or not album_key or album_key == title_key:
        single = True
    else:
        single = False
    if single:
        return {
            "artist": display,
            "title": title_main,
            "album": title_main,
            "track": "1",
            "total": "1",
            "album_artist": album_artist,
        }
    return {
        "artist": display,
        "title": title_main,
        "album": album,
        "track": str(track_n) if track_n else "",
        "total": str(total_n) if total_n else "",
        "album_artist": album_artist,
    }


def split_slash(text):
    text = str(text or "").strip()
    if "/" not in text:
        digits = re.search(r"\d+", text)
        return (str(int(digits.group())) if digits else "", "")
    left, right = text.split("/", 1)
    left_digits = re.search(r"\d+", left)
    right_digits = re.search(r"\d+", right)
    return (
        str(int(left_digits.group())) if left_digits else "",
        str(int(right_digits.group())) if right_digits else "",
    )


def _bracket_feat(text):
    """'YUNG TRAPPA (Ft. ЛСП (LSP))' -> ('YUNG TRAPPA', 'ЛСП'): a feat in brackets that has brackets inside,
    which FEAT_MARK stops short of. None when the text does not end in such a group."""
    if not text.endswith((")", "]")):
        return None
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        char = text[index]
        if char in ")]":
            depth += 1
        elif char in "([":
            depth -= 1
            if depth == 0:
                inner = text[index + 1:-1]
                found = re.match(r"\s*(?:feat\.?|ft\.?|featuring)\s+(.+)$", inner, re.IGNORECASE)
                if not found or not re.search(r"[\(\[]", found.group(1)):
                    return None
                return text[:index].strip(" -"), strip_translit(found.group(1)).strip()
    return None


def peel_feat(text):
    text = re.sub(r"\s+", " ", (text or "").strip())
    guests = []
    while True:
        nested = _bracket_feat(text)
        if nested:
            text, guest = nested
            if guest:
                guests.append(guest)
            continue
        match = FEAT_MARK.search(text)
        if not match:
            break
        guest = re.sub(r"\s*[\(\[]\s*$", "", match.group(1)).strip(" -)]")
        text = text[:match.start()].strip(" -[( ")
        if guest:
            guests.append(guest)
    return re.sub(r"\s+", " ", text).strip(" -"), guests


# names with a comma or '&' inside that are one artist, not a list ('Tyler, The Creator')
WHOLE_NAMES = (
    "Tyler, The Creator", "Simon & Garfunkel", "Earth, Wind & Fire", "Mumford & Sons", "Chase & Status",
    "Hall & Oates", "Kool & the Gang", "Sly & the Family Stone", "Crosby, Stills, Nash & Young",
    "Above & Beyond", "Years & Years", "Florence & the Machine", "Marina & the Diamonds",
    "Macklemore & Ryan Lewis", "Король и Шут", "Чиж & Co",
)


def split_guests(chunks):
    found = []
    seen = set()
    for chunk in chunks:
        kept = {}
        for index, name in enumerate(WHOLE_NAMES):
            mark = f"\x00{index}\x00"
            spot = re.compile(re.escape(name), re.IGNORECASE)
            if spot.search(chunk):
                kept[mark] = spot.search(chunk).group(0)
                chunk = spot.sub(mark, chunk)
        for part in re.split(r"\s*(?:,|&|\s+x\s+| и )\s*", chunk):
            for mark, name in kept.items():
                part = part.replace(mark, name)
            part = part.strip(" -")
            key = person_key(part)
            if not key or key in seen:
                continue
            seen.add(key)
            found.append(part)
    return found


def loose_name(text):
    return plain(base_title(strip_translit(text or "")))


def is_real_album(item):
    if not isinstance(item, dict):
        return False
    release = (item.get("release") or "").casefold()
    total_text = str(item.get("total") or "").strip()
    total_n = int(total_text) if total_text.isdigit() else 0
    album_key = loose_name(canonical_album(item.get("album") or ""))
    title_key = loose_name(item.get("title") or "")
    if release == "single" or total_n == 1:
        return False
    if total_n > 1 or release == "album":
        return bool(album_key)
    return bool(album_key and album_key != title_key)


def names_match(left, right):
    a, b = loose_name(left), loose_name(right)
    if not a or not b:
        return False
    if a == b or squeezed(a) == squeezed(b):
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    return len(shorter) >= 4 and shorter in longer


# titles that only say what kind of track it is: 'Interlude', 'Intro', 'Skit 2'
GENERIC_TRACK_WORDS = {
    "interlude", "intro", "outro", "skit", "prelude", "reprise", "freestyle", "bonus", "track",
    "untitled", "snippet", "demo", "remix",
}


# notes in brackets that only say where the track sits: '(interlude)', '[intro]'. Dropped when comparing,
# never '(remix)', '(freestyle)' or '(demo)': those are other versions of a song
PLACEMENT_NOTE_WORDS = {"interlude", "intro", "outro", "skit", "prelude", "reprise", "bonus", "track"}


def is_generic_title(text):
    words = [word for word in plain(text or "").split() if not word.isdigit()]
    return bool(words) and all(word in GENERIC_TRACK_WORDS for word in words)


def is_placement_note(part):
    # '(interlude)', '(live intro)'; a bare '(live)' is another recording and stays
    words = [word for word in plain(part or "").split() if not word.isdigit()]
    return (
        bool(words)
        and all(word in PLACEMENT_NOTE_WORDS or word == "live" for word in words)
        and any(word in PLACEMENT_NOTE_WORDS for word in words)
    )


def drop_placement_notes(title):
    """'have my way (interlude)' -> 'have my way'; the title stays as it is when nothing else is left."""
    text = re.sub(
        r"\s*[\(\[]([^)\]]*)[\)\]]",
        lambda match: " " if is_placement_note(match.group(1)) else match.group(0),
        title or "",
    )
    text = re.sub(r"\s+", " ", text).strip(" -")
    return text or (title or "")


def titles_match(want, got):
    cleaned = (
        (want, got),
        (base_title(want), base_title(got)),
        (strip_translit(want or ""), strip_translit(got or "")),
        (base_title(strip_translit(want or "")), base_title(strip_translit(got or ""))),
    )
    for left, right in cleaned:
        want_title = plain(left)
        got_title = plain(right)
        if not want_title or not got_title:
            continue
        if want_title == got_title or squeezed(left) == squeezed(right):
            return True
        if len(got_title) > len(want_title) and want_title in got_title:
            return True
        if len(want_title) > len(got_title) and got_title in want_title and len(got_title) >= 3:
            if is_generic_title(right) and plain(paren_bits(left)[0]) != got_title:
                continue  # 'have my way (interlude)' is not the page called just 'Interlude' ('Outro (Goodbye)' is 'Outro')
            return True
    return False


def extra_title_words(want, got):
    """True when the found title is the wanted one plus more words outside brackets:
    'Flex' -> 'Flex Up', 'Never Switch' -> 'Never Switch Up'. Bracket parts and feat. do not count."""
    def words_outside_brackets(text):
        text = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", base_title(text or "") or (text or ""))
        return plain(text).split()

    want_words = words_outside_brackets(want)
    got_words = words_outside_brackets(got)
    if not want_words or len(got_words) <= len(want_words):
        return False
    return got_words[: len(want_words)] == want_words or got_words[-len(want_words):] == want_words


def fold_token(word):
    mix_num_words = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
                     "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine", "10": "ten"}
    mix_num_key = plain(word)
    if mix_num_key in mix_num_words:
        return mix_num_words[mix_num_key]
    word = (
        (word or "")
        .replace("3", "e")
        .replace("0", "o")
        .replace("1", "i")
        .replace("4", "a")
        .replace("5", "s")
        .replace("@", "a")
    )
    return {"u": "you", "ya": "you", "n": "and", "ok": "okay", "woah": "whoa"}.get(word, word)


def soften_mix_title(title):
    text = clean_title(title) or (title or "")

    def keep(match):
        inner = match.group(1) or ""
        if re.search(r"\b(?:feat\.?|ft\.?|featuring)\b", inner, re.IGNORECASE):
            return " " + inner.strip() + " "
        return " "

    text = re.sub(r"[\(\[]([^)\]]*)[\)\]]", keep, text)
    text = re.sub(r"[!¡?]+", " ", text)
    return re.sub(r"\s+", " ", text).strip(" -")


def mix_title_tokens(text):
    text = base_title(text or "")
    text = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", text)
    text = text.replace("/", " ")
    text = re.sub(r"[!¡?]+", " ", text)
    tokens = []
    for word in plain(text).split():
        token = fold_token(word)
        if token:
            tokens.append(token)
    return tokens


def strip_media_ext(text):
    return re.sub(
        r"(?:\s|\.)+(?:mp3|mp4|m4a|wav|flac|aac|ogg|webm|mov|mkv)\s*$",
        "",
        text or "",
        flags=re.I,
    ).strip()


def extra_subtitle(query, got, artist=""):
    skip = {
        "feat", "ft", "featuring", "prod", "produced", "with", "remix",
        "bonus", "explicit", "clean", "remaster", "remastered",
    }

    def as_paren(text, other):
        # 'FEVER - SOLO' counts as 'FEVER (SOLO)' only when 'FEVER' is the other title's main part
        converted = dash_to_paren(text)
        if converted == (text or "").strip():
            return text
        left = paren_bits(converted)[0]
        other_main = paren_bits(dash_to_paren(other))[0]
        return converted if squeezed(left) == squeezed(other_main) else text

    def bits(text):
        found = set()
        for bit in re.findall(r"[\(\[]([^\)\]]+)[\)\]]", text or ""):
            key = plain(bit)
            if not key or set(key.split()) & skip or key in {"mp3", "mp4", "m4a"}:
                continue
            found.add(note_without_artist(key, artist) if artist else key)
        return found

    return bool(bits(as_paren(query, got)) ^ bits(as_paren(got, query)))


VERSION_NOTE_WORDS = {
    "live", "sped", "speed", "slowed", "reverb", "nightcore", "demo", "acoustic",
    "instrumental", "inst", "acapella", "version", "edit", "solo", "side", "snippet",
    "cover", "rework", "extended", "radio", "alt", "alternate", "og", "mp4",
    "v1", "v2", "v3", "v4", "unreleased", "leak", "cdq", "hq", "tagged", "take",
}


def wrong_version_note(file_title, tag_title, artist=""):
    # True only when the tag title carries a version note ('Live', 'Sped Up', 'Solo Edit'...)
    # that the file name does not have. Alt names ('Part Of (Girdle)') and a missing note
    # ('Dough' for 'Dough (No Course)') are the same song and must not be rolled back.
    def bits(text):
        found = {}
        for bit in re.findall(r"[\(\[]([^\)\]]+)[\)\]]", text or ""):
            key = plain(bit)
            if artist:
                key = note_without_artist(key, artist)
            if key:
                found[squeezed(key)] = key
        return found

    file_bits = bits(dash_to_paren(file_title or ""))
    tag_bits = bits(dash_to_paren(tag_title or ""))
    for sq, key in tag_bits.items():
        if sq in file_bits:
            continue
        if is_alt_version_note(key) and any(is_alt_version_note(other) for other in file_bits.values()):
            continue  # '(V2)' in the tag, '(Alt Mix)' in the file: both just say 'the other take'
        if set(key.split()) & VERSION_NOTE_WORDS:
            if not any(set(key.split()) <= set(other.split()) or sq in fsq or fsq in sq
                       for fsq, other in file_bits.items()):
                return True
    return False


def same_mix_title(query, got):
    if extra_subtitle(query, got):
        return False
    query = strip_media_ext(query)
    got = strip_media_ext(got)
    left = mix_title_tokens(query)
    right = mix_title_tokens(got)
    if not left or not right:
        return False
    if left == right or "".join(left) == "".join(right):
        return True

    def stem(tokens):
        folded = []
        for token in tokens:
            if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
                folded.append(token[:-1])
            else:
                folded.append(token)
        return folded

    if stem(left) == stem(right):
        return True
    modifiers = {"new", "the", "lil", "la", "da"}

    def extra_modifier(shorter, longer):
        if len(longer) != len(shorter) + 1:
            return False
        extra = [token for token in longer if token not in shorter]
        return len(extra) == 1 and extra[0] in modifiers and all(token in longer for token in shorter)

    return extra_modifier(left, right) or extra_modifier(right, left)


def folded_words(text):
    found = []
    for word in words(text or "", drop_years=True):
        token = fold_token(word)
        if token:
            found.append(token)
    return found


def labeled_year(text):
    text = text or ""
    paren = []
    for part in re.findall(r"[\(\[]([^)\]]+)[\)\]]", text):
        paren.extend(re.findall(r"\b(?:19|20)\d{2}\b", part))
    if len(set(paren)) == 1:
        return paren[0]
    bare = re.findall(r"\b(?:19|20)\d{2}\b", text)
    if len(set(bare)) == 1:
        return bare[0]
    return ""


def release_year(*objs):
    def from_one(obj):
        if not isinstance(obj, dict):
            return ""
        parts = obj.get("release_date_components") or {}
        year = parts.get("year") if isinstance(parts, dict) else None
        if year and str(year).isdigit() and len(str(year)) == 4:
            return str(year)
        for key in ("release_date", "release_date_for_display"):
            found = re.search(r"\b(?:19|20)\d{2}\b", str(obj.get(key) or ""))
            if found:
                return found.group(0)
        return ""

    for obj in objs:
        year = from_one(obj)
        if year:
            return year
    return ""


def same_song_year(artist, title, items):
    if not artist or not title:
        return ""
    best = ""
    best_rank = -1
    for item in items or []:
        if (item.get("source") or "") == "SoundCloud":
            continue
        who = main_credit(item.get("artist") or "") or (item.get("artist") or "")
        if not artist_overlaps(artist, who):
            continue
        if not same_mix_title(title, item.get("title") or ""):
            continue
        year = str(item.get("year") or "")[:4]
        if not (len(year) == 4 and year.isdigit()):
            year = labeled_year(item.get("title") or "")
        if not (len(year) == 4 and year.isdigit()):
            continue
        rank = 1
        if mix_title_tokens(title) == mix_title_tokens(item.get("title") or ""):
            rank += 2
        if str(item.get("year") or "")[:4].isdigit():
            rank += 1
        if rank > best_rank:
            best = year
            best_rank = rank
    return best


def artist_overlaps(anchor, artist):
    left = set(folded_words(anchor))
    right = set(folded_words(artist))
    if not left or not right:
        return False
    return bool(left & right)


PAREN_NOT_ARTIST = re.compile(
    r"\b(?:remix|rmx|prod|produced|feat|ft|featuring|with|version|vers|edit|mix|slowed|reverb|sped|"
    r"nightcore|official|video|audio|lyrics?|live|instrumental|inst|demo|extended|clean|explicit|dirty|"
    r"unreleased|leak(?:ed)?|snippet|cdq|hq|hd|og|bootleg|cover|acoustic|intro|outro|interlude|skit|"
    r"freestyle|bass|boosted|8d|hz|remaster(?:ed)?|deluxe|bonus|reprise|alternate|alt|original|session|"
    r"part|pt|vol|music|visualizer|loop|beat|type|sample|chopped|screwed|acapella|mashup|vip|flip|"
    r"interpolation|tiktok|radio|single|album|ep|mixtape|tape|old|new|full|best|clip|teaser|take)\b",
    re.IGNORECASE,
)


def chapter_people(text):
    """People named in a chapter's artist part: 'Xavier Wulf + Chris Travis', 'Xavier Wulf x Bones',
    'xavier wulf & bones' -> ['Xavier Wulf', 'Chris Travis'] etc."""
    parts = re.split(r"\s*(?:,|&|\+|\s+x\s+|\s+and\s+|\s+with\s+|\s+feat\.?\s+|\s+ft\.?\s+| и )\s*",
                     text or "", flags=re.IGNORECASE)
    return [part.strip(" -") for part in parts if part.strip(" -")]


def paren_artist_split(text):
    """'Let me flex ( chris travis)' -> ('chris travis', 'Let me flex');
    'Morning dew ( xavier wulf and bones)' -> ('xavier wulf & bones', 'Morning dew').
    None when the brackets hold something that is not a name: '(Remix)', '(v2)', '(2019)', '(prod. X)'."""
    match = re.match(r"^(.*?\S)\s*[\(\[]\s*([^()\[\]]{2,60}?)\s*[\)\]]\s*$", text or "")
    if not match:
        return None
    title, inner = match.group(1).strip(), match.group(2).strip()
    if not title or PAREN_NOT_ARTIST.search(inner):
        return None
    if re.fullmatch(r"v\s*\d+(?:\.\d+)?", inner, re.IGNORECASE) or len(re.findall(r"[^\W\d_]", inner)) < 3:
        return None
    people = [part.strip() for part in re.split(r"\s+(?:and|x|&)\s+|\s*,\s*", inner, flags=re.IGNORECASE) if part.strip()]
    if not people or len(people) > 4 or any(len(person.split()) > 4 for person in people):
        return None
    return " & ".join(people), title


def credit_has_name(artist, wanted):
    want = plain(wanted)
    if not want:
        return False
    people = credit_people(artist) or [artist or ""]
    return any(plain(person) == want for person in people)


def strip_leading_artist(text, artists):
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return ""
    names = []
    seen = set()
    for artist in artists or []:
        one = (artist or "").strip()
        key = plain(one)
        if not one or not key or key in seen:
            continue
        seen.add(key)
        names.append(one)
    names.sort(key=len, reverse=True)
    for sep in (" - ", " – ", " — ", " | ", " / "):
        if sep not in raw:
            continue
        left, right = raw.split(sep, 1)
        left, right = left.strip(), right.strip()
        if not right:
            continue
        if any(artist_overlaps(left, name) or plain(left) == plain(name) for name in names):
            return right
    lowered = raw.casefold()
    for name in names:
        prefix = name.casefold()
        if lowered == prefix:
            return ""
        if lowered.startswith(prefix + " ") or lowered.startswith(prefix + "-"):
            rest = raw[len(name):].strip(" -–—|/")
            if rest and plain(rest) != plain(name):
                return rest
    return raw


def loose_mp4_albums(path):
    found = []
    if Path(path).suffix.lower() not in MP4_SUFFIXES:
        return found
    try:
        audio = MP4(str(path))
        tags = audio.tags or {}
    except Exception:
        return found

    def as_text(raw):
        if isinstance(raw, MP4FreeForm):
            if getattr(raw, "dataformat", 1) == getattr(MP4FreeForm, "FORMAT_UTF16", 2):
                text = bytes(raw).decode("utf-16-be", "replace")
            else:
                text = bytes(raw).decode("utf-8", "replace")
        elif isinstance(raw, (bytes, bytearray)):
            text = bytes(raw).decode("utf-8", "replace")
        else:
            text = str(raw)
        return text.replace("\x00", "").strip()

    if tags.get("\xa9alb"):
        text = as_text(tags["\xa9alb"][0])
        if text:
            found.append(text)
    for key, values in tags.items():
        if not str(key).startswith("----") or not values:
            continue
        label = re.sub(r"[\s_]+", "", str(key).split(":")[-1].strip().upper())
        if label != "ALBUM":
            continue
        text = as_text(values[0])
        if text and text not in found:
            found.append(text)
    return found


def fill_mp4_gaps(path, core):
    core = list(core or [])
    if len(core) < 8:
        core.extend([""] * (8 - len(core)))
    core = core[:8]
    if Path(path).suffix.lower() not in MP4_SUFFIXES:
        return tuple(core)
    if not core[2]:
        albums = loose_mp4_albums(path)
        if albums:
            core[2] = albums[0]
    if core[3] and core[4]:
        return tuple(core)
    try:
        audio = MP4(str(path))
        tags = audio.tags or {}
    except Exception:
        return tuple(core)

    def as_text(raw):
        if isinstance(raw, MP4FreeForm):
            if getattr(raw, "dataformat", 1) == getattr(MP4FreeForm, "FORMAT_UTF16", 2):
                text = bytes(raw).decode("utf-16-be", "replace")
            else:
                text = bytes(raw).decode("utf-8", "replace")
        elif isinstance(raw, (bytes, bytearray)):
            text = bytes(raw).decode("utf-8", "replace")
        else:
            text = str(raw)
        return text.replace("\x00", "").strip()

    if not core[3] and tags.get("\xa9day"):
        core[3] = as_text(tags["\xa9day"][0])[:4]
    if not core[4] and tags.get("\xa9gen"):
        core[4] = as_text(tags["\xa9gen"][0])
    return tuple(core)


def guest_covered(query_title, item):
    _main, guests = peel_feat(query_title or "")
    named = []
    for guest in split_guests(guests):
        guest_words = folded_words(guest)
        if guest_words:
            named.append(guest_words)
    if not named:
        return "none"
    blob = " ".join(
        [
            (item or {}).get("artist") or "",
            (item or {}).get("title") or "",
            (item or {}).get("album_artist") or "",
        ]
    )
    hay = folded_words(blob)
    have = set(hay)
    glued = "".join(hay)
    for guest_words in named:
        if all(word in have or (len(word) >= 4 and word in glued) for word in guest_words):
            return "yes"
        stuck = "".join(guest_words)
        if len(stuck) >= 4 and stuck in glued:
            return "yes"
    return "no"


def main_credit(text):
    main, _guests = peel_feat(strip_translit(text or ""))
    one = single_name(main)
    if one and one != "Various Artists":
        return one
    main = (main or "").strip()
    if not main or plain(main) in VA_NAMES:
        return ""
    people = credit_people(main)
    if people:
        return people[0]
    return main


def majority_label(counts, labels):
    if not counts:
        return ""
    top = max(counts, key=lambda key: counts[key])
    best = counts[top]
    if best < 2:
        return ""
    if any(count == best for key, count in counts.items() if key != top):
        return ""
    return labels.get(top) or ""


def match_score(artist, title, item):
    if not titles_match(title, item.get("title")):
        return 0
    want_artist = set(words(artist, drop_years=True))
    got_artist = set(words(item.get("artist"), drop_years=True))
    if want_artist and not (want_artist & got_artist):
        return 0
    score = 2 if plain(title) == plain(item.get("title")) else 1
    if want_artist and want_artist <= got_artist:
        score += 1
    return score


def clean_artist_name(artist):
    text = re.sub(r"\b(?:19|20)\d{2}\b", "", artist or "")
    text = re.sub(r"\bvault\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[,_]+", " ", text)
    return re.sub(r"\s+", " ", text).strip(" -")


import unicodedata as _ud


def _strip_accents(value):
    out = []
    for ch in value:
        parts = _ud.normalize("NFKD", ch)
        base = parts[0]
        if len(parts) > 1 and ord(base) < 0x250:
            out.append(base)
        else:
            out.append(ch)
    return "".join(out)


def plain(text):
    return _plain_raw(_strip_accents(text or ""))


def is_alt_version_note(note):
    """'Alt Mix', 'Alt', 'Alternate Version', 'V2', 'Version 2', '2nd Version': another take of the same song."""
    text = plain(note or "")
    if re.fullmatch(r"v ?0?1|version 0?1|1st version", text):
        return False  # V1 is the original take, not the other one
    return bool(re.fullmatch(
        r"(?:alt|alternate|alternative)(?: (?:mix|version|take|edit|cut))?"
        r"|v ?\d{1,2}|version \d{1,2}|\d{1,2}(?:st|nd|rd|th)? version",
        text,
    ))


def paren_bits(title):
    parts = re.findall(r"[\(\[]([^)\]]+)[\)\]]", title or "")
    outside = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", title or "")
    outside = re.sub(r"\s+", " ", outside).strip(" -")
    return outside, parts


def parens_conflict(want, got):
    """The notes in brackets differ: 'Song (Remix)' is not 'Song (Live)', and 'Shoota Playboi Carti'
    (a chapter title) is not someone's cover 'shoota (playboi carti)'. Same notes, or none on both: no conflict."""
    want_notes = {plain(part) for part in paren_bits(want)[1] if plain(part)}
    got_notes = {plain(part) for part in paren_bits(got)[1] if plain(part)}
    return want_notes != got_notes


PHRASE_SAME_WORD = {
    "u": "you", "ya": "you", "ur": "your", "n": "and", "tha": "the", "thru": "through",
    # 'one way' and '1 way' are the same title
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
    "6": "six", "7": "seven", "8": "eight", "9": "nine", "10": "ten",
}


def norm_phrase(text):
    # 'i promise u' and 'i promise you' are the same title
    words = (PHRASE_SAME_WORD.get(word, word) for word in plain(text).split())
    return " ".join(word for word in words if word != "and")


def phrase_close(left, right):
    filler = {"ol", "the", "a", "da", "la"}
    left_n, right_n = norm_phrase(left), norm_phrase(right)
    if not left_n or not right_n:
        return False
    if left_n == right_n:
        return True
    left_w, right_w = left_n.split(), right_n.split()
    if abs(len(left_w) - len(right_w)) != 1:
        return False
    short, long = (left_w, right_w) if len(left_w) < len(right_w) else (right_w, left_w)
    if not all(word in long for word in short):
        return False
    extra = [word for word in long if long.count(word) != short.count(word)]
    return len(extra) == 1 and extra[0] in filler


def dash_to_paren(title):
    """'FEVER - SOLO' -> 'FEVER (SOLO)': a short dash suffix is a version note, like Genius' parentheses."""
    title = (title or "").strip()
    if re.search(r"[\(\[]", title):
        return title
    found = re.match(r"^(.*\S)\s+[-–—]\s+(\S.*)$", title)
    if not found:
        return title
    left, right = found.group(1).strip(), found.group(2).strip()
    if not left or len(right.split()) > 3:
        return title
    return f"{left} ({right})"


def note_without_artist(part, artist):
    """'Fakemink Solo' with artist 'fakemink' -> 'solo'."""
    names = set(folded_words(artist or ""))
    if not names:
        return norm_phrase(part)
    kept = [word for word in norm_phrase(part).split() if fold_token(word) not in names]
    return " ".join(kept) or norm_phrase(part)
