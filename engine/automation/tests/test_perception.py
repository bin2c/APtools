from __future__ import annotations

import ast
from pathlib import Path

import cv2
import numpy as np
import pytest

from engine.automation.perception.combat_hud import CombatHud
from engine.automation.perception.nav_vision import (
    DistanceMarkerReader, InteractDetector, StuckDetector, parse_distance_text,
)
from engine.automation.perception.star_service import StarService, load_marker
from engine.automation.core.config_schema import default_store

PERCEPTION_DIR = Path(__file__).resolve().parents[1] / "perception"


def test_perception_never_imports_input_or_capture_modules():
    forbidden = {"input_backend", "capture_hub", "auto_boss_combat", "resource_updater", "SendInput", "key_down", "mouse_move_rel", "PostMessage"}
    for path in PERCEPTION_DIR.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or "")
                imports.extend(alias.name for alias in node.names)
        for name in imports:
            assert not any(token in name for token in ("input_backend", "capture_hub", "auto_boss")), (path.name, name)
        for token in forbidden:
            if token in ("SendInput", "PostMessage"):
                assert f"def {token}" not in source and f".{token}(" not in source, (path.name, token)


class FakeMarker:
    def __init__(self):
        self.result = None
        self.calls = 0

    def best(self, frame):
        self.calls += 1
        return self.result


def make_star_service(clock):
    cfg = default_store().load("star")
    cfg = {**cfg, "cooldown_sec": 15.0, "confirm_frames": 2}
    marker = FakeMarker()
    return StarService(cfg, marker=marker, clock=clock), marker


def test_star_immediate_threshold_triggers(clock):
    service, marker = make_star_service(clock)
    marker.result = (0.93, 100.0, 50.0)
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    result = service.scan(frame, ts=clock(), seq=1)
    assert result.triggered and result.reason == "immediate"
    assert result.scan_height == 641
    assert result.full_x == pytest.approx(100.0 * 1280 / result.scan_width, rel=1e-3)


def test_star_weak_hit_needs_two_distinct_frames_nearby(clock):
    service, marker = make_star_service(clock)
    marker.result = (0.86, 100.0, 50.0)
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    assert not service.scan(frame, ts=clock(), seq=1).triggered
    # Same frame sequence must not confirm.
    assert service.scan(frame, ts=clock(), seq=1).reason == "duplicate_frame"
    clock.advance(0.05)
    second = service.scan(frame, ts=clock(), seq=2)
    assert second.triggered and second.reason == "two_frame"
    # Cooldown suppresses duplicate alerts.
    clock.advance(0.05)
    suppressed = service.scan(frame, ts=clock(), seq=3)
    assert not suppressed.triggered and suppressed.reason == "cooldown"
    clock.advance(20.0)
    assert service.scan(frame, ts=clock(), seq=4).triggered


def test_star_weak_hits_far_apart_reset_confirmation(clock):
    service, marker = make_star_service(clock)
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    marker.result = (0.86, 100.0, 50.0)
    assert not service.scan(frame, ts=clock(), seq=1).triggered
    marker.result = (0.86, 300.0, 50.0)
    clock.advance(0.05)
    assert not service.scan(frame, ts=clock(), seq=2).triggered
    marker.result = (0.86, 300.0, 50.0)
    clock.advance(0.05)
    assert service.scan(frame, ts=clock(), seq=3).triggered


def test_star_threshold_is_clamped(clock):
    cfg = {**default_store().load("star"), "threshold": 0.2}
    service = StarService(cfg, marker=FakeMarker(), clock=clock)
    assert service.threshold == pytest.approx(0.79)


def test_real_marker_loads_and_blank_frame_has_no_hit(clock):
    service = StarService(clock=clock)
    assert service.ready
    frame = np.full((360, 640, 3), 30, dtype=np.uint8)
    result = service.scan(frame, ts=clock(), seq=1)
    assert not result.triggered and result.score is None


def test_star_marker_rejects_soft_lavender_flower_on_tan_dirt_and_keeps_real_icon():
    cfg = default_store().load("star")
    marker = load_marker(cfg["marker_path"], cfg)
    tmpl = cv2.imdecode(
        np.fromfile(str(Path(__file__).resolve().parents[2] / "markers" / "rare-starcolor-lavender.png"), dtype=np.uint8),
        cv2.IMREAD_UNCHANGED,
    )
    # 1) Soft lavender flower above warm tan dirt road (matches both HSV masks, lacks icon luminance/sharpness)
    scene = np.full((240, 320, 3), (125, 168, 210), dtype=np.uint8)  # warm tan dirt in BGR
    cv2.ellipse(scene, (120, 100), (14, 22), 0, 0, 360, (235, 178, 175), -1)  # soft lavender flower petal
    scene_blurred = cv2.GaussianBlur(scene, (11, 11), 3.0)
    assert marker.best(scene_blurred) is None

    # 2) Composite a real starcolor icon onto the same frame alongside the flower -> must hit the REAL icon only!
    icon_h = 20
    icon_w = round(tmpl.shape[1] * icon_h / tmpl.shape[0])
    icon = cv2.resize(tmpl, (icon_w, icon_h), interpolation=cv2.INTER_AREA)
    alpha = icon[:, :, 3:4].astype(np.float32) / 255.0
    ix, iy = 220, 120
    roi = scene_blurred[iy:iy + icon_h, ix:ix + icon_w].astype(np.float32)
    scene_blurred[iy:iy + icon_h, ix:ix + icon_w] = (icon[:, :, :3] * alpha + roi * (1.0 - alpha)).astype(np.uint8)
    hit = marker.best(scene_blurred)
    assert hit is not None
    score, cx, cy = hit
    assert score >= 0.85
    assert abs(cx - (ix + icon_w / 2)) <= 3.0
    assert abs(cy - (iy + icon_h / 2)) <= 3.0


def test_star_latency_uses_frame_timestamp(clock):
    service, marker = make_star_service(clock)
    marker.result = None
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    result = service.scan(frame, ts=clock() + 0.11, seq=1, frame_ts=clock())
    assert result.latency_ms == pytest.approx(110.0, abs=0.01)


def uint8_frame(shape=(360, 640, 3), value=80):
    return np.full(shape, value, dtype=np.uint8)


def test_combat_hud_loading_detection():
    hud = CombatHud()
    assert hud.is_loading_or_transition(None)
    assert hud.is_loading_or_transition(uint8_frame(value=5))
    white = uint8_frame(value=250)
    white[int(360 * 0.82):int(360 * 0.96), int(640 * 0.15):int(640 * 0.85)] = 250
    # Uniform white frame is a loading bar; normal mid-gray is not.
    assert hud.is_loading_or_transition(white)
    assert not hud.is_loading_or_transition(uint8_frame(value=(60, 90, 70)))


def test_combat_hud_death_requires_confirmed_dark_frames(clock):
    hud = CombatHud(clock=clock)
    dark = np.zeros((360, 640, 3), dtype=np.uint8)
    # Keep the center crop bright enough to not look like a loading screen, while the
    # death-HUD region (x 0.25..0.75) stays dark and all party HP bars are dark.
    dark[72:288, 128:160] = 150
    dark[72:288, 480:512] = 150
    snap1 = hud.detect(dark, ts=clock())
    assert not snap1.death and not snap1.party["alive_slots_raw"]
    hud.detect(dark, ts=clock() + 0.1)
    snap3 = hud.detect(dark, ts=clock() + 0.2)
    assert snap3.death and snap3.dead_frames == 3


def test_parse_distance_and_marker_reader():
    assert parse_distance_text("108m") == 108
    assert parse_distance_text(" 27 米 ") == 27
    assert parse_distance_text("1.5m") is None
    assert parse_distance_text("0m") is None
    reader = DistanceMarkerReader()
    lines = [
        {"text": "999m", "x": 10, "y": 10, "w": 40, "h": 12},     # ignored left-top quest tracker
        {"text": "108m", "x": 300, "y": 100, "w": 40, "h": 12},
        {"text": "75m", "x": 100, "y": 100, "w": 30, "h": 12},
    ]
    marker = reader.from_lines(lines, 600, 400)
    assert marker is not None and marker.meters == 108
    assert marker.norm_x == pytest.approx(0.08 + (320 / 600) * 0.84, abs=1e-3)


def test_stuck_detector_uses_progress_anchor(clock):
    detector = StuckDetector({"progress_epsilon": 20, "progress_window_sec": 2.0}, clock=clock)
    detector.start((0, 0), clock())
    clock.advance(1.0)
    assert not detector.observe((10, 0), clock()).stuck
    clock.advance(0.5)
    assert detector.observe((25, 0), clock()).stuck is False  # progress resets window
    clock.advance(2.1)
    report = detector.observe((25, 0), clock())
    assert report.stuck and report.stalled_sec >= 2.0


def test_interact_detector_white_prompt():
    cfg = {"roi": [0.25, 0.25, 0.75, 0.75], "white_s_max": 60, "white_v_min": 200, "min_white_ratio": 0.005}
    detector = InteractDetector(cfg)
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    assert not detector.detect(frame).present
    frame[140:170, 300:330] = 255
    hint = detector.detect(frame)
    assert hint.present and hint.norm_x is not None
