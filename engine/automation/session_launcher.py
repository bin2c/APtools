"""L3 helper: launch the automation worker inside a dedicated window station + desktop.

The Rust host launches this small supervisor process.  It creates a separate
window station (own WinSta object) and desktop using standard Win32 APIs only,
starts the worker on it, writes the worker PID for the host manifest, and
watches both the worker and the host process.  When the worker finishes, the
host exits, or the host crashes, the supervisor terminates any remaining child
and closes the desktop/window station so nothing is left behind.

This is a per-session isolated window station on the same terminal session.
A different terminal logon session still requires a system-level service
helper; the host auto-falls back to L2 when the preconditions are not met.
"""

from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import sys
import time

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)


class STARTUPINFOW(ct.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
        ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
        ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD), ("lpReserved2", ct.c_void_p),
        ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE),
    ]


class PROCESS_INFORMATION(ct.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


def _bind():
    USER32.CreateWindowStationW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p)
    USER32.CreateWindowStationW.restype = wt.HANDLE
    USER32.CloseWindowStation.argtypes = (wt.HANDLE,)
    USER32.CloseWindowStation.restype = wt.BOOL
    USER32.SetProcessWindowStation.argtypes = (wt.HANDLE,)
    USER32.SetProcessWindowStation.restype = wt.BOOL
    USER32.CreateDesktopW.argtypes = (wt.LPCWSTR, wt.LPCWSTR, ct.c_void_p, wt.DWORD, wt.DWORD, ct.c_void_p)
    USER32.CreateDesktopW.restype = wt.HANDLE
    USER32.CloseDesktop.argtypes = (wt.HANDLE,)
    USER32.CloseDesktop.restype = wt.BOOL
    KERNEL32.CreateProcessW.argtypes = (wt.LPCWSTR, wt.LPWSTR, ct.c_void_p, ct.c_void_p, wt.BOOL, wt.DWORD, ct.c_void_p, wt.LPCWSTR, ct.c_void_p, ct.c_void_p)
    KERNEL32.CreateProcessW.restype = wt.BOOL
    KERNEL32.TerminateProcess.argtypes = (wt.HANDLE, wt.DWORD)
    KERNEL32.TerminateProcess.restype = wt.BOOL
    KERNEL32.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
    KERNEL32.WaitForSingleObject.restype = wt.DWORD
    KERNEL32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    KERNEL32.OpenProcess.restype = wt.HANDLE
    KERNEL32.CloseHandle.argtypes = (wt.HANDLE,)
    KERNEL32.CloseHandle.restype = wt.BOOL


def _quote(arg: str) -> str:
    if arg and not any(ch in arg for ch in ' \t"'):
        return arg
    return '"' + arg.replace('"', '\\"') + '"'


def _write_pid(path: str, pid: int | None, error: str = "") -> None:
    if not path:
        return
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{pid if pid is not None else ''}\n{error}\n", encoding="utf-8")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--window-station", required=True)
    parser.add_argument("--desktop", default="Default")
    parser.add_argument("--pid-file", default="")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        _write_pid(args.pid_file, None, "未提供要启动的程序")
        return 2
    if sys.platform != "win32":
        _write_pid(args.pid_file, None, "仅支持 Windows")
        return 2
    _bind()
    parent_pid = os.getppid()
    hwsta = USER32.CreateWindowStationW(args.window_station, 0, 0x37F, None)  # WINSTA_ALL_ACCESS
    if not hwsta:
        _write_pid(args.pid_file, None, f"CreateWindowStationW 失败 error={ct.get_last_error()}")
        return 3
    hdesk = None
    pi = PROCESS_INFORMATION()
    try:
        if not USER32.SetProcessWindowStation(hwsta):
            _write_pid(args.pid_file, None, f"SetProcessWindowStation 失败 error={ct.get_last_error()}")
            return 3
        hdesk = USER32.CreateDesktopW(args.desktop, None, None, 0, 0x10000000, None)
        if not hdesk:
            _write_pid(args.pid_file, None, f"CreateDesktopW 失败 error={ct.get_last_error()}")
            return 3
        si = STARTUPINFOW()
        si.cb = ct.sizeof(STARTUPINFOW)
        si.lpDesktop = f"{args.window_station}\\{args.desktop}"
        cmdline = ct.create_unicode_buffer(" ".join(_quote(a) for a in command))
        ok = KERNEL32.CreateProcessW(None, cmdline, None, None, False, 0x08000000, None, None, ct.byref(si), ct.byref(pi))
        if not ok:
            _write_pid(args.pid_file, None, f"CreateProcessW 失败 error={ct.get_last_error()}")
            return 4
        _write_pid(args.pid_file, int(pi.dwProcessId))
        parent_handle = KERNEL32.OpenProcess(0x00100000, False, parent_pid)  # SYNCHRONIZE
        while True:
            if KERNEL32.WaitForSingleObject(pi.hProcess, 250) == 0:
                break
            if parent_handle:
                if KERNEL32.WaitForSingleObject(parent_handle, 0) == 0:
                    # Host is gone: never leave an orphan worker behind.
                    KERNEL32.TerminateProcess(pi.hProcess, 0)
                    KERNEL32.WaitForSingleObject(pi.hProcess, 1000)
                    break
            time.sleep(0.05)
        if parent_handle:
            KERNEL32.CloseHandle(parent_handle)
        return 0
    finally:
        try:
            if pi.hProcess:
                KERNEL32.TerminateProcess(pi.hProcess, 0)
        except Exception:
            pass
        for handle in (pi.hThread, pi.hProcess):
            try:
                if handle:
                    KERNEL32.CloseHandle(handle)
            except Exception:
                pass
        try:
            if hdesk:
                USER32.CloseDesktop(hdesk)
        except Exception:
            pass
        try:
            USER32.CloseWindowStation(hwsta)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
