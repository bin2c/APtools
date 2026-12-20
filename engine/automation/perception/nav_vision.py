"""Navigation vision: distance marker OCR parsing, stuck optical flow, interact icons."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
import time
from typing import Any, Callable

import cv2
import numpy as np


@dataclass(frozen=True)
class DistanceMarker:
    norm_x: float
    norm_y: float
    meters: int
    text: str = ""


def parse_distance_text(text: str) -> int | None:
    """Parse an OCR'd tracking distance such as ``108m`` / ``27米``."""
    compact = re.sub(r"\s+", "", text or "")
    compact = compact.replace("Ｍ", "M").replace("ｍ", "m")
    match = re.search(r"(?<![\d.])(\d{1,4})[mM米]$", compact)
    if not match:
        return None
    value = int(match.group(1))
    return value if 1 <= value <= 2500 else None


class DistanceMarkerReader:
    def __init__(self, config: dict | None = None):
        cfg = config or {}
        self.roi = tuple(cfg.get("marker_roi", (0.08, 0.12, 0.92, 0.78)))
        self.exclude_left = float(cfg.get("marker_center_exclude_left", 0.24))
        self.exclude_top = float(cfg.get("marker_center_exclude_top", 0.45))
        self.max_meters = int(cfg.get("max_marker_meters", 2500))

    def from_lines(self, lines: list[dict], crop_w: int, crop_h: int) -> DistanceMarker | None:
        x0, y0, x1, y1 = self.roi
        span_x, span_y = x1 - x0, y1 - y0
        candidates: list[DistanceMarker] = []
        for line in lines:
            meters = parse_distance_text(str(line.get("text", "")))
            if meters is None or meters > self.max_meters:
                continue
            cx = x0 + ((float(line.get("x", 0)) + float(line.get("w", 0)) * 0.5) / max(1, crop_w)) * span_x
            cy = y0 + ((float(line.get("y", 0)) + float(line.get("h", 0)) * 0.5) / max(1, crop_h)) * span_y
            if cx < self.exclude_left and cy < self.exclude_top:
                continue
            candidates.append(DistanceMarker(cx, cy, meters, str(line.get("text", ""))))
        if not candidates:
            return None
        candidates.sort(key=lambda marker: abs(marker.norm_x - 0.5))
        return candidates[0]

    def read(self, frame: np.ndarray, ocr: Any) -> DistanceMarker | None:
        """Read the tracking distance label using shared-frame OCR lines.

        ``OcrService.recognize_region`` returns every line in full-frame pixels
        (both region and full-frame fallback paths), so normalize directly from
        the frame dimensions instead of re-projecting crop-relative coordinates.
        """
        if frame is None or frame.size == 0:
            return None
        result = ocr.recognize_region(frame, self.roi, scale=1.25)
        frame_h, frame_w = frame.shape[:2]
        candidates: list[DistanceMarker] = []
        for line in result.lines:
            meters = parse_distance_text(str(line.get("text", "")))
            if meters is None or meters > self.max_meters:
                continue
            cx = (float(line.get("x", 0)) + float(line.get("w", 0)) * 0.5) / max(1, frame_w)
            cy = (float(line.get("y", 0)) + float(line.get("h", 0)) * 0.5) / max(1, frame_h)
            if cx < self.roi[0] or cx > self.roi[2] or cy < self.roi[1] or cy > self.roi[3]:
                continue
            if cx < self.exclude_left and cy < self.exclude_top:
                continue
            candidates.append(DistanceMarker(cx, cy, meters, str(line.get("text", ""))))
        if not candidates:
            return None
        candidates.sort(key=lambda marker: abs(marker.norm_x - 0.5))
        return candidates[0]


@dataclass(frozen=True)
class StuckReport:
    stuck: bool
    displacement: float
    optical_flow: float | None
    stalled_sec: float
    ts: float


class StuckDetector:
    """Detects lack of positional progress, with frame optical flow as secondary evidence."""

    def __init__(self, config: dict | None = None, *, clock: Callable[[], float] = time.monotonic):
        cfg = config or {}
        self.progress_epsilon = float(cfg.get("progress_epsilon", 22.0))
        self.progress_window = float(cfg.get("progress_window_sec", 2.0))
        self.flow_min = float(cfg.get("optical_flow_min", 0.4))
        self.clock = clock
        self._anchor: tuple[float, float] | None = None
        self._progress_at = float("-inf")
        self._prev_gray: np.ndarray | None = None
        self._last_flow: float | None = None
        self._last_ts = float("-inf")

    def reset(self) -> None:
        self._anchor = None
        self._progress_at = float("-inf")
        self._prev_gray = None
        self._last_flow = None
        self._last_ts = float("-inf")

    def start(self, pose: tuple[float, float] | None, ts: float | None = None) -> None:
        self._anchor = (float(pose[0]), float(pose[1])) if pose is not None else None
        self._progress_at = self.clock() if ts is None else ts

    @staticmethod
    def flow_magnitude(prev_gray: np.ndarray, cur_gray: np.ndarray) -> float | None:
        if prev_gray is None or cur_gray is None or prev_gray.shape != cur_gray.shape:
            return None
        if prev_gray.size == 0 or float(prev_gray.std()) < 1.0 or float(cur_gray.std()) < 1.0:
            return None
        try:
            (dx, dy), _response = cv2.phaseCorrelate(np.float32(prev_gray), np.float32(cur_gray))
            return float(math.hypot(dx, dy))
        except cv2.error:
            return None

    def observe(self, pose: tuple[float, float] | None, ts: float | None = None, frame: np.ndarray | None = None) -> StuckReport:
        now = self.clock() if ts is None else float(ts)
        gray = None
        if frame is not None and frame.size:
            small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        if gray is not None and self._prev_gray is not None:
            self._last_flow = self.flow_magnitude(self._prev_gray, gray)
        if gray is not None:
            self._prev_gray = gray
        if pose is not None:
            if self._anchor is None:
                self._anchor = (float(pose[0]), float(pose[1]))
                self._progress_at = now
            else:
                displacement = math.hypot(pose[0] - self._anchor[0], pose[1] - self._anchor[1])
                if displacement >= self.progress_epsilon:
                    self._anchor = (float(pose[0]), float(pose[1]))
                    self._progress_at = now
        stalled = max(0.0, now - self._progress_at) if self._anchor is not None else 0.0
        displacement = math.hypot(pose[0] - self._anchor[0], pose[1] - self._anchor[1]) if (pose is not None and self._anchor is not None) else 0.0
        stuck = self._anchor is not None and stalled >= self.progress_window
        if pose is None and self._last_flow is not None:
            stuck = stalled >= self.progress_window and self._last_flow < self.flow_min
        self._last_ts = now
        return StuckReport(bool(stuck), round(displacement, 2), round(self._last_flow, 3) if self._last_flow is not None else None, round(stalled, 2), now)


@dataclass(frozen=True)
class InteractHint:
    present: bool
    confidence: float
    norm_x: float | None
    norm_y: float | None
    kind: str = "unknown"


class InteractDetector:
    """Real HUD interaction prompt: white capsule + separate ``[F]`` key region."""

    def __init__(self, config: dict | None = None):
        cfg = config or {}
        self.roi = tuple(cfg.get("roi", cfg.get("prompt_roi", (0.588, 0.495, 0.752, 0.552))))
        self.key_roi = tuple(cfg["key_roi"]) if cfg.get("key_roi") else None
        self.white_s_max = float(cfg.get("white_s_max", 60))
        self.white_v_min = float(cfg.get("white_v_min", 185))
        self.min_ratio = float(cfg.get("min_white_ratio", 0.25))
        self.max_ratio = float(cfg.get("max_white_ratio", 1.0))
        self.key_min = float(cfg.get("key_white_min", 0.0))
        self.key_max = float(cfg.get("key_white_max", 1.0))
        self.template_path = cfg.get("template")
        self._template = None
        if self.template_path:
            self._template = cv2.imread(str(self.template_path), cv2.IMREAD_COLOR)

    def _crop(self, frame: np.ndarray, roi) -> tuple[np.ndarray, int, int]:
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = int(roi[0] * w), int(roi[1] * h), min(w, int(roi[2] * w)), min(h, int(roi[3] * h))
        return frame[y1:y2, x1:x2], x1, y1

    def _white_mask(self, crop: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        return ((hsv[:, :, 1] <= self.white_s_max) & (hsv[:, :, 2] >= self.white_v_min)).astype(np.uint8)

    def detect(self, frame: np.ndarray, template: np.ndarray | None = None) -> InteractHint:
        if frame is None or frame.size == 0:
            return InteractHint(False, 0.0, None, None)
        h, w = frame.shape[:2]
        crop, x1, y1 = self._crop(frame, self.roi)
        if crop.size == 0:
            return InteractHint(False, 0.0, None, None)
        tpl = template if template is not None else self._template
        if tpl is not None and tpl.size and tpl.shape[0] <= crop.shape[0] and tpl.shape[1] <= crop.shape[1]:
            result = cv2.matchTemplate(crop, tpl, cv2.TM_CCOEFF_NORMED)
            _min_v, max_v, _min_loc, max_loc = cv2.minMaxLoc(result)
            present = max_v >= 0.72
            cx = x1 + max_loc[0] + tpl.shape[1] / 2
            cy = y1 + max_loc[1] + tpl.shape[0] / 2
            return InteractHint(bool(present), round(float(max_v), 3), cx / w if present else None, cy / h if present else None)
        mask = self._white_mask(crop)
        ratio = float(mask.mean())
        present = self.min_ratio <= ratio <= self.max_ratio
        if present and self.key_roi is not None:
            key_crop, _kx, _ky = self._crop(frame, self.key_roi)
            key_ratio = float(self._white_mask(key_crop).mean()) if key_crop.size else 0.0
            present = self.key_min <= key_ratio <= self.key_max
        if not present:
            return InteractHint(False, round(ratio, 4), None, None)
        ys, xs = np.nonzero(mask)
        cx = x1 + float(xs.mean())
        cy = y1 + float(ys.mean())
        return InteractHint(True, round(ratio, 4), cx / w, cy / h)
