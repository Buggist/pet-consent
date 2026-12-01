"""Application wiring: pet + bubble + badge + HTTP API + hotkeys + tray."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import logging.handlers
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QSize,
    QTimer,
    Qt,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QFont,
    QIcon,
    QPainter,
    QPixmap,
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import win32
from .agent_prompt import build_prompt as build_agent_prompt
from .animation import AnimationLibrary
from .badge import BadgeWindow
from .bubble import BubbleWindow
from .config import DATA_DIR, LOG_PATH, ROOT, Config, ensure_data_dir, ensure_token
from .pet_window import PetWindow
from .protocol import ApiServer
from .shot import store as shot_store
from .shot.controller import ShotController
from .sound import SoundPlayer
from .state_machine import State, StateMachine
from .toast import ToastWindow

logger = logging.getLogger(__name__)

HOTKEY_REVOKE = 1
HOTKEY_PANIC = 2
HOTKEY_SHOT = 3

STATE_TEXT = {
    "idle": "电脑可用",
    "pending": "请求中",
    "waiting": "等待交接",
    "granted": "AI 占用中",
    "paused": "已暂停",
}


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, pet_app: "PetApp"):
        super().__init__()
        self.pet_app = pet_app

    def nativeEventFilter(self, _event_type, message):  # noqa: N802
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
        except Exception:
            return False, 0
        if msg.message == win32.WM_HOTKEY:
            hotkey_id = int(msg.wParam)
            if hotkey_id == HOTKEY_REVOKE:
                self.pet_app.on_revoke_hotkey()
            elif hotkey_id == HOTKEY_PANIC:
                self.pet_app.on_panic()
            elif hotkey_id == HOTKEY_SHOT:
                self.pet_app.on_shot_hotkey()
            return True, 0
        return False, 0


class PetApp:
    def __init__(self, app: QApplication, local_server: QLocalServer):
        self.app = app
        self.local_server = local_server
        self.cfg = Config()
        if not self.cfg.path.exists():
            self.cfg.save()
        self.machine = StateMachine(self.cfg)
        self.library = AnimationLibrary(ROOT / "assets" / "animations")
        self.library.preload("idle", "request", "occupied")

        self.pet = PetWindow(self.library, self.cfg)
        self.bubble = BubbleWindow(self.cfg)
        self.badge = BadgeWindow(self.cfg)
        self.toast = ToastWindow()
        self.sound = SoundPlayer(self.cfg)
        self.shot = ShotController(self.cfg, self._notify)
        self.shot.own_windows = [self.pet, self.badge, self.bubble, self.toast]
        self._shot_hotkey = str(self.cfg.get("hotkey_shot", "Ctrl+Alt+A"))

        self.monitor = win32.InputMonitor()
        if self.monitor.start():
            win32.set_input_monitor(self.monitor)
        else:
            logger.warning("input monitor failed; pause-on-input disabled")

        self._shutting_down = False
        self._last_badge_update = 0.0
        # When the human started using the PC during a grant (warning window).
        self._human_takeover_at: float | None = None
        # Auto-dismiss timer for notices that asked for a duration.
        self._notice_hide_timer = QTimer(self.app)
        self._notice_hide_timer.setSingleShot(True)
        self._notice_hide_timer.timeout.connect(self._hide_notice_card)
        self._registered_hotkeys: list[int] = []
        self._api_error: str | None = None
        self._icon_cache: dict[str, QIcon] = {}

        token = ensure_token()
        self.server = ApiServer(self.machine, self.cfg, token, on_shot=self.shot.capture_for_api)
        try:
            port = self.server.start()
            logger.info("API port %s", port)
        except Exception as exc:  # noqa: BLE001
            self._api_error = str(exc)
            logger.exception("API server failed")

        self._wire()
        self._create_tray()
        self._filter = HotkeyFilter(self)
        self.app.installNativeEventFilter(self._filter)
        self.local_server.newConnection.connect(self._on_second_instance)

        self.pet.show()
        self.pet.raise_()
        self.pet.player.play("idle")

        self._timer = QTimer(self.app)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._topmost_timer = QTimer(self.app)
        self._topmost_timer.setInterval(5000)
        self._topmost_timer.timeout.connect(self._reassert_topmost)
        self._topmost_timer.start()

        QTimer.singleShot(400, self._register_hotkeys)
        QTimer.singleShot(700, self._startup_toast)

    # ------------------------------------------------------------------ setup
    def _wire(self) -> None:
        self.bubble.accepted.connect(self._on_accept)
        self.bubble.deferred.connect(self._on_defer)
        self.bubble.denied.connect(self._on_deny)
        self.bubble.resume_requested.connect(self._on_resume)
        self.bubble.end_requested.connect(self._on_end)
        self.bubble.hover_changed.connect(self._on_bubble_hover)
        self.badge.revoke_requested.connect(self._on_revoke_button)
        self.badge.yield_requested.connect(self._on_yield_button)
        self.badge.view_requested.connect(self._on_view_done)
        self.pet.clicked.connect(self._on_pet_clicked)
        self.pet.moved.connect(self._on_pet_moved)
        self.pet.menu_requested.connect(self._show_pet_menu)

    def _create_tray(self) -> None:
        self.tray = QSystemTrayIcon(self._make_icon("idle"), self.app)
        self.tray.setToolTip("DeepSeek 娘 · 电脑可用")
        self._tray_menu = self._build_menu()
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _make_icon(self, state: str = "idle") -> QIcon:
        if state not in ("idle", "granted", "waiting", "paused"):
            state = "idle"
        cached = self._icon_cache.get(state)
        if cached is not None:
            return cached

        icon = QIcon()
        for size in (16, 20, 24, 32, 48, 64):
            path = ROOT / "assets" / "icons" / f"tray_{state}_{size}.png"
            if path.exists():
                icon.addFile(str(path), QSize(size, size))
        if not icon.isNull():
            self._icon_cache[state] = icon
            return icon

        # Fallback: the old full-body frame, so a missing asset never breaks startup.
        path = ROOT / "assets" / "animations" / "idle" / "0001.png"
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            pixmap = QPixmap(64, 64)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#2F5FA8"))
            painter.drawEllipse(4, 4, 56, 56)
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawEllipse(24, 24, 16, 16)
            painter.end()
        icon = QIcon(pixmap.scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self._icon_cache[state] = icon
        return icon

    def _build_menu(self) -> QMenu:
        menu = QMenu()
        menu.setStyleSheet(
            """
            QMenu {
                font-family: "Microsoft YaHei UI"; font-size: 9pt;
                background-color: #F7FAFF;
                border: 1px solid #B9CBE4;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 26px 6px 22px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #2F5FA8;
                color: #FFFFFF;
            }
            QMenu::item:hover {
                background-color: #2F5FA8;
                color: #FFFFFF;
            }
            QMenu::item:disabled {
                color: #8A9AB5;
            }
            QMenu::separator {
                height: 1px;
                background: #D5DEEA;
                margin: 4px 8px;
            }
            """
        )
        state = STATE_TEXT.get(self.machine.snapshot()["state"], "未知")
        status_action = menu.addAction(f"当前：{state}")
        status_action.setEnabled(False)
        menu.addSeparator()

        toggle = menu.addAction("显示 / 隐藏桌宠")
        toggle.triggered.connect(self._toggle_pet)
        dnd = menu.addAction("勿扰 30 分钟")
        dnd.triggered.connect(self._enable_dnd)
        menu.addSeparator()

        shot_region = menu.addAction(f"截图选区（{self._shot_hotkey}）")
        shot_region.triggered.connect(self.shot.capture_region)
        shot_full = menu.addAction("截取整屏")
        shot_full.triggered.connect(self.shot.capture_fullscreen)
        open_shots = menu.addAction("打开截图文件夹")
        open_shots.triggered.connect(self._open_shots_dir)
        menu.addSeparator()

        copy_prompt = menu.addAction("复制桌宠使用协议提示词")
        copy_prompt.triggered.connect(self._copy_agent_prompt)
        menu.addSeparator()

        open_cfg = menu.addAction("打开配置文件夹")
        open_cfg.triggered.connect(self._open_config_dir)
        reload_cfg = menu.addAction("重新加载配置")
        reload_cfg.triggered.connect(self._reload_config)
        autostart = menu.addAction("开机自启")
        autostart.setCheckable(True)
        autostart.setChecked(win32.is_autostart_enabled())
        autostart.toggled.connect(self._toggle_autostart)
        menu.addSeparator()

        quit_action = menu.addAction("退出桌宠")
        quit_action.triggered.connect(self.shutdown)
        return menu

    def _register_hotkeys(self) -> None:
        try:
            hwnd = int(self.pet.winId())
        except Exception:
            logger.exception("no hwnd for hotkeys")
            return
        revoke = str(self.cfg.get("hotkey_revoke", "Ctrl+Alt+Q"))
        panic = str(self.cfg.get("hotkey_panic", "Ctrl+Alt+X"))
        if win32.register_hotkey(hwnd, HOTKEY_REVOKE, revoke):
            self._registered_hotkeys.append(HOTKEY_REVOKE)
        else:
            self.toast.show_toast(f"收回热键 {revoke} 注册失败，可能被占用", 5, self.pet.frameGeometry())
        if win32.register_hotkey(hwnd, HOTKEY_PANIC, panic):
            self._registered_hotkeys.append(HOTKEY_PANIC)
        self._register_shot_hotkey(hwnd)
        logger.info("hotkeys registered: %s", self._registered_hotkeys)

    def _register_shot_hotkey(self, hwnd: int) -> None:
        primary = str(self.cfg.get("hotkey_shot", "Ctrl+Alt+A"))
        fallback = str(self.cfg.get("hotkey_shot_fallback", "Ctrl+Alt+S"))
        if win32.register_hotkey(hwnd, HOTKEY_SHOT, primary):
            self._registered_hotkeys.append(HOTKEY_SHOT)
            self._shot_hotkey = primary
            return
        if fallback and win32.register_hotkey(hwnd, HOTKEY_SHOT, fallback):
            self._registered_hotkeys.append(HOTKEY_SHOT)
            self._shot_hotkey = fallback
            self._notify(f"截图热键 {primary} 被占用（可能是 QQ），已改用 {fallback}", 6)
            return
        self._notify(f"截图热键 {primary} 注册失败，可从托盘菜单截图", 6)

    def _unregister_hotkeys(self) -> None:
        try:
            hwnd = int(self.pet.winId())
        except Exception:
            return
        for hotkey_id in self._registered_hotkeys:
            win32.unregister_hotkey(hwnd, hotkey_id)
        self._registered_hotkeys.clear()

    def _startup_toast(self) -> None:
        if self._api_error:
            self.toast.show_toast(f"本地 API 启动失败：{self._api_error}", 6, self.pet.frameGeometry())
        else:
            self.badge.follow(self.pet.frameGeometry())
            self.badge.show_available()

    # ------------------------------------------------------------------- tick
    def _tick(self) -> None:
        if self._shutting_down:
            return
        try:
            idle = self.monitor.real_input_age() if self.monitor.running else win32.idle_seconds()
            self.machine.tick(user_idle_seconds=idle)
            for event in self.machine.drain_events():
                self._handle_event(event)

            req = self.machine.active()
            if req is None:
                self._human_takeover_at = None
                return
            data = self.machine.request_dict(req.id)
            if req.state is State.PENDING:
                # Watchdog: a paused countdown must be backed by a cursor that
                # is really over the bubble; otherwise the request could hang
                # on a frozen ring forever if a hover event was lost. A user
                # who has been idle for a while is not "reading" the dialog,
                # so let the normal 20s timeout finish.
                if data.get("countdown_paused") and (
                    not self.bubble.is_hovered()
                    or idle >= float(self.cfg.get("auto_grant_idle_seconds", 60))
                ):
                    self.machine.resume_countdown(req.id)
                    data = self.machine.request_dict(req.id)
                self.bubble.set_remaining(float(data.get("remaining_seconds") or 0.0))
                if not self.bubble.isVisible():
                    self.bubble.show_at(self.pet.frameGeometry())
                return

            if req.state is State.WAITING:
                if self.pet.isVisible() and not self.badge.isVisible():
                    self.badge.follow(self.pet.frameGeometry())
                    self.badge.show_waiting(data)
                return

            if req.state is State.GRANTED:
                now = time.monotonic()
                if self.pet.isVisible() and not self.badge.isVisible():
                    self.badge.follow(self.pet.frameGeometry())
                    self.badge.show_granted(data)
                if now - self._last_badge_update > 0.5:
                    self.badge.update_from(data)
                    self._last_badge_update = now
                if self.cfg.get("pause_on_user_input", True):
                    self._watch_human_input(req, now, data)
        except Exception:
            logger.exception("tick failed")

    def _watch_human_input(self, req, now: float, data: dict) -> None:
        """React to a real human taking the mouse/keyboard back mid-grant.

        Default policy (``warn_revoke``): show a warning above the pet's head
        and only end the grant if the human is still driving
        ``user_input_warn_seconds`` later. One stray click is not a handover, so
        the agent is not interrupted for it. ``pause`` keeps the old freeze
        behaviour for anyone who prefers it.
        """
        policy = str(self.cfg.get("user_input_action", "warn_revoke"))
        if policy == "ignore":
            return
        window = max(0.5, float(self.cfg.get("user_input_warn_seconds", 2.0)))
        start = req.start_after_mono or req.granted_mono or 0.0
        last = self.monitor.last_real_input_at()
        # Ignore anything that happened before the grant / during the grace
        # period: that is the human's own click on the bubble.
        driving = last > start + 1.0 and now - last < 0.35
        if not driving:
            if self._human_takeover_at is not None:
                self._human_takeover_at = None
                self.badge.show_granted(data)
            return
        if self._human_takeover_at is None:
            self._human_takeover_at = now
            if policy == "pause":
                self.machine.pause(req.id, "user_input")
                return
            self.badge.follow(self.pet.frameGeometry())
            self.badge.show_warning("你在用电脑", f"继续操作我就收回（{window:g}s）")
            return
        if policy == "pause":
            return
        if now - self._human_takeover_at >= window:
            self._human_takeover_at = None
            self.machine.revoke(req.id, "user_input")

    # ---------------------------------------------------------------- events
    def _handle_event(self, event: dict) -> None:
        kind = event.get("type")
        req = event.get("request")
        logger.info("event %s state=%s", kind, (req or {}).get("state"))
        if kind == "request_created" and req:
            self._handle_request(req)
        elif kind in ("granted", "timeout_granted") and req:
            self._handle_granted(req, kind == "timeout_granted", str(event.get("by", "")))
        elif kind == "deferred" and req:
            self._handle_deferred(req)
        elif kind == "denied" and req:
            self._handle_denied(req, "好，这次不打扰你")
        elif kind == "timeout_denied" and req:
            self._handle_denied(req, "你还在忙，我先不占用")
        elif kind == "cancelled" and req:
            self._handle_cancelled(req)
        elif kind == "revoked" and req:
            self._handle_revoked(req)
        elif kind == "released" and req:
            self._handle_released(req)
        elif kind in ("lease_expired", "paused_expired", "waiting_expired") and req:
            self._handle_expired(req, kind)
        elif kind == "paused" and req:
            self._handle_paused(req)
        elif kind == "resumed" and req:
            self._handle_resumed(req, str(event.get("by", "")))
        elif kind == "notice":
            self._handle_notice(event)
        elif kind == "turn_complete":
            # Pre-unification event (kept so old logs / replays still render).
            self._handle_turn_complete(event)
        elif kind == "message":
            self.toast.show_toast(
                str(event.get("text", "")),
                float(event.get("duration", 5)),
                self.pet.frameGeometry(),
            )
        elif kind == "dnd_changed":
            minutes = event.get("dnd_minutes", 0)
            if minutes:
                self.toast.show_toast(f"勿扰 {int(minutes)} 分钟", 3, self.pet.frameGeometry())
        self._update_tray_state()

    def _update_tray_state(self) -> None:
        state = self.machine.snapshot()["state"]
        icon_state = state if state in ("granted", "waiting", "paused") else "idle"
        self.tray.setIcon(self._make_icon(icon_state))
        self.tray.setToolTip(f"DeepSeek 娘 · {STATE_TEXT.get(state, state)}")

    def _handle_request(self, req: dict) -> None:
        self._show_pet()
        self.bubble.show_request(req, int(req.get("timeout_seconds", 20)))
        self.bubble.show_at(self.pet.frameGeometry())
        self.badge.hide_badge()
        self.pet.player.play("request", loop=True)
        self.sound.play("request")

    def _handle_granted(self, req: dict, timeout: bool, by: str = "") -> None:
        self._human_takeover_at = None
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(True)
        self.pet.player.play("agree", loop=True)
        QTimer.singleShot(1200, self._apply_base_animation)
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_granted(req)
        self.sound.play("grant")
        self._last_badge_update = 0.0
        hotkey = self.cfg.get("hotkey_revoke", "Ctrl+Alt+Q")
        if by == "waiting_timeout":
            self.toast.show_toast(
                f"你一直没让出，我先开始了 · {hotkey} 可随时收回",
                4.5,
                self.pet.frameGeometry(),
            )
        elif timeout:
            self.toast.show_toast(
                f"时间到，我先借用一下 · {hotkey} 可随时收回",
                4.5,
                self.pet.frameGeometry(),
            )

    def _handle_deferred(self, req: dict) -> None:
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(False)
        self.pet.player.play("waiting", loop=True)
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_waiting(req)
        self.sound.play("deny")
        self.toast.show_toast("好，我等你 · 处理完点头顶「我已让出」", 4.5, self.pet.frameGeometry())

    def _handle_denied(self, _req: dict, message: str) -> None:
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(False)
        self.pet.player.play("deny", loop=True)
        self.sound.play("deny")
        self.toast.show_toast(message, 3.5, self.pet.frameGeometry())
        QTimer.singleShot(1500, self._apply_base_animation)

    def _handle_cancelled(self, _req: dict) -> None:
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(False)
        self.pet.player.play("deny", loop=True)
        self.toast.show_toast("请求已取消", 3, self.pet.frameGeometry())
        QTimer.singleShot(1500, self._apply_base_animation)

    def _handle_revoked(self, req: dict) -> None:
        self._human_takeover_at = None
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(False)
        self.pet.player.play("paused", loop=True)
        self.sound.play("revoke")
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_available()
        decision = str((req or {}).get("decision") or "")
        text = "你在用电脑，我先收回去了" if decision == "revoked:user_input" else "好，电脑还给你"
        self.toast.show_toast(text, 4, self.pet.frameGeometry())
        QTimer.singleShot(1400, self._apply_base_animation)

    def _handle_released(self, _req: dict) -> None:
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(False)
        self.pet.player.play("done", loop=True)
        self.sound.play("done")
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_available()
        self.toast.show_toast("用完啦，已归还", 4, self.pet.frameGeometry())
        QTimer.singleShot(1800, self._apply_base_animation)

    def _handle_expired(self, _req: dict, kind: str) -> None:
        text = {
            "lease_expired": "授权到期，已自动释放",
            "paused_expired": "暂停太久，已自动释放",
            "waiting_expired": "等太久了，我先取消这次请求",
        }.get(kind, "已释放")
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(False)
        self.pet.player.play("paused", loop=True)
        self.sound.play("revoke")
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_available()
        self.toast.show_toast(text, 4, self.pet.frameGeometry())
        QTimer.singleShot(1400, self._apply_base_animation)

    def _handle_paused(self, req: dict) -> None:
        self.badge.hide_badge()
        self.pet.player.play("paused", loop=True)
        self.bubble.show_pause(req)
        self.bubble.show_at(self.pet.frameGeometry())
        self.sound.play("revoke")

    def _handle_resumed(self, req: dict, by: str = "") -> None:
        self._human_takeover_at = None
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(True)
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_granted(req)
        self.pet.player.play("occupied", loop=True)
        if by == "timeout":
            self.toast.show_toast(
                f"你离开了一会儿，我继续了 · {self.cfg.get('hotkey_revoke', 'Ctrl+Alt+Q')} 可随时收回",
                4,
                self.pet.frameGeometry(),
            )
        else:
            self.toast.show_toast("继续啦", 3, self.pet.frameGeometry())

    def _handle_turn_complete(self, event: dict) -> None:
        self._show_done_card(str(event.get("text", "本轮完成")), event.get("at"))

    # ---------------------------------------------------------------- notices
    NOTICE_SOUND = {
        "done": "done",
        "question": "request",
        "action": "notice",
        "info": "notice",
    }

    def _handle_notice(self, event: dict) -> None:
        """Render the one unified "tell the human" event.

        ``done`` keeps the old "本轮完成 · 查看" card, ``question`` and
        ``action`` get a card plus a readable toast, ``info`` is just the toast.
        Everything audible goes through the same switch, so no caller can
        forget the chime.
        """
        kind = str(event.get("kind") or "action")
        text = str(event.get("text") or "")
        duration = event.get("duration")
        if event.get("sound", True):
            self.sound.play(self.NOTICE_SOUND.get(kind, "notice"))
        if kind == "info":
            self.toast.show_toast(
                text, float(duration or 4), self.pet.frameGeometry()
            )
            return
        if kind == "done":
            self._show_done_card(text, event.get("at"))
            if len(text) > 14:
                # The card can only show a few glyphs; the full sentence is
                # what the agent actually wanted to say.
                self.toast.show_toast(
                    text, float(duration or 8), self.pet.frameGeometry()
                )
            if duration:
                self._notice_hide_timer.start(int(float(duration) * 1000))
            return

        self.bubble.hide_bubble()
        self.badge.hide_badge()
        if self.machine.active() is None:
            self.pet.set_occupied(False)
            self._show_pet()
        self.pet.player.play(
            "request" if kind == "question" else "thinking", loop=True
        )
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_notice(kind, text)
        self.toast.show_toast(
            text, max(6.0, float(duration or 8)), self.pet.frameGeometry()
        )
        if duration:
            self._notice_hide_timer.start(int(float(duration) * 1000))
        QTimer.singleShot(2500, self._apply_base_animation)

    def _hide_notice_card(self) -> None:
        if self.badge.mode in ("notice_view", "notice_dismiss", "done"):
            self.badge.hide_badge()

    def _show_done_card(self, text: str, at) -> None:
        self.bubble.hide_bubble()
        self.badge.hide_badge()
        self.pet.set_occupied(False)
        self._show_pet()
        self.pet.player.play("done", loop=True)
        self.badge.follow(self.pet.frameGeometry())
        self.badge.show_done(text or "本轮完成", at)
        QTimer.singleShot(3000, self._apply_base_animation)

    def _apply_base_animation(self) -> None:
        req = self.machine.active()
        if req is None:
            key = "idle"
        elif req.state is State.PENDING:
            key = "request"
        elif req.state is State.WAITING:
            key = "waiting"
        elif req.state is State.GRANTED:
            key = "occupied"
        elif req.state is State.PAUSED:
            key = "paused"
        else:
            key = "idle"
        self.pet.player.play(key, loop=True)

    # -------------------------------------------------------------- user acts
    def _active(self):
        return self.machine.active()

    def _on_accept(self) -> None:
        req = self._active()
        if req:
            self.machine.accept(req.id, "bubble")

    def _on_defer(self) -> None:
        req = self._active()
        if req:
            self.machine.defer(req.id)

    def _on_deny(self) -> None:
        req = self._active()
        if req:
            self.machine.deny(req.id, "bubble")

    def _on_resume(self) -> None:
        req = self._active()
        if req:
            self.machine.resume(req.id)

    def _on_end(self) -> None:
        req = self._active()
        if req:
            self.machine.revoke(req.id, "user_end")

    def _on_revoke_button(self) -> None:
        req = self._active()
        if req:
            self.machine.revoke(req.id, "badge")

    def _on_yield_button(self) -> None:
        req = self._active()
        if req:
            self.machine.accept(req.id, "yield_button")

    def _on_bubble_hover(self, hovered: bool) -> None:
        req = self._active()
        if req and req.state is State.PENDING:
            if hovered:
                if self.cfg.get("pause_countdown_on_hover", True):
                    self.machine.pause_countdown(req.id)
            else:
                self.machine.resume_countdown(req.id)

    def _on_pet_clicked(self) -> None:
        req = self._active()
        if req and req.state is State.WAITING:
            self.toast.show_toast("我在等你让出；处理完点头顶「我已让出」", 3, self.pet.frameGeometry())
            return
        if req and req.state is State.PENDING:
            self.toast.show_toast("请在上方气泡里选择", 3, self.pet.frameGeometry())
            return
        if self.pet.player.current_key != "look":
            self.pet.player.play("look", loop=True)
            QTimer.singleShot(1600, self._apply_base_animation)

    def _on_pet_moved(self) -> None:
        if self.badge.isVisible():
            self.badge.follow(self.pet.frameGeometry())

    def _on_view_done(self) -> None:
        QDesktopServices.openUrl(QUrl("http://127.0.0.1:19387"))
        self.badge.hide_badge()

    def on_revoke_hotkey(self) -> None:
        req = self._active()
        if req is None:
            self.toast.show_toast("当前没有占用", 2, self.pet.frameGeometry())
            return
        if req.state in (State.GRANTED, State.PAUSED):
            self.machine.revoke(req.id, "hotkey")
        else:
            self.machine.cancel(req.id, "hotkey")

    def on_panic(self) -> None:
        req = self._active()
        if req is not None:
            if req.state in (State.GRANTED, State.PAUSED):
                self.machine.revoke(req.id, "panic")
            else:
                self.machine.cancel(req.id, "panic")
        self.machine.set_dnd(10)
        self.toast.show_toast("已暂停所有 AI 操作 10 分钟", 4, self.pet.frameGeometry())

    # ------------------------------------------------------------------- tray
    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._toggle_pet()

    def _toggle_pet(self) -> None:
        if self.pet.isVisible():
            self.pet.hide()
            self.badge.hide_badge()
        else:
            self._show_pet()

    def _show_pet(self) -> None:
        self.pet.show()
        self.pet.raise_()
        if self.badge.isVisible():
            self.badge.follow(self.pet.frameGeometry())

    def _show_pet_menu(self, pos) -> None:
        self._tray_menu = self._build_menu()
        menu = self._tray_menu
        menu.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        menu.aboutToHide.connect(self._on_pet_menu_hidden)
        self._topmost_timer.stop()
        menu.popup(pos)
        QTimer.singleShot(0, lambda: self._raise_menu(menu))

    def _raise_menu(self, menu: QMenu) -> None:
        try:
            win32.set_topmost(int(menu.winId()))
            menu.raise_()
            menu.activateWindow()
        except Exception:
            logger.debug("menu topmost failed", exc_info=True)

    def _on_pet_menu_hidden(self) -> None:
        if not self._topmost_timer.isActive():
            self._topmost_timer.start()

    def _enable_dnd(self) -> None:
        self.machine.set_dnd(30)
        self.toast.show_toast("勿扰 30 分钟，AI 请求会被拒绝", 3.5, self.pet.frameGeometry())

    def _open_config_dir(self) -> None:
        ensure_data_dir()
        try:
            os.startfile(str(DATA_DIR))  # type: ignore[attr-defined]
        except Exception:
            logger.exception("cannot open config dir")

    # --------------------------------------------------------------- screenshot
    def _notify(self, text: str, seconds: float = 3.5) -> None:
        try:
            self.toast.show_toast(text, seconds, self.pet.frameGeometry())
        except Exception:  # noqa: BLE001
            logger.debug("toast failed", exc_info=True)

    def _copy_agent_prompt(self) -> None:
        try:
            text = build_agent_prompt()
            self.app.clipboard().setText(text)
        except Exception:  # noqa: BLE001
            logger.exception("copy agent prompt failed")
            self._notify("复制失败，看日志", 5)
            return
        self._notify(f"使用协议已复制（{len(text)} 字）· 粘给任意 agent 即可", 5)

    def on_shot_hotkey(self) -> None:
        self.shot.capture_region()

    def _open_shots_dir(self) -> None:
        try:
            folder = shot_store.shots_root()
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except Exception:
            logger.exception("cannot open shots dir")

    def _reload_config(self) -> None:
        self.cfg.load()
        self.toast.show_toast("配置已重新加载（部分项需重启）", 3.5, self.pet.frameGeometry())

    def _autostart_command(self) -> str:
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}"'
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = pythonw if pythonw.exists() else Path(sys.executable)
        return f'"{exe}" "{ROOT / "app" / "main.py"}"'

    def _toggle_autostart(self, checked: bool) -> None:
        ok = win32.set_autostart(checked, self._autostart_command())
        self.toast.show_toast(
            "已开启开机自启" if checked and ok else ("已关闭开机自启" if ok else "开机自启设置失败"),
            3,
            self.pet.frameGeometry(),
        )

    def _reassert_topmost(self) -> None:
        if not self.cfg.get("always_on_top", True):
            return
        for window in (self.pet, self.badge, self.bubble):
            if window.isVisible():
                try:
                    win32.set_topmost(int(window.winId()))
                except Exception:
                    logger.debug("topmost reassert failed", exc_info=True)

    # --------------------------------------------------------------- lifecycle
    def _on_second_instance(self) -> None:
        socket = self.local_server.nextPendingConnection()
        if socket is not None:
            try:
                socket.waitForReadyRead(200)
                socket.readAll()
            finally:
                socket.disconnectFromServer()
        self._show_pet()
        self.toast.show_toast("我在这儿～", 2, self.pet.frameGeometry())

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        logger.info("shutting down")
        try:
            self._timer.stop()
            self._topmost_timer.stop()
            self._unregister_hotkeys()
            self.app.removeNativeEventFilter(self._filter)
            self.monitor.stop()
            self.shot.shutdown()
            self.server.stop()
            self.tray.hide()
            self.local_server.close()
        finally:
            self.app.quit()


def _setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    format_ = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        ensure_data_dir()
        handler = logging.handlers.RotatingFileHandler(
            LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(format_)
        root.addHandler(handler)
    except OSError:
        # A locked/denied log file must not take the whole pet down; keep the
        # app usable and say so on the console instead of dying in a dialog.
        logging.getLogger(__name__).warning(
            "log file unavailable at %s, continuing with console logging", LOG_PATH,
            exc_info=True,
        )
    console = logging.StreamHandler()
    console.setFormatter(format_)
    root.addHandler(console)


def main(argv: list[str] | None = None) -> int:
    _setup_logging()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv if argv is not None else sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("DSHPetConsent")
    app.setApplicationDisplayName("DeepSeek 娘 · 桌宠")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))

    if not win32.acquire_single_instance():
        _signal_running_pet()
        logger.info("another instance is already running")
        return 0

    local_server = QLocalServer()
    if not local_server.listen("DSHPetConsent"):
        # The mutex already guarantees a single pet; this channel only carries
        # the "show yourself" nudge, so losing it is not fatal.
        logger.warning("second-instance channel unavailable")

    pet_app = PetApp(app, local_server)
    app.aboutToQuit.connect(pet_app.shutdown)
    return app.exec()


def _signal_running_pet() -> None:
    socket = QLocalSocket()
    socket.connectToServer("DSHPetConsent")
    if not socket.waitForConnected(400):
        return
    socket.write(b"show")
    socket.flush()
    socket.waitForBytesWritten(400)
    socket.disconnectFromServer()


if __name__ == "__main__":
    raise SystemExit(main())
