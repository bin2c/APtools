from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from engine.automation.backends.capture_hub import Frame
from engine.automation.backends.input_backend import InputBackend, InputBackendError


class FakeBackend(InputBackend):
    def __init__(self, fail_down: set[str] | None = None):
        super().__init__(tap_hold=0.0)
        self.ops: list[tuple] = []
        self.fail_down = fail_down or set()
        self.down_now: set[str] = set()
        self.buttons_down: set[str] = set()
        self.click_norm_callback = None
        self.key_callback = None
        self.key_up_callback = None

    def _key_down_raw(self, name, vk):
        if name in self.fail_down:
            self.ops.append(("down_fail", name))
            raise InputBackendError(f"down fail {name}")
        self.ops.append(("down", name))
        self.down_now.add(name)
        if self.key_callback is not None:
            self.key_callback(name)

    def _key_up_raw(self, name, vk):
        self.ops.append(("up", name))
        self.down_now.discard(name)
        if self.key_up_callback is not None:
            self.key_up_callback(name)

    def _mouse_button_raw(self, button, down):
        self.ops.append(("mouse", button, down))
        (self.buttons_down.add if down else self.buttons_down.discard)(button)

    def _mouse_move_rel_raw(self, dx, dy):
        self.ops.append(("move_rel", dx, dy))

    def _mouse_move_abs_raw(self, x, y):
        self.ops.append(("move_abs", x, y))

    def _click_norm_raw(self, x, y, button, hold):
        self.ops.append(("click_norm", round(x, 4), round(y, 4), button))
        if self.click_norm_callback is not None:
            self.click_norm_callback(x, y, button, hold)
        self._mouse_button_raw(button, True)
        self.keyguard.record_button(button)
        self._mouse_button_raw(button, False)
        self.keyguard.release_button(button)

    def _release_key_raw(self, name):
        self.ops.append(("up", name))
        self.down_now.discard(name)

    def _release_button_raw(self, button):
        self.ops.append(("mouse", button, False))
        self.buttons_down.discard(button)


class StubHub:
    """Frame source that generates a fresh frame each time a consumer waits for one."""

    def __init__(self, clock, image: np.ndarray | None = None, *, blackbox: bool = False):
        self.clock = clock
        # Non-loading neutral game frame by default (black frames mean loading to CombatHud).
        self.image = image if image is not None else np.full((360, 640, 3), (78, 96, 80), dtype=np.uint8)
        self._seq = 0
        self._latest: Frame | None = None
        self.dumps: list[tuple] = []

    def _next(self) -> Frame:
        self._seq += 1
        self._latest = Frame(self._seq, self.clock(), 1000.0 + self.clock(), self.image.copy(), source="stub")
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

    def latest_jpeg(self, **kwargs):
        return None

    def trigger_blackbox(self, reason, extra=None):
        self.dumps.append((reason, extra or {}))
        return None


@dataclass
class Fix:
    x: float
    y: float
    heading: float | None = 0.0
    region: str = "xysg"
    score: float = 0.9
    confidence: float = 0.9


class FakeLocator:
    def __init__(self, provider):
        self.provider = provider
        self.calls = 0

    def locate(self, frame, ts=None):
        self.calls += 1
        return self.provider(self.calls, ts)
