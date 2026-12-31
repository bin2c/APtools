from __future__ import annotations

from dataclasses import dataclass
import threading
import time

import numpy as np
import pytest

from engine.automation.backends.session_bridge import MemoryTransport, SessionBridge
from engine.automation.core.checkpoint import CheckpointStore
from engine.automation.core.config_schema import default_store
from engine.automation.core.interrupts import InterruptManager, InterruptPriority
from engine.automation.core.map_teleport import TeleportOutcome
from engine.automation.core.navigator import Pose, Route, Waypoint
from engine.automation.perception.star_service import StarService
from engine.automation.tasks.auto_route import AutoRouteTask
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub


def make_route(loop=False, points=((0, 0), (300, 0), (600, 0)), region="xysg"):
    return Route("test_route", "测试路线", region, [Waypoint(float(x), float(y)) for x, y in points], loop=loop)


@pytest.fixture
def store(tmp_path):
    cp = CheckpointStore(tmp_path / "aptools.db")
    yield cp
    cp.close()


def test_checkpoint_store_roundtrip_and_list(tmp_path):
    cp = CheckpointStore(tmp_path / "test.db")
    cp.save("automation:route:r1", "自动跑图", 3, 10, "RUNNING", {"a": 1, "中文": "是"})
    cp.save("automation:boss", "自动刷Boss", 1, 4, "DONE", {"victories": 2})
    record = cp.load("automation:route:r1")
    assert record["step_index"] == 3 and record["total_steps"] == 10
    assert record["detailParsed"] == {"a": 1, "中文": "是"}
    assert record["updated_at"]
    assert len(cp.list()) == 2 and len(cp.list("automation:route")) == 1
    cp.save("automation:route:r1", "自动跑图", 4, 10, "DONE", None)
    assert cp.load("automation:route:r1")["step_index"] == 4
    cp.clear("automation:route:r1")
    assert cp.load("automation:route:r1") is None
    cp.close()


def test_auto_route_follows_route_to_finish_and_releases_keys(clock, store):
    hub = StubHub(clock)
    start = clock()
    locator = FakeLocator(lambda calls, ts: Fix(min(600.0, (ts - start) * 320.0), 0.0, 0.0))
    backend = FakeBackend()
    events = []
    task = AutoRouteTask(hub=hub, locator=locator, backend=backend, route=make_route(), checkpoints=store,
                         clock=clock, sleep=clock.sleep, on_event=lambda e, p: events.append((e, p)))
    result = task.run(max_rounds=1, timeout_sec=30.0)
    assert result.status == "finished", result
    assert result.rounds_completed == 1
    assert backend.keyguard.empty
    assert ("down", "W") in backend.ops and ("up", "W") in backend.ops
    record = store.load(task.task_id)
    assert record["state"] == "DONE" and record["detailParsed"]["roundsCompleted"] == 1
    assert any(e == "round_complete" for e, _ in events)
    assert any(e == "finished" for e, _ in events)


def test_auto_route_loop_multiple_rounds(clock, store):
    hub = StubHub(clock)
    start = clock()
    # Oscillate between both ends of a short loop so each lap is completed.
    def pose_for(_calls, ts):
        phase = ((ts - start) * 0.8) % 2.0
        x = phase * 500.0 if phase <= 1.0 else (2.0 - phase) * 500.0
        return Fix(x, 0.0, 0.0 if phase <= 1.0 else 180.0)
    locator = FakeLocator(pose_for)
    task = AutoRouteTask(hub=hub, locator=locator, backend=FakeBackend(), route=make_route(loop=True, points=((0, 0), (250, 0), (500, 0))),
                         checkpoints=store, clock=clock, sleep=clock.sleep)
    result = task.run(max_rounds=2, timeout_sec=40.0)
    assert result.status == "finished", result
    assert result.rounds_completed == 2


def test_auto_route_three_level_escape_and_teleport_recovery(clock, store):
    hub = StubHub(clock)
    state = {"teleported": False, "teleports": 0}

    def teleport(_pose):
        state["teleported"] = True
        state["teleports"] += 1
        return True, Pose(585.0, 0.0, 0.0, clock())

    def pose_for(_calls, ts):
        return Fix(585.0 if state["teleported"] else 5.0, 0.0, 0.0)

    events = []
    backend = FakeBackend()
    task = AutoRouteTask(hub=hub, locator=FakeLocator(pose_for), backend=backend, route=make_route(),
                         checkpoints=store, clock=clock, sleep=clock.sleep, teleport_handler=teleport,
                         on_event=lambda e, p: events.append((e, p)))
    result = task.run(max_rounds=1, timeout_sec=60.0)
    assert result.status == "finished", result
    assert state["teleports"] == 1
    escape_actions = [p.get("action") for e, p in events if e == "escape"]
    assert escape_actions[:3] == ["jump", "strafe", "teleport"]
    assert ("down", "SPACE") in backend.ops or ("down", "A") in backend.ops or ("down", "D") in backend.ops
    assert backend.keyguard.empty


def test_auto_route_teleport_outcome_without_pose_relocates_before_rejoin(clock, store):
    hub = StubHub(clock)
    state = {"teleported": False, "teleports": 0}

    def teleport(_pose):
        state["teleported"] = True
        state["teleports"] += 1
        return TeleportOutcome(True, "ok", "beacon_transport")

    def pose_for(_calls, ts):
        return Fix(585.0 if state["teleported"] else 5.0, 0.0, 0.0)

    task = AutoRouteTask(hub=hub, locator=FakeLocator(pose_for), backend=FakeBackend(), route=make_route(),
                         checkpoints=store, clock=clock, sleep=clock.sleep, teleport_handler=teleport)
    result = task.run(max_rounds=1, timeout_sec=60.0)
    assert result.status == "finished", result
    assert state["teleports"] == 1
    assert task.navigator.rounds_completed == 1


def test_auto_route_high_interrupt_pauses_then_resumes_and_saves_checkpoint(clock, store):
    hub = StubHub(clock)
    start = clock()
    locator = FakeLocator(lambda calls, ts: Fix(min(600.0, (ts - start) * 200.0), 0.0, 0.0))
    interrupts = InterruptManager(clock=clock)
    backend = FakeBackend()
    task = AutoRouteTask(hub=hub, locator=locator, backend=backend, route=make_route(), checkpoints=store,
                         interrupts=interrupts, clock=clock, sleep=clock.sleep)
    # Fire a shiny interrupt from a small wall-clock timer during the run; stop shortly after resuming.
    result_holder = {}

    def run():
        result_holder["result"] = task.run(max_rounds=1, timeout_sec=30.0, stop_event=stop_event)

    stop_event = threading.Event()
    # Deterministic alternative: drive the HFSM directly with a pre-arranged interrupt.
    hfsm = task.hfsm
    task._set_max_rounds(1)
    ctx = __import__("engine.automation.tasks.auto_route", fromlist=["RouteContext"]).RouteContext()
    task.hfsm.reset()
    task._pre_tick(ctx)
    hfsm.tick(ctx)  # enter locate
    clock.advance(0.05)
    hfsm.tick(ctx)  # locate -> follow
    assert hfsm.current == "follow"
    clock.advance(0.05)
    hfsm.tick(ctx)
    backend.key_down("W")
    task._held_forward = True
    interrupts.request(InterruptPriority.SHINY_FOUND, "星彩出现", {"score": 0.95})
    # Simulate the outer loop's preemption handling.
    request = interrupts.triggering_now()
    assert task._handle_high_interrupt(request, ctx) == "break"
    task.hfsm.transition("paused", ctx)
    assert backend.keyguard.empty
    assert store.load(task.task_id)["state"] == "SUSPENDED_CHECKPOINT"
    assert task.hfsm.current == "paused"
    interrupts.clear(InterruptPriority.SHINY_FOUND)
    clock.advance(0.05)
    task.hfsm.tick(ctx)
    assert task.hfsm.current in ("follow", "locate")


def test_auto_shiny_detects_releases_alerts_and_waits_for_takeover(store):
    real_clock = time.monotonic
    hub = StubHub(real_clock)

    class FakeMarker:
        def __init__(self):
            self.calls = 0

        def best(self, frame):
            self.calls += 1
            if self.calls >= 4:
                return (0.95, 100.0, 50.0)
            return None

    cfg = default_store().load("star")
    star = StarService(cfg, marker=FakeMarker(), clock=real_clock)
    backend = FakeBackend()
    alert_event = threading.Event()
    notifications = []
    alert_checkpoint = {}

    def notify(payload):
        notifications.append(payload)
        alert_checkpoint.update(store.load(task.task_id) or {})
        alert_event.set()

    task = AutoShinyTask(hub=hub, locator=FakeLocator(lambda c, ts: Fix(10.0, 0.0, 0.0)), backend=backend,
                         route=make_route(loop=True, points=((0, 0), (100, 0), (200, 0))), star=star,
                         notify=notify, checkpoints=store, clock=real_clock, sleep=lambda s: time.sleep(min(s, 0.005)))
    stop_event = threading.Event()
    holder = {}
    thread = threading.Thread(target=lambda: holder.setdefault("result", task.run(max_rounds=5, timeout_sec=5.0, stop_event=stop_event)), daemon=True)
    thread.start()
    try:
        assert alert_event.wait(3.0), "shiny alert was not raised"
        thread.join(1.0)  # still waiting for takeover, not finished
        assert thread.is_alive()
        assert task.alert_count == 1 and len(notifications) == 1
        assert alerts_payload_ok(notifications[0])
        assert backend.keyguard.empty and not backend.down_now
        assert alert_checkpoint["state"] == "AWAITING_TAKEOVER"
        assert task.hfsm.current == "paused"
        assert notifications[0]["detectionLatencyMs"] < 300.0
        task.takeover()
        assert task.manual_takeover and backend.keyguard.empty
        task.resume()
        time.sleep(0.15)
        stop_event.set()
        thread.join(2.0)
        assert not thread.is_alive()
        assert holder["result"].status == "stopped"
        assert task.alert_count == 1
    finally:
        stop_event.set()


def alerts_payload_ok(payload):
    return ("score" in payload and payload["score"] >= 0.92 and payload["x"] is not None
            and payload["y"] is not None and "message" in payload)


def test_auto_shiny_interrupt_priority_outranks_route_and_boss(clock):
    from engine.automation.core.interrupts import PRIORITY_ORDER
    assert PRIORITY_ORDER == (InterruptPriority.EMERGENCY_STOP, InterruptPriority.SHINY_FOUND, InterruptPriority.DEATH_OR_DISCONNECT, InterruptPriority.MAIN_TASK)
    manager = InterruptManager(clock=clock)
    calls = []
    manager.add_listener(InterruptPriority.SHINY_FOUND, lambda req: calls.append(req.payload["detectionLatencyMs"]))
    manager.request(InterruptPriority.SHINY_FOUND, "星彩出现", {"detectionLatencyMs": 123.0})
    assert calls == [123.0]
    bridge = SessionBridge(transport=MemoryTransport(), clock=clock)
    bridge.connect()
    bridge.on("emergency_stop", lambda msg: calls.append("estop"))
    bridge.transport.inbound.put(b'{"cmd":"emergency_stop"}\n')
    assert bridge.wait_emergency(1.0)
    assert "estop" in calls


def test_fly_start_turn_probes_then_moves(clock, store):
    route = make_route(points=((2698,5264),(2696,5250),(2690,5238),(2682,5228),(2672,5214)))
    route.is_v2 = True
    route.segments[0].mode = "fly"
    backend = FakeBackend()
    taps = []
    backend.tap_key = lambda name, hold: taps.append((name, hold))
    task = AutoRouteTask(hub=StubHub(clock), locator=FakeLocator(lambda *args: None),
                         backend=backend, route=route, checkpoints=store, clock=clock, sleep=clock.sleep)
    for t in (0, .1, .6):
        cmd = task.navigator.update(Pose(2698,5264,26.6,t), now=t)
        task._apply_motion(cmd)
        clock.advance(.5)
    assert taps == [("W", .14)]
    aligned = task.navigator.update(Pose(2696,5260,243,1.5), now=1.5)
    task._apply_motion(aligned)
    assert task._held_forward
    task._release_motion()


def test_v2_resume_mid_segment_and_segment_teleport_prepare(clock, store):
    from engine.automation.tasks.route_context import RouteContext
    route = make_route(points=((0, 0), (50, 0), (100, 0), (150, 0)))
    route.is_v2 = True
    route.segments[0].mode = "fly"
    route.segments[0].teleport_id = "tp_fls_04"
    tp_calls = []

    def fake_tp(beacon_id, pose):
        tp_calls.append(beacon_id)
        return type("Out", (), {"ok": True, "reason": "ok", "beacon": {"actualX": 0.0, "actualY": 0.0}})()

    task = AutoRouteTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda *args: None),
        backend=FakeBackend(),
        route=route,
        checkpoints=store,
        clock=clock,
        sleep=clock.sleep,
        beacon_teleport_handler=fake_tp,
    )
    # 1. Resuming mid-segment (step_index=2) must NOT re-teleport back to segment 0 start.
    store.save(task.task_id, "auto_route", 2, 4, "SUSPENDED_CHECKPOINT",
               detail={"roundsCompleted": 0, "startAligned": True})
    ctx = RouteContext(pose=Pose(100.0, 0.0, 0.0, 0.0))
    task.navigator.set_route(route)
    task._restore_checkpoint(ctx)
    assert task.navigator.index == 2
    assert task.v2.prepare(ctx) is True
    assert tp_calls == [], "mid-segment resume must skip segment_teleport"
    assert task.navigator.index == 2

    # 2. On next round (round 1), segment_teleport runs cleanly without NameError and resets index to seg_start.
    task.navigator.rounds_completed = 1
    task.navigator.index = 2
    ctx.prepared_segment_key = None
    assert task.v2.prepare(ctx) is True
    assert tp_calls == ["tp_fls_04"]
    assert task.navigator.index == 0


def test_cross_region_locate_switches_to_start_align_without_error(clock, store):
    from engine.automation.tasks.route_context import RouteContext
    route = make_route(points=((100, 100), (150, 100), (200, 100)))
    route.region = "fls"
    route.is_v2 = True
    route.start_teleport_id = "tp_fls_04"
    tp_calls = []

    def start_tp(pose):
        tp_calls.append("called")
        return type("Out", (), {"ok": True, "reason": "ok", "beacon": {"actualX": 100.0, "actualY": 100.0}})()

    locator = FakeLocator(lambda *_args: type("Fix", (), {
        "region": "xysg", "x": 2900.0, "y": 3580.0, "heading": 0.0, "confidence": 0.95, "inliers": 30,
    })())
    task = AutoRouteTask(
        hub=StubHub(clock),
        locator=locator,
        backend=FakeBackend(),
        route=route,
        checkpoints=store,
        clock=clock,
        sleep=clock.sleep,
        start_teleport_handler=start_tp,
    )
    task.navigator.set_route(route)
    task.navigator.index = 2
    task.v2._teleported_segments.add((0, 0))
    ctx = RouteContext(start_aligned=True)
    nxt = task._state_locate_tick(ctx)
    assert nxt == "start_align"
    assert task.navigator.index == 0
    assert ctx.start_aligned is False
    assert task.v2._teleported_segments == set()


def test_multi_segment_escape_teleport_preserves_progress_and_skips_repeat_stall(clock):
    from engine.automation.core.navigator import Route
    from engine.automation.tasks.route_context import RouteContext

    route = Route.from_dict({
        "id": "hzr_fls_full3",
        "name": "弗利斯测试",
        "region": "fls",
        "type": "route",
        "loop": False,
        "startTeleportId": "tp_fls_04",
        "segments": [
            {"index": 0, "mode": "fly", "action": "move", "teleportId": "tp_fls_04",
             "waypoints": [{"x": 100, "y": 100}, {"x": 200, "y": 100}, {"x": 300, "y": 100}]},
            {"index": 1, "mode": "fly", "action": "move", "teleportId": "tp_fls_12",
             "waypoints": [{"x": 400, "y": 400}, {"x": 500, "y": 400}, {"x": 600, "y": 400}]},
            {"index": 2, "mode": "fly", "action": "move", "teleportId": "tp_fls_05",
             "waypoints": [{"x": 700, "y": 700}, {"x": 800, "y": 700}, {"x": 900, "y": 700}]},
        ],
    })
    beacon_calls = []
    start_calls = []

    def fake_beacon(beacon_id, pose):
        beacon_calls.append(beacon_id)
        return type("Out", (), {"ok": True, "reason": "ok", "beacon": {"actualX": 400.0, "actualY": 400.0}})()

    task = AutoRouteTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda *_a: None),
        backend=FakeBackend(),
        route=route,
        checkpoints=None,
        clock=clock,
        sleep=clock.sleep,
        control_v2=True,
        start_teleport_handler=lambda pose: (start_calls.append("start"), True)[1],
        beacon_teleport_handler=fake_beacon,
    )
    task.navigator.set_route(route)
    offsets = route.segment_offsets()
    seg1_start, seg2_start = offsets[1][0], offsets[2][0]

    # Stuck mid-way through Segment 1 (wp 4): 1st escape teleports to Segment 1's own beacon (NOT Segment 0!).
    task.navigator.index = seg1_start + 1
    ctx = RouteContext(pose=Pose(500.0, 400.0, 0.0, 1.0, 1.0), start_aligned=True)
    task.safety.teleport_enter(ctx)
    assert beacon_calls == ["tp_fls_12"]
    assert start_calls == [], "must NOT discard Segment 0 and jump back to route start"
    assert task.navigator.index == seg1_start
    assert ctx.restart_after_landing is False

    # Stuck a 2nd time on Segment 1 -> skips obstacle and advances directly to Segment 2's beacon!
    task.navigator.index = seg1_start + 1
    task.safety.teleport_enter(ctx)
    assert beacon_calls == ["tp_fls_12", "tp_fls_05"]
    assert task.navigator.index == seg2_start
    assert ctx.active_segment_pos == 2


def test_route_start_opens_map_directly_without_pre_teleport_locate(clock, store):
    """Starting a route (even with a saved checkpoint) must teleport directly instead of looping locate first."""
    from engine.automation.core.navigator import Route

    route = Route.from_dict({
        "id": "hzr_fls_direct",
        "name": "弗利斯直传测试",
        "region": "fls",
        "type": "route",
        "loop": False,
        "startTeleportId": "tp_fls_04",
        "segments": [
            {"index": 0, "mode": "fly", "action": "move", "teleportId": "tp_fls_04",
             "waypoints": [{"x": 100, "y": 100}, {"x": 200, "y": 100}, {"x": 300, "y": 100}]},
            {"index": 1, "mode": "fly", "action": "move", "teleportId": "tp_fls_12",
             "waypoints": [{"x": 400, "y": 400}, {"x": 500, "y": 400}, {"x": 600, "y": 400}]},
        ],
    })

    # 1) Saved checkpoint inside Segment 0 (wp 1): must call start_teleport_handler FIRST with 0 prior locate calls!
    order_log: list[str] = []

    def locate_fn(_calls, _ts):
        order_log.append("locate")
        return None  # Unlocatable initial screen (e.g. different region or indoor)

    def start_tp(_pose):
        order_log.append("start_teleport")
        return type("Out", (), {"ok": False, "reason": "stop_after_verify"})()

    task = AutoRouteTask(
        hub=StubHub(clock),
        locator=FakeLocator(locate_fn),
        backend=FakeBackend(),
        route=route,
        checkpoints=store,
        clock=clock,
        sleep=clock.sleep,
        control_v2=True,
        start_teleport_handler=start_tp,
    )
    store.save(task.task_id, "自动跑图", 1, 6, "SUSPENDED_CHECKPOINT",
               {"routeId": "hzr_fls_direct", "roundsCompleted": 0, "waypointIndex": 1, "startAligned": True})
    res = task.run(max_rounds=1, timeout_sec=10.0, resume=True)
    assert res.status == "teleport_failed"
    assert order_log == ["start_teleport"], f"Expected immediate start_teleport with 0 locate calls, got {order_log}"

    # 2) Saved checkpoint inside Segment 1 (wp 4): must call beacon_teleport_handler("tp_fls_12") FIRST with 0 locate calls!
    order_log.clear()

    def seg_tp(bid, _pose):
        order_log.append(f"seg_teleport:{bid}")
        return type("Out", (), {"ok": False, "reason": "stop_after_verify"})()

    task2 = AutoRouteTask(
        hub=StubHub(clock),
        locator=FakeLocator(locate_fn),
        backend=FakeBackend(),
        route=route,
        checkpoints=store,
        clock=clock,
        sleep=clock.sleep,
        control_v2=True,
        start_teleport_handler=start_tp,
        beacon_teleport_handler=seg_tp,
    )
    store.save(task2.task_id, "自动跑图", 4, 6, "SUSPENDED_CHECKPOINT",
               {"routeId": "hzr_fls_direct", "roundsCompleted": 0, "waypointIndex": 4, "startAligned": True})
    res2 = task2.run(max_rounds=1, timeout_sec=10.0, resume=True)
    assert res2.status == "teleport_failed"
    assert order_log == ["seg_teleport:tp_fls_12"], f"Expected direct segment beacon teleport, got {order_log}"






@pytest.mark.parametrize("route_id", ["xysg_butterfly_shiny", "xysg_bat_112_shiny"])
def test_shiny_start_keeps_unfinished_point_without_segment_beacon(clock, store, route_id):
    route = make_route(loop=True)
    route.id, route.type, route.start_teleport_id = route_id, "shiny", "tp"
    calls = []
    task = AutoShinyTask(hub=StubHub(clock), backend=FakeBackend(), route=route,
                         locator=FakeLocator(lambda *_: Fix(300, 0, 0)), checkpoints=store,
                         clock=clock, sleep=clock.sleep, mode="fast",
                         start_teleport_handler=lambda pose: calls.append(pose))
    store.save(task.task_id, task.task_name, 1, 3, "SUSPENDED_CHECKPOINT",
               {"roundsCompleted": 2, "shinyMode": "fast"})
    task.run(max_rounds=4, max_ticks=1)
    saved = store.load(task.task_id)
    assert not calls
    assert saved["step_index"] == 1
    assert saved["detailParsed"]["roundsCompleted"] == 2
    assert task.hfsm.current == "follow"
