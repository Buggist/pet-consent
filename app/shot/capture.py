"""Grab the whole desktop once, then crop native-resolution regions from it.

The overlay needs a frozen image so the selection does not shift while the
user drags; the clipboard needs the region cropped at native pixel density.
Both come from one grab.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QGuiApplication, QImage, QPainter

logger = logging.getLogger(__name__)


@dataclass
class ScreenSlice:
    geometry: QRect  # logical coordinates
    dpr: float
    image: QImage  # native device pixels


@dataclass
class DesktopCapture:
    virtual_rect: QRect  # logical coordinates, may start at negative x/y
    canvas: QImage  # whole desktop at a uniform scale (preview / magnifier)
    slices: list[ScreenSlice] = field(default_factory=list)
    dpr: float = 1.0

    def dpr_for(self, rect: QRect) -> float:
        hits = [s.dpr for s in self.slices if s.geometry.intersects(rect)]
        return max(hits) if hits else self.dpr

    def crop(self, rect: QRect) -> QImage:
        """Crop in logical coordinates, keeping every screen's native pixels."""
        sel = rect.intersected(self.virtual_rect)
        if sel.isEmpty():
            return QImage()
        hits = [s for s in self.slices if s.geometry.intersects(sel)]
        if not hits:
            return QImage()
        dpr = max(s.dpr for s in hits)
        out = QImage(
            QSize(
                max(1, round(sel.width() * dpr)),
                max(1, round(sel.height() * dpr)),
            ),
            QImage.Format_RGB32,
        )
        out.fill(0)
        painter = QPainter(out)
        try:
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            for screen in hits:
                inter = screen.geometry.intersected(sel)
                if inter.isEmpty():
                    continue
                src = QRect(
                    round((inter.x() - screen.geometry.x()) * screen.dpr),
                    round((inter.y() - screen.geometry.y()) * screen.dpr),
                    max(1, round(inter.width() * screen.dpr)),
                    max(1, round(inter.height() * screen.dpr)),
                )
                dst = QRect(
                    round((inter.x() - sel.x()) * dpr),
                    round((inter.y() - sel.y()) * dpr),
                    max(1, round(inter.width() * dpr)),
                    max(1, round(inter.height() * dpr)),
                )
                painter.drawImage(dst, screen.image, src)
        finally:
            painter.end()
        return out

    def native_region(self, rect: QRect) -> QImage:
        """Upscaled slice of the canvas, used by the magnifier."""
        if self.canvas.isNull():
            return QImage()
        rel = rect.translated(-self.virtual_rect.x(), -self.virtual_rect.y())
        src = QRect(
            round(rel.x() * self.dpr),
            round(rel.y() * self.dpr),
            max(1, round(rel.width() * self.dpr)),
            max(1, round(rel.height() * self.dpr)),
        )
        if not self.canvas.rect().contains(src.topLeft()):
            return QImage()
        return self.canvas.copy(src)


def _screen_physical_rect(screen, dpr: float) -> QRect:
    geo = screen.geometry()
    return QRect(
        round(geo.x() * dpr),
        round(geo.y() * dpr),
        round(geo.width() * dpr),
        round(geo.height() * dpr),
    )


def grab_desktop() -> DesktopCapture:
    """Freeze the desktop into one image (plus per-screen native slices)."""
    screens = QGuiApplication.screens()
    if not screens:
        raise RuntimeError("no screen available")

    virtual = QRect()
    for screen in screens:
        virtual = virtual.united(screen.geometry())
    if virtual.isEmpty():
        raise RuntimeError("desktop geometry is empty")

    dpr = max(float(screen.devicePixelRatio() or 1.0) for screen in screens)
    canvas = QImage(
        QSize(max(1, round(virtual.width() * dpr)), max(1, round(virtual.height() * dpr))),
        QImage.Format_RGB32,
    )
    canvas.fill(0)

    painter = QPainter(canvas)
    slices: list[ScreenSlice] = []
    try:
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        for screen in screens:
            try:
                pixmap = screen.grabWindow(0)
            except Exception:  # noqa: BLE001 - driver quirks must not kill the app
                logger.exception("grabWindow failed for %s", screen.name())
                continue
            if pixmap.isNull():
                logger.warning("grabWindow returned null for %s", screen.name())
                continue
            image = pixmap.toImage().convertToFormat(QImage.Format_RGB32)
            sdpr = float(screen.devicePixelRatio() or 1.0)
            geo = screen.geometry()

            # Some Windows setups return the whole virtual desktop for every
            # screen; cut out the slice that actually belongs to this screen.
            expect_w = round(geo.width() * sdpr)
            expect_h = round(geo.height() * sdpr)
            if image.width() > expect_w * 1.05 or image.height() > expect_h * 1.05:
                offset = geo.topLeft() - virtual.topLeft()
                image = image.copy(
                    round(offset.x() * sdpr),
                    round(offset.y() * sdpr),
                    expect_w,
                    expect_h,
                )

            slices.append(ScreenSlice(geometry=QRect(geo), dpr=sdpr, image=image))
            target = QRect(
                round((geo.x() - virtual.x()) * dpr),
                round((geo.y() - virtual.y()) * dpr),
                round(geo.width() * dpr),
                round(geo.height() * dpr),
            )
            painter.drawImage(target, image)
    finally:
        painter.end()

    if not slices:
        raise RuntimeError("截图失败：无法读取屏幕内容")
    return DesktopCapture(virtual_rect=virtual, canvas=canvas, slices=slices, dpr=dpr)


def logical_rect_from_physical(rect_phys: QRect) -> QRect:
    """Convert a Win32 (physical pixel) rect into Qt logical coordinates."""
    screens = QGuiApplication.screens()
    if not screens:
        return QRect(rect_phys)
    centre = rect_phys.center()
    chosen = None
    for screen in screens:
        sdpr = float(screen.devicePixelRatio() or 1.0)
        phys = _screen_physical_rect(screen, sdpr)
        if phys.contains(centre):
            chosen = (screen, sdpr, phys)
            break
    if chosen is None:
        screen = screens[0]
        sdpr = float(screen.devicePixelRatio() or 1.0)
        chosen = (screen, sdpr, _screen_physical_rect(screen, sdpr))
    screen, sdpr, phys = chosen
    geo = screen.geometry()
    x = geo.x() + (rect_phys.x() - phys.x()) / sdpr
    y = geo.y() + (rect_phys.y() - phys.y()) / sdpr
    return QRect(round(x), round(y), round(rect_phys.width() / sdpr), round(rect_phys.height() / sdpr))
