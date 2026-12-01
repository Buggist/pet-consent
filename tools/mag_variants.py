"""Dev-only: compare magnifier border / marker variants on the real screen.

    .venv\\Scripts\\python.exe tools\\mag_variants.py

Writes data/shot_preview/mag_borders.png and mag_cross.png for eyeballing.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

from app.shot.capture import grab_desktop

OUT = ROOT / "data" / "shot_preview"
SIDE = 132
ZOOM = 6
SOURCE = SIDE // ZOOM


def magnified(capture, px: int, py: int) -> QImage:
    patch = capture.crop(QRect(px - SOURCE // 2, py - SOURCE // 2, SOURCE, SOURCE))
    return patch.scaled(SIDE, SIDE, Qt.IgnoreAspectRatio, Qt.FastTransformation)


def border_a(p: QPainter, box: QRect) -> None:
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(0, 0, 0, 210), 3))
    p.drawRect(box.adjusted(-1, -1, 1, 1))
    p.setPen(QPen(QColor(255, 255, 255), 1))
    p.drawRect(box)


def border_b(p: QPainter, box: QRect) -> None:
    for offset, alpha in ((5, 26), (4, 40), (3, 58), (2, 82)):
        p.setPen(QPen(QColor(0, 0, 0, alpha), 1))
        p.drawRect(box.adjusted(-offset, -offset, offset, offset))
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(0, 0, 0, 230), 1))
    p.drawRect(box.adjusted(-1, -1, 1, 1))
    p.setPen(QPen(QColor(255, 255, 255), 1))
    p.drawRect(box)


def border_c(p: QPainter, box: QRect) -> None:
    for offset, alpha in ((9, 20), (7, 30), (5, 44), (3, 62)):
        p.setPen(QPen(QColor(0, 0, 0, alpha), 1))
        p.drawRect(box.adjusted(-offset, -offset, offset, offset))
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 190), 1))
    p.drawRect(box)


def cross(p: QPainter, box: QRect, width: float, halo: float, pixel_box: bool) -> None:
    cx, cy = box.center().x() + 0.5, box.center().y() + 0.5
    arm = 11
    p.setPen(QPen(QColor(0, 0, 0, 210), halo, Qt.SolidLine, Qt.FlatCap))
    p.drawLine(QPointF(cx - arm, cy), QPointF(cx + arm, cy))
    p.drawLine(QPointF(cx, cy - arm), QPointF(cx, cy + arm))
    p.setPen(QPen(QColor("#FF2626"), width, Qt.SolidLine, Qt.FlatCap))
    p.drawLine(QPointF(cx - arm, cy), QPointF(cx + arm, cy))
    p.drawLine(QPointF(cx, cy - arm), QPointF(cx, cy + arm))
    if pixel_box:
        p.setPen(QPen(QColor(255, 255, 255, 235), 1))
        p.drawRect(QRectF(cx - ZOOM / 2, cy - ZOOM / 2, ZOOM, ZOOM))


def sheet(tiles, labels, name: str, background: QImage) -> None:
    pad, gap = 26, 22
    width = pad * 2 + len(tiles) * SIDE + (len(tiles) - 1) * gap
    height = pad * 2 + SIDE + 30
    canvas = background.copy()
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.fillRect(canvas.rect(), QColor(18, 24, 34, 190))
    font = QFont("Microsoft YaHei UI", 9)
    painter.setFont(font)
    for index, (image, decorate) in enumerate(tiles):
        x = pad + index * (SIDE + gap)
        y = pad
        box = QRect(x, y, SIDE, SIDE)
        painter.drawImage(box, image)
        decorate(painter, box)
        painter.setPen(QColor("#E8F0FB"))
        painter.drawText(QRect(x, y + SIDE + 6, SIDE, 22), Qt.AlignCenter, labels[index])
    painter.end()
    canvas.save(str(OUT / name), "PNG")
    print("wrote", OUT / name)


def busy_point(capture) -> tuple[int, int]:
    """Pick a mid-tone, colourful patch so border/shadow differences show up."""
    canvas = capture.canvas
    width, height = canvas.width(), canvas.height()
    best = (-1.0, width // 2, height // 2)
    step = 48
    for y in range(int(height * 0.12), int(height * 0.9), step):
        for x in range(int(width * 0.08), int(width * 0.9), step):
            colours = set()
            total = 0
            count = 0
            for dy in range(0, SOURCE, 2):
                for dx in range(0, SOURCE, 2):
                    c = canvas.pixelColor(x + dx, y + dy)
                    total += c.red() + c.green() + c.blue()
                    count += 1
                    colours.add((c.red() >> 3, c.green() >> 3, c.blue() >> 3))
            lum = total / (3 * count)
            if not 45 < lum < 215:
                continue
            score = len(colours) + min(lum, 255 - lum) / 40.0
            if score > best[0]:
                best = (score, x, y)
    return best[1] + SOURCE // 2, best[2] + SOURCE // 2


def main() -> int:
    app = QApplication(sys.argv)
    capture = grab_desktop()
    px, py = busy_point(capture)
    print("patch at", px, py)
    patch = magnified(capture, px, py)
    background = capture.canvas.copy()

    sheet(
        [
            (patch, lambda p, b: (border_a(p, b), cross(p, b, 1.8, 3.2, False))),
            (patch, lambda p, b: (border_b(p, b), cross(p, b, 1.8, 3.2, False))),
            (patch, lambda p, b: (border_c(p, b), cross(p, b, 1.8, 3.2, False))),
        ],
        ["A 黑3+白1（现状）", "B 黑1+白1+阴影", "C 无边框+阴影"],
        "mag_borders.png",
        background,
    )
    sheet(
        [
            (patch, lambda p, b: (border_b(p, b), cross(p, b, 1.8, 3.2, False))),
            (patch, lambda p, b: (border_b(p, b), cross(p, b, 3.0, 4.6, False))),
            (patch, lambda p, b: (border_b(p, b), cross(p, b, 1.8, 3.2, True))),
        ],
        ["细准心 1.8px（现状）", "粗准心 3.0px", "细准心 + 像素框"],
        "mag_cross.png",
        background,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
