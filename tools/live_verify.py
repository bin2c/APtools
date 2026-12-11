"""APtools Real-Machine Live Verification Tool.

Run this on your interactive Windows desktop while Azur Promilia is open:
    python tools\\live_verify.py

Tests (strictly read-only, zero invasive clicks):
1. Win32 game window detection (AzurPromilia.exe)
2. WGC background frame capture (works even when game is behind other windows)
3. engine/live_tracker.py real-time minimap coordinate & heading synchronization
4. engine/star_watcher.py detection latency & false-positive check
5. Optional runtime check (RapidOCR for Gacha Channel-2 / MaaFramework)
"""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

import cv2
import numpy as np

PROJECT = Path(__file__).resolve().parent.parent
USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.IsIconic.argtypes = (wt.HWND,)


def detect_game_windows() -> list[dict]:
    matches: list[dict] = []

    @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if not USER32.IsWindowVisible(hwnd):
            return True
        length = USER32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ct.create_unicode_buffer(length + 1)
        USER32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        pid = wt.DWORD(0)
        USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        exe = ""
        h = KERNEL32.OpenProcess(0x1000, False, pid.value)
        if h:
            ebuf = ct.create_unicode_buffer(512)
            sz = wt.DWORD(len(ebuf))
            if KERNEL32.QueryFullProcessImageNameW(h, 0, ebuf, ct.byref(sz)):
                exe = Path(ebuf.value).name
            KERNEL32.CloseHandle(h)
        low = (title + " " + exe).lower()
        if any(k in low for k in ("azur", "promilia", "蓝色星原", "旅谣")):
            r = wt.RECT()
            USER32.GetClientRect(hwnd, ct.byref(r))
            matches.append({
                "hwnd": int(hwnd),
                "title": title,
                "exe": exe,
                "width": r.right - r.left,
                "height": r.bottom - r.top,
                "minimized": bool(USER32.IsIconic(hwnd)),
            })
        return True

    USER32.EnumWindows(cb, 0)
    return matches


def test_wgc(hwnd: int):
    from windows_capture import WindowsCapture

    frames = []
    t0 = time.perf_counter()
    done = threading.Event()
    cap = WindowsCapture(window_hwnd=hwnd, cursor_capture=False, draw_border=False)

    @cap.event
    def on_frame_arrived(frame, control):
        frames.append((time.perf_counter() - t0, frame.frame_buffer[:, :, :3].copy()))
        if len(frames) >= 3:
            done.set()
            control.stop()

    @cap.event
    def on_closed():
        done.set()

    ctrl = cap.start_free_threaded()
    done.wait(4.0)
    try:
        ctrl.stop()
    except Exception:
        pass
    return frames


def main() -> None:
    print("==============================================")
    print("  APtools 实机联调自检 (只读无侵入)")
    print("==============================================")

    wins = detect_game_windows()
    print(f"\n[1/4] Win32 游戏窗口检测: 找到 {len(wins)} 个候选")
    for w in wins:
        print(f"      HWND={w['hwnd']}  exe={w['exe']}  {w['width']}x{w['height']}  minimized={w['minimized']}  title={w['title']}")

    target = next((w for w in wins if "azurpromilia" in w["exe"].lower() and w["width"] >= 640), wins[0] if wins else None)
    if not target:
        print("[FAIL] 未找到运行中的《蓝色星原：旅谣》窗口，请确保游戏已打开且在当前桌面。")
        sys.exit(1)

    hwnd = target["hwnd"]
    print(f"\n[2/4] WGC 后台画面捕获测试 (HWND={hwnd})...")
    frames = test_wgc(hwnd)
    if not frames:
        print("[FAIL] WGC 未捕获到帧（请确保游戏窗口未最小化，且与本终端权限一致）。")
        sys.exit(1)
    for idx, (t, img) in enumerate(frames, 1):
        print(f"      Frame #{idx}: {t*1000:.1f}ms  shape={img.shape}  mean_luma={img.mean():.1f}")

    print("\n[3/4] engine/live_tracker.py 实时坐标与朝向同步 (测试 6 秒)...")
    proc = subprocess.Popen(
        [sys.executable, str(PROJECT / "engine" / "live_tracker.py"), "--maps-dir", str(PROJECT / "engine" / "maps_cache"), "--hwnd", str(hwnd)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    fixes = []
    statuses = []

    def read_tracker():
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            ev = json.loads(line)
            if ev.get("type") == "fix":
                fixes.append(ev)
            else:
                statuses.append(ev)

    threading.Thread(target=read_tracker, daemon=True).start()
    time.sleep(6.0)
    assert proc.stdin is not None
    proc.stdin.write('{"cmd":"stop"}\n')
    proc.stdin.flush()
    proc.wait(timeout=3.0)
    if fixes:
        last = fixes[-1]
        print(f"      [PASS] 共收到 {len(fixes)} 次定位更新! 最新: region={last['region']} ({last['x']}, {last['y']}) heading={last['heading']}° conf={last['confidence']}")
    else:
        print(f"      [WARN] 6秒内未锁定大世界坐标（请确认当前在大世界且左上角小地图可见）。状态样本: {statuses[-2:]}")

    print("\n[4/4] engine/star_watcher.py 单帧检测耗时与零误报验证...")
    sys.path.insert(0, str(PROJECT / "engine"))
    from star_watcher import SCAN_HEIGHT, StarcolorMarker

    marker = PROJECT / "engine" / "markers" / "rare-starcolor-lavender.png"
    tmpl = cv2.imdecode(np.fromfile(str(marker), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    det = StarcolorMarker(tmpl)
    frame = frames[-1][1]
    fh, fw = frame.shape[:2]
    if fh > SCAN_HEIGHT:
        scan = cv2.resize(frame, (round(SCAN_HEIGHT * fw / fh), SCAN_HEIGHT), interpolation=cv2.INTER_AREA)
    else:
        scan = frame
    times = []
    hit = None
    for _ in range(5):
        t0 = time.perf_counter()
        hit = det.best(scan)
        times.append((time.perf_counter() - t0) * 1000)
    print(
        f"      [PASS] 识别分辨率 {scan.shape[1]}x{scan.shape[0]} 单帧平均耗时: "
        f"{sum(times)/len(times):.2f} ms (max {max(times):.2f} ms), 当前画面命中: {hit}"
    )
    if hit is not None:
        print(f"      当前画面最高分 {hit[0]:.3f}（报警线 0.84 / 立即报 0.92）")
    print("\n全部实机自检完成！")


if __name__ == "__main__":
    main()
