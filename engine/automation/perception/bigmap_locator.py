"""Read-only big-map viewport registration against the 8192 offline overview maps.

Given a live big-map frame (opened via `M`), locates the exact 8192 world
coordinates visible on screen so any teleport beacon `(bx, by)` can be
projected directly to normalized screen coordinates `(nx, ny)` or dragged
into view—without relying on OCR for unlabeled beacon icons.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Iterable

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
CANVAS = 8192.0
OVERVIEW_SIZE = 1024
DOWNSCALE = CANVAS / OVERVIEW_SIZE  # 8.0 map units per overview pixel

# Clean central map crop avoiding top-left HUD, bottom-left icons, bottom zoom bar, and right panel.
CROP_X0, CROP_X1 = 0.15, 0.65
CROP_Y0, CROP_Y1 = 0.18, 0.78

COARSE_SCALES: tuple[float, ...] = (0.09, 0.11, 0.13, 0.15, 0.17, 0.20, 0.24, 0.28, 0.34, 0.40)


@dataclass(frozen=True)
class BigMapViewport:
    region: str
    center_x: float
    center_y: float
    view_w_map: float
    view_h_map: float
    score: float
    scale: float

    def world_to_screen(self, bx: float, by: float) -> tuple[float, float]:
        nx = 0.50 + (float(bx) - self.center_x) / max(1.0, self.view_w_map)
        ny = 0.50 + (float(by) - self.center_y) / max(1.0, self.view_h_map)
        return nx, ny

    def is_clickable(self, bx: float, by: float) -> bool:
        nx, ny = self.world_to_screen(bx, by)
        return 0.12 <= nx <= 0.72 and 0.12 <= ny <= 0.84

    def drag_to_bring(
        self,
        bx: float,
        by: float,
        *,
        target_nx: float = 0.44,
        target_ny: float = 0.50,
    ) -> tuple[float, float, float, float]:
        """Return a safe normalized drag `(x1, y1, x2, y2)` inside the map canvas to pull `(bx, by)` toward center."""
        nx, ny = self.world_to_screen(bx, by)
        # To move map feature from (nx, ny) to (target_nx, target_ny), drag cursor by (target - current).
        req_dx = target_nx - nx
        req_dy = target_ny - ny
        # Clamp single drag stroke so both endpoints stay inside safe map canvas [0.16..0.68, 0.18..0.80].
        max_dx = 0.40
        max_dy = 0.44
        step_dx = max(-max_dx, min(max_dx, req_dx))
        step_dy = max(-max_dy, min(max_dy, req_dy))
        cx, cy = 0.42, 0.49
        x1 = max(0.16, min(0.68, cx - step_dx * 0.5))
        y1 = max(0.18, min(0.80, cy - step_dy * 0.5))
        x2 = max(0.16, min(0.68, x1 + step_dx))
        y2 = max(0.18, min(0.80, y1 + step_dy))
        return round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)


class BigMapLocator:
    """Caches 1024x1024 overview maps and registers live big-map frames in <80ms."""

    def __init__(self, overview_dir: Path | str | None = None, *, min_score: float = 0.62,
                 verified_min_score: float = 0.74):
        self.overview_dir = Path(overview_dir) if overview_dir else (ROOT / "public" / "map-assets" / "overview")
        self.min_score = float(min_score)
        # Production uses the stricter verified threshold; the legacy template path keeps its
        # historical threshold for comparison tests only.
        self.verified_min_score = float(verified_min_score)
        self._cache: dict[str, np.ndarray | None] = {}
        self._lock = threading.Lock()
        self._feature_matcher = None
        self.last_registration = None

    def identify(self, frame: np.ndarray, regions: list[str]) -> BigMapViewport | None:
        """Share frame features across regions. A weak template never proves a map is open."""
        from .bigmap_features import BigMapFeatureMatcher, viewport_from_registration
        if self._feature_matcher is None:
            self._feature_matcher = BigMapFeatureMatcher()
        matcher = self._feature_matcher
        query = matcher.prepare(frame)
        self.last_registration = None
        self.region_votes = {}
        if query is None:
            return None
        candidates = []
        for region in regions:
            path = self.overview_dir / f"{region}.webp"
            if not path.is_file():
                continue
            reg = matcher.fit(query, str(path))
            self.region_votes[region] = reg.inliers if reg else 0
            if reg is not None:
                candidates.append((reg, region))
        # The full terrain cache contains more detail at high game zoom.
        if not candidates and self.overview_dir == ROOT / "public" / "map-assets" / "overview":
            for region in regions:
                if region not in self.region_votes:
                    continue
                path = ROOT / "engine" / "maps_cache" / f"{region}_z7_d2.jpg"
                if path.is_file():
                    reg = matcher.fit(query, str(path))
                    if reg is not None:
                        candidates.append((reg, region))
                        self.region_votes[region] = reg.inliers
        candidates.sort(key=lambda item: item[0].inliers, reverse=True)
        if not candidates or (len(candidates) > 1 and candidates[0][0].inliers < 2 * candidates[1][0].inliers):
            # Strict dual-channel fallback: when SIFT lacks features (blur/partial occlusion/pan),
            # accept a multi-scale template match ONLY with very high score and clear region margin.
            if not candidates and frame is not None and frame.size > 0:
                tpl_hits: list[tuple[float, BigMapViewport]] = []
                for region in regions:
                    vp = self.locate_viewport(frame, region)
                    if vp is not None:
                        tpl_hits.append((float(vp.score), vp))
                tpl_hits.sort(key=lambda item: item[0], reverse=True)
                if tpl_hits:
                    best_score, best_vp = tpl_hits[0]
                    runner_up = tpl_hits[1][0] if len(tpl_hits) > 1 else 0.0
                    if best_score >= 0.88 and (best_score - runner_up) >= 0.12:
                        self.region_votes[best_vp.region] = int(round(best_score * 100))
                        return best_vp
            return None
        reg, region = candidates[0]
        self.last_registration = reg
        return viewport_from_registration(reg, region)

    def locate_verified(self, frame: np.ndarray | None, region: str,
                        *, scale_hint: float | None = None) -> BigMapViewport | None:
        if frame is None or not frame.size:
            return None
        return self.identify(frame, [region])

    def _load_overview(self, region: str) -> np.ndarray | None:
        with self._lock:
            if region in self._cache:
                return self._cache[region]
        path = self.overview_dir / f"{region}.webp"
        img = None
        if path.is_file():
            raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
            if raw is not None and raw.size > 0:
                img = cv2.resize(raw, (OVERVIEW_SIZE, OVERVIEW_SIZE), interpolation=cv2.INTER_AREA)
        with self._lock:
            self._cache[region] = img
        return img

    def locate_viewport(
        self,
        frame: np.ndarray | None,
        region: str,
        *,
        scale_hint: float | None = None,
    ) -> BigMapViewport | None:
        if frame is None or frame.size == 0:
            return None
        overview = self._load_overview(region)
        if overview is None:
            return None
        h, w = frame.shape[:2]
        if h < 120 or w < 200:
            return None
        crop = frame[int(h * CROP_Y0):int(h * CROP_Y1), int(w * CROP_X0):int(w * CROP_X1)]
        if crop.size == 0 or float(crop.std()) < 15.0:
            return None

        scales: Iterable[float]
        if scale_hint is not None and 0.06 <= scale_hint <= 0.50:
            scales = [round(scale_hint + d, 3) for d in (-0.015, -0.005, 0.0, 0.005, 0.015) if 0.06 <= scale_hint + d <= 0.50]
        else:
            scales = COARSE_SCALES

        best_val = -1.0
        best_meta: tuple[float, tuple[int, int]] | None = None
        for scale in scales:
            tw = max(16, int(round(crop.shape[1] * scale)))
            th = max(16, int(round(crop.shape[0] * scale)))
            if tw >= OVERVIEW_SIZE or th >= OVERVIEW_SIZE:
                continue
            tpl = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(overview, tpl, cv2.TM_CCOEFF_NORMED)
            _, val, _, loc = cv2.minMaxLoc(res)
            if val > best_val:
                best_val = float(val)
                best_meta = (float(scale), (int(loc[0]), int(loc[1])))

        # Refine scale ±0.01 if we ran the coarse search before applying the final confidence threshold.
        if best_meta is not None and scale_hint is None and best_val >= self.min_score * 0.70:
            base_s = best_meta[0]
            for ds in (-0.01, -0.005, 0.005, 0.01):
                scale = round(base_s + ds, 3)
                if not (0.06 <= scale <= 0.50):
                    continue
                tw = max(16, int(round(crop.shape[1] * scale)))
                th = max(16, int(round(crop.shape[0] * scale)))
                if tw >= OVERVIEW_SIZE or th >= OVERVIEW_SIZE:
                    continue
                tpl = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_AREA)
                res = cv2.matchTemplate(overview, tpl, cv2.TM_CCOEFF_NORMED)
                _, val, _, loc = cv2.minMaxLoc(res)
                if val > best_val:
                    best_val = float(val)
                    best_meta = (float(scale), (int(loc[0]), int(loc[1])))

        if best_meta is None or best_val < self.min_score:
            return None
        scale, loc = best_meta
        mppx = DOWNSCALE * scale  # 8192 map units per frame pixel
        cx = (loc[0] * DOWNSCALE) + (0.50 - CROP_X0) * w * mppx
        cy = (loc[1] * DOWNSCALE) + (0.50 - CROP_Y0) * h * mppx
        return BigMapViewport(
            region=region,
            center_x=round(cx, 1),
            center_y=round(cy, 1),
            view_w_map=round(w * mppx, 1),
            view_h_map=round(h * mppx, 1),
            score=round(best_val, 4),
            scale=scale,
        )

    @staticmethod
    def snap_to_beacon_icon(frame: np.ndarray | None, nx: float, ny: float, radius_norm: float = 0.032) -> tuple[float, float]:
        """Refine predicted beacon coordinates to the nearest glowing cyan teleport crystal icon."""
        if frame is None or frame.size == 0:
            return nx, ny
        h, w = frame.shape[:2]
        cx, cy = int(round(nx * w)), int(round(ny * h))
        rx, ry = max(12, int(round(radius_norm * w))), max(12, int(round(radius_norm * h)))
        x0, y0 = max(0, cx - rx), max(0, cy - ry)
        x1, y1 = min(w, cx + rx), min(h, cy + ry)
        patch = frame[y0:y1, x0:x1]
        if patch.size == 0:
            return nx, ny
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        # Cyan/bright-blue teleport beacon glow (H=85..118, high S and V).
        mask = cv2.inRange(hsv, (85, 110, 175), (118, 255, 255))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        best_pt: tuple[float, float] | None = None
        best_dist = float("inf")
        pcx, pcy = cx - x0, cy - y0
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < 25 or area > 4500:
                continue
            m = cv2.moments(cnt)
            if m["m00"] <= 0:
                continue
            bx = m["m10"] / m["m00"]
            by = m["m01"] / m["m00"]
            dist = ((bx - pcx) ** 2 + (by - pcy) ** 2) ** 0.5
            if dist < best_dist:
                best_dist = dist
                best_pt = ((x0 + bx) / w, (y0 + by) / h)
        return best_pt if best_pt is not None else (nx, ny)
