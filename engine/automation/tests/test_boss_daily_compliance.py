"""Tests for post-Boss daily count compliance verification, shortfall makeup, and 04:00 daily store reset."""

from __future__ import annotations

from datetime import datetime
import threading
from types import SimpleNamespace

from engine.automation.core import boss_runtime
from engine.automation.core.boss_daily_store import (
    current_game_day,
    load_daily_counts,
    record_boss_daily_count,
)


class _StubBackend:
    keyguard = SimpleNamespace(release_all=lambda: None, empty=True)

    def emergency_stop(self):
        pass

    def close(self):
        pass


def _setup_runtime_mocks(monkeypatch, *, init_counts: dict[str, list[int]], post_probes: dict[str, list[tuple[int, int]]]):
    approach_calls: list[str] = []
    combat_calls: list[str] = []
    probe_calls: list[str] = []
    messages: list[str] = []
    init_iters = {k: iter(v) for k, v in init_counts.items()}
    probe_iters = {k: iter(v) for k, v in post_probes.items()}

    class _FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5
            self.last_count_boss = None

    def fake_approach(**kw):
        name = kw["target"].name
        approach_calls.append(name)
        tp = kw["teleport"]
        tp.last_count_boss = name
        tp.last_remaining_challenges = None
        val = next(init_iters[name], None)
        if val is not None:
            tp.last_remaining_challenges = val
            tp.last_daily_limit = 5
        return True, "ok"

    def fake_probe(_tp, name, **_kw):
        probe_calls.append(name)
        return next(probe_iters[name])

    def fake_combat(**kw):
        combat_calls.append(kw["target"].name)
        return {"victory": True, "reason": "boss_defeated", "duration": 8.0, "ult": 1, "skill": 2, "kibo": 0, "dead_slots": []}

    monkeypatch.setattr(boss_runtime, "TeleportController", _FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _target: (None, None))
    monkeypatch.setattr(boss_runtime, "_approach_tracked", fake_approach)
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", fake_probe)
    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _c, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    return approach_calls, combat_calls, probe_calls, messages


def test_boss_daily_store_resets_at_0400_local_time(tmp_path):
    before_reset = datetime(2026, 12, 30, 3, 59, 59)
    after_reset = datetime(2026, 12, 30, 4, 0, 1)
    assert current_game_day(before_reset) == "2026-12-29"
    assert current_game_day(after_reset) == "2026-12-30"

    record_boss_daily_count(tmp_path, "幻域兽·阿玛尔蒂亚", 1, 5, verified=True, now=before_reset)
    loaded_before = load_daily_counts(tmp_path, now=before_reset)
    assert loaded_before["bosses"]["阿玛尔蒂亚"]["remaining"] == 1
    assert loaded_before["bosses"]["阿玛尔蒂亚"]["verified"] is True

    # After 04:00 next game day, stored counts automatically reset to empty (UI displays 5/5).
    loaded_after = load_daily_counts(tmp_path, now=after_reset)
    assert loaded_after["gameDay"] == "2026-12-30"
    assert loaded_after["bosses"] == {}


def test_boss_request_4_of_5_verifies_remaining_1_and_persists(monkeypatch, tmp_path):
    """User requests 4 kills on a 5/5 Boss -> finishes 4 kills -> post-block probe reads 1/5 ->
    compliant! Updates boss_daily_counts.json to 1/5 and switches to next Boss."""
    approach_calls, combat_calls, probe_calls, messages = _setup_runtime_mocks(
        monkeypatch,
        init_counts={"阿玛尔蒂亚": [5], "柯瑞夏": [5]},
        post_probes={"阿玛尔蒂亚": [(1, 5)], "柯瑞夏": [(4, 5)]},
    )
    now = [0.0]

    def fake_sleep(sec):
        now[0] += sec

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("阿玛尔蒂亚", 4), ("柯瑞夏", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _st, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diagnostics",
        clock=lambda: now[0],
        sleep=fake_sleep,
        config={"boss": {"respawn_wait_sec": 1.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=_StubBackend,
    )

    assert result["victory"] is True
    assert combat_calls == ["阿玛尔蒂亚"] * 4 + ["柯瑞夏"]
    assert probe_calls == ["阿玛尔蒂亚", "柯瑞夏"]
    assert approach_calls == ["阿玛尔蒂亚", "柯瑞夏"]
    assert any("结案核对合规" in m and "1/5" in m for m in messages)

    saved = load_daily_counts(tmp_path)
    assert saved["bosses"]["阿玛尔蒂亚"]["remaining"] == 1
    assert saved["bosses"]["阿玛尔蒂亚"]["verified"] is True
    assert saved["bosses"]["柯瑞夏"]["remaining"] == 4
    assert saved["bosses"]["柯瑞夏"]["verified"] is True


def test_boss_request_4_of_5_makes_up_missed_kill_when_post_probe_shows_2(monkeypatch, tmp_path):
    """User requests 4 kills on a 5/5 Boss (target remaining = 1/5). If post-block probe shows 2/5
    (1 kill didn't register), engine automatically fights 1 makeup kill, re-verifies 1/5, then switches."""
    approach_calls, combat_calls, probe_calls, messages = _setup_runtime_mocks(
        monkeypatch,
        init_counts={"阿玛尔蒂亚": [5], "柯瑞夏": [5]},
        post_probes={"阿玛尔蒂亚": [(2, 5), (1, 5)], "柯瑞夏": [(4, 5)]},
    )
    now = [0.0]

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("阿玛尔蒂亚", 4), ("柯瑞夏", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _st, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diagnostics",
        clock=lambda: now[0],
        sleep=lambda sec: now.__setitem__(0, now[0] + sec),
        config={"boss": {"respawn_wait_sec": 1.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=_StubBackend,
    )

    assert result["victory"] is True
    # 4 initial + 1 makeup kill for 阿玛尔蒂亚, then 1 kill for 柯瑞夏
    assert combat_calls == ["阿玛尔蒂亚"] * 5 + ["柯瑞夏"]
    assert probe_calls == ["阿玛尔蒂亚", "阿玛尔蒂亚", "柯瑞夏"]
    assert any("还差 1 次" in m and "自动补打" in m for m in messages)
    saved = load_daily_counts(tmp_path)
    assert saved["bosses"]["阿玛尔蒂亚"]["remaining"] == 1
    assert saved["bosses"]["阿玛尔蒂亚"]["verified"] is True


def test_boss_request_5_with_only_3_remaining_clamps_and_verifies_zero(monkeypatch, tmp_path):
    """User requests 5 kills on a Boss with only 3/5 remaining -> target remaining = 0/5.
    If post-block probe after 3 kills still shows 1/5, automatically makes up 1 kill until 0/5,
    then skips remaining unused rounds and switches to next Boss."""
    approach_calls, combat_calls, probe_calls, messages = _setup_runtime_mocks(
        monkeypatch,
        init_counts={"阿玛尔蒂亚": [3, 1], "柯瑞夏": [2]},
        post_probes={"阿玛尔蒂亚": [(1, 5), (0, 5)], "柯瑞夏": [(0, 5)]},
    )
    now = [0.0]

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("阿玛尔蒂亚", 5), ("柯瑞夏", 5)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _st, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diagnostics",
        clock=lambda: now[0],
        sleep=lambda sec: now.__setitem__(0, now[0] + sec),
        config={"boss": {"respawn_wait_sec": 1.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=_StubBackend,
    )

    assert result["victory"] is True
    # 阿玛尔蒂亚: 3 planned + 1 makeup = 4 fights to reach 0/5; 柯瑞夏: clamped to 2 fights to reach 0/5
    assert combat_calls == ["阿玛尔蒂亚"] * 4 + ["柯瑞夏"] * 2
    assert probe_calls == ["阿玛尔蒂亚", "阿玛尔蒂亚", "柯瑞夏"]
    saved = load_daily_counts(tmp_path)
    assert saved["bosses"]["阿玛尔蒂亚"]["remaining"] == 0
    assert saved["bosses"]["柯瑞夏"]["remaining"] == 0


def test_garbled_repeated_boss_names_and_0_of_5_reset_countdown_recognition():
    """Real live OCR cases from 雷雷云 & 晶晶萤 at 0/5 must match names and read (0, 5) from countdown."""
    from engine.automation.core.teleport_track import (
        _is_full_name,
        is_confirmed_boss_card_fallback,
        parse_daily_remaining,
        parse_daily_reset_countdown,
    )

    # Real map OCR samples from boss_round005_events.jsonl
    assert _is_full_name("Lv.36雷雷", "雷雷云") is True
    assert _is_full_name("Lv.36雷云", "雷雷云") is True
    assert _is_full_name("0品品萤", "晶晶萤") is True
    assert _is_full_name("Lv.38菇嚕", "菇噜噜") is False  # 嚕 != 噜
    assert _is_full_name("Lv.38菇噜", "菇噜噜") is True
    # Must NOT regress on non-repeated 3-char Boss names without level prefix (ruin/domain noise guard)
    assert _is_full_name("岩卫", "火岩卫") is False

    # Daily reset countdown ('距离刷新还有 2:10:20' / '距离刷新还有2：24：42') -> (0, 5)
    assert parse_daily_reset_countdown([{"text": "距 离 刷 新 还 有 2 ： 10 ： 20"}]) is True
    assert parse_daily_remaining([{"text": "距离刷新还有2：24：42"}]) == (0, 5)
    # Normal 60s respawn timer (< 120s) must NOT be treated as 0/5 exhausted!
    assert parse_daily_reset_countdown([{"text": "距离刷新还有 00:00:55"}]) is False
    assert parse_daily_remaining([{"text": "距离刷新还有 00:00:55"}]) is None

    # Confirmed Boss card fallback accepts garbled '田 田 ． 厶' + countdown, rejects domain '汐变园影'
    fake_ctrl = SimpleNamespace(
        tp={"track_ocr_scale": 1.5},
        catalog=SimpleNamespace(boss_avatars={"xysg": {"森彩灵蝶": object(), "雷雷云": object()}}),
        _ocr_lines=lambda _panel, _roi, _scale, **_kw: [],
    )
    assert is_confirmed_boss_card_fallback(
        fake_ctrl,
        object(),
        "雷雷云",
        [{"text": "0"}, {"text": "田 田 ． 厶"}, {"text": "距 离 刷 新 还 有 2 ： 10 ： 20"}],
    ) is True
    assert is_confirmed_boss_card_fallback(
        fake_ctrl,
        object(),
        "雷雷云",
        [{"text": "汐 变 園 影 7 层"}, {"text": "距 离 刷 新 还 有 2 ： 10 ： 20"}],
    ) is False
    assert is_confirmed_boss_card_fallback(
        fake_ctrl,
        object(),
        "雷雷云",
        [{"text": "森彩灵蝶"}, {"text": "距 离 刷 新 还 有 2 ： 10 ： 20"}],
    ) is False


def test_player_dead_dark_screen_defers_and_finishes_remaining_rounds(monkeypatch, tmp_path):
    """Unconfirmed dark-screen `player_dead` (without CHALLENGE FAILED) must NOT permanently
    blacklist remaining rounds of 炎鬃霸主 / 阿玛尔蒂亚; it revives, defers once, and finishes."""
    approach_calls, combat_calls, probe_calls, messages = _setup_runtime_mocks(
        monkeypatch,
        init_counts={"炎鬃霸主": [2, 1], "森境鹿": [1]},
        post_probes={"炎鬃霸主": [(0, 5)], "森境鹿": [(0, 5)]},
    )
    boss_calls = {"炎鬃霸主": 0}

    def fake_combat(**kw):
        name = kw["target"].name
        combat_calls.append(name)
        if name == "炎鬃霸主":
            boss_calls[name] += 1
            if boss_calls[name] == 2:
                return {
                    "victory": False,
                    "reason": "player_dead",
                    "wiped": False,
                    "revive_clicked": False,
                    "duration": 10.0,
                    "ult": 1,
                    "skill": 1,
                    "kibo": 0,
                    "dead_slots": [],
                }
        return {"victory": True, "reason": "boss_defeated", "duration": 8.0, "ult": 1, "skill": 2, "kibo": 0, "dead_slots": []}

    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "_revive_via_waypoint", lambda *a, **k: True)
    now = [0.0]

    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("炎鬃霸主", 2), ("森境鹿", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _st, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diagnostics",
        clock=lambda: now[0],
        sleep=lambda sec: now.__setitem__(0, now[0] + sec),
        config={"boss": {"respawn_wait_sec": 0.5, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=_StubBackend,
    )

    assert result["victory"] is True
    # 炎鬃霸主: round 1 victory, round 2 dark-screen false death -> deferred -> 森境鹿 -> 炎鬃霸主 round 2 victory!
    assert combat_calls == ["炎鬃霸主", "炎鬃霸主", "森境鹿", "炎鬃霸主"]
    saved = load_daily_counts(tmp_path)
    assert saved["bosses"]["炎鬃霸主"]["remaining"] == 0
    assert saved["bosses"]["炎鬃霸主"]["source"] == "post_block_verify"


def test_direct_boss_preset_falls_back_to_tracked_approach_for_jucixiongniao(monkeypatch, tmp_path):
    """When preset follow_plan fails teleport/landing on a direct-teleport Boss (e.g. 巨刺凶鸟),
    boss_runtime falls back immediately to _approach_tracked instead of silently skipping."""
    tracked_calls: list[str] = []
    combat_calls: list[str] = []
    messages: list[str] = []

    class _FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = 5
            self.last_daily_limit = 5
            self.last_count_boss = "巨刺凶鸟"

    monkeypatch.setattr(boss_runtime, "TeleportController", _FakeTeleport)
    monkeypatch.setattr(
        boss_runtime,
        "_follow_plan",
        lambda **kw: (False, "icon_not_confirmed"),
    )

    def fake_tracked(**kw):
        name = kw["target"].name
        tracked_calls.append(name)
        kw["teleport"].last_count_boss = name
        kw["teleport"].last_remaining_challenges = 1
        kw["teleport"].last_daily_limit = 5
        return True, "ok"

    monkeypatch.setattr(boss_runtime, "_approach_tracked", fake_tracked)
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", lambda _tp, _name, **_kw: (0, 5))
    monkeypatch.setattr(
        boss_runtime,
        "run_combat_round",
        lambda **kw: combat_calls.append(kw["target"].name) or {
            "victory": True, "reason": "boss_defeated", "duration": 7.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []
        },
    )
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _c, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    now = [0.0]
    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("巨刺凶鸟", 1)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda _s, _st, _tot, msg, _cp=False, **_kw: messages.append(msg),
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diagnostics",
        clock=lambda: now[0],
        sleep=lambda sec: now.__setitem__(0, now[0] + sec),
        config={"boss": {"respawn_wait_sec": 0.5, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=_StubBackend,
    )

    assert result["victory"] is True
    assert tracked_calls == ["巨刺凶鸟"]
    assert combat_calls == ["巨刺凶鸟"]
    saved = load_daily_counts(tmp_path)
    assert saved["bosses"]["巨刺凶鸟"]["remaining"] == 0


