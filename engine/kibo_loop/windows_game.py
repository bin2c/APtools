"""Capture the foreground game and send ordinary Windows input to it."""

import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import time

from PIL import Image, ImageGrab

from loop import FocusInterrupted, PauseRequested, RunStopped


USER = ct.WinDLL("user32", use_last_error=True)
KERNEL = ct.WinDLL("kernel32", use_last_error=True)
ADVAPI = ct.WinDLL("advapi32", use_last_error=True)
GAME_NAMES = {"azurpromilia.exe", "azurpromiliajp.exe", "azurpromiliatw.exe", "azurpromilia_win64.exe"}

KEYS = {"ESC": 0x1B, "SPACE": 0x20, "ENTER": 0x0D, "TAB": 0x09}
VK_F8 = 0x77
WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000
PM_REMOVE = 0x0001


class Mouse(ct.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("data", wt.DWORD),
                ("flags", wt.DWORD), ("time", wt.DWORD), ("extra", ct.c_size_t)]


class Key(ct.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ct.c_size_t)]


class EventData(ct.Union):
    _fields_ = [("mouse", Mouse), ("key", Key)]


class Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("data", EventData)]


USER.GetForegroundWindow.restype = wt.HWND
USER.IsWindow.argtypes = [wt.HWND]
USER.IsWindowVisible.argtypes = [wt.HWND]
USER.SetForegroundWindow.argtypes = [wt.HWND]
ENUM_WINDOWS = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
USER.EnumWindows.argtypes = [ENUM_WINDOWS, wt.LPARAM]
USER.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
USER.GetClientRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
USER.ClientToScreen.argtypes = [wt.HWND, ct.POINTER(wt.POINT)]
USER.GetAsyncKeyState.argtypes = [ct.c_int]
USER.GetAsyncKeyState.restype = ct.c_short
USER.RegisterHotKey.argtypes = [wt.HWND, ct.c_int, wt.UINT, wt.UINT]
USER.UnregisterHotKey.argtypes = [wt.HWND, ct.c_int]
USER.PeekMessageW.argtypes = [ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
USER.GetSystemMetrics.argtypes = [ct.c_int]
USER.GetSystemMetrics.restype = ct.c_int
USER.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
USER.MapVirtualKeyW.restype = wt.UINT
USER.SendInput.argtypes = [wt.UINT, ct.POINTER(Input), ct.c_int]
USER.SendInput.restype = wt.UINT
USER.SetProcessDpiAwarenessContext.argtypes = [ct.c_void_p]
KERNEL.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
KERNEL.OpenProcess.restype = wt.HANDLE
KERNEL.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                             ct.POINTER(wt.DWORD)]
KERNEL.CloseHandle.argtypes = [wt.HANDLE]
ADVAPI.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)]
ADVAPI.GetTokenInformation.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, ct.POINTER(wt.DWORD)]
ADVAPI.GetSidSubAuthorityCount.argtypes = [wt.LPVOID]
ADVAPI.GetSidSubAuthorityCount.restype = ct.POINTER(ct.c_ubyte)
ADVAPI.GetSidSubAuthority.argtypes = [wt.LPVOID, wt.DWORD]
ADVAPI.GetSidSubAuthority.restype = ct.POINTER(wt.DWORD)


def window_process(window):
    pid = wt.DWORD()
    USER.GetWindowThreadProcessId(window, ct.byref(pid))
    return pid.value


def process_name(pid):
    process = KERNEL.OpenProcess(0x1000, False, pid)
    if not process:
        return ""
    try:
        filename = ct.create_unicode_buffer(1024)
        size = wt.DWORD(len(filename))
        if KERNEL.QueryFullProcessImageNameW(process, 0, filename, ct.byref(size)):
            return Path(filename.value).name.lower()
        return ""
    finally:
        KERNEL.CloseHandle(process)


def integrity_level(pid):
    process = KERNEL.OpenProcess(0x1000, False, pid)
    if not process:
        return None
    token = wt.HANDLE()
    try:
        if not ADVAPI.OpenProcessToken(process, 0x0008, ct.byref(token)):
            return None
        size = wt.DWORD()
        ADVAPI.GetTokenInformation(token, 25, None, 0, ct.byref(size))
        if not size.value:
            return None
        data = ct.create_string_buffer(size.value)
        if not ADVAPI.GetTokenInformation(token, 25, data, size, ct.byref(size)):
            return None
        sid = ct.c_void_p.from_buffer(data).value
        count = ADVAPI.GetSidSubAuthorityCount(sid)[0]
        return ADVAPI.GetSidSubAuthority(sid, count - 1)[0]
    finally:
        if token:
            KERNEL.CloseHandle(token)
        KERNEL.CloseHandle(process)


def check_pause(cancelled):
    if (cancelled is not None and cancelled.is_set()) or (not os.getenv("APTOOLS_MANAGED_HOTKEY") and USER.GetAsyncKeyState(0x7B) & 0x8000):
        raise PauseRequested("已手动暂停")


def watch_f8(shutdown, on_press, report):
    hotkey = 1
    if not USER.RegisterHotKey(None, hotkey, MOD_NOREPEAT, VK_F8):
        report("F8 快捷键注册失败，可继续使用窗口按钮或 F12")
        return

    message = wt.MSG()
    try:
        while not shutdown.wait(0.03):
            if USER.PeekMessageW(ct.byref(message), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE):
                if message.wParam == hotkey:
                    on_press()
    finally:
        USER.UnregisterHotKey(None, hotkey)


def wait_for_game(timeout=20, cancelled=None):
    deadline = None if timeout is None else time.monotonic() + timeout
    while deadline is None or time.monotonic() < deadline:
        check_pause(cancelled)
        window = USER.GetForegroundWindow()
        if process_name(window_process(window)) in GAME_NAMES:
            return window
        time.sleep(0.10)
    raise RunStopped("20 秒内没有切回《蓝色星原：旅谣》")


def focus_single_game():
    windows = []

    @ENUM_WINDOWS
    def visit(window, _parameter):
        if USER.IsWindowVisible(window) and process_name(window_process(window)) in GAME_NAMES:
            windows.append(window)
        return True

    USER.EnumWindows(visit, 0)
    return len(windows) == 1 and bool(USER.SetForegroundWindow(windows[0]))


class Desktop:
    def __init__(self, size, window=None, cancelled=None, *, allow_any_window=False):
        self.window = window or USER.GetForegroundWindow()
        self.pid = window_process(self.window)
        self.size = tuple(size)
        self.last_capture = None
        self.cancelled = cancelled
        if not allow_any_window and process_name(self.pid) not in GAME_NAMES:
            raise RunStopped("前台窗口不是《蓝色星原：旅谣》")
        self.script_integrity = integrity_level(os.getpid())
        self.game_integrity = integrity_level(self.pid)
        if (self.script_integrity is not None and self.game_integrity is not None and
                self.script_integrity < self.game_integrity):
            raise RunStopped("游戏权限高于工具，Windows 会拦截输入。请退出工具，右键程序选择『以管理员身份运行』")

    def bounds(self):
        check_pause(self.cancelled)
        if not USER.IsWindow(self.window) or window_process(self.window) != self.pid:
            raise RunStopped("游戏窗口已关闭，请打开游戏再继续")
        if USER.GetForegroundWindow() != self.window:
            raise FocusInterrupted("游戏窗口已切到后台")
        rect = wt.RECT()
        origin = wt.POINT()
        if not (USER.GetClientRect(self.window, ct.byref(rect)) and
                USER.ClientToScreen(self.window, ct.byref(origin))):
            raise RunStopped("无法定位游戏窗口")
        if min(rect.right, rect.bottom) <= 0:
            raise RunStopped("游戏窗口不可见")
        return origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom

    def wait_until_foreground(self):
        while True:
            try:
                return self.bounds()
            except FocusInterrupted:
                time.sleep(0.15)

    def capture(self):
        import sys
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        from game_view import GameView
        import numpy as np
        self.last_capture = None
        deadline = time.monotonic() + 3
        while True:
            bounds = self.bounds()
            frame = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
            self.check_bounds(bounds)
            try:
                view = GameView.detect(np.asarray(frame))
                break
            except RuntimeError as exc:
                if time.monotonic() >= deadline:
                    raise RunStopped(str(exc)) from exc
                self.pause(.15)
        if (view.width, view.height) != frame.size:
            frame = frame.crop((view.left, view.top, view.left + view.width, view.top + view.height))
        if frame.size != self.size:
            frame = frame.resize(self.size, Image.Resampling.BICUBIC)
        self.last_capture = bounds, view
        return frame

    def check_bounds(self, previous):
        if self.bounds() != previous:
            raise FocusInterrupted("游戏窗口位置或尺寸已变化")

    @staticmethod
    def send(event):
        ct.set_last_error(0)
        if USER.SendInput(1, ct.byref(event), ct.sizeof(Input)) != 1:
            status = ct.get_last_error()
            message = f"Windows 未接受本次输入（错误 {status}）" if status else "Windows 未接受本次输入"
            raise RunStopped(message)

    def pause(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.bounds()
            time.sleep(min(0.035, max(0, deadline - time.monotonic())))

    def key(self, name, duration=0.08):
        if name in KEYS:
            code = KEYS[name]
        elif len(name) == 1 and name in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
            code = ord(name)
        else:
            raise ValueError(f"不支持的按键 {name}")
        scan = USER.MapVirtualKeyW(code, 0)
        if not scan:
            raise RunStopped(f"找不到 {name} 的扫描码")
        self.bounds()
        self.send(Input(1, EventData(key=Key(0, scan, 8, 0, 0))))
        try:
            self.pause(duration)
        finally:
            self.send(Input(1, EventData(key=Key(0, scan, 10, 0, 0))))

    def click(self, x, y):
        bounds = self.move(x, y)
        self.pause(0.06)
        self.check_bounds(bounds)
        self.mouse(2)
        try:
            self.pause(0.065)
        finally:
            self.mouse(4)

    def move(self, x, y):
        if not (0 <= x < self.size[0] and 0 <= y < self.size[1]):
            raise ValueError("点击位置位于游戏窗口外")
        bounds = self.bounds()
        if self.last_capture is None or self.last_capture[0] != bounds:
            raise FocusInterrupted("窗口变化，需重新识别画面后再点击")
        view = self.last_capture[1]
        left, top = bounds[0]+view.left, bounds[1]+view.top
        right, bottom = left+view.width, top+view.height
        width, height = self.size
        x = left + x * (right - left) // width
        y = top + y * (bottom - top) // height
        offset_x, offset_y, width, height = (USER.GetSystemMetrics(index) for index in (76, 77, 78, 79))
        if not (offset_x <= x < offset_x + width and offset_y <= y < offset_y + height):
            raise RunStopped("游戏按钮在当前可操作屏幕范围外")
        absolute_x = ((x - offset_x) * 65536 + width // 2) // width
        absolute_y = ((y - offset_y) * 65536 + height // 2) // height
        self.send(Input(0, EventData(mouse=Mouse(absolute_x, absolute_y, 0, 0xC001, 0, 0))))
        return bounds

    def mouse(self, flag, data=0):
        self.send(Input(0, EventData(mouse=Mouse(0, 0, data & 0xffffffff, flag, 0, 0))))

    def scroll(self, x, y, ticks):
        bounds = self.move(x, y)
        self.check_bounds(bounds)
        self.mouse(0x0800, ticks * 120)

