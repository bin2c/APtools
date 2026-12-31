"""Regression tests for breadcrumb rollback, teleport progress rewind, climb cap,
closed-loop ViewTracker diagnostics, and camera-pitch recording."""

from __future__ import annotations

import os
from types import SimpleNamespace

import cv2
import numpy as np

from engine.automation.core.contracts import RouteAction, RouteLeg, RoutePlan, map_transform
from engine.automation.core.flight_control import FlightController
from engine.automation.core.navigator import Navigator, Pose, Route
from engine.automation.core.rollback import RouteRollbackController
from engine.automation.core.route_anchor import store_anchor
from engine.automation.core.route_progress import RouteProgress
from engine.automation.core.route_recorder import RouteRecorder, encode_masked_scene
from engine.automation.core.view_track import ViewTracker, read_pitch_events, read_views, save_views


def _make_straight_plan(length: int = 120, step: float = 5.0, *, with_actions: bool = True) -> RoutePlan:
    tf = map_transform("fls")
    pts_w = tuple((float(i * step), 0.0) for i in range(length // int(step) + 1))
    pts_c = tuple(tf.world_to_canvas(x, y) for x, y in pts_w)
    leg = RouteLeg(
        index=0, mode="fly", action="move", points_canvas=pts_c, points_world=pts_w,
        start_waypoint_index=0, end_waypoint_index=len(pts_w) - 1,
    )
    events = ()
    if with_actions:
        events = (
            RouteAction(
                action_id="r:v2:leg0:alt0:climb", kind="climb", direction="up",
                duration=1.2, leg=0, sample_start=2, sample_end=3, arc_s=10.0,
                mode="move", key="SPACE", required=True, verify="mode",
            ),
            RouteAction(
                action_id="r:v2:leg0:alt1:climb", kind="climb", direction="up",
                duration=1.5, leg=0, sample_start=8, sample_end=9, arc_s=40.0,
                mode="move", key="SPACE", required=True, verify="mode",
            ),
        )
    return RoutePlan(
        route_id="test_fls", region="fls", anchor=None, ordered_legs=(leg,),
        events=events, version="2", source="route", loop=False, is_v2=True,
        total_world_length=float(length),
    )


def test_teleport_after_progress_rewinds_instead_of_route_too_far():
    """Reproduces the trial.log wp19 -> beacon teleport bug: progress must rewind cleanly."""
    plan = _make_straight_plan(120, 5.0, with_actions=True)
    progress = RouteProgress(plan)
    fc = FlightController(plan, timer_replay=True)

    # Advance to s=95 (resolving both altitude actions along the way).
    progress.resolved.add("r:v2:leg0:alt0:climb")
    progress.resolved.add("r:v2:leg0:alt1:climb")
    for rec in fc.records:
        rec.status = "executed_unverified"
        rec.elapsed = rec.duration
    progress.s = 95.0
    progress.local_edge = 18

    # Player is teleported back to beacon at (0.5, 0.2) — 94.5 units behind progress.s!
    assert progress.rejoin((0.5, 0.2), max_cross=2.5, window_before=3.0, window_after=6.0) is None
    hit = progress.rejoin_after_teleport((0.5, 0.2), max_cross=4.5, now=100.0)
    assert hit is not None
    lp, edge, rewound = hit
    assert lp == 0 and edge == 0
    assert progress.s < 2.0
    assert progress.cross_track < 1.0
    assert set(rewound) == {"r:v2:leg0:alt0:climb", "r:v2:leg0:alt1:climb"}
    assert len(progress.resolved) == 0

    count = fc.rewind_actions(rewound)
    assert count == 2
    assert all(r.status == "pending" and r.elapsed == 0.0 for r in fc.records)


def test_rollback_controller_retraces_and_aborts_on_divergence():
    rb = RouteRollbackController(min_backtrack=4.0, max_backtrack=10.0, arrive_radius=2.0, diverge_limit=1.5)
    for i in range(10):
        rb.record((float(i * 2), 0.0), s=float(i * 2), leg_pos=0, local_edge=i, cross_track=0.2, speed=4.0, stalled_sec=0.0, now=float(i))
    assert len(rb.crumbs) == 10

    start = rb.begin((18.0, 0.0), leg_pos=0, local_edge=9, current_s=18.0, camera_deg=0.0, now=12.0)
    assert start.active and start.target is not None
    assert 8.0 <= start.target.s <= 14.0

    # Moving toward target (east bearing=0, target is west=180 -> S key)
    bearing_fn = lambda a, b: (np.degrees(np.arctan2(b[1] - a[1], b[0] - a[0])) % 360.0)
    step1 = rb.tick((15.0, 0.0), bearing_fn=bearing_fn, heading_deg=0.0, camera_deg=0.0, camera_quality=0.9, now=12.3)
    assert step1.status == "retracing"
    assert "S" in step1.keys

    # Arriving at target
    arrived = rb.tick(start.target.world, bearing_fn=bearing_fn, heading_deg=0.0, camera_deg=0.0, camera_quality=0.9, now=12.8)
    assert arrived.status == "arrived"
    assert rb.successful_rollbacks == 1

    # Next rollback diverging must abort immediately
    rb._cooldown_until = 0.0
    s2 = rb.begin((12.0, 0.0), leg_pos=0, local_edge=6, current_s=12.0, camera_deg=0.0, now=15.0)
    assert s2.active
    abort = rb.tick((16.0, 0.0), bearing_fn=bearing_fn, heading_deg=0.0, camera_deg=0.0, camera_quality=0.9, now=15.2)
    assert abort.status == "aborted"
    assert abort.reason == "diverging"


def test_navigator_v2_caps_unplanned_clearance_climb():
    tf = map_transform("fls")
    wps = [{"x": round(tf.world_to_canvas(float(i * 5), 0.0)[0], 2),
            "y": round(tf.world_to_canvas(float(i * 5), 0.0)[1], 2)} for i in range(10)]
    route = Route.from_dict({
        "id": "cap_test", "name": "cap_test", "region": "fls", "type": "route", "loop": False,
        "segments": [{"index": 0, "mode": "fly", "action": "move", "waypoints": wps, "altitudeEvents": []}],
    })
    now = [0.0]
    nav = Navigator(clock=lambda: now[0], control_v2=True)
    nav.set_route(route)
    assert nav.rollback is not None

    # Simulate stalling repeatedly at the same spot with no breadcrumbs.
    px, py = tf.world_to_canvas(2.0, 0.0)
    climbs = 0
    for tick in range(1, 60):
        now[0] = tick * 1.0
        cmd = nav.update(Pose(px, py, 0.0, now[0], 0.9), SimpleNamespace(seq=tick), now[0], camera_deg=0.0, camera_quality=0.9)
        if cmd.extra.get("fly_action") == "clearance_lift":
            climbs += 1
        # Reset backoff/escape timers to try forcing more clearance climbs
        nav._fly_tried_clearance = False
        nav._next_clearance_at = -1e9
        nav._escape_level = 0
        nav.progress.stalled_sec = 2.0
    assert nav._unplanned_climb_sec <= 4.21


def _textured_scene(seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = rng.integers(30, 220, size=(270, 480), dtype=np.uint8)
    for y in range(60, 210, 18):
        for x in range(105, 165, 16):
            cv2.rectangle(img, (x, y), (x + 8, y + 9), int((x + y) % 255), -1)
        for x in range(315, 385, 16):
            cv2.circle(img, (x, y), 5, int((x * 2 + y) % 255), -1)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def test_view_tracker_diagnostics_and_closed_loop_abort(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    plan = _make_straight_plan(40, 5.0, with_actions=False)
    progress = RouteProgress(plan)

    ref_bgr = _textured_scene(42)
    enc = encode_masked_scene(ref_bgr)
    assert enc is not None
    key = store_anchor(enc)
    assert key is not None
    save_views("fls", plan.ordered_legs[0].points_canvas, [(1, key), (3, key)])

    tracker = ViewTracker()
    # Ineligible frame sets diagnostic reason
    assert tracker.observe(progress, SimpleNamespace(image=ref_bgr, seq=1), 1.0, False) is None
    assert tracker.last_diag.get("reason") == "ineligible"

    # Shift live frame down by 14 px at waypoint 1 (s=5.0)
    progress.s = 5.0
    shifted14 = np.roll(ref_bgr, 14, axis=0)
    assert tracker.observe(progress, SimpleNamespace(image=shifted14, seq=2), 2.0, True) is None
    assert tracker.last_diag.get("reason") == "pending_confirm"
    out = tracker.observe(progress, SimpleNamespace(image=shifted14, seq=3), 2.2, True)
    assert out is not None and out["pitch"] > 0 and "elapsedMs" in out

    # Now at waypoint 3 (s=15.0), simulate shift WORSENING to +26 px within 6s -> must abort closed-loop!
    progress.s = 15.0
    shifted26 = np.roll(ref_bgr, 26, axis=0)
    assert tracker.observe(progress, SimpleNamespace(image=shifted26, seq=4), 3.0, True) is None
    assert tracker.aborted is True
    assert tracker.last_diag.get("reason") == "closed_loop_aborted"


def test_recorder_saves_pitch_events_alongside_views(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    now = [10.0]
    hub = SimpleNamespace(last_seq=0, latest=lambda: None, wait_next=lambda *a, **k: None)
    loc = SimpleNamespace(locate=lambda *a, **k: None)
    rec = RouteRecorder(hub, loc, route_id="pitch_rec", region="fls", use_thread=False, clock=lambda: now[0])
    rec.start_segment("fly", "move")
    rec.sample_pose(4000.0, 4000.0, 0.0, "fls")
    now[0] = 10.5
    rec.sample_pose(4100.0, 4000.0, 0.0, "fls")
    ev = rec.record_pitch_delta(45.0)
    assert ev is not None and ev["dy"] == 45.0
    now[0] = 10.7
    ev2 = rec.record_pitch_delta(30.0)
    assert ev2 is not None and ev2["dy"] == 75.0
    now[0] = 11.5
    rec.sample_pose(4200.0, 4000.0, 0.0, "fls")
    seg = rec.finish_segment()
    pts = [(w["x"], w["y"]) for w in seg["waypoints"]]
    saved_pitch = read_pitch_events("fls", pts)
    assert len(saved_pitch) == 1
    assert saved_pitch[0]["dy"] == 75.0
    assert rec.segment_quality(0)["pitchEvents"] == 1


def test_spiral_climb_holds_space_continuously_and_disables_sprint(clock):
    from engine.automation.core.contracts import map_transform
    from engine.automation.core.flight_control import FlightController
    from engine.automation.core.navigator import Navigator, Pose, Route
    from engine.automation.core.route_plan import from_route_dict
    from engine.automation.core.route_progress import RouteProgress
    from engine.automation.tests.helpers import FakeBackend

    # Exact spiral cliff climb from hzr_fls_full3 (wp 154..160)
    pts = [
        [3364.0, 6262.0], [3364.0, 6260.0], [3364.0, 6256.0],
        [3370.0, 6260.0], [3374.0, 6266.0], [3378.0, 6268.0], [3378.0, 6248.0],
    ]
    route_dict = dict(
        id="spiral_test", name="spiral_test", region="fls",
        segments=[dict(
            index=0, mode="fly", action="move", waypoints=pts,
            altitudeEvents=[dict(kind="climb", x=3364.0, y=6262.0, atWaypoint=0, endWaypoint=5, duration=4.88)],
        )],
    )
    plan = from_route_dict(route_dict)
    backend = FakeBackend()
    flight = FlightController(plan, backend=backend, clock=clock)
    p = RouteProgress(plan)
    tf = map_transform("fls")
    p.reset(tf.canvas_to_world(3364.0, 6262.0))

    # Even with forward=False (turning inside spiral) and zero horizontal progress, SPACE must stay held!
    for step in range(5):
        clock.advance(0.6)
        p.update(tf.canvas_to_world(3364.0, 6262.0), clock(), requested_motion=True)
        flight.tick(clock(), progress=p, forward=(step % 2 == 0))
    assert ("down", "SPACE") in backend.ops
    assert flight.records[0].status == "executing", "spiral climb must keep holding SPACE instead of aborting"
    assert flight._held_key == "SPACE"

    # Complete remaining duration
    clock.advance(2.5)
    flight.tick(clock(), progress=p, forward=False)
    assert flight.records[0].status != "executing"
    assert flight.records[0].reason != "lift_turn_or_brake"
    assert flight.records[0].reason != "lift_no_progress"
    assert backend.keyguard.empty

    # Navigator must also disable sprint (SHIFT) while approaching/inside the spiral climb
    route = Route.from_dict(route_dict)
    nav = Navigator(control_v2=True)
    nav.set_route(route)
    cmd = nav.update(Pose(3364.0, 6262.0, 270.0, 1.0, 1.0), None, 1.0)
    assert cmd.sprint is False, "must not sprint (SHIFT) inside a spiral climb"
    # Long spiral climb without a recorded descend queues low-altitude CTRL debt
    assert flight.pending_low_altitude_debt > 0.0


def test_realtime_altitude_debt_repay_on_smooth_cruise():
    from engine.automation.core.contracts import map_transform
    from engine.automation.core.navigator import Navigator, Pose, Route

    tf = map_transform("fls")
    wps = [{"x": round(tf.world_to_canvas(float(i * 10), 0.0)[0], 2),
            "y": round(tf.world_to_canvas(float(i * 10), 0.0)[1], 2)} for i in range(10)]
    route = Route.from_dict({
        "id": "debt_test", "name": "debt_test", "region": "fls", "type": "route", "loop": False,
        "segments": [{"index": 0, "mode": "fly", "action": "move", "waypoints": wps, "altitudeEvents": []}],
    })
    nav = Navigator(control_v2=True)
    nav.set_route(route)
    nav._altitude_debt_sec = 0.45
    # Establish smooth cruise velocity (> 2.2 m/s) along heading 0 deg
    p0 = tf.world_to_canvas(0.0, 0.0)
    p1 = tf.world_to_canvas(4.0, 0.0)
    nav.update(Pose(p0[0], p0[1], 0.0, 1.0, 1.0), None, 1.0)
    cmd = nav.update(Pose(p1[0], p1[1], 0.0, 1.5, 1.0), None, 1.5)
    assert cmd.extra.get("fly_action") == "altitude_debt_repay"
    assert cmd.extra.get("fly_keys") == ["W", "CTRL"]
    assert cmd.sprint is False
    assert nav._altitude_debt_sec == 0.0


def test_stalled_fly_at_4m_crosstrack_triggers_spiral_unstick_and_tracks_debt():
    from engine.automation.core.contracts import map_transform
    from engine.automation.core.navigator import Navigator, Pose, Route

    tf = map_transform("fls")
    wps = [{"x": round(tf.world_to_canvas(float(i * 10), 0.0)[0], 2),
            "y": round(tf.world_to_canvas(float(i * 10), 0.0)[1], 2)} for i in range(6)]
    route = Route.from_dict({
        "id": "wall_stall_test", "name": "wall_stall_test", "region": "fls", "type": "route", "loop": False,
        "segments": [{"index": 0, "mode": "fly", "action": "move", "waypoints": wps, "altitudeEvents": []}],
    })
    nav = Navigator(control_v2=True)
    nav.set_route(route)
    # Reproduce log 1798086163254-9 wp 6: stuck ~4.2m off centerline, heading aligned toward lookahead, zero movement for 1.5s
    # 3-stage unstick: Phase 1 backoff (S) -> Phase 2 solid climb (SPACE for 1.2s) -> Phase 3 spiral turn (A/D+SPACE+yaw)
    px, py = tf.world_to_canvas(5.0, 4.2)
    bearing = tf.bearing_deg((5.0, 4.2), (8.2, 0.0))
    nav.update(Pose(px, py, bearing, 1.0, 1.0), None, 1.0)
    for t, key in [(2.5, "A"), (4.1, "D")]:
        probe = nav.update(Pose(px, py, bearing, t, 1.0), None, t)
        assert probe.extra["fly_keys"] == [key] and not probe.sprint
        assert getattr(nav, "_altitude_debt_sec", 0.) == 0
    cmd1 = nav.update(Pose(px, py, bearing, 5.8, 1.0), None, 5.8)
    assert cmd1.extra.get("fly_action") == "unstick_backoff"
    assert cmd1.extra.get("fly_keys") == ["S"]
    assert cmd1.yaw_delta == 0
    assert cmd1.sprint is False

    cmd2 = nav.update(Pose(px, py, bearing, 6.6, 1.0), None, 6.6)
    assert cmd2.extra.get("fly_action") == "unstick_climb"
    assert cmd2.extra.get("fly_keys") == ["SPACE"]
    assert cmd2.yaw_delta == 0
    assert cmd2.sprint is False

    cmd3 = nav.update(Pose(px, py, bearing, 7.7, 1.0), None, 7.7)
    assert cmd3.extra.get("fly_action") == "spiral_unstick"
    assert "SPACE" in (cmd3.extra.get("fly_keys") or [])
    assert abs(cmd3.yaw_delta) >= 20
    assert cmd3.sprint is False
    assert nav._altitude_debt_sec >= 1.2


def test_set_global_edge_resets_best_effective_s_preventing_false_stall_loop():
    from engine.automation.core.contracts import map_transform
    from engine.automation.core.navigator import Navigator, Pose, Route

    tf = map_transform("fls")
    wps = [{"x": round(tf.world_to_canvas(float(i * 10), 0.0)[0], 2),
            "y": round(tf.world_to_canvas(float(i * 10), 0.0)[1], 2)} for i in range(10)]
    route = Route.from_dict({
        "id": "loop_fix_test", "name": "loop_fix_test", "region": "fls", "type": "route", "loop": False,
        "segments": [{"index": 0, "mode": "fly", "action": "move", "waypoints": wps, "altitudeEvents": []}],
    })
    nav = Navigator(control_v2=True)
    nav.set_route(route)
    # Simulate having progressed deep into the route (best_effective_s = 60.0), then resetting back to edge 0.
    nav.progress.best_effective_s = 60.0
    nav.progress.stalled_sec = 9.0
    nav.progress.set_global_edge(0)
    assert nav.progress.best_effective_s == 0.0
    assert nav.progress.stalled_sec == 0.0
    # Flying forward from x=0 to x=15 must keep stalled_sec == 0.0 (never trigger false escape loop!).
    for step in range(4):
        px, py = tf.world_to_canvas(float(step * 5), 0.0)
        cmd = nav.update(Pose(px, py, 0.0, float(step + 1), 1.0), None, float(step + 1))
        assert cmd.escape is None
    assert nav.progress.stalled_sec == 0.0


def test_set_global_edge_unresolves_actions_and_noncritical_miss_skips_cleanly():
    from engine.automation.core.route_plan import from_route_dict
    from engine.automation.core.route_progress import RouteProgress
    from engine.automation.core.flight_control import FlightController
    from engine.automation.core.route_optimizer import erase_loops

    tf = map_transform("fls")
    wps = [{"x": round(tf.world_to_canvas(float(i * 10), 0.0)[0], 2),
            "y": round(tf.world_to_canvas(float(i * 10), 0.0)[1], 2)} for i in range(8)]
    plan = from_route_dict({
        "id": "miss_skip_test", "name": "miss_skip_test", "region": "fls", "type": "route", "loop": False,
        "segments": [{
            "index": 0, "mode": "fly", "action": "move", "waypoints": wps,
            "altitudeEvents": [
                {"kind": "descend", "x": wps[2]["x"], "y": wps[2]["y"], "atWaypoint": 2, "duration": 0.4},
            ],
        }],
    })
    progress = RouteProgress(plan)
    aid = plan.events[0].action_id
    progress.resolved.add(aid)
    assert aid in progress.resolved

    # 1) set_global_edge(0) after segment escape teleport MUST unresolve actions at/after wp 0!
    progress.set_global_edge(0)
    assert aid not in progress.resolved

    # 2) Even if a non-critical descend is flown past on a regular auto-route, mark skipped (never fatal failure!).
    fc = FlightController(plan, backend=None, lap=0)
    progress.s = 35.0  # past wp 2 (arc_s=20.0) + 0.6
    fc.tick(now=10.0, progress=progress, active=True, forward=True)
    assert fc.records[0].status == "skipped"
    assert fc.failures() == []

    # 3) Dense slow straight-line points must NOT be miscounted as loops by erase_loops()
    straight_dense = [(1000.0 + i * 3.0, 2000.0) for i in range(15)]
    _erased, loops = erase_loops(straight_dense, merge_radius=14.0)
    assert loops == 0





