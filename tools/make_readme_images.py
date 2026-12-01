#!/usr/bin/env python3
"""Render the README pictures: the pet with its consent bubble.

The pet excludes itself from screen capture (``WDA_EXCLUDEFROMCAPTURE`` is not
available for layered windows, so it hides for the ~45ms a grab takes), which
makes a normal screenshot impossible. These images are composited instead: the
real widgets are rendered into a QImage with a 2x transform, so the text is
sharp and nothing of the user's desktop ends up in the picture.

Usage:  .venv\\Scripts\\python.exe tools\\make_readme_images.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QWidget

app = QApplication([])

from app.badge import BadgeWindow
from app.bubble import BubbleWindow
from app.config import Config
from app.toast import ToastWindow

OUT = ROOT / "docs" / "images"
SCALE = 2

REASON = "整理下载文件夹：把 12 个文件按日期归类，再打开浏览器核对一遍清单，期间会切换两次前台窗口。"


def render_widget(painter: QPainter, widget: QWidget, x: float, y: float, w: float, h: float) -> None:
    """Draw a live widget at an arbitrary size, re-rasterising the text."""
    painter.save()
    painter.translate(x, y)
    painter.scale(w / widget.width(), h / widget.height())
    widget.render(painter, QPoint(0, 0))
    painter.restore()


def background(painter: QPainter, width: int, height: int) -> None:
    grad = QLinearGradient(0, 0, 0, height)
    grad.setColorAt(0.0, QColor("#F7FAFF"))
    grad.setColorAt(0.55, QColor("#EAF2FE"))
    grad.setColorAt(1.0, QColor("#DCE9FB"))
    painter.fillRect(QRectF(0, 0, width, height), grad)

    glow = QRadialGradient(QPointF(width * 0.72, height * 0.34), width * 0.55)
    glow.setColorAt(0.0, QColor(255, 255, 255, 190))
    glow.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(QRectF(0, 0, width, height), glow)


def pet_pixmap() -> QPixmap:
    path = ROOT / "assets" / "animations" / "idle" / "0001.png"
    pixmap = QPixmap(str(path))
    if pixmap.isNull():
        raise SystemExit(f"missing pet frame: {path}")
    return pixmap


def consent_bubble() -> BubbleWindow:
    cfg = Config(pathlib.Path(tempfile.mkdtemp()) / "config.json")
    bubble = BubbleWindow(cfg)
    bubble.show_request(
        {
            "requester": "dsh:ac004ca4",
            "reason": REASON,
            "eta_seconds": 120,
            "scope_labels": ["鼠标", "键盘", "前台"],
        },
        15,
    )
    return bubble


def hero() -> None:
    width, height = 1200, 700
    image = QImage(width * SCALE, height * SCALE, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHints(
        QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform
    )
    painter.scale(SCALE, SCALE)
    background(painter, width, height)

    # tagline on the left
    painter.setPen(QColor("#1B2C4F"))
    painter.setFont(QFont("Microsoft YaHei UI", 32, QFont.Bold))
    painter.drawText(QRectF(64, 210, 360, 120), Qt.AlignLeft | Qt.AlignTop, "AI 想用电脑？\n先问你一句")
    painter.setPen(QColor("#4A5F82"))
    painter.setFont(QFont("Microsoft YaHei UI", 13))
    painter.drawText(
        QRectF(64, 356, 330, 90),
        Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
        "同意 / 等我一下 / 现在不行\n随时按 Ctrl+Alt+Q 收回",
    )

    # pet, bottom right
    pet = pet_pixmap()
    pet_rect = QRectF(772, 268, 384, 384 * pet.height() / pet.width())

    # soft contact shadow under her
    shadow = QRadialGradient(
        QPointF(pet_rect.center().x(), pet_rect.bottom() - 26), pet_rect.width() * 0.42
    )
    shadow.setColorAt(0.0, QColor(60, 96, 150, 90))
    shadow.setColorAt(1.0, QColor(60, 96, 150, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(shadow)
    painter.drawEllipse(
        QRectF(
            pet_rect.center().x() - pet_rect.width() * 0.42,
            pet_rect.bottom() - 52,
            pet_rect.width() * 0.84,
            52,
        )
    )
    painter.drawPixmap(pet_rect, pet, QRectF(pet.rect()))

    # the consent bubble, anchored above her head (its thought dots point at her)
    bubble = consent_bubble()
    render_widget(painter, bubble, 430, 18, 483, 350)

    painter.end()
    image.save(str(OUT / "hero.png"), "PNG")
    print(f"hero.png {image.width()}x{image.height()}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    hero()
