"""Small passive toast window (progress / completion notices)."""

from __future__ import annotations

import logging

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import win32

logger = logging.getLogger(__name__)


class ToastWindow(QWidget):
    WIDTH = 360

    def __init__(self):
        flags = (
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFixedWidth(self.WIDTH)
        self._text = ""
        self._font = QFont("Microsoft YaHei UI", 9)
        self._height = 54
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_toast(self, text: str, seconds: float = 4.0, anchor: QRect | None = None) -> None:
        self._text = str(text)[:180]
        metrics = QFontMetrics(self._font)
        bounds = metrics.boundingRect(
            QRect(0, 0, self.WIDTH - 64, 400),
            Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter,
            self._text,
        )
        self._height = max(52, min(96, bounds.height() + 26))
        self.setFixedHeight(self._height)
        self._place(anchor)
        self.show()
        self.raise_()
        self.setWindowOpacity(0.95)
        self._hide_timer.start(max(800, int(seconds * 1000)))
        self.update()

    def _place(self, anchor: QRect | None) -> None:
        screen = None
        if anchor is not None:
            screen = QGuiApplication.screenAt(anchor.center())
        screen = screen or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
        if anchor is not None:
            x = anchor.center().x() - self.width() // 2
            y = anchor.y() - self.height() - 8
            if y < geo.y() + 8:
                y = anchor.y() + anchor.height() + 8
        else:
            x = geo.x() + (geo.width() - self.width()) // 2
            y = geo.y() + geo.height() - self.height() - 24
        x = max(geo.x() + 8, min(x, geo.x() + geo.width() - self.width() - 8))
        y = max(geo.y() + 8, min(y, geo.y() + geo.height() - self.height() - 8))
        self.move(x, y)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self._apply_flags)

    def _apply_flags(self) -> None:
        try:
            hwnd = int(self.winId())
            win32.set_no_activate(hwnd)
            win32.set_topmost(hwnd)
            win32.set_click_through(hwnd, True)
        except Exception:
            logger.debug("toast flags failed", exc_info=True)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setPen(QPen(QColor("#2A3A5E"), 1))
        painter.setBrush(QColor(20, 33, 61, 240))
        painter.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 14, 14)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#7FB2E5"))
        painter.drawEllipse(QRectF(18, self.height() / 2 - 3, 6, 6))
        painter.setPen(QColor("#F4F7FC"))
        painter.setFont(self._font)
        painter.drawText(
            QRectF(34, 10, self.width() - 50, self.height() - 20),
            Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter,
            self._text,
        )
