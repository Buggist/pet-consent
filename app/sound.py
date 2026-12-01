"""Sound effects (generated WAV files, played via QSoundEffect)."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QSoundEffect

from .config import Config, ROOT

logger = logging.getLogger(__name__)

SOUND_DIR = ROOT / "assets" / "sounds"


class SoundPlayer:
    def __init__(self, config: Config):
        self.enabled = bool(config.get("sound", True))
        self.volume = float(config.get("volume", 0.6))
        self._effects: dict[str, QSoundEffect] = {}
        if not self.enabled:
            return
        for name in ("request", "grant", "deny", "revoke", "done", "notice"):
            path = SOUND_DIR / f"{name}.wav"
            if not path.exists():
                continue
            effect = QSoundEffect()
            effect.setSource(QUrl.fromLocalFile(str(path)))
            effect.setVolume(self.volume)
            self._effects[name] = effect

    def play(self, name: str) -> None:
        if not self.enabled:
            return
        effect = self._effects.get(name)
        if effect is not None:
            effect.play()
