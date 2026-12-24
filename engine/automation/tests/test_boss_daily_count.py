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
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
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
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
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
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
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
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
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
    controller._bring_clickable.return_value = (frame, None, (0.4, 0.5))
    anchor = SimpleNamespace(name="狼嚎平原·星脉节点", local_id="test")
    probe = Mock(return_value=(0, 5))
    monkeypatch.setattr(teleport_track, "probe_boss_daily_remaining", probe)
    result = boss_runtime.TeleportController._attempt(controller, anchor, "xysg", 1, None, "菜鸡")
    assert result.ok and result.reason == "daily_limit_reached"
    probe.assert_called_once_with(controller, "菜鸡", region_hint="xysg", open_frame=frame, keep_map_open=True)
    controller.backend.click_normalized.assert_not_called()
    assert [call.args[0] for call in controller.backend.tap_key.call_args_list] == ["ESC"]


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
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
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
    probe_values = iter([(4, 5), (3, 5)])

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
    probe_values = iter([(4, 5), (3, 5)])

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
    ocr_calls = [0]

    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def move_rel(self, dx, dy=0): moves.append((dx, dy))
        def click(self, button="left", hold=0.04): clicks.append(button)
        def tap_key(self, key, hold=0.05): pass
        def key_up(self, key): pass

    class FakeOcr:
        def recognize_region(self, img, roi, scale=1.0):
            ocr_calls[0] += 1
            return SimpleNamespace(lines=[])

    target = BossTargetCatalog().resolve("蓝晶刺")
    res = run_combat_round(
        bus=FakeBus(),
        backend=FakeBackend(),
        hud=CombatHud(clock=lambda: now[0]),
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

