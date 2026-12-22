"""MainWindow: finding tags for albums, playlists and single tracks; lyrics."""

import re
import time
from pathlib import Path

from PyQt6.QtCore import QItemSelectionModel, Qt, QTimer
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox, QTableWidgetItem

from taggo_base import (
    app_settings, BLANK_TAGS, data_file, http_bytes, JUNK_GENRES, MP4_SUFFIXES,
    prefetch_parallel, TAG_VALUE_COUNT, THROTTLE_STATE, tidy_artist_credit, user_data_path,
)
from taggo_text import (
    align_credit, base_title, canonical_album, clean_artist_name, clean_title, common_spellings, credit_people,
    extra_title_words, is_real_album, leading_index, loose_name, main_credit, match_score,
    names_match, paren_artist_split, peel_feat, people_for_credit, plain, prefer_album_artist,
    person_key, render_credit, respell_people, shape_credits, single_name, split_filename, split_guests, squeezed,
    strip_translit, titles_match, VA_NAMES, words,
)
from taggo_sources import (
    genius_album_tracks, genius_track_number, itunes_artist_genre, itunes_songs, lookup_genre,
    search_apple_music, search_artist_catalog, search_genius_albums, search_itunes,
    search_musicbrainz, search_soundcloud, usable_genre,
)
from taggo_media import (
    balance_brackets, clear_cover, digit_clock_mix, embed_cover, extract_cover,
    SOURCE_META_FILE, load_source_meta, source_entry, source_title_artist, strip_chapter_clock, strip_video_junk,
)
from taggo_lyrics import (
    genius_direct_lyrics, genius_lyrics, genius_lyrics_gap, read_lyrics, search_genius,
)
from taggo_tags import (
    folder_mode, remember_folder_mode, write_lyrics,
)
from taggo_widgets import (
    DJ_AVAILABLE, LookupDialog, TagModeDialog,
)
import taggo_lyrics


class LookupMixin:
    """Methods of MainWindow (see main.py); only ever mixed into it."""

    def open_lyrics(self):
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Нет файла", "Выбери треки, для которых надо найти текст.")
            return
        progress = self.make_progress("Ищу текст...", "Стоп", 0, len(rows), self)
        progress.setWindowModality(Qt.WindowModality.NonModal)
        progress.setMinimumDuration(0)
        done = 0
        missed = []
        for index, row in enumerate(rows):
            self.queue_mark("Теги", index + 1, len(rows))
            if progress.wasCanceled():
                break
            name = self.file_paths[row].name
            progress.setValue(index)
            progress.setLabelText(name)
            QApplication.processEvents()
            try:
                problem = self.store_lyrics(row)
            except Exception as exc:
                missed.append(f"{name}: {exc}")
                continue
            if problem:
                missed.append(f"{name}: {problem}")
            else:
                done += 1
            time.sleep(0.05)
        progress.setValue(len(rows))
        self.fill_tag_fields()
        if missed:
            QMessageBox.warning(
                self,
                "Текст записан с пропусками",
                f"Записано файлов: {done}\n\n" + "\n".join(missed[:8]),
            )
        elif done:
            QMessageBox.information(self, "Готово", f"Текст записан. Файлов: {done}")
        else:
            QMessageBox.information(self, "Пусто", "Текст не найден.")

    def lyric_tries(self, row, artist, title):
        """(artist, title) pairs store_lyrics asks Genius for, in order; None when no artist is known."""
        mix_anchor = getattr(self, "_mix_anchor_hint", "") or main_credit(artist)
        mix_file_artist, mix_file_title = self.expected_identity(row)
        if not (artist or mix_anchor or mix_file_artist or "").strip():
            return None
        mix_bare = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", title or "")
        mix_bare = re.sub(r"\s+", " ", mix_bare).strip(" -")
        mix_tries = []
        for mix_a, mix_t in (
            (artist, title),
            (mix_anchor, mix_file_title),
            (mix_anchor, title),
            (mix_anchor, mix_bare),
            (mix_file_artist, mix_file_title),
        ):
            if not (mix_a or "").strip() and (artist or mix_anchor):
                continue  # a search without an artist accepts any song with that title
            if mix_t and (mix_a, mix_t) not in mix_tries:
                mix_tries.append((mix_a, mix_t))
        return mix_tries

    def prefetch_lyrics(self, rows, progress=None):
        """Warm the cache for the lyrics pass: same tries, same order, several tracks at once."""
        if getattr(self, "_dj_job", False):
            return
        jobs = []
        for row in rows:
            if row < 0 or row >= len(self.file_paths):
                continue
            try:
                artist, title = self.row_values(row)[:2]
                if not title:
                    file_artist, file_title = split_filename(self.file_paths[row].stem)
                    artist = artist or file_artist
                    title = clean_title(file_title) or file_title
                tries = self.lyric_tries(row, artist, title) if title else None
            except Exception:
                tries = None
            if not tries:
                continue

            def job(tries=tries):
                for try_artist, try_title in tries:
                    if genius_lyrics(try_artist, try_title):
                        break

            jobs.append(job)
        stop = (lambda: progress.wasCanceled()) if progress is not None else None
        prefetch_parallel(jobs, stop)

    def prefetch_matches(self, pairs, progress=None):
        """Warm the cache for pick_match: the Genius and iTunes searches of the first attempt."""
        jobs = []
        seen = set()
        for artist, title in pairs:
            clean = clean_title(title) or title
            if not clean or (artist, clean) in seen:
                continue
            seen.add((artist, clean))
            jobs.append(lambda a=artist, t=clean: search_genius(a, t))
            jobs.append(lambda a=artist, t=clean: search_itunes(a, t))
        stop = (lambda: progress.wasCanceled()) if progress is not None else None
        prefetch_parallel(jobs, stop)

    def store_lyrics(self, row):
        if getattr(self, "_dj_job", False):
            return ""  # DJ mode: no lyrics
        path = self.file_paths[row]
        artist, title = self.row_values(row)[:2]
        if not title:
            file_artist, file_title = split_filename(path.stem)
            artist = artist or file_artist
            title = clean_title(file_title) or file_title
        if not title:
            return "нет названия для текста"
        mix_tries = self.lyric_tries(row, artist, title)
        if mix_tries is None:
            # by title alone any song with that name fits (someone else's 'Scoreboard')
            return "нет артиста, текст не искал"
        taggo_lyrics._LYRICS_NOTE = ""
        text = ""
        lyrics_started = time.time()
        for mix_a, mix_t in mix_tries:
            text = genius_lyrics(mix_a, mix_t)
            if text:
                break
            time.sleep(0.04)
        if plain(text) == "this song is an instrumental":
            text = ""
            taggo_lyrics._LYRICS_NOTE = "instrumental"
        if not text:
            text = genius_lyrics_gap(artist, title)
        if not text and taggo_lyrics._LYRICS_NOTE not in {"instrumental", "unreleased"}:
            text = genius_direct_lyrics(artist, title)
        if not text:
            note = taggo_lyrics._LYRICS_NOTE
            if note not in {"instrumental", "unreleased", "empty"}:
                # Genius search does not find some songs ('14 14 14' by Cochise) and their page answers 404
                # while nobody has typed the lyrics in: the album's tracklist still knows the song
                note = self.album_lyrics_state(row, artist, title) or note
            if note == "instrumental":
                return "инструментал, текста нет"
            if note == "unreleased":
                return "песня ещё не вышла, текста на Genius нет"
            if note in {"empty", "incomplete"}:
                return "песня на Genius есть, но текст к ней ещё никто не добавил"
            if THROTTLE_STATE["at"] >= lyrics_started:
                return "Genius ограничил запросы, текст не проверен: запусти поиск позже"
            return "текст не нашёлся: этой песни нет на Genius"
        write_lyrics(path, text)
        try:  # lyrics_ui_refresh
            self.fill_tag_fields()
        except Exception:
            pass
        return ""

    def album_lyrics_state(self, row, artist, title):
        """What the album's tracklist on Genius says about this song's lyrics: 'incomplete', 'instrumental',
        'unreleased', 'complete' or ''. The tracklist is usually in the cache from the tag search."""
        album = canonical_album(self.row_values(row)[2] if len(self.row_values(row)) > 2 else "")
        who = (self.row_values(row)[6] if len(self.row_values(row)) > 6 else "") or main_credit(artist) or artist
        if not album or not title:
            return ""
        try:
            found = search_genius_albums(f"{album} {who}".strip())
        except Exception:
            return ""
        want = set(words(who, drop_years=True))
        for item in found[:3]:
            if not names_match(item.get("name") or "", album):
                continue
            if want and not (want & set(words(item.get("artist") or "", drop_years=True))):
                continue
            try:
                tracks = genius_album_tracks(item["api_path"])
            except Exception:
                continue
            for track in tracks:
                if titles_match(title, track.get("title") or ""):
                    state = track.get("lyrics_state") or ""
                    return "" if state == "complete" else state
        return ""

    def search_attempts(self, row):
        if leading_index(self.file_paths[row].stem) and self.is_chapter_mix():
            _artist, title = self.chapter_query(row)
            clean = clean_title(title) or title
            return [("", clean)] if clean else []
        artist, title = self.row_values(row)[:2]
        if not artist and not title:
            artist, title = split_filename(self.file_paths[row].stem)
        title = title or ""
        clean = clean_title(title) or title
        attempts = []
        if artist or clean:
            attempts.append((artist, clean))
        if artist and clean:
            attempts.append(("", clean))
        if title and (artist, title) not in attempts and ("", title) not in attempts:
            attempts.append(("", title))
        return attempts

    def collect_results(self, attempts, every_source=False):
        results = []
        errors = []
        seen = set()
        for attempt_artist, attempt_title in attempts:
            for search in (search_genius, search_apple_music, search_itunes, search_musicbrainz):
                batch = []
                try:
                    for item in search(attempt_artist, attempt_title):
                        key = (
                            item["source"],
                            item["artist"].casefold(),
                            item["title"].casefold(),
                            item["album"].casefold(),
                        )
                        if key in seen:
                            continue
                        seen.add(key)
                        batch.append(item)
                except Exception as exc:
                    errors.append(str(exc))
                useful = [
                    item for item in batch
                    if not attempt_title or titles_match(attempt_title, item.get("title"))
                ]
                if useful:
                    results.extend(useful)
                    if not every_source:
                        break
                    continue
                if not attempt_title and batch:
                    results.extend(batch)
                    if not every_source:
                        break
            if results and not every_source:
                break
        return results, errors


    def mix_digit_clock(self):
        """Do this mix's chapter names end with a colonless time ('Song 0312')? Decided for the whole mix."""
        if not self.file_paths:
            return False
        folder = str(self.file_paths[0].parent)
        cached = self.__dict__.get("_digit_clock_mode")
        if cached and cached[0] == folder:
            return cached[1]
        names = [re.sub(r"^\d{1,3}[\s._-]+", "", path.stem) for path in self.file_paths if leading_index(path.stem)]
        result = digit_clock_mix(names)
        self._digit_clock_mode = (folder, result)
        return result

    def chapter_query(self, row):  # mix_split_dash
        raw = strip_video_junk(balance_brackets(re.sub(r"^\d{1,3}[\s._-]+", "", self.file_paths[row].stem).strip()))
        digits = self.mix_digit_clock()  # 'zero to 220' keeps its 220 unless every chapter ends with a time

        if " - " in raw:
            mix_a, mix_t = raw.split(" - ", 1)
            return mix_a.strip(), strip_chapter_clock(mix_t.strip(), digits)
        lopsided = re.match(r"^(\S.*?\S)\s+[-\u2013\u2014](?=\S)(.+)$|^(\S.*?\S)[-\u2013\u2014]\s+(.+)$", raw)
        if lopsided:
            # 'Xavier Wulf -Speak up bitch': a dash with a space on one side only
            left = lopsided.group(1) or lopsided.group(3)
            right = lopsided.group(2) or lopsided.group(4)
            if left and right and not re.search(r"\d$", left):
                return left.strip(), strip_chapter_clock(right.strip(), digits)
        if self.mix_paren_artists():
            split = paren_artist_split(strip_chapter_clock(raw, digits))
            if split:
                return split
        return "", strip_chapter_clock(raw, digits)

    def mix_paren_artists(self):
        """True when this mix names its chapters 'Title (artist)': 'Let me flex ( chris travis)'.
        Decided for the whole mix (most chapters look like that), so one '(v2)' or '(Remix)' in an
        ordinary mix never turns into an artist."""
        if not self.file_paths:
            return False
        folder = str(self.file_paths[0].parent)
        cached = self.__dict__.get("_paren_mode")
        if cached and cached[0] == folder:
            return cached[1]
        names = self.mix_chapters_cached() or [
            re.sub(r"^\d{1,3}[\s._-]+", "", path.stem) for path in self.file_paths if leading_index(path.stem)
        ]
        names = [name for name in names if " - " not in name]
        hits = sum(1 for name in names if paren_artist_split(name))
        result = len(names) >= 3 and hits >= len(names) * 0.6
        self._paren_mode = (folder, result)
        return result

    def mix_fix_path(self):
        return user_data_path("mix-fixes.json")

    def mix_fix_scope(self):
        import json
        folder = self.file_paths[0].parent
        url = ""
        album = ""
        try:
            raw = (folder / ".musictagger-mix").read_text(encoding="utf-8").strip()
            if raw.startswith("{"):
                meta = json.loads(raw)
                url = (meta.get("url") or "").strip()
                album = (meta.get("album") or "").strip()
        except Exception:
            pass
        if url:
            return "url:" + url
        if album:
            return "album:" + plain(album)
        return "folder:" + plain(folder.name)

    def load_mix_fixes(self):
        import json
        path = self.mix_fix_path()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def save_mix_fixes(self, data):
        import json
        self.mix_fix_path().write_text(
            json.dumps(data, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )

    def learned_mix_alias(self, keys):
        bucket = self.load_mix_fixes().get(self.mix_fix_scope()) or {}
        if not isinstance(bucket, dict):
            return ""
        for key in keys:
            found = str(bucket.get(key) or "").strip()
            if found:
                return found
        return ""

    def remember_mix_title(self, row, old_title, new_title):
        new_title = (new_title or "").strip()
        if not new_title or plain(new_title) == plain(old_title or ""):
            return False
        file_title = ""
        try:
            if leading_index(self.file_paths[row].stem):
                file_title = self.chapter_query(row)[1]
            else:
                _file_artist, file_title = split_filename(self.file_paths[row].stem)
        except Exception:
            file_title = ""
        keys = []
        for source in (file_title, old_title):
            bare = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", source or "")
            for key in (plain(source), plain(bare)):
                if key and key not in keys:
                    keys.append(key)
        if not keys:
            return False
        data = self.load_mix_fixes()
        scope = self.mix_fix_scope()
        bucket = data.get(scope) or {}
        if not isinstance(bucket, dict):
            bucket = {}
        changed = False
        if plain(new_title) == plain(file_title):
            for key in keys:
                if key in bucket:
                    bucket.pop(key, None)
                    changed = True
        else:
            for key in keys:
                if key != plain(new_title) and bucket.get(key) != new_title:
                    bucket[key] = new_title
                    changed = True
        if not changed:
            return False
        if bucket:
            data[scope] = bucket
        else:
            data.pop(scope, None)
        self.save_mix_fixes(data)
        return True

    def mix_scoped_alias(self, title):
        import json
        wanted = plain(title)
        bare = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", " ", title or "")
        bare = plain(bare)
        keys = {key for key in (wanted, bare) if key}
        if not keys:
            return ""
        learned = self.learned_mix_alias(keys)
        if learned:
            return learned
        hay_parts = []
        try:
            folder = self.file_paths[0].parent
            hay_parts.append(folder.name)
            raw = (folder / ".musictagger-mix").read_text(encoding="utf-8").strip()
            if raw.startswith("{"):
                meta = json.loads(raw)
                hay_parts.append(meta.get("album") or "")
                hay_parts.append(meta.get("source") or "")
        except Exception:
            pass
        hay = plain(" ".join(hay_parts))
        if not hay:
            return ""
        try:
            alias_file = data_file("mix-aliases.txt")
            if not alias_file.exists():
                return ""
            for line in alias_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:  # mix_alias_compat
                    continue
                if "|" in line:
                    scope, rest = line.split("|", 1)
                else:
                    scope, rest = "", line
                left, right = rest.split("=", 1)
                scope_key = plain(scope.strip())
                if scope_key and scope_key not in hay:
                    continue
                if plain(left.strip()) in keys:
                    return right.strip()
        except Exception:
            return ""
        return ""

    def expected_identity(self, row):  # mix_id_alias
        stem = self.file_paths[row].stem
        if leading_index(stem) and self.is_chapter_mix():
            mix_id = self.chapter_query(row)
        else:
            # '01 Restinpussy (feat. ...)' in an album (an iTunes folder): the number is only the place,
            # the artist and title are in the tags, not a mix chapter
            if leading_index(stem):
                stem = re.sub(r"^\d{1,3}[\s._-]+", "", stem).strip() or stem
            file_artist, file_title = split_filename(stem)
            if file_artist and file_title:
                mix_id = (file_artist, clean_title(file_title) or file_title)
            else:
                artist, title = self.row_values(row)[:2]
                if not title:
                    artist, title = self.untagged_identity(row, artist)
                mix_id = (artist, clean_title(title) or title)
        mix_a, mix_t = mix_id
        raw_full = re.sub(r"^\d{1,3}[\s._-]+", "", self.file_paths[row].stem).strip()  # mix_alias_full
        full_alias = self.mix_scoped_alias(raw_full) if raw_full else ""
        if full_alias:
            return "", full_alias
        aliased = self.mix_scoped_alias(mix_t)
        if aliased:
            mix_t = aliased
        return mix_a, mix_t

    def source_meta_for(self, folder):
        """The folder's .musictagger-source.json, read once per change of the file (expected_identity runs often)."""
        path = Path(folder) / SOURCE_META_FILE
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return {}
        cache = getattr(self, "_source_meta_cache", None)
        if not cache or cache[0] != str(path) or cache[1] != stamp:
            cache = (str(path), stamp, load_source_meta(folder))
            self._source_meta_cache = cache
        return cache[2]

    def untagged_identity(self, row, artist=""):
        """A file without a title tag (tags cleared, or never written): first the track and artist the site gave
        at download time, then the file name itself as the title with the folder's artist. Without any artist
        the bare name stays unsearched: 'track01' alone would pull in some stranger's song."""
        path = self.file_paths[row]
        meta = self.source_meta_for(path.parent)
        entry = source_entry(meta, path)
        if entry.get("track"):
            title, source_artist = source_title_artist(entry)
            return artist or source_artist, title
        guess = artist or self.folder_artist(path.parent, meta)
        if not guess:
            return artist, ""
        title, guests = peel_feat(re.sub(r"^\d{1,3}[\s._-]+", "", path.stem).strip())
        feats = [name for name in split_guests(guests) if plain(name) != plain(guess)]
        return guess + (" feat. " + ", ".join(feats) if feats else ""), title

    def folder_artist(self, folder, meta=None):
        """The artist most of the folder shares: from the download's source info, else 'Artist - Album' as the
        folder name, else the artist tag most files carry. Reads no expected_identity (that would loop)."""
        counts = {}
        for entry in (meta if meta is not None else self.source_meta_for(folder)).values():
            people = (entry.get("artists") or []) if isinstance(entry, dict) else []
            if people and str(people[0]).strip():
                counts[str(people[0]).strip()] = counts.get(str(people[0]).strip(), 0) + 1
        if counts:
            return max(counts, key=counts.get)
        name = Path(folder).name.strip()
        if " - " in name:
            left = name.split(" - ", 1)[0].strip()
            if left and plain(left) not in {"album", "playlist", "альбом", "плейлист", "mix", "микс", "dj"}:
                return left
        for row in range(len(self.file_paths)):
            first = credit_people(self.row_values(row)[0]) if self.row_values(row)[0] else []
            if first:
                counts[first[0]] = counts.get(first[0], 0) + 1
        if counts:
            top, count = max(counts.items(), key=lambda item: item[1])
            if count >= 2:
                return top
        return ""

    def pick_match(self, artist, title, allow_upgrade=True):
        clean = clean_title(title) or title
        bare = base_title(clean)
        attempts = []
        if artist or clean:
            attempts.append((artist, clean))
        if artist and bare and plain(bare) != plain(clean):
            # "Flex (feat. Leven Kali)" finds only translations; plain "Flex" finds the song
            attempts.append((artist, bare))
        if artist and clean:
            attempts.append(("", clean))
        best = None
        best_score = 0
        errors = []
        pool = []
        for attempt in attempts:
            found, found_errors = self.collect_results([attempt], every_source=True)
            errors.extend(found_errors)
            pool.extend(found)
            for item in found:
                score = self.result_rank(artist, clean, item)
                if score > best_score:
                    best = item
                    best_score = score
            if best_score and not extra_title_words(clean, best.get("title")):
                break
        if best is not None and extra_title_words(clean, best.get("title")):
            # "Flex" -> "Flex Up" is another song, not a spelling of this one
            best = None
            best_score = 0
        if best and allow_upgrade:
            best = self.upgrade_to_album(artist, clean, best, pool)
        self._match_pool = list(pool)
        return best, errors

    def dominant_artist(self, rows):
        counts = {}
        for row in rows:
            artist, _title = self.expected_identity(row)
            token = " ".join(words(artist, drop_years=True)[:2])
            if token:
                counts[token] = counts.get(token, 0) + 1
        if not counts:
            return ""
        return max(counts, key=counts.get)

    def catalog_match(self, artist, title, catalog):
        best = None
        best_score = 0
        for item in catalog:
            score = self.result_rank(artist, title, item)
            if score > best_score:
                best = item
                best_score = score
        if not best:
            return None
        return self.upgrade_to_album(artist, title, best, catalog, search_more=False)

    def album_title_match(self, title, catalog):
        want = plain(base_title(title))
        if not want:
            return None
        for item in catalog:
            if plain(base_title(item.get("title") or "")) == want:
                return item
        return None

    def album_tracks_for(self, rows, found_albums):
        if not found_albums:
            return []
        counts = {}
        for album, artist in found_albums:
            key = (album, artist)
            counts[key] = counts.get(key, 0) + 1
        (album, artist), _count = max(counts.items(), key=lambda item: item[1])
        query = " ".join(part for part in (album, artist or self.dominant_artist(rows)) if part)
        try:
            albums = search_genius_albums(query)
        except Exception:
            return []
        for found in albums:
            if not names_match(found["name"], album):
                continue
            if artist and not (set(words(artist, drop_years=True)) & set(words(found["artist"], drop_years=True))):
                continue
            try:
                return genius_album_tracks(found["api_path"])
            except Exception:
                return []
        return []

    @staticmethod
    def album_titles_agree(mine, theirs):
        """Loose check that a file's title and an album track are the same song:
        'NETHERRACK! - I Just Wont Break (Prod. Neid)' and 'NETHERRACK! (I Just Won't Break)'."""
        left = clean_title(mine or "") or (mine or "")
        right = clean_title(theirs or "") or (theirs or "")
        if titles_match(left, right) or titles_match(right, left):
            return True
        a = set(words(left, drop_years=True))
        b = set(words(right, drop_years=True))
        if not a or not b:
            return False
        return len(a & b) / min(len(a), len(b)) >= 0.5

    def album_plan_for(self, rows, progress=None):
        """Album first: when the folder is a numbered album or playlist and Genius has that album,
        every track takes its tags from the album's tracklist by number. Much fewer requests than
        a search per track, and odd uploads ('LICK! (clip)', '01 XXX') still land in the right place.
        Returns ({row: album track}, tracklist) or ({}, [])."""
        if len(rows) < 3 or not self.file_paths:
            return {}, []
        folder = self.file_paths[rows[0]].parent
        meta = load_source_meta(folder)
        numbers, totals = {}, {}
        for row in rows:
            entry = source_entry(meta, self.file_paths[row])
            number = entry.get("number") or 0
            total = entry.get("total") or 0
            if not number:
                values = self.row_values(row)
                digits = re.match(r"\s*(\d+)", values[5] if len(values) > 5 else "")
                number = int(digits.group(1)) if digits else 0
                total_digits = re.match(r"\s*(\d+)", values[7] if len(values) > 7 else "")
                total = int(total_digits.group(1)) if total_digits else 0
            try:
                number, total = int(number), int(total or 0)
            except (TypeError, ValueError):
                continue
            if number > 0:
                numbers[row] = number
                if total:
                    totals[total] = totals.get(total, 0) + 1
        # only an album-shaped folder: most files numbered, numbers do not repeat
        if len(numbers) < max(3, len(rows) * 0.6) or len(set(numbers.values())) != len(numbers):
            return {}, []
        expected_total = max(totals, key=totals.get) if totals else max(numbers.values())

        albums = {}
        for row in rows:
            album = canonical_album(self.row_values(row)[2] if len(self.row_values(row)) > 2 else "").strip()
            if album:
                albums[album] = albums.get(album, 0) + 1
        names = []
        if albums:
            top, count = max(albums.items(), key=lambda item: item[1])
            if count >= len(rows) / 2:
                names.append(top)
        folder_name = folder.name.strip()
        folder_artist = ""
        if " - " in folder_name:
            folder_artist, folder_title = [part.strip() for part in folder_name.split(" - ", 1)]
            names.append(folder_title)
        names.append(folder_name)
        # 'Плакшери (совместно с PHARAOH)' is 'Плакшери (Pluxury)' on Genius: the folder name without brackets too
        for name in list(names):
            bare = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", name).strip(" -")
            if bare and bare != name and bare not in names:
                names.append(bare)
        artist = self.dominant_artist(rows) or folder_artist
        want_people = set(words(artist, drop_years=True)) | set(words(folder_artist, drop_years=True))
        queries, seen = [], set()
        for name in names:
            for query in (f"{name} {artist}".strip(), name):
                key = loose_name(query)
                if name and key and key not in seen:
                    seen.add(key)
                    queries.append((name, query))

        if progress is not None:
            progress.setLabelText("Ищу альбом целиком...")
            QApplication.processEvents()
        tried = set()
        for name, query in queries[:4]:
            try:
                found_albums = search_genius_albums(query)
            except Exception:
                continue
            for found in found_albums:
                if found["api_path"] in tried or not names_match(found["name"], name):
                    continue
                # someone else's album with a similar name ('Members Only, Vol. 13', 'R4TTOBOYS: MEMBERS ONLY VOL. 1')
                if want_people and not (want_people & set(words(found["artist"], drop_years=True))):
                    continue
                tried.add(found["api_path"])
                try:
                    tracks = genius_album_tracks(found["api_path"])
                except Exception:
                    continue
                by_number = {}
                for track in tracks:
                    try:
                        by_number[int(track.get("track") or 0)] = track
                    except ValueError:
                        pass
                if not by_number:
                    continue
                if abs(len(tracks) - expected_total) <= 1:
                    # the same release: trust the numbers when most titles agree
                    agree = sum(
                        1 for row, number in numbers.items()
                        if number in by_number
                        and self.album_titles_agree(self.expected_identity(row)[1], by_number[number].get("title"))
                    )
                    if agree >= max(3, len(numbers) * 0.6):
                        plan = {row: by_number[number] for row, number in numbers.items() if number in by_number}
                    else:
                        # the same release but one track off ('Intro' is on Genius, not on SoundCloud): every
                        # number after it is shifted, so match by title and keep the numbering of what was downloaded
                        plan = {}
                        taken = set()
                        for row in rows:
                            title = self.expected_identity(row)[1]
                            for track in tracks:
                                if id(track) not in taken and self.album_titles_agree(title, track.get("title")):
                                    plan[row] = track
                                    taken.add(id(track))
                                    break
                        if len(plan) < max(3, len(rows) * 0.8):
                            continue
                        ours = {}
                        for row, track in plan.items():
                            track = dict(track)
                            if row in numbers:
                                track["track"] = str(numbers[row])
                                track["total"] = str(expected_total)
                            ours[row] = track
                        plan = ours
                        tracks = list(plan.values())
                else:
                    # different lengths, so match by title:
                    # - our release is shorter (YouTube Music has 4 of the 7): numbers from the full album,
                    #   like a search per track gives them
                    # - our release is longer (a deluxe, Genius only has the standard): the matched tracks keep
                    #   our own numbering, the bonus tracks are left to the search per track
                    plan = {}
                    taken = set()
                    for row in rows:
                        title = self.expected_identity(row)[1]
                        for track in tracks:
                            if id(track) not in taken and self.album_titles_agree(title, track.get("title")):
                                plan[row] = track
                                taken.add(id(track))
                                break
                    if len(tracks) > expected_total:
                        if len(plan) < max(2, len(rows) * 0.8):
                            continue
                    else:
                        if len(plan) < max(3, len(tracks) * 0.8):
                            continue
                        ours = {}
                        for row, track in plan.items():
                            track = dict(track)
                            if row in numbers:
                                track["track"] = str(numbers[row])
                                track["total"] = str(expected_total)
                            ours[row] = track
                        plan = ours
                        tracks = list(plan.values())
                used = {id(track) for track in plan.values()}
                for row in rows:
                    if row in plan:
                        continue
                    title = self.expected_identity(row)[1]
                    for track in tracks:
                        if id(track) not in used and self.album_titles_agree(title, track.get("title")):
                            plan[row] = track
                            used.add(id(track))
                            break
                # one genre for the whole album, never a SoundCloud uploader's own tag ('xxx', 'V2')
                who = tracks[0].get("album_artist") or artist
                genre = ""
                try:
                    genre = usable_genre(lookup_genre(who, "", tracks[0].get("album") or "", allow_soundcloud=False))
                except Exception:
                    genre = ""
                titles = [track.get("title") or "" for track in tracks]
                album_name = tracks[0].get("album") or ""
                if not genre:
                    genre = itunes_artist_genre(who, titles, album_name)
                if not genre:
                    # a joint album ('PHARAOH & Boulevard Depo'): iTunes knows each of them, not the pair
                    for person in credit_people(who):
                        genre = itunes_artist_genre(person, titles, album_name)
                        if genre:
                            break
                if genre:
                    for track in tracks:
                        track["genre"] = genre
                return plan, tracks
        return {}, []

    def filename_tags(self, artist, title):
        return {
            "source": "Файл",
            "artist": clean_artist_name(artist) or artist,
            "title": title,
            "album": "",
            "year": "",
            "genre": "",
            "cover": "",
            "track": "",
        }

    def square_cover(self, picked, image):
        """Cover Art Archive keeps a scan the way it was uploaded ('SOULJA LUV RARI WORLD' is 500x390 there,
        800x800 on Genius), so the cover sat squashed in the square frame. Not square: the same song's
        square art from Genius or iTunes when there is one, else the image as it is."""
        def size(data):
            picture = QImage.fromData(data or b"")
            return (picture.width(), picture.height()) if not picture.isNull() else (0, 0)

        width, height = size(image)
        if not width or not height or abs(width - height) <= max(width, height) * 0.03:
            return image
        artist, title = picked.get("artist") or "", picked.get("title") or ""
        if not title:
            return image
        cache = self.__dict__.setdefault("_square_covers", {})
        key = (picked.get("cover") or "", plain(artist), plain(title))
        if key in cache:
            return cache[key] or image
        cache[key] = None
        for search in (search_genius, search_itunes):
            try:
                found = search(artist, title) or []
            except Exception:
                continue
            for item in found[:5]:
                url = item.get("cover") or ""
                if not url or url == picked.get("cover"):
                    continue
                # the same song: by artist, or by title on the same album (Genius files it under 'Sickboyrari')
                same_album = picked.get("album") and names_match(item.get("album") or "", picked.get("album") or "")
                if not (match_score(artist, title, item) or (same_album and titles_match(title, item.get("title") or ""))):
                    continue
                try:
                    data = http_bytes(url)
                except Exception:
                    continue
                w, h = size(data)
                if w and h and abs(w - h) <= max(w, h) * 0.03 and min(w, h) >= 300:
                    cache[key] = data
                    return data
        return image

    def share_album_genre(self, rows, missed):
        """One genre for one album. The genre is looked up per track, and iTunes knows some titles of an album
        and not others ('Ситком' yes, 'BruhBruh' no), so half an album came out without a genre. Tracks of the
        same album and album artist that are still empty take the genre most of their album has."""
        def album_key(values):
            album = loose_name(canonical_album(values[2] if len(values) > 2 else ""))
            owner = loose_name(values[6] if len(values) > 6 and values[6] else (values[0] if values else ""))
            return (album, owner) if album and owner else None
        counts = {}
        for row in range(len(self.file_paths)):
            values = self.row_values(row)
            key = album_key(values)
            genre = usable_genre(values[4]) if key and len(values) > 4 else ""
            if genre:
                counts.setdefault(key, {})
                counts[key][genre] = counts[key].get(genre, 0) + 1
        for row in rows:
            if row < 0 or row >= len(self.file_paths):
                continue
            values = self.row_values(row)
            key = album_key(values)
            if not key or key not in counts or (len(values) > 4 and values[4].strip()):
                continue
            genre = max(counts[key], key=counts[key].get)
            cell = self.table.item(row, 5)
            if cell is None:
                self.table.setItem(row, 5, QTableWidgetItem(genre))
            else:
                cell.setText(genre)
            self.save_row(row, self.file_paths[row].name, missed)

    def save_row(self, row, name, missed):
        if not isinstance(row, int) or row < 0 or row >= len(self.file_paths) or row >= len(self.original):
            return False
        if getattr(self, "_queue_running", False):
            _job = self.__dict__.get("_queue_job")
            _job_path = _job.get("path") if isinstance(_job, dict) else ""
            if _job_path:
                try:
                    if str(self.file_paths[row].parent.resolve()) != str(Path(_job_path).resolve()):
                        return False
                except Exception:
                    return False
        if self.row_values(row) == self.original[row]:
            # embedding a cover writes an m4a's tags on the way and marks the row clean, and a track that was
            # tagged right already does not change at all: ARTISTS and the compilation flag are still to be set
            self.write_row_credits(self.file_paths[row], self.row_values(row))
            return True
        try:
            self.write_tags(self.file_paths[row], self.row_values(row))
            self.mark_row_clean(row)
            return True
        except Exception as exc:
            missed.append(f"{name}: {exc}")
            return False

    def guess_tag_mode(self):
        """The tile "Найти теги" opens on: how the folder was downloaded, a cut mix, else the last choice."""
        if self.file_paths:
            marked = folder_mode(self.file_paths[0].parent)
            if marked:
                return marked
            if self.is_chapter_mix():
                return "mix"
        last = str(app_settings().value("tag_mode", "") or "")
        if last == "dj" and not DJ_AVAILABLE:
            last = ""
        return last if last in ("album", "playlist", "dj") else "album"

    def lookup_tags(self):
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Нет файла", "Выбери треки, для которых надо найти теги.")
            return
        dialog = TagModeDialog(self, self.guess_tag_mode(), len(rows))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        mode = dialog.mode
        if mode == "lyrics":
            self.open_lyrics()
            return
        if mode == "clear":
            self.clear_tags(ask=False)  # the warning was in the tag window itself
            return
        app_settings().setValue("tag_mode", mode)
        if mode in ("album", "playlist", "mix"):
            remember_folder_mode(self.file_paths[0].parent, mode)  # next time this folder opens on the same tile
        if len(rows) == 1 and mode in ("album", "playlist") and not self.is_chapter_mix():
            self.lookup_one(rows[0])  # one track: the usual list of found variants to pick from
            return
        self.lookup_in_queue(rows, mode)

    def lookup_in_queue(self, rows, mode=""):
        # tag search runs as a job on the «Главная» tab, with its live status, instead of a popup
        if not self.file_paths:
            return
        folder = str(self.file_paths[0].parent.resolve())
        running = self.__dict__.get("_queue_job")
        self.tabs.setCurrentWidget(self.queue_page)
        if isinstance(running, dict) and running.get("path") == folder:
            return
        names = None
        if len(rows) < len(self.file_paths) and not self.is_chapter_mix():
            names = [self.file_paths[r].name for r in rows if 0 <= r < len(self.file_paths)]
        job = None
        for item in self._queue:
            if item.get("path") == folder and not item.get("pending") and item is not running:
                job = item
                break
        if job is None:
            job = {"path": folder, "name": Path(folder).name}
            self._queue.append(job)
        for key in ("detail", "percent", "_took", "_wait_from", "dj", "tag_after", "dj_keep_tags", "dj_only",
                    "_dj_skip_lookup", "_dj_known", "_dj_note", "tag_mode"):
            job.pop(key, None)
        job["status"] = "ждёт"
        job["rows"] = names
        if mode in ("album", "playlist", "mix"):
            job["tag_mode"] = mode
        elif mode == "dj":
            # DJ mode on files already here: key and BPM are added (and a missing genre), the other tags stay;
            # only tracks with no title or no artist get a lookup first
            chosen = [r for r in rows if 0 <= r < len(self.file_paths)]
            job["dj"] = True
            job["tag_after"] = True
            job["dj_keep_tags"] = True
            job["dj_only"] = [self.file_paths[r].name for r in chosen]
            bare = [self.file_paths[r].name for r in chosen if not all((self.row_values(r)[i] or "").strip() for i in (0, 1))]
            job["rows"] = bare
            if not bare:
                job["_dj_skip_lookup"] = True
        self.refresh_queue()
        if not self._queue_running and not getattr(self, "_lookup_busy", False):
            QTimer.singleShot(0, self.start_queue)

    def title_is_confident(self, title, item):
        want = plain(base_title(title))
        got = plain(base_title(item.get("title") or ""))
        if not want or want != got:
            return False
        _main, guests = peel_feat(title or "")
        guest_words = set()
        for guest in split_guests(guests):
            guest_words |= set(words(guest, drop_years=True))
        if guest_words:
            got_words = set(words(item.get("artist") or "", drop_years=True))
            got_words |= set(words(item.get("album_artist") or "", drop_years=True))
            if not (guest_words & got_words):
                return False
        tokens = [word for word in want.split() if word]
        if not guest_words and len(tokens) < 3:
            return False
        return True

    def result_rank(self, artist, title, item):
        score = match_score(artist, title, item) * 10
        if not score:
            return 0
        if not (artist or "").strip() and not self.title_is_confident(title, item):
            return 0
        exact = plain(base_title(title)) == plain(base_title(item.get("title") or ""))
        if exact:
            score += 12
        elif plain(title) == plain(item.get("title")):
            score += 6
        album = canonical_album(item.get("album") or "")
        if album and not re.search(r"\b(single|ep)\b", album, re.IGNORECASE):
            score += 3
        elif album:
            score += 1
        if str(item.get("track") or "").strip():
            score += 4
        if is_real_album(item) and exact:
            score += 20
        elif is_real_album(item):
            score += 4
        if item.get("year"):
            score += 1
        if item.get("cover"):
            score += 1
        return score

    def artists_share(self, left, right):
        a = set(words(left or "", drop_years=True))
        b = set(words(right or "", drop_years=True))
        if not a or not b:
            return True
        return bool(a & b)

    def attach_album_total(self, item, pool):
        if not item:
            return item
        item = dict(item)
        total = str(item.get("total") or "").strip()
        album_key = loose_name(item.get("album") or "")
        for other in pool:
            if album_key and loose_name(other.get("album") or "") != album_key:
                continue
            if not titles_match(item.get("title") or "", other.get("title") or ""):
                continue
            other_total = str(other.get("total") or "").strip()
            if not (total.isdigit() and int(total) > 1) and other_total.isdigit() and int(other_total) > 1:
                item["total"] = other_total
                item["release"] = "album"
                total = other_total
            if not str(item.get("track") or "").strip() and str(other.get("track") or "").strip():
                item["track"] = str(other.get("track")).strip()
            chosen = prefer_album_artist(item.get("album_artist") or "", other.get("album_artist") or "")
            if chosen:
                item["album_artist"] = chosen
        if (
            total.isdigit()
            and int(total) > 1
            and str(item.get("track") or "").strip()
            and single_name(item.get("album_artist") or "")
        ):
            return item
        path = item.get("album_path") or ""
        if not path and item.get("album"):
            query = " ".join(part for part in (item.get("album"), item.get("album_artist") or item.get("artist")) if part)
            try:
                albums = search_genius_albums(query)
            except Exception:
                albums = []
            for found in albums:
                if names_match(found.get("name") or "", item.get("album") or ""):
                    path = found.get("api_path") or ""
                    if path:
                        break
        if not path:
            return item
        try:
            tracks = genius_album_tracks(path)
        except Exception:
            return item
        if len(tracks) <= 1:
            return item
        item = dict(item)
        item["total"] = str(len(tracks))
        item["release"] = "album"
        item["album_path"] = path
        primary = ""
        for track in tracks:
            if track.get("album_artist"):
                primary = track.get("album_artist") or ""
                break
        chosen = prefer_album_artist(item.get("album_artist") or "", primary)
        if chosen:
            item["album_artist"] = chosen
        if not str(item.get("track") or "").strip():
            for track in tracks:
                if titles_match(item.get("title") or "", track.get("title") or ""):
                    item["track"] = track.get("track") or ""
                    break
        return item

    def find_album_release(self, artist, title):
        title = clean_title(title) or title or ""
        artist = artist or ""
        if not title:
            return None
        best = None
        best_score = 0
        try:
            songs = itunes_songs({"term": f"{artist} {title}".strip(), "entity": "song", "limit": 40})
        except Exception:
            songs = []
        for item in songs:
            if not is_real_album(item) or not self.artists_share(artist, item.get("artist")):
                continue
            score = self.result_rank(artist, title, item)
            if score > best_score:
                best = item
                best_score = score
        if best is not None:
            return best
        seen = set()
        queries = []
        if artist and title:
            queries.append(f"{artist} {title}")
        if title:
            queries.append(title)
        for query in queries:
            try:
                albums = search_genius_albums(query)
            except Exception:
                albums = []
            for found in albums:
                path = found.get("api_path") or ""
                if not path or path in seen:
                    continue
                seen.add(path)
                if loose_name(found.get("name") or "") == loose_name(title):
                    continue
                if artist and found.get("artist") and not self.artists_share(artist, found.get("artist")):
                    continue
                try:
                    tracks = genius_album_tracks(path)
                except Exception:
                    continue
                if len(tracks) <= 1:
                    continue
                for track in tracks:
                    if titles_match(title, track.get("title") or "") and self.artists_share(artist, track.get("artist")):
                        return track
        return None

    def upgrade_to_album(self, artist, title, picked, pool, search_more=True):
        if not picked:
            return picked
        artist = artist or picked.get("artist") or ""
        title = title or picked.get("title") or ""
        best = None
        best_score = 0
        for item in list(pool) + [picked]:
            if not is_real_album(item):
                continue
            if not self.artists_share(artist, item.get("artist")):
                continue
            score = self.result_rank(artist, title, item)
            if not score:
                continue
            if str(item.get("track") or "").strip():
                score += 3
            total = str(item.get("total") or "").strip()
            if total.isdigit() and int(total) > 1:
                score += 2
            if score > best_score:
                best = item
                best_score = score
        if best is None and search_more:
            best = self.find_album_release(artist, title)
        if best is None:
            if is_real_album(picked):
                return self.attach_album_total(dict(picked), pool)
            return picked
        merged = dict(picked)
        incoming_artist = best.get("artist") or ""
        for key in (
            "title", "album", "track", "total", "album_artist",
            "release", "album_path", "song_id", "year", "genre", "cover",
        ):
            if best.get(key):
                merged[key] = best.get(key)
        for key in ("year", "genre", "cover"):
            if not merged.get(key) and picked.get(key):
                merged[key] = picked.get(key)
        merged["year"] = self.original_album_year(artist, title, merged, list(pool) + [best, picked])
        merged["album_artist"] = prefer_album_artist(
            picked.get("album_artist") or "",
            best.get("album_artist") or "",
        )
        people = people_for_credit(picked.get("artist") or "", incoming_artist)
        main_hint = single_name(merged.get("album_artist") or "") or single_name(incoming_artist)
        if (
            people
            and main_hint
            and main_hint != "Various Artists"
            and any(plain(main_hint) == plain(person) for person in people)
            and len(people) > 1
        ):
            merged["artist"] = render_credit(people, main_hint, "feat")
        elif incoming_artist and len(credit_people(incoming_artist)) >= len(credit_people(picked.get("artist") or "")):
            merged["artist"] = incoming_artist
        merged["release"] = "album"
        return self.attach_album_total(merged, list(pool) + [best])

    def original_album_year(self, artist, title, merged, pool):
        """Several editions of the same album in the results (MusicBrainz keeps a 2022 reissue of a
        2017 album as its own recording): the album's year is the earliest of them. Only album-level
        entries count, so a song page's single date never moves an album track's year."""
        year = str(merged.get("year") or "")[:4]
        album_key = loose_name(canonical_album(merged.get("album") or ""))
        if not album_key:
            return merged.get("year") or ""
        best = year if (year.isdigit() and len(year) == 4) else ""
        for item in pool:
            total = str(item.get("total") or "").strip()
            album_level = (item.get("release") or "").casefold() == "album" or (total.isdigit() and int(total) > 1)
            if not (album_level or item.get("album_year")):
                continue
            if loose_name(canonical_album(item.get("album") or "")) != album_key:
                continue
            if not titles_match(title, item.get("title") or ""):
                continue
            if not self.artists_share(artist, item.get("artist")):
                continue
            # a Genius song page knows its album's own date: that one, never the song's
            other = str(item.get("album_year") or (item.get("year") if album_level else "") or "")[:4]
            if other.isdigit() and len(other) == 4 and best and other < best:
                best = other
        return best or (merged.get("year") or "")

    def release_donor(self, artist, title, album, pool):
        best = None
        best_score = 0
        for item in pool:
            track = str(item.get("track") or "").strip()
            if not re.search(r"\d+", track):
                continue
            score = self.result_rank(artist, title, item)
            if plain(title) == plain(item.get("title")):
                score = max(score, 11)
            if album and names_match(album, item.get("album") or ""):
                score += 8
            if score > best_score:
                best = item
                best_score = score
        return best if best_score > 0 else None

    def track_from_sources(self, artist, title, album, picked, pool):
        number = str(picked.get("track") or "").strip()
        digits = re.search(r"\d+", number)
        if digits:
            return str(int(digits.group(0))), album
        paths = []
        if picked.get("album_path"):
            paths.append((picked.get("album_path"), picked.get("song_id"), picked.get("album") or album))
        for item in pool:
            path = item.get("album_path") or ""
            if path and all(path != known[0] for known in paths) and titles_match(title, item.get("title")):
                paths.append((path, item.get("song_id"), item.get("album") or ""))
        for path, song_id, path_album in paths:
            found = genius_track_number(path, title, song_id)
            if found:
                return found, album or canonical_album(path_album)
        donor = self.release_donor(artist, title, album, pool)
        if donor is None:
            try:
                songs = itunes_songs({"term": f"{artist} {title}".strip(), "entity": "song", "limit": 25})
            except Exception:
                songs = []
            donor = self.release_donor(artist, title, album, songs)
        if donor is not None:
            donor_album = canonical_album(donor.get("album") or "")
            digits = re.search(r"\d+", str(donor.get("track") or ""))
            if digits:
                return str(int(digits.group(0))), album or donor_album
        queries = []
        if album and artist:
            queries.append(f"{album} {artist}")
        if album:
            queries.append(album)
        if artist and title:
            queries.append(f"{artist} {title}")
        seen = set()
        for query in queries:
            try:
                albums = search_genius_albums(query)
            except Exception:
                albums = []
            for found in albums:
                path = found.get("api_path") or ""
                if not path or path in seen:
                    continue
                seen.add(path)
                if album and not names_match(found.get("name") or "", album):
                    if artist and found.get("artist") and not (
                        set(words(artist, drop_years=True)) & set(words(found["artist"], drop_years=True))
                    ):
                        continue
                found_number = genius_track_number(path, title, picked.get("song_id"))
                if found_number:
                    return found_number, album or canonical_album(found.get("name") or "")
        return "", album

    def fill_release_details(self, row, picked, pool):
        current = list(self.row_values(row))
        while len(current) < TAG_VALUE_COUNT:
            current.append("")
        artist = current[0] or strip_translit((picked.get("artist") or "").strip())
        title = current[1] or strip_translit((picked.get("title") or "").strip())
        picked_album = canonical_album(picked.get("album") or "")
        current_album = canonical_album(current[2] or "")
        if loose_name(picked_album) and loose_name(picked_album) != loose_name(title):
            album = picked_album
        elif is_real_album(picked) and picked_album:
            album = picked_album
        else:
            album = current_album or picked_album
        number = ""
        digits = re.search(r"\d+", str(picked.get("track") or ""))
        if not digits:
            digits = re.search(r"\d+", current[5] or "")
        if digits:
            number = str(int(digits.group(0)))
        if not number:
            number, album = self.track_from_sources(artist, title, album, picked, pool)
            album = canonical_album(album or "")
        total = str(picked.get("total") or current[7] or "").strip()
        if not total.isdigit():
            total = ""
        album_artist = strip_translit((picked.get("album_artist") or "").strip()) or current[6]
        updates = {2: album, 5: number, 6: album_artist, 7: total}
        changed = False
        for index, value in updates.items():
            if value and current[index] != value:
                current[index] = value
                changed = True
        if not changed:
            return
        for col, value in enumerate(current, start=1):
            cell = self.table.item(row, col)
            if cell is None:
                self.table.setItem(row, col, QTableWidgetItem(value))
            elif cell.text() != value:
                cell.setText(value)

    def album_row_credits(self, album, skip_row=None):
        album_key = loose_name(canonical_album(album or ""))
        found = []
        if not album_key:
            return found
        for row in range(len(self.file_paths)):
            if row == skip_row:
                continue
            values = self.row_values(row)
            if len(values) < 7:
                continue
            if loose_name(canonical_album(values[2])) != album_key:
                continue
            found.append((values[0], values[6]))
        return found

    def web_album_credits(self, picked):
        title = picked.get("title") or ""
        album = canonical_album(picked.get("album") or "")
        one = single_name(picked.get("album_artist") or "") or single_name(picked.get("artist") or "")
        candidates = []
        if picked.get("album_path"):
            candidates.append(picked.get("album_path"))
        queries = []
        if album and loose_name(album) != loose_name(title):
            queries.append(" ".join(part for part in (album, one) if part))
        if one and title:
            queries.append(f"{one} {title}")
        elif title:
            queries.append(title)
        seen = set(candidates)
        for query in queries:
            try:
                found = search_genius_albums(query)
            except Exception:
                continue
            for album_hit in found:
                path = album_hit.get("api_path") or ""
                name = album_hit.get("name") or ""
                if not path or path in seen or loose_name(name) == loose_name(title):
                    continue
                if one and album_hit.get("artist") and not self.artists_share(one, album_hit.get("artist")):
                    continue
                seen.add(path)
                candidates.append(path)
                if len(candidates) >= 4:
                    break
            if len(candidates) >= 4:
                break
        for path in candidates:
            try:
                tracks = genius_album_tracks(path)
            except Exception:
                continue
            if len(tracks) <= 1:
                continue
            if any(titles_match(title, track.get("title") or "") for track in tracks):
                return tracks
        return []

    def restyle_with_album(self, picked, row=None):
        picked = dict(picked or {})
        table_siblings = self.album_row_credits(picked.get("album") or "", skip_row=row)
        style_lines = [artist for artist, _hint in table_siblings if artist]
        siblings = [{"artist": artist, "album_artist": hint} for artist, hint in table_siblings]
        if not is_real_album(picked) or not single_name(picked.get("album_artist") or ""):
            for track in self.web_album_credits(picked):
                siblings.append({"artist": "", "album_artist": track.get("album_artist") or ""})
                if not (
                    titles_match(picked.get("title") or "", track.get("title") or "")
                    and is_real_album(track)
                    and self.artists_share(
                        picked.get("artist") or "",
                        track.get("artist") or track.get("album_artist") or "",
                    )
                ):
                    continue
                picked["album"] = canonical_album(track.get("album") or picked.get("album") or "")
                if track.get("track"):
                    picked["track"] = track.get("track")
                if track.get("total"):
                    picked["total"] = track.get("total")
                picked["release"] = "album"
                if not picked.get("year") and track.get("year"):
                    picked["year"] = track.get("year")
                if not picked.get("cover") and track.get("cover"):
                    picked["cover"] = track.get("cover")
                if track.get("album_artist"):
                    picked["album_artist"] = prefer_album_artist(
                        picked.get("album_artist") or "",
                        track.get("album_artist") or "",
                    )
        artist, album_artist = align_credit(
            picked.get("artist") or "",
            picked.get("album_artist") or "",
            siblings,
            style_lines,
        )
        if artist:
            picked["artist"] = tidy_artist_credit(artist)  # mix_artist_tidy
        if album_artist:
            picked["album_artist"] = album_artist
        if is_real_album(picked):
            picked["release"] = "album"
        if getattr(self, "_mix_anchor_hint", ""):  # mix_albumartist2
            picked["album_artist"] = self.mix_album_artist() or self._mix_anchor_hint  # mix_albumartist3
        return picked

    def harmonize_album_rows(self, rows, album_tracks=None):
        selected = set(rows)
        groups = {}
        for row in range(len(self.file_paths)):
            values = self.row_values(row)
            key = loose_name(canonical_album(values[2] if len(values) > 2 else ""))
            if key:
                groups.setdefault(key, []).append(row)
        changed = []
        hints = [
            {"artist": "", "album_artist": track.get("album_artist") or ""}
            for track in (album_tracks or [])
        ]
        for key, group in groups.items():
            targets = [row for row in group if row in selected]
            if not targets:
                continue
            spelling = common_spellings(
                [self.row_values(other)[0] for other in group]
                + [self.row_values(other)[6] for other in group if len(self.row_values(other)) > 6]
            )
            for row in targets:
                values = list(self.row_values(row))
                while len(values) < TAG_VALUE_COUNT:
                    values.append("")
                respelled = False
                for index in (0, 6):
                    fixed = respell_people(values[index], spelling)
                    if fixed != values[index]:
                        values[index] = fixed
                        respelled = True
                style_lines = []
                siblings = list(hints)
                for other in group:
                    if other == row:
                        continue
                    other_values = self.row_values(other)
                    siblings.append({
                        "artist": other_values[0],
                        "album_artist": other_values[6] if len(other_values) > 6 else "",
                    })
                    if other_values[0]:
                        style_lines.append(other_values[0])
                if plain(values[6]) in VA_NAMES or any(
                    plain(item.get("album_artist") or "") in VA_NAMES for item in siblings
                ):
                    artist, album_artist = values[0], "Various Artists"
                else:
                    artist, album_artist = align_credit(values[0], values[6], siblings, style_lines)
                if not artist and not album_artist:
                    artist, album_artist = values[0], values[6]
                dirty = respelled
                if artist and artist != values[0]:
                    values[0] = artist
                    dirty = True
                if album_artist and album_artist != values[6]:
                    values[6] = album_artist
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

    def lookup_one(self, row):
        attempts = self.search_attempts(row)
        if not attempts:
            QMessageBox.information(self, "Нечего искать", "Нет исполнителя и названия.")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            results, errors = self.collect_results(attempts[:1], every_source=True)
            if not results and len(attempts) > 1:
                more, more_errors = self.collect_results(attempts[1:], every_source=True)
                results.extend(more)
                errors.extend(more_errors)
        finally:
            QApplication.restoreOverrideCursor()
        if not results:
            detail = ("\n\n" + "\n".join(errors[:3])) if errors else ""
            QMessageBox.information(self, "Пусто", "Ничего не нашёл." + detail)
            return
        expected_artist, expected_title = self.expected_identity(row)
        results.sort(
            key=lambda item: self.result_rank(expected_artist, expected_title, item),
            reverse=True,
        )
        dialog = LookupDialog(results, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        picked = dialog.selected()
        if not picked:
            return
        mix_row = self.is_chapter_mix()
        if mix_row:
            picked = self.shape_mix_hit(picked, expected_title)
        else:
            picked = self.upgrade_to_album(
                picked.get("artist") or expected_artist,
                picked.get("title") or expected_title,
                picked,
                results,
            )
            picked = self.restyle_with_album(picked, row)
        name = self.file_paths[row].name
        missed = []
        progress = self.make_progress("Записываю теги...", None, 0, 3, self)
        progress.setWindowModality(Qt.WindowModality.NonModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        QApplication.processEvents()
        self._loading = True
        lyric_problem = ""
        try:
            progress.setLabelText("Ищу номер трека...")
            QApplication.processEvents()
            if not mix_row:
                self.fill_release_details(row, picked, results)
            progress.setValue(1)
            progress.setLabelText("Записываю теги...")
            QApplication.processEvents()
            fresh = dict(picked)
            row_now = self.row_values(row)
            if mix_row:
                number = self.chapter_number(row)
                fresh["track"] = str(number) if number else (row_now[5] or "")
                fresh["total"] = str(len(self.file_paths))
            else:
                fresh["track"] = fresh.get("track") or row_now[5] or ""
                fresh["album"] = fresh.get("album") or row_now[2] or ""
                fresh["total"] = fresh.get("total") or row_now[7] or ""
                fresh["album_artist"] = fresh.get("album_artist") or row_now[6] or ""
            self.apply_lookup(row, fresh, dialog.with_cover, quiet=True, mix_mode=mix_row)
            if self.row_values(row)[5]:
                self.original[row] = BLANK_TAGS
            progress.setValue(2)
            progress.setLabelText("Ищу текст...")
            QApplication.processEvents()
            self.save_row(row, name, missed)
            try:
                lyric_problem = self.store_lyrics(row)
            except Exception as exc:
                lyric_problem = str(exc)
            if mix_row:
                # only a cut mix takes its numbers from the file names; elsewhere the lookup's
                # album number stays (and the other tracks are not touched)
                for ordered in self.restore_mix_order():
                    self.save_row(ordered, self.file_paths[ordered].name, missed)
        finally:
            self._loading = False
            self.refresh_save_action()
            progress.setValue(3)
        self.fill_tag_fields()
        self.show_selected_cover()
        if missed:
            QMessageBox.warning(self, "Ошибка", "\n".join(missed[:8]))
        elif lyric_problem:
            QMessageBox.information(self, "Готово", f"Теги записаны.\nТекст: {lyric_problem}")
        else:
            QMessageBox.information(self, "Готово", "Теги, номер и текст записаны.")

    def lookup_selected(self, auto=False):
        if auto is True:
            only = getattr(self, "_queue_only", None)
            self._queue_only = None
            if only:
                wanted = set(only)
                rows = [i for i, p in enumerate(self.file_paths) if p.name in wanted]
                self.table.clearSelection()
                mode = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
                for i in rows:
                    self.table.selectionModel().select(self.table.model().index(i, 0), mode)
            else:
                self.table.selectAll()
                rows = list(range(len(self.file_paths)))
        else:
            rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Нет файла", "Выбери треки, для которых надо найти теги.")
            return
        tag_mode = getattr(self, "_tag_mode", "") or ""
        if tag_mode == "mix" or (not tag_mode and self.is_chapter_mix()):
            self.lookup_mix(rows)
            return
        playlist = tag_mode == "playlist"  # every track on its own: no shared album is forced on them
        progress = self.make_progress("Ищу теги...", "Стоп", 0, len(rows), self)
        if isinstance(getattr(self, "_queue_job", None), dict):
            self._queue_job["_total"] = len(rows)
            self._queue_job["_step"] = 0
            self._queue_job["_pulse_stage"] = ""
            progress.queue_job = self._queue_job
        progress.setWindowModality(Qt.WindowModality.NonModal)
        progress.setMinimumDuration(0)
        done = 0
        missed = []
        pending = []
        found_albums = []
        lyric_rows = []
        lyric_skip = set()  # lyrics_safety_net: rows the final lyrics pass must leave alone
        self._loading = True
        try:
            album_plan, plan_tracks = {}, []
            if len(rows) > 1 and not getattr(self, "_dj_job", False) and not playlist:
                self.queue_mark("Теги", 0, 0)
                try:
                    album_plan, plan_tracks = self.album_plan_for(rows, progress)
                except Exception:
                    album_plan, plan_tracks = {}, []
            if len(rows) > 1:
                self.queue_mark("Теги", 0, 0)
                progress.setLabelText("Теги: подгружаю ответы...")
                QApplication.processEvents()
                pre_pairs = []
                for row in rows:
                    if row in album_plan:
                        continue
                    try:
                        pre_pairs.append(self.expected_identity(row))
                    except Exception:
                        pass
                self.prefetch_matches(pre_pairs, progress)
            for index, row in enumerate(rows):
                self.queue_mark("Теги", index + 1, len(rows))
                if progress.wasCanceled():
                    break
                if row < 0 or row >= len(self.file_paths):
                    continue
                name = self.file_paths[row].name
                progress.setValue(index)
                progress.setLabelText(name)
                QApplication.processEvents()
                artist, title = self.expected_identity(row)
                if not artist and not title and row not in album_plan:
                    missed.append(f"{name}: нечего искать")
                    lyric_skip.add(row)
                    continue
                if row in album_plan:
                    picked = album_plan[row]
                else:
                    picked, _errors = self.pick_match(artist, title)
                if not picked:
                    pending.append(row)
                    continue
                if picked.get("album"):
                    found_albums.append((picked["album"], picked["artist"]))
                problem = self.apply_lookup(row, picked, True, quiet=True)
                if not self.save_row(row, name, missed):
                    continue
                if problem and problem != "нет обложки":
                    missed.append(f"{name}: {problem}")
                elif problem:
                    missed.append(f"{name}: теги записаны, обложки нет")
                done += 1
                lyric_rows.append(row)
                time.sleep(0.05)

            if pending and not progress.wasCanceled():
                progress.setLabelText("Сверяю треклист альбома...")
                QApplication.processEvents()
                album_tracks = [] if playlist else (plan_tracks or self.album_tracks_for(rows, found_albums))
                still = []
                for row in pending:
                    if progress.wasCanceled():
                        break
                    if row < 0 or row >= len(self.file_paths):
                        continue
                    name = self.file_paths[row].name
                    _artist, title = self.expected_identity(row)
                    picked = self.album_title_match(title, album_tracks)
                    if not picked:
                        still.append(row)
                        continue
                    problem = self.apply_lookup(row, picked, True, quiet=True)
                    if not self.save_row(row, name, missed):
                        continue
                    if problem and problem != "нет обложки":
                        missed.append(f"{name}: {problem}")
                    elif problem:
                        missed.append(f"{name}: теги записаны, обложки нет")
                    done += 1
                    lyric_rows.append(row)
                pending = still
            elif plan_tracks:
                album_tracks = plan_tracks
            elif found_albums and not progress.wasCanceled() and not playlist:
                album_tracks = self.album_tracks_for(rows, found_albums)
            else:
                album_tracks = []

            if album_tracks and not progress.wasCanceled():
                cover_cache = {}
                shared_genre = ""
                genre_counts = {}
                sample_artist = ""
                sample_album = ""
                for row in rows:
                    _artist, title = self.expected_identity(row)
                    picked = self.album_title_match(title, album_tracks)
                    if not picked:
                        continue
                    genre = usable_genre(self.row_values(row)[4])
                    if genre:
                        genre_counts[genre] = genre_counts.get(genre, 0) + 1
                    if not sample_album:
                        sample_album = canonical_album(picked.get("album") or "")
                        sample_artist = strip_translit(
                            (picked.get("album_artist") or picked.get("artist") or "").strip()
                        )
                if genre_counts:
                    shared_genre = max(genre_counts, key=genre_counts.get)
                elif sample_album:
                    progress.setLabelText("Ищу жанр альбома...")
                    QApplication.processEvents()
                    shared_genre = lookup_genre(sample_artist, "", sample_album)
                for row in rows:
                    if progress.wasCanceled():
                        break
                    _artist, title = self.expected_identity(row)
                    picked = self.album_title_match(title, album_tracks)
                    if not picked:
                        continue
                    current = list(self.row_values(row))
                    while len(current) < TAG_VALUE_COUNT:
                        current.append("")
                    year = str(picked.get("year") or "").strip()
                    shaped = shape_credits(
                        picked.get("artist") or "",
                        picked.get("title") or title,
                        picked.get("album") or "",
                        picked.get("track") or "",
                        picked.get("total") or (str(len(album_tracks)) if len(album_tracks) > 1 else ""),
                        picked.get("album_artist") or "",
                        "album" if len(album_tracks) > 1 else (picked.get("release") or ""),
                    )
                    source_people = people_for_credit(current[0], shaped["artist"])
                    main_hint = single_name(shaped["album_artist"])
                    if (
                        len(source_people) > 1
                        and main_hint
                        and main_hint != "Various Artists"
                        and any(plain(person) == plain(main_hint) for person in source_people)
                    ):
                        source_line = render_credit(source_people, main_hint, "feat")
                    elif len(source_people) > len(credit_people(shaped["artist"])):
                        source_line = current[0]
                    else:
                        source_line = shaped["artist"] or current[0]
                    style_lines = []
                    album_key = loose_name(shaped["album"] or current[2])
                    for other in rows:
                        if other == row:
                            continue
                        other_values = self.row_values(other)
                        if loose_name(canonical_album(other_values[2] if len(other_values) > 2 else "")) == album_key:
                            if other_values[0]:
                                style_lines.append(other_values[0])
                    hints = [
                        {"artist": "", "album_artist": track.get("album_artist") or ""}
                        for track in album_tracks
                    ]
                    aligned_artist, aligned_album = align_credit(
                        source_line or current[0],
                        shaped["album_artist"] or current[6],
                        hints,
                        style_lines,
                    )
                    artist_name = aligned_album or shaped["album_artist"]
                    changed = False
                    for index, value in (
                        (0, aligned_artist or shaped["artist"]),
                        (1, shaped["title"]),
                        (2, shaped["album"]),
                        (5, shaped["track"]),
                        (6, aligned_album or shaped["album_artist"]),
                        (7, shaped["total"]),
                    ):
                        if value and current[index] != value:
                            current[index] = value
                            changed = True
                    if year and current[3] != year:
                        current[3] = year
                        changed = True
                    album_genre = shared_genre or usable_genre(picked.get("genre") or "")
                    if not album_genre:
                        album_genre = lookup_genre(artist_name, "", shaped["album"])
                    if album_genre and current[4] != album_genre:
                        current[4] = album_genre
                        changed = True
                    if changed:
                        for col, value in enumerate(current, start=1):
                            cell = self.table.item(row, col)
                            if cell is None:
                                self.table.setItem(row, col, QTableWidgetItem(value))
                            elif cell.text().strip() != value:
                                cell.setText(value)
                    path = self.file_paths[row]
                    covered = False
                    url = picked.get("cover") or ""
                    if url:
                        if url not in cover_cache:
                            try:
                                cover_cache[url] = self.square_cover(picked, http_bytes(url))
                            except Exception as exc:
                                cover_cache[url] = None
                                missed.append(f"{path.name}: {exc}")
                        image = cover_cache.get(url)
                        if image:
                            try:
                                embed_cover(path, image, self.row_values(row))
                                covered = True
                            except Exception as exc:
                                missed.append(f"{path.name}: {exc}")
                    if changed or covered:
                        self.save_row(row, path.name, missed)

            if pending and not progress.wasCanceled():
                progress.setLabelText("Добираю каталог артиста...")
                QApplication.processEvents()
                catalog = search_artist_catalog(self.dominant_artist(rows))
                for row in pending:
                    if progress.wasCanceled():
                        break
                    if row < 0 or row >= len(self.file_paths):
                        continue
                    name = self.file_paths[row].name
                    artist, title = self.expected_identity(row)
                    picked = self.catalog_match(artist, title, catalog)
                    from_file = False
                    sc_error = ""
                    if not picked:
                        query_artist = clean_artist_name(artist) or artist
                        found, _errors = self.collect_results([(query_artist, squeezed(title) or title)])
                        picked = self.catalog_match(artist, title, found)
                    if not picked:
                        progress.setLabelText("SoundCloud: " + name)
                        QApplication.processEvents()
                        soundcloud, sc_error = search_soundcloud(artist, title)
                        picked = self.catalog_match(artist, title, soundcloud)
                    if not picked and not self.is_chapter_mix() and all(
                        (self.row_values(row)[index] or "").strip() for index in (0, 1)
                    ):
                        # found nowhere, but the file has its own artist and title (an iTunes album):
                        # they stay as they are, never replaced by the file name
                        missed.append(f"{name}: в сети не нашёл, теги оставил как были")
                        continue
                    if not picked:
                        picked = self.filename_tags(artist, title)
                        from_file = True
                    problem = self.apply_lookup(
                        row, picked, not from_file, quiet=True, replace_all=from_file
                    )
                    if not self.save_row(row, name, missed):
                        continue
                    mix_slice = from_file and self.is_chapter_mix() and self.chapter_number(row)
                    if mix_slice:
                        lyric_skip.add(row)
                        path = self.file_paths[row]
                        try:
                            if extract_cover(path):
                                clear_cover(path)
                        except Exception:
                            pass
                        try:
                            write_lyrics(path, "")
                        except Exception:
                            pass
                    elif from_file:
                        detail = f" ({sc_error})" if sc_error else ""
                        missed.append(f"{name}: в сети нет, записал из имени файла{detail}")
                        lyric_rows.append(row)
                    else:
                        if problem and problem != "нет обложки":
                            missed.append(f"{name}: {problem}")
                        elif problem:
                            missed.append(f"{name}: теги записаны, обложки нет")
                        lyric_rows.append(row)
                    done += 1
                    time.sleep(0.05)
            if not progress.wasCanceled():
                self.share_album_genre(rows, missed)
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
            lyric_skip.update(lyric_rows)  # already tried in the pass above
            for row in rows:  # lyrics_safety_net
                if progress.wasCanceled():
                    break
                if row < 0 or row >= len(self.file_paths):
                    continue
                if row in lyric_skip:
                    continue
                path = self.file_paths[row]
                try:
                    if (read_lyrics(path) or "").strip():
                        continue
                except Exception:
                    pass
                try:
                    problem = self.store_lyrics(row)
                except Exception as exc:
                    problem = str(exc)
                if problem:
                    missed.append(f"{path.name}: {problem}")
            if not progress.wasCanceled():
                progress.setLabelText("Выравниваю фиты...")
                QApplication.processEvents()
                for row in self.harmonize_album_rows(rows, album_tracks):
                    self.save_row(row, self.file_paths[row].name, missed)
            if not progress.wasCanceled() and not playlist:
                # "03 Name" in the file name: the place in a mix, or in an album download. In a playlist
                # it is only the place in the playlist, never the track's number in its own album
                progress.setLabelText("Ставлю порядок микса...")
                QApplication.processEvents()
                for row in self.restore_mix_order(only_empty=(tag_mode == "album")):
                    self.save_row(row, self.file_paths[row].name, missed)
        finally:
            self._loading = False
            self.refresh_save_action()
        self._sort_column = self.default_sort_column()
        self._sort_order = Qt.SortOrder.AscendingOrder
        self.apply_sort()
        progress.setValue(len(rows))
        if missed:
            QMessageBox.warning(
                self,
                "Готово с пропусками",
                f"Записано файлов: {done}\n\n" + "\n".join(missed[:8]),
            )
        else:
            QMessageBox.information(self, "Готово", f"Теги и обложки записаны. Файлов: {done}")

    def apply_lookup(self, row, picked, with_cover, quiet=False, replace_all=False, mix_mode=False):
        picked = dict(picked)
        bare_file = picked.get("source") == "Файл" and not (picked.get("artist") or "").strip()
        if bare_file:
            picked["artist"] = ""
            picked["title"] = re.sub(r"\s+", " ", (picked.get("title") or "").strip())
            picked["album"] = ""
            picked["year"] = ""
            picked["genre"] = ""
            picked["track"] = ""
            picked["total"] = ""
            picked["album_artist"] = ""
            picked["cover"] = ""
        elif mix_mode:
            # no genre search per track: lookup_mix gives the whole mix one genre at the end
            # (it used to cost an iTunes and a MusicBrainz search for every track, about 3 s each)
            pass
        else:
            old_main, old_guests = peel_feat(self.row_values(row)[1] if len(self.row_values(row)) > 1 else "")
            listed = {person_key(person) for person in credit_people(picked.get("artist") or "")}
            listed |= {person_key(person) for person in split_guests(peel_feat(picked.get("title") or "")[1])}
            lost = [guest for guest in split_guests(old_guests) if person_key(guest) not in listed]
            if lost and old_main and titles_match(old_main, peel_feat(picked.get("title") or "")[0]):
                # 'Planet Drool (feat. $ki Mask The Slump God)' in the file, Genius lists XXXTENTACION alone:
                # the guest the download named stays
                picked["title"] = (picked.get("title") or "") + " (feat. " + ", ".join(lost) + ")"
            shaped = shape_credits(
                picked.get("artist") or "",
                picked.get("title") or "",
                picked.get("album") or "",
                picked.get("track") or "",
                picked.get("total") or "",
                picked.get("album_artist") or "",
                picked.get("release") or "",
            )
            picked.update(shaped)
            # a cut mix gets one genre for all tracks at the end of lookup_mix: no search per track
            if not usable_genre(picked.get("genre")) and not self.is_chapter_mix():
                who = (picked.get("album_artist") or picked.get("artist") or "").strip()
                if who:
                    picked["genre"] = lookup_genre(
                        who,
                        picked.get("title") or "",
                        picked.get("album") or "",
                    )
                if who and not usable_genre(picked.get("genre")):
                    # nothing knows the song ('SHYNIN ON WESTERN AVE'): the artist's own genre on iTunes,
                    # checked against their catalog like an album's
                    picked["genre"] = itunes_artist_genre(
                        who, [picked.get("title") or ""], picked.get("album") or ""
                    )
        if mix_mode:
            number = self.chapter_number(row)
            if number:
                picked["track"] = str(number)
                picked["total"] = str(len(self.file_paths))
        if mix_mode and getattr(self, "_mix_anchor_hint", ""):  # mix_albumartist
            picked["album_artist"] = self.mix_album_artist() or self._mix_anchor_hint  # mix_albumartist3
        values = [
            picked.get("artist") or "",
            picked.get("title") or "",
            picked.get("album") or "",
            str(picked.get("year") or "")[:4],
            usable_genre(picked.get("genre") or ""),
            str(picked.get("track") or ""),
            picked.get("album_artist") or "",
            str(picked.get("total") or ""),
        ]
        # artist before and after: the genre is checked after the artist cell has changed
        artist_words = set(words(values[0], drop_years=True)) | set(words(self.row_values(row)[0], drop_years=True))
        for col, value in enumerate(values, start=1):
            cell = self.table.item(row, col)
            old = cell.text().strip() if cell else ""
            # a SoundCloud uploader's name in the genre field ('BLACK KRAY' by Black Kray) goes like junk
            name_genre = col == 5 and old and set(words(old, drop_years=True)) <= artist_words
            if col == 5 and (plain(old) in JUNK_GENRES or name_genre) and not value:
                if cell is None:
                    self.table.setItem(row, col, QTableWidgetItem(""))
                else:
                    cell.setText("")
                continue
            if col == 5 and not value and old and usable_genre(old) and usable_genre(old) != old:
                # nothing found, the download's own genre stays, spelled like the rest ('Hip-hop & Rap')
                cell.setText(usable_genre(old))
                continue
            if not value and not replace_all and not (mix_mode and not bare_file):
                continue
            if not value and old and col in (1, 2) and not replace_all:
                # a half-empty answer from the server must never wipe a filled-in artist or title
                continue
            cell = self.table.item(row, col)
            if cell is None:
                self.table.setItem(row, col, QTableWidgetItem(value))
            else:
                cell.setText(value)
        path = self.file_paths[row]
        if not with_cover:
            if not quiet:
                QMessageBox.information(self, "Готово", "Теги подставлены. Нажми Cmd+S, чтобы записать их в файл.")
            return None
        if not picked.get("cover"):
            if not quiet:
                QMessageBox.information(self, "Без картинки", "У этого варианта нет обложки. Теги подставлены, нажми Cmd+S.")
            return "нет обложки"
        if not quiet:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            image = self.square_cover(picked, http_bytes(picked["cover"]))
            embed_cover(path, image, self.row_values(row))
        except Exception as exc:
            if not quiet:
                QMessageBox.warning(self, "Обложка не записалась", f"{exc}\n\nТеги подставлены, нажми Cmd+S.")
            return str(exc)
        finally:
            if not quiet:
                QApplication.restoreOverrideCursor()
        if path.suffix.lower() in MP4_SUFFIXES:
            self.mark_row_clean(row)
            if not quiet:
                self.show_selected_cover()
                QMessageBox.information(self, "Готово", "Теги и обложка записаны в файл.")
        else:
            if not quiet:
                self.show_selected_cover()
                QMessageBox.information(self, "Готово", "Обложка записана. Теги подставлены, нажми Cmd+S.")
        return None
