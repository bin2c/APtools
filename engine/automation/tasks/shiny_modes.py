"""Dual-mode shiny segment controller: fast scan lap vs clear-mob scan-and-fight."""

from __future__ import annotations

from typing import Any

from ..core.contracts import wrap_deg
from ..core.sweep import SweepController
from ..core.turn_calibration import TurnCalibrationStore
from ..perception.heading import detect_camera_fan
from .route_context import RouteContext


class ShinyModeController:
    def __init__(self, task: Any):
        self.task = task
        cfg = task.shiny_cfg.get("scan", {})
        self.cfg = cfg
        self.use_sweep = bool(getattr(task, "control_v2", False))
        self.unchanged_epsilon = float(cfg.get("changed_epsilon_deg", 0.6))
        self.sweep: SweepController | None = None
        self._sweep_last_seq: int | None = None
        self._sweep_turn_sent_at: float = 0.0
        self._sweep_start_heading: float | None = None
        self._sweep_target: TurnAction | None = None
        self._sweep_observe_pending = False
        self._sweep_last_camera_heading: float | None = None
        self._sweep_last_obs_seq: int | None = None
        self._sweep_unresolved = False
        self._lock_requested_for_direction: int | None = None
        self._sweep_side_shifts = 0
        # OK-AP style 4-side clear-site state (used when fight_enabled=True).
        self._clear_mode = False
        self._clear_side = 0
        self._clear_total_sides = 4
        self._clear_first_heading: float | None = None
        self._clear_heading: float | None = None
        self._turn_cal = TurnCalibrationStore()
        self._clear_gain = self._turn_cal.load(90.0 / 1170.0)
        self._clear_fought_side = False
        self._clear_followup_done = False
        self._clear_last_dx = 0
        self._clear_prev_heading: float | None = None
        self._clear_resets = 0
        self.turn_dx = int(cfg.get("turn_mouse_dx", 260))
        self.settle = float(cfg.get("settle_sec", 0.35))
        self.lock_key = str(cfg.get("lock_key", "middle"))
        self.lock_hold = float(((getattr(task, "boss_cfg", None) or {}).get("engage", {}) or {}).get("lock_click_hold_sec", 0.04))
        self.fight_timeout = float(cfg.get("fight_timeout_sec", 45.0))
        self.lock_settle = float(cfg.get("lock_settle_sec", 0.35))
        self.lock_lost_confirm = float(cfg.get("lock_lost_confirm_sec", 1.5))
        self.fight_interval = float(cfg.get("fight_action_interval_sec", 0.35))
        self.phase = "idle"
        self.fight_enabled = False
        self.dirs_left = 0
        self.next_at = 0.0
        self.fight_started = 0.0
        self.fight_lost_since: float | None = None
        self.next_fight_at = 0.0
        self.fight_actions = 0
        self.action_count = 0
        self.combo = 0
        self._clear_followups = 0
        self.mob_combat: Any | None = getattr(task, "mob_combat", None)

    def _emit(self, event: str, **fields: Any) -> None:
        self.task._emit(event, **fields)

    def _safe_rel(self, dx: int) -> None:
        try:
            self.task.backend.move_rel(dx, 0)
        except Exception:
            self.task.backend.keyguard.release_all()

    def _safe_key(self, key: str, hold: float = 0.05) -> None:
        try:
            self.task.backend.tap_key(key, hold=hold)
        except Exception:
            self.task.backend.keyguard.release_all()

    def _safe_click(self, button: str, hold: float = 0.05) -> None:
        try:
            self.task.backend.click(button, hold=hold)
        except Exception:
            self.task.backend.keyguard.release_all()

    def _check_star(self, frame: Any) -> bool:
        if frame is None:
            return False
        if self.task.interrupts.triggering_now() is not None:
            return True
        return bool(self.task._scan_star_frame(frame))

    def start_scan(self, ctx: RouteContext, segment: Any, fight: bool) -> str:
        task = self.task
        self.fight_enabled = bool(fight and self.task.mode == "clear")
        dirs = int(getattr(segment, "scan_dirs", None) or self.cfg.get("directions", 4))
        self.dirs_left = max(1, min(12, dirs))
        self.action_count = 0
        self.combo = 0
        self._clear_mode = False
        if self.use_sweep:
            if self.fight_enabled:
                return self._start_clear_site(ctx, segment)
            return self._start_sweep(ctx, segment, fight)
        if self.fight_enabled and getattr(task, "mount_controller", None) is not None:
            try:
                result = task.mount_controller.ensure_mode("walk")
            except Exception as exc:
                self._emit("shiny_scan", stage="dismount", ok=False, reason=str(exc))
                return "failed"
            ok = bool(getattr(result, "ok", result is True))
            reason = str(getattr(result, "reason", "") or "")
            self._emit("shiny_scan", stage="dismount", ok=ok, reason=reason)
            if not ok:
                # Dismount confirmation failed: never start scanning/fighting in the wrong mode.
                return "aborted" if (reason.startswith("emergency") or reason.startswith("interrupted")) else "failed"
        self.phase = "turn"
        self.next_at = task.clock()
        self._emit("shiny_scan", stage="start", mode=task.mode, fight=self.fight_enabled, directions=self.dirs_left,
                   action=getattr(segment, "action", "scan_only"))
        return "running"

    def _enter_fight(self, now: float) -> None:
        self.phase = "fight"
        self.fight_started = now
        self.fight_lost_since = None
        self.next_fight_at = now
        self.fight_actions = 0
        self.combo = 0
        engine = self.mob_combat or getattr(self.task, "mob_combat", None)
        if engine is not None:
            engine.begin_encounter(now)
        self._emit("shiny_scan", stage="fight_start", direction=self.action_count,
                   round=self.task.navigator.rounds_completed + 1,
                   autoCombat=bool(engine is not None))

    # -- OK-AP style 4-side clear-site loop (90 deg x 4, never stalls route) --
    def _start_clear_site(self, ctx: RouteContext, segment: Any) -> str:
        task = self.task
        # On pure-walk segments we are already on foot; skip ensure_mode('walk') so bright
        # combat VFX cannot cause a false 'fly' detection that presses T and summons a mount.
        if getattr(segment, "mode", "") != "walk" and getattr(task, "mount_controller", None) is not None:
            try:
                result = task.mount_controller.ensure_mode("walk")
            except Exception as exc:
                self._emit("shiny_scan", stage="dismount", ok=False, reason=str(exc))
                result = None
            if result is not None:
                ok = bool(getattr(result, "ok", result is True))
                reason = str(getattr(result, "reason", "") or "")
                self._emit("shiny_scan", stage="dismount", ok=ok, reason=reason)
                if not ok and (reason.startswith("emergency") or reason.startswith("interrupted")):
                    return "aborted"
        self._clear_mode = True
        self._clear_side = 0
        self._clear_total_sides = max(1, min(8, int(getattr(segment, "scan_dirs", None) or self.cfg.get("directions", 4))))
        self._clear_first_heading = None
        self._clear_heading = None
        default_gain = float(self.cfg.get("gain_deg_per_count", 90.0 / 1170.0))
        self._clear_gain = self._turn_cal.load(default_gain)
        self._clear_fought_side = False
        self._clear_followup_done = False
        self._clear_last_dx = 0
        self._clear_prev_heading = None
        self._clear_resets = 0
        self.phase = "clear_observe"
        self.next_at = task.clock()
        self._emit("shiny_scan", stage="start", mode=task.mode, fight=True,
                   algorithm="okap-4side-clear", directions=self._clear_total_sides,
                   action=getattr(segment, "action", "scan_and_fight"))
        return "running"

    def _clear_target_visible(self, frame: Any, *, in_battle: bool = False) -> tuple[bool, bool, bool]:
        """Return (any_visible, locked_or_cross, upper_locked) combining lock star, upper lock, and wild mob HP bars."""
        if frame is None or getattr(frame, "image", None) is None:
            return False, False, False
        img = frame.image
        enc = self.task.encounter
        locked, _ = enc.detect_lock_marker(img)
        upper = bool(enc.detect_upper_lock_marker(img)) if hasattr(enc, "detect_upper_lock_marker") else False
        cross = bool(in_battle and not locked and hasattr(enc, "detect_combat_cross_lock") and enc.detect_combat_cross_lock(img))
        wild_bar = False
        if not locked and not upper and not cross:
            hud = getattr(getattr(self, "mob_combat", None), "hud", None) or getattr(enc, "combat", None)
            if hud is not None and hasattr(hud, "battle_visible"):
                try:
                    wild_bar = bool(hud.battle_visible(img))
                except Exception:
                    wild_bar = False
        return bool(locked or upper or cross or wild_bar), bool(locked or cross), upper

    def _clear_turn_next(self, now: float) -> str | None:
        if self._clear_side + 1 >= self._clear_total_sides:
            self.phase = "idle"
            self._emit("shiny_scan", stage="done", fight=True, directions=self._clear_total_sides,
                       reason="site_cleared")
            return "done"
        step_angle = 360.0 / float(self._clear_total_sides)
        turn = step_angle
        if self._clear_first_heading is not None and self._clear_heading is not None:
            target = (self._clear_first_heading + (self._clear_side + 1) * step_angle) % 360.0
            error = wrap_deg(target - self._clear_heading)
            if self._clear_fought_side or (step_angle * 0.4 <= error <= step_angle * 1.6):
                turn = error
        gain = max(0.03, min(0.20, self._clear_gain))
        dx = int(round(turn / gain))
        self._clear_prev_heading = self._clear_heading
        self._clear_last_dx = dx
        if dx != 0:
            self._safe_rel(dx)
        self._clear_side += 1
        self._clear_fought_side = False
        self._clear_followup_done = False
        self._clear_followups = 0
        self.action_count += 1
        self.phase = "clear_turn_settle"
        self.next_at = now + min(0.22, max(0.10, self.settle * 0.6))
        self._emit("shiny_scan", stage="turn", direction=self.action_count,
                   side=self._clear_side, totalSides=self._clear_total_sides,
                   delta=round(turn, 1), counts=dx)
        return None

    def _clear_tick(self, ctx: RouteContext, now: float) -> str | None:
        task = self.task
        if self.phase == "clear_turn_settle":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None:
                if self._check_star(frame):
                    return "aborted"
                obs_heading, valid, _ = self._measure_direction(frame)
                observed = obs_heading if valid else None
                if self._clear_prev_heading is not None and observed is not None and abs(self._clear_last_dx) >= 200:
                    measured = wrap_deg(observed - self._clear_prev_heading) / float(self._clear_last_dx)
                    if 0.03 <= measured <= 0.20:
                        self._clear_gain = self._turn_cal.update(measured)
                self._clear_heading = observed
            self.phase = "clear_observe"
            self.next_at = now
            return None

        if self.phase == "clear_observe":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                return None
            if self._check_star(frame):
                return "aborted"
            if self._clear_side == 0 and self._clear_first_heading is None:
                h, valid, _ = self._measure_direction(frame)
                if valid and h is not None:
                    self._clear_first_heading = float(h)
                    self._clear_heading = float(h)
            visible, _locked, _upper = self._clear_target_visible(frame)
            if visible:
                # Re-check shiny marker on the target before throwing any attack.
                if self._check_star(frame):
                    return "aborted"
                self._clear_fought_side = True
                self.phase = "clear_pre_fight_check"
                self.next_at = now + 0.12
                return None
            self._safe_click(self.lock_key, hold=self.lock_hold)
            self._emit("shiny_scan", stage="lock_request", side=self._clear_side,
                       direction=round(self._clear_heading or 0.0, 1))
            self.phase = "clear_lock_check"
            self.next_at = now + min(0.30, max(0.20, self.lock_settle))
            return None

        if self.phase == "clear_lock_check":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                return self._clear_turn_next(now)
            if self._check_star(frame):
                return "aborted"
            visible, _locked, _upper = self._clear_target_visible(frame)
            if visible:
                # Wait briefly for camera to center on the locked mob and verify it is NOT shiny.
                self._clear_fought_side = True
                self.phase = "clear_pre_fight_check"
                self.next_at = now + 0.12
                return None
            return self._clear_turn_next(now)

        if self.phase == "clear_pre_fight_check":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None and self._check_star(frame):
                return "aborted"
            self._enter_fight(now)
            return None

        if self.phase == "clear_post_fight":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None:
                if self._check_star(frame):
                    return "aborted"
                h, valid, _ = self._measure_direction(frame)
                if valid and h is not None:
                    self._clear_heading = float(h)
                visible, _locked, _upper = self._clear_target_visible(frame)
                if visible and self._clear_followups < 4:
                    if self._check_star(frame):
                        return "aborted"
                    self._clear_followups += 1
                    self._clear_followup_done = self._clear_followups >= 4
                    self.phase = "clear_pre_fight_check"
                    self.next_at = now + 0.12
                    return None
            # After clearing a mob/pack, combat moved & spun the camera — reset the 360-deg sweep
            # (up to 3 resets per site, matching OK-AP butterfly/meta.py) so zero nearby mobs are missed!
            if self._clear_fought_side and self._clear_resets < 3:
                self._clear_resets += 1
                self._clear_side = 0
                self._clear_first_heading = self._clear_heading
                self._clear_fought_side = False
                self._clear_followups = 0
                self._clear_followup_done = False
                self.phase = "clear_observe"
                self.next_at = now + 0.10
                self._emit("shiny_scan", stage="resweep", reset=self._clear_resets,
                           direction=round(self._clear_heading or 0.0, 1))
                return None
            return self._clear_turn_next(now)

        if self.phase == "fight":
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None and self._check_star(frame):
                self.task.backend.emergency_stop()
                return "aborted"
            engine = self.mob_combat or getattr(self.task, "mob_combat", None)
            if engine is not None:
                locked = False
                upper = False
                if frame is not None:
                    _, locked, upper = self._clear_target_visible(frame, in_battle=True)
                outcome = engine.step(frame, now, locked=locked, upper_locked=upper)
                self.fight_actions = engine.actions
                if outcome in ("killed", "timeout"):
                    dead_slots = list(getattr(engine, "last_dead_slots", []) or [])
                    self._emit("shiny_scan", stage="fight_done", reason=outcome,
                               actions=engine.actions, casts=dict(engine.casts),
                               deadSlots=dead_slots)
                    if dead_slots and callable(getattr(task, "on_mob_dead_slots", None)):
                        try:
                            task.on_mob_dead_slots(dead_slots)
                        except Exception:
                            pass
                    self.phase = "clear_post_fight"
                    self.next_at = now + 0.45
                    return None
                if outcome == "wiped":
                    self._emit("shiny_scan", stage="party_wiped", reason="party_wiped",
                               reviveClicked=bool(getattr(engine, "revive_clicked", False)),
                               actions=engine.actions)
                    self.phase = "idle"
                    return "done"
                return None
            if frame is not None:
                locked, _ratio = task.encounter.detect_lock_marker(frame.image)
                if locked:
                    self.fight_lost_since = None
                elif self.fight_lost_since is None:
                    self.fight_lost_since = now
                if self.fight_lost_since is not None and now - self.fight_lost_since >= self.lock_lost_confirm:
                    self._emit("shiny_scan", stage="fight_done", reason="lock_lost", actions=self.fight_actions)
                    self.phase = "clear_post_fight"
                    self.next_at = now + 0.25
                    return None
            if now - self.fight_started >= self.fight_timeout:
                self._emit("shiny_scan", stage="fight_done", reason="timeout", actions=self.fight_actions)
                self.phase = "clear_post_fight"
                self.next_at = now + 0.20
                return None
            if now >= self.next_fight_at:
                self.combo += 1
                if self.combo % 5 == 0:
                    self._safe_click("right", hold=0.06)
                else:
                    self._safe_key("R" if self.combo % 4 == 0 else ("Q" if self.combo % 2 == 0 else "E"), hold=0.06)
                    self._safe_click("left", hold=0.06)
                self.next_fight_at = now + self.fight_interval
                self.fight_actions += 1
            return None

        return "done"

    # -- ROUND-005 measured coverage sweep -------------------------------
    def _start_sweep(self, ctx: RouteContext, segment: Any, fight: bool) -> str:
        task = self.task
        if self.fight_enabled and getattr(task, "mount_controller", None) is not None:
            try:
                result = task.mount_controller.ensure_mode("walk")
            except Exception as exc:
                self._emit("shiny_scan", stage="dismount", ok=False, reason=str(exc))
                return "failed"
            ok = bool(getattr(result, "ok", result is True))
            reason = str(getattr(result, "reason", "") or "")
            self._emit("shiny_scan", stage="dismount", ok=ok, reason=reason)
            if not ok:
                return "aborted" if (reason.startswith("emergency") or reason.startswith("interrupted")) else "failed"
        cfg = dict(self.cfg)
        cfg.setdefault("step_deg", float(cfg.get("turn_step_deg", 40.0)))
        cfg.setdefault("max_gap_deg", float(cfg.get("max_gap_deg", 48.0)))
        cfg.setdefault("gain_deg_per_count", 0.08)
        # Preserve the configured per-turn input scale as an initial sensitivity estimate
        # (260 counts ~20.8 deg => 0.08 deg/count); real heading confirmation corrects it.
        self.sweep = SweepController(cfg)
        self.sweep.start(task.clock())
        self.phase = "sweep_observe"
        self._sweep_last_seq = None
        self._sweep_target = None
        self._sweep_start_heading = None
        self._sweep_last_camera_heading = None
        self._sweep_observe_pending = False
        self._sweep_unresolved = False
        self._lock_requested_for_direction = None
        self._sweep_side_shifts = 0
        self.next_at = task.clock()
        self._emit("shiny_scan", stage="start", mode=task.mode, fight=self.fight_enabled,
                   algorithm="round005-sweep", maxGapDeg=self.sweep.max_gap_deg,
                   action=getattr(segment, "action", "scan_only"))
        return "running"

    def _measure_direction(self, frame: Any) -> tuple[float | None, bool, bool]:
        """Return (direction_deg, valid_frame, changed_from_last_observed)."""
        task = self.task
        provider = getattr(task, "sweep_heading_provider", None)
        if provider is not None:
            try:
                value = provider(frame)
                if isinstance(value, tuple):
                    heading = value[0]
                    valid = bool(value[1]) if len(value) > 1 else True
                    changed = bool(value[2]) if len(value) > 2 else True
                    return heading, valid, changed
                return value, True, True
            except Exception:
                return None, False, False
        locator = getattr(task, "locator", None)
        tracker = getattr(locator, "tracker", None)
        if tracker is not None and hasattr(tracker, "minimap") and hasattr(locator, "circle"):
            try:
                crop = tracker.minimap(frame.image, getattr(locator, "circle", None))
                heading, quality, edges = detect_camera_fan(crop)
                if heading is not None and quality >= 0.25 and edges:
                    previous = self._sweep_last_camera_heading
                    changed = previous is None or abs(wrap_deg(float(heading) - previous)) >= self.unchanged_epsilon
                    self._sweep_last_camera_heading = float(heading)
                    return float(heading), True, bool(changed)
            except Exception:
                pass
        # The body arrow may turn while the camera stays still; it is NOT camera coverage.
        # Never promote a body-only heading to a valid seen camera direction here.
        return None, False, False

    def _sweep_observe(self, ctx: RouteContext, frame: Any, now: float) -> str | None:
        task = self.task
        sweep = self.sweep
        if sweep is None:
            return "done"
        if frame is None:
            sweep.reject("no_new_frame")
            return None
        seq = int(getattr(frame, "seq", -1))
        if self._sweep_last_seq is not None and seq <= self._sweep_last_seq:
            sweep.reject("duplicate_frame")
            return None
        if self._check_star(frame):
            return "aborted"
        heading, valid, changed = self._measure_direction(frame)
        if self.phase == "sweep_observe":
            self._sweep_last_seq = seq
            added = sweep.observe_initial(heading, frame_seq=seq, valid_frame=valid)
            if not added:
                sweep.reject("initial_view_not_measured")
                max_side = int(self.cfg.get("max_side_shifts", 1))
                if self._sweep_side_shifts < max_side:
                    key = "A" if self._sweep_side_shifts % 2 == 0 else "D"
                    self._sweep_side_shifts += 1
                    self._safe_key(key, hold=float(self.cfg.get("side_shift_hold_sec", 0.5)))
                    sweep.reset_for_layout_change("side_shift")
                    self._sweep_last_camera_heading = None
                    self.phase = "sweep_observe"
                    self._sweep_last_seq = None
                    self.next_at = now + self.settle
                    self._emit("shiny_scan", stage="side_shift", ok=False, reason="initial_view_not_measured",
                               shift=self._sweep_side_shifts, key=key,
                               nextStep="侧移后重建当前观察方向")
                    return None
                self._emit("shiny_scan", stage="observe", ok=False, reason="initial_view_not_measured",
                           valid=valid, direction=heading, nextStep="等待有效画面后重新观察")
                self.phase = "sweep_turn_wait"
                self.next_at = now + self.settle
                return None
            self._emit("shiny_scan", stage="observe", ok=True, direction=round(heading or 0, 1),
                       validDirections=len(sweep.observed), largestGap=round(sweep.max_gap_deg_actual, 1))
            # Optional clear-mob probe after confirming this direction is covered.
            if self.fight_enabled:
                locked, _ratio = task.encounter.detect_lock_marker(frame.image)
                if locked:
                    self._sweep_unresolved = True
                    self._enter_fight(now)
                    return None
                if self._lock_requested_for_direction != seq:
                    self._safe_click(self.lock_key, hold=self.lock_hold)
                    self._lock_requested_for_direction = seq
                    self._emit("shiny_scan", stage="lock_request", direction=round(heading or 0, 1))
                    self.phase = "sweep_lock_check"
                    self.next_at = now + self.lock_settle
                    return None
            self.phase = "sweep_turn_wait"
            if sweep.coverage_complete():
                return self._sweep_finish(now)
            return None
        # A turn was requested and we are confirming its measured result.
        if self.phase == "sweep_confirm_turn":
            confirmed = sweep.confirm_turn(heading, frame_seq=seq, valid_frame=valid, now=now)
            if confirmed:
                self._sweep_last_seq = seq
                self._emit("shiny_scan", stage="observe", ok=True, direction=round(heading or 0, 1),
                           validDirections=len(sweep.observed), largestGap=round(sweep.max_gap_deg_actual, 1))
                if self._check_star(frame):
                    return "aborted"
                if self.fight_enabled:
                    locked, _ratio = task.encounter.detect_lock_marker(frame.image)
                    if locked:
                        self._sweep_unresolved = True
                        self._enter_fight(now)
                        return None
                    if self._lock_requested_for_direction != seq:
                        self._safe_click(self.lock_key, hold=self.lock_hold)
                        self._lock_requested_for_direction = seq
                        self._emit("shiny_scan", stage="lock_request", direction=round(heading or 0, 1))
                        self.phase = "sweep_lock_check"
                        self.next_at = now + self.lock_settle
                        return None
                self._sweep_last_seq = seq
                if sweep.coverage_complete():
                    return self._sweep_finish(now)
                self.phase = "sweep_turn_wait"
                return None
            # Even if camera turn angle wasn't confirmed by minimap heading, still try locking
            # and checking for a star/target in the current view so we never spin blindly without fighting.
            if self._check_star(frame):
                return "aborted"
            if self.fight_enabled:
                locked, _ratio = task.encounter.detect_lock_marker(frame.image)
                if locked:
                    self._sweep_unresolved = True
                    self._enter_fight(now)
                    return None
                if self._lock_requested_for_direction != seq:
                    self._safe_click(self.lock_key, hold=self.lock_hold)
                    self._lock_requested_for_direction = seq
                    self._emit("shiny_scan", stage="lock_request", direction=round(heading or 0, 1))
                    self.phase = "sweep_lock_check"
                    self.next_at = now + self.lock_settle
                    return None
            self._emit("shiny_scan", stage="observe", ok=False, reason="turn_not_confirmed",
                       validDirections=len(sweep.observed), largestGap=round(sweep.max_gap_deg_actual, 1),
                       direction=heading, nextStep="补看最大遗漏方向")
            self.phase = "sweep_turn_wait"
            self.next_at = now + 0.05
            return None
        return None

    def _sweep_finish(self, now: float) -> str:
        sweep = self.sweep
        if sweep is None:
            self.phase = "idle"
            return "done"
        summary = sweep.summary(now)
        self.phase = "idle"
        if summary.complete:
            self._emit("shiny_scan", stage="done", fight=self.fight_enabled, directions=len(summary.observed),
                       validDirections=len(summary.observed), largestGap=summary.largest_gap_deg,
                       observedDirections=list(summary.observed), reason="coverage_complete", steps=summary.steps)
            return "done"
        self._emit("shiny_scan", stage="incomplete", fight=self.fight_enabled, directions=len(summary.observed),
                   validDirections=len(summary.observed), largestGap=summary.largest_gap_deg,
                   observedDirections=list(summary.observed), reason=summary.reason, steps=summary.steps,
                   rejected=dict(summary.rejected), nextStep="未达到覆盖要求，请检查视角或手动补扫")
        # Continue to the next waypoint instead of killing the entire route on one bad heading point.
        return "done"

    def _sweep_tick(self, ctx: RouteContext, now: float) -> str | None:
        task = self.task
        sweep = self.sweep
        if sweep is None:
            return "done"
        if sweep.coverage_complete() and self.phase in ("sweep_observe", "sweep_turn_wait"):
            return self._sweep_finish(now)
        if self.phase == "sweep_turn_wait":
            if now < self.next_at:
                return None
            # Always take a fresh frame to measure the current view before deciding the next turn.
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                sweep.reject("no_new_frame")
                return None
            heading, valid, changed = self._measure_direction(frame)
            action = sweep.request_turn(heading if valid else None, now)
            if action is None:
                summary = sweep.summary(now)
                if summary.complete:
                    return self._sweep_finish(now)
                self._emit("shiny_scan", stage="incomplete", reason=summary.reason,
                           validDirections=len(summary.observed), largestGap=summary.largest_gap_deg,
                           observedDirections=list(summary.observed))
                self.phase = "idle"
                return "done"
            self._sweep_target = action
            self._sweep_start_heading = heading
            self._safe_rel(action.counts)
            self._sweep_turn_sent_at = now
            self._sweep_last_seq = int(getattr(frame, "seq", -1))
            self.action_count += 1
            self.phase = "sweep_confirm_turn"
            self.next_at = now + self.settle
            self._emit("shiny_scan", stage="turn", direction=self.action_count, target=action.target_deg,
                       delta=action.delta_deg, counts=action.counts, largestGap=round(sweep.max_gap_deg_actual, 1))
            return None
        if self.phase in ("sweep_confirm_turn", "sweep_observe"):
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                if self.phase == "sweep_confirm_turn" and now - self._sweep_turn_sent_at > 0.5:
                    sweep.reject("no_new_frame_after_turn")
                    sweep.cancel_pending("no_new_frame_after_turn")
                    self.phase = "sweep_turn_wait"
                    self.next_at = now + 0.02
                return None
            return self._sweep_observe(ctx, frame, now)
        if self.phase == "sweep_lock_check":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                return None
            if self._check_star(frame):
                return "aborted"
            locked, _ratio = task.encounter.detect_lock_marker(frame.image)
            if locked:
                self._sweep_unresolved = True
                self._enter_fight(now)
            else:
                sweep.reject("lock_not_confirmed")
                self.phase = "sweep_turn_wait"
                self.next_at = now + 0.05
            return None
        if self.phase == "fight":
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None:
                if self._check_star(frame):
                    return "aborted"
                locked, _ratio = task.encounter.detect_lock_marker(frame.image)
                if locked:
                    self.fight_lost_since = None
                elif self.fight_lost_since is None:
                    self.fight_lost_since = now
                if self.fight_lost_since is not None and now - self.fight_lost_since >= self.lock_lost_confirm:
                    self._emit("shiny_scan", stage="fight_done", reason="lock_lost", actions=self.fight_actions)
                    self._after_fight()
                    return None
            if now - self.fight_started >= self.fight_timeout:
                self._emit("shiny_scan", stage="fight_done", reason="timeout", actions=self.fight_actions)
                self._after_fight()
                return None
            if now >= self.next_fight_at:
                self.combo += 1
                if self.combo % 5 == 0:
                    self._safe_click("right", hold=0.06)
                else:
                    self._safe_key("R" if self.combo % 4 == 0 else ("Q" if self.combo % 2 == 0 else "E"), hold=0.06)
                    self._safe_click("left", hold=0.06)
                self.next_fight_at = now + self.fight_interval
                self.fight_actions += 1
            return None
        return "done"

    def _after_fight(self) -> None:
        self._lock_requested_for_direction = None
        if self.sweep is not None:
            self.sweep.reset_for_layout_change("battle_changed_view")
        self._sweep_last_camera_heading = None
        self.phase = "sweep_observe"
        self._sweep_last_seq = None
        self._sweep_observe_pending = False
        self.next_at = self.task.clock() + max(0.1, self.settle)

    def tick(self, ctx: RouteContext) -> str | None:
        task = self.task
        now = task.clock()
        if task.interrupts.triggering_now() is not None:
            return "aborted"
        if self._clear_mode:
            return self._clear_tick(ctx, now)
        if self.use_sweep:
            return self._sweep_tick(ctx, now)
        if self.phase == "turn":
            if self.dirs_left <= 0:
                self.phase = "idle"
                self._emit("shiny_scan", stage="done", fight=self.fight_enabled, directions=self.action_count)
                return "done"
            if now >= self.next_at:
                self._safe_rel(self.turn_dx)
                self.dirs_left -= 1
                self.action_count += 1
                self.next_at = now + self.settle
                self.phase = "observe"
                self._emit("shiny_scan", stage="turn", direction=self.action_count, left=self.dirs_left)
            return None
        if self.phase == "observe":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                self.phase = "turn"
                return None
            if self._check_star(frame):
                return "aborted"
            if not self.fight_enabled:
                self.phase = "turn"
                return None
            locked, _ratio = task.encounter.detect_lock_marker(frame.image)
            if locked:
                self._enter_fight(now)
            else:
                # Clear-mob mode: request a middle-click lock on this direction, then
                # confirm the red lock star on a later frame before fighting.
                self._safe_click(self.lock_key, hold=self.lock_hold)
                self._emit("shiny_scan", stage="lock_request", direction=self.action_count)
                self.phase = "lock_check"
                self.next_at = now + self.lock_settle
            return None
        if self.phase == "lock_check":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                self.phase = "turn"
                return None
            if self._check_star(frame):
                return "aborted"
            locked, _ratio = task.encounter.detect_lock_marker(frame.image)
            if locked:
                self._enter_fight(now)
            else:
                self.phase = "turn"
                self.next_at = now
            return None
        if self.phase == "fight":
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None:
                if self._check_star(frame):
                    return "aborted"
                locked, _ratio = task.encounter.detect_lock_marker(frame.image)
                if locked:
                    self.fight_lost_since = None
                elif self.fight_lost_since is None:
                    self.fight_lost_since = now
                if self.fight_lost_since is not None and now - self.fight_lost_since >= self.lock_lost_confirm:
                    self._emit("shiny_scan", stage="fight_done", reason="lock_lost", actions=self.fight_actions)
                    self.phase = "turn"
                    self.next_at = now
                    return None
            if now - self.fight_started >= self.fight_timeout:
                self._emit("shiny_scan", stage="fight_done", reason="timeout", actions=self.fight_actions)
                self.phase = "turn"
                self.next_at = now
                return None
            if now >= self.next_fight_at:
                self.combo += 1
                if self.combo % 5 == 0:
                    self._safe_click("right", hold=0.06)
                else:
                    self._safe_key("R" if self.combo % 4 == 0 else ("Q" if self.combo % 2 == 0 else "E"), hold=0.06)
                    self._safe_click("left", hold=0.06)
                self.next_fight_at = now + self.fight_interval
                self.fight_actions += 1
            return None
        return "done"
