"""Auto route task: locate on the 8192 map, Pure-Pursuit follow, Route V2 segments and safety.

Every HFSM state has a timeout recovery. Motion/input goes through InputBackend
(KeyGuard); route V2 adds mount/flight preparation, altitude anchors, segment
actions (collect/scan/fight hooks) and lost-lock 3 s protection with cutscene wait.
"""

from __future__ import annotations

from collections import deque
import json
import math
import time
from typing import Any, Callable

from ..backends.session_bridge import SessionBridge
from ..core.boss_io import is_breakpoint_paused, reactivate_backend_window, should_auto_refocus
from ..core.checkpoint import CheckpointStore
from ..core.config_schema import default_store
from ..core.escape_memory import EscapeMemory
from ..core.frame_guard import DEFAULT_MAX_AGE_SEC, FrameGate
from ..core.hfsm import Hfsm, StateSpec
from ..core.chest_daily_store import (
    filter_unvisited_chest_route,
    get_visited_chest_ordinals,
    record_chest_point_done,
)
from ..core.egg_route_prep import prepare_egg_route
from ..core.interrupts import InterruptManager, InterruptPriority, InterruptRequest
from ..core.navigator import Pose, Route
from ..core.route_optimizer import RouteSelfOptimizer
from ..core.route_policy import is_chest_route, is_egg_route, is_shiny_route
from ..perception.combat_hud import CombatHud
from ..perception.encounter_vision import EncounterVision
from ..perception.heading import camera_from_frame
from ..perception.popup_guard import try_dismiss_popup_on_bus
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
        route_combat_handler: Any | None = None,
        routes_path: str | None = None,
        ocr: Any = None,
        escape_memory_path: str | None = None,
        auto_optimize: bool = True,
        game_recovery: Any | None = None,
    ):
        self.hub = hub
        self._trace = deque(maxlen=900)
        self._last_lock_dump = float("-inf")
        self.control_v2 = bool(control_v2)
        self.scene_verifier = scene_verifier
        self.route_combat_handler = route_combat_handler
        self.game_recovery = game_recovery
        self._route_loading_since: float | None = None
        self._active_stop_event: Any | None = None
        self.control_failure: str | None = None
        self.lease_touch: Callable[[], None] | None = None
        self.locator = locator
        self.backend = backend
        self.ocr = ocr
        self.routes_path = routes_path
        raw_route = route
        route = prepare_egg_route(route)
        self._chest_seg_to_ordinal: dict[int, int] = {}
        self._chest_total_points: int = 0
        self._chest_skipped_today: int = 0
        self._chest_visited_today: dict[int, str] = {}
        self._chest_all_done_today: bool = False
        self._chest_daily_active: bool = False
        if is_chest_route(route) and routes_path and getattr(route, "is_v2", False):
            visited_today = get_visited_chest_ordinals(routes_path, route.id)
            filtered, seg_to_ord, cstats = filter_unvisited_chest_route(route, visited_today)
            self._chest_total_points = int(cstats.get("total", 0) or 0)
            self._chest_skipped_today = int(cstats.get("skipped", 0) or 0)
            self._chest_visited_today = dict(visited_today)
            self._chest_daily_active = self._chest_total_points > 0
            if filtered is None:
                self._chest_all_done_today = True
                self._chest_seg_to_ordinal = {}
            else:
                route = filtered
                self._chest_seg_to_ordinal = seg_to_ord
        self.route = route
        self.cfg = config or default_store().load("tasks")
        self.nav_cfg = nav_config or default_store().load("navigation")
        self.route_cfg = self.cfg["route"]
        self._resume_shiny_pending = False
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
        self.optimizer = RouteSelfOptimizer(
            route,
            routes_path=routes_path,
            enabled=bool(auto_optimize and routes_path and not (is_egg_route(raw_route) or is_chest_route(raw_route))),
            on_event=lambda ev, fields: self._emit(ev, **fields),
        )
        mem_path = escape_memory_path
        if mem_path is None and routes_path:
            try:
                from pathlib import Path as _Path
                mem_path = str(_Path(routes_path).parent / "escape_memory.json")
            except Exception:
                mem_path = None
        self.escape_memory = EscapeMemory(
            store_path=mem_path,
            enabled=bool(auto_optimize),
            on_event=lambda ev, fields: self._emit(ev, **fields),
        )
        self.navigator.escape_memory = self.escape_memory
        self._collect_action: CollectAction | None = None
        self.hfsm = self._build_hfsm()
        self._held_forward = False
        self._held_sprint = False
        self._held_strafe: str | None = None
        self._held_fly_keys: set[str] = set()
        self._last_report = float("-inf")
        self._last_save = float("-inf")
        self._last_alert_at = float("-inf")
        self.last_result: TaskResult | None = None
    # -- keys / motion ---------------------------------------------------
    def _rejoin_blocked(self, ctx, cmd, now):
        # Route progress can stand still during turns or while walking back to the line.
        if (not ctx.post_action_rejoin or not getattr(self, "_held_forward", False) or not cmd.forward
                or cmd.escape or abs(cmd.heading_error_deg or 0.) > 40 or ctx.pose is None):
            self._rejoin_probe = None
            return False
        old = getattr(self, "_rejoin_probe", None)
        pos = (ctx.pose.x, ctx.pose.y)
        if (not old or not 0 < now - old[1] <= .45 or math.dist(old[2], pos) >= 5.):
            self._rejoin_probe = (now, now, pos)
            return False
        self._rejoin_probe = (old[0], now, old[2])
        return now - old[0] >= 1.6

    def _release_motion(self, *, force_all: bool = False) -> None:
        self._rejoin_probe = None
        try:
            if self._held_fly_keys:
                for key in list(self._held_fly_keys):
                    try:
                        self.backend.key_up(key)
                    except Exception:
                        pass
                self._held_fly_keys.clear()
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
        fly_keys = cmd.extra.get("fly_keys") if isinstance(getattr(cmd, "extra", None), dict) else None
        if fly_keys:
            wanted = {str(k).upper() for k in fly_keys}
            self._set_key(follow["sprint_key"], False, "_held_sprint")
            fwd_key = str(follow["forward_key"]).upper()
            if fwd_key not in wanted:
                self._set_key(follow["forward_key"], False, "_held_forward")
            for key in list(self._held_fly_keys - wanted):
                try:
                    self.backend.key_up(key)
                except Exception:
                    pass
                self._held_fly_keys.discard(key)
            for key in wanted:
                if key == fwd_key:
                    self._set_key(follow["forward_key"], True, "_held_forward")
                elif key not in self._held_fly_keys:
                    self.backend.key_down(key)
                    self._held_fly_keys.add(key)
        else:
            if self._held_fly_keys:
                for key in list(self._held_fly_keys):
                    try:
                        self.backend.key_up(key)
                    except Exception:
                        pass
                self._held_fly_keys.clear()
            self._set_key(follow["forward_key"], bool(cmd.forward), "_held_forward")
            climbing_now = bool(
                getattr(self, "v2", None) is not None
                and getattr(self.v2, "flight", None) is not None
                and (
                    getattr(self.v2.flight, "_held_key", None) == "SPACE"
                    or (
                        getattr(self.v2.flight, "_active", None) is not None
                        and getattr(self.v2.flight._active, "direction", "") == "up"
                    )
                )
            )
            no_collect_sprint = is_chest_route(getattr(self, "route", None)) or is_egg_route(getattr(self, "route", None))
            self._set_key(follow["sprint_key"], bool(cmd.forward and cmd.sprint and not climbing_now and not no_collect_sprint), "_held_sprint")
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
    def dump_lock_loss(self, ctx):
        now = self.clock()
        if now - self._last_lock_dump >= 30:
            self._last_lock_dump = now
            self._blackbox("route_lost_lock", {"lockReason": getattr(ctx, "lock_reason", "")})

    def _blackbox(self, reason: str, extra: dict | None = None) -> None:
        try:
            if hasattr(self.hub, "trigger_blackbox"):
                self.hub.trigger_blackbox(reason, {
                    "task": self.task_name, "stateStack": self.hfsm.stack(),
                    "route": self.route.id, "trace": json.loads(json.dumps(list(self._trace), default=float)),
                    "altitudes": self.v2.transcript(), **(extra or {})})
        except Exception:
            pass
    def record_chest_segment_done(self, seg_index: int | None, *, outcome: str = "opened") -> None:
        """Persist a completed chest collect segment so future starts skip it automatically today."""
        if not self._chest_daily_active or not self.routes_path or seg_index is None:
            return
        ordinal = self._chest_seg_to_ordinal.get(int(seg_index))
        if ordinal is None:
            return
        res = record_chest_point_done(
            self.routes_path,
            self.route.id,
            ordinal,
            outcome=outcome,
            total_points=self._chest_total_points,
        )
        if res:
            self._chest_visited_today[ordinal] = outcome
            self._emit(
                "chest_daily_recorded",
                ordinal=ordinal,
                outcome=outcome,
                visitedCount=res["visitedCount"],
                openedCount=res["openedCount"],
                total=res["total"],
            )

    def _detail(self, ctx: RouteContext, extra: dict | None = None) -> dict:
        pose = {"x": round(ctx.pose.x, 2), "y": round(ctx.pose.y, 2), "heading": ctx.pose.heading} if ctx.pose else None
        return {"routeId": self.route.id, "routeName": self.route.name, "region": self.route.region, "roundsCompleted": self.navigator.rounds_completed, "waypointIndex": self.navigator.index, "pose": pose, "startAligned": ctx.start_aligned, **(extra or {})}
    def _save(self, ctx: RouteContext, state: str, *, force: bool = False, extra: dict | None = None) -> None:
        now = self.clock()
        if not force and now - self._last_save < float(self.cfg["telemetry"]["checkpoint_every_progress_sec"]):
            return
        self._last_save = now
        detail = self._detail(ctx, extra)
        if self.route.type == "shiny":
            detail["shinyMode"] = getattr(self, "mode", None)
            if ctx.pending_segment_action is not None and self.route.is_v2:
                detail["pendingScanIndex"] = self.route.segment_offsets()[ctx.active_segment_pos][1]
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
            ctx.lock_reason = reason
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
        if self._resume_shiny_pending:
            if not fix.region:
                return None
            self._resume_shiny_pending = False
            wp = self.route.waypoints[self.navigator.index]
            gap = math.hypot(float(fix.x) - wp.x, float(fix.y) - wp.y)
            if fix.region != self.route.region or not gap <= 110:
                return self._resume_shiny_beacon(ctx)
            self._emit("resuming", message=f"已核对位置，第 {self.navigator.rounds_completed + 1} 轮从路点 {self.navigator.index + 1} 继续")
        if fix.region and self.route.region and fix.region != self.route.region:
            self.frame_gate.invalidate_inflight("region_mismatch")
            if (self.route.is_v2 and self.navigator.index > 0 and self.beacon_teleport_handler is not None
                    and hasattr(self, "v2")):
                ordered = self.route.ordered_segments()
                offsets = self.route.segment_offsets()
                pos = self.v2.current_segment_pos(ctx)
                if pos > 0 and getattr(ordered[pos], "teleport_id", None):
                    seg_start = offsets[pos][0]
                    seg_tp = str(ordered[pos].teleport_id)
                    self._emit(
                        "locating",
                        message=f"当前在 {fix.region}（路线属于 {self.route.region}），保留前 {pos} 段进度，自动切图传送至第 {pos + 1}/{len(ordered)} 段起点",
                        region=fix.region,
                        segment=ordered[pos].index,
                    )
                    self.navigator.index = seg_start
                    self.navigator._escape_level = 0
                    self.navigator.stuck_detector.reset()
                    progress = getattr(self.navigator, "progress", None)
                    if self.control_v2 and progress is not None:
                        try:
                            progress.set_global_edge(seg_start)
                        except Exception:
                            pass
                    self.v2.cancel_altitude("cross_region_resume_segment")
                    self.v2.flight = None
                    self.v2._flight_plan_key = None
                    try:
                        outcome = self.beacon_teleport_handler(seg_tp, ctx.pose)
                        ok = bool(getattr(outcome, "ok", outcome is True)) or getattr(outcome, "reason", "") == "dry_run"
                        if ok:
                            self.v2._teleported_segments.add((self.navigator.rounds_completed, ordered[pos].index))
                            ctx.prepared_segment_key = None
                            ctx.active_segment_pos = pos
                            ctx.start_aligned = True
                            ctx.pose = None
                            if hasattr(self.locator, "reset"):
                                self.locator.reset()
                            return None
                    except Exception:
                        pass
            if self.start_teleport_handler is not None:
                self._emit("locating", message=f"当前在 {fix.region}（路线属于 {self.route.region}），自动切换地图并传送到起点", region=fix.region)
                self.navigator.index = 0
                progress = getattr(self.navigator, "progress", None)
                if self.control_v2 and progress is not None:
                    try:
                        progress.set_global_edge(0)
                        progress.pending_event = None
                    except Exception:
                        pass
                if hasattr(self, "v2") and hasattr(self.v2, "_teleported_segments"):
                    self.v2._teleported_segments.clear()
                ctx.start_aligned = False
                return "start_align"
            self._emit("locating", message=f"当前在 {fix.region}，但所选路线属于 {self.route.region}，请切换对应区域路线或传送到起点", region=fix.region)
            return None
        # If resuming from an old checkpoint while the player is far away from the saved waypoint,
        # automatically reset to start_align instead of failing with route_too_far.
        if (ctx.pose is None and ctx.start_aligned
                and not ctx.restart_after_landing and not ctx.rejoin_on_locate
                and self.navigator.index > 0
                and self.start_teleport_handler is not None
                and (self.route.start_teleport_id or self.route.start_teleport_steps)
                and self.navigator.index < len(self.route.waypoints)):
            wp = self.route.waypoints[self.navigator.index]
            if math.hypot(float(fix.x) - wp.x, float(fix.y) - wp.y) > 260.0:
                # On multi-segment V2 routes with per-segment beacons, resume at the CURRENT segment's
                # starting beacon instead of throwing away all earlier completed segments!
                seg_resumed = False
                if self.route.is_v2 and self.beacon_teleport_handler is not None and hasattr(self, "v2"):
                    ordered = self.route.ordered_segments()
                    offsets = self.route.segment_offsets()
                    pos = self.v2.current_segment_pos(ctx)
                    if pos > 0 and getattr(ordered[pos], "teleport_id", None):
                        seg_start = offsets[pos][0]
                        self._emit(
                            "locating",
                            message=f"当前位置距离旧断点较远，保留前 {pos} 段进度，自动传送至第 {pos + 1}/{len(ordered)} 段起点继续",
                            region=fix.region,
                            segment=ordered[pos].index,
                        )
                        self.navigator.index = seg_start
                        self.navigator._escape_level = 0
                        self.navigator.stuck_detector.reset()
                        progress = getattr(self.navigator, "progress", None)
                        if self.control_v2 and progress is not None:
                            try:
                                progress.set_global_edge(seg_start)
                            except Exception:
                                pass
                        self.v2.cancel_altitude("resume_current_segment")
                        self.v2.flight = None
                        self.v2._flight_plan_key = None
                        self.v2._teleported_segments.discard((self.navigator.rounds_completed, ordered[pos].index))
                        ctx.prepared_segment_key = None
                        ctx.active_segment_pos = pos
                        seg_resumed = True
                if not seg_resumed:
                    self._emit("locating", message="当前位置距离旧断点过远，自动传送到起点重新开始", region=fix.region)
                    self.navigator.index = 0
                    self.navigator._escape_level = 0
                    self.navigator.stuck_detector.reset()
                    progress = getattr(self.navigator, "progress", None)
                    if self.control_v2 and progress is not None:
                        try:
                            progress.set_global_edge(0)
                            progress.pending_event = None
                        except Exception:
                            pass
                    if hasattr(self, "v2"):
                        self.v2.cancel_altitude("reset_to_start")
                        self.v2.flight = None
                        self.v2._flight_plan_key = None
                        if hasattr(self.v2, "_teleported_segments"):
                            self.v2._teleported_segments.clear()
                    ctx.start_aligned = False
                    return "start_align"
        now = self.clock()
        ctx.pose = Pose(float(fix.x), float(fix.y), fix.heading, now, quality)
        ctx.last_fix_wall = now
        ctx.locate_timeouts = 0
        if ctx.restart_after_landing and not self.v2.restart_verified(ctx):
            self.control_failure = "restart_rejected"
            return None
        if ctx.rejoin_on_locate:
            self.navigator.notify_relocated(ctx.pose)
            rewound = getattr(self.navigator, "_last_rewound_actions", None)
            if rewound and getattr(self.v2, "flight", None) is not None:
                self.navigator._last_rewound_actions = []
                self.v2.flight.rewind_actions(rewound, reason="teleport_rollback")
            progress = getattr(self.navigator, "progress", None)
            if self.route.is_v2 and progress is not None and hasattr(self.v2, "rewind_completed_actions"):
                self.v2.rewind_completed_actions(ctx, progress.leg_pos)
            ctx.rejoin_on_locate = False
        self._emit("following", round=self.navigator.rounds_completed + 1, waypoint=self.navigator.index, region=fix.region)
        return "follow"
    def _try_dismiss_daily_popup(self, ctx: RouteContext, initial_image: Any = None) -> bool:
        now = self.clock()
        if now - getattr(self, "_last_popup_check", -1e9) < 1.2:
            return False
        self._last_popup_check = now
        ocr = getattr(self, "ocr", None)
        if ocr is None:
            tp = getattr(self, "teleport", None)
            ocr = getattr(tp, "ocr", None)
        pop = try_dismiss_popup_on_bus(
            bus=self.hub,
            backend=self.backend,
            clock=self.clock,
            sleep=self.sleep,
            stop_check=lambda: bool(
                getattr(self, "_active_stop_event", None) is not None
                and self._active_stop_event.is_set()
            ),
            report=lambda msg, fields: self._emit("popup_dismiss", message=msg, **fields),
            release_fn=lambda: self._release_motion(force_all=True),
            touch_fn=getattr(self, "lease_touch", None),
            ocr=ocr,
            initial_image=initial_image,
        )
        if pop.dismissed:
            after = self.clock()
            ctx.last_fix_wall = after
            ctx.locate_timeouts = 0
            if getattr(ctx, "lost_started_at", None) is not None:
                ctx.lost_started_at = after
            if getattr(ctx, "relock_started_at", None) is not None:
                ctx.relock_started_at = None
            ctx.cutscene_waiting = False
            if getattr(self, "navigator", None) is not None and ctx.pose is not None:
                try:
                    self.navigator.reset_progress(ctx.pose, after)
                except Exception:
                    pass
            self._last_popup_check = after
            return True
        return False

    def _resume_shiny_beacon(self, ctx: RouteContext) -> str:
        self._resume_shiny_pending = False
        pos = 0
        if self.route.is_v2 and self.beacon_teleport_handler is not None:
            ordered = self.route.ordered_segments()
            pos = self.route.segment_index_for_waypoint(self.navigator.index)
            while pos > 0 and not ordered[pos].teleport_id:
                pos -= 1
            if pos:
                ctx.resume_beacon_id = str(ordered[pos].teleport_id)
                ctx.resume_segment_index = ordered[pos].index
        self.navigator.index = self.route.segment_offsets()[pos][0] if pos else 0
        if self.control_v2 and self.navigator.progress is not None:
            self.navigator.progress.set_global_edge(self.navigator.index)
            self.navigator.progress.pending_event = None
        self.v2._teleported_segments.clear()
        ctx.active_segment_pos = pos
        ctx.start_aligned = False
        self._emit("resuming", message=f"无法原地续跑，保留第 {self.navigator.rounds_completed + 1} 轮，从第 {pos + 1} 段信标补跑")
        return "start_align"

    def _state_locate_timeout(self, ctx: RouteContext) -> str:
        if self._try_dismiss_daily_popup(ctx):
            return "locate"
        if self._resume_shiny_pending:
            return self._resume_shiny_beacon(ctx)
        ctx.locate_timeouts += 1
        if ctx.locate_timeouts >= 3 and ctx.expected_anchor is not None:
            if str(getattr(self.route, "id", "") or "").startswith("chest_"):
                ctx.expected_anchor = None
                ctx.locate_timeouts = 0
                self._emit("locating", message="传送落点长时间未匹配，自动切换下一处宝箱子路线")
                return "escape_teleport"
            ctx.alignment_failed = True
            self._emit("start_align", stage="unverified")
            return "locate"
        if (ctx.pose is None and ctx.expected_anchor is None
                and self.start_teleport_handler is not None
                and getattr(self.route, "start_choice", None) != "none"):
            self._emit("locating", message="未定位到当前位置，直接打开地图传送至起点", attempts=ctx.locate_timeouts)
            return "start_align"
        if ctx.locate_timeouts >= 2:
            self._blackbox("locator_timeout", {"attempts": ctx.locate_timeouts})
        self._emit("locating", message="正在重新定位", attempts=ctx.locate_timeouts)
        return "locate"
    def _state_follow_enter(self, ctx: RouteContext) -> None:
        if ctx.pose is not None:
            self.navigator.reset_progress(ctx.pose, self.clock())
        self._last_report = float("-inf")
    def _lost_lock_tick(self, ctx: RouteContext, now: float, initial_image: Any = None) -> str | None:
        lock_timeout = float(self.nav_cfg["locator"].get("lock_loss_timeout_sec", 3.0))
        self._release_motion()
        if ctx.pose is None:
            return "locate"
        if now - ctx.last_fix_wall >= min(1.0, lock_timeout * 0.4):
            if self._try_dismiss_daily_popup(ctx, initial_image=initial_image):
                return None
        if now - ctx.last_fix_wall >= lock_timeout:
            self._release_motion(force_all=True)
            return "lost_lock"
        return None
    def _state_follow_tick(self, ctx: RouteContext) -> str | None:
        now = self.clock()
        frame = self._latest_frame(ctx, timeout=0.075)
        received = self.clock()
        row = {"ts": received, "seq": getattr(frame, "seq", None), "state": "no_frame"}
        self._trace.append(row)
        while self._trace and received - self._trace[0]["ts"] > 30:
            self._trace.popleft()
        if frame is None:
            ctx.lock_reason = getattr(ctx, "last_frame_reason", "") or "no_new_frame"
            if ctx.lock_reason == "ok":
                ctx.lock_reason = "no_new_frame"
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
        row.update(ageMs=round((received - frame.ts)*1000, 2),
                   locateMs=round((self.clock()-received)*1000, 2),
                   state="overlay" if waiting else "candidate")
        if waiting:
            ctx.lock_reason = self._scene_hint or "overlay"
            # Cutscene / 04:00 modal overlays hide the minimap: release movement, dismiss daily popups, do not count as stuck.
            self.v2.pause_altitude()
            self._release_motion()
            if ctx.pose is None:
                return "locate"
            if now - ctx.last_fix_wall >= 0.8:
                if self._try_dismiss_daily_popup(ctx, initial_image=getattr(frame, "image", None)):
                    return None
            if now - ctx.last_fix_wall >= float(self.nav_cfg["locator"].get("lock_loss_timeout_sec", 3.0)):
                self._release_motion(force_all=True)
                return "lost_lock"
            return None
        now = self.clock()
        ok, reason = self.frame_gate.accept_recognition(token, frame, now)
        if not ok:
            ctx.lock_reason = reason
            row["state"] = reason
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
            ctx.lock_reason = (getattr(self.locator, "last_miss", "") or "no_match") if fix is None else (
                "low_confidence" if quality is None else "region_mismatch")
            row["state"] = ctx.lock_reason
            missing = self._lost_lock_tick(ctx, now, initial_image=getattr(frame, "image", None))
            if missing is not None:
                return missing
            return None
        if ctx.pose is None:
            return "locate"
        row.update(state="located", x=ctx.pose.x, y=ctx.pose.y, confidence=quality)
        # Check for forced Boss combat (e.g. pulled off mount by a world Boss mid-route).
        combat_handler = getattr(self, "route_combat_handler", None)
        if combat_handler is not None and getattr(combat_handler, "enabled", True):
            seg_mode = "fly"
            try:
                seg_mode = self.v2.current_segment(ctx).mode
            except Exception:
                pass
            mv = getattr(self.mount_controller, "vision", None)
            if combat_handler.detect_forced_combat(frame, expected_mode=seg_mode, mount_vision=mv):
                self.v2.pause_altitude()
                self.optimizer.reset_episode("route_combat")
                self._release_motion(force_all=True)
                self._emit("route_combat_start", waypoint=self.navigator.index,
                           message="检测到被强制进入 Boss 战斗，正在四周旋转锁定并自动战斗")
                res = combat_handler.engage_and_kill(stop_event=self._active_stop_event, region=self.route.region)
                after = self.clock()
                ctx.last_fix_wall = after
                ctx.prepared_segment_key = None  # Force re-summon flying mount on next tick!
                self.frame_gate.bump("combat_done", at_seq=ctx.last_seq)
                self.navigator.reset_progress(ctx.pose, after)
                self._emit("route_combat_done", victory=bool(res.get("victory")), reason=str(res.get("reason", "")),
                           duration=res.get("duration", 0.0), message="自动战斗结束，正在重新起飞继续跑图")
                return "locate"
        previous_segment = ctx.prepared_segment_key
        if not self.v2.prepare(ctx):
            self._release_motion()
            if getattr(ctx, "mount_recover_teleport", False):
                ctx.mount_recover_teleport = False
                ctx.teleport_to_start = True
                return "escape_teleport"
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
            row["state"] = "discarded_after_heading"
            self.v2.pause_altitude()
            self._release_motion()
            return None
        cmd = self.navigator.update(ctx.pose, frame if self.control_v2 else frame.image, now, camera_deg=camera_deg,
                                   camera_quality=camera_quality, camera_edges_supported=camera_edges)
        ctx.last_cmd = cmd
        progress = getattr(self.navigator, "progress", None)
        # Replay recorded on-foot jumpWaypoints when walking near the recorded jump spot.
        if self.route.is_v2 and ctx.pose is not None and cmd.forward and cmd.extra.get("mode", "walk") == "walk":
            try:
                seg_cur = self.route.segment_for_waypoint(self.navigator.index)
                seg_jumps = getattr(seg_cur, "jump_waypoints", None) or []
                if seg_jumps:
                    offsets = self.route.segment_offsets()
                    ordered = self.route.ordered_segments()
                    pos_idx = next((i for i, s in enumerate(ordered) if s.index == seg_cur.index), 0)
                    seg_start = offsets[pos_idx][0]
                    local_idx = max(0, int(self.navigator.index) - seg_start)
                    jump_key = (self.navigator.rounds_completed, seg_cur.index, local_idx)
                    if local_idx in seg_jumps and jump_key not in ctx.jumped_waypoints:
                        wp = seg_cur.waypoints[min(local_idx, len(seg_cur.waypoints) - 1)]
                        if math.hypot(ctx.pose.x - wp.x, ctx.pose.y - wp.y) <= 16.0:
                            ctx.jumped_waypoints.add(jump_key)
                            self.backend.tap("SPACE", hold=0.08)
                            self._emit("recorded_jump", segment=seg_cur.index, localWaypoint=local_idx)
            except Exception:
                pass
        # In-transit stray-mob lock killer: if a live mob locks/tethers the camera while walking
        # between waypoints on a shiny-clear route, stop and kill it completely before continuing
        # so the locked camera never drags the character in circles or causes escape-teleport failure.
        mc = getattr(self, "mode_controller", None)
        if (
            mc is not None
            and hasattr(mc, "is_stray_lock_active")
            and hasattr(mc, "clear_stray_engaged_mob")
            and getattr(self, "mob_combat", None) is not None
            and cmd.extra.get("mode", "walk") in ("walk", "mount")
            and now >= float(ctx.stray_lock_cooldown_until)
            and now - float(ctx.stray_lock_last_check) >= 0.25
        ):
            ctx.stray_lock_last_check = now
            if mc.is_stray_lock_active(frame):
                ctx.stray_lock_hits += 1
                if ctx.stray_lock_hits >= 2:
                    ctx.stray_lock_hits = 0
                    kill_res = mc.clear_stray_engaged_mob(ctx, frame)
                    if kill_res == "aborted":
                        return None
                    ctx.stray_lock_cooldown_until = self.clock() + (1.5 if kill_res == "killed" else 6.0)
                    ctx.post_action_rejoin = True
                    ctx.rejoin_detour_index = 0
                    self.navigator._escape_level = 0
                    if getattr(self, "escape_memory", None) is not None:
                        self.escape_memory.cancel_episode("stray_mob_killed")
                    if getattr(self.navigator, "stuck_detector", None) is not None:
                        self.navigator.stuck_detector.reset()
                    if progress is not None:
                        progress._progress_at = self.clock()
                        progress.stalled_sec = 0.0
                        if (
                            cmd.extra.get("goal_node_mode")
                            and ctx.pose is not None
                            and hasattr(progress, "snap_goal_node")
                        ):
                            progress.snap_goal_node(
                                progress.canvas_to_world((ctx.pose.x, ctx.pose.y)),
                                now=self.clock(),
                            )
                            leg_now = progress.current_leg()
                            self.navigator.index = min(
                                len(self.route.waypoints) - 1,
                                leg_now.start_waypoint_index + progress.goal_node_index,
                            )
                    if getattr(self.navigator, "steering", None) is not None:
                        self.navigator.steering.reset(keep_gain=True, reason="stray_mob_killed")
                    if getattr(self.navigator, "heading_estimator", None) is not None:
                        self.navigator.heading_estimator.reset("stray_mob_killed")
                    return None
            else:
                ctx.stray_lock_hits = 0
        # Post-combat lateral tree-bypass rejoin (0 / +6m / -6m offsets):
        # If walking back onto the next segment after combat stalls against a tree/rock,
        # step laterally around the obstacle (+6m left, then -6m right) instead of getting stuck.
        if (
            self.route.is_v2
            and ctx.post_action_rejoin
            and progress is not None
            and cmd.extra.get("mode", "walk") in ("walk", "mount")
        ):
            if float(progress.cross_track) <= 2.5:
                ctx.post_action_rejoin = False
                ctx.rejoin_detour_index = 0
            elif (self._rejoin_blocked(ctx, cmd, now) and ctx.rejoin_detour_index < 4
                  and float(progress.stalled_sec) >= 1.6 and now - float(ctx.rejoin_last_stall_at) >= 2.2):
                ctx.rejoin_last_stall_at = now
                if self.safety.prefer_lateral(ctx):
                    return "escape_strafe"
                side_key = "A" if (ctx.rejoin_detour_index % 2 == 0) else "D"
                ctx.rejoin_detour_index += 1
                try:
                    self._release_motion()
                    self.backend.key_down(side_key)
                    self.backend.key_down("W")
                    self.sleep(0.75)
                    self.backend.key_up(side_key)
                    self.backend.key_up("W")
                    self._emit(
                        "post_combat_lateral_bypass",
                        side=side_key,
                        attempt=ctx.rejoin_detour_index,
                        crossTrack=round(float(progress.cross_track), 1),
                        message=f"清怪后回正遇阻，自动向{'左' if side_key == 'A' else '右'}绕行回正路线",
                    )
                except Exception:
                    pass
        try:
            self.optimizer.observe(
                pose=ctx.pose,
                global_wp=self.navigator.index,
                now=now,
                fly_action=str(cmd.extra.get("fly_action") or ""),
                stalled_sec=float(getattr(progress, "stalled_sec", 0.0) or 0.0),
                escaping=bool(cmd.escape),
            )
        except Exception:
            pass
        row.update(state="planned", camera=camera_deg, waypoint=cmd.target_index,
                   yaw=cmd.yaw_delta, forward=cmd.forward, escape=cmd.escape,
                   flyAction=cmd.extra.get("fly_action"), flyKeys=cmd.extra.get("fly_keys"),
                   error=cmd.heading_error_deg, crossTrack=getattr(progress, "cross_track", None),
                   pending=getattr(progress, "pending_event", None))
        if self.route.is_v2 and self.control_v2:
            goal_node_mode = bool(cmd.extra.get("goal_node_mode"))
            if progress is not None and progress.cross_track > 40:
                start_approaching = (
                    int(getattr(progress, "leg_pos", 0)) == 0
                    and int(self.navigator.index) <= 2
                    and float(progress.cross_track) <= 200.0
                )
                egg_route = is_egg_route(self.route)
                chest_route = is_chest_route(self.route)
                if start_approaching:
                    if not getattr(ctx, "_start_approach_logged", False):
                        ctx._start_approach_logged = True
                        self._emit(
                            "following",
                            reason="start_approach",
                            distance=round(float(progress.cross_track), 1),
                            message=f"传送落点距路线首点 {float(progress.cross_track):.1f}m，正在自动接近起点继续跑图",
                        )
                elif (egg_route or chest_route) and float(progress.cross_track) <= 120.0:
                    if ctx.pose is not None and hasattr(progress, "rejoin"):
                        try:
                            world = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
                            if progress.rejoin(world, max_cross=120.0, window_before=40.0, window_after=100.0):
                                self.navigator.index = min(len(self.route.waypoints) - 1, progress.global_edge + 1)
                        except Exception:
                            pass
                elif goal_node_mode and progress.cross_track <= 180.0:
                    # Goal-directed shiny mode: combat displacement (20~180m) is normal;
                    # never teleport back to waypoint 1. Just unlock any stray target and keep running
                    # straight toward the snapped target node.
                    mc = getattr(self, "mode_controller", None)
                    if mc is not None and hasattr(mc, "_unlock_if_locked"):
                        try:
                            mc._unlock_if_locked(frame)
                        except Exception:
                            pass
                else:
                    self.v2.pause_altitude()
                    self.optimizer.reset_episode("route_combat")
                    self._release_motion(force_all=True)
                    if is_chest_route(self.route) or egg_route:
                        kind_cn = "奇波蛋" if egg_route else "宝箱"
                        self._emit("recovering", reason="route_too_far", distance=round(float(progress.cross_track), 1),
                                   message=f"偏离{kind_cn}路线较远，自动传送恢复继续")
                        return "escape_teleport"
                    if is_shiny_route(self.route):
                        mc = getattr(self, "mode_controller", None)
                        if mc is not None and hasattr(mc, "_unlock_if_locked"):
                            try:
                                mc._unlock_if_locked(frame)
                            except Exception:
                                pass
                        if not goal_node_mode and ctx.pose is not None and hasattr(progress, "rejoin"):
                            try:
                                world = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
                                if progress.rejoin(world, max_cross=80.0, window_before=60.0, window_after=100.0):
                                    self.navigator.index = min(len(self.route.waypoints) - 1, progress.global_edge + 1)
                                    self._emit("recovering", reason="shiny_stray_rejoin",
                                               distance=round(float(progress.cross_track), 1),
                                               waypoint=self.navigator.index,
                                               message="清怪偏离路线，已解锁并自动回正到最近路点继续")
                                    return None
                            except Exception:
                                pass
                        self._emit("recovering", reason="shiny_too_far_escape",
                                   distance=round(float(progress.cross_track), 1),
                                   message="偏离路线过远，自动传送回起点重跑本轮")
                        ctx.teleport_to_start = True
                        return "escape_teleport"
                    self.control_failure = "route_too_far"
                    self._blackbox("route_too_far", {"distance": float(progress.cross_track)})
                    return None
            self.v2.tick_altitude(ctx, frame)
            if self.v2.flight is not None and getattr(self.v2.flight, "pending_low_altitude_debt", 0.0) > 0.0:
                self.navigator._altitude_debt_sec = float(getattr(self.navigator, "_altitude_debt_sec", 0.0)) + float(self.v2.flight.pending_low_altitude_debt)
                self.v2.flight.pending_low_altitude_debt = 0.0
            if self.control_failure or not self.frame_gate.accept_recognition(token, frame, self.clock())[0]:
                self.v2.pause_altitude()
                self._release_motion()
                return None
            # Real-time anti-landing ground-floor guard: if CTRL descent ever drops out of flight HUD,
            # immediately cancel CTRL, zero altitude debt, and bounce gently back up with SPACE.
            if cmd.extra.get("mode") == "fly" and self.mount_controller is not None and frame is not None:
                fk = list(cmd.extra.get("fly_keys") or [])
                ctrl_active = ("CTRL" in fk) or (self.v2.flight is not None and getattr(self.v2.flight, "_held_key", None) == "CTRL")
                if ctrl_active:
                    try:
                        msnap = self.mount_controller.vision.inspect(frame.image)
                    except Exception:
                        msnap = None
                    if msnap is not None and msnap.state in ("mount", "walk"):
                        if self.v2.flight is not None and getattr(self.v2.flight, "_held_key", None) == "CTRL":
                            active_rec = getattr(self.v2.flight, "_active", None)
                            if active_rec is not None and getattr(active_rec, "direction", "") == "down":
                                self.v2.flight._finish(active_rec, "executed_unverified", "ground_floor_guard", "ground_floor_guard")
                            else:
                                self.v2.flight.release_vertical("ground_floor_guard")
                        self.navigator._altitude_debt_sec = 0.0
                        self.navigator._descend_until = 0.0
                        self.navigator._cruise_since_low_probe = 0.0
                        self.navigator._low_floor_hop_until = self.clock() + 0.40
                        cmd.extra["fly_keys"] = ["W", "SPACE"]
                        cmd.extra["fly_action"] = "low_floor_hop"
                        self._emit("low_floor_guard", mountState=msnap.state, waypoint=cmd.target_index)
        # A real navigation stall, never a missing frame or an unconfirmed pickup.
        if cmd.escape in ("jump", "strafe_left", "strafe_right", "teleport", "walk_spiral_climb") and self.safety.prefer_lateral(ctx):
            return "escape_strafe"
        if cmd.escape == "jump":
            return "escape_jump"
        if cmd.escape == "walk_spiral_climb":
            if self.safety.try_spiral_climb_escape(ctx):
                return "escape_strafe"
            return "escape_jump"
        if cmd.escape in ("strafe_left", "strafe_right"):
            keys = self.nav_cfg["stuck"]["strafe_keys"]
            ctx.strafe_key = keys[0] if cmd.escape == "strafe_left" else keys[-1]
            return "escape_strafe"
        if cmd.escape == "teleport":
            if self.safety.retry_other_side(ctx):
                return "escape_strafe"
            if self.safety.try_spiral_climb_escape(ctx):
                return "escape_strafe"
            if (
                cmd.extra.get("goal_node_mode")
                and progress is not None
                and ctx.pose is not None
                and hasattr(progress, "advance_goal_node")
            ):
                world = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
                if progress.advance_goal_node(world, now=self.clock()):
                    if getattr(self, "escape_memory", None) is not None:
                        self.escape_memory.record_failure("goal_node_skip", now=self.clock())
                    self.navigator._escape_level = 0
                    self.navigator._escape_anchor = None
                    self.navigator._escape_goal_node = None
                    self.navigator._escape_goal_dist = None
                    self.navigator._next_escape_at = float("-inf")
                    leg_now = progress.current_leg()
                    self.navigator.index = min(
                        len(self.route.waypoints) - 1,
                        leg_now.start_waypoint_index + progress.goal_node_index,
                    )
                    self._emit(
                        "goal_node_skip",
                        round=self.navigator.rounds_completed + 1,
                        waypoint=self.navigator.index,
                        message="中间目标节点受阻，自动切向下一目标节点继续（不回起点）",
                    )
                    return None
                if self.route.is_v2 and ctx.goal_segment_skips < 3:
                    ordered = self.route.ordered_segments()
                    offsets = self.route.segment_offsets()
                    pos = self.v2.current_segment_pos(ctx)
                    if pos + 1 < len(ordered):
                        if getattr(self, "escape_memory", None) is not None:
                            self.escape_memory.record_failure("goal_segment_skip", now=self.clock())
                        ctx.goal_segment_skips += 1
                        ctx.completed_action_keys.add((self.navigator.rounds_completed, ordered[pos].index))
                        next_start = offsets[pos + 1][0]
                        progress.set_global_edge(next_start)
                        if ordered[pos + 1].mode in ("walk", "mount") and hasattr(progress, "snap_goal_node"):
                            progress.snap_goal_node(world, now=self.clock(), from_start=True)
                            leg_next = progress.current_leg()
                            self.navigator.index = min(
                                len(self.route.waypoints) - 1,
                                leg_next.start_waypoint_index + progress.goal_node_index,
                            )
                        else:
                            self.navigator.index = next_start
                        ctx.active_segment_pos = pos + 1
                        ctx.prepared_segment_key = None
                        self.navigator._escape_level = 0
                        self.navigator._escape_anchor = None
                        self.navigator._escape_goal_node = None
                        self.navigator._escape_goal_dist = None
                        self.navigator._next_escape_at = float("-inf")
                        self._emit(
                            "goal_segment_skip",
                            round=self.navigator.rounds_completed + 1,
                            skippedSegment=ordered[pos].index,
                            nextSegment=ordered[pos + 1].index,
                            waypoint=self.navigator.index,
                            message=f"第 {pos + 1} 段目标点受阻，已跳过并直奔第 {pos + 2}/{len(ordered)} 段继续",
                        )
                        return None
            # Even on a flying transit leg of a shiny route, try skipping to the next segment
            # (up to 3 times per round) instead of discarding 150+ waypoints by teleporting back to start!
            if (
                is_shiny_route(self.route)
                and self.route.is_v2
                and progress is not None
                and ctx.pose is not None
                and ctx.goal_segment_skips < 3
            ):
                ordered = self.route.ordered_segments()
                offsets = self.route.segment_offsets()
                pos = self.v2.current_segment_pos(ctx)
                if pos + 1 < len(ordered):
                    if getattr(self, "escape_memory", None) is not None:
                        self.escape_memory.record_failure("fly_segment_skip", now=self.clock())
                    ctx.goal_segment_skips += 1
                    ctx.completed_action_keys.add((self.navigator.rounds_completed, ordered[pos].index))
                    next_start = offsets[pos + 1][0]
                    world = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
                    progress.set_global_edge(next_start)
                    if ordered[pos + 1].mode in ("walk", "mount") and hasattr(progress, "snap_goal_node"):
                        progress.snap_goal_node(world, now=self.clock(), from_start=True)
                        leg_next = progress.current_leg()
                        self.navigator.index = min(
                            len(self.route.waypoints) - 1,
                            leg_next.start_waypoint_index + progress.goal_node_index,
                        )
                    else:
                        self.navigator.index = next_start
                    ctx.active_segment_pos = pos + 1
                    ctx.prepared_segment_key = None
                    self.navigator._escape_level = 0
                    self.navigator._escape_anchor = None
                    self.navigator._escape_goal_node = None
                    self.navigator._escape_goal_dist = None
                    self.navigator._fly_escape_tries = 0
                    self.navigator._next_escape_at = float("-inf")
                    self._emit(
                        "goal_segment_skip",
                        round=self.navigator.rounds_completed + 1,
                        skippedSegment=ordered[pos].index,
                        nextSegment=ordered[pos + 1].index,
                        waypoint=self.navigator.index,
                        message=f"第 {pos + 1} 段飞行过渡受阻，已跳过并直奔第 {pos + 2}/{len(ordered)} 段继续（不回起点）",
                    )
                    return None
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
                pitch = cmd.extra.pop("view_pitch", 0)
                if pitch and self.control_v2 and self.frame_gate.accept_recognition(token, frame, self.clock())[0]:
                    self.backend.move_rel(0, pitch)
                    row["viewPitch"] = pitch
                action = cmd.extra.get("fly_action")
                if action != getattr(self, "_logged_fly_action", None):
                    self._logged_fly_action = action
                    self._emit("flight_input", waypoint=cmd.target_index, action=action or "normal",
                               keys=cmd.extra.get("fly_keys", []), seq=frame.seq)
                row.update(state="applied", totalMs=round((self.clock()-frame.ts)*1000, 2))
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
            if getattr(self, "_refresh_at", None) is not None or self.control_failure:
                return None
        self._apply_motion(cmd)
        row.update(state="applied", totalMs=round((self.clock()-frame.ts)*1000, 2))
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
    def _commit_route_optimizations(self, ctx: RouteContext, *, reload_nav: bool = False) -> bool:
        if not self.optimizer.pending_patches:
            return False
        # Compute how many waypoints strictly before navigator.index will shift so checkpoints stay aligned.
        index_shift = 0
        if self.route.is_v2 and self.route.segments:
            ordered = self.route.ordered_segments()
            offsets = self.route.segment_offsets()
            start_by_seg = {seg.index: start_i for seg, (start_i, _end_i) in zip(ordered, offsets)}
            for p in self.optimizer.pending_patches:
                seg_start = start_by_seg.get(p.segment_index)
                if seg_start is not None and seg_start + p.exit_local < self.navigator.index:
                    index_shift += len(p.new_mid_waypoints) - max(0, p.exit_local - p.entry_local - 1)
        else:
            for p in self.optimizer.pending_patches:
                if p.exit_local < self.navigator.index:
                    index_shift += len(p.new_mid_waypoints) - max(0, p.exit_local - p.entry_local - 1)
        new_route, summary = self.optimizer.commit()
        if new_route is None:
            return False
        self.route = new_route
        if reload_nav:
            rounds = self.navigator.rounds_completed
            self.navigator.set_route(new_route)
            self.navigator.rounds_completed = rounds
            self.v2.cancel_altitude("route_optimized")
            self.v2.flight = None
            self.v2._flight_plan_key = None
        else:
            self.navigator.index = max(0, min(len(new_route.waypoints) - 1, self.navigator.index + index_shift))
        return True

    def _waiting_for_refresh(self, ctx: RouteContext) -> bool:
        return False

    def _on_round_complete(self, ctx: RouteContext) -> None:
        total = max(1, int(getattr(self, "_max_rounds", 1) or 1))
        completed = max(1, int(self.navigator.rounds_completed))
        now = self.clock()
        round_start = float(getattr(ctx, "round_started_at", 0.0) or 0.0)
        task_start = float(getattr(ctx, "task_started_at", 0.0) or 0.0)
        round_sec = max(0.0, now - round_start) if round_start > 0.0 else 0.0
        total_sec = max(0.0, now - task_start) if task_start > 0.0 else round_sec
        round_min = round(round_sec / 60.0, 1)
        total_min = round(total_sec / 60.0, 1)
        ctx.round_started_at = now
        time_summary = f"本轮用时 {round_min:.1f} 分钟，累计总用时 {total_min:.1f} 分钟"
        reload_next = completed < total
        self._commit_route_optimizations(ctx, reload_nav=reload_next)
        detail = self._detail(ctx, {"roundComplete": True, "roundElapsedSec": round(round_sec, 1), "totalElapsedSec": round(total_sec, 1)})
        self._save(ctx, "ROUND_COMPLETE", force=True, extra={"roundComplete": True, "roundElapsedSec": round(round_sec, 1), "totalElapsedSec": round(total_sec, 1)})
        if total >= 9999:
            msg = f"【第 {completed} 轮完成】{time_summary}，即将开始第 {completed + 1} 轮"
        elif reload_next:
            msg = f"【第 {completed}/{total} 轮完成】{time_summary}，即将开始第 {completed + 1}/{total} 轮"
        else:
            msg = f"【第 {completed}/{total} 轮完成】{time_summary}，全部轮次已刷完"
        self._emit(
            "round_complete",
            round=completed,
            totalRounds=total,
            roundElapsedSec=round(round_sec, 1),
            roundElapsedMin=round_min,
            totalElapsedSec=round(total_sec, 1),
            totalElapsedMin=total_min,
            message=msg,
        )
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
        if getattr(self, "escape_memory", None) is not None:
            self.escape_memory.cancel_episode("segment_action")
        self.v2.begin_action(ctx, ctx.active_segment_pos)
    def _state_segment_action_exit(self, ctx: RouteContext) -> None:
        now = self.clock()
        ctx.last_fix_wall = now
        ctx.lost_started_at = None
        ctx.relock_started_at = None
        if getattr(ctx, "action_controller", None) == "shiny_scan" and hasattr(self.locator, "reset"):
            try:
                self.locator.reset()
                if ctx.pose is not None and hasattr(self.locator, "hint_after_scan"):
                    self.locator.hint_after_scan(self.route.region, ctx.pose.x, ctx.pose.y, now)
            except Exception:
                pass
    def _state_segment_action_tick(self, ctx: RouteContext) -> str | None:
        return self.v2.tick_action(ctx)
    def _state_segment_action_timeout(self, ctx: RouteContext) -> str:
        return self.v2.action_timeout(ctx)
    def _state_paused_enter(self, ctx: RouteContext) -> None:
        self._release_motion(force_all=True)
        self.optimizer.reset_episode("paused")
        if getattr(self, "escape_memory", None) is not None:
            self.escape_memory.cancel_episode("paused")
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
        has_start_tp = bool(
            self.start_teleport_handler
            and getattr(self.route, "start_choice", None) != "none"
            and (self.route.start_teleport_steps or self.route.start_teleport_id)
        )
        initial = "start_align" if has_start_tp else "locate"
        states = [
            StateSpec("start_align", safety.start_align_tick, float(self.route_cfg.get("start_align_timeout_sec", 30.0)),
                      safety.start_align_timeout, on_enter=safety.start_align_enter),
            StateSpec("locate", self._state_locate_tick, timeouts["locate"], self._state_locate_timeout, on_enter=self._state_locate_enter),
            StateSpec("follow", self._state_follow_tick, timeouts["follow"], self._state_follow_timeout,
                      on_enter=self._state_follow_enter, on_exit=self._state_follow_exit),
            StateSpec("lost_lock", safety.lost_lock_tick, float(timeouts.get("lost_lock", 60.0)), safety.lost_lock_timeout,
                      on_enter=safety.lost_lock_enter),
            StateSpec("segment_action", self._state_segment_action_tick, float(timeouts.get("segment_action", 20.0)),
                      self._state_segment_action_timeout, on_enter=self._state_segment_action_enter,
                      on_exit=self._state_segment_action_exit),
            StateSpec("escape_jump", safety.jump_tick, timeouts["escape_jump"], safety.jump_timeout, on_enter=safety.jump_enter),
            StateSpec("escape_strafe", safety.strafe_tick, max(12.0, float(timeouts.get("escape_strafe", 12.0))), safety.strafe_timeout,
                      on_enter=safety.strafe_enter, on_exit=safety.strafe_exit),
            StateSpec("escape_teleport", safety.teleport_tick, timeouts["escape_teleport"], safety.teleport_timeout,
                      on_enter=safety.teleport_enter),
            StateSpec("paused", self._state_paused_tick, timeouts["paused"], self._state_paused_timeout, on_enter=self._state_paused_enter),
        ]
        return Hfsm(f"route:{self.route.id}", states, initial, clock=self.clock)
    # -- preemption / hooks ----------------------------------------------
    def _pre_tick(self, ctx: RouteContext) -> None:
        self._current_ctx = ctx
        if self.pre_tick_hook is not None:
            try:
                self.pre_tick_hook(ctx)
            except Exception:
                pass
        if self.game_recovery is not None:
            latest = self.hub.latest() if hasattr(self.hub, "latest") else None
            img = getattr(latest, "image", None) if latest is not None else None
            if img is not None:
                is_loading = False
                try:
                    is_loading = self.combat_hud.is_loading_or_transition(img)
                except Exception:
                    is_loading = False
                if is_loading:
                    now = self.clock()
                    if self._route_loading_since is None:
                        self._route_loading_since = now
                    max_wait = float((self.cfg.get("boss", {}).get("teleport", {}) or {}).get("loading_max_wait_sec", 90.0))
                    if (now - self._route_loading_since) >= max_wait:
                        self._route_loading_since = None
                        self._release_motion(force_all=True)
                        rec = self.game_recovery.restart_and_enter_world(reason="route_loading_frozen")
                        if rec.ok:
                            ctx.last_seq = int(getattr(self.hub, "last_seq", ctx.last_seq) or ctx.last_seq)
                            self.frame_gate.bump("game_restarted", at_seq=ctx.last_seq)
                            ctx.pose = None
                            ctx.last_fix_wall = self.clock()
                            self.hfsm.transition("locate", ctx, event="game_restarted")
                else:
                    self._route_loading_since = None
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
        if self.route.type == "shiny" and (record.get("total_steps", len(self.route.waypoints)) != len(self.route.waypoints)
                or detail.get("shinyMode", getattr(self, "mode", None)) != getattr(self, "mode", None)):
            self._emit("starting", message="路线长度或刷闪模式已变化，从头开始")
            return None
        rounds = max(0, int(detail.get("roundsCompleted", 0)))
        if self.route.type == "shiny" and rounds >= getattr(self, "_max_rounds", 1):
            return None
        if rounds <= max(1, int(getattr(self, "_max_rounds", 1))):
            self.navigator.rounds_completed = rounds
            index = int(record.get("step_index", 0))
            if self.route.type == "shiny":
                index = int(detail.get("pendingScanIndex", index))
                index = 0 if record.get("state") == "ROUND_COMPLETE" else min(index, len(self.route.waypoints) - 1)
            if 0 <= index < len(self.route.waypoints):
                self.navigator.index = index
                progress = getattr(self.navigator, "progress", None)
                if self.control_v2 and progress is not None and index > 0:
                    try:
                        progress.set_global_edge(index)
                        progress.pending_event = None
                    except Exception:
                        pass
                # Mark the current segment's beacon as already teleported when resuming mid-segment,
                # so prepare_segment does not teleport back to seg_start and trigger route_too_far.
                if self.route.is_v2 and index > 0:
                    ordered = self.route.ordered_segments()
                    offsets = self.route.segment_offsets()
                    for seg, (seg_start, seg_end) in zip(ordered, offsets):
                        if seg_start <= index <= seg_end:
                            if index > seg_start and hasattr(self, "v2") and hasattr(self.v2, "_teleported_segments"):
                                self.v2._teleported_segments.add((rounds, seg.index))
                            break
        ctx.start_aligned = bool(detail.get("startAligned")) or rounds > 0 or self.navigator.index > 0
        if ctx.start_aligned and self.navigator.index > 0:
            self._emit("resuming", message=f"已恢复断点，从路点 {self.navigator.index}/{len(self.route.waypoints)} 继续",
                       waypoint=self.navigator.index, round=self.navigator.rounds_completed + 1)
        return record
    # -- public run ------------------------------------------------------
    def run(self, *, max_rounds: int | None = None, timeout_sec: float | None = None, stop_event: Any | None = None,
            resume: bool = True, max_ticks: int = 200_000) -> TaskResult:
        self._set_max_rounds(max_rounds if max_rounds is not None else int(self.route_cfg["default_max_rounds"]))
        self._active_stop_event = stop_event
        if timeout_sec is None:
            timeouts = self.route_cfg["state_timeouts"]
            timeout_sec = max(30.0, (sum(float(v) for v in timeouts.values()) + float(self.nav_cfg["follow"]["tick_sec"])) * max(1, self._max_rounds) + 30.0)
            if is_chest_route(self.route) or is_egg_route(self.route):
                seg_count = max(1, len(getattr(self.route, "segments", ()) or ()))
                timeout_sec = max(timeout_sec, max(3600.0, seg_count * 75.0) * max(1, self._max_rounds))
        started = self.clock()
        if getattr(self, "_chest_all_done_today", False):
            opened_today = sum(1 for v in self._chest_visited_today.values() if v == "opened")
            empty_today = len(self._chest_visited_today) - opened_today
            self._emit(
                "chest_daily_skip_all",
                total=self._chest_total_points,
                openedToday=opened_today,
                emptyToday=empty_today,
                message=f"📦 今日 {self.route.name} 全部 {self._chest_total_points}/{self._chest_total_points} 个宝箱点已排查完毕（已开 {opened_today} / 已空 {empty_today}），自动跳过本区域！",
            )
            self.last_result = TaskResult(
                "finished",
                1,
                0,
                0.0,
                self.task_id,
                {"routeId": self.route.id, "waypointIndex": 0, "chestsOpened": 0, "skippedAllToday": True},
            )
            return self.last_result
        if self._chest_daily_active:
            rem = max(0, self._chest_total_points - self._chest_skipped_today)
            if self._chest_skipped_today > 0:
                opened_today = sum(1 for v in self._chest_visited_today.values() if v == "opened")
                empty_today = len(self._chest_visited_today) - opened_today
                self._emit(
                    "chest_daily_filtered",
                    skipped=self._chest_skipped_today,
                    remaining=rem,
                    total=self._chest_total_points,
                    message=f"📦 今日已排查 {self._chest_skipped_today}/{self._chest_total_points} 个宝箱点（已开 {opened_today} / 已空 {empty_today}），自动排除已跑路线，直接前往剩余 {rem} 个未检点位！",
                )
            else:
                self._emit(
                    "chest_daily_fresh",
                    total=self._chest_total_points,
                    message=f"📦 今日新开宝箱路线：共 {self._chest_total_points} 个点位，每完成一点自动记录进度（次日 04:00 自动重置）",
                )
        deadline = started + float(timeout_sec)
        ctx = RouteContext(task_started_at=started, round_started_at=started)
        self.navigator.set_route(self.route)
        if resume and not self._chest_daily_active:
            self._restore_checkpoint(ctx)
        # Always start by opening the map and teleporting directly (never waste time locating
        # where the player currently stands before opening the map). On multi-segment V2 routes
        # resuming at segment P > 0 with its own beacon, teleport directly to segment P's beacon
        # so earlier completed segments are still preserved!
        self._resume_shiny_pending = bool(self.route.type == "shiny" and self.navigator.index > 0
                                           and self.hfsm.initial == "start_align")
        if self.hfsm.initial == "start_align" and self.navigator.index > 0 and not self._resume_shiny_pending:
            resumed_via_seg_beacon = False
            if self.route.is_v2 and self.beacon_teleport_handler is not None and hasattr(self, "v2"):
                ordered = self.route.ordered_segments()
                offsets = self.route.segment_offsets()
                pos = self.v2.current_segment_pos(ctx)
                if pos > 0 and getattr(ordered[pos], "teleport_id", None):
                    seg_start = offsets[pos][0]
                    self.navigator.index = seg_start
                    progress = getattr(self.navigator, "progress", None)
                    if self.control_v2 and progress is not None:
                        try:
                            progress.set_global_edge(seg_start)
                            progress.pending_event = None
                        except Exception:
                            pass
                    if hasattr(self.v2, "_teleported_segments"):
                        self.v2._teleported_segments.discard((self.navigator.rounds_completed, ordered[pos].index))
                    ctx.active_segment_pos = pos
                    ctx.resume_beacon_id = str(ordered[pos].teleport_id)
                    ctx.resume_segment_index = int(ordered[pos].index)
                    ctx.start_aligned = False
                    resumed_via_seg_beacon = True
            if not resumed_via_seg_beacon:
                self.navigator.index = 0
                progress = getattr(self.navigator, "progress", None)
                if self.control_v2 and progress is not None:
                    try:
                        progress.set_global_edge(0)
                        progress.pending_event = None
                    except Exception:
                        pass
                if hasattr(self, "v2") and hasattr(self.v2, "_teleported_segments"):
                    self.v2._teleported_segments.clear()
                ctx.start_aligned = False
        self.hfsm.reset()
        if self._resume_shiny_pending:
            self.hfsm.transition("locate", ctx)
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
                # A player catching a shiny owns the controls. Keep the live route and
                # checkpoint intact, without charging the wait against the route budget.
                pending = self.interrupts.triggering_now()
                if (getattr(self, "pause_queue_on_shiny", False) and self.hfsm.current == "paused" and pending is not None
                        and pending.priority == InterruptPriority.SHINY_FOUND):
                    self.sleep(0.10)
                    deadline += max(0.0, self.clock() - now)
                    continue
                if now >= deadline:
                    result_status = "deadline"
                    break
                # The held-input lease is touched only by a fresh accepted frame inside _latest_frame;
                # a stalled capture source must let the 650 ms lease expire and release keys.
                bp_paused = is_breakpoint_paused(self.backend)
                if not bp_paused:
                    self._pre_tick(ctx)
                request = self.interrupts.triggering_now()
                if request is not None:
                    was_paused = self.hfsm.current == "paused"
                    action = self._handle_high_interrupt(request, ctx) if not was_paused else "hold"
                    if was_paused and request.priority >= InterruptPriority.EMERGENCY_STOP:
                        action = "break"
                    if action == "break":
                        if request.priority >= InterruptPriority.EMERGENCY_STOP:
                            result_status = "emergency_stop"
                        elif request.priority == InterruptPriority.SHINY_FOUND and getattr(self, "finish_on_shiny", False):
                            result_status = "finished"
                        else:
                            result_status = "interrupted"
                        self._on_interrupt(request, ctx, action)
                        break
                    if self.hfsm.current != "paused":
                        if self.hfsm.current is not None:
                            self.hfsm.transition("paused", ctx, event="interrupt")
                        else:
                            self.hfsm.tick(ctx)
                    self._on_interrupt(request, ctx, "hold")
                foreground = getattr(self.backend, "_is_foreground", None)
                bp_paused = is_breakpoint_paused(self.backend)
                lost_fg = callable(foreground) and not foreground()
                if request is None and (bp_paused or lost_fg):
                    if not waiting_focus:
                        self.v2.pause_altitude()
                        self.optimizer.reset_episode("focus_lost")
                        self._release_motion(force_all=True)
                        focus_lost_at = self.clock()
                        last_refocus_at = -1e9
                        if not bp_paused and lost_fg and should_auto_refocus(self.backend):
                            last_refocus_at = self.clock()
                            if reactivate_backend_window(self.backend):
                                self.sleep(0.12)
                                if not is_breakpoint_paused(self.backend) and callable(foreground) and foreground():
                                    paused_for = max(0., self.clock() - focus_lost_at)
                                    deadline += paused_for
                                    ctx.last_fix_wall += paused_for
                                    self.frame_gate.bump("focus_resumed", at_seq=ctx.last_seq)
                                    continue
                        self._emit(
                            "paused",
                            reason="已按 F8 断点暂停（可自由切窗口，按 F8 继续）" if bp_paused else "窗口失焦，正在自动找回前台...",
                        )
                        waiting_focus = True
                    if not bp_paused and lost_fg and should_auto_refocus(self.backend):
                        now_f = self.clock()
                        if (now_f - last_refocus_at) >= 1.2:
                            last_refocus_at = now_f
                            reactivate_backend_window(self.backend)
                    self.sleep(0.1)
                    continue
                if waiting_focus and request is None:
                    waiting_focus = False
                    paused_for = max(0., self.clock() - focus_lost_at)
                    deadline += paused_for
                    ctx.last_fix_wall += paused_for
                    if ctx.relock_started_at is not None:
                        ctx.relock_started_at += paused_for
                    if ctx.lost_started_at:
                        ctx.lost_started_at += paused_for
                    prog = getattr(self.navigator, "progress", None)
                    if prog is not None and getattr(prog, "_progress_at", None) is not None:
                        prog._progress_at += paused_for
                    if getattr(self.hfsm, "_state_entered_at", None) is not None:
                        self.hfsm._state_entered_at += paused_for
                    mode_ctrl = getattr(self, "mode_controller", None)
                    combat_eng = getattr(mode_ctrl, "combat", None) if mode_ctrl is not None else None
                    if combat_eng is not None and hasattr(combat_eng, "_shift_timers"):
                        try:
                            combat_eng._shift_timers(paused_for)
                        except Exception:
                            pass
                    self.frame_gate.bump("focus_resumed", at_seq=ctx.last_seq)
                    self._emit("resumed", reason="已从断点恢复，继续跑图", pausedSec=round(paused_for, 1))
                if request is None and self._waiting_for_refresh(ctx):
                    if self.control_failure:
                        result_status = self.control_failure
                        break
                    continue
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
            try:
                self._commit_route_optimizations(ctx, reload_nav=False)
            except Exception:
                pass
            self._release_motion(force_all=exc_to_raise is not None or result_status in ("interrupted", "emergency_stop"))
            if result_status == "finished" and self.route.type == "shiny" and not ctx.done and getattr(self, "last_alert", None):
                self._save(ctx, "SHINY_FOUND", force=True, extra={"status": result_status})
            elif result_status == "finished":
                self._save(ctx, "DONE", force=True, extra={"status": result_status})
            else:
                self._save(ctx, "SUSPENDED_CHECKPOINT", force=True, extra={"status": result_status})
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
            elapsed_sec = round(self.clock() - started, 2)
            _tot_s = max(0, int(round(elapsed_sec)))
            _h, _rem = divmod(_tot_s, 3600)
            _m, _s = divmod(_rem, 60)
            elapsed_zh = f"{_h}小时{_m}分{_s}秒" if _h > 0 else (f"{_m}分{_s}秒" if _m > 0 else f"{_s}秒")
            chests_cnt = int(getattr(self, "_chests_opened_count", 0) or 0)
            eggs_cnt = int(getattr(self, "_eggs_picked_count", 0) or 0)
            extra_summary: dict[str, Any] = {}
            if is_chest_route(self.route):
                extra_summary["chestsOpened"] = chests_cnt
                self._emit(
                    "collection_summary",
                    chestsOpened=chests_cnt,
                    elapsedSec=elapsed_sec,
                    elapsedText=elapsed_zh,
                    message=f"【本轮宝箱收集汇总】本轮成功收集宝箱 {chests_cnt} 个 · 用时 {elapsed_zh}",
                )
            elif is_egg_route(self.route):
                extra_summary["eggsPicked"] = eggs_cnt
                self._emit(
                    "collection_summary",
                    eggsPicked=eggs_cnt,
                    elapsedSec=elapsed_sec,
                    elapsedText=elapsed_zh,
                    message=f"【本轮奇波蛋收集汇总】本轮成功收集奇波蛋 {eggs_cnt} 个 · 用时 {elapsed_zh}",
                )
            self._emit(result_status, rounds=self.navigator.rounds_completed, totalRounds=self._max_rounds, elapsedSec=elapsed_sec, **extra_summary)
            self.last_result = TaskResult(result_status, self.navigator.rounds_completed, ticks, round(self.clock() - started, 3), self.task_id, {"routeId": self.route.id, "waypointIndex": self.navigator.index, **extra_summary})
        if exc_to_raise is not None:
            raise exc_to_raise
        return self.last_result
