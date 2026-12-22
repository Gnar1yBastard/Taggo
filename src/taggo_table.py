"""MainWindow: the tag table, its menus, opening folders, the side panel, covers, saving."""

import json
import os
import plistlib
import re
import struct
import subprocess
import tempfile
import time
from pathlib import Path

from PyQt6.QtCore import (
    QByteArray,
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    Qt,
    QTimer,
    QUrl,
)
from PyQt6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence, QPixmap
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog, QHeaderView, QMessageBox, QTableWidgetItem
from mutagen import File as MutagenFile
from mutagen.mp4 import MP4

import updater
from taggo_base import (
    app_settings, AUDIO_SUFFIXES, BLANK_TAGS, CLEAR, COLUMN_LABELS, COVER_BTN, COVER_SIZE,
    DEFAULT_COLUMN_WIDTH, DIRTY, ICON_PX, log_problem, make_icon, MP4_ATOMS, MP4_SUFFIXES,
    NUMERIC_COLUMNS, PLACEHOLDER_PATH, TAG_KEYS, tidy_artist_credit, tidy_title_punct, tool_path,
)
from taggo_text import (
    fill_mp4_gaps, leading_index, main_credit, split_slash,
)
from taggo_media import (
    clear_cover, embed_cover, extract_cover, prepare_menu, read_mp4_lenient, rounded_cover,
    rename_source_meta, safe_filename, strip_junk_tags,
)
from taggo_lyrics import (
    read_lyrics,
)
from taggo_tags import (
    clear_file_tags, combine_tags, folder_mode, same_tag, write_credit_tags, write_extra_fields,
)
from taggo_widgets import (
    ConfirmDeleteDialog, DoneDialog, DownloadDialog, ExtendedTagsDialog, files_word, raw_credit,
)


class TableMixin:
    """Methods of MainWindow (see main.py); only ever mixed into it."""

    def column_menu(self, pos):
        header = self.table.horizontalHeader()
        menu = prepare_menu(self)
        blank = QPixmap(ICON_PX, ICON_PX)
        blank.fill(Qt.GlobalColor.transparent)
        empty = QIcon(blank)
        for visual in range(self.table.columnCount()):
            logical = header.logicalIndex(visual)
            title = self.table.horizontalHeaderItem(logical)
            label = title.text() if title else str(logical)
            visible = not self.table.isColumnHidden(logical)
            action = menu.addAction(make_icon("check") if visible else empty, label)
            action.triggered.connect(
                lambda checked=False, col=logical, vis=visible: self.set_column_visible(col, not vis)
            )
        menu.exec(self.sender().mapToGlobal(pos))

    def track_menu(self, pos):
        if time.monotonic() - getattr(self, "_menu_at", 0) < 0.3:
            return
        self._menu_at = time.monotonic()
        index = self.table.indexAt(pos)
        row = index.row() if index.isValid() else self.table.rowAt(pos.y())
        if row < 0 or row >= len(self.file_paths):
            return
        if row not in self.selected_rows():
            self.table.selectRow(row)
        menu = prepare_menu(self.table)
        extended = menu.addAction(make_icon("lyrics"), "Расширенные теги")
        numbers = menu.addAction(make_icon("numbers"), "Пронумеровать по порядку")
        clear = menu.addAction(make_icon("trash"), "Удалить теги")
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        # close the menu window first: a see-through menu left behind stays painted on screen
        menu.hide()
        menu.deleteLater()
        if chosen is extended:
            QTimer.singleShot(0, lambda current=row: self.open_extended_tags(current))
        elif chosen is numbers:
            QTimer.singleShot(0, self.number_rows)
        elif chosen is clear:
            QTimer.singleShot(0, self.clear_tags)

    def number_rows(self):
        """«Пронумеровать по порядку»: TRACK 1, 2, 3... and TOTALTRACKS for the selected tracks, top to bottom
        as the table shows them now (an album with a track missing came out 2-13/13). One track selected:
        the whole table. Like any edit in the table, the numbers go into the files with Cmd+S."""
        rows = self.selected_rows()
        if len(rows) < 2:
            rows = list(range(len(self.file_paths)))
        if not rows:
            return
        total = str(len(rows))
        for number, row in enumerate(rows, start=1):
            for col, value in ((6, str(number)), (8, total)):  # table columns of TRACK and TOTALTRACKS
                cell = self.table.item(row, col)
                if cell is None:
                    self.table.setItem(row, col, QTableWidgetItem(value))
                elif cell.text() != value:
                    cell.setText(value)
        self.fill_tag_fields()

    def extended_lock_reason(self, row):
        if self.row_values(row) != self.original[row]:
            return "В таблице есть несохранённые правки этого трека: тут теги из файла. Нажми Cmd+S, потом правь здесь."
        return ""

    def open_extended_tags(self, row):
        if row < 0 or row >= len(self.file_paths):
            return
        panel = getattr(self, "_extended_panel", None)
        if panel is None:
            panel = ExtendedTagsDialog(self.file_paths[row], self, on_saved=self._extended_saved)
            self._extended_panel = panel
            self.table.itemSelectionChanged.connect(self._extended_follow)
            geometry = self.geometry()
            panel.move(geometry.right() - panel.width() - 40, geometry.top() + 120)
        panel.show_path(self.file_paths[row], self.extended_lock_reason(row))
        # open it as the active window: an inactive one left the right-click menu painted on screen
        panel.show()
        panel.raise_()
        panel.activateWindow()
        panel.table.setFocus()

    def _extended_follow(self):
        panel = getattr(self, "_extended_panel", None)
        if panel is None or not panel.isVisible():
            return
        row = self.table.currentRow()
        if 0 <= row < len(self.file_paths) and self.file_paths[row] != panel.path:
            panel.show_path(self.file_paths[row], self.extended_lock_reason(row))

    def _extended_saved(self, path):
        if path in self.file_paths:
            self.reload_row_from_disk(self.file_paths.index(path))

    def reload_row_from_disk(self, row):
        path = self.file_paths[row]
        tags = self.read_tags(path)
        self._loading = True
        for col, value in enumerate(tags, start=1):
            cell = self.table.item(row, col)
            if cell is None:
                self.table.setItem(row, col, QTableWidgetItem(value))
            else:
                cell.setText(value)
                cell.setBackground(CLEAR)
        self._loading = False
        self.original[row] = self.row_values(row)
        self.refresh_save_action()
        self.fill_tag_fields()
        self.show_selected_cover()

    def clear_tags(self, ask=True):
        """ask=False: «Найти теги» → «Очистить теги» already showed the warning in its own window."""
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Нет файла", "Выбери треки, у которых надо убрать теги.")
            return
        if ask:
            count = len(rows)
            if count == 1:
                heading = "Очистить теги у этого трека?"
                text = (f"Из «{self.file_paths[rows[0]].name}» удалятся все теги, текст песни и обложка. "
                        "Вернуть их можно будет только новым поиском тегов.")
            else:
                heading = f"Очистить теги у {count} {files_word(count)}?"
                text = "Из них удалятся все теги, текст песни и обложка. Вернуть их можно будет только новым поиском тегов."
            if ConfirmDeleteDialog(self, "Очистить теги", heading, text, "Очистить").exec() != QDialog.DialogCode.Accepted:
                return
        cleared = 0
        errors = []
        self._loading = True
        for row in rows:
            path = self.file_paths[row]
            try:
                clear_file_tags(path)
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            for col in range(1, len(COLUMN_LABELS)):
                cell = self.table.item(row, col)
                if cell is None:
                    self.table.setItem(row, col, QTableWidgetItem(""))
                else:
                    cell.setText("")
                    cell.setBackground(CLEAR)
            self.original[row] = BLANK_TAGS
            cleared += 1
        self._loading = False
        self.refresh_save_action()
        self.fill_tag_fields()
        self.show_selected_cover()
        if errors:
            DoneDialog(self, "Очистить теги", f"Очищено {cleared} из {len(rows)}",
                       "Эти файлы не получилось очистить:\n" + "\n".join(errors[:8]), "warn").exec()
        elif cleared:
            heading = "Теги удалены" if cleared == 1 else f"Теги удалены у {cleared} {files_word(cleared)}"
            DoneDialog(self, "Очистить теги", heading,
                       "Теги, текст песни и обложка убраны. Чтобы проставить заново, нажми «Найти теги».").exec()

    def set_column_visible(self, column, visible):
        if not visible:
            shown = sum(not self.table.isColumnHidden(i) for i in range(self.table.columnCount()))
            if shown <= 1:
                return
        self.table.setColumnHidden(column, not visible)
        self.save_header_state()

    def save_header_state(self, *args):
        if not getattr(self, "_header_ready", False) or getattr(self, "_dj_view_on", False):
            return
        app_settings().setValue(
            "header_state_v4", self.table.horizontalHeader().saveState()
        )

    def restore_header_state(self):
        raw = app_settings().value("header_state_v4")
        if not raw:
            return False
        if isinstance(raw, QByteArray):
            state = raw
        elif isinstance(raw, (bytes, bytearray)):
            state = QByteArray(bytes(raw))
        else:
            return False
        if state.isEmpty():
            return False
        try:
            return self.table.horizontalHeader().restoreState(state)
        except Exception:
            return False

    def reset_column_width(self, logical):
        self._pending_sort = None
        width = DEFAULT_COLUMN_WIDTH.get(logical)
        if width is None:
            return
        header = self.table.horizontalHeader()
        self._header_ready = False
        header.setSectionResizeMode(logical, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(logical, width)
        self._header_ready = True
        self.save_header_state()

    def sort_by_column(self, column):
        if self._loading or not self.file_paths:
            return
        self._pending_sort = column
        QTimer.singleShot(400, lambda column=column: self._commit_sort(column))

    def _commit_sort(self, column):
        if self._pending_sort != column or self._loading or not self.file_paths:
            return
        self._pending_sort = None
        self.commit_edits()
        if self._sort_column == column and self._sort_order == Qt.SortOrder.AscendingOrder:
            self._sort_order = Qt.SortOrder.DescendingOrder
        else:
            self._sort_column = column
            self._sort_order = Qt.SortOrder.AscendingOrder
        self.apply_sort()

    def create_menu(self):
        file_menu = self.menuBar().addMenu("Файл")
        open_action = QAction("Открыть папку...", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self.open_folder)
        file_menu.addAction(open_action)
        download_action = QAction("Скачать...", self)
        download_action.triggered.connect(self.open_download)
        file_menu.addAction(download_action)
        self.save_action = QAction("Сохранить", self)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_action.triggered.connect(self.save_changes)
        self.save_action.setEnabled(False)
        file_menu.addAction(self.save_action)
        file_menu.addSeparator()
        check_action = QAction("Проверить обновления…", self)
        check_action.triggered.connect(lambda checked=False: self.check_updates(manual=True))
        file_menu.addAction(check_action)
        self.auto_update_action = QAction("Проверять обновления автоматически", self)
        self.auto_update_action.setCheckable(True)
        self.auto_update_action.setChecked(app_settings().value("auto_updates", True, type=bool))
        self.auto_update_action.toggled.connect(
            lambda on: app_settings().setValue("auto_updates", bool(on))
        )
        file_menu.addAction(self.auto_update_action)
        logs_action = QAction("Открыть папку с журналами", self)
        # taggo.log (what went wrong while working) and updates/updates.log: handy to send when something breaks
        logs_action.triggered.connect(lambda checked=False: QDesktopServices.openUrl(QUrl.fromLocalFile(str(updater.data_dir()))))
        file_menu.addAction(logs_action)
        file_menu.addSeparator()
        about_action = QAction("О программе", self)
        # NoRole: on a Mac Qt would move an "About" item out of «Файл» into the Taggo menu
        about_action.setMenuRole(QAction.MenuRole.NoRole)
        about_action.triggered.connect(lambda checked=False: QTimer.singleShot(0, self.show_about))
        file_menu.addAction(about_action)
        exit_action = QAction("Выход", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

    def show_about(self):
        from taggo_widgets import AboutDialog
        AboutDialog(self, on_check=lambda: self.check_updates(manual=True)).exec()

    def open_download(self):
        # the saved folder is kept even when it is missing: the external disk may just be unplugged
        folder = str(app_settings().value("download_folder", "") or "")
        if not os.path.isdir(folder):
            folder = str(Path.home() / "Downloads")
        dialog = DownloadDialog(self, folder)
        if dialog.exec() == QDialog.DialogCode.Accepted and getattr(dialog, "queued_download", None):
            self.enqueue_download(*dialog.queued_download)

    def rename_rows(self, with_track):
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Нет файла", "Выбери треки, которые надо переименовать.")
            return
        if self.save_action.isEnabled():
            QMessageBox.information(self, "Сначала сохрани", "Есть несохранённые теги. Нажми Cmd+S, потом переименуй.")
            return
        renamed = 0
        errors = []
        moved = {}  # folder -> {old stem: new stem}, for the download's .musictagger-source.json
        keep_mix_number = self.is_chapter_mix() and not self.mix_chapters_cached()
        self._loading = True
        for row in rows:
            path = self.file_paths[row]
            values = self.row_values(row)
            artist, title = values[0], values[1]
            track = values[5]
            parts = [safe_filename(part) for part in (artist, title)]
            parts = [part for part in parts if part]
            if not parts:
                errors.append(f"{path.name}: нет исполнителя и названия")
                continue
            base = " - ".join(parts)
            # mix_keep_number: only a cut mix keeps its "01 " order prefix; "Имя из тегов" on an album drops it
            if not with_track and keep_mix_number and leading_index(path.stem):
                mix_num = re.match(r"\s*(\d{1,3})", path.stem)
                if mix_num:
                    base = f"{int(mix_num.group(1)):02d} {base}"
            if with_track:
                if not track.isdigit():
                    errors.append(f"{path.name}: нет номера трека")
                    continue
                base = f"{int(track):02d} {base}"
            dest = path.with_name(base + path.suffix)
            same = False
            try:
                same = dest.exists() and os.path.samefile(dest, path)
            except OSError:
                same = dest.name.casefold() == path.name.casefold()
            if same and dest.name != path.name:
                temp = path.with_name(f".rename-{path.stem}{path.suffix}")
                path.rename(temp)
                temp.rename(dest)
                moved.setdefault(path.parent, {})[path.stem] = dest.stem
                self.file_paths[row] = dest
                cell = self.table.item(row, 0)
                if cell:
                    cell.setText(dest.name)
                renamed += 1
                continue
            number = 2
            while dest.exists() and not same:
                dest = path.with_name(f"{base} {number}{path.suffix}")
                same = False
                number += 1
            if dest == path:
                continue
            try:
                path.rename(dest)
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            moved.setdefault(path.parent, {})[path.stem] = dest.stem
            self.file_paths[row] = dest
            cell = self.table.item(row, 0)
            if cell:
                cell.setText(dest.name)
            renamed += 1
        self._loading = False
        for folder, renames in moved.items():
            rename_source_meta(folder, renames)
        self.fill_tag_fields()
        if errors:
            QMessageBox.warning(
                self,
                "Переименовано с ошибками",
                f"Переименовано файлов: {renamed}\n\n" + "\n".join(errors[:8]),
            )
        elif renamed:
            QMessageBox.information(self, "Готово", f"Переименовано файлов: {renamed}")
        else:
            QMessageBox.information(self, "Без изменений", "Имена уже совпадают с тегами.")

    def default_sort_column(self):
        # a downloaded playlist keeps the playlist's order ('01 ...', '02 ...' in the file names):
        # its track numbers are each song's place in its own album, sorting by them shuffles it
        try:
            if self.file_paths and folder_mode(self.file_paths[0].parent) == "playlist":
                return 0
        except Exception:
            pass
        return 6

    def apply_sort(self):
        if not self.file_paths:
            return
        column = self._sort_column if self._sort_column >= 0 else 6
        self._sort_column = column
        self.table.horizontalHeader().setSortIndicator(column, self._sort_order)
        reverse = self._sort_order == Qt.SortOrder.DescendingOrder

        def sort_key(row):
            cell = self.table.item(row, column)
            text = cell.text().strip() if cell else ""
            if column in NUMERIC_COLUMNS:
                if text.isdigit():
                    return (0, int(text), "")
                return (1, 0, text.casefold())
            return (0, 0, text.casefold())

        order = sorted(range(len(self.file_paths)), key=sort_key, reverse=reverse)
        paths = [self.file_paths[row] for row in order]
        originals = [self.original[row] for row in order]
        current = [self.row_values(row) for row in order]
        self._loading = True
        self.file_paths = paths
        self.original = originals
        self.table.setRowCount(len(paths))
        for row, path in enumerate(paths):
            name_item = QTableWidgetItem(path.name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, name_item)
            dirty = current[row] != originals[row]
            for col, value in enumerate(current[row], start=1):
                item = QTableWidgetItem(value)
                if dirty:
                    item.setBackground(DIRTY)
                self.table.setItem(row, col, item)
        self._loading = False
        self.refresh_save_action()
        self.fill_tag_fields()

    def confirm_switch(self):
        if not self.save_action.isEnabled():
            return True
        answer = QMessageBox.question(
            self,
            "Несохранённые изменения",
            "Сохранить изменения перед открытием другой папки?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            self.save_changes()
        return True

    def restore_last_folder(self):
        last = app_settings().value("last_folder", "")
        if isinstance(last, str) and last and Path(last).is_dir():
            self.load_folder(last, quiet_empty=True)

    def open_folder(self):
        if not self.confirm_switch():
            return
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с музыкой")
        if folder:
            self.load_folder(folder)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        self.drop_urls(event.mimeData().urls())
        event.acceptProposedAction()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            mime = event.mimeData()
            if mime.hasUrls():
                event.acceptProposedAction()
                if kind == QEvent.Type.Drop:
                    self.drop_urls(mime.urls())
                return True
        if obj is self.table.viewport() and kind in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.ContextMenu,
        ):
            right = False
            if kind == QEvent.Type.MouseButtonPress:
                right = event.button() == Qt.MouseButton.RightButton or (
                    event.button() == Qt.MouseButton.LeftButton
                    and bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                )
            else:
                right = True
            if right:
                self.track_menu(event.pos())
                return True
        return super().eventFilter(obj, event)

    def drop_urls(self, urls):
        """A folder or files dropped anywhere, «Главная» too: open that folder on «Теги» and show it."""
        paths = [Path(url.toLocalFile()) for url in urls if url.isLocalFile()]
        if not paths:
            return
        folder = paths[0]
        if folder.is_file():
            folder = folder.parent
        if not folder.is_dir() or not self.confirm_switch():
            return
        if self.load_folder(str(folder)):
            tabs = getattr(self, "tabs", None)
            if tabs is not None and getattr(self, "tags_page", None) is not None:
                tabs.setCurrentWidget(self.tags_page)
        elif getattr(self, "_queue_running", False):
            QMessageBox.information(
                self, "Идёт задача",
                "Сейчас на «Главной» идёт задача из очереди. Открой эту папку, когда она закончится.",
            )

    def load_folder(self, folder_path: str, quiet_empty=False):
        if getattr(self, "_queue_running", False):
            _job = self.__dict__.get("_queue_job")
            _job_path = _job.get("path") if isinstance(_job, dict) else ""
            if _job_path:
                try:
                    _wanted = str(Path(_job_path).resolve())
                    _asked = str(Path(folder_path).resolve())
                except Exception:
                    _wanted = _asked = ""
                if _wanted and _asked and _wanted != _asked:
                    return False  # чужой альбом во время задачи
        folder = Path(folder_path)
        files = sorted(
            f for f in folder.rglob("*")
            if f.is_file() and f.suffix.lower() in AUDIO_SUFFIXES
        )
        if not files:
            if not quiet_empty:
                QMessageBox.information(self, "Пусто", "В этой папке не найдено поддерживаемых аудиофайлов.")
            return False
        self._loading = True
        self.file_paths = []
        self.original = []
        self.table.setRowCount(len(files))
        for row, file_path in enumerate(files):
            strip_junk_tags(file_path)
            tags = self.read_tags(file_path)
            self.file_paths.append(file_path)
            self.original.append(tags)
            name_item = QTableWidgetItem(file_path.name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, name_item)
            for col, value in enumerate(tags, start=1):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.apply_loaded_mix_order()
        self._loading = False
        self._open_folder = str(folder)
        self.save_action.setEnabled(False)
        self.show_placeholder()
        self.setWindowTitle(f"Taggo — {folder.name} ({len(files)} файлов)")
        app_settings().setValue("last_folder", str(folder.resolve()))
        self._sort_column = self.default_sort_column()
        self._sort_order = Qt.SortOrder.AscendingOrder
        self.apply_sort()
        return True

    def read_tags(self, file_path: Path):
        core = None
        if file_path.suffix.lower() in MP4_SUFFIXES:
            lenient = read_mp4_lenient(file_path)
            if lenient and any(lenient):
                core = fill_mp4_gaps(file_path, lenient)
            else:
                mutagen_tags = self.read_mutagen(file_path)
                if any(mutagen_tags[:8]):
                    core = mutagen_tags
                else:
                    probed = self.read_ffprobe(file_path)
                    if probed and any(probed):
                        core = probed
                    elif lenient is not None:
                        core = lenient
                    else:
                        spotlight = self.read_mdls(file_path)
                        if spotlight and any(spotlight):
                            core = spotlight
        else:
            core = self.read_mutagen(file_path)
        result_tags = list(combine_tags(file_path, core))
        return tuple(result_tags)

    def read_mutagen(self, file_path: Path):
        try:
            audio = MutagenFile(str(file_path), easy=True)
        except Exception:
            return BLANK_TAGS
        if audio is None:
            return BLANK_TAGS

        def first(key):
            try:
                values = audio.get(key)
            except Exception:
                values = None
            if not values:
                return ""
            text = str(values[0]).strip()
            return text[:4] if key == "date" else text

        raw_track, raw_total, raw_album_artist = raw_credit(file_path)
        track = raw_track or split_slash(first("tracknumber"))[0]
        return tuple(first(key) for key in TAG_KEYS) + (
            track,
            raw_album_artist or first("albumartist"),
            raw_total,
        )

    def read_ffprobe(self, file_path: Path):
        ffprobe = tool_path("ffprobe")
        if not ffprobe:
            return None
        try:
            result = subprocess.run(
                [ffprobe, "-nostdin", "-v", "quiet", "-print_format", "json", "-show_format", str(file_path)],
                capture_output=True, text=True, timeout=30,
            )
            if result.returncode != 0:
                return None
            data = json.loads(result.stdout or "{}")
            raw = data.get("format", {}).get("tags") or {}
            tags = {str(key).lower(): str(value).strip() for key, value in raw.items()}
        except Exception:
            return None

        def get(*keys):
            for key in keys:
                if tags.get(key):
                    return tags[key]
            return ""

        track, total = split_slash(get("track", "tracknumber"))
        return (
            get("artist"),
            get("title"),
            get("album"),
            get("date", "year")[:4],
            get("genre"),
            track,
            get("album_artist", "albumartist"),
            total,
        )

    def read_mdls(self, file_path: Path):
        try:
            result = subprocess.run(["mdls", "-plist", "-", str(file_path)], capture_output=True, timeout=10)
            if result.returncode != 0 or not result.stdout:
                return None
            info = plistlib.loads(result.stdout)
        except Exception:
            return None

        def text(value):
            if value is None:
                return ""
            if isinstance(value, list):
                return ", ".join(str(item) for item in value if item)
            return str(value).strip()

        return (
            text(info.get("kMDItemAuthors")),
            text(info.get("kMDItemTitle")),
            text(info.get("kMDItemAlbum")),
            text(info.get("kMDItemRecordingYear"))[:4],
            text(info.get("kMDItemMusicalGenre")),
            text(info.get("kMDItemAudioTrackNumber")),
            "",
            "",
        )

    def selected_rows(self):
        return sorted({item.row() for item in self.table.selectedIndexes()})

    def fill_tag_fields(self):
        if self._filling_fields:
            return
        self._filling_fields = True
        rows = self.selected_rows()
        self._field_mixed = {}
        if not rows:
            self.set_file_caption("Файл не выбран")
        elif len(rows) == 1:
            self.set_file_caption(self.file_paths[rows[0]].name)
        else:
            self.set_file_caption(f"Выбрано файлов: {len(rows)}")
        for col, edit in self.tag_edits.items():
            edit.blockSignals(True)
            if not rows:
                edit.clear()
                edit.setPlaceholderText("выбери трек")
                edit.setEnabled(False)
                self._field_mixed[col] = False
            else:
                edit.setEnabled(True)
                values = []
                for row in rows:
                    cell = self.table.item(row, col)
                    values.append(cell.text().strip() if cell else "")
                if len(set(values)) == 1:
                    edit.setText(values[0])
                    edit.setPlaceholderText("")
                    self._field_mixed[col] = False
                else:
                    edit.clear()
                    edit.setPlaceholderText("< разные >")
                    self._field_mixed[col] = True
            edit.blockSignals(False)
        self.lyrics_view.blockSignals(True)
        if not rows:
            self.lyrics_view.setEnabled(True)
            self.lyrics_view.setPlainText("")
            self.lyrics_view.setPlaceholderText("выбери трек")
        else:
            self.lyrics_view.setEnabled(True)
            texts = [read_lyrics(self.file_paths[row]) for row in rows]
            if len(set(texts)) == 1:
                self.lyrics_view.setPlaceholderText("")
                self.lyrics_view.setPlainText(texts[0])
            else:
                self.lyrics_view.setPlainText("")
                self.lyrics_view.setPlaceholderText("< разные >")
        self.lyrics_view.setProperty("empty", not bool(self.lyrics_view.toPlainText().strip()))
        self.lyrics_view.style().unpolish(self.lyrics_view)
        self.lyrics_view.style().polish(self.lyrics_view)
        self.lyrics_view.blockSignals(False)
        shown = bool(rows)
        self.more_button.setVisible(shown)
        if not shown:
            self.set_cover_actions_open(False, animate=False)
        elif shown:
            self.more_button.raise_()
        self._filling_fields = False

    def set_file_caption(self, text):
        width = self.file_label.width() or COVER_SIZE
        shown = self.file_label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, width)
        self.file_label.setText(shown)

    def toggle_cover_actions(self):
        self.set_cover_actions_open(not self._cover_open, animate=True)

    def set_cover_actions_open(self, opened, animate=True):
        self._cover_open = opened
        anchor_x = COVER_SIZE - COVER_BTN - 12
        anchor_y = COVER_SIZE - COVER_BTN - 14
        step = COVER_BTN + 8
        home = QPoint(anchor_x, anchor_y)
        targets = (
            (self.replace_icon_button, anchor_x, anchor_y - step * 3),
            (self.delete_icon_button, anchor_x, anchor_y - step * 2),
            (self.save_icon_button, anchor_x, anchor_y - step),
        )
        self.more_button.setIcon(make_icon("close" if opened else "more"))
        self.more_button.move(anchor_x, anchor_y)
        if self._cover_anim is not None:
            self._cover_anim.blockSignals(True)
            self._cover_anim.stop()
            self._cover_anim.deleteLater()
            self._cover_anim = None
        if not animate:
            for button, x, y in targets:
                button.move(x, y if opened else anchor_y)
                effect = button.graphicsEffect()
                if effect is not None:
                    effect.setOpacity(1.0 if opened else 0.0)
                button.setVisible(opened)
            self.more_button.raise_()
            return
        group = QParallelAnimationGroup(self)
        for button, x, y in targets:
            effect = button.graphicsEffect()
            end = QPoint(x, y) if opened else home
            if opened and not button.isVisible():
                button.move(anchor_x, anchor_y)
                if effect is not None:
                    effect.setOpacity(0.0)
            if opened:
                button.show()
                button.raise_()
            move = QPropertyAnimation(button, b"pos", group)
            move.setDuration(240)
            move.setStartValue(button.pos())
            move.setEndValue(end)
            move.setEasingCurve(QEasingCurve.Type.OutCubic)
            group.addAnimation(move)
            if effect is not None:
                fade = QPropertyAnimation(effect, b"opacity", group)
                fade.setDuration(200)
                fade.setStartValue(float(effect.opacity()))
                fade.setEndValue(1.0 if opened else 0.0)
                fade.setEasingCurve(QEasingCurve.Type.OutCubic)
                group.addAnimation(fade)
        self.more_button.raise_()
        if not opened:
            group.finished.connect(self._hide_closed_cover_actions)
        self._cover_anim = group
        group.start()

    def _hide_closed_cover_actions(self):
        if self._cover_open:
            return
        for button in (self.replace_icon_button, self.delete_icon_button, self.save_icon_button):
            button.hide()

    def cover_menu(self, pos):
        menu = prepare_menu(self.cover_label)
        menu.addAction(make_icon("replace"), "Заменить").triggered.connect(lambda checked=False: QTimer.singleShot(0, self.replace_cover))
        menu.addAction(make_icon("trash"), "Удалить").triggered.connect(lambda checked=False: QTimer.singleShot(0, self.delete_cover))
        menu.addAction(make_icon("download"), "Скачать").triggered.connect(lambda checked=False: QTimer.singleShot(0, self.save_cover))
        menu.exec(self.cover_label.mapToGlobal(pos))

    def on_field_edited(self, col):
        if self._filling_fields or self._loading:
            return
        edit = self.tag_edits[col]
        text = edit.text().strip()
        if self._field_mixed.get(col) and text == "":
            return
        rows = self.selected_rows()
        if not rows:
            return
        self._writing_fields = True
        for row in rows:
            cell = self.table.item(row, col)
            if cell is None:
                cell = QTableWidgetItem(text)
                self.table.setItem(row, col, cell)
            elif cell.text() != text:
                cell.setText(text)
        self._writing_fields = False
        self._field_mixed[col] = False
        edit.setPlaceholderText("")

    def show_placeholder(self):
        pixmap = QPixmap(str(PLACEHOLDER_PATH))
        self.cover_label.setText("")
        self.cover_label.setPixmap(rounded_cover(pixmap))

    def show_selected_cover(self):
        if self._loading:
            return
        self.fill_tag_fields()
        rows = self.selected_rows()
        if not rows:
            self.show_placeholder()
            return
        data = extract_cover(self.file_paths[rows[0]])
        if not data:
            self.show_placeholder()
            return
        pixmap = QPixmap()
        pixmap.loadFromData(data)
        self.cover_label.setText("")
        self.cover_label.setPixmap(rounded_cover(pixmap))

    def replace_cover(self):
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Нет файла", "Сначала выбери трек в таблице.")
            return
        image_path, _ = QFileDialog.getOpenFileName(self, "Выбери картинку", "", "Картинки (*.jpg *.jpeg *.png)")
        if not image_path:
            return
        image_bytes = Path(image_path).read_bytes()
        saved = 0
        errors = []
        for row in rows:
            path = self.file_paths[row]
            try:
                embed_cover(path, image_bytes, self.read_tags(path))
                saved += 1
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
        try:  # mix_cover_auto
            import json
            mix_flag = self.file_paths[0].parent / ".musictagger-mix"
            if mix_flag.exists():
                mix_meta = json.loads(mix_flag.read_text(encoding="utf-8"))
                mix_meta["cover_source"] = "custom"
                mix_flag.write_text(json.dumps(mix_meta, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as exc:
            log_problem("отметка своей обложки в .musictagger-mix", exc)
        self.show_selected_cover()
        if errors:
            QMessageBox.warning(self, "Обложка записана с ошибками", f"Записано файлов: {saved}\n\n" + "\n".join(errors[:8]))
        else:
            QMessageBox.information(self, "Готово", f"Обложка записана в файлов: {saved}")

    def save_cover(self):
        rows = self.selected_rows()
        if len(rows) != 1:
            QMessageBox.information(self, "Нет файла", "Выбери один трек.")
            return
        path = self.file_paths[rows[0]]
        data = extract_cover(path)
        if not data:
            QMessageBox.information(self, "Нет обложки", "В этом файле нет картинки.")
            return
        ext = "png" if data.startswith(b"\x89PNG") else "jpg"
        dest, _ = QFileDialog.getSaveFileName(
            self, "Сохранить обложку", str(path.with_name("cover." + ext)), "Картинки (*.jpg *.jpeg *.png)"
        )
        if not dest:
            return
        Path(dest).write_bytes(data)
        QMessageBox.information(self, "Готово", "Обложка сохранена.")

    def delete_cover(self):
        rows = self.selected_rows()
        if not rows:
            QMessageBox.information(self, "Нет файла", "Сначала выбери трек.")
            return
        question = "Удалить обложку?" if len(rows) == 1 else f"Удалить обложку у файлов: {len(rows)}?"
        answer = QMessageBox.question(
            self,
            "Удалить обложку",
            question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed = 0
        errors = []
        for row in rows:
            path = self.file_paths[row]
            if not extract_cover(path):
                continue
            try:
                clear_cover(path)
                removed += 1
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
        self.show_selected_cover()
        if errors:
            QMessageBox.warning(self, "Обложка удалена с ошибками", f"Удалено: {removed}\n\n" + "\n".join(errors[:8]))
        elif removed:
            QMessageBox.information(self, "Готово", f"Обложка удалена. Файлов: {removed}")
        else:
            QMessageBox.information(self, "Нет обложки", "В выбранных файлах нет картинки.")

    def mark_row_clean(self, row):
        self.original[row] = self.row_values(row)
        for col in range(1, len(COLUMN_LABELS)):
            cell = self.table.item(row, col)
            if cell:
                cell.setBackground(CLEAR)
        self.refresh_save_action()

    def refresh_save_action(self):
        self.save_action.setEnabled(
            any(self.row_values(r) != self.original[r] for r in range(len(self.file_paths)))
        )

    def row_values(self, row):
        values = []
        for col in range(1, len(COLUMN_LABELS)):
            cell = self.table.item(row, col)
            values.append(cell.text().strip() if cell else "")
        return tuple(values)

    def commit_edits(self):
        self.setFocus()
        QApplication.processEvents()

    def on_item_changed(self, item):
        item.setToolTip(item.text())
        if self._loading or item.column() == 0:
            return
        row = item.row()
        changed = self.row_values(row) != self.original[row]
        item.setBackground(DIRTY if changed else CLEAR)
        self.refresh_save_action()
        if not self._writing_fields and row in self.selected_rows():
            self.fill_tag_fields()

    def save_changes(self):
        self.commit_edits()
        self._mix_fixes_remembered = 0
        saved = 0
        self.rebuilt = 0
        errors = []
        self._loading = True
        for row, path in enumerate(self.file_paths):
            current = self.row_values(row)
            if current == self.original[row]:
                continue
            try:
                self.write_tags(path, current)
                fresh = self.read_tags(path)
                bad = []
                labels = COLUMN_LABELS[1:]
                for label, want, got in zip(labels, current, fresh):
                    if want and not same_tag(label, want, got):
                        bad.append(f"{label}: в файле {got!r}")
                if bad:
                    raise RuntimeError("проверка не прошла: " + "; ".join(bad))
                if (
                    self.is_chapter_mix()
                    and len(current) > 1
                    and len(self.original[row]) > 1
                    and self.remember_mix_title(row, self.original[row][1], current[1])
                ):
                    self._mix_fixes_remembered = getattr(self, "_mix_fixes_remembered", 0) + 1
                self.original[row] = current
                for col, value in enumerate(current, start=1):
                    cell = self.table.item(row, col)
                    if cell:
                        cell.setText(value)
                        cell.setBackground(CLEAR)
                saved += 1
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
        self._loading = False
        self.refresh_save_action()
        if errors:
            QMessageBox.warning(self, "Сохранено с ошибками", f"Сохранено файлов: {saved}\n\n" + "\n".join(errors[:8]))
        elif saved:
            extra = ""
            if self.rebuilt:
                extra = f"\n\nБитых файлов пересобрано: {self.rebuilt}. Пустые клетки старые теги не стёрли."
            remembered = getattr(self, "_mix_fixes_remembered", 0)
            if remembered:
                extra += f"\n\nЗапомнил названий для этого микса: {remembered}"
            QMessageBox.information(self, "Готово", f"Сохранено файлов: {saved}{extra}")
        else:
            QMessageBox.information(self, "Нет изменений", "Дважды кликни по ячейке, измени текст и нажми Cmd+S.")

    def mix_album_artist(self):  # mix_albumartist3
        counts = {}
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 1)
            name = main_credit(item.text() if item else "")
            if name:
                counts[name] = counts.get(name, 0) + 1
        if not counts:
            return ""
        return max(counts.items(), key=lambda pair: pair[1])[0]

    def write_tags(self, path: Path, values):
        values = list(values)
        if self.is_chapter_mix():
            anchor = self.mix_album_artist() or getattr(self, "_mix_anchor_hint", "")
            if anchor and len(values) > 6:
                values[6] = anchor
            if len(values) > 1 and values[1]:
                values[1] = tidy_title_punct(values[1])
            for tidy_i in (0, 6):
                if len(values) > tidy_i and values[tidy_i]:
                    values[tidy_i] = tidy_artist_credit(re.sub(r"\s+", " ", str(values[tidy_i])).strip())
        if path.suffix.lower() in MP4_SUFFIXES:
            try:
                self.write_mp4_mutagen(path, values)
            except Exception as exc:
                if not self.is_broken_mp4(exc):
                    raise
                self.write_mp4_ffmpeg(path, values)
                self.rebuilt += 1
            write_extra_fields(path, values)
        else:
            audio = MutagenFile(str(path), easy=True)
            if audio is None:
                raise RuntimeError("этот формат нельзя записать")
            for key, value in zip(TAG_KEYS, values):
                if value:
                    audio[key] = value
                elif key in audio:
                    del audio[key]
            number = values[5] if len(values) > 5 else ""
            total = values[7] if len(values) > 7 else ""
            album_artist = values[6] if len(values) > 6 else ""
            if number:
                audio["tracknumber"] = f"{number}/{total}" if total else number
            elif "tracknumber" in audio:
                del audio["tracknumber"]
            if album_artist:
                audio["albumartist"] = album_artist
            elif "albumartist" in audio:
                del audio["albumartist"]
            audio.save()
            write_extra_fields(path, values)
        strip_junk_tags(path)
        self.write_row_credits(path, values)

    def write_row_credits(self, path: Path, values):
        try:
            write_credit_tags(path, values[0] if values else "", values[6] if len(values) > 6 else "")
        except Exception as exc:
            log_problem(f"ARTISTS / сборник для {path.name}", exc)

    def is_broken_mp4(self, exc):
        text = str(exc).lower()
        return isinstance(exc, struct.error) or "unpack" in text or "metadata" in text

    def write_mp4_mutagen(self, path: Path, values):
        audio = MP4(str(path))
        if audio.tags is None:
            audio.add_tags()
        for atom, value in zip(MP4_ATOMS, values):
            if value:
                audio[atom] = [value]
            elif atom in audio:
                del audio[atom]
        number = values[5] if len(values) > 5 else ""
        total = values[7] if len(values) > 7 else ""
        album_artist = values[6] if len(values) > 6 else ""
        if number.isdigit():
            audio["trkn"] = [(int(number), int(total) if str(total).isdigit() else 0)]
        elif "trkn" in audio:
            del audio["trkn"]
        if album_artist:
            audio["aART"] = [album_artist]
        elif "aART" in audio:
            del audio["aART"]
        audio.save()

    def write_mp4_ffmpeg(self, path: Path, values):
        ffmpeg = tool_path("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("поставь ffmpeg командой: brew install ffmpeg")
        fd, tmp_name = tempfile.mkstemp(suffix=".m4a", dir=path.parent)
        os.close(fd)
        tmp = Path(tmp_name)
        cmd = [
            ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(path), "-map", "0", "-c", "copy", "-map_metadata", "-1",
        ]
        for key, value in zip(TAG_KEYS, values):
            if value:
                cmd.extend(["-metadata", f"{key}={value}"])
        if len(values) > 5 and values[5]:
            total = values[7] if len(values) > 7 and values[7] else ""
            shown = f"{values[5]}/{total}" if total else values[5]
            cmd.extend(["-metadata", f"track={shown}"])
        if len(values) > 6 and values[6]:
            cmd.extend(["-metadata", f"album_artist={values[6]}"])
        cmd.extend(["-f", "mp4", str(tmp)])
        try:
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
                detail = (result.stderr or "").strip().splitlines()
                tail = detail[-3:] if detail else ["ffmpeg не смог записать файл"]
                raise RuntimeError(" ".join(tail))
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
