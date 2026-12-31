#!/usr/bin/env python3
"""
APtools One-Click Resource Updater:
Automatically navigates the bound AzurPromilia game window to:
  1. Open 日常委托 and read current stamina (`xxx/300`)
  2. Read the 往厄残影 weekly remaining count (`x/3`) in 地区委托
  3. Open 危机讨伐 and read 蓝色晶钥石 & 金色晶钥石 counts

Uses Windows native WinRT OCR on known page regions and standard Win32 SendInput.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
import ctypes as ct
from ctypes import wintypes as wt
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

_ENGINE_DIR = str(Path(__file__).resolve().parent)
if _ENGINE_DIR not in sys.path:
    sys.path.insert(0, _ENGINE_DIR)

from gacha_ocr_scanner import ContinuousWindowCapture

# ── Win32 64-bit safe bindings ──────────────────────────────────────────────
USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
USER32.WindowFromPoint.argtypes = (wt.POINT,)
USER32.WindowFromPoint.restype = wt.HWND
USER32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
USER32.GetAncestor.restype = wt.HWND

try:
    ct.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        USER32.SetProcessDPIAware()
    except Exception:
        pass


class _MouseInput(ct.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ct.c_size_t),
    ]


class _KeyInput(ct.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ct.c_size_t),
    ]


class _InputUnion(ct.Union):
    _fields_ = [("mi", _MouseInput), ("ki", _KeyInput)]


class _Input(ct.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _InputUnion)]


ENUM_PROC = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
USER32.EnumWindows.argtypes = (ENUM_PROC, wt.LPARAM)
USER32.IsWindow.argtypes = (wt.HWND,)
USER32.IsWindow.restype = wt.BOOL
USER32.IsWindowVisible.argtypes = (wt.HWND,)
USER32.IsWindowVisible.restype = wt.BOOL
USER32.IsIconic.argtypes = (wt.HWND,)
USER32.IsIconic.restype = wt.BOOL
USER32.ShowWindow.argtypes = (wt.HWND, ct.c_int)
USER32.SetForegroundWindow.argtypes = (wt.HWND,)
USER32.GetForegroundWindow.restype = wt.HWND
USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.ClientToScreen.argtypes = (wt.HWND, ct.POINTER(wt.POINT))
USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
USER32.GetSystemMetrics.argtypes = (ct.c_int,)
USER32.GetSystemMetrics.restype = ct.c_int
USER32.MapVirtualKeyW.argtypes = (wt.UINT, wt.UINT)
USER32.MapVirtualKeyW.restype = wt.UINT
USER32.SendInput.argtypes = (wt.UINT, ct.POINTER(_Input), ct.c_int)
USER32.SendInput.restype = wt.UINT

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

GAME_EXES = ("azurpromilia.exe", "azurpromiliajp.exe", "azurpromiliatw.exe", "azurpromilia_win64.exe")
VK_MAP = {
    "ESC": 0x1B,
    "F1": 0x70,
    "F2": 0x71,
    "F3": 0x72,
    "F4": 0x73,
    "F5": 0x74,
    "J": ord("J"),
    "Y": ord("Y"),
    "M": ord("M"),
    "L": ord("L"),
}

# Persistent WinRT OCR PowerShell worker that returns text + exact word/line bounding boxes
WINRT_BOX_OCR_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$lang = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new("zh-Hans")
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) {
    [Console]::Out.WriteLine('{"ready":false}')
    [Console]::Out.Flush()
    exit 1
}

[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($null -ne ($line = [Console]::In.ReadLine())) {
    $path = $line.Trim()
    if ($path -eq '__EXIT__') { break }
    $stream = $null
    $bitmap = $null
    try {
        $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $outLines = @()
        foreach ($ln in $res.Lines) {
            $words = @()
            $minX = 1e9; $minY = 1e9; $maxX = 0.0; $maxY = 0.0
            foreach ($w in $ln.Words) {
                $r = $w.BoundingRect
                if ($r.X -lt $minX) { $minX = $r.X }
                if ($r.Y -lt $minY) { $minY = $r.Y }
                if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
                if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
                $words += @{ text = [string]$w.Text; x = [double]$r.X; y = [double]$r.Y; w = [double]$r.Width; h = [double]$r.Height }
            }
            if ($words.Count -gt 0) {
                $outLines += @{
                    text = [string]$ln.Text
                    x = [double]$minX
                    y = [double]$minY
                    w = [double]($maxX - $minX)
                    h = [double]($maxY - $minY)
                    words = $words
                }
            }
        }
        $payload = @{ text = [string]$res.Text; lines = $outLines } | ConvertTo-Json -Depth 5 -Compress
        [Console]::Out.WriteLine($payload)
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine('{"error":true}')
        [Console]::Out.Flush()
    } finally {
        if ($null -ne $bitmap) { $bitmap.Dispose() }
        if ($null -ne $stream) { $stream.Dispose() }
    }
}
"""


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _proc_name(hwnd: int) -> str:
    pid = wt.DWORD()
    USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    h = KERNEL32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    try:
        buf = ct.create_unicode_buffer(512)
        sz = wt.DWORD(512)
        if KERNEL32.QueryFullProcessImageNameW(h, 0, buf, ct.byref(sz)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        KERNEL32.CloseHandle(h)


def visible_client(hwnd: int | None) -> tuple[int, int, int, int] | None:
    if not hwnd or not USER32.IsWindow(hwnd) or USER32.IsIconic(hwnd):
        return None
    r = wt.RECT()
    p = wt.POINT()
    if not USER32.GetClientRect(hwnd, ct.byref(r)) or not USER32.ClientToScreen(hwnd, ct.byref(p)):
        return None
    if r.right >= 320 and r.bottom >= 180:
        return p.x, p.y, r.right, r.bottom
    return None


def find_game_window() -> int | None:
    found: list[tuple[int, int]] = []

    def visit(hwnd, _):
        if USER32.IsWindowVisible(hwnd) and _proc_name(hwnd) in GAME_EXES:
            rect = visible_client(hwnd)
            if rect:
                found.append((rect[2] * rect[3], int(hwnd)))
        return True

    USER32.EnumWindows(ENUM_PROC(visit), 0)
    return max(found)[1] if found else None


def send_input(item: _Input) -> None:
    if USER32.SendInput(1, ct.byref(item), ct.sizeof(_Input)) != 1:
        raise RuntimeError("Windows 未接受委托导航的键鼠输入，请确认游戏窗口可操作。")


def send_key(key_name: str, hold: float = 0.08) -> None:
    vk = VK_MAP.get(key_name.upper())
    if not vk:
        return
    scan = USER32.MapVirtualKeyW(vk, 0)
    if not scan:
        return
    down = _Input(1, _InputUnion(ki=_KeyInput(0, scan, 0x0008, 0, 0)))
    up = _Input(1, _InputUnion(ki=_KeyInput(0, scan, 0x0008 | 0x0002, 0, 0)))
    send_input(down)
    time.sleep(hold)
    send_input(up)


def click_client(rect: tuple[int, int, int, int], cx: float, cy: float) -> None:
    left, top, _w, _h = rect
    sx = int(round(left + cx))
    sy = int(round(top + cy))
    vx = USER32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
    vy = USER32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
    vw = max(1, USER32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
    vh = max(1, USER32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    nx = int(round((sx - vx) * 65535 / max(1, vw - 1)))
    ny = int(round((sy - vy) * 65535 / max(1, vh - 1)))
    # MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK = 0xC001
    move = _Input(0, _InputUnion(mi=_MouseInput(nx, ny, 0, 0xC001, 0, 0)))
    down = _Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0002, 0, 0)))
    up = _Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0004, 0, 0)))
    send_input(move)
    time.sleep(0.18)
    send_input(down)
    time.sleep(0.10)
    send_input(up)


class BoxOcrWorker:
    def __init__(self) -> None:
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="azpr_res_ocr_"))
        self._seq = 0
        self._rapid = None
        self._fallback = None
        self._fallback_failed = False
        self._proc = None
        # Windows native WinRT OCR runs full det+rec on multi-line UI cards in 8-19ms (vs ~620ms CPU RapidOCR det+rec).
        # Prefer WinRT first for BoxOcrWorker; fall back to RapidOCR only if WinRT is unavailable.
        try:
            from region_ocr import game_region
            if game_region() != "cn":
                raise RuntimeError("使用区服专用 OCR")
            self._start_winrt()
        except (OSError, RuntimeError, ValueError):
            if self._proc is not None:
                self._proc.kill()
                self._proc = None
            from region_ocr import RapidOCR
            self._rapid = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)

    @property
    def has_batch_rec(self) -> bool:
        if self._rapid is None:
            return False
        rec = getattr(self._rapid, "text_rec", None) or getattr(self._rapid, "text_recognizer", None)
        return callable(rec)

    def recognize_batch(self, crops: list[np.ndarray]) -> list[tuple[str, float]]:
        """Run single batched rec-only ONNX forward pass over pre-cropped single-line UI boxes."""
        if not crops:
            return []
        if self._rapid is not None:
            rec = getattr(self._rapid, "text_rec", None) or getattr(self._rapid, "text_recognizer", None)
            if callable(rec):
                valid_indices = []
                valid_imgs = []
                for idx, crop in enumerate(crops):
                    if crop is not None and crop.size and min(crop.shape[:2]) >= 2:
                        valid_indices.append(idx)
                        valid_imgs.append(np.ascontiguousarray(crop))
                out: list[tuple[str, float]] = [("", 0.0)] * len(crops)
                if valid_imgs:
                    raw = rec(valid_imgs)
                    pairs = raw[0] if isinstance(raw, tuple) else raw
                    if pairs and len(pairs) == len(valid_indices):
                        for idx, (text, score) in zip(valid_indices, pairs):
                            out[idx] = (str(text or "").strip(), float(score or 0.0))
                        return out
        # Fallback when rec-only batch is unavailable
        return [(self.recognize(crop, scale=1.6).get("text", "").strip(), 0.85) for crop in crops]

    def recognize_fast_line(self, crop: np.ndarray) -> tuple[str, float]:
        """Ultra-fast single-line recognition (~10ms via rec-only when RapidOCR is active)."""
        if crop is None or not crop.size or min(crop.shape[:2]) < 2:
            return "", 0.0
        if self.has_batch_rec:
            res = self.recognize_batch([crop])
            if res and res[0][0]:
                return res[0]
        return self.recognize(crop, scale=1.6).get("text", "").strip(), 0.85

    def _start_winrt(self):
        ps_file = self._tmp_dir / "box_ocr.ps1"
        ps_file.write_text(WINRT_BOX_OCR_PS, encoding="utf-8")
        self._proc = subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_file),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=0x08000000,
        )
        assert self._proc.stdout is not None
        ready = json.loads(self._proc.stdout.readline() or "{}")
        if not ready.get("ready"):
            raise RuntimeError("系统 OCR 引擎初始化失败")

    def recognize(self, image_bgr: np.ndarray, scale: float = 1.0) -> dict:
        from ocr_core import read_crop
        lines = read_crop(image_bgr, scale, self._detect)
        if (not lines and self._rapid is None and not self._fallback_failed
                and image_bgr is not None and image_bgr.size
                and image_bgr.shape[0] <= 180 and image_bgr.shape[1] <= 1400
                and image_bgr[::2, ::2].mean(axis=2).std() >= 5):
            from ocr_core import rapid_lines
            if self._fallback is None:
                try:
                    from region_ocr import RapidOCR
                    self._fallback = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
                except (ImportError, RuntimeError, OSError, ValueError):
                    self._fallback_failed = True
            if self._fallback is not None:
                lines = read_crop(image_bgr, scale, lambda img: rapid_lines(self._fallback, img),
                                  retry=False)
        return {"text": "\n".join(line["text"] for line in lines), "lines": lines}

    def _detect(self, work):
        if self._rapid is not None:
            from ocr_core import rapid_lines
            return rapid_lines(self._rapid, work)
        ok, buf = cv2.imencode(".png", work)
        if not ok:
            return []
        self._seq += 1
        png_path = self._tmp_dir / f"f_{self._seq % 8}.png"
        png_path.write_bytes(buf.tobytes())
        assert self._proc.stdin is not None and self._proc.stdout is not None
        try:
            self._proc.stdin.write(str(png_path) + "\n")
            self._proc.stdin.flush()
            raw = self._proc.stdout.readline()
            if not raw:
                raise EOFError()
            data = json.loads(raw)
            if data.get("error"):
                raise ValueError("WinRT OCR failed")
            return data.get("lines") or []
        except (OSError, EOFError, ValueError):
            from region_ocr import RapidOCR
            self._rapid = self._fallback or RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
            return self._detect(work)

    def close(self) -> None:
        from ocr_core import close_worker
        close_worker(self._proc)
        self._proc = None
        for f in self._tmp_dir.glob("*"):
            f.unlink(missing_ok=True)
        try:
            self._tmp_dir.rmdir()
        except Exception:
            pass


# ── Parsers for Stamina, 往厄残影 (3/3), and 蓝色/金色晶钥石 ─────────────────
def parse_stamina(text: str) -> int | None:
    from ocr_core import stamina_value
    return stamina_value(text)


def parse_stamina_recovery(text: str) -> tuple[int | None, int | None]:
    text = re.sub(r"\s+", "", text).replace("：", ":")
    pattern = r"(?:\d{1,2}(?:小时|时))?(?:\d{1,2}(?:分钟|分))?(?:\d{1,2}秒)?"

    def after(label: str) -> int | None:
        match = re.search(label + r"[:]?" + f"({pattern})", text)
        if match is None or not match[1]:
            return None
        value = match[1]
        hours = re.search(r"(\d+)(?:小时|时)", value)
        minutes = re.search(r"(\d+)(?:分钟|分)", value)
        seconds = re.search(r"(\d+)秒", value)
        h, m, sec = (int(part[1]) if part else 0 for part in (hours, minutes, seconds))
        if m > 59 or sec > 59:
            return None
        return h * 3600 + m * 60 + sec

    return after(r"下次[回恢]复"), after(r"(?:全部[回恢]复|回满)")


TITLE_REGION = (0.045, 0.022, 0.120, 0.067)
STAMINA_REGION = (0.875, 0.022, 0.919, 0.060)
PAGE_NAMES = {
    "world": "大世界",
    "menu": "Esc 菜单",
    "profile_card": "玩家名片",
    "region": "地区委托",
    "daily": "日常委托",
    "star": "星协集会",
    "crisis": "危机讨伐",
    "unknown": "未识别的页面",
}


def resource_crop(frame: np.ndarray, bounds: tuple[float, float, float, float]) -> np.ndarray:
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = bounds
    return frame[round(y1 * height):round(y2 * height), round(x1 * width):round(x2 * width)]


def read_resource_text(frame, ocr, bounds, *, scale: float = 2.0, white_threshold: int | None = None) -> str:
    crop = resource_crop(frame, bounds)
    if white_threshold is not None:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        _, binary = cv2.threshold(gray, white_threshold, 255, cv2.THRESH_BINARY_INV)
        binary = cv2.copyMakeBorder(binary, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
        crop = cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)
    # Scale up smaller resolutions (e.g. 1920x1080) to match 2560x1440 glyph pixel height
    res_factor = max(1.0, 2560.0 / max(960, frame.shape[1]))
    return str(ocr.recognize(crop, scale=scale * res_factor).get("text", ""))


def _extract_uid_from_text(raw: str) -> str | None:
    if not raw:
        return None
    # Match UID label BEFORE normalizing I/l->1 so "U1D:14..." never gets mis-split
    cleaned = raw.replace("：", ":")
    for pattern in (
        r"U\s*[I1l]\s*D\s*[:.#\s]?\s*([0-9Oo\s]{8,16})",
        r"(?<![A-Za-z0-9])ID\s*[:.#]\s*([0-9Oo\s]{8,16})",
    ):
        m = re.search(pattern, cleaned, re.IGNORECASE)
        if m:
            digits = re.sub(r"\s+", "", m.group(1).replace("O", "0").replace("o", "0"))
            if digits.isdigit() and 9 <= len(digits) <= 14:
                return digits
    return None


def detect_hud_uid(frame: np.ndarray, ocr: BoxOcrWorker, *, extra_regions: tuple[tuple[float, float, float, float], ...] = ()) -> str | None:
    """尝试从玩家名片、菜单左上角以及画面左下/右下角识别 UID / ID。"""
    regions = (
        *extra_regions,
        (0.004, 0.925, 0.280, 1.000),
        (0.720, 0.925, 0.998, 1.000),
        (0.015, 0.030, 0.360, 0.240),
    )
    modes: tuple[tuple[str, int] | None, ...] = (None, ("inv", 170), ("bin", 155), ("inv", 205))
    for bounds in regions:
        for mode in modes:
            raw = _read_crop_with_mode(frame, ocr, bounds, scale=2.4, threshold_mode=mode)
            uid = _extract_uid_from_text(raw)
            if uid:
                return uid
    return None


def identify_resource_page(frame: np.ndarray, ocr: BoxOcrWorker) -> str:
    def title_from(text: str) -> str:
        return re.sub(r"[\s。．·.:：]", "", text)

    def match_title(t: str) -> str | None:
        if t == "日常委托":
            return "daily"
        if t == "危机讨伐":
            return "crisis"
        if t == "玩家名片" or "玩家名片" in t or t.endswith("名片"):
            return "profile_card"
        if t == "委托":
            # The active tab has a dark backing; the inactive tab sits on the light footer.
            region = resource_crop(frame, (0.365, 0.952, 0.376, 0.971))
            star = resource_crop(frame, (0.532, 0.952, 0.543, 0.971))
            contrast = float(np.median(region)) - float(np.median(star))
            return ("region" if contrast < 0 else "star") if abs(contrast) >= 75 else "unknown"
        return None

    title_raw = title_from(read_resource_text(frame, ocr, TITLE_REGION))
    matched = match_title(title_raw)
    if matched and matched != "unknown":
        return matched

    title_white = title_from(read_resource_text(frame, ocr, TITLE_REGION, scale=3, white_threshold=230))
    matched_white = match_title(title_white)
    if matched_white and matched_white != "unknown":
        return matched_white

    if title_from(read_resource_text(frame, ocr, (0.861, 0.777, 0.909, 0.815))) == "委托":
        return "menu"

    # Secondary check for 玩家名片 when top-left title OCR missed due to theme/background contrast
    card_probe = re.sub(r"\s+", "", read_resource_text(frame, ocr, (0.480, 0.100, 0.940, 0.440), scale=1.8))
    if card_probe and ("家园等级" in card_probe or "降临日" in card_probe or re.search(r"EXP\d", card_probe, re.IGNORECASE)):
        return "profile_card"

    if title_from(read_resource_text(frame, ocr, (0.017, 0.066, 0.037, 0.086))).lower() == "esc":
        return "world"
    return "unknown"


def read_daily_stamina(frame: np.ndarray, ocr: BoxOcrWorker) -> int | None:
    for threshold in (None, 205, 230):
        value = parse_stamina(read_resource_text(frame, ocr, STAMINA_REGION, scale=3, white_threshold=threshold))
        if value is not None:
            return value
    return None


def read_weekly_remaining(frame: np.ndarray, ocr: BoxOcrWorker) -> int | None:
    text = read_resource_text(frame, ocr, (0.784, 0.463, 0.866, 0.511))
    compact = re.sub(r"\s+", "", text).replace("／", "/")
    match = re.search(r"本周剩余[:：]?([0-3])/3(?!\d)", compact)
    return int(match[1]) if match else None


def parse_keystones(frame: np.ndarray, ocr: BoxOcrWorker) -> tuple[int | None, int | None]:
    def read(bounds, capacity: int) -> int | None:
        for threshold in (None, 205):
            text = read_resource_text(frame, ocr, bounds, white_threshold=threshold)
            normalized = re.sub(r"\s+", "", text).replace("／", "/").replace("O", "0").replace("o", "0")
            match = re.search(rf"(?<!\d)(\d{{1,3}})/{capacity}(?!\d)", normalized)
            if match:
                return int(match[1])
        return None

    return read((0.750, 0.024, 0.786, 0.060), 5), read((0.847, 0.024, 0.885, 0.060), 10)


def _ocr_crop_full(
    frame: np.ndarray,
    ocr: BoxOcrWorker,
    bounds: tuple[float, float, float, float],
    *,
    scale: float = 2.4,
    threshold_mode: tuple[str, int] | None = None,
) -> dict:
    crop = resource_crop(frame, bounds)
    if crop.size == 0:
        return {"text": "", "lines": []}
    if threshold_mode is not None:
        kind, val = threshold_mode
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        flag = cv2.THRESH_BINARY_INV if kind == "inv" else cv2.THRESH_BINARY
        _, binary = cv2.threshold(gray, val, 255, flag)
        binary = cv2.copyMakeBorder(binary, 14, 14, 14, 14, cv2.BORDER_CONSTANT, value=255)
        crop = cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)
    res_factor = max(1.0, 2560.0 / max(960, frame.shape[1]))
    res = ocr.recognize(crop, scale=scale * res_factor)
    return res if isinstance(res, dict) else {"text": "", "lines": []}


def _read_crop_with_mode(
    frame: np.ndarray,
    ocr: BoxOcrWorker,
    bounds: tuple[float, float, float, float],
    *,
    scale: float = 2.4,
    threshold_mode: tuple[str, int] | None = None,
) -> str:
    return str(_ocr_crop_full(frame, ocr, bounds, scale=scale, threshold_mode=threshold_mode).get("text", ""))


_NAME_BLACKLIST = (
    "玩家名片",
    "家园等级",
    "账号等级",
    "星临者",
    "个性签名",
    "签名",
    "编辑",
    "复制",
    "更换",
    "展示",
)


def _clean_player_name(raw_line: str) -> str | None:
    text = raw_line.strip()
    if not text:
        return None
    # Reject EXP ratio lines or stray UI/number artifacts
    if "/" in text or "／" in text or re.search(r"\bEXP\b", text, re.IGNORECASE):
        return None
    # Strip trailing Lv.XX / UID if OCR merged them onto the same line
    text = re.sub(r"\s*(?:[LI1l][vV]\.?\s*\d+|UID\s*[:：]?\s*\d+).*$", "", text, flags=re.IGNORECASE).strip()
    text = text.strip("·•|:：-_《》<>[]() ")
    if not text or len(text) < 2 or len(text) > 24:
        return None
    if re.fullmatch(r"[\d\s/.,:%+-]+", text):
        return None
    # Reject lines that are mostly digits/spaces (e.g. "0 4250")
    non_space = re.sub(r"\s+", "", text)
    digit_ratio = sum(ch.isdigit() for ch in non_space) / max(1, len(non_space))
    if digit_ratio > 0.6:
        return None
    if any(bad in text for bad in _NAME_BLACKLIST):
        return None
    return text


def _extract_name_from_lines(lines: list[dict]) -> str | None:
    if not lines:
        return None
    sorted_lines = sorted(lines, key=lambda ln: (float(ln.get("y", 0)), float(ln.get("x", 0))))
    lv_idx = -1
    for i, ln in enumerate(sorted_lines):
        t = str(ln.get("text", ""))
        if re.search(r"[LI1l][vV]\.?\s*\d{1,3}", t):
            lv_idx = i
            break
    # Prefer the closest valid text line immediately above Lv.XX
    if lv_idx > 0:
        for j in range(lv_idx - 1, -1, -1):
            cand = _clean_player_name(str(sorted_lines[j].get("text", "")))
            if cand:
                return cand
    # Fallback: check if name + Lv.XX were merged on the same line
    if lv_idx >= 0:
        cand = _clean_player_name(str(sorted_lines[lv_idx].get("text", "")))
        if cand:
            return cand
    # Last fallback: first clean non-UI line near top of panel
    for ln in sorted_lines[:3]:
        cand = _clean_player_name(str(ln.get("text", "")))
        if cand:
            return cand
    return None


def _extract_home_level_from_lines(lines: list[dict]) -> int | None:
    if not lines:
        return None
    home_anchor = None
    for ln in lines:
        t = re.sub(r"\s+", "", str(ln.get("text", "")))
        if any(k in t for k in ("家园等级", "家圆等级", "家园", "星园")):
            m = re.search(r"(\d{1,3})", t.replace("O", "0").replace("o", "0"))
            if m:
                hl = int(m.group(1))
                if 1 <= hl <= 200:
                    return hl
            home_anchor = ln
            break
    if home_anchor is not None:
        ay = float(home_anchor.get("y", 0))
        ah = max(12.0, float(home_anchor.get("h", 24)))
        ax = float(home_anchor.get("x", 0))
        best_val: int | None = None
        best_dist = float("inf")
        for ln in lines:
            if ln is home_anchor:
                continue
            ly = float(ln.get("y", 0))
            lx = float(ln.get("x", 0))
            if lx >= ax - ah and abs(ly - ay) <= ah * 2.2:
                t = str(ln.get("text", "")).replace("O", "0").replace("o", "0")
                m = re.search(r"(?<!\d)(\d{1,3})(?!\d)", t)
                if m:
                    hl = int(m.group(1))
                    if 1 <= hl <= 200:
                        dist = abs(ly - ay) + max(0.0, lx - ax) * 0.1
                        if dist < best_dist:
                            best_dist = dist
                            best_val = hl
        if best_val is not None:
            return best_val
    return None


def _read_gold_badge_under_anchor(
    crop_bgr: np.ndarray,
    ocr: BoxOcrWorker,
    lines: list[dict],
) -> int | None:
    """Universal layout-based reader: locate '家园等级' text anchor, crop the golden circular badge
    directly beneath it, mask out the outer gold ring, and read the dark-ink digits inside."""
    if crop_bgr.size == 0 or not lines:
        return None
    ch, cw = crop_bgr.shape[:2]
    anchor = None
    for ln in lines:
        compact = re.sub(r"\s+", "", str(ln.get("text", "")))
        if any(k in compact for k in ("家园等级", "家圆等级", "家园", "星园")):
            anchor = ln
            break
    if anchor is None:
        return None

    ax = float(anchor.get("x", 0))
    ay = float(anchor.get("y", 0))
    aw = max(20.0, float(anchor.get("w", 80)))
    ah = max(10.0, float(anchor.get("h", 20)))

    bx1 = max(0, int(ax + aw * 0.12))
    bx2 = min(cw, int(ax + aw * 0.88))
    by1 = max(0, int(ay + ah * 1.25))
    by2 = min(ch, int(ay + ah * 4.20))
    if bx2 - bx1 < 16 or by2 - by1 < 16:
        return None

    badge = crop_bgr[by1:by2, bx1:bx2]
    gray = cv2.cvtColor(badge, cv2.COLOR_BGR2GRAY)
    bh, bw = gray.shape[:2]
    cmask = np.zeros_like(gray)
    cv2.circle(cmask, (bw // 2, bh // 2), max(6, int(min(bw, bh) * 0.35)), 255, -1)

    candidates: list[int] = []
    for th in (160, 175, 190):
        ink = ((gray < th) & (cmask > 0)).astype(np.uint8) * 255
        canvas = 255 - ink
        canvas = cv2.copyMakeBorder(canvas, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
        txt = str(ocr.recognize(cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR), scale=3.0).get("text", ""))
        for m in re.finditer(r"(?<!\d)(\d{1,3})(?!\d)", txt.replace("O", "0").replace("o", "0")):
            val = int(m.group(1))
            if 1 <= val <= 200:
                candidates.append(val)

    if not candidates:
        for th in (205, 185):
            _, b = cv2.threshold(gray, th, 255, cv2.THRESH_BINARY)
            b = cv2.copyMakeBorder(b, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
            txt = str(ocr.recognize(cv2.cvtColor(b, cv2.COLOR_GRAY2BGR), scale=3.0).get("text", ""))
            for m in re.finditer(r"(?<!\d)(\d{1,3})(?!\d)", txt.replace("O", "0").replace("o", "0")):
                val = int(m.group(1))
                if 1 <= val <= 200:
                    candidates.append(val)

    if not candidates:
        return None
    multi = [v for v in candidates if v >= 10]
    pool = multi if multi else candidates
    return max(set(pool), key=lambda v: (pool.count(v), v))


def read_profile_card_stats(
    frame: np.ndarray, ocr: BoxOcrWorker
) -> tuple[str | None, int | None, int | None, int | None, int | None]:
    """从「玩家名片」页面读取玩家名字、账号等级、当前经验、经验上限与家园等级。"""
    account_name: str | None = None
    account_level: int | None = None
    account_exp: int | None = None
    account_exp_max: int | None = None
    home_level: int | None = None

    # 右侧名片主体信息区 + 宽范围兜底（兼容不同分辨率/皮肤与深浅色文字）
    candidate_boxes = (
        (0.440, 0.095, 0.960, 0.500),
        (0.560, 0.115, 0.920, 0.410),
    )
    modes: tuple[tuple[str, int] | None, ...] = (
        None,
        ("bin", 160),
        ("inv", 175),
        ("bin", 130),
        ("inv", 205),
    )

    for bounds in candidate_boxes:
        panel_crop = resource_crop(frame, bounds)
        for mode in modes:
            res = _ocr_crop_full(frame, ocr, bounds, scale=2.4, threshold_mode=mode)
            raw = str(res.get("text", ""))
            lines = res.get("lines") or []
            if not raw and not lines:
                continue
            norm = (
                raw.replace("／", "/")
                .replace("｜", "|")
                .replace("：", ":")
                .replace(",", "")
                .replace("，", "")
                .replace("O", "0")
                .replace("o", "0")
            )
            if account_name is None:
                account_name = _extract_name_from_lines(lines)
            if home_level is None and mode is None:
                # Primary universal method: find '家园等级' text anchor and read the circular badge directly beneath it
                home_level = _read_gold_badge_under_anchor(panel_crop, ocr, lines)
            if account_level is None:
                without_home = re.sub(r"(?:家\s*园|家\s*圆|星\s*园)(?:等\s*级)?\D{0,12}\d{1,3}", " ", norm)
                m_lv = re.search(r"(?:[LI1l][vV]|等\s*级)\s*[.．:]?\s*(\d{1,3})", without_home)
                if m_lv:
                    lv = int(m_lv.group(1))
                    if 1 <= lv <= 200:
                        account_level = lv
            if account_exp is None or account_exp_max is None:
                m_exp = re.search(
                    r"(?:EXP|经验)\s*[:.]?\s*(\d[\d\s]{0,7}?)\s*[/|lI]\s*(\d[\d\s]{0,7})",
                    norm,
                    re.IGNORECASE,
                )
                if not m_exp:
                    for cand in re.finditer(r"(?<!\d)(\d{1,7})\s*[/|]\s*(\d{2,7})(?!\d)", norm):
                        c_cur, c_max = int(cand.group(1)), int(cand.group(2))
                        if c_max >= 50 and 0 <= c_cur <= c_max * 2:
                            m_exp = cand
                            break
                if m_exp:
                    cur_s = re.sub(r"\s+", "", m_exp.group(1))
                    max_s = re.sub(r"\s+", "", m_exp.group(2))
                    if cur_s.isdigit() and max_s.isdigit():
                        cur_e, max_e = int(cur_s), int(max_s)
                        if max_e > 0 and cur_e <= max_e * 2:
                            account_exp, account_exp_max = cur_e, max_e
            if all(v is not None for v in (account_name, account_level, account_exp, account_exp_max, home_level)):
                break
        if all(v is not None for v in (account_name, account_level, account_exp, account_exp_max, home_level)):
            break

    return account_name, account_level, account_exp, account_exp_max, home_level


def capture_game_frame(capture: ContinuousWindowCapture) -> np.ndarray:
    frame = capture.wait_frame()
    if frame is None:
        raise RuntimeError("未取得游戏画面，请确认游戏窗口没有最小化。")
    return frame


def main() -> None:
    parser = argparse.ArgumentParser(description="APtools Automated Resource Updater")
    parser.add_argument("--hwnd", type=int, default=0)
    parser.add_argument("--hotkey", default="ESC")
    args = parser.parse_args()

    ocr: BoxOcrWorker | None = None
    capture = None
    try:
        ocr = BoxOcrWorker()
        emit({"type": "progress", "step": 1, "total": 4, "message": "正在定位游戏窗口..."})
        hwnd = args.hwnd if (args.hwnd and visible_client(args.hwnd)) else find_game_window()
        if not hwnd:
            emit({"type": "error", "message": "未找到可见的游戏窗口，请先打开游戏并取消最小化"})
            sys.exit(1)

        USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
        USER32.SetForegroundWindow(hwnd)
        time.sleep(0.35)
        if USER32.GetForegroundWindow() != hwnd:
            emit({"type": "error", "message": "无法把游戏切到前台，请确认游戏窗口可操作后重试。"})
            return

        rect = visible_client(hwnd)
        if not rect:
            emit({"type": "error", "message": "无法获取游戏窗口区域"})
            sys.exit(1)

        capture = ContinuousWindowCapture(hwnd, content_only=True)

        def require_foreground() -> None:
            if USER32.GetForegroundWindow() != hwnd:
                raise RuntimeError("游戏已离开前台，委托更新已停止。")

        def click_point(x: float, y: float) -> None:
            require_foreground()
            rect = capture.input_rect(visible_client(hwnd))
            if rect is None:
                raise RuntimeError("游戏窗口不可见，委托更新已停止。")
            left, top, width, height = rect
            point = wt.POINT(round(left + x * width), round(top + y * height))
            window_at_point = USER32.WindowFromPoint(point)
            if USER32.GetAncestor(window_at_point, 2) != hwnd:  # GA_ROOT
                raise RuntimeError("游戏中的目标按钮被其他窗口遮挡，委托更新已停止。")
            click_client(rect, x * width, y * height)

        def transition_frames(
            timeout: float = 12.0, settle: float = 1.5
        ) -> Iterator[np.ndarray | None]:
            deadline = time.monotonic() + timeout
            time.sleep(settle)
            while (remaining := deadline - time.monotonic()) > 0:
                require_foreground()
                yield capture.wait_frame(timeout=min(1.0, remaining))
                time.sleep(0.60)

        def wait_for_page(
            *expected: str, detail_closed: bool = False, loading: bool = False
        ) -> tuple[np.ndarray, str]:
            page = previous_page = "unknown"
            frames = transition_frames(timeout=25.0, settle=2.5) if loading else transition_frames()
            for frame in frames:
                page = identify_resource_page(frame, ocr) if frame is not None else "unknown"
                if frame is None or page not in expected or (detail_closed and stamina_details(frame)[0]):
                    previous_page = "unknown"
                    continue
                if page == previous_page:
                    return frame, page
                previous_page = page
            target = "或".join(PAGE_NAMES[item] for item in expected)
            raise RuntimeError(f"等待{target}加载超时（当前：{PAGE_NAMES[page]}）。")

        def stamina_details(frame: np.ndarray) -> tuple[bool, int | None, int | None, int | None]:
            height, width = frame.shape[:2]
            res_factor = max(1.0, 2560.0 / max(960, width))
            timer = frame[int(height * 0.316):int(height * 0.361), int(width * 0.38):int(width * 0.62)]
            next_sec, full_sec = parse_stamina_recovery(ocr.recognize(timer, scale=2.0 * res_factor).get("text", ""))
            if next_sec is None and full_sec is None:
                title = frame[int(height * 0.255):int(height * 0.298), int(width * 0.20):int(width * 0.31)]
                title_text = re.sub(r"\s+", "", ocr.recognize(title, scale=2.0 * res_factor).get("text", ""))
                if "恢复原初之流" not in title_text:
                    return False, None, None, None
            counter = frame[int(height * 0.018):int(height * 0.060), int(width * 0.91):int(width * 0.979)]
            value = parse_stamina(ocr.recognize(counter, scale=2.0 * res_factor).get("text", ""))
            if next_sec is not None and not 0 <= next_sec <= 360:
                next_sec = None
            if value is not None and value < 300 and next_sec is not None and full_sec is not None:
                expected = (299 - value) * 360 + next_sec
                if not 0 <= expected - full_sec < 60:
                    left = timer[:, : int(timer.shape[1] * 0.52)]
                    right = timer[:, int(timer.shape[1] * 0.52) :]
                    next_check, _ = parse_stamina_recovery(ocr.recognize(left, scale=3.0 * res_factor).get("text", ""))
                    _, full_check = parse_stamina_recovery(ocr.recognize(right, scale=3.0 * res_factor).get("text", ""))
                    if next_check == next_sec:
                        full_sec = full_check if full_check is not None and 0 <= expected - full_check < 60 else None
                    elif next_check is not None and 0 <= next_check <= 360 and 0 <= (299 - value) * 360 + next_check - full_sec < 60:
                        next_sec = next_check
                    else:
                        next_sec = full_sec = None
            return True, value, next_sec, full_sec

        stamina_val = stamina_next = stamina_full = stamina_sample_ms = None
        remnant_remaining = blue_keystones = gold_keystones = None
        account_name: str | None = None
        account_level = account_exp = account_exp_max = home_level = None
        detected_uid: str | None = None
        warnings = []

        def save_details(value, next_sec, full_sec, sampled_at_ms) -> None:
            nonlocal stamina_val, stamina_next, stamina_full, stamina_sample_ms
            if value is not None:
                stamina_val = value
                stamina_next, stamina_full = next_sec, full_sec
                stamina_sample_ms = sampled_at_ms
            elif next_sec is not None and stamina_val is not None and stamina_val < 300:
                expected = (299 - stamina_val) * 360 + next_sec
                if full_sec is not None and 0 <= expected - full_sec < 60:
                    stamina_next, stamina_full = next_sec, full_sec
                    stamina_sample_ms = sampled_at_ms

        def read_daily(frame: np.ndarray) -> tuple[np.ndarray, str]:
            nonlocal stamina_val, stamina_sample_ms
            stamina_sample_ms = round(time.time() * 1000)
            stamina_val = read_daily_stamina(frame, ocr)
            if stamina_val == 300:
                return frame, "daily"
            plus_candidates = [(0.930, 0.041), (0.934, 0.041), (0.922, 0.041)]
            click_point(*plus_candidates[0])
            detail_seen = False
            attempts = 0
            for idx, detail_frame in enumerate(transition_frames(timeout=14.0, settle=0.9)):
                if detail_frame is None:
                    detail_seen = False
                    continue
                sampled_at_ms = round(time.time() * 1000)
                opened, value, next_sec, full_sec = stamina_details(detail_frame)
                if opened and detail_seen:
                    save_details(value, next_sec, full_sec, sampled_at_ms)
                    if stamina_next is None and stamina_full is None and stamina_val != 300:
                        warnings.append("未读到体力恢复计时")
                    click_point(0.822, 0.263)
                    return wait_for_page("daily", detail_closed=True)
                if not opened and idx in (1, 3) and attempts + 1 < len(plus_candidates):
                    attempts += 1
                    click_point(*plus_candidates[attempts])
                    time.sleep(0.45)
                detail_seen = opened
            raise RuntimeError("等待体力详情加载超时。")

        try:
            emit({"type": "progress", "step": 1, "total": 5, "message": "正在打开菜单并读取等级经验..."})
            frame = capture_game_frame(capture)
            detected_uid = detect_hud_uid(frame, ocr)
            detail_sample_ms = round(time.time() * 1000)
            page = identify_resource_page(frame, ocr)
            was_on_detail = False
            if page in ("daily", "unknown"):
                was_on_detail, value, next_sec, full_sec = stamina_details(frame)
                if was_on_detail:
                    save_details(value, next_sec, full_sec, detail_sample_ms)
                    click_point(0.822, 0.263)
                    frame, page = wait_for_page("daily", detail_closed=True)
            started_in_world = page == "world"
            if started_in_world:
                require_foreground()
                send_key("ESC")
                frame, page = wait_for_page("menu")
                if not detected_uid:
                    detected_uid = detect_hud_uid(frame, ocr)

            if page == "menu":
                # 先在菜单左上角尝试兜底读取玩家名字与账号等级（以防名片打开失败）
                try:
                    menu_res = _ocr_crop_full(frame, ocr, (0.015, 0.030, 0.340, 0.220), scale=2.2)
                    menu_lv_raw = str(menu_res.get("text", ""))
                    if account_name is None:
                        account_name = _extract_name_from_lines(menu_res.get("lines") or [])
                    m_menu_lv = re.search(
                        r"[LI1l][vV]\.?\s*(\d{1,3})",
                        menu_lv_raw.replace("O", "0").replace("o", "0"),
                    )
                    if m_menu_lv:
                        lv_cand = int(m_menu_lv.group(1))
                        if 1 <= lv_cand <= 200:
                            account_level = lv_cand
                except Exception:
                    pass

                # 点击左上角头像进入「玩家名片」读取玩家名字、账号等级、经验与家园等级
                try:
                    click_point(0.056, 0.098)
                    frame, page = wait_for_page("profile_card")
                except RuntimeError as exc:
                    # 若名片已打开但标题 OCR 未命中，直接对当前帧做一次补读后再返回菜单
                    probe_frame = capture.wait_frame(timeout=1.0)
                    if probe_frame is not None:
                        if not detected_uid:
                            detected_uid = detect_hud_uid(
                                probe_frame,
                                ocr,
                                extra_regions=(
                                    (0.520, 0.100, 0.950, 0.500),
                                    (0.020, 0.100, 0.480, 0.500),
                                ),
                            )
                        p_name, p_lv, p_exp, p_max, p_home = read_profile_card_stats(probe_frame, ocr)
                        if any(v is not None for v in (p_name, p_lv, p_exp, p_max, p_home)):
                            account_name = p_name if p_name is not None else account_name
                            account_level = p_lv if p_lv is not None else account_level
                            account_exp = p_exp if p_exp is not None else account_exp
                            account_exp_max = p_max if p_max is not None else account_exp_max
                            home_level = p_home if p_home is not None else home_level
                            click_point(0.974, 0.042)
                            try:
                                frame, page = wait_for_page("menu")
                            except RuntimeError:
                                frame = capture_game_frame(capture)
                                page = identify_resource_page(frame, ocr)
                        else:
                            warnings.append(f"等级经验读取提示：{exc}")
                            frame = probe_frame
                            page = identify_resource_page(frame, ocr)
                    else:
                        warnings.append(f"等级经验读取提示：{exc}")

            if page == "profile_card":
                if not detected_uid:
                    detected_uid = detect_hud_uid(
                        frame,
                        ocr,
                        extra_regions=(
                            (0.520, 0.100, 0.950, 0.500),
                            (0.020, 0.100, 0.480, 0.500),
                        ),
                    )
                p_name, p_lv, p_exp, p_max, p_home = read_profile_card_stats(frame, ocr)
                if p_name is not None:
                    account_name = p_name
                if p_lv is not None:
                    account_level = p_lv
                if p_exp is not None:
                    account_exp = p_exp
                if p_max is not None:
                    account_exp_max = p_max
                if p_home is not None:
                    home_level = p_home
                click_point(0.974, 0.042)
                frame, page = wait_for_page("menu")

            emit({"type": "progress", "step": 2, "total": 5, "message": "正在打开委托界面..."})
            if page == "menu":
                click_point(0.883, 0.795)
                frame, page = wait_for_page("region", "star", loading=True)
            if page == "unknown":
                raise RuntimeError("未识别当前游戏界面，请回到大世界或委托页面后重试。")

            if page == "daily":
                if not was_on_detail or stamina_val is None:
                    frame, page = read_daily(frame)
                click_point(0.974, 0.042)
                frame, page = wait_for_page("region", "star")
            if page == "crisis":
                blue_keystones, gold_keystones = parse_keystones(frame, ocr)
                click_point(0.974, 0.042)
                frame, page = wait_for_page("star")
            if page == "star":
                click_point(0.412, 0.961)
                frame, page = wait_for_page("region")

            emit({"type": "progress", "step": 3, "total": 5, "message": "正在查看本周往厄残影进度..."})
            remnant_remaining = read_weekly_remaining(frame, ocr)
            emit({"type": "progress", "step": 4, "total": 5, "message": "正在读取当前体力..."})
            if stamina_val is None:
                click_point(0.671, 0.650)
                frame, page = wait_for_page("daily")
                frame, page = read_daily(frame)
                click_point(0.974, 0.042)
                frame, page = wait_for_page("region", "star")

            emit({"type": "progress", "step": 5, "total": 5, "message": "正在读取危机讨伐晶钥石数量..."})
            if blue_keystones is None or gold_keystones is None:
                if page == "region":
                    click_point(0.577, 0.961)
                    frame, page = wait_for_page("star")
                click_point(0.670, 0.727)
                frame, page = wait_for_page("crisis")
                blue_keystones, gold_keystones = parse_keystones(frame, ocr)
                click_point(0.974, 0.042)
                frame, page = wait_for_page("star")

            if started_in_world:
                require_foreground()
                send_key("ESC")
        except (RuntimeError, OSError) as exc:
            warnings.append(str(exc))

        found_parts = []
        if account_name:
            found_parts.append(f"玩家 {account_name}")
        if detected_uid:
            found_parts.append(f"UID {detected_uid}")
        if account_level is not None:
            exp_part = f" (EXP {account_exp}/{account_exp_max})" if (account_exp is not None and account_exp_max is not None) else ""
            found_parts.append(f"等级 Lv.{account_level}{exp_part}")
        if home_level is not None:
            found_parts.append(f"家园 Lv.{home_level}")
        if stamina_val is not None:
            found_parts.append(f"体力 {stamina_val}/300")
            if stamina_next is not None:
                minutes, seconds = divmod(stamina_next, 60)
                found_parts.append(f"下次恢复 {minutes}分{seconds:02d}秒")
            if stamina_full is not None:
                hours, minutes = divmod(stamina_full // 60, 60)
                found_parts.append(f"回满 {hours}时{minutes:02d}分")
            elif stamina_next is not None and stamina_val < 300:
                full_estimate = (299 - stamina_val) * 360 + stamina_next
                hours, minutes = divmod(full_estimate // 60, 60)
                found_parts.append(f"预计回满 {hours}时{minutes:02d}分")
        if remnant_remaining is not None:
            found_parts.append(f"往厄残影还差 {remnant_remaining}/3")
        if blue_keystones is not None:
            found_parts.append(f"蓝色晶钥石 {blue_keystones}")
        if gold_keystones is not None:
            found_parts.append(f"金色晶钥石 {gold_keystones}")

        missing_parts = [
            label for label, value in (
                ("UID", detected_uid),
                ("等级", account_level),
                ("体力", stamina_val), ("往厄残影", remnant_remaining),
                ("蓝色晶钥石", blue_keystones), ("金色晶钥石", gold_keystones),
            ) if value is None
        ]
        summary = " · ".join(found_parts + warnings)
        if missing_parts:
            missing = "、".join(missing_parts)
            summary = f"{summary} · 未读到{missing}" if summary else f"未读到{missing}"
        emit({
            "type": "result",
            "ok": len(found_parts) > 0,
            "detectedUid": detected_uid,
            "accountName": account_name,
            "stamina": stamina_val,
            "staminaMax": 300,
            "staminaNextSeconds": stamina_next,
            "staminaFullSeconds": stamina_full,
            "staminaSampledAtMs": stamina_sample_ms,
            "remnantRemaining": remnant_remaining,
            "remnantTotal": 3,
            "blueKeystones": blue_keystones,
            "goldKeystones": gold_keystones,
            "accountLevel": account_level,
            "accountExp": account_exp,
            "accountExpMax": account_exp_max,
            "homeLevel": home_level,
            "message": summary,
        })
    except (RuntimeError, OSError) as exc:
        emit({"type": "error", "message": str(exc)})
    finally:
        if capture is not None:
            capture.close()
        if ocr is not None:
            ocr.close()


if __name__ == "__main__":
    main()
