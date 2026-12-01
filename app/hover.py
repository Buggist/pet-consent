"""Cursor polling for the floating windows.

Qt's enter/leave events are not trustworthy for these windows: an always-on-top
tool window shown right under the cursor can get ``Enter`` and never ``Leave``,
and a click-through window (the toast) gets neither. Polling the real cursor
against the window rectangle is the one thing that always works — it is the same
lesson ``bubble.py`` learned (a lost ``Leave`` used to freeze its countdown).

A poll every 80ms costs nothing: one geometry test and one ``QCursor.pos()``.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)

HOVER_POLL_MS = 80


def cursor_pos():
    """Cursor position in global coordinates (patchable in tests)."""
    return QCursor.pos()


class HoverWatch(QObject):
    """Emits ``changed(bool)`` whenever the cursor enters or leaves ``widget``."""

    changed = Signal(bool)

    def __init__(self, widget: QWidget, interval: int = HOVER_POLL_MS, parent: QObject | None = None) -> None:
        super().__init__(parent if parent is not None else widget)
        self._widget = widget
        self._hovered = False
        self._timer = QTimer(self)
        self._timer.setInterval(interval)
        self._timer.timeout.connect(self.poll)

    @property
    def hovered(self) -> bool:
        return self._hovered

    def start(self) -> None:
        self.poll()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._set(False)

    def poll(self) -> None:
        self._set(self._hit())

    def _hit(self) -> bool:
        try:
            if not self._widget.isVisible():
                return False
            return self._widget.geometry().contains(cursor_pos())
        except Exception:  # pragma: no cover - defensive
            logger.debug("hover poll failed", exc_info=True)
            return False

    def _set(self, hovered: bool) -> None:
        if hovered == self._hovered:
            return
        self._hovered = hovered
        self.changed.emit(hovered)
