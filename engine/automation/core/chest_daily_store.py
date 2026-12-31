"""Game-day persistent progress store and route filter for Daily Random Chests.

Records every completed chest point (`opened` or confirmed `empty`) per `(game_day, route_id)`
using 04:00 BJT game-day boundaries. On any subsequent start (including "立即启动" or
Task Queue runs), already-completed chest points are filtered out in memory while
preserving each remaining group's required `teleport_id`, so the bot skips finished
sub-routes and goes straight to unchecked chest spots.
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
from typing import Any

from .navigator import Route, RouteSegment, Waypoint
from .star_markers import game_day_for

_BJT = timezone(timedelta(hours=8))


def chest_progress_path(routes_path: str | Path | None) -> Path | None:
    if not routes_path:
        return None
    return Path(routes_path).parent / "chest_daily_progress.json"


def _empty_store(day: str) -> dict[str, Any]:
    return {"gameDay": day, "routes": {}}


def load_chest_daily_store(
    routes_path: str | Path | None,
    *,
    day: str | None = None,
) -> dict[str, Any]:
    cur_day = day or game_day_for()
    path = chest_progress_path(routes_path)
    if path is None or not path.is_file():
        return _empty_store(cur_day)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and str(raw.get("gameDay", "")) == cur_day and isinstance(raw.get("routes"), dict):
            return raw
    except Exception:
        pass
    return _empty_store(cur_day)


def get_visited_chest_ordinals(
    routes_path: str | Path | None,
    route_id: str,
    *,
    day: str | None = None,
) -> dict[int, str]:
    """Return `{ordinal: outcome}` (`'opened'` or `'empty'`) for today's completed chest points."""
    store = load_chest_daily_store(routes_path, day=day)
    entry = store.get("routes", {}).get(str(route_id))
    if not isinstance(entry, dict):
        return {}
    visited = entry.get("visited")
    if not isinstance(visited, dict):
        return {}
    out: dict[int, str] = {}
    for k, v in visited.items():
        try:
            ord_idx = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, dict):
            outcome = str(v.get("outcome", "empty") or "empty")
        else:
            outcome = str(v or "empty")
        out[ord_idx] = outcome
    return out


def record_chest_point_done(
    routes_path: str | Path | None,
    route_id: str,
    ordinal: int,
    *,
    outcome: str = "opened",
    total_points: int | None = None,
    day: str | None = None,
) -> dict[str, Any] | None:
    """Atomically record a completed chest point for today's game day (04:00 BJT reset)."""
    path = chest_progress_path(routes_path)
    if path is None or ordinal <= 0:
        return None
    cur_day = day or game_day_for()
    store = load_chest_daily_store(routes_path, day=cur_day)
    routes_map = store.setdefault("routes", {})
    r_entry = routes_map.setdefault(str(route_id), {"visited": {}, "total": int(total_points or 0)})
    if not isinstance(r_entry.get("visited"), dict):
        r_entry["visited"] = {}
    if total_points is not None and int(total_points) > 0:
        r_entry["total"] = int(total_points)

    key = str(int(ordinal))
    prev = r_entry["visited"].get(key)
    # Never downgrade an 'opened' record to 'empty'
    if isinstance(prev, dict) and prev.get("outcome") == "opened" and outcome != "opened":
        outcome = "opened"
    r_entry["visited"][key] = {
        "outcome": str(outcome),
        "at": datetime.now(_BJT).isoformat(timespec="seconds"),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        return None
    visited_vals = list(r_entry["visited"].values())
    opened_cnt = sum(1 for v in visited_vals if isinstance(v, dict) and v.get("outcome") == "opened")
    empty_cnt = len(visited_vals) - opened_cnt
    return {
        "gameDay": cur_day,
        "routeId": str(route_id),
        "ordinal": int(ordinal),
        "outcome": str(outcome),
        "visitedCount": len(visited_vals),
        "openedCount": opened_cnt,
        "emptyCount": empty_cnt,
        "total": int(r_entry.get("total", 0) or 0),
    }


def clear_chest_daily_progress(
    routes_path: str | Path | None,
    route_id: str | None = None,
    *,
    day: str | None = None,
) -> bool:
    """Clear today's saved chest progress (for one route or all routes)."""
    path = chest_progress_path(routes_path)
    if path is None or not path.is_file():
        return False
    cur_day = day or game_day_for()
    store = load_chest_daily_store(routes_path, day=cur_day)
    if route_id is None:
        store["routes"] = {}
    else:
        store.get("routes", {}).pop(str(route_id), None)
    try:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def filter_unvisited_chest_route(
    route: Route,
    visited_ordinals: set[int] | dict[int, str],
) -> tuple[Route | None, dict[int, int], dict[str, int]]:
    """Return `(filtered_route_or_None, seg_index_to_ordinal, stats)` for a V2 chest route.

    Splits the route into chest units `[move..., collect #k]` and removes every unit whose
    1-based ordinal `k` is in `visited_ordinals`. Crucially, if the first chest after a
    teleport beacon was already completed today, that beacon's `teleport_id` is carried
    forward onto the first remaining chest in the same beacon group so navigation always
    teleports cleanly to the right anchor instead of flying blind from the previous region.
    """
    if not getattr(route, "is_v2", False):
        return route, {}, {"total": 0, "skipped": 0, "remaining": 0}
    ordered = list(route.ordered_segments())
    if not ordered:
        return route, {}, {"total": 0, "skipped": 0, "remaining": 0}

    visited_set = set(visited_ordinals.keys()) if isinstance(visited_ordinals, dict) else set(visited_ordinals)

    # Partition segments into chest units ending at each `collect` segment
    units: list[tuple[int, list[RouteSegment], str | None]] = []
    buf: list[RouteSegment] = []
    active_tp: str | None = getattr(route, "start_teleport_id", None) or None
    ordinal = 0
    trailing: list[RouteSegment] = []

    for seg in ordered:
        if getattr(seg, "teleport_id", None):
            active_tp = str(seg.teleport_id)
        buf.append(seg)
        if getattr(seg, "action", None) == "collect":
            ordinal += 1
            units.append((ordinal, list(buf), active_tp))
            buf = []
    if buf:
        trailing = list(buf)

    total = ordinal
    if total == 0:
        return route, {}, {"total": 0, "skipped": 0, "remaining": 0}

    kept_units = [u for u in units if u[0] not in visited_set]
    skipped = total - len(kept_units)
    if not kept_units:
        return None, {}, {"total": total, "skipped": skipped, "remaining": 0}

    # Rebuild segments & preserve teleport_id whenever we jump across skipped units or start a new beacon
    new_segs: list[RouteSegment] = []
    flat_wps: list[Waypoint] = []
    seg_to_ordinal: dict[int, int] = {}
    new_start_tp: str | None = getattr(route, "start_teleport_id", None)
    prev_kept_ord: int | None = None
    prev_kept_tp: str | None = None

    for idx_u, (orig_ord, u_segs, group_tp) in enumerate(kept_units):
        # Need an explicit teleport on this unit's first segment if:
        # - this is the first kept unit after skipping earlier units (or switching beacon group), AND
        # - this unit's first segment does not already declare a teleport_id.
        need_tp = False
        if idx_u == 0:
            if group_tp:
                new_start_tp = group_tp
            if orig_ord > 1 and group_tp:
                need_tp = True
        elif group_tp and (prev_kept_tp != group_tp or (prev_kept_ord is not None and orig_ord > prev_kept_ord + 1)):
            need_tp = True

        for local_i, seg in enumerate(u_segs):
            tp_id = seg.teleport_id
            if local_i == 0 and not tp_id and need_tp and group_tp:
                tp_id = group_tp
            # On the very first kept segment, avoid duplicating start_teleport_id if already set on route
            if len(new_segs) == 0 and tp_id and new_start_tp and tp_id == new_start_tp:
                pass
            new_idx = len(new_segs)
            rebuilt = RouteSegment(
                index=new_idx,
                mode=seg.mode,
                action=seg.action,
                waypoints=list(seg.waypoints),
                altitude_events=list(seg.altitude_events),
                scan_dirs=seg.scan_dirs,
                timeout_sec=seg.timeout_sec,
                teleport_id=tp_id,
                jump_waypoints=list(seg.jump_waypoints),
                calibrated=bool(getattr(seg, "calibrated", False)),
            )
            new_segs.append(rebuilt)
            flat_wps.extend(rebuilt.waypoints)
            if rebuilt.action == "collect":
                seg_to_ordinal[new_idx] = orig_ord

        prev_kept_ord = orig_ord
        prev_kept_tp = group_tp

    for seg in trailing:
        new_idx = len(new_segs)
        rebuilt = RouteSegment(
            index=new_idx,
            mode=seg.mode,
            action=seg.action,
            waypoints=list(seg.waypoints),
            altitude_events=list(seg.altitude_events),
            scan_dirs=seg.scan_dirs,
            timeout_sec=seg.timeout_sec,
            teleport_id=seg.teleport_id,
            jump_waypoints=list(seg.jump_waypoints),
            calibrated=bool(getattr(seg, "calibrated", False)),
        )
        new_segs.append(rebuilt)
        flat_wps.extend(rebuilt.waypoints)

    filtered = Route(
        id=route.id,
        name=route.name,
        region=route.region,
        waypoints=flat_wps,
        loop=route.loop,
        type=route.type,
        start_teleport_id=new_start_tp,
        start_teleport_steps=list(getattr(route, "start_teleport_steps", ()) or ()),
        segments=new_segs,
        is_v2=True,
    )
    return filtered, seg_to_ordinal, {"total": total, "skipped": skipped, "remaining": len(kept_units)}
