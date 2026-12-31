from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest
from engine.automation.tasks.route_actions import CollectAction


@pytest.mark.parametrize("rid", ["chest_fls_123", "fls_chest_full_51", "fls_egg_full_53"])
@pytest.mark.parametrize("at", [0, 3, 10, None])
def test_pickup_loop(rid, at):
    taps = []
    import numpy as np
    img = np.zeros((1080,1920,3), dtype=np.uint8)
    img[699:727,1078:1106] = 245
    img[705:721,1087:1090] = 30
    img[705:708,1087:1098] = 30
    img[712:715,1087:1096] = 30
    frame = NS(image=img)
    task = NS(route=NS(id=rid, region="fls"), nav_cfg={}, clock=lambda: now,
              backend=NS(tap_key=lambda key, hold: taps.append(key)),
              _emit=Mock(), _release_motion=Mock(), _latest_frame=lambda *a, **kw: frame)
    now = 0.
    action = CollectAction(task)
    action.start(None, NS(mode="walk"))
    action.detector.detect_multi_row_f_prompt = lambda img: NS(present=len(taps) == at, norm_x=1092/1920, norm_y=713/1080)
    action._dismiss_reward_banner_if_shown = lambda img: False
    for i in range(50):
        now += .24
        if action.tick(None) or action.phase == "mimic_watch":
            break
    assert "".join(taps) == ("WDSSAAWWDS" if at is None else "WDSSAAWWDS"[:at] + "F")


def test_bright_block_is_not_f():
    import numpy as np
    from engine.automation.tasks.pickup_loop import f_glyph
    img = np.zeros((1080,1920,3), dtype=np.uint8)
    img[699:727,1078:1106] = 245
    img[706:720,1088:1096] = 35
    assert not f_glyph(img, NS(norm_x=1092/1920, norm_y=713/1080))


def test_unconfirmed_interaction_is_not_opened():
    task = NS(nav_cfg={}, _emit=Mock())
    a = CollectAction(task)
    a.is_chest_route = True
    a.taps = 1
    a.saw_prompt = True
    a._reward_seen = False
    a._finish_chest()
    assert task._emit.call_args.kwargs["reason"] == "interaction_unconfirmed"


def test_first_spiral_keeps_destination_and_limits_attempts():
    from engine.automation.tasks.route_safety import RouteSafetyController
    task = NS(mount_controller=object(), navigator=NS(index=23, rounds_completed=0),
              v2=NS(current_segment=lambda ctx: NS(index=2, mode="walk")))
    safety = RouteSafetyController(task)
    ctx = NS(pose=object())
    assert safety.first_spiral(ctx) and ctx.force_spiral_climb
    assert task.navigator.index == 23 and not safety.first_spiral(ctx)
    task.navigator.index = 24
    ctx.pose = None
    assert not safety.first_spiral(ctx)


def test_one_frame_false_alarm_resumes_search():
    task = NS(route=NS(id="chest_fls_123"), nav_cfg={}, clock=lambda: now,
              backend=Mock(), _emit=Mock(), _release_motion=Mock(),
              _latest_frame=lambda *a, **kw: NS(image=object()))
    now = 0.
    a = CollectAction(task)
    a.start(None, NS(mode="walk"))
    a.detector.detect_multi_row_f_prompt = lambda img: NS(present=now < .5, norm_x=.57, norm_y=.55)
    from unittest.mock import patch
    with patch("engine.automation.tasks.route_actions.f_glyph", return_value=True):
        for now in (.3, .7):
            a.tick(None)
    assert task.backend.key_down.call_count == 1
    assert task.backend.key_down.call_args.args[0] == "W"
    assert not a.saw_prompt


def test_ground_retry_left_then_right_before_spiral():
    from engine.automation.tasks.route_safety import RouteSafetyController
    task = NS(mount_controller=object(), navigator=NS(index=23, rounds_completed=0, reset_progress=Mock()),
              v2=NS(current_segment=lambda ctx: NS(index=2, mode="walk")),
              clock=lambda: now, backend=Mock(), _release_motion=Mock(), _emit=Mock(),
              nav_cfg={"stuck": {"strafe_keys":["A","D"], "strafe_hold_sec":.4}})
    ctx = NS(pose=object(), force_spiral_climb=False)
    safety = RouteSafetyController(task)
    now = 0.
    for key in ("A","D"):
        assert safety.prefer_lateral(ctx) and not ctx.force_spiral_climb
        safety.strafe_enter(ctx)
        task.backend.key_down.assert_called_with(key)
        now = ctx.escape_done_at + .01
        assert safety.strafe_tick(ctx) == "follow"
        assert task.navigator.index == 23
    assert safety.prefer_lateral(ctx) and ctx.force_spiral_climb


def test_dark_circle_f_and_white_capsule_hud_detected_and_verified():
    import numpy as np
    from engine.automation.perception.nav_vision import InteractDetector
    from engine.automation.tasks.pickup_loop import f_glyph

    # Simulate current 16:10 game HUD (2000x1212): dark circular (F) badge + bright white capsule
    img = np.full((1212, 2000, 3), 50, dtype=np.uint8)
    # Bright white capsule at x=[0.6735..0.8165], y=[0.533..0.572]
    img[646:693, 1347:1633] = 240
    # Dark circular (F) badge background around x=1286 (0.643), y=670 (0.553)
    img[652:688, 1268:1304] = 40
    # Crisp bright white 'F' letter inside dark circle
    img[662:678, 1282:1285] = 245  # left stem
    img[662:665, 1282:1291] = 245  # top arm
    img[668:671, 1282:1289] = 245  # middle arm

    det = InteractDetector({})
    hint = det.detect_multi_row_f_prompt(img)
    assert hint.present is True
    assert hint.kind == "dark_circle_f"
    assert 0.635 <= hint.norm_x <= 0.655
    assert 0.540 <= hint.norm_y <= 0.565
    assert f_glyph(img, hint) is True


def test_expanding_vortex_spiral_brakes_on_f_and_calibrates_routes_json(tmp_path):
    import json
    import numpy as np

    # Build a minimal routes.json with a fly leg + collect leg whose endpoint is 2.5m off
    routes_file = tmp_path / "routes.json"
    routes_data = {
        "version": 1,
        "canvas": 8192,
        "routes": [
            {
                "id": "chest_fls_123",
                "name": "每日随机宝箱 · 弗利斯城邦（51点）",
                "region": "fls",
                "type": "route",
                "loop": False,
                "segments": [
                    {"index": 0, "mode": "fly", "action": "move", "waypoints": [{"x": 3000.0, "y": 3000.0}, {"x": 3100.0, "y": 3287.0}], "altitudeEvents": []},
                    {"index": 1, "mode": "walk", "action": "collect", "waypoints": [{"x": 3100.0, "y": 3287.0}, {"x": 3100.0, "y": 3287.0}], "altitudeEvents": []},
                ],
                "waypoints": [{"x": 3000.0, "y": 3000.0}, {"x": 3100.0, "y": 3287.0}, {"x": 3100.0, "y": 3287.0}, {"x": 3100.0, "y": 3287.0}],
            }
        ],
    }
    routes_file.write_text(json.dumps(routes_data, ensure_ascii=False), encoding="utf-8")

    # Frame with real dark-circle (F) + white capsule HUD
    img = np.full((1212, 2000, 3), 50, dtype=np.uint8)
    img[646:693, 1347:1633] = 240
    img[652:688, 1268:1304] = 40
    img[662:678, 1282:1285] = 245
    img[662:665, 1282:1291] = 245
    img[668:671, 1282:1289] = 245
    empty_img = np.full((1212, 2000, 3), 50, dtype=np.uint8)

    held = set()
    ops = []
    taps = []
    now = 0.0

    def key_down(k):
        held.add(k)
        ops.append(("down", k))

    def key_up(k):
        held.discard(k)
        ops.append(("up", k))

    # Show [F] after the spiral has started leg 2 (D), then disappear after F is tapped!
    def latest_frame(*a, **kw):
        f_visible = (len([o for o in ops if o[0] == "down"]) >= 2) and (len(taps) == 0)
        return NS(image=(img if f_visible else empty_img), ts=now)

    # Real [F] pose is ~2.4m (8 px in fls) east of the original (3100, 3287)
    locator = NS(locate=lambda im: NS(x=3108.0, y=3287.0))
    events = []
    task = NS(
        route=NS(id="chest_fls_123", region="fls"),
        routes_path=str(routes_file),
        locator=locator,
        nav_cfg={"collect": {"mimic_wait_sec": 0.0, "chest_clear_sec": 0.3}},
        clock=lambda: now,
        backend=NS(key_down=key_down, key_up=key_up, tap_key=lambda k, hold=0.06: taps.append(k),
                   keyguard=NS(release_all=lambda: held.clear())),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=latest_frame,
    )
    seg = NS(index=1, mode="walk", action="collect", waypoints=[NS(x=3100.0, y=3287.0), NS(x=3100.0, y=3287.0)])
    act = CollectAction(task)
    assert act.start(None, seg) == "started"
    act._dismiss_reward_banner_if_shown = lambda im: False

    outcome = None
    for _ in range(80):
        now += 0.12
        outcome = act.tick(None)
        if outcome is not None:
            break

    assert outcome == "done"
    assert not held  # Spiral key released immediately upon seeing [F]!
    assert taps == ["F"]
    assert any(o == ("down", "W") for o in ops) and any(o == ("down", "D") for o in ops)
    # Verify routes.json endpoint was permanently self-calibrated to (3108.0, 3287.0)!
    saved = json.loads(routes_file.read_text(encoding="utf-8"))
    ep = saved["routes"][0]["segments"][1]["waypoints"][-1]
    assert ep == {"x": 3108.0, "y": 3287.0}
    assert any(kw.get("stage") == "coord_calibrated" for _, kw in events)


def test_wrong_f_label_is_skipped_without_pressing_f_or_calibrating(tmp_path):
    import json
    import numpy as np
    from engine.automation.tasks.route_actions import classify_f_label

    # Direct classification guard checks
    assert classify_f_label("对话", is_egg=True, is_chest=False) == "forbidden"
    assert classify_f_label("传送", is_egg=False, is_chest=True) == "forbidden"
    assert classify_f_label("采集", is_egg=True, is_chest=False) == "wrong"
    assert classify_f_label("采集", is_egg=False, is_chest=True) == "wrong"
    assert classify_f_label("@神秘的蛋？？", is_egg=True, is_chest=False) == "match"
    assert classify_f_label("神秘的量？？", is_egg=True, is_chest=False) == "match"
    assert classify_f_label("神秘的重？？", is_egg=True, is_chest=False) == "match"
    assert classify_f_label("@神秘的蛋？？", is_egg=False, is_chest=True) == "wrong"
    assert classify_f_label("开启宝箱", is_egg=False, is_chest=True) == "match"
    assert classify_f_label("开启宝箱", is_egg=True, is_chest=False) == "wrong"

    # Full CollectAction test: NPC "对话" appears during step 1 -> MUST skip & keep spiraling!
    # Real "神秘的蛋？？" appears on step 2 -> MUST brake, press F, and calibrate!
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps({
        "version": 1, "canvas": 8192,
        "routes": [{
            "id": "xysg_egg_full_67", "name": "奇波蛋测试", "region": "xysg", "type": "route", "loop": False,
            "segments": [{"index": 0, "mode": "walk", "action": "collect",
                          "waypoints": [{"x": 2000.0, "y": 2000.0}, {"x": 2000.0, "y": 2000.0}], "altitudeEvents": []}],
            "waypoints": [{"x": 2000.0, "y": 2000.0}, {"x": 2000.0, "y": 2000.0}],
        }],
    }), encoding="utf-8")

    img = np.full((1212, 2000, 3), 50, dtype=np.uint8)
    img[646:693, 1347:1633] = 240
    img[652:688, 1268:1304] = 40
    img[662:678, 1282:1285] = 245
    img[662:665, 1282:1291] = 245
    img[668:671, 1282:1289] = 245
    empty_img = np.full((1212, 2000, 3), 50, dtype=np.uint8)

    held = set()
    downs = []
    taps = []
    events = []
    now = 0.0

    def ocr_read(im, roi, **kw):
        # On leg 1 (W) we stand next to an NPC ("对话"); on leg 2 (D) we reach the real egg!
        if len(downs) < 2:
            return NS(lines=[{"text": "对话", "score": 0.95}], compact=lambda: "对话")
        return NS(lines=[{"text": "@神秘的蛋？？", "score": 0.92}], compact=lambda: "@神秘的蛋？？")

    task = NS(
        route=NS(id="xysg_egg_full_67", region="xysg"),
        routes_path=str(routes_file),
        ocr=NS(recognize_region=ocr_read),
        locator=NS(locate=lambda im: NS(x=2010.0, y=2000.0)),
        nav_cfg={"collect": {"chest_clear_sec": 0.3}},
        clock=lambda: now,
        backend=NS(key_down=lambda k: (held.add(k), downs.append(k)), key_up=lambda k: held.discard(k),
                   tap_key=lambda k, hold=0.06: taps.append(k),
                   keyguard=NS(release_all=lambda: held.clear())),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=(img if len(taps) == 0 else empty_img), ts=now),
    )
    seg = NS(index=0, mode="walk", action="collect", waypoints=[NS(x=2000.0, y=2000.0), NS(x=2000.0, y=2000.0)])
    act = CollectAction(task)
    assert act.start(None, seg) == "started"
    act._dismiss_reward_banner_if_shown = lambda im: False

    outcome = None
    for _ in range(80):
        now += 0.12
        outcome = act.tick(None)
        if outcome is not None:
            break

    assert outcome == "done"
    assert taps == ["F"]  # Never pressed F on "对话", only on "神秘的蛋"!
    assert any(kw.get("stage") == "f_label_skipped" and kw.get("label") == "对话" for _, kw in events)
    assert any(kw.get("stage") == "f_label_verified" and "神秘的蛋" in kw.get("label", "") for _, kw in events)
    assert json.loads(routes_file.read_text(encoding="utf-8"))["routes"][0]["segments"][0]["waypoints"][-1] == {"x": 2010.0, "y": 2000.0}


def test_bright_marble_dark_circle_f_ignores_rim_sliver_and_slow_ocr_still_presses_f():
    import numpy as np
    from engine.automation.perception.nav_vision import InteractDetector
    from engine.automation.tasks.pickup_loop import f_glyph

    # Simulate bright white marble stone floor (V~175) in 弗利斯城 with translucent grey (F) circle
    # + a bright vertical rim sliver on the left outer edge of the circle + white capsule on the right.
    img = np.full((981, 2000, 3), 175, dtype=np.uint8)
    img[618:672, 1408:1798] = 240  # Bright white capsule
    # Translucent grey circle around x=1368 (0.684), y=646 (0.6585)
    img[628:664, 1350:1386] = 128
    # Bright vertical rim sliver on the left outer edge (x=1346..1350) that previously fooled first-match search
    img[638:652, 1347:1350] = 215
    # Crisp bright white 'F' letter inside the grey circle
    img[639:653, 1363:1366] = 245  # stem
    img[639:642, 1363:1372] = 245  # top arm
    img[645:648, 1363:1370] = 245  # mid arm

    det = InteractDetector({})
    hint = det.detect_multi_row_f_prompt(img)
    assert hint.present is True
    assert hint.kind == "dark_circle_f"
    assert abs(hint.norm_x - 1367 / 2000) < 0.006
    assert abs(hint.norm_y - 646 / 981) < 0.006
    assert f_glyph(img, hint) is True

    # Also verify that even if PaddleOCR takes 2.50s (longer than 0.65s AND 1.50s),
    # CollectAction presses F IMMEDIATELY on the very first verified frame (only 1 OCR call, never walks away)!
    taps = []
    downs = []
    events = []
    ocr_calls = 0
    now = 10.0

    def slow_ocr(im, roi, **kw):
        nonlocal now, ocr_calls
        ocr_calls += 1
        now += 2.50
        return NS(lines=[{"text": "宝箱", "score": 0.66}], compact=lambda: "宝箱")

    task = NS(
        route=NS(id="chest_fls_123", region="fls"),
        ocr=NS(recognize_region=slow_ocr),
        nav_cfg={"collect": {"chest_clear_sec": 0.3, "chest_press_any_f": False}},
        clock=lambda: now,
        backend=NS(tap_key=lambda k, hold=0.06: taps.append(k),
                   key_down=lambda k: downs.append(k), key_up=lambda k: None,
                   keyguard=NS(release_all=lambda: None)),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=img, ts=now),
    )
    act = CollectAction(task)
    act.start(None, NS(mode="walk"))
    act._dismiss_reward_banner_if_shown = lambda im: False
    now += 0.12
    act.tick(None)
    assert taps == ["F"]
    assert ocr_calls == 1
    assert downs == []  # Never walked away after confirming "宝箱"!
    assert any(kw.get("stage") == "f_label_verified" and kw.get("label") == "宝箱" for _, kw in events)


def test_slow_ocr_skip_cooldown_uses_post_ocr_clock_and_walks_past_flower():
    import numpy as np

    img = np.full((981, 2000, 3), 175, dtype=np.uint8)
    img[618:672, 1408:1798] = 240
    img[628:664, 1350:1386] = 128
    img[639:653, 1363:1366] = 245
    img[639:642, 1363:1372] = 245
    img[645:648, 1363:1370] = 245

    ocr_calls = 0
    downs = []
    taps = []
    now = 10.0

    def flower_ocr(im, roi, **kw):
        nonlocal now, ocr_calls
        ocr_calls += 1
        now += 1.80
        return NS(lines=[{"text": "岚灵花", "score": 0.91}], compact=lambda: "岚灵花")

    task = NS(
        route=NS(id="chest_fls_123", region="fls"),
        ocr=NS(recognize_region=flower_ocr),
        nav_cfg={"collect": {"chest_clear_sec": 0.3, "chest_press_any_f": False}},
        clock=lambda: now,
        backend=NS(tap_key=lambda k, hold=0.06: taps.append(k),
                   key_down=lambda k: downs.append(k), key_up=lambda k: None,
                   keyguard=NS(release_all=lambda: None)),
        _emit=lambda ev, **kw: None,
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=img, ts=now),
    )
    act = CollectAction(task)
    act.start(None, NS(mode="walk"))
    act._dismiss_reward_banner_if_shown = lambda im: False
    # Tick 1: OCR takes 1.8s, skips 岚灵花, starts compact leg 1 (W 0.12s) with post-OCR cooldown (+0.85s)
    now += 0.15
    act.tick(None)
    assert ocr_calls == 1
    assert downs == ["W"]
    assert act._skip_cooldown_until > now + 0.80
    assert act._spiral_until > now + 0.10
    # Tick 2 (0.06s later): MUST keep walking W cleanly without re-braking or calling OCR again!
    now += 0.06
    act.tick(None)
    assert ocr_calls == 1
    assert taps == []
    assert act._spiral_key == "W"


def test_brake_overshoot_and_lost_f_after_slow_ocr_rebounds_instead_of_false_open():
    import numpy as np

    img = np.full((981, 2000, 3), 175, dtype=np.uint8)
    img[618:672, 1408:1798] = 240
    img[628:664, 1350:1386] = 128
    img[639:653, 1363:1366] = 245
    img[639:642, 1363:1372] = 245
    img[645:648, 1363:1370] = 245
    empty = np.full((981, 2000, 3), 175, dtype=np.uint8)

    taps = []
    events = []
    held = set()
    now = 10.0
    state = {"has_f": False, "ocr_calls": 0}

    def slow_chest_ocr(im, roi, **kw):
        nonlocal now
        state["ocr_calls"] += 1
        now += 2.60
        if state["ocr_calls"] == 1:
            # Character slid out of F range during the 2.6s OCR!
            state["has_f"] = False
        return NS(lines=[{"text": "宝箱", "score": 0.72}], compact=lambda: "宝箱")

    def on_tap(k, hold=0.06):
        taps.append(k)
        if k == "S":
            # Rebounding opposite of W pulls the character right back into F range!
            state["has_f"] = True

    task = NS(
        route=NS(id="chest_fls_123", region="fls"),
        ocr=NS(recognize_region=slow_chest_ocr),
        nav_cfg={"collect": {"chest_clear_sec": 0.3, "chest_press_any_f": False}},
        clock=lambda: now,
        backend=NS(tap_key=on_tap, key_down=lambda k: held.add(k), key_up=lambda k: held.discard(k),
                   keyguard=NS(release_all=lambda: held.clear())),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=(img if state["has_f"] else empty), ts=now),
    )
    act = CollectAction(task)
    act.start(None, NS(mode="walk"))
    act._dismiss_reward_banner_if_shown = lambda im: False

    # Tick 1: after initial 0.45s dismount settle, starts spiral leg 1 (W)
    now += 0.50
    act.tick(None)
    assert act._spiral_key == "W"
    # Tick 2: F appears while moving W -> brakes and waits 0.32s
    state["has_f"] = True
    now += 0.10
    act.tick(None)
    assert act._spiral_key is None
    assert act._brake_key == "W"
    # Tick 3: after 0.32s settle -> runs 2.6s OCR, during which F slides out of range!
    # MUST NOT press F into thin air; MUST emit f_lost_after_ocr and rebound S!
    now += 0.35
    act.tick(None)
    assert "F" not in taps
    assert taps == ["S"]
    assert not act.saw_prompt
    assert any(kw.get("stage") == "f_lost_after_ocr" for _, kw in events)
    assert any(kw.get("stage") == "f_brake_rebound" and kw.get("key") == "S" for _, kw in events)
    # Tick 4: after 0.28s rebound settle -> F is back on screen and STAYS live after OCR -> presses F!
    now += 0.32
    act.tick(None)
    assert taps == ["S", "F"]
    assert act.saw_prompt is True


def test_xysg_chest_uses_vortex_loop_forbids_sprint_and_walks_out_when_takeoff_blocked():
    from engine.automation.tasks.pickup_loop import use_pickup_loop
    from engine.automation.tasks.route_v2 import RouteV2Support
    from engine.automation.core.mount_controller import MountController

    # 1) xysg chest route now uses our 3-ring vortex pickup loop!
    assert use_pickup_loop(NS(id="chest_xysg_122", region="xysg"), chest=True, egg=False) is True

    # 2) Underground/low-ceiling takeoff failure walks out ("S") before retrying takeoff
    keys_down = []
    keys_up = []
    events = []
    ensure_calls = [0]

    def fake_ensure_mode(mode, **kw):
        ensure_calls[0] += 1
        if ensure_calls[0] == 1:
            return NS(ok=False, state="walk", reason="timeout")
        return NS(ok=True, state="fly", reason="ok")

    from engine.automation.core.navigator import Route
    route = Route.from_dict({
        "id": "chest_xysg_122",
        "name": "新芽山谷宝箱",
        "region": "xysg",
        "type": "route",
        "segments": [{
            "index": 0,
            "mode": "fly",
            "action": "move",
            "waypoints": [{"x": 3194.8, "y": 6311.2}, {"x": 2977.8, "y": 5984.9}],
            "altitudeEvents": [],
        }],
    })
    task = NS(
        route=route,
        nav_cfg={"mount": {"ascend_key": "SPACE"}, "round005": {}},
        navigator=NS(rounds_completed=0, index=0),
        mount_controller=NS(ensure_mode=fake_ensure_mode),
        backend=NS(
            key_down=lambda k: keys_down.append(k),
            key_up=lambda k: keys_up.append(k),
            tap_key=lambda k, hold=0.06: None,
            keyguard=NS(release_all=lambda: None),
        ),
        sleep=lambda s: None,
        _release_motion=lambda *a, **kw: None,
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _active_stop_event=None,
    )
    coord = RouteV2Support(task)
    ctx = NS(prepared_segment_key=None, teleport_ok=True, pose=None)
    # Attempt 1 fails -> must walk out via S (no SHIFT!) and return False to retry
    assert coord.prepare(ctx) is False
    assert "S" in keys_down and "S" in keys_up
    assert "SHIFT" not in keys_down
    assert any(ev == "mount_walk_out_retry" and kw.get("key") == "S" for ev, kw in events)
    # Attempt 2 succeeds after walking out!
    assert coord.prepare(ctx) is True
    assert ensure_calls[0] == 2

    # 3) MountController dismount_from_fly releases motion keys and settles >= 0.45s before tapping T
    slept = []
    released = []
    tapped = []
    clk = [0.0]

    def fake_sleep(s):
        slept.append(s)
        clk[0] += s

    snap_fly = NS(state="fly", flying_hint=True, mounted_hint=False, combat_screen=False, walk_attack_icon=False, walk_confirmed=False)
    snap_walk = NS(state="walk", flying_hint=False, mounted_hint=False, combat_screen=False, walk_attack_icon=True, walk_confirmed=True)
    snaps = iter([snap_fly, snap_walk, snap_walk])
    import numpy as np
    dummy_img = np.zeros((10, 10, 3), dtype=np.uint8)
    mc = MountController(
        NS(latest=lambda: NS(image=dummy_img, seq=1, ts=clk[0]), wait_next=lambda *a, **kw: NS(image=dummy_img, seq=2, ts=clk[0])),
        NS(
            key_up=lambda k: released.append(k),
            tap_key=lambda k, hold=0.06: tapped.append((k, sum(slept))),
            emergency_stop=lambda: None,
            keyguard=NS(empty=True),
        ),
        vision=NS(detect=lambda im: next(snaps, snap_walk), last_ratios={}),
        clock=lambda: clk[0],
        sleep=fake_sleep,
    )
    mc.current_snapshot = lambda: next(snaps, snap_walk)
    res = mc.ensure_mode("walk", from_fly=True)
    assert res.ok is True
    assert "W" in released and "SHIFT" in released
    assert tapped and tapped[0][0] == "T" and tapped[0][1] >= 0.449


def test_egg_screen_always_left_clicks_and_logs_cumulative_counts():
    import numpy as np

    img = np.full((981, 2000, 3), 175, dtype=np.uint8)
    img[618:672, 1408:1798] = 240
    img[628:664, 1350:1386] = 128
    img[639:653, 1363:1366] = 245
    img[639:642, 1363:1372] = 245
    img[645:648, 1363:1370] = 245
    empty = np.full((981, 2000, 3), 175, dtype=np.uint8)

    # 1) Egg route: even when OCR reward banner doesn't match, MUST left-click egg screen and log egg count!
    clicks = []
    taps = []
    events = []
    now = 0.0
    task = NS(
        route=NS(id="xysg_egg_full_67", region="xysg"),
        ocr=NS(recognize_region=lambda im, roi, **kw: NS(lines=[{"text": "神秘的蛋？？", "score": 0.9}], compact=lambda: "神秘的蛋？？")),
        nav_cfg={"collect": {"chest_clear_sec": 0.3}},
        clock=lambda: now,
        sleep=lambda s: None,
        backend=NS(
            tap_key=lambda k, hold=0.06: taps.append(k),
            click_normalized=lambda x, y, **kw: clicks.append((x, y, kw.get("button", "left"))),
            key_down=lambda k: None,
            key_up=lambda k: None,
            keyguard=NS(release_all=lambda: None),
        ),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=(img if len(taps) == 0 else empty), ts=now),
    )
    act = CollectAction(task)
    act.start(None, NS(mode="walk"))
    act._dismiss_reward_banner_if_shown = lambda im: False
    for _ in range(15):
        now += 0.15
        if act.tick(None) == "done":
            break
    assert taps == ["F"]
    assert len(clicks) >= 1 and clicks[0][2] == "left"
    assert any("本轮累计收集奇波蛋 1 个" in str(kw.get("message", "")) and kw.get("eggsPicked") == 1 for _, kw in events)

    # 2) Chest route: logs cumulative chests collected per chest!
    chest_events = []
    chest_task = NS(nav_cfg={}, _emit=lambda ev, **kw: chest_events.append((ev, kw)))
    for expected in (1, 2):
        ca = CollectAction(chest_task)
        ca.is_chest_route = True
        ca.taps = 1
        ca.saw_prompt = True
        ca._reward_seen = False
        ca._finish_chest()
        assert chest_events[-1][1].get("chestsOpened") == expected
        assert f"本轮累计收集宝箱 {expected} 个" in chest_events[-1][1].get("message", "")


def test_underground_takeoff_tries_all_4_directions_and_never_halts_chest_task():
    from engine.automation.core.navigator import Route
    from engine.automation.tasks.route_v2 import RouteV2Support

    route = Route.from_dict({
        "id": "chest_xysg_122",
        "name": "新芽山谷宝箱",
        "region": "xysg",
        "type": "route",
        "segments": [
            {
                "index": 0, "mode": "fly", "action": "move",
                "waypoints": [{"x": 3194.8, "y": 6311.2}, {"x": 2977.8, "y": 5984.9}],
                "altitudeEvents": [],
            },
            {
                "index": 1, "mode": "fly", "action": "move", "teleportId": "tp_xysg_07",
                "waypoints": [{"x": 3927.5, "y": 6203.1}, {"x": 3576.2, "y": 5899.7}],
                "altitudeEvents": [],
            },
        ],
    })
    events = []
    keys_down = []
    halted = []
    task = NS(
        route=route,
        nav_cfg={"mount": {"ascend_key": "SPACE"}, "round005": {}},
        navigator=NS(rounds_completed=0, index=0),
        mount_controller=NS(ensure_mode=lambda mode, **kw: NS(ok=False, state="walk", reason="timeout")),
        backend=NS(
            key_down=lambda k: keys_down.append(k),
            key_up=lambda k: None,
            tap_key=lambda k, hold=0.06: None,
            keyguard=NS(release_all=lambda: None),
        ),
        clock=lambda: 0.0,
        sleep=lambda s: None,
        _release_motion=lambda *a, **kw: None,
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _active_stop_event=None,
    )
    coord = RouteV2Support(task)
    coord._halt_prepare = lambda mode, code: halted.append((mode, code))
    ctx = NS(prepared_segment_key=None, teleport_ok=True, pose=None, completed_action_keys=set())

    # Run all 6 attempts while boxed underground: tries S, W, A, D, W+D then skips to next beacon (NEVER halts!)
    for _ in range(6):
        assert coord.prepare(ctx) is False
    assert halted == []
    walk_dirs = [kw["key"] for ev, kw in events if ev == "mount_walk_out_retry"]
    assert walk_dirs == ["S", "W", "A", "D", "W+D"]
    assert any(ev == "mount_recover_skip_beacon" and kw.get("nextBeacon") == "tp_xysg_07" for ev, kw in events)
    assert task.navigator.index == 2  # Advanced cleanly to next beacon segment!


def _chest_f_img():
    import numpy as np
    img = np.full((1212, 2000, 3), 50, dtype=np.uint8)
    img[646:693, 1347:1633] = 240
    img[652:688, 1268:1304] = 40
    img[662:678, 1282:1285] = 245
    img[662:665, 1282:1291] = 245
    img[668:671, 1282:1289] = 245
    return img


def _run_chest_sim(monkeypatch, *, start_offset_m, cam_offset_deg=0.0, blocked_until_space=False):
    import math
    import numpy as np
    from engine.automation.core.contracts import map_transform
    from engine.automation.tasks import route_actions as ra

    region = "fls"
    scale = map_transform(region).scale  # px per world meter
    target_xy = (4000.0, 4000.0)
    pos = [target_xy[0] + start_offset_m[0] * scale, target_xy[1] + start_offset_m[1] * scale]

    f_img = _chest_f_img()
    empty_img = np.full((1212, 2000, 3), 50, dtype=np.uint8)

    KEY_DIR = {
        ("W",): 0.0, ("W", "D"): 45.0, ("D",): 90.0, ("S", "D"): 135.0,
        ("S",): 180.0, ("S", "A"): 225.0, ("A",): 270.0, ("W", "A"): 315.0,
    }
    held = set()
    taps = []
    events = []
    now = 0.0
    space_used = False

    def move_dt(dt):
        nonlocal now, space_used
        now += dt
        if "SPACE" in held:
            space_used = True
        mkeys = tuple(sorted(k for k in held if k != "SPACE"))
        # Canonical order matching KEY_DIR
        for cand in KEY_DIR:
            if set(cand) == set(mkeys):
                if blocked_until_space and not space_used:
                    return
                rad = math.radians(cam_offset_deg + KEY_DIR[cand])
                step_px = dt * 6.0 * scale
                pos[0] += math.cos(rad) * step_px
                pos[1] += math.sin(rad) * step_px
                return

    monkeypatch.setattr(ra, "camera_from_frame", lambda fr, loc: (0.0, 0.95, True))

    def latest_frame(*a, **kw):
        dist_m = math.hypot(target_xy[0] - pos[0], target_xy[1] - pos[1]) / scale
        can_f = (dist_m <= 0.75) and (not blocked_until_space or space_used) and (len(taps) == 0)
        return NS(image=(f_img if can_f else empty_img), ts=now)

    task = NS(
        route=NS(id="chest_fls_123", region=region),
        locator=NS(locate=lambda im: NS(x=pos[0], y=pos[1])),
        ocr=NS(recognize_region=lambda im, roi, **kw: NS(lines=[{"text": "宝箱", "score": 0.91}], compact=lambda: "宝箱")),
        nav_cfg={"collect": {"mimic_wait_sec": 0.0, "chest_clear_sec": 0.3}},
        clock=lambda: now,
        sleep=move_dt,
        backend=NS(
            key_down=lambda k: held.add(k),
            key_up=lambda k: held.discard(k),
            tap_key=lambda k, hold=0.06: taps.append(k),
            keyguard=NS(release_all=lambda: held.clear()),
        ),
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _release_motion=Mock(),
        _latest_frame=latest_frame,
    )
    seg = NS(index=1, mode="walk", action="collect", waypoints=[NS(x=target_xy[0], y=target_xy[1])])
    act = CollectAction(task)
    assert act.start(None, seg) == "started"
    act._dismiss_reward_banner_if_shown = lambda im: False

    outcome = None
    for _ in range(160):
        move_dt(0.05)
        outcome = act.tick(None)
        if outcome is not None:
            break
    return outcome, taps, events, space_used, act


def test_chest_gps_fine_tuning_walks_to_target_and_opens_before_spiral(monkeypatch):
    # Landed 3.0m west of chest -> GPS precision fine-tuning walks straight east & opens without spiral!
    outcome, taps, events, _, act = _run_chest_sim(monkeypatch, start_offset_m=(-3.0, 0.0))
    assert outcome == "done"
    assert taps == ["F"]
    assert any(kw.get("stage") == "chest_fine_tune" for _, kw in events)
    assert act._micro_step_count == 0  # Opened during GPS fine-tuning before vortex spiral even started!


def test_chest_gps_fine_tuning_self_corrects_camera_offset_and_rim_hops(monkeypatch):
    # 1) 90-deg camera skew -> detects drift, reverses, corrects bearing, and opens chest!
    outcome1, taps1, events1, _, _ = _run_chest_sim(
        monkeypatch, start_offset_m=(-2.2, 0.0), cam_offset_deg=90.0
    )
    assert outcome1 == "done"
    assert taps1 == ["F"]
    assert any(kw.get("stage") == "chest_tune_reverse" for _, kw in events1)

    # 2) Curb/step blocks ground walking at 1.3m -> triggers Space obstacle hop and opens chest!
    outcome2, taps2, events2, space_used, _ = _run_chest_sim(
        monkeypatch, start_offset_m=(-1.3, 0.0), blocked_until_space=True
    )
    assert outcome2 == "done"
    assert space_used is True
    assert taps2 == ["F"]
    assert any(kw.get("stage") == "chest_rim_jump" for _, kw in events2)


def test_chest_step_stop_check_pauses_between_every_step_and_clicks_f_when_prompt_fades_in():
    """After every spiral/fine-tune step, CollectAction MUST stop completely (~0.26s)
    so a chest [F] prompt that fades in while stationary is caught and pressed immediately."""
    import numpy as np

    f_img = _chest_f_img()
    empty_img = np.full((1212, 2000, 3), 50, dtype=np.uint8)
    held = set()
    ops = []
    taps = []
    now = 0.0
    step1_released_at = None

    def key_down(k):
        held.add(k)
        ops.append(("down", k, round(now, 3)))

    def key_up(k):
        nonlocal step1_released_at
        held.discard(k)
        ops.append(("up", k, round(now, 3)))
        if step1_released_at is None:
            step1_released_at = now

    # [F] only fades in 0.12s AFTER step 1 stops (while completely stationary)!
    def latest_frame(*a, **kw):
        visible = (
            step1_released_at is not None
            and (now - step1_released_at) >= 0.10
            and not held
            and len(taps) == 0
        )
        return NS(image=(f_img if visible else empty_img), ts=now)

    task = NS(
        route=NS(id="chest_xysg_122", region="xysg"),
        ocr=NS(recognize_region=lambda im, roi, **kw: NS(lines=[{"text": "宝箱", "score": 0.90}], compact=lambda: "宝箱")),
        nav_cfg={"collect": {"mimic_wait_sec": 0.0, "chest_clear_sec": 0.25}},
        clock=lambda: now,
        backend=NS(
            key_down=key_down,
            key_up=key_up,
            tap_key=lambda k, hold=0.06: taps.append(k),
            keyguard=NS(release_all=lambda: held.clear()),
        ),
        _emit=Mock(),
        _release_motion=Mock(),
        _latest_frame=latest_frame,
    )
    act = CollectAction(task)
    assert act.start(None, NS(mode="walk")) == "started"
    act._dismiss_reward_banner_if_shown = lambda im: False

    outcome = None
    for _ in range(60):
        now += 0.05
        outcome = act.tick(None)
        if outcome is not None:
            break

    assert outcome == "done"
    assert taps == ["F"]
    # Must have caught [F] during the stationary pause right after step 1 — NEVER started step 2 ("D")!
    assert [o[1] for o in ops if o[0] == "down"] == ["W"]


def test_chest_press_any_f_clears_multiple_stacked_f_without_ocr_and_caps_persistent_f():
    """Default chest mode ('看到 F 就直接交互，有几个按几个，清完就走'):
    - Zero OCR calls before pressing F (never skips flowers/chests/misreads)
    - Presses F once for each stacked [F] until all are gone, then finishes
    - Caps persistent [F] (e.g. signpost) cleanly without stalling."""
    import numpy as np

    f_img = _chest_f_img()
    empty_img = np.full((1212, 2000, 3), 50, dtype=np.uint8)

    # 1) 3 stacked [F] items (e.g. 岚灵花 + 宝箱 + 掉落物) -> presses F 3 times with 0 OCR calls and exits cleanly!
    ocr_mock = Mock(side_effect=AssertionError("OCR must NOT block chest press-any-F!"))
    taps = []
    now = 0.0
    task = NS(
        route=NS(id="chest_fls_123", region="fls"),
        ocr=NS(recognize_region=ocr_mock),
        nav_cfg={"collect": {"mimic_wait_sec": 0.0, "chest_clear_sec": 0.25}},
        clock=lambda: now,
        backend=NS(
            key_down=lambda k: None,
            key_up=lambda k: None,
            tap_key=lambda k, hold=0.06: taps.append(k),
            keyguard=NS(release_all=lambda: None),
        ),
        _emit=Mock(),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=(f_img if len(taps) < 3 else empty_img), ts=now),
    )
    act = CollectAction(task)
    assert act.start(None, NS(mode="walk")) == "started"
    act._dismiss_reward_banner_if_shown = lambda im: False
    outcome = None
    for _ in range(40):
        now += 0.12
        outcome = act.tick(None)
        if outcome is not None:
            break
    assert outcome == "done"
    assert taps == ["F", "F", "F"]
    ocr_mock.assert_not_called()

    # 2) Persistent [F] that never clears -> caps at max_chest_f_taps (e.g. 4) and moves on cleanly!
    taps2 = []
    now2 = 0.0
    task2 = NS(
        route=NS(id="chest_xysg_122", region="xysg"),
        nav_cfg={"collect": {"mimic_wait_sec": 0.0, "max_chest_f_taps": 4}},
        clock=lambda: now2,
        backend=NS(
            key_down=lambda k: None,
            key_up=lambda k: None,
            tap_key=lambda k, hold=0.06: taps2.append(k),
            keyguard=NS(release_all=lambda: None),
        ),
        _emit=Mock(),
        _release_motion=Mock(),
        _latest_frame=lambda *a, **kw: NS(image=f_img, ts=now2),
    )
    act2 = CollectAction(task2)
    assert act2.start(None, NS(mode="walk")) == "started"
    act2._dismiss_reward_banner_if_shown = lambda im: False
    outcome2 = None
    for _ in range(40):
        now2 += 0.12
        outcome2 = act2.tick(None)
        if outcome2 is not None:
            break
    assert outcome2 == "done"
    assert taps2 == ["F", "F", "F", "F"]







