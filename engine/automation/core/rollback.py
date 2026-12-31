"""Closed-loop breadcrumb rollback controller for safe flight/ground recovery.

Maintains a ring buffer of verified free-motion poses (low cross-track, positive
speed, unstalled) and executes bounded, camera-relative retracing back to a
recent clear breadcrumb before escalating to blind climbs or teleportation.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from typing import Any

from .contracts import wrap_deg

_STRAFE_DIRS: tuple[tuple[str, ...], ...] = (
    ("W",),
    ("W", "D"),
    ("D",),
    ("S", "D"),
    ("S",),
    ("S", "A"),
    ("A",),
    ("W", "A"),
)


@dataclass(frozen=True)
class Breadcrumb:
    world: tuple[float, float]
    s: float
    leg_pos: int
    local_edge: int
    ts: float


@dataclass(frozen=True)
class RollbackCommand:
    active: bool
    keys: tuple[str, ...] = ()
    status: str = "idle"  # "idle" | "retracing" | "arrived" | "aborted"
    target: Breadcrumb | None = None
    distance: float = 0.0
    reason: str = ""


class RouteRollbackController:
    """Tracks verified free-flight breadcrumbs and drives bounded rollback."""

    def __init__(
        self,
        *,
        max_crumbs: int = 64,
        crumb_spacing: float = 1.5,
        min_backtrack: float = 4.0,
        max_backtrack: float = 10.0,
        arrive_radius: float = 2.2,
        diverge_limit: float = 1.8,
        timeout_sec: float = 2.2,
        cooldown_sec: float = 4.0,
        max_attempts_per_edge: int = 2,
    ):
        self.crumbs: deque[Breadcrumb] = deque(maxlen=max(8, int(max_crumbs)))
        self.crumb_spacing = float(crumb_spacing)
        self.min_backtrack = float(min_backtrack)
        self.max_backtrack = float(max_backtrack)
        self.arrive_radius = float(arrive_radius)
        self.diverge_limit = float(diverge_limit)
        self.timeout_sec = float(timeout_sec)
        self.cooldown_sec = float(cooldown_sec)
        self.max_attempts_per_edge = int(max_attempts_per_edge)

        self.target: Breadcrumb | None = None
        self._best_dist: float = float("inf")
        self._deadline: float = 0.0
        self._cooldown_until: float = float("-inf")
        self._attempts_by_edge: dict[tuple[int, int], int] = {}
        self._ref_camera: float | None = None
        self.total_rollbacks: int = 0
        self.successful_rollbacks: int = 0

    @property
    def active(self) -> bool:
        return self.target is not None

    def reset(self, *, keep_history: bool = False) -> None:
        self.target = None
        self._best_dist = float("inf")
        self._deadline = 0.0
        self._ref_camera = None
        if not keep_history:
            self.crumbs.clear()
            self._attempts_by_edge.clear()
            self._cooldown_until = float("-inf")

    def record(
        self,
        world: tuple[float, float],
        *,
        s: float,
        leg_pos: int,
        local_edge: int,
        cross_track: float,
        speed: float,
        stalled_sec: float,
        now: float,
        pending_event: str | None = None,
    ) -> bool:
        """Record a breadcrumb only when moving freely and accurately on-route."""
        if self.target is not None or pending_event is not None:
            return False
        if cross_track > 2.5 or speed < 1.2 or stalled_sec > 0.45:
            return False
        if self.crumbs:
            last = self.crumbs[-1]
            if last.leg_pos != leg_pos:
                self.crumbs.clear()
            elif math.dist(last.world, world) < self.crumb_spacing:
                return False
        self.crumbs.append(Breadcrumb(world, float(s), int(leg_pos), int(local_edge), float(now)))
        return True

    def can_start(self, *, leg_pos: int, local_edge: int, now: float) -> bool:
        if self.target is not None or now < self._cooldown_until:
            return False
        key = (int(leg_pos), int(local_edge))
        if self._attempts_by_edge.get(key, 0) >= self.max_attempts_per_edge:
            return False
        return self._pick_target(leg_pos, now) is not None

    def _pick_target(self, leg_pos: int, now: float, current_s: float | None = None) -> Breadcrumb | None:
        same_leg = [c for c in self.crumbs if c.leg_pos == leg_pos]
        if not same_leg:
            return None
        ref_s = same_leg[-1].s if current_s is None else float(current_s)
        # Prefer a breadcrumb between min_backtrack and max_backtrack units behind ref_s.
        candidates = [c for c in same_leg if self.min_backtrack <= (ref_s - c.s) <= self.max_backtrack]
        if candidates:
            # Pick the one closest to the middle of the backtrack window.
            ideal = ref_s - 0.5 * (self.min_backtrack + self.max_backtrack)
            return min(candidates, key=lambda c: abs(c.s - ideal))
        # Fallback: oldest breadcrumb on this leg if it is at least 2.0 units behind.
        older = [c for c in same_leg if ref_s - c.s >= 2.0]
        if older:
            return older[-1]
        return None

    def begin(
        self,
        world: tuple[float, float],
        *,
        leg_pos: int,
        local_edge: int,
        current_s: float,
        camera_deg: float | None,
        now: float,
    ) -> RollbackCommand:
        if self.target is not None:
            return RollbackCommand(True, status="retracing", target=self.target)
        if now < self._cooldown_until:
            return RollbackCommand(False, status="idle", reason="cooldown")
        key = (int(leg_pos), int(local_edge))
        if self._attempts_by_edge.get(key, 0) >= self.max_attempts_per_edge:
            return RollbackCommand(False, status="idle", reason="edge_attempts_exhausted")
        target = self._pick_target(leg_pos, now, current_s=current_s)
        if target is None:
            return RollbackCommand(False, status="idle", reason="no_breadcrumb")
        self.target = target
        self._best_dist = math.dist(world, target.world)
        self._deadline = float(now) + self.timeout_sec
        self._ref_camera = float(camera_deg) if camera_deg is not None else None
        self._attempts_by_edge[key] = self._attempts_by_edge.get(key, 0) + 1
        self.total_rollbacks += 1
        return RollbackCommand(True, status="retracing", target=target, distance=round(self._best_dist, 2), reason="started")

    def tick(
        self,
        world: tuple[float, float],
        *,
        bearing_fn: Any,
        heading_deg: float | None,
        camera_deg: float | None,
        camera_quality: float,
        now: float,
    ) -> RollbackCommand:
        if self.target is None:
            return RollbackCommand(False, status="idle")
        target = self.target
        dist = math.dist(world, target.world)
        if dist <= self.arrive_radius:
            self.target = None
            self._cooldown_until = float(now) + self.cooldown_sec
            self.successful_rollbacks += 1
            # Prune breadcrumbs beyond the arrived target so future rollbacks keep going back if needed.
            while self.crumbs and self.crumbs[-1].leg_pos == target.leg_pos and self.crumbs[-1].s > target.s + 0.1:
                self.crumbs.pop()
            return RollbackCommand(False, status="arrived", target=target, distance=round(dist, 2), reason="breadcrumb_reached")
        if dist > self._best_dist + self.diverge_limit:
            self.target = None
            self._cooldown_until = float(now) + self.cooldown_sec
            return RollbackCommand(False, status="aborted", target=target, distance=round(dist, 2), reason="diverging")
        if now >= self._deadline:
            self.target = None
            self._cooldown_until = float(now) + self.cooldown_sec
            return RollbackCommand(False, status="aborted", target=target, distance=round(dist, 2), reason="timeout")
        self._best_dist = min(self._best_dist, dist)

        ref_cam = self._ref_camera
        if camera_deg is not None and camera_quality >= 0.25:
            if ref_cam is None or abs(wrap_deg(float(camera_deg) - ref_cam)) < 30.0:
                ref_cam = float(camera_deg)
                self._ref_camera = ref_cam
        if ref_cam is None:
            ref_cam = float(heading_deg) if heading_deg is not None else 0.0
        target_bearing = float(bearing_fn(world, target.world))
        relative = wrap_deg(target_bearing - ref_cam)
        sector = int(round(relative / 45.0)) % 8
        keys = _STRAFE_DIRS[sector]
        return RollbackCommand(True, keys=keys, status="retracing", target=target, distance=round(dist, 2), reason="retracing")
