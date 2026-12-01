"""Annotation model + rendering for screenshots.

Annotations are stored in *overlay logical* coordinates and rendered twice:
as a live preview on the overlay, and once more into the cropped image at
device resolution so the copied PNG stays sharp.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF

ACCENT = QColor("#FF3B30")
HALO = QColor(255, 255, 255, 230)
SHADOW = QColor(0, 0, 0, 90)


@dataclass
class Annotation:
    kind: str  # "rect" | "arrow" | "number"
    start: QPoint
    end: QPoint
    number: int = 0
    color: QColor = field(default_factory=lambda: QColor(ACCENT))


def arrow_head(start: QPoint, end: QPoint, size: float = 15.0) -> QPolygonF:
    """Triangle for the arrow tip (works for zero-length lines too)."""
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    length = math.hypot(dx, dy)
    if length < 0.001:
        dx, dy, length = 1.0, 0.0, 1.0
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    base = QPointF(end.x() - ux * size, end.y() - uy * size)
    half = size * 0.46
    return QPolygonF(
        [
            QPointF(end.x(), end.y()),
            QPointF(base.x() + px * half, base.y() + py * half),
            QPointF(base.x() - px * half, base.y() - py * half),
        ]
    )


def _rounded(rect: QRect) -> QRectF:
    r = QRectF(rect.normalized()).adjusted(-1.0, -1.0, 1.0, 1.0)
    return r


def draw_annotation(painter: QPainter, ann: Annotation, origin: QPoint | None = None) -> None:
    """Draw one annotation; ``origin`` is subtracted so crops can reuse it."""
    ox = origin.x() if origin is not None else 0
    oy = origin.y() if origin is not None else 0
    start = QPoint(ann.start.x() - ox, ann.start.y() - oy)
    end = QPoint(ann.end.x() - ox, ann.end.y() - oy)

    if ann.kind == "rect":
        box = _rounded(QRect(start, end))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(HALO, 5.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawRoundedRect(box, 3.0, 3.0)
        painter.setPen(QPen(ann.color, 2.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawRoundedRect(box, 3.0, 3.0)
        return

    if ann.kind == "arrow":
        head = arrow_head(start, end)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(HALO, 6.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawLine(start, end)
        painter.drawPolygon(head)
        painter.setPen(QPen(ann.color, 3.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(ann.color)
        painter.drawLine(start, end)
        painter.drawPolygon(head)
        return

    # number badge
    radius = 13.0
    centre = QPointF(end.x(), end.y())
    painter.setPen(QPen(HALO, 2.5))
    painter.setBrush(ann.color)
    painter.drawEllipse(centre, radius, radius)
    font = QFont("Microsoft YaHei UI", 10)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(
        QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2),
        Qt.AlignCenter,
        str(ann.number or 1),
    )


def render_annotations(
    image: QImage,
    annotations: list[Annotation],
    origin: QPoint,
    dpr: float = 1.0,
) -> QImage:
    """Bake annotations into a copy of ``image`` (device pixels, scaled by dpr)."""
    if image.isNull() or not annotations:
        return image
    out = image.convertToFormat(QImage.Format_ARGB32)
    painter = QPainter(out)
    try:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.scale(max(0.1, float(dpr)), max(0.1, float(dpr)))
        for ann in annotations:
            draw_annotation(painter, ann, origin)
    finally:
        painter.end()
    return out
