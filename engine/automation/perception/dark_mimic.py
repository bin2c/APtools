"""Dark-element mimic chest (暗属性宝箱怪) overhead HP bar & emblem detector (APtools native CV).

Scans the central combat viewport for thin crimson overhead health bars paired with a
violet circular element emblem directly above the bar's left edge.
"""

from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np

# Normalized combat viewport (excludes outer HUD margins).
_VIEW_NORM = (0.0625, 0.0833, 0.9375, 0.8704)
_SCAN_W = 768
_SCAN_H = 432

# Dark-element violet badge HSV range (distinct from blue/thunder hues).
_VIOLET_H_MIN = 122
_VIOLET_H_MAX = 142
_VIOLET_S_MIN = 68
_VIOLET_V_MIN = 165


def _crop_box(frame: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> np.ndarray:
    h, w = frame.shape[:2]
    rx1 = max(0, min(w, int(round(x1 * w / 1920.0))))
    rx2 = max(0, min(w, int(round(x2 * w / 1920.0))))
    ry1 = max(0, min(h, int(round(y1 * h / 1080.0))))
    ry2 = max(0, min(h, int(round(y2 * h / 1080.0))))
    if rx2 <= rx1 or ry2 <= ry1:
        return np.zeros((1, 1, 3), dtype=np.uint8)
    patch = frame[ry1:ry2, rx1:rx2, :3]
    tw, th = max(1, x2 - x1), max(1, y2 - y1)
    if patch.shape[1] == tw and patch.shape[0] == th:
        return patch
    return cv2.resize(patch, (tw, th), interpolation=cv2.INTER_LINEAR)


def _verify_hp_bar_shading(strip: np.ndarray) -> bool:
    """Confirm overhead crimson bar has brighter upper highlight and deeper lower fill."""
    if strip.size == 0 or strip.shape[0] < 3 or strip.shape[1] < 12:
        return False
    b = strip[:, :, 0].astype(np.int16)
    g = strip[:, :, 1].astype(np.int16)
    r = strip[:, :, 2].astype(np.int16)

    crimson = (r >= 175) & ((r - g) >= 65) & (np.abs(g - b) <= 28)
    row_cover = crimson.mean(axis=1)
    active_rows = np.flatnonzero(row_cover >= 0.50)
    if active_rows.size < 2:
        return False

    top_band = strip[active_rows[: max(1, active_rows.size // 2)]]
    bot_band = strip[active_rows[active_rows.size // 2 :]]
    top_r = float(top_band[:, :, 2].mean())
    bot_r = float(bot_band[:, :, 2].mean())
    top_g = float(top_band[:, :, 1].mean())
    bot_g = float(bot_band[:, :, 1].mean())
    # Real enemy HP bars exhibit a lighter top specular edge over a deeper crimson lower half.
    return top_r >= 195.0 and (top_g > bot_g + 6.0 or top_r > bot_r + 10.0)


def _has_violet_emblem_above(frame: np.ndarray, left: int, top: int, right: int) -> bool:
    """Check for a circular dark-element violet badge with a bright inner glyph above the bar."""
    sx1 = max(0, left - 20)
    sy1 = max(0, top - 62)
    sx2 = min(right + 10, left + 62)
    if top - sy1 < 10 or sx2 - sx1 < 10:
        return False

    patch = _crop_box(frame, sx1, sy1, sx2, top)
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    violet = (
        (hue >= _VIOLET_H_MIN)
        & (hue <= _VIOLET_H_MAX)
        & (sat >= _VIOLET_S_MIN)
        & (val >= _VIOLET_V_MIN)
    ).astype(np.uint8)
    closed = cv2.morphologyEx(violet, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        diam = max(bw, bh)
        if not (8 <= diam <= 48) or min(bw, bh) < 0.65 * diam:
            continue
        area = cv2.contourArea(cnt)
        perim = cv2.arcLength(cnt, True)
        circularity = (4.0 * math.pi * area) / max(1.0, perim * perim)
        if circularity < 0.50:
            continue
        gap = patch.shape[0] - (y + bh)
        if not (1 <= gap <= 1.2 * diam):
            continue
        # Verify bright low-saturation icon glyph inside the circular emblem.
        iy1, iy2 = y + bh // 4, y + bh - bh // 4
        ix1, ix2 = x + bw // 4, x + bw - bw // 4
        if iy2 <= iy1 or ix2 <= ix1:
            continue
        glyph_ratio = float(((val[iy1:iy2, ix1:ix2] >= 170) & (sat[iy1:iy2, ix1:ix2] < 88)).mean())
        if glyph_ratio >= 0.15:
            return True
    return False


def detect_dark_mimic_bars(frame: Any) -> list[dict[str, Any]]:
    """Detect world-space red enemy health bars paired with a dark-element circular emblem."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] < 3 or frame.size == 0:
        return []
    fh, fw = frame.shape[:2]
    if fh < 240 or fw < 400:
        return []

    vx1 = int(round(_VIEW_NORM[0] * fw))
    vy1 = int(round(_VIEW_NORM[1] * fh))
    vx2 = int(round(_VIEW_NORM[2] * fw))
    vy2 = int(round(_VIEW_NORM[3] * fh))
    view = cv2.resize(frame[vy1:vy2, vx1:vx2, :3], (_SCAN_W, _SCAN_H), interpolation=cv2.INTER_AREA)

    b = view[:, :, 0].astype(np.int16)
    g = view[:, :, 1].astype(np.int16)
    r = view[:, :, 2].astype(np.int16)
    crimson = ((r >= 175) & ((r - np.maximum(g, b)) >= 92) & (np.abs(g - b) <= 34)).astype(np.uint8)
    bars = cv2.morphologyEx(crimson, cv2.MORPH_OPEN, np.ones((1, 7), np.uint8))

    n_labels, _, stats, _ = cv2.connectedComponentsWithStats(bars, connectivity=8)
    hits: list[dict[str, Any]] = []
    scale_x = (1920.0 * (_VIEW_NORM[2] - _VIEW_NORM[0])) / _SCAN_W
    scale_y = (1080.0 * (_VIEW_NORM[3] - _VIEW_NORM[1])) / _SCAN_H
    origin_x = 1920.0 * _VIEW_NORM[0]
    origin_y = 1080.0 * _VIEW_NORM[1]

    for idx in range(1, n_labels):
        sx, sy, sw, sh, area = stats[idx]
        if sw < 12 or sw > 210 or sh < 2 or sh > 14 or area < 20:
            continue
        if sw / float(max(1, sh)) < 3.0:
            continue
        left = int(round(origin_x + sx * scale_x))
        top = int(round(origin_y + sy * scale_y))
        right = int(round(origin_x + (sx + sw) * scale_x))
        bottom = int(round(origin_y + (sy + sh) * scale_y))
        if right - left < 24 or bottom - top < 4:
            continue
        strip = _crop_box(frame, left, max(0, top - 2), right, min(1080, bottom + 2))
        if not _verify_hp_bar_shading(strip):
            continue
        if _has_violet_emblem_above(frame, left, top, right):
            hits.append(
                {
                    "bar": (left, top, right, bottom),
                    "cx": (left + right) / 2.0 / 1920.0,
                    "cy": (top + bottom) / 2.0 / 1080.0,
                }
            )
    return hits


def detect_crimson_enemy_bars(frame: Any) -> list[dict[str, Any]]:
    """Detect world-space crimson enemy overhead health bars in the central viewport,
    even when the element emblem above the bar is off-angle or occluded by VFX."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] < 3 or frame.size == 0:
        return []
    fh, fw = frame.shape[:2]
    if fh < 240 or fw < 400:
        return []

    vx1 = int(round(_VIEW_NORM[0] * fw))
    vy1 = int(round(_VIEW_NORM[1] * fh))
    vx2 = int(round(_VIEW_NORM[2] * fw))
    vy2 = int(round(_VIEW_NORM[3] * fh))
    view = cv2.resize(frame[vy1:vy2, vx1:vx2, :3], (_SCAN_W, _SCAN_H), interpolation=cv2.INTER_AREA)

    b = view[:, :, 0].astype(np.int16)
    g = view[:, :, 1].astype(np.int16)
    r = view[:, :, 2].astype(np.int16)
    crimson = ((r >= 175) & ((r - np.maximum(g, b)) >= 92) & (np.abs(g - b) <= 34)).astype(np.uint8)
    bars = cv2.morphologyEx(crimson, cv2.MORPH_OPEN, np.ones((1, 7), np.uint8))

    n_labels, _, stats, _ = cv2.connectedComponentsWithStats(bars, connectivity=8)
    hits: list[dict[str, Any]] = []
    scale_x = (1920.0 * (_VIEW_NORM[2] - _VIEW_NORM[0])) / _SCAN_W
    scale_y = (1080.0 * (_VIEW_NORM[3] - _VIEW_NORM[1])) / _SCAN_H
    origin_x = 1920.0 * _VIEW_NORM[0]
    origin_y = 1080.0 * _VIEW_NORM[1]

    for idx in range(1, n_labels):
        sx, sy, sw, sh, area = stats[idx]
        if sw < 14 or sw > 210 or sh < 2 or sh > 14 or area < 24:
            continue
        if sw / float(max(1, sh)) < 3.2:
            continue
        left = int(round(origin_x + sx * scale_x))
        top = int(round(origin_y + sy * scale_y))
        right = int(round(origin_x + (sx + sw) * scale_x))
        bottom = int(round(origin_y + (sy + sh) * scale_y))
        if right - left < 28 or bottom - top < 4:
            continue
        strip = _crop_box(frame, left, max(0, top - 2), right, min(1080, bottom + 2))
        if _verify_hp_bar_shading(strip):
            hits.append(
                {
                    "bar": (left, top, right, bottom),
                    "cx": (left + right) / 2.0 / 1920.0,
                    "cy": (top + bottom) / 2.0 / 1080.0,
                }
            )
    return hits


def has_dark_mimic(frame: Any) -> bool:
    """Return True iff at least one dark-element mimic enemy health bar is visible."""
    return bool(detect_dark_mimic_bars(frame))


def has_mimic_or_enemy(
    frame: Any,
    *,
    mount_vision: Any = None,
    combat_hud: Any = None,
    encounter: Any = None,
) -> tuple[bool, str]:
    """Multi-signal mimic chest detector:
    1) 'dark_mimic'    — exact crimson HP bar + dark-element violet badge (1-frame trigger)
    2) 'enemy_hp_bar'  — crimson world-space enemy HP bar with specular highlight
    3) 'combat_hud'    — active combat HUD / Boss bar / nameplate triggered right after opening chest
    4) 'target_lock'   — active lock-on star/cross reticle acquired via middle-click probe
    """
    if frame is None:
        return False, ""
    if has_dark_mimic(frame):
        return True, "dark_mimic"
    if detect_crimson_enemy_bars(frame):
        return True, "enemy_hp_bar"
    if mount_vision is not None and hasattr(mount_vision, "detect"):
        try:
            snap = mount_vision.detect(frame)
            if bool(getattr(snap, "combat_screen", False)) or bool(getattr(snap, "boss_hp", False)):
                return True, "combat_hud"
        except Exception:
            pass
    if combat_hud is not None and hasattr(combat_hud, "detect"):
        try:
            snap = combat_hud.detect(frame, update_streak=False)
            boss = getattr(snap, "boss", {}) or {}
            boss_up = bool(boss.get("present") or boss.get("visible"))
            if boss_up and float(boss.get("hp_ratio") or 0.0) > 0.01:
                return True, "combat_hud"
            if hasattr(combat_hud, "detect_combat_target"):
                tgt = combat_hud.detect_combat_target(frame)
                if isinstance(tgt, dict):
                    if bool(tgt.get("present")):
                        return True, "combat_hud"
                elif bool(tgt):
                    return True, "combat_hud"
        except Exception:
            pass
    if encounter is not None and hasattr(encounter, "detect_any_target_lock"):
        try:
            if bool(encounter.detect_any_target_lock(frame, in_battle=True)):
                return True, "target_lock"
        except Exception:
            pass
    return False, ""
