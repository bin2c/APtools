"""Mount / flight state machine with bounded retries and same-frame dismount cross-check.

All key presses flow through ``InputBackend``/KeyGuard. Every wait is bounded by a
deadline; an emergency interrupt releases everything immediately and stops the loop.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import time
from typing import Any, Callable

from .config_schema import default_store
from .frame_guard import validate_frame
from .interrupts import InterruptManager, InterruptPriority
from ..perception.mount_vision import MountSnapshot, MountVision


@dataclass
class ModeResult:
    ok: bool
    mode: str
    reason: str = "ok"
    attempts: int = 0
    state: str = "unknown"


class _MountAborted(Exception):
    def __init__(self, priority: InterruptPriority, name: str):
        super().__init__(name)
        self.priority = priority
        self.name = name


class MountController:
    def __init__(
        self,
        hub: Any,
        backend: Any,
        *,
        interrupts: InterruptManager | None = None,
        nav_config: dict | None = None,
        vision: MountVision | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        on_event: Callable[[str, dict], None] | None = None,
    ):
        nav = nav_config or default_store().load("navigation")
        cfg = nav.get("mount", {})
        self.hub = hub
        self.backend = backend
        self.interrupts = interrupts or InterruptManager(clock=clock)
        self.clock = clock
        self.sleep = sleep
        self.on_event = on_event
        self.vision = vision or MountVision(nav)
        self.toggle_key = str(cfg.get("key", "T"))
        self.ascend_key = str(cfg.get("ascend_key", "SPACE"))
        self.descend_key = str(cfg.get("descend_key", "CTRL"))
        self.key_hold_sec = float(cfg.get("key_hold_sec", 0.06))
        self.ascend_hold_sec = float(cfg.get("ascend_hold_sec", 0.55))
        self.descend_hold_sec = float(cfg.get("descend_hold_sec", 0.55))
        self.state_timeout = float(cfg.get("state_timeout_sec", 2.5))
        self.retries = max(1, int(cfg.get("retries", 3)))
        self.poll_sec = float(cfg.get("poll_sec", 0.08))
        self.settle_sec = float(cfg.get("settle_sec", 0.25))
        self._last_seq = -1
        self.last_snapshot: MountSnapshot | None = None
        self.frame_hook: Callable[[Any], None] | None = None

    def _emit(self, event: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(event, fields)
            except Exception:
                pass

    def _check_abort(self) -> None:
        request = self.interrupts.triggering_now()
        if request is not None:
            raise _MountAborted(request.priority, request.name)

    def _sleep(self, seconds: float) -> None:
        deadline = self.clock() + max(0.0, float(seconds))
        while True:
            self._check_abort()
            remaining = deadline - self.clock()
            if remaining <= 0:
                return
            self.sleep(min(0.03, remaining))

    def _next_snapshot(self, wait: float = 0.05) -> MountSnapshot | None:
        self._check_abort()
        started = self.clock()
        frame = self.hub.latest()
        if frame is None or frame.seq <= self._last_seq:
            frame = self.hub.wait_next(self._last_seq, timeout=max(0.005, wait))
        if frame is None or frame.seq <= self._last_seq:
            self.sleep(min(0.01, max(0.001, wait)))
            return None
        self._last_seq = frame.seq
        if not validate_frame(frame, self.clock())[0]:
            self.sleep(min(.01, max(.001, wait)))
            return None
        snapshot = self.vision.detect(frame.image)
        self._check_abort()
        if not validate_frame(frame, self.clock())[0]:
            return None
        self.last_snapshot = snapshot
        if self.frame_hook is not None:
            try:
                self.frame_hook(frame)
            except Exception:
                pass
            self._check_abort()
        if self.clock() - started < 0.002:
            # Scripted/offline hubs return frames instantly; pace polling on the task clock.
            self.sleep(min(0.01, max(0.001, wait)))
        return snapshot

    def current_snapshot(self) -> MountSnapshot | None:
        deadline = self.clock() + self.state_timeout
        while self.clock() < deadline:
            snapshot = self._next_snapshot(min(0.05, max(0.005, deadline - self.clock())))
            if snapshot is not None:
                return snapshot
        return None

    def _flight_snapshot(self) -> MountSnapshot | None:
        snap = self.current_snapshot()
        if snap is None or snap.state != "unknown" or snap.combat_screen:
            return snap
        # A bright background can lift both shortcut strips above their normal limits.
        r = getattr(self.vision, "last_ratios", {}) or {}
        if (0.30 < r.get("fly", 0) <= 0.45 and 0.15 < r.get("exit", 0) <= 0.40
                and r.get("walk", 1) < 0.015 and r.get("gmount", 0) >= 0.015):
            return replace(snap, state="fly", flying_hint=True)
        return snap

    def _walk_snapshot(self) -> MountSnapshot | None:
        snap = self.current_snapshot()
        if snap is None or snap.state != "unknown" or snap.flying_hint or snap.mounted_hint:
            return snap
        # Bright grass/terrain or post-combat dimmed skill bar can push walk_ratio outside
        # [0.015, 0.15] while exit_text is completely absent (< 0.015) and fly_ratio is low,
        # confirming the player is on foot (not mounted/flying).
        r = getattr(self.vision, "last_ratios", {}) or {}
        if (r and r.get("exit", 1.0) < 0.015 and r.get("fly", 1.0) < 0.25
                and (r.get("walk", 0.0) >= 0.015 or r.get("gmount", 0.0) >= 0.015)):
            return replace(snap, state="walk", walk_attack_icon=True, walk_confirmed=True)
        return snap

    def _accepted(self, target: str, snapshot: MountSnapshot) -> bool:
        if target == "walk":
            return MountVision.walk_confirmed(snapshot)
        if target == "mount":
            return bool(snapshot.mounted_hint and not snapshot.flying_hint) or snapshot.state == "mount"
        if target == "fly":
            return bool(snapshot.flying_hint) or snapshot.state == "fly"
        return False

    def _hold_key(self, key: str, duration: float) -> None:
        self.backend.key_down(key)
        try:
            self._sleep(duration)
        finally:
            try:
                self.backend.key_up(key)
            except Exception:
                pass

    def _act(self, target: str, snapshot: MountSnapshot) -> str:
        if target == "walk":
            if snapshot.state == "unknown":
                # Never blindly press T when HUD state is unknown — pressing T while on foot summons a mount.
                self._emit("mount_action", action="wait_for_walk_hud", state=snapshot.state)
                return "wait_for_hud"
            confirm = self._walk_snapshot()
            if confirm is not None and confirm.state not in ("mount", "fly"):
                self._emit("mount_action", action="wait_for_walk_hud", state=confirm.state)
                return "wait_for_hud"
            self._emit("mount_action", action="dismount_key", state=snapshot.state)
            self.backend.tap_key(self.toggle_key, hold=self.key_hold_sec)
            return "tap_toggle"
        if target == "mount":
            if snapshot.flying_hint or snapshot.state == "fly":
                self._emit("mount_action", action="descend", state=snapshot.state)
                self._hold_key(self.descend_key, self.descend_hold_sec)
                return "descend"
            self._emit("mount_action", action="mount_key", state=snapshot.state)
            self.backend.tap_key(self.toggle_key, hold=self.key_hold_sec)
            return "tap_toggle"
        # Observe the outcome of the mount key before using a jump on a grounded mount.
        # T is a toggle and can dismount a player already airborne.
        if snapshot.state == "walk" and not self._tried_mount:
            self._tried_mount = True
            self._emit("mount_action", action="summon_mount", state=snapshot.state)
            self.backend.tap_key(self.toggle_key, hold=self.key_hold_sec)
            return "tap_toggle"
        if snapshot.state not in ("walk", "mount"):
            # Bright background (e.g. sunlit tents/sand at tp_fls_07) can wash out all 4 HUD boxes
            # into state='unknown'; pan camera horizontally so darker terrain enters the corner.
            if snapshot.state == "unknown" and hasattr(self.backend, "move_rel"):
                try:
                    self.backend.move_rel(240, 0)
                except Exception:
                    pass
            self._emit("mount_action", action="wait_for_hud", state=snapshot.state)
            return "wait_for_hud"
        self._emit("mount_action", action="double_jump_fly", state=snapshot.state)
        self.backend.tap_key(self.ascend_key, hold=self.key_hold_sec)
        self._sleep(0.18)
        self.backend.tap_key(self.ascend_key, hold=self.key_hold_sec)
        if self.ascend_hold_sec > 0.0:
            self._sleep(0.10)
            self._hold_key(self.ascend_key, self.ascend_hold_sec)
        return "double_jump_fly"

    def ensure_mode(self, target: str, *, timeout_sec: float | None = None, retries: int | None = None) -> ModeResult:
        if target not in ("walk", "mount", "fly"):
            raise ValueError(f"未知目标状态: {target}")
        max_attempts = max(1, int(retries if retries is not None else self.retries))
        deadline = self.clock() + float(timeout_sec if timeout_sec is not None else (self.state_timeout * (max_attempts + 1) + self.ascend_hold_sec + 1.0))
        attempts = 0
        aborted = False
        last_state = "unknown"
        self._tried_mount = False
        try:
            read = (
                self._flight_snapshot
                if target == "fly"
                else (self._walk_snapshot if target == "walk" else self.current_snapshot)
            )
            initial = read()
            if initial is None:
                return ModeResult(False, target, "no_frame", 0, "unknown")
            last_state = initial.state
            if self._accepted(target, initial):
                if target == "fly":
                    confirm = read()
                    if confirm is not None and self._accepted(target, confirm):
                        last_state = confirm.state
                        self._emit("mount_ready", mode=target, state=last_state, attempts=0, initial=True)
                        return ModeResult(True, target, "already", 0, last_state)
                else:
                    self._emit("mount_ready", mode=target, state=last_state, attempts=0, initial=True)
                    return ModeResult(True, target, "already", 0, last_state)
            while attempts < max_attempts and self.clock() < deadline:
                self._check_abort()
                snapshot = read()
                if snapshot is None:
                    break
                last_state = snapshot.state
                if self._accepted(target, snapshot):
                    if target == "fly":
                        confirm = read()
                        if confirm is None or not self._accepted(target, confirm):
                            continue
                    self._emit("mount_ready", mode=target, state=last_state, attempts=attempts)
                    return ModeResult(True, target, "ok", attempts, last_state)
                started_state = snapshot.state
                attempts += 1
                try:
                    self._act(target, snapshot)
                except _MountAborted:
                    raise
                except Exception as exc:
                    last_state = "unknown"
                    self._emit("mount_error", mode=target, error=str(exc), attempts=attempts)
                    continue
                self._sleep(self.settle_sec)
                wait_until = min(deadline, self.clock() + self.state_timeout)
                while self.clock() < wait_until:
                    next_snapshot = self._next_snapshot(min(0.05, max(0.005, wait_until - self.clock())))
                    if next_snapshot is None:
                        continue
                    last_state = next_snapshot.state
                    if self._accepted(target, next_snapshot):
                        self._emit("mount_ready", mode=target, state=last_state, attempts=attempts)
                        return ModeResult(True, target, "ok", attempts, last_state)
                    if next_snapshot.state != started_state and next_snapshot.state != "unknown":
                        break  # progress: next attempt decides the next state-driven action immediately
            reason = "deadline" if self.clock() >= deadline else "timeout"
            ratios = getattr(self.vision, "last_ratios", {})
            self._emit("mount_failed", mode=target, state=last_state, attempts=attempts, reason=reason, ratios=ratios)
            return ModeResult(False, target, reason, attempts, last_state)
        except _MountAborted as exc:
            aborted = True
            reason = "emergency_stop" if exc.priority >= InterruptPriority.EMERGENCY_STOP else f"interrupted:{exc.name}"
            self._emit("mount_aborted", mode=target, reason=reason, state=last_state)
            return ModeResult(False, target, reason, attempts, last_state)
        finally:
            if aborted or not self.backend.keyguard.empty:
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
