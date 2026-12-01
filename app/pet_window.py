"""Transparent, always-on-top desktop pet window."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from . import win32
from .animation import AnimationLibrary, AnimationPlayer
from .config import Config

logger = logging.getLogger(__name__)


class PetWindow(QWidget):
    clicked = Signal()
    moved = Signal()
    drag_finished = Signal(QPoint)
    menu_requested = Signal(QPoint)

    # How long a fresh press may still turn into a drag. Past this the release
    # was lost somewhere and the move events no longer belong to a real drag.
    DRAG_PRESS_WINDOW = 1.2

    def __init__(self, library: AnimationLibrary, config: Config):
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
        self.setMouseTracking(True)
        self.setWindowTitle("DSH 桌宠")

        self.player = AnimationPlayer(library, self)
        self.player.frame_changed.connect(self._on_frame)

        idle = library.info("idle")
        self._src_w = int(idle["width"])
        self._src_h = int(idle["height"])
        self._base_width = int(config["pet_width"])
        self._scale = 1.0
        self._pixmap: QPixmap | None = None
        self._drag_origin: QPoint | None = None
        self._window_origin: QPoint | None = None
        self._dragging = False
        self._press_at = 0.0
        self._click_through = False
        self._occupied = False
        # The spot the human put the pet on. This is the single source of
        # truth for "where the pet belongs", so an occupied round trip cannot
        # slowly walk it across the screen.
        self._home = QPoint()
        self._restore_scale = 1.0

        self._apply_size()
        self.move_to_default()

    # ------------------------------------------------------------------ frame
    def _on_frame(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self._pixmap is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(self.rect(), self._pixmap)

    # ------------------------------------------------------------------- size
    def _apply_size(self) -> None:
        width = max(32, int(round(self._base_width * self._scale)))
        height = max(32, int(round(width * self._src_h / self._src_w)))
        self.setFixedSize(width, height)

    def set_scale(self, scale: float) -> None:
        self._scale = max(0.2, min(2.0, float(scale)))
        self._apply_size()
        self.update()

    def set_occupied(self, occupied: bool) -> None:
        if occupied == self._occupied:
            return
        self._occupied = occupied
        if occupied:
            # Remember the human's spot *before* shrinking, and persist it:
            # if the pet is killed while the agent holds the desktop, the next
            # start has to come back here, not to the temporary corner.
            if not self._dragging:
                self._remember_home(self.pos(), persist=True, source="agent-took-over")
            self._restore_scale = self._scale
            self.set_scale(self.cfg["occupied_scale"])
            screen = self.screen() or QGuiApplication.primaryScreen()
            geo = screen.availableGeometry()
            self.move(
                geo.x() + geo.width() - self.width() - 18,
                geo.y() + geo.height() - self.height() - 10,
            )
            self.set_click_through(True)
        else:
            self.set_click_through(False)
            self.set_scale(self._restore_scale or 1.0)
            # Put it back on the remembered spot and re-assert after the
            # platform has finished relaying the resize out: a window that
            # grows near the bottom edge can otherwise be nudged upwards by
            # the window manager after our move() has already been applied.
            self.move(self._home)
            self._reassert_home()
        self.show()
        self.raise_()

    def _reassert_home(self) -> None:
        target = QPoint(self._home)
        QTimer.singleShot(0, lambda: self._settle_at(target))
        QTimer.singleShot(120, lambda: self._settle_at(target))

    def _settle_at(self, target: QPoint) -> None:
        if self._occupied or self._dragging or self._home != target:
            return
        if self.pos() != target:
            logger.info("pet was nudged to %s, restoring %s", self.pos(), target)
            self.move(target)

    def set_click_through(self, enabled: bool) -> None:
        # Toggling this while a press is in flight means the release will never
        # arrive here; drop the drag state so it cannot be resumed later.
        if enabled:
            self._cancel_drag()
        self._click_through = bool(enabled)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, enabled)
        try:
            win32.set_click_through(int(self.winId()), enabled)
        except Exception:
            logger.exception("click-through toggle failed")

    # -------------------------------------------------------------- position
    def _clamp_to_screens(self, pos: QPoint) -> QPoint:
        """Keep the pet fully inside one screen, preferring the nearest one."""
        best: tuple[int, QPoint] | None = None
        for screen in QGuiApplication.screens():
            geo = screen.availableGeometry()
            x = max(geo.x(), min(pos.x(), geo.x() + geo.width() - self.width()))
            y = max(geo.y(), min(pos.y(), geo.y() + geo.height() - self.height()))
            if x == pos.x() and y == pos.y():
                return QPoint(pos)
            distance = abs(x - pos.x()) + abs(y - pos.y())
            if best is None or distance < best[0]:
                best = (distance, QPoint(x, y))
        return best[1] if best is not None else QPoint(pos)

    def _remember_home(
        self, pos: QPoint, persist: bool = False, source: str = ""
    ) -> None:
        self._home = self._clamp_to_screens(pos)
        if persist:
            self.cfg.update(pet_x=self._home.x(), pet_y=self._home.y())
            logger.info("pet home set to %s (%s)", self._home, source or "?")

    def move_to_default(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = geo.x() + geo.width() - self.width() - 26
        y = geo.y() + geo.height() - self.height() - 10
        saved_x, saved_y = self.cfg.get("pet_x"), self.cfg.get("pet_y")
        if isinstance(saved_x, int) and isinstance(saved_y, int):
            x, y = saved_x, saved_y
        self._remember_home(QPoint(x, y))
        self.move(self._home)

    def save_position(self) -> None:
        """Remember where the human dropped the pet.

        Never while an agent holds the desktop or while the window is
        click-through: those positions are temporary and must not become the
        place the pet returns to.
        """
        if self._occupied or self._click_through:
            return
        self._remember_home(self.pos(), persist=True, source="human-drag")

    def screen_rect(self) -> QRect:
        screen = self.screen() or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

    # ---------------------------------------------------------------- events
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self._apply_win32_flags)

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self.moved.emit()

    def hideEvent(self, event) -> None:  # noqa: N802
        # A hidden window never sees the matching release.
        self._cancel_drag()
        super().hideEvent(event)

    def _apply_win32_flags(self) -> None:
        try:
            hwnd = int(self.winId())
            win32.set_no_activate(hwnd)
            if self.cfg.get("always_on_top", True):
                win32.set_topmost(hwnd)
            if self.cfg.get("exclude_from_capture", True):
                win32.set_exclude_from_capture(hwnd, True)
            self.setWindowOpacity(float(self.cfg.get("opacity", 0.98)))
        except Exception:
            logger.exception("apply win32 flags failed")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            # An agent's automation clicking over the pet must not drag it —
            # that is how the pet used to end up walking around the screen
            # between consent rounds.
            if self._occupied or self._click_through or win32.click_is_injected():
                event.accept()
                return
            self._drag_origin = event.globalPosition().toPoint()
            self._window_origin = self.pos()
            self._dragging = False
            self._press_at = time.monotonic()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not event.buttons() & Qt.LeftButton:
            # setMouseTracking() delivers moves while the human is dragging
            # something *else* across the pet. That must never move it.
            if self._drag_origin is not None:
                self._cancel_drag()
            super().mouseMoveEvent(event)
            return
        if self._drag_origin is None or self._window_origin is None:
            super().mouseMoveEvent(event)
            return
        if not self._dragging and time.monotonic() - self._press_at > self.DRAG_PRESS_WINDOW:
            # The press this move belongs to is long over (its release was lost
            # while the window was hidden or click-through). Following the
            # cursor now would teleport the pet under the mouse.
            logger.info("dropped a stale drag session")
            self._cancel_drag()
            event.accept()
            return
        delta = event.globalPosition().toPoint() - self._drag_origin
        if abs(delta.x()) + abs(delta.y()) > 4:
            self._dragging = True
            self.move(self._window_origin + delta)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._drag_origin is not None:
            if self._dragging and not self._click_through and not self._occupied:
                self.save_position()
                self.drag_finished.emit(self.pos())
            elif not self._dragging:
                self.clicked.emit()
            self._cancel_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _cancel_drag(self) -> None:
        self._drag_origin = None
        self._window_origin = None
        self._dragging = False

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self.menu_requested.emit(event.globalPos())
        event.accept()
