"""Tests for self-iterating adaptive escape memory (EscapeMemory + Navigator V2 + AutoShinyTask)."""

from __future__ import annotations

from engine.automation.core.escape_memory import (
    EscapeMemory,
    MIN_SPOT_STALL_SEC,
    SHINY_DEFAULT_BASE_STALL_SEC,
)
from engine.automation.core.navigator import Navigator, Pose, Route, RouteSegment, Waypoint
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub


def test_escape_memory_advances_stall_time_iteratively_and_persists(tmp_path):
    store = tmp_path / "escape_memory.json"
    events: list[tuple[str, dict]] = []
    mem = EscapeMemory(store, on_event=lambda ev, f: events.append((ev, f)))

    # Initial unlearned hint on shiny walk segment uses shiny default base (6.5s), not 12.0s.
    h0 = mem.query_hint(
        route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
        mode="walk", world=(100.0, 200.0), base_stall_sec=12.0, is_shiny_walk=True,
    )
    assert h0.stall_sec == SHINY_DEFAULT_BASE_STALL_SEC
    assert h0.preferred_action is None

    # Pass 1: waited 6.5s, tried jump -> backoff_detour(A) -> walk_spiral_climb (succeeded!)
    mem.begin_episode(
        route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
        mode="walk", world=(100.0, 200.0), now=10.0, waited_sec=6.5, threshold_used=h0.stall_sec,
        base_stall_sec=12.0, is_shiny_walk=True, goal_key=(4, 2), goal_dist=18.0,
    )
    mem.record_action("jump", now=10.1)
    mem.record_action("backoff_detour", side="A", now=14.0)
    mem.record_action("walk_spiral_climb", side="D", now=18.0)

    # Not yet broken through (distance barely changed)
    assert mem.observe_progress(
        route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
        mode="walk", world=(100.5, 200.2), now=19.0, stalled_sec=0.2,
        goal_key=(4, 2), goal_dist=17.5, round_idx=0,
    ) is None

    # Breaks through! Distance shrinks by > 2.0m
    res1 = mem.observe_progress(
        route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
        mode="walk", world=(105.0, 200.0), now=21.5, stalled_sec=0.0,
        goal_key=(4, 2), goal_dist=13.0, round_idx=0,
    )
    assert res1 is not None
    assert res1["winningAction"] == "walk_spiral_climb"
    assert res1["nextStallSec"] < h0.stall_sec
    assert store.exists()
    assert any(ev == "escape_memory_learned" and "提前至" in f.get("message", "") for ev, f in events)

    # Reload from disk into a fresh EscapeMemory (simulates app restart)
    mem2 = EscapeMemory(store)
    h1 = mem2.query_hint(
        route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
        mode="walk", world=(102.0, 201.0), base_stall_sec=12.0, is_shiny_walk=True,
    )
    assert h1.is_learned is True
    assert h1.stall_sec == res1["nextStallSec"]
    assert h1.preferred_action == "walk_spiral_climb"

    # Pass 2 & Pass 3 keep advancing earlier and clamp safely at MIN_SPOT_STALL_SEC (1.8s)
    prev_stall = h1.stall_sec
    for idx in range(4):
        hint = mem2.query_hint(
            route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
            mode="walk", world=(100.5, 200.5), base_stall_sec=12.0, is_shiny_walk=True,
        )
        mem2.begin_episode(
            route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
            mode="walk", world=(100.5, 200.5), now=50.0 + idx * 20, waited_sec=hint.stall_sec,
            threshold_used=hint.stall_sec, base_stall_sec=12.0, is_shiny_walk=True,
            goal_key=(4, 2), goal_dist=18.0, matched_spot_id=hint.spot_id,
            preferred_tried=hint.preferred_action,
        )
        mem2.record_action("walk_spiral_climb", side="D", now=50.1 + idx * 20)
        upd = mem2.observe_progress(
            route_id="xysg_butterfly_shiny", region="xysg", segment_index=4, waypoint_index=85,
            mode="walk", world=(106.0, 200.0), now=53.0 + idx * 20, stalled_sec=0.0,
            goal_key=(4, 3), goal_dist=8.0, round_idx=idx + 1,
        )
        assert upd is not None
        assert upd["nextStallSec"] <= prev_stall
        assert upd["nextStallSec"] >= MIN_SPOT_STALL_SEC
        prev_stall = upd["nextStallSec"]
    assert prev_stall == MIN_SPOT_STALL_SEC


def test_escape_memory_demotes_failed_shortcut_and_relaxes_on_smooth_passes(tmp_path):
    store = tmp_path / "escape_memory.json"
    mem = EscapeMemory(store)
    mem.begin_episode(
        route_id="r1", region="xysg", segment_index=1, waypoint_index=10,
        mode="walk", world=(50.0, 60.0), now=1.0, waited_sec=6.0, threshold_used=6.0,
        base_stall_sec=12.0, is_shiny_walk=True, goal_key=(1, 1), goal_dist=12.0,
    )
    mem.record_action("backoff_detour", side="D", now=1.1)
    upd = mem.observe_progress(
        route_id="r1", region="xysg", segment_index=1, waypoint_index=10,
        mode="walk", world=(55.0, 60.0), now=3.0, stalled_sec=0.0,
        goal_key=(1, 1), goal_dist=7.0, round_idx=0,
    )
    assert upd is not None
    learned_stall = upd["nextStallSec"]

    # Next time preferred shortcut fails and triggers node skip -> preferred_action demoted!
    hint = mem.query_hint(
        route_id="r1", region="xysg", segment_index=1, waypoint_index=10,
        mode="walk", world=(50.0, 60.0), base_stall_sec=12.0, is_shiny_walk=True,
    )
    assert hint.preferred_action == "backoff_detour"
    assert hint.preferred_side == "D"
    mem.begin_episode(
        route_id="r1", region="xysg", segment_index=1, waypoint_index=10,
        mode="walk", world=(50.0, 60.0), now=20.0, waited_sec=hint.stall_sec,
        threshold_used=hint.stall_sec, base_stall_sec=12.0, is_shiny_walk=True,
        goal_key=(1, 1), goal_dist=12.0, matched_spot_id=hint.spot_id,
        preferred_tried=hint.preferred_action,
    )
    mem.record_action("backoff_detour", side="D", now=20.1)
    mem.record_failure("goal_node_skip", now=24.0)

    hint_after = mem.query_hint(
        route_id="r1", region="xysg", segment_index=1, waypoint_index=10,
        mode="walk", world=(50.0, 60.0), base_stall_sec=12.0, is_shiny_walk=True,
    )
    assert hint_after.preferred_action is None

    # 3 consecutive smooth passes gently relax threshold
    for r in range(1, 4):
        mem.observe_progress(
            route_id="r1", region="xysg", segment_index=1, waypoint_index=10,
            mode="walk", world=(50.0, 60.0), now=100.0 + r * 10, stalled_sec=0.1,
            goal_key=(1, 1), goal_dist=9.0, round_idx=r,
        )
    hint_relaxed = mem.query_hint(
        route_id="r1", region="xysg", segment_index=1, waypoint_index=10,
        mode="walk", world=(50.0, 60.0), base_stall_sec=12.0, is_shiny_walk=True,
    )
    assert hint_relaxed.stall_sec > learned_stall


def test_navigator_v2_uses_learned_earlier_stall_and_direct_spiral_climb_shortcut(tmp_path):
    """End-to-end Navigator V2 test: round 1 learns walk_spiral_climb at a stuck cliff spot;
    round 2 triggers escape earlier and directly returns escape='walk_spiral_climb'."""
    store = tmp_path / "escape_memory.json"
    seg = RouteSegment(
        index=0, mode="walk", action="scan_and_fight",
        waypoints=[Waypoint(2000.0, 3000.0), Waypoint(2050.0, 3000.0), Waypoint(2120.0, 3000.0)],
    )
    route = Route("xysg_butterfly_shiny", "蝴蝶", "xysg", list(seg.waypoints),
                  loop=True, type="shiny", segments=[seg], is_v2=True, start_teleport_id="1001004")

    # Round 1: default shiny base (6.5s) stalls at (2005, 3000) -> jump -> spiral succeeds
    mem1 = EscapeMemory(store)
    nav1 = Navigator(control_v2=True)
    nav1.set_route(route)
    nav1.escape_memory = mem1

    t = 0.0
    nav1.update(Pose(2005.0, 3000.0, 0.0, t, 1.0), None, t)
    # At t=4.5s, unlearned shiny walk hasn't stalled yet (6.5s default)
    t = 4.5
    cmd_wait = nav1.update(Pose(2005.0, 3000.0, 0.0, t, 1.0), None, t)
    assert cmd_wait.escape is None
    # At t=6.6s, first escape fires!
    t = 6.6
    cmd_esc = nav1.update(Pose(2005.0, 3000.0, 0.0, t, 1.0), None, t)
    assert cmd_esc.escape == "jump"
    mem1.record_action("jump", now=t)
    # Suppose later in this episode walk_spiral_climb ran and broke through toward (2040, 3000)
    mem1.record_action("walk_spiral_climb", side="A", now=t + 2.0)
    t = 10.0
    nav1.update(Pose(2040.0, 3000.0, 0.0, t, 1.0), None, t)
    assert mem1.learned_updates == 1

    # Round 2 (fresh Navigator + reloaded EscapeMemory from disk):
    # At the same stuck spot, triggers MUCH earlier (~4.2s) AND directly requests walk_spiral_climb!
    mem2 = EscapeMemory(store)
    nav2 = Navigator(control_v2=True)
    nav2.set_route(route)
    nav2.escape_memory = mem2

    nav2.update(Pose(2006.0, 3000.0, 0.0, 0.0, 1.0), None, 0.0)
    cmd_early = nav2.update(Pose(2006.0, 3000.0, 0.0, 4.5, 1.0), None, 4.5)
    assert cmd_early.escape == "walk_spiral_climb"
    assert cmd_early.extra["effective_stall_sec"] <= 4.5


def test_auto_shiny_task_wires_escape_memory_path(clock, tmp_path):
    store = tmp_path / "escape_memory.json"
    seg = RouteSegment(
        index=0, mode="walk", action="scan_and_fight",
        waypoints=[Waypoint(2000.0, 3000.0), Waypoint(2050.0, 3000.0)],
    )
    route = Route("xysg_butterfly_shiny", "蝴蝶", "xysg", list(seg.waypoints),
                  loop=True, type="shiny", segments=[seg], is_v2=True, start_teleport_id="1001004")
    task = AutoShinyTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda _c, _ts: Fix(2000.0, 3000.0, 0.0)),
        backend=FakeBackend(),
        route=route,
        clock=clock,
        sleep=clock.sleep,
        mode="clear",
        control_v2=True,
        escape_memory_path=str(store),
    )
    assert task.escape_memory.store_path == store
    assert task.navigator.escape_memory is task.escape_memory


def test_walk_learned_stall_never_shrinks_fly_segment_and_fly_gets_two_escapes(tmp_path):
    """Reproduces live bug in 1798487451466-1.jsonl (wp 161): walk segments learned
    route_stall=3.5s, which must NEVER shrink a fly segment's 12.0s stall timer or
    escalate straight to teleport after a single backoff_climb_turn."""
    store = tmp_path / "escape_memory.json"
    mem = EscapeMemory(store)
    # Simulate walk segments tightening route stall down to 3.5s
    for k in range(6):
        mem.begin_episode(
            route_id="xysg_butterfly_backup1_shiny", region="xysg", segment_index=k, waypoint_index=20 + k * 10,
            mode="walk", world=(100.0 + k * 30.0, 200.0), now=10.0 + k * 20, waited_sec=5.0,
            threshold_used=6.5, base_stall_sec=12.0, is_shiny_walk=True,
            goal_key=(k, 1), goal_dist=15.0,
        )
        mem.record_action("jump", now=10.1 + k * 20)
        mem.observe_progress(
            route_id="xysg_butterfly_backup1_shiny", region="xysg", segment_index=k, waypoint_index=20 + k * 10,
            mode="walk", world=(105.0 + k * 30.0, 200.0), now=12.0 + k * 20, stalled_sec=0.0,
            goal_key=(k, 1), goal_dist=10.0, round_idx=0,
        )

    # Walk hint is tightened (<= 4.5s), while FLY hint stays full 12.0s (and >= 7.0s on escalation)!
    h_walk = mem.query_hint(
        route_id="xysg_butterfly_backup1_shiny", region="xysg", segment_index=9, waypoint_index=150,
        mode="walk", world=(500.0, 500.0), base_stall_sec=12.0, is_shiny_walk=True,
    )
    h_fly0 = mem.query_hint(
        route_id="xysg_butterfly_backup1_shiny", region="xysg", segment_index=11, waypoint_index=161,
        mode="fly", world=(500.0, 500.0), base_stall_sec=12.0, is_shiny_walk=False, escape_level=0,
    )
    h_fly1 = mem.query_hint(
        route_id="xysg_butterfly_backup1_shiny", region="xysg", segment_index=11, waypoint_index=161,
        mode="fly", world=(500.0, 500.0), base_stall_sec=12.0, is_shiny_walk=False, escape_level=2,
    )
    assert h_walk.stall_sec <= 4.5
    assert h_fly0.stall_sec == 12.0
    assert h_fly1.stall_sec >= 7.0

    # Verify Navigator V2 on a fly leg gives TWO opposite-side strafe escapes before teleport
    seg_fly = RouteSegment(
        index=11, mode="fly", action="move",
        waypoints=[Waypoint(1590.0, 4010.0), Waypoint(1680.0, 4080.0), Waypoint(1760.0, 4150.0)],
    )
    route = Route("xysg_butterfly_backup1_shiny", "蝴蝶备用1", "xysg", list(seg_fly.waypoints),
                  loop=True, type="shiny", segments=[seg_fly], is_v2=True)
    nav = Navigator(control_v2=True)
    nav.set_route(route)
    nav.escape_memory = mem
    nav.update(Pose(1590.0, 4010.0, 45.0, 0.0, 1.0), None, 0.0)
    # At 4.0s on fly leg: must NOT stall yet!
    c_early = nav.update(Pose(1590.0, 4010.0, 45.0, 4.0, 1.0), None, 4.0)
    assert c_early.escape is None
    assert c_early.extra["fly_keys"] == ["A"]
    right = nav.update(Pose(1590.0, 4010.0, 45.0, 5.8, 1.0), None, 5.8)
    assert right.extra["fly_keys"] == ["D"] and right.escape is None
    # At 12.5s: 1st fly escape -> strafe (backoff_climb_turn), NOT teleport
    c1 = nav.update(Pose(1590.0, 4010.0, 45.0, 18.5, 1.0), None, 18.5)
    assert c1.escape in ("strafe_left", "strafe_right")
    # Reset progress as strafe_tick does; 7.5s later -> 2nd fly escape is OPPOSITE strafe, STILL NOT teleport!
    nav.reset_progress(Pose(1590.0, 4010.0, 45.0, 21.0, 1.0), 21.0)
    c2 = nav.update(Pose(1590.0, 4010.0, 45.0, 28.5, 1.0), None, 28.5)
    assert c2.escape in ("strafe_left", "strafe_right")
    assert c2.escape != c1.escape
    # Only on 3rd failure does it escalate to teleport (which auto_route then converts to segment skip!)
    nav.reset_progress(Pose(1590.0, 4010.0, 45.0, 31.0, 1.0), 31.0)
    c3 = nav.update(Pose(1590.0, 4010.0, 45.0, 38.5, 1.0), None, 38.5)
    assert c3.escape == "teleport"
