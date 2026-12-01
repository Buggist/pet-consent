"""A left-button drag that did not *start* on the pet must never move it.

Regression 2026-11-28: the pet drifted to the top-right corner on its own. The
pet has ``setMouseTracking(True)``, so it receives mouse-move events whenever
the cursor passes over it — including while the human drags a *different*
window with the left button down. Combined with a stale press (the press was
seen but its release was lost, e.g. the window went click-through or hidden in
between) that turned into a real drag: the pet teleported under the cursor and
saved that spot as its home.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from app import win32
from app.animation import AnimationLibrary
from app.config import ROOT, Config
from app.pet_window import PetWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(["-platform", "offscreen"])
    yield app


@pytest.fixture()
def pet(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(win32, "click_is_injected", lambda: False)
    cfg = Config(tmp_path / "config.json")
    cfg.update(pet_x=None, pet_y=None)
    window = PetWindow(AnimationLibrary(ROOT / "assets" / "animations"), cfg)
    window.show()
    qapp.processEvents()
    yield window
    window.close()


def press(pet: PetWindow, pos: QPoint) -> None:
    QApplication.sendEvent(
        pet,
        QMouseEvent(
            QEvent.MouseButtonPress,
            QPointF(pos),
            QPointF(pet.mapToGlobal(pos)),
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        ),
    )


def move(pet: PetWindow, pos: QPoint, buttons=Qt.LeftButton) -> None:
    QApplication.sendEvent(
        pet,
        QMouseEvent(
            QEvent.MouseMove,
            QPointF(pos),
            QPointF(pet.mapToGlobal(pos)),
            Qt.NoButton,
            buttons,
            Qt.NoModifier,
        ),
    )


def release(pet: PetWindow, pos: QPoint) -> None:
    QApplication.sendEvent(
        pet,
        QMouseEvent(
            QEvent.MouseButtonRelease,
            QPointF(pos),
            QPointF(pet.mapToGlobal(pos)),
            Qt.LeftButton,
            Qt.NoButton,
            Qt.NoModifier,
        ),
    )


def test_a_drag_over_the_pet_without_a_press_does_not_move_it(pet, qapp):
    pet.move(200, 400)
    qapp.processEvents()
    before = pet.pos()

    # The human drags a window; the cursor happens to pass over the pet.
    move(pet, QPoint(40, 40))
    move(pet, QPoint(300, 40))
    release(pet, QPoint(300, 40))
    qapp.processEvents()

    assert pet.pos() == before
    # Nothing was persisted either: the config still has no home.
    assert (pet.cfg.get("pet_x"), pet.cfg.get("pet_y")) == (None, None)


def test_a_stale_press_cannot_start_a_drag(pet, qapp, monkeypatch):
    pet.move(200, 400)
    qapp.processEvents()
    before = pet.pos()

    press(pet, QPoint(20, 20))
    # The release never arrives (window hid / went click-through); time passes.
    pet._press_at -= PetWindow.DRAG_PRESS_WINDOW + 0.5

    move(pet, QPoint(200, 10))  # cursor far from the press point
    release(pet, QPoint(200, 10))
    qapp.processEvents()

    assert pet.pos() == before


def test_click_through_cancels_a_pending_press(pet, qapp):
    pet.move(200, 400)
    qapp.processEvents()
    before = pet.pos()

    press(pet, QPoint(20, 20))
    pet.set_occupied(True)  # agent takes over: window becomes click-through
    pet.set_occupied(False)
    qapp.processEvents()

    move(pet, QPoint(200, 10))  # the lost press must not resume the drag
    release(pet, QPoint(200, 10))
    qapp.processEvents()

    assert pet.pos() == before
    assert (pet.cfg.get("pet_x"), pet.cfg.get("pet_y")) == (before.x(), before.y())


def test_hiding_cancels_a_pending_press(pet, qapp):
    pet.move(200, 400)
    qapp.processEvents()
    before = pet.pos()

    press(pet, QPoint(20, 20))
    pet.hide()  # e.g. the screenshot tool hides our windows
    pet.show()
    qapp.processEvents()

    move(pet, QPoint(200, 10))
    release(pet, QPoint(200, 10))
    qapp.processEvents()

    assert pet.pos() == before


def test_a_real_drag_still_moves_the_pet(pet, qapp):
    pet.move(200, 400)
    qapp.processEvents()

    press(pet, QPoint(20, 20))
    move(pet, QPoint(80, 120))
    release(pet, QPoint(80, 120))
    qapp.processEvents()

    assert pet.pos() == QPoint(260, 500)
    assert (pet.cfg.get("pet_x"), pet.cfg.get("pet_y")) == (260, 500)
