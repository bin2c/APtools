"""Measured view-direction coverage and largest-gap sweep planning."""

from __future__ import annotations

from dataclasses import dataclass
import math

from .contracts import wrap_deg
from ..perception.heading import normalize_deg


@dataclass(frozen=True)
class TurnAction:
    target_deg: float
    delta_deg: float
    counts: int
    generation: int
    step_index: int


@dataclass(frozen=True)
class SweepSummary:
    complete: bool
    reason: str
    observed: tuple[float, ...]
    largest_gap_deg: float
    steps: int
    valid_frames: int
    rejected: dict[str, int]


class SweepController:
    def __init__(self, config: dict | None = None):
        cfg = config or {}
        self.step_deg = float(cfg.get("step_deg", 40.0))
        self.max_gap_deg = float(cfg.get("max_gap_deg", 48.0))
        self.min_step_deg = float(cfg.get("min_step_deg", 5.0))
        self.max_turn_deg = float(cfg.get("max_turn_deg", 110.0))
        self.gain_deg_per_count = float(cfg.get("gain_deg_per_count", 0.08))
        self.max_counts = int(cfg.get("max_counts", 720))
        self.max_steps = int(cfg.get("max_steps", 14))
        self.time_budget_sec = float(cfg.get("time_budget_sec", 45.0))
        self.unchanged_epsilon = float(cfg.get("changed_epsilon_deg", 0.6))
        self.generation = 0
        self.observed: set[float] = set()
        self.rejected_counts: dict[str, int] = {}
        self.valid_frames = 0
        self.steps = 0
        self.started_at: float | None = None
        self._last_frame_seq: int | None = None
        self._pending: TurnAction | None = None
        self._pending_start_heading: float | None = None
        self.last_target: float | None = None

    # -- coverage stats --------------------------------------------------
    def _norm_key(self, angle: float) -> float:
        return round(float(angle) % 360.0, 2)

    def largest_gap(self) -> tuple[float, float, float | None, float | None]:
        """Return (gap_deg, midpoint_deg, gap_start, gap_end)."""
        if not self.observed:
            return 360.0, 0.0, None, None
        values = sorted(self.observed)
        if len(values) == 1:
            return 360.0, self._norm_key(values[0] + 180.0), values[0], values[0]
        best_gap, best_start, best_end = -1.0, values[0], values[0]
        for idx, start in enumerate(values):
            end = values[(idx + 1) % len(values)]
            gap = (end - start) % 360.0
            if gap <= 1e-6 and len(values) > 1:
                gap = 360.0
            if gap > best_gap:
                best_gap, best_start, best_end = gap, start, end
        midpoint = (best_start + best_gap / 2.0) % 360.0
        return best_gap, midpoint, best_start, best_end

    @property
    def max_gap_deg_actual(self) -> float:
        return self.largest_gap()[0]

    def coverage_complete(self) -> bool:
        return bool(self.observed) and self.largest_gap()[0] <= self.max_gap_deg + 1e-6

    def next_target(self) -> float:
        gap, midpoint, _s, _e = self.largest_gap()
        self.last_target = midpoint if gap > self.max_gap_deg else midpoint % 360.0
        return self.last_target

    # -- lifecycle / reset on battle movement ----------------------------
    def start(self, now: float) -> None:
        self.started_at = float(now)
        self.generation += 1
        self.observed.clear()
        self._pending = None
        self._pending_start_heading = None
        self._last_frame_seq = None

    def reset_for_layout_change(self, reason: str = "battle_or_position_change") -> None:
        self.generation += 1
        self.observed.clear()
        self._pending = None
        self._pending_start_heading = None
        self._last_frame_seq = None
        self.reject(reason)

    def reject(self, reason: str) -> None:
        self.rejected_counts[reason] = self.rejected_counts.get(reason, 0) + 1

    # -- observation -----------------------------------------------------
    def observe(self, direction_deg: float | None, *, frame_seq: int | None = None,
                valid_frame: bool = True, changed: bool = True) -> bool:
        if not valid_frame:
            self.reject("invalid_frame")
            return False
        if direction_deg is None:
            self.reject("unmeasured_direction")
            return False
        if frame_seq is not None:
            if self._last_frame_seq is not None and frame_seq <= self._last_frame_seq:
                self.reject("duplicate_or_old_frame")
                return False
            self._last_frame_seq = frame_seq
        if not changed:
            self.reject("camera_unchanged")
            return False
        key = self._norm_key(float(direction_deg))
        if key in self.observed:
            self.reject("duplicate_direction")
            return False
        self.observed.add(key)
        self.valid_frames += 1
        return True

    def observe_initial(self, direction_deg: float | None, *, frame_seq: int | None,
                        valid_frame: bool = True) -> bool:
        """Entering a site: always evaluate the current view first."""
        return self.observe(direction_deg, frame_seq=frame_seq, valid_frame=valid_frame, changed=True)

    # -- turn request / confirmation ------------------------------------
    def request_turn(self, current_heading: float | None, now: float) -> TurnAction | None:
        if self._pending is not None:
            self.reject("turn_pending")
            return None
        if self.started_at is None:
            self.started_at = float(now)
        if self.coverage_complete():
            return None
        if self.steps >= self.max_steps:
            self.reject("budget_exhausted")
            return None
        if float(now) - self.started_at > self.time_budget_sec:
            self.reject("time_budget_exhausted")
            return None
        current = normalize_deg(current_heading)
        if current is None:
            self.reject("no_heading_for_turn")
            return None
        target = self.next_target()
        delta = wrap_deg(target - current)
        if abs(delta) <= 0.5:
            self.reject("already_at_target")
            return None
        # Step smoothly around the circle in bounded increments (avoid clamping a 180 deg turn
        # to max_counts and oscillating back and forth).
        step_cap = max(25.0, float(self.step_deg))
        if abs(delta) > step_cap:
            delta = step_cap if delta >= 0 else -step_cap
            target = (current + delta) % 360.0
        counts = int(round(delta / max(1e-6, self.gain_deg_per_count)))
        counts = max(-self.max_counts, min(self.max_counts, counts))
        if counts == 0:
            self.reject("turn_too_small")
            return None
        action = TurnAction(target_deg=round(target, 2), delta_deg=round(delta, 2), counts=counts,
                            generation=self.generation, step_index=self.steps + 1)
        self._pending = action
        self._pending_start_heading = current
        self.steps += 1
        return action

    def confirm_turn(self, measured_heading: float | None, *, frame_seq: int | None,
                     valid_frame: bool = True, now: float | None = None) -> bool:
        if self._pending is None or self._pending_start_heading is None:
            self.reject("no_pending_turn")
            return False
        pending = self._pending
        start = self._pending_start_heading
        if not valid_frame:
            self.reject("turn_frame_invalid")
            self._pending = None
            self._pending_start_heading = None
            return False
        measured = normalize_deg(measured_heading)
        if measured is None:
            self.reject("turn_unmeasured")
            self._pending = None
            self._pending_start_heading = None
            return False
        actual = wrap_deg(measured - start)
        if abs(actual) < self.unchanged_epsilon:
            self.reject("turn_not_applied")
            self._pending = None
            self._pending_start_heading = None
            return False
        if abs(actual) <= 0.5 or abs(actual) > self.max_turn_deg + 0.5 or (actual * pending.delta_deg < -1.0):
            self.reject("turn_unexplained")
            self._pending = None
            self._pending_start_heading = None
            # Unexplained large jumps (battle/cutscene) invalidate accumulated coverage.
            self.reset_for_layout_change("unexplained_view_jump")
            return False
        self._pending = None
        self._pending_start_heading = None
        if abs(pending.counts) >= 20 and abs(actual) >= 3.0:
            measured_gain = abs(actual) / float(abs(pending.counts))
            if 0.015 <= measured_gain <= 0.40:
                self.gain_deg_per_count = max(0.02, min(0.35, 0.65 * self.gain_deg_per_count + 0.35 * measured_gain))
        added = self.observe(measured, frame_seq=frame_seq, valid_frame=True, changed=True)
        if not added:
            # Even if the exact center duplicated, the measured turn still means we saw that view.
            return False
        return True

    def pending_turn(self) -> TurnAction | None:
        return self._pending

    def cancel_pending(self, reason: str = "cancelled") -> None:
        if self._pending is not None:
            self.reject(reason)
        self._pending = None
        self._pending_start_heading = None

    def summary(self, now: float | None = None) -> SweepSummary:
        if self.coverage_complete():
            complete, reason = True, "max_gap_within_limit"
        elif self.steps >= self.max_steps:
            complete, reason = False, "budget_exhausted"
        elif now is not None and self.started_at is not None and now - self.started_at > self.time_budget_sec:
            complete, reason = False, "time_budget_exhausted"
        elif not self.observed:
            complete, reason = False, "no_valid_observation"
        else:
            complete, reason = False, "coverage_gap_remaining"
        return SweepSummary(complete=complete, reason=reason, observed=tuple(sorted(self.observed)),
                            largest_gap_deg=round(self.max_gap_deg_actual, 2), steps=self.steps,
                            valid_frames=self.valid_frames, rejected=dict(self.rejected_counts))
