"""Shared flight-navigation safety helpers used by both Boss follow and V2 route navigator.

Centralizes three systemic protections so every Boss preset and recorded/shiny route benefits:
1. Minimap camera-fan corruption filter (trusts agreeing body+course in flight; supports freeze suppression).
2. Upcoming curve detector for automatic sprint-boost throttling before hairpins/bends.
3. Two-stage flight obstacle clearance (rise over ledge -> back-out + climb clear).
"""

from __future__ import annotations

import math
from typing import Any

from .contracts import wrap_deg


def filter_flight_camera(
    *,
    now: float,
    suppress_until: float,
    camera_deg: float | None,
    camera_quality: float,
    camera_edges: bool,
    body_deg: float | None,
    course_deg: float | None,
    speed: float,
    mode: str,
) -> tuple[float | None, float, bool]:
    """Suppress minimap camera-fan when frozen on terrain or contradicted by agreeing body+course in flight."""
    if now < suppress_until or camera_deg is None:
        return None, 0.0, False
    # In flight at cruise speed, if both golden player arrow (body) and physical displacement (course)
    # agree within 45°, reject any translucent camera-fan reading that diverges > 65° from both.
    if (
        mode == "fly"
        and speed >= 2.0
        and body_deg is not None
        and course_deg is not None
        and abs(wrap_deg(float(body_deg) - float(course_deg))) <= 45.0
    ):
        err_body = abs(wrap_deg(float(camera_deg) - float(body_deg)))
        err_course = abs(wrap_deg(float(camera_deg) - float(course_deg)))
        if err_body > 65.0 and err_course > 65.0:
            return None, 0.0, False
    return camera_deg, camera_quality, camera_edges


def upcoming_curve_deg(progress: Any, horizon_world: float = 15.0) -> float:
    """Total absolute turn angle (deg) over the next `horizon_world` meters of the current leg."""
    if progress is None:
        return 0.0
    leg = progress.current_leg()
    pts = getattr(leg, "points_world", ())
    if len(pts) < 3:
        return 0.0
    metrics = progress._metrics()
    leg_s = max(0.0, float(progress.s - progress._global_start()))
    idx0 = max(0, min(int(progress.local_edge), len(pts) - 2))
    prev_ang: float | None = None
    turn_sum = 0.0
    for k in range(idx0, len(pts) - 1):
        if metrics.cumulative[k] - leg_s > horizon_world:
            break
        dx = pts[k + 1][0] - pts[k][0]
        dy = pts[k + 1][1] - pts[k][1]
        if math.hypot(dx, dy) < 0.25:
            continue
        ang = math.degrees(math.atan2(dy, dx))
        if prev_ang is not None:
            turn_sum += abs(wrap_deg(ang - prev_ang))
        prev_ang = ang
    return turn_sum


def straight_flight_coast_distance(
    progress: Any,
    *,
    max_horizon: float = 110.0,
    max_deviation_deg: float = 22.0,
    end_margin: float = 10.0,
) -> float:
    """Safe straight-line world distance ahead along the current flying leg.

    Used when the minimap briefly loses landmarks over open water or featureless terrain
    (e.g. 黄羽阿尔比 flying across the southwest sea): keeps flying straight across the
    featureless gap without turning or overshooting a turn / hover climb / landing point.
    """
    if progress is None:
        return 0.0
    leg = progress.current_leg()
    pts = getattr(leg, "points_world", ())
    if len(pts) < 2:
        return 0.0
    metrics = progress._metrics()
    leg_base = float(progress._global_start())
    leg_s = max(0.0, float(progress.s - leg_base))
    leg_rem = max(0.0, float(progress.leg_remaining_s))
    if leg_rem <= end_margin:
        return 0.0
    # Stop well before any unresolved hover climb on this leg.
    action_cap = leg_rem - end_margin
    for action in progress.actions_for_leg():
        if action.mode == "hover" and action.action_id not in progress.resolved:
            ahead = float(action.arc_s) - leg_s
            if ahead > 0.0:
                action_cap = min(action_cap, max(0.0, ahead - 6.0))
    limit = min(float(max_horizon), action_cap)
    if limit <= 0.0:
        return 0.0
    idx0 = max(0, min(int(progress.local_edge), len(pts) - 2))
    base_ang: float | None = None
    straight_end = leg_s
    for k in range(idx0, len(pts) - 1):
        seg_start = float(metrics.cumulative[k])
        seg_end = float(metrics.cumulative[k + 1])
        if seg_start - leg_s >= limit:
            break
        dx = pts[k + 1][0] - pts[k][0]
        dy = pts[k + 1][1] - pts[k][1]
        if math.hypot(dx, dy) < 0.25:
            straight_end = max(straight_end, seg_end)
            continue
        ang = math.degrees(math.atan2(dy, dx))
        if base_ang is None:
            base_ang = ang
        elif abs(wrap_deg(ang - base_ang)) > max_deviation_deg:
            break
        straight_end = max(straight_end, seg_end)
    return max(0.0, min(limit, straight_end - leg_s))


class FlightClearanceGuard:
    """Two-stage flight obstacle clearance for stalled flying segments.

    Stage 1 (stalled > 1.2s): hold SPACE (0.75s) while advancing to rise over low rocks/trees.
    Stage 2 (stalled > 3.2s): release W, hold S+SPACE (0.55s) to back out from under a cliff lip,
    then SPACE (1.00s) to climb clear before resuming forward flight.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.tried_lift = False
        self.lift_until = 0.0
        self.backoff_edge: int | None = None
        self.backoff_until = 0.0
        self.backoff_reverse_until = 0.0

    def shift_time(self, paused_sec: float) -> None:
        if paused_sec <= 0.0:
            return
        if self.lift_until > 0.0:
            self.lift_until += paused_sec
        if self.backoff_until > 0.0:
            self.backoff_until += paused_sec
        if self.backoff_reverse_until > 0.0:
            self.backoff_reverse_until += paused_sec

    def active_keys(self, now: float, edge: int) -> tuple[str, tuple[str, ...]] | None:
        """Return (stage_name, keys) while a clearance maneuver is active, else None."""
        if self.backoff_edge == edge and now < self.backoff_until:
            if now < self.backoff_reverse_until:
                return "cliff_backoff_reverse", ("S", "SPACE")
            return "cliff_backoff_climb", ("SPACE",)
        if now < self.lift_until:
            return "obstacle_lift", ("W", "SPACE")
        return None

    def observe(
        self,
        *,
        now: float,
        edge: int,
        stalled_sec: float,
        speed: float,
        cross_track: float,
        driving_forward: bool,
        busy_vertical: bool,
    ) -> tuple[str, tuple[str, ...]] | None:
        """Update state machine; returns active clearance maneuver if triggered or ongoing."""
        active = self.active_keys(now, edge)
        if active is not None:
            return active
        if busy_vertical:
            return None
        if stalled_sec < 0.55:
            self.tried_lift = False
            self.lift_until = 0.0
            return None
        if not driving_forward or cross_track > 8.0 or speed >= 1.8:
            return None
        if stalled_sec > 1.2 and not self.tried_lift:
            self.tried_lift = True
            self.lift_until = now + 0.75
            return "obstacle_lift", ("W", "SPACE")
        if stalled_sec > 3.2 and self.tried_lift and self.backoff_edge != edge:
            self.backoff_edge = edge
            self.backoff_reverse_until = now + 0.55
            self.backoff_until = now + 1.55
            return "cliff_backoff_reverse", ("S", "SPACE")
        return None
