"""Route V2 segment orchestration: modes, altitude anchors and segment completion.

AutoRouteTask stays focused on HFSM wiring by delegating V2-specific behavior here.
Legacy flat routes keep the original simple single-pass behavior.
"""

from __future__ import annotations

import math
from typing import Any

from ..core.flight_control import FlightController
from ..core.scene_verify import build_scene_verifier
from ..core.steering import SteeringController
from .route_context import RouteContext


class RouteV2Support:
    def __init__(self, task: Any):
        self.task = task
        self.flight: FlightController | None = None
        self._flight_plan_key: tuple | None = None
        self._prepare_attempts: dict[tuple, int] = {}
        self._teleported_segments: set[tuple[int, int]] = set()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.task, name)

    def transcript(self) -> list[dict]:
        return self.flight.snapshot() if self.flight is not None else []

    def _ensure_flight(self) -> FlightController | None:
        task = self.task
        if not getattr(task, "control_v2", False):
            return None
        progress = getattr(task.navigator, "progress", None)
        if progress is None:
            return None
        key = (progress.plan.route_id, progress.lap)
        if self.flight is None or self._flight_plan_key != key:
            verifier = getattr(task, "scene_verifier", None)
            if verifier is None:
                verifier = build_scene_verifier(task.nav_cfg)
            self.flight = FlightController(
                progress.plan, backend=task.backend, clock=task.clock, lap=progress.lap,
                config=task.nav_cfg.get("round005", {}),
                scene_verifier=verifier,
                horizontal_release=task._release_motion,
                on_event=lambda ev, fields: task._emit(ev, **fields),
            )
            self._flight_plan_key = key
        return self.flight

    def tick_altitude(self, ctx: RouteContext, frame: Any = None) -> None:
        flight = self._ensure_flight()
        if flight is None:
            return
        progress = getattr(self.task.navigator, "progress", None)
        if progress is None:
            return
        active = getattr(self.task, "hfsm", None) is None or self.task.hfsm.current not in ("paused", "segment_action")
        flight.tick(self.task.clock(), frame, progress, active=active, seq=int(getattr(frame, "seq", 0)) if frame is not None else None)
        for failure in flight.failures():
            if failure.leg == progress.current_leg().index:
                if not getattr(self.task, "control_failure", None):
                    code = "height_unverified" if failure.status == "insufficient_evidence" else "height_action_failed"
                    self.task.control_failure = code
                    task_emit = getattr(self.task, "_emit", None)
                    if callable(task_emit):
                        task_emit("altitude_failed", actionId=failure.action_id, reason=failure.reason,
                                  status=failure.status, evidence=failure.evidence, code=code,
                                  nextStep="已停止推进，未取得可靠高度证据，请提供本地场景图或重新录制路线")

    def pause_altitude(self) -> None:
        if self.flight is not None:
            self.flight.pause("task_paused")

    def cancel_altitude(self, reason: str = "task_stopped") -> None:
        if self.flight is not None:
            self.flight.cancel(reason)

    def current_segment(self, ctx: RouteContext):
        route = self.task.route
        index = min(self.task.navigator.index, len(route.waypoints) - 1)
        return route.segment_for_waypoint(index)

    def current_segment_pos(self, ctx: RouteContext) -> int:
        route = self.task.route
        index = min(self.task.navigator.index, len(route.waypoints) - 1)
        return route.segment_index_for_waypoint(index)

    def _halt_prepare(self, mode: str, failure: str) -> None:
        task = self.task
        try:
            task._release_motion(force_all=True)
        except Exception:
            guard = getattr(getattr(task, "backend", None), "keyguard", None)
            if guard is not None:
                try:
                    guard.release_all()
                except Exception:
                    pass
        try:
            task.control_failure = failure
        except Exception:
            pass

    def prepare(self, ctx: RouteContext) -> bool:
        """Ensure the current segment's mode; a failed switch never marks the segment ready."""
        task = self.task
        if not task.route.is_v2 and getattr(task, "mount_controller", None) is None:
            return True
        segment = self.current_segment(ctx)
        key = (task.navigator.rounds_completed, segment.index)
        if ctx.prepared_segment_key == key:
            return True
        seg_tp = getattr(segment, "teleport_id", None)
        tp_done = getattr(self, "_teleported_segments", set())
        if seg_tp and key not in tp_done:
            # Skip redundant teleport on round 0 segment 0 if start_align already landed at this beacon.
            already_at_start = (
                task.navigator.rounds_completed == 0
                and segment.index == 0
                and getattr(ctx, "teleport_ok", False)
                and getattr(task.route, "start_teleport_id", None) == seg_tp
            )
            if already_at_start:
                tp_done.add(key)
            else:
                tp_handler = getattr(task, "beacon_teleport_handler", None)
                if tp_handler is not None:
                    try:
                        task._release_motion()
                    except Exception:
                        pass
                    task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, stage="start")
                    try:
                        outcome = tp_handler(seg_tp, ctx.pose)
                    except Exception as exc:
                        task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, ok=False, reason=str(exc))
                        self._halt_prepare(segment.mode, "teleport_failed")
                        return False
                    ok = bool(getattr(outcome, "ok", outcome is True))
                    reason = str(getattr(outcome, "reason", "") or "")
                    if reason == "dry_run":
                        ok = True
                    if not ok:
                        task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, ok=False, reason=reason or "teleport_failed")
                        self._halt_prepare(segment.mode, "teleport_failed")
                        return False
                    tp_done.add(key)
                    beacon = getattr(outcome, "beacon", None)
                    if isinstance(beacon, dict) and beacon.get("actualX") is not None and beacon.get("actualY") is not None:
                        from ..core.navigator import Pose
                        ctx.pose = Pose(float(beacon["actualX"]), float(beacon["actualY"]),
                                        getattr(ctx.pose, "heading_deg", 0.0), task.clock(), 1.0)
                    task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, ok=True, stage="done")
        controller = getattr(task, "mount_controller", None)
        if controller is not None:
            round_cfg = task.nav_cfg.get("round005", {}) if isinstance(getattr(task, "nav_cfg", None), dict) else {}
            max_attempts = max(1, int(round_cfg.get("prepare_max_attempts", 2)))
            attempts = int(self._prepare_attempts.get(key, 0)) + 1
            self._prepare_attempts[key] = attempts
            try:
                result = controller.ensure_mode(segment.mode)
            except Exception as exc:
                task._emit("mount_failed", mode=segment.mode, reason=str(exc), segment=segment.index,
                           attempts=attempts, terminal=True)
                self._halt_prepare(segment.mode, "mount_failed")
                return False
            ok = bool(getattr(result, "ok", result is True))
            reason = str(getattr(result, "reason", "") or "")
            state = str(getattr(result, "state", "") or "")
            task._emit("mount_ready", mode=segment.mode, segment=segment.index, ok=ok, reason=reason,
                       mountState=state, attempts=attempts)
            if not ok:
                abort = reason.startswith("emergency") or reason.startswith("interrupted")
                retryable = reason in ("timeout", "deadline", "no_frame", "")
                if abort:
                    task._emit("mount_failed", mode=segment.mode, segment=segment.index, reason=reason,
                               mountState=state, attempts=attempts, terminal=True, recoverable=False)
                    self._halt_prepare(segment.mode, "emergency_stop" if reason.startswith("emergency") else "interrupted")
                    return False
                if retryable and attempts < max_attempts:
                    task._emit("mount_retry", mode=segment.mode, segment=segment.index, reason=reason,
                               mountState=state, attempts=attempts, maxAttempts=max_attempts)
                    try:
                        task._release_motion()
                    except Exception:
                        pass
                    return False
                code = "dismount_not_confirmed" if segment.mode == "walk" else "mount_not_confirmed"
                task._emit("mount_failed", mode=segment.mode, segment=segment.index, reason=reason or "timeout",
                           mountState=state, attempts=attempts, terminal=True, recoverable=retryable)
                self._halt_prepare(segment.mode, code)
                return False
            self._prepare_attempts.pop(key, None)
        ctx.prepared_segment_key = key
        task._emit("segment_ready", segment=segment.index, mode=segment.mode, action=segment.action,
                   round=task.navigator.rounds_completed + 1)
        return True

    def trigger_altitude(self, ctx: RouteContext) -> None:
        task = self.task
        if not task.route.is_v2 or ctx.pose is None:
            return
        if getattr(task, "control_v2", False):
            # Controlled by crossed arc intervals in the pending action barrier; see tick_altitude.
            self._ensure_flight()
            return
        route = task.route
        ordered = route.ordered_segments()
        pos = self.current_segment_pos(ctx)
        segment = ordered[pos]
        if not segment.altitude_events:
            return
        offsets = route.segment_offsets()
        seg_start, seg_end = offsets[pos]
        local_index = max(0, min(task.navigator.index, seg_end) - seg_start)
        radius = float(task.route_cfg.get("altitude_trigger_radius", 70.0))
        mount_cfg = task.nav_cfg.get("mount", {})
        for event_index, event in enumerate(segment.altitude_events):
            key = (task.navigator.rounds_completed, segment.index, event_index)
            if key in ctx.altitude_done:
                continue
            near = math.hypot(ctx.pose.x - event.x, ctx.pose.y - event.y) <= radius
            at_index = event.at_waypoint is not None and local_index >= int(event.at_waypoint)
            if not (near or at_index):
                continue
            ctx.altitude_done.add(key)
            key_name = str(mount_cfg.get("ascend_key", "SPACE")) if event.kind in ("takeoff", "climb") else str(mount_cfg.get("descend_key", "CTRL"))
            default_hold = float(mount_cfg.get("ascend_hold_sec", 0.55)) if event.kind in ("takeoff", "climb") else float(mount_cfg.get("descend_hold_sec", 0.55))
            raw_dur = getattr(event, "duration", None)
            hold = max(0.1, min(8.0, float(raw_dur))) if raw_dur is not None and float(raw_dur) > 0 else default_hold
            self._safe_tap(key_name, hold)
            task._emit("altitude_event", kind=event.kind, x=round(event.x, 1), y=round(event.y, 1),
                       waypoint=event.at_waypoint, segment=segment.index)

    def _safe_tap(self, key: str, hold: float) -> None:
        try:
            self.task.backend.tap_key(key, hold=hold)
        except Exception:
            self.task.backend.keyguard.release_all()

    def reached_segment_end(self, ctx: RouteContext) -> int | None:
        task = self.task
        if not task.route.is_v2 or ctx.pose is None:
            return None
        route = task.route
        ordered = route.ordered_segments()
        pos = self.current_segment_pos(ctx)
        segment = ordered[pos]
        offsets = route.segment_offsets()
        seg_end = offsets[pos][1]
        key = (task.navigator.rounds_completed, segment.index)
        if getattr(task, "control_v2", False) and getattr(task.navigator, "progress", None) is not None:
            progress = task.navigator.progress
            if progress.leg_pos != pos:
                return None
            flight = self._ensure_flight()
            if flight is not None and flight.failures():
                task.control_failure = "height_action_failed"
                return None
            world = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
            stopped = not getattr(task.navigator, "_v2_last_forward", False) or getattr(task.navigator, "_v2_speed", 0.0) <= 0.8
            if not progress.segment_complete(world, tail_tol=float(task.nav_cfg.get("round005", {}).get("segment_tail_tol_world", 1.2)),
                                             cross_tol=float(task.nav_cfg.get("round005", {}).get("segment_cross_tol_world", 1.8)),
                                             stopped=stopped, speed=getattr(task.navigator, "_v2_speed", 0.0), stop_speed=0.8):
                return None
            if key in ctx.completed_action_keys:
                return None
            return pos
        radius = max(float(task.route_cfg.get("segment_arrival_radius", 48.0)), float(task.nav_cfg["follow"]["arrival_radius"]))
        end_wp = route.waypoints[seg_end]
        if math.hypot(ctx.pose.x - end_wp.x, ctx.pose.y - end_wp.y) > radius:
            return None
        task.navigator.index = seg_end
        if key in ctx.completed_action_keys:
            return None  # already handled; index advance/round finish happens in finish_action
        return pos

    def begin_action(self, ctx: RouteContext, seg_pos: int) -> Any:
        task = self.task
        route = task.route
        ordered = route.ordered_segments()
        segment = ordered[seg_pos]
        key = (task.navigator.rounds_completed, segment.index)
        task._release_motion()
        ctx.active_segment_pos = seg_pos
        ctx.pending_segment_action = key
        ctx.completed_action_keys.add(key)
        ctx.action_started_at = task.clock()
        ctx.action_result = ""
        task._emit("segment_action", stage="start", segment=segment.index, mode=segment.mode, action=segment.action,
                   round=task.navigator.rounds_completed + 1)
        status = task._start_segment_action(ctx, segment)
        ctx.action_result = status or ""
        return segment

    def tick_action(self, ctx: RouteContext) -> str | None:
        task = self.task
        if ctx.action_result in ("done", "timeout", "aborted", "failed"):
            result = ctx.action_result
        else:
            result = task._tick_segment_action(ctx) or ""
            ctx.action_result = result
        if result in ("done", "timeout", "aborted", "failed"):
            task._emit("segment_action", stage="finish", segment=ctx.pending_segment_action[1] if ctx.pending_segment_action else ctx.active_segment_pos,
                       result=result, round=task.navigator.rounds_completed + 1)
            return self.finish_action(ctx, result)
        return None

    def finish_action(self, ctx: RouteContext, result: str) -> str | None:
        task = self.task
        route = task.route
        ordered = route.ordered_segments()
        pos = max(0, min(ctx.active_segment_pos, len(ordered) - 1))
        segment = ordered[pos]
        offsets = route.segment_offsets()
        _seg_start, seg_end = offsets[pos]
        ctx.prepared_segment_key = None
        ctx.pending_segment_action = None
        if result == "aborted":
            return None
        if result == "failed":
            # A failed movement-mode/segment action must not advance to the next segment.
            code = "segment_action_failed"
            try:
                task.control_failure = getattr(task, "control_failure", None) or code
                task._release_motion(force_all=True)
            except Exception:
                pass
            try:
                task._emit("segment_action_failed", result=result, segment=segment.index, code=code,
                           nextStep="已松开按键并停止推进，请检查当前分段动作")
            except Exception:
                pass
            return None
        if result == "timeout":
            try:
                task._release_motion(force_all=True)
            except Exception:
                pass
            try:
                task._emit("segment_action_timeout_skip", result=result, segment=segment.index,
                           nextStep="当前点位动作超时，自动跳过并继续下一段")
            except Exception:
                pass
        if getattr(task, "control_v2", False) and getattr(task.navigator, "progress", None) is not None:
            progress = task.navigator.progress
            if seg_end < len(route.waypoints) - 1:
                task.navigator.index = seg_end + 1
                task.navigator.finished = False
                progress.set_global_edge(seg_end + 1)
                progress.pending_event = None
                progress._progress_at = task.clock()
                progress.stalled_sec = 0.0
                if getattr(task.navigator, "steering", None) is not None:
                    task.navigator.steering.reset(keep_gain=True, reason="segment_change")
                if getattr(task.navigator, "heading_estimator", None) is not None:
                    task.navigator.heading_estimator.reset("segment_change")
                self._flight_plan_key = None
                return "follow"
            rounds = task.navigator.rounds_completed + 1
            task.navigator.rounds_completed = rounds
            task.navigator.finished = False
            task._on_round_complete(ctx)
            if rounds >= getattr(task, "_max_rounds", 1):
                ctx.done = True
                task.hfsm.finish(ctx)
                return None
            task.navigator.index = 0
            task.navigator.pid.reset()
            task.navigator.stuck_detector.reset()
            progress.reset_lap(task.clock(), progress.canvas_to_world((ctx.pose.x, ctx.pose.y)) if ctx.pose else None)
            if getattr(task.navigator, "steering", None) is not None:
                task.navigator.steering.reset(keep_gain=True, reason="lap")
            if getattr(task.navigator, "heading_estimator", None) is not None:
                task.navigator.heading_estimator.reset("lap")
            self._flight_plan_key = None
            return "follow"
        if seg_end < len(route.waypoints) - 1:
            task.navigator.index = seg_end + 1
            task.navigator.finished = False
            task.navigator.reset_progress(ctx.pose, task.clock())
            return "follow"
        # Finished the final waypoint of this round.
        rounds = task.navigator.rounds_completed + 1
        task.navigator.rounds_completed = rounds
        task.navigator.finished = False
        task._on_round_complete(ctx)
        if rounds >= getattr(task, "_max_rounds", 1):
            ctx.done = True
            task.hfsm.finish(ctx)
            return None
        task.navigator.index = 0
        task.navigator.pid.reset()
        task.navigator.stuck_detector.reset()
        task.navigator.reset_progress(ctx.pose, task.clock())
        return "follow"

    def action_timeout(self, ctx: RouteContext) -> str:
        task = self.task
        task._release_motion(force_all=True)
        task._emit("recovering", message="分段动作超时，继续下一段", segment=ctx.active_segment_pos)
        result = ctx.action_result or "timeout"
        nxt = self.finish_action(ctx, result)
        return nxt or "locate"
