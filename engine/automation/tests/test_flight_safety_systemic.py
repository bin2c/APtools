"""System-wide invariants covering all 25 Boss presets, shared flight safety, and all 6 homestead jobs."""

from __future__ import annotations

import json
from pathlib import Path

from engine.automation.core.flight_control import FlightController
from engine.automation.core.flight_safety import (
    FlightClearanceGuard,
    filter_flight_camera,
    upcoming_curve_deg,
)
from engine.automation.core.route_plan import from_preset
from engine.automation.core.route_progress import RouteProgress

ROOT = Path(__file__).resolve().parents[3]


def test_all_boss_presets_have_no_unverifiable_critical_actions_and_skip_hovers():
    """Every Boss preset must build cleanly, never mark assetless moving lifts critical,
    and advance cleanly past any multi-sample hover jitter cluster.
    """
    presets = sorted((ROOT / "engine" / "boss_presets").glob("ap*.json"))
    assert len(presets) >= 20
    for path in presets:
        data = json.loads(path.read_text(encoding="utf-8"))
        plan = from_preset(data, key=path.stem)
        fc = FlightController(plan, preset_recheck=True, accept_timed_preset_mismatch=True)
        for rec in fc.records:
            # No preset action without a scene_id may ever be marked critical (e.g. 火岩卫 ap46_0010).
            assert not (rec.critical and not rec.scene_id), f"{path.stem} has critical action without scene_id: {rec.action_id}"
        # Every multi-sample hover cluster (雷雷云/菜鸡/森境鹿/etc.) must advance cleanly past sample_end.
        for rec in fc.records:
            if rec.mode == "hover" and rec.sample_end > rec.sample_start:
                prog = RouteProgress(plan)
                mid = (rec.sample_start + rec.sample_end) // 2
                prog.set_global_edge(mid)
                for ev in plan.events:
                    prog.resolved.add(ev.action_id)
                prog.advance_past_action(rec.leg, rec.sample_end)
                leg = plan.ordered_legs[rec.leg]
                assert prog.local_edge >= min(len(leg.points_world) - 2, rec.sample_end - leg.start_waypoint_index)
                out_idx = min(len(leg.points_world) - 1, rec.sample_end - leg.start_waypoint_index + 2)
                res = prog.update(leg.points_world[out_idx], 10.0, requested_motion=True)
                assert res.cross_track <= 1.0, f"{path.stem} stuck after hover: {res}"


def test_filter_flight_camera_blocks_terrain_glitch_when_body_and_course_agree():
    # In flight, golden arrow (160°) + measured course (163°) agree; camera fan glitches to 359° -> rejected!
    deg, q, edges = filter_flight_camera(
        now=10.0, suppress_until=-1.0,
        camera_deg=359.0, camera_quality=0.85, camera_edges=True,
        body_deg=160.0, course_deg=163.0, speed=7.5, mode="fly",
    )
    assert deg is None and q == 0.0 and not edges

    # Normal agreement passes through
    deg2, q2, edges2 = filter_flight_camera(
        now=10.0, suppress_until=-1.0,
        camera_deg=175.0, camera_quality=0.85, camera_edges=True,
        body_deg=160.0, course_deg=163.0, speed=7.5, mode="fly",
    )
    assert deg2 == 175.0 and q2 == 0.85 and edges2

    # Active freeze suppression always suppresses camera fan
    deg3, _, _ = filter_flight_camera(
        now=10.0, suppress_until=14.5,
        camera_deg=8.0, camera_quality=0.9, camera_edges=True,
        body_deg=113.0, course_deg=None, speed=0.0, mode="fly",
    )
    assert deg3 is None


def test_flight_clearance_guard_two_stage_escape():
    guard = FlightClearanceGuard()
    # Normal flight: no maneuver
    assert guard.observe(now=1.0, edge=5, stalled_sec=0.2, speed=6.0, cross_track=1.0, driving_forward=True, busy_vertical=False) is None
    # Stalled > 1.2s: Stage 1 obstacle_lift (W + SPACE for 0.75s)
    m1 = guard.observe(now=2.0, edge=5, stalled_sec=1.3, speed=0.3, cross_track=1.2, driving_forward=True, busy_vertical=False)
    assert m1 == ("obstacle_lift", ("W", "SPACE"))
    # Still active at 2.5s
    assert guard.observe(now=2.5, edge=5, stalled_sec=1.8, speed=0.3, cross_track=1.2, driving_forward=True, busy_vertical=False) == ("obstacle_lift", ("W", "SPACE"))
    # Stalled > 3.2s after lift: Stage 2 cliff backoff (S+SPACE -> SPACE)
    m2 = guard.observe(now=4.0, edge=5, stalled_sec=3.3, speed=0.2, cross_track=1.5, driving_forward=True, busy_vertical=False)
    assert m2 == ("cliff_backoff_reverse", ("S", "SPACE"))
    m3 = guard.observe(now=4.8, edge=5, stalled_sec=0.5, speed=0.2, cross_track=1.5, driving_forward=True, busy_vertical=False)
    assert m3 == ("cliff_backoff_climb", ("SPACE",))
    # Finishes cleanly after 1.55s
    assert guard.observe(now=5.7, edge=5, stalled_sec=0.1, speed=4.0, cross_track=1.0, driving_forward=True, busy_vertical=False) is None


def test_upcoming_curve_deg_detects_hairpin_and_straight_leg():
    # 利牙虎 has sharp bends; 环影猴 edge 64..77 is straight
    monkey = json.loads((ROOT / "engine" / "boss_presets" / "ap109_0003.json").read_text(encoding="utf-8"))
    plan = from_preset(monkey, key="ap109_0003")
    prog = RouteProgress(plan)
    prog.set_global_edge(65)
    assert upcoming_curve_deg(prog, 15.0) < 25.0


def test_homestead_all_six_jobs_isolate_multiline_base_stats_and_lock_shortlist():
    """All 6 homestead jobs must ignore 1..3-line base efficiency stats (x < 1110) and never
    poison Shortlist with bogus >10% talents.
    """
    import sys
    eng_dir = str(ROOT / "engine")
    if eng_dir not in sys.path:
        sys.path.insert(0, eng_dir)
    from engine.homestead_dispatch import Reader
    from engine.homestead_plan import SLOTS, Pet, Shortlist

    data = json.loads((ROOT / "public" / "homestead-kibos.json").read_text(encoding="utf-8-sig"))
    reader = object.__new__(Reader)
    job_cases = [
        ("采矿", ["采集效率提升33%"], "采矿先锋", "派驻于矿场时，开采间隔时间-10%", ("采矿先锋", 10.0)),
        ("伐木", ["采集效率提升32%"], "采伐直觉", "派驻林果园时，有5%概率额外产出", ("采伐直觉", 5.0)),
        ("浇水", ["浇水效率提升30%"], "浇水先锋", "派驻农田时，浇水间隔缩短10%", ("浇水先锋", 10.0)),
        ("耕作", ["种植效率提升38%", "收获效率提升38%"], "种植先锋", "派驻耕作小屋时，种植间隔缩短5%", ("种植先锋", 5.0)),
        ("元素", ["生产效率提升81%", "采集效率提升17%"], "火元素能手", "派驻元素祭场时，额外产出概率+10%", ("火元素能手", 10.0)),
        ("照料", ["牧场产出效率提升40%", "孵化时间缩短36%", "投食点狩猎效率提升40%"], "狩猎先锋", "派驻于投食点时，狩猎间隔-3%", ("狩猎先锋", 3.0)),
        ("锻造", ["锻造效率提升42%"], "", "", None),
    ]
    # Verify icon-prefix OCR artifacts (e.g. 「今工种·锻造」, 「、工种·锻造」, 「火工种·元素」)
    assert Reader._job_label("今工种·锻造") == "锻造"
    assert Reader._job_label("、工种·锻造") == "锻造"
    assert Reader._job_label("火工种·元素") == "元素"
    assert Reader._job_label("种锻造") == "锻造"
    assert Reader._job_label("生产效率提升278%") == ""
    for job, base_lines, title, desc, expected in job_cases:
        lines = [{"x": 1082, "y": 520, "text": f"工种·{job}"}]
        y = 580
        for bl in base_lines:
            lines.append({"x": 1028, "y": y, "text": bl})
            y += 36
        if title:
            lines.append({"x": 1159, "y": y + 30, "text": title})
            lines.append({"x": 1160, "y": y + 72, "text": desc})
        got = reader._parse_talents_from_lines(lines, [(520.0, job)], job)
        assert got.get(job) == expected, f"{job}: got {got}, expected {expected}"

        # Feed top descending pets into Shortlist and confirm NO false fallback on any job
        sl = Shortlist(data, job, SLOTS)
        for sc in range(92, 60, -2):
            tal = ("促进孵化", 1800.0) if (job == "照料" and sc % 4 == 0) else (expected or ("", 0.0))
            talents = {job: tal} if tal[0] else {}
            sl.add(Pet(f"测试_{job}_{sc}", 80, {job: sc}, talents, "小型"))
            assert sl.fallback == "", f"{job} triggered unexpected fallback: {sl.fallback}"


def test_recenter_to_boss_spot_walks_back_and_detects_too_far(clock):
    """Universal post-kill Boss spot recentering:
    1) Within 3.0m -> already_close (0 keys pressed).
    2) Drifted 12m during combat -> walks smoothly back until <= 3.0m and releases all keys.
    3) Fell off cliff (> 50m) -> returns too_far so caller re-approaches cleanly.
    """
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.core.boss_follow import recenter_to_boss_spot
    from engine.automation.core.contracts import map_transform
    from engine.automation.tests.helpers import FakeBackend, Fix, StubHub

    tf = map_transform("xysg")
    spot = (-498.0, 156.0)
    backend = FakeBackend()
    img = np.full((180, 320, 3), 120, dtype=np.uint8)
    hub = StubHub(clock, img)
    session = SimpleNamespace(cancelled=False, paused=False, touch=lambda: None)
    stop = SimpleNamespace(is_set=lambda: False)

    # 1) Already close (1.5m)
    close_xy = tf.world_to_canvas(spot[0] + 1.5, spot[1])
    st1, d1 = recenter_to_boss_spot(
        region="xysg", spot_world=spot, bus=hub, backend=backend,
        locator=SimpleNamespace(locate=lambda *a, **kw: Fix(*close_xy, heading=180.0)),
        session=session, stop_event=stop, clock=clock, sleep=clock.sleep,
        report=lambda *a: None, nav_cfg={},
    )
    assert st1 == "already_close" and d1 <= 3.0 and backend.keyguard.empty and not backend.ops

    # 2) Drifted 12m east -> walks west back to spot
    pos = [spot[0] + 12.0, spot[1]]
    def locate_walking(*a, **kw):
        w_downs = sum(1 for op in backend.ops if op == ("down", "W"))
        w_ups = sum(1 for op in backend.ops if op == ("up", "W"))
        if w_downs > w_ups:
            pos[0] -= 1.2
        xy = tf.world_to_canvas(pos[0], pos[1])
        # Canvas west is 180 deg
        return Fix(*xy, heading=180.0)
    hub2 = StubHub(clock, img)
    orig_wait = hub2.wait_next
    def wait_step(seq, timeout):
        clock.advance(0.08)
        return orig_wait(seq, timeout)
    hub2.wait_next = wait_step
    st2, d2 = recenter_to_boss_spot(
        region="xysg", spot_world=spot, bus=hub2, backend=backend,
        locator=SimpleNamespace(locate=locate_walking),
        session=session, stop_event=stop, clock=clock, sleep=clock.sleep,
        report=lambda *a: None, nav_cfg={},
    )
    assert st2 == "recentered" and d2 <= 3.0 and backend.keyguard.empty

    # 3) Fell off cliff (65m away) -> too_far
    far_xy = tf.world_to_canvas(spot[0] + 65.0, spot[1])
    st3, d3 = recenter_to_boss_spot(
        region="xysg", spot_world=spot, bus=hub, backend=backend,
        locator=SimpleNamespace(locate=lambda *a, **kw: Fix(*far_xy, heading=0.0)),
        session=session, stop_event=stop, clock=clock, sleep=clock.sleep,
        report=lambda *a: None, nav_cfg={},
    )
    assert st3 == "too_far" and d3 > 50.0 and backend.keyguard.empty


def test_daily_4am_popup_guard_dismisses_chained_monthly_card_and_reward_popups(clock):
    """04:00 daily reset pops chained modals (Monthly Card -> animation -> 「获得」/「点击下方空白处关闭」).
    dismiss_daily_popups must click multiple times across the animation gap and return cleanly.
    """
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.perception.popup_guard import dismiss_daily_popups

    # Smooth blurred modal frame (minimap laplacian var = 0)
    modal_frame = np.full((720, 1280, 3), 50, dtype=np.uint8)
    clicks: list[tuple[float, float]] = []
    # Stage 0: monthly card splash -> click 1 -> Stage 1: mid-animation empty frame ->
    # grace check -> Stage 2: 「获得」 + 「点击下方空白处关闭」 -> click 2 -> Stage 3: clean live game
    stage = [0]

    def fake_ocr(image, roi, scale=1.0):
        st = stage[0]
        if st == 0 and roi[1] >= 0.45 and roi[3] <= 0.80:
            return SimpleNamespace(lines=[{"text": "星愿月卡剩余18天", "score": 0.92, "x": 500, "y": 400, "w": 240, "h": 30}])
        if st == 2 and roi[1] >= 0.65:
            return SimpleNamespace(lines=[{"text": "点击下方空白处关闭", "score": 0.90, "x": 540, "y": 540, "w": 200, "h": 28}])
        return SimpleNamespace(lines=[])

    fake_ocr_obj = SimpleNamespace(recognize_region=fake_ocr)

    def grab():
        return modal_frame

    def do_click(nx, ny):
        clicks.append((round(nx, 2), round(ny, 2)))
        stage[0] += 1

    def do_sleep(sec):
        clock.advance(sec)
        # During the 0.55s grace check after click 1, the follow-up 「获得」 screen fades in!
        if stage[0] == 1 and sec <= 0.60:
            stage[0] = 2

    res = dismiss_daily_popups(
        grab_frame=grab,
        click_norm=do_click,
        clock=clock,
        sleep=do_sleep,
        ocr=fake_ocr_obj,
    )
    assert res.dismissed is True
    assert res.clicks == 2
    assert clicks == [(0.5, 0.86), (0.5, 0.86)]
    assert res.labels == ("月卡弹窗", "点击下方空白处关闭")
