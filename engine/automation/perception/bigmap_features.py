"""Robust local-feature verification/registration for the big-map viewport.

This module is read-only and consumes frames supplied by the caller.  It never
captures, clicks or imports an input backend.  Thresholds are intentionally
strict: unrelated terrain must be rejected rather than accepted by lowering the
inlier/error gates.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np

OVERVIEW_SIZE = 1024
CANVAS = 8192.0
DOWNSCALE = CANVAS / OVERVIEW_SIZE


@dataclass(frozen=True)
class FeatureRegistration:
    scale: float          # original-frame pixels per overview pixel
    tx: float             # original-frame x = scale * overview_x + tx
    ty: float
    inliers: int
    matches: int
    coverage: float
    median_error_px: float
    confidence: float
    rotation_deg: float
    frame_size: tuple[int, int]

    def overview_to_frame(self, ox: float, oy: float) -> tuple[float, float]:
        return self.scale * ox + self.tx, self.scale * oy + self.ty

    def frame_to_overview(self, fx: float, fy: float) -> tuple[float, float]:
        s = max(1e-9, self.scale)
        return (fx - self.tx) / s, (fy - self.ty) / s

    def center_canvas(self) -> tuple[float, float]:
        w, h = self.frame_size
        ox, oy = self.frame_to_overview(w / 2.0, h / 2.0)
        return ox * DOWNSCALE, oy * DOWNSCALE

    def view_canvas(self) -> tuple[float, float]:
        w, h = self.frame_size
        return w / self.scale * DOWNSCALE, h / self.scale * DOWNSCALE


class BigMapFeatureMatcher:
    def __init__(self, *, ratio: float = 0.74, min_matches: int = 12, min_inliers: int = 12,
                 min_coverage: float = 0.015, max_median_error: float = 0.85,
                 ransac_threshold: float = 1.8, max_rotation_deg: float = 12.0,
                 max_scale_px: int = 960):
        self._indexes = {}
        self.ratio = float(ratio)
        self.min_matches = int(min_matches)
        self.min_inliers = int(min_inliers)
        self.min_coverage = float(min_coverage)
        self.max_median_error = float(max_median_error)
        self.ransac_threshold = float(ransac_threshold)
        self.max_rotation_deg = float(max_rotation_deg)
        self.max_scale_px = int(max_scale_px)
        self._overview_cache: dict[str, tuple[np.ndarray, list, np.ndarray | None]] = {}
        try:
            self._detector = cv2.SIFT_create(nfeatures=8000, contrastThreshold=0.015, edgeThreshold=12)
        except Exception:
            self._detector = cv2.ORB_create(nfeatures=5000)

    def _compute(self, gray: np.ndarray, mask: np.ndarray | None = None, nfeatures: int | None = None):
        if nfeatures is not None and hasattr(cv2, "SIFT_create"):
            try:
                detector = cv2.SIFT_create(nfeatures=int(nfeatures), contrastThreshold=0.015, edgeThreshold=12)
                return detector.detectAndCompute(gray, mask)
            except Exception:
                pass
        return self._detector.detectAndCompute(gray, mask)

    def _load_overview(self, path: str) -> np.ndarray | None:
        cached = self._overview_cache.get(path)
        if cached is not None:
            return cached[0]
        raw = None
        try:
            data = np.fromfile(path, dtype=np.uint8)
            raw = cv2.imdecode(data, cv2.IMREAD_COLOR)
        except Exception:
            raw = None
        if raw is None or raw.size == 0:
            self._overview_cache[path] = (None, [], None)  # type: ignore[assignment]
            return None
        side = min(1536, max(OVERVIEW_SIZE, raw.shape[1]))
        overview = cv2.resize(raw, (side, side), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(overview, cv2.COLOR_BGR2GRAY)
        keypoints, descriptors = self._compute(gray, nfeatures=8000)
        self._overview_cache[path] = (overview, keypoints, descriptors)
        return overview

    @staticmethod
    def _frame_mask(h: int, w: int) -> np.ndarray:
        mask = np.zeros((h, w), dtype=np.uint8)
        x0, x1 = int(w * 0.02), int(w * 0.94)
        y0, y1 = int(h * 0.07), int(h * 0.91)
        mask[y0:y1, x0:x1] = 255
        return mask

    def prepare(self, frame_bgr: np.ndarray | None):
        if frame_bgr is None or frame_bgr.size == 0:
            return None
        fh, fw = frame_bgr.shape[:2]
        if fh < 120 or fw < 200:
            return None
        ratio = min(1.0, self.max_scale_px / float(max(1, fw)))
        sw, sh = max(64, int(round(fw * ratio))), max(48, int(round(fh * ratio)))
        scaled = cv2.resize(frame_bgr, (sw, sh), interpolation=cv2.INTER_AREA) if ratio < 1.0 else frame_bgr
        gray = cv2.cvtColor(scaled, cv2.COLOR_BGR2GRAY)
        # Move a low-contrast/empty frame out early; sky or loading screens must not match.
        if float(gray.std()) < 8.0:
            return None
        fkp, fd = self._compute(gray, mask=self._frame_mask(sh, sw), nfeatures=4000)
        if fd is None or len(fkp) < self.min_matches:
            return None
        return fh, fw, ratio, sh, sw, fkp, fd

    def register(self, frame_bgr: np.ndarray | None, overview_path: str) -> FeatureRegistration | None:
        return self.fit(self.prepare(frame_bgr), overview_path)

    def fit(self, query, overview_path: str) -> FeatureRegistration | None:
        if query is None:
            return None
        fh, fw, ratio, sh, sw, fkp, fd = query
        overview = self._load_overview(str(overview_path))
        if overview is None:
            return None
        _overview, okp, okd = self._overview_cache[str(overview_path)]
        if okd is None or len(okd) < self.min_matches:
            return None
        try:
            if fd.dtype == np.float32:
                matcher = self._indexes.get(overview_path)
                if matcher is None:
                    matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=48))
                    matcher.add([okd])
                    matcher.train()
                    self._indexes[overview_path] = matcher
                knn = matcher.knnMatch(fd, k=2)
            else:
                knn = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(fd, okd, k=2)
        except cv2.error:
            return None
        good = []
        used_train = set()
        used_query: set[tuple[int, int]] = set()
        for pair in sorted(knn, key=lambda pair: pair[0].distance if pair else float("inf")):
            if len(pair) < 2:
                continue
            m, n = pair[0], pair[1]
            if m.distance >= self.ratio * max(1e-6, n.distance):
                continue
            qt = int(round(fkp[m.queryIdx].pt[0] / 3.0)), int(round(fkp[m.queryIdx].pt[1] / 3.0))
            landmark = okp[m.trainIdx].pt
            if landmark in used_train or qt in used_query:
                continue
            used_train.add(landmark)
            used_query.add(qt)
            good.append(m)
        if len(good) < self.min_matches:
            return None
        src = np.float32([okp[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
        src *= OVERVIEW_SIZE / overview.shape[1]
        dst_scaled = np.float32([fkp[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
        model, mask = cv2.estimateAffinePartial2D(
            src, dst_scaled, method=cv2.RANSAC, ransacReprojThreshold=self.ransac_threshold,
            maxIters=1500, confidence=0.995, refineIters=10,
        )
        if model is None or mask is None:
            return None
        a, b = float(model[0, 0]), float(model[0, 1])
        est_scale = math.hypot(a, b)
        rotation = math.degrees(math.atan2(b, a))
        if (not math.isfinite(est_scale) or est_scale <= 1e-4 or est_scale > 20.0
                or abs(rotation) > self.max_rotation_deg):
            return None
        inlier_mask = mask.reshape(-1).astype(bool)
        inliers = int(np.count_nonzero(inlier_mask))
        if inliers < self.min_inliers:
            return None
        dst = dst_scaled.reshape(-1, 2)
        src2 = src.reshape(-1, 2)
        inlier_dst = dst[inlier_mask]
        hull = cv2.convexHull(inlier_dst.astype(np.float32)).reshape(-1, 2)
        area = float(abs(cv2.contourArea(hull))) if len(hull) >= 3 else 0.0
        coverage = area / float(max(1, sw * sh))
        if coverage < self.min_coverage:
            return None
        # Refit one isotropic scale + two translations on inliers (small rotation already rejected).
        s_pts = src2[inlier_mask]
        d_pts = dst[inlier_mask]
        A = np.zeros((2 * len(s_pts), 3), dtype=np.float64)
        y = np.zeros(2 * len(s_pts), dtype=np.float64)
        A[0::2, 0], A[0::2, 1] = s_pts[:, 0], 1.0
        A[1::2, 0], A[1::2, 2] = s_pts[:, 1], 1.0
        y[0::2], y[1::2] = d_pts[:, 0], d_pts[:, 1]
        try:
            fit, *_ = np.linalg.lstsq(A, y, rcond=None)
        except np.linalg.LinAlgError:
            return None
        refit_scale, tx_s, ty_s = float(fit[0]), float(fit[1]), float(fit[2])
        if not math.isfinite(refit_scale) or refit_scale <= 1e-4:
            return None
        predicted = np.column_stack([s_pts[:, 0] * refit_scale + tx_s, s_pts[:, 1] * refit_scale + ty_s])
        errors = np.linalg.norm(predicted - d_pts, axis=1)
        median_error = float(np.median(errors))
        if median_error > self.max_median_error:
            return None
        # Convert scaled-frame pixels back to original frame pixels.
        full_scale = refit_scale / ratio
        full_tx = tx_s / ratio
        full_ty = ty_s / ratio
        confidence = min(1.0, 0.35 + 0.01 * inliers + min(0.35, coverage * 3.0) + (0.2 if median_error <= 0.5 else 0.0))
        return FeatureRegistration(
            scale=full_scale, tx=full_tx, ty=full_ty, inliers=inliers, matches=len(good),
            coverage=round(coverage, 5), median_error_px=round(median_error, 4),
            confidence=round(confidence, 4), rotation_deg=round(rotation, 4), frame_size=(fw, fh),
        )


def viewport_from_registration(reg: FeatureRegistration, region: str):
    from .bigmap_locator import BigMapViewport
    cx, cy = reg.center_canvas()
    vw, vh = reg.view_canvas()
    return BigMapViewport(region=region, center_x=round(cx, 1), center_y=round(cy, 1),
                          view_w_map=round(vw, 1), view_h_map=round(vh, 1),
                          score=round(reg.confidence, 4), scale=round(reg.scale, 5))
