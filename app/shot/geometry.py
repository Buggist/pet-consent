"""Pure geometry helpers for the screenshot overlay.

Everything here works in logical (device independent) Qt coordinates so the
selection maths stays testable without a screen.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect


def normalize_rect(a: QPoint, b: QPoint) -> QRect:
    """Rect spanned by two corner points, always with a positive size."""
    left = min(a.x(), b.x())
    top = min(a.y(), b.y())
    right = max(a.x(), b.x())
    bottom = max(a.y(), b.y())
    return QRect(left, top, max(1, right - left + 1), max(1, bottom - top + 1))


def clamp_rect(rect: QRect, bounds: QRect) -> QRect:
    """Intersect ``rect`` with ``bounds``; never return an empty rect."""
    out = rect.intersected(bounds)
    if not out.isEmpty():
        return out
    x = min(max(rect.x(), bounds.x()), bounds.x() + bounds.width() - 1)
    y = min(max(rect.y(), bounds.y()), bounds.y() + bounds.height() - 1)
    return QRect(x, y, 1, 1)


def nudge_rect(rect: QRect, dx: int, dy: int, bounds: QRect) -> QRect:
    """Move ``rect`` by (dx, dy) without letting it leave ``bounds``."""
    if rect.isEmpty():
        return rect
    max_x = bounds.x() + max(0, bounds.width() - rect.width())
    max_y = bounds.y() + max(0, bounds.height() - rect.height())
    x = min(max(rect.x() + dx, bounds.x()), max_x)
    y = min(max(rect.y() + dy, bounds.y()), max_y)
    return QRect(x, y, rect.width(), rect.height())


def is_tiny(rect: QRect, threshold: int = 6) -> bool:
    """True for clicks / accidental drags that should fall back to window pick."""
    return rect.width() < threshold or rect.height() < threshold


def local_rect(rect: QRect, origin: QPoint) -> QRect:
    """Translate ``rect`` into coordinates relative to ``origin``."""
    return rect.translated(-origin.x(), -origin.y())
