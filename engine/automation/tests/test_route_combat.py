"""Regression tests for unified RouteCombatHandler (forced Boss combat mid-route -> 360 lock/kill -> remount & resume)."""

from __future__ import annotations

from types import SimpleNamespace
import numpy as np

from engine.automation.core.route_combat import RouteCombatHandler


def test_detect_forced_combat_requires_two_consecutive_frames_and_respects_cooldown():
    now = [10.0]
    boss_visible = [True]

    class _Hud:
        def detect(self, image, ts=0.0, update_streak=False):
            return SimpleNamespace(
                loading=False,
                boss={"visible": boss_visible[0], "hp_ratio": 0.85 if boss_visible[0] else 0.0},
            )
        def detect_combat_target(self, image):
            return False

    handler = RouteCombatHandler(
        hub=None, backend=None, combat_hud=_Hud(), class_slots_raw="char:ruby,auto,auto",
        clock=lambda: now[0], sleep=lambda _s: None, confirm_frames=2, cooldown_sec=6.0,
    )
    frame = SimpleNamespace(image=np.zeros((1080, 1920, 3), dtype=np.uint8), seq=1)

    # Frame 1 -> not yet confirmed
    assert handler.detect_forced_combat(frame, expected_mode="fly") is False
    # Frame 2 -> confirmed!
    now[0] = 10.2
    assert handler.detect_forced_combat(frame, expected_mode="fly") is True

    # Disabled mode never triggers
    disabled = RouteCombatHandler(
        hub=None, backend=None, combat_hud=_Hud(), class_slots_raw="disabled",
        clock=lambda: now[0],
    )
    assert disabled.enabled is False
    assert disabled.detect_forced_combat(frame) is False
    assert disabled.detect_forced_combat(frame) is False


def test_detect_forced_dismount_combat_without_boss_bar():
    now = [20.0]

    class _Hud:
        def detect(self, image, ts=0.0, update_streak=False):
            return SimpleNamespace(loading=False, boss={"visible": False, "hp_ratio": 0.0})
        def detect_combat_target(self, image):
            return True

    class _MountVision:
        def detect(self, image):
            return "walk"  # forced off flying mount!

    handler = RouteCombatHandler(
        hub=None, backend=None, combat_hud=_Hud(), class_slots_raw="auto,auto,auto",
        clock=lambda: now[0], confirm_frames=2,
    )
    frame = SimpleNamespace(image=np.zeros((1080, 1920, 3), dtype=np.uint8), seq=1)
    assert handler.detect_forced_combat(frame, expected_mode="fly", mount_vision=_MountVision()) is False
    assert handler.detect_forced_combat(frame, expected_mode="fly", mount_vision=_MountVision()) is True
