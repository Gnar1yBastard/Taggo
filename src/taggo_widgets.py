"""Dialogs, queue delegates and the download thread."""

import os
import re
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import pyqtSignal, QEvent, QPoint, QPointF, QRectF, Qt, QThread, QTimer
from PyQt6.QtGui import QFont, QFontMetricsF, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from mutagen import File as MutagenFile
from mutagen.id3 import ID3
from mutagen.mp4 import MP4

import updater
from taggo_base import (
    accent_color, app_settings, glyph_icon, make_icon, MP4_SUFFIXES, RoundedMask, style_button,
    style_checkbox, style_combo, style_line_edit, tinted_icon, tool_path,
)
from taggo_text import (
    split_slash,
)
from taggo_media import (
    discard_replacement, download_url, fresh_ytdlp, loader_may_be_stale, release_claims, strip_junk_tags,
    switch_ytdlp,
)
from taggo_tags import (
    canonical_field, frame_text, KNOWN_TAG_FIELDS, read_extended, TAG_MODE_KEYS, write_extended,
)


class FieldEditDialog(QDialog):
    def __init__(self, parent=None, name="", value=""):
        super().__init__(parent)
        self.setWindowTitle("Поле тега")
        self.resize(520, 360)
        self.name_box = style_combo(QComboBox())
        self.name_box.setEditable(True)
        self.name_box.addItems(KNOWN_TAG_FIELDS)
        if name:
            self.name_box.setCurrentText(name)
        else:
            self.name_box.setCurrentIndex(-1)
            if self.name_box.lineEdit() is not None:
                self.name_box.lineEdit().setPlaceholderText("Имя поля")
        self.value_edit = QPlainTextEdit()
        self.value_edit.setPlainText(value)
        self.value_edit.setPlaceholderText("Значение")
        ok = QPushButton("OK")
        cancel = QPushButton("Отмена")
        style_button(ok, "primary")
        style_button(cancel)
        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(ok)
        buttons.addWidget(cancel)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Поле"))
        layout.addWidget(self.name_box)
        layout.addWidget(QLabel("Значение"))
        layout.addWidget(self.value_edit, 1)
        layout.addLayout(buttons)

    def result_pair(self):
        return self.name_box.currentText().strip(), self.value_edit.toPlainText()


class ExtendedTagsDialog(QDialog):
    """Stays open next to the track list and shows the tags of whatever track is selected there."""

    def __init__(self, path: Path, parent=None, on_saved=None):
        super().__init__(parent)
        self.path = path
        self.saved = False
        self.dirty = False
        self.on_saved = on_saved
        if sys.platform == "darwin":
            # floats above the main window, does not hide behind it. Not on Windows: there a tool window
            # gets a tiny title bar with a tiny close button, and a dialog with a parent already stays above it
            self.setWindowFlag(Qt.WindowType.Tool, True)
        self.resize(720, 520)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Поле", "Значение"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemDoubleClicked.connect(self.edit_current)
        self.table.installEventFilter(self)
        add_button = QPushButton("Добавить")
        remove_button = QPushButton("Удалить")
        save_button = QPushButton("Сохранить")
        close_button = QPushButton("Закрыть")
        style_button(add_button)
        style_button(remove_button, "danger", make_icon("trash"))
        style_button(save_button, "primary")
        style_button(close_button)
        add_button.clicked.connect(self.add_field)
        remove_button.clicked.connect(self.remove_rows)
        save_button.clicked.connect(self.save_rows)
        close_button.clicked.connect(self.close)
        self.save_button = save_button
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("QLabel { color: #e0a83a; font-size: 12px; }")
        self.note.hide()
        buttons = QHBoxLayout()
        buttons.addWidget(add_button)
        buttons.addWidget(remove_button)
        buttons.addStretch()
        buttons.addWidget(save_button)
        buttons.addWidget(close_button)
        layout = QVBoxLayout(self)
        self.help = HelpBadge(
            "Двойной клик по строке правит поле. Окно можно не закрывать: "
            "выбери другой трек в списке или листай стрелками, тут сразу покажутся его теги."
        )
        top = QHBoxLayout()
        caption = QLabel("Все текстовые теги файла")
        caption.setStyleSheet("QLabel { color: #9a9a9a; font-size: 12px; }")
        top.addWidget(caption)
        top.addStretch()
        top.addWidget(self.help)
        layout.addLayout(top)
        layout.addWidget(self.table)
        layout.addWidget(self.note)
        layout.addLayout(buttons)
        self.show_path(path)

    def eventFilter(self, obj, event):
        # up/down in this window move through the main track list, so the arrows work wherever focus is
        if obj is self.table and event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            main = self.parent()
            table = getattr(main, "table", None)
            if table is not None and table.rowCount():
                step = -1 if event.key() == Qt.Key.Key_Up else 1
                row = max(0, min(table.rowCount() - 1, table.currentRow() + step))
                table.selectRow(row)
                table.scrollToItem(table.item(row, 0) or table.item(row, 1))
                return True
        return super().eventFilter(obj, event)

    def show_path(self, path: Path, locked_reason=""):
        """Switch to another track; asks first if this one has unsaved field changes."""
        if self.dirty and path != self.path:
            answer = QMessageBox.question(
                self,
                "Несохранённые поля",
                f"В «{self.path.name}» есть несохранённые правки. Сохранить?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard,
            )
            if answer == QMessageBox.StandardButton.Save:
                self.save_rows()
        self.path = path
        self.dirty = False
        self.setWindowTitle(f"Расширенные теги — {path.name}")
        try:
            if not locked_reason:
                strip_junk_tags(path)
            self.load_rows(read_extended(path))
        except Exception as exc:
            self.table.setRowCount(0)
            locked_reason = locked_reason or f"Не смог прочитать теги: {exc}"
        self.save_button.setEnabled(not locked_reason)
        self.note.setText(locked_reason)
        self.note.setVisible(bool(locked_reason))

    def load_rows(self, pairs):
        self.table.setRowCount(0)
        for name, value in pairs:
            self.add_row(name, value)

    def add_row(self, name="FIELD", value=""):
        if not isinstance(name, str):
            name, value = "FIELD", ""
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.set_row(row, name, value)

    def set_row(self, row, name, value):
        name_item = QTableWidgetItem(name)
        shown = value.replace("\n", " ⏎ ")
        if len(shown) > 180:
            shown = shown[:180] + "…"
        value_item = QTableWidgetItem(shown)
        value_item.setData(Qt.ItemDataRole.UserRole, value)
        value_item.setToolTip(value)
        self.table.setItem(row, 0, name_item)
        self.table.setItem(row, 1, value_item)

    def row_value(self, row):
        item = self.table.item(row, 1)
        if item is None:
            return ""
        stored = item.data(Qt.ItemDataRole.UserRole)
        return stored if isinstance(stored, str) else item.text()

    def remove_rows(self):
        rows = sorted({item.row() for item in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            QMessageBox.information(self, "Нет поля", "Выбери тег, который надо удалить.")
            return
        question = "Удалить выбранные поля?" if len(rows) > 1 else "Удалить это поле?"
        answer = QMessageBox.question(
            self,
            "Удалить тег",
            question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        for row in rows:
            self.table.removeRow(row)
        self.dirty = True

    def add_field(self):
        dialog = FieldEditDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, value = dialog.result_pair()
        if name:
            self.add_row(name, value)
            self.dirty = True

    def edit_current(self, item=None):
        row = item.row() if item is not None else -1
        if row < 0:
            selected = self.table.selectedIndexes()
            if not selected:
                return
            row = selected[0].row()
        name_item = self.table.item(row, 0)
        name = name_item.text().strip() if name_item else ""
        if canonical_field(name) == "COVER":
            QMessageBox.information(self, "Обложка", "Обложку здесь не правят. Удали строку COVER и сохрани, чтобы её убрать.")
            return
        dialog = FieldEditDialog(self, name, self.row_value(row))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_name, new_value = dialog.result_pair()
        if new_name:
            self.set_row(row, new_name, new_value)
            self.dirty = True

    def pairs(self):
        found = []
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, 0)
            name = name_item.text().strip() if name_item else ""
            if name:
                found.append((name, self.row_value(row)))
        return found

    def save_rows(self):
        try:
            write_extended(self.path, self.pairs())
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка", str(exc))
            return
        self.saved = True
        self.dirty = False
        if self.on_saved is not None:
            self.on_saved(self.path)
        self.load_rows(read_extended(self.path))
        self.note.setText("Сохранено")
        self.note.setStyleSheet("QLabel { color: #3fbf6e; font-size: 12px; }")
        self.note.show()
        QTimer.singleShot(1800, self._clear_saved_note)

    def _clear_saved_note(self):
        if self.note.text() == "Сохранено":
            self.note.hide()
            self.note.setStyleSheet("QLabel { color: #e0a83a; font-size: 12px; }")

    def closeEvent(self, event):
        if self.dirty:
            answer = QMessageBox.question(
                self,
                "Несохранённые поля",
                f"В «{self.path.name}» есть несохранённые правки. Сохранить?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.StandardButton.Save:
                self.save_rows()
        self.dirty = False
        super().closeEvent(event)


class LookupDialog(QDialog):
    def __init__(self, results, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Найденные теги")
        self.resize(760, 420)
        self.results = results
        self.with_cover = False
        self.list = QListWidget()
        for result in results:
            year = f" ({result['year']})" if result["year"] else ""
            album = result["album"] or "без альбома"
            self.list.addItem(
                f"{result['source']}: {result['artist']} — {result['title']} — {album}{year}"
            )
        self.list.setCurrentRow(0)
        tags_button = QPushButton("Подставить теги")
        cover_button = QPushButton("Теги и обложка")
        cancel_button = QPushButton("Отмена")
        style_button(tags_button)
        style_button(cover_button, "primary")
        style_button(cancel_button)
        tags_button.clicked.connect(self.accept_tags)
        cover_button.clicked.connect(self.accept_cover)
        cancel_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(tags_button)
        buttons.addWidget(cover_button)
        buttons.addWidget(cancel_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.list)
        layout.addLayout(buttons)

    def accept_tags(self):
        self.with_cover = False
        self.accept()

    def accept_cover(self):
        self.with_cover = True
        self.accept()

    def selected(self):
        row = self.list.currentRow()
        if row < 0:
            return None
        return self.results[row]


class _QueueProgress:
    def _stage_name(self, label):
        low = (label or "").casefold()
        if low.startswith("подготов"):
            return "Подготовка"
        if low.startswith("текст"):
            return "Текст"
        if low.startswith("год"):
            return "Год"
        if "облож" in low:
            return "Обложки"
        if "порядок" in low:
            return "Порядок"
        # side steps of the tag search that only mention an album or an artist
        if "треклист" in low or "жанр" in low or "каталог" in low or "фит" in low:
            return "Теги"
        # 'Альбомный артист микса' is the artist step, so check the artist before the album
        if "артист" in low or "исполн" in low:
            return "Артист"
        if "альбом" in low:
            return "Альбом"
        if "нарез" in low or low.startswith("режу"):
            return "Нарезка"
        if low.startswith("сбор"):
            return "Сборка"
        if low.startswith("записыва"):
            return "Запись"
        if low.startswith("скач"):
            return "Скачивание"
        return "Теги"

    def __init__(self, owner, label="", maximum=0):
        self.owner = owner
        self.job = getattr(owner, "_queue_job", None)
        self._maximum = maximum
        self.setLabelText(label)

    def setWindowModality(self, *_args):
        return None

    def setMinimumDuration(self, *_args):
        return None

    def wasCanceled(self):
        return bool(getattr(self.owner, "_queue_cancel_current", False))


    def setValue(self, value):
        try:
            current = int(value) + 1
        except (TypeError, ValueError):
            return None
        job = self.__dict__.get("bound_job")
        if not isinstance(job, dict):
            job = getattr(self.owner, "_queue_job", None)
        total = int(self.__dict__.get("_maximum") or 0)
        stage = self._stage_name(self.__dict__.get("_text") or "")
        self.owner.queue_mark(stage, current, total or current, job)
        return None

    def setMaximum(self, value):
        try:
            self._maximum = int(value)
        except (TypeError, ValueError):
            self._maximum = 0
        return None
    def maximum(self):
        return self._maximum

    def __getattr__(self, name):
        def _noop(*_args, **_kwargs):
            return None
        return _noop


    def setLabelText(self, text):
        self._text = text or ""
        job = self.__dict__.get("bound_job")
        if not isinstance(job, dict):
            job = getattr(self.owner, "_queue_job", None)
        if isinstance(job, dict):
            job["_what"] = self._text
            job["_what_at"] = time.time()
        stage = self._stage_name(self._text)
        if stage != self.__dict__.get("_stage"):
            # a new stage shows up at once; counting inside it is done by the loops' queue_mark
            self._stage = stage
            self.owner.queue_mark(stage, 0, 0, job)
        return None


def vinyl_pixmap(size, color):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(1.6)
    painter.setPen(pen)
    middle = size / 2
    for radius in (size / 2 - 1.5, size / 4.2):
        painter.drawEllipse(QPoint(int(middle), int(middle)), int(radius), int(radius))
    painter.setBrush(QColor(color))
    painter.drawEllipse(QPoint(int(middle), int(middle)), 1, 1)
    painter.end()
    return pix


class HelpBadge(QLabel):
    """Small "?" in a tile corner: shows what the mode does as soon as the mouse is over it."""

    def __init__(self, text, parent=None):
        super().__init__("?", parent)
        self.help_text = text
        self.setFixedSize(18, 18)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setStyleSheet(
            "QLabel { color: #9a9a9a; border: 1px solid #555555; border-radius: 9px;"
            " font-size: 11px; font-weight: 600; background: transparent; }"
            "QLabel:hover { color: #ffffff; border-color: #9a9a9a; }"
        )

    def enterEvent(self, event):
        popup = getattr(self, "_popup", None)
        if popup is None:
            popup = QFrame(self, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
            popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            RoundedMask(popup, 8)
            card = QFrame(popup)
            card.setObjectName("helpCard")
            card.setStyleSheet(
                "QFrame#helpCard { background: #2b2b2b; border: 1px solid #454545; border-radius: 8px; }"
                "QLabel { color: #ececec; font-size: 12px; background: transparent; border: none; }"
            )
            text = QLabel(self.help_text, card)
            text.setWordWrap(True)
            text.setFixedWidth(260)
            inner = QVBoxLayout(card)
            inner.setContentsMargins(12, 9, 12, 10)
            inner.addWidget(text)
            outer = QVBoxLayout(popup)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.addWidget(card)
            popup.adjustSize()
            self._popup = popup
        corner = self.mapToGlobal(QPoint(self.width(), self.height() + 6))
        popup.move(corner.x() - popup.width(), corner.y())
        popup.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        popup = getattr(self, "_popup", None)
        if popup is not None:
            try:
                popup.hide()
            except RuntimeError:  # already gone with the closed window
                self._popup = None
        super().leaveEvent(event)

    def hideEvent(self, event):
        popup = getattr(self, "_popup", None)
        if popup is not None:
            try:
                popup.hide()
            except RuntimeError:  # already gone with the closed window
                self._popup = None
        super().hideEvent(event)


class ModeTile(QFrame):
    """One download mode as a clickable card: icon, name, short line, "?" with the full explanation."""

    clicked = pyqtSignal()

    def __init__(self, icon_pixmap, title, subtitle, help_text, accent, parent=None, wash="#1f2a20", sub_on="#b9d4bb"):
        super().__init__(parent)
        self.accent = accent
        self.wash = wash  # "Очистить теги" is chosen in red, the search modes in the accent color
        self.sub_on = sub_on
        self.setObjectName("modeTile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(88)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)  # grows if a line wraps
        self.icon = QLabel()
        self.icon.setPixmap(icon_pixmap)
        self.icon.setFixedSize(22, 22)
        self.title = QLabel(title)
        self.subtitle = QLabel(subtitle)
        self.subtitle.setWordWrap(True)
        self.help = HelpBadge(help_text)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.icon)
        top.addStretch()
        top.addWidget(self.help, 0, Qt.AlignmentFlag.AlignTop)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 10, 10)
        layout.setSpacing(2)
        layout.addLayout(top)
        layout.addSpacing(4)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        self.set_selected(False)

    def set_selected(self, on):
        self.selected = bool(on)
        if on:
            frame = f"QFrame#modeTile {{ background: {self.wash}; border: 2px solid {self.accent}; border-radius: 10px; }}"
            title, sub = "#ffffff", self.sub_on
        else:
            frame = "QFrame#modeTile { background: #242424; border: 1px solid #3a3a3a; border-radius: 10px; }"
            title, sub = "#e6e6e6", "#8a8a8a"
        self.setStyleSheet(frame + "QFrame#modeTile:hover { border-color: %s; }" % self.accent)
        self.title.setStyleSheet(f"QLabel {{ color: {title}; font-size: 14px; font-weight: 600; background: transparent; border: none; }}")
        self.subtitle.setStyleSheet(f"QLabel {{ color: {sub}; font-size: 12px; background: transparent; border: none; }}")
        self.icon.setStyleSheet("QLabel { background: transparent; border: none; }")

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


ALBUM_HELP = ("Для альбома, EP или сборника. Сначала ищет весь альбом на Genius и берёт теги из его "
              "трек-листа: один альбом, исполнитель альбома, год, жанр и номера у всех треков, плюс обложка и текст песни.")


PLAYLIST_HELP = ("Для подборки разных треков. Каждый трек ищется сам по себе и получает теги своего альбома "
                 "или сингла: свой альбом, год, номер, обложку и текст песни. Общий альбом не навязывается.")

DOWNLOAD_MODES = (
    {
        "key": "album",
        "title": "Альбом",
        "subtitle": "один релиз целиком",
        "help": ALBUM_HELP,
    },
    {
        "key": "playlist",
        "title": "Плейлист",
        "subtitle": "каждый трек отдельно",
        "help": PLAYLIST_HELP,
    },
    {
        "key": "dj",
        "title": "DJ mode",
        "subtitle": "Camelot и BPM",
        "help": "Только то, что нужно диджею: название, артист, жанр, номер, обложка, тональность (Camelot) и BPM. "
                "Тональность и BPM считаются по звуку, BPM сверяется с Deezer. "
                "Альбом, год и текст не пишутся.",
    },
    {
        "key": "mix",
        "title": "Микс",
        "subtitle": "режет по главам",
        "help": "Для одного длинного видео: микса, сета или альбома одним роликом. "
                "Режет его на отдельные треки по главам или таймингам в описании, "
                "потом каждый трек получает свои теги.",
    },
)


TAG_ACTIONS = (  # the second row of the "Найти теги" window: one-off actions, not search modes
    {
        "key": "lyrics",
        "title": "Текст",
        "subtitle": "только текст песни",
        "help": "Ищет на Genius только текст песни и записывает его в выбранные треки. Остальные теги не трогает.",
        "button": "Найти текст",
    },
    {
        "key": "clear",
        "title": "Очистить теги",
        "subtitle": "убрать всё из файлов",
        "help": "Удаляет из выбранных файлов все теги, текст и обложку. Вернуть их можно только новым поиском тегов.",
        "button": "Очистить",
    },
)

TAG_MODES = (
    {"key": "album", "title": "Альбом", "subtitle": "один релиз целиком", "help": ALBUM_HELP},
    {"key": "playlist", "title": "Плейлист", "subtitle": "каждый трек отдельно", "help": PLAYLIST_HELP},
    {
        "key": "mix",
        "title": "Микс",
        "subtitle": "нарезанный микс",
        "help": "Для микса, который программа нарезала по главам: порядок треков из видео, "
                "артист и название каждого куска ищутся по названию главы, обложка и год у всех от микса.",
    },
    {
        "key": "dj",
        "title": "DJ mode",
        "subtitle": "Camelot и BPM",
        "help": "Считает тональность (Camelot) и BPM по звуку и дописывает их в файлы, а где нет жанра, и жанр. "
                "Остальные теги не трогает: альбом, год, обложка и текст остаются. "
                "Трекам без названия или артиста сначала ищет их.",
    },
)


import importlib.util as _dj_find

# native essentia (macOS), or the same essentia as WebAssembly run by deno (Windows: no essentia build there)
DJ_NATIVE = _dj_find.find_spec("essentia") is not None


DJ_AVAILABLE = DJ_NATIVE or (
    (Path(__file__).with_name("essentia_js") / "analyze.js").is_file() and bool(tool_path("deno"))
)


if not DJ_AVAILABLE:
    DOWNLOAD_MODES = tuple(mode for mode in DOWNLOAD_MODES if mode.get("key") != "dj")
    TAG_MODES = tuple(mode for mode in TAG_MODES if mode.get("key") != "dj")


class AboutDialog(QDialog):
    """Файл → О программе: icon, version and the facts people ask for when something breaks."""

    def __init__(self, parent=None, on_check=None):
        super().__init__(parent)
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        self.setWindowTitle("О программе")
        icon = QLabel()
        icon_path = Path(__file__).with_name("icons") / "app.png"
        if icon_path.is_file():
            ratio = self.devicePixelRatioF() or 1.0
            pixmap = QPixmap(str(icon_path)).scaled(
                int(96 * ratio), int(96 * ratio),
                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            )
            pixmap.setDevicePixelRatio(ratio)
            icon.setPixmap(pixmap)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name = QLabel("Taggo")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name.setStyleSheet("QLabel { color: #f2f2f2; font-size: 26px; font-weight: 700; }")
        version = QLabel(f"Версия {updater.APP_VERSION}")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        version.setStyleSheet("QLabel { color: #9a9a9a; font-size: 13px; }")
        tagline = QLabel("Автоматические теги для музыки: названия, артисты, альбомы, обложки и тексты")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tagline.setWordWrap(True)
        tagline.setStyleSheet("QLabel { color: #d6d6d6; font-size: 13px; }")

        try:
            ytdlp = updater.active_ytdlp_version() or "—"
        except Exception:
            ytdlp = "—"
        facts = [
            ("Загрузчик (yt-dlp)", ytdlp),
            ("Лицензия", "GNU AGPL v3, исходный код открыт"),
        ]
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        for line, (label, value) in enumerate(facts):
            left = QLabel(label)
            left.setStyleSheet("QLabel { color: #8a8a8a; font-size: 12px; }")
            left.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            right = QLabel(value)
            right.setStyleSheet("QLabel { color: #e6e6e6; font-size: 12px; }")
            right.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(left, line, 0)
            grid.addWidget(right, line, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        inside = QLabel("Внутри работают FFmpeg, yt-dlp, Deno, essentia, Qt и другие открытые библиотеки. "
                        "Их список и лицензии лежат в файле THIRD-PARTY-NOTICES.md на странице GitHub.")
        inside.setWordWrap(True)
        inside.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inside.setStyleSheet("QLabel { color: #7a7a7a; font-size: 11px; }")

        page = f"https://github.com/{updater.UPDATE_REPO}"
        github = style_button(QPushButton("GitHub"))
        github.clicked.connect(lambda checked=False: QDesktopServices.openUrl(QUrl(page)))
        check = style_button(QPushButton("Проверить обновления"))
        check.setVisible(on_check is not None)
        check.clicked.connect(lambda checked=False: (self.accept(), on_check and QTimer.singleShot(0, on_check)))
        close = style_button(QPushButton("Закрыть"), "primary")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        for button in (github, check, close):
            button.setMinimumHeight(34)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(github)
        buttons.addWidget(check)
        buttons.addStretch()
        buttons.addWidget(close)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(4)
        layout.addWidget(icon)
        layout.addSpacing(6)
        layout.addWidget(name)
        layout.addWidget(version)
        layout.addSpacing(10)
        layout.addWidget(tagline)
        layout.addSpacing(16)
        layout.addLayout(grid)
        layout.addSpacing(14)
        layout.addWidget(inside)
        layout.addSpacing(16)
        layout.addLayout(buttons)
        self.setFixedWidth(470)


DANGER_RED = "#e5534b"


def files_word(count):
    """'из 6 файлов', 'из 21 файла'."""
    return "файла" if count % 10 == 1 and count % 100 != 11 else "файлов"


def danger_strip(text):
    """A red-tinted note with a "!" in a circle: what is about to be deleted for good."""
    strip = QFrame()
    strip.setObjectName("dangerStrip")
    strip.setStyleSheet(
        "QFrame#dangerStrip { background: #2a1816; border: 1px solid #5a2a26; border-radius: 10px; }"
        "QLabel { background: transparent; border: none; }"
    )
    badge = QLabel()
    badge.setFixedSize(30, 30)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    badge.setPixmap(glyph_icon("bang", DANGER_RED, 16).pixmap(16, 16))
    badge.setStyleSheet("QLabel { background: #3a1715; border-radius: 15px; }")
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("QLabel { color: #f0c8c4; font-size: 13px; }")
    line = QHBoxLayout(strip)
    line.setContentsMargins(12, 10, 14, 10)
    line.setSpacing(12)
    line.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
    line.addWidget(label, 1)
    return strip


class ConfirmDeleteDialog(QDialog):
    """Asks before deleting, in the look of the queue report: a red trash in a circle, a heading,
    what goes and what is left, "Отмена" and a red button. Instead of the plain system question box."""

    def __init__(self, parent, window_title, heading, text, action):
        super().__init__(parent)
        self.setWindowTitle(window_title)
        self.setStyleSheet("QDialog { background: #141414; } QLabel { background: transparent; }")
        badge = QLabel()
        badge.setFixedSize(44, 44)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(tinted_icon(make_icon("trash"), DANGER_RED, 22).pixmap(22, 22))
        badge.setStyleSheet("QLabel { background: #3a1715; border-radius: 22px; }")
        title = QLabel(heading)
        title.setWordWrap(True)
        title.setStyleSheet("QLabel { color: #ffffff; font-size: 17px; font-weight: 600; }")
        body = QLabel(text)
        body.setWordWrap(True)
        body.setStyleSheet("QLabel { color: #9a9a9a; font-size: 13px; }")
        texts = QVBoxLayout()
        texts.setSpacing(6)
        texts.addWidget(title)
        texts.addWidget(body)
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(texts, 1)
        cancel = style_button(QPushButton("Отмена"))
        go = style_button(QPushButton(action), "destroy", make_icon("trash"))
        for button in (cancel, go):
            button.setMinimumHeight(38)
            button.setMinimumWidth(130)
        cancel.setDefault(True)  # Enter does not delete by accident
        cancel.clicked.connect(self.reject)
        go.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(go)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(20)
        layout.addLayout(top)
        layout.addLayout(buttons)
        self.setFixedWidth(460)


class DoneDialog(QDialog):
    """"Готово" in the look of the queue report: a green check (or an orange "!" when some files failed)
    in a circle, a heading, a gray line, one button. Instead of the system box with the Python icon."""

    LOOKS = {"ok": ("#3fbf6e", "#16301f", "check"), "warn": ("#e0a83a", "#33280f", "bang")}

    def __init__(self, parent, window_title, heading, text="", kind="ok"):
        super().__init__(parent)
        self.setWindowTitle(window_title)
        self.setStyleSheet("QDialog { background: #141414; } QLabel { background: transparent; }")
        color, wash, mark = self.LOOKS.get(kind, self.LOOKS["ok"])
        badge = QLabel()
        badge.setFixedSize(44, 44)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(glyph_icon(mark, color, 22).pixmap(22, 22))
        badge.setStyleSheet(f"QLabel {{ background: {wash}; border-radius: 22px; }}")
        title = QLabel(heading)  # short, one line: a wrapping label here left a blank line under it
        title.setStyleSheet("QLabel { color: #ffffff; font-size: 17px; font-weight: 600; }")
        texts = QVBoxLayout()
        texts.setSpacing(6)
        texts.addWidget(title)
        if text:
            body = QLabel(text)
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            body.setStyleSheet("QLabel { color: #9a9a9a; font-size: 13px; }")
            texts.addWidget(body)
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(texts, 1)
        done = style_button(QPushButton("Готово"), "primary")
        done.setMinimumHeight(38)
        done.setMinimumWidth(130)
        done.setDefault(True)
        done.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(done)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(20)
        layout.addLayout(top)
        layout.addLayout(buttons)
        self.setFixedWidth(460)


class TagModeDialog(QDialog):
    """Which way to look for tags: album, playlist, mix or DJ mode, as tiles like in the download window."""

    def __init__(self, parent=None, preset="album", count=0):
        super().__init__(parent)
        self.setWindowTitle("Найти теги")
        self.mode = preset if preset in TAG_MODE_KEYS else "album"
        accent = accent_color().name()
        icons = {
            "album": glyph_icon("disc", "#e6e6e6", 20).pixmap(20, 20),
            "playlist": glyph_icon("list", "#e6e6e6", 20).pixmap(20, 20),
            "mix": glyph_icon("scissors", "#e6e6e6", 20).pixmap(20, 20),
            "dj": vinyl_pixmap(20, "#e6e6e6"),
        }
        icons["lyrics"] = make_icon("text").pixmap(20, 20)
        icons["clear"] = make_icon("trash").pixmap(20, 20)
        caption = QLabel(f"Как искать теги · треков: {count}" if count else "Как искать теги")
        caption.setStyleSheet("QLabel { color: #9a9a9a; font-size: 12px; }")
        self.tiles = {}
        self.button_texts = {}
        row = QGridLayout()
        row.setHorizontalSpacing(10)
        row.setVerticalSpacing(10)
        # 3 columns, 2 rows: the four search modes on the left, "Текст" and "Очистить теги" in the last column
        places = {"album": (0, 0), "playlist": (0, 1), "mix": (1, 0), "dj": (1, 1), "lyrics": (0, 2), "clear": (1, 2)}
        for mode in TAG_MODES + TAG_ACTIONS:
            if mode["key"] == "clear":
                tile = ModeTile(icons["clear"], mode["title"], mode["subtitle"], mode["help"], DANGER_RED,
                                wash="#2a1816", sub_on="#e0b4b0")
            else:
                tile = ModeTile(icons[mode["key"]], mode["title"], mode["subtitle"], mode["help"], accent)
            tile.clicked.connect(lambda key=mode["key"]: self.choose(key))
            self.tiles[mode["key"]] = tile
            self.button_texts[mode["key"]] = mode.get("button") or "Найти"
            row.addWidget(tile, *places[mode["key"]])
        for column in range(3):
            row.setColumnStretch(column, 1)
        cancel = style_button(QPushButton("Отмена"))
        cancel.clicked.connect(self.reject)
        start = style_button(QPushButton("Найти"), "primary", make_icon("search"))
        self.start = start
        for button in (cancel, start):  # one size for both
            button.setMinimumHeight(38)
            button.setMinimumWidth(130)
        start.setDefault(True)
        start.clicked.connect(self.accept)
        # "Очистить теги" chosen: the warning sits right here, no second question after "Очистить"
        self.warning = danger_strip(
            f"Из {count} {files_word(count)} удалятся все теги, текст песни и обложка. "
            "Вернуть их можно будет только новым поиском тегов." if count != 1 else
            "Из файла удалятся все теги, текст песни и обложка. "
            "Вернуть их можно будет только новым поиском тегов."
        )
        self.warning.hide()
        self.choose(self.mode)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(start)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(caption)
        layout.addLayout(row)
        layout.addWidget(self.warning)
        layout.addSpacing(6)
        layout.addLayout(buttons)
        self.resize(620, 330)

    def choose(self, key):
        self.mode = key
        for name, tile in self.tiles.items():
            tile.set_selected(name == key)
        if hasattr(self, "start"):
            self.start.setText(self.button_texts.get(key, "Найти"))
            clear = key == "clear"
            style_button(self.start, "destroy" if clear else "primary", make_icon("trash" if clear else "search"))
            was = self.warning.isVisible()
            self.warning.setVisible(clear)
            if was != clear and self.isVisible():
                self.layout().activate()
                self.resize(self.width(), self.sizeHint().height())


class ExistingFolderDialog(QDialog):
    """The folder a download is going into already holds something: replace it, make a copy, or give up.
    The answer is in .choice; Esc and closing the window leave "cancel"."""

    def __init__(self, parent, path, blocked=""):
        super().__init__(parent)
        folder = Path(path)
        self.choice = "cancel"
        self.setWindowTitle("Папка уже есть")
        self.setStyleSheet("QDialog { background: #141414; } QLabel { background: transparent; }")
        badge = QLabel()
        badge.setFixedSize(44, 44)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setPixmap(glyph_icon("bang", "#e0a83a", 22).pixmap(22, 22))
        badge.setStyleSheet("QLabel { background: #33280f; border-radius: 22px; }")

        def text(words, style):
            label = QLabel(words)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet(f"QLabel {{ {style} }}")
            label.setFixedWidth(430)  # a known width, so the wrapped height is counted right
            label.setMinimumHeight(label.heightForWidth(430))
            return label

        texts = QVBoxLayout()
        texts.setSpacing(6)
        texts.addWidget(text(f"Папка «{folder.name}» уже есть", "color: #ffffff; font-size: 17px; font-weight: 600;"))
        # a path has no spaces to wrap at: let it break after every slash
        texts.addWidget(text(str(folder).replace(os.sep, os.sep + "\u200b"), "color: #9a9a9a; font-size: 13px;"))
        texts.addWidget(text(
            "«Заменить» отправит старую папку в Корзину, но только после удачного скачивания."
            if not blocked else f"Заменить сейчас нельзя: {blocked}.",
            "color: #e8a33d; font-size: 13px;" if blocked else "color: #9a9a9a; font-size: 13px;",
        ))
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(texts, 1)

        cancel = style_button(QPushButton("Отмена"))
        replace = style_button(QPushButton("Заменить"))
        copy = style_button(QPushButton("Создать копию"), "primary")
        for button in (cancel, replace, copy):
            button.setMinimumHeight(38)
            button.setMinimumWidth(130)
            button.setAutoDefault(False)  # Enter always means «Создать копию», whatever has the focus
        copy.setDefault(True)
        replace.setEnabled(not blocked)
        if blocked:
            replace.setToolTip(f"Заменить сейчас нельзя: {blocked}.")
        cancel.clicked.connect(self.reject)
        replace.clicked.connect(lambda: self.pick("replace"))
        copy.clicked.connect(lambda: self.pick("copy"))
        self.cancel_button, self.replace_button, self.copy_button = cancel, replace, copy
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(replace)
        buttons.addWidget(copy)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(20)
        layout.addLayout(top)
        layout.addLayout(buttons)
        self.setFixedWidth(536)
        copy.setFocus()

    def pick(self, choice):
        self.choice = choice
        self.accept()


def same_place(folder):
    """A folder as typed, made comparable: «~» and «..» spelled out."""
    try:
        return str(Path(os.path.expanduser(folder)).resolve())
    except (OSError, RuntimeError, ValueError):
        return folder


class DownloadDialog(QDialog):
    def __init__(self, parent=None, default_folder=""):
        super().__init__(parent)
        self.setWindowTitle("Скачать")
        self.resize(640, 360)
        self.result_folder = ""
        self.worker = None
        self.url_edit = style_line_edit(QLineEdit())
        self.url_edit.setPlaceholderText("Ссылка на трек, плейлист или микс: SoundCloud / YouTube")
        self.folder_edit = style_line_edit(QLineEdit(default_folder))
        browse = style_button(QPushButton("Папка…"), icon=glyph_icon("folder"))
        browse.clicked.connect(self.choose_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit)
        folder_row.addWidget(browse)
        self.default_folder = default_folder
        self.remember_folder = style_checkbox(QCheckBox("Запомнить папку"))
        policy = self.remember_folder.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # the window must not jump when it appears
        self.remember_folder.setSizePolicy(policy)
        self.folder_edit.textChanged.connect(self.offer_to_remember)
        self.tag_after = style_checkbox(QCheckBox("Сразу проставить теги"))
        # not shown: the chosen tile is kept in these two so the rest of the code stays the same
        self.cut_mix = QCheckBox("Нарезать микс по главам")
        self.dj_mode = QCheckBox("DJ mode")
        settings = app_settings()
        self.tag_after.setChecked(settings.value("download_tag_after", True, type=bool))
        saved_mode = str(settings.value("download_mode", "") or "")
        if saved_mode == "normal":
            saved_mode = "album"  # the old "Обычный" tile became "Альбом"
        if saved_mode not in ("album", "playlist", "dj", "mix"):
            saved_mode = "dj" if settings.value("dj_mode", False, type=bool) else "album"
        if saved_mode == "dj" and not DJ_AVAILABLE:
            saved_mode = "album"
        self.quality = style_combo(QComboBox())
        self.quality.addItem("Максимум", "320")
        self.quality.addItem("Высокое", "256")
        self.quality.addItem("Среднее", "192")
        self.quality.addItem("Обычное", "128")
        self.status = QLabel("")  # only for "Нужны ссылка и папка." and download errors
        self.status.setWordWrap(True)
        self.status.setStyleSheet("QLabel { color: #e5534b; }")
        self.status.hide()
        self.start_button = style_button(QPushButton("Скачать"), "primary", make_icon("download"))
        self.start_button.setMinimumHeight(38)
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self.start_download)

        accent = accent_color().name()
        icons = {
            "album": glyph_icon("disc", "#e6e6e6", 20).pixmap(20, 20),
            "playlist": glyph_icon("list", "#e6e6e6", 20).pixmap(20, 20),
            "dj": vinyl_pixmap(20, "#e6e6e6"),
            "mix": glyph_icon("scissors", "#e6e6e6", 20).pixmap(20, 20),
        }
        self.mode_tiles = {}
        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(10)
        for mode in DOWNLOAD_MODES:
            tile = ModeTile(icons[mode["key"]], mode["title"], mode["subtitle"], mode["help"], accent)
            tile.clicked.connect(lambda key=mode["key"]: self.choose_mode(key))
            self.mode_tiles[mode["key"]] = tile
            tiles_row.addWidget(tile)
        self.choose_mode(saved_mode, remember=False)

        def caption(text):
            label = QLabel(text)
            label.setStyleSheet("QLabel { color: #9a9a9a; font-size: 12px; }")
            return label

        quality_row = QHBoxLayout()
        quality_row.addWidget(caption("Качество"))
        quality_row.addWidget(self.quality, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(self.url_edit)
        layout.addLayout(folder_row)
        layout.addWidget(self.remember_folder)
        layout.addSpacing(6)
        layout.addWidget(caption("Режим"))
        layout.addLayout(tiles_row)
        layout.addSpacing(4)
        layout.addLayout(quality_row)
        layout.addWidget(self.tag_after)
        layout.addWidget(self.status)
        layout.addStretch()
        layout.addWidget(self.start_button)
        self.resize(700, 400)
        self.offer_to_remember(self.folder_edit.text())

    def offer_to_remember(self, text):
        folder = text.strip()
        self.remember_folder.setVisible(bool(folder) and same_place(folder) != same_place(self.default_folder))

    def choose_mode(self, key, remember=True):
        self.mode = key
        if remember:
            app_settings().setValue("download_mode", key)
        self.dj_mode.setChecked(key == "dj")
        self.cut_mix.setChecked(key == "mix")
        for name, tile in self.mode_tiles.items():
            tile.set_selected(name == key)

    def choose_folder(self):
        current = os.path.expanduser(self.folder_edit.text().strip())
        folder = QFileDialog.getExistingDirectory(self, "Куда сохранить", current)
        if folder:
            self.folder_edit.setText(folder)

    def start_download(self):
        url = self.url_edit.text().strip()
        folder = self.folder_edit.text().strip()
        if not url or not folder:
            self.status.setText("Нужны ссылка и папка.")
            self.status.show()
            return
        folder = os.path.expanduser(folder)  # a typed «~/Music» would make a folder named «~»
        self.queued_download = (
            url,
            folder,
            self.quality.currentData() or "320",
            self.cut_mix.isChecked(),
            self.tag_after.isChecked(),
            self.dj_mode.isChecked(),
            self.mode,
        )
        app_settings().setValue("dj_mode", self.dj_mode.isChecked())
        app_settings().setValue("download_mode", self.mode)
        app_settings().setValue("download_tag_after", self.tag_after.isChecked())
        # isHidden, not isVisible: the same answer whether or not the window itself is on screen
        if not self.remember_folder.isHidden() and self.remember_folder.isChecked():
            app_settings().setValue("download_folder", folder)
        self.accept()


def raw_credit(path: Path):
    suffix = path.suffix.lower()
    try:
        if suffix in MP4_SUFFIXES:
            audio = MP4(str(path))
            tags = audio.tags or {}
            album_artist = str(tags["aART"][0]).strip() if tags.get("aART") else ""
            track = total = ""
            if tags.get("trkn"):
                pair = tags["trkn"][0]
                if isinstance(pair, tuple):
                    track = str(pair[0] or "")
                    total = str(pair[1] or "") if len(pair) > 1 else ""
                else:
                    track = str(pair or "")
            if track in {"0", ""}:
                track = ""
            if total in {"0", ""}:
                total = ""
            return track, total, album_artist
        if suffix == ".mp3":
            tags = ID3(path)
            album_artist = frame_text(tags.get("TPE2")).strip() if tags.get("TPE2") else ""
            raw = frame_text(tags.get("TRCK")) if tags.get("TRCK") else ""
            track, total = split_slash(raw)
            return track, total, album_artist
        audio = MutagenFile(str(path), easy=True)
        if audio is None:
            return "", "", ""

        def grab(*keys):
            for key in keys:
                try:
                    values = audio.get(key)
                except Exception:
                    values = None
                if values and str(values[0]).strip():
                    return str(values[0]).strip()
            return ""

        track, total = split_slash(grab("tracknumber"))
        if not total:
            digits = re.search(r"\d+", grab("tracktotal", "totaltracks"))
            total = str(int(digits.group())) if digits else ""
        return track, total, grab("albumartist")
    except Exception:
        return "", "", ""


from PyQt6.QtGui import QPainter, QColor


from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

class QueueHeader(QHeaderView):
    """The queue's column titles without the separator line after the last one. The style (macOS and
    MacLikeStyle alike) draws it at the right edge of every section, so the last one is painted wider and
    clipped to its own place. Not for the tags table: there that line is dragged to resize the column."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSectionsClickable(True)  # both are on in the header QTableWidget makes itself
        self.setHighlightSections(True)

    def paintSection(self, painter, rect, index):
        after = range(self.visualIndex(index) + 1, self.count())
        if not all(self.isSectionHidden(self.logicalIndex(i)) for i in after):
            super().paintSection(painter, rect, index)
            return
        painter.save()
        painter.setClipRect(rect)
        super().paintSection(painter, rect.adjusted(0, 0, 4, 0), index)
        painter.restore()


class QueueBarDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        if index.column() != 2:
            return super().paint(painter, option, index)
        raw = index.data(Qt.ItemDataRole.UserRole)
        try:
            percent = max(0, min(100, int(raw or 0)))
        except (TypeError, ValueError):
            percent = 0
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(8, 14, -8, -14)
        if rect.height() < 10:
            rect = option.rect.adjusted(8, 8, -8, -8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#2c2c2c"))
        painter.drawRoundedRect(rect, 5, 5)
        if percent > 0 and rect.width() > 0:
            fill = rect.adjusted(0, 0, -int(rect.width() * (100 - percent) / 100.0), 0)
            if fill.width() < 8:
                fill.setWidth(min(8, rect.width()))
            painter.setBrush(_mix("#53b036" if percent >= 100 else QUEUE_WORK_COLOR, "#1e1e1e", 0.45))
            painter.drawRoundedRect(fill, 5, 5)
        painter.setPen(QColor("#f2f2f2"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{percent}%")
        painter.restore()


# the status cell of the queue: a coloured pill per stage, the clock beside it, a warning line under it
QUEUE_STATUS_ROLE = Qt.ItemDataRole.UserRole + 1


QUEUE_WORK_COLOR = "#4c9aff"


QUEUE_KIND_COLORS = {
    # every working stage is one blue: the stage name says which one
    "download": QUEUE_WORK_COLOR,  # Скачивание, Подготовка
    "cut": QUEUE_WORK_COLOR,       # Нарезка, Сборка
    "tags": QUEUE_WORK_COLOR,      # Теги, Альбом, Артист, Год, Текст, Обложки, Порядок, Запись
    "dj": QUEUE_WORK_COLOR,
    "work": QUEUE_WORK_COLOR,      # a stage not listed here
    "wait": "#9a9a9a",
    "done": "#53b036",
    "stop": "#8c8c8c",
    "empty": "#8c8c8c",
    "error": "#ef5b5b",
}


QUEUE_STAGE_KINDS = {
    "скачивание": "download", "качаю": "download", "подготовка": "download",
    "нарезка": "cut", "сборка": "cut",
    "теги": "tags", "альбом": "tags", "артист": "tags", "год": "tags", "текст": "tags",
    "обложки": "tags", "порядок": "tags", "запись": "tags",
    "dj": "dj",
}


def queue_status_parts(label, live):
    """(kind, title, counter, clock, note, note_kind) for a queue status label like 'Теги 3/12 · 0:41\n…'."""
    first, _, second = str(label or "").partition("\n")
    clock = ""
    timed = re.match(r"^(.*?) · (\d+(?::\d{2}){1,2})$", first)
    if timed:
        first, clock = timed.group(1), timed.group(2)
    status = first.strip()
    low = status.casefold()
    note, note_kind = second.strip(), "warn"
    if low == "папка уже есть, жду ответ":
        return "wait", "Папка уже есть, жду ответ", "", clock, note, note_kind
    if low == "ждёт":
        return "wait", "Ждёт", "", clock, note, note_kind
    if low.startswith("готово"):
        if "пропуск" in low and not note:
            note = "есть пропуски, проверь"
        return "done", "Готово", "", clock, note, note_kind
    if low == "стоп":
        return "stop", "Остановлено", "", clock, note, note_kind
    if low == "пусто":
        return "empty", "Нет аудиофайлов", "", clock, note, note_kind
    stage = re.match(r"^(\S+)(?:\s+(\d+(?:/\d+)?))?$", status)
    if stage and (stage.group(1).casefold() in QUEUE_STAGE_KINDS or live):
        name = stage.group(1)
        kind = QUEUE_STAGE_KINDS.get(name.casefold(), "work")
        title = "Скачивание" if name.casefold() == "качаю" else name[:1].upper() + name[1:]
        return kind, title, stage.group(2) or "", clock, note, note_kind
    if live:
        return "work", status[:1].upper() + status[1:], "", clock, note, note_kind
    return "error", "Ошибка", "", clock, status, "error"


def _mix(color, other, amount):
    a, b = QColor(color), QColor(other)
    return QColor(
        round(a.red() + (b.red() - a.red()) * amount),
        round(a.green() + (b.green() - a.green()) * amount),
        round(a.blue() + (b.blue() - a.blue()) * amount),
    )


class QueueStatusDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        parts = index.data(QUEUE_STATUS_ROLE)
        if not parts:
            return super().paint(painter, option, index)
        kind, title, counter, clock, note, note_kind, live = parts
        color = QColor(QUEUE_KIND_COLORS.get(kind, "#9a9a9a"))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # selection / hover background as usual, without the text
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        rect = option.rect.adjusted(10, 0, -10, 0)
        base = QFont(option.font)
        bold = QFont(base)
        bold.setWeight(QFont.Weight.DemiBold)
        small = QFont(base)
        small.setPointSizeF(max(8.0, base.pointSizeF() * 0.85))
        fm_bold, fm_base = QFontMetricsF(bold), QFontMetricsF(base)

        pill_h = 24.0
        under = bool(note) and note_kind == "warn"
        top = rect.center().y() - pill_h / 2 - (9 if under else 0)
        text_w = fm_bold.horizontalAdvance(title)
        count_w = fm_base.horizontalAdvance(counter) + 6 if counter else 0
        pill_w = 10 + 8 + 8 + text_w + count_w + 11
        pill = QRectF(rect.left(), top, pill_w, pill_h)
        painter.setPen(QPen(_mix(color, "#1e1e1e", 0.45), 1))
        painter.setBrush(_mix(color, "#1e1e1e", 0.82))
        painter.drawRoundedRect(pill, pill_h / 2, pill_h / 2)

        # the dot: a check for done, a ring for waiting, a square for stopped, a pulsing dot while working
        cx, cy = pill.left() + 14, pill.center().y()
        if kind == "done":
            pen = QPen(color, 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath(QPointF(cx - 4, cy))
            path.lineTo(cx - 1.2, cy + 3)
            path.lineTo(cx + 4.2, cy - 3.2)
            painter.drawPath(path)
        elif kind == "wait":
            painter.setPen(QPen(color, 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 3.6, 3.6)
        elif kind in ("stop", "empty"):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(cx - 3.5, cy - 3.5, 7, 7), 1.5, 1.5)
        elif kind == "error":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
            mark = QPen(QColor("#2a1414"), 1.7)
            mark.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(mark)
            painter.drawLine(QPointF(cx, cy - 2.4), QPointF(cx, cy + 0.5))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#2a1414"))
            painter.drawEllipse(QPointF(cx, cy + 2.5), 0.95, 0.95)
        else:
            if live:
                phase = (time.time() % 1.4) / 1.4
                halo = QColor(color)
                halo.setAlphaF(0.45 * (1 - phase))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(halo)
                painter.drawEllipse(QPointF(cx, cy), 4 + 5 * phase, 4 + 5 * phase)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(cx, cy), 4, 4)

        x = pill.left() + 26
        painter.setFont(bold)
        painter.setPen(_mix(color, "#ffffff", 0.55))
        painter.drawText(QRectF(x, pill.top(), text_w + 1, pill_h), Qt.AlignmentFlag.AlignVCenter, title)
        if counter:
            painter.setFont(base)
            painter.setPen(_mix(color, "#ffffff", 0.25))
            painter.drawText(QRectF(x + text_w + 6, pill.top(), count_w, pill_h), Qt.AlignmentFlag.AlignVCenter, counter)

        after = pill.right() + 8
        painter.setFont(base)
        if clock:
            digits = QFont(base)
            try:
                digits.setFeature(QFont.Tag("tnum"), 1)  # every digit the same width: the time does not wobble
            except Exception:
                pass
            fm_digits = QFontMetricsF(digits)
            text_w = fm_digits.horizontalAdvance(clock)
            chip = QRectF(after, pill.top(), 10 + 13 + 6 + text_w + 10, pill_h)
            painter.setPen(QPen(QColor("#333333"), 1))
            painter.setBrush(QColor("#242424"))
            painter.drawRoundedRect(chip, pill_h / 2, pill_h / 2)
            # stopwatch: ring, crown, hand
            wx, wy, r = chip.left() + 10 + 6.5, chip.center().y() + 0.8, 5.6
            ink = QColor("#9a9a9a") if not live else _mix(QUEUE_WORK_COLOR, "#ffffff", 0.35)
            pen = QPen(ink, 1.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(wx, wy), r, r)
            painter.drawLine(QPointF(wx, wy - r - 1.6), QPointF(wx, wy - r - 0.4))
            painter.drawLine(QPointF(wx - 1.8, wy - r - 1.9), QPointF(wx + 1.8, wy - r - 1.9))
            import math
            angle = (time.time() % 4.0) / 4.0 * 2 * math.pi if live else math.radians(60)
            painter.drawLine(QPointF(wx, wy), QPointF(wx + math.sin(angle) * (r - 1.8), wy - math.cos(angle) * (r - 1.8)))
            painter.setFont(digits)
            painter.setPen(QColor("#e6e6e6") if live else QColor("#a8a8a8"))
            painter.drawText(QRectF(chip.left() + 10 + 13 + 6, chip.top(), text_w + 2, pill_h), Qt.AlignmentFlag.AlignVCenter, clock)
            painter.setFont(base)
            after = chip.right() + 10
        if note and note_kind == "error":
            painter.setPen(QColor("#d6a3a0"))
            room = rect.right() - after
            if room > 20:
                painter.drawText(QRectF(after, pill.top(), room, pill_h), Qt.AlignmentFlag.AlignVCenter,
                                 fm_base.elidedText(note, Qt.TextElideMode.ElideRight, room))
        elif note:
            painter.setFont(small)
            painter.setPen(QColor("#e8a33d"))
            fm_small = QFontMetricsF(small)
            room = rect.width() - 4
            painter.drawText(QRectF(rect.left() + 4, pill.bottom() + 3, room, fm_small.height() + 2),
                             Qt.AlignmentFlag.AlignVCenter, fm_small.elidedText(note, Qt.TextElideMode.ElideRight, room))
        painter.restore()


class DownloadThread(QThread):
    progress = pyqtSignal(str)
    failed = pyqtSignal(str)
    finished_ok = pyqtSignal(str)
    folder_exists = pyqtSignal(str)  # the thread waits for answer()

    _running = 0  # downloads in progress: yt-dlp is only swapped while just one (the asking one) runs
    _running_lock = threading.Lock()

    def __init__(self, url, folder, quality, split_mix):
        super().__init__()
        self.url = url
        self.folder = folder
        self.quality = quality
        self.split_mix = split_mix
        self.cancel = False
        self.plan = {}  # where this download goes, see taggo_media.target_folder
        self._answered = threading.Event()
        self._answer = "cancel"
        self.fragments = 4
        self.fresh_loader = app_settings().value("auto_updates", True, type=bool)

    @classmethod
    def _alone(cls):
        with cls._running_lock:
            return cls._running == 1

    def answer(self, choice):
        self._answer = choice
        self._answered.set()

    def _ask_existing(self, path):
        """Runs in this thread: the window is shown by the main one. Short waits, so «Стоп», removing the
        row and quitting never hang on an open question."""
        if self.cancel:
            return "cancel"
        self._answered.clear()
        self.folder_exists.emit(path)
        while not self._answered.wait(0.1):
            if self.cancel:
                return "cancel"
        return "cancel" if self.cancel else self._answer

    def discard(self):
        discard_replacement(self.plan)
        release_claims(self.plan)

    def _download(self):
        def get(pieces):
            return download_url(self.url, self.folder, self.progress.emit, self.quality, self.split_mix,
                                lambda: self.cancel, pieces, self._ask_existing, self.plan)

        try:
            return get(getattr(self, "fragments", 4))
        except IndexError:
            self.progress.emit("Повторяю без ускорения")
            return get(1)

    def _retry_with_fresh_loader(self, exc, used):
        """Sites change and break yt-dlp between its daily updates: on such a failure fetch a newer
        one right away and try once more."""
        if self.cancel or not self.fresh_loader or not loader_may_be_stale(exc):
            raise exc
        self.progress.emit("Не скачалось, ищу новый загрузчик")
        newest = fresh_ytdlp()
        if not updater.newer(newest, used):
            raise exc
        if not updater.newer(updater.active_ytdlp_version(), used):
            if not self._alone():
                raise RuntimeError(f"{exc}. Загрузчик обновлён до {newest}: повтори, когда закончатся остальные скачивания")
            if not switch_ytdlp():
                raise RuntimeError(f"{exc}. Загрузчик обновлён до {newest}, заработает после перезапуска Taggo")
        self.progress.emit(f"Загрузчик обновлён до {newest}, пробую ещё раз")
        return self._download()

    def run(self):
        with DownloadThread._running_lock:
            DownloadThread._running += 1
        try:
            if self._alone():
                switch_ytdlp()  # the daily update installed a newer one since yt-dlp was loaded
            used = updater.active_ytdlp_version()
            try:
                folder = self._download()
            except Exception as exc:
                folder = self._retry_with_fresh_loader(exc, used)
            if self.cancel and self.plan.get("final"):
                raise RuntimeError("остановлено")  # a stopped download must not replace anything
            self.finished_ok.emit(str(folder))  # the folder stays claimed until the main thread is done with it
        except Exception as exc:
            self.discard()
            self.failed.emit(str(exc))
        finally:
            with DownloadThread._running_lock:
                DownloadThread._running -= 1
