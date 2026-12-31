"""Tests for automatic party portrait detection (Ruby / Minamoto Chiyo / Tushan Xiaoyu)."""

from __future__ import annotations

import numpy as np

from engine.automation.perception.team_portraits import (
    PORTRAIT_SIZE,
    detect_slot_character,
    load_template_variants,
    load_templates,
)


def _paste_avatar_in_slot(spec: str, slot_index: int, width: int = 1920, height: int = 1080) -> np.ndarray:
    templates = load_templates()
    assert spec in templates, f"Missing avatar template for {spec}"
    _label, tpl = templates[spec]
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    left = round(1768 * width / 1920)
    top = round((215 + slot_index * 85) * height / 1080)
    size_w = round(PORTRAIT_SIZE * width / 1920)
    size_h = round(PORTRAIT_SIZE * height / 1080)
    import cv2
    resized = cv2.resize(tpl, (size_w, size_h), interpolation=cv2.INTER_LINEAR)
    frame[top:top + size_h, left:left + size_w] = resized
    return frame


def test_templates_loaded_for_all_three_characters():
    templates = load_templates()
    assert "char:ruby" in templates
    assert "char:minamoto_chiyo" in templates
    assert "char:tushan_xiaoyu" in templates


def test_detect_slot_character_exact_matches():
    for idx, spec in enumerate(("char:ruby", "char:minamoto_chiyo", "char:tushan_xiaoyu")):
        frame = _paste_avatar_in_slot(spec, idx, width=1920, height=1080)
        got_spec, got_label, score = detect_slot_character(frame, idx)
        assert got_spec == spec, (idx, spec, got_spec, score)
        assert got_label is not None
        assert score >= 0.85


def test_detect_slot_character_blank_is_none():
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    got_spec, got_label, score = detect_slot_character(frame, 0)
    assert got_spec is None
    assert got_label is None
    assert score == 0.0


def test_chiyo_hud_portrait_at_supported_scales():
    spec = "char:minamoto_chiyo"
    for width, height in ((1280, 720), (1920, 1080), (2560, 1440)):
        for slot_index in range(3):
            frame = _paste_avatar_in_slot(spec, slot_index, width, height)
            assert detect_slot_character(frame, slot_index)[0] == spec


def test_excluded_winner_does_not_promote_a_similar_character():
    spec = "char:minamoto_chiyo"
    frame = _paste_avatar_in_slot(spec, 0)
    chiyo = load_templates()[spec]
    similar = np.roll(chiyo[1], shift=2, axis=1)
    templates = {spec: chiyo, "char:ruby": ("Ruby", similar)}
    assert detect_slot_character(frame, 0, templates=templates, exclude_specs={spec})[0] is None
    assert detect_slot_character(frame, 0, templates=templates)[0] is None


def test_chiyo_live_hud_portrait_variant_wins_over_similar_characters():
    variants = load_template_variants()
    assert "char:minamoto_chiyo" in variants
    _label, tpl_list = variants["char:minamoto_chiyo"]
    assert len(tpl_list) >= 2, "Expected both primary and live HUD portrait variants for Minamoto Chiyo"
    live_tpl = tpl_list[-1]
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    left, top = 1768, 215
    frame[top:top + PORTRAIT_SIZE, left:left + PORTRAIT_SIZE] = live_tpl
    got_spec, got_label, score = detect_slot_character(frame, 0)
    assert got_spec == "char:minamoto_chiyo", (got_spec, got_label, score)
    assert got_label == "源千代"
    assert score >= 0.90
