"""Star-marker payload helpers, local SQLite mirror and per-run collection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
from typing import Any

GAME_TZ = timezone(timedelta(hours=8))
DEDUP_DISTANCE = 120.0
SHINY_RADAR_DEDUP_DISTANCE = 650.0  # ~165m on 8192 map: covers flying past one shiny (e.g. 61m -> 88m)
SHINY_SAME_DAY_DEDUP_DISTANCE = 650.0  # ~170-200m across 8192 map: covers same shiny spotted ~130m from opposite sides across chest + sweep runs
EGG_RADAR_DEDUP_DISTANCE = 650.0    # ~165m on 8192 map: covers flying past one Kibo egg nest over 4-15s
SAME_DAY_SPATIAL_DEDUP_DISTANCE = 450.0  # ~135m on 8192 map: same unpicked egg revisited later in the same game_day
DEDUP_WINDOW_SEC = 120.0

STAR_MARKERS_SQL = """
CREATE TABLE IF NOT EXISTS star_map_markers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL DEFAULT 'default',
    game_day TEXT NOT NULL,
    region TEXT NOT NULL,
    x REAL NOT NULL,
    y REAL NOT NULL,
    score REAL NOT NULL DEFAULT 0,
    route_id TEXT NOT NULL DEFAULT '',
    route_name TEXT NOT NULL DEFAULT '',
    detected_at TEXT NOT NULL,
    evidence_path TEXT NOT NULL DEFAULT ''
)
"""
STAR_MARKERS_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_star_map_markers_uid_day "
    "ON star_map_markers(uid, game_day)"
)
MAP_COVERAGE_SQL = """
CREATE TABLE IF NOT EXISTS map_coverage (
    region TEXT PRIMARY KEY,
    game_day TEXT NOT NULL,
    mount_radius REAL NOT NULL DEFAULT 55.0,
    strokes_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""
EGG_SILENT_TRACKS_SQL = """
CREATE TABLE IF NOT EXISTS egg_silent_tracks (
    uid TEXT NOT NULL DEFAULT 'default',
    game_day TEXT NOT NULL,
    region TEXT NOT NULL,
    points_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (uid, game_day, region)
)
"""


def parse_wall_time(value: Any) -> datetime:
    """Parse RFC3339 strings / epoch numbers into an aware UTC datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds > 1e12:
            seconds /= 1000.0
        dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            dt = datetime.now(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def wall_now() -> datetime:
    return datetime.now(timezone.utc)


def wall_iso(when: datetime | None = None) -> str:
    return (when or wall_now()).astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def game_day_for(when: datetime | str | float | None = None) -> str:
    dt = parse_wall_time(when if when is not None else wall_now())
    return (dt.astimezone(GAME_TZ) - timedelta(hours=4)).strftime("%Y-%m-%d")


def resolve_star_pose(ctx: Any = None, locator: Any = None, route_region: str = "") -> tuple[str, float, float] | None:
    """Read the current 8192-space position from ctx.pose or locator.last_fix()."""
    pose = getattr(ctx, "pose", None) if ctx is not None else None
    fix = None
    if locator is not None:
        try:
            fix = locator.last_fix()
        except Exception:
            fix = None
    if pose is not None and getattr(pose, "x", None) is not None and getattr(pose, "y", None) is not None:
        region = str(getattr(fix, "region", "") or route_region or "unknown")
        x, y = float(pose.x), float(pose.y)
    elif fix is not None and getattr(fix, "x", None) is not None and getattr(fix, "y", None) is not None:
        region = str(getattr(fix, "region", "") or route_region or "unknown")
        x, y = float(fix.x), float(fix.y)
    else:
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return region, round(x, 1), round(y, 1)


def enrich_star_payload(
    payload: dict,
    *,
    pose: tuple[str, float, float] | None,
    route_id: str = "",
    route_name: str = "",
    detected_at: Any = None,
) -> dict:
    out = dict(payload)
    when = parse_wall_time(detected_at) if detected_at is not None else wall_now()
    out["score"] = float(out.get("score") or 0.0)
    out["routeId"] = str(route_id or out.get("routeId") or "")
    out["routeName"] = str(route_name or out.get("routeName") or "")
    out["detectedAt"] = wall_iso(when)
    out["gameDay"] = game_day_for(when)
    if pose is not None:
        region, x, y = pose
        out["region"] = str(region)
        out["mapX"] = x
        out["mapY"] = y
    return out


def _marker_from_payload(payload: dict) -> dict | None:
    try:
        x, y = float(payload.get("mapX")), float(payload.get("mapY"))
    except (TypeError, ValueError):
        return None
    region = str(payload.get("region") or "").strip()
    if not region or not (math.isfinite(x) and math.isfinite(y)):
        return None
    when = parse_wall_time(payload.get("detectedAt"))
    return {
        "uid": str(payload.get("uid") or "").strip() or None,
        "gameDay": game_day_for(when),
        "region": region,
        "x": round(x, 1),
        "y": round(y, 1),
        "score": float(payload.get("score") or 0.0),
        "routeId": str(payload.get("routeId") or ""),
        "routeName": str(payload.get("routeName") or ""),
        "detectedAt": wall_iso(when),
        "evidencePath": str(payload.get("evidencePath") or ""),
        "_when": when,
    }


def _active_uid(conn: sqlite3.Connection) -> str:
    try:
        row = conn.execute("SELECT value_json FROM kv_settings WHERE key = 'app_settings'").fetchone()
        if row:
            raw = json.loads(row[0]).get("activeUid")
            if isinstance(raw, str) and raw.strip():
                return raw.strip()
    except Exception:
        pass
    return "default"


def _is_duplicate(
    existing: list[tuple],
    x: float,
    y: float,
    when: datetime,
    *,
    max_dist: float = DEDUP_DISTANCE,
    max_sec: float = DEDUP_WINDOW_SEC,
    same_day_dist: float = SAME_DAY_SPATIAL_DEDUP_DISTANCE,
) -> bool:
    for ex, ey, raw_at in existing:
        dist = math.hypot(float(ex) - x, float(ey) - y)
        delta = abs((when - parse_wall_time(raw_at)).total_seconds())
        if delta <= max_sec and dist <= max_dist:
            return True
        if same_day_dist > 0 and dist <= same_day_dist:
            return True
    return False


def _marker_group(route_id: str, screen_count: int | None = None) -> tuple[str, float, float]:
    """Return ``(dedup_group_key, flyby_dedup_dist, same_day_dedup_dist)``.

    Multi-marker simultaneous detections already carry distinct slot keys (`egg:` vs `egg:2:`,
    `''` vs `shiny:2:`), so two genuinely simultaneous eggs/shinies on one frame never block each
    other. Every egg slot keeps the full 650u radar dedup radius + 450u same-day spatial dedup so
    flying past or looping back to a 2–3 egg nest never multiplies into 10–16 duplicate rows.
    """
    if route_id.startswith("egg:"):
        grp = route_id[:6] if (route_id[4:5] in tuple("23456789") and route_id[5:6] == ":") else "egg:"
        return grp, EGG_RADAR_DEDUP_DISTANCE, SAME_DAY_SPATIAL_DEDUP_DISTANCE
    grp = (
        route_id[:8]
        if (route_id.startswith("shiny:") and route_id[6:7] in tuple("23456789") and route_id[7:8] == ":")
        else ""
    )
    if screen_count is not None:
        return grp, SHINY_RADAR_DEDUP_DISTANCE, SHINY_SAME_DAY_DEDUP_DISTANCE
    return grp, DEDUP_DISTANCE, 0.0


def _is_db_duplicate(db_path: Path | str | None, payload: dict, *, uid: str | None = None) -> bool:
    if not db_path:
        return False
    marker = _marker_from_payload(payload)
    if marker is None:
        return False
    path = Path(db_path)
    if not path.is_file():
        return False
    conn = sqlite3.connect(str(path), timeout=3.0)
    try:
        conn.execute(STAR_MARKERS_SQL)
        target_uid = uid or marker["uid"] or _active_uid(conn)
        sc = payload.get("screenCount")
        group, max_dist, same_day_dist = _marker_group(marker["routeId"], int(sc) if isinstance(sc, int) else None)
        rows = conn.execute(
            """SELECT x, y, detected_at FROM star_map_markers
               WHERE uid = ? AND region = ? AND game_day = ?
               AND CASE
                   WHEN route_id GLOB 'egg:[2-9]:*' THEN substr(route_id,1,6)
                   WHEN route_id LIKE 'egg:%' THEN 'egg:'
                   WHEN route_id GLOB 'shiny:[2-9]:*' THEN substr(route_id,1,8)
                   ELSE ''
               END = ?""",
            (target_uid, marker["region"], marker["gameDay"], group),
        ).fetchall()
        return _is_duplicate(rows, marker["x"], marker["y"], marker["_when"], max_dist=max_dist, same_day_dist=same_day_dist)
    except Exception:
        return False
    finally:
        conn.close()


def append_map_coverage_stroke(
    db_path: Path | str | None,
    region: str,
    x: float,
    y: float,
    *,
    min_dist_canvas: float = 45.0,
    default_radius_m: float = 55.0,
    when: Any = None,
) -> bool:
    """Append a live exploration coverage circle into ``map_coverage`` for the current game day."""
    reg = str(region or "").strip().lower()
    if not db_path or reg not in ("xysg", "fls", "xll"):
        return False
    if not (math.isfinite(x) and math.isfinite(y)):
        return False
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    today = game_day_for(when)
    rx, ry = round(float(x), 1), round(float(y), 1)
    conn = sqlite3.connect(str(path), timeout=3.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(MAP_COVERAGE_SQL)
        row = conn.execute(
            "SELECT game_day, mount_radius, strokes_json FROM map_coverage WHERE region = ?",
            (reg,),
        ).fetchone()
        mount_radius = float(default_radius_m)
        strokes: list[dict[str, float]] = []
        if row is not None:
            stored_day, stored_radius, raw_json = row
            if isinstance(stored_radius, (int, float)) and math.isfinite(float(stored_radius)) and float(stored_radius) > 0:
                mount_radius = float(stored_radius)
            if str(stored_day) == today:
                try:
                    parsed = json.loads(raw_json or "[]")
                    if isinstance(parsed, list):
                        strokes = [s for s in parsed if isinstance(s, dict)]
                except Exception:
                    strokes = []
        if strokes:
            last = strokes[-1]
            try:
                lx, ly = float(last.get("x", 0.0)), float(last.get("y", 0.0))
                if math.hypot(rx - lx, ry - ly) < float(min_dist_canvas):
                    return False
            except (TypeError, ValueError):
                pass
        strokes.append({"x": rx, "y": ry, "radiusM": mount_radius})
        conn.execute(
            """INSERT INTO map_coverage (region, game_day, mount_radius, strokes_json, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(region) DO UPDATE SET
                 game_day = excluded.game_day,
                 mount_radius = excluded.mount_radius,
                 strokes_json = excluded.strokes_json,
                 updated_at = excluded.updated_at
               WHERE excluded.game_day >= map_coverage.game_day""",
            (reg, today, mount_radius, json.dumps(strokes, ensure_ascii=False), wall_iso(parse_wall_time(when) if when is not None else None)),
        )
        conn.commit()
        return True
    except Exception:
        return False
    finally:
        conn.close()


def append_silent_egg_track(
    db_path: Path | str | None,
    region: str,
    x: float,
    y: float,
    *,
    min_dist_canvas: float = 32.0,
    max_points_per_day: int = 12000,
    when: Any = None,
) -> bool:
    """Silently append a visited 8192-canvas coordinate for today's 80m egg-hunt subtraction."""
    reg = str(region or "").strip().lower()
    if not db_path or reg not in ("xysg", "fls", "xll"):
        return False
    if not (math.isfinite(x) and math.isfinite(y)):
        return False
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    today = game_day_for(when)
    rx, ry = round(float(x), 1), round(float(y), 1)
    conn = sqlite3.connect(str(path), timeout=3.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(EGG_SILENT_TRACKS_SQL)
        uid = _active_uid(conn)
        row = conn.execute(
            "SELECT points_json FROM egg_silent_tracks WHERE uid = ? AND game_day = ? AND region = ?",
            (uid, today, reg),
        ).fetchone()
        points: list[list[float]] = []
        if row is not None and row[0]:
            try:
                parsed = json.loads(row[0])
                if isinstance(parsed, list):
                    points = [p for p in parsed if isinstance(p, (list, tuple)) and len(p) >= 2]
            except Exception:
                points = []
        if len(points) >= int(max_points_per_day):
            return False
        if points:
            try:
                lx, ly = float(points[-1][0]), float(points[-1][1])
                if math.hypot(rx - lx, ry - ly) < float(min_dist_canvas):
                    return False
            except (TypeError, ValueError):
                pass
        points.append([rx, ry])
        conn.execute(
            """INSERT INTO egg_silent_tracks (uid, game_day, region, points_json, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(uid, game_day, region) DO UPDATE SET
                 points_json = excluded.points_json,
                 updated_at = excluded.updated_at""",
            (uid, today, reg, json.dumps(points, separators=(",", ":")),
             wall_iso(parse_wall_time(when) if when is not None else None)),
        )
        conn.execute("DELETE FROM egg_silent_tracks WHERE game_day < ?", (today,))
        conn.commit()
        return True
    except Exception:
        return False
    finally:
        conn.close()


def _star_auto_record_enabled(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("SELECT value_json FROM kv_settings WHERE key = 'star_auto_record'").fetchone()
        if row and row[0]:
            parsed = json.loads(row[0])
            if isinstance(parsed, dict) and isinstance(parsed.get("enabled"), bool):
                return bool(parsed["enabled"])
            if isinstance(parsed, bool):
                return bool(parsed)
    except Exception:
        pass
    return True


def persist_star_marker(db_path: Path | str | None, payload: dict, *, uid: str | None = None) -> bool:
    """Mirror a marker into SQLite; nearby points within 60 s are ignored."""
    if not db_path:
        return False
    marker = _marker_from_payload(payload)
    if marker is None:
        return False
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    try:
        if not _star_auto_record_enabled(conn):
            return False
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(STAR_MARKERS_SQL)
        try:
            conn.execute("ALTER TABLE star_map_markers ADD COLUMN evidence_path TEXT NOT NULL DEFAULT ''")
        except sqlite3.OperationalError:
            pass
        conn.execute(STAR_MARKERS_INDEX_SQL)
        target_uid = uid or marker["uid"] or _active_uid(conn)
        sc = payload.get("screenCount")
        group, max_dist, same_day_dist = _marker_group(marker["routeId"], int(sc) if isinstance(sc, int) else None)
        rows = conn.execute(
            """SELECT x, y, detected_at FROM star_map_markers
               WHERE uid = ? AND region = ? AND game_day = ?
               AND CASE
                   WHEN route_id GLOB 'egg:[2-9]:*' THEN substr(route_id,1,6)
                   WHEN route_id LIKE 'egg:%' THEN 'egg:'
                   WHEN route_id GLOB 'shiny:[2-9]:*' THEN substr(route_id,1,8)
                   ELSE ''
               END = ?""",
            (target_uid, marker["region"], marker["gameDay"], group),
        ).fetchall()
        if _is_duplicate(rows, marker["x"], marker["y"], marker["_when"], max_dist=max_dist, same_day_dist=same_day_dist):
            return False
        conn.execute(
            """INSERT INTO star_map_markers
               (uid, game_day, region, x, y, score, route_id, route_name, detected_at, evidence_path)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (target_uid, marker["gameDay"], marker["region"], marker["x"], marker["y"],
             marker["score"], marker["routeId"], marker["routeName"], marker["detectedAt"],
             marker["evidencePath"]),
        )
        if marker["evidencePath"]:
            try:
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS star_calendar_snapshots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        uid TEXT NOT NULL DEFAULT 'default',
                        game_day TEXT NOT NULL,
                        region TEXT NOT NULL,
                        marker_count INTEGER NOT NULL DEFAULT 0,
                        file_path TEXT NOT NULL,
                        route_name TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    )"""
                )
                label = f"{marker['routeName']} · 星彩证据截图" if marker["routeName"] else "星彩证据截图"
                ev_path = str(marker["evidencePath"])
                if ev_path.startswith("\\\\?\\"):
                    ev_path = ev_path[4:]
                conn.execute(
                    """CREATE UNIQUE INDEX IF NOT EXISTS idx_star_calendar_snapshots_uid_path
                       ON star_calendar_snapshots(uid, file_path)"""
                )
                conn.execute(
                    """INSERT OR IGNORE INTO star_calendar_snapshots
                       (uid, game_day, region, marker_count, file_path, route_name, created_at)
                       VALUES (?, ?, ?, 1, ?, ?, ?)""",
                    (target_uid, marker["gameDay"], marker["region"], ev_path, label, marker["detectedAt"]),
                )
            except Exception:
                pass
        conn.commit()
        return True
    finally:
        conn.close()


def is_minimap_copy(frame, x, y) -> bool:
    """Only use the on-screen candidate center, never player/world coordinates."""
    if x is None or y is None or getattr(frame, "ndim", 0) < 2:
        return False
    try:
        from engine.geo_locator import prior_circle
    except ImportError:
        from geo_locator import prior_circle
    mx, my, radius = prior_circle(frame.shape[1], frame.shape[0])
    return (float(x)-mx)**2 + (float(y)-my)**2 <= (radius*1.08)**2


def prepare_star_payload(
    base: dict,
    *,
    pose: tuple[str, float, float] | None,
    route_id: str = "",
    route_name: str = "",
    db_path: Path | str | None = None,
    session: "StarRunSession | None" = None,
    detected_at: Any = None,
    frame: Any = None,
    snapshot_dir: Path | str | None = None,
    egg_point=None, egg_reserved=None,
) -> dict:
    payload = enrich_star_payload(base, pose=pose, route_id=route_id, route_name=route_name, detected_at=detected_at)
    if egg_reserved is not None and payload["routeId"].startswith("egg:"):
        from .egg_fixes import record_egg
        return record_egg(db_path, payload, pose, egg_point, egg_reserved)
    if not payload["routeId"].startswith("egg:") and is_minimap_copy(frame, payload.get("x"), payload.get("y")):
        return {**payload, "duplicate": True, "minimapExcluded": True}
    # Check duplicate BEFORE saving the full evidence PNG so flying past the same shiny
    # (e.g. 61m -> 88m) never creates a duplicate evidence screenshot on disk!
    is_dup = pose is not None and db_path and _is_db_duplicate(db_path, payload)
    if is_dup:
        payload["duplicate"] = True
        return payload
    if frame is not None and not payload.get("evidencePath") and not str(payload.get("routeId", "")).startswith("egg:"):
        try:
            from .star_snapshot import save_shiny_evidence_crop
            ev = save_shiny_evidence_crop(
                frame,
                cx=payload.get("x"),
                cy=payload.get("y"),
                region=str(payload.get("region") or (pose[0] if pose else "xysg")),
                route_name=payload.get("routeName", ""),
                game_day=payload.get("gameDay"),
                output_dir=snapshot_dir,
                db_path=db_path,
                map_x=payload.get("mapX"),
                map_y=payload.get("mapY"),
            )
            if ev and ev.get("filePath"):
                payload["evidencePath"] = ev["filePath"]
        except Exception:
            pass
    if pose is not None and db_path:
        try:
            saved = persist_star_marker(db_path, payload)
            if "survey:" in route_id:
                payload["surveySaved"] = saved
        except Exception:
            pass
    if session is not None:
        session.record(payload)
    return payload


def settle_route(db_path, session_id, markers):
    """Commit the run receipt and calendar entries in one transaction."""
    if not db_path or not session_id or not markers:
        return 0
    with sqlite3.connect(db_path) as conn:
        uid = _active_uid(conn)
        conn.execute("CREATE TABLE IF NOT EXISTS star_route_receipts(session_id TEXT PRIMARY KEY)")
        if not conn.execute("INSERT OR IGNORE INTO star_route_receipts VALUES (?)", (session_id,)).rowcount:
            return 0
        conn.executemany("""INSERT INTO star_detections
            (uid, region, pos_x, pos_y, confidence, game_day, detected_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [(uid, m["region"], m["x"], m["y"], m["score"], m["gameDay"], m["detectedAt"])
             for m in markers])
    return len(markers)


class StarRunSession:
    """Collects deduplicated markers for the end-of-run dated map snapshot."""

    def __init__(self) -> None:
        self.markers: list[dict] = []
        self.region = ""
        self.route_name = ""

    def record(self, payload: dict) -> bool:
        marker = _marker_from_payload(payload)
        if marker is None:
            return False
        when = marker.pop("_when")
        marker.pop("uid", None)
        sc = payload.get("screenCount")
        group, max_dist, same_day_dist = _marker_group(marker["routeId"], int(sc) if isinstance(sc, int) else None)
        same_group = [
            (m["x"], m["y"], m["detectedAt"])
            for m in self.markers
            if _marker_group(m["routeId"])[0] == group
        ]
        if _is_duplicate(same_group, marker["x"], marker["y"], when, max_dist=max_dist, same_day_dist=same_day_dist):
            return False
        self.markers.append(marker)
        self.region = marker["region"] or self.region
        self.route_name = marker["routeName"] or self.route_name
        return True
