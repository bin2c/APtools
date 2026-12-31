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


def test_dimmed_on_foot_walk_icon_0144_confirms_walk_without_timeout():
    """Regression for 1798570366949-6 (xysg_928ybk0): post-combat walk icon ratio 0.0144..0.0147
    with exit=0.0 must confirm walk immediately instead of failing with dismount_not_confirmed."""
    controller, backend, _, _ = make_controller(FakeClock(), {"kind": "unknown"})
    snap = controller.current_snapshot()
    controller.current_snapshot = lambda: snap
    controller.vision.last_ratios = dict(fly=0.0026, exit=0.0, walk=0.0144, gmount=0.0413)
    result = controller.ensure_mode("walk")
    assert result.ok and result.attempts == 0 and result.state == "walk"
    assert not any(op[0] == "down" for op in backend.ops)


def test_character_independent_walk_confirmed_by_party_hud_even_when_attack_icon_zero():
    """ANY character (even with 0% white pixels in normal-attack icon) is recognized as walking
    when party HP bars are visible AND mount/flight HUD ('退出骑乘' / Space+Ctrl) is absent.
    Loading/blank frames (no party HUD) still stay unknown, and mounted frames still report mount."""
    from engine.automation.perception.combat_hud import CombatHud

    h, w = 720, 1280
    mv = MountVision()
    hud = CombatHud()
    slot1_hp = hud.rois["party_slots"][0]["hp"]

    # Case 1: Blank/menu frame (no party HUD, no attack icon) -> must stay 'unknown'
    blank = np.zeros((h, w, 3), dtype=np.uint8)
    assert mv.inspect(blank).state == "unknown"

    # Case 2: On-foot with ZERO white pixels in attack icon, but slot-1 white party HP bar visible -> 'walk'!
    on_foot = np.zeros((h, w, 3), dtype=np.uint8)
    x1, y1, x2, y2 = slot1_hp
    on_foot[int(y1 * h):int(y2 * h) + 1, int(x1 * w):int(x2 * w) + 1] = (240, 240, 240)
    snap_walk = mv.inspect(on_foot)
    assert snap_walk.state == "walk" and snap_walk.walk_confirmed is True

    # Case 3: Ground mount (party HP bar visible + '退出骑乘' exit_text + gmount icon) -> MUST still be 'mount'!
    mounted = on_foot.copy()
    ex = mv.rois.get("exit_text", [0.895, 0.588, 0.923, 0.616])
    gm = mv.rois.get("ground_mount_icon", [0.835, 0.86, 0.888, 0.965])
    # Fill ~6% of exit_text and ~4% of gmount with bright white
    mounted[int(ex[1] * h):int(ex[1] * h) + 4, int(ex[0] * w):int(ex[0] * w) + 12] = (245, 245, 245)
    mounted[int(gm[1] * h):int(gm[1] * h) + 10, int(gm[0] * w):int(gm[0] * w) + 16] = (245, 245, 245)
    snap_mount = mv.inspect(mounted)
    assert snap_mount.state == "mount" and snap_mount.walk_confirmed is False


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


def test_spiral_exit_pairs_confirmed_flight_even_with_false_walk_hint():
    clock = FakeClock()
    ctrl, backend, state, _ = make_controller(clock, {"kind":"fly"})
    real = ctrl.current_snapshot
    def false_walk():
        from dataclasses import replace
        return replace(real(), state="walk", walk_attack_icon=True, mounted_hint=False, flying_hint=False)
    ctrl.current_snapshot = false_walk
    assert ctrl.finish_escape_flight().ok
    assert state["kind"] == "walk"
    assert backend.ops.count(("down","T")) == 1


def test_spiral_exit_unknown_never_blindly_toggles():
    ctrl, backend, _, _ = make_controller(FakeClock(), {"kind":"unknown"})
    assert not ctrl.finish_escape_flight().ok
    assert ("down","T") not in backend.ops


def test_failed_spiral_dismount_does_not_advance_on_finish_or_timeout():
    from types import SimpleNamespace as NS
    from engine.automation.tasks.route_safety import RouteSafetyController
    from engine.automation.tasks.route_context import RouteContext
    for timeout in (False, True):
        task = NS(clock=lambda: 1., _release_motion=lambda: None, _emit=lambda *a, **kw: None,
                  v2=NS(_walk_verified_round=1),
                  mount_controller=NS(finish_escape_flight=lambda: NS(ok=False,reason="unknown")))
        ctrl = RouteSafetyController(task)
        ctrl._fly_escape_stages = {"dismount_after":True}
        ctx = RouteContext(prepared_segment_key=(1, 10))
        ctx.escape_done_at = 0
        assert (ctrl.strafe_timeout(ctx) if timeout else ctrl.strafe_tick(ctx)) == "escape_teleport"
        assert ctx.teleport_to_start and ctx.prepared_segment_key is None
        assert task.v2._walk_verified_round is None


def test_walk_to_fly_always_double_jumps_space_after_t_even_with_bright_sky():
    """Regression for 菜鸡 boss-ui-1798581860883: starting from walk, tapping T once must NEVER
    short-circuit as 'fly' on a flickering bright-sky fly_box without real Space+Ctrl keycaps;
    MountController must always execute double-jump Space takeoff after T (default T mount)."""
    clock = FakeClock()
    state = {"kind": "walk", "space_taps": 0}
    hub = StateFrameHub(clock, state)
    backend = FakeBackend()

    def on_key(name: str) -> None:
        if name == "T" and state["kind"] == "walk":
            # Simulate bright sky triggering fly_box immediately after pressing T (no Space+Ctrl keycaps!)
            state["kind"] = "fly"
        elif name == "SPACE":
            state["space_taps"] += 1

    backend.key_callback = on_key
    mc = MountController(hub, backend, clock=clock, sleep=clock.sleep)
    res = mc.ensure_mode("fly")
    assert res.ok and res.state == "fly"
    assert ("down", "T") in backend.ops
    assert state["space_taps"] >= 2, f"Expected double-jump Space takeoff after T, got {state['space_taps']}"


def test_bright_fog_and_pale_grass_on_foot_still_confirms_walk():
    """Regression for shiny_restart_unsafe_or_exhausted_103942.jpg:
    Standing on foot in bright pale lavender grass/fog pushes fly_ratio ≈ 0.50 (>0.25) and
    walk_ratio ≈ 0.42 (>0.15), while exit_ratio == 0.0 and party HP bars [1,2,3] are visible
    with no Space+Ctrl flight keycaps. MountVision must confirm state='walk' immediately."""
    from engine.automation.perception.combat_hud import CombatHud

    h, w = 720, 1280
    mv = MountVision()
    hud = CombatHud()
    frame = np.full((h, w, 3), (75, 90, 80), dtype=np.uint8)
    # Bright pale mist behind FLY_HINT_ROI (fly_ratio > 0.45) and bright lavender grass behind WALK_ICON_ROI (> 0.40)
    fill_roi_fraction(frame, FLY_HINT_ROI, 0.55, (230, 225, 220))
    fill_roi_fraction(frame, WALK_ICON_ROI, 0.45, (228, 222, 220))
    # Live party HP bar on slot 1 (overworld HUD active)
    x1, y1, x2, y2 = hud.rois["party_slots"][0]["hp"]
    frame[int(y1 * h):int(y2 * h) + 1, int(x1 * w):int(x2 * w) + 1] = (240, 240, 240)
    snap = mv.inspect(frame)
    assert mv.last_ratios["fly"] >= 0.40
    assert mv.last_ratios["exit"] < 0.015
    assert snap.state == "walk" and snap.walk_confirmed is True


def test_ensure_flying_mount_switches_wheel_when_ground_mount_cannot_fly():
    """When current mount is a ground mount (Space x2 stays in 'mount'), ensure_flying_mount
    opens the T wheel, switches to the flying mount slot, and takes off cleanly."""
    clock = FakeClock()
    state = {"kind": "walk", "equipped": "ground", "space_taps": 0}
    hub = StateFrameHub(clock, state)
    wheel_moves: list[tuple[int, int]] = []
    t_held = [False]

    def _on_down(k: str):
        if k == "T":
            t_held[0] = True
        elif k == "SPACE" and state["kind"] == "mount" and state["equipped"] == "fly_mount":
            state["space_taps"] += 1
            if state["space_taps"] >= 2:
                state["kind"] = "fly"
                state["space_taps"] = 0

    def _on_up(k: str):
        if k == "T":
            if t_held[0] and wheel_moves:
                if wheel_moves[-1][1] < 0:
                    state["equipped"] = "fly_mount"
                wheel_moves.clear()
            else:
                state["kind"] = "mount" if state["kind"] == "walk" else "walk"
            t_held[0] = False

    class _WheelBackend(FakeBackend):
        def _release_key_raw(self, name):
            super()._release_key_raw(name)
            _on_up(name)

        def _key_up_raw(self, name, vk):
            super()._key_up_raw(name, vk)
            _on_up(name)

    backend = _WheelBackend()
    backend.key_callback = _on_down
    backend.move_rel = lambda dx, dy=0: wheel_moves.append((dx, dy)) if t_held[0] else None
    backend.normalized_point = None
    mc = MountController(hub, backend, clock=clock, sleep=clock.sleep,
                         nav_config={"mount": {"state_timeout_sec": 0.4, "ascend_hold_sec": 0.1,
                                               "settle_sec": 0.05, "rois": MountVision().rois, "thresholds": MountVision().th}})
    res = mc.ensure_flying_mount(policy="auto_wheel", preferred_slot="up")
    assert res.ok and res.state == "fly" and res.reason == "wheel:up"
    assert state["equipped"] == "fly_mount" and state["kind"] == "fly"
