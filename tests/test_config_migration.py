"""Config migrations must reach existing installs, not just fresh ones.

The 15s countdown only helps if the people already running the pet get it: their
``config.json`` was written with the old 20s default, so a plain DEFAULTS change
would never reach them.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from app.config import DEFAULTS, Config


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_fresh_config_uses_the_new_default(tmp_path) -> None:
    cfg = Config(tmp_path / "config.json")
    assert cfg["timeout_seconds"] == 15
    assert cfg["config_version"] == DEFAULTS["config_version"] == 3


def test_old_default_countdown_is_migrated(tmp_path) -> None:
    path = tmp_path / "config.json"
    write(path, {"config_version": 2, "timeout_seconds": 20, "sound": False})

    cfg = Config(path)

    assert cfg["timeout_seconds"] == 15
    assert cfg["config_version"] == 3
    assert cfg["sound"] is False  # other settings survive
    # and the migration is persisted, not just in memory
    assert json.loads(path.read_text(encoding="utf-8"))["timeout_seconds"] == 15


def test_a_countdown_the_user_picked_is_left_alone(tmp_path) -> None:
    path = tmp_path / "config.json"
    write(path, {"config_version": 2, "timeout_seconds": 30})

    cfg = Config(path)

    assert cfg["timeout_seconds"] == 30
    assert cfg["config_version"] == 3


def test_lease_era_migration_still_runs_first(tmp_path) -> None:
    path = tmp_path / "config.json"
    write(path, {"lease_seconds": 120, "max_lease_seconds": 1800, "timeout_seconds": 20})

    cfg = Config(path)

    assert cfg["lease_seconds"] == 0
    assert cfg["max_lease_seconds"] == 0
    assert cfg["timeout_seconds"] == 15
    assert cfg["config_version"] == 3


def test_migration_is_idempotent(tmp_path) -> None:
    path = tmp_path / "config.json"
    write(path, {"config_version": 2, "timeout_seconds": 20})
    Config(path)

    before = path.read_text(encoding="utf-8")
    Config(path)
    assert path.read_text(encoding="utf-8") == before
