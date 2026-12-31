"""Regression tests for bounded recovery guard and dual-channel big-map checks."""

from __future__ import annotations

from pathlib import Path
import cv2

from engine.automation.core.recovery_guard import RecoveryGuard, classify_failure
from engine.automation.core.teleport_v2 import TeleportController
from engine.automation.perception.bigmap_locator import BigMapLocator
from engine.automation.perception.map_button_vision import detect_transport_button

ROOT = Path(__file__).resolve().parents[3]
REAL_FRAMES = ROOT / "tools" / "replay_tests" / "real_frames"


def test_recovery_guard_classifies_and_trips_circuit_breaker():
    assert classify_failure("unlocked") == "deterministic"
    assert classify_failure("region_mismatch") == "deterministic"
    assert classify_failure("map_open_timeout") == "recoverable_ui"
    assert classify_failure("no_progress") == "recoverable_nav"

    guard = RecoveryGuard(max_per_key=2, max_consecutive_global=3)
    d1 = guard.record_failure("tp:xysg:6", "unlocked")
    assert d1.action == "stop" and d1.reset_ui is False

    guard2 = RecoveryGuard(max_per_key=2, max_consecutive_global=3)
    r1 = guard2.record_failure("tp:xysg:6", "map_open_timeout")
    assert r1.action == "retry" and r1.reset_ui is True
    r2 = guard2.record_failure("tp:xysg:6", "map_open_timeout")
    assert r2.action == "stop" and r2.reset_ui is True
    # Third consecutive failure trips the global circuit breaker.
    r3 = guard2.record_failure("tp:xysg:7", "map_open_timeout")
    assert r3.action == "trip" and guard2.tripped is True

    guard2.record_success("tp:xysg:7")
    assert guard2.tripped is False
    r4 = guard2.record_failure("tp:xysg:7", "no_progress")
    assert r4.action == "retry" and r4.return_to_anchor is True


def test_title_matches_tolerates_single_ocr_noise_and_rejects_unrelated():
    target_boss = TeleportController._label("炎鬃霸主")
    assert TeleportController._title_matches("炎鬃霸主", target_boss) is True
    assert TeleportController._title_matches("各炎素霸主", target_boss) is True
    assert TeleportController._title_matches("炎素霸主", target_boss) is True
    assert TeleportController._title_matches("铁鬃霸主", TeleportController._label("怯影之翼")) is False

    target_beacon = TeleportController._label("灰石遗迹·简易节点")
    assert TeleportController._title_matches("灰石遗迹·简易节点", target_beacon) is True
    assert TeleportController._title_matches("灰石遗迹筒易节点", target_beacon) is True
    assert TeleportController._title_matches("雾叶密林·星脉节点", target_beacon) is False

    assert TeleportController._title_matches("森彩灵蝶", TeleportController._label("雷雷云")) is False
    assert TeleportController._title_matches("雷雷云", TeleportController._label("森彩灵蝶")) is False


def test_thunder_yak_card_with_number_badge():
    title = TeleportController._label("雷冠牦")
    assert TeleportController._title_matches("0 · 雷 冠 牦", title)
    assert not TeleportController._title_matches("0 · 雷 雷 云", title)
    assert not TeleportController._title_matches("汐 变 圜 影 7 层", title)


def test_boss_teleport_reselects_overlapping_card_before_transport(monkeypatch):
    from types import SimpleNamespace as NS
    from unittest.mock import Mock, call
    from engine.automation.core import teleport_track
    from engine.automation.core.map_teleport import _StageFail

    controller = Mock(tp={})
    anchor = NS(name="雷冠牦", icon_xy=(1000., 1000.), local_id="1011001", category="boss")
    initial_view = NS(score=1.0, world_to_screen=lambda *_: (.5, .5))
    zoomed_view = NS(score=1.0, world_to_screen=lambda *_: (.4, .45))
    frame = object()
    panel = NS(image=None)
    controller._fresh_frame.return_value = frame
    controller._detect_ui.return_value = "open_region"
    controller._wait_nonloading.side_effect = [frame, frame, None]
    controller._bring_clickable.side_effect = [(frame, initial_view, (.5, .5)), (frame, zoomed_view, (.4, .45))]
    controller._verified_icon.side_effect = lambda frame, x, y, **kw: (x, y)
    controller._select_target_panel.side_effect = lambda *a, **kw: TeleportController._select_target_panel(controller, *a, **kw)
    controller._read_target_panel.side_effect = [_StageFail("card_mismatch"), panel]
    controller._verify_landing.return_value = NS(ok=True, frames=2, fix_world=None)
    controller._landing_distance.return_value = 0.
    controller._beacon_payload.return_value = {}
    controller._ocr_lines.return_value = [{"compact": "传送", "x": .85, "y": .93}]
    monkeypatch.setattr(teleport_track, "read_daily_remaining", lambda *_: (3, 5))
    outcome = TeleportController._attempt(controller, anchor, "fls", 1, None, "雷冠牦")
    assert outcome.ok and controller.last_remaining_challenges == 3
    controller._zoom_map.assert_called_once_with(out=False, ticks=2)
    assert controller._read_target_panel.call_count == 2
    assert controller.backend.click_normalized.call_args_list == [
        call(.5, .5, button="left", hold=.045),
        call(.4, .45, button="left", hold=.045),
        call(.85, .93, button="left", hold=.055),
    ]


def test_dual_channel_real_bigmap_and_non_map_rejection():
    bigmap_path = REAL_FRAMES / "11_bigmap_boss_teleport.jpg"
    world_path = REAL_FRAMES / "01_walk_attack.jpg"
    loading_path = REAL_FRAMES / "12_loading_screen.jpg"
    if not bigmap_path.is_file():
        return
    loc = BigMapLocator()
    bigmap_img = cv2.imread(str(bigmap_path))
    vp = loc.identify(bigmap_img, ["xysg", "fls", "xll"])
    assert vp is not None and vp.region == "fls"
    btn = detect_transport_button(bigmap_img)
    assert btn.get("found") is True and len(btn.get("center", [])) == 2

    if world_path.is_file():
        assert loc.identify(cv2.imread(str(world_path)), ["xysg", "fls", "xll"]) is None
    if loading_path.is_file():
        assert loc.identify(cv2.imread(str(loading_path)), ["xysg", "fls", "xll"]) is None


def test_cross_region_world_map_auto_switch_and_lock_guard():
    import numpy as np
    from types import SimpleNamespace as NS
    from engine.automation.core.map_teleport import _StageFail
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, StubHub

    clock = FakeClock()
    backend = FakeBackend()
    hub = StubHub(clock)
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    seq = {"n": 0}

    def push_frame():
        seq["n"] += 1
        clock.advance(0.05)
        return NS(seq=seq["n"], ts=clock(), image=img, width=640, height=360)

    hub.latest = push_frame
    hub.wait_next = lambda _s, timeout=0.05: push_frame()

    class FakeOcr:
        def __init__(self, locked: bool):
            self.calls = 0
            self.locked = locked
        def recognize_region(self, _img, roi, scale=1.4):
            self.calls += 1
            if self.calls == 1:
                return NS(lines=[{"text": "世界地图", "x": 576, "y": 332, "w": 52, "h": 14, "score": 0.95}])
            lines = [{"text": "新芽山谷", "x": 200, "y": 150, "w": 80, "h": 22, "score": 0.95}]
            if self.locked:
                lines.append({"text": "未解锁", "x": 205, "y": 130, "w": 60, "h": 18, "score": 0.95})
            return NS(lines=lines)

    events: list[str] = []
    ctrl = TeleportController(
        hub=hub, backend=backend, ocr=FakeOcr(locked=False), clock=clock, sleep=clock.sleep,
        ui_detector=lambda _f, region: "open_region" if "world_map_select_region" in events else "world",
        on_event=lambda ev, _f: events.append(ev),
    )
    ctrl._is_cutscene = lambda _f: False
    ctrl.hud = NS(is_loading_or_transition=lambda _i: False)
    switched = ctrl._switch_region_via_world_map(push_frame(), "xysg")
    assert switched is not None
    assert "world_map_open" in events and "world_map_select_region" in events and "world_map_switched" in events

    # Locked region must raise _StageFail("unlocked") without clicking the locked entry.
    backend_locked = FakeBackend()
    ctrl_locked = TeleportController(
        hub=hub, backend=backend_locked, ocr=FakeOcr(locked=True), clock=clock, sleep=clock.sleep,
        ui_detector=lambda _f, region: "world",
    )
    ctrl_locked.hud = NS(is_loading_or_transition=lambda _i: False)
    try:
        ctrl_locked._switch_region_via_world_map(push_frame(), "xysg")
        assert False, "expected unlocked failure"
    except _StageFail as exc:
        assert exc.reason == "unlocked"


def test_bring_clickable_zooms_out_after_stale_drags():
    import numpy as np
    from types import SimpleNamespace as NS
    from engine.automation.core.contracts import Anchor
    from engine.automation.core.map_teleport import _StageFail
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, StubHub

    clock = FakeClock()
    backend = FakeBackend()
    wheel_calls: list[int] = []
    backend.mouse_wheel = lambda delta: wheel_calls.append(int(delta))
    hub = StubHub(clock)
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    seq = {"n": 0}
    def push_frame():
        seq["n"] += 1
        clock.advance(0.05)
        return NS(seq=seq["n"], ts=clock(), image=img, width=640, height=360)
    hub.latest = push_frame
    hub.wait_next = lambda _s, timeout=0.05: push_frame()

    class StuckViewport:
        center_x = 100.0
        center_y = 100.0
        def is_clickable(self, _x, _y): return False
        def world_to_screen(self, _x, _y): return (2.0, 2.0)
        def drag_to_bring(self, _x, _y, **_kw): return (0.3, 0.3, 0.5, 0.5)

    ctrl = TeleportController(
        hub=hub, backend=backend, clock=clock, sleep=clock.sleep,
        viewport_locator=lambda _f, _r: StuckViewport(),
        drag_executor=lambda *a: None,
    )
    ctrl.hud = NS(is_loading_or_transition=lambda _i: False)
    anchor = Anchor(region="xysg", local_id="tp_xysg_06", source_id="1000011",
                    category="传送设施", icon_xy=(1000.0, 1000.0), spawn_xy=(1000.0, 1000.0), name="灰石遗迹·简易节点")
    try:
        ctrl._bring_clickable(push_frame(), "xysg", anchor, max_drags=4)
        assert False, "expected beacon_missing after max drags"
    except _StageFail as exc:
        assert exc.reason == "beacon_missing"
    assert len(wheel_calls) >= 2 and all(d < 0 for d in wheel_calls)


def test_mount_controller_slow_frame_hook_does_not_expire_frame():
    import numpy as np
    from types import SimpleNamespace as NS
    from engine.automation.core.mount_controller import MountController
    from engine.automation.perception.mount_vision import MountSnapshot
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, StubHub

    clock = FakeClock()
    backend = FakeBackend()
    hub = StubHub(clock)
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    frame = NS(seq=1, ts=clock(), image=img, source="wgc")
    hub.latest = lambda: frame
    hub.wait_next = lambda _s, timeout=0.05: frame

    class FakeVision:
        def detect(self, _img):
            return MountSnapshot(
                mounted_hint=False,
                flying_hint=False,
                walk_attack_icon=True,
                boss_hp=False,
                combat_screen=False,
                state="walk",
                walk_confirmed=True,
            )

    controller = MountController(hub, backend, vision=FakeVision(), clock=clock, sleep=clock.sleep)
    hook_calls: list[int] = []
    def slow_star_hook(f):
        hook_calls.append(f.seq)
        clock.advance(0.20)  # longer than DEFAULT_MAX_AGE_SEC (0.13s)
    controller.frame_hook = slow_star_hook

    snapshot = controller.current_snapshot()
    assert snapshot is not None and snapshot.state == "walk"
    assert hook_calls == [1]


def test_start_align_timeout_does_not_fail_verified_teleport():
    from types import SimpleNamespace as NS
    from engine.automation.tasks.route_safety import RouteSafetyController

    events: list[tuple[str, dict]] = []
    released: list[bool] = []
    task = NS(
        _release_motion=lambda force_all=False: released.append(force_all),
        _emit=lambda ev, **kw: events.append((ev, kw)),
    )
    safety = RouteSafetyController(task)
    ctx_ok = NS(teleport_ok=True, alignment_failed=False)
    assert safety.start_align_timeout(ctx_ok) == "locate"
    assert ctx_ok.alignment_failed is False
    assert events == [] and released == []

    ctx_fail = NS(teleport_ok=False, alignment_failed=False)
    assert safety.start_align_timeout(ctx_fail) == "locate"
    assert ctx_fail.alignment_failed is True
    assert events == [("start_align", {"stage": "timeout"})] and released == [True]


def test_segment_teleport_roundtrip_and_prepare_dedup():
    from types import SimpleNamespace as NS
    from engine.automation.core.navigator import Pose, RouteSegment, Waypoint
    from engine.automation.tasks.route_v2 import RouteV2Support

    seg = RouteSegment(index=1, mode="fly", action="move", waypoints=[Waypoint(100.0, 200.0)], teleport_id="tp_xysg_06")
    raw = seg.to_dict()
    assert raw["teleportId"] == "tp_xysg_06"
    restored = RouteSegment.from_dict(raw)
    assert restored.teleport_id == "tp_xysg_06"

    seg_no_tp = RouteSegment(index=0, mode="fly", action="move", waypoints=[Waypoint(10.0, 20.0)])
    assert "teleportId" not in seg_no_tp.to_dict()

    calls: list[str] = []
    events: list[tuple[str, dict]] = []
    task = NS(
        route=NS(is_v2=True, start_teleport_id="tp_xysg_01"),
        navigator=NS(rounds_completed=0),
        mount_controller=None,
        control_v2=False,
        clock=lambda: 10.0,
        _release_motion=lambda: None,
        _emit=lambda ev, **kw: events.append((ev, kw)),
        beacon_teleport_handler=lambda bid, _pose: (
            calls.append(bid),
            NS(ok=True, reason="ok", beacon={"actualX": 300.0, "actualY": 400.0}),
        )[1],
    )
    support = RouteV2Support(task)
    support.current_segment = lambda _ctx: restored
    ctx = NS(prepared_segment_key=None, teleport_ok=False, pose=Pose(0.0, 0.0, 0.0, 0.0, 1.0))
    assert support.prepare(ctx) is True
    assert calls == ["tp_xysg_06"]
    assert ctx.pose.x == 300.0 and ctx.pose.y == 400.0
    # Calling prepare again for the same segment does not teleport a second time.
    ctx.prepared_segment_key = None
    assert support.prepare(ctx) is True
    assert calls == ["tp_xysg_06"]

    # Round 0 segment 0 already aligned by start_align skips redundant teleport.
    seg0 = RouteSegment(index=0, mode="fly", action="move", waypoints=[Waypoint(10.0, 20.0)], teleport_id="tp_xysg_01")
    support.current_segment = lambda _ctx: seg0
    ctx0 = NS(prepared_segment_key=None, teleport_ok=True, pose=Pose(10.0, 20.0, 0.0, 0.0, 1.0))
    assert support.prepare(ctx0) is True
    assert calls == ["tp_xysg_06"]





def test_map_horizontal_oscillation_does_not_hide_vertical_stall():
    from types import SimpleNamespace as NS
    from engine.automation.perception.bigmap_locator import BigMapViewport
    from engine.automation.core.contracts import map_transform
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, StubHub
    clock = FakeClock()
    backend = FakeBackend()
    wheels, drags = [], []
    backend.mouse_wheel = wheels.append
    anchor = NS(icon_xy=(1000., 1000.), name="test")
    x, y = map_transform("xysg").world_to_canvas(*anchor.icon_xy)
    views = iter(BigMapViewport("xysg", x + dx, y + dy, 100., 100., .95, 1.)
                 for dx, dy in [(0, 90), (10, 90), (-10, 90), (0, 0)])
    ctrl = TeleportController(hub=StubHub(clock), backend=backend, clock=clock,
        sleep=clock.sleep, viewport_locator=lambda *_: next(views),
        drag_executor=lambda *stroke: drags.append(stroke))
    ctrl._wait_nonloading = lambda *_: NS()
    _, _, xy = ctrl._bring_clickable(NS(), "xysg", anchor)
    assert xy == (.5, .5) and len(drags) == 2 and wheels == [-120, -120]
    assert all(stroke[0] == stroke[2] for stroke in drags)

    assert drags[0][:2] != drags[1][:2]


def test_distant_beacon_still_approaching_after_six_drags():
    from types import SimpleNamespace as NS
    from engine.automation.perception.bigmap_locator import BigMapViewport
    from engine.automation.core.contracts import map_transform
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, StubHub
    clock = FakeClock()
    backend = FakeBackend()
    wheels, drags = [], []
    backend.mouse_wheel = wheels.append
    anchor = NS(icon_xy=(1000., 1000.), name="test")
    x, y = map_transform("xysg").world_to_canvas(*anchor.icon_xy)
    # Measured post-pan gaps from session 1797641769311-1, then a simulated landing in view.
    gaps = [2.3654, 1.9898, 1.6365, 1.2837, .9312, .7445, .2062, -.18]
    views = iter(BigMapViewport("xysg", x, y + 100*(.38+gap), 100., 100., .95, 1.) for gap in gaps)
    ctrl = TeleportController(hub=StubHub(clock), backend=backend, clock=clock,
        sleep=clock.sleep, viewport_locator=lambda *_: next(views),
        drag_executor=lambda *stroke: drags.append(stroke))
    ctrl._wait_nonloading = lambda *_: NS()
    _, _, xy = ctrl._bring_clickable(NS(), "xysg", anchor)
    assert len(drags) == 7 and not wheels
    assert abs(xy[1] - .3) < .001


def test_map_lost_after_pan_reacquires_before_click():
    from types import SimpleNamespace as NS
    from engine.automation.perception.bigmap_locator import BigMapViewport
    from engine.automation.core.contracts import map_transform
    from engine.automation.tests.conftest import FakeClock
    from engine.automation.tests.helpers import FakeBackend, StubHub
    clock, backend = FakeClock(), FakeBackend()
    wheels, drags = [], []
    backend.mouse_wheel = wheels.append
    anchor = NS(icon_xy=(1000., 1000.), name="阿玛尔蒂亚")
    x, y = map_transform("fls").world_to_canvas(*anchor.icon_xy)
    views = iter([BigMapViewport("fls", x+100, y, 100., 100., .95, 1.), None, None, None,
                  BigMapViewport("fls", x, y, 100., 100., .95, 1.)])
    ctrl = TeleportController(hub=StubHub(clock), backend=backend, clock=clock,
        sleep=clock.sleep, viewport_locator=lambda *_: next(views),
        drag_executor=lambda *stroke: drags.append(stroke))
    ctrl._wait_nonloading = lambda *_: NS()
    _, _, xy = ctrl._bring_clickable(NS(), "fls", anchor)
    assert xy == (.5, .5) and len(drags) == 1 and wheels == [-120]
