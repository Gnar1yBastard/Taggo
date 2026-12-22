"""MainWindow: mixes cut into chapters, and finding their tracks."""

import re
import time
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox, QTableWidgetItem

from taggo_base import (
    data_file, GENIUS_UA, http_bytes, http_json, log_problem, off_ui, TAG_VALUE_COUNT,
    tidy_artist_credit, tidy_title_punct,
)
from taggo_text import (
    artist_overlaps, base_title, chapter_people, credit_has_name, credit_people,
    drop_placement_notes, edit_one, extra_subtitle, FEAT_MARK, folded_words, guest_covered,
    is_alt_version_note, is_generic_title, labeled_year, leading_index, loose_mp4_albums,
    main_credit, majority_label, mix_title_tokens, norm_phrase, note_without_artist, paren_bits,
    parens_conflict, peel_feat, phrase_close, plain, render_credit, same_mix_title,
    same_song_year, single_name, soften_mix_title, split_filename, split_guests, squeezed,
    strip_leading_artist, strip_media_ext, strip_translit, VA_NAMES, VERSION_NOTE_WORDS,
    wrong_version_note,
)
from taggo_sources import (
    enrich_genius_song, genius_search_json, itunes_songs, search_apple_music, search_itunes,
    search_soundcloud, usable_genre,
)
from taggo_media import (
    chapter_guests, clear_cover, embed_cover, extract_cover,
)
from taggo_lyrics import (
    camel_spaced, direct_mp4_lyrics, file_artist_tag, guest_in_credit, lyrics_from_html,
    lyrics_search_queries, lyrics_title_rank, read_lyrics, search_genius,
)
from taggo_tags import (
    folder_mode, write_lyrics,
)


class MixMixin:
    """Methods of MainWindow (see main.py); only ever mixed into it."""

    def mix_chapters_cached(self):  # mix_yt_order
        import json
        try:
            mix_flag = self.file_paths[0].parent / ".musictagger-mix"
            mix_raw = mix_flag.read_text(encoding="utf-8").strip()
            if not mix_raw.startswith("{"):
                return []
            mix_ch = json.loads(mix_raw).get("chapters") or []
            return [str(x) for x in mix_ch if str(x).strip()]
        except Exception:
            return []

    def mix_chapter_number(self, row):  # mix_dur_key
        import difflib, json
        mix_ch = self.mix_chapters_cached()
        if not mix_ch:
            return 0
        mix_times = []
        try:
            mix_flag = self.file_paths[0].parent / ".musictagger-mix"
            mix_data = json.loads(mix_flag.read_text(encoding="utf-8"))
            mix_times = mix_data.get("chapter_times") or []
        except Exception:
            mix_times = []
        if len(mix_times) == len(mix_ch):
            mix_dur = 0.0
            try:
                from mutagen import File as MixAudio
                mix_obj = MixAudio(str(self.file_paths[row]))
                if mix_obj is not None and getattr(mix_obj, "info", None):
                    mix_dur = float(mix_obj.info.length or 0)
            except Exception:
                mix_dur = 0.0
            if mix_dur > 0:
                mix_diffs = []
                for mix_i, mix_se in enumerate(mix_times):
                    try:
                        mix_cd = float(mix_se[1]) - float(mix_se[0])
                    except Exception:
                        continue
                    if mix_cd > 0:
                        mix_diffs.append((abs(mix_cd - mix_dur), mix_i))
                mix_diffs.sort()
                if mix_diffs and mix_diffs[0][0] <= 1.5:
                    if len(mix_diffs) == 1 or mix_diffs[1][0] - mix_diffs[0][0] >= 0.4:
                        return mix_diffs[0][1] + 1
        mix_ch = self.mix_chapters_cached()
        if not mix_ch:
            return 0
        mix_raw_title = split_filename(self.file_paths[row].stem)[1] or ""
        mix_bare = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", mix_raw_title)
        mix_bare = re.sub(r"\s+", " ", mix_bare).strip()
        mix_cands = []
        for mix_c in (mix_raw_title, mix_bare, self.expected_identity(row)[1] or ""):
            mix_p = plain(mix_c)
            if mix_p and mix_p not in mix_cands:
                mix_cands.append(mix_p)
        if not mix_cands:
            return 0
        mix_best, mix_score_best = 0, 0.0
        for mix_i, mix_title in enumerate(mix_ch, 1):
            mix_target = plain(mix_title)
            if not mix_target:
                continue
            mix_s = 0.0
            for mix_c in mix_cands:
                if mix_c == mix_target:
                    mix_s = max(mix_s, 1.0)
                elif mix_target in mix_c or mix_c in mix_target:
                    mix_s = max(mix_s, 0.9)
                else:
                    mix_s = max(mix_s, difflib.SequenceMatcher(None, mix_c, mix_target).ratio())
            if mix_s > mix_score_best:
                mix_best, mix_score_best = mix_i, mix_s
        return mix_best if mix_score_best >= 0.62 else 0

    def apply_mix_cover(self, rows):  # mix_cover_auto
        self._mix_cover_n = 0
        self._mix_cover_rows = set()
        import json
        try:
            mix_folder = self.file_paths[0].parent
            mix_raw = (mix_folder / ".musictagger-mix").read_text(encoding="utf-8").strip()
            if not mix_raw.startswith("{"):
                return 0
            mix_meta = json.loads(mix_raw)
            if (mix_meta.get("cover_source") or "youtube") != "youtube":
                return 0
            mix_img = mix_folder / (mix_meta.get("cover_file") or ".musictagger-cover-square.jpg")
            if not mix_img.exists():
                return 0
            mix_bytes = mix_img.read_bytes()
            mix_done = 0
            for mix_r in rows:
                try:
                    embed_cover(self.file_paths[mix_r], mix_bytes, self.read_tags(self.file_paths[mix_r]))
                    mix_done += 1
                    self._mix_cover_rows.add(mix_r)
                except Exception as exc:
                    log_problem("обложка микса", exc)
            self._mix_cover_n = mix_done
            return mix_done
        except Exception:
            return 0

    def chapter_rows(self):  # mix_yt_rows
        mix_found = self.mix_numbers()
        if mix_found:
            return mix_found
        if self.is_chapter_mix():
            mix_map = {}
            for mix_r in range(len(self.file_paths)):
                mix_map[mix_r] = self.mix_chapter_number(mix_r) or (mix_r + 1)
            return mix_map
        return {}

    def chapter_number(self, row):  # mix_chapter_helpers
        if not isinstance(row, int) or row < 0 or row >= len(self.file_paths):
            return 0
        mix_n = leading_index(self.file_paths[row].stem)
        if mix_n:
            return mix_n
        if self.is_chapter_mix():
            mix_yt = self.mix_chapter_number(row)
            if mix_yt:
                return mix_yt
            mix_vals = self.row_values(row)
            mix_t = (mix_vals[5] if len(mix_vals) > 5 else "") or ""
            mix_t = mix_t.strip().split("/")[0].strip()
            if mix_t.isdigit():
                return int(mix_t)
            return row + 1
        return 0

    def mix_numbers(self):
        found = []
        for row, path in enumerate(self.file_paths):
            number = leading_index(path.stem)
            if number:
                found.append((row, number))
        if len(found) < 2 or len(found) * 2 < len(self.file_paths):
            return {}
        return {row: number for row, number in found}

    def is_chapter_mix(self):  # mix_flag_file
        mix_flag = None
        try:
            mix_flag = self.file_paths[0].parent / ".musictagger-mix"
            if mix_flag.exists():
                return True
            if folder_mode(self.file_paths[0].parent) in ("album", "playlist", "dj"):
                return False  # downloaded as an album or playlist: "01 Title" names are not chapters
        except Exception:
            mix_flag = None
        numbers = self.mix_numbers()
        if not numbers:
            return False
        chapters = 0
        for row in numbers:
            stripped = re.sub(r"^\d{1,3}[\s._-]+", "", self.file_paths[row].stem)
            if " - " not in stripped:
                chapters += 1
        return chapters * 2 >= len(numbers)

    def restore_mix_order(self, only_empty=False):
        numbers = self.chapter_rows()
        if not numbers:
            return []
        total = str(len(self.file_paths)) if self.is_chapter_mix() else ""
        changed = []
        for row, number in numbers.items():
            values = list(self.row_values(row))
            while len(values) < TAG_VALUE_COUNT:
                values.append("")
            track = str(number)
            dirty = False
            if only_empty and (values[5] or "").strip():
                continue  # the lookup already gave this track its number in its album
            if values[5] != track:
                values[5] = track
                dirty = True
            if total and values[7] != total:
                values[7] = total
                dirty = True
            if not dirty:
                continue
            for col, value in enumerate(values, start=1):
                cell = self.table.item(row, col)
                if cell is None:
                    self.table.setItem(row, col, QTableWidgetItem(value))
                elif cell.text() != value:
                    cell.setText(value)
            changed.append(row)
        return changed

    def apply_loaded_mix_order(self):
        if not self.is_chapter_mix():
            # a playlist or album named '01 Artist - Title': that number is the place in the download,
            # not the track's number in its album. Opening a folder must not rewrite its files
            return
        for row in self.restore_mix_order():
            tags = self.row_values(row)
            try:
                self.write_tags(self.file_paths[row], tags)
            except Exception:
                continue
            self.original[row] = tags

    def mix_strict_title(self, title):
        _main, guests = peel_feat(title or "")
        if guests:
            return True
        tokens = [word for word in plain(base_title(title or "")).split() if word]
        return len(tokens) >= 1

    def shape_mix_hit(self, picked, query_title):
        picked = dict(picked or {})
        artist = tidy_artist_credit(strip_translit(picked.get("artist") or ""))  # mix_shape_tidy
        title_text = tidy_title_punct(strip_translit(picked.get("title") or "") or (query_title or ""))  # mix_title_punct
        native = re.match(r"^([^A-Za-z(]+?)\s*\(([^()]*[A-Za-z][^()]*)\)\s*$", title_text)
        if native and not re.search(r"[A-Za-zА-Яа-яЁё]", native.group(1)) and query_title \
                and self.mix_titles_same(query_title, native.group(2)):
            title_text = native.group(2).strip()  # '鈍ら墓地 (Cemetery Blunts)' -> 'Cemetery Blunts', as the mix calls it
        title_main, title_guests = peel_feat(title_text)
        people = credit_people(artist)
        seen = {plain(person) for person in people}
        for guest in split_guests(title_guests):
            if plain(guest) and plain(guest) not in seen:
                seen.add(plain(guest))
                people.append(guest)
        if guest_covered(query_title, picked) == "yes":
            _query_main, query_guests = peel_feat(query_title or "")
            for guest in split_guests(query_guests):
                if not plain(guest) or plain(guest) in seen:
                    continue
                if any(artist_overlaps(guest, person) for person in people):
                    continue
                seen.add(plain(guest))
                people.append(guest)
        raw_main, raw_guests = peel_feat(artist)
        one = single_name(raw_main)
        if not one and not raw_guests and people:
            one = people[0]
        if not one:
            hinted = single_name(picked.get("album_artist") or "")
            if hinted and hinted != "Various Artists" and artist_overlaps(hinted, artist):
                one = hinted
        if one and len(people) > 1 and any(plain(one) == plain(person) for person in people):
            display = render_credit(people, one, "feat")
        elif one:
            display = one
        else:
            display = artist
        genre = ""
        if (picked.get("source") or "") != "SoundCloud":
            genre = usable_genre(picked.get("genre") or "")
        year = str(picked.get("year") or "")[:4]
        if not (len(year) == 4 and year.isdigit()):
            year = ""
        stated = labeled_year(title_text) or labeled_year(query_title)
        if stated:
            year = stated
        return {
            "source": picked.get("source") or "",
            "artist": display,
            "title": title_main or title_text,
            "album": "",
            "year": year,
            "genre": genre,
            "cover": picked.get("cover") or "",
            "track": "",
            "total": "",
            "album_artist": one or "",
            "path": picked.get("path") or "",
            "release": picked.get("release") or "",
        }

    def mix_anchor_name(self, picks):
        counts = {}
        labels = {}
        for picked in picks:
            one = main_credit((picked or {}).get("artist") or "")
            key = plain(one)
            if not key or key in VA_NAMES:
                continue
            counts[key] = counts.get(key, 0) + 1
            labels.setdefault(key, one)
        return majority_label(counts, labels)

    def mix_titles_same(self, query, got):
        if is_generic_title(got) and plain(got) != plain(query) and not is_generic_title(paren_bits(query)[0]):
            # a page called only 'Interlude' is not 'have my way (interlude)'
            return False
        if self._mix_titles_same(query, got):
            return True
        bare = drop_placement_notes(query)
        # 'have my way (interlude)' is the page 'Play My Money (Have My Way)': '(interlude)' only says where it sits
        return bare != query and self._mix_titles_same(bare, got)

    def _mix_titles_same(self, query, got):
        try:
            rank = lyrics_title_rank(query, got)
        except Exception:
            rank = None
        if rank and (rank[0] or rank[1] or rank[3] or rank[4]):
            return True
        return same_mix_title(query, got)

    def pick_mix_hit(self, anchor, query_title, items):
        if not anchor:
            return None
        ranked = []
        for item in items or []:
            if not credit_has_name(item.get("artist") or "", anchor):
                continue
            if not self.mix_titles_same(query_title, item.get("title") or ""):
                continue
            ranked.append(item)
        if not ranked:
            return None
        usable = [item for item in ranked if guest_covered(query_title, item) != "no"]
        if not usable:
            for item in ranked:
                blob = f"{item.get('artist') or ''} {item.get('title') or ''}"
                _main, guests = peel_feat(blob)
                if not guests:
                    usable.append(item)
        if not usable:
            return None
        _query_main, query_guests = peel_feat(query_title or "")
        if not query_guests:
            mix_anchor_words = set(folded_words(anchor))
            mix_strict = []
            for mix_item in usable:
                mix_main2, _mg2 = peel_feat(mix_item.get("artist") or "")
                mix_got2 = set(folded_words(mix_main2))
                if mix_got2 and (mix_anchor_words <= mix_got2 or mix_got2 <= mix_anchor_words):
                    mix_strict.append(mix_item)
            if mix_strict:  # mix_strict_soft
                usable = mix_strict
            if not usable:
                return None
        if not query_guests:
            no_guest = []
            for item in usable:
                blob = f"{item.get('artist') or ''} {item.get('title') or ''}"
                _hit_main, hit_guests = peel_feat(blob)
                if not hit_guests:
                    no_guest.append(item)
            if no_guest:  # mix_soft_solo
                usable = no_guest
            if not usable:
                return None

        def extra_notes(text):
            found = []
            for part in re.findall(r"[\(\[]([^)\]]+)[\)\]]", text or ""):
                if re.search(r"\b(?:feat\.?|ft\.?|featuring)\b", part, re.IGNORECASE):
                    continue
                token = plain(part)
                if token:
                    found.append(token)
            return found

        query_notes = extra_notes(query_title)

        def score(item):
            hit_title = item.get("title") or ""
            exact = mix_title_tokens(query_title) == mix_title_tokens(hit_title)
            raw_equal = plain(soften_mix_title(query_title)) == plain(soften_mix_title(hit_title))
            notes = extra_notes(hit_title)
            extra_note = 0 if any(part not in query_notes for part in notes) else 1
            guest = guest_covered(query_title, item)
            year = 1 if str(item.get("year") or "")[:4].isdigit() else 0
            genre = 0
            if (item.get("source") or "") != "SoundCloud" and usable_genre(item.get("genre") or ""):
                genre = 1
            lyric_rank = (0, 0, 0, 0, 0)
            try:
                lyric_rank = lyrics_title_rank(query_title, hit_title) or lyric_rank
            except Exception:
                pass
            _mix_out, mix_parts = paren_bits(query_title)
            kept_alias = True
            if mix_parts:
                hit_plain = plain(hit_title)
                kept_alias = any(norm_phrase(part) and norm_phrase(part) in hit_plain for part in mix_parts)
            return (
                1 if lyric_rank[0] else 0,
                1 if exact and kept_alias else 0,
                1 if (lyric_rank[1] or lyric_rank[3] or lyric_rank[4]) else 0,
                1 if exact else 0,
                1 if raw_equal else 0,
                extra_note,
                2 if guest == "yes" else 1,
                year + genre,
            )

        _qm, qg = peel_feat(query_title or "")
        if not qg:
            mix_solo_first = []
            for mix_item in usable:
                mix_people = credit_people(mix_item.get("artist") or "")
                if len(mix_people) == 1 and artist_overlaps(anchor, mix_people[0]):
                    mix_solo_first.append(mix_item)
            if mix_solo_first:
                usable = mix_solo_first
                mix_first_match = []
                for mix_item in usable:
                    mix_pp = credit_people(mix_item.get("artist") or "")
                    if mix_pp and artist_overlaps(anchor, mix_pp[0]):
                        mix_first_match.append(mix_item)
                if mix_first_match:
                    usable = mix_first_match
        return self.keep_mix_year(max(usable, key=score), query_title, usable)

    def keep_mix_year(self, chosen, query_title, siblings):
        chosen = dict(chosen or {})
        stated = labeled_year(chosen.get("title") or "") or labeled_year(query_title)
        if stated:
            chosen["year"] = stated
            return chosen
        year = str(chosen.get("year") or "")[:4]
        if len(year) == 4 and year.isdigit() and (chosen.get("source") or "") != "SoundCloud":
            return chosen
        who = main_credit(chosen.get("artist") or "")
        borrowed = same_song_year(who, query_title, siblings)
        if borrowed:
            chosen["year"] = borrowed
        elif not (len(year) == 4 and year.isdigit()):
            chosen["year"] = ""
        return chosen

    def mix_source_text(self):
        import json
        cached = getattr(self, "_mix_desc_text", None)
        if cached is not None:
            return cached
        self._mix_desc_text = ""
        if not self.file_paths:
            return ""
        flag = self.file_paths[0].parent / ".musictagger-mix"
        try:
            data = json.loads(flag.read_text(encoding="utf-8"))
        except Exception:
            return ""
        desc = data.get("description") or ""
        if not desc:
            url = data.get("url") or ""
            if url:
                try:
                    import yt_dlp

                    def video_info():
                        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
                            return ydl.extract_info(url, download=False) or {}

                    info = off_ui(video_info) or {}
                    desc = info.get("description") or ""
                except Exception:
                    desc = ""
                if desc:
                    data["description"] = desc
                    try:
                        flag.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                    except Exception:
                        pass
        self._mix_desc_text = desc or ""
        return self._mix_desc_text

    def mix_video_year(self):
        """Year the mix video was uploaded on YouTube: every track of the mix gets it.
        Read from the marker; fetched once and saved there, so a later takedown does not lose it."""
        import json
        if not self.file_paths:
            return ""
        folder = self.file_paths[0].parent
        cached = getattr(self, "_mix_year_cache", None)
        if cached and cached[0] == str(folder):
            return cached[1]
        flag = folder / ".musictagger-mix"
        year = ""
        try:
            data = json.loads(flag.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict):
            stamp = str(data.get("upload_date") or "")
            if not stamp and data.get("url"):
                try:
                    import yt_dlp

                    def video_info(url=data.get("url")):
                        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
                            return ydl.extract_info(url, download=False) or {}

                    info = off_ui(video_info) or {}
                except Exception:
                    info = {}
                stamp = str(info.get("upload_date") or info.get("release_date") or "")
                if not stamp and info.get("timestamp"):
                    try:
                        stamp = time.strftime("%Y%m%d", time.gmtime(int(info["timestamp"])))
                    except Exception:
                        stamp = ""
                if stamp:
                    data["upload_date"] = stamp
                    if not data.get("description") and info.get("description"):
                        data["description"] = info.get("description")
                    try:
                        flag.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                    except Exception:
                        pass
            if len(stamp) >= 4 and stamp[:4].isdigit():
                year = stamp[:4]
        self._mix_year_cache = (str(folder), year)
        return year

    def mix_aka_hit(self, anchor, title):
        raw = (title or "").strip()
        want = plain(raw)
        if not anchor or not want:
            return None

        def other_name(text):
            found = []
            pair = re.compile(
                r'["“]([^"”\n]{1,80})["”]\s*,?\s*(?:also known as|a\.k\.a\.|aka)\s*["“]([^"”\n]{1,80})["”]',
                re.I,
            )
            paren = re.compile(
                r'([^\n()]{1,80})\s*\(\s*(?:aka|a\.k\.a\.|also known as)\s+([^)\n]{1,80})\)',
                re.I,
            )
            for left, right in list(pair.findall(text or "")) + list(paren.findall(text or "")):
                if plain(left) == want and plain(right) not in {"", want}:
                    found.append(right.strip(" \"'"))
                elif plain(right) == want and plain(left) not in {"", want}:
                    found.append(left.strip(" \"'"))
            uniq = []
            for name in found:
                if plain(name) not in {plain(item) for item in uniq}:
                    uniq.append(name)
            if len(uniq) == 1:
                return uniq[0]
            return ""

        other = other_name(self.mix_source_text())
        if other:
            hit = self.mix_web_match(anchor, other)
            if hit:
                hit = dict(hit)
                hit["_aka"] = True
                return hit
        found = []
        seen = set()
        for query in (raw, "also known as " + raw):
            try:
                batch = search_genius(anchor, query, details=False)
            except Exception:
                batch = []
            for item in batch or []:
                key = item.get("api_path") or item.get("path") or item.get("title")
                if not key or key in seen:
                    continue
                seen.add(key)
                found.append(item)
        hits = []
        mention = re.compile(r'(?:also known as|a\.k\.a\.|aka)\s+["“]([^"”\n]{1,80})["”]', re.I)
        for item in found[:4]:
            if not credit_has_name(item.get("artist") or "", anchor):
                continue
            if plain(item.get("title") or "") == want:
                continue
            api = item.get("api_path") or ""
            if not api:
                continue
            try:
                detail = http_json("https://genius.com/api" + api, GENIUS_UA)
                song = detail.get("response", {}).get("song") or {}
            except Exception:
                continue
            about = ""
            desc = song.get("description") or {}
            if isinstance(desc, dict):
                about = desc.get("plain") or ""
            if not about:
                anns = (song.get("description_annotation") or {}).get("annotations") or []
                if anns:
                    about = ((anns[0].get("body") or {}).get("plain")) or ""
            named = other_name(about)
            mentioned = any(plain(bit) == want for bit in mention.findall(about or ""))
            if named or mentioned:
                official = dict(item)
                if song.get("title"):
                    official["title"] = song.get("title")
                hits.append(official)
        if len(hits) != 1:
            return None
        hit = hits[0]
        if hit.get("source") == "Genius":
            try:
                hit = enrich_genius_song(hit)
            except Exception:
                hit = dict(hits[0])
        hit = dict(hit)
        hit["_aka"] = True
        return hit

    def mix_typo_hit(self, anchor, title):
        raw = (title or "").strip()
        flat = squeezed(raw)
        if not anchor or len(flat) < 12:
            return None
        queries = [raw]
        try:
            spaced = camel_spaced(raw)
        except Exception:
            spaced = ""
        if spaced and spaced not in queries:
            queries.append(spaced)
        found = []
        seen = set()
        for query in queries:
            try:
                batch = search_genius(anchor, query, details=False)
            except Exception:
                batch = []
            for item in batch or []:
                key = item.get("path") or item.get("title")
                if not key or key in seen:
                    continue
                seen.add(key)
                found.append(item)
        hits = []
        for item in found:
            if not credit_has_name(item.get("artist") or "", anchor):
                continue
            got = squeezed(item.get("title") or "")
            if len(got) < 12 or not edit_one(flat, got):
                continue
            hits.append(item)
        if len(hits) != 1:
            return None
        hit = dict(hits[0])
        if hit.get("source") == "Genius":
            try:
                hit = enrich_genius_song(hit)
            except Exception:
                hit = dict(hits[0])
        hit = dict(hit)
        hit["_typo"] = True
        return hit

    def mix_web_match(self, anchor, title):
        if not anchor or not (title or "").strip():
            return None
        raw = title.strip()
        self._mix_web_pool = []
        mix_weak_hit = None
        variants = []
        bare = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", raw)
        bare = re.sub(r"\s+", " ", bare).strip(" -")
        for query in (raw, soften_mix_title(raw), bare):
            if query and query not in variants:
                variants.append(query)
        try:
            for query in lyrics_search_queries(raw):
                if query and query not in variants:
                    variants.append(query)
        except Exception:
            pass

        def genius(artist, query):
            try:
                return search_genius(artist, query, details=False)
            except Exception:
                return []

        def soundcloud(artist, query):
            try:
                found, _error = search_soundcloud(artist, query)
            except Exception:
                return []
            return found or []

        # Genius first (with the mix artist, then without), SoundCloud only as the last resort:
        # a Genius page carries the real credits, a SoundCloud upload is often a fan re-upload
        searches = []
        for query in variants:
            searches.append((anchor, query, genius))
        for query in variants:
            searches.append(("", query, genius))
        for query in variants:
            searches.append((anchor, query, soundcloud))
        for query in variants:
            searches.append(("", query, soundcloud))
        main_tried = False
        for artist, query, finder in searches:
            if finder is soundcloud and mix_weak_hit is None and not main_tried:
                main_tried = True
                main_hit = self.mix_alt_version_hit(anchor, raw, self._mix_web_pool) or \
                    self.mix_main_title_hit(anchor, raw, self._mix_web_pool)
                if main_hit:
                    return main_hit
            if finder is soundcloud and mix_weak_hit is not None:
                # Genius already knows the song (credited to someone else first, e.g. Seezyn ft. Juice WRLD):
                # trust that over a SoundCloud re-upload that just puts the mix artist first
                return mix_weak_hit
            batch = finder(artist, query)
            self._mix_web_pool.extend(batch or [])
            hit = self.pick_mix_hit(anchor, raw, self._mix_web_pool)
            if not hit:
                continue
            if hit.get("source") == "Genius":
                hit = enrich_genius_song(hit)
                if not credit_has_name(hit.get("artist") or "", anchor):
                    continue
                if not self.mix_titles_same(raw, hit.get("title") or ""):
                    continue
                if guest_covered(raw, hit) == "no":
                    continue
            elif hit.get("source") == "SoundCloud":
                # an upload titled only by the alt name ('Pretty Much' for 'Midas Touch (Pretty Much)')
                # would throw away the main title the mix uses
                raw_main = paren_bits(raw)[0]
                hit_main = paren_bits(hit.get("title") or "")[0]
                if raw_main and not phrase_close(raw_main, hit_main):
                    continue
                hit = dict(hit)
                hit["genre"] = ""
            hit = self.keep_mix_year(hit, raw, self._mix_web_pool)
            mix_hp = credit_people(hit.get("artist") or "")
            if not (mix_hp and artist_overlaps(anchor, mix_hp[0])):
                if mix_weak_hit is None:
                    mix_weak_hit = hit
                continue
            return hit
        return mix_weak_hit

    def mix_alt_version_hit(self, anchor, raw, pool):
        """'Sub Woofer (Alt Mix)' in the mix is 'Sub Woofer (V2)' on Genius: both only say 'the other version'.
        Taken when the artist has exactly one page with that title marked as another version."""
        main, notes = paren_bits(raw)
        if not main or not any(is_alt_version_note(note) for note in notes):
            return None
        pages = {}
        for item in pool or []:
            if item.get("source") != "Genius" or not credit_has_name(item.get("artist") or "", anchor):
                continue
            g_main, g_notes = paren_bits(item.get("title") or "")
            if not g_notes or not phrase_close(main, g_main):
                continue
            if not any(is_alt_version_note(note) for note in g_notes):
                continue
            if not all(is_alt_version_note(note) or FEAT_MARK.match(note) for note in g_notes):
                continue  # '(V2) (Remix)' is something else again
            pages.setdefault(item.get("path") or item.get("title"), item)
        if len(pages) != 1:
            return None  # V2 and V3 both there: no way to tell which one the mix plays
        hit = next(iter(pages.values()))
        try:
            hit = enrich_genius_song(hit)
        except Exception:
            hit = dict(hit)
        hit = dict(hit)
        if guest_covered(raw, hit) == "no":
            return None
        hit["_aka"] = True  # another name for the chapter: the write step accepts it
        return self.keep_mix_year(hit, raw, pool)

    def mix_main_title_hit(self, anchor, raw, pool):
        """Leak mixes name chapters 'Title (Other Name)' while Genius may only have 'Title' or
        'Title (Another Name)'. Take the one Genius page by the mix artist with that main title
        before trusting a SoundCloud re-upload. '(with X)' prefers the page that credits X."""
        guests = [g.strip() for g in re.findall(r"[\(\[]\s*with\s+([^)\]]+)[\)\]]", raw, flags=re.I)]
        core = re.sub(r"\s*[\(\[]\s*with\s+[^)\]]+[\)\]]", "", raw, flags=re.I).strip()
        core, feat_guests = peel_feat(core)
        guests += split_guests(feat_guests)
        main = paren_bits(core)[0]
        if not main:
            return None
        versions = VERSION_NOTE_WORDS | {"remix", "remixed", "mix", "freestyle", "snippet"}
        pages = {}
        for item in pool or []:
            if item.get("source") != "Genius":
                continue
            got = item.get("title") or ""
            who = item.get("artist") or ""
            if not credit_has_name(who, anchor):
                continue
            g_main, g_notes = paren_bits(got)
            if not phrase_close(main, g_main):
                continue
            if any(set(note_without_artist(n, anchor).split()) & versions for n in g_notes):
                continue
            pages.setdefault(item.get("path") or got, item)
        found = list(pages.values())
        if len(found) > 1:
            # 'Goku' by Playboi Carti beats 'Goku' by Groovsantana (Ft. Playboi Carti)
            own = [i for i in found if artist_overlaps(anchor, main_credit(i.get("artist") or "") or "")]
            if own:
                found = own
        if guests and len(found) > 1:
            with_guest = [i for i in found if any(guest_in_credit(g, i.get("artist") or "") for g in guests)]
            if with_guest:
                found = with_guest
        if len(found) != 1:
            return None
        hit = found[0]
        try:
            hit = enrich_genius_song(hit)
        except Exception:
            hit = dict(hit)
        hit = dict(hit)
        if guest_covered(raw, hit) == "no":
            return None
        hit["_aka"] = True  # another name for the chapter: the write step accepts it and remembers it
        return self.keep_mix_year(hit, raw, pool)

    def genius_exact_pages(self, title):
        raw = strip_media_ext(title or "").strip()
        want = squeezed(raw)
        if len(want) < 12 or "(" in raw or "[" in raw:
            return []
        found = []
        seen = set()
        for query in (raw, raw + ".mp4"):
            try:
                payload = genius_search_json(query, "song")
            except Exception:
                continue
            for section in (payload.get("response") or {}).get("sections") or []:
                if section.get("type") not in ("song", "top_hit"):
                    continue
                for hit in section.get("hits") or []:
                    result = hit.get("result") or {}
                    if result.get("_type") != "song":
                        continue
                    key = result.get("id") or result.get("path")
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    if squeezed(strip_media_ext(result.get("title") or "")) != want:
                        continue
                    if parens_conflict(raw, result.get("title") or ""):
                        continue
                    found.append(result)
        return found

    def rescue_mix_pages(self, rows):
        anchor = self.mix_album_artist() or getattr(self, "_mix_anchor_hint", "")
        fixed = []
        for row in rows:
            title = self.row_values(row)[1] or ""
            artist = self.row_values(row)[0] or ""
            pages = self.genius_exact_pages(title)
            people = {}
            for page in pages:
                who = main_credit(page.get("artist_names") or "")
                if who:
                    people.setdefault(plain(who), (who, page))
            if len(people) != 1:
                continue
            who, page = next(iter(people.values()))
            changed = False
            anchor_only = (not artist) or (anchor and plain(artist) == plain(anchor))
            if who and anchor_only and not artist_overlaps(who, artist or anchor):
                if self.write_cell(row, 0, who):
                    changed = True
                    self.save_row(row, self.file_paths[row].name, [])
            page_path = page.get("path") or ""
            if page_path and not (read_lyrics(self.file_paths[row]) or "").strip():
                if not page_path.startswith("/"):
                    page_path = "/" + page_path
                try:
                    html = http_bytes("https://genius.com" + page_path, GENIUS_UA).decode("utf-8", "replace")
                    text = lyrics_from_html(html)
                except Exception:
                    text = ""
                if text:
                    try:
                        write_lyrics(self.file_paths[row], text)
                        changed = True
                    except Exception as exc:
                        log_problem("запись текста песни (микс)", exc)
            if changed:
                fixed.append(self.file_paths[row].name)
        return fixed

    def fix_side_and_mp4(self, rows):
        fixed = []
        for row in rows:
            try:
                name = self.file_paths[row].name
                path = self.file_paths[row]
                file_title = re.sub(r"^\d{1,3}[\s._-]+", "", path.stem).strip()
                file_title = strip_media_ext(file_title)
                file_title = re.sub(r"(?<=\S)([(\[])", r" \1", file_title)
                file_title = re.sub(r"\s+", " ", file_title).strip()
                cell = self.row_values(row)[1] or ""
                if cell and wrong_version_note(file_title, cell, self.row_values(row)[0] or ""):
                    if self.write_cell(row, 1, file_title):
                        self.save_row(row, name, [])
                    try:
                        write_lyrics(path, "")
                    except Exception:
                        pass
                    fixed.append(name)
                    cell = file_title
                title = cell or file_title
                if "(" in title or "[" in title or len(squeezed(strip_media_ext(title))) < 12:
                    continue
                if (read_lyrics(path) or "").strip():
                    continue
                artist = self.row_values(row)[0] or ""
                try:
                    album_artist = self.row_values(row)[6] or ""
                except Exception:
                    album_artist = ""
                people = {}
                for query in (title, strip_media_ext(title) + ".mp4"):
                    try:
                        batch = search_genius("", query, details=False) or []
                    except Exception:
                        batch = []
                    for item in batch:
                        got = item.get("title") or ""
                        if squeezed(strip_media_ext(got)) != squeezed(strip_media_ext(title)):
                            continue
                        if extra_subtitle(title, got):
                            continue
                        who = main_credit(item.get("artist") or "")
                        if who:
                            people.setdefault(plain(who), (who, item))
                text = ""
                if len(people) == 1:
                    who, item = next(iter(people.values()))
                    named = chapter_guests(file_title)
                    if named and not any(guest_in_credit(g, item.get("artist") or "") for g in named):
                        # the chapter names its guests ('ft. Destroy Lonely & Lil Tecca') and this page has none
                        # of them: someone else's song with the same title (Out of Eden 'Shoulda Listened')
                        continue
                    current = main_credit(artist) or artist
                    home = main_credit(album_artist) or album_artist or current
                    if who and home and plain(current) == plain(home) and not artist_overlaps(who, current):
                        if self.write_cell(row, 0, who):
                            year = str(item.get("year") or "")[:4]
                            if len(year) == 4 and year.isdigit():
                                self.write_cell(row, 3, year)
                            self.save_row(row, name, [])
                            artist = who
                            fixed.append(name)
                    page = item.get("path") or ""
                    if artist and not (artist_overlaps(who, artist) or credit_has_name(item.get("artist") or "", artist)):
                        page = ""  # someone else's song with the same title
                    if page:
                        if not page.startswith("/"):
                            page = "/" + page
                        try:
                            html = http_bytes("https://genius.com" + page, GENIUS_UA).decode("utf-8", "replace")
                            if "data-lyrics-container" in html:
                                text = lyrics_from_html(html)
                        except Exception:
                            text = ""
                if not text:
                    text = direct_mp4_lyrics(artist, title)
                if text:
                    write_lyrics(path, text)
                    fixed.append(name)
            except Exception:
                continue
        return fixed

    def restamp_mix_credit(self, row):
        if not self.chapter_number(row):
            return False
        values = list(self.row_values(row))
        while len(values) < TAG_VALUE_COUNT:
            values.append("")
        one = self.mix_album_artist() or getattr(self, "_mix_anchor_hint", "") or main_credit(values[0])
        if not one or one == "Various Artists" or values[6] == one:
            return False
        values[6] = one
        for col, value in enumerate(values, start=1):
            cell = self.table.item(row, col)
            if cell is None:
                self.table.setItem(row, col, QTableWidgetItem(value))
            elif cell.text() != value:
                cell.setText(value)
        return True

    def write_cell(self, row, index, value):
        value = "" if value is None else str(value)
        col = index + 1
        cell = self.table.item(row, col)
        current = cell.text().strip() if cell else ""
        if current == value:
            return False
        if cell is None:
            self.table.setItem(row, col, QTableWidgetItem(value))
        else:
            cell.setText(value)
        return True

    def mix_release_album(self):
        numbers = list(self.chapter_rows())
        counts = {}
        labels = {}
        generic = {"downloads", "download", "music", "desktop", "audio", "new", "mix", "mixes", "youtube"}
        for row in numbers:
            title_key = plain(self.row_values(row)[1])
            seen = set()
            found = list(loose_mp4_albums(self.file_paths[row]))
            cell = self.row_values(row)[2]
            if cell:
                found.append(cell)
            for album in found:
                key = plain(album)
                if not key or key in seen or key == title_key:
                    continue
                seen.add(key)
                counts[key] = counts.get(key, 0) + 1
                labels.setdefault(key, album.strip())
        if counts:
            best = max(counts, key=counts.get)
            if counts[best] >= 2 and counts[best] * 2 >= max(len(numbers), 1):
                return labels[best]
        if not self.file_paths:
            return ""
        folder = self.file_paths[0].parent.name.strip()
        if plain(folder) in generic:
            return ""
        return folder

    def cleaned_mix_album(self, source):
        artists = []
        for row in self.chapter_rows():
            one = main_credit(self.row_values(row)[0])
            if one:
                artists.append(one)
        name = strip_leading_artist(source, artists)
        if not name or plain(name) in {plain(artist) for artist in artists}:
            return ""
        return name

    def dominant_mix_genre(self, rows):
        counts = {}
        labels = {}
        for row in rows:
            genre = usable_genre(self.row_values(row)[4])
            key = plain(genre)
            if not key:
                continue
            counts[key] = counts.get(key, 0) + 1
            labels.setdefault(key, genre)
        if not counts:
            return "", counts
        top = max(counts, key=counts.get)
        if counts[top] < 3 or counts[top] * 2 < sum(counts.values()):
            return "", counts
        return labels[top], counts

    def mix_song_year(self, artist, title):
        if not artist or not title:
            return ""
        stated = labeled_year(title)
        if stated:
            return stated
        queries = []
        bare = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", title)
        bare = re.sub(r"\s+", " ", bare).strip(" -")
        for query in (bare, soften_mix_title(title), title):
            if query and query not in queries:
                queries.append(query)
        for query in queries:
            try:
                genius_hits = search_genius(artist, query, details=False)
            except Exception:
                genius_hits = []
            borrowed = same_song_year(artist, title, genius_hits)
            if borrowed:
                return borrowed
            enriched = 0
            for item in genius_hits:
                if enriched >= 2:
                    break
                who = main_credit(item.get("artist") or "") or (item.get("artist") or "")
                if not artist_overlaps(artist, who) or not same_mix_title(title, item.get("title") or ""):
                    continue
                enriched += 1
                item = enrich_genius_song(item)
                year = str(item.get("year") or "")[:4]
                if len(year) == 4 and year.isdigit():
                    return year
                stated_hit = labeled_year(item.get("title") or "")
                if stated_hit:
                    return stated_hit
            batches = []
            for finder in (search_itunes, search_apple_music):
                try:
                    batches.extend(finder(artist, query) or [])
                except Exception:
                    pass
            try:
                batches.extend(itunes_songs({
                    "term": query, "entity": "song", "attribute": "songTerm", "limit": 25,
                }) or [])
            except Exception:
                pass
            borrowed = same_song_year(artist, title, batches)
            if borrowed:
                return borrowed
        return ""

    def mix_anchor_validated(self, rows, album_source):  # mix_anchor_general
        hint = (getattr(self, "_mix_anchor_hint", "") or "").strip()
        candidates = []
        if hint:
            candidates.append(hint)
            words = hint.split()
            while len(words) > 1:
                words = words[1:]
                candidates.append(" ".join(words))
        try:
            alt = self.playlist_artist_hint(rows, album_source)
        except Exception:
            alt = ""
        if alt and alt not in candidates:
            candidates.append(alt)
        if len(candidates) <= 1:
            return hint
        probes = []
        for row in rows or []:
            try:
                title = (self.expected_identity(row)[1] or "").strip().rstrip(".")
            except Exception:
                continue
            if len(squeezed(title)) < 8 or title in probes:
                continue
            probes.append(title)
            if len(probes) >= 3:
                break
        if not probes:
            return hint
        best, best_hits = hint, -1
        for cand in candidates:
            hits = 0
            for title in probes:
                try:
                    found = search_genius(cand, title, details=False)
                except Exception:
                    found = []
                if any(artist_overlaps(cand, item.get("artist") or "") for item in found or []):
                    hits += 1
                if hits >= 2:
                    return cand
            if hits > best_hits:
                best, best_hits = cand, hits
        return best

    def playlist_artist_hint(self, rows, album_source):
        generic = {
            "chill", "playlist", "playlists", "best", "of", "the", "a", "an",
            "mix", "mixes", "radio", "vol", "volume", "type", "beat", "beats",
            "official", "music", "song", "songs", "full", "album", "ep", "lp",
            "hq", "hd", "audio", "video", "youtube", "new", "top", "hit", "hits",
            "classic", "classics", "underground", "relaxed", "relaxing", "study",
            "sleep", "late", "night", "hour", "hours", "leak", "leaks",
            "unreleased", "rare", "compilation", "complete", "all", "collection",
            "tape", "mixtape", "freestyle", "freestyles", "slowed", "reverb",
            "nightcore", "sped", "version", "edit", "remix", "lofi", "hip",
            "hop", "rap", "part", "pt", "feat", "ft",
        }
        blobs = []
        folder = self.file_paths[0].parent.name if self.file_paths else ""
        for text in (album_source or "", folder):
            head = re.split(r"[|•:/]", text or "", maxsplit=1)[0].strip()
            if head and head not in blobs:
                blobs.append(head)
        guess = ""
        for head in blobs:
            kept = []
            for word in re.findall(r"[A-Za-z0-9][A-Za-z0-9.&']*", head):
                if plain(word) in generic or len(plain(word)) < 2:
                    continue
                kept.append(word)
            if 1 <= len(kept) <= 3:
                guess = " ".join(kept)
                break
        if not guess:
            return ""
        probes = []
        for row in rows or []:
            title = (self.expected_identity(row)[1] or "").strip().rstrip(".")
            if len(squeezed(title)) < 12 or title in probes:
                continue
            probes.append(title)
            if len(probes) >= 3:
                break
        if len(probes) < 2:
            return ""
        hits = 0
        for title in probes:
            try:
                found = search_genius(guess, title, details=False)
            except Exception:
                found = []
            if any(
                artist_overlaps(guess, item.get("artist") or "")
                and same_mix_title(title, item.get("title") or "")
                for item in found or []
            ):
                hits += 1
        if hits >= 2:
            return guess
        return ""

    def lookup_mix(self, rows):
        job = self.__dict__.get("_queue_job")
        if isinstance(job, dict) and job.get("path"):
            try:
                wanted = str(Path(job["path"]).resolve())
                have = str(self.file_paths[0].parent.resolve()) if self.file_paths else ""
                if have != wanted:
                    self.load_folder(str(job["path"]))
            except Exception:
                pass
        rows = [row for row in range(len(self.file_paths)) if self.chapter_number(row)]
        if not rows:
            QMessageBox.information(self, "Нет микса", "В выбранных файлах нет нумерации микса.")
            return
        progress = self.make_progress("Ищу теги микса...", "Стоп", 0, len(rows), self)
        if isinstance(getattr(self, "_queue_job", None), dict):
            self._queue_job["_total"] = len(rows)
            self._queue_job["_step"] = 0
            self._queue_job["_pulse_stage"] = ""
            progress.queue_job = self._queue_job
        progress.setWindowModality(Qt.WindowModality.NonModal)
        progress.setMinimumDuration(0)
        self._tag_job = self.__dict__.get("_queue_job") if isinstance(self.__dict__.get("_queue_job"), dict) else None
        # the per-track counter comes from queue_mark in the loops below; labels only say what is going on now
        missed = []
        done = 0
        lyric_rows = []
        self._loading = True
        progress.setLabelText("Подготовка: определяю артиста микса...")
        QApplication.processEvents()
        album_source = self.mix_release_album()
        self._mix_anchor_hint = ""
        self._mix_desc_text = None
        if self.file_paths:
            folder_name = self.file_paths[0].parent.name
            for sep in (" - ", " — ", " – "):
                if sep in folder_name:
                    guess = folder_name.split(sep, 1)[0].strip()
                    if len(guess) >= 2 and not guess.isdigit():
                        self._mix_anchor_hint = guess
                    break
            try:
                mix_artist_file = data_file("mix-artists.txt")
                if mix_artist_file.exists():
                    for mix_line in mix_artist_file.read_text(encoding="utf-8").splitlines():
                        if "=" in mix_line:
                            mix_left, mix_right = mix_line.split("=", 1)
                            mix_key = plain(mix_left.strip())
                            mix_hay = plain(folder_name)
                            try:
                                mix_raw = (self.file_paths[0].parent / ".musictagger-mix").read_text(encoding="utf-8").strip()
                                if mix_raw.startswith("{"):
                                    mix_meta_now = json.loads(mix_raw)
                                    mix_hay = plain(" ".join((
                                        folder_name,
                                        mix_meta_now.get("album") or "",
                                        mix_meta_now.get("source") or "",
                                    )))
                            except Exception:
                                pass
                            if mix_key and mix_key in mix_hay:
                                self._mix_anchor_hint = mix_right.strip()
                                break
            except Exception:
                pass
            if not self._mix_anchor_hint:
                mix_cut = re.split(r"\s+mix\b", folder_name, maxsplit=1, flags=re.IGNORECASE)
                if len(mix_cut) == 2:
                    mix_guess2 = mix_cut[0].strip()
                    if 2 <= len(mix_guess2) <= 60 and not re.search(r"\d{4}", mix_guess2) and not re.search(r"[-\u2013\u2014]", mix_guess2):
                        self._mix_anchor_hint = mix_guess2
            if not self._mix_anchor_hint:
                self._mix_anchor_hint = self.playlist_artist_hint(rows, album_source)
        chapter_firsts = {}
        for row in rows:
            first = (chapter_people(self.chapter_query(row)[0]) or [""])[0]
            if first:
                chapter_firsts.setdefault(plain(first), []).append(first)
        named_count = sum(len(names) for names in chapter_firsts.values())
        if chapter_firsts and (self.mix_paren_artists() or named_count >= max(2, len(rows) * 0.6)):
            # the chapters name their artists ('Xavier Wulf - Dengen', 'Let me flex ( chris travis)'):
            # the anchor is the most frequent of them, never a guess from the mix title
            # ('Xavier Wulf Chill Mix' -> 'Xavier Wulf Chill', 'Chill Smokey mix from the underground')
            top = max(chapter_firsts.values(), key=len)
            self._mix_anchor_hint = max(set(top), key=top.count)
        else:
            self._mix_anchor_hint = self.mix_anchor_validated(rows, album_source)  # mix_anchor_general
        try:
            accepted = {}
            refill = []
            self.queue_mark("Теги", 0, 0)
            progress.setLabelText("Теги: подгружаю ответы Genius...")
            QApplication.processEvents()
            mix_pairs = []
            for row in rows:
                try:
                    pre_artist, pre_title = self.expected_identity(row)
                    pre_artist = pre_artist or getattr(self, "_mix_anchor_hint", "")
                    if pre_title and self.mix_strict_title(pre_title):
                        mix_pairs.append((pre_artist, pre_title))
                except Exception:
                    pass
            self.prefetch_matches(mix_pairs, progress)
            for index, row in enumerate(rows):
                self.queue_mark("Теги", index + 1, len(rows))
                if progress.wasCanceled():
                    break
                if row < 0 or row >= len(self.file_paths):
                    continue
                name = self.file_paths[row].name
                artist, title = self.expected_identity(row)
                progress.setValue(index)
                progress.setLabelText(name)
                QApplication.processEvents()
                if not title:
                    missed.append(f"{name}: нечего искать")
                    continue
                if not artist:
                    artist = getattr(self, "_mix_anchor_hint", "")
                if not self.mix_strict_title(title):
                    refill.append(row)
                    continue
                picked, _errors = self.pick_match(artist, title, allow_upgrade=False)
                if picked:
                    mix_stem = self.file_paths[row].stem
                    mix_low = " " + mix_stem.lower().replace(".", " ") + " "
                    mix_named_guest = (" feat " in mix_low) or (" ft " in mix_low) or (" featuring " in mix_low)
                    if len(chapter_people(artist)) > 1:
                        mix_named_guest = True  # '(xavier wulf and bones)': the chapter itself names both
                    if not mix_named_guest:
                        mix_people1 = credit_people(picked.get("artist") or "")
                        mix_first1 = mix_people1[0] if mix_people1 else ""
                        if len(mix_people1) > 1 or not mix_people1:
                            picked = None
                        elif artist and not credit_has_name(mix_first1, artist):
                            picked = None
                        if picked is not None:
                            _mix_pm, mix_pg = peel_feat(picked.get("artist") or "")
                            if mix_pg:
                                picked = None
                if picked and not self.mix_titles_same(title, picked.get("title") or ""):
                    picked = None
                if picked:
                    picked = self.keep_mix_year(picked, title, getattr(self, "_match_pool", []))
                    accepted[row] = picked
                else:
                    refill.append(row)
                time.sleep(0.05)
            voted = set(accepted)
            extra = []
            for row in self.chapter_rows():
                if row in voted:
                    continue
                current = self.row_values(row)[0]
                if current:
                    extra.append({"artist": current})
            anchor = getattr(self, "_mix_anchor_hint", "") or ""
            if not anchor:
                anchor = self.mix_anchor_name(list(accepted.values()) + extra)
            paren_mode = self.mix_paren_artists()

            def row_anchor(row):
                # 'Title (artist)' mixes name each chapter's own artist: check against that one,
                # not against the most frequent artist of the mix
                named = (chapter_people(self.chapter_query(row)[0]) or [""])[0]
                if named:
                    return named
                return anchor

            def row_credit(row):
                # the artist to write on a track found nowhere: the chapter's own credit in a
                # 'Title (artist)' mix ('Xavier Wulf & Bones'), the mix artist otherwise
                named = self.chapter_query(row)[0]
                if named:
                    if named == named.lower():
                        named = " ".join(word[:1].upper() + word[1:] for word in named.split())
                    return named
                return anchor

            actions = {}
            for row, picked in accepted.items():
                want = row_anchor(row)
                if want and not credit_has_name(picked.get("artist") or "", want):
                    refill.append(row)
                else:
                    actions[row] = ("hit", picked)
            progress.setMaximum(max(len(rows) + len(refill), 1))
            cursor = len(rows)
            for _refill_i, row in enumerate(refill):
                self.queue_mark("Теги", len(rows) + _refill_i + 1, (len(rows) + len(refill)) or 1)
                if progress.wasCanceled():
                    break
                if row < 0 or row >= len(self.file_paths):
                    continue
                name = self.file_paths[row].name
                _artist, title = self.expected_identity(row)
                progress.setValue(cursor)
                cursor += 1
                progress.setLabelText("Микс: " + name)
                QApplication.processEvents()
                hit = None
                want = row_anchor(row)
                if want and title:
                    hit = self.mix_web_match(want, title)
                    if not hit:
                        hit = self.mix_typo_hit(want, title)
                    if not hit:
                        hit = self.mix_aka_hit(want, title)
                    time.sleep(0.04)
                if hit:
                    actions[row] = ("hit", hit)
                else:
                    current = self.row_values(row)[0]
                    if want and current and not artist_overlaps(want, current):
                        actions[row] = ("clear", None)
                    else:
                        actions[row] = ("keep", None)
            for _write_i, (row, (kind, picked)) in enumerate(actions.items()):
                _who = (picked or {}).get('artist')
                if progress.wasCanceled():
                    break
                if row < 0 or row >= len(self.file_paths):
                    continue
                name = self.file_paths[row].name
                self.queue_mark("Запись", _write_i + 1, len(actions) or 1)
                progress.setLabelText("Записываю: " + name)
                QApplication.processEvents()
                if kind == "hit" and not (
                    (picked or {}).get("title") or ""
                ).strip() and not ((picked or {}).get("artist") or "").strip():
                    kind = "keep"  # empty hit (server error): leave the track as it is
                if kind == "keep" and row_credit(row) and not (self.row_values(row)[0] or "").strip() \
                        and (self.row_values(row)[1] or "").strip():
                    # not found anywhere, but it is still a track of this mix: credit the mix artist
                    if self.write_cell(row, 0, row_credit(row)):
                        self.save_row(row, name, missed)
                if kind == "keep":
                    # found nowhere, but the chapter names its artist ('Xavier Wulf - Kickstand (Og)'):
                    # split it into artist and title, unless the tags were already fixed by hand
                    named, chapter_title = self.chapter_query(row)
                    raw_chapter = re.sub(r"^\d{1,3}[\s._-]+", "", self.file_paths[row].stem).strip()
                    now = self.row_values(row)
                    if named and chapter_title and plain(now[1] or "") in ("", plain(raw_chapter)):
                        changed = self.write_cell(row, 1, chapter_title)
                        changed = self.write_cell(row, 0, row_credit(row)) or changed
                        if changed:
                            self.save_row(row, name, missed)
                if kind == "keep" and not (self.row_values(row)[1] or "").strip():
                    # nothing found and the tags were cleared: at least the title from the chapter name
                    # and the mix artist, never an empty track
                    chapter_title = self.chapter_query(row)[1]
                    if chapter_title and self.write_cell(row, 1, chapter_title):
                        if not (self.row_values(row)[0] or "").strip() and row_credit(row):
                            self.write_cell(row, 0, row_credit(row))
                        self.save_row(row, name, missed)
                if kind == "keep":
                    # tags stay as they are, but a track with no lyrics still gets a lyrics search
                    try:
                        has_lyrics = bool((read_lyrics(self.file_paths[row]) or "").strip())
                    except Exception:
                        has_lyrics = False
                    if not has_lyrics:
                        lyric_rows.append(row)
                    continue
                if kind == "clear":
                    named, chapter_title = self.chapter_query(row)
                    # 'Wulf Titan ( xavier wulf)': not found anywhere, but the chapter itself names the artist
                    if named and named == named.lower():
                        named = " ".join(word[:1].upper() + word[1:] for word in named.split())
                    picked = self.filename_tags(named, chapter_title)
                    self.apply_lookup(row, picked, False, quiet=True, replace_all=True, mix_mode=True)
                else:
                    mix_stem = self.file_paths[row].stem
                    mix_low = " " + mix_stem.lower().replace(".", " ") + " "
                    mix_named = (" feat " in mix_low) or (" ft " in mix_low) or (" featuring " in mix_low)
                    mix_title_now = self.expected_identity(row)[1]
                    mix_ok = self.mix_titles_same(mix_title_now, picked.get("title") or "")
                    if not mix_ok and (picked.get("_typo") or picked.get("_aka")):
                        mix_ok = True
                    if mix_ok and not mix_named:
                        mix_people = credit_people(picked.get("artist") or "")
                        mix_first = mix_people[0] if mix_people else ""
                        mix_want = set(folded_words(anchor))
                        mix_got = set()  # mix_all_people
                        for mix_person in credit_people(picked.get("artist") or ""):
                            mix_got |= set(folded_words(mix_person))
                        mix_solo_ok = len(mix_people) <= 1
                        if anchor and not credit_has_name(picked.get("artist") or "", anchor):
                            mix_ok = True
                    if not mix_ok:
                        missed.append(f"{name}: чужой вариант, пропущен")
                        continue
                    mix_years = []
                    for mix_hit in accepted.values():
                        mix_y = str(mix_hit.get("year") or "")[:4]
                        if len(mix_y) == 4 and mix_y.isdigit():
                            mix_years.append(int(mix_y))
                    if mix_years:
                        mix_years.sort()
                        mix_era = mix_years[len(mix_years) // 2]
                        mix_y = str(picked.get("year") or "")[:4]
                        if False and len(mix_y) == 4 and mix_y.isdigit() and abs(int(mix_y) - mix_era) > 2:
                            picked = dict(picked)
                            picked["year"] = ""
                    shaped = self.shape_mix_hit(picked, self.expected_identity(row)[1])
                    problem = self.apply_lookup(row, shaped, True, quiet=True, mix_mode=True)
                if not self.save_row(row, name, missed):
                    continue
                path = self.file_paths[row]
                if kind == "clear":
                    try:
                        if extract_cover(path):
                            clear_cover(path)
                    except Exception:
                        pass
                    try:
                        write_lyrics(path, "")
                    except Exception:
                        pass
                else:
                    lyric_rows.append(row)
                    if picked.get("_aka"):
                        # the other name came from the video description, which can vanish
                        # (takedown): remember it for this mix like a manual fix
                        try:
                            self.remember_mix_title(row, self.chapter_query(row)[1], picked.get("title") or "")
                        except Exception:
                            pass
                    if problem and problem != "нет обложки":
                        missed.append(f"{name}: {problem}")
                    elif problem:
                        missed.append(f"{name}: теги записаны, обложки нет")
                done += 1
            self.queue_mark("Артист", 1, 1)
            progress.setLabelText("Альбомный артист микса...")
            QApplication.processEvents()
            for row in rows:
                if self.restamp_mix_credit(row):
                    self.save_row(row, self.file_paths[row].name, missed)
            if lyric_rows and not progress.wasCanceled():
                self.queue_mark("Текст", 0, 0)
                progress.setLabelText("Текст: подгружаю страницы Genius...")
                QApplication.processEvents()
                self.prefetch_lyrics(lyric_rows, progress)
                for _lyr_i, row in enumerate(lyric_rows):
                    self.queue_mark("Текст", _lyr_i + 1, len(lyric_rows) or 1)
                    if progress.wasCanceled():
                        break
                    if row < 0 or row >= len(self.file_paths):
                        continue
                    name = self.file_paths[row].name
                    progress.setLabelText("Текст: " + name)
                    QApplication.processEvents()
                    try:
                        problem = self.store_lyrics(row)
                    except Exception as exc:
                        missed.append(f"{name}: текст не записался ({exc})")
                        continue
                    if problem:
                        missed.append(f"{name}: {problem}")
                    time.sleep(0.05)
            self.queue_mark("Альбом", 1, 1)
            progress.setLabelText("Альбом микса...")
            QApplication.processEvents()
            import json  # mix_meta_marker
            mix_meta = {}
            try:
                mix_flag = self.file_paths[0].parent / ".musictagger-mix"
                mix_raw = mix_flag.read_text(encoding="utf-8").strip()
                if mix_raw.startswith("{"):
                    mix_meta = json.loads(mix_raw)
            except Exception:
                mix_meta = {}
            album = (mix_meta.get("album") or "").strip() or self.cleaned_mix_album(album_source)
            genre, genre_counts = self.dominant_mix_genre(rows)
            mix_meta_genre = (mix_meta.get("genre") or "").strip()
            if usable_genre(mix_meta_genre):
                genre = mix_meta_genre
            if not genre:
                try:
                    mix_genre_file = data_file("mix-genres.txt")
                    if mix_genre_file.exists():
                        for mix_line in mix_genre_file.read_text(encoding="utf-8").splitlines():
                            if "=" in mix_line:
                                mix_left, mix_right = mix_line.split("=", 1)
                                mix_key = plain(mix_left.strip())
                                if mix_key and mix_key in plain(album) and usable_genre(mix_right.strip()):
                                    genre = mix_right.strip()
                                    break
                except Exception:
                    pass
            for row in rows:
                changed = False
                if self.write_cell(row, 2, album):
                    changed = True
                if genre and self.write_cell(row, 4, genre):
                    changed = True
                if changed:
                    self.save_row(row, self.file_paths[row].name, missed)
            self.apply_mix_cover(rows)  # mix_cover_auto
            self.queue_mark("Год", 0, 0)
            progress.setLabelText("Год микса с YouTube...")
            QApplication.processEvents()
            mix_video_year = self.mix_video_year()
            if mix_video_year:
                # one year for the whole mix: the year the video went up
                for row in rows:
                    if self.write_cell(row, 3, mix_video_year):
                        self.save_row(row, self.file_paths[row].name, missed)
            if not progress.wasCanceled() and not mix_video_year:
                for row in rows:
                    if progress.wasCanceled():
                        break
                    if self.row_values(row)[3]:
                        continue
                    title = self.row_values(row)[1]
                    filename = self.chapter_query(row)[1]
                    stated = labeled_year(title) or labeled_year(filename)
                    if stated:
                        if self.write_cell(row, 3, stated):
                            self.save_row(row, self.file_paths[row].name, missed)
                        continue
                    artist = main_credit(self.row_values(row)[0])
                    if not artist or not title:
                        continue
                    self._year_n = getattr(self, "_year_n", 0) + 1
                    self.queue_mark("Год", self._year_n, len(rows) or 1)
                    progress.setLabelText("Год: " + self.file_paths[row].name)
                    QApplication.processEvents()
                    year = self.mix_song_year(artist, title)
                    mix_ys = []
                    for mix_r in rows:
                        mix_v = str(self.row_values(mix_r)[3] or "")[:4]
                        if len(mix_v) == 4 and mix_v.isdigit():
                            mix_ys.append(int(mix_v))
                    mix_era_now = 0
                    if mix_ys:
                        mix_ys.sort()
                        mix_era_now = mix_ys[len(mix_ys) // 2]
                    if year and mix_era_now:
                        mix_yv = str(year)[:4]
                        if False and mix_yv.isdigit() and abs(int(mix_yv) - mix_era_now) > 2:
                            year = ""
                    if year and self.write_cell(row, 3, year):
                        self.save_row(row, self.file_paths[row].name, missed)
                    time.sleep(0.02)
            progress.setLabelText("Ставлю порядок микса...")
            QApplication.processEvents()
            for row in self.restore_mix_order():
                self.save_row(row, self.file_paths[row].name, missed)
            mix_forced_year = ""
            try:
                mix_year_file = data_file("mix-years.txt")
                if mix_year_file.exists() and rows:
                    mix_album_now = plain(self.row_values(rows[0])[2] or "")
                    for mix_line in mix_year_file.read_text(encoding="utf-8").splitlines():
                        if "=" not in mix_line:
                            continue
                        mix_left, mix_right = mix_line.split("=", 1)
                        mix_key = plain(mix_left.strip())
                        mix_val = mix_right.strip()[:4]
                        if mix_key and mix_key in mix_album_now and mix_val.isdigit():
                            mix_forced_year = mix_val
                            break
            except Exception:
                pass
            if mix_video_year:
                mix_forced_year = ""  # the video year already set every track
            if mix_forced_year:
                mix_base = int(mix_forced_year)
                for mix_r in rows:
                    mix_cur = str(self.row_values(mix_r)[3] or "")[:4]
                    if not mix_cur.isdigit() or abs(int(mix_cur) - mix_base) > 2:
                        if self.write_cell(mix_r, 3, mix_forced_year):
                            self.save_row(mix_r, self.file_paths[mix_r].name, missed)
            mix_fill_years = []
            for mix_r in rows:
                mix_v = str(self.row_values(mix_r)[3] or "")[:4]
                if len(mix_v) == 4 and mix_v.isdigit():
                    mix_fill_years.append(int(mix_v))
            if not mix_forced_year and len(mix_fill_years) >= 2:
                mix_fill_years.sort()
                mix_fill_year = str(mix_fill_years[len(mix_fill_years) // 2])
                for mix_r in rows:
                    if not self.row_values(mix_r)[3]:
                        if self.write_cell(mix_r, 3, mix_fill_year):
                            self.save_row(mix_r, self.file_paths[mix_r].name, missed)
            mix_genre_counts = {}
            mix_genre_labels = {}
            for mix_r in rows:
                mix_g = usable_genre(self.row_values(mix_r)[4])
                mix_gk = plain(mix_g)
                if not mix_gk:
                    continue
                mix_genre_counts[mix_gk] = mix_genre_counts.get(mix_gk, 0) + 1
                mix_genre_labels.setdefault(mix_gk, mix_g)
            mix_fill_genre = ""
            if sum(mix_genre_counts.values()) >= 2 and mix_genre_counts:
                mix_top = max(mix_genre_counts.values())
                mix_winners = [key for key, count in mix_genre_counts.items() if count == mix_top]
                if len(mix_winners) == 1 and mix_top >= 2:
                    mix_fill_genre = mix_genre_labels[mix_winners[0]]
            if mix_fill_genre:
                for mix_r in rows:
                    if not usable_genre(self.row_values(mix_r)[4]):
                        if self.write_cell(mix_r, 4, mix_fill_genre):
                            self.save_row(mix_r, self.file_paths[mix_r].name, missed)
            mix_case_votes = {}
            for mix_r in rows:
                mix_vals = self.row_values(mix_r)
                for mix_idx in (0, 6):
                    for mix_person in credit_people(mix_vals[mix_idx] or ""):
                        mix_key = plain(mix_person)
                        if not mix_key:
                            continue
                        mix_bucket = mix_case_votes.setdefault(mix_key, {})
                        mix_bucket[mix_person] = mix_bucket.get(mix_person, 0) + 1
            mix_case_best = {}
            for mix_key, mix_bucket in mix_case_votes.items():
                mix_case_best[mix_key] = max(mix_bucket.items(), key=lambda kv: kv[1])[0]
            for mix_r in rows:
                mix_vals = self.row_values(mix_r)
                for mix_idx in (0, 6):
                    mix_old = mix_vals[mix_idx] or ""
                    mix_new = mix_old
                    for mix_person in credit_people(mix_old):
                        mix_canon = mix_case_best.get(plain(mix_person))
                        if mix_canon and mix_canon != mix_person:
                            mix_new = re.sub(r"\b" + re.escape(mix_person) + r"\b",
                                             lambda _m, c=mix_canon: c, mix_new, flags=re.IGNORECASE)
                    if mix_new != mix_old:
                        if self.write_cell(mix_r, mix_idx, mix_new):
                            self.save_row(mix_r, self.file_paths[mix_r].name, missed)
            for mix_r in rows:
                # the table fills an empty artist from the album artist when reading, so the row
                # looks unchanged and the file would keep an empty artist: write it for real
                try:
                    mix_vals = self.row_values(mix_r)
                    mix_path = self.file_paths[mix_r]
                    if mix_vals[0] and not file_artist_tag(mix_path):
                        self.write_tags(mix_path, mix_vals)
                        self.mark_row_clean(mix_r)
                except Exception as exc:
                    log_problem("запись артиста (микс)", exc)
            try:
                rescued = self.rescue_mix_pages(rows)
            except Exception:
                rescued = []
            if rescued:
                missed[:] = [line for line in missed if not any(name in line for name in rescued)]
            try:
                _fixed_rows = self.fix_side_and_mp4(rows)
            except Exception:
                _fixed_rows = []
            if _fixed_rows:
                missed[:] = [line for line in missed if isinstance(line, str) and not any(name in line for name in _fixed_rows)]
            if mix_video_year:
                # later fixes may have put a song's own year back: the whole mix keeps the video year
                for mix_r in rows:
                    if self.write_cell(mix_r, 3, mix_video_year):
                        self.save_row(mix_r, self.file_paths[mix_r].name, missed)
            for mix_r in rows:
                if usable_genre(self.row_values(mix_r)[4]) == "Hip-Hop/Rap":
                    continue
                if self.write_cell(mix_r, 4, "Hip-Hop/Rap"):
                    self.save_row(mix_r, self.file_paths[mix_r].name, missed)
            empty = [self.file_paths[row].name for row in rows if not self.row_values(row)[0]]
            if empty:
                missed.append("Без точного совпадения: " + ", ".join(empty[:8]))
        finally:
            self._loading = False
            self.refresh_save_action()
        self._sort_column = self.default_sort_column()
        self._sort_order = Qt.SortOrder.AscendingOrder
        self.apply_sort()
        progress.setValue(progress.maximum())
        covered = {self.file_paths[i].name for i in getattr(self, "_mix_cover_rows", ())}
        missed = [
            mix_m for mix_m in missed
            if "404" not in mix_m and not (
                "обложки нет" in mix_m and mix_m.split(":", 1)[0] in covered
            )
        ]
        if missed:
            QMessageBox.warning(
                self,
                "Готово с пропусками",
                f"Записано файлов: {done}\n\n" + "\n".join(missed[:8]),
            )
        else:
            QMessageBox.information(self, "Готово", f"Теги и обложки записаны. Файлов: {done}")
