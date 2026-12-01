"""Test session hygiene: no ambient identity, one shared Qt application.

Two things the suite must not depend on:

* ``DSH_SESSION_ID`` / ``DSHPET_AGENT`` — ``petctl`` derives the caller identity
  from them, so inheriting them from the shell would make tests pass or fail
  depending on where they were started.
* A live ``QGuiApplication`` — Qt's font/text machinery (used by the annotation
  renderer and the overlay) needs one. Without it, tearing the font database
  down at interpreter exit fail-fasts with 0xC0000409, so pytest reports a
  crash even though every assertion passed.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Keep a reference for the whole session: Qt must not be collected mid-run.
_QT_APP = None


@pytest.fixture(autouse=True)
def _no_ambient_identity(monkeypatch):
    for name in ("DSH_SESSION_ID", "DSHPET_AGENT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="session", autouse=True)
def _qt_application():
    global _QT_APP
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:  # pragma: no cover - only when PySide6 is missing
        yield None
        return
    try:
        _QT_APP = QApplication.instance() or QApplication(["-platform", "offscreen"])
    except Exception:  # pragma: no cover - broken platform plugin
        _QT_APP = None
    yield _QT_APP
