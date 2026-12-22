"""MainWindow: the «Главная» tab, its queue of downloads and tag jobs."""

import re
import time
from collections import Counter
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QThread, QTimer
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QAbstractItemView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from mutagen import File as MutagenFile

from taggo_base import (
    AUDIO_SUFFIXES, glyph_icon, ICON_PX, make_icon, NET_STATE, off_ui, style_button,
    THROTTLE_STATE,
)
from taggo_text import (
    clean_title, main_credit, split_filename, words,
)
from taggo_sources import (
    itunes_artist_genre, lookup_genre, usable_genre,
)


def dj_genre(artist, title, have=""):
    """Genre for DJ mode, so rekordbox shows it: the one the file already has (the tag search ran before),
    unless it is junk or the uploader's name ('BLACK KRAY'), else Genius / iTunes / Deezer by the song,
    else the artist's own genre on iTunes."""
    artist_words = set(words(artist or "", drop_years=True))
    kept = usable_genre(have)
    if kept and not set(words(kept, drop_years=True)) <= artist_words:
        return kept
    who = main_credit(artist) or (artist or "")
    if not who or not title:
        return ""
    found = ""
    try:
        found = usable_genre(lookup_genre(who, title, "", allow_soundcloud=False))
    except Exception:
        found = ""
    if not found:
        try:
            found = itunes_artist_genre(who, [title])
        except Exception:
            found = ""
    if found and set(words(found, drop_years=True)) <= artist_words:
        return ""
    return found
def album_genres(albums, genres):
    """One genre for a whole album in DJ mode: the one most of its tracks got (the sources disagree per song,
    'Teen X' on Whole Lotta Red is R&B/Soul there). A tie, or a file without an album, stays as it is."""
    votes = {}
    for path, album in albums.items():
        if album and genres.get(path):
            votes.setdefault(album, []).append(genres[path])
    result = dict(genres)
    for path, album in albums.items():
        found = votes.get(album)
        if not found:
            continue
        ranked = Counter(found).most_common(2)
        if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
            result[path] = ranked[0][0]
    return result
from taggo_media import (
    finish_replacement, folder_taken, is_inside, load_source_meta, release_claims, source_title_artist,
)
from taggo_tags import (
    analyze_many, bpm_disagrees, deezer_bpm, remember_folder_mode, write_dj_tags, write_key_bpm,
)
from taggo_widgets import (
    DownloadThread, queue_status_parts, QUEUE_STATUS_ROLE, QueueBarDelegate, _QueueProgress,
    QueueStatusDelegate, QueueHeader, ExistingFolderDialog,
)


class QueueMixin:
    """Methods of MainWindow (see main.py); only ever mixed into it."""

    def install_queue(self):
        if not getattr(self, "_queue_bridged", False):
            self.queue_note.connect(self._note_download)
            self.queue_call.connect(lambda fn: fn())
            self._queue_bridged = True
            QApplication.instance().aboutToQuit.connect(self._stop_downloads_on_quit)
        central = self.centralWidget()
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border: none; top: 0px; background: #141414; }"
            "QTabBar { background: #141414; }"
            "QTabBar::tab {"
            " background: #141414; color: #8e8e8e;"
            " padding: 7px 18px 5px 18px; margin: 0px;"
            " border: none; border-bottom: 2px solid #141414;"
            "}"
            "QTabBar::tab:selected {"
            " background: #141414; color: #ffffff;"
            " border-bottom: 2px solid #f2f2f2;"
            "}"
            "QTabBar::tab:hover { color: #ffffff; }"
        )
        self.tabs.tabBar().setFixedHeight(34)
        self.tags_page = central
        self.tabs.addTab(self.tags_page, "Теги")
        self.queue_page = QWidget()
        self._queue = []
        self._queue_stop = False
        self._queue_running = False
        self._questions = []  # «Папка уже есть»: one window at a time
        self._question = None
        self.queue_table = QTableWidget(0, 3)
        self.queue_table.setHorizontalHeader(QueueHeader(self.queue_table))
        self.queue_table.setHorizontalHeaderLabels(["АЛЬБОМ", "СТАТУС", "ПРОГРЕСС"])
        self.queue_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.queue_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.queue_table.verticalHeader().setVisible(False)
        queue_header = self.queue_table.horizontalHeader()
        queue_header.setStretchLastSection(False)
        queue_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        queue_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        queue_header.resizeSection(0, 340)
        queue_header.resizeSection(2, 150)
        self.queue_table.itemDoubleClicked.connect(self.open_queue_row)
        self.queue_label = QLabel("Очередь пустая")
        self.queue_label.setStyleSheet("color: #c8c8c8; padding: 4px;")
        self.queue_bar = QProgressBar()
        self.queue_bar.setTextVisible(True)
        self.queue_bar.setValue(0)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for title, handler, role, icon in (
            ("Скачать", self.open_download, "primary", make_icon("download")),
            ("Старт", self.start_queue, "start", glyph_icon("play")),
            ("Стоп", self.stop_queue, "stop", glyph_icon("stop")),
            ("Удалить", self.remove_queue_rows, "danger", make_icon("trash")),
        ):
            button = style_button(QPushButton(title), role, icon)
            button.clicked.connect(handler)
            buttons.addWidget(button)
            if title == "Скачать":
                buttons.addSpacing(8)
        buttons.addStretch()
        lay = QVBoxLayout(self.queue_page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.addWidget(self.queue_label)
        lay.addWidget(self.queue_table, 1)
        lay.addWidget(self.queue_bar)
        self.queue_bar.hide()
        self.queue_bar.setFixedHeight(0)
        lay.addLayout(buttons)
        self.tabs.addTab(self.queue_page, "Главная")
        self.tabs.tabBar().moveTab(self.tabs.indexOf(self.queue_page), 0)
        self.setCentralWidget(self.tabs)
        self.queue_page.setAcceptDrops(True)
        self.queue_table.setAcceptDrops(True)
        self.queue_table.viewport().setAcceptDrops(True)
        for widget in (self.queue_page, self.queue_table, self.queue_table.viewport()):
            widget.installEventFilter(self)
        self.tabs.setCurrentWidget(self.queue_page)

        bar = self.tabs.tabBar()
        bar.setDrawBase(False)
        bar.setFixedHeight(48)
        bar.setIconSize(QSize(ICON_PX, ICON_PX))
        bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tabs.setTabIcon(self.tabs.indexOf(self.queue_page), glyph_icon("home"))
        self.tabs.setTabIcon(self.tabs.indexOf(self.tags_page), make_icon("tags"))
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border: none; }"
            "QTabWidget::tab-bar { left: 12px; }"
            "QTabBar { background: transparent; }"
            "QTabBar::tab { background: transparent; color: #9a9a9a; padding: 6px 16px; margin: 8px 4px 6px 0;"
            " border: 1px solid transparent; border-radius: 8px; font-size: 13px; }"
            "QTabBar::tab:hover { color: #ffffff; background: #1f1f1f; }"
            "QTabBar::tab:selected { color: #ffffff; background: #2a2a2a; border: 1px solid #3a3a3a; }"
        )

    def queue_caption(self):
        if not self._queue:
            return "Очередь пустая"
        waiting = sum(1 for item in self._queue if item.get("status") == "ждёт")
        done = sum(1 for item in self._queue if str(item.get("status") or "").startswith("готово"))
        current = self.__dict__.get("_queue_job") if getattr(self, "_queue_running", False) else None
        working = sum(1 for item in self._queue if item.get("pending") or item is current)
        parts = [f"Всего задач: {len(self._queue)}"]
        if working:
            parts.append(f"в работе: {working}")
        parts += [f"ждут: {waiting}", f"готово: {done}"]
        return "  ·  ".join(parts)

    def queue_stage(self, job, stage, current, total, label_total=None):
        if not isinstance(job, dict):
            return
        spans = {
            "Скачивание": (0, 35),
            "Нарезка": (35, 70),
            "Сборка": (35, 70),
            "Теги": (70, 100),
        }
        start, end = spans.get(stage, (0, 100))
        try:
            frac = 0 if not total else max(0.0, min(1.0, float(current) / float(total)))
        except (TypeError, ValueError, ZeroDivisionError):
            frac = 0
        percent = int(round(start + (end - start) * frac))
        percent = max(int(job.get("percent") or 0), min(100, percent))
        job["percent"] = percent
        shown = total if label_total is None else label_total
        try:
            shown_i = int(shown or 0)
            current_i = int(round(float(current or 0)))
        except (TypeError, ValueError):
            shown_i = 0
            current_i = 0
        if stage == "Скачивание" and shown_i <= 1:
            job["status"] = "Скачивание"
        elif shown_i > 0:
            current_i = min(max(current_i, 0), shown_i)
            job["status"] = f"{stage} {current_i}/{shown_i}"
        else:
            job["status"] = stage
        self.paint_queue_row(job)

    def paint_queue_bar(self, row, job):
        if not isinstance(self.queue_table.itemDelegateForColumn(2), QueueBarDelegate):
            self.queue_table.setItemDelegateForColumn(2, QueueBarDelegate(self.queue_table))
        self.queue_table.verticalHeader().setDefaultSectionSize(52)
        if self.queue_table.columnCount() < 3:
            self.queue_table.setColumnCount(3)
            self.queue_table.setHorizontalHeaderLabels(["АЛЬБОМ", "СТАТУС", "ПРОГРЕСС"])
        for col in range(self.queue_table.columnCount()):
            self.queue_table.removeCellWidget(row, col)
        item = self.queue_table.item(row, 2)
        if item is None:
            item = QTableWidgetItem("")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.queue_table.setItem(row, 2, item)
        item.setText("")
        item.setData(Qt.ItemDataRole.UserRole, self.queue_percent(job))

    def queue_percent(self, job):
        status = str(job.get("status") or "")
        if status.startswith("готово"):
            return 100
        try:
            return max(0, min(100, int(job.get("percent") or 0)))
        except (TypeError, ValueError):
            return 0

    def paint_queue_row(self, job):
        # accepts the job itself or its row number (the 200 ms tick and queue_mark pass the number)
        if isinstance(job, int):
            if not (0 <= job < len(self._queue)):
                return
            row, job = job, self._queue[job]
        else:
            try:
                row = next(i for i, item in enumerate(self._queue) if item is job)
            except StopIteration:
                return
        if self.queue_table.rowCount() != len(self._queue):
            self.refresh_queue()
            return
        name = self.queue_table.item(row, 0)
        status = self.queue_table.item(row, 1)
        if name is None or status is None:
            self.refresh_queue()
            return
        title = job.get("name") or ""
        if name.text() != title:
            name.setText(title)
            name.setData(Qt.ItemDataRole.UserRole, job.get("path") or "")
        detail = job.get("detail") or job.get("status") or ""
        label = self.queue_live_label(job)
        if status.text() != label:
            status.setText(label)
        status.setToolTip(detail)
        status.setData(Qt.ItemDataRole.UserRole, detail)
        status.setData(QUEUE_STATUS_ROLE, self.queue_status_data(job, label))
        if self.queue_table.columnCount() < 3:
            self.queue_table.setColumnCount(3)
            self.queue_table.setHorizontalHeaderLabels(["АЛЬБОМ", "СТАТУС", "ПРОГРЕСС"])
        self.paint_queue_bar(row, job)
        waiting = sum(1 for item in self._queue if item["status"] == "ждёт")
        self.queue_label.setText(self.queue_caption())

    @staticmethod
    def _clock(seconds):
        seconds = max(0, int(seconds))
        if seconds >= 3600:
            return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
        return f"{seconds // 60}:{seconds % 60:02d}"

    def queue_live_label(self, job):
        """Two lines for the status cell: stage + counter + total time, then what is happening right now."""
        status = str(job.get("status") or "")
        now = time.time()
        live = getattr(self, "_queue_running", False) and self.__dict__.get("_queue_job") is job
        if job.get("pending") and job.get("_since"):
            return f"{status} · {self._clock(now - float(job['_since']))}"
        if not live:
            took = job.get("_took")
            if took and status.startswith("готово"):
                return f"{status} · {self._clock(took)}"
            if job.get("_wait_from") and job.get("_since"):
                # waiting its turn after the download: the clock stands still
                return f"{status} · {self._clock(float(job['_wait_from']) - float(job['_since']))}"
            return status
        since = job.get("_since")
        first = status + (f" · {self._clock(now - since)}" if since else "")
        what = str(job.get("_what") or "").strip()
        if len(what) > 60:
            what = what[:57] + "..."
        step_for = now - float(job.get("_step_at") or now)
        # last sign of life: a finished request, a new step, a heartbeat or a new label
        alive_at = max(
            float(NET_STATE.get("last") or 0),
            float(job.get("_step_at") or 0),
            float(job.get("_beat") or 0),
            float(job.get("_what_at") or 0),
        )
        quiet = now - alive_at if alive_at else 0
        # second line only when something needs attention: no track names, no request counter
        second = ""
        if now - THROTTLE_STATE["at"] < 30:
            second = "Genius ограничил запросы, ищу обходом"
        elif NET_STATE.get("inflight") and quiet >= 15:
            second = f"жду ответа сервера {self._clock(quiet)}"
        elif quiet >= 60:
            second = f"нет активности {self._clock(quiet)}, похоже на зависание"
        return first + ("\n" + second if second else "")

    def queue_status_data(self, job, label):
        live = bool(job.get("pending")) or (
            getattr(self, "_queue_running", False) and self.__dict__.get("_queue_job") is job
        )
        return (*queue_status_parts(label, live), live)

    def refresh_queue(self):
        self.queue_table.setWordWrap(False)
        if not isinstance(self.queue_table.itemDelegateForColumn(1), QueueStatusDelegate):
            self.queue_table.setItemDelegateForColumn(1, QueueStatusDelegate(self.queue_table))
        self.queue_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        if not isinstance(self.queue_table.itemDelegateForColumn(2), QueueBarDelegate):
            self.queue_table.setItemDelegateForColumn(2, QueueBarDelegate(self.queue_table))
        self.queue_table.verticalHeader().setDefaultSectionSize(52)
        for old in range(self.queue_table.rowCount()):
            for col in range(max(1, self.queue_table.columnCount())):
                self.queue_table.removeCellWidget(old, col)
        self.queue_table.setRowCount(len(self._queue))
        for row, job in enumerate(self._queue):
            name = QTableWidgetItem(job["name"])
            name.setData(Qt.ItemDataRole.UserRole, job["path"])
            name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            detail = job.get("detail") or job.get("status") or ""
            label = self.queue_live_label(job)
            status = QTableWidgetItem(label)
            status.setFlags(status.flags() & ~Qt.ItemFlag.ItemIsEditable)
            status.setToolTip(detail)
            status.setData(Qt.ItemDataRole.UserRole, detail)
            status.setData(QUEUE_STATUS_ROLE, self.queue_status_data(job, label))
            self.queue_table.setItem(row, 0, name)
            self.queue_table.setItem(row, 1, status)
            self.paint_queue_bar(row, job)
        waiting = sum(1 for job in self._queue if job["status"] == "ждёт")
        self.queue_label.setText(self.queue_caption())
        self.queue_bar.setMaximum(max(1, len(self._queue)))

    def add_queue_folder(self, folder=""):
        if not isinstance(folder, str) or not folder:
            folder = QFileDialog.getExistingDirectory(self, "Папка в очередь")
        if not folder:
            return
        folder = str(Path(folder).resolve())
        if any(job["path"] == folder for job in self._queue):
            return
        self._queue.append({"path": folder, "name": Path(folder).name, "status": "ждёт"})
        self.refresh_queue()
        self.tabs.setCurrentWidget(self.queue_page)

    def remove_queue_rows(self):
        rows = sorted({item.row() for item in self.queue_table.selectedItems()}, reverse=True)
        for row in rows:
            if not (0 <= row < len(self._queue)):
                continue
            job = self._queue[row]
            if job is getattr(self, "_queue_job", None) or job.get("pending") or job.get("status") == "теги":
                self._cancel_job(job)
            del self._queue[row]
        self.refresh_queue()

    def show_queue_detail(self, row):
        if not (0 <= row < len(self._queue)):
            return
        job = self._queue[row]
        raw = (job.get("detail") or job.get("status") or "").strip() or "Пока пусто"
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        summary = lines[0] if lines else raw
        notes = []
        for line in lines[1:]:
            title, body = line.split(": ", 1) if ": " in line else ("", line)
            notes.append((title.strip(), body.strip()))

        def tone(text):
            low = text.casefold()
            if any(word in low for word in ("не записал", "не определил", "не скачан", "не скачал", "ошибк", "не запустился", "внимание")):
                return "bad"
            if any(word in low for word in ("проверь", "огранич", "вдвое", "пропуск", "нет такой страниц", "нет на genius", "ничего не нашёл")):
                return "warn"  # not found: something to fix by hand; an instrumental with no lyrics stays blue
            return "info"

        palette = {
            "ok": ("#3fbf6e", "#16301f", "check"),
            "warn": ("#e0a83a", "#33280f", "bang"),
            "bad": ("#e5534b", "#3a1715", "cross"),
            "info": ("#6b9bd1", "#18263a", "info"),
            "busy": ("#e0a83a", "#33280f", "clock"),
        }
        status = str(job.get("status") or "")
        tones = [tone(title + " " + body) for title, body in notes]
        running = (
            job.get("pending")
            or status in ("ждёт", "теги")
            or (job is getattr(self, "_queue_job", None) and getattr(self, "_queue_running", False))
        )
        if running:
            head = "busy"  # still working: a clock, not an error cross
        elif not status.startswith("готово"):
            head = "bad"
        elif "bad" in tones or tone(summary) == "bad":
            head = "bad" if not status.startswith("готово") else "warn"
        elif notes:
            head = "warn"
        else:
            head = "ok"

        box = QDialog(self)
        box.setWindowTitle(job.get("name") or "Статус")
        box.setStyleSheet("QDialog { background: #141414; } QLabel { background: transparent; }")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(16)

        color, wash, mark = palette[head]
        badge = QLabel()
        badge.setFixedSize(44, 44)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(glyph_icon(mark, color, 22).pixmap(QSize(22, 22)))  # drawn, so it sits dead center
        badge.setStyleSheet(f"QLabel {{ background: {wash}; border-radius: 22px; }}")
        done_count = ""
        dj_head = re.match(r"DJ mode:.*?(\d+)\s+из\s+(\d+)", summary)
        if dj_head:
            done_count = f"{dj_head.group(1)} из {dj_head.group(2)} треков"
            summary = "DJ mode"
        heading = QLabel(summary)
        heading.setWordWrap(True)
        heading.setStyleSheet("QLabel { color: #ffffff; font-size: 18px; font-weight: 600; }")
        album = QLabel(job.get("name") or "")
        album.setStyleSheet("QLabel { color: #8a8a8a; font-size: 13px; }")
        facts = []
        took = job.get("_took")
        if done_count:
            facts.append(done_count)
        if took and status.startswith("готово"):
            facts.append("заняло " + self._clock(took))
        if notes:
            count = len(notes)
            word = "замечание" if count % 10 == 1 and count % 100 != 11 else (
                "замечания" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else "замечаний")
            facts.append(f"{count} {word}")
        meta = QLabel("  ·  ".join([album.text()] + facts) if album.text() else "  ·  ".join(facts))
        meta.setStyleSheet("QLabel { color: #8a8a8a; font-size: 13px; }")
        texts = QVBoxLayout()
        texts.setSpacing(4)
        texts.addWidget(heading)
        if meta.text():
            texts.addWidget(meta)
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(texts, 1)
        outer.addLayout(top)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("QFrame { background: #262626; border: none; }")
        outer.addWidget(line)

        holder = QWidget()
        holder.setStyleSheet("QWidget { background: transparent; }")
        cards = QVBoxLayout(holder)
        cards.setContentsMargins(0, 0, 6, 0)
        cards.setSpacing(8)
        if not notes and head == "ok":
            calm = QLabel("Замечаний нет, всё записалось.")
            calm.setStyleSheet("QLabel { color: #8a8a8a; font-size: 14px; padding: 6px 2px; }")
            cards.addWidget(calm)
        line.setVisible(bool(notes) or head == "ok")
        for (title, body), kind in zip(notes, tones):
            accent = palette[kind][0]
            card = QFrame()
            card.setObjectName("noteCard")
            card.setStyleSheet(
                "QFrame#noteCard { background: #1d1d1d; border: 1px solid #2a2a2a; border-radius: 10px; }"
            )
            row_layout = QHBoxLayout(card)
            row_layout.setContentsMargins(14, 0, 14, 0)
            row_layout.setSpacing(12)
            dot = QLabel()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"QLabel {{ background: {accent}; border-radius: 4px; }}")
            row_layout.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
            words = QVBoxLayout()
            words.setContentsMargins(0, 10, 0, 10)
            words.setSpacing(3)
            if title:
                name = QLabel(title)
                name.setStyleSheet("QLabel { color: #9a9a9a; font-size: 12px; }")
                name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                words.addWidget(name)
            text = QLabel(body)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            text.setStyleSheet("QLabel { color: #f1f1f1; font-size: 14px; }")
            words.addWidget(text)
            row_layout.addLayout(words, 1)
            cards.addWidget(card)
        cards.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(holder)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }"
            "QScrollBar::handle:vertical { background: #3a3a3a; border-radius: 4px; min-height: 24px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )
        outer.addWidget(scroll, 1)

        close = QPushButton("Закрыть")
        close.setFixedSize(140, 36)
        close.setDefault(True)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(box.accept)
        style_button(close, "primary")
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(close)
        outer.addLayout(buttons)
        box.resize(640, min(620, 190 + 76 * len(notes)) if notes else 230)
        box.exec()

    def open_queue_row(self, item):
        if item.column() == 1:
            self.show_queue_detail(item.row())
            return
        cell = self.queue_table.item(item.row(), 0)
        folder = cell.data(Qt.ItemDataRole.UserRole) if cell else ""
        if not folder or not self.confirm_switch():
            return
        if self.load_folder(folder):
            self.tabs.setCurrentWidget(self.tags_page)

    def _note_download(self, job, text):
        if QThread.currentThread() is not QApplication.instance().thread():
            self.queue_note.emit(job, text or "")
            return
        text = text or ""
        pct = None
        if chr(31) in text:
            text, raw_percent = text.rsplit(chr(31), 1)
            try:
                pct = max(0, min(100, int(raw_percent)))
            except ValueError:
                pct = None
        text = text.strip()
        low = text.lower()
        if low.startswith("качаю ") or low.startswith("скачано "):
            rest = text.split(" ", 1)[1].strip() if " " in text else ""
            shown = None
            parts = rest.split(" ", 1)
            if parts and "/" in parts[0]:
                left, right = parts[0].split("/", 1)
                if left.isdigit() and right.isdigit() and int(right) > 1:
                    shown = (int(left), int(right))
                    rest = parts[1].strip() if len(parts) > 1 else ""
            # a single track names the row; in a playlist "rest" is just the current track
            if rest and not shown and (not job.get("name") or job.get("name") in {"Скачивание", "download"}):
                job["name"] = rest
            if shown:
                done = shown[0] - 1 + ((pct or 0) / 100.0)
                self.queue_stage(job, "Скачивание", done, shown[1], label_total=shown[1])
            else:
                self.queue_stage(job, "Скачивание", 100 if low.startswith("скачано") else (pct or 0), 100, label_total=0)
            return
        if low.startswith("нарезка ") or low.startswith("сборка "):
            bits = text.split()
            stage = "Нарезка" if low.startswith("нарезка") else "Сборка"
            if len(bits) >= 2 and "/" in bits[1]:
                cur, tot = bits[1].split("/", 1)
                if cur.isdigit() and tot.isdigit():
                    self.queue_stage(job, stage, int(cur), int(tot))
                    return
        if low.startswith("папка "):
            folder_name = text.split(" ", 1)[1].strip()
            if folder_name and folder_name != "download":
                job["name"] = folder_name
            return
        if low.startswith("смотрю"):
            self.queue_stage(job, "Скачивание", 0, 100, label_total=0)
            return
        if text:
            job["detail"] = text
            if low.startswith("внимание"):
                job["_download_note"] = text
        self.paint_queue_row(job)

    def dj_finish(self, job):
        """DJ mode after the normal lookup: key (Camelot) and BPM from the sound, Deezer as a second
        opinion on tempo, then only title, artist, cover, key and BPM stay in the files."""
        folder = Path(job.get("path") or "")
        if not folder.is_dir():
            return ""
        paths = sorted(item for item in folder.iterdir() if item.is_file() and item.suffix.lower() in AUDIO_SUFFIXES)
        if job.get("dj_only"):
            wanted = set(job["dj_only"])
            paths = [item for item in paths if item.name in wanted]
        keep_tags = bool(job.get("dj_keep_tags"))
        notes = []
        done = 0
        names = {}
        numbers = {}
        known_source = load_source_meta(folder)
        square_cover = {}
        genres = {}
        albums = {}
        for path in paths:
            title = artist = ""
            try:
                audio = MutagenFile(str(path), easy=True)
                if audio is not None:
                    title = str((audio.get("title") or [""])[0]).strip()
                    artist = str((audio.get("artist") or [""])[0]).strip()
                    genres[path] = str((audio.get("genre") or [""])[0]).strip()
                    album = str((audio.get("album") or [""])[0]).strip()
                    owner = str((audio.get("albumartist") or [""])[0]).strip() or main_credit(artist)
                    if album:
                        albums[path] = (album.casefold(), owner.casefold())
            except Exception:
                pass
            # a download carries the uploader's name as the artist: that name as a genre is no genre, also
            # when the real artist read below is someone else
            genre_words = set(words(genres.get(path, ""), drop_years=True))
            if not keep_tags and genre_words and genre_words <= set(words(artist, drop_years=True)):
                genres[path] = ""
            if not title:
                file_artist, file_title = split_filename(path.stem)
                title = clean_title(file_title) or file_title
                artist = artist or file_artist
            elif not job.get("tag_after") and " - " in title:
                # no lookup ran: "Artist - Title" from the upload name beats the uploader's channel name
                split_artist, split_title = split_filename(title)
                if split_artist and split_title:
                    artist, title = split_artist, split_title
            looked_up = job.get("tag_after") and not job.get("_dj_skip_lookup") and path.name in (job.get("rows") or [])
            entry = known_source.get(path.stem) or {}
            if entry.get("track") and not looked_up:
                title, artist = source_title_artist(entry)
                square_cover[path] = True
            names[path] = (artist, title)
            # track number: place in the downloaded playlist/album first, else what the lookup wrote
            number, total = entry.get("number") or 0, entry.get("total") or 0
            if not number:
                try:
                    raw = str(((MutagenFile(str(path), easy=True) or {}).get("tracknumber") or [""])[0])
                    number, total = (int(part) if part.strip().isdigit() else 0 for part in (raw.split("/") + ["0"])[:2])
                except Exception:
                    number, total = 0, 0
            numbers[path] = (number, total)
        self.queue_mark("DJ", 0, 0)

        def mark(done_now, total):  # worker thread: only touch the job dict, the queue timer repaints
            job["status"] = f"DJ {done_now}/{total}"
            job["percent"] = max(int(job.get("percent") or 0), 90 + int(10 * done_now / max(1, total)))

        def work():
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=4) as pool:
                second = pool.map(lambda p: deezer_bpm(*names[p]), paths)
                # files that are already here keep their own genre: only an empty one is looked up
                kinds = pool.map(
                    lambda p: "" if keep_tags and genres.get(p) else dj_genre(*names[p], genres.get(p, "")), paths
                )
                found_all = analyze_many(paths, mark)
                return found_all, dict(zip(paths, list(second))), dict(zip(paths, list(kinds)))

        try:
            found_all, deezer_all, genre_all = off_ui(work)
        except Exception as exc:
            return f"DJ mode: анализ не запустился ({exc})"
        # a genre already in a file that is kept still counts as that track's vote
        genre_all = album_genres(
            albums, {p: genre_all.get(p) or (genres.get(p, "") if keep_tags else "") for p in paths}
        )
        for path in paths:
            if getattr(self, "_queue_cancel_current", False) or getattr(self, "_queue_stop", False):
                break
            artist, title = names[path]
            found = found_all.get(str(path)) or {}
            if found.get("error"):
                notes.append(f"{path.name}: тональность и BPM не определил ({found['error']})")
            other = deezer_all.get(path) or 0.0
            ours = float(found.get("bpm") or 0.0)
            if other and bpm_disagrees(ours, other):
                if bpm_disagrees(ours * 2, other) and bpm_disagrees(ours / 2, other):
                    notes.append(f"{path.name}: BPM по звуку {ours:.0f}, Deezer {other:.0f}, проверь в Rekordbox")
                else:
                    notes.append(f"{path.name}: BPM {ours:.0f}, Deezer пишет {other:.0f} (вдвое), проверь сетку")
            try:
                if keep_tags:
                    write_key_bpm(path, found.get("camelot") or "", ours, genre=genre_all.get(path) or "")
                else:
                    write_dj_tags(path, title, artist, found.get("camelot") or "", ours, square_cover.get(path, False),
                                  *numbers.get(path, (0, 0)), genre=genre_all.get(path) or "")
                done += 1
            except Exception as exc:
                notes.append(f"{path.name}: DJ-теги не записались ({exc})")
        try:
            self.load_folder(str(folder))
        except Exception:
            pass
        head = f"DJ mode: тональность (Camelot) и BPM записаны в {done} из {len(paths)}."
        return head + ("\n" + "\n".join(notes) if notes else "")

    def enqueue_download(self, url, folder, quality, split_mix, tag_after, dj_mode=False, mode=""):
        job = {
            "path": "",
            "name": "Скачивание",
            "status": "качаю",
            "pending": True,
            "tag_after": bool(tag_after),
            "dj": bool(dj_mode),
            "tag_mode": mode if mode in ("album", "playlist") else "",
            "_mode_mark": mode,
            "_since": time.time(),  # the clock runs from the moment "Скачать" is pressed
            "_from_download": True,
        }
        self.ensure_queue_timer()
        self._queue.append(job)
        self.refresh_queue()
        if getattr(self, "tabs", None):
            self.tabs.setCurrentWidget(self.queue_page)
        worker = DownloadThread(url, folder, quality, split_mix)
        job["worker"] = worker
        if not hasattr(self, "_downloads"):
            self._downloads = []
        worker.fragments = 1 if any(item.isRunning() for item in self._downloads) else 4
        self._downloads.append(worker)

        def finish(worker=worker):
            self._downloads = [item for item in self._downloads if item is not worker]

        def on_fail(message, job=job):
            job["pending"] = False
            text = message or "не скачалось"
            job["status"] = "стоп" if "останов" in text.casefold() else text
            job["detail"] = text
            finish()
            self.refresh_queue()

        def on_ok(result, job=job, worker=worker):
            if getattr(worker, "cancel", False):
                worker.discard()
                job["pending"] = False
                job["status"] = "стоп"
                finish()
                self.refresh_queue()
                return
            plan = worker.plan
            final = plan.get("final")
            replace_note = ""
            if final:
                result, replace_note = finish_replacement(plan, self.replace_block_reason(final, plan))
            release_claims(plan)
            job["pending"] = False
            if not result:
                # the new tracks could not leave the temporary folder: the row says where they are
                job["name"] = Path(final).name
                job["status"] = job["detail"] = replace_note
                finish()
                self.refresh_queue()
                return
            job["path"] = result
            job["name"] = Path(result).name or job["name"]
            if replace_note:
                job["_replace_note"] = replace_note
            elif final:
                self.reload_replaced(result)
            remember_folder_mode(result, job.get("_mode_mark") or "")
            if not (job.get("tag_after") or job.get("dj")):
                # only the download was asked for: the job ends here, so the queue never looks up its tags
                note = job.get("_download_note") or ""
                job["status"] = "готово, есть пропуски" if note else "готово"
                extra = job.pop("_replace_note", "")
                job["detail"] = "\n\n".join(item for item in (note, extra) if item) or "Скачано, теги не искал"
                job["percent"] = 100
                job["_took"] = time.time() - float(job.get("_since") or time.time())
                job.pop("_from_download", None)
                finish()
                self.refresh_queue()
                return
            job["status"] = "ждёт"
            job["_wait_from"] = time.time()  # the clock pauses while the job waits its turn
            if job.get("dj") and job.get("tag_after"):
                # DJ mode is about speed: tracks YouTube Music already names cleanly skip the web lookup
                known = {stem for stem, entry in load_source_meta(Path(result)).items() if entry.get("track")}
                messy = sorted(
                    item.name for item in Path(result).iterdir()
                    if item.is_file() and item.suffix.lower() in AUDIO_SUFFIXES and item.stem not in known
                )
                job["_dj_known"] = sorted(known)
                if not messy:
                    job["_dj_skip_lookup"] = True
                else:
                    job["rows"] = messy
            finish()
            self.refresh_queue()
            if not self._queue_running and not getattr(self, "_lookup_busy", False):
                try:
                    self.start_queue()
                except Exception as exc:
                    job["status"] = str(exc)
                    self.refresh_queue()

        worker.progress.connect(lambda text, job=job: self.queue_note.emit(job, text))
        worker.folder_exists.connect(lambda path, job=job, worker=worker: self.queue_call.emit(
            lambda path=path, job=job, worker=worker: self._ask_about_folder(job, worker, path)))
        worker.failed.connect(lambda message, job=job: self.queue_call.emit(lambda message=message, job=job: on_fail(message)))
        worker.finished_ok.connect(lambda result, job=job, worker=worker: self.queue_call.emit(lambda result=result, job=job, worker=worker: on_ok(result)))
        worker.start()

    def _ask_about_folder(self, job, worker, path):
        if worker.cancel:
            return
        job["name"] = Path(path).name
        job["status"] = "Папка уже есть, жду ответ"
        self.refresh_queue()
        self._questions.append((job, worker, path))
        self._next_question()

    def _next_question(self):
        if self._question is not None:
            return
        while self._questions:
            job, worker, path = self._questions.pop(0)
            if worker.cancel:
                continue
            box = ExistingFolderDialog(self, path, self.replace_block_reason(path, worker.plan))

            def answered(_result, job=job, worker=worker, box=box):
                self._question = None
                if not worker.cancel and box.choice != "cancel":
                    job["status"] = "качаю"
                    self.refresh_queue()
                worker.answer(box.choice)
                box.deleteLater()
                QTimer.singleShot(0, self._next_question)

            self._question = (box, worker)
            box.finished.connect(answered)
            box.open()  # not exec(): the queue and the other downloads go on
            return

    def replace_block_reason(self, folder, plan):
        """Why the folder cannot be replaced right now, or "". Asked when the question is shown and again
        just before the replacement: a download takes long enough for anything to change."""
        if folder_taken(folder, plan):
            return "в эту папку качается другая задача"
        job = self.__dict__.get("_queue_job")
        if self._queue_running and isinstance(job, dict) and job.get("path"):
            if is_inside(job["path"], folder) or is_inside(folder, job["path"]):
                return "эту папку сейчас обрабатывает очередь"
        panel = getattr(self, "_extended_panel", None)
        unsaved = "в этой папке есть несохранённые правки на вкладке «Теги»"
        if panel is not None and panel.dirty and is_inside(panel.path, folder):
            return unsaved
        if any(is_inside(path, folder) for path in self.file_paths):
            if self.save_action.isEnabled() or self.table.state() == QAbstractItemView.State.EditingState:
                return unsaved
            if getattr(self, "_lookup_busy", False) and not self._queue_running:
                return "для этой папки сейчас идёт поиск"
        return ""

    def reload_replaced(self, folder):
        """The replaced folder is open on «Теги»: read the new files."""
        panel = getattr(self, "_extended_panel", None)
        if panel is not None and panel.isVisible() and is_inside(panel.path, folder):
            panel.close()
        opened = getattr(self, "_open_folder", "")
        if opened and any(is_inside(path, folder) for path in self.file_paths):
            self.load_folder(opened, quiet_empty=True)

    def _stop_downloads_on_quit(self):
        """Quitting: stop the downloads, so no thread waits for an answer and no half-made replacement stays."""
        workers = list(getattr(self, "_downloads", []))
        for worker in workers:
            worker.cancel = True
        deadline = time.time() + 3
        for worker in workers:
            worker.wait(max(0, int((deadline - time.time()) * 1000)))
        for worker in workers:
            if not worker.isRunning():
                worker.discard()

    def make_progress(self, label, cancel, minimum, maximum, parent=None):
        if getattr(self, "_queue_running", False):
            ghost = _QueueProgress(self, label, maximum)
            self._active_progress = ghost
            return ghost
        dialog = QProgressDialog(label, cancel, minimum, maximum, self)
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        self._active_progress = dialog
        return dialog

    def _cancel_job(self, job):
        worker = job.get("worker")
        if worker is not None:
            worker.cancel = True
            if self._question is not None and self._question[1] is worker:
                self._question[0].reject()
        if job is getattr(self, "_queue_job", None) or job.get("status") == "теги":
            self._queue_cancel_current = True
        if job.get("pending") or job is getattr(self, "_queue_job", None):
            job["status"] = "стоп"
            if job.get("pending"):
                job["pending"] = False
        self.refresh_queue()

    def stop_queue(self):
        job = getattr(self, "_queue_job", None)
        if job is not None:
            self._cancel_job(job)
            return
        for item in self._queue:
            if item.get("pending"):
                self._cancel_job(item)
                return
        self._queue_stop = True


    def ensure_queue_timer(self):
        if getattr(self, "_queue_timer", None) is None:
            self._queue_timer = QTimer(self)
            self._queue_timer.setInterval(200)
            self._queue_timer.timeout.connect(self._queue_tick)
            self._queue_timer.start()

    def start_queue(self):
        self._install_pulses()
        self.ensure_queue_timer()
        if QThread.currentThread() is not QApplication.instance().thread():
            self.queue_call.emit(self.start_queue)
            return
        if self._queue_running or getattr(self, "_lookup_busy", False):
            return
        if not self._queue:
            return
        if not self.confirm_switch():
            return
        self._queue_running = True
        self._queue_stop = False
        done = 0
        info_orig = QMessageBox.information
        warn_orig = QMessageBox.warning

        def swallow(*args, **kwargs):
            text = str(args[2]) if len(args) >= 3 else ""
            self._queue_last_note = text
            return QMessageBox.StandardButton.Ok

        QMessageBox.information = staticmethod(swallow)
        QMessageBox.warning = staticmethod(swallow)
        try:
            while not self._queue_stop:
                job = None
                for item in self._queue:
                    if item.get("pending") or not item.get("path"):
                        continue
                    if item["status"] == "ждёт":
                        job = item
                        break
                if job is None:
                    break
                self._queue_cancel_current = False
                self._queue_job = job
                self._queue_last_note = ""
                for key in ("_step_key", "_what", "_what_at", "_beat", "_took"):
                    job.pop(key, None)
                waited_from = job.pop("_wait_from", None)
                if not (job.pop("_from_download", False) and job.get("_since")):
                    job["_since"] = time.time()
                elif waited_from:
                    # downloaded, then waited for the job before it: that wait is not this job's time
                    job["_since"] = float(job["_since"]) + max(0.0, time.time() - float(waited_from))
                job["_step_at"] = time.time()
                job["_net0"] = int(NET_STATE.get("done") or 0)
                if "/" not in str(job.get("status") or ""):
                    job["status"] = "Подготовка"
                self.refresh_queue()
                self.queue_bar.setValue(done)
                self.tabs.setCurrentWidget(self.queue_page)
                QApplication.processEvents()
                if not self.load_folder(job["path"]):
                    job["status"] = "пусто"
                    self.refresh_queue()
                    continue
                loaded = self.file_paths[0].parent.resolve() if self.file_paths else None
                wanted = Path(job.get('path') or '').resolve() if job.get('path') else None
                if loaded != wanted:
                    job['status'] = 'не та папка'
                    job['detail'] = str(loaded) + ' вместо ' + str(wanted)
                    self.refresh_queue()
                    continue
                self._queue_only = job.get("rows") or None
                self._dj_job = bool(job.get("dj"))
                self._tag_mode = job.get("tag_mode") or ""
                try:
                    if not (job.get("dj") and (not job.get("tag_after") or job.get("_dj_skip_lookup"))):
                        self.lookup_selected(True)
                    if job.get("dj") and not getattr(self, "_queue_cancel_current", False):
                        job["_dj_note"] = self.dj_finish(job)
                except Exception as exc:
                    job["status"] = str(exc)
                    job["detail"] = __import__("traceback").format_exc()
                    self._queue_job = None
                    self._queue_cancel_current = False
                    self._dj_job = False
                    self.refresh_queue()
                    continue
                finally:
                    self._dj_job = False
                    self._tag_mode = ""
                if getattr(self, "_queue_cancel_current", False):
                    job["status"] = "стоп"
                    job["detail"] = getattr(self, "_queue_last_note", "") or "стоп"
                    self._queue_cancel_current = False
                else:
                    note = getattr(self, "_queue_last_note", "")
                    limited = THROTTLE_STATE["at"] >= float(job.get("_since") or 0)
                    if limited:
                        note = (
                            "Genius ограничивал запросы (слишком много поисков подряд), "
                            "часть треков могла не найтись. Запусти поиск ещё раз минут через 30.\n\n"
                            + (note or "")
                        )
                    if job.get("_dj_note"):
                        note = job["_dj_note"] + ("\n\n" + note if note else "")
                    if job.get("_download_note"):
                        note = job["_download_note"] + "\n\n" + (note or "")
                    skipped = limited or any(word in note.casefold() for word in ("пропуск", "нет ", "не скачаны"))
                    extra = job.pop("_replace_note", "")  # what happened to the old folder, not a skipped track
                    if extra:
                        note = extra + ("\n\n" + note if note else "")
                    job["detail"] = note or job.get("status") or ""
                    job["status"] = "готово, есть пропуски" if skipped else "готово"
                job["_took"] = time.time() - float(job.get("_since") or time.time())
                self._queue_job = None
                done += 1
                self.queue_bar.setValue(done)
                self.refresh_queue()
                QApplication.processEvents()
            if self._queue_stop:
                for item in self._queue:
                    if item["status"] == "ждёт":
                        item["status"] = "стоп"
        finally:
            QMessageBox.information = info_orig
            QMessageBox.warning = warn_orig
            self._queue_running = False
            self.refresh_queue()
            self.tabs.setCurrentWidget(self.queue_page)

    def _queue_tick(self):
        if getattr(self, "_marking", False) or getattr(self, "_queue_ticking", False):
            return
        self._queue_ticking = True
        try:
            for row, _job in enumerate(list(getattr(self, "_queue", []) or [])):
                try:
                    self.paint_queue_row(row)
                except Exception:
                    pass
            if any(item.get("pending") for item in getattr(self, "_queue", []) or []) or getattr(self, "_queue_running", False):
                self.queue_table.viewport().update()  # the working dot pulses
        finally:
            self._queue_ticking = False

    def _install_pulses(self):
        if getattr(self, "_pulses_on", False):
            return
        self._pulses_on = True
        mapping = (
            ("pick_match", "Теги"),
            ("mix_web_match", "Теги"),
            ("apply_lookup", "Теги"),
            ("store_lyrics", "Текст"),
            ("mix_song_year", "Год"),
        )
        for name, stage in mapping:
            raw = getattr(self, name, None)
            if not callable(raw):
                continue
            def make(raw=raw, stage=stage):
                def wrapped(*args, **kwargs):
                    if getattr(self, "_pulse_depth", 0):
                        return raw(*args, **kwargs)
                    self._pulse_depth = 1
                    try:
                        # heartbeat only: the track counter comes from the loops' own queue_mark calls,
                        # a second counter here made the status jump and the bar stall
                        job = self.__dict__.get("_queue_job")
                        if isinstance(job, dict):
                            job["_beat"] = time.time()
                            QApplication.processEvents()
                        return raw(*args, **kwargs)
                    finally:
                        self._pulse_depth = 0
                return wrapped
            setattr(self, name, make())

    def queue_mark(self, stage, current, total, job=None):
        if not isinstance(job, dict):
            job = self.__dict__.get("_queue_job")
        if not isinstance(job, dict):
            return
        try:
            current = int(current)
            total = int(total)
        except (TypeError, ValueError):
            return
        if total > 0:
            current = min(max(current, 1), total)
            job["status"] = f"{stage} {current}/{total}"
        elif current <= 0:
            job["status"] = stage
        else:
            job["status"] = f"{stage} {current}"
        step_key = job["status"]
        if job.get("_step_key") != step_key:
            job["_step_key"] = step_key
            job["_step_at"] = time.time()
        job.setdefault("_since", time.time())
        if total <= 0 and current <= 0:
            current, total = 0, 1
        slots = {
            "Подготовка": (70, 70),
            "Скачивание": (0, 35),
            "Нарезка": (35, 70),
            "Сборка": (35, 70),
            # in the order the mix lookup really runs them: tags, write, artist, lyrics, album, year, order
            "Теги": (70, 80),
            "Запись": (80, 84),
            "Артист": (84, 85),
            "Текст": (85, 93),
            "Альбом": (93, 94),
            "Год": (94, 98),
            "Обложки": (98, 100),
            "Порядок": (98, 100),
            "DJ": (90, 100),
        }
        left, right = slots.get(stage, (70, 100))
        whole = total or current
        percent = left + int((right - left) * current / whole)
        try:
            previous = int(job.get("percent") or 0)
        except (TypeError, ValueError):
            previous = 0
        job["percent"] = max(previous, min(100, percent))
        try:
            self.paint_queue_row(self._queue.index(job))
        except Exception:
            pass
