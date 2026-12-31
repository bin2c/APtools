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

    def rebind_hwnd(self, new_hwnd: int) -> None:
        """Hot-rebind the underlying Boss window capture after an automatic game restart."""
        rebind = getattr(self.cap, "rebind_hwnd", None)
        if callable(rebind):
            rebind(int(new_hwnd))
        self._last_sample_ts = None
        self.frame = None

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
            return False
    return True


def is_breakpoint_paused(backend: Any) -> bool:
    """Return True when the user explicitly toggled F8 breakpoint pause on this backend."""
    if getattr(backend, "breakpoint_paused", False) is True:
        return True
    raw = getattr(backend, "raw", None)
    return getattr(raw, "breakpoint_paused", False) is True if raw is not None else False


def set_breakpoint_paused(backend: Any, paused: bool) -> None:
    """Set breakpoint-pause state on both wrapper and underlying raw input backend."""
    for target in (backend, getattr(backend, "raw", None)):
        if target is None:
            continue
        try:
            setattr(target, "breakpoint_paused", bool(paused))
        except Exception:
            pass


def should_auto_refocus(backend: Any) -> bool:
    """Return True when losing focus should automatically bring the game window back to foreground."""
    for target in (backend, getattr(backend, "raw", None)):
        if target is None:
            continue
        val = getattr(target, "auto_refocus", None)
        if isinstance(val, bool):
            return val
    return callable(getattr(backend, "reactivate_window", None)) or callable(
        getattr(getattr(backend, "raw", None), "reactivate_window", None)
    )


def reactivate_backend_window(backend: Any) -> bool:
    """Bring the bound game window back to foreground if supported by the backend."""
    fn = getattr(backend, "reactivate_window", None)
    if not callable(fn):
        raw = getattr(backend, "raw", None)
        fn = getattr(raw, "reactivate_window", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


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
    refocus_interval_sec: float = 1.2,
) -> float:
    """Handle focus loss and F8 breakpoint pause cleanly.

    - During normal execution (NOT breakpoint-paused): automatically restores the bound game
      window to foreground on focus loss so transient focus steals never stall farming.
    - During F8 breakpoint pause: releases keys and waits quietly WITHOUT stealing focus back,
      so the user can freely use other apps; pressing F8 again restores foreground and resumes.
    Returns the number of seconds spent paused so callers can extend deadlines/timers.
    """
    bp_paused = is_breakpoint_paused(backend)
    if is_backend_foreground(backend) and not bp_paused:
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

    lost_at = clock()
    auto_refocus = should_auto_refocus(backend)
    last_refocus_at = -1e9

    # Fast path: accidental focus loss while running -> try immediate auto-refocus first.
    if not bp_paused and auto_refocus and not is_backend_foreground(backend):
        last_refocus_at = clock()
        if reactivate_backend_window(backend):
            sleep(0.12)
            if is_backend_foreground(backend) and not is_breakpoint_paused(backend):
                if session is not None:
                    try:
                        session.touch()
                    except Exception:
                        pass
                return max(0.0, clock() - lost_at)

    if on_pause is not None:
        try:
            on_pause()
        except Exception:
            pass

    was_bp_paused = bp_paused
    while is_breakpoint_paused(backend) or not is_backend_foreground(backend):
        if stop_event is not None and stop_event.is_set():
            break
        if session is not None and getattr(session, "cancelled", False):
            break
        now_bp = is_breakpoint_paused(backend)
        if not now_bp and auto_refocus and not is_backend_foreground(backend):
            now = clock()
            # Immediately refocus on resume from F8, or retry periodically on accidental focus steal.
            if was_bp_paused or (now - last_refocus_at) >= max(0.3, float(refocus_interval_sec)):
                last_refocus_at = now
                if reactivate_backend_window(backend):
                    sleep(0.12)
                    was_bp_paused = False
                    continue
        was_bp_paused = now_bp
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
