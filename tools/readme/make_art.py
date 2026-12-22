"""Draws the pictures of the GitHub page: banner, link preview, section titles, icons and framed screenshots.

Run from the project folder:  QT_QPA_PLATFORM=offscreen venv/bin/python tools/readme/make_art.py
The raw screenshots it frames live in tools/readme/raw.
"""
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter,
                         QPainterPath, QPen, QRadialGradient)

app = QGuiApplication([])
ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
RAW = Path(__file__).resolve().parent / "raw"
ICON = ROOT / "resources" / "icon-1024.png"

BG = QColor("#0d0e0f")
GREEN, AMBER, BLUE = QColor("#41c06d"), QColor("#dfa83c"), QColor("#4c9aff")
# the wave of the app icon: bar heights relative to the tallest; pitch and width in the same units
WAVE = [70, 210, 375, 235, 470, 305, 165, 258, 93]
WAVE_PITCH, WAVE_BAR = 70.5, 41


def font(px, weight=QFont.Weight.Normal, family="SF Pro Display"):
    f = QFont(family)
    f.setPixelSize(int(px))
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def painter_for(img):
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    return p


def backdrop(p, w, h):
    """Dark background with a green glow on the left and an amber one on the right, like the icon."""
    p.fillRect(0, 0, w, h, BG)
    for cx, cy, r, c, a in ((w * 0.18, h * 0.4, max(w, h) * 0.55, GREEN, 50), (w * 0.86, h * 0.75, max(w, h) * 0.6, AMBER, 42)):
        g = QRadialGradient(QPointF(cx, cy), r)
        col = QColor(c)
        col.setAlpha(a)
        g.setColorAt(0, col)
        col.setAlpha(0)
        g.setColorAt(1, col)
        p.fillRect(0, 0, w, h, g)


def draw_wave(p, x, cy, height, alpha, split=4):
    """The icon's wave at true proportions: `height` is the tallest bar."""
    unit = height / max(WAVE)
    p.setPen(Qt.PenStyle.NoPen)
    for i, bar in enumerate(WAVE):
        c = QColor(GREEN if i < split else AMBER)
        c.setAlpha(alpha)
        p.setBrush(c)
        bw, bh = WAVE_BAR * unit, bar * unit
        p.drawRoundedRect(QRectF(x + i * WAVE_PITCH * unit, cy - bh / 2, bw, bh), bw / 2, bw / 2)
    return (len(WAVE) - 1) * WAVE_PITCH * unit + WAVE_BAR * unit


def wave_width(height):
    return ((len(WAVE) - 1) * WAVE_PITCH + WAVE_BAR) * height / max(WAVE)


def round_corners(img, radius):
    out = QImage(img.size(), QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p = painter_for(out)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, img.width(), img.height()), radius, radius)
    p.fillPath(path, QBrush(img))
    p.end()
    return out


TAGLINE = "Автоматические теги для музыки"
CHIPS = [("Теги", GREEN), ("Обложки", GREEN), ("Тексты", GREEN), ("Скачивание", BLUE), ("DJ mode", AMBER)]


def banner(w, h, out, icon_px, title_px, radius=0, wave=True):
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    p = painter_for(img)
    backdrop(p, w, h)
    title_f, tag_f, chip_f = font(title_px, QFont.Weight.Bold), font(title_px * 0.27, QFont.Weight.Medium), font(title_px * 0.19, QFont.Weight.DemiBold)
    tm, gm, cm = QFontMetricsF(title_f), QFontMetricsF(tag_f), QFontMetricsF(chip_f)
    chip_h, chip_pad, chip_gap = title_px * 0.34, title_px * 0.17, title_px * 0.11
    chips_w = sum(cm.horizontalAdvance(t) + chip_pad * 2 for t, _ in CHIPS) + chip_gap * (len(CHIPS) - 1)
    gap_icon = icon_px * 0.3
    text_w = max(tm.horizontalAdvance("Taggo"), gm.horizontalAdvance(TAGLINE), chips_w)
    # title cap height to tagline, tagline to chips
    gap1, gap2 = tm.descent() + title_px * 0.16, title_px * 0.17
    block_h = tm.capHeight() + gap1 + gm.ascent() + gm.descent() + gap2 + chip_h
    group_w = icon_px + gap_icon + text_w
    x0 = (w - group_w) / 2 if not wave else w * 0.08
    if wave:
        wh = h * 0.5
        free = w - (x0 + group_w) - w * 0.08
        while wave_width(wh) > free - w * 0.06 and wh > h * 0.2:
            wh *= 0.95
        if wh > h * 0.2:
            draw_wave(p, w - w * 0.06 - wave_width(wh), h / 2, wh, 30)
    icon = QImage(str(ICON))
    # the icon file has a transparent margin of about 10% around the tile
    p.drawImage(QRectF(x0 - icon_px * 0.11, h / 2 - icon_px * 1.22 / 2, icon_px * 1.22, icon_px * 1.22), icon)
    tx = x0 + icon_px + gap_icon
    top = h / 2 - block_h / 2
    p.setFont(title_f)
    p.setPen(QColor("#f5f5f5"))
    p.drawText(QPointF(tx - title_px * 0.03, top + tm.capHeight()), "Taggo")
    y = top + tm.capHeight() + gap1 + gm.ascent()
    p.setFont(tag_f)
    p.setPen(QColor("#b4b8bc"))
    p.drawText(QPointF(tx, y), TAGLINE)
    y += gm.descent() + gap2
    p.setFont(chip_f)
    x = tx
    for label, c in CHIPS:
        cw = cm.horizontalAdvance(label) + chip_pad * 2
        fill, border = QColor(c), QColor(c)
        fill.setAlpha(34)
        border.setAlpha(110)
        p.setPen(QPen(border, max(1.5, title_px / 90)))
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(x, y, cw, chip_h), chip_h / 2, chip_h / 2)
        p.setPen(QColor(c).lighter(130))
        p.drawText(QRectF(x, y, cw, chip_h), Qt.AlignmentFlag.AlignCenter, label)
        x += cw + chip_gap
    p.end()
    if radius:
        img = round_corners(img, radius)
    img.save(str(out))
    print(out.relative_to(ROOT), w, h)


def section_title(text, name, small=False):
    """Section heading as a picture: GitHub puts a link icon on every real heading."""
    scale = 2
    px = (21 if small else 27) * scale
    f = font(px, QFont.Weight.Bold)
    fm = QFontMetricsF(f)
    mark_h = 0 if small else fm.capHeight() * 1.25
    mark_w = wave_width(mark_h) * 0.62 if mark_h else 0
    gap = px * 0.42 if mark_h else 0
    h = int(fm.height() + 6 * scale)
    w = int(mark_w + gap + fm.horizontalAdvance(text) + 4 * scale)
    for theme, color in (("dark", "#f0f6fc"), ("light", "#1f2328")):
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = painter_for(img)
        base = h / 2 + fm.capHeight() / 2
        if mark_h:
            # five bars of the wave, squeezed a little so the mark reads as a bullet
            unit = mark_h / 470
            p.setPen(Qt.PenStyle.NoPen)
            for i, bar in enumerate([165, 375, 470, 305, 210]):
                p.setBrush(GREEN if i < 2 else AMBER)
                bw, bh = WAVE_BAR * unit * 1.15, bar * unit
                p.drawRoundedRect(QRectF(i * WAVE_PITCH * unit * 1.25, base - fm.capHeight() / 2 - bh / 2, bw, bh), bw / 2, bw / 2)
        p.setFont(f)
        p.setPen(QColor(color))
        p.drawText(QPointF(mark_w + gap, base), text)
        p.end()
        out = DOCS / "headers" / f"{name}-{theme}.png"
        img.save(str(out))
    print("headers/", name, w, h)


def framed(raw, out, title="Taggo"):
    """Screenshot in a macOS window with a soft shadow, on the banner's backdrop."""
    shot = QImage(str(RAW / raw))
    s = shot.width() / 800  # screenshots are 2x of an 800-point window
    bar = 30 * s
    pad_x, pad_y = 70 * s, 56 * s
    win_w, win_h = shot.width(), shot.height() + bar
    w, h = int(win_w + pad_x * 2), int(win_h + pad_y * 2)
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    p = painter_for(img)
    backdrop(p, w, h)
    radius = 11 * s
    # shadow: a dark rounded rect drawn small and scaled up smooth reads as a blur
    k = 28
    sh = QImage(w // k + 1, h // k + 1, QImage.Format.Format_ARGB32_Premultiplied)
    sh.fill(Qt.GlobalColor.transparent)
    sp = painter_for(sh)
    sp.setPen(Qt.PenStyle.NoPen)
    sp.setBrush(QColor(0, 0, 0, 150))
    sp.drawRoundedRect(QRectF((pad_x + 6 * s) / k, (pad_y + 14 * s) / k, (win_w - 12 * s) / k, win_h / k), 1, 1)
    sp.end()
    p.drawImage(QRectF(0, 0, (w // k + 1) * k, (h // k + 1) * k), sh)
    win = QPainterPath()
    win.addRoundedRect(QRectF(pad_x, pad_y, win_w, win_h), radius, radius)
    p.save()
    p.setClipPath(win)
    p.fillRect(QRectF(pad_x, pad_y, win_w, bar), QColor("#2a2a2a"))
    p.drawImage(QRectF(pad_x, pad_y + bar, shot.width(), shot.height()), shot)
    p.fillRect(QRectF(pad_x, pad_y + bar - 1 * s / 2, win_w, s / 2), QColor(0, 0, 0, 120))
    p.restore()
    p.setPen(QPen(QColor(255, 255, 255, 38), s / 2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(win)
    p.setPen(Qt.PenStyle.NoPen)
    for i, c in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        p.setBrush(QColor(c))
        p.drawEllipse(QPointF(pad_x + (14 + i * 20) * s, pad_y + bar / 2), 6 * s, 6 * s)
    p.setFont(font(13 * s, QFont.Weight.DemiBold, "SF Pro Text"))
    p.setPen(QColor("#c9c9c9"))
    p.drawText(QRectF(pad_x, pad_y, win_w, bar), Qt.AlignmentFlag.AlignCenter, title)
    p.end()
    img = round_corners(img, 20 * s)
    img.save(str(out))
    print(out.relative_to(ROOT), w, h)


ICONS = {
    # 24x24, stroke 2, round ends
    "tag": (GREEN, '<path d="M3 11.6V4.5A1.5 1.5 0 0 1 4.5 3h7.1l9.4 9.4-8.6 8.6z"/><circle cx="8" cy="8" r="1.6"/>'),
    "cover": (GREEN, '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="9" cy="9" r="2"/><path d="M21 15.5 16 10.5 5.5 21"/>'),
    "files": (GREEN, '<path d="M14 3H6.5A1.5 1.5 0 0 0 5 4.5v15A1.5 1.5 0 0 0 6.5 21h11a1.5 1.5 0 0 0 1.5-1.5V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>'),
    "download": (BLUE, '<path d="M12 3v12M7 10l5 5 5-5M4 20h16"/>'),
    "mix": (BLUE, '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12"/>'),
    "dj": (AMBER, '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3"/><path d="M12 3a9 9 0 0 1 9 9"/>'),
}


def icons():
    for name, (color, body) in ICONS.items():
        (DOCS / "icons" / f"{name}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color.name()}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>\n')
    print("icons/", ", ".join(ICONS))


banner(1600, 560, DOCS / "banner.png", 250, 150, radius=36, wave=False)
banner(1280, 640, DOCS / "social-preview.png", 240, 120, wave=False)
for text, name in (("Что умеет", "features"), ("Как выглядит", "screens"), ("Установка", "install"),
                   ("Обновления и безопасность", "updates"), ("Исходный код и лицензия", "source")):
    section_title(text, name)
for text, name in (("macOS", "mac"), ("Windows", "windows")):
    section_title(text, name, small=True)
framed("tags.png", DOCS / "screenshots" / "tags.png")
framed("queue.png", DOCS / "screenshots" / "queue.png")
framed("dj-mode.png", DOCS / "screenshots" / "dj-mode.png")
framed("download.png", DOCS / "screenshots" / "download.png", "Скачать")
