"""APtools 实时坐标与朝向前置引擎（自研，不依赖第三方定位引擎）。

构成：
  1. 定位：geo_locator.TerrainTracker —— 固定几何 ROI + TM_CCOEFF_NORMED 掩膜匹配，
     配合小地图可见性判定、雾区判定与多级校验（分数 / 峰唯一性 / 时间一致性）。
  2. 采集：WGC 后台窗口捕获，DWM 边框裁切，PrintWindow 与前台截图兜底。
  3. 通信：JSON-Lines over stdout/stdin，与 Rust 侧 tracker.rs 对接。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
import importlib.abc
import importlib.util
import json
import math
from math import atan2, ceil, degrees, hypot
import os
from pathlib import Path
import sys
import threading
import time
import traceback

import cv2
import numpy as np
from PIL import Image, ImageGrab
from geo_locator import TerrainMatch, TerrainTracker

_LAST_DUMP = [0.0]  # 调试用：未定位时每 5 秒落一张 ROI 图

# ── Win32 64-bit safe bindings (aligned with ShinyHelper/auto_keys.py) ──────
USER32 = ct.WinDLL("user32", use_last_error=True)
GDI32 = ct.WinDLL("gdi32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)

try:
    ct.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        USER32.SetProcessDPIAware()
    except Exception:
        pass

ENUM_PROC = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
USER32.EnumWindows.argtypes = (ENUM_PROC, wt.LPARAM)
USER32.EnumWindows.restype = wt.BOOL
USER32.IsWindow.argtypes = (wt.HWND,)
USER32.IsWindow.restype = wt.BOOL
USER32.IsWindowVisible.argtypes = (wt.HWND,)
USER32.IsWindowVisible.restype = wt.BOOL
USER32.IsIconic.argtypes = (wt.HWND,)
USER32.IsIconic.restype = wt.BOOL
USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.GetClientRect.restype = wt.BOOL
USER32.ClientToScreen.argtypes = (wt.HWND, ct.POINTER(wt.POINT))
USER32.ClientToScreen.restype = wt.BOOL
USER32.GetForegroundWindow.restype = wt.HWND
USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
USER32.GetWindowThreadProcessId.restype = wt.DWORD
USER32.GetDC.argtypes = (wt.HWND,)
USER32.GetDC.restype = wt.HDC
USER32.ReleaseDC.argtypes = (wt.HWND, wt.HDC)
USER32.ReleaseDC.restype = ct.c_int
USER32.PrintWindow.argtypes = (wt.HWND, wt.HDC, wt.UINT)
USER32.PrintWindow.restype = wt.BOOL

GDI32.CreateCompatibleDC.argtypes = (wt.HDC,)
GDI32.CreateCompatibleDC.restype = wt.HDC
GDI32.CreateCompatibleBitmap.argtypes = (wt.HDC, ct.c_int, ct.c_int)
GDI32.CreateCompatibleBitmap.restype = wt.HBITMAP
GDI32.SelectObject.argtypes = (wt.HDC, wt.HGDIOBJ)
GDI32.SelectObject.restype = wt.HGDIOBJ
GDI32.DeleteObject.argtypes = (wt.HGDIOBJ,)
GDI32.DeleteObject.restype = wt.BOOL
GDI32.DeleteDC.argtypes = (wt.HDC,)
GDI32.DeleteDC.restype = wt.BOOL
GDI32.GetDIBits.argtypes = (
    wt.HDC,
    wt.HBITMAP,
    wt.UINT,
    wt.UINT,
    ct.c_void_p,
    ct.c_void_p,
    wt.UINT,
)
GDI32.GetDIBits.restype = ct.c_int

KERNEL32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
KERNEL32.OpenProcess.restype = wt.HANDLE
KERNEL32.QueryFullProcessImageNameW.argtypes = (
    wt.HANDLE,
    wt.DWORD,
    wt.LPWSTR,
    ct.POINTER(wt.DWORD),
)
KERNEL32.QueryFullProcessImageNameW.restype = wt.BOOL
KERNEL32.CloseHandle.argtypes = (wt.HANDLE,)
KERNEL32.CloseHandle.restype = wt.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GAME_EXES = ("azurpromilia.exe", "azurpromilia_win64.exe", "azurpromilia-win64-shipping.exe")
EXCLUDED_EXE_KEYWORDS = ("aptools", "azprtools", "apbettermap", "launcher", "updater", "crash", "helper")
REGIONS = ("xysg", "fls", "xll")
TRACK_PERIOD = 0.05
# 大地图（M）打开时用更快的采样：缩放/拖动发生在两帧之间，20Hz 会让线条明显落后。
BIGMAP_TRACK_PERIOD = 0.033


def is_game_exe_name(exe_name: str) -> bool:
    low = exe_name.strip().lower()
    if not low or any(k in low for k in EXCLUDED_EXE_KEYWORDS):
        return False
    return low in GAME_EXES or "azurpromilia" in low or "promilia" in low
APMAP_CANDIDATES = tuple(
    p
    for p in (
        Path(os.environ["APTOOLS_APMAP_EXE"]) if os.environ.get("APTOOLS_APMAP_EXE") else None,
        Path(__file__).resolve().parent / "APbetterMap.exe",
        Path(__file__).resolve().parent.parent / "APbetterMap.exe",
    )
    if p is not None
)


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def get_process_exe_name(pid: int) -> str:
    handle = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ct.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if KERNEL32.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        KERNEL32.CloseHandle(handle)


def visible_client(hwnd: int | None) -> tuple[int, int, int, int] | None:
    if not hwnd or not USER32.IsWindow(hwnd) or USER32.IsIconic(hwnd):
        return None
    bounds = wt.RECT()
    origin = wt.POINT()
    if not USER32.GetClientRect(hwnd, ct.byref(bounds)) or not USER32.ClientToScreen(
        hwnd, ct.byref(origin)
    ):
        return None
    width, height = bounds.right - bounds.left, bounds.bottom - bounds.top
    if width >= 320 and height >= 180:
        return origin.x, origin.y, width, height
    return None


def find_game_window() -> int | None:
    """Return the largest visible game client window handle, or None."""
    candidates: list[tuple[int, int]] = []

    def visit(hwnd, _lparam):
        if USER32.IsWindowVisible(hwnd):
            pid = wt.DWORD(0)
            USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            if pid.value and is_game_exe_name(get_process_exe_name(pid.value)):
                rect = visible_client(hwnd)
                area = rect[2] * rect[3] if rect else 0
                candidates.append((area, int(hwnd)))
        return True

    USER32.EnumWindows(ENUM_PROC(visit), 0)
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


# ── Read-only APbetterMap bsm.locator bridge (from ShinyHelper/run.py) ──────
class APMapModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Read-only loader for APbetterMap's bsm.* locator modules."""

    def __init__(self, executable: Path):
        from PyInstaller.archive.readers import CArchiveReader

        self.directory = executable.parent
        self.archive = CArchiveReader(str(executable)).open_embedded_archive("PYZ.pyz")

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] not in {"bsm", "mss"} or fullname not in self.archive.toc:
            return None
        package = self.archive.toc[fullname][0] == 1
        origin = self.directory.joinpath(*fullname.split("."))
        origin = origin / "__init__.py" if package else origin.with_suffix(".py")
        return importlib.util.spec_from_file_location(
            fullname, origin, loader=self, submodule_search_locations=[] if package else None
        )

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        exec(self.archive.extract(module.__name__), module.__dict__)
        if module.__name__ == "bsm.mapdata":
            module.ROOT = self.directory


def try_init_bsm_engine(explicit_exe: str | None = None):
    """Attempt to initialize APbetterMap's high-speed dual-scale bsm.locator."""
    exe: Path | None = None
    if explicit_exe:
        p = Path(explicit_exe)
        if p.is_file():
            exe = p
    if exe is None:
        for cand in APMAP_CANDIDATES:
            if cand.is_file():
                exe = cand
                break
    if exe is None:
        return None

    try:
        if not any(
            isinstance(loader, APMapModules) and loader.directory == exe.parent
            for loader in sys.meta_path
        ):
            sys.meta_path.insert(0, APMapModules(exe))

        from bsm import calibrate, heading, locator, mapdata  # type: ignore

        maps = {}
        cache = exe.parent / "maps" / "cache"
        for key in REGIONS:
            if not (cache / f"{key}_z7_d8.png").is_file():
                continue
            data = mapdata.MapData.__new__(mapdata.MapData)
            data.region, data.cache = key, cache
            data._load_cache()
            maps[key] = data
        if not maps:
            return None

        matcher = locator.Matcher(maps)
        settings_path = exe.parent / "config.json"
        calibration = {}
        if settings_path.is_file():
            try:
                calibration = json.loads(settings_path.read_text(encoding="utf-8-sig")).get(
                    "calibration", {}
                )
            except Exception:
                calibration = {}

        return {
            "exe": exe,
            "calibrate": calibrate,
            "heading": heading,
            "locator": locator,
            "matcher": matcher,
            "calibration": calibration,
        }
    except Exception:
        return None


class BigMapAligner:
    """Detect whether the in-game M big map ('冒险地图') is open and compute its exact viewport."""

    def __init__(self, maps: dict[str, np.ndarray]):
        self.orb = cv2.ORB_create(nfeatures=1000, scaleFactor=1.2, nlevels=8)
        self.bf = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.ref_features: dict[str, tuple[list, np.ndarray, float]] = {}
        self.ref_grays: dict[str, np.ndarray] = {}
        self.prev_gray_roi: np.ndarray | None = None
        self._prev_motion_gray: np.ndarray | None = None
        for region, bgr in maps.items():
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            self.ref_grays[region] = gray
            # Primary d8 (1024x1024) + upscaled 1.5x (1536x1536) for zoomed-in M map matching
            kp1, des1 = self.orb.detectAndCompute(gray, None)
            if des1 is not None and len(kp1) >= 40:
                self.ref_features[f"{region}:1"] = (kp1, des1, 8.0)
            up = cv2.resize(gray, (1536, 1536), interpolation=cv2.INTER_CUBIC)
            kp2, des2 = self.orb.detectAndCompute(up, None)
            if des2 is not None and len(kp2) >= 40:
                self.ref_features[f"{region}:1.5"] = (kp2, des2, 8.0 / 1.5)

    def reset_motion(self) -> None:
        self.prev_gray_roi = None
        self._prev_motion_gray = None

    def track_motion(self, frame: np.ndarray, current_state: dict) -> dict | None:
        """连续 3-DOF（缩放+平移）跟踪，供大地图每帧调用。

        与 ``track_pan_delta`` 的区别：先对上一帧/当前帧的中央地图区做稀疏 LK，
        用 ``estimateAffinePartial2D`` 求相似变换，因此滚轮缩放不会被漏掉，
        也不会像模板倍率那样只能跳档。特征点不足或拟合不合理时返回 None，
        调用方继续走原来的平移/模板兜底。
        """
        prep = self._prepare_gray(frame)
        if prep is None:
            return None
        gray, w, h = prep
        prev = self._prev_motion_gray
        self._prev_motion_gray = gray
        if prev is None or prev.shape != gray.shape:
            return None

        x0, y0 = int(w * 0.14), int(h * 0.12)
        x1, y1 = int(w * 0.78), int(h * 0.86)
        roi_prev, roi_cur = prev[y0:y1, x0:x1], gray[y0:y1, x0:x1]
        if min(roi_prev.shape) < 40:
            return None

        pts = cv2.goodFeaturesToTrack(
            roi_prev, maxCorners=180, qualityLevel=0.01, minDistance=10, blockSize=7
        )
        if pts is None or len(pts) < 18:
            return None
        p0 = pts.reshape(-1, 1, 2).astype(np.float32)
        p1, st1, _ = cv2.calcOpticalFlowPyrLK(
            roi_prev, roi_cur, p0, None, winSize=(21, 21), maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01),
        )
        if p1 is None:
            return None
        p0b, st2, _ = cv2.calcOpticalFlowPyrLK(
            roi_cur, roi_prev, p1, None, winSize=(21, 21), maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01),
        )
        if p0b is None:
            return None
        fb = np.linalg.norm(p0b.reshape(-1, 2) - p0.reshape(-1, 2), axis=1)
        keep = ((st1.ravel() == 1) & (st2.ravel() == 1) & (fb < 0.6))
        if int(keep.sum()) < 16:
            return None

        src = p0[keep].reshape(-1, 2)
        dst = p1[keep].reshape(-1, 2)
        matrix, inliers = cv2.estimateAffinePartial2D(
            src, dst, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=1500
        )
        if matrix is None or inliers is None:
            return None
        inlier_mask = inliers.ravel().astype(bool)
        if int(inlier_mask.sum()) < 14:
            return None

        a = float(np.hypot(matrix[0, 0], matrix[1, 0]))
        rot = abs(math.atan2(float(matrix[1, 0]), float(matrix[0, 0])))
        if not (0.80 <= a <= 1.25) or rot > 0.0175:
            return None
        residual = float(np.median(np.linalg.norm(
            (src[inlier_mask] @ matrix[:, :2].T + matrix[:, 2]) - dst[inlier_mask], axis=1)))
        if residual > 1.0:
            return None

        # 让纯平移兜底与当前帧保持同一基准，避免 LK 成功期间它的历史 ROI 变旧。
        self.prev_gray_roi = gray[int(h * 0.16):int(h * 0.82), int(w * 0.16):int(w * 0.72)].copy()

        k_old = float(current_state["worldSpanX"]) / max(1.0, float(w))
        k_new = k_old / a
        if not (250.0 <= k_new * w <= 24000.0):
            return None
        span_x = k_new * w
        span_y = k_new * h
        center_x = (float(current_state["centerX"])
                    - float(matrix[0, 2]) * k_new
                    + (w * 0.5) * (k_new - k_old))
        center_y = (float(current_state["centerY"])
                    - float(matrix[1, 2]) * k_new
                    + (h * 0.5) * (k_new - k_old))
        if not (-2000.0 <= center_x <= 10192.0 and -2000.0 <= center_y <= 10192.0):
            return None
        return {
            **current_state,
            "centerX": round(center_x, 1),
            "centerY": round(center_y, 1),
            "worldSpanX": round(span_x, 1),
            "worldSpanY": round(span_y, 1),
            "inliers": int(inlier_mask.sum()),
        }


    def _prepare_gray(self, frame: np.ndarray) -> tuple[np.ndarray, int, int] | None:
        orig_h, orig_w = frame.shape[:2]
        if orig_w < 320 or orig_h < 180:
            return None
        ds = min(1.0, 720.0 / float(orig_w))
        if ds < 0.98:
            small = cv2.resize(frame, (round(orig_w * ds), round(orig_h * ds)), interpolation=cv2.INTER_AREA)
        else:
            small = frame
        h, w = small.shape[:2]
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        return gray, w, h

    def track_pan_delta(self, frame: np.ndarray, current_state: dict) -> tuple[dict | None, bool]:
        """Instant 1.5ms screen-space pan tracker. Returns (updated_state_or_None, is_scene_cut)."""
        prep = self._prepare_gray(frame)
        if prep is None or self.prev_gray_roi is None:
            return None, False
        gray, w, h = prep
        roi = gray[int(h * 0.16) : int(h * 0.82), int(w * 0.16) : int(w * 0.72)]
        if roi.shape != self.prev_gray_roi.shape or roi.size < 400:
            return None, False

        diff = float(np.mean(cv2.absdiff(roi, self.prev_gray_roi)))
        if diff < 0.8:
            return current_state, False

        try:
            (dx_px, dy_px), resp = cv2.phaseCorrelate(
                self.prev_gray_roi.astype(np.float32),
                roi.astype(np.float32),
            )
        except Exception:
            return None, False

        self.prev_gray_roi = roi.copy()
        if resp < 0.12 or math.hypot(dx_px, dy_px) > w * 0.35:
            # Large sudden frame change with no phase correlation indicates M map was closed
            return None, diff >= 20.0

        world_per_small_px_x = float(current_state["worldSpanX"]) / max(1.0, float(w))
        world_per_small_px_y = float(current_state["worldSpanY"]) / max(1.0, float(h))
        return (
            {
                **current_state,
                "centerX": round(float(current_state["centerX"]) - dx_px * world_per_small_px_x, 1),
                "centerY": round(float(current_state["centerY"]) - dy_px * world_per_small_px_y, 1),
            },
            False,
        )

    def track_zoom_local(self, frame: np.ndarray, current_state: dict) -> dict | None:
        """Fast multi-scale template fallback around current viewport when wheel zoom outpaces ORB."""
        reg = current_state.get("region")
        ref_gray = self.ref_grays.get(reg) if reg else None
        prep = self._prepare_gray(frame)
        if ref_gray is None or prep is None:
            return None
        gray, w, h = prep
        # Central clean map ROI (avoids outer HUD & zoom bar)
        rx1, ry1, rx2, ry2 = int(w * 0.22), int(h * 0.18), int(w * 0.72), int(h * 0.78)
        roi = gray[ry1:ry2, rx1:rx2]
        rw, rh = roi.shape[1], roi.shape[0]
        if rw < 60 or rh < 40:
            return None

        cur_span_x = float(current_state["worldSpanX"])
        cur_cx = float(current_state["centerX"])
        cur_cy = float(current_state["centerY"])
        best_val = 0.45
        best_state = None

        # Test scale factors covering wheel zoom in/out around current zoom
        for mult in (0.72, 0.84, 0.92, 1.0, 1.09, 1.20, 1.35):
            cand_span_x = cur_span_x * mult
            if not (450.0 <= cand_span_x <= 18000.0):
                continue
            cand_span_y = cand_span_x * (float(h) / max(1.0, float(w)))
            tpl_w = max(24, round((cand_span_x * (rw / float(w))) / 8.0))
            tpl_h = max(18, round((cand_span_y * (rh / float(h))) / 8.0))
            if tpl_w >= 512 or tpl_h >= 512:
                continue
            tpl = cv2.resize(roi, (tpl_w, tpl_h), interpolation=cv2.INTER_AREA)

            # Search within local +/- 180 d8 px around predicted center
            cx_d8 = round(cur_cx / 8.0)
            cy_d8 = round(cur_cy / 8.0)
            pad_x = max(tpl_w // 2 + 48, 120)
            pad_y = max(tpl_h // 2 + 48, 120)
            x0 = max(0, cx_d8 - pad_x)
            y0 = max(0, cy_d8 - pad_y)
            x1 = min(1024, cx_d8 + pad_x)
            y1 = min(1024, cy_d8 + pad_y)
            search_patch = ref_gray[y0:y1, x0:x1]
            if search_patch.shape[0] <= tpl_h + 2 or search_patch.shape[1] <= tpl_w + 2:
                continue

            res = cv2.matchTemplate(search_patch, tpl, cv2.TM_CCOEFF_NORMED)
            _, val, _, (px, py) = cv2.minMaxLoc(res)
            if val > best_val:
                best_val = float(val)
                roi_center_d8_x = x0 + px + tpl_w * 0.5
                roi_center_d8_y = y0 + py + tpl_h * 0.5
                roi_offset_x_frac = ((rx1 + rx2) * 0.5) / float(w) - 0.5
                roi_offset_y_frac = ((ry1 + ry2) * 0.5) / float(h) - 0.5
                new_cx = roi_center_d8_x * 8.0 - roi_offset_x_frac * cand_span_x
                new_cy = roi_center_d8_y * 8.0 - roi_offset_y_frac * cand_span_y
                best_state = {
                    "open": True,
                    "region": reg,
                    "centerX": round(new_cx, 1),
                    "centerY": round(new_cy, 1),
                    "worldSpanX": round(cand_span_x, 1),
                    "worldSpanY": round(cand_span_y, 1),
                    "inliers": 20,
                }
        if best_state is not None:
            self.prev_gray_roi = gray[int(h * 0.16) : int(h * 0.82), int(w * 0.16) : int(w * 0.72)].copy()
        return best_state

    def align(self, frame: np.ndarray, preferred_region: str | None = None) -> dict | None:
        if not self.ref_features:
            return None
        prep = self._prepare_gray(frame)
        if prep is None:
            return None
        gray, w, h = prep
        roi_slice = gray[int(h * 0.16) : int(h * 0.82), int(w * 0.16) : int(w * 0.72)]

        # Mask out outer HUD chrome (top bar, bottom zoom bar, right info panel)
        mask = np.zeros((h, w), dtype=np.uint8)
        mask[int(h * 0.09) : int(h * 0.88), int(w * 0.09) : int(w * 0.88)] = 255
        kp_s, des_s = self.orb.detectAndCompute(gray, mask)
        if des_s is None or len(kp_s) < 24:
            return None

        order = list(self.ref_features.keys())
        if preferred_region:
            order.sort(key=lambda k: 0 if k.startswith(f"{preferred_region}:") else 1)

        best: dict | None = None
        for key in order:
            region = key.split(":", 1)[0]
            kp_m, des_m, world_per_ref_px = self.ref_features[key]
            try:
                matches = self.bf.knnMatch(des_s, des_m, k=2)
            except Exception:
                continue
            good = [m for pair in matches if len(pair) == 2 for m, n in (pair,) if m.distance < 0.82 * n.distance]
            if len(good) < 10:
                continue
            pts_s = np.float32([kp_s[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
            pts_m = np.float32([kp_m[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
            M, inl = cv2.estimateAffinePartial2D(pts_s, pts_m, method=cv2.RANSAC, ransacReprojThreshold=5.5)
            if M is None or inl is None:
                continue
            inliers = int(inl.sum())
            rot_deg = abs(math.degrees(math.atan2(float(M[1, 0]), float(M[0, 0]))))
            # In-game map never rotates: tight zero-rotation fits (<=1.5 deg) are valid from 10+ inliers
            min_inliers = 10 if rot_deg <= 1.5 else 22
            if rot_deg > 3.0 or inliers < min_inliers:
                continue
            scale_ref_per_px = math.hypot(float(M[0, 0]), float(M[0, 1]))
            world_per_small_px = scale_ref_per_px * world_per_ref_px
            world_span_x = world_per_small_px * w
            world_span_y = world_per_small_px * h
            if not (250.0 <= world_span_x <= 24000.0):
                continue
            c_m = M @ np.array([w / 2.0, h / 2.0, 1.0])
            cx = float(c_m[0]) * world_per_ref_px
            cy = float(c_m[1]) * world_per_ref_px
            if not (-2000.0 <= cx <= 10192.0 and -2000.0 <= cy <= 10192.0):
                continue
            cand = {
                "open": True,
                "region": region,
                "centerX": round(cx, 1),
                "centerY": round(cy, 1),
                "worldSpanX": round(world_span_x, 1),
                "worldSpanY": round(world_span_y, 1),
                "inliers": inliers,
            }
            if best is None or inliers > best["inliers"]:
                best = cand
            if inliers >= 32:
                break
        if best is not None:
            # Only the consumer may commit motion history for an accepted frame.
            best["_pan_roi"] = roi_slice.copy()
        return best


class BigMapStabilizer:
    """大地图位姿稳定器：静止时锁死（零抖动），真实拖动/缩放时 1:1 直通（零拖尾）。

    只调 ``centerX / centerY / worldSpanX / worldSpanY``，不改变 open/region。
    阈值按屏幕像素算，参考 StarAtlas 的 deadzone + relatch 思路。
    """

    LOCK_PX = 1.2               # 低于此漂移认为画面没动（兼顾 LK/ORB 的亚像素噪声）
    UNLOCK_TREND_PX = 0.9       # 连续同向微动从这里提前解锁，避免“粘住”
    LOCK_SCALE_REL = 0.003      # 缩放相对变化小于此值不打破锁定
    RELATCH_STEP_PX = 0.16      # 连续帧位移都小于此值 → 视为停手
    RELATCH_SPAN_PX = 0.30
    RELATCH_FRAMES = 9

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._lock: dict | None = None
        self._locked = True
        self._region: str | None = None
        self._hist: list[dict] = []
        self._over = 0

    @staticmethod
    def _k(state: dict, w: float) -> float:
        return max(1e-3, float(state["worldSpanX"]) / max(1.0, float(w)))

    @classmethod
    def corner_delta(cls, raw: dict, lock: dict, w: float, h: float) -> float:
        """同一世界点在两套位姿下的最大屏幕位移（像素）。"""
        kr, kl = cls._k(raw, w), cls._k(lock, w)
        worst = 0.0
        for u, v in ((0.0, 0.0), (w, 0.0), (0.0, h), (w, h), (w * 0.5, h * 0.5)):
            wx = float(raw["centerX"]) + (u - w * 0.5) * kr
            wy = float(raw["centerY"]) + (v - h * 0.5) * kr
            lu = w * 0.5 + (wx - float(lock["centerX"])) / kl
            lv = h * 0.5 + (wy - float(lock["centerY"])) / kl
            worst = max(worst, math.hypot(lu - u, lv - v))
        return worst

    @staticmethod
    def _locked_view(raw: dict, lock: dict) -> dict:
        return {
            **raw,
            "centerX": lock["centerX"],
            "centerY": lock["centerY"],
            "worldSpanX": lock["worldSpanX"],
            "worldSpanY": lock["worldSpanY"],
        }

    def update(self, raw: dict | None, w: int, h: int) -> dict | None:
        if not raw or float(raw.get("worldSpanX", 0) or 0) <= 0:
            self.reset()
            return raw
        w_f, h_f = float(max(1, w)), float(max(1, h))
        if self._lock is None or raw.get("region") != self._region:
            self._region = raw.get("region")
            self._lock = dict(raw)
            self._locked = True
            self._hist = [raw]
            return raw

        scale_rel = abs(math.log(self._k(raw, w_f) / self._k(self._lock, w_f)))
        drift = self.corner_delta(raw, self._lock, w_f, h_f)
        self._hist.append(raw)
        if len(self._hist) > 12:
            self._hist.pop(0)

        if self._locked:
            trend_unlock = False
            if drift >= self.UNLOCK_TREND_PX and len(self._hist) >= 3:
                pts = []
                for old in self._hist[-3:]:
                    pts.append((
                        (float(old["centerX"]) - float(self._lock["centerX"])) / self._k(self._lock, w_f),
                        (float(old["centerY"]) - float(self._lock["centerY"])) / self._k(self._lock, w_f),
                    ))
                (ax, ay), (bx, by), (cx, cy) = pts
                u1, v1 = bx - ax, by - ay
                u2, v2 = cx - bx, cy - by
                n1, n2 = math.hypot(u1, v1), math.hypot(u2, v2)
                if (n1 >= 0.14 and n2 >= 0.14
                        and (u1 * u2 + v1 * v2) / (n1 * n2) >= 0.82):
                    trend_unlock = True
            if drift < self.LOCK_PX and scale_rel < self.LOCK_SCALE_REL and not trend_unlock:
                self._over = 0
                return self._locked_view(raw, self._lock)
            # 单帧噪声不打破锁定：连续两帧超阈值（或已确认同向趋势）才真正解锁。
            self._over += 1
            if self._over < 2 and drift < self.LOCK_PX * 2.0 and not trend_unlock:
                return self._locked_view(raw, self._lock)
            self._locked = False
            self._over = 0
            return raw

        # 移动中：直通，不做低通。用最近若干帧判断“停手”后重新锁定。
        if len(self._hist) >= self.RELATCH_FRAMES:
            recent = self._hist[-self.RELATCH_FRAMES:]
            steps = [
                self.corner_delta(recent[i], recent[i - 1], w_f, h_f)
                for i in range(1, len(recent))
            ]
            span = self.corner_delta(recent[-1], recent[0], w_f, h_f)
            if max(steps) < self.RELATCH_STEP_PX and span < self.RELATCH_SPAN_PX:
                self._lock = dict(recent[-1])
                self._locked = True
                self._hist = [recent[-1]]
                return self._locked_view(raw, self._lock)
        return raw


class TerrainLocation:
    def __init__(self, maps: dict[str, np.ndarray], maps_dir: Path | None = None):
        self.tracker = TerrainTracker(maps, maps_dir)
        self.context = None
        self.future = None
        self.next_search = 0.0
        self.circle: tuple[int, int, int] | None = None
        self.next_cal = 0.0
        self._cal_use_prior = True

    def position(self, frame: np.ndarray, hwnd: int | None, tick: float, searches: ThreadPoolExecutor):
        tracker = self.tracker
        context = hwnd, frame.shape[:2]
        if context != self.context:
            self.context = context
            tracker.reset()
            # Start with exact prior circle first; alternate with Hough auto-calibration if needed
            h, w = frame.shape[:2]
            self.circle = tracker.minimap_circle_prior(w, h)
            self._cal_use_prior = False
            self.next_cal = tick + 2.5
            if self.future is not None:
                task, _ = self.future
                task.cancel()
                self.future = task, None
            self.next_search = 0.0
        elif tick >= self.next_cal and tick - tracker.last_at > tracker.HOLD_SECONDS and tracker.visible is False:
            h, w = frame.shape[:2]
            if self._cal_use_prior:
                self.circle = tracker.minimap_circle_prior(w, h)
            else:
                self.circle = tracker.detect_minimap_circle(frame)
            self._cal_use_prior = not self._cal_use_prior
            self.next_cal = tick + 3.0

        crop = tracker.minimap(frame, self.circle)
        if crop is None:
            return None, crop
        fix = tracker.track(crop, tick)
        if not tracker.visible:
            tracker.candidate = None
            return None, crop
        if fix is None and tracker.candidate is not None:
            proposal, sampled = tracker.candidate
            if tick - sampled > tracker.HOLD_SECONDS:
                tracker.candidate = None
            else:
                fix = tracker.confirm(proposal, crop, sampled, tick)
        if self.future is not None and self.future[0].done():
            task, sampled = self.future
            self.future = None
            if fix is None and sampled is not None:
                try:
                    fix = tracker.confirm(task.result(), crop, sampled, tick)
                except Exception:
                    traceback.print_exc(file=sys.stderr)
                    fix = None
        if fix is None and tracker.candidate is None and self.future is None and tick >= self.next_search:
            self.future = searches.submit(tracker.find, crop.copy()), tick
            self.next_search = tick + 0.15
        return fix, crop


def minimap_heading(crop: np.ndarray) -> float | None:
    height, width = crop.shape[:2]
    radius = max(6, round(min(height, width) * 0.08))
    x, y = width // 2, height // 2
    center = cv2.resize(crop[y - radius : y + radius, x - radius : x + radius], (40, 40))
    gold = cv2.inRange(cv2.cvtColor(center, cv2.COLOR_BGR2HSV), (8, 20, 164), (49, 255, 255))
    contours, _ = cv2.findContours(gold, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        if not 45 <= cv2.contourArea(contour) <= 330:
            continue
        vertices = cv2.approxPolyDP(cv2.convexHull(contour), 2.0, True).reshape(-1, 2).astype(float)
        if len(vertices) not in (3, 4, 5):
            continue
        centroid = vertices.mean(axis=0)
        if np.linalg.norm(centroid - (20, 20)) > 7:
            continue
        before = np.roll(vertices, 1, axis=0) - vertices
        after = np.roll(vertices, -1, axis=0) - vertices
        corners = np.sum(before * after, axis=1) / (
            np.linalg.norm(before, axis=1) * np.linalg.norm(after, axis=1)
        )
        best, second = np.argsort(corners)[-2:][::-1]
        if corners[best] > 0.32 and corners[best] - corners[second] > 0.12:
            dx, dy = vertices[best] - centroid
            return float(degrees(atan2(dx, -dy)) % 360.0)
    return None


class WindowFrameGrabber:
    def __init__(self, explicit_hwnd: int | None):
        self.explicit_hwnd = explicit_hwnd
        self.hwnd: int | None = None
        self.control = None
        self.latest: tuple[float, np.ndarray] | None = None
        self.sampled_at: float | None = None
        self.next_search = 0.0
        self.started = 0.0
        self.mode = "窗口捕获"
        self.last_wgc_error: str | None = None

    def set_explicit_hwnd(self, hwnd: int | None) -> None:
        self.explicit_hwnd = hwnd if hwnd and hwnd > 0 else None
        self.next_search = 0.0

    def switch(self, hwnd: int | None, now: float) -> None:
        if self.control is not None:
            try:
                self.control.stop()
            except Exception:
                pass
        self.hwnd = hwnd
        self.control = None
        self.latest = None
        self.started = now
        self.last_wgc_error = None
        if not hwnd:
            return
        try:
            from windows_capture import WindowsCapture

            target = WindowsCapture(window_hwnd=hwnd, cursor_capture=False, draw_border=False)

            @target.event
            def on_frame_arrived(frame, _control):
                seen = time.monotonic()
                last = self.latest
                if self.hwnd == hwnd and (last is None or seen - last[0] >= TRACK_PERIOD):
                    self.latest = seen, cv2.cvtColor(frame.frame_buffer, cv2.COLOR_BGRA2BGR)

            @target.event
            def on_closed():
                if self.hwnd == hwnd:
                    self.latest = None

            self.control = target.start_free_threaded()
        except Exception as err:
            self.control = None
            self.last_wgc_error = str(err)

    def grab(self) -> tuple[np.ndarray | None, str]:
        now = time.monotonic()
        self.sampled_at = None
        if now >= self.next_search:
            target = (
                self.explicit_hwnd
                if (self.explicit_hwnd and visible_client(self.explicit_hwnd))
                else find_game_window()
            )
            if target != self.hwnd:
                self.switch(target, now)
            self.next_search = now + 1.0

        rect = visible_client(self.hwnd)
        if not rect:
            return None, "等待游戏窗口（请勿最小化）"

        last = self.latest
        if last is not None and now - last[0] <= 1.7:
            self.mode = "窗口捕获"
            self.sampled_at = last[0]
            frame = last[1]
            left, top, width, height = rect
            if frame.shape[:2] != (height, width):
                bounds = wt.RECT()
                status = ct.windll.dwmapi.DwmGetWindowAttribute(
                    wt.HWND(self.hwnd), 9, ct.byref(bounds), ct.sizeof(bounds)
                )
                dx, dy = left - bounds.left, top - bounds.top
                if (
                    status == 0
                    and 0 <= dx <= frame.shape[1] - width
                    and 0 <= dy <= frame.shape[0] - height
                ):
                    frame = frame[dy : dy + height, dx : dx + width]
            return frame, self.mode

        if now - self.started < 1.0:
            return None, "等待游戏画面"

        # Fallback 1: PrintWindow with PW_RENDERFULLCONTENT (works even while APtools is in foreground)
        pw_frame = self._grab_print_window(rect)
        if pw_frame is not None:
            self.mode = "后台兼容捕获"
            self.sampled_at = time.monotonic()
            return pw_frame, self.mode

        if USER32.GetForegroundWindow() != self.hwnd:
            return None, "屏幕捕获模式 · 请切回游戏窗口"

        try:
            self.mode = "前台兼容捕获"
            left, top, width, height = rect
            with ImageGrab.grab((left, top, left + width, top + height), all_screens=True) as img:
                pixels = np.ascontiguousarray(np.asarray(img)[:, :, ::-1])
            self.sampled_at = time.monotonic()
            return pixels, self.mode
        except OSError:
            return None, "暂时无法捕获游戏画面"

    def _grab_print_window(self, rect: tuple[int, int, int, int]) -> np.ndarray | None:
        if not self.hwnd:
            return None
        _left, _top, width, height = rect
        if width < 320 or height < 180:
            return None
        try:
            hdc_win = USER32.GetDC(wt.HWND(self.hwnd))
            if not hdc_win:
                return None
            hdc_mem = GDI32.CreateCompatibleDC(hdc_win)
            hbmp = GDI32.CreateCompatibleBitmap(hdc_win, width, height)
            old_obj = GDI32.SelectObject(hdc_mem, hbmp)
            try:
                # PW_CLIENTONLY (1) | PW_RENDERFULLCONTENT (2) = 3
                ok = USER32.PrintWindow(wt.HWND(self.hwnd), hdc_mem, 3)
                if not ok:
                    return None

                class BITMAPINFOHEADER(ct.Structure):
                    _fields_ = [
                        ("biSize", wt.DWORD),
                        ("biWidth", wt.LONG),
                        ("biHeight", wt.LONG),
                        ("biPlanes", wt.WORD),
                        ("biBitCount", wt.WORD),
                        ("biCompression", wt.DWORD),
                        ("biSizeImage", wt.DWORD),
                        ("biXPelsPerMeter", wt.LONG),
                        ("biYPelsPerMeter", wt.LONG),
                        ("biClrUsed", wt.DWORD),
                        ("biClrImportant", wt.DWORD),
                    ]

                bmi = BITMAPINFOHEADER()
                bmi.biSize = ct.sizeof(BITMAPINFOHEADER)
                bmi.biWidth = width
                bmi.biHeight = -height
                bmi.biPlanes = 1
                bmi.biBitCount = 32
                bmi.biCompression = 0  # BI_RGB

                buf = np.empty((height, width, 4), dtype=np.uint8)
                rows = GDI32.GetDIBits(
                    hdc_mem, hbmp, 0, height, buf.ctypes.data, ct.byref(bmi), 0
                )
                if rows != height:
                    return None
                bgr = np.ascontiguousarray(buf[:, :, :3])
                # Reject completely blank black captures
                if int(bgr[::16, ::16].max()) < 8:
                    return None
                return bgr
            finally:
                GDI32.SelectObject(hdc_mem, old_obj)
                GDI32.DeleteObject(hbmp)
                GDI32.DeleteDC(hdc_mem)
                USER32.ReleaseDC(wt.HWND(self.hwnd), hdc_win)
        except Exception:
            return None

    def close(self) -> None:
        if self.control is not None:
            try:
                self.control.stop()
            except Exception:
                pass


def load_tracking_maps(maps_dir: Path) -> dict[str, np.ndarray]:
    loaded: dict[str, np.ndarray] = {}
    for region in REGIONS:
        p = maps_dir / f"{region}_z7_d8.png"
        if p.is_file():
            with Image.open(p) as image:
                loaded[region] = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    return loaded


def main() -> None:
    cv2.setNumThreads(2)
    KERNEL32.SetPriorityClass(wt.HANDLE(-1), 0x00004000)
    parser = argparse.ArgumentParser()
    parser.add_argument("--maps-dir", required=True)
    parser.add_argument("--hwnd", type=int, default=0)
    parser.add_argument("--apmap-exe", default="")
    args = parser.parse_args()

    try:
        maps = load_tracking_maps(Path(args.maps_dir))
        bsm = try_init_bsm_engine(args.apmap_exe or None)

        if not maps and bsm is None:
            emit({"type": "error", "message": f"未找到离线定位缓存: {args.maps_dir}"})
            sys.exit(1)

        native = TerrainLocation(maps, Path(args.maps_dir)) if maps else None
        big_map_aligner = BigMapAligner(maps) if maps else None
        grabber = WindowFrameGrabber(args.hwnd if args.hwnd > 0 else None)
        stop_flag = threading.Event()

        def stdin_listener():
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    cmd = msg.get("cmd")
                    if cmd == "stop":
                        stop_flag.set()
                        break
                    if cmd == "bind":
                        grabber.set_explicit_hwnd(msg.get("hwnd"))
                        if native is not None:
                            native.tracker.reset()
                except Exception:
                    pass

        threading.Thread(target=stdin_listener, daemon=True).start()
        engine_tag = "双引擎(APbetterMap+Terrain)" if bsm else "原生Terrain引擎"
        emit({"type": "ready", "regions": list(maps.keys()), "engine": engine_tag})

        pool = ThreadPoolExecutor(max_workers=2)
        # 大地图 ORB 对齐单独一条线程：和每帧的小地图搜索抢线程池会让按 M 的路线叠层明显迟到
        big_pool = ThreadPoolExecutor(max_workers=1)
        bsm_tracker = bsm["locator"].Tracker(bsm["matcher"], None) if bsm else None
        bsm_circle = None
        bsm_size = None
        bsm_window = None
        bsm_future = None
        bsm_next_cal = 0.0

        last_sample = None
        last_heading: float | None = None
        heading_at = float("-inf")
        last_emit_at = 0.0
        last_state = ""
        last_known_region: str | None = None
        last_valid_fix: dict | None = None
        last_valid_fix_tick = float("-inf")
        last_fix_tick = float("-inf")
        tracking_started_tick = time.perf_counter()
        smooth_region: str | None = None
        smooth_x: float | None = None
        smooth_y: float | None = None
        smooth_heading: float | None = None
        smooth_world_radius: float | None = None
        # 朝向以「位移方向」为主：小地图箭头在部分光照/UI 下检不出来或跳角，
        # 而坐标是经过多级校验的，位移方向反而是最稳的朝向来源。
        motion_hist: list[tuple[float, float, float]] = []
        motion_region: str | None = None
        motion_heading: float | None = None
        motion_heading_at = float("-inf")
        pending_jump: tuple[float, float] | None = None
        locked_circle_ctx: tuple[int | None, int, int] | None = None
        locked_circle: tuple[int, int, int] | None = None
        MINIMAP_HOLD_GRACE_SEC = 5.0
        big_map_state: dict | None = None
        big_map_stabilizer = BigMapStabilizer()
        big_map_next_check = 0.0
        big_map_miss_streak = 0
        big_map_future = None

        try:
            while not stop_flag.is_set():
                loop_start = time.perf_counter()
                frame, mode = grabber.grab()
                sampled_at = grabber.sampled_at
                tick = time.perf_counter()

                if frame is None:
                    bsm_window = None
                    if mode != last_state or tick - last_emit_at >= 1.0:
                        emit({
                            "type": "status",
                            "state": "waiting",
                            "message": mode,
                            "captureMode": mode,
                            "hwnd": grabber.hwnd,
                            "sampledAt": time.time(),
                        })
                        last_state = mode
                        last_emit_at = tick
                    time.sleep(0.15)
                    continue

                sample = (grabber.hwnd, sampled_at)
                if sample == last_sample:
                    elapsed = time.perf_counter() - loop_start
                    period = BIGMAP_TRACK_PERIOD if big_map_state is not None else TRACK_PERIOD
                    if elapsed < period:
                        time.sleep(period - elapsed)
                    continue
                if last_sample is not None and last_sample[0] != grabber.hwnd:
                    last_valid_fix = None
                    smooth_region = None
                    motion_hist.clear()
                last_sample = sample

                position: tuple[str, float, float] | None = None
                confidence = 0.95
                heading_val: float | None = None
                status_text = "正在搜图定位..."
                status_state = "searching"

                # ── Engine 1: APbetterMap bsm.locator (exact ShinyHelper pipeline) ──
                if bsm is not None and bsm_tracker is not None:
                    h, w = frame.shape[:2]
                    calibrate = bsm["calibrate"]
                    locator = bsm["locator"]
                    heading_mod = bsm["heading"]
                    matcher = bsm["matcher"]

                    if bsm_size != (w, h) or bsm_window != grabber.hwnd:
                        bsm_size = (w, h)
                        bsm_window = grabber.hwnd
                        cached = bsm["calibration"].get(f"{w}x{h}") or calibrate.prior_circle(w, h)
                        bsm_circle = tuple(cached[:3])
                        bsm_tracker = locator.Tracker(matcher, None)
                        if bsm_future is not None:
                            task, _, _ = bsm_future
                            task.cancel()
                            bsm_future = (task, None, None)
                        bsm_next_cal = 0.0

                    mini = calibrate.crop_roi(frame, calibrate.roi_bounds(*bsm_circle))
                    fix, bsm_state, _ = bsm_tracker.step(mini, tick)
                    if big_map_state is None and not bsm_tracker.visible and tick >= bsm_next_cal:
                        bsm_next_cal = tick + 5.0
                        new_circle, _ = calibrate.calibrate_minimap(frame, bsm_size, bsm_circle)
                        if new_circle is not None:
                            bsm_circle = tuple(new_circle[:3])

                    if bsm_future is not None and bsm_future[0].done():
                        task, captured, region = bsm_future
                        bsm_future = None
                        if captured is not None and bsm_tracker.visible and tick - captured < 5.0:
                            try:
                                locked = bsm_tracker.verify_search(
                                    task.result(), mini, tick, captured, region
                                )
                            except Exception:
                                locked = None
                            if locked is not None:
                                fix, bsm_state = locked, "已定位"

                    if fix is not None and bsm_state == "已定位":
                        position = (fix.region, float(fix.x), float(fix.y))
                        confidence = float(getattr(fix, "score", 0.95))
                    elif native is not None and bsm_tracker.visible:
                        native_fix, _ = native.position(frame, grabber.hwnd, tick, pool)
                        if native_fix is not None:
                            position, confidence = native_fix

                    if (
                        bsm_tracker.visible
                        and position is None
                        and bsm_future is None
                        and bsm_tracker.search_due(tick)
                    ):
                        region = bsm_tracker.search_region
                        task = pool.submit(matcher.global_search, mini.copy(), locator.SCALES, region)
                        bsm_future = (task, tick, region)

                    if position is not None:
                        heading_val = heading_mod.estimate_heading(mini)
                        if heading_val is None:
                            heading_val = minimap_heading(mini)
                    else:
                        status_text = bsm_state or f"搜索定位中 ({w}×{h})"
                elif native is not None:
                    # ── Engine 2: Native TerrainTracker standalone ──
                    if (grabber.hwnd, frame.shape[:2]) != native.context:
                        heading_at = float("-inf")
                    if big_map_state is not None:
                        # Never recalibrate the minimap against decorations on the world map.
                        native.next_cal = tick + 1.0
                    native_fix, crop = native.position(frame, grabber.hwnd, tick, pool)
                    if native_fix is not None:
                        position, confidence = native_fix
                        if crop is not None:
                            angle = minimap_heading(crop)
                            heading_val = angle
                    else:
                        last_fix_at = last_fix_tick if last_fix_tick > 0 else tracking_started_tick
                        if (os.environ.get("APTOOLS_TRACKER_DEBUG") and crop is not None
                                and tick - _LAST_DUMP[0] > 5.0):
                            _LAST_DUMP[0] = tick
                            try:
                                _dir = Path(__file__).resolve().parent / "_debug"
                                _dir.mkdir(exist_ok=True)
                                cv2.imwrite(str(_dir / f"roi_{int(time.time())}.png"), crop)
                            except Exception:
                                pass
                        if native.tracker.candidate is not None:
                            status_text = "正在确认位置..."
                        elif getattr(native.tracker, "visible", None) is False:
                            status_text = "小地图不可见（菜单、小屋等界面没有小地图）"
                            status_state = "lost"
                        elif tick - last_fix_at >= 6.0:
                            # 菜单、奇波小屋、剧情等界面没有左上角小地图，地形匹配必然失败
                            status_text = "未匹配到地形：请确认已回到大世界（左上角小地图可见）"
                            status_state = "lost"
                        else:
                            status_text = f"搜索地形中 ({frame.shape[1]}×{frame.shape[0]})"

                # Once the minimap returns, discard any in-flight result from M.
                if position is not None and big_map_future is not None:
                    big_map_future.cancel()
                    big_map_future = None

                # Check whether the in-game M big map ('冒险地图') is open without blocking minimap tracking
                if big_map_aligner is not None:
                    motion_ok = False
                    # 连续 3-DOF 跟踪：缩放也走逐帧估计，不再只靠模板倍率兜底。
                    if big_map_state is not None and position is None:
                        moved = big_map_aligner.track_motion(frame, big_map_state)
                        if moved is not None:
                            big_map_state = moved
                            big_map_miss_streak = 0
                            motion_ok = True
                        else:
                            # 兜底：纯平移相位相关 + 场景切换判定
                            shifted_now, is_cut = big_map_aligner.track_pan_delta(frame, big_map_state)
                            if shifted_now is not None:
                                big_map_state = shifted_now
                                big_map_miss_streak = 0
                            elif is_cut:
                                if big_map_future is not None:
                                    big_map_future.cancel()
                                    big_map_future = None
                                big_map_next_check = tick + 0.25
                                big_map_state = None
                                big_map_miss_streak = 0
                                big_map_aligner.reset_motion()

                    if big_map_future is not None and big_map_future.done():
                        try:
                            aligned = big_map_future.result()
                        except Exception:
                            aligned = None
                        big_map_future = None
                        if aligned is None and big_map_state is not None and not motion_ok:
                            # Zoom fallback: wheel zoom changes scale faster than ORB; match locally in ~10ms
                            aligned = big_map_aligner.track_zoom_local(frame, big_map_state)

                        if aligned is not None:
                            if "_pan_roi" in aligned:
                                big_map_aligner.prev_gray_roi = aligned.pop("_pan_roi")
                            if (
                                big_map_state is not None
                                and big_map_state.get("region") == aligned["region"]
                                and abs(aligned["centerX"] - big_map_state["centerX"]) < 4.0
                                and abs(aligned["centerY"] - big_map_state["centerY"]) < 4.0
                                and abs(aligned["worldSpanX"] - big_map_state["worldSpanX"])
                                < max(6.0, big_map_state["worldSpanX"] * 0.01)
                            ):
                                aligned["centerX"] = big_map_state["centerX"]
                                aligned["centerY"] = big_map_state["centerY"]
                                aligned["worldSpanX"] = big_map_state["worldSpanX"]
                                aligned["worldSpanY"] = big_map_state["worldSpanY"]
                            big_map_state = aligned
                            big_map_miss_streak = 0
                            last_known_region = aligned["region"]
                            big_map_next_check = tick + 0.10
                        else:
                            if big_map_state is not None:
                                big_map_miss_streak += 1
                                if big_map_miss_streak >= 3:
                                    big_map_state = None
                                    big_map_aligner.reset_motion()
                            big_map_next_check = tick + (0.10 if big_map_state is not None else 0.25)

                    if position is None and big_map_future is None and (
                        (big_map_state is not None and tick >= big_map_next_check)
                        or (position is None and tick >= big_map_next_check)
                    ):
                        big_map_future = big_pool.submit(
                            big_map_aligner.align, frame, last_known_region
                        )
                        big_map_next_check = tick + (0.10 if big_map_state is not None else 0.25)

                if position is not None and big_map_state is not None:
                    big_map_state = None
                    big_map_miss_streak = 0
                    big_map_stabilizer.reset()
                    if big_map_aligner is not None:
                        big_map_aligner.reset_motion()

                if big_map_state is not None:
                    if last_state != "bigmap":
                        # Do not bridge two gameplay segments across M or a teleport.
                        motion_hist.clear()
                        motion_heading = motion_region = None
                        motion_heading_at = heading_at = float("-inf")
                        smooth_heading = last_heading = None
                        smooth_region = smooth_x = smooth_y = smooth_world_radius = None
                        pending_jump = last_valid_fix = locked_circle = None
                        if native is not None:
                            native.context = None
                        bsm_window = None
                        big_map_stabilizer.reset()
                    emit({
                        "type": "fix",
                        "state": "tracking",
                        "message": "大地图叠层同步中",
                        "captureMode": mode,
                        "hwnd": grabber.hwnd,
                        "region": big_map_state["region"],
                        "x": None,
                        "y": None,
                        "heading": None,
                        "confidence": 1.0,
                        "sampledAt": time.time(),
                        "bigMap": big_map_stabilizer.update(
                            big_map_state, frame.shape[1], frame.shape[0]
                        ),
                    })
                    last_state = "bigmap"
                    last_emit_at = tick
                elif position is not None:
                    reg, px, py = position
                    last_known_region = reg

                    # 坏匹配会把坐标瞬移到几百像素外，地图跟随就会「飘到地图外」。
                    # 超过 420 画布像素（≈107 m）的跳变先挂起，下一帧落在附近才认；
                    # 确认前冻结显示位置，避免视口被一帧坏数据拉走。
                    frozen = False
                    if smooth_region == reg and smooth_x is not None and smooth_y is not None:
                        jump = hypot(px - smooth_x, py - smooth_y)
                        if jump > 420.0:
                            if pending_jump is not None and hypot(
                                px - pending_jump[0], py - pending_jump[1]
                            ) < 120.0:
                                pending_jump = None
                            else:
                                pending_jump = (px, py)
                                frozen = True
                                px, py = smooth_x, smooth_y
                        else:
                            pending_jump = None

                    if not frozen:
                        if motion_region != reg:
                            motion_hist.clear()
                            motion_region = reg
                            motion_heading = None
                            pending_jump = None
                        motion_hist.append((tick, px, py))
                        while len(motion_hist) > 1 and tick - motion_hist[0][0] > 0.55:
                            motion_hist.pop(0)
                        if len(motion_hist) >= 3:
                            t0, x0, y0 = motion_hist[0]
                            span = tick - t0
                            dist = hypot(px - x0, py - y0)
                            if span >= 0.12 and dist >= 6.0 and dist / span >= 6.0:
                                angle = degrees(atan2(px - x0, -(py - y0))) % 360.0
                                if motion_heading is None:
                                    motion_heading = angle
                                else:
                                    diff = ((angle - motion_heading + 180.0) % 360.0) - 180.0
                                    motion_heading = (motion_heading + 0.6 * diff) % 360.0
                                motion_heading_at = tick

                    # Prefer recent displacement only while moving. A stale vector
                    # must not erase the current minimap arrow after closing M.
                    if motion_heading is not None and tick - motion_heading_at <= 0.45:
                        heading_val = motion_heading
                    else:
                        motion_heading = None

                    if heading_val is not None:
                        last_heading = float(heading_val)
                        heading_at = tick
                    fh, fw = frame.shape[:2]
                    if bsm_circle is not None:
                        cand_circle = (int(bsm_circle[0]), int(bsm_circle[1]), int(bsm_circle[2]))
                    elif native is not None and native.circle is not None:
                        cand_circle = native.circle
                    else:
                        cand_circle = TerrainTracker.minimap_circle_prior(fw, fh)
                    ctx_now = (grabber.hwnd, fw, fh)
                    if locked_circle is None or locked_circle_ctx != ctx_now:
                        locked_circle = cand_circle
                        locked_circle_ctx = ctx_now
                    mcx, mcy, mr = locked_circle

                    raw_d8_size = (
                        float(native.tracker.last.scale)
                        if (native is not None and native.tracker.last is not None)
                        else 53.0
                    )
                    raw_radius = raw_d8_size * 123.0
                    if smooth_world_radius is None:
                        smooth_world_radius = raw_radius
                    elif abs(raw_radius - smooth_world_radius) >= 12.0:
                        smooth_world_radius = 0.14 * raw_radius + 0.86 * smooth_world_radius

                    # Dual-mode deadband + EMA filter so standing still or micro-noise never shakes the minimap
                    if (
                        smooth_region != reg
                        or smooth_x is None
                        or smooth_y is None
                        or hypot(px - smooth_x, py - smooth_y) > 120.0
                    ):
                        smooth_region = reg
                        smooth_x = px
                        smooth_y = py
                    else:
                        disp_err = hypot(px - smooth_x, py - smooth_y)
                        if disp_err >= 1.5:
                            alpha_pos = 0.48 if disp_err < 10.0 else 0.78
                            smooth_x += alpha_pos * (px - smooth_x)
                            smooth_y += alpha_pos * (py - smooth_y)

                    raw_heading = (
                        float(last_heading)
                        if (last_heading is not None and tick - heading_at <= 3.0)
                        else None
                    )
                    if raw_heading is not None:
                        if smooth_heading is None:
                            smooth_heading = raw_heading
                        else:
                            diff_deg = ((raw_heading - smooth_heading + 180.0) % 360.0) - 180.0
                            if abs(diff_deg) >= 2.2:
                                smooth_heading = (smooth_heading + 0.38 * diff_deg) % 360.0
                    elif tick - heading_at > 3.0:
                        smooth_heading = None

                    fix_payload = {
                        "type": "fix",
                        "state": "tracking",
                        "message": "实时同步中",
                        "captureMode": mode,
                        "hwnd": grabber.hwnd,
                        "region": reg,
                        "x": round(smooth_x, 2),
                        "y": round(smooth_y, 2),
                        "heading": round(smooth_heading, 1) if smooth_heading is not None else None,
                        "confidence": round(confidence, 3),
                        "sampledAt": time.time(),
                        "minimap": {
                            "cxNorm": round(mcx / max(1, fw), 5),
                            "cyNorm": round(mcy / max(1, fh), 5),
                            "rNormX": round(mr / max(1, fw), 5),
                            "rNormY": round(mr / max(1, fh), 5),
                            "worldRadius": round(smooth_world_radius, 1),
                        },
                        "bigMap": {"open": False},
                    }
                    last_valid_fix = fix_payload
                    last_valid_fix_tick = tick
                    last_fix_tick = tick
                    emit(fix_payload)
                    last_state = "tracking"
                    last_emit_at = tick
                elif (
                    last_valid_fix is not None
                    and tick - last_valid_fix_tick <= MINIMAP_HOLD_GRACE_SEC
                ):
                    # Hold last valid minimap fix briefly across 1-2s combat flashes / UI drops to stop flicker
                    held = {**last_valid_fix, "bigMap": {"open": False}}
                    emit(held)
                    last_state = "tracking"
                    last_emit_at = tick
                else:
                    if status_text != last_state or tick - last_emit_at >= 0.8:
                        emit({
                            "type": "status",
                            "state": status_state,
                            "message": status_text,
                            "captureMode": mode,
                            "hwnd": grabber.hwnd,
                            "sampledAt": time.time(),
                            "bigMap": {"open": False},
                        })
                        last_state = status_text
                        last_emit_at = tick

                elapsed = time.perf_counter() - loop_start
                period = BIGMAP_TRACK_PERIOD if big_map_state is not None else TRACK_PERIOD
                if elapsed < period:
                    time.sleep(period - elapsed)
        finally:
            grabber.close()
            pool.shutdown(wait=False)
            big_pool.shutdown(wait=False)
    except Exception as exc:
        emit({
            "type": "error",
            "state": "error",
            "message": f"定位引擎异常: {exc}",
            "detail": traceback.format_exc(limit=4),
        })
        sys.exit(1)


if __name__ == "__main__":
    main()
