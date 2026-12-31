"""APtools Gacha History Auto-Pagination Scanner.

Uses zero-dependency Windows native WinRT OCR (UTF-8) with bounding boxes
(or RapidOCR if installed), continuous background window capture with DWM
border cropping, fuzzy item lookup against mappings.json, and hash-verified
pagination until the final page.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from ctypes import wintypes as wt
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

import cv2
import numpy as np

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
try:
    ct.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        USER32.SetProcessDPIAware()
    except Exception:
        pass

USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.GetClientRect.restype = wt.BOOL
USER32.ClientToScreen.argtypes = (wt.HWND, ct.POINTER(wt.POINT))
USER32.ClientToScreen.restype = wt.BOOL
USER32.IsIconic.argtypes = (wt.HWND,)
USER32.IsIconic.restype = wt.BOOL
USER32.IsWindow.argtypes = (wt.HWND,)
USER32.IsWindow.restype = wt.BOOL
USER32.ShowWindow.argtypes = (wt.HWND, ct.c_int)
USER32.ShowWindow.restype = wt.BOOL
USER32.BringWindowToTop.argtypes = (wt.HWND,)
USER32.BringWindowToTop.restype = wt.BOOL
USER32.SetForegroundWindow.argtypes = (wt.HWND,)
USER32.SetForegroundWindow.restype = wt.BOOL
USER32.GetForegroundWindow.restype = wt.HWND
USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
USER32.GetWindowThreadProcessId.restype = wt.DWORD
USER32.AttachThreadInput.argtypes = (wt.DWORD, wt.DWORD, wt.BOOL)
USER32.AttachThreadInput.restype = wt.BOOL
USER32.SetCursorPos.argtypes = (ct.c_int, ct.c_int)
USER32.SetCursorPos.restype = wt.BOOL
USER32.GetSystemMetrics.argtypes = (ct.c_int,)
USER32.GetSystemMetrics.restype = ct.c_int
USER32.SendInput.argtypes = (wt.UINT, ct.c_void_p, ct.c_int)
USER32.SendInput.restype = wt.UINT
USER32.WindowFromPoint.argtypes = (wt.POINT,)
USER32.WindowFromPoint.restype = wt.HWND
USER32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
USER32.GetAncestor.restype = wt.HWND
USER32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)
USER32.SetWindowPos.restype = wt.BOOL
KERNEL32.GetCurrentThreadId.restype = wt.DWORD
USER32.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
USER32.PostMessageW.restype = wt.BOOL
USER32.keybd_event.argtypes = (wt.BYTE, wt.BYTE, wt.DWORD, ct.c_size_t)
USER32.keybd_event.restype = None

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001
TIME_RE = re.compile(
    r"(20\d{2})\s*[-/—–一年.．·]\s*(\d\s*\d?)\s*[-/—–一月.．·]\s*(\d\s*\d?)\s*日?\s*(\d\s*\d?)\s*[:：]\s*(\d\s*\d)(?:\s*[:：]\s*(\d\s*\d))?"
)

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
    if (-not $netTask.Wait(10000)) {
        throw "WinRT OCR timeout"
    }
    return $netTask.Result
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $langs = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    if ($langs.Count -gt 0) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langs[0])
    }
}
if ($null -eq $engine) {
    [Console]::Out.WriteLine('{"ready":false}')
    [Console]::Out.Flush()
    exit 1
}

[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

$callCount = 0
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $path = $line.Trim()
    if ($path -eq '__EXIT__') { break }
    $callCount++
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
            $minX = 1e9; $minY = 1e9; $maxX = 0.0; $maxY = 0.0
            foreach ($w in $ln.Words) {
                $r = $w.BoundingRect
                if ($r.X -lt $minX) { $minX = $r.X }
                if ($r.Y -lt $minY) { $minY = $r.Y }
                if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
                if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
            }
            if ($maxX -gt $minX) {
                $outLines += @{
                    text = [string]$ln.Text
                    x = [double]$minX
                    y = [double]$minY
                    w = [double]($maxX - $minX)
                    h = [double]($maxY - $minY)
                }
            }
        }
        $payload = @{ text = [string]$res.Text; lines = $outLines } | ConvertTo-Json -Depth 4 -Compress
        [Console]::Out.WriteLine($payload)
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine('{"text":"","lines":[]}')
        [Console]::Out.Flush()
    } finally {
        if ($null -ne $bitmap) { $bitmap.Dispose() }
        if ($null -ne $stream) { $stream.Dispose() }
        if (($callCount % 20) -eq 0) { [System.GC]::Collect() }
    }
}
"""


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


POOL_BANNER_NAMES: list[str] = [
    "桃笺为契",
    "绯影入怀",
    "始源观测",
    "恒常观测",
    "恒序观测",
    "弦定观测",
    "羁点观测",
    "新手观测",
    "角色常驻",
    "灵子常驻",
]


def load_name_lookup(mappings_path: Path) -> list[dict]:
    items: list[dict] = []
    if not mappings_path.is_file():
        return items
    data = json.loads(mappings_path.read_text(encoding="utf-8-sig"))
    for pool_info in data.get("pools", {}).values():
        p_name = str(pool_info.get("name", "")).strip()
        if p_name and p_name not in POOL_BANNER_NAMES:
            POOL_BANNER_NAMES.append(p_name)
    for key, info in data.get("items", {}).items():
        name = str(info.get("name", "")).strip()
        if not name or name.startswith("[test]"):
            continue
        parts = key.split(":")
        item_type = int(parts[0]) if len(parts) == 2 and parts[0].isdigit() else 9
        item_id = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0
        items.append({
            "itemType": item_type,
            "itemId": item_id,
            "itemName": name,
            "cleanName": re.sub(r"[\s「」！【】，、·.]", "", name),
            "stars": int(info.get("stars", 3)),
        })
    # Sort longest names first so substring matches prefer specific names
    items.sort(key=lambda it: len(it["cleanName"]), reverse=True)
    return items


def match_item_in_text(text: str, items: list[dict]) -> dict | None:
    clean = re.sub(r"[\s「」！【】，、·.]", "", text)
    if clean.startswith("名称："):
        clean = clean[3:]
    elif clean.startswith("名称"):
        clean = clean[2:]
    ocr_aliases = (
        ("源干代", "源千代"),
        ("禁咒", "禁呪"),
        ("禁睨", "禁呪"),
        ("禁峴", "禁呪"),
        ("禁卩兄", "禁呪"),
        ("禁口兄", "禁呪"),
        ("芄", "芃"),
        ("凡凡", "芃芃"),
        ("夏丿B", "夏儿"),
        ("夏丿b", "夏儿"),
        ("夏丿乙", "夏儿"),
        ("夏丿", "夏儿"),
        ("牙隹", "雅"),
        ("犭盂", "猛"),
        ("红宝而", "红宝石"),
        ("夜鹗", "夜鸮"),
        ("屋哇哇", "屋嘟娃娃"),
        ("分道扬摭", "分道扬镳"),
        ("涂山小王", "涂山小玉"),
    )
    for src, dst in ocr_aliases:
        clean = clean.replace(src, dst)
    if not clean:
        return None
    for it in items:
        if it["cleanName"] and it["cleanName"] in clean:
            return it
    # Fuzzy fallback for minor 1-character OCR confusions (e.g. 涂山小玉 -> 涂山小王, 分道扬镳 -> 分道扬摭)
    # Strip timestamps, star suffixes like (3星), row type headers, and banner/pool names
    stripped = TIME_RE.sub("", text)
    stripped = re.sub(r"[（(\[]\s*[1-5]\s*星\s*[）)\]]", "", stripped)
    stripped = re.sub(r"[1-5]\s*星", "", stripped)
    compact = re.sub(r"[\s「」！【】，、·.()（）\[\]0-9:：—–\-]+", "", stripped)
    for src, dst in ocr_aliases:
        compact = compact.replace(src, dst)
    for noise in ("名称", "角色", "灵子", *POOL_BANNER_NAMES):
        compact = compact.replace(noise, "")
    candidate = compact
    if len(candidate) >= 2:
        best_ratio = 0.0
        best_item = None
        for it in items:
            name = it["cleanName"]
            if abs(len(name) - len(candidate)) > 1:
                continue
            ratio = SequenceMatcher(None, candidate, name).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_item = it
        if best_item is not None and best_ratio >= 0.72:
            return best_item
    return None


def parse_timestamp_match(m: re.Match[str]) -> tuple[int, str]:
    year, month, day, hour, minute, second = (int(re.sub(r"\s+", "", g)) if g else 0 for g in m.groups())
    dt = datetime(year, month, day, hour, minute, second, tzinfo=timezone(timedelta(hours=8)))
    return int(dt.timestamp()), dt.isoformat()


def post_background_click(hwnd: int, x: int, y: int) -> None:
    lparam = (y << 16) | (x & 0xFFFF)
    USER32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
    time.sleep(0.06)
    USER32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam)


def visible_client(hwnd: int) -> tuple[int, int, int, int] | None:
    if not hwnd or not USER32.IsWindow(hwnd) or USER32.IsIconic(hwnd):
        return None
    r = wt.RECT()
    p = wt.POINT()
    if not USER32.GetClientRect(hwnd, ct.byref(r)) or not USER32.ClientToScreen(hwnd, ct.byref(p)):
        return None
    if r.right >= 320 and r.bottom >= 180:
        return p.x, p.y, r.right, r.bottom
    return None


class ContinuousWindowCapture:
    """Single-session background window capture so every page grab is instant."""

    def __init__(self, hwnd: int, *, content_only=False, game_layout=None) -> None:
        self.content_only = content_only
        self.game_layout = game_layout
        self.view = None
        self.frame_size = None
        self.hwnd = hwnd
        self.latest: tuple[float, np.ndarray] | None = None
        self.control = None
        self._start_capture()

    def _start_capture(self) -> None:
        from wgc_compat import crop_client_area, start_wgc_capture

        hwnd = self.hwnd
        last_copy = [0.0]
        self.frame_interval = .02

        def on_frame_arrived(frame, _control):
            now_mono = time.monotonic()
            if now_mono - last_copy[0] < self.frame_interval:
                return
            last_copy[0] = now_mono
            raw = frame.frame_buffer
            cropped = crop_client_area(hwnd, raw)
            view = cropped if cropped is not None else raw
            # Detach from the reusable capture buffer before publishing across threads.
            image = cv2.cvtColor(view, cv2.COLOR_BGRA2BGR) if view.shape[2] == 4 else view[:, :, :3].copy()
            if self.game_layout is not None:
                image = self.game_layout.crop(image)
            self.latest = (now_mono, image)

        def on_closed():
            self.latest = None

        self.control = start_wgc_capture(
            hwnd,
            on_frame_arrived=on_frame_arrived,
            on_closed=on_closed,
            allow_gdi_fallback=True,
            first_frame_timeout=1.6,
        )

    def rebind_hwnd(self, new_hwnd: int) -> None:
        """Hot-rebind continuous WGC capture to a restarted game window HWND."""
        self.close()
        self.hwnd = int(new_hwnd)
        self.latest = None
        self.view = None
        self.frame_size = None
        self._start_capture()

    def input_rect(self, rect):
        if not rect or self.view is None:
            return rect
        if rect[2:] != self.frame_size:
            raise RuntimeError("游戏窗口尺寸发生变化，请重新扫描")
        v = self.view
        return rect[0]+v.left, rect[1]+v.top, v.width, v.height

    def wait_frame(self, timeout: float = 2.5, *, after=None, stop=None) -> np.ndarray | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if stop is not None and stop.is_set():
                return None
            sample = self.latest
            if sample is not None and (after is None or (sample[0] > after and time.monotonic() - sample[0] <= 2.0)):
                rect = visible_client(self.hwnd)
                frame = sample[1]
                if rect:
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
                if self.content_only:
                    from game_view import content_view
                    if not rect or frame.shape[:2] != (height, width):
                        time.sleep(.05)
                        continue
                    if self.frame_size != (width, height) or self.view is None or (
                            self.view.width == width and self.view.height == height):
                        self.view = content_view(frame)
                        self.frame_size = width, height
                    frame = self.view.crop(frame)
                return frame
            time.sleep(0.008)
        return None

    def close(self) -> None:
        if self.control is not None:
            try:
                self.control.stop()
            except Exception:
                pass
            self.control = None

    def __enter__(self) -> ContinuousWindowCapture:
        return self

    def __exit__(self, _exc_type, _exc_val, _exc_tb) -> None:
        self.close()


class GachaOcrWorker:
    def __init__(self) -> None:
        self.backend = "none"
        self._rapid = None
        self._proc: subprocess.Popen[str] | None = None
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="azpr_gacha_ocr_"))
        self._seq = 0
        self._lock = threading.Lock()

        try:
            from region_ocr import RapidOCR  # type: ignore

            self._rapid = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
            self.backend = "rapidocr"
            return
        except Exception:
            pass

        ps_file = self._tmp_dir / "gacha_ocr.ps1"
        ps_file.write_text(WINRT_BOX_OCR_PS, encoding="utf-8")
        proc = subprocess.Popen(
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
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline() or "{}")
        if ready.get("ready"):
            self._proc = proc
            self.backend = "winrt"
        else:
            proc.kill()

    def recognize_lines(self, image_bgr: np.ndarray) -> list[dict]:
        with self._lock:
            if self.backend == "rapidocr" and self._rapid is not None:
                from ocr_core import rapid_lines, read_crop
                return read_crop(image_bgr, 1, lambda img: rapid_lines(self._rapid, img))

            if self.backend == "winrt" and self._proc is not None:
                if self._proc.poll() is not None:
                    raise RuntimeError("系统 OCR 进程已提前退出")
                ok, buf = cv2.imencode(".png", image_bgr)
                if not ok:
                    return []
                self._seq += 1
                png = self._tmp_dir / f"p_{self._seq % 8}.png"
                png.write_bytes(buf.tobytes())
                assert self._proc.stdin is not None and self._proc.stdout is not None
                self._proc.stdin.write(str(png) + "\n")
                self._proc.stdin.flush()
                raw = self._proc.stdout.readline()
                if not raw:
                    raise RuntimeError("系统 OCR 进程无响应")
                data = json.loads(raw) if raw.strip() else {}
                return data.get("lines", [])
        return []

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


def extract_page_records(
    lines: list[dict],
    items: list[dict],
    *,
    uid: str,
    gacha_type: int,
    pool_name: str,
) -> list[dict]:
    """
    Group OCR lines by horizontal row (Y tolerance ~28px) and extract
    (itemName, timestamp) pairs cleanly even when columns appear on separate boxes.
    """
    if not lines:
        return []
    sorted_lines = sorted(lines, key=lambda ln: (float(ln["y"]), float(ln["x"])))
    rows: list[list[dict]] = []
    for ln in sorted_lines:
        cy = float(ln["y"]) + float(ln["h"]) / 2.0
        placed = False
        for row in rows:
            ref_y = float(row[0]["y"]) + float(row[0]["h"]) / 2.0
            if abs(cy - ref_y) <= max(14.0, float(row[0]["h"]) * 0.85):
                row.append(ln)
                placed = True
                break
        if not placed:
            rows.append([ln])

    records: list[dict] = []
    ts_counter: dict[int, int] = {}
    for row in rows:
        row.sort(key=lambda ln: float(ln["x"]))
        joined = " ".join(str(ln["text"]) for ln in row)
        item = match_item_in_text(joined, items)
        m_time = TIME_RE.search(joined)
        if item is not None and m_time is not None:
            try:
                unix_ts, iso_utc8 = parse_timestamp_match(m_time)
            except ValueError:
                continue
            idx_in_ts = ts_counter.get(unix_ts, 0)
            ts_counter[unix_ts] = idx_in_ts + 1
            rec_id = f"ocr-{gacha_type}-{unix_ts}-{item['itemId']}"
            records.append({
                "uid": uid,
                "recordId": rec_id,
                "rewardIndex": idx_in_ts,
                "gachaType": gacha_type,
                "poolId": gacha_type * 1000 + 1,
                "poolName": pool_name,
                "itemType": item["itemType"],
                "itemId": item["itemId"],
                "itemName": item["itemName"],
                "stars": item["stars"],
                "pulledAtUnix": unix_ts,
                "displayTimeUtc8": iso_utc8,
                "source": "ocr-scan",
            })
    return records


HISTORY_POOLS = (
    (1, "弦定观测", 0.374),
    (2, "羁点观测", 0.432),
    (8, "新手观测", 0.491),
    (9, "角色常驻", 0.549),
    (10, "灵子常驻", 0.608),
)


def history_crop(frame: np.ndarray, x: float, y: float, right: float, bottom: float) -> np.ndarray:
    h, w = frame.shape[:2]
    return frame[round(y * h):round(bottom * h), round(x * w):round(right * w)]


def selected_history_pool(frame: np.ndarray) -> int | None:
    shades = [
        (float(history_crop(frame, 0.154, y - 0.009, 0.167, y + 0.009).mean()), code)
        for code, _, y in HISTORY_POOLS
    ]
    shades.sort()
    return shades[0][1] if shades[1][0] - shades[0][0] >= 22 else None


def _arrow_stats(frame: np.ndarray, x: float) -> tuple[float, float, float]:
    crop = history_crop(frame, x - 0.008, 0.708, x + 0.008, 0.728)
    if crop.size == 0:
        return 255.0, 255.0, 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return float(np.percentile(gray, 10)), float(np.percentile(gray, 20)), float(gray.std())


def arrow_enabled(frame: np.ndarray, x: float) -> bool:
    p10, p20, std = _arrow_stats(frame, x)
    # Calibrated on real 2560x1440 page-1 capture:
    # disabled arrow: min~171, p10~176, p20~179, std~19.5
    # enabled arrow:  min~126, p10~134, p20~145, std~29.5
    return p10 < 156.0 and p20 < 166.0 and std >= 22.0


def next_arrow_enabled(frame: np.ndarray, page: int = 1) -> bool:
    """Detect whether the right-page arrow is clickable, adapting across monitor gamma on page > 1."""
    rp10, rp20, rstd = _arrow_stats(frame, 0.831)
    if not (rp10 < 156.0 and rp20 < 166.0 and rstd >= 22.0):
        return False
    if page > 1:
        # On page > 1 the left arrow (0.264) is guaranteed enabled; compare relative contrast
        # so brighter/darker gamma or HDR never falsely treats a disabled right arrow as clickable.
        lp10, _lp20, lstd = _arrow_stats(frame, 0.264)
        if lp10 < 156.0 and lstd >= 20.0 and (rp10 - lp10) >= 22.0 and rstd <= lstd * 0.80:
            return False
    return True


def page_signature(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    table = history_crop(frame, 0.26, 0.415, 0.842, 0.664)
    counter = history_crop(frame, 0.52, 0.69, 0.58, 0.732)
    table_gray = cv2.cvtColor(cv2.resize(table, (180, 70)), cv2.COLOR_BGR2GRAY)
    counter_gray = cv2.cvtColor(cv2.resize(counter, (65, 38)), cv2.COLOR_BGR2GRAY)
    return table_gray, counter_gray


def history_page_changed(frame: np.ndarray, previous: tuple[np.ndarray, np.ndarray]) -> bool:
    table, counter = page_signature(frame)
    return cv2.absdiff(table, previous[0]).mean() >= 1.2 or cv2.absdiff(counter, previous[1]).mean() >= 2.1


def _page_settled(frame: np.ndarray, reference: tuple[np.ndarray, np.ndarray]) -> bool:
    """Confirm the page animation finished while tolerating subtle live 3D background ripples behind the modal."""
    table, counter = page_signature(frame)
    return float(cv2.absdiff(table, reference[0]).mean()) < 3.6 and float(cv2.absdiff(counter, reference[1]).mean()) < 3.0


def enhance_for_ocr(image_bgr: np.ndarray, scale: float = 2.5) -> np.ndarray:
    """Convert colored game UI text (gold/purple/blue/white) into crisp dark-on-white for WinRT OCR."""
    if image_bgr.size == 0:
        return image_bgr
    up = cv2.resize(image_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
    # Invert dark backgrounds so text becomes dark ink on bright background
    if float(np.median(gray)) < 125.0:
        gray = 255 - gray
    p2_raw, p98_raw = np.percentile(gray, (2.0, 98.0))
    if p98_raw - p2_raw < 18.0:
        padded = cv2.copyMakeBorder(gray, 18, 18, 20, 20, cv2.BORDER_CONSTANT, value=255)
        return cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    p2, p98 = np.percentile(enhanced, (2.0, 98.0))
    if p98 - p2 >= 24.0:
        enhanced = np.clip((enhanced.astype(np.float32) - p2) * (255.0 / (p98 - p2)), 0, 255).astype(np.uint8)
    padded = cv2.copyMakeBorder(enhanced, 18, 18, 20, 20, cv2.BORDER_CONSTANT, value=255)
    return cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)


def row_has_content(frame: np.ndarray, y: float) -> bool:
    """Detect whether a history table row actually has text inside Name/Time cells (vs an empty trailing row)."""
    for left, right in ((0.335, 0.530), (0.685, 0.830)):
        cell = history_crop(frame, left, y + 0.006, right, y + 0.041)
        if cell.size == 0:
            continue
        bg = np.median(cell.reshape(-1, 3), axis=0)
        dist = np.max(np.abs(cell.astype(np.float32) - bg), axis=2)
        if float(np.percentile(dist, 99.5)) >= 28.0 and float((dist > 25).mean()) >= 0.003:
            return True
    return False


def enhance_cell_anchored(image_bgr: np.ndarray, scale: float = 2.5, prefix: str = "名称：") -> np.ndarray:
    """Isolate colored text by RGB distance from background, tight-crop, and prepend a WinRT anchor."""
    if image_bgr.size == 0:
        return image_bgr
    up = cv2.resize(image_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC).astype(np.float32)
    bg = np.median(up.reshape(-1, 3), axis=0)
    dist = np.max(np.abs(up - bg), axis=2)
    p99 = max(25.0, float(np.percentile(dist, 99.5)))
    ink = np.clip((dist / p99) * 255.0, 0, 255).astype(np.uint8)
    ys, xs = np.where(ink > 35)
    if len(xs) > 0 and len(ys) > 0:
        x1, x2 = max(0, int(xs.min()) - 10), min(ink.shape[1], int(xs.max()) + 10)
        y1, y2 = max(0, int(ys.min()) - 10), min(ink.shape[0], int(ys.max()) + 10)
        ink = ink[y1:y2, x1:x2]
    bw = 255 - ink
    bw = cv2.copyMakeBorder(bw, 24, 24, 16, 24, cv2.BORDER_CONSTANT, value=255)
    if prefix:
        from PIL import Image, ImageDraw, ImageFont

        pil = Image.fromarray(bw)
        font_sz = max(24, int(pil.height * 0.42))
        fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        font = None
        for font_name in ("msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc"):
            font_path = fonts_dir / font_name
            if font_path.is_file():
                try:
                    font = ImageFont.truetype(str(font_path), font_sz)
                    break
                except OSError:
                    continue
        if font is None:
            font = ImageFont.load_default()
        prefix_w = int(font_sz * len(prefix) * 1.05) + 12
        combined = Image.new("L", (prefix_w + pil.width, pil.height), 255)
        pd = ImageDraw.Draw(combined)
        pd.text((12, max(2, (pil.height - font_sz) // 2 - 4)), prefix, fill=0, font=font)
        combined.paste(pil, (prefix_w, 0))
        bw = np.array(combined)
    return cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)


def save_diag_crop(diag_dir: Path | None, name: str, crop: np.ndarray) -> None:
    if diag_dir is None or crop.size == 0:
        return
    try:
        diag_dir.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".png", crop)
        if ok:
            (diag_dir / name).write_bytes(buf.tobytes())
    except Exception:
        pass


def verify_timestamps_highres(frame: np.ndarray, ocr: GachaOcrWorker, records: list[dict]) -> None:
    """Re-read the timestamp column at 2.5x high contrast to eliminate 1x 3<->5 digit confusion."""
    if not records:
        return
    strip = history_crop(frame, 0.672, 0.410, 0.846, 0.665)
    enh = enhance_for_ocr(strip, scale=2.5)
    lines = ocr.recognize_lines(enh)
    parsed_ts: list[tuple[float, int, str]] = []
    for ln in lines:
        m = TIME_RE.search(str(ln.get("text", "")))
        if m:
            try:
                ux, iso = parse_timestamp_match(m)
                cy = float(ln["y"]) + float(ln["h"]) / 2.0
                parsed_ts.append((cy, ux, iso))
            except ValueError:
                pass
    parsed_ts.sort(key=lambda item: item[0])
    if len(parsed_ts) == len(records):
        for rec, (_cy, ux, iso) in zip(records, parsed_ts):
            if rec["pulledAtUnix"] != ux:
                rec["pulledAtUnix"] = ux
                rec["displayTimeUtc8"] = iso
                rec["recordId"] = f"ocr-{rec['gachaType']}-{ux}-{rec['itemId']}"


COUNT_ONLY_THREES = os.getenv("APTOOLS_COUNT_THREES") == "1"

def clearly_blue(cell):
    # Require blue foreground strokes against a locally uniform background.
    hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
    h, sat, val = cv2.split(hsv)
    edge = cv2.morphologyEx(val, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    ink = (edge > 25) & (sat >= 50) & (val >= 80)
    hues = h[ink]
    if hues.size < max(16, cell.shape[0] * cell.shape[1] * .003):
        return False
    return (np.mean((hues >= 90) & (hues <= 115)) >= .90
            and np.mean(((hues >= 120) & (hues <= 165)) | ((hues >= 10) & (hues <= 38))) < .03)


def anonymous_three(row):
    row.update(itemId=0, itemType=0, itemName="三星（仅计数）",
               recordId=f"ocr-{row['gachaType']}-{row['pulledAtUnix']}-0")


def _recover_single_fast_row(ocr, lookup, uid, code, name, label_crop, stamp_crop, tier_hint):
    """Recover a single uncertain row using only its two tiny cells instead of full-page OCR."""
    name_text = ""
    if not (COUNT_ONLY_THREES and tier_hint == 3):
        for name_img in (
            cv2.resize(label_crop, None, fx=2.2, fy=2.2, interpolation=cv2.INTER_CUBIC),
            enhance_for_ocr(label_crop, scale=2.5),
            enhance_cell_anchored(label_crop, scale=2.5, prefix="名称："),
        ):
            cand = " ".join(str(ln["text"]) for ln in ocr.recognize_lines(name_img)).strip()
            if match_item_in_text(cand, lookup) is not None:
                name_text = cand
                break
            if not name_text and cand:
                name_text = cand

    time_match = None
    for time_img in (
        enhance_for_ocr(stamp_crop, scale=2.2),
        cv2.resize(stamp_crop, None, fx=2.2, fy=2.2, interpolation=cv2.INTER_CUBIC),
    ):
        cand_ts = " ".join(str(ln["text"]) for ln in ocr.recognize_lines(time_img)).strip()
        m = TIME_RE.search(cand_ts)
        if m:
            time_match = m
            break
    if time_match is None:
        return None
    if COUNT_ONLY_THREES and tier_hint == 3:
        unix, iso = parse_timestamp_match(time_match)
        row = {
            "uid": uid, "gachaType": code, "poolId": code * 1000 + 1,
            "poolName": name, "stars": 3, "pulledAtUnix": unix,
            "displayTimeUtc8": iso, "source": "ocr-scan", "rewardIndex": 0,
        }
        anonymous_three(row)
        return row
    if not name_text:
        return None
    rows = extract_page_records(
        [{"text": f"{name_text} {time_match.group(0)}", "x": 0, "y": 0, "w": 1, "h": 1}],
        lookup, uid=uid, gacha_type=code, pool_name=name,
    )
    if len(rows) == 1:
        if tier_hint and rows[0]["stars"] != tier_hint:
            # Color tier disagrees with fuzzy match -> let full-page reader double-check
            return None
        return rows[0]
    return None


def read_history_rows_fast(frame, ocr, lookup, uid, code, name):
    """Read timestamps + non-3★ names in a single batched rec-only pass, with per-row recovery."""
    rapid = getattr(ocr, "_rapid", None)
    rec = getattr(rapid, "text_rec", None) or getattr(rapid, "text_recognizer", None)
    if not callable(rec):
        return None
    occupied_indices = [i for i in range(5) if row_has_content(frame, 0.415 + i * 0.049)]
    if not occupied_indices:
        return None
    # Contiguous rows from row 0 only (if there's a gap, defer to full reader).
    if occupied_indices != list(range(len(occupied_indices))):
        return None
    cells = {}
    tiers: dict[int, int | None] = {}
    raw_crops: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for i in occupied_indices:
        y = 0.415 + i * 0.049
        label = history_crop(frame, 0.320, y, 0.545, y + 0.047)
        stamp = history_crop(frame, 0.672, y, 0.846, y + 0.047)
        raw_crops[i] = (label, stamp)
        tier = quick_tier(label)
        if tier is None and (clearly_blue(label) or gray_three(label)):
            tier = 3
        tiers[i] = tier
        cells[i] = [stamp] if (COUNT_ONLY_THREES and tier == 3) else [stamp, label]

    results: list[dict | None] = [None] * len(occupied_indices)
    pending = list(occupied_indices)
    for retry in (False, True):
        batch = [cell for i in pending for cell in cells[i]]
        if retry:
            batch = [enhance_for_ocr(cell, scale=2.0) for cell in batch]
        try:
            raw = rec(batch)
            pairs = raw[0] if isinstance(raw, tuple) else raw
            if not pairs or len(pairs) != len(batch):
                return None
            cursor = iter(pairs)
            for i in pending:
                stamp, confidence = next(cursor)
                label, score = next(cursor) if len(cells[i]) == 2 else (None, 1.0)
                match = TIME_RE.search(stamp.strip())
                if confidence < 0.82 or not match:
                    continue
                if label is None:
                    unix, iso = parse_timestamp_match(match)
                    results[i] = {
                        "uid": uid, "gachaType": code, "poolId": code * 1000 + 1,
                        "poolName": name, "stars": 3, "pulledAtUnix": unix,
                        "displayTimeUtc8": iso, "source": "ocr-scan", "rewardIndex": 0,
                    }
                    anonymous_three(results[i])
                    continue
                if score < 0.72:
                    continue
                lines = [{"text": f"{label} {match.group(0)}", "x": 0, "y": 0, "w": 1, "h": 1}]
                rows = extract_page_records(lines, lookup, uid=uid, gacha_type=code, pool_name=name)
                if len(rows) == 1:
                    row = rows[0]
                    # Reject low-confidence fuzzy matches unless color tier corroborates the star rarity
                    if score < 0.82 and tiers[i] is not None and row["stars"] != tiers[i]:
                        continue
                    results[i] = row
        except Exception:
            return None
        pending = [i for i in pending if results[i] is None]
        if not pending:
            return results

    # Partial recovery: if at most 2 rows missed the fast batch, fix ONLY those rows in-place
    # instead of throwing away the whole page and running slow 2560px full-page OCR!
    if 0 < len(pending) <= 2:
        for i in list(pending):
            lbl_img, ts_img = raw_crops[i]
            rec_row = _recover_single_fast_row(ocr, lookup, uid, code, name, lbl_img, ts_img, tiers[i])
            if rec_row is not None:
                results[i] = rec_row
        if all(r is not None for r in results):
            return results
    return None


def assign_occurrences(records, counts):
    # Match the database's minute bucket even if OCR supplied seconds.
    for row in records:
        key = (row["uid"], row["gachaType"], row["itemType"], row["itemId"], row["pulledAtUnix"] // 60)
        row["rewardIndex"] = counts.get(key, 0)
        counts[key] = row["rewardIndex"] + 1


def read_history_rows(frame, ocr, lookup, uid, code, name, diag_dir: Path | None = None, page: int = 0, variant_index=0):
    if variant_index == 0:
        fast = read_history_rows_fast(frame, ocr, lookup, uid, code, name)
        if fast is not None:
            return fast
    roi_y0 = 0.14
    roi = history_crop(frame, 0.10, roi_y0, 0.90, 0.86)
    # Use two effective resolutions so a resampling artefact is less likely to
    # produce identical wrong IDs. Restore line geometry using actual pixel sizes.
    target = (2560, 2880, 2400, 2720)[variant_index % 4]
    ratio = target / frame.shape[1]
    if abs(ratio - 1) < .005:
        roi_for_ocr = roi
    else:
        roi_for_ocr = cv2.resize(roi, None, fx=ratio, fy=ratio,
                                 interpolation=cv2.INTER_AREA if ratio < 1 else cv2.INTER_CUBIC)
    lines = ocr.recognize_lines(roi_for_ocr)
    sx = roi.shape[1] / roi_for_ocr.shape[1]
    sy = roi.shape[0] / roi_for_ocr.shape[0]
    for ln in lines:
        for key, factor in (("x", sx), ("y", sy), ("w", sx), ("h", sy)):
            ln[key] = float(ln[key]) * factor
    joined = "".join("".join(str(line["text"]).split()) for line in lines)
    if "历史记录" not in joined and "抽卡时间" not in joined:
        raise RuntimeError("请将游戏留在观测的「历史记录」页面。")

    if any(phrase in joined for phrase in ("暂无记录", "暂无数据", "没有抽卡记录", "暂无观测记录", "暂无历史", "无记录")):
        return []
    full_records = extract_page_records(lines, lookup, uid=uid, gacha_type=code, pool_name=name)
    if len(full_records) == 5:
        verify_timestamps_highres(frame, ocr, full_records)
        return full_records

    results = []
    gap = False
    for index in range(5):
        y = 0.415 + index * 0.049
        row_lines = [
            line for line in lines
            if y <= roi_y0 + (line["y"] + line["h"] / 2) / frame.shape[0] < y + 0.047
            and line["x"] >= frame.shape[1] * 0.15
        ]
        records = extract_page_records(row_lines, lookup, uid=uid, gacha_type=code, pool_name=name)
        occupied = len(records) == 1 or row_has_content(frame, y)
        if not occupied:
            gap = True
            continue
        if gap:
            raise RuntimeError(f"{name}第 {index + 1} 行前存在漏读")
        if len(records) == 1:
            results.append(records[0])
            continue
        row = history_crop(frame, 0.257, y, 0.842, y + 0.047)
        # Try upscaled color row, raw row, then high-contrast black-on-white preprocessing
        for variant in (
            cv2.resize(row, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC),
            row,
            enhance_for_ocr(row, scale=2.5),
        ):
            row_lines = ocr.recognize_lines(variant)
            records = extract_page_records(row_lines, lookup, uid=uid, gacha_type=code, pool_name=name)
            if len(records) == 1:
                break
        if len(records) == 1:
            results.append(records[0])
            continue
        text = "".join("".join(str(line["text"]).split()) for line in row_lines)
        if text or row_has_content(frame, y):
            name_crop = history_crop(frame, 0.320, y, 0.545, y + 0.047)
            time_crop = history_crop(frame, 0.672, y, 0.846, y + 0.047)
            name_text = ""
            for name_img in (
                cv2.resize(name_crop, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC),
                enhance_cell_anchored(name_crop, scale=2.5, prefix="名称："),
                enhance_for_ocr(name_crop, scale=3.0),
            ):
                candidate_txt = " ".join(str(line["text"]) for line in ocr.recognize_lines(name_img)).strip()
                if match_item_in_text(candidate_txt, lookup) is not None:
                    name_text = candidate_txt
                    break
                if not name_text and candidate_txt:
                    name_text = candidate_txt
            time_text = ""
            for time_img in (
                enhance_for_ocr(time_crop, scale=2.5),
                cv2.resize(time_crop, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC),
            ):
                candidate_ts = " ".join(str(line["text"]) for line in ocr.recognize_lines(time_img)).strip()
                if TIME_RE.search(candidate_ts):
                    time_text = candidate_ts
                    break
                if not time_text and candidate_ts:
                    time_text = candidate_ts
            recovered = extract_page_records(
                [{"text": f"{name_text} {time_text}".strip(), "x": 0, "y": 0, "w": 1, "h": 1}],
                lookup, uid=uid, gacha_type=code, pool_name=name,
            )
            if len(recovered) == 1:
                results.append(recovered[0])
            else:
                save_diag_crop(diag_dir, f"gacha_fail_p{code}_page{page}_row{index + 1}.png", row)
                raise RuntimeError(f"{name}第 {index + 1} 行未能完整识别（{name_text or '无名称'} / {time_text or '无时间'}），请保留该页重试。")
    if not results:
        raise RuntimeError(f"{name}未读到有效记录，无法确认该卡池为空。")
    verify_timestamps_highres(frame, ocr, results)
    return results


class _MouseInput(ct.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ct.c_size_t),
    ]


class _InputUnion(ct.Union):
    _fields_ = [("mi", _MouseInput)]


class _Input(ct.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _InputUnion)]


def ensure_foreground(hwnd: int, timeout: float = 2.5) -> bool:
    if not hwnd or not USER32.IsWindow(hwnd):
        return False
    if USER32.IsIconic(hwnd):
        USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.25)
    HWND_TOPMOST = wt.HWND(-1)
    HWND_NOTOPMOST = wt.HWND(-2)
    SWP_NOSIZE_NOMOVE = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
    deadline = time.monotonic() + timeout
    attempt = 0
    while time.monotonic() < deadline:
        fg = USER32.GetForegroundWindow()
        if fg == hwnd:
            time.sleep(0.06)
            return True
        attempt += 1
        fg_tid = USER32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = KERNEL32.GetCurrentThreadId()
        attached = bool(fg_tid and fg_tid != cur_tid and USER32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            # Sending a neutral Alt-up key event unlocks Windows foreground focus restrictions.
            USER32.keybd_event(0x12, 0, 0x0002, 0)
            USER32.ShowWindow(hwnd, 5)  # SW_SHOW
            if attempt >= 2:
                # Briefly lift z-order so the game reliably surfaces above any covering window
                USER32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE)
                USER32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE)
            USER32.BringWindowToTop(hwnd)
            USER32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                USER32.AttachThreadInput(cur_tid, fg_tid, False)
        time.sleep(0.10)
    return USER32.GetForegroundWindow() == hwnd


def send_absolute_click(sx: int, sy: int, rest_sx: int | None = None, rest_sy: int | None = None) -> bool:
    vx = USER32.GetSystemMetrics(76)
    vy = USER32.GetSystemMetrics(77)
    vw = max(1, USER32.GetSystemMetrics(78))
    vh = max(1, USER32.GetSystemMetrics(79))
    nx = ((sx - vx) * 65536 + vw // 2) // vw
    ny = ((sy - vy) * 65536 + vh // 2) // vh
    move = _Input(0, _InputUnion(mi=_MouseInput(nx, ny, 0, 0xC001, 0, 0)))
    down = _Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0002, 0, 0)))
    up = _Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0004, 0, 0)))

    USER32.SetCursorPos(sx, sy)
    if USER32.SendInput(1, ct.byref(move), ct.sizeof(_Input)) != 1:
        return False
    time.sleep(0.032)
    if USER32.SendInput(1, ct.byref(down), ct.sizeof(_Input)) != 1:
        return False
    time.sleep(0.035)
    if USER32.SendInput(1, ct.byref(up), ct.sizeof(_Input)) != 1:
        return False
    if rest_sx is not None and rest_sy is not None:
        time.sleep(0.018)
        rnx = ((rest_sx - vx) * 65536 + vw // 2) // vw
        rny = ((rest_sy - vy) * 65536 + vh // 2) // vh
        park = _Input(0, _InputUnion(mi=_MouseInput(rnx, rny, 0, 0xC001, 0, 0)))
        USER32.SendInput(1, ct.byref(park), ct.sizeof(_Input))
    return True


def _history_entry_state(frame, ocr):
    """Identify only supported entry points, including the two probability tabs."""
    def crop(left, top, right, bottom):
        return history_crop(frame, left / 2560, top / 1440, right / 2560, bottom / 1440)

    def label(left, top, right, bottom):
        area = crop(left, top, right, bottom)
        area = cv2.resize(area, (right - left, bottom - top), interpolation=cv2.INTER_CUBIC)
        return re.sub(r"\s+", "", "".join(line["text"] for line in ocr.recognize_lines(area)))

    # Both tabs contain "历史记录". Only the dark tab is selected.
    left = float(crop(845, 379, 865, 399).mean())
    right = float(crop(1340, 379, 1360, 399).mean())
    if abs(left - right) > 85:
        tabs = label(1410, 350, 1640, 430)
        if "历史记录" in tabs:
            if right < left:
                return "history" if selected_history_pool(frame) is not None else None
            return "details"
    if crop(256, 1340, 276, 1360).mean() > 180 and crop(384, 1340, 404, 1360).mean() > 180:
        if "观测详情" in label(237, 1310, 420, 1388):
            return "banner"
    keys = label(1830, 92, 2140, 148).upper()
    if "F3" in keys and ("F2" in keys or "F4" in keys):
        return "world"
    return None


def _open_history(frame_now, ocr, stop_flag, report, press_observe, click_at):
    order = ("world", "banner", "details", "history")
    actions = {
        "world": ("打开观测", None),
        "banner": ("打开观测详情", (326 / 2560, 1350 / 1440)),
        "details": ("切换到历史记录", (1525 / 2560, 389 / 1440)),
    }
    report("progress", "正在识别游戏界面，准备进入观测历史")
    deadline = time.monotonic() + 25
    previous = last_action = None
    retry_after = 0
    attempts = 0
    while not stop_flag.is_set() and time.monotonic() < deadline:
        frame = frame_now()
        state = _history_entry_state(frame, ocr)
        if stop_flag.is_set():
            return None
        if state is None or state != previous:
            previous = state
        elif state == "history":
            return frame
        elif last_action is None or order.index(state) >= order.index(last_action):
            if state != last_action:
                attempts = 0
            # Never toggle F3 again while the game is loading.
            if not attempts or (state != "world" and attempts < 2 and time.monotonic() >= retry_after):
                message, point = actions[state]
                report("progress", message + ("（重试）" if attempts else ""))
                if point is None:
                    press_observe()
                else:
                    ok, reason = click_at(*point)
                    if not ok:
                        raise RuntimeError(reason)
                last_action = state
                attempts += 1
                previous = None
                retry_after = time.monotonic() + 2.5
                deadline = time.monotonic() + 25
                stop_flag.wait(0.45)
        stop_flag.wait(0.16)
    if not stop_flag.is_set():
        step = actions[last_action][0] if last_action else "识别大世界或观测界面"
        raise RuntimeError(f"{step}超时，请检查游戏画面和 F3 快捷键后重试。")


def quick_tier(cell):
    hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
    h, sat, val = cv2.split(hsv)
    edge = cv2.morphologyEx(val, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    hues = h[(edge > 25) & (sat >= 50) & (val >= 80)]
    if hues.size >= max(16, cell.shape[0] * cell.shape[1] * .003):
        for tier, lo, hi in ((3, 90, 115), (4, 120, 165), (5, 12, 36)):
            if np.mean((hues >= lo) & (hues <= hi)) >= .90:
                return tier
    return None


def quick_text(ocr, cells):
    rapid = getattr(ocr, "_rapid", None)
    rec = getattr(rapid, "text_recognizer", None) or getattr(rapid, "text_rec", None)
    if rec:
        raw = rec(cells)
        return raw[0] if isinstance(raw, tuple) else raw
    return [("".join(line["text"] for line in ocr.recognize_lines(cell)), 1) for cell in cells]


def counter_mask(frame):
    # The counter is decorative: large numerator, diagonal rule, tiny denominator.
    area = history_crop(frame, .505, .696, .588, .732)
    gray = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY)
    return cv2.resize((gray < 105).astype(np.uint8), (212, 52), interpolation=cv2.INTER_NEAREST)


def counter_changed(current, previous):
    return cv2.countNonZero(cv2.bitwise_xor(current, previous)) > 45


def verify_counter(frame, page, seen):
    mask = counter_mask(frame)
    if cv2.countNonZero(mask) < 80:
        raise RuntimeError(f"第 {page} 页页码尚未显示")
    if arrow_enabled(frame, .264) != (page > 1):
        raise RuntimeError(f"第 {page} 页上一页按钮状态异常")
    if any(not counter_changed(mask, old) for old in seen):
        raise RuntimeError(f"第 {page} 页重复，已停止统计")
    seen.append(mask)


# Normalized digit contour from a verified (3星) suffix at 1440p.
_THREE = np.unpackbits(np.frombuffer(bytes.fromhex("7ffcfff9fff007c01f007c01f007c01fe01ff03fe001e003c003c007900f703df0f9fff1ffc1fe00"), dtype=np.uint8))[:315].reshape(21, 15)


def gray_three(cell):
    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    inner = gray[h//6:5*h//6, w//10:9*w//10]
    ink = (inner < min(180, int(np.median(inner))-45)).astype(np.uint8)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(ink)
    strokes = sorted((int(x),int(y),int(bw),int(bh)) for x,y,bw,bh,area in boxes[1:]
                     if bh >= h*.22 and area >= h*h*.005)
    if len(strokes) < 4:
        return False
    # Rightmost glyphs are the closing bracket, 星 and the rarity digit.
    x,y,bw,bh = strokes[-3]
    if not (.55 < bw/bh < .9 and .24 < bh/h < .39):
        return False
    digit = cv2.resize(ink[y:y+bh,x:x+bw], (15,21), interpolation=cv2.INTER_NEAREST)
    return cv2.countNonZero(cv2.bitwise_xor(digit, _THREE)) <= 55


def quick_page(frame, seen, page, more):
    occupied = [i for i in range(5) if row_has_content(frame, .415 + i * .049)]
    if occupied != list(range(len(occupied))) or (more and len(occupied) != 5):
        raise RuntimeError(f"第 {page} 页记录不完整")
    if not occupied:
        if page != 1:
            raise RuntimeError("翻页后列表为空")
        return []
    verify_counter(frame, page, seen)
    result = []
    for i in occupied:
        y = .415 + i * .049
        label = history_crop(frame, .320, y, .545, y + .047)
        tier = quick_tier(label)
        if tier is None and gray_three(label):
            tier = 3
        # Copy just the two small cells so the capture buffer can be released.
        cells = None if tier in (3, 4) else (
            label.copy(), history_crop(frame, .672, y, .846, y + .047).copy())
        result.append((tier, cells))
    return result


def resolve_quick_row(ocr, lookup, uid, code, pool, tier, cells):
    if cells is None:
        return tier, None
    for retry in (False, True):
        images = [enhance_for_ocr(c, scale=2) for c in cells] if retry else list(cells)
        pairs = quick_text(ocr, images)
        if len(pairs) != 2:
            continue
        (label, score), (stamp, confidence) = pairs
        suffix = re.search(r"([345])\s*星", label)
        known = match_item_in_text(label, lookup)
        if suffix and known and int(suffix.group(1)) != known["stars"]:
            continue
        if tier is None and suffix and score >= .70 and suffix.group(1) in ("3", "4"):
            return int(suffix.group(1)), None
        if tier is None and known and known["stars"] in (3, 4) and score >= .85 and known["cleanName"] in label:
            return known["stars"], None
        if score < .78 or confidence < .90 or not TIME_RE.fullmatch(stamp.strip()):
            continue
        lines = [{"text": f"{label} {stamp}", "x": 0, "y": 0, "w": 1, "h": 1}]
        rows = extract_page_records(lines, lookup, uid=uid, gacha_type=code, pool_name=pool)
        if len(rows) != 1 or (tier and rows[0]["stars"] != tier):
            continue
        row = rows[0]
        if row["stars"] != 5:
            return row["stars"], None
        return 5, {"name": row["itemName"], "time": row["displayTimeUtc8"]}
    # One last detection pass on the two cells, avoiding any full-page OCR.
    label, stamp = ("".join(str(line["text"]) for line in ocr.recognize_lines(
        enhance_for_ocr(cell, scale=2))) for cell in cells)
    known = match_item_in_text(label, lookup)
    suffix = re.search(r"([345])\s*星", label)
    if known and (not tier or tier == known["stars"]) and (not suffix or int(suffix.group(1)) == known["stars"]):
        if known["stars"] in (3, 4):
            return known["stars"], None
        match = TIME_RE.fullmatch(stamp.strip())
        if match and known["stars"] == 5 and known["cleanName"] in label.replace("源干代", "源千代"):
            return 5, {"name": known["itemName"], "time": parse_timestamp_match(match)[1]}
    raise RuntimeError("星级、名称或时间无法确认")


def quick_summary(rows):
    golds = []
    purple = 0
    for position, (tier, detail) in enumerate(rows, 1):
        if tier == 4:
            purple += 1
        elif tier == 5:
            if not detail or (golds and detail["time"] > golds[-1]["time"]):
                raise RuntimeError("出金时间顺序异常")
            if golds:
                golds[-1]["draws"] = position - golds[-1]["position"]
            golds.append(dict(detail, position=position, draws=None))
        elif tier != 3:
            raise RuntimeError("星级不确定")
    return {"total": len(rows), "purple": purple, "golds": golds,
            "pity": golds[0]["position"] - 1 if golds else None}



NOVICE_POOL_CODE = 8


def _should_skip_novice_pool(code: int, cutoffs: dict[int, int], quick: bool) -> bool:
    """Novice pool (新手观测) is one-time only; skip it during incremental scans."""
    return code == NOVICE_POOL_CODE and bool(cutoffs) and not quick


def scan_all_history_pools(
    hwnd,
    cap,
    ocr,
    lookup,
    uid,
    stop_flag,
    page_limit,
    *,
    quick=False,
    pool_cutoffs: dict[int, int] | None = None,
    diag_dir: Path | None = None,
):
    total = 0
    page = 0
    pool_name = ""
    occurrence: dict[tuple, int] = {}
    cutoffs = pool_cutoffs or {}

    def report(kind, message, records=None):
        event = {"type": kind, "page": page, "collected": total, "message": message}
        if records is not None:
            event["records"] = records
        emit(event)

    def frame_now():
        frame = cap.wait_frame(timeout=0.12, after=time.monotonic(), stop=stop_flag)
        if frame is None and not stop_flag.is_set():
            # Static UI modals may not trigger a fresh WGC dirty rect; reuse the latest buffered frame.
            frame = cap.wait_frame(timeout=1.2, after=None, stop=stop_flag)
        if frame is None:
            raise RuntimeError("无法取得游戏画面，请保持游戏窗口可见。")
        return frame

    def click_at(x, y):
        if not ensure_foreground(hwnd, timeout=2.0):
            return False, "未能将游戏窗口切到前台，请手动点击游戏窗口或取消工具置顶"
        rect = cap.input_rect(visible_client(hwnd))
        if not rect:
            return False, "未检测到可见的游戏窗口尺寸"
        px, py = round(x * rect[2]), round(y * rect[3])
        sx, sy = rect[0] + px, rect[1] + py
        rest_x = rect[0] + round(0.50 * rect[2])
        rest_y = rect[1] + round(0.24 * rect[3])
        if stop_flag.is_set() or USER32.GetForegroundWindow() != hwnd:
            return False, "采集已暂停或游戏窗口失去焦点"
        if not send_absolute_click(sx, sy, rest_sx=rest_x, rest_sy=rest_y):
            return False, "Windows 拦截了自动点击，请确认工具以管理员身份运行"
        return True, ""

    last_turn_at = 0.0

    def navigate(x, y, expected, instruction, *, page_turn=False, allow_end_of_pool=False, cur_page=1):
        nonlocal last_turn_at
        if page_turn:
            # Gentle server-friendly pacing so ~40+ rapid page turns never trigger history API throttling.
            min_gap = 0.55 if (cur_page > 1 and cur_page % 25 == 0) else 0.16
            wait_gap = (last_turn_at + min_gap) - time.monotonic()
            if wait_gap > 0 and not stop_flag.is_set():
                stop_flag.wait(min(wait_gap, 0.6))
        ok, reason = click_at(x, y)
        start = time.monotonic()
        if page_turn:
            last_turn_at = start
        attempts = 1 if ok else 0
        retry_schedule = (1.8, 3.8, 6.4, 9.6, 13.4) if page_turn else (1.6, 3.6, 6.2, 9.5)
        timeout_sec = 20.0 if page_turn else 22.0
        warned = False
        while time.monotonic() - start < timeout_sec and not stop_flag.is_set():
            time.sleep(0.015)
            frame = frame_now()
            if expected(frame):
                time.sleep(0.12 if page_turn else 0.06)
                settled = frame_now()
                if expected(settled) and (not page_turn or _page_settled(settled, page_signature(frame))):
                    return settled
                # One extra short settle wait in case the table was mid-fade.
                time.sleep(0.14)
                settled2 = frame_now()
                if expected(settled2) and (not page_turn or _page_settled(settled2, page_signature(settled))):
                    return settled2
            now = time.monotonic()
            elapsed = now - start
            # Never permanently lock out retries on transient flicker; safely retry clicks on schedule.
            if attempts - 1 < len(retry_schedule) and elapsed >= retry_schedule[max(0, attempts - 1)]:
                if allow_end_of_pool and attempts >= 3 and elapsed >= 7.5 and not next_arrow_enabled(frame, cur_page):
                    return None
                retry_ok, retry_reason = click_at(x, y)
                ok = retry_ok
                attempts += 1
                if page_turn:
                    last_turn_at = time.monotonic()
                if not retry_ok and retry_reason:
                    reason = retry_reason
            if not warned and elapsed > 5.0:
                hint = reason or instruction
                report("progress", f"{pool_name}第 {cur_page} 页：{hint}（如服务器加载较慢请稍候）")
                warned = True
        if allow_end_of_pool and not stop_flag.is_set():
            try:
                tail = frame_now()
                if not next_arrow_enabled(tail, cur_page):
                    return None
            except Exception:
                pass
        raise RuntimeError("采集已停止。" if stop_flag.is_set() else f"{pool_name}第 {cur_page} 页：等待页面切换超时。")

    def press_observe():
        from resource_updater import send_key
        if stop_flag.is_set() or USER32.GetForegroundWindow() != hwnd:
            raise RuntimeError("游戏窗口失去焦点，已取消打开观测")
        send_key("F3")

    try:
        if not ensure_foreground(hwnd):
            raise RuntimeError("未能切换到游戏窗口，请检查窗口绑定和置顶状态")
        frame = _open_history(frame_now, ocr, stop_flag, report, press_observe, click_at)
        if frame is None or stop_flag.is_set():
            return
        active = selected_history_pool(frame)
        pools = sorted(HISTORY_POOLS, key=lambda pool: pool[0] != active)
        pool_summaries: list[str] = []
        pool_errors: list[str] = []

        for code, pool_name, tab_y in pools:
            if stop_flag.is_set():
                return
            if _should_skip_novice_pool(code, cutoffs, quick):
                pool_summaries.append(f"{pool_name} 已跳过（一次性新手池）")
                report("progress", f"增量模式已自动跳过一次性卡池：{pool_name}")
                continue
            try:
                page = 1
                cutoff = cutoffs.get(code)
                mode_label = "快速统计" if quick else "增量同步" if cutoff else "全量扫描"
                report("progress", f"正在定位{pool_name}（{mode_label}）")
                if selected_history_pool(frame) != code:
                    frame = navigate(
                        0.19,
                        tab_y,
                        lambda f: selected_history_pool(f) == code,
                        f"请点击左侧「{pool_name}」",
                    )

                def move_page(frame_cur, arrow_x, instruction, *, allow_end=False, cur_page=1):
                    old = page_signature(frame_cur)
                    prior = counter_mask(frame_cur) if quick else None
                    return navigate(
                        arrow_x,
                        0.718,
                        lambda f: selected_history_pool(f) == code and (
                            (counter_changed(counter_mask(f), prior) or history_page_changed(f, old))
                            if quick else history_page_changed(f, old)
                        ),
                        instruction,
                        page_turn=True,
                        allow_end_of_pool=allow_end,
                        cur_page=cur_page,
                    )

                def confirm_next(image, cur_page=1):
                    # A faded arrow during a slow page animation is not end-of-history.
                    start = time.monotonic()
                    reference = page_signature(image)
                    stable = 0
                    while not stop_flag.is_set() and time.monotonic() - start < 4:
                        if selected_history_pool(image) == code:
                            if next_arrow_enabled(image, cur_page):
                                return image, True
                            if history_page_changed(image, reference):
                                reference = page_signature(image)
                                stable = 0
                            else:
                                stable += 1
                                if stable >= 4 and time.monotonic() - start >= .65:
                                    return image, False
                        else:
                            stable = 0
                        time.sleep(.12)
                        image = frame_now()
                    raise RuntimeError("末页未稳定，无法确认是否还有下一页")

                def seek_edge(image, arrow, hint):
                    moves = 0
                    while not stop_flag.is_set():
                        if not arrow_enabled(image, arrow):
                            time.sleep(.22)
                            image = frame_now()
                            if selected_history_pool(image) != code:
                                raise RuntimeError("定位页码时卡池发生变化")
                            if not arrow_enabled(image, arrow):
                                return image, moves
                        if moves >= page_limit - 1:
                            raise RuntimeError(f"仍可翻页，已达到 {page_limit} 页上限")
                        image = move_page(image, arrow, hint)
                        moves += 1
                        report("progress", f"{pool_name}定位中，已翻 {moves} 页")
                    raise RuntimeError("采集已暂停")

                frame, _ = seek_edge(frame, .264, "请点左下角上一页，先回到第 1 页")
                if quick:
                    pending = []
                    seen = []
                    while not stop_flag.is_set():
                        if selected_history_pool(frame) != code:
                            raise RuntimeError("卡池切换异常")
                        frame, more = confirm_next(frame, page)
                        for retry in range(3):
                            try:
                                chunk = quick_page(frame, seen, page, more)
                                break
                            except RuntimeError:
                                if retry == 2:
                                    raise
                                time.sleep(.08)
                                frame = frame_now()
                                if selected_history_pool(frame) != code:
                                    raise RuntimeError("卡池切换异常")
                                more = next_arrow_enabled(frame, page)
                        if not chunk:
                            if read_history_rows(frame, ocr, lookup, uid, code, pool_name, variant_index=1):
                                raise RuntimeError("空池复核失败")
                        pending.extend(chunk)
                        report("progress", f"{pool_name}快速统计 · {len(pending)} 抽")
                        if not more:
                            break
                        if page >= page_limit:
                            raise RuntimeError("超出页数上限")
                        next_quick = move_page(frame, .831, "请翻到下一页", allow_end=True, cur_page=page)
                        if next_quick is None:
                            break
                        frame = next_quick
                        page += 1
                    resolved: list[tuple[int, dict | None] | None] = [None] * len(pending)
                    # Batch-resolve all non-3★/uncertain cells in chunks of 16 via single ONNX rec forward passes!
                    need_idx: list[int] = []
                    for idx, (tier, cells) in enumerate(pending):
                        if cells is None:
                            resolved[idx] = (tier, None)
                        else:
                            need_idx.append(idx)
                    for start_i in range(0, len(need_idx), 16):
                        if stop_flag.is_set():
                            return
                        chunk_idx = need_idx[start_i:start_i + 16]
                        flat_imgs = [img for i in chunk_idx for img in pending[i][1]]
                        pairs = quick_text(ocr, flat_imgs)
                        if len(pairs) == len(flat_imgs):
                            for offset, i in enumerate(chunk_idx):
                                tier, _cells = pending[i]
                                (label, score), (stamp, confidence) = pairs[offset * 2], pairs[offset * 2 + 1]
                                suffix = re.search(r"([345])\s*星", label)
                                known = match_item_in_text(label, lookup)
                                if suffix and known and int(suffix.group(1)) != known["stars"]:
                                    continue
                                if tier is None and suffix and score >= 0.70 and suffix.group(1) in ("3", "4"):
                                    resolved[i] = (int(suffix.group(1)), None)
                                    continue
                                if tier is None and known and known["stars"] in (3, 4) and score >= 0.85 and known["cleanName"] in label:
                                    resolved[i] = (known["stars"], None)
                                    continue
                                ts_m = TIME_RE.search(stamp.strip())
                                if score >= 0.78 and confidence >= 0.86 and ts_m:
                                    rows = extract_page_records(
                                        [{"text": f"{label} {ts_m.group(0)}", "x": 0, "y": 0, "w": 1, "h": 1}],
                                        lookup, uid=uid, gacha_type=code, pool_name=pool_name,
                                    )
                                    if len(rows) == 1 and (not tier or rows[0]["stars"] == tier):
                                        r0 = rows[0]
                                        resolved[i] = (5, {"name": r0["itemName"], "time": r0["displayTimeUtc8"]}) if r0["stars"] == 5 else (r0["stars"], None)
                    # Fallback per-row recovery only for any individual cells that missed the batch
                    for pos, item in enumerate(resolved, 1):
                        if stop_flag.is_set():
                            return
                        if item is None:
                            tier, cells = pending[pos - 1]
                            try:
                                resolved[pos - 1] = resolve_quick_row(ocr, lookup, uid, code, pool_name, tier, cells)
                            except Exception as exc:
                                raise RuntimeError(f"第 {(pos-1)//5+1} 页第 {(pos-1)%5+1} 行：{exc}") from exc
                    if stop_flag.is_set():
                        return
                    summary = quick_summary(resolved)
                    total += len(resolved)
                    pool_summaries.append(f"{pool_name}({len(resolved)}抽)")
                    emit({"type": "progress", "page": page, "collected": total,
                          "message": f"{pool_name}统计完成", "quick": dict(summary, uid=uid, code=code, pool=pool_name)})
                    continue
                pages_collected: list[list[dict]] = []
                previous_counter = None
                previous_ids = None

                def _read_page_snapshot(snap_frame, snap_page: int, snap_has_next: bool):
                    """Run fast batched OCR on an immutable page snapshot (safe inside background thread)."""
                    if selected_history_pool(snap_frame) != code:
                        raise RuntimeError("卡池尚未稳定")
                    recs = read_history_rows(
                        snap_frame, ocr, lookup, uid, code, pool_name,
                        diag_dir=diag_dir, page=snap_page, variant_index=0,
                    )
                    if snap_has_next and len(recs) != 5:
                        # Retry once on variant 1 in case row count was short
                        recs = read_history_rows(
                            snap_frame, ocr, lookup, uid, code, pool_name,
                            diag_dir=diag_dir, page=snap_page, variant_index=1,
                        )
                    if snap_has_next and len(recs) != 5:
                        raise RuntimeError(f"非末页只识别到 {len(recs)}/5 条")
                    if not recs and snap_page > 1:
                        raise RuntimeError("翻页后出现空白列表")
                    for row in recs:
                        if COUNT_ONLY_THREES and row["stars"] == 3:
                            anonymous_three(row)
                    return recs, page_signature(snap_frame)[1]

                def _commit_page_result(recs: list[dict], counter_img, snap_page: int) -> bool:
                    nonlocal previous_ids, previous_counter
                    if not recs:
                        return False
                    times = [r["pulledAtUnix"] for r in recs]
                    if pages_collected:
                        times.insert(0, pages_collected[-1][-1]["pulledAtUnix"])
                    if any(a < b for a, b in zip(times, times[1:])):
                        raise RuntimeError("抽卡时间顺序异常")
                    ids = tuple(r["recordId"] for r in recs)
                    if ids == previous_ids and previous_counter is not None and cv2.absdiff(counter_img, previous_counter).mean() < 2.1:
                        raise RuntimeError("无法确认页码变化")
                    previous_ids, previous_counter = ids, counter_img
                    pages_collected.append(recs)
                    staged_count = sum(len(p) for p in pages_collected)
                    report("progress", f"{pool_name}已读取第 {snap_page} 页（本池待合并 {staged_count} 条）")
                    if cutoff is not None:
                        newest_ts = max(r["pulledAtUnix"] for r in recs)
                        if newest_ts < cutoff - 60:
                            report("progress", f"{pool_name}第 {snap_page} 页已衔接本地最新记录")
                            return False
                    return True

                # Pipeline page capture & Next-Page animation with background ONNX OCR!
                with ThreadPoolExecutor(max_workers=1) as ocr_pool:
                    while not stop_flag.is_set():
                        frame, has_next = confirm_next(frame, page)

                        snap = frame.copy()
                        cur_page = page
                        fut = ocr_pool.submit(_read_page_snapshot, snap, cur_page, has_next)

                        # Overlap page-turn animation with background OCR of current page!
                        next_frame = None
                        reached_end = False
                        if has_next and cur_page < page_limit and not stop_flag.is_set():
                            next_frame = move_page(frame, 0.831, "请点右下角下一页继续", allow_end=True, cur_page=cur_page)
                            if next_frame is None:
                                reached_end = True

                        try:
                            records, counter = fut.result(timeout=25.0)
                        except Exception as fast_err:
                            # Synchronous multi-variant recovery on captured snapshot before failing!
                            recovered = None
                            last_err: Exception = fast_err
                            for v_idx in (1, 2, 3):
                                try:
                                    recs = read_history_rows(
                                        snap, ocr, lookup, uid, code, pool_name,
                                        diag_dir=diag_dir, page=cur_page, variant_index=v_idx,
                                    )
                                    if has_next and not reached_end and len(recs) != 5:
                                        raise RuntimeError(f"非末页只识别到 {len(recs)}/5 条")
                                    for row in recs:
                                        if COUNT_ONLY_THREES and row["stars"] == 3:
                                            anonymous_three(row)
                                    recovered = (recs, page_signature(snap)[1])
                                    break
                                except Exception as exc2:
                                    last_err = exc2
                            if recovered is None:
                                raise RuntimeError(f"{pool_name}第 {cur_page} 页复核失败：{last_err}") from last_err
                            records, counter = recovered

                        keep_going = _commit_page_result(records, counter, cur_page)
                        if not keep_going or not has_next or reached_end:
                            break
                        if cur_page >= page_limit:
                            raise RuntimeError(f"达到 {page_limit} 页上限，仍有下一页")
                        if next_frame is None:
                            next_frame = move_page(frame, 0.831, "请点右下角下一页继续", allow_end=True, cur_page=cur_page)
                            if next_frame is None:
                                break
                        frame = next_frame
                        page += 1

                if stop_flag.is_set():
                    return

                if pages_collected:
                    staged: list[dict] = []
                    for page_recs in reversed(pages_collected):
                        staged.extend(reversed(page_recs))
                    assign_occurrences(staged, occurrence)
                    total += len(staged)
                    pool_summaries.append(f"{pool_name}({len(pages_collected)}页)")
                    report("records", f"{pool_name}完成（{len(pages_collected)} 页 / {len(staged)} 条）", staged)
                else:
                    pool_summaries.append(f"{pool_name}(0条)")
            except Exception as pool_exc:
                if stop_flag.is_set():
                    return
                # Never throw away already-verified pages collected earlier in this pool!
                if not quick and locals().get("pages_collected"):
                    try:
                        partial: list[dict] = []
                        for page_recs in reversed(pages_collected):
                            partial.extend(reversed(page_recs))
                        if partial:
                            assign_occurrences(partial, occurrence)
                            total += len(partial)
                            report("records", f"{pool_name}已先保存前 {len(pages_collected)} 页（{len(partial)} 条）", partial)
                    except Exception:
                        pass
                err_msg = str(pool_exc)
                if quick and diag_dir:
                    try:
                        diag_dir.mkdir(parents=True, exist_ok=True)
                        with (diag_dir / "quick_scan.log").open("a", encoding="utf-8") as log:
                            log.write(f"{datetime.now().isoformat()} {pool_name} page={page} {err_msg}\n")
                    except OSError:
                        pass
                pool_errors.append(f"{pool_name}: {err_msg}")
                pool_summaries.append(f"{pool_name}(跳过)")
                report("progress", f"{pool_name}采集跳过：{err_msg}")
                # Try to refresh frame before continuing to next pool
                try:
                    frame = frame_now()
                except Exception:
                    raise pool_exc

        summary_text = " · ".join(pool_summaries)
        if pool_errors:
            report("error", f"已遍历 {len(pools)} 个卡池（{summary_text}），部分异常：{pool_errors[0]}")
        else:
            report("done", f"5 个卡池已全部同步（{summary_text}），共核对 {total} 条")
    except Exception as exc:
        report("error", f"采集暂停：{exc}")



def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hwnd", type=int, required=True)
    parser.add_argument("--uid", required=True)
    parser.add_argument("--gacha-type", type=int, default=1)
    parser.add_argument("--pool-name", default="弦定观测")
    parser.add_argument("--mappings", required=True)
    parser.add_argument("--pool-cutoffs", default="{}")
    parser.add_argument("--diag-dir", default="")
    parser.add_argument("--max-pages", type=int, default=2000)
    args = parser.parse_args()

    cutoffs: dict[int, int] = {}
    try:
        raw_cutoffs = json.loads(args.pool_cutoffs or "{}")
        if isinstance(raw_cutoffs, dict):
            cutoffs = {int(k): int(v) for k, v in raw_cutoffs.items() if str(k).lstrip("-").isdigit()}
    except Exception:
        cutoffs = {}
    diag_dir = Path(args.diag_dir) if args.diag_dir else None

    if not args.hwnd or not USER32.IsWindow(args.hwnd):
        emit({"type": "error", "message": "未绑定有效游戏窗口，请先在顶部栏选择游戏窗口。"})
        sys.exit(1)

    if USER32.IsIconic(args.hwnd):
        emit({"type": "error", "message": "游戏窗口当前已最小化，请还原窗口后再采集。"})
        sys.exit(1)

    emit({"type": "progress", "page": 0, "collected": 0, "message": "正在加载本地识别引擎并切换游戏窗口..."})
    ocr = GachaOcrWorker()
    if ocr.backend == "none":
        emit({"type": "error", "message": "未能初始化系统识别引擎。"})
        sys.exit(2)

    lookup = load_name_lookup(Path(args.mappings))
    stop_flag = threading.Event()

    def listen_stdin():
        for line in sys.stdin:
            if '"stop"' in line:
                stop_flag.set()
                break

    threading.Thread(target=listen_stdin, daemon=True).start()

    cap = None
    try:
        cap = ContinuousWindowCapture(args.hwnd, content_only=True)
        if args.gacha_type == 0:
            scan_all_history_pools(
                args.hwnd,
                cap,
                ocr,
                lookup,
                args.uid,
                stop_flag,
                args.max_pages,
                quick=args.pool_name == "快速统计",
                pool_cutoffs=cutoffs,
                diag_dir=diag_dir,
            )
            return
        emit({
            "type": "progress",
            "page": 0,
            "collected": 0,
            "message": "已开始采集，请保持游戏停留在抽卡历史记录页...",
        })

        prev_hash = ""
        same_page_streak = 0
        total_collected = 0
        minute_offsets: dict[tuple, int] = {}

        for page in range(1, args.max_pages + 1):
            if stop_flag.is_set():
                break

            frame = cap.wait_frame(timeout=2.5)
            if frame is None:
                emit({
                    "type": "error",
                    "page": page,
                    "collected": total_collected,
                    "message": "未获取到游戏画面，请确认游戏窗口未最小化。",
                })
                return

            h, w = frame.shape[:2]
            roi_y1, roi_y2 = int(h * 0.14), int(h * 0.86)
            roi_x1, roi_x2 = int(w * 0.10), int(w * 0.90)
            roi = frame[roi_y1:roi_y2, roi_x1:roi_x2]

            # Keep the history table and page controls; ignore the live scene behind the modal.
            table = frame[int(h * 0.38) : int(h * 0.75), int(w * 0.27) : int(w * 0.85)]
            page_hash = hashlib.md5(cv2.resize(table, (96, 54)).tobytes()).hexdigest()
            repeated_page = page_hash == prev_hash
            if repeated_page:
                same_page_streak += 1
                if same_page_streak >= 2:
                    emit({
                        "type": "done",
                        "page": page,
                        "collected": total_collected,
                        "message": f"页面未再翻动，共采集 {total_collected} 条记录。",
                    })
                    return
            else:
                same_page_streak = 0
                prev_hash = page_hash

            lines = ocr.recognize_lines(roi)
            page_records = extract_page_records(
                lines,
                lookup,
                uid=args.uid,
                gacha_type=args.gacha_type,
                pool_name=args.pool_name,
            )
            if not page_records and not repeated_page:
                emit({
                    "type": "error",
                    "page": page,
                    "collected": total_collected,
                    "message": "这一页未识别到有效记录，请确认游戏显示的是有记录的抽卡历史页。",
                })
                return

            fresh = [] if repeated_page else page_records
            assign_occurrences(fresh, minute_offsets)

            if fresh:
                total_collected += len(fresh)
                emit({
                    "type": "records",
                    "page": page,
                    "collected": total_collected,
                    "records": fresh,
                    "message": f"第 {page} 页采集 {len(fresh)} 条，累计 {total_collected} 条",
                })
            else:
                emit({
                    "type": "progress",
                    "page": page,
                    "collected": total_collected,
                    "message": f"第 {page} 页未识别到新记录，继续翻页检查...",
                })

            if page == args.max_pages:
                break

            # The right arrow is aligned with the right edge of the history table.
            rect = cap.input_rect(visible_client(args.hwnd))
            if rect and ensure_foreground(args.hwnd, timeout=1.5):
                sx = rect[0] + round(rect[2] * 0.832)
                sy = rect[1] + round(rect[3] * 0.719)
                send_absolute_click(sx, sy)
            else:
                next_x = int(w * 0.832)
                next_y = int(h * 0.719)
                post_background_click(args.hwnd, next_x, next_y)
            time.sleep(0.75)

        emit({
            "type": "done",
            "page": args.max_pages,
            "collected": total_collected,
            "message": f"采集结束，共采集 {total_collected} 条记录。",
        })
    except Exception as exc:
        emit({"type": "error", "message": f"采集失败：{exc}"})
    finally:
        if cap is not None:
            cap.close()
        ocr.close()


if __name__ == "__main__":
    main()
