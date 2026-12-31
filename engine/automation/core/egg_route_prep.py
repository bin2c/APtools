"""Non-destructive in-memory preparation for user-recorded Kibo egg routes.

User-recorded egg routes (captured via continuous F7/F8 sessions) commonly contain:
1. Tiny 2–15m on-foot fidgeting stubs (`mode="walk", action="move"`) right after a teleport
   or egg pickup immediately before pressing `T` to fly (`mode="fly"`). Executing these tiny
   stubs on foot causes 10–15s of micro-zigzagging (or walking into cliffs when start > 40m).
2. Dense raw 30Hz flight waypoints with tiny 1–3m wiggles/hairpins that trigger rollback/strafe
   ping-pong loops in the hairline tracker.

`prepare_egg_route(route)` cleanly transforms a copy of the `Route` in memory (never mutating
the user's saved `routes.json`):
- Collapses short non-collect `walk` stubs (<= 30m) immediately preceding a `fly` segment while
  preserving every `teleport_id` (transferring it onto the following `fly` segment);
- Simplifies dense `fly` segments to smooth >= 7m cruise waypoints while preserving start,
  end, sharp corners, and remapping every `AltitudeEvent` to its nearest kept waypoint.
"""

from __future__ import annotations

import math
from typing import Any

from .contracts import map_transform, wrap_deg
from .navigator import AltitudeEvent, Route, RouteSegment, Waypoint
from .route_policy import is_chest_route, is_egg_route


def _path_length_world(region: str, waypoints: tuple[Waypoint, ...] | list[Waypoint]) -> float:
    if len(waypoints) < 2:
        return 0.0
    tf = map_transform(region)
    pts = [tf.canvas_to_world(w.x, w.y) for w in waypoints]
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def _simplify_fly_segment(
    region: str,
    seg: RouteSegment,
    *,
    min_step_world: float = 7.5,
    corner_deg: float = 35.0,
) -> RouteSegment:
    wps = list(seg.waypoints)
    n = len(wps)
    if n <= 3:
        return seg
    tf = map_transform(region)
    pts_w = [tf.canvas_to_world(w.x, w.y) for w in wps]

    kept_idx: list[int] = [0]
    last_i = 0
    prev_dir: float | None = None

    for i in range(1, n - 1):
        d_kept = math.dist(pts_w[last_i], pts_w[i])
        if d_kept < min_step_world:
            continue
        dx_in = pts_w[i][0] - pts_w[last_i][0]
        dy_in = pts_w[i][1] - pts_w[last_i][1]
        in_dir = math.degrees(math.atan2(dy_in, dx_in))
        dx_out = pts_w[i + 1][0] - pts_w[i][0]
        dy_out = pts_w[i + 1][1] - pts_w[i][1]
        out_dir = math.degrees(math.atan2(dy_out, dx_out)) if math.hypot(dx_out, dy_out) >= 0.5 else in_dir
        is_corner = prev_dir is not None and abs(wrap_deg(out_dir - in_dir)) >= corner_deg
        if d_kept >= 14.0 or is_corner:
            kept_idx.append(i)
            last_i = i
            prev_dir = out_dir
        elif d_kept >= min_step_world:
            kept_idx.append(i)
            last_i = i
            prev_dir = out_dir

    # Always preserve the exact segment endpoint (replace previous if within 4m to avoid tail jitter).
    if kept_idx[-1] != n - 1:
        if len(kept_idx) >= 2 and math.dist(pts_w[kept_idx[-1]], pts_w[n - 1]) < 4.0:
            kept_idx[-1] = n - 1
        else:
            kept_idx.append(n - 1)

    new_wps = list(wps[i] for i in kept_idx)

    # Remap any recorded altitude events cleanly to the nearest kept waypoint index.
    def _remap(old_idx: int | None) -> int | None:
        if old_idx is None:
            return None
        best_new = 0
        best_diff = abs(kept_idx[0] - old_idx)
        for ni, oi in enumerate(kept_idx):
            diff = abs(oi - old_idx)
            if diff < best_diff:
                best_diff = diff
                best_new = ni
        return best_new

    new_alts = [
        AltitudeEvent(
            kind=ev.kind,
            x=ev.x,
            y=ev.y,
            at_waypoint=_remap(ev.at_waypoint),
            end_waypoint=_remap(ev.end_waypoint),
            end_scene=ev.end_scene,
            duration=ev.duration,
        )
        for ev in seg.altitude_events
    ]

    return RouteSegment(
        index=seg.index,
        mode=seg.mode,
        action=seg.action,
        waypoints=new_wps,
        altitude_events=new_alts,
        scan_dirs=seg.scan_dirs,
        timeout_sec=seg.timeout_sec,
        teleport_id=seg.teleport_id,
        jump_waypoints=[],
    )


def prepare_egg_route(route: Route) -> Route:
    """Return a cleaned in-memory copy of a recorded egg or random-chest route for smooth execution."""
    if not (is_egg_route(route) or is_chest_route(route)) or not route.is_v2:
        return route

    ordered = list(route.ordered_segments())
    if not ordered:
        return route

    # Pass 1: Collapse consecutive short non-collect walk stubs (<= 30m) immediately before a fly segment.
    # Transfer any `teleport_id` from the collapsed stub(s) onto the following fly segment.
    merged: list[RouteSegment] = []
    pending_tp: str | None = None
    i = 0
    while i < len(ordered):
        seg = ordered[i]
        # Look ahead: is there a run of 1+ short `walk move` stubs ending directly in a `fly` segment?
        if seg.mode == "walk" and seg.action == "move":
            j = i
            total_len = 0.0
            stub_tp: str | None = pending_tp
            can_collapse = True
            while j < len(ordered) and ordered[j].mode == "walk" and ordered[j].action == "move":
                s_len = _path_length_world(route.region, ordered[j].waypoints)
                total_len += s_len
                if ordered[j].teleport_id:
                    stub_tp = ordered[j].teleport_id
                if total_len > 30.0:
                    can_collapse = False
                    break
                j += 1
            if can_collapse and j < len(ordered) and ordered[j].mode == "fly":
                # Drop the short walk fidgeting stub(s) and carry their teleport_id to the fly segment!
                pending_tp = stub_tp
                i = j
                continue

        # Carry over any pending teleport_id onto this segment if it doesn't already have one.
        if pending_tp and not seg.teleport_id:
            seg = RouteSegment(
                index=seg.index,
                mode=seg.mode,
                action=seg.action,
                waypoints=seg.waypoints,
                altitude_events=seg.altitude_events,
                scan_dirs=seg.scan_dirs,
                timeout_sec=seg.timeout_sec,
                teleport_id=pending_tp,
                jump_waypoints=seg.jump_waypoints,
            )
        pending_tp = None
        merged.append(seg)
        i += 1

    # Pass 2: On egg/chest routes, promote long on-foot legs (> 20m) to high-altitude flight so
    # the bot never trudges 30–115m on foot across cities/fields when it has a flying mount.
    # Short approaches (<= 20m) and adjacent pairs (e.g. 2-4m between paired chests) stay walk.
    promoted: list[RouteSegment] = []
    for seg in merged:
        if seg.mode == "walk" and _path_length_world(route.region, seg.waypoints) > 20.0:
            seg = RouteSegment(
                index=seg.index,
                mode="fly",
                action=seg.action,
                waypoints=seg.waypoints,
                altitude_events=seg.altitude_events,
                scan_dirs=seg.scan_dirs,
                timeout_sec=seg.timeout_sec,
                teleport_id=seg.teleport_id,
                jump_waypoints=[],
            )
        promoted.append(seg)

    # Pass 3: Simplify dense flight segments and re-index segments sequentially.
    cleaned_segs: list[RouteSegment] = []
    flat_wps: list[Waypoint] = []
    for new_idx, seg in enumerate(promoted):
        s2 = _simplify_fly_segment(route.region, seg) if seg.mode == "fly" else seg
        s2 = RouteSegment(
            index=new_idx,
            mode=s2.mode,
            action=s2.action,
            waypoints=s2.waypoints,
            altitude_events=s2.altitude_events,
            scan_dirs=s2.scan_dirs,
            timeout_sec=s2.timeout_sec,
            teleport_id=s2.teleport_id,
            jump_waypoints=s2.jump_waypoints,
        )
        cleaned_segs.append(s2)
        flat_wps.extend(s2.waypoints)

    if not cleaned_segs or not flat_wps:
        return route

    return Route(
        id=route.id,
        name=route.name,
        region=route.region,
        waypoints=list(flat_wps),
        loop=route.loop,
        type=route.type,
        start_teleport_id=route.start_teleport_id,
        start_teleport_steps=list(route.start_teleport_steps),
        segments=list(cleaned_segs),
        is_v2=True,
    )


prepare_collection_route = prepare_egg_route
