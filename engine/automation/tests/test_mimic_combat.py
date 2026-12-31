"""Tests for multi-signal mimic chest detection, full combat kill, and post-kill looting."""

from __future__ import annotations

from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np

from engine.automation.core.route_combat import RouteCombatHandler
from engine.automation.perception.dark_mimic import detect_crimson_enemy_bars, has_mimic_or_enemy
from engine.automation.tasks.route_actions import CollectAction


def _frame_with_crimson_bar(with_violet_badge: bool = False) -> np.ndarray:
    """Create a 1080x1920 BGR frame with a realistic shaded crimson enemy HP bar."""
    img = np.full((1080, 1920, 3), 45, dtype=np.uint8)
    # Shaded crimson bar at x=[900..1040], y=[420..428] (lighter top specular edge, deeper bottom)
    img[420:424, 900:1040] = (55, 78, 225)   # BGR: bright crimson top highlight
    img[424:428, 900:1040] = (38, 45, 200)   # BGR: deeper crimson lower fill
    if with_violet_badge:
        import cv2
        cv2.circle(img, (915, 398), 14, (230, 80, 140), -1)  # violet circular badge (OpenCV HSV H=132, S=166, V=230)
        cv2.circle(img, (915, 398), 6, (235, 235, 240), -1)  # bright white inner glyph
    return img


def test_multi_signal_mimic_detection_catches_bar_without_badge_and_combat_hud():
    from engine.automation.perception.combat_hud import CombatHud

    bar_only = _frame_with_crimson_bar(with_violet_badge=False)
    bar_with_badge = _frame_with_crimson_bar(with_violet_badge=True)
    plain = np.full((1080, 1920, 3), 45, dtype=np.uint8)

    assert len(detect_crimson_enemy_bars(bar_only)) >= 1
    assert has_mimic_or_enemy(bar_with_badge) == (True, "dark_mimic")
    assert has_mimic_or_enemy(bar_only) == (True, "enemy_hp_bar")
    assert has_mimic_or_enemy(plain) == (False, "")
    assert has_mimic_or_enemy(plain, combat_hud=CombatHud()) == (False, "")

    # Combat HUD fallback when mount_vision sees active combat_screen
    mv_combat = NS(detect=lambda im: NS(combat_screen=True, boss_hp=False))
    assert has_mimic_or_enemy(plain, mount_vision=mv_combat) == (True, "combat_hud")


def test_engage_mimic_fights_until_all_signals_vanish_and_force_engages_on_chest():
    bar_img = _frame_with_crimson_bar(with_violet_badge=False)
    plain_img = np.full((1080, 1920, 3), 45, dtype=np.uint8)
    now = [0.0]
    clicks = []
    taps = []
    post_death_swings = []

    def sleep(dt):
        now[0] += dt

    def on_click(btn, hold=0.04):
        clicks.append(btn)
        if btn == "left" and now[0] >= 3.35:
            post_death_swings.append(now[0])

    # Mimic stays alive for 3.0s, then dies and stays gone for >= 2.0s!
    hub = NS(latest=lambda: NS(image=(bar_img if now[0] < 3.0 else plain_img)))
    backend = NS(
        click=on_click,
        tap_key=lambda k, hold=0.05: taps.append(k),
        keyguard=NS(release_all=lambda: None),
    )
    events = []
    # Even if class_slots_raw="disabled", force_engage=True on mimic chest MUST fight and kill it!
    handler = RouteCombatHandler(
        hub=hub,
        backend=backend,
        class_slots_raw="disabled",
        clock=lambda: now[0],
        sleep=sleep,
        on_event=lambda ev, d: events.append((ev, d)),
    )
    res = handler.engage_mimic(max_duration_sec=20.0, vanish_sec=2.0, force_engage=True)
    assert res["engaged"] is True
    assert res["victory"] is True
    assert "middle" in clicks and "left" in clicks
    assert "E" in taps and "Q" in taps and "R" in taps
    assert now[0] >= 4.9  # Did not exit prematurely before mimic died + 2.0s vanish confirm!
    assert post_death_swings == []  # Zero air-swings once enemy vanished >= 0.25s!


def test_collect_action_kills_mimic_loots_drops_and_records_chest_opened():
    bar_img = _frame_with_crimson_bar(with_violet_badge=True)
    plain_img = np.full((1080, 1920, 3), 45, dtype=np.uint8)
    now = [0.0]
    taps = []
    engaged_calls = []
    recorded_done = []
    events = []

    def fake_engage_mimic(**kw):
        engaged_calls.append(kw)
        return {"engaged": True, "victory": True, "reason": "killed", "duration": 3.5}

    task = NS(
        route=NS(id="chest_xysg_122", region="xysg"),
        nav_cfg={"collect": {"mimic_wait_sec": 2.0}},
        clock=lambda: now[0],
        sleep=lambda dt: now.__setitem__(0, now[0] + dt),
        backend=NS(
            tap_key=lambda k, hold=0.06: taps.append(k),
            key_down=lambda k: None,
            key_up=lambda k: None,
            keyguard=NS(release_all=lambda: None),
        ),
        route_combat_handler=NS(engage_mimic=fake_engage_mimic),
        record_chest_segment_done=lambda idx, outcome="opened": recorded_done.append((idx, outcome)),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=(bar_img if not engaged_calls else plain_img), ts=now[0]),
    )
    act = CollectAction(task)
    act.start(None, NS(index=5, mode="walk", action="collect", waypoints=[]))
    act.taps = 1
    act.saw_prompt = True
    act._enter_mimic_watch(0.0)

    now[0] = 0.25
    out = act.tick(None)
    assert out == "done"
    assert len(engaged_calls) == 1
    assert engaged_calls[0]["force_engage"] is True
    assert recorded_done == [(5, "opened")]
    assert getattr(task, "_chests_opened_count", 0) == 1
    assert any(kw.get("stage") == "mimic_combat" and kw.get("victory") is True for _, kw in events)


def test_compact_two_ring_spiral_middle_click_lock_and_calibrated_skip_spiral(tmp_path):
    import json
    from engine.automation.core.navigator import load_route
    from engine.automation.tasks.pickup_loop import PICKUP_SPIRAL
    from engine.automation.tasks.route_actions import _STEP_STOP_SPIRAL

    # 1) Compact 2-ring spiral with drastically reduced amplitude
    assert max(r for _, _, r in _STEP_STOP_SPIRAL) == 2
    assert all(d <= 0.18 for _, d, _ in _STEP_STOP_SPIRAL)
    assert sum(d for _, d in PICKUP_SPIRAL) <= 2.5

    # 2) Middle-click lock probe after pressing F detects locked mimic via EncounterVision
    plain_img = np.full((1080, 1920, 3), 45, dtype=np.uint8)
    now = [0.0]
    clicks = []
    engaged_calls = []
    events = []

    task_lock = NS(
        route=NS(id="chest_xysg_122", region="xysg"),
        nav_cfg={"collect": {"mimic_wait_sec": 2.0}},
        clock=lambda: now[0],
        sleep=lambda dt: now.__setitem__(0, now[0] + dt),
        backend=NS(
            click=lambda btn, hold=0.04: clicks.append(btn),
            tap_key=lambda k, hold=0.06: None,
            key_down=lambda k: None,
            key_up=lambda k: None,
            keyguard=NS(release_all=lambda: None),
        ),
        encounter=NS(detect_any_target_lock=lambda im, in_battle=False: not engaged_calls),
        route_combat_handler=NS(
            engage_mimic=lambda **kw: (engaged_calls.append(kw), {"engaged": True, "victory": True, "reason": "killed", "duration": 2.1})[1]
        ),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=plain_img, ts=now[0]),
    )
    act_lock = CollectAction(task_lock)
    act_lock.start(None, NS(index=3, mode="walk", action="collect", waypoints=[]))
    act_lock.taps = 1
    act_lock.saw_prompt = True
    act_lock._enter_mimic_watch(0.0)
    assert clicks == ["middle"]  # Pressed middle-click once right after opening chest!

    # 2-frame target_lock confirm triggers mimic combat
    now[0] = 0.20
    assert act_lock.tick(None) is None
    now[0] = 0.40
    assert act_lock.tick(None) == "done"
    assert len(engaged_calls) == 1
    assert any(kw.get("detectReason") == "target_lock" for _, kw in events)

    # 3) Calibration persists calibrated=True (schema-valid!) and next visit skips spiral completely
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(
        json.dumps(
            {
                "version": 1,
                "canvas": 8192,
                "routes": [
                    {
                        "id": "chest_xysg_122",
                        "name": "每日随机宝箱 · 新芽山谷",
                        "region": "xysg",
                        "type": "route",
                        "loop": False,
                        "segments": [
                            {
                                "index": 0,
                                "mode": "fly",
                                "action": "move",
                                "waypoints": [{"x": 3500.0, "y": 5800.0}, {"x": 3550.0, "y": 5880.0}],
                                "altitudeEvents": [],
                            },
                            {
                                "index": 1,
                                "mode": "walk",
                                "action": "collect",
                                "waypoints": [{"x": 3550.0, "y": 5880.0}, {"x": 3550.0, "y": 5880.0}],
                                "altitudeEvents": [],
                            },
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    from engine.automation.core.route_calibrate import calibrate_collect_endpoint

    cal = calibrate_collect_endpoint(
        routes_file,
        NS(id="chest_xysg_122", region="xysg"),
        (3550.0, 5880.0),
        (3560.0, 5890.0),
        segment_index=1,
    )
    assert cal is not None and cal["calibrated"] is True
    # Must pass routes.schema.json validation and parse calibrated=True into RouteSegment
    loaded = load_route("chest_xysg_122", routes_file)
    assert loaded.segments[1].calibrated is True
    assert (loaded.segments[0].waypoints[-1].x, loaded.segments[0].waypoints[-1].y) == (3560.0, 5890.0)
    assert (loaded.segments[1].waypoints[-1].x, loaded.segments[1].waypoints[-1].y) == (3560.0, 5890.0)

    # Next visit on that calibrated segment when no chest spawned today -> ZERO spiral keys pressed!
    now2 = [0.0]
    spiral_downs = []
    ev2 = []
    done2 = []
    task_cal = NS(
        route=loaded,
        nav_cfg={"collect": {"mimic_wait_sec": 0.0}},
        clock=lambda: now2[0],
        sleep=lambda dt: now2.__setitem__(0, now2[0] + dt),
        backend=NS(
            key_down=lambda k: spiral_downs.append(k),
            key_up=lambda k: None,
            tap_key=lambda k, hold=0.06: None,
            keyguard=NS(release_all=lambda: None),
        ),
        record_chest_segment_done=lambda idx, outcome="opened": done2.append((idx, outcome)),
        _emit=lambda ev, **kw: ev2.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=plain_img, ts=now2[0]),
    )
    act_cal = CollectAction(task_cal)
    act_cal.start(None, loaded.segments[1])
    out2 = None
    for _ in range(15):
        now2[0] += 0.15
        out2 = act_cal.tick(None)
        if out2 is not None:
            break
    assert out2 == "done"
    assert spiral_downs == []  # Zero spiral steps on calibrated stable spot!
    assert done2 == [(1, "empty")]
    assert any(kw.get("calibratedSkipSpiral") is True for _, kw in ev2)
