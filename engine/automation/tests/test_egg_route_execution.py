"""Regression tests for executing user-recorded Kibo egg routes end-to-end."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from engine.automation.core.contracts import map_transform
from engine.automation.core.navigator import Navigator, Pose, Route, RouteSegment, Waypoint
from engine.automation.core.route_policy import is_egg_route
from engine.automation.tasks.route_actions import CollectAction


def _make_egg_route() -> Route:
    tf = map_transform("xysg")
    # Reproduces real user route xysg_egg_a11i8i0: segment 0 starts 52.6m north of tp_xysg_01.
    w0 = (-227.5, -559.7)
    pts0 = [
        Waypoint(*tf.world_to_canvas(w0[0] - i * 1.5, w0[1] + i * 0.5))
        for i in range(4)
    ]
    pts1 = [
        Waypoint(*tf.world_to_canvas(w0[0] - 4.5 - i * 6.0, w0[1] + 1.5 + i * 2.0))
        for i in range(6)
    ]
    segs = (
        RouteSegment(index=0, mode="walk", action="move", waypoints=tuple(pts0)),
        RouteSegment(index=1, mode="fly", action="collect", waypoints=tuple(pts1)),
    )
    return Route(
        id="xysg_egg_a11i8i0",
        name="新芽山谷·奇波蛋路线 1",
        region="xysg",
        waypoints=tuple(pts0 + pts1),
        loop=False,
        type="route",
        start_teleport_id="tp_xysg_01",
        segments=segs,
    )


def test_is_egg_route_matches_recorded_egg_routes_only():
    r = _make_egg_route()
    assert is_egg_route(r) is True
    assert is_egg_route(SimpleNamespace(id="xysg_egg_a17zmx0", name="新芽山谷·奇波蛋路线 2", type="route", segments=())) is True
    assert is_egg_route(SimpleNamespace(id="xysg_egg_shiny", name="奇波蛋刷闪", type="shiny", segments=())) is False
    assert is_egg_route(SimpleNamespace(id="chest_xysg_122", name="新芽山谷宝箱", type="route", segments=())) is False


def test_walk_approach_53m_from_start_beacon_never_falsely_stalls():
    """Walking 52.6m from tp_xysg_01 to seg[0].waypoints[0] closes cross_track steadily
    over ~10s and must NOT trigger a 6s false stall."""
    route = _make_egg_route()
    tf = map_transform("xysg")
    clk = [0.0]
    nav = Navigator(clock=lambda: clk[0], control_v2=True)
    nav.set_route(route)

    # Start at tp_xysg_01 spawn (~52.6m away from seg[0].waypoints[0])
    start_w = (-220.0, -611.9)
    goal_w = (-227.5, -559.7)
    steps = 45
    stalled_escapes = []
    for i in range(steps):
        clk[0] = i * 0.25  # 11.25 seconds total (> 6.0s stall_sec!)
        frac = min(1.0, i / float(steps - 1))
        wx = start_w[0] + (goal_w[0] - start_w[0]) * frac
        wy = start_w[1] + (goal_w[1] - start_w[1]) * frac
        cx, cy = tf.world_to_canvas(wx, wy)
        pose = Pose(cx, cy, 270.0, clk[0], 1.0)
        cmd = nav.update(pose, SimpleNamespace(seq=i + 1), clk[0], camera_deg=270.0, camera_quality=0.9)
        if cmd.escape is not None:
            stalled_escapes.append((i, clk[0], cmd.escape))

    assert stalled_escapes == [], f"Unexpected false stalls while closing 53m start approach: {stalled_escapes}"
    assert nav.progress.cross_track < 3.0


def test_collect_action_on_egg_route_dismisses_reward_and_skips_mimic_watch():
    route = _make_egg_route()
    clk = [0.0]
    events = []
    clicks = []
    taps = []

    def sleep(dt: float):
        clk[0] += dt

    picked = [False]
    def recognize_region(img, roi, **kw):
        # Reward banner ROI (center screen, x1 < 0.40) vs right-side [F] prompt ROI (x1 >= 0.50)
        if roi[0] < 0.40:
            txt = "获得物品 点击下方空白处关闭" if picked[0] else ""
        else:
            txt = "" if picked[0] else "神秘的蛋"
        return SimpleNamespace(lines=[{"text": txt, "score": 0.95}] if txt else [])

    def tap_key(k, hold=0.06):
        taps.append(k)
        if k == "F":
            picked[0] = True

    backend = SimpleNamespace(
        tap_key=tap_key,
        click_normalized=lambda x, y, button="left", hold=0.05: clicks.append((x, y)),
        keyguard=SimpleNamespace(release_all=lambda: None),
    )
    mount = SimpleNamespace(
        toggle_key="T",
        ensure_mode=Mock(return_value=SimpleNamespace(ok=True, reason="ok", state="walk")),
    )
    ocr = SimpleNamespace(recognize_region=recognize_region)
    fake_frame = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    task = SimpleNamespace(
        route=route,
        nav_cfg={"collect": {"min_taps": 2, "chest_clear_sec": 0.5, "mimic_wait_sec": 3.0}},
        backend=backend,
        mount_controller=mount,
        ocr=ocr,
        clock=lambda: clk[0],
        sleep=sleep,
        _release_motion=lambda: None,
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _latest_frame=lambda ctx, timeout=0.025: fake_frame,
    )

    act = CollectAction(task)
    # Mock visual F keycap: present only on first tick, then gone once reward popup opens.
    f_states = iter([True, False, False, False, False, False, False])
    act.detector.detect_multi_row_f_prompt = lambda img: SimpleNamespace(present=next(f_states, False))

    assert act.start(SimpleNamespace(pose=None), route.segments[1]) == "started"
    assert act.is_egg_route is True
    # Confirm ensure_mode("walk", from_fly=True) was used for fly+collect segment!
    mount.ensure_mode.assert_called_once_with("walk", from_fly=True)

    outcome = None
    for _ in range(30):
        clk[0] += 0.25
        outcome = act.tick(SimpleNamespace(pose=None))
        if outcome is not None:
            break

    assert outcome == "done"
    assert act.phase == "interact"  # Never enters chest mimic_watch!
    assert "F" in taps
    assert clicks and clicks[0] == (0.50, 0.94), f"Expected egg reward banner dismiss click, got {clicks}"
    assert any(kw.get("reason") == "egg_collected" and kw.get("eggConfirmed") is True for _, kw in events)


def test_prepare_egg_route_collapses_walk_stubs_preserves_teleports_and_simplifies_fly():
    from engine.automation.core.egg_route_prep import prepare_egg_route

    tf = map_transform("xysg")
    # Stub 0 (5m walk with start_tp) -> Fly 1 (20 dense points) -> Walk Collect 2
    # -> Stub 3 (6m walk with mid-route teleport 1001003) -> Fly 4 (15 dense points) -> Walk Collect 5
    w_stub0 = tuple(Waypoint(*tf.world_to_canvas(-220.0, -610.0 + i * 1.0)) for i in range(6))
    w_fly1 = tuple(Waypoint(*tf.world_to_canvas(-220.0, -600.0 + i * 2.5)) for i in range(20))
    w_col2 = tuple(Waypoint(*tf.world_to_canvas(-220.0, -550.0 + i * 0.5)) for i in range(3))
    w_stub3 = tuple(Waypoint(*tf.world_to_canvas(68.0, -462.0 + i * 1.2)) for i in range(6))
    w_fly4 = tuple(Waypoint(*tf.world_to_canvas(68.0, -455.0 + i * 3.0)) for i in range(15))
    w_col5 = tuple(Waypoint(*tf.world_to_canvas(68.0, -410.0 + i * 0.5)) for i in range(3))

    segs = (
        RouteSegment(index=0, mode="walk", action="move", waypoints=w_stub0),
        RouteSegment(index=1, mode="fly", action="move", waypoints=w_fly1),
        RouteSegment(index=2, mode="walk", action="collect", waypoints=w_col2),
        RouteSegment(index=3, mode="walk", action="move", waypoints=w_stub3, teleport_id="1001003"),
        RouteSegment(index=4, mode="fly", action="move", waypoints=w_fly4),
        RouteSegment(index=5, mode="walk", action="collect", waypoints=w_col5),
    )
    raw = Route(
        id="xysg_egg_test_prep",
        name="新芽山谷·奇波蛋路线测试",
        region="xysg",
        waypoints=tuple(w for s in segs for w in s.waypoints),
        loop=False,
        type="route",
        start_teleport_id="tp_xysg_07",
        segments=list(segs),
        is_v2=True,
    )

    prepped = prepare_egg_route(raw)
    assert prepped.is_v2 is True
    out_segs = prepped.ordered_segments()
    # Both short walk stubs (seg 0 and seg 3) are collapsed into the following fly segments!
    assert len(out_segs) == 4
    assert [(s.mode, s.action, s.teleport_id) for s in out_segs] == [
        ("fly", "move", None),
        ("walk", "collect", None),
        ("fly", "move", "1001003"),
        ("walk", "collect", None),
    ]
    # Dense 20-pt fly segment was simplified while preserving exact start and end!
    assert len(out_segs[0].waypoints) < len(w_fly1)
    assert out_segs[0].waypoints[0] == w_fly1[0]
    assert out_segs[0].waypoints[-1] == w_fly1[-1]


def test_egg_route_enables_trusty_walk_spiral_climb_escape():
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tasks.route_safety import RouteSafetyController

    route = _make_egg_route()
    seg0 = route.segments[0]
    task = SimpleNamespace(
        route=route,
        mount_controller=SimpleNamespace(ensure_mode=Mock(return_value=SimpleNamespace(ok=True))),
        nav_cfg={"stuck": {"strafe_keys": ["A", "D"], "strafe_hold_sec": 0.6}},
        navigator=SimpleNamespace(rounds_completed=0, index=1),
        v2=SimpleNamespace(current_segment=lambda ctx: seg0),
    )
    ctx = RouteContext(pose=object(), strafe_key="A", prepared_segment_key=(0, 0))
    safety = RouteSafetyController(task)
    assert safety.try_spiral_climb_escape(ctx) is True
    assert ctx.force_spiral_climb is True
    # 2nd attempt flips strafe side for opposite-direction higher spiral
    assert safety.try_spiral_climb_escape(ctx) is True
    assert ctx.strafe_key == "D"
    assert safety.try_spiral_climb_escape(ctx) is False


def test_egg_reward_screen_confirms_pickup_without_task_ocr_and_popup_guard_label(monkeypatch):
    from engine.automation.perception import popup_guard
    from engine.automation.tasks import route_actions

    route = _make_egg_route()
    clk = [0.0]
    events = []
    clicks = []
    taps = []
    picked = [False]

    def tap_key(k, hold=0.06):
        taps.append(k)
        if k == "F":
            picked[0] = True

    def click_norm(x, y, button="left", hold=0.05):
        clicks.append((x, y))
        picked[0] = False  # clicking dismisses the blurred reward modal

    # Mock blurred modal backdrop & popup_guard detection (task.ocr is None like real AutoRouteTask!)
    monkeypatch.setattr(route_actions, "_is_blurred_modal_backdrop", lambda img: picked[0])
    monkeypatch.setattr(
        route_actions,
        "detect_daily_reward_popup",
        lambda img, ocr=None: popup_guard.PopupMatch("reward_header", "获得", (0.50, 0.86), 0.96) if picked[0] else None,
    )

    fake_frame = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    task = SimpleNamespace(
        route=route,
        nav_cfg={"collect": {"min_taps": 2, "chest_clear_sec": 0.5, "mimic_wait_sec": 3.0}},
        backend=SimpleNamespace(
            tap_key=tap_key,
            click_normalized=click_norm,
            keyguard=SimpleNamespace(release_all=lambda: None),
        ),
        mount_controller=SimpleNamespace(
            toggle_key="T",
            ensure_mode=Mock(return_value=SimpleNamespace(ok=True, reason="ok", state="walk")),
        ),
        ocr=None,  # real AutoRouteTask has no task.ocr!
        clock=lambda: clk[0],
        sleep=lambda dt: clk.__setitem__(0, clk[0] + dt),
        _release_motion=lambda: None,
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _latest_frame=lambda ctx, timeout=0.025: fake_frame,
    )

    act = CollectAction(task)
    act.detector.detect_multi_row_f_prompt = lambda img: SimpleNamespace(present=not picked[0])
    assert act.start(SimpleNamespace(pose=None), route.segments[1]) == "started"

    outcome = None
    for _ in range(15):
        clk[0] += 0.25
        outcome = act.tick(SimpleNamespace(pose=None))
        if outcome is not None:
            break

    assert outcome == "done"
    assert act.egg_reward_confirmed is True
    assert task._eggs_picked_count == 1
    assert clicks == [(0.50, 0.86)]
    assert any(kw.get("eggConfirmed") is True and kw.get("eggsPicked") == 1 for _, kw in events)

    # Verify popup_guard no longer mislabels "获得" as "月卡/领奖弹窗"
    assert popup_guard._popup_display_name(popup_guard.PopupMatch("reward_header", "获得", (0.5, 0.86), 0.9)) == "获得物品/领蛋画面"
    assert popup_guard._popup_display_name(popup_guard.PopupMatch("monthly_card", "月卡", (0.5, 0.86), 0.9)) == "月卡/签到弹窗"


def test_egg_collect_triggers_at_1_4m_nest_collision_instead_of_stalling():
    """Reproduces real log 1798633893509-17 L152: standing 1.42m from an egg nest must
    trigger reached_segment_end -> CollectAction instead of stalling and teleporting away."""
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tasks.route_v2 import RouteV2Support

    tf = map_transform("xysg")
    w_start = (-100.0, -200.0)
    w_egg = (-100.0, -195.0)
    pts = [Waypoint(*tf.world_to_canvas(*w_start)), Waypoint(*tf.world_to_canvas(*w_egg))]
    seg = RouteSegment(index=0, mode="walk", action="collect", waypoints=pts)
    route = Route(
        id="xysg_egg_reach_test",
        name="新芽山谷·蛋点触发测试",
        region="xysg",
        waypoints=list(pts),
        loop=False,
        type="route",
        segments=[seg],
        is_v2=True,
    )
    nav = Navigator(control_v2=True)
    nav.set_route(route)
    # Place player 1.42m short of the egg nest
    p_near = tf.world_to_canvas(-100.0, -196.42)
    pose = Pose(p_near[0], p_near[1], 0.0, 1.0, 1.0)
    nav.update(pose, SimpleNamespace(seq=1), 1.0, camera_deg=0.0, camera_quality=0.9)

    task = SimpleNamespace(
        route=route,
        navigator=nav,
        control_v2=True,
        nav_cfg={"round005": {}, "follow": {"arrival_radius": 20.0}},
        route_cfg={},
    )
    v2 = RouteV2Support(task)
    v2._ensure_flight = lambda: None
    ctx = RouteContext(pose=pose, prepared_segment_key=(0, 0))
    assert v2.reached_segment_end(ctx) == 0


def test_prepare_collection_route_cleans_chest_route_and_triggers_collect_at_1_2m():
    from engine.automation.core.egg_route_prep import prepare_collection_route
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tasks.route_v2 import RouteV2Support

    tf = map_transform("fls")
    stub = [Waypoint(*tf.world_to_canvas(0.0, 0.0)), Waypoint(*tf.world_to_canvas(5.0, 0.0))]
    fly = [Waypoint(*tf.world_to_canvas(5.0 + i * 3.0, 0.0)) for i in range(15)]
    col = [Waypoint(*tf.world_to_canvas(47.0, 0.0)), Waypoint(*tf.world_to_canvas(52.0, 0.0))]
    raw = Route(
        id="fls_chest_full_51",
        name="弗利斯·全图随机宝箱整合（51箱全覆盖精修版）",
        region="fls",
        waypoints=stub + fly + col,
        loop=False,
        type="route",
        start_teleport_id="tp_fls_02",
        segments=[
            RouteSegment(index=0, mode="walk", action="move", waypoints=stub, teleport_id="tp_fls_07"),
            RouteSegment(index=1, mode="fly", action="move", waypoints=fly),
            RouteSegment(index=2, mode="walk", action="collect", waypoints=col),
        ],
        is_v2=True,
    )
    prepped = prepare_collection_route(raw)
    assert prepped.is_v2 is True
    segs = prepped.ordered_segments()
    assert len(segs) == 2
    assert segs[0].mode == "fly" and segs[0].teleport_id == "tp_fls_07"
    assert len(segs[0].waypoints) < len(fly)

    # Verify chest walk/collect triggers cleanly at 1.20m (inside 2.5m [F] range, outside chest collision)
    col_route = Route(
        id="chest_fls_123",
        name="每日随机宝箱 · 弗利斯城邦（51点）",
        region="fls",
        waypoints=col,
        loop=False,
        type="route",
        segments=[RouteSegment(index=0, mode="walk", action="collect", waypoints=col)],
        is_v2=True,
    )
    nav = Navigator(control_v2=True)
    nav.set_route(col_route)
    p_near = tf.world_to_canvas(50.80, 0.0)
    pose = Pose(p_near[0], p_near[1], 0.0, 1.0, 1.0)
    nav.update(pose, SimpleNamespace(seq=1), 1.0, camera_deg=0.0, camera_quality=0.9)
    task = SimpleNamespace(
        route=col_route,
        navigator=nav,
        control_v2=True,
        nav_cfg={"round005": {}, "follow": {"arrival_radius": 20.0}},
        route_cfg={},
    )
    v2 = RouteV2Support(task)
    v2._ensure_flight = lambda: None
    ctx = RouteContext(pose=pose, prepared_segment_key=(0, 0))
    assert v2.reached_segment_end(ctx) == 0




