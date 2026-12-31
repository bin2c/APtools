"""Use simulated capture and input only. Never connect to or log off a real session."""
from types import SimpleNamespace as NS
from unittest.mock import Mock
import threading
import time

import pytest

from engine.automation.core.boss_defense import BossDefense
from engine.automation.core.boss_combat_runtime import run_combat_round
from engine.automation.core.boss_engagement import BossTargetCatalog, EngagementTracker
from engine.automation.perception.combat_hud import CombatHud, HudSnapshot
from engine.automation.tests.helpers import FakeBackend
from engine.automation.tests.test_combat_flash import _make_cross_frame
from engine.child_session import manager as cs


def cross(red):
    return _make_cross_frame((20, 20, 255) if red else (20, 240, 255))


def test_repeated_flash_color_change_failed_input_and_stale_frames(clock):
    backend = Mock()
    stop = threading.Event()
    defense = BossDefense(NS(), backend, clock, stop, None, Mock(), True)
    red, yellow = cross(True), cross(False)
    def frame(img, age=0, engaged=True):
        clock.advance(.04)
        defense.update(NS(ts=clock() - age, image=img), engaged)
    frame(red, .3)
    frame(red, engaged=False)
    backend._is_foreground.return_value = False
    frame(red)
    backend._is_foreground.return_value = True
    backend.tap_key.side_effect = [RuntimeError("busy"), None, None]
    frame(red)
    frame(red)
    for _ in range(7):
        frame(red)
    frame(yellow)
    frame(yellow)
    frame(red)
    stop.set()
    frame(yellow)
    assert (defense.red, defense.yellow, defense.errors) == (2, 1, 1)
    assert backend.tap_key.call_count == 3
    backend.click.assert_called_once_with("right", hold=.08)


@pytest.mark.parametrize("enabled,hp,match,expected", [
    (True, .8, True, True), (False, .8, True, False),
    (True, 0, True, False), (True, .8, False, False),
])
def test_boss_bar_without_lock_obeys_config(clock, enabled, hp, match, expected):
    target = BossTargetCatalog().resolve("雷雷云")
    frame = cross(True)
    backend = FakeBackend()
    hud = CombatHud(clock=clock)
    hud.detect = lambda i, ts, **kw: HudSnapshot(loading=False, active_slot=1, party={"alive_slots": [1]},
        boss={"present": True, "hp_ratio": hp}, skills={}, ts=ts)
    def wait(seq, timeout):
        clock.advance(.04)
        return NS(seq=seq+1, ts=clock(), image=frame)
    logs = []
    run_combat_round(bus=NS(wait_next=wait), backend=backend, hud=hud, target=target,
        encounter=NS(detect_lock_marker=lambda _: (False, 0)), tracker=EngagementTracker(target),
        stop_event=threading.Event(), clock=clock, sleep=clock.sleep, report=lambda m, f: logs.append(f),
        name_provider=lambda _: target.name if match else "错误目标", max_duration_sec=.14, boss_config={"auto_dodge_flash": enabled})
    assert backend.ops.count(("down", "SHIFT")) == int(expected)
    assert any(x.get("flash") == "red" for x in logs) == expected
    assert backend.keyguard.empty


@pytest.mark.parametrize("red", [True, False])
def test_flash_interrupts_held_attack_and_stops_with_round(red):
    frame = cross(red)
    backend = FakeBackend()
    cap = NS(latest=(time.monotonic(), None), frame_interval=.02)
    released = threading.Event()
    down = backend.mouse_down
    def start_attack(button):
        down(button)
        if button == "left":
            cap.latest = (time.monotonic(), frame)
    backend.mouse_down = start_attack
    action = backend.tap_key if red else backend.click
    def send(*a, **kw):
        action(*a, **kw)
        released.set()
    if red:
        backend.tap_key = send
    else:
        backend.click = send
    with BossDefense(NS(cap=cap), backend, time.monotonic, threading.Event(), None, Mock(), True) as defense:
        defense.update(NS(ts=time.monotonic(), image=None), True)
        defense.heavy(1.4)
        assert released.wait(.8)
    response = ("down", "SHIFT") if red else ("mouse", "right", True)
    assert backend.ops.index(("mouse", "left", False)) < backend.ops.index(response)
    assert backend.keyguard.empty and not defense.thread.is_alive() and cap.frame_interval == .02


@pytest.mark.parametrize("actual,current", [(0,1), (1,1), (4,1), (0xffffffff,1), (3,0)])
def test_wrong_session_never_logged_off(monkeypatch, tmp_path, actual, current):
    monkeypatch.setattr(cs, "inspect_status", lambda _: {"activeChildSessionId": 3, "hostRunning": True})
    monkeypatch.setattr(cs, "_current_process_session_id", lambda: current)
    monkeypatch.setattr(cs, "_confirmed_child_id", lambda: actual)
    stop = Mock()
    monkeypatch.setattr(cs, "send_host_command", stop)
    with pytest.raises(RuntimeError):
        cs.logoff_child_session(tmp_path)
    stop.assert_not_called()


def test_logoff_targets_child_and_waits(monkeypatch, tmp_path):
    state = {"activeChildSessionId": 3, "hostRunning": False}
    monkeypatch.setattr(cs, "inspect_status", Mock(side_effect=[state, dict(state, activeChildSessionId=0)]))
    monkeypatch.setattr(cs, "_current_process_session_id", lambda: 1)
    monkeypatch.setattr(cs, "_list_session_processes", lambda _, strict: [])
    sid = Mock(side_effect=[3, 3, 3, 0])
    monkeypatch.setattr(cs, "_confirmed_child_id", sid)
    wts = Mock()
    monkeypatch.setattr(cs, "ct", NS(WinDLL=lambda *a, **kw: wts))
    assert cs.logoff_child_session(tmp_path)["activeChildSessionId"] == 0
    assert wts.WTSLogoffSession.call_count == 1
    assert wts.WTSLogoffSession.call_args.args[1].value == 3
    assert sid.call_count == 4


def test_viewer_disconnect_alone_is_not_exit(monkeypatch, tmp_path):
    state = {"activeChildSessionId": 3, "hostRunning": True}
    monkeypatch.setattr(cs, "inspect_status", lambda _: state)
    monkeypatch.setattr(cs, "_current_process_session_id", lambda: 1)
    monkeypatch.setattr(cs, "_confirmed_child_id", Mock(side_effect=[3, 3, 3] + [0]*30))
    monkeypatch.setattr(cs, "_list_session_processes", lambda _, strict: [(42, "game.exe")])
    monkeypatch.setattr(cs, "time", NS(sleep=lambda _: None))
    wts = Mock()
    monkeypatch.setattr(cs, "ct", NS(WinDLL=lambda *a, **kw: wts))
    def stop(*args):
        wts.WTSLogoffSession.assert_called_once()
    monkeypatch.setattr(cs, "send_host_command", stop)
    with pytest.raises(RuntimeError, match="仍在退出"):
        cs.logoff_child_session(tmp_path)


@pytest.mark.parametrize("block", ["paused", "cancelled", "stale", "disarmed", "focus"])
def test_late_block_prevents_input_after_detection(clock, monkeypatch, block):
    backend = Mock()
    session = NS(paused=False, cancelled=False)
    defense = BossDefense(NS(), backend, clock, threading.Event(), session, Mock(), True)
    def detect(image):
        if block == "stale":
            clock.advance(.25)
        elif block == "disarmed":
            defense.disarm()
        elif block == "focus":
            backend._is_foreground.side_effect = RuntimeError("no window")
        else:
            setattr(session, block, True)
        return "red"
    monkeypatch.setattr("engine.automation.core.boss_defense.read_combat_flash", detect)
    defense.update(NS(ts=clock(), image=None), True)
    backend.tap_key.assert_not_called()
    assert not defense.pending.is_set()
