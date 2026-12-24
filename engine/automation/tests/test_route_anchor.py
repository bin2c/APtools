from types import SimpleNamespace
import json
import numpy as np
import pytest

from engine.automation.core.flight_control import FlightController
from engine.automation.core.navigator import Route
from engine.automation.core.route_anchor import EndpointProbe, load_anchor
from engine.automation.core.route_plan import from_route
from engine.automation.core.route_progress import RouteProgress
from engine.automation.tests.helpers import FakeBackend
from engine.automation.tests.test_route_v2_recorder import make_recorder
from engine.automation.tasks.auto_route import AutoRouteTask
from tools.replay_route_trace import timeline


@pytest.mark.parametrize("up", [False, True])
def test_reference_roundtrip_and_release(tmp_path, monkeypatch, clock, up):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    rng = np.random.default_rng(66)
    target = rng.integers(0, 256, (270, 480), dtype=np.uint8)
    start = np.roll(target, 25, axis=0)
    recorder = make_recorder(clock, region="xysg")
    recorder.start_segment("fly", "move")
    recorder.sample_pose(100, 100)
    recorder._observe_lift(up, not up, start)
    clock.advance(2)
    recorder.sample_pose(100, 100)
    recorder._observe_lift(False, False, target)
    recorder.sample_pose(200, 100)
    recorder.finish_segment()
    plan = from_route(Route.from_dict(recorder.build_route()))
    key = plan.events[0].end_scene
    assert load_anchor(key) is not None
    assert load_anchor("../bad") is None
    assert load_anchor("a"*64) is None
    def frame(seq, image):
        return SimpleNamespace(seq=seq, image=image)
    frozen = EndpointProbe(key)
    for seq in range(3):
        assert not frozen.check(frame(0, target), frame(seq, target), seq)
    backend = FakeBackend()
    flight = FlightController(plan, backend=backend, clock=clock)
    p = RouteProgress(plan)
    point = plan.ordered_legs[0].points_world[0]
    p.reset(point)
    def tick(dt, seq, image):
        clock.advance(dt)
        p.update(point, clock(), requested_motion=True)
        flight.tick(clock(), frame(seq, image), p, seq=seq, forward=False)
    tick(.1, 1, start)
    tick(1.4, 2, target)
    tick(.18, 2, target)
    assert flight.records[0].status == "executing"
    tick(.18, 3, target)
    assert flight.records[0].reason == "end_scene_reached"
    assert backend.keyguard.empty and not p.pending_event


def test_braking_legacy_climb_is_not_dropped(clock):
    from engine.automation.core.route_plan import from_route_dict
    plan = from_route_dict(dict(id="test", name="test", region="xysg", segments=[
        dict(index=0, mode="fly", action="move", waypoints=[[1000,1000],[1050,1000]],
             altitudeEvents=[dict(kind="climb", x=1000, y=1000, atWaypoint=0, duration=4.19)])]))
    p = RouteProgress(plan)
    point = plan.ordered_legs[0].points_world[0]
    p.reset(point)
    backend = FakeBackend()
    flight = FlightController(plan, backend=backend, clock=clock)
    p.update(point, clock(), requested_motion=True)
    flight.tick(clock(), progress=p, forward=False)
    assert p.pending_event and ("down", "SPACE") in backend.ops
    clock.advance(.51)
    flight.tick(clock(), progress=p, forward=False)
    assert not p.pending_event and backend.keyguard.empty
    assert flight.records[0].elapsed == .5


def test_trace_dump_and_replay(tmp_path):
    task = object.__new__(AutoRouteTask)
    task.task_name = "route"
    task.clock = lambda: 100
    task._last_lock_dump = 0
    task._trace = [{"ts": 99.98, "seq": 11, "state": "no_match"}]
    task.route = SimpleNamespace(id="demo")
    task.hfsm = SimpleNamespace(stack=lambda: ["lost_lock"])
    task.v2 = SimpleNamespace(transcript=lambda: [])
    dumps = []
    task.hub = SimpleNamespace(trigger_blackbox=lambda reason, extra: dumps.append(extra))
    for _ in range(2):
        task.dump_lock_loss(SimpleNamespace(lock_reason="no_match"))
    assert len(dumps) == 1
    doc = {"frames": [{"ts": 100}, {"ts": 101}], "extra": dumps[0]}
    (tmp_path/"manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    assert [r for f,r in timeline(tmp_path)] == [task._trace[0], None]



def test_recovery_timer_reset_does_not_clear_escalation():
    from engine.automation.core.config_schema import default_store
    from engine.automation.core.navigator import Navigator, Pose

    nav = Navigator(default_store().load("navigation"), control_v2=True)
    nav.set_route(Route.from_dict(dict(id="stuck", name="stuck", region="xysg", type="route", loop=False,
        segments=[dict(index=0, mode="walk", action="move", waypoints=[[2000,4000],[2400,4000]])])))
    def tick(t, x=2000):
        return nav.update(Pose(x, 4000., 0., t, 1.), None, t)
    tick(0.)
    assert tick(13.).escape == "jump"
    nav.reset_progress(None, 14.)
    tick(15.)
    assert tick(27.).escape.startswith("strafe")
    nav.reset_progress(None, 28.)
    assert tick(29., 2020).escape_level == 0



def test_live_recording_rejects_teleport_glitch_and_reports_gaps(clock):
    recorder = make_recorder(clock, region="fls")
    recorder.start_segment("fly", "move")
    def sample(x, region="fls", confidence=.7):
        clock.advance(.1)
        return recorder._live_sample(SimpleNamespace(region=region, x=x, y=100, confidence=confidence),
                                     SimpleNamespace(ts=clock(), seq=int(clock()*100)))
    assert sample(100)
    assert not sample(3000)
    assert not sample(102, region="xysg")
    assert not sample(102, confidence=.1)
    assert sample(108)
    clock.advance(1.4)
    assert sample(125)
    segment = recorder.finish_segment()
    assert all(w["x"] < 200 for w in segment["waypoints"])
    quality = recorder.segment_quality(segment["index"])
    assert (quality["accepted"], quality["rejected"], quality["lostCount"]) == (3, 3, 1)


@pytest.mark.parametrize("region", ["fls", "xysg", "xll"])
def test_relock_requires_local_pair_and_rolls_back_progress(region):
    from engine.automation.tasks.route_safety import RouteSafetyController
    route = Route.from_dict(dict(id="loop", name="loop", region=region, type="route", loop=False,
        segments=[dict(index=0, mode="walk", action="move", waypoints=[[2000,4000],[2400,4000]])]))
    p = RouteProgress(from_route(route))
    p.reset(p.canvas_to_world((2000,4000)))
    p.update(p.canvas_to_world((2040,4000)), 1.)
    before = p.s
    safety = RouteSafetyController(SimpleNamespace(control_v2=True, route=route,
        navigator=SimpleNamespace(progress=p), _emit=lambda *a, **kw: None))
    def check(x, n):
        return safety._confirm_rejoin(SimpleNamespace(x=x, y=4000, region=region, confidence=.7),
                                      SimpleNamespace(seq=n), 1+n*.1)
    assert not check(2370, 1) and not check(2370, 2)
    assert p.s == before
    assert not check(2030, 3) and not check(2030, 3)
    assert check(2030, 4)
    assert p.s < before and p.best_effective_s == pytest.approx(p.s)



def test_verified_restart_is_once_and_does_not_duplicate_nonmovement(clock):
    from engine.automation.core.config_schema import default_store
    from engine.automation.core.navigator import Navigator, Pose
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tasks.route_v2 import RouteV2Support
    route = Route.from_dict(dict(id="recovery", name="recovery", region="fls", type="route", loop=False,
        segments=[dict(index=i, mode="fly", action="move", waypoints=[[100+100*i,200],[200+100*i,200]]) for i in range(2)]))
    nav = Navigator(default_store().load("navigation"), control_v2=True)
    nav.set_route(route)
    nav.rounds_completed = 2
    nav.index = 3
    nav.progress.set_global_edge(2)
    support = RouteV2Support(SimpleNamespace(route=route, navigator=nav, clock=clock, _emit=lambda *a, **kw:None))
    ctx = RouteContext(restart_after_landing=True, pose=Pose(100,200,0,clock(),1))
    assert not support.restart_verified(ctx)
    ctx.start_aligned = True
    route.segments[0].action = "scan_only"
    assert not support.restart_verified(ctx)
    route.segments[0].action = "move"
    assert support.restart_verified(ctx)
    assert nav.index == nav.progress.leg_pos == 0 and nav.rounds_completed == 2
    ctx.restart_after_landing = True
    assert not support.restart_verified(ctx)


def test_rejoin_cannot_skip_action_or_choose_crossing_branch():
    from engine.automation.core.route_plan import from_route_dict
    def plan(points, events):
        return from_route_dict(dict(id="path", name="path", region="fls", segments=[
            dict(index=0, mode="fly", action="move", waypoints=points, altitudeEvents=events)]))
    p = RouteProgress(plan([[100,100],[120,100],[140,100]], [dict(kind="climb", x=120,y=100,atWaypoint=1)]))
    assert p.rejoin(p.canvas_to_world((140,100)),max_cross=2,window_after=20) is None
    assert p.s == 0 and not p.resolved
    p = RouteProgress(plan([[100,100],[120,120],[100,120],[120,100]], []))
    assert p.rejoin(p.canvas_to_world((110,110)),window_after=30) is None

