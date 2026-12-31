"""Offline replay with real HUD, terrain, camera, mount and task code. No OS input."""
from pathlib import Path
import cv2
import pytest

from engine.automation.core.mount_controller import MountController
from engine.automation.core.navigator import Route
from engine.automation.core.steering import SteeringController
from engine.automation.perception.heading import HeadingEstimator, detect_camera_fan
from engine.automation.perception.locator_service import LocatorService, TerrainTracker, minimap_heading
from engine.automation.tasks.auto_route import AutoRouteTask
from engine.automation.tests.conftest import FakeClock
from engine.automation.tests.helpers import FakeBackend, StubHub

FRAMES = Path(__file__).resolve().parents[3] / "tools/replay_tests/real_frames"


def capture(index):
    return cv2.imread(str(next(FRAMES.glob(f"{index:02}_*.jpg"))))


@pytest.mark.parametrize("width", [960, 1280, 1920, 2560])
def test_real_camera_against_reference_headings(width):
    # Clockwise canvas angles, independently read from the recorded HUDs.
    expected = [129, 215, 213, 99, 93, 298, 87, 67, 137, 114, None, None, 280]
    for index, yaw in enumerate(expected, 1):
        image = cv2.resize(capture(index), (width, width*9//16), interpolation=cv2.INTER_AREA)
        crop = TerrainTracker.minimap(image)
        angle, quality, edges = detect_camera_fan(crop)
        if yaw is None:
            assert angle is None and not edges
        else:
            assert edges and quality >= .25 and abs(angle-yaw) <= 5, (index, angle)
        if index == 7 and width == 1920:
            assert abs(minimap_heading(crop) - 104) <= 8


def test_motion_baseline_and_camera_override():
    for fps in (15, 30, 60):
        est = HeadingEstimator("xysg")
        for i in range(fps):
            fix = est.update(i, i/fps, point_world=(i*8/fps, 0))
        assert fix.course_deg == pytest.approx(0)
        turn = est.update(fps, 1, body_deg=0, point_world=(8, 0),
                          camera_deg=95, camera_quality=.9, camera_edges_supported=True)
        assert turn.heading_deg == 95 and turn.conflict


def test_no_blind_forward_while_mouse_input_is_pending():
    steering = SteeringController()
    for i in range(10):
        result = steering.decide(seq=i, now=i/30, target_deg=75, heading_deg=0,
                                 mode="fly", moving=False, wanted_forward=True,
                                 pose_quality=.8, speed=0, source="camera")
        assert not result.forward


def test_mount_t_flight_observed_before_space():
    clock, backend = FakeClock(), FakeBackend()
    hub = StubHub(clock, capture(13))
    flying = capture(6)
    def on_key(key):
        if key == "T":
            hub.image = flying
    backend.key_callback = on_key
    controller = MountController(hub, backend, clock=clock, sleep=clock.sleep)
    assert controller.ensure_mode("fly").ok
    assert [op for op in backend.ops if op[0] == "down"] == [("down", "T")]
    assert backend.keyguard.empty


def test_real_landing_frame_to_first_walk_input():
    clock, backend = FakeClock(), FakeBackend()
    hub = StubHub(clock, capture(13))
    locator = LocatorService(clock=clock)
    locator.expect_landing("fls", 3858, 5786)
    route = Route.from_dict({"id":"real_hud", "name":"hud", "region":"fls", "type":"route",
        "loop":False, "segments":[{"index":0,"mode":"walk","action":"move","scanDirs":4,
        "timeoutSec":30, "waypoints":[{"x":3858,"y":5786},{"x":3880,"y":5650}]}]})
    mount = MountController(hub, backend, clock=clock, sleep=clock.sleep)
    task = AutoRouteTask(hub=hub, backend=backend, locator=locator, route=route,
                         clock=clock, sleep=clock.sleep, control_v2=True, mount_controller=mount)
    try:
        task.run(max_rounds=1, timeout_sec=1.0)
        assert ("down", "W") in backend.ops, backend.ops
        assert task.navigator.heading_estimator.last.source == "camera"
        assert backend.keyguard.empty
    finally:
        locator.close()


@pytest.mark.parametrize("runner", ["route", "boss"])
def test_world_map_landing_to_walk(runner, monkeypatch):
    """Recorded world/map/landing, fixture waypoint and OCR, real terrain & task control."""
    import threading
    from types import SimpleNamespace as NS
    from engine.automation.core import boss_follow
    from engine.automation.core.anchor_catalog import AnchorCatalog
    from engine.automation.core.config_schema import default_store
    from engine.automation.core.contracts import Anchor, map_transform
    from engine.automation.core.route_plan import from_route
    from engine.automation.core.teleport_v2 import TeleportController
    clock, backend, stop = FakeClock(), FakeBackend(), threading.Event()
    hub = StubHub(clock, capture(1))
    big, landed = capture(11), capture(13)
    locator = LocatorService(clock=clock)
    catalog = AnchorCatalog()
    transform = map_transform("fls")
    anchor = Anchor(region="fls", local_id="offline", name="离线测试点",
                    icon_xy=transform.canvas_to_world(3840, 5660),
                    spawn_xy=transform.canvas_to_world(3858, 5786))
    catalog.by_region["fls"]["offline"] = anchor
    monkeypatch.setattr(boss_follow, "default_anchor_catalog", lambda: catalog)
    def key(name):
        if name == "M":
            hub.image = big
        if name == "W":
            stop.set()
    def click(x, y, *args):
        if y > .89:
            hub.image = landed
    backend.key_callback = key
    backend.click_norm_callback = click
    def recognize(image, roi, scale):
        if image is not big and not (image.shape == big.shape and (image[50] == big[50]).all()):
            return NS(lines=[])
        return NS(lines=[dict(text=anchor.name, x=1550, y=55, w=110, h=26, score=.98),
                         dict(text="传送", x=1640, y=985, w=56, h=30, score=.95)])
    events = []
    teleport = TeleportController(hub=hub, backend=backend, catalog=catalog, locator=locator,
        clock=clock, sleep=clock.sleep, ocr=NS(recognize_region=recognize),
        on_event=lambda name, info: events.append((name, info)))
    mount = MountController(hub, backend, clock=clock, sleep=clock.sleep)
    route = Route.from_dict({"id":"full", "name":"hud", "region":"fls", "type":"route",
        "startTeleportId":"offline", "loop":False, "segments":[{"index":0,"mode":"walk",
        "action":"move","scanDirs":4, "timeoutSec":30,
        "waypoints":[{"x":3858,"y":5786},{"x":3880,"y":5650}]}]})
    try:
        if runner == "route":
            task = AutoRouteTask(hub=hub, backend=backend, locator=locator, route=route,
                clock=clock, sleep=clock.sleep, control_v2=True, mount_controller=mount,
                start_teleport_handler=lambda pose:teleport.teleport("fls", "offline"))
            task.run(max_rounds=1, timeout_sec=12, stop_event=stop)
        else:
            result = boss_follow.follow_plan(plan=from_route(route), target=NS(name="test",
                anchor_id="offline",calibration="",preset_key="test"), bus=hub,
                backend=backend, locator=locator, mount=mount, teleport=teleport,
                session=NS(cancelled=False,paused=False,touch=lambda:None),
                stop_event=stop, clock=clock, sleep=clock.sleep, report=lambda *a:None,
                on_event=None, task_cfg=default_store().load("tasks"),
                nav_cfg=default_store().load("navigation"))
            assert result == (False, "stopped"), (result, events)
        assert any(k == "landing_verified" and v["frames"] >= 2 for k,v in events), events
        commands = [op for op in backend.ops if op[0] in ("down","click_norm")]
        assert commands[0] == ("down","M")
        assert [op[0] for op in commands[1:3]] == ["click_norm","click_norm"]
        assert ("down", "W") in commands[3:], commands
        assert backend.keyguard.empty
    finally:
        locator.close()


def test_duplicate_waypoint_never_uses_world_coordinate_as_length():
    from engine.automation.core.route_plan import from_route_dict
    from engine.automation.core.route_progress import RouteProgress
    plan = from_route_dict(dict(id="duplicate", name="duplicate", region="xysg",
        type="route", loop=False, waypoints=[[5000, 4000], [5000, 4000]]))
    progress = RouteProgress(plan)
    point = progress.current_leg().points_world[0]
    progress.update(point, 1, frame_seq=1)
    assert progress.segment_complete(point, stopped=True)


def test_frozen_camera_never_drives_forward_or_turns_forever():
    control = SteeringController()
    commands = [control.decide(seq=i, now=i/30, target_deg=105, heading_deg=0,
        mode="fly", moving=False, wanted_forward=True, source="camera") for i in range(120)]
    assert commands[0].dx > 0 and not any(c.forward for c in commands)
    assert all(c.dx == 0 for c in commands[-30:])


def test_observed_turn_before_assumed_flight_delay():
    control = SteeringController()
    turn = control.decide(seq=1, now=0, target_deg=120, heading_deg=0, mode="fly", source="camera")
    assert turn.dx > 0
    control.decide(seq=2, now=.15, target_deg=120, heading_deg=round(turn.dx*.1),
                   mode="fly", source="camera")
    assert control.gain == pytest.approx(.1, abs=.004)
    assert control.calibration_updates == 1


def test_single_frame_camera_spike_is_rejected_without_blocking_real_turn():
    """Regression for 环影猴 edge 69 (203° -> 359° in 1 frame slamming flight brake)."""
    est = HeadingEstimator("xysg")
    a = est.update(1, 1.00, body_deg=200, camera_deg=203, camera_quality=0.8, camera_edges_supported=True)
    assert a.heading_deg == 203
    # 1-frame 156° spike within 50ms must be rejected
    spike = est.update(2, 1.05, body_deg=200, camera_deg=359, camera_quality=0.8, camera_edges_supported=True)
    assert spike.heading_deg == 203 and spike.reason == "camera_spike_rejected"
    # If next frame returns to 204°, stays smooth
    back = est.update(3, 1.10, body_deg=200, camera_deg=204, camera_quality=0.8, camera_edges_supported=True)
    assert back.heading_deg == 204 and back.reason == ""
    # If 2 consecutive frames confirm a real jump, accept on frame 2
    s1 = est.update(4, 1.15, body_deg=200, camera_deg=20, camera_quality=0.8, camera_edges_supported=True)
    assert s1.heading_deg == 204
    s2 = est.update(5, 1.20, body_deg=200, camera_deg=20, camera_quality=0.8, camera_edges_supported=True)
    assert s2.heading_deg == 20
