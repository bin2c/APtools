from __future__ import annotations

import copy
import json

import pytest

from engine.automation.core.config_schema import ConfigStore, load_routes, validate
from engine.automation.core.navigator import Route, Waypoint, list_routes
from engine.automation.core.route_recorder import (
    RouteRecorder, encode_masked_scene, load_beacons_with_ids, simplify_waypoints,
)
from engine.automation.tests.conftest import FakeClock
from engine.automation.tests.helpers import FakeLocator, StubHub


def test_legacy_flat_routes_still_load_and_roundtrip_to_v2():
    data = load_routes()
    assert len(data["routes"]) >= 1
    legacy = Route.from_dict(data["routes"][0])
    assert legacy.is_v2 is False
    assert len(legacy.segments) == 1
    assert legacy.segments[0].mode == "walk" and legacy.segments[0].action == "move"
    assert len(legacy.segments[0].waypoints) == len(legacy.waypoints)
    v2 = legacy.to_dict()
    assert v2["segments"][0]["mode"] == "walk" and v2["segments"][0]["action"] == "move"
    assert Route.from_dict(v2).waypoints == legacy.waypoints
    # Old `points` field with array pairs is also accepted as one walk/move segment.
    old_points = {"id": "old", "name": "旧路线", "region": "xysg", "points": [[10, 20], [110, 20]]}
    parsed = Route.from_dict(old_points)
    assert parsed.is_v2 is False and [p.x for p in parsed.waypoints] == [10, 110]


def test_route_v2_parsing_segments_offsets_and_schema_validation():
    v2 = {
        "id": "xysg_shiny_v2", "name": "新芽山谷刷闪环线", "region": "xysg", "type": "shiny",
        "startTeleportId": "tp_xysg_06", "loop": True,
        "segments": [
            {"index": 0, "mode": "fly", "action": "move", "waypoints": [[3120, 4050], [3280, 4120]],
             "altitudeEvents": [{"kind": "takeoff", "x": 3120, "y": 4050}], "scanDirs": 4, "timeoutSec": 45},
            {"index": 1, "mode": "walk", "action": "scan_and_fight", "waypoints": [{"x": 3350, "y": 4180}], "scanDirs": 4, "timeoutSec": 90},
        ],
    }
    route = Route.from_dict(v2)
    assert route.is_v2 and route.type == "shiny" and route.start_teleport_id == "tp_xysg_06"
    assert len(route.segments) == 2 and len(route.waypoints) == 3
    assert route.segment_offsets() == [(0, 1), (2, 2)]
    assert route.segment_for_waypoint(0).mode == "fly"
    assert route.segment_for_waypoint(2).action == "scan_and_fight"
    exported = route.to_dict()
    assert exported["segments"][0]["altitudeEvents"][0]["kind"] == "takeoff"
    assert Route.from_dict(exported).waypoints == route.waypoints
    schema = json.loads((ConfigStore().schema_dir / "routes.schema.json").read_text(encoding="utf-8"))
    assert validate({"version": 1, "canvas": 8192, "routes": [v2]}, schema) == []
    bad = copy.deepcopy(v2)
    bad["segments"][0]["mode"] = "teleport"
    assert any("segments[0].mode" in error for error in validate({"version": 1, "canvas": 8192, "routes": [bad]}, schema))
    route_bad = copy.deepcopy(v2)
    route_bad["segments"][0]["action"] = "fly"
    with pytest.raises(ValueError):
        Route.from_dict(route_bad)


def test_simplify_waypoints_distance_and_corner_preserving_with_exact_endpoint():
    straight = [(float(x), 0.0) for x in range(0, 201, 10)]
    simplified = simplify_waypoints(straight, min_distance=50.0, corner_angle_deg=25.0)
    assert [(p.x, p.y) for p in simplified] == [(0, 0), (50, 0), (100, 0), (150, 0), (200, 0)]
    # Endpoint is always preserved exactly even when it is closer than min_distance.
    short_tail = [(0, 0), (60, 0), (65, 0)]
    assert [(p.x, p.y) for p in simplify_waypoints(short_tail, min_distance=50.0)] == [(0, 0), (60, 0), (65, 0)]
    # A sharp corner at (20, 0) is kept even though it is only 20 units from the start.
    corner = [(0, 0), (10, 0), (20, 0), (20, 10), (20, 20), (20, 70), (20, 72)]
    points = [(p.x, p.y) for p in simplify_waypoints(corner, min_distance=50.0, corner_angle_deg=25.0)]
    assert (20, 0) in points and (20, 72) in points
    assert len(points) < len(corner)


def make_recorder(clock, **kwargs):
    hub = StubHub(clock)
    return RouteRecorder(hub, FakeLocator(lambda c, ts: None), route_id="rec_v2", name="录制环线", clock=clock,
                         sleep=clock.sleep, use_thread=False, **kwargs)


def test_recorder_segment_sparse_samples_and_auto_start_teleport(clock):
    beacons = {"xysg": [
        {"id": "tp_far", "name": "远处", "x": 7000, "y": 7000},
        {"id": "tp_near", "name": "近处", "x": 1000, "y": 1000},
    ]}
    recorder = make_recorder(clock, region=None, route_type="shiny", beacons=beacons, config=None)
    recorder.start_segment("walk", "move")
    for x in range(0, 201, 10):
        recorder.sample_pose(float(x), 0.0, region="xysg")
    seg = recorder.finish_segment()
    assert seg["mode"] == "walk" and seg["action"] == "move"
    xs = [p["x"] for p in seg["waypoints"]]
    assert xs[0] == 0 and xs[-1] == 200 and all(b - a >= 50 for a, b in zip(xs, xs[1:]))
    built = recorder.build_route()
    assert built["type"] == "shiny" and built["region"] == "xysg"
    route = Route.from_dict(built)
    assert route.start_teleport_id == "tp_near"
    recorder2 = make_recorder(clock, beacons=beacons)
    recorder2.start_segment("fly", "move")
    recorder2.sample_pose(1010.0, 1010.0, region="xysg")
    recorder2.sample_pose(1100.0, 1010.0, region="xysg")
    recorder2.finish_segment()
    built2 = recorder2.build_route()
    assert built2["region"] == "xysg" and built2["startTeleportId"] == "tp_near"
    schema = json.loads((ConfigStore().schema_dir / "routes.schema.json").read_text(encoding="utf-8"))
    assert validate({"version": 1, "canvas": 8192, "routes": [built2]}, schema) == []


def test_recorder_rerecord_segment_replaces_original_in_place(clock):
    recorder = make_recorder(clock, beacons={"xysg": [{"id": "tp_a", "x": 0, "y": 0}]})
    recorder.start_segment("walk", "move")
    for x in (0, 60, 120, 180):
        recorder.sample_pose(float(x), 0.0, region="xysg")
    original = recorder.finish_segment()
    recorder.start_segment("mount", "collect")
    for y in (0, 60, 120):
        recorder.sample_pose(500.0, float(y), region="xysg")
    second = recorder.finish_segment()
    assert [s["index"] for s in recorder.segments()] == [0, 1]
    recorder.rerecord_segment(0)  # keeps original mode/action
    for x in (200, 260, 320):
        recorder.sample_pose(float(x), 500.0, region="xysg")
    replaced = recorder.finish_segment()
    assert replaced["index"] == 0
    assert replaced["mode"] == original["mode"] and replaced["action"] == original["action"]
    segments = recorder.segments()
    assert len(segments) == 2 and segments[0]["index"] == 0 and segments[1]["index"] == 1
    assert segments[0]["waypoints"][0]["x"] == 200.0 and segments[0]["waypoints"][-1]["x"] == 320.0
    assert segments[1] == second


def test_recorder_flight_altitude_events_and_cancel(clock):
    beacons = {"xysg": [{"id": "tp_a", "x": 100, "y": 100}]}
    recorder = make_recorder(clock, region="xysg", route_type="shiny", beacons=beacons)
    recorder.start_segment("fly", "scan_only", scan_dirs=6, timeout_sec=42)
    recorder.sample_pose(100.0, 100.0, region="xysg")
    recorder.sample_pose(200.0, 100.0, region="xysg")
    takeoff = recorder.record_altitude_event("takeoff")
    recorder.sample_pose(300.0, 100.0, region="xysg")
    climb = recorder.record_altitude_event("climb")
    segment = recorder.finish_segment()
    assert segment["mode"] == "fly" and segment["action"] == "scan_only"
    assert segment["scanDirs"] == 6 and segment["timeoutSec"] == 42.0
    events = segment["altitudeEvents"]
    assert [e["kind"] for e in events] == ["takeoff", "climb"]
    assert takeoff["x"] == 200.0 and climb["x"] == 300.0
    assert all("atWaypoint" in e and isinstance(e["atWaypoint"], int) for e in events)
    assert events[0]["atWaypoint"] < len(segment["waypoints"])
    # Cancel discards in-progress samples and leaves existing segments untouched.
    before = recorder.segments()
    recorder.start_segment("walk", "collect")
    recorder.sample_pose(400.0, 400.0, region="xysg")
    recorder.cancel_segment()
    assert recorder.segments() == before
    exported = json.loads(recorder.export_json())
    assert exported["startTeleportId"] == "tp_a" and exported["segments"][0]["mode"] == "fly"


def test_beacon_loader_adds_stable_ids():
    loaded = load_beacons_with_ids()
    assert "xysg" in loaded and loaded["xysg"][0]["id"].startswith("tp_xysg_")
    assert all(item.get("id") for region in loaded.values() for item in region)


def test_masked_scene_quality_tracking_and_boss_preset_export(clock):
    import numpy as np

    frame_1080 = np.full((1080, 1920, 3), 180, dtype=np.uint8)
    frame_2k = np.full((1440, 2560, 3), 180, dtype=np.uint8)
    s1 = encode_masked_scene(frame_1080)
    s2 = encode_masked_scene(frame_2k)
    assert isinstance(s1, str) and len(s1) > 100
    assert isinstance(s2, str) and len(s2) > 100

    events = []
    recorder = make_recorder(
        clock,
        beacons={"xysg": [{"id": "1001001", "x": 100, "y": 100}]},
        on_event=lambda name, fields: events.append((name, fields)),
    )
    recorder.start_segment("fly", "move")
    recorder.sample_pose(100.0, 100.0, region="xysg")
    with recorder._lock:
        recorder._capture_scene_locked(frame_1080)
    clock.sleep(2.0)  # triggers lost gap > 1.2s
    recorder.sample_pose(200.0, 100.0, region="xysg")
    recorder.record_altitude_event("climb", duration=1.5)
    recorder.finish_segment()

    recorder.start_segment("walk", "move")
    recorder.sample_pose(200.0, 100.0, region="xysg")
    recorder.sample_pose(260.0, 100.0, region="xysg")
    recorder.finish_segment()

    finished_quality = [f["quality"] for n, f in events if n == "segment_finished"][0]
    assert finished_quality["lostCount"] == 1
    assert finished_quality["maxLostSec"] >= 2.0
    assert finished_quality["sceneCount"] == 1

    preset = recorder.export_boss_preset(boss_name="测试首领")
    assert preset["name"] == "测试首领"
    assert preset["region"] == "xysg"
    assert preset["land"] is not None
    assert preset["lift"]
    assert preset["scenes"]
    # Strict Route V2 schema stays clean (no extra properties on segments).
    built = recorder.build_route()
    schema = json.loads((ConfigStore().schema_dir / "routes.schema.json").read_text(encoding="utf-8"))
    assert validate({"version": 1, "canvas": 8192, "routes": [built]}, schema) == []


def test_lift_start_and_release_survive_simplification_and_plan(clock):
    from engine.automation.core.route_plan import from_route
    r = make_recorder(clock, region="xysg")
    r.start_segment("fly", "scan_only")
    r.sample_pose(100, 100)
    r.sample_pose(112, 100)
    r._observe_lift(True, False)
    clock.advance(7.53)
    r.sample_pose(280, 100)
    r._observe_lift(False, False)
    r.sample_pose(287, 100)
    s = r.finish_segment()
    assert [p["x"] for p in s["waypoints"]] == [100, 112, 280, 287]
    assert s["altitudeEvents"] == [dict(x=112, y=100, atWaypoint=1, endWaypoint=2, kind="climb", duration=7.53)]
    e, = from_route(Route.from_dict(r.build_route())).events
    assert (e.sample_start, e.duration, e.mode) == (1, 7.53, "move")


def test_lift_return_to_same_position_and_finish_held(clock):
    r = make_recorder(clock, region="xysg")
    r.start_segment("fly", "scan_only")
    for x in (100, 160, 100):
        r.sample_pose(x, 100)
    r._observe_lift(False, True)
    clock.advance(.23)
    r._observe_lift(False, False)
    r._observe_lift(False, True)
    clock.advance(.21)
    r.sample_pose(110, 100)
    events = r.finish_segment()["altitudeEvents"]
    assert [(e["atWaypoint"], e["duration"]) for e in events] == [(2, .23), (2, .21)]


def test_no_stale_or_ground_or_tap_lifts(clock):
    for mode in ("walk", "fly"):
        r = make_recorder(clock, region="xysg")
        r.start_segment(mode, "scan_only")
        r.sample_pose(100, 100)
        r._observe_lift(True, False)
        clock.advance(.06)
        r._observe_lift(False, False)
        clock.advance(2)
        r._observe_lift(False, True)
        clock.advance(.6)
        r.sample_pose(160, 100)
        assert not r.finish_segment()["altitudeEvents"]



def test_smooth_bend_short_reversal_and_straight_noise():
    import math
    curve = [(20 * math.cos(i * math.pi / 16), 20 * math.sin(i * math.pi / 16))
             for i in range(17)]
    assert max(p.y for p in simplify_waypoints(curve)) == 20
    assert [p.x for p in simplify_waypoints([(0, 0), (10, 0), (0, 0)])] == [0, 10, 0]
    assert len(simplify_waypoints([(i, i % 2) for i in range(11)])) == 2


def test_split_segment_preserves_continuity_fine_distance_and_teleport(clock):
    events: list[tuple[str, dict]] = []
    beacons = {"xysg": [{"id": "1001004", "name": "森彩灵蝶", "x": 2878, "y": 3546}]}
    rec = make_recorder(clock, region="xysg", beacons=beacons, on_event=lambda e, f: events.append((e, f)))
    rec.start_segment("fly", "move")
    rec.sample_pose(1000.0, 1000.0, region="xysg")
    rec.sample_pose(1120.0, 1000.0, region="xysg")
    finished, started = rec.split_segment("walk", "scan_and_fight", min_distance=22.0)
    assert finished["index"] == 0 and finished["waypoints"][-1] == {"x": 1120.0, "y": 1000.0}
    assert started["mode"] == "walk" and started["action"] == "scan_and_fight"
    for x in range(1144, 1200, 24):
        rec.sample_pose(float(x), 1000.0, region="xysg")
    seg2 = rec.finish_segment()
    assert seg2["waypoints"][0] == {"x": 1120.0, "y": 1000.0}
    assert len(seg2["waypoints"]) >= 4  # fine min_distance=22 kept intermediate walk samples
    # Teleport-anchored segment keeps teleportId cleanly
    rec.start_segment("walk", "move", teleport_id="1001004")
    rec.sample_pose(2878.0, 3546.0, region="xysg")
    rec.sample_pose(2920.0, 3546.0, region="xysg")
    seg3 = rec.finish_segment()
    assert seg3["teleportId"] == "1001004"


def test_universal_recorder_loads_plan_and_builtin_routes():
    from pathlib import Path
    from tools.universal_route_recorder import load_recording_plan

    root = Path(__file__).resolve().parents[3]
    p_butterfly = load_recording_plan(plan_path=root / "tools" / "route_plans" / "xysg_butterfly_v2.json")
    assert p_butterfly["id"] == "xysg_butterfly_shiny"
    assert p_butterfly["startTeleportId"] == "1001004"
    assert len(p_butterfly["legs"]) == 14
    assert p_butterfly["legs"][1]["teleportId"] == "1001004"

    p_bat = load_recording_plan(from_route_id="xysg_bat_5m_shiny")
    assert p_bat["id"] == "xysg_bat_5m_shiny"
    assert len(p_bat["legs"]) == 7
    assert any(leg["mode"] == "fly" for leg in p_bat["legs"])
    assert any(leg["mode"] == "walk" and leg["action"] == "scan_and_fight" for leg in p_bat["legs"])


def test_universal_recorder_bearing_matches_map_transform():
    from engine.automation.core.contracts import map_transform
    from tools.universal_route_recorder import _heading_to_target

    tf = map_transform("xysg")
    c0 = (2878.0, 3546.0)
    w0 = tf.canvas_to_world(*c0)
    for c1 in ((2878.0, 3400.0), (3000.0, 3546.0), (2878.0, 3700.0), (2700.0, 3546.0)):
        w1 = tf.canvas_to_world(*c1)
        assert abs(_heading_to_target(c0, c1) - tf.bearing_deg(w0, w1)) < 1e-6


def test_detect_origin_matches_boss_teleport_and_rejects_far(clock):
    from types import SimpleNamespace as NS

    hub = StubHub(clock)
    beacons = {"xysg": [{"id": "1001004", "name": "森彩灵蝶", "x": 2876.9, "y": 3271.6, "spawnX": 2877.5, "spawnY": 3546.2}]}
    loc = FakeLocator(lambda _img, _ts: NS(region="xysg", x=2880.0, y=3544.0, confidence=0.9, heading=0.0))
    rec = RouteRecorder(hub, loc, route_id="origin_test", name="起点识别", clock=clock, sleep=clock.sleep, beacons=beacons, use_thread=False)
    origin = rec.detect_origin(frame=NS(image=object(), ts=0.0))
    assert origin["region"] == "xysg"
    assert origin["teleportId"] == "1001004"
    assert origin["teleportName"] == "森彩灵蝶"
    assert rec.start_teleport_id == "1001004"

    loc_far = FakeLocator(lambda _img, _ts: NS(region="xysg", x=1000.0, y=1000.0, confidence=0.9, heading=0.0))
    rec_far = RouteRecorder(hub, loc_far, route_id="origin_far", name="太远", clock=clock, sleep=clock.sleep, beacons=beacons, use_thread=False)
    with pytest.raises(ValueError, match="站到传送点旁"):
        rec_far.detect_origin(frame=NS(image=object(), ts=0.0))


def test_auto_mode_splits_walk_fly_walk_with_jumps_and_strict_guard(clock):
    rec = make_recorder(clock, region="xysg", beacons={"xysg": [{"id": "1001004", "x": 2878, "y": 3546}]})
    # Strict guard rejects stationary recording
    rec.start_segment("walk", "scan_and_fight", auto_mode=True, strict_guard=True)
    rec.sample_pose(1000.0, 1000.0, region="xysg")
    rec.sample_pose(1001.0, 1000.0, region="xysg")
    with pytest.raises(ValueError, match="尚未离开起点"):
        rec.finish_segment()

    # Auto mode: walk (with jump) -> fly (with climb) -> walk (endpoint scan_and_fight)
    rec.start_segment("walk", "scan_and_fight", auto_mode=True, strict_guard=True)
    rec.sample_pose(1000.0, 1000.0, region="xysg")
    rec.sample_pose(1040.0, 1000.0, region="xysg")
    rec.record_jump()
    rec.sample_pose(1080.0, 1000.0, region="xysg")
    # 5-frame debounce switches to fly
    for _ in range(5):
        rec.observe_mode("fly")
    rec.sample_pose(1140.0, 1000.0, region="xysg")
    rec._observe_lift(True, False)
    clock.advance(1.2)
    rec.sample_pose(1240.0, 1000.0, region="xysg")
    rec._observe_lift(False, False)
    # 5-frame debounce switches back to walk
    for _ in range(5):
        rec.observe_mode("walk")
    rec.sample_pose(1300.0, 1000.0, region="xysg")
    rec.finish_segment()

    segs = rec.segments()
    assert [s["mode"] for s in segs] == ["walk", "fly", "walk"]
    assert [s["action"] for s in segs] == ["move", "move", "scan_and_fight"]
    assert segs[0].get("jumpWaypoints")
    assert segs[1].get("altitudeEvents") and segs[1]["altitudeEvents"][0]["kind"] == "climb"
    built = rec.build_route()
    schema = json.loads((ConfigStore().schema_dir / "routes.schema.json").read_text(encoding="utf-8"))
    assert validate({"version": 1, "canvas": 8192, "routes": [built]}, schema) == []


def test_pick_region_entry_beacon_uses_nearest_anchor_including_bosses():
    from engine.automation.core.teleport_support import pick_region_entry_beacon

    assert pick_region_entry_beacon("xysg", (1298.0, 3360.0)) == "1001005"  # 怯影之翼
    assert pick_region_entry_beacon("xysg", (2877.5, 3546.2)) == "1001004"  # 森彩灵蝶


def test_boss_avatar_teleports_loaded_and_exported_in_preset(clock):
    from engine.automation.core.route_recorder import load_beacons_with_ids

    beacons = load_beacons_with_ids()
    xysg_ids = {b["id"] for b in beacons.get("xysg", [])}
    fls_ids = {b["id"] for b in beacons.get("fls", [])}
    # Both regular Boss avatars and Mythical Beast avatars are recognized as teleport points.
    assert "1001004" in xysg_ids  # 森彩灵蝶
    assert "1011002" in fls_ids   # 幻域兽·柯瑞夏
    assert "1011003" in fls_ids   # 幻域兽·阿玛尔蒂亚

    rec = make_recorder(clock, region="fls", beacons=beacons)
    rec.start_segment("walk", "boss_engage")
    rec.sample_pose(3277.1, 4552.1, region="fls")
    rec.sample_pose(3268.3, 4636.4, region="fls")
    rec.finish_segment()
    preset = rec.export_boss_preset(boss_name="柯瑞夏", start_teleport_id="1011002")
    assert preset["source"] == "aptools-realtime-recorder"
    assert preset["anchor"]["id"] == "1011002"
    assert preset["anchor"]["category"] == "mythical_boss"
    assert len(preset["points"]) == 2


def test_full_flight_boss_preset_exports_fly_mode_and_loads_as_fly(clock):
    from engine.automation.core.route_plan import from_preset

    beacons = {"xysg": [{"id": "1000014", "name": "风障山坞·简易节点", "x": 5444.9, "y": 3820.4, "spawnX": 5434.1, "spawnY": 3807.1}]}
    rec = make_recorder(clock, region="xysg", beacons=beacons)
    rec.start_segment("fly", "boss_engage")
    rec.sample_pose(5434.1, 3807.1, region="xysg")
    rec.sample_pose(5300.0, 3600.0, region="xysg")
    rec._observe_lift(True, False)
    clock.advance(1.5)
    rec.sample_pose(5150.0, 3400.0, region="xysg")
    rec._observe_lift(False, False)
    rec.finish_segment()

    preset = rec.export_boss_preset(boss_name="火岩卫", start_teleport_id="1000014")
    assert preset["land"] == len(preset["points"])
    assert preset["lift"]
    plan = from_preset(preset, key="boss_xysg_test", region="xysg")
    assert len(plan.ordered_legs) == 1
    assert plan.ordered_legs[0].mode == "fly"
    assert len(plan.events) >= 1
    assert plan.events[0].leg == 0








def test_replace_segments_truncates_and_never_resurrects_deleted_tail(clock):
    rec = make_recorder(clock, region="xysg")
    # Record 3 segments
    for base_x in (1000.0, 1200.0, 1400.0):
        rec.start_segment("walk", "scan_and_fight")
        rec.sample_pose(base_x, 2000.0, region="xysg")
        rec.sample_pose(base_x + 120.0, 2000.0, region="xysg")
        rec.finish_segment()
    assert len(rec.segments()) == 3

    # User deletes segments #2 and #3 in UI -> replace_segments keeps only seg #1
    rec.replace_segments([rec.segments()[0]])
    assert len(rec.segments()) == 1

    # Continue recording a brand new segment #2: deleted old segments must NOT reappear
    rec.start_segment("walk", "scan_and_fight")
    rec.sample_pose(1120.0, 2000.0, region="xysg")
    rec.sample_pose(1120.0, 2180.0, region="xysg")
    rec.finish_segment()

    segs = rec.segments()
    assert len(segs) == 2
    assert [s["index"] for s in segs] == [0, 1]
    assert segs[1]["waypoints"][-1]["y"] == 2180.0

    # Emptying all segments resets cleanly so next recorded segment starts at index 0
    rec.replace_segments([])
    assert rec.segments() == []
    rec.start_segment("walk", "scan_and_fight")
    rec.sample_pose(2000.0, 2000.0, region="xysg")
    rec.sample_pose(2150.0, 2000.0, region="xysg")
    rec.finish_segment()
    assert len(rec.segments()) == 1
    assert rec.segments()[0]["index"] == 0


def test_walk_segment_ignores_stray_climb_altitude_events():
    from engine.automation.core.route_plan import from_route_dict

    plan = from_route_dict({
        "id": "walk_climb_regression",
        "name": "步行段残留攀升回归",
        "region": "xysg",
        "type": "shiny",
        "segments": [
            {
                "index": 0,
                "mode": "walk",
                "action": "move",
                "waypoints": [{"x": 1952.0, "y": 3846.0}, {"x": 1914.0, "y": 3854.0}],
                "altitudeEvents": [{"kind": "climb", "x": 1952.0, "y": 3846.0, "duration": 0.2, "atWaypoint": 0, "endWaypoint": 0}],
            },
            {
                "index": 1,
                "mode": "fly",
                "action": "move",
                "waypoints": [{"x": 1914.0, "y": 3854.0}, {"x": 1480.0, "y": 4112.0}],
                "altitudeEvents": [{"kind": "climb", "x": 1700.0, "y": 3980.0, "duration": 1.2, "atWaypoint": 0, "endWaypoint": 1}],
            },
        ],
    })
    assert [ev.leg for ev in plan.events] == [1]


def test_auto_mode_collapses_transient_fly_walk_fly_vision_flickers(clock):
    rec = make_recorder(clock, region="xysg")
    rec.start_segment("fly", "scan_and_fight", auto_mode=True, strict_guard=True)
    rec.sample_pose(1500.0, 4100.0, region="xysg")
    rec.sample_pose(1700.0, 4350.0, region="xysg")
    # Simulate a short MountVision flicker to walk (25px) then back to fly
    for _ in range(5):
        rec.observe_mode("walk")
    rec.sample_pose(1715.0, 4370.0, region="xysg")
    for _ in range(5):
        rec.observe_mode("fly")
    rec.sample_pose(1860.0, 4640.0, region="xysg")
    rec.finish_segment()

    segs = rec.segments()
    assert len(segs) == 1
    assert segs[0]["mode"] == "fly"
    assert segs[0]["action"] == "scan_and_fight"


def test_f8_only_multi_teleport_recording_auto_rebases_and_rejects_single_glitch(clock):
    from types import SimpleNamespace as NS
    beacons = {
        "xysg": [
            {"id": "1001004", "name": "雾叶密林", "x": 2878.0, "y": 3546.0, "spawnX": 2878.0, "spawnY": 3546.0},
            {"id": "1001005", "name": "怯影之翼", "x": 1298.0, "y": 3360.0, "spawnX": 1298.0, "spawnY": 3360.0},
        ]
    }
    rec = make_recorder(clock, region="xysg", beacons=beacons)
    rec.start_segment("walk", "collect", auto_mode=True, strict_guard=True)

    def feed(x, y, dt=0.1, conf=0.9):
        clock.advance(dt)
        return rec._live_sample(
            NS(region="xysg", x=x, y=y, confidence=conf, heading=0.0),
            NS(image=None, ts=clock.now, seq=int(clock.now * 10)),
        )

    # Walk from Beacon A to Egg #1, with a 1-frame false glitch in the middle (must be rejected)
    assert feed(2878.0, 3546.0, dt=0.4)
    assert feed(2900.0, 3560.0, dt=0.4)
    assert not feed(500.0, 500.0, dt=0.1)  # single-frame glitch rejected!
    assert feed(2930.0, 3580.0, dt=0.5)

    # Press F8 at Egg #1 -> splits into segment 2 without pressing F7
    seg1, _ = rec.split_segment("walk", "collect", auto_mode=True, strict_guard=True)
    assert seg1["index"] == 0

    # Standing at Egg #1, user opens map and teleports to Beacon B (4s loading screen!)
    assert feed(2930.0, 3580.0, dt=0.1)
    assert not feed(1298.0, 3360.0, dt=4.0)  # frame 1 at Beacon B (confirming)
    assert not feed(1299.0, 3361.0, dt=0.1)  # frame 2 at Beacon B (confirming)
    assert feed(1300.0, 3362.0, dt=0.1)      # frame 3 -> confirmed teleport & auto-rebased!
    assert feed(1340.0, 3390.0, dt=0.8)
    assert feed(1390.0, 3420.0, dt=0.8)

    # Press F8 at Egg #2 -> saves cleanly with teleportId="1001005" and zero strict_guard error!
    seg2, _ = rec.split_segment("walk", "collect", auto_mode=True, strict_guard=True)
    assert seg2["teleportId"] == "1001005"
    assert abs(seg2["waypoints"][0]["x"] - 1300.0) <= 2.0
    assert abs(seg2["waypoints"][-1]["x"] - 1390.0) <= 2.0
    rec.cancel_segment()


def test_replace_segments_drops_empty_and_f8_split_recovers_after_strict_guard_reject(clock):
    rec = make_recorder(clock, region="xysg")
    # Syncing a UI ghost segment with 0 waypoints must be ignored cleanly
    rec.replace_segments([{"index": 0, "mode": "walk", "action": "move", "waypoints": []}])
    assert rec.segments() == []

    # Start segment 1 and save Egg #1 via F8
    rec.start_segment("walk", "collect", auto_mode=True, strict_guard=True)
    rec.sample_pose(3194.0, 6308.0, region="xysg")
    rec.sample_pose(2904.0, 6352.0, region="xysg")
    seg1, _ = rec.split_segment("walk", "collect", auto_mode=True, strict_guard=True)
    assert seg1["index"] == 0

    # Accidental double-tap F8 right on the same spot -> raises ValueError,
    # BUT recorder MUST stay active so moving to Egg #2 and pressing F8 still saves!
    with pytest.raises(ValueError, match="尚未离开起点"):
        rec.split_segment("walk", "collect", auto_mode=True, strict_guard=True)
    assert rec._active is not None

    rec.sample_pose(2746.0, 6379.0, region="xysg")
    seg2, _ = rec.split_segment("walk", "collect", auto_mode=True, strict_guard=True)
    assert seg2["index"] == 1
    assert abs(seg2["waypoints"][-1]["x"] - 2746.0) <= 1.0
    rec.cancel_segment()
