"""ROUND-002 offline tests: segmented route execution, collect, lost-lock 3 s protection and cutscene wait."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from engine.automation.core.map_teleport import TeleportOutcome
from engine.automation.core.navigator import Route
from engine.automation.core.route_recorder import RouteRecorder
from engine.automation.tasks.auto_route import AutoRouteTask
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub

NEUTRAL = np.full((360, 640, 3), (78, 96, 80), dtype=np.uint8)
BLACK = np.zeros((360, 640, 3), dtype=np.uint8)


def prompt_frame() -> np.ndarray:
    frame = NEUTRAL.copy()
    h, w = frame.shape[:2]
    prompt_roi, key_roi = (0.588, 0.495, 0.752, 0.552), (0.558, 0.498, 0.588, 0.543)
    frame[int(prompt_roi[1] * h):int(prompt_roi[3] * h), int(prompt_roi[0] * w):int(prompt_roi[2] * w)] = (250, 250, 250)
    kx1, ky1, kx2, ky2 = (int(key_roi[0] * w), int(key_roi[1] * h),
                         int(key_roi[2] * w), int(key_roi[3] * h))
    frame[ky1:ky2, kx1:kx1 + max(1, int((kx2 - kx1) * 0.05))] = (250, 250, 250)
    return frame


class ImageHub(StubHub):
    """Frame hub whose image is chosen from the simulated clock (synthetic frame playback)."""

    def __init__(self, clock, provider):
        self.provider = provider
        super().__init__(clock, image=provider())
        self._next()

    def _next(self):
        self.image = self.provider()
        return super()._next()


class StubMount:
    def __init__(self):
        self.modes: list[str] = []
        self.frame_hook = None

    def ensure_mode(self, mode, **_kwargs):
        self.modes.append(mode)
        return SimpleNamespace(ok=True, mode=mode, reason="ok", attempts=0, state=mode)


def test_auto_route_v2_start_beacon_altitude_and_collect_prompt(clock):
    start = clock.now
    route = Route.from_dict({
        "id": "r2_v2_collect", "name": "分段采集测试", "region": "xysg", "type": "route", "loop": False,
        "startTeleportId": "tp_xysg_06",
        "segments": [
            {"index": 0, "mode": "fly", "action": "move", "waypoints": [{"x": 0, "y": 0}, {"x": 100, "y": 0}],
             "altitudeEvents": [{"kind": "takeoff", "x": 40, "y": 0}], "scanDirs": 4, "timeoutSec": 10},
            {"index": 1, "mode": "walk", "action": "collect", "waypoints": [{"x": 150, "y": 0}, {"x": 300, "y": 0}],
             "scanDirs": 4, "timeoutSec": 6},
        ],
    })
    beacon_calls: list = []
    hub = ImageHub(clock, lambda: prompt_frame() if 1.3 <= clock.now - start < 2.2 else NEUTRAL)
    locator = FakeLocator(
        lambda calls, ts: Fix(2000.0, 2000.0, 0.0)
        if not beacon_calls
        else Fix(min(300.0, max(0.0, (clock.now - start) * 200.0)), 0.0, 0.0)
    )
    backend = FakeBackend()
    mount = StubMount()
    events: list[tuple[str, dict]] = []

    def start_handler(pose):
        beacon_calls.append(pose)
        return TeleportOutcome(True, "ok", "beacon_transport")

    task = AutoRouteTask(hub=hub, locator=locator, backend=backend, route=route, clock=clock, sleep=clock.sleep,
                         start_teleport_handler=start_handler, mount_controller=mount,
                         on_event=lambda event, payload: events.append((event, payload)))
    result = task.run(max_rounds=1, timeout_sec=30.0)
    assert result.status == "finished", result
    assert result.rounds_completed == 1
    assert len(beacon_calls) == 1
    assert mount.modes[0] == "fly" and "walk" in mount.modes
    assert ("down", "SPACE") in backend.ops and sum(1 for op in backend.ops if op == ("down", "F")) >= 2
    assert backend.keyguard.empty
    assert any(event == "segment_ready" and payload.get("mode") == "fly" for event, payload in events)
    assert any(event == "altitude_event" and payload.get("kind") == "takeoff" for event, payload in events)
    collect_finish = [payload for event, payload in events if event == "segment_action" and payload.get("stage") == "finish"]
    assert collect_finish and collect_finish[-1]["result"] == "done"


def test_auto_route_lost_lock_waits_during_cutscene_without_teleport(clock):
    start = clock.now
    route = Route.from_dict({"id": "r2_cutscene", "name": "过场等待测试", "region": "xysg", "loop": False,
                             "waypoints": [{"x": 0, "y": 0}, {"x": 600, "y": 0}]})
    elapsed = lambda: clock.now - start

    def frames():
        return BLACK if 0.4 <= elapsed() < 4.5 else NEUTRAL

    def locate(_calls, _ts):
        if 0.4 <= elapsed() < 4.5:
            return None
        return Fix(min(600.0, elapsed() * (200.0 if elapsed() < 1.0 else 300.0)), 0.0, 0.0)

    backend = FakeBackend()
    events: list[tuple[str, dict]] = []
    task = AutoRouteTask(hub=ImageHub(clock, frames), locator=FakeLocator(locate), backend=backend, route=route,
                         clock=clock, sleep=clock.sleep,
                         teleport_handler=lambda pose: TeleportOutcome(False, "unused"),
                         on_event=lambda event, payload: events.append((event, payload)))
    result = task.run(max_rounds=1, timeout_sec=60.0)
    assert result.status == "finished", result
    lost_stages = [payload.get("stage") for event, payload in events if event == "lost_lock"]
    assert "waiting_cutscene" in lost_stages
    assert any(event == "relocked" for event, payload in events)
    assert not any(event == "escape" and payload.get("action", "").startswith("teleport") for event, payload in events)
    assert any(entry.state == "lost_lock" for entry in task.hfsm.log)
    assert backend.keyguard.empty


def test_auto_route_lost_lock_non_cutscene_relock_failure_teleports_to_start(clock):
    start = clock.now
    route = Route.from_dict({"id": "r2_relock", "name": "丢锁重传测试", "region": "xysg", "loop": False,
                             "waypoints": [{"x": 0, "y": 0}, {"x": 600, "y": 0}]})
    state = {"teleported": False, "start_calls": 0}
    elapsed = lambda: clock.now - start

    def locate(_calls, _ts):
        if state["teleported"]:
            return Fix(585.0, 0.0, 0.0)
        return Fix(min(600.0, elapsed() * 200.0), 0.0, 0.0) if elapsed() < 0.3 else None

    def start_handler(_pose):
        state["teleported"] = True
        state["start_calls"] += 1
        return TeleportOutcome(True, "ok", "beacon_transport")

    backend = FakeBackend()
    events: list[tuple[str, dict]] = []
    task = AutoRouteTask(hub=StubHub(clock), locator=FakeLocator(locate), backend=backend, route=route,
                         clock=clock, sleep=clock.sleep, start_teleport_handler=start_handler,
                         on_event=lambda event, payload: events.append((event, payload)))
    result = task.run(max_rounds=1, timeout_sec=60.0)
    assert result.status == "finished", result
    assert state == {"teleported": True, "start_calls": 1}
    stages = [payload.get("stage") for event, payload in events if event == "lost_lock"]
    assert "enter" in stages and "relock_failed" in stages
    assert any(event == "escape" and payload.get("action") == "teleport_start" for event, payload in events)
    assert backend.keyguard.empty


def test_route_recorder_emits_throttled_live_trail_for_preview_map(clock):
    events: list[tuple[str, dict]] = []
    recorder = RouteRecorder(StubHub(clock), FakeLocator(lambda c, ts: None), clock=clock, sleep=clock.sleep,
                             use_thread=False, config={"live_emit_interval_sec": 0.1},
                             on_event=lambda event, fields: events.append((event, fields)))
    recorder.start_segment("walk", "move")
    for index in range(6):
        recorder.sample_pose(100.0 + index * 10.0, 0.0, region="xysg")
        clock.advance(0.06)
    recorder.finish_segment()
    samples = [fields for event, fields in events if event == "sample"]
    assert len(samples) == 3
    assert [item["x"] for item in samples] == [100.0, 120.0, 140.0]
    assert all(item["y"] == 0.0 for item in samples)


def test_start_always_teleports_even_at_anchor_and_with_checkpoint(clock):
    route = Route.from_dict({"id":"always","name":"anchor","region":"xysg","startTeleportId":"tp_xysg_06",
                             "waypoints":[[2698,5264],[3000,5264]]})
    calls = []
    backend = FakeBackend()
    def start(pose):
        calls.append(pose)
        return TeleportOutcome(False, "beacon_not_found")
    task = AutoRouteTask(hub=StubHub(clock), locator=FakeLocator(lambda *_:Fix(2698,5264)),
        backend=backend, route=route, clock=clock, sleep=clock.sleep, start_teleport_handler=start)
    task._restore_checkpoint = lambda ctx: setattr(ctx,"start_aligned",True)
    result = task.run(max_rounds=1, timeout_sec=30)
    assert result.status == "teleport_failed" and calls == [None]
    assert ("down","W") not in backend.ops and backend.keyguard.empty


def test_no_movement_after_distant_landing(clock):
    route = Route.from_dict({"id":"far","name":"far","region":"xysg","startTeleportId":"tp_xysg_06",
                             "waypoints":[[2698,5264],[3000,5264]]})
    backend = FakeBackend()
    task = AutoRouteTask(hub=StubHub(clock), locator=FakeLocator(lambda *_:Fix(2554,4160)),
        backend=backend, route=route, clock=clock, sleep=clock.sleep,
        start_teleport_handler=lambda _:TeleportOutcome(True,beacon={"x":2664.5,"y":5254}))
    result = task.run(max_rounds=1, timeout_sec=50)
    assert result.status == "teleport_failed"
    assert ("down","W") not in backend.ops and backend.keyguard.empty


def test_route_flying_hud_skip_pixels_do_not_block_relock(clock):
    image = NEUTRAL.copy()
    image[292:317, 510:590] = 250
    route = Route.from_dict({"id": "flyhud", "name": "flyhud", "region": "xysg", "loop": False,
        "waypoints": [{"x": 0, "y": 0}, {"x": 600, "y": 0}]})
    start = clock.now
    events = []
    def locate(_calls, _ts):
        elapsed = clock.now - start
        if .5 < elapsed < 5:
            return None
        return Fix(min(600, elapsed * 100), 0, 0)
    backend = FakeBackend()
    task = AutoRouteTask(hub=ImageHub(clock, lambda: image), locator=FakeLocator(locate),
        backend=backend, route=route, clock=clock, sleep=clock.sleep,
        on_event=lambda event, payload: events.append((event, payload)))
    assert task.encounter.detect_skip_button(image)[0]
    result = task.run(max_rounds=1, timeout_sec=20)
    assert result.status == "finished"
    assert any(ev == "relocked" for ev, _ in events)
    assert any(ev == "minimap_confirmed" for ev, _ in events)
    assert not any(ev == "escape" for ev, _ in events)
    assert backend.keyguard.empty


def test_black_loading_never_uses_stale_fix(clock):
    route = Route.from_dict({"id": "black", "name": "black", "region": "xysg",
        "waypoints": [{"x": 0, "y": 0}, {"x": 600, "y": 0}]})
    locator = FakeLocator(lambda *_: Fix(100, 0))
    task = AutoRouteTask(hub=ImageHub(clock, lambda: BLACK), locator=locator,
        backend=FakeBackend(), route=route, clock=clock, sleep=clock.sleep)
    assert task._route_observation(SimpleNamespace(image=BLACK, ts=clock())) == (True, None)
    assert locator.calls == 0


def test_skip_hint_requires_current_in_region_fix(clock):
    from engine.automation.perception.locator_service import LocatorService
    route = Route.from_dict({"id": "hint", "name": "hint", "region": "xysg",
        "waypoints": [{"x": 0, "y": 0}, {"x": 600, "y": 0}]})
    image = NEUTRAL.copy()
    image[292:317, 510:590] = 250
    frame = SimpleNamespace(image=image, ts=clock())
    fix = SimpleNamespace(x=100, y=100, confidence=LocatorService.tracking_min_score, region="xysg", ts=frame.ts)
    locator = FakeLocator(lambda *_: fix)
    locator.tracking_min_score = LocatorService.tracking_min_score
    task = AutoRouteTask(hub=ImageHub(clock, lambda: image), locator=locator,
        backend=FakeBackend(), route=route, clock=clock, sleep=clock.sleep)
    assert task._route_observation(frame) == (False, fix)
    fix.region = "fls"
    assert task._route_observation(frame) == (True, None)
    fix.region = "xysg"
    fix.ts -= 1
    assert task._route_observation(frame) == (True, None)
    fix.ts = frame.ts
    fix.confidence = .1
    assert task._route_observation(frame) == (True, None)
