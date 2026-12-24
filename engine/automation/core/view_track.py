"""Local flight view alignment with cached descriptors, diagnostics, and closed-loop guard.

Vertical image motion alone cannot measure absolute altitude. This tracker
caches reference descriptors to avoid blocking the control loop, records
structured rejection reasons for every observation, and aborts pitch inputs
if a correction worsens the observed vertical offset.
"""

from __future__ import annotations

import hashlib
import json
import os
from tempfile import NamedTemporaryFile
import time
from typing import Any

import cv2
import numpy as np

from .route_anchor import _folder, load_anchor
from ..perception.scene_match import scene_gray

_VIEW_MASK = np.zeros((270, 480), np.uint8)
_VIEW_MASK[54:212, 98:173] = 255
_VIEW_MASK[54:212, 307:392] = 255


def view_path(region, points):
    shape = [[round(float(x), 2), round(float(y), 2)] for x, y in points]
    digest = hashlib.sha256(json.dumps([region, shape]).encode()).hexdigest()
    return _folder() / (digest + ".views.json")


def save_views(region, points, refs, *, pitch_events: list[dict[str, Any]] | None = None):
    try:
        path = view_path(region, points)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: Any = refs if not pitch_events else {"refs": refs, "pitchEvents": list(pitch_events)}
        with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(f.name, path)
        return len(refs)
    except (KeyError, OSError):
        return 0


def read_views(region, points):
    try:
        with view_path(region, points).open("rb") as f:
            raw = json.loads(f.read(262145))
        rows = raw.get("refs", []) if isinstance(raw, dict) else raw
        if isinstance(rows, list) and len(rows) <= 512:
            return [
                (i, key)
                for i, key in rows
                if type(i) is int and 0 <= i < len(points) and isinstance(key, str)
            ]
    except (KeyError, OSError, ValueError, TypeError, RecursionError):
        pass
    return []


def read_pitch_events(region, points) -> list[dict[str, Any]]:
    try:
        with view_path(region, points).open("rb") as f:
            raw = json.loads(f.read(262145))
        if isinstance(raw, dict) and isinstance(raw.get("pitchEvents"), list):
            return [e for e in raw["pitchEvents"][:512] if isinstance(e, dict)]
    except (KeyError, OSError, ValueError, TypeError, RecursionError):
        pass
    return []


def _create_detector():
    return cv2.SIFT_create(nfeatures=480, contrastThreshold=0.018)


def _match_descriptors(a, da, b, db) -> tuple[float | None, dict[str, Any]]:
    if da is None or db is None or min(len(a), len(b)) < 12:
        return None, {
            "reason": "low_features",
            "refFeatures": 0 if da is None else len(a),
            "liveFeatures": 0 if db is None else len(b),
        }
    pairs = cv2.BFMatcher().knnMatch(da, db, k=2)
    shifts = {}
    for pair in pairs:
        if len(pair) < 2:
            continue
        m, n = pair
        if m.distance < 0.73 * n.distance:
            x, y = a[m.queryIdx].pt
            u, v = b[m.trainIdx].pt
            if abs(u - x) < 9:
                shifts[int(u) // 5, int(v) // 5] = (x, y, v - y)
    if len(shifts) < 12:
        return None, {"reason": "low_matches", "matches": len(shifts)}
    x, y, dy = np.array(list(shifts.values())).T
    median = float(np.median(dy))
    good = np.abs(dy - median) <= 2.5
    inlier_ratio = float(good.mean())
    y_span = float(np.ptp(y[good])) if np.any(good) else 0.0
    left_inliers = int(np.sum(good & (x < 240)))
    right_inliers = int(np.sum(good & (x > 240)))
    diag = {
        "inliers": int(np.sum(good)),
        "inlierRatio": round(inlier_ratio, 3),
        "ySpan": round(y_span, 1),
        "leftInliers": left_inliers,
        "rightInliers": right_inliers,
        "shiftY": round(median, 2),
    }
    if inlier_ratio < 0.75 or y_span < 45:
        diag["reason"] = "low_inliers"
        return None, diag
    if min(left_inliers, right_inliers) < 5:
        diag["reason"] = "single_side"
        return None, diag
    diag["reason"] = "matched"
    return median, diag


def view_offset(reference, live):
    """Require independent static features on both sides, away from mount and HUD."""
    if reference is None or live is None:
        return None
    detector = _create_detector()
    a, da = detector.detectAndCompute(reference, _VIEW_MASK)
    b, db = detector.detectAndCompute(scene_gray(live), _VIEW_MASK)
    offset, _ = _match_descriptors(a, da, b, db)
    return offset


class ViewTracker:
    def __init__(self, *, max_step: int = 12, total_budget: int = 80):
        self.leg = None
        self.pending = None
        self.refs: list[tuple[float, int, str]] = []
        self.last = -float("inf")
        self.used: set[tuple[int, int]] = set()
        self.budget = int(total_budget)
        self.max_step = int(max_step)
        self._detector = None
        self._ref_cache: dict[str, tuple[Any, Any] | None] = {}
        self._last_correction: tuple[tuple[int, int], float, int, float] | None = None
        self.aborted = False
        self.last_diag: dict[str, Any] = {}

    def _get_detector(self):
        if self._detector is None:
            self._detector = _create_detector()
        return self._detector

    def _ref_features(self, key: str):
        if key in self._ref_cache:
            return self._ref_cache[key]
        img = load_anchor(key)
        if img is None:
            self._ref_cache[key] = None
            return None
        try:
            kp, desc = self._get_detector().detectAndCompute(img, _VIEW_MASK)
            val = (kp, desc) if desc is not None else None
        except (cv2.error, ValueError):
            val = None
        if len(self._ref_cache) >= 64:
            self._ref_cache.clear()
        self._ref_cache[key] = val
        return val

    def observe(self, progress, frame, now, eligible):
        leg = progress.current_leg()
        if leg is not self.leg:
            self.leg = leg
            self.pending = None
            self.refs = []
            self._ref_cache.clear()
            self._last_correction = None
            self.aborted = False
            if leg.mode == "fly":
                arcs = progress.metrics[progress.leg_pos].cumulative
                self.refs = [(arcs[i], i, key) for i, key in read_views(progress.plan.region, leg.points_canvas)]
        if self.aborted:
            self.last_diag = {"reason": "closed_loop_aborted"}
            return None
        if not eligible:
            self.pending = None
            self.last_diag = {"reason": "ineligible"}
            return None
        if not self.refs:
            self.pending = None
            self.last_diag = {"reason": "no_refs"}
            return None
        if progress.cross_track > 2.0:
            self.pending = None
            self.last_diag = {"reason": "cross_track", "crossTrack": round(float(progress.cross_track), 2)}
            return None
        if now - self.last < 0.1:
            self.last_diag = {"reason": "throttled"}
            return None
        self.last = now
        s = progress.s - progress.leg_start_s[progress.leg_pos]
        arc, i, key = min(self.refs, key=lambda item: abs(item[0] - s))
        ident = (leg.index, i)
        if abs(arc - s) > 2.5:
            self.pending = None
            self.last_diag = {"reason": "too_far", "waypoint": i, "arcGap": round(abs(arc - s), 2)}
            return None
        if ident in self.used:
            self.pending = None
            self.last_diag = {"reason": "already_used", "waypoint": i}
            return None

        t0 = time.perf_counter()
        offset = None
        diag: dict[str, Any] = {"waypoint": i}
        try:
            ref_feat = self._ref_features(key)
            if ref_feat is None:
                diag["reason"] = "no_anchor"
            else:
                kp_b, desc_b = self._get_detector().detectAndCompute(scene_gray(frame.image), _VIEW_MASK)
                offset, match_diag = _match_descriptors(ref_feat[0], ref_feat[1], kp_b, desc_b)
                diag.update(match_diag)
        except (cv2.error, AttributeError, ValueError):
            diag["reason"] = "cv_error"
            offset = None
        diag["elapsedMs"] = round((time.perf_counter() - t0) * 1000.0, 2)

        previous, self.pending = self.pending, None
        if offset is None:
            self.last_diag = diag
            return None
        if not 5 <= abs(offset) <= 42:
            diag["reason"] = "out_of_range"
            self.last_diag = diag
            return None

        # Closed-loop safety guard: if a recent pitch adjustment made the same-sign
        # offset significantly worse, abort further pitch suggestions on this leg.
        if self._last_correction is not None:
            prev_ident, prev_shift, _prev_pitch, prev_ts = self._last_correction
            if prev_ident != ident and now - prev_ts <= 6.0:
                if (prev_shift * offset > 0) and (abs(offset) > abs(prev_shift) + 4.0):
                    self.aborted = True
                    diag["reason"] = "closed_loop_aborted"
                    diag["prevShiftY"] = round(prev_shift, 2)
                    self.last_diag = diag
                    return None
                self._last_correction = None

        if (
            previous
            and previous[0] == ident
            and frame.seq > previous[1]
            and now - previous[2] <= 0.45
            and abs(offset - previous[3]) <= 4
        ):
            self.used.add(ident)
            # Looking up moves landmarks down. Positive mouse Y looks down.
            step = min(self.budget, self.max_step, round(abs(offset)))
            self.budget -= step
            pitch = step if offset > 0 else -step
            self._last_correction = (ident, float(offset), pitch, now)
            diag["reason"] = "matched"
            diag["pitch"] = pitch
            self.last_diag = diag
            return dict(
                waypoint=i,
                shiftY=round(offset, 2),
                pitch=pitch,
                elapsedMs=diag["elapsedMs"],
                inliers=diag.get("inliers", 0),
            )
        self.pending = (ident, frame.seq, now, offset)
        diag["reason"] = "pending_confirm"
        self.last_diag = diag
        return None
