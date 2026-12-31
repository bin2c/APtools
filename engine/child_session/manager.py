"""Native Windows Child Session manager for APtools (zero external apps required).

Provides:
- Real OS capability inspection (Windows Pro/Ent/Edu, WTSIsChildSessionsEnabled, mstscax.dll, csc.exe)
- One-click elevated WTSEnableChildSessions(TRUE)
- On-demand compilation of ChildSessionHost.cs via built-in .NET 4.x csc.exe
- Lifecycle control (start / stop / focus / pip / topmost / auto-launch APtools inside active child session)
- Reliable cross-session process launch by cloning an existing shell token inside the child session
  (avoids SetTokenInformation(TokenSessionId) which requires LocalSystem SE_TCB_NAME)
"""

from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as wt
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
from typing import Any
from xml.sax.saxutils import escape as xml_escape

HERE = Path(__file__).resolve().parent
HOST_CS = HERE / "ChildSessionHost.cs"
CSC_CANDIDATES = (
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
)

# Win32 constants
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_ASSIGN_PRIMARY = 0x0001
TOKEN_DUPLICATE = 0x0002
TOKEN_QUERY = 0x0008
TOKEN_ADJUST_PRIVILEGES = 0x0020
MAXIMUM_ALLOWED = 0x02000000
SECURITY_IMPERSONATION = 2
TOKEN_PRIMARY = 1
TOKEN_SESSION_ID = 12
TOKEN_LINKED_TOKEN = 19
SE_PRIVILEGE_ENABLED = 0x00000002
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NO_WINDOW = 0x08000000
NORMAL_PRIORITY_CLASS = 0x00000020
STARTF_USESHOWWINDOW = 0x00000001
SW_SHOWNORMAL = 1
SYS_LAUNCH_TASK_NAME = "APtools_ChildSession_Launch"


class WTS_PROCESS_INFOW(ct.Structure):
    _fields_ = [
        ("SessionId", wt.DWORD),
        ("ProcessId", wt.DWORD),
        ("pProcessName", wt.LPWSTR),
        ("pUserSid", ct.c_void_p),
    ]


class LUID(ct.Structure):
    _fields_ = [
        ("LowPart", wt.DWORD),
        ("HighPart", wt.LONG),
    ]


class LUID_AND_ATTRIBUTES(ct.Structure):
    _fields_ = [
        ("Luid", LUID),
        ("Attributes", wt.DWORD),
    ]


class TOKEN_PRIVILEGES(ct.Structure):
    _fields_ = [
        ("PrivilegeCount", wt.DWORD),
        ("Privileges", LUID_AND_ATTRIBUTES * 1),
    ]


class STARTUPINFOW(ct.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("lpReserved", wt.LPWSTR),
        ("lpDesktop", wt.LPWSTR),
        ("lpTitle", wt.LPWSTR),
        ("dwX", wt.DWORD),
        ("dwY", wt.DWORD),
        ("dwXSize", wt.DWORD),
        ("dwYSize", wt.DWORD),
        ("dwXCountChars", wt.DWORD),
        ("dwYCountChars", wt.DWORD),
        ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("wShowWindow", wt.WORD),
        ("cbReserved2", wt.WORD),
        ("lpReserved2", ct.c_void_p),
        ("hStdInput", wt.HANDLE),
        ("hStdOutput", wt.HANDLE),
        ("hStdError", wt.HANDLE),
    ]


class PROCESS_INFORMATION(ct.Structure):
    _fields_ = [
        ("hProcess", wt.HANDLE),
        ("hThread", wt.HANDLE),
        ("dwProcessId", wt.DWORD),
        ("dwThreadId", wt.DWORD),
    ]


def default_runtime_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home())
    d = Path(appdata) / "com.aptools.desktop" / "child_session"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ct.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _windows_edition() -> str:
    if sys.platform != "win32":
        return "Non-Windows"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            val, _ = winreg.QueryValueEx(k, "EditionID")
            return str(val or "")
    except Exception:
        return ""


def _wts_child_sessions_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        wts = ct.WinDLL("wtsapi32")
        flag = ct.c_int(0)
        if wts.WTSIsChildSessionsEnabled(ct.byref(flag)):
            return bool(flag.value)
    except Exception:
        pass
    return False


def _enumerate_same_user_other_sessions() -> list[int]:
    """Enumerate all active/connected/disconnected WTS sessions belonging to the current user
    other than session 0 and the caller's own session (catches orphan Disc child sessions when
    WTSGetChildSessionId returns 0 after the preview host exits)."""
    if sys.platform != "win32":
        return []
    cur_sid = _current_process_session_id()
    cur_user = (os.environ.get("USERNAME") or "").strip().lower()
    if not cur_user:
        return []
    try:
        class _WTS_SESSION_INFOW(ct.Structure):
            _fields_ = [
                ("SessionId", wt.DWORD),
                ("pWinStationName", wt.LPWSTR),
                ("State", ct.c_int),
            ]

        wts = ct.WinDLL("wtsapi32", use_last_error=True)
        wts.WTSEnumerateSessionsW.argtypes = [
            wt.HANDLE,
            wt.DWORD,
            wt.DWORD,
            ct.POINTER(ct.POINTER(_WTS_SESSION_INFOW)),
            ct.POINTER(wt.DWORD),
        ]
        wts.WTSEnumerateSessionsW.restype = wt.BOOL
        wts.WTSQuerySessionInformationW.argtypes = [
            wt.HANDLE,
            wt.DWORD,
            ct.c_int,
            ct.POINTER(wt.LPWSTR),
            ct.POINTER(wt.DWORD),
        ]
        wts.WTSQuerySessionInformationW.restype = wt.BOOL
        wts.WTSFreeMemory.argtypes = [ct.c_void_p]
        wts.WTSFreeMemory.restype = None

        p_sessions = ct.POINTER(_WTS_SESSION_INFOW)()
        count = wt.DWORD(0)
        if not wts.WTSEnumerateSessionsW(None, 0, 1, ct.byref(p_sessions), ct.byref(count)):
            return []
        found: list[int] = []
        try:
            for i in range(int(count.value)):
                info = p_sessions[i]
                sid = int(info.SessionId)
                # States: 0=Active, 1=Connected, 4=Disconnected
                if sid <= 0 or sid >= 0xFFFFFFFF or sid == cur_sid:
                    continue
                if int(info.State) not in (0, 1, 4):
                    continue
                p_buf = wt.LPWSTR()
                buf_bytes = wt.DWORD(0)
                if wts.WTSQuerySessionInformationW(None, wt.DWORD(sid), 5, ct.byref(p_buf), ct.byref(buf_bytes)):
                    try:
                        uname = str(p_buf.value or "").strip().lower()
                    finally:
                        wts.WTSFreeMemory(p_buf)
                    if uname == cur_user:
                        found.append(sid)
        finally:
            wts.WTSFreeMemory(p_sessions)
        return sorted(set(found))
    except Exception:
        return []


def _confirmed_child_id() -> int:
    if sys.platform != "win32":
        return 0
    cur_sid = _current_process_session_id()
    try:
        wts = ct.WinDLL("wtsapi32")
        sid = wt.DWORD(0)
        if wts.WTSGetChildSessionId(ct.byref(sid)) and 0 < sid.value < 0xFFFFFFFF and int(sid.value) != cur_sid:
            return int(sid.value)
    except Exception:
        pass
    return 0


def _wts_active_child_session_id() -> int:
    confirmed = _confirmed_child_id()
    if confirmed:
        return confirmed
    # Fallback: detect disconnected/orphan same-user child sessions when preview host exited
    # and Windows WTSGetChildSessionId temporarily returns 0.
    others = _enumerate_same_user_other_sessions()
    if not others:
        return 0
    for candidate in reversed(others):
        procs = _list_session_processes(candidate)
        if any(name.lower() in ("aptools.exe", "azpr-tools.exe", "azurpromilia.exe", "azurpromiliajp.exe", "azurpromiliatw.exe") for _, name in procs):
            return candidate
    return others[-1]


def _pid_alive(pid: int) -> bool:
    if sys.platform != "win32" or pid <= 0:
        return False
    try:
        k32 = ct.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ct.POINTER(wt.DWORD)]
        k32.GetExitCodeProcess.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle.restype = wt.BOOL
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        try:
            code = wt.DWORD(0)
            ok = k32.GetExitCodeProcess(h, ct.byref(code))
            return bool(ok and code.value == 259)  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def _list_session_processes(session_id: int, *, strict: bool = False) -> list[tuple[int, str]]:
    if sys.platform != "win32" or session_id <= 0:
        return []
    try:
        wts = ct.WinDLL("wtsapi32", use_last_error=True)
        wts.WTSEnumerateProcessesW.argtypes = [
            wt.HANDLE,
            wt.DWORD,
            wt.DWORD,
            ct.POINTER(ct.POINTER(WTS_PROCESS_INFOW)),
            ct.POINTER(wt.DWORD),
        ]
        wts.WTSEnumerateProcessesW.restype = wt.BOOL
        wts.WTSFreeMemory.argtypes = [ct.c_void_p]
        wts.WTSFreeMemory.restype = None

        p_info = ct.POINTER(WTS_PROCESS_INFOW)()
        count = wt.DWORD(0)
        if not wts.WTSEnumerateProcessesW(None, 0, 1, ct.byref(p_info), ct.byref(count)):
            if strict:
                raise ct.WinError(ct.get_last_error())
            return []
        try:
            out: list[tuple[int, str]] = []
            for i in range(int(count.value)):
                item = p_info[i]
                if int(item.SessionId) == int(session_id):
                    out.append((int(item.ProcessId), str(item.pProcessName or "")))
            return out
        finally:
            wts.WTSFreeMemory(p_info)
    except Exception as exc:
        if strict:
            raise RuntimeError(f"无法核实子会话 #{session_id} 的进程是否已退出，请刷新状态") from exc
        return []


def _find_session_shell_pids(session_id: int) -> list[int]:
    procs = _list_session_processes(session_id)
    preferred = (
        "explorer.exe",
        "sihost.exe",
        "ctfmon.exe",
        "taskhostw.exe",
        "shellexperiencehost.exe",
        "runtimebroker.exe",
    )
    by_name: dict[str, list[int]] = {}
    for pid, name in procs:
        low = name.lower()
        by_name.setdefault(low, []).append(pid)
    ordered: list[int] = []
    for name in preferred:
        ordered.extend(by_name.get(name, []))
    return ordered


def _is_aptools_running_in_session(session_id: int) -> bool:
    if session_id <= 0:
        return False
    for _pid, name in _list_session_processes(session_id):
        low = name.lower()
        if low in ("aptools.exe", "azpr-tools.exe"):
            return True
    return False


def _is_game_running_in_session(session_id: int) -> bool:
    if session_id <= 0:
        return False
    for _pid, name in _list_session_processes(session_id):
        low = name.lower()
        if "azurpromilia" in low or "promilia" in low:
            return True
    return False


def _current_process_session_id() -> int:
    if sys.platform != "win32":
        return 0
    try:
        k32 = ct.WinDLL("kernel32", use_last_error=True)
        sid = wt.DWORD(0)
        if k32.ProcessIdToSessionId(wt.DWORD(os.getpid()), ct.byref(sid)):
            return int(sid.value)
    except Exception:
        pass
    return 0


def _append_event_log(
    runtime_dir: Path,
    message: str,
    level: str = "info",
    source: str = "子会话",
) -> None:
    try:
        runtime_dir.mkdir(parents=True, exist_ok=True)
        log_path = runtime_dir / "events.log"
        now = time.time()
        entry = {
            "ts": now,
            "time": datetime.fromtimestamp(now).strftime("%H:%M:%S"),
            "source": str(source or "子会话"),
            "level": level,
            "message": str(message),
        }
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _query_service_state(service_name: str) -> tuple[bool, str, str]:
    """Return (healthy, start_type, state_label) for a Windows service."""
    if sys.platform != "win32":
        return False, "unknown", "不支持"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    start_type = "unknown"
    state_label = "未知"
    try:
        qc = subprocess.run(
            ["sc.exe", "qc", service_name],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="ignore",
            creationflags=creationflags,
        )
        out_qc = (qc.stdout or "") + "\n" + (qc.stderr or "")
        m_start = re.search(r"START_TYPE\s*:\s*\d+\s+(\w+)", out_qc)
        if m_start:
            start_type = m_start.group(1).upper()
        q = subprocess.run(
            ["sc.exe", "query", service_name],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="ignore",
            creationflags=creationflags,
        )
        out_q = (q.stdout or "") + "\n" + (q.stderr or "")
        if "RUNNING" in out_q:
            state_label = "运行中"
        elif "STOPPED" in out_q:
            state_label = "已停止"
        elif "START_PENDING" in out_q:
            state_label = "启动中"
        if start_type == "DISABLED":
            return False, start_type, "已禁用"
        healthy = (state_label == "运行中") or (service_name == "TermService" and start_type in ("DEMAND_START", "AUTO_START"))
        return healthy, start_type, state_label
    except Exception:
        return False, start_type, "检测失败"


def _detect_rdp_wrapper_conflict() -> bool:
    if sys.platform != "win32":
        return False
    candidates = (
        Path(r"C:\Program Files\RDP Wrapper\rdpwrap.dll"),
        Path(r"C:\Windows\System32\rdpwrap.dll"),
    )
    if any(p.is_file() for p in candidates):
        return True
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Services\TermService\Parameters",
        ) as k:
            dll_val, _ = winreg.QueryValueEx(k, "ServiceDll")
            if "rdpwrap" in str(dll_val or "").lower():
                return True
    except Exception:
        pass
    return False


def _read_reg_dword(root_name: str, subkey: str, value_name: str, default: int | None = None) -> int | None:
    if sys.platform != "win32":
        return default
    try:
        import winreg
        root = getattr(winreg, root_name)
        with winreg.OpenKey(root, subkey) as k:
            val, _ = winreg.QueryValueEx(k, value_name)
            return int(val)
    except Exception:
        return default


def _write_reg_dword(root_name: str, subkey: str, value_name: str, value: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        root = getattr(winreg, root_name)
        with winreg.CreateKeyEx(root, subkey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, value_name, 0, winreg.REG_DWORD, int(value))
        return True
    except Exception:
        return False


def _delete_reg_value(root_name: str, subkey: str, value_name: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        root = getattr(winreg, root_name)
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_SET_VALUE) as k:
            try:
                winreg.DeleteValue(k, value_name)
            except FileNotFoundError:
                pass
        return True
    except FileNotFoundError:
        return True
    except Exception:
        return False


def _snapshot_system_settings_once(runtime_dir: Path) -> None:
    """Persist the user's pre-APtools Windows Child Session registry settings once so
    '一键恢复子会话设置' can accurately roll back everything APtools modified."""
    backup_path = runtime_dir / "settings_backup.json"
    if backup_path.is_file():
        return
    try:
        runtime_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "savedAt": time.time(),
            "childSessionsEnabled": _wts_child_sessions_enabled(),
            "fEnableWinStation": _read_reg_dword(
                "HKEY_LOCAL_MACHINE",
                r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp",
                "fEnableWinStation",
                default=None,
            ),
            "bEnumerateHWBeforeSW": _read_reg_dword(
                "HKEY_LOCAL_MACHINE",
                r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services",
                "bEnumerateHWBeforeSW",
                default=None,
            ),
            "LimitBlankPasswordUse": _read_reg_dword(
                "HKEY_LOCAL_MACHINE",
                r"SYSTEM\CurrentControlSet\Control\Lsa",
                "LimitBlankPasswordUse",
                default=None,
            ),
            "DevicePasswordLessBuildVersion": _read_reg_dword(
                "HKEY_LOCAL_MACHINE",
                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device",
                "DevicePasswordLessBuildVersion",
                default=None,
            ),
        }
        backup_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _system_boot_epoch() -> int:
    if sys.platform != "win32":
        return 0
    try:
        k32 = ct.WinDLL("kernel32", use_last_error=True)
        k32.GetTickCount64.restype = ct.c_ulonglong
        uptime_sec = int(k32.GetTickCount64() // 1000)
        # Bucket to 60s so minor clock jitter doesn't invalidate the boot epoch
        return int((time.time() - uptime_sec) // 60) * 60
    except Exception:
        return 0


def _read_reboot_hint(runtime_dir: Path) -> tuple[bool, list[str]]:
    hint_path = runtime_dir / "reboot_hint.json"
    if not hint_path.is_file():
        return False, []
    try:
        data = json.loads(hint_path.read_text(encoding="utf-8-sig"))
        saved_boot = int(data.get("bootEpoch") or 0)
        cur_boot = _system_boot_epoch()
        if saved_boot > 0 and cur_boot > 0 and abs(cur_boot - saved_boot) <= 180:
            reasons = [str(x) for x in (data.get("reasons") or []) if str(x).strip()]
            return True, reasons
        # System has already rebooted since the repair -> auto-clear marker
        try:
            hint_path.unlink()
        except OSError:
            pass
    except Exception:
        pass
    return False, []


def _write_reboot_hint(runtime_dir: Path, reasons: list[str]) -> None:
    if not reasons:
        return
    try:
        runtime_dir.mkdir(parents=True, exist_ok=True)
        hint_path = runtime_dir / "reboot_hint.json"
        existing_reasons: list[str] = []
        still_needed, prev = _read_reboot_hint(runtime_dir)
        if still_needed:
            existing_reasons = prev
        merged = list(dict.fromkeys(existing_reasons + list(reasons)))
        payload = {
            "bootEpoch": _system_boot_epoch(),
            "ts": time.time(),
            "reasons": merged,
        }
        hint_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _check_rdp_policy() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "仅支持 Windows"
    enable_ws = _read_reg_dword(
        "HKEY_LOCAL_MACHINE",
        r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp",
        "fEnableWinStation",
        default=1,
    )
    if enable_ws == 0:
        return False, "RDP-Tcp 监听已禁用 (fEnableWinStation=0)"
    return True, "已开启"


def _check_hw_gpu_policy() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "仅支持 Windows"
    val = _read_reg_dword(
        "HKEY_LOCAL_MACHINE",
        r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services",
        "bEnumerateHWBeforeSW",
        default=0,
    )
    if val == 1:
        return True, "已启用（硬件加速）"
    return False, "未启用（子会话 3D 游戏可能掉帧/黑屏）"


def _check_blank_password_restricted() -> bool:
    val = _read_reg_dword(
        "HKEY_LOCAL_MACHINE",
        r"SYSTEM\CurrentControlSet\Control\Lsa",
        "LimitBlankPasswordUse",
        default=1,
    )
    return bool(val != 0)


def _check_hello_passwordless() -> bool:
    """Return True if Windows 11 'Only allow Windows Hello sign-in for Microsoft accounts' is ON.

    When DevicePasswordLessBuildVersion != 0, Microsoft accounts that only ever signed in with
    Windows Hello PIN have no locally cached password hash and localhost RDP child session
    rejects even the correct Microsoft password with '你的凭据不工作 / 登录没有成功'.
    """
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device",
        ) as k:
            val, _ = winreg.QueryValueEx(k, "DevicePasswordLessBuildVersion")
            return int(val) != 0
    except Exception:
        return False


def _has_saved_localhost_credential() -> bool:
    """Return True if Windows Credential Manager stores a TERMSRV/localhost or localhost entry."""
    if sys.platform != "win32":
        return False
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["cmdkey.exe", "/list"],
            capture_output=True,
            timeout=3.0,
            creationflags=creationflags,
        )
        out = _decode_console_output(proc.stdout or b"").lower()
        return ("termsrv/localhost" in out) or ("target=localhost" in out) or ("目标: localhost" in out) or ("termsrv/127.0.0.1" in out)
    except Exception:
        return False


def _detect_account_info() -> dict[str, Any]:
    username = os.environ.get("USERNAME") or ""
    domain = os.environ.get("USERDOMAIN") or ""
    computer = os.environ.get("COMPUTERNAME") or ""
    restricted = _check_blank_password_restricted()
    account_type = "local"
    account_label = "本地账户"
    login_hint = username

    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # 1. Inspect authoritative Windows LogonUI LastLoggedOnUser
        #    - MicrosoftAccount\<email> => true Microsoft Windows login account
        #    - AzureAD\<upn>            => Entra ID work/school account
        #    - .\<user>                 => Local Windows account (even if Store/Edge signed into MSA)
        last_logon_user = ""
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Authentication\LogonUI",
            ) as k:
                val, _ = winreg.QueryValueEx(k, "LastLoggedOnUser")
                last_logon_user = str(val or "").strip()
        except Exception:
            pass

        # 2. Check whoami /upn for AzureAD / corporate domain
        upn = ""
        try:
            proc = subprocess.run(
                ["whoami.exe", "/upn"],
                capture_output=True,
                text=True,
                encoding="mbcs",
                errors="ignore",
                timeout=2.0,
                creationflags=creationflags,
            )
            if proc.returncode == 0 and "@" in (proc.stdout or ""):
                upn = proc.stdout.strip().splitlines()[0].strip()
        except Exception:
            pass

        low_last = last_logon_user.lower()
        if low_last.startswith("microsoftaccount\\"):
            account_type = "microsoft"
            account_label = "微软账户"
            login_hint = last_logon_user
        elif low_last.startswith("azuread\\") or domain.lower() == "azuread":
            account_type = "azuread"
            account_label = "工作/学校账户"
            login_hint = upn or last_logon_user or f"{domain}\\{username}"
        elif upn and domain.lower() != computer.lower():
            account_type = "domain"
            account_label = "域账户"
            login_hint = upn
        else:
            account_type = "local"
            account_label = "本地账户"
            login_hint = username or f"{domain}\\{username}".strip("\\")

    return {
        "username": username,
        "domain": domain,
        "accountType": account_type,
        "accountLabel": account_label,
        "loginHint": login_hint,
        "blankPasswordRestricted": restricted,
        "passwordlessHelloOnly": _check_hello_passwordless(),
        "savedLocalhostCred": _has_saved_localhost_credential(),
    }


def diagnose_environment(runtime_dir: Path | None = None) -> dict[str, Any]:
    """Deep environment check for Windows Child Session prerequisites."""
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    checks: list[dict[str, Any]] = []

    checks.append({
        "id": "edition",
        "label": "系统版本",
        "ok": bool(st["supportedEdition"]),
        "detail": st["edition"] if st["supportedEdition"] else f"{st['edition']}（需专业版/企业版/教育版）",
        "fixable": False,
    })

    checks.append({
        "id": "admin",
        "label": "管理员权限",
        "ok": bool(st["isAdmin"]),
        "detail": "已提权" if st["isAdmin"] else "未以管理员运行",
        "fixable": False,
    })

    checks.append({
        "id": "child_enabled",
        "label": "子会话权限",
        "ok": bool(st["childSessionsEnabled"]),
        "detail": "已启用" if st["childSessionsEnabled"] else "未启用",
        "fixable": not bool(st["childSessionsEnabled"]),
    })

    rdp_policy_ok, rdp_policy_detail = _check_rdp_policy()
    checks.append({
        "id": "rdp_policy",
        "label": "RDP 通道监听",
        "ok": rdp_policy_ok,
        "detail": rdp_policy_detail,
        "fixable": not rdp_policy_ok,
    })

    gpu_ok, gpu_detail = _check_hw_gpu_policy()
    checks.append({
        "id": "hw_gpu",
        "label": "远程桌面硬件 GPU",
        "ok": gpu_ok,
        "detail": gpu_detail,
        "fixable": not gpu_ok,
    })

    ts_ok, ts_start, ts_state = _query_service_state("TermService")
    checks.append({
        "id": "termservice",
        "label": "远程桌面服务",
        "ok": ts_ok,
        "detail": ts_state if ts_start != "DISABLED" else "已禁用",
        "fixable": not ts_ok,
    })

    sch_ok, sch_start, sch_state = _query_service_state("Schedule")
    checks.append({
        "id": "schedule",
        "label": "计划任务服务",
        "ok": sch_ok,
        "detail": sch_state if sch_start != "DISABLED" else "已禁用",
        "fixable": not sch_ok,
    })

    rdp_ok = bool(st["mstscaxAvailable"] and st["cscAvailable"])
    checks.append({
        "id": "rdp_components",
        "label": "RDP 与宿主组件",
        "ok": rdp_ok,
        "detail": "就绪" if rdp_ok else "缺少 mstscax 或 .NET",
        "fixable": False,
    })

    has_conflict = _detect_rdp_wrapper_conflict()
    checks.append({
        "id": "rdp_wrapper",
        "label": "RDP 冲突检测",
        "ok": not has_conflict,
        "detail": "无冲突" if not has_conflict else "检测到 RDP Wrapper（可能导致 516 断连）",
        "fixable": False,
    })

    account_info = _detect_account_info()
    is_msa = account_info.get("accountType") in ("microsoft", "azuread")
    hello_only = bool(account_info.get("passwordlessHelloOnly"))
    hello_ok = (not is_msa) or (not hello_only)
    checks.append({
        "id": "hello_passwordless",
        "label": "微软账户密码登录",
        "ok": hello_ok,
        "detail": (
            "未受限"
            if hello_ok
            else "已开启「仅允许 Windows Hello」，会导致子会话报「凭据不工作」"
        ),
        "fixable": not hello_ok,
    })

    passed = sum(1 for c in checks if c["ok"])
    fixable_count = sum(1 for c in checks if not c["ok"] and c["fixable"])
    reboot_recommended, reboot_reasons = _read_reboot_hint(rdir)
    return {
        "ok": passed == len(checks),
        "passed": passed,
        "total": len(checks),
        "fixableCount": fixable_count,
        "checks": checks,
        "status": st,
        "repairedActions": [],
        "rebootRecommended": reboot_recommended,
        "rebootReasons": reboot_reasons,
        "accountInfo": account_info,
    }


def repair_environment(runtime_dir: Path | None = None) -> dict[str, Any]:
    """One-click repair of Windows Child Session prerequisites."""
    rdir = runtime_dir or default_runtime_dir()
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")

    if not _is_admin():
        script = str(Path(__file__).resolve())
        res = ct.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'-X utf8 "{script}" repair', None, 0)
        if res <= 32:
            raise RuntimeError("已取消或未能获取管理员权限")
        time.sleep(2.0)
        diag = diagnose_environment(rdir)
        diag["repairedActions"] = ["已通过管理员权限执行一键修复"]
        return diag

    repaired: list[str] = []
    reboot_reasons: list[str] = []
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _snapshot_system_settings_once(rdir)

    # 1. Enable Windows Child Sessions
    if not _wts_child_sessions_enabled():
        wts = ct.WinDLL("wtsapi32", use_last_error=True)
        if wts.WTSEnableChildSessions(True):
            repaired.append("已启用 Windows 子会话权限")
            reboot_reasons.append("已开启 Windows 子会话权限")

    # 2. Ensure RDP-Tcp WinStation listener is enabled (without exposing external network RDP)
    rdp_policy_ok, _ = _check_rdp_policy()
    if not rdp_policy_ok:
        ok_ws = _write_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp",
            "fEnableWinStation",
            1,
        )
        if ok_ws:
            repaired.append("已开启 RDP-Tcp 本地监听通道 (fEnableWinStation=1)")
            reboot_reasons.append("已恢复 RDP-Tcp 通道监听")

    # 3. Enable Hardware GPU policy for Child Session / RDP (bEnumerateHWBeforeSW=1)
    gpu_ok, _ = _check_hw_gpu_policy()
    if not gpu_ok:
        if _write_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services",
            "bEnumerateHWBeforeSW",
            1,
        ):
            repaired.append("已启用远程桌面硬件 GPU 策略 (bEnumerateHWBeforeSW)")
            reboot_reasons.append("已启用远程桌面硬件 GPU 加速（建议重启生效）")

    # 4. Ensure TermService (Remote Desktop Services) & UmRdpService are enabled & running
    ts_ok, ts_start, ts_state = _query_service_state("TermService")
    if not ts_ok or ts_start == "DISABLED" or ts_state != "运行中":
        subprocess.run(["sc.exe", "config", "TermService", "start=", "demand"], capture_output=True, creationflags=creationflags)
        subprocess.run(["sc.exe", "start", "TermService"], capture_output=True, creationflags=creationflags)
        subprocess.run(["sc.exe", "config", "UmRdpService", "start=", "demand"], capture_output=True, creationflags=creationflags)
        subprocess.run(["sc.exe", "start", "UmRdpService"], capture_output=True, creationflags=creationflags)
        repaired.append("已恢复远程桌面服务 (TermService)")

    # 5. Ensure Task Scheduler service is running
    sch_ok, sch_start, sch_state = _query_service_state("Schedule")
    if not sch_ok or sch_start == "DISABLED" or sch_state != "运行中":
        subprocess.run(["sc.exe", "config", "Schedule", "start=", "auto"], capture_output=True, creationflags=creationflags)
        subprocess.run(["sc.exe", "start", "Schedule"], capture_output=True, creationflags=creationflags)
        repaired.append("已恢复计划任务服务 (Schedule)")

    # 6. Ensure Windows Firewall allows Remote Desktop (local loopback/RDP)
    try:
        fw = subprocess.run(
            ["netsh.exe", "advfirewall", "firewall", "set", "rule", "group=remote desktop", "new", "enable=Yes"],
            capture_output=True,
            creationflags=creationflags,
            timeout=5.0,
        )
        if fw.returncode == 0 and not rdp_policy_ok:
            repaired.append("已放行远程桌面防火墙规则")
    except Exception:
        pass

    # 7. Disable Win11 'Windows Hello only' lock for Microsoft Accounts so password RDP works
    acct = _detect_account_info()
    if acct.get("accountType") in ("microsoft", "azuread") and acct.get("passwordlessHelloOnly"):
        if _write_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device",
            "DevicePasswordLessBuildVersion",
            0,
        ):
            repaired.append("已关闭「仅允许 Windows Hello 登录」(DevicePasswordLessBuildVersion=0)")

    # 8. Clean up any stale temporary launch task or dead status file
    subprocess.run(["schtasks.exe", "/Delete", "/F", "/TN", SYS_LAUNCH_TASK_NAME], capture_output=True, creationflags=creationflags)
    st = inspect_status(rdir)
    if not st["hostRunning"]:
        for fname in ("status.json", "cmd.txt"):
            p = rdir / fname
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        repaired.append("已清理残留状态文件")

    # 8. Verify/compile ChildSessionHost.exe
    try:
        ensure_host_exe(rdir)
        repaired.append("已校验子会话宿主程序")
    except Exception as exc:
        repaired.append(f"宿主编译失败：{exc}")

    if reboot_reasons:
        _write_reboot_hint(rdir, reboot_reasons)

    _append_event_log(rdir, "一键修复完成：" + "；".join(repaired))
    diag = diagnose_environment(rdir)
    diag["repairedActions"] = repaired
    return diag


def set_blank_password_policy(allow: bool, runtime_dir: Path | None = None) -> dict[str, Any]:
    """Toggle HKLM\\...\\Lsa\\LimitBlankPasswordUse (0=allow blank password RDP, 1=restrict)."""
    rdir = runtime_dir or default_runtime_dir()
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")
    if not _is_admin():
        script = str(Path(__file__).resolve())
        flag = "--allow" if allow else "--restrict"
        res = ct.windll.shell32.ShellExecuteW(
            None,
            "runas",
            sys.executable,
            f'-X utf8 "{script}" set_blank_password {flag}',
            None,
            0,
        )
        if res <= 32:
            raise RuntimeError("已取消或未能获取管理员权限")
        time.sleep(1.2)
        diag = diagnose_environment(rdir)
        diag["repairedActions"] = [
            "已允许无密码本地账户连接子会话" if allow else "已恢复禁止无密码远程登录策略"
        ]
        return diag

    _snapshot_system_settings_once(rdir)
    target_val = 0 if allow else 1
    ok = _write_reg_dword(
        "HKEY_LOCAL_MACHINE",
        r"SYSTEM\CurrentControlSet\Control\Lsa",
        "LimitBlankPasswordUse",
        target_val,
    )
    if not ok:
        raise RuntimeError("修改空密码登录策略失败，请确认已以管理员权限运行")
    msg = (
        "已临时允许无密码本地账户连接子会话（LimitBlankPasswordUse=0）"
        if allow
        else "已恢复禁止无密码远程登录安全策略（LimitBlankPasswordUse=1）"
    )
    _append_event_log(rdir, msg, level="warn" if allow else "info")
    diag = diagnose_environment(rdir)
    diag["repairedActions"] = [msg]
    return diag


def restore_default_settings(runtime_dir: Path | None = None) -> dict[str, Any]:
    """One-click restore of all Windows Child Session system settings modified by APtools
    back to the pre-repair snapshot (or Windows factory defaults)."""
    rdir = runtime_dir or default_runtime_dir()
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")

    if not _is_admin():
        script = str(Path(__file__).resolve())
        res = ct.windll.shell32.ShellExecuteW(
            None,
            "runas",
            sys.executable,
            f'-X utf8 "{script}" restore_defaults',
            None,
            0,
        )
        if res <= 32:
            raise RuntimeError("已取消或未能获取管理员权限")
        time.sleep(2.0)
        diag = diagnose_environment(rdir)
        diag["repairedActions"] = ["已通过管理员权限恢复子会话默认系统设置"]
        return diag

    restored: list[str] = []
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    # 1. Stop preview host and log off any active/orphan child sessions first
    try:
        st_before = inspect_status(rdir)
        if st_before.get("hostRunning") or int(st_before.get("activeChildSessionId") or 0) > 0:
            logoff_child_session(rdir)
            restored.append("已关闭并注销残留后台子会话")
    except Exception:
        pass

    backup_path = rdir / "settings_backup.json"
    backup: dict[str, Any] = {}
    if backup_path.is_file():
        try:
            data = json.loads(backup_path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                backup = data
        except Exception:
            backup = {}

    # 2. Restore Windows Child Sessions flag (default False)
    orig_child = bool(backup.get("childSessionsEnabled", False))
    try:
        wts = ct.WinDLL("wtsapi32", use_last_error=True)
        if wts.WTSEnableChildSessions(orig_child):
            restored.append(
                "已保持子会话权限原状态（开启）" if orig_child else "已关闭 Windows 子会话权限"
            )
    except Exception:
        pass

    # 3. Restore blank-password RDP policy (default 1 = restricted/secure)
    orig_blank = backup.get("LimitBlankPasswordUse")
    target_blank = 1 if orig_blank is None else int(orig_blank)
    if _write_reg_dword(
        "HKEY_LOCAL_MACHINE",
        r"SYSTEM\CurrentControlSet\Control\Lsa",
        "LimitBlankPasswordUse",
        target_blank,
    ):
        restored.append(
            f"已恢复空密码登录限制策略 (LimitBlankPasswordUse={target_blank})"
        )

    # 4. Restore or remove Terminal Services Hardware GPU policy (bEnumerateHWBeforeSW)
    if "bEnumerateHWBeforeSW" in backup and backup["bEnumerateHWBeforeSW"] is not None:
        val_gpu = int(backup["bEnumerateHWBeforeSW"])
        if _write_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services",
            "bEnumerateHWBeforeSW",
            val_gpu,
        ):
            restored.append(f"已恢复硬件 GPU 策略原值 (bEnumerateHWBeforeSW={val_gpu})")
    else:
        if _delete_reg_value(
            "HKEY_LOCAL_MACHINE",
            r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services",
            "bEnumerateHWBeforeSW",
        ):
            restored.append("已移除 APtools 写入的远程桌面硬件 GPU 策略")

    # 5. Restore Win11 PasswordLess / Windows Hello setting if modified
    orig_hello = backup.get("DevicePasswordLessBuildVersion")
    if orig_hello is not None:
        if _write_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device",
            "DevicePasswordLessBuildVersion",
            int(orig_hello),
        ):
            restored.append(f"已恢复 Windows Hello 登录策略原值 ({int(orig_hello)})")
    else:
        acct = _detect_account_info()
        cur_hello = _read_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device",
            "DevicePasswordLessBuildVersion",
            default=None,
        )
        if acct.get("accountType") in ("microsoft", "azuread") and cur_hello == 0:
            if _write_reg_dword(
                "HKEY_LOCAL_MACHINE",
                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device",
                "DevicePasswordLessBuildVersion",
                2,
            ):
                restored.append("已恢复微软账户默认 Windows Hello 登录策略")

    # 6. Restore RDP-Tcp fEnableWinStation ONLY if backup explicitly recorded 0
    if backup.get("fEnableWinStation") == 0:
        if _write_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp",
            "fEnableWinStation",
            0,
        ):
            restored.append("已恢复 RDP-Tcp 原始禁用状态 (fEnableWinStation=0)")

    # 7. Clear saved localhost RDP credentials
    deleted_creds: list[str] = []
    for target in ("TERMSRV/localhost", "localhost", "TERMSRV/127.0.0.1", "127.0.0.1"):
        try:
            proc = subprocess.run(
                ["cmdkey.exe", f"/delete:{target}"],
                capture_output=True,
                timeout=3.0,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                deleted_creds.append(target)
        except Exception:
            pass
    if deleted_creds:
        restored.append(f"已清除本机缓存凭据（{', '.join(deleted_creds)}）")

    # 8. Clean up temporary scheduled task & runtime marker files
    subprocess.run(
        ["schtasks.exe", "/Delete", "/F", "/TN", SYS_LAUNCH_TASK_NAME],
        capture_output=True,
        creationflags=creationflags,
    )
    for fname in ("reboot_hint.json", "status.json", "cmd.txt", "settings_backup.json", "prime_msa_cache.cmd"):
        p = rdir / fname
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    restored.append("已清理子会话缓存与临时计划任务")

    _append_event_log(rdir, "一键恢复子会话设置完成：" + "；".join(restored))
    diag = diagnose_environment(rdir)
    diag["repairedActions"] = restored
    return diag


def clear_saved_credentials(runtime_dir: Path | None = None) -> dict[str, Any]:
    """Delete stale cached localhost RDP credentials so Windows stops failing with '之前用于连接到 localhost 的凭据无法工作'."""
    rdir = runtime_dir or default_runtime_dir()
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    deleted: list[str] = []
    for target in ("TERMSRV/localhost", "localhost", "TERMSRV/127.0.0.1", "127.0.0.1"):
        try:
            proc = subprocess.run(
                ["cmdkey.exe", f"/delete:{target}"],
                capture_output=True,
                timeout=3.0,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                deleted.append(target)
        except Exception:
            pass
    msg = (
        f"已清除本机旧凭据（{', '.join(deleted)}），重新启动子会话时请输入正确账户密码"
        if deleted
        else "未发现残留的 localhost 凭据（如需重输密码，直接重新启动子会话即可）"
    )
    _append_event_log(rdir, msg)
    diag = diagnose_environment(rdir)
    diag["repairedActions"] = [msg]
    return diag


def prime_msa_password_cache(runtime_dir: Path | None = None) -> dict[str, Any]:
    """Launch an interactive runas console so Windows validates & caches the Microsoft Account password
    into local LSA without requiring a reboot or lock-screen sign-in."""
    rdir = runtime_dir or default_runtime_dir()
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")
    acct = _detect_account_info()
    login_hint = str(acct.get("loginHint") or acct.get("username") or "").strip()
    if not login_hint:
        raise RuntimeError("无法识别当前 Windows 登录账户名")

    # Best-effort disable 'Windows Hello only' lock first when elevated
    if acct.get("passwordlessHelloOnly") and _is_admin():
        _write_reg_dword(
            "HKEY_LOCAL_MACHINE",
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device",
            "DevicePasswordLessBuildVersion",
            0,
        )

    # Clear any stale localhost credential so next connect uses the freshly cached password
    creationflags_hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for target in ("TERMSRV/localhost", "localhost"):
        try:
            subprocess.run(["cmdkey.exe", f"/delete:{target}"], capture_output=True, timeout=2.0, creationflags=creationflags_hidden)
        except Exception:
            pass

    bat_path = rdir / "prime_msa_cache.cmd"
    rdir.mkdir(parents=True, exist_ok=True)
    safe_user = login_hint.replace('"', "").replace("&", "").replace("|", "").replace("<", "").replace(">", "")
    bat_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "title APtools 同步微软账户本机密码缓存\r\n"
        "echo ============================================================\r\n"
        "echo  APtools 后台子会话 · 同步微软账户本机密码缓存\r\n"
        "echo ============================================================\r\n"
        "echo.\r\n"
        f"echo 当前登录账户：{safe_user}\r\n"
        "echo 请在下方输入你的【微软账户网页密码】（不是 4 位 PIN 码），输入时屏幕不显示字符，输完按回车。\r\n"
        "echo.\r\n"
        f'runas /u:"{safe_user}" "cmd /c chcp 65001>nul & echo. & echo [验证成功] 微软账户密码已同步到本机缓存！现在可关闭此窗口，回到 APtools 启动子会话。 & echo. & pause"\r\n'
        "if errorlevel 1 (\r\n"
        "  echo.\r\n"
        "  echo [提示] 验证未通过。请确认输入的是微软官网密码（非 PIN），或按 Win+L 锁屏后点击「登录选项 - 密码」登录一次电脑。\r\n"
        "  echo.\r\n"
        "  pause\r\n"
        ")\r\n"
    )
    bat_path.write_text(bat_content, encoding="utf-8")
    subprocess.Popen(
        ["cmd.exe", "/c", "start", "APtools 同步微软密码缓存", "cmd.exe", "/c", str(bat_path)],
        cwd=str(rdir),
    )
    msg = f"已弹出密码缓存同步窗口（账户：{safe_user}），输入一次微软账户密码即可解决「凭据不工作」"
    _append_event_log(rdir, msg)
    diag = diagnose_environment(rdir)
    diag["repairedActions"] = [msg]
    return diag


def open_windows_settings(page: str) -> dict[str, Any]:
    """Open relevant Windows Settings page (signin options / activation / remote desktop)."""
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")
    uri_map = {
        "signin": "ms-settings:signinoptions",
        "activation": "ms-settings:activation",
        "rdp": "ms-settings:remotedesktop",
    }
    uri = uri_map.get(str(page or "").strip().lower())
    if not uri:
        raise RuntimeError(f"不支持的系统设置页面：{page}")
    os.startfile(uri)  # type: ignore[attr-defined]
    return {"ok": True, "uri": uri}


def reboot_computer(runtime_dir: Path | None = None) -> dict[str, Any]:
    """Schedule an immediate graceful Windows reboot after user confirmation."""
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")
    rdir = runtime_dir or default_runtime_dir()
    _append_event_log(rdir, "用户确认重启电脑以使子会话系统策略生效")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["shutdown.exe", "/r", "/t", "3", "/c", "APtools 子会话系统配置已生效，正在重启电脑"],
        capture_output=True,
        creationflags=creationflags,
    )
    if proc.returncode != 0:
        detail = _decode_console_output(proc.stderr or proc.stdout or b"")
        raise RuntimeError(f"触发重启失败：{detail or proc.returncode}")
    return {"ok": True}


def _tail_lines(path: Path, max_lines: int = 80, max_bytes: int = 1048576) -> list[str]:
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read()
        text = raw.decode("utf-8", errors="ignore")
        lines = text.splitlines()
        if size > max_bytes and lines:
            lines = lines[1:]
        return lines[-max_lines:]
    except Exception:
        return []


def _parse_ts_prefix(line: str) -> tuple[float, str, str]:
    m = re.match(r"^\[(\d{4}-\d{2}-\d{2}\s+(\d{2}:\d{2}:\d{2}))\]\s*(.*)$", line.strip())
    if not m:
        return 0.0, "", line.strip()
    try:
        dt = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        return dt.timestamp(), m.group(2), m.group(3)
    except Exception:
        return 0.0, m.group(2), m.group(3)


def read_background_logs(runtime_dir: Path | None = None, limit: int = 1000) -> dict[str, Any]:
    """Aggregate live background task & child-session logs so users can monitor without opening PiP."""
    rdir = runtime_dir or default_runtime_dir()
    base_dir = rdir.parent  # %APPDATA%\com.aptools.desktop
    st = inspect_status(rdir)
    sid = int(st.get("activeChildSessionId") or 0)

    # Single WTSEnumerateProcessesW pass for all process checks (reduces polling CPU)
    session_procs = _list_session_processes(sid) if sid > 0 else []
    game_running = any(("azurpromilia" in name.lower() or "promilia" in name.lower()) for _, name in session_procs)
    aptools_running = bool(st.get("aptoolsRunningInChild")) or any(
        name.lower() in ("aptools.exe", "azpr-tools.exe") for _, name in session_procs
    )
    py_workers = sum(1 for _, name in session_procs if name.lower() == "python.exe")

    entries: list[dict[str, Any]] = []

    # 1. Child Session lifecycle events & child-session summary reports
    # Even when the preview window is closed/disconnected, the child session remains active
    # as long as sid > 0 and APtools / game / python workers are running inside it.
    child_active = bool(
        st.get("connected")
        or st.get("hostRunning")
        or (sid > 0 and (aptools_running or game_running or py_workers > 0))
    )
    session_floor_ts = 0.0
    for raw in _tail_lines(rdir / "events.log", max_lines=200):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and obj.get("message"):
                ev_ts = float(obj.get("ts") or 0)
                if "启动后台子会话" in str(obj.get("message")) or "已连接" in str(obj.get("message")):
                    session_floor_ts = max(session_floor_ts, ev_ts)
                entries.append({
                    "ts": ev_ts,
                    "time": str(obj.get("time") or ""),
                    "source": str(obj.get("source") or "子会话"),
                    "level": str(obj.get("level") or "info"),
                    "message": str(obj.get("message")),
                })
        except Exception:
            continue

    # 2. Only merge live task logs when Child Session is active so main-desktop runs never mix in.
    if child_active:
        auto_dir = base_dir / "automation_logs"
        if auto_dir.is_dir():
            jsonl_files = sorted(
                (p for p in auto_dir.glob("*.jsonl") if not p.name.endswith(".events.jsonl")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if jsonl_files and jsonl_files[0].stat().st_mtime >= session_floor_ts - 2.0:
                newest = jsonl_files[0]
                for raw in _tail_lines(newest, max_lines=max(1500, int(limit) * 2), max_bytes=2097152):
                    try:
                        obj = json.loads(raw)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    ev = str(obj.get("ev") or obj.get("phase") or "")
                    if ev in ("flight_input", "move_input", "heartbeat"):
                        continue
                    msg = str(obj.get("message") or "").strip()
                    if not msg:
                        continue
                    ts = float(obj.get("ts") or newest.stat().st_mtime)
                    if session_floor_ts > 0 and ts < session_floor_ts:
                        continue
                    detail_parts: list[str] = []
                    stage = str(obj.get("stage") or "").strip()
                    if stage and stage not in msg:
                        detail_parts.append(stage)
                    seg = obj.get("segment")
                    if seg is not None:
                        detail_parts.append(f"段{int(seg) + 1}")
                    wp = obj.get("waypoint")
                    total_wp = obj.get("totalWaypoints")
                    if wp is not None and total_wp:
                        detail_parts.append(f"路点 {wp}/{total_wp}")
                    reason = str(obj.get("reason") or "").strip()
                    if reason and reason not in msg:
                        detail_parts.append(reason)
                    if detail_parts:
                        msg = f"{msg} · {' · '.join(detail_parts)}"
                    level = str(obj.get("level") or "info")
                    src = "自动刷闪" if "刷闪" in msg else "自动跑图"
                    entries.append({
                        "ts": ts,
                        "time": datetime.fromtimestamp(ts).strftime("%H:%M:%S") if ts > 0 else "",
                        "source": src,
                        "level": level if level in ("info", "warn", "error") else "info",
                        "message": msg[:240],
                    })

        # 3. Plain-text task logs (auto_boss, codex_scan, star_watcher)
        for fname, src_label in (
            ("auto_boss.log", "Boss/任务"),
            ("codex_scan.log", "图鉴扫描"),
            ("star_watcher.log", "星彩监控"),
        ):
            fpath = base_dir / fname
            if not fpath.is_file():
                continue
            fallback_ts = fpath.stat().st_mtime
            if session_floor_ts > 0 and fallback_ts < session_floor_ts:
                continue
            for raw in _tail_lines(fpath, max_lines=200):
                ts, tstr, body = _parse_ts_prefix(raw)
                if not body:
                    continue
                if ts <= 0:
                    ts = fallback_ts
                    tstr = datetime.fromtimestamp(ts).strftime("%H:%M:%S")
                if session_floor_ts > 0 and ts < session_floor_ts:
                    continue
                low = body.lower()
                lvl = "error" if ("error" in low or "失败" in body or "异常" in body) else "warn" if ("warn" in low or "警告" in body or "跳过" in body) else "info"
                entries.append({
                    "ts": ts,
                    "time": tstr,
                    "source": src_label,
                    "level": lvl,
                    "message": body[:240],
                })

    # Deduplicate consecutive identical messages and keep newest N ordered oldest->newest
    entries.sort(key=lambda e: e["ts"])
    deduped: list[dict[str, Any]] = []
    for item in entries:
        if deduped and deduped[-1]["message"] == item["message"] and deduped[-1]["source"] == item["source"] and abs(deduped[-1]["ts"] - item["ts"]) < 2.0:
            continue
        deduped.append(item)
    trimmed = deduped[-max(10, min(2000, int(limit))):]

    last_active_ts = trimmed[-1]["ts"] if trimmed else 0.0
    seconds_ago = int(max(0, time.time() - last_active_ts)) if last_active_ts > 0 else -1
    return {
        "sessionId": sid,
        "hostRunning": bool(st["hostRunning"]),
        "connected": bool(st["connected"]),
        "gameRunningInChild": game_running,
        "aptoolsRunningInChild": aptools_running,
        "activePythonWorkers": py_workers,
        "lastActivitySecondsAgo": seconds_ago,
        "entries": trimmed,
    }


def _enable_privileges(names: tuple[str, ...]) -> None:
    if sys.platform != "win32":
        return
    try:
        k32 = ct.WinDLL("kernel32", use_last_error=True)
        adv = ct.WinDLL("advapi32", use_last_error=True)
        k32.GetCurrentProcess.restype = wt.HANDLE
        k32.CloseHandle.argtypes = [wt.HANDLE]
        adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)]
        adv.OpenProcessToken.restype = wt.BOOL
        adv.LookupPrivilegeValueW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ct.POINTER(LUID)]
        adv.LookupPrivilegeValueW.restype = wt.BOOL
        adv.AdjustTokenPrivileges.argtypes = [
            wt.HANDLE,
            wt.BOOL,
            ct.c_void_p,
            wt.DWORD,
            ct.c_void_p,
            ct.c_void_p,
        ]
        adv.AdjustTokenPrivileges.restype = wt.BOOL

        htok = wt.HANDLE()
        if not adv.OpenProcessToken(
            k32.GetCurrentProcess(),
            TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
            ct.byref(htok),
        ):
            return
        try:
            for priv in names:
                luid = LUID()
                if adv.LookupPrivilegeValueW(None, priv, ct.byref(luid)):
                    tp = TOKEN_PRIVILEGES()
                    tp.PrivilegeCount = 1
                    tp.Privileges[0].Luid = luid
                    tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
                    adv.AdjustTokenPrivileges(htok, False, ct.byref(tp), 0, None, None)
        finally:
            k32.CloseHandle(htok)
    except Exception:
        pass


def _find_csc() -> Path | None:
    for p in CSC_CANDIDATES:
        if p.is_file():
            return p
    return None


def _decode_console_output(raw: bytes | str | None) -> str:
    """Decode csc.exe output without failing under PYTHONUTF8=1.

    csc.exe writes its messages in the system ANSI code page (GBK on Chinese
    Windows) even when the parent Python runs in UTF-8 mode.  Decoding that
    text as UTF-8 kills subprocess' reader thread and hides the real compiler
    error behind an empty "编译子会话宿主失败" message.
    """
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    for enc in ("mbcs", "utf-8", "gbk"):
        try:
            return raw.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace").strip()


def ensure_host_exe(runtime_dir: Path | None = None) -> Path:
    """Compile ChildSessionHost.cs once using Windows built-in .NET 4.x csc.exe."""
    rdir = runtime_dir or default_runtime_dir()
    bin_dir = rdir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe_path = bin_dir / "APtoolsChildSession.exe"
    hash_path = bin_dir / "APtoolsChildSession.sha256"

    if not HOST_CS.is_file():
        raise FileNotFoundError(f"未找到子会话宿主源码：{HOST_CS}")
    src_hash = hashlib.sha256(HOST_CS.read_bytes()).hexdigest()
    if exe_path.is_file() and hash_path.is_file():
        if hash_path.read_text(encoding="utf-8").strip() == src_hash:
            return exe_path

    csc = _find_csc()
    if csc is None:
        raise RuntimeError("未找到系统内置 .NET Framework 4.x 编译器 (csc.exe)")

    cmd = [
        str(csc),
        "/nologo",
        "/optimize+",
        "/target:winexe",
        "/platform:x64",
        # 源码固定为无 BOM 的 UTF-8；显式声明代码页，避免中文 Windows 的 csc
        # 按 GBK 解读导致 CS1010（常量中有换行符）编译失败。
        "/codepage:65001",
        "/out:APtoolsChildSession.exe",
        "/r:System.dll",
        "/r:System.Drawing.dll",
        "/r:System.Windows.Forms.dll",
        "/r:Microsoft.CSharp.dll",
        "/r:System.Core.dll",
        "ChildSessionHost.cs",
    ]
    # Framework csc rejects verbatim Windows paths (including Tauri's extended prefix).
    # Keep paths out of its argument parser and publish only a successful build.
    import tempfile
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryDirectory(prefix="ap-csc-") as tmp:
        stage = Path(tmp)
        (stage / "ChildSessionHost.cs").write_bytes(HOST_CS.read_bytes())
        proc = subprocess.run(cmd, cwd=stage, capture_output=True, creationflags=creationflags)
        built = stage / exe_path.name
        if proc.returncode != 0 or not built.is_file():
            detail = _decode_console_output(proc.stderr or proc.stdout or b"")[:400]
            raise RuntimeError(f"编译子会话宿主失败（csc 退出码 {proc.returncode}）：{detail}")
        # The system temp folder may be on another drive.
        with tempfile.TemporaryDirectory(dir=bin_dir, prefix="build-") as dest:
            pending = Path(dest) / exe_path.name
            pending.write_bytes(built.read_bytes())
            pending.replace(exe_path)

    hash_path.write_text(src_hash, encoding="utf-8")
    return exe_path


def _read_host_status(runtime_dir: Path) -> dict[str, Any]:
    sf = runtime_dir / "status.json"
    if not sf.is_file():
        return {}
    try:
        # C# Encoding.UTF8 writes a UTF-8 BOM by default; always decode with utf-8-sig.
        data = json.loads(sf.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return {}
        pid = int(data.get("pid") or 0)
        if not _pid_alive(pid):
            return {}
        return data
    except Exception:
        return {}


def inspect_status(runtime_dir: Path | None = None) -> dict[str, Any]:
    rdir = runtime_dir or default_runtime_dir()
    edition = _windows_edition()
    supported = edition.lower() not in ("core", "coren", "corecountryspecific", "coresinglelanguage", "home")
    mstscax = Path(r"C:\Windows\System32\mstscax.dll").is_file()
    csc_ok = _find_csc() is not None
    enabled = _wts_child_sessions_enabled()
    active_sid = _wts_active_child_session_id()
    cur_sid = _current_process_session_id()
    host = _read_host_status(rdir)
    host_running = bool(host.get("running")) and _pid_alive(int(host.get("pid") or 0))
    connected = bool(host.get("connected")) and host_running
    sid = int(active_sid or (host.get("sessionId") if connected else 0) or 0)
    in_child = bool(cur_sid > 0 and active_sid > 0 and cur_sid == active_sid)
    return {
        "osLabel": f"Windows {platform.release()} ({platform.version()})" if sys.platform == "win32" else platform.platform(),
        "edition": edition or "Unknown",
        "supportedEdition": bool(supported and sys.platform == "win32"),
        "isAdmin": _is_admin(),
        "childSessionsEnabled": enabled,
        "mstscaxAvailable": mstscax,
        "cscAvailable": csc_ok,
        "activeChildSessionId": sid,
        "currentSessionId": cur_sid,
        "runningInChildSession": in_child,
        "hostRunning": host_running,
        "connected": connected,
        "hostPid": int(host.get("pid") or 0) if host_running else 0,
        "hostHwnd": int(host.get("hwnd") or 0) if host_running else 0,
        "width": int(host.get("width") or 1920),
        "height": int(host.get("height") or 1080),
        "pip": bool(host.get("pip")) if host_running else False,
        "topmost": bool(host.get("topmost")) if host_running else False,
        "readonly": bool(host.get("readonly")) if host_running else False,
        "fullscreen": bool(host.get("fullscreen")) if host_running else False,
        "background": bool(host.get("background")) if host_running else False,
        "aptoolsRunningInChild": _is_aptools_running_in_session(sid) if sid > 0 else False,
        "state": str(host.get("state") or ("未启动" if not host_running else "连接中")),
        "error": str(host.get("error") or ""),
    }


def enable_child_sessions() -> dict[str, Any]:
    if sys.platform != "win32":
        raise RuntimeError("仅支持 Windows")
    if _wts_child_sessions_enabled():
        return inspect_status()
    if _is_admin():
        wts = ct.WinDLL("wtsapi32", use_last_error=True)
        if not wts.WTSEnableChildSessions(True):
            raise RuntimeError(f"WTSEnableChildSessions 失败 error={ct.get_last_error()}")
        return inspect_status()
    code = "import ctypes; ctypes.WinDLL('wtsapi32').WTSEnableChildSessions(True)"
    res = ct.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'-c "{code}"', None, 0)
    if res <= 32:
        raise RuntimeError("已取消或未能获取管理员权限")
    for _ in range(25):
        time.sleep(0.2)
        if _wts_child_sessions_enabled():
            break
    return inspect_status()


def _resolve_work_dir(target_exe: str) -> str:
    p = Path(target_exe)
    # Dev mode: .../src-tauri/target/debug/aptools.exe -> use repo root so engine/ resolves
    if p.name.lower() == "aptools.exe" and len(p.parents) >= 4:
        if p.parent.name.lower() in ("debug", "release") and p.parent.parent.name.lower() == "target":
            repo_root = p.parents[3]
            if (repo_root / "engine").is_dir():
                return str(repo_root)
    return str(p.parent) if p.parent.is_dir() else os.getcwd()


def _build_sys_launch_task_xml(python_exe: str, script_path: str, req_path: str) -> str:
    """Build locale-independent Task Scheduler XML running as NT AUTHORITY\\SYSTEM (S-1-5-18)."""
    cmd = xml_escape(python_exe)
    args = xml_escape(f'-X utf8 "{script_path}" _sys_launch --req "{req_path}"')
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <RegistrationInfo>\n"
        "    <Description>APtools Child Session Launcher</Description>\n"
        "  </RegistrationInfo>\n"
        "  <Triggers />\n"
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        "      <UserId>S-1-5-18</UserId>\n"
        "      <RunLevel>HighestAvailable</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>Parallel</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\n"
        "    <StartWhenAvailable>false</StartWhenAvailable>\n"
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\n"
        "    <ExecutionTimeLimit>PT1M</ExecutionTimeLimit>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>true</Hidden>\n"
        "  </Settings>\n"
        "  <Actions Context=\"Author\">\n"
        "    <Exec>\n"
        f"      <Command>{cmd}</Command>\n"
        f"      <Arguments>{args}</Arguments>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def _sys_spawn_in_session(
    session_id: int,
    target_exe: str,
    args: str = "",
    work_dir: str = "",
    prefer_elevated: bool = True,
    no_window: bool = False,
) -> int:
    """Run inside Session 0 as NT AUTHORITY\\SYSTEM to broker child-session startup.

    Uses WTSQueryUserToken(session_id) -> optional TokenLinkedToken (for elevated Admin
    inside Child Session) -> DuplicateTokenEx -> CreateEnvironmentBlock -> CreateProcessAsUserW
    with lpDesktop = 'winsta0\\\\default'. Calling CreateProcessAsUserW from Session 0 SYSTEM
    binds the new GUI process to session_id's own WinSta0\\Default (never 0xc0000142).
    """
    _enable_privileges((
        "SeTcbPrivilege",
        "SeAssignPrimaryTokenPrivilege",
        "SeIncreaseQuotaPrivilege",
        "SeImpersonatePrivilege",
        "SeDebugPrivilege",
    ))

    k32 = ct.WinDLL("kernel32", use_last_error=True)
    wts = ct.WinDLL("wtsapi32", use_last_error=True)
    adv = ct.WinDLL("advapi32", use_last_error=True)
    uenv = ct.WinDLL("userenv", use_last_error=True)

    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL

    wts.WTSQueryUserToken.argtypes = [wt.DWORD, ct.POINTER(wt.HANDLE)]
    wts.WTSQueryUserToken.restype = wt.BOOL

    adv.GetTokenInformation.argtypes = [
        wt.HANDLE,
        wt.DWORD,
        ct.c_void_p,
        wt.DWORD,
        ct.POINTER(wt.DWORD),
    ]
    adv.GetTokenInformation.restype = wt.BOOL
    adv.SetTokenInformation.argtypes = [wt.HANDLE, wt.DWORD, ct.c_void_p, wt.DWORD]
    adv.SetTokenInformation.restype = wt.BOOL
    adv.DuplicateTokenEx.argtypes = [
        wt.HANDLE,
        wt.DWORD,
        ct.c_void_p,
        wt.DWORD,
        wt.DWORD,
        ct.POINTER(wt.HANDLE),
    ]
    adv.DuplicateTokenEx.restype = wt.BOOL
    adv.CreateProcessAsUserW.argtypes = [
        wt.HANDLE,
        wt.LPCWSTR,
        wt.LPWSTR,
        ct.c_void_p,
        ct.c_void_p,
        wt.BOOL,
        wt.DWORD,
        ct.c_void_p,
        wt.LPCWSTR,
        ct.POINTER(STARTUPINFOW),
        ct.POINTER(PROCESS_INFORMATION),
    ]
    adv.CreateProcessAsUserW.restype = wt.BOOL

    uenv.CreateEnvironmentBlock.argtypes = [ct.POINTER(ct.c_void_p), wt.HANDLE, wt.BOOL]
    uenv.CreateEnvironmentBlock.restype = wt.BOOL
    uenv.DestroyEnvironmentBlock.argtypes = [ct.c_void_p]
    uenv.DestroyEnvironmentBlock.restype = wt.BOOL

    user_tok = wt.HANDLE()
    if not wts.WTSQueryUserToken(wt.DWORD(session_id), ct.byref(user_tok)):
        raise RuntimeError(f"WTSQueryUserToken(session={session_id}) 失败 error={ct.get_last_error()}")

    linked = wt.HANDLE()
    try:
        candidates: list[wt.HANDLE] = []
        ret_len = wt.DWORD(0)
        if prefer_elevated and adv.GetTokenInformation(
            user_tok,
            TOKEN_LINKED_TOKEN,
            ct.byref(linked),
            ct.sizeof(linked),
            ct.byref(ret_len),
        ) and linked.value:
            candidates.append(linked)
        candidates.append(user_tok)

        resolved_wd = work_dir or _resolve_work_dir(target_exe)
        cmd_str = f'"{target_exe}"' + (f" {args.strip()}" if args.strip() else "")
        last_err = 0

        for base_tok in candidates:
            dup = wt.HANDLE()
            if not adv.DuplicateTokenEx(
                base_tok,
                MAXIMUM_ALLOWED,
                None,
                SECURITY_IMPERSONATION,
                TOKEN_PRIMARY,
                ct.byref(dup),
            ):
                last_err = ct.get_last_error()
                continue

            try:
                tok_sid = wt.DWORD(0)
                sid_len = wt.DWORD(0)
                if adv.GetTokenInformation(dup, TOKEN_SESSION_ID, ct.byref(tok_sid), 4, ct.byref(sid_len)):
                    if int(tok_sid.value) != int(session_id):
                        target_sid = wt.DWORD(session_id)
                        adv.SetTokenInformation(dup, TOKEN_SESSION_ID, ct.byref(target_sid), 4)

                env_block = ct.c_void_p()
                has_env = bool(uenv.CreateEnvironmentBlock(ct.byref(env_block), dup, False))
                try:
                    si = STARTUPINFOW()
                    si.cb = ct.sizeof(STARTUPINFOW)
                    si.lpDesktop = "winsta0\\default"
                    si.dwFlags = STARTF_USESHOWWINDOW
                    si.wShowWindow = SW_SHOWNORMAL
                    pi = PROCESS_INFORMATION()
                    cmd_buf = ct.create_unicode_buffer(cmd_str)
                    flags = (
                        NORMAL_PRIORITY_CLASS
                        | (CREATE_UNICODE_ENVIRONMENT if has_env else 0)
                        | (CREATE_NO_WINDOW if no_window else 0)
                    )

                    ok = adv.CreateProcessAsUserW(
                        dup,
                        None,
                        cmd_buf,
                        None,
                        None,
                        False,
                        flags,
                        env_block if has_env else None,
                        resolved_wd,
                        ct.byref(si),
                        ct.byref(pi),
                    )
                    if ok:
                        new_pid = int(pi.dwProcessId)
                        if pi.hThread:
                            k32.CloseHandle(pi.hThread)
                        if pi.hProcess:
                            k32.CloseHandle(pi.hProcess)
                        return new_pid
                    last_err = ct.get_last_error()
                finally:
                    if has_env and env_block:
                        uenv.DestroyEnvironmentBlock(env_block)
            finally:
                k32.CloseHandle(dup)

        raise RuntimeError(f"CreateProcessAsUserW(session={session_id}) 失败 error={last_err}")
    finally:
        if linked.value:
            k32.CloseHandle(linked)
        k32.CloseHandle(user_tok)


def _handle_sys_launch(req_path_str: str) -> dict[str, Any]:
    req_path = Path(req_path_str)
    res_path = req_path.with_name(req_path.stem + "_res.json")
    try:
        req = json.loads(req_path.read_text(encoding="utf-8"))
        pid = _sys_spawn_in_session(
            session_id=int(req["sessionId"]),
            target_exe=str(req["exe"]),
            args=str(req.get("args") or ""),
            work_dir=str(req.get("workDir") or ""),
            prefer_elevated=bool(req.get("preferElevated", True)),
            no_window=bool(req.get("noWindow", False)),
        )
        out = {"ok": True, "pid": pid}
    except Exception as exc:
        out = {"ok": False, "error": str(exc)}
    try:
        res_path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return out


def _launch_via_system_task(
    session_id: int,
    target_exe: str,
    args: str,
    runtime_dir: Path,
    no_window: bool = False,
) -> int:
    """Trigger a one-shot NT AUTHORITY\\SYSTEM Task Scheduler job to spawn into session_id cleanly."""
    req_path = runtime_dir / "sys_launch_req.json"
    res_path = runtime_dir / "sys_launch_req_res.json"
    xml_path = runtime_dir / "sys_launch_task.xml"
    for p in (res_path, xml_path):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass

    req_payload = {
        "sessionId": int(session_id),
        "exe": target_exe,
        "args": args,
        "workDir": _resolve_work_dir(target_exe),
        "preferElevated": True,
        "noWindow": bool(no_window),
    }
    req_path.write_text(json.dumps(req_payload, ensure_ascii=False), encoding="utf-8")

    xml_text = _build_sys_launch_task_xml(
        sys.executable,
        str(Path(__file__).resolve()),
        str(req_path),
    )
    xml_path.write_bytes(xml_text.encode("utf-16"))

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        c_proc = subprocess.run(
            ["schtasks.exe", "/Create", "/F", "/TN", SYS_LAUNCH_TASK_NAME, "/XML", str(xml_path)],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="ignore",
            creationflags=creationflags,
        )
        if c_proc.returncode != 0:
            detail = (c_proc.stderr or c_proc.stdout or "").strip()
            raise RuntimeError(f"创建子会话拉起任务失败：{detail[:240]}")

        r_proc = subprocess.run(
            ["schtasks.exe", "/Run", "/TN", SYS_LAUNCH_TASK_NAME],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="ignore",
            creationflags=creationflags,
        )
        if r_proc.returncode != 0:
            detail = (r_proc.stderr or r_proc.stdout or "").strip()
            raise RuntimeError(f"触发子会话拉起任务失败：{detail[:240]}")

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if res_path.is_file():
                try:
                    data = json.loads(res_path.read_text(encoding="utf-8"))
                    if data.get("ok"):
                        return int(data.get("pid") or 0)
                    raise RuntimeError(str(data.get("error") or "子会话启动程序失败"))
                except json.JSONDecodeError:
                    pass
            time.sleep(0.15)
        raise RuntimeError("等待子会话启动程序超时")
    finally:
        try:
            subprocess.run(
                ["schtasks.exe", "/Delete", "/F", "/TN", SYS_LAUNCH_TASK_NAME],
                capture_output=True,
                creationflags=creationflags,
            )
        except Exception:
            pass


def _find_child_session_worker_pids(session_id: int, exclude_pids: set[int] | None = None) -> list[int]:
    """Find all APtools task worker python.exe PIDs running inside the given session."""
    if sys.platform != "win32" or session_id <= 0:
        return []
    exclude = set(exclude_pids or ())
    exclude.add(os.getpid())

    # Snapshot parent-child PID map via CreateToolhelp32Snapshot (works even across elevation)
    class PROCESSENTRY32W(ct.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ct.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ct.c_long),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    k32 = ct.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.Process32FirstW.argtypes = [wt.HANDLE, ct.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wt.BOOL
    k32.Process32NextW.argtypes = [wt.HANDLE, ct.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.ProcessIdToSessionId.argtypes = [wt.DWORD, ct.POINTER(wt.DWORD)]
    k32.ProcessIdToSessionId.restype = wt.BOOL

    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wt.HANDLE(-1).value:
        return []
    session_procs: dict[int, tuple[int, str]] = {}
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ct.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ct.byref(pe))
        while ok:
            pid = int(pe.th32ProcessID)
            sid = wt.DWORD(0)
            if k32.ProcessIdToSessionId(pid, ct.byref(sid)) and int(sid.value) == int(session_id):
                session_procs[pid] = (int(pe.th32ParentProcessID), str(pe.szExeFile))
            ok = k32.Process32NextW(snap, ct.byref(pe))
    finally:
        k32.CloseHandle(snap)

    # Exclude our own ancestor chain so we never terminate the caller
    cur = os.getpid()
    while cur in session_procs:
        exclude.add(cur)
        parent = session_procs[cur][0]
        if parent == cur or parent in exclude:
            break
        cur = parent

    aptools_pids = {
        pid for pid, (_ppid, name) in session_procs.items()
        if name.lower() in ("aptools.exe", "azpr-tools.exe")
    }
    # Collect python.exe descendants of aptools.exe in this session
    tree_roots = set(aptools_pids)
    workers: set[int] = set()
    changed = True
    while changed:
        changed = False
        for pid, (ppid, name) in session_procs.items():
            if pid in exclude or pid in workers:
                continue
            if ppid in tree_roots and name.lower() == "python.exe":
                workers.add(pid)
                tree_roots.add(pid)
                changed = True

    # Fallback: if a detached python.exe worker lost its parent link (rare), still catch python.exe
    # (never touches pythonw.exe background user tools like ImeStatusBarGuard / PeripheralBattery).
    if not workers:
        for pid, (_ppid, name) in session_procs.items():
            if pid not in exclude and name.lower() == "python.exe":
                workers.add(pid)
    return sorted(workers)


def _select_aptools_main_hwnd(candidates: list[dict[str, Any]]) -> int:
    """Pick the main APtools desktop window and strictly exclude HUD / overlay / tool windows."""
    banned_tokens = ("任务状态", "小地图", "覆盖", "悬浮", "hud", "overlay")
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000

    ranked: list[tuple[int, int, int]] = []
    for item in candidates:
        hwnd = int(item.get("hwnd") or 0)
        if hwnd <= 0:
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        low = title.lower()
        if any(tok in low for tok in banned_tokens):
            continue
        ex_style = int(item.get("exStyle") or 0)
        if ex_style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
            continue
        if not (title == "APtools" or title.startswith("APtools")):
            continue
        width = max(0, int(item.get("width") or 0))
        height = max(0, int(item.get("height") or 0))
        iconic = bool(item.get("iconic"))
        visible = bool(item.get("visible"))
        # Skip tiny auxiliary / hidden helper windows unless minimized
        if not iconic and (width < 400 or height < 280):
            continue
        score = 0
        if title == "APtools":
            score += 100
        if visible or iconic:
            score += 30
        if width >= 700 and height >= 450:
            score += 20
        ranked.append((score, width * height, hwnd))

    if not ranked:
        return 0
    ranked.sort(reverse=True)
    return ranked[0][2]


def _run_in_session_action(action: str) -> dict[str, Any]:
    """Executes INSIDE the Child Session desktop (WinSta0\\Default) to unlock cursor, pop APtools, or stop tasks."""
    u32 = ct.WinDLL("user32", use_last_error=True)
    k32 = ct.WinDLL("kernel32", use_last_error=True)
    u32.ClipCursor.argtypes = [ct.c_void_p]
    u32.ClipCursor.restype = wt.BOOL
    u32.ShowCursor.argtypes = [wt.BOOL]
    u32.ShowCursor.restype = ct.c_int
    u32.GetSystemMetrics.argtypes = [ct.c_int]
    u32.GetSystemMetrics.restype = ct.c_int
    u32.SetCursorPos.argtypes = [ct.c_int, ct.c_int]
    u32.SetCursorPos.restype = wt.BOOL
    u32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    u32.FindWindowW.restype = wt.HWND
    u32.ShowWindowAsync.argtypes = [wt.HWND, ct.c_int]
    u32.ShowWindowAsync.restype = wt.BOOL
    u32.IsIconic.argtypes = [wt.HWND]
    u32.IsIconic.restype = wt.BOOL
    u32.IsWindowVisible.argtypes = [wt.HWND]
    u32.IsWindowVisible.restype = wt.BOOL
    u32.GetWindowLongW.argtypes = [wt.HWND, ct.c_int]
    u32.GetWindowLongW.restype = ct.c_long
    u32.SetForegroundWindow.argtypes = [wt.HWND]
    u32.SetForegroundWindow.restype = wt.BOOL
    u32.BringWindowToTop.argtypes = [wt.HWND]
    u32.BringWindowToTop.restype = wt.BOOL
    u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT]
    u32.SetWindowPos.restype = wt.BOOL
    u32.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
    u32.GetWindowRect.restype = wt.BOOL
    u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
    u32.GetWindowTextW.restype = ct.c_int
    u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
    u32.GetWindowThreadProcessId.restype = wt.DWORD
    u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    u32.AttachThreadInput.restype = wt.BOOL
    u32.GetForegroundWindow.restype = wt.HWND
    u32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ct.POINTER(ct.c_size_t)]
    u32.SendMessageTimeoutW.restype = ct.c_size_t
    u32.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ct.c_size_t]
    u32.keybd_event.restype = None
    u32.mouse_event.argtypes = [wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ct.c_size_t]
    u32.mouse_event.restype = None
    k32.GetCurrentThreadId.restype = wt.DWORD

    # Always release any 3D game cursor confinement first
    u32.ClipCursor(None)
    u32.ShowCursor(True)

    def _is_responsive(hwnd_val: int) -> bool:
        if not hwnd_val:
            return False
        res_out = ct.c_size_t(0)
        # SMTO_ABORTIFHUNG (0x0002), 120ms timeout -> never deadlock on a busy/hung window
        return bool(u32.SendMessageTimeoutW(hwnd_val, 0, 0, 0, 0x0002, 120, ct.byref(res_out)))

    def _force_foreground(hwnd_val: int) -> None:
        if not hwnd_val:
            return
        fg = u32.GetForegroundWindow()
        fg_tid = u32.GetWindowThreadProcessId(fg, None) if (fg and _is_responsive(int(fg))) else 0
        cur_tid = k32.GetCurrentThreadId()
        attached = bool(fg_tid and fg_tid != cur_tid and u32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            u32.keybd_event(0x12, 0, 0x0002, 0)  # Alt-up unlocks foreground lock
            if u32.IsIconic(hwnd_val):
                u32.ShowWindowAsync(hwnd_val, 9)  # SW_RESTORE (non-blocking)
            else:
                u32.ShowWindowAsync(hwnd_val, 5)  # SW_SHOW (non-blocking)
            # SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW | SWP_ASYNCWINDOWPOS
            flags = 0x0001 | 0x0002 | 0x0040 | 0x4000
            u32.SetWindowPos(hwnd_val, wt.HWND(-1), 0, 0, 0, 0, flags)
            u32.SetWindowPos(hwnd_val, wt.HWND(-2), 0, 0, 0, 0, flags)
            u32.BringWindowToTop(hwnd_val)
            u32.SetForegroundWindow(hwnd_val)
        finally:
            if attached:
                u32.AttachThreadInput(cur_tid, fg_tid, False)

    if action == "stop_tasks":
        cur_sid = wt.DWORD(0)
        k32.ProcessIdToSessionId(os.getpid(), ct.byref(cur_sid))
        workers = _find_child_session_worker_pids(int(cur_sid.value))
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        k32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
        k32.TerminateProcess.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        killed: list[int] = []
        for wpid in workers:
            h = k32.OpenProcess(0x0001, False, int(wpid))  # PROCESS_TERMINATE
            if h:
                try:
                    if k32.TerminateProcess(h, 0):
                        killed.append(wpid)
                finally:
                    k32.CloseHandle(h)
        # Release any held movement / combat keys & mouse buttons so the character stops immediately
        for vk in (0x57, 0x41, 0x53, 0x44, 0x10, 0x11, 0x12, 0x20, 0x45, 0x51, 0x52, 0x46):
            u32.keybd_event(vk, 0, 0x0002, 0)
        u32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
        u32.mouse_event(0x0010, 0, 0, 0, 0)  # RIGHTUP
        u32.mouse_event(0x0040, 0, 0, 0, 0)  # MIDDLEUP
        u32.ClipCursor(None)
        u32.ShowCursor(True)
        return {"ok": True, "action": "stop_tasks", "killed": killed}

    if action == "pop_aptools":
        aptools_pids = set()
        cur_sid = wt.DWORD(0)
        k32.ProcessIdToSessionId(os.getpid(), ct.byref(cur_sid))
        for pid, name in _list_session_processes(int(cur_sid.value)):
            if name.lower() in ("aptools.exe", "azpr-tools.exe"):
                aptools_pids.add(pid)

        WNDENUMPROC = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        candidates: list[dict[str, Any]] = []

        def _cb(hwnd_val, _lparam):
            pid = wt.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd_val, ct.byref(pid))
            if int(pid.value) in aptools_pids:
                buf = ct.create_unicode_buffer(256)
                u32.GetWindowTextW(hwnd_val, buf, 256)
                title = buf.value.strip()
                if title:
                    rect = wt.RECT()
                    w = h = 0
                    if u32.GetWindowRect(hwnd_val, ct.byref(rect)):
                        w = max(0, int(rect.right - rect.left))
                        h = max(0, int(rect.bottom - rect.top))
                    candidates.append({
                        "hwnd": int(hwnd_val),
                        "title": title,
                        "exStyle": int(u32.GetWindowLongW(hwnd_val, -20)),
                        "visible": bool(u32.IsWindowVisible(hwnd_val)),
                        "iconic": bool(u32.IsIconic(hwnd_val)),
                        "width": w,
                        "height": h,
                    })
            return True

        cb = WNDENUMPROC(_cb)
        u32.EnumWindows(cb, 0)
        target_hwnd = _select_aptools_main_hwnd(candidates)
        if target_hwnd:
            _force_foreground(target_hwnd)
            rect = wt.RECT()
            if u32.GetWindowRect(target_hwnd, ct.byref(rect)) and rect.right > rect.left:
                u32.SetCursorPos((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
            else:
                u32.SetCursorPos(u32.GetSystemMetrics(0) // 2, u32.GetSystemMetrics(1) // 2)
            return {"ok": True, "found": True, "hwnd": target_hwnd}
        return {"ok": True, "found": False}

    if action == "show_cursor":
        # Activating Windows taskbar cleanly breaks any 3D game cursor lock & reveals cursor + taskbar
        tray = int(u32.FindWindowW("Shell_TrayWnd", None) or 0)
        if tray:
            _force_foreground(tray)
        u32.ClipCursor(None)
        u32.ShowCursor(True)
        cx = max(200, u32.GetSystemMetrics(0) // 2)
        cy = max(200, u32.GetSystemMetrics(1) // 2)
        u32.SetCursorPos(cx, cy)
        time.sleep(0.03)
        u32.SetCursorPos(cx + 12, cy + 8)
        return {"ok": True, "action": "show_cursor"}

    return {"ok": False, "error": f"unknown action: {action}"}


def _dispatch_in_session_action(action: str, runtime_dir: Path | None = None) -> dict[str, Any]:
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    sid = int(st.get("activeChildSessionId") or 0)
    if sid <= 0:
        raise RuntimeError("请先启动并连接后台子会话")
    script = str(Path(__file__).resolve())
    args = f'-X utf8 "{script}" _in_session_action --action {action}'
    if _is_admin():
        _launch_via_system_task(sid, sys.executable, args=args, runtime_dir=rdir, no_window=True)
        time.sleep(0.25)
        return inspect_status(rdir)
    params = f'-X utf8 "{script}" {action}'
    res = ct.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 0)
    if res <= 32:
        raise RuntimeError("需要管理员权限")
    time.sleep(0.6)
    return inspect_status(rdir)


def pop_aptools_in_child_session(aptools_exe: str = "", runtime_dir: Path | None = None) -> dict[str, Any]:
    """If APtools is already running in Child Session, pop it to foreground + unlock cursor; else launch it."""
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    sid = int(st.get("activeChildSessionId") or 0)
    if sid <= 0:
        raise RuntimeError("请先启动并连接后台子会话")
    if _is_aptools_running_in_session(sid):
        _append_event_log(rdir, f"已在子会话 #{sid} 前台弹出 APtools")
        return _dispatch_in_session_action("pop_aptools", rdir)
    if aptools_exe and Path(aptools_exe).is_file():
        _append_event_log(rdir, f"正在子会话 #{sid} 中启动 APtools")
        return launch_in_child_session(aptools_exe, runtime_dir=rdir)
    raise RuntimeError("子会话中尚未运行 APtools，请先提供 APtools 路径启动")


def show_cursor_in_child_session(runtime_dir: Path | None = None) -> dict[str, Any]:
    """Unlock any 3D game mouse trap and make the cursor + taskbar visible inside Child Session."""
    rdir = runtime_dir or default_runtime_dir()
    _append_event_log(rdir, "已触发解锁并显示子会话鼠标")
    return _dispatch_in_session_action("show_cursor", rdir)


def stop_tasks_in_child_session(runtime_dir: Path | None = None) -> dict[str, Any]:
    """Stop all running APtools automation workers inside the Child Session without closing the game or session."""
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    sid = int(st.get("activeChildSessionId") or 0)
    if sid <= 0:
        raise RuntimeError("当前没有运行中的后台子会话")
    before_workers = _find_child_session_worker_pids(sid)
    # Try terminating directly first if we have permission (instant), and also run in-session release_keys/stop_tasks
    if _is_admin():
        k32 = ct.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        k32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
        k32.TerminateProcess.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        for wpid in before_workers:
            h = k32.OpenProcess(0x0001, False, int(wpid))
            if h:
                try:
                    k32.TerminateProcess(h, 0)
                finally:
                    k32.CloseHandle(h)
    try:
        _dispatch_in_session_action("stop_tasks", rdir)
    except Exception:
        if not before_workers:
            raise
    after_workers = _find_child_session_worker_pids(sid)
    stopped_count = max(0, len(before_workers) - len(after_workers))
    if before_workers:
        _append_event_log(
            rdir,
            f"已结束子会话 #{sid} 中的 {stopped_count or len(before_workers)} 个后台自动任务并释放按键（游戏与子会话保持开启）",
            level="warn",
            source="子会话",
        )
    else:
        _append_event_log(
            rdir,
            f"已向子会话 #{sid} 发送结束运行并释放按键（当前无活跃自动任务）",
            level="info",
            source="子会话",
        )
    return inspect_status(rdir)


def append_external_log(
    message: str,
    level: str = "info",
    source: str = "总结报告",
    runtime_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist a task summary or status message into child session events.log."""
    rdir = runtime_dir or default_runtime_dir()
    text = str(message or "").strip()
    if text:
        for line in text.splitlines():
            clean = line.strip()
            if clean:
                _append_event_log(rdir, clean, level=level or "info", source=source or "总结报告")
    return {"ok": True}


def exit_if_in_child_session(runtime_dir: Path | None = None) -> dict[str, Any]:
    """If the current process is running inside a Windows Child Session, cleanly log off that child session."""
    rdir = runtime_dir or default_runtime_dir()
    cur_sid = _current_process_session_id()
    active_sid = _wts_active_child_session_id()
    in_child = bool(sys.platform == "win32" and cur_sid > 0 and active_sid > 0 and cur_sid == active_sid)
    if not in_child:
        return {
            "loggedOff": False,
            "inChildSession": False,
            "sessionId": cur_sid,
            "message": "当前不在子会话中，未执行退出子会话",
        }
    _append_event_log(rdir, f"任务已完成，正在自动退出子会话 #{cur_sid}", level="info", source="子会话")
    # Schedule detached delayed logoff (~0.8s) so JSON stdout and logs flush before session teardown.
    code = (
        f"import ctypes, time; time.sleep(0.8); "
        f"ctypes.WinDLL('wtsapi32').WTSLogoffSession(None, {cur_sid}, False)"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    return {
        "loggedOff": True,
        "inChildSession": True,
        "sessionId": cur_sid,
        "message": f"已触发自动退出子会话 #{cur_sid}",
    }


def logoff_child_session(runtime_dir: Path | None = None, *, expected_sid: int | None = None) -> dict[str, Any]:
    """Disconnect preview window and cleanly log off the Windows Child Session to free RAM/GPU."""
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    sid = _confirmed_child_id()
    parent = _current_process_session_id()
    if expected_sid is not None and (expected_sid <= 0 or sid != expected_sid):
        raise RuntimeError("预览对应的子会话已变化，取消注销")
    if sid == 0 and not st.get("activeChildSessionId") and not st.get("hostRunning"):
        for name in ("status.json", "cmd.txt"):
            (rdir / name).unlink(missing_ok=True)
        return inspect_status(rdir)
    if not 0 < sid < 0xFFFFFFFF or not 0 < parent < 0xFFFFFFFF or sid == parent:
        raise RuntimeError("未确认独立后台子会话，已取消结束运行")
    if int(st.get("activeChildSessionId") or 0) != sid:
        raise RuntimeError("后台子会话已变化，请刷新后重试")
    # Disconnecting the RDP viewer first can make the child disappear from the
    # active query before logoff. Always request logoff while its identity is known.
    wts = ct.WinDLL("wtsapi32", use_last_error=True)
    wts.WTSLogoffSession.argtypes = [wt.HANDLE, wt.DWORD, wt.BOOL]
    wts.WTSLogoffSession.restype = wt.BOOL
    if _confirmed_child_id() != sid:
        raise RuntimeError("后台子会话已变化，请刷新后重试")
    if not wts.WTSLogoffSession(None, wt.DWORD(sid), False):
        raise RuntimeError(f"结束子会话 #{sid} 失败 (error={ct.get_last_error()})")
    if st["hostRunning"] and _confirmed_child_id() in (0, sid):
        send_host_command("stop", rdir)
    for _ in range(30):
        if _confirmed_child_id() != sid and not _list_session_processes(sid, strict=True):
            break
        time.sleep(0.2)
    else:
        raise RuntimeError(f"子会话 #{sid} 仍在退出，请稍后刷新状态")
    _append_event_log(rdir, f"后台子会话 #{sid} 已结束")
    return inspect_status(rdir)


def launch_in_child_session(
    target_exe: str,
    args: str = "",
    runtime_dir: Path | None = None,
) -> dict[str, Any]:
    """Launch an application inside the active Child Session (APtools or game)."""
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    sid = int(st.get("activeChildSessionId") or 0)
    if sid <= 0:
        raise RuntimeError("请先启动并连接后台子会话")
    target = str(target_exe or "").strip()
    if not target:
        raise RuntimeError("未提供要启动的程序路径")
    if not Path(target).is_file():
        raise RuntimeError(f"找不到要启动的程序：{target}")

    # Direct launch of AzurPromilia.exe requires -start=azurpromilia_launcher.
    if Path(target).name.lower() in ("azurpromilia.exe", "azurpromiliajp.exe", "azurpromiliatw.exe"):
        if "-start=azurpromilia_launcher" not in args:
            args = f"{args} -start=azurpromilia_launcher".strip()

    if _is_admin():
        _launch_via_system_task(sid, target, args=args, runtime_dir=rdir)
        _append_event_log(rdir, f"已在子会话 #{sid} 中启动 {Path(target).name}")
        time.sleep(0.4)
        return inspect_status(rdir)

    # Non-admin fallback: request one-time UAC elevation to run this exact launch command
    script = str(Path(__file__).resolve())
    params = f'-X utf8 "{script}" launch --exe "{target}"'
    if args.strip():
        escaped_args = args.strip().replace('"', '\\"')
        params += f' --args "{escaped_args}"'
    res = ct.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 0)
    if res <= 32:
        raise RuntimeError("需要管理员权限才能在子会话中拉起程序，请以管理员身份运行 APtools")
    time.sleep(1.2)
    return inspect_status(rdir)


def start_child_session(
    width: int = 1920,
    height: int = 1080,
    runtime_dir: Path | None = None,
    aptools_exe: str = "",
    auto_launch_aptools: bool = False,
    mute_audio: bool = True,
) -> dict[str, Any]:
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    if not st["supportedEdition"]:
        raise RuntimeError(f"当前系统版本 ({st['edition']}) 不支持原生子会话，需 Windows 专业版/企业版/教育版")
    if not st["childSessionsEnabled"]:
        st = enable_child_sessions()
        if not st["childSessionsEnabled"]:
            raise RuntimeError("请先允许管理员权限以启用 Windows 子会话")

    if st["hostRunning"]:
        send_host_command("focus", rdir)
        cur = inspect_status(rdir)
    else:
        exe_path = ensure_host_exe(rdir)
        status_file = rdir / "status.json"
        cmd_file = rdir / "cmd.txt"
        for p in (status_file, cmd_file):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

        launch_cmd = [
            str(exe_path),
            "--width", str(int(width)),
            "--height", str(int(height)),
            "--audio-mode", "2" if mute_audio else "0",
            "--status-file", str(status_file),
            "--cmd-file", str(cmd_file),
            "--python-exe", sys.executable,
            "--manager-script", str(Path(__file__).resolve()),
        ]
        acct = _detect_account_info()
        login_hint = str(acct.get("loginHint") or "").strip()
        if login_hint:
            launch_cmd.extend(["--username", login_hint])
        if aptools_exe and Path(aptools_exe).is_file():
            launch_cmd.extend(["--aptools-exe", aptools_exe])

        subprocess.Popen(launch_cmd, cwd=str(exe_path.parent))
        _append_event_log(rdir, f"启动后台子会话预览 ({width}×{height})")

        cur = inspect_status(rdir)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            cur = inspect_status(rdir)
            if cur["connected"] or cur["error"]:
                break
            time.sleep(0.25)

    # Auto-launch APtools inside the Child Session once desktop shell is ready
    if (
        auto_launch_aptools
        and aptools_exe
        and Path(aptools_exe).is_file()
        and cur.get("connected")
        and not cur.get("error")
    ):
        sid = int(cur.get("activeChildSessionId") or 0)
        if sid > 0 and not _is_aptools_running_in_session(sid):
            shell_deadline = time.monotonic() + 8.0
            while time.monotonic() < shell_deadline:
                if _find_session_shell_pids(sid):
                    break
                time.sleep(0.3)
            if _find_session_shell_pids(sid):
                auto_err = ""
                try:
                    launch_in_child_session(aptools_exe, runtime_dir=rdir)
                except Exception as exc:
                    auto_err = str(exc)
                cur = inspect_status(rdir)
                if auto_err and not cur.get("error"):
                    cur["error"] = auto_err

    return cur


def send_host_command(command: str, runtime_dir: Path | None = None) -> dict[str, Any]:
    rdir = runtime_dir or default_runtime_dir()
    st = inspect_status(rdir)
    if not st["hostRunning"]:
        return st
    cmd_file = rdir / "cmd.txt"
    cmd_file.write_text(command.strip(), encoding="utf-8")
    if command.strip() in ("stop", "disconnect"):
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not inspect_status(rdir)["hostRunning"]:
                break
            time.sleep(0.2)
    else:
        time.sleep(0.3)
    return inspect_status(rdir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("diagnose")
    sub.add_parser("repair")
    sub.add_parser("restore_defaults")
    p_bp = sub.add_parser("set_blank_password")
    p_bp_grp = p_bp.add_mutually_exclusive_group(required=True)
    p_bp_grp.add_argument("--allow", action="store_true")
    p_bp_grp.add_argument("--restrict", action="store_true")
    sub.add_parser("clear_credentials")
    sub.add_parser("prime_msa_cache")
    p_os = sub.add_parser("open_settings")
    p_os.add_argument("--page", required=True)
    sub.add_parser("reboot")
    p_logs = sub.add_parser("logs")
    p_logs.add_argument("--limit", type=int, default=80)
    sub.add_parser("enable")
    sub.add_parser("build")
    p_start = sub.add_parser("start")
    p_start.add_argument("--width", type=int, default=1920)
    p_start.add_argument("--height", type=int, default=1080)
    p_start.add_argument("--aptools-exe", default="")
    p_start.add_argument("--auto-launch-aptools", action="store_true")
    p_start.add_argument("--audio-on", action="store_true")
    sub.add_parser("stop")
    sub.add_parser("logoff").add_argument("--expected-sid", type=int)
    sub.add_parser("exit_if_child")
    p_alog = sub.add_parser("append_log")
    p_alog.add_argument("--source", default="总结报告")
    p_alog.add_argument("--level", default="info")
    p_alog.add_argument("--message", required=True)
    sub.add_parser("focus")
    sub.add_parser("pip")
    sub.add_parser("pip_on")
    sub.add_parser("pip_off")
    sub.add_parser("topmost")
    sub.add_parser("topmost_on")
    sub.add_parser("topmost_off")
    sub.add_parser("readonly")
    sub.add_parser("readonly_on")
    sub.add_parser("readonly_off")
    sub.add_parser("fullscreen")
    sub.add_parser("fullscreen_on")
    sub.add_parser("fullscreen_off")
    sub.add_parser("background")
    sub.add_parser("background_on")
    sub.add_parser("background_off")
    sub.add_parser("show_cursor")
    sub.add_parser("stop_tasks")
    p_pop = sub.add_parser("pop_aptools")
    p_pop.add_argument("--exe", default="")
    p_launch = sub.add_parser("launch")
    p_launch.add_argument("--exe", required=True)
    p_launch.add_argument("--args", default="")
    p_sys = sub.add_parser("_sys_launch")
    p_sys.add_argument("--req", required=True)
    p_isa = sub.add_parser("_in_session_action")
    p_isa.add_argument("--action", required=True)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "status":
            out = inspect_status()
        elif args.cmd == "diagnose":
            out = diagnose_environment()
        elif args.cmd == "repair":
            out = repair_environment()
        elif args.cmd == "restore_defaults":
            out = restore_default_settings()
        elif args.cmd == "set_blank_password":
            out = set_blank_password_policy(allow=bool(args.allow))
        elif args.cmd == "clear_credentials":
            out = clear_saved_credentials()
        elif args.cmd == "prime_msa_cache":
            out = prime_msa_password_cache()
        elif args.cmd == "open_settings":
            out = open_windows_settings(args.page)
        elif args.cmd == "reboot":
            out = reboot_computer()
        elif args.cmd == "logs":
            out = read_background_logs(limit=args.limit)
        elif args.cmd == "enable":
            out = enable_child_sessions()
        elif args.cmd == "build":
            exe = ensure_host_exe()
            out = {"ok": True, "exe": str(exe)}
        elif args.cmd == "start":
            out = start_child_session(
                width=args.width,
                height=args.height,
                aptools_exe=args.aptools_exe,
                auto_launch_aptools=bool(args.auto_launch_aptools),
                mute_audio=not bool(args.audio_on),
            )
        elif args.cmd == "logoff":
            out = logoff_child_session(expected_sid=args.expected_sid)
        elif args.cmd == "exit_if_child":
            out = exit_if_in_child_session()
        elif args.cmd == "append_log":
            out = append_external_log(args.message, level=args.level, source=args.source)
        elif args.cmd == "show_cursor":
            out = show_cursor_in_child_session()
        elif args.cmd == "stop_tasks":
            out = stop_tasks_in_child_session()
        elif args.cmd == "pop_aptools":
            out = pop_aptools_in_child_session(args.exe)
        elif args.cmd in (
            "stop",
            "focus",
            "pip",
            "pip_on",
            "pip_off",
            "topmost",
            "topmost_on",
            "topmost_off",
            "readonly",
            "readonly_on",
            "readonly_off",
            "fullscreen",
            "fullscreen_on",
            "fullscreen_off",
            "background",
            "background_on",
            "background_off",
        ):
            out = send_host_command(args.cmd)
        elif args.cmd == "launch":
            out = launch_in_child_session(args.exe, args.args)
        elif args.cmd == "_sys_launch":
            out = _handle_sys_launch(args.req)
        elif args.cmd == "_in_session_action":
            out = _run_in_session_action(args.action)
        else:
            raise RuntimeError(f"unknown cmd: {args.cmd}")
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
