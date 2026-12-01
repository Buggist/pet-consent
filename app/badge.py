"""Compact status chip anchored above the pet's head.

It replaces the old top-right badge. One attention anchor: the chip follows the
pet, doubles as the end-of-turn notice, and never competes with the consent
bubble (the bubble hides it while asking).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import QWidget

from . import win32
from .bubble import HumanButton
from .config import Config
from .hover import HoverWatch

logger = logging.getLogger(__name__)


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _elapsed(data: dict) -> int:
    start = data.get("start_after") or data.get("granted_at")
    if not start:
        return 0
    try:
        return max(0, int(time.time() - datetime.fromisoformat(start).timestamp()))
    except (ValueError, TypeError):
        return 0


class BadgeWindow(QWidget):
    revoke_requested = Signal()
    yield_requested = Signal()
    view_requested = Signal()

    WIDTH = 236
    BODY_H = 44
    POINTER = 10
    HEIGHT = BODY_H + POINTER

    # Hover expansion: the card is one line tall at rest; with the cursor on it,
    # a long notice is shown in full — wrapped, on a wider card — instead of
    # an ellipsis.
    EXPANDED_W = 340
    EXPANDED_TOP = 40
    META_ROW = 17
    MAX_BODY_H = 210

    def __init__(self, config: Config):
        flags = (
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        super().__init__(None, flags)
        self.cfg = config
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setWindowTitle("桌宠状态")
        self.setFixedSize(self.WIDTH, self.HEIGHT)

        self._mode = "available"
        self._title = "电脑当前可用"
        self._subtitle = ""
        self._dot = QColor("#2ECC71")
        self._button_kind = ""
        self._data: dict = {}
        self._pulse = 0
        self._pointer_x = self.WIDTH // 2
        self._pointer_up = False
        self._anchor = QRect(0, 0, 240, 258)
        self._width = self.WIDTH
        self._body_h = self.BODY_H
        self._expanded = False
        self._header = "电脑当前可用"
        self._notice_text = ""
        self._done_text = ""
        self._font_msg = QFont("Microsoft YaHei UI", 9)

        self._button = HumanButton("收回", self)
        self._button.setGeometry(self.WIDTH - 64, 8, 54, 28)
        self._button.setCursor(Qt.PointingHandCursor)
        self._button.clicked.connect(self._on_button)
        self.setStyleSheet(
            """
            QPushButton {
                font-family: "Microsoft YaHei UI"; font-size: 11px; font-weight: 600;
                border-radius: 8px; border: none;
            }
            QPushButton#danger { background: #C0392B; color: white; }
            QPushButton#danger:hover { background: #D64535; }
            QPushButton#primary { background: #2F5FA8; color: white; }
            QPushButton#primary:hover { background: #3B72C4; }
            QPushButton#warn { background: #B7791F; color: white; }
            QPushButton#warn:hover { background: #C98A2A; }
            """
        )
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(650)
        self._pulse_timer.timeout.connect(self._on_pulse)
        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.timeout.connect(self.hide_badge)
        # Poll the cursor instead of trusting enter/leave (a tool window shown
        # under the cursor can get Enter and never Leave).
        self._hover = HoverWatch(self)
        self._hover.changed.connect(self._on_hover)

    # ------------------------------------------------------------------ modes
    def show_available(self) -> None:
        self._mode = "available"
        self._title = "电脑当前可用"
        self._header = "电脑当前可用"
        self._subtitle = "AI 未占用鼠标 / 键盘"
        self._dot = QColor("#2ECC71")
        self._button.hide()
        self._show(auto_hide_ms=4000)
        self._pulse_timer.stop()

    def show_granted(self, data: dict) -> None:
        self._mode = "granted"
        self._title = "AI 占用中"
        self._header = "AI 占用中"
        self._dot = QColor("#E74C3C")
        self._set_button("收回", "danger")
        self._data = data
        self._update_text()
        self._show()

    def show_waiting(self, data: dict) -> None:
        self._mode = "waiting"
        self._title = "AI 在等你"
        self._header = "AI 在等你"
        self._subtitle = "点按钮；你不动会自动开始"
        self._dot = QColor("#F1C40F")
        self._set_button("我已让出", "primary")
        self._data = data
        self._show()
        self._pulse_timer.stop()

    def show_warning(self, title: str = "你在用电脑", subtitle: str = "继续操作我就收回") -> None:
        """Brief heads-up before taking the computer back from an agent."""
        self._mode = "warning"
        self._title = title
        self._header = title
        self._subtitle = subtitle
        self._dot = QColor("#F39C12")
        self._set_button("收回", "danger")
        self._show()
        self._pulse_timer.stop()

    def show_paused(self, data: dict) -> None:
        self._mode = "paused"
        self._title = "已暂停"
        self._header = "已暂停"
        self._subtitle = "检测到你在操作"
        self._dot = QColor("#F1C40F")
        self._set_button("结束", "warn")
        self._data = data
        self._show()
        self._pulse_timer.stop()

    def show_notice(self, kind: str, text: str) -> None:
        """Card for a unified notice: ``question`` or ``action``.

        ``question`` opens DSH when clicked (the answer happens in the chat),
        ``action`` just acknowledges and disappears.
        """
        asking = kind == "question"
        self._mode = "notice_view" if asking else "notice_dismiss"
        self._title = "需要你回答" if asking else "需要你操作"
        self._header = self._title
        self._notice_text = str(text)
        metrics = QFontMetrics(QFont("Microsoft YaHei UI", 8))
        self._subtitle = metrics.elidedText(str(text), Qt.ElideRight, self._width - 100)
        self._dot = QColor("#4E9AF1") if asking else QColor("#F39C12")
        self._set_button("去回答" if asking else "知道了", "primary" if asking else "warn")
        self._data = {}
        self._show(persistent=True)
        self._pulse_timer.stop()

    def show_done(self, text: str = "本轮完成", at: str | None = None) -> None:
        self._mode = "done"
        self._header = "本轮完成"
        # Agents pass whole sentences now ("整理好了 12 个文件"), so elide
        # instead of letting the painter clip them mid-glyph.
        metrics = QFontMetrics(QFont("Microsoft YaHei UI", 11, QFont.Bold))
        self._done_text = str(text)
        self._title = (
            metrics.elidedText(str(text), Qt.ElideRight, self._width - 100) or "本轮完成"
        )
        stamp = ""
        if at:
            try:
                stamp = datetime.fromisoformat(at).strftime("%H:%M")
            except (ValueError, TypeError):
                stamp = ""
        if not stamp:
            stamp = datetime.now().strftime("%H:%M")
        self._subtitle = f"{stamp} · 查看 DSH"
        self._dot = QColor("#2ECC71")
        self._set_button("查看", "primary")
        self._data = {}
        self._show(persistent=True)
        self._pulse_timer.stop()

    @property
    def mode(self) -> str:
        return self._mode

    def update_from(self, data: dict) -> None:
        self._data = data
        if self._mode == "granted":
            self._update_text()
        self.follow(self._anchor)

    def hide_badge(self) -> None:
        self._auto_hide_timer.stop()
        self._pulse_timer.stop()
        self._hover.stop()
        self._collapse()
        self.hide()

    # -------------------------------------------------------------- expansion
    def _collapse(self) -> None:
        if not self._expanded and self._body_h == self.BODY_H and self._width == self.WIDTH:
            return
        self._expanded = False
        self._width = self.WIDTH
        self._body_h = self.BODY_H
        self.setFixedSize(self._width, self._body_h + self.POINTER)

    def _message_text(self) -> str:
        return self._done_text if self._mode == "done" else self._notice_text

    def _needs_expansion(self, text: str) -> bool:
        """True when the rest state would elide this text."""
        metrics = QFontMetrics(QFont("Microsoft YaHei UI", 8))
        return bool(text) and metrics.horizontalAdvance(text) > self._width - 100

    def _expanded_body_h(self, text: str) -> int:
        metrics = QFontMetrics(self._font_msg)
        bounds = metrics.boundingRect(
            QRect(0, 0, self.EXPANDED_W - 36, 4000),
            Qt.TextWordWrap | Qt.AlignLeft,
            text,
        )
        footer = self.META_ROW if self._mode == "done" else 0
        return self.EXPANDED_TOP + int(bounds.height()) + 10 + footer

    def _set_size(self, width: int, body_h: int, expanded: bool) -> None:
        body_h = max(self.BODY_H, min(self.MAX_BODY_H, body_h))
        if body_h == self._body_h and expanded == self._expanded and width == self._width:
            return
        self._expanded = expanded
        self._width = width
        self._body_h = body_h
        self.setFixedSize(width, body_h + self.POINTER)
        self.follow(self._anchor)
        self.update()

    def _on_hover(self, hovered: bool) -> None:
        """Show the whole notice while the cursor rests on the card."""
        if not self.isVisible():
            return
        if self._mode not in ("notice_view", "notice_dismiss", "done"):
            return
        text = self._message_text()
        if hovered and self._needs_expansion(text):
            self._set_size(self.EXPANDED_W, self._expanded_body_h(text), expanded=True)
        else:
            self._set_size(self.WIDTH, self.BODY_H, expanded=False)

    # --------------------------------------------------------------- placement
    def follow(self, pet_rect: QRect) -> None:
        """Anchor above the pet's head, flip below near the screen top."""
        self._anchor = QRect(pet_rect)
        screen = QGuiApplication.screenAt(pet_rect.center()) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
        head_y = pet_rect.y() + int(pet_rect.height() * 0.17)
        x = pet_rect.center().x() - self._width // 2
        y = head_y - self._body_h + 6
        self._pointer_up = False
        if y < geo.y() + 6:
            # Not enough room above: sit at the pet's feet and point up.
            y = pet_rect.y() + pet_rect.height() - 4
            self._pointer_up = True
        height = self._body_h + self.POINTER
        x = max(geo.x() + 6, min(x, geo.x() + geo.width() - self._width - 6))
        y = max(geo.y() + 6, min(y, geo.y() + geo.height() - height - 6))
        self._pointer_x = max(
            18, min(pet_rect.center().x() - x, self._width - 18)
        )
        self.move(x, y)
        self._button.move(self._width - 64, (self.POINTER if self._pointer_up else 1) + 7)
        self.update()

    # -------------------------------------------------------------- internals
    def _show(self, auto_hide_ms: int = 0, persistent: bool = False) -> None:
        self._auto_hide_timer.stop()
        self._collapse()
        self.follow(self._anchor)
        self.show()
        self.raise_()
        if not persistent:
            self._pulse_timer.start()
        if auto_hide_ms > 0:
            self._auto_hide_timer.start(auto_hide_ms)
        self.update()

    def _update_text(self) -> None:
        data = self._data
        requester = str(data.get("requester", "AI"))[:24]
        elapsed = _fmt(_elapsed(data))
        scopes = " / ".join(data.get("scope_labels") or [])
        full = f"已用 {elapsed}" + (f" · {scopes}" if scopes else "")
        metrics = QFontMetrics(QFont("Microsoft YaHei UI", 8))
        self._subtitle = metrics.elidedText(full, Qt.ElideRight, self._width - 100)
        self.setToolTip(f"{requester} · {full}")
        self.update()

    def _set_button(self, text: str, kind: str) -> None:
        self._button.setText(text)
        self._button.setObjectName(kind)
        self._button.style().unpolish(self._button)
        self._button.style().polish(self._button)
        self._button.show()

    def _on_button(self) -> None:
        if self._mode == "waiting":
            self.yield_requested.emit()
        elif self._mode in ("done", "notice_view"):
            self.view_requested.emit()
        elif self._mode == "notice_dismiss":
            self.hide_badge()
        else:
            self.revoke_requested.emit()

    def _on_pulse(self) -> None:
        self._pulse = (self._pulse + 1) % 2
        self.update()

    # ----------------------------------------------------------------- events
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Re-arm here, not in _show(): the screenshot path hides and re-shows
        # our windows directly (shot/controller.py::_restore_own), and a plain
        # hide() stops the watch.
        self._hover.start()
        QTimer.singleShot(0, self._apply_flags)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._hover.stop()
        super().hideEvent(event)

    def _apply_flags(self) -> None:
        try:
            hwnd = int(self.winId())
            win32.set_no_activate(hwnd)
            if self.cfg.get("always_on_top", True):
                win32.set_topmost(hwnd)
            if self.cfg.get("exclude_from_capture", True):
                win32.set_exclude_from_capture(hwnd, True)
            self.setWindowOpacity(0.97)
        except Exception:
            logger.exception("badge flags failed")

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._mode in ("done", "available", "notice_dismiss"):
            self.hide_badge()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        body_top = self.POINTER if self._pointer_up else 1
        body = QRectF(1, body_top, self.width() - 2, self._body_h - 2)
        painter.setPen(QPen(QColor("#2A3A5E"), 1))
        painter.setBrush(QColor(20, 33, 61, 242))
        painter.drawRoundedRect(body, 14, 14)

        # Pointer to the pet's head.
        px = self._pointer_x
        if self._pointer_up:
            points = [
                (px - 9, body_top + 1),
                (px + 9, body_top + 1),
                (px, 1),
            ]
        else:
            points = [
                (px - 9, body_top + self._body_h - 2),
                (px + 9, body_top + self._body_h - 2),
                (px, body_top + self._body_h + self.POINTER - 2),
            ]
        painter.setBrush(QColor(20, 33, 61, 242))
        painter.setPen(QPen(QColor("#2A3A5E"), 1))
        painter.drawPolygon([QPoint(*p) for p in points])

        radius = 7 if (self._pulse and self._mode == "granted") else 5
        dot_cy = body_top + (12 if self._expanded else self._body_h / 2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._dot)
        painter.drawEllipse(QRectF(18 - radius, dot_cy - radius, radius * 2, radius * 2))

        if self._expanded:
            self._paint_expanded(painter, body_top)
            return

        painter.setPen(QColor("#F4F7FC"))
        painter.setFont(QFont("Microsoft YaHei UI", 11, QFont.Bold))
        painter.drawText(
            QRectF(30, body_top + 3, self._width - 100, 20),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._title,
        )

        painter.setPen(QColor("#9FB3D1"))
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.drawText(
            QRectF(30, body_top + 22, self._width - 100, 17),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._subtitle,
        )

    def _paint_expanded(self, painter: QPainter, body_top: int) -> None:
        """Whole message, wrapped, instead of one elided line."""
        painter.setPen(QColor("#F4F7FC"))
        painter.setFont(QFont("Microsoft YaHei UI", 11, QFont.Bold))
        painter.drawText(
            QRectF(30, body_top + 3, self._width - 100, 20),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._header,
        )

        bottom = self.META_ROW + 6 if self._mode == "done" else 6
        painter.setPen(QColor("#DCE7F7"))
        painter.setFont(self._font_msg)
        painter.drawText(
            QRectF(
                18,
                body_top + self.EXPANDED_TOP,
                self._width - 36,
                self._body_h - self.EXPANDED_TOP - bottom,
            ),
            Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop,
            self._message_text(),
        )

        if self._mode == "done":
            painter.setPen(QColor("#9FB3D1"))
            painter.setFont(QFont("Microsoft YaHei UI", 8))
            painter.drawText(
                QRectF(18, body_top + self._body_h - self.META_ROW - 4, self._width - 36, self.META_ROW),
                Qt.AlignLeft | Qt.AlignVCenter,
                self._subtitle,
            )
