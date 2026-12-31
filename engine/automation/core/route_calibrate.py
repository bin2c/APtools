"""Self-calibration for egg & random-chest landing coordinates upon real [F] pickup.

When a vortex spiral search finds a real [F] interaction at `(pickup_x, pickup_y)`
offset by `0.6m..12.0m` from the recorded endpoint, permanently update that endpoint
so future runs drop directly into [F] range on the first frame.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from .contracts import map_transform
from .route_policy import is_chest_route, is_egg_route


def _same_collection_family(route_a: Any, route_b_dict: dict[str, Any]) -> bool:
    reg_a = str(getattr(route_a, "region", "") or "")
    if reg_a and str(route_b_dict.get("region", "") or "") != reg_a:
        return False
    rid_b = str(route_b_dict.get("id", "") or "").lower()
    name_b = str(route_b_dict.get("name", "") or "")
    if is_egg_route(route_a):
        return "_egg_" in rid_b or rid_b.startswith("egg_") or any(k in name_b for k in ("奇波蛋", "捡蛋", "孵蛋"))
    if is_chest_route(route_a):
        return rid_b.startswith("chest_") or "_chest_" in rid_b or "宝箱" in name_b
    return rid_b == str(getattr(route_a, "id", "") or "").lower()


def calibrate_collect_endpoint(
    routes_path: str | Path | None,
    route: Any,
    old_xy: tuple[float, float] | None,
    pickup_xy: tuple[float, float] | None,
    *,
    segment_index: int | None = None,
    min_offset_m: float = 0.25,
    max_offset_m: float = 12.0,
    mark_calibrated: bool = True,
) -> dict[str, Any] | None:
    """Atomically calibrate a collect segment's endpoint in `routes.json` to the true [F] pose
    and mark `calibrated: true` so future visits land directly on the stable spot without spiraling.

    Returns a summary dict when an update (coordinate refinement and/or calibration lock)
    was persisted, or `None` if skipped (offset out of bounds, invalid coordinates, or missing file).
    """
    if not routes_path or route is None or old_xy is None or pickup_xy is None:
        return None
    px, py = float(pickup_xy[0]), float(pickup_xy[1])
    ox, oy = float(old_xy[0]), float(old_xy[1])
    if not (0.0 <= px <= 8192.0 and 0.0 <= py <= 8192.0):
        return None
    region = str(getattr(route, "region", "") or "xysg")
    tf = map_transform(region)
    old_w = tf.canvas_to_world(ox, oy)
    new_w = tf.canvas_to_world(px, py)
    offset_m = math.dist(old_w, new_w)
    if offset_m > max_offset_m:
        return None
    coords_moved = offset_m >= min_offset_m
    if not coords_moved and not mark_calibrated:
        return None

    rp = Path(routes_path)
    if not rp.is_file():
        return None
    try:
        data = json.loads(rp.read_text(encoding="utf-8"))
    except Exception:
        return None
    routes = data.get("routes")
    if not isinstance(routes, list):
        return None

    new_pt = {"x": round(px, 2), "y": round(py, 2)}
    updated_routes: list[str] = []

    for rdict in routes:
        if not isinstance(rdict, dict) or not _same_collection_family(route, rdict):
            continue
        segs = rdict.get("segments")
        if not isinstance(segs, list) or not segs:
            continue
        # Find the matching collect segment (exact index on same route ID if close, else nearest collect within 3m)
        best_i: int | None = None
        best_d = 3.0
        same_id = str(rdict.get("id", "")) == str(getattr(route, "id", ""))
        if same_id and segment_index is not None:
            for idx, seg in enumerate(segs):
                if seg.get("index") == segment_index and seg.get("action") == "collect":
                    wps = seg.get("waypoints") or []
                    if wps:
                        ep = wps[-1]
                        d = math.dist(tf.canvas_to_world(float(ep["x"]), float(ep["y"])), old_w)
                        if d <= 5.0:
                            best_i = idx
                            best_d = d
                    break
        if best_i is None:
            for idx, seg in enumerate(segs):
                if seg.get("action") != "collect":
                    continue
                wps = seg.get("waypoints") or []
                if not wps:
                    continue
                ep = wps[-1]
                d = math.dist(tf.canvas_to_world(float(ep["x"]), float(ep["y"])), old_w)
                if d <= best_d:
                    best_d = d
                    best_i = idx
        if best_i is None:
            continue

        seg = segs[best_i]
        wps = seg.get("waypoints") or []
        if not wps:
            continue
        already_cal = bool(seg.get("calibrated", False))
        if not coords_moved and already_cal:
            continue

        if coords_moved:
            wps[-1] = dict(new_pt)
            if len(wps) == 1:
                wps.append(dict(new_pt))
            elif len(wps) == 2:
                wps[0] = dict(new_pt)

            # Update the immediately preceding move/fly leg's landing point whenever it sits > 1.5m
            # away from the verified [F] spot so future runs drop straight onto the stable coordinate.
            if best_i > 0:
                prev_seg = segs[best_i - 1]
                prev_wps = prev_seg.get("waypoints") or []
                if prev_seg.get("action") == "move" and len(prev_wps) >= 2:
                    pe = prev_wps[-1]
                    drop_d = math.dist(tf.canvas_to_world(float(pe["x"]), float(pe["y"])), new_w)
                    if drop_d > 1.5:
                        prev_wps[-1] = dict(new_pt)
                        if len(wps) >= 2:
                            wps[0] = dict(new_pt)

            # Keep top-level flat waypoints synchronized when present
            if isinstance(rdict.get("waypoints"), list):
                rdict["waypoints"] = [w for s in segs for w in (s.get("waypoints") or [])]

        if mark_calibrated:
            seg["calibrated"] = True
        updated_routes.append(str(rdict.get("id", "")))

    if not updated_routes:
        return None

    tmp = rp.with_suffix(rp.suffix + ".cal.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, rp)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        return None

    return {
        "updatedRoutes": updated_routes,
        "oldXY": [round(ox, 2), round(oy, 2)],
        "newXY": [round(px, 2), round(py, 2)] if coords_moved else [round(ox, 2), round(oy, 2)],
        "offsetM": round(offset_m, 2),
        "calibrated": bool(mark_calibrated),
    }


def _egg_cal_path(db_path: str | Path | None) -> Path | None:
    if not db_path:
        return None
    p = Path(db_path)
    return p.parent / "automation" / "egg_node_calibrations.json"


def load_egg_node_calibrations(db_path: str | Path | None) -> dict[str, dict[str, Any]]:
    cp = _egg_cal_path(db_path)
    if cp is None or not cp.is_file():
        return {}
    try:
        raw = json.loads(cp.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            out: dict[str, dict[str, Any]] = {}
            for k, v in raw.items():
                if isinstance(v, dict) and "x" in v and "z" in v:
                    out[str(k)] = {
                        "x": float(v["x"]),
                        "z": float(v["z"]),
                        "samples": int(v.get("samples", 1) or 1),
                    }
            return out
    except Exception:
        pass
    return {}


def save_egg_node_calibration(
    db_path: str | Path | None,
    node_id: str,
    old_xz: tuple[float, float],
    new_xz: tuple[float, float],
    *,
    min_offset_m: float = 0.25,
    max_offset_m: float = 12.0,
) -> dict[str, Any] | None:
    """Persist online multi-sample refinement for an egg nest's true [F] coordinate.

    Sample 1 snaps directly to the measured [F] position; subsequent pickups blend via
    a bounded incremental average (weight cap 5) so repeated runs converge steadily to
    the exact center of the interaction zone and smooth out GPS jitter.
    """
    offset_m = math.dist(old_xz, new_xz)
    if offset_m < min_offset_m or offset_m > max_offset_m:
        return None
    cp = _egg_cal_path(db_path)
    if cp is None:
        return None
    try:
        cp.parent.mkdir(parents=True, exist_ok=True)
        existing = load_egg_node_calibrations(db_path)
        nid = str(node_id)
        prev = existing.get(nid)
        if prev is not None and int(prev.get("samples", 0)) >= 1:
            n = min(int(prev["samples"]), 5)
            refined_x = (float(prev["x"]) * n + float(new_xz[0])) / (n + 1)
            refined_z = (float(prev["z"]) * n + float(new_xz[1])) / (n + 1)
            samples = int(prev["samples"]) + 1
        else:
            refined_x = float(new_xz[0])
            refined_z = float(new_xz[1])
            samples = 1
        existing[nid] = {
            "x": round(refined_x, 2),
            "z": round(refined_z, 2),
            "samples": samples,
        }
        tmp = cp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, cp)
        return {
            "nodeId": nid,
            "x": existing[nid]["x"],
            "z": existing[nid]["z"],
            "samples": samples,
            "offsetM": round(offset_m, 2),
        }
    except Exception:
        return None
