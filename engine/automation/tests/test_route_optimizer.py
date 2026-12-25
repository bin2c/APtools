"""Unit tests for the self-iterating RouteSelfOptimizer."""

from __future__ import annotations

import json
import math
from types import SimpleNamespace

from engine.automation.core.config_schema import ConfigStore, validate
from engine.automation.core.navigator import Pose, Route
from engine.automation.core.route_optimizer import (
    RoutePatch,
    RouteSelfOptimizer,
    apply_patches_to_route_dict,
    erase_loops,
    path_length,
    resample_spacing,
    simplify_rdp,
)


def _sample_v2_route_doc() -> dict:
    # Segment 0: 12 waypoints heading east (1000..1550, y=2000), fly mode
    seg0_wps = [{"x": float(1000 + i * 50), "y": 2000.0} for i in range(12)]
    # Segment 1: 4 waypoints walk mode
    seg1_wps = [{"x": float(1600 + i * 30), "y": 2100.0} for i in range(4)]
    return {
        "version": 1,
        "canvas": 8192,
        "routes": [
            {
                "id": "opt_test_fly",
                "name": "自优化测试飞行路线",
                "region": "xysg",
                "type": "route",
                "loop": False,
                "startTeleportId": "1001001",
                "segments": [
                    {
                        "index": 0,
                        "mode": "fly",
                        "action": "move",
                        "teleportId": "1001001",
                        "waypoints": seg0_wps,
                        "altitudeEvents": [
                            {"kind": "takeoff", "x": 1000.0, "y": 2000.0, "atWaypoint": 0, "duration": 0.6},
                            {"kind": "descend", "x": 1500.0, "y": 2000.0, "atWaypoint": 10, "endWaypoint": 11, "duration": 0.8},
                        ],
                    },
                    {
                        "index": 1,
                        "mode": "walk",
                        "action": "scan_and_fight",
                        "waypoints": seg1_wps,
                    },
                ],
            }
        ],
    }


def test_erase_loops_and_simplify_removes_multiple_circles():
    pts: list[tuple[float, float]] = [(1000.0, 2000.0), (1040.0, 2000.0), (1080.0, 2000.0)]
    # Spin 3 full circles around (1080, 2000) with radius 28
    for step in range(36):
        ang = (step / 12.0) * 2.0 * math.pi
        pts.append((1080.0 + 28.0 * math.cos(ang), 2000.0 + 28.0 * math.sin(ang)))
    # Break out cleanly around the north side of the obstacle
    pts.extend([
        (1080.0, 1945.0),
        (1130.0, 1945.0),
        (1180.0, 1960.0),
        (1220.0, 2000.0),
    ])
    raw_len = path_length(pts)
    erased, loops_removed = erase_loops(pts, merge_radius=14.0)
    smoothed = resample_spacing(simplify_rdp(erased, epsilon=6.5), min_step=9.0, max_step=42.0)
    opt_len = path_length(smoothed)

    assert loops_removed >= 1
    assert opt_len < raw_len * 0.45
    assert smoothed[0] == (1000.0, 2000.0)
    assert smoothed[-1] == (1220.0, 2000.0)
    # Smoothed detour still preserves the north bypass (y <= 1960)
    assert min(y for _, y in smoothed) <= 1965.0


def test_optimizer_learns_bypass_and_climb_and_commits_valid_schema(tmp_path):
    doc = _sample_v2_route_doc()
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    route = Route.from_dict(doc["routes"][0])
    events: list[tuple[str, dict]] = []
    opt = RouteSelfOptimizer(
        route,
        routes_path=routes_file,
        enabled=True,
        on_event=lambda ev, fields: events.append((ev, fields)),
        min_clean_confirm_sec=1.0,
    )

    t = 0.0
    # 1. Clean cruise through waypoints 0..2
    for wp, x in [(0, 1000.0), (1, 1050.0), (2, 1100.0)]:
        t += 0.5
        assert opt.observe(pose=Pose(x, 2000.0, 0.0, t, 1.0), global_wp=wp, now=t) is None

    # 2. Hit obstacle at wp 3 (x=1150): stall + spiral_unstick + 2 circles + strafe climb
    for k in range(24):
        t += 0.35
        ang = (k / 12.0) * 2.0 * math.pi
        cx = 1150.0 + 22.0 * math.cos(ang)
        cy = 2000.0 + 22.0 * math.sin(ang)
        opt.observe(
            pose=Pose(cx, cy, 0.0, t, 1.0),
            global_wp=3,
            now=t,
            fly_action="spiral_unstick",
            stalled_sec=2.0 + k * 0.2,
        )
    opt.record_escape("spiral_strafe_climb", hold_sec=0.85, now=t)

    # 3. Physically bypass obstacle to the north (y=1940) and rejoin wp 5..7 smoothly
    bypass = [
        (3, 1155.0, 1950.0),
        (4, 1200.0, 1940.0),
        (5, 1250.0, 1955.0),
        (5, 1275.0, 1985.0),
        (6, 1300.0, 2000.0),
        (6, 1320.0, 2000.0),
        (7, 1350.0, 2000.0),
    ]
    learned = None
    for wp, x, y in bypass:
        t += 0.5
        res = opt.observe(pose=Pose(x, y, 0.0, t, 1.0), global_wp=wp, now=t, fly_action="", stalled_sec=0.0)
        if res is not None:
            learned = res

    assert learned is not None
    assert learned.segment_index == 0
    assert learned.loops_removed >= 1
    assert learned.climb_sec >= 0.45
    assert any(ev == "route_patch_learned" for ev, _ in events)

    # 4. Commit to routes.json -> schema valid + backup created + altitudeEvents remapped!
    new_route, summary = opt.commit()
    assert new_route is not None
    assert summary is not None and summary["patchCount"] == 1
    assert any(ev == "route_optimized" for ev, _ in events)

    # Original untouched backup exists
    orig_backup = tmp_path / "route_opt_backups" / "opt_test_fly.orig.json"
    assert orig_backup.exists()
    assert (tmp_path / "route_opt_history.jsonl").exists()

    # Validate updated routes.json strictly against routes.schema.json
    updated_doc = json.loads(routes_file.read_text(encoding="utf-8"))
    schema = json.loads((ConfigStore().schema_dir / "routes.schema.json").read_text(encoding="utf-8"))
    assert validate(updated_doc, schema) == []

    seg0 = updated_doc["routes"][0]["segments"][0]
    # Endpoints preserved
    assert seg0["waypoints"][0] == {"x": 1000.0, "y": 2000.0}
    assert seg0["waypoints"][-1] == {"x": 1550.0, "y": 2000.0}
    # Bypass waypoint shifted north around the obstacle (y < 1975)
    assert min(w["y"] for w in seg0["waypoints"]) <= 1975.0
    # Synthesized preventive climb event added at entry_local, and original descend event stayed valid!
    alt_events = seg0["altitudeEvents"]
    assert any(ev["kind"] == "climb" and ev["atWaypoint"] == learned.entry_local for ev in alt_events)
    desc_events = [ev for ev in alt_events if ev["kind"] == "descend"]
    assert desc_events
    for ev in alt_events:
        assert 0 <= ev["atWaypoint"] < len(seg0["waypoints"])
        if "endWaypoint" in ev:
            assert ev["atWaypoint"] <= ev["endWaypoint"] < len(seg0["waypoints"])


def test_optimizer_aborts_on_teleport_or_locator_jump_or_non_move_segment(tmp_path):
    doc = _sample_v2_route_doc()
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    route = Route.from_dict(doc["routes"][0])
    opt = RouteSelfOptimizer(route, routes_path=routes_file, enabled=True, min_clean_confirm_sec=0.5)

    # Start struggle then fire teleport escape -> episode must abort, zero patches!
    opt.observe(pose=Pose(1050.0, 2000.0, 0.0, 1.0, 1.0), global_wp=1, now=1.0)
    opt.observe(pose=Pose(1100.0, 2000.0, 0.0, 2.0, 1.0), global_wp=2, now=2.0, fly_action="spiral_unstick", stalled_sec=3.5)
    opt.record_escape("teleport", now=3.0)
    assert opt.observe(pose=Pose(1350.0, 2000.0, 0.0, 4.0, 1.0), global_wp=7, now=4.0) is None
    assert opt.pending_patches == []

    # Huge locator jump (> 140) aborts episode
    opt.observe(pose=Pose(1100.0, 2000.0, 0.0, 10.0, 1.0), global_wp=2, now=10.0)
    opt.observe(pose=Pose(1110.0, 2000.0, 0.0, 11.0, 1.0), global_wp=2, now=11.0, fly_action="spiral_unstick", stalled_sec=3.5)
    opt.observe(pose=Pose(1400.0, 2000.0, 0.0, 11.5, 1.0), global_wp=8, now=11.5)
    assert opt.pending_patches == []

    # Non-move segment (segment 1 is scan_and_fight, global wp 12..15) never records patches
    for idx, x in enumerate([1600.0, 1630.0, 1660.0, 1690.0], start=12):
        opt.observe(pose=Pose(x, 2100.0, 0.0, 20.0 + idx, 1.0), global_wp=idx, now=20.0 + idx, stalled_sec=4.0, escaping=True)
    assert opt.pending_patches == []


def test_optimizer_ignores_smooth_normal_cruise(tmp_path):
    doc = _sample_v2_route_doc()
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    route = Route.from_dict(doc["routes"][0])
    opt = RouteSelfOptimizer(route, routes_path=routes_file, enabled=True)

    for i in range(12):
        assert opt.observe(pose=Pose(1000.0 + i * 50.0, 2000.0, 0.0, float(i), 1.0), global_wp=i, now=float(i)) is None
    assert opt.pending_patches == []
    assert opt.commit() == (None, None)


def test_apply_multiple_patches_reverse_order_preserves_indices():
    doc = _sample_v2_route_doc()
    route_dict = doc["routes"][0]
    p1 = RoutePatch(0, 0, "fly", entry_local=1, exit_local=4, new_mid_waypoints=[(1125.0, 1960.0)],
                    climb_sec=0.8, descend_sec=0.5, duration_sec=8.0, escape_count=2, loops_removed=2,
                    raw_path_len=300.0, opt_path_len=160.0)
    p2 = RoutePatch(0, 0, "fly", entry_local=6, exit_local=9, new_mid_waypoints=[(1360.0, 2045.0), (1410.0, 2045.0)],
                    climb_sec=0.0, descend_sec=0.0, duration_sec=6.0, escape_count=1, loops_removed=1,
                    raw_path_len=240.0, opt_path_len=155.0)
    patched, applied = apply_patches_to_route_dict(route_dict, [p1, p2])
    assert len(applied) == 2
    seg0 = patched["segments"][0]
    # Original 12 wps: p1 replaces 2 interior wps (2,3) with 1 -> -1; p2 replaces 2 interior wps (7,8) with 2 -> 0 => 11 wps
    assert len(seg0["waypoints"]) == 11
    assert seg0["waypoints"][0] == {"x": 1000.0, "y": 2000.0}
    assert seg0["waypoints"][-1] == {"x": 1550.0, "y": 2000.0}
    # Verify schema validity
    candidate = {"version": 1, "canvas": 8192, "routes": [patched]}
    schema = json.loads((ConfigStore().schema_dir / "routes.schema.json").read_text(encoding="utf-8"))
    assert validate(candidate, schema) == []
