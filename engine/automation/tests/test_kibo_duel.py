"""Unit tests for calibrated Kibo Duel full-loop & universal XXXm tracking engine."""

from __future__ import annotations

from pathlib import Path
import sys

import cv2
import numpy as np

ENGINE_DIR = Path(__file__).resolve().parents[2]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from engine.automation.perception.nav_vision import DistanceMarker
import kibo_duel_runner as kd


def test_parse_kibo_duel_options():
    d = kd.parse_kibo_duel_options("kibo_duel")
    assert d.region == "fls" and d.use_fly is True and d.arrival_mode == "duel" and d.continuous is True and d.auto_pick_npc is True

    g = kd.parse_kibo_duel_options("kibo_duel:region=xysg:move=ground:arrival=stop:continuous=0:autopick=0")
    assert g.region == "xysg" and g.use_fly is False and g.arrival_mode == "stop" and g.continuous is False and g.auto_pick_npc is False

    c = kd.parse_kibo_duel_options("kibo_duel:region=弗里斯城堡")
    assert c.region == "fls"
    cur = kd.parse_kibo_duel_options("kibo_duel:region=current")
    assert cur.region == "current"


def test_compute_marker_steering_143m_climb_land_and_arrive():
    m_far = DistanceMarker(norm_x=0.37, norm_y=0.46, meters=143, text="143m")
    cmd_far = kd.compute_marker_steering(m_far, use_fly=True, currently_flying=False)
    assert not cmd_far.arrived and cmd_far.want_fly is True and cmd_far.dx < 0 and cmd_far.hold_w is True

    m_high = DistanceMarker(norm_x=0.51, norm_y=0.24, meters=90, text="90m")
    cmd_high = kd.compute_marker_steering(m_high, use_fly=True, currently_flying=True)
    assert cmd_high.dx == 0 and cmd_high.hold_space is True and cmd_high.hold_ctrl is False

    m_near = DistanceMarker(norm_x=0.50, norm_y=0.68, meters=15, text="15m")
    assert kd.compute_marker_steering(m_near, use_fly=True, currently_flying=True).want_fly is False

    m_arr = DistanceMarker(norm_x=0.50, norm_y=0.50, meters=6, text="6m")
    cmd_arr = kd.compute_marker_steering(m_arr, use_fly=True, currently_flying=False)
    assert cmd_arr.arrived is True and cmd_arr.hold_w is False


def test_detect_duel_map_npcs_and_difficulty_checkmark_pixels():
    # Synthetic 1920x1080 duel map: 3 NPC cards (slots 0 & 2 beaten with green check, slot 1 unbeaten)
    frame = np.full((1080, 1920, 3), 50, dtype=np.uint8)
    for idx, beaten in ((0, True), (1, False), (2, True)):
        ny = kd.DUEL_MAP_NPC_Y0 + idx * kd.DUEL_MAP_NPC_STEP_Y
        y0, y1 = int((ny - 0.026) * 1080), int((ny + 0.024) * 1080)
        frame[y0:y1, int(0.08 * 1920):int(0.175 * 1920)] = (220, 232, 238)  # warm card paper
        if beaten:
            # Bright teal-green checkmark in HSV H~78 -> BGR (140, 200, 60)
            frame[int((ny - 0.022) * 1080):int((ny - 0.004) * 1080), int(0.158 * 1920):int(0.170 * 1920)] = (140, 200, 60)
    rows = kd.detect_duel_map_npcs(frame)
    assert len(rows) == 3
    assert [r["beaten"] for r in rows] == [True, False, True]

    # Difficulty screen: I Easy beaten, II Normal unbeaten -> picks II Normal
    diff = np.full((1080, 1920, 3), 120, dtype=np.uint8)
    diff[int(0.66 * 1080):int(0.69 * 1080), int(0.42 * 1920):int(0.44 * 1920)] = (140, 200, 60)
    _, _, label = kd.pick_difficulty_card(diff)
    assert label == "II 普通难度"


def test_is_duel_arena_frame_detects_blue_and_red_top_bars():
    arena = np.full((1080, 1920, 3), 80, dtype=np.uint8)
    # Left blue HP bar (BGR: high B, low R) + right orange-red HP bar (BGR: high R, low B)
    arena[int(0.025 * 1080):int(0.038 * 1080), int(0.20 * 1920):int(0.40 * 1920)] = (230, 150, 30)
    arena[int(0.025 * 1080):int(0.038 * 1080), int(0.60 * 1920):int(0.80 * 1920)] = (35, 95, 235)
    ok, _ = kd.is_duel_arena_frame(arena, ocr=None)
    assert ok is True

    blank = np.full((1080, 1920, 3), 80, dtype=np.uint8)
    ok2, _ = kd.is_duel_arena_frame(blank, ocr=None)
    assert ok2 is False


def test_detect_duel_head_badge_matches_composited_template_across_resolutions():
    tmpl = kd._load_head_badge_template()
    assert tmpl is not None
    t_bgr, t_msk = tmpl
    th, tw = t_bgr.shape[:2]

    # Blank overworld frame must return None
    blank = np.full((1080, 1920, 3), 90, dtype=np.uint8)
    assert kd.detect_duel_head_badge(blank) is None

    # Composite circular duel badge onto 1080p frame at (0.50, 0.36)
    frame = blank.copy()
    x0, y0 = int(0.50 * 1920) - tw // 2, int(0.36 * 1080) - th // 2
    alpha = (t_msk.astype(np.float32) / 255.0)[:, :, None]
    patch = frame[y0:y0 + th, x0:x0 + tw].astype(np.float32)
    frame[y0:y0 + th, x0:x0 + tw] = (t_bgr * alpha + patch * (1.0 - alpha)).astype(np.uint8)

    hit = kd.detect_duel_head_badge(frame)
    assert hit is not None
    score, nx, ny = hit
    assert score >= 0.90
    assert abs(nx - 0.50) < 0.015 and abs(ny - 0.36) < 0.015


def test_find_recommended_card_template_and_ocr_fallback():
    tmpl = kd._load_recommend_pill_template()
    assert tmpl is not None
    t_bgr, t_msk = tmpl
    th, tw = t_bgr.shape[:2]

    blank = np.full((1080, 1920, 3), 85, dtype=np.uint8)
    assert kd.find_recommended_card(blank, ocr=None) is None

    # Composite upright recommend pill above center card at (0.52, 0.76)
    frame = blank.copy()
    x0, y0 = int(0.52 * 1920) - tw // 2, int(0.76 * 1080) - th // 2
    alpha = (t_msk.astype(np.float32) / 255.0)[:, :, None]
    patch = frame[y0:y0 + th, x0:x0 + tw].astype(np.float32)
    frame[y0:y0 + th, x0:x0 + tw] = (t_bgr * alpha + patch * (1.0 - alpha)).astype(np.uint8)

    hit = kd.find_recommended_card(frame, ocr=None)
    assert hit is not None
    cx, cy, src = hit
    assert src.startswith("pill(")
    assert abs(cx - 0.52) < 0.025 and 0.84 <= cy <= 0.93

    # OCR fallback when template does not match
    class _MockOcr:
        def recognize(self, crop, scale=1.6):
            cw = crop.shape[1]
            return {"lines": [{"text": "推荐", "x": cw * 0.72, "w": 40}]}

    hit_ocr = kd.find_recommended_card(blank, ocr=_MockOcr())
    assert hit_ocr is not None
    ox, oy, osrc = hit_ocr
    assert osrc == "ocr_recommend"
    assert 0.60 <= ox <= 0.70 and oy == kd.ARENA_HAND_Y


def test_detect_duel_map_tiers_and_world_map_region_click():
    # Synthetic 1080p duel map: slots 0..6 unlocked (slot 0 selected orange), slots 7..8 locked dim
    frame = np.full((1080, 1920, 3), 65, dtype=np.uint8)
    for idx, ny in enumerate(kd.DUEL_MAP_TIER_YS):
        y0, y1 = int((ny - 0.020) * 1080), int((ny + 0.020) * 1080)
        if idx == 0:
            # Bright orange highlight in BGR (high R, mid G, low B)
            frame[y0:y1, int(0.018 * 1920):int(0.054 * 1920)] = (45, 145, 240)
        elif idx <= 6:
            # Crisp white star icon (low S, high V)
            frame[y0:y1, int(0.026 * 1920):int(0.046 * 1920)] = (238, 238, 238)
        else:
            # Dim grey locked icon
            frame[y0:y1, int(0.028 * 1920):int(0.044 * 1920)] = (120, 120, 120)

    tiers = kd.detect_duel_map_tiers(frame)
    assert len(tiers) == 9
    assert [t["selected"] for t in tiers] == [True] + [False] * 8
    assert [t["locked"] for t in tiers] == [False] * 7 + [True, True]

    class _MockWorldOcr:
        def recognize(self, crop, scale=1.15):
            return {"lines": [{"text": "新芽山谷", "x": 800, "y": 400, "w": 80, "h": 24}]}

    hit = kd.find_world_map_region_click(frame, _MockWorldOcr(), "fls")
    assert hit is not None
    assert hit[2] == "world_fallback"
    assert hit[0] == kd.WORLD_MAP_FALLBACK_POS["fls"][0]
