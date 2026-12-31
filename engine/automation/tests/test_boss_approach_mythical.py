"""Regression tests ensuring World Bosses & Mythical Beasts never fight wild small mobs."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
import numpy as np

from engine.automation.core.anchor_catalog import default_anchor_catalog
from engine.automation.core.boss_combat_runtime import (
    _ignore_elite_bar_for_target,
    run_combat_round,
)
from engine.automation.core.boss_engagement import BossTarget, EngagementTracker
from engine.automation.core.boss_follow import approach_tracked
from engine.automation.core.config_schema import default_store
from engine.automation.core.contracts import map_transform
from engine.automation.core.map_teleport import TeleportOutcome
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub


class _FakeHud:
    rotation_cfg = {"default_tap_hold_sec": 0.05, "heavy_hold_sec": 0.65, "light_hold_sec": 0.06}

    def __init__(self, boss_fn):
        self._boss_fn = boss_fn

    def is_loading_or_transition(self, _img):
        return False

    def detect(self, _img, ts=0.0, **_kwargs):
        return SimpleNamespace(
            loading=False,
            death=False,
            wipe={"wiped": False},
            party={"alive_slots": [1, 2, 3], "alive_slots_raw": [1, 2, 3], "qte_ready_slots": []},
            boss=self._boss_fn(ts),
        )

    @staticmethod
    def parse_slot_classes(_raw):
        return {1: "auto", 2: "auto", 3: "auto"}


def test_approach_amaltia_ignores_spawn_small_mob_elite_bar_until_near_boss(clock, monkeypatch):
    """幻域兽·阿玛尔蒂亚 lands 58.8m from icon_xy; mid-screen small-mob elite_bar at spawn
    must NEVER stop approach_tracked early — it must walk until <= 14m (or real top Boss bar <= 28m)."""
    from engine.automation.core import boss_follow

    anchor = default_anchor_catalog().lookup("fls", "1011003")
    assert anchor is not None and anchor.category == "mythical_boss"
    tf = map_transform("fls")
    sx, sy = tf.world_to_canvas(*anchor.spawn_xy)
    ix, iy = tf.world_to_canvas(*anchor.icon_xy)

    # Simulate walking smoothly from spawn (58.8m away) toward icon_xy in 12 steps.
    steps = [
        (sx + (ix - sx) * (i / 12.0), sy + (iy - sy) * (i / 12.0))
        for i in range(13)
    ]
    step_idx = [0]

    def locate(_img, _ts):
        idx = min(step_idx[0], len(steps) - 1)
        step_idx[0] += 1
        x, y = steps[idx]
        return Fix(x, y, heading=0.0, region="fls")

    # Feed a persistent wild small-mob elite_bar on EVERY frame during the walk!
    monkeypatch.setattr(
        boss_follow,
        "CombatHud",
        lambda clock=None: _FakeHud(lambda _ts: {"present": True, "hp_ratio": 0.11, "source": "elite_bar"}),
    )

    backend = FakeBackend()
    hub = StubHub(clock)
    teleport = SimpleNamespace(
        last_remaining_challenges=5,
        last_daily_limit=5,
        teleport=lambda *a, **kw: TeleportOutcome(True, beacon={"id": "1011003"}),
    )
    session = SimpleNamespace(
        cancelled=False,
        paused=False,
        touch=lambda: None,
        record_event=lambda *a, **k: None,
        trace_decision=lambda *a, **k: None,
    )
    stop = SimpleNamespace(is_set=lambda: False)
    target = BossTarget("boss:阿玛尔蒂亚", "阿玛尔蒂亚", "fls", None, "1011003", "1011003", None, "untracked")
    reports: list[tuple[str, dict]] = []

    ok, reason = approach_tracked(
        target=target,
        teleport=teleport,
        bus=hub,
        backend=backend,
        ocr=None,
        locator=FakeLocator(locate),
        session=session,
        stop_event=stop,
        clock=clock,
        sleep=clock.sleep,
        report=lambda msg, detail=None: reports.append((msg, detail or {})),
        nav_cfg=deepcopy(default_store().load("navigation")),
        task_cfg=deepcopy(default_store().load("tasks")),
        held=set(),
    )

    assert ok is True and reason == "ok"
    # Must NOT have stopped at frame 1 (58.8m away); must have walked close to icon_xy (<= 14m)!
    assert step_idx[0] >= 9
    final_msg, final_detail = reports[-1]
    assert "已接近" in final_msg
    assert float(final_detail["distance"]) <= 14.0


def test_approach_amaltia_stops_on_real_top_boss_bar_within_28m(clock, monkeypatch):
    """Once within <= 28m, a REAL top-of-screen Boss HP bar (source='legacy') stops approach cleanly."""
    from engine.automation.core import boss_follow

    anchor = default_anchor_catalog().lookup("fls", "1011003")
    tf = map_transform("fls")
    sx, sy = tf.world_to_canvas(*anchor.spawn_xy)
    ix, iy = tf.world_to_canvas(*anchor.icon_xy)

    # Frame 1: at spawn (58.8m) with real bar? Still too far (> 28m), must keep walking.
    # Frame 2..7: walk closer; at step 7 (~24m) real top Boss bar stops approach.
    steps = [
        (sx + (ix - sx) * (i / 10.0), sy + (iy - sy) * (i / 10.0))
        for i in range(11)
    ]
    step_idx = [0]

    def locate(_img, _ts):
        idx = min(step_idx[0], len(steps) - 1)
        step_idx[0] += 1
        x, y = steps[idx]
        return Fix(x, y, heading=0.0, region="fls")

    monkeypatch.setattr(
        boss_follow,
        "CombatHud",
        lambda clock=None: _FakeHud(lambda _ts: {"present": True, "hp_ratio": 0.99, "source": "legacy"}),
    )

    backend = FakeBackend()
    hub = StubHub(clock)
    teleport = SimpleNamespace(
        last_remaining_challenges=5,
        last_daily_limit=5,
        teleport=lambda *a, **kw: TeleportOutcome(True, beacon={"id": "1011003"}),
    )
    session = SimpleNamespace(
        cancelled=False,
        paused=False,
        touch=lambda: None,
        record_event=lambda *a, **k: None,
        trace_decision=lambda *a, **k: None,
    )
    stop = SimpleNamespace(is_set=lambda: False)
    target = BossTarget("boss:阿玛尔蒂亚", "阿玛尔蒂亚", "fls", None, "1011003", "1011003", None, "untracked")
    reports: list[tuple[str, dict]] = []

    ok, reason = approach_tracked(
        target=target,
        teleport=teleport,
        bus=hub,
        backend=backend,
        ocr=None,
        locator=FakeLocator(locate),
        session=session,
        stop_event=stop,
        clock=clock,
        sleep=clock.sleep,
        report=lambda msg, detail=None: reports.append((msg, detail or {})),
        nav_cfg=deepcopy(default_store().load("navigation")),
        task_cfg=deepcopy(default_store().load("tasks")),
        held=set(),
    )

    assert ok is True and reason == "ok"
    final_msg, final_detail = reports[-1]
    assert "顶部首领血条" in final_msg
    assert 14.0 < float(final_detail["distance"]) <= 28.0


def test_combat_runtime_mythical_boss_ignores_small_mob_elite_bar_and_never_attacks_unconfirmed_lock(clock):
    """For mythical_boss (阿玛尔蒂亚), mid-screen small-mob elite_bar must be ignored,
    and even if middle-click accidentally locks a small mob (waiting_target), combat MUST NOT attack it."""
    target = BossTarget("boss:阿玛尔蒂亚", "阿玛尔蒂亚", "fls", None, "1011003", "1011003", None, "untracked")
    assert _ignore_elite_bar_for_target(target) is True

    # Field mini-bosses (transfer_node anchor) still keep elite_bar support.
    mini = BossTarget("boss:菜鸡", "菜鸡", "xysg", "caiji", "1000002", "1000002", "caiji", "calibrated")
    assert _ignore_elite_bar_for_target(mini) is False

    backend = FakeBackend()
    clicks: list[str] = []
    taps: list[str] = []
    orig_click = backend.click
    orig_tap = backend.tap_key
    backend.click = lambda btn="left", hold=0.04: (clicks.append(btn), orig_click(btn, hold))
    backend.tap_key = lambda key, hold=0.05: (taps.append(key), orig_tap(key, hold))

    # Advance fake clock 0.25s on each frame so the 12s engage_timeout completes quickly.
    class _SteppingBus:
        def __init__(self):
            self.last_seq = 0
            self._img = np.zeros((72, 128, 3), dtype=np.uint8)

        def wait_next(self, _seq, timeout=0.08):
            clock.sleep(0.25)
            self.last_seq += 1
            return SimpleNamespace(seq=self.last_seq, ts=clock(), image=self._img, width=128, height=72)

    hud = _FakeHud(lambda _ts: {"present": True, "hp_ratio": 0.14, "source": "elite_bar"})
    # Simulate player accidentally locked onto a small mob on every frame!
    encounter = SimpleNamespace(detect_lock_marker=lambda _img: (True, 0.25))
    tracker = EngagementTracker(target)
    stop = SimpleNamespace(is_set=lambda: False)

    result = run_combat_round(
        bus=_SteppingBus(),
        backend=backend,
        hud=hud,
        encounter=encounter,
        tracker=tracker,
        target=target,
        ocr=None,
        stop_event=stop,
        clock=clock,
        sleep=clock.sleep,
        report=lambda _m, _d=None: None,
        known_names=("阿玛尔蒂亚",),
        max_duration_sec=30.0,
        boss_config={"auto_dodge_flash": False, "scan_on_engage": True, "engage_grace_sec": 12.0},
    )

    assert result["victory"] is False
    assert result["kill_confirmed"] is False
    assert result["reason"] == "not_spawned"
    # Must NEVER left-click attack or cast E/R/Q on the locked small mob!
    assert "left" not in clicks
    assert not any(k in ("E", "R", "Q", "1", "2", "3") for k in taps)
    # Must have attempted middle-click unlock to break off the small mob!
    assert "middle" in clicks


def test_combat_runtime_lock_required_sweeps_360_before_attacking(clock):
    """When Boss HP bar + nameplate are visible on arrival (lock_required) but Boss is
    off-camera (unlocked), combat must sweep 360 deg + middle-click until locked instead
    of attacking empty air."""
    target = BossTarget("boss:森彩灵蝶", "森彩灵蝶", "xysg", "boss_xysg_test", "1001004", "1001004", "boss_xysg_test", "calibrated")
    events: list[str] = []
    yaw_moves: list[int] = []
    locked_flag = [False]

    def _move_rel(dx, dy=0):
        yaw_moves.append(int(dx))
        events.append(f"move:{dx}")
        if len(yaw_moves) >= 2:
            locked_flag[0] = True

    backend = SimpleNamespace(
        emergency_stop=lambda: None,
        click=lambda btn="left", hold=0.04: events.append(f"click:{btn}"),
        tap_key=lambda k, hold=0.05: events.append(f"tap:{k}"),
        key_down=lambda _k: None,
        key_up=lambda _k: None,
        move_rel=_move_rel,
        is_target_foreground=lambda: True,
    )

    class _SteppingBus:
        def __init__(self):
            self.last_seq = 0
            self._img = np.zeros((72, 128, 3), dtype=np.uint8)

        def wait_next(self, _seq, timeout=0.08):
            clock.sleep(0.25)
            self.last_seq += 1
            return SimpleNamespace(seq=self.last_seq, ts=clock(), image=self._img, width=128, height=72)

    hud = _FakeHud(lambda _ts: {"present": True, "hp_ratio": 0.95, "source": "legacy"})
    encounter = SimpleNamespace(detect_lock_marker=lambda _img: (locked_flag[0], 0.9 if locked_flag[0] else 0.0))
    tracker = EngagementTracker(target)
    stop = SimpleNamespace(is_set=lambda: False)

    run_combat_round(
        bus=_SteppingBus(),
        backend=backend,
        hud=hud,
        encounter=encounter,
        tracker=tracker,
        target=target,
        ocr=None,
        name_provider=lambda _f: "森彩灵蝶",
        stop_event=stop,
        clock=clock,
        sleep=clock.sleep,
        report=lambda _m, _d=None: None,
        known_names=("森彩灵蝶",),
        max_duration_sec=5.0,
        boss_config={"auto_dodge_flash": False, "scan_on_engage": True},
    )

    assert len(yaw_moves) >= 2
    first_move_idx = next(i for i, e in enumerate(events) if e.startswith("move:"))
    attack_indices = [i for i, e in enumerate(events) if e == "click:left" or e in ("tap:E", "tap:R", "tap:Q")]
    assert attack_indices, f"Expected attacks after locking, got {events}"
    assert attack_indices[0] > first_move_idx, f"Attacked before 360 sweep locked target: {events[:15]}"
