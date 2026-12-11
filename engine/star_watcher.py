"""APtools isolated WGC background Starry (星彩) monitor sidecar.

Uses the proven lavender-body + gold-rim multi-scale StarcolorMarker algorithm
from ShinyHelper with immediate trigger (>= threshold) and multi-frame debounce
for weaker candidates, plus cooldown protection.
"""

from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import sys
import threading
import time

import cv2
import numpy as np

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
try:
    ct.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass
USER32.IsWindow.argtypes = (wt.HWND,)
USER32.IsWindow.restype = wt.BOOL
USER32.IsIconic.argtypes = (wt.HWND,)
USER32.IsIconic.restype = wt.BOOL
USER32.IsWindowVisible.argtypes = (wt.HWND,)
USER32.IsWindowVisible.restype = wt.BOOL
USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
USER32.GetWindowThreadProcessId.restype = wt.DWORD
USER32.EnumWindows.argtypes = (ct.c_void_p, wt.LPARAM)
USER32.EnumWindows.restype = wt.BOOL
KERNEL32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
KERNEL32.OpenProcess.restype = wt.HANDLE
KERNEL32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
KERNEL32.QueryFullProcessImageNameW.restype = wt.BOOL
KERNEL32.CloseHandle.argtypes = (wt.HANDLE,)
KERNEL32.CloseHandle.restype = wt.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GAME_EXES = ("azurpromilia.exe", "azurpromilia_win64.exe")
ICON_HEIGHTS = (*range(10, 25), 27, 30, 33, 36, 40, 44, 49, 54, 60, 67, 75, 84, 94)


def _log(msg: str) -> None:
    try:
        base = Path(os.environ.get("APPDATA") or Path.home()) / "com.aptools.desktop"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "star_watcher.log").open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def find_game_window() -> int | None:
    found: list[int] = []

    @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _lparam):
        if not USER32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD(0)
        USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if pid.value:
            handle = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if handle:
                try:
                    buf = ct.create_unicode_buffer(512)
                    size = wt.DWORD(len(buf))
                    if KERNEL32.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
                        if Path(buf.value).name.lower() in GAME_EXES:
                            found.append(int(hwnd))
                            return False
                finally:
                    KERNEL32.CloseHandle(handle)
        return True

    USER32.EnumWindows(callback, 0)
    return found[0] if found else None


class StarcolorMarker:
    """多尺度紫金图标检测。

    全分辨率逐候选评分在 2560×1440 上要 1.3~1.4 秒，监控告警因此会晚好几秒。
    这里改成两段式：先用 12 个采样点给全部候选粗排，只对前 64 名做完整评分；
    候选像素按 2 像素步长抽样；命中阈值后立即返回。实测约 0.15~0.25 秒，
    合成样本的位置误差仍 ≤ 1.5 像素。
    """

    COARSE_POINTS = 12
    TOP_K = 64
    STRIDE = 2

    def __init__(self, source_bgra: np.ndarray):
        self.templates = []
        height, width = source_bgra.shape[:2]
        for size in ICON_HEIGHTS:
            scaled_width = round(width * size / height)
            interp = cv2.INTER_AREA if size < height else cv2.INTER_LINEAR
            image = cv2.resize(source_bgra, (scaled_width, size), interpolation=interp)
            ys, xs = np.where(image[:, :, 3] >= 245)
            if len(ys) < 12:
                continue
            indices = np.linspace(0, len(ys) - 1, min(96, len(ys)), dtype=int)
            ys, xs = ys[indices], xs[indices]
            colors = image[ys, xs, :3].astype(np.float32)
            colors -= colors.mean(axis=0)
            norm = np.linalg.norm(colors)
            if norm <= 1:
                continue
            colors /= norm
            lavender = round(scaled_width * 0.41), round(size * 0.51)
            gold = round(scaled_width * 0.57), round(size * 0.84)
            coarse = np.linspace(0, len(ys) - 1, min(self.COARSE_POINTS, len(ys)), dtype=int)
            self.templates.append((size, scaled_width, lavender, gold, ys, xs, colors, coarse))

    def best(self, frame_bgr: np.ndarray, early_stop: float | None = None):
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        lavender = cv2.inRange(hsv, (104, 36, 110), (155, 255, 255))
        gold = cv2.inRange(hsv, (11, 44, 128), (40, 255, 255))
        if not cv2.countNonZero(lavender) or not cv2.countNonZero(gold):
            return None
        gold = cv2.dilate(gold, None)
        height, width = frame_bgr.shape[:2]
        best = None
        for h, w, (px, py), (gx, gy), ys, xs, colors, coarse in self.templates:
            rows, cols = height - h + 1, width - w + 1
            if rows <= 0 or cols <= 0:
                continue
            candidates = cv2.bitwise_and(
                lavender[py : py + rows, px : px + cols],
                gold[gy : gy + rows, gx : gx + cols],
            )
            coords = cv2.findNonZero(candidates)
            if coords is None:
                continue
            coords = coords.reshape(-1, 2)
            if self.STRIDE > 1:
                coords = coords[:: self.STRIDE]
            if len(coords) == 0:
                continue

            # 第一段：12 个采样点粗排全部候选（只做一次颜色相关性）
            cys, cxs = ys[coarse], xs[coarse]
            ccol = colors[coarse]
            coarse_scores = np.empty(len(coords), dtype=np.float32)
            for start in range(0, len(coords), 4096):
                x, y = coords[start : start + 4096].T
                patches = frame_bgr[y[:, None] + cys, x[:, None] + cxs, :3].astype(np.float32)
                patches -= patches.mean(axis=1, keepdims=True)
                norms = np.sqrt(np.sum(patches * patches, axis=(1, 2)))
                coarse_scores[start : start + 4096] = np.sum(
                    patches * ccol, axis=(1, 2)
                ) / np.maximum(norms, 1)

            # 第二段：只对粗排前 K 名做完整 96 点评分
            keep = min(self.TOP_K, len(coords))
            top = np.argpartition(coarse_scores, -keep)[-keep:] if keep < len(coords) else np.arange(len(coords))
            for idx in top:
                x, y = coords[idx]
                patch = frame_bgr[y + ys, x + xs, :3].astype(np.float32)
                patch -= patch.mean(axis=0, keepdims=True)
                norm = np.sqrt(np.sum(patch * patch))
                if norm <= 1:
                    continue
                score = float(np.sum(patch * colors) / norm)
                if best is None or score > best[0]:
                    best = (score, float(x) + w / 2, float(y) + h / 2)
                    if early_stop is not None and score >= early_stop:
                        return best
        return best


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--marker", required=True)
    parser.add_argument("--hwnd", type=int, default=0)
    parser.add_argument("--threshold", type=float, default=0.83)
    parser.add_argument("--cooldown", type=float, default=15.0)
    args = parser.parse_args()
    _log(f"start hwnd={args.hwnd} threshold={args.threshold} cooldown={args.cooldown}")

    marker_path = Path(args.marker)
    if not marker_path.is_file():
        emit({"type": "error", "message": f"未找到星彩识别模板：{marker_path}"})
        sys.exit(1)

    buf = np.fromfile(str(marker_path), dtype=np.uint8)
    tmpl = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
    if tmpl is None or tmpl.ndim != 3 or tmpl.shape[2] < 4:
        emit({"type": "error", "message": "星彩模板需要带透明通道的 RGBA PNG"})
        sys.exit(1)

    detector = StarcolorMarker(tmpl)
    stop_flag = threading.Event()
    explicit_hwnd = [args.hwnd if args.hwnd > 0 else None]

    def listen_stdin():
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                if msg.get("cmd") == "stop":
                    stop_flag.set()
                    break
                if msg.get("cmd") == "bind":
                    val = msg.get("hwnd")
                    explicit_hwnd[0] = val if val and val > 0 else None
            except Exception:
                pass

    threading.Thread(target=listen_stdin, daemon=True).start()
    emit({"type": "ready", "message": "星彩后台监控引擎就绪"})

    active_hwnd = None
    control = None
    latest_frame = [None]

    def attach(hwnd: int | None):
        nonlocal active_hwnd, control
        if control is not None:
            try:
                control.stop()
            except Exception:
                pass
            control = None
        active_hwnd = hwnd
        latest_frame[0] = None
        if not hwnd:
            return
        try:
            from windows_capture import WindowsCapture

            cap = WindowsCapture(window_hwnd=hwnd, cursor_capture=False, draw_border=False)

            last_copy_mono = [0.0]

            @cap.event
            def on_frame_arrived(frame, _ctrl):
                now_mono = time.monotonic()
                if now_mono - last_copy_mono[0] < 0.08:
                    return
                last_copy_mono[0] = now_mono
                latest_frame[0] = (now_mono, frame.frame_buffer[:, :, :3].copy())

            @cap.event
            def on_closed():
                latest_frame[0] = None

            control = cap.start_free_threaded()
        except Exception:
            control = None

    last_alert_mono = 0.0
    weak_streak = 0
    # Real in-game shiny markers at 15-25m typically score 0.84-0.91 against the reference PNG
    immediate_threshold = min(args.threshold, 0.84)
    weak_threshold = max(0.76, immediate_threshold - 0.06)

    try:
        while not stop_flag.is_set():
            target = explicit_hwnd[0] if (explicit_hwnd[0] and USER32.IsWindow(explicit_hwnd[0])) else find_game_window()
            if target != active_hwnd:
                attach(target)

            if not active_hwnd or USER32.IsIconic(active_hwnd):
                time.sleep(0.5)
                continue

            item = latest_frame[0]
            if item is None or time.monotonic() - item[0] > 2.0:
                time.sleep(0.25)
                continue

            frame = item[1]
            hit = detector.best(frame, early_stop=immediate_threshold + 0.02)
            now = time.monotonic()

            if hit is not None:
                score, cx, cy = hit
                triggered = False
                if score >= immediate_threshold:
                    triggered = True
                    weak_streak = 0
                elif score >= weak_threshold:
                    weak_streak += 1
                    if weak_streak >= 2:
                        triggered = True
                        weak_streak = 0
                else:
                    weak_streak = 0

                if triggered and (now - last_alert_mono >= args.cooldown):
                    last_alert_mono = now
                    _log(f"ALERT score={score:.3f} pos=({cx:.1f},{cy:.1f})")
                    emit({
                        "type": "alert",
                        "confidence": round(score, 3),
                        "screenX": round(cx, 1),
                        "screenY": round(cy, 1),
                    })
            else:
                weak_streak = 0

            # 检测一帧现在约 0.15~0.25 秒，睡眠压到 0.08 秒让有效帧率接近 3~5 FPS
            time.sleep(0.08)
    finally:
        if control is not None:
            try:
                control.stop()
            except Exception:
                pass


if __name__ == "__main__":
    main()
