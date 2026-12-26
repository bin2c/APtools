"""Synthetic frames through the same timed flight controller as the boss runner."""
from types import SimpleNamespace
import cv2
import pytest

from engine.automation.core import boss_runtime as boss
from engine.automation.core.flight_control import FlightController
from engine.automation.core.route_progress import RouteProgress
from engine.automation.core.scene_verify import SceneVerifier
from engine.automation.tests.helpers import FakeBackend
from tools.replay_tests.round005_common import synthetic_scene


@pytest.mark.parametrize("case,expected", [
    ("arrival", "verified"), ("offset", "failed"), ("rotation", "insufficient_evidence"),
    ("frozen", "insufficient_evidence"), ("blank", "insufficient_evidence"),
    ("missing", "insufficient_evidence"),
])
def test_flight_evidence(case, expected):
    target = boss.BossTargetCatalog().resolve("菜鸡")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    progress = RouteProgress(plan)
    frame = synthetic_scene(888)

    def warp(deg, dy):
        matrix = cv2.getRotationMatrix2D((240, 135), deg, 1)
        matrix[1, 2] += dy
        return cv2.warpAffine(frame, matrix, (480, 270))

    verifier = SceneVerifier(index=SimpleNamespace(), cache=SimpleNamespace(get=lambda _: frame))
    backend = FakeBackend()
    flight = FlightController(plan, backend=backend, scene_verifier=None if case == "missing" else verifier)
    rec = flight.records[0]
    assert rec.critical
    progress.pending_event = rec.base_action_ids[0]
    before = frame if case == "frozen" else warp(4, 0) if case == "rotation" else warp(0, -24)
    after = frame * 0 if case == "blank" else warp(0, 25) if case == "offset" else frame
    flight.tick(0, before, progress, seq=1)
    assert rec.key_sent
    flight.tick(rec.duration + .01, after, progress, seq=2)
    assert rec.status == expected, rec.reason
    assert (progress.pending_event is None) == (case == "arrival")
    assert backend.keyguard.empty


def test_held_key_reissued_after_external_release():
    from engine.automation.core.boss_io import held_apply
    backend, held = FakeBackend(), set()
    held_apply(backend, held, "W", True)
    backend.keyguard.release_all()
    held_apply(backend, held, "W", True)
    assert backend.ops.count(("down", "W")) == 2
    held_apply(backend, held, "W", False)
    assert backend.keyguard.empty


def test_thundercloud_next_recorded_lift_only():
    from engine.automation.core.boss_follow import _nearby_climb
    target = boss.BossTargetCatalog().resolve("雷雷云")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    progress = RouteProgress(plan)
    points = plan.ordered_legs[0].points_world
    assert _nearby_climb(progress, points[0]) is None
    progress.s = plan.events[0].arc_s
    progress.resolve_action(plan.events[0].action_id)
    assert _nearby_climb(progress, points[4]) == plan.events[1].action_id
    assert _nearby_climb(progress, points[-1]) is None
    for action in plan.events:
        if action.mode == "hover":
            progress.s = action.arc_s
            assert _nearby_climb(progress, points[action.sample_start]) is None
            break
        progress.resolve_action(action.action_id)


def test_boss_short_capture_gap_does_not_chop_forward(clock, monkeypatch):
    from engine.automation.core import boss_follow
    from engine.automation.tests.helpers import StubHub, Fix
    from engine.automation.core.config_schema import default_store
    from engine.automation.core.steering import SteeringDecision
    target = boss.BossTargetCatalog().resolve("雷雷云")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    backend = FakeBackend()
    hub = StubHub(clock)
    state = SimpleNamespace(done=False)
    calls = []
    def wait(seq, timeout):
        clock.advance(.05)
        calls.append(seq)
        if len(calls) == 3:
            return None
        if len(calls) == 4:
            state.done = True
        return hub._next()
    hub.wait_next = wait
    monkeypatch.setattr(boss_follow.SteeringController, "decide", lambda *a, **kw:
        SteeringDecision(0, True, False, False, 0, 0, 0, "camera", 0, .05, "aligned"))
    anchor = boss_follow.default_anchor_catalog().lookup(target.region, target.anchor_id or target.name)
    xy = boss_follow.map_transform(target.region).world_to_canvas(*anchor.spawn_xy)
    result = boss_follow.follow_plan(plan=plan, target=target, bus=hub, backend=backend,
        locator=SimpleNamespace(locate=lambda *a, **kw: Fix(*xy)), mount=SimpleNamespace(ensure_mode=lambda mode: True),
        session=SimpleNamespace(touch=lambda: None, cancelled=False, paused=False),
        teleport=SimpleNamespace(teleport=lambda *a, **kw: SimpleNamespace(ok=True)),
        stop_event=SimpleNamespace(is_set=lambda: state.done or len(calls)>6), clock=clock,
        sleep=clock.sleep, report=lambda *a: None, on_event=None, task_cfg={}, nav_cfg=default_store().load("navigation"))
    assert result == (False, "stopped") and backend.keyguard.empty
    assert backend.ops.count(("down", "W")) == 1 and backend.ops.count(("up", "W")) == 1


@pytest.mark.parametrize("case,expected", [
    ("settled", "verified"), ("near", "executed_unverified"),
    ("off_route", "insufficient_evidence"), ("mismatch", "failed"),
])
def test_thundercloud_hover_recheck(clock, case, expected):
    target = boss.BossTargetCatalog().resolve("雷雷云")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    progress = RouteProgress(plan)
    backend = FakeBackend()
    seen = []
    def verify(rec, before, after):
        seen.append(after.seq)
        if case == "settled" and len(seen) > 1:
            return "verified", "scene_verified", ""
        if case == "mismatch":
            return "failed", "altitude_mismatch", "vertical_offset"
        return "insufficient_evidence", "insufficient_landmarks:not_enough_ratio_matches", "live_scene_not_matchable"
    flight = FlightController(plan, backend=backend, clock=clock, preset_recheck=True,
        scene_verifier=SimpleNamespace(available=True, verify=verify))
    rec = next(r for r in flight.records if r.mode == "hover")
    assert (rec.sample_start, rec.sample_end, rec.duration) == (10, 45, 8)
    for earlier in flight.records:
        if earlier is rec:
            break
        earlier.status = "verified"
        for base in earlier.base_action_ids:
            progress.resolve_action(base)
    progress.set_global_edge(10)
    progress.pending_event = rec.base_action_ids[0]
    world = (-309.20257, 82.14614) if case != "off_route" else (-320., 82.)
    def tick(seq, dt):
        clock.advance(dt)
        progress.update(world, clock(), frame_seq=seq)
        flight.tick(clock(), SimpleNamespace(seq=seq), progress, seq=seq)
    tick(1, 0)
    tick(2, 8)
    assert backend.keyguard.empty
    if case != "mismatch":
        tick(3, .1)
        assert seen == [2]
        tick(4, .4)
        if case != "settled":
            tick(5, .5)
    assert rec.status == expected
    assert backend.ops.count(("down", "SPACE")) == 1
    assert (progress.pending_event is None) == (case in ("settled", "near"))


def test_thundercloud_preserves_full_8s_hover_climb_and_skips_overshot_micro_taps(clock):
    """Regression for 雷雷云 height_action_failed:
    1) Overshooting a non-critical 0.2s moving timer micro-tap must not abort the preset.
    2) The calibrated 8.0s hover cliff climb must hold SPACE for the full 8.0s (not capped at 5.5s).
    """
    target = boss.BossTargetCatalog().resolve("雷雷云")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    progress = RouteProgress(plan)
    backend = FakeBackend()
    flight = FlightController(
        plan, backend=backend, clock=clock, lap=progress.lap, preset_recheck=True,
        scene_verifier=SimpleNamespace(available=True, verify=lambda *_a, **_kw: ("verified", "scene_verified", "")),
    )

    # 1. Flying past non-critical micro-taps #0..#4 (arc_s 11.56..15.76) skips them cleanly without failure
    progress.s = 16.0
    flight.tick(clock(), SimpleNamespace(seq=1), progress, seq=1)
    assert not flight.failures(), f"overshot non-critical micro-taps must not fail: {flight.failures()}"
    for rec in flight.records[:4]:
        assert rec.status == "skipped"

    # 2. The critical 8.0s hover climb (#5) MUST NOT be truncated to 5.5s by max_spiral_climb_sec
    hover_rec = flight.records[-1]
    assert hover_rec.mode == "hover" and hover_rec.duration == 8.0
    progress.set_global_edge(10)
    progress.pending_event = hover_rec.base_action_ids[0]
    flight.tick(clock(), SimpleNamespace(seq=2), progress, seq=2)
    assert hover_rec.duration == 8.0, f"calibrated hover climb duration was truncated to {hover_rec.duration}s"
    assert hover_rec.status == "executing"

    # At 6.0s (> 5.5s), SPACE must STILL be held (not finished early!)
    clock.advance(6.0)
    flight.tick(clock(), SimpleNamespace(seq=3), progress, seq=3)
    assert hover_rec.status == "executing"
    assert not backend.keyguard.empty

    # At 8.05s, full calibrated climb completes cleanly
    clock.advance(2.05)
    flight.tick(clock(), SimpleNamespace(seq=4), progress, seq=4)
    assert hover_rec.status == "verified"
    assert backend.keyguard.empty


def test_thundercloud_completed_8s_climb_continues_despite_vertical_offset_pitch_mismatch(clock):
    """Regression for real log boss-ui-1798217465486:
    After holding SPACE for the full calibrated 8.0s hover climb right on the route,
    a camera-pitch vertical_offset=-85.567 scene mismatch must NOT abort the approach.
    """
    target = boss.BossTargetCatalog().resolve("雷雷云")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    progress = RouteProgress(plan)
    backend = FakeBackend()
    calls = [0]

    def verify(rec, before=None, after=None):
        calls[0] += 1
        if calls[0] <= 2:
            return "insufficient_evidence", "insufficient_landmarks:not_enough_ratio_matches", "live_scene_not_matchable"
        return "failed", "altitude_mismatch", "vertical_offset=-85.567"

    flight = FlightController(
        plan,
        backend=backend,
        clock=clock,
        preset_recheck=True,
        accept_timed_preset_mismatch=True,
        scene_verifier=SimpleNamespace(available=True, verify=verify),
    )
    hover_rec = next(r for r in flight.records if r.mode == "hover")
    for earlier in flight.records:
        if earlier is hover_rec:
            break
        earlier.status = "verified"
        for base in earlier.base_action_ids:
            progress.resolve_action(base)

    progress.set_global_edge(10)
    progress.pending_event = hover_rec.base_action_ids[0]
    world = (-309.20257, 82.14614)

    def tick(seq, dt):
        clock.advance(dt)
        progress.update(world, clock(), frame_seq=seq)
        flight.tick(clock(), SimpleNamespace(seq=seq), progress, seq=seq)

    tick(1, 0.0)
    tick(2, 8.0)   # full 8.0s SPACE hold finishes -> recheck #1 insufficient_landmarks
    tick(3, 0.45)  # recheck #2 insufficient_landmarks
    tick(4, 0.45)  # recheck #3 returns vertical_offset=-85.567 -> accepted as timed_climb_near_route!

    assert not flight.failures()
    assert hover_rec.status == "executed_unverified"
    assert hover_rec.evidence == "timed_climb_near_route"
    assert "vertical_offset=-85.567" in hover_rec.reason
    assert progress.pending_event is None
    assert backend.keyguard.empty


def test_thundercloud_completed_8s_climb_allows_flying_mount_braking_coast(clock):
    """Regression for real log boss-ui-1798220080764:
    Flying mount braking inertia during the 8.0s hover climb carries the player ~6.5m west along
    the route corridor toward pt[47..48]; timed_climb_near_route must still accept and continue.
    """
    target = boss.BossTargetCatalog().resolve("雷雷云")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    progress = RouteProgress(plan)
    backend = FakeBackend()

    flight = FlightController(
        plan,
        backend=backend,
        clock=clock,
        preset_recheck=True,
        accept_timed_preset_mismatch=True,
        scene_verifier=SimpleNamespace(
            available=True,
            verify=lambda rec, before=None, after=None: (
                "insufficient_evidence",
                "insufficient_landmarks:not_enough_ratio_matches",
                "live_scene_not_matchable",
            ),
        ),
    )
    hover_rec = next(r for r in flight.records if r.mode == "hover")
    for earlier in flight.records:
        if earlier is hover_rec:
            break
        earlier.status = "verified"
        for base in earlier.base_action_ids:
            progress.resolve_action(base)

    progress.set_global_edge(46)
    progress.pending_event = hover_rec.base_action_ids[0]
    # Player coasted ~6.6m west from pt[45]=(-308.9, 83.9) toward pt[48]=(-316.5, 86.2) during hover braking
    coasted_world = (-315.4, 85.2)

    def tick(seq, dt):
        clock.advance(dt)
        progress.update(coasted_world, clock(), frame_seq=seq)
        flight.tick(clock(), SimpleNamespace(seq=seq), progress, seq=seq)

    tick(1, 0.0)
    tick(2, 8.0)
    tick(3, 0.45)
    tick(4, 0.45)

    assert not flight.failures()
    assert hover_rec.status == "executed_unverified"
    assert hover_rec.evidence == "timed_climb_near_route"
    assert progress.pending_event is None
    assert backend.keyguard.empty


def test_thundercloud_hover_completion_advances_past_jitter_cluster(clock):
    """Regression for real log boss-ui-1798225396063:
    After the 8.0s hover climb (samples 10..45) finishes while local_edge was inside the
    stationary noise cluster (e.g. edge 21, len=0.000), progress MUST advance past sample 45
    so the mount locks onto edge 46 heading west toward 雷雷云 instead of orbiting edge 21.
    """
    target = boss.BossTargetCatalog().resolve("雷雷云")
    data, key = boss.load_preset_for(target)
    plan = boss.from_preset(data, key=key, region=target.region)
    progress = RouteProgress(plan)
    backend = FakeBackend()
    flight = FlightController(
        plan,
        backend=backend,
        clock=clock,
        preset_recheck=True,
        accept_timed_preset_mismatch=True,
        scene_verifier=SimpleNamespace(
            available=True,
            verify=lambda rec, before=None, after=None: (
                "insufficient_evidence",
                "insufficient_landmarks:too_few_inliers",
                "live_scene_not_matchable",
            ),
        ),
    )
    hover_rec = next(r for r in flight.records if r.mode == "hover")
    for earlier in flight.records:
        if earlier is hover_rec:
            break
        earlier.status = "verified"
        for base in earlier.base_action_ids:
            progress.resolve_action(base)

    # Exact state from boss-ui-1798225396063: stuck on zero-length edge 21 inside hover cluster 10..45
    progress.set_global_edge(21)
    progress.pending_event = hover_rec.base_action_ids[0]
    world_after_climb = (-312.3759530069033, 85.13842546055292)

    def tick(seq, dt):
        clock.advance(dt)
        progress.update(world_after_climb, clock(), requested_motion=True, frame_seq=seq)
        flight.tick(clock(), SimpleNamespace(seq=seq), progress, seq=seq)

    tick(1, 0.0)
    tick(2, 8.0)
    tick(3, 0.45)
    tick(4, 0.45)

    assert not flight.failures()
    assert progress.pending_event is None
    assert progress.local_edge >= 45, f"hover completion failed to skip jitter cluster: edge={progress.local_edge}"

    # Next frame after hover finishes MUST project cleanly onto edge 46 heading west toward the boss
    clock.advance(0.1)
    res = progress.update(world_after_climb, clock(), requested_motion=True, frame_seq=5)
    assert res.edge == 46
    assert res.cross_track < 0.6
    la = progress.lookahead_world(4.2)
    assert la[0] < world_after_climb[0] - 2.0, f"lookahead aimed backwards ({la}) instead of west toward boss"
    assert not progress.stalled()





@pytest.mark.parametrize("auto_loot", [True, False])
def test_boss_real_config_lock_cast_and_loot(clock, auto_loot):
    from threading import Event
    from engine.automation.core.boss_combat_runtime import run_combat_round
    from engine.automation.core.boss_engagement import EngagementTracker
    from engine.automation.perception.combat_hud import CombatHud, HudSnapshot
    from engine.automation.core.config_schema import default_store
    target = boss.BossTargetCatalog().resolve("雷雷云")
    backend = FakeBackend()
    hud = CombatHud(clock=clock)
    settings = default_store().load("tasks")["boss"]
    def wait(seq, timeout):
        clock.advance(.4)
        return SimpleNamespace(seq=seq+1, ts=clock(), image=seq)
    def detect(i, ts):
        return HudSnapshot(loading=False, active_slot=1, party={"alive_slots": [1]},
            boss={"present": i > 0, "hp_ratio": .8 if i < 10 else .0},
            skills={"r_ready": True, "e_ready": True}, ts=ts)
    hud.detect = detect
    result = run_combat_round(bus=SimpleNamespace(wait_next=wait), backend=backend,
        hud=hud, encounter=SimpleNamespace(detect_lock_marker=lambda i: (i > 0, .1)),
        tracker=EngagementTracker(target), target=target, stop_event=Event(), clock=clock,
        sleep=clock.sleep, report=lambda *_: None, name_provider=lambda f: target.name if f.image else None,
        max_duration_sec=10, auto_loot=auto_loot, boss_config=settings)
    assert ("mouse", "middle", True) in backend.ops
    assert result["victory"] and result["ult"] + result["skill"] > 0
    assert backend.ops.count(("down", settings["loot"]["key"])) == 0
    assert backend.keyguard.empty
