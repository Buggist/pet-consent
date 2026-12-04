"""End-to-end overlay behaviour with a synthetic desktop (offscreen)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.config import Config
from app.shot.annotate import Annotation
from app.shot.capture import DesktopCapture, ScreenSlice
from app.shot.geometry import normalize_rect
from app.shot.overlay import CaptureOverlay

WIDTH = 400
HEIGHT = 300


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(["-platform", "offscreen"])
    yield app


def make_capture(width: int = WIDTH, height: int = HEIGHT, dpr: float = 1.0) -> DesktopCapture:
    image = QImage(int(width * dpr), int(height * dpr), QImage.Format_RGB32)
    image.fill(QColor("#2B4B8A"))
    return DesktopCapture(
        virtual_rect=QRect(0, 0, width, height),
        canvas=image.copy(),
        slices=[ScreenSlice(QRect(0, 0, width, height), dpr, image)],
        dpr=dpr,
    )


@pytest.fixture()
def overlay(qapp, tmp_path):
    win = CaptureOverlay(make_capture(), Config(tmp_path / "config.json"))
    win.show()
    yield win
    win.close_for_shutdown()


def drag(win, start: QPoint, end: QPoint) -> None:
    QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(win, end)
    QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, end)


def test_drag_enters_annotation_phase(overlay):
    drag(overlay, QPoint(50, 40), QPoint(250, 190))
    assert overlay._phase == "annotate"
    assert overlay._sel == normalize_rect(QPoint(50, 40), QPoint(250, 190))


def test_system_cursor_is_replaced_by_the_drawn_reticle(overlay):
    # A 1px system crosshair disappears on light pixels; we draw our own.
    assert overlay.cursor().shape() == Qt.BlankCursor
    drag(overlay, QPoint(50, 40), QPoint(250, 190))
    assert overlay.cursor().shape() == Qt.CrossCursor


def test_enter_copies_selection(overlay):
    captured = []
    overlay.finished.connect(lambda image, note: captured.append((image, note)))
    drag(overlay, QPoint(50, 40), QPoint(250, 190))
    QTest.keyClick(overlay, Qt.Key_Return)
    assert len(captured) == 1
    image, note = captured[0]
    assert image.width() == 201 and image.height() == 151
    assert note == "201×151"


def test_escape_cancels(overlay):
    cancelled = []
    overlay.cancelled.connect(lambda: cancelled.append(True))
    drag(overlay, QPoint(10, 10), QPoint(200, 200))
    QTest.keyClick(overlay, Qt.Key_Escape)
    assert cancelled == [True]


def test_annotation_is_rendered_into_the_copied_image(overlay):
    captured = []
    overlay.finished.connect(lambda image, note: captured.append(image))
    drag(overlay, QPoint(20, 20), QPoint(220, 170))
    overlay._anns.append(Annotation("rect", QPoint(40, 40), QPoint(120, 100)))
    QTest.keyClick(overlay, Qt.Key_Return)
    image = captured[0]
    red = sum(
        1
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).red() > 180 and image.pixelColor(x, y).green() < 120
    )
    assert red > 50


def test_undo_removes_the_last_annotation(overlay):
    drag(overlay, QPoint(20, 20), QPoint(220, 170))
    overlay._anns.append(Annotation("rect", QPoint(40, 40), QPoint(120, 100)))
    overlay._anns.append(Annotation("arrow", QPoint(60, 60), QPoint(150, 120)))
    QTest.keyClick(overlay, Qt.Key_Z, Qt.ControlModifier)
    assert len(overlay._anns) == 1


def test_arrow_key_nudges_selection(overlay):
    overlay._sel = QRect(100, 100, 50, 50)
    QTest.keyClick(overlay, Qt.Key_Right)
    assert overlay._sel.x() == 101
    QTest.keyClick(overlay, Qt.Key_Down, Qt.ShiftModifier)
    assert overlay._sel.y() == 110


def test_annotation_phase_ignores_clicks_outside_selection(overlay):
    drag(overlay, QPoint(100, 100), QPoint(200, 200))
    before = len(overlay._anns)
    QTest.mouseClick(overlay, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
    assert len(overlay._anns) == before


def test_tiny_drag_falls_back_to_window_pick_without_crashing(overlay):
    QTest.mousePress(overlay, Qt.LeftButton, Qt.NoModifier, QPoint(30, 30))
    QTest.mouseRelease(overlay, Qt.LeftButton, Qt.NoModifier, QPoint(31, 31))
    # No real window under the point offscreen -> selection cleared, no crash.
    assert overlay._sel.isEmpty() or overlay._phase == "annotate"


def test_annotations_disabled_copies_immediately(qapp, tmp_path):
    cfg = Config(tmp_path / "config.json")
    cfg.update(shot_annotation=False)
    win = CaptureOverlay(make_capture(), cfg)
    win.show()
    captured = []
    win.finished.connect(lambda image, note: captured.append(image))
    try:
        drag(win, QPoint(40, 40), QPoint(140, 140))
        assert win._phase == "select"
        assert len(captured) == 1
    finally:
        win.close_for_shutdown()


# --------------------------------------------------------------------- toolbar
# The toolbar is right-aligned under the selection (WeChat-style): after you
# finish dragging, your attention is on the box's bottom-right corner, so the
# panel's right edge lines up with it instead of sitting dead centre.
@pytest.fixture()
def wide_overlay(qapp, tmp_path):
    """A screen wide enough for the 328px toolbar to be right-aligned."""
    win = CaptureOverlay(make_capture(1200, 800), Config(tmp_path / "config.json"))
    win.show()
    yield win
    win.close_for_shutdown()


def test_toolbar_hugs_the_bottom_right_of_the_selection(wide_overlay):
    drag(wide_overlay, QPoint(60, 40), QPoint(600, 300))
    panel = wide_overlay._toolbar_rect()
    assert panel.right() == wide_overlay._sel.right()
    assert panel.top() > wide_overlay._sel.bottom()


def test_toolbar_stays_right_aligned_when_it_flips_above(wide_overlay):
    drag(wide_overlay, QPoint(60, 600), QPoint(600, 796))
    panel = wide_overlay._toolbar_rect()
    assert panel.bottom() < wide_overlay._sel.top()
    assert panel.right() == wide_overlay._sel.right()


def test_toolbar_is_clamped_inside_the_screen(wide_overlay):
    drag(wide_overlay, QPoint(1150, 40), QPoint(1198, 300))
    panel = wide_overlay._toolbar_rect()
    assert panel.left() >= 8
    assert panel.right() <= 1200 - 8
