from __future__ import annotations

import numpy as np

from engine.automation.backends.capture_hub import Frame
from engine.automation.core.interrupts import InterruptManager, InterruptPriority
from engine.automation.core.mount_controller import MountController
from engine.automation.perception.encounter_vision import EncounterVision
from engine.automation.perception.mount_vision import MountVision
from engine.automation.tests.conftest import FakeClock
from engine.automation.tests.helpers import FakeBackend

W, H = 640, 360
WHITE_BGR = (250, 250, 250)
FLY_HINT_ROI = (0.87, 0.55, 0.985, 0.585)
EXIT_TEXT_ROI = (0.895, 0.588, 0.923, 0.616)
WALK_ICON_ROI = (0.725, 0.86, 0.78, 0.965)
GROUND_ICON_ROI = (0.835, 0.86, 0.888, 0.965)


def fill_roi(frame: np.ndarray, roi, color) -> None:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = int(round(roi[0] * w)), int(round(roi[1] * h)), int(round(roi[2] * w)), int(round(roi[3] * h))
    frame[y1:y2, x1:x2] = color


def fill_roi_fraction(frame: np.ndarray, roi, fraction: float, color) -> None:
    """Fill a partial band of the ROI so synthetic white ratios stay inside real-HUD thresholds."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = int(round(roi[0] * w)), int(round(roi[1] * h)), int(round(roi[2] * w)), int(round(roi[3] * h))
    frame[y1:y2, x1:x1 + max(1, int((x2 - x1) * fraction))] = color


def make_mount_frame(kind: str) -> np.ndarray:
    frame = np.full((H, W, 3), (78, 96, 80), dtype=np.uint8)
    if kind == "mount":
        fill_roi_fraction(frame, EXIT_TEXT_ROI, 0.08, WHITE_BGR)
        fill_roi_fraction(frame, GROUND_ICON_ROI, 0.08, WHITE_BGR)
    elif kind == "fly":
        fill_roi_fraction(frame, FLY_HINT_ROI, 0.10, WHITE_BGR)
        fill_roi_fraction(frame, EXIT_TEXT_ROI, 0.08, WHITE_BGR)
    elif kind == "walk":
        fill_roi_fraction(frame, WALK_ICON_ROI, 0.10, WHITE_BGR)
    elif kind == "combat_grounded":
        fill_roi_fraction(frame, WALK_ICON_ROI, 0.10, WHITE_BGR)
        fill_roi(frame, (0.335, 0.055, 0.665, 0.094), (35, 40, 235))
        fill_roi(frame, (0.335, 0.096, 0.665, 0.110), (245, 245, 245))
    return frame


def _draw_lock_star(frame: np.ndarray, cx_norm: float = 0.50, cy_norm: float = 0.45) -> None:
    """Draw a synthetic white 4-point lock-on star surrounded by a red glow halo."""
    h, w = frame.shape[:2]
    cx, cy = int(round(cx_norm * w)), int(round(cy_norm * h))
    sy, sx = h / 540.0, w / 960.0
    yy, xx = np.ogrid[:h, :w]
    dx = (xx - cx) / max(1e-6, sx)
    dy = (yy - cy) / max(1e-6, sy)
    r2 = dx * dx + dy * dy
    # Red halo around the white core (radius ~3..7 in 960x540 space)
    halo = (r2 >= 6.0) & (r2 <= 52.0)
    frame[halo] = (45, 45, 225)
    # 4 white rays extending out to ~5px in 960x540 space
    rays = ((np.abs(dx) <= 1.2) & (np.abs(dy) <= 5.5)) | ((np.abs(dy) <= 1.2) & (np.abs(dx) <= 5.5))
    frame[rays] = (235, 240, 255)
    # Bright white core
    core = r2 <= 8.0
    frame[core] = (245, 248, 255)


def make_encounter_frame(*, lock: bool = False, skip: bool = False) -> np.ndarray:
    frame = np.full((H, W, 3), (78, 96, 80), dtype=np.uint8)
    if lock:
        _draw_lock_star(frame)
    if skip:
        fill_roi(frame, (0.80, 0.84, 0.97, 0.94), WHITE_BGR)  # white skip prompt in skip ROI
    return frame


class StateFrameHub:
    def __init__(self, clock: FakeClock, state: dict):
        self.clock = clock
        self.state = state
        self._seq = 0
        self._latest: Frame | None = None

    def _next(self) -> Frame:
        self._seq += 1
        image = make_mount_frame(self.state["kind"])
        self._latest = Frame(self._seq, self.clock(), self.clock(), image, source="stub")
        return self._latest

    def latest(self):
        return self._latest

    @property
    def last_seq(self) -> int:
        return self._seq

    def wait_next(self, after_seq: int, timeout: float = 0.0):
        if self._latest is None or self._latest.seq <= after_seq:
            return self._next()
        return self._latest


def test_mount_vision_detects_states_and_combat_cross_check():
    vision = MountVision()
    walk = vision.detect(make_mount_frame("walk"))
    assert walk.state == "walk" and walk.walk_attack_icon and not walk.mounted_hint and not walk.boss_hp
    mount = vision.detect(make_mount_frame("mount"))
    assert mount.state == "mount" and mount.mounted_hint and not mount.walk_attack_icon
    fly = vision.detect(make_mount_frame("fly"))
    assert fly.state == "fly" and fly.flying_hint
    combat = vision.detect(make_mount_frame("combat_grounded"))
    assert combat.state == "combat_grounded"
    assert combat.walk_attack_icon and combat.boss_hp and not combat.mounted_hint and not combat.flying_hint
    assert MountVision.walk_confirmed(combat) is True
    assert MountVision.walk_confirmed(MountVision().detect(make_mount_frame("mount"))) is False
    # Bright sky/UI in FLY_HINT_ROI while walking must not false-positive as flying.
    bright_walk = make_mount_frame("walk")
    fill_roi_fraction(bright_walk, FLY_HINT_ROI, 0.10, WHITE_BGR)
    assert vision.detect(bright_walk).state == "walk"


def test_encounter_vision_detects_lock_marker_and_skip_button():
    vision = EncounterVision()
    clean = vision.detect(make_encounter_frame())
    assert not clean.lock_marker and not clean.skip_button and not clean.cutscene
    locked = vision.detect(make_encounter_frame(lock=True))
    assert locked.lock_marker and not locked.skip_button
    cutscene = vision.detect(make_encounter_frame(skip=True))
    assert cutscene.skip_button and cutscene.cutscene and not cutscene.lock_marker
    both = vision.detect(make_encounter_frame(lock=True, skip=True))
    assert both.lock_marker and both.skip_button
    # Plain red regions (e.g. red hair/outfit/flowers in screen center) must NOT false-positive as locked.
    red_hair = make_encounter_frame()
    fill_roi(red_hair, (0.44, 0.40, 0.56, 0.60), (30, 30, 240))
    assert not vision.detect(red_hair).lock_marker


def make_controller(clock: FakeClock, state: dict, **kwargs):
    hub = StateFrameHub(clock, state)
    backend = FakeBackend()

    def on_key(name: str) -> None:
        kind = state["kind"]
        if name == "T":
            if kind == "walk":
                state["kind"] = "mount"
            elif kind in ("mount", "fly"):
                state["kind"] = "walk"
            # combat_grounded / unknown deliberately ignore T to test bounded retries.
        elif name == "SPACE" and kind in ("walk", "mount"):
            state["space_taps"] = state.get("space_taps", 0) + 1
            if state["space_taps"] >= 2:
                state["kind"] = "fly"
                state["space_taps"] = 0
        elif name == "CTRL" and kind == "fly":
            state["kind"] = "mount"

    backend.key_callback = on_key
    interrupts = kwargs.pop("interrupts", None) or InterruptManager(clock=clock)
    controller = MountController(hub, backend, interrupts=interrupts, clock=clock, sleep=clock.sleep, **kwargs)
    return controller, backend, state, interrupts


def test_unknown_never_blindly_gains_height():
    ctrl, backend, _, _ = make_controller(FakeClock(), {"kind": "unknown"})
    assert not ctrl.ensure_mode("fly").ok
    assert ("down", "SPACE") not in backend.ops


def test_flight_keycaps_need_both_badges_and_contrast():
    image = np.zeros((540, 960, 3), dtype=np.uint8)
    image[302:312, 897:922] = 255
    assert not MountVision._flight_keycaps(image)
    image[320:330, 906:925] = 255
    assert MountVision._flight_keycaps(image)
    image[313:319, 897:929] = 255
    assert not MountVision._flight_keycaps(image)


def test_bright_airborne_start_does_not_toggle_mount():
    controller, backend, _, _ = make_controller(FakeClock(), {"kind": "unknown"})
    snap = controller.current_snapshot()
    controller.current_snapshot = lambda: snap
    controller.vision.last_ratios = dict(fly=.3553, exit=.3045, walk=0, gmount=.047)
    result = controller.ensure_mode("fly")
    assert result.ok and result.attempts == 0
    assert not any(op[0] == "down" for op in backend.ops)


def test_mount_controller_normal_mount_walk_and_fly_transitions():
    clock = FakeClock()
    state = {"kind": "walk"}
    controller, backend, state, _ = make_controller(clock, state)
    result = controller.ensure_mode("mount")
    assert result.ok and result.mode == "mount" and result.attempts == 1 and state["kind"] == "mount"
    result = controller.ensure_mode("walk")
    assert result.ok and result.mode == "walk" and result.attempts == 1 and state["kind"] == "walk"
    # walk -> fly uses double-jump Space directly in a single attempt.
    result = controller.ensure_mode("fly")
    assert result.ok and result.mode == "fly" and state["kind"] == "fly"
    assert result.attempts >= 1
    assert ("down", "T") in backend.ops and ("down", "SPACE") in backend.ops
    assert backend.keyguard.empty
    # mount target from flying descends with the descend key.
    result = controller.ensure_mode("mount")
    assert result.ok and state["kind"] == "mount"
    assert ("down", "CTRL") in backend.ops
    assert ("down", "T") in backend.ops and ("up", "T") in backend.ops


def test_mount_controller_walk_combat_hidden_hud_cross_check_never_presses_t():
    clock = FakeClock()
    state = {"kind": "combat_grounded"}
    controller, backend, state, _ = make_controller(clock, state)
    result = controller.ensure_mode("walk")
    assert result.ok and result.reason == "already" and result.attempts == 0
    assert result.state == "combat_grounded"
    assert not any(op[0] == "down" and op[1] == "T" for op in backend.ops)
    assert backend.keyguard.empty


def test_mount_controller_retries_are_bounded_and_release_keys():
    clock = FakeClock()
    state = {"kind": "unknown"}
    controller, backend, state, _ = make_controller(clock, state)
    result = controller.ensure_mode("walk")
    assert not result.ok and result.mode == "walk" and result.attempts == 3
    assert result.reason in ("timeout", "deadline")
    assert sum(1 for op in backend.ops if op == ("down", "T")) == 0
    assert backend.keyguard.empty
    assert clock.now - 1000.0 < 60.0


def test_mount_controller_emergency_interrupt_releases_held_keys():
    clock = FakeClock()
    state = {"kind": "walk"}
    interrupts = InterruptManager(clock=clock)
    controller, backend, state, interrupts = make_controller(clock, state, interrupts=interrupts)
    # Hold a movement key to verify emergency stop releases everything, then request abort mid-flow.
    backend.key_down("W")

    def after_first_t(_name: str) -> None:
        interrupts.request(InterruptPriority.EMERGENCY_STOP, "测试急停")

    backend.key_up_callback = None
    # Hook T key press to fire emergency stop from inside the controller flow.
    original_callback = backend.key_callback

    def on_key(name: str) -> None:
        original_callback(name)
        if name == "T":
            after_first_t(name)

    backend.key_callback = on_key
    result = controller.ensure_mode("mount")
    assert not result.ok and result.reason == "emergency_stop"
    assert backend.keyguard.empty and not backend.down_now
    assert ("up", "W") in backend.ops
    assert sum(1 for op in backend.ops if op == ("down", "T")) == 1
