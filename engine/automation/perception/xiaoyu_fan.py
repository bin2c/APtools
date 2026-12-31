"""Tushan Xiaoyu floating fan gauge perception (APtools native CV).

Locates the fan pivot ornament inside the character-side HUD crop and performs
symmetric polar-sector edge & magenta-glow sampling to estimate opening angle
and bonded state. Resolution-independent across 16:9 displays.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

# Normalized viewport region covering the character-side floating fan indicator.
_ROI_NORM = (0.48, 0.39, 0.80, 0.87)
_CANON_W = 480
_CANON_H = 408

_SCAN_ANGLES = np.arange(6, 66, 2, dtype=np.float32)
_RAD_RING = np.array([20, 25, 30, 35, 40], dtype=np.float32)
_GLOW_RING = np.array([30, 35, 40, 43], dtype=np.float32)


@dataclass(frozen=True)
class FanReading:
    """Detected floating fan opening state."""

    angle: float  # Half-opening angle in degrees from vertical (~60 deg when fully spread).
    lit: bool

    @property
    def bonded(self) -> bool:
        return self.lit and self.angle <= 56.0


def _valid_frame(frame: object) -> bool:
    return (
        isinstance(frame, np.ndarray)
        and frame.ndim == 3
        and frame.shape[0] >= 36
        and frame.shape[1] >= 64
        and frame.shape[2] >= 3
    )


def _crop_normalized(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    x1 = max(0, int(round(_ROI_NORM[0] * w)))
    y1 = max(0, int(round(_ROI_NORM[1] * h)))
    x2 = min(w, int(round(_ROI_NORM[2] * w)))
    y2 = min(h, int(round(_ROI_NORM[3] * h)))
    patch = frame[y1:y2, x1:x2, :3]
    if patch.size == 0:
        return np.zeros((_CANON_H, _CANON_W, 3), dtype=np.uint8)
    interp = cv2.INTER_AREA if patch.shape[1] > _CANON_W else cv2.INTER_LINEAR
    return cv2.resize(patch, (_CANON_W, _CANON_H), interpolation=interp)


def _find_pivot_candidates(bgr: np.ndarray) -> list[tuple[int, int]]:
    """Find bright low-chroma vertical ornament pins that anchor the bottom of the fan."""
    min_c = bgr.min(axis=2)
    max_c = bgr.max(axis=2)
    ivory = ((min_c >= 195) & ((max_c - min_c) <= 45)).astype(np.uint8)
    contours, _ = cv2.findContours(ivory, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h_img, w_img = ivory.shape
    pivots: list[tuple[int, int]] = []
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if not (2 <= bw <= 13 and 6 <= bh <= 14):
            continue
        if x < 46 or x + bw >= w_img - 46 or y < 46 or y + bh + 2 >= h_img:
            continue
        fill = cv2.contourArea(cnt) / float(max(1, bw * bh))
        if not (0.45 <= fill <= 0.88):
            continue
        cx = x + bw // 2
        cy = y + bh + 1
        # Ornament pin is bright in its middle, open above, and notched directly at its base.
        if ivory[y + bh // 2, cx] == 0 or ivory[y - 1, cx] > 0 or ivory[cy, cx] > 0:
            continue
        pivots.append((cx, cy))
    return pivots


def _score_fan_opening(luma: np.ndarray, cx: int, cy: int) -> tuple[float, float]:
    """Evaluate symmetric rib contrast over _SCAN_ANGLES and return (best_score, best_angle)."""
    best_score = -1e9
    best_angle = 0.0
    rads = np.deg2rad(_SCAN_ANGLES)
    for deg, rad in zip(_SCAN_ANGLES, rads):
        sin_a = float(np.sin(rad))
        cos_a = float(np.cos(rad))
        # Rib line (normal=0) vs outer dark margin (normal=+4px).
        lx = np.rint(cx - sin_a * _RAD_RING).astype(np.int32)
        rx = np.rint(cx + sin_a * _RAD_RING).astype(np.int32)
        ry = np.rint(cy - cos_a * _RAD_RING).astype(np.int32)

        olx = np.rint(cx - sin_a * _RAD_RING - cos_a * 4.0).astype(np.int32)
        orx = np.rint(cx + sin_a * _RAD_RING + cos_a * 4.0).astype(np.int32)
        ory = np.rint(cy - cos_a * _RAD_RING + sin_a * 4.0).astype(np.int32)

        rib = np.minimum(luma[ry, lx], luma[ry, rx])
        outer = np.minimum(luma[ory, olx], luma[ory, orx])
        contrast = float(np.mean(rib - outer))
        bright_margin = float(np.mean(rib)) - 185.0
        score = min(contrast, bright_margin)
        if score > best_score:
            best_score = score
            best_angle = float(deg)
    return best_score, best_angle


def _is_sector_glowing(bgr: np.ndarray, cx: int, cy: int, angle_deg: float) -> bool:
    """Check whether the interior fan sector exhibits pink/magenta bonded luminescence."""
    sub_angles = np.deg2rad(angle_deg * np.array([-0.45, 0.0, 0.45], dtype=np.float32))
    hits = 0
    for rad in sub_angles:
        px = np.rint(cx + np.sin(rad) * _GLOW_RING).astype(np.int32)
        py = np.rint(cy - np.cos(rad) * _GLOW_RING).astype(np.int32)
        samples = bgr[py, px].astype(np.int16)
        b_ch, g_ch, r_ch = samples[:, 0], samples[:, 1], samples[:, 2]
        magenta = (b_ch > 160) & (r_ch > 155) & (np.minimum(b_ch, r_ch) > g_ch + 8)
        hits += int(np.count_nonzero(magenta))
    return hits >= 7


def read_xiaoyu_fan(frame: np.ndarray | None) -> FanReading | None:
    """Read Tushan Xiaoyu's floating fan angle and bonded glow state from a BGR/BGRA frame."""
    if not _valid_frame(frame):
        return None
    assert frame is not None
    roi = _crop_normalized(frame)
    pivots = _find_pivot_candidates(roi)
    if not pivots:
        return None

    luma = roi.min(axis=2).astype(np.float32)
    best: tuple[float, float, int, int] | None = None
    for cx, cy in pivots:
        score, angle = _score_fan_opening(luma, cx, cy)
        if best is None or score > best[0]:
            best = (score, angle, cx, cy)

    if best is None or best[0] < 32.0:
        return None

    _, angle, cx, cy = best
    lit = _is_sector_glowing(roi, cx, cy, angle)
    return FanReading(angle=angle, lit=lit)
