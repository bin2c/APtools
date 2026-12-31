"""Offline egg search planning. No input events or game writes."""
from collections import defaultdict
from pathlib import Path
import heapq
import json
import math
import sqlite3

from .contracts import map_transform
from .anchor_catalog import default_anchor_catalog
from .star_markers import _active_uid, game_day_for

CATALOG = Path(__file__).resolve().parents[1] / "config" / "egg_nodes.json"
EGG_SILENT_EXCLUDE_RADIUS_M = 80.0
EGG_SEGMENT_MAX_JUMP_M = 140.0


def load_nodes():
    return json.loads(CATALOG.read_text(encoding="utf8"))["nodes"]


def _dist_point_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _unpack_track_point(entry, default_radius_m: float):
    if isinstance(entry, dict):
        return (
            float(entry["x"]),
            float(entry["y"]),
            min(float(entry.get("radiusM", default_radius_m)), default_radius_m),
        )
    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
        r = float(entry[2]) if len(entry) >= 3 else default_radius_m
        return float(entry[0]), float(entry[1]), min(r, default_radius_m)
    return None


def _track_covers_point(x: float, y: float, track, scale: float, max_radius_m: float = EGG_SILENT_EXCLUDE_RADIUS_M) -> bool:
    """Return True if (x, y) in 8192 canvas coords lies within `max_radius_m` (default 80m)
    of any visited point or continuous movement segment (teleport jumps > 140m are not bridged)."""
    if not track:
        return False
    max_jump_px = EGG_SEGMENT_MAX_JUMP_M * scale
    prev_xy: tuple[float, float] | None = None
    for raw in track:
        unpacked = _unpack_track_point(raw, max_radius_m)
        if unpacked is None:
            prev_xy = None
            continue
        sx, sy, rad_m = unpacked
        r_px = max(0.0, rad_m) * scale
        if math.hypot(x - sx, y - sy) <= r_px:
            return True
        if prev_xy is not None:
            px0, py0 = prev_xy
            if math.hypot(sx - px0, sy - py0) <= max_jump_px:
                if _dist_point_to_segment(x, y, px0, py0, sx, sy) <= r_px:
                    return True
        prev_xy = (sx, sy)
    return False


def read_day(path, *, uid=None, day=None, picked=(), trust_track=False, include_silent_tracks=False):
    """Read today's egg markers and optional visited tracks (silent 80m footprint + map_coverage)."""
    db = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)
    try:
        db.execute("BEGIN")
        uid = uid or _active_uid(db)
        day = day or game_day_for()
        marks, tracks = [], {}
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "star_map_markers" in tables:
            fixes = set()
            if "egg_fixes" in tables:
                fixes = {r[0] for r in db.execute("SELECT marker_id FROM egg_fixes WHERE samples>0")}
            for mid,region,x,y in db.execute(
                    "SELECT id,region,x,y FROM star_map_markers WHERE uid=? AND game_day=? AND route_id LIKE 'egg:%'",
                    (uid,day)):
                marks.append((mid,region,x,y,mid in fixes,mid in picked))
        if include_silent_tracks and "egg_silent_tracks" in tables:
            for r, raw in db.execute(
                    "SELECT region, points_json FROM egg_silent_tracks WHERE uid=? AND game_day=?",
                    (uid, day)):
                try:
                    pts = json.loads(raw or "[]")
                    if isinstance(pts, list) and pts:
                        tracks[r] = list(pts)
                except ValueError:
                    pass
        if (trust_track or include_silent_tracks) and "map_coverage" in tables:
            for r,raw in db.execute("SELECT region,strokes_json FROM map_coverage WHERE game_day=?", (day,)):
                try:
                    strokes = json.loads(raw or "[]")
                except ValueError:
                    strokes = []
                if isinstance(strokes, list) and strokes:
                    items = (
                        [[float(s["x"]), float(s["y"])] for s in strokes if isinstance(s, dict) and "x" in s and "y" in s]
                        if include_silent_tracks
                        else strokes
                    )
                    if not items:
                        continue
                    if r in tracks:
                        # Separate disjoint track lists with a None sentinel so segment checks never bridge them.
                        tracks[r].append(None)
                        tracks[r].extend(items)
                    else:
                        tracks[r] = items
        return marks, tracks
    finally:
        db.close()


def classify(nodes, marks=(), tracks=None, *, cleared=(), collected=(), radius=100, track_radius_m=EGG_SILENT_EXCLUDE_RADIUS_M):
    """Return one action per candidate. An ambiguous marker never suppresses a neighbor."""
    actions, evidence = {}, defaultdict(list)
    done = set(collected)
    seen = set(cleared)
    canvas = {}
    for n in nodes:
        k,region = n["id"],n["region"]
        tf = map_transform(region)
        x,y = tf.world_to_canvas(n["x"],n["z"])
        canvas[k] = region,x,y,tf.scale
        if _track_covers_point(x, y, (tracks or {}).get(region), tf.scale, max_radius_m=track_radius_m):
            seen.add(k)
    unmatched = []
    for mid,region,x,y,located,picked in marks:
        candidates = [k for k,(reg,u,v,scale) in canvas.items() if reg==region and
                      math.hypot(x-u,y-v) <= (12 if located else radius)*scale]
        if not candidates:
            if not picked:
                unmatched.append(mid)
            continue
        if picked:
            if located and len(candidates)==1:
                done.update(candidates)
            continue
        for k in candidates:
            evidence[k].append((mid,len(candidates)))
    for k in canvas:
        if k in done:
            actions[k]="collected"
        elif evidence[k]:
            actions[k]="pickup" if any(count==1 for _,count in evidence[k]) else "verify"
        elif k in seen:
            actions[k]="skip"
        else:
            actions[k]="search"
    return actions,dict(evidence),unmatched


def leg_cost(a,b,horizontal,vertical):
    points = [a] + b.get("via",[]) + [[b["x"],b["z"],b["y"]]]
    return sum(math.hypot(x-u,z-v)/horizontal+abs(h-t)/vertical
               for (x,z,h),(u,v,t) in zip(points, points[1:]))


def solve_group(edges, targets, start=None, teleport=15, blocked=()):
    """Held-Karp open path over shortest safe directed transfers, with optional teleports."""
    from itertools import count
    goals=sorted(targets)
    if not goals:
        return [],[],0.
    if len(goals)>12:
        raise ValueError("split large groups before planning")
    banned=set(blocked)
    serial=count()
    def transfers(source):
        costs={source:0.}
        paths={source:()}
        heap=[(0.,next(serial),source)]
        while heap:
            cost,_,at=heapq.heappop(heap)
            if cost!=costs[at]:
                continue
            options=list(edges.get(at,()))
            if at!="beacon":
                options.append(("beacon",teleport))
            for dest,dt in options:
                if (at,dest) in banned:
                    continue
                if not math.isfinite(dt) or dt<0:
                    raise ValueError("invalid travel time")
                if cost+dt<costs.get(dest,math.inf):
                    costs[dest]=cost+dt
                    paths[dest]=paths[at]+(dest,)
                    heapq.heappush(heap,(cost+dt,next(serial),dest))
        return {k:(costs[k],paths[k]) for k in goals if k in paths}
    moves={k:transfers(k) for k in [start]+goals}
    bits={k:1<<i for i,k in enumerate(goals)}
    dp=[{} for _ in range(1<<len(goals))]
    dp[0][start]=0.
    parent={}
    for mask,row in enumerate(dp):
        for at,cost in row.items():
            for dest,(dt,way) in moves[at].items():
                if mask & bits[dest]:
                    continue
                nxt=mask|bits[dest]
                if cost+dt<dp[nxt].get(dest,math.inf):
                    dp[nxt][dest]=cost+dt
                    parent[nxt,dest]=(mask,at,way)
    # Maximize reachable targets first. Never silently mark a blocked point complete.
    _,total,mask,at=min((-m.bit_count(),v,m,k) for m,row in enumerate(dp) for k,v in row.items())
    legs=[]
    while mask:
        mask,at,way=parent[mask,at]
        legs.append(way)
    remaining=set(goals)
    path=[]
    for leg in reversed(legs):
        for k in leg:
            path.append((k,k in remaining))
            remaining.discard(k)
    return path,sorted(remaining),total

def plan(nodes, actions, *, current=None, blocked=(), links=(), horizontal=None, vertical=None, teleport=15):
    """current is a trusted node ID. links are explicitly validated directed shortcuts."""
    # Without calibration compare route lengths, never assume a mount's speed.
    calibrated = horizontal is not None and vertical is not None
    if horizontal is None:
        horizontal = 1.
        teleport = 0.
    if vertical is None:
        vertical = horizontal
    if min(horizontal,vertical)<=0:
        raise ValueError("invalid speed")
    groups=defaultdict(list)
    by_id={n["id"]:n for n in nodes}
    for n in nodes:
        groups[(n["region"],n["beacon"])].append(n)
    if current in by_id:
        n=by_id[current]
        first=(n["region"],n["beacon"])
    else:
        first=(None,None)
    output=[]
    for key in sorted(groups,key=lambda k:(k!=first,k[0]!=first[0],k)):
        region,beacon=key
        group=groups[key]
        targets={n["id"] for n in group if actions[n["id"]] not in ("skip","collected")}
        if not targets:
            continue
        anchor=default_anchor_catalog().lookup(region,beacon)
        if anchor is None:
            raise ValueError(f"unknown beacon {key}")
        edges=defaultdict(list)
        ids={n["id"] for n in group}
        for n in group:
            prev=n["prev"]
            if prev=="beacon":
                origin=[*anchor.spawn_xy,n["baseY"]]
            else:
                a=by_id[prev]
                origin=[a["x"],a["z"],a["y"]]
            edges[prev].append((n["id"],leg_cost(origin,n,horizontal,vertical)))
        for a,b,t in links:
            if a in ids and b in ids:
                edges[a].append((b,t))
        start=current if current in ids else None
        if start in targets:
            targets.remove(start)
        path,missing,cost=solve_group(edges,targets,start,teleport,blocked)
        if start and actions[start] not in ("skip","collected"):
            path.insert(0,(start,True))
        steps=[(k,"teleport" if k=="beacon" else actions[k] if work else "transit") for k,work in path]
        output.append(dict(region=region,beacon=beacon,steps=steps,missing=missing,travelCost=round(cost,2),
                           travelSeconds=round(cost,2) if calibrated else None))
    return output

class EggPlan:
    """One account and game day per instance. Reuse unchanged station plans."""
    def __init__(self, nodes, marks=(), tracks=None, **options):
        self.nodes=nodes
        self.marks=list(marks)
        self.options=options
        self.covered=set()
        self.picked=set()
        self.empty=set()
        self.blocked=set()
        self.cache={}
        self.groups=defaultdict(list)
        for n in nodes:
            self.groups[n["region"],n["beacon"]].append(n)
        if tracks:
            coverage,_,_=classify(nodes,tracks=tracks)
            self.covered.update(k for k,v in coverage.items() if v=="skip")

    def update(self, *, current=None, marks=None, searched=(), picked=(), blocked=(), deferred=()):
        """searched means verified empty. Mark sightings take priority over past tracks."""
        if marks is not None:
            new_marks=list(marks)
            fresh=[m for m in new_marks if m not in self.marks and not m[-1]]
            if fresh:
                self.empty.difference_update(classify(self.nodes,fresh)[1])
            self.marks=new_marks
        self.empty.update(searched)
        self.picked.update(picked)
        self.blocked.update(blocked)
        actions,evidence,unmatched=classify(self.nodes,self.marks,cleared=self.covered,collected=self.picked)
        for k in self.empty:
            if k not in self.picked:
                actions[k]="skip"
        for k in deferred:
            if actions.get(k) != "collected":
                actions[k]="skip"
        order=[]
        first=None
        for key,group in self.groups.items():
            ids={n["id"] for n in group}
            start=current if current in ids else None
            if start:
                first=key
            bans=frozenset((a,b) for a,b in self.blocked if a in ids or b in ids)
            signature=(start,tuple(actions[n["id"]] for n in group),bans)
            if key not in self.cache or self.cache[key][0]!=signature:
                self.cache[key]=(signature,plan(group,actions,current=start,blocked=bans,**self.options))
            order.extend(self.cache[key][1])
        order.sort(key=lambda v: (first is not None and v["region"]!=first[0],
                                  (v["region"],v["beacon"])!=first,v["beacon"]))
        return dict(actions=actions,groups=order,evidence=evidence,unmatched=unmatched)
