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
        self._selected_fly_slot: str | None = None

    # Radial mount wheel directions (长按 T 开启骑乘轮盘) around screen center (0.5, 0.5).
    WHEEL_SLOTS: dict[str, tuple[tuple[float, float], tuple[int, int]]] = {
        "up": ((0.50, 0.30), (0, -220)),
        "right": ((0.66, 0.50), (220, 0)),
        "down": ((0.50, 0.70), (0, 220)),
        "left": ((0.34, 0.50), (-220, 0)),
        "up_right": ((0.62, 0.35), (165, -165)),
        "down_right": ((0.62, 0.65), (165, 165)),
        "down_left": ((0.38, 0.65), (-165, 165)),
        "up_left": ((0.38, 0.35), (-165, -165)),
    }
    CARDINAL_WHEEL_SLOTS: tuple[str, ...] = ("up", "right", "down", "left")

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

    def _apply_walk_fallback(self, snap: MountSnapshot | None) -> MountSnapshot | None:
        if snap is None or snap.state != "unknown" or snap.flying_hint or snap.mounted_hint or getattr(snap, "flight_keycaps", False):
            return snap
        # Bright grass/terrain/fog or post-combat dimmed skill bar can push walk_ratio outside
        # [0.015, 0.15] (and bright mist can lift fly_ratio >= 0.25) while exit_text is completely
        # absent (< 0.015) and no Space+Ctrl flight keycaps exist, confirming the player is on foot.
        # NEVER treat gmount (mount-only icon!) alone as walking without exit < 0.015 + walk >= 0.009.
        r = getattr(self.vision, "last_ratios", {}) or {}
        if r and r.get("exit", 1.0) < 0.015 and r.get("walk", 0.0) >= 0.009:
            return replace(snap, state="walk", walk_attack_icon=True, walk_confirmed=True)
        return snap

    def _walk_snapshot(self) -> MountSnapshot | None:
        return self._apply_walk_fallback(self.current_snapshot())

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
            end = self.clock() + max(0.0, float(duration))
            touch = getattr(self.backend, "touch_lease", None)
            while True:
                remaining = end - self.clock()
                if remaining <= 0.0:
                    break
                if callable(touch):
                    try:
                        touch()
                    except Exception:
                        pass
                self._sleep(min(0.15, remaining))
        finally:
            try:
                self.backend.key_up(key)
            except Exception:
                pass

    def _act(self, target: str, snapshot: MountSnapshot) -> str:
        if target == "walk":
            if snapshot.state == "unknown":
                # Never blindly press T when HUD state is unknown — pressing T while on foot summons a mount.
                # Pan camera slightly so bright sky/mist rotates out from behind the right-side HUD boxes.
                if hasattr(self.backend, "move_rel"):
                    try:
                        self.backend.move_rel(220, 0)
                    except Exception:
                        pass
                self._emit("mount_action", action="wait_for_walk_hud", state=snapshot.state)
                return "wait_for_hud"
            confirm = self._walk_snapshot()
            if confirm is not None and confirm.state not in ("mount", "fly"):
                self._emit("mount_action", action="wait_for_walk_hud", state=confirm.state)
                return "wait_for_hud"
            # Come to a full stop before switching mount -> walk so the character never slides past target.
            self._release_motion_keys()
            self._sleep(0.35)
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
        if snapshot.state not in ("walk", "mount") and not (
            target == "fly" and snapshot.state == "fly" and not getattr(self, "_did_takeoff_jump", True)
        ):
            # Bright background (e.g. sunlit tents/sand at tp_fls_07) can wash out all 4 HUD boxes
            # into state='unknown'; pan camera horizontally so darker terrain enters the corner.
            if snapshot.state == "unknown" and hasattr(self.backend, "move_rel"):
                try:
                    self.backend.move_rel(240, 0)
                except Exception:
                    pass
            self._emit("mount_action", action="wait_for_hud", state=snapshot.state)
            return "wait_for_hud"
        self._did_takeoff_jump = True
        self._emit("mount_action", action="double_jump_fly", state=snapshot.state)
        self.backend.tap_key(self.ascend_key, hold=self.key_hold_sec)
        self._sleep(0.18)
        self.backend.tap_key(self.ascend_key, hold=self.key_hold_sec)
        if self.ascend_hold_sec > 0.0:
            self._sleep(0.10)
            self._hold_key(self.ascend_key, self.ascend_hold_sec)
        return "double_jump_fly"

    def _release_motion_keys(self) -> None:
        """Release directional/sprint/altitude keys so mount comes to a dead stop before dismount."""
        for k in ("W", "A", "S", "D", "SHIFT", self.ascend_key, self.descend_key):
            try:
                if hasattr(self.backend, "key_up"):
                    self.backend.key_up(k)
            except Exception:
                pass

    def finish_escape_flight(self) -> ModeResult:
        """Only for a confirmed temporary flight entered by the escape controller."""
        try:
            self._sleep(.25)
            before = [self.current_snapshot() for _ in range(2)]
            if any(s is None or s.state == "unknown" for s in before):
                return ModeResult(False, "walk", "escape_hud_unknown")
            # Sunlit terrain can show a false walk icon throughout flight.
            # Pair the confirmed takeoff with one explicit exit unless combat grounded us.
            if not all(s.state == "combat_grounded" for s in before):
                self._check_abort()
                self._emit("mount_action", action="dismount_key", state=before[-1].state,
                           message="飞行脱困结束，主动下坐骑")
                self.backend.tap_key(self.toggle_key, hold=self.key_hold_sec)
                self._sleep(max(.65, self.settle_sec))
            streak = 0
            for _ in range(8):
                snap = self.current_snapshot()
                if snap is None:
                    break
                if snap.state in ("mount", "fly"):
                    # Interrupted toggle or already dismounted before the key.
                    check = self.current_snapshot()
                    if check and check.state in ("mount", "fly"):
                        result = self.ensure_mode("walk", retries=1)
                        if not result.ok:
                            return result
                    streak = 0
                elif snap.state in ("walk", "combat_grounded") and not snap.mounted_hint and not snap.flying_hint:
                    streak += 1
                    if streak >= 3:
                        return ModeResult(True, "walk", "escape_ground_verified", 1, snap.state)
                else:
                    streak = 0
                self._sleep(.12)
            return ModeResult(False, "walk", "escape_ground_unverified")
        except _MountAborted:
            return ModeResult(False, "walk", "interrupted")

    def ensure_mode(
        self,
        target: str,
        *,
        timeout_sec: float | None = None,
        retries: int | None = None,
        from_fly: bool = False,
    ) -> ModeResult:
        if target not in ("walk", "mount", "fly"):
            raise ValueError(f"未知目标状态: {target}")
        max_attempts = max(1, int(retries if retries is not None else self.retries))
        deadline = self.clock() + float(timeout_sec if timeout_sec is not None else (self.state_timeout * (max_attempts + 1) + self.ascend_hold_sec + 1.0))
        attempts = 0
        aborted = False
        last_state = "unknown"
        self._tried_mount = False
        self._did_takeoff_jump = False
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
            started_from_walk = initial.state == "walk"
            if target == "walk" and from_fly and initial.state != "combat_grounded":
                # Sunlit terrain/stone/waterfall arenas (e.g. 利牙虎 / 蓝晶刺) can produce a false
                # `walk_attack_icon` while the character is still airborne on a flying mount.
                # Release all movement keys and wait 0.45s for full stationary hover before sending
                # one crisp dismount tap, then wait cleanly for vertical free-fall touchdown (up to 4.5s)
                # so the character drops straight down onto the target and never double-taps T mid-air.
                self._check_abort()
                self._release_motion_keys()
                self._sleep(0.45)
                attempts += 1
                self._emit("mount_action", action="dismount_from_fly", state=initial.state)
                self.backend.tap_key(self.toggle_key, hold=max(self.key_hold_sec, 0.08))
                self._sleep(max(self.settle_sec, 1.05))
                land_deadline = min(deadline, self.clock() + 4.5)
                walk_streak = 0
                for _ in range(30):
                    self._check_abort()
                    post_fly = read()
                    if post_fly is not None:
                        post_fly = self._apply_walk_fallback(post_fly) or post_fly
                        last_state = post_fly.state
                        if self._accepted("walk", post_fly) and not post_fly.flying_hint and not post_fly.mounted_hint:
                            walk_streak += 1
                            if walk_streak >= 2:
                                self._emit("mount_ready", mode=target, state=post_fly.state, attempts=attempts)
                                return ModeResult(True, target, "ok", attempts, post_fly.state)
                            continue
                        walk_streak = 0
                    if self.clock() >= land_deadline:
                        break
                    self._sleep(0.15)
            elif self._accepted(target, initial):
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
                        # When starting on foot and only T was tapped (no double-jump Space yet),
                        # always execute double-jump Space takeoff unless strict Space+Ctrl keycaps
                        # are already confirmed, so grounded mounts never skip takeoff on bright sky.
                        if started_from_walk and not self._did_takeoff_jump and not getattr(snapshot, "flight_keycaps", False):
                            pass
                        else:
                            confirm = read()
                            if confirm is None or not self._accepted(target, confirm):
                                continue
                            self._emit("mount_ready", mode=target, state=last_state, attempts=attempts)
                            return ModeResult(True, target, "ok", attempts, last_state)
                    else:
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
                settle = max(self.settle_sec, 0.85) if (target == "walk" and started_state == "fly") else self.settle_sec
                self._sleep(settle)
                wait_window = max(self.state_timeout, 1.4) if target == "walk" else self.state_timeout
                wait_until = min(deadline, self.clock() + wait_window)
                while self.clock() < wait_until:
                    next_snapshot = self._next_snapshot(min(0.05, max(0.005, wait_until - self.clock())))
                    if next_snapshot is None:
                        continue
                    if target == "walk":
                        next_snapshot = self._apply_walk_fallback(next_snapshot) or next_snapshot
                    last_state = next_snapshot.state
                    if self._accepted(target, next_snapshot):
                        # If we started on foot and ONLY pressed T (never double-jumped Space yet),
                        # do not accept an unconfirmed fly_box match (bright sky on a ground mount);
                        # advance immediately to double_jump_fly unless Space+Ctrl keycaps are verified.
                        if (
                            target == "fly"
                            and started_from_walk
                            and not self._did_takeoff_jump
                            and not getattr(next_snapshot, "flight_keycaps", False)
                        ):
                            break
                        self._emit("mount_ready", mode=target, state=last_state, attempts=attempts)
                        return ModeResult(True, target, "ok", attempts, last_state)
                    # Only break early for multi-step mount/fly transitions (walk -> mount -> fly).
                    # NEVER break early on fly -> mount while dismounting to walk, otherwise a
                    # second T tap fires mid-dismount and re-summons the mount!
                    if target != "walk" and next_snapshot.state != started_state and next_snapshot.state != "unknown":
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

    def select_wheel_slot(self, slot: str, *, hold_open_sec: float = 0.55) -> bool:
        """Open the radial mount wheel (长按 T), move cursor toward `slot`, and release T to equip."""
        key = str(slot or "").strip().lower()
        if key not in self.WHEEL_SLOTS:
            return False
        (nx, ny), (rdx, rdy) = self.WHEEL_SLOTS[key]
        self._check_abort()
        self._emit("mount_wheel_select", slot=key)
        try:
            self.backend.key_down(self.toggle_key)
            self._sleep(max(0.45, float(hold_open_sec)))
            moved = False
            point_fn = getattr(self.backend, "normalized_point", None)
            move_abs = getattr(self.backend, "mouse_move_abs", None)
            if callable(point_fn) and callable(move_abs):
                try:
                    px, py = point_fn(nx, ny)
                    move_abs(px, py)
                    moved = True
                except Exception:
                    moved = False
            if not moved and hasattr(self.backend, "move_rel"):
                self.backend.move_rel(rdx, rdy)
            self._sleep(0.14)
        finally:
            try:
                self.backend.key_up(self.toggle_key)
            except Exception:
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
        self._sleep(0.40)
        return True

    def ensure_flying_mount(
        self,
        *,
        policy: str = "auto_wheel",
        preferred_slot: str = "up",
    ) -> ModeResult:
        """Ensure the player is actively flying; optionally switch mount via long-press T wheel.

        Policies:
        - ``current``: only use the currently equipped mount (no wheel interaction).
        - ``slot``: proactively equip ``preferred_slot`` via the mount wheel once, then take off.
        - ``auto_wheel``: try the currently equipped mount first (zero overhead if already flying);
          if takeoff fails (e.g. ground mount equipped), probe radial wheel slots until one flies.
        """
        mode = str(policy or "auto_wheel").strip().lower()
        pref = str(preferred_slot or "up").strip().lower()
        if pref not in self.WHEEL_SLOTS:
            pref = "up"

        if mode == "current":
            return self.ensure_mode("fly")

        if mode == "slot":
            if self._selected_fly_slot != pref:
                if self.select_wheel_slot(pref):
                    res = self.ensure_mode("fly")
                    if res.ok:
                        self._selected_fly_slot = pref
                        self._emit("mount_wheel_selected", slot=pref, policy=mode)
                        return ModeResult(True, "fly", f"wheel:{pref}", res.attempts, res.state)
                    return res
            return self.ensure_mode("fly")

        # Default: auto_wheel -> try current mount first for instant zero-latency takeoff.
        first = self.ensure_mode("fly", retries=3)
        if first.ok:
            return first
        if str(first.reason or "").startswith(("emergency", "interrupted")):
            return first

        # Current mount could not take off (likely ground mount): probe mount wheel slots.
        candidates: list[str] = []
        for s in (self._selected_fly_slot, pref, *self.CARDINAL_WHEEL_SLOTS):
            if s and s in self.WHEEL_SLOTS and s not in candidates:
                candidates.append(s)

        for slot in candidates:
            self._check_abort()
            # Ensure we aren't stuck mid-ground-mount before opening the wheel cleanly.
            try:
                self.ensure_mode("walk", retries=1, timeout_sec=1.8)
            except Exception:
                pass
            if not self.select_wheel_slot(slot):
                continue
            res = self.ensure_mode("fly", retries=3)
            if res.ok:
                self._selected_fly_slot = slot
                self._emit("mount_wheel_selected", slot=slot, policy=mode)
                return ModeResult(True, "fly", f"wheel:{slot}", res.attempts, res.state)
            if str(res.reason or "").startswith(("emergency", "interrupted")):
                return res

        self._emit("mount_wheel_exhausted", tried=candidates)
        return ModeResult(False, "fly", "no_flying_mount_on_wheel", len(candidates), "unknown")
