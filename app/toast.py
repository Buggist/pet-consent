"""Small passive toast window (progress / completion notices).

The toast floats above everything but is click-through, so it never steals a
click. It stays compact by default; with the cursor resting on it, it grows to
show the whole message and stops counting down — otherwise a long notice would
be cut off before it could be read.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import win32
from .hover import HoverWatch

logger = logging.getLogger(__name__)

MIN_H = 52
COLLAPSED_H = 96
MAX_EXPANDED_H = 460
MAX_TEXT = 1200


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
        self._height = MIN_H
        self._full_height = MIN_H
        self._seconds = 4.0
        self._anchor: QRect | None = None
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        # Click-through windows never get enter/leave, so poll the cursor.
        self._hover = HoverWatch(self)
        self._hover.changed.connect(self._on_hover)

    def show_toast(self, text: str, seconds: float = 4.0, anchor: QRect | None = None) -> None:
        self._text = str(text)[:MAX_TEXT]
        self._seconds = float(seconds)
        self._anchor = QRect(anchor) if anchor is not None else None
        self._full_height = self._measure()
        self._height = max(MIN_H, min(COLLAPSED_H, self._full_height))
        self.setFixedHeight(self._height)
        self._place(self._anchor)
        self.show()
        self.raise_()
        self.setWindowOpacity(0.95)
        self._restart_timer(self._seconds)
        self.update()

    # ------------------------------------------------------------------ hover
    def _measure(self) -> int:
        if not self._text:
            return MIN_H
        metrics = QFontMetrics(self._font)
        bounds = metrics.boundingRect(
            QRect(0, 0, self.WIDTH - 50, 8000),
            Qt.TextWordWrap | Qt.AlignLeft,
            self._text,
        )
        return max(MIN_H, min(MAX_EXPANDED_H, int(bounds.height()) + 26))

    def _set_height(self, height: int) -> None:
        height = max(MIN_H, int(height))
        if height == self._height:
            return
        self._height = height
        self.setFixedHeight(height)
        self._place(self._anchor)
        self.update()

    def _on_hover(self, hovered: bool) -> None:
        if not self.isVisible():
            return
        if hovered:
            self._hide_timer.stop()
            self._set_height(self._full_height)
        else:
            self._set_height(max(MIN_H, min(COLLAPSED_H, self._full_height)))
            self._restart_timer(max(1.5, self._seconds))

    def _restart_timer(self, seconds: float) -> None:
        self._hide_timer.stop()
        if seconds > 0:
            self._hide_timer.start(max(800, int(seconds * 1000)))

    # -------------------------------------------------------------- placement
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

    # ----------------------------------------------------------------- events
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Re-arm on every show: the screenshot path hides and re-shows our
        # windows directly (shot/controller.py::_restore_own).
        self._hover.start()
        if not self._hide_timer.isActive():
            self._restart_timer(max(1.5, self._seconds))
        QTimer.singleShot(0, self._apply_flags)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._hover.stop()
        super().hideEvent(event)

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
