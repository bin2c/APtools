import ctypes
from ctypes import wintypes as wt
import json
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
from engine.wgc_compat import ensure_dpi_aware, crop_client_area, start_wgc_capture
import cv2
from engine.automation.backends.input_backend import ForegroundInputBackend
from engine.automation.perception.combat_hud import CombatHud
from engine.automation.perception.locator_service import LocatorService
from engine.automation.perception.bigmap_locator import BigMapLocator
from engine.child_session.queue_ready import in_world
from engine.game_view import content_view


class StableFrames:
    def __init__(self):
        self.size = None
        self.since = self.last = 0

    def add(self, size, ts):
        if size != self.size or ts - self.last > 1 or ts <= self.last:
            self.size, self.since = size, ts
        self.last = ts
        return ts - self.since >= 2


def input_access(hwnd):
    """Check a common Windows input restriction without pressing any keys."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    adv.OpenProcessToken.argtypes = (wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE))
    adv.GetTokenInformation.argtypes = (wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD))

    def elevated(pid):
        process = kernel.OpenProcess(0x1000, False, pid)
        if not process:
            return None
        token = wt.HANDLE()
        try:
            if not adv.OpenProcessToken(process, 8, ctypes.byref(token)):
                return None
            result, length = wt.DWORD(), wt.DWORD()
            if adv.GetTokenInformation(token, 20, ctypes.byref(result), ctypes.sizeof(result), ctypes.byref(length)):
                return bool(result.value)
        finally:
            if token.value:
                kernel.CloseHandle(token)
            kernel.CloseHandle(process)

    pid = wt.DWORD()
    if not user.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid)):
        return None
    local, target = elevated(kernel.GetCurrentProcessId()), elevated(pid.value)
    if local is None or target is None:
        return None
    return not (target and not local)


def _check_keybinds(img) -> tuple[bool, str]:
    """Detect non-default keybind modifications via automation config + live HUD keycap OCR."""
    import re
    modified_cfg: list[str] = []
    expected_by_section = {
        "follow": {"forward_key": "W", "sprint_key": "SHIFT"},
        "mount": {"key": "T", "toggle_key": "T", "ascend_key": "SPACE", "descend_key": "CTRL"},
        "teleport": {"map_key": "M"},
        "collect": {"key": "F"},
    }
    try:
        nav_path = ROOT / "engine" / "automation" / "config" / "navigation.json"
        if nav_path.is_file():
            nav_cfg = json.loads(nav_path.read_text(encoding="utf-8-sig"))
            for section, expected_cfg in expected_by_section.items():
                sub = nav_cfg.get(section) or {}
                if not isinstance(sub, dict):
                    continue
                for k, want in expected_cfg.items():
                    if k in sub and str(sub[k]).strip().upper() != want:
                        modified_cfg.append(f"{section}.{k}={sub[k]}(默认{want})")
    except Exception:
        pass
    if modified_cfg:
        return False, "工具键位配置已改动：" + "、".join(modified_cfg[:4]) + "，请核对是否与游戏内一致"

    # On real full-size game frames, OCR the bottom-right skill/mount keycap strip to detect in-game key remapping.
    if img is not None and hasattr(img, "shape") and img.shape[0] >= 480 and float(img.std()) >= 5.0:
        try:
            from engine.automation.perception.ocr_service import OcrService
            ocr = OcrService()
            res = ocr.recognize_region(img, (0.72, 0.80, 0.99, 0.98), scale=1.5, fallback=False)
            tokens: list[str] = []
            for ln in (getattr(res, "lines", None) or []):
                score = float(ln.get("score", 0.0))
                raw = re.sub(r"[^A-Za-z0-9]", "", str(ln.get("text", ""))).upper()
                if score >= 0.45 and raw and len(raw) <= 5:
                    tokens.append(raw)
            default_hud_keys = {"E", "R", "T", "Q", "F", "SPACE", "CTRL", "SHIFT", "TAB", "LSHIFT"}
            seen_default = sorted({t for t in tokens if t in default_hud_keys})
            # Single-letter keycaps that aren't part of default combat/mount bindings
            weird_single = sorted({
                t for t in tokens
                if len(t) == 1 and t.isalpha() and t not in default_hud_keys
            })
            if seen_default:
                return True, f"已识别默认键位（{'/'.join(seen_default)}），未发现影响自动化的改键"
            if weird_single:
                return (
                    False,
                    f"右下角键位疑似已改键（识别到 {'/'.join(weird_single[:5])}），请恢复游戏默认键位（WASD/F/T/E/R/M/Space/Ctrl）",
                )
        except Exception:
            pass
    return True, "未检测到异常改键（请确保游戏内保持默认键位 WASD/F/T/E/R/M/Space/Ctrl）"


def check(hwnd, active):
    ensure_dpi_aware()
    rows = []

    def add(label, ok, detail):
        rows.append(dict(label=label, ok=ok, detail=detail))

    backend = ForegroundInputBackend()
    backend.set_target_hwnd(hwnd)
    user = ctypes.windll.user32
    dpi = getattr(user, "GetDpiForWindow", lambda _: 0)(ctypes.c_void_p(hwnd))
    build = sys.getwindowsversion().build
    add("系统与缩放", True, f"Windows build {build} · " + (f"{dpi/96:.0%}" if dpi else "无法读取 DPI"))
    try:
        access = input_access(hwnd)
    except (OSError, AttributeError):
        access = None
    if access is False:
        add("输入权限", False, "游戏以管理员权限运行，工具权限较低。请优先用相同的普通权限运行两者")
    elif access is True:
        add("输入权限", True, "未发现游戏权限高于工具")
    else:
        add("输入权限", False, "无法读取游戏进程权限，请检查绑定窗口和双方运行权限")
    latest = None
    closed = threading.Event()

    def receive(frame, _):
        nonlocal latest
        now = time.monotonic()
        if latest and now - latest[0] < .15:
            return
        image = crop_client_area(hwnd, frame.frame_buffer)
        if image is not None and image.size:
            latest = now, cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)

    hud = CombatHud()
    stable = StableFrames()
    seen = hits = 0
    locator = None
    try:
        control = start_wgc_capture(hwnd, on_frame_arrived=receive, on_closed=closed.set,
                                    gdi_fps=20, first_frame_timeout=1.6)
    except Exception as exc:
        add("画面采集", False, f"截图启动失败（{type(exc).__name__}），请恢复游戏窗口并检查系统截图权限")
        return rows
    method = getattr(control, "capture_method", None)
    method = method if isinstance(method, str) else "WGC"

    def frames(seconds):
        nonlocal seen
        end = time.monotonic() + seconds
        while time.monotonic() < end and not closed.wait(.05):
            sample = latest
            if sample and sample[0] > seen and time.monotonic() - sample[0] < .6:
                seen, img = sample
                yield img

    try:
        for img in frames(8 if active else 6):
            h, w = img.shape[:2]
            ready = stable.add((w, h), seen)
            hits = hits + 1 if in_world(img, hud) else 0
            if ready and hits >= 2 and (not active or backend.current_foreground_hwnd() == hwnd):
                break
        else:
            if not stable.size:
                add("画面采集", False, f"{method} 未收到有效新帧，请恢复游戏窗口并检查权限")
                return rows
        ah, aw = content_view(img).crop(img).shape[:2]
        aspect = abs(aw / ah - 16 / 9) < .02
        detail = f"{w} × {h}" + (f" · 有效画面 {aw} × {ah}" if (aw, ah) != (w, h) else "")
        add("游戏窗口", aspect and ah >= 1080, detail + ("" if aspect and ah >= 1080 else " · 推荐 1920 × 1080 窗口模式"))
        ready = ready and not closed.is_set() and time.monotonic() - seen < .8
        add("画面采集", ready, method + (" · 连续 2 秒尺寸稳定" if ready else " · 画面中断或尺寸变化，请停止调整窗口"))
        add("游戏主界面", hits >= 2, ("队伍与小地图朝向可见" if hits >= 2 else "请进入野外，关闭菜单并显示队伍和小地图"))
        if not ready or hits < 2:
            return rows
        kb_ok, kb_detail = _check_keybinds(content_view(img).crop(img))
        add("是否改键检测", kb_ok, kb_detail)
        locator = LocatorService(maps_dir=ROOT / "engine" / "maps_cache")
        region = None
        for img in frames(5):
            image = content_view(img).crop(img)
            fix = locator.locate(image)
            if fix and fix.confidence >= .45 and in_world(img, hud):
                region = fix.region
                break
        add("小地图定位", bool(region), region or "未确认位置，请恢复默认小地图缩放后重试")
        if not active or not region or access is False:
            return rows
        bigmap = BigMapLocator()
        def foreground():
            return backend.current_foreground_hwnd() == hwnd and not any(
                user.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 77, 91, 92))
        for img in frames(1):
            if foreground() and img.shape[:2] == (h, w) and in_world(img, hud):
                backend.tap_key("M", hold=.08)
                break
        else:
            add("按键响应", False, "未发键，请切回游戏前台并松开快捷键")
            return rows
        for img in frames(6):
            if not foreground() or img.shape[:2] != (h, w):
                break
            viewport = bigmap.identify(content_view(img).crop(img), [region])
            if viewport and viewport.region == region and foreground() and time.monotonic() - seen < 1:
                add("M 键与大地图", True, f"已识别 {region} 地图")
                backend.tap_key("M", hold=.08)
                for img in frames(4):
                    if img.shape[:2] == (h, w) and in_world(img, hud):
                        add("返回主界面", True, "已确认地图关闭")
                        return rows
                add("返回主界面", False, "未确认返回，请检查游戏画面")
                return rows
        add("M 键与大地图", False, "未确认地图，请检查前台、M 键绑定和地图缩放，若已打开请手动关闭")
        return rows
    finally:
        if active:
            backend.keyguard.release_all()
        control.stop()
        if locator:
            locator.close()


if __name__ == "__main__":
    print(json.dumps(check(int(sys.argv[1]), sys.argv[2] == "active")))
