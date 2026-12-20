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
