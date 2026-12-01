"""The thought-bubble consent dialog."""

from __future__ import annotations

import logging
import math
import time
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import QPushButton, QWidget

from . import win32
from .config import Config

logger = logging.getLogger(__name__)

NAVY = QColor("#1E2A5A")
INK = QColor("#33415C")
MUTED = QColor("#6B7A99")
ACCENT = QColor("#2F5FA8")
SOFT = QColor("#EAF2FF")
AMBER = QColor("#B7791F")
AMBER_DEEP = QColor("#9A6416")
AMBER_GLOW = QColor("#C4801C")
AMBER_SOFT = QColor("#FDF3E2")

HOVER_POLL_MS = 80
GLOW_MS = 40
GLOW_PERIOD = 1.6

# Reason text: two lines at rest, fully readable while the cursor rests on the
# bubble (the bubble grows upward, its pointer to the pet stays put).
REASON_H = 48
MAX_REASON_EXTRA = 220
REASON_MAX_CHARS = 600


def _elide_reason(text: str) -> str:
    """Rest-state form of the reason: two lines' worth, then an ellipsis."""
    if len(text) <= 90:
        return text
    return text[:90].rstrip() + "…"


def _global_cursor_pos() -> QPoint:
    """Cursor position in global (virtual desktop) coordinates."""
    return QCursor.pos()



class HumanButton(QPushButton):
    """Ignore synthetic clicks so an agent cannot approve itself."""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        try:
            if win32.click_is_injected():
                logger.warning("ignored synthetic click on %r", self.text())
                event.ignore()
                return
        except Exception:
            logger.debug("injected-click check failed", exc_info=True)
        super().mousePressEvent(event)


class BubbleWindow(QWidget):
    accepted = Signal()
    deferred = Signal()
    denied = Signal()
    resume_requested = Signal()
    end_requested = Signal()
    hover_changed = Signal(bool)

    WIDTH = 420
    BODY_W = 404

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
        self.setWindowTitle("占用请求")
        self.setFixedWidth(self.WIDTH)

        self._font_title = QFont("Microsoft YaHei UI", 14, QFont.Bold)
        self._font_body = QFont("Microsoft YaHei UI", 10)
        self._font_meta = QFont("Microsoft YaHei UI", 8)
        self._font_chip = QFont("Microsoft YaHei UI", 9, QFont.DemiBold)
        self._font_ring = QFont("Microsoft YaHei UI", 9, QFont.Bold)
        self._font_pill = QFont("Microsoft YaHei UI", 8, QFont.DemiBold)

        self._mode = "request"
        self._title = ""
        self._reason = ""
        self._reason_full = ""
        self._meta = ""
        self._footnote = ""
        self._scopes: list[str] = []
        self._remaining = 15.0
        self._timeout = 15.0
        self._hover = False
        self._body_h = 270
        self._extra = 0
        self._pet_rect = QRect(560, 620, 240, 258)
        self._fade: QPropertyAnimation | None = None
        # Poll the real cursor instead of trusting enter/leave events: Qt
        # sometimes delivers Enter but never Leave (window shown under the
        # cursor, moved, or never tracked), which used to freeze the
        # countdown on "Ⅱ" forever.
        self._hover_timer = QTimer(self)
        self._hover_timer.setInterval(HOVER_POLL_MS)
        self._hover_timer.timeout.connect(self._refresh_hover)
        # Breathing amber halo, alive only while the cursor rests on the
        # bubble; 25fps is enough for a 1.6s sine and costs nothing otherwise.
        self._glow_timer = QTimer(self)
        self._glow_timer.setInterval(GLOW_MS)
        self._glow_timer.timeout.connect(self.update)

        self.btn_accept = self._button("同意", "primary")
        self.btn_defer = self._button("等我一下", "secondary")
        self.btn_deny = self._button("现在不行", "ghost")
        self.btn_resume = self._button("继续授权", "primary")
        self.btn_end = self._button("结束占用", "danger")

        self.btn_accept.clicked.connect(self.accepted.emit)
        self.btn_defer.clicked.connect(self.deferred.emit)
        self.btn_deny.clicked.connect(self.denied.emit)
        self.btn_resume.clicked.connect(self.resume_requested.emit)
        self.btn_end.clicked.connect(self.end_requested.emit)

        self.setStyleSheet(
            """
            QPushButton {
                font-family: "Microsoft YaHei UI";
                font-size: 14px;
                font-weight: 600;
            }
            QPushButton#primary {
                background: #24406E; color: #FFFFFF; border: none; border-radius: 10px;
            }
            QPushButton#primary:hover { background: #31538C; }
            QPushButton#primary:pressed { background: #1B3054; }
            QPushButton#secondary {
                background: #EAF2FF; color: #24406E;
                border: 1px solid #B9D2F2; border-radius: 10px;
            }
            QPushButton#secondary:hover { background: #DCEBFF; }
            QPushButton#ghost {
                background: transparent; color: #6B7A99; border: none;
            }
            QPushButton#ghost:hover { color: #C0392B; }
            QPushButton#danger {
                background: #C0392B; color: #FFFFFF; border: none; border-radius: 10px;
            }
            QPushButton#danger:hover { background: #D64535; }
            """
        )
        self.setFixedHeight(304)
        self._layout_buttons()

    def _button(self, text: str, name: str) -> HumanButton:
        button = HumanButton(text, self)
        button.setObjectName(name)
        button.setCursor(Qt.PointingHandCursor)
        button.setFixedHeight(38)
        button.setFont(QFont("Microsoft YaHei UI", 10, QFont.DemiBold))
        return button

    # ------------------------------------------------------------------ modes
    def show_request(self, req: dict[str, Any], timeout: int) -> None:
        self._mode = "request"
        self._title = "可以借我用一下电脑吗？"
        reason = str(req.get("reason", "")).strip()[:REASON_MAX_CHARS]
        self._reason_full = reason
        self._reason = _elide_reason(reason)
        eta = int(req.get("eta_seconds", 120))
        eta_text = f"{max(1, eta // 60)} 分钟" if eta >= 60 else f"{eta} 秒"
        self._meta = f'{req.get("requester", "未知")} · 预计 {eta_text}'
        self._scopes = list(req.get("scope_labels", []))
        hotkey = self.cfg.get("hotkey_revoke", "Ctrl+Alt+Q")
        self._footnote = f"{timeout} 秒后自动开始 · 占用中按 {hotkey} 可随时收回"
        self._timeout = max(1.0, float(timeout))
        self._remaining = self._timeout
        self._set_hover(False)
        self._extra = 0
        self._body_h = 270
        self.setFixedHeight(304)
        for button in (self.btn_resume, self.btn_end):
            button.hide()
        for button in (self.btn_accept, self.btn_defer, self.btn_deny):
            button.show()
        self._layout_buttons()
        self.update()

    def show_pause(self, _req: dict[str, Any]) -> None:
        self._mode = "pause"
        self._set_hover(False)
        self._title = "你接手了电脑"
        self._reason = "检测到你在操作，我已暂停。要继续让我占用，还是结束？"
        self._meta = ""
        self._footnote = "继续后仍可随时收回；5 分钟无操作会自动继续"
        self._scopes = []
        self._body_h = 222
        self.setFixedHeight(256)
        for button in (self.btn_accept, self.btn_defer, self.btn_deny):
            button.hide()
        for button in (self.btn_resume, self.btn_end):
            button.show()
        self._layout_buttons()
        self.update()

    def set_remaining(self, seconds: float) -> None:
        self._remaining = max(0.0, float(seconds))
        if self._mode == "request":
            if self._remaining <= 0:
                self._footnote = "正在开始…"
            self.update()

    def is_hovered(self) -> bool:
        return self._hover

    def _pause_visual(self) -> bool:
        """True when the bubble should look paused.

        The state pill is the only explanation; the footnote no longer
        repeats the rule (user feedback 2026-11-19).
        """
        return self._hover and bool(self.cfg.get("pause_countdown_on_hover", True))

    def _cursor_over_bubble(self) -> bool:
        """True only while the cursor is really on top of a visible bubble."""
        if not self.isVisible():
            return False
        try:
            return self.geometry().contains(_global_cursor_pos())
        except Exception:  # pragma: no cover - defensive
            return False

    def _set_hover(self, hovered: bool) -> None:
        if hovered == self._hover:
            return
        self._hover = hovered
        if hovered and self._mode == "request" and self.isVisible() and self._pause_visual():
            self._glow_timer.start()
        else:
            self._glow_timer.stop()
        self._set_expansion(hovered)
        self.update()
        self.hover_changed.emit(hovered)

    def _refresh_hover(self) -> None:
        self._set_hover(self._cursor_over_bubble())

    # ------------------------------------------------------------- expansion
    def _reason_view_h(self) -> int:
        return REASON_H + self._extra

    def _reason_needed_h(self) -> int:
        """Pixel height the full reason needs at the current width."""
        if not self._reason_full:
            return REASON_H
        metrics = QFontMetrics(self._font_body)
        bounds = metrics.boundingRect(
            QRect(0, 0, self.width() - 56, 4000),
            Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop,
            self._reason_full,
        )
        return int(bounds.height())

    def _set_expansion(self, expand: bool) -> None:
        """Grow the bubble upward while hovered so the reason is not cut.

        The bottom edge (and therefore the thought dots pointing at the pet)
        stays where it is; only the top grows, so the cursor that triggered the
        expansion stays inside the window and nothing flickers.
        """
        if self._mode != "request":
            return
        extra = 0
        if expand:
            needed = self._reason_needed_h()
            if needed > REASON_H:
                extra = int(min(MAX_REASON_EXTRA, needed - REASON_H + 4))
        if extra == self._extra:
            return
        self._extra = extra
        self.setFixedHeight(304 + extra)
        self._body_h = self.height() - 34
        self._layout_buttons()
        self._place(self._pet_rect)
        self.update()

    def _layout_buttons(self) -> None:
        if self._mode == "request":
            y = self._body_h - 56
            self.btn_accept.setGeometry(24, y, 112, 38)
            self.btn_defer.setGeometry(146, y, 112, 38)
            self.btn_deny.setGeometry(268, y, 112, 38)
        else:
            y = self._body_h - 56
            self.btn_resume.setGeometry(24, y, 168, 38)
            self.btn_end.setGeometry(208, y, 168, 38)

    # -------------------------------------------------------------- painting
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        body = QRectF(8, 8, self.width() - 16, self._body_h - 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 247))
        painter.drawRoundedRect(body, 24, 24)
        self._draw_glow(painter, body)
        path_pen = QPen(NAVY, 3)
        path_pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(path_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(body, 24, 24)

        # thought dots leading down-right toward the pet's head
        dots = [
            (self.width() - 92, self._body_h + 4, 8.0),
            (self.width() - 70, self._body_h + 18, 5.0),
            (self.width() - 55, self._body_h + 29, 3.0),
        ]
        for cx, cy, radius in dots:
            painter.setBrush(QColor(255, 255, 255, 250))
            painter.setPen(QPen(NAVY, 2.4))
            painter.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))

        painter.setPen(NAVY)
        painter.setFont(self._font_title)
        painter.drawText(QRectF(24, 18, 300, 34), Qt.AlignLeft | Qt.AlignVCenter, self._title)

        painter.setFont(self._font_body)
        painter.setPen(INK)
        reason_top = 56 if self._mode == "request" else 64
        extra = self._extra
        text = self._reason_full if extra else self._reason
        painter.drawText(
            QRectF(
                24,
                reason_top,
                self.width() - 56,
                self._reason_view_h() if self._mode == "request" else 64,
            ),
            Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop,
            text,
        )

        if self._mode == "request":
            painter.setFont(self._font_meta)
            painter.setPen(MUTED)
            painter.drawText(
                QRectF(24, 106 + extra, self.width() - 56, 20),
                Qt.AlignLeft | Qt.AlignVCenter,
                self._meta,
            )
            if self._pause_visual():
                self._draw_paused_pill(painter)

            x = 24.0
            for label in self._scopes:
                metrics = QFontMetrics(self._font_chip)
                width = metrics.horizontalAdvance(label) + 22
                chip = QRectF(x, 132 + extra, width, 24)
                painter.setPen(Qt.NoPen)
                painter.setBrush(SOFT)
                painter.drawRoundedRect(chip, 8, 8)
                painter.setFont(self._font_chip)
                painter.setPen(ACCENT)
                painter.drawText(chip, Qt.AlignCenter, label)
                x += width + 8

            painter.setFont(self._font_meta)
            painter.setPen(MUTED)
            painter.drawText(
                QRectF(24, 164 + extra, self.width() - 56, 38),
                Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop,
                self._footnote,
            )
            self._draw_countdown(painter)
        else:
            painter.setFont(self._font_meta)
            painter.setPen(MUTED)
            painter.drawText(
                QRectF(24, 122, self.width() - 56, 30),
                Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop,
                self._footnote,
            )

    def _draw_glow(self, painter: QPainter, body: QRectF) -> None:
        """Amber halo that breathes while the cursor rests on the bubble.

        Drawn *behind* the navy outline: a wide wash inside the edge plus a
        soft outer halo in the 8px transparent margin, so the glow reads as
        light rather than as a recoloured border.
        """
        if not self._pause_visual() or self._mode != "request":
            return
        phase = (time.monotonic() % GLOW_PERIOD) / GLOW_PERIOD
        pulse = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(2 * math.pi * phase))
        painter.save()
        painter.setBrush(Qt.NoBrush)

        # Outer halo (outside the navy border, over the transparent margin).
        for index, base_alpha in enumerate((120, 78, 46)):
            color = QColor(AMBER_GLOW)
            color.setAlpha(max(0, int(base_alpha * pulse)))
            painter.setPen(QPen(color, 2.6))
            inset = -1.4 - index * 2.1
            radius = 26.0 - index * 1.4
            painter.drawRoundedRect(body.adjusted(inset, inset, -inset, -inset), radius, radius)

        # Inner wash: brightest right against the border, fading inward.
        for index, base_alpha in enumerate((165, 118, 78, 46)):
            color = QColor(AMBER_GLOW)
            color.setAlpha(max(0, int(base_alpha * pulse)))
            painter.setPen(QPen(color, 3.2))
            inset = 1.6 + index * 2.1
            radius = max(10.0, 22.0 - index * 1.8)
            painter.drawRoundedRect(body.adjusted(inset, inset, -inset, -inset), radius, radius)
        painter.restore()

    def _draw_paused_pill(self, painter: QPainter) -> None:
        """State chip anchored right below the ring, where the eye already is."""
        text = "已暂停 · 移开继续"
        metrics = QFontMetrics(self._font_pill)
        text_w = metrics.horizontalAdvance(text)
        height = 22.0
        width = text_w + 46
        pill = QRectF(self.width() - 24 - width, 103.0 + self._extra, width, height)

        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(AMBER_DEEP)
        painter.drawRoundedRect(pill, height / 2, height / 2)

        bar_w, bar_h = 3.0, 9.0
        bar_y = pill.y() + (height - bar_h) / 2
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(QRectF(pill.x() + 13, bar_y, bar_w, bar_h), 1.2, 1.2)
        painter.drawRoundedRect(QRectF(pill.x() + 13 + bar_w + 3, bar_y, bar_w, bar_h), 1.2, 1.2)

        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(self._font_pill)
        painter.drawText(
            QRectF(pill.x() + 28, pill.y(), width - 36, height),
            Qt.AlignLeft | Qt.AlignVCenter,
            text,
        )
        painter.restore()

    def _draw_countdown(self, painter: QPainter) -> None:
        # Keep the ring inside the title band: the reason text starts at y=56,
        # so a 42px ring ending at y=53 never covers a glyph.
        size = 42.0
        rect = QRectF(self.width() - 70, 11, size, size)
        painter.setPen(Qt.NoPen)
        painter.setBrush(SOFT)
        painter.drawEllipse(rect)

        paused = self._pause_visual()
        color = AMBER_DEEP if paused else ACCENT
        pen = QPen(color, 4.6)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        inner = rect.adjusted(4, 4, -4, -4)
        if paused:
            # A dashed ring reads as "timing is frozen" even without text,
            # instead of the old solid ring plus a bare pause glyph.
            for index in range(8):
                start = 90 * 16 - index * 45 * 16
                painter.drawArc(inner, start, -20 * 16)
        else:
            fraction = 0.0 if self._timeout <= 0 else max(0.0, min(1.0, self._remaining / self._timeout))
            painter.drawArc(inner, 90 * 16, -int(360 * 16 * fraction))

        painter.setFont(self._font_ring)
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignCenter, str(max(0, int(round(self._remaining)))))

    # --------------------------------------------------------------- placement
    def _place(self, pet_rect: QRect) -> None:
        """Bottom-anchored placement: a taller bubble grows upward."""
        self._pet_rect = QRect(pet_rect)
        screen = QGuiApplication.screenAt(pet_rect.center()) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
        x = pet_rect.x() + pet_rect.width() - self.width() + 36
        y = pet_rect.y() - self.height() + 22
        if y < geo.y() + 8:
            y = pet_rect.y() + pet_rect.height() - 8
        x = max(geo.x() + 8, min(x, geo.x() + geo.width() - self.width() - 8))
        y = max(geo.y() + 8, min(y, geo.y() + geo.height() - self.height() - 8))
        self.move(x, y)

    def show_at(self, pet_rect: QRect) -> None:
        self._place(pet_rect)
        self._fade_in()

    def _fade_in(self) -> None:
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._refresh_hover()
        self._hover_timer.start()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(160)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.start()

    def hide_bubble(self) -> None:
        self._hover_timer.stop()
        self._glow_timer.stop()
        if self._fade is not None:
            self._fade.stop()
            self._fade = None
        self.hide()
        self._set_hover(False)

    # ----------------------------------------------------------------- events
    def enterEvent(self, event) -> None:  # noqa: N802
        self._refresh_hover()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._refresh_hover()
        super().leaveEvent(event)
