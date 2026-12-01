"""Hover state must follow the real cursor, never a stale Qt event.

Regression: the request bubble used to set ``_hover`` from enter/leave
events only. When Qt delivered Enter but not Leave (window shown under the
cursor, moved by ``show_at``, or never tracked), the countdown froze on the
pause glyph and the 20s timeout never fired.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication

from app import bubble as bubble_module
from app.bubble import BubbleWindow
from app.config import Config


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(["-platform", "offscreen"])
    yield app


@pytest.fixture()
def bubble(qapp, tmp_path):
    win = BubbleWindow(Config(tmp_path / "config.json"))
    win.show_at(QRect(560, 620, 240, 258))
    win._set_hover(False)
    yield win
    win.close()


def _cursor_at(x: int, y: int):
    return lambda: QPoint(x, y)


def test_hover_follows_cursor_position(bubble: BubbleWindow, monkeypatch) -> None:
    rect = bubble.geometry()
    seen: list[bool] = []
    bubble.hover_changed.connect(seen.append)

    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos", _cursor_at(rect.center().x(), rect.center().y())
    )
    bubble._refresh_hover()
    assert bubble.is_hovered() is True
    assert seen == [True]

    # A duplicate poll must not re-emit.
    bubble._refresh_hover()
    assert seen == [True]

    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos",
        _cursor_at(rect.right() + 60, rect.bottom() + 60),
    )
    bubble._refresh_hover()
    assert bubble.is_hovered() is False
    assert seen == [True, False]


def test_enter_event_without_real_cursor_is_ignored(
    bubble: BubbleWindow, monkeypatch
) -> None:
    rect = bubble.geometry()
    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos",
        _cursor_at(rect.right() + 60, rect.bottom() + 60),
    )
    bubble.enterEvent(QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
    assert bubble.is_hovered() is False


def test_lost_leave_event_is_recovered_by_poll(
    bubble: BubbleWindow, monkeypatch
) -> None:
    rect = bubble.geometry()
    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos", _cursor_at(rect.center().x(), rect.center().y())
    )
    bubble._refresh_hover()
    assert bubble.is_hovered() is True

    # Cursor leaves; Qt never delivers Leave. The next timer poll must recover.
    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos",
        _cursor_at(rect.left() - 40, rect.top() - 40),
    )
    bubble._hover_timer.timeout.emit()
    assert bubble.is_hovered() is False


def test_hide_resets_hover_and_stops_polling(bubble: BubbleWindow, monkeypatch) -> None:
    rect = bubble.geometry()
    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos", _cursor_at(rect.center().x(), rect.center().y())
    )
    bubble._refresh_hover()
    assert bubble.is_hovered() is True
    assert bubble._hover_timer.isActive()

    seen: list[bool] = []
    bubble.hover_changed.connect(seen.append)
    bubble.hide_bubble()
    assert bubble.is_hovered() is False
    assert seen == [False]
    assert not bubble._hover_timer.isActive()


def test_hidden_bubble_is_never_hovered(bubble: BubbleWindow, monkeypatch) -> None:
    rect = bubble.geometry()
    bubble.hide_bubble()
    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos", _cursor_at(rect.center().x(), rect.center().y())
    )
    bubble._refresh_hover()
    assert bubble.is_hovered() is False


def test_footnote_keeps_only_hotkey_hint(bubble: BubbleWindow) -> None:
    req = {"requester": "dsh", "reason": "测试", "eta_seconds": 60, "scope_labels": ["鼠标"]}
    bubble.show_request(req, 20)
    assert "暂停" not in bubble._footnote
    assert "Ctrl+Alt+Q" in bubble._footnote


def test_pause_visuals_off_when_config_disabled(qapp, tmp_path, monkeypatch) -> None:
    cfg = Config(tmp_path / "config.json")
    cfg.data["pause_countdown_on_hover"] = False
    win = BubbleWindow(cfg)
    win.setGeometry(100, 100, BubbleWindow.WIDTH, 304)
    win.show()
    monkeypatch.setattr(bubble_module, "_global_cursor_pos", lambda: QPoint(150, 150))
    win._refresh_hover()
    assert win.is_hovered() is True
    assert win._pause_visual() is False
    assert not win._glow_timer.isActive()
    win.close()


def test_glow_timer_only_runs_while_hovered(bubble: BubbleWindow, monkeypatch) -> None:
    rect = bubble.geometry()
    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos", _cursor_at(rect.center().x(), rect.center().y())
    )
    bubble._refresh_hover()
    assert bubble._glow_timer.isActive()

    monkeypatch.setattr(
        bubble_module, "_global_cursor_pos",
        _cursor_at(rect.left() - 40, rect.top() - 40),
    )
    bubble._refresh_hover()
    assert not bubble._glow_timer.isActive()
