"""The agent-facing prompt must stay short and point at the real commands."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from app import agent_prompt
from app.agent_prompt import build_prompt


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(["-platform", "offscreen"])
    yield app


def test_prompt_is_the_two_commands_an_agent_needs():
    text = build_prompt()
    assert "petctl.bat ask" in text
    assert "petctl.bat shot" in text
    assert str(agent_prompt.ROOT) in text


def test_prompt_forbids_bypassing_consent():
    text = build_prompt()
    assert "不要绕过" in text
    assert "别自己动界面" in text


def test_prompt_stays_short():
    # It lands in every agent's context; keep it under ~15 lines.
    assert len(build_prompt().splitlines()) <= 15


def test_prompt_does_not_hardcode_a_scope_or_an_id():
    text = build_prompt()
    assert "--scope" not in text
    assert "req_" not in text


def test_tray_action_copies_the_prompt_to_the_clipboard(qapp):
    from app.main import PetApp

    class Stub:
        app = qapp

        def _notify(self, *_args, **_kwargs) -> None:
            pass

    PetApp._copy_agent_prompt(Stub())
    assert "桌宠协议" in QApplication.clipboard().text()
