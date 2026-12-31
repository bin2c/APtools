"""Monotonic per-edge route progress, action barriers and effective-progress stall checks."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from .contracts import Progress, RouteAction, RouteLeg, RoutePlan, map_transform


@dataclass
class _LegMetrics:
    cumulative: list[float]
    total: float


class RouteProgress:
    def __init__(self, plan: RoutePlan, *, progress_epsilon: float = 0.55, stall_sec: float = 6.0,
                 smooth_cos: float = 0.72, edge_advance_tol: float = 0.12,
                 allow_leg_transition: bool = False):
        self.plan = plan
        self.tf = map_transform(plan.region)
        self.progress_epsilon = float(progress_epsilon)
        self.stall_sec = float(stall_sec)
        self.smooth_cos = float(smooth_cos)
        self.edge_advance_tol = float(edge_advance_tol)
        # Navigation between separate legs is owned by the task after segment actions;
        # generic direct-progress users may opt in to automatic continuous transitions.
        self.allow_leg_transition = bool(allow_leg_transition)
        self.metrics: list[_LegMetrics] = []
        self.leg_start_s: list[float] = []
        cursor = 0.0
        for leg in plan.ordered_legs:
            cumulative = [0.0]
            for a, b in zip(leg.points_world, leg.points_world[1:]):
                cumulative.append(cumulative[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
            self.metrics.append(_LegMetrics(cumulative, cumulative[-1]))
            self.leg_start_s.append(cursor)
            cursor += cumulative[-1]
        self.total_s = cursor
        self.actions_by_leg: list[list[RouteAction]] = []
        for leg in plan.ordered_legs:
            items = [a for a in plan.events if a.leg == leg.index]
            self.actions_by_leg.append(sorted(items, key=lambda a: (a.arc_s, a.action_id)))
        self.resolved: set[str] = set()
        self.leg_pos = 0
        self.local_edge = 0
        self.s = 0.0
        self.cross_track = 0.0
        self.best_effective_s = 0.0
        self.pending_event: str | None = None
        self.observed_arc = 0.0
        self.lap = 0
        self.stalled_sec = 0.0
        self.edge_progress = 0.0
        self._progress_at: float | None = None
        self._last_ts: float | None = None
        self._last_seq: int | None = None
        self._last_pose: tuple[float, float] | None = None
        self._goal_leg_pos: int = -1
        self._goal_node_idx: int = 0
        self._goal_best_dist: float | None = None
        self.last_reason = "init"

    # -- geometry --------------------------------------------------------
    def _leg(self, pos: int | None = None) -> RouteLeg:
        return self.plan.ordered_legs[max(0, min(len(self.plan.ordered_legs) - 1, self.leg_pos if pos is None else pos))]

    def _metrics(self, pos: int | None = None) -> _LegMetrics:
        return self.metrics[max(0, min(len(self.metrics) - 1, self.leg_pos if pos is None else pos))]

    def _global_start(self, pos: int | None = None) -> float:
        return self.leg_start_s[max(0, min(len(self.leg_start_s) - 1, self.leg_pos if pos is None else pos))]

    def _project_on_edge(self, point: tuple[float, float], leg: RouteLeg, edge: int) -> tuple[float, float, float, float]:
        a, b = leg.points_world[edge], leg.points_world[edge + 1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            return 0.0, 0.0, math.hypot(point[0] - a[0], point[1] - a[1]), 0.0
        ux, uy = dx / length, dy / length
        along = (point[0] - a[0]) * ux + (point[1] - a[1]) * uy
        clamped = max(0.0, min(length, along))
        px, py = a[0] + clamped * ux, a[1] + clamped * uy
        cross = math.hypot(point[0] - px, point[1] - py)
        return along, clamped, cross, length

    def _edge_cos(self, leg: RouteLeg, edge: int, next_edge: int) -> float:
        if next_edge < 0 or next_edge >= len(leg.points_world) - 1:
            return -1.0
        a, b, c = leg.points_world[edge], leg.points_world[edge + 1], leg.points_world[next_edge + 1]
        v1 = (b[0] - a[0], b[1] - a[1])
        v2 = (c[0] - b[0], c[1] - b[1])
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 < 1e-9 or n2 < 1e-9:
            return 1.0
        return max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))

    def _first_barrier(self, leg_pos: int, s_min: float, s_max: float) -> RouteAction | None:
        leg = self.plan.ordered_legs[leg_pos]
        base = self.leg_start_s[leg_pos]
        for action in self.actions_by_leg[leg_pos]:
            if action.action_id in self.resolved:
                continue
            action_global = base + action.arc_s
            if action_global <= s_max + 1e-6 and action_global >= s_min - 1e-6:
                return action
        return None

    # -- lifecycle -------------------------------------------------------
    def reset(self, point_world: tuple[float, float] | None = None, now: float = 0.0, *, lap: int | None = None) -> Progress:
        self.leg_pos, self.local_edge = 0, 0
        self.s = self.cross_track = self.best_effective_s = 0.0
        self.observed_arc = 0.0
        self.pending_event = None
        self.resolved.clear()
        saved_lap = self.lap if lap is None else int(lap)
        self.lap = saved_lap
        self.stalled_sec = 0.0
        self._progress_at = float(now)
        self._last_ts = None
        self._last_seq = None
        self._last_pose = point_world
        self._goal_leg_pos = -1
        self._goal_node_idx = 0
        self._goal_best_dist = None
        self.last_reason = "reset"
        if point_world is not None:
            # A new lap starts at the route start, never by nearest search across branches.
            self.cross_track = self._distance_to_leg_start(point_world)
            self._last_pose = point_world
        return self.progress

    def reset_lap(self, now: float, point_world: tuple[float, float] | None = None) -> Progress:
        return self.reset(point_world, now, lap=self.lap + 1)

    def _distance_to_leg_start(self, point_world: tuple[float, float]) -> float:
        a = self.plan.ordered_legs[0].points_world[0]
        return math.hypot(point_world[0] - a[0], point_world[1] - a[1])

    def resolve_action(self, action_id: str) -> None:
        self.resolved.add(action_id)
        if self.pending_event == action_id:
            self.pending_event = None
            for action in self.actions_by_leg[self.leg_pos]:
                if action.action_id not in self.resolved:
                    self.pending_event = action.action_id if action.arc_s <= self._leg_metrics_arc + 1e-6 else self.pending_event
                    break

    def advance_past_action(self, leg_index: int, sample_end: int) -> None:
        """Advance local_edge/s past a completed multi-sample hover cluster.

        Prevents stationary hover recording jitter (zero-length / micro edges) from trapping
        `_advance_edges_for_candidate` and causing the mount to orbit the climb spot.
        """
        leg = self._leg()
        if leg.index != leg_index or len(leg.points_world) < 2:
            return
        target_edge = max(0, min(len(leg.points_world) - 2, int(sample_end) - leg.start_waypoint_index))
        if target_edge <= self.local_edge:
            return
        metrics = self._metrics()
        target_arc = metrics.cumulative[target_edge]
        base = self._global_start()
        # Never skip past another unresolved barrier before target_arc.
        for action in self.actions_by_leg[self.leg_pos]:
            if action.action_id not in self.resolved and action.arc_s < target_arc - 1e-6:
                return
        self.local_edge = target_edge
        self.s = max(self.s, base + target_arc)
        self.observed_arc = max(self.observed_arc, target_arc)
        if self._last_pose is not None:
            _, _, cross, _ = self._project_on_edge(self._last_pose, leg, target_edge)
            self.cross_track = cross
        self._progress_at = self._last_ts
        self.stalled_sec = 0.0

    @property
    def _leg_metrics_arc(self) -> float:
        return max(0.0, self.s - self._global_start())

    @property
    def progress(self) -> Progress:
        return Progress(
            leg=self._leg().index, edge=self.local_edge, s=round(self.s, 4),
            cross_track=round(self.cross_track, 4), best_effective_s=round(self.best_effective_s, 4),
            pending_event=self.pending_event, lap=self.lap, stalled_sec=round(self.stalled_sec, 3),
            edge_progress=round(self.edge_progress, 4),
            global_edge=self._leg().start_waypoint_index + self.local_edge,
        )

    @property
    def global_edge(self) -> int:
        return self._leg().start_waypoint_index + self.local_edge

    @property
    def current_s(self) -> float:
        return self.s

    @property
    def leg_total_s(self) -> float:
        return self._global_start() + self._metrics().total

    @property
    def leg_remaining_s(self) -> float:
        return max(0.0, self.leg_total_s - self.s)

    @property
    def last_pose(self) -> tuple[float, float] | None:
        return self._last_pose

    def current_leg(self) -> RouteLeg:
        return self._leg()

    # -- update ----------------------------------------------------------
    def _advance_edges_for_candidate(self, point: tuple[float, float]) -> tuple[float, float, float]:
        """Return (candidate_global_s, cross_track, edge_progress) without skipping branches."""
        leg = self._leg()
        metrics = self._metrics()
        base = self._global_start()
        if len(leg.points_world) < 2:
            self.local_edge = 0
            a = leg.points_world[0]
            return base + metrics.total, math.hypot(point[0] - a[0], point[1] - a[1]), 0.0
        edge = min(self.local_edge, max(0, len(leg.points_world) - 2))
        along, clamped, cross, length = self._project_on_edge(point, leg, edge)
        # Advance only from the tail of the active edge through smooth adjacent edges within the same leg.
        while edge < len(leg.points_world) - 2:
            # Sub-metre noise around a hover can reverse the local tangent on
            # consecutive samples. Only advance adjacent vertices, never search branches.
            near = math.dist(point, leg.points_world[edge + 1]) <= .85
            if not near and along < length - self.edge_advance_tol:
                break
            # Sharp corners/reversals advance only at the current vertex; lookahead is what
            # truncates before a sharp turn.  Crossing branches elsewhere still cannot match
            # because the pose is not at the active edge's tail.
            next_along, next_clamped, next_cross, next_length = self._project_on_edge(point, leg, edge + 1)
            if not near and next_along < -self.edge_advance_tol:
                # A zero-length or sub-0.25m recording-jitter edge has an arbitrary tangent
                # direction and can trap local_edge forever when the mount is >0.85m away on
                # the forward corridor. Peek past consecutive micro-edges within a 1.5m cluster
                # (never crossing an unresolved barrier) to check the first real outgoing edge.
                if next_length <= 0.25:
                    probe = edge + 1
                    anchor_pt = leg.points_world[edge + 1]
                    jumped = False
                    while probe < len(leg.points_world) - 2:
                        probe_arc = metrics.cumulative[probe + 1]
                        if any(
                            a.action_id not in self.resolved
                            and metrics.cumulative[edge] - 1e-6 <= a.arc_s <= probe_arc + 1e-6
                            for a in self.actions_by_leg[self.leg_pos]
                        ):
                            break
                        if math.dist(anchor_pt, leg.points_world[probe + 1]) > 1.5:
                            break
                        pa, pc, px, pl = self._project_on_edge(point, leg, probe + 1)
                        if pl > 0.25:
                            if pa >= -self.edge_advance_tol and px <= cross + 0.5:
                                edge = probe + 1
                                self.local_edge = edge
                                along, clamped, cross, length = pa, pc, px, pl
                                jumped = True
                            break
                        probe += 1
                    if jumped:
                        continue
                break
            edge += 1
            self.local_edge = edge
            along, clamped, cross, length = next_along, next_clamped, next_cross, next_length
        # When the current leg is exhausted, allow crossing to the next leg's first edge if spatially continuous.
        if (self.allow_leg_transition and edge >= len(leg.points_world) - 2 and along >= length - self.edge_advance_tol
                and self.leg_pos < len(self.plan.ordered_legs) - 1):
            next_leg = self.plan.ordered_legs[self.leg_pos + 1]
            v1 = (leg.points_world[-1][0] - leg.points_world[-2][0], leg.points_world[-1][1] - leg.points_world[-2][1])
            v2 = (next_leg.points_world[1][0] - next_leg.points_world[0][0], next_leg.points_world[1][1] - next_leg.points_world[0][1])
            n1, n2 = math.hypot(*v1), math.hypot(*v2)
            cos_v = 1.0 if n1 < 1e-9 or n2 < 1e-9 else (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
            joint_gap = math.hypot(next_leg.points_world[0][0] - leg.points_world[-1][0],
                                   next_leg.points_world[0][1] - leg.points_world[-1][1])
            if cos_v >= self.smooth_cos and joint_gap <= 4.0:
                self.leg_pos += 1
                self.local_edge = 0
                leg = next_leg
                base = self._global_start()
                metrics = self._metrics()
                along, clamped, cross, length = self._project_on_edge(point, leg, 0)
        candidate = base + metrics.cumulative[min(edge, len(metrics.cumulative) - 1)] + clamped
        # Crossing the end of the leg contributes the full leg length, not a fractional edge.
        if self.local_edge >= len(leg.points_world) - 2 and along >= length:
            candidate = base + metrics.total
        return candidate, cross, clamped

    def update(self, point_world: tuple[float, float], now: float, *,
               requested_motion: bool = False, active: bool = True,
               frame_seq: int | None = None) -> Progress:
        now = float(now)
        if frame_seq is not None and self._last_seq is not None and frame_seq <= self._last_seq:
            self.last_reason = "duplicate_or_old_frame"
            return self.progress
        if self._last_ts is not None and now < self._last_ts:
            self.last_reason = "non_monotonic_time"
            return self.progress
        if frame_seq is not None:
            self._last_seq = frame_seq
        self._last_ts = now
        self._last_pose = point_world
        if not active:
            self._progress_at = now
            self.stalled_sec = 0.0
            self.last_reason = "waiting"
            return self.progress
        candidate, cross, edge_progress = self._advance_edges_for_candidate(point_world)
        candidate = min(candidate, self.total_s)
        self.observed_arc = candidate - self._global_start()
        # `s` is monotonic on the active lap, including repeated positions.
        new_s = max(self.s, candidate)
        # Pending action barriers are resolved only by their own acknowledgement.
        barrier = None
        if self.pending_event is not None:
            barrier = next((a for a in self.actions_by_leg[self.leg_pos] if a.action_id == self.pending_event), None)
            if barrier is None and self.pending_event in self.resolved:
                self.pending_event = None
        if barrier is None:
            barrier = self._first_barrier(self.leg_pos, self.s, new_s)
        if barrier is not None:
            barrier_global = self._global_start() + barrier.arc_s
            if new_s >= barrier_global - 1e-6:
                new_s = max(self.s, barrier_global)
                self.pending_event = barrier.action_id
                self.last_reason = "action_barrier"
            else:
                self.last_reason = "moving"
        else:
            self.last_reason = "moving"
        self.s = new_s
        self.cross_track = cross
        self.edge_progress = edge_progress
        effective = self.s - self.cross_track
        if effective > self.best_effective_s + self.progress_epsilon:
            self.best_effective_s = effective
            self._progress_at = now
        elif self._progress_at is None:
            self._progress_at = now
        vertical_pending = self.pending_event is not None
        if requested_motion and not vertical_pending:
            self.stalled_sec = max(0.0, now - (self._progress_at if self._progress_at is not None else now))
            if self.stalled_sec >= self.stall_sec:
                self.last_reason = "no_progress"
        else:
            self._progress_at = now
            self.stalled_sec = 0.0
        return self.progress

    def stalled(self) -> bool:
        return self.pending_event is None and self.stalled_sec >= self.stall_sec

    # -- target / completion ---------------------------------------------
    def lookahead_world(self, distance: float) -> tuple[float, float]:
        """Advance along the current leg only; clamp at sharp turns, leg end and pending barriers."""
        leg = self._leg()
        metrics = self._metrics()
        if len(leg.points_world) < 2:
            return leg.points_world[0]
        edge = min(self.local_edge, max(0, len(leg.points_world) - 2))
        arc = max(0.0, self.s - self._global_start())
        # The action barrier holds acknowledgement at the lift's start. Steering
        # must still follow the observed position, otherwise it aims behind us.
        if self.pending_event and any(a.action_id == self.pending_event and a.mode == "move"
                                      for a in self.actions_by_leg[self.leg_pos]):
            arc = max(arc, self.observed_arc)
        remaining_budget = max(0.0, float(distance))
        barrier_s = metrics.total
        for action in self.actions_by_leg[self.leg_pos]:
            if action.mode != "move" and action.action_id not in self.resolved and action.arc_s >= arc - 1e-6:
                barrier_s = min(barrier_s, action.arc_s)
                break
        target_arc = min(barrier_s, arc + remaining_budget)
        while edge < len(leg.points_world) - 2 and target_arc > metrics.cumulative[edge + 1] + 1e-9:
            lengths = metrics.cumulative
            shortest = min(lengths[edge+1] - lengths[edge], lengths[edge+2] - lengths[edge+1])
            if shortest > .35 and self._edge_cos(leg, edge, edge + 1) < self.smooth_cos:
                target_arc = min(target_arc, metrics.cumulative[edge + 1])
                break
            edge += 1
        e0 = metrics.cumulative[edge]
        e1 = metrics.cumulative[edge + 1]
        a, b = leg.points_world[edge], leg.points_world[edge + 1]
        if e1 - e0 < 1e-9:
            return a
        ratio = max(0.0, min(1.0, (target_arc - e0) / (e1 - e0)))
        return a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio

    def project_to_canvas(self, point_world: tuple[float, float]) -> tuple[float, float]:
        return self.tf.world_to_canvas(point_world[0], point_world[1])

    def canvas_to_world(self, point_canvas: tuple[float, float]) -> tuple[float, float]:
        return self.tf.canvas_to_world(point_canvas[0], point_canvas[1])

    def actions_for_leg(self) -> list[RouteAction]:
        return list(self.actions_by_leg[self.leg_pos])

    def pending_actions_for_current_leg(self) -> list[RouteAction]:
        return [a for a in self.actions_by_leg[self.leg_pos] if a.action_id not in self.resolved]

    def segment_complete(self, point_world: tuple[float, float], *, tail_tol: float = 0.8,
                         cross_tol: float = 1.5, stopped: bool = False, speed: float = 0.0,
                         stop_speed: float = 0.6) -> bool:
        leg = self._leg()
        metrics = self._metrics()
        if self.local_edge < len(leg.points_world) - 2:
            return False
        if self.pending_event is not None:
            return False
        if any(a.action_id not in self.resolved for a in self.actions_by_leg[self.leg_pos] if a.required):
            return False
        if len(leg.points_world) < 2:
            cross = math.hypot(point_world[0] - leg.points_world[0][0], point_world[1] - leg.points_world[0][1])
            along, length = 0.0, 0.0
        else:
            along, clamped, cross, length = self._project_on_edge(point_world, leg, self.local_edge)
        if length > 0 and along < length - tail_tol:
            return False
        if cross > cross_tol:
            return False
        if not stopped and speed > stop_speed:
            return False
        return self.leg_remaining_s <= tail_tol + 1e-6

    def rejoin(self, point_world: tuple[float, float], *, max_cross: float = 2.5,
               window_before: float = 6.0, window_after: float = 8.0,
               allow_leg_change: bool = False) -> tuple[int, int] | None:
        """Rejoin only on continuous edges near the current s; never jump to a distant branch."""
        base = self._global_start()
        candidates: list[tuple[float, int, float, float]] = []
        leg_positions = [self.leg_pos]
        if allow_leg_change:
            leg_positions = [i for i in range(len(self.plan.ordered_legs)) if abs(i - self.leg_pos) <= 1]
        for lp in leg_positions:
            leg = self.plan.ordered_legs[lp]
            base_l = self.leg_start_s[lp]
            for edge in range(len(leg.points_world) - 1):
                along, clamped, cross, length = self._project_on_edge(point_world, leg, edge)
                arc = base_l + self.metrics[lp].cumulative[edge] + clamped
                if cross > max_cross:
                    continue
                if not (self.s - window_before <= arc <= self.s + window_after):
                    continue
                # A local fix beyond an unexecuted action cannot prove the action happened.
                if any(a.action_id not in self.resolved and base_l + a.arc_s < arc - 1e-6
                       for a in self.actions_by_leg[lp]):
                    continue
                candidates.append((cross, edge, lp, arc))
        if not candidates:
            return None
        cross, edge, lp, arc = min(candidates, key=lambda item: (item[0], abs(item[3] - self.s)))
        # Do not guess between spatially overlapping, non-adjacent passes.
        if any(c <= cross + .4 and abs(s - arc) > 3. and (l != lp or abs(e - edge) > 1)
               for c, e, l, s in candidates):
            return None
        self.leg_pos = lp
        self.local_edge = edge
        arc = max(0.0, min(self.total_s, arc))
        # Rejoin may not jump over an unresolved altitude/action barrier.
        for action in self.actions_by_leg[lp]:
            if action.action_id in self.resolved:
                continue
            action_global = self.leg_start_s[lp] + action.arc_s
            if action_global <= arc + 1e-6:
                arc = action_global
                self.pending_event = action.action_id
                break
        self.s = arc
        self.observed_arc = arc - self.leg_start_s[lp]
        self.best_effective_s = max(0., arc - cross)
        self._last_pose = point_world
        self.cross_track = cross
        self._progress_at = self._last_ts
        self.stalled_sec = 0.0
        return lp, edge

    def rollback_to(
        self,
        leg_pos: int,
        edge: int,
        arc: float,
        point_world: tuple[float, float],
        now: float | None = None,
    ) -> list[str]:
        """Atomically rewind progress to an earlier verified point and unresolve subsequent actions."""
        lp = max(0, min(len(self.plan.ordered_legs) - 1, int(leg_pos)))
        leg = self.plan.ordered_legs[lp]
        edges = max(1, len(leg.points_world) - 1)
        ed = max(0, min(edges - 1, int(edge)))
        clamped_arc = max(self.leg_start_s[lp], min(self.leg_start_s[lp] + self.metrics[lp].total, float(arc)))
        local_arc = clamped_arc - self.leg_start_s[lp]
        rewound_ids: list[str] = []
        for action in self.actions_by_leg[lp]:
            if action.arc_s >= local_arc - 1e-6:
                if action.action_id in self.resolved:
                    self.resolved.discard(action.action_id)
                rewound_ids.append(action.action_id)
        for later_lp in range(lp + 1, len(self.actions_by_leg)):
            for action in self.actions_by_leg[later_lp]:
                if action.action_id in self.resolved:
                    self.resolved.discard(action.action_id)
                rewound_ids.append(action.action_id)
        self.leg_pos = lp
        self.local_edge = ed
        self.s = clamped_arc
        self.observed_arc = local_arc
        _, _, cross, _ = self._project_on_edge(point_world, leg, ed) if len(leg.points_world) >= 2 else (0.0, 0.0, 0.0, 0.0)
        self.cross_track = cross
        self.best_effective_s = max(0.0, clamped_arc - cross)
        self.pending_event = None
        self._last_pose = point_world
        self._progress_at = float(now) if now is not None else self._last_ts
        self.stalled_sec = 0.0
        self._goal_leg_pos = -1
        self._goal_node_idx = 0
        self._goal_best_dist = None
        self.last_reason = "rollback"
        return rewound_ids

    def rejoin_after_teleport(
        self,
        point_world: tuple[float, float],
        *,
        max_cross: float = 4.5,
        now: float | None = None,
    ) -> tuple[int, int, list[str]] | None:
        """Backward-only unambiguous rejoin after beacon teleport; prevents stranded progress."""
        candidates: list[tuple[float, int, int, float]] = []
        leg_positions = list(dict.fromkeys([self.leg_pos, 0]))
        for lp in leg_positions:
            leg = self.plan.ordered_legs[lp]
            base_l = self.leg_start_s[lp]
            for edge in range(len(leg.points_world) - 1):
                _, clamped, cross, _ = self._project_on_edge(point_world, leg, edge)
                arc = base_l + self.metrics[lp].cumulative[edge] + clamped
                if cross > max_cross:
                    continue
                # Never jump forward past current s + 6.0 or past unexecuted actions.
                if arc > self.s + 6.0:
                    continue
                if any(a.action_id not in self.resolved and base_l + a.arc_s < arc - 1e-6
                       for a in self.actions_by_leg[lp]):
                    continue
                candidates.append((cross, edge, lp, arc))
        if not candidates:
            return None
        cross, edge, lp, arc = min(candidates, key=lambda item: (item[0], abs(item[3] - self.s)))
        if any(c <= cross + 0.5 and abs(s - arc) > 3.5 and (l != lp or abs(e - edge) > 1)
               for c, e, l, s in candidates):
            return None
        rewound = self.rollback_to(lp, edge, arc, point_world, now=now)
        return lp, edge, rewound

    def set_global_edge(self, global_edge: int) -> None:
        last_pos = len(self.plan.ordered_legs) - 1
        for pos, leg in enumerate(self.plan.ordered_legs):
            if leg.start_waypoint_index <= global_edge <= leg.end_waypoint_index or pos == last_pos:
                edges = max(1, len(leg.points_world) - 1)
                self.leg_pos = pos
                self.local_edge = max(0, min(edges - 1, global_edge - leg.start_waypoint_index))
                local_arc = self.metrics[pos].cumulative[min(self.local_edge, len(self.metrics[pos].cumulative) - 1)]
                # Unresolve actions at/after the new edge so a fresh FlightController replays them cleanly,
                # instead of tripping missed_event_not_replayed after a segment escape teleport.
                for action in self.actions_by_leg[pos]:
                    if action.arc_s >= local_arc - 1e-6:
                        self.resolved.discard(action.action_id)
                for later_lp in range(pos + 1, len(self.actions_by_leg)):
                    for action in self.actions_by_leg[later_lp]:
                        self.resolved.discard(action.action_id)
                self.s = self.leg_start_s[pos] + local_arc
                self.observed_arc = local_arc
                self.best_effective_s = self.s
                self.cross_track = 0.0
                self.stalled_sec = 0.0
                self._progress_at = None
                self.pending_event = None
                self._goal_leg_pos = -1
                self._goal_node_idx = 0
                self._goal_best_dist = None
                return

    # -- Goal-directed target-node navigation (for shiny clear routes) ----
    @property
    def goal_node_index(self) -> int:
        leg = self._leg()
        if not leg.points_world:
            return 0
        if self._goal_leg_pos != self.leg_pos:
            return min(len(leg.points_world) - 1, max(0, self.local_edge + 1))
        return max(0, min(len(leg.points_world) - 1, self._goal_node_idx))

    @property
    def is_final_goal_node(self) -> bool:
        leg = self._leg()
        if not leg.points_world:
            return True
        return self.goal_node_index >= len(leg.points_world) - 1

    def current_goal_world(self) -> tuple[float, float]:
        leg = self._leg()
        if not leg.points_world:
            return (0.0, 0.0)
        return leg.points_world[self.goal_node_index]

    def _sync_goal_geometry(self, point_world: tuple[float, float], *, end_arrival_radius: float = 2.2) -> float:
        leg = self._leg()
        pts = leg.points_world
        n = len(pts)
        if n == 0:
            return 0.0
        idx = max(0, min(n - 1, self._goal_node_idx))
        self._goal_node_idx = idx
        target = pts[idx]
        dist_to_goal = math.hypot(point_world[0] - target[0], point_world[1] - target[1])
        self.local_edge = max(0, min(max(0, n - 2), idx - 1 if idx > 0 else 0))
        metrics = self._metrics()
        base = self._global_start()
        node_arc = metrics.cumulative[min(idx, len(metrics.cumulative) - 1)]
        if idx >= n - 1 and dist_to_goal <= end_arrival_radius:
            cand_s = base + metrics.total
        else:
            cand_s = base + max(0.0, node_arc - dist_to_goal)
        self.s = max(self.s, min(base + metrics.total, cand_s))
        self.observed_arc = max(self.observed_arc, self.s - base)
        self.cross_track = dist_to_goal
        return dist_to_goal

    def snap_goal_node(
        self,
        point_world: tuple[float, float],
        *,
        now: float | None = None,
        arrival_radius: float = 4.0,
        from_start: bool = False,
    ) -> int:
        """Pick the best forward target node in the current leg from an arbitrary post-combat pose."""
        leg = self._leg()
        pts = leg.points_world
        n = len(pts)
        if n == 0:
            self._goal_leg_pos = self.leg_pos
            self._goal_node_idx = 0
            self._goal_best_dist = 0.0
            return 0
        start_k = 0 if (from_start or self._goal_leg_pos != self.leg_pos) else max(0, min(self._goal_node_idx, n - 1))
        best_k = min(
            range(start_k, n),
            key=lambda k: math.hypot(point_world[0] - pts[k][0], point_world[1] - pts[k][1]),
        )
        while best_k < n - 1:
            cur = pts[best_k]
            nxt = pts[best_k + 1]
            d_cur = math.hypot(point_world[0] - cur[0], point_world[1] - cur[1])
            if d_cur <= arrival_radius:
                best_k += 1
                continue
            # If we are already past `cur` along the vector `cur -> nxt` and not getting much farther
            # from `nxt`, advance to `nxt` so the character never backtracks to old footprints.
            vx, vy = nxt[0] - cur[0], nxt[1] - cur[1]
            if vx * vx + vy * vy > 1e-6:
                dot = (cur[0] - point_world[0]) * vx + (cur[1] - point_world[1]) * vy
                d_nxt = math.hypot(point_world[0] - nxt[0], point_world[1] - nxt[1])
                if dot < 0.0 and d_nxt <= d_cur + 2.0:
                    best_k += 1
                    continue
            break
        self._goal_leg_pos = self.leg_pos
        self._goal_node_idx = best_k
        dist_to_goal = self._sync_goal_geometry(point_world)
        self._goal_best_dist = dist_to_goal
        self._last_pose = point_world
        self._progress_at = float(now) if now is not None else self._last_ts
        self.stalled_sec = 0.0
        self.last_reason = "goal_snap"
        return best_k

    def advance_goal_node(self, point_world: tuple[float, float], *, now: float | None = None) -> bool:
        """Skip a blocked intermediate target node and head directly toward the next node in this leg."""
        leg = self._leg()
        n = len(leg.points_world)
        if n == 0:
            return False
        if self._goal_leg_pos != self.leg_pos:
            self.snap_goal_node(point_world, now=now, from_start=True)
        if self._goal_node_idx >= n - 1:
            return False
        self._goal_node_idx += 1
        dist_to_goal = self._sync_goal_geometry(point_world)
        self._goal_best_dist = dist_to_goal
        self._last_pose = point_world
        self._progress_at = float(now) if now is not None else self._last_ts
        self.stalled_sec = 0.0
        self.last_reason = "goal_skip_node"
        return True

    def update_goal_node(
        self,
        point_world: tuple[float, float],
        now: float,
        *,
        requested_motion: bool = True,
        active: bool = True,
        frame_seq: int | None = None,
        arrival_radius: float = 4.0,
        end_arrival_radius: float = 2.2,
    ) -> Progress:
        """Advance sequentially through target nodes using straight-line distance progress."""
        now = float(now)
        if frame_seq is not None and self._last_seq is not None and frame_seq <= self._last_seq:
            self.last_reason = "duplicate_or_old_frame"
            return self.progress
        if self._last_ts is not None and now < self._last_ts:
            self.last_reason = "non_monotonic_time"
            return self.progress
        if frame_seq is not None:
            self._last_seq = frame_seq
        self._last_ts = now
        self._last_pose = point_world
        if not active:
            self._progress_at = now
            self.stalled_sec = 0.0
            self.last_reason = "waiting"
            return self.progress
        if self._goal_leg_pos != self.leg_pos:
            self.snap_goal_node(point_world, now=now, arrival_radius=arrival_radius, from_start=True)
        leg = self._leg()
        pts = leg.points_world
        n = len(pts)
        advanced = False
        while self._goal_node_idx < n - 1:
            cur = pts[self._goal_node_idx]
            nxt = pts[self._goal_node_idx + 1]
            d_cur = math.hypot(point_world[0] - cur[0], point_world[1] - cur[1])
            d_nxt = math.hypot(point_world[0] - nxt[0], point_world[1] - nxt[1])
            if d_cur <= arrival_radius or (d_nxt + 1.5 < d_cur):
                self._goal_node_idx += 1
                advanced = True
                continue
            break
        dist_to_goal = self._sync_goal_geometry(point_world, end_arrival_radius=end_arrival_radius)
        if advanced or self._goal_best_dist is None or dist_to_goal <= self._goal_best_dist - self.progress_epsilon:
            self._goal_best_dist = dist_to_goal
            self._progress_at = now
            self.best_effective_s = max(self.best_effective_s, self.s)
        elif self._progress_at is None:
            self._progress_at = now
        if requested_motion:
            self.stalled_sec = max(0.0, now - self._progress_at)
            self.last_reason = "no_progress" if self.stalled_sec >= self.stall_sec else "goal_moving"
        else:
            self._progress_at = now
            self.stalled_sec = 0.0
            self.last_reason = "waiting"
        return self.progress

    def can_rejoin_after_teleport(self, point_world: tuple[float, float], spawn_world: tuple[float, float],
                                  tolerance: float = 3.0) -> bool:
        return math.hypot(point_world[0] - spawn_world[0], point_world[1] - spawn_world[1]) <= tolerance
