#!/usr/bin/env python3
"""Draw the Taggo app icon (variant A: the wave) and build resources/Taggo.icns.
  venv/bin/python tools/make-icon.py"""
import os, shutil, subprocess, sys
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "resources"
GREEN, AMBER, BG = "#3fbf6e", "#e0a83a", "#111214"
# bars of the 140-unit design: (x, y, height), width 7, all relative to the tile's corner
BARS = [(18, 64, 12, GREEN), (30, 52, 36, GREEN), (42, 38, 64, GREEN), (54, 50, 40, GREEN),
        (66, 30, 80, AMBER), (78, 44, 52, AMBER), (90, 56, 28, AMBER), (102, 48, 44, AMBER), (114, 62, 16, AMBER)]


def draw(size):
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # macOS tile: 824 of 1024 with a 100 margin, corner about 22% of the tile
    margin = size * 100 / 1024
    tile = size - 2 * margin
    scale = tile / 140
    path = QPainterPath()
    path.addRoundedRect(QRectF(margin, margin, tile, tile), tile * 0.2237, tile * 0.2237)
    p.fillPath(path, QColor(BG))
    for x, y, h, color in BARS:
        bar = QPainterPath()
        bar.addRoundedRect(QRectF(margin + x * scale, margin + y * scale, 7 * scale, h * scale), 3.5 * scale, 3.5 * scale)
        p.fillPath(bar, QColor(color))
    p.end()
    return image


def write_ico(path, sizes):
    """Windows icon: one PNG per size inside an .ico (Windows Vista and later read PNG entries)."""
    import struct
    from PyQt6.QtCore import QBuffer, QIODevice
    images = []
    for size in sizes:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        draw(size).save(buffer, "PNG")
        images.append((size, bytes(buffer.data())))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in images:
        side = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    Path(path).write_bytes(header + entries + b"".join(data for _, data in images))


def main():
    app = QGuiApplication(sys.argv)
    OUT.mkdir(exist_ok=True)
    draw(1024).save(str(OUT / "icon-1024.png"))
    draw(512).save(str(ROOT / "src" / "icons" / "app.png"))  # window and Dock icon, travels with code updates
    iconset = OUT / "Taggo.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir()
    for base in (16, 32, 128, 256, 512):
        draw(base).save(str(iconset / f"icon_{base}x{base}.png"))
        draw(base * 2).save(str(iconset / f"icon_{base}x{base}@2x.png"))
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(OUT / "Taggo.icns")], check=True)
    write_ico(OUT / "Taggo.ico", (16, 24, 32, 48, 64, 128, 256))
    shutil.rmtree(iconset)
    print("готово:", OUT / "Taggo.icns", OUT / "icon-1024.png")


if __name__ == "__main__":
    main()
