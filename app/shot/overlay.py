"""Full-screen selection overlay with rectangle / arrow / number annotations."""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .. import win32
from . import geometry
from .annotate import Annotation, draw_annotation, render_annotations
from .capture import DesktopCapture, logical_rect_from_physical

logger = logging.getLogger(__name__)

DIM = QColor(8, 14, 26, 140)
BORDER = QColor("#4FA3FF")
BORDER_SOFT = QColor(120, 190, 255, 210)
PILL_BG = QColor(12, 22, 40, 224)
TEXT = QColor("#F2F6FC")
MUTED = QColor("#A9C1E0")
ACTIVE_BG = QColor("#2F6FD0")

BUTTONS = [
    ("rect", "框 R"),
    ("arrow", "箭头 A"),
    ("number", "序号 N"),
    ("undo", "撤销"),
    ("done", "完成 ⏎"),
]
BUTTON_W = 58
BUTTON_H = 26
BUTTON_GAP = 6
PANEL_PAD = 7
PANEL_H = BUTTON_H + PANEL_PAD * 2

HINT_SELECT = "拖动选择区域 · 单击窗口直接截取 · Esc 取消"
HINT_ANNOTATE = "R 框 · A 箭头 · N 序号 · Ctrl+Z 撤销 · Enter 复制 · Esc 取消"
IDLE_CANCEL_MS = 180_000

# Pointer colours: a normal-sized crosshair, but fully saturated so it stands
# out inside the dimmed screenshot. Swap these two lines to go red instead.
CROSS_COLOR = QColor("#3DFF72")
CROSS_HALO = QColor(0, 0, 0, 190)
MAG_CROSS = QColor("#FF2626")
MAG_HALO = QColor(0, 0, 0, 210)


class CaptureOverlay(QWidget):
    """Freezes the desktop, lets the user pick a region, then annotate it."""

    finished = Signal(object, str)  # QImage, "820×460"
    cancelled = Signal()

    def __init__(self, capture: DesktopCapture, cfg=None, parent=None):
        flags = (
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.NoDropShadowWindowHint
        )
        super().__init__(parent, flags)
        self._capture = capture
        self._cfg = cfg
        self._virtual = QRect(capture.virtual_rect)
        self.setGeometry(self._virtual)
        self.setWindowTitle("截图")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        # The system crosshair is a 1px hairline and disappears on light spots;
        # hide it and draw a proper reticle instead.
        self.setCursor(Qt.BlankCursor)
        self.setAttribute(Qt.WA_InputMethodEnabled, False)

        self._bg = QPixmap.fromImage(capture.canvas).scaled(
            self._virtual.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation
        )

        self._phase = "select"
        self._tool = "rect"
        self._sel = QRect()
        self._press: QPoint | None = None
        self._cursor = QPoint(-4000, -4000)
        self._anns: list[Annotation] = []
        self._drawing: Annotation | None = None
        self._next_number = 1
        self._hover_window = QRect()
        self._hover_title = ""
        self._closed = False
        self._annotation_enabled = (
            bool(self._cfg.get("shot_annotation", True)) if cfg is not None else True
        )

        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(IDLE_CANCEL_MS)
        self._idle.timeout.connect(self._cancel)
        self._idle.start()

    # ------------------------------------------------------------------ window
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            hwnd = int(self.winId())
            win32.set_topmost(hwnd)
            # Our own grab must not contain this overlay either.
            win32.set_exclude_from_capture(hwnd)
        except Exception:  # noqa: BLE001
            logger.debug("overlay window flags failed", exc_info=True)
        self.activateWindow()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        self.grabKeyboard()

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            self.releaseKeyboard()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(event)

    def _teardown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._idle.stop()
        try:
            self.releaseKeyboard()
        except Exception:  # noqa: BLE001
            pass
        self.hide()
        self.deleteLater()

    # ------------------------------------------------------------------ helpers
    def _global(self, point: QPoint) -> QPoint:
        return point + self._virtual.topLeft()

    def _physical(self, point: QPoint) -> tuple[int, int]:
        globe = self._global(point)
        screen = QGuiApplication.screenAt(globe) or QGuiApplication.primaryScreen()
        dpr = float(screen.devicePixelRatio() or 1.0) if screen else 1.0
        return (round(globe.x() * dpr), round(globe.y() * dpr))

    def _window_at(self, point: QPoint) -> QRect:
        try:
            x, y = self._physical(point)
            hwnd = win32.top_window_at(x, y, skip_pid=os.getpid())
            if not hwnd:
                return QRect()
            rect = win32.window_frame_rect(hwnd)
            if rect is None:
                return QRect()
            logical = logical_rect_from_physical(QRect(*rect))
            self._hover_title = win32.window_title(hwnd)
            local = logical.translated(-self._virtual.x(), -self._virtual.y())
            return geometry.clamp_rect(local, self.rect())
        except Exception:  # noqa: BLE001
            logger.debug("window pick failed", exc_info=True)
            return QRect()

    def _update_hover(self, point: QPoint) -> None:
        rect = self._window_at(point)
        self._hover_window = rect

    def _clamp_point(self, point: QPoint) -> QPoint:
        sel = self._sel
        if sel.isEmpty():
            return point
        return QPoint(
            min(max(point.x(), sel.left()), sel.right()),
            min(max(point.y(), sel.top()), sel.bottom()),
        )

    # ------------------------------------------------------------------- paint
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        widget = self.rect()

        if not self._bg.isNull():
            painter.drawPixmap(widget, self._bg)
        else:
            painter.fillRect(widget, QColor("#101826"))
        painter.fillRect(widget, DIM)

        if not self._sel.isEmpty():
            rel = self._sel.translated(self._virtual.x(), self._virtual.y())
            dpr = self._capture.dpr
            src = QRect(
                round(rel.x() * dpr),
                round(rel.y() * dpr),
                max(1, round(rel.width() * dpr)),
                max(1, round(rel.height() * dpr)),
            )
            if self._capture.canvas.rect().intersects(src):
                painter.drawImage(self._sel, self._capture.canvas, src)

        selecting = self._phase == "select" and self._press is None

        if selecting and not self._hover_window.isEmpty() and self._sel.isEmpty():
            painter.setBrush(QColor(79, 163, 255, 30))
            painter.setPen(QPen(BORDER_SOFT, 1.6, Qt.DashLine))
            painter.drawRect(self._hover_window)
            title = self._hover_title or "窗口"
            if len(title) > 34:
                title = title[:32] + "…"
            self._draw_pill(painter, title, self._hover_window.topLeft() + QPoint(0, -24))

        if selecting:
            self._draw_crosshair(painter)

        if not self._sel.isEmpty():
            self._draw_selection(painter)

        for ann in self._anns:
            draw_annotation(painter, ann)
        if self._drawing is not None:
            draw_annotation(painter, self._drawing)

        if self._phase == "annotate":
            self._draw_toolbar(painter)

        self._draw_hint(painter)
        if selecting and self._sel.isEmpty():
            self._draw_magnifier(painter)

    def _draw_crosshair(self, painter: QPainter) -> None:
        if self._cursor.x() < 0:
            return
        x, y = self._cursor.x(), self._cursor.y()

        # Faint full-screen guides help alignment without stealing attention.
        painter.setPen(QPen(QColor(0, 0, 0, 90), 1))
        painter.drawLine(x + 1, 0, x + 1, self.height())
        painter.drawLine(0, y + 1, self.width(), y + 1)
        painter.setPen(QPen(QColor(235, 245, 255, 105), 1, Qt.DashLine))
        painter.drawLine(x, 0, x, self.height())
        painter.drawLine(0, y, self.width(), y)

        # Continuous crosshair: 4 arms meeting in the middle, no centre gap.
        arm = 18
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(CROSS_HALO, 3.6, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(x - arm, y, x + arm, y)
        painter.drawLine(x, y - arm, x, y + arm)
        painter.setPen(QPen(CROSS_COLOR, 1.8, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(x - arm, y, x + arm, y)
        painter.drawLine(x, y - arm, x, y + arm)

    def _draw_selection(self, painter: QPainter) -> None:
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 200), 1))
        painter.drawRect(self._sel.adjusted(0, 0, -1, -1))
        painter.setPen(QPen(BORDER, 2))
        painter.drawRect(self._sel.adjusted(1, 1, -2, -2))

        # corner ticks
        painter.setPen(QPen(QColor("#FFFFFF"), 3))
        size = 12
        x1, y1 = self._sel.left(), self._sel.top()
        x2, y2 = self._sel.right(), self._sel.bottom()
        for (px, py, dx, dy) in (
            (x1, y1, 1, 1),
            (x2, y1, -1, 1),
            (x1, y2, 1, -1),
            (x2, y2, -1, -1),
        ):
            painter.drawLine(px, py, px + dx * size, py)
            painter.drawLine(px, py, px, py + dy * size)

        label = f"{self._sel.width()} × {self._sel.height()}"
        anchor = self._sel.topLeft() + QPoint(0, -26)
        if anchor.y() < 4:
            anchor = self._sel.topLeft() + QPoint(0, 6)
        self._draw_pill(painter, label, anchor)

    def _draw_pill(self, painter: QPainter, text: str, anchor: QPoint) -> None:
        font = QFont("Microsoft YaHei UI", 9)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 18
        height = 22
        box = QRect(anchor.x(), anchor.y(), width, height)
        box.moveLeft(min(max(box.x(), 4), self.width() - width - 4))
        box.moveTop(min(max(box.y(), 4), self.height() - height - 4))
        painter.setPen(Qt.NoPen)
        painter.setBrush(PILL_BG)
        painter.drawRoundedRect(QRectF(box), 6, 6)
        painter.setPen(TEXT)
        painter.drawText(box, Qt.AlignCenter, text)

    def _draw_hint(self, painter: QPainter) -> None:
        text = HINT_ANNOTATE if self._phase == "annotate" else HINT_SELECT
        font = QFont("Microsoft YaHei UI", 9)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 22
        height = 24
        box = QRect(self.width() // 2 - width // 2, 16, width, height)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(12, 22, 40, 170))
        painter.drawRoundedRect(QRectF(box), 8, 8)
        painter.setPen(MUTED)
        painter.drawText(box, Qt.AlignCenter, text)

    def _draw_magnifier(self, painter: QPainter) -> None:
        if self._cursor.x() < 0:
            return
        side = 132
        zoom = 6
        source = side // zoom
        centre = self._cursor
        x = centre.x() + 28
        y = centre.y() + 28
        if x + side > self.width() - 8:
            x = centre.x() - side - 28
        if y + side > self.height() - 8:
            y = centre.y() - side - 28
        x = max(8, x)
        y = max(8, y)
        box = QRect(x, y, side, side)

        globe = self._global(centre) - QPoint(source // 2, source // 2)
        patch = self._capture.native_region(QRect(globe, QSize(source, source)))
        painter.save()
        painter.setClipRect(box)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        if not patch.isNull():
            painter.drawImage(box, patch, patch.rect())
        else:
            painter.fillRect(box, QColor("#20304A"))
        painter.restore()

        # Soft shadow + hairline double border: reads as an inset panel on any
        # background without the heavy 3px frame.
        painter.setBrush(Qt.NoBrush)
        for offset, alpha in ((5, 26), (4, 40), (3, 58), (2, 82)):
            painter.setPen(QPen(QColor(0, 0, 0, alpha), 1))
            painter.drawRect(box.adjusted(-offset, -offset, offset, offset))
        painter.setPen(QPen(QColor(0, 0, 0, 230), 1))
        painter.drawRect(box.adjusted(-1, -1, 1, 1))
        painter.setPen(QPen(QColor(255, 255, 255), 1))
        painter.drawRect(box)

        # Marker is drawn in overlay coordinates, so it does not scale with the
        # zoom; keep it near half a magnified pixel.
        width = max(2.0, zoom * 0.5)
        cx, cy = box.center().x(), box.center().y()
        painter.setPen(QPen(MAG_HALO, width + 1.6, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(cx - 11, cy, cx + 11, cy)
        painter.drawLine(cx, cy - 11, cx, cy + 11)
        painter.setPen(QPen(MAG_CROSS, width, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(cx - 11, cy, cx + 11, cy)
        painter.drawLine(cx, cy - 11, cx, cy + 11)
        globe_cursor = self._global(centre)
        self._draw_pill(
            painter,
            f"{globe_cursor.x()}, {globe_cursor.y()}",
            QPoint(box.x(), box.bottom() + 4),
        )

    # ----------------------------------------------------------------- toolbar
    def _toolbar_rect(self) -> QRect:
        # Right-aligned under the selection, the way WeChat does it: after
        # dragging a box your attention sits on its bottom-right corner, so the
        # toolbar's *right* edge lines up with the selection's right edge
        # instead of being centred (centred made you hunt for it).
        width = PANEL_PAD * 2 + len(BUTTONS) * BUTTON_W + (len(BUTTONS) - 1) * BUTTON_GAP
        sel = self._sel if not self._sel.isEmpty() else self.rect()
        x = sel.right() + 1 - width  # right edges flush, not centred
        y = sel.bottom() + 12
        if y + PANEL_H > self.height() - 8:
            y = sel.top() - PANEL_H - 12
        x = min(max(x, 8), self.width() - width - 8)
        y = min(max(y, 8), self.height() - PANEL_H - 8)
        return QRect(x, y, width, PANEL_H)

    def _button_rects(self) -> list[tuple[QRect, str]]:
        panel = self._toolbar_rect()
        out: list[tuple[QRect, str]] = []
        for index, (action, _label) in enumerate(BUTTONS):
            bx = panel.x() + PANEL_PAD + index * (BUTTON_W + BUTTON_GAP)
            by = panel.y() + PANEL_PAD
            out.append((QRect(bx, by, BUTTON_W, BUTTON_H), action))
        return out

    def _draw_toolbar(self, painter: QPainter) -> None:
        panel = self._toolbar_rect()
        painter.setPen(QPen(QColor(120, 170, 235, 150), 1))
        painter.setBrush(PILL_BG)
        painter.drawRoundedRect(QRectF(panel), 10, 10)
        font = QFont("Microsoft YaHei UI", 9)
        painter.setFont(font)
        for box, action in self._button_rects():
            active = action == self._tool and action in ("rect", "arrow", "number")
            if active:
                painter.setPen(Qt.NoPen)
                painter.setBrush(ACTIVE_BG)
                painter.drawRoundedRect(QRectF(box), 6, 6)
            label = dict(BUTTONS)[action]
            painter.setPen(TEXT if action != "undo" else MUTED)
            painter.drawText(box, Qt.AlignCenter, label)

    def _toolbar_click(self, point: QPoint) -> bool:
        for box, action in self._button_rects():
            if not box.contains(point):
                continue
            if action == "undo":
                if self._anns:
                    self._anns.pop()
                    self._next_number = max(1, self._next_number - 1)
            elif action == "done":
                self._finish()
            else:
                self._tool = action
            self._idle.start()
            self.update()
            return True
        return False

    # ------------------------------------------------------------------ events
    def _enter_annotate(self) -> None:
        self._phase = "annotate"
        self._tool = "rect"
        self._next_number = 1
        self.setCursor(Qt.CrossCursor)
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._idle.start()
        pos = event.position().toPoint()
        if event.button() == Qt.RightButton:
            if self._phase == "annotate" and not self._anns:
                # Right click with nothing drawn: back to selection.
                self._phase = "select"
                self._sel = QRect()
                self.setCursor(Qt.BlankCursor)
                self.update()
                return
            self._finish()
            return
        if event.button() != Qt.LeftButton:
            return

        if self._phase == "annotate":
            if self._toolbar_rect().contains(pos):
                self._toolbar_click(pos)
                return
            if not self._sel.contains(pos):
                return
            if self._tool == "number":
                self._anns.append(
                    Annotation("number", pos, self._clamp_point(pos), self._next_number)
                )
                self._next_number += 1
                self.update()
                return
            self._drawing = Annotation(self._tool, pos, self._clamp_point(pos))
            self.update()
            return

        self._press = pos
        self._sel = QRect(pos, QSize(1, 1))
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()
        self._cursor = pos
        if self._drawing is not None:
            self._drawing.end = self._clamp_point(pos)
        elif self._press is not None:
            self._sel = geometry.normalize_rect(self._press, pos)
        elif self._phase == "select":
            self._update_hover(pos)
        if self._phase == "annotate":
            over_toolbar = self._toolbar_rect().contains(pos)
            self.setCursor(Qt.ArrowCursor if over_toolbar else Qt.CrossCursor)
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        pos = event.position().toPoint()
        if self._phase == "select" and self._press is not None:
            self._press = None
            if geometry.is_tiny(self._sel, 6):
                picked = self._window_at(pos)
                self._sel = picked if not picked.isEmpty() else QRect()
            if not self._sel.isEmpty():
                self._sel = geometry.clamp_rect(self._sel, self.rect())
            self.update()
            if self._sel.isEmpty():
                return
            if self._annotation_enabled:
                self._enter_annotate()
            else:
                self._finish()
            return

        if self._drawing is not None:
            ann = self._drawing
            self._drawing = None
            if ann.kind == "arrow":
                if (ann.start - ann.end).manhattanLength() >= 8:
                    self._anns.append(ann)
            elif not geometry.is_tiny(geometry.normalize_rect(ann.start, ann.end), 5):
                self._anns.append(ann)
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._phase == "annotate":
            self._finish()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key_Escape:
            self._cancel()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if not self._sel.isEmpty():
                self._finish()
            return
        if self._phase == "annotate":
            if key == Qt.Key_R:
                self._tool = "rect"
            elif key == Qt.Key_A:
                self._tool = "arrow"
            elif key == Qt.Key_N:
                self._tool = "number"
            elif key == Qt.Key_Backspace or (key == Qt.Key_Z and mods & Qt.ControlModifier):
                if self._anns:
                    self._anns.pop()
                    self._next_number = max(1, self._next_number - 1)
            self.update()
            return

        step = 10 if mods & Qt.ShiftModifier else 1
        delta = QPoint(0, 0)
        if key == Qt.Key_Left:
            delta = QPoint(-step, 0)
        elif key == Qt.Key_Right:
            delta = QPoint(step, 0)
        elif key == Qt.Key_Up:
            delta = QPoint(0, -step)
        elif key == Qt.Key_Down:
            delta = QPoint(0, step)
        if not delta.isNull():
            if self._sel.isEmpty():
                self._sel = QRect(self._cursor, QSize(1, 1))
            self._sel = geometry.nudge_rect(self._sel, delta.x(), delta.y(), self.rect())
            self.update()
            return
        if key == Qt.Key_A and mods & Qt.ControlModifier:
            self._sel = self.rect()
            self._update_hover(self._cursor)
            self.update()

    # ------------------------------------------------------------------ finish
    def _finish(self) -> None:
        if self._sel.isEmpty():
            self._cancel()
            return
        sel_global = self._sel.translated(self._virtual.topLeft())
        try:
            image = self._capture.crop(sel_global)
        except Exception:  # noqa: BLE001
            logger.exception("crop failed")
            image = QImage()
        if image.isNull():
            self._cancel()
            return
        if self._anns:
            image = render_annotations(
                image,
                self._anns,
                self._sel.topLeft(),
                self._capture.dpr_for(sel_global),
            )
        note = f"{self._sel.width()}×{self._sel.height()}"
        self._teardown()
        self.finished.emit(image, note)

    def _cancel(self) -> None:
        if self._closed:
            return
        self._teardown()
        self.cancelled.emit()

    def close_for_shutdown(self) -> None:
        if not self._closed:
            self._teardown()
