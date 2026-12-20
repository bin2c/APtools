"""ROUND-005 control-v2 update body split from Navigator (file-size / thin-adapter rule)."""

from __future__ import annotations

import math
from typing import Any

from .contracts import map_transform
from .navigator import DriveCommand, Pose


def setup_control(self: Any) -> None:
    from .route_plan import from_route as plan_from_route
    from .route_progress import RouteProgress
    from .steering import SteeringController
    from ..perception.heading import HeadingEstimator
    if self.control_v2 and self.route is not None:
        plan = plan_from_route(self.route, source="route")
        cfg = self.round005
        self.progress = RouteProgress(plan, progress_epsilon=float(cfg.get("progress_epsilon", 0.55)),
                                      stall_sec=float(cfg.get("no_progress_sec", 6.0)))
        self.heading_estimator = HeadingEstimator(self.route.region)
        self.steering = SteeringController(cfg.get("steering", {}))
        self._v2_seq = 0
        self._v2_last_frame_seq = None
        self._v2_last_world = None
        self._v2_last_t = None
        self._v2_speed = 0.0
        self._v2_last_forward = False
        self._v2_returning = False


def relocated_control(self: Any, pose: Pose | None) -> None:
    if not (self.control_v2 and self.route is not None):
        return
    if self.heading_estimator is not None:
        self.heading_estimator.reset("relocated")
    if self.steering is not None:
        self.steering.reset(keep_gain=True, reason="relocated")
    self._v2_last_world = None
    self._v2_last_t = None
    self._v2_speed = 0.0
    self._v2_returning = False
    if self.progress is not None and pose is not None:
        world = self.progress.canvas_to_world((pose.x, pose.y))
        found = self.progress.rejoin(world, max_cross=2.5, window_before=3.0, window_after=6.0,
                                     allow_leg_change=True)
        if found is not None:
            self.index = min(len(self.route.waypoints) - 1, self.progress.global_edge + 1)
            self.progress._progress_at = pose.ts or self.clock()
            self.progress.stalled_sec = 0.0


def reset_progress_control(self: Any, ts: float | None) -> None:
    if self.control_v2 and self.progress is not None:
        now = ts if ts is not None else self.clock()
        self.progress.stalled_sec = 0.0
        self.progress._progress_at = now


def update_v2(self: Any, pose: Pose, frame: Any, now: float, *, camera_deg: float | None = None,
              camera_quality: float = 0.0, camera_edges_supported: bool = False) -> DriveCommand:
    assert self.route is not None and self.progress is not None and self.steering is not None
    points = self.route.waypoints
    if self.finished:
        return DriveCommand(False, False, False, 0, self.index, (pose.x, pose.y), 0.0, 0.0,
                            finished=True, round_complete=False)
    world = self.progress.canvas_to_world((pose.x, pose.y))
    dt = 0.0 if self._v2_last_t is None else max(0.0, now - self._v2_last_t)
    if self._v2_last_world is not None and dt > 0.01:
        inst = math.hypot(world[0] - self._v2_last_world[0], world[1] - self._v2_last_world[1]) / dt
        if inst < 60.0:
            self._v2_speed = 0.5 * self._v2_speed + 0.5 * inst
    self._v2_last_world, self._v2_last_t = world, now
    if frame is not None and hasattr(frame, "seq"):
        seq = int(getattr(frame, "seq"))
    else:
        # AutoRouteTask passes the raw shared image ndarray; keep a monotonic observation seq.
        self._v2_seq += 1
        seq = self._v2_seq
    if self._v2_last_frame_seq is not None and seq <= self._v2_last_frame_seq:
        target_world = self.progress.lookahead_world(3.2)
        tx, ty = self.progress.project_to_canvas(target_world)
        return DriveCommand(False, False, False, 0, self.index, (round(tx, 1), round(ty, 1)), 0.0, 0.0,
                            extra={"progress": self.progress.progress.__dict__, "reason": "duplicate_frame"})
    self._v2_last_frame_seq = seq
    active = True
    # While the task is in its follow state it is requesting motion even if steering currently
    # holds W to align; effective progress (not net displacement) still gates the stall timer.
    progress = self.progress.update(world, now, requested_motion=True, active=active, frame_seq=seq)
    self.index = min(len(points) - 1, max(1, self.progress.global_edge + 1))
    # Escape escalation is driven by effective progress minus cross-track, never net displacement.
    if self._escape_anchor is not None and not self.progress.stalled():
        self._escape_level = 0
        self._escape_anchor = None
        self._next_escape_at = float("-inf")
    escape = None
    if self.progress.stalled() and now >= self._next_escape_at and self.progress.pending_event is None:
        self._escape_level = min(int(self.stuck_cfg.get("escape_levels", 3)), self._escape_level + 1)
        self._escape_anchor = world
        if self._escape_level == 1:
            escape = "jump"
            self._next_escape_at = now + float(self.stuck_cfg.get("jump_cooldown_sec", 1.6))
        elif self._escape_level == 2:
            escape = "strafe_left" if self._escape_direction == "left" else "strafe_right"
            self._escape_direction = "right" if self._escape_direction == "left" else "left"
            self._next_escape_at = now + float(self.stuck_cfg.get("strafe_cooldown_sec", 1.8))
        else:
            escape = "teleport"
            self._next_escape_at = now + float(self.stuck_cfg.get("strafe_cooldown_sec", 1.8))
    # Loop routes that are not spatially closed return to the recorded start explicitly.
    if self._v2_returning:
        target_world = self.progress.plan.ordered_legs[0].points_world[0]
        lookahead_s = 3.2
    else:
        mode = self.progress.current_leg().mode
        lookahead_w = max(3.2, min(8.5, self._v2_speed * (1.0 if mode == "fly" else 0.78)))
        if lookahead_w <= 3.21:
            lookahead_w = float(self.follow.get("lookahead_world", 4.2))
        cross_limit = max(4.0, 0.65 * lookahead_w)
        if progress.cross_track > cross_limit:
            # Continuous cross-track correction: shrink the lookahead proportionally instead
            # of a discontinuous 8.5 -> 2.1 switch that made the bearing bang-bang at high delay.
            over = progress.cross_track - cross_limit
            factor = max(0.25, 1.0 - 0.75 * (over / max(1.0, 2.0 * cross_limit)))
            eff_lookahead = lookahead_w * factor
        else:
            eff_lookahead = lookahead_w
        target_world = self.progress.lookahead_world(eff_lookahead)
        lookahead_s = eff_lookahead
    target_canvas = self.progress.project_to_canvas(target_world)
    pose_canvas = self.progress.project_to_canvas(world)
    bearing = math.degrees(math.atan2(target_canvas[1] - pose_canvas[1], target_canvas[0] - pose_canvas[0])) % 360.0
    pose_quality = float(getattr(pose, "quality", 1.0) or 0.0)
    heading = self.heading_estimator.update(
        seq, now, body_deg=pose.heading, camera_deg=camera_deg, camera_quality=camera_quality,
        camera_edges_supported=camera_edges_supported, point_world=world, pose_quality=pose_quality,
    ) if self.heading_estimator else None
    heading_deg = heading.heading_deg if heading is not None else pose.heading
    mode = self.progress.current_leg().mode
    pending = progress.pending_event
    wanted_forward = pending is None or any(
        action.action_id == pending and action.mode == "move"
        for action in self.progress.actions_by_leg[self.progress.leg_pos]
    )
    decision = self.steering.decide(seq=seq, target_deg=bearing, heading_deg=heading_deg, now=now, mode=mode,
                                    moving=self._v2_speed > 0.5, wanted_forward=wanted_forward,
                                    speed=self._v2_speed, pose_quality=pose_quality,
                                    source=heading.source if heading else "fixed_pose")
    # End/segment completion requires tail progress, cross-track, action barriers and stop evidence.
    arrival_world = float(self.follow.get("arrival_radius_world", 3.5))
    tail_tol = float(self.follow.get("arrival_tail_tol_world", 1.2))
    complete = False if self.route.is_v2 else self.progress.segment_complete(
        world, tail_tol=max(arrival_world, tail_tol), cross_tol=max(1.5, arrival_world * 0.6),
        stopped=(not self._v2_last_forward or self._v2_speed <= 0.8), speed=self._v2_speed, stop_speed=0.8,
    )
    round_complete = False
    if complete:
        round_complete = True
        self.rounds_completed += 1
        if self.route.loop:
            start_world = self.route.segments[0].waypoints[0]
            tf = map_transform(self.route.region)
            start_pt = tf.canvas_to_world(start_world.x, start_world.y)
            if math.hypot(world[0] - start_pt[0], world[1] - start_pt[1]) <= arrival_world:
                self.progress.reset_lap(now, world)
                self._v2_returning = False
            else:
                self._v2_returning = True
            self.index = 0
            self.steering.reset(keep_gain=True, reason="lap")
            if self.heading_estimator is not None:
                self.heading_estimator.reset("lap")
            self._v2_last_world, self._v2_last_t = world, now
            self._v2_speed = 0.0
            self._v2_last_forward = False
            return DriveCommand(False, False, False, 0, self.index, tuple(target_canvas), 0.0, 0.0,
                                round_complete=True, extra={"progress": progress.__dict__})
        self.finished = True
        self._v2_last_forward = False
        return DriveCommand(False, False, False, 0, self.index, (round(target_canvas[0], 1), round(target_canvas[1], 1)),
                            decision.error_deg or 0.0, 0.0, round_complete=True, finished=True, arrived=True,
                            extra={"rounds_completed": self.rounds_completed, "progress": progress.__dict__,
                                   "heading": heading.__dict__ if heading else None})
    if self._v2_returning and math.hypot(world[0] - self.progress.plan.ordered_legs[0].points_world[0][0],
                                         world[1] - self.progress.plan.ordered_legs[0].points_world[0][1]) <= arrival_world:
        self._v2_returning = False
        self.progress.reset_lap(now, world)
    forward = bool(decision.forward and escape is None)
    yaw = 0 if escape is not None else decision.dx
    back = bool(decision.brake and escape is None)
    sprint = bool(forward and not decision.probe and abs(decision.error_deg or 0.0) <= float(self.follow.get("slow_angle_deg", 45.0)))
    self._v2_last_forward = forward
    self._last_stamp = now
    extra = {"progress": progress.__dict__, "cross_track": progress.cross_track,
             "effective_s": progress.best_effective_s, "stalled_sec": progress.stalled_sec,
             "pending_event": progress.pending_event, "lookahead": round(lookahead_s, 2),
             "speed": round(self._v2_speed, 2), "steering": decision.__dict__,
             "heading": heading.__dict__ if heading else None, "mode": mode}
    return DriveCommand(
        forward=forward, back=back, sprint=sprint and forward, yaw_delta=int(yaw),
        target_index=self.index, lookahead=(round(target_canvas[0], 1), round(target_canvas[1], 1)),
        heading_error_deg=round(decision.error_deg or 0.0, 2), distance_to_target=round(progress.cross_track, 2),
        stuck=self.progress.stalled(), escape=escape, escape_level=self._escape_level,
        round_complete=round_complete, extra=extra,
    )
