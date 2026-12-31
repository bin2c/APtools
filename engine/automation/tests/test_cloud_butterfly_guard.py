from types import SimpleNamespace as NS
from unittest.mock import MagicMock
import time

import pytest
from engine.automation.backends.cloud_player import CloudInput, InputBackendError
from engine.automation.tasks.shiny_modes import ShinyModeController


def controller():
    task = MagicMock()
    task.shiny_cfg = {}
    task.route.id = "xysg_butterfly_shiny"
    task.clock.return_value = 0
    task.mode = "clear"
    task.navigator.rounds_completed = 0
    task.interrupts.triggering_now.return_value = None
    task._scan_star_frame.return_value = False
    task.encounter.detect_lock_marker.return_value = (True, 1)
    task.locator.locate.return_value = NS(x=2305, y=3832)
    task._latest_frame.return_value = NS(image=object())
    task.encounter.locate_lock_marker.return_value = (True, 1, (.48, .45))
    ctrl = ShinyModeController(task)
    ctx = NS(pose=NS(x=2305, y=3832))
    ctrl._start_clear_site(ctx, NS(index=7, mode="walk", scan_dirs=1))
    ctrl.phase = "clear_pre_fight_check"
    return ctrl, task, ctx


def test_reject_peripheral_lock_at_butterfly_48():
    ctrl, task, ctx = controller()
    task.encounter.locate_lock_marker.return_value = (True, 1, (.86, .4))
    assert ctrl._clear_tick(ctx, 1) == "done"
    task.backend.key_down.assert_not_called()
    task.mob_combat.begin_encounter.assert_not_called()
    task.backend.click.assert_called_once()


def test_no_forward_chase_and_releases_on_drift():
    ctrl, task, ctx = controller()
    ctrl._clear_tick(ctx, 1)
    task.backend.key_down.assert_not_called()
    task.mob_combat.begin_encounter.assert_called_once()
    task.locator.locate.return_value = NS(x=2350, y=3832)
    assert ctrl._clear_tick(ctx, 2) == "done"
    task.backend.keyguard.release_all.assert_called_once()
    task.mob_combat.tick.assert_not_called()


def test_uncertain_fix_does_not_attack():
    ctrl, task, ctx = controller()
    task.locator.locate.return_value = None
    assert ctrl._clear_tick(ctx, 1) == "done"
    task.mob_combat.begin_encounter.assert_not_called()


def test_stale_cloud_rejects_down_but_can_release():
    ch = MagicMock(size=(1920,1080), rect=None, css=(960,540), last_frame=time.monotonic(), dead=False)
    keys = CloudInput(ch, {"W":87})
    keys.key_down("W")
    ch.last_frame = 0
    keys.emergency_stop()
    assert [c.args[1]["type"] for c in ch.call.call_args_list] == ["rawKeyDown","keyUp"]
    with pytest.raises(InputBackendError):
        keys.key_down("W")


def test_cdp_click_uses_viewport_not_desktop_pixels():
    ch = MagicMock(size=(1920,1080), rect=None, css=(960,540), last_frame=time.monotonic(), dead=False)
    ch.layout.point.return_value = 1440, 540
    keys = CloudInput(ch, {"W":87})
    keys.click_normalized(.75,.5,hold=0)
    assert all(c.args[1]["x"] == 720 and c.args[1]["y"] == 270 for c in ch.call.call_args_list)
    assert [c.args[1]["type"] for c in ch.call.call_args_list] == ["mouseMoved","mousePressed","mouseReleased"]


def _stray_controller():
    clock_box = [100.0]

    def _clock():
        return clock_box[0]

    def _sleep(sec):
        clock_box[0] += float(sec)

    task = MagicMock()
    task.shiny_cfg = {}
    task.route.id = "xysg_66j7vi0"
    task.clock.side_effect = _clock
    task.sleep.side_effect = _sleep
    task.mode = "clear"
    task.navigator.index = 60
    task.interrupts.triggering_now.return_value = None
    task._scan_star_frame.return_value = False
    task.encounter.detect_lock_marker.return_value = (True, 0.9)
    task.encounter.detect_upper_lock_marker.return_value = False
    task.encounter.detect_combat_cross_lock.return_value = False
    task.mount_controller = None
    task.mob_combat.last_dead_slots = []
    task._latest_frame.return_value = NS(image=object())
    ctrl = ShinyModeController(task)
    ctx = NS(pose=NS(x=2611, y=3640))
    return ctrl, task, ctx, clock_box


def test_empty_site_rejects_cross_lock_and_unconfirmed_2nd_frame_no_air_swing():
    """Never start swinging at empty air on combat-cross VFX noise or unconfirmed 2nd-frame lock."""
    ctrl, task, ctx, _clk = _stray_controller()
    task.encounter.detect_lock_marker.return_value = (False, 0.0)
    task.encounter.detect_upper_lock_marker.return_value = False
    # Simulate noisy combat cross lock returning True on empty scenery:
    task.encounter.detect_combat_cross_lock.return_value = True
    task.mob_combat.hud.battle_visible.return_value = False
    ctrl._clear_mode = True
    ctrl._clear_side = 3
    ctrl._clear_total_sides = 4
    ctrl.phase = "clear_lock_check"
    ctrl.next_at = 0.0

    # Must NOT enter combat; finishes final side cleanly so route moves straight to next node!
    assert ctrl._clear_tick(ctx, 1.0) == "done"
    task.mob_combat.begin_encounter.assert_not_called()

    # Even if clear_pre_fight_check is reached, missing lock on 2nd frame skips combat without resweep!
    ctrl._clear_side = 3
    ctrl._clear_fought_side = False
    ctrl.phase = "clear_pre_fight_check"
    ctrl.next_at = 0.0
    assert ctrl._clear_tick(ctx, 2.0) == "done"
    assert ctrl._clear_fought_side is False
    task.mob_combat.begin_encounter.assert_not_called()


def test_pre_fight_multi_frame_starcolor_gate_aborts_before_attacking():
    """If a Starcolor only confirms on the 2nd settled frame after locking (confirm_frames=2),
    clear_pre_fight_check must abort immediately and NEVER throw a single attack."""
    ctrl, task, ctx, _clk = _stray_controller()
    task.encounter.detect_lock_marker.return_value = (True, 0.95)
    task.encounter.locate_lock_marker.return_value = (True, 0.95, (0.5, 0.45))
    frames = iter([NS(image=object(), seq=10), NS(image=object(), seq=11), NS(image=object(), seq=12)])
    task._latest_frame.side_effect = lambda _ctx, timeout=0.025: next(frames)
    # Frame seq=10: 1st hit (not triggered yet); Frame seq=11: 2nd hit -> Starcolor confirmed!
    task._scan_star_frame.side_effect = [False, True]
    ctrl._clear_mode = True
    ctrl.phase = "clear_pre_fight_check"
    ctrl.next_at = 0.0

    assert ctrl._clear_tick(ctx, 1.0) == "aborted"
    task.backend.emergency_stop.assert_called()
    task.mob_combat.begin_encounter.assert_not_called()
    task.backend.key_down.assert_not_called()


def test_is_stray_lock_active_detects_lock_and_upper_lock():
    ctrl, task, _ctx, _clk = _stray_controller()
    fr = NS(image=object())
    assert ctrl.is_stray_lock_active(fr) is True

    task.encounter.detect_lock_marker.return_value = (False, 0.0)
    task.encounter.detect_upper_lock_marker.return_value = True
    assert ctrl.is_stray_lock_active(fr) is True

    task.encounter.detect_upper_lock_marker.return_value = False
    assert ctrl.is_stray_lock_active(fr) is False


def test_clear_stray_engaged_mob_kills_until_dead():
    ctrl, task, ctx, _clk = _stray_controller()
    # Stay locked for 2 combat steps, then mob dies on step 3.
    steps = ["fighting", "fighting", "killed"]
    def _step(frame, now, *, locked=False, upper_locked=False):
        res = steps.pop(0)
        if res == "killed":
            task.encounter.detect_lock_marker.return_value = (False, 0.0)
        return res

    task.mob_combat.step.side_effect = _step
    result = ctrl.clear_stray_engaged_mob(ctx, NS(image=object()), timeout_sec=15.0)
    assert result == "killed"
    task.mob_combat.begin_encounter.assert_called_once()
    assert task.mob_combat.step.call_count == 3
    # Should NOT send middle-click unlock when mob is already dead.
    task.backend.click.assert_not_called()
    emitted = [c.args[0] for c in task._emit.call_args_list]
    assert "stray_mob_kill_start" in emitted
    assert "stray_mob_kill_done" in emitted


def test_clear_stray_engaged_mob_aborts_immediately_on_shiny():
    ctrl, task, ctx, _clk = _stray_controller()
    task._scan_star_frame.side_effect = [False, True]
    result = ctrl.clear_stray_engaged_mob(ctx, NS(image=object()), timeout_sec=15.0)
    assert result == "aborted"
    task.backend.emergency_stop.assert_called()
    task.mob_combat.step.assert_not_called()


def test_clear_stray_engaged_mob_unlocks_on_timeout():
    ctrl, task, ctx, _clk = _stray_controller()
    task.mob_combat.step.return_value = "timeout"
    result = ctrl.clear_stray_engaged_mob(ctx, NS(image=object()), timeout_sec=15.0)
    assert result == "timeout"
    # Still locked after timeout -> must unlock so navigation isn't tethered.
    task.backend.click.assert_called_once()


def test_stray_lock_triggers_on_second_hit_and_resets_nav():
    from engine.automation.tasks.auto_route import AutoRouteTask
    from engine.automation.tasks.route_context import RouteContext

    now_box = [200.0]
    task = AutoRouteTask.__new__(AutoRouteTask)
    task.clock = lambda: now_box[0]
    task.sleep = lambda s: now_box.__setitem__(0, now_box[0] + s)
    task.route = NS(is_v2=True, type="shiny", id="xysg_66j7vi0", region="xysg",
                    loop=False, waypoints=[NS(x=0.0, y=0.0), NS(x=100.0, y=0.0)])
    task.control_v2 = False
    task.mob_combat = MagicMock()
    task.mode_controller = MagicMock()
    task.mode_controller.is_stray_lock_active.return_value = True
    task.mode_controller.clear_stray_engaged_mob.return_value = "killed"
    task.mount_controller = None
    task.optimizer = MagicMock()
    task.backend = MagicMock()
    task.frame_gate = MagicMock()
    task.frame_gate.accept_recognition.return_value = (True, "")
    task.route_cfg = {"progress_report_sec": 999.0}
    task.nav_cfg = {"stuck": {"strafe_keys": ["A", "D"]}}
    task._last_report = 200.0
    task._trace = []
    task._emit = MagicMock()
    task._release_motion = MagicMock()
    task._apply_motion = MagicMock()
    task._report_follow = MagicMock()
    task._save = MagicMock()

    progress = NS(cross_track=12.0, stalled_sec=2.0, _progress_at=190.0, pending_event=None)
    nav = MagicMock()
    nav.index = 1
    nav.rounds_completed = 0
    nav._escape_level = 2
    nav.progress = progress
    nav.update.return_value = NS(
        target_index=1, yaw_delta=0.0, forward=True, escape=None,
        heading_error_deg=10.0, finished=False, round_complete=False,
        extra={"mode": "walk"},
    )
    task.navigator = nav
    task.route.segment_for_waypoint = lambda _i: NS(index=0, jump_waypoints=[])
    task.route.segment_offsets = lambda: [(0, 2)]
    task.route.ordered_segments = lambda: [NS(index=0, jump_waypoints=[])]

    ctx = RouteContext(pose=NS(x=50.0, y=10.0, heading_deg=0.0, score=0.9))
    # Provide minimal helpers called before stray-lock block in _state_follow_tick.
    frame = NS(image=object(), seq=1, ts=200.0)
    fix = NS(x=50.0, y=10.0, heading=0.0, region="xysg", confidence=0.9, score=0.9)
    task._latest_frame = MagicMock(return_value=frame)
    task._route_observation = MagicMock(return_value=(False, fix))
    task._scan_star_frame = MagicMock(return_value=False)
    task.frame_gate.begin_recognition = MagicMock(return_value=1)
    task.locator = MagicMock()
    task.locator.locate.return_value = fix
    task.locator.tracker = None
    task.v2 = MagicMock()
    task.v2.prepare.return_value = True
    task.v2.reached_segment_end.return_value = None
    task.v2.flight = None
    task.safety = MagicMock()
    task._blackbox = MagicMock()
    task.control_failure = None

    # Hit 1: increments stray_lock_hits to 1, does not fight yet.
    task._state_follow_tick(ctx)
    assert ctx.stray_lock_hits == 1
    task.mode_controller.clear_stray_engaged_mob.assert_not_called()

    # Hit 2 (>= 0.25s later): triggers kill and resets steering/heading/stuck/escape.
    now_box[0] += 0.30
    frame.seq = 2
    frame.ts = now_box[0]
    task._state_follow_tick(ctx)
    task.mode_controller.clear_stray_engaged_mob.assert_called_once()
    assert ctx.stray_lock_hits == 0
    assert ctx.post_action_rejoin is True
    assert nav._escape_level == 0
    nav.stuck_detector.reset.assert_called()
    nav.steering.reset.assert_called()
    nav.heading_estimator.reset.assert_called()

    # Lateral bypass must stop after 4 attempts (never 15 like before).
    task.mode_controller.is_stray_lock_active.return_value = False
    ctx.stray_lock_cooldown_until = 9999.0
    ctx.rejoin_detour_index = 4
    ctx.rejoin_last_stall_at = 0.0
    now_box[0] += 5.0
    frame.seq = 3
    frame.ts = now_box[0]
    task._emit.reset_mock()
    task._state_follow_tick(ctx)
    assert not any(c.args[0] == "post_combat_lateral_bypass" for c in task._emit.call_args_list)


def test_battle_visible_ignores_midscreen_red_vfx_elite_bar():
    import numpy as np
    from engine.automation.perception.combat_hud import CombatHud

    hud = CombatHud()
    # Synthetic 1080p frame with a bright red horizontal streak in mid-screen (e.g. Chiyo fire slash VFX),
    # NO top-of-screen Boss HP bar and NO wild mob element badge.
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frame[300:320, 700:1150] = (20, 20, 235)  # pure BGR red in elite_hp_search ROI
    assert hud.detect_boss_hp_bar(frame, include_elite=True)["present"] is True
    assert hud.detect_boss_hp_bar(frame, include_elite=False)["present"] is False
    assert hud.battle_visible(frame) is False


def test_clear_observe_requires_lock_not_wild_bar_and_skips_unconfirmed():
    ctrl, task, ctx, clock_box = _stray_controller()
    task.shiny_cfg = {"scan": {"prescan_360": False}}
    ctrl = ShinyModeController(task)
    task.encounter.detect_lock_marker.return_value = (False, 0.0)
    task.encounter.detect_upper_lock_marker.return_value = False
    task.encounter.detect_combat_cross_lock.return_value = False
    task.mob_combat.hud.battle_visible.return_value = True
    task.mob_combat.hud.locate_wild_enemy_bar.return_value = (True, (0.62, 0.38))
    task.locator.locate.return_value = NS(x=2611, y=3640)

    ctrl._start_clear_site(ctx, NS(index=2, mode="walk", scan_dirs=4))
    assert ctrl.phase == "clear_observe"

    # Tick 1: wild_bar is True, locked is False -> MUST send lock_request (middle click), NOT enter fight!
    ctrl._clear_tick(ctx, clock_box[0])
    assert ctrl.phase == "clear_lock_check"
    task.backend.click.assert_called_once()

    # Tick 2: still unlocked after lock_request -> approaches once without toggling lock off.
    clock_box[0] += 0.35
    ctrl._clear_tick(ctx, clock_box[0])
    assert ctrl.phase == "clear_lock_check"
    assert task.backend.click.call_count == 1

    # Tick 3: STILL unlocked after approach -> skips target & turns to next side (never fights empty air!).
    clock_box[0] += 0.35
    ctrl._clear_tick(ctx, clock_box[0])
    assert ctrl.phase == "clear_turn_settle"
    assert ctrl._clear_side == 1
    task.mob_combat.begin_encounter.assert_not_called()


def test_clear_site_360_prescan_aborts_on_blindspot_shiny_before_any_attack():
    """On arrival at a clear site, finish a 360-deg multi-frame shiny check BEFORE attacking any mob,
    so an AoE skill on Side 0 can never kill a shiny sitting behind the camera on Side 1/2/3."""
    ctrl, task, ctx, clock_box = _stray_controller()
    task.encounter.detect_lock_marker.return_value = (False, 0.0)
    task.locator.locate.return_value = NS(x=2611, y=3640)
    task.last_detection = None

    # First 5 star scans clean (Side 0 x2, Side 1 x2, Side 2 frame 1); Side 2 frame 2 confirms shiny!
    scan_results = [False, False, False, False, False, True]
    task._scan_star_frame.side_effect = lambda _fr: scan_results.pop(0) if scan_results else False

    ctrl._start_clear_site(ctx, NS(index=2, mode="walk", scan_dirs=4))
    assert ctrl.phase == "clear_prescan_observe"

    outcome = None
    for _ in range(30):
        outcome = ctrl._clear_tick(ctx, clock_box[0])
        if outcome is not None:
            break
        clock_box[0] += 0.25

    assert outcome == "aborted"
    assert task.backend.move_rel.call_count >= 2
    task.backend.emergency_stop.assert_called()
    task.mob_combat.begin_encounter.assert_not_called()


def test_clear_site_360_prescan_completes_cleanly_and_enters_clear_observe():
    ctrl, task, ctx, clock_box = _stray_controller()
    task.encounter.detect_lock_marker.return_value = (False, 0.0)
    task.locator.locate.return_value = NS(x=2611, y=3640)
    task.last_detection = None

    ctrl._start_clear_site(ctx, NS(index=2, mode="walk", scan_dirs=4))
    assert ctrl.phase == "clear_prescan_observe"

    for _ in range(40):
        assert ctrl._clear_tick(ctx, clock_box[0]) is None
        if ctrl.phase == "clear_observe":
            break
        clock_box[0] += 0.25

    assert ctrl._prescan_done is True
    assert ctrl.phase == "clear_observe"
    assert task.backend.move_rel.call_count == 4
    task.mob_combat.begin_encounter.assert_not_called()


def test_shiny_combat_ignores_elite_bar_and_relocks_then_bails_if_unreachable():
    import numpy as np
    from engine.automation.core.shiny_combat import ShinyMobCombatEngine
    from engine.automation.perception.combat_hud import CombatHud, HudSnapshot

    now = [0.0]
    clicks = []
    taps = []

    class StubBackend:
        def click(self, btn, hold=0.05):
            clicks.append(btn)
        def tap_key(self, key, hold=0.05):
            taps.append(key)
        def emergency_stop(self):
            pass

    wild_alive = [False]
    elite_only = [True]

    class FakeHud(CombatHud):
        def detect(self, frame, *, ts=None, update_streak=True):
            return HudSnapshot(
                loading=False,
                boss={"present": elite_only[0], "hp_ratio": 0.2, "source": "elite_bar"},
                skills={"q_ready": True, "e_ready": True, "r_ready": True},
                party={"alive_slots": [1, 2, 3], "alive_slots_raw": [1, 2, 3], "qte_ready_slots": []},
                active_slot=1,
                death=False,
            )
        def detect_wild_enemy_bar(self, frame):
            return wild_alive[0]

    engine = ShinyMobCombatEngine(
        hub=NS(last_seq=0),
        backend=StubBackend(),
        hud=FakeHud(clock=lambda: now[0]),
        class_slots_raw="char:minamoto_chiyo,auto,auto",
        auto_dodge_flash=False,
        lock_lost_confirm_sec=1.6,
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
    )
    frame = NS(seq=1, ts=0.0, image=np.zeros((720, 1280, 3), dtype=np.uint8))

    # Case 1: elite_bar ONLY (red sword VFX) must NOT keep combat alive!
    engine.begin_encounter(now[0])
    assert engine.step(frame, now[0], locked=False) == "fighting"
    now[0] += 1.7
    assert engine.step(frame, now[0], locked=False) == "killed"

    # Case 2: real wild_bar visible while unlocked -> tries middle-click relock at 1.2s & 4.2s, bails at 8.0s!
    wild_alive[0] = True
    elite_only[0] = False
    clicks.clear()
    engine.begin_encounter(now[0])
    assert engine.step(frame, now[0], locked=False) == "fighting"
    now[0] += 1.3
    assert engine.step(frame, now[0], locked=False) == "fighting"
    assert clicks.count("middle") == 1
    now[0] += 3.1
    assert engine.step(frame, now[0], locked=False) == "fighting"
    assert clicks.count("middle") == 2
    now[0] += 3.8
    assert engine.step(frame, now[0], locked=False) == "killed"


def test_cross_requires_aligned_wild_bar_and_late_lock_is_not_toggled():
    ctrl, task, ctx, clock = _stray_controller()
    task.shiny_cfg = {"scan": {"prescan_360": False}}
    ctrl = ShinyModeController(task)
    task.encounter.detect_lock_marker.return_value = (False, 0.)
    task.encounter.locate_combat_cross.return_value = None
    task.mob_combat.hud.battle_visible.return_value = True
    task.mob_combat.hud.locate_wild_enemy_bar.return_value = (True, (.52, .38))
    task.locator.locate.return_value = NS(x=2611, y=3640)
    ctrl._start_clear_site(ctx, NS(index=2, mode="walk", scan_dirs=4))
    ctrl._clear_tick(ctx, clock[0])
    clock[0] += .35
    ctrl._clear_tick(ctx, clock[0])
    frame = task._latest_frame.return_value
    task.encounter.locate_combat_cross.return_value = (.31, .49)
    assert not ctrl._has_confirmed_lock(frame)
    task.encounter.locate_combat_cross.return_value = (.51, .49)
    clock[0] += .35
    ctrl._clear_tick(ctx, clock[0])
    assert ctrl.phase == "clear_pre_fight_check"
    assert task.backend.click.call_count == 1
    assert ctrl._clear_target_visible(frame, in_battle=True)[1]
    task.mob_combat.hud.locate_wild_enemy_bar.return_value = (False, None)
    assert not ctrl._clear_target_visible(frame, in_battle=True)[1]
