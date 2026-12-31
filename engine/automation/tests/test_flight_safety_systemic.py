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
    presets = sorted((ROOT / "engine" / "boss_presets").glob("boss_*.json"))
    assert len(presets) >= 27
    for path in presets:
        data = json.loads(path.read_text(encoding="utf-8"))
        plan = from_preset(data, key=path.stem)
        fc = FlightController(plan, preset_recheck=True, accept_timed_preset_mismatch=True)
        for rec in fc.records:
            # No preset action without a scene_id may ever be marked critical (e.g. 火岩卫).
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
    # Straight leg followed by a sharp 90-degree bend
    pts = [[2000.0 + i * 10.0, 3000.0] for i in range(40)] + [
        [2390.0, 3000.0 + j * 10.0] for j in range(1, 20)
    ]
    synthetic = {
        "name": "环影猴",
        "region": "fls",
        "anchor": {"id": "1010006", "name": "护林员之家·简易节点", "x": 2000.0, "y": 3000.0, "landing": [2000.0, 3000.0]},
        "points": pts,
        "land": 55,
        "lift": {"1": 1.0},
    }
    plan = from_preset(synthetic, key="synthetic_curve_leg")
    prog = RouteProgress(plan)
    prog.set_global_edge(5)
    assert upcoming_curve_deg(prog, 15.0) < 25.0
    prog.set_global_edge(36)
    assert upcoming_curve_deg(prog, 15.0) >= 75.0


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


def test_try_dismiss_popup_on_bus_uses_click_normalized_for_two_stage_4am_chain(clock):
    """Regression for 04:00 bug: real InputBackend exposes `click_normalized` (not `click_norm`),
    and 04:00 pops Monthly Card (with bottom 「确定」 button) -> >1.2s blurred animation ->
    Reward 「获得」 + 「点击下方空白处关闭」. Must dismiss BOTH without interrupting the task.
    """
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.perception.popup_guard import try_dismiss_popup_on_bus

    # Blurred modal frame (laplacian var = 0) vs sharp live world frame (checkerboard edges)
    modal_frame = np.full((720, 1280, 3), 55, dtype=np.uint8)
    live_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    live_frame[::2, ::2] = 220

    # Stage 0: Monthly Card with bottom 「确定」 button at (0.50, 0.82)
    # Stage 1: 1.4s blurred transition animation (no text yet)
    # Stage 2: Follow-up Reward 「获得」 + 「点击下方空白处关闭」
    # Stage 3: Live overworld returned
    stage = [0]
    anim_elapsed = [0.0]
    seq = [1]
    touched = [0]
    released = [0]

    class RealStyleBackend:
        """Matches real InputBackend API: has `click_normalized`, does NOT have `click_norm`."""
        def __init__(self):
            self.clicks: list[tuple[float, float]] = []
            self.keyguard = SimpleNamespace(
                release_all=lambda: released.__setitem__(0, released[0] + 1),
                touch=lambda: touched.__setitem__(0, touched[0] + 1),
            )

        def click_normalized(self, x: float, y: float, button: str = "left", hold: float | None = None):
            self.clicks.append((round(x, 2), round(y, 2)))
            stage[0] += 1
            seq[0] += 1

    class FakeBus:
        @property
        def last_seq(self):
            return seq[0]

        def wait_next(self, after_seq, timeout=0.2):
            img = live_frame if stage[0] >= 3 else modal_frame
            seq[0] = max(seq[0] + 1, after_seq + 1)
            return SimpleNamespace(seq=seq[0], image=img)

        def latest(self):
            img = live_frame if stage[0] >= 3 else modal_frame
            return SimpleNamespace(seq=seq[0], image=img)

    def fake_ocr(image, roi, scale=1.0):
        st = stage[0]
        if st == 0 and roi[1] >= 0.65:
            # Monthly Card 「确定」 button in bottom band (y=0.82)
            return SimpleNamespace(lines=[{"text": "确定", "score": 0.95, "x": 600, "y": 576, "w": 80, "h": 30}])
        if st == 2 and roi[1] >= 0.65:
            return SimpleNamespace(lines=[{"text": "点击下方空白处关闭", "score": 0.89, "x": 583, "y": 533, "w": 115, "h": 14}])
        if st == 2 and roi[1] <= 0.25:
            return SimpleNamespace(lines=[{"text": "获得", "score": 0.85, "x": 610, "y": 215, "w": 60, "h": 24}])
        return SimpleNamespace(lines=[])

    def do_sleep(sec: float):
        clock.advance(sec)
        if stage[0] == 1:
            anim_elapsed[0] += sec
            if anim_elapsed[0] >= 1.35:
                stage[0] = 2
                seq[0] += 1

    backend = RealStyleBackend()
    res = try_dismiss_popup_on_bus(
        bus=FakeBus(),
        backend=backend,
        clock=clock,
        sleep=do_sleep,
        ocr=SimpleNamespace(recognize_region=fake_ocr),
        initial_image=modal_frame,
    )
    assert res.dismissed is True
    assert res.clicks == 2
    assert res.labels == ("确定", "点击下方空白处关闭")
    # Click 1 hits exact 「确定」 button (~0.50, 0.82); Click 2 hits SAFE_BLANK_CLICK (0.50, 0.86)
    assert backend.clicks == [(0.5, 0.82), (0.5, 0.86)]
    assert released[0] == 1
    assert touched[0] >= 2


def test_detect_daily_reward_popup_on_real_4am_reward_layout_no_false_positive_on_live_hud():
    """Confirm button on sharp non-modal frame must NOT trigger unless monthly-card/reward anchor exists."""
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.perception.popup_guard import detect_daily_reward_popup

    sharp_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    sharp_frame[::2, ::2] = 200

    # Normal settings/menu dialog with a 「确定」 button on sharp backdrop -> MUST NOT trigger
    normal_ocr = SimpleNamespace(
        recognize_region=lambda img, roi, scale=1.0: SimpleNamespace(
            lines=[{"text": "确定", "score": 0.95, "x": 600, "y": 580, "w": 80, "h": 30}]
            if roi[1] >= 0.65
            else [{"text": "系统设置", "score": 0.90, "x": 580, "y": 220, "w": 120, "h": 30}]
        )
    )
    assert detect_daily_reward_popup(sharp_frame, ocr=normal_ocr) is None

    # Opaque Monthly Card splash with 「月卡」 + 「确定」 -> MUST click 「确定」
    mc_ocr = SimpleNamespace(
        recognize_region=lambda img, roi, scale=1.0: SimpleNamespace(
            lines=[{"text": "确定", "score": 0.95, "x": 600, "y": 580, "w": 80, "h": 30}]
            if roi[1] >= 0.65
            else [{"text": "星愿月卡剩余12天", "score": 0.92, "x": 520, "y": 380, "w": 240, "h": 30}]
        )
    )
    hit = detect_daily_reward_popup(sharp_frame, ocr=mc_ocr)
    assert hit is not None
    assert hit.kind == "modal_confirm"
    assert hit.label == "确定"
    assert abs(hit.click_norm[0] - 0.50) < 0.02 and abs(hit.click_norm[1] - 0.826) < 0.02


def test_mount_vision_recognizes_flying_keycaps_even_with_bright_ground_in_walk_roi():
    """Regression for shiny_dismount_not_confirmed_105114.jpg:
    Bright misty terrain behind the empty walk-attack slot sets walk_ratio > 0.15 (so walk_attack=False)
    and exit_ratio > 0.15, yet valid Space/Ctrl flight keycaps MUST still classify state='fly'.
    """
    import numpy as np
    from engine.automation.perception.mount_vision import MountVision

    h, w = 720, 1280
    img = np.zeros((h, w, 3), dtype=np.uint8)
    # Bright misty terrain behind walk_attack ROI [0.725..0.78, 0.86..0.965] -> walk_ratio ≈ 0.50 (>0.15)
    img[int(h * 0.86):int(h * 0.915), int(w * 0.725):int(w * 0.78)] = (235, 235, 235)
    # Bright mist behind exit_text ROI [0.895..0.923, 0.588..0.616] -> exit_ratio > 0.15
    img[int(h * 0.588):int(h * 0.616), int(w * 0.895):int(w * 0.923)] = (235, 235, 235)
    # Draw authentic Space (y=302..312) and Ctrl (y=320..330) white keycaps (~75% bright, dark text inside)
    y1s, y2s = round(302 * h / 540), round(312 * h / 540)
    x1s, x2s = round(897 * w / 960), round(929 * w / 960)
    img[y1s:y2s, x1s:x2s] = (240, 240, 240)
    img[y1s + 2:y2s - 2, x1s + 6:x1s + 14] = (30, 30, 30)
    y1c, y2c = round(320 * h / 540), round(330 * h / 540)
    x1c, x2c = round(906 * w / 960), round(929 * w / 960)
    img[y1c:y2c, x1c:x2c] = (240, 240, 240)
    img[y1c + 2:y2c - 2, x1c + 4:x1c + 10] = (30, 30, 30)
    # Keep dark gaps below Space (313..319) and Ctrl (332..338)
    img[round(313 * h / 540):round(319 * h / 540), round(897 * w / 960):round(929 * w / 960)] = (20, 20, 20)
    img[round(332 * h / 540):round(338 * h / 540), round(906 * w / 960):round(929 * w / 960)] = (20, 20, 20)

    mv = MountVision()
    snap = mv.inspect(img)
    assert snap.flying_hint is True
    assert snap.state == "fly"
    assert snap.walk_attack_icon is False


def test_teleport_v2_title_matches_three_char_boss_ocr_typo():
    """Regression for 炎晶甲 card_mismatch where OCR read '0 炎 品 甲'."""
    from engine.automation.core.teleport_v2 import TeleportController

    assert TeleportController._title_matches("0 炎 品 甲", "炎晶甲") is True
    assert TeleportController._title_matches("Lv.60 炎品甲", "炎晶甲") is True
    assert TeleportController._title_matches("森镜鹿", "森境鹿") is True
    assert TeleportController._title_matches("雷冠毛", "雷冠牦") is True
    assert TeleportController._title_matches("坚岩隧洞", "炎晶甲") is False
    assert TeleportController._title_matches("汐变圜影7层", "炎晶甲") is False


def test_collect_action_close_in_uses_canvas_bearing_not_inverted_ns(monkeypatch):
    """Regression: _close_in_toward_chest must compute canvas bearing (east=0, south=90, north=270)
    directly without flipping N/S through world_vector_to_canvas.
    """
    from types import SimpleNamespace
    from engine.automation.tasks import route_actions

    moves: list[tuple[int, int]] = []
    taps: list[str] = []

    class FakeBackend:
        def move_rel(self, dx, dy):
            moves.append((dx, dy))
        def tap_key(self, key, hold=0.06):
            taps.append(key)

    task = SimpleNamespace(
        nav_cfg={"collect": {}},
        route=SimpleNamespace(id="chest_xysg_122", region="xysg"),
        backend=FakeBackend(),
        locator=SimpleNamespace(locate=lambda _img: SimpleNamespace(x=1000.0, y=1000.0)),
        sleep=lambda _s: None,
        clock=lambda: 0.0,
        _release_motion=lambda: None,
        _emit=lambda *a, **kw: None,
    )
    # Camera currently facing East (0 deg). Chest is directly NORTH on canvas (y=990 < 1000 -> bearing = 270 deg).
    # Shortest turn from 0 deg to 270 deg is -90 deg (turn LEFT, dx < 0)!
    monkeypatch.setattr(route_actions, "camera_from_frame", lambda _f, _l: (0.0, 0.9, True))

    act = route_actions.CollectAction(task)
    act.is_chest_route = True
    act._target_xy = (1000.0, 990.0)
    act._close_in_toward_chest(SimpleNamespace(pose=SimpleNamespace(x=1000.0, y=1000.0)), SimpleNamespace(image=None), 1)
    assert moves and moves[0][0] < 0, f"Expected LEFT turn (dx < 0) toward North, got {moves}"
    assert taps == ["W"]

    # When already right on top of the chest (dist <= 2.5px) at step 2, gently back/strafe instead of overshooting
    taps.clear()
    act._target_xy = (1001.0, 1000.0)
    act._close_in_toward_chest(SimpleNamespace(pose=SimpleNamespace(x=1000.0, y=1000.0)), SimpleNamespace(image=None), 2)
    assert taps == ["S", "A"]


def test_mount_dismount_from_fly_does_not_double_tap_on_mid_dismount_mount_state():
    """Pressing T while flying transitions fly -> mount -> walk; never double-tap T on intermediate mount."""
    from types import SimpleNamespace
    from engine.automation.core.mount_controller import MountController
    from engine.automation.perception.mount_vision import MountSnapshot

    clock_t = [100.0]
    def _clock():
        return clock_t[0]
    def _sleep(sec):
        clock_t[0] += max(0.0, float(sec))

    # Sequence: initial=fly, loop_read=fly, confirm=fly, post-T frames: mount, mount, walk!
    states = [
        MountSnapshot(True, True, False, False, False, "fly", False),
        MountSnapshot(True, True, False, False, False, "fly", False),
        MountSnapshot(True, True, False, False, False, "fly", False),
        MountSnapshot(True, False, False, False, False, "mount", False),
        MountSnapshot(True, False, False, False, False, "mount", False),
        MountSnapshot(False, False, True, False, False, "walk", True),
    ]
    import numpy as np
    seq = [0]
    class FakeHub:
        def latest(self):
            seq[0] += 1
            img = np.zeros((360, 640, 3), dtype=np.uint8)
            img[0, 0, 0] = seq[0]
            img[10:200, 10:200, 1] = 128
            return SimpleNamespace(seq=seq[0], ts=clock_t[0], image=img, width=640, height=360, source="wgc")
        def wait_next(self, _s, timeout=0.05):
            return self.latest()
    class FakeVision:
        last_ratios = {}
        def detect(self, img):
            idx = int(img[0, 0, 0])
            return states[min(idx - 1, len(states) - 1)]
    taps = []
    class FakeBackend:
        keyguard = SimpleNamespace(empty=True)
        def tap_key(self, key, hold=0.04):
            taps.append(key)
        def emergency_stop(self):
            pass

    ctl = MountController(
        FakeHub(),
        FakeBackend(),
        vision=FakeVision(),
        nav_config={"mount": {"toggle_key": "T", "settle_sec": 0.35, "state_timeout_sec": 1.2, "retries": 3}},
        clock=_clock,
        sleep=_sleep,
    )
    res = ctl.ensure_mode("walk")
    assert res.ok is True
    assert res.state == "walk"
    assert taps == ["T"], f"Expected single T tap during fly->mount->walk dismount, got {taps}"


def test_round_complete_logs_round_and_total_minutes():
    """Every round completion emits both per-round and cumulative total minutes."""
    from types import SimpleNamespace
    from engine.automation.tasks.auto_route import AutoRouteTask
    from engine.automation.tasks.route_context import RouteContext

    clock_t = [1000.0]
    events = []
    task = AutoRouteTask.__new__(AutoRouteTask)
    task.clock = lambda: clock_t[0]
    task._max_rounds = 99999
    task.navigator = SimpleNamespace(rounds_completed=1, index=0)
    task._commit_route_optimizations = lambda ctx, reload_nav=False: None
    task._detail = lambda ctx, extra=None: dict(extra or {})
    task._save = lambda ctx, state, force=False, extra=None: None
    task._emit = lambda ev, **kw: events.append((ev, kw))

    ctx = RouteContext(task_started_at=1000.0, round_started_at=1000.0)
    clock_t[0] = 1540.0  # 9.0 min
    task._on_round_complete(ctx)
    assert len(events) == 1
    ev, kw = events[-1]
    assert ev == "round_complete"
    assert kw["roundElapsedMin"] == 9.0
    assert kw["totalElapsedMin"] == 9.0
    assert "本轮用时 9.0 分钟" in kw["message"]
    assert "累计总用时 9.0 分钟" in kw["message"]

    # Round 2 takes 6.5 min -> total 15.5 min
    task.navigator.rounds_completed = 2
    clock_t[0] = 1930.0
    task._on_round_complete(ctx)
    ev2, kw2 = events[-1]
    assert kw2["roundElapsedMin"] == 6.5
    assert kw2["totalElapsedMin"] == 15.5
    assert "本轮用时 6.5 分钟" in kw2["message"]
    assert "累计总用时 15.5 分钟" in kw2["message"]


def test_shiny_segment_action_failure_recovers_before_circuit_breaker():
    """Single failed segment action on a shiny route recovers instead of aborting overnight farming."""
    from types import SimpleNamespace
    from engine.automation.tasks.route_v2 import RouteV2Support
    from engine.automation.tasks.route_context import RouteContext

    emitted = []
    seg0 = SimpleNamespace(index=0, mode="walk", action="scan_and_fight")
    seg1 = SimpleNamespace(index=1, mode="walk", action="scan_and_fight")
    route = SimpleNamespace(
        id="xysg_butterfly_shiny",
        type="shiny",
        waypoints=[SimpleNamespace(x=0, y=0)] * 10,
        ordered_segments=lambda: [seg0, seg1],
        segment_offsets=lambda: [(0, 4), (5, 9)],
    )
    task = SimpleNamespace(
        route=route,
        navigator=SimpleNamespace(
            index=4,
            rounds_completed=0,
            progress=None,
            reset_progress=lambda *a, **kw: None,
        ),
        clock=lambda: 100.0,
        control_v2=False,
        control_failure=None,
        mode_controller=None,
        _release_motion=lambda force_all=True: None,
        _emit=lambda ev, **kw: emitted.append((ev, kw)),
    )
    v2 = RouteV2Support(task)
    ctx = RouteContext(active_segment_pos=0)

    # 1st failure -> recovers and advances instead of setting control_failure
    nxt = v2.finish_action(ctx, "failed")
    assert task.control_failure is None
    assert nxt == "follow"
    assert ctx.consecutive_action_failures == 1
    assert any(ev == "segment_action_recovered" for ev, _ in emitted)

    # 2nd consecutive failure -> still recovers
    ctx.active_segment_pos = 0
    nxt2 = v2.finish_action(ctx, "failed")
    assert task.control_failure is None
    assert ctx.consecutive_action_failures == 2

    # 3rd consecutive failure -> trips circuit breaker cleanly
    ctx.active_segment_pos = 0
    nxt3 = v2.finish_action(ctx, "failed")
    assert nxt3 is None
    assert task.control_failure == "segment_action_failed"
