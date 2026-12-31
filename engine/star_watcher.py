"""APtools isolated WGC background Starry (星彩) monitor sidecar.

Uses the native APtools CIE Lab dual-blob + coarse-to-fine structural
StarcolorMarker detector with immediate trigger (>= immediate_score) and
two-frame spatial debounce for lower-confidence hits, plus cooldown protection.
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

try:
    from engine.geo_locator import hide_star_minimap, prior_circle
    from engine.automation.perception.star_service import StarcolorMarker
except ImportError:
    from geo_locator import hide_star_minimap, prior_circle
    from automation.perception.star_service import StarcolorMarker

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
GAME_EXES = ("azurpromilia.exe", "azurpromiliajp.exe", "azurpromiliatw.exe", "azurpromilia_win64.exe")
# APtools 标准 720p 扫描高度：阈值 0.79~0.84，0.92 以上单帧立即告警，其余需连续两帧同位确认。
SCAN_HEIGHT = 720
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

    # Only persist the frame when the desktop confirms auto-recording and accepts the alert.
    pending_frame = [None]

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
                if msg.get("cmd") == "save_star":
                    pending = pending_frame[0]
                    if pending is None or pending[0] != msg.get("captureId"):
                        continue
                    capture_id, image, px, py = pending
                    try:
                        from automation.core.star_snapshot import save_shiny_evidence_crop
                        result = save_shiny_evidence_crop(
                            image, px, py, region=msg.get("region") or "unknown",
                            output_dir=msg["directory"], game_day=msg["day"],
                            map_x=msg.get("mapX"), map_y=msg.get("mapY"),
                        )
                        emit({"type": "snapshot", "captureId": capture_id, "filePath": result["filePath"]})
                    except Exception as exc:
                        _log(f"保存星彩截图失败 {exc}")
                        emit({"type": "snapshot_error", "captureId": capture_id})
                    continue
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
            from wgc_compat import crop_client_area, start_wgc_capture

            last_copy_mono = [0.0]

            def on_frame_arrived(frame, _ctrl):
                now_mono = time.monotonic()
                if active_hwnd != hwnd or now_mono - last_copy_mono[0] < 0.05 or USER32.IsIconic(hwnd):
                    return
                last_copy_mono[0] = now_mono
                latest_frame[0] = (now_mono, cv2.cvtColor(crop_client_area(hwnd, frame.frame_buffer), cv2.COLOR_BGRA2BGR))

            def on_closed():
                latest_frame[0] = None

            control = start_wgc_capture(
                hwnd,
                on_frame_arrived=on_frame_arrived,
                on_closed=on_closed,
                allow_gdi_fallback=True,
                gdi_fps=12.0, first_frame_timeout=1.6,
            )
        except Exception:
            control = None

    last_alert_mono = 0.0
    previous_hit: tuple[float, float, float] | None = None
    streak = 0
    # 识别阈值上限锁定 0.84，0.92 以上单帧立即告警，其余需连续两帧落在同一位置 ±48px 内确认。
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
            hit = detector.best(hide_star_minimap(scan, copy=scan is frame))
            if hit is not None:
                mx, my, radius = prior_circle(sw, sh)
                if (hit[1]-mx)**2 + (hit[2]-my)**2 <= (radius*1.08)**2:
                    hit = None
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
                # Recall-first: never raise threshold above base (0.84 -> 0.90) on prior FP screen spots;
                # only disable 1-frame immediate jump and require standard 2-frame confirmation.
                close = False
                if previous_hit is not None:
                    dx = cx - previous_hit[1]
                    dy = cy - previous_hit[2]
                    close = (dx * dx + dy * dy) ** 0.5 < CONFIRM_DISTANCE
                streak = (streak + 1) if close else 1
                if not screen_reinforced and score >= immediate:
                    triggered = True
                elif streak >= 2:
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
                capture_id = str(time.monotonic_ns())
                pending_frame[0] = (capture_id, frame, fx, fy)
                emit({
                    "type": "alert", "captureId": capture_id,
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
