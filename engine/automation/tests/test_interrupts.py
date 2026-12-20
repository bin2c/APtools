from __future__ import annotations

from engine.automation.core.interrupts import InterruptManager, InterruptPriority


def test_priority_order_and_consume(clock):
    manager = InterruptManager(clock=clock)
    manager.request(InterruptPriority.MAIN_TASK, "step")
    manager.request(InterruptPriority.DEATH_OR_DISCONNECT, "dead")
    manager.request(InterruptPriority.SHINY_FOUND, "shiny")
    assert manager.peek().name == "shiny"
    assert [r.name for r in manager.pending()] == ["shiny", "dead", "step"]
    assert manager.triggering_now().name == "shiny"
    assert manager.consume().name == "shiny"
    assert manager.consume().name == "dead"
    assert manager.consume().name == "step"
    assert manager.consume() is None


def test_emergency_outranks_everything_and_notifies_listener_immediately(clock):
    manager = InterruptManager(clock=clock)
    seen = []
    manager.add_listener(InterruptPriority.EMERGENCY_STOP, lambda request: seen.append(("estop", request.created_at)))
    manager.add_listener(InterruptPriority.SHINY_FOUND, lambda request: seen.append(("shiny", request.created_at)))
    manager.request(InterruptPriority.SHINY_FOUND, "shiny")
    manager.request(InterruptPriority.EMERGENCY_STOP, "hotkey")
    assert manager.peek().priority == InterruptPriority.EMERGENCY_STOP
    assert seen == [("shiny", 1000.0), ("estop", 1000.0)]
    assert manager.triggering_now().name == "hotkey"


def test_clear_and_wait(clock):
    manager = InterruptManager(clock=clock)
    manager.request(InterruptPriority.SHINY_FOUND, "shiny")
    assert manager.wait(0.0) is not None
    manager.clear(InterruptPriority.SHINY_FOUND)
    assert manager.triggering_now() is None
    assert manager.wait(0.0) is None
