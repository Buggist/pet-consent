"""Win32 helpers: topmost windows, click-through, hotkeys, input monitoring.

Only loaded on Windows; the app is Windows-first.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes

logger = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1
WDA_EXCLUDEFROMCAPTURE = 0x00000011

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

WH_MOUSE_LL = 14
WH_KEYBOARD_LL = 13
HC_ACTION = 0
LLMHF_INJECTED = 0x00000001
LLKHF_INJECTED = 0x00000010

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

VK_MAP: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
    "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77,
    "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
    "ESC": 0x1B, "ESCAPE": 0x1B, "SPACE": 0x20, "TAB": 0x09,
}


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _configure_signatures() -> None:
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.WindowFromPoint.argtypes = [POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClassNameW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsWindowEnabled.argtypes = [wintypes.HWND]
    user32.IsWindowEnabled.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
    user32.SetWindowLongW.restype = wintypes.LONG
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.GetMessageExtraInfo.argtypes = []
    user32.GetMessageExtraInfo.restype = ctypes.c_ssize_t
    kernel32.GetTickCount64.argtypes = []
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL


try:
    _configure_signatures()
except Exception:  # pragma: no cover - only on unusual Windows setups
    logger.exception("win32 signature setup failed")


# --------------------------------------------------------------------- instance
ERROR_ALREADY_EXISTS = 183

_instance_mutex: int = 0


def acquire_single_instance(name: str = "DSHPetConsent") -> bool:
    """Claim the "only one pet" slot; False means another pet already has it.

    `QLocalServer.listen()` was not enough: two pets can both listen
    successfully, and because Windows' SO_REUSEADDR lets both bind the same
    HTTP port, the user ends up with two pets while `petctl` talks to whichever
    one wins the connection. A named kernel mutex is unambiguous (and is
    released automatically when the process dies, so a crash cannot leave the
    slot taken).
    """
    global _instance_mutex
    if _instance_mutex:
        return True
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, f"Local\\{name}SingleInstance")
    created = ctypes.get_last_error() != ERROR_ALREADY_EXISTS
    if not created:
        if handle:
            kernel32.CloseHandle(handle)
        return False
    # Deliberately never closed: the mutex has to live as long as the process.
    _instance_mutex = int(handle or 0)
    return True


# --------------------------------------------------------------------------- window
def _hwnd(hwnd: int) -> wintypes.HWND:
    return wintypes.HWND(int(hwnd))


def set_no_activate(hwnd: int) -> None:
    ex = user32.GetWindowLongW(_hwnd(hwnd), GWL_EXSTYLE)
    user32.SetWindowLongW(_hwnd(hwnd), GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)


def set_topmost(hwnd: int) -> None:
    user32.SetWindowPos(
        _hwnd(hwnd), wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )


def set_click_through(hwnd: int, enabled: bool) -> None:
    ex = user32.GetWindowLongW(_hwnd(hwnd), GWL_EXSTYLE)
    if enabled:
        ex |= WS_EX_TRANSPARENT | WS_EX_LAYERED
    else:
        ex &= ~WS_EX_TRANSPARENT
    user32.SetWindowLongW(_hwnd(hwnd), GWL_EXSTYLE, ex)


def set_exclude_from_capture(hwnd: int, enabled: bool = True) -> bool:
    affinity = WDA_EXCLUDEFROMCAPTURE if enabled else 0
    return bool(user32.SetWindowDisplayAffinity(_hwnd(hwnd), affinity))


# --------------------------------------------------------------------------- input
class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    tick = kernel32.GetTickCount64() & 0xFFFFFFFF
    return max(0.0, ((tick - info.dwTime) & 0xFFFFFFFF) / 1000.0)


def message_is_injected() -> bool:
    extra = user32.GetMessageExtraInfo()
    return bool(extra & 0x01) or (extra & 0xFFFFFF00) == 0xFF515700


class InputMonitor:
    """Low-level hook that distinguishes physical input from SendInput."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_real = time.monotonic()
        self._last_click_injected = False
        self._last_click_at = 0.0
        self._mouse_proc = HOOKPROC(self._on_mouse)
        self._key_proc = HOOKPROC(self._on_key)
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hooks: list[int] = []
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def start(self, timeout: float = 1.0) -> bool:
        if self._running:
            return True
        self._thread = threading.Thread(target=self._run, name="DSHPetInput", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._running:
                return True
            time.sleep(0.01)
        return self._running

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(timeout=2.0)
        self._thread = None
        self._running = False

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, None, 0)
        h_key = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._key_proc, None, 0)
        if not h_mouse or not h_key:
            logger.warning("low-level hook failed: %s", ctypes.get_last_error())
            if h_mouse:
                user32.UnhookWindowsHookEx(h_mouse)
            if h_key:
                user32.UnhookWindowsHookEx(h_key)
            return
        self._hooks = [h_mouse, h_key]
        self._running = True
        msg = wintypes.MSG()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for hook in self._hooks:
            user32.UnhookWindowsHookEx(hook)
        self._hooks = []
        self._running = False

    def _on_mouse(self, n_code: int, w_param: int, l_param: int) -> int:
        if n_code == HC_ACTION:
            info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            injected = bool(info.flags & LLMHF_INJECTED)
            msg = int(w_param)
            if msg in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN):
                with self._lock:
                    self._last_click_injected = injected
                    self._last_click_at = time.monotonic()
            if not injected:
                with self._lock:
                    self._last_real = time.monotonic()
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _on_key(self, n_code: int, w_param: int, l_param: int) -> int:
        if n_code == HC_ACTION:
            info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            injected = bool(info.flags & LLKHF_INJECTED)
            if not injected:
                with self._lock:
                    self._last_real = time.monotonic()
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def real_input_age(self) -> float:
        with self._lock:
            return max(0.0, time.monotonic() - self._last_real)

    def last_real_input_at(self) -> float:
        with self._lock:
            return self._last_real

    def click_was_injected(self, window: float = 0.7) -> bool:
        with self._lock:
            if time.monotonic() - self._last_click_at <= window:
                return self._last_click_injected
        return message_is_injected()


_input_monitor: InputMonitor | None = None


def set_input_monitor(monitor: InputMonitor | None) -> None:
    global _input_monitor
    _input_monitor = monitor


def click_is_injected() -> bool:
    if _input_monitor is not None:
        return _input_monitor.click_was_injected()
    return message_is_injected()


# --------------------------------------------------------------------------- hotkeys
def parse_hotkey(text: str) -> tuple[int, int] | None:
    mods = 0
    vk = None
    for part in (text or "").split("+"):
        token = part.strip().upper()
        if not token:
            continue
        if token in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif token == "ALT":
            mods |= MOD_ALT
        elif token == "SHIFT":
            mods |= MOD_SHIFT
        elif token in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        elif token in VK_MAP:
            vk = VK_MAP[token]
        elif len(token) == 1:
            vk = ord(token)
    if vk is None:
        return None
    return mods, vk


def register_hotkey(hwnd: int, hotkey_id: int, text: str) -> bool:
    parsed = parse_hotkey(text)
    if parsed is None:
        return False
    mods, vk = parsed
    return bool(user32.RegisterHotKey(_hwnd(hwnd), hotkey_id, mods, vk))


def unregister_hotkey(hwnd: int, hotkey_id: int) -> None:
    user32.UnregisterHotKey(_hwnd(hwnd), hotkey_id)


# --------------------------------------------------------------------------- windows
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
DWMWA_EXTENDED_FRAME_BOUNDS = 9
GA_ROOT = 2
PROCESS_SHELL_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
    "ApplicationFrameWindow",
}


def cursor_position() -> tuple[int, int]:
    point = POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        return (0, 0)
    return (int(point.x), int(point.y))


def window_from_point(x: int, y: int) -> int:
    point = POINT(int(x), int(y))
    return int(user32.WindowFromPoint(point) or 0)


def root_window(hwnd: int) -> int:
    if not hwnd:
        return 0
    return int(user32.GetAncestor(_hwnd(hwnd), GA_ROOT) or hwnd)


def foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0)


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(_hwnd(hwnd), ctypes.byref(pid))
    return int(pid.value)


def window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(_hwnd(hwnd), buffer, 256)
    return buffer.value


def window_title(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(_hwnd(hwnd), buffer, 512)
    return buffer.value


def is_window_visible(hwnd: int) -> bool:
    return bool(user32.IsWindowVisible(_hwnd(hwnd))) and bool(user32.IsWindowEnabled(_hwnd(hwnd)))


def window_frame_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Physical pixel rect of a window, without the invisible DWM border."""
    if not hwnd:
        return None
    rect = wintypes.RECT()
    try:
        hr = dwmapi.DwmGetWindowAttribute(
            _hwnd(hwnd),
            DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    except Exception:
        logger.debug("DwmGetWindowAttribute failed", exc_info=True)
    if not user32.GetWindowRect(_hwnd(hwnd), ctypes.byref(rect)):
        return None
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def top_window_at(x: int, y: int, skip_pid: int = 0) -> int:
    """Topmost visible application window under a physical-pixel point.

    ``WindowFromPoint`` is useless here because our own overlay covers the
    screen, so walk the z-order instead and skip ourselves.
    """
    found: list[int] = []

    def _callback(hwnd, _lparam):  # noqa: ANN001
        if found:
            return True
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if ex & (WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW):
                return True
            if skip_pid and window_pid(hwnd) == skip_pid:
                return True
            if window_class(hwnd) in PROCESS_SHELL_CLASSES:
                return True
            if not window_title(hwnd):
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            if rect.left <= x < rect.right and rect.top <= y < rect.bottom:
                found.append(int(hwnd))
        except Exception:
            logger.debug("window probe failed", exc_info=True)
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_callback), 0)
    except Exception:
        logger.debug("EnumWindows failed", exc_info=True)
    return found[0] if found else 0


# --------------------------------------------------------------------------- misc
def notification_state() -> int:
    state = wintypes.DWORD()
    try:
        hr = shell32.SHQueryUserNotificationState(ctypes.byref(state))
    except Exception:
        return -1
    return int(state.value) if hr == 0 else -1


def is_fullscreen_app() -> bool:
    # QUNS_BUSY / D3D fullscreen / presentation mode
    return notification_state() in (2, 3, 4)


def set_autostart(enabled: bool, command: str) -> bool:
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, "DSHPetConsent", 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, "DSHPetConsent")
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        logger.exception("autostart update failed")
        return False


def is_autostart_enabled() -> bool:
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.QueryValueEx(key, "DSHPetConsent")
        return True
    except OSError:
        return False
