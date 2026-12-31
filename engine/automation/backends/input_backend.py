"""Unified input backends with a mandatory :class:`KeyGuard` release stack.

Every key press and mouse button press is recorded by KeyGuard.  The public
methods release everything they pressed in ``finally`` blocks and escalate to
``release_all`` on any exception; emergency stop simply calls ``release_all``.
Backends are intentionally isolated from ``perception`` (read/write split).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import threading
import time
from typing import Callable, Iterable

DEFAULT_KEYMAP: dict[str, int] = {
    "1": 0x31, "2": 0x32, "3": 0x33, "W": 0x57, "A": 0x41, "S": 0x53,
    "D": 0x44, "E": 0x45, "F": 0x46, "M": 0x4D, "Q": 0x51, "R": 0x52,
    "T": 0x54, "SHIFT": 0x10, "SPACE": 0x20, "ESC": 0x1B, "ENTER": 0x0D,
    "TAB": 0x09, "CTRL": 0x11, "ALT": 0x12,
}
MOUSE_BUTTONS = ("left", "right", "middle")


class InputBackendError(RuntimeError):
    """Raised when the OS refuses an input operation."""


class _CursorDrift(InputBackendError):
    """Small, potentially transient cursor displacement."""


class KeyGuard:
    """Tracks pressed keys/buttons and guarantees reverse-order release."""

    def __init__(
        self,
        release_key: Callable[[str], None],
        release_button: Callable[[str], None] | None = None,
        *,
        max_pressed: int = 24,
    ):
        self._release_key = release_key
        self._release_button = release_button
        self._max_pressed = max(1, int(max_pressed))
        self._keys: list[str] = []
        self._buttons: list[str] = []
        self._lock = threading.RLock()
        self.release_errors: list[tuple[str, Exception]] = []
        self.last_release_at: float | None = None

    @property
    def pressed_keys(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._keys)

    @property
    def pressed_buttons(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._buttons)

    @property
    def empty(self) -> bool:
        with self._lock:
            return not self._keys and not self._buttons

    def record_key(self, name: str) -> None:
        key = name.upper()
        with self._lock:
            if key in self._keys:
                return
            if len(self._keys) + len(self._buttons) >= self._max_pressed:
                # Never leak an untracked press: release before reporting overflow.
                self.release_all()
                raise InputBackendError(f"按下的按键超过安全上限 {self._max_pressed}，已释放全部输入")
            self._keys.append(key)

    def record_button(self, button: str) -> None:
        name = button.lower()
        with self._lock:
            if name in self._buttons:
                return
            if len(self._keys) + len(self._buttons) >= self._max_pressed:
                self.release_all()
                raise InputBackendError(f"按下的按键超过安全上限 {self._max_pressed}，已释放全部输入")
            self._buttons.append(name)

    def release_key(self, name: str) -> bool:
        key = name.upper()
        with self._lock:
            if key not in self._keys:
                return False
            self._keys.remove(key)
            try:
                self._release_key(key)
            except Exception as exc:
                # Keep tracking it so a later release_all can retry the final key-up.
                self._keys.append(key)
                self.release_errors.append((key, exc))
                raise
            finally:
                self.last_release_at = time.monotonic()
            return True

    def release_button(self, button: str) -> bool:
        name = button.lower()
        with self._lock:
            if name not in self._buttons:
                return False
            self._buttons.remove(name)
            try:
                if self._release_button is not None:
                    self._release_button(name)
            except Exception as exc:
                self._buttons.append(name)
                self.release_errors.append((name, exc))
                raise
            finally:
                self.last_release_at = time.monotonic()
            return True

    def release_all(self) -> int:
        """Release every tracked input; continue releasing even after errors."""
        released = 0
        with self._lock:
            buttons = list(reversed(self._buttons))
            keys = list(reversed(self._keys))
            self._buttons.clear()
            self._keys.clear()
            for button in buttons:
                try:
                    if self._release_button is not None:
                        self._release_button(button)
                    released += 1
                except Exception as exc:
                    self.release_errors.append((button, exc))
            for key in keys:
                try:
                    self._release_key(key)
                    released += 1
                except Exception as exc:
                    self.release_errors.append((key, exc))
            self.last_release_at = time.monotonic()
        return released

    def release_subset(self, keys: Iterable[str] = (), buttons: Iterable[str] = ()) -> int:
        released = 0
        for button in list(buttons):
            try:
                if self.release_button(button):
                    released += 1
            except Exception:
                pass
        for key in list(keys):
            try:
                if self.release_key(key):
                    released += 1
            except Exception:
                pass
        return released


class InputBackend(ABC):
    """Base class wiring all operations through KeyGuard."""

    def __init__(self, keymap: dict[str, int] | None = None, *, tap_hold: float = 0.045, max_pressed: int = 24):
        self.keymap = {**DEFAULT_KEYMAP, **{k.upper(): int(v) for k, v in (keymap or {}).items()}}
        self.tap_hold = float(tap_hold)
        self.keyguard = KeyGuard(self._release_key_raw, self._release_button_raw, max_pressed=max_pressed)
        self._lock = threading.RLock()
        self._closed = False
        self._target_hwnd: int | None = None
        self.game_layout = None

    def _content_point(self, x, y, width, height):
        if self.game_layout is not None:
            try:
                return self.game_layout.point(x, y, width, height)
            except ValueError as exc:
                raise InputBackendError(str(exc)) from exc
        return round(x * max(0, width - 1)), round(y * max(0, height - 1))

    def set_target_hwnd(self, hwnd: int | None) -> None:
        """Bind the game window so normalized clicks can be mapped to client pixels."""
        with self._lock:
            self._target_hwnd = int(hwnd) if hwnd else None

    def vk(self, name: str) -> int:
        key = name.upper()
        if key not in self.keymap:
            raise KeyError(f"未知按键: {name}")
        return self.keymap[key]

    def _ensure_open(self) -> None:
        if self._closed:
            raise InputBackendError("输入后端已关闭")

    def _fail(self, exc: BaseException) -> None:
        try:
            self.keyguard.release_all()
        finally:
            raise exc

    def key_down(self, name: str) -> None:
        key = name.upper()
        with self._lock:
            self._ensure_open()
            if key in self.keyguard.pressed_keys:
                return
            try:
                self._key_down_raw(key, self.vk(key))
                self.keyguard.record_key(key)
            except BaseException as exc:
                self._fail(exc)

    def key_up(self, name: str) -> None:
        key = name.upper()
        with self._lock:
            if key not in self.keyguard.pressed_keys:
                return
            try:
                self.keyguard.release_key(key)
            except BaseException as exc:
                self._fail(exc)

    def tap_key(self, name: str, hold: float | None = None) -> None:
        key = name.upper()
        with self._lock:
            self._ensure_open()
            duration = self.tap_hold if hold is None else max(0.0, float(hold))
            try:
                self._key_down_raw(key, self.vk(key))
                self.keyguard.record_key(key)
                if duration > 0:
                    time.sleep(duration)
                self.keyguard.release_key(key)
            except BaseException as exc:
                self._fail(exc)
            finally:
                # Normal path already released; any remaining tracked input is a leak.
                if key in self.keyguard.pressed_keys:
                    self.keyguard.release_all()

    def mouse_down(self, button: str = "left") -> None:
        name = button.lower()
        if name not in MOUSE_BUTTONS:
            raise ValueError(f"unknown mouse button {button!r}")
        with self._lock:
            self._ensure_open()
            if name in self.keyguard.pressed_buttons:
                return
            try:
                self._mouse_button_raw(name, True)
                self.keyguard.record_button(name)
            except BaseException as exc:
                self._fail(exc)

    def mouse_up(self, button: str = "left") -> None:
        name = button.lower()
        with self._lock:
            if name not in self.keyguard.pressed_buttons:
                return
            try:
                self.keyguard.release_button(name)
            except BaseException as exc:
                self._fail(exc)

    def click(self, button: str = "left", hold: float | None = None, x: int | None = None, y: int | None = None) -> None:
        with self._lock:
            self._ensure_open()
            try:
                if x is not None and y is not None:
                    self.mouse_move_abs(int(x), int(y))
                self.mouse_down(button)
                duration = self.tap_hold if hold is None else max(0.0, float(hold))
                if duration > 0:
                    time.sleep(duration)
                self.mouse_up(button)
            except BaseException as exc:
                self._fail(exc)
            finally:
                if button.lower() in self.keyguard.pressed_buttons:
                    self.keyguard.release_button(button)
                    if not self.keyguard.empty:
                        self.keyguard.release_all()

    def move_rel(self, dx: float, dy: float = 0.0) -> None:
        with self._lock:
            self._ensure_open()
            if dx == 0 and dy == 0:
                return
            try:
                self._mouse_move_rel_raw(int(round(dx)), int(round(dy)))
            except BaseException as exc:
                self._fail(exc)

    def mouse_wheel(self, delta: int) -> None:
        """Scroll mouse wheel vertically (positive=zoom-in, negative=zoom-out)."""
        amount = int(delta)
        if amount == 0:
            return
        with self._lock:
            self._ensure_open()
            try:
                self._mouse_wheel_raw(amount)
            except BaseException as exc:
                self._fail(exc)

    def _mouse_wheel_raw(self, delta: int) -> None:
        raise InputBackendError("当前输入方式不支持滚轮操作")

    # Aliases aligned with the spec vocabulary.
    mouse_move_rel = move_rel

    def click_normalized(self, x: float, y: float, button: str = "left", hold: float | None = None) -> None:
        """Click at normalized client coordinates (0..1, relative to the game frame).

        Used by map teleport / beacon selection so callers never compute raw screen
        coordinates or bypass KeyGuard.
        """
        with self._lock:
            self._ensure_open()
            if not (0.0 <= float(x) <= 1.0 and 0.0 <= float(y) <= 1.0):
                raise ValueError("归一化点击坐标必须位于 0..1")
            try:
                self._click_norm_raw(float(x), float(y), button.lower(), hold)
            except BaseException as exc:
                self._fail(exc)

    def _click_norm_raw(self, x: float, y: float, button: str, hold: float | None) -> None:
        raise InputBackendError("当前输入方式不支持按画面位置点击")

    def mouse_move_abs(self, x: int, y: int) -> None:
        with self._lock:
            self._ensure_open()
            try:
                self._mouse_move_abs_raw(int(x), int(y))
            except BaseException as exc:
                self._fail(exc)

    def emergency_stop(self) -> int:
        with self._lock:
            return self.keyguard.release_all()

    release_all = emergency_stop

    def release_os_modifiers(self) -> int:
        """Send key-up for OS modifier keys (Alt/Ctrl/Shift/Win) that may be stuck down in RDP child sessions."""
        return 0

    def reactivate_window(self) -> bool:
        """Re-focus the target game window and clear stuck OS modifiers."""
        return self.is_foreground() if hasattr(self, "is_foreground") else True

    def close(self) -> None:
        with self._lock:
            try:
                self.keyguard.release_all()
            finally:
                self._closed = True

    def __enter__(self) -> "InputBackend":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- raw hooks implemented by concrete backends ----------------------
    @abstractmethod
    def _key_down_raw(self, name: str, vk: int) -> None: ...

    @abstractmethod
    def _key_up_raw(self, name: str, vk: int) -> None: ...

    @abstractmethod
    def _mouse_button_raw(self, button: str, down: bool) -> None: ...

    @abstractmethod
    def _mouse_move_rel_raw(self, dx: int, dy: int) -> None: ...

    @abstractmethod
    def _mouse_move_abs_raw(self, x: int, y: int) -> None: ...

    @abstractmethod
    def _release_key_raw(self, name: str) -> None: ...

    @abstractmethod
    def _release_button_raw(self, button: str) -> None: ...


# ---------------------------------------------------------------------------
# Windows SendInput (foreground) backend
# ---------------------------------------------------------------------------
class _ForegroundOS:
    """Lazily binds user32 SendInput so importing this module stays cheap."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        try:
            from engine.wgc_compat import ensure_dpi_aware
        except ImportError:
            from wgc_compat import ensure_dpi_aware
        ensure_dpi_aware()

        self.ct = ctypes
        self.wt = wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        ULONG_PTR = ctypes.c_size_t

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
            ]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR),
            ]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

        self.MOUSEINPUT = MOUSEINPUT
        self.KEYBDINPUT = KEYBDINPUT
        self.INPUT = INPUT
        self._INPUTUNION = _INPUTUNION
        self.ULONG_PTR = ULONG_PTR
        self.user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        self.user32.SendInput.restype = wintypes.UINT
        self.user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        self.user32.MapVirtualKeyW.restype = wintypes.UINT
        self.user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
        self.user32.GetSystemMetrics.restype = ctypes.c_int
        self.user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        self.user32.GetClientRect.restype = wintypes.BOOL
        self.user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
        self.user32.ClientToScreen.restype = wintypes.BOOL
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
        self.user32.AllowSetForegroundWindow.restype = wintypes.BOOL
        self.user32.BringWindowToTop.argtypes = (wintypes.HWND,)
        self.user32.BringWindowToTop.restype = wintypes.BOOL
        self.user32.SetFocus.argtypes = (wintypes.HWND,)
        self.user32.SetFocus.restype = wintypes.HWND
        self.user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user32.ShowWindow.restype = wintypes.BOOL
        self.user32.IsIconic.argtypes = (wintypes.HWND,)
        self.user32.IsIconic.restype = wintypes.BOOL
        self.user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
        self.user32.AttachThreadInput.restype = wintypes.BOOL
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self.user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self.user32.PostMessageW.restype = wintypes.BOOL

        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        self.user32.GetCursorPos.restype = wintypes.BOOL
        self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.user32.SetCursorPos.restype = wintypes.BOOL
        self.user32.WindowFromPoint.argtypes = [wintypes.POINT]
        self.user32.WindowFromPoint.restype = wintypes.HWND
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND

    def verify_cursor(self, hwnd: int, x: int, y: int) -> None:
        point = self.wt.POINT()
        if not self.user32.GetCursorPos(self.ct.byref(point)):
            raise InputBackendError("无法读取光标位置，已取消点击")
        hit = self.user32.WindowFromPoint(point)
        if not hit or (hit != hwnd and self.user32.GetAncestor(hit, 2) != hwnd):
            raise InputBackendError("光标落在其他窗口，已取消点击，请检查遮挡或悬浮窗")
        gap = max(abs(point.x - x), abs(point.y - y))
        if gap > 4:
            error = _CursorDrift if gap <= 12 else InputBackendError
            raise error(f"光标偏移，已取消点击，目标 ({x},{y}) 实际 ({point.x},{point.y})")

    def client_geometry(self, hwnd: int) -> tuple[int, int, int, int]:
        rect = self.wt.RECT()
        if not self.user32.GetClientRect(hwnd, self.ct.byref(rect)):
            raise InputBackendError("无法读取游戏画面区域")
        point = self.wt.POINT(0, 0)
        if not self.user32.ClientToScreen(hwnd, self.ct.byref(point)):
            raise InputBackendError("无法换算游戏画面位置")
        return int(point.x), int(point.y), max(1, int(rect.right)), max(1, int(rect.bottom))

    def send(self, inp):
        sent = self.user32.SendInput(1, self.ct.byref(inp), self.ct.sizeof(inp))
        if sent != 1:
            raise InputBackendError(f"SendInput 被系统拒绝 (error={self.ct.get_last_error()})")


class ForegroundInputBackend(InputBackend):
    """Hardware-level SendInput backend (requires the game in the foreground)."""

    WM_KEYUP = 0x0101
    WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP = 0x0202, 0x0205, 0x0208

    def __init__(self, keymap: dict[str, int] | None = None, **kwargs):
        super().__init__(keymap, **kwargs)
        self._os: _ForegroundOS | None = None
        self._pressed_mouse_pos = False
        self._foreground_provider: Callable[[], int | None] | None = None
        self._post_message_hook: Callable[[int, int, int], None] | None = None
        self.focus_lost = False
        self.auto_refocus = True
        self.breakpoint_paused = False
        self._last_refocus_at = 0.0

    def _bind(self) -> _ForegroundOS:
        if self._os is None:
            self._os = _ForegroundOS()
        return self._os

    def set_foreground_provider(self, provider: Callable[[], int | None] | None) -> None:
        """Offline tests / custom hosts can supply the effective foreground HWND."""
        self._foreground_provider = provider

    def current_foreground_hwnd(self) -> int | None:
        if self._foreground_provider is not None:
            try:
                return self._foreground_provider()
            except Exception:
                return None
        try:
            return int(self._bind().user32.GetForegroundWindow() or 0)
        except Exception:
            return None

    def is_foreground(self) -> bool:
        return self._is_foreground()

    def _is_foreground(self) -> bool:
        target = self._target_hwnd
        if not target:
            return True
        return int(self.current_foreground_hwnd() or 0) == int(target)

    def _post_to_target(self, msg: int, wparam: int, lparam: int = 0) -> None:
        target = self._target_hwnd
        if not target:
            return
        if self._post_message_hook is not None:
            try:
                self._post_message_hook(int(target), int(msg), int(wparam))
                return
            except Exception:
                return
        try:
            self._bind().user32.PostMessageW(int(target), int(msg), int(wparam), int(lparam))
        except Exception:
            pass

    def _stop_for_focus_loss(self) -> None:
        self.focus_lost = True
        try:
            self.keyguard.release_all()
        except Exception:
            pass

    def _guard_focus(self) -> None:
        if self.breakpoint_paused:
            self._stop_for_focus_loss()
            raise InputBackendError("已按 F8 断点暂停，等待恢复")
        if self.focus_lost and self._is_foreground():
            self.focus_lost = False
        if not self._is_foreground():
            if (
                self.auto_refocus
                and self._target_hwnd
                and self._foreground_provider is None
                and (time.monotonic() - self._last_refocus_at) >= 0.8
            ):
                self._last_refocus_at = time.monotonic()
                if self.reactivate_window():
                    self.focus_lost = False
                    return
            self._stop_for_focus_loss()
            raise InputBackendError("游戏窗口已失去前台焦点，已停止发送输入")

    def _key_event(self, name: str, vk: int, up: bool) -> None:
        osx = self._bind()
        scan = int(osx.user32.MapVirtualKeyW(vk, 0))
        flags = (0x0008 if scan else 0) | (0x0002 if up else 0)
        # Windows SendInput with KEYEVENTF_SCANCODE expects wVk=0 so 3D games accept hardware scancodes cleanly.
        wvk = 0 if scan else vk
        osx.send(osx.INPUT(1, osx._INPUTUNION(ki=osx.KEYBDINPUT(wvk, scan, flags, 0, 0))))

    def _key_down_raw(self, name: str, vk: int) -> None:
        self._guard_focus()
        self._key_event(name, vk, False)

    def _key_up_raw(self, name: str, vk: int) -> None:
        if not self._is_foreground():
            self._post_to_target(self.WM_KEYUP, int(vk))
            return
        self._key_event(name, vk, True)

    def release_os_modifiers(self) -> int:
        """Force key-up on OS modifiers (Alt/Ctrl/Shift/Win) so RDP child-session Alt+Tab never jams hotkeys."""
        modifier_vks = (
            ("LMENU", 0xA4), ("RMENU", 0xA5), ("ALT", 0x12),
            ("LCONTROL", 0xA2), ("RCONTROL", 0xA3), ("CTRL", 0x11),
            ("LSHIFT", 0xA0), ("RSHIFT", 0xA1), ("SHIFT", 0x10),
            ("LWIN", 0x5B), ("RWIN", 0x5C),
        )
        sent = 0
        with self._lock:
            try:
                osx = self._bind()
            except Exception:
                return 0
            for name, vk in modifier_vks:
                try:
                    scan = int(osx.user32.MapVirtualKeyW(vk, 0))
                    # Extended flag for right-side modifiers and Win keys.
                    ext = 0x0001 if vk in (0xA5, 0xA3, 0x5B, 0x5C) else 0
                    flags = (0x0008 if scan else 0) | 0x0002 | ext
                    wvk = 0 if scan else vk
                    osx.send(osx.INPUT(1, osx._INPUTUNION(ki=osx.KEYBDINPUT(wvk, scan, flags, 0, 0))))
                    sent += 1
                except Exception:
                    continue
        return sent

    def reactivate_window(self) -> bool:
        """Restore and re-activate the target game HWND inside the active session, clearing stuck modifiers."""
        target = self._target_hwnd
        self.release_os_modifiers()
        if not target:
            return True
        try:
            osx = self._bind()
            if osx.user32.IsIconic(int(target)):
                osx.user32.ShowWindow(int(target), 9)  # SW_RESTORE
            try:
                osx.user32.AllowSetForegroundWindow(0xFFFF_FFFF)
            except Exception:
                pass
            if int(osx.user32.GetForegroundWindow() or 0) != int(target):
                fg = int(osx.user32.GetForegroundWindow() or 0)
                cur_tid = int(osx.kernel32.GetCurrentThreadId())
                fg_tid = int(osx.user32.GetWindowThreadProcessId(fg, None)) if fg else 0
                tgt_tid = int(osx.user32.GetWindowThreadProcessId(int(target), None))
                attached_fg = bool(fg_tid and fg_tid != cur_tid and osx.user32.AttachThreadInput(cur_tid, fg_tid, True))
                attached_tgt = bool(tgt_tid and tgt_tid != cur_tid and osx.user32.AttachThreadInput(cur_tid, tgt_tid, True))
                try:
                    osx.user32.BringWindowToTop(int(target))
                    osx.user32.SetForegroundWindow(int(target))
                    try:
                        osx.user32.SetFocus(int(target))
                    except Exception:
                        pass
                finally:
                    if attached_tgt:
                        osx.user32.AttachThreadInput(cur_tid, tgt_tid, False)
                    if attached_fg:
                        osx.user32.AttachThreadInput(cur_tid, fg_tid, False)
                # Windows foreground-lock fallback: tap Alt once to grant foreground activation
                if not self._is_foreground():
                    try:
                        self._key_event("ALT", 0x12, False)
                        self._key_event("ALT", 0x12, True)
                        osx.user32.BringWindowToTop(int(target))
                        osx.user32.SetForegroundWindow(int(target))
                    except Exception:
                        pass
            else:
                osx.user32.SetForegroundWindow(int(target))
            self.release_os_modifiers()
            if self._is_foreground():
                self.focus_lost = False
                return True
            return False
        except Exception:
            return self._is_foreground()

    def _ensure_cursor_inside_game(self, *, margin: int = 2) -> bool:
        """Keep the OS cursor caged inside the bound game client rect on dual-monitor setups.

        Prevents large relative camera turns (e.g. shiny 4-side sweep) or subsequent middle/left
        clicks from flinging the cursor onto a secondary monitor and stealing focus from the game.
        Returns True if the cursor was recentered.
        """
        target = self._target_hwnd
        if not target:
            return False
        try:
            osx = self._bind()
            left, top, width, height = osx.client_geometry(int(target))
            pt = osx.wt.POINT()
            if not osx.user32.GetCursorPos(osx.ct.byref(pt)):
                return False
            m = min(max(0, int(margin)), max(0, width // 6), max(0, height // 6))
            inside = (
                (left + m) <= int(pt.x) <= (left + width - 1 - m)
                and (top + m) <= int(pt.y) <= (top + height - 1 - m)
            )
            if inside:
                hit = osx.user32.WindowFromPoint(pt)
                if hit and (int(hit) == int(target) or int(osx.user32.GetAncestor(hit, 2) or 0) == int(target)):
                    return False
            cx = left + width // 2
            cy = top + height // 2
            osx.user32.SetCursorPos(int(cx), int(cy))
            return True
        except Exception:
            return False

    def _mouse_event(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
        osx = self._bind()
        osx.send(osx.INPUT(0, osx._INPUTUNION(mi=osx.MOUSEINPUT(dx, dy, data, flags, 0, 0))))

    def _mouse_button_raw(self, button: str, down: bool) -> None:
        if not down:
            if not self._is_foreground():
                msg = {"left": self.WM_LBUTTONUP, "right": self.WM_RBUTTONUP,
                       "middle": self.WM_MBUTTONUP}[button]
                self._post_to_target(msg, 0)
                return
        else:
            self._guard_focus()
            self._ensure_cursor_inside_game(margin=2)
        flags = {
            ("left", True): 0x0002, ("left", False): 0x0004,
            ("right", True): 0x0008, ("right", False): 0x0010,
            ("middle", True): 0x0020, ("middle", False): 0x0040,
        }[(button, down)]
        self._mouse_event(flags)

    def _mouse_move_rel_raw(self, dx: int, dy: int) -> None:
        self._guard_focus()
        self._ensure_cursor_inside_game(margin=40)
        peak = max(abs(int(dx)), abs(int(dy)))
        if peak <= 120:
            self._mouse_event(0x0001, int(dx), int(dy))
            self._ensure_cursor_inside_game(margin=40)
            return
        steps = max(2, min(16, (peak + 119) // 120))
        sent_x = 0
        sent_y = 0
        for idx in range(steps):
            self._guard_focus()
            part_x = (int(dx) - sent_x) if idx == steps - 1 else int(round(int(dx) / steps))
            part_y = (int(dy) - sent_y) if idx == steps - 1 else int(round(int(dy) / steps))
            if part_x or part_y:
                self._mouse_event(0x0001, part_x, part_y)
                sent_x += part_x
                sent_y += part_y
            self._ensure_cursor_inside_game(margin=40)
            if idx < steps - 1:
                time.sleep(0.003)

    def _mouse_wheel_raw(self, delta: int) -> None:
        self._guard_focus()
        self._mouse_event(0x0800, 0, 0, int(delta) & 0xFFFFFFFF)

    def _click_norm_raw(self, x: float, y: float, button: str, hold: float | None) -> None:
        if button not in MOUSE_BUTTONS:
            raise ValueError(f"unknown mouse button {button!r}")
        if not self._target_hwnd:
            raise InputBackendError("前台坐标点击需要先绑定游戏窗口")
        self._guard_focus()
        osx = self._bind()
        screen_x, screen_y = self.normalized_point(x, y)
        for attempt, delay in enumerate((0.02, 0.04, 0.07)):
            self._guard_focus()
            if (screen_x, screen_y) != self.normalized_point(x, y):
                raise InputBackendError("游戏窗口位置发生变化，已取消点击")
            self.mouse_move_abs(screen_x, screen_y)
            time.sleep(delay)
            self._guard_focus()
            if (screen_x, screen_y) != self.normalized_point(x, y):
                raise InputBackendError("游戏窗口位置发生变化，已取消点击")
            try:
                osx.verify_cursor(self._target_hwnd, screen_x, screen_y)
                break
            except _CursorDrift:
                if attempt == 2:
                    raise
        self.click(button, hold=hold)

    def normalized_point(self, x: float, y: float) -> tuple[int, int]:
        left, top, width, height = self._bind().client_geometry(self._target_hwnd)
        cx, cy = self._content_point(x, y, width, height)
        return left + cx, top + cy

    def _mouse_move_abs_raw(self, x: int, y: int) -> None:
        self._guard_focus()
        osx = self._bind()
        vx = osx.user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = osx.user32.GetSystemMetrics(77)
        vw = max(1, osx.user32.GetSystemMetrics(78))
        vh = max(1, osx.user32.GetSystemMetrics(79))
        nx = int(round((x - vx) * 65535 / max(1, vw - 1)))
        ny = int(round((y - vy) * 65535 / max(1, vh - 1)))
        # MOUSEEVENTF_VIRTUALDESK (0x4000) is REQUIRED whenever normalizing by SM_CXVIRTUALSCREEN,
        # otherwise dual-monitor setups map 0..65535 onto the primary monitor only (shifting X by ~43%!).
        self._mouse_event(0x0001 | 0x8000 | 0x4000, nx, ny)

    def _release_key_raw(self, name: str) -> None:
        if not self._is_foreground():
            self._post_to_target(self.WM_KEYUP, int(self.vk(name)))
            return
        self._key_event(name, self.vk(name), True)

    def _release_button_raw(self, button: str) -> None:
        self._mouse_button_raw(button, False)


# ---------------------------------------------------------------------------
# Window-message (background) backend
# ---------------------------------------------------------------------------
class BackgroundInputBackend(InputBackend):
    """Posts window messages to a specific HWND without stealing focus.

    Whether the game accepts posted keys/mouse messages is exactly what
    ``tools/bg_probe.py`` measures; this backend never pretends they worked.
    """

    WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0201, 0x0202, 0x0204, 0x0205, 0x0207, 0x0208
    WM_ACTIVATE = 0x0006
    WM_SETFOCUS = 0x0007

    def __init__(self, hwnd: int, keymap: dict[str, int] | None = None, *, send_message: bool = False, **kwargs):
        super().__init__(keymap, **kwargs)
        if not hwnd:
            raise ValueError("BackgroundInputBackend 需要有效的窗口句柄")
        self.hwnd = int(hwnd)
        self.send_message = bool(send_message)
        import ctypes
        from ctypes import wintypes

        self.ct = ctypes
        self.wt = wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self.user32.PostMessageW.restype = wintypes.BOOL
        self.user32.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self.user32.SendMessageW.restype = wintypes.LPARAM
        self.user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        self.user32.GetClientRect.restype = wintypes.BOOL
        self.user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        self.user32.MapVirtualKeyW.restype = wintypes.UINT
        rect = wintypes.RECT()
        if self.user32.GetClientRect(self.hwnd, ctypes.byref(rect)):
            self._mouse_pos = [max(1, rect.right) // 2, max(1, rect.bottom) // 2]
            self._client_size = (max(1, rect.right), max(1, rect.bottom))
        else:
            self._mouse_pos = [0, 0]
            self._client_size = (1, 1)

    def set_target_hwnd(self, hwnd: int | None) -> None:
        super().set_target_hwnd(hwnd)
        if hwnd:
            self.hwnd = int(hwnd)
            rect = self.wt.RECT()
            if self.user32.GetClientRect(self.hwnd, self.ct.byref(rect)):
                self._client_size = (max(1, rect.right), max(1, rect.bottom))

    def _send(self, msg: int, wparam: int, lparam: int) -> None:
        self._ensure_open()
        if self.send_message:
            self.user32.SendMessageW(self.hwnd, msg, wparam, lparam)
        elif not self.user32.PostMessageW(self.hwnd, msg, wparam, lparam):
            raise InputBackendError(f"PostMessage 失败 msg=0x{msg:04x} error={self.ct.get_last_error()}")

    def _key_lparam(self, vk: int, up: bool) -> int:
        scan = int(self.user32.MapVirtualKeyW(vk, 0)) if hasattr(self.user32, "MapVirtualKeyW") else 0
        lparam = 1 | ((scan & 0xFF) << 16)
        if up:
            lparam |= (1 << 30) | (1 << 31)
        return lparam

    def _key_down_raw(self, name: str, vk: int) -> None:
        self._send(self.WM_KEYDOWN, vk, self._key_lparam(vk, False))

    def _key_up_raw(self, name: str, vk: int) -> None:
        self._send(self.WM_KEYUP, vk, self._key_lparam(vk, True))

    def _mouse_button_raw(self, button: str, down: bool) -> None:
        x, y = self._mouse_pos
        lparam = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        msg = {
            ("left", True): self.WM_LBUTTONDOWN, ("left", False): self.WM_LBUTTONUP,
            ("right", True): self.WM_RBUTTONDOWN, ("right", False): self.WM_RBUTTONUP,
            ("middle", True): self.WM_MBUTTONDOWN, ("middle", False): self.WM_MBUTTONUP,
        }[(button, down)]
        wparam = {"left": 0x0001, "right": 0x0002, "middle": 0x0010}[button] if down else 0
        self._send(msg, wparam, lparam)

    def _mouse_move_rel_raw(self, dx: int, dy: int) -> None:
        # Window-message games only see client coordinates; accumulate from center.
        self._mouse_pos[0] = max(0, min(self._client_size[0] - 1, self._mouse_pos[0] + dx))
        self._mouse_pos[1] = max(0, min(self._client_size[1] - 1, self._mouse_pos[1] + dy))
        x, y = self._mouse_pos
        self._send(self.WM_MOUSEMOVE, 0, ((y & 0xFFFF) << 16) | (x & 0xFFFF))

    def _mouse_move_abs_raw(self, x: int, y: int) -> None:
        self._mouse_pos = [max(0, min(self._client_size[0] - 1, x)), max(0, min(self._client_size[1] - 1, y))]
        px, py = self._mouse_pos
        self._send(self.WM_MOUSEMOVE, 0, ((py & 0xFFFF) << 16) | (px & 0xFFFF))

    def _click_norm_raw(self, x: float, y: float, button: str, hold: float | None) -> None:
        if button not in MOUSE_BUTTONS:
            raise ValueError(f"unknown mouse button {button!r}")
        px, py = self.normalized_point(x, y)
        self.mouse_move_abs(px, py)
        self.click(button, hold=hold)

    def normalized_point(self, x: float, y: float) -> tuple[int, int]:
        rect = self.wt.RECT()
        if not self.user32.GetClientRect(self.hwnd, self.ct.byref(rect)) or min(rect.right, rect.bottom) <= 0:
            raise InputBackendError("无法确认游戏客户区，已取消操作")
        self._client_size = rect.right, rect.bottom
        return self._content_point(x, y, *self._client_size)

    def _release_key_raw(self, name: str) -> None:
        self._send(self.WM_KEYUP, self.vk(name), self._key_lparam(self.vk(name), True))

    def _release_button_raw(self, button: str) -> None:
        self._mouse_button_raw(button, False)
