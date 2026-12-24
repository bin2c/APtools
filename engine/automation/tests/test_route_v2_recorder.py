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
