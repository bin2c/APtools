"""Unit tests for the unified ExplorerRouteTask open-world flying Auto-Route engine."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np

from engine.automation.core.contracts import map_transform
from engine.automation.core.navigator import Route, Waypoint
from engine.automation.tasks.explorer_route import (
    ExplorerRouteTask,
    decimate_segment_to_nodes,
    is_explorer_fly_route,
)


def _make_fly_route() -> Route:
    tf = map_transform("fls")
    seg0_wps = [
        {"x": round(tf.world_to_canvas(float(i * 4), 0.0)[0], 2),
         "y": round(tf.world_to_canvas(float(i * 4), 0.0)[1], 2)}
        for i in range(25)  # 96 world units in dense 4m steps
    ]
    seg1_wps = [
        {"x": round(tf.world_to_canvas(200.0 + float(i * 4), 100.0)[0], 2),
         "y": round(tf.world_to_canvas(200.0 + float(i * 4), 100.0)[1], 2)}
        for i in range(15)
    ]
    return Route.from_dict({
        "id": "exp_fly_test",
        "name": "流畅巡航测试路线",
        "region": "fls",
        "type": "route",
        "loop": False,
        "startTeleportId": "tp_fls_04",
        "segments": [
            {
                "index": 0, "mode": "fly", "action": "move", "teleportId": "tp_fls_04",
                "waypoints": seg0_wps,
                "altitudeEvents": [
                    {"kind": "descend", "x": seg0_wps[4]["x"], "y": seg0_wps[4]["y"], "atWaypoint": 4, "duration": 0.5},
                ],
            },
            {
                "index": 1, "mode": "fly", "action": "move", "teleportId": "tp_fls_12",
                "waypoints": seg1_wps,
            },
        ],
    })


def test_is_explorer_fly_route_classifies_routes_accurately():
    fly_route = _make_fly_route()
    assert is_explorer_fly_route(fly_route) is True

    shiny_walk = Route.from_dict({
        "id": "butterfly", "name": "蝴蝶灭族路线", "region": "xysg", "type": "shiny", "loop": True,
        "segments": [{"index": 0, "mode": "walk", "action": "scan_and_fight",
                      "waypoints": [{"x": 100, "y": 100}, {"x": 200, "y": 200}]}],
    })
    assert is_explorer_fly_route(shiny_walk) is False

    walk_route = Route.from_dict({
        "id": "walk_only", "name": "步行路线", "region": "xysg", "type": "route", "loop": False,
        "segments": [{"index": 0, "mode": "walk", "action": "move",
                      "waypoints": [{"x": 100, "y": 100}, {"x": 200, "y": 200}]}],
    })
    assert is_explorer_fly_route(walk_route) is False


def test_decimate_segment_to_nodes_reduces_dense_waypoints_and_preserves_corners():
    tf = map_transform("fls")
    # 40 dense points east (120m) then 90 deg turn north for 40 dense points (120m)
    wps = []
    for i in range(40):
        cx, cy = tf.world_to_canvas(float(i * 3), 0.0)
        wps.append(Waypoint(cx, cy))
    for i in range(1, 40):
        cx, cy = tf.world_to_canvas(117.0, float(i * 3))
        wps.append(Waypoint(cx, cy))

    nodes = decimate_segment_to_nodes("fls", wps, step_world=36.0)
    assert len(nodes) < 16
    assert nodes[0][0] == 0
    assert nodes[-1][0] == len(wps) - 1
    # Corner near local index 39 must be kept within 2 waypoints
    assert any(abs(idx - 39) <= 2 for idx, _, _ in nodes)


def test_explorer_route_direct_teleport_zero_pre_locate_and_multi_segment_complete(clock):
    route = _make_fly_route()
    tf = map_transform("fls")
    order_log: list[str] = []
    pos_world = [0.0, 0.0]
    seq = [0]
    blank = np.zeros((360, 640, 3), dtype=np.uint8)

    class _Hub:
        def wait_next(self, _last, timeout=0.06):
            clock.advance(0.15)
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=clock(), image=blank)
        def latest_jpeg(self, **_kw): return None

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def __init__(self):
            self.held: set[str] = set()
            self.yaws: list[int] = []
        def is_foreground(self): return True
        def key_down(self, k):
            self.held.add(k)
            if k == "W":
                pos_world[0] += 15.0  # Fly steadily east toward segment end
        def key_up(self, k): self.held.discard(k)
        def move_rel(self, dx, dy):
            assert dy == 0, "ExplorerRouteTask must keep strictly zero vertical pitch!"
            self.yaws.append(dx)
        def emergency_stop(self): self.held.clear()

    def _locate(_img, ts=0.0):
        if "locate" not in order_log:
            order_log.append("locate")
        cx, cy = tf.world_to_canvas(pos_world[0], pos_world[1])
        return SimpleNamespace(region="fls", x=cx, y=cy, heading=90.0, confidence=0.95)

    def _beacon_tp(bid, _pose):
        order_log.append(f"tp:{bid}")
        if bid == "tp_fls_04":
            pos_world[0], pos_world[1] = 0.0, 0.0
        elif bid == "tp_fls_12":
            pos_world[0], pos_world[1] = 200.0, 100.0
        return SimpleNamespace(ok=True, reason="ok")

    mount_calls = []
    mount = SimpleNamespace(
        vision=None,
        ensure_mode=lambda mode: (mount_calls.append(mode), SimpleNamespace(ok=True, reason="ok", state="fly"))[1],
    )

    backend = _Backend()
    task = ExplorerRouteTask(
        hub=_Hub(), locator=SimpleNamespace(locate=_locate, reset=lambda: None),
        backend=backend, route=route, clock=clock, sleep=clock.sleep,
        beacon_teleport_handler=_beacon_tp, mount_controller=mount,
    )
    res = task.run(max_rounds=1, timeout_sec=120.0, stop_event=threading.Event(), resume=False)
    assert res.status == "finished"
    assert res.rounds_completed == 1
    # First action MUST be tp:tp_fls_04 BEFORE any locate call!
    assert order_log[0] == "tp:tp_fls_04"
    assert "tp:tp_fls_12" in order_log
    assert mount_calls == ["fly", "fly"]


def test_explorer_route_3stage_unstick_and_resume_at_segment_1(clock, tmp_path):
    from engine.automation.core.checkpoint import CheckpointStore
    store = CheckpointStore(tmp_path / "cp.db")
    route = _make_fly_route()
    tf = map_transform("fls")
    seen_actions: list[str] = []
    tp_calls: list[str] = []
    pos_world = [200.0, 100.0]
    seq = [0]
    blank = np.zeros((360, 640, 3), dtype=np.uint8)

    class _Hub:
        def wait_next(self, _last, timeout=0.06):
            clock.advance(0.25)
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=clock(), image=blank)
        def latest_jpeg(self, **_kw): return None

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def __init__(self): self.held = set()
        def is_foreground(self): return True
        def key_down(self, k): self.held.add(k)
        def key_up(self, k): self.held.discard(k)
        def move_rel(self, dx, dy): assert dy == 0
        def emergency_stop(self): self.held.clear()

    ticks = [0]
    def _locate(_img, ts=0.0):
        ticks[0] += 1
        # Stay stuck at (200, 100) for first 22 ticks to trigger all 3 unstick phases, then fly through!
        if ticks[0] > 22:
            pos_world[0] += 15.0
        cx, cy = tf.world_to_canvas(pos_world[0], pos_world[1])
        return SimpleNamespace(region="fls", x=cx, y=cy, heading=90.0, confidence=0.95)

    def _beacon_tp(bid, _pose):
        tp_calls.append(bid)
        return SimpleNamespace(ok=True, reason="ok")

    task = ExplorerRouteTask(
        hub=_Hub(), locator=SimpleNamespace(locate=_locate, reset=lambda: None),
        backend=_Backend(), route=route, checkpoints=store, clock=clock, sleep=clock.sleep,
        beacon_teleport_handler=_beacon_tp,
        mount_controller=SimpleNamespace(vision=None, ensure_mode=lambda _m: SimpleNamespace(ok=True, reason="ok", state="fly")),
        on_event=lambda ev, fields: seen_actions.append(fields.get("action", "")) if ev == "flight_input" else None,
    )
    # Save checkpoint at Segment 1 -> must jump straight to Segment 1's beacon without re-running Segment 0!
    store.save(task.task_id, "自动跑图", 30, 40, "SUSPENDED_CHECKPOINT",
               {"routeId": "exp_fly_test", "roundsCompleted": 0, "waypointIndex": 30, "segmentPos": 1})

    res = task.run(max_rounds=1, timeout_sec=120.0, stop_event=threading.Event(), resume=True)
    assert res.status == "finished"
    assert tp_calls == ["tp_fls_12"]
    # Verify all 3 unstick stages fired in order: unstick_backoff -> unstick_climb -> spiral_unstick!
    assert "unstick_backoff" in seen_actions
    assert "unstick_climb" in seen_actions
    assert "spiral_unstick" in seen_actions
    assert seen_actions.index("unstick_backoff") < seen_actions.index("unstick_climb") < seen_actions.index("spiral_unstick")


def test_explorer_route_ignores_noisy_walk_floor_guard_and_avoids_jitter_hover_deadlock(clock):
    route = _make_fly_route()
    tf = map_transform("fls")
    floor_guards: list[dict] = []
    seen_actions: list[str] = []
    pos_world = [0.0, 0.0]
    seq = [0]
    blank = np.zeros((360, 640, 3), dtype=np.uint8)

    class _Hub:
        def wait_next(self, _last, timeout=0.06):
            clock.advance(0.10)
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=clock(), image=blank)
        def latest_jpeg(self, **_kw): return None

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def __init__(self):
            self.held: set[str] = set()
            self.ctrl_pressed = 0
            self.space_pressed = 0
        def is_foreground(self): return True
        def key_down(self, k):
            self.held.add(k)
            if k == "CTRL":
                self.ctrl_pressed += 1
            elif k == "SPACE":
                self.space_pressed += 1
        def key_up(self, k): self.held.discard(k)
        def move_rel(self, dx, dy): assert dy == 0
        def emergency_stop(self): self.held.clear()

    ticks = [0]
    def _locate(_img, ts=0.0):
        ticks[0] += 1
        if ticks[0] <= 25:
            # First 25 ticks: simulate ±0.2m locator jitter while frozen in place (must trigger unstick, NOT 20s freeze!)
            jitter = 0.2 if (ticks[0] % 2 == 0) else -0.2
            cx, cy = tf.world_to_canvas(pos_world[0] + jitter, pos_world[1])
            return SimpleNamespace(region="fls", x=cx, y=cy, heading=270.0, confidence=0.95)
        # Afterward fly smoothly forward 3m/tick (30 m/s) to trigger altitude_debt_repay / low_altitude_trim CTRL!
        pos_world[0] += 3.0
        cx, cy = tf.world_to_canvas(pos_world[0], pos_world[1])
        return SimpleNamespace(region="fls", x=cx, y=cy, heading=0.0, confidence=0.95)

    # Noisy MountVision that keeps falsely reporting "walk" on bright backgrounds!
    noisy_vision = SimpleNamespace(inspect=lambda _img: SimpleNamespace(state="walk", confidence=0.5))
    backend = _Backend()
    task = ExplorerRouteTask(
        hub=_Hub(), locator=SimpleNamespace(locate=_locate, reset=lambda: None),
        backend=backend, route=route, clock=clock, sleep=clock.sleep,
        beacon_teleport_handler=lambda bid, _p: (
            pos_world.__setitem__(0, 0.0 if bid == "tp_fls_04" else 200.0),
            pos_world.__setitem__(1, 0.0 if bid == "tp_fls_04" else 100.0),
            SimpleNamespace(ok=True, reason="ok"),
        )[2],
        mount_controller=SimpleNamespace(vision=noisy_vision, ensure_mode=lambda _m: SimpleNamespace(ok=True, reason="ok", state="fly")),
        on_event=lambda ev, fields: (
            floor_guards.append(fields) if ev == "low_floor_guard"
            else (seen_actions.append(fields.get("action", "")) if ev == "flight_input" else None)
        ),
    )
    res = task.run(max_rounds=1, timeout_sec=120.0, stop_event=threading.Event(), resume=False)
    assert res.status == "finished"
    # Noisy "walk" readings must NEVER trigger low_floor_guard or cancel CTRL into SPACE hops!
    assert floor_guards == []
    assert backend.ctrl_pressed >= 1
    # Jitter-frozen hover during first 25 ticks MUST have triggered 3-stage unstick!
    assert "unstick_backoff" in seen_actions


def test_explorer_route_does_not_skip_segment_when_bright_background_gives_unknown_mount(clock):
    """Exact tp_fls_07 scenario: bright scenery washes out mount HUD to state='unknown' -> pan + SPACE fallback, never skip segment!"""
    route = _make_fly_route()
    tf = map_transform("fls")
    pos_world = [0.0, 0.0]
    seq = [0]
    blank = np.zeros((360, 640, 3), dtype=np.uint8)
    segments_flown: list[int] = []

    class _Hub:
        def wait_next(self, _last, timeout=0.06):
            clock.advance(0.10)
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=clock(), image=blank)
        def latest_jpeg(self, **_kw): return None

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def __init__(self):
            self.held: set[str] = set()
            self.panned = 0
            self.space_fallback = 0
        def is_foreground(self): return True
        def key_down(self, k):
            self.held.add(k)
            if k == "SPACE":
                self.space_fallback += 1
        def key_up(self, k): self.held.discard(k)
        def move_rel(self, dx, dy):
            assert dy == 0
            if abs(dx) >= 200:
                self.panned += 1
        def emergency_stop(self): self.held.clear()

    def _locate(_img, ts=0.0):
        pos_world[0] += 4.0
        cx, cy = tf.world_to_canvas(pos_world[0], pos_world[1])
        return SimpleNamespace(region="fls", x=cx, y=cy, heading=0.0, confidence=0.95)

    # Mount controller always returns state='unknown' timeout (simulating tp_fls_07 sunlit white tent)
    bright_mount = SimpleNamespace(
        vision=None,
        ensure_mode=lambda _m: SimpleNamespace(ok=False, reason="timeout", state="unknown"),
    )
    backend = _Backend()
    task = ExplorerRouteTask(
        hub=_Hub(), locator=SimpleNamespace(locate=_locate, reset=lambda: None),
        backend=backend, route=route, clock=clock, sleep=clock.sleep,
        beacon_teleport_handler=lambda bid, _p: (
            pos_world.__setitem__(0, 0.0 if bid == "tp_fls_04" else 200.0),
            pos_world.__setitem__(1, 0.0 if bid == "tp_fls_04" else 100.0),
            SimpleNamespace(ok=True, reason="ok"),
        )[2],
        mount_controller=bright_mount,
        on_event=lambda ev, fields: segments_flown.append(fields.get("segment")) if ev == "segment_ready" else None,
    )
    res = task.run(max_rounds=1, timeout_sec=120.0, stop_event=threading.Event(), resume=False)
    assert res.status == "finished"
    assert segments_flown == [0, 1], f"Both segments must be flown without skipping, got {segments_flown}"
    assert backend.panned >= 2
    assert backend.space_fallback >= 2


def test_explorer_route_cave_retreat_and_enclosed_trap_teleports_to_next_segment(clock):
    """Enclosed cave roof trap: after 2 climbs fail in same spot, runs cave_retreat (S+CTRL, NO SPACE),
    and if still trapped, breaks out immediately (cave_or_pocket_trap) to next segment without fake optimizer patches."""
    route = _make_fly_route()
    tf = map_transform("fls")
    pos_world = [0.0, 0.0]
    in_seg1 = [False]
    seq = [0]
    blank = np.zeros((360, 640, 3), dtype=np.uint8)
    recover_reasons: list[str] = []
    cave_retreat_keys: list[list[str]] = []
    tp_calls: list[str] = []

    class _Hub:
        def wait_next(self, _last, timeout=0.06):
            clock.advance(0.20)
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=clock(), image=blank)
        def latest_jpeg(self, **_kw): return None

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def __init__(self): self.held: set[str] = set()
        def is_foreground(self): return True
        def key_down(self, k): self.held.add(k)
        def key_up(self, k): self.held.discard(k)
        def move_rel(self, dx, dy): assert dy == 0
        def emergency_stop(self): self.held.clear()

    def _locate(_img, ts=0.0):
        if in_seg1[0]:
            pos_world[0] += 12.0  # Segment 1 flies cleanly to completion
        # Segment 0 stays permanently pinned at (0, 0) inside a cave!
        cx, cy = tf.world_to_canvas(pos_world[0], pos_world[1])
        return SimpleNamespace(region="fls", x=cx, y=cy, heading=90.0, confidence=0.95)

    def _beacon_tp(bid, _pose):
        tp_calls.append(bid)
        if bid == "tp_fls_04":
            pos_world[0], pos_world[1] = 0.0, 0.0
            in_seg1[0] = False
        elif bid == "tp_fls_12":
            pos_world[0], pos_world[1] = 200.0, 100.0
            in_seg1[0] = True
        return SimpleNamespace(ok=True, reason="ok")

    def _on_event(ev, fields):
        if ev == "recovering" and fields.get("reason"):
            recover_reasons.append(str(fields["reason"]))
        elif ev == "flight_input" and fields.get("action") == "cave_retreat":
            cave_retreat_keys.append(list(fields.get("keys", [])))

    task = ExplorerRouteTask(
        hub=_Hub(), locator=SimpleNamespace(locate=_locate, reset=lambda: None),
        backend=_Backend(), route=route, clock=clock, sleep=clock.sleep,
        beacon_teleport_handler=_beacon_tp,
        mount_controller=SimpleNamespace(vision=None, ensure_mode=lambda _m: SimpleNamespace(ok=True, reason="ok", state="fly")),
        on_event=_on_event,
    )
    res = task.run(max_rounds=1, timeout_sec=120.0, stop_event=threading.Event(), resume=False)
    assert res.status == "finished"
    assert tp_calls == ["tp_fls_04", "tp_fls_04", "tp_fls_12"]
    assert not res.detail["coverageComplete"]
    assert [g["segment"] for g in res.detail["coverageGaps"]] == [1]
    assert "cave_retreat" in recover_reasons
    assert "cave_or_pocket_trap" in recover_reasons
    assert cave_retreat_keys, "cave_retreat must emit flight_input frames"
    # During cave_retreat, S must be held and SPACE must NEVER be pressed into the cave roof!
    assert all("S" in ks and "SPACE" not in ks for ks in cave_retreat_keys)
    assert task.optimizer.pending_patches == []


def test_split_subroutes_exist_and_resolve_single_or_composite():
    from pathlib import Path
    from engine.automation.runner import resolve_route_by_id

    cfg = Path("engine/automation/config/routes.json")
    for region, expected_total_segs in (("xysg", 9), ("fls", 8)):
        part_ids = [f"hzr_{region}_part1", f"hzr_{region}_part2", f"hzr_{region}_part3"]
        seg_sum = 0
        for pid in part_ids:
            r = resolve_route_by_id(pid, cfg)
            assert r is not None, f"Missing built-in split sub-route {pid}"
            assert is_explorer_fly_route(r) is True
            assert r.start_teleport_id, f"{pid} must declare its starting teleport beacon"
            assert all(s.teleport_id for s in r.segments)
            seg_sum += len(r.segments)
        assert seg_sum == expected_total_segs

        # Full-map composite via comma-separated IDs
        full = resolve_route_by_id(",".join(part_ids), cfg)
        assert full is not None
        assert is_explorer_fly_route(full) is True
        assert len(full.segments) == expected_total_segs
        assert [s.index for s in full.segments] == list(range(expected_total_segs))
        assert full.start_teleport_id == full.segments[0].teleport_id

        # Arbitrary 2-sub-route subset
        subset = resolve_route_by_id(f"{part_ids[0]},{part_ids[2]}", cfg)
        assert subset is not None
        assert len(subset.segments) == len(resolve_route_by_id(part_ids[0], cfg).segments) + len(resolve_route_by_id(part_ids[2], cfg).segments)


def test_explorer_route_does_not_abort_or_press_ctrl_while_breaking_free_toward_node(clock):
    """Exact log bug from hzr_xysg_part1 seg 2 node 31: after unsticking on a node,
    must NOT press CTRL before clearing that node, and must NOT false-timeout while closing distance fast!"""
    route = _make_fly_route()
    tf = map_transform("fls")
    pos_world = [0.0, 0.0]
    seq = [0]
    blank = np.zeros((360, 640, 3), dtype=np.uint8)
    recover_reasons: list[str] = []
    repay_before_clearing_node1: list[float] = []

    class _Hub:
        def wait_next(self, _last, timeout=0.06):
            clock.advance(0.25)
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=clock(), image=blank)
        def latest_jpeg(self, **_kw): return None

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def __init__(self): self.held: set[str] = set()
        def is_foreground(self): return True
        def key_down(self, k): self.held.add(k)
        def key_up(self, k): self.held.discard(k)
        def move_rel(self, dx, dy): assert dy == 0
        def emergency_stop(self): self.held.clear()

    ticks = [0]
    def _locate(_img, ts=0.0):
        ticks[0] += 1
        # Stay stuck on node 1 for ~7s (28 ticks) so unstick climb runs, then fly slowly (1.0m/tick = 4 m/s)
        # taking > 5s to clear node 1 -> altitude_debt_repay MUST wait until node 1 is actually cleared!
        if ticks[0] > 28:
            pos_world[0] += 1.0
        cx, cy = tf.world_to_canvas(pos_world[0], pos_world[1])
        return SimpleNamespace(region="fls", x=cx, y=cy, heading=90.0, confidence=0.95)

    def _on_event(ev, f):
        if ev == "recovering" and f.get("reason"):
            recover_reasons.append(str(f["reason"]))
        elif ev == "flight_input" and f.get("action") == "altitude_debt_repay" and pos_world[0] < 20.0:
            repay_before_clearing_node1.append(pos_world[0])

    task = ExplorerRouteTask(
        hub=_Hub(), locator=SimpleNamespace(locate=_locate, reset=lambda: None),
        backend=_Backend(), route=route, clock=clock, sleep=clock.sleep,
        beacon_teleport_handler=lambda bid, _p: (
            pos_world.__setitem__(0, 0.0 if bid == "tp_fls_04" else 200.0),
            pos_world.__setitem__(1, 0.0 if bid == "tp_fls_04" else 100.0),
            SimpleNamespace(ok=True, reason="ok"),
        )[2],
        mount_controller=SimpleNamespace(vision=None, ensure_mode=lambda _m: SimpleNamespace(ok=True, reason="ok", state="fly")),
        on_event=_on_event,
    )
    res = task.run(max_rounds=1, timeout_sec=120.0, stop_event=threading.Event(), resume=False)
    assert res.status == "finished"
    assert "cave_or_pocket_trap" not in recover_reasons
    # Must NOT trigger altitude_debt_repay before actually clearing node 1!
    assert repay_before_clearing_node1 == []





