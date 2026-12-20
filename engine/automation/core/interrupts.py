"""Preemptive interrupt scheduler.

Priority order (highest first):
``EMERGENCY_STOP > SHINY_FOUND > DEATH_OR_DISCONNECT > MAIN_TASK``.

Requests are delivered to subscribers synchronously in ``request`` so the
emergency listener can release every pressed key immediately, even when the
task loop is busy.  Task loops additionally poll ``peek``/``consume`` between
steps; a request stays pending until consumed or cleared.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
import itertools
import threading
import time
from typing import Any, Callable


class InterruptPriority(IntEnum):
    MAIN_TASK = 0
    DEATH_OR_DISCONNECT = 10
    SHINY_FOUND = 20
    EMERGENCY_STOP = 30


PRIORITY_ORDER = (
    InterruptPriority.EMERGENCY_STOP,
    InterruptPriority.SHINY_FOUND,
    InterruptPriority.DEATH_OR_DISCONNECT,
    InterruptPriority.MAIN_TASK,
)


@dataclass(frozen=True)
class InterruptRequest:
    priority: InterruptPriority
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    seq: int = 0


class InterruptManager:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._pending: list[InterruptRequest] = []
        self._listeners: dict[InterruptPriority, list[Callable[[InterruptRequest], None]]] = {}
        self._seq = itertools.count(1)
        self.history: list[InterruptRequest] = []
        self._hold_event = threading.Event()

    def add_listener(self, priority: InterruptPriority, callback: Callable[[InterruptRequest], None]) -> None:
        with self._lock:
            self._listeners.setdefault(priority, []).append(callback)

    def request(self, priority: InterruptPriority, name: str, payload: dict[str, Any] | None = None) -> InterruptRequest:
        request = InterruptRequest(
            priority=InterruptPriority(priority),
            name=name,
            payload=dict(payload or {}),
            created_at=self.clock(),
            seq=next(self._seq),
        )
        with self._lock:
            self._pending.append(request)
            self.history.append(request)
            if len(self.history) > 500:
                del self.history[: len(self.history) - 500]
            listeners = list(self._listeners.get(request.priority, ()))
            if request.priority >= InterruptPriority.SHINY_FOUND:
                self._hold_event.set()
            self._cond.notify_all()
        for callback in listeners:
            try:
                callback(request)
            except Exception:
                # A faulty listener must never block emergency delivery to others.
                continue
        return request

    def peek(self, min_priority: InterruptPriority = InterruptPriority.MAIN_TASK) -> InterruptRequest | None:
        with self._lock:
            candidates = [r for r in self._pending if r.priority >= min_priority]
            if not candidates:
                return None
            return max(candidates, key=lambda r: (int(r.priority), -r.seq))

    def consume(self, min_priority: InterruptPriority = InterruptPriority.MAIN_TASK) -> InterruptRequest | None:
        """Remove and return the highest-priority pending request."""
        with self._lock:
            request = self.peek(min_priority)
            if request is not None:
                self._pending.remove(request)
                if not any(r.priority >= InterruptPriority.SHINY_FOUND for r in self._pending):
                    self._hold_event.clear()
            return request

    def clear(self, priority: InterruptPriority | None = None, name: str | None = None) -> int:
        with self._lock:
            before = len(self._pending)
            self._pending = [
                r
                for r in self._pending
                if not (
                    (priority is None or r.priority == priority)
                    and (name is None or r.name == name)
                )
            ]
            removed = before - len(self._pending)
            if not any(r.priority >= InterruptPriority.SHINY_FOUND for r in self._pending):
                self._hold_event.clear()
            self._cond.notify_all()
            return removed

    def pending(self) -> list[InterruptRequest]:
        with self._lock:
            return sorted(self._pending, key=lambda r: (int(r.priority), -r.seq), reverse=True)

    def wait(self, timeout: float, min_priority: InterruptPriority = InterruptPriority.MAIN_TASK) -> InterruptRequest | None:
        deadline = self.clock() + max(0.0, timeout)
        with self._lock:
            while True:
                request = self.peek(min_priority)
                if request is not None:
                    return request
                remaining = deadline - self.clock()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)

    def triggering_now(self) -> InterruptRequest | None:
        """Return the pending request that should preempt the main task now.

        ``MAIN_TASK`` requests are ordinary commands and do not preempt by themselves.
        """
        with self._lock:
            candidates = [r for r in self._pending if r.priority > InterruptPriority.MAIN_TASK]
            if not candidates:
                return None
            return max(candidates, key=lambda r: (int(r.priority), -r.seq))
