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


def test_dual_monitor_cursor_cage_recenters_before_click_and_chunks_large_turns(monkeypatch):
    from types import SimpleNamespace
    from engine.automation.backends.input_backend import ForegroundInputBackend

    monkeypatch.setattr(time, "sleep", lambda _: None)
    cursor = [2900, 500]  # escaped onto secondary monitor (game is 0..2560 x 0..1440)
    recentered = []
    sent_moves = []

    class FakePt:
        def __init__(self, x=0, y=0):
            self.x = x
            self.y = y

    class FakeUser32:
        def GetCursorPos(self, ptr):
            ptr.x, ptr.y = cursor[0], cursor[1]
            return 1
        def SetCursorPos(self, x, y):
            cursor[0], cursor[1] = x, y
            recentered.append((x, y))
            return 1
        def WindowFromPoint(self, pt):
            return 777 if (0 <= pt.x < 2560 and 0 <= pt.y < 1440) else 999
        def GetAncestor(self, h, _):
            return h

    fake_os = SimpleNamespace(
        ct=SimpleNamespace(byref=lambda p: p),
        wt=SimpleNamespace(POINT=FakePt),
        user32=FakeUser32(),
        client_geometry=lambda _hwnd: (0, 0, 2560, 1440),
    )

    backend = ForegroundInputBackend({"W": 0x57})
    backend._target_hwnd = 777
    backend._os = fake_os
    backend.set_foreground_provider(lambda: 777)
    backend._mouse_event = lambda flags, dx=0, dy=0, data=0: (
        sent_moves.append((flags, dx, dy)),
        cursor.__setitem__(0, cursor[0] + dx) if flags == 0x0001 else None,
    )

    # 1) Clicking middle while cursor sits on Monitor 2 must recenter to game center FIRST!
    backend.click("middle", hold=0.0)
    assert recentered[0] == (1280, 720)
    assert cursor == [1280, 720]

    # 2) Large shiny sweep turn (+1166) must chunk into <=120px steps and sum exactly to 1166!
    sent_moves.clear()
    backend.move_rel(1166, 0)
    rel_dxs = [dx for flags, dx, _ in sent_moves if flags == 0x0001]
    assert len(rel_dxs) >= 10
    assert all(abs(d) <= 120 for d in rel_dxs)
    assert sum(rel_dxs) == 1166
    # Cursor stayed safely inside primary monitor (never crossed 2560 onto Monitor 2)
    assert 0 <= cursor[0] < 2560
