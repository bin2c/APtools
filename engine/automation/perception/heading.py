"""Read-only heading evidence: minimap arrow, camera fan and measured course."""

from __future__ import annotations

from dataclasses import dataclass
import math
from functools import lru_cache
from typing import Any, Callable

import cv2
import numpy as np

from ..core.contracts import map_transform, wrap_deg


def normalize_deg(value: float | None) -> float | None:
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return v % 360.0


def north_to_canvas(deg_north: float | None) -> float | None:
    """Convert a north=0 clockwise heading to AP canvas east=0 clockwise."""
    value = normalize_deg(deg_north)
    return None if value is None else (value - 90.0) % 360.0


@lru_cache(maxsize=4)
def _fan_samples(height: int, width: int):
    # TerrainTracker produces a padded crop whose origin is not the circle centre.
    if (height, width) == (290, 310):
        cx, cy, scale = 153.5, 144., 123. / 92.
    else:
        cx, cy, scale = (width - 1) / 2, (height - 1) / 2, min(height, width) / 137.
    theta = np.deg2rad(np.arange(360, dtype=np.float32)[:, None])
    rays = np.exp(1j * theta)
    radius = np.arange(14, 53, dtype=np.float32)
    # Two taps on opposite sides of each radial line. Canvas angles increase clockwise.
    offsets = (radius + np.array([-2j, 2j])[:, None, None]) * rays * scale
    return (np.float32(cx + offsets.real).reshape(720, -1),
            np.float32(cy + offsets.imag).reshape(720, -1))


def detect_camera_fan(minimap_crop: np.ndarray | None) -> tuple[float | None, float, bool]:
    """Match paired light transitions at the sides of the 98 degree camera cone."""
    if minimap_crop is None or not minimap_crop.size or min(minimap_crop.shape[:2]) < 48:
        return None, 0., False
    gray = cv2.cvtColor(minimap_crop, cv2.COLOR_BGR2GRAY)
    sample = cv2.remap(gray, *_fan_samples(*gray.shape), cv2.INTER_LINEAR).reshape(2, 360, -1)
    contrast = np.median(sample[1].astype(np.int16) - sample[0], axis=1)
    # A bright terrain patch cannot compensate for a missing second edge.
    score = np.minimum(np.roll(contrast, 49), -np.roll(contrast, -49))
    peak = int(score.argmax())
    margin = float(score[peak] - np.roll(score, -peak)[13:-12].max())
    if score[peak] < 8 or margin < 4:
        return None, 0., False
    return float(peak), round(min(1., float(score[peak]) / 20., margin / 10.), 3), True


def camera_from_frame(frame: Any, locator: Any) -> tuple[float | None, float, bool]:
    """Measure the camera fan from a supplied frame using the locator's minimap geometry."""
    image = getattr(frame, "image", None)
    tracker = getattr(locator, "tracker", None)
    if image is None or tracker is None or not hasattr(tracker, "minimap"):
        return None, 0.0, False
    try:
        crop = tracker.minimap(image, getattr(locator, "circle", None))
        return detect_camera_fan(crop)
    except Exception:
        return None, 0.0, False


@dataclass(frozen=True)
class HeadingEstimate:
    heading_deg: float | None
    source: str
    confidence: float
    body_deg: float | None = None
    camera_deg: float | None = None
    course_deg: float | None = None
    conflict: bool = False
    reason: str = ""
    motion_deg: float | None = None


class HeadingEstimator:
    """Fuses arrow body, camera fan, and measured displacement without forcing a guess."""

    def __init__(self, region: str = "xysg", *, transform: Any | None = None):
        self.transform = transform or map_transform(region)
        self._prev_point: tuple[float, float] | None = None
        self._prev_ts: float | None = None
        self._course: float | None = None
        self._course_ts: float | None = None
        self._last_seq: int | None = None
        self._last_ts: float | None = None
        self._last_valid_ts: float | None = None
        self._jump_streak = 0
        self._camera_glitch_streak = 0
        self.last: HeadingEstimate | None = None
        self.history: list[dict[str, Any]] = []

    def reset(self, reason: str = "reset") -> None:
        self._prev_point = None
        self._prev_ts = None
        self._course = None
        self._course_ts = None
        self._last_valid_ts = None
        self._jump_streak = 0
        self._camera_glitch_streak = 0
        self.last = None
        self.history.append({"event": "reset", "reason": reason, "ts": self._last_ts})

    def _course_from_motion(self, point: tuple[float, float], ts: float) -> float | None:
        if self._prev_point is None or self._prev_ts is None:
            return None
        dt = ts - self._prev_ts
        if dt < 0.23 or dt > 0.65:
            return None
        dx = point[0] - self._prev_point[0]
        dz = point[1] - self._prev_point[1]
        dist = math.hypot(dx, dz)
        if dist < 0.55:
            return None
        # Ignore implausible teleports in a single measurement.
        if dist / dt > 80.0:
            return None
        return self.transform.bearing_deg(self._prev_point, point)

    def update(self, seq: int, ts: float, *, body_deg: float | None = None,
               camera_deg: float | None = None, camera_quality: float = 0.0,
               camera_edges_supported: bool = False, point_world: tuple[float, float] | None = None,
               pose_quality: float = 1.0) -> HeadingEstimate:
        ts = float(ts)
        if self._last_seq is not None and seq <= self._last_seq:
            return self.last or HeadingEstimate(None, "duplicate", 0.0, reason="duplicate_frame")
        if self._last_ts is not None and ts < self._last_ts:
            return self.last or HeadingEstimate(None, "non_monotonic", 0.0, reason="non_monotonic_time")
        self._last_seq = seq
        self._last_ts = ts
        body = normalize_deg(body_deg)
        camera = normalize_deg(camera_deg)
        camera_valid = camera is not None and camera_quality >= 0.25 and (camera_edges_supported or camera_quality >= 0.5)
        course = None
        if point_world is not None and pose_quality >= 0.35:
            course = self._course_from_motion(point_world, ts)
            if course is not None:
                self._course = course
                self._course_ts = ts
        elif self._course is not None and self._course_ts is not None and ts - self._course_ts > 0.8:
            self._course = None
        if course is None and self._course is not None and self._course_ts is not None and ts - self._course_ts <= 0.6:
            course = self._course
        # Keep a baseline long enough to measure translation at 30/60 FPS.
        if point_world is not None and pose_quality >= 0.35 and (
            self._prev_ts is None or ts - self._prev_ts >= 0.23
        ):
            self._prev_point = point_world
            self._prev_ts = ts
        moving = course is not None
        conflict = False
        reason = ""
        heading: float | None = None
        source = "none"
        confidence = 0.0
        if camera_valid and camera_edges_supported:
            # Mouse yaw controls the view. The avatar and velocity can lag behind in flight.
            heading, source, confidence = camera, "camera", camera_quality
            conflict = body is not None and abs(wrap_deg(camera - body)) > 50.
            if conflict:
                reason = "camera_body_conflict"
        elif moving and body is not None:
            diff = abs(wrap_deg(body - course))
            if diff <= 40.0:
                heading, source, confidence = self._circular_average(body, course), "body+course", 0.9
            else:
                heading, source, confidence, conflict = course, "course", 0.78, True
                reason = "body_course_conflict"
        elif moving:
            heading, source, confidence = course, "course", 0.72
        elif camera_valid and body is not None:
            diff = abs(wrap_deg(camera - body))
            if diff <= 50.0:
                heading, source, confidence = self._circular_average(camera, body), "camera+body", 0.85
                if camera_edges_supported:
                    confidence = 0.92
            else:
                heading, source, confidence, conflict = camera, "camera", 0.62, True
                reason = "camera_body_conflict"
        elif camera_valid:
            heading, source, confidence = camera, "camera", 0.65 if camera_edges_supported else 0.5
        elif body is not None:
            heading, source, confidence = body, "body_stationary", min(0.45, max(0.25, pose_quality * 0.4))
            reason = "camera_unavailable"
        else:
            heading, source, confidence, reason = None, "unknown", 0.0, "no_heading_evidence"
        # Anti-glitch guard: reject single/double-frame >95 deg jumps when the heading source flips
        # (e.g. camera 285 deg <-> course 45 deg), while accepting real turns after 3 consistent frames.
        if (
            heading is not None
            and self.last is not None
            and self.last.heading_deg is not None
            and self._last_valid_ts is not None
            and (ts - self._last_valid_ts) <= 0.45
            and source != self.last.source
            and abs(wrap_deg(heading - self.last.heading_deg)) > 95.0
        ):
            self._jump_streak += 1
            if self._jump_streak < 3:
                heading = self.last.heading_deg
                source = self.last.source
                confidence = min(confidence, self.last.confidence)
                conflict = True
                reason = "heading_jump_rejected"
            else:
                self._jump_streak = 0
        elif (
            heading is not None
            and self.last is not None
            and self.last.heading_deg is not None
            and self._last_valid_ts is not None
            and (ts - self._last_valid_ts) <= 0.15
            and source == "camera"
            and self.last.source == "camera"
            and abs(wrap_deg(heading - self.last.heading_deg)) > 110.0
        ):
            # Reject single-frame >110° camera-fan spikes over bright minimap terrain/icons
            # (e.g. 环影猴 edge 69 jumping 203°->359° in 1 frame and slamming flight brakes).
            self._camera_glitch_streak += 1
            if self._camera_glitch_streak < 2:
                heading = self.last.heading_deg
                confidence = min(confidence, self.last.confidence)
                conflict = True
                reason = "camera_spike_rejected"
            else:
                self._camera_glitch_streak = 0
        elif heading is not None:
            self._jump_streak = 0
            self._camera_glitch_streak = 0
        if heading is not None:
            self._last_valid_ts = ts
        estimate = HeadingEstimate(
            heading_deg=None if heading is None else round(heading, 3), source=source,
            confidence=round(confidence, 3), body_deg=body, camera_deg=camera, course_deg=course,
            conflict=conflict, reason=reason, motion_deg=course,
        )
        self.last = estimate
        if conflict or heading is None:
            self.history.append({"event": "conflict" if conflict else "unknown", "seq": seq, "ts": ts,
                                 "reason": reason, "body": body, "camera": camera, "course": course})
            self.history = self.history[-200:]
        return estimate

    @staticmethod
    def _circular_average(a: float, b: float) -> float:
        rad_a, rad_b = math.radians(a), math.radians(b)
        return math.degrees(math.atan2(math.sin(rad_a) + math.sin(rad_b),
                                       math.cos(rad_a) + math.cos(rad_b))) % 360.0
