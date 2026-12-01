"""Screenshot controller.

Two separate flows on purpose:

* the human presses the hotkey -> overlay + clipboard (stored nowhere)
* an agent asks the pet over HTTP -> PNG on disk, no consent prompt, no UI

The agent flow never opens the overlay, so a hung overlay cannot block an
agent; the human flow never touches the state machine.
"""

from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QBuffer, QIODevice, QMimeData, QObject, QRect, QThread, Signal
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QApplication

from .. import win32
from . import store
from .capture import DesktopCapture, grab_desktop, logical_rect_from_physical
from .overlay import CaptureOverlay

logger = logging.getLogger(__name__)

CAPTURE_TIMEOUT = 12.0


class ShotController(QObject):
    _api_job = Signal(object)

    def __init__(self, cfg, notify=None, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._notify = notify if notify is not None else (lambda _text: None)
        self._overlay: CaptureOverlay | None = None
        self._hidden: list = []
        self._api_job.connect(self._run_api_job)
        # Widgets that must not appear in the frozen image. Qt's translucent
        # windows are layered, and Windows refuses WDA_EXCLUDEFROMCAPTURE for
        # layered windows, so hiding them for a few milliseconds is the only
        # reliable way to keep the pet out of its own screenshots.
        self.own_windows: list = []

    # ---------------------------------------------------------------- human
    @property
    def busy(self) -> bool:
        return self._overlay is not None

    def _hide_own(self) -> list:
        """Hide our own windows and give DWM a moment to actually drop them."""
        hidden = []
        if not self._cfg.get("shot_hide_own_windows", True):
            return hidden
        for window in list(self.own_windows):
            try:
                if window is not None and window.isVisible():
                    window.hide()
                    hidden.append(window)
            except Exception:  # noqa: BLE001
                logger.debug("hide failed", exc_info=True)
        if hidden:
            QApplication.processEvents()
            time.sleep(0.045)
        return hidden

    def _restore_own(self, hidden: list | None = None) -> None:
        targets = self._hidden if hidden is None else hidden
        for window in targets:
            try:
                window.show()
            except Exception:  # noqa: BLE001
                logger.debug("restore failed", exc_info=True)
        if targets:
            QApplication.processEvents()
        if hidden is None:
            self._hidden = []

    def _clean_grab(self) -> DesktopCapture:
        """Grab with our own windows hidden, restoring them immediately."""
        hidden = self._hide_own()
        try:
            return grab_desktop()
        finally:
            self._restore_own(hidden)

    def capture_region(self) -> None:
        if self._overlay is not None:
            try:
                self._overlay.raise_()
                self._overlay.activateWindow()
            except Exception:  # noqa: BLE001
                pass
            return
        hidden = self._hide_own()
        try:
            capture = grab_desktop()
        except Exception as exc:  # noqa: BLE001
            self._restore_own(hidden)
            logger.exception("desktop grab failed")
            self._notify(f"截图失败：{exc}")
            return
        overlay = CaptureOverlay(capture, self._cfg)
        overlay.finished.connect(self._on_finished)
        overlay.cancelled.connect(self._on_cancelled)
        self._overlay = overlay
        # Stay hidden for the whole selection: the pet must not pop back on top
        # of the overlay while the user is picking a region.
        self._hidden = hidden
        overlay.show()

    def capture_fullscreen(self) -> None:
        try:
            capture = self._clean_grab()
            image = capture.crop(capture.virtual_rect)
        except Exception as exc:  # noqa: BLE001
            logger.exception("fullscreen grab failed")
            self._notify(f"截图失败：{exc}")
            return
        self._copy_to_clipboard(image)

    def _on_finished(self, image: QImage, note: str) -> None:
        self._overlay = None
        self._restore_own()
        self._copy_to_clipboard(image, note)

    def _on_cancelled(self) -> None:
        self._overlay = None
        self._restore_own()

    def _copy_to_clipboard(self, image: QImage, note: str = "") -> None:
        if image.isNull():
            self._notify("截图内容为空")
            return
        clipboard = QGuiApplication.clipboard()
        try:
            mime = QMimeData()
            mime.setImageData(image)
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            image.save(buffer, "PNG")
            payload = bytes(buffer.data())
            buffer.close()
            if payload:
                mime.setData("image/png", payload)
            clipboard.setMimeData(mime)
        except Exception:  # noqa: BLE001
            logger.exception("clipboard mime failed, falling back to setImage")
            clipboard.setImage(image)
        size = note or f"{image.width()}×{image.height()}"
        self._notify(f"已复制 {size} · Ctrl+V 粘贴")

    def shutdown(self) -> None:
        if self._overlay is not None:
            try:
                self._overlay.close_for_shutdown()
            except Exception:  # noqa: BLE001
                logger.debug("overlay shutdown failed", exc_info=True)
            self._overlay = None
        self._restore_own()

    # ----------------------------------------------------------------- agent
    def capture_for_api(
        self,
        mode: str = "full",
        region: list[int] | None = None,
        out: str | None = None,
        max_width: int = 0,
    ) -> dict:
        job: dict = {
            "mode": mode,
            "region": region,
            "out": out,
            "max_width": int(max_width or 0),
            "done": threading.Event(),
            "result": None,
            "error": None,
        }
        if QThread.currentThread() is self.thread():
            self._run_api_job(job)
        else:
            self._api_job.emit(job)
            if not job["done"].wait(CAPTURE_TIMEOUT):
                raise TimeoutError("截图超时")
        if job["error"]:
            raise RuntimeError(job["error"])
        return job["result"] or {}

    def _run_api_job(self, job: dict) -> None:
        try:
            if self._overlay is not None:
                raise RuntimeError("用户正在截图，请稍后重试")
            capture = self._clean_grab()
            rect = QRect(capture.virtual_rect)
            mode = str(job.get("mode") or "full")
            if mode == "region":
                numbers = [int(value) for value in (job.get("region") or [])]
                if len(numbers) != 4:
                    raise ValueError("region 需要 x,y,w,h 四个整数")
                rect = QRect(*numbers).intersected(capture.virtual_rect)
            elif mode == "window":
                hwnd = win32.foreground_window()
                frame = win32.window_frame_rect(hwnd) if hwnd else None
                if frame is None:
                    raise RuntimeError("没有可截取的前台窗口")
                rect = logical_rect_from_physical(QRect(*frame)).intersected(
                    capture.virtual_rect
                )
            elif mode != "full":
                raise ValueError(f"不支持的 mode：{mode}")

            if rect.isEmpty():
                raise RuntimeError("截图区域为空")
            image = capture.crop(rect)
            if image.isNull():
                raise RuntimeError("截图内容为空")
            path, width, height = store.save_image(
                image, out=job.get("out"), max_width=int(job.get("max_width") or 0)
            )
            try:
                store.prune(int(self._cfg.get("shot_max_files", 200)))
            except Exception:  # noqa: BLE001
                logger.debug("prune failed", exc_info=True)
            job["result"] = {
                "ok": True,
                "path": str(path),
                "width": width,
                "height": height,
                "mode": mode,
            }
        except Exception as exc:  # noqa: BLE001
            logger.exception("api capture failed")
            job["error"] = str(exc)
        finally:
            job["done"].set()
