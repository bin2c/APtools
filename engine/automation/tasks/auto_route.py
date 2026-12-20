"""Auto route task: locate on the 8192 map, Pure-Pursuit follow, Route V2 segments and safety.

Every HFSM state has a timeout recovery. Motion/input goes through InputBackend
(KeyGuard); route V2 adds mount/flight preparation, altitude anchors, segment
actions (collect/scan/fight hooks) and lost-lock 3 s protection with cutscene wait.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any, Callable

from ..backends.session_bridge import SessionBridge
from ..core.checkpoint import CheckpointStore
from ..core.config_schema import default_store
from ..core.frame_guard import DEFAULT_MAX_AGE_SEC, FrameGate
from ..core.hfsm import Hfsm, StateSpec
from ..core.interrupts import InterruptManager, InterruptPriority, InterruptRequest
from ..core.navigator import Pose, Route
from ..perception.combat_hud import CombatHud
from ..perception.encounter_vision import EncounterVision
from ..perception.heading import camera_from_frame
from .route_actions import CollectAction
from .route_context import RouteContext, TaskResult
from .route_safety import RouteSafetyController
from .route_v2 import RouteV2Support

__all__ = ["AutoRouteTask", "RouteContext", "TaskResult"]


def _fix_confidence(fix: Any) -> float | None:
    """Strict confidence semantics for real LocatorFix objects."""
    value = getattr(fix, "confidence", None)
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return max(0.0, min(1.0, value))


class AutoRouteTask:
    def __init__(
        self,
        *,
        hub: Any,
        locator: Any,
        backend: Any,
        route: Route,
        config: dict | None = None,
        nav_config: dict | None = None,
        checkpoints: CheckpointStore | None = None,
        bridge: SessionBridge | None = None,
        interrupts: InterruptManager | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        teleport_handler: Callable[[Pose | None], Any] | None = None,
        start_teleport_handler: Callable[[Pose | None], Any] | None = None,
        beacon_teleport_handler: Callable[[str, Pose | None], Any] | None = None,
        mount_controller: Any | None = None,
        task_name: str = "自动跑图",
        task_id: str | None = None,
        on_event: Callable[[str, dict], None] | None = None,
        hold_on_interrupt: bool = False,
        pre_tick_hook: Callable[[RouteContext], None] | None = None,
        control_v2: bool = False,
        scene_verifier: Any | None = None,
    ):
        self.hub = hub
        self.control_v2 = bool(control_v2)
        self.scene_verifier = scene_verifier
        self.control_failure: str | None = None
        self.lease_touch: Callable[[], None] | None = None
        self.locator = locator
        self.backend = backend
        self.route = route
        self.cfg = config or default_store().load("tasks")
        self.nav_cfg = nav_config or default_store().load("navigation")
        self.route_cfg = self.cfg["route"]
        self.checkpoints = checkpoints
        self.bridge = bridge or None
        self.interrupts = interrupts or InterruptManager(clock=clock)
        self.clock = clock
        self.sleep = sleep
        self.teleport_handler = teleport_handler
        self.start_teleport_handler = start_teleport_handler
        self.beacon_teleport_handler = beacon_teleport_handler
        self.mount_controller = mount_controller
        self.task_name = task_name
        self.task_id = task_id or f"{self.cfg['checkpoint']['task_prefix']}:route:{route.id}"
        self.on_event = on_event
        self.hold_on_interrupt = bool(hold_on_interrupt)
        self.pre_tick_hook = pre_tick_hook
        self.combat_hud = CombatHud(clock=clock)
        self.encounter = EncounterVision(self.nav_cfg)
        round_cfg = self.nav_cfg.get("round005", {}) if isinstance(self.nav_cfg, dict) else {}
        self.frame_max_age_sec = float(round_cfg.get("frame_max_age_sec", DEFAULT_MAX_AGE_SEC))
        self.frame_gate = FrameGate(max_age_sec=self.frame_max_age_sec, clock=clock)
        from ..core.navigator import Navigator
        self._next_turn_probe = float('-inf')
        self.navigator = Navigator(self.nav_cfg, clock=clock, control_v2=self.control_v2)
        self.navigator.set_route(route)
        self.safety = RouteSafetyController(self)
        self.v2 = RouteV2Support(self)
        self._collect_action: CollectAction | None = None
        self.hfsm = self._build_hfsm()
        self._held_forward = False
        self._held_sprint = False
        self._held_strafe: str | None = None
        self._last_report = float("-inf")
        self._last_save = float("-inf")
        self._last_alert_at = float("-inf")
        self.last_result: TaskResult | None = None
    # -- keys / motion ---------------------------------------------------
    def _release_motion(self, *, force_all: bool = False) -> None:
        try:
            if self._held_strafe:
                try:
                    self.backend.key_up(self._held_strafe)
                except Exception:
                    pass
                self._held_strafe = None
            if self._held_sprint:
                self.backend.key_up(self.nav_cfg["follow"]["sprint_key"])
                self._held_sprint = False
            if self._held_forward:
                self.backend.key_up(self.nav_cfg["follow"]["forward_key"])
                self._held_forward = False
            if force_all:
                self.backend.keyguard.release_all()
        except Exception:
            try:
                self.backend.keyguard.release_all()
            except Exception:
                pass
    def _set_key(self, name: str, down: bool, attr: str) -> None:
        if getattr(self, attr) == down:
            return
        if down:
            self.backend.key_down(name)
        else:
            self.backend.key_up(name)
        setattr(self, attr, down)
    def _apply_motion(self, cmd) -> None:
        follow = self.nav_cfg["follow"]
        self._set_key(follow["forward_key"], bool(cmd.forward), "_held_forward")
        self._set_key(follow["sprint_key"], bool(cmd.forward and cmd.sprint), "_held_sprint")
        if cmd.yaw_delta:
            total = int(cmd.yaw_delta)
            if abs(total) <= 90:
                self.backend.move_rel(total, 0)
            else:
                steps = max(2, min(6, (abs(total) + 79) // 80))
                sent = 0
                for idx in range(steps):
                    part = (total - sent) if idx == steps - 1 else int(round(total / steps))
                    if part:
                        self.backend.move_rel(part, 0)
                        sent += part
                    if idx < steps - 1:
                        self.sleep(0.008)
            # Camera yaw alone may leave the stationary player arrow unchanged.
            # Sample movement once per fresh turn, never hold W while waiting.
            if (not self.control_v2 and not cmd.forward and self.clock() >= self._next_turn_probe
                    and self.interrupts.triggering_now() is None):
                self._next_turn_probe = self.clock() + 0.45
                self.backend.tap_key(follow["forward_key"], hold=0.14)
                cmd.extra["turnProbe"] = True
    # -- infrastructure --------------------------------------------------
    def _emit(self, state: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(state, fields)
            except Exception:
                pass
        if self.bridge is not None:
            try:
                self.bridge.send_status(state, task="auto_route", taskId=self.task_id, **fields)
            except Exception:
                pass
    def _blackbox(self, reason: str, extra: dict | None = None) -> None:
        try:
            if hasattr(self.hub, "trigger_blackbox"):
                self.hub.trigger_blackbox(reason, {"task": self.task_name, "stateStack": self.hfsm.stack(), **(extra or {})})
        except Exception:
            pass
    def _detail(self, ctx: RouteContext, extra: dict | None = None) -> dict:
        pose = {"x": round(ctx.pose.x, 2), "y": round(ctx.pose.y, 2), "heading": ctx.pose.heading} if ctx.pose else None
        return {"routeId": self.route.id, "routeName": self.route.name, "region": self.route.region, "roundsCompleted": self.navigator.rounds_completed, "waypointIndex": self.navigator.index, "pose": pose, "startAligned": ctx.start_aligned, **(extra or {})}
    def _save(self, ctx: RouteContext, state: str, *, force: bool = False, extra: dict | None = None) -> None:
        now = self.clock()
        if not force and now - self._last_save < float(self.cfg["telemetry"]["checkpoint_every_progress_sec"]):
            return
        self._last_save = now
        detail = self._detail(ctx, extra)
        if self.checkpoints is not None:
            try:
                self.checkpoints.save(self.task_id, self.task_name, self.navigator.index, len(self.route.waypoints), state, detail,
                                      detail_max_chars=int(self.cfg["checkpoint"]["detail_max_chars"]))
            except Exception:
                pass
        if self.bridge is not None:
            try:
                self.bridge.send_checkpoint(self.task_id, self.task_name, self.navigator.index, len(self.route.waypoints), state,
                                            json.dumps(detail, ensure_ascii=False))
            except Exception:
                pass
    # -- frame/locate/follow --------------------------------------------
    def _latest_frame(self, ctx: RouteContext, timeout: float = 0.05):
        frame = self.hub.latest()
        if frame is None or frame.seq <= ctx.last_seq:
            frame = self.hub.wait_next(ctx.last_seq, timeout=timeout)
        if frame is None or frame.seq <= ctx.last_seq:
            return None
        ctx.last_seq = frame.seq
        self.frame_gate.observe(frame)
        now = self.clock()
        ok, reason = self.frame_gate.accept_frame(frame, now)
        if not ok:
            ctx.last_frame_reason = reason
            self._emit("frame_rejected", reason=reason, seq=int(getattr(frame, "seq", -1)),
                       source=str(getattr(frame, "source", "")), age=round(now - float(getattr(frame, "ts", now)), 3))
            return None
        ctx.frame = frame
        ctx.last_frame_reason = "ok"
        ctx.last_fresh_frame_at = now
        # Only a fresh, trusted, new frame may renew the held-input lease.
        if self.lease_touch is not None:
            try:
                self.lease_touch()
            except Exception:
                pass
        return frame
    def _is_cutscene(self, frame: Any) -> bool:
        self._scene_hint = self.combat_hud.loading_reason(frame.image)
        if not self._scene_hint:
            skip, ratio = self.encounter.detect_skip_button(frame.image)
            if skip:
                self._scene_hint = "skip_pixels"
                self._skip_ratio = round(float(ratio), 4)
        return bool(self._scene_hint)

    def _route_observation(self, frame):
        """Check ambiguous overlays against the current minimap, never a prior fix."""
        self._scene_hint, self._skip_ratio = "", 0.0
        suspect = self._is_cutscene(frame)
        if suspect and self._scene_hint in ("empty_frame", "loading_banner"):
            return True, None
        if suspect and self._scene_hint == "dark_center" and frame.image[::12, ::12].max() < 24:
            return True, None
        fix = self.locator.locate(frame.image, ts=frame.ts)
        if not suspect:
            return False, fix
        quality = _fix_confidence(fix)
        minimum = getattr(self.locator, "tracking_min_score", 0.55) if self._scene_hint == "skip_pixels" else 0.55
        trusted = (quality is not None and quality >= minimum and fix.region == self.route.region
                   and getattr(fix, "ts", frame.ts) == frame.ts
                   and math.isfinite(fix.x) and math.isfinite(fix.y))
        if trusted:
            if self.clock() - getattr(self, "_last_scene_override", -1e9) >= 8:
                self._last_scene_override = self.clock()
                self._emit("minimap_confirmed", reason=self._scene_hint, skipRatio=self._skip_ratio,
                           confidence=quality, message="小地图定位有效，继续跟随路线")
            return False, fix
        # A visible minimap with weak positioning needs a normal relock, not a 45s wait.
        visible = getattr(getattr(self.locator, "tracker", None), "visible", False)
        return not (self._scene_hint == "skip_pixels" and visible), None

    def _state_locate_enter(self, ctx: RouteContext) -> None:
        self._release_motion()
        now = self.clock()
        ctx.locate_started_at = now
        if ctx.pose is None and ctx.last_fix_wall == float("-inf"):
            ctx.last_fix_wall = now
        self._emit("locating", round=self.navigator.rounds_completed + 1)
    def _state_locate_tick(self, ctx: RouteContext) -> str | None:
        frame = self._latest_frame(ctx, timeout=0.025)
        if frame is None:
            return None
        token = self.frame_gate.begin_recognition()
        waiting, fix = self._route_observation(frame)
        if waiting:
            self._release_motion(force_all=True)
            ctx.locate_started_at = self.clock()
            return None
        if fix is None:
            return None
        ok, reason = self.frame_gate.accept_recognition(token, frame, self.clock())
        if not ok:
            self._emit("locate_discarded", reason=reason, seq=int(getattr(frame, "seq", -1)))
            return None
        quality = _fix_confidence(fix)
        if quality is None:
            self._emit("locate_discarded", reason="invalid_confidence", seq=int(getattr(frame, "seq", -1)))
            return None
        if ctx.expected_anchor is not None:
            anchor = ctx.expected_anchor
            gap = ((fix.x - float(anchor["x"]))**2 + (fix.y - float(anchor["y"]))**2)**0.5
            # ROUND-005 uses world-unit strict spawn tolerance (~3 world units) when enabled.
            scale = 8192.0 / (2100.0 if self.route.region == "xysg" else (2500.0 if self.route.region == "fls" else 2100.0))
            max_gap = float(self.nav_cfg.get("round005", {}).get("start_landing_tolerance_world", 3.0)) * scale if self.control_v2 else 180.0
            if (fix.region and fix.region != self.route.region) or not (gap <= max_gap):
                if self.control_v2:
                    ctx.alignment_failed = True
                    self._emit("start_align", stage="unverified", reason="landing_too_far" if gap > max_gap else "landing_region_mismatch",
                               distance=round(gap, 1), nextStep="已停止移动，请检查起点传送与地图样本")
                return None
            ctx.expected_anchor = None
            ctx.start_aligned = True
            self.frame_gate.bump("teleport", at_seq=ctx.last_seq)
            self._emit("start_align", stage="verified", distance=round(gap, 1), nextStep="开始沿路线移动")
        if fix.region and self.route.region and fix.region != self.route.region:
            self.frame_gate.invalidate_inflight("region_mismatch")
            self._emit("locating", message=f"当前在 {fix.region}，但所选路线属于 {self.route.region}，请切换对应区域路线或传送到起点", region=fix.region)
            return None
        now = self.clock()
        ctx.pose = Pose(float(fix.x), float(fix.y), fix.heading, now, quality)
        ctx.last_fix_wall = now
        ctx.locate_timeouts = 0
        if ctx.rejoin_on_locate:
            self.navigator.notify_relocated(ctx.pose)
            ctx.rejoin_on_locate = False
        self._emit("following", round=self.navigator.rounds_completed + 1, waypoint=self.navigator.index, region=fix.region)
        return "follow"
    def _state_locate_timeout(self, ctx: RouteContext) -> str:
        ctx.locate_timeouts += 1
        if ctx.locate_timeouts >= 3 and ctx.expected_anchor is not None:
            ctx.alignment_failed = True
            self._emit("start_align", stage="unverified")
            return "locate"
        if ctx.locate_timeouts >= 2:
            self._blackbox("locator_timeout", {"attempts": ctx.locate_timeouts})
        self._emit("locating", message="正在重新定位", attempts=ctx.locate_timeouts)
        return "locate"
    def _state_follow_enter(self, ctx: RouteContext) -> None:
        if ctx.pose is not None:
            self.navigator.reset_progress(ctx.pose, self.clock())
        self._last_report = float("-inf")
    def _lost_lock_tick(self, ctx: RouteContext, now: float) -> str | None:
        lock_timeout = float(self.nav_cfg["locator"].get("lock_loss_timeout_sec", 3.0))
        self._release_motion()
        if ctx.pose is None:
            return "locate"
        if now - ctx.last_fix_wall >= lock_timeout:
            self._release_motion(force_all=True)
            return "lost_lock"
        return None
    def _state_follow_tick(self, ctx: RouteContext) -> str | None:
        now = self.clock()
        frame = self._latest_frame(ctx, timeout=0.075)
        if frame is None:
            # No fresh trusted frame: stop motion, never renew the lease, never advance altitude time.
            self.v2.pause_altitude()
            self._release_motion()
            if ctx.pose is None:
                return "locate"
            if now - ctx.last_fix_wall >= float(self.nav_cfg["locator"].get("lock_loss_timeout_sec", 3.0)):
                self._release_motion(force_all=True)
                return "lost_lock"
            return None
        token = self.frame_gate.begin_recognition()
        waiting, fix = self._route_observation(frame)
        if waiting:
            # Cutscene overlays hide the minimap: release movement but do not count as stuck.
            self.v2.pause_altitude()
            self._release_motion()
            if ctx.pose is None:
                return "locate"
            if now - ctx.last_fix_wall >= float(self.nav_cfg["locator"].get("lock_loss_timeout_sec", 3.0)):
                return "lost_lock"
            return None
        now = self.clock()
        ok, reason = self.frame_gate.accept_recognition(token, frame, now)
        if not ok:
            self._emit("locate_discarded", reason=reason, seq=int(getattr(frame, "seq", -1)))
            self.v2.pause_altitude()
            self._release_motion()
            if ctx.pose is None:
                return "locate"
            if now - ctx.last_fix_wall >= float(self.nav_cfg["locator"].get("lock_loss_timeout_sec", 3.0)):
                self._release_motion(force_all=True)
                return "lost_lock"
            return None
        quality = _fix_confidence(fix) if fix is not None else None
        if fix is not None and quality is not None and (not fix.region or fix.region == self.route.region):
            ctx.pose = Pose(float(fix.x), float(fix.y), fix.heading, now, quality)
            ctx.last_fix_wall = now
        else:
            self.v2.pause_altitude()
            missing = self._lost_lock_tick(ctx, now)
            if missing is not None:
                return missing
            return None
        if ctx.pose is None:
            return "locate"
        previous_segment = ctx.prepared_segment_key
        if not self.v2.prepare(ctx):
            self._release_motion()
            return None
        if self.route.is_v2:
            if previous_segment != ctx.prepared_segment_key:
                now = self.clock()
                self.navigator.reset_progress(ctx.pose, now)
                ctx.last_fix_wall = now
                self._next_turn_probe = float("-inf")
                if self.control_v2 and self.mount_controller is not None:
                    # Mount animations consume frames and can rotate the camera.
                    self.frame_gate.bump("mount", at_seq=ctx.last_seq)
                    return None
            self.v2.trigger_altitude(ctx)
            seg_pos = self.v2.reached_segment_end(ctx)
            if seg_pos is not None:
                ctx.active_segment_pos = seg_pos
                return "segment_action"
        camera_deg, camera_quality, camera_edges = camera_from_frame(frame, self.locator)
        now = self.clock()
        if self.control_v2 and not self.frame_gate.accept_recognition(token, frame, now)[0]:
            self.v2.pause_altitude()
            self._release_motion()
            return None
        cmd = self.navigator.update(ctx.pose, frame if self.control_v2 else frame.image, now, camera_deg=camera_deg,
                                   camera_quality=camera_quality, camera_edges_supported=camera_edges)
        ctx.last_cmd = cmd
        if self.route.is_v2 and self.control_v2:
            self.v2.tick_altitude(ctx, frame)
            if self.control_failure or not self.frame_gate.accept_recognition(token, frame, self.clock())[0]:
                self.v2.pause_altitude()
                self._release_motion()
                return None
        if cmd.escape == "jump":
            return "escape_jump"
        if cmd.escape in ("strafe_left", "strafe_right"):
            keys = self.nav_cfg["stuck"]["strafe_keys"]
            ctx.strafe_key = keys[0] if cmd.escape == "strafe_left" else keys[-1]
            return "escape_strafe"
        if cmd.escape == "teleport":
            return "escape_teleport"
        if self.route.is_v2:
            # V2 rounds are completed by segment-action completion, not raw waypoint arrival.
            if cmd.escape is None:
                if (self.control_v2 and self.v2.flight is not None
                        and self.navigator.progress.pending_event and not self.v2.flight.moving_lift):
                    # No yaw was sent for this observation. Discard pending predictions.
                    if self.navigator.steering.pending_counts:
                        self.navigator.steering.reset(keep_gain=True, reason="hover")
                    self._release_motion()
                    return None
                self._apply_motion(cmd)
                self._report_follow(ctx, cmd, now)
            return None
        if cmd.finished:
            self._on_round_complete(ctx)
            if self.navigator.rounds_completed >= getattr(self, "_max_rounds", 1):
                ctx.done = True
                self.hfsm.finish(ctx)
                return None
            if not self.route.loop:
                self.navigator.finished = False
                self.navigator.index = 0
                self.navigator.pid.reset()
                self.navigator.stuck_detector.reset()
            return None
        if cmd.round_complete:
            self._on_round_complete(ctx)
            if self.navigator.rounds_completed >= getattr(self, "_max_rounds", 1):
                ctx.done = True
                self.hfsm.finish(ctx)
                return None
        self._apply_motion(cmd)
        self._report_follow(ctx, cmd, now)
        self._save(ctx, "RUNNING")
        return None
    def _report_follow(self, ctx: RouteContext, cmd, now: float) -> None:
        ctx.follow_errors = 0
        if now - self._last_report >= float(self.route_cfg["progress_report_sec"]):
            self._last_report = now
            progress = getattr(self.navigator, "progress", None)
            extra = {
                "crossTrack": round(progress.cross_track, 2) if progress is not None else None,
                "effectiveS": round(progress.best_effective_s, 2) if progress is not None else None,
                "pendingEvent": progress.pending_event if progress is not None else None,
                "stalledSec": round(progress.stalled_sec, 2) if progress is not None else None,
                "lap": progress.lap if progress is not None else 0,
                "mode": progress.current_leg().mode if progress is not None else None,
                "algorithm": "round005-v2.0" if self.control_v2 else "legacy-pre-round005",
            }
            self._emit("following", round=self.navigator.rounds_completed + 1, waypoint=self.navigator.index,
                       totalWaypoints=len(self.route.waypoints), pose=[round(ctx.pose.x, 1), round(ctx.pose.y, 1)],
                       heading=round(ctx.pose.heading, 1) if ctx.pose.heading is not None else None,
                       distance=cmd.distance_to_target, headingError=cmd.heading_error_deg,
                       yaw=cmd.yaw_delta, forward=cmd.forward, turnProbe=cmd.extra.get("turnProbe", False),
                       message="正在沿路线移动", **extra)
        if self.bridge is not None:
            try:
                jpeg = self.hub.latest_jpeg(max_long_side=640, quality=60)
                if jpeg:
                    self.bridge.send_pip(jpeg)
            except Exception:
                pass
        self._save(ctx, "RUNNING")
    def _state_follow_exit(self, ctx: RouteContext) -> None:
        self._release_motion()
    def _state_follow_timeout(self, ctx: RouteContext) -> str:
        self._release_motion()
        if ctx.error is not None:
            import traceback
            exc, ctx.error = ctx.error, None
            self.v2.pause_altitude()
            self._release_motion(force_all=True)
            if getattr(self.backend, "focus_lost", False):
                self._emit("paused", reason=str(exc), message="失去焦点，请切回游戏窗口")
                return "follow"
            ctx.follow_errors += 1
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__, limit=6))
            self._emit("recovering", reason=type(exc).__name__, traceback=detail,
                       waypoint=self.navigator.index, attempts=ctx.follow_errors,
                       message=f"路点 {self.navigator.index} 跟随异常：{exc}")
            if ctx.follow_errors >= 3:
                self._blackbox("follow_exception", {"error": detail})
                self.control_failure = "follow_exception"
            return "follow"
        self._emit("recovering", message="路线状态超时，重新定位")
        return "locate"
    def _on_round_complete(self, ctx: RouteContext) -> None:
        detail = self._detail(ctx, {"roundComplete": True})
        self._save(ctx, "ROUND_COMPLETE", force=True, extra={"roundComplete": True})
        self._emit("round_complete", round=self.navigator.rounds_completed, totalRounds=getattr(self, "_max_rounds", 1))
    # -- segment action hooks (AutoShinyTask overrides scan/fight behavior) --
    def _start_segment_action(self, ctx: RouteContext, segment) -> str:
        if segment.action == "collect":
            self._collect_action = CollectAction(self)
            ctx.action_controller = "collect"
            return self._collect_action.start(ctx, segment)
        ctx.action_controller = "none"
        return "done"
    def _tick_segment_action(self, ctx: RouteContext) -> str | None:
        if ctx.action_controller == "collect" and self._collect_action is not None:
            return self._collect_action.tick(ctx)
        return "done"
    def _state_segment_action_enter(self, ctx: RouteContext) -> None:
        self._release_motion()
        self.v2.begin_action(ctx, ctx.active_segment_pos)
    def _state_segment_action_tick(self, ctx: RouteContext) -> str | None:
        return self.v2.tick_action(ctx)
    def _state_segment_action_timeout(self, ctx: RouteContext) -> str:
        return self.v2.action_timeout(ctx)
    def _state_paused_enter(self, ctx: RouteContext) -> None:
        self._release_motion(force_all=True)
        self.frame_gate.bump("paused", at_seq=ctx.last_seq)
        if self.control_v2:
            self.v2.pause_altitude()
            if getattr(self.navigator, "steering", None) is not None:
                self.navigator.steering.reset(keep_gain=True, reason="paused")
            if getattr(self.navigator, "heading_estimator", None) is not None:
                self.navigator.heading_estimator.reset("paused")
        self._emit("paused", round=self.navigator.rounds_completed + 1)
    def _state_paused_tick(self, ctx: RouteContext) -> str | None:
        if self.interrupts.triggering_now() is not None:
            return None
        if self.route.is_v2: ctx.completed_action_keys.clear(); ctx.prepared_segment_key = None
        self.v2._prepare_attempts.clear()
        self.frame_gate.bump("resume", at_seq=ctx.last_seq)
        self._emit("following", round=self.navigator.rounds_completed + 1)
        if ctx.pose is None:
            return "locate"
        return "follow"
    def _state_paused_timeout(self, ctx: RouteContext) -> str:
        self._release_motion(force_all=True)
        self._emit("paused", heartbeat=True, round=self.navigator.rounds_completed + 1)
        return "paused"
    def _build_hfsm(self) -> Hfsm:
        timeouts = self.route_cfg["state_timeouts"]
        safety = self.safety
        initial = "start_align" if ((self.route.start_teleport_steps or self.route.start_teleport_id) and self.start_teleport_handler) else "locate"
        states = [
            StateSpec("start_align", safety.start_align_tick, float(self.route_cfg.get("start_align_timeout_sec", 30.0)),
                      safety.start_align_timeout, on_enter=safety.start_align_enter),
            StateSpec("locate", self._state_locate_tick, timeouts["locate"], self._state_locate_timeout, on_enter=self._state_locate_enter),
            StateSpec("follow", self._state_follow_tick, timeouts["follow"], self._state_follow_timeout,
                      on_enter=self._state_follow_enter, on_exit=self._state_follow_exit),
            StateSpec("lost_lock", safety.lost_lock_tick, float(timeouts.get("lost_lock", 60.0)), safety.lost_lock_timeout,
                      on_enter=safety.lost_lock_enter),
            StateSpec("segment_action", self._state_segment_action_tick, float(timeouts.get("segment_action", 20.0)),
                      self._state_segment_action_timeout, on_enter=self._state_segment_action_enter),
            StateSpec("escape_jump", safety.jump_tick, timeouts["escape_jump"], safety.jump_timeout, on_enter=safety.jump_enter),
            StateSpec("escape_strafe", safety.strafe_tick, timeouts["escape_strafe"], safety.strafe_timeout,
                      on_enter=safety.strafe_enter, on_exit=safety.strafe_exit),
            StateSpec("escape_teleport", safety.teleport_tick, timeouts["escape_teleport"], safety.teleport_timeout,
                      on_enter=safety.teleport_enter),
            StateSpec("paused", self._state_paused_tick, timeouts["paused"], self._state_paused_timeout, on_enter=self._state_paused_enter),
        ]
        return Hfsm(f"route:{self.route.id}", states, initial, clock=self.clock)
    # -- preemption / hooks ----------------------------------------------
    def _pre_tick(self, ctx: RouteContext) -> None:
        if self.pre_tick_hook is not None:
            try:
                self.pre_tick_hook(ctx)
            except Exception:
                pass
        return None
    def _handle_high_interrupt(self, request: InterruptRequest, ctx: RouteContext) -> str:
        self._release_motion(force_all=True)
        self.frame_gate.bump("interrupt", at_seq=ctx.last_seq)
        self._emit("paused", reason=request.name, priority=int(request.priority), round=self.navigator.rounds_completed + 1)
        self._save(ctx, "SUSPENDED_CHECKPOINT", force=True,
                   extra={"interrupt": request.name, "priority": int(request.priority), "payload": request.payload})
        if request.priority >= InterruptPriority.EMERGENCY_STOP:
            return "break"
        if self.hold_on_interrupt:
            return "hold"
        return "break"
    def _on_interrupt(self, request: InterruptRequest, ctx: RouteContext, action: str) -> None:
        return None
    def _set_max_rounds(self, max_rounds: int) -> None:
        self._max_rounds = max(1, int(max_rounds))
    def _restore_checkpoint(self, ctx: RouteContext) -> dict | None:
        if self.checkpoints is None:
            return None
        try:
            record = self.checkpoints.load(self.task_id)
        except Exception:
            return None
        if not record:
            return None
        detail = record.get("detailParsed") or {}
        if record.get("state") in ("DONE",):
            return record
        rounds = max(0, int(detail.get("roundsCompleted", 0)))
        if rounds <= max(1, int(getattr(self, "_max_rounds", 1))):
            self.navigator.rounds_completed = rounds
            index = int(record.get("step_index", 0))
            if 0 <= index < len(self.route.waypoints):
                self.navigator.index = index
        ctx.start_aligned = bool(detail.get("startAligned")) or rounds > 0 or self.navigator.index > 0
        return record
    # -- public run ------------------------------------------------------
    def run(self, *, max_rounds: int | None = None, timeout_sec: float | None = None, stop_event: Any | None = None,
            resume: bool = True, max_ticks: int = 200_000) -> TaskResult:
        self._set_max_rounds(max_rounds if max_rounds is not None else int(self.route_cfg["default_max_rounds"]))
        if timeout_sec is None:
            timeouts = self.route_cfg["state_timeouts"]; timeout_sec = max(30.0, (sum(float(v) for v in timeouts.values()) + float(self.nav_cfg["follow"]["tick_sec"])) * max(1, self._max_rounds) + 30.0)
        started = self.clock()
        deadline = started + float(timeout_sec)
        ctx = RouteContext()
        if self.hfsm.initial == "start_align":
            self.navigator.set_route(self.route)
        elif resume:
            self._restore_checkpoint(ctx)
        self.hfsm.reset()
        self._emit("starting", route=self.route.id, routeName=self.route.name, region=self.route.region, totalRounds=self._max_rounds, routeType=self.route.type, segments=len(self.route.segments), isV2=self.route.is_v2)
        result_status = "deadline"
        ticks = 0
        waiting_focus = False
        exc_to_raise: BaseException | None = None
        try:
            while ticks < max_ticks:
                now = self.clock()
                if stop_event is not None and stop_event.is_set():
                    result_status = "stopped"; break
                if now >= deadline:
                    result_status = "deadline"
                    break
                # The held-input lease is touched only by a fresh accepted frame inside _latest_frame;
                # a stalled capture source must let the 650 ms lease expire and release keys.
                self._pre_tick(ctx)
                request = self.interrupts.triggering_now()
                if request is not None:
                    was_paused = self.hfsm.current == "paused"
                    action = self._handle_high_interrupt(request, ctx) if not was_paused else "hold"
                    if was_paused and request.priority >= InterruptPriority.EMERGENCY_STOP:
                        action = "break"
                    if action == "break":
                        result_status = "emergency_stop" if request.priority >= InterruptPriority.EMERGENCY_STOP else "interrupted"
                        self._on_interrupt(request, ctx, action)
                        break
                    if self.hfsm.current != "paused":
                        if self.hfsm.current is not None:
                            self.hfsm.transition("paused", ctx, event="interrupt")
                        else:
                            self.hfsm.tick(ctx)
                    self._on_interrupt(request, ctx, "hold")
                foreground = getattr(self.backend, "_is_foreground", None)
                if request is None and callable(foreground) and not foreground():
                    if not waiting_focus:
                        self.v2.pause_altitude()
                        self._release_motion(force_all=True)
                        self._emit("paused", reason="请切回游戏窗口，跑图将自动继续")
                        waiting_focus = True
                    self.sleep(0.1)
                    continue
                if waiting_focus and request is None:
                    waiting_focus = False
                    self._emit("resumed", reason="游戏窗口已恢复前台")
                self.hfsm.tick(ctx)
                ticks += 1
                if ctx.alignment_failed:
                    result_status = "stopped" if stop_event is not None and stop_event.is_set() else "teleport_failed"
                    break
                if self.control_failure:
                    result_status = self.control_failure
                    break
                if ctx.done:
                    result_status = "finished"; break
                tick_sec = float(getattr(self, "_tick_sec", self.nav_cfg["follow"]["tick_sec"]))
                remaining = deadline - self.clock()
                if self.clock() < deadline:
                    self.sleep(min(tick_sec, max(0.0, remaining)))
        except BaseException as exc:
            exc_to_raise = exc
            result_status = "error"
            self._blackbox("task_exception", {"error": str(exc)})
        finally:
            self.frame_gate.bump("run_exit", at_seq=ctx.last_seq)
            if self.control_v2:
                self.v2.cancel_altitude(result_status)
            self._release_motion(force_all=exc_to_raise is not None or result_status in ("interrupted", "emergency_stop"))
            if result_status == "finished":
                self._save(ctx, "DONE", force=True, extra={"status": result_status})
            else:
                self._save(ctx, "SUSPENDED_CHECKPOINT", force=True, extra={"status": result_status})
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
            self._emit(result_status, rounds=self.navigator.rounds_completed, totalRounds=self._max_rounds, elapsedSec=round(self.clock() - started, 2))
            self.last_result = TaskResult(result_status, self.navigator.rounds_completed, ticks, round(self.clock() - started, 3), self.task_id, {"routeId": self.route.id, "waypointIndex": self.navigator.index})
        if exc_to_raise is not None:
            raise exc_to_raise
        return self.last_result
