"""Shared ground: imports, constants, icons and styles, small widgets, settings and paths, the network layer."""

import gzip


import http.client


import json


import os


import plistlib


import re


import shutil


import ssl


import string


import struct


import subprocess


import sys


import tempfile


import threading


import time


import urllib.error


import urllib.parse


import urllib.request


import zlib


from pathlib import Path

from PyQt6.QtGui import (
    QDesktopServices,
    QAction,
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QImage,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPalette,
    QPolygonF,
    QRegion,
    QPen,
    QPixmap,
)


from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QProgressBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)


from PyQt6.QtCore import (
    QUrl,
    QEasingCurve,
    QEvent,
    QPointF,
    QRectF,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QSize,
    QSettings,
    QByteArray,
    QEventLoop,
    QItemSelectionModel,
    QObject,
    Qt,
    QThread,
    QTimer,
    pyqtSignal,
)


if sys.platform == "win32":
    # a windowed program flashes a black console for every ffmpeg/deno it starts: switch that off
    # for everything, yt-dlp's own calls included
    _PopenInit = subprocess.Popen.__init__

    def _popen_quiet(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x08000000  # CREATE_NO_WINDOW
        return _PopenInit(self, *args, **kwargs)

    subprocess.Popen.__init__ = _popen_quiet

try:
    import updater
except ImportError:  # imported from elsewhere (tests): the module lives next to this file
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import updater


from mutagen import File as MutagenFile


from mutagen.flac import FLAC, Picture


from mutagen.id3 import (
    APIC,
    COMM,
    ID3,
    ID3NoHeaderError,
    TALB,
    TBPM,
    TCOM,
    TCON,
    TCOP,
    TDRC,
    TEXT,
    TIT1,
    TIT2,
    TIT3,
    TKEY,
    TLAN,
    TPE1,
    TPE2,
    TPOS,
    TPUB,
    TRCK,
    TSRC,
    TXXX,
    USLT,
)


from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm

DIRTY = QColor("#5c4a12")


CLEAR = QColor(0, 0, 0, 0)


MP4_SUFFIXES = {".m4a", ".mp4", ".m4b"}


AUDIO_SUFFIXES = MP4_SUFFIXES | {".mp3", ".flac", ".ogg", ".wav", ".aac", ".wma"}


MP4_ATOMS = ("\xa9ART", "\xa9nam", "\xa9alb", "\xa9day", "\xa9gen")


TAG_KEYS = ("artist", "title", "album", "date", "genre")


TEXT_ATOMS = {
    b"\xa9ART": "artist",
    b"\xa9nam": "title",
    b"\xa9alb": "album",
    b"\xa9day": "date",
    b"\xa9gen": "genre",
    b"aART": "albumartist",
}


# MusicBrainz asks every client to name itself with a way to reach it: "App/1.0 ( contact )"
USER_AGENT = f"Taggo/{updater.APP_VERSION} ( https://github.com/{updater.UPDATE_REPO} )"


JUNK_GENRES = {
    "music", "unknown", "other", "audio", "song", "misc", "miscellaneous", "none",
    "музыка", "original", "lyrics", "all",
}


GENIUS_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


COVER_SIZE = 312


COVER_BTN = 36


COVER_ICON_PX = 18


MENU_STYLE = (
    "QMenu { font-size: 13px; background: #262626; color: #f1f1f1; border: 1px solid #3c3c3c;"
    " border-radius: 10px; padding: 5px; }"
    "QMenu::item { padding: 7px 18px 7px 34px; margin: 1px 0; border-radius: 6px; background: transparent; }"
    "QMenu::item:selected { background: #353535; color: #ffffff; }"
    "QMenu::item:disabled { color: #6a6a6a; }"
    "QMenu::icon { position: absolute; left: 11px; }"
    "QMenu::separator { height: 1px; background: #383838; margin: 5px 8px; }"
)


DROP_MENU_STYLE = (
    "QMenu { font-size: 13px; background: #262626; color: #f1f1f1; border: 1px solid #3c3c3c;"
    " border-radius: 10px; padding: 5px; }"
    "QMenu::item { padding: 0px; margin: 0px; background: transparent; }"
    "QMenu::item:selected { background: transparent; }"
)


MENU_ROW = "#menuEntry { background-color: transparent; border-radius: 6px; }"


MENU_ROW_HOT = "#menuEntry { background-color: #353535; border-radius: 6px; }"


PLACEHOLDER_PATH = Path(__file__).resolve().parent / "placeholder.png"


COLUMN_LABELS = [
    "FILENAME",
    "ARTIST",
    "TITLE",
    "ALBUM",
    "YEAR",
    "GENRE",
    "TRACK",
    "ALBUMARTIST",
    "TOTALTRACKS",
    "KEY",
    "BPM",
]


EXTRA_FIELDS = ("KEY", "BPM")


TAG_VALUE_COUNT = len(COLUMN_LABELS) - 1


BLANK_TAGS = tuple("" for _ in range(TAG_VALUE_COUNT))


PANEL_FIELDS = (
    (1, "ARTIST"),
    (7, "ALBUMARTIST"),
    (2, "TITLE"),
    (3, "ALBUM"),
    (4, "YEAR"),
    (5, "GENRE"),
    (6, "TRACK"),
    (8, "TOTALTRACKS"),
    (9, "KEY"),
    (10, "BPM"),
)


DJ_COLUMNS = {0, 1, 2, 5, 6, 9, 10}  # what the "DJ mode" view keeps: file name, artist, title, genre, track, key, BPM


DJ_PANEL_FIELDS = {1, 2, 5, 6, 9, 10}


DJ_COLUMN_ORDER = (6, 2, 1, 9, 10, 5, 0)


DJ_ONLY_FIELDS = (9, 10)  # KEY, BPM: shown only while the DJ mode view is on


DEFAULT_COLUMN_WIDTH = {
    0: 220,
    1: 170,
    2: 190,
    3: 170,
    4: 64,
    5: 130,
    6: 70,
    7: 160,
    8: 110,
    9: 70,
    10: 70,
}


DEFAULT_COLUMN_ORDER = (6, 2, 1, 9, 10, 7, 3, 4, 5, 8, 0)


NUMERIC_COLUMNS = {4, 6, 8, 10}


ICON_DIR = Path(__file__).resolve().parent / "icons"


ICON_PX = 15


ICON_GAP = 8


ICON_CANDIDATES = {
    "text": ("text", "lyrics"),
    "lyrics": ("lyrics", "text"),
    "tags": ("tags", "rename"),
    "rename": ("rename", "tags"),
    "numbers": ("numbers", "number"),
    "number": ("number", "numbers"),
    "replace": ("replace", "image"),
    "image": ("image", "replace"),
    "more": ("more", "dots"),
    "dots": ("dots", "more"),
    "close": ("close",),
    "search": ("search",),
    "download": ("download", "save"),
    "trash": ("trash",),
    "save": ("save", "download"),
    "check": ("check",),
    "batch": ("batch",),
}


def icon_file(kind):
    for name in ICON_CANDIDATES.get(kind, (kind,)):
        path = ICON_DIR / f"{name}.png"
        if path.is_file():
            return path
    return None


def make_icon(kind):
    path = icon_file(kind)
    if path is not None:
        return QIcon(str(path))
    if kind == "check":
        pix = QPixmap(ICON_PX, ICON_PX)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#f2f2f2"))
        pen.setWidthF(1.6)
        painter.setPen(pen)
        painter.drawPolyline([QPoint(3, 8), QPoint(6, 12), QPoint(12, 3)])
        painter.end()
        return QIcon(pix)
    return QIcon()


def menu_arrow_pixmap():
    # drawn at 2x for Retina: a 1x pixmap gets scaled up and looks pixelated
    pix = QPixmap(24, 24)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("#f2f2f2"))
    pen.setWidthF(1.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPolyline(QPolygonF([QPointF(2.5, 4.5), QPointF(6, 8), QPointF(9.5, 4.5)]))
    painter.end()
    return pix


def accent_color():
    """The system accent (green on the user's Mac): primary buttons, chosen tiles."""
    app = QApplication.instance()
    color = app.palette().color(QPalette.ColorRole.Highlight) if app else QColor("#3f8f4f")
    return color


def glyph_icon(kind, color="#f2f2f2", size=ICON_PX):
    """Small line icons that are not in icons/: play, stop, home, folder."""
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(1.5 if size <= 16 else size * 0.1)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    s_ = size
    if kind == "play":
        painter.setBrush(QColor(color))
        painter.drawPolygon(QPolygonF([QPointF(s_ * 0.3, s_ * 0.18), QPointF(s_ * 0.82, s_ * 0.5), QPointF(s_ * 0.3, s_ * 0.82)]))
    elif kind == "stop":
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(s_ * 0.24, s_ * 0.24, s_ * 0.52, s_ * 0.52), 2, 2)
    elif kind == "home":
        painter.drawPolyline(QPolygonF([QPointF(s_ * 0.12, s_ * 0.5), QPointF(s_ * 0.5, s_ * 0.15), QPointF(s_ * 0.88, s_ * 0.5)]))
        painter.drawPolyline(QPolygonF([QPointF(s_ * 0.24, s_ * 0.42), QPointF(s_ * 0.24, s_ * 0.86), QPointF(s_ * 0.76, s_ * 0.86), QPointF(s_ * 0.76, s_ * 0.42)]))
    elif kind == "scissors":
        painter.drawEllipse(QPointF(s_ * 0.27, s_ * 0.74), s_ * 0.14, s_ * 0.14)
        painter.drawEllipse(QPointF(s_ * 0.73, s_ * 0.74), s_ * 0.14, s_ * 0.14)
        painter.drawLine(QPointF(s_ * 0.36, s_ * 0.63), QPointF(s_ * 0.78, s_ * 0.12))
        painter.drawLine(QPointF(s_ * 0.64, s_ * 0.63), QPointF(s_ * 0.22, s_ * 0.12))
    elif kind == "disc":
        painter.drawEllipse(QPointF(s_ * 0.5, s_ * 0.5), s_ * 0.4, s_ * 0.4)
        painter.drawEllipse(QPointF(s_ * 0.5, s_ * 0.5), s_ * 0.11, s_ * 0.11)
    elif kind == "list":
        for y in (0.28, 0.5, 0.72):
            painter.drawLine(QPointF(s_ * 0.36, s_ * y), QPointF(s_ * 0.86, s_ * y))
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(s_ * 0.18, s_ * y), s_ * 0.035, s_ * 0.035)
            painter.setBrush(Qt.BrushStyle.NoBrush)
    elif kind == "clock":
        painter.drawEllipse(QPointF(s_ * 0.5, s_ * 0.5), s_ * 0.38, s_ * 0.38)
        painter.drawPolyline(QPolygonF([QPointF(s_ * 0.5, s_ * 0.27), QPointF(s_ * 0.5, s_ * 0.5), QPointF(s_ * 0.66, s_ * 0.62)]))
    elif kind == "cross":
        painter.drawLine(QPointF(s_ * 0.27, s_ * 0.27), QPointF(s_ * 0.73, s_ * 0.73))
        painter.drawLine(QPointF(s_ * 0.73, s_ * 0.27), QPointF(s_ * 0.27, s_ * 0.73))
    elif kind == "check":
        painter.drawPolyline(QPolygonF([QPointF(s_ * 0.22, s_ * 0.52), QPointF(s_ * 0.42, s_ * 0.72), QPointF(s_ * 0.78, s_ * 0.3)]))
    elif kind == "bang":
        painter.drawLine(QPointF(s_ * 0.5, s_ * 0.2), QPointF(s_ * 0.5, s_ * 0.58))
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(s_ * 0.5, s_ * 0.78), s_ * 0.04, s_ * 0.04)
    elif kind == "info":
        painter.drawLine(QPointF(s_ * 0.5, s_ * 0.44), QPointF(s_ * 0.5, s_ * 0.8))
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(s_ * 0.5, s_ * 0.22), s_ * 0.04, s_ * 0.04)
    elif kind == "folder":
        painter.drawPolyline(QPolygonF([
            QPointF(s_ * 0.1, s_ * 0.82), QPointF(s_ * 0.1, s_ * 0.2), QPointF(s_ * 0.4, s_ * 0.2),
            QPointF(s_ * 0.5, s_ * 0.32), QPointF(s_ * 0.9, s_ * 0.32), QPointF(s_ * 0.9, s_ * 0.82), QPointF(s_ * 0.1, s_ * 0.82),
        ]))
    painter.end()
    return QIcon(pix)


def checkbox_tick_file():
    """White tick drawn once into a temp PNG: Qt style sheets take indicator images only as files."""
    target = Path(tempfile.gettempdir()) / "taggo-tick-v1.png"
    if not target.exists():
        size = 32
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#ffffff"))
        pen.setWidthF(3.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygonF([QPointF(8, 16.5), QPointF(13.5, 22), QPointF(24, 10)]))
        painter.end()
        pix.save(str(target), "PNG")
    return target.as_posix()


def combo_arrow_file():
    """Chevron for drop-down lists, saved once to a temp PNG (style sheets want image files)."""
    target = Path(tempfile.gettempdir()) / "taggo-chevron-v1.png"
    if not target.exists():
        size = 24
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#bdbdbd"))
        pen.setWidthF(2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygonF([QPointF(6, 9), QPointF(12, 15), QPointF(18, 9)]))
        painter.end()
        pix.save(str(target), "PNG")
    return target.as_posix()


def style_combo(combo):
    """Drop-down list in the same look as the buttons: rounded field, chevron, dark list with soft highlight."""
    accent = accent_color()
    combo.setView(QListView())  # on macOS item styling only works with a plain list view
    RoundedMask(combo.view().window())
    combo.setCursor(Qt.CursorShape.PointingHandCursor)
    combo.setMinimumHeight(34)
    combo.setStyleSheet(
        "QComboBox { color: #f1f1f1; background: #262626; border: 1px solid #383838; border-radius: 8px;"
        " padding: 5px 34px 5px 12px; font-size: 13px; combobox-popup: 0; }"
        "QComboBox:hover { background: #2d2d2d; border-color: #4d4d4d; }"
        f"QComboBox:focus {{ border-color: {accent.name()}; }}"
        "QComboBox:on { background: #303030; }"
        "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;"
        " width: 30px; border: none; background: transparent; }"
        f"QComboBox::down-arrow {{ image: url({combo_arrow_file()}); width: 12px; height: 12px; }}"
        "QComboBox QAbstractItemView { background: #262626; color: #f1f1f1; border: 1px solid #3c3c3c;"
        " border-radius: 10px; padding: 5px; outline: 0; selection-background-color: #353535; selection-color: #ffffff; }"
        "QComboBox QAbstractItemView::item { min-height: 30px; padding: 0 10px; border-radius: 6px; }"
        "QComboBox QAbstractItemView::item:hover { background: #353535; }"
        f"QComboBox QAbstractItemView::item:selected {{ background: #353535; color: #ffffff; }}"
    )
    return combo


def style_line_edit(edit):
    accent = accent_color()
    edit.setMinimumHeight(36)
    edit.setStyleSheet(
        "QLineEdit { color: #f1f1f1; background: #1d1d1d; border: 1px solid #383838; border-radius: 8px;"
        " padding: 6px 12px; font-size: 13px; selection-background-color: #3d5a73; }"
        "QLineEdit:hover { border-color: #4d4d4d; }"
        f"QLineEdit:focus {{ border-color: {accent.name()}; background: #202020; }}"
    )
    edit.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)  # no thick system ring over the rounded border
    return edit


def style_checkbox(box):
    accent = accent_color()
    box.setCursor(Qt.CursorShape.PointingHandCursor)
    box.setStyleSheet(
        "QCheckBox { color: #e8e8e8; font-size: 13px; spacing: 9px; padding: 3px 0; background: transparent; }"
        "QCheckBox:hover { color: #ffffff; }"
        "QCheckBox::indicator { width: 18px; height: 18px; border-radius: 5px;"
        " border: 1px solid #4a4a4a; background: #222222; }"
        "QCheckBox::indicator:hover { border-color: #6a6a6a; }"
        f"QCheckBox::indicator:checked {{ background: {accent.name()}; border-color: {accent.name()};"
        f" image: url({checkbox_tick_file()}); }}"
        f"QCheckBox::indicator:checked:hover {{ background: {accent.lighter(112).name()}; }}"
    )
    return box


def tinted_icon(icon, color, size=ICON_PX):
    """Same icon in another color (the red trash on hover)."""
    image = icon.pixmap(QSize(size, size), 2.0).toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(1)  # paint in raw pixels, so the tinted copy keeps the full size and position
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), QColor(color))
    painter.end()
    image.setDevicePixelRatio(2)
    return QIcon(QPixmap.fromImage(image))


class HoverIcon(QObject):
    """Swaps a button's icon while the mouse is over it."""

    def __init__(self, button, normal, hover):
        super().__init__(button)
        self.normal, self.hover = normal, hover
        button.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Enter:
            obj.setIcon(self.hover)
        elif event.type() == QEvent.Type.Leave:
            obj.setIcon(self.normal)
        return False


BUTTON_HOVER = {  # role: (text and icon color on hover, border on hover)
    "secondary": ("#ffffff", "#5a5a5a"),
    "danger": ("#ff6b63", "#7a3a36"),
    "start": ("#6fd48c", "#3f6b4b"),
    "stop": ("#f0b54a", "#6b5420"),
}


def style_button(button, role="secondary", icon=None):
    """One look for every text button: rounded, dark, the main action of a window in the accent color."""
    accent = accent_color()
    if role == "destroy":  # the main action of a window that deletes something: filled red
        css = (
            "QPushButton { color: #ffffff; background: #d9443c; border: 1px solid #d9443c;"
            " border-radius: 8px; padding: 6px 16px 8px 16px; font-size: 13px; font-weight: 600; }"
            "QPushButton:hover { background: #e5534b; border-color: #e5534b; }"
            "QPushButton:pressed { background: #b83a33; }"
            "QPushButton:disabled { color: #8a8a8a; background: #2a2a2a; border-color: #2a2a2a; }"
        )
    elif role == "primary":
        css = (
            f"QPushButton {{ color: #ffffff; background: {accent.name()}; border: 1px solid {accent.name()};"
            " border-radius: 8px; padding: 6px 16px 8px 16px; font-size: 13px; font-weight: 600; }"
            f"QPushButton:hover {{ background: {accent.lighter(112).name()}; border-color: {accent.lighter(112).name()}; }}"
            f"QPushButton:pressed {{ background: {accent.darker(112).name()}; }}"
            "QPushButton:disabled { color: #8a8a8a; background: #2a2a2a; border-color: #2a2a2a; }"
        )
    else:
        hover_text, hover_border = BUTTON_HOVER.get(role, BUTTON_HOVER["secondary"])
        css = (
            "QPushButton { color: #e8e8e8; background: #262626; border: 1px solid #383838;"
            " border-radius: 8px; padding: 6px 14px 8px 14px; font-size: 13px; }"
            f"QPushButton:hover {{ background: #303030; color: {hover_text}; border-color: {hover_border}; }}"
            "QPushButton:pressed { background: #3a3a3a; }"
            "QPushButton:disabled { color: #6a6a6a; background: #202020; border-color: #2a2a2a; }"
        )
    button.setStyleSheet(css)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon is not None:
        button.setIcon(icon)
        button.setIconSize(QSize(ICON_PX, ICON_PX))
        if button.text() and not button.text().startswith(" "):
            button.setText(" " + button.text())  # a little air between icon and word
        if role in BUTTON_HOVER and role != "secondary":
            HoverIcon(button, icon, tinted_icon(icon, BUTTON_HOVER[role][0]))
    return button


class LyricsView(QTextEdit):
    """Lyrics box: scrolling inside it never spills over to the side panel at the top or bottom."""

    def wheelEvent(self, event):
        super().wheelEvent(event)
        if self.verticalScrollBar().maximum() > 0:
            event.accept()


class ToolbarButton(QPushButton):
    def __init__(self, kind, text, tip, menu=None):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tip)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            "QPushButton { color: #f2f2f2; background: #262626; border: 1px solid #383838;"
            " border-radius: 8px; }"
            "QPushButton:hover { background: #303030; border-color: #4d4d4d; }"
            "QPushButton:pressed { background: #3a3a3a; }"
            "QPushButton::menu-indicator { image: none; width: 0px; }"
        )
        icon = QLabel()
        icon.setPixmap(make_icon(kind).pixmap(QSize(ICON_PX, ICON_PX)))
        icon.setFixedSize(ICON_PX, ICON_PX)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setScaledContents(False)
        label = QLabel(text)
        label.setStyleSheet("color: #f2f2f2; background: transparent; border: none; font-size: 13px;")
        widgets = [icon, label]
        if menu is not None:
            arrow = QLabel()
            arrow.setPixmap(menu_arrow_pixmap())
            arrow.setFixedSize(12, 12)
            arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
            widgets.append(arrow)
            self.setMenu(menu)
        for widget in widgets:
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(13, 7, 13, 7)
        row.setSpacing(ICON_GAP)
        for widget in widgets:
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setFixedSize(row.sizeHint())

    def sizeHint(self):
        lay = self.layout()
        if lay is None:
            return super().sizeHint()
        return lay.sizeHint()

    def minimumSizeHint(self):
        return self.sizeHint()


class MergedData:
    """A list file like mix-aliases.txt: the user's own lines (Application Support) first,
    then the ones shipped with the code. Read the way a Path is: exists() / read_text()."""

    def __init__(self, name):
        self.name = name
        self.user = updater.data_dir() / name
        self.shipped = Path(__file__).with_name(name)

    def exists(self):
        return self.user.exists() or self.shipped.exists()

    def read_text(self, encoding="utf-8"):
        parts = []
        for path in (self.user, self.shipped):
            try:
                if path.exists():
                    parts.append(path.read_text(encoding=encoding))
            except Exception:
                pass
        return "\n".join(parts)


_PROBLEM_LOCK = threading.Lock()


def log_problem(where, exc=None):
    """A failure the program carries on after (a tag, a cover, a lookup): written to taggo.log in the data
    folder, so the reason can be found later instead of vanishing."""
    try:
        path = updater.data_dir() / "taggo.log"
        line = time.strftime("%Y-%m-%d %H:%M:%S ") + where
        if exc is not None:
            line += f": {type(exc).__name__}: {exc}"
        with _PROBLEM_LOCK:
            if path.exists() and path.stat().st_size > 512 * 1024:
                path.write_text("", encoding="utf-8")
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line.replace("\n", " ") + "\n")
    except Exception:
        pass


def data_file(name):
    return MergedData(name)


def user_data_path(name):
    """A file the program writes (mix-fixes.json): in Application Support, moved there once
    from the code folder where older versions kept it."""
    target = updater.data_dir() / name
    old = Path(__file__).with_name(name)
    if not target.exists() and old.exists() and old.resolve() != target.resolve():
        try:
            shutil.copy2(old, target)
        except Exception:
            return old
    return target


_SETTINGS_MOVED = False


def app_settings():
    """The program's settings. Older versions kept them under the name MusicTagger:
    copied over once, so nothing set before the rename is lost."""
    global _SETTINGS_MOVED
    settings = QSettings("Taggo", "Taggo")
    if not _SETTINGS_MOVED:
        _SETTINGS_MOVED = True
        try:
            # on macOS allKeys() also lists the system-wide defaults: switch those off,
            # and remember the move with a key of our own instead of 'is it empty'
            settings.setFallbacksEnabled(False)
            if not settings.value("moved_from_musictagger", False, type=bool):
                old = QSettings("MusicTagger", "MusicTagger")
                old.setFallbacksEnabled(False)
                for key in old.allKeys():
                    settings.setValue(key, old.value(key))
                settings.setValue("moved_from_musictagger", True)
                settings.sync()
        except Exception as exc:
            log_problem("перенос настроек MusicTagger", exc)
    return settings


def bundled_bin_dir():
    """ffmpeg, ffprobe and deno shipped inside Taggo.app (Contents/Frameworks/bin)."""
    if not getattr(sys, "frozen", False):
        return None
    folder = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "bin"
    return folder if folder.is_dir() else None


if bundled_bin_dir():
    # a program started from Finder gets a bare PATH; yt-dlp looks for deno there
    os.environ["PATH"] = str(bundled_bin_dir()) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")


def tool_path(name):
    inside = bundled_bin_dir()
    for exe in ((name + ".exe", name) if sys.platform == "win32" else (name,)):
        if inside and (inside / exe).is_file():
            return str(inside / exe)
    found = shutil.which(name)
    if found:
        return found
    for folder in (() if sys.platform == "win32" else ("/opt/homebrew/bin", "/usr/local/bin")):
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate):
            return candidate
    return None


class SilentDownloadLog:
    def debug(self, msg):
        return None

    def info(self, msg):
        return None

    def warning(self, msg):
        return None

    def error(self, msg):
        return None


class CollectingDownloadLog(SilentDownloadLog):
    """Quiet like SilentDownloadLog, but keeps yt-dlp's errors: with ignoreerrors they are the only
    trace of why nothing was downloaded."""

    def __init__(self):
        self.errors = []

    def error(self, msg):
        self.errors.append(str(msg))


class LoaderFailed(RuntimeError):
    """yt-dlp reported errors and nothing was downloaded: often the site changed and a newer yt-dlp helps."""


def loader_error_text(message):
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(message or ""))
    text = re.sub(r"^\s*ERROR:\s*", "", text)
    text = re.sub(r"^\[[^\]]+\]\s*[^:\s]+:\s*", "", text)  # "[youtube] dQw4w9WgXcQ: ", "[soundcloud:set] a/sets/b: "
    text = re.sub(r"\s*\(caused by .*\)\s*$", "", text)
    text = " ".join(text.split())
    return text if len(text) <= 160 else text[:159].rstrip() + "…"


# yt-dlp's usual refusals, said plainly; True = a newer yt-dlp will not change it
LOADER_REASONS = (
    (("drm protected",), "защищено DRM, скачать нельзя. Поищи это на YouTube Music", True),
    (("private video",), "закрытое видео", True),
    (("video unavailable", "this video is unavailable", "has been removed", "track not found"), "недоступно: удалено или закрыто", True),
    (("confirm your age", "age-restricted", "age restricted"), "ограничение 18+, без входа в аккаунт не отдают", True),
    (("not available in your country", "not made this video available in your country", "geo restrict"), "недоступно в твоей стране", True),
    (("http error 404",), "по ссылке ничего нет (404), проверь ссылку", True),
    (("not a bot",), "YouTube принял программу за бота", False),
)


def explain_loader_error(message):
    """('what to show', hopeless) for one yt-dlp error."""
    low = str(message or "").casefold()
    for needles, text, hopeless in LOADER_REASONS:
        if any(needle in low for needle in needles):
            return text, hopeless
    return f"ошибка yt-dlp: {loader_error_text(message)}", False


class QuietStderr:
    def __init__(self, raw):
        self.raw = raw
        self.buf = ""

    def write(self, text):
        self.buf += str(text)
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if not self._noise(line):
                self.raw.write(line + "\n")
        return len(text)

    def flush(self):
        if self.buf and not self._noise(self.buf):
            self.raw.write(self.buf)
        self.buf = ""
        self.raw.flush()

    def _noise(self, line):
        folded = (line or "").casefold()
        if "tsm.uiserver" in folded or "tsmsendmessagetouiserver" in folded:
            return True
        if "drm protected" in folded:
            return True
        return False

    def __getattr__(self, name):
        return getattr(self.raw, name)


def tidy_title_punct(value):  # mix_title_punct
    text_value = re.sub(r"\s+", " ", str(value or "")).strip()
    text_value = re.sub(r"\s+([,.;:!?])", r"\1", text_value)
    text_value = re.sub(r"[.,;:\s]+$", "", text_value).strip()
    return text_value


def tidy_artist_credit(value):  # mix_artist_tidy
    text_value = str(value or "").replace(chr(65292), ",").replace(chr(12289), ",")  # mix_artist_unicode
    text_value = re.sub(r"[\s" + chr(160) + chr(12288) + r"]+", " ", text_value).strip()
    if not text_value or re.search(r"\b(feat\.?|ft\.?|with)\b", text_value, re.I):
        return text_value
    if not re.search(r"\s(&|and|\+)\s", text_value, re.I) and text_value.count(",") < 2:
        return text_value
    parts = [q.strip() for q in re.split(r"\s*(?:,|&|\+|\band\b)\s*", text_value) if q.strip()]
    if len(parts) < 2 or parts[1].lower().startswith("the "):
        return text_value
    return parts[0] + " feat. " + ", ".join(parts[1:])

# Network activity, read by the queue progress to tell "working" from "stuck".
NET_STATE = {"done": 0, "inflight": 0, "started": 0.0, "last": 0.0}


# Answers already fetched in this session. One mix asks Genius about the same song or search
# many times over (up to 20 times per track), so repeats are answered from memory for a while.
HTTP_CACHE = {}


HTTP_CACHE_TTL = 20 * 60


HTTP_CACHE_MAX_ITEMS = 3000


HTTP_CACHE_MAX_BYTES = 3 * 1024 * 1024


SOUNDCLOUD_CACHE = {}


HTTP_CACHE_LOCK = threading.RLock()  # prefetch workers fill the cache in parallel


def _http_cache_get(key):
    with HTTP_CACHE_LOCK:
        hit = HTTP_CACHE.get(key)
        if hit is None:
            return None
        stamp, data = hit
        if time.time() - stamp > HTTP_CACHE_TTL:
            HTTP_CACHE.pop(key, None)
            return None
        return data


def _http_cache_put(key, data):
    if not data or len(data) > HTTP_CACHE_MAX_BYTES:
        return
    with HTTP_CACHE_LOCK:
        if len(HTTP_CACHE) >= HTTP_CACHE_MAX_ITEMS:
            for old in sorted(HTTP_CACHE, key=lambda k: HTTP_CACHE[k][0])[: HTTP_CACHE_MAX_ITEMS // 4]:
                HTTP_CACHE.pop(old, None)
        HTTP_CACHE[key] = (time.time(), data)


def _http_bytes_blocking(url, user_agent=None):
    key = (url, user_agent or "")
    cached = _http_cache_get(key)
    if cached is not None:
        return cached
    NET_STATE["inflight"] += 1
    NET_STATE["started"] = time.time()
    try:
        data = _http_bytes_fetch(url, user_agent)
        _http_cache_put(key, data)
        return data
    finally:
        NET_STATE["inflight"] = max(0, NET_STATE["inflight"] - 1)
        NET_STATE["done"] += 1
        NET_STATE["last"] = time.time()


# 429 (Too Many Requests): Genius limits each search endpoint separately. "at" is the last 429,
# "until" holds endpoints that kept refusing, so later requests fail fast instead of waiting again.
THROTTLE_STATE = {"at": 0.0, "until": {}}


THROTTLE_WAITS = (3, 8)


THROTTLE_HOLD = 5 * 60


def _throttle_key(url):
    """One key per kind of request: 'genius.com/api/search/song', 'genius.com/api/songs', 'genius.com'
    (all lyric pages), so a refusal on one page does not make every other page wait again."""
    bare = re.sub(r"^https?://", "", (url or "").split("?", 1)[0])
    host, _, path = bare.partition("/")
    parts = [part for part in path.split("/") if part and not part.isdigit()]
    if parts and parts[0] in ("api", "v1", "v2", "ws"):
        return host + "/" + "/".join(parts[:3])
    return host


def endpoint_on_hold(url):
    return THROTTLE_STATE["until"].get(_throttle_key(url), 0) > time.time()


def _http_bytes_fetch(url, user_agent=None):
    """One request; on 429/503 wait a little and ask again instead of reporting 'nothing found'."""
    key = _throttle_key(url)
    last_resort = "musicbrainz.org/" in url
    if last_resort and THROTTLE_STATE["until"].get(key, 0) > time.time():
        # MusicBrainz is the last of four sources and refuses often: after a 503 leave it alone for a minute
        raise urllib.error.HTTPError(url, 503, "MusicBrainz busy", None, None)
    # the multi search has a fallback (genius_search_json) and MusicBrainz is optional, so they never wait
    waits = () if ("/api/search/multi" in url or last_resort) else THROTTLE_WAITS
    for attempt in range(len(waits) + 1):
        try:
            return _http_bytes_fetch_once(url, user_agent)
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 503):
                raise
            now = time.time()
            if key.startswith("genius.com"):
                THROTTLE_STATE["at"] = now  # only Genius: the queue tells the user "Genius ограничил запросы"
            if attempt >= len(waits) or THROTTLE_STATE["until"].get(key, 0) > now:
                THROTTLE_STATE["until"][key] = now + (60 if last_resort else THROTTLE_HOLD)
                raise
            wait = waits[attempt]
            try:
                wait = max(wait, min(30, int(exc.headers.get("Retry-After") or 0)))
            except (TypeError, ValueError, AttributeError):
                pass
            _time_sleep_orig(wait)


# MusicBrainz allows one request a second per address and answers 503 to anything faster
_MB_PACE = {"lock": threading.Lock(), "last": 0.0}


MB_GAP = 1.1


def _http_bytes_fetch_once(url, user_agent=None):
    if "musicbrainz.org/" in url:
        with _MB_PACE["lock"]:
            wait = _MB_PACE["last"] + MB_GAP - time.time()
            if wait > 0:
                _time_sleep_orig(wait)
            _MB_PACE["last"] = time.time()
    agent = user_agent or (GENIUS_UA if "genius.com" in url else USER_AGENT)
    return http_get(url, {"User-Agent": agent})


# Keep-alive connections shared by every thread (http_bytes runs each request in a thread of its own):
# a new TLS handshake costs 0.6-0.8 s at genius.com, itunes.apple.com and musicbrainz.org, a reused
# connection costs nothing. Standard library only, so the change reaches users with a code update.
HTTP_TIMEOUT = 20


HTTP_POOL = {"lock": threading.Lock(), "idle": {}, "ssl": {}}


HTTP_POOL_PER_HOST = 8  # idle connections kept per host; more may be open at once


HTTP_IDLE_MAX = 50  # seconds; servers drop idle keep-alive connections, older ones are not reused


HTTP_MAX_REDIRECTS = 10  # as urllib


HTTP_PROXY = {"at": 0.0, "proxies": {}}


# what a reused connection raises when the server has closed it in the meantime
_HTTP_STALE = (
    http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
    ssl.SSLEOFError, ssl.SSLZeroReturnError,
)


def _http_ssl_context(verify):
    with HTTP_POOL["lock"]:
        context = HTTP_POOL["ssl"].get(verify)
        if context is None:
            if not verify:
                context = ssl._create_unverified_context()
            else:
                try:
                    import certifi
                    context = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    context = ssl.create_default_context()
            HTTP_POOL["ssl"][verify] = context
        return context


def _http_uses_proxy(scheme, host):
    """A system or environment proxy is honoured by urllib but not by http.client: such requests go through urllib."""
    now = time.time()
    if now - HTTP_PROXY["at"] > 60:
        try:
            HTTP_PROXY["proxies"] = urllib.request.getproxies()
        except Exception:
            HTTP_PROXY["proxies"] = {}
        HTTP_PROXY["at"] = now
    if scheme not in HTTP_PROXY["proxies"]:
        return False
    try:
        return not urllib.request.proxy_bypass(host)
    except Exception:
        return True


def _http_take(key, fresh=False):
    """An idle connection for key, or a new one. Returns (connection, reused). fresh: the server has just
    closed one of ours, so the other idle ones to it are likely dead too: drop them and open a new one."""
    now = time.time()
    with HTTP_POOL["lock"]:
        idle = HTTP_POOL["idle"].get(key) or []
        while idle:
            conn, stamp = idle.pop()
            if not fresh and now - stamp < HTTP_IDLE_MAX:
                return conn, True
            conn.close()
    scheme, host, port, verify = key
    if scheme == "https":
        conn = http.client.HTTPSConnection(host, port, timeout=HTTP_TIMEOUT, context=_http_ssl_context(verify))
    else:
        conn = http.client.HTTPConnection(host, port, timeout=HTTP_TIMEOUT)
    return conn, False


def _http_give(key, conn):
    with HTTP_POOL["lock"]:
        idle = HTTP_POOL["idle"].setdefault(key, [])
        if len(idle) < HTTP_POOL_PER_HOST:
            idle.append((conn, time.time()))
            return
    conn.close()


def _http_decode(body, encoding):
    encoding = (encoding or "").strip().lower()
    if encoding in ("gzip", "x-gzip"):
        return gzip.decompress(body)
    if encoding == "deflate":
        try:
            return zlib.decompress(body)
        except zlib.error:
            return zlib.decompress(body, -zlib.MAX_WBITS)
    return body


def _http_exchange(url, headers, verify):
    """One GET over a pooled connection: (status, reason, headers, body). A connection the server
    closed while it sat idle is tried once more on a fresh one."""
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise urllib.error.URLError(f"unknown url type: {url}")
    key = (scheme, parts.hostname.lower(), parts.port or (443 if scheme == "https" else 80), verify)
    target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    sent = dict(headers)
    sent.setdefault("Accept-Encoding", "gzip")
    for attempt in (0, 1):
        conn, reused = _http_take(key, fresh=attempt > 0)
        retry = reused and attempt == 0
        try:
            try:
                conn.request("GET", target, headers=sent)
            except OSError as exc:
                if retry and isinstance(exc, _HTTP_STALE):
                    conn.close()
                    continue
                raise urllib.error.URLError(exc)  # connect or send failed: urllib reported this as URLError
            try:
                response = conn.getresponse()
                body = response.read()
            except _HTTP_STALE:
                if not retry:
                    raise
                conn.close()
                continue
        except BaseException:
            conn.close()
            raise
        if response.will_close:
            conn.close()
        else:
            _http_give(key, conn)
        return response.status, response.reason, response.msg, _http_decode(body, response.getheader("Content-Encoding"))


def _http_get_urllib(url, headers, verify):
    request = urllib.request.Request(url, headers=headers)
    context = None if verify else ssl._create_unverified_context()
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT, context=context) as response:
        return response.read()


def _http_get_verified(url, headers, verify):
    for _ in range(HTTP_MAX_REDIRECTS + 1):
        parts = urllib.parse.urlsplit(url)
        if _http_uses_proxy(parts.scheme.lower(), parts.hostname or ""):
            return _http_get_urllib(url, headers, verify)
        status, reason, answer, body = _http_exchange(url, headers, verify)
        location = answer.get("Location") or answer.get("URI")
        if status in (301, 302, 303, 307, 308) and location:
            # as urllib: relative Location is joined to the current URL, spaces and the like are quoted
            target = urllib.parse.urlparse(urllib.parse.urljoin(url, location))
            if target.scheme.lower() not in ("http", "https"):
                raise urllib.error.HTTPError(url, status, f"redirection to {location!r} is not allowed", answer, None)
            if not target.path and target.netloc:
                target = target._replace(path="/")
            url = urllib.parse.quote(urllib.parse.urlunparse(target), encoding="iso-8859-1", safe=string.punctuation)
            continue
        if not 200 <= status < 300:
            raise urllib.error.HTTPError(url, status, reason, answer, None)
        return body
    raise urllib.error.HTTPError(url, status, "too many redirects", answer, None)


def http_get(url, headers):
    """Body of a GET: keep-alive pool, gzip, redirects followed; non-2xx raises urllib.error.HTTPError
    (with .code and .headers, as urllib did). A certificate the system cannot check is retried unchecked."""
    url = url.split("#", 1)[0]
    try:
        return _http_get_verified(url, headers, True)
    except (ssl.SSLError, urllib.error.URLError) as exc:
        if isinstance(exc, urllib.error.HTTPError) or "CERTIFICATE" not in str(exc).upper():
            raise
        return _http_get_verified(url, headers, False)


class _NetWake(QObject):
    ping = pyqtSignal()


def http_bytes(url, user_agent=None):
    cached = _http_cache_get((url, user_agent or ""))
    if cached is not None:
        return cached
    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        return _http_bytes_blocking(url, user_agent)
    wake = _NetWake()
    box = {}

    def work():
        try:
            box["data"] = _http_bytes_blocking(url, user_agent)
        except Exception as exc:
            box["error"] = exc
        wake.ping.emit()

    loop = QEventLoop()
    wake.ping.connect(loop.quit)
    threading.Thread(target=work, daemon=True).start()
    loop.exec()
    if box.get("error"):
        raise box["error"]
    return box.get("data") or b""


def off_ui(fn, *args, **kwargs):
    """Run a slow network call (yt-dlp, Apple Music) in a worker thread while the window keeps
    repainting, the same way http_bytes does. Counted in NET_STATE so the queue can show it."""

    def counted():
        NET_STATE["inflight"] += 1
        NET_STATE["started"] = time.time()
        try:
            return fn(*args, **kwargs)
        finally:
            NET_STATE["inflight"] = max(0, NET_STATE["inflight"] - 1)
            NET_STATE["done"] += 1
            NET_STATE["last"] = time.time()

    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        return counted()
    wake = _NetWake()
    box = {}

    def work():
        try:
            box["data"] = counted()
        except BaseException as exc:
            box["error"] = exc
        wake.ping.emit()

    loop = QEventLoop()
    wake.ping.connect(loop.quit)
    threading.Thread(target=work, daemon=True).start()
    loop.exec()
    if "error" in box:
        raise box["error"]
    return box.get("data")


PREFETCH_WORKERS = 3


def prefetch_parallel(jobs, stop=None, workers=PREFETCH_WORKERS):
    """Speed-up only: run the network lookups the sequential loop is about to make, several at
    a time, so their answers land in HTTP_CACHE. Results are thrown away; the loop itself is
    unchanged and reads the same answers from the cache, so matching stays exactly the same.
    Each job is a callable with no arguments. MusicBrainz must never go here (1 request/s)."""
    jobs = [job for job in jobs if callable(job)]
    if not jobs:
        return

    def run(job):
        if time.time() - THROTTLE_STATE["at"] < 120:
            return  # the server is rate-limiting: leave the rest to the normal one-by-one pass
        try:
            if stop is not None and stop():
                return
        except Exception:
            pass
        try:
            job()
        except Exception as exc:
            log_problem("фоновый поиск", exc)

    def run_all():
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            list(pool.map(run, jobs))

    try:
        off_ui(run_all)
    except Exception:
        pass


def http_json(url, user_agent=None):
    return json.loads(http_bytes(url, user_agent).decode())


_time_sleep_orig = time.sleep


def _ui_sleep(seconds):
    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        _time_sleep_orig(seconds)
        return
    loop = QEventLoop()
    QTimer.singleShot(max(0, int(float(seconds) * 1000)), loop.quit)
    loop.exec()


time.sleep = _ui_sleep


class RoundedMask(QObject):
    """Cuts a popup window to a rounded shape. Used instead of a see-through window:
    macOS sometimes leaves a see-through popup painted on screen after it closes."""

    def __init__(self, widget, radius=10):
        super().__init__(widget)
        self.radius = radius
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            path = QPainterPath()
            path.addRoundedRect(QRectF(obj.rect()), self.radius, self.radius)
            obj.setMask(QRegion(path.toFillPolygon().toPolygon()))
        return False
