"""Tests for Part A (smart loading wait + reconnect dismissal) and Part B
(frozen-loading auto-restart game + HWND rebind + auto enter-world + seamless resume)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import cv2
import numpy as np

from engine.automation.core.game_recovery import GameRecoveryController, GameRecoveryResult, _is_allowed_game_exe
from engine.automation.core.map_teleport import TeleportOutcome
from engine.automation.core.teleport_v2 import TeleportController
from engine.automation.perception.combat_hud import CombatHud
from engine.automation.perception.popup_guard import detect_daily_reward_popup


def _make_loading_frame(w: int = 1280, h: int = 720, *, bright_sky: bool = True) -> np.ndarray:
    """Create a realistic Azur Promilia loading frame: bright sky top-left + forested right + dark teal bottom banner."""
    img = np.full((h, w, 3), (90, 125, 95), dtype=np.uint8)
    if bright_sky:
        # Bright sunlit mist in upper-left sky (previously tricked bottom_left_hud white ratio!)
        img[0:int(h * 0.45), 0:int(w * 0.45)] = (238, 245, 248)
    # Solid dark teal loading banner across y=0.76..1.0 (HSV ~[99, 150, 32] -> BGR ~[32, 24, 13])
    img[int(h * 0.76):h, :] = (32, 24, 13)
    return img


def _make_world_frame(w: int = 1280, h: int = 720) -> np.ndarray:
    """Create a non-loading overworld frame with textured grass + top-right HUD white icons."""
    rng = np.random.default_rng(42)
    img = rng.integers(60, 170, size=(h, w, 3), dtype=np.uint8)
    # Bright white top-right icon band
    img[int(h * 0.02):int(h * 0.07), int(w * 0.70):int(w * 0.96)] = (245, 245, 245)
    return img


def test_loading_banner_detects_bright_sky_loading_art_and_ignores_overworld():
    hud = CombatHud()
    load_img = _make_loading_frame(bright_sky=True)
    world_img = _make_world_frame()

    assert hud.loading_reason(load_img) == "loading_banner"
    assert hud.is_loading_or_transition(load_img) is True
    assert hud.loading_reason(world_img) == ""
    assert hud.is_loading_or_transition(world_img) is False

    # Also verify against the actual captured stuck-loading frame if present on this machine.
    real_stuck = Path(
        r"C:\Users\admin\AppData\Roaming\com.aptools.desktop\automation_blackbox"
        r"\20261229_225123_teleport_map_open_timeout_143\ring_0001.jpg"
    )
    if real_stuck.is_file():
        img = cv2.imdecode(np.fromfile(str(real_stuck), dtype=np.uint8), cv2.IMREAD_COLOR)
        assert hud.loading_reason(img) == "loading_banner"


def test_popup_guard_dismisses_network_reconnect_dialog():
    frame = _make_world_frame(1280, 720)

    class _FakeOcr:
        def recognize_region(self, _img, roi, scale=1.0):
            # Bottom ROI returns "重新连接" button; mid ROI returns "网络异常，连接断开"
            if roi[1] >= 0.65:
                return SimpleNamespace(lines=[
                    {"text": "重新连接", "score": 0.96, "x": 580, "y": 540, "w": 120, "h": 36},
                ])
            return SimpleNamespace(lines=[
                {"text": "网络异常，与服务器连接断开", "score": 0.95, "x": 420, "y": 340, "w": 420, "h": 36},
            ])

    hit = detect_daily_reward_popup(frame, ocr=_FakeOcr())
    assert hit is not None
    assert hit.label == "重新连接"
    assert hit.kind == "modal_confirm"


def test_verify_landing_extends_wait_for_slow_load_and_succeeds():
    """A 40s slow loading screen (> 18s base timeout, < 90s max) must wait patiently and succeed."""
    now = [100.0]
    seq = [0]
    load_img = _make_loading_frame()
    world_img = _make_world_frame()

    class _SlowLoadHub:
        @property
        def last_seq(self):
            return seq[0]

        def latest(self):
            return None

        def wait_next(self, _after, timeout=0.05):
            now[0] += 1.0
            seq[0] += 1
            # Stay on loading screen for 40 seconds, then enter overworld!
            img = load_img if (now[0] - 100.0) < 40.0 else world_img
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)

    class _StubBackend:
        keyguard = SimpleNamespace(empty=True, release_all=lambda: None)
        def emergency_stop(self):
            pass

    from engine.automation.core.contracts import map_transform
    anchor = SimpleNamespace(local_id="1001004", name="森彩灵蝶", category="beacon", spawn_xy=(10.0, 20.0))
    cx, cy = map_transform("xysg").world_to_canvas(10.0, 20.0)

    class _StubLocator:
        def expect_landing(self, *_a):
            pass
        def locate(self, _img, ts=None):
            return SimpleNamespace(region="xysg", x=cx, y=cy, ts=ts, confidence=0.95)

    tp = TeleportController(
        hub=_SlowLoadHub(),
        backend=_StubBackend(),
        locator=_StubLocator(),
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
    )
    tp.tp["loading_max_wait_sec"] = 90.0

    res = tp._verify_landing(anchor, "xysg", timeout=18.0)
    assert res.ok is True
    assert res.reason == "ok"
    assert now[0] - 100.0 >= 40.0


def test_verify_landing_triggers_loading_frozen_after_max_wait():
    now = [100.0]
    seq = [0]
    load_img = _make_loading_frame()

    class _FrozenHub:
        @property
        def last_seq(self):
            return seq[0]
        def latest(self):
            return None
        def wait_next(self, _after, timeout=0.05):
            now[0] += 2.0
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=load_img, width=1280, height=720)

    class _StubBackend:
        keyguard = SimpleNamespace(empty=True, release_all=lambda: None)
        def emergency_stop(self):
            pass

    class _StubLocator:
        def expect_landing(self, *_a):
            pass
        def locate(self, _img, ts=None):
            return None

    anchor = SimpleNamespace(local_id="1001004", name="森彩灵蝶", category="beacon", spawn_xy=(10.0, 20.0))
    tp = TeleportController(
        hub=_FrozenHub(),
        backend=_StubBackend(),
        locator=_StubLocator(),
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
    )
    tp.tp["loading_max_wait_sec"] = 30.0

    res = tp._verify_landing(anchor, "xysg", timeout=10.0)
    assert res.ok is False
    assert res.reason == "loading_frozen"


def test_game_recovery_kills_restarts_rebinds_clicks_enter_and_recovers():
    now = [1000.0]
    seq = [10]
    load_img = _make_loading_frame()
    title_img = _make_world_frame()
    world_img = _make_world_frame()
    clicked = []
    rebound_hub = []
    terminated = []
    launched = []

    # Sequence after rebind: 2 loading frames -> 1 title frame ("进入游戏") -> 2 overworld frames!
    stage_frames = [
        ("load", load_img),
        ("load", load_img),
        ("title", title_img),
        ("world", world_img),
        ("world", world_img),
    ]
    current_tag = ["load"]

    class _Hub:
        source = SimpleNamespace(hwnd=11111)
        @property
        def last_seq(self):
            return seq[0]
        def rebind_hwnd(self, new_hwnd):
            rebound_hub.append(new_hwnd)
            self.source.hwnd = new_hwnd
            return True
        def wait_next(self, _after, timeout=0.2):
            now[0] += 0.5
            seq[0] += 1
            tag, img = stage_frames.pop(0) if stage_frames else ("world", world_img)
            current_tag[0] = tag
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)
        def latest(self):
            return None

    class _Backend:
        _target_hwnd = 11111
        cloud_surface = False
        def emergency_stop(self):
            pass
        def set_target_hwnd(self, hwnd):
            self._target_hwnd = hwnd
        def reactivate_window(self):
            return True
        def click_normalized(self, nx, ny, button="left", hold=0.05):
            clicked.append((round(nx, 3), round(ny, 3), button))

    class _Locator:
        def locate(self, _img):
            if current_tag[0] == "world":
                return SimpleNamespace(x=2000.0, y=3000.0, confidence=0.92)
            return None

    class _Ocr:
        def recognize_region(self, _img, roi, scale=1.0):
            if current_tag[0] == "title" and roi[1] <= 0.30:
                return SimpleNamespace(lines=[
                    {"text": "进入游戏", "score": 0.97, "x": 580, "y": 540, "w": 120, "h": 40},
                ])
            return SimpleNamespace(lines=[])

    hub = _Hub()
    backend = _Backend()
    rec = GameRecoveryController(
        hub=hub,
        backend=backend,
        locator=_Locator(),
        ocr=_Ocr(),
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        max_restarts=2,
        cooldown_sec=60.0,
        process_resolver=lambda _hwnd: (4242, r"E:\WeGameApps\AzurPromilia.exe"),
        terminator=lambda pid, name: (terminated.append((pid, name)), True)[1],
        launcher=lambda exe: (launched.append(exe), True)[1],
        window_finder=lambda: 99999,
        window_ready_check=lambda hwnd: hwnd == 99999,
    )

    out = rec.restart_and_enter_world(reason="loading_frozen")
    assert out.ok is True
    assert out.new_hwnd == 99999
    assert out.restarts == 1
    assert terminated == [(4242, "AzurPromilia.exe")]
    assert launched == [r"E:\WeGameApps\AzurPromilia.exe"]
    assert rebound_hub == [99999]
    assert backend._target_hwnd == 99999
    assert len(clicked) == 1  # clicked "进入游戏"

    # Cooldown prevents immediate second restart
    out_cd = rec.restart_and_enter_world(reason="loading_frozen")
    assert out_cd.ok is False and out_cd.reason == "restart_cooldown"

    # Safety: never allow non-game executables
    assert _is_allowed_game_exe(r"C:\Program Files\Google\Chrome\chrome.exe") is False
    assert _is_allowed_game_exe(r"E:\Game\AzurPromilia.exe") is True


def test_teleport_auto_restarts_on_loading_frozen_and_retries_cleanly():
    now = [100.0]
    restart_calls = []

    class _StubRecovery:
        def restart_and_enter_world(self, *, reason="loading_frozen"):
            restart_calls.append(reason)
            return GameRecoveryResult(True, "restarted_and_entered", new_hwnd=88888, restarts=1)

    class _StubHub:
        last_seq = 50

    class _StubBackend:
        keyguard = SimpleNamespace(empty=True, release_all=lambda: None)
        def emergency_stop(self):
            pass

    tp = TeleportController(
        hub=_StubHub(),
        backend=_StubBackend(),
        clock=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + s),
        game_recovery=_StubRecovery(),
    )

    outcomes = [
        TeleportOutcome(False, "loading_frozen", "wait_landing"),
        TeleportOutcome(True, "ok", "beacon_transport"),
    ]
    tp._attempt = lambda *a, **kw: outcomes.pop(0)

    res = tp.teleport("xysg", choice="1001004")
    assert res.ok is True
    assert restart_calls == ["loading_frozen"]
