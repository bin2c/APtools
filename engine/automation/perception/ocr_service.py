"""Unified OCR wrapper: region OCR first, full-frame fallback when needed.

Built on ``engine/ocr_core.py`` (bounded retries, coordinate restoration).
Engines are injected/lazy so perception stays free of input imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import sys
from typing import Any, Callable

import numpy as np

_ENGINE_DIR = Path(__file__).resolve().parents[2]
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))

import ocr_core  # noqa: E402


class OcrUnavailable(RuntimeError):
    pass


@dataclass
class OcrRegionResult:
    lines: list[dict] = field(default_factory=list)
    text: str = ""
    source: str = "region"
    attempts: int = 0
    roi: tuple[float, float, float, float] | None = None
    crop_size: tuple[int, int] = (0, 0)

    def compact(self) -> str:
        return "".join(self.text.split())


def _rapid_detect_factory():
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
    except Exception as exc:  # pragma: no cover - optional runtime
        raise OcrUnavailable("本机未安装文字识别组件") from exc
    engine = RapidOCR()

    def detect(image: np.ndarray):
        rows, _ = engine(image)
        lines = []
        for box, text, score in rows or []:
            if not str(text).strip():
                continue
            xs, ys = zip(*box)
            lines.append(dict(text=str(text).strip(), score=float(score), x=float(min(xs)), y=float(min(ys)),
                              w=float(max(xs) - min(xs)), h=float(max(ys) - min(ys))))
        return lines

    return detect


class OcrService:
    """Region-first OCR with optional full-frame fallback and crop→frame translation."""

    def __init__(self, engine: Callable[[np.ndarray], list[dict]] | None = None, *, fallback_full_screen: bool = True):
        self._engine = engine
        self._fallback = fallback_full_screen
        self._unavailable: str | None = None

    @property
    def available(self) -> bool:
        if self._engine is not None:
            return True
        try:
            self._engine = _rapid_detect_factory()
            return True
        except OcrUnavailable as exc:
            self._unavailable = str(exc)
            return False

    def _detect(self, image: np.ndarray) -> list[dict]:
        if self._engine is None and not self.available:
            raise OcrUnavailable(self._unavailable or "文字识别组件不可用")
        assert self._engine is not None
        return self._engine(image)

    @staticmethod
    def crop_roi(frame: np.ndarray, roi: tuple[float, float, float, float] | None) -> tuple[np.ndarray, int, int]:
        h, w = frame.shape[:2]
        if roi is None:
            return frame, 0, 0
        x1 = max(0, min(w - 1, int(round(roi[0] * w))))
        y1 = max(0, min(h - 1, int(round(roi[1] * h))))
        x2 = max(x1 + 1, min(w, int(round(roi[2] * w))))
        y2 = max(y1 + 1, min(h, int(round(roi[3] * h))))
        return frame[y1:y2, x1:x2], x1, y1

    def recognize_region(self, frame: np.ndarray, roi: tuple[float, float, float, float] | None = None, *, scale: float = 1.5, fallback: bool | None = None) -> OcrRegionResult:
        if frame is None or frame.size == 0:
            return OcrRegionResult()
        crop, ox, oy = self.crop_roi(frame, roi)
        attempts = 0
        lines: list[dict] = []
        if not self._engine and not self.available:
            return OcrRegionResult(source="unavailable")
        attempts += 1
        try:
            lines = ocr_core.read_crop(crop, scale, self._detect)
        except Exception:
            lines = []
        source = "region"
        if not lines and (self._fallback if fallback is None else fallback) and roi is not None:
            attempts += 1
            full: list[dict] = []
            try:
                full = ocr_core.read_crop(frame, scale, self._detect)
            except Exception:
                full = []
            h, w = frame.shape[:2]
            x1 = max(0, int(round(roi[0] * w)))
            y1 = max(0, int(round(roi[1] * h)))
            x2 = min(w, int(round(roi[2] * w)))
            y2 = min(h, int(round(roi[3] * h)))
            for line in full:
                cx = line.get("x", 0) + line.get("w", 0) / 2
                cy = line.get("y", 0) + line.get("h", 0) / 2
                if x1 - 2 <= cx <= x2 + 2 and y1 - 2 <= cy <= y2 + 2:
                    lines.append({**line, "x": line["x"] - ox, "y": line["y"] - oy})
            source = "full_fallback"
        # Restore coordinates to the full frame.
        full_lines = []
        for line in lines:
            full_lines.append({**line, "x": line.get("x", 0) + ox, "y": line.get("y", 0) + oy})
        text = " ".join(str(line.get("text", "")).strip() for line in full_lines if str(line.get("text", "")).strip())
        return OcrRegionResult(lines=full_lines, text=text, source=source, attempts=attempts, roi=roi, crop_size=(int(crop.shape[1]), int(crop.shape[0])))

    def read_lines(self, frame: np.ndarray, roi: tuple[float, float, float, float] | None = None, **kwargs) -> list[dict]:
        return self.recognize_region(frame, roi, **kwargs).lines

    def find_text(self, frame: np.ndarray, keywords: tuple[str, ...] | list[str], roi: tuple[float, float, float, float] | None = None, *, min_score: float = 0.55) -> tuple[float, float] | None:
        """Return center in normalized full-frame coordinates for the first keyword hit."""
        result = self.recognize_region(frame, roi)
        h, w = frame.shape[:2]
        for line in result.lines:
            if float(line.get("score", 1.0)) < min_score:
                continue
            compact = "".join(str(line.get("text", "")).split())
            if any(keyword in compact for keyword in keywords):
                return (float(line["x"]) + float(line["w"]) / 2) / max(1, w), (float(line["y"]) + float(line["h"]) / 2) / max(1, h)
        return None


def lines_text(result: OcrRegionResult) -> str:
    return result.text
