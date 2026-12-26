"""Starcolor (星彩/闪) detector on the shared frame bus.

Pure extraction of ``engine/star_watcher.py``'s 641p lavender+gold multi-scale
algorithm with 96-point normalized colour correlation, 0.84/0.92 thresholds and
two-frame confirmation.  It has no input code path and is always evaluated at
the highest business interrupt priority by tasks.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
import time
from typing import Callable

import cv2
import numpy as np

from ..core.config_schema import default_store
from .star_feedback import StarFalsePositiveGuard

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class StarDetection:
    triggered: bool
    score: float | None
    x: float | None
    y: float | None
    full_x: float | None
    full_y: float | None
    scan_width: int
    scan_height: int
    reason: str | None
    latency_ms: float
    ts: float
    peaks: tuple[tuple[float, float, float], ...] = ()


class StarcolorMarker:
    """Multi-scale purple-body + gold-rim colour mask correlation detector."""

    def __init__(self, source_bgra: np.ndarray, *, icon_heights=None, sample_points: int = 96, hsv: dict | None = None,
                 feedback_guard: StarFalsePositiveGuard | None = None):
        if source_bgra is None or source_bgra.ndim != 3 or source_bgra.shape[2] < 4:
            raise ValueError("星彩模板需要带透明通道的 RGBA PNG")
        heights = tuple(icon_heights or (10, 14, 18, 24, 30, 36, 44, 54, 67, 75))
        self.sample_points = int(sample_points)
        self.feedback_guard = feedback_guard if feedback_guard is not None else StarFalsePositiveGuard()
        hsv = hsv or {}
        self.lavender_low = tuple(hsv.get("lavender_low", (104, 36, 110)))
        self.lavender_high = tuple(hsv.get("lavender_high", (155, 255, 255)))
        self.gold_low = tuple(hsv.get("gold_low", (11, 44, 128)))
        self.gold_high = tuple(hsv.get("gold_high", (40, 255, 255)))
        # Canonical 28x32 luminance structure template for rejecting soft terrain/flowers
        # (e.g. lavender wildflowers on yellow-tan dirt roads that fool color-only correlation).
        self._canon_w = 28
        self._canon_h = 32
        canon = cv2.resize(source_bgra, (self._canon_w, self._canon_h), interpolation=cv2.INTER_AREA)
        self._canon_alpha = canon[:, :, 3] >= 200
        canon_gray = cv2.cvtColor(canon[:, :, :3], cv2.COLOR_BGR2GRAY).astype(np.float32)
        tg = canon_gray[self._canon_alpha] - float(canon_gray[self._canon_alpha].mean())
        self._canon_gray_unit = tg / (float(np.linalg.norm(tg)) + 1e-6)
        self.min_gray_ncc = 0.30
        self.min_grad_p90 = 95.0
        self.min_v_span = 36.0
        self.templates = []
        height, width = source_bgra.shape[:2]
        for size in heights:
            scaled_width = max(1, round(width * size / height))
            interp = cv2.INTER_AREA if size < height else cv2.INTER_LINEAR
            image = cv2.resize(source_bgra, (scaled_width, size), interpolation=interp)
            ys, xs = np.where(image[:, :, 3] >= 245)
            if len(ys) < 12:
                continue
            indices = np.linspace(0, len(ys) - 1, min(self.sample_points, len(ys)), dtype=int)
            ys, xs = ys[indices], xs[indices]
            colors = image[ys, xs, :3].astype(np.float32)
            colors -= colors.mean(axis=0)
            norm = np.linalg.norm(colors)
            if norm <= 1:
                continue
            colors /= norm
            lavender = (round(scaled_width * 0.41), round(size * 0.51))
            gold = (round(scaled_width * 0.57), round(size * 0.84))
            self.templates.append((size, scaled_width, lavender, gold, ys, xs, colors))

    def verify_patch(self, frame_bgr: np.ndarray, x0: int, y0: int, w: int, h: int, *, strict: bool = False) -> bool:
        """Verify matched box has real 2D starcolor icon luminance structure & edge sharpness.

        Color-only normalized correlation erases contrast and edge sharpness, allowing soft
        lavender wildflowers over tan dirt roads to score >0.84. Real starcolor HUD icons
        (from 98m distant 9x10px to close-up 20x22px and minimap icons) consistently have
        gray_ncc >= 0.56, grad_p90 >= 122, and v_span >= 48, whereas flowers score gray_ncc <= 0,
        grad_p90 <= 62, v_span <= 30.
        """
        fh, fw = frame_bgr.shape[:2]
        x0_c = max(0, int(x0))
        y0_c = max(0, int(y0))
        x1_c = min(fw, x0_c + int(w))
        y1_c = min(fh, y0_c + int(h))
        patch = frame_bgr[y0_c:y1_c, x0_c:x1_c]
        if patch.shape[0] < 6 or patch.shape[1] < 6:
            return False
        min_v = 45.0 if strict else self.min_v_span
        min_ncc = 0.48 if strict else self.min_gray_ncc
        min_grad = 120.0 if strict else self.min_grad_p90
        p_canon = cv2.resize(patch, (self._canon_w, self._canon_h), interpolation=cv2.INTER_LINEAR)
        p_gray = cv2.cvtColor(p_canon, cv2.COLOR_BGR2GRAY).astype(np.float32)
        vals = p_gray[self._canon_alpha]
        v_span = float(np.percentile(vals, 95) - np.percentile(vals, 15))
        if v_span < min_v:
            return False
        pg = vals - float(vals.mean())
        pg_norm = float(np.linalg.norm(pg))
        if pg_norm <= 1e-5:
            return False
        gray_ncc = float(np.dot(self._canon_gray_unit, pg) / pg_norm)
        if gray_ncc < min_ncc:
            return False
        gx = cv2.Sobel(p_gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(p_gray, cv2.CV_32F, 0, 1, ksize=3)
        grad_p90 = float(np.percentile(np.hypot(gx, gy)[2:-2, 2:-2], 90))
        if grad_p90 < min_grad:
            return False
        if self.feedback_guard is not None:
            neg_hit, _rule_id = self.feedback_guard.matches_negative_patch(patch, pos_gray_ncc=gray_ncc)
            if neg_hit:
                return False
        return True

    def best(
        self,
        frame_bgr: np.ndarray,
        *,
        max_candidates_per_scale: int = 8192,
        budget_ms: float = 220.0,
        verify_threshold: float = 0.78,
        strict: bool = False,
    ):
        """Return ``(score, cx, cy)`` in the supplied frame or ``None``."""
        if frame_bgr is None or frame_bgr.size == 0 or not self.templates:
            return None
        deadline = time.perf_counter() + max(0.05, float(budget_ms) / 1000.0) if budget_ms > 0 else float("inf")
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        lavender = cv2.inRange(hsv, self.lavender_low, self.lavender_high)
        gold = cv2.inRange(hsv, self.gold_low, self.gold_high)
        if not cv2.countNonZero(lavender) or not cv2.countNonZero(gold):
            return None
        gold = cv2.dilate(gold, None)
        height, width = frame_bgr.shape[:2]
        best = None
        for h, w, (px, py), (gx, gy), ys, xs, colors in self.templates:
            if time.perf_counter() > deadline:
                break
            rows, cols = height - h + 1, width - w + 1
            if rows <= 0 or cols <= 0:
                continue
            candidates = cv2.bitwise_and(
                lavender[py:py + rows, px:px + cols],
                gold[gy:gy + rows, gx:gx + cols],
            )
            coords = cv2.findNonZero(candidates)
            if coords is None:
                continue
            coords = coords.reshape(-1, 2)
            if max_candidates_per_scale > 0 and len(coords) > max_candidates_per_scale:
                stride = max(1, len(coords) // max_candidates_per_scale)
                coords = coords[::stride]
            for start in range(0, len(coords), 4096):
                if time.perf_counter() > deadline:
                    break
                x, y = coords[start:start + 4096].T
                patches = frame_bgr[y[:, None] + ys, x[:, None] + xs, :3].astype(np.float32)
                patches -= patches.mean(axis=1, keepdims=True)
                norms = np.sqrt(np.sum(patches * patches, axis=(1, 2)))
                scores = np.sum(patches * colors, axis=(1, 2)) / np.maximum(norms, 1)
                floor = max(verify_threshold, best[0] if best is not None else verify_threshold)
                hi = np.where(scores >= floor)[0]
                if hi.size == 0:
                    continue
                order = hi[np.argsort(scores[hi])[::-1]]
                checked_centers: list[tuple[int, int]] = []
                for idx in order:
                    sc = float(scores[idx])
                    if best is not None and sc <= best[0]:
                        break
                    x0, y0 = int(x[idx]), int(y[idx])
                    # Skip redundant pixel-adjacent checks on the same rejected blob
                    if any(abs(x0 - cx0) <= 3 and abs(y0 - cy0) <= 3 for cx0, cy0 in checked_centers):
                        continue
                    checked_centers.append((x0, y0))
                    if self.verify_patch(frame_bgr, x0, y0, w, h, strict=strict):
                        best = (sc, float(x0) + w / 2, float(y0) + h / 2)
                        break
                    if len(checked_centers) >= 12:
                        break
        return best

    def all_peaks(
        self,
        frame_bgr: np.ndarray,
        *,
        threshold: float = 0.84,
        min_sep: float = 48.0,
        max_candidates_per_scale: int = 8192,
        budget_ms: float = 220.0,
    ) -> list[tuple[float, float, float]]:
        """Return all spatially distinct verified shiny peaks (score, cx, cy) above threshold via NMS."""
        if frame_bgr is None or frame_bgr.size == 0 or not self.templates:
            return []
        deadline = time.perf_counter() + max(0.05, float(budget_ms) / 1000.0) if budget_ms > 0 else float("inf")
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        lavender = cv2.inRange(hsv, self.lavender_low, self.lavender_high)
        gold = cv2.inRange(hsv, self.gold_low, self.gold_high)
        if not cv2.countNonZero(lavender) or not cv2.countNonZero(gold):
            return []
        gold = cv2.dilate(gold, None)
        height, width = frame_bgr.shape[:2]
        hits: list[tuple[float, float, float, int, int, int, int]] = []
        for h, w, (px, py), (gx, gy), ys, xs, colors in self.templates:
            if time.perf_counter() > deadline:
                break
            rows, cols = height - h + 1, width - w + 1
            if rows <= 0 or cols <= 0:
                continue
            candidates = cv2.bitwise_and(
                lavender[py:py + rows, px:px + cols],
                gold[gy:gy + rows, gx:gx + cols],
            )
            coords = cv2.findNonZero(candidates)
            if coords is None:
                continue
            coords = coords.reshape(-1, 2)
            if max_candidates_per_scale > 0 and len(coords) > max_candidates_per_scale:
                stride = max(1, len(coords) // max_candidates_per_scale)
                coords = coords[::stride]
            for start in range(0, len(coords), 4096):
                if time.perf_counter() > deadline:
                    break
                x, y = coords[start:start + 4096].T
                patches = frame_bgr[y[:, None] + ys, x[:, None] + xs, :3].astype(np.float32)
                patches -= patches.mean(axis=1, keepdims=True)
                norms = np.sqrt(np.sum(patches * patches, axis=(1, 2)))
                scores = np.sum(patches * colors, axis=(1, 2)) / np.maximum(norms, 1)
                mask = np.where(scores >= threshold)[0]
                for idx in mask:
                    x0, y0 = int(x[idx]), int(y[idx])
                    hits.append((float(scores[idx]), float(x0) + w / 2, float(y0) + h / 2, x0, y0, w, h))
        hits.sort(key=lambda item: item[0], reverse=True)
        kept: list[tuple[float, float, float]] = []
        sep2 = float(min_sep) ** 2
        for sc, cx, cy, x0, y0, w, h in hits:
            if all((cx - kx) ** 2 + (cy - ky) ** 2 >= sep2 for _, kx, ky in kept):
                if self.verify_patch(frame_bgr, x0, y0, w, h):
                    kept.append((sc, cx, cy))
                    if len(kept) >= 4:
                        break
        return kept


def load_marker(path: Path | str, config: dict) -> StarcolorMarker:
    marker_path = Path(path)
    if not marker_path.is_absolute():
        marker_path = ROOT / marker_path
    buffer = np.fromfile(str(marker_path), dtype=np.uint8)
    template = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
    if template is None or template.ndim != 3 or template.shape[2] < 4:
        raise ValueError(f"无法读取星彩模板: {marker_path}")
    return StarcolorMarker(template, icon_heights=config.get("icon_heights"), sample_points=config.get("sample_points", 96), hsv=config.get("hsv"))


class StarService:
    """Stateful two-frame confirmation + cooldown around StarcolorMarker."""

    def __init__(
        self,
        config: dict | None = None,
        *,
        marker: StarcolorMarker | None = None,
        marker_path: Path | str | None = None,
        clock: Callable[[], float] = time.monotonic,
        feedback_guard: StarFalsePositiveGuard | None = None,
    ):
        cfg = config or default_store().load("star")
        self.cfg = cfg
        self.clock = clock
        self.scan_height = int(cfg["scan_height"])
        self.threshold = min(max(float(cfg["threshold"]), float(cfg["min_threshold"])), float(cfg["max_threshold"]))
        self.immediate = max(self.threshold, float(cfg["immediate_score"]))
        self.confirm_distance = float(cfg["confirm_distance"])
        self.confirm_frames = max(1, int(cfg["confirm_frames"]))
        self.cooldown = float(cfg["cooldown_sec"])
        self.detect_budget_ms = float(cfg.get("detect_budget_ms", 220.0))
        self.structure_review = bool(cfg.get("structure_review", False))
        self.party_exclusion = bool(cfg.get("party_number_exclusion", False))
        self.party_roi = tuple(cfg.get("party_roi", [0.0, 0.70, 0.26, 1.0]))
        self._marker = marker
        self._marker_path = marker_path or cfg.get("marker_path")
        self.feedback_guard = feedback_guard if feedback_guard is not None else StarFalsePositiveGuard()
        self._lock = threading.RLock()
        self._previous: tuple[float, float, float] | None = None
        self._streak = 0
        self._last_alert_ts = float("-inf")
        self._last_seq: int | None = None
        self._last_frame_ts: float | None = None
        self.last_latency_ms = 0.0
        self._purple_low = tuple((cfg.get("hsv") or {}).get("lavender_low", (104, 36, 110)))
        self._purple_high = tuple((cfg.get("hsv") or {}).get("lavender_high", (155, 255, 255)))
        self._gold_low = tuple((cfg.get("hsv") or {}).get("gold_low", (11, 44, 128)))
        self._gold_high = tuple((cfg.get("hsv") or {}).get("gold_high", (40, 255, 255)))

    def _ensure_marker(self) -> StarcolorMarker:
        if self._marker is None:
            self._marker = load_marker(self._marker_path, self.cfg)
            if self.feedback_guard is not None:
                self._marker.feedback_guard = self.feedback_guard
        return self._marker

    @property
    def ready(self) -> bool:
        try:
            self._ensure_marker()
            return True
        except Exception:
            return False

    def _review_candidate(self, frame: np.ndarray, full_x: float, full_y: float) -> tuple[bool, str | None]:
        """Structural re-check and party-number exclusion for a score candidate."""
        fh, fw = frame.shape[:2]
        nx, ny = full_x / max(1.0, fw), full_y / max(1.0, fh)
        if self.party_exclusion and self.party_roi[0] <= nx <= self.party_roi[2] and self.party_roi[1] <= ny <= self.party_roi[3]:
            return False, "team_number_excluded"
        if not self.structure_review:
            return True, None
        radius = max(8, min(34, int(round(min(fw, fh) * 0.028))))
        cx, cy = int(round(full_x)), int(round(full_y))
        patch = frame[max(0, cy - radius):cy + radius, max(0, cx - radius):cx + radius]
        if patch.size == 0:
            return False, "structure_review_rejected"
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        purple = cv2.inRange(hsv, self._purple_low, self._purple_high)
        gold = cv2.inRange(hsv, self._gold_low, self._gold_high)
        purple_pixels = int(cv2.countNonZero(purple))
        gold_pixels = int(cv2.countNonZero(gold))
        if purple_pixels < 4 or gold_pixels < 3:
            return False, "structure_review_rejected"
        contours, _ = cv2.findContours(purple, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return False, "structure_review_rejected"
        largest = max(cv2.contourArea(c) for c in contours)
        area = float(purple_pixels)
        # A visible badge is a compact connected body with a gold base, not a screen-sized flash.
        if largest < area * 0.35 or area > patch.shape[0] * patch.shape[1] * 0.55:
            return False, "structure_review_rejected"
        return True, None

    def reset(self) -> None:
        with self._lock:
            self._previous = None
            self._streak = 0
            self._last_seq = None
            self._last_frame_ts = None

    def clear_alert(self) -> None:
        with self._lock:
            self._previous = None
            self._streak = 0

    def scan(
        self,
        frame: np.ndarray,
        *,
        ts: float | None = None,
        seq: int | None = None,
        frame_ts: float | None = None,
        pose: tuple[str, float, float] | None = None,
    ) -> StarDetection:
        """Scan one shared frame; returns trigger decision and end-to-end latency."""
        started = time.perf_counter()
        now = self.clock() if ts is None else float(ts)
        if frame is None or frame.size == 0:
            return StarDetection(False, None, None, None, None, None, 0, 0, None, 0.0, now)
        fh, fw = frame.shape[:2]
        if fh > self.scan_height:
            sw = max(1, round(self.scan_height * fw / fh))
            scan = cv2.resize(frame, (sw, self.scan_height), interpolation=cv2.INTER_AREA)
        else:
            scan = frame
        sh, sw = scan.shape[:2]
        marker = self._ensure_marker()
        reinforced_map = False
        if self.feedback_guard is not None and pose is not None:
            reinforced_map, _ = self.feedback_guard.is_reinforced_zone(
                region=str(pose[0] or ""), map_x=pose[1], map_y=pose[2],
            )
        try:
            hit = marker.best(scan, budget_ms=self.detect_budget_ms, strict=reinforced_map)
        except TypeError:
            hit = marker.best(scan)
        detect_done = time.perf_counter()
        with self._lock:
            if seq is not None and seq == self._last_seq:
                # A stalled capture must never confirm a weak candidate with the same frame.
                return StarDetection(False, float(hit[0]) if hit else None, float(hit[1]) if hit else None, float(hit[2]) if hit else None,
                                     float(hit[1] * fw / sw) if hit else None, float(hit[2] * fh / sh) if hit else None, sw, sh, "duplicate_frame", 0.0, now)
            self._last_seq = seq if seq is not None else self._last_seq
            triggered = False
            reason: str | None = None
            candidate_ok = True
            reinforced = reinforced_map
            eff_threshold = self.threshold
            eff_confirm = self.confirm_frames
            if hit is not None and hit[0] >= self.threshold:
                score, cx, cy = hit
                full_x_review, full_y_review = cx * fw / sw, cy * fh / sh
                if self.feedback_guard is not None:
                    screen_reinforced, _ = self.feedback_guard.is_reinforced_zone(
                        nx=full_x_review / max(1.0, fw),
                        ny=full_y_review / max(1.0, fh),
                    )
                    if screen_reinforced:
                        reinforced = True
                if reinforced:
                    eff_threshold = max(self.threshold + 0.05, 0.90)
                    eff_confirm = max(self.confirm_frames, 3)
                    if score < eff_threshold:
                        candidate_ok = False
                        reason = "reinforced_zone_below_threshold"
                if candidate_ok:
                    candidate_ok, reject_reason = self._review_candidate(frame, full_x_review, full_y_review)
                    if not candidate_ok:
                        reason = reject_reason
                if not candidate_ok:
                    self._previous = None
                    self._streak = 0
            if hit is not None and hit[0] >= eff_threshold and candidate_ok:
                score, cx, cy = hit
                close = False
                if self._previous is not None:
                    dx = cx - self._previous[1]
                    dy = cy - self._previous[2]
                    close = (dx * dx + dy * dy) ** 0.5 <= self.confirm_distance
                self._streak = self._streak + 1 if close else 1
                if not reinforced and score >= self.immediate:
                    triggered, reason = True, "immediate"
                elif self._streak >= eff_confirm:
                    triggered, reason = True, ("reinforced_confirm" if reinforced else "two_frame")
                self._previous = (score, cx, cy)
            else:
                self._previous = None
                self._streak = 0
            if triggered and now - self._last_alert_ts >= self.cooldown:
                self._last_alert_ts = now
            elif triggered:
                triggered, reason = False, "cooldown"
        if frame_ts is not None:
            # Frame.ts and ``now`` share CaptureHub's monotonic clock: end-to-end trigger latency.
            latency_ms = max(0.0, now - float(frame_ts)) * 1000.0
        else:
            latency_ms = (detect_done - started) * 1000.0
        if hit is None:
            return StarDetection(False, None, None, None, None, None, sw, sh, reason, round(latency_ms, 2), now)
        score, cx, cy = hit
        self.last_latency_ms = latency_ms
        peaks_full: list[tuple[float, float, float]] = []
        if triggered:
            try:
                raw_peaks = marker.all_peaks(scan, threshold=self.threshold, budget_ms=self.detect_budget_ms)
            except Exception:
                raw_peaks = []
            for p_sc, p_cx, p_cy in raw_peaks:
                fx, fy = p_cx * fw / sw, p_cy * fh / sh
                ok_p, _ = self._review_candidate(frame, fx, fy)
                if ok_p:
                    peaks_full.append((round(float(p_sc), 4), round(float(fx), 1), round(float(fy), 1)))
            if not peaks_full:
                peaks_full.append((round(float(score), 4), round(float(cx * fw / sw), 1), round(float(cy * fh / sh), 1)))
        return StarDetection(
            triggered=triggered,
            score=round(float(score), 4),
            x=round(float(cx), 1),
            y=round(float(cy), 1),
            full_x=round(float(cx * fw / sw), 1),
            full_y=round(float(cy * fh / sh), 1),
            scan_width=sw,
            scan_height=sh,
            reason=reason,
            latency_ms=round(latency_ms, 2),
            ts=now,
            peaks=tuple(peaks_full),
        )
