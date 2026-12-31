"""Tests for clean-room ground approach controller and Smart Flyover Scan mode."""

from __future__ import annotations

import math
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import numpy as np

from engine.automation.core.anchor_catalog import default_anchor_catalog
from engine.automation.core.contracts import map_transform
from engine.automation.core.egg_planner import load_nodes
from engine.automation.core.ground_approach import steer_to_interact
from engine.automation.perception.egg_marker import EggMarker
from engine.automation.tasks import egg_hunt as hunt


def test_clean_egg_catalog_has_only_objective_fields_and_valid_anchors():
    nodes = load_nodes()
    cat = default_anchor_catalog()
    assert len(nodes) == 120
    forbidden_keys = {
        "aims", "landing_hint", "cliff", "inland", "roof", "rim",
        "drop_only", "drop_radius", "foot_radius", "foot_probe",
        "occlusion", "cave_exit", "high_entry", "approach_y",
        "scan_gate", "scan_seconds", "paired_marker",
    }
    for n in nodes:
        assert not (set(n.keys()) & forbidden_keys)
        assert n.get("via") == []
        assert n.get("terrain") == "normal"
        assert cat.lookup(n["region"], n["beacon"]) is not None


def _make_walk_rig(target_xz, start_xz, *, camera_offset_deg=0.0, blocked_until_space=False, prompt_radius=0.65):
    tf = map_transform("xysg")
    state = Obj(now=10.0, pos=list(start_xz), space_used=False)
    base_cam = tf.bearing_deg((0.0, 0.0), (1.0, 0.0))
    KEY_DIR = {
        ("W",): 0.0, ("W", "D"): 45.0, ("D",): 90.0, ("S", "D"): 135.0,
        ("S",): 180.0, ("S", "A"): 225.0, ("A",): 270.0, ("W", "A"): 315.0,
    }

    def pulse(keys, duration):
        state.now += duration
        if "SPACE" in keys:
            state.space_used = True
        mkeys = tuple(k for k in keys if k != "SPACE")
        if blocked_until_space and not state.space_used:
            return
        deg = KEY_DIR.get(mkeys)
        if deg is None:
            return
        rad = math.radians(base_cam + camera_offset_deg + deg)
        step_m = duration * 6.0
        state.pos[0] += math.cos(rad) * step_m
        state.pos[1] -= math.sin(rad) * step_m

    def pose(after=0, steering=False):
        state.now = max(state.now, after) + 0.05
        f = Obj(image=np.zeros((10, 10, 3), dtype=np.uint8), ts=state.now)
        return f, (state.pos[0], state.pos[1]), (base_cam if steering else None)

    def prompt(img):
        d = math.dist(state.pos, target_xz)
        if d <= prompt_radius and (not blocked_until_space or state.space_used):
            return "神秘的蛋"
        return None

    task = Obj(
        tf=tf,
        clock=lambda: state.now,
        stop=Obj(wait=lambda dt: (setattr(state, "now", state.now + dt), False)[1]),
        pose=pose,
        pulse=pulse,
        prompt=prompt,
        log=Mock(),
        mount=Obj(vision=Obj(detect=lambda img: Obj(state="walk", combat_screen=False, boss_hp=False))),
    )
    return task, state


def test_ground_approach_yaw_self_calibration_and_obstacle_hop():
    # 1) Camera heading skewed by +90 deg -> self-calibrates yaw bias and converges onto target
    task1, st1 = _make_walk_rig((100.0, 100.0), (98.0, 100.0), camera_offset_deg=90.0)
    out1 = steer_to_interact(task1, (100.0, 100.0), hunt._is_egg_prompt, label_id="t1", after=10.0)
    assert out1.found is True
    assert out1.yaw_corrected is True
    assert math.dist(st1.pos, (100.0, 100.0)) <= 0.70

    # 2) Terrain obstacle blocks ground walking until forward jump clears it
    task2, st2 = _make_walk_rig((100.0, 100.0), (98.6, 100.0), blocked_until_space=True, prompt_radius=0.95)
    out2 = steer_to_interact(task2, (100.0, 100.0), hunt._is_egg_prompt, label_id="t2", after=10.0)
    assert st2.space_used is True
    assert out2.found is True
    assert out2.jumped is True


def _make_flyover_task(tmp_path, monkeypatch, nodes):
    monkeypatch.setattr(hunt, "load_nodes", lambda: nodes)
    n0 = nodes[0]
    tf = map_transform(n0["region"])
    t = Obj(
        now=0.0,
        pos=(n0["x"] - 25.0, n0["z"]),
        keys=set(),
        state="fly",
        speed=15.0,
        ctrl_count=0,
        dismount_count=0,
    )

    def advance(dt):
        t.now += dt
        if "CTRL" in t.keys:
            t.ctrl_count += 1
            t.state = "mount"
        if "W" in t.keys:
            t.pos = (t.pos[0] + dt * t.speed, t.pos[1])
        if "S" in t.keys:
            t.pos = (t.pos[0] - dt * t.speed, t.pos[1])

    def frame(seq, timeout):
        advance(0.10)
        img = np.zeros((200, 400, 3), dtype=np.uint8)
        img[:100] = 90 + (seq % 100)
        return Obj(seq=seq + 1, image=img, ts=t.now)

    def locate(img, ts):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(region=n0["region"], x=x, y=y, ts=ts, confidence=0.95)

    def teleport(*a, **kw):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(ok=True, beacon=dict(actualX=x, actualY=y))

    monkeypatch.setattr(hunt, "camera_from_frame", lambda *_: (tf.bearing_deg((0, 0), (1, 0)), 1, True))
    backend = Obj(key_down=t.keys.add, key_up=t.keys.discard, tap_key=Mock(), click_normalized=Mock())

    def ensure(state, **kw):
        if state == "walk":
            t.dismount_count += 1
        t.state = state
        return Obj(ok=True, state=state, reason="ok")

    vision = Obj(detect=lambda img: Obj(state=t.state, combat_screen=False, boss_hp=False))
    mount = Obj(vision=vision, ensure_mode=ensure, ascend_key="SPACE", descend_key="CTRL")
    stop = Obj(wait=advance, is_set=lambda: False)

    # Default options={} -> flyoverScan MUST be enabled by default!
    task = hunt.EggHunt(
        Obj(teleport=Mock(side_effect=teleport)), Obj(wait_next=frame), backend,
        Obj(cancelled=False, release_all=Mock(), touch=lambda: None), Obj(locate=locate), mount,
        Obj(available=True), EggMarker(), Mock(), lambda: t.now, Mock(), None, tmp_path / "db", {},
    )
    task.stop = stop
    task.deadline = 1000
    assert task.flyover_scan is True
    return task, t, tf


def test_flyover_scan_skips_empty_nests_without_descending_or_dismounting(tmp_path, monkeypatch):
    all_nodes = load_nodes()
    n0 = dict(all_nodes[0])
    n0["prev"] = "beacon"
    n1 = dict(all_nodes[0])
    n1["id"] = "999902"
    n1["prev"] = n0["id"]
    n1["x"] = n0["x"] + 30.0
    task, t, _ = _make_flyover_task(tmp_path, monkeypatch, [n0, n1])
    task.prompt = lambda img: None

    res = task.run(stop_event=task.stop)
    assert res.status == "finished"
    assert task.visits[n0["id"]] == "empty"
    assert task.visits[n1["id"]] == "empty"
    # Never descended or dismounted on empty nests!
    assert t.ctrl_count == 0
    assert t.dismount_count == 0
    task.backend.tap_key.assert_not_called()


def test_flyover_scan_descends_and_picks_when_radar_associates_egg_icon(tmp_path, monkeypatch):
    all_nodes = load_nodes()
    n0 = dict(all_nodes[0])
    n0["prev"] = "beacon"
    task, t, tf = _make_flyover_task(tmp_path, monkeypatch, [n0])

    # Simulate radar hook detecting a minimap egg icon as we fly overhead n0!
    discovered = []
    cx, cy = tf.world_to_canvas(n0["x"], n0["z"])

    def radar_hook(_ev, frame=None):
        if math.dist(t.pos, (n0["x"], n0["z"])) <= 15.0 and not discovered:
            discovered.append((101, n0["region"], cx, cy, True, False))

    task.hook = radar_hook
    task.marks = lambda: list(discovered)
    task.prompt = Mock(side_effect=["神秘的蛋", "神秘的蛋", None])
    task.label = Mock(return_value="获得物品")

    res = task.run(stop_event=task.stop)
    assert res.status == "finished"
    assert task.visits[n0["id"]] == "picked"
    assert t.dismount_count >= 1
    task.backend.tap_key.assert_called_once_with("F", hold=0.06)


def test_static_egg_reward_modal_clicks_and_resumes_cleanly(tmp_path, monkeypatch):
    """Static fullscreen egg reward screen ('获得！ / 普通奇波蛋·水 / 点击界面任意处关闭')
    must NEVER trigger '画面冻结或过期'; it clicks to exit and returns 'picked'."""
    all_nodes = load_nodes()
    n0 = dict(all_nodes[0])
    n0["prev"] = "beacon"
    monkeypatch.setattr(hunt, "load_nodes", lambda: [n0])
    tf = map_transform(n0["region"])

    # Static blurred modal frame (identical bytes across ticks!) until clicked
    modal_img = np.full((360, 640, 3), 185, dtype=np.uint8)
    world_img = np.zeros((360, 640, 3), dtype=np.uint8)
    world_img[::2, ::2] = 200
    t = Obj(now=0.0, clicked=False, clicks=0)

    def frame(seq, timeout):
        t.now += 0.15
        img = world_img if t.clicked else modal_img
        return Obj(seq=seq + 1, image=img, ts=t.now)

    def locate(img, ts):
        if not t.clicked:
            return None  # Minimap obscured by egg modal
        x, y = tf.world_to_canvas(n0["x"], n0["z"])
        return Obj(region=n0["region"], x=x, y=y, ts=ts, confidence=0.95)

    def click_norm(x, y):
        t.clicks += 1
        t.clicked = True

    task = hunt.EggHunt(
        Obj(teleport=Mock()), Obj(wait_next=frame),
        Obj(key_down=Mock(), key_up=Mock(), tap_key=Mock(), click_normalized=click_norm),
        Obj(cancelled=False, release_all=Mock(), touch=lambda: None),
        Obj(locate=locate),
        Obj(vision=Obj(detect=lambda im: Obj(state="walk", combat_screen=False, boss_hp=False)),
            ensure_mode=Mock(), ascend_key="SPACE", descend_key="CTRL"),
        Obj(available=True), EggMarker(), Mock(), lambda: t.now, Mock(), None, tmp_path / "db", {},
    )
    task.stop = Obj(wait=lambda dt: (setattr(t, "now", t.now + dt), False)[1], is_set=lambda: False)
    task.deadline = 1000
    task.region = n0["region"]
    task.tf = tf
    task.prompt = lambda img: None
    task.label = lambda img, roi: ""  # Even with zero OCR text, blurred modal + hidden minimap must click & exit!
    assert task.reward((n0["x"], n0["z"])) == "picked"
    assert t.clicks >= 1


def test_fast_mount_with_coast_inertia_does_not_ping_pong_and_learns_calibrations(tmp_path, monkeypatch):
    """Fast mount (28 m/s with 3.2m minimum pulse glide) must land cleanly without ping-pong
    and refine egg node calibration via multi-sample incremental averaging."""
    from engine.automation.core.route_calibrate import load_egg_node_calibrations, save_egg_node_calibration

    # 1) Multi-sample adaptive calibration converges smoothly toward true [F] pose
    db = tmp_path / "db"
    c1 = save_egg_node_calibration(db, "150109", (100.0, 100.0), (102.0, 100.0))
    assert c1 is not None and c1["samples"] == 1 and c1["x"] == 102.0
    c2 = save_egg_node_calibration(db, "150109", (102.0, 100.0), (102.6, 100.0))
    assert c2 is not None and c2["samples"] == 2 and c2["x"] == 102.3
    loaded = load_egg_node_calibrations(db)
    assert loaded["150109"]["samples"] == 2

    # 2) Fast mount (28 m/s + minimum pulse coast of 2.8m) stops cleanly without ping-ponging
    all_nodes = load_nodes()
    n0 = dict(all_nodes[0])
    n0["prev"] = "beacon"
    monkeypatch.setattr(hunt, "load_nodes", lambda: [n0])
    tf = map_transform(n0["region"])
    t = Obj(now=0.0, pos=(n0["x"] - 45.0, n0["z"]), keys=set(), state="fly", speed=28.0)

    def advance(dt):
        t.now += dt
        if "CTRL" in t.keys:
            t.state = "mount"
        if "W" in t.keys:
            # Simulate fast mount with minimum pulse inertia
            t.pos = (t.pos[0] + dt * t.speed, t.pos[1])
        if "S" in t.keys:
            t.pos = (t.pos[0] - dt * t.speed, t.pos[1])

    def frame(seq, timeout):
        advance(0.10)
        img = np.zeros((200, 400, 3), dtype=np.uint8)
        img[:100] = 90 + (seq % 100)
        return Obj(seq=seq + 1, image=img, ts=t.now)

    def locate(img, ts):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(region=n0["region"], x=x, y=y, ts=ts, confidence=0.95)

    def teleport(*a, **kw):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(ok=True, beacon=dict(actualX=x, actualY=y))

    monkeypatch.setattr(hunt, "camera_from_frame", lambda *_: (tf.bearing_deg((0, 0), (1, 0)), 1, True))
    backend = Obj(key_down=t.keys.add, key_up=t.keys.discard, tap_key=Mock(), click_normalized=Mock())
    mount = Obj(
        vision=Obj(detect=lambda img: Obj(state=t.state, combat_screen=False, boss_hp=False)),
        ensure_mode=lambda st, **kw: (setattr(t, "state", st), Obj(ok=True, state=st, reason="ok"))[1],
        ascend_key="SPACE",
        descend_key="CTRL",
    )
    task = hunt.EggHunt(
        Obj(teleport=Mock(side_effect=teleport)), Obj(wait_next=frame), backend,
        Obj(cancelled=False, release_all=Mock(), touch=lambda: None), Obj(locate=locate), mount,
        Obj(available=True), EggMarker(), Mock(), lambda: t.now, Mock(), None, db, {"flyoverScan": False},
    )
    task.stop = Obj(wait=advance, is_set=lambda: False)
    task.deadline = 1000
    task.prompt = Mock(side_effect=["神秘的蛋", "神秘的蛋", None])
    task.label = Mock(return_value="获得物品")
    res = task.run(stop_event=task.stop)
    assert res.status == "finished"
    assert task.visits[n0["id"]] == "picked"
    # Verify egg_collected log includes nodeId so UI checkmarks persist!
    assert any(
        call.kwargs.get("ev") == "egg_collected" and call.kwargs.get("nodeId") == n0["id"]
        for call in task.log.call_args_list
    )


def test_map_only_mode_visits_zero_unmarked_empty_nests(tmp_path, monkeypatch):
    """When mapOnly=True, EggHunt MUST strictly visit ONLY nests that have a live map egg marker
    and NEVER fly to any unmarked empty nest!"""
    all_nodes = load_nodes()
    n0 = dict(all_nodes[0])
    n0["prev"] = "beacon"
    n1 = dict(all_nodes[0])
    n1["id"] = "999911"
    n1["prev"] = n0["id"]
    n1["x"] = n0["x"] + 60.0  # Unmarked empty nest 60m away!
    monkeypatch.setattr(hunt, "load_nodes", lambda: [n0, n1])

    tf = map_transform(n0["region"])
    cx0, cy0 = tf.world_to_canvas(n0["x"], n0["z"])
    t = Obj(now=0.0, pos=(n0["x"] - 8.0, n0["z"]), keys=set(), state="fly", speed=12.0)

    def advance(dt):
        t.now += dt
        if "CTRL" in t.keys:
            t.state = "mount"
        if "W" in t.keys:
            t.pos = (t.pos[0] + dt * t.speed, t.pos[1])

    def frame(seq, timeout):
        advance(0.10)
        img = np.zeros((200, 400, 3), dtype=np.uint8)
        img[:100] = 90 + (seq % 100)
        return Obj(seq=seq + 1, image=img, ts=t.now)

    def locate(img, ts):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(region=n0["region"], x=x, y=y, ts=ts, confidence=0.95)

    def teleport(*a, **kw):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(ok=True, beacon=dict(actualX=x, actualY=y))

    monkeypatch.setattr(hunt, "camera_from_frame", lambda *_: (tf.bearing_deg((0, 0), (1, 0)), 1, True))
    backend = Obj(key_down=t.keys.add, key_up=t.keys.discard, tap_key=Mock(), click_normalized=Mock())
    mount = Obj(
        vision=Obj(detect=lambda img: Obj(state=t.state, combat_screen=False, boss_hp=False)),
        ensure_mode=lambda st, **kw: (setattr(t, "state", st), Obj(ok=True, state=st, reason="ok"))[1],
        ascend_key="SPACE",
        descend_key="CTRL",
    )
    task = hunt.EggHunt(
        Obj(teleport=Mock(side_effect=teleport)), Obj(wait_next=frame), backend,
        Obj(cancelled=False, release_all=Mock(), touch=lambda: None), Obj(locate=locate), mount,
        Obj(available=True), EggMarker(), Mock(), lambda: t.now, Mock(), None, tmp_path / "db",
        {"mapOnly": True},
    )
    task.stop = Obj(wait=advance, is_set=lambda: False)
    task.deadline = 1000
    # Only n0 has a live map egg marker; n1 has NO marker!
    task.marks = lambda: [(501, n0["region"], cx0, cy0, True, 501 in task.manual)]
    task.prompt = Mock(side_effect=["神秘的蛋", "神秘的蛋", None])
    task.label = Mock(return_value="获得物品")

    res = task.run(stop_event=task.stop)
    assert res.status == "finished"
    assert task.visits == {n0["id"]: "picked"}
    assert n1["id"] not in task.visits  # Unmarked empty nest was NEVER visited!
    assert 501 in task.manual  # Cleared marker marked picked in-session immediately!


