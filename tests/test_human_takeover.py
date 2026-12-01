"""Human input during a grant: warn first, revoke only if they keep going.

A single stray click must never end the agent's grant (that was the old
``pause`` behaviour's real cost: the agent stopped for one accidental click and
then the state machine auto-resumed it later, which is worse than no reaction).
"""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QRect

from app.config import DEFAULTS
from app.main import PetApp

GRANT_AT = 100.0


class FakeMonitor:
    def __init__(self, last_input_at: float) -> None:
        self.last_input_at = last_input_at

    def last_real_input_at(self) -> float:
        return self.last_input_at


class FakeBadge:
    def __init__(self) -> None:
        self.warnings: list[tuple] = []
        self.granted: list[dict] = []

    def follow(self, _rect) -> None:
        pass

    def show_warning(self, *args) -> None:
        self.warnings.append(args)

    def show_granted(self, data: dict) -> None:
        self.granted.append(data)


class FakePet:
    def frameGeometry(self) -> QRect:  # noqa: N802
        return QRect(500, 600, 240, 258)


class FakeMachine:
    def __init__(self) -> None:
        self.pauses: list[tuple[str, str]] = []
        self.revokes: list[tuple[str, str]] = []

    def pause(self, rid: str, reason: str = "") -> bool:
        self.pauses.append((rid, reason))
        return True

    def revoke(self, rid: str, reason: str = "") -> bool:
        self.revokes.append((rid, reason))
        return True


def make_app(**cfg):
    config = {"user_input_action": "warn_revoke", "user_input_warn_seconds": 2.0}
    config.update(cfg)
    app = SimpleNamespace(
        cfg=config,
        monitor=FakeMonitor(0.0),
        badge=FakeBadge(),
        pet=FakePet(),
        machine=FakeMachine(),
        _human_takeover_at=None,
    )
    return app


def request():
    return SimpleNamespace(
        id="req_1", granted_mono=GRANT_AT, start_after_mono=GRANT_AT
    )


def drive(app, now: float, last_input_at: float) -> None:
    app.monitor.last_input_at = last_input_at
    PetApp._watch_human_input(app, request(), now, {"id": "req_1"})


def test_input_from_before_the_grant_is_ignored():
    app = make_app()
    drive(app, now=101.0, last_input_at=99.0)
    assert app.badge.warnings == []
    assert app.machine.revokes == []
    assert app._human_takeover_at is None


def test_sustained_input_warns_once_and_then_revokes():
    app = make_app()
    drive(app, now=110.0, last_input_at=110.0)
    assert len(app.badge.warnings) == 1
    assert "继续操作" in app.badge.warnings[0][1]
    assert app.machine.revokes == []

    drive(app, now=111.0, last_input_at=111.0)
    assert len(app.badge.warnings) == 1  # no second popup
    assert app.machine.revokes == []  # still inside the warning window

    drive(app, now=112.5, last_input_at=112.5)
    assert app.machine.revokes == [("req_1", "user_input")]


def test_a_single_stray_click_does_not_end_the_grant():
    app = make_app()
    drive(app, now=110.0, last_input_at=110.0)
    assert len(app.badge.warnings) == 1
    # The human stopped: the cursor/keyboard goes quiet again.
    drive(app, now=110.6, last_input_at=110.0)
    assert app.machine.revokes == []
    assert app._human_takeover_at is None
    assert len(app.badge.granted) == 1  # badge back to "AI 占用中"


def test_pause_policy_keeps_the_old_behaviour():
    app = make_app(user_input_action="pause")
    drive(app, now=110.0, last_input_at=110.0)
    assert app.machine.pauses == [("req_1", "user_input")]
    assert app.badge.warnings == []


def test_ignore_policy_does_nothing():
    app = make_app(user_input_action="ignore")
    drive(app, now=110.0, last_input_at=110.0)
    drive(app, now=120.0, last_input_at=120.0)
    assert app.badge.warnings == []
    assert app.machine.pauses == []
    assert app.machine.revokes == []


def test_default_warning_window_is_five_seconds():
    """The human gets 5s of continued input before the computer is taken back."""
    assert DEFAULTS["user_input_warn_seconds"] == 5.0

    app = make_app(user_input_warn_seconds=DEFAULTS["user_input_warn_seconds"])
    drive(app, now=110.0, last_input_at=110.0)
    assert len(app.badge.warnings) == 1
    drive(app, now=114.5, last_input_at=114.5)  # still inside the window
    assert app.machine.revokes == []
    drive(app, now=115.5, last_input_at=115.5)
    assert app.machine.revokes == [("req_1", "user_input")]
