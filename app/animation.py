"""PNG frame-sequence animation playback."""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QPixmap

logger = logging.getLogger(__name__)


class AnimationLibrary:
    def __init__(self, root: Path | str, cache_limit: int = 3):
        self.root = Path(root)
        manifest_path = self.root / "manifest.json"
        self.manifest: dict[str, dict] = json.loads(manifest_path.read_text(encoding="utf-8"))
        self._cache: OrderedDict[str, list[QPixmap]] = OrderedDict()
        self.cache_limit = cache_limit

    def info(self, key: str) -> dict:
        return self.manifest[key]

    def frames(self, key: str) -> list[QPixmap]:
        if key not in self.manifest:
            raise KeyError(key)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        paths = sorted((self.root / key).glob("*.png"))
        if not paths:
            raise RuntimeError(f"no frames for animation {key!r}")
        frames: list[QPixmap] = []
        for path in paths:
            pixmap = QPixmap(str(path))
            if pixmap.isNull():
                logger.warning("failed to load frame %s", path)
                continue
            frames.append(pixmap)
        if not frames:
            raise RuntimeError(f"all frames failed to load for {key!r}")
        if len(self._cache) >= self.cache_limit:
            self._cache.popitem(last=False)
        self._cache[key] = frames
        return frames

    def preload(self, *keys: str) -> None:
        for key in keys:
            try:
                self.frames(key)
            except Exception:
                logger.exception("preload %s failed", key)


class AnimationPlayer(QObject):
    frame_changed = Signal(QPixmap)
    finished = Signal(str)

    def __init__(self, library: AnimationLibrary, parent: QObject | None = None):
        super().__init__(parent)
        self.library = library
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._frames: list[QPixmap] = []
        self._index = 0
        self._key: str | None = None
        self._loop = True

    @property
    def current_key(self) -> str | None:
        return self._key

    def play(self, key: str, loop: bool | None = None, restart: bool = False) -> None:
        if not restart and key == self._key and self._timer.isActive():
            return
        try:
            frames = self.library.frames(key)
        except Exception:
            logger.exception("cannot play animation %s", key)
            return
        info = self.library.info(key)
        self._key = key
        self._frames = frames
        self._index = 0
        self._loop = bool(info.get("loop", True)) if loop is None else loop
        fps = max(1, int(info.get("fps", 12)))
        self._timer.start(max(16, int(1000 / fps)))
        self._emit_frame()

    def stop(self) -> None:
        self._timer.stop()

    def is_playing(self) -> bool:
        return self._timer.isActive()

    def _emit_frame(self) -> None:
        if self._frames:
            self.frame_changed.emit(self._frames[self._index])

    def _tick(self) -> None:
        if not self._frames:
            self._timer.stop()
            return
        self._index += 1
        if self._index >= len(self._frames):
            if self._loop:
                self._index = 0
            else:
                self._timer.stop()
                self.finished.emit(self._key or "")
                return
        self._emit_frame()
