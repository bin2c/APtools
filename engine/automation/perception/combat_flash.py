"""Enemy red/yellow attack telegraph flare detector (APtools native CV).

Uses bright specular-core localization followed by orthogonal-ray vs diagonal-sector
contrast scoring in BGR space at a canonical 640x360 working resolution.
Returns "red" (dodge), "yellow" (parry), or None.
"""

from __future__ import annotations

import cv2
import numpy as np

_WORK_W = 640
_WORK_H = 360
# Inner viewport margins for red flashes (avoids HUD edges while keeping center combat clear).
_RED_BOUNDS = (64, 576, 36, 324)
# Radial offsets along the four cross arms in 640x360 space.
_ARM_RADII = np.arange(8, 44, 2, dtype=np.int32)
# Mid-radius offsets on the 45-degree diagonals used to reject solid bright blobs.
_DIAG_RADII = np.arange(14, 34, 4, dtype=np.int32)


def _is_valid_bgr(frame: object) -> bool:
    return (
        isinstance(frame, np.ndarray)
        and frame.ndim == 3
        and frame.shape[0] >= 36
        and frame.shape[1] >= 64
        and frame.shape[2] >= 3
    )


def _ray_coverage(mask: np.ndarray, cx: int, cy: int, dx: int, dy: int) -> tuple[float, bool]:
    """Return (hit_ratio, was_clipped) along a thick +/-1px ray from (cx, cy)."""
    h, w = mask.shape
    xs = cx + dx * _ARM_RADII
    ys = cy + dy * _ARM_RADII
    in_bounds = (xs >= 1) & (xs < w - 1) & (ys >= 1) & (ys < h - 1)
    clipped = not bool(in_bounds.all())
    valid_x = xs[in_bounds]
    valid_y = ys[in_bounds]
    if valid_x.size < 4:
        return 0.0, True

    # Sample +/-1px perpendicular band so sub-pixel antialiased arms stay solid.
    if dx != 0:
        band = mask[valid_y - 1, valid_x] | mask[valid_y, valid_x] | mask[valid_y + 1, valid_x]
    else:
        band = mask[valid_y, valid_x - 1] | mask[valid_y, valid_x] | mask[valid_y, valid_x + 1]
    return float(np.count_nonzero(band)) / float(_ARM_RADII.size), clipped


def _diagonal_leakage(mask: np.ndarray, cx: int, cy: int) -> float:
    """Measure fraction of matching pixels on the 45-degree diagonals (low for true cross flares)."""
    h, w = mask.shape
    hits = 0
    total = 0
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        xs = cx + sx * _DIAG_RADII
        ys = cy + sy * _DIAG_RADII
        ok = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
        if ok.any():
            hits += int(np.count_nonzero(mask[ys[ok], xs[ok]]))
            total += int(np.count_nonzero(ok))
    return float(hits) / float(max(1, total))


def _detect_color_cross(
    color_mask: np.ndarray,
    peak_centers: list[tuple[int, int]],
    *,
    bounds: tuple[int, int, int, int] | None = None,
    allow_one_clipped: bool = False,
) -> bool:
    for cx, cy in peak_centers:
        if bounds is not None:
            x0, x1, y0, y1 = bounds
            if not (x0 <= cx < x1 and y0 <= cy < y1):
                continue

        arms = [
            _ray_coverage(color_mask, cx, cy, -1, 0),
            _ray_coverage(color_mask, cx, cy, 1, 0),
            _ray_coverage(color_mask, cx, cy, 0, -1),
            _ray_coverage(color_mask, cx, cy, 0, 1),
        ]
        ratios = [r for r, _ in arms]
        weak = [(r, cl) for r, cl in arms if r < 0.62]
        if weak:
            if not (allow_one_clipped and len(weak) == 1 and weak[0][1]):
                continue

        # Reject solid filled regions/UI panels that have high diagonal fill as well.
        if _diagonal_leakage(color_mask, cx, cy) > 0.35:
            continue
        if min(sorted(ratios)[-3:]) >= 0.62:
            return True
    return False


def _find_specular_peaks(bgr: np.ndarray) -> list[tuple[int, int]]:
    """Locate compact ultra-bright flare cores (candidates for cross intersections)."""
    max_ch = bgr.max(axis=2)
    bright = (max_ch >= 240).astype(np.uint8)
    n_labels, _, stats, centroids = cv2.connectedComponentsWithStats(bright, connectivity=8)
    peaks: list[tuple[int, int]] = []
    for idx in range(1, n_labels):
        area = int(stats[idx, cv2.CC_STAT_AREA])
        bw = int(stats[idx, cv2.CC_STAT_WIDTH])
        bh = int(stats[idx, cv2.CC_STAT_HEIGHT])
        # Flare cores are small-to-medium bright spots (or cross centers merged with arms).
        if area < 2 or area > 4500 or bw > 160 or bh > 160:
            continue
        peaks.append((int(round(centroids[idx][0])), int(round(centroids[idx][1]))))
    return peaks


def read_combat_flash(frame: np.ndarray | None) -> str | None:
    """Return 'red' (dodge), 'yellow' (parry), or None for the given BGR/BGRA frame."""
    if not _is_valid_bgr(frame):
        return None
    assert frame is not None
    small = cv2.resize(frame[:, :, :3], (_WORK_W, _WORK_H), interpolation=cv2.INTER_AREA)
    peaks = _find_specular_peaks(small)
    if not peaks:
        return None

    b = small[:, :, 0].astype(np.int16)
    g = small[:, :, 1].astype(np.int16)
    r = small[:, :, 2].astype(np.int16)

    # Red telegraph: high R, distinctly higher than both G and B.
    red_mask = ((r >= 165) & ((r - g) >= 55) & ((r - b) >= 55)).astype(np.uint8)
    if _detect_color_cross(red_mask, peaks, bounds=_RED_BOUNDS, allow_one_clipped=False):
        return "red"

    # Yellow telegraph: high R and G, distinctly higher than B.
    yellow_mask = ((r >= 165) & (g >= 150) & ((np.minimum(r, g) - b) >= 55)).astype(np.uint8)
    if _detect_color_cross(yellow_mask, peaks, bounds=None, allow_one_clipped=True):
        return "yellow"

    return None
