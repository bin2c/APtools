#!/usr/bin/env python3
"""《蓝色星原》后台兼容性实机探针（无注入 / 不改系统文件 / 默认不按键）。

输出结构化 JSON 诊断报告：Windows 版本与家庭版/专业版、分辨率与缩放、虚拟
显示器（IDD）、WGC 在遮挡/失焦/副屏时的刷新与实际 FPS、失焦下窗口消息输入
响应，以及 Win32 独立桌面（CreateDesktopW）上启动游戏时的渲染与 3D 转向可行性。

常用：
    python tools/bg_probe.py --json-out bg_probe_report.json
    python tools/bg_probe.py --seconds 3 --occlude --move-window
    python tools/bg_probe.py --input                    # 会向游戏窗口发送短促按键/鼠标消息
    python tools/bg_probe.py --exe "D:\\...\\AzurPromilia.exe" --switch-desktop
"""

from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as wt
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
import time
import traceback

PROBE_VERSION = "0.1.0"
GAME_EXES = ("azurpromilia.exe", "azurpromilia_win64.exe", "azurpromilia-win64-shipping.exe")
VK = {"W": 0x57, "A": 0x41, "S": 0x53, "D": 0x44, "Q": 0x51, "E": 0x45, "R": 0x52, "F": 0x46, "M": 0x4D}
USER32 = ct.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True) if sys.platform == "win32" else None
GDI32 = ct.WinDLL("gdi32", use_last_error=True) if sys.platform == "win32" else None
SHELL32 = ct.WinDLL("shell32", use_last_error=True) if sys.platform == "win32" else None
NTDLL = ct.WinDLL("ntdll", use_last_error=True) if sys.platform == "win32" else None


def _bind():
    if sys.platform != "win32":
        return
    try:
        ct.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            USER32.SetProcessDPIAware()
        except Exception:
            pass
    ULONG_PTR = ct.c_size_t
    USER32.EnumWindows.argtypes = (ct.c_void_p, wt.LPARAM)
    USER32.EnumWindows.restype = wt.BOOL
    USER32.IsWindowVisible.argtypes = (wt.HWND,)
    USER32.IsWindowVisible.restype = wt.BOOL
    USER32.IsIconic.argtypes = (wt.HWND,)
    USER32.IsIconic.restype = wt.BOOL
    USER32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)
    USER32.GetWindowTextW.restype = ct.c_int
    USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
    USER32.GetWindowThreadProcessId.restype = wt.DWORD
    USER32.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
    USER32.GetWindowRect.restype = wt.BOOL
    USER32.GetForegroundWindow.restype = wt.HWND
    USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
    USER32.GetClientRect.restype = wt.BOOL
    USER32.SetForegroundWindow.argtypes = (wt.HWND,)
    USER32.SetForegroundWindow.restype = wt.BOOL
    USER32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)
    USER32.SetWindowPos.restype = wt.BOOL
    USER32.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    USER32.PostMessageW.restype = wt.BOOL
    USER32.SendMessageTimeoutW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ct.POINTER(ULONG_PTR))
    USER32.SendMessageTimeoutW.restype = wt.LPARAM
    USER32.MapVirtualKeyW.argtypes = (wt.UINT, wt.UINT)
    USER32.MapVirtualKeyW.restype = wt.UINT
    USER32.GetSystemMetrics.argtypes = (ct.c_int,)
    USER32.GetSystemMetrics.restype = ct.c_int
    USER32.GetDpiForSystem.restype = wt.UINT
    KERNEL32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    KERNEL32.OpenProcess.restype = wt.HANDLE
    KERNEL32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
    KERNEL32.QueryFullProcessImageNameW.restype = wt.BOOL
    KERNEL32.CloseHandle.argtypes = (wt.HANDLE,)
    KERNEL32.CloseHandle.restype = wt.BOOL
    KERNEL32.GetCurrentProcessId.restype = wt.DWORD
    KERNEL32.GetCurrentThreadId.restype = wt.DWORD
    KERNEL32.GetCurrentThread.restype = wt.HANDLE
    KERNEL32.TerminateProcess.argtypes = (wt.HANDLE, wt.UINT)
    KERNEL32.TerminateProcess.restype = wt.BOOL
    KERNEL32.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
    KERNEL32.WaitForSingleObject.restype = wt.DWORD
    KERNEL32.CreateProcessW.argtypes = (wt.LPCWSTR, wt.LPWSTR, ct.c_void_p, ct.c_void_p, wt.BOOL, wt.DWORD, ct.c_void_p, wt.LPCWSTR, ct.c_void_p, ct.c_void_p)
    KERNEL32.CreateProcessW.restype = wt.BOOL
    KERNEL32.ProcessIdToSessionId.argtypes = (wt.DWORD, ct.POINTER(wt.DWORD))
    KERNEL32.ProcessIdToSessionId.restype = wt.BOOL
    USER32.CreateDesktopW.argtypes = (wt.LPCWSTR, wt.LPCWSTR, ct.c_void_p, wt.DWORD, wt.DWORD, ct.c_void_p)
    USER32.CreateDesktopW.restype = wt.HANDLE
    USER32.CloseDesktop.argtypes = (wt.HANDLE,)
    USER32.CloseDesktop.restype = wt.BOOL
    USER32.EnumDesktopWindows.argtypes = (wt.HANDLE, ct.c_void_p, wt.LPARAM)
    USER32.EnumDesktopWindows.restype = wt.BOOL
    USER32.SwitchDesktop.argtypes = (wt.HANDLE,)
    USER32.SwitchDesktop.restype = wt.BOOL
    USER32.OpenInputDesktop.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    USER32.OpenInputDesktop.restype = wt.HANDLE
    USER32.GetThreadDesktop.argtypes = (wt.DWORD,)
    USER32.GetThreadDesktop.restype = wt.HANDLE
    USER32.SendInput.argtypes = (wt.UINT, ct.c_void_p, ct.c_int)
    USER32.SendInput.restype = wt.UINT


class MOUSEINPUT(ct.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ct.c_size_t)]


class KEYBDINPUT(ct.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ct.c_size_t)]


class INPUTUNION(ct.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ct.Structure):
    _fields_ = [("type", wt.DWORD), ("u", INPUTUNION)]


class STARTUPINFOW(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD), ("lpReserved2", ct.c_void_p),
                ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE)]


class PROCESS_INFORMATION(ct.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


RECT = wt.RECT


class MONITORINFOEXW(ct.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]


def _exe_for_pid(pid: int) -> str:
    handle = KERNEL32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        buf = ct.create_unicode_buffer(512)
        size = wt.DWORD(len(buf))
        if KERNEL32.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
            return buf.value
        return ""
    finally:
        KERNEL32.CloseHandle(handle)


def list_windows() -> list[dict]:
    windows: list[dict] = []

    @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _lparam):
        if not USER32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD(0)
        USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        title_buf = ct.create_unicode_buffer(256)
        USER32.GetWindowTextW(hwnd, title_buf, 256)
        rect = RECT()
        USER32.GetWindowRect(hwnd, ct.byref(rect))
        exe = _exe_for_pid(pid.value) if pid.value else ""
        windows.append({"hwnd": int(hwnd), "title": title_buf.value, "pid": int(pid.value), "exe": exe,
                        "rect": [rect.left, rect.top, rect.right, rect.bottom], "minimized": bool(USER32.IsIconic(hwnd))})
        return True

    USER32.EnumWindows(callback, 0)
    return windows


def find_game_window(explicit_hwnd: int = 0) -> dict | None:
    windows = list_windows()
    if explicit_hwnd:
        for item in windows:
            if item["hwnd"] == explicit_hwnd:
                return item
        return {"hwnd": explicit_hwnd, "title": "", "pid": 0, "exe": "", "rect": [0, 0, 0, 0], "minimized": bool(USER32.IsIconic(explicit_hwnd))}
    for item in windows:
        if Path(item["exe"]).name.lower() in GAME_EXES:
            return item
    return None


def system_info() -> dict:
    info: dict = {"platform": sys.platform}
    if sys.platform != "win32":
        return info
    import winreg

    class OSVERSIONINFOW(ct.Structure):
        _fields_ = [("dwOSVersionInfoSize", wt.DWORD), ("dwMajorVersion", wt.DWORD), ("dwMinorVersion", wt.DWORD),
                    ("dwBuildNumber", wt.DWORD), ("dwPlatformId", wt.DWORD), ("szCSDVersion", wt.WCHAR * 128)]

    version = OSVERSIONINFOW()
    version.dwOSVersionInfoSize = ct.sizeof(OSVERSIONINFOW)
    NTDLL.RtlGetVersion.argtypes = (ct.POINTER(OSVERSIONINFOW),)
    NTDLL.RtlGetVersion.restype = wt.LONG
    major = minor = build = 0
    if NTDLL.RtlGetVersion(ct.byref(version)) == 0:
        major, minor, build = int(version.dwMajorVersion), int(version.dwMinorVersion), int(version.dwBuildNumber)
    reg: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            for name in ("ProductName", "EditionID", "DisplayVersion", "CurrentBuildNumber", "UBR", "CurrentMajorVersionNumber"):
                try:
                    value, _kind = winreg.QueryValueEx(key, name)
                    reg[name] = str(value)
                except OSError:
                    pass
    except OSError:
        pass
    try:
        build = build or int(reg.get("CurrentBuildNumber", "0"))
        ubr = int(reg.get("UBR", "0"))
    except ValueError:
        ubr = 0
    edition_id = reg.get("EditionID", "")
    product_name = reg.get("ProductName", "Windows")
    lowered = edition_id.lower()
    if "professional" in lowered or lowered == "pro":
        edition = "Pro"
    elif "core" in lowered or "home" in lowered or "corecountryspecific" in lowered or "corechina" in lowered:
        edition = "Home"
    elif "education" in lowered:
        edition = "Education"
    elif "enterprise" in lowered:
        edition = "Enterprise"
    else:
        edition = edition_id or "Unknown"
    windows11 = build >= 22000
    width, height = USER32.GetSystemMetrics(0), USER32.GetSystemMetrics(1)
    try:
        dpi = int(USER32.GetDpiForSystem()) or 96
    except Exception:
        dpi = 96
    scale = round(dpi / 96.0, 3)
    monitors: list[dict] = []
    MONITORENUMPROC = ct.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ct.POINTER(RECT), wt.LPARAM)
    USER32.EnumDisplayMonitors.argtypes = (wt.HDC, ct.c_void_p, MONITORENUMPROC, wt.LPARAM)
    USER32.EnumDisplayMonitors.restype = wt.BOOL
    USER32.GetMonitorInfoW.argtypes = (wt.HMONITOR, ct.c_void_p)
    USER32.GetMonitorInfoW.restype = wt.BOOL

    @MONITORENUMPROC
    def monitor_cb(hmonitor, _hdc, _rect, _lparam):
        mi = MONITORINFOEXW()
        mi.cbSize = ct.sizeof(MONITORINFOEXW)
        if USER32.GetMonitorInfoW(hmonitor, ct.byref(mi)):
            monitors.append({"device": mi.szDevice, "primary": bool(mi.dwFlags & 1),
                             "rect": [mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom],
                             "work": [mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom]})
        return True

    try:
        USER32.EnumDisplayMonitors(None, None, monitor_cb, 0)
    except Exception:
        pass

    class DISPLAY_DEVICEW(ct.Structure):
        _fields_ = [("cb", wt.DWORD), ("DeviceName", wt.WCHAR * 32), ("DeviceString", wt.WCHAR * 128),
                    ("StateFlags", wt.DWORD), ("DeviceID", wt.WCHAR * 128), ("DeviceKey", wt.WCHAR * 128)]

    USER32.EnumDisplayDevicesW.argtypes = (wt.LPCWSTR, wt.DWORD, ct.POINTER(DISPLAY_DEVICEW), wt.DWORD)
    USER32.EnumDisplayDevicesW.restype = wt.BOOL
    devices: list[dict] = []
    virtual_markers = ("idd", "virtual", "indirect", "parsec", "spacedesk", "usbmmidd", "luminoncore", "meta", "vdd", "displaylink")
    index = 0
    while True:
        device = DISPLAY_DEVICEW()
        device.cb = ct.sizeof(DISPLAY_DEVICEW)
        if not USER32.EnumDisplayDevicesW(None, index, ct.byref(device), 0):
            break
        text = f"{device.DeviceString} {device.DeviceID}".lower()
        attached = bool(device.StateFlags & 0x1)
        is_virtual = attached and any(marker in text for marker in virtual_markers) and "root" not in device.DeviceID.lower()
        devices.append({"name": device.DeviceName, "description": device.DeviceString, "deviceId": device.DeviceID,
                        "attached": attached, "virtual": bool(is_virtual)})
        index += 1
        if index > 32:
            break
    virtual_devices = [d for d in devices if d["virtual"]]
    try:
        is_admin = bool(SHELL32.IsUserAnAdmin())
    except Exception:
        is_admin = False
    session_id = wt.DWORD(0)
    KERNEL32.ProcessIdToSessionId(KERNEL32.GetCurrentProcessId(), ct.byref(session_id))
    info.update({
        "windows": {"major": major, "minor": minor, "build": build, "ubr": ubr, "windows11": windows11,
                    "productName": product_name, "editionId": edition_id, "edition": edition,
                    "editionLabel": ("Windows 11 " if windows11 else "Windows 10 ") + {"Home": "家庭版", "Pro": "专业版"}.get(edition, edition),
                    "displayVersion": reg.get("DisplayVersion", "")},
        "resolution": {"width": width, "height": height, "dpi": dpi, "scale": scale,
                       "logicalWidth": round(width * 96 / dpi), "logicalHeight": round(height * 96 / dpi),
                       "virtualScreen": [USER32.GetSystemMetrics(76), USER32.GetSystemMetrics(77), USER32.GetSystemMetrics(78), USER32.GetSystemMetrics(79)]},
        "monitors": monitors,
        "displayDevices": devices,
        "virtualDisplay": {"detected": bool(virtual_devices), "devices": virtual_devices,
                           "note": "检测到间接显示驱动/虚拟显示器" if virtual_devices else "未检测到 IDD 虚拟显示器"},
        "isAdmin": is_admin,
        "sessionId": int(session_id.value),
        "pid": int(KERNEL32.GetCurrentProcessId()),
    })
    return info


# ---------------------------------------------------------------------------
# WGC capture
# ---------------------------------------------------------------------------
def _frame_fingerprint(bgra: bytes | bytearray | memoryview, width: int, height: int) -> str:
    # Deterministic sparse sample hash; enough to detect refresh/change cheaply.
    import hashlib
    step = max(4, (len(bgra) // 4096 // 4) * 4)
    sample = bytes(bgra[::step])
    return hashlib.blake2b(sample + f"{width}x{height}".encode(), digest_size=8).hexdigest()


def capture_fps(hwnd: int, seconds: float = 3.0, *, pump=None, before_send=None, after_seconds: float = 0.6) -> dict:
    """Measure WGC frames/FPS for one window; optionally run pump/input callbacks."""
    result = {"method": "WGC", "seconds": round(seconds, 2), "frames": 0, "uniqueFrames": 0, "fps": 0.0,
              "refreshed": False, "callbackMsAvg": 0.0, "callbackMsMax": 0.0, "errors": [], "fingerprints": []}
    try:
        from windows_capture import WindowsCapture
    except Exception as exc:
        result["errors"].append(f"windows_capture 不可用: {exc}")
        return result
    stats = {"hashes": [], "times": []}
    try:
        capture = WindowsCapture(window_hwnd=int(hwnd), cursor_capture=False, draw_border=False)

        @capture.event
        def on_frame_arrived(frame, _control):
            started = time.perf_counter()
            raw = frame.frame_buffer
            stats["hashes"].append(_frame_fingerprint(raw, frame.width, frame.height))
            stats["times"].append((time.monotonic(), (time.perf_counter() - started) * 1000.0))

        @capture.event
        def on_closed():
            stats["closed"] = True

        control = capture.start_free_threaded()
    except Exception as exc:
        result["errors"].append(f"WGC 启动失败: {exc}")
        return result
    started = time.monotonic()
    sent = False
    try:
        while True:
            now = time.monotonic()
            if before_send is not None and not sent and now - started >= max(0.2, seconds * 0.4):
                before_send()
                sent = True
            if now - started >= seconds:
                break
            if pump is not None:
                try:
                    pump()
                except Exception:
                    pass
            time.sleep(0.02)
    finally:
        try:
            control.stop()
        except Exception:
            pass
    times = stats["times"]
    hashes = stats["hashes"]
    result["frames"] = len(hashes)
    result["uniqueFrames"] = len(set(hashes))
    elapsed = max(0.001, (times[-1][0] - times[0][0])) if len(times) >= 2 else max(0.001, time.monotonic() - started)
    result["fps"] = round(len(hashes) / elapsed, 2) if len(hashes) >= 2 else 0.0
    result["refreshed"] = bool(result["uniqueFrames"] >= 2)
    if times:
        result["callbackMsAvg"] = round(sum(t[1] for t in times) / len(times), 3)
        result["callbackMsMax"] = round(max(t[1] for t in times), 3)
    result["fingerprints"] = hashes[:400]
    return result


def _input_capture(hwnd: int, action, seconds: float = 1.6) -> dict:
    """Capture WGC frames before/after a single input; report frame diff."""
    try:
        from windows_capture import WindowsCapture
    except Exception as exc:
        return {"error": f"windows_capture 不可用: {exc}", "frames": 0, "frame_changed": False}
    hashes: list[tuple[float, str]] = []
    started = time.monotonic()
    try:
        capture = WindowsCapture(window_hwnd=int(hwnd), cursor_capture=False, draw_border=False)

        @capture.event
        def on_frame_arrived(frame, _control):
            raw = frame.frame_buffer
            hashes.append((time.monotonic() - started, _frame_fingerprint(raw, frame.width, frame.height)))

        @capture.event
        def on_closed():
            return None

        control = capture.start_free_threaded()
    except Exception as exc:
        return {"error": f"WGC 启动失败: {exc}", "frames": 0, "frame_changed": False}
    before_at = max(0.25, seconds * 0.3)
    sent = False
    api_result = None
    try:
        while time.monotonic() - started < seconds:
            elapsed = time.monotonic() - started
            if not sent and elapsed >= before_at:
                try:
                    api_result = action()
                except Exception as exc:
                    api_result = f"error: {exc}"
                sent = True
            time.sleep(0.02)
    finally:
        try:
            control.stop()
        except Exception:
            pass
    before = [h for t, h in hashes if t < before_at]
    after = [h for t, h in hashes if t >= before_at + 0.05]
    changed = bool(before and after and any(h not in set(before) for h in after))
    return {"frames": len(hashes), "beforeFrames": len(before), "afterFrames": len(after),
            "frame_changed": changed, "apiReturn": api_result}


# ---------------------------------------------------------------------------
# Input tests
# ---------------------------------------------------------------------------
def _send_message(hwnd: int, msg: int, wparam: int, lparam: int, timeout_ms: int = 120):
    out = ct.c_size_t(0)
    ok = USER32.SendMessageTimeoutW(hwnd, msg, wparam, lparam, 0x0002 | 0x0001, int(timeout_ms), ct.byref(out))
    return {"ok": bool(ok), "result": int(out.value), "error": 0 if ok else int(ct.get_last_error())}


def _post(hwnd: int, msg: int, wparam: int, lparam: int) -> dict:
    ok = USER32.PostMessageW(hwnd, msg, wparam, lparam)
    return {"ok": bool(ok), "error": 0 if ok else int(ct.get_last_error())}


def _scan_lparam(vk: int, up: bool = False) -> int:
    scan = int(USER32.MapVirtualKeyW(vk, 0))
    lparam = 1 | ((scan & 0xFF) << 16)
    if up:
        lparam |= (1 << 30) | (1 << 31)
    return lparam


def run_input_tests(hwnd: int, seconds_per_action: float = 0.9) -> dict:
    foreground = int(USER32.GetForegroundWindow() or 0)
    results: list[dict] = []
    rect = RECT()
    USER32.GetClientRect(hwnd, ct.byref(rect))
    cx, cy = max(1, rect.right) // 2, max(1, rect.bottom) // 2

    def release_keys():
        for vk in set(VK.values()):
            USER32.PostMessageW(hwnd, 0x0101, vk, _scan_lparam(vk, True))

    def key_action(vk: int, use_send: bool):
        def action():
            down = (0x0100, vk, _scan_lparam(vk, False))
            up = (0x0101, vk, _scan_lparam(vk, True))
            if use_send:
                r1 = _send_message(hwnd, *down)
                time.sleep(0.05)
                r2 = _send_message(hwnd, *up)
                return {"down": r1, "up": r2}
            r1 = _post(hwnd, *down)
            time.sleep(0.05)
            r2 = _post(hwnd, *up)
            return {"down": r1, "up": r2}
        return action

    def mouse_action(kind: str, use_send: bool):
        def action():
            if kind == "click":
                lp = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
                move = (0x0200, 0, lp)
                down = (0x0201, 0x0001, lp)
                up = (0x0202, 0, lp)
            else:
                lp1 = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
                lp2 = (((cy + 24) & 0xFFFF) << 16) | ((cx + 60) & 0xFFFF)
                move, down, up = (0x0200, 0, lp1), (0x0200, 0, lp2), None
            if use_send:
                out = {"move": _send_message(hwnd, *move)}
                if down:
                    out["down"] = _send_message(hwnd, *down)
                if up:
                    time.sleep(0.05)
                    out["up"] = _send_message(hwnd, *up)
                return out
            out = {"move": _post(hwnd, *move)}
            if down:
                out["down"] = _post(hwnd, *down)
            if up:
                time.sleep(0.05)
                out["up"] = _post(hwnd, *up)
            return out
        return action

    for method, use_send in (("PostMessage", False), ("SendMessage", True)):
        for name, vk in VK.items():
            try:
                res = _input_capture(hwnd, key_action(vk, use_send), seconds=seconds_per_action)
                results.append({"kind": "key", "key": name, "method": method, **res})
            finally:
                release_keys()
        for kind in ("click", "move"):
            try:
                res = _input_capture(hwnd, mouse_action(kind, use_send), seconds=seconds_per_action)
                results.append({"kind": f"mouse_{kind}", "method": method, **res})
            except Exception as exc:
                results.append({"kind": f"mouse_{kind}", "method": method, "error": str(exc), "frame_changed": False})
    key_results = [r for r in results if r.get("kind") == "key"]
    mouse_results = [r for r in results if r.get("kind", "").startswith("mouse")]
    return {
        "enabled": True,
        "hwnd": hwnd,
        "gameWasForeground": foreground == hwnd,
        "foregroundAtStart": foreground,
        "results": results,
        "summary": {
            "keyResponses": sum(1 for r in key_results if r.get("frame_changed")),
            "keyTests": len(key_results),
            "mouseResponses": sum(1 for r in mouse_results if r.get("frame_changed")),
            "mouseTests": len(mouse_results),
            "postMessageResponded": any(r.get("frame_changed") for r in results if r.get("method") == "PostMessage"),
            "sendMessageResponded": any(r.get("frame_changed") for r in results if r.get("method") == "SendMessage"),
            "note": "frame_changed 仅表示画面随输入发生变化；WASD 位移、镜头转动等需结合人工观察或后续回放确认",
        },
    }


# ---------------------------------------------------------------------------
# Isolated desktop
# ---------------------------------------------------------------------------
def _desktop_windows(hdesk):
    windows = []

    @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _lparam):
        rect = RECT()
        USER32.GetWindowRect(hwnd, ct.byref(rect))
        title = ct.create_unicode_buffer(256)
        USER32.GetWindowTextW(hwnd, title, 256)
        windows.append({"hwnd": int(hwnd), "title": title.value, "visible": bool(USER32.IsWindowVisible(hwnd)),
                        "rect": [rect.left, rect.top, rect.right, rect.bottom]})
        return True

    try:
        USER32.EnumDesktopWindows(hdesk, callback, 0)
    except Exception:
        pass
    return windows


def run_isolated_desktop_test(*, exe: str = "", args: str = "", seconds: float = 3.0, launch_timeout: float = 20.0,
                              switch_desktop: bool = False, sendinput_probe: bool = False) -> dict:
    report: dict = {"api": "CreateDesktopW", "desktopCreated": False, "launched": False, "windowFound": False,
                    "pid": None, "render": None, "input": None, "cleanupOk": None, "errors": []}
    name = f"APtoolsProbe_{int(time.time())}"
    hdesk = USER32.CreateDesktopW(name, None, None, 0, 0x10000000, None)  # GENERIC_ALL
    if not hdesk:
        report["errors"].append({"stage": "CreateDesktopW", "code": int(ct.get_last_error())})
        return report
    report["desktopCreated"] = True
    report["desktopName"] = name
    proc_info = PROCESS_INFORMATION()
    process_handle = None
    switched = False
    original_input = None
    try:
        if not exe:
            report["launchSkipped"] = "未提供 --exe 游戏路径；已完成独立桌面创建/销毁自测"
            return report
        if not Path(exe).is_file():
            report["errors"].append({"stage": "exe", "message": f"文件不存在: {exe}"})
            return report
        si = STARTUPINFOW()
        si.cb = ct.sizeof(STARTUPINFOW)
        si.lpDesktop = name
        cmdline = ct.create_unicode_buffer(f'"{exe}" {args}'.strip())
        cwd = str(Path(exe).parent)
        started = time.monotonic()
        ok = KERNEL32.CreateProcessW(exe, cmdline, None, None, False, 0, None, cwd, ct.byref(si), ct.byref(proc_info))
        if not ok:
            report["errors"].append({"stage": "CreateProcessW", "code": int(ct.get_last_error())})
            return report
        process_handle = proc_info.hProcess
        report["launched"] = True
        report["pid"] = int(proc_info.dwProcessId)
        target = None
        while time.monotonic() - started < launch_timeout:
            windows = [w for w in _desktop_windows(hdesk) if w["visible"]]
            if windows:
                target = max(windows, key=lambda w: max(0, w["rect"][2] - w["rect"][0]) * max(0, w["rect"][3] - w["rect"][1]))
                break
            if KERNEL32.WaitForSingleObject(proc_info.hProcess, 0) == 0:
                report["errors"].append({"stage": "process_exit", "message": "进程在创建窗口前已退出"})
                break
            time.sleep(0.25)
        if target is None:
            report["errors"].append({"stage": "window", "message": f"{launch_timeout:.0f} 秒内未发现该桌面上的窗口"})
            return report
        report["windowFound"] = True
        report["window"] = target
        hwnd = target["hwnd"]
        # Rendering while the isolated desktop is not the active input desktop.
        report["render"] = capture_fps(hwnd, seconds=seconds)
        input_report: dict = {"whileDesktopHidden": {}, "foreground": {}}
        if sendinput_probe:
            input_report["whileDesktopHidden"]["postMessage"] = _input_capture(hwnd, lambda: _post(hwnd, 0x0100, VK["W"], _scan_lparam(VK["W"])), seconds=1.2)
            USER32.PostMessageW(hwnd, 0x0101, VK["W"], _scan_lparam(VK["W"], True))
        if switch_desktop:
            original_input = USER32.OpenInputDesktop(0, False, 0x0100)
            if not original_input:
                original_input = USER32.GetThreadDesktop(KERNEL32.GetCurrentThreadId())
            if USER32.SwitchDesktop(hdesk):
                switched = True
                time.sleep(0.4)
                def send_rel():
                    inp = INPUT(0, INPUTUNION(mi=MOUSEINPUT(60, 0, 0, 0x0001, 0, 0)))
                    sent = USER32.SendInput(1, ct.byref(inp), ct.sizeof(INPUT))
                    return {"sent": int(sent)}

                fg = USER32.GetForegroundWindow()
                if fg != hwnd:
                    try:
                        USER32.ShowWindow(hwnd, 5)
                        USER32.SetForegroundWindow(hwnd)
                    except Exception:
                        pass
                input_report["foreground"] = _input_capture(hwnd, send_rel, seconds=1.2)
                input_report["foreground"]["switchedDesktop"] = True
                input_report["foreground"]["gameWindowWasFound"] = True
            else:
                input_report["foreground"] = {"error": f"SwitchDesktop 失败 code={int(ct.get_last_error())}"}
        report["input"] = input_report
        return report
    except Exception as exc:
        report["errors"].append({"stage": "exception", "message": str(exc), "trace": traceback.format_exc(limit=3)})
        return report
    finally:
        if switched:
            try:
                if original_input:
                    USER32.SwitchDesktop(original_input)
                    time.sleep(0.2)
            except Exception as exc:
                report["errors"].append({"stage": "restoreDesktop", "message": str(exc)})
        if process_handle:
            try:
                KERNEL32.TerminateProcess(process_handle, 0)
                KERNEL32.WaitForSingleObject(process_handle, 3000)
            except Exception as exc:
                report["errors"].append({"stage": "terminate", "message": str(exc)})
        try:
            for handle in (proc_info.hThread, proc_info.hProcess):
                if handle:
                    KERNEL32.CloseHandle(handle)
        except Exception:
            pass
        try:
            report["cleanupOk"] = bool(USER32.CloseDesktop(hdesk))
        except Exception:
            report["cleanupOk"] = False
        if original_input:
            try:
                KERNEL32.CloseHandle(original_input)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Compatibility matrix + main
# ---------------------------------------------------------------------------
class _CoverWindow:
    """Small top-most Tk cover used to occlude the game and take focus away."""

    def __init__(self, rect: list[int] | None):
        import tkinter as tk

        self.root = tk.Tk()
        self.root.title("APtools Background Probe Cover")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        if rect and rect[2] > rect[0] and rect[3] > rect[1]:
            cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
            self.root.geometry(f"420x260+{max(0, cx - 210)}+{max(0, cy - 130)}")
        else:
            self.root.geometry("420x260+80+80")
        self.root.configure(bg="#203040")
        self.root.update()
        try:
            self.root.focus_force()
        except Exception:
            pass
        self.root.update()

    def pump(self):
        try:
            self.root.update()
        except Exception:
            pass

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass


def _assess(system: dict, game: dict | None, capture: dict, inputs: dict, isolated: dict) -> tuple[dict, str]:
    normal = capture.get("normal") or {}
    occluded = capture.get("occluded") or {}
    wgc_ok = bool(normal.get("refreshed")) or bool(occluded.get("refreshed"))
    l1_resp = None
    input_enabled = bool(inputs.get("enabled"))
    if input_enabled and "summary" in inputs:
        l1_resp = bool(inputs["summary"].get("postMessageResponded") or inputs["summary"].get("sendMessageResponded"))
    l2_created = bool(isolated.get("desktopCreated"))
    l2_render = bool((isolated.get("render") or {}).get("refreshed"))
    # "available" for a background level means verified effective for the game, not
    # merely that the OS API can create a hidden desktop. The host will only
    # auto-recommend a background level when its probe flag is explicitly true.
    l2_verified = bool(l2_created and isolated.get("launched") and isolated.get("windowFound") and l2_render)
    win = system.get("windows", {})
    idd = bool(system.get("virtualDisplay", {}).get("detected"))
    admin = bool(system.get("isAdmin"))
    l3_eligible = bool(admin and idd and l2_verified and int(win.get("build", 0)) >= 18362)
    if l2_verified:
        l2_reason = "实机探针已确认：隔离桌面内游戏窗口渲染帧持续刷新"
    elif l2_created:
        l2_reason = "标准接口可创建并关闭独立桌面，但尚未在隔离桌面内实测《蓝色星原》渲染，不能自动推荐"
    else:
        l2_reason = "CreateDesktopW 失败"
    matrix = {
        "L0": {"available": True, "label": "前台托管", "reason": "全版本 Windows 可用，无需管理员"},
        "L1": {"available": l1_resp is True, "label": "窗口级软后台",
               "reason": ("实测窗口消息输入有画面响应" if l1_resp else ("实测未观察到输入画面响应" if input_enabled else "未运行 --input，无法判定窗口消息是否被游戏接受")),
               "wgcRefreshedWhenOccluded": bool(occluded.get("refreshed")), "evidence": inputs.get("summary") if input_enabled else None},
        "L2": {"available": l2_verified, "label": "隔离桌面 / 独立桌面",
               "desktopApiAvailable": l2_created,
               "reason": l2_reason,
               "renderFps": (isolated.get("render") or {}).get("fps")},
        "L3": {"available": l3_eligible, "label": "独立子会话（需助手服务）",
               "eligible": l3_eligible,
               "reason": "需管理员 + IDD 虚拟显示器 + 已确认隔离桌面可用；真正跨终端会话还需宿主以系统级助手创建会话" if not l3_eligible else "硬件/权限条件满足，可由宿主助手创建独立子会话；否则回退 L2",
               "requirements": {"admin": admin, "virtualDisplay": idd, "l2": l2_verified, "build": win.get("build", 0)}},
    }
    if l3_eligible:
        recommended = "L3"
    elif l2_verified:
        recommended = "L2"
    elif l1_resp:
        recommended = "L1"
    else:
        recommended = "L0"
    l2_summary = "已确认可用" if l2_verified else ("接口可用但未实测游戏" if l2_created else "不可用")
    summary = (
        f"{win.get('editionLabel', 'Windows')} Build {win.get('build', '?')}，"
        f"{system.get('resolution', {}).get('width', '?')}x{system.get('resolution', {}).get('height', '?')} @{system.get('resolution', {}).get('scale', '?')}x；"
        f"WGC 遮挡/失焦刷新：{'是' if occluded.get('refreshed') else ('未测' if not game else '否')}；"
        f"隔离桌面：{l2_summary}；推荐档位：{recommended}（不可用时自动回退前台）"
    )
    matrix["recommended"] = recommended
    return matrix, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="《蓝色星原》后台兼容性实机探针（无注入）")
    parser.add_argument("--hwnd", type=int, default=0, help="指定窗口句柄；缺省自动查找游戏窗口")
    parser.add_argument("--seconds", type=float, default=3.0, help="每个抓屏场景时长（秒）")
    parser.add_argument("--occlude", action="store_true", help="创建置顶遮挡窗口并抢焦点后测量（会短暂遮挡画面）")
    parser.add_argument("--move-window", action="store_true", help="把游戏窗口临时移到副屏测量并恢复原位置")
    parser.add_argument("--input", action="store_true", help="向游戏窗口发送短促失焦按键/鼠标消息（会操作游戏）")
    parser.add_argument("--input-seconds", type=float, default=0.9, help="每个输入动作的测量时长")
    parser.add_argument("--exe", default="", help="游戏可执行文件路径；提供后在隔离桌面启动实测")
    parser.add_argument("--args", default="", help="隔离桌面启动游戏时附加参数")
    parser.add_argument("--switch-desktop", action="store_true", help="隔离桌面测试时临时切到该桌面测前台输入（会短暂切换桌面）")
    parser.add_argument("--isolated-seconds", type=float, default=3.0)
    parser.add_argument("--json-out", default="bg_probe_report.json")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("本探针仅支持 Windows 10/11", file=sys.stderr)
        return 2
    _bind()
    report: dict = {"schemaVersion": 1, "probeVersion": PROBE_VERSION, "generatedAt": datetime.now().astimezone().isoformat(),
                    "admin": False, "system": {}, "gameWindow": None, "capture": {}, "input": {"enabled": False},
                    "isolatedDesktop": {}, "compatibility": {}, "summary": ""}
    try:
        report["system"] = system_info()
        report["admin"] = bool(report["system"].get("isAdmin"))
    except Exception as exc:
        report["system"] = {"error": str(exc), "trace": traceback.format_exc(limit=3)}
    game = None
    try:
        game = find_game_window(args.hwnd)
    except Exception as exc:
        report["capture"]["windowError"] = str(exc)
    report["gameWindow"] = game
    capture: dict = {}
    if game is not None:
        hwnd = game["hwnd"]
        try:
            capture["normal"] = capture_fps(hwnd, seconds=args.seconds)
        except Exception as exc:
            capture["normal"] = {"error": str(exc), "refreshed": False, "fps": 0.0}
        rect = game["rect"]
        if args.occlude:
            cover = None
            try:
                cover = _CoverWindow(rect)
                result = capture_fps(hwnd, seconds=args.seconds, pump=cover.pump)
                result["coveredByTopmostWindow"] = True
                result["coverFocused"] = True
                capture["occluded"] = result
            except Exception as exc:
                capture["occluded"] = {"error": str(exc), "refreshed": False, "fps": 0.0}
            finally:
                if cover is not None:
                    cover.close()
        else:
            capture["occluded"] = {"skipped": "未传 --occlude，未做遮挡/失焦抓屏实测"}
        if args.move_window:
            monitors = report["system"].get("monitors", [])
            secondary = [m for m in monitors if not m.get("primary")]
            if len(monitors) >= 2 and secondary and rect[2] > rect[0]:
                target = secondary[0]["rect"]
                orig = list(rect)
                moved = False
                try:
                    w, h = rect[2] - rect[0], rect[3] - rect[1]
                    SWP = 0x0004 | 0x0010 | 0x0040  # NOZORDER | NOACTIVATE | SHOWWINDOW
                    moved = bool(USER32.SetWindowPos(hwnd, None, target[0] + 40, target[1] + 40, w, h, SWP))
                    time.sleep(0.4)
                    res = capture_fps(hwnd, seconds=args.seconds)
                    res["moved"] = moved
                    res["toRect"] = [target[0] + 40, target[1] + 40, target[0] + 40 + w, target[1] + 40 + h]
                    capture["secondaryMonitor"] = res
                except Exception as exc:
                    capture["secondaryMonitor"] = {"error": str(exc), "refreshed": False}
                finally:
                    try:
                        USER32.SetWindowPos(hwnd, None, orig[0], orig[1], orig[2] - orig[0], orig[3] - orig[1], SWP)
                    except Exception:
                        pass
            else:
                capture["secondaryMonitor"] = {"skipped": "未检测到可用的第二显示器"}
        else:
            capture["secondaryMonitor"] = {"skipped": "未传 --move-window"}
    else:
        capture["normal"] = {"skipped": "未找到游戏窗口（可用 --hwnd 指定或先启动游戏）", "refreshed": False, "fps": 0.0}
        capture["occluded"] = {"skipped": "未找到游戏窗口"}
        capture["secondaryMonitor"] = {"skipped": "未找到游戏窗口"}
    report["capture"] = capture

    if game is not None and args.input:
        cover = None
        try:
            # Make the game unfocused while sending window messages, without covering it.
            cover = _CoverWindow(None)
            report["input"] = run_input_tests(game["hwnd"], args.input_seconds)
        except Exception as exc:
            report["input"] = {"enabled": True, "error": str(exc), "results": [], "summary": {}}
        finally:
            if cover is not None:
                cover.close()
    else:
        report["input"] = {"enabled": False, "skipped": "未传 --input" if game is not None else "未找到游戏窗口",
                           "results": [], "summary": {}}

    try:
        report["isolatedDesktop"] = run_isolated_desktop_test(exe=args.exe, args=args.args, seconds=args.isolated_seconds,
                                                              switch_desktop=args.switch_desktop, sendinput_probe=args.input)
    except Exception as exc:
        report["isolatedDesktop"] = {"desktopCreated": False, "error": str(exc), "trace": traceback.format_exc(limit=3)}

    matrix, summary = _assess(report["system"], game, report["capture"], report["input"], report["isolatedDesktop"])
    report["compatibility"] = matrix
    report["summary"] = summary
    out_path = Path(args.json_out)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        print(f"写入报告失败: {exc}", file=sys.stderr)
    if not args.quiet:
        print(summary)
        print(f"JSON 报告：{out_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
