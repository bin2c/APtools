"""Tests for Star Calendar false-positive feedback learning & reinforcement."""

from __future__ import annotations

import json
from pathlib import Path
import time

import cv2
import numpy as np

from engine.automation.core.config_schema import default_store
from engine.automation.core.star_snapshot import save_shiny_evidence_crop
from engine.automation.perception.star_feedback import StarFalsePositiveGuard
from engine.automation.perception.star_service import StarService


def test_evidence_crop_saves_clean_raw_patch_and_meta(tmp_path):
    frame = np.full((1080, 1920, 3), (40, 120, 80), dtype=np.uint8)
    # Paint a distinctive flower-like pattern at (300, 620)
    cv2.circle(frame, (300, 620), 14, (215, 130, 180), -1)
    cv2.rectangle(frame, (286, 626), (314, 636), (60, 185, 235), -1)

    out = save_shiny_evidence_crop(
        frame,
        cx=300.0,
        cy=620.0,
        region="xysg",
        route_name="蝴蝶灭族路线",
        game_day="2026-12-26",
        output_dir=tmp_path,
        map_x=2890.5,
        map_y=3640.2,
    )
    assert out is not None
    ev_path = Path(out["filePath"])
    assert ev_path.is_file()
    raw_path = ev_path.with_suffix(".raw.png")
    meta_path = ev_path.with_suffix(".meta.json")
    assert raw_path.is_file()
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["region"] == "xysg"
    assert abs(meta["mapX"] - 2890.5) < 0.01
    assert abs(meta["mapY"] - 3640.2) < 0.01
    assert abs(meta["nx"] - (300.0 / 1920.0)) < 0.002
    assert abs(meta["ny"] - (620.0 / 1080.0)) < 0.002


def test_false_positive_guard_rejects_learned_patch_and_hot_reloads(tmp_path):
    fp_dir = tmp_path / "star_false_positives"
    patches_dir = fp_dir / "patches"
    patches_dir.mkdir(parents=True, exist_ok=True)

    # Create a distinctive false-positive patch (purple wildflower + orange wing)
    fp_patch = np.full((64, 64, 3), (65, 135, 95), dtype=np.uint8)
    cv2.circle(fp_patch, (32, 26), 14, (220, 140, 185), -1)
    cv2.ellipse(fp_patch, (20, 44), (16, 8), 15, 0, 360, (70, 175, 245), -1)
    patch_file = patches_dir / "fp_1.png"
    cv2.imwrite(str(patch_file), fp_patch)

    guard = StarFalsePositiveGuard(fp_dir, reload_interval_sec=0.2)
    assert guard.rule_count == 0
    assert guard.matches_negative_patch(fp_patch)[0] is False

    # Write rule to index.json -> guard hot-reloads automatically
    (fp_dir / "index.json").write_text(
        json.dumps({
            "version": 1,
            "rules": [{
                "id": "fp_1",
                "region": "xysg",
                "mapX": 2880.0,
                "mapY": 3600.0,
                "nx": 0.156,
                "ny": 0.574,
                "patchFile": "patches/fp_1.png",
            }],
        }),
        encoding="utf-8",
    )
    guard.maybe_reload(force=True)
    assert guard.rule_count == 1

    # Same / slightly resized false-positive patch must be rejected
    resized_fp = cv2.resize(fp_patch, (24, 28), interpolation=cv2.INTER_AREA)
    hit, rule_id = guard.matches_negative_patch(resized_fp, pos_gray_ncc=0.42)
    assert hit is True and rule_id == "fp_1"

    # A completely different high-contrast geometric icon must NOT be rejected
    real_icon = np.zeros((32, 28, 3), dtype=np.uint8)
    real_icon[4:24, 6:22] = (240, 240, 255)
    real_icon[10:18, 10:18] = (20, 20, 40)
    assert guard.matches_negative_patch(real_icon, pos_gray_ncc=0.75)[0] is False


def test_star_service_reinforces_reported_map_and_screen_zones(tmp_path):
    fp_dir = tmp_path / "star_false_positives"
    fp_dir.mkdir(parents=True, exist_ok=True)
    (fp_dir / "index.json").write_text(
        json.dumps({
            "version": 1,
            "rules": [{
                "id": "fp_zone_1",
                "region": "xysg",
                "mapX": 2880.0,
                "mapY": 3600.0,
                "nx": 0.05,
                "ny": 0.60,
                "patchFile": "",
            }],
        }),
        encoding="utf-8",
    )
    guard = StarFalsePositiveGuard(fp_dir, reload_interval_sec=0.2)
    guard.maybe_reload(force=True)

    next_hit = [None]

    class StubMarker:
        def best(self, _frame, **_kw):
            return next_hit[0]
        def all_peaks(self, _frame, **_kw):
            return [next_hit[0]] if next_hit[0] else []

    now = [100.0]
    svc = StarService(
        default_store().load("star"),
        marker=StubMarker(),
        clock=lambda: now[0],
        feedback_guard=guard,
    )
    frame = np.full((641, 1140, 3), 80, dtype=np.uint8)

    # Inside reported map zone (xysg, 2900, 3620): score 0.87 MUST NOT be suppressed!
    # Real shinies (e.g. 0.84-0.89) still trigger cleanly in 2 consecutive frames.
    next_hit[0] = (0.87, 500.0, 300.0)
    now[0] += 0.2
    assert svc.scan(frame, seq=1, pose=("xysg", 2900.0, 3620.0)).triggered is False
    now[0] += 0.2
    res_real = svc.scan(frame, seq=2, pose=("xysg", 2900.0, 3620.0))
    assert res_real.triggered is True
    assert res_real.reason == "reinforced_confirm"

    # Even score 0.95 inside reported map zone disables 1-frame immediate jump and confirms on frame 2.
    svc.clear_alert()
    now[0] += 20.0  # past cooldown
    next_hit[0] = (0.95, 500.0, 300.0)
    now[0] += 0.2
    assert svc.scan(frame, seq=4, pose=("xysg", 2900.0, 3620.0)).triggered is False
    now[0] += 0.2
    res3 = svc.scan(frame, seq=5, pose=("xysg", 2900.0, 3620.0))
    assert res3.triggered is True
    assert res3.reason == "reinforced_confirm"

    # Outside map zone, at the reported screen spot (nx=0.05 -> x=57, ny=0.60 -> y=385), also requires 2 frames.
    now[0] += 20.0  # past cooldown
    next_hit[0] = (0.95, 57.0, 385.0)
    assert svc.scan(frame, seq=7, pose=("fls", 1000.0, 1000.0)).triggered is False
    now[0] += 0.2
    res_scr = svc.scan(frame, seq=8, pose=("fls", 1000.0, 1000.0))
    assert res_scr.triggered is True
    assert res_scr.reason == "reinforced_confirm"

    # Neighboring camp 200px away (> 90px tight radius) is NOT affected by FP zone: 1-frame immediate works!
    now[0] += 20.0
    next_hit[0] = (0.95, 600.0, 300.0)
    res_near = svc.scan(frame, seq=9, pose=("xysg", 3080.0, 3600.0))
    assert res_near.triggered is True
    assert res_near.reason == "immediate"

    # Outside both map and screen zones: score 0.95 still immediate-triggers on 1 frame!
    now[0] += 20.0
    next_hit[0] = (0.95, 600.0, 300.0)
    res_norm = svc.scan(frame, seq=10, pose=("fls", 1000.0, 1000.0))
    assert res_norm.triggered is True
    assert res_norm.reason == "immediate"
