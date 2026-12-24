"""In-game segmented route recorder (Route V2) sharing the unified frame bus.

The recorder never captures frames itself: its sampler thread only consumes
frames already produced by``CaptureHub`` and locates them with ``LocatorService``.
Recorded samples are thinned by distance (default >= 50 map units) and corner
detection, while the exact stopped endpoint is always preserved.
"""

from __future__ import annotations

import base64
import copy
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import threading
import time
from typing import Any, Callable

try:
    import cv2
    import numpy as np
except Exception:  # pragma: no cover - optional in minimal test environments
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

from .config_schema import default_store
from .navigator import ALTITUDE_KINDS, ACTIONS, CANVAS, MODES, Route, Waypoint

ROOT = Path(__file__).resolve().parents[3]


def encode_masked_scene(frame: Any, *, size: tuple[int, int] = (480, 270), jpeg_quality: int = 85) -> str | None:
    """Create a resolution-independent masked grayscale JPEG (base64) for flight height checks.

    Masks out HUD edges (top/bottom/left/right) and the center player/mount box using
    normalized ratios so it works identically at 1080p, 2K, 4K, and windowed sizes.
    """
    if frame is None or cv2 is None or np is None:
        return None
    try:
        img = np.asarray(frame)
        if img.ndim < 2 or img.size == 0:
            return None
        bgr = img[:, :, :3] if img.ndim == 3 and img.shape[2] >= 3 else img
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
        w, h = int(size[0]), int(size[1])
        scene = cv2.resize(gray, (w, h), interpolation=cv2.INTER_AREA)
        # Normalized HUD / player masks matching OK-AP's 480x270 geometry.
        scene[: int(round(h * 0.163)), :] = 0          # top bar / boss HP / banner
        scene[int(round(h * 0.859)) :, :] = 0          # bottom skill bar / chat / UID
        scene[:, : int(round(w * 0.177))] = 0          # left quests / notifications
        scene[:, int(round(w * 0.854)) :] = 0          # right minimap / party portraits
        scene[int(round(h * 0.389)) :, int(round(w * 0.381)) : int(round(w * 0.619))] = 0  # player + mount
        ok, buf = cv2.imencode(".jpg", scene, [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)])
        if not ok:
            return None
        return base64.b64encode(buf.tobytes()).decode("ascii")
    except Exception:
        return None


@dataclass
class RecorderSample:
    x: float
    y: float
    heading: float | None = None
    region: str | None = None


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _turn_angle_deg(prev: tuple[float, float], cur: tuple[float, float], nxt: tuple[float, float]) -> float:
    v1 = (cur[0] - prev[0], cur[1] - prev[1])
    v2 = (nxt[0] - cur[0], nxt[1] - cur[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 <= 1e-9 or n2 <= 1e-9:
        return 0.0
    cos_v = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    return math.degrees(math.acos(cos_v))


def simplify_waypoints(
    points: list[tuple[float, float]] | list[Waypoint],
    *,
    min_distance: float = 50.0,
    corner_angle_deg: float = 25.0,
    corner_min_distance: float = 12.5,
) -> list[Waypoint]:
    """Distance-decimate + corner-preserving simplification, keeping the exact endpoint."""
    raw = [(float(p.x), float(p.y)) if isinstance(p, Waypoint) else (float(p[0]), float(p[1])) for p in points]
    if not raw:
        return []
    kept = [0]
    for i in range(1, len(raw) - 1):
        distance = _dist(raw[kept[-1]], raw[i])
        if distance >= min_distance or (
            distance >= corner_min_distance
            and _turn_angle_deg(raw[i - 1], raw[i], raw[i + 1]) >= corner_angle_deg
        ):
            kept.append(i)
    if len(raw) > 1:
        kept.append(len(raw) - 1)

    # Check each decimated chord against the original trace, including bends
    # made of many small turns. Clamp the projection to catch short reversals.
    pending = list(zip(kept, kept[1:]))
    tolerance = max(0.01, corner_min_distance / 2)
    while pending:
        left, right = pending.pop()
        x, y = raw[left]
        dx, dy = raw[right][0] - x, raw[right][1] - y
        length2 = dx * dx + dy * dy
        worst, split = tolerance, None
        for i in range(left + 1, right):
            u, v = raw[i][0] - x, raw[i][1] - y
            t = min(1., max(0., (u * dx + v * dy) / length2)) if length2 else 0.
            error = math.hypot(u - t * dx, v - t * dy)
            if error > worst:
                worst, split = error, i
        if split is not None:
            kept.append(split)
            pending.extend(((left, split), (split, right)))
    result = []
    for i in sorted(kept):
        if not result or _dist((result[-1].x, result[-1].y), raw[i]) > 0.01:
            result.append(Waypoint(round(raw[i][0], 2), round(raw[i][1], 2)))
    return result


def load_beacons_with_ids(path_text: str = "public/map-assets/teleports.json") -> dict[str, list[dict]]:
    path = Path(path_text)
    if not path.is_absolute():
        path = ROOT / path
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    result: dict[str, list[dict]] = {}
    for region, items in (data.get("regions") or {}).items():
        result[str(region)] = []
        for index, item in enumerate(items or []):
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            entry.setdefault("id", f"tp_{region}_{index + 1:02d}")
            result[str(region)].append(entry)
    return result


class RouteRecorder:
    def __init__(
        self,
        hub: Any,
        locator: Any,
        *,
        route_id: str = "recorded_route",
        name: str = "录制路线",
        region: str | None = None,
        route_type: str = "route",
        route: Route | dict | None = None,
        start_teleport_id: str | None = None,
        loop: bool = False,
        config: dict | None = None,
        nav_config: dict | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        beacons: dict[str, list[dict]] | None = None,
        use_thread: bool = True,
        on_event: Callable[[str, dict], None] | None = None,
        pitch_delta_provider: Callable[[], float] | None = None,
    ):
        nav = nav_config or default_store().load("navigation")
        self.cfg = config or nav.get("recorder", {})
        self.hub = hub
        self.locator = locator
        self.clock = clock
        self.sleep = sleep
        self.route_id = route_id
        self.name = name
        self.route_type = route_type if route_type in ("shiny", "boss", "route") else "route"
        self.loop = bool(loop)
        self._region = region
        self.start_teleport_id = start_teleport_id
        self.start_teleport_steps: list[dict] = []
        self.use_thread = bool(use_thread)
        self.on_event = on_event
        self.pitch_delta_provider = pitch_delta_provider
        self.min_distance = float(self.cfg.get("min_distance", 50.0))
        self.corner_angle_deg = float(self.cfg.get("corner_angle_deg", 25.0))
        self.corner_min_distance = float(self.cfg.get("corner_min_distance", 12.5))
        self.sample_epsilon = float(self.cfg.get("sample_epsilon", 2.0))
        self.live_emit_interval = float(self.cfg.get("live_emit_interval_sec", 0.1))
        self.default_timeout = float(self.cfg.get("default_timeout_sec", 120.0))
        self.default_scan_dirs = int(self.cfg.get("default_scan_dirs", 4))
        self._beacons = beacons if beacons is not None else load_beacons_with_ids(str(self.cfg.get("beacons_path", "public/map-assets/teleports.json")))
        self._segments: list[dict] = []
        self._scenes_by_segment: dict[int, list[dict[str, Any]]] = {}
        self._quality_by_segment: dict[int, dict[str, Any]] = {}
        if route is not None:
            normalized = Route.from_dict(route.to_dict() if isinstance(route, Route) else route).to_dict()
            self.route_id = normalized["id"]
            self.name = normalized["name"]
            self.route_type = normalized.get("type") or "route"
            self.loop = bool(normalized.get("loop", False))
            self._region = normalized.get("region") or self._region
            self.start_teleport_id = normalized.get("startTeleportId") or self.start_teleport_id
            self.start_teleport_steps = list(normalized.get("startTeleportSteps") or [])
            self._segments = list(normalized.get("segments", []))
        self._lock = threading.RLock()
        self._active: dict | None = None
        self._replace_index: int | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_seq = -1
        self._last_live_emit = float("-inf")

    # -- helpers ---------------------------------------------------------
    def _emit(self, event: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(event, fields)
            except Exception:
                pass

    def _sample_locked(self, x: float, y: float, heading: float | None = None, region: str | None = None) -> None:
        if self._active is None:
            return
        if not (0 <= x <= CANVAS and 0 <= y <= CANVAS):
            return
        if region:
            self._active["region_hint"] = region
            if self._region is None:
                self._region = region
        last_pose = (float(x), float(y))
        now = self.clock()
        prev_fix_at = self._active.get("last_fix_at")
        prev_fix_pose = self._active.get("last_pose")
        if prev_fix_at is not None and prev_fix_pose is not None:
            gap_sec = max(0.0, now - float(prev_fix_at))
            if gap_sec > 1.2:
                self._active["lost_count"] = int(self._active.get("lost_count", 0)) + 1
                self._active["max_lost_sec"] = max(float(self._active.get("max_lost_sec", 0.0)), gap_sec)
                self._active["lost_distance"] = max(
                    float(self._active.get("lost_distance", 0.0)), _dist(prev_fix_pose, last_pose)
                )
        self._active["last_fix_at"] = now
        self._active["last_pose"] = last_pose
        raw: list[tuple[float, float]] = self._active["raw"]
        held = self._active.get("held")
        if held and held[2] is None and now - held[1] <= 0.25:
            self._active["held"] = (held[0], held[1], self._anchor(self._active))
        if not raw or _dist(raw[-1], last_pose) >= self.sample_epsilon:
            if raw:
                self._active["distance"] = float(self._active.get("distance", 0.0)) + _dist(raw[-1], last_pose)
            raw.append(last_pose)
            raw_headings = self._active.setdefault("raw_headings", [])
            raw_headings.append(heading)

    def _capture_scene_locked(self, frame: Any) -> str | None:
        if self._active is None or frame is None:
            return None
        if self._active.get("mode") != "fly":
            return None
        encoded = encode_masked_scene(frame)
        if not encoded:
            return None
        scenes: list[dict[str, Any]] = self._active.setdefault("scenes", [])
        if len(scenes) >= 48:  # keep preset payloads bounded
            return None
        pose = self._active.get("last_pose") or (0.0, 0.0)
        scenes.append({"x": round(float(pose[0]), 2), "y": round(float(pose[1]), 2), "jpg": encoded})
        return encoded

    def sample_pose(self, x: float, y: float, heading: float | None = None, region: str | None = None) -> None:
        with self._lock:
            if self._active is None:
                return
            self._sample_locked(x, y, heading, region)
            now = self.clock()
            if now - self._last_live_emit >= self.live_emit_interval:
                self._last_live_emit = now
                # Throttled live trail + telemetry stats for the 8192 preview map.
                self._emit(
                    "sample",
                    x=round(float(x), 2),
                    y=round(float(y), 2),
                    replace_index=self._replace_index,
                    points=len(self._active["raw"]),
                    distance=round(float(self._active.get("distance", 0.0)), 1),
                    mode=self._active.get("mode"),
                    liftEvents=len(self._active.get("altitudes", [])),
                    scenes=len(self._active.get("scenes", [])),
                    lostCount=int(self._active.get("lost_count", 0)),
                    maxLostSec=round(float(self._active.get("max_lost_sec", 0.0)), 2),
                )

    def sample_once(self, frame: Any | None = None) -> RecorderSample | None:
        """Manually pull the latest shared frame once (no new capture thread)."""
        if frame is None:
            frame = self.hub.latest()
            if frame is None or frame.seq <= self._last_seq:
                frame = self.hub.wait_next(self._last_seq, timeout=0.0)
        if frame is None:
            return None
        self._last_seq = max(self._last_seq, int(getattr(frame, "seq", -1)))
        fix = self.locator.locate(frame.image, ts=getattr(frame, "ts", self.clock()))
        if fix is None:
            return None
        self.sample_pose(float(fix.x), float(fix.y), getattr(fix, "heading", None), getattr(fix, "region", None))
        return RecorderSample(float(fix.x), float(fix.y), getattr(fix, "heading", None), getattr(fix, "region", None))

    def _poll_altitude_keys(self, state: dict[str, Any]) -> None:
        """Auto-record SPACE (climb) and CTRL (descend) holds during active recording."""
        import sys
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            space_down = bool(user32.GetAsyncKeyState(0x20) & 0x8000)
            ctrl_down = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
        except Exception:
            return
        self._observe_lift(space_down, ctrl_down, state.get("last_frame"))
        if self.pitch_delta_provider is not None:
            try:
                dy = float(self.pitch_delta_provider())
            except Exception:
                dy = 0.0
            if abs(dy) >= 1e-3:
                self.record_pitch_delta(dy)

    def record_pitch_delta(self, dy: float) -> dict | None:
        """Record vertical camera pitch input during fly segments (positive = pitch down)."""
        with self._lock:
            active = self._active
            if not active or active["mode"] != "fly":
                return None
            if abs(float(dy)) < 15.0:
                return None
            index = self._anchor(active)
            if index is None:
                return None
            now = self.clock()
            events: list[tuple[int, dict[str, Any]]] = active.setdefault("pitch_events", [])
            if events and now - float(events[-1][1].get("_ts", 0.0)) <= 0.35 and (events[-1][1]["dy"] * dy > 0):
                events[-1][1]["dy"] = round(float(events[-1][1]["dy"]) + float(dy), 1)
                events[-1][1]["_ts"] = now
                return dict(events[-1][1])
            active.setdefault("protected", set()).add(index)
            ev = {"dy": round(float(dy), 1), "_ts": now}
            events.append((index, ev))
            self._emit("pitch_recorded", dy=ev["dy"])
            return dict(ev)

    def _anchor(self, active):
        # Preserve the occurrence, not just the coordinates: routes can cross themselves.
        pose = active["last_pose"]
        raw = active["raw"]
        if pose is None:
            return None
        if not raw or _dist(raw[-1], pose) > 0.01:
            raw.append(pose)
            active["raw_headings"].append(None)
        return len(raw) - 1

    def _observe_lift(self, up, down, frame=None, *, finishing=False):
        with self._lock:
            active = self._active
            if not active or active["mode"] != "fly":
                return
            now = self.clock()
            # Opposing inputs cancel. Close the old interval before starting a new one.
            direction = None if up == down else ("climb" if up else "descend")
            held = active.get("held")
            if held and held[0] == direction:
                return
            if held:
                kind, start, index = active.pop("held")
                elapsed = now - start
                if elapsed >= 0.15 and index is not None:
                    end = self._anchor(active)
                    active.setdefault("protected", set()).update((index, end))
                    self._store_event(active, kind, index, elapsed, end=end)
                    if not finishing and frame is not None:
                        encoded = self._capture_scene_locked(frame)
                        if encoded and elapsed >= .8:
                            from .route_anchor import store_anchor
                            key = store_anchor(encoded)
                            if key:
                                active["altitudes"][-1][1]["endScene"] = key
            if direction:
                fresh = active["last_fix_at"] is not None and now - active["last_fix_at"] <= 1.2
                active["held"] = (direction, now, self._anchor(active) if fresh else None)
                if frame is not None:
                    self._capture_scene_locked(frame)

    def _live_sample(self, fix, frame):
        """Reject stale, foreign and physically implausible fixes before simplification."""
        from .contracts import map_transform
        with self._lock:
            active = self._active
            if active is None:
                return False
            region = getattr(fix, "region", None) or self._region
            score = getattr(fix, "confidence", None)
            stamp = float(frame.ts)
            previous = active.get("accepted_ts")
            reason = None
            if region not in ("fls", "xysg", "xll") or (self._region and region != self._region):
                reason = "region"
            elif score is None or not .4 <= float(score) <= 1 or not (0 <= fix.x <= CANVAS and 0 <= fix.y <= CANVAS):
                reason = "confidence"
            elif self.clock() - stamp > .5 or (previous is not None and stamp <= previous):
                reason = "stale"
            elif previous is not None:
                tf = map_transform(region)
                distance = math.dist(tf.canvas_to_world(*active["last_pose"]), tf.canvas_to_world(fix.x, fix.y))
                if distance > 3 + 35 * min(1.2, stamp - previous):
                    reason = "jump"
            if reason:
                active["rejected"] = active.get("rejected", 0) + 1
                self._emit("sample_rejected", reason=reason, seq=frame.seq)
                return False
            if previous is not None and stamp - previous > 1.2:
                active.setdefault("protected", set()).add(self._anchor(active))
            self.sample_pose(float(fix.x), float(fix.y), getattr(fix, "heading", None), region)
            if previous is not None and stamp - previous > 1.2:
                active["protected"].add(self._anchor(active))
            if (active["mode"] == "fly" and getattr(frame, "image", None) is not None
                    and stamp - active.get("view_ts", -1e9) >= 1.0
                    and len(active.get("views", {})) < 512):
                from .route_anchor import store_anchor
                active["view_ts"] = stamp
                encoded = encode_masked_scene(frame.image)
                key = store_anchor(encoded) if encoded else None
                if key:
                    index = self._anchor(active)
                    active.setdefault("protected", set()).add(index)
                    active.setdefault("views", {})[index] = key
            active["accepted_ts"] = stamp
            active["accepted"] = active.get("accepted", 0) + 1
            self._emit("observation", seq=frame.seq, ts=stamp, x=float(fix.x), y=float(fix.y),
                       heading=getattr(fix, "heading", None), confidence=float(score))
            return True

    def segment_quality(self, index):
        return dict(self._quality_by_segment.get(index, {}))

    def _thread_loop(self) -> None:
        key_state: dict[str, Any] = {}
        while not self._stop_event.is_set():
            self._poll_altitude_keys(key_state)
            try:
                frame = self.hub.wait_next(self._last_seq, timeout=0.05)
            except Exception:
                self._stop_event.wait(0.05)
                continue
            if frame is None:
                continue
            key_state["last_frame"] = frame.image
            self._last_seq = max(self._last_seq, int(getattr(frame, "seq", self._last_seq)))
            try:
                fix = self.locator.locate(frame.image, ts=getattr(frame, "ts", self.clock()))
            except Exception:
                fix = None
            if fix is not None:
                self._live_sample(fix, frame)

    def _stop_sampling(self) -> None:
        self._stop_event.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.0)

    # -- recording API ---------------------------------------------------
    def start_segment(self, mode: str, action: str, *, scan_dirs: int | None = None, timeout_sec: float | None = None) -> dict:
        if mode not in MODES:
            raise ValueError(f"未知分段模式: {mode}")
        if action not in ACTIONS:
            raise ValueError(f"未知分段动作: {action}")
        with self._lock:
            if self._active is not None:
                raise RuntimeError("已有分段正在录制，请先结束或取消")
            self._stop_event.clear()
            self._active = {
                "mode": mode, "action": action,
                "scan_dirs": int(scan_dirs if scan_dirs is not None else self.default_scan_dirs),
                "timeout_sec": float(timeout_sec if timeout_sec is not None else self.default_timeout),
                "raw": [], "raw_headings": [], "last_pose": None, "altitudes": [], "region_hint": None,
                "scenes": [], "distance": 0.0, "last_fix_at": None,
                "lost_count": 0, "max_lost_sec": 0.0, "lost_distance": 0.0,
            }
            self._last_seq = max(self._last_seq, int(getattr(self.hub, "last_seq", self._last_seq)))
            self._last_live_emit = float("-inf")
            if self.use_thread:
                self._thread = threading.Thread(target=self._thread_loop, name="route-recorder", daemon=True)
                self._thread.start()
            self._emit("segment_started", mode=mode, action=action, rerecord=self._replace_index)
            return {"mode": mode, "action": action, "replace_index": self._replace_index}

    def rerecord_segment(self, index: int, mode: str | None = None, action: str | None = None) -> dict:
        with self._lock:
            if self._active is not None:
                raise RuntimeError("已有分段正在录制，请先结束或取消")
            existing = next((seg for seg in self._segments if int(seg.get("index", -1)) == int(index)), None)
            if existing is None:
                raise KeyError(f"分段不存在: {index}")
            self._replace_index = int(index)
            try:
                return self.start_segment(mode or existing.get("mode", "walk"), action or existing.get("action", "move"),
                                          scan_dirs=existing.get("scanDirs"), timeout_sec=existing.get("timeoutSec"))
            except Exception:
                self._replace_index = None
                raise

    def cancel_segment(self) -> None:
        if self._active is not None:
            self._stop_sampling()
        with self._lock:
            self._active = None
            self._replace_index = None
            self._emit("segment_cancelled")

    def record_altitude_event(self, kind: str, *, duration: float | None = None) -> dict:
        if kind not in ALTITUDE_KINDS:
            raise ValueError(f"未知高度事件: {kind}")
        with self._lock:
            if self._active is None:
                raise RuntimeError("当前没有正在录制的分段")
            index = self._anchor(self._active)
            if index is None:
                raise ValueError("请等待定位后再记录高度动作")
            return self._store_event(self._active, kind, index, duration)

    def _store_event(self, active, kind, index, duration, *, end=None):
        x, y = active["raw"][index]
        event = {"kind": kind, "x": round(x, 2), "y": round(y, 2)}
        if duration is not None and float(duration) > 0:
            event["duration"] = round(min(10.0, float(duration)), 2)
        active["altitudes"].append((index, event, end))
        self._emit("altitude_recorded", **event)
        return dict(event)

    def finish_segment(self) -> dict:
        if self._active is None:
            raise RuntimeError("当前没有正在录制的分段")
        self._stop_sampling()
        with self._lock:
            if self._active is None:
                raise RuntimeError("当前没有正在录制的分段")
            self._observe_lift(False, False, finishing=True)
            active = self._active
            raw = list(active["raw"])
            last_pose = active.get("last_pose")
            if last_pose is not None and (not raw or _dist(raw[-1], last_pose) > 0.01):
                raw.append(last_pose)  # exact stopped endpoint
            if not raw:
                self._active = None
                self._replace_index = None
                raise ValueError("本段没有采样到位置，请确认定位正常后重试")
            # Simplify between protected samples so an action cannot migrate to another lap.
            cuts = {0, len(raw) - 1, *active.get("protected", ())}
            cuts.update(i for i, _, _ in active["altitudes"])
            waypoints = [Waypoint(round(raw[0][0], 2), round(raw[0][1], 2))]
            anchors = {0: 0}
            start = 0
            for end in sorted(cuts - {0}):
                part = simplify_waypoints(raw[start:end + 1], min_distance=self.min_distance,
                                          corner_angle_deg=self.corner_angle_deg,
                                          corner_min_distance=self.corner_min_distance)
                waypoints.extend(part[1:])
                anchors[end] = len(waypoints) - 1
                start = end
            altitudes = []
            for i, event, end in sorted(active["altitudes"], key=lambda pair: pair[0]):
                item = dict(event, atWaypoint=anchors[i])
                if end is not None:
                    item["endWaypoint"] = anchors[end]
                altitudes.append(item)
            replace_index = self._replace_index
            if replace_index is not None:
                index = int(replace_index)
            else:
                index = max([int(seg.get("index", -1)) for seg in self._segments] + [-1]) + 1
            if self.use_thread and active.get("last_fix_at") is not None:
                tail = self.clock() - active["last_fix_at"]
                if tail > 1.2:
                    active["lost_count"] += 1
                    active["max_lost_sec"] = max(active["max_lost_sec"], tail)
            quality = {
                "accepted": active.get("accepted", 0),
                "rejected": active.get("rejected", 0),
                "distance": round(float(active.get("distance", 0.0)), 1),
                "lostCount": int(active.get("lost_count", 0)),
                "maxLostSec": round(float(active.get("max_lost_sec", 0.0)), 2),
                "lostDistance": round(float(active.get("lost_distance", 0.0)), 2),
                "sceneCount": len(active.get("scenes", [])),
                "pitchEvents": len(active.get("pitch_events", [])),
            }
            pitch_out = [
                {"atWaypoint": anchors[i], "dy": float(ev["dy"])}
                for i, ev in active.get("pitch_events", [])
                if i in anchors
            ]
            if active.get("views") or pitch_out:
                from .view_track import save_views
                quality["viewCount"] = save_views(
                    self._region,
                    [(p.x, p.y) for p in waypoints],
                    [(anchors[i], key) for i, key in active.get("views", {}).items()],
                    pitch_events=pitch_out or None,
                )
            self._quality_by_segment[index] = quality
            if active.get("scenes"):
                self._scenes_by_segment[index] = copy.deepcopy(active["scenes"])
            else:
                self._scenes_by_segment.pop(index, None)
            segment = {
                "index": index, "mode": active["mode"], "action": active["action"],
                "waypoints": [{"x": round(p.x, 2), "y": round(p.y, 2)} for p in waypoints],
                "altitudeEvents": altitudes, "scanDirs": max(1, min(12, int(active["scan_dirs"]))),
                "timeoutSec": round(max(0.1, float(active["timeout_sec"])), 2),
            }
            if replace_index is not None:
                position = next((i for i, seg in enumerate(self._segments) if int(seg.get("index", -1)) == replace_index), None)
                if position is None:
                    self._segments.append(copy.deepcopy(segment))
                else:
                    self._segments[position] = copy.deepcopy(segment)
            else:
                self._segments.append(copy.deepcopy(segment))
            self._active = None
            self._replace_index = None
            self._emit("segment_finished", segment=copy.deepcopy(segment), quality=quality)
            return copy.deepcopy(segment)

    def segments(self) -> list[dict]:
        return copy.deepcopy(sorted(self._segments, key=lambda seg: int(seg.get("index", 0))))

    def _nearest_beacon_id(self, region: str, point: tuple[float, float]) -> str | None:
        candidates = self._beacons.get(region, []) if self._beacons else []
        if not candidates:
            return None
        best = min(candidates, key=lambda item: _dist(
            (float(item.get("spawnX", item.get("x", 0))), float(item.get("spawnY", item.get("y", 0)))), point))
        return str(best.get("id") or f"tp_{region}_{candidates.index(best) + 1:02d}")

    def build_route(self) -> dict:
        with self._lock:
            if self._active is not None:
                # Building while a segment is recording is rejected to avoid losing samples.
                raise RuntimeError("请先结束当前分段再生成路线")
            if not self._segments:
                raise ValueError("尚未录制任何分段")
            segments = copy.deepcopy(sorted(self._segments, key=lambda seg: int(seg.get("index", 0))))
            first_wp = segments[0]["waypoints"][0]
            region = self._region or "xysg"
            start_id = self.start_teleport_id
            if start_id is None:
                start_id = self._nearest_beacon_id(region, (float(first_wp["x"]), float(first_wp["y"])))
            result_dict: dict[str, Any] = {
                "id": self.route_id, "name": self.name, "region": region, "type": self.route_type,
                "loop": self.loop, "startTeleportId": start_id, "segments": segments,
            }
            if self.start_teleport_steps:
                result_dict["startTeleportSteps"] = copy.deepcopy(self.start_teleport_steps)
            return result_dict

    def export_json(self) -> str:
        return json.dumps(self.build_route(), ensure_ascii=False, indent=2)

    def export_boss_preset(
        self,
        *,
        boss_name: str,
        anchor: dict[str, Any] | None = None,
        source: str = "aptools-realtime-recorder",
    ) -> dict[str, Any]:
        """Convert the recorded route into the Boss preset JSON format used by boss_runtime."""
        route = self.build_route()
        points: list[list[float]] = []
        lift: dict[str, float] = {}
        scenes: dict[str, str] = {}
        land: int | None = None
        last_fly_idx: int | None = None
        for seg in route["segments"]:
            base = len(points)
            seg_pts = [[round(float(p["x"]), 1), round(float(p["y"]), 1)] for p in seg.get("waypoints", [])]
            points.extend(seg_pts)
            if seg.get("mode") == "fly" and seg_pts:
                last_fly_idx = len(points) - 1
            for evt in seg.get("altitudeEvents", []):
                kind = str(evt.get("kind", ""))
                dur = float(evt.get("duration") or 0.0)
                if dur <= 0:
                    continue
                at_wp = int(evt.get("atWaypoint", 0))
                idx = str(max(0, min(len(points) - 1, base + at_wp)))
                if kind == "climb":
                    lift[idx] = round(lift.get(idx, 0.0) + dur, 2)
                elif kind == "descend":
                    lift[idx] = round(lift.get(idx, 0.0) - dur, 2)
            seg_idx = int(seg.get("index", 0))
            for sc in self._scenes_by_segment.get(seg_idx, []) or []:
                if not points or not sc.get("jpg"):
                    continue
                sx, sy = float(sc.get("x", 0.0)), float(sc.get("y", 0.0))
                nearest = min(range(len(points)), key=lambda i: _dist((points[i][0], points[i][1]), (sx, sy)))
                scenes[str(nearest)] = str(sc["jpg"])
        if last_fly_idx is not None and last_fly_idx < len(points) - 1:
            land = last_fly_idx
        preset: dict[str, Any] = {
            "source": source,
            "name": boss_name or route["name"],
            "region": route["region"],
            "points": points,
            "anchor": dict(anchor) if anchor else {
                "id": str(route.get("startTeleportId") or ""),
                "name": boss_name or route["name"],
                "category": "boss",
                "x": points[-1][0] if points else 0.0,
                "y": points[-1][1] if points else 0.0,
                "landing": points[0] if points else [0.0, 0.0],
            },
            "land": land,
            "lift": lift,
        }
        if scenes:
            preset["scenes"] = scenes
        return preset
