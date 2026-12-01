"""The pet must come back to exactly the spot the human left it on.

Regression the human reported on 2026-11-28: after many "agent borrows the
desktop, gives it back" rounds the pet crept upwards. The rest position was
only kept in a transient field and was never persisted, so an occupied round
trip (or anything that nudged the shrunk window) could permanently shift it.

The offscreen test screen is 800x800, so every coordinate below stays inside
560x546 (800x800 minus the 240x254 pet).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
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
def pet(qapp, tmp_path):
    cfg = Config(tmp_path / "config.json")
    cfg.update(pet_x=None, pet_y=None)
    library = AnimationLibrary(ROOT / "assets" / "animations")
    window = PetWindow(library, cfg)
    window.show()
    qapp.processEvents()
    yield window
    window.close()


def test_occupied_round_trip_returns_to_the_same_spot(pet, qapp):
    home = QPoint(300, 300)
    pet.move(home)
    qapp.processEvents()

    pet.set_occupied(True)
    pet.set_occupied(False)
    qapp.processEvents()

    assert pet.pos() == home
    assert pet.size().width() == 240  # scale restored too


def test_the_rest_spot_is_persisted_when_the_agent_takes_over(pet):
    home = QPoint(420, 260)
    pet.move(home)
    pet.set_occupied(True)

    # Persisted *before* shrinking, so being killed during the round still
    # comes back to the human's spot instead of the temporary corner.
    assert (pet.cfg.get("pet_x"), pet.cfg.get("pet_y")) == (home.x(), home.y())


def test_repeated_rounds_do_not_drift(pet, qapp):
    home = QPoint(150, 400)
    pet.move(home)
    qapp.processEvents()
    for _ in range(6):
        pet.set_occupied(True)
        pet.set_occupied(False)
        qapp.processEvents()
        assert pet.pos() == home


def test_an_occupied_position_is_never_saved_as_home(pet, qapp):
    home = QPoint(500, 400)
    pet.move(home)
    qapp.processEvents()
    pet.set_occupied(True)
    pet.save_position()  # e.g. a stray drag event while the agent is driving
    assert (pet.cfg.get("pet_x"), pet.cfg.get("pet_y")) == (home.x(), home.y())


def test_a_drag_updates_home(pet, qapp):
    pet.move(200, 400)
    qapp.processEvents()
    QTest.mousePress(pet, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
    QTest.mouseMove(pet, QPoint(80, 140))
    QTest.mouseRelease(pet, Qt.LeftButton, Qt.NoModifier, QPoint(80, 140))
    qapp.processEvents()

    saved = (pet.cfg.get("pet_x"), pet.cfg.get("pet_y"))
    assert saved == (pet.x(), pet.y())


def test_an_injected_click_does_not_drag_the_pet(pet, qapp, monkeypatch):
    pet.move(200, 400)
    qapp.processEvents()
    before = pet.pos()
    saved_before = (pet.cfg.get("pet_x"), pet.cfg.get("pet_y"))

    monkeypatch.setattr(win32, "click_is_injected", lambda: True)
    QTest.mousePress(pet, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
    QTest.mouseMove(pet, QPoint(80, 200))
    QTest.mouseRelease(pet, Qt.LeftButton, Qt.NoModifier, QPoint(80, 200))
    qapp.processEvents()

    assert pet.pos() == before
    assert (pet.cfg.get("pet_x"), pet.cfg.get("pet_y")) == saved_before


def test_home_is_clamped_into_the_screen(pet, qapp):
    pet.move(900, 900)  # off the offscreen screen entirely
    qapp.processEvents()
    pet.set_occupied(True)
    pet.set_occupied(False)
    qapp.processEvents()

    assert pet.x() <= 800 - pet.width()
    assert pet.y() <= 800 - pet.height()
