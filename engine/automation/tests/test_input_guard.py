from __future__ import annotations

import time

import pytest

from engine.automation.backends.input_backend import InputBackend, KeyGuard, InputBackendError


class FakeBackend(InputBackend):
    def __init__(self, fail_down: set[str] | None = None, fail_up: set[str] | None = None):
        super().__init__(tap_hold=0.0)
        self.ops: list[tuple] = []
        self.fail_down = fail_down or set()
        self.fail_up = fail_up or set()

    def _key_down_raw(self, name, vk):
        self.ops.append(("down", name))
        if name in self.fail_down:
            raise InputBackendError(f"down fail {name}")

    def _key_up_raw(self, name, vk):
        self.ops.append(("up", name))
        if name in self.fail_up:
            raise InputBackendError(f"up fail {name}")

    def _mouse_button_raw(self, button, down):
        self.ops.append(("mouse", button, down))

    def _mouse_move_rel_raw(self, dx, dy):
        self.ops.append(("move_rel", dx, dy))

    def _mouse_move_abs_raw(self, x, y):
        self.ops.append(("move_abs", x, y))

    def _release_key_raw(self, name):
        self.ops.append(("up", name))

    def _release_button_raw(self, button):
        self.ops.append(("mouse", button, False))


def test_keyguard_release_all_continues_after_errors():
    released = []

    def release_key(name):
        released.append(name)
        if name == "A":
            raise RuntimeError("release failed")

    guard = KeyGuard(release_key, lambda b: released.append("mouse:" + b))
    guard.record_key("W")
    guard.record_key("A")
    guard.record_button("left")
    assert guard.release_all() == 2  # W and mouse released; A raised
    assert released == ["mouse:left", "A", "W"]
    assert guard.empty
    assert len(guard.release_errors) == 1


def test_exception_releases_every_held_key_and_button():
    backend = FakeBackend(fail_down={"E"})
    backend.key_down("W")
    backend.mouse_down("left")
    with pytest.raises(InputBackendError):
        backend.key_down("E")
    assert backend.keyguard.empty
    assert ("up", "W") in backend.ops
    assert ("mouse", "left", False) in backend.ops


def test_tap_releases_on_interrupted_sleep(monkeypatch):
    backend = FakeBackend()
    backend.tap_hold = 0.1
    backend.key_down("W")

    def interrupted(_seconds):
        raise KeyboardInterrupt()

    monkeypatch.setattr(time, "sleep", interrupted)
    with pytest.raises(KeyboardInterrupt):
        backend.tap_key("SPACE")
    assert backend.keyguard.empty
    assert ("up", "SPACE") in backend.ops
    assert ("up", "W") in backend.ops


def test_click_and_move_release_and_emergency_stop():
    backend = FakeBackend()
    backend.key_down("W")
    backend.move_rel(25, -5)
    backend.click("right", hold=0.0)
    assert ("move_rel", 25, -5) in backend.ops
    assert ("mouse", "right", True) in backend.ops and ("mouse", "right", False) in backend.ops
    assert backend.keyguard.pressed_keys == ("W",)
    released = backend.emergency_stop()
    assert released == 1 and backend.keyguard.empty
    backend.close()
    with pytest.raises(InputBackendError):
        backend.key_down("W")


def test_duplicate_key_down_is_not_resent():
    backend = FakeBackend()
    backend.key_down("W")
    backend.key_down("W")
    assert backend.ops.count(("down", "W")) == 1
    backend.emergency_stop()
    assert backend.ops.count(("up", "W")) == 1


def test_foreground_os_builds_keyboard_and_mouse_inputs():
    from engine.automation.backends.input_backend import ForegroundInputBackend

    backend = ForegroundInputBackend({"W": 0x57})
    osx = backend._bind()
    ki = osx.INPUT(1, osx._INPUTUNION(ki=osx.KEYBDINPUT(0, 0x11, 0x0008, 0, 0)))
    mi = osx.INPUT(0, osx._INPUTUNION(mi=osx.MOUSEINPUT(10, 0, 0, 0x0001, 0, 0)))
    assert ki.type == 1 and mi.type == 0
