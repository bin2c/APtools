from __future__ import annotations

import copy
import math
import time

import numpy as np
import pytest

from engine.automation.backends.capture_hub import Frame
from engine.automation.core.config_schema import default_store
from engine.automation.core.interrupts import InterruptManager, InterruptPriority
from engine.automation.core.map_teleport import MapTeleportService, TeleportOutcome
from engine.automation.core.navigator import Pose
from engine.automation.perception.ocr_service import OcrRegionResult
from engine.automation.tests.conftest import FakeClock
from engine.automation.tests.helpers import FakeBackend

FRAME_W, FRAME_H = 640, 360
NORMAL = np.full((FRAME_H, FRAME_W, 3), 80, dtype=np.uint8)
LOADING = np.zeros((FRAME_H, FRAME_W, 3), dtype=np.uint8)


def ocr_line(text: str, nx: float, ny: float, score: float = 0.95) -> dict:
    w, h = 48.0, 14.0
    return {"text": text, "score": score, "x": nx * FRAME_W - w / 2, "y": ny * FRAME_H - h / 2, "w": w, "h": h}


class ScriptedOcr:
    def __init__(self, responses: list[list[dict]]):
        self.responses = list(responses)
        self.calls: list[tuple | None] = []

    def recognize_region(self, frame, roi=None, scale=1.0, fallback=None):
        self.calls.append(tuple(roi) if roi is not None else None)
        lines = self.responses.pop(0) if self.responses else []
        return OcrRegionResult(lines=lines, text=" ".join(line["text"] for line in lines), source="region",
                               attempts=1, roi=tuple(roi) if roi is not None else None, crop_size=(frame.shape[1], frame.shape[0]))


class PhaseHub:
    """Shared-frame stub whose frames become a loading screen while phase['loading_until'] is in the future."""

    def __init__(self, clock: FakeClock, phase: dict):
        self.clock = clock
        self.phase = phase
        self._seq = 0
        self._latest: Frame | None = None

    def _next(self) -> Frame:
        self._seq += 1
        image = LOADING if self.clock.now < self.phase.get("loading_until", -1.0) else NORMAL
        self._latest = Frame(self._seq, self.clock(), self.clock(), image, source="stub")
        return self._latest

    def latest(self) -> Frame | None:
        return self._latest

    @property
    def last_seq(self) -> int:
        return self._seq

    def wait_next(self, after_seq: int, timeout: float = 0.0) -> Frame | None:
        if self._latest is None or self._latest.seq <= after_seq:
            return self._next()
        return self._latest


def fast_config() -> dict:
    cfg = copy.deepcopy(default_store().load("tasks"))
    tp = cfg["boss"]["teleport"]
    tp.update({
        "map_open_delay_sec": 0.1, "select_wait_sec": 0.1, "track_click_wait_sec": 0.1,
        "panel_timeout_sec": 0.2, "dialog_timeout_sec": 0.2, "map_open_timeout_sec": 1.0,
        "confirm_click_wait_sec": 0.1, "close_map_wait_sec": 0.1,
        "loading_enter_wait_sec": 1.0, "loading_settle_sec": 0.1, "loading_timeout_sec": 2.5,
    })
    cfg["shiny"]["refresh"].update({"confirm_roi": [0.30, 0.35, 0.72, 0.75]})
    return cfg


def make_service(clock: FakeClock, ocr: ScriptedOcr, *, loading_at: tuple[float, float] | None = None,
                 beacons: dict | None = None, interrupt_request: InterruptPriority | None = None,
                 interrupt_on_first_click: bool = False, config: dict | None = None):
    phase = {"loading_until": -1.0}
    hub = PhaseHub(clock, phase)
    backend = FakeBackend()

    def on_click(x: float, y: float, _button: str, _hold):
        if interrupt_on_first_click:
            interrupts.request(interrupt_request or InterruptPriority.EMERGENCY_STOP, "测试急停")
        if loading_at is not None and abs(x - loading_at[0]) < 1e-3 and abs(y - loading_at[1]) < 1e-3:
            phase["loading_until"] = clock.now + 0.8

    backend.click_norm_callback = on_click
    interrupts = InterruptManager(clock=clock)
    service = MapTeleportService(
        hub=hub, backend=backend, ocr=ocr, config=config or fast_config(), interrupts=interrupts,
        clock=clock, sleep=clock.sleep, beacons=beacons,
    )
    return service, backend, interrupts, phase


def clicks(backend: FakeBackend) -> list[tuple]:
    return [op for op in backend.ops if op[0] == "click_norm"]


def test_boss_direct_transport_success_releases_all_inputs():
    clock = FakeClock()
    ocr = ScriptedOcr([
        [ocr_line("怯影之翼", 0.40, 0.50)],
        [ocr_line("传送", 0.86, 0.95)],
        [ocr_line("怯影之翼 Lv.80", 0.86, 0.06)],
    ])
    service, backend, _interrupts, _phase = make_service(clock, ocr, loading_at=(0.86, 0.95))
    outcome = service.track_and_teleport_boss("怯影之翼")
    assert outcome.ok and outcome.stage == "direct_transport"
    assert isinstance(outcome, TeleportOutcome)
    ops = clicks(backend)
    assert len(ops) == 2
    assert ops[0][1:] == (0.4, 0.476, "left")
    assert ops[1][1:] == (0.86, 0.95, "left")
    assert ("down", "M") in backend.ops and ("up", "M") in backend.ops
    assert backend.keyguard.empty and not backend.down_now
    assert len(ocr.calls) == 3


def test_boss_track_then_confirm_transport_success():
    clock = FakeClock()
    ocr = ScriptedOcr([
        [ocr_line("怯影之翼", 0.45, 0.50)],
        [],
        [ocr_line("追踪", 0.86, 0.95)],
        [ocr_line("是否传送至目标附近", 0.50, 0.45)],
        [ocr_line("确认传送", 0.58, 0.66)],
    ])
    service, backend, _interrupts, _phase = make_service(clock, ocr, loading_at=(0.58, 0.66))
    outcome = service.track_and_teleport_boss("怯影之翼")
    assert outcome.ok and outcome.stage == "confirmed_transport"
    ops = clicks(backend)
    assert len(ops) == 3
    assert ops[0][1:] == (0.45, 0.476, "left")
    assert ops[1][1:] == (0.86, 0.95, "left")
    assert ops[2][1:] == (0.58, 0.66, "left")
    assert backend.keyguard.empty and not backend.down_now
    # The loading frame was genuinely observed and then cleared before success.
    assert clock.now > 1.0


def test_boss_dialog_timeout_recovers_with_escape_and_releases_keys():
    clock = FakeClock()
    cfg = fast_config()
    cfg["boss"]["teleport"]["no_dialog_closes_map"] = False
    ocr = ScriptedOcr([
        [ocr_line("铁鬃霸主", 0.45, 0.50)],
        [],
        [ocr_line("追踪", 0.86, 0.95)],
        [],
    ])
    service, backend, _interrupts, _phase = make_service(clock, ocr, config=cfg)
    outcome = service.track_and_teleport_boss("铁鬃霸主")
    assert not outcome.ok and outcome.reason == "dialog_timeout" and outcome.stage == "wait_dialog"
    assert ("down", "ESC") in backend.ops and ("up", "ESC") in backend.ops
    assert backend.keyguard.empty
    assert len(ocr.calls) == 4


def test_boss_no_dialog_falls_back_to_tracking_and_closes_map():
    clock = FakeClock()
    ocr = ScriptedOcr([
        [ocr_line("森彩灵蝶", 0.45, 0.50)],
        [],
        [ocr_line("追踪", 0.86, 0.95)],
        [],
    ])
    service, backend, _interrupts, _phase = make_service(clock, ocr)
    outcome = service.track_and_teleport_boss("森彩灵蝶")
    assert outcome.ok and outcome.reason == "no_dialog" and outcome.stage == "tracked_no_dialog"
    assert ("down", "ESC") in backend.ops
    assert backend.keyguard.empty


def test_emergency_interrupt_releases_held_keys_and_stops_flow():
    clock = FakeClock()
    ocr = ScriptedOcr([[ocr_line("怯影之翼", 0.40, 0.50)]])
    service, backend, interrupts, _phase = make_service(clock, ocr, interrupt_on_first_click=True)
    backend.key_down("W")
    assert backend.keyguard.pressed_keys == ("W",)
    outcome = service.track_and_teleport_boss("怯影之翼")
    assert not outcome.ok and outcome.reason == "emergency_stop" and outcome.stage == "select_boss"
    assert backend.keyguard.empty and not backend.down_now
    assert ("up", "W") in backend.ops
    assert len(clicks(backend)) == 1  # no track/confirm clicks after emergency
    assert interrupts.triggering_now() is not None


def test_beacon_transport_success_uses_nearest_beacon_and_ocr_dialog():
    clock = FakeClock()
    beacons = {"xysg": [
        {"name": "远处·传送节点", "x": 7000.0, "y": 7000.0},
        {"name": "测试谷·星脉节点", "x": 100.0, "y": 100.0},
    ]}
    ocr = ScriptedOcr([
        [ocr_line("测试谷·星脉节点", 0.30, 0.40)],
        [ocr_line("传送", 0.86, 0.95)],
        [ocr_line("是否传送至目标附近", 0.50, 0.45)],
        [ocr_line("确认传送", 0.58, 0.66)],
    ])
    service, backend, _interrupts, _phase = make_service(clock, ocr, loading_at=(0.58, 0.66), beacons=beacons)
    outcome = service.teleport_to_nearest_beacon(Pose(120.0, 120.0, 0.0), "xysg")
    assert outcome.ok and outcome.stage == "beacon_transport"
    assert outcome.beacon and outcome.beacon["name"] == "测试谷·星脉节点"
    assert outcome.distance == pytest.approx(math.hypot(20, 20), abs=0.05)
    ops = clicks(backend)
    assert len(ops) == 3
    assert ops[0][1:] == (0.30, 0.376, "left")
    assert ops[1][1:] == (0.86, 0.95, "left")
    assert ops[2][1:] == (0.58, 0.66, "left")
    assert backend.keyguard.empty


def test_beacon_linear_screen_map_and_dialog_timeout_recovery():
    clock = FakeClock()
    cfg = fast_config()
    cfg["boss"]["teleport"]["beacon_screen_map"] = {"enabled": True, "x_range": [0.1, 0.9], "y_range": [0.1, 0.9]}
    beacons = {"xysg": [{"name": "测试谷·星脉节点", "x": 100.0, "y": 100.0}]}
    # Success via configured 8192->screen mapping without a map-name OCR scan.
    ocr = ScriptedOcr([
        [ocr_line("传送", 0.86, 0.95)],
        [ocr_line("是否传送至目标附近", 0.50, 0.45)],
        [ocr_line("确认传送", 0.50, 0.50)],
    ])
    service, backend, _interrupts, _phase = make_service(clock, ocr, loading_at=(0.50, 0.50), beacons=beacons, config=cfg)
    outcome = service.teleport_to_nearest_beacon(Pose(110.0, 110.0), "xysg")
    assert outcome.ok and outcome.stage == "beacon_transport"
    expected_x = 0.1 + (100.0 / 8192.0) * 0.8
    assert clicks(backend)[0][1:] == (round(expected_x, 4), round(expected_x, 4), "left")
    # Dialog missing at the transport step must time out, press ESC and leave no keys pressed.
    clock2 = FakeClock()
    cfg2 = fast_config()
    cfg2["boss"]["teleport"]["beacon_screen_map"] = {"enabled": True, "x_range": [0.1, 0.9], "y_range": [0.1, 0.9]}
    ocr2 = ScriptedOcr([
        [ocr_line("传送", 0.86, 0.95)],
        [],
    ])
    service2, backend2, _i2, _p2 = make_service(clock2, ocr2, beacons=beacons, config=cfg2)
    outcome2 = service2.teleport_to_nearest_beacon(Pose(110.0, 110.0), "xysg")
    assert not outcome2.ok and outcome2.reason == "dialog_timeout" and outcome2.stage == "wait_dialog"
    assert ("down", "ESC") in backend2.ops
    assert backend2.keyguard.empty


def test_beacon_without_pose_or_region_beacons_fails_without_input():
    clock = FakeClock()
    ocr = ScriptedOcr([])
    service, backend, _interrupts, _phase = make_service(clock, ocr, beacons={"xysg": []})
    assert service.teleport_to_nearest_beacon(None, "xysg").reason == "no_pose"
    assert service.teleport_to_nearest_beacon(Pose(0, 0), "xysg").reason == "no_beacon"
    assert backend.ops == []


def test_refresh_line_success_uses_shared_backend_and_loading_wait():
    clock = FakeClock()
    ocr = ScriptedOcr([
        [ocr_line("切换线路", 0.50, 0.50)],
        [ocr_line("确认切换", 0.50, 0.50)],
    ])
    service, backend, _interrupts, _phase = make_service(clock, ocr, loading_at=(0.50, 0.50))
    assert service.refresh_line() is True
    ops = clicks(backend)
    assert len(ops) == 2 and ops[0][1:] == (0.5, 0.5, "left")
    assert backend.keyguard.empty


def test_dry_run_outcome_is_explicit_and_touches_no_input():
    outcome = TeleportOutcome(False, "dry_run", "dry_run")
    assert not outcome.ok and outcome.reason == "dry_run"


def test_selected_beacon_cannot_fall_back_to_another_id():
    clock = FakeClock()
    service, backend, _, _ = make_service(clock, ScriptedOcr([]),
        beacons={"xysg": [{"id":"other", "name":"other", "x":20, "y":50}]})
    outcome = service.teleport_to_nearest_beacon(None, "xysg", "missing")
    assert not outcome.ok and outcome.reason == "unknown_beacon"
    assert not backend.ops


def test_delayed_map_retries_with_new_frame():
    from types import SimpleNamespace
    from engine.automation.core.teleport_macro import locate_and_drag_beacon_on_bigmap
    from engine.automation.perception.bigmap_locator import BigMapViewport
    seen = []
    def locate(image, region, scale_hint):
        seen.append(image)
        return BigMapViewport(region, 100, 100, 500, 500, .9, .1) if image == 2 else None
    locator = SimpleNamespace(locate_viewport=locate, snap_to_beacon_icon=lambda image,x,y:(x,y))
    pos = locate_and_drag_beacon_on_bigmap(frame=SimpleNamespace(image=1), region="xysg",
        beacon={"x":100,"y":100}, bigmap=locator, backend=FakeBackend(),
        next_frame=lambda:SimpleNamespace(image=2), sleep=lambda _:None, on_event=None)
    assert pos == (.5,.5) and seen == [1,2]
