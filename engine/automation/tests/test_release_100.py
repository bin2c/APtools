import json
import math
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from engine.automation.core.anchor_catalog import AnchorCatalog
from engine.automation.core.contracts import map_transform
from engine.automation.core.navigator import Route
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.game_health import StableFrames


def test_stable_frames_requires_continuous_samples():
    gate = StableFrames()
    for t in (1, 1.5, 2, 2.5):
        assert not gate.add((1920, 1080), t)
    assert gate.add((1920, 1080), 3)
    assert not gate.add((2560, 1440), 3.5)
    assert not gate.add((2560, 1440), 6)
    assert not gate.add((2560, 1440), 6)


@pytest.mark.parametrize("mode", ["fast", "clear"])
def test_bat_route(mode):
    data = json.loads((Path(__file__).parents[1] / "config/routes.json").read_text(encoding="utf8"))
    route, = [Route.from_dict(x) for x in data["routes"] if x["id"] == "xysg_bat_112_shiny"]
    assert route.loop and route.start_teleport_id == "1001005"
    anchor = AnchorCatalog().resolve(route.region, route.start_teleport_id).anchor
    tf = map_transform(route.region)
    def world(w):
        return tf.canvas_to_world(w.x, w.y)
    assert math.dist(world(route.waypoints[0]), anchor.spawn_xy) < .5
    controller = Mock()
    task = NS(route=route, mode=mode, mode_controller=controller, _save=Mock())
    sites = []
    assert sum(s.mode == "fly" for s in route.segments) == 3
    for i, s in enumerate(route.segments):
        if i:
            assert math.dist(world(route.segments[i-1].waypoints[-1]), world(s.waypoints[0])) < 3
        result = AutoShinyTask._start_segment_action(task, NS(), s)
        if s.action == "move":
            assert result == "done"
        else:
            assert s.mode == "walk" and s.action == "scan_and_fight"
            sites.append(world(s.waypoints[-1]))
    assert controller.start_scan.call_count == 6
    assert all(call.kwargs["fight"] == (mode == "clear") for call in controller.start_scan.call_args_list)
    targets = [(-649.15,210.59),(-712.36,227.67),(-735.31,230.59),(-735.88,206.96),(-743.78,11.59),(-686.11,-14.7)]
    assert all(math.dist(p,q) < .1 for p,q in zip(sites, targets, strict=True))

    from engine.automation.core.route_plan import from_route_dict
    plan = from_route_dict(next(x for x in data["routes"] if x["id"] == route.id))
    climb, = plan.events
    assert (climb.leg, climb.mode, climb.key) == (9, "hover", "SPACE")
    assert climb.duration == pytest.approx(6.61)
    assert math.dist(plan.ordered_legs[9].points_world[2], (-728.71, 4.25)) < .1


@pytest.mark.parametrize("active,fg,confirmed,taps", [
    (False, True, True, 0), (True, False, True, 0), (True, True, False, 1), (True, True, True, 2)
])
def test_health_keys(monkeypatch, active, fg, confirmed, taps):
    import numpy as np
    import engine.game_health as health
    from threading import Event
    key = Mock()
    key.current_foreground_hwnd.return_value = 5 if fg else 4
    monkeypatch.setattr(health, "ForegroundInputBackend", lambda: key)
    monkeypatch.setattr(health, "ensure_dpi_aware", lambda: None)
    monkeypatch.setattr(health, "ctypes", NS(c_void_p=int, windll=NS(user32=NS(GetAsyncKeyState=lambda _: 0))))
    monkeypatch.setattr(health, "in_world", lambda *_: True)
    monkeypatch.setattr(health, "crop_client_area", lambda hwnd, img: img)
    monkeypatch.setattr(health, "content_view", lambda _: NS(crop=lambda i: i))
    monkeypatch.setattr(health, "LocatorService", lambda **_: NS(locate=lambda _: NS(region="xysg", confidence=.9), close=lambda: None))
    monkeypatch.setattr(health, "BigMapLocator", lambda: NS(identify=lambda *_: NS(region="xysg") if confirmed else None))
    clock = [10.]
    monkeypatch.setattr(health, "time", NS(monotonic=lambda: clock[0]))
    def capture(hwnd, on_frame_arrived, **kw):
        img = np.zeros((240,320,4), dtype=np.uint8)
        def step(_):
            clock[0] += .25
            on_frame_arrived(NS(frame_buffer=img), None)
            return False
        evt.wait = step
        return Mock()
    evt = Event()
    monkeypatch.setattr(health, "threading", NS(Event=lambda: evt))
    monkeypatch.setattr(health, "start_wgc_capture", capture)
    rows = health.check(5, active)
    assert rows and key.tap_key.call_count == taps
    assert all(call.args == ("M",) for call in key.tap_key.call_args_list)
    assert any(r["label"] == "是否改键检测" for r in rows)


def test_auto_shiny_ignore_shiny_clear_mode():
    import numpy as np
    from engine.automation.core.interrupts import InterruptManager
    from engine.automation.core.navigator import Waypoint
    from engine.automation.tasks.route_context import RouteContext

    route = Route(
        id="test_ignore_shiny",
        name="测试清怪不停",
        region="xysg",
        waypoints=(Waypoint(1000.0, 1000.0), Waypoint(1200.0, 1200.0)),
    )
    det = NS(triggered=True, score=0.96, full_x=640, full_y=360, x=320, y=180, latency_ms=12.0, reason="star")
    star = NS(scan=lambda *a, **kw: det, clear_alert=lambda: None, reset=lambda: None)
    events = []
    clock = [100.0]
    interrupts = InterruptManager(clock=lambda: clock[0])
    hub = NS(latest=lambda: None, wait_next=lambda *a, **kw: None, last_seq=0)
    backend = NS(emergency_stop=lambda: None, keyguard=NS(release_all=lambda: None))
    task = AutoShinyTask(
        hub=hub,
        locator=None,
        backend=backend,
        route=route,
        star=star,
        interrupts=interrupts,
        clock=lambda: clock[0],
        sleep=lambda _s: None,
        mode="clear",
        ignore_shiny=True,
        on_event=lambda ev, fields: events.append((ev, fields)),
    )
    frame = NS(seq=1, ts=100.0, image=np.zeros((720, 1280, 3), dtype=np.uint8), source="test")
    triggered = task._scan_star_frame(frame)
    assert triggered is False
    assert interrupts.triggering_now() is None
    assert any(ev == "shiny_ignored_clear_mode" for ev, _ in events)
    assert task.mode_controller._verify_not_starcolor_before_attack(RouteContext(), frame) is False


def test_health_keybind_check_detects_modified_keys(tmp_path, monkeypatch):
    import engine.game_health as health

    ok, detail = health._check_keybinds(None)
    assert ok is True
    assert "未检测到异常改键" in detail

    fake_root = tmp_path / "repo"
    cfg_path = fake_root / "engine" / "automation" / "config" / "navigation.json"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(json.dumps({"mount": {"toggle_key": "G"}}), encoding="utf-8")
    monkeypatch.setattr(health, "ROOT", fake_root)
    ok2, detail2 = health._check_keybinds(None)
    assert ok2 is False
    assert "toggle_key=G" in detail2


def test_cross_region_chest_routes_sequence_and_runner():
    from engine.automation.runner import MultiRegionRouteRunner, resolve_routes_sequence
    from engine.automation.tasks.auto_route import TaskResult

    routes_file = Path(__file__).parents[1] / "config" / "routes.json"
    seq = resolve_routes_sequence("chest_xysg_122,chest_fls_123", routes_file)
    assert len(seq) == 2
    assert [r.region for r in seq] == ["xysg", "fls"]

    seen_regions = []
    logs = []
    route_ref = {"id": "", "name": "", "region": ""}

    def make_fake_task(rt, chests):
        t = NS(
            task_id=f"fake:{rt.id}",
            _collected_chest_count=chests,
            _collected_egg_count=0,
            hfsm=NS(stack=lambda: ["follow"]),
            navigator=NS(rounds_completed=0, index=0),
            route=rt,
        )
        def _run(**kw):
            seen_regions.append(route_ref["region"])
            return TaskResult(status="finished", rounds_completed=1, ticks=5, elapsed_sec=1.0, task_id=t.task_id)
        t.run = _run
        return t

    runner = MultiRegionRouteRunner(
        route_id="chest_xysg_122,chest_fls_123",
        sub_entries=[(seq[0], make_fake_task(seq[0], 18)), (seq[1], make_fake_task(seq[1], 24))],
        route_ref=route_ref,
        log=lambda lvl, msg, **kw: logs.append(msg),
    )
    res = runner.run(max_rounds=1)
    assert res.status == "finished"
    assert seen_regions == ["xysg", "fls"]
    assert res.detail["collectedChests"] == 42
    assert any("共收集宝箱 42 个" in m for m in logs)


def test_blackbox_folder_retention_enforces_count_and_size(tmp_path):
    import os
    from engine.automation.core.runtime_guard import enforce_folder_retention

    bb = tmp_path / "automation_blackbox"
    bb.mkdir()
    now = 1_800_000_000.0
    for idx in range(25):
        sub = bb / f"dump_{idx:02d}"
        sub.mkdir()
        f = sub / "frame.jpg"
        f.write_bytes(b"x" * 1024)
        ts = now - (25 - idx) * 60.0
        os.utime(f, (ts, ts))
        os.utime(sub, (ts, ts))

    res = enforce_folder_retention(bb, max_age_days=3, max_bytes=10 * 1024 * 1024, max_folders=20, now_ts=now)
    assert res["deleted"] == 5
    remaining = sorted(p.name for p in bb.iterdir() if p.is_dir())
    assert len(remaining) == 20
    assert remaining[0] == "dump_05"
    assert remaining[-1] == "dump_24"



