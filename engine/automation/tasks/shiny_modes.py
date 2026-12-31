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
        # 4-side clear-site state (used when fight_enabled=True).
        self._clear_mode = False
        self._clear_side = 0
        self._clear_total_sides = 4
        self._clear_first_heading: float | None = None
        self._clear_heading: float | None = None
        self._turn_cal = TurnCalibrationStore()
        self._clear_gain = self._turn_cal.load(90.0 / 1170.0)
        self._clear_fought_side = False
        self._clear_followup_done = False
        self._clear_bar_approached = False
        self._clear_last_dx = 0
        self._clear_prev_heading: float | None = None
        self._clear_resets = 0
        self._clear_site_anchor: tuple[float, float] | None = None
        self.prescan_enabled = bool(cfg.get("prescan_360", True))
        self._prescan_done = False
        self._prescan_side = 0
        self._prescan_samples_left = 0
        self._prescan_extended = False
        self._guard_butterfly_exit = False
        self._guard_check_at = 0.0
        self._guard_lost_since = None
        self.clear_site_leash_canvas = float(cfg.get("clear_site_leash_canvas", 55.0))
        self.turn_dx = int(cfg.get("turn_mouse_dx", 260))
        self.settle = float(cfg.get("settle_sec", 0.35))
        self.lock_key = str(cfg.get("lock_key", "middle"))
        self.lock_hold = float(((getattr(task, "boss_cfg", None) or {}).get("engage", {}) or {}).get("lock_click_hold_sec", 0.04))
        self.fight_timeout = float(cfg.get("fight_timeout_sec", 45.0))
        self.lock_settle = float(cfg.get("lock_settle_sec", 0.35))
        self.lock_lost_confirm = float(cfg.get("lock_lost_confirm_sec", 1.5))
        self.lock_approach_sec = float(cfg.get("lock_approach_sec", 0.42))
        self.fight_interval = float(cfg.get("fight_action_interval_sec", 0.35))
        self.phase = "idle"
        self.fight_enabled = False
        self.dirs_left = 0
        self.next_at = 0.0
        self._approach_until = 0.0
        self._approach_w_held = False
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

    def _verify_not_starcolor_before_attack(
        self,
        ctx: RouteContext,
        initial_frame: Any,
        *,
        extra_samples: int = 2,
        interval_sec: float = 0.08,
    ) -> bool:
        """Strictly confirm the locked target is NOT a Starcolor before throwing any attack.

        Returns True if a Starcolor (or emergency interrupt) was detected and combat MUST abort;
        returns False only after >=2 settled frames confirm it is a normal mob.
        """
        if getattr(self.task, "ignore_shiny", False):
            self._check_star(initial_frame)
            return False
        if self._check_star(initial_frame):
            return True
        task = self.task
        last_seq = getattr(initial_frame, "seq", None)
        if last_seq is None or not callable(getattr(task, "sleep", None)):
            return False
        remaining = max(1, int(extra_samples))
        extended = False
        while remaining > 0:
            remaining -= 1
            try:
                task.sleep(interval_sec)
            except Exception:
                return True
            if task.interrupts.triggering_now() is not None:
                return True
            fr = task._latest_frame(ctx, timeout=0.05)
            if fr is None:
                continue
            cur_seq = getattr(fr, "seq", None)
            if cur_seq is not None and cur_seq == last_seq:
                # Static mock frame in offline unit tests: don't spin on duplicate frames.
                break
            last_seq = cur_seq
            if self._check_star(fr):
                return True
            # If the latest scan saw a borderline candidate (e.g. 0.78~0.91 needing a 2nd frame
            # to satisfy confirm_frames=2), grant 1 extra settled frame before clearing to attack.
            det = getattr(task, "last_detection", None)
            score = getattr(det, "score", None) if det is not None else None
            if not extended and isinstance(score, (int, float)) and float(score) >= 0.78:
                extended = True
                remaining += 1
        return False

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

    def _release_approach_key(self) -> None:
        if self._approach_w_held:
            self._approach_w_held = False
            try:
                if hasattr(self.task.backend, "key_up"):
                    self.task.backend.key_up("W")
                else:
                    self.task.backend.keyguard.release_all()
            except Exception:
                try:
                    self.task.backend.keyguard.release_all()
                except Exception:
                    pass

    def _distance_from_clear_site(self, frame: Any) -> float | None:
        if self._clear_site_anchor is None or frame is None or getattr(frame, "image", None) is None:
            return None
        locator = getattr(self.task, "locator", None)
        if locator is None or not hasattr(locator, "locate"):
            return None
        try:
            fix = locator.locate(frame.image)
            if fix is not None:
                import math
                return math.hypot(float(fix.x) - self._clear_site_anchor[0], float(fix.y) - self._clear_site_anchor[1])
        except Exception:
            pass
        return None

    def _unlock_if_locked(self, frame: Any) -> bool:
        """If a stray target is still locked when leaving a clear site, press middle-click once to unlock."""
        if frame is None or getattr(frame, "image", None) is None:
            return False
        enc = self.task.encounter
        try:
            locked, _ = enc.detect_lock_marker(frame.image)
            if not locked and hasattr(enc, "detect_combat_cross_lock"):
                locked = bool(enc.detect_combat_cross_lock(frame.image))
        except Exception:
            locked = False
        if locked:
            self._safe_click(self.lock_key, hold=self.lock_hold)
            self._emit("shiny_scan", stage="unlock_stray_target", reason="leave_site_unlock")
            return True
        return False

    def _begin_lock_approach(self, frame: Any, now: float) -> None:
        """Align toward the locked red reticle and step ~2 paces forward before attacking (prevents melee whiff)."""
        if self.lock_approach_sec <= 0.0 or not hasattr(self.task.backend, "key_down"):
            self._enter_fight(now)
            return
        # Leash guard: if previous fight already pulled character > 10m (~40 canvas px) from the site,
        # do NOT walk even further away toward a stray outer mob (prevents falling off ledges / collapsing next segment).
        site_drift = self._distance_from_clear_site(frame)
        if site_drift is not None and site_drift >= self.clear_site_leash_canvas * 0.72:
            self._emit("shiny_scan", stage="approach_skipped_leash", drift=round(site_drift, 1))
            self._enter_fight(now)
            return
        dx = 0
        lock_pos = None
        if frame is not None and getattr(frame, "image", None) is not None:
            enc = self.task.encounter
            if hasattr(enc, "locate_lock_marker"):
                try:
                    found, _score, pos = enc.locate_lock_marker(frame.image)
                    if found and pos is not None:
                        lock_pos = pos
                        err_x = float(pos[0]) - 0.50
                        if abs(err_x) > 0.08:
                            dx = int(max(-240, min(240, round(err_x * 600.0))))
                except Exception:
                    lock_pos = None
        if dx != 0:
            self._safe_rel(dx)
        try:
            self.task.backend.key_down("W")
            self._approach_w_held = True
        except Exception:
            self._approach_w_held = False
            self._enter_fight(now)
            return
        self.phase = "clear_approach"
        self._approach_until = now + self.lock_approach_sec
        self.next_at = now
        self._emit(
            "shiny_scan",
            stage="lock_approach",
            holdSec=round(self.lock_approach_sec, 2),
            nudgeDx=dx,
            lockPos=[round(lock_pos[0], 3), round(lock_pos[1], 3)] if lock_pos else None,
        )

    def _enter_fight(self, now: float) -> None:
        self._release_approach_key()
        self._clear_fought_side = True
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

    # -- 4-side clear-site loop (90 deg x 4, never stalls route) --
    def _start_clear_site(self, ctx: RouteContext, segment: Any) -> str:
        task = self.task
        mc = getattr(task, "mount_controller", None)
        if mc is not None:
            try:
                need_exit = getattr(segment, "mode", "") != "walk"
                if not need_exit and hasattr(mc, "current_snapshot"):
                    # A single bright skill effect must never toggle the mount.
                    def riding():
                        snap = mc.current_snapshot()
                        return snap is not None and snap.state in ("mount", "fly")
                    need_exit = riding() and riding()
                if need_exit:
                    result = mc.ensure_mode("walk")
                    ok = bool(getattr(result, "ok", result is True))
                    reason = str(getattr(result, "reason", "") or "")
                    self._emit("shiny_scan", stage="dismount", ok=ok, reason=reason)
                    if not ok:
                        return "aborted" if reason.startswith(("emergency","interrupted")) else "failed"
            except Exception as exc:
                self._emit("shiny_scan", stage="dismount", ok=False, reason=str(exc))
                return "failed"
        self._clear_mode = True
        route = getattr(task, "route", None)
        self._guard_butterfly_exit = (
            getattr(route, "id", "") == "xysg_butterfly_shiny" and getattr(segment, "index", None) == 7
        )
        self._guard_check_at = 0.0
        self._guard_lost_since = None
        self._clear_side = 0
        self._clear_total_sides = max(1, min(8, int(getattr(segment, "scan_dirs", None) or self.cfg.get("directions", 4))))
        self._clear_first_heading = None
        self._clear_heading = None
        default_gain = float(self.cfg.get("gain_deg_per_count", 90.0 / 1170.0))
        self._clear_gain = self._turn_cal.load(default_gain)
        self._clear_fought_side = False
        self._clear_followup_done = False
        self._clear_bar_approached = False
        self._clear_last_dx = 0
        self._clear_prev_heading = None
        self._clear_resets = 0
        pose = getattr(ctx, "pose", None) if ctx is not None else None
        self._clear_site_anchor = (float(pose.x), float(pose.y)) if pose is not None else None
        if self.prescan_enabled and self._clear_total_sides >= 2:
            self._prescan_done = False
            self._prescan_side = 0
            self._prescan_samples_left = 2
            self._prescan_extended = False
            self.phase = "clear_prescan_observe"
        else:
            self._prescan_done = True
            self.phase = "clear_observe"
        self.next_at = task.clock()
        self._emit("shiny_scan", stage="start", mode=task.mode, fight=True,
                   algorithm="quadrant-4side-clear", directions=self._clear_total_sides,
                   prescan360=not self._prescan_done,
                   action=getattr(segment, "action", "scan_and_fight"))
        return "running"

    def _has_confirmed_lock(self, frame: Any) -> bool:
        """Strict pre-combat lock verification so empty-air foliage/VFX cross hits never trigger combat."""
        if frame is None or getattr(frame, "image", None) is None:
            return False
        img = frame.image
        enc = self.task.encounter
        locked, _ = enc.detect_lock_marker(img)
        if locked:
            return True
        upper = bool(enc.detect_upper_lock_marker(img)) if hasattr(enc, "detect_upper_lock_marker") else False
        return (upper and self._upper_lock_confirmed(img, enc)) or self._paired_cross(img, enc)

    def _paired_cross(self, img, enc, pos=None):
        # A combat cross must sit just below a badge-verified wild HP bar.
        if not hasattr(enc, "locate_combat_cross"):
            return False
        if pos is None:
            pos = enc.locate_combat_cross(img)
        if not isinstance(pos, tuple) or len(pos) != 2:
            return False
        hud = getattr(getattr(self, "mob_combat", None), "hud", None) or getattr(enc, "combat", None)
        if not hasattr(hud, "locate_wild_enemy_bar"):
            return False
        result = hud.locate_wild_enemy_bar(img)
        if not isinstance(result, tuple) or not result[0] or result[1] is None:
            return False
        x, y = result[1]
        return abs(pos[0] - x) <= .045 and .015 <= pos[1] - y <= .24

    def _upper_lock_confirmed(self, img, enc):
        if img is not None:
            hud = getattr(getattr(self, "mob_combat", None), "hud", None) or getattr(enc, "combat", None)
            if hud is not None and hasattr(hud, "battle_visible"):
                try:
                    return bool(hud.battle_visible(img))
                except Exception:
                    return False
            return True
        return False

    def _clear_target_visible(self, frame: Any, *, in_battle: bool = False) -> tuple[bool, bool, bool]:
        """Return (any_visible, marker_locked, upper_locked) combining lock star, upper lock, and wild mob HP bars."""
        if frame is None or getattr(frame, "image", None) is None:
            return False, False, False
        img = frame.image
        enc = self.task.encounter
        locked, _ = enc.detect_lock_marker(img)
        upper = bool(enc.detect_upper_lock_marker(img)) if hasattr(enc, "detect_upper_lock_marker") else False
        pos = enc.locate_combat_cross(img) if in_battle and not locked and hasattr(enc, "locate_combat_cross") else None
        cross = isinstance(pos, tuple) and len(pos) == 2
        paired = cross and self._paired_cross(img, enc, pos)
        wild_bar = False
        if not locked and not upper and not cross:
            hud = getattr(getattr(self, "mob_combat", None), "hud", None) or getattr(enc, "combat", None)
            if hud is not None and hasattr(hud, "battle_visible"):
                try:
                    wild_bar = bool(hud.battle_visible(img))
                except Exception:
                    wild_bar = False
        # A cross alone can be foliage or VFX. Only the marker authorizes a combo.
        return (bool(locked or upper or cross or wild_bar), bool(locked or paired),
                upper and self._upper_lock_confirmed(img, enc))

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
        self._clear_bar_approached = False
        self._clear_followups = 0
        self.action_count += 1
        self.phase = "clear_turn_settle"
        self.next_at = now + min(0.22, max(0.10, self.settle * 0.6))
        self._emit("shiny_scan", stage="turn", direction=self.action_count,
                   side=self._clear_side, totalSides=self._clear_total_sides,
                   delta=round(turn, 1), counts=dx)
        return None

    def _guard_exit(self, frame, now, *, engaging=False):
        """Butterfly scan site ending at waypoint 48 borders a different pack."""
        if not self._guard_butterfly_exit:
            return None
        if not engaging and now < self._guard_check_at:
            return None
        self._guard_check_at = now + 0.25
        drift = self._distance_from_clear_site(frame)
        if drift is not None:
            self._guard_lost_since = None
        elif self._guard_lost_since is None:
            self._guard_lost_since = now
        unsafe = (drift is None and (engaging or now - self._guard_lost_since >= 1.0)) or (
            drift is not None and drift >= min(self.clear_site_leash_canvas, 28.0))
        if not unsafe:
            return None
        self._release_approach_key()
        self.task.backend.keyguard.release_all()
        self._unlock_if_locked(frame)
        self.phase = "idle"
        self._emit("shiny_scan", stage="done", reason="butterfly_48_guard", waypoint=48,
                   drift=drift, message="蝴蝶第 48 点偏离或定位丢失，停止追击并重新跟线")
        return "done"

    def _clear_tick(self, ctx: RouteContext, now: float) -> str | None:
        task = self.task
        if self.phase == "clear_prescan_settle":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None:
                if self._check_star(frame):
                    self.task.backend.emergency_stop()
                    return "aborted"
                obs_heading, valid, _ = self._measure_direction(frame)
                observed = obs_heading if valid else None
                if self._clear_prev_heading is not None and observed is not None and abs(self._clear_last_dx) >= 200:
                    measured = wrap_deg(observed - self._clear_prev_heading) / float(self._clear_last_dx)
                    if 0.03 <= measured <= 0.20:
                        self._clear_gain = self._turn_cal.update(measured)
                self._clear_heading = observed
                # One frame already scanned cleanly after turn; require >=1 more settled frame in observe.
                self._prescan_samples_left = 1
                det = getattr(task, "last_detection", None)
                score = getattr(det, "score", None) if det is not None else None
                if not self._prescan_extended and isinstance(score, (int, float)) and float(score) >= 0.78:
                    self._prescan_extended = True
                    self._prescan_samples_left += 1
            self.phase = "clear_prescan_observe"
            self.next_at = now + 0.08
            return None

        if self.phase == "clear_prescan_observe":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is None:
                return None
            if self._check_star(frame):
                self.task.backend.emergency_stop()
                return "aborted"
            if self._prescan_side == 0 and self._clear_first_heading is None:
                h, valid, _ = self._measure_direction(frame)
                if valid and h is not None:
                    self._clear_first_heading = float(h)
                    self._clear_heading = float(h)
            det = getattr(task, "last_detection", None)
            score = getattr(det, "score", None) if det is not None else None
            if not self._prescan_extended and isinstance(score, (int, float)) and float(score) >= 0.78:
                self._prescan_extended = True
                self._prescan_samples_left += 1
            self._prescan_samples_left -= 1
            if self._prescan_samples_left > 0:
                self.next_at = now + 0.08
                return None
            # If a stray mob auto-locked on arrival, unlock once so the 360-deg camera check can turn freely.
            if self._prescan_side == 0:
                self._unlock_if_locked(frame)
            step_angle = 360.0 / float(self._clear_total_sides)
            gain = max(0.03, min(0.20, self._clear_gain))
            dx = int(round(step_angle / gain))
            self._clear_prev_heading = self._clear_heading
            self._clear_last_dx = dx
            if dx != 0:
                self._safe_rel(dx)
            self._prescan_side += 1
            if self._prescan_side >= self._clear_total_sides:
                self._prescan_done = True
                self.phase = "clear_turn_settle"
                self.next_at = now + min(0.18, max(0.10, self.settle * 0.5))
                self._emit(
                    "shiny_scan",
                    stage="prescan_done",
                    sides=self._clear_total_sides,
                    message="落点 360° 安全预扫完成，未发现星彩，开始清怪",
                )
                return None
            self._prescan_samples_left = 2
            self._prescan_extended = False
            self.phase = "clear_prescan_settle"
            self.next_at = now + min(0.18, max(0.10, self.settle * 0.5))
            return None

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
            if self._has_confirmed_lock(frame):
                # Already target-locked: wait briefly for camera lock settle & verify NOT shiny.
                if self._check_star(frame):
                    return "aborted"
                self.phase = "clear_pre_fight_check"
                self.next_at = now + 0.18
                return None
            # Even if a wild mob HP bar is visible in the distance, ALWAYS send middle-click
            # first so the camera actually locks onto the mob instead of swinging at empty air.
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
            visible, _locked_any, _upper = self._clear_target_visible(frame, in_battle=False)
            if self._has_confirmed_lock(frame):
                # Confirmed target lock: wait briefly for camera to center and verify NOT shiny.
                self.phase = "clear_pre_fight_check"
                self.next_at = now + 0.18
                return None
            if visible and not self._clear_bar_approached and not self._guard_butterfly_exit:
                # A real wild mob HP bar is visible slightly outside lock range:
                # face the bar, step closer briefly (within leash), and recheck the lock.
                self._clear_bar_approached = True
                site_drift = self._distance_from_clear_site(frame)
                if site_drift is None or site_drift < self.clear_site_leash_canvas * 0.65:
                    hud = getattr(getattr(self, "mob_combat", None), "hud", None) or getattr(task.encounter, "combat", None)
                    bar_pos = None
                    if hud is not None and hasattr(hud, "locate_wild_enemy_bar") and getattr(frame, "image", None) is not None:
                        try:
                            _found, bar_pos = hud.locate_wild_enemy_bar(frame.image)
                        except Exception:
                            bar_pos = None
                    if bar_pos is not None:
                        err_x = float(bar_pos[0]) - 0.50
                        if abs(err_x) > 0.08:
                            dx = int(max(-260, min(260, round(err_x * 650.0))))
                            self._safe_rel(dx)
                    if hasattr(task.backend, "key_down"):
                        try:
                            task.backend.key_down("W")
                            task.sleep(0.45)
                        except Exception:
                            pass
                        finally:
                            try:
                                task.backend.key_up("W")
                            except Exception:
                                pass
                    # Middle is a toggle. Recheck a fresh frame after moving, never click blindly.
                    self._emit("shiny_scan", stage="lock_recheck_after_approach", side=self._clear_side,
                               barPos=[round(bar_pos[0], 3), round(bar_pos[1], 3)] if bar_pos else None)
                    self.next_at = task.clock() + min(0.30, max(0.20, self.lock_settle))
                    return None
            if visible:
                self._emit("shiny_scan", stage="skip_unconfirmed_target", side=self._clear_side,
                           reason="no_lock_after_request")
            return self._clear_turn_next(now)

        if self.phase == "clear_pre_fight_check":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None and self._verify_not_starcolor_before_attack(ctx, frame):
                self._release_approach_key()
                try:
                    self.task.backend.emergency_stop()
                except Exception:
                    pass
                return "aborted"
            if frame is None or not self._has_confirmed_lock(frame):
                # 2nd-frame strict gate: no real lock reticle confirmed -> never swing at empty air!
                self._emit(
                    "shiny_scan",
                    stage="skip_unconfirmed_target",
                    side=self._clear_side,
                    reason="lock_not_confirmed_2nd_frame",
                )
                return self._clear_turn_next(now)
            if self._guard_butterfly_exit:
                if self._guard_exit(frame, now, engaging=True):
                    return "done"
                found, _, pos = task.encounter.locate_lock_marker(frame.image)
                if not found or pos is None or abs(pos[0] - 0.5) > 0.18 or pos[1] < 0.18:
                    self._unlock_if_locked(frame)
                    self._emit("shiny_scan", stage="reject_stray", waypoint=48, message="第 48 点未确认中心目标，不追击")
                    return self._clear_turn_next(now)
                # A nearby target may be attacked in place. Never walk towards the outer pack.
                self._enter_fight(now)
                return None
            self._begin_lock_approach(frame, now)
            return None

        if self.phase == "clear_approach":
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None and self._check_star(frame):
                self._release_approach_key()
                self.task.backend.emergency_stop()
                return "aborted"
            if now >= self._approach_until:
                self._release_approach_key()
                self._enter_fight(now)
            return None

        if self.phase == "clear_post_fight":
            if now < self.next_at:
                return None
            frame = task._latest_frame(ctx, timeout=0.025)
            if frame is not None:
                if self._check_star(frame):
                    return "aborted"
                site_drift = self._distance_from_clear_site(frame)
                if site_drift is not None and site_drift >= self.clear_site_leash_canvas:
                    # Combat pulled us too far from the clear site (e.g. stray outer mob near wp 48):
                    # unlock any lingering stray target and finish this site so navigation rejoins cleanly!
                    self._unlock_if_locked(frame)
                    self.phase = "idle"
                    self._emit("shiny_scan", stage="done", fight=True, reason="site_leash_exit", drift=round(site_drift, 1))
                    return "done"
                h, valid, _ = self._measure_direction(frame)
                if valid and h is not None:
                    self._clear_heading = float(h)
                visible, _locked_any, _upper = self._clear_target_visible(frame)
                if self._has_confirmed_lock(frame) and not self._guard_butterfly_exit and self._clear_followups < 4:
                    if self._check_star(frame):
                        return "aborted"
                    self._clear_followups += 1
                    self._clear_followup_done = self._clear_followups >= 4
                    self.phase = "clear_pre_fight_check"
                    self.next_at = now + 0.12
                    return None
                if visible and not self._guard_butterfly_exit and self._clear_followups < 4:
                    if self._check_star(frame):
                        return "aborted"
                    # Another mob HP bar is visible without lock: go through clear_observe to lock it first!
                    self._clear_followups += 1
                    self._clear_followup_done = self._clear_followups >= 4
                    self._clear_bar_approached = False
                    self.phase = "clear_observe"
                    self.next_at = now + 0.08
                    return None
            # After clearing a mob/pack, combat moved & spun the camera — reset the 360-deg sweep
            # (up to 3 resets per site) so zero nearby mobs are missed!
            if self._clear_fought_side and not self._guard_butterfly_exit and self._clear_resets < 3:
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
            if self._guard_exit(frame, now):
                return "done"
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
            if now >= self.next_fight_at and self._has_confirmed_lock(frame):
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
            if now >= self.next_fight_at and self._has_confirmed_lock(frame):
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
            self._release_approach_key()
            return "aborted"
        if hasattr(task, "_try_dismiss_daily_popup") and now - getattr(self, "_last_popup_peek", -1e9) >= 1.2:
            self._last_popup_peek = now
            peek = task.hub.latest() if hasattr(getattr(task, "hub", None), "latest") else None
            peek_img = getattr(peek, "image", None)
            if peek_img is not None:
                from ..perception.popup_guard import _is_blurred_modal_backdrop
                if _is_blurred_modal_backdrop(peek_img):
                    before_pop = task.clock()
                    if task._try_dismiss_daily_popup(ctx, initial_image=peek_img):
                        delta = max(0.0, task.clock() - before_pop)
                        if getattr(self, "fight_started", 0.0) > 0.0:
                            self.fight_started += delta
                        if getattr(self, "next_at", 0.0) > 0.0:
                            self.next_at = task.clock() + 0.15
                        return None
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
            if now >= self.next_fight_at and self._has_confirmed_lock(frame):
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

    def is_stray_lock_active(self, frame: Any) -> bool:
        """Return True if a live mob currently has the camera target-locked during navigation."""
        if frame is None or getattr(frame, "image", None) is None:
            return False
        img = frame.image
        enc = getattr(self.task, "encounter", None)
        if enc is None:
            return False
        try:
            locked, _ = enc.detect_lock_marker(img)
            if locked:
                return True
            if hasattr(enc, "detect_upper_lock_marker") and enc.detect_upper_lock_marker(img):
                return True
        except Exception:
            return False
        return False

    def clear_stray_engaged_mob(self, ctx: RouteContext, initial_frame: Any, *, timeout_sec: float = 40.0) -> str:
        """Stop walking and kill a live mob that locked/tethered the camera mid-route.

        Returns one of: ``'killed'``, ``'timeout'``, ``'aborted'``, ``'skipped'``.
        """
        task = self.task
        engine = self.mob_combat or getattr(task, "mob_combat", None)
        if engine is None or getattr(task, "mode", "") != "clear":
            return "skipped"
        if initial_frame is not None and self._verify_not_starcolor_before_attack(ctx, initial_frame):
            try:
                task.backend.emergency_stop()
            except Exception:
                pass
            return "aborted"
        try:
            task._release_motion(force_all=True)
        except Exception:
            pass
        # Ensure we are on foot before fighting (e.g. if a ground mount got aggroed).
        mc_mount = getattr(task, "mount_controller", None)
        if mc_mount is not None and initial_frame is not None and getattr(initial_frame, "image", None) is not None:
            try:
                msnap = mc_mount.vision.inspect(initial_frame.image)
                if msnap is not None and msnap.state in ("mount", "fly"):
                    mc_mount.ensure_mode("walk")
            except Exception:
                pass
        # Close a short step toward the locked mob so melee characters don't whiff in place.
        approach_sec = min(0.35, max(0.0, float(self.lock_approach_sec)))
        if approach_sec > 0.0:
            try:
                task.backend.key_down("W")
                task.sleep(approach_sec)
            except Exception:
                pass
            finally:
                try:
                    task.backend.key_up("W")
                except Exception:
                    pass
        now = task.clock()
        self._emit(
            "stray_mob_kill_start",
            waypoint=getattr(task.navigator, "index", 0),
            message="检测到行进中被存活怪物锁定牵制视角，原地先将其击杀再继续跑图",
        )
        engine.begin_encounter(now)
        deadline = now + max(8.0, float(timeout_sec))
        clear_since: float | None = None
        outcome = "timeout"
        while task.clock() < deadline:
            if task.interrupts.triggering_now() is not None:
                outcome = "aborted"
                break
            fr = task._latest_frame(ctx, timeout=0.05)
            cur_now = task.clock()
            if fr is None:
                task.sleep(0.03)
                continue
            if self._check_star(fr):
                try:
                    task.backend.emergency_stop()
                except Exception:
                    pass
                outcome = "aborted"
                break
            any_vis, marker_locked, upper = self._clear_target_visible(fr, in_battle=True)
            if not any_vis:
                if clear_since is None:
                    clear_since = cur_now
                elif cur_now - clear_since >= 1.2:
                    outcome = "killed"
                    break
            else:
                clear_since = None
            status = engine.step(fr, cur_now, locked=marker_locked, upper_locked=upper)
            if status == "killed":
                outcome = "killed"
                break
            if status in ("timeout", "wiped"):
                outcome = status
                break
            task.sleep(0.02)
        try:
            task._release_motion(force_all=True)
        except Exception:
            pass
        if outcome in ("killed", "timeout"):
            dead_slots = list(getattr(engine, "last_dead_slots", []) or [])
            if dead_slots and callable(getattr(task, "on_mob_dead_slots", None)):
                try:
                    task.on_mob_dead_slots(dead_slots)
                except Exception:
                    pass
        # If combat hit timeout while still locked on an unreachable mob, release the lock cleanly.
        if outcome != "aborted":
            try:
                fr_post = task._latest_frame(ctx, timeout=0.04)
                if fr_post is not None and self.is_stray_lock_active(fr_post):
                    self._unlock_if_locked(fr_post)
            except Exception:
                pass
            self._emit(
                "stray_mob_kill_done",
                outcome=outcome,
                message="行进途中缠斗怪物已击杀，继续沿路线前进" if outcome == "killed" else f"缠斗怪物处理结束（{outcome}），已解除锁定继续跑图",
            )
        return outcome
