"""Read-only encounter perception: red lock-on star marker and cutscene skip button."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from ..core.config_schema import default_store
from .combat_hud import CombatHud, crop_norm

_LOCK_VIEW_W = 960
_LOCK_VIEW_H = 540
_LOCK_Y, _LOCK_X = np.ogrid[-11:12, -11:12]
_LOCK_RADIUS2 = _LOCK_X ** 2 + _LOCK_Y ** 2
_LOCK_HALO = (_LOCK_RADIUS2 >= 9) & (_LOCK_RADIUS2 <= 49)
_LOCK_OUTSIDE = _LOCK_RADIUS2 >= 100


def _has_lock_star_rays(green: np.ndarray) -> bool:
    """Four white star tips must stand out above the red halo on at least 3 sides."""
    rays = 0
    for turns in range(4):
        tip = np.rot90(green, turns)[6:9]
        center = tip[:, 10:13].max(axis=1)
        sides = np.maximum(tip[:, 8:10].mean(axis=1), tip[:, 13:15].mean(axis=1))
        if float(np.mean(center - sides)) > 20.0:
            rays += 1
    return rays >= 3


def _in_range_u8(image: np.ndarray, lower: tuple[int, int, int], upper: tuple[int, int, int]) -> np.ndarray:
    return cv2.inRange(image, np.array(lower, dtype=np.uint8), np.array(upper, dtype=np.uint8))


def _compact_shiny_badge_body(hsv: np.ndarray, x: int, y: int, scale: float) -> bool:
    """Both ears and body form a bounded blue-purple silhouette above the gold base."""
    cx, cy = x - int(round(4 * scale)), y + int(round(2 * scale))
    r = max(1, int(round(3 * scale)))
    if cy - r < 0 or cx - r < 0 or cy + r + 1 > hsv.shape[0] or cx + r + 1 > hsv.shape[1]:
        return False
    centre = hsv[cy - r:cy + r + 1, cx - r:cx + r + 1]
    violet = _in_range_u8(centre, (110, 16, 145), (155, 255, 255))
    if np.count_nonzero(violet) < 0.60 * violet.size:
        return False
    radius = int(round(22 * scale))
    left, top = max(0, x - radius), max(0, y - radius)
    crop = hsv[top:min(hsv.shape[0], y + radius + 1), left:min(hsv.shape[1], x + radius + 1)]
    cool = _in_range_u8(crop, (94, 16, 145), (169, 255, 255))
    for bx, by, width, height, area in cv2.connectedComponentsWithStats(cool)[2][1:]:
        dx, dy = bx + left - x, by + top - y
        if (-18 * scale <= dx <= -5 * scale and -12 * scale <= dy <= -scale
                and -scale <= dx + width <= 9 * scale and 5 * scale <= dy + height <= 17 * scale
                and area >= 0.42 * width * height):
            return True
    return False


def _shiny_badge_rim(view: np.ndarray, x: int, y: int) -> bool:
    """Check lower-left gold glint and cool-to-amber seam above the badge base."""
    h, w = view.shape[:2]
    scale = 0.65 if x < 119 and y < 111 else 1.0
    glint = view[min(h, y + int(round(7 * scale))):min(h, y + int(round(15 * scale))),
                 max(0, x - int(round(17 * scale))):max(0, x - int(round(9 * scale)))]
    if not glint.size:
        return False
    gold = _in_range_u8(cv2.cvtColor(glint, cv2.COLOR_BGR2HSV), (8, 18, 145), (46, 188, 255))
    if np.count_nonzero(gold) < 0.15 * gold.size:
        return False
    body = view[max(0, y - int(round(6 * scale))):min(h, y + int(round(9 * scale))),
                max(0, x - int(round(14 * scale))):min(w, x + 1)]
    if not body.size:
        return False
    blue = _in_range_u8(cv2.cvtColor(body, cv2.COLOR_BGR2HSV), (97, 22, 175), (149, 195, 255))
    if np.count_nonzero(blue) < 0.20 * blue.size:
        return False
    patch = view[max(0, y):min(h, y + 21), max(0, x - 11):min(w, x + 2)]
    if patch.shape[0] < 10 or patch.shape[1] < 6:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    cool = (hue >= 69) & (hue <= 118) & (sat >= 12) & (val >= 205)
    amber = (hue >= 8) & (hue <= 38) & (sat >= 40) & (val >= 165)
    cool_rows = cool.sum(axis=1)
    amber_rows = amber.sum(axis=1)
    has_seam = False
    for row in range(5, len(patch) - 3):
        if amber_rows[row] >= 4 and max(cool_rows[row - 4:row]) >= 4:
            has_seam = True
            if min(amber_rows[row + 2:min(row + 7, len(patch))]) <= 2:
                return True
    cx, cy = x - 3, y + 2
    if has_seam and 27 <= cx < w - 27 and 27 <= cy < h - 27:
        ring = cv2.cvtColor(view[cy - 27:cy + 28, cx - 27:cx + 28], cv2.COLOR_BGR2HSV)
        ring_gold = _in_range_u8(ring, (8, 12, 142), (46, 204, 255))
        angles = np.arange(24) * (2 * np.pi / 24)
        radii = np.arange(14, 27)[:, None]
        rows = np.rint(27 + radii * np.sin(angles)).astype(int)
        cols = np.rint(27 + radii * np.cos(angles)).astype(int)
        gold_polar = ring_gold[rows, cols] != 0
        return bool(np.any((gold_polar[:-6] & ~gold_polar[6:]).sum(axis=1) >= 18))
    return False


@dataclass
class EncounterSnapshot:
    lock_marker: bool
    skip_button: bool
    cutscene: bool
    lock_ratio: float = 0.0
    skip_ratio: float = 0.0
    combat_target: bool = False


class EncounterVision:
    def __init__(self, nav_config: dict | None = None, *, combat_hud: CombatHud | None = None):
        nav = nav_config or default_store().load("navigation")
        cfg = nav.get("encounter", {})
        self.lock_cfg: dict = cfg.get("lock_marker", {})
        self.skip_cfg: dict = cfg.get("skip_button", {})
        self.combat = combat_hud or CombatHud()

    def detect_lock_marker(self, frame: np.ndarray | None) -> tuple[bool, float]:
        """Detect the real white 4-point lock-on star with red glow halo (resolution-independent)."""
        if frame is None or frame.size == 0:
            return False, 0.0
        bgr = frame[:, :, :3] if frame.ndim == 3 and frame.shape[2] >= 3 else frame
        if bgr.ndim != 3 or bgr.shape[2] < 3:
            return False, 0.0
        if bgr.shape[1] == _LOCK_VIEW_W and bgr.shape[0] == _LOCK_VIEW_H:
            view = bgr
        else:
            view = cv2.resize(bgr, (_LOCK_VIEW_W, _LOCK_VIEW_H), interpolation=cv2.INTER_AREA)
        field = view[:465, 108:850]
        white = cv2.inRange(
            field,
            np.array((189, 205, 245), dtype=np.uint8),
            np.array((255, 255, 255), dtype=np.uint8),
        )
        # Exclude top flanking HUD icons while keeping flying targets near the top center.
        white[:48, :215 - 108] = 0
        white[:48, 605 - 108:] = 0
        _, _, stats, centers = cv2.connectedComponentsWithStats(white)
        best_score = 0.0
        for (_, _, w, h, area), (cx, cy) in zip(stats[1:], centers[1:]):
            if not (3 <= w <= 10 and 3 <= h <= 10 and 7 <= area <= 42):
                continue
            x, y = int(round(cx)) + 108, int(round(cy))
            if x < 11 or x + 12 > _LOCK_VIEW_W or y + 12 > _LOCK_VIEW_H:
                continue
            patch = view[max(y - 11, 0):y + 12, x - 11:x + 12]
            if y < 11:
                patch = cv2.copyMakeBorder(patch, 11 - y, 0, 0, 0, cv2.BORDER_REPLICATE)
            if patch.shape[:2] != (23, 23):
                continue
            b, g, r = patch.astype(np.int16).transpose(2, 0, 1)
            red = r - np.maximum((b + g) // 2, g)
            halo = red[_LOCK_HALO]
            halo_cov = float(np.mean(halo > 22))
            if halo_cov < 0.70 or float(np.median((g - b)[_LOCK_HALO])) > 26.0:
                continue
            contrast = float(np.median(halo) - np.median(red[_LOCK_OUTSIDE]))
            if contrast > 24.0 and _has_lock_star_rays(g):
                best_score = max(best_score, round(halo_cov, 4))
                return True, best_score
        return False, 0.0

    def detect_upper_lock_marker(self, frame: np.ndarray | None) -> bool:
        """Detect a lock-on star pinned near the top edge (e.g. flying butterfly above a cliff)."""
        if frame is None or frame.size == 0:
            return False
        bgr = frame[:, :, :3] if frame.ndim == 3 and frame.shape[2] >= 3 else frame
        if bgr.ndim != 3 or bgr.shape[2] < 3:
            return False
        view = bgr if (bgr.shape[1] == _LOCK_VIEW_W and bgr.shape[0] == _LOCK_VIEW_H) else cv2.resize(
            bgr, (_LOCK_VIEW_W, _LOCK_VIEW_H), interpolation=cv2.INTER_AREA
        )
        sample = np.zeros_like(view)
        sample[240:298, 215:605] = view[:58, 215:605]
        ok, _ = self.detect_lock_marker(sample)
        return bool(ok)

    def detect_combat_cross_lock(self, frame: np.ndarray | None) -> bool:
        """Detect the expanded white diagonal cross lock marker that replaces the small red star during battle."""
        if frame is None or frame.size == 0:
            return False
        bgr = frame[:, :, :3] if frame.ndim == 3 and frame.shape[2] >= 3 else frame
        if bgr.ndim != 3 or bgr.shape[2] < 3:
            return False
        view = bgr if (bgr.shape[1] == _LOCK_VIEW_W and bgr.shape[0] == _LOCK_VIEW_H) else cv2.resize(
            bgr, (_LOCK_VIEW_W, _LOCK_VIEW_H), interpolation=cv2.INTER_AREA
        )
        field = view[48:465, 108:850]
        bright = cv2.inRange(field, np.array((177, 190, 213), dtype=np.uint8), np.array((255, 255, 255), dtype=np.uint8))
        kernel = np.eye(17, dtype=np.uint8)
        expand = np.ones((3, 3), dtype=np.uint8)
        l1 = cv2.dilate(cv2.morphologyEx(bright, cv2.MORPH_OPEN, kernel), expand)
        l2 = cv2.dilate(cv2.morphologyEx(bright, cv2.MORPH_OPEN, kernel[:, ::-1].copy()), expand)
        _, _, blobs, centers = cv2.connectedComponentsWithStats(l1 & l2)
        for (_, _, w, h, area), (cx, cy) in zip(blobs[1:], centers[1:]):
            if not (3 <= w <= 14 and 3 <= h <= 14 and 9 <= area <= 100):
                continue
            x, y = int(round(cx)) + 108, int(round(cy)) + 48
            if y < 9 or y + 10 > _LOCK_VIEW_H or x < 9 or x + 10 > _LOCK_VIEW_W:
                continue
            patch = view[y - 9:y + 10, x - 9:x + 10].astype(np.int16)
            b, g, r = patch.transpose(2, 0, 1)
            if (int(np.count_nonzero((r - g > 10) & (r - b > 12))) >= 48
                    and min(int(g[8:11, 1:5].max()), int(g[1:5, 8:11].max()), int(g[8:11, 14:18].max())) >= 190):
                return True
        return False

    def detect_any_target_lock(self, frame: np.ndarray | None, *, in_battle: bool = False) -> bool:
        """Unified target lock check: standard star, top-edge flying star, or combat diagonal cross."""
        ok, _ = self.detect_lock_marker(frame)
        if ok:
            return True
        if self.detect_upper_lock_marker(frame):
            return True
        if in_battle and self.detect_combat_cross_lock(frame):
            return True
        return False

    def detect_shiny_kibo_badge(self, frame: np.ndarray | None) -> tuple[bool, tuple[float, float] | None]:
        """Detect OK-AP style shiny Kibo badge (blue-purple ears + gold base + glint) in 960x540 space."""
        if frame is None or frame.size == 0:
            return False, None
        bgr = frame[:, :, :3] if frame.ndim == 3 and frame.shape[2] >= 3 else frame
        if bgr.ndim != 3 or bgr.shape[2] < 3:
            return False, None
        fh, fw = bgr.shape[:2]
        view = bgr if (fw == _LOCK_VIEW_W and fh == _LOCK_VIEW_H) else cv2.resize(
            bgr, (_LOCK_VIEW_W, _LOCK_VIEW_H), interpolation=cv2.INTER_AREA
        )
        hsv = cv2.cvtColor(view, cv2.COLOR_BGR2HSV)
        purple = _in_range_u8(hsv, (128, 18, 150), (167, 163, 255))
        blue = _in_range_u8(hsv, (99, 17, 166), (128, 174, 255))
        gold = _in_range_u8(hsv, (11, 24, 145), (46, 177, 255))
        pale = _in_range_u8(hsv, (0, 0, 193), (179, 57, 255))
        for x0, y0, x1, y1, scales in (
            (21, 11, 119, 111, (0.55, 0.70)),
            (14, 12, 947, 519, (0.85, 1.0, 1.18)),
        ):
            components = cv2.connectedComponentsWithStats(purple[y0:y1, x0:x1])
            for (_, _, w, h, area), (cx, cy) in zip(components[2][1:], components[3][1:]):
                if not (2 <= w <= 13 and 2 <= h <= 16 and 4 <= area <= 100):
                    continue
                x, y = int(round(x0 + cx)), int(round(y0 + cy))
                # Exclude right-side party slot badges.
                if 914 <= x <= 948 and 100 <= y <= 265:
                    continue
                for scale in scales:
                    r = max(1, int(round(2 * scale)))

                    def ink(mask: np.ndarray, dx: float, dy: float) -> float:
                        px, py = int(round(x + dx * scale)), int(round(y + dy * scale))
                        sub = mask[max(0, py - r):py + r + 1, max(0, px - r):px + r + 1]
                        return float(sub.mean() / 255.0) if sub.size else 0.0

                    if (ink(blue, -5, -1) > 0.40 and ink(blue, -8, -5) > 0.24
                            and ink(blue, -4, 6) > 0.36 and ink(gold, -4, 12) > 0.38
                            and ink(pale, -4, 3) > 0.22 and ink(gold, 4, -4) > 0.10
                            and _compact_shiny_badge_body(hsv, x, y, scale)
                            and _shiny_badge_rim(view, x, y)):
                        return True, (round(x * fw / _LOCK_VIEW_W, 1), round(y * fh / _LOCK_VIEW_H, 1))
        return False, None

    def detect_skip_button(self, frame: np.ndarray | None) -> tuple[bool, float]:
        if frame is None or frame.size == 0 or not self.skip_cfg:
            return False, 0.0
        crop = crop_norm(frame, self.skip_cfg["roi"])
        if crop.size == 0:
            return False, 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = (hsv[:, :, 1] <= float(self.skip_cfg.get("s_max", 70))) & (hsv[:, :, 2] >= float(self.skip_cfg.get("v_min", 205)))
        ratio = float(mask.mean())
        present = (ratio >= float(self.skip_cfg.get("min_ratio", 0.08))
                   and ratio <= float(self.skip_cfg.get("max_ratio", 0.5)))
        return bool(present), ratio

    def detect_combat_target(self, frame: np.ndarray | None) -> dict:
        return self.combat.detect_combat_target(frame)

    def detect(self, frame: np.ndarray | None) -> EncounterSnapshot:
        lock, lock_ratio = self.detect_lock_marker(frame)
        skip, skip_ratio = self.detect_skip_button(frame)
        combat = self.detect_combat_target(frame)
        return EncounterSnapshot(lock, skip, skip, round(lock_ratio, 5), round(skip_ratio, 5),
                                 combat_target=bool(combat.get("present")))
