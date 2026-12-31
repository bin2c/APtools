"""Unified explorer-style open-world flying Auto-Route task.

Replaces the fragile 7-layer Boss-preset replay stack for open-world flying scan routes
with the exact same clean single-loop node-cruising engine that powers AutoSegmentExplorer:
- Direct map-open & teleport to each segment's starting beacon (zero pre-teleport locate);
- Automatic waypoint decimation into clean ~35-40m cruise nodes (preserving corners/endpoints);
- Zero historical `FlightController` barrier aborts (`height_action_failed` / `route_too_far`);
- Real-time low-altitude closed loop (climb-debt CTRL repay + downhill probe + MountVision floor hop);
- 3-stage flying unstick (pure S backoff -> solid SPACE climb -> A/D+SPACE+yaw spiral turn);
- Full focus-loss pause/resume, forced Boss combat, shiny/egg pose feed, checkpoints, and RouteSelfOptimizer.
"""

from __future__ import annotations

from collections import deque
import json
import math
import time
from types import SimpleNamespace
from typing import Any, Callable

from ..backends.session_bridge import SessionBridge
from ..core.checkpoint import CheckpointStore
from ..core.config_schema import default_store
from ..core.contracts import map_transform, wrap_deg
from ..core.interrupts import InterruptManager, InterruptPriority
from ..core.navigator import Pose, Route
from ..core.rollback import RouteRollbackController
from ..core.route_optimizer import RouteSelfOptimizer
from ..core.steering import SteeringController
from ..perception.heading import HeadingEstimator, camera_from_frame
from ..perception.popup_guard import try_dismiss_popup_on_bus
from .route_context import RouteContext, TaskResult

__all__ = ["ExplorerRouteTask", "decimate_segment_to_nodes", "is_explorer_fly_route"]


def is_explorer_fly_route(route: Route, *, mount_mode: str = "") -> bool:
    """Return True when `route` is a pure flying open-world move route suited for ExplorerRouteTask."""
    if getattr(route, "type", "route") == "shiny":
        return False
    if route.segments:
        ordered = route.ordered_segments()
        return bool(ordered) and all(
            getattr(seg, "mode", "") == "fly" and getattr(seg, "action", "move") == "move"
            for seg in ordered
        )
    return str(mount_mode or "").lower() == "fly"


def decimate_segment_to_nodes(
    region: str,
    waypoints: list[Any],
    *,
    step_world: float = 36.0,
    corner_deg: float = 38.0,
    min_corner_step_world: float = 6.0,
) -> list[tuple[int, float, float]]:
    """Decimate dense recorded waypoints into clean ~36m cruise nodes while keeping corners & endpoints.

    Returns list of `(local_wp_index, canvas_x, canvas_y)`.
    """
    n = len(waypoints)
    if n == 0:
        return []
    tf = map_transform(region)
    pts_c = [(float(w.x), float(w.y)) for w in waypoints]
    if n <= 2:
        return [(i, pts_c[i][0], pts_c[i][1]) for i in range(n)]
    pts_w = [tf.canvas_to_world(x, y) for x, y in pts_c]

    out: list[tuple[int, float, float]] = [(0, pts_c[0][0], pts_c[0][1])]
    last_kept = 0
    acc_dist = 0.0
    prev_dir: float | None = None

    for i in range(1, n - 1):
        d_prev = math.dist(pts_w[i - 1], pts_w[i])
        acc_dist += d_prev
        d_from_kept = math.dist(pts_w[last_kept], pts_w[i])
        in_dx, in_dy = pts_w[i][0] - pts_w[last_kept][0], pts_w[i][1] - pts_w[last_kept][1]
        out_dx, out_dy = pts_w[i + 1][0] - pts_w[i][0], pts_w[i + 1][1] - pts_w[i][1]
        in_dir = math.degrees(math.atan2(in_dy, in_dx)) if math.hypot(in_dx, in_dy) >= 1.0 else prev_dir
        out_dir = math.degrees(math.atan2(out_dy, out_dx)) if math.hypot(out_dx, out_dy) >= 0.5 else in_dir
        sharp = False
        if in_dir is not None and out_dir is not None and d_from_kept >= min_corner_step_world:
            sharp = abs(wrap_deg(out_dir - in_dir)) >= corner_deg
        if acc_dist >= step_world or d_from_kept >= step_world * 1.15 or sharp:
            out.append((i, pts_c[i][0], pts_c[i][1]))
            last_kept = i
            acc_dist = 0.0
            prev_dir = out_dir
        elif prev_dir is None and d_prev >= 1.5:
            prev_dir = out_dir

    # Always preserve the exact segment endpoint.
    if out[-1][0] != n - 1:
        if len(out) >= 2 and math.dist(pts_w[out[-1][0]], pts_w[n - 1]) < 8.0:
            out[-1] = (n - 1, pts_c[-1][0], pts_c[-1][1])
        else:
            out.append((n - 1, pts_c[-1][0], pts_c[-1][1]))
    return out


class _StateStub:
    """Lightweight HFSM-compatible stub for runner.py heartbeat and team-switch hooks."""

    def __init__(self) -> None:
        self.current = "starting"
        self.current_state = "starting"

    def set(self, name: str) -> None:
        self.current = name
        self.current_state = name

    def stack(self) -> list[str]:
        return [self.current]


class _NavigatorStub:
    """Lightweight navigator-compatible progress holder for runner.py heartbeat & checkpoints."""

    def __init__(self) -> None:
        self.rounds_completed = 0
        self.index = 0
        self._recorded_walk = False


class ExplorerRouteTask:
    """Single-loop open-world flying Auto-Route engine sharing AutoSegmentExplorer's smooth flight core."""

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
        hold_on_interrupt: bool = True,
        pre_tick_hook: Callable[[RouteContext], None] | None = None,
        route_combat_handler: Any | None = None,
        routes_path: str | None = None,
        auto_optimize: bool = True,
        node_step_world: float = 36.0,
        node_arrive_world: float = 15.5,
        node_timeout_sec: float = 26.0,
        low_probe_interval_world: float = 24.0,
        low_probe_ctrl_sec: float = 0.45,
        max_skipped_nodes: int = 5,
    ):
        self.hub = hub
        self.locator = locator
        self.backend = backend
        self.route = route
        self.cfg = config or default_store().load("tasks")
        self.nav_cfg = nav_config or default_store().load("navigation")
        self.route_cfg = self.cfg["route"]
        self.checkpoints = checkpoints
        self.bridge = bridge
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
        self.route_combat_handler = route_combat_handler
        self.node_step_world = float(node_step_world)
        self.node_arrive_world = float(node_arrive_world)
        self.node_timeout_sec = float(node_timeout_sec)
        self.low_probe_interval_world = float(low_probe_interval_world)
        self.low_probe_ctrl_sec = float(low_probe_ctrl_sec)
        self.max_skipped_nodes = int(max_skipped_nodes)

        self.lease_touch: Callable[[], None] | None = None
        self.hfsm = _StateStub()
        self.navigator = _NavigatorStub()
        self._current_ctx: RouteContext | None = None
        self._held: set[str] = set()
        self._last_report = float("-inf")
        self._last_save = float("-inf")
        self._max_rounds = 1
        self.last_result: TaskResult | None = None

        self.optimizer = RouteSelfOptimizer(
            route,
            routes_path=routes_path,
            enabled=bool(auto_optimize and routes_path),
            on_event=lambda ev, fields: self._emit(ev, **fields),
        )

    # -- key / telemetry helpers -----------------------------------------
    def _set_keys(self, wanted: set[str]) -> None:
        for key in list(self._held - wanted):
            try:
                self.backend.key_up(key)
            except Exception:
                pass
            self._held.discard(key)
        for key in wanted:
            if key not in self._held:
                try:
                    self.backend.key_down(key)
                    self._held.add(key)
                except Exception:
                    pass

    def _release_all(self, *, force_all: bool = False) -> None:
        self._set_keys(set())
        if force_all:
            try:
                self.backend.keyguard.release_all()
            except Exception:
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass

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

    def _save(self, ctx: RouteContext, state: str, *, force: bool = False, extra: dict | None = None) -> None:
        now = self.clock()
        if not force and now - self._last_save < float(self.cfg["telemetry"]["checkpoint_every_progress_sec"]):
            return
        self._last_save = now
        pose = {"x": round(ctx.pose.x, 2), "y": round(ctx.pose.y, 2), "heading": ctx.pose.heading} if ctx.pose else None
        detail = {
            "routeId": self.route.id,
            "routeName": self.route.name,
            "region": self.route.region,
            "roundsCompleted": self.navigator.rounds_completed,
            "waypointIndex": self.navigator.index,
            "segmentPos": ctx.active_segment_pos,
            "pose": pose,
            "startAligned": True,
            **(extra or {}),
        }
        total_wps = max(1, len(self.route.waypoints))
        if self.checkpoints is not None:
            try:
                self.checkpoints.save(
                    self.task_id, self.task_name, self.navigator.index, total_wps, state, detail,
                    detail_max_chars=int(self.cfg["checkpoint"]["detail_max_chars"]),
                )
            except Exception:
                pass
        if self.bridge is not None:
            try:
                self.bridge.send_checkpoint(
                    self.task_id, self.task_name, self.navigator.index, total_wps, state,
                    json.dumps(detail, ensure_ascii=False),
                )
            except Exception:
                pass

    def _check_interrupt(self, ctx: RouteContext, stop_event: Any | None) -> str | None:
        if stop_event is not None and stop_event.is_set():
            return "stopped"
        req = self.interrupts.triggering_now()
        if req is None:
            return None
        self._release_all(force_all=True)
        self.optimizer.reset_episode("interrupt")
        self.hfsm.set("paused")
        self._emit("paused", reason=req.name, priority=int(req.priority), round=self.navigator.rounds_completed + 1)
        self._save(ctx, "SUSPENDED_CHECKPOINT", force=True, extra={"interrupt": req.name, "priority": int(req.priority)})
        if req.priority >= InterruptPriority.EMERGENCY_STOP:
            return "emergency_stop"
        if not self.hold_on_interrupt:
            return "interrupted"
        # Hold silently until the user resumes or stops.
        while True:
            if stop_event is not None and stop_event.is_set():
                return "stopped"
            cur = self.interrupts.triggering_now()
            if cur is None:
                self.hfsm.set("follow")
                self._emit("following", round=self.navigator.rounds_completed + 1, message="已恢复自动跑图")
                return None
            if cur.priority >= InterruptPriority.EMERGENCY_STOP:
                return "emergency_stop"
            self.sleep(0.1)

    def _wait_focus(self, ctx: RouteContext, stop_event: Any | None) -> float:
        fg = getattr(self.backend, "_is_foreground", None) or getattr(self.backend, "is_foreground", None)
        if not callable(fg) or fg():
            return 0.0
        self._release_all(force_all=True)
        self.optimizer.reset_episode("focus_lost")
        self.hfsm.set("paused")
        self._emit("paused", reason="请切回游戏窗口，跑图将自动继续")
        lost_at = self.clock()
        while not fg():
            if stop_event is not None and stop_event.is_set():
                return max(0.0, self.clock() - lost_at)
            req = self.interrupts.triggering_now()
            if req is not None and req.priority >= InterruptPriority.EMERGENCY_STOP:
                return max(0.0, self.clock() - lost_at)
            self.sleep(0.1)
        paused_sec = max(0.0, self.clock() - lost_at)
        self.hfsm.set("follow")
        self._emit("resumed", reason="游戏窗口已恢复前台", pausedSec=round(paused_sec, 1))
        return paused_sec

    def _after_landing(self, outcome: Any, ctx: RouteContext) -> None:
        """Keep the track verified by TeleportController. Never steer from a hint alone."""
        ctx.pose = None
        self._landing_canvas = None
        beacon = getattr(outcome, "beacon", None)
        if isinstance(beacon, dict) and (beacon.get("region") or self.route.region) == self.route.region:
            x, y = beacon.get("actualX"), beacon.get("actualY")
            if (beacon.get("landingFrames", 0) >= 2
                    and all(isinstance(v, (int, float)) and math.isfinite(v) for v in (x, y))):
                self._landing_canvas = (x, y)
                # The segment handler and this task share the same LocatorService.
                return
        if hasattr(self.locator, "reset"):
            self.locator.reset()

    def _teleport_to_segment(self, seg_pos: int, seg: Any, ctx: RouteContext) -> bool:
        self._landing_canvas = None
        self._release_all(force_all=True)
        self.optimizer.reset_episode("teleport")
        self.hfsm.set("start_align")
        if getattr(self.route, "start_choice", None) == "none" and seg_pos == 0:
            return True
        seg_tp = getattr(seg, "teleport_id", None)
        if not seg_tp and seg_pos == 0:
            seg_tp = self.route.start_teleport_id
        if seg_tp and self.beacon_teleport_handler is not None:
            self._emit("start_align", segment=seg.index, beacon=seg_tp, region=self.route.region,
                       message=f"直接打开地图传送至第 {seg_pos + 1} 段起点信标 {seg_tp}")
            try:
                outcome = self.beacon_teleport_handler(str(seg_tp), ctx.pose)
            except Exception as exc:
                self._emit("start_align", stage="exception", reason=str(exc))
                return False
            ok = bool(getattr(outcome, "ok", outcome is True)) or getattr(outcome, "reason", "") == "dry_run"
            if ok:
                self._after_landing(outcome, ctx)
            return ok
        if seg_pos == 0 and self.start_teleport_handler is not None:
            self._emit("start_align", segment=seg.index, beacon=self.route.start_teleport_id, region=self.route.region,
                       message=f"直接打开地图传送至 {self.route.region} 起点信标 {self.route.start_teleport_id or ''}".strip())
            try:
                outcome = self.start_teleport_handler(ctx.pose)
            except Exception as exc:
                self._emit("start_align", stage="exception", reason=str(exc))
                return False
            ok = bool(getattr(outcome, "ok", outcome is True)) or getattr(outcome, "reason", "") == "dry_run"
            if ok:
                self._after_landing(outcome, ctx)
            return ok
        return True

    def _ensure_flying(self, seg_idx: int) -> bool:
        if self.mount_controller is None:
            return True
        last_state = "unknown"
        last_reason = ""
        for attempt in range(2):
            try:
                res = self.mount_controller.ensure_mode("fly")
            except Exception as exc:
                self._emit("mount_failed", mode="fly", segment=seg_idx, reason=str(exc))
                return False
            ok = bool(getattr(res, "ok", res is True))
            reason = str(getattr(res, "reason", "") or "")
            state = str(getattr(res, "state", "") or "")
            last_state, last_reason = state, reason
            self._emit("mount_ready", mode="fly", segment=seg_idx, ok=ok, reason=reason, mountState=state, attempts=attempt + 1)
            if ok:
                return True
            if reason.startswith(("emergency", "interrupted")):
                return False
            # Bright scenery behind the bottom-right HUD (e.g. tp_fls_07 tents) can make state='unknown';
            # pan horizontally before retrying so darker terrain moves behind the HUD icons.
            if attempt == 0 and state == "unknown" and hasattr(self.backend, "move_rel"):
                try:
                    self.backend.move_rel(320, 0)
                except Exception:
                    pass
        if last_state == "unknown" and last_reason in ("timeout", "deadline", ""):
            # Do not skip an entire segment just because bright scenery washed out the HUD icons
            # after a verified landing; give a brief SPACE lift and continue cruising this segment.
            self._emit(
                "mount_ready",
                mode="fly",
                segment=seg_idx,
                ok=True,
                reason="bright_hud_fallback",
                mountState="unknown",
                message="起点背景偏亮致坐骑图标未确认，补按起飞后继续执行本段",
            )
            try:
                self.backend.key_down("SPACE")
                self.sleep(0.50)
                self.backend.key_up("SPACE")
            except Exception:
                self._release_all()
            return True
        return False

    def _restore_start_segment(self, ordered: list[Any], offsets: list[tuple[int, int]]) -> int:
        if self.checkpoints is None:
            return 0
        try:
            rec = self.checkpoints.load(self.task_id)
        except Exception:
            return 0
        if not rec or rec.get("state") == "DONE":
            return 0
        detail = rec.get("detailParsed") or {}
        rounds = max(0, int(detail.get("roundsCompleted", 0)))
        if rounds < self._max_rounds:
            self.navigator.rounds_completed = rounds
        saved_pos = detail.get("segmentPos")
        if isinstance(saved_pos, int) and 0 < saved_pos < len(ordered) and getattr(ordered[saved_pos], "teleport_id", None):
            self._emit("resuming", message=f"已恢复断点，直接开图传送至第 {saved_pos + 1}/{len(ordered)} 段继续",
                       segment=ordered[saved_pos].index, round=self.navigator.rounds_completed + 1)
            return saved_pos
        step_idx = int(rec.get("step_index", 0) or 0)
        for pos, (seg, (s_i, e_i)) in enumerate(zip(ordered, offsets)):
            if s_i <= step_idx <= e_i and pos > 0 and getattr(seg, "teleport_id", None):
                self._emit("resuming", message=f"已恢复断点，直接开图传送至第 {pos + 1}/{len(ordered)} 段继续",
                           segment=seg.index, round=self.navigator.rounds_completed + 1)
                return pos
        return 0

    def _commit_optimizations(self, *, reload_route: bool) -> None:
        if not self.optimizer.pending_patches:
            return
        new_route, _summary = self.optimizer.commit()
        if new_route is not None and reload_route:
            self.route = new_route

    # -- main loop -------------------------------------------------------
    def run(
        self,
        *,
        max_rounds: int | None = None,
        timeout_sec: float | None = None,
        stop_event: Any | None = None,
        resume: bool = True,
        max_ticks: int = 300_000,
    ) -> TaskResult:
        self._max_rounds = max(1, int(max_rounds if max_rounds is not None else self.route_cfg["default_max_rounds"]))
        started = self.clock()
        if timeout_sec is None:
            timeout_sec = max(1800.0, 3600.0 * self._max_rounds)
        deadline = started + float(timeout_sec)
        ctx = RouteContext(task_started_at=started, round_started_at=started)
        self._current_ctx = ctx
        ticks = 0
        result_status = "finished"
        coverage_gaps: list[dict] = []
        exc_to_raise: BaseException | None = None

        tf = map_transform(self.route.region)
        heading_est = HeadingEstimator(self.route.region)
        steering = SteeringController(self.nav_cfg.get("round005", {}) if isinstance(self.nav_cfg, dict) else {})
        rollback = RouteRollbackController(min_backtrack=4.0, max_backtrack=9.0)
        mount_vision = getattr(self.mount_controller, "vision", None)

        self._emit(
            "starting",
            route=self.route.id,
            routeName=self.route.name,
            region=self.route.region,
            totalRounds=self._max_rounds,
            routeType=self.route.type,
            segments=len(self.route.segments),
            isV2=self.route.is_v2,
            engine="explorer_flight",
            message=f"已启用流畅节点巡航飞行内核：{self.route.name}（共 {max(1, len(self.route.segments))} 段）",
        )

        try:
            first_lap = True
            while self.navigator.rounds_completed < self._max_rounds and ticks < max_ticks:
                ordered = (
                    list(self.route.ordered_segments())
                    if (self.route.is_v2 and self.route.segments)
                    else [SimpleNamespace(index=0, mode="fly", action="move", teleport_id=self.route.start_teleport_id, waypoints=list(self.route.waypoints))]
                )
                offsets = self.route.segment_offsets() if (self.route.is_v2 and self.route.segments) else [(0, max(0, len(self.route.waypoints) - 1))]
                start_seg_pos = self._restore_start_segment(ordered, offsets) if (first_lap and resume) else 0
                first_lap = False

                lap_aborted = False
                lap = self.navigator.rounds_completed + 1
                lap_gaps: list[dict] = []
                pending = deque((pos, 0, None) for pos in range(start_seg_pos, len(ordered)))

                def incomplete(pos, reason, reached=0, total=None, skipped=0):
                    gap = dict(round=lap, segment=pos + 1, reason=reason,
                               reachedNodes=reached, totalNodes=total, skippedNodes=skipped)
                    lap_gaps.append(gap)
                    coverage_gaps.append(gap)
                    self._emit("segment_incomplete", **gap,
                               message=f"第 {lap} 轮第 {pos+1}/{len(ordered)} 段未完整覆盖，已抵达 {reached}/{total or '?'} 个节点，继续后续任务")

                while pending:
                    seg_pos, attempt, obstacle = pending.popleft()
                    seg = ordered[seg_pos]
                    seg_start_wp, _seg_end_wp = offsets[seg_pos]
                    ctx.active_segment_pos = seg_pos
                    self.navigator.index = seg_start_wp

                    interrupted = self._check_interrupt(ctx, stop_event)
                    if interrupted is not None:
                        result_status = interrupted
                        lap_aborted = True
                        break
                    paused_sec = self._wait_focus(ctx, stop_event)
                    if paused_sec > 0.0:
                        deadline += paused_sec
                    if stop_event is not None and stop_event.is_set():
                        result_status = "stopped"
                        lap_aborted = True
                        break
                    if self.clock() >= deadline:
                        result_status = "deadline"
                        lap_aborted = True
                        break

                    # 1. Direct map-open & teleport to this segment's starting beacon (zero pre-teleport locate!).
                    tp_ok = self._teleport_to_segment(seg_pos, seg, ctx)
                    if not tp_ok and not (stop_event is not None and stop_event.is_set()):
                        tp_ok = self._teleport_to_segment(seg_pos, seg, ctx)
                    if not tp_ok:
                        if stop_event is not None and stop_event.is_set():
                            result_status = "stopped"
                            lap_aborted = True
                            break
                        incomplete(seg_pos, "teleport_failed")
                        self._emit("recovering", segment=seg.index,
                                   message=f"第 {seg_pos + 1}/{len(ordered)} 段起点传送失败，尝试跳到下一段继续")
                        continue

                    # 2. Ensure flying mount right after landing.
                    if not self._ensure_flying(seg.index):
                        if stop_event is not None and stop_event.is_set():
                            result_status = "stopped"
                            lap_aborted = True
                            break
                        incomplete(seg_pos, "mount_failed")
                        self._emit("recovering", segment=seg.index,
                                   message=f"第 {seg_pos + 1}/{len(ordered)} 段切飞行坐骑失败，尝试跳到下一段继续")
                        continue

                    # 3. Decimate segment's recorded waypoints into clean ~36m cruise nodes.
                    nodes = decimate_segment_to_nodes(
                        self.route.region, list(seg.waypoints), step_world=self.node_step_world,
                    )
                    if len(nodes) < 2:
                        incomplete(seg_pos, 'empty_segment')
                        continue
                    nodes_world = [tf.canvas_to_world(cx, cy) for _, cx, cy in nodes]
                    # Load only preventive climb events explicitly learned by RouteSelfOptimizer
                    # (never replay noisy legacy recorded altitude events).
                    opt_climbs: list[tuple[int, tuple[float, float], float]] = []
                    for ev_idx, ae in enumerate(getattr(seg, "altitude_events", ()) or ()):
                        if (
                            getattr(ae, "kind", "") == "climb"
                            and str(getattr(ae, "end_scene", "") or "") == ("0" * 60 + "c11b")
                        ):
                            dur = float(getattr(ae, "duration", 0.8) or 0.8)
                            opt_climbs.append((ev_idx, tf.canvas_to_world(float(ae.x), float(ae.y)), max(0.4, min(1.8, dur))))
                    if obstacle is not None:
                        # One preventive climb on the retry only. Never change the saved route.
                        before = nodes_world[max(0, obstacle - 2)]
                        opt_climbs.insert(0, (-1, before, 1.5))
                    triggered_opt_climbs: set[int] = set()

                    # Reset per-segment flight state cleanly (zero stale debt / zero stale rollback).
                    heading_est.reset("segment_start")
                    steering.reset(keep_gain=True, reason="segment_start")
                    rollback.reset(keep_history=False)
                    self.optimizer.reset_episode("segment_start")
                    self.hfsm.set("follow")
                    self._emit(
                        "segment_ready",
                        segment=seg.index,
                        mode="fly",
                        action="move",
                        nodes=len(nodes) - 1,
                        round=self.navigator.rounds_completed + 1,
                        message=f"第 {seg_pos + 1}/{len(ordered)} 段已起飞，开始巡航（{len(nodes) - 1} 个平滑节点）",
                    )

                    node_idx = 1
                    node_started = self.clock()
                    best_dist_to_node = float("inf")
                    last_fix_wall = node_started
                    missing_since = None
                    searched_nearby = False
                    last_canvas = self._landing_canvas
                    stop_reason = "node_timeout"
                    first_skipped = None
                    last_world: tuple[float, float] | None = None
                    last_t: float | None = None
                    pos_window: deque[tuple[float, float, float]] = deque(maxlen=40)
                    speed = 0.0
                    travel_s = 0.0
                    since_low_probe = 0.0
                    stalled_since: float | None = None
                    hover_turn_since: float | None = None
                    floor_touch_frames = 0
                    floor_hop_cooldown_until = 0.0
                    altitude_debt_sec = 0.0
                    clear_cruise_sec = 0.0
                    climb_until = 0.0
                    descend_until = 0.0
                    no_sprint_until = 0.0
                    # 3-stage unstick timers: S backoff -> solid SPACE climb -> A/D+SPACE+yaw turn
                    # plus cave-trap detection (deep reverse without SPACE -> teleport to next segment).
                    unstick_back_until = 0.0
                    unstick_climb_until = 0.0
                    unstick_turn_until = 0.0
                    cave_retreat_until = 0.0
                    cave_retreat_ctrl_until = 0.0
                    trap_anchor_world: tuple[float, float] | None = None
                    last_timeout_world: tuple[float, float] | None = None
                    consecutive_same_spot_timeouts = 0
                    spiral_dir = "A"
                    unstick_attempts_on_node = 0
                    skipped_nodes = 0
                    last_logged_action = ""

                    while node_idx < len(nodes) and ticks < max_ticks:
                        ticks += 1
                        if self.pre_tick_hook is not None:
                            try:
                                self.pre_tick_hook(ctx)
                            except Exception:
                                pass
                        interrupted = self._check_interrupt(ctx, stop_event)
                        if interrupted is not None:
                            result_status = interrupted
                            lap_aborted = True
                            break
                        paused_sec = self._wait_focus(ctx, stop_event)
                        if paused_sec > 0.0:
                            deadline += paused_sec
                            node_started += paused_sec
                            last_fix_wall += paused_sec
                            if missing_since is not None:
                                missing_since += paused_sec
                            if stalled_since is not None:
                                stalled_since += paused_sec
                            if last_t is not None:
                                last_t += paused_sec
                            climb_until = max(0.0, climb_until + paused_sec) if climb_until > 0 else 0.0
                            descend_until = max(0.0, descend_until + paused_sec) if descend_until > 0 else 0.0
                            unstick_back_until = max(0.0, unstick_back_until + paused_sec) if unstick_back_until > 0 else 0.0
                            unstick_climb_until = max(0.0, unstick_climb_until + paused_sec) if unstick_climb_until > 0 else 0.0
                            unstick_turn_until = max(0.0, unstick_turn_until + paused_sec) if unstick_turn_until > 0 else 0.0
                            cave_retreat_until = max(0.0, cave_retreat_until + paused_sec) if cave_retreat_until > 0 else 0.0
                            cave_retreat_ctrl_until = max(0.0, cave_retreat_ctrl_until + paused_sec) if cave_retreat_ctrl_until > 0 else 0.0
                            no_sprint_until = max(0.0, no_sprint_until + paused_sec) if no_sprint_until > 0 else 0.0
                            continue
                        now = self.clock()
                        if now >= deadline:
                            result_status = "deadline"
                            lap_aborted = True
                            break

                        frame = self.hub.wait_next(ctx.last_seq, timeout=0.06)
                        if frame is None:
                            if now - last_fix_wall > .25:
                                self._release_all()
                            if now - last_fix_wall > 8.0:
                                stop_reason = "no_frame"
                                break
                            continue
                        ctx.last_seq = max(ctx.last_seq, int(getattr(frame, "seq", ctx.last_seq)))
                        ctx.frame = frame
                        if self.lease_touch is not None:
                            try:
                                self.lease_touch()
                            except Exception:
                                pass
                        now = self.clock()

                        # Forced Boss combat check (e.g. knocked off mount into a Boss fight).
                        if self.route_combat_handler is not None:
                            try:
                                if self.route_combat_handler.detect_forced_combat(frame, expected_mode="fly", mount_vision=mount_vision):
                                    self._release_all(force_all=True)
                                    self.hfsm.set("combat")
                                    self.optimizer.reset_episode("route_combat")
                                    self._emit("route_combat_start", waypoint=self.navigator.index,
                                               message="检测到被强制进入 Boss 战斗，暂停飞行并自动接战")
                                    res = self.route_combat_handler.engage_and_kill(stop_event=stop_event, region=self.route.region)
                                    after = self.clock()
                                    last_fix_wall = after
                                    node_started = after
                                    stalled_since = None
                                    self._emit("route_combat_done", victory=bool(res.get("victory")),
                                               reason=str(res.get("reason", "")), message="战斗结束，正在重新起飞继续巡航")
                                    self._ensure_flying(seg.index)
                                    self.hfsm.set("follow")
                                    continue
                            except Exception:
                                pass

                        fix = self.locator.locate(frame.image, ts=getattr(frame, "ts", now))
                        if fix is None or (fix.region and fix.region != self.route.region):
                            if missing_since is None:
                                missing_since = now
                            gap = now - last_fix_wall
                            if gap >= .25 or fix is not None:
                                self._release_all()
                            if gap >= 1.0 and now - getattr(self, "_last_popup_check", -1e9) >= 1.5:
                                self._last_popup_check = now
                                pop = try_dismiss_popup_on_bus(
                                    bus=self.hub,
                                    backend=self.backend,
                                    clock=self.clock,
                                    sleep=self.sleep,
                                    stop_check=lambda: bool(stop_event is not None and stop_event.is_set()),
                                    report=lambda msg, fields: self._emit("popup_dismiss", message=msg, **fields),
                                    release_fn=lambda: self._release_all(force_all=True),
                                    touch_fn=self.lease_touch,
                                    initial_image=getattr(frame, "image", None),
                                )
                                if pop.dismissed:
                                    after = self.clock()
                                    deadline += pop.elapsed_sec
                                    node_started += pop.elapsed_sec
                                    last_fix_wall = after
                                    missing_since = None
                                    searched_nearby = False
                                    if stalled_since is not None:
                                        stalled_since += pop.elapsed_sec
                                    if last_t is not None:
                                        last_t += pop.elapsed_sec
                                    self._last_popup_check = after
                                    continue
                            if gap >= 1.5 and not searched_nearby:
                                self.hfsm.set("lost_lock")
                                searched_nearby = True
                                self._emit("lost_lock", segment=seg.index, node=node_idx, round=lap,
                                           reason="wrong_region" if fix is not None else getattr(self.locator, "last_miss", ""),
                                           message=f"第 {lap} 轮第 {seg_pos+1} 段节点 {node_idx} 定位丢失，已松键重新定位")
                                if last_canvas and hasattr(self.locator, "expect_landing"):
                                    self.locator.expect_landing(self.route.region, *last_canvas)
                            if gap >= 8.0:
                                stop_reason = "lost_lock"
                                break
                            continue
                        if missing_since is not None:
                            node_started += max(0., now - missing_since)
                            if searched_nearby:
                                self.hfsm.set("follow")
                                self._emit("relocked", segment=seg.index, node=node_idx, round=lap,
                                           message=f"第 {lap} 轮第 {seg_pos+1} 段已恢复定位，继续节点 {node_idx}")
                                pos_window.clear()
                                last_world = last_t = stalled_since = None
                                speed = 0.
                                heading_est.reset("relocked")
                                steering.reset(keep_gain=True, reason="relocked")
                            missing_since = None
                            searched_nearby = False
                        last_fix_wall = now
                        last_canvas = (float(fix.x), float(fix.y))
                        pose = Pose(float(fix.x), float(fix.y), fix.heading, now, float(getattr(fix, "confidence", 1.0) or 1.0))
                        ctx.pose = pose
                        world = tf.canvas_to_world(pose.x, pose.y)

                        dt = 0.0 if last_t is None else max(0.0, now - last_t)
                        if last_world is not None and dt > 0.01:
                            step_d = math.dist(last_world, world)
                            if step_d / dt < 60.0:
                                travel_s += step_d
                                since_low_probe += step_d
                        last_world, last_t = world, now
                        pos_window.append((now, world[0], world[1]))
                        while len(pos_window) > 2 and now - pos_window[0][0] > 1.0:
                            pos_window.popleft()
                        if len(pos_window) >= 2 and now - pos_window[0][0] >= 0.35:
                            w_dt = now - pos_window[0][0]
                            w_disp = math.hypot(world[0] - pos_window[0][1], world[1] - pos_window[0][2])
                            speed = w_disp / max(0.2, w_dt)
                        else:
                            speed = 0.0

                        target_local_wp, target_cx, target_cy = nodes[node_idx]
                        self.navigator.index = seg_start_wp + target_local_wp
                        target_w = nodes_world[node_idx]
                        dist_to_node = math.dist(world, target_w)

                        # Arrive inside generous flight radius OR when we already passed the node toward the next node
                        # (prevents wide-turning flying mounts from orbiting a node like a satellite).
                        passed_to_next = False
                        if node_idx + 1 < len(nodes) and dist_to_node <= max(24.0, self.node_arrive_world * 1.6):
                            next_w = nodes_world[node_idx + 1]
                            seg_span = math.dist(target_w, next_w)
                            if seg_span > 5.0 and math.dist(world, next_w) < seg_span:
                                passed_to_next = True
                        if dist_to_node <= self.node_arrive_world or passed_to_next:
                            node_idx += 1
                            node_started = now
                            best_dist_to_node = float("inf")
                            stalled_since = None
                            hover_turn_since = None
                            unstick_attempts_on_node = 0
                            trap_anchor_world = None
                            consecutive_same_spot_timeouts = 0
                            continue

                        # Progress-aware node timeout: while we are actively closing in on the node,
                        # refresh the timeout window so a mount that just broke free is NEVER cut off mid-flight!
                        if dist_to_node < best_dist_to_node - 10.0:
                            best_dist_to_node = dist_to_node
                            node_started = max(node_started, now - 6.0)

                        if now - node_started > self.node_timeout_sec:
                            if speed >= 2.2 and dist_to_node <= best_dist_to_node + 12.0:
                                # Still cruising cleanly toward target — grant a short extension instead of aborting!
                                node_started = now - max(0.0, self.node_timeout_sec - 8.0)
                            else:
                                skipped_nodes += 1
                                first_skipped = first_skipped or node_idx
                                self.optimizer.reset_episode("node_timeout")
                                if speed < 2.0 and last_timeout_world is not None and math.dist(world, last_timeout_world) <= 22.0:
                                    consecutive_same_spot_timeouts += 1
                                else:
                                    consecutive_same_spot_timeouts = 1 if speed < 2.0 else 0
                                last_timeout_world = world
                                if consecutive_same_spot_timeouts >= 2:
                                    self._release_all()
                                    stop_reason = "cave_or_pocket_trap"
                                    self._emit(
                                        "recovering",
                                        segment=seg.index,
                                        node=node_idx,
                                        reason="cave_or_pocket_trap",
                                        message=f"第 {seg_pos + 1} 段疑似陷入山洞/封闭死角（同处连续超时），已松键",
                                    )
                                    break
                                self._emit("recovering", segment=seg.index, node=node_idx, skipped=skipped_nodes,
                                           message=f"第 {seg_pos + 1} 段节点 {node_idx}/{len(nodes) - 1} 超时，跳过前往下个节点")
                                if skipped_nodes <= self.max_skipped_nodes and node_idx + 1 < len(nodes):
                                    node_idx += 1
                                    node_started = now
                                    best_dist_to_node = float("inf")
                                    stalled_since = None
                                    unstick_attempts_on_node = 0
                                    trap_anchor_world = None
                                    unstick_back_until = unstick_climb_until = unstick_turn_until = 0.0
                                    cave_retreat_until = cave_retreat_ctrl_until = 0.0
                                    continue
                                break

                        # Track stall vs clean cruise.
                        if speed < 1.25:
                            stalled_since = stalled_since or now
                            clear_cruise_sec = 0.0
                        else:
                            stalled_since = None
                            if speed >= 2.2:
                                clear_cruise_sec += dt
                        stalled_sec = 0.0 if stalled_since is None else max(0.0, now - stalled_since)

                        rollback.record(
                            world, s=travel_s, leg_pos=0, local_edge=node_idx,
                            cross_track=0.0, speed=speed, stalled_sec=stalled_sec, now=now,
                        )

                        camera_deg, camera_q, camera_edges = camera_from_frame(frame, self.locator)
                        heading = heading_est.update(
                            frame.seq, now, body_deg=fix.heading, camera_deg=camera_deg,
                            camera_quality=camera_q, camera_edges_supported=camera_edges,
                            point_world=world, pose_quality=pose.quality,
                        )
                        heading_deg = heading.heading_deg if heading is not None else fix.heading
                        bearing = tf.bearing_deg(world, target_w)

                        # Real-time anti-landing floor guard while descending with CTRL.
                        # Require 3 consecutive frames of confirmed ground-mount ("mount") HUD + cooldown
                        # so a single noisy frame (e.g. CTRL icon dimming or bright grass) NEVER cancels
                        # CTRL and ratchets the mount upward with repeated SPACE hops!
                        if mount_vision is not None and now < descend_until and now >= floor_hop_cooldown_until:
                            try:
                                msnap = mount_vision.inspect(frame.image)
                                if msnap is not None and msnap.state == "mount":
                                    floor_touch_frames += 1
                                    if floor_touch_frames >= 3:
                                        floor_touch_frames = 0
                                        floor_hop_cooldown_until = now + 4.0
                                        descend_until = 0.0
                                        altitude_debt_sec = 0.0
                                        climb_until = max(climb_until, now + 0.22)
                                        self._emit("low_floor_guard", mountState=msnap.state, waypoint=self.navigator.index)
                                else:
                                    floor_touch_frames = 0
                            except Exception:
                                floor_touch_frames = 0
                        else:
                            floor_touch_frames = 0

                        wanted_keys: set[str] = set()
                        yaw_dx = 0
                        fly_action = "normal"
                        handled_stall = False

                        # Active cave retreat (no SPACE into ceiling!) or 3-stage unstick:
                        #   Stage 1: Pure S backoff (0.55s)
                        #   Stage 2: Solid SPACE climb (1.25s)
                        #   Stage 3: Side + SPACE + continuous horizontal turn (0.80s)
                        if now < cave_retreat_until:
                            handled_stall = True
                            stalled_since = now
                            no_sprint_until = max(no_sprint_until, now + 3.0)
                            wanted_keys.add("S")
                            if now < cave_retreat_ctrl_until:
                                wanted_keys.add("CTRL")
                            elif now > cave_retreat_until - 0.7:
                                wanted_keys.add(spiral_dir)
                                yaw_dx = -24 if spiral_dir == "A" else 24
                            fly_action = "cave_retreat"
                        elif now < unstick_turn_until:
                            handled_stall = True
                            stalled_since = now
                            no_sprint_until = max(no_sprint_until, now + 3.0)
                            if now < unstick_back_until:
                                wanted_keys.add("S")
                                fly_action = "unstick_backoff"
                            elif now < unstick_climb_until:
                                wanted_keys.add("SPACE")
                                fly_action = "unstick_climb"
                            else:
                                wanted_keys.update({spiral_dir, "SPACE"})
                                yaw_dx = -28 if spiral_dir == "A" else 28
                                fly_action = "spiral_unstick"
                        elif rollback.active:
                            rb = rollback.tick(
                                world, bearing_fn=tf.bearing_deg, heading_deg=heading_deg,
                                camera_deg=camera_deg, camera_quality=camera_q, now=now,
                            )
                            if rb.status == "retracing" and rb.keys:
                                wanted_keys.update(rb.keys)
                                fly_action = "rollback_retrace"
                                handled_stall = True
                            else:
                                # Finished/aborted rollback -> immediately run 3-stage backoff + SPACE climb + turn!
                                trap_anchor_world = trap_anchor_world or world
                                unstick_back_until = now + 0.45
                                unstick_climb_until = now + 1.70
                                unstick_turn_until = now + 2.50
                                altitude_debt_sec = min(3.5, altitude_debt_sec + 1.45)
                                spiral_dir = "D" if spiral_dir == "A" else "A"
                                stalled_since = now
                                unstick_attempts_on_node += 1
                                wanted_keys.add("S")
                                fly_action = "unstick_backoff"
                                handled_stall = True
                        elif stalled_sec > 1.35:
                            if trap_anchor_world is None or math.dist(world, trap_anchor_world) > 18.0:
                                trap_anchor_world = world
                                unstick_attempts_on_node = 0
                            if unstick_attempts_on_node >= 3 and math.dist(world, trap_anchor_world) <= 18.0:
                                # Even deep cave retreat + multiple climbs could not escape this enclosed pocket:
                                # immediately teleport out to the next segment instead of trapping forever!
                                self._release_all()
                                self.optimizer.reset_episode("cave_trap")
                                stop_reason = "cave_or_pocket_trap"
                                self._emit(
                                    "recovering",
                                    segment=seg.index,
                                    node=node_idx,
                                    reason="cave_or_pocket_trap",
                                    message=f"第 {seg_pos + 1} 段检测到困在山洞/封闭死角（爬升与倒退均无法脱困），已松键",
                                )
                                break
                            if unstick_attempts_on_node == 2 and math.dist(world, trap_anchor_world) <= 18.0:
                                # Twice climbing failed in the same spot -> likely under a cave ceiling!
                                # Drop gently and reverse straight out (NO SPACE into the roof!).
                                cave_retreat_ctrl_until = now + 0.40
                                cave_retreat_until = now + 2.20
                                spiral_dir = "D" if spiral_dir == "A" else "A"
                                stalled_since = now
                                unstick_attempts_on_node += 1
                                wanted_keys.update({"S", "CTRL"})
                                fly_action = "cave_retreat"
                                handled_stall = True
                                self._emit(
                                    "recovering",
                                    segment=seg.index,
                                    node=node_idx,
                                    reason="cave_retreat",
                                    message=f"第 {seg_pos + 1} 段爬升受阻（疑似山洞/岩顶），尝试低空深倒车退出洞口",
                                )
                            elif unstick_attempts_on_node == 0 and rollback.can_start(leg_pos=0, local_edge=node_idx, now=now):
                                rollback.begin(
                                    world, leg_pos=0, local_edge=node_idx, current_s=travel_s,
                                    camera_deg=camera_deg if (camera_deg is not None and camera_q >= 0.25) else heading_deg,
                                    now=now,
                                )
                                fly_action = "rollback_retrace"
                                handled_stall = True
                            else:
                                # Direct 3-stage unstick: S (0.55s) -> SPACE (1.25s) -> A/D+SPACE+yaw (0.80s)
                                unstick_back_until = now + 0.55
                                unstick_climb_until = now + 1.80
                                unstick_turn_until = now + 2.60
                                altitude_debt_sec = min(3.5, altitude_debt_sec + 1.45)
                                spiral_dir = "D" if spiral_dir == "A" else "A"
                                stalled_since = now
                                unstick_attempts_on_node += 1
                                wanted_keys.add("S")
                                fly_action = "unstick_backoff"
                                handled_stall = True

                        if not handled_stall:
                            # Execute learned preventive climbs from RouteSelfOptimizer before hitting known obstacles!
                            if opt_climbs and now >= climb_until:
                                for ev_idx, c_world, c_dur in opt_climbs:
                                    if ev_idx not in triggered_opt_climbs and math.dist(world, c_world) <= 22.0:
                                        triggered_opt_climbs.add(ev_idx)
                                        descend_until = 0.0
                                        climb_until = max(climb_until, now + c_dur)
                                        altitude_debt_sec = min(3.0, altitude_debt_sec + c_dur * 0.7)
                                        self._emit("flight_input", waypoint=self.navigator.index, action="opt_preventive_climb",
                                                   duration=round(c_dur, 2))
                                        break
                            decision = steering.decide(
                                seq=frame.seq, target_deg=bearing, heading_deg=heading_deg, now=now,
                                mode="fly", moving=speed > 0.5, wanted_forward=True, speed=speed,
                                pose_quality=pose.quality,
                                source=heading.source if heading else "fixed_pose",
                            )
                            if decision.reason == "steering_calibration_failed":
                                steering.reset(keep_gain=False, reason="explorer_recal")
                                heading_est.reset("explorer_recal")
                                decision = steering.decide(
                                    seq=frame.seq, target_deg=bearing, heading_deg=heading_deg, now=now,
                                    mode="fly", moving=speed > 0.5, wanted_forward=True, speed=speed,
                                    pose_quality=pose.quality,
                                    source=heading.source if heading else "fixed_pose",
                                )
                            yaw_dx = int(decision.dx)
                            err_abs = abs(decision.error_deg or 0.0)
                            want_fwd = bool(decision.forward)
                            if not want_fwd:
                                hover_turn_since = hover_turn_since or now
                                # On a flying mount, mouse yaw alone rotates camera without rotating the body arrow
                                # until W is pressed. Never hover frozen with keys=[] past 0.45s!
                                if now - hover_turn_since >= 0.45 or err_abs <= 58.0:
                                    want_fwd = True
                            else:
                                hover_turn_since = None
                            if want_fwd:
                                wanted_keys.add("W")
                                # Steady flight: never sprint in curves, near nodes, while descending, or after unstick!
                                if (err_abs <= 10.0
                                        and dist_to_node > 25.0
                                        and now >= no_sprint_until
                                        and now >= climb_until
                                        and now >= descend_until):
                                    wanted_keys.add("SHIFT")
                            # Real-time low-altitude closed loop:
                            # NEVER push back down with CTRL on the same node where we just had to unstick
                            # (unstick_attempts_on_node == 0), AND wait 3.5s after unstick + 2.0s smooth cruise!
                            post_unstick_clear = (
                                unstick_attempts_on_node == 0
                                and now >= max(unstick_turn_until, cave_retreat_until) + 3.5
                            )
                            if ("W" in wanted_keys and altitude_debt_sec >= 0.25 and clear_cruise_sec >= 2.0
                                    and post_unstick_clear and now >= climb_until and now >= descend_until):
                                repay = min(1.1, altitude_debt_sec)
                                descend_until = now + repay
                                altitude_debt_sec = max(0.0, altitude_debt_sec - repay)
                                since_low_probe = 0.0
                                wanted_keys.discard("SHIFT")
                                fly_action = "altitude_debt_repay"
                            elif ("W" in wanted_keys and err_abs <= 22.0 and post_unstick_clear
                                  and speed >= 2.0 and since_low_probe >= self.low_probe_interval_world
                                  and now >= climb_until and now >= descend_until):
                                since_low_probe = 0.0
                                descend_until = now + self.low_probe_ctrl_sec
                                wanted_keys.discard("SHIFT")
                                fly_action = "low_altitude_trim"

                        if now < climb_until:
                            wanted_keys.add("SPACE")
                            if fly_action == "normal":
                                fly_action = "low_floor_hop"
                        elif now < descend_until and not handled_stall:
                            wanted_keys.add("CTRL")
                            if fly_action == "normal":
                                fly_action = "altitude_debt_repay"

                        # Feed self-optimizer for automatic bypass learning on hard obstacles.
                        try:
                            self.optimizer.observe(
                                pose=pose,
                                global_wp=self.navigator.index,
                                now=now,
                                fly_action=fly_action if fly_action != "normal" else "",
                                stalled_sec=stalled_sec,
                                escaping=handled_stall,
                            )
                        except Exception:
                            pass

                        # Apply motion safely (strictly zero vertical mouse pitch!).
                        try:
                            self._set_keys(wanted_keys)
                            if yaw_dx:
                                self.backend.move_rel(int(yaw_dx), 0)
                        except Exception as exc:
                            if "焦点" in str(exc) or getattr(self.backend, "focus_lost", False):
                                self._release_all(force_all=True)
                                continue
                            raise

                        if fly_action != last_logged_action:
                            last_logged_action = fly_action
                            self._emit("flight_input", waypoint=self.navigator.index, action=fly_action,
                                       keys=sorted(wanted_keys), seq=frame.seq)

                        if now - self._last_report >= float(self.route_cfg["progress_report_sec"]):
                            self._last_report = now
                            self._emit(
                                "following",
                                round=self.navigator.rounds_completed + 1,
                                waypoint=self.navigator.index,
                                totalWaypoints=len(self.route.waypoints),
                                pose=[round(pose.x, 1), round(pose.y, 1)],
                                heading=round(pose.heading, 1) if pose.heading is not None else None,
                                distance=round(dist_to_node, 1),
                                forward="W" in wanted_keys,
                                mode="fly",
                                segment=seg.index,
                                node=node_idx,
                                totalNodes=len(nodes) - 1,
                                message=f"第 {seg_pos + 1}/{len(ordered)} 段巡航中（节点 {node_idx}/{len(nodes) - 1}）",
                            )
                            if self.bridge is not None:
                                try:
                                    jpeg = self.hub.latest_jpeg(max_long_side=640, quality=60)
                                    if jpeg:
                                        self.bridge.send_pip(jpeg)
                                except Exception:
                                    pass
                        self._save(ctx, "RUNNING")

                    self._release_all()
                    if lap_aborted:
                        break
                    if ticks >= max_ticks and node_idx < len(nodes):
                        result_status = "tick_limit"
                        lap_aborted = True
                        break
                    if node_idx < len(nodes):
                        reached = max(0, node_idx - 1 - skipped_nodes + int(stop_reason == "node_timeout"))
                        can_restart = (getattr(seg, "teleport_id", None) and self.beacon_teleport_handler is not None
                                       and not (seg_pos == 0 and getattr(self.route, "start_choice", None) == "none"))
                        if (not attempt and can_restart and stop_reason != "no_frame"
                                and (stop_reason == "lost_lock" or node_idx < len(nodes) - 1)):
                            retry_obstacle = None if stop_reason == "lost_lock" else first_skipped or node_idx
                            pending.appendleft((seg_pos, 1, retry_obstacle))
                            self._emit("segment_retry", segment=seg.index, round=lap, reason=stop_reason,
                                       node=node_idx, totalNodes=len(nodes)-1,
                                       message=f"第 {lap} 轮第 {seg_pos+1}/{len(ordered)} 段在节点 {node_idx}/{len(nodes)-1} 中断，传回本段起点补跑一次")
                            continue
                        incomplete(seg_pos, stop_reason, reached, len(nodes)-1, skipped_nodes)
                    elif skipped_nodes:
                        incomplete(seg_pos, "skipped_nodes", len(nodes)-1-skipped_nodes, len(nodes)-1, skipped_nodes)
                    else:
                        self._save(ctx, "RUNNING", force=True, extra={"segmentCompleted": seg.index})

                if lap_aborted:
                    break
                self.navigator.rounds_completed += 1
                now = self.clock()
                round_start = float(getattr(ctx, "round_started_at", 0.0) or started)
                round_sec = max(0.0, now - round_start)
                total_sec = max(0.0, now - started)
                round_min = round(round_sec / 60.0, 1)
                total_min = round(total_sec / 60.0, 1)
                ctx.round_started_at = now
                self._commit_optimizations(reload_route=self.navigator.rounds_completed < self._max_rounds)
                missed = [gap["segment"] for gap in lap_gaps]
                self._save(ctx, "ROUND_COMPLETE", force=True,
                           extra={"roundComplete": True, "incompleteSegments": missed,
                                  "roundElapsedSec": round(round_sec, 1), "totalElapsedSec": round(total_sec, 1)})
                summary = ("未完整覆盖第 " + "、".join(map(str, missed)) + " 段") if missed else "本轮执行的各段均已跑完"
                self._emit(
                    "round_complete",
                    round=lap,
                    totalRounds=self._max_rounds,
                    incompleteSegments=missed,
                    roundElapsedSec=round(round_sec, 1),
                    roundElapsedMin=round_min,
                    totalElapsedSec=round(total_sec, 1),
                    totalElapsedMin=total_min,
                    message=f"【第 {lap}/{self._max_rounds} 轮完成】本轮用时 {round_min:.1f} 分钟，累计总用时 {total_min:.1f} 分钟 · {summary}",
                )
        except BaseException as exc:
            exc_to_raise = exc
            result_status = "error"
        finally:
            try:
                self._commit_optimizations(reload_route=False)
            except Exception:
                pass
            self._release_all(force_all=True)
            if result_status == "finished":
                self._save(ctx, "DONE", force=True, extra={"status": result_status, "coverageGaps": coverage_gaps})
            else:
                self._save(ctx, "SUSPENDED_CHECKPOINT", force=True, extra={"status": result_status})
            self._emit(
                result_status,
                rounds=self.navigator.rounds_completed,
                totalRounds=self._max_rounds,
                elapsedSec=round(self.clock() - started, 2),
            )
            self.last_result = TaskResult(
                result_status,
                self.navigator.rounds_completed,
                ticks,
                round(self.clock() - started, 3),
                self.task_id,
                {"routeId": self.route.id, "waypointIndex": self.navigator.index, "engine": "explorer_flight",
                 "coverageGaps": coverage_gaps, "coverageComplete": result_status == "finished" and not coverage_gaps},
            )
        if exc_to_raise is not None:
            raise exc_to_raise
        return self.last_result
