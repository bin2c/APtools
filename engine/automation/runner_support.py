"""Small platform helpers extracted from runner.py to keep the entry point compact."""

from __future__ import annotations

from pathlib import Path
import sys


def find_game_window() -> int | None:
    if sys.platform != "win32":
        return None
    import ctypes as ct
    from ctypes import wintypes as wt
    user32 = ct.WinDLL("user32", use_last_error=True)
    kernel32 = ct.WinDLL("kernel32", use_last_error=True)
    user32.IsWindowVisible.argtypes = (wt.HWND,)
    user32.IsWindowVisible.restype = wt.BOOL
    user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.EnumWindows.argtypes = (ct.c_void_p, wt.LPARAM)
    user32.EnumWindows.restype = wt.BOOL
    kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
    kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = (wt.HANDLE,)
    kernel32.CloseHandle.restype = wt.BOOL
    found: list[int] = []
    exes = ("azurpromilia.exe", "azurpromiliajp.exe", "azurpromiliatw.exe", "azurpromilia_win64.exe", "azurpromilia-win64-shipping.exe")

    @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if pid.value:
            handle = kernel32.OpenProcess(0x1000, False, pid.value)
            if handle:
                try:
                    buf = ct.create_unicode_buffer(512)
                    size = wt.DWORD(len(buf))
                    if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
                        if Path(buf.value).name.lower() in exes:
                            found.append(int(hwnd))
                            return False
                finally:
                    kernel32.CloseHandle(handle)
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else None
