from __future__ import annotations

import threading

import pytest

from engine.automation.core.hfsm import Hfsm, StateSpec
from engine.automation.tests.conftest import FakeClock


class Ctx:
    def __init__(self):
        self.events: list[str] = []


def test_state_timeout_transitions_to_recovery(clock):
    ctx = Ctx()
    states = [
        StateSpec("work", lambda c: None, 1.0, "recover", on_enter=lambda c: c.events.append("enter_work")),
        StateSpec("recover", lambda c: c.events.append("recover_tick") if len(c.events) < 4 else None, 0.5, "work", on_enter=lambda c: c.events.append("enter_recover")),
    ]
    hfsm = Hfsm("t", states, "work", clock=clock)
    hfsm.tick(ctx)
    assert hfsm.current == "work"
    clock.advance(1.01)
    assert hfsm.tick(ctx) == "recover"
    assert hfsm.current == "recover"
    assert any(entry.event == "timeout" and entry.state == "work" for entry in hfsm.log)
    assert ctx.events[:2] == ["enter_work", "enter_recover"]


def test_missing_max_duration_or_timeout_is_rejected():
    with pytest.raises(ValueError, match="max_duration"):
        Hfsm("bad", [StateSpec("a", None, 0, "a")], "a")
    with pytest.raises(ValueError, match="on_timeout"):
        Hfsm("bad", [StateSpec("a", None, 1.0, "missing")], "a")
    with pytest.raises(ValueError, match="transition"):
        Hfsm("bad", [StateSpec("a", None, 1.0, "a", transitions={"x": "nope"})], "a")


def test_run_has_hard_outer_deadline(clock):
    states = [StateSpec("idle", lambda c: None, 100.0, "idle")]
    hfsm = Hfsm("t", states, "idle", clock=clock)
    # A fake clock that advances each tick guarantees the bounded loop exits.
    ticks = {"n": 0}

    def tick_clock():
        ticks["n"] += 1
        clock.advance(0.01)
        return clock()

    hfsm.clock = tick_clock
    result = hfsm.run(Ctx(), timeout_sec=0.5, tick_sec=0.0)
    assert result == "deadline"
    assert ticks["n"] < 200


def test_exception_routes_to_timeout_recovery(clock):
    ctx = Ctx()

    def boom(c):
        raise RuntimeError("boom")

    states = [
        StateSpec("a", boom, 10.0, "safe"),
        StateSpec("safe", lambda c: None, 10.0, "a"),
    ]
    hfsm = Hfsm("t", states, "a", clock=clock)
    hfsm.tick(ctx)
    assert hfsm.current == "safe"
    assert isinstance(ctx.error, RuntimeError)
    assert any(entry.event == "exception" for entry in hfsm.log)


def test_nested_child_hfsm_finishes_parent(clock):
    ctx = Ctx()
    child_done = {"n": 0}

    def child_tick(c):
        child_done["n"] += 1
        return "done" if child_done["n"] >= 2 else None

    child = Hfsm("child", [StateSpec("step", child_tick, 5.0, "step")], "step", clock=clock)
    child.states["step"].transitions = {"done": "__finish__"}
    # A child finishing is signalled through finish(), which parent observes.
    def parent_tick(c):
        return "second" if child.finished else None

    # Use explicit finish from child tick through context hook instead.
    def child_tick_finish(c):
        child_done["n"] += 1
        if child_done["n"] >= 2:
            child.finish(c)
        return None

    child = Hfsm("child", [StateSpec("step", child_tick_finish, 5.0, "step")], "step", clock=clock)
    parent = Hfsm("parent", [
        StateSpec("phase1", None, 10.0, "phase2", child=child, transitions={"done": "phase2"}),
        StateSpec("phase2", None, 10.0, "phase1"),
    ], "phase1", clock=clock)
    parent.tick(ctx)  # enter phase1 + child
    parent.tick(ctx)  # tick 1
    parent.tick(ctx)  # tick 2 -> child finishes, parent observes "done" immediately
    assert parent.current == "phase2"


def test_stop_event_halts(clock):
    hfsm = Hfsm("t", [StateSpec("idle", lambda c: None, 100.0, "idle")], "idle", clock=clock)
    ev = threading.Event()
    ev.set()
    assert hfsm.run(Ctx(), timeout_sec=5.0, stop_event=ev) == "stopped"
