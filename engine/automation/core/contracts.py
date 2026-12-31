"""Shared typed contracts for the ROUND-005 exploration pipeline.

Lengths in the control layer are **world units** unless a field explicitly ends
with ``_canvas``.  The 8192 canvas is the UI/storage coordinate space.  Map
metadata (scale, offset, rotation) is the single conversion authority.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

CANVAS = 8192.0
CANVAS_CENTER = CANVAS / 2.0


@dataclass(frozen=True)
class MapTransform:
    """Affine world<->canvas projection using metadata values (rotation CCW deg)."""

    region: str
    span_world: float
    offset: tuple[float, float] = (0.0, 0.0)
    rotation_deg: float = 0.0
    canvas: float = CANVAS

    @property
    def scale(self) -> float:
        return self.canvas / max(1e-9, self.span_world)

    def world_to_canvas(self, wx: float, wz: float) -> tuple[float, float]:
        theta = math.radians(self.rotation_deg)
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        dx, dz = float(wx) - self.offset[0], float(wz) - self.offset[1]
        px = CANVAS_CENTER + self.scale * (cos_t * dx + sin_t * dz)
        py = CANVAS_CENTER - self.scale * (cos_t * dz - sin_t * dx)
        return px, py

    def canvas_to_world(self, px: float, py: float) -> tuple[float, float]:
        theta = math.radians(self.rotation_deg)
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        ux = (float(px) - CANVAS_CENTER) / self.scale
        uy = -(float(py) - CANVAS_CENTER) / self.scale
        dx = cos_t * ux - sin_t * uy
        dz = sin_t * ux + cos_t * uy
        return dx + self.offset[0], dz + self.offset[1]

    def world_vector_to_canvas(self, dx: float, dz: float) -> tuple[float, float]:
        theta = math.radians(self.rotation_deg)
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        return self.scale * (cos_t * dx + sin_t * dz), -self.scale * (cos_t * dz - sin_t * dx)

    def bearing_deg(self, origin: tuple[float, float], target: tuple[float, float]) -> float:
        """Canvas bearing: east 0 deg, clockwise (south 90, north 270)."""
        dx, dy = self.world_vector_to_canvas(target[0] - origin[0], target[1] - origin[1])
        return math.degrees(math.atan2(dy, dx)) % 360.0


MAP_TRANSFORMS: dict[str, MapTransform] = {
    "xysg": MapTransform("xysg", 2100.0, (11.0, -44.0), 0.0),
    "fls": MapTransform("fls", 2500.0, (600.0, 600.0), 0.0),
    "xll": MapTransform("xll", 2100.0, (0.0, 0.0), 0.0),
}


def map_transform(region: str) -> MapTransform:
    return MAP_TRANSFORMS.get(str(region), MapTransform(str(region), 2100.0))


def wrap_deg(angle: float) -> float:
    """Shortest signed angle in [-180, 180)."""
    return (float(angle) + 180.0) % 360.0 - 180.0


@dataclass(frozen=True)
class FrameRef:
    seq: int
    captured_monotonic: float
    client_size: tuple[int, int]
    source_id: str


@dataclass(frozen=True)
class Anchor:
    region: str
    local_id: str
    source_id: str = ""
    category: str = "transfer_node"
    icon_xy: tuple[float, float] = (0.0, 0.0)  # world units
    spawn_xy: tuple[float, float] = (0.0, 0.0)  # world units
    scene_id: str | None = None
    name: str = ""


@dataclass(frozen=True)
class Observation:
    frame: FrameRef | None
    region: str = ""
    pose: tuple[float, float] | None = None
    pose_quality: float = 0.0
    body_deg: float | None = None
    camera_deg: float | None = None
    course_deg: float | None = None
    hud: dict[str, Any] = field(default_factory=dict)
    loading: bool = False
    mount_state: str = "unknown"
    lock_state: str = "unknown"
    target_name: str | None = None
    boss_hp: float | None = None
    shiny: bool = False
    ts: float = 0.0


@dataclass(frozen=True)
class RouteAction:
    action_id: str
    kind: str
    direction: str  # "up", "down", "none"
    duration: float
    leg: int
    sample_start: int
    sample_end: int
    arc_s: float
    mode: str = "hover"  # "hover" or "move"
    key: str = ""
    scene_id: str | None = None
    required: bool = True
    verify: str = "scene"
    original_indices: tuple[int, ...] = ()
    end_scene: str | None = None


@dataclass(frozen=True)
class RouteLeg:
    index: int
    mode: str
    action: str
    points_canvas: tuple[tuple[float, float], ...]
    points_world: tuple[tuple[float, float], ...]
    scan_dirs: int = 4
    timeout_sec: float = 120.0
    start_waypoint_index: int = 0
    end_waypoint_index: int = 1


@dataclass(frozen=True)
class RoutePlan:
    route_id: str
    region: str
    anchor: Anchor | None
    ordered_legs: tuple[RouteLeg, ...]
    events: tuple[RouteAction, ...]
    sites: tuple[dict[str, Any], ...] = ()
    version: str = "1"
    source: str = ""
    loop: bool = False
    is_v2: bool = False
    total_world_length: float = 0.0


@dataclass(frozen=True)
class Progress:
    leg: int = 0
    edge: int = 0
    s: float = 0.0
    cross_track: float = 0.0
    best_effective_s: float = 0.0
    pending_event: str | None = None
    lap: int = 0
    stalled_sec: float = 0.0
    edge_progress: float = 0.0
    global_edge: int = 0


@dataclass(frozen=True)
class MotionIntent:
    source_seq: int
    expires_at: float
    held_keys: tuple[str, ...]
    dx: int
    dy: int
    reason: str
    priority: int = 0
    source: str = "move"
    forward: bool = False
    brake: bool = False


@dataclass(frozen=True)
class Evidence:
    session_id: str
    attempt: int
    seq: int
    state: str
    event: str
    observation: dict[str, Any]
    decision: dict[str, Any]
    outcome: str
    ts: float = 0.0
    algorithm: str = "round005-v2"
