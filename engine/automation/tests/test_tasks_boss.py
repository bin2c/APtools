from __future__ import annotations

import pytest

from engine.automation.core.checkpoint import CheckpointStore
from engine.automation.core.config_schema import default_store
from engine.automation.core.interrupts import InterruptManager, InterruptPriority
from engine.automation.perception.combat_hud import CombatHud, HudSnapshot
from engine.automation.perception.nav_vision import DistanceMarker
from engine.automation.core.map_teleport import TeleportOutcome
from engine.automation.tasks.auto_boss import AutoBossTask, flatten_queue, parse_boss_queue
from engine.automation.tests.helpers import FakeBackend, StubHub


@pytest.fixture
def store(tmp_path):
    cp = CheckpointStore(tmp_path / "boss.db")
    yield cp
    cp.close()


def snap(*, boss: bool = False, death: bool = False, loading: bool = False, active: int | None = 1) -> HudSnapshot:
    return HudSnapshot(
        loading=loading,
        boss={"present": boss, "hp_ratio": 0.8 if boss else 0.0, "red_density": 0.0, "toughness_up": False},
        skills={"q_ready": False, "e_ready": False, "r_ready": False, "r_bright": 0.0},
        party={"alive_slots": [1, 2, 3] if not death else [], "alive_slots_raw": [] if death else [1, 2, 3], "qte_ready_slots": []},
        active_slot=active if boss else None,
        death=death,
        dead_frames=3 if death else 0,
    )


def scripted_hud(schedule):
    hud = CombatHud()

    def detect(frame, ts=None, update_streak=True):
        return schedule(ts)

    hud.detect = detect
    return hud


def test_boss_queue_parsing_and_flatten():
    pairs = parse_boss_queue("1.怯影之翼×2 → 2.柯瑞夏x1，铁鬃霸主*1")
    assert pairs == [("怯影之翼", 2), ("柯瑞夏", 1), ("铁鬃霸主", 1)]
    steps = flatten_queue(pairs)
    assert [s["name"] for s in steps] == ["怯影之翼", "怯影之翼", "柯瑞夏", "铁鬃霸主"]
    assert [s["round"] for s in steps][:2] == [1, 2]


def test_boss_victory_loot_false_disengage_guard(clock, store):
    start = clock.now
    t = lambda: clock.now - start

    def schedule(ts):
        now = t()
        if now < 0.3:
            return snap()
        if now < 1.2:
            return snap(boss=True)
        if now < 3.6:          # 2.4 s without HP bar: must NOT count as defeat (grace 6 s)
            return snap()
        if now < 4.4:          # boss flies back / phase returns
            return snap(boss=True)
        return snap()          # final disappearance: >= 6 s means defeated

    backend = FakeBackend()
    events = []
    hub = StubHub(clock)
    task = AutoBossTask(
        hub=hub, backend=backend, hud=scripted_hud(schedule), checkpoints=store, clock=clock, sleep=clock.sleep,
        queue=[("怯影之翼", 1), ("柯瑞夏", 1)],
        marker_provider=lambda frame, now: DistanceMarker(0.5, 0.5, 20) if (now - start) < 0.3 else None,
        on_event=lambda e, p: events.append((e, p, round(t(), 2))),
    )
    result = task.run(timeout_sec=120.0)
    assert result.status == "finished", result
    assert result.rounds_completed == 2
    assert result.detail["stats"]["victories"] == 1
    assert result.detail["stats"]["failures"] == 1
    defeats = [at for name, _, at in events if name == "boss_defeated"]
    assert len(defeats) == 1 and defeats[0] >= 4.4 + 6.0 - 0.1
    assert ("down", "F") not in backend.ops
    assert backend.keyguard.empty
    assert ("down", "W") in backend.ops
    record = store.load(task.task_id)
    assert record["state"] == "DONE"
    assert record["detailParsed"]["stats"]["victories"] == 1
    assert any(name == "boss_defeated" for name, _, _ in events)
    assert any(name == "finished" for name, _, _ in events)


def test_boss_wipe_triggers_revive_and_retry_same_boss(clock, store):
    start = clock.now
    t = lambda: clock.now - start

    def schedule(ts):
        now = t()
        if now < 0.3:
            return snap()
        if now < 1.5:
            return snap(boss=True)
        if now < 2.5:
            return snap(death=True)   # wipe
        if now < 3.5:
            return snap(boss=True)    # revived and attacking again
        return snap()

    events = []
    task = AutoBossTask(
        hub=StubHub(clock), backend=FakeBackend(), hud=scripted_hud(schedule), checkpoints=store,
        clock=clock, sleep=clock.sleep, queue=[("柯瑞夏", 1)],
        marker_provider=lambda frame, now: DistanceMarker(0.5, 0.5, 15),  # always sees the marker after respawn
        on_event=lambda e, p: events.append((e, p, round(t(), 2))),
    )
    result = task.run(timeout_sec=60.0)
    assert result.status == "finished", result
    assert result.detail["stats"]["wipes"] == 1
    assert result.detail["stats"]["victories"] == 1, result.detail
    assert sum(1 for name, _, _ in events if name == "reviving") == 1
    reviving = [at for name, _, at in events if name == "reviving"]
    assert 1.4 <= reviving[0] <= 1.8


def test_boss_marker_lost_advances_without_deadlock(clock, store):
    # Marker disappears, approach retries once and then advances instead of spinning forever.
    task = AutoBossTask(
        hub=StubHub(clock), backend=FakeBackend(), hud=scripted_hud(lambda ts: snap()), checkpoints=store,
        clock=clock, sleep=clock.sleep, queue=[("铁鬃霸主", 1)],
        marker_provider=lambda frame, now: None,
    )
    result = task.run(timeout_sec=40.0)
    assert result.status == "finished", result
    assert result.detail["stats"]["failures"] == 1
    assert result.detail["stats"]["victories"] == 0


def test_boss_approach_state_timeout_recovers_then_advances(clock, store):
    # Marker always visible but HUD never shows a boss: state max_duration (90 s) recovery fires.
    task = AutoBossTask(
        hub=StubHub(clock), backend=FakeBackend(), hud=scripted_hud(lambda ts: snap()), checkpoints=store,
        clock=clock, sleep=clock.sleep, queue=[("铁鬃霸主", 1)],
        marker_provider=lambda frame, now: DistanceMarker(0.5, 0.5, 30),
    )
    result = task.run(timeout_sec=250.0)
    assert result.status == "finished", result
    assert result.detail["stats"]["failures"] == 1
    assert any(entry.state == "approach" and entry.event == "timeout" for entry in task.hfsm.log)


def test_boss_checkpoint_resume_starts_from_saved_step(clock, store):
    store.save("automation:boss", "自动刷地图Boss", 1, 2, "SUSPENDED_CHECKPOINT", {"queueIndex": 1, "totalSteps": 2})
    events = []
    task = AutoBossTask(
        hub=StubHub(clock), backend=FakeBackend(), hud=scripted_hud(lambda ts: snap()), checkpoints=store,
        clock=clock, sleep=clock.sleep, queue=[("怯影之翼", 1), ("柯瑞夏", 1)],
        marker_provider=lambda frame, now: None,
        on_event=lambda e, p: events.append((e, p)),
    )
    result = task.run(timeout_sec=90.0)
    assert result.status == "finished", result
    assert result.detail["stats"]["failures"] == 1   # only the second boss was attempted
    first_approach = next(p for e, p in events if e == "approaching" and "boss" in p)
    assert first_approach["boss"] == "柯瑞夏"
    assert store.load("automation:boss")["state"] == "DONE"


def test_boss_approach_uses_tracking_teleport_callback_once_per_step(clock, store):
    start = clock.now
    calls = []

    def handler(name):
        calls.append(name)
        return TeleportOutcome(True, "ok", "direct_transport")

    def schedule(ts):
        now = ts - start
        if now < 0.35:
            return snap()
        if now < 1.2:
            return snap(boss=True)
        return snap()

    events = []
    task = AutoBossTask(
        hub=StubHub(clock), backend=FakeBackend(), hud=scripted_hud(schedule), checkpoints=store,
        clock=clock, sleep=clock.sleep, queue=[("怯影之翼", 1)],
        marker_provider=lambda frame, now: DistanceMarker(0.5, 0.5, 30),
        on_event=lambda e, p: events.append((e, p)), boss_teleport=handler,
    )
    result = task.run(timeout_sec=60.0)
    assert result.status == "finished", result
    assert calls == ["怯影之翼"]
    assert any(e == "boss_teleport" and p.get("ok") for e, p in events)
    assert result.detail["stats"]["victories"] == 1


def test_boss_emergency_stop_preempts_before_any_action(clock, store):
    interrupts = InterruptManager(clock=clock)
    interrupts.request(InterruptPriority.EMERGENCY_STOP, "测试急停")
    backend = FakeBackend()
    task = AutoBossTask(hub=StubHub(clock), backend=backend, hud=scripted_hud(lambda ts: snap()), checkpoints=store,
                        interrupts=interrupts, clock=clock, sleep=clock.sleep, queue=[("柯瑞夏", 1)])
    result = task.run(timeout_sec=10.0)
    assert result.status == "emergency_stop"
    assert not any(op[0] in ("down", "mouse") for op in backend.ops)
    assert backend.keyguard.empty
