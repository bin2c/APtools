"""ROUND-005 control-v2 update body split from Navigator (file-size / thin-adapter rule)."""

from __future__ import annotations

import math
from typing import Any

from .contracts import map_transform, wrap_deg
from .flight_safety import filter_flight_camera, upcoming_curve_deg
from .navigator import DriveCommand, Pose
from .route_policy import is_chest_route, is_egg_route, is_goal_node_leg

_FLY_STRAFE_DIRS = (("W",), ("W", "D"), ("D",), ("S", "D"), ("S",), ("S", "A"), ("A",), ("W", "A"))


def _is_goal_node_mode(self: Any) -> bool:
    """Use direct target-node navigation on walk/mount legs of any shiny route so combat
    displacement never forces backtracking to stale footprints or teleporting to start."""
    route = getattr(self, "route", None)
    progress = getattr(self, "progress", None)
    if route is None or progress is None or not hasattr(progress, "update_goal_node"):
        return False
    leg = progress.current_leg()
    return is_goal_node_leg(route, getattr(leg, "mode", ""), pending_event=progress.pending_event)


def setup_control(self: Any) -> None:
    from .rollback import RouteRollbackController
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
        self.rollback = RouteRollbackController()
        self._last_rewound_actions: list[str] = []
        self._unplanned_climb_sec = 0.0
        self._v2_seq = 0
        self._v2_last_frame_seq = None
        self._v2_last_world = None
        self._v2_last_t = None
        self._v2_speed = 0.0
        self._v2_last_forward = False
        self._v2_returning = False
        self._fly_tried_clearance = False
        self._fly_clearance_until = 0.0
        self._fly_backoff_edge = None
        self._fly_backoff_until = 0.0
        self._fly_strafe_edge = None
        self._fly_strafe_camera = None
        self._camera_suppress_until = float("-inf")
        self._escape_goal_node: tuple[int, int] | None = None
        self._escape_goal_dist: float | None = None
        self._fly_escape_tries: int = 0
        self._last_fly_cross_track: float | None = None
        self._approach_best_ct: float | None = None
        self._approach_best_leg: int | None = None


def relocated_control(self: Any, pose: Pose | None) -> None:
    if not (self.control_v2 and self.route is not None):
        return
    if self.heading_estimator is not None:
        self.heading_estimator.reset("relocated")
    if self.steering is not None:
        self.steering.reset(keep_gain=True, reason="relocated")
    if getattr(self, "rollback", None) is not None:
        self.rollback.reset(keep_history=False)
    self._unplanned_climb_sec = 0.0
    self._v2_last_world = None
    self._v2_last_t = None
    self._v2_speed = 0.0
    self._v2_returning = False
    self._fly_tried_clearance = False
    self._fly_clearance_until = 0.0
    self._fly_backoff_edge = None
    self._fly_backoff_until = 0.0
    self._fly_strafe_edge = None
    self._fly_strafe_camera = None
    self._camera_suppress_until = float("-inf")
    self._approach_best_ct = None
    self._approach_best_leg = None
    if self.progress is not None and pose is not None:
        world = self.progress.canvas_to_world((pose.x, pose.y))
        now = pose.ts or self.clock()
        found = self.progress.rejoin(world, max_cross=2.5, window_before=3.0, window_after=6.0,
                                     allow_leg_change=True)
        if found is not None:
            self.index = min(len(self.route.waypoints) - 1, self.progress.global_edge + 1)
            self.progress._progress_at = now
            self.progress.stalled_sec = 0.0
        else:
            # Backward-only unambiguous rejoin after beacon teleport so progress.s
            # never stays stranded far ahead of the teleported player.
            rewound_hit = self.progress.rejoin_after_teleport(world, max_cross=4.5, now=now)
            if rewound_hit is not None:
                _lp, _edge, rewound_ids = rewound_hit
                self.index = min(len(self.route.waypoints) - 1, self.progress.global_edge + 1)
                self._last_rewound_actions = list(rewound_ids)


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
    goal_mode = _is_goal_node_mode(self)
    # While the task is in its follow state it is requesting motion even if steering currently
    # holds W to align; effective progress (not net displacement) still gates the stall timer.
    if goal_mode:
        progress = self.progress.update_goal_node(world, now, requested_motion=True, active=active, frame_seq=seq)
        leg = self.progress.current_leg()
        self.index = min(len(points) - 1, leg.start_waypoint_index + self.progress.goal_node_index)
        cur_goal_key = (self.progress.leg_pos, self.progress.goal_node_index)
        made_escape_progress = (
            self._escape_anchor is not None and (
                getattr(self, "_escape_goal_node", None) != cur_goal_key
                or (
                    getattr(self, "_escape_goal_dist", None) is not None
                    and progress.cross_track <= float(self._escape_goal_dist) - 2.0
                )
            )
        )
    else:
        progress = self.progress.update(world, now, requested_motion=True, active=active, frame_seq=seq)
        self.index = min(len(points) - 1, max(1, self.progress.global_edge + 1))
        made_escape_progress = (
            self._escape_anchor is not None
            and progress.best_effective_s >= self._escape_effective_s + 2.0
        )
    cur_leg = self.progress.current_leg()
    cur_mode = getattr(cur_leg, "mode", "walk")
    cur_seg_idx = int(getattr(cur_leg, "index", 0))
    cur_goal_key = (self.progress.leg_pos, self.progress.goal_node_index) if goal_mode else None
    cur_goal_dist = float(progress.cross_track) if goal_mode else None
    escape_mem = getattr(self, "escape_memory", None)
    if escape_mem is not None:
        try:
            escape_mem.observe_progress(
                route_id=str(getattr(self.route, "id", "") or ""),
                region=str(getattr(self.route, "region", "") or ""),
                segment_index=cur_seg_idx,
                waypoint_index=int(self.index),
                mode=cur_mode,
                world=world,
                now=now,
                stalled_sec=float(progress.stalled_sec),
                goal_key=cur_goal_key,
                goal_dist=cur_goal_dist,
                effective_s=float(progress.best_effective_s),
                round_idx=int(getattr(self, "rounds_completed", 0)),
            )
        except Exception:
            pass
    # Escape escalation is driven by real forward progress, never net displacement.
    # An escape resets the stall clock, not the evidence of previous attempts.
    if made_escape_progress:
        self._escape_level = 0
        self._escape_anchor = None
        self._escape_goal_node = None
        self._escape_goal_dist = None
        self._fly_escape_tries = 0
        self._next_escape_at = float("-inf")
    escape = None
    escape_hint = None
    effective_stall_sec = float(self.progress.stall_sec)
    if escape_mem is not None:
        try:
            escape_hint = escape_mem.query_hint(
                route_id=str(getattr(self.route, "id", "") or ""),
                region=str(getattr(self.route, "region", "") or ""),
                segment_index=cur_seg_idx,
                waypoint_index=int(self.index),
                mode=cur_mode,
                world=world,
                base_stall_sec=float(self.progress.stall_sec),
                is_shiny_walk=goal_mode,
                escape_level=int(self._escape_level),
            )
            effective_stall_sec = float(escape_hint.stall_sec)
        except Exception:
            escape_hint = None
            effective_stall_sec = float(self.progress.stall_sec)
    # Active corridor-closing progress (e.g., walking/flying from a start teleport beacon
    # 50m away toward segment 0's first waypoint, or flying back onto the corridor):
    # while cross_track is genuinely shrinking with real speed, do not trip false stalls!
    cur_ct = float(progress.cross_track)
    if cur_ct <= 3.0 or getattr(self, "_approach_best_leg", None) != self.progress.leg_pos:
        self._approach_best_ct = cur_ct if cur_ct > 3.0 else None
        self._approach_best_leg = self.progress.leg_pos
    elif self._v2_speed >= 1.2:
        best_ct = getattr(self, "_approach_best_ct", None)
        if best_ct is None or cur_ct <= float(best_ct) - 0.8:
            self._approach_best_ct = cur_ct
            self.progress._progress_at = now
            self.progress.stalled_sec = 0.0
    # On flying legs, if the mount is actively flying (>= 2.2 m/s) and closing distance back
    # onto the route corridor after a backoff_climb_turn, do NOT treat it as stalled/teleport!
    prev_fly_ct = getattr(self, "_last_fly_cross_track", None)
    fly_recovering_corridor = (
        cur_mode == "fly"
        and self._v2_speed >= 2.2
        and prev_fly_ct is not None
        and cur_ct < float(prev_fly_ct) - 0.15
    )
    self._last_fly_cross_track = cur_ct if cur_mode == "fly" else None
    if fly_recovering_corridor and self.progress.stalled_sec < max(effective_stall_sec, 10.0):
        stalled_now = False
    else:
        stalled_now = (
            float(self.progress.stalled_sec) >= effective_stall_sec
            if escape_mem is not None
            else self.progress.stalled()
        )
    if stalled_now and now >= self._next_escape_at and self.progress.pending_event is None:
        pref_action = (
            escape_hint.preferred_action
            if (escape_hint is not None and escape_mem is not None and escape_mem.active_episode is None and self._escape_level == 0)
            else None
        )
        pref_side = escape_hint.preferred_side if (escape_hint is not None and pref_action) else None
        if escape_mem is not None:
            try:
                escape_mem.begin_episode(
                    route_id=str(getattr(self.route, "id", "") or ""),
                    region=str(getattr(self.route, "region", "") or ""),
                    segment_index=cur_seg_idx,
                    waypoint_index=int(self.index),
                    mode=cur_mode,
                    world=world,
                    now=now,
                    waited_sec=float(self.progress.stalled_sec),
                    threshold_used=effective_stall_sec,
                    base_stall_sec=float(self.progress.stall_sec),
                    is_shiny_walk=goal_mode,
                    goal_key=cur_goal_key,
                    goal_dist=cur_goal_dist,
                    effective_s=float(progress.best_effective_s),
                    matched_spot_id=escape_hint.spot_id if escape_hint is not None else None,
                    preferred_tried=pref_action,
                )
            except Exception:
                pass
        self._escape_anchor = world
        self._escape_effective_s = progress.best_effective_s
        if goal_mode:
            self._escape_goal_node = cur_goal_key
            self._escape_goal_dist = cur_goal_dist
        if pref_action == "walk_spiral_climb" and goal_mode:
            self._escape_level = 1
            escape = "walk_spiral_climb"
            self._next_escape_at = now + float(self.stuck_cfg.get("strafe_cooldown_sec", 1.8))
        elif pref_action == "backoff_detour" and goal_mode:
            self._escape_level = 2
            escape = "strafe_left" if str(pref_side or "").upper() == "A" else "strafe_right"
            self._escape_direction = "right" if escape == "strafe_left" else "left"
            self._next_escape_at = now + float(self.stuck_cfg.get("strafe_cooldown_sec", 1.8))
        elif pref_action in ("backoff_climb_turn", "strafe") and not goal_mode:
            self._escape_level = 2
            escape = "strafe_left" if str(pref_side or "").upper() == "A" else "strafe_right"
            self._escape_direction = "right" if escape == "strafe_left" else "left"
            self._next_escape_at = now + float(self.stuck_cfg.get("strafe_cooldown_sec", 1.8))
        else:
            if cur_mode == "fly" and int(getattr(self, "_fly_escape_tries", 0)) < 2:
                # Give flying segments TWO opposite-side backoff+climb+turn escapes before
                # ever escalating to teleport (previously jump->level 2 gave only 1 try!).
                self._fly_escape_tries = int(getattr(self, "_fly_escape_tries", 0)) + 1
                self._escape_level = 2
                escape = "strafe_left" if self._escape_direction == "left" else "strafe_right"
                self._escape_direction = "right" if self._escape_direction == "left" else "left"
                self._next_escape_at = now + float(self.stuck_cfg.get("strafe_cooldown_sec", 1.8))
            else:
                self._escape_level = min(int(self.stuck_cfg.get("escape_levels", 3)), self._escape_level + 1)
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
    elif goal_mode:
        target_world = self.progress.current_goal_world()
        lookahead_s = math.hypot(target_world[0] - world[0], target_world[1] - world[1])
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
    mode = self.progress.current_leg().mode
    prev_course = getattr(self.heading_estimator, "_course", None) if self.heading_estimator else None
    eff_cam_deg, eff_cam_q, eff_cam_edges = filter_flight_camera(
        now=now,
        suppress_until=getattr(self, "_camera_suppress_until", float("-inf")),
        camera_deg=camera_deg,
        camera_quality=camera_quality,
        camera_edges=camera_edges_supported,
        body_deg=pose.heading,
        course_deg=prev_course,
        speed=self._v2_speed,
        mode=mode,
    )
    heading = self.heading_estimator.update(
        seq, now, body_deg=pose.heading, camera_deg=eff_cam_deg, camera_quality=eff_cam_q,
        camera_edges_supported=eff_cam_edges, point_world=world, pose_quality=pose_quality,
    ) if self.heading_estimator else None
    heading_deg = heading.heading_deg if heading is not None else pose.heading
    pending = progress.pending_event
    wanted_forward = pending is None or any(
        action.action_id == pending and action.mode == "move"
        for action in self.progress.actions_by_leg[self.progress.leg_pos]
    )
    decision = self.steering.decide(seq=seq, target_deg=bearing, heading_deg=heading_deg, now=now, mode=mode,
                                    moving=self._v2_speed > 0.5, wanted_forward=wanted_forward,
                                    speed=self._v2_speed, pose_quality=pose_quality,
                                    source=heading.source if heading else "fixed_pose")
    if decision.reason == "steering_calibration_failed":
        # Never freeze indefinitely with yaw=0, forward=False (whether on foot or when bright
        # minimap terrain freezes detect_camera_fan on a false angle). Suppress camera fan if
        # minimap arrow is available, reset and probe motion.
        if heading is not None and heading.source == "camera" and pose.heading is not None:
            self._camera_suppress_until = now + 4.5
            heading_deg = pose.heading
            fallback_source = "body_stationary"
        else:
            fallback_source = heading.source if heading else "fixed_pose"
        self.steering.reset(keep_gain=False, reason="v2_recalibrate")
        self.heading_estimator.reset("v2_recalibrate")
        decision = self.steering.decide(seq=seq, target_deg=bearing, heading_deg=heading_deg, now=now, mode=mode,
                                        moving=self._v2_speed > 0.5, wanted_forward=wanted_forward,
                                        speed=self._v2_speed, pose_quality=pose_quality,
                                        source=fallback_source)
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
    if mode == "fly" and escape == "jump":
        # Avoid stacking a second blind ascent after the short clearance pulse.
        escape = "strafe_left" if self._escape_direction == "left" else "strafe_right"
        self._escape_direction = "right" if self._escape_direction == "left" else "left"
        self._escape_level = 2
    forward = bool(decision.forward and escape is None)
    yaw = 0 if escape is not None else decision.dx
    back = bool(decision.brake and escape is None)
    # Chest & egg collection routes forbid sprinting so characters never overshoot targets.
    from .route_policy import is_chest_route, is_egg_route
    collect_no_sprint = is_chest_route(getattr(self, "route", None)) or is_egg_route(getattr(self, "route", None))
    sprint = bool(
        not collect_no_sprint
        and forward
        and not decision.probe
        and abs(decision.error_deg or 0.0) <= float(self.follow.get("slow_angle_deg", 45.0))
    )
    near_climb = False
    near_descend = False
    if mode == "fly":
        leg = self.progress.current_leg()
        leg_s = float(progress.s - self.progress._global_start())
        for act in getattr(leg, "actions", ()) or ():
            akind = getattr(act, "kind", "")
            a_start = float(getattr(act, "arc_s", 0.0))
            if akind == "climb":
                end_idx = min(len(leg.points_world) - 1, max(int(getattr(act, "sample_end", 0)), int(getattr(act, "sample_start", 0)) + 1) - leg.start_waypoint_index)
                a_end = float(self.progress._metrics().cumulative[max(0, end_idx)]) if end_idx >= 0 else a_start
                if a_start - 10.0 <= leg_s <= max(a_start + 8.0, a_end + 4.0):
                    near_climb = True
            elif akind == "descend":
                if a_start - 4.0 <= leg_s <= a_start + 15.0:
                    near_descend = True
    if mode == "fly" and sprint:
        # Never sprint on sharp curves, spiral climbs, near climb events, off-track, or right after unsticking.
        if (near_climb
                or abs(decision.error_deg or 0.0) > 18.0
                or progress.cross_track > 2.5
                or progress.stalled_sec > 0.3
                or pending is not None
                or now < getattr(self, "_no_sprint_until", 0.0)):
            sprint = False
        else:
            # Disable sprint when upcoming ~15m curves >= 35 deg (spiral / hairpin turn).
            metrics = self.progress._metrics()
            pts = leg.points_world
            idx0 = max(0, min(self.progress.local_edge, len(pts) - 2))
            prev_ang: float | None = None
            turn_sum = 0.0
            for k in range(idx0, len(pts) - 1):
                if metrics.cumulative[k] - leg_s > 15.0:
                    break
                dx = pts[k + 1][0] - pts[k][0]
                dy = pts[k + 1][1] - pts[k][1]
                if math.hypot(dx, dy) < 0.25:
                    continue
                ang = math.degrees(math.atan2(dy, dx))
                if prev_ang is not None:
                    turn_sum += abs((ang - prev_ang + 180.0) % 360.0 - 180.0)
                    if turn_sum >= 35.0:
                        sprint = False
                        break
                prev_ang = ang
    fly_keys: list[str] = []
    fly_action: str | None = None
    # Walking principle: on foot, movement is camera-relative 8-direction WASD.
    # Never deadlock standing still waiting for the body arrow to rotate from mouse input alone!
    if mode == "walk" and escape is None and wanted_forward and not forward:
        if camera_deg is not None and camera_quality >= 0.25:
            _WALK_DIRS = (("W",), ("W", "D"), ("D",), ("S", "D"), ("S",), ("S", "A"), ("A",), ("W", "A"))
            rel = (bearing - float(camera_deg) + 180.0) % 360.0 - 180.0
            sector = int(round(rel / 45.0)) % 8
            fly_keys = list(_WALK_DIRS[sector])
            fly_action = "walk_wasd_translate"
            forward = "W" in fly_keys
            sprint = False
        elif self._v2_speed <= 0.5 and (camera_deg is None or camera_quality < 0.25 or yaw == 0):
            # Without a live camera fan (or when steering produced yaw=0), pressing W briefly
            # turns the character body toward the camera and generates a real movement course.
            forward = True
            sprint = False
            fly_action = "walk_motion_probe"
    _rt = getattr(self, "route", None)
    is_egg_fly = mode == "fly" and (is_egg_route(_rt) or is_chest_route(_rt))
    rollback = None if is_egg_fly else getattr(self, "rollback", None)
    if rollback is not None and escape is None:
        rollback.record(
            world, s=progress.s, leg_pos=self.progress.leg_pos, local_edge=self.progress.local_edge,
            cross_track=progress.cross_track, speed=self._v2_speed, stalled_sec=progress.stalled_sec,
            now=now, pending_event=pending,
        )
    if mode == "fly" and escape is None and pending is None:
        # 0) Active closed-loop breadcrumb rollback takes priority over blind climb/strafe.
        if rollback is not None and rollback.active:
            rb = rollback.tick(
                world,
                bearing_fn=lambda a, b: self.progress.tf.bearing_deg(a, b),
                heading_deg=heading_deg, camera_deg=camera_deg, camera_quality=camera_quality, now=now,
            )
            if rb.status == "retracing" and rb.keys:
                fly_keys = list(rb.keys)
                fly_action = "rollback_retrace"
                yaw = 0
                forward = "W" in fly_keys
                back = "S" in fly_keys
                sprint = False
            elif rb.status == "arrived" and rb.target is not None:
                rewound = self.progress.rollback_to(
                    rb.target.leg_pos, rb.target.local_edge, rb.target.s, world, now=now
                )
                self._last_rewound_actions = list(rewound)
                self.index = min(len(points) - 1, max(1, self.progress.global_edge + 1))
                self._fly_tried_clearance = False
                self._fly_clearance_until = 0.0
                fly_action = "rollback_arrived"
            else:
                fly_action = "rollback_aborted"
        # Loss of along-track progress during a sharp turn is not evidence of a wall,
        # but stalling against a cliff/tree often occurs 3-10m off centerline.
        aligned = (forward and decision.error_deg is not None and abs(decision.error_deg) <= 30.0
                   and progress.cross_track <= 12.0 and self._v2_speed < 1.8
                   and getattr(self, "_fly_strafe_edge", None) is None)
        # 3-phase flight unstick helper:
        #   Phase 1: Back off straight (S) to clear overhanging branches / cliff collision
        #   Phase 2: Hold SPACE solidly (1.20–1.40s) for real vertical clearance
        #   Phase 3: Spiral turn out (A/D + SPACE + continuous yaw) to bypass obstacle
        def _run_unstick_phase(t_now: float) -> tuple[list[str], str, int, bool, bool]:
            side = getattr(self, "_fly_spiral_side", "A")
            t_back = float(getattr(self, "_fly_unstick_back_until", 0.0))
            t_climb = float(getattr(self, "_fly_unstick_climb_until", 0.0))
            turn_yaw = int(getattr(self, "_fly_unstick_yaw", 28))
            turn_action = str(getattr(self, "_fly_unstick_turn_action", "spiral_unstick"))
            if t_now < t_back:
                return ["S"], "unstick_backoff", 0, False, True
            if t_now < t_climb:
                return ["SPACE"], "unstick_climb", 0, False, False
            return [side, "SPACE"], turn_action, (-turn_yaw if side == "A" else turn_yaw), False, False

        # Use the same two attempts as the explicit escape state, never during recorded lifts.
        site = (self.rounds_completed, self.index)
        if getattr(self, "_side_probe_site", None) != site:
            self._side_probe_site, self._side_probe_count = site, 0
            self._probe_until = 0.
        if (not fly_keys and aligned and progress.stalled_sec > 1.2
                and self._side_probe_count < 2 and now >= getattr(self, "_probe_until", 0.)
                and not getattr(self, "_fly_tried_clearance", False)):
            self._probe_key = ("A", "D")[self._side_probe_count]
            self._probe_until = now + (.22, .39)[self._side_probe_count]
            self._side_probe_count += 1
            self.progress._progress_at = self._probe_until
            self.progress.stalled_sec = 0.
        if not fly_keys and now < getattr(self, "_probe_until", 0.):
            fly_keys, fly_action = [self._probe_key], "probe_left" if self._probe_key == "A" else "probe_right"
            yaw, forward, back, sprint, escape = 0, False, False, False, None
        elif not fly_keys and getattr(self, "_fly_backoff_edge", None) == self.progress.global_edge and now < getattr(self, "_fly_backoff_until", 0.0):
            fly_keys, fly_action, yaw, forward, back = _run_unstick_phase(now)
            sprint = False
            self._no_sprint_until = max(getattr(self, "_no_sprint_until", 0.0), now + 2.0)
        elif not fly_keys:
            if progress.stalled_sec < 0.55:
                self._fly_tried_clearance = False
                self._fly_clearance_until = 0.0
            elif (aligned and progress.stalled_sec > 1.2 and not getattr(self, "_fly_tried_clearance", False)):
                # Keep the current destination. Try spiral clearance before retracing.
                started_rb = False
                can_climb = (now >= getattr(self, "_next_clearance_at", float("-inf"))
                             and getattr(self, "_unplanned_climb_sec", 0.0) + 1.20 <= 4.20 + 1e-6)
                if not can_climb and rollback is not None and rollback.can_start(leg_pos=self.progress.leg_pos, local_edge=self.progress.local_edge, now=now):
                    rb0 = rollback.begin(
                        world, leg_pos=self.progress.leg_pos, local_edge=self.progress.local_edge,
                        current_s=progress.s, camera_deg=camera_deg if (camera_deg is not None and camera_quality >= 0.25) else heading_deg,
                        now=now,
                    )
                    if rb0.active:
                        rb1 = rollback.tick(
                            world,
                            bearing_fn=lambda a, b: self.progress.tf.bearing_deg(a, b),
                            heading_deg=heading_deg, camera_deg=camera_deg, camera_quality=camera_quality, now=now,
                        )
                        if rb1.status == "retracing" and rb1.keys:
                            fly_keys = list(rb1.keys)
                            fly_action = "rollback_retrace"
                            yaw = 0
                            forward = "W" in fly_keys
                            back = "S" in fly_keys
                            sprint = False
                            started_rb = True
                if (not started_rb and now >= getattr(self, "_next_clearance_at", float("-inf"))
                        and getattr(self, "_unplanned_climb_sec", 0.0) + 1.20 <= 4.20 + 1e-6):
                    self._fly_tried_clearance = True
                    if is_egg_fly:
                        # Trusty spiral climb on egg routes: brief 0.18s pull-off then immediate
                        # spiral ascent (A/D + SPACE + yaw) without flying 19m backwards!
                        self._fly_unstick_back_until = now + 0.18
                        self._fly_unstick_climb_until = now + 0.38
                        self._fly_clearance_until = now + 1.85
                        self._fly_unstick_yaw = 30
                        self._fly_unstick_turn_action = "spiral_unstick"
                        self._no_sprint_until = now + 2.5
                        self._next_clearance_at = now + 6.0
                        self._unplanned_climb_sec = getattr(self, "_unplanned_climb_sec", 0.0) + 1.20
                    else:
                        # Stage 1: S (0.50s) -> Stage 2: SPACE (1.20s) -> Stage 3: A/D+SPACE+yaw (0.75s)
                        self._fly_unstick_back_until = now + 0.50
                        self._fly_unstick_climb_until = now + 1.70
                        self._fly_clearance_until = now + 2.45
                        self._fly_unstick_yaw = 28
                        self._fly_unstick_turn_action = "spiral_unstick"
                        self._no_sprint_until = now + 3.5
                        self._next_clearance_at = now + 8.0
                        self._unplanned_climb_sec = getattr(self, "_unplanned_climb_sec", 0.0) + 1.20
                        self._altitude_debt_sec = getattr(self, "_altitude_debt_sec", 0.0) + 1.40
            elif (aligned and progress.stalled_sec > 3.5 and getattr(self, "_fly_tried_clearance", False)
                  and getattr(self, "_fly_backoff_edge", None) != self.progress.global_edge):
                self._fly_backoff_edge = self.progress.global_edge
                if is_egg_fly:
                    # Opposite-side higher spiral climb without long backward drift
                    self._fly_spiral_side = "D" if getattr(self, "_fly_spiral_side", "A") == "A" else "A"
                    self._fly_unstick_back_until = now + 0.22
                    self._fly_unstick_climb_until = now + 0.52
                    self._fly_backoff_until = now + 2.25
                    self._fly_unstick_yaw = 34
                    self._fly_unstick_turn_action = "spiral_backoff"
                    self._no_sprint_until = now + 3.0
                else:
                    # Deeper 3-stage escape: S (0.65s) -> SPACE (1.40s) -> A/D+SPACE+yaw (0.90s)
                    self._fly_unstick_back_until = now + 0.65
                    self._fly_unstick_climb_until = now + 2.05
                    self._fly_backoff_until = now + 2.95
                    self._fly_unstick_yaw = 32
                    self._fly_unstick_turn_action = "spiral_backoff"
                    self._no_sprint_until = now + 4.0
                    self._altitude_debt_sec = getattr(self, "_altitude_debt_sec", 0.0) + 1.65
                self.progress._progress_at = now
                self.progress.stalled_sec = 0.0
                fly_keys, fly_action, yaw, forward, back = _run_unstick_phase(now)
                sprint = False
            if not fly_keys and now < getattr(self, "_fly_clearance_until", 0.0):
                fly_keys, fly_action, yaw, forward, back = _run_unstick_phase(now)
                sprint = False
                self._no_sprint_until = max(getattr(self, "_no_sprint_until", 0.0), now + 2.0)
            elif getattr(self, "_fly_clearance_until", 0.0) > 0.0 and now >= getattr(self, "_fly_clearance_until", 0.0):
                self._fly_clearance_until = 0.0
                self._fly_spiral_side = "D" if getattr(self, "_fly_spiral_side", "A") == "A" else "A"
            # 2) Camera-locked WASD strafe when flying overshoots a sharp bend
            #    (turning a moving flying mount through 180 deg traces a circle).
            #    Disabled on egg routes where simplified flight segments turn smoothly forward
            #    without backward `S` ping-pong flinging.
            if not fly_keys and not is_egg_fly and heading_deg is not None:
                ang_err = abs(wrap_deg(bearing - heading_deg))
                strafe_edge = getattr(self, "_fly_strafe_edge", None)
                if strafe_edge is not None:
                    diverging = progress.cross_track > self._strafe_best + 1.5
                    self._strafe_best = min(self._strafe_best, progress.cross_track)
                    if (diverging or now >= self._strafe_deadline or self.progress.global_edge != strafe_edge
                            or (progress.cross_track <= 2.2 and ang_err <= 40.0)):
                        self._fly_strafe_edge = None
                        self._fly_strafe_camera = None
                        self._strafe_retry_at = now + 2.0
                elif (3.2 < progress.cross_track <= 14 and ang_err > 70.0
                      and now >= getattr(self, "_strafe_retry_at", float("-inf"))):
                    self._strafe_best = progress.cross_track
                    self._strafe_deadline = now + .65
                    self._fly_strafe_edge = self.progress.global_edge
                    self._fly_strafe_camera = float(
                        camera_deg if (camera_deg is not None and camera_quality >= 0.25) else heading_deg
                    )
                if getattr(self, "_fly_strafe_edge", None) is not None:
                    ref_cam = self._fly_strafe_camera
                    if camera_deg is not None and camera_quality >= 0.25:
                        if ref_cam is None or abs(wrap_deg(float(camera_deg) - ref_cam)) < 30.0:
                            ref_cam = float(camera_deg)
                            self._fly_strafe_camera = ref_cam
                    if ref_cam is None:
                        ref_cam = float(heading_deg)
                    relative = wrap_deg(bearing - ref_cam)
                    sector = int(round(relative / 45.0)) % 8
                    fly_keys = list(_FLY_STRAFE_DIRS[sector])
                    fly_action = "strafe_rejoin"
                    yaw = 0
                    forward = "W" in fly_keys
                    back = "S" in fly_keys
                    sprint = False
            # 3) Real-time low-altitude compensation during smooth flight cruise:
            #    - Immediately pay back unplanned climb debt via W+CTRL so the mount never ratchets high.
            #    - Periodically trim altitude gently on long cruises without recorded descents.
            #    Disabled on egg routes so mid-flight CTRL never slams into trees/cliffs; descent
            #    happens cleanly at the collect segment via `ensure_mode("walk", from_fly=True)`.
            if is_egg_fly:
                self._cruise_since_low_probe = 0.0
            elif near_descend or near_climb:
                self._cruise_since_low_probe = 0.0
            elif forward and self._v2_speed >= 2.2 and progress.stalled_sec < 0.35 and not fly_keys:
                prev_s = getattr(self, "_last_cruise_s", progress.s)
                if progress.s > prev_s:
                    self._cruise_since_low_probe = getattr(self, "_cruise_since_low_probe", 0.0) + (progress.s - prev_s)
            self._last_cruise_s = progress.s
            if not fly_keys and now < getattr(self, "_low_floor_hop_until", 0.0):
                fly_keys = ["W", "SPACE"]
                fly_action = "low_floor_hop"
                forward = True
                sprint = False
            elif not fly_keys and not is_egg_fly and not near_climb and now < getattr(self, "_descend_until", 0.0):
                fly_keys = ["W", "CTRL"]
                fly_action = getattr(self, "_descend_action", "altitude_debt_repay")
                forward = True
                sprint = False
            elif (not fly_keys and not is_egg_fly and forward and not near_climb
                  and progress.stalled_sec < 0.35 and self._v2_speed >= 2.2
                  and abs(decision.error_deg or 0.0) <= 22.0):
                debt = float(getattr(self, "_altitude_debt_sec", 0.0))
                if debt >= 0.20:
                    repay = min(0.80, debt)
                    self._altitude_debt_sec = max(0.0, debt - repay)
                    self._descend_until = now + repay
                    self._descend_action = "altitude_debt_repay"
                    self._cruise_since_low_probe = 0.0
                    fly_keys = ["W", "CTRL"]
                    fly_action = "altitude_debt_repay"
                    sprint = False
                elif not near_descend and getattr(self, "_cruise_since_low_probe", 0.0) >= 45.0:
                    self._cruise_since_low_probe = 0.0
                    self._descend_until = now + 0.28
                    self._descend_action = "low_altitude_trim"
                    fly_keys = ["W", "CTRL"]
                    fly_action = "low_altitude_trim"
                    sprint = False
    else:
        self._fly_strafe_edge = None
        self._fly_strafe_camera = None
        self._camera_suppress_until = float("-inf")
    self._v2_last_forward = forward
    self._last_stamp = now
    extra = {"progress": progress.__dict__, "cross_track": progress.cross_track,
             "effective_s": progress.best_effective_s, "stalled_sec": progress.stalled_sec,
             "effective_stall_sec": round(effective_stall_sec, 2),
             "pending_event": progress.pending_event, "lookahead": round(lookahead_s, 2),
             "speed": round(self._v2_speed, 2), "steering": decision.__dict__,
             "heading": heading.__dict__ if heading else None, "mode": mode,
             "fly_keys": fly_keys, "fly_action": fly_action,
             "goal_node_mode": goal_mode,
             "goal_node_idx": self.progress.goal_node_index if goal_mode else None}
    return DriveCommand(
        forward=forward, back=back, sprint=sprint and forward, yaw_delta=int(yaw),
        target_index=self.index, lookahead=(round(target_canvas[0], 1), round(target_canvas[1], 1)),
        heading_error_deg=round(decision.error_deg or 0.0, 2), distance_to_target=round(progress.cross_track, 2),
        stuck=stalled_now, escape=escape, escape_level=self._escape_level,
        round_complete=round_complete, extra=extra,
    )
