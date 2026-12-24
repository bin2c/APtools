"""Shared capture/OCR helpers for the ROUND-005 Boss runtime."""

from __future__ import annotations

import json
import math
from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any, Callable

from ..backends.capture_hub import Frame

# core/boss_io.py -> parents[2] is engine/automation, parents[3] is project root.
ROOT = Path(__file__).resolve().parents[3]
PRESET_DIR = ROOT / "engine" / "boss_presets"


class CaptureFrameBus:
    """Expose the existing boss capture as a single-frame-seq shared bus."""

    def __init__(self, cap: Any, clock: Callable[[], float] = time.monotonic,
                 *, max_age_sec: float = 0.13, source: str = "boss-capture"):
        self.cap, self.clock = cap, clock
        self.max_age_sec = float(max_age_sec)
        self.source = str(source)
        self._seq = 0
        self._last_sample_ts: float | None = None
        self.frame: Frame | None = None
        self.hud: Any = None

    @property
    def last_seq(self) -> int:
        return self._seq

    def latest(self) -> Frame | None:
        sample = getattr(self.cap, "latest", None)
        if sample is None:
            return None
        try:
            stamp, image = sample
            stamp = float(stamp)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(stamp) or stamp <= 0.0:
            return None
        if self._last_sample_ts is None or stamp > self._last_sample_ts:
            self._last_sample_ts = stamp
            self._seq += 1
            self.frame = Frame(self._seq, stamp, time.time(), image, source=self.source)
        if self.frame is not None:
            age = self.clock() - self.frame.ts
            if age > self.max_age_sec or age < -0.05:
                return None
        return self.frame

    def wait_next(self, after_seq: int, timeout: float = 0.05) -> Frame | None:
        started = self.clock()
        deadline = started + max(0.0, float(timeout))
        first = True
        while first or self.clock() < deadline:
            frame = self.latest()
            if frame is not None and frame.seq > after_seq:
                return frame
            first = False
            now = self.clock()
            if now <= started:
                break  # a scripted clock that does not advance cannot wait
            time.sleep(0.008)
        return None


class LegacyBoxOcrAdapter:
    """Normalize the existing OCR worker output to full-frame pixel lines."""

    def __init__(self, worker: Any):
        self.worker = worker

    def recognize_region(self, image: Any, roi: tuple | list, scale: float = 1.0):
        h, w = image.shape[:2]
        x1, y1 = max(0, min(w - 1, int(roi[0] * w))), max(0, min(h - 1, int(roi[1] * h)))
        x2, y2 = max(x1 + 1, min(w, int(roi[2] * w))), max(y1 + 1, min(h, int(roi[3] * h)))
        crop = image[y1:y2, x1:x2]
        if crop.size == 0 or self.worker is None:
            return SimpleNamespace(lines=[], text="")
        result = self.worker.recognize(crop, scale=scale) or {}
        lines = []
        for raw in result.get("lines", []) or []:
            lines.append({**raw, "x": float(raw.get("x", 0)) + x1, "y": float(raw.get("y", 0)) + y1})
        return SimpleNamespace(lines=lines, text=str(result.get("text", "")))


def load_preset_for(target: Any) -> tuple[dict | None, str]:
    if target.preset_key:
        path = PRESET_DIR / f"{target.preset_key}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8-sig")), str(target.preset_key)
        except (OSError, ValueError):
            return None, str(target.preset_key)
    if target.name == "森彩灵蝶":
        try:
            src = json.loads((PRESET_DIR / "ap108_0006.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None, "challenge_sencai"
        anchor = src.get("anchor") or {}
        data = {"name": "森彩灵蝶", "region": src.get("region", "xysg"), "anchor": anchor,
                "points": [anchor.get("landing", [anchor.get("x", 0), anchor.get("y", 0)]),
                           [anchor.get("x", 0), anchor.get("y", 0)]], "land": None, "lift": {}}
        return data, "challenge_sencai"
    return None, ""


def held_apply(backend: Any, held: set[str], key: str, down: bool) -> None:
    if down and key in held:
        # A lease expiry can release the physical key outside this loop.
        actual = getattr(getattr(backend, "keyguard", None), "pressed_keys", None)
        if actual is not None and not callable(actual) and key not in actual:
            held.discard(key)
    if down and key not in held:
        backend.key_down(key)
        held.add(key)
    elif not down and key in held:
        backend.key_up(key)
        held.discard(key)


def release_held(backend: Any, held: set[str], keys: tuple[str, ...] | None = None) -> None:
    for key in list(held):
        if keys is not None and key not in keys:
            continue
        try:
            backend.key_up(key)
        except Exception:
            pass
        held.discard(key)


def is_backend_foreground(backend: Any) -> bool:
    """Return True when the bound game window is foreground (or backend has no focus guard)."""
    fn = getattr(backend, "_is_foreground", None)
    if not callable(fn):
        raw = getattr(backend, "raw", None)
        fn = getattr(raw, "_is_foreground", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return True
    return True


def wait_for_focus(
    backend: Any,
    *,
    stop_event: Any = None,
    session: Any = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    on_pause: Callable[[], None] | None = None,
    on_resume: Callable[[float], None] | None = None,
    release_fn: Callable[[], None] | None = None,
) -> float:
    """If the game window lost focus, release keys and pause silently until foreground returns.

    Returns the number of seconds spent paused so callers can extend deadlines/timers.
    """
    if is_backend_foreground(backend):
        return 0.0
    if release_fn is not None:
        try:
            release_fn()
        except Exception:
            pass
    try:
        backend.emergency_stop()
    except Exception:
        try:
            backend.keyguard.release_all()
        except Exception:
            pass
    if on_pause is not None:
        try:
            on_pause()
        except Exception:
            pass
    lost_at = clock()
    while not is_backend_foreground(backend):
        if stop_event is not None and stop_event.is_set():
            break
        if session is not None and getattr(session, "cancelled", False):
            break
        sleep(0.1)
    paused_sec = max(0.0, clock() - lost_at)
    stopped = (stop_event is not None and stop_event.is_set()) or (
        session is not None and getattr(session, "cancelled", False)
    )
    if not stopped:
        if session is not None:
            try:
                session.touch()
            except Exception:
                pass
        if on_resume is not None:
            try:
                on_resume(paused_sec)
            except Exception:
                pass
    return paused_sec
