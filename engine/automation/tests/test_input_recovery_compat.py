from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest
from engine.automation.core.teleport_v2 import TeleportController
from engine.automation.core.menu_detection import is_escape_menu
from engine.automation.perception.ocr_service import OcrRegionResult
from engine.automation.backends.input_backend import _ForegroundOS, InputBackendError
from engine.automation.core.navigator import Route, Waypoint
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.automation.tasks.route_context import RouteContext
from engine.automation.tests.helpers import FakeBackend, FakeLocator, StubHub, Fix


def test_esc_evidence():
    lines = [{"text": "系统 设置", "score": .9}]
    assert is_escape_menu(OcrRegionResult(lines=lines))
    assert is_escape_menu({"lines": lines})
    assert not is_escape_menu([{"text": "设置"}] * 3)
    assert not is_escape_menu([{"text": "退出游戏", "score": .2}])


@pytest.mark.parametrize("ui", ["loading", "unknown", "world", "open_region"])
def test_esc_no_guessing_or_double_tap(clock, ui):
    backend = Mock()
    ctrl = TeleportController(hub=StubHub(clock), backend=backend, clock=clock, sleep=clock.sleep,
                              ui_detector=lambda *_: ui)
    ctrl._fresh_frame = lambda _: ctrl.hub._next()
    ctrl.hud = NS(is_loading_or_transition=lambda _: ui == "loading", detect_party_slots=lambda _: {})
    ctrl._ocr_lines = lambda *_: []
    assert not ctrl._ensure_main_hud("fls", known_open=True)
    assert backend.tap_key.call_count == int(ui == "open_region")
    ctrl._fresh_frame = lambda _: None
    assert not ctrl._ensure_main_hud("fls", known_open=True)
    assert backend.tap_key.call_count == int(ui == "open_region")


def test_cursor_on_child_overlay_or_offset():
    os = _ForegroundOS.__new__(_ForegroundOS)
    os.wt = NS(POINT=lambda: NS(x=-180, y=150))
    os.ct = NS(byref=lambda p: p)
    os.user32 = NS(GetCursorPos=lambda p: True, WindowFromPoint=lambda p: 42, GetAncestor=lambda *_: 20)
    os.verify_cursor(20, -180, 150)
    with pytest.raises(InputBackendError):
        os.verify_cursor(20, -10, 150)
    with pytest.raises(InputBackendError):
        os.verify_cursor(19, -180, 150)


@pytest.mark.parametrize("success", [True, False])
def test_lap_retry_gate(clock, success):
    handler = Mock(side_effect=[False, False, False, NS(ok=success, reason="map_open_timeout")])
    task = AutoShinyTask(hub=StubHub(clock), locator=FakeLocator(lambda *_: Fix(0, 0, 0)),
                         backend=FakeBackend(), route=Route("t", "t", "fls", [Waypoint(0, 0), Waypoint(20, 0)], loop=True),
                         clock=clock, sleep=clock.sleep, mode="clear", refresh_handler=handler)
    ctx = RouteContext()
    task._emit("round_complete", round=10)
    for count, delay in enumerate((5, 15, 30), 1):
        assert task._waiting_for_refresh(ctx)
        assert handler.call_count == count and task.backend.keyguard.empty
        clock.sleep(delay)
        assert task._waiting_for_refresh(ctx)
    assert handler.call_count == 4
    assert task._refresh_at is None
    if success:
        assert task.hfsm.current == "locate" and not task.control_failure
    else:
        assert task.control_failure == "teleport_failed"


def test_reselect_keeps_completed_and_backup(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "kibo_loop"))
    from checkpoint import Checkpoint, Equipped, Image, NAME_SIZE, SLOT_SAMPLE_SIZE
    path = tmp_path / "progress.json"
    cp = Checkpoint(25, path)
    cp.progress.batch = 10
    cp.ready = True
    cp.completed = [Image.new("1", NAME_SIZE, 1)]
    cp.equipped = [Equipped(Image.new("1", NAME_SIZE), Image.new("RGB", SLOT_SAMPLE_SIZE)) for _ in range(3)]
    cp.progress.counts = [1, 1, 0]
    cp.save()
    before = path.read_bytes()
    backup = Checkpoint(25, path).reselect_batch()
    restored = Checkpoint(25, path)
    assert backup.read_bytes() == before and restored.progress.batch == 10
    assert len(restored.completed) == 1 and not restored.equipped and not restored.ready
    assert restored.progress.counts == [0, 0, 0]


def test_finished_failure_does_not_spend_next_lap(clock, tmp_path):
    from engine.automation.core.exploration_session import ExplorationSession
    from engine.automation.core.map_teleport import TeleportOutcome
    session = ExplorationSession("test", "shiny", clock=clock, start_watchdog=False,
                                 budget_path=tmp_path / "budget.json")
    ctrl = TeleportController(hub=StubHub(clock), backend=FakeBackend(), clock=clock, sleep=clock.sleep)
    ctrl.session = session
    ctrl.catalog = NS(resolve=lambda *_: NS(mode="route", reason="ok", anchor=NS(name="test", local_id="1001004")))
    ctrl.failure_store = NS(save=lambda *_a, **_kw: None)
    ctrl._ensure_main_hud = Mock(return_value=True)
    ctrl._attempt = Mock(return_value=TeleportOutcome(False, "map_open_timeout", "map"))
    assert not ctrl.teleport("xysg").ok
    assert session.budget["teleport:xysg:1001004"] == 0
    ctrl._attempt.return_value = TeleportOutcome(True, "ok", "landing")
    assert ctrl.teleport("xysg").ok


def test_boss_tracking_requires_gameplay_and_rechecks_before_esc(clock):
    from engine.automation.core.teleport_track import _wait_main_stable, _close_visible_map
    ctrl = Mock(clock=clock, tp={})
    ctrl._detect_ui.side_effect = ["open_region", "world"]
    _close_visible_map(ctrl, "fls")
    assert ctrl.backend.tap_key.call_count == 1
    ctrl._next_fresh.side_effect = [NS(seq=i, ts=i) for i in range(1, 6)]
    ctrl._is_main_gameplay_hud.side_effect = [False, True, None, True, True]
    assert _wait_main_stable(ctrl, 1)
    assert ctrl._next_fresh.call_count == 5
