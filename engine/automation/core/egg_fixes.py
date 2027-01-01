"""Keep a stable marker ID across repeat egg sightings, snapping to fixed egg nests."""
import json
import math
import sqlite3
from functools import lru_cache
from pathlib import Path

SNAP_EXACT_RADIUS_M = 55.0
SNAP_FALLBACK_RADIUS_M = 95.0
SAME_NEST_CANVAS_EPS = 24.0
REGION_MAP_METERS = {"xysg": 2100.0, "fls": 2500.0, "xll": 1400.0}


@lru_cache(maxsize=1)
def load_known_egg_nests() -> dict[str, tuple[tuple[str, float, float], ...]]:
    """Load canonical 8192-space fixed egg nest coordinates grouped by region."""
    cfg_dir = Path(__file__).resolve().parents[1] / "config"
    canvas_path = cfg_dir / "egg_nests_canvas.json"
    grouped: dict[str, list[tuple[str, float, float]]] = {}
    if canvas_path.is_file():
        items = json.loads(canvas_path.read_text(encoding="utf-8"))
        for item in items:
            reg = str(item.get("region") or "").strip()
            nid = str(item.get("id") or "").strip()
            if not reg or not nid:
                continue
            grouped.setdefault(reg, []).append(
                (nid, round(float(item["cx"]), 1), round(float(item["cy"]), 1))
            )
    else:
        raw_path = cfg_dir / "egg_nodes.json"
        if raw_path.is_file():
            from .contracts import map_transform

            data = json.loads(raw_path.read_text(encoding="utf-8"))
            for item in data.get("nodes", []):
                reg = str(item.get("region") or "").strip()
                nid = str(item.get("id") or "").strip()
                if not reg or not nid:
                    continue
                t = map_transform(reg)
                cx, cy = t.world_to_canvas(float(item["x"]), float(item["z"]))
                grouped.setdefault(reg, []).append((nid, round(float(cx), 1), round(float(cy), 1)))
    return {reg: tuple(items) for reg, items in grouped.items()}


def snap_egg_to_known_nest(
    region: str,
    x: float,
    y: float,
    *,
    exact: bool,
    exclude_nest_ids: set[str] | None = None,
) -> tuple[str, tuple[str, float, float] | None]:
    """Snap a raw egg detection to the nearest fixed egg nest in cataloged regions.

    Returns:
      ("matched", (nest_id, cx, cy)) when within snap radius of a known fixed nest;
      ("rejected", None) when the region has a fixed catalog but no nest is in range;
      ("uncataloged", None) for future maps without a fixed egg catalog yet.
    """
    catalog = load_known_egg_nests()
    nests = catalog.get(region)
    if not nests:
        return "uncataloged", None
    px_per_m = 8192.0 / REGION_MAP_METERS.get(region, 2500.0)
    limit_px = (SNAP_EXACT_RADIUS_M if exact else SNAP_FALLBACK_RADIUS_M) * px_per_m
    excluded = exclude_nest_ids or set()
    best: tuple[float, str, float, float] | None = None
    for nid, nx, ny in nests:
        if nid in excluded:
            continue
        dist = math.hypot(x - nx, y - ny)
        if dist <= limit_px and (best is None or dist < best[0]):
            best = (dist, nid, nx, ny)
    if best is None:
        return "rejected", None
    return "matched", (best[1], best[2], best[3])


def project_eggs(egg, locator, image, ts):
    hits = getattr(egg, "minimap_hits", ())
    circle = getattr(locator, "circle", None)
    tracker = getattr(locator, "tracker", None)
    match = getattr(tracker, "last", None)
    if not hits or not circle or match is None:
        return ()
    fix = locator.last_fix()
    if not fix or fix.region != match.region or abs(ts - fix.ts) > 0.4:
        return ()
    cx, cy, radius = circle
    if radius <= 0 or not 1 <= match.scale <= 3:
        return ()
    # geo_locator normalizes the north-up minimap radius to 123 before matching.
    factor = image.shape[0] / 720
    scale = 123 * match.scale / radius
    points = []
    for hit in hits:
        point = None
        if hit:
            dx, dy = hit[0] * factor - cx, hit[1] * factor - cy
            if math.hypot(dx, dy) < radius * 0.84:  # clipped rim arrows are bearings only
                x, y = fix.x + dx * scale, fix.y + dy * scale
                if 0 <= x <= 8192 and 0 <= y <= 8192:
                    point = (fix.region, round(x, 1), round(y, 1))
        points.append(point)
    return tuple(points)


def record_egg(db_path, payload, pose, point, reserved):
    from .star_markers import (
        _active_uid,
        _marker_from_payload,
        _star_auto_record_enabled,
        STAR_MARKERS_SQL,
        STAR_MARKERS_INDEX_SQL,
        parse_wall_time,
    )

    if not db_path or not pose:
        return payload
    if reserved is None:
        reserved = set()
    if point and point[0] == pose[0]:
        payload.update(mapX=point[1], mapY=point[2], eggLocated=True)
    marker = _marker_from_payload(payload)
    if not marker:
        return dict(payload, duplicate=True)

    region = marker["region"]
    exact = bool(payload.get("eggLocated"))
    reserved_nests = {
        item[5:] for item in reserved if isinstance(item, str) and item.startswith("nest:")
    }
    snap_status, snapped = snap_egg_to_known_nest(
        region, marker["x"], marker["y"], exact=exact, exclude_nest_ids=reserved_nests
    )
    if snap_status == "rejected":
        return dict(
            payload,
            duplicate=True,
            dropped=True,
            dropReason="outside_known_nests",
        )

    path = Path(db_path)
    path.parent.mkdir(exist_ok=True, parents=True)
    conn = sqlite3.connect(path, timeout=5)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _star_auto_record_enabled(conn):
                return dict(payload, duplicate=True)
            conn.execute(STAR_MARKERS_SQL)
            conn.execute(STAR_MARKERS_INDEX_SQL)
            conn.execute(
                """CREATE TABLE IF NOT EXISTS egg_fixes(
                marker_id INTEGER PRIMARY KEY, samples INTEGER NOT NULL)"""
            )
            uid = marker["uid"] or _active_uid(conn)
            day = marker["gameDay"]

            if snap_status == "matched" and snapped is not None:
                nest_id, nx, ny = snapped
                locked_route_id = f"egg:nest:{nest_id}"
                existing = None
                for mid, ex, ey, erid, samples in conn.execute(
                    """
                    SELECT m.id, m.x, m.y, m.route_id, coalesce(f.samples, 0)
                    FROM star_map_markers m LEFT JOIN egg_fixes f ON f.marker_id = m.id
                    WHERE m.uid = ? AND m.game_day = ? AND m.region = ? AND m.route_id LIKE 'egg:%'
                    """,
                    (uid, day, region),
                ):
                    if erid == locked_route_id or math.hypot(ex - nx, ey - ny) <= SAME_NEST_CANVAS_EPS:
                        existing = (mid, samples)
                        break
                if existing is not None:
                    mid, samples = existing
                    conn.execute(
                        "UPDATE star_map_markers SET x = ?, y = ?, score = max(score, ?), route_id = ? WHERE id = ?",
                        (nx, ny, marker["score"], locked_route_id, mid),
                    )
                    new_samples = samples + 1 if exact else max(samples, 1)
                    conn.execute(
                        "INSERT OR REPLACE INTO egg_fixes(marker_id, samples) VALUES(?, ?)",
                        (mid, new_samples),
                    )
                    reserved.add(mid)
                    reserved.add(f"nest:{nest_id}")
                    payload.update(
                        duplicate=True,
                        mapX=nx,
                        mapY=ny,
                        routeId=locked_route_id,
                        nestId=nest_id,
                        markerId=mid,
                        eggLocated=True,
                    )
                    return payload

                mid = conn.execute(
                    """INSERT INTO star_map_markers
                    (uid, game_day, region, x, y, score, route_id, route_name, detected_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        uid,
                        day,
                        region,
                        nx,
                        ny,
                        marker["score"],
                        locked_route_id,
                        marker["routeName"],
                        marker["detectedAt"],
                    ),
                ).lastrowid
                conn.execute(
                    "INSERT OR REPLACE INTO egg_fixes(marker_id, samples) VALUES(?, ?)",
                    (mid, 1),
                )
                reserved.add(mid)
                reserved.add(f"nest:{nest_id}")
                payload.update(
                    mapX=nx,
                    mapY=ny,
                    routeId=locked_route_id,
                    nestId=nest_id,
                    markerId=mid,
                    eggLocated=True,
                )
                return payload

            # Uncataloged future region: fall back to coordinate-based dedupe.
            x, y = marker["x"], marker["y"]
            candidates = []
            for mid, ex, ey, at, samples in conn.execute(
                """
                SELECT m.id, m.x, m.y, m.detected_at, coalesce(f.samples, 0)
                FROM star_map_markers m LEFT JOIN egg_fixes f ON f.marker_id = m.id
                WHERE m.uid = ? AND m.game_day = ? AND m.region = ? AND m.route_id LIKE 'egg:%'
                """,
                (uid, day, region),
            ):
                if mid in reserved:
                    continue
                distance = math.hypot(ex - x, ey - y)
                age = abs((marker["_when"] - parse_wall_time(at)).total_seconds())
                if samples and exact:
                    limit = 10 * 8192 / REGION_MAP_METERS.get(region, 2500.0)
                elif samples or exact:
                    limit = 260
                else:
                    limit = 650 if age <= 120 else 450
                if distance <= limit:
                    candidates.append((0 if samples and exact else 1, distance, mid, ex, ey, samples))
            if candidates:
                _, _, mid, ex, ey, samples = min(candidates)
                if exact:
                    n = min(samples, 7)
                    x, y = round((ex * n + x) / (n + 1), 1), round((ey * n + y) / (n + 1), 1)
                    conn.execute(
                        "UPDATE star_map_markers SET x = ?, y = ?, score = max(score, ?) WHERE id = ?",
                        (x, y, marker["score"], mid),
                    )
                else:
                    x, y = ex, ey
                payload.update(duplicate=True, mapX=x, mapY=y)
            else:
                mid = conn.execute(
                    """INSERT INTO star_map_markers
                    (uid, game_day, region, x, y, score, route_id, route_name, detected_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        uid,
                        day,
                        region,
                        x,
                        y,
                        marker["score"],
                        marker["routeId"],
                        marker["routeName"],
                        marker["detectedAt"],
                    ),
                ).lastrowid
                samples = 0
            if exact:
                conn.execute(
                    "INSERT OR REPLACE INTO egg_fixes(marker_id, samples) VALUES(?, ?)",
                    (mid, samples + 1),
                )
            reserved.add(mid)
            payload["markerId"] = mid
        return payload
    finally:
        conn.close()
