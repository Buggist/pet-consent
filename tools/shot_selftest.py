"""Dev-only: exercise the real capture path (screen -> overlay -> clipboard).

    .venv\\Scripts\\python.exe tools\\shot_selftest.py

Shows the real overlay for a moment, simulates a drag with QTest (no OS-level
mouse input), presses Enter and dumps whatever ended up on the clipboard.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.config import Config
from app.shot.annotate import Annotation
from app.shot.controller import ShotController


def main() -> int:
    app = QApplication(sys.argv)
    cfg = Config()
    controller = ShotController(cfg, notify=lambda text: print(f"[toast] {text}"))
    controller.capture_region()
    overlay = controller._overlay
    if overlay is None:
        print("overlay did not open")
        return 1
    app.processEvents()

    start = QPoint(180, 180)
    end = QPoint(980, 640)
    QTest.mousePress(overlay, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(overlay, end)
    QTest.mouseRelease(overlay, Qt.LeftButton, Qt.NoModifier, end)
    app.processEvents()
    print(
        "selection:",
        overlay._sel.width(),
        "x",
        overlay._sel.height(),
        "phase:",
        overlay._phase,
    )

    overlay._anns.append(Annotation("rect", QPoint(260, 260), QPoint(720, 520)))
    overlay._anns.append(Annotation("number", QPoint(720, 520), QPoint(720, 520), 1))
    QTest.keyClick(overlay, Qt.Key_Return)
    app.processEvents()

    image = QApplication.clipboard().image()
    print("clipboard image:", image.width(), "x", image.height(), "null:", image.isNull())
    out = ROOT / "data" / "shot_preview" / "clipboard.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not image.isNull():
        image.save(str(out), "PNG")
        print("saved", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
