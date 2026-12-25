"""家园助手执行器（第一版：一键收菜）。

点击默认走**窗口消息**（PostMessage），游戏在后台、鼠标不动也能点；
只有后台点不动时（部分界面会吞消息）才回退到前台 SendInput。

用法：
    python engine\\home_runner.py --collect                # 后台点击（推荐）
    python engine\\home_runner.py --collect --dry-run      # 只报告，不点击
    python engine\\home_runner.py --collect --mode fg      # 强制前台点击
    python engine\\home_runner.py --frame x.png --dry-run  # 离线校验模板
"""

from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import json
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
TEMPLATE_DIR = HERE / "home_loop"
SCALES = (1.0, 0.96, 1.04, 0.92, 1.08)

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)

try:
    ct.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

# ── Win32 原型（64 位安全） ─────────────────────────────────────────────
USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.ClientToScreen.argtypes = (wt.HWND, ct.POINTER(wt.POINT))
USER32.IsWindowVisible.argtypes = (wt.HWND,)
USER32.EnumWindows.argtypes = (ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM), wt.LPARAM)
USER32.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
USER32.PostMessageW.restype = wt.BOOL
USER32.MapVirtualKeyW.argtypes = (wt.UINT, wt.UINT)
USER32.SendInput.argtypes = (wt.UINT, ct.c_void_p, ct.c_int)
USER32.SetCursorPos.argtypes = (ct.c_int, ct.c_int)
USER32.GetCursorPos.argtypes = (ct.POINTER(wt.POINT),)
USER32.GetForegroundWindow.restype = wt.HWND
USER32.SetForegroundWindow.argtypes = (wt.HWND,)
USER32.SetForegroundWindow.restype = wt.BOOL
USER32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
USER32.GetWindowThreadProcessId.restype = wt.DWORD
USER32.AttachThreadInput.argtypes = (wt.DWORD, wt.DWORD, wt.BOOL)
USER32.ShowWindow.argtypes = (wt.HWND, ct.c_int)
KERNEL32.GetCurrentThreadId.restype = wt.DWORD
KERNEL32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
KERNEL32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
KERNEL32.CloseHandle.argtypes = (wt.HANDLE,)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
MK_LBUTTON = 0x0001
VK_ESCAPE = 0x1B

INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
KEYEVENTF_KEYUP = 0x0002


class MOUSEINPUT(ct.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ct.POINTER(wt.ULONG))]


class KEYBDINPUT(ct.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ct.POINTER(wt.ULONG))]


class INPUT(ct.Structure):
    class _U(ct.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def report(step: str, message: str, **extra) -> None:
    emit({"type": "step", "step": step, "message": message, **extra})


def find_game_window() -> int | None:
    found: list[int] = []

    @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        if not USER32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD(0)
        USER32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        handle = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return True
        buffer = ct.create_unicode_buffer(512)
        size = wt.DWORD(len(buffer))
        name = ""
        if KERNEL32.QueryFullProcessImageNameW(handle, 0, buffer, ct.byref(size)):
            name = buffer.value.replace("\\", "/").split("/")[-1].lower()
        KERNEL32.CloseHandle(handle)
        if "azurpromilia" in name:
            found.append(int(hwnd))
        return True

    USER32.EnumWindows(callback, 0)
    return found[0] if found else None


def client_size(hwnd: int) -> tuple[int, int]:
    rect = wt.RECT()
    if not USER32.GetClientRect(hwnd, ct.byref(rect)):
        return 0, 0
    return rect.right - rect.left, rect.bottom - rect.top


# ── 输入：后台优先 ───────────────────────────────────────────────────────
def click_background(hwnd: int, x: int, y: int) -> bool:
    """PostMessage 点击：不移动鼠标、不抢焦点。坐标是客户区坐标。"""
    lparam = (int(y) & 0xFFFF) << 16 | (int(x) & 0xFFFF)
    USER32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lparam)
    time.sleep(0.02)
    ok_down = USER32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
    time.sleep(0.05)
    ok_up = USER32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam)
    return bool(ok_down and ok_up)


def key_background(hwnd: int, vk: int) -> bool:
    scan = USER32.MapVirtualKeyW(vk, 0)
    down = USER32.PostMessageW(hwnd, WM_KEYDOWN, vk, (scan & 0xFF) << 16 | 1)
    time.sleep(0.03)
    up = USER32.PostMessageW(hwnd, WM_KEYUP, vk, (scan & 0xFF) << 16 | 1 | 0xC0000000)
    return bool(down and up)


def click_foreground(x_screen: int, y_screen: int) -> None:
    USER32.SetCursorPos(int(x_screen), int(y_screen))
    time.sleep(0.05)
    for flag in (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP):
        extra = ct.c_ulong(0)
        event = INPUT(type=INPUT_MOUSE)
        event.mi = MOUSEINPUT(0, 0, 0, flag, 0, ct.pointer(extra))
        USER32.SendInput(1, ct.byref(event), ct.sizeof(event))
        time.sleep(0.04)


def press_escape_foreground() -> None:
    for flags in (0, KEYEVENTF_KEYUP):
        extra = ct.c_ulong(0)
        event = INPUT(type=1)
        event.ki = KEYBDINPUT(VK_ESCAPE, 0, flags, 0, ct.pointer(extra))
        USER32.SendInput(1, ct.byref(event), ct.sizeof(event))


def bring_to_front(hwnd: int) -> int:
    """把游戏窗口提到前台，返回原来的前台窗口句柄（用于还原）。

    直接 SetForegroundWindow 会被系统的前台锁拦掉，先 AttachThreadInput
    到当前前台线程再切，和常见工具的做法一致。
    """
    previous = USER32.GetForegroundWindow()
    if previous == hwnd:
        return previous
    current_thread = KERNEL32.GetCurrentThreadId()
    foreground_thread = USER32.GetWindowThreadProcessId(previous, None)
    attached = False
    if foreground_thread and foreground_thread != current_thread:
        attached = bool(USER32.AttachThreadInput(current_thread, foreground_thread, True))
    USER32.ShowWindow(hwnd, 9)          # SW_RESTORE
    USER32.SetForegroundWindow(hwnd)
    USER32.SetFocus(hwnd)               # 只切前台不够，键盘焦点也要给它
    if attached:
        USER32.AttachThreadInput(current_thread, foreground_thread, False)
    time.sleep(0.25)
    return previous


def restore_foreground(previous: int) -> None:
    if previous:
        USER32.SetForegroundWindow(previous)
        time.sleep(0.15)


def focus_click(hwnd: int, x: int, y: int) -> None:
    """前台点击：游戏必须真的在前台（该游戏不吃 PostMessage）。"""
    cursor = wt.POINT()
    USER32.GetCursorPos(ct.byref(cursor))
    rect = wt.RECT()
    origin = wt.POINT()
    USER32.GetClientRect(hwnd, ct.byref(rect))
    USER32.ClientToScreen(hwnd, ct.byref(origin))
    click_foreground(origin.x + x, origin.y + y)
    USER32.SetCursorPos(cursor.x, cursor.y)


def focus_key(hwnd: int, vk: int) -> None:
    # 这个游戏只认「扫描码」级别的注入（kibo_loop 用同一套才有效），
    # 纯 VK 事件会被丢，所以 vk 传 0、用 KEYEVENTF_SCANCODE。
    scan = USER32.MapVirtualKeyW(vk, 0)
    for flags in (0x0008, 0x000A):   # SCANCODE / SCANCODE|KEYUP
        extra = ct.c_ulong(0)
        event = INPUT(type=1)
        event.ki = KEYBDINPUT(0, scan, flags, 0, ct.pointer(extra))
        USER32.SendInput(1, ct.byref(event), ct.sizeof(event))
        time.sleep(0.06)


# ── 抓屏 ────────────────────────────────────────────────────────────────
def grab(hwnd: int) -> np.ndarray | None:
    from windows_capture import WindowsCapture
    from wgc_compat import wgc_capture_options

    frames: list[np.ndarray] = []
    done = threading.Event()
    capture = WindowsCapture(window_hwnd=hwnd, **wgc_capture_options())

    @capture.event
    def on_frame_arrived(frame, control):
        frames.append(frame.frame_buffer[:, :, :3].copy())
        done.set()
        control.stop()

    @capture.event
    def on_closed():
        done.set()

    control = capture.start_free_threaded()
    done.wait(5.0)
    try:
        control.stop()
    except Exception:
        pass
    if not frames:
        return None
    image = frames[0]
    width, height = client_size(hwnd)
    if width and height and image.shape[1::-1] != (width, height):
        # WGC 给的是整窗（含边框），按客户区裁掉左上角
        bounds = wt.RECT()
        status = ct.windll.dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd), 9, ct.byref(bounds), ct.sizeof(bounds))
        if status == 0 and bounds.left <= image.shape[1] - width and bounds.top <= image.shape[0] - height:
            image = image[bounds.top:bounds.top + height, bounds.left:bounds.left + width]
    return image


# ── 模板 ────────────────────────────────────────────────────────────────
def load(name: str) -> np.ndarray | None:
    path = TEMPLATE_DIR / name
    return cv2.imread(str(path), cv2.IMREAD_COLOR) if path.is_file() else None


def locate(template: np.ndarray, frame: np.ndarray, threshold: float = 0.80) -> tuple[float, int, int]:
    best = (0.0, 0, 0)
    for scale in SCALES:
        size = (max(8, int(template.shape[1] * scale)), max(8, int(template.shape[0] * scale)))
        resized = cv2.resize(template, size,
                             interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        if resized.shape[0] > frame.shape[0] or resized.shape[1] > frame.shape[1]:
            continue
        result = cv2.matchTemplate(frame, resized, cv2.TM_CCOEFF_NORMED)
        _, score, _, location = cv2.minMaxLoc(result)
        if score > best[0]:
            best = (float(score), location[0] + resized.shape[1] // 2,
                    location[1] + resized.shape[0] // 2)
    return best


def locate_all(template: np.ndarray, frame: np.ndarray, threshold: float = 0.80,
               limit: int = 4) -> list[tuple[float, int, int]]:
    hits: list[tuple[float, int, int]] = []
    work = frame.copy()
    for _ in range(limit):
        score, x, y = locate(template, work, threshold)
        if score < threshold:
            break
        hits.append((score, x, y))
        cv2.circle(work, (x, y), template.shape[1] // 2, (0, 0, 0), -1)
    return hits


# ── 流程 ────────────────────────────────────────────────────────────────
def _ocr_lines(ocr, image, scale: float = 1.0):
    data = ocr.recognize(image, scale=scale)
    rows = []
    for line in data.get("lines", []):
        text = str(line.get("text", "")).replace(" ", "")
        if not text:
            continue
        rows.append((text, int(line["x"] + line["w"] / 2), int(line["y"] + line["h"] / 2)))
    return rows


def _find(lines, *keywords):
    for text, x, y in lines:
        if any(key in text for key in keywords):
            return x, y, text
    return None


def collect(dry_run: bool, mode: str, hwnd: int | None) -> int:
    """混合定位：OCR 认文字按钮，模板认图标入口，全鼠标操作。"""
    from resource_updater import BoxOcrWorker

    hwnd = hwnd or find_game_window()
    if not hwnd:
        report("init", "没有找到游戏窗口")
        return 1

    hub = load("home_hub.png")
    title = load("home_title.png")
    previous = bring_to_front(hwnd) if mode == "focus" and not dry_run else 0
    ocr = BoxOcrWorker()
    clicks = 0
    try:
        for attempt in range(5):
            frame = grab(hwnd)
            if frame is None:
                report("init", "抓不到画面")
                return 1
            lines = _ocr_lines(ocr, frame)
            report("scan", f"第 {attempt + 1} 次识别：{len(lines)} 行文字")

            hit = _find(lines, "一键收取")
            if hit:
                report("collect", f"找到「一键收取」 at ({hit[0]},{hit[1]})")
                if not dry_run:
                    focus_click(hwnd, hit[0], hit[1])
                    time.sleep(1.2)
                clicks += 1
                break

            hit = _find(lines, "建筑管理")
            if hit:
                report("nav", f"点「建筑管理」 at ({hit[0]},{hit[1]})")
                if not dry_run:
                    focus_click(hwnd, hit[0], hit[1])
                    time.sleep(1.8)
                continue

            if title is not None and locate(title, frame, 0.72)[0] >= 0.72:
                # 已在家园地图：找收菜篮子
                basket = load("basket.png")
                if basket is not None:
                    hits = locate_all(basket, frame, 0.78)
                    if hits:
                        report("basket", f"家园地图：找到 {len(hits)} 个篮子")
                        for _, bx, by in hits:
                            if not dry_run:
                                focus_click(hwnd, bx, by)
                                time.sleep(0.9)
                            clicks += 1
                        break

            if hub is not None:
                score, hx, hy = locate(hub, frame, 0.75)
                if score >= 0.75:
                    report("nav", f"星图：点「家园中枢」 score={score:.2f} at ({hx},{hy})")
                    if not dry_run:
                        focus_click(hwnd, hx, hy)
                        time.sleep(2.0)
                    continue

            report("nav", "不在家园中枢：请先按 ESC → 点「家园中枢」进入，再执行")
            if previous:
                restore_foreground(previous)
            report("done", "未开始：需要先进入家园中枢（入口是键盘 ESC，工具发不出去）")
            return 2

        if previous:
            restore_foreground(previous)
        report("done", f"收取完成（点击 {clicks} 次）" if not dry_run else f"演练：将点击 {clicks} 次")
        return 0
    finally:
        ocr.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="家园助手")
    parser.add_argument("--collect", action="store_true", help="执行一键收菜")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不点击")
    parser.add_argument("--mode", choices=("focus", "bg"), default="focus",
                        help="focus=提前台点击(默认) bg=窗口消息")
    parser.add_argument("--frame", default="", help="用离线图片代替实时抓屏")
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args()

    if args.frame:
        image = cv2.imread(args.frame, cv2.IMREAD_COLOR)
        if image is None:
            report("init", f"读不到图片：{args.frame}")
            return
        for name in ("basket.png", "home_hub.png", "home_title.png"):
            template = load(name)
            if template is None:
                report("init", f"缺少模板 {name}")
                continue
            score, x, y = locate(template, image, 0.60)
            report("match", f"{name} score={score:.3f} at ({x},{y})")
        return

    if args.collect:
        sys.exit(collect(args.dry_run, args.mode, args.hwnd or None))
    parser.print_help()


if __name__ == "__main__":
    main()
