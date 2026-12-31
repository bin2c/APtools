"""Route V2 segment orchestration: modes, altitude anchors and segment completion.

AutoRouteTask stays focused on HFSM wiring by delegating V2-specific behavior here.
Legacy flat routes keep the original simple single-pass behavior.
"""

from __future__ import annotations

import math
import os
from typing import Any

from ..core.flight_control import FlightController
from ..core.route_policy import is_chest_route, is_egg_route, is_shiny_clear_route, is_shiny_route
from ..core.scene_verify import build_scene_verifier
from ..core.steering import SteeringController
from .route_context import RouteContext


class RouteV2Support:
    def __init__(self, task: Any):
        self.task = task
        self.flight: FlightController | None = None
        self._flight_plan_key: tuple | None = None
        self._prepare_attempts: dict[tuple, int] = {}
        self._teleported_segments: set[tuple[int, int]] = set()
        self._walk_verified_round: int | None = None
        self._consecutive_mount_recoveries: int = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.task, name)

    def transcript(self) -> list[dict]:
        return self.flight.snapshot() if self.flight is not None else []

    def _ensure_flight(self) -> FlightController | None:
        task = self.task
        if not getattr(task, "control_v2", False):
            return None
        progress = getattr(task.navigator, "progress", None)
        if progress is None:
            return None
        key = (progress.plan.route_id, progress.lap)
        if self.flight is None or self._flight_plan_key != key:
            verifier = getattr(task, "scene_verifier", None)
            if verifier is None:
                verifier = build_scene_verifier(task.nav_cfg)
            self.flight = FlightController(
                progress.plan, backend=task.backend, clock=task.clock, lap=progress.lap,
                config=task.nav_cfg.get("round005", {}),
                scene_verifier=verifier,
                horizontal_release=task._release_motion,
                on_event=lambda ev, fields: task._emit(ev, **fields),
            )
            from ..core.view_track import ViewTracker
            self.views = ViewTracker()
            self._flight_plan_key = key
        return self.flight

    def tick_altitude(self, ctx: RouteContext, frame: Any = None) -> None:
        flight = self._ensure_flight()
        if flight is None:
            return
        progress = getattr(self.task.navigator, "progress", None)
        if progress is None:
            return
        active = getattr(self.task, "hfsm", None) is None or self.task.hfsm.current not in ("paused", "segment_action")
        rewound = getattr(self.task.navigator, "_last_rewound_actions", None)
        if rewound:
            self.task.navigator._last_rewound_actions = []
            flight.rewind_actions(rewound, reason="route_rollback")
            self.task._emit("route_rollback", rewoundActions=len(rewound), edge=progress.global_edge, s=round(progress.s, 2))
        cmd = ctx.last_cmd
        forward = bool(cmd.forward and not cmd.escape) if cmd is not None else False
        flight.tick(self.task.clock(), frame, progress, active=active, forward=forward, seq=int(getattr(frame, "seq", 0)) if frame is not None else None)
        if frame is not None and hasattr(progress, "metrics") and hasattr(self, "views"):
            eligible = (active and forward and not progress.pending_event and not flight._active
                        and (cmd.extra.get("fly_keys") or []) in ([], ["W"]) and not cmd.yaw_delta
                        and abs(cmd.heading_error_deg or 0) <= 5)
            was_aborted = getattr(self.views, "aborted", False)
            view = self.views.observe(progress, frame, self.task.clock(), eligible)
            if not was_aborted and getattr(self.views, "aborted", False):
                self.task._emit("view_alignment_abort", **getattr(self.views, "last_diag", {}))
            if view:
                self.task._emit("view_alignment", **view)
                if os.getenv("APTOOLS_VIEW_PITCH") == "1":
                    cmd.extra["view_pitch"] = view["pitch"]
        for failure in flight.failures():
            if failure.leg == progress.current_leg().index:
                if not getattr(self.task, "control_failure", None):
                    code = "height_unverified" if failure.status == "insufficient_evidence" else "height_action_failed"
                    self.task.control_failure = code
                    task_emit = getattr(self.task, "_emit", None)
                    if callable(task_emit):
                        task_emit("altitude_failed", actionId=failure.action_id, reason=failure.reason,
                                  status=failure.status, evidence=failure.evidence, code=code,
                                  nextStep="已停止推进，未取得可靠高度证据，请提供本地场景图或重新录制路线")

    def pause_altitude(self) -> None:
        if self.flight is not None:
            self.flight.pause("task_paused")

    def cancel_altitude(self, reason: str = "task_stopped") -> None:
        if self.flight is not None:
            self.flight.cancel(reason)

    def restart_verified(self, ctx: RouteContext) -> bool:
        task = self.task
        nav = task.navigator
        is_shiny_clear = is_shiny_clear_route(task.route, getattr(task, "mode", None))
        max_restarts = 3 if is_shiny_clear else 1
        ctx.begin_restart_round(nav.rounds_completed)
        used_restarts = ctx.verified_restart_count
        if (not ctx.restart_after_landing or not ctx.start_aligned or ctx.pose is None
                or used_restarts >= max_restarts or ctx.expected_anchor is not None
                or any(segment.action not in (("move", "scan_and_fight", "scan_only") if is_shiny_clear else ("move",)) for segment in task.route.segments)):
            return False
        ctx.verified_restart_count = used_restarts + 1
        ctx.restart_after_landing = False
        self.cancel_altitude("verified_restart")
        self.flight = None
        self._flight_plan_key = None
        self._prepare_attempts.clear()
        self._teleported_segments.clear()
        self._walk_verified_round = None
        completed = nav.rounds_completed
        nav.set_route(task.route)
        nav.rounds_completed = completed
        nav.progress.reset(nav.progress.canvas_to_world((ctx.pose.x, ctx.pose.y)), task.clock(), lap=completed)
        ctx.prepared_segment_key = ctx.pending_segment_action = ctx.last_cmd = None
        ctx.completed_action_keys.clear()
        ctx.altitude_done.clear()
        ctx.active_segment_pos = 0
        task._emit("restart_verified", round=completed + 1, waypoint=0,
                   message=f"已确认起点，继续本轮 · 本轮回起点 {ctx.verified_restart_count}/{max_restarts} 次")
        return True

    def current_segment(self, ctx: RouteContext):
        route = self.task.route
        index = min(self.task.navigator.index, len(route.waypoints) - 1)
        return route.segment_for_waypoint(index)

    def current_segment_pos(self, ctx: RouteContext) -> int:
        route = self.task.route
        index = min(self.task.navigator.index, len(route.waypoints) - 1)
        return route.segment_index_for_waypoint(index)

    def _halt_prepare(self, mode: str, failure: str) -> None:
        task = self.task
        try:
            task._release_motion(force_all=True)
        except Exception:
            guard = getattr(getattr(task, "backend", None), "keyguard", None)
            if guard is not None:
                try:
                    guard.release_all()
                except Exception:
                    pass
        try:
            task.control_failure = failure
        except Exception:
            pass

    def prepare(self, ctx: RouteContext) -> bool:
        """Ensure the current segment's mode; a failed switch never marks the segment ready."""
        task = self.task
        route = task.route
        if not route.is_v2 and getattr(task, "mount_controller", None) is None:
            return True
        if hasattr(route, "ordered_segments"):
            ordered = route.ordered_segments()
            pos = self.current_segment_pos(ctx)
            segment = ordered[pos]
        else:
            segment = self.current_segment(ctx)
            ordered = [segment]
            pos = 0
        key = (task.navigator.rounds_completed, segment.index)
        if ctx.prepared_segment_key == key:
            return True
        seg_tp = getattr(segment, "teleport_id", None)
        tp_done = self._teleported_segments
        if seg_tp and key not in tp_done:
            # Skip redundant teleport on round 0 segment 0 if start_align already landed at this beacon.
            already_at_start = (
                task.navigator.rounds_completed == 0
                and segment.index == 0
                and getattr(ctx, "teleport_ok", False)
                and getattr(task.route, "start_teleport_id", None) == seg_tp
            )
            if already_at_start:
                tp_done.add(key)
            else:
                tp_handler = getattr(task, "beacon_teleport_handler", None)
                if tp_handler is not None:
                    try:
                        task._release_motion()
                    except Exception:
                        pass
                    task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, stage="start")
                    try:
                        outcome = tp_handler(seg_tp, ctx.pose)
                    except Exception as exc:
                        task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, ok=False, reason=str(exc))
                        self._halt_prepare(segment.mode, "teleport_failed")
                        return False
                    ok = bool(getattr(outcome, "ok", outcome is True))
                    reason = str(getattr(outcome, "reason", "") or "")
                    if reason == "dry_run":
                        ok = True
                    if not ok:
                        task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, ok=False, reason=reason or "teleport_failed")
                        is_resilient = is_chest_route(route) or is_egg_route(route)
                        abort = reason in ("emergency_stop", "user_cancel", "stopped") or reason.startswith("interrupted:")
                        if is_resilient and not abort and hasattr(route, "segment_offsets"):
                            # Daily random chest resilience: skip only this subroute and jump to the next
                            # subroute with a different teleport beacon instead of halting all remaining chests.
                            offsets = route.segment_offsets()
                            next_pos = None
                            for cand in range(pos + 1, len(ordered)):
                                cand_tp = getattr(ordered[cand], "teleport_id", None)
                                if cand_tp and cand_tp != seg_tp:
                                    next_pos = cand
                                    break
                            for skip_p in range(pos, next_pos if next_pos is not None else len(ordered)):
                                ctx.completed_action_keys.add((task.navigator.rounds_completed, ordered[skip_p].index))
                            if next_pos is not None:
                                next_wp = offsets[next_pos][0]
                                task.navigator.index = next_wp
                                progress = getattr(task.navigator, "progress", None)
                                if getattr(task, "control_v2", False) and progress is not None:
                                    progress.set_global_edge(next_wp)
                                    progress.pending_event = None
                                    progress._progress_at = task.clock()
                                    progress.stalled_sec = 0.0
                                ctx.prepared_segment_key = None
                                task._emit(
                                    "segment_teleport_skipped",
                                    segment=segment.index,
                                    beacon=seg_tp,
                                    nextSegment=ordered[next_pos].index,
                                    nextBeacon=getattr(ordered[next_pos], "teleport_id", None),
                                    reason=reason or "teleport_failed",
                                    message=f"信标 {seg_tp} 传送未完成（{reason or 'teleport_failed'}），已跳过该子路线继续后续宝箱",
                                )
                                return False
                            task._emit(
                                "segment_teleport_skipped",
                                segment=segment.index,
                                beacon=seg_tp,
                                reason=reason or "teleport_failed",
                                message=f"最后一条子路线信标 {seg_tp} 传送未完成，已结束本轮宝箱探索",
                            )
                            ctx.done = True
                            task.hfsm.finish(ctx)
                            return False
                        self._halt_prepare(segment.mode, "teleport_failed")
                        return False
                    tp_done.add(key)
                    beacon = getattr(outcome, "beacon", None)
                    if isinstance(beacon, dict) and beacon.get("actualX") is not None and beacon.get("actualY") is not None:
                        from ..core.navigator import Pose
                        ctx.pose = Pose(float(beacon["actualX"]), float(beacon["actualY"]),
                                        getattr(ctx.pose, "heading_deg", 0.0), task.clock(), 1.0)
                    # After teleporting to a segment's starting beacon, align progress to seg_start
                    # so a stale mid-segment index never triggers route_too_far.
                    if hasattr(route, "segment_offsets"):
                        offsets = route.segment_offsets()
                        seg_start = offsets[pos][0]
                        task.navigator.index = seg_start
                        progress = getattr(task.navigator, "progress", None)
                        if getattr(task, "control_v2", False) and progress is not None:
                            try:
                                progress.rollback_to(seg_start)
                            except Exception:
                                progress.set_global_edge(seg_start)
                    task._emit("segment_teleport", segment=segment.index, beacon=seg_tp, ok=True, stage="done")
        controller = getattr(task, "mount_controller", None)
        is_pure_walk = segment.mode == "walk" and all(s.mode == "walk" for s in ordered)
        already_walking_lap = (
            is_pure_walk
            and (
                self._walk_verified_round == task.navigator.rounds_completed
                or (
                    ctx.prepared_segment_key is not None
                    and ctx.prepared_segment_key[0] == task.navigator.rounds_completed
                )
            )
        )
        if controller is not None and not already_walking_lap:
            round_cfg = task.nav_cfg.get("round005", {}) if isinstance(getattr(task, "nav_cfg", None), dict) else {}
            default_attempts = 6 if segment.mode == "fly" else 2
            max_attempts = max(1, int(round_cfg.get("prepare_max_attempts", default_attempts)))
            attempts = int(self._prepare_attempts.get(key, 0)) + 1
            self._prepare_attempts[key] = attempts
            prev_was_fly = (
                segment.mode == "walk"
                and not seg_tp
                and pos > 0
                and getattr(ordered[pos - 1], "mode", None) == "fly"
                and getattr(ordered[pos - 1], "action", None) != "collect"
            )
            try:
                if prev_was_fly:
                    try:
                        result = controller.ensure_mode(segment.mode, from_fly=True)
                    except TypeError:
                        result = controller.ensure_mode(segment.mode)
                else:
                    result = controller.ensure_mode(segment.mode)
            except Exception as exc:
                task._emit("mount_failed", mode=segment.mode, reason=str(exc), segment=segment.index,
                           attempts=attempts, terminal=True)
                self._halt_prepare(segment.mode, "mount_failed")
                return False
            ok = bool(getattr(result, "ok", result is True))
            reason = str(getattr(result, "reason", "") or "")
            state = str(getattr(result, "state", "") or "")
            task._emit("mount_ready", mode=segment.mode, segment=segment.index, ok=ok, reason=reason,
                       mountState=state, attempts=attempts)
            if not ok:
                abort = reason.startswith("emergency") or reason.startswith("interrupted")
                retryable = reason in ("timeout", "deadline", "no_frame", "")
                if abort:
                    task._emit("mount_failed", mode=segment.mode, segment=segment.index, reason=reason,
                               mountState=state, attempts=attempts, terminal=True, recoverable=False)
                    self._halt_prepare(segment.mode, "emergency_stop" if reason.startswith("emergency") else "interrupted")
                    return False
                if retryable and attempts < max_attempts:
                    task._emit("mount_retry", mode=segment.mode, segment=segment.index, reason=reason,
                               mountState=state, attempts=attempts, maxAttempts=max_attempts)
                    try:
                        task._release_motion()
                    except Exception:
                        pass
                    # Underground / cave / low-ceiling takeoff recovery: run out in all 4 directions
                    # (back -> forward -> left -> right -> diagonal+hop, never sprinting) and retry takeoff!
                    if segment.mode == "fly" and getattr(task, "backend", None) is not None:
                        escape_steps = (
                            (("S",), 1.6, False),
                            (("W",), 2.0, False),
                            (("A",), 2.0, False),
                            (("D",), 2.2, False),
                            (("W", "D"), 2.4, True),
                        )
                        esc_keys, esc_dur, do_hop = escape_steps[(attempts - 1) % len(escape_steps)]
                        key_label = "+".join(esc_keys)
                        task._emit(
                            "mount_walk_out_retry",
                            segment=segment.index,
                            key=key_label,
                            holdSec=esc_dur,
                            attempt=attempts,
                            maxAttempts=max_attempts,
                            message=f"当前位置疑似在洞穴/屋檐/地底无法起飞，往外面跑出去再试飞（第 {attempts}/{max_attempts - 1} 次：方向 {key_label} {esc_dur:.1f}s）",
                        )
                        try:
                            from ..core.boss_io import is_breakpoint_paused
                            if hasattr(task.backend, "key_down") and hasattr(task.backend, "key_up"):
                                for ek in esc_keys:
                                    task.backend.key_down(ek)
                                try:
                                    rem = esc_dur
                                    hopped = False
                                    while rem > 0.0:
                                        step_s = min(0.10, rem)
                                        task.sleep(step_s)
                                        rem -= step_s
                                        if do_hop and not hopped and rem <= esc_dur * 0.6 and hasattr(task.backend, "tap_key"):
                                            hopped = True
                                            try:
                                                task.backend.tap_key("SPACE", hold=0.06)
                                            except Exception:
                                                pass
                                        stop_ev = getattr(task, "_active_stop_event", None)
                                        if (stop_ev is not None and stop_ev.is_set()) or is_breakpoint_paused(task.backend):
                                            break
                                finally:
                                    for ek in reversed(esc_keys):
                                        task.backend.key_up(ek)
                            elif hasattr(task.backend, "tap_key"):
                                task.backend.tap_key(esc_keys[0], hold=min(0.4, esc_dur))
                            task.sleep(0.20)
                        except Exception:
                            try:
                                task.backend.keyguard.release_all()
                            except Exception:
                                pass
                    return False
                code = "dismount_not_confirmed" if segment.mode == "walk" else "mount_not_confirmed"
                is_resilient_route = is_chest_route(route) or is_egg_route(route)
                if retryable and is_resilient_route:
                    # NEVER stop an automated chest/egg route just because one spot is boxed under a roof!
                    # Jump cleanly to the next beacon subroute (or teleport-recover) so farming keeps running.
                    self._prepare_attempts.pop(key, None)
                    ctx.prepared_segment_key = None
                    try:
                        task._release_motion(force_all=True)
                    except Exception:
                        pass
                    if hasattr(route, "segment_offsets"):
                        offsets = route.segment_offsets()
                        next_pos = None
                        for cand in range(pos + 1, len(ordered)):
                            if getattr(ordered[cand], "teleport_id", None):
                                next_pos = cand
                                break
                        if next_pos is not None:
                            for skip_p in range(pos, next_pos):
                                ctx.completed_action_keys.add((task.navigator.rounds_completed, ordered[skip_p].index))
                            next_wp = offsets[next_pos][0]
                            task.navigator.index = next_wp
                            progress = getattr(task.navigator, "progress", None)
                            if getattr(task, "control_v2", False) and progress is not None:
                                progress.set_global_edge(next_wp)
                                progress.pending_event = None
                                progress._progress_at = task.clock()
                                progress.stalled_sec = 0.0
                            task._emit(
                                "mount_recover_skip_beacon",
                                mode=segment.mode,
                                segment=segment.index,
                                nextSegment=ordered[next_pos].index,
                                nextBeacon=getattr(ordered[next_pos], "teleport_id", None),
                                reason=code,
                                message="前后左右脱困均无法起飞，自动切至下一个传送锚点继续收集（不停止任务）",
                            )
                            return False
                    if self._consecutive_mount_recoveries < 5:
                        self._consecutive_mount_recoveries += 1
                        ctx.mount_recover_teleport = True
                        task._emit(
                            "mount_recover",
                            mode=segment.mode,
                            segment=segment.index,
                            reason=reason or "timeout",
                            mountState=state,
                            recoveryAttempt=self._consecutive_mount_recoveries,
                            message=f"前后左右脱困均无法起飞（{code}），自动回传信标重整后继续（第 {self._consecutive_mount_recoveries}/5 次，不停止任务）",
                        )
                        return False
                if retryable and is_shiny_route(route) and self._consecutive_mount_recoveries < 5:
                    self._consecutive_mount_recoveries += 1
                    self._prepare_attempts.pop(key, None)
                    ctx.prepared_segment_key = None
                    ctx.mount_recover_teleport = True
                    task._emit(
                        "mount_recover",
                        mode=segment.mode,
                        segment=segment.index,
                        reason=reason or "timeout",
                        mountState=state,
                        recoveryAttempt=self._consecutive_mount_recoveries,
                        message=f"第 {segment.index + 1} 段坐骑状态未确认（{code}），自动回起点传送重整后继续刷闪（第 {self._consecutive_mount_recoveries}/5 次）",
                    )
                    try:
                        task._release_motion(force_all=True)
                    except Exception:
                        pass
                    return False
                task._emit("mount_failed", mode=segment.mode, segment=segment.index, reason=reason or "timeout",
                           mountState=state, attempts=attempts, terminal=True, recoverable=retryable)
                self._halt_prepare(segment.mode, code)
                return False
            self._prepare_attempts.pop(key, None)
            self._consecutive_mount_recoveries = 0
        if is_pure_walk:
            self._walk_verified_round = task.navigator.rounds_completed
        # High-altitude takeoff climb for egg & random-chest routes ("先飞高高再直飞定点降落"):
        # Climbing cleanly above trees, fences, arches, and low ridges right after takeoff
        # eliminates 90%+ of low-altitude collision snags; mid-flight CTRL trim is already disabled
        # in navigator_v2, and `dismount_from_fly` drops vertically onto the target at segment end.
        is_collect_route = is_egg_route(route) or is_chest_route(route)
        prev_was_fly_seg = (
            not seg_tp
            and pos > 0
            and getattr(ordered[pos - 1], "mode", None) == "fly"
            and getattr(ordered[pos - 1], "action", None) != "collect"
        )
        if (
            segment.mode == "fly"
            and is_collect_route
            and not prev_was_fly_seg
            and getattr(task, "backend", None) is not None
        ):
            try:
                ascend_key = str(task.nav_cfg.get("mount", {}).get("ascend_key", "SPACE"))
                leg_dist_m = 0.0
                if len(segment.waypoints) >= 2:
                    from ..core.contracts import map_transform
                    tf = map_transform(route.region)
                    leg_dist_m = math.dist(
                        tf.canvas_to_world(segment.waypoints[0].x, segment.waypoints[0].y),
                        tf.canvas_to_world(segment.waypoints[-1].x, segment.waypoints[-1].y),
                    )
                if leg_dist_m >= 90.0:
                    climb_sec = 5.8
                elif leg_dist_m >= 30.0:
                    climb_sec = 4.5
                else:
                    climb_sec = 2.8
                # Brief settle after mount summon + crisp launch tap so grounded/hovering
                # flying mounts transition into true vertical ascent before holding SPACE.
                task.sleep(0.15)
                task.backend.tap_key(ascend_key, hold=0.08)
                task.sleep(0.14)
                from ..core.boss_io import is_breakpoint_paused
                touch_lease = getattr(task.backend, "touch_lease", None)
                task.backend.key_down(ascend_key)
                try:
                    rem = climb_sec
                    while rem > 0.0:
                        step_s = min(0.10, rem)
                        task.sleep(step_s)
                        rem -= step_s
                        if callable(touch_lease):
                            try:
                                touch_lease()
                            except Exception:
                                pass
                        stop_ev = getattr(task, "_active_stop_event", None)
                        if (stop_ev is not None and stop_ev.is_set()) or is_breakpoint_paused(task.backend):
                            break
                finally:
                    task.backend.key_up(ascend_key)
                task._emit(
                    "fly_takeoff_high_climb",
                    segment=segment.index,
                    key=ascend_key,
                    holdSec=climb_sec,
                    legDistM=round(leg_dist_m, 1),
                    message=f"高空起飞拉升 {climb_sec:.1f}s（本段 {leg_dist_m:.0f}m），先飞高高越过树冠屋顶再直飞",
                )
            except Exception:
                try:
                    task.backend.keyguard.release_all()
                except Exception:
                    pass
        # Post-combat flight takeoff clearance (shiny routes):
        # After fighting a mob (which can push the character 10m+ away or down a ledge),
        # summon the flying mount right where the character ended combat and clear any cliff lip
        # with S+SPACE + SPACE climb instead of trying to walk back into the rock wall.
        elif (
            segment.mode == "fly"
            and getattr(task, "backend", None) is not None
            and (getattr(ctx, "post_action_rejoin", False) or (
                any(s.action in ("scan_and_fight", "scan_only") for s in ordered)
                and not getattr(segment, "altitude_events", None)
            ))
        ):
            try:
                ascend_key = str(task.nav_cfg.get("mount", {}).get("ascend_key", "SPACE"))
                off_start_m = 0.0
                if ctx.pose is not None and segment.waypoints:
                    from ..core.contracts import map_transform
                    tf = map_transform(route.region)
                    off_start_m = math.dist(
                        tf.canvas_to_world(ctx.pose.x, ctx.pose.y),
                        tf.canvas_to_world(segment.waypoints[0].x, segment.waypoints[0].y),
                    )
                if getattr(ctx, "post_action_rejoin", False) and off_start_m > 10.0:
                    # Back out from under cliff lip and climb clear before steering onto the flight path.
                    task.backend.key_down("S")
                    task.backend.key_down(ascend_key)
                    task.sleep(0.75)
                    task.backend.key_up("S")
                    task.sleep(2.40)
                    task.backend.key_up(ascend_key)
                    task._emit(
                        "fly_takeoff_clearance",
                        segment=segment.index,
                        offsetM=round(off_start_m, 1),
                        message=f"清怪偏移 {off_start_m:.1f}m，已原地起飞后退拉升接回空中航线",
                    )
                else:
                    task.backend.tap_key(ascend_key, hold=0.65)
                    task._emit("fly_takeoff_lift", segment=segment.index, key=ascend_key, holdSec=0.65)
            except Exception:
                try:
                    task.backend.keyguard.release_all()
                except Exception:
                    pass
        if segment.mode == "fly":
            ctx.post_action_rejoin = False
        ctx.prepared_segment_key = key
        task._emit("segment_ready", segment=segment.index, mode=segment.mode, action=segment.action,
                   round=task.navigator.rounds_completed + 1)
        return True

    def trigger_altitude(self, ctx: RouteContext) -> None:
        task = self.task
        if not task.route.is_v2 or ctx.pose is None:
            return
        if getattr(task, "control_v2", False):
            # Controlled by crossed arc intervals in the pending action barrier; see tick_altitude.
            self._ensure_flight()
            return
        route = task.route
        if hasattr(route, "ordered_segments"):
            ordered = route.ordered_segments()
            pos = self.current_segment_pos(ctx)
            segment = ordered[pos]
        else:
            segment = self.current_segment(ctx)
            ordered = [segment]
            pos = 0
        if not segment.altitude_events:
            return
        offsets = route.segment_offsets()
        seg_start, seg_end = offsets[pos]
        local_index = max(0, min(task.navigator.index, seg_end) - seg_start)
        radius = float(task.route_cfg.get("altitude_trigger_radius", 70.0))
        mount_cfg = task.nav_cfg.get("mount", {})
        for event_index, event in enumerate(segment.altitude_events):
            key = (task.navigator.rounds_completed, segment.index, event_index)
            if key in ctx.altitude_done:
                continue
            near = math.hypot(ctx.pose.x - event.x, ctx.pose.y - event.y) <= radius
            at_index = event.at_waypoint is not None and local_index >= int(event.at_waypoint)
            if not (near or at_index):
                continue
            ctx.altitude_done.add(key)
            key_name = str(mount_cfg.get("ascend_key", "SPACE")) if event.kind in ("takeoff", "climb") else str(mount_cfg.get("descend_key", "CTRL"))
            default_hold = float(mount_cfg.get("ascend_hold_sec", 0.55)) if event.kind in ("takeoff", "climb") else float(mount_cfg.get("descend_hold_sec", 0.55))
            raw_dur = getattr(event, "duration", None)
            hold = max(0.1, min(8.0, float(raw_dur))) if raw_dur is not None and float(raw_dur) > 0 else default_hold
            self._safe_tap(key_name, hold)
            task._emit("altitude_event", kind=event.kind, x=round(event.x, 1), y=round(event.y, 1),
                       waypoint=event.at_waypoint, segment=segment.index)

    def _safe_tap(self, key: str, hold: float) -> None:
        try:
            self.task.backend.tap_key(key, hold=hold)
        except Exception:
            self.task.backend.keyguard.release_all()

    def rewind_completed_actions(self, ctx: RouteContext, from_pos: int) -> None:
        """Clear completed segment-action keys at/after `from_pos` in the current round.

        Prevents infinite endpoint spinning when an escape teleport rewinds progress
        back to an earlier segment whose action already ran earlier in the same lap.
        """
        route = self.task.route
        if not getattr(route, "is_v2", False):
            return
        ordered = route.ordered_segments() if hasattr(route, "ordered_segments") else list(getattr(route, "segments", ()))
        rounds = int(self.task.navigator.rounds_completed)
        for seg in ordered[max(0, int(from_pos)):]:
            ctx.completed_action_keys.discard((rounds, seg.index))

    def reached_segment_end(self, ctx: RouteContext) -> int | None:
        task = self.task
        if not task.route.is_v2 or ctx.pose is None:
            return None
        route = task.route
        if hasattr(route, "ordered_segments"):
            ordered = route.ordered_segments()
            pos = self.current_segment_pos(ctx)
            segment = ordered[pos]
        else:
            segment = self.current_segment(ctx)
            ordered = [segment]
            pos = 0
        offsets = route.segment_offsets()
        seg_end = offsets[pos][1]
        key = (task.navigator.rounds_completed, segment.index)
        if getattr(task, "control_v2", False) and getattr(task.navigator, "progress", None) is not None:
            progress = task.navigator.progress
            if progress.leg_pos != pos:
                return None
            flight = self._ensure_flight()
            if flight is not None and flight.failures():
                task.control_failure = "height_action_failed"
                return None
            world = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
            round_cfg = task.nav_cfg.get("round005", {})
            tail_tol = float(round_cfg.get("segment_tail_tol_world", 1.2))
            cross_tol = float(round_cfg.get("segment_cross_tol_world", 1.8))
            speed = float(getattr(task.navigator, "_v2_speed", 0.0))
            stopped = not getattr(task.navigator, "_v2_last_forward", False) or speed <= 0.8
            fly_passthrough = (segment.mode == "fly" and segment.action == "move")
            walk_stop_action = (segment.mode == "walk" and segment.action in ("scan_and_fight", "scan_only", "collect"))
            if fly_passthrough:
                # Flying mounts cannot brake to 0.8 m/s mid-air and have a ~6-8 m turn radius;
                # requiring a 1.2 m stopped stop causes infinite orbital circling around segment joints.
                # When dropping from high altitude straight into a collect segment on egg/chest routes,
                # tighten arrival to 2.2m / 2.8m so vertical drop lands right beside the chest/egg!
                next_is_collect = (
                    (is_egg_route(route) or is_chest_route(route))
                    and pos + 1 < len(ordered)
                    and getattr(ordered[pos + 1], "action", None) == "collect"
                )
                # Scale aerial drop tolerance smoothly for fast flying mounts so they never orbit endlessly.
                fast_tol = max(2.2, min(4.2, speed * 0.18)) if next_is_collect else 7.0
                tail_tol = max(tail_tol, fast_tol)
                cross_tol = max(cross_tol, max(2.8, fast_tol + 0.8) if next_is_collect else 10.0)
                stopped = True
            elif walk_stop_action:
                # Walk segments brake inside begin_action() via _release_motion(); requiring speed<=0.8
                # before triggering causes overshooting and WASD oscillation around the spawn/chest point.
                if segment.action == "collect":
                    if is_egg_route(route):
                        # Egg [F] interact radius is ~2.5m and nests/rocks have ~1.2m collision;
                        # entering CollectAction at <=1.8m avoids stalling face-first at 1.4m.
                        tail_tol = 1.8
                        cross_tol = 2.0
                    elif is_chest_route(route):
                        # Chest [F] interact radius is ~2.5m and chest boxes have ~0.8-1.2m collision;
                        # entering CollectAction at <=1.25m keeps us squarely inside [F] range without stalling.
                        tail_tol = 1.25
                        cross_tol = 1.45
                    else:
                        tail_tol = 0.85
                        cross_tol = 1.1
                else:
                    tail_tol = max(tail_tol, 1.8)
                    cross_tol = max(cross_tol, 2.2)
                stopped = True
            elif segment.mode == "fly":
                tail_tol = max(tail_tol, 3.5)
                cross_tol = max(cross_tol, 4.5)
                if (is_egg_route(route) or is_chest_route(route)) and segment.action == "collect":
                    stopped = True
            reached = progress.segment_complete(
                world, tail_tol=tail_tol, cross_tol=cross_tol,
                stopped=stopped, speed=speed, stop_speed=0.8,
            )
            if not reached and (fly_passthrough or walk_stop_action):
                # Also accept direct proximity to the segment end waypoint when arriving on the final edge
                # (or from any post-combat angle in goal-directed shiny node mode).
                leg = progress.current_leg()
                if leg.points_world:
                    ex, ey = leg.points_world[-1]
                    in_goal_final = (
                        walk_stop_action
                        and segment.action != "collect"
                        and getattr(progress, "_goal_leg_pos", -1) == pos
                        and getattr(progress, "is_final_goal_node", False)
                    )
                    if in_goal_final:
                        prox_r = max(tail_tol, 2.4)
                        if math.hypot(world[0] - ex, world[1] - ey) <= prox_r:
                            reached = True
                    else:
                        egg_col = is_egg_route(route) and segment.action == "collect"
                        chest_col = is_chest_route(route) and segment.action == "collect"
                        next_col_fly = (
                            fly_passthrough
                            and (is_egg_route(route) or is_chest_route(route))
                            and pos + 1 < len(ordered)
                            and getattr(ordered[pos + 1], "action", None) == "collect"
                        )
                        prox_r = (
                            (3.0 if next_col_fly else max(tail_tol, 7.0))
                            if fly_passthrough
                            else (2.2 if (egg_col or chest_col) else (0.95 if segment.action == "collect" else max(tail_tol, 1.8)))
                        )
                        edge_floor = max(0, len(leg.points_world) - (3 if fly_passthrough else 2))
                        dist_end = math.hypot(world[0] - ex, world[1] - ey)
                        if dist_end <= prox_r and (egg_col or chest_col or progress.local_edge >= edge_floor):
                            reached = True
                        elif (
                            next_col_fly
                            and progress.local_edge >= edge_floor
                            and float(getattr(progress, "stalled_sec", 0.0)) >= 1.2
                            and dist_end <= 5.5
                        ):
                            # Blocked by a roof/tree canopy right beside the chest/egg: drop here and
                            # let on-foot GPS fine-tuning finish the remaining meters cleanly.
                            reached = True
                        elif (
                            segment.action == "collect"
                            and progress.local_edge >= edge_floor
                            and float(getattr(progress, "stalled_sec", 0.0)) >= 1.2
                            and dist_end <= (2.6 if egg_col else (2.4 if chest_col else 2.0))
                        ):
                            # Pushed right against the egg nest / chest hitbox inside [F] range:
                            # enter CollectAction immediately instead of stalling & teleporting away!
                            reached = True
            if not reached:
                return None
            if key in ctx.completed_action_keys:
                if ctx.pending_segment_action is None:
                    # Defense-in-depth: never trap progress spinning at the end of an already-completed segment.
                    ctx.active_segment_pos = pos
                    self.finish_action(ctx, "done")
                return None
            return pos
        radius = max(float(task.route_cfg.get("segment_arrival_radius", 48.0)), float(task.nav_cfg["follow"]["arrival_radius"]))
        end_wp = route.waypoints[seg_end]
        if math.hypot(ctx.pose.x - end_wp.x, ctx.pose.y - end_wp.y) > radius:
            return None
        task.navigator.index = seg_end
        if key in ctx.completed_action_keys:
            return None  # already handled; index advance/round finish happens in finish_action
        return pos

    def begin_action(self, ctx: RouteContext, seg_pos: int) -> Any:
        task = self.task
        route = task.route
        ordered = route.ordered_segments()
        segment = ordered[seg_pos]
        key = (task.navigator.rounds_completed, segment.index)
        task._release_motion()
        ctx.active_segment_pos = seg_pos
        ctx.pending_segment_action = key
        ctx.completed_action_keys.add(key)
        ctx.action_started_at = task.clock()
        ctx.action_result = ""
        task._emit("segment_action", stage="start", segment=segment.index, mode=segment.mode, action=segment.action,
                   round=task.navigator.rounds_completed + 1)
        status = task._start_segment_action(ctx, segment)
        ctx.action_result = status or ""
        return segment

    def tick_action(self, ctx: RouteContext) -> str | None:
        task = self.task
        if ctx.action_result in ("done", "timeout", "aborted", "failed"):
            result = ctx.action_result
        else:
            result = task._tick_segment_action(ctx) or ""
            ctx.action_result = result
        if result in ("done", "timeout", "aborted", "failed"):
            task._emit("segment_action", stage="finish", segment=ctx.pending_segment_action[1] if ctx.pending_segment_action else ctx.active_segment_pos,
                       result=result, round=task.navigator.rounds_completed + 1)
            return self.finish_action(ctx, result)
        return None

    def finish_action(self, ctx: RouteContext, result: str) -> str | None:
        task = self.task
        route = task.route
        ordered = route.ordered_segments()
        pos = max(0, min(ctx.active_segment_pos, len(ordered) - 1))
        segment = ordered[pos]
        offsets = route.segment_offsets()
        _seg_start, seg_end = offsets[pos]
        ctx.prepared_segment_key = None
        ctx.pending_segment_action = None
        if result == "aborted":
            return None
        if result == "failed":
            try:
                task._release_motion(force_all=True)
            except Exception:
                pass
            if getattr(route, "type", "") == "shiny":
                ctx.consecutive_action_failures = int(getattr(ctx, "consecutive_action_failures", 0)) + 1
                if ctx.consecutive_action_failures < 3:
                    mc = getattr(task, "mode_controller", None)
                    if mc is not None and hasattr(mc, "_unlock_if_locked"):
                        try:
                            mc._release_approach_key()
                            fr = task._latest_frame(ctx, timeout=0.025)
                            mc._unlock_if_locked(fr)
                        except Exception:
                            pass
                    try:
                        task._emit(
                            "segment_action_recovered",
                            result=result,
                            segment=segment.index,
                            consecutive=ctx.consecutive_action_failures,
                            message=(
                                f"第 {pos + 1} 段动作未确认完成，已跳过本点继续后续刷闪"
                                f"（连续异常 {ctx.consecutive_action_failures}/3）"
                            ),
                        )
                    except Exception:
                        pass
                    # Fall through to advance cleanly past this spot instead of aborting overnight shiny farm.
                    result = "timeout"
            if result == "failed":
                # A failed movement-mode/segment action must not advance to the next segment.
                code = "segment_action_failed"
                try:
                    task.control_failure = getattr(task, "control_failure", None) or code
                    task._release_motion(force_all=True)
                except Exception:
                    pass
                try:
                    task._emit("segment_action_failed", result=result, segment=segment.index, code=code,
                               nextStep="已松开按键并停止推进，请检查当前分段动作")
                except Exception:
                    pass
                return None
        else:
            ctx.consecutive_action_failures = 0
        if result == "timeout":
            try:
                task._release_motion(force_all=True)
            except Exception:
                pass
            # If a clear-mob segment action timed out while still locked onto a stray mob,
            # unlock it immediately so camera lock doesn't ruin walking into the next segment!
            mc = getattr(task, "mode_controller", None)
            if mc is not None and hasattr(mc, "_unlock_if_locked"):
                try:
                    mc._release_approach_key()
                    fr = task._latest_frame(ctx, timeout=0.025)
                    mc._unlock_if_locked(fr)
                except Exception:
                    pass
            try:
                task._emit("segment_action_timeout_skip", result=result, segment=segment.index,
                           nextStep="当前点位动作超时，自动解锁并继续下一段")
            except Exception:
                pass
        elif result == "done":
            # Also guarantee no stray camera lock leaks into walking after normal site completion.
            mc = getattr(task, "mode_controller", None)
            if mc is not None and hasattr(mc, "_unlock_if_locked"):
                try:
                    mc._release_approach_key()
                    fr = task._latest_frame(ctx, timeout=0.025)
                    mc._unlock_if_locked(fr)
                except Exception:
                    pass
        if getattr(task, "control_v2", False) and getattr(task.navigator, "progress", None) is not None:
            progress = task.navigator.progress
            if result == "done":
                ctx.goal_segment_skips = 0
            if seg_end < len(route.waypoints) - 1:
                ctx.post_action_rejoin = segment.action in ("scan_and_fight", "collect", "boss_engage")
                ctx.rejoin_detour_index = 0
                task.navigator.index = seg_end + 1
                task.navigator.finished = False
                progress.set_global_edge(seg_end + 1)
                progress.pending_event = None
                progress._progress_at = task.clock()
                progress.stalled_sec = 0.0
                # On shiny routes, immediately snap the next segment's target node from the
                # post-combat position so combat displacement never causes backtracking to old footprints.
                next_seg = ordered[pos + 1] if pos + 1 < len(ordered) else None
                is_shiny_route = (
                    getattr(route, "type", "") == "shiny"
                    or segment.action in ("scan_and_fight", "scan_only")
                )
                if (
                    is_shiny_route
                    and ctx.pose is not None
                    and next_seg is not None
                    and next_seg.mode in ("walk", "mount")
                    and hasattr(progress, "snap_goal_node")
                ):
                    world_now = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
                    progress.snap_goal_node(world_now, now=task.clock(), from_start=True)
                if getattr(task.navigator, "steering", None) is not None:
                    task.navigator.steering.reset(keep_gain=True, reason="segment_change")
                if getattr(task.navigator, "heading_estimator", None) is not None:
                    task.navigator.heading_estimator.reset("segment_change")
                # Keep this lap’s action acknowledgements across segment boundaries.
                return "follow"
            rounds = task.navigator.rounds_completed + 1
            task.navigator.rounds_completed = rounds
            task.navigator.finished = False
            task._on_round_complete(ctx)
            if rounds >= getattr(task, "_max_rounds", 1):
                ctx.done = True
                task.hfsm.finish(ctx)
                return None
            task.navigator.index = 0
            task.navigator.pid.reset()
            task.navigator.stuck_detector.reset()
            progress.reset_lap(task.clock(), progress.canvas_to_world((ctx.pose.x, ctx.pose.y)) if ctx.pose else None)
            if getattr(task.navigator, "steering", None) is not None:
                task.navigator.steering.reset(keep_gain=True, reason="lap")
            if getattr(task.navigator, "heading_estimator", None) is not None:
                task.navigator.heading_estimator.reset("lap")
            self._flight_plan_key = None
            if getattr(task, "refresh_handler", None) is None:
                next_round = rounds + 1
                total = int(getattr(task, "_max_rounds", 0) or 0)
                round_tag = f"第 {next_round}/{total} 轮" if 0 < total < 9999 else f"第 {next_round} 轮"
                task._emit("round_start", round=next_round, totalRounds=total,
                           message=f"【{round_tag}开始】开始刷{round_tag}路线")
            return "follow"
        if seg_end < len(route.waypoints) - 1:
            task.navigator.index = seg_end + 1
            task.navigator.finished = False
            task.navigator.reset_progress(ctx.pose, task.clock())
            return "follow"
        # Finished the final waypoint of this round.
        rounds = task.navigator.rounds_completed + 1
        task.navigator.rounds_completed = rounds
        task.navigator.finished = False
        task._on_round_complete(ctx)
        if rounds >= getattr(task, "_max_rounds", 1):
            ctx.done = True
            task.hfsm.finish(ctx)
            return None
        task.navigator.index = 0
        task.navigator.pid.reset()
        task.navigator.stuck_detector.reset()
        task.navigator.reset_progress(ctx.pose, task.clock())
        if getattr(task, "refresh_handler", None) is None:
            next_round = rounds + 1
            total = int(getattr(task, "_max_rounds", 0) or 0)
            round_tag = f"第 {next_round}/{total} 轮" if 0 < total < 9999 else f"第 {next_round} 轮"
            task._emit("round_start", round=next_round, totalRounds=total,
                       message=f"【{round_tag}开始】开始刷{round_tag}路线")
        return "follow"

    def action_timeout(self, ctx: RouteContext) -> str:
        task = self.task
        task._release_motion(force_all=True)
        task._emit("recovering", message="分段动作超时，继续下一段", segment=ctx.active_segment_pos)
        result = ctx.action_result or "timeout"
        nxt = self.finish_action(ctx, result)
        return nxt or "locate"
