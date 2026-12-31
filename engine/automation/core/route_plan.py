"""Unified RoutePlan loader for legacy V1, segmented V2 and boss presets."""

from __future__ import annotations

from dataclasses import replace
import json
import math
from pathlib import Path
from typing import Any

from .contracts import Anchor, RouteAction, RouteLeg, RoutePlan, map_transform

ROOT = Path(__file__).resolve().parents[3]
ACTIONS_MANIFEST = ROOT / "engine" / "boss_presets" / "preset_actions.json"
UP_KINDS = ("takeoff", "climb", "ascend")


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _leg_lengths(leg: RouteLeg) -> list[float]:
    cumulative = [0.0]
    for a, b in zip(leg.points_world, leg.points_world[1:]):
        cumulative.append(cumulative[-1] + _dist(a, b))
    return cumulative


def _point_arc(leg: RouteLeg, local_index: int) -> float:
    cumulative = _leg_lengths(leg)
    return cumulative[max(0, min(len(cumulative) - 1, local_index))]


def _load_manifest() -> dict[str, Any]:
    try:
        data = json.loads(ACTIONS_MANIFEST.read_text(encoding="utf-8-sig"))
        return data.get("routes", {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _preset_actions(data: dict[str, Any], key: str, legs: tuple[RouteLeg, ...], region: str,
                    version: str = "round005-preset") -> list[RouteAction]:
    manifest = _load_manifest().get(key) or {}
    by_id = {str(item.get("action_id")): item for item in manifest.get("actions", []) if isinstance(item, dict)}
    if by_id:
        out: list[RouteAction] = []
        for item in manifest.get("actions", []):
            if not isinstance(item, dict):
                continue
            leg_index = int(item.get("leg", 0))
            leg = legs[min(leg_index, len(legs) - 1)]
            local = _local_index_for_sample(leg, int(item.get("sample_start", 0)), legs)
            direction = str(item.get("direction", "up"))
            arc_s = _point_arc(leg, local)
            # A single sample has zero internal span even when the mount is cruising.
            # The next observation is the result of that sample's input.
            end = int(item.get("sample_end",item["sample_start"]))
            after = min(end + 1, leg.end_waypoint_index)
            a = leg.points_world[local]
            b = leg.points_world[after - leg.start_waypoint_index]
            # A long hover can end with a forward step on the first sample after release.
            # Preserve the hold when the recorded group stayed within 0.45 world units
            # and the net drift including that step was below 0.25 units per second.
            duration = float(item.get("duration", 0.0))
            stationary = item.get("mode") == "hover" and _dist(a, b) <= max(.45, .25 * duration)
            scene = f"{key}:scene:{after}" if stationary else None
            out.append(RouteAction(
                action_id=str(item["action_id"]), kind=str(item.get("kind", "climb")), direction=direction,
                duration=float(item.get("duration", 0.0)), leg=leg.index, sample_start=int(item.get("sample_start", 0)),
                sample_end=int(item.get("sample_end", item.get("sample_start", 0))), arc_s=arc_s,
                mode="hover" if stationary else "move", key=str(item.get("key", "SPACE" if direction == "up" else "CTRL")),
                scene_id=scene, required=bool(item.get("required", True)),
                verify="scene" if stationary else "timer", original_indices=tuple(int(v) for v in item.get("original_indices", [])),
            ))
        return out
    # Presets without an external actions manifest (e.g. 火岩卫):
    # lift maps original sample index -> seconds (all recorded lifts are upward).
    # Moving lifts have no scene asset and MUST use verify="timer" (never critical verify="scene").
    land = int(data.get("land") or 0)
    points = data.get("points") or []
    actions: list[RouteAction] = []
    for index_text, duration in sorted((data.get("lift") or {}).items(), key=lambda kv: int(kv[0])):
        index = max(0, min(len(points) - 1, int(index_text)))
        leg_index = 0 if land and index < land else (len(legs) - 1)
        leg = legs[min(leg_index, len(legs) - 1)]
        local = _local_index_for_sample(leg, index, legs)
        prev_pt = points[max(0, index - 1)]
        cur_pt = points[index]
        planar = _dist(tuple(prev_pt), tuple(cur_pt)) / max(1e-6, map_transform(region).scale)
        is_hover = planar < 0.45
        actions.append(RouteAction(
            action_id=f"{key}:v{version}:leg{leg.index}:sample_{index}_{index}:up:climb",
            kind="climb", direction="up",
            duration=float(duration), leg=leg.index, sample_start=index, sample_end=index, arc_s=_point_arc(leg, local),
            mode="hover" if is_hover else "move", key="SPACE", required=is_hover, verify="timer",
            original_indices=(index,),
        ))
    return actions


def _local_index_for_sample(leg: RouteLeg, sample_index: int, legs: tuple[RouteLeg, ...]) -> int:
    # Preset samples are global point indices.  Walk limbs map to their own global start.
    return max(0, min(len(leg.points_world) - 1, sample_index - leg.start_waypoint_index))


def _make_legs(raw_segments: list[dict[str, Any]], region: str) -> tuple[RouteLeg, ...]:
    tf = map_transform(region)
    legs: list[RouteLeg] = []
    cursor = 0
    for pos, seg in enumerate(raw_segments):
        pts_canvas: list[tuple[float, float]] = []
        for item in seg.get("waypoints", []):
            if isinstance(item, dict):
                x, y = float(item.get("x", 0.0)), float(item.get("y", 0.0))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                x, y = float(item[0]), float(item[1])
            else:
                raise ValueError(f"无效路点: {item!r}")
            pts_canvas.append((x, y))
        if len(pts_canvas) < 2:
            raise ValueError("每个分段至少需要 2 个路点")
        pts_world = tuple(tf.canvas_to_world(x, y) for x, y in pts_canvas)
        legs.append(RouteLeg(
            index=int(seg.get("index", pos)), mode=str(seg.get("mode", "walk")), action=str(seg.get("action", "move")),
            points_canvas=tuple(pts_canvas), points_world=pts_world, scan_dirs=int(seg.get("scanDirs", 4)),
            timeout_sec=float(seg.get("timeoutSec", 120.0)), start_waypoint_index=cursor,
            end_waypoint_index=cursor + len(pts_canvas) - 1,
        ))
        cursor += len(pts_canvas)
    legs.sort(key=lambda leg: leg.index)
    return tuple(legs)


def _leg_events(legs: tuple[RouteLeg, ...], raw_segments: list[dict[str, Any]], region: str,
                route_id: str = "route", version: str = "1") -> list[RouteAction]:
    tf = map_transform(region)
    by_index = {leg.index: leg for leg in legs}
    out: list[RouteAction] = []
    for pos, seg in enumerate(raw_segments):
        leg = by_index.get(int(seg.get("index", pos))) or legs[min(pos, len(legs) - 1)]
        for event_index, raw in enumerate(seg.get("altitudeEvents", []) or []):
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("kind", "climb"))
            # Ground walk / mount legs cannot execute mid-air flight climb/descend barriers.
            if leg.mode != "fly" and kind in ("climb", "descend", "ascend"):
                continue
            direction = "up" if kind in UP_KINDS else "down"
            wx, wz = tf.canvas_to_world(float(raw.get("x", 0.0)), float(raw.get("y", 0.0)))
            local_index = _nearest_local_index(leg, (wx, wz))
            at_wp = raw.get("atWaypoint")
            if at_wp is not None:
                local_index = max(0, min(len(leg.points_world) - 1, int(at_wp)))
            end = raw.get("endWaypoint")
            if end is not None and not (local_index <= int(end) < len(leg.points_world)):
                raise ValueError("高度动作结束点超出本段")
            end_index = local_index if end is None else int(end)
            stationary = end is not None and end_index == local_index
            duration = float(raw.get("durationSec", raw.get("duration", 0.0)) or (0.35 if kind == "takeoff" else 0.55))
            out.append(RouteAction(
                action_id=f"{route_id}:v{version}:leg{leg.index}:alt{event_index}:{kind}",
                kind=kind, direction=direction, duration=duration,
                leg=leg.index, sample_start=leg.start_waypoint_index + local_index,
                sample_end=leg.start_waypoint_index + end_index, arc_s=_point_arc(leg, local_index),
                mode="hover" if stationary or kind in ("takeoff", "land") else "move",
                key="SPACE" if direction == "up" else "CTRL", required=True, verify="mode",
                original_indices=(leg.start_waypoint_index + local_index,), end_scene=raw.get("endScene"),
            ))
    return out


def _nearest_local_index(leg: RouteLeg, world: tuple[float, float]) -> int:
    return min(range(len(leg.points_world)), key=lambda i: _dist(leg.points_world[i], world))


def from_route(route: Any, *, source: str = "route") -> RoutePlan:
    raw = route.to_dict()
    version = "2" if route.is_v2 else "1"
    legs = _make_legs(raw["segments"], route.region)
    events = _leg_events(legs, raw["segments"], route.region, route_id=str(route.id), version=version)
    total = sum(_leg_lengths(leg)[-1] for leg in legs)
    anchor = None
    return RoutePlan(route_id=route.id, region=route.region, anchor=anchor, ordered_legs=legs,
                     events=tuple(events), version=version, source=source,
                     loop=bool(route.loop), is_v2=bool(route.is_v2), total_world_length=total)


def from_route_dict(data: dict[str, Any], *, source: str = "route-json") -> RoutePlan:
    if "segments" in data and isinstance(data["segments"], list) and data["segments"]:
        raw_segments = data["segments"]
    else:
        points = data.get("waypoints") if "waypoints" in data else data.get("points")
        if not isinstance(points, list):
            raise ValueError("路线缺少 segments / waypoints / points")
        raw_segments = [{"index": 0, "mode": "walk", "action": "move", "waypoints": points}]
    region = str(data.get("region", "xysg"))
    route_id = str(data.get("id", "route"))
    version = "2" if data.get("segments") else "1"
    legs = _make_legs(raw_segments, region)
    events = _leg_events(legs, raw_segments, region, route_id=route_id, version=version)
    total = sum(_leg_lengths(leg)[-1] for leg in legs)
    return RoutePlan(route_id=route_id, region=region, anchor=None, ordered_legs=legs,
                     events=tuple(events), version=version, source=source,
                     loop=bool(data.get("loop", False)), is_v2=bool(data.get("segments")), total_world_length=total)


def from_preset(data: dict[str, Any], key: str = "", region: str | None = None) -> RoutePlan:
    reg = str(region or data.get("region", "xysg"))
    key = key or str(data.get("key") or data.get("name", "preset"))
    pts = [(float(p[0]), float(p[1])) for p in data.get("points", [])]
    if len(pts) < 2:
        raise ValueError("首领预设至少需要 2 个采样点")
    land = int(data.get("land") or 0)
    has_lift = bool(data.get("lift"))
    raw_segments: list[dict[str, Any]] = []
    if land >= len(pts) or (land == 0 and has_lift) or (land > 0 and len(pts) - land < 2):
        # Flew all the way to the Boss (or recorded altitude lifts without a trailing walk tail).
        raw_segments.append({"index": 0, "mode": "fly", "action": "move",
                             "waypoints": [{"x": x, "y": y} for x, y in pts]})
    else:
        if land > 0:
            raw_segments.append({"index": 0, "mode": "fly", "action": "move",
                                 "waypoints": [{"x": x, "y": y} for x, y in pts[:land]]})
        walk_pts = pts[land:] if land > 0 else pts
        raw_segments.append({"index": len(raw_segments), "mode": "walk", "action": "move",
                             "waypoints": [{"x": x, "y": y} for x, y in walk_pts]})
    legs_list: list[RouteLeg] = []
    tf = map_transform(reg)
    cursor = 0
    for seg in raw_segments:
        canvas = tuple((p["x"], p["y"]) for p in seg["waypoints"])
        local_world = tuple(tf.canvas_to_world(x, y) for x, y in canvas)
        leg = RouteLeg(index=int(seg["index"]), mode=seg["mode"], action="move", points_canvas=canvas,
                       points_world=local_world, start_waypoint_index=cursor, end_waypoint_index=cursor + len(canvas) - 1)
        leg = replace(leg, points_world=tuple(tf.canvas_to_world(x, y) for x, y in pts[cursor:cursor + len(canvas)]))
        legs_list.append(leg)
        cursor += len(canvas)
    legs = tuple(legs_list)
    manifest_entry = _load_manifest().get(key) or {}
    version = str(manifest_entry.get("version", "challenge-2pt-v1" if key.startswith("challenge") else "round005-preset"))
    events = _preset_actions(data, key, legs, reg, version=version)
    # Resolve manifest actions' global sample indices against the full route's legs correctly.
    resolved: list[RouteAction] = []
    for action in events:
        leg = legs[min(action.leg, len(legs) - 1)]
        local = max(0, min(len(leg.points_world) - 1, action.sample_start - leg.start_waypoint_index))
        resolved.append(replace(action, leg=leg.index, arc_s=_point_arc(leg, local)))
    raw_anchor = data.get("anchor") or {}
    anchor = None
    if raw_anchor:
        icon = tf.canvas_to_world(float(raw_anchor.get("x", 0.0)), float(raw_anchor.get("y", 0.0)))
        landing = raw_anchor.get("landing") or [raw_anchor.get("x", 0.0), raw_anchor.get("y", 0.0)]
        spawn = tf.canvas_to_world(float(landing[0]), float(landing[1]))
        anchor = Anchor(region=reg, local_id=str(raw_anchor.get("id", key)), source_id=str(raw_anchor.get("id", "")),
                        category=str(raw_anchor.get("category", "transfer_node")), icon_xy=icon, spawn_xy=spawn,
                        name=str(raw_anchor.get("name", "")), scene_id=key)
    total = sum(_leg_lengths(leg)[-1] for leg in legs)
    env = str(manifest_entry.get("env") or ("challenge" if key.startswith("challenge") else "round005-preset"))
    # Route identity = source/env + stable sub-route key + version. The shared anchor is
    # geographic information only and must never collapse two routes into one identifier.
    route_id = f"{env}:{key}:v{version}"
    return RoutePlan(route_id=route_id, region=reg, anchor=anchor,
                     ordered_legs=legs, events=tuple(sorted(resolved, key=lambda a: (a.leg, a.arc_s, a.action_id))),
                     version=version, source="preset", loop=False, is_v2=True, total_world_length=total)


def load_route_plan(source: Any, *, key: str = "", region: str | None = None) -> RoutePlan:
    if isinstance(source, RoutePlan):
        return source
    if hasattr(source, "segments") and hasattr(source, "to_dict") and hasattr(source, "waypoints"):
        return from_route(source)
    if isinstance(source, dict):
        if "points" in source and ("lift" in source or "anchor" in source):
            return from_preset(source, key=key, region=region)
        return from_route_dict(source)
    if isinstance(source, (str, Path)):
        data = json.loads(Path(source).read_text(encoding="utf-8-sig"))
        return load_route_plan(data, key=key, region=region)
    raise TypeError(f"不支持的路线来源: {type(source).__name__}")


def plan_leg_for_global_edge(plan: RoutePlan, global_edge: int) -> tuple[int, int]:
    """Map a flattened waypoint-edge index to (leg_position_in_plan, local_edge)."""
    offset = 0
    for leg_pos, leg in enumerate(plan.ordered_legs):
        edges = max(0, len(leg.points_world) - 1)
        if global_edge < offset + edges:
            return leg_pos, global_edge - offset
        offset += edges
    last = max(0, len(plan.ordered_legs) - 1)
    return last, max(0, len(plan.ordered_legs[last].points_world) - 2)
