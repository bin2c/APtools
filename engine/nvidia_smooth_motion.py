"""NVIDIA Smooth Motion (AI Frame Generation) detector & toggler via official NVAPI DRS.

Configures NVIDIA Driver Profile Settings (DRS) directly through ``nvapi64.dll`` for
``AzurPromilia.exe`` (no third-party tools required):
  - ``0xB0D384C0``: Smooth Motion - Enable (0 = Off, 1 = On)
  - ``0xB0CC0875``: Smooth Motion - Enabled APIs (0x7 = DX12 | DX11 | Vulkan)

Supports RTX 40 / 50 series GPUs on GeForce Driver >= 571.86 (RTX 40 requires >= 580/590).
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import (
    CFUNCTYPE,
    POINTER,
    Structure,
    Union,
    byref,
    c_byte,
    c_char,
    c_int32,
    c_uint32,
    c_void_p,
    c_wchar,
)
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

# Official NVIDIA Profile Inspector / NVAPI DRS setting IDs for Smooth Motion
DRS_ID_SMOOTH_MOTION_ENABLE = 0xB0D384C0
DRS_ID_SMOOTH_MOTION_APIS = 0xB0CC0875
SMOOTH_MOTION_APIS_ALL = 0x00000007  # DX12 (1) | DX11 (2) | Vulkan (4)

NVAPI_UNICODE_STRING_MAX = 2048
NVAPI_BINARY_DATA_MAX = 4096
NVDRS_DWORD_TYPE = 0  # NVDRS_DWORD_TYPE = 0 in nvapi.h

# Official NVAPI interface query IDs
_FN_INITIALIZE = 0x0150E828
_FN_SYS_GET_DRIVER_VER = 0x2926AAAD
_FN_DRS_CREATE_SESSION = 0x0694D52E
_FN_DRS_DESTROY_SESSION = 0xDAD9CFF8
_FN_DRS_LOAD_SETTINGS = 0x375DBD6B
_FN_DRS_SAVE_SETTINGS = 0xFCBC7E14
_FN_DRS_FIND_APP_BY_NAME = 0xEEE566B2
_FN_DRS_FIND_PROFILE_BY_NAME = 0x7E4A9A0B
_FN_DRS_CREATE_PROFILE = 0xCC176068
_FN_DRS_CREATE_APPLICATION = 0x4347A9DE
_FN_DRS_GET_SETTING_EX = 0xEA99498D
_FN_DRS_GET_SETTING = 0x73BF8338
_FN_DRS_SET_SETTING_EX = 0x8A2CF5F5
_FN_DRS_SET_SETTING = 0x577DD202
_FN_DRS_DELETE_PROFILE_SETTING_EX = 0xD20D29DF
_FN_DRS_DELETE_PROFILE_SETTING = 0xE4A26362

DEFAULT_APP_NAMES = ("AzurPromilia.exe", "AzurPromilia_Win64.exe", "AzurPromilia-Win64-Shipping.exe")
DEFAULT_PROFILE_NAME = "Azur Promilia"


class _NVDRS_BINARY_SETTING(Structure):
    _fields_ = [("valueLength", c_uint32), ("valueData", c_byte * NVAPI_BINARY_DATA_MAX)]


class _NVDRS_SETTING_UNION(Union):
    _fields_ = [
        ("u32Value", c_uint32),
        ("binaryValue", _NVDRS_BINARY_SETTING),
        ("wszValue", c_wchar * NVAPI_UNICODE_STRING_MAX),
    ]


class _NVDRS_SETTING(Structure):
    _fields_ = [
        ("version", c_uint32),
        ("settingName", c_wchar * NVAPI_UNICODE_STRING_MAX),
        ("settingId", c_uint32),
        ("settingType", c_uint32),
        ("settingLocation", c_uint32),
        ("isCurrentPredefined", c_uint32),
        ("isPredefinedValid", c_uint32),
        ("predefined", _NVDRS_SETTING_UNION),
        ("current", _NVDRS_SETTING_UNION),
    ]


class _NVDRS_APPLICATION_V1(Structure):
    _fields_ = [
        ("version", c_uint32),
        ("isPredefined", c_uint32),
        ("appName", c_wchar * NVAPI_UNICODE_STRING_MAX),
        ("userFriendlyName", c_wchar * NVAPI_UNICODE_STRING_MAX),
        ("launcher", c_wchar * NVAPI_UNICODE_STRING_MAX),
    ]


class _NVDRS_PROFILE(Structure):
    _fields_ = [
        ("version", c_uint32),
        ("profileName", c_wchar * NVAPI_UNICODE_STRING_MAX),
        ("gpuSupport", c_uint32),
        ("isPredefined", c_uint32),
        ("numOfApps", c_uint32),
        ("numOfSettings", c_uint32),
    ]


_SETTING_VER = ctypes.sizeof(_NVDRS_SETTING) | (1 << 16)
_APP_VER = ctypes.sizeof(_NVDRS_APPLICATION_V1) | (1 << 16)
_PROFILE_VER = ctypes.sizeof(_NVDRS_PROFILE) | (1 << 16)


class _NvApiClient:
    def __init__(self) -> None:
        self._dll = ctypes.WinDLL("nvapi64.dll")
        self._qi = self._dll.nvapi_QueryInterface
        self._qi.restype = c_void_p
        self._qi.argtypes = [c_uint32]
        self.initialize = self._bind(_FN_INITIALIZE, c_int32, [])
        self.get_driver_ver = self._bind(_FN_SYS_GET_DRIVER_VER, c_int32, [POINTER(c_uint32), POINTER(c_char)])
        self.create_session = self._bind(_FN_DRS_CREATE_SESSION, c_int32, [POINTER(c_void_p)])
        self.destroy_session = self._bind(_FN_DRS_DESTROY_SESSION, c_int32, [c_void_p])
        self.load_settings = self._bind(_FN_DRS_LOAD_SETTINGS, c_int32, [c_void_p])
        self.save_settings = self._bind(_FN_DRS_SAVE_SETTINGS, c_int32, [c_void_p])
        self.find_app = self._bind(
            _FN_DRS_FIND_APP_BY_NAME, c_int32, [c_void_p, POINTER(c_wchar), POINTER(c_void_p), c_void_p]
        )
        self.find_profile = self._bind(
            _FN_DRS_FIND_PROFILE_BY_NAME, c_int32, [c_void_p, POINTER(c_wchar), POINTER(c_void_p)]
        )
        self.create_profile = self._bind(
            _FN_DRS_CREATE_PROFILE, c_int32, [c_void_p, c_void_p, POINTER(c_void_p)]
        )
        self.create_app = self._bind(
            _FN_DRS_CREATE_APPLICATION, c_int32, [c_void_p, c_void_p, c_void_p]
        )
        self.get_setting = self._bind_fallback(
            _FN_DRS_GET_SETTING_EX, _FN_DRS_GET_SETTING, c_int32, [c_void_p, c_void_p, c_uint32, c_void_p, POINTER(c_uint32)]
        )
        self.set_setting = self._bind_fallback(
            _FN_DRS_SET_SETTING_EX, _FN_DRS_SET_SETTING, c_int32, [c_void_p, c_void_p, c_void_p, c_uint32, c_uint32]
        )
        self.delete_setting = self._bind_fallback(
            _FN_DRS_DELETE_PROFILE_SETTING_EX, _FN_DRS_DELETE_PROFILE_SETTING, c_int32, [c_void_p, c_void_p, c_uint32]
        )
        st = self.initialize()
        if st != 0:
            raise RuntimeError(f"NvAPI_Initialize failed ({st})")

    def _bind(self, fid: int, restype: Any, argtypes: list[Any]):
        ptr = self._qi(fid)
        if not ptr:
            raise RuntimeError(f"NVAPI function {hex(fid)} unavailable")
        return CFUNCTYPE(restype, *argtypes)(ptr)

    def _bind_fallback(self, primary_fid: int, fallback_fid: int, restype: Any, argtypes: list[Any]):
        ptr = self._qi(primary_fid) or self._qi(fallback_fid)
        if not ptr:
            raise RuntimeError(f"NVAPI function {hex(primary_fid)}/{hex(fallback_fid)} unavailable")
        return CFUNCTYPE(restype, *argtypes)(ptr)

    def driver_version(self) -> tuple[int, str]:
        ver = c_uint32(0)
        branch = (c_char * 64)()
        if self.get_driver_ver(byref(ver), branch) == 0 and ver.value > 0:
            major = ver.value // 100
            minor = ver.value % 100
            return int(ver.value), f"{major}.{minor:02d}"
        return 0, ""


def _detect_nvidia_gpu_name() -> str | None:
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA' } | Select-Object -First 1 -ExpandProperty Name)",
            ],
            creationflags=0x08000000,
            timeout=5,
            text=True,
            encoding="utf-8",
            errors="ignore",
        ).strip()
        return out or None
    except Exception:
        return None


def _evaluate_support(gpu_name: str | None, driver_num: int) -> tuple[bool, str]:
    if not gpu_name:
        return False, "未检测到 NVIDIA 独立显卡"
    m = re.search(r"RTX\s*(\d{4})", gpu_name, re.IGNORECASE)
    if not m:
        return False, f"当前显卡（{gpu_name}）不支持 Smooth Motion（需 RTX 40/50 系）"
    model = int(m.group(1))
    if model < 4000:
        return False, f"{gpu_name} 不支持 Smooth Motion（需 RTX 40/50 系）"
    min_drv = 57186 if model >= 5000 else 58000
    if driver_num > 0 and driver_num < min_drv:
        need = "571.86" if model >= 5000 else "580.00+"
        return False, f"驱动版本过低（当前 {driver_num // 100}.{driver_num % 100:02d}，需 {need}）"
    return True, ""


def _candidate_exe_names(exe_path: str | None) -> list[str]:
    names: list[str] = []
    if exe_path:
        base = Path(exe_path).name.strip()
        if base:
            names.append(base)
    for n in DEFAULT_APP_NAMES:
        if n.lower() not in [x.lower() for x in names]:
            names.append(n)
    return names


def _find_or_create_profile(
    nv: _NvApiClient, h_session: c_void_p, exe_path: str | None, *, create: bool
) -> tuple[c_void_p | None, str]:
    names = _candidate_exe_names(exe_path)
    for exe_name in names:
        h_prof = c_void_p()
        app = _NVDRS_APPLICATION_V1()
        app.version = _APP_VER
        buf = ctypes.create_unicode_buffer(exe_name, NVAPI_UNICODE_STRING_MAX)
        if nv.find_app(h_session, buf, byref(h_prof), byref(app)) == 0 and h_prof.value:
            return h_prof, exe_name
    if not create:
        return None, names[0]

    # Try existing custom profile by name first, otherwise create a dedicated one
    h_prof = c_void_p()
    pbuf = ctypes.create_unicode_buffer(DEFAULT_PROFILE_NAME, NVAPI_UNICODE_STRING_MAX)
    if nv.find_profile(h_session, pbuf, byref(h_prof)) != 0 or not h_prof.value:
        prof = _NVDRS_PROFILE()
        prof.version = _PROFILE_VER
        prof.profileName = DEFAULT_PROFILE_NAME
        st = nv.create_profile(h_session, byref(prof), byref(h_prof))
        if st != 0 or not h_prof.value:
            raise RuntimeError(f"创建 NVIDIA 游戏配置文件失败 (NVAPI={st})")

    target_exe = names[0]
    app = _NVDRS_APPLICATION_V1()
    app.version = _APP_VER
    app.isPredefined = 0
    app.appName = target_exe
    app.userFriendlyName = "蓝色星原：旅谣"
    st = nv.create_app(h_session, h_prof, byref(app))
    # NVAPI_EXECUTABLE_ALREADY_IN_USE (-166) is fine if already attached
    if st not in (0, -166):
        raise RuntimeError(f"绑定 {target_exe} 到 NVIDIA 配置文件失败 (NVAPI={st})")
    return h_prof, target_exe


def _read_u32_setting(nv: _NvApiClient, h_session: c_void_p, h_prof: c_void_p, setting_id: int) -> int | None:
    s = _NVDRS_SETTING()
    s.version = _SETTING_VER
    x = c_uint32(0)
    if nv.get_setting(h_session, h_prof, setting_id, byref(s), byref(x)) == 0:
        return int(s.current.u32Value)
    return None


def _write_u32_setting(nv: _NvApiClient, h_session: c_void_p, h_prof: c_void_p, setting_id: int, value: int) -> None:
    s = _NVDRS_SETTING()
    s.version = _SETTING_VER
    s.settingId = setting_id
    s.settingType = NVDRS_DWORD_TYPE
    s.settingLocation = 0
    s.isCurrentPredefined = 0
    s.current.u32Value = int(value)
    st = nv.set_setting(h_session, h_prof, byref(s), 0, 0)
    if st != 0:
        raise RuntimeError(f"写入 NVIDIA DRS 项 {hex(setting_id)} 失败 (NVAPI={st})")


def get_status(exe_path: str | None = None) -> dict[str, Any]:
    gpu_name = _detect_nvidia_gpu_name()
    try:
        nv = _NvApiClient()
    except Exception as exc:
        return {
            "ok": True,
            "gpuName": gpu_name,
            "driverVersion": "",
            "supported": False,
            "enabled": False,
            "reason": f"未检测到可用 NVAPI 驱动（{exc}）" if gpu_name else "未检测到 NVIDIA 独立显卡",
        }
    drv_num, drv_str = nv.driver_version()
    supported, reason = _evaluate_support(gpu_name, drv_num)
    enabled = False
    matched_app = None
    h_session = c_void_p()
    if nv.create_session(byref(h_session)) == 0:
        try:
            if nv.load_settings(h_session) == 0:
                h_prof, matched_app = _find_or_create_profile(nv, h_session, exe_path, create=False)
                if h_prof is not None:
                    val = _read_u32_setting(nv, h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE)
                    enabled = (val == 1)
        finally:
            nv.destroy_session(h_session)
    return {
        "ok": True,
        "gpuName": gpu_name,
        "driverVersion": drv_str,
        "supported": supported,
        "enabled": enabled,
        "matchedApp": matched_app,
        "reason": reason,
    }


def set_smooth_motion(enable: bool, exe_path: str | None = None) -> dict[str, Any]:
    gpu_name = _detect_nvidia_gpu_name()
    nv = _NvApiClient()
    drv_num, drv_str = nv.driver_version()
    supported, reason = _evaluate_support(gpu_name, drv_num)
    if enable and not supported:
        raise RuntimeError(reason or "当前显卡或驱动不支持 NVIDIA Smooth Motion AI 插帧")

    h_session = c_void_p()
    st = nv.create_session(byref(h_session))
    if st != 0:
        raise RuntimeError(f"无法打开 NVIDIA 驱动配置会话 (NVAPI={st})")
    try:
        st = nv.load_settings(h_session)
        if st != 0:
            raise RuntimeError(f"无法读取 NVIDIA 驱动配置 (NVAPI={st})")
        h_prof, matched_app = _find_or_create_profile(nv, h_session, exe_path, create=enable)
        if enable:
            assert h_prof is not None
            _write_u32_setting(nv, h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE, 1)
            # Leaving 0xB0CC0875 unset allows all APIs (DX12+DX11+Vulkan); delete any explicit 0 blacklist.
            nv.delete_setting(h_session, h_prof, DRS_ID_SMOOTH_MOTION_APIS)
        elif h_prof is not None:
            # Cleanly restore default by removing override (fall back to setting 0 if delete fails)
            del_st = nv.delete_setting(h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE)
            if del_st not in (0, -160):
                _write_u32_setting(nv, h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE, 0)
            nv.delete_setting(h_session, h_prof, DRS_ID_SMOOTH_MOTION_APIS)
        st = nv.save_settings(h_session)
        if st != 0:
            raise RuntimeError(f"保存 NVIDIA 驱动配置失败 (NVAPI={st})，请确认已以管理员权限运行 APtools")
    finally:
        nv.destroy_session(h_session)

    after = get_status(exe_path)
    if enable and not after.get("enabled"):
        raise RuntimeError("写入后复核未生效，请检查 NVIDIA App 或驱动版本")
    if enable:
        msg = f"已为 {matched_app} 开启 NVIDIA AI 插帧（Smooth Motion · {gpu_name or 'RTX'} / 驱动 {drv_str}），重启游戏生效"
    else:
        msg = f"已关闭 {matched_app or 'AzurPromilia.exe'} 的 NVIDIA AI 插帧（恢复驱动默认，重启游戏生效）"
    return {**after, "message": msg}


def main() -> None:
    parser = argparse.ArgumentParser(description="NVIDIA Smooth Motion DRS helper")
    parser.add_argument("action", choices=("status", "enable", "disable"))
    parser.add_argument("--exe", default=None)
    args = parser.parse_args()
    try:
        if args.action == "status":
            res = get_status(args.exe)
        elif args.action == "enable":
            res = set_smooth_motion(True, args.exe)
        else:
            res = set_smooth_motion(False, args.exe)
        print(json.dumps(res, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
