"""Keep a stable marker ID across repeat egg sightings, including reordered slots."""
import math
import sqlite3
from pathlib import Path


def project_eggs(egg, locator, image, ts):
    hits = getattr(egg, "minimap_hits", ())
    circle = getattr(locator, "circle", None)
    tracker = getattr(locator, "tracker", None)
    match = getattr(tracker, "last", None)
    if not hits or not circle or match is None:
        return ()
    fix = locator.last_fix()
    if not fix or fix.region != match.region or abs(ts-fix.ts) > .4:
        return ()
    cx, cy, radius = circle
    if radius <= 0 or not 1 <= match.scale <= 3:
        return ()
    # geo_locator normalizes the north-up minimap radius to 123 before matching.
    factor = image.shape[0]/720
    scale = 123 * match.scale / radius
    points = []
    for hit in hits:
        point = None
        if hit:
            dx, dy = hit[0]*factor-cx, hit[1]*factor-cy
            if math.hypot(dx,dy) < radius*.84:  # clipped rim arrows are bearings only
                x,y = fix.x+dx*scale, fix.y+dy*scale
                if 0 <= x <= 8192 and 0 <= y <= 8192:
                    point = (fix.region, round(x,1), round(y,1))
        points.append(point)
    return tuple(points)


def record_egg(db_path, payload, pose, point, reserved):
    from .star_markers import (_active_uid, _marker_from_payload, _star_auto_record_enabled,
                               STAR_MARKERS_SQL, STAR_MARKERS_INDEX_SQL, parse_wall_time)
    if not db_path or not pose:
        return payload
    if point and point[0] == pose[0]:
        payload.update(mapX=point[1],mapY=point[2],eggLocated=True)
    marker = _marker_from_payload(payload)
    if not marker:
        return dict(payload, duplicate=True)
    path=Path(db_path)
    path.parent.mkdir(exist_ok=True,parents=True)
    conn=sqlite3.connect(path,timeout=5)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _star_auto_record_enabled(conn):
                return dict(payload, duplicate=True)
            conn.execute(STAR_MARKERS_SQL)
            conn.execute(STAR_MARKERS_INDEX_SQL)
            conn.execute("""CREATE TABLE IF NOT EXISTS egg_fixes(
                marker_id INTEGER PRIMARY KEY, samples INTEGER NOT NULL)""")
            uid=marker["uid"] or _active_uid(conn)
            region, day = marker["region"],marker["gameDay"]
            x,y = marker["x"],marker["y"]
            exact=bool(payload.get("eggLocated"))
            candidates=[]
            for mid,ex,ey,at,samples in conn.execute("""
                SELECT m.id,m.x,m.y,m.detected_at,coalesce(f.samples,0)
                FROM star_map_markers m LEFT JOIN egg_fixes f ON f.marker_id=m.id
                WHERE m.uid=? AND m.game_day=? AND m.region=? AND m.route_id LIKE 'egg:%'
                """,(uid,day,region)):
                if mid in reserved:
                    continue
                distance=math.hypot(ex-x,ey-y)
                age=abs((marker["_when"]-parse_wall_time(at)).total_seconds())
                # Both positions resolved: allow ~10 m of jitter, not a whole radar radius.
                if samples and exact:
                    limit = 10*8192/{"xysg":2100,"fls":2500,"xll":1400}.get(region,2500)
                elif samples or exact:
                    limit = 260
                else:
                    limit = 650 if age<=120 else 450
                if distance<=limit:
                    candidates.append((0 if samples and exact else 1,distance,mid,ex,ey,samples))
            if candidates:
                _,_,mid,ex,ey,samples=min(candidates)
                if exact:
                    n=min(samples,7)
                    x,y=round((ex*n+x)/(n+1),1),round((ey*n+y)/(n+1),1)
                    conn.execute("UPDATE star_map_markers SET x=?,y=?,score=max(score,?) WHERE id=?",
                                 (x,y,marker["score"],mid))
                else:
                    x,y=ex,ey
                payload.update(duplicate=True,mapX=x,mapY=y)
            else:
                mid=conn.execute("""INSERT INTO star_map_markers
                    (uid,game_day,region,x,y,score,route_id,route_name,detected_at)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (uid,day,region,x,y,marker["score"],marker["routeId"],marker["routeName"],marker["detectedAt"])).lastrowid
                samples=0
            if exact:
                conn.execute("INSERT OR REPLACE INTO egg_fixes(marker_id,samples) VALUES(?,?)",(mid,samples+1))
            reserved.add(mid)
            payload["markerId"]=mid
        return payload
    finally:
        conn.close()
