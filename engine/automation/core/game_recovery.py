"""Automatic frozen-game recovery: detect dead/frozen loading client, restart game,
hot-rebind CaptureHub + InputBackend to the new HWND, click through title/login/popups
back into the overworld, and let the running task resume seamlessly from its checkpoint.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable

from ..perception.combat_hud import CombatHud
from ..perception.popup_guard import try_dismiss_popup_on_bus
from ..runner_support import find_game_window

ALLOWED_GAME_EXES: tuple[str, ...] = (
    "azurpromilia.exe",
    "azurpromiliajp.exe",
    "azurpromiliatw.exe",
    "azurpromilia_win64.exe",
    "azurpromilia-win64-shipping.exe",
)

_ENTER_BUTTON_KEYWORDS: tuple[str, ...] = (
    "进入游戏",
    "开始游戏",
    "重新连接",
    "重新登录",
    "重连",
    "重试",
    "登录",
    "确认",
    "确定",
    "我知道了",
    "同意",
    "接受",
    "继续",
)

_CLICK_ANYWHERE_KEYWORDS: tuple[str, ...] = (
    "点击进入",
    "点击任意",
    "点击屏幕",
    "点击空白",
    "轻触进入",
    "轻触屏幕",
    "轻触开始",
    "进入星原",
    "pressany",
    "clicktostart",
    "taptoenter",
)

_DANGEROUS_CLICK_WORDS: tuple[str, ...] = (
    "退出",
    "注销",
    "切换账号",
    "切换帐号",
    "取消",
    "删除",
    "重置",
    "购买",
    "充值",
    "卸载",
    "修复客户端",
)

_STANDARD_GAME_PATHS: tuple[str, ...] = (
    r"E:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
    r"D:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
    r"C:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
    r"F:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
    r"G:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
)


@dataclass(frozen=True)
class GameRecoveryResult:
    ok: bool
    reason: str
    new_hwnd: int | None = None
    exe_path: str | None = None
    restarts: int = 0
    elapsed_sec: float = 0.0


def _is_allowed_game_exe(path_str: str | None) -> bool:
    if not path_str:
        return False
    return Path(path_str).name.lower() in ALLOWED_GAME_EXES


def resolve_game_process_info(hwnd: int | None) -> tuple[int | None, str | None]:
    """Return (pid, exe_path) for a Windows HWND if it belongs to an allowed AzurPromilia exe."""
    if sys.platform != "win32" or not hwnd:
        return None, None
    try:
        import ctypes as ct
        from ctypes import wintypes as wt

        user32 = ct.WinDLL("user32", use_last_error=True)
        kernel32 = ct.WinDLL("kernel32", use_last_error=True)
        user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
        user32.GetWindowThreadProcessId.restype = wt.DWORD
        kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
        kernel32.OpenProcess.restype = wt.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
        kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
        kernel32.CloseHandle.argtypes = (wt.HANDLE,)
        kernel32.CloseHandle.restype = wt.BOOL

        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(int(hwnd), ct.byref(pid))
        if not pid.value:
            return None, None
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return int(pid.value), None
        try:
            buf = ct.create_unicode_buffer(1024)
            size = wt.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
                exe = str(buf.value or "").strip()
                if _is_allowed_game_exe(exe):
                    return int(pid.value), exe
                return None, None
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        pass
    return None, None


def _resolve_direct_game_exe_from_custom(raw_path: str | None) -> str | None:
    """Resolve AzurPromilia.exe from APtools's configured customLauncherPath (file or install dir)."""
    if not raw_path:
        return None
    cleaned = str(raw_path).strip().strip('"')
    if not cleaned or "://" in cleaned:
        return None
    p = Path(cleaned)
    if p.is_file() and _is_allowed_game_exe(str(p)):
        return str(p)
    roots = [p] if p.is_dir() else [p.parent]
    if p.parent.parent != p.parent:
        roots.append(p.parent.parent)
    for root in roots:
        for exe_name in ("AzurPromilia.exe", "AzurPromiliaJP.exe", "AzurPromiliaTW.exe"):
            for rel in (Path(exe_name), Path("Game") / exe_name, Path("AzurPromilia") / exe_name):
                cand = root / rel
                if cand.is_file() and _is_allowed_game_exe(str(cand)):
                    return str(cand)
    return None


def find_fallback_game_exe(db_path: Path | str | None = None) -> str | None:
    """Locate AzurPromilia.exe via APtools settings (same target as '启动游戏'), DirectX GPU registry, or standard paths."""
    candidates_db: list[Path] = []
    if db_path:
        candidates_db.append(Path(db_path))
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates_db.append(Path(appdata) / "com.aptools.desktop" / "aptools.db")
    for db_file in candidates_db:
        if not db_file.is_file():
            continue
        try:
            import json
            import sqlite3
            with sqlite3.connect(str(db_file), timeout=1.5) as conn:
                row = conn.execute("SELECT value_json FROM kv_settings WHERE key = 'app_settings'").fetchone()
                if row and row[0]:
                    cfg = json.loads(row[0])
                    resolved = _resolve_direct_game_exe_from_custom(cfg.get("customLauncherPath"))
                    if resolved:
                        return resolved
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\DirectX\UserGpuPreferences") as key:
                idx = 0
                while True:
                    try:
                        name, _val, _typ = winreg.EnumValue(key, idx)
                    except OSError:
                        break
                    idx += 1
                    if _is_allowed_game_exe(name) and os.path.isfile(name):
                        return name
        except Exception:
            pass
    for candidate in _STANDARD_GAME_PATHS:
        if os.path.isfile(candidate):
            return candidate
    return None


def _is_window_alive_and_sized(hwnd: int | None) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes as ct
        from ctypes import wintypes as wt

        user32 = ct.WinDLL("user32", use_last_error=True)
        if not user32.IsWindow(int(hwnd)) or not user32.IsWindowVisible(int(hwnd)):
            return False
        rect = wt.RECT()
        if not user32.GetClientRect(int(hwnd), ct.byref(rect)):
            return False
        return int(rect.right) >= 640 and int(rect.bottom) >= 360
    except Exception:
        return False


def terminate_game_process(pid: int | None, exe_name: str | None = None) -> bool:
    """Force-terminate a frozen AzurPromilia process (never touches non-game processes)."""
    if sys.platform != "win32":
        return False
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if pid and int(pid) > 0:
            res = subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                capture_output=True,
                timeout=12,
                creationflags=creationflags,
            )
            return res.returncode in (0, 128)
        if exe_name and exe_name.lower() in ALLOWED_GAME_EXES:
            res = subprocess.run(
                ["taskkill", "/IM", exe_name, "/T", "/F"],
                capture_output=True,
                timeout=12,
                creationflags=creationflags,
            )
            return res.returncode in (0, 128)
    except Exception:
        return False
    return False


def launch_game_process(exe_path: str) -> bool:
    """Launch AzurPromilia.exe inside the current desktop / child session."""
    if not _is_allowed_game_exe(exe_path) or not os.path.isfile(exe_path):
        return False
    try:
        exe = Path(exe_path)
        subprocess.Popen(
            [str(exe)],
            cwd=str(exe.parent),
            close_fds=True,
        )
        return True
    except Exception:
        return False


class GameRecoveryController:
    """Bounded, safety-checked controller for restarting a truly frozen game client."""

    def __init__(
        self,
        *,
        hub: Any,
        backend: Any,
        locator: Any = None,
        ocr: Any = None,
        hud: CombatHud | None = None,
        interrupts: Any = None,
        session: Any = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        max_restarts: int = 3,
        cooldown_sec: float = 120.0,
        window_wait_sec: float = 90.0,
        enter_world_timeout_sec: float = 150.0,
        # Injectable hooks for deterministic offline tests
        process_resolver: Callable[[int | None], tuple[int | None, str | None]] | None = None,
        fallback_exe_finder: Callable[[], str | None] | None = None,
        terminator: Callable[[int | None, str | None], bool] | None = None,
        launcher: Callable[[str], bool] | None = None,
        window_finder: Callable[[], int | None] | None = None,
        window_ready_check: Callable[[int | None], bool] | None = None,
    ):
        self.hub = hub
        self.backend = backend
        self.locator = locator
        self.ocr = ocr
        self.hud = hud or CombatHud(clock=clock)
        self.interrupts = interrupts
        self.session = session
        self.clock = clock
        self.sleep = sleep
        self.on_event = on_event
        self.max_restarts = max(0, int(max_restarts))
        self.cooldown_sec = max(0.0, float(cooldown_sec))
        self.window_wait_sec = max(5.0, float(window_wait_sec))
        self.enter_world_timeout_sec = max(10.0, float(enter_world_timeout_sec))

        self._resolve_proc = process_resolver or resolve_game_process_info
        self._find_fallback_exe = fallback_exe_finder or find_fallback_game_exe
        self._terminate = terminator or terminate_game_process
        self._launch = launcher or launch_game_process
        self._find_window = window_finder or find_game_window
        self._window_ready = window_ready_check or _is_window_alive_and_sized

        self.restart_count = 0
        self.last_restart_at = float("-inf")
        self._cached_exe_path: str | None = None

    def _emit(self, stage: str, message: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(stage, {"message": message, "stage": stage, **fields})
            except Exception:
                pass

    def _is_aborted(self) -> bool:
        if self.interrupts is not None and self.interrupts.triggering_now() is not None:
            return True
        if self.session is not None and getattr(self.session, "cancelled", False):
            return True
        return False

    def _current_hwnd(self) -> int | None:
        hwnd = getattr(self.backend, "_target_hwnd", None)
        if not hwnd:
            hwnd = getattr(getattr(self.hub, "source", None), "hwnd", None)
        if not hwnd:
            hwnd = getattr(getattr(self.hub, "cap", None), "hwnd", None)
        return int(hwnd) if hwnd else None

    def can_restart(self) -> tuple[bool, str]:
        if getattr(self.backend, "cloud_surface", False) is True:
            return False, "cloud_mode_unsupported"
        if self.max_restarts <= 0 or self.restart_count >= self.max_restarts:
            return False, "restart_budget_exhausted"
        now = self.clock()
        if (now - self.last_restart_at) < self.cooldown_sec:
            return False, "restart_cooldown"
        return True, "ok"

    def _is_overworld_ready(self, img: Any) -> bool:
        if img is None or getattr(img, "size", 0) == 0:
            return False
        try:
            if self.hud.is_loading_or_transition(img):
                return False
        except Exception:
            pass
        try:
            party = self.hud.detect_party_slots(img)
            if party and party.get("alive_slots_raw"):
                return True
        except Exception:
            pass
        if self.locator is not None and hasattr(self.locator, "locate"):
            try:
                fix = self.locator.locate(img)
                if fix is not None and float(getattr(fix, "confidence", 0.0) or 0.0) >= 0.45:
                    return True
            except Exception:
                pass
        return False

    def _find_title_click(self, img: Any) -> tuple[str, tuple[float, float]] | None:
        """Scan title/login/reconnect screen via OCR for safe enter-game or confirm buttons."""
        if self.ocr is None or img is None or getattr(img, "ndim", 0) < 3:
            return None
        h, w = img.shape[:2]
        if min(h, w) < 120:
            return None
        try:
            res = self.ocr.recognize_region(img, (0.12, 0.25, 0.88, 0.96), scale=1.0 if w >= 1280 else 1.2)
            lines = getattr(res, "lines", None) or []
        except Exception:
            return None
        for ln in lines:
            score = float(ln.get("score", 0.0))
            if score < 0.52:
                continue
            raw = str(ln.get("text", "") or "").strip()
            compact = "".join(raw.split())
            if not compact or any(bad in compact for bad in _DANGEROUS_CLICK_WORDS):
                continue
            low = compact.lower()
            cx = max(0.05, min(0.95, (float(ln.get("x", 0.0)) + float(ln.get("w", 0.0)) * 0.5) / max(1, w)))
            cy = max(0.05, min(0.95, (float(ln.get("y", 0.0)) + float(ln.get("h", 0.0)) * 0.5) / max(1, h)))
            for kw in _ENTER_BUTTON_KEYWORDS:
                if compact == kw or (kw in compact and len(compact) <= len(kw) + 4):
                    return kw, (cx, cy)
            for kw in _CLICK_ANYWHERE_KEYWORDS:
                if kw in low or kw in compact:
                    return kw, (0.50, 0.72)
        return None

    def _enter_world_loop(self, timeout_sec: float) -> bool:
        """Wait for game boot, click through title/login/popups, and confirm 2 overworld frames."""
        started = self.clock()
        deadline = started + max(10.0, float(timeout_sec))
        overworld_streak = 0
        last_seq = int(getattr(self.hub, "last_seq", 0) or 0)
        last_action_at = started - 2.0
        non_loading_since: float | None = None
        last_progress_log = started
        click_fn = getattr(self.backend, "click_normalized", None)

        while self.clock() < deadline:
            if self._is_aborted():
                return False
            now = self.clock()
            frame = None
            if hasattr(self.hub, "wait_next"):
                frame = self.hub.wait_next(last_seq, timeout=0.4)
            if frame is None and hasattr(self.hub, "latest"):
                frame = self.hub.latest()
            if frame is None:
                self.sleep(0.25)
                continue
            seq = int(getattr(frame, "seq", 0) or 0)
            if seq <= last_seq:
                self.sleep(0.20)
                continue
            last_seq = seq
            img = getattr(frame, "image", None)
            if img is None:
                continue

            if self._is_overworld_ready(img):
                overworld_streak += 1
                non_loading_since = None
                if overworld_streak >= 2:
                    return True
                self.sleep(0.25)
                continue
            overworld_streak = 0

            is_loading = False
            try:
                is_loading = self.hud.is_loading_or_transition(img)
            except Exception:
                is_loading = False
            if is_loading:
                non_loading_since = None
                if now - last_progress_log >= 15.0:
                    last_progress_log = now
                    self._emit(
                        "boot_loading",
                        f"游戏重启后正在加载中（已等待 {now - started:.0f}s）...",
                        elapsedSec=round(now - started, 1),
                    )
                self.sleep(0.35)
                continue

            if non_loading_since is None:
                non_loading_since = now

            if now - last_action_at >= 2.0:
                # 1) Try standard modal/monthly-card/reconnect popup dismisser first
                try:
                    pop = try_dismiss_popup_on_bus(
                        bus=self.hub,
                        backend=self.backend,
                        clock=self.clock,
                        sleep=self.sleep,
                        stop_check=self._is_aborted,
                        report=lambda msg, fields: self._emit("boot_popup", msg, **fields),
                        ocr=self.ocr,
                        initial_image=img,
                    )
                    if pop.dismissed:
                        last_action_at = self.clock()
                        non_loading_since = None
                        continue
                except Exception:
                    pass

                # 2) Look for title/login "进入游戏 / 开始游戏 / 点击进入" prompts
                hit = self._find_title_click(img)
                if hit is not None and callable(click_fn):
                    label, (nx, ny) = hit
                    self._emit(
                        "boot_click",
                        f"重启后识别到「{label}」，自动点击进入大世界",
                        label=label,
                        x=round(nx, 3),
                        y=round(ny, 3),
                    )
                    try:
                        if hasattr(self.backend, "reactivate_window"):
                            self.backend.reactivate_window()
                        click_fn(nx, ny, button="left", hold=0.06)
                    except Exception:
                        pass
                    last_action_at = self.clock()
                    non_loading_since = None
                    self.sleep(1.0)
                    continue

                # 3) Static title/splash screen fallback: gentle click in safe lower-center every 10s
                if (now - non_loading_since) >= 10.0 and (now - last_action_at) >= 10.0 and callable(click_fn):
                    self._emit(
                        "boot_splash_tap",
                        "游戏重启后停在登录/标题画面，尝试轻点屏幕进入游戏",
                        elapsedSec=round(now - started, 1),
                    )
                    try:
                        if hasattr(self.backend, "reactivate_window"):
                            self.backend.reactivate_window()
                        click_fn(0.50, 0.72, button="left", hold=0.06)
                    except Exception:
                        pass
                    last_action_at = self.clock()
                    self.sleep(1.0)
                    continue

            self.sleep(0.30)
        return False

    def restart_and_enter_world(self, *, reason: str = "loading_frozen") -> GameRecoveryResult:
        """Kill frozen AzurPromilia client, relaunch, rebind capture/input, and re-enter overworld."""
        started = self.clock()
        allowed, why = self.can_restart()
        if not allowed:
            self._emit("restart_skipped", f"跳过自动重启游戏（{why}）", reason=why, restarts=self.restart_count)
            return GameRecoveryResult(False, why, restarts=self.restart_count)
        if self._is_aborted():
            return GameRecoveryResult(False, "aborted", restarts=self.restart_count)

        try:
            self.backend.emergency_stop()
        except Exception:
            pass

        old_hwnd = self._current_hwnd()
        pid, exe_path = self._resolve_proc(old_hwnd)
        if exe_path:
            self._cached_exe_path = exe_path
        else:
            exe_path = self._cached_exe_path or self._find_fallback_exe()

        if not exe_path or not _is_allowed_game_exe(exe_path):
            self._emit(
                "restart_failed",
                "未定位到 AzurPromilia.exe 路径，无法自动重启游戏",
                reason="game_exe_not_found",
            )
            return GameRecoveryResult(False, "game_exe_not_found", restarts=self.restart_count)

        self.restart_count += 1
        self.last_restart_at = self.clock()
        exe_name = Path(exe_path).name
        self._emit(
            "restart_start",
            f"检测到游戏卡死（{reason}），正在执行第 {self.restart_count}/{self.max_restarts} 次自动重启游戏...",
            reason=reason,
            pid=pid,
            exePath=exe_path,
            attempt=self.restart_count,
            maxRestarts=self.max_restarts,
        )

        # 1. Kill frozen client and wait for old window to close cleanly
        self._terminate(pid, exe_name)
        close_deadline = self.clock() + 8.0
        while self.clock() < close_deadline:
            if self._is_aborted():
                return GameRecoveryResult(False, "aborted", exe_path=exe_path, restarts=self.restart_count)
            if not old_hwnd or not self._window_ready(old_hwnd):
                break
            self.sleep(0.4)
        self.sleep(1.5)

        # 2. Relaunch game inside the same desktop / child session
        if not self._launch(exe_path):
            self._emit("restart_failed", f"启动游戏客户端失败：{exe_path}", reason="launch_failed", exePath=exe_path)
            return GameRecoveryResult(
                False, "launch_failed", exe_path=exe_path, restarts=self.restart_count,
                elapsed_sec=round(self.clock() - started, 2),
            )

        # 3. Wait for the new game window HWND to appear and be ready
        new_hwnd: int | None = None
        win_deadline = self.clock() + self.window_wait_sec
        while self.clock() < win_deadline:
            if self._is_aborted():
                return GameRecoveryResult(False, "aborted", exe_path=exe_path, restarts=self.restart_count)
            cand = self._find_window()
            if cand and int(cand) != int(old_hwnd or 0) and self._window_ready(int(cand)):
                new_hwnd = int(cand)
                break
            self.sleep(1.0)

        if not new_hwnd:
            self._emit("restart_failed", "重启游戏后等待新窗口超时", reason="window_wait_timeout", exePath=exe_path)
            return GameRecoveryResult(
                False, "window_wait_timeout", exe_path=exe_path, restarts=self.restart_count,
                elapsed_sec=round(self.clock() - started, 2),
            )

        self.sleep(2.0)

        # 4. Hot-rebind CaptureHub + InputBackend + ExplorationSession to new_hwnd
        try:
            if hasattr(self.backend, "set_target_hwnd"):
                self.backend.set_target_hwnd(new_hwnd)
            if self.session is not None and hasattr(self.session, "hwnd"):
                try:
                    self.session.hwnd = new_hwnd
                except Exception:
                    pass
            if hasattr(self.hub, "rebind_hwnd"):
                self.hub.rebind_hwnd(new_hwnd)
            if hasattr(self.backend, "reactivate_window"):
                self.backend.reactivate_window()
        except Exception as exc:
            self._emit("restart_failed", f"重新绑定新游戏窗口失败：{exc}", reason="rebind_failed", newHwnd=new_hwnd)
            return GameRecoveryResult(
                False, "rebind_failed", new_hwnd=new_hwnd, exe_path=exe_path,
                restarts=self.restart_count, elapsed_sec=round(self.clock() - started, 2),
            )

        self._emit(
            "restart_rebound",
            f"已重新启动并绑定新游戏窗口（HWND={new_hwnd}），正在自动进入大世界...",
            newHwnd=new_hwnd,
        )

        # 5. Navigate title / login / popups into overworld
        entered = self._enter_world_loop(self.enter_world_timeout_sec)
        elapsed = round(self.clock() - started, 2)
        if not entered:
            self._emit(
                "restart_failed",
                f"游戏重启后未能自动进入大世界（耗时 {elapsed:.1f}s），任务暂停等待人工处理",
                reason="enter_world_timeout",
                newHwnd=new_hwnd,
                elapsedSec=elapsed,
            )
            return GameRecoveryResult(
                False, "enter_world_timeout", new_hwnd=new_hwnd, exe_path=exe_path,
                restarts=self.restart_count, elapsed_sec=elapsed,
            )

        self._emit(
            "restart_recovered",
            f"游戏已自动重启并重新进入大世界（耗时 {elapsed:.1f}s），继续恢复原任务！",
            newHwnd=new_hwnd,
            restarts=self.restart_count,
            elapsedSec=elapsed,
        )
        return GameRecoveryResult(
            True, "restarted_and_entered", new_hwnd=new_hwnd, exe_path=exe_path,
            restarts=self.restart_count, elapsed_sec=elapsed,
        )
