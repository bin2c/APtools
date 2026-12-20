"""Event-ordered, frame-tickable flight altitude controller (no blocking sleeps)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
import time
from typing import Any, Callable

from .contracts import RouteAction, RoutePlan
from .route_progress import RouteProgress

ASCEND_KEY = "SPACE"
DESCEND_KEY = "CTRL"


@dataclass
class ActionRecord:
    action_id: str
    base_action_ids: tuple[str, ...]
    route_version: str
    lap: int
    leg: int
    sample_start: int
    sample_end: int
    kind: str
    direction: str
    duration: float
    arc_s: float
    mode: str
    key: str
    status: str = "pending"
    elapsed: float = 0.0
    started_at: float | None = None
    completed_at: float | None = None
    evidence: str = ""
    reason: str = ""
    original_indices: tuple[int, ...] = ()
    scene_id: str | None = None
    verify: str = "scene"
    required: bool = True
    started_seq: int | None = None
    key_sent: bool = False

    @property
    def critical(self) -> bool:
        return bool(self.required) and (self.verify == "scene" or (self.verify == "mode" and bool(self.scene_id)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id, "route_version": self.route_version, "lap": self.lap,
            "leg": self.leg, "sample_start": self.sample_start, "sample_end": self.sample_end,
            "original_indices": list(self.original_indices), "kind": self.kind, "direction": self.direction,
            "duration": round(self.duration, 4), "actual_elapsed": round(self.elapsed, 4),
            "arc_s": round(self.arc_s, 4), "mode": self.mode, "key": self.key, "status": self.status,
            "started_at": self.started_at, "completed_at": self.completed_at, "evidence": self.evidence,
            "reason": self.reason, "scene_id": self.scene_id, "verify": self.verify,
            "required": self.required, "key_sent": self.key_sent, "critical": self.critical,
        }


def _group_actions(plan: RoutePlan, lap: int, max_hover_gap: float = 0.45) -> list[ActionRecord]:
    ordered = sorted(plan.events, key=lambda a: (a.leg, a.arc_s, a.action_id))
    groups: list[list[RouteAction]] = []
    for action in ordered:
        if groups:
            prev = groups[-1][-1]
            same_group = (
                prev.leg == action.leg and prev.direction == action.direction and prev.kind == action.kind
                and prev.key == action.key and prev.mode == "hover" and action.mode == "hover"
                and abs(action.arc_s - prev.arc_s) <= max_hover_gap and prev.sample_end + 1 >= action.sample_start
            )
            if same_group:
                groups[-1].append(action)
                continue
        groups.append([action])
    records: list[ActionRecord] = []
    for group in groups:
        first, last = group[0], group[-1]
        indices: list[int] = []
        for item in group:
            indices.extend(item.original_indices or tuple(range(item.sample_start, item.sample_end + 1)))
        start_sample = min(item.sample_start for item in group)
        end_sample = max(item.sample_end for item in group)
        total_duration = sum(item.duration for item in group)
        action_id = (f"{plan.route_id}:r{lap}:v{plan.version}:leg{first.leg}:"
                     f"s{start_sample}_{end_sample}:{first.direction}:{first.kind}")
        records.append(ActionRecord(
            action_id=action_id, base_action_ids=tuple(item.action_id for item in group),
            route_version=str(plan.version), lap=int(lap), leg=first.leg, sample_start=start_sample,
            sample_end=end_sample, kind=first.kind, direction=first.direction, duration=round(total_duration, 4),
            arc_s=first.arc_s, mode=first.mode, key=first.key or (ASCEND_KEY if first.direction == "up" else DESCEND_KEY),
            original_indices=tuple(sorted(set(indices))), scene_id=last.scene_id or first.scene_id,
            verify=first.verify, required=any(item.required for item in group),
        ))
    return records


class FlightController:
    def __init__(self, plan: RoutePlan, *, backend: Any = None, clock: Callable[[], float] = time.monotonic,
                 lap: int = 1, config: dict | None = None, scene_verify: Callable[[ActionRecord], tuple[str, str]] | None = None,
                 scene_verifier: Any | None = None, timer_replay: bool = False, preset_recheck: bool = False,
                 on_event: Callable[[str, dict], None] | None = None,
                 horizontal_release: Callable[[], None] | None = None):
        cfg = config or {}
        self.plan = plan
        self.backend = backend
        self.clock = clock
        self.lap = int(lap)
        self.max_hover_gap = float(cfg.get("max_hover_gap_world", 0.45))
        self.scene_verify = scene_verify
        self.scene_verifier = scene_verifier
        self.timer_replay = timer_replay
        self.preset_recheck = preset_recheck and plan.source == "preset"
        self._rechecks = 0
        self._retry_after = 0.0
        self._last_check_seq = None
        self._start_observation: Any | None = None
        self.on_event = on_event
        self.horizontal_release = horizontal_release
        self.records: list[ActionRecord] = []
        self._by_base: dict[str, ActionRecord] = {}
        self._by_arc: list[ActionRecord] = []
        self._active: ActionRecord | None = None
        self._held_key: str | None = None
        self._release_timer: Any | None = None
        self._release_token = 0
        self._last_tick: float | None = None
        self._pending_progress: RouteProgress | None = None
        self._last_observation: Any | None = None
        self.scene_asset_available = bool(cfg.get("scene_assets_available", False) or scene_verify is not None)
        self._build(lap)

    def _build(self, lap: int) -> None:
        self.lap = int(lap)
        self.records = _group_actions(self.plan, self.lap, self.max_hover_gap)
        self._by_base = {}
        for rec in self.records:
            for base_id in rec.base_action_ids:
                self._by_base[base_id] = rec
        self._by_arc = sorted(self.records, key=lambda r: (r.leg, r.arc_s, r.action_id))
        self._active = None
        self._held_key = None
        self._last_tick = None
        self._pending_progress = None

    def set_lap(self, lap: int) -> None:
        self.release_vertical("new_lap")
        self._build(lap)

    def _emit(self, event: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(event, fields)
            except Exception:
                pass

    @property
    def moving_lift(self) -> bool:
        return self._active is not None and self._active.mode == "move"

    def records_for_leg(self, leg: int) -> list[ActionRecord]:
        return [r for r in self.records if r.leg == leg]

    def pending_required(self, leg: int | None = None) -> list[ActionRecord]:
        return [r for r in self.records if (leg is None or r.leg == leg)
                and r.required and r.status in ("pending", "executing", "failed", "insufficient_evidence")]

    def failures(self) -> list[ActionRecord]:
        return [r for r in self.records if r.status in ("failed", "insufficient_evidence")]

    def _cancel_release_timer(self) -> None:
        timer = self._release_timer
        self._release_timer = None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass

    def _release(self, reason: str) -> bool:
        self._release_token += 1
        self._cancel_release_timer()
        if self._held_key is None or self.backend is None:
            self._held_key = None
            return False
        key = self._held_key
        self._held_key = None
        try:
            self.backend.key_up(key)
        except Exception:
            try:
                self.backend.keyguard.release_all()
            except Exception:
                pass
        self._emit("altitude_release", key=key, reason=reason)
        return True

    def release_vertical(self, reason: str = "release") -> bool:
        return self._release(reason)

    def pause(self, reason: str = "paused") -> None:
        """Freeze elapsed time and release the vertical key; resume continues without replay."""
        if self._active is not None and self._last_tick is not None:
            self._active.elapsed += max(0.0, self.clock() - self._last_tick)
        self._last_tick = None
        released = self._release(reason)
        if self._active is not None or released:
            self._emit("altitude_pause", reason=reason, active=self._active.action_id if self._active else None)

    def cancel(self, reason: str = "cancelled") -> None:
        self._release(reason)
        if self._active is not None:
            self._active.status = "skipped"
            self._active.reason = reason
            self._active.completed_at = self.clock()
            self._emit("altitude_cancel", action_id=self._active.action_id, reason=reason)
            self._active = None
        self._last_tick = None

    def _proof_accepted(self, rec: ActionRecord, status: str, evidence: str = "") -> bool:
        if self.preset_recheck and status == "executed_unverified" and evidence in (
            "timed_climb_near_route", "timed_climb_no_scene_id"
        ):
            return True
        if status == "verified":
            return True
        if status == "executed_unverified" and (not rec.critical or (self.timer_replay and evidence == "scene_assets_unavailable")):
            return True
        return False

    def _finish(self, rec: ActionRecord, status: str, evidence: str, reason: str) -> None:
        self._release("completed")
        rec.status = status
        rec.evidence = evidence
        rec.reason = reason
        rec.completed_at = self.clock()
        self._emit("altitude_done", action_id=rec.action_id, status=status, evidence=evidence, reason=reason,
                   original_indices=list(rec.original_indices), elapsed=round(rec.elapsed, 4),
                   key_sent=rec.key_sent, started_at=rec.started_at, completed_at=rec.completed_at,
                   critical=rec.critical)
        progress = self._pending_progress
        if progress is not None and self._proof_accepted(rec, status, evidence):
            for base_id in rec.base_action_ids:
                progress.resolve_action(base_id)
            if progress.pending_event in rec.base_action_ids:
                progress.pending_event = None
        self._active = None
        self._last_tick = None
        self._start_observation = None

    def _arm_release(self, rec: ActionRecord) -> None:
        remaining = rec.duration - rec.elapsed
        if self.clock is time.monotonic and remaining > 1e-6:
            import threading
            self._release_token += 1
            token = self._release_token
            key_to_release = rec.key
            def _auto_release() -> None:
                if self._release_token == token and self._held_key == key_to_release:
                    rec.elapsed = rec.duration
                    self._release("duration_timer")
            self._cancel_release_timer()
            timer = threading.Timer(float(remaining), _auto_release)
            timer.daemon = True
            self._release_timer = timer
            timer.start()

    def _start(self, rec: ActionRecord, progress: RouteProgress | None, now: float, seq: int | None) -> None:
        self._active = rec
        self._rechecks = 0
        self._retry_after = 0.0
        self._last_check_seq = None
        rec.status = "executing"
        rec.started_at = now
        rec.started_seq = seq
        rec.key_sent = False
        self._last_tick = now
        self._pending_progress = progress
        self._start_observation = self._last_observation
        self._emit("altitude_start", action_id=rec.action_id, direction=rec.direction, key=rec.key,
                   duration=rec.duration, mode=rec.mode, original_indices=list(rec.original_indices),
                   scene_id=rec.scene_id)
        if rec.mode == "hover":
            if self.horizontal_release is not None:
                try:
                    self.horizontal_release()
                except Exception:
                    pass
            elif self.backend is not None:
                for key in ("W", "A", "S", "D", "SHIFT"):
                    try:
                        self.backend.key_up(key)
                    except Exception:
                        pass
        if self.backend is not None:
            try:
                self.backend.key_down(rec.key)
                self._held_key = rec.key
                rec.key_sent = True
                self._arm_release(rec)
            except Exception:
                rec.status = "failed"
                rec.reason = "key_down_failed"
                rec.completed_at = now
                self._emit("altitude_done", action_id=rec.action_id, status="failed", evidence="", reason="key_down_failed",
                           key_sent=False, critical=rec.critical)
                self._active = None
                self._last_tick = None
                self._start_observation = None
                return
        if rec.duration <= 1e-6:
            self._complete_current()

    def _complete_current(self) -> None:
        if self._active is None:
            return
        rec = self._active
        # Never keep Space held through a potentially slow image match.
        self._release("duration_reached")
        rec.elapsed = max(rec.elapsed, rec.duration)
        before, after = self._start_observation, self._last_observation
        seq = getattr(after, "seq", None)
        if self._rechecks and self.clock() < self._retry_after:
            return
        if self._rechecks and seq == self._last_check_seq:
            return
        status, evidence, reason = "", "", ""
        result: Any = None
        verifier_active = (
            (self.scene_verifier is not None and getattr(self.scene_verifier, "available", True))
            or self.scene_verify is not None
        )
        try:
            if rec.verify == "timer":
                result = ("executed_unverified", "timer_only")
            elif rec.critical and not self.timer_replay and not verifier_active:
                result = ("insufficient_evidence", "scene_assets_unavailable", "missing_local_index")
            elif verifier_active and self.scene_verifier is not None and hasattr(self.scene_verifier, "verify"):
                result = self.scene_verifier.verify(rec, before=before, after=after)
            elif verifier_active and self.scene_verify is not None:
                try:
                    result = self.scene_verify(rec, before, after)
                except TypeError:
                    result = self.scene_verify(rec)
        except Exception as exc:
            status, evidence, reason = "insufficient_evidence", "scene_verify_error", type(exc).__name__
        if not status and result is not None:
            if isinstance(result, dict):
                status, evidence, reason = (str(result.get(k,"")) for k in ("status","evidence","reason"))
            elif len(result) >= 3:
                status, evidence, reason = str(result[0]), str(result[1]), str(result[2])
            elif len(result) == 2:
                status, evidence = str(result[0]), str(result[1])
        if not status:
            if rec.verify == "timer":
                status, evidence, reason = "executed_unverified", "timer_only", ""
            elif not verifier_active:
                status, evidence, reason = "executed_unverified", "scene_assets_unavailable", ""
            elif rec.verify in ("scene", "mode"):
                status, evidence, reason = "insufficient_evidence", "scene_assets_unavailable", "no_scene_verifier"
            else:
                status, evidence, reason = "executed_unverified", "timer_only", ""
        if (self.preset_recheck and rec.key_sent and status == "insufficient_evidence"
                and reason == "action_without_scene_id"):
            # Newly imported presets without scene_id (e.g. 火岩卫 ap46_0010) still ran the exact timed
            # lift key; allow the route to continue instead of aborting at 0.17s and bouncing back.
            status, evidence, reason = "executed_unverified", "timed_climb_no_scene_id", ""
        if (self.preset_recheck and rec.key_sent and rec.mode == "hover" and rec.kind == "climb"
                and rec.direction == "up" and rec.verify == "scene" and rec.duration >= .5
                and status == "insufficient_evidence" and reason == "live_scene_not_matchable"
                and evidence.startswith("insufficient_landmarks:") and seq is not None):
            # Wait for camera settling without sending Space again. A horizontal fix
            # permits timed replay only; it is never reported as verified altitude.
            progress = self._pending_progress
            if self._rechecks < 2:
                self._rechecks += 1
                self._last_check_seq = seq
                self._retry_after = self.clock() + .4
                self._emit("altitude_recheck", action_id=rec.action_id, attempt=self._rechecks, reason=evidence)
                return
            if progress is not None and progress.last_pose is not None:
                leg = progress.current_leg()
                i_start = max(0, rec.sample_start - leg.start_waypoint_index)
                i_end = min(len(leg.points_world) - 1, rec.sample_end - leg.start_waypoint_index)
                if (leg.index == rec.leg and leg.mode == "fly" and i_start <= i_end
                        and progress.pending_event in rec.base_action_ids
                        and min(math.dist(progress.last_pose, leg.points_world[k]) for k in range(i_start, i_end + 1)) <= 5.0
                        and rec.started_at is not None and self.clock() - rec.started_at >= rec.duration):
                    status, evidence, reason = "executed_unverified", "timed_climb_near_route", "live_scene_not_matchable"
        self._finish(rec, status, evidence, reason or ("" if not rec.reason else rec.reason))

    def tick(self, now: float | None = None, observation: Any = None, progress: RouteProgress | None = None,
             active: bool = True, seq: int | None = None) -> ActionRecord | None:
        now = self.clock() if now is None else float(now)
        if not active:
            self._last_tick = None
            self._release("inactive")
            return None
        if observation is not None:
            self._last_observation = observation
        if progress is not None:
            self._pending_progress = progress
            if self._active is None and progress.pending_event is not None:
                rec = self._by_base.get(progress.pending_event)
                if rec is not None and rec.status == "pending":
                    self._start(rec, progress, now, seq)
        # A missed barrier is accounted as failed and never burst-replayed.
        if self._active is None and progress is not None:
            for rec in self._by_arc:
                if rec.status != "pending":
                    continue
                if rec.lap != progress.lap or rec.leg != progress._leg().index:
                    continue
                leg_base = progress._global_start()
                if progress.s > leg_base + rec.arc_s + 0.6:
                    rec.status = "failed"
                    rec.reason = "missed_event_not_replayed"
                    rec.completed_at = now
                    self._emit("altitude_done", action_id=rec.action_id, status="failed", evidence="",
                               reason=rec.reason, original_indices=list(rec.original_indices),
                               key_sent=rec.key_sent, critical=rec.critical)
                    # A missed critical action is never resolved by a burst replay or silent skip.
                    continue
                break
        if self._active is not None:
            if self._last_tick is None:
                self._last_tick = now
            dt = max(0.0, now - self._last_tick)
            self._last_tick = now
            self._active.elapsed = min(self._active.duration, self._active.elapsed + dt)
            if self._active.elapsed >= self._active.duration - 1e-6:
                self._complete_current()
            elif self._held_key is None and self.backend is not None:
                # Resume after pause with remaining duration; never replay elapsed time.
                try:
                    self.backend.key_down(self._active.key)
                    self._held_key = self._active.key
                    self._arm_release(self._active)
                except Exception:
                    self._finish(self._active, "failed", "", "key_down_failed")
                    return None
        return self._active or (self.records[-1] if self.records else None)

    def all_resolved(self, leg: int | None = None) -> bool:
        return not any(r.status in ("pending", "executing")
                       or (r.required and r.status in ("failed", "insufficient_evidence"))
                       for r in self.records if leg is None or r.leg == leg)

    def snapshot(self) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self.records]
