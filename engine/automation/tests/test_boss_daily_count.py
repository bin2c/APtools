"""Tests for Boss daily remaining challenge count parsing and map reuse."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from engine.automation.core import boss_runtime
from engine.automation.core.teleport_track import _is_full_name, parse_daily_remaining


def test_is_full_name_handles_lv_and_ocr_noise():
    assert _is_full_name("森彩灵蝶", "森彩灵蝶") is True
    assert _is_full_name("LV.50森彩灵蝶", "森彩灵蝶") is True
    assert _is_full_name("Lv.50 森彩灵蝶", "森彩灵蝶") is True
    assert _is_full_name("@森彩《灵蝶", "森彩灵蝶") is True
    assert _is_full_name("森彩灵碟", "森彩灵蝶") is True
    assert _is_full_name("Lv、45怯“之翼", "怯影之翼") is True
    assert _is_full_name("岩卫", "火岩卫") is False
    assert _is_full_name("利牙虎", "森彩灵蝶") is False


def test_parse_daily_remaining_single_line():
    lines = [{"compact": "本日剩余挑战次数3/5", "y": 0.45}]
    assert parse_daily_remaining(lines) == (3, 5)


def test_parse_daily_remaining_split_two_lines():
    lines = [
        {"compact": "本日剩余挑战次数", "y": 0.45},
        {"compact": "3/5?", "y": 0.452},
    ]
    assert parse_daily_remaining(lines) == (3, 5)


def test_parse_daily_remaining_standalone_zero():
    lines = [{"compact": "0/5", "y": 0.46}]
    assert parse_daily_remaining(lines) == (0, 5)
    assert parse_daily_remaining([{"compact": "O/5", "y": 0.46}]) == (0, 5)


def test_parse_daily_remaining_handles_dash_and_garbled_boss_title():
    from engine.automation.core.teleport_v2 import TeleportController

    assert parse_daily_remaining([{"compact": "本日剩余挑战次数0-5", "y": 0.45}]) == (0, 5)
    assert parse_daily_remaining([
        {"compact": "本日剩余挑战次数", "y": 0.45},
        {"compact": "0-5", "y": 0.452},
    ]) == (0, 5)
    assert TeleportController._title_matches("； 《 0 角 斗 蜥", "角斗蜥") is True
    assert TeleportController._title_matches("； 0 雷 冠 牦", "雷冠牦") is True
    assert TeleportController._title_matches("不 雷 冠 牦", "雷冠牦") is True
    assert TeleportController._title_matches("铁鬃霸主", "角斗蜥") is False


def test_preset_boss_probes_separate_card_by_default_before_teleport():
    from unittest.mock import Mock
    from engine.automation.core.boss_follow import follow_plan

    tp = Mock()
    tp.teleport.return_value = SimpleNamespace(ok=True, reason="daily_limit_reached", stage="daily_limit")
    plan = SimpleNamespace(region="xysg")
    target = SimpleNamespace(name="菇噜噜", anchor_id="tp_dntm", preset_key="gululu", calibration=None)
    ok, reason = follow_plan(
        plan=plan, target=target, bus=Mock(), backend=Mock(), locator=Mock(), mount=Mock(),
        session=Mock(), teleport=tp, stop_event=threading.Event(), clock=lambda: 0.0,
        sleep=lambda _: None, report=Mock(), on_event=None, task_cfg={}, nav_cfg={},
    )
    assert (ok, reason) == (True, "daily_limit_reached")
    assert tp.teleport.call_args.kwargs["probe_separate_card"] is True


def test_boss_walk_cave_final_stretch_arrives_instead_of_locator_lost():
    """Reproduces 巨刺凶鸟 losing minimap lock ~20m from the Boss inside its cave/nest:
    instead of freezing and failing with locator_lost, walk-in completes or engages on Boss HUD."""
    import json
    from pathlib import Path
    from unittest.mock import Mock
    import numpy as np
    from engine.automation.core.boss_follow import follow_plan
    from engine.automation.core.route_plan import from_preset

    synthetic_cave = {
        "name": "巨刺凶鸟",
        "region": "xysg",
        "anchor": {"id": "1001001", "name": "巨刺凶鸟", "x": 5104.4, "y": 3331.8, "landing": [5104.4, 3331.8]},
        "points": [
            [5104.4, 3331.8],
            [5083.8, 3269.8],
            [5057.5, 3243.7],
            [5019.0, 3219.1],
            [4992.3, 3210.6],
            [4950.0, 3200.0],
            [4910.0, 3190.0],
        ],
        "land": 0,
        "lift": {},
    }
    plan = from_preset(synthetic_cave, key="synthetic_cave_bird", region="xysg")
    now = [0.0]

    def clk():
        return now[0]

    def slp(s):
        now[0] += s

    seq = [0]
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    boss_present = [False]

    class FakeBus:
        last_seq = 0
        hud = SimpleNamespace(
            detect=lambda _img, ts=None: SimpleNamespace(boss={"present": boss_present[0]}, loading=False),
            is_loading_or_transition=lambda _img: False,
        )
        def wait_next(self, _after, _timeout=0.06):
            seq[0] += 1
            now[0] += 0.2
            self.last_seq = seq[0]
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, source="wgc", width=640, height=360)

    # 2 landing frames at start, then walk through points 0 -> 1 -> 2 -> 3 -> 4 (~45.1m of 71.3m total,
    # leaving 26.2m into the cave), then locator drops (cave dark minimap), and Boss HP bar appears!
    fixes = [
        SimpleNamespace(region="xysg", x=5104.4, y=3331.8, heading=250.0, confidence=0.95),
        SimpleNamespace(region="xysg", x=5104.4, y=3331.8, heading=250.0, confidence=0.95),
        SimpleNamespace(region="xysg", x=5104.4, y=3331.8, heading=250.0, confidence=0.95),
        SimpleNamespace(region="xysg", x=5083.8, y=3269.8, heading=230.0, confidence=0.95),
        SimpleNamespace(region="xysg", x=5057.5, y=3243.7, heading=215.0, confidence=0.95),
        SimpleNamespace(region="xysg", x=5019.0, y=3219.1, heading=200.0, confidence=0.95),
        SimpleNamespace(region="xysg", x=4992.3, y=3210.6, heading=158.0, confidence=0.95),
    ]
    loc_calls = [0]

    class FakeLocator:
        def locate(self, _img, ts=None):
            i = loc_calls[0]
            loc_calls[0] += 1
            if i < len(fixes):
                return fixes[i]
            if i >= 12:
                boss_present[0] = True
            return None

    class FakeMount:
        def ensure_mode(self, mode):
            return SimpleNamespace(ok=True, mode=mode, reason="already", state=mode)

    class FakeBackend:
        focus_lost = False
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def is_foreground(self): return True
        def key_down(self, _k): pass
        def key_up(self, _k): pass
        def move_rel(self, _dx, _dy): pass
        def emergency_stop(self): pass

    tp = Mock()
    tp.teleport.return_value = SimpleNamespace(ok=True, reason="ok", stage="done")
    session = SimpleNamespace(cancelled=False, paused=False, touch=lambda: None)
    target = SimpleNamespace(name="巨刺凶鸟", anchor_id="1001001", preset_key="synthetic_cave_bird", calibration=None)

    ok, reason = follow_plan(
        plan=plan, target=target, bus=FakeBus(), backend=FakeBackend(), locator=FakeLocator(),
        mount=FakeMount(), session=session, teleport=tp, stop_event=threading.Event(),
        clock=clk, sleep=slp, report=lambda *a, **k: None, on_event=None,
        task_cfg={}, nav_cfg={"follow": {"forward_key": "W", "sprint_key": "SHIFT"}, "round005": {}},
    )
    assert ok is True
    assert reason in ("arrived_boss_visible", "arrived_blind_cave")


def test_cave_boss_walk_in_survives_flickering_minimap_turn_at_cave_mouth():
    """Reproduces live bug: 巨刺凶鸟 lost minimap at 26m, flickered back for 1 frame while
    turning 51 deg at edge 4 (16.5m left), then lost minimap again >1.8s after last aligned frame."""
    import json
    from pathlib import Path
    from unittest.mock import Mock
    import numpy as np
    from engine.automation.core.boss_follow import follow_plan
    from engine.automation.core.route_plan import from_preset

    raw = {
        "name": "巨刺凶鸟",
        "region": "xysg",
        "anchor": {"id": "1001001", "name": "巨刺凶鸟", "x": 5104.4, "y": 3331.8, "landing": [5104.4, 3331.8]},
        "points": [
            [5104.4, 3331.8],
            [5083.8, 3269.8],
            [5057.5, 3243.7],
            [5019.0, 3219.1],
            [4992.3, 3210.6],
            [4950.0, 3200.0],
            [4910.0, 3190.0],
        ],
        "land": 0,
        "lift": {},
    }
    plan = from_preset(raw, key="synthetic_cave_bird", region="xysg")
    pts = raw["points"]
    now = [100.0]
    seq = [0]
    img = np.full((360, 640, 3), 120, dtype=np.uint8)

    class FakeBus:
        last_seq = 0
        hud = SimpleNamespace(
            detect=lambda _img, ts=None: SimpleNamespace(loading=False, boss={"present": False}),
            is_loading_or_transition=lambda _img: False,
        )
        def wait_next(self, _after, _timeout=0.06):
            now[0] += 0.12
            seq[0] += 1
            self.last_seq = seq[0]
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, source="wgc", width=640, height=360)

    # 2 landing frames at pts[0], then walk to edge 3 (~26m left), lose fix for 12 frames (1.4s),
    # flicker back for 1 frame facing 51 deg off target at edge 4 (forward=False), then dark inside cave.
    fixes = [
        SimpleNamespace(x=pts[0][0], y=pts[0][1], region="xysg", confidence=0.95, heading=258.0),
        SimpleNamespace(x=pts[0][0], y=pts[0][1], region="xysg", confidence=0.95, heading=258.0),
        SimpleNamespace(x=pts[1][0], y=pts[1][1], region="xysg", confidence=0.95, heading=225.0),
        SimpleNamespace(x=pts[2][0], y=pts[2][1], region="xysg", confidence=0.95, heading=215.0),
        SimpleNamespace(x=pts[3][0], y=pts[3][1], region="xysg", confidence=0.95, heading=205.0),
        SimpleNamespace(x=pts[3][0], y=pts[3][1], region="xysg", confidence=0.95, heading=205.0),
    ]
    loc_calls = [0]

    class FakeLocator:
        def locate(self, _img, ts=None):
            i = loc_calls[0]
            loc_calls[0] += 1
            if i < len(fixes):
                return fixes[i]
            if i == 18:
                # Single flickering frame at edge 4 while turning 51 deg off target
                return SimpleNamespace(x=pts[4][0], y=pts[4][1], region="xysg", confidence=0.92, heading=178.0)
            return None

    class FakeMount:
        def ensure_mode(self, mode):
            return SimpleNamespace(ok=True, mode=mode, reason="already", state=mode)

    class FakeBackend:
        focus_lost = False
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def is_foreground(self): return True
        def key_down(self, _k): pass
        def key_up(self, _k): pass
        def move_rel(self, _dx, _dy): pass
        def emergency_stop(self): pass

    tp = Mock()
    tp.teleport.return_value = SimpleNamespace(ok=True, reason="ok", stage="done")
    session = SimpleNamespace(cancelled=False, paused=False, touch=lambda: None)
    target = SimpleNamespace(name="巨刺凶鸟", anchor_id="1001001", preset_key="synthetic_cave_bird", calibration=None)

    ok, reason = follow_plan(
        plan=plan, target=target, bus=FakeBus(), backend=FakeBackend(), locator=FakeLocator(),
        mount=FakeMount(), session=session, teleport=tp, stop_event=threading.Event(),
        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
        report=lambda *a, **k: None, on_event=None,
        task_cfg={}, nav_cfg={"follow": {"forward_key": "W", "sprint_key": "SHIFT"}, "round005": {}},
    )
    assert ok is True
    assert reason == "arrived_blind_cave"


def test_hover_climb_updates_last_good_frame_and_never_spams_stale_frame():
    """Reproduces live bug on 菜鸡 hover climb: `if pending: continue` skipped updating
    last_good_frame & session.touch(), causing every 60ms wait_next=None poll to pause
    the hover climb and release SPACE 1,000+ times."""
    import json
    from pathlib import Path
    from unittest.mock import Mock
    import numpy as np
    from engine.automation.core.boss_follow import follow_plan
    from engine.automation.core.route_plan import from_preset

    # Synthetic hover-climb flight preset with stationary lift at index 3 followed by forward flight
    pts_hover = [[3194.8, 6311.2], [3194.8, 6311.2], [3194.8, 6311.2], [3194.8, 6311.2]] + [
        [3194.8 + i * 10.0, 6311.2 - i * 6.0] for i in range(1, 29)
    ]
    short = {
        "name": "菜鸡",
        "region": "xysg",
        "anchor": {"id": "1000001", "name": "狼嚎平原·星脉节点", "x": 3194.8, "y": 6311.2, "landing": [3194.8, 6311.2]},
        "points": pts_hover,
        "lift": {"3": 1.0},
        "land": None,
    }
    plan = from_preset(short, key="synthetic_caiji", region="xysg")
    pts = short["points"]
    now = [100.0]
    seq = [0]
    polls = [0]
    touches = [0]
    events: list[tuple[str, dict]] = []
    img = np.full((360, 640, 3), 120, dtype=np.uint8)

    class FakeBus:
        last_seq = 0
        hud = SimpleNamespace(
            detect=lambda _img, ts=None: SimpleNamespace(loading=False, boss={"present": False}),
            is_loading_or_transition=lambda _img: False,
        )
        def wait_next(self, _after, _timeout=0.06):
            polls[0] += 1
            # Alternate: 1 real frame every 120ms, 1 None poll at 60ms in between (normal 15-30fps cadence!)
            now[0] += 0.06
            if polls[0] % 2 == 0:
                return None
            seq[0] += 1
            self.last_seq = seq[0]
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, source="wgc", width=640, height=360)

    # Stay right at waypoint 3 during hover climb, then advance to the end once climb resolves.
    stop_ev = threading.Event()
    climb_finished = [False]

    def on_ev(ev, fields):
        events.append((ev, fields))
        if ev == "altitude_done":
            climb_finished[0] = True
            stop_ev.set()

    loc_calls = [0]

    class FakeLocator:
        def locate(self, _img, ts=None):
            i = loc_calls[0]
            loc_calls[0] += 1
            # First 2 frames confirm landing at pts[0], then fly to pts[1], pts[2], and hover at pts[3]
            p = pts[0] if i < 2 else (pts[1] if i == 2 else (pts[2] if i == 3 else pts[3]))
            return SimpleNamespace(x=p[0], y=p[1], region="xysg", confidence=0.95, heading=90.0)

    class FakeMount:
        def ensure_mode(self, mode):
            return SimpleNamespace(ok=True, mode=mode, reason="ok", state=mode)

    class FakeBackend:
        focus_lost = False
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def is_foreground(self): return True
        def key_down(self, _k): pass
        def key_up(self, _k): pass
        def move_rel(self, _dx, _dy): pass
        def emergency_stop(self): pass

    tp = Mock()
    tp.teleport.return_value = SimpleNamespace(ok=True, reason="ok", stage="done")
    session = SimpleNamespace(cancelled=False, paused=False, touch=lambda: touches.__setitem__(0, touches[0] + 1))
    target = SimpleNamespace(name="菜鸡", anchor_id="1000001", preset_key="synthetic_caiji", calibration=None)

    follow_plan(
        plan=plan, target=target, bus=FakeBus(), backend=FakeBackend(), locator=FakeLocator(),
        mount=FakeMount(), session=session, teleport=tp, stop_event=stop_ev,
        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
        report=lambda *a, **k: None, on_event=on_ev,
        task_cfg={}, nav_cfg={"follow": {"forward_key": "W", "sprint_key": "SHIFT"}, "round005": {}},
    )
    assert climb_finished[0] is True, "Hover climb should complete cleanly without freezing!"
    stale_pauses = [f for ev, f in events if ev == "altitude_pause" and f.get("reason") == "stale_frame"]
    assert stale_pauses == [], f"Hover climb must NOT trigger stale_frame pauses on normal 60ms poll gaps: {stale_pauses}"
    assert touches[0] >= 5


def test_all_27_bosses_resolve_map_avatar_anchor_for_pre_teleport_probe():
    from engine.automation.core.anchor_catalog import default_anchor_catalog
    from engine.automation.core.teleport_track import _find_boss_anchor

    controller = SimpleNamespace(catalog=default_anchor_catalog())
    all_bosses = [
        "菇噜噜", "黄羽阿尔比", "巨刺凶鸟", "菜鸡", "森彩灵蝶", "铁鬃霸主", "柯瑞夏",
        "蓝羽西格尼", "怯影之翼", "阿玛尔蒂亚", "晶晶萤", "音霸蛙", "暗夜守望者",
        "森境鹿", "火岩卫", "雷雷云", "钻山蜥", "星鳐", "炎晶甲", "利牙虎", "猎燃狂鲨",
        "羊面悍狼", "蓝晶刺", "角斗蜥", "雷冠牦", "环影猴", "炎鬃霸主",
    ]
    for name in all_bosses:
        anc = _find_boss_anchor(controller, None, name)
        assert anc is not None, f"{name} missing map avatar anchor"
        assert anc.region in ("xysg", "fls")
        assert anc.icon_xy != (0.0, 0.0)


def test_parse_daily_remaining_ignores_invalid_or_noise():
    assert parse_daily_remaining([]) is None
    assert parse_daily_remaining([{"compact": "首通奖励", "y": 0.2}]) is None
    assert parse_daily_remaining([{"compact": "6/5", "y": 0.45}]) is None
    assert parse_daily_remaining([{"compact": "2026/12/19", "y": 0.45}]) is None


def test_post_fight_card_rereads_unchanged_count_without_reopening_map(monkeypatch):
    from unittest.mock import Mock

    from engine.automation.core import teleport_track

    controller = Mock(tp={})
    controller._detect_ui.return_value = "open_region"
    controller._verified_icon.return_value = (.5, .46)
    first_card, refreshed_card = object(), object()
    controller._wait_nonloading.side_effect = [first_card, refreshed_card]
    monkeypatch.setattr(teleport_track, "_open_map_any", lambda *_: (object(), "open_region", "xysg"))
    label = {"x": 0.5, "y": 0.5, "compact": "菜鸡"}
    monkeypatch.setattr(teleport_track, "_find_name_with_samples", lambda *_: (label, []))
    read_count = Mock(side_effect=[(5, 5), (4, 5)])
    monkeypatch.setattr(teleport_track, "read_daily_remaining", read_count)

    assert teleport_track.probe_boss_daily_remaining(
        controller, "菜鸡", region_hint="xysg", previous_remaining=5, keep_map_open=True
    ) == (4, 5)
    assert read_count.call_args_list[0].args == (controller, first_card)
    assert read_count.call_args_list[1].args == (controller, refreshed_card)
    controller.backend.click_normalized.assert_called_once()
    controller.backend.tap_key.assert_called_once()


def test_preset_boss_confirms_vanished_target_from_pre_and_post_counts(monkeypatch, tmp_path):
    probe_values = iter([(2, 5), (1, 5), (0, 5)])
    combat_calls: list[str] = []
    sleep_calls: list[float] = []
    messages: list[str] = []

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 0  # An unrelated starting beacon's card.
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: ({"route": True}, "caiji"))
    monkeypatch.setattr(boss_runtime, "from_preset", lambda *_a, **_kw: object())
    monkeypatch.setattr(boss_runtime, "_follow_plan", lambda **_kwargs: (True, "ok"))
    monkeypatch.setattr(
        boss_runtime,
        "probe_boss_daily_remaining",
        lambda _tp, _name, **_kw: next(probe_values),
    )
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **kwargs: (
            combat_calls.append(kwargs["target"].name)
            or {"victory": False, "reason": "target_vanished", "duration": 5.0, "ult": 1, "skill": 1, "kibo": 0}
        ),
    )
    monkeypatch.setattr(
        boss_runtime,
        "CaptureFrameBus",
        lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None),
    )
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self):
            pass
        def close(self):
            pass

    now = [0.0]
    def fake_clock():
        return now[0]
    def fake_sleep(sec):
        sleep_calls.append(sec)
        now[0] += sec

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("菜鸡", 3)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _step, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=fake_clock,
        sleep=fake_sleep,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0, "verify_daily_count": True}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )

    assert result["victory"] is True
    assert result["completed"] == 3
    assert combat_calls == ["菜鸡", "菜鸡"]
    assert any("战前核对：菜鸡 剩余挑战次数 2/5" in m for m in messages)
    assert any("2 → 1/5" in m for m in messages)
    assert abs(sum(sleep_calls) - 60.0) < 1.0
    assert any("已用完" in m or "已为 0" in m for m in messages)


def test_boss_runtime_sequential_in_place_and_map_count_verify(monkeypatch, tmp_path):
    order: list[str] = []
    approach_calls: list[str] = []
    sleep_calls: list[float] = []
    # 怯影之翼: round 1 combat says target_vanished, map count drops 3 -> 2 (confirmed kill!),
    # waits 60s in place, round 2 drops 2 -> 1 (confirmed kill!), then moves to 森彩灵蝶 (4 -> 3).
    reuse = []
    probe_map = {
        "怯影之翼": iter([(2, 5), (1, 5)]),
        "森彩灵蝶": iter([(3, 5)]),
    }
    init_counts = {"怯影之翼": iter([3]), "森彩灵蝶": iter([4])}

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(
        boss_runtime,
        "_approach_tracked",
        lambda **kwargs: (
            approach_calls.append(kwargs["target"].name)
            or setattr(kwargs["teleport"], "last_remaining_challenges", next(init_counts[kwargs["target"].name]))
            or (True, "ok")
        ),
    )
    monkeypatch.setattr(
        boss_runtime,
        "probe_boss_daily_remaining",
        lambda _tp, name, **_kw: reuse.append(_kw["keep_map_open"]) or next(probe_map[name]),
    )
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **kwargs: (
            order.append(kwargs["target"].name)
            or (
                {"victory": False, "reason": "target_vanished", "duration": 10.0, "ult": 1, "skill": 2, "kibo": 0}
                if kwargs["target"].name == "怯影之翼" and len(order) == 1
                else {"victory": True, "duration": 8.0, "ult": 1, "skill": 1, "kibo": 0}
            )
        ),
    )
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self):
            pass
        def close(self):
            pass

    now = [0.0]
    def fake_clock():
        return now[0]
    def fake_sleep(sec):
        sleep_calls.append(sec)
        now[0] += sec

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 2), ("森彩灵蝶", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda *_a, **_kw: None,
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=fake_clock,
        sleep=fake_sleep,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0, "verify_daily_count": True}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert order == ["怯影之翼", "怯影之翼", "森彩灵蝶"]
    assert approach_calls == ["怯影之翼", "森彩灵蝶"]
    assert abs(sum(sleep_calls) - 60.0) < 1.0
    assert reuse == [False, True, False]
    assert result["confirmed"] == 3 and result["completed"] == 3


def test_boss_runtime_continues_when_map_count_not_decreased(monkeypatch, tmp_path):
    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 5
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(boss_runtime, "_approach_tracked", lambda **_kwargs: (True, "ok"))
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", lambda *_a, **_kw: (5, 5))
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **_kwargs: {"victory": True, "duration": 6.0, "ult": 1, "skill": 1, "kibo": 0},
    )
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self):
            pass
        def close(self):
            pass

    states = []
    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 2)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda *_a, **_kw: states.append(_a[0]),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=lambda: 0.0,
        sleep=lambda _s: None,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0, "verify_daily_count": True}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )
    assert result["reason"] == "finished"
    assert result["confirmed"] == 0 and result["unconfirmed"] == 2
    assert states[-1] == "DONE" and "SUSPENDED_CHECKPOINT" not in states


def test_boss_runtime_skips_immediately_when_already_zero(monkeypatch, tmp_path):
    combat_calls: list[str] = []
    messages: list[str] = []

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 0
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(boss_runtime, "_approach_tracked", lambda **_kwargs: (True, "daily_limit_reached"))
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **kwargs: combat_calls.append(kwargs["target"].name) or {"victory": True},
    )
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self):
            pass
        def close(self):
            pass

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("森彩灵蝶", 2)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _step, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=lambda: 0.0,
        sleep=lambda _s: None,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0, "verify_daily_count": True}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )

    assert result["victory"] is True
    assert result["completed"] == 2
    assert combat_calls == []
    assert any("已为 0" in m for m in messages)


def test_already_open_map_checks_boss_before_ordinary_beacon(monkeypatch):
    from unittest.mock import Mock
    from engine.automation.core import teleport_track

    controller = Mock(tp={})
    controller._detect_ui.return_value = "open_region"
    frame = object()
    controller._fresh_frame.return_value = frame
    controller._bring_clickable.return_value = (frame, None, (0.4, 0.5))
    anchor = SimpleNamespace(name="狼嚎平原·星脉节点", local_id="test")
    probe = Mock(return_value=(0, 5))
    monkeypatch.setattr(teleport_track, "probe_boss_daily_remaining", probe)
    result = boss_runtime.TeleportController._attempt(controller, anchor, "xysg", 1, None, "菜鸡")
    assert result.ok and result.reason == "daily_limit_reached"
    probe.assert_called_once_with(controller, "菜鸡", region_hint="xysg", open_frame=frame, keep_map_open=True)
    controller._bring_clickable.assert_not_called()
    controller.backend.click_normalized.assert_not_called()
    assert [call.args[0] for call in controller.backend.tap_key.call_args_list] == ["ESC"]


def test_all_boss_targets_have_big_map_avatar_anchor():
    from engine.automation.core.anchor_catalog import AnchorCatalog
    from engine.automation.core.boss_engagement import BossTargetCatalog
    from engine.automation.core import teleport_track

    boss_catalog = BossTargetCatalog()
    anchor_catalog = AnchorCatalog()
    ctrl = SimpleNamespace(catalog=anchor_catalog)
    all_names = sorted(set(boss_catalog._presets.keys()) | {"柯瑞夏", "阿玛尔蒂亚"})
    assert len(all_names) >= 27
    missing = []
    for name in all_names:
        target = boss_catalog.resolve(name)
        anchor = teleport_track._find_boss_anchor(ctrl, target.region, target.name)
        if anchor is None or not anchor.icon_xy:
            missing.append(target.name)
    assert missing == [], f"Bosses missing big-map avatar anchor: {missing}"


def test_map_failure_retries_at_tail_without_phantom_kill(monkeypatch, tmp_path):
    from unittest.mock import Mock
    calls, states = [], []
    def approach(target, teleport, **kwargs):
        calls.append(target.name)
        if target.name == "阿玛尔蒂亚":
            return False, "map_transform_low_confidence"
        teleport.last_remaining_challenges = 0
        return True, "daily_limit_reached"
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _: (None, None))
    monkeypatch.setattr(boss_runtime, "_approach_tracked", approach)
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda *_a, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())
    backend = Mock()
    backend.keyguard.empty = True
    result = boss_runtime.run_boss_queue_round005(
        hwnd=0, queue=[("阿玛尔蒂亚", 1), ("柯瑞夏", 1)], slot_classes_raw="",
        stop_event=threading.Event(), emit_state=lambda *args, **kw: states.append((args, kw)),
        cap=SimpleNamespace(), ocr_worker=SimpleNamespace(), diag_dir=tmp_path / "diag",
        locator=SimpleNamespace(), backend_factory=lambda: backend)
    assert calls == ["阿玛尔蒂亚", "柯瑞夏", "阿玛尔蒂亚"]
    assert result["completed"] == 2 and result["confirmed"] == 0
    assert len(result["approach_failed"]) == 1 and states[-1][0][0] == "DONE"
    assert any(kw.get("checkpoint", {}).get("bossOrder") == [1, 0] for _, kw in states)
    assert all(args[0] != "SUSPENDED_CHECKPOINT" for args, _ in states)

    saved = next(kw["checkpoint"] for args, kw in states if args[1] == 1 and args[4])
    calls.clear()
    resumed = boss_runtime.run_boss_queue_round005(
        hwnd=0, queue=[("阿玛尔蒂亚", 1), ("柯瑞夏", 1)], slot_classes_raw="",
        start_step=1, checkpoint_detail=saved, stop_event=threading.Event(),
        emit_state=lambda *args, **kw: None, cap=SimpleNamespace(), ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "resume", locator=SimpleNamespace(), backend_factory=lambda: backend)
    assert calls == ["阿玛尔蒂亚"] and resumed["reason"] == "finished"


def test_boss_first_teleport_clamps_5_rounds_to_3_remaining(monkeypatch, tmp_path):
    """Planned 5 rounds for a Boss with only 3/5 remaining fights 3 times then switches immediately."""
    combat_calls: list[str] = []
    approach_calls: list[str] = []
    sleep_calls: list[float] = []
    messages: list[str] = []
    probe_map = {
        "怯影之翼": iter([(2, 5), (1, 5), (0, 5)]),
        "森彩灵蝶": iter([(4, 5)]),
    }
    init_counts = {"怯影之翼": iter([3]), "森彩灵蝶": iter([5])}

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(
        boss_runtime,
        "_approach_tracked",
        lambda **kwargs: (
            approach_calls.append(kwargs["target"].name)
            or setattr(kwargs["teleport"], "last_remaining_challenges", next(init_counts[kwargs["target"].name]))
            or (True, "ok")
        ),
    )
    monkeypatch.setattr(
        boss_runtime,
        "probe_boss_daily_remaining",
        lambda _tp, name, **_kw: next(probe_map[name]),
    )
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **kwargs: (
            combat_calls.append(kwargs["target"].name)
            or {"victory": True, "duration": 6.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}
        ),
    )
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self):
            pass
        def close(self):
            pass

    now = [0.0]
    def fake_clock():
        return now[0]
    def fake_sleep(sec):
        sleep_calls.append(sec)
        now[0] += sec

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 5), ("森彩灵蝶", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _step, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=fake_clock,
        sleep=fake_sleep,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0, "verify_daily_count": True}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 4
    assert result["completed"] == 6
    assert combat_calls == ["怯影之翼", "怯影之翼", "怯影之翼", "森彩灵蝶"]
    assert approach_calls == ["怯影之翼", "森彩灵蝶"]
    # Only waited 60s twice (between rounds 1->2 and 2->3), NOT after round 3 when remaining hit 0.
    assert abs(sum(sleep_calls) - 120.0) < 1.0
    assert any("自动钳制为 3 次" in m for m in messages)


def test_boss_single_dead_slot_triggers_waypoint_revive_and_reteleports(monkeypatch, tmp_path):
    """Post-combat single character death revives via waypoint, clears in-place wait, then re-approaches."""
    combat_calls: list[str] = []
    approach_calls: list[str] = []
    revive_calls: list[str] = []
    sleep_calls: list[float] = []
    probe_values = iter([(3, 5)])

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 5
            self.last_daily_limit = 5

    init_counts = iter([5, 4])
    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(
        boss_runtime,
        "_approach_tracked",
        lambda **kwargs: (
            approach_calls.append(kwargs["target"].name)
            or setattr(kwargs["teleport"], "last_remaining_challenges", next(init_counts))
            or (True, "ok")
        ),
    )
    monkeypatch.setattr(
        boss_runtime,
        "probe_boss_daily_remaining",
        lambda _tp, _name, **_kw: next(probe_values),
    )
    monkeypatch.setattr(
        boss_runtime,
        "_revive_via_waypoint",
        lambda _tp, _be, target, _sess, _slp: (revive_calls.append(target.name) or True),
    )
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **kwargs: (
            combat_calls.append(kwargs["target"].name)
            or {
                "victory": True,
                "duration": 8.0,
                "ult": 1,
                "skill": 1,
                "kibo": 0,
                "dead_slots": [3] if len(combat_calls) == 1 else [],
            }
        ),
    )
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self):
            pass
        def close(self):
            pass

    now = [0.0]
    def fake_clock():
        return now[0]
    def fake_sleep(sec):
        sleep_calls.append(sec)
        now[0] += sec

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 2)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda *_a, **_kw: None,
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=fake_clock,
        sleep=fake_sleep,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 2
    assert revive_calls == ["怯影之翼"]
    # Round 2 re-approached instead of waiting 60s in place because we left to revive.
    assert approach_calls == ["怯影之翼", "怯影之翼"]
    assert sum(sleep_calls) == 0.0


def test_boss_party_wipe_skips_remaining_rounds_and_moves_to_next_boss(monkeypatch, tmp_path):
    """On party_wiped (CHALLENGE FAILED -> clicked 复苏), skip remaining rounds of current Boss and fight next Boss."""
    combat_calls: list[str] = []
    approach_calls: list[str] = []
    messages: list[str] = []

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 5
            self.last_daily_limit = 5

    init_counts = iter([5, 5])
    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(
        boss_runtime,
        "_approach_tracked",
        lambda **kwargs: (
            approach_calls.append(kwargs["target"].name)
            or setattr(kwargs["teleport"], "last_remaining_challenges", next(init_counts))
            or (True, "ok")
        ),
    )
    monkeypatch.setattr(
        boss_runtime,
        "probe_boss_daily_remaining",
        lambda _tp, _name, **_kw: (4, 5),
    )

    def fake_combat(**kwargs):
        name = kwargs["target"].name
        combat_calls.append(name)
        if name == "怯影之翼":
            return {
                "victory": False,
                "reason": "party_wiped",
                "wiped": True,
                "revive_clicked": True,
                "duration": 12.0,
                "ult": 1,
                "skill": 1,
                "kibo": 0,
                "dead_slots": [],
            }
        return {"victory": True, "duration": 7.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}

    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self):
            pass
        def close(self):
            pass

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 3), ("森彩灵蝶", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _step, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=lambda: 0.0,
        sleep=lambda _s: None,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 1
    assert result["unconfirmed"] == 1
    assert result["completed"] == 4
    assert combat_calls == ["怯影之翼", "森彩灵蝶"]
    assert approach_calls == ["怯影之翼", "森彩灵蝶"]
    assert any("全灭" in m and "跳过" in m for m in messages)


def test_boss_focus_lost_pauses_and_extends_respawn_wait(monkeypatch, tmp_path):
    """Losing window focus during the 60s respawn wait releases keys, pauses, and extends wait_until."""
    now = [0.0]
    messages: list[str] = []
    probe_values = iter([(3, 5)])

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 5
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(boss_runtime, "_approach_tracked", lambda **_kwargs: (True, "ok"))
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", lambda *_a, **_kw: next(probe_values))
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **_kwargs: {"victory": True, "duration": 5.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []},
    )
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FocusFakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
            self.emergency_stops = 0
        def _is_foreground(self):
            # Simulate alt-tabbing away between t=10.0s and t=25.0s (15s unfocused).
            return not (10.0 <= now[0] < 25.0)
        def emergency_stop(self):
            self.emergency_stops += 1
        def close(self):
            pass

    backend_holder = []
    def factory():
        be = FocusFakeBackend()
        backend_holder.append(be)
        return be

    def fake_clock():
        return now[0]
    def fake_sleep(sec):
        now[0] += sec

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 2)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _step, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=fake_clock,
        sleep=fake_sleep,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=factory,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 2
    # 60s active wait + 15s unfocused pause = ~75s total elapsed.
    assert 74.0 <= now[0] <= 76.5
    assert backend_holder[0].emergency_stops >= 1
    assert any("失焦" in m for m in messages)


def test_combat_hud_wipe_screen_multi_resolution_and_combat_click():
    """Synthetic CHALLENGE FAILED screen is detected at 720p/1080p/1440p/4K and clicks '复苏'."""
    import cv2
    import numpy as np
    from engine.automation.core.boss_combat_runtime import run_combat_round
    from engine.automation.core.boss_engagement import BossTargetCatalog, EngagementTracker
    from engine.automation.perception.combat_hud import CombatHud

    def make_wipe_frame(w: int, h: int) -> np.ndarray:
        # Dark top fading to light grey bottom + centered white pill with dark center text.
        grad = np.linspace(16, 220, h, dtype=np.uint8)[:, None, None]
        img = np.repeat(np.repeat(grad, w, axis=1), 3, axis=2)
        x1, x2 = int(w * 0.402), int(w * 0.583)
        y1, y2 = int(h * 0.719), int(h * 0.766)
        img[y1:y2, x1:x2] = (242, 242, 242)
        # Simulated dark "复苏" glyphs in the center of the capsule
        tx1, tx2 = int(w * 0.478), int(w * 0.506)
        ty1, ty2 = int(h * 0.733), int(h * 0.752)
        img[ty1:ty2, tx1:tx2] = (75, 75, 75)
        return img

    hud = CombatHud()
    for sz in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)):
        frame = make_wipe_frame(*sz)
        assert hud.loading_reason(frame) == ""
        wipe = hud.detect_wipe_screen(frame)
        assert wipe["wiped"] is True, f"failed at {sz}: {wipe}"
        assert wipe["revive_pos"] == (0.492, 0.742)

    # Verify run_combat_round clicks '复苏' and returns party_wiped.
    wipe_img = make_wipe_frame(1920, 1080)
    normal_img = np.full((1080, 1920, 3), 90, dtype=np.uint8)
    now = [0.0]
    seq = [0]

    class FakeBus:
        last_seq = 0
        def wait_next(self, after_seq, timeout=0.08):
            seq[0] += 1
            now[0] += 0.1
            img = wipe_img if seq[0] <= 2 else normal_img
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1920, height=1080)

    clicks = []
    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def click_normalized(self, x, y, button="left", hold=0.06):
            clicks.append((round(x, 3), round(y, 3), button))

    target = BossTargetCatalog().resolve("怯影之翼")
    res = run_combat_round(
        bus=FakeBus(),
        backend=FakeBackend(),
        hud=CombatHud(clock=lambda: now[0]),
        encounter=SimpleNamespace(detect_lock_marker=lambda _img: (False, 0.0)),
        tracker=EngagementTracker(target),
        target=target,
        ocr=None,
        stop_event=threading.Event(),
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        report=lambda *_a, **_kw: None,
        max_duration_sec=15.0,
    )
    assert res["reason"] == "party_wiped"
    assert res["wiped"] is True
    assert res["revive_clicked"] is True
    assert clicks == [(0.492, 0.742, "left")]


def test_combat_not_spawned_sweeps_360_and_exits_without_hanging_240s():
    """When Boss is not visible after pre-combat check, sweep 360° and exit cleanly (~12-15s) instead of hanging 240s."""
    import numpy as np
    from engine.automation.core.boss_combat_runtime import run_combat_round
    from engine.automation.core.boss_engagement import BossTargetCatalog, EngagementTracker
    from engine.automation.perception.combat_hud import CombatHud

    blank = np.full((720, 1280, 3), 90, dtype=np.uint8)
    now = [0.0]
    seq = [0]

    class FakeBus:
        last_seq = 0
        def wait_next(self, after_seq, timeout=0.08):
            seq[0] += 1
            now[0] += 0.1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=blank, width=1280, height=720)

    moves = []
    clicks = []
    keys = []
    ocr_calls = [0]

    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def move_rel(self, dx, dy=0): moves.append((dx, dy))
        def click(self, button="left", hold=0.04): clicks.append(button)
        def tap_key(self, key, hold=0.05): keys.append(key)
        def key_up(self, key): pass

    class FakeOcr:
        def recognize_region(self, img, roi, scale=1.0):
            ocr_calls[0] += 1
            return SimpleNamespace(lines=[])

    hud = CombatHud(clock=lambda: now[0])
    snap = hud.detect(blank, ts=0)
    snap.party["alive_slots_raw"] = [1]
    hud.detect = lambda *a, **kw: snap
    target = BossTargetCatalog().resolve("蓝晶刺")
    res = run_combat_round(
        bus=FakeBus(),
        backend=FakeBackend(),
        hud=hud,
        encounter=SimpleNamespace(detect_lock_marker=lambda _img: (False, 0.0)),
        tracker=EngagementTracker(target),
        target=target,
        ocr=FakeOcr(),
        stop_event=threading.Event(),
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        report=lambda *_a, **_kw: None,
        max_duration_sec=240.0,
        boss_config={"engage_grace_sec": 12.0},
    )
    assert res["reason"] == "not_spawned"
    assert res["duration"] < 15.0
    assert not set(keys).intersection("WASD")
    assert len(moves) >= 8
    assert "middle" in clicks
    assert ocr_calls[0] == 0


def test_boss_exception_in_one_target_skips_and_completes_remaining_queue(monkeypatch, tmp_path):
    """If one Boss raises an unexpected exception, release keys, skip it, and finish the next Boss."""
    combat_calls: list[str] = []
    messages: list[str] = []

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 5
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(boss_runtime, "_approach_tracked", lambda **_kwargs: (True, "ok"))
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", lambda *_a, **_kw: (4, 5))

    def flaky_combat(**kwargs):
        name = kwargs["target"].name
        combat_calls.append(name)
        if name == "怯影之翼":
            raise RuntimeError("simulated_ocr_crash")
        return {"victory": True, "duration": 5.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}

    monkeypatch.setattr(boss_runtime, "run_combat_round", flaky_combat)
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _cap, **_kwargs: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kwargs: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
            self.stops = 0
        def emergency_stop(self):
            self.stops += 1
        def close(self):
            pass

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 1), ("森彩灵蝶", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _step, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=lambda: 0.0,
        sleep=lambda _s: None,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )
    assert result["reason"] == "finished"
    assert result["victory"] is True
    assert result["confirmed"] == 1
    assert result["unconfirmed"] == 1
    assert combat_calls == ["怯影之翼", "森彩灵蝶"]
    assert any("战斗阶段异常" in m and "继续队列下一个目标" in m for m in messages)


def test_ensure_main_hud_avoids_opening_esc_and_closes_accidental_esc_menu():
    import numpy as np
    from engine.automation.core.teleport_v2 import TeleportController
    from engine.automation.perception.combat_hud import CombatHud

    # Build a textured 720p frame (simulating real game graphics, std > 8)
    rng = np.random.default_rng(11)
    esc_menu_img = rng.integers(30, 140, size=(720, 1280, 3), dtype=np.uint8)
    hud_img = esc_menu_img.copy()
    hud = CombatHud()
    # Paint bright white HP bar in slot 1 so detect_party_slots sees alive_slots_raw=[1]
    slot1 = hud.rois["party_slots"][0]["hp"]
    x1, y1, x2, y2 = int(slot1[0] * 1280), int(slot1[1] * 720), int(slot1[2] * 1280), int(slot1[3] * 720)
    hud_img[y1:y2, x1:x2] = (245, 245, 245)

    taps = []
    screen = ["hud"]

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def tap_key(self, key, hold=0.06):
            taps.append(key)
            if key == "ESC":
                screen[0] = "esc" if screen[0] == "hud" else "hud"

    ctrl = TeleportController(hub=None, backend=_Backend(), ui_detector=lambda _f, _r: "world")
    ctrl.hud = hud
    ctrl._fresh_frame = lambda _t: SimpleNamespace(image=hud_img if screen[0] == "hud" else esc_menu_img)
    ctrl._sleep_checked = lambda _s: None

    # 1. Already on main HUD -> must NOT press ESC!
    assert ctrl._ensure_main_hud("fls", max_esc=2, known_open=True) is True
    assert taps == [], "must never press ESC when main gameplay HUD is already visible"

    ctrl._ocr_lines = lambda *_: [{"text": "退出游戏"}] if screen[0] == "esc" else []
    # 2. ESC pause menu accidentally open -> presses ESC ONCE, sees main HUD, stops!
    screen[0] = "esc"
    assert ctrl._ensure_main_hud("fls", max_esc=2, known_open=True) is True
    assert taps == ["ESC"]
    assert screen[0] == "hud"

    # 3. _revive_via_waypoint must NOT blindly tap ESC before calling teleport.
    taps.clear()
    tp_called = []
    fake_tp = SimpleNamespace(teleport=lambda reg, choice, default_id: (tp_called.append((reg, choice)), SimpleNamespace(ok=True))[1])
    assert boss_runtime._revive_via_waypoint(fake_tp, _Backend(), SimpleNamespace(region="fls", anchor_id="1011001"), None, lambda _s: None) is True
    assert taps == [], "_revive_via_waypoint must not blindly press ESC on main HUD"
    assert tp_called == [("fls", "1011001")]


def test_detect_boss_hp_bar_detects_low_hp_sliver_and_rejects_right_noise():
    import numpy as np
    from engine.automation.perception.combat_hud import CombatHud

    hud = CombatHud()
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    x1, y1, x2, y2 = [
        int(hud.rois["boss_hp_bar"][0] * 1920),
        int(hud.rois["boss_hp_bar"][1] * 1080),
        int(hud.rois["boss_hp_bar"][2] * 1920),
        int(hud.rois["boss_hp_bar"][3] * 1080),
    ]
    bar_w = x2 - x1
    bar_h = y2 - y1
    cy = y1 + int(round(bar_h * float(hud.th["boss"]["row_center"])))

    # 1.5% HP red sliver anchored at the left edge of the Boss HP bar (BGR pure bright red)
    sliver_w = max(8, int(bar_w * 0.015))
    frame[max(y1, cy - 3):min(y2, cy + 4), x1:x1 + sliver_w] = (20, 30, 235)
    res = hud.detect_boss_hp_bar(frame)
    assert res["present"] is True
    assert 0.008 <= res["hp_ratio"] <= 0.025

    # Stray red patch on the far right edge must NOT trigger false positive
    noise_frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    noise_frame[max(y1, cy - 3):min(y2, cy + 4), x2 - sliver_w:x2] = (20, 30, 235)
    assert hud.detect_boss_hp_bar(noise_frame)["present"] is False


def test_combat_does_not_false_kill_when_nameplate_alive_on_low_hp():
    import numpy as np
    from engine.automation.core.boss_combat_runtime import run_combat_round
    from engine.automation.core.boss_engagement import BossTarget, EngagementTracker

    target = BossTarget("boss:柯瑞夏", "柯瑞夏", "fls", None, "1011002", "1011002", None, "untracked")
    tracker = EngagementTracker(target, kill_hp_ratio=0.004)

    # Timeline mirrors real Kereixia log:
    # 0..2s: hp drops 0.20 -> 0.026 (target_seen=True, min_hp=0.026)
    # 2..9s: boss_present=False (HP bar too thin), lock flickers False/True, nameplate "柯瑞夏" still visible!
    #        Must NOT false-kill AND must keep clicking left-attack to finish off the Boss!
    # 9..15.5s: Boss actually dies -> boss_present=False, locked=False, nameplate=None -> kills cleanly after >=5.5s!
    now = [0.0]
    seq = [0]
    attacks = []
    blank = np.full((720, 1280, 3), 60, dtype=np.uint8)

    class _Bus:
        last_seq = 0
        def wait_next(self, _seq, timeout=0.08):
            now[0] += 0.25
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=blank)

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def is_foreground(self): return True
        def emergency_stop(self): pass
        def key_up(self, _k): pass
        def tap_key(self, _k, hold=0.05): pass
        def click(self, btn, hold=0.05):
            if btn == "left":
                attacks.append(now[0])
        def move_rel(self, _dx, _dy): pass

    class _Hud:
        rotation_cfg = {"default_tap_hold_sec": 0.05, "light_hold_sec": 0.05, "heavy_hold_sec": 0.5}
        def parse_slot_classes(self, _raw): return ["auto", "auto", "auto"]
        def detect(self, _img, ts=0.0, update_streak: bool = True):
            if ts <= 2.0:
                hp = max(0.026, 0.20 - ts * 0.09)
                boss = {"present": True, "hp_ratio": hp}
            else:
                boss = {"present": False, "hp_ratio": 0.0}
            return SimpleNamespace(
                loading=False, death=False, wipe={"wiped": False},
                party={"alive_slots": [1, 2, 3], "alive_slots_raw": [1, 2, 3]},
                boss=boss,
            )

    class _Enc:
        def detect_lock_marker(self, _img):
            t = now[0]
            if t <= 2.0:
                return True, 0.9
            if t <= 9.0:
                # Flickering lock during low-HP finish phase (every 1.0s)
                return (int(t * 4) % 4 == 0), 0.5
            return False, 0.0

    def _name_provider(_frame):
        return "柯瑞夏" if now[0] <= 9.0 else None

    result = run_combat_round(
        bus=_Bus(), backend=_Backend(), hud=_Hud(), encounter=_Enc(),
        tracker=tracker, target=target, ocr=None, class_slots_raw="auto,auto,auto",
        stop_event=threading.Event(), clock=lambda: now[0], sleep=lambda _s: None,
        report=lambda _m, _f=None: None, known_names=("柯瑞夏",),
        max_duration_sec=30.0, name_provider=_name_provider, boss_config={},
    )
    assert result["victory"] is True
    assert result["reason"] == "boss_defeated"
    # Must NOT have declared kill during 2.0..9.0s while nameplate/lock was still alive!
    assert now[0] >= 14.5, f"False kill fired too early at t={now[0]:.2f}s"
    # Must have kept attacking during the 2.0..9.0s low-HP sliver phase!
    finish_attacks = [t for t in attacks if 2.5 <= t <= 9.0]
    assert len(finish_attacks) >= 4, f"Expected finish-off attacks while nameplate visible, got {finish_attacks}"


def test_mythical_boss_daily_probe_falls_back_to_anchor_geometry(monkeypatch):
    from unittest.mock import Mock
    from engine.automation.core import teleport_track
    from engine.automation.core.contracts import Anchor

    krx_anchor = Anchor(
        region="fls", local_id="1011002", source_id="",
        category="mythical_boss", icon_xy=(100.0, 200.0), spawn_xy=(100.0, 200.0),
        name="幻域兽·柯瑞夏",
    )
    panel_obj = object()
    controller = Mock(tp={})
    controller.catalog = SimpleNamespace(by_region={"fls": {"1011002": krx_anchor}})
    controller._detect_ui.return_value = "open_region"
    controller._bring_clickable.return_value = (object(), object(), (0.467, 0.814))
    controller._select_target_panel.return_value = panel_obj
    monkeypatch.setattr(teleport_track, "_open_map_any", lambda *_: (object(), "open_region", "fls"))
    monkeypatch.setattr(teleport_track, "_find_name_with_samples", lambda *_: (None, []))
    monkeypatch.setattr(teleport_track, "read_daily_remaining", lambda _c, p: (4, 5) if p is panel_obj else (None, None))

    assert teleport_track.probe_boss_daily_remaining(controller, "柯瑞夏", region_hint="fls") == (4, 5)
    controller._bring_clickable.assert_called_once()
    controller._select_target_panel.assert_called_once()


def test_boss_counts_first_does_not_waste_slot_on_in_place_miss(monkeypatch, tmp_path):
    """In-place not_spawned must not burn a kill slot; finish all Boss A kills before Boss B."""
    combat_seq: list[str] = []
    approach_seq: list[str] = []
    rem = {"铁鬃霸主": 3, "菜鸡": 2}
    tiezong_attempts = [0]

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5
            self.last_count_boss = None

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _t: (None, None))
    monkeypatch.setattr(
        boss_runtime, "_approach_tracked",
        lambda **kw: (
            approach_seq.append(kw["target"].name)
            or setattr(kw["teleport"], "last_remaining_challenges", rem[kw["target"].name])
            or (True, "ok")
        ),
    )

    def fake_combat(**kw):
        name = kw["target"].name
        combat_seq.append(name)
        if name == "铁鬃霸主":
            tiezong_attempts[0] += 1
            if tiezong_attempts[0] == 2:
                # 2nd attempt (after 60s in-place wait) misses spawn -> must NOT burn a slot!
                return {"victory": False, "reason": "not_spawned", "duration": 12.0, "ult": 0, "skill": 0, "kibo": 0, "dead_slots": []}
        rem[name] = max(0, rem[name] - 1)
        return {"victory": True, "reason": "boss_defeated", "duration": 8.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}

    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", lambda _tp, name, **_kw: (rem[name], 5))
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _c, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def close(self): pass

    now = [0.0]
    result = boss_runtime.run_boss_queue_round005(
        hwnd=0, queue=[("铁鬃霸主", 3), ("菜鸡", 2)], slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(), emit_state=lambda *_a, **_kw: None,
        cap=SimpleNamespace(), ocr_worker=SimpleNamespace(), diag_dir=tmp_path / "diag",
        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0, "verify_daily_count": True}},
        nav_config={"round005": {}}, backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 5
    assert result["completed"] == 5
    assert rem == {"铁鬃霸主": 0, "菜鸡": 0}
    # All 4 combat attempts on 铁鬃霸主 (3 kills + 1 in-place miss retry) happen BEFORE any 菜鸡!
    assert combat_seq == ["铁鬃霸主", "铁鬃霸主", "铁鬃霸主", "铁鬃霸主", "菜鸡", "菜鸡"]
    # 铁鬃霸主 only re-teleported once after the in-place miss (total 2 approaches instead of 4)
    assert approach_seq == ["铁鬃霸主", "铁鬃霸主", "菜鸡"]


def test_boss_approach_error_defers_entire_boss_block_to_tail(monkeypatch, tmp_path):
    """If Boss A fails approach, defer ALL remaining rounds of Boss A as one block so Boss B finishes first."""
    combat_seq: list[str] = []
    approach_seq: list[str] = []
    caiji_failed_once = [False]
    rem = {"菜鸡": 5, "蓝羽西格尼": 5}

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _t: (None, None))

    def fake_approach(**kw):
        name = kw["target"].name
        approach_seq.append(name)
        if name == "菜鸡" and not caiji_failed_once[0]:
            caiji_failed_once[0] = True
            return False, "no_progress"
        kw["teleport"].last_remaining_challenges = rem[name]
        return True, "ok"

    def fake_combat(**kw):
        name = kw["target"].name
        combat_seq.append(name)
        rem[name] -= 1
        return {"victory": True, "reason": "boss_defeated", "duration": 6.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}

    monkeypatch.setattr(boss_runtime, "_approach_tracked", fake_approach)
    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", lambda _tp, name, **_kw: (rem[name], 5))
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _c, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def close(self): pass

    now = [0.0]
    result = boss_runtime.run_boss_queue_round005(
        hwnd=0, queue=[("菜鸡", 3), ("蓝羽西格尼", 2)], slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(), emit_state=lambda *_a, **_kw: None,
        cap=SimpleNamespace(), ocr_worker=SimpleNamespace(), diag_dir=tmp_path / "diag",
        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}}, backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 5
    assert result["completed"] == 5
    # 菜鸡 failed approach -> ALL 3 rounds deferred together -> 蓝羽西格尼 finishes BOTH rounds first -> then 菜鸡 finishes ALL 3 rounds!
    assert approach_seq == ["菜鸡", "蓝羽西格尼", "菜鸡"]
    assert combat_seq == ["蓝羽西格尼", "蓝羽西格尼", "菜鸡", "菜鸡", "菜鸡"]


def test_boss_retry_credits_missed_kill_from_pre_fight_daily_count(monkeypatch, tmp_path):
    """If post-fight map OCR missed a real kill, retry reads the lower daily count and credits it without over-farming."""
    combat_seq: list[str] = []
    rem = {"钻山蜥": 5, "黄羽阿尔比": 5}
    zuan_probes = [0]

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _t: (None, None))
    monkeypatch.setattr(
        boss_runtime, "_approach_tracked",
        lambda **kw: (setattr(kw["teleport"], "last_remaining_challenges", rem[kw["target"].name]) or (True, "ok")),
    )

    def fake_combat(**kw):
        name = kw["target"].name
        combat_seq.append(name)
        rem[name] -= 1
        if name == "钻山蜥" and len(combat_seq) == 1:
            # Round 1 actually killed 钻山蜥 (5->4), but combat returned target_vanished
            return {"victory": False, "reason": "target_vanished", "duration": 9.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}
        return {"victory": True, "reason": "boss_defeated", "duration": 7.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}

    def fake_probe(_tp, name, **_kw):
        if name == "钻山蜥":
            zuan_probes[0] += 1
            if zuan_probes[0] == 1:
                # Post-fight OCR failed on round 1
                return (None, None)
        return (rem[name], 5)

    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", fake_probe)
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _c, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def close(self): pass

    now = [0.0]
    result = boss_runtime.run_boss_queue_round005(
        hwnd=0, queue=[("钻山蜥", 2), ("黄羽阿尔比", 1)], slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(), emit_state=lambda *_a, **_kw: None,
        cap=SimpleNamespace(), ocr_worker=SimpleNamespace(), diag_dir=tmp_path / "diag",
        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}}, backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 3
    assert result["completed"] == 3
    # 钻山蜥 was only fought TWICE (Round 1 credited on retry when pre-fight read 4/5, then Round 2 killed 4->3), never 3 times!
    assert rem == {"钻山蜥": 3, "黄羽阿尔比": 4}
    assert combat_seq == ["钻山蜥", "黄羽阿尔比", "钻山蜥"] or combat_seq == ["钻山蜥", "钻山蜥", "黄羽阿尔比"]


def test_boss_fixed_5_rounds_stays_in_place_waits_60s_before_next_boss(monkeypatch, tmp_path):
    """Default fixed-count mode: kill Boss A N times in place (waiting 60s between kills), never opening map
    or switching to Boss B until all N rounds complete."""
    approach_calls: list[str] = []
    combat_calls: list[str] = []
    sleep_calls: list[float] = []
    lei_attempts = [0]

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5

    probe_calls: list[str] = []

    def post_block_probe(_tp, name, **_kw):
        # Must NEVER be called mid-loop before all kills of a Boss block finish!
        if name == "雷雷云":
            assert combat_calls.count("雷雷云") == 6  # 5 kills + 1 in-place not_spawned retry
            probe_calls.append(name)
            return (0, 5)
        if name == "菜鸡":
            assert combat_calls.count("菜鸡") == 2
            probe_calls.append(name)
            return (3, 5)
        raise AssertionError(f"Unexpected probe for {name}")

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda target: ({"route": True}, target.name))
    monkeypatch.setattr(boss_runtime, "from_preset", lambda *_a, **_kw: object())
    monkeypatch.setattr(
        boss_runtime,
        "_follow_plan",
        lambda **kw: (approach_calls.append(kw["target"].name) or (True, "ok")),
    )
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", post_block_probe)

    def fake_combat(**kw):
        name = kw["target"].name
        combat_calls.append(name)
        if name == "雷雷云":
            lei_attempts[0] += 1
            if lei_attempts[0] == 1:
                # Real combat burst-kill where boss vanishes without explicit kill_confirmed flag
                return {"victory": False, "reason": "target_vanished", "duration": 18.0, "ult": 2, "skill": 3, "kibo": 1, "dead_slots": []}
            if lei_attempts[0] == 3:
                # Slightly late respawn on round 3: must wait 15s IN PLACE and retry, never teleport or switch Boss
                return {"victory": False, "reason": "not_spawned", "duration": 12.0, "ult": 0, "skill": 0, "kibo": 0, "dead_slots": []}
        return {"victory": True, "reason": "boss_defeated", "duration": 12.0, "ult": 1, "skill": 2, "kibo": 0, "dead_slots": []}

    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _c, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def close(self): pass

    now = [0.0]
    def fake_sleep(sec):
        sleep_calls.append(sec)
        now[0] += sec

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("雷雷云", 5), ("菜鸡", 2)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda *_a, **_kw: None,
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=lambda: now[0],
        sleep=fake_sleep,
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )

    assert result["victory"] is True
    assert result["confirmed"] == 7
    assert result["completed"] == 7
    # Approached 雷雷云 ONCE, stayed in place for all 5 kills (including the 15s late-respawn retry), then approached 菜鸡 ONCE
    assert approach_calls == ["雷雷云", "菜鸡"]
    assert combat_calls == ["雷雷云"] * 6 + ["菜鸡"] * 2
    # 4 * 60s between 雷雷云 rounds + 15s extra wait on round 3 not_spawned + 1 * 60s between 菜鸡 rounds = 315s
    assert abs(sum(sleep_calls) - 315.0) < 1.5


def test_wait_for_focus_auto_refocuses_by_default_and_respects_f8_breakpoint_pause():
    from engine.automation.core.boss_io import set_breakpoint_paused, wait_for_focus

    now = [0.0]
    fg = [False]
    reactivates = [0]

    class RefocusBackend:
        auto_refocus = True
        breakpoint_paused = False
        keyguard = SimpleNamespace(release_all=lambda: None)

        def _is_foreground(self):
            return fg[0]

        def emergency_stop(self):
            pass

        def reactivate_window(self):
            reactivates[0] += 1
            fg[0] = True
            return True

    def fake_sleep(sec):
        now[0] += sec

    be = RefocusBackend()
    # 1) Accidental focus loss while running -> immediately auto-refocuses back to foreground
    paused = wait_for_focus(be, clock=lambda: now[0], sleep=fake_sleep)
    assert reactivates[0] == 1
    assert fg[0] is True
    assert paused < 0.5

    # 2) F8 breakpoint pause -> NEVER steals focus while paused; refocuses immediately on resume
    fg[0] = False
    reactivates[0] = 0
    set_breakpoint_paused(be, True)
    ticks = [0]

    def bp_sleep(sec):
        now[0] += sec
        ticks[0] += 1
        if ticks[0] == 5:
            # While paused across 5 ticks, reactivate_window must NOT be called
            assert reactivates[0] == 0
            set_breakpoint_paused(be, False)

    paused_bp = wait_for_focus(be, clock=lambda: now[0], sleep=bp_sleep)
    assert reactivates[0] == 1
    assert fg[0] is True
    assert paused_bp >= 0.5





