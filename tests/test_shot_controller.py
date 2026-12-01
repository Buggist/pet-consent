"""ShotController: the pet must stay hidden for the whole selection."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.config import Config
from app.shot import controller as controller_module
from app.shot.capture import DesktopCapture, ScreenSlice
from app.shot.controller import ShotController


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(["-platform", "offscreen"])
    yield app


def make_capture(width: int = 400, height: int = 300) -> DesktopCapture:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor("#203040"))
    return DesktopCapture(
        virtual_rect=QRect(0, 0, width, height),
        canvas=image.copy(),
        slices=[ScreenSlice(QRect(0, 0, width, height), 1.0, image)],
        dpr=1.0,
    )


@pytest.fixture()
def controller(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(controller_module, "grab_desktop", lambda: make_capture())
    cfg = Config(tmp_path / "config.json")
    ctl = ShotController(cfg, lambda _text: None)
    yield ctl
    ctl.shutdown()
    # The offscreen platform's clipboard crashes the interpreter at exit
    # (0xC0000005) if it still owns the mime data set during the test.
    clipboard = QGuiApplication.clipboard()
    if clipboard is not None:
        clipboard.clear()
    qapp.processEvents()


def _drag(win, start: QPoint, end: QPoint) -> None:
    QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(win, end)
    QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, end)


def test_pet_stays_hidden_until_cancel(controller, qapp):
    pet = QWidget()
    pet.show()
    controller.own_windows = [pet]

    controller.capture_region()
    assert controller._overlay is not None
    assert not pet.isVisible(), "pet must not pop back over the overlay"
    assert controller._hidden == [pet]

    QTest.keyClick(controller._overlay, Qt.Key_Escape)
    qapp.processEvents()
    assert pet.isVisible()
    assert controller._hidden == []
    assert controller._overlay is None


def test_pet_returns_after_capture(controller, qapp):
    pet = QWidget()
    pet.show()
    controller.own_windows = [pet]

    controller.capture_region()
    overlay = controller._overlay
    assert overlay is not None
    _drag(overlay, QPoint(20, 20), QPoint(120, 120))
    QTest.keyClick(overlay, Qt.Key_Return)
    qapp.processEvents()

    assert pet.isVisible()
    assert controller._overlay is None


def test_fullscreen_restores_immediately(controller, qapp):
    pet = QWidget()
    pet.show()
    controller.own_windows = [pet]
    controller.capture_fullscreen()
    assert pet.isVisible()


def test_agent_capture_is_not_blocked_by_hidden_pet(controller, qapp, tmp_path):
    pet = QWidget()
    pet.show()
    controller.own_windows = [pet]
    result = controller.capture_for_api(out=str(tmp_path / "agent.png"))
    assert result["ok"] is True
    assert result["path"].endswith("agent.png")
    assert pet.isVisible()
