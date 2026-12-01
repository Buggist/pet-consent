"""Screenshot storage: naming, scaling and retention."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QImage

from app.shot import store


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    return tmp_path


def _image(width: int = 40, height: int = 30) -> QImage:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(0)
    return image


def test_save_uses_date_folder(data_dir):
    path, width, height = store.save_image(_image())
    assert path.exists()
    assert path.parent.parent == data_dir / "shots"
    assert path.suffix == ".png"
    assert (width, height) == (40, 30)


def test_save_honours_explicit_output(tmp_path, data_dir):
    target = tmp_path / "custom" / "one.png"
    path, _width, _height = store.save_image(_image(), out=target)
    assert path == target
    assert target.exists()


def test_save_scales_when_too_wide(tmp_path, data_dir):
    path, width, height = store.save_image(
        _image(200, 100), out=tmp_path / "small.png", max_width=50
    )
    loaded = QImage(str(path))
    assert loaded.width() == 50 and loaded.height() == 25
    assert (width, height) == (50, 25)


def test_empty_image_is_rejected(data_dir):
    with pytest.raises(ValueError):
        store.save_image(QImage())


def test_prune_keeps_newest_files(data_dir, tmp_path):
    paths = []
    for index in range(5):
        target = tmp_path / f"shot-{index}.png"
        _image().save(str(target), "PNG")
        os.utime(target, (1_700_000_000 + index, 1_700_000_000 + index))
        paths.append(target)
    # prune() only looks inside DATA_DIR/shots, so put them there
    shots = data_dir / "shots" / "2026-01-01"
    shots.mkdir(parents=True)
    for index, source in enumerate(paths):
        target = shots / source.name
        source.replace(target)
        os.utime(target, (1_700_000_000 + index, 1_700_000_000 + index))
    removed = store.prune(keep=2)
    assert removed == 3
    left = sorted(p.name for p in (data_dir / "shots").rglob("*.png"))
    assert left == ["shot-3.png", "shot-4.png"]
