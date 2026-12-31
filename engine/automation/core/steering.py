"""Closed-loop camera steering with delayed-input prediction and gain calibration."""

from __future__ import annotations

from dataclasses import dataclass
import math

from .contracts import wrap_deg


@dataclass(frozen=True)
class SteeringDecision:
    dx: int
    forward: bool
    brake: bool
    sprint: bool
    error_deg: float | None
    target_deg: float | None
    heading_deg: float | None
    source: str
    pending_deg: float
    dt: float
    reason: str
    probe: bool = False
    gain: float = 0.08
    calibration_updates: int = 0
    mode: str = "walk"


@dataclass
class _PendingTurn:
    seq: int
    sent_at: float
    counts: int
    base_heading: float
    delay: float
    gain_before: float
    expected_heading: float | None = None
    checked: bool = False
    observed_deg: float = 0.0


class SteeringController:
    def __init__(self, config: dict | None = None):
        cfg = config or {}
        self.walking_delay = float(cfg.get("walking_delay_sec", 0.17))
        self.flying_delay = float(cfg.get("flying_delay_sec", 0.50))
        self.nominal_gain = float(cfg.get("nominal_gain_deg_per_count", 0.08))
        self.min_gain = float(cfg.get("min_gain", 0.015))
        self.max_gain = float(cfg.get("max_gain", 0.4))
        self.deadband = float(cfg.get("deadband_deg", 2.0))
        self.forward_angle = float(cfg.get("forward_angle_deg", 38.0))
        self.slow_angle = float(cfg.get("slow_angle_deg", 45.0))
        self.smoothing = float(cfg.get("response_rate", 3.8))
        self.max_rate = float(cfg.get("max_turn_rate_deg_s", 155.0))
        self.max_counts = int(cfg.get("max_mouse_counts_per_tick", 460))
        self.calibration_window = float(cfg.get("calibration_window_sec", 0.55))
        self.no_response_grace = float(cfg.get("no_response_grace_sec", 0.25))
        self.max_response_wait = float(cfg.get("max_response_wait_sec", 0.90))
        self.max_no_response = int(cfg.get("max_no_response", 5))
        self.max_probes = int(cfg.get("max_probes", 2))
        self.probe_window = float(cfg.get("probe_window_sec", 3.0))
        self.gain = self.nominal_gain
        self.calibration_updates = 0
        self._pending: list[_PendingTurn] = []
        self._fractional = 0.0
        self._last_seq: int | None = None
        self._last_ts: float | None = None
        self._last_heading: float | None = None
        self._last_heading_ts: float | None = None
        self.no_response_count = 0
        self._probe_times: list[float] = []
        self._last_probe_at = float("-inf")
        self._no_heading_probes = 0
        self._calib_counts_sent = 0
        self._calib_ref_heading: float | None = None
        self._calib_ref_ts: float | None = None
        self._calib_due_ts: float | None = None
        self._no_resp_counts = 0
        self._no_resp_ref_heading: float | None = None
        self._no_resp_ref_ts: float | None = None
        self._prev_obs_heading: float | None = None
        self._camera_sample: tuple[float, float, int] | None = None
        self._camera_calibrated = False
        self._camera_stream = False
        self.history: list[dict] = []

    def reset(self, *, keep_gain: bool = True, reason: str = "reset") -> None:
        if not keep_gain:
            self.gain = self.nominal_gain
            self.calibration_updates = 0
        self._camera_sample = None
        self._camera_stream = False
        if not keep_gain:
            self._camera_calibrated = False
        self._pending.clear()
        self._fractional = 0.0
        self._last_seq = None
        self._last_ts = None
        self._last_heading = None
        self._last_heading_ts = None
        self.no_response_count = 0
        self._probe_times.clear()
        self._last_probe_at = float("-inf")
        self._no_heading_probes = 0
        self._calib_counts_sent = 0
        self._calib_ref_heading = None
        self._calib_ref_ts = None
        self._calib_due_ts = None
        self._no_resp_counts = 0
        self._no_resp_ref_heading = None
        self._no_resp_ref_ts = None
        self._prev_obs_heading = None
        self.history.append({"event": "reset", "reason": reason})

    @property
    def pending_deg(self) -> float:
        return sum(p.counts * p.gain_before - p.observed_deg for p in self._pending)

    @property
    def pending_counts(self) -> int:
        return round(sum(p.counts - p.observed_deg / p.gain_before for p in self._pending))

    def _delay(self, mode: str) -> float:
        return self.flying_delay if mode == "fly" else self.walking_delay

    def _expire_and_calibrate(self, heading: float | None, now: float) -> None:
        # Pending predictions expire strictly by their own due time (sent_at + delay).
        # A batch's expected heading already includes every earlier outstanding batch, so a
        # partial response to an earlier input can never clear a later batch early.
        cleared: list[_PendingTurn] = []
        due_matched = False
        due_missed = False
        for batch in self._pending:
            age = now - batch.sent_at
            if age < batch.delay:
                cleared.append(batch)
                continue
            if heading is None:
                if age < batch.delay + self.max_response_wait:
                    cleared.append(batch)
                continue
            if batch.expected_heading is not None:
                error = wrap_deg(heading - batch.expected_heading)
                expected_delta = wrap_deg(batch.expected_heading - batch.base_heading)
                applied = abs(error) <= 6.0 or (abs(expected_delta) >= 1.5 and error * expected_delta > 0)
                if applied:
                    due_matched = True
                    continue
                if age >= batch.delay + self.max_response_wait:
                    due_missed = True
                    self.history.append({"event": "no_response", "ts": now, "seq": batch.seq,
                                         "counts": batch.counts, "error": round(error, 2)})
                    continue
                # Response is later than the nominal delay: keep the prediction active so a
                # slow (e.g. 0.50 s on a walking segment) plant cannot trigger over-rotation.
                cleared.append(batch)
        self._pending = cleared
        if heading is None:
            self._prev_obs_heading = None
            return
        if due_matched:
            self.no_response_count = 0
        elif due_missed:
            self.no_response_count += 1
        if self._prev_obs_heading is not None and abs(wrap_deg(heading - self._prev_obs_heading)) >= 0.5:
            self.no_response_count = 0
        self._prev_obs_heading = heading
        # Calibrate from completed batches whenever a window's due time has elapsed and heading moved.
        if (self._calib_counts_sent != 0 and self._calib_ref_heading is not None
                and self._calib_due_ts is not None and now >= self._calib_due_ts):
            outstanding = sum(b.counts for b in self._pending)
            effective_counts = self._calib_counts_sent - outstanding
            delta = wrap_deg(heading - self._calib_ref_heading)
            if abs(delta) >= 1.5 and abs(effective_counts) >= 8 and delta * effective_counts > 0:
                observed_gain = delta / float(effective_counts)
                if self.min_gain <= observed_gain <= self.max_gain and abs(observed_gain - self.gain) > 0.004:
                    self.gain = 0.85 * self.gain + 0.15 * observed_gain
                    self.calibration_updates += 1
                    self.history.append({"event": "gain_update", "ts": now, "gain": round(self.gain, 5),
                                         "observed": round(observed_gain, 5), "counts": effective_counts})
                self._calib_counts_sent = outstanding
                self._calib_ref_heading = heading
                self._calib_ref_ts = now
                self._calib_due_ts = (max(b.sent_at + b.delay for b in self._pending) if self._pending else None)
            elif not self._pending:
                self._calib_counts_sent = 0
                self._calib_due_ts = None
                self._calib_ref_heading = heading
                self._calib_ref_ts = now
        elif self._calib_counts_sent == 0:
            self._calib_ref_heading = heading
            self._calib_ref_ts = now

    def _consume_view_rotation(self, heading: float, now: float) -> None:
        """Retire only the observed share of each yaw command, in send order."""
        previous = self._prev_obs_heading
        self._prev_obs_heading = heading
        delta = 0. if previous is None else wrap_deg(heading - previous)
        if abs(delta) >= .5:
            self.no_response_count = 0
        while self._pending and abs(delta) > .01:
            batch = self._pending[0]
            left = batch.counts * batch.gain_before - batch.observed_deg
            if delta * left <= 0:
                break
            if abs(left) > abs(delta) + .45:
                batch.observed_deg += delta
                break
            self._pending.pop(0)
            delta -= left
        while self._pending and now - self._pending[0].sent_at > self.max_response_wait + .04:
            batch = self._pending.pop(0)
            if abs(batch.counts * batch.gain_before - batch.observed_deg) > 2:
                self.no_response_count += 1

    def _view_feedback(self, heading, now, wanted, moving, target, seq, mode, dt):
        # The first real corrective turn doubles as a bounded sensitivity measurement.
        # Do not send more yaw or W while the view still shows the original heading.
        error = wrap_deg(target - heading)
        if self._camera_sample is not None:
            stamp, origin, counts = self._camera_sample
            delta = wrap_deg(heading - origin)
            if now - stamp < .8 and (delta * counts <= 0 or abs(delta) < 2):
                return self._decision(0, False, False, False, error, target, heading,
                                      "camera", 0., dt, "waiting_for_camera", mode=mode)
            observed = delta / counts
            if self.min_gain <= observed <= self.max_gain:
                self.gain = observed
                self.calibration_updates += 1
            self._camera_calibrated = True
            self._camera_sample = None
        elif (wanted and not moving and not self._camera_calibrated and not self._pending
              and abs(error) > 32 and self.max_counts > 0):
            counts = int(math.copysign(min(170, self.max_counts), error))
            self._camera_sample = (now, heading, counts)
            return self._decision(counts, False, False, False, error, target, heading,
                                  "camera", 0., dt, "measure_camera", mode=mode)
        self._consume_view_rotation(heading, now)
        return None

    def decide(self, *, seq: int, target_deg: float, heading_deg: float | None, now: float,
               mode: str = "walk", moving: bool = False, wanted_forward: bool = True,
               speed: float = 0.0, pose_quality: float = 1.0, source: str = "unknown") -> SteeringDecision:
        now = float(now)
        if self._last_seq is not None and seq <= self._last_seq:
            return self._decision(0, False, False, False, None, target_deg, heading_deg, source, 0.0, 0.0,
                                  "duplicate_frame", mode=mode)
        if self._last_ts is not None and now < self._last_ts:
            return self._decision(0, False, False, False, None, target_deg, heading_deg, source, 0.0, 0.0,
                                  "non_monotonic_time", mode=mode)
        dt = 0.05 if self._last_ts is None else max(0.0, min(0.25, now - self._last_ts))
        self._last_seq = seq
        self._last_ts = now
        heading = None
        if heading_deg is not None and pose_quality >= 0.15:
            candidate = float(heading_deg) % 360.0
            # A stale repeated heading still counts as observation only if frame seq is new.
            heading = candidate
            if self._last_heading is None or abs(wrap_deg(candidate - self._last_heading)) >= 0.2:
                self._last_heading = candidate
                self._last_heading_ts = now
        camera = source == "camera" and heading is not None
        if not camera and self._camera_sample is not None and now-self._camera_sample[0] < .8:
            return self._decision(0, False, False, False, None, target_deg, heading, source,
                                  0., dt, "waiting_for_camera", mode=mode)
        if camera != self._camera_stream:
            self._camera_stream = camera
            self._prev_obs_heading = None
            self._calib_counts_sent = 0
            self._calib_due_ts = None
            self._camera_sample = None
        if camera:
            feedback = self._view_feedback(heading, now, wanted_forward, moving, target_deg, seq, mode, dt)
            if feedback is not None:
                return feedback
        else:
            self._expire_and_calibrate(heading, now)
        if heading is None:
            if self.no_response_count >= self.max_no_response:
                return self._decision(0, False, False, False, None, target_deg, None, "unknown", 0.0, dt,
                                      "steering_calibration_failed", mode=mode)
            return self._probe(seq, target_deg, now, mode, wanted_forward, source)
        if self.no_response_count < self.max_no_response:
            self._no_heading_probes = 0
        self._probe_times = [t for t in self._probe_times if now - t <= self.probe_window]
        pending = self.pending_deg
        predicted = (heading + pending) % 360.0
        error = wrap_deg(float(target_deg) - predicted)
        if self.no_response_count >= self.max_no_response:
            # No response to steering: never substitute forward movement.
            return self._decision(0, False, False, False, error, target_deg, heading,
                                  source, pending, dt, "steering_calibration_failed", mode=mode)
        # At rest, predicted mouse travel is not proof that the camera has moved.
        # Keep W up until a real view observation is also inside the departure cone.
        if camera and abs(wrap_deg(float(target_deg) - heading)) > self.forward_angle + (5. if moving else 0.):
            wanted_forward = False
        brake = bool(mode == "fly" and moving and abs(error) > 100.0 and speed > 6.0)
        if abs(error) <= self.deadband:
            self._fractional *= 0.5
            forward = bool(wanted_forward and not brake)
            return self._decision(0, forward, brake, False, error, target_deg, heading, source, pending, dt,
                                  "aligned", mode=mode)
        desired_deg = error * (1.0 - math.exp(-self.smoothing * max(0.0, dt)))
        limit = self.max_rate * max(0.001, dt)
        desired_deg = max(-limit, min(limit, desired_deg))
        exact_counts = desired_deg / max(1e-6, self.gain) + self._fractional
        counts = int(math.trunc(exact_counts))
        cap = min(self.max_counts, 240) if mode == "fly" else self.max_counts
        counts = max(-cap, min(cap, counts))
        self._fractional = exact_counts - counts
        if counts == 0 and abs(error) > self.deadband:
            self._fractional = max(-2.0, min(2.0, self._fractional))
        forward = bool(wanted_forward and not brake and abs(error) <= self.forward_angle)
        if counts:
            delay = self._delay(mode)
            expected_heading = (heading + self.pending_deg + counts * self.gain) % 360.0
            self._pending.append(_PendingTurn(seq, now, counts, heading, delay, self.gain,
                                              expected_heading=expected_heading))
            if not camera and self._calib_counts_sent == 0:
                self._calib_ref_heading = heading
                self._calib_ref_ts = now
                self._calib_due_ts = now + delay
            elif not camera and self._calib_due_ts is None:
                self._calib_due_ts = now + delay
            if not camera:
                self._calib_counts_sent += counts
        target_mod = float(target_deg) % 360.0
        return self._decision(counts, forward, brake, False, error, target_mod, heading, source,
                              self.pending_deg, dt, "brake" if brake else ("turn" if counts else "hold"),
                              mode=mode)

    def _probe(self, seq: int, target_deg: float, now: float, mode: str, wanted_forward: bool,
               source: str, *, no_response: bool = False) -> SteeringDecision:
        # A one-frame W pulse is too short to measure travel at high capture rates.
        if wanted_forward and 0 <= now - self._last_probe_at < .15:
            return self._decision(0, True, False, False, None, target_deg, None, source, 0.0, .05,
                                  "heading_probe", probe=True, mode=mode)
        if (wanted_forward and self._no_heading_probes < self.max_probes
                and now - self._last_probe_at >= 0.35):
            self._no_heading_probes += 1
            self._probe_times.append(now)
            self._last_probe_at = now
            self.history.append({"event": "probe", "ts": now, "seq": seq, "no_response": no_response})
            return self._decision(0, True, False, False, None, target_deg, None, source, 0.0, 0.05,
                                  "heading_probe", probe=True, mode=mode)
        reason = "steering_calibration_failed" if no_response else "heading_unavailable"
        if self._no_heading_probes >= self.max_probes:
            reason = "probe_budget_exhausted"
        return self._decision(0, False, False, False, None, target_deg, None, source, 0.0, 0.05,
                              reason, mode=mode)

    def _decision(self, dx: int, forward: bool, brake: bool, sprint: bool, error: float | None,
                  target_deg: float | None, heading: float | None, source: str, pending: float, dt: float,
                  reason: str, *, probe: bool = False, mode: str = "walk") -> SteeringDecision:
        result = SteeringDecision(
            dx=int(dx), forward=bool(forward), brake=bool(brake), sprint=bool(sprint),
            error_deg=None if error is None else round(float(error), 3),
            target_deg=None if target_deg is None else round(float(target_deg) % 360.0, 3),
            heading_deg=None if heading is None else round(float(heading) % 360.0, 3),
            source=source, pending_deg=round(float(pending), 3), dt=round(float(dt), 4),
            reason=reason, probe=bool(probe), gain=round(self.gain, 5),
            calibration_updates=self.calibration_updates, mode=mode,
        )
        if reason not in ("aligned", "hold") or dx:
            self.history.append({"ts": self._last_ts, "seq": self._last_seq, **result.__dict__})
            self.history = self.history[-400:]
        return result
