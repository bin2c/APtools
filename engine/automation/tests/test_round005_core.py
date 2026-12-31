"""ROUND-005 focused unit/integration tests (also exercised by the offline audit)."""

from __future__ import annotations

from copy import deepcopy
import math
from types import SimpleNamespace

from engine.automation.core.anchor_catalog import AnchorCatalog
from engine.automation.core.boss_engagement import BossTargetCatalog, EngagementTracker
from engine.automation.core.config_schema import default_store
from engine.automation.core.contracts import map_transform
from engine.automation.core.exploration_session import ExplorationSession, InputBlocked, WindowBusyError
from engine.automation.core.flight_control import FlightController
from engine.automation.core.map_teleport import TeleportOutcome
from engine.automation.core.navigator import Navigator, Pose, Route
from engine.automation.core.route_plan import from_route, from_route_dict
from engine.automation.core.route_progress import RouteProgress
from engine.automation.core.scene_cache import SceneCache
from engine.automation.core.steering import SteeringController
from engine.automation.core.sweep import SweepController
from engine.automation.tasks.auto_route import AutoRouteTask
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.automation.tests.conftest import FakeClock
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub
from tools.replay_tests.round005_common import AuditBackend, AuditClock


def test_anchor_catalog_separates_icon_spawn_and_choice_modes():
    cat = AnchorCatalog()
    default = cat.resolve("xysg", "route", "tp_xysg_06")
    explicit = cat.resolve("xysg", "1000011", "tp_xysg_06")
    assert default.mode == "default" and explicit.mode == "explicit"
    assert default.anchor.local_id == explicit.anchor.local_id == "tp_xysg_06"
    icon = map_transform("xysg").world_to_canvas(*default.anchor.icon_xy)
    spawn = map_transform("xysg").world_to_canvas(*default.anchor.spawn_xy)
    assert abs(icon[0] - 2664.51) < 1.0 and abs(spawn[0] - 2699.24) < 1.0
    assert cat.resolve("xysg", "none", "tp_xysg_06").mode == "none"
    assert cat.resolve("xysg", "bad", "tp_xysg_06").reason == "unknown_beacon"
    assert cat.resolve("xysg", "tp_fls_01").reason == "region_mismatch"
    targets = BossTargetCatalog()
    thunder, butterfly = targets.resolve("雷雷云"), targets.resolve("森彩灵蝶")
    assert thunder.anchor_id and butterfly.anchor_id == "1001004"
    assert thunder.target_id != butterfly.target_id and thunder.route_id != butterfly.route_id
    assert butterfly.calibration == "calibrated"
    assert butterfly.preset_key.startswith("boss_xysg_")
    assert targets.resolve("鹿").name == "森境鹿"


def test_route_progress_circle_counterexample_stalls_and_ring_does_not():
    tf = map_transform("xysg")
    plan = from_route_dict({"id": "line", "name": "line", "region": "xysg", "waypoints": [[500, 500], [7500, 500]]})
    rp = RouteProgress(plan)
    rp.reset(now=0.0)
    first = None
    for i in range(241):
        t = i * 0.05
        a = 2 * math.pi * t / 4.0
        p = rp.update(tf.canvas_to_world(3000 + 40 * math.cos(a), 4000 + 40 * math.sin(a)), t,
                      requested_motion=True, active=True, frame_seq=i + 1)
        if rp.stalled() and first is None:
            first = t
    assert first is not None and first <= 6.05
    ring = [[1000, 1000], [3000, 1000], [3000, 3000], [1000, 3000], [1000, 1000]]
    rplan = from_route_dict({"id": "ring", "name": "ring", "region": "xysg", "waypoints": ring})
    rr = RouteProgress(rplan)
    rr.reset(point_world=tf.canvas_to_world(1000, 1000), now=0.0)
    false_stalls = 0
    for edge in range(4):
        a, b = ring[edge], ring[edge + 1]
        for k in range(1, 25):
            f = k / 24.0
            rr.update(tf.canvas_to_world(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f),
                      edge * 0.25 + f * 0.25, requested_motion=True)
            false_stalls += int(rr.stalled())
    assert false_stalls == 0 and rr.best_effective_s > rplan.total_world_length * 0.95


def test_route_progress_uturn_figure8_and_action_barrier():
    tf = map_transform("xysg")
    uturn = from_route_dict({"id": "u", "name": "u", "region": "xysg", "waypoints": [[1500, 2000], [3500, 2000], [1500, 2000]]})
    rp = RouteProgress(uturn)
    sw = tf.canvas_to_world(1500, 2000)
    rp.reset(point_world=sw, now=0.0)
    rp.update(sw, 0.1, requested_motion=False)
    assert not rp.segment_complete(sw, stopped=True)
    for k in range(1, 31):
        rp.update(tf.canvas_to_world(1500 + 2000 * k / 30.0, 2000), 0.1 + k * 0.1, requested_motion=True)
    assert not rp.segment_complete(tf.canvas_to_world(3500, 2000), stopped=True)
    for k in range(1, 31):
        rp.update(tf.canvas_to_world(3500 - 2000 * k / 30.0, 2000), 4.0 + k * 0.1, requested_motion=True)
    assert rp.segment_complete(tf.canvas_to_world(1500, 2000), stopped=True)

    dup_route = Route.from_dict({"id": "dup", "name": "dup", "region": "xysg", "loop": False, "segments": [
        {"index": 0, "mode": "fly", "action": "move", "scanDirs": 4, "timeoutSec": 20,
         "waypoints": [[1000, 1000], [2000, 1000], [2000, 1000], [3000, 1000]],
         "altitudeEvents": [{"kind": "climb", "x": 2000, "y": 1000, "atWaypoint": 1},
                            {"kind": "climb", "x": 2000, "y": 1000, "atWaypoint": 2}]}]})
    plan = from_route(dup_route)
    assert len(plan.events) == 2
    rr = RouteProgress(plan)
    rr.reset(point_world=tf.canvas_to_world(1000, 1000), now=0.0)
    seen = []
    for idx, (x, y) in enumerate([(1200, 1000), (1900, 1000), (2100, 1000), (2800, 1000)]):
        p = rr.update(tf.canvas_to_world(x, y), 0.1 + idx * 0.2, requested_motion=True)
        if p.pending_event and p.pending_event not in seen:
            seen.append(p.pending_event); rr.resolve_action(p.pending_event)
    assert len(seen) == 2
    assert not rr.segment_complete(tf.canvas_to_world(3000, 1000), stopped=True)


def test_steering_delay_duplicate_and_unknown_probe_budget():
    for delay in (0.17, 0.50):
        clock = AuditClock()
        steering = SteeringController({"nominal_gain_deg_per_count": 0.08})
        heading, pending = 0.0, []
        for step in range(260):
            now = step * 0.05
            dec = steering.decide(seq=step + 1, target_deg=90.0, heading_deg=heading, now=now,
                                  mode="fly" if delay > 0.4 else "walk", moving=False, wanted_forward=False)
            if dec.dx:
                pending.append((now + delay, dec.dx))
            for item in list(pending):
                if item[0] <= now + 1e-9:
                    heading = (heading + item[1] * 0.08) % 360.0
                    pending.remove(item)
        assert abs((heading - 90.0 + 180.0) % 360.0 - 180.0) <= 3.0
    s = SteeringController({})
    first = s.decide(seq=1, target_deg=120, heading_deg=0, now=0.0, wanted_forward=True)
    dup = s.decide(seq=1, target_deg=120, heading_deg=0, now=0.05, wanted_forward=True)
    assert first.dx != 0 and dup.dx == 0 and dup.reason == "duplicate_frame"
    probes = [s.decide(seq=k, target_deg=120, heading_deg=None, now=k * 0.4, wanted_forward=True) for k in range(2, 8)]
    assert sum(1 for x in probes if x.probe) <= 2 and not probes[-1].forward


def test_sweep_largest_gap_and_invalid_evidence():
    sw = SweepController({"step_deg": 40, "max_gap_deg": 48})
    sw.start(0.0)
    for i, a in enumerate([0, 40, 80, 120, 200, 240, 280, 320]):
        sw.observe(float(a), frame_seq=i + 1)
    gap, target, _s, _e = sw.largest_gap()
    assert abs(gap - 80.0) < 1e-6 and abs(target - 160.0) < 1e-6 and not sw.coverage_complete()
    assert sw.request_turn(120.0, now=1.0) is not None
    assert sw.confirm_turn(160.0, frame_seq=20, now=2.0)
    assert sw.coverage_complete() and sw.max_gap_deg_actual <= 48.0
    sw2 = SweepController({}); sw2.start(0.0); sw2.observe(0.0, frame_seq=1)
    sw2.request_turn(0.0, now=0.1)
    assert not sw2.observe(40.0, frame_seq=2, valid_frame=False)
    assert not sw2.confirm_turn(0.0, frame_seq=3, valid_frame=True)
    sw2.request_turn(0.0, now=0.4)
    assert not sw2.confirm_turn(210.0, frame_seq=4, valid_frame=True) and not sw2.observed
    # Higher mouse sensitivity (e.g. 65 deg actual for 40 deg requested) should confirm and adapt gain, not reset.
    sw3 = SweepController({"step_deg": 40, "max_gap_deg": 48})
    sw3.start(0.0)
    sw3.observe(0.0, frame_seq=1)
    act = sw3.request_turn(0.0, now=0.2)
    turned = (0.0 + (65.0 if act.delta_deg >= 0 else -65.0)) % 360.0
    assert act is not None and sw3.confirm_turn(turned, frame_seq=2, valid_frame=True, now=0.5)
    assert len(sw3.observed) == 2 and sw3.gain_deg_per_count > 0.08


def test_scene_cache_never_exceeds_budget_and_is_lru():
    cache = SceneCache(max_bytes=1024, loader=lambda key: __import__("numpy").zeros((10, 10), dtype="uint8"))
    for i in range(30):
        cache.get(f"k{i}")
    stats = cache.stats()
    assert stats["peak_bytes"] <= 1024 and stats["bytes"] <= 1024 and stats["evictions"] > 0
    assert cache.get("k0") is not None and cache.stats()["decoded_count"] == 31


def test_boss_engagement_mismatch_kill_and_fake_kill_rejections():
    target = BossTargetCatalog().resolve("黄羽阿尔比")
    tr = EngagementTracker(target)

    def obs(**kw):
        base = {"target_name": None, "target_present": False, "boss_hp": None, "lock_state": "unknown",
                "death_evidence": False, "switch_unconfirmed": False}
        base.update(kw); return base

    wrong = tr.observe(obs(target_name="星鳐", target_present=True, boss_hp=0.8, lock_state="locked"), 1.0)
    assert wrong.state == "target_mismatch" and wrong.completed_count_delta == 0
    tr2 = EngagementTracker(target)
    tr2.observe(obs(target_name=target.name, target_present=True, boss_hp=0.8, lock_state="locked"), 1.0)
    lost = tr2.observe(obs(target_name=None, target_present=False, boss_hp=None, lock_state="lost"), 1.1)
    assert lost.state == "lock_lost" and lost.completed_count_delta == 0
    vanished = tr2.observe(obs(lock_state="lost"), 8.0)
    assert vanished.state == "target_vanished"
    recovered = tr2.observe(obs(target_name=target.name, target_present=True, boss_hp=0.8, lock_state="locked"), 8.1)
    assert recovered.state == "fighting"
    assert not recovered.kill_confirmed

    tr3 = EngagementTracker(target)
    killed = None
    for i, hp in enumerate([0.3, 0.2, 0.1, 0.02, 0.01]):
        ev = tr3.observe(obs(target_name=target.name, target_present=True, boss_hp=hp, lock_state="locked"), 1.0 + i * 0.2)
        if ev.kill_confirmed:
            killed = ev; break
    assert killed is not None and killed.completed_count_delta == 1
    assert tr3.observe(obs(target_name=target.name, target_present=True, boss_hp=0.01, lock_state="locked"), 2.2).completed_count_delta == 0


def test_exploration_session_window_lock_pause_and_lease():
    clock = AuditClock()
    s1 = ExplorationSession("s1", "route", window_id=4242, clock=clock, start_watchdog=False)
    try:
        ExplorationSession("s2", "boss", window_id=4242, clock=clock, start_watchdog=False)
        assert False, "second owner must be rejected"
    except WindowBusyError:
        pass
    raw = AuditBackend(clock)
    wrapped = s1.bind_input(raw)
    wrapped.key_down("W")
    s1.pause("test")
    assert raw.keyguard.empty
    try:
        wrapped.key_down("W")
        assert False, "paused session must block new input"
    except InputBlocked:
        pass
    s1.resume(); wrapped.key_down("W")
    clock.advance(0.7)
    assert s1.check_lease(clock()) and raw.keyguard.empty
    s1.close()
    s3 = ExplorationSession("s3", "boss", window_id=4242, clock=clock, start_watchdog=False)
    s3.close()


def test_auto_route_control_v2_altitude_barrier_and_finish():
    class StubMount:
        def __init__(self): self.modes = []
        def ensure_mode(self, mode, **_kw):
            self.modes.append(mode)
            return SimpleNamespace(ok=True, mode=mode, reason="ok", attempts=0, state=mode)
    clock = FakeClock(); start = clock.now
    route = Route.from_dict({"id": "iv2", "name": "iv2", "region": "xysg", "type": "route", "loop": False, "segments": [
        {"index": 0, "mode": "fly", "action": "move", "scanDirs": 4, "timeoutSec": 30,
         "waypoints": [{"x": 2000, "y": 4000}, {"x": 2300, "y": 4000}, {"x": 2600, "y": 4000}],
         "altitudeEvents": [{"kind": "climb", "x": 2150, "y": 4000}]}]})
    events = []; backend = FakeBackend()
    task = AutoRouteTask(hub=StubHub(clock), locator=FakeLocator(lambda c, ts: Fix(min(2600, 2000 + (ts - start) * 60), 4000, 0.0)),
                         backend=backend, route=route, clock=clock, sleep=clock.sleep, control_v2=True,
                         start_teleport_handler=lambda _p: TeleportOutcome(True, beacon={"x": 2000, "y": 4000}),
                         mount_controller=StubMount(), on_event=lambda e, p: events.append((e, p)))
    task._is_cutscene = lambda _f: False
    result = task.run(max_rounds=1, timeout_sec=30)
    assert result.status == "finished" and result.rounds_completed == 1
    assert backend.keyguard.empty
    starts = [p for e, p in events if e == "altitude_start"]
    done = [p for e, p in events if e == "altitude_done"]
    assert len(starts) == 1 and len(done) == 1 and done[0]["status"] == "executed_unverified"
    assert done[0]["evidence"] in ("scene_assets_unavailable", "mode_change_requires_confirmation")


def test_auto_shiny_control_v2_sweeps_measured_directions_to_completion():
    class StubMount:
        def ensure_mode(self, mode, **_kw):
            return SimpleNamespace(ok=True, mode=mode, reason="ok", attempts=0, state=mode)
    class QuietStar:
        def scan(self, *a, **k):
            return SimpleNamespace(triggered=False, score=0.0, full_x=0.0, full_y=0.0, x=0.0, y=0.0, latency_ms=0.0, reason=None)
        def clear_alert(self): pass
        def reset(self): pass
    clock = FakeClock(); start = clock.now
    route = Route.from_dict({"id": "shv2", "name": "shv2", "region": "xysg", "type": "shiny", "loop": False, "segments": [
        {"index": 0, "mode": "walk", "action": "scan_only", "scanDirs": 4, "timeoutSec": 30,
         "waypoints": [{"x": 2000, "y": 4000}, {"x": 2200, "y": 4000}]}]})
    events = []; backend = FakeBackend()
    task = AutoShinyTask(hub=StubHub(clock), locator=FakeLocator(lambda c, ts: Fix(min(2200, 2000 + (ts - start) * 50), 4000, 0.0)),
                         backend=backend, route=route, star=QuietStar(), notify=lambda _p: None, clock=clock,
                         sleep=clock.sleep, mount_controller=StubMount(), control_v2=True,
                         on_event=lambda e, p: events.append((e, p)))
    task._is_cutscene = lambda _f: False
    state = {"h": 0.0, "seq": 0}
    def provider(frame):
        seq = int(getattr(frame, "seq", 0))
        if seq > state["seq"]:
            state["seq"] = seq; state["h"] = (state["h"] + 40.0) % 360.0
        return state["h"], True, True
    task.sweep_heading_provider = provider
    result = task.run(max_rounds=1, timeout_sec=30)
    assert result.status == "finished", result
    done = [p for e, p in events if e == "shiny_scan" and p.get("stage") == "done"]
    assert done and done[-1]["largestGap"] <= 48.0 and done[-1]["validDirections"] >= 8
    assert backend.keyguard.empty and sum(1 for o in backend.ops if o[0] == "move_rel") >= 8


def test_shiny_clear_site_4side_completes_even_without_minimap_heading():
    from engine.automation.core.navigator import Route
    from engine.automation.tasks.auto_shiny import AutoShinyTask
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub
    from engine.automation.tests.test_round2_boss_shiny import NEUTRAL, red_lock_frame

    class StubMount:
        def ensure_mode(self, mode, **_kw):
            return SimpleNamespace(ok=True, mode=mode, reason="ok", attempts=0, state=mode)

    class QuietStar:
        def scan(self, *a, **k):
            return SimpleNamespace(triggered=False, score=0.0, full_x=0.0, full_y=0.0, x=0.0, y=0.0, latency_ms=0.0, reason=None)
        def clear_alert(self): pass
        def reset(self): pass

    clock = FakeClock(); start = clock.now
    route = Route.from_dict({"id": "shv2_clear", "name": "shv2_clear", "region": "xysg", "type": "shiny", "loop": False, "segments": [
        {"index": 0, "mode": "walk", "action": "scan_and_fight", "scanDirs": 4, "timeoutSec": 30,
         "waypoints": [{"x": 2000, "y": 4000}, {"x": 2100, "y": 4000}]}]})
    events = []; backend = FakeBackend()

    class LockOnceHub(StubHub):
        def _next(self):
            # Show lock star right after first middle click for ~1.5s, then disappear (mob dead).
            mid_clicks = sum(1 for o in backend.ops if o == ("mouse", "middle", True))
            self.image = red_lock_frame() if (mid_clicks == 1 and clock.now - start < 4.5) else NEUTRAL
            return super()._next()

    task = AutoShinyTask(hub=LockOnceHub(clock, image=NEUTRAL),
                         locator=FakeLocator(lambda c, ts: Fix(min(2100, 2000 + (ts - start) * 80), 4000, 0.0)),
                         backend=backend, route=route, star=QuietStar(), notify=lambda _p: None, clock=clock,
                         sleep=clock.sleep, mount_controller=StubMount(), control_v2=True, mode="clear",
                         on_event=lambda e, p: events.append((e, p)))
    task._is_cutscene = lambda _f: False
    # Simulate minimap heading completely unavailable during combat/clear: must still finish 4 sides without failing.
    task.sweep_heading_provider = lambda _frame: (None, False, False)
    result = task.run(max_rounds=1, timeout_sec=30)
    assert result.status == "finished", result
    stages = [p.get("stage") for e, p in events if e == "shiny_scan"]
    assert "fight_start" in stages and "fight_done" in stages and "done" in stages
    assert not any(e == "segment_action_failed" for e, _p in events)


def test_shiny_pre_fight_check_stops_and_finishes_without_attacking():
    from engine.automation.core.navigator import Route
    from engine.automation.tasks.auto_shiny import AutoShinyTask
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub
    from engine.automation.tests.test_round2_boss_shiny import NEUTRAL, red_lock_frame

    class StubMount:
        def ensure_mode(self, mode, **_kw):
            return SimpleNamespace(ok=True, mode=mode, reason="ok", attempts=0, state=mode)

    holder: dict = {}

    class PreFightShinyStar:
        def scan(self, frame, ts=None, seq=None, frame_ts=None):
            task = holder.get("task")
            if task is not None and task.mode_controller.phase == "clear_pre_fight_check":
                return SimpleNamespace(triggered=True, score=0.96, full_x=480.0, full_y=240.0, x=320.0, y=160.0,
                                       latency_ms=12.0, reason="immediate")
            return SimpleNamespace(triggered=False, score=0.0, full_x=0.0, full_y=0.0, x=0.0, y=0.0,
                                   latency_ms=1.0, reason=None)
        def clear_alert(self): pass
        def reset(self): pass

    clock = FakeClock(); start = clock.now
    route = Route.from_dict({"id": "shv2_prefight", "name": "shv2_prefight", "region": "xysg", "type": "shiny", "loop": False, "segments": [
        {"index": 0, "mode": "walk", "action": "scan_and_fight", "scanDirs": 4, "timeoutSec": 30,
         "waypoints": [{"x": 2000, "y": 4000}, {"x": 2100, "y": 4000}]}]})
    events = []; backend = FakeBackend()

    class LockedHub(StubHub):
        def _next(self):
            mid_clicks = sum(1 for o in backend.ops if o == ("mouse", "middle", True))
            self.image = red_lock_frame() if mid_clicks >= 1 else NEUTRAL
            return super()._next()

    task = AutoShinyTask(hub=LockedHub(clock, image=NEUTRAL),
                         locator=FakeLocator(lambda c, ts: Fix(min(2100, 2000 + (ts - start) * 80), 4000, 0.0)),
                         backend=backend, route=route, star=PreFightShinyStar(), notify=lambda _p: None, clock=clock,
                         sleep=clock.sleep, mount_controller=StubMount(), control_v2=True, mode="clear",
                         finish_on_shiny=True, on_event=lambda e, p: events.append((e, p)))
    task._is_cutscene = lambda _f: False
    holder["task"] = task
    result = task.run(max_rounds=1, timeout_sec=30)
    assert result.status == "finished", result
    assert ("mouse", "left", True) not in backend.ops
    assert not any(e == "shiny_scan" and p.get("stage") == "fight_start" for e, p in events)
    assert any("发现闪光奇波" in str(p.get("message", "")) for _e, p in events)
    assert backend.keyguard.empty


def test_save_shiny_capture_screenshot_saves_full_frame_for_calendar(tmp_path):
    from pathlib import Path
    import numpy as np
    from PIL import Image
    from engine.automation.core.star_snapshot import save_shiny_capture_screenshot

    frame = np.full((720, 1280, 3), (40, 80, 200), dtype=np.uint8)
    meta = save_shiny_capture_screenshot(
        frame, region="xysg", route_name="蝶族清图", game_day="2026-12-21", output_dir=tmp_path
    )
    assert meta is not None
    saved = Path(meta["filePath"])
    assert saved.is_file() and saved.name.endswith("_shiny.png")
    assert meta["gameDay"] == "2026-12-21" and meta["region"] == "xysg" and meta["markerCount"] == 1
    assert "闪光实机全图" in meta["routeName"]
    with Image.open(saved) as img:
        assert img.size == (1280, 720)
        assert img.getpixel((10, 10)) == (200, 80, 40)


def test_fly_fast_clearance_backoff_and_camera_locked_strafe():
    from engine.automation.core.config_schema import default_store
    from engine.automation.core.navigator import Navigator, Pose, Route

    nav_cfg = default_store().load("navigation")
    route = Route.from_dict({
        "id": "fly_obstacle_test", "name": "fly_obstacle_test", "region": "xysg", "type": "route", "loop": False,
        "segments": [{"index": 0, "mode": "fly", "action": "move",
                      "waypoints": [{"x": 2000, "y": 4000}, {"x": 2400, "y": 4000}]}],
    })
    nav = Navigator(nav_cfg, control_v2=True)
    nav.set_route(route)
    # Staged unstick backs off before climbing, then backs off again if still blocked.
    nav.update(Pose(2000.0, 4000.0, 0.0, 0.0, 1.0), None, 0.0)
    for t, key in [(1.5, "A"), (3.1, "D")]:
        probe = nav.update(Pose(2000., 4000., 0., t, 1.), None, t)
        assert probe.extra["fly_keys"] == [key] and probe.escape is None
    first = nav.update(Pose(2000.0, 4000.0, 0.0, 4.8, 1.0), None, 4.8)
    assert first.extra["fly_action"] == "unstick_backoff"
    assert first.extra["fly_keys"] == ["S"] and first.yaw_delta == 0
    cmd_lift = nav.update(Pose(2000.0, 4000.0, 0.0, 5.5, 1.0), None, 5.5)
    assert cmd_lift.extra["fly_action"] == "unstick_climb"
    assert cmd_lift.extra["fly_keys"] == ["SPACE"]
    cmd_backoff = nav.update(Pose(2000.0, 4000.0, 0.0, 7.1, 1.0), None, 7.1)
    assert cmd_backoff.extra.get("fly_action") == "unstick_backoff"
    assert cmd_backoff.extra.get("fly_keys") == ["S"] and cmd_backoff.yaw_delta == 0

    turn = Navigator(nav_cfg, control_v2=True)
    turn.set_route(route)
    for t in (0., 1.5, 3.8, 13.):
        cmd = turn.update(Pose(2000., 4050., 90., t, 1.), None, t)
        assert "SPACE" not in cmd.extra.get("fly_keys", [])
        assert cmd.escape != "jump"

    # 2) Overshoot off-track with >70 deg angle triggers camera-locked WASD strafe (yaw=0).
    nav2 = Navigator(nav_cfg, control_v2=True)
    nav2.set_route(route)
    nav2.update(Pose(2100.0, 4000.0, 0.0, 0.0, 1.0), None, 0.0)
    cmd_strafe = nav2.update(Pose(2100.0, 4040.0, 90.0, 0.2, 1.0), None, 0.2)
    assert cmd_strafe.extra.get("fly_action") == "strafe_rejoin"
    assert cmd_strafe.yaw_delta == 0 and cmd_strafe.extra.get("fly_keys")
    for t in (.45, .7):
        diverged = nav2.update(Pose(2100., 4050., 90., t, 1.), None, t)
        assert diverged.extra["fly_action"] != "strafe_rejoin"

def test_altitude_timer_does_not_press_again_on_next_tick(monkeypatch):
    import threading
    import time
    callbacks = []
    monkeypatch.setattr(threading, "Timer", lambda delay, callback: SimpleNamespace(
        start=lambda: callbacks.append(callback), cancel=lambda: None))
    plan = from_route_dict({"id": "flight", "name": "flight", "region": "xysg",
        "segments": [{"index": 0, "mode": "fly", "action": "move",
                      "waypoints": [{"x": 2000, "y": 4000}, {"x": 2300, "y": 4000}],
                      "altitudeEvents": [{"kind": "climb", "x": 2150, "y": 4000}]}]})
    backend = FakeBackend()
    progress = RouteProgress(plan)
    flight = FlightController(plan, backend=backend, clock=time.monotonic)
    rec = flight.records[0]
    progress.pending_event = rec.base_action_ids[0]
    flight.tick(0, progress=progress)
    callbacks[0]()
    assert backend.keyguard.empty
    ops = list(backend.ops)
    flight.tick(rec.duration + .5, progress=progress)
    assert backend.ops == ops and progress.pending_event is None

def test_recovery_focus_loss_retries_same_anchor_once():
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tasks.route_safety import RouteSafetyController
    calls = []
    def teleport(pose):
        calls.append(pose)
        if len(calls) == 1:
            raise RuntimeError("focus lost")
        return True
    def noop(*args, **kwargs):
        pass
    task = SimpleNamespace(backend=SimpleNamespace(focus_lost=True, keyguard=SimpleNamespace(release_all=noop)),
        navigator=SimpleNamespace(rounds_completed=0), start_teleport_handler=teleport, locator=None,
        _emit=noop, _blackbox=noop, _release_motion=noop, _save=noop, clock=lambda: 1)
    ctx = RouteContext(teleport_to_start=True)
    safety = RouteSafetyController(task)
    safety.teleport_enter(ctx)
    task.backend.focus_lost = False
    assert safety.teleport_timeout(ctx) == "locate"
    assert ctx.teleport_ok and not ctx.retry_teleport_on_focus and len(calls) == 2

def test_follow_input_failure_does_not_loop_through_locate():
    from engine.automation.tasks.route_context import RouteContext
    events = []
    task = SimpleNamespace(_release_motion=lambda **kw: None, backend=SimpleNamespace(focus_lost=True),
        v2=SimpleNamespace(pause_altitude=lambda: None), navigator=SimpleNamespace(index=3),
        _emit=lambda ev, **kw: events.append((ev, kw)), _blackbox=lambda *args: None)
    ctx = RouteContext(error=RuntimeError("focus"))
    assert AutoRouteTask._state_follow_timeout(task, ctx) == "follow"
    assert events[-1][0] == "paused" and ctx.follow_errors == 0
    task.backend.focus_lost = False
    for _ in range(3):
        ctx.error = RuntimeError("input")
        assert AutoRouteTask._state_follow_timeout(task, ctx) == "follow"
    assert task.control_failure == "follow_exception"
    assert "RuntimeError: input" in events[-1][1]["traceback"]


def test_facility_spawns_and_actual_mufeng_landing():
    import json
    from engine.automation.core.anchor_catalog import TELEPORTS
    from engine.automation.core.teleport_v2 import TeleportController
    catalog = AnchorCatalog()
    regions = json.loads(TELEPORTS.read_text(encoding="utf-8-sig"))["regions"]
    for region, entries in regions.items():
        tf = map_transform(region)
        for i, item in enumerate(entries, 1):
            a = catalog.lookup(region, item.get("id", f"tp_{region}_{i:02d}"))
            assert math.dist(tf.world_to_canvas(*a.icon_xy), (item["x"], item["y"])) < .2
            assert math.dist(tf.world_to_canvas(*a.spawn_xy), (item["spawnX"], item["spawnY"])) < .2
    a = catalog.lookup("xysg", "tp_xysg_08")
    ctrl = TeleportController(hub=None, backend=None)
    ctrl.hud = SimpleNamespace(is_loading_or_transition=lambda frame: False)
    ctrl.locator = SimpleNamespace(expect_landing=lambda *args: None, locate=lambda frame, ts: frame)
    def replay(x, y):
        frames = iter(SimpleNamespace(seq=i, ts=float(i), image=Fix(x, y)) for i in (1, 2))
        ctrl._next_fresh = lambda deadline: next(frames, None)
        return ctrl._verify_landing(a, "xysg", 1)
    assert replay(4406, 5214).ok
    assert replay(4456, 5230).reason == "landing_too_far"


def test_moving_climb_guard_and_live_steering():
    for end, case in [(None, "lift_endpoint"), (2, "lift_endpoint"), (2, "lift_turn_or_brake"),
                      (2, "lift_no_progress"), (0, "hover")]:
        event = dict(kind="climb", x=1000, y=1000, atWaypoint=0, duration=7.27)
        if end is not None:
            event["endWaypoint"] = end
        plan = from_route_dict(dict(id="test", name="test", region="xysg", segments=[
            dict(index=0, mode="fly", action="move", waypoints=[[1000,1000],[1050,1000],[1100,1000]],
                 altitudeEvents=[event])]))
        clock, backend = FakeClock(), FakeBackend()
        flight = FlightController(plan, backend=backend, clock=clock)
        p = RouteProgress(plan)
        tf = map_transform("xysg")
        p.reset(tf.canvas_to_world(1000,1000))
        def tick(x, dt, forward=True):
            clock.advance(dt)
            p.update(tf.canvas_to_world(x,1000),clock(),requested_motion=True)
            flight.tick(clock(),progress=p,forward=forward)
        tick(1000,.1)
        assert ("down","SPACE") in backend.ops
        if case=="hover":
            tick(1000,.7,False)
            assert flight.records[0].status=="executing"
            flight.cancel()
        else:
            tick(1030,.2)
            assert tf.world_to_canvas(*p.lookahead_world(4))[0] > 1030
            if case=="lift_endpoint":
                tick(1050,.15)
                if end==2:
                    assert flight.records[0].status=="executing"
                    tick(1100,.2)
            elif case=="lift_no_progress":
                tick(1030,.6)
            else:
                tick(1035,.1,False)
            assert flight.records[0].reason==case
            assert not p.pending_event
        assert backend.keyguard.empty
