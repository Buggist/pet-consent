"""Application configuration and on-disk paths."""

from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _fallback_data_dir() -> Path:
    """Writable location used when the per-user dir is blocked.

    In a frozen build ``ROOT`` points inside ``_internal``, which is the wrong
    place to keep user data — use a ``data`` folder next to the exe instead.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return ROOT / "data"


def _default_data_dir() -> Path:
    """Shared runtime directory for both the source app and the packaged exe.

    Falls back to ``<project>/data`` when the per-user location is not
    writable (security software sometimes blocks unknown executables from
    touching AppData). Because the app and petctl compute this the same way,
    they still agree on where token/runtime.json live.
    """
    override = os.environ.get("DSHPET_DATA_DIR")
    if override:
        return Path(override).expanduser()
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        candidate = Path(base) / "DSHPetConsent"
        if _is_writable(candidate):
            return candidate
    return _fallback_data_dir()


def _is_writable(path: Path) -> bool:
    """Probe the real operation (append to pet.log), not just mkdir.

    A directory can be creatable while the existing log file is locked by a
    zombie instance or blocked by security software.
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
        with open(path / "pet.log", "a", encoding="utf-8") as handle:
            handle.write("")
        return True
    except OSError:
        return False


DATA_DIR = _default_data_dir()
CONFIG_PATH = DATA_DIR / "config.json"
TOKEN_PATH = DATA_DIR / "token"
RUNTIME_PATH = DATA_DIR / "runtime.json"
LOG_PATH = DATA_DIR / "pet.log"

DEFAULTS: dict[str, Any] = {
    # schema version: bump when old defaults need a one-time migration
    "config_version": 3,
    # consent protocol
    "port": 38471,
    # How long the bubble waits before treating silence as "nobody is here".
    # Hovering the bubble freezes the countdown, so an attentive human never
    # loses this race; 15s is only the "are you still there" window. It used
    # to be 20s, which was tuned for a countdown that could not be paused.
    "timeout_seconds": 15,
    "grace_seconds": 3,
    # 0 means "no expiry": consent lasts until release / revoke / takeover.
    # A positive value keeps the old lease behavior for anyone who wants it.
    "lease_seconds": 0,
    "max_lease_seconds": 0,
    "waiting_max_seconds": 900,
    "paused_max_seconds": 300,
    # Silence is consent, but only while the human is away.
    "auto_grant_waiting": True,
    "auto_resume_paused": True,
    "auto_grant_idle_seconds": 60,
    "waiting_retry_seconds": 60,
    "timeout_always_grant": True,
    "idle_gate_seconds": 60,
    # Real human input while the agent holds the desktop.
    # ``pause_on_user_input`` is the master switch (false = never react);
    # ``user_input_action`` says what to do when it fires:
    #   warn_revoke  warn above the head, take the computer back if the human
    #                keeps going for ``user_input_warn_seconds`` (default)
    #   pause        freeze the grant and wait for the human to hand over
    #   ignore       do nothing
    # A single stray click never counts: only input that is still arriving
    # after the warning window ends the grant.
    "pause_on_user_input": True,
    "user_input_action": "warn_revoke",
    "user_input_warn_seconds": 5.0,
    # Hovering the request bubble freezes the countdown so it is easy to read.
    # Set to false if you never want the countdown to pause.
    "pause_countdown_on_hover": True,
    # presentation
    "sound": True,
    "volume": 0.6,
    "always_on_top": True,
    "pet_width": 240,
    "occupied_scale": 0.62,
    "opacity": 0.98,
    "hotkey_revoke": "Ctrl+Alt+Q",
    "hotkey_panic": "Ctrl+Alt+X",
    # screenshot tool (lives inside the pet so there is no second app)
    "hotkey_shot": "Ctrl+Alt+A",
    "hotkey_shot_fallback": "Ctrl+Alt+S",
    "shot_annotation": True,
    "shot_max_files": 200,
    # Windows rejects WDA_EXCLUDEFROMCAPTURE on layered (translucent) windows,
    # so the pet hides itself for the ~45ms a grab takes instead.
    "shot_hide_own_windows": True,
    "exclude_from_capture": True,
    "pet_x": None,
    "pet_y": None,
}


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def ensure_token() -> str:
    ensure_data_dir()
    if TOKEN_PATH.exists():
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_hex(24)
    TOKEN_PATH.write_text(token, encoding="utf-8")
    return token


class Config:
    """Small JSON-backed config; unknown keys are ignored on load."""

    def __init__(self, path: Path | str = CONFIG_PATH):
        self.path = Path(path)
        self.data: dict[str, Any] = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        loaded_version = 1
        if isinstance(raw, dict):
            for key, value in raw.items():
                if key in DEFAULTS:
                    self.data[key] = value
            loaded_version = raw.get("config_version", 1)
        self._migrate(loaded_version)

    def _migrate(self, version: int | str) -> None:
        """One-time migrations: the lease era (v2) and the 20s countdown (v3)."""
        try:
            version = int(version)
        except (TypeError, ValueError):
            version = 1
        changed = False
        if version < 2:
            old_lease = self.data.get("lease_seconds") == 120
            old_cap = self.data.get("max_lease_seconds") == 1800
            if old_lease and old_cap:
                self.data["lease_seconds"] = 0
                self.data["max_lease_seconds"] = 0
            self.data["auto_grant_waiting"] = True
            self.data["auto_resume_paused"] = True
            self.data["auto_grant_idle_seconds"] = 60
            self.data["waiting_retry_seconds"] = 60
            self.data["config_version"] = 2
            version = 2
            changed = True
        if version < 3:
            # 20s was tuned when the countdown could not be paused. Only the
            # untouched default is migrated: anyone who picked their own value
            # keeps it.
            if self.data.get("timeout_seconds") == 20:
                self.data["timeout_seconds"] = 15
            self.data["config_version"] = 3
            changed = True
        if changed:
            self.save()

    def save(self) -> None:
        ensure_data_dir()
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, DEFAULTS.get(key, default))

    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def update(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            if key in DEFAULTS:
                self.data[key] = value
        self.save()
