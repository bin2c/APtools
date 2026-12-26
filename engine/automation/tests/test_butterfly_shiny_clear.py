"""End-to-end tests for the Butterfly Clear Shiny workflow (蝶族清图 12点 + 统一自动战斗)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from engine.automation.core.config_schema import default_store
from engine.automation.core.interrupts import InterruptManager, InterruptPriority
from engine.automation.core.navigator import Route, RouteSegment, Waypoint
from engine.automation.core.shiny_combat import ShinyMobCombatEngine
from engine.automation.perception.combat_hud import CombatHud, HudSnapshot
from engine.automation.perception.star_service import StarService
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.automation.tasks.route_context import RouteContext
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub


def test_butterfly_route_config_integrity():
    routes_path = Path(__file__).resolve().parents[1] / "config" / "routes.json"
    data = json.loads(routes_path.read_text(encoding="utf-8"))
    raw = next((r for r in data.get("routes", []) if r.get("id") == "xysg_butterfly_shiny"), None)
    assert raw is not None, "xysg_butterfly_shiny missing from routes.json"
    route = Route.from_dict(raw)
    assert route.region == "xysg"
    assert route.start_teleport_id == "1001004"
    assert route.is_v2 is True
    assert len(route.segments) == 12
    assert sum(len(seg.waypoints) for seg in route.segments) == 115
    assert all(seg.mode == "walk" and seg.action == "scan_and_fight" for seg in route.segments)


def test_shiny_mob_combat_engine_runs_unified_char_rotation_and_exits_on_kill():
    now = [0.0]
    backend = FakeBackend()

    class FakeHud(CombatHud):
        def detect(self, frame, *, ts=None, update_streak=True):
            return HudSnapshot(
                loading=False,
                boss={"present": False, "hp_ratio": 0.0},
                skills={"q_ready": True, "e_ready": True, "r_ready": True},
                party={"alive_slots": [1, 2, 3], "alive_slots_raw": [1, 2, 3], "qte_ready_slots": []},
                active_slot=1,
                death=False,
            )

    engine = ShinyMobCombatEngine(
        hub=SimpleNamespace(last_seq=0),
        backend=backend,
        hud=FakeHud(clock=lambda: now[0]),
        class_slots_raw="char:ruby,char:mitty,char:metsa",
        auto_dodge_flash=False,
        lock_lost_confirm_sec=1.2,
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
    )
    engine.begin_encounter(now[0])
    frame = SimpleNamespace(seq=1, ts=0.0, image=np.full((720, 1280, 3), 80, dtype=np.uint8))

    # Drive 25 ticks while locked: should switch to slot 3 (metsa), cast E/R/Q + heavy, then advance to slot 2 (mitty).
    for _ in range(25):
        now[0] += 0.30
        res = engine.step(frame, now[0], locked=True)
        assert res == "fighting"

    pressed_keys = [op[1] for op in backend.ops if op[0] == "down"]
    assert "3" in pressed_keys
    assert "E" in pressed_keys
    assert "R" in pressed_keys
    assert "Q" in pressed_keys
    assert engine.casts["skill"] >= 1
    assert engine.casts["ult"] >= 1

    # Now mob dies (locked=False): NEVER blindly middle-click (which can unlock a live mob!),
    # keep fighting during grace, then confirm 'killed' after lock_lost_confirm_sec.
    now[0] += 3.5
    assert engine.step(frame, now[0], locked=False) == "fighting"
    now[0] += 0.9
    assert engine.step(frame, now[0], locked=False) == "fighting"
    assert not any("middle" in op for op in backend.ops)
    now[0] += 0.5
    assert engine.step(frame, now[0], locked=False) == "killed"
    assert backend.keyguard.empty


def test_shiny_mob_combat_engine_pauses_on_focus_loss_and_handles_wipe():
    now = [0.0]
    clicks = []

    class FocusWipeBackend(FakeBackend):
        def _is_foreground(self):
            return not (1.0 <= now[0] < 5.0)
        def click_normalized(self, x, y, button="left", hold=0.06):
            clicks.append((round(x, 3), round(y, 3), button))

    def make_wipe_frame(w: int = 1920, h: int = 1080) -> np.ndarray:
        grad = np.linspace(16, 220, h, dtype=np.uint8)[:, None, None]
        img = np.repeat(np.repeat(grad, w, axis=1), 3, axis=2)
        img[int(h * 0.719):int(h * 0.766), int(w * 0.402):int(w * 0.583)] = (242, 242, 242)
        img[int(h * 0.733):int(h * 0.752), int(w * 0.478):int(w * 0.506)] = (75, 75, 75)
        return img

    wipe_img = make_wipe_frame()
    normal_img = np.full((1080, 1920, 3), 90, dtype=np.uint8)
    seq = [0]

    class FakeHub:
        last_seq = 0
        def wait_next(self, after_seq, timeout=0.08):
            seq[0] += 1
            now[0] += 0.1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=normal_img, width=1920, height=1080)

    backend = FocusWipeBackend()
    engine = ShinyMobCombatEngine(
        hub=FakeHub(),
        backend=backend,
        hud=CombatHud(clock=lambda: now[0]),
        class_slots_raw="auto,auto,auto",
        auto_dodge_flash=False,
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
    )
    engine.begin_encounter(0.0)
    # Trigger focus pause at t=1.0 -> should pause until t=5.0 and shift fight_started by ~4.0s
    now[0] = 1.0
    assert engine.step(SimpleNamespace(seq=1, ts=1.0, image=normal_img), now[0], locked=True) == "paused"
    assert now[0] >= 5.0
    assert engine.fight_started >= 3.9

    # Trigger full-party wipe screen -> clicks '复苏' at (0.492, 0.742) and returns 'wiped'
    now[0] += 0.2
    assert engine.step(SimpleNamespace(seq=2, ts=now[0], image=wipe_img), now[0], locked=False) == "wiped"
    assert engine.revive_clicked is True
    assert clicks == [(0.492, 0.742, "left")]


def test_butterfly_clear_aborts_immediately_if_shiny_appears_mid_fight(clock, tmp_path):
    """During butterfly clear combat, if a shiny appears, stop immediately and never attack again."""
    hub = StubHub(clock)
    backend = FakeBackend()
    interrupts = InterruptManager(clock=clock)

    class MidFightShinyMarker:
        def __init__(self):
            self.calls = 0
        def best(self, frame):
            self.calls += 1
            return (0.96, 320.0, 200.0) if self.calls >= 3 else None

    star = StarService(default_store().load("star"), marker=MidFightShinyMarker(), clock=clock)
    seg = RouteSegment(index=0, mode="walk", action="scan_and_fight",
                       waypoints=[Waypoint(0.0, 0.0), Waypoint(50.0, 0.0)], scan_dirs=4)
    route = Route("xysg_butterfly_shiny", "蝶族清图", "xysg", list(seg.waypoints),
                  loop=True, segments=[seg], start_teleport_id="1001004")

    task = AutoShinyTask(
        hub=hub,
        locator=FakeLocator(lambda _c, _ts: Fix(50.0, 0.0, 0.0)),
        backend=backend,
        route=route,
        star=star,
        interrupts=interrupts,
        clock=clock,
        sleep=clock.sleep,
        mode="clear",
        class_slots_raw="char:tushan_xiaoyu,char:maple,char:metsa",
        control_v2=True,
    )
    assert task.mob_combat is not None
    task.encounter.detect_lock_marker = lambda _img: (True, 0.15)
    ctx = RouteContext()
    mc = task.mode_controller
    mc._clear_mode = True
    mc._enter_fight(clock())

    outcome = None
    for _ in range(10):
        clock.advance(0.1)
        outcome = mc._clear_tick(ctx, clock())
        if outcome == "aborted":
            break
    assert outcome == "aborted"
    assert interrupts.triggering_now() is not None
    assert interrupts.triggering_now().priority == InterruptPriority.SHINY_FOUND
    assert backend.keyguard.empty


def test_butterfly_clear_calls_refresh_handler_on_round_complete(clock):
    """In clear mode, round_complete invokes refresh_handler so lap 2 teleports back to 1001004."""
    refreshes = []
    seg = RouteSegment(index=0, mode="walk", action="scan_and_fight",
                       waypoints=[Waypoint(0.0, 0.0), Waypoint(50.0, 0.0)], scan_dirs=1)
    route = Route("xysg_butterfly_shiny", "蝶族清图", "xysg", list(seg.waypoints),
                  loop=True, segments=[seg], start_teleport_id="1001004")
    task = AutoShinyTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda _c, _ts: Fix(0.0, 0.0, 0.0)),
        backend=FakeBackend(),
        route=route,
        clock=clock,
        sleep=clock.sleep,
        mode="clear",
        refresh_handler=lambda: refreshes.append("teleported_to_1001004"),
    )
    task._emit("round_complete", round=1)
    assert refreshes == ["teleported_to_1001004"]


def test_walk_mode_never_deadlocks_on_large_heading_error_uses_wasd_translation():
    """Reproduces the -151° walking deadlock from real log 1798045317578-1 and verifies WASD translation."""
    from engine.automation.core.navigator import Navigator, Pose

    nav_cfg = default_store().load("navigation")
    seg = RouteSegment(
        index=0, mode="walk", action="scan_and_fight",
        waypoints=[Waypoint(2877.5, 3546.2), Waypoint(2880.5, 3594.7), Waypoint(2900.0, 3665.8)],
        scan_dirs=4,
    )
    route = Route("xysg_butterfly_shiny", "蝶族清图", "xysg", list(seg.waypoints),
                  loop=True, segments=[seg], start_teleport_id="1001004")
    nav = Navigator(nav_cfg, control_v2=True)
    nav.set_route(route)
    # Feed a walking pose where camera is facing ~150 deg away from target bearing
    cmd = nav.update(
        Pose(2881.6, 3590.2, 78.0, 0.0, 1.0), None, 0.0,
        camera_deg=250.0, camera_quality=0.8, camera_edges_supported=True,
    )
    assert cmd.extra.get("fly_action") == "walk_wasd_translate"
    assert cmd.extra.get("fly_keys"), "must output camera-relative WASD keys instead of freezing"
    # Even if steering hits no_response_count >= max_no_response without camera fan, never freeze
    nav.steering.no_response_count = nav.steering.max_no_response
    cmd2 = nav.update(Pose(2881.6, 3590.2, 78.0, 0.2, 1.0), None, 0.2)
    assert cmd2.forward or cmd2.yaw_delta != 0 or cmd2.extra.get("fly_keys")


def test_mount_controller_confirms_walk_on_bright_background_without_exit_text():
    from engine.automation.core.mount_controller import MountController
    from engine.automation.perception.mount_vision import MountSnapshot

    now = [10.0]
    taps = []

    import numpy as np
    img = np.zeros((16, 16, 3), dtype=np.uint8)
    seq = [0]

    class _Hub:
        def latest(self):
            seq[0] += 1
            return type("F", (), {"seq": seq[0], "ts": now[0], "source": "wgc", "image": img, "ok": True})()
        def wait_next(self, s, timeout=0.05):
            return self.latest()

    class _Backend:
        keyguard = type("KG", (), {"empty": True})()
        def tap_key(self, key, hold=0.06):
            taps.append(key)

    class _Vision:
        last_ratios = {"fly": 0.1783, "exit": 0.0007, "walk": 0.3748, "gmount": 0.1605}
        def detect(self, img):
            return MountSnapshot(False, False, False, False, False, "unknown", False, False)

    ctrl = MountController(_Hub(), _Backend(), vision=_Vision(), clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    res = ctrl.ensure_mode("walk")
    assert res.ok is True
    assert res.state == "walk"
    assert taps == [], "must not press T when already on foot"


def test_shiny_clear_route_allows_verified_restart_after_lost_lock(clock):
    from engine.automation.core.navigator import Pose, Route
    from engine.automation.tasks.auto_route import AutoRouteTask
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tests.helpers import FakeBackend, FakeLocator, StubHub

    route = Route.from_dict({
        "id": "xysg_butterfly_shiny",
        "name": "蝴蝶灭族路线",
        "region": "xysg",
        "type": "shiny",
        "loop": True,
        "segments": [{
            "index": 0,
            "mode": "walk",
            "action": "scan_and_fight",
            "waypoints": [{"x": 2880, "y": 3550}, {"x": 2890, "y": 3580}, {"x": 2900, "y": 3620}],
        }],
    })

    task = AutoRouteTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda *_a: None),
        backend=FakeBackend(),
        route=route,
        checkpoints=None,
        clock=clock,
        sleep=clock.sleep,
        control_v2=True,
    )
    task.navigator.set_route(route)
    ctx = RouteContext(
        pose=Pose(2880.0, 3550.0, 0.0, 1.0, 1.0),
        start_aligned=True,
        restart_after_landing=True,
    )
    assert task.v2.restart_verified(ctx) is True
    assert ctx.restart_after_landing is False
    # Second restart in the same round is also allowed for shiny clear routes (up to 3).
    ctx.restart_after_landing = True
    assert task.v2.restart_verified(ctx) is True


def test_butterfly_seg11_valley_floor_rejoin_skips_cliff_waypoints(clock):
    from engine.automation.core.navigator import Pose
    from engine.automation.tasks.auto_route import AutoRouteTask
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tests.helpers import FakeLocator, StubHub

    routes_path = Path(__file__).resolve().parents[1] / "config" / "routes.json"
    data = json.loads(routes_path.read_text(encoding="utf-8"))
    raw = next(r for r in data["routes"] if r["id"] == "xysg_butterfly_shiny")
    route = Route.from_dict(raw)

    task = AutoRouteTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda *_a: None),
        backend=FakeBackend(),
        route=route,
        checkpoints=None,
        clock=clock,
        sleep=clock.sleep,
        control_v2=True,
    )
    task.navigator.set_route(route)
    seg11_start = route.segment_offsets()[-1][0]
    task.navigator.index = seg11_start
    # Standing on the valley floor right after segment 10 combat ([1632, 4174] -> world (-620.6, -64.0))
    ctx = RouteContext(pose=Pose(1632.0, 4174.0, 0.0, 1.0, 1.0))
    assert task.v2.prepare(ctx) is True
    assert task.navigator.index == seg11_start + 3, "must skip upper cliff ledge waypoints directly to valley ramp join_index=3"


def test_shiny_combat_stays_fighting_on_wild_hp_bar_and_ult_cutscene():
    now = [0.0]
    backend = FakeBackend()
    wild_alive = [True]
    party_visible = [True]

    class FakeHud(CombatHud):
        def detect(self, frame, *, ts=None, update_streak=True):
            return HudSnapshot(
                loading=False,
                boss={"present": False, "hp_ratio": 0.0},
                skills={"q_ready": True, "e_ready": True, "r_ready": True},
                party={
                    "alive_slots": [1, 2, 3] if party_visible[0] else [1],
                    "alive_slots_raw": [1, 2, 3] if party_visible[0] else [],
                    "qte_ready_slots": [],
                },
                active_slot=1,
                death=False,
            )
        def detect_wild_enemy_bar(self, frame):
            return wild_alive[0]

    engine = ShinyMobCombatEngine(
        hub=SimpleNamespace(last_seq=0),
        backend=backend,
        hud=FakeHud(clock=lambda: now[0]),
        class_slots_raw="char:ruby,char:mitty,char:metsa",
        auto_dodge_flash=False,
        lock_lost_confirm_sec=1.6,
        hud_hide_timeout_sec=6.0,
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
    )
    engine.begin_encounter(now[0])
    frame = SimpleNamespace(seq=1, ts=0.0, image=np.full((720, 1280, 3), 80, dtype=np.uint8))

    # Even with locked=False, wild mob overhead HP bar keeps combat alive indefinitely!
    for _ in range(10):
        now[0] += 0.5
        assert engine.step(frame, now[0], locked=False) == "fighting"

    # Ult cutscene hides party HUD and wild HP bar for 3.0s (< 6.0s): still fighting, NOT killed!
    wild_alive[0] = False
    party_visible[0] = False
    now[0] += 3.0
    assert engine.step(frame, now[0], locked=False) == "fighting"

    # Party HUD returns cleanly; requires full 1.6s with zero HP bar & zero lock before 'killed'.
    party_visible[0] = True
    now[0] += 0.2
    assert engine.step(frame, now[0], locked=False) == "fighting"
    now[0] += 1.0
    assert engine.step(frame, now[0], locked=False) == "fighting"
    now[0] += 0.7
    assert engine.step(frame, now[0], locked=False) == "killed"


def test_butterfly_escape_teleport_rewind_never_deadlocks_at_segment0_end(clock):
    """Reproduces the 2-hour spinning deadlock at wp 2 after escape teleport from segment 4 -> segment 0."""
    from engine.automation.core.navigator import Pose
    from engine.automation.tasks.auto_route import AutoRouteTask

    routes_path = Path(__file__).resolve().parents[1] / "config" / "routes.json"
    data = json.loads(routes_path.read_text(encoding="utf-8"))
    raw = next(r for r in data["routes"] if r["id"] == "xysg_butterfly_shiny")
    route = Route.from_dict(raw)

    task = AutoRouteTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda *_a: None),
        backend=FakeBackend(),
        route=route,
        checkpoints=None,
        clock=clock,
        sleep=clock.sleep,
        control_v2=True,
    )
    task.navigator.set_route(route)
    ctx = RouteContext()
    offsets = route.segment_offsets()

    # Segments 0..3 already completed in round 0, then stalled on segment 4
    for seg_idx in (0, 1, 2, 3):
        ctx.completed_action_keys.add((0, seg_idx))
    task.navigator.progress.set_global_edge(offsets[4][0])
    task.navigator.index = offsets[4][0]

    # Escape teleport lands back at start beacon (segment 0 start) and rewinds progress
    start_wp = route.segments[0].waypoints[0]
    task.navigator.notify_relocated(Pose(start_wp.x, start_wp.y, 0.0, clock(), 1.0))
    assert task.navigator.progress.leg_pos == 0
    task.v2.rewind_completed_actions(ctx, task.navigator.progress.leg_pos)
    assert (0, 0) not in ctx.completed_action_keys

    # Walking into segment 0 endpoint (wp 2) at normal walking speed triggers scan_and_fight immediately
    clock.advance(1.0)
    wp1 = route.segments[0].waypoints[1]
    wp2 = route.segments[0].waypoints[2]
    task.navigator.progress.update(
        task.navigator.progress.canvas_to_world((wp1.x, wp1.y)), clock(), requested_motion=True, active=True, frame_seq=2
    )
    clock.advance(1.0)
    task.navigator.progress.update(
        task.navigator.progress.canvas_to_world((wp2.x, wp2.y)), clock(), requested_motion=True, active=True, frame_seq=3
    )
    task.navigator._v2_speed = 5.0
    task.navigator._v2_last_forward = True
    ctx.pose = Pose(wp2.x, wp2.y, 172.0, clock(), 1.0)
    assert task.v2.reached_segment_end(ctx) == 0

    # Defense-in-depth: even if (0, 0) were somehow still marked completed, auto-advance to segment 1
    ctx.completed_action_keys.add((0, 0))
    ctx.pending_segment_action = None
    assert task.v2.reached_segment_end(ctx) is None
    assert task.navigator.progress.leg_pos == 1
    assert task.navigator.index == offsets[1][0]


def test_auto_shiny_never_triggers_unverified_color_only_kibo_badge_bypass(clock):
    """Ensure AutoShinyTask relies exclusively on StarService (2D template + verify_patch + 2-frame)
    and never fires false positives from the unverified single-frame color-only badge heuristic."""
    hub = StubHub(clock)
    backend = FakeBackend()
    interrupts = InterruptManager(clock=clock)

    class RejectingMarker:
        def best(self, _frame, **_kw):
            return None

    star = StarService(default_store().load("star"), marker=RejectingMarker(), clock=clock)
    seg = RouteSegment(index=0, mode="walk", action="scan_and_fight",
                       waypoints=[Waypoint(0.0, 0.0), Waypoint(50.0, 0.0)], scan_dirs=4)
    route = Route("xysg_butterfly_shiny", "蝶族清图", "xysg", list(seg.waypoints),
                  loop=True, segments=[seg], start_teleport_id="1001004")

    task = AutoShinyTask(
        hub=hub,
        locator=FakeLocator(lambda _c, _ts: Fix(0.0, 0.0, 0.0)),
        backend=backend,
        route=route,
        star=star,
        interrupts=interrupts,
        clock=clock,
        sleep=clock.sleep,
        mode="clear",
        control_v2=True,
    )
    # Even if EncounterVision.detect_shiny_kibo_badge claims a hit (like lavender flower + fire wing),
    # _scan_star_frame must NOT trigger SHINY_FOUND.
    task.encounter.detect_shiny_kibo_badge = lambda _img: (True, (42.0, 668.0))
    frame = SimpleNamespace(seq=1, ts=clock(), image=np.full((720, 1280, 3), 80, dtype=np.uint8))
    assert task._scan_star_frame(frame) is False
    assert interrupts.triggering_now() is None




