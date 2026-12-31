"""Tests for APtools native red/yellow enemy attack telegraph detector."""

from __future__ import annotations

import cv2
import numpy as np

from engine.automation.perception.combat_flash import read_combat_flash


def _make_cross_frame(bgr: tuple[int, int, int], width: int = 1280, height: int = 720) -> np.ndarray:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    cx, cy = width // 2, height // 2
    arm = int(round(70 * width / 960.0))
    thick = max(2, int(round(3 * width / 960.0)))
    cv2.line(img, (cx - arm, cy), (cx + arm, cy), bgr, thick)
    cv2.line(img, (cx, cy - arm), (cx, cy + arm), bgr, thick)
    cv2.circle(img, (cx, cy), max(2, thick), (255, 255, 255), -1)
    return img


def test_read_combat_flash_blank_is_none():
    assert read_combat_flash(np.zeros((720, 1280, 3), dtype=np.uint8)) is None
    assert read_combat_flash(None) is None


def test_read_combat_flash_red_cross():
    # Pure bright red in BGR
    assert read_combat_flash(_make_cross_frame((20, 20, 255), 1280, 720)) == "red"
    # Works at 2560x1440 as well (resolution-independent)
    assert read_combat_flash(_make_cross_frame((20, 20, 255), 2560, 1440)) == "red"


def test_read_combat_flash_yellow_cross():
    # Pure bright yellow in BGR
    assert read_combat_flash(_make_cross_frame((20, 240, 255), 1920, 1080)) == "yellow"


def test_read_combat_flash_rejects_solid_ui_box():
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    cv2.rectangle(img, (540, 260), (740, 460), (20, 20, 255), -1)
    assert read_combat_flash(img) is None
