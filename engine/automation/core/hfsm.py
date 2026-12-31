"""Hierarchical finite state machine with mandatory per-state timeout recovery.

Design rules enforced here:
- every state declares ``max_duration > 0`` and an ``on_timeout`` recovery
  (a target state name or a callable returning one);
- ``run`` always has an outer deadline, so no unbounded ``while True`` exists;
- every transition and timeout is recorded in a bounded state log;
- a state may host a child HFSM, ticked automatically when no ``on_tick`` is set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time
from typing import Any, Callable

TickFn = Callable[[Any], "str | None"]
TimeoutFn = str | Callable[[Any], "str | None"]
Clock = Callable[[], float]


@dataclass
class StateSpec:
    name: str
    on_tick: TickFn | None
    max_duration: float
    on_timeout: TimeoutFn
    on_enter: Callable[[Any], None] | None = None
    on_exit: Callable[[Any], None] | None = None
    transitions: dict[str, str] = field(default_factory=dict)
    child: "Hfsm | None" = None

    def validate(self, state_names: set[str]) -> list[str]:
        errors: list[str] = []
        if not self.name:
            errors.append("state name must not be empty")
        if not isinstance(self.max_duration, (int, float)) or not math.isfinite(self.max_duration) or self.max_duration <= 0:
            errors.append(f"state {self.name!r}: max_duration must be a finite number > 0")
        if not callable(self.on_timeout) and self.on_timeout not in state_names:
            errors.append(f"state {self.name!r}: on_timeout target {self.on_timeout!r} does not exist")
        for event, target in self.transitions.items():
            if target not in state_names:
                errors.append(f"state {self.name!r}: transition {event!r} -> unknown state {target!r}")
        if self.on_tick is not None and self.child is not None:
            errors.append(f"state {self.name!r}: cannot set both on_tick and child")
        if self.child is not None:
            try:
                self.child.validate()
            except ValueError as exc:
                errors.append(f"state {self.name!r} child: {exc}")
        return errors


@dataclass
class StateLogEntry:
    seq: int
    state: str
    event: str
    detail: str
    elapsed_ms: float
    timestamp: float


class Hfsm:
    """Finite state machine; use ``run`` for a bounded execution loop."""

    def __init__(
        self,
        name: str,
        states: list[StateSpec] | dict[str, StateSpec],
        initial: str,
        *,
        clock: Clock = time.monotonic,
        max_log: int = 500,
    ):
        if isinstance(states, dict):
            states = list(states.values())
        self.name = name
        self.states: dict[str, StateSpec] = {state.name: state for state in states}
        if len(self.states) != len(states):
            raise ValueError(f"{name}: duplicate state names")
        self.initial = initial
        self.clock = clock
        self.max_log = max_log
        self.log: list[StateLogEntry] = []
        self.current: str | None = None
        self._state_entered_at = 0.0
        self._entered = False
        self._seq = 0
        self._hung_recoveries: dict[str, int] = {}
        self.finished = False
        self.validate()

    def validate(self) -> None:
        errors: list[str] = []
        if self.initial not in self.states:
            errors.append(f"initial state {self.initial!r} does not exist")
        for spec in self.states.values():
            errors.extend(spec.validate(set(self.states)))
        if errors:
            raise ValueError(f"HFSM {self.name!r} invalid: " + "; ".join(errors))

    # -- logging ---------------------------------------------------------
    def _record(self, state: str, event: str, detail: str = "", elapsed: float = 0.0) -> None:
        self._seq += 1
        self.log.append(
            StateLogEntry(self._seq, state, event, detail, round(elapsed * 1000.0, 2), self.clock())
        )
        if len(self.log) > self.max_log:
            del self.log[: len(self.log) - self.max_log]

    def stack(self) -> list[str]:
        """Current state path (parent -> nested child)."""
        path: list[str] = []
        node: Hfsm | None = self
        while node is not None and node.current is not None:
            path.append(node.current)
            spec = node.states[node.current]
            node = spec.child
        return path

    # -- transitions -----------------------------------------------------
    def _exit_current(self, ctx: Any) -> None:
        if self.current is None or not self._entered:
            return
        spec = self.states[self.current]
        if spec.child is not None:
            spec.child._exit_current(ctx)
        if spec.on_exit is not None:
            spec.on_exit(ctx)
        self._entered = False

    def _enter(self, state: str, ctx: Any) -> None:
        spec = self.states[state]
        self.current = state
        self._state_entered_at = self.clock()
        self._entered = True
        self.finished = False
        self._record(state, "enter")
        if spec.on_enter is not None:
            spec.on_enter(ctx)
        elif spec.child is not None:
            spec.child.reset()
            spec.child.current = spec.child.initial
            spec.child._entered = False

    def reset(self) -> None:
        self.current = None
        self._entered = False
        self.finished = False
        self._hung_recoveries.clear()
        for spec in self.states.values():
            if spec.child is not None:
                spec.child.reset()

    def transition(self, target: str, ctx: Any = None, *, event: str = "transition") -> None:
        if target not in self.states:
            raise KeyError(f"unknown state {target!r} in HFSM {self.name!r}")
        previous = self.current
        self._exit_current(ctx)
        self._record(previous or "", event, f"-> {target}", self.clock() - self._state_entered_at)
        self._enter(target, ctx)

    def finish(self, ctx: Any = None) -> None:
        if self.current is not None:
            self._exit_current(ctx)
            self._record(self.current, "finish")
        self.current = None
        self.finished = True

    def _recover(self, ctx: Any, reason: str, error: Exception | None = None) -> str:
        assert self.current is not None
        spec = self.states[self.current]
        elapsed = self.clock() - self._state_entered_at
        self._record(spec.name, reason, f"{elapsed:.3f}s" + (f" {error}" if error else ""), elapsed)
        try:
            setattr(ctx, "error", error)
        except Exception:
            pass
        if callable(spec.on_timeout):
            target = spec.on_timeout(ctx)
        else:
            target = spec.on_timeout
        if target is None:
            target = spec.name
        if target not in self.states:
            raise ValueError(f"state {spec.name!r} timeout recovery returned unknown target {target!r}")
        self._hung_recoveries[spec.name] = self._hung_recoveries.get(spec.name, 0) + 1
        self.transition(target, ctx, event="timeout" if reason == "timeout" else reason)
        return target

    # -- stepping --------------------------------------------------------
    def tick(self, ctx: Any, *, event: str | None = None) -> str | None:
        """Advance one state. Returns the next state name when a transition happened."""
        if self.finished:
            return None
        if self.current is None:
            self._enter(self.initial, ctx)
        spec = self.states[self.current]
        now = self.clock()
        if now - self._state_entered_at >= spec.max_duration:
            return self._recover(ctx, "timeout")
        if event is not None and event in spec.transitions:
            target = spec.transitions[event]
            self.transition(target, ctx, event=event)
            return target
        try:
            if spec.on_tick is not None:
                next_state = spec.on_tick(ctx)
            elif spec.child is not None:
                child = spec.child
                if not child._entered:
                    child._enter(child.initial, ctx)
                else:
                    child.tick(ctx)
                next_state = "done" if child.finished else None
                if next_state is not None and next_state in spec.transitions:
                    next_state = spec.transitions[next_state]
            else:
                next_state = None
        except Exception as exc:  # timeout recovery is the safe branch
            return self._recover(ctx, "exception", exc)
        if next_state is not None:
            if next_state not in self.states:
                raise KeyError(f"state {spec.name!r} returned unknown state {next_state!r}")
            if next_state != self.current:
                self.transition(next_state, ctx, event="auto")
            return next_state
        return None

    def run(
        self,
        ctx: Any,
        *,
        timeout_sec: float,
        stop_event: threading.Event | None = None,
        tick_sec: float = 0.0,
        max_ticks: int = 1_000_000,
        on_step: Callable[[str], None] | None = None,
    ) -> str:
        """Run until ``finish``, stop_event, outer deadline or max_ticks.

        Returns one of ``finished``, ``stopped``, ``deadline``, ``max_ticks``.
        ``timeout_sec`` is required so every call has a hard upper bound.
        """
        if not isinstance(timeout_sec, (int, float)) or timeout_sec <= 0 or not math.isfinite(timeout_sec):
            raise ValueError("timeout_sec must be a finite number > 0")
        deadline = self.clock() + timeout_sec
        ticks = 0
        while not self.finished and ticks < max_ticks:
            if stop_event is not None and stop_event.is_set():
                return "stopped"
            if self.clock() >= deadline:
                return "deadline"
            self.tick(ctx)
            ticks += 1
            if on_step is not None and self.current:
                on_step(self.current)
            if tick_sec > 0:
                remaining = deadline - self.clock()
                if remaining > 0:
                    if stop_event is not None:
                        stop_event.wait(min(tick_sec, remaining))
                    else:
                        time.sleep(min(tick_sec, remaining))
        if self.finished:
            return "finished"
        if ticks >= max_ticks:
            return "max_ticks"
        return "deadline"
