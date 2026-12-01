"""The unified notice call must render (and chime) the same way for everyone.

Every "tell the human" path goes through ``PetApp._handle_notice``: finishing a
round, asking a question, asking the human to do something. These tests pin the
kind -> sound / card mapping so a new caller cannot silently lose the chime.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QRect

from app.main import PetApp


class FakeSound:
    def __init__(self) -> None:
        self.played: list[str] = []

    def play(self, name: str) -> None:
        self.played.append(name)


class FakeToast:
    def __init__(self) -> None:
        self.shown: list[tuple[str, float]] = []

    def show_toast(self, text, seconds=4.0, anchor=None) -> None:
        self.shown.append((text, seconds))


class FakeTimer:
    def __init__(self) -> None:
        self.started: list[int] = []

    def start(self, ms: int) -> None:
        self.started.append(ms)


class FakeBadge:
    def __init__(self) -> None:
        self.mode = ""
        self.notices: list[tuple[str, str]] = []
        self.done: list[tuple[str, object]] = []

    def show_notice(self, kind: str, text: str) -> None:
        self.mode = "notice_view" if kind == "question" else "notice_dismiss"
        self.notices.append((kind, text))

    def show_done(self, text: str = "", at=None) -> None:
        self.mode = "done"
        self.done.append((text, at))

    def follow(self, _rect) -> None:
        pass

    def hide_badge(self) -> None:
        self.mode = ""


class FakePlayer:
    def __init__(self) -> None:
        self.played: list[str] = []

    def play(self, key: str, loop: bool = False) -> None:
        self.played.append(key)


class FakeBubble:
    def hide_bubble(self) -> None:
        pass


class FakePet:
    def __init__(self) -> None:
        self.player = FakePlayer()

    def frameGeometry(self) -> QRect:  # noqa: N802
        return QRect(500, 600, 240, 258)

    def set_occupied(self, _busy: bool) -> None:
        pass


def make_app():
    app = SimpleNamespace(
        sound=FakeSound(),
        toast=FakeToast(),
        badge=FakeBadge(),
        pet=FakePet(),
        bubble=FakeBubble(),
        machine=SimpleNamespace(active=lambda: None),
        _show_pet=lambda: None,
        _apply_base_animation=lambda: None,
        _notice_hide_timer=FakeTimer(),
        cfg={},
        NOTICE_SOUND=PetApp.NOTICE_SOUND,
    )
    # _show_done_card is a thin "reset the scene + badge.show_done" helper.
    app._show_done_card = lambda text, at: app.badge.show_done(text, at)
    return app


def notice(app, **event):
    base = {"text": "内容", "kind": "action", "sound": True, "duration": None}
    base.update(event)
    PetApp._handle_notice(app, base)


def test_done_notice_shows_the_done_card_with_a_chime():
    app = make_app()
    notice(app, kind="done", text="本轮完成")
    assert app.badge.done == [("本轮完成", None)]
    assert app.sound.played == ["done"]


def test_question_notice_uses_the_answering_card_and_the_request_chime():
    app = make_app()
    notice(app, kind="question", text="选哪个？")
    assert app.badge.notices == [("question", "选哪个？")]
    assert app.sound.played == ["request"]
    # One message, one surface: the card is the only place the text appears.
    # (It used to also show a toast with the same sentence — two bubbles saying
    # the same thing, user feedback 2026-12-02.)
    assert app.toast.shown == []


def test_action_notice_uses_a_dismissable_card_and_its_own_chime():
    app = make_app()
    notice(app, kind="action", text="把窗口拖到左边")
    assert app.badge.notices == [("action", "把窗口拖到左边")]
    assert app.sound.played == ["notice"]


def test_info_notice_is_only_a_toast():
    app = make_app()
    notice(app, kind="info", text="正在整理 3/12", duration=3)
    assert app.badge.notices == []
    assert app.badge.done == []
    assert app.toast.shown == [("正在整理 3/12", 3.0)]
    assert app.sound.played == ["notice"]


def test_long_done_text_stays_on_the_card_only():
    """The card elides at rest but reveals everything on hover (no duplicate)."""
    app = make_app()
    text = "整理好了 12 个文件，都放进了归档文件夹"
    notice(app, kind="done", text=text)
    assert app.badge.done == [(text, None)]
    assert app.toast.shown == []


def test_action_notice_does_not_also_toast():
    app = make_app()
    notice(app, kind="action", text="把窗口拖到左边，然后点一下确认按钮")
    assert app.badge.notices == [("action", "把窗口拖到左边，然后点一下确认按钮")]
    assert app.toast.shown == []


def test_sound_can_be_switched_off_per_call():
    app = make_app()
    notice(app, kind="action", text="安静一下", sound=False)
    assert app.sound.played == []


def test_a_duration_makes_every_card_auto_hide():
    app = make_app()
    notice(app, kind="done", text="本轮完成", duration=5)
    assert app._notice_hide_timer.started == [5000]

    app = make_app()
    notice(app, kind="action", text="把窗口拖到左边", duration=4)
    assert app._notice_hide_timer.started == [4000]


def test_every_kind_has_a_sound_mapped():
    assert set(PetApp.NOTICE_SOUND) == {"done", "question", "action", "info"}
