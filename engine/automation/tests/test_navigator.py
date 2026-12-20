from __future__ import annotations

import math

import numpy as np
import pytest

from engine.automation.core.config_schema import default_store
from engine.automation.core.navigator import (
    HeadingPid, Navigator, Pose, Route, Waypoint, list_routes, load_route, nearest_beacon, wrap_deg,
)


def line_route(loop=False, points=((0, 0), (200, 0), (400, 0))):
    return Route("t", "直线测试", "xysg", [Waypoint(float(x), float(y)) for x, y in points], loop=loop)


def test_routes_load_from_real_8192_assets():
    routes = list_routes()
    assert len(routes) >= 1
    route = load_route(routes[0].id)
    assert route.canvas_ok if hasattr(route, "canvas_ok") else True
    assert all(0 <= p.x <= 8192 and 0 <= p.y <= 8192 for p in route.waypoints)


def test_missed_waypoint_and_repeated_turn(clock):
    nav = Navigator(clock=clock)
    nav.set_route(line_route())
    nav.update(Pose(0, 0, 0, 0), now=0)
    cmd = nav.update(Pose(265, 0, 45, 1), now=1)
    assert cmd.lookahead == (200, 0) and not cmd.forward and cmd.yaw_delta
    assert not nav.update(Pose(265, 0, 45, 1.1), now=1.1).yaw_delta
    assert nav.update(Pose(265, 0, 180, 1.2), now=1.2).forward


def test_wrap_deg_and_pid(clock):
    assert wrap_deg(190) == pytest.approx(-170)
    assert wrap_deg(-190) == pytest.approx(170)
    pid = HeadingPid({"kp": 0.5, "ki": 0.0, "kd": 0.0, "integral_limit": 10, "output_limit": 100})
    assert pid.update(20, 0.0) == pytest.approx(10)
    assert pid.update(-20, 0.05) == pytest.approx(-10)


def test_pure_pursuit_drives_towards_route(clock):
    nav = Navigator(clock=clock)
    nav.set_route(line_route())
    cmd = nav.update(Pose(0, 0, 0, 0), now=clock())
    # Standing on waypoint 0 already satisfies it, so the follower targets waypoint 1
    # and looks ahead along the segment at (120, 0).
    assert cmd.forward and cmd.target_index == 1
    assert not cmd.finished
    assert cmd.lookahead == (120.0, 0.0)
    bearing = math.degrees(math.atan2(cmd.lookahead[1], cmd.lookahead[0]))
    assert abs(bearing) < 1e-6
    assert cmd.heading_error_deg == pytest.approx(0.0, abs=1e-6)
    # Map Y grows downward: a target below (+Y) is a clockwise/right (+90°) turn.
    nav.set_route(line_route(points=((0, 0), (0, 200))))
    cmd = nav.update(Pose(0, 0, 0, 0), now=clock())
    assert cmd.heading_error_deg == pytest.approx(90.0, abs=1.0)
    assert cmd.yaw_delta > 0


def test_round_completion_for_non_loop_and_loop(clock):
    nav = Navigator(clock=clock)
    nav.set_route(line_route(loop=False))
    for x in (30, 180, 300, 360):
        cmd = nav.update(Pose(float(x), 0, 0, 0), now=clock())
        clock.advance(0.05)
    assert cmd.finished and cmd.round_complete
    assert nav.rounds_completed == 1
    assert nav.update(Pose(370, 0, 0, 0), now=clock()).finished

    nav.set_route(line_route(loop=True))
    assert nav.update(Pose(0, 0, 0, 0), now=clock()).forward
    clock.advance(0.05)
    nav.update(Pose(240, 0, 0, 0), now=clock())
    clock.advance(0.05)
    cmd = nav.update(Pose(360, 0, 0, 0), now=clock())
    assert cmd.round_complete
    assert nav.rounds_completed == 1
    assert nav.index == 0 and not nav.finished


def test_three_level_stuck_escape_escalates_jump_strafe_teleport(clock):
    nav = Navigator(clock=clock)
    nav.set_route(line_route())
    pose = Pose(0, 0, 0, 0)
    cmd = nav.update(pose, now=clock())
    assert cmd.escape is None
    clock.advance(4.1)
    cmd1 = nav.update(pose, now=clock())
    assert cmd1.escape == "jump" and cmd1.escape_level == 1
    nav.reset_progress(pose, clock())
    clock.advance(4.1 + 1.7)
    cmd2 = nav.update(pose, now=clock())
    assert cmd2.escape in ("strafe_left", "strafe_right") and cmd2.escape_level == 2
    nav.reset_progress(pose, clock())
    clock.advance(4.1 + 1.9)
    cmd3 = nav.update(pose, now=clock())
    assert cmd3.escape == "teleport" and cmd3.escape_level == 3


def test_escape_level_resets_after_real_progress(clock):
    nav = Navigator(clock=clock)
    nav.set_route(line_route())
    nav.update(Pose(0, 0, 0, 0), now=clock())
    clock.advance(4.1)
    assert nav.update(Pose(0, 0, 0, 0), now=clock()).escape == "jump"
    nav.reset_progress(Pose(0, 0, 0, 0), clock())
    clock.advance(0.5)
    # Moving 30 px satisfies progress epsilon and clears escalation history.
    cmd = nav.update(Pose(30, 0, 0, 0), now=clock())
    assert not cmd.stuck and cmd.escape is None


def test_notify_relocated_clears_stuck_history(clock):
    nav = Navigator(clock=clock)
    nav.set_route(line_route())
    clock.advance(2.1)
    nav.update(Pose(0, 0, 0, 0), now=clock())
    clock.advance(2.0)
    nav.notify_relocated(Pose(390, 0, 0, clock()))
    cmd = nav.update(Pose(390, 0, 0, 0), now=clock())
    assert cmd.escape is None and not cmd.stuck


def test_heading_estimated_from_movement_when_missing(clock):
    nav = Navigator(clock=clock)
    nav.set_route(line_route(points=((0, 0), (0, 400))))
    nav.update(Pose(0, 0, None, 0), now=clock())
    clock.advance(0.05)
    cmd = nav.update(Pose(0, 30, None, 0), frame=None, now=clock())
    assert nav._heading_est == pytest.approx(90.0, abs=1.0)
    assert abs(cmd.heading_error_deg) < 1.0


def test_nearest_beacon():
    beacons = [{"name": "a", "x": 100, "y": 100}, {"name": "b", "x": 900, "y": 900}]
    chosen = nearest_beacon(beacons, Pose(850, 850))
    assert chosen and chosen["name"] == "b"
    assert nearest_beacon([], Pose(0, 0)) is None
def test_dense_walk_corner_rejoin_and_finish(clock):
    nav = Navigator(clock=clock)
    route = line_route(points=((0, 0), (16, 0), (32, 0), (32, 16), (32, 32)))
    route.is_v2 = True
    nav.set_route(route)
    def step(x, y, t):
        return nav.update(Pose(x, y, 0, t), now=t)
    assert step(0, 0, 0).target_index == 1
    assert step(19, 0, .1).target_index == 2
    assert step(19, 14, .2).lookahead == (19, 0)
    assert step(19, 9, .3).lookahead == (19, 0)
    assert step(19, 4, .4).lookahead == (32, 0)
    assert step(26, 0, .5).target_index == 2
    assert step(32, 0, .6).target_index == 3
    assert not step(32, 16, .7).finished
    assert step(32, 27, .8).finished


def test_dense_walk_cannot_skip_to_return_leg(clock):
    nav = Navigator(clock=clock)
    route = line_route(points=((0, 0), (16, 0), (32, 0), (32, 14), (16, 14), (0, 14)))
    route.is_v2 = True
    nav.set_route(route)
    nav.update(Pose(0, 0, 0, 0), now=0)
    cmd = nav.update(Pose(8, 14, 0, .1), now=.1)
    assert cmd.target_index == 1 and cmd.lookahead == (8, 0)
