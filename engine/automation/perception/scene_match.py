"""Static landmark scene matching for relative flight-height evidence.

Only frames supplied by the caller are decoded.  No capture, input, game-memory
or task code is imported here.  When landmarks are insufficient the result is
explicitly ``unknown``; equal plane coordinates never imply equal height.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import math

import cv2
import numpy as np

SCENE_W, SCENE_H = 480, 270


@dataclass(frozen=True)
class SceneMatchResult:
    status: str  # matched | insufficient_landmarks
    matches: int = 0
    inliers: int = 0
    coverage: float = 0.0
    rotation_deg: float | None = None
    shift_x: float | None = None
    shift_y: float | None = None
    parallax: float | None = None
    confidence: float = 0.0
    reason: str = ""
    reference_id: str = ""
    landmarks: tuple = ()


@dataclass(frozen=True)
class AltitudeEvidence:
    status: str  # verified | suggest_up | suggest_down | unknown
    direction: str | None = None
    common_inliers: int = 0
    before_parallax: float | None = None
    after_parallax: float | None = None
    reason: str = ""
    confidence: float = 0.0


def scene_gray(image_bgr: np.ndarray | None) -> np.ndarray | None:
    if image_bgr is None or getattr(image_bgr, "size", 0) == 0:
        return None
    if image_bgr.ndim == 2:
        gray = image_bgr
    else:
        gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    if gray.shape[1] < 64 or gray.shape[0] < 48:
        return None
    return cv2.resize(gray, (SCENE_W, SCENE_H), interpolation=cv2.INTER_AREA)


def scene_mask() -> np.ndarray:
    mask = np.ones((SCENE_H, SCENE_W), dtype=np.uint8) * 255
    mask[: int(SCENE_H * 0.12), :] = 0
    mask[int(SCENE_H * 0.82):, :] = 0
    mask[:, : int(SCENE_W * 0.06)] = 0
    mask[:, int(SCENE_W * 0.94):] = 0
    # Exclude the player/follower body in the lower-centre area.
    mask[int(SCENE_H * 0.55):int(SCENE_H * 0.95), int(SCENE_W * 0.35):int(SCENE_W * 0.65)] = 0
    return mask


class SceneMatcher:
    def __init__(self, *, max_features: int = 500, ratio: float = 0.76,
                 min_matches: int = 9, min_inliers: int = 9, min_hull_area: float = 850.0,
                 ransac_threshold: float = 6.0):
        self.max_features = int(max_features)
        self.ratio = float(ratio)
        self.min_matches = int(min_matches)
        self.min_inliers = int(min_inliers)
        self.min_hull_area = float(min_hull_area)
        self.ransac_threshold = float(ransac_threshold)
        try:
            self._detector = cv2.SIFT_create(nfeatures=self.max_features, contrastThreshold=0.025)
        except Exception:
            self._detector = cv2.ORB_create(nfeatures=self.max_features)

    def _features(self, gray: np.ndarray):
        try:
            detector = cv2.SIFT_create(nfeatures=self.max_features, contrastThreshold=0.025)
        except Exception:
            detector = self._detector
        return detector.detectAndCompute(gray, scene_mask())

    def match(self, reference_bgr: np.ndarray | None, live_bgr: np.ndarray | None) -> SceneMatchResult:
        return self._match(reference_bgr, live_bgr, False)

    def match_for_altitude(self, reference_bgr, live_bgr):
        return self._match(reference_bgr, live_bgr, True)

    def _match(self, reference_bgr, live_bgr, collect):
        ref = scene_gray(reference_bgr)
        live = scene_gray(live_bgr)
        if ref is None or live is None:
            return SceneMatchResult("insufficient_landmarks", reason="missing_or_small_frame")
        if float(ref.std()) < 8.0 or float(live.std()) < 8.0:
            return SceneMatchResult("insufficient_landmarks", reason="low_texture")
        rkp, rd = self._features(ref)
        lkp, ld = self._features(live)
        if rd is None or ld is None or len(rkp) < self.min_matches or len(lkp) < self.min_matches:
            return SceneMatchResult("insufficient_landmarks", reason="too_few_keypoints")
        norm = cv2.NORM_L2 if rd.dtype == np.float32 else cv2.NORM_HAMMING
        matcher = cv2.BFMatcher(norm, crossCheck=False)
        try:
            knn = matcher.knnMatch(rd, ld, k=2)
        except cv2.error:
            return SceneMatchResult("insufficient_landmarks", reason="match_failed")
        good = []
        for pair in knn:
            if len(pair) < 2:
                continue
            m, n = pair
            if m.distance < self.ratio * max(1e-6, n.distance):
                good.append(m)
        if len(good) < self.min_matches:
            return SceneMatchResult("insufficient_landmarks", matches=len(good), reason="not_enough_ratio_matches")
        src = np.float32([rkp[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
        dst = np.float32([lkp[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
        try:
            homography, mask = cv2.findHomography(src, dst, cv2.RANSAC, self.ransac_threshold, maxIters=1500)
        except cv2.error:
            homography, mask = None, None
        if homography is None or mask is None:
            return SceneMatchResult("insufficient_landmarks", matches=len(good), reason="homography_failed")
        inlier_mask = mask.reshape(-1).astype(bool)
        inliers = int(np.count_nonzero(inlier_mask))
        if inliers < self.min_inliers:
            return SceneMatchResult("insufficient_landmarks", matches=len(good), inliers=inliers, reason="too_few_inliers")
        dst_in = dst.reshape(-1, 2)[inlier_mask]
        hull = cv2.convexHull(dst_in.astype(np.float32))
        area = float(abs(cv2.contourArea(hull)))
        if area < self.min_hull_area:
            return SceneMatchResult("insufficient_landmarks", matches=len(good), inliers=inliers,
                                    coverage=round(area / (SCENE_W * SCENE_H), 4), reason="inlier_area_too_small")
        # Estimate global camera rotation first, then inspect remaining landmark parallax.
        sim, _sim_mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=5.0)
        if sim is None:
            return SceneMatchResult("insufficient_landmarks", matches=len(good), inliers=inliers, reason="similarity_failed")
        a, b = float(sim[0, 0]), float(sim[0, 1])
        rotation = math.degrees(math.atan2(b, a))
        # Translation of the scene centre after removing rotation+scale.
        cx, cy = SCENE_W / 2.0, SCENE_H / 2.0
        mapped_center = (a * cx + float(sim[0, 1]) * cy + float(sim[0, 2]),
                         float(sim[1, 0]) * cx + float(sim[1, 1]) * cy + float(sim[1, 2]))
        shift_x, shift_y = mapped_center[0] - cx, mapped_center[1] - cy
        src_all = src.reshape(-1, 2)[inlier_mask]
        dst_all = dst.reshape(-1, 2)[inlier_mask]
        warped = src_all @ sim[:, :2].T + sim[:, 2]
        residual = np.linalg.norm(warped - dst_all, axis=1)
        parallax = float(np.percentile(residual, 70.0))
        confidence = min(1.0, 0.3 + 0.03 * inliers + min(0.3, area / 5000.0))
        landmarks = {}
        if collect:
            # Keep one observation per reference location and per live location.
            used = set()
            for i in np.argsort([m.distance for m in good]):
                if not inlier_mask[i]:
                    continue
                key = tuple(map(round, src[i,0]))
                target = tuple(map(round, dst[i,0]))
                if key not in landmarks and target not in used:
                    landmarks[key] = (key, tuple(map(float, dst[i,0])))
                    used.add(target)
        return SceneMatchResult(
            reference_id=hashlib.sha256(ref.tobytes()).hexdigest() if collect else "",
            landmarks=tuple(landmarks.values()),
            status="matched", matches=len(good), inliers=inliers,
            coverage=round(area / (SCENE_W * SCENE_H), 4), rotation_deg=round(rotation, 3),
            shift_x=round(float(shift_x), 3), shift_y=round(float(shift_y), 3),
            parallax=round(parallax, 3), confidence=round(confidence, 3), reason="ok",
        )


def compare_altitude(before: SceneMatchResult | None, after: SceneMatchResult | None,
                     *, trial_direction: str = "up", min_common: int = 8,
                     reduction_ratio: float = 0.8) -> AltitudeEvidence:
    """Interpret a trial vertical probe using common-landmark parallax, not plane position."""
    if before is None or after is None or before.status != "matched" or after.status != "matched":
        return AltitudeEvidence("unknown", common_inliers=0, reason="scene_match_unknown")
    if not before.reference_id or before.reference_id != after.reference_id:
        return AltitudeEvidence("unknown", common_inliers=0, reason="unverified_reference")
    first, second = dict(before.landmarks), dict(after.landmarks)
    keys = sorted(first.keys() & second.keys())
    common = len(keys)
    if common >= max(3, min_common):
        src = np.float32(keys)
        if cv2.contourArea(cv2.convexHull(src)) < 850:
            return AltitudeEvidence("unknown", common_inliers=common, reason="local_cluster")
        # Fit both views on exactly the same reference subset.
        def refit(points):
            dst = np.float32([points[k] for k in keys])
            mat, _ = cv2.estimateAffinePartial2D(src, dst, method=cv2.LMEDS)
            if mat is None or not np.isfinite(mat).all():
                return None
            err = np.linalg.norm(src @ mat[:,:2].T + mat[:,2] - dst,axis=1)
            return float(np.percentile(err,70))
        before = replace(before, parallax=refit(first))
        after = replace(after, parallax=refit(second))
    min_common = max(3, min_common)
    if common < min_common or before.parallax is None or after.parallax is None:
        return AltitudeEvidence("unknown", common_inliers=common, before_parallax=None if before is None else before.parallax,
                                after_parallax=None if after is None else after.parallax, reason="too_few_common_landmarks")
    if after.parallax <= 2.2 and (
        after.shift_x is None or after.shift_y is None or after.rotation_deg is None
        or abs(after.shift_x)>8 or abs(after.shift_y)>5 or abs(after.rotation_deg)>3
    ):
        return AltitudeEvidence("unknown", common_inliers=common, reason="view_not_aligned")
    if after.parallax <= 2.2:
        return AltitudeEvidence("verified", direction=None, common_inliers=common,
                                before_parallax=before.parallax, after_parallax=after.parallax,
                                reason="residual_parallax_small", confidence=after.confidence)
    if after.parallax < before.parallax * reduction_ratio:
        return AltitudeEvidence("suggest_up" if trial_direction == "up" else "suggest_down",
                                direction=trial_direction, common_inliers=common,
                                before_parallax=before.parallax, after_parallax=after.parallax,
                                reason="parallax_reduced", confidence=after.confidence)
    if after.parallax > before.parallax * 1.2:
        opposite = "down" if trial_direction == "up" else "up"
        return AltitudeEvidence("suggest_" + opposite, direction=opposite, common_inliers=common,
                                before_parallax=before.parallax, after_parallax=after.parallax,
                                reason="parallax_increased", confidence=after.confidence)
    return AltitudeEvidence("unknown", common_inliers=common, before_parallax=before.parallax,
                            after_parallax=after.parallax, reason="no_significant_change", confidence=after.confidence)
