"""8192-map Pure-Pursuit path follower with PID yaw control and 3-level stuck escape."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import time
from typing import Any, Callable

import numpy as np

from .config_schema import default_store, load_routes
from ..perception.nav_vision import StuckDetector

CANVAS = 8192
MODES = ("walk", "mount", "fly")
ACTIONS = ("move", "scan_only", "scan_and_fight", "collect", "boss_engage")
ALTITUDE_KINDS = ("takeoff", "climb", "descend", "land")


@dataclass(frozen=True)
class Waypoint:
    x: float
    y: float


def point_from_any(value: Any) -> Waypoint:
    """Accept legacy/edit ``{x, y}`` objects and blueprint-style ``[x, y]`` pairs."""
    if isinstance(value, dict):
        x, y = value["x"], value["y"]
    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        x, y = value[0], value[1]
    else:
        raise ValueError(f"无效路点: {value!r}")
    x, y = float(x), float(y)
    if not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= CANVAS and 0 <= y <= CANVAS):
        raise ValueError(f"路点超出 8192 画布: {value!r}")
    return Waypoint(x, y)


@dataclass(frozen=True)
class AltitudeEvent:
    kind: str
    x: float
    y: float
    at_waypoint: int | None = None
    duration: float | None = None
    end_waypoint: int | None = None
    end_scene: str | None = None

    def to_dict(self) -> dict:
        result = {"kind": self.kind, "x": round(self.x, 2), "y": round(self.y, 2)}
        if self.at_waypoint is not None:
            result["atWaypoint"] = int(self.at_waypoint)
        if self.end_scene:
            result["endScene"] = self.end_scene
        if self.end_waypoint is not None:
            result["endWaypoint"] = int(self.end_waypoint)
        if self.duration is not None and float(self.duration) > 0:
            result["duration"] = round(float(self.duration), 2)
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "AltitudeEvent":
        kind = str(data.get("kind", ""))
        if kind not in ALTITUDE_KINDS:
            raise ValueError(f"未知高度事件: {kind}")
        raw_dur = data.get("duration")
        duration = None
        if raw_dur is not None:
            val = float(raw_dur)
            if val > 0:
                duration = round(min(10.0, val), 2)
        event = cls(kind, float(data["x"]), float(data["y"]), data.get("atWaypoint"), duration, data.get("endWaypoint"), data.get("endScene"))
        if not (0 <= event.x <= CANVAS and 0 <= event.y <= CANVAS):
            raise ValueError("高度事件坐标超出 8192 画布")
        return event


@dataclass
class RouteSegment:
    index: int
    mode: str
    action: str
    waypoints: list[Waypoint]
    altitude_events: list[AltitudeEvent] = field(default_factory=list)
    scan_dirs: int = 4
    timeout_sec: float = 120.0
    teleport_id: str | None = None
    jump_waypoints: list[int] = field(default_factory=list)
    calibrated: bool = False

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"未知分段模式: {self.mode}")
        if self.action not in ACTIONS:
            raise ValueError(f"未知分段动作: {self.action}")
        if not self.waypoints:
            raise ValueError("分段至少需要 1 个路点")

    def to_dict(self) -> dict:
        data = {
            "index": int(self.index), "mode": self.mode, "action": self.action,
            "waypoints": [{"x": round(p.x, 2), "y": round(p.y, 2)} for p in self.waypoints],
            "altitudeEvents": [event.to_dict() for event in self.altitude_events],
            "scanDirs": max(1, min(12, int(self.scan_dirs))), "timeoutSec": round(max(0.1, float(self.timeout_sec)), 2),
        }
        if self.teleport_id:
            data["teleportId"] = str(self.teleport_id)
        if self.jump_waypoints:
            data["jumpWaypoints"] = sorted({int(i) for i in self.jump_waypoints if int(i) >= 0})
        if self.calibrated:
            data["calibrated"] = True
        return data

    @classmethod
    def from_dict(cls, data: dict, default_index: int = 0) -> "RouteSegment":
        raw_points = data.get("waypoints", [])
        points = [point_from_any(item) for item in raw_points]
        raw_tp = data.get("teleportId")
        teleport_id = str(raw_tp).strip() if isinstance(raw_tp, str) and raw_tp.strip() else None
        raw_jumps = data.get("jumpWaypoints") or []
        jumps = sorted({int(i) for i in raw_jumps if isinstance(i, (int, float)) and int(i) >= 0})
        return cls(
            index=int(data.get("index", default_index)), mode=str(data.get("mode", "walk")),
            action=str(data.get("action", "move")), waypoints=points,
            altitude_events=[AltitudeEvent.from_dict(item) for item in data.get("altitudeEvents", [])],
            scan_dirs=int(data.get("scanDirs", 4)), timeout_sec=float(data.get("timeoutSec", 120.0)),
            teleport_id=teleport_id,
            jump_waypoints=jumps,
            calibrated=bool(data.get("calibrated", False)),
        )


@dataclass
class Route:
    id: str
    name: str
    region: str
    waypoints: list[Waypoint]
    loop: bool = False
    type: str = "route"
    start_teleport_id: str | None = None
    start_teleport_steps: list[dict] = field(default_factory=list)
    segments: list[RouteSegment] = field(default_factory=list)
    is_v2: bool = False

    def __post_init__(self) -> None:
        if self.type not in ("shiny", "boss", "route"):
            raise ValueError(f"未知路线类型: {self.type}")
        if not self.segments:
            points = list(self.waypoints)
            if not points:
                raise ValueError("路线至少需要 2 个路点")
            self.segments = [RouteSegment(0, "walk", "move", points)]
        elif not self.waypoints:
            self.waypoints = [point for segment in sorted(self.segments, key=lambda s: s.index) for point in segment.waypoints]
        if len(self.waypoints) < 2:
            raise ValueError("路线至少需要 2 个路点")

    @classmethod
    def from_dict(cls, data: dict) -> "Route":
        explicit_v2 = isinstance(data.get("segments"), list)
        loop = bool(data.get("loop", False))
        route_type = str(data.get("type") or "route")
        start_id = data.get("startTeleportId")
        start_id = str(start_id) if start_id not in (None, "") else None
        raw_steps = data.get("startTeleportSteps")
        start_steps = [dict(s) for s in raw_steps if isinstance(s, dict)] if isinstance(raw_steps, list) else []
        if explicit_v2:
            raw_segments = data.get("segments") or []
            if not raw_segments:
                raise ValueError("路线 segments 不能为空")
            segments = [RouteSegment.from_dict(item, i) for i, item in enumerate(raw_segments)]
            segments.sort(key=lambda seg: seg.index)
            points = [point for segment in segments for point in segment.waypoints]
            if len(points) < 2:
                raise ValueError("路线至少需要 2 个路点")
            return cls(id=str(data["id"]), name=str(data["name"]), region=str(data["region"]), waypoints=points,
                       loop=loop, type=route_type, start_teleport_id=start_id, start_teleport_steps=start_steps, segments=segments, is_v2=True)
        raw_points = data.get("waypoints") if "waypoints" in data else data.get("points")
        if not isinstance(raw_points, list):
            raise ValueError("路线缺少 waypoints / points / segments")
        points = [point_from_any(item) for item in raw_points]
        if len(points) < 2:
            raise ValueError("路线至少需要 2 个路点")
        segment = RouteSegment(0, "walk", "move", points)
        return cls(id=str(data["id"]), name=str(data["name"]), region=str(data["region"]), waypoints=points,
                   loop=loop, type=route_type, start_teleport_id=start_id, start_teleport_steps=start_steps, segments=[segment], is_v2=False)

    def to_dict(self) -> dict:
        """Export as standard Route V2 JSON (legacy flat routes become one walk/move segment)."""
        payload: dict[str, Any] = {
            "id": self.id, "name": self.name, "region": self.region, "type": self.type, "loop": bool(self.loop),
            "startTeleportId": self.start_teleport_id,
            "segments": [segment.to_dict() for segment in sorted(self.segments, key=lambda s: s.index)],
        }
        if self.start_teleport_steps:
            payload["startTeleportSteps"] = list(self.start_teleport_steps)
        return payload

    def ordered_segments(self) -> list[RouteSegment]:
        return sorted(self.segments, key=lambda segment: segment.index)

    def segment_offsets(self) -> list[tuple[int, int]]:
        offsets: list[tuple[int, int]] = []
        cursor = 0
        for segment in self.ordered_segments():
            offsets.append((cursor, cursor + len(segment.waypoints) - 1))
            cursor += len(segment.waypoints)
        return offsets

    def segment_index_for_waypoint(self, waypoint_index: int) -> int:
        offsets = self.segment_offsets()
        for position, (start, end) in enumerate(offsets):
            if waypoint_index <= end:
                return position
        return max(0, len(offsets) - 1)

    def segment_for_waypoint(self, waypoint_index: int) -> RouteSegment:
        ordered = self.ordered_segments()
        return ordered[self.segment_index_for_waypoint(waypoint_index)]


def load_route(route_id: str, path: Path | str | None = None) -> Route:
    data = load_routes(path)
    for item in data["routes"]:
        if item["id"] == route_id:
            return Route.from_dict(item)
    raise KeyError(f"路线不存在: {route_id}")


def list_routes(path: Path | str | None = None) -> list[Route]:
    return [Route.from_dict(item) for item in load_routes(path)["routes"]]


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    heading: float | None = None
    ts: float = 0.0
    quality: float = 1.0


@dataclass
class DriveCommand:
    forward: bool
    back: bool
    sprint: bool
    yaw_delta: int
    target_index: int
    lookahead: tuple[float, float]
    heading_error_deg: float
    distance_to_target: float
    stuck: bool = False
    escape: str | None = None
    escape_level: int = 0
    round_complete: bool = False
    finished: bool = False
    arrived: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def wrap_deg(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


class HeadingPid:
    def __init__(self, config: dict):
        self.kp = float(config["kp"])
        self.ki = float(config["ki"])
        self.kd = float(config["kd"])
        self.integral_limit = float(config["integral_limit"])
        self.output_limit = float(config["output_limit"])
        self.integral = 0.0
        self.prev_error: float | None = None
        self.last_t: float | None = None

    def reset(self) -> None:
        self.integral = 0.0
        self.prev_error = None
        self.last_t = None

    def update(self, error: float, now: float) -> float:
        dt = 0.05 if self.last_t is None else max(0.001, min(0.5, now - self.last_t))
        self.last_t = now
        self.integral = max(-self.integral_limit, min(self.integral_limit, self.integral + error * dt))
        derivative = 0.0 if self.prev_error is None else (error - self.prev_error) / dt
        self.prev_error = error
        output = self.kp * error + self.ki * self.integral + self.kd * derivative
        return max(-self.output_limit, min(self.output_limit, output))


class Navigator:
    """Frame-driven follower; emits abstract commands for tasks to execute via InputBackend."""

    def __init__(self, config: dict | None = None, *, clock: Callable[[], float] = time.monotonic,
                 control_v2: bool = False):
        nav = config or default_store().load("navigation")
        self.cfg = nav
        self.follow = nav["follow"]
        self.stuck_cfg = nav["stuck"]
        self.clock = clock
        self.control_v2 = bool(control_v2)
        self.round005 = nav.get("round005", {}) if isinstance(nav, dict) else {}
        self.pid = HeadingPid(nav["pid"])
        self.stuck_detector = StuckDetector(self.stuck_cfg, clock=clock)
        self.progress: RouteProgress | None = None
        self.heading_estimator: HeadingEstimator | None = None
        self.steering: SteeringController | None = None
        self._v2_seq = 0
        self._v2_last_frame_seq: int | None = None
        self._v2_last_world: tuple[float, float] | None = None
        self._v2_last_t: float | None = None
        self._v2_speed = 0.0
        self._v2_last_forward = False
        self._v2_returning = False
        self.route: Route | None = None
        self.index = 0
        self._turn_feedback = None
        self.rounds_completed = 0
        self.finished = False
        self._heading_est: float | None = None
        self._last_pose: tuple[float, float] | None = None
        self._escape_level = 0
        self._next_escape_at = float("-inf")
        self._escape_anchor: tuple[float, float] | None = None
        self._escape_direction = "left"
        self._last_stamp = float("-inf")

    def set_route(self, route: Route) -> None:
        if len(route.waypoints) < 2:
            raise ValueError("路线至少需要 2 个路点")
        self.route = route
        self._rejoining = False
        seg = route.segments[0]
        distances = [math.hypot(b.x-a.x, b.y-a.y) for a,b in zip(route.waypoints, route.waypoints[1:])]
        self._recorded_walk = (route.is_v2 and len(route.segments) == 1 and seg.mode == "walk"
                               and seg.action == "move" and not seg.altitude_events
                               and len(distances) >= 3 and np.median(distances) <= 45)
        self.index = 0
        self._turn_feedback = None
        self.finished = False
        self.rounds_completed = 0
        self.pid.reset()
        self.stuck_detector.reset()
        self._heading_est = None
        self._last_pose = None
        self._escape_level = 0
        self._next_escape_at = float("-inf")
        self._escape_anchor = None
        if self.control_v2:
            from .navigator_v2 import setup_control
            setup_control(self)

    def notify_relocated(self, pose: Pose | None = None) -> None:
        """Call after map teleport/rejoin to clear stuck state and PID history."""
        self.pid.reset()
        self._turn_feedback = None
        self._rejoining = False
        self.stuck_detector.reset()
        self._escape_level = 0
        self._next_escape_at = float("-inf")
        self._escape_anchor = None
        if self.control_v2 and self.route is not None:
            from .navigator_v2 import relocated_control
            relocated_control(self, pose)
        if pose is not None:
            self.stuck_detector.start((pose.x, pose.y), pose.ts or self.clock())
            self._last_pose = (pose.x, pose.y)
            if self.route is not None and not self.control_v2:
                # Rejoin the route at the nearest waypoint after a map teleport.
                self.index = self.nearest_waypoint_index(pose, forward_only=False)

    def reset_progress(self, pose: Pose | None = None, ts: float | None = None) -> None:
        """Restart the stuck progress anchor without clearing escape escalation."""
        self.pid.integral = 0.0
        self.pid.prev_error = None
        self.stuck_detector.reset()
        if self.control_v2 and self.progress is not None:
            from .navigator_v2 import reset_progress_control
            reset_progress_control(self, ts)
        if pose is not None:
            self.stuck_detector.start((pose.x, pose.y), ts if ts is not None else self.clock())
            self._last_pose = (pose.x, pose.y)

    def nearest_waypoint_index(self, pose: Pose, *, forward_only: bool = True) -> int:
        if self.route is None:
            return 0
        points = self.route.waypoints
        indices = range(self.index, len(points)) if forward_only else range(len(points))
        return min(indices, key=lambda i: math.hypot(points[i].x - pose.x, points[i].y - pose.y))

    def _effective_heading(self, pose: Pose) -> float | None:
        if pose.heading is not None:
            self._heading_est = float(pose.heading) % 360.0
            return self._heading_est
        if self._last_pose is not None:
            dx, dy = pose.x - self._last_pose[0], pose.y - self._last_pose[1]
            if math.hypot(dx, dy) >= 3.0:
                self._heading_est = math.degrees(math.atan2(dy, dx)) % 360.0
        return self._heading_est

    def _walk_target(self, pose, points):
        # Only advance through adjacent legs. A nearby crossing is not progress.
        if self.index == 0:
            start = points[0]
            if math.hypot(start.x-pose.x, start.y-pose.y) > 8:
                return start.x, start.y
            self.index = 1
        while True:
            a, b = points[self.index-1], points[self.index]
            dx, dy = b.x-a.x, b.y-a.y
            length = math.hypot(dx, dy)
            if length < 1e-6:
                if self.index == len(points)-1:
                    return b.x, b.y
                self.index += 1
                continue
            ux, uy = dx/length, dy/length
            along = (pose.x-a.x)*ux + (pose.y-a.y)*uy
            progress = min(length, max(0., along))
            px, py = a.x+progress*ux, a.y+progress*uy
            gap = math.hypot(pose.x-px, pose.y-py)
            if self.index < len(points)-1:
                nxt = points[self.index+1]
                vx, vy = nxt.x-b.x, nxt.y-b.y
                straight = ux*vx + uy*vy > .75*math.hypot(vx, vy)
                radius = min(8 if straight else 4, .55*length)
                crossed = (straight and length <= along <= length+24
                           and abs((pose.x-b.x)*uy-(pose.y-b.y)*ux) <= 8)
                if crossed or math.hypot(pose.x-b.x, pose.y-b.y) <= radius:
                    self.index += 1
                    continue
            # Different entry and exit thresholds prevent oscillating at the edge.
            self._rejoining = gap > (6 if self._rejoining else 12)
            if self._rejoining:
                return px, py
            ahead = min(length, progress + 22)
            return a.x+ahead*ux, a.y+ahead*uy

    def _lookahead_point(self, pose: Pose, lookahead: float) -> tuple[float, float]:
        assert self.route is not None
        points = self.route.waypoints
        if self.index == 0:
            return points[0].x, points[0].y
        # Project only onto the active leg. Aiming beyond its endpoint
        # can leave the acceptance circle behind on dense recorded routes.
        a, b = points[self.index - 1], points[self.index]
        dx, dy = b.x - a.x, b.y - a.y
        length = math.hypot(dx, dy)
        if length < 1e-6:
            return b.x, b.y
        along = ((pose.x - a.x) * dx + (pose.y - a.y) * dy) / length
        ratio = min(1.0, (max(0.0, along) + lookahead) / length)
        return a.x + ratio * dx, a.y + ratio * dy

    def update(self, pose: Pose, frame: np.ndarray | None = None, now: float | None = None, *,
               camera_deg: float | None = None, camera_quality: float = 0.0,
               camera_edges_supported: bool = False) -> DriveCommand:
        if self.route is None:
            raise RuntimeError("尚未设置路线")
        now = self.clock() if now is None else float(now)
        if self.control_v2 and self.progress is not None and self.steering is not None:
            return self._update_v2(pose, frame, now, camera_deg=camera_deg, camera_quality=camera_quality,
                                   camera_edges_supported=camera_edges_supported)
        points = self.route.waypoints
        follow = self.follow
        accept = float(follow["waypoint_accept_radius"])
        arrived_radius = float(follow["arrival_radius"])
        heading = self._effective_heading(pose)
        self._last_pose = (pose.x, pose.y)

        round_complete = False
        if self.finished:
            return DriveCommand(False, False, False, 0, self.index, (pose.x, pose.y), 0.0, 0.0, finished=True, round_complete=False)

        walk_target = None
        if self._recorded_walk:
            walk_target = self._walk_target(pose, points)
            arrived_radius = min(arrived_radius, 9.)
        else:
            while self.index < len(points)-1 and math.hypot(points[self.index].x-pose.x, points[self.index].y-pose.y) <= accept:
                self.index += 1
        target = points[self.index]
        dist_target = math.hypot(target.x - pose.x, target.y - pose.y)
        at_last = self.index == len(points) - 1
        if at_last and dist_target <= arrived_radius:
            round_complete = True
            self.rounds_completed += 1
            if self.route.loop:
                self.index = 0
                walk_target = None
                self._rejoining = False
                target = points[0]
                dist_target = math.hypot(target.x - pose.x, target.y - pose.y)
            else:
                self.finished = True
                return DriveCommand(False, False, False, 0, self.index, (target.x, target.y), 0.0, round(dist_target, 2),
                                    round_complete=True, finished=True, arrived=True, extra={"rounds_completed": self.rounds_completed})

        lookahead = float(follow["lookahead"])
        lx, ly = walk_target or self._lookahead_point(pose, lookahead)
        bearing = math.degrees(math.atan2(ly - pose.y, lx - pose.x)) % 360.0
        if heading is None:
            # No minimap heading yet: probe forward first so displacement reveals real heading
            # instead of deadlocking at heading=0° with forward=False.
            error = 0.0
            yaw = 0
            forward = True
        else:
            error = wrap_deg(bearing - heading)
            pid_output = self.pid.update(error, now)
            yaw = 0
            if abs(error) > float(follow["yaw_deadband_deg"]):
                yaw = int(round(pid_output * float(follow["mouse_scale"])))
                limit = int(follow["max_mouse_delta"])
                yaw = max(-limit, min(limit, yaw))
            forward = abs(error) <= float(follow["forward_angle_deg"])
        # A repeated fix cannot confirm the previous turn. With no arrow,
        # probe forward briefly to get a fresh displacement heading.
        feedback = (pose.x, pose.y, pose.heading)
        if yaw and feedback == self._turn_feedback:
            yaw = 0
            if pose.heading is None:
                forward = True
        else:
            self._turn_feedback = feedback if yaw else None
        sprint = (
            forward
            and abs(error) <= float(follow.get("slow_angle_deg", 45.0))
            and dist_target > float(follow["sprint_beyond"])
        )

        # Stuck detection and three-level escape escalation.
        report = self.stuck_detector.observe((pose.x, pose.y), now, frame)
        escape = None
        if self._escape_anchor is not None and math.hypot(pose.x - self._escape_anchor[0], pose.y - self._escape_anchor[1]) >= self.stuck_detector.progress_epsilon:
            self._escape_level = 0
            self._escape_anchor = None
            self._next_escape_at = float("-inf")
        if report.stuck and now >= self._next_escape_at:
            self._escape_level = min(int(self.stuck_cfg.get("escape_levels", 3)), self._escape_level + 1)
            self._escape_anchor = (pose.x, pose.y)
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
        elif self._escape_level >= 3 and report.stuck and now >= self._next_escape_at:
            escape = "teleport"
            self._next_escape_at = now + float(self.stuck_cfg.get("strafe_cooldown_sec", 1.8))

        self._last_stamp = now
        return DriveCommand(
            forward=forward and escape is None,
            back=False,
            sprint=sprint and escape is None,
            yaw_delta=0 if escape is not None else yaw,
            target_index=self.index,
            lookahead=(round(lx, 1), round(ly, 1)),
            heading_error_deg=round(error, 2),
            distance_to_target=round(dist_target, 2),
            stuck=report.stuck,
            escape=escape,
            escape_level=self._escape_level,
            round_complete=round_complete,
            extra={"displacement": report.displacement, "stalled_sec": report.stalled_sec, "optical_flow": report.optical_flow},
        )


    def _update_v2(self, pose: Pose, frame: np.ndarray | None, now: float, *,
                   camera_deg: float | None = None, camera_quality: float = 0.0,
                   camera_edges_supported: bool = False) -> DriveCommand:
        from .navigator_v2 import update_v2
        return update_v2(self, pose, frame, now, camera_deg=camera_deg, camera_quality=camera_quality,
                         camera_edges_supported=camera_edges_supported)


def nearest_beacon(beacons: list[dict], pose: Pose) -> dict | None:
    if not beacons:
        return None
    return min(beacons, key=lambda b: math.hypot(float(b["x"]) - pose.x, float(b["y"]) - pose.y))
