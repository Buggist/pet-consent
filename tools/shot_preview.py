"""Dev-only: render the capture overlay in a few states to PNG for review.

Run with the project venv:  .venv\\Scripts\\python.exe tools\\shot_preview.py
It grabs the real desktop, paints the overlay off-screen and writes
data/shot_preview/*.png without needing any mouse interaction.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication

from app.config import Config
from app.shot.annotate import Annotation
from app.shot.capture import grab_desktop
from app.shot.overlay import CaptureOverlay

OUT = ROOT / "data" / "shot_preview"


def main() -> int:
    app = QApplication(sys.argv)
    capture = grab_desktop()
    print(f"virtual={capture.virtual_rect.width()}x{capture.virtual_rect.height()} dpr={capture.dpr}")
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = Config()

    def render(name: str, setup) -> None:
        overlay = CaptureOverlay(capture, cfg)
        overlay.show()
        app.processEvents()
        setup(overlay)
        overlay.update()
        app.processEvents()
        target = OUT / name
        overlay.grab().save(str(target), "PNG")
        overlay.close_for_shutdown()
        app.processEvents()
        print(f"wrote {target}")

    cx, cy = capture.virtual_rect.width() // 2, capture.virtual_rect.height() // 2

    def state_select(overlay: CaptureOverlay) -> None:
        overlay._cursor = QPoint(cx + 120, cy - 80)
        overlay._hover_window = QRect(cx - 320, cy - 200, 640, 380)
        overlay._hover_title = "示例窗口 — 预览用标题"

    def state_annotate(overlay: CaptureOverlay) -> None:
        overlay._sel = QRect(cx - 420, cy - 240, 840, 470)
        overlay._phase = "annotate"
        overlay._tool = "rect"
        overlay._anns = [
            Annotation("rect", QPoint(cx - 300, cy - 120), QPoint(cx - 60, cy - 20)),
            Annotation("arrow", QPoint(cx + 40, cy + 150), QPoint(cx + 210, cy + 40)),
            Annotation("number", QPoint(cx - 300, cy - 120), QPoint(cx - 300, cy - 120), 1),
            Annotation("number", QPoint(cx + 210, cy + 40), QPoint(cx + 210, cy + 40), 2),
        ]
        overlay._next_number = 3

    def state_drag(overlay: CaptureOverlay) -> None:
        overlay._press = QPoint(cx - 500, cy - 300)
        overlay._sel = QRect(cx - 500, cy - 300, 1000, 600)
        overlay._cursor = QPoint(cx + 500, cy + 300)

    def state_cursor(overlay: CaptureOverlay) -> None:
        overlay._cursor = QPoint(cx - 300, cy + 260)

    render("01-select.png", state_select)
    render("02-drag.png", state_drag)
    render("03-annotate.png", state_annotate)
    render("04-cursor.png", state_cursor)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
