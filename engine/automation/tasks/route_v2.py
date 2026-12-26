"""Route V2 segment orchestration: modes, altitude anchors and segment completion.

AutoRouteTask stays focused on HFSM wiring by delegating V2-specific behavior here.
Legacy flat routes keep the original simple single-pass behavior.
"""

from __future__ import annotations

import math
import os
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
        self._walk_verified_round: int | None = None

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
            from ..core.view_track import ViewTracker
            self.views = ViewTracker()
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
        rewound = getattr(self.task.navigator, "_last_rewound_actions", None)
        if rewound:
            self.task.navigator._last_rewound_actions = []
            flight.rewind_actions(rewound, reason="route_rollback")
            self.task._emit("route_rollback", rewoundActions=len(rewound), edge=progress.global_edge, s=round(progress.s, 2))
        cmd = ctx.last_cmd
        forward = bool(cmd.forward and not cmd.escape) if cmd is not None else False
        flight.tick(self.task.clock(), frame, progress, active=active, forward=forward, seq=int(getattr(frame, "seq", 0)) if frame is not None else None)
        if frame is not None and hasattr(progress, "metrics") and hasattr(self, "views"):
            eligible = (active and forward and not progress.pending_event and not flight._active
                        and (cmd.extra.get("fly_keys") or []) in ([], ["W"]) and not cmd.yaw_delta
                        and abs(cmd.heading_error_deg or 0) <= 5)
            was_aborted = getattr(self.views, "aborted", False)
            view = self.views.observe(progress, frame, self.task.clock(), eligible)
            if not was_aborted and getattr(self.views, "aborted", False):
                self.task._emit("view_alignment_abort", **getattr(self.views, "last_diag", {}))
            if view:
                self.task._emit("view_alignment", **view)
                if os.getenv("APTOOLS_VIEW_PITCH") == "1":
                    cmd.extra["view_pitch"] = view["pitch"]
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

    def restart_verified(self, ctx: RouteContext) -> bool:
        task = self.task
        nav = task.navigator
        is_shiny_clear = any(s.action in ("scan_and_fight", "scan_only") for s in task.route.segments)
        max_restarts = 3 if is_shiny_clear else 1
        used_restarts = int(getattr(ctx, "verified_restart_count", 0) if ctx.restart_round == nav.rounds_completed else 0)
        if (not ctx.restart_after_landing or not ctx.start_aligned or ctx.pose is None
                or used_restarts >= max_restarts or ctx.expected_anchor is not None
                or any(segment.action not in ("move", "scan_and_fight", "scan_only") for segment in task.route.segments)):
            return False
        ctx.restart_round = nav.rounds_completed
        ctx.verified_restart_count = used_restarts + 1
        ctx.restart_after_landing = False
        self.cancel_altitude("verified_restart")
        self.flight = None
        self._flight_plan_key = None
        self._prepare_attempts.clear()
        self._teleported_segments.clear()
        self._walk_verified_round = None
        completed = nav.rounds_completed
        nav.set_route(task.route)
        nav.rounds_completed = completed
        nav.progress.reset(nav.progress.canvas_to_world((ctx.pose.x, ctx.pose.y)), task.clock(), lap=completed)
        ctx.prepared_segment_key = ctx.pending_segment_action = ctx.last_cmd = None
        ctx.completed_action_keys.clear()
        ctx.altitude_done.clear()
        ctx.active_segment_pos = 0
        task._emit("restart_verified", round=completed + 1, waypoint=0)
        return True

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
        route = task.route
        if not route.is_v2 and getattr(task, "mount_controller", None) is None:
            return True
        if hasattr(route, "ordered_segments"):
            ordered = route.ordered_segments()
            pos = self.current_segment_pos(ctx)
            segment = ordered[pos]
        else:
            segment = self.current_segment(ctx)
            ordered = [segment]
            pos = 0
        key = (task.navigator.rounds_completed, segment.index)
        if ctx.prepared_segment_key == key:
            return True
        seg_tp = getattr(segment, "teleport_id", None)
        tp_done = self._teleported_segments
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
                    # After teleporting to a segment's starting beacon, align progress to seg_start
                    # so a stale mid-segment index never triggers route_too_far.
                    if hasattr(route, "segment_offsets"):
                        offsets = route.segment_offsets()
                        seg_start = offsets[pos][0]
                        task.navigator.index = seg_start
                        progress = getattr(task.navigator, "progress", None)
                        if getattr(task, "control_v2", False) and progress is not None:
                            try:
                                progress.rollback_to(seg_start)
                            except Exception:
                                progress.set_global_edge(seg_start)
                    task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, ok=True, stage="done")
        controller = getattr(task, "mount_controller", None)
        is_pure_walk = segment.mode == "walk" and all(s.mode == "walk" for s in ordered)
        already_walking_lap = (
            is_pure_walk
            and (
                self._walk_verified_round == task.navigator.rounds_completed
                or (
                    ctx.prepared_segment_key is not None
                    and ctx.prepared_segment_key[0] == task.navigator.rounds_completed
                )
            )
        )
        if controller is not None and not already_walking_lap:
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
        if is_pure_walk:
            self._walk_verified_round = task.navigator.rounds_completed
        # Butterfly route segment 11 valley-floor bypass (from OK-AP 0012.jsonl):
        # Melee combat at segment 10 often carries the player down the cliff onto the valley floor.
        # Skip the upper-ledge waypoints (wp 109..111) directly to join_index=3 (wp 112) so the
        # character walks smoothly along the valley ramp instead of stalling against the cliff face.
        if (getattr(route, "id", None) == "xysg_butterfly_shiny" and segment.index == 11 and ctx.pose is not None):
            try:
                import cv2
                import numpy as np
                from ..core.contracts import map_transform
                tf = map_transform("xysg")
                wx, wz = tf.canvas_to_world(ctx.pose.x, ctx.pose.y)
                valley_poly = np.float32([
                    [-641, -68], [-645, -63], [-645, -60], [-647, -56], [-647, -49],
                    [-648, -48], [-648, -29], [-605, -29], [-605, -31], [-608, -34],
                    [-610, -41], [-613, -41], [-614, -40], [-619, -40], [-621, -44],
                    [-621, -53], [-618, -56], [-610, -56], [-609, -57], [-608, -56],
                    [-605, -56], [-605, -68],
                ])
                if cv2.pointPolygonTest(valley_poly, (float(wx), float(wz)), False) >= 0:
                    offsets = route.segment_offsets()
                    seg_start, seg_end = offsets[pos]
                    join_idx = min(seg_end, seg_start + 3)
                    if task.navigator.index < join_idx:
                        task.navigator.index = join_idx
                        progress = getattr(task.navigator, "progress", None)
                        if getattr(task, "control_v2", False) and progress is not None:
                            try:
                                progress.set_global_edge(join_idx)
                                progress.pending_event = None
                            except Exception:
                                pass
                        task._emit("valley_floor_rejoin", segment=segment.index, joinWaypoint=join_idx,
                                   world=[round(wx, 1), round(wz, 1)])
            except Exception:
                pass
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
        if hasattr(route, "ordered_segments"):
            ordered = route.ordered_segments()
            pos = self.current_segment_pos(ctx)
            segment = ordered[pos]
        else:
            segment = self.current_segment(ctx)
            ordered = [segment]
            pos = 0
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

    def rewind_completed_actions(self, ctx: RouteContext, from_pos: int) -> None:
        """Clear completed segment-action keys at/after `from_pos` in the current round.

        Prevents infinite endpoint spinning when an escape teleport rewinds progress
        back to an earlier segment whose action already ran earlier in the same lap.
        """
        route = self.task.route
        if not getattr(route, "is_v2", False):
            return
        ordered = route.ordered_segments() if hasattr(route, "ordered_segments") else list(getattr(route, "segments", ()))
        rounds = int(self.task.navigator.rounds_completed)
        for seg in ordered[max(0, int(from_pos)):]:
            ctx.completed_action_keys.discard((rounds, seg.index))

    def reached_segment_end(self, ctx: RouteContext) -> int | None:
        task = self.task
        if not task.route.is_v2 or ctx.pose is None:
            return None
        route = task.route
        if hasattr(route, "ordered_segments"):
            ordered = route.ordered_segments()
            pos = self.current_segment_pos(ctx)
            segment = ordered[pos]
        else:
            segment = self.current_segment(ctx)
            ordered = [segment]
            pos = 0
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
            round_cfg = task.nav_cfg.get("round005", {})
            tail_tol = float(round_cfg.get("segment_tail_tol_world", 1.2))
            cross_tol = float(round_cfg.get("segment_cross_tol_world", 1.8))
            speed = float(getattr(task.navigator, "_v2_speed", 0.0))
            stopped = not getattr(task.navigator, "_v2_last_forward", False) or speed <= 0.8
            fly_passthrough = (segment.mode == "fly" and segment.action == "move")
            walk_stop_action = (segment.mode == "walk" and segment.action in ("scan_and_fight", "scan_only"))
            if fly_passthrough:
                # Flying mounts cannot brake to 0.8 m/s mid-air and have a ~6-8 m turn radius;
                # requiring a 1.2 m stopped stop causes infinite orbital circling around segment joints.
                tail_tol = max(tail_tol, 7.0)
                cross_tol = max(cross_tol, 10.0)
                stopped = True
            elif walk_stop_action:
                # Walk segments brake inside begin_action() via _release_motion(); requiring speed<=0.8
                # before triggering causes overshooting and WASD oscillation around the spawn point.
                tail_tol = max(tail_tol, 1.8)
                cross_tol = max(cross_tol, 2.2)
                stopped = True
            elif segment.mode == "fly":
                tail_tol = max(tail_tol, 3.5)
                cross_tol = max(cross_tol, 4.5)
            reached = progress.segment_complete(
                world, tail_tol=tail_tol, cross_tol=cross_tol,
                stopped=stopped, speed=speed, stop_speed=0.8,
            )
            if not reached and (fly_passthrough or walk_stop_action):
                # Also accept direct proximity to the segment end waypoint when arriving on the final edge.
                leg = progress.current_leg()
                if leg.points_world:
                    ex, ey = leg.points_world[-1]
                    prox_r = max(tail_tol, 7.0) if fly_passthrough else max(tail_tol, 1.8)
                    edge_floor = max(0, len(leg.points_world) - (3 if fly_passthrough else 2))
                    if math.hypot(world[0] - ex, world[1] - ey) <= prox_r and progress.local_edge >= edge_floor:
                        reached = True
            if not reached:
                return None
            if key in ctx.completed_action_keys:
                if ctx.pending_segment_action is None:
                    # Defense-in-depth: never trap progress spinning at the end of an already-completed segment.
                    ctx.active_segment_pos = pos
                    self.finish_action(ctx, "done")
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
                # Keep this lap’s action acknowledgements across segment boundaries.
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
