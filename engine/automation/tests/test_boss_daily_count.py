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


def test_boss_runtime_round_robin_and_map_count_verify(monkeypatch, tmp_path):
    order: list[str] = []
    # 怯影之翼: combat says target_vanished, but map count drops 3 -> 2 (confirmed kill!).
    # 森彩灵蝶: combat says victory, map count drops 4 -> 3.
    reuse = []
    probe_map = {
        "怯影之翼": iter([(2, 5)]),
        "森彩灵蝶": iter([(3, 5)]),
    }
    init_counts = {"怯影之翼": iter([3, 0]), "森彩灵蝶": iter([4])}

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
            setattr(kwargs["teleport"], "last_remaining_challenges", next(init_counts[kwargs["target"].name]))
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
                if kwargs["target"].name == "怯影之翼"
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

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("怯影之翼", 2), ("森彩灵蝶", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda *_a, **_kw: None,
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
    assert order == ["怯影之翼", "森彩灵蝶"]
    assert reuse == [True, True]
    assert result["confirmed"] == 2 and result["completed"] == 3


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
