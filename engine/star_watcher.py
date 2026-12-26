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
ICON_HEIGHTS = (*range(10, 25), 27, 30, 33, 36, 40, 44, 49, 54, 60, 67, 75)
# 与 ShinyHelper 的 watch.py / run.py 对齐：先把画面缩到 641 高再识别，
# 阈值 0.79 起、0.92 立即报，其余要连续两帧同一位置才报。
SCAN_HEIGHT = 641
BASE_THRESHOLD = 0.84
IMMEDIATE_SCORE = 0.92
CONFIRM_DISTANCE = 48.0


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
    """紫金图标多尺度颜色检测 + 28x32 灰度结构/锐度复核（拦截紫花黄土等自然误报）。

    画面先由调用方缩到 641 高，单帧约 80~200ms。
    """

    def __init__(self, source_bgra: np.ndarray, feedback_guard=None):
        self._canon_w = 28
        self._canon_h = 32
        self.feedback_guard = feedback_guard
        canon = cv2.resize(source_bgra, (self._canon_w, self._canon_h), interpolation=cv2.INTER_AREA)
        self._canon_alpha = canon[:, :, 3] >= 200
        canon_gray = cv2.cvtColor(canon[:, :, :3], cv2.COLOR_BGR2GRAY).astype(np.float32)
        tg = canon_gray[self._canon_alpha] - float(canon_gray[self._canon_alpha].mean())
        self._canon_gray_unit = tg / (float(np.linalg.norm(tg)) + 1e-6)
        self.min_gray_ncc = 0.30
        self.min_grad_p90 = 95.0
        self.min_v_span = 36.0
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
            # 这两个点分别落在紫色身体与金色边缘上
            lavender = round(scaled_width * 0.41), round(size * 0.51)
            gold = round(scaled_width * 0.57), round(size * 0.84)
            self.templates.append((size, scaled_width, lavender, gold, ys, xs, colors))

    def verify_patch(self, frame_bgr: np.ndarray, x0: int, y0: int, w: int, h: int) -> bool:
        fh, fw = frame_bgr.shape[:2]
        x0_c = max(0, int(x0))
        y0_c = max(0, int(y0))
        x1_c = min(fw, x0_c + int(w))
        y1_c = min(fh, y0_c + int(h))
        patch = frame_bgr[y0_c:y1_c, x0_c:x1_c]
        if patch.shape[0] < 6 or patch.shape[1] < 6:
            return False
        p_canon = cv2.resize(patch, (self._canon_w, self._canon_h), interpolation=cv2.INTER_LINEAR)
        p_gray = cv2.cvtColor(p_canon, cv2.COLOR_BGR2GRAY).astype(np.float32)
        vals = p_gray[self._canon_alpha]
        if float(np.percentile(vals, 95) - np.percentile(vals, 15)) < self.min_v_span:
            return False
        pg = vals - float(vals.mean())
        pg_norm = float(np.linalg.norm(pg))
        if pg_norm <= 1e-5:
            return False
        if float(np.dot(self._canon_gray_unit, pg) / pg_norm) < self.min_gray_ncc:
            return False
        gx = cv2.Sobel(p_gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(p_gray, cv2.CV_32F, 0, 1, ksize=3)
        if float(np.percentile(np.hypot(gx, gy)[2:-2, 2:-2], 90)) < self.min_grad_p90:
            return False
        if self.feedback_guard is not None:
            pos_ncc = float(np.dot(self._canon_gray_unit, pg) / pg_norm)
            neg_hit, _ = self.feedback_guard.matches_negative_patch(patch, pos_gray_ncc=pos_ncc)
            if neg_hit:
                return False
        return True

    def best(self, frame_bgr: np.ndarray, verify_threshold: float = 0.78):
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        lavender = cv2.inRange(hsv, (104, 36, 110), (155, 255, 255))
        gold = cv2.inRange(hsv, (11, 44, 128), (40, 255, 255))
        if not cv2.countNonZero(lavender) or not cv2.countNonZero(gold):
            return None
        gold = cv2.dilate(gold, None)
        height, width = frame_bgr.shape[:2]
        best = None
        for h, w, (px, py), (gx, gy), ys, xs, colors in self.templates:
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
            for start in range(0, len(coords), 4096):
                x, y = coords[start : start + 4096].T
                patches = frame_bgr[y[:, None] + ys, x[:, None] + xs, :3].astype(np.float32)
                patches -= patches.mean(axis=1, keepdims=True)
                norms = np.sqrt(np.sum(patches * patches, axis=(1, 2)))
                scores = np.sum(patches * colors, axis=(1, 2)) / np.maximum(norms, 1)
                floor = max(verify_threshold, best[0] if best is not None else verify_threshold)
                hi = np.where(scores >= floor)[0]
                if hi.size == 0:
                    continue
                order = hi[np.argsort(scores[hi])[::-1]]
                checked: list[tuple[int, int]] = []
                for idx in order:
                    sc = float(scores[idx])
                    if best is not None and sc <= best[0]:
                        break
                    x0, y0 = int(x[idx]), int(y[idx])
                    if any(abs(x0 - cx0) <= 3 and abs(y0 - cy0) <= 3 for cx0, cy0 in checked):
                        continue
                    checked.append((x0, y0))
                    if self.verify_patch(frame_bgr, x0, y0, w, h):
                        best = (sc, float(x0) + w / 2, float(y0) + h / 2)
                        break
                    if len(checked) >= 12:
                        break
        return best


def main() -> None:
    # Keep background capture from competing with foreground input and rendering.
    cv2.setNumThreads(2)
    if sys.platform == "win32":
        kernel = ct.windll.kernel32
        kernel.SetPriorityClass(wt.HANDLE(-1), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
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

    try:
        from automation.perception.star_feedback import StarFalsePositiveGuard
        feedback_guard = StarFalsePositiveGuard()
    except Exception:
        feedback_guard = None

    detector = StarcolorMarker(tmpl, feedback_guard=feedback_guard)
    try:
        from automation.perception.egg_marker import EggMarker
        eggs = EggMarker()
    except Exception as exc:
        eggs = None
        _log(f"egg detector unavailable: {exc}")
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

    last_processed = None

    def attach(hwnd: int | None):
        nonlocal active_hwnd, control, previous_hit, last_processed
        previous_hit = None
        last_processed = None
        if eggs is not None:
            eggs.reset()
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
            from wgc_compat import start_wgc_capture

            last_copy_mono = [0.0]

            def on_frame_arrived(frame, _ctrl):
                now_mono = time.monotonic()
                if active_hwnd != hwnd or now_mono - last_copy_mono[0] < 0.05 or USER32.IsIconic(hwnd):
                    return
                last_copy_mono[0] = now_mono
                latest_frame[0] = (now_mono, cv2.cvtColor(frame.frame_buffer, cv2.COLOR_BGRA2BGR))

            def on_closed():
                latest_frame[0] = None

            control = start_wgc_capture(
                hwnd,
                on_frame_arrived=on_frame_arrived,
                on_closed=on_closed,
                allow_gdi_fallback=True,
                gdi_fps=12.0,
            )
        except Exception:
            control = None

    last_alert_mono = 0.0
    previous_hit: tuple[float, float, float] | None = None
    streak = 0
    # 与 ShinyHelper 对齐：识别阈值最高只到 0.84（设置里拉高也不会更宽松），
    # 0.92 以上立即报，其余必须连续两帧落在同一位置 ±48px 才报。
    threshold = min(max(args.threshold, 0.79), BASE_THRESHOLD)
    immediate = max(threshold, IMMEDIATE_SCORE)
    _log(f"detect threshold={threshold:.2f} immediate={immediate:.2f} scanHeight={SCAN_HEIGHT}")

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
                previous_hit = None
                time.sleep(0.25)
                continue

            # A stalled capture must not confirm a weak match with the same frame.
            if item[0] == last_processed:
                stop_flag.wait(0.03)
                continue
            last_processed = item[0]
            frame = item[1]
            if eggs is not None:
                scores = eggs.scan_all(frame, time.monotonic())
                if scores:
                    _log(f"EGG count={len(scores)} scores={scores}")
                    emit({"type": "egg", "scores": scores, "hwnd": active_hwnd})
            fh, fw = frame.shape[:2]
            if fh > SCAN_HEIGHT:
                sw = max(1, round(SCAN_HEIGHT * fw / fh))
                scan = cv2.resize(frame, (sw, SCAN_HEIGHT), interpolation=cv2.INTER_AREA)
            else:
                scan = frame
            sh, sw = scan.shape[:2]

            started = time.perf_counter()
            hit = detector.best(scan)
            detect_ms = (time.perf_counter() - started) * 1000.0
            now = time.monotonic()

            triggered = False
            if hit is not None and hit[0] >= threshold:
                score, cx, cy = hit
                screen_reinforced = False
                if feedback_guard is not None:
                    screen_reinforced, _ = feedback_guard.is_reinforced_zone(
                        nx=cx / max(1.0, float(sw)),
                        ny=cy / max(1.0, float(sh)),
                    )
                eff_threshold = max(threshold + 0.05, 0.90) if screen_reinforced else threshold
                if score < eff_threshold:
                    previous_hit = None
                    streak = 0
                else:
                    close = False
                    if previous_hit is not None:
                        dx = cx - previous_hit[1]
                        dy = cy - previous_hit[2]
                        close = (dx * dx + dy * dy) ** 0.5 < CONFIRM_DISTANCE
                    streak = (streak + 1) if close else 1
                    if not screen_reinforced and score >= immediate:
                        triggered = True
                    elif streak >= (3 if screen_reinforced else 2):
                        triggered = True
                    previous_hit = (score, cx, cy)
            else:
                previous_hit = None
                streak = 0

            if triggered and (now - last_alert_mono >= args.cooldown):
                last_alert_mono = now
                # 缩略图坐标换回整帧坐标，横幅/截图定位仍按 2560×1440
                fx = cx * fw / sw
                fy = cy * fh / sh
                _log(
                    f"ALERT score={score:.3f} pos=({fx:.0f},{fy:.0f}) "
                    f"scan={sw}x{sh} detect={detect_ms:.0f}ms"
                )
                emit({
                    "type": "alert",
                    "confidence": round(score, 3),
                    "hwnd": active_hwnd,
                    "screenX": round(fx, 1),
                    "screenY": round(fy, 1),
                })

            time.sleep(0.07)
    finally:
        if control is not None:
            try:
                control.stop()
            except Exception:
                pass


if __name__ == "__main__":
    main()
