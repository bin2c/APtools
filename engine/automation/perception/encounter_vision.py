"""Read-only encounter perception: lock-on target markers, shiny badge, and skip button (APtools native CV)."""

from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np

from ..core.config_schema import default_store
from .combat_hud import CombatHud, crop_norm

_CANON_W = 960
_CANON_H = 540

# Precomputed polar sampling offsets (radius in canonical 960x540 pixels) for ring/ray checks.
_RING_ANGLES = np.linspace(0.0, 2.0 * math.pi, 16, endpoint=False, dtype=np.float32)
_INNER_RING_DX = np.rint(5.0 * np.cos(_RING_ANGLES)).astype(np.int32)
_INNER_RING_DY = np.rint(5.0 * np.sin(_RING_ANGLES)).astype(np.int32)
_OUTER_RING_DX = np.rint(10.5 * np.cos(_RING_ANGLES)).astype(np.int32)
_OUTER_RING_DY = np.rint(10.5 * np.sin(_RING_ANGLES)).astype(np.int32)


def _to_canon_bgr(frame: np.ndarray | None) -> np.ndarray | None:
    if frame is None or getattr(frame, "size", 0) == 0:
        return None
    if frame.ndim != 3 or frame.shape[2] < 3:
        return None
    bgr = frame[:, :, :3]
    if bgr.shape[1] == _CANON_W and bgr.shape[0] == _CANON_H:
        return bgr
    return cv2.resize(bgr, (_CANON_W, _CANON_H), interpolation=cv2.INTER_AREA)


def _check_four_star_tips(green_patch: np.ndarray, cx: int, cy: int) -> bool:
    """Confirm at least 3 of the 4 cardinal directions show a bright spike over flanking halo pixels."""
    spikes = 0
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        px, py = -dy, dx  # perpendicular unit vector
        deltas: list[float] = []
        for r in (3, 4, 5):
            ax, ay = cx + dx * r, cy + dy * r
            axis_val = float(max(
                green_patch[ay, ax],
                green_patch[ay + py, ax + px],
                green_patch[ay - py, ax - px],
            ))
            flank_a = 0.5 * (float(green_patch[ay + 2 * py, ax + 2 * px]) + float(green_patch[ay + 3 * py, ax + 3 * px]))
            flank_b = 0.5 * (float(green_patch[ay - 2 * py, ax - 2 * px]) + float(green_patch[ay - 3 * py, ax - 3 * px]))
            deltas.append(axis_val - max(flank_a, flank_b))
        if sum(deltas) / len(deltas) > 18.0:
            spikes += 1
    return spikes >= 3


def _verify_lock_star_at(view: np.ndarray, cx: int, cy: int) -> tuple[bool, float]:
    """Validate white center + crimson halo annulus + 4-way star spikes around (cx, cy)."""
    pad = 12
    x0, y0 = cx - pad, cy - pad
    x1, y1 = cx + pad + 1, cy + pad + 1
    if x0 < 0 or x1 > view.shape[1] or y1 > view.shape[0]:
        return False, 0.0
    if y0 < 0:
        crop = cv2.copyMakeBorder(view[0:y1, x0:x1], -y0, 0, 0, 0, cv2.BORDER_REPLICATE)
    else:
        crop = view[y0:y1, x0:x1]
    if crop.shape[:2] != (2 * pad + 1, 2 * pad + 1):
        return False, 0.0

    b = crop[:, :, 0].astype(np.int16)
    g = crop[:, :, 1].astype(np.int16)
    r = crop[:, :, 2].astype(np.int16)
    redness = r - np.maximum(g, (b + g) // 2)

    inner_x = pad + _INNER_RING_DX
    inner_y = pad + _INNER_RING_DY
    outer_x = pad + _OUTER_RING_DX
    outer_y = pad + _OUTER_RING_DY

    inner_red = redness[inner_y, inner_x]
    outer_red = redness[outer_y, outer_x]
    halo_ratio = float(np.mean(inner_red > 22))
    if halo_ratio < 0.68:
        return False, 0.0
    # Exclude warm yellow/orange glows where G significantly exceeds B in the halo ring.
    if float(np.median((g - b)[inner_y, inner_x])) > 26.0:
        return False, 0.0
    if float(np.median(inner_red) - np.median(outer_red)) <= 22.0:
        return False, 0.0
    if not _check_four_star_tips(g, pad, pad):
        return False, 0.0
    return True, round(halo_ratio, 4)


def _check_diagonal_arms(view: np.ndarray, cx: int, cy: int) -> bool:
    """Verify an expanded diagonal X-shaped white combat lock reticle with red backing."""
    rad = 9
    if cx < rad or cx + rad >= view.shape[1] or cy < rad or cy + rad >= view.shape[0]:
        return False
    patch = view[cy - rad : cy + rad + 1, cx - rad : cx + rad + 1].astype(np.int16)
    b, g, r = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]

    # Check both diagonal arms out to radius 7 for continuous bright white strokes.
    diag_hits = 0
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        arm_bright = 0
        for step in range(2, 8):
            py, px = rad + sy * step, rad + sx * step
            if min(int(b[py, px]), int(g[py, px]), int(r[py, px])) >= 175:
                arm_bright += 1
        if arm_bright >= 4:
            diag_hits += 1
    if diag_hits < 3:
        return False

    # Confirm crimson tint inside the surrounding reticle area and bright cardinal ticks.
    red_pixels = int(np.count_nonzero((r - g > 10) & (r - b > 12)))
    if red_pixels < 44:
        return False
    cardinal_peaks = (
        int(g[rad - 1 : rad + 2, 1:5].max()),
        int(g[1:5, rad - 1 : rad + 2].max()),
        int(g[rad - 1 : rad + 2, -5:-1].max()),
    )
    return min(cardinal_peaks) >= 185


def _verify_shiny_badge_candidate(view: np.ndarray, hsv: np.ndarray, cx: int, cy: int, scale: float) -> bool:
    """Verify a shiny Kibo indicator: cool violet-blue upper body over a warm golden lower base."""
    h_img, w_img = view.shape[:2]
    # Sample upper cool lavender/blue ear-body box and lower gold-amber base box.
    bx0 = max(0, int(round(cx - 14 * scale)))
    bx1 = min(w_img, int(round(cx + 2 * scale)))
    by0 = max(0, int(round(cy - 8 * scale)))
    by1 = min(h_img, int(round(cy + 8 * scale)))
    if bx1 - bx0 < 4 or by1 - by0 < 4:
        return False

    upper_hsv = hsv[by0:by1, bx0:bx1]
    u_h, u_s, u_v = upper_hsv[:, :, 0], upper_hsv[:, :, 1], upper_hsv[:, :, 2]
    cool_body = (u_h >= 96) & (u_h <= 165) & (u_s >= 18) & (u_v >= 150)
    if float(cool_body.mean()) < 0.25:
        return False

    gx0 = max(0, int(round(cx - 15 * scale)))
    gx1 = min(w_img, int(round(cx + 4 * scale)))
    gy0 = max(0, int(round(cy + 6 * scale)))
    gy1 = min(h_img, int(round(cy + 17 * scale)))
    if gx1 - gx0 < 4 or gy1 - gy0 < 3:
        return False

    lower_hsv = hsv[gy0:gy1, gx0:gx1]
    l_h, l_s, l_v = lower_hsv[:, :, 0], lower_hsv[:, :, 1], lower_hsv[:, :, 2]
    gold_base = (l_h >= 8) & (l_h <= 45) & (l_s >= 24) & (l_v >= 145)
    if float(gold_base.mean()) < 0.22:
        return False

    # Confirm a pale/white highlight sparkle exists between the cool body and golden rim.
    sx0 = max(0, int(round(cx - 8 * scale)))
    sx1 = min(w_img, int(round(cx + 1 * scale)))
    sy0 = max(0, int(round(cy - 1 * scale)))
    sy1 = min(h_img, int(round(cy + 7 * scale)))
    if sx1 <= sx0 or sy1 <= sy0:
        return False
    spark = hsv[sy0:sy1, sx0:sx1]
    pale = (spark[:, :, 1] <= 60) & (spark[:, :, 2] >= 190)
    if float(pale.mean()) < 0.16:
        return False

    # Reject large uniform violet/gold backgrounds by checking vertical color transition.
    seam_y0 = max(0, int(round(cy)))
    seam_y1 = min(h_img, int(round(cy + 20 * scale)))
    seam_x0 = max(0, int(round(cx - 11 * scale)))
    seam_x1 = min(w_img, int(round(cx + 2 * scale)))
    if seam_y1 - seam_y0 < 8 or seam_x1 - seam_x0 < 5:
        return False
    seam = hsv[seam_y0:seam_y1, seam_x0:seam_x1]
    sh, ss, sv = seam[:, :, 0], seam[:, :, 1], seam[:, :, 2]
    top_cool = ((sh >= 72) & (sh <= 155) & (ss >= 14) & (sv >= 170)).sum(axis=1)
    bot_gold = ((sh >= 8) & (sh <= 42) & (ss >= 35) & (sv >= 155)).sum(axis=1)
    mid = seam.shape[0] // 2
    return bool(int(top_cool[: max(2, mid + 2)].max()) >= 3 and int(bot_gold[max(1, mid - 2) :].max()) >= 3)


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

    def locate_lock_marker(self, frame: np.ndarray | None) -> tuple[bool, float, tuple[float, float] | None]:
        """Detect the white 4-point lock-on star with red halo and return normalized (nx, ny)."""
        view = _to_canon_bgr(frame)
        if view is None:
            return False, 0.0, None

        # Active combat region (excludes left/right/bottom HUD chrome).
        roi_x0, roi_x1, roi_y1 = 108, 850, 465
        field = view[:roi_y1, roi_x0:roi_x1]
        white_core = (
            (field[:, :, 0] >= 188)
            & (field[:, :, 1] >= 202)
            & (field[:, :, 2] >= 240)
        ).astype(np.uint8)
        # Mask top-left and top-right HUD corners while keeping top-center flying enemies.
        white_core[:48, : 215 - roi_x0] = 0
        white_core[:48, 605 - roi_x0 :] = 0

        n_labels, _, stats, centroids = cv2.connectedComponentsWithStats(white_core, connectivity=8)
        for idx in range(1, n_labels):
            bw = int(stats[idx, cv2.CC_STAT_WIDTH])
            bh = int(stats[idx, cv2.CC_STAT_HEIGHT])
            area = int(stats[idx, cv2.CC_STAT_AREA])
            if not (3 <= bw <= 11 and 3 <= bh <= 11 and 6 <= area <= 48):
                continue
            cx = int(round(centroids[idx][0])) + roi_x0
            cy = int(round(centroids[idx][1]))
            ok, score = _verify_lock_star_at(view, cx, cy)
            if ok:
                return True, score, (round(cx / _CANON_W, 4), round(cy / _CANON_H, 4))
        return False, 0.0, None

    def detect_lock_marker(self, frame: np.ndarray | None) -> tuple[bool, float]:
        """Detect the white 4-point lock-on star with red glow halo (resolution-independent)."""
        ok, score, _pos = self.locate_lock_marker(frame)
        return ok, score

    def detect_upper_lock_marker(self, frame: np.ndarray | None) -> bool:
        """Detect a lock-on star pinned near the top edge (e.g. flying enemies above a ledge)."""
        view = _to_canon_bgr(frame)
        if view is None:
            return False
        strip = np.zeros_like(view)
        strip[240:298, 215:605] = view[:58, 215:605]
        ok, _ = self.detect_lock_marker(strip)
        return bool(ok)

    def detect_combat_cross_lock(self, frame: np.ndarray | None) -> bool:
        return self.locate_combat_cross(frame) is not None

    def locate_combat_cross(self, frame: np.ndarray | None) -> tuple[float, float] | None:
        """Detect the expanded diagonal white cross lock reticle displayed during active combat."""
        view = _to_canon_bgr(frame)
        if view is None:
            return None
        roi_x0, roi_y0, roi_x1, roi_y1 = 108, 48, 850, 465
        field = view[roi_y0:roi_y1, roi_x0:roi_x1]
        bright = (
            (field[:, :, 0] >= 180)
            & (field[:, :, 1] >= 192)
            & (field[:, :, 2] >= 215)
        ).astype(np.uint8)
        n_labels, _, stats, centroids = cv2.connectedComponentsWithStats(bright, connectivity=8)
        for idx in range(1, n_labels):
            bw = int(stats[idx, cv2.CC_STAT_WIDTH])
            bh = int(stats[idx, cv2.CC_STAT_HEIGHT])
            area = int(stats[idx, cv2.CC_STAT_AREA])
            if not (10 <= bw <= 26 and 10 <= bh <= 26 and 20 <= area <= 220):
                continue
            cx = int(round(centroids[idx][0])) + roi_x0
            cy = int(round(centroids[idx][1])) + roi_y0
            if _check_diagonal_arms(view, cx, cy):
                return cx / _CANON_W, cy / _CANON_H
        return None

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
        """Detect shiny Kibo indicator badge (lavender/blue crown over gold base) in canonical space."""
        view = _to_canon_bgr(frame)
        if view is None or frame is None:
            return False, None
        fh, fw = frame.shape[:2]
        hsv = cv2.cvtColor(view, cv2.COLOR_BGR2HSV)
        h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        violet_seed = ((h_ch >= 124) & (h_ch <= 166) & (s_ch >= 20) & (v_ch >= 150)).astype(np.uint8)

        search_zones = (
            (20, 10, 120, 112, (0.62,)),
            (14, 12, 946, 518, (0.90, 1.12)),
        )
        for x0, y0, x1, y1, scales in search_zones:
            n_labels, _, stats, centroids = cv2.connectedComponentsWithStats(violet_seed[y0:y1, x0:x1], connectivity=8)
            for idx in range(1, n_labels):
                bw = int(stats[idx, cv2.CC_STAT_WIDTH])
                bh = int(stats[idx, cv2.CC_STAT_HEIGHT])
                area = int(stats[idx, cv2.CC_STAT_AREA])
                if not (2 <= bw <= 14 and 2 <= bh <= 16 and 4 <= area <= 110):
                    continue
                cx = int(round(x0 + centroids[idx][0]))
                cy = int(round(y0 + centroids[idx][1]))
                # Skip right-side party HUD column.
                if 912 <= cx <= 950 and 98 <= cy <= 268:
                    continue
                for sc in scales:
                    if _verify_shiny_badge_candidate(view, hsv, cx, cy, sc):
                        return True, (round(cx * fw / _CANON_W, 1), round(cy * fh / _CANON_H, 1))
        return False, None

    def detect_skip_button(self, frame: np.ndarray | None) -> tuple[bool, float]:
        if frame is None or frame.size == 0 or not self.skip_cfg:
            return False, 0.0
        crop = crop_norm(frame, self.skip_cfg["roi"])
        if crop.size == 0:
            return False, 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = (hsv[:, :, 1] <= float(self.skip_cfg.get("s_max", 70))) & (
            hsv[:, :, 2] >= float(self.skip_cfg.get("v_min", 205))
        )
        ratio = float(mask.mean())
        present = (
            ratio >= float(self.skip_cfg.get("min_ratio", 0.08))
            and ratio <= float(self.skip_cfg.get("max_ratio", 0.5))
        )
        return bool(present), ratio

    def detect_combat_target(self, frame: np.ndarray | None) -> dict:
        return self.combat.detect_combat_target(frame)

    def detect(self, frame: np.ndarray | None) -> EncounterSnapshot:
        lock, lock_ratio = self.detect_lock_marker(frame)
        skip, skip_ratio = self.detect_skip_button(frame)
        combat = self.detect_combat_target(frame)
        return EncounterSnapshot(
            lock,
            skip,
            skip,
            round(lock_ratio, 5),
            round(skip_ratio, 5),
            combat_target=bool(combat.get("present")),
        )
