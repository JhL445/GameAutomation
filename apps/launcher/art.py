"""Local vector artwork for the launcher. Game icons come from installed files."""

from functools import lru_cache
from random import Random

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QFrame

PATHS = {
    "add": "M12 5v14M5 12h14",
    "play": "M7 4.8v14.4l12-7.2z",
    "stop": "M6 6h12v12H6z",
    "close": "M6 6l12 12M18 6L6 18",
    "reload": "M20 11a8 8 0 1 0-2 6M20 4v7h-7",
    "history": "M3 10a9 9 0 1 1 2 8M3 4v6h6M12 7v5l3 2",
    "monitor": "M4 4h16q2 0 2 2v9q0 2-2 2H4q-2 0-2-2V6q0-2 2-2M12 17v4M8 21h8",
    "sliders": "M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
    "folder": "M2 6q0-2 2-2h5l2.5 3H20q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Z",
    "arrow": "M6 9l6 6 6-6",
    "info": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5M12 8v.1",
    "mark": "M1 18L9 4h5L6 18z M9 18l6.5-11L22 18h-5l-1.5-2.6L14 18z",
}


@lru_cache(maxsize=96)
def icon(name, color="#bac5dd", size=18):
    fill = color if name in ("play", "stop", "mark") else "none"
    stroke = 0 if name == "mark" else 1.8
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<path d="{PATHS[name]}" stroke="{color}" stroke-width="{stroke}" '
        f'stroke-linecap="round" stroke-linejoin="round" fill="{fill}"/></svg>'
    )
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def gradient(g, *stops):
    for at, color in stops:
        g.setColorAt(at, QColor(color))
    return g


def paint_sky(p, width, h):
    """Draw the horizon, planet, distant stars and orbit lines in logical pixels."""
    rng = Random(331)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.fillRect(
        QRectF(0, 0, width, h),
        gradient(
            QLinearGradient(0, 0, width, h),
            (0, "#18203a"),
            (0.46, "#191d45"),
            (0.78, "#302873"),
            (1, "#131934"),
        ),
    )
    p.translate(width - 570, 0)

    def glow(x, y, radius, color):
        g = gradient(QRadialGradient(x, y, radius), (0, color), (1, "#001b2383"))
        p.setBrush(g)
        p.drawEllipse(QPointF(x, y), radius, radius)

    glow(207, 201, 297, "#d4554df1")
    glow(365, 132, 210, "#a029a6f9")
    for _ in range(235):
        x, y, r = rng.uniform(-240, 570), rng.uniform(0, h), rng.uniform(0.2, 1.05)
        p.setBrush(QColor(192, 215, 255, rng.randint(55, 210)))
        p.drawEllipse(QPointF(x, y), r, r)

    # Large low planet with a thin illuminated atmosphere.
    center = QPointF(421, 343)
    radius = 319
    glow(313, 63, 113, "#ac7efff8")
    planet = gradient(
        QRadialGradient(center, radius),
        (0, "#0b1024"),
        (0.72, "#131631"),
        (0.92, "#2e2b67"),
        (0.98, "#5065ba"),
        (0.995, "#779adf"),
        (1, "#d1fcff"),
    )
    p.setBrush(planet)
    p.drawEllipse(center, radius, radius)
    p.save()
    p.translate(324, 87)
    p.rotate(-12)
    p.setBrush(Qt.NoBrush)
    for r, ry, alpha in [(247, 30, 70), (284, 41, 152), (302, 48, 67), (405, 73, 85)]:
        p.setPen(QPen(QColor(191, 223, 255, alpha), 1))
        p.drawEllipse(QPointF(0, 0), r, ry)
    p.restore()
    p.setPen(Qt.NoPen)
    for x, y, r in ((140, 43, 2.3), (260, 140, 2.5), (324, 39, 3.1), (511, 88, 2)):
        glow(x, y, 16, "#ad85ddff")
        p.setBrush(QColor("#e2f4ff"))
        p.drawEllipse(QPointF(x, y), r, r)
    for x, y, length in [(35, 73, 126), (107, 31, 76), (166, 85, 144), (-56, 58, 73)]:
        p.setPen(
            QPen(
                gradient(
                    QLinearGradient(x, y, x + length, y - length * 0.37),
                    (0, "#ebeeff"),
                    (1, "#0084a6ff"),
                ),
                1.4,
            )
        )
        p.drawLine(QPointF(x, y), QPointF(x + length, y - length * 0.37))
        p.setPen(Qt.NoPen)
        glow(x, y, 7, "#d0bfb5ff")
    p.fillRect(
        QRectF(570 - width, 0, width, h),
        gradient(
            QLinearGradient(0, 0, 0, h), (0, "#00111524"), (0.62, "#10111524"), (1, "#9e101321")
        ),
    )


class Banner(QFrame):
    background = None

    def paintEvent(self, event):
        ratio = self.devicePixelRatioF()
        size = self.size() * ratio
        if self.background is None or self.background.size() != size:
            self.background = QPixmap(size)
            self.background.setDevicePixelRatio(ratio)
            painter = QPainter(self.background)
            paint_sky(painter, self.width(), self.height())
            painter.end()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.background)
        painter.end()


def rounded_icon(source, side=46):
    size = side * 2
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), 21, 21)
    p.setClipPath(path)
    p.drawPixmap(pix.rect(), source.pixmap(QSize(size, size)))
    p.end()
    pix.setDevicePixelRatio(2)
    return pix
