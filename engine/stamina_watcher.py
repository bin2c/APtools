#!/usr/bin/env python3
"""
APtools Automatic Stamina OCR Watcher (Zero-Driver, WGC Background Capture).

Automatically binds to AzurPromilia.exe once detected, captures game frames in
the background via Windows Graphics Capture (WGC), and extracts current stamina
(`xxx/300`) using Windows native WinRT OCR (zero extra dependencies) or
RapidOCR if installed.

Protocol (JSON Lines over stdout):
  {"type":"status","state":"waiting"|"watching"|"calibrated"|"error","message":"...","captureMode":"...","lastValue":186,"maxValue":300,"calibratedAt":...}
  {"type":"calibrated","current":186,"max":300,"roi":"top_right","rawText":"186/300","captureMode":"窗口捕获","calibratedAt":...}

Stdin commands (JSON Lines):
  {"cmd":"bind","hwnd":12345}
  {"cmd":"scan_now"}
  {"cmd":"stop"}
"""
from __future__ import annotations

import argparse
import ctypes as ct
import ctypes.wintypes as wt
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np

if sys.platform == "win32":
    try:
        ct.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ct.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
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
USER32.ClientToScreen.argtypes = (wt.HWND, ct.POINTER(wt.POINT))
USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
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
GAME_EXES = ("azurpromilia.exe", "azurpromilia_win64.exe")
STAMINA_MAX = 300

# Normalized (x1, y1, x2, y2) HUD strips where xxx/300 appears (Map, Commission, Dungeon, HUD)
STAMINA_ROIS: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    ("top_right", (0.56, 0.00, 0.995, 0.16)),
    ("upper_right", (0.45, 0.08, 0.995, 0.25)),
    ("top_left", (0.01, 0.00, 0.56, 0.14)),
)

# Persistent PowerShell script that keeps Windows.Media.Ocr.OcrEngine warm in memory
WINRT_OCR_WORKER_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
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
    [Console]::Out.WriteLine('{"ready":false,"error":"no_ocr_language"}')
    [Console]::Out.Flush()
    exit 1
}

[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($null -ne ($line = [Console]::In.ReadLine())) {
    $path = $line.Trim()
    if ($path -eq '__EXIT__') { break }
    if (-not (Test-Path -LiteralPath $path)) {
        [Console]::Out.WriteLine('{"text":""}')
        [Console]::Out.Flush()
        continue
    }
    $stream = $null
    $bitmap = $null
    try {
        $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $payload = @{ text = [string]$res.Text } | ConvertTo-Json -Compress
        [Console]::Out.WriteLine($payload)
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine('{"text":""}')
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


def process_name(hwnd: int) -> str:
    pid = wt.DWORD()
    USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    handle = KERNEL32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        buf = ct.create_unicode_buffer(260)
        size = wt.DWORD(len(buf))
        if KERNEL32.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        KERNEL32.CloseHandle(handle)


def visible_client(hwnd: int | None) -> tuple[int, int, int, int] | None:
    if not hwnd or not USER32.IsWindow(hwnd) or not USER32.IsWindowVisible(hwnd) or USER32.IsIconic(hwnd):
        return None
    rect = wt.RECT()
    origin = wt.POINT()
    if not USER32.GetClientRect(hwnd, ct.byref(rect)) or not USER32.ClientToScreen(hwnd, ct.byref(origin)):
        return None
    if rect.right < 320 or rect.bottom < 180:
        return None
    return origin.x, origin.y, rect.right, rect.bottom


def find_game_window() -> int | None:
    matches: list[tuple[int, int]] = []

    def visit(hwnd, _):
        if process_name(hwnd) in GAME_EXES:
            rect = visible_client(hwnd)
            if rect:
                matches.append((rect[2] * rect[3], int(hwnd)))
        return True

    USER32.EnumWindows(ENUM_PROC(visit), 0)
    return max(matches)[1] if matches else None


def parse_stamina_from_text(text: str, max_val: int = STAMINA_MAX) -> tuple[int, str] | None:
    """
    Extracts `current / 300` from OCR text with strict validation.
    Handles minor OCR confusions around the slash (e.g. `186 / 300`, `186/3OO`, `295|300`).
    """
    if not text:
        return None
    normalized = text.replace("／", "/").replace("｜", "|").replace("\\", "/")
    # Match token like `186 / 300` allowing O/o for 0 in the `300` denominator and current value
    pattern = re.compile(r"(?<![0-9A-Za-z])([0-9OoIl]{1,3})\s*[/|]\s*(3[0Oo]{2})(?![0-9])")
    for m in pattern.finditer(normalized):
        raw_cur = m.group(1)
        clean_cur = (
            raw_cur.replace("O", "0")
            .replace("o", "0")
            .replace("I", "1")
            .replace("l", "1")
        )
        if not clean_cur.isdigit():
            continue
        val = int(clean_cur)
        # Allow natural 0..300 and reasonable overflow up to 999
        if 0 <= val <= 999:
            return val, f"{val}/{max_val}"
    return None


class StaminaOcrEngine:
    """
    Hybrid zero-dependency OCR engine:
      1) Uses `rapidocr_onnxruntime` if installed.
      2) Falls back to persistent Windows native WinRT OCR (`Windows.Media.Ocr`).
    """

    def __init__(self) -> None:
        self.backend = "none"
        self._rapid = None
        self._ps_proc: subprocess.Popen[str] | None = None
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="azpr_stamina_ocr_"))
        self._seq = 0
        self._init_backend()

    def _init_backend(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            self._rapid = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
            self.backend = "rapidocr"
            return
        except Exception:
            pass

        if sys.platform == "win32":
            try:
                creationflags = 0x08000000  # CREATE_NO_WINDOW
                ps_file = self._tmp_dir / "winrt_ocr_worker.ps1"
                ps_file.write_text(WINRT_OCR_WORKER_PS, encoding="utf-8")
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
                    creationflags=creationflags,
                )
                ready_line = proc.stdout.readline() if proc.stdout else ""
                info = json.loads(ready_line) if ready_line.strip() else {}
                if info.get("ready"):
                    self._ps_proc = proc
                    self.backend = "winrt_ocr"
                    return
                proc.kill()
            except Exception:
                pass

    def recognize_text(self, image_bgr: np.ndarray) -> str:
        if self.backend == "rapidocr" and self._rapid is not None:
            res, _ = self._rapid(image_bgr)
            if not res:
                return ""
            return " ".join(str(item[1]) for item in res if len(item) >= 2)

        if self.backend == "winrt_ocr" and self._ps_proc is not None:
            if self._ps_proc.poll() is not None:
                return ""
            ok, encoded = cv2.imencode(".png", image_bgr)
            if not ok:
                return ""
            self._seq += 1
            png_path = self._tmp_dir / f"roi_{self._seq % 8}.png"
            try:
                png_path.write_bytes(encoded.tobytes())
            except OSError:
                png_path = self._tmp_dir / f"roi_{self._seq}.png"
                png_path.write_bytes(encoded.tobytes())
            assert self._ps_proc.stdin is not None and self._ps_proc.stdout is not None
            self._ps_proc.stdin.write(str(png_path) + "\n")
            self._ps_proc.stdin.flush()
            line = self._ps_proc.stdout.readline()
            if not line:
                return ""
            try:
                return str(json.loads(line).get("text", ""))
            except Exception:
                return ""
        return ""

    def scan_frame(self, frame_bgr: np.ndarray) -> tuple[int, str, str] | None:
        from game_view import content_view
        frame_bgr = content_view(frame_bgr).crop(frame_bgr)
        h, w = frame_bgr.shape[:2]
        if h < 180 or w < 320:
            return None

        for roi_name, (x1f, y1f, x2f, y2f) in STAMINA_ROIS:
            x1, y1 = max(0, int(w * x1f)), max(0, int(h * y1f))
            x2, y2 = min(w, int(w * x2f)), min(h, int(h * y2f))
            if x2 - x1 < 10 or y2 - y1 < 6:
                continue
            crop = frame_bgr[y1:y2, x1:x2]
            scale = min(5.0, max(1.0, 2880 / h))
            up = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            text = self.recognize_text(up)
            hit = parse_stamina_from_text(text)
            if hit is not None:
                return hit[0], roi_name, hit[1]

            # Secondary pass: high-contrast inverted grayscale for bright text on dark pill HUD
            gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
            _, thresh = cv2.threshold(gray, 165, 255, cv2.THRESH_BINARY_INV)
            thresh_bgr = cv2.cvtColor(thresh, cv2.COLOR_GRAY2BGR)
            text2 = self.recognize_text(thresh_bgr)
            hit2 = parse_stamina_from_text(text2)
            if hit2 is not None:
                return hit2[0], roi_name, hit2[1]

        return None

    def close(self) -> None:
        if self._ps_proc is not None:
            try:
                if self._ps_proc.stdin:
                    self._ps_proc.stdin.write("__EXIT__\n")
                    self._ps_proc.stdin.flush()
                self._ps_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._ps_proc.kill()
                except Exception:
                    pass
            self._ps_proc = None
        try:
            for p in self._tmp_dir.glob("*"):
                p.unlink(missing_ok=True)
            self._tmp_dir.rmdir()
        except Exception:
            pass


class WgcFrameGrabber:
    def __init__(self, explicit_hwnd: int | None):
        self.explicit_hwnd = explicit_hwnd
        self.hwnd: int | None = None
        self.control = None
        self.latest: tuple[float, np.ndarray] | None = None
        self.next_search = 0.0
        self.mode = "窗口捕获"

    def set_explicit_hwnd(self, hwnd: int | None) -> None:
        self.explicit_hwnd = hwnd if hwnd and hwnd > 0 else None
        self.next_search = 0.0

    def switch(self, hwnd: int | None) -> None:
        if self.control is not None:
            try:
                self.control.stop()
            except Exception:
                pass
        self.hwnd = hwnd
        self.control = None
        self.latest = None
        if not hwnd:
            return
        try:
            from windows_capture import WindowsCapture

            target = WindowsCapture(window_hwnd=hwnd, cursor_capture=False, draw_border=False)

            @target.event
            def on_frame_arrived(frame, _control):
                seen = time.monotonic()
                last = self.latest
                if self.hwnd == hwnd and (last is None or seen - last[0] >= 0.6) and not ct.windll.user32.IsIconic(wt.HWND(hwnd)):
                    self.latest = seen, cv2.cvtColor(frame.frame_buffer, cv2.COLOR_BGRA2BGR)

            @target.event
            def on_closed():
                if self.hwnd == hwnd:
                    self.latest = None

            self.control = target.start_free_threaded()
        except Exception:
            self.control = None

    def grab(self) -> tuple[np.ndarray | None, str]:
        now = time.monotonic()
        if now >= self.next_search:
            target = (
                self.explicit_hwnd
                if (self.explicit_hwnd and USER32.IsWindow(self.explicit_hwnd))
                else find_game_window()
            )
            if target != self.hwnd:
                self.switch(target)
            self.next_search = now + 1.5

        rect = visible_client(self.hwnd)
        if not rect:
            return None, "等待游戏窗口（请勿最小化）"

        last = self.latest
        if last is not None and now - last[0] <= 2.5:
            self.mode = "窗口捕获"
            frame = last[1]
            left, top, width, height = rect
            if frame.shape[:2] != (height, width):
                bounds = wt.RECT()
                status = ct.windll.dwmapi.DwmGetWindowAttribute(
                    wt.HWND(self.hwnd), 9, ct.byref(bounds), ct.sizeof(bounds)
                )
                dx, dy = left - bounds.left, top - bounds.top
                if status == 0 and 0 <= dx <= frame.shape[1] - width and 0 <= dy <= frame.shape[0] - height:
                    frame = frame[dy : dy + height, dx : dx + width]
            return frame, self.mode
        return None, "等待游戏画面"

    def close(self) -> None:
        if self.control is not None:
            try:
                self.control.stop()
            except Exception:
                pass


def main() -> None:
    # Keep background capture from competing with foreground input and rendering.
    cv2.setNumThreads(2)
    if sys.platform == "win32":
        kernel = ct.windll.kernel32
        kernel.SetPriorityClass(wt.HANDLE(-1), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
    parser = argparse.ArgumentParser(description="APtools Automatic Stamina OCR Watcher")
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args()

    ocr = StaminaOcrEngine()
    if ocr.backend == "none":
        emit({
            "type": "status",
            "state": "error",
            "message": "系统未检测到可用 OCR 引擎（Windows OCR / RapidOCR）",
            "captureMode": "none",
            "maxValue": STAMINA_MAX,
        })
        sys.exit(2)

    grabber = WgcFrameGrabber(args.hwnd if args.hwnd > 0 else None)
    stop_evt = threading.Event()
    scan_now_evt = threading.Event()

    def read_stdin():
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
                cmd = msg.get("cmd")
                if cmd == "stop":
                    stop_evt.set()
                    break
                if cmd == "bind":
                    grabber.set_explicit_hwnd(int(msg.get("hwnd") or 0))
                    scan_now_evt.set()
                if cmd == "scan_now":
                    scan_now_evt.set()
            except Exception:
                pass

    threading.Thread(target=read_stdin, daemon=True).start()

    emit({
        "type": "status",
        "state": "watching",
        "message": "等待读取当前体力",
        "captureMode": grabber.mode,
        "maxValue": STAMINA_MAX,
    })

    pending: tuple[int, float] | None = None
    last_calibrated_val: int | None = None
    last_calibrated_at = 0.0
    last_status_emit = 0.0

    try:
        while not stop_evt.is_set():
            force_now = scan_now_evt.is_set()
            if force_now:
                scan_now_evt.clear()

            frame, mode = grabber.grab()
            now = time.monotonic()

            if frame is None:
                if now - last_status_emit >= 2.0 or force_now:
                    emit({
                        "type": "status",
                        "state": "waiting",
                        "message": mode,
                        "captureMode": mode,
                        "lastValue": last_calibrated_val,
                        "maxValue": STAMINA_MAX,
                    })
                    last_status_emit = now
                time.sleep(0.5)
                continue

            # Once calibrated, cool down polling to every 10s unless user triggers scan_now
            if (
                not force_now
                and last_calibrated_val is not None
                and pending is None
                and now - last_calibrated_at < 10.0
            ):
                time.sleep(0.6)
                continue

            hit = ocr.scan_frame(frame)
            if hit is not None:
                val, roi_name, raw_text = hit
                confirmed = False
                if force_now:
                    confirmed = True
                elif pending is not None and now - pending[1] <= 6.0 and abs(pending[0] - val) <= 1:
                    confirmed = True
                else:
                    pending = (val, now)

                if confirmed:
                    pending = None
                    last_calibrated_val = val
                    last_calibrated_at = now
                    emit({
                        "type": "calibrated",
                        "current": val,
                        "max": STAMINA_MAX,
                        "roi": roi_name,
                        "rawText": raw_text,
                        "captureMode": mode,
                        "calibratedAt": time.time(),
                    })
                    last_status_emit = now
                else:
                    time.sleep(0.7)
                    continue
            else:
                if pending is not None and now - pending[1] > 6.0:
                    pending = None
                if now - last_status_emit >= 4.0 or force_now:
                    msg = (
                        f"已校准 {last_calibrated_val}/{STAMINA_MAX}"
                        if last_calibrated_val is not None
                        else "等待画面显示体力数值"
                    )
                    emit({
                        "type": "status",
                        "state": "calibrated" if last_calibrated_val is not None else "watching",
                        "message": msg,
                        "captureMode": mode,
                        "lastValue": last_calibrated_val,
                        "maxValue": STAMINA_MAX,
                    })
                    last_status_emit = now

            time.sleep(1.4)
    finally:
        grabber.close()
        ocr.close()


if __name__ == "__main__":
    main()
