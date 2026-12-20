"""Detect Tushan Xiaoyu's floating fan state (ported from OK-AP xiaoyu_fan.py).

Resolution-independent: crops the HUD-normalized 1920x1080 region (925, 420, 1535, 940)
and scales any frame to 1920x1080 before detection.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class FanReading:
    angle: float  # Single-side fan rib angle from vertical; ~60 deg when fully open.
    lit: bool

    @property
    def bonded(self) -> bool:
        return self.lit and self.angle <= 56


_ANGLES = np.arange(4, 65, 2)
_RADIANS = np.deg2rad(_ANGLES)[:, None]
_RADII = np.array([25, 30, 36, 42, 48, 52])


def _ray_offsets(normal_offset: int) -> tuple[np.ndarray, np.ndarray]:
    dx = np.sin(_RADIANS) * _RADII + np.cos(_RADIANS) * normal_offset
    dy = np.cos(_RADIANS) * _RADII - np.sin(_RADIANS) * normal_offset
    return np.rint(dx).astype(int), np.rint(dy).astype(int)


_SPOKES = tuple(_ray_offsets(offset) for offset in (-1, 0, 1, 4, 6))


def _valid_frame(frame: object) -> bool:
    return (
        isinstance(frame, np.ndarray)
        and frame.ndim == 3
        and frame.shape[0] >= 36
        and frame.shape[1] >= 64
        and frame.shape[2] >= 3
    )


def _hud_crop(frame: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> np.ndarray:
    h, w = frame.shape[:2]
    rx1, rx2 = max(0, int(round(x1 * w / 1920.0))), min(w, int(round(x2 * w / 1920.0)))
    ry1, ry2 = max(0, int(round(y1 * h / 1080.0))), min(h, int(round(y2 * h / 1080.0)))
    crop = frame[ry1:ry2, rx1:rx2, :3]
    target_w, target_h = x2 - x1, y2 - y1
    if crop.shape[1] != target_w or crop.shape[0] != target_h:
        crop = cv2.resize(crop, (target_w, target_h), interpolation=cv2.INTER_AREA if crop.shape[1] > target_w else cv2.INTER_LINEAR)
    return crop


def read_xiaoyu_fan(frame: np.ndarray | None) -> FanReading | None:
    if not _valid_frame(frame):
        return None
    region = _hud_crop(frame, 925, 420, 1535, 940)
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    white = cv2.inRange(hsv, np.array((0, 0, 195), dtype=np.uint8), np.array((180, 45, 255), dtype=np.uint8))
    _, _, stats, centers = cv2.connectedComponentsWithStats(white)
    if stats.shape[0] <= 1:
        return None
    x, y, w, h, area = stats[1:].T
    candidates = (
        (w >= 3) & (w <= 15) & (h >= 8) & (h <= 16)
        & (area >= 0.48 * w * h) & (area < 0.87 * w * h)
        & (x > 58) & (x + w < region.shape[1] - 58)
        & (y > 58) & (y + h + 2 < region.shape[0])
    )
    y, w, h = y[candidates], w[candidates], h[candidates]
    cx = np.rint(centers[1:, 0][candidates]).astype(int)
    cy = y + h + 1
    tip = y + h - 2
    leg = np.maximum(1, w // 4)
    shape = (
        (white[y + h // 2, cx] > 0) & (white[y - 1, cx] == 0)
        & (white[tip, cx] == 0) & (white[cy, cx] == 0)
        & ((white[tip, cx - leg] | white[tip, cx + leg]) > 0)
    )
    cx, cy = cx[shape], cy[shape]
    if not len(cx):
        return None

    brightness = region.min(axis=2).astype(np.float32)
    samples = [
        np.minimum(
            brightness[cy[:, None, None] - dy, cx[:, None, None] - dx],
            brightness[cy[:, None, None] - dy, cx[:, None, None] + dx],
        )
        for dx, dy in _SPOKES
    ]
    edge = np.maximum.reduce(samples[:3])
    outside = (samples[3] + samples[4]) / 2
    score = np.minimum(edge.mean(axis=2) - 184, (edge - outside).mean(axis=2))
    pivot, opening = np.unravel_index(score.argmax(), score.shape)
    if score[pivot, opening] < 32:
        return None

    angle = _ANGLES[opening]
    rays = np.deg2rad(angle * np.array([-0.45, 0, 0.45]))[:, None]
    radii = np.array([39, 45, 50, 53])
    px = cx[pivot] + np.rint(np.sin(rays) * radii).astype(int)
    py = cy[pivot] - np.rint(np.cos(rays) * radii).astype(int)
    b, g, r = region[py, px].astype(int).transpose(2, 0, 1)
    pink = (b > 162) & (r > 155) & (np.minimum(b, r) > g + 8)
    return FanReading(float(angle), int(np.count_nonzero(pink)) >= 7)
