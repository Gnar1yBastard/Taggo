"""Background of the Taggo .dmg window (660x420 points; Finder may cover the bottom ~60 with its path and status bars, so nothing lives there), at 1x and 2x. Run: QT_QPA_PLATFORM=offscreen venv/bin/python tools/dmg/make_background.py"""
from pathlib import Path
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QRadialGradient

app = QGuiApplication([])
HERE = Path(__file__).resolve().parent
W, H = 660, 420
APP_X, APPS_X, ICON_Y = 180, 480, 178  # icon centers, also used in dmg-settings.py
GREEN, AMBER = QColor("#41c06d"), QColor("#dfa83c")


def font(px, weight):
    f = QFont("SF Pro Display")
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


for scale, name in ((1, "background.png"), (2, "background@2x.png")):
    img = QImage(W * scale, H * scale, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    p.fillRect(0, 0, W, H, QColor("#111214"))
    for cx, cy, r, c, a in ((120, 230, 330, GREEN, 46), (560, 320, 360, AMBER, 38)):
        g = QRadialGradient(QPointF(cx, cy), r)
        col = QColor(c); col.setAlpha(a); g.setColorAt(0, col); col.setAlpha(0); g.setColorAt(1, col)
        p.fillRect(QRectF(0, 0, W, H), g)
    p.setPen(QColor("#f2f2f2"))
    p.setFont(font(30, QFont.Weight.Bold))
    p.drawText(QRectF(0, 38, W, 40), Qt.AlignmentFlag.AlignCenter, "Taggo")
    # arrow from the app to the folder, in the icon's two colours
    y = ICON_Y
    x0, x1 = APP_X + 86, APPS_X - 86
    grad_pen = QPen(GREEN, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    from PyQt6.QtGui import QLinearGradient, QBrush
    lg = QLinearGradient(x0, y, x1, y); lg.setColorAt(0, GREEN); lg.setColorAt(1, AMBER)
    grad_pen.setBrush(QBrush(lg))
    p.setPen(grad_pen)
    p.drawLine(QPointF(x0, y), QPointF(x1 - 4, y))
    head = QPainterPath(); head.moveTo(x1 - 16, y - 12); head.lineTo(x1, y); head.lineTo(x1 - 16, y + 12)
    p.setPen(QPen(AMBER, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPath(head)
    p.setPen(QColor("#6f7479"))
    p.setFont(font(11, QFont.Weight.Normal))
    p.drawText(QRectF(0, 300, W, 18), Qt.AlignmentFlag.AlignCenter,
               "Первый запуск: «Системные настройки → Конфиденциальность и безопасность → Всё равно открыть»")
    p.end()
    img.save(str(HERE / name))
    print(name, img.width(), img.height())
