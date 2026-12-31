"""ROUND-002 offline tests: Boss segment approach + dual check engage, dual-mode shiny scan/fight and star preemption."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from engine.automation.core.map_teleport import TeleportOutcome
from engine.automation.core.navigator import Route
from engine.automation.core.config_schema import default_store
from engine.automation.perception.combat_hud import CombatHud, HudSnapshot
from engine.automation.perception.nav_vision import DistanceMarker
from engine.automation.tasks.auto_boss import AutoBossTask
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub

NEUTRAL = np.full((360, 640, 3), (78, 96, 80), dtype=np.uint8)


def red_lock_frame() -> np.ndarray:
    frame = NEUTRAL.copy()
    h, w = frame.shape[:2]
    cx, cy = int(round(0.50 * w)), int(round(0.45 * h))
    sy, sx = h / 540.0, w / 960.0
    yy, xx = np.ogrid[:h, :w]
    dx = (xx - cx) / max(1e-6, sx)
    dy = (yy - cy) / max(1e-6, sy)
    r2 = dx * dx + dy * dy
    frame[(r2 >= 6.0) & (r2 <= 52.0)] = (45, 45, 225)
    frame[((np.abs(dx) <= 1.2) & (np.abs(dy) <= 5.5)) | ((np.abs(dy) <= 1.2) & (np.abs(dx) <= 5.5))] = (235, 240, 255)
    frame[r2 <= 8.0] = (245, 248, 255)
    return frame


class ImageHub(StubHub):
    def __init__(self, clock, provider):
        self.provider = provider
        super().__init__(clock, image=provider())
        self._next()

    def _next(self):
        self.image = self.provider()
        return super()._next()


class StubMount:
    def __init__(self):
        self.modes: list[str] = []
        self.frame_hook = None

    def ensure_mode(self, mode, **_kwargs):
        self.modes.append(mode)
        return SimpleNamespace(ok=True, mode=mode, reason="ok", attempts=0, state=mode)


class QuietStar:
    """Star detector stub that never triggers (keeps the test deterministic)."""

    def __init__(self):
        self.scans = 0

    def scan(self, frame, ts=None, seq=None, frame_ts=None):
        self.scans += 1
        return SimpleNamespace(triggered=False, score=0.0, full_x=0.0, full_y=0.0, x=0.0, y=0.0, latency_ms=1.0, reason="none")

    def clear_alert(self):
        pass

    def reset(self):
        pass


def boss_snap(boss: bool = False) -> HudSnapshot:
    return HudSnapshot(
        loading=False,
        boss={"present": boss, "hp_ratio": 0.8 if boss else 0.0, "red_density": 0.0, "toughness_up": False},
        skills={"q_ready": False, "e_ready": False, "r_ready": False, "r_bright": 0.0},
        party={"alive_slots": [1, 2, 3], "alive_slots_raw": [1, 2, 3], "qte_ready_slots": []},
        active_slot=1 if boss else None, death=False, dead_frames=0,
    )


def scripted_hud(schedule):
    hud = CombatHud()

    def detect(frame, ts=None, update_streak=True):
        return schedule()

    hud.detect = detect
    return hud


def test_boss_prefers_configured_segment_route_then_dismounts_and_locks(clock, tmp_path):
    start = clock.now
    routes = tmp_path / "routes.json"
    routes.write_text(
        '{"version":1,"canvas":8192,"routes":[{"id":"boss_qy","name":"怯影之翼接近路线","region":"xysg",'
        '"type":"boss","loop":false,"startTeleportId":"tp_xysg_06","segments":['
        '{"index":0,"mode":"mount","action":"move","waypoints":[{"x":0,"y":0},{"x":100,"y":0}],"scanDirs":4,"timeoutSec":20},'
        '{"index":1,"mode":"walk","action":"boss_engage","waypoints":[{"x":150,"y":0},{"x":200,"y":0}],"scanDirs":4,"timeoutSec":20}]}]}',
        encoding="utf-8",
    )
    cfg = default_store().load("tasks")
    cfg["boss"]["approach_routes"] = {"怯影之翼": "boss_qy"}
    elapsed = lambda: clock.now - start
    hub = StubHub(clock)
    locator = FakeLocator(lambda calls, ts: Fix(min(200.0, elapsed() * 120.0), 0.0, 0.0))
    backend = FakeBackend()
    mount = StubMount()
    tracking_calls: list[str] = []
    start_calls: list = []
    events: list[tuple[str, dict]] = []

    def tracking(name):
        tracking_calls.append(name)
        return TeleportOutcome(True, "ok", "direct_transport")

    def start_handler(pose):
        start_calls.append(pose)
        return TeleportOutcome(True, "ok", "beacon_transport")

    task = AutoBossTask(
        hub=hub, backend=backend, locator=locator, hud=scripted_hud(lambda: boss_snap(1.5 <= elapsed() < 3.5)),
        config=cfg, routes_path=str(routes), clock=clock, sleep=clock.sleep, queue=[("怯影之翼", 1)],
        boss_teleport=tracking, mount_controller=mount, start_teleport_handler=start_handler,
        on_event=lambda event, payload: events.append((event, payload)),
    )
    result = task.run(timeout_sec=60.0)
    assert result.status == "finished", result
    assert result.detail["stats"]["victories"] == 1
    assert tracking_calls == [] and len(start_calls) == 1
    assert mount.modes[0] == "mount" and mount.modes.count("walk") >= 2
    assert any(event == "approaching" and payload.get("channel") == "segments" for event, payload in events)
    assert any(event == "boss_route_start" and payload.get("ok") for event, payload in events)
    assert any(event == "boss_route_arrived" and payload.get("action") == "boss_engage" for event, payload in events)
    dismount = [payload for event, payload in events if event == "boss_engage" and payload.get("stage") == "dismount"]
    assert dismount and dismount[0]["ok"] and dismount[0]["mountState"] == "walk"
    assert ("mouse", "middle", True) in backend.ops and ("mouse", "left", True) in backend.ops
    assert backend.keyguard.empty


def test_boss_without_segment_route_falls_back_to_tracking_teleport(clock):
    start = clock.now
    calls: list[str] = []

    def tracking(name):
        calls.append(name)
        return TeleportOutcome(True, "ok", "direct_transport")

    task = AutoBossTask(
        hub=StubHub(clock), backend=FakeBackend(), hud=scripted_hud(lambda: boss_snap(0.4 <= clock.now - start < 1.2)),
        clock=clock, sleep=clock.sleep, queue=[("柯瑞夏", 1)], boss_teleport=tracking,
        marker_provider=lambda frame, now: DistanceMarker(0.5, 0.5, 20),
    )
    result = task.run(timeout_sec=60.0)
    assert result.status == "finished", result
    assert calls == ["柯瑞夏"] and result.detail["stats"]["victories"] == 1


def make_shiny(clock, route_dict, *, mode, hub_provider, refresh=None, star=None, on_event=None):
    start = clock.now
    route = Route.from_dict(route_dict)
    max_x = max(point.x for point in route.waypoints)
    hub = ImageHub(clock, lambda: hub_provider(clock.now - start))
    locator = FakeLocator(lambda calls, ts: Fix(min(max_x, (clock.now - start) * 300.0), 0.0, 0.0))
    backend = FakeBackend()
    mount = StubMount()
    task = AutoShinyTask(
        hub=hub, locator=locator, backend=backend, route=route, star=star or QuietStar(), mode=mode,
        notify=lambda payload: None, refresh_handler=refresh, clock=clock, sleep=clock.sleep,
        teleport_handler=lambda pose: TeleportOutcome(False, "unused"), mount_controller=mount,
        on_event=on_event,
    )
    return task, backend, mount, start


def test_shiny_fast_mode_scans_without_fighting_and_refreshes_after_lap(clock):
    refreshes: list[int] = []
    events: list[tuple[str, dict]] = []
    star = QuietStar()
    route = {
        "id": "r2_shiny_fast", "name": "极速扫闪", "region": "xysg", "type": "shiny", "loop": True,
        "segments": [{"index": 0, "mode": "fly", "action": "scan_only",
                      "waypoints": [{"x": 0, "y": 0}, {"x": 100, "y": 0}],
                      "altitudeEvents": [{"kind": "takeoff", "x": 20, "y": 0}], "scanDirs": 2, "timeoutSec": 20}],
    }
    task, backend, mount, _start = make_shiny(clock, route, mode="fast", hub_provider=lambda e: NEUTRAL, star=star,
                                              refresh=lambda: refreshes.append(1),
                                              on_event=lambda e, p: events.append((e, p)))
    result = task.run(max_rounds=1, timeout_sec=20.0)
    assert result.status == "finished", result
    assert refreshes == [1]
    assert mount.modes == ["fly"]
    # Two explicit 260px direction turns for scanDirs=2, no attack or lock clicks at all.
    assert sum(1 for op in backend.ops if op == ("move_rel", 260, 0)) == 2
    assert not any(op[0] == "mouse" for op in backend.ops)
    assert ("down", "SPACE") in backend.ops  # takeoff altitude anchor fired
    assert star.scans > 0
    assert any(event == "shiny_scan" and payload.get("stage") == "start" and payload.get("fight") is False for event, payload in events)
    assert not any(event == "shiny_scan" and payload.get("stage") == "fight_start" for event, payload in events)
    assert backend.keyguard.empty


def test_shiny_clear_mode_dismounts_locks_fights_and_remounts_for_next_point(clock):
    refreshes: list[int] = []
    events: list[tuple[str, dict]] = []
    route = {
        "id": "r2_shiny_clear", "name": "清怪刷闪", "region": "xysg", "type": "shiny", "loop": False,
        "segments": [
            {"index": 0, "mode": "walk", "action": "scan_and_fight",
             "waypoints": [{"x": 0, "y": 0}, {"x": 100, "y": 0}], "scanDirs": 1, "timeoutSec": 20},
            {"index": 1, "mode": "mount", "action": "move",
             "waypoints": [{"x": 150, "y": 0}, {"x": 300, "y": 0}], "scanDirs": 4, "timeoutSec": 20},
        ],
    }
    # Red lock marker is only visible after the middle-click request window, then disappears to end the fight.
    frames = lambda elapsed: red_lock_frame() if 0.75 <= elapsed < 2.6 else NEUTRAL
    task, backend, mount, _start = make_shiny(clock, route, mode="clear", hub_provider=frames,
                                              refresh=lambda: refreshes.append(1),
                                              on_event=lambda e, p: events.append((e, p)))
    result = task.run(max_rounds=1, timeout_sec=30.0)
    assert result.status == "finished", result
    assert refreshes == []
    assert mount.modes[0] == "walk" and "walk" in mount.modes and mount.modes[-1] == "mount"
    assert ("mouse", "middle", True) in backend.ops
    assert ("mouse", "left", True) in backend.ops
    stages = [payload.get("stage") for event, payload in events if event == "shiny_scan"]
    assert "lock_request" in stages and "fight_start" in stages and "fight_done" in stages
    fight_done = next(payload for event, payload in events if event == "shiny_scan" and payload.get("stage") == "fight_done")
    assert fight_done["reason"] == "lock_lost"
    assert backend.keyguard.empty


def test_shiny_star_during_clear_fight_preempts_within_budget_and_resumes(clock):
    holder: dict = {}
    observed: dict = {}

    class PhaseStar:
        def __init__(self):
            self.enabled = True

        def scan(self, frame, ts=None, seq=None, frame_ts=None):
            task = holder.get("task")
            if self.enabled and task is not None and task.mode_controller.phase == "fight":
                return SimpleNamespace(triggered=True, score=0.96, full_x=100.0, full_y=80.0, x=100.0, y=80.0,
                                       latency_ms=38.0, reason="immediate")
            return SimpleNamespace(triggered=False, score=0.0, full_x=0.0, full_y=0.0, x=0.0, y=0.0, latency_ms=1.0, reason="none")

        def clear_alert(self):
            pass

        def reset(self):
            pass

    star = PhaseStar()
    events: list[tuple[str, dict]] = []
    notify_payloads: list[dict] = []
    route = {
        "id": "r2_shiny_preempt", "name": "星彩中断", "region": "xysg", "type": "shiny", "loop": False,
        "segments": [{"index": 0, "mode": "walk", "action": "scan_and_fight",
                      "waypoints": [{"x": 0, "y": 0}, {"x": 100, "y": 0}], "scanDirs": 1, "timeoutSec": 20}],
    }
    frames = lambda elapsed: red_lock_frame() if 0.35 <= elapsed < 3.0 else NEUTRAL
    task, backend, _mount, _start = make_shiny(clock, route, mode="clear", hub_provider=frames, star=star,
                                               on_event=lambda e, p: events.append((e, p)))

    def notify(payload):
        notify_payloads.append(dict(payload))

    task.notify_callback = notify

    def on_event(event, payload):
        events.append((event, payload))
        if event == "awaiting_takeover":
            observed["latency"] = payload.get("detectionLatencyMs")
            observed["keys_empty"] = backend.keyguard.empty
            observed["message"] = payload.get("message")
            star.enabled = False
            task.takeover()
            task.resume()

    task.on_event = on_event
    holder["task"] = task
    result = task.run(max_rounds=1, timeout_sec=30.0)
    assert result.status == "finished", result
    assert observed.get("latency") == 38.0 and observed["latency"] < 100.0
    assert observed.get("keys_empty") is True
    assert "星彩" in str(observed.get("message"))
    assert notify_payloads and notify_payloads[0]["score"] >= 0.92
    assert task.alert_count == 1
    assert any(event == "awaiting_takeover" for event, _ in events)
    assert any(event == "manual_takeover" for event, _ in events)
    assert backend.keyguard.empty
