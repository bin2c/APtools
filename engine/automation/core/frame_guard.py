"""Frame provenance, freshness, sequence and recognition-generation guard.

Every motion decision (route, shiny, boss) must pass through this guard using the
real frame metadata supplied by the capture layer.  A frame older than the
configured lease window (default 130 ms) is never accepted for a decision, never
renews a held-input lease and never advances an altitude timer.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Iterable

DEFAULT_MAX_AGE_SEC = 0.13
UNTRUSTED_SOURCES = frozenset({"", "unknown", "none", "null", "stale", "invalid", "foreign"})


def frame_age(frame: Any, now: float) -> float | None:
    try:
        ts = float(getattr(frame, "ts"))
    except (TypeError, ValueError, AttributeError):
        return None
    if not math.isfinite(ts) or ts <= 0.0:
        return None
    return float(now) - ts


def validate_frame(frame: Any, now: float, *, max_age_sec: float = DEFAULT_MAX_AGE_SEC,
                   last_seq: int | None = None, trusted_sources: Iterable[str] | None = None,
                   require_source: bool = True, future_tolerance: float = 0.05) -> tuple[bool, str]:
    """Validate a capture frame.  Returns ``(ok, reason)``; never mutates anything."""
    if frame is None:
        return False, "no_frame"
    seq = getattr(frame, "seq", None)
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        return False, "invalid_seq"
    if last_seq is not None and seq <= int(last_seq):
        return False, "duplicate_or_old_seq"
    if require_source:
        source = getattr(frame, "source", None)
        if not isinstance(source, str) or not source.strip():
            return False, "untrusted_source"
        if source.strip().lower() in UNTRUSTED_SOURCES:
            return False, "untrusted_source"
        if trusted_sources is not None and source not in set(trusted_sources):
            return False, "untrusted_source"
    ts = getattr(frame, "ts", None)
    if isinstance(ts, bool):
        return False, "invalid_ts"
    try:
        ts = float(ts)
    except (TypeError, ValueError):
        return False, "invalid_ts"
    if not math.isfinite(ts) or ts <= 0.0:
        return False, "invalid_ts"
    now = float(now)
    if ts > now + float(future_tolerance):
        return False, "future_frame"
    age = now - ts
    if age > float(max_age_sec) + 1e-9:
        return False, "stale_frame"
    return True, "ok"


class FrameGate:
    """Per-task gate with a monotonic decision sequence and a recognition epoch.

    ``bump()`` invalidates results of recognitions that started before a
    teleport, pause, cancel or region change while keeping frame sequence
    monotonic.  ``begin_recognition()`` returns the current epoch; callers must
    compare it after a potentially slow locate/scan before applying the result.
    """

    def __init__(self, *, max_age_sec: float = DEFAULT_MAX_AGE_SEC,
                 clock: Callable[[], float] | None = None,
                 trusted_sources: Iterable[str] | None = None):
        self.max_age_sec = float(max_age_sec)
        self.clock = clock
        self.trusted_sources = tuple(trusted_sources) if trusted_sources is not None else None
        self.generation = 0
        self.epoch_seq = -1
        self.last_observed_seq = -1
        self.last_decided_seq = -1
        self.last_reason = "init"
        self.rejected: dict[str, int] = {}

    def observe(self, frame: Any) -> None:
        seq = getattr(frame, "seq", None)
        if isinstance(seq, int) and not isinstance(seq, bool) and seq > self.last_observed_seq:
            self.last_observed_seq = int(seq)

    def begin_recognition(self) -> int:
        return self.generation

    def generation_valid(self, token: int) -> bool:
        return int(token) == self.generation

    def bump(self, reason: str = "reset", at_seq: int | None = None) -> int:
        if at_seq is not None:
            self.epoch_seq = max(self.epoch_seq, int(at_seq))
        elif self.last_observed_seq >= 0:
            self.epoch_seq = max(self.epoch_seq, self.last_observed_seq)
        self.generation += 1
        self.last_reason = f"bump:{reason}"
        return self.generation

    def invalidate_inflight(self, reason: str = "changed") -> int:
        self.generation += 1
        self.last_reason = f"inflight:{reason}"
        return self.generation

    def _reject(self, reason: str) -> tuple[bool, str]:
        self.last_reason = reason
        self.rejected[reason] = self.rejected.get(reason, 0) + 1
        return False, reason

    def accept_frame(self, frame: Any, now: float | None = None) -> tuple[bool, str]:
        now = float(self.clock()) if now is None else float(now)
        ok, reason = validate_frame(frame, now, max_age_sec=self.max_age_sec,
                                    last_seq=self.last_decided_seq, trusted_sources=self.trusted_sources)
        if not ok:
            return self._reject(reason)
        seq = int(frame.seq)
        if seq <= self.epoch_seq:
            return self._reject("pre_epoch_frame")
        self.last_decided_seq = seq
        self.last_observed_seq = max(self.last_observed_seq, seq)
        self.last_reason = "ok"
        return True, "ok"

    def accept_recognition(self, token: int, frame: Any, now: float | None = None) -> tuple[bool, str]:
        """Re-check the frame and the recognition epoch after a slow recognition."""
        if not self.generation_valid(token):
            return self._reject("generation_changed")
        now = float(self.clock()) if now is None else float(now)
        ok, reason = validate_frame(frame, now, max_age_sec=self.max_age_sec,
                                    trusted_sources=self.trusted_sources)
        if not ok:
            return self._reject(f"post_recognition_{reason}")
        return True, "ok"
