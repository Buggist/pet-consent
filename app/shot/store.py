"""Where agent-requested screenshots land on disk."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from ..config import DATA_DIR

logger = logging.getLogger(__name__)

DEFAULT_KEEP = 200


def shots_root() -> Path:
    return DATA_DIR / "shots"


def default_path(prefix: str = "shot", when: datetime | None = None) -> Path:
    when = when or datetime.now()
    folder = shots_root() / when.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{prefix}-{when.strftime('%H%M%S-%f')[:-3]}"
    return folder / f"{stem}.png"


def save_image(
    image: QImage,
    out: str | Path | None = None,
    max_width: int = 0,
    prefix: str = "shot",
) -> tuple[Path, int, int]:
    """Write ``image`` as PNG; returns (path, width, height) of what was saved."""
    if image.isNull():
        raise ValueError("截图内容为空")
    if max_width and image.width() > int(max_width):
        image = image.scaledToWidth(
            int(max_width), Qt.SmoothTransformation
        )
    target = Path(out).expanduser() if out else default_path(prefix)
    if not target.is_absolute():
        target = Path.cwd() / target
    target.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(target), "PNG"):
        raise OSError(f"写入失败：{target}")
    return target, image.width(), image.height()


def prune(keep: int = DEFAULT_KEEP) -> int:
    """Keep the newest ``keep`` screenshots; returns how many were removed."""
    root = shots_root()
    if not root.exists():
        return 0
    files = sorted(
        (p for p in root.rglob("*.png") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    for stale in files[max(0, int(keep)) :]:
        try:
            stale.unlink()
            removed += 1
        except OSError:
            logger.debug("could not prune %s", stale, exc_info=True)
    return removed
