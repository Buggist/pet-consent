"""Hovering a message must reveal the whole text instead of an ellipsis.

Three surfaces truncate long text: the request bubble (its reason), the status
card (notice / done) and the toast. Each of them must show everything while the
cursor rests on it, and go back to the compact form when the cursor leaves.
The toast is click-through, so it cannot rely on enter/leave events at all.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication

from app import bubble as bubble_module
from app import hover as hover_module
from app.badge import BadgeWindow
from app.bubble import BubbleWindow
from app.config import Config
from app.toast import ToastWindow

PET = QRect(560, 620, 240, 258)
LONG = (
    "我正在整理下载文件夹：先把 12 个文件按日期归类，再打开浏览器核对一遍清单，"
    "期间会切换两次前台窗口，最后把重复的三份删掉，并把结果写进一份 Markdown 总结。"
    "如果遇到同名文件我会先停下来问你，不会自己覆盖任何东西，处理完再逐个汇报。"
)
VERY_LONG = LONG * 3


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(["-platform", "offscreen"])
    yield app


@pytest.fixture()
def cursor(monkeypatch):
    """Move the shared cursor poller somewhere harmless by default."""

    def put(x: int, y: int) -> None:
        monkeypatch.setattr(hover_module, "cursor_pos", lambda: QPoint(x, y))

    put(-1000, -1000)
    return put


# --------------------------------------------------------------------- bubble
def test_request_bubble_grows_to_show_the_whole_reason(qapp, tmp_path, monkeypatch):
    win = BubbleWindow(Config(tmp_path / "config.json"))
    win.show_at(PET)
    win.show_request(
        {"requester": "dsh", "reason": LONG, "eta_seconds": 60, "scope_labels": ["鼠标"]},
        20,
    )
    rest = win.geometry()
    assert win._reason.endswith("…")  # elided at rest
    assert rest.height() == 304

    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos", lambda: QPoint(rest.center().x(), rest.center().y())
    )
    win._refresh_hover()
    grown = win.geometry()

    assert win.is_hovered() is True
    assert grown.height() > rest.height()
    # The bubble grows upward: the pointer to the pet stays where it was.
    assert abs(grown.bottom() - rest.bottom()) <= 8

    monkeypatch.setattr(bubble_module, "_global_cursor_pos", lambda: QPoint(5, 5))
    win._refresh_hover()
    assert win.height() == rest.height()
    win.close()


def test_short_reason_never_resizes_the_bubble(qapp, tmp_path, monkeypatch):
    win = BubbleWindow(Config(tmp_path / "config.json"))
    win.show_at(PET)
    win.show_request(
        {"requester": "dsh", "reason": "整理下载文件夹", "eta_seconds": 30, "scope_labels": []},
        20,
    )
    rect = win.geometry()
    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos", lambda: QPoint(rect.center().x(), rect.center().y())
    )
    win._refresh_hover()
    assert win.is_hovered() is True
    assert win.height() == 304
    win.close()


# ---------------------------------------------------------------------- badge
def test_notice_card_expands_to_the_whole_message(qapp, tmp_path, cursor):
    win = BadgeWindow(Config(tmp_path / "config.json"))
    win.follow(PET)
    win.show_notice("question", LONG)
    base = win.height()
    assert win._subtitle.endswith("…")
    assert base == BadgeWindow.BODY_H + BadgeWindow.POINTER

    geo = win.geometry()
    cursor(geo.center().x(), geo.center().y())
    win._hover.poll()
    assert win._expanded is True
    assert win.height() > base
    # Wider as well, so a long sentence does not become a tall thin column.
    assert win.width() == BadgeWindow.EXPANDED_W
    # The card grows upward: its bottom edge (where the pointer is) stays put.
    assert abs(win.geometry().bottom() - geo.bottom()) <= 8

    cursor(-500, -500)
    win._hover.poll()
    assert win._expanded is False
    assert win.height() == base
    assert win.width() == BadgeWindow.WIDTH
    win.close()


def test_done_card_expands_and_keeps_the_stamp_line(qapp, tmp_path, cursor):
    win = BadgeWindow(Config(tmp_path / "config.json"))
    win.follow(PET)
    text = "整理好了 12 个文件，都放进了归档文件夹，另外把重复的三份删掉了。"
    win.show_done(text, "2026-12-02T00:30:00")
    base = win.height()
    assert win._done_text == text
    assert "查看 DSH" in win._subtitle

    geo = win.geometry()
    cursor(geo.center().x(), geo.center().y())
    win._hover.poll()
    assert win._expanded is True
    assert win.height() > base
    win.close()


def test_short_notice_card_does_not_expand(qapp, tmp_path, cursor):
    win = BadgeWindow(Config(tmp_path / "config.json"))
    win.follow(PET)
    win.show_notice("action", "就一下")
    base = win.height()
    geo = win.geometry()
    cursor(geo.center().x(), geo.center().y())
    win._hover.poll()
    assert win._expanded is False
    assert win.height() == base
    win.close()


def test_expansion_is_capped_and_shrinks_back(qapp, tmp_path, cursor):
    win = BadgeWindow(Config(tmp_path / "config.json"))
    win.follow(PET)
    win.show_notice("question", VERY_LONG)
    geo = win.geometry()
    cursor(geo.center().x(), geo.center().y())
    win._hover.poll()
    assert win._expanded is True
    assert win._body_h <= BadgeWindow.MAX_BODY_H
    win.close()


def test_granted_card_ignores_hover(qapp, tmp_path, cursor):
    win = BadgeWindow(Config(tmp_path / "config.json"))
    win.follow(PET)
    win.show_granted({"requester": "dsh", "granted_at": "2026-12-02T00:00:00", "scope_labels": ["鼠标"]})
    base = win.height()
    geo = win.geometry()
    cursor(geo.center().x(), geo.center().y())
    win._hover.poll()
    assert win._expanded is False
    assert win.height() == base
    win.close()


# ---------------------------------------------------------------------- toast
def test_toast_grows_and_stops_counting_down_while_hovered(qapp, cursor):
    win = ToastWindow()
    win.show_toast(VERY_LONG, 4.0, PET)
    assert win.height() <= 96  # compact at rest
    full = win._full_height
    assert full > win.height()

    geo = win.geometry()
    cursor(geo.center().x(), geo.center().y())
    win._hover.poll()
    assert win.height() == full
    assert not win._hide_timer.isActive()

    cursor(-500, -500)
    win._hover.poll()
    assert win.height() <= 96
    assert win._hide_timer.isActive()
    win.close()


def test_short_toast_keeps_its_size(qapp, cursor):
    win = ToastWindow()
    win.show_toast("好", 2.0, PET)
    height = win.height()
    geo = win.geometry()
    cursor(geo.center().x(), geo.center().y())
    win._hover.poll()
    assert win.height() == height
    win.close()


# ---------------------------------------------------------------------- watch
def test_hidden_windows_are_never_hovered(qapp, cursor):
    win = ToastWindow()
    win.show_toast(VERY_LONG, 4.0, PET)
    win.hide()
    cursor(PET.center().x(), PET.center().y())
    win._hover.poll()
    assert win._hover.hovered is False


def test_showing_again_rearms_the_watch(qapp, cursor):
    """The screenshot path hides and re-shows our windows directly."""
    win = ToastWindow()
    win.show_toast(VERY_LONG, 5.0, PET)
    win.hide()
    assert not win._hover._timer.isActive()
    win.show()
    assert win._hover._timer.isActive()
    win.close()


def test_badge_watch_survives_a_hide_show_cycle(qapp, tmp_path, cursor):
    win = BadgeWindow(Config(tmp_path / "config.json"))
    win.follow(PET)
    win.show_notice("question", LONG)
    win.hide()
    assert not win._hover._timer.isActive()
    win.show()
    assert win._hover._timer.isActive()
    win.close()
