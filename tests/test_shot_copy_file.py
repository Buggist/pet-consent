"""一次复制，两种落点：剪贴板里同时有文件（CF_HDROP）和位图。

资源管理器只认文件，聊天软件优先取位图，所以「完成」一个按钮就够——
用户 2026-12-05 的结论：既然剪贴板能同时装两样，就不该有两个按钮。
这些测试钉住：文件真的写出来了、剪贴板里有它的路径、位图也还在。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QColor, QGuiApplication, QImage

from app.config import Config
from app.shot import store
from app.shot.controller import ShotController


@pytest.fixture(scope="module")
def qapp():
    app = QGuiApplication.instance() or QGuiApplication(["-platform", "offscreen"])
    yield app


@pytest.fixture()
def controller(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    notes: list[str] = []
    ctl = ShotController(Config(tmp_path / "config.json"), notify=notes.append)
    ctl.notes = notes  # type: ignore[attr-defined]
    yield ctl
    QGuiApplication.clipboard().clear()


def _image(width: int = 12, height: int = 8) -> QImage:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(QColor("#2B4B8A"))
    return image


def test_one_copy_offers_both_a_file_and_the_bitmap(controller):
    controller._copy_to_clipboard(_image(), "12×8")

    mime = QGuiApplication.clipboard().mimeData()
    urls = mime.urls()
    assert len(urls) == 1, "Explorer only pastes a file when CF_HDROP is there"
    assert urls[0].isLocalFile()

    with open(urls[0].toLocalFile(), "rb") as handle:
        assert handle.read(8) == b"\x89PNG\r\n\x1a\n"

    # chat apps keep working: the bitmap is in the same clipboard payload
    assert mime.hasImage()
    assert mime.hasFormat("image/png")


def test_the_shot_lands_in_the_shots_folder(controller):
    controller._copy_to_clipboard(_image(), "12×8")
    saved = list(store.shots_root().rglob("*.png"))
    assert len(saved) == 1


def test_the_notice_explains_both_destinations(controller):
    controller._copy_to_clipboard(_image(), "12×8")
    assert "文件夹里 Ctrl+V 得文件" in controller.notes[-1]


def test_an_empty_image_never_touches_the_clipboard(controller):
    controller._copy_to_clipboard(QImage(), "")
    assert controller.notes[-1] == "截图内容为空"
    mime = QGuiApplication.clipboard().mimeData()
    assert not (mime.urls() if mime is not None else [])
