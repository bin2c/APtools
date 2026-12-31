"""Regression tests for player feedback fixes (v1.0.5):
- #1 Shiny lock-on approach (nudge toward red lock star + walk 2 steps before attacking)
- #3 Gacha scanner page-42 anti-stall (relative arrow contrast, settle tolerance, WinRT timeout/GC)
- #5 Smart ESC return to overworld from nested sub-menus without mis-pressing on main HUD
- #6 Boss direct-teleport zoomed-in projected fallback (while blocking name conflicts)
- #7 Kibo skill farm current-hut ordinal slot-range grouping
- #9 World map fls -> xysg WORLD_BADGES fallback when '新芽山谷' OCR drops over bright terrain
"""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "engine") not in sys.path:
    sys.path.insert(0, str(ROOT / "engine"))


def test_world_map_fls_to_xysg_uses_calibrated_badge_fallback():
    from engine.automation.core.teleport_support import TeleportSupportMixin, WORLD_BADGES
    from engine.automation.core.teleport_v2 import TeleportController

    clicks: list[tuple[float, float]] = []
    events: list[tuple[str, dict]] = []
    step = [0]

    class _Backend:
        def click_normalized(self, x, y, button="left", hold=0.045):
            clicks.append((round(x, 4), round(y, 4)))
            if len(clicks) == 1:
                step[0] = 1  # now on World Map
            else:
                step[0] = 2  # switched to xysg big map

        def tap_key(self, *_a, **_kw):
            pass

    t = [0.0]

    def clock():
        t[0] += 0.2
        return t[0]

    ctrl = TeleportController(hub=None, backend=_Backend(), clock=clock, sleep=lambda _s: None)
    ctrl.ocr = object()
    ctrl._emit = lambda ev, **kw: events.append((ev, kw))
    ctrl._mark_baseline = lambda: None
    ctrl._sleep_checked = lambda _s: None
    ctrl._wait_nonloading = lambda _to: SimpleNamespace(image=np.zeros((360, 640, 3), dtype=np.uint8), step=step[0])
    ctrl._detect_ui = lambda f, _reg: "open_other" if f.step == 0 else ("world" if f.step == 1 else "open_region")

    def fake_ocr(_frame, roi, _scale):
        if step[0] == 0:
            return [{"compact": "世界地图", "text": "世界地图", "x": 0.92, "y": 0.92, "score": 0.98}]
        if step[0] == 1:
            # Simulates bright valley terrain hiding "新芽山谷", while "弗利斯城邦" is visible on dark sea!
            if roi[1] < 0.05:
                return [{"compact": "世界地图", "text": "世界地图", "x": 0.08, "y": 0.04, "score": 0.95}]
            return [{"compact": "弗利斯城邦", "text": "弗利斯城邦", "x": 0.585, "y": 0.67, "score": 0.96}]
        return []

    ctrl._ocr_lines = fake_ocr
    out = TeleportSupportMixin._switch_region_via_world_map(ctrl, SimpleNamespace(image=np.zeros((360, 640, 3), dtype=np.uint8), step=0), "xysg")
    assert out is not None
    assert out.step == 2
    assert clicks[1] == WORLD_BADGES["xysg"]
    assert any(ev == "world_map_select_region" and kw.get("fallback") == "world_badge" for ev, kw in events)


def test_boss_direct_teleport_allows_projected_fallback_after_zoom_in():
    from engine.automation.core.teleport_v2 import TeleportController

    img = np.full((540, 960, 3), 80, dtype=np.uint8)
    f0 = SimpleNamespace(image=img, seq=1, ts=10.0)
    f1 = SimpleNamespace(image=img, seq=2, ts=10.1)
    f2 = SimpleNamespace(image=img, seq=3, ts=10.2)

    backend = MagicMock()
    ctrl = TeleportController(hub=None, backend=backend, clock=lambda: 10.25, sleep=lambda _s: None)
    ctrl.ocr = object()
    ctrl._emit = MagicMock()
    ctrl._check_abort = lambda: None
    ctrl._mark_baseline = lambda: None
    ctrl._sleep_checked = lambda _s: None
    ctrl._detect_ui = lambda _f, _r: "open_region"
    ctrl._fresh_frame = lambda _t: f0
    ctrl._zoom_map = MagicMock(return_value=True)
    vp = SimpleNamespace(score=0.92, world_to_screen=lambda *_: (0.48, 0.46))
    ctrl._locate_viewport = lambda _f, _r: vp
    ctrl._bring_clickable = MagicMock(return_value=(f1, vp, (0.48, 0.46)))
    ctrl._wait_nonloading = MagicMock(side_effect=[f1, f2])
    ctrl._ocr_lines = MagicMock(return_value=[])
    ctrl._read_target_panel = MagicMock(return_value=f2)

    anchor = SimpleNamespace(name="巨刺凶鸟", category="boss", icon_xy=(100.0, 200.0), local_id="b1")
    panel = ctrl._select_target_panel(anchor, "xysg", vp, frame=f0, retry_overlap=True)
    assert panel is f2
    ctrl._zoom_map.assert_called_once_with(out=False, ticks=2)
    backend.click_normalized.assert_called_once()


def test_submenu_detection_and_smart_esc_return_to_overworld():
    from engine.automation.core.menu_detection import is_blocking_submenu
    from engine.automation.core.teleport_v2 import TeleportController
    from engine.automation.perception.combat_hud import CombatHud

    assert is_blocking_submenu([
        {"text": "背包", "y": 0.05, "score": 0.95},
        {"text": "ESC", "y": 0.05, "score": 0.92},
    ]) is True
    assert is_blocking_submenu([{"text": "世界地图", "y": 0.04, "score": 0.95}]) is True
    assert is_blocking_submenu([{"text": "Lv.50", "y": 0.50, "score": 0.90}]) is False

    rng = np.random.default_rng(7)
    menu_img = rng.integers(30, 140, size=(720, 1280, 3), dtype=np.uint8)
    hud_img = menu_img.copy()
    hud = CombatHud()
    slot1 = hud.rois["party_slots"][0]["hp"]
    x1, y1, x2, y2 = int(slot1[0] * 1280), int(slot1[1] * 720), int(slot1[2] * 1280), int(slot1[3] * 720)
    hud_img[y1:y2, x1:x2] = (245, 245, 245)

    depth = [2]  # 2 nested submenu layers -> needs 2 ESC taps to reach overworld
    taps: list[str] = []

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)

        def tap_key(self, key, hold=0.06):
            taps.append(key)
            if key == "ESC" and depth[0] > 0:
                depth[0] -= 1

    ctrl = TeleportController(hub=None, backend=_Backend(), ui_detector=lambda _f, _r: "world")
    ctrl.hud = hud
    ctrl._fresh_frame = lambda _t: SimpleNamespace(image=hud_img if depth[0] == 0 else menu_img)
    ctrl._sleep_checked = lambda _s: None
    ctrl._ocr_lines = lambda *_: (
        [{"text": "角色", "y": 0.05, "score": 0.96}, {"text": "返回", "y": 0.05, "score": 0.94}]
        if depth[0] > 0 else []
    )

    assert ctrl._ensure_main_hud("xysg", max_esc=4) is True
    assert taps == ["ESC", "ESC"]
    # Already on overworld HUD -> zero additional ESC taps!
    taps.clear()
    assert ctrl._ensure_main_hud("xysg", max_esc=4) is True
    assert taps == []


def test_shiny_lock_approach_walks_toward_red_reticle_and_aborts_on_shiny():
    from engine.automation.tasks.shiny_modes import ShinyModeController

    events: list[tuple[str, dict]] = []
    keys_down: list[str] = []
    keys_up: list[str] = []
    rel_moves: list[int] = []
    now_t = [10.0]
    shiny_flag = [False]

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None)

        def move_rel(self, dx, dy):
            rel_moves.append(dx)

        def key_down(self, key):
            keys_down.append(key)

        def key_up(self, key):
            keys_up.append(key)

        def emergency_stop(self):
            pass

    frame = SimpleNamespace(image=np.zeros((540, 960, 3), dtype=np.uint8), seq=1)
    enc = SimpleNamespace(
        locate_lock_marker=lambda _img: (True, 0.95, (0.68, 0.45)),
        detect_lock_marker=lambda _img: (True, 0.95),
    )
    task = SimpleNamespace(
        shiny_cfg={"scan": {"lock_approach_sec": 0.42}},
        control_v2=True,
        mode="clear",
        backend=_Backend(),
        encounter=enc,
        interrupts=SimpleNamespace(triggering_now=lambda: None),
        navigator=SimpleNamespace(rounds_completed=0),
        mob_combat=None,
        clock=lambda: now_t[0],
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _scan_star_frame=lambda _f: shiny_flag[0],
        _latest_frame=lambda _ctx, timeout=0.025: frame,
    )

    ctl = ShinyModeController(task)
    ctl._clear_mode = True
    ctl.phase = "clear_pre_fight_check"
    ctl.next_at = 10.0

    # Tick 1: starts lock_approach, nudges right toward lock star at nx=0.68, holds W
    assert ctl._clear_tick(None, 10.0) is None
    assert ctl.phase == "clear_approach"
    assert keys_down == ["W"]
    assert rel_moves and rel_moves[0] > 0

    # Tick 2: mid-approach still holding W
    now_t[0] = 10.2
    assert ctl._clear_tick(None, 10.2) is None
    assert ctl.phase == "clear_approach"
    assert keys_up == []

    # Tick 3: approach finishes -> releases W and enters fight
    now_t[0] = 10.5
    assert ctl._clear_tick(None, 10.5) is None
    assert ctl.phase == "fight"
    assert keys_up == ["W"]

    # Verify shiny star appearing mid-approach immediately releases W and aborts!
    keys_down.clear()
    keys_up.clear()
    ctl.phase = "clear_pre_fight_check"
    ctl.next_at = 20.0
    assert ctl._clear_tick(None, 20.0) is None
    assert ctl.phase == "clear_approach"
    shiny_flag[0] = True
    assert ctl._clear_tick(None, 20.1) == "aborted"
    assert keys_up == ["W"]


def test_gacha_scanner_page42_hardening():
    import gacha_ocr_scanner as gs

    # 1) Relative right-arrow check on page 42 under darker gamma:
    # Left arrow enabled (p10~110, std~40), right arrow disabled (p10~148, std~25)
    frame = np.full((720, 1280, 3), 185, dtype=np.uint8)
    # Paint crisp enabled left arrow at x=0.264, y=0.718
    lx = int(0.264 * 1280)
    ly = int(0.718 * 720)
    frame[ly - 6:ly + 6, lx - 5:lx + 5] = 185
    frame[ly - 4:ly + 4, lx - 2:lx + 2] = 95
    # Paint faded disabled right arrow at x=0.831, y=0.718 (p10 slightly below 156 due to dark gamma, but much dimmer than left)
    rx = int(0.831 * 1280)
    frame[ly - 6:ly + 6, rx - 5:rx + 5] = 185
    frame[ly - 4:ly + 4, rx - 2:rx + 2] = 148
    assert gs.next_arrow_enabled(frame, page=42) is False

    # 2) _page_settled tolerates subtle live-3D background ripple (mean diff ~2.0)
    base_sig = gs.page_signature(frame)
    rippled = np.clip(frame.astype(np.int16) + 2, 0, 255).astype(np.uint8)
    assert gs._page_settled(rippled, base_sig) is True

    # 3) WinRT PS script enforces bounded timeout and periodic GC
    assert "Wait(10000)" in gs.WINRT_BOX_OCR_PS
    assert "[System.GC]::Collect()" in gs.WINRT_BOX_OCR_PS


def test_kibo_roster_row_grouping_for_hut_range():
    kibo_dir = str(ROOT / "engine" / "kibo_loop")
    if kibo_dir not in sys.path:
        sys.path.insert(0, kibo_dir)
    from PIL import Image
    from roster import Card, Inventory

    m1 = Image.new("1", (122, 24), 0)
    m2 = Image.new("1", (122, 24), 1)
    cards = [
        Card(m2, 584, 300, 0),
        Card(m1, 198, 302, 0),
        Card(m1, 391, 495, 0),
        Card(m2, 198, 494, 0),
    ]
    rows = Inventory._group_cards_into_rows(cards)
    assert len(rows) == 2
    assert [c.x for c in rows[0]] == [198, 584]
    assert [c.x for c in rows[1]] == [198, 391]


def test_segment_escape_teleport_preserves_verified_locator_seed_and_resumes_follow():
    from engine.automation.core.navigator import Route, RouteSegment, Waypoint
    from engine.automation.tasks.route_context import RouteContext
    from engine.automation.tasks.route_safety import RouteSafetyController

    reset_calls = []
    emitted = []
    route = Route.from_dict({
        "id": "chest_xysg_122",
        "name": "每日随机宝箱",
        "region": "xysg",
        "type": "route",
        "loop": False,
        "segments": [
            {"index": 0, "mode": "fly", "action": "collect", "teleportId": "tp_xysg_16",
             "waypoints": [{"x": 100.0, "y": 200.0}, {"x": 150.0, "y": 200.0}]},
            {"index": 1, "mode": "fly", "action": "collect", "teleportId": "tp_xysg_17",
             "waypoints": [{"x": 300.0, "y": 400.0}, {"x": 350.0, "y": 400.0}]},
        ],
    })

    class _FakeNav:
        index = 1
        rounds_completed = 0
        progress = SimpleNamespace(set_global_edge=lambda _i: None, pending_event=None)
        stuck_detector = SimpleNamespace(reset=lambda: None)

    now = [10.0]
    task = SimpleNamespace(
        route=route,
        control_v2=True,
        clock=lambda: now[0],
        backend=SimpleNamespace(keyguard=SimpleNamespace(release_all=lambda: None), focus_lost=False),
        locator=SimpleNamespace(reset=lambda: reset_calls.append("reset")),
        navigator=_FakeNav(),
        frame_gate=SimpleNamespace(bump=lambda *_a, **_kw: None),
        v2=SimpleNamespace(
            current_segment_pos=lambda _ctx: 0,
            cancel_altitude=lambda _r: None,
            flight=None,
            _flight_plan_key=None,
            _prepare_attempts={},
            _teleported_segments=set(),
            rewind_completed_actions=lambda _c, _p: None,
        ),
        beacon_teleport_handler=lambda bid, _pose: SimpleNamespace(
            ok=True,
            reason="ok",
            beacon={"id": bid, "landingFrames": 2, "actualX": 100.2, "actualY": 200.1},
        ),
        start_teleport_handler=None,
        teleport_handler=None,
        _release_motion=lambda **_kw: None,
        _emit=lambda ev, **kw: emitted.append((ev, kw)),
        _save=lambda *_a, **_kw: None,
        _blackbox=lambda *_a, **_kw: None,
    )

    safety = RouteSafetyController(task)
    ctx = RouteContext()
    safety.teleport_enter(ctx)

    # Verified 2-frame landing must NOT wipe locator!
    assert reset_calls == []
    assert ctx.teleport_ok is True
    assert ctx.teleport_pose is not None
    assert abs(ctx.teleport_pose.x - 100.2) < 0.01

    now[0] = 10.5
    nxt = safety.teleport_tick(ctx)
    assert nxt == "follow"
    assert ctx.expected_anchor is None
    assert ctx.pose is not None


def test_kibo_loop_resumes_directly_in_chamber_and_nudges_investigation():
    kibo_dir = str(ROOT / "engine" / "kibo_loop")
    if kibo_dir not in sys.path:
        sys.path.insert(0, kibo_dir)
    from kibo import KiboGame
    from loop import Progress, run_inventory

    # 1) _walk_to_investigation automatically sends a second W nudge if first hold stopped slightly short.
    w_holds = []
    state = {"prompt_gone": False}

    class _FakeDesktop:
        def capture(self):
            return "frame"

        def pause(self, _s):
            pass

        def key(self, k, hold=0.08):
            w_holds.append((k, hold))
            if len(w_holds) >= 2:
                state["prompt_gone"] = True

    class _FakeBook:
        def matches(self, _frame, name):
            if name == "战斗界面":
                return True
            if name == "前往调查":
                return not state["prompt_gone"]
            if name == "击败敌人波次":
                return state["prompt_gone"]
            return False

    game = KiboGame(_FakeDesktop(), _FakeBook())
    game._walk_to_investigation("重新挑战", {"hold": 1.65, "timeout": 5})
    assert len(w_holds) == 2
    assert w_holds[0][0] == "W" and w_holds[0][1] >= 1.80
    assert w_holds[1][0] == "W" and w_holds[1][1] >= 0.90

    # 2) run_inventory skips inventory.prepare() when checkpoint.ready & already inside the chamber.
    prepare_calls = []
    start_chamber_calls = []
    casts = []

    class _FakeGame:
        desktop = SimpleNamespace(capture=lambda: "in_battle")

        def in_chamber(self, _f):
            return True

        def start_in_chamber(self, _f):
            start_chamber_calls.append(1)
            return True

        def enter_prepared(self):
            raise AssertionError("should resume in chamber instead of enter_prepared")

        def cast(self, slot, before_cast=None):
            if before_cast:
                before_cast()
            casts.append(slot)

        def restart(self):
            pass

        def leave(self):
            pass

    class _FakeCheckpoint:
        ready = True
        equipped = ["a", "b", "c"]
        progress = Progress(batch=0, counts=[0, 0, 0])

        def begin_cast(self, _slot):
            pass

        def resolve_cast(self, applied=True):
            pass

    class _FakeInventory:
        def prepare(self):
            prepare_calls.append(1)
            return 0

        def complete(self):
            pass

    cp = _FakeCheckpoint()
    run_inventory(_FakeGame(), _FakeInventory(), 1, lambda *_: None, limit_batches=1, checkpoint=cp)
    assert prepare_calls == []
    assert start_chamber_calls == [1]
    assert casts == [0, 1, 2]


def test_wide_world_map_ocr_caps_scale_and_disables_full_fallback_on_1440p():
    from engine.automation.core.teleport_v2 import TeleportController

    calls = []

    class _RecordingOcr:
        def recognize_region(self, img, roi, *, scale=1.5, fallback=None):
            calls.append((img.shape[:2], roi, round(scale, 3), fallback))
            return SimpleNamespace(lines=[])

    ctrl = TeleportController(hub=None, backend=MagicMock(), ocr=_RecordingOcr())
    frame = SimpleNamespace(image=np.zeros((1440, 2560, 3), dtype=np.uint8), width=2560, height=1440)
    ctrl._ocr_lines(frame, (0.02, 0.01, 0.98, 0.92), 1.0)
    assert len(calls) == 1
    _shape, _roi, eff_scale, fb = calls[0]
    assert eff_scale <= 0.51
    assert fb is False


def test_boss_first_teleport_skips_zero_and_clamps_partial_remaining_even_in_default_mode(monkeypatch, tmp_path):
    """In default mode (verify_daily_count=False):
    - Boss A card shows 0/5 -> skip immediately to Boss B without fighting.
    - Boss B queued 5 times, card shows 2/5 -> fight exactly 2 times, skip remaining 3 and move to Boss C!
    - Boss C queued 2 times, card shows 5/5 -> fight 2 times as requested.
    """
    import threading
    from engine.automation.core import boss_runtime

    combat_seq: list[str] = []
    approach_seq: list[str] = []
    card_counts = {"柯瑞夏": 0, "菜鸡": 2, "黄羽阿尔比": 5}

    class FakeTeleport:
        def __init__(self, **_kwargs):
            self.last_remaining_challenges = None
            self.last_daily_limit = 5
            self.last_count_boss = None

    monkeypatch.setattr(boss_runtime, "TeleportController", FakeTeleport)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _t: (None, None))

    def fake_approach(**kw):
        name = kw["target"].name
        approach_seq.append(name)
        rem = card_counts[name]
        kw["teleport"].last_count_boss = name
        kw["teleport"].last_remaining_challenges = rem
        kw["teleport"].last_daily_limit = 5
        if rem == 0:
            return True, "daily_limit_reached"
        return True, "ok"

    def fake_combat(**kw):
        name = kw["target"].name
        combat_seq.append(name)
        return {"victory": True, "reason": "boss_defeated", "duration": 6.0, "ult": 1, "skill": 1, "kibo": 0, "dead_slots": []}

    post_probes: list[str] = []

    def post_block_probe(_tp, name, **_kw):
        # Must NEVER probe mid-loop; only once at the end of each Boss block before switching!
        if name == "菜鸡":
            assert combat_seq.count("菜鸡") == 2
            post_probes.append(name)
            return (0, 5)
        if name == "黄羽阿尔比":
            assert combat_seq.count("黄羽阿尔比") == 2
            post_probes.append(name)
            return (3, 5)
        raise AssertionError(f"Unexpected post probe for {name}")

    monkeypatch.setattr(boss_runtime, "_approach_tracked", fake_approach)
    monkeypatch.setattr(boss_runtime, "run_combat_round", fake_combat)
    monkeypatch.setattr(boss_runtime, "probe_boss_daily_remaining", post_block_probe)
    monkeypatch.setattr(boss_runtime, "CaptureFrameBus", lambda _c, **_kw: SimpleNamespace(last_seq=0, hud=None))
    monkeypatch.setattr(boss_runtime, "LocatorService", lambda **_kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(boss_runtime, "MountController", lambda *a, **kw: SimpleNamespace())

    class FakeBackend:
        keyguard = SimpleNamespace(release_all=lambda: None, empty=True)
        def emergency_stop(self): pass
        def close(self): pass

    now = [0.0]
    result = boss_runtime.run_boss_queue_round005(
        hwnd=0,
        queue=[("柯瑞夏", 5), ("菜鸡", 5), ("黄羽阿尔比", 2)],
        slot_classes_raw="auto,auto,auto",
        stop_event=threading.Event(),
        emit_state=lambda *_a, **_kw: None,
        cap=SimpleNamespace(),
        ocr_worker=SimpleNamespace(),
        diag_dir=tmp_path / "diag",
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        config={"boss": {"respawn_wait_sec": 60.0, "max_combat_sec": 60.0}},
        nav_config={"round005": {}},
        backend_factory=FakeBackend,
    )
    assert result["victory"] is True
    assert result["confirmed"] == 4
    assert approach_seq == ["柯瑞夏", "菜鸡", "黄羽阿尔比"]
    assert combat_seq == ["菜鸡", "菜鸡", "黄羽阿尔比", "黄羽阿尔比"]


def test_chest_collect_multi_row_f_prompt_micro_step_and_post_dismount_timer():
    from engine.automation.perception.nav_vision import InteractDetector
    from engine.automation.tasks.route_actions import CollectAction

    # 1) Multi-row [F] keycap detection on row 3 (y=0.66, well below legacy 0.552 ROI)
    det = InteractDetector()
    img_empty = np.full((1080, 1920, 3), 50, dtype=np.uint8)
    assert det.detect_multi_row_f_prompt(img_empty).present is False

    img_row3 = img_empty.copy()
    # Solid white 28x28 [F] keycap at x=1092 (0.5688), y=713 (0.660) with dark 'F' inside
    img_row3[699:727, 1078:1106] = (245, 245, 245)
    img_row3[705:721, 1087:1090] = 35
    img_row3[705:708, 1087:1098] = 35
    img_row3[712:715, 1087:1096] = 35
    # Adjacent interact text strokes on row 3 (x=0.60..0.72)
    img_row3[708:718, 1160:1240] = (240, 240, 240)
    hint = det.detect_multi_row_f_prompt(img_row3)
    assert hint.present is True
    assert hint.kind == "multi_row_f"

    # 2) CollectAction: slow 1.8s dismount must NOT eat chest_empty_timeout_sec;
    # micro-step W brings chest into range -> opens chest -> clears for 0.75s -> enters mimic_watch!
    now = [0.0]
    taps: list[str] = []
    events: list[tuple[str, dict]] = []
    prompt_visible = [False]

    class _Mount:
        def ensure_mode(self, _mode):
            now[0] += 1.8  # slow dismount animation!
            return SimpleNamespace(ok=True, reason="dismounted")

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None)

        def tap_key(self, key, hold=0.05):
            taps.append(key)
            if key == "W":
                prompt_visible[0] = True  # micro-step brings chest into [F] range!
            elif key == "F" and prompt_visible[0] and taps.count("F") >= 4:
                prompt_visible[0] = False  # chest opened & drops picked up!

    task = SimpleNamespace(
        route=SimpleNamespace(id="chest_xysg_122"),
        nav_cfg={"collect": {"key": "F", "min_taps": 2, "mimic_wait_sec": 3.0, "interval_sec": 0.24}},
        clock=lambda: now[0],
        backend=_Backend(),
        mount_controller=_Mount(),
        ocr=None,
        teleport=None,
        route_combat_handler=None,
        _release_motion=lambda: None,
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _latest_frame=lambda _ctx, timeout=0.025: SimpleNamespace(image=img_row3 if prompt_visible[0] else img_empty),
    )

    action = CollectAction(task)
    assert action.start(None, SimpleNamespace(action="collect")) == "started"
    # Timer must start AFTER dismount (1.8s + 0.35s settle = 2.15s)
    assert action.started_at >= 2.10

    for _ in range(40):
        now[0] += 0.25
        res = action.tick(None)
        if action.phase == "mimic_watch":
            break
    assert "W" in taps, "expected forward micro-step W to enter chest interact range"
    assert action.saw_prompt is True
    assert action.phase == "mimic_watch"


def test_mount_walk_snapshot_never_confirms_gmount_as_walk_and_chest_ignores_bright_bg():
    from engine.automation.core.mount_controller import MountController
    from engine.automation.perception.mount_vision import MountSnapshot
    from engine.automation.tasks.route_actions import CollectAction

    # 1) MountController._walk_snapshot must NOT treat gmount (mount-only icon) as walking!
    ctrl = MountController.__new__(MountController)
    ctrl.vision = SimpleNamespace(last_ratios={"exit": 0.0, "fly": 0.0, "walk": 0.0, "gmount": 0.06})
    ctrl.current_snapshot = lambda: MountSnapshot(False, False, False, False, False, "unknown", False, False)
    snap_mounted = ctrl._walk_snapshot()
    assert snap_mounted.state == "unknown"
    assert snap_mounted.walk_confirmed is False

    ctrl.vision.last_ratios = {"exit": 0.0, "fly": 0.0, "walk": 0.04, "gmount": 0.0}
    snap_walk = ctrl._walk_snapshot()
    assert snap_walk.state == "walk"
    assert snap_walk.walk_confirmed is True

    # 2) CollectAction on chest route must NOT false-trigger saw_prompt on solid bright sky/wall,
    # must force a dismount 'T' if ensure_mode('walk') timed out while state=='mount',
    # and must sweep once without blindly pressing F.
    now = [0.0]
    taps: list[tuple[str, float]] = []

    class _MountedTimeout:
        toggle_key = "T"
        def ensure_mode(self, _mode):
            return SimpleNamespace(ok=False, reason="timeout", state="mount")

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: None)
        def tap_key(self, key, hold=0.05):
            taps.append((key, hold))

    bright_wall = np.full((1080, 1920, 3), 240, dtype=np.uint8)
    task = SimpleNamespace(
        route=SimpleNamespace(id="chest_fls_123", region="fls"),
        nav_cfg={"collect": {"key": "F", "min_taps": 2, "mimic_wait_sec": 3.0, "interval_sec": 0.32, "hold_sec": 0.05}},
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        backend=_Backend(),
        mount_controller=_MountedTimeout(),
        ocr=None,
        teleport=None,
        locator=None,
        route_combat_handler=None,
        _release_motion=lambda: None,
        _emit=lambda ev, **kw: None,
        _latest_frame=lambda _ctx, timeout=0.025: SimpleNamespace(image=bright_wall),
    )
    action = CollectAction(task)
    seg = SimpleNamespace(action="collect", waypoints=[SimpleNamespace(x=100.0, y=100.0)])
    assert action.start(None, seg) == "started"
    assert any(k == "T" for k, _h in taps), "expected fallback dismount tap T when stuck mounted"

    for _ in range(30):
        now[0] += 0.25
        res = action.tick(None)
        if res == "done":
            break
    assert action.saw_prompt is False
    assert "".join(k for k, _h in taps if k != "T") == "WDSSAAWWDS"
    assert res == "done"


def test_mount_hold_key_refreshes_session_lease_during_long_takeoff():
    from engine.automation.core.exploration_session import ExplorationSession
    from engine.automation.core.mount_controller import MountController

    now = [0.0]
    released = []

    class _RawBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(empty=True, release_all=lambda: 0)
        def key_down(self, _k):
            self.keyguard.empty = False
        def key_up(self, _k):
            self.keyguard.empty = True
        def emergency_stop(self):
            released.append(now[0])
            self.keyguard.empty = True
            return 1

    session = ExplorationSession("lease-test", "boss", clock=lambda: now[0], lease_timeout_sec=0.65, start_watchdog=False)
    backend = session.bind_input(_RawBackend(), owner="boss")

    ctrl = MountController.__new__(MountController)
    ctrl.backend = backend
    ctrl.clock = lambda: now[0]

    def _sleep(sec):
        now[0] += sec
        session.check_lease(now[0])

    ctrl._sleep = _sleep
    ctrl._hold_key("SPACE", 1.0)
    assert released == [], "intentional 1.0s SPACE hold must refresh lease and never fire lease_timeout"


def test_teleport_open_map_recovers_stuck_modifiers_and_retries_m():
    from engine.automation.core.teleport_v2 import TeleportController

    now = [0.0]
    m_taps = []
    recovered = []

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: 0, empty=True)
        def tap_key(self, key, hold=0.06):
            m_taps.append((key, hold))
        def release_os_modifiers(self):
            recovered.append("modifiers")
            return 11
        def reactivate_window(self):
            recovered.append("reactivate")
            return True

    seq = [1]
    ctrl = TeleportController.__new__(TeleportController)
    ctrl.hub = SimpleNamespace()
    ctrl.backend = _Backend()
    ctrl.ocr = None
    ctrl.interrupts = None
    ctrl.clock = lambda: now[0]
    ctrl.sleep = lambda s: now.__setitem__(0, now[0] + s)
    ctrl.tp = {"map_key": "M", "map_key_hold_sec": 0.06, "map_open_delay_sec": 0.1, "map_open_timeout_sec": 0.3}
    ctrl.locator = None
    ctrl.session = None
    ctrl._events = []
    ctrl._emit = lambda ev, **kw: ctrl._events.append((ev, kw))
    ctrl._mark_baseline = lambda: None
    ctrl._check_abort = lambda: None
    ctrl._sleep_checked = lambda s: now.__setitem__(0, now[0] + s)
    ctrl._interval = lambda _k, d: d
    ctrl._is_main_gameplay_hud = lambda _f, _r: True
    ctrl._fresh_frame = lambda _t: SimpleNamespace(seq=seq[0], ts=now[0], image=np.zeros((1080, 1920, 3), dtype=np.uint8))

    def _wait_nonloading(_t):
        now[0] += 0.12
        seq[0] += 1
        return SimpleNamespace(seq=seq[0], ts=now[0], image=np.zeros((1080, 1920, 3), dtype=np.uint8))

    ctrl._wait_nonloading = _wait_nonloading
    # First M fails (stuck Alt), second M (after recovery) opens the map!
    ctrl._detect_ui = lambda _f, _r: "open_region" if len(m_taps) >= 2 else "overworld"
    ctrl._bring_clickable = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("stop_after_map_open"))

    anchor = SimpleNamespace(name="狼嚎平原·星脉节点", local_id="tp_xysg_01", category="transfer_node")
    try:
        ctrl._attempt(anchor, "xysg", attempt=1, landing_timeout=5.0, boss_name=None, probe_separate_card=False)
    except RuntimeError as exc:
        assert str(exc) == "stop_after_map_open"
    assert len(m_taps) == 2
    assert m_taps[1][1] >= 0.09
    assert recovered == ["modifiers", "reactivate"]
    assert any(ev == "input_recover" for ev, _ in ctrl._events)


def test_boss_queue_pauses_after_three_consecutive_distinct_map_open_timeouts(tmp_path, monkeypatch):
    import threading
    from engine.automation.core import boss_runtime

    now = [0.0]
    recovered = []
    emitted = []

    class _FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: 0, empty=True)
        def set_target_hwnd(self, _h):
            pass
        def emergency_stop(self):
            return 0
        def close(self):
            pass
        def release_os_modifiers(self):
            recovered.append("modifiers")
            return 11
        def reactivate_window(self):
            recovered.append("reactivate")
            return True

    monkeypatch.setattr(boss_runtime, "wait_for_focus", lambda *_a, **_kw: 0.0)
    monkeypatch.setattr(boss_runtime, "load_preset_for", lambda _t: (None, None))
    monkeypatch.setattr(boss_runtime, "_approach_tracked", lambda **_kw: (False, "map_open_timeout"))

    cap = SimpleNamespace(latest=lambda: None, stats=lambda: {}, game_layout=None)
    result = boss_runtime.run_boss_queue_round005(
        hwnd=12345,
        queue=[("柯瑞夏", 5), ("菜鸡", 5), ("蓝羽西格尼", 5), ("晶晶萤", 5)],
        slot_classes_raw="auto,auto,auto",
        cap=cap,
        ocr_worker=SimpleNamespace(),
        stop_event=threading.Event(),
        emit_state=lambda st, comp, tot, msg, save=False, det=None: emitted.append((st, comp, tot, msg)),
        diag_dir=tmp_path,
        account="test_acc",
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        config={"boss": {"respawn_wait_sec": 1.0, "max_combat_sec": 10.0}},
        nav_config={"round005": {}},
        backend_factory=_FakeBackend,
    )
    assert result["reason"] == "input_unresponsive"
    assert result["completed"] == 0, "must pause without skipping remaining Bosses!"
    assert "modifiers" in recovered and "reactivate" in recovered
    assert any(st == "SUSPENDED_CHECKPOINT" and "连续 3 个首领" in msg for st, _c, _t, msg in emitted)





