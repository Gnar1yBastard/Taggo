if __name__ == "__main__":
    import sys as _boot_sys
    from pathlib import Path as _BootPath
    if len(_boot_sys.argv) > 2 and _boot_sys.argv[1] == "--dj-worker":
        # the built app has no separate python: it starts itself as the DJ analysis worker
        import runpy as _boot_runpy
        _boot_sys.argv = _boot_sys.argv[2:]
        _boot_runpy.run_path(_boot_sys.argv[0], run_name="__main__")
        _boot_sys.exit(0)
    # updates: start a newer downloaded version of this code if there is one (see updater.py)
    _boot_sys.path.insert(0, str(_BootPath(__file__).resolve().parent))
    import updater as _boot_updater
    _boot_updater.boot(__file__)

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from PyQt6.QtCore import pyqtSignal, QPointF, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QIcon,
    QPainter,
    QPalette,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from mutagen.mp4 import MP4

import updater
from taggo_base import (
    accent_color, app_settings, bundled_bin_dir, BUTTON_HOVER, COLUMN_LABELS, COVER_BTN,
    COVER_ICON_PX, COVER_SIZE, DEFAULT_COLUMN_ORDER, DEFAULT_COLUMN_WIDTH, DJ_COLUMN_ORDER,
    DJ_COLUMNS, DJ_ONLY_FIELDS, DJ_PANEL_FIELDS, GENIUS_UA, HoverIcon, http_bytes, ICON_PX,
    log_problem, LyricsView, make_icon, PANEL_FIELDS, QuietStderr, SilentDownloadLog,
    style_button, tinted_icon, tool_path, ToolbarButton,
)
from taggo_media import (
    prepare_menu,
)
from taggo_tags import (
    analyze_many,
)
from taggo_widgets import (
    DJ_AVAILABLE, DJ_NATIVE, vinyl_pixmap,
)
from taggo_queue import (
    QueueMixin,
)
from taggo_table import (
    TableMixin,
)
from taggo_lookup import (
    LookupMixin,
)
from taggo_mix import (
    MixMixin,
)


class MainWindow(QueueMixin, TableMixin, LookupMixin, MixMixin, QMainWindow):
    # most methods live in the mixins: taggo_queue, taggo_table, taggo_lookup, taggo_mix
    queue_note = pyqtSignal(object, str)

    queue_call = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Taggo")
        self.setMinimumSize(960, 480)
        self.file_paths = []
        self.original = []
        self._loading = False
        self._filling_fields = False
        self._writing_fields = False
        self._field_mixed = {}
        self.rebuilt = 0

        self.table = QTableWidget()
        self.table.setColumnCount(len(COLUMN_LABELS))
        self.table.setHorizontalHeaderLabels(COLUMN_LABELS)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QTableWidget.EditTrigger.DoubleClicked
            | QTableWidget.EditTrigger.EditKeyPressed
        )
        self.table.itemChanged.connect(self.on_item_changed)
        self.table.itemSelectionChanged.connect(self.show_selected_cover)
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.table.viewport().setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSectionsMovable(True)
        header.setSortIndicatorShown(True)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(36)
        for column, width in DEFAULT_COLUMN_WIDTH.items():
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(column, width)
        header.sectionClicked.connect(self.sort_by_column)
        header.sectionDoubleClicked.connect(self.reset_column_width)
        header.sectionHandleDoubleClicked.connect(self.reset_column_width)
        header.sectionMoved.connect(self.save_header_state)
        header.sectionResized.connect(self.save_header_state)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self.column_menu)
        self._header_ready = False
        self._pending_sort = None
        if not self.restore_header_state():
            for visual, logical in enumerate(DEFAULT_COLUMN_ORDER):
                current = header.visualIndex(logical)
                if current != visual:
                    header.moveSection(current, visual)
        settings = app_settings()
        if not settings.value("key_bpm_columns_v1", False, type=bool):
            # KEY and BPM arrived on 2026-12-08: put them before FILENAME in an older saved layout
            for logical in (9, 10):
                header.moveSection(header.visualIndex(logical), header.visualIndex(0))
                self.table.setColumnHidden(logical, False)
            settings.setValue("key_bpm_columns_v1", True)
            self._header_ready = True
            self.save_header_state()
        self._header_ready = True
        self._sort_column = 6
        self._sort_order = Qt.SortOrder.AscendingOrder

        self.cover_box = QWidget()
        self.cover_box.setFixedSize(COVER_SIZE, COVER_SIZE)
        self.cover_label = QLabel(self.cover_box)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setFixedSize(COVER_SIZE, COVER_SIZE)
        self.cover_label.setStyleSheet("background: transparent;")
        self.cover_label.mouseDoubleClickEvent = lambda event: self.replace_cover()
        self.cover_label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.cover_label.customContextMenuRequested.connect(self.cover_menu)
        self.show_placeholder()

        cover_btn_style = (
            "QPushButton { background: rgba(24,24,24,230); border: 1px solid rgba(255,255,255,40);"
            " border-radius: {r}px; }"
            "QPushButton:hover { background: rgba(52,52,52,245); border-color: rgba(255,255,255,90); }"
            "QPushButton:pressed { background: rgba(70,70,70,250); }"
        ).replace("{r}", str(COVER_BTN // 2))

        self._cover_open = False
        self._cover_anim = None

        def cover_button(kind, handler):
            button = QPushButton(self.cover_box)
            button.setIcon(make_icon(kind))
            button.setIconSize(QSize(COVER_ICON_PX, COVER_ICON_PX))
            button.setFixedSize(COVER_BTN, COVER_BTN)
            button.setStyleSheet(cover_btn_style)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            if kind == "trash":
                HoverIcon(button, make_icon(kind), tinted_icon(make_icon(kind), BUTTON_HOVER["danger"][0], COVER_ICON_PX))
            button.clicked.connect(handler)
            button.hide()
            effect = QGraphicsOpacityEffect(button)
            effect.setOpacity(0.0)
            button.setGraphicsEffect(effect)
            return button

        anchor_x = COVER_SIZE - COVER_BTN - 12
        anchor_y = COVER_SIZE - COVER_BTN - 14
        self.replace_icon_button = cover_button("replace", self.replace_cover)
        self.delete_icon_button = cover_button("trash", self.delete_cover)
        self.save_icon_button = cover_button("download", self.save_cover)
        for button in (self.replace_icon_button, self.delete_icon_button, self.save_icon_button):
            button.move(anchor_x, anchor_y)

        self.more_button = QPushButton(self.cover_box)
        self.more_button.setIcon(make_icon("more"))
        self.more_button.setIconSize(QSize(COVER_ICON_PX, COVER_ICON_PX))
        self.more_button.setFixedSize(COVER_BTN, COVER_BTN)
        self.more_button.setStyleSheet(cover_btn_style)
        self.more_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_button.clicked.connect(self.toggle_cover_actions)
        self.more_button.move(anchor_x, anchor_y)
        self.more_button.hide()
        self.more_button.raise_()

        self.file_label = QLabel("Файл не выбран")
        self.file_label.setWordWrap(False)
        self.file_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.file_label.setFixedWidth(COVER_SIZE)
        self.file_label.setFixedHeight(30)
        self.file_label.setStyleSheet("QLabel { color: #f1f1f1; font-size: 14px; font-weight: 600; padding: 6px 0 0 0; margin: 0; }")
        self.file_label.setIndent(0)

        self.tag_edits = {}
        fields = QVBoxLayout()
        fields.setContentsMargins(0, 10, 0, 0)
        fields.setSpacing(2)
        self.tag_field_rows = {}
        pairs = {4: 5, 6: 8, 9: 10}  # YEAR+GENRE, TRACK+TOTALTRACKS, KEY+BPM share a row
        captions = {8: "TOTAL", 7: "ALBUM ARTIST"}
        for col, title in PANEL_FIELDS:
            label = QLabel(captions.get(col, title))
            label.setStyleSheet("QLabel { font-size: 10px; font-weight: 600; color: #8a8a8a; letter-spacing: 1px; }")
            edit = QLineEdit()
            edit.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            edit.setPlaceholderText("выбери трек")
            edit.editingFinished.connect(lambda col=col: self.on_field_edited(col))
            self.tag_edits[col] = edit
            holder = QWidget()
            holder_layout = QVBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 8)
            holder_layout.setSpacing(4)
            holder_layout.addWidget(label)
            holder_layout.addWidget(edit)
            self.tag_field_rows[col] = holder
        partners = set(pairs.values())
        for col, _title in PANEL_FIELDS:
            if col in partners:
                continue
            if col in pairs:
                row_layout = QHBoxLayout()
                row_layout.setSpacing(8)
                row_layout.addWidget(self.tag_field_rows[col], 1)
                row_layout.addWidget(self.tag_field_rows[pairs[col]], 1)
                fields.addLayout(row_layout)
            else:
                fields.addWidget(self.tag_field_rows[col])
        lyrics_caption = QLabel("LYRICS")
        self.lyrics_caption = lyrics_caption
        lyrics_caption.setStyleSheet("QLabel { font-size: 10px; font-weight: 600; color: #8a8a8a; letter-spacing: 1px; }")
        self.lyrics_view = LyricsView()
        self.lyrics_view.setReadOnly(True)
        self.lyrics_view.setFixedHeight(120)
        self.lyrics_view.setPlaceholderText("выбери трек")
        self.lyrics_view.setStyleSheet(
            "QTextEdit { background: #1d1d1d; color: #e8e8e8; border: 1px solid #333333;"
            " border-radius: 8px; padding: 6px 8px; font-size: 13px; }"
            "QTextEdit[empty=\"true\"] { color: #777777; }"
        )
        fields.addWidget(lyrics_caption)
        fields.addWidget(self.lyrics_view)

        side = QWidget()
        side.setObjectName("tagSide")
        side.setFixedWidth(COVER_SIZE + 24)
        side.setStyleSheet(
            "QWidget#tagSide { background: #141414; }"
            "QLabel { color: #c8c8c8; }"
            "QLineEdit { background: #1d1d1d; color: #f1f1f1; border: 1px solid #333333;"
            " border-radius: 8px; padding: 6px 10px; font-size: 13px; min-height: 20px; }"
            "QLineEdit:hover { border-color: #474747; }"
            f"QLineEdit:focus {{ border: 1px solid {accent_color().name()}; background: #202020; }}"
            "QLineEdit:disabled { color: #6a6a6a; background: #191919; border-color: #2a2a2a; }"
        )
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(12, 12, 12, 12)
        side_layout.addWidget(self.cover_box, 0, Qt.AlignmentFlag.AlignHCenter)
        side_layout.addWidget(self.file_label)
        side_layout.addLayout(fields)
        side_layout.addStretch()
        side_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFixedWidth(COVER_SIZE + 36)
        scroll.setWidget(side)
        scroll.setStyleSheet(
            "QScrollArea { background: #141414; border: none; }"
            "QScrollBar:vertical { background: #141414; width: 10px; margin: 0; }"
            "QScrollBar::handle:vertical { background: #3a3a3a; border-radius: 4px; min-height: 24px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )

        self.tools = QToolBar()
        self.tools.setMovable(False)
        self.tools.setFloatable(False)
        self.tools.setStyleSheet(
            "QToolBar { background: #1b1b1b; border: none; spacing: 6px; padding: 8px; }"
        )
        # "Текст" and "Очистить теги" moved from a drop-down into the "Найти теги" window (second row of tiles)
        find_button = ToolbarButton("search", "Найти теги", "Найти теги, текст или очистить")
        find_button.clicked.connect(lambda checked=False: QTimer.singleShot(0, self.lookup_tags))
        rename_menu = prepare_menu(self)
        rename_menu.addAction(make_icon("tags"), "Имя из тегов").triggered.connect(lambda checked=False: QTimer.singleShot(0, lambda: self.rename_rows(False)))
        rename_menu.addAction(make_icon("numbers"), "С номером").triggered.connect(lambda checked=False: QTimer.singleShot(0, lambda: self.rename_rows(True)))
        download_button = ToolbarButton("download", "Скачать", "Скачать трек или плейлист")
        download_button.clicked.connect(self.open_download)
        for button in (
            find_button,
            download_button,
            ToolbarButton("replace", "Переименовать", "Переименовать файл по тегам", rename_menu),
        ):
            self.tools.addWidget(button)
        # a toggle button lit like the chosen mode tile; keeps the checkbox API (isChecked / toggled)
        self.dj_view_box = QPushButton(" DJ mode")
        self.dj_view_box.setCheckable(True)
        self.dj_view_box.setIcon(QIcon(vinyl_pixmap(ICON_PX * 2, "#e6e6e6")))
        self.dj_view_box.setIconSize(QSize(ICON_PX, ICON_PX))
        self.dj_view_box.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dj_view_box.setToolTip("Показывать только номер, название, артиста, тональность (Camelot), BPM и жанр")
        self.dj_view_box.setFixedHeight(download_button.height())
        lit = accent_color().name()
        self.dj_view_box.setStyleSheet(
            "QPushButton { color: #f2f2f2; background: #262626; border: 1px solid #383838;"
            " border-radius: 8px; padding: 0 14px; font-size: 13px; }"
            "QPushButton:hover { background: #303030; border-color: #4d4d4d; }"
            f"QPushButton:checked {{ background: #1f2a20; border: 2px solid {lit}; color: #ffffff; padding: 0 13px; }}"
            f"QPushButton:checked:hover {{ background: #24321f; }}"
        )
        self.dj_view_box.setChecked(app_settings().value("tags_dj_view", False, type=bool))
        self.dj_view_box.toggled.connect(self.set_dj_view)
        gap = QWidget()
        gap.setFixedWidth(10)
        self.tools.addWidget(gap)
        self.tools.addWidget(self.dj_view_box)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(self.tools)
        right_layout.addWidget(self.table, 1)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(scroll, 0)
        layout.addWidget(right, 1)
        self.setCentralWidget(central)
        self.install_queue()
        self.setAcceptDrops(True)
        for widget in (self.table, self.table.viewport(), side, scroll, scroll.viewport(), self.cover_box, central):
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)
        self.create_menu()
        self.fill_tag_fields()
        self.set_dj_view(self.dj_view_box.isChecked(), remember=False)

    def set_dj_view(self, on, remember=True):
        """DJ mode view: hide every column and side field that DJ mode does not write; the normal layout comes back untouched."""
        on = bool(on)
        if remember:
            app_settings().setValue("tags_dj_view", on)
        header = self.table.horizontalHeader()
        self._header_ready = False
        try:
            if on and not getattr(self, "_dj_view_on", False):
                self._normal_header = (
                    [header.logicalIndex(v) for v in range(header.count())],
                    {col: self.table.isColumnHidden(col) for col in range(self.table.columnCount())},
                )
                for col in range(self.table.columnCount()):
                    self.table.setColumnHidden(col, col not in DJ_COLUMNS)
                for visual, logical in enumerate(DJ_COLUMN_ORDER):
                    current = header.visualIndex(logical)
                    if current != visual:
                        header.moveSection(current, visual)
            elif not on and getattr(self, "_dj_view_on", False):
                state = getattr(self, "_normal_header", None)
                if state is not None:
                    order, hidden = state
                    for col, flag in hidden.items():
                        self.table.setColumnHidden(col, flag)
                    for visual, logical in enumerate(order):
                        current = header.visualIndex(logical)
                        if current != visual:
                            header.moveSection(current, visual)
            if not on:
                for col in DJ_ONLY_FIELDS:  # KEY and BPM belong to the DJ view only
                    self.table.setColumnHidden(col, True)
        finally:
            self._header_ready = True
        self._dj_view_on = on
        for col, holder in self.tag_field_rows.items():
            holder.setVisible(col in DJ_PANEL_FIELDS if on else col not in DJ_ONLY_FIELDS)
        self.lyrics_caption.setVisible(not on)
        self.lyrics_view.setVisible(not on)


def selftest():
    """taggo --selftest: checks every part a built app needs, prints one line each, exit code 1 on a failure."""
    failures = []
    # a windowed Windows program has no console: 'Taggo.exe --selftest report.txt' writes the report to a file
    args = sys.argv[sys.argv.index("--selftest") + 1:]
    report = open(args[0], "w", encoding="utf-8") if args and not args[0].startswith("-") else None

    def say(text):
        for stream in (sys.stdout, report):
            if stream is not None:
                print(text, file=stream, flush=True)

    def line(name, ok, detail=""):
        say(f"{'ok  ' if ok else 'FAIL'} {name}: {detail}")
        if not ok:
            failures.append(name)

    line("версия", True, f"Taggo {updater.APP_VERSION}, runtime {updater.RUNTIME}, frozen={bool(getattr(sys, 'frozen', False))}")
    for name in ("ffmpeg", "ffprobe", "deno"):
        path = tool_path(name)
        try:
            first = subprocess.run([path, "-version" if name != "deno" else "--version"], capture_output=True, text=True,
                                   timeout=30).stdout.splitlines()[0] if path else ""
        except Exception as exc:
            first = f"не запускается: {exc}"
        inside = bool(bundled_bin_dir()) and bool(path) and path.startswith(str(bundled_bin_dir()))
        line(name, bool(path) and bool(first) and "не запускается" not in first,
             f"{path} ({'внутри программы' if inside else 'из системы'}) {first[:60]}")
    try:
        import yt_dlp
        import yt_dlp_ejs  # noqa: F401
        line("yt-dlp", True, f"{yt_dlp.version.__version__} из {Path(yt_dlp.__file__).parent}")
    except Exception as exc:
        line("yt-dlp", False, str(exc))
    try:
        updater.verify_signature(b"x", "AA==")
    except ValueError:
        line("подпись обновлений", True, "ed25519 работает")
    except Exception as exc:
        line("подпись обновлений", False, str(exc))
    for name in ("icons/app.png", "dj_worker.py", "mix-aliases.txt", "placeholder.png"):
        line(name, Path(__file__).with_name(name.split("/")[0]).exists(), str(Path(__file__).parent))
    ffmpeg = tool_path("ffmpeg")
    if ffmpeg:
        sample = Path(tempfile.mkdtemp()) / "selftest.m4a"
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=20",
                        "-c:a", "aac", "-b:a", "128k", str(sample)], capture_output=True, timeout=60)
        line("кодирование AAC", sample.exists(), str(sample))
        if sample.exists() and not DJ_AVAILABLE:
            line("DJ-анализ", True, "в этой версии выключен (нет ни essentia, ни deno)")
        if sample.exists() and DJ_AVAILABLE:
            try:
                row = analyze_many([sample], workers=1).get(str(sample)) or {}
                engine = "essentia" if DJ_NATIVE else "essentia.js через deno"
                line(f"DJ-анализ ({engine})", not row.get("error"), f"{row.get('camelot') or row.get('error')} {row.get('bpm') or ''}")
            except Exception as exc:
                line("DJ-анализ", False, str(exc))
        if sample.exists():
            try:
                audio = MP4(str(sample))
                audio["\xa9nam"] = ["selftest"]
                audio.save()
                line("запись тегов", MP4(str(sample)).get("\xa9nam") == ["selftest"], "mutagen")
            except Exception as exc:
                line("запись тегов", False, str(exc))
    try:
        import yt_dlp
        options = {"quiet": True, "no_warnings": True, "skip_download": True, "logger": SilentDownloadLog()}
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info("https://www.youtube.com/watch?v=jNQXAC9IVRw", download=False)
        audio = [f for f in info.get("formats") or [] if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")]
        line("YouTube (yt-dlp + deno)", bool(audio), f"{len(audio)} звуковых дорожек у тестового ролика")
    except Exception as exc:
        line("YouTube (yt-dlp + deno)", False, str(exc)[:200])
    try:
        body = http_bytes("https://genius.com/api/search/multi?q=Playboi+Carti+Sky", GENIUS_UA)
        line("сеть и сертификаты", b"response" in body, f"{len(body)} байт с Genius")
    except Exception as exc:
        line("сеть и сертификаты", False, str(exc))
    say("ИТОГ: " + ("всё работает" if not failures else "сломано: " + ", ".join(failures)))
    if report is not None:
        report.close()
    return 1 if failures else 0


# The colours the program gets from macOS in dark mode, with the green highlight. The whole design was
# made on top of them; Windows gets the same set so both look alike.
MAC_DARK_PALETTE = {
    "": {"WindowText": "#d8ffffff", "Button": "#ff1e1e1e", "Light": "#ff212121", "Midlight": "#ff1f1f1f",
         "Dark": "#ffbfbfbf", "Mid": "#ff151515", "Text": "#d8ffffff", "BrightText": "#ff212121",
         "ButtonText": "#d8ffffff", "Base": "#ff171717", "Window": "#ff1e1e1e", "Shadow": "#ff000000",
         "Highlight": "#ff4a6442", "HighlightedText": "#d8ffffff", "Link": "#ff3586ff", "LinkVisited": "#ffff00ff",
         "AlternateBase": "#ff8e8e8e", "ToolTipBase": "#ff2a2a2a", "ToolTipText": "#d8ffffff",
         "PlaceholderText": "#8cffffff", "Accent": "#ff53b036"},
    "Inactive": {"Highlight": "#ff363636"},
    "Disabled": {"WindowText": "#3fffffff", "Text": "#3fffffff", "ButtonText": "#3fffffff", "Base": "#ff1e1e1e",
                 "Highlight": "#ff363636", "HighlightedText": "#3fffffff"},
}


def mac_like_style():
    """Fusion with three macOS habits: flat table headers with thin light separators, a chevron as the sort
    mark, and no focus box left around the last clicked table cell."""
    from PyQt6.QtWidgets import QAbstractItemView, QProxyStyle, QStyle, QStyleFactory, QStyleOptionHeader

    class MacLikeStyle(QProxyStyle):
        def drawPrimitive(self, element, option, painter, widget=None):
            if element == QStyle.PrimitiveElement.PE_FrameFocusRect and isinstance(widget, QAbstractItemView):
                return
            if element == QStyle.PrimitiveElement.PE_IndicatorHeaderArrow and isinstance(option, QStyleOptionHeader):
                if option.sortIndicator == QStyleOptionHeader.SortIndicator.None_:
                    return
                rect = option.rect
                cx, cy = rect.center().x() + 0.5, rect.center().y() + 0.5
                dy = -2.0 if option.sortIndicator == QStyleOptionHeader.SortIndicator.SortDown else 2.0  # as macOS draws it
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(QPen(QColor(255, 255, 255, 200), 1.4, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.drawPolyline(QPolygonF([QPointF(cx - 4, cy - dy), QPointF(cx, cy + dy), QPointF(cx + 4, cy - dy)]))
                painter.restore()
                return
            super().drawPrimitive(element, option, painter, widget)

        def drawControl(self, element, option, painter, widget=None):
            if element == QStyle.ControlElement.CE_HeaderLabel and isinstance(option, QStyleOptionHeader):
                # white caps centred by their own height: Segoe UI centred as a text box sits low. Bold while the
                # column has selected rows (State_On), as macOS draws it
                font = QFont(painter.font())
                if option.state & QStyle.StateFlag.State_On:
                    font.setWeight(QFont.Weight.Bold)
                metrics = QFontMetricsF(font)
                rect = option.rect
                text = metrics.elidedText(option.text, Qt.TextElideMode.ElideRight, rect.width())
                width = metrics.horizontalAdvance(text)
                align = option.textAlignment
                if align & Qt.AlignmentFlag.AlignLeft:
                    x = rect.left()
                elif align & Qt.AlignmentFlag.AlignRight:
                    x = rect.right() + 1 - width
                else:
                    x = rect.left() + (rect.width() - width) / 2
                middle = rect.top() + rect.height() / 2 - 0.5  # the section's last pixel row is its dark bottom line
                baseline = round(middle + metrics.capHeight() / 2)
                painter.save()
                painter.setFont(font)
                painter.setPen(QColor("#ffffff") if option.state & QStyle.StateFlag.State_Enabled else QColor(255, 255, 255, 64))
                painter.drawText(QPointF(round(x), baseline), text)
                painter.restore()
                return
            if element == QStyle.ControlElement.CE_HeaderSection:
                rect = option.rect
                painter.save()
                painter.fillRect(rect, QColor("#1e1e1e"))
                painter.fillRect(rect.left(), rect.bottom(), rect.width(), 1, QColor("#141414"))
                painter.fillRect(rect.right(), rect.top() + 2, 1, max(0, rect.height() - 5), QColor("#bfbfbf"))
                painter.restore()
                return
            super().drawControl(element, option, painter, widget)

        def sizeFromContents(self, kind, option, size, widget=None):
            got = super().sizeFromContents(kind, option, size, widget)
            if kind == QStyle.ContentsType.CT_HeaderSection:
                got.setHeight(max(got.height(), 23))
            return got

    return MacLikeStyle(QStyleFactory.create("Fusion"))


def use_mac_look(app):
    """Windows (and Linux): Fusion draws exactly what the style sheets say, unlike the native Windows 11 style
    (it boxes every table cell), and the palette is the macOS dark one."""
    global _MAC_LIKE_STYLE
    _MAC_LIKE_STYLE = mac_like_style()  # kept here: Qt must not lose the Python object
    app.setStyle(_MAC_LIKE_STYLE)
    palette = QPalette()
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
        colours = dict(MAC_DARK_PALETTE[""])
        colours.update(MAC_DARK_PALETTE.get(group.name, {}))
        for role, value in colours.items():
            palette.setColor(group, getattr(QPalette.ColorRole, role), QColor(value))
    app.setPalette(palette)
    lists = QPalette(palette)  # macOS paints the selected row of a focused table in a brighter green
    lists.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight, QColor("#378420"))
    app.setPalette(lists, "QAbstractItemView")
    font = QFont("Segoe UI" if sys.platform == "win32" else app.font().family())
    font.setPixelSize(13)  # macOS draws its 13 pt system font 13 px high
    app.setFont(font)
    # thin scroll bars without arrows, like the macOS ones (widgets with their own style keep it)
    app.setStyleSheet(
        "QScrollBar:horizontal { height: 12px; background: transparent; border: none; }"
        "QScrollBar:vertical { width: 12px; background: transparent; border: none; }"
        "QScrollBar::handle:horizontal { background: #5a5a5a; border-radius: 4px; min-width: 32px; margin: 2px; }"
        "QScrollBar::handle:vertical { background: #5a5a5a; border-radius: 4px; min-height: 32px; margin: 2px; }"
        "QScrollBar::handle:hover { background: #7a7a7a; }"
        "QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; background: none; }"
        "QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }"
    )
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)  # dark window title bar
    except Exception:
        pass


def main():
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    sys.stderr = QuietStderr(sys.stderr)
    app = QApplication(sys.argv)
    app.setApplicationName("Taggo")
    if sys.platform == "darwin":
        app.setApplicationDisplayName("Taggo")  # elsewhere Qt would add ' - Taggo' to every window title
    else:
        use_mac_look(app)
    icon_file = Path(__file__).with_name("icons") / "app.png"
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))  # the Dock shows it too while the program runs
    window = MainWindow()
    window.showMaximized()
    window.restore_last_folder()
    try:
        window.install_updates()
        app.aboutToQuit.connect(updater.mark_started)
    except Exception as exc:
        log_problem("запуск обновлений", exc)
    sys.exit(app.exec())


if not globals().get("_lookup_busy_wrapped") and "MainWindow" in globals():
    _lookup_busy_wrapped = True
    _lookup_selected_orig = MainWindow.lookup_selected

    def _lookup_selected_live(self, auto=False):
        if getattr(self, "_lookup_busy", False):
            return
        self._lookup_busy = True
        try:
            return _lookup_selected_orig(self, auto)
        finally:
            self._lookup_busy = False

    MainWindow.lookup_selected = _lookup_selected_live
    if hasattr(MainWindow, "open_lyrics"):
        _open_lyrics_orig = MainWindow.open_lyrics

        def _open_lyrics_live(self, *args, **kwargs):
            if getattr(self, "_lookup_busy", False):
                return
            self._lookup_busy = True
            try:
                return _open_lyrics_orig(self, *args, **kwargs)
            finally:
                self._lookup_busy = False

        MainWindow.open_lyrics = _open_lyrics_live


if not globals().get("_queue_drop_wrapped") and "MainWindow" in globals():
    _queue_drop_wrapped = True
    _drop_urls_orig = MainWindow.drop_urls

    def _drop_urls_live(self, urls):
        # a folder dropped on «Главная» opens on «Теги», like «Открыть папку» (it used to wait in the queue
        # without a word and get tagged on the next «Старт»)
        return _drop_urls_orig(self, urls)

    MainWindow.drop_urls = _drop_urls_live


def _updates_install(self):
    """Banner on top of the window, the start-up check, and 'the new code works' after a few seconds."""
    if getattr(self, "_update_banner", None) is not None:
        return
    tabs = self.takeCentralWidget()
    holder = QWidget()
    lay = QVBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    banner = QFrame()
    banner.setObjectName("updateBanner")
    banner.setStyleSheet(
        "QFrame#updateBanner { background: #1d2a22; border-bottom: 1px solid #2f4a39; }"
        "QLabel { color: #e8e8e8; font-size: 13px; background: transparent; }"
    )
    row = QHBoxLayout(banner)
    row.setContentsMargins(16, 8, 12, 8)
    row.setSpacing(8)
    self._update_label = QLabel()
    self._update_label.setWordWrap(True)
    row.addWidget(self._update_label, 1)
    self._update_buttons = QHBoxLayout()
    self._update_buttons.setSpacing(8)
    row.addLayout(self._update_buttons)
    banner.hide()
    lay.addWidget(banner)
    if tabs is not None:
        lay.addWidget(tabs, 1)
    self.setCentralWidget(holder)
    self._update_banner = banner
    QTimer.singleShot(8000, updater.mark_started)
    QTimer.singleShot(4000, self._updates_startup)


def _updates_banner(self, text, buttons=(), closable=True):
    banner = getattr(self, "_update_banner", None)
    if banner is None:
        return
    while self._update_buttons.count():
        item = self._update_buttons.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
    self._update_label.setText(text)
    for title, handler, role in buttons:
        button = style_button(QPushButton(title), role)
        button.clicked.connect(lambda checked=False, fn=handler: fn())
        self._update_buttons.addWidget(button)
    if closable:
        close = style_button(QPushButton("Позже" if buttons else "Закрыть"), "secondary")
        close.clicked.connect(lambda checked=False: self._update_banner.hide())
        self._update_buttons.addWidget(close)
    banner.show()


def _updates_in_background(self, work, done):
    def run():
        try:
            result = work()
        except Exception as exc:
            result = {"error": str(exc) or exc.__class__.__name__}
        self.queue_call.emit(lambda: done(result))
    threading.Thread(target=run, daemon=True).start()


def _updates_startup(self):
    notice = updater.take_fallback_notice()
    if notice:
        self._updates_banner(
            f"Версия {notice.get('version')} не запустилась ({notice.get('why')}), "
            f"вернул предыдущую. Когда выйдет исправление, программа предложит его сама."
        )
    auto = app_settings().value("auto_updates", True, type=bool)
    if auto and updater.check_due():
        self.check_updates(manual=False)


def _updates_work():
    """Off the UI thread: the loader is updated right away (it breaks often and quietly),
    the program itself is only looked up."""
    result = {}
    try:
        info = updater.check_ytdlp()
        result["ytdlp_latest"] = info.get("latest")
        if info.get("newer"):
            result["ytdlp"] = updater.install_ytdlp(info)
    except Exception as exc:
        result["ytdlp_error"] = str(exc) or exc.__class__.__name__
        updater.log("проверка yt-dlp: " + result["ytdlp_error"])
    try:
        result["code"] = updater.check_code()
    except Exception as exc:
        result["code_error"] = str(exc) or exc.__class__.__name__
        updater.log("проверка программы: " + result["code_error"])
    if "ytdlp_error" not in result or "code_error" not in result:
        updater.note_checked()
    return result


def _check_updates(self, manual=False):
    if getattr(self, "_update_checking", False):
        return
    self._update_checking = True
    if manual:
        self._updates_banner("Проверяю обновления…", closable=False)

    def done(result):
        self._update_checking = False
        self._updates_show_result(result, manual)

    self._updates_in_background(_updates_work, done)


def _updates_show_result(self, result, manual):
    loader = ""
    if result.get("ytdlp"):
        live = "yt_dlp" not in sys.modules
        if live:
            updater.activate_ytdlp()
        loader = f"Загрузчик обновлён до {result['ytdlp']}" + (
            "." if live else ", заработает со следующего скачивания."
        )
    code = result.get("code") or {}
    status = code.get("status")
    manifest = code.get("manifest") or {}
    version = code.get("version") or ""
    if status == "newer":
        text = f"Вышла версия {version} (у тебя {updater.APP_VERSION})."
        if loader:
            text += " " + loader
        buttons = []
        if (manifest.get("notes") or "").strip():
            buttons.append(("Что нового", lambda: self._updates_notes(manifest), "secondary"))
        buttons.append(("Обновить", lambda: self._updates_install_code(manifest), "primary"))
        self._updates_banner(text, buttons)
        return
    if status == "app":
        page = manifest.get("page") or updater.release_page()
        why, can = updater.can_replace_app()
        if updater.app_package(manifest) and can:
            text = f"Вышла версия {version}: программа обновится целиком (Python, ffmpeg и прочее внутри)."
            buttons = []
            if (manifest.get("notes") or "").strip():
                buttons.append(("Что нового", lambda: self._updates_notes(manifest), "secondary"))
            buttons.append(("Обновить", lambda: self._updates_prepare_app(manifest), "primary"))
        else:
            text = f"Вышла версия {version}: для неё нужно скачать программу целиком."
            if updater.app_package(manifest) and why:
                text += f" Сама не обновится: {why}."
            buttons = [("Открыть страницу", lambda: QDesktopServices.openUrl(QUrl(page)), "primary")] if page else []
        if loader:
            text += " " + loader
        self._updates_banner(text, buttons)
        return
    if loader:
        restart = [] if "yt_dlp" not in sys.modules else [("Перезапустить", self._updates_restart, "primary")]
        self._updates_banner(loader, restart)
        return
    if not manual:
        return
    lines = [f"Taggo {updater.APP_VERSION}", f"Загрузчик yt-dlp {updater.active_ytdlp_version() or '?'}"]
    problems = []
    if result.get("ytdlp_error"):
        problems.append("загрузчик: " + result["ytdlp_error"])
    if result.get("code_error"):
        problems.append("программа: " + result["code_error"])
    if status == "staged" or code.get("staged"):
        self._updates_banner(
            f"Версия {code.get('staged')} уже скачана и заработает после перезапуска.",
            [("Перезапустить", self._updates_restart, "primary")],
        )
        return
    if status == "off":
        problems.append("обновления программы появятся, когда подключим GitHub")
    elif status == "dev":
        problems.append(f"вышла версия {version}, но это рабочая копия из папки проекта: код в ней не подменяется")
    elif code.get("reason"):
        problems.append(code["reason"])
    if problems:
        problems[0] = problems[0][:1].upper() + problems[0][1:]
    text = " · ".join(lines) + (". Всё свежее." if not problems else ". " + "; ".join(problems) + ".")
    self._updates_banner(text)


def _updates_notes(self, manifest):
    box = QMessageBox(self)
    box.setWindowTitle(f"Что нового в {manifest.get('version')}")
    box.setText((manifest.get("notes") or "").strip())
    box.exec()


def _updates_install_code(self, manifest):
    version = manifest.get("version")
    self._updates_banner(f"Скачиваю версию {version}…", closable=False)

    def work():
        return {"installed": updater.install_code(manifest)}

    def done(result):
        if result.get("error"):
            self._updates_banner(f"Не получилось обновить: {result['error']}")
            return
        self._updates_banner(
            f"Версия {version} готова, заработает после перезапуска.",
            [("Перезапустить", self._updates_restart, "primary")],
        )

    self._updates_in_background(work, done)


def _updates_prepare_app(self, manifest):
    version = manifest.get("version")
    self._updates_banner(f"Скачиваю Taggo {version}…", closable=False)
    shown = {"pct": -1}

    def progress(got, total):
        pct = int(got * 100 / total) if total else 0
        if pct != shown["pct"]:
            shown["pct"] = pct
            self.queue_call.emit(lambda: self._updates_banner(f"Скачиваю Taggo {version}… {pct}%", closable=False))

    def work():
        return {"staged": updater.prepare_app(manifest, progress)}

    def done(result):
        if result.get("error"):
            page = manifest.get("page") or updater.release_page()
            self._updates_banner(f"Не получилось скачать новую версию: {result['error']}",
                                 [("Открыть страницу", lambda: QDesktopServices.openUrl(QUrl(page)), "primary")] if page else [])
            return
        self._updates_banner(
            f"Taggo {version} скачана и проверена. При перезапуске программа заменит себя новой версией"
            + (", старая уйдёт в Корзину." if sys.platform == "darwin" else "."),
            [("Перезапустить", lambda: self._updates_restart(result["staged"]), "primary")],
        )

    self._updates_in_background(work, done)


def _updates_restart(self, staged_app=None):
    if getattr(self, "_queue_running", False) or getattr(self, "_lookup_busy", False):
        QMessageBox.information(self, "Идёт работа", "Дождись конца очереди, потом перезапусти.")
        return
    save = getattr(self, "save_action", None)
    if save is not None and save.isEnabled():
        answer = QMessageBox.question(
            self, "Несохранённые изменения", "Сохранить изменения перед перезапуском?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return
        if answer == QMessageBox.StandardButton.Save:
            self.save_changes()
    env = dict(os.environ)
    env.pop("MUSICTAGGER_CODE_ACTIVE", None)  # the new process picks its code itself
    updater.mark_started()
    try:
        detach = {"creationflags": 0x00000008 | 0x00000200} if sys.platform == "win32" else {"start_new_session": True}
        command = updater.replace_app_command(staged_app) if staged_app else updater.restart_command()
        if staged_app:
            updater.log(f"перезапуск с заменой программы на {staged_app}")
        subprocess.Popen(command, env=env, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach)
    except Exception as exc:
        QMessageBox.warning(self, "Не перезапустилась", f"Запусти программу заново вручную: {exc}")
        return
    QApplication.quit()


MainWindow.install_updates = _updates_install


MainWindow._updates_banner = _updates_banner


MainWindow._updates_in_background = _updates_in_background


MainWindow._updates_startup = _updates_startup


MainWindow.check_updates = _check_updates


MainWindow._updates_show_result = _updates_show_result


MainWindow._updates_notes = _updates_notes


MainWindow._updates_install_code = _updates_install_code


MainWindow._updates_restart = _updates_restart


MainWindow._updates_prepare_app = _updates_prepare_app


if __name__ == "__main__":
    main()
