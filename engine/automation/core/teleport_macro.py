"""Record and replay normalized in-game map-teleport macros (M -> drag/click -> teleport).

Uses read-only Win32 polling (`GetAsyncKeyState`, `GetCursorPos`, `ScreenToClient`)
during recording—no low-level hooks—and replays through the unified `InputBackend`.
"""

from __future__ import annotations

import math
import sys
import threading
import time
from typing import Any, Callable

from ..perception.bigmap_locator import BigMapLocator
from ..perception.combat_hud import CombatHud
from .interrupts import InterruptManager, InterruptPriority
from .map_teleport import TeleportOutcome

VK_LBUTTON = 0x01
VK_M = 0x4D
VK_ESC = 0x1B


def _client_norm_cursor(hwnd: int) -> tuple[float, float] | None:
    """Return cursor position normalized to [0, 1] inside hwnd's client rect, or None if outside."""
    if sys.platform != "win32" or not hwnd:
        return None
    import ctypes as ct
    from ctypes import wintypes as wt

    user32 = ct.windll.user32
    pt = wt.POINT()
    if not user32.GetCursorPos(ct.byref(pt)):
        return None
    if not user32.ScreenToClient(wt.HWND(int(hwnd)), ct.byref(pt)):
        return None
    rect = wt.RECT()
    if not user32.GetClientRect(wt.HWND(int(hwnd)), ct.byref(rect)):
        return None
    width = max(1, rect.right - rect.left)
    height = max(1, rect.bottom - rect.top)
    if not (0 <= pt.x <= width and 0 <= pt.y <= height):
        return None
    return round(pt.x / width, 4), round(pt.y / height, 4)


def _key_down(vk: int) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes as ct
    return bool(ct.windll.user32.GetAsyncKeyState(vk) & 0x8000)


def _is_game_foreground(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes as ct
    return int(ct.windll.user32.GetForegroundWindow()) == int(hwnd)


class TeleportMacroRecorder:
    """Polls user map-open / drag / click actions inside the game window."""

    def __init__(
        self,
        hwnd: int,
        *,
        on_step: Callable[[dict[str, Any]], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        poll_sec: float = 0.02,
    ):
        self.hwnd = int(hwnd) if hwnd else 0
        self.on_step = on_step
        self.clock = clock
        self.poll_sec = max(0.01, float(poll_sec))
        self._steps: list[dict[str, Any]] = []
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if self.active:
                raise RuntimeError("已在录制传送操作")
            self._steps = []
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="teleport-macro-rec", daemon=True)
            self._thread.start()

    def stop(self) -> list[dict[str, Any]]:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=1.5)
        with self._lock:
            self._thread = None
            return list(self._steps)

    def _push(self, step: dict[str, Any]) -> None:
        with self._lock:
            self._steps.append(step)
        if self.on_step is not None:
            try:
                self.on_step(step)
            except Exception:
                pass

    def _loop(self) -> None:
        prev_m = _key_down(VK_M)
        prev_lbtn = _key_down(VK_LBUTTON)
        down_pos: tuple[float, float] | None = None
        saw_map_open = False
        while not self._stop.wait(self.poll_sec):
            if not _is_game_foreground(self.hwnd):
                prev_m = _key_down(VK_M)
                prev_lbtn = _key_down(VK_LBUTTON)
                down_pos = None
                continue
            cur_m = _key_down(VK_M)
            if cur_m and not prev_m:
                saw_map_open = True
                self._push({"kind": "key", "key": "M", "waitSec": 0.9})
            prev_m = cur_m

            cur_lbtn = _key_down(VK_LBUTTON)
            if not saw_map_open:
                prev_lbtn = cur_lbtn
                down_pos = None
                continue
            if cur_lbtn and not prev_lbtn:
                down_pos = _client_norm_cursor(self.hwnd)
            elif not cur_lbtn and prev_lbtn and down_pos is not None:
                up_pos = _client_norm_cursor(self.hwnd)
                if up_pos is not None:
                    dist = math.hypot(up_pos[0] - down_pos[0], up_pos[1] - down_pos[1])
                    if dist >= 0.015:
                        self._push({
                            "kind": "drag",
                            "x1": down_pos[0], "y1": down_pos[1],
                            "x2": up_pos[0], "y2": up_pos[1],
                            "waitSec": 0.45,
                        })
                    else:
                        self._push({
                            "kind": "click",
                            "x": up_pos[0], "y": up_pos[1],
                            "waitSec": 0.85,
                        })
                down_pos = None
            prev_lbtn = cur_lbtn


def _sleep_checked(
    seconds: float,
    *,
    interrupts: InterruptManager | None,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> bool:
    deadline = clock() + max(0.0, float(seconds))
    while True:
        if interrupts is not None and interrupts.triggering_now() is not None:
            return False
        remaining = deadline - clock()
        if remaining <= 0:
            return True
        sleep(min(0.05, remaining))


def _norm_to_screen(hwnd: int, nx: float, ny: float) -> tuple[int, int] | None:
    if sys.platform != "win32" or not hwnd:
        return None
    import ctypes as ct
    from ctypes import wintypes as wt

    user32 = ct.windll.user32
    rect = wt.RECT()
    if not user32.GetClientRect(wt.HWND(int(hwnd)), ct.byref(rect)):
        return None
    pt = wt.POINT(
        int(round((rect.right - rect.left) * float(nx))),
        int(round((rect.bottom - rect.top) * float(ny))),
    )
    if not user32.ClientToScreen(wt.HWND(int(hwnd)), ct.byref(pt)):
        return None
    return int(pt.x), int(pt.y)


def _drag_norm(
    backend: Any,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    sleep: Callable[[float], None],
) -> None:
    hwnd = int(getattr(backend, "_target_hwnd", 0) or 0)
    p1 = _norm_to_screen(hwnd, x1, y1)
    p2 = _norm_to_screen(hwnd, x2, y2)
    if p1 is None or p2 is None:
        return
    backend.mouse_move_abs(p1[0], p1[1])
    sleep(0.04)
    backend.mouse_down("left")
    try:
        steps = 8
        for i in range(1, steps + 1):
            t = i / steps
            sx = int(round(p1[0] + (p2[0] - p1[0]) * t))
            sy = int(round(p1[1] + (p2[1] - p1[1]) * t))
            backend.mouse_move_abs(sx, sy)
            sleep(0.025)
    finally:
        backend.mouse_up("left")


def replay_teleport_steps(
    steps: list[dict[str, Any]],
    *,
    backend: Any,
    hub: Any | None = None,
    interrupts: InterruptManager | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> TeleportOutcome:
    """Replay recorded map-open / drag / click teleport steps and wait for loading."""
    if not steps:
        return TeleportOutcome(False, "no_steps", "recorded_macro")
    # Drop any stray focus-click/drag recorded before the first M (open map) key.
    first_m = next((i for i, s in enumerate(steps) if str(s.get("kind", "")) == "key" and str(s.get("key", "")).upper() == "M"), 0)
    effective_steps = steps[first_m:]
    hud = CombatHud(clock=clock)
    total = len(effective_steps)
    try:
        for idx, step in enumerate(effective_steps, start=1):
            if interrupts is not None and interrupts.triggering_now() is not None:
                return TeleportOutcome(False, "interrupted", "recorded_macro")
            kind = str(step.get("kind", ""))
            wait_sec = float(step.get("waitSec", 0.8))
            if on_event:
                on_event("macro_step", {"index": idx, "total": total, "kind": kind, **step})
            if kind == "key":
                key = str(step.get("key", "M")).upper()
                backend.tap_key(key, hold=0.06)
            elif kind == "click":
                backend.click_normalized(float(step["x"]), float(step["y"]))
            elif kind == "drag":
                _drag_norm(backend, float(step["x1"]), float(step["y1"]), float(step["x2"]), float(step["y2"]), sleep)
            if not _sleep_checked(wait_sec, interrupts=interrupts, clock=clock, sleep=sleep):
                return TeleportOutcome(False, "interrupted", "recorded_macro")
        # Wait for teleport loading screen to appear & clear (up to 12s), then settle.
        if hub is not None:
            deadline = clock() + 12.0
            saw_loading = False
            while clock() < deadline:
                if interrupts is not None and interrupts.triggering_now() is not None:
                    return TeleportOutcome(False, "interrupted", "recorded_macro")
                frame = hub.latest()
                if frame is not None:
                    is_loading = hud.is_loading_or_transition(frame.image)
                    if is_loading:
                        saw_loading = True
                    elif saw_loading:
                        break
                sleep(0.15)
        if not _sleep_checked(0.8, interrupts=interrupts, clock=clock, sleep=sleep):
            return TeleportOutcome(False, "interrupted", "recorded_macro")
        return TeleportOutcome(True, "ok", "recorded_macro")
    except Exception as exc:
        try:
            backend.emergency_stop()
        except Exception:
            pass
        return TeleportOutcome(False, f"macro_error:{exc}", "recorded_macro")


def locate_and_drag_beacon_on_bigmap(
    *,
    frame: Any,
    region: str,
    beacon: dict[str, Any],
    bigmap: BigMapLocator,
    backend: Any,
    next_frame: Callable[[], Any],
    sleep: Callable[[float], None],
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
    max_drags: int = 6,
) -> tuple[float, float] | None:
    """Register the live big-map frame against the 8192 overview and drag until `beacon` is clickable."""
    if frame is None or getattr(frame, "image", None) is None:
        return None
    bx = float(beacon.get("x", 0.0))
    by = float(beacon.get("y", 0.0))
    scale_hint: float | None = None
    cur_frame = frame
    for step in range(max_drags + 1):
        viewport = bigmap.locate_viewport(cur_frame.image, region, scale_hint=scale_hint)
        if viewport is None:
            # Allow tiles to settle and reacquire scale after dragging.
            for attempt in range(2):
                if on_event:
                    on_event("bigmap_retry", {"attempt": attempt+1, "beacon": beacon.get("name")})
                sleep(0.45)
                fresh = next_frame()
                if fresh is None:
                    continue
                cur_frame = fresh
                viewport = bigmap.locate_viewport(cur_frame.image, region, scale_hint=None)
                if viewport is not None:
                    break
            if viewport is None:
                return None
        scale_hint = viewport.scale
        nx, ny = viewport.world_to_screen(bx, by)
        if viewport.is_clickable(bx, by):
            if beacon.get("category") != "boss":
                nx, ny = bigmap.snap_to_beacon_icon(cur_frame.image, nx, ny)
            if on_event:
                on_event("bigmap_locked", {
                    "beacon": beacon.get("name"), "x": round(nx, 4), "y": round(ny, 4),
                    "score": viewport.score, "drags": step,
                })
            return nx, ny
        if step >= max_drags:
            break
        x1, y1, x2, y2 = viewport.drag_to_bring(bx, by)
        if on_event:
            on_event("bigmap_drag", {
                "beacon": beacon.get("name"), "step": step + 1,
                "from": [x1, y1], "to": [x2, y2], "score": viewport.score,
            })
        _drag_norm(backend, x1, y1, x2, y2, sleep)
        sleep(0.35)
        nxt = next_frame()
        if nxt is None:
            break
        cur_frame = nxt
    return None

