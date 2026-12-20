"""Detect enemy red/yellow attack flashes (ported from OK-AP combat_flash.py).

Resolution-independent: resizes any BGR/BGRA frame to 960x540 before HSV cross detection.
Returns "red" (dodge with Shift), "yellow" (parry with right-click), or None.
"""

from __future__ import annotations

import cv2
import numpy as np

_H_CLOSE = np.ones((1, 9), np.uint8)
_V_CLOSE = _H_CLOSE.T.copy()
_H_LONG = np.ones((1, 67), np.uint8)
_V_LONG = np.ones((65, 1), np.uint8)
_JOIN = np.ones((5, 5), np.uint8)


def _valid_frame(frame: object) -> bool:
    return (
        isinstance(frame, np.ndarray)
        and frame.ndim == 3
        and frame.shape[0] >= 36
        and frame.shape[1] >= 64
        and frame.shape[2] >= 3
    )


def _has_clipped_yellow_cross(mask: np.ndarray, x: int, y: int) -> bool:
    row = mask[max(0, y - 2):y + 3].max(axis=0)
    column = mask[:, max(0, x - 2):x + 3].max(axis=1)
    arms = (row[:x][::-1], row[x + 1:], column[:y][::-1], column[y + 1:])
    short = [arm for arm in arms if arm[23:63].sum() < 28]
    if not short:
        return True
    if len(short) != 1:
        return False
    arm = short[0]
    return len(arm) < 52 and (len(arm) < 8 or bool(arm[-4:].any()))


def _has_thin_arm(mask: np.ndarray, x: int, y: int) -> bool:
    top = max(0, y - 12)
    bottom = y + 13
    width = mask.shape[1]
    arms = ((max(0, x - 63), max(0, x - 23)), (min(width, x + 24), min(width, x + 64)))
    for start, stop in arms:
        if stop <= start:
            continue
        strip = mask[top:bottom, start:stop]
        on_axis = strip[max(0, y - 2) - top:y + 3 - top].any(axis=0)
        if np.count_nonzero(on_axis & (strip.sum(axis=0) <= 10)) >= 12:
            return True
    return False


def _has_cross(
    mask: np.ndarray,
    brightness: np.ndarray,
    *,
    allow_clipped: bool = False,
    center_bounds: tuple[int, int, int, int] | None = None,
) -> bool:
    horizontal = cv2.morphologyEx(cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _H_CLOSE), cv2.MORPH_OPEN, _H_LONG)
    vertical = cv2.morphologyEx(cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _V_CLOSE), cv2.MORPH_OPEN, _V_LONG)
    intersections = cv2.bitwise_and(cv2.dilate(horizontal, _JOIN), cv2.dilate(vertical, _JOIN))
    _, _, _, centers = cv2.connectedComponentsWithStats(intersections)
    for cx, cy in centers[1:]:
        x, y = round(cx), round(cy)
        if center_bounds is not None:
            x_min, x_max, y_min, y_max = center_bounds
            if not (x_min <= x < x_max and y_min <= y < y_max):
                continue
        if brightness[max(0, y - 8):y + 9, max(0, x - 8):x + 9].max() < 240:
            continue
        if 64 <= x < mask.shape[1] - 64 and 64 <= y < mask.shape[0] - 64:
            row = mask[y - 2:y + 3, x - 64:x + 64].max(axis=0)
            column = mask[y - 64:y + 64, x - 2:x + 3].max(axis=1)
            if min(row[:40].sum(), row[-40:].sum(), column[:40].sum(), column[-40:].sum()) < 28:
                continue
        elif not (allow_clipped and _has_clipped_yellow_cross(mask, x, y)):
            continue
        if _has_thin_arm(mask, x, y) and _has_thin_arm(mask.T, y, x):
            return True
    return False


def read_combat_flash(frame: np.ndarray | None) -> str | None:
    """Return 'red', 'yellow', or None for the current combat frame."""
    if not _valid_frame(frame):
        return None
    view = cv2.resize(frame[:, :, :3], (960, 540), interpolation=cv2.INTER_AREA)
    hue, saturation, brightness = cv2.split(cv2.cvtColor(view, cv2.COLOR_BGR2HSV))
    red = ((hue <= 12) | (hue >= 166)) & (saturation >= 58) & (brightness >= 150)
    if _has_cross(red.astype(np.uint8), brightness, center_bounds=(112, 851, 65, 485)):
        return "red"
    yellow = (hue >= 12) & (hue <= 39) & (saturation >= 30) & (brightness >= 151)
    if _has_cross(yellow.astype(np.uint8), brightness, allow_clipped=True):
        return "yellow"
    return None
