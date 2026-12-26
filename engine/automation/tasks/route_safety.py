"""Auto-route safety controllers: start alignment, lost-lock protection and 3-level stuck escapes."""

from __future__ import annotations

import math
from typing import Any

from ..core.navigator import Pose
from .route_context import RouteContext


class RouteSafetyController:
    def __init__(self, task: Any):
        self.task = task
        self._relock_sample = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.task, name)

    # -- start teleport anchor ------------------------------------------
    def start_align_enter(self, ctx: RouteContext) -> None:
        task = self.task
        task._release_motion(force_all=True)
        ctx.teleport_ok = False
        ctx.teleport_pose = None
        ctx.start_aligned = False
        resume_beacon = getattr(ctx, "resume_beacon_id", None)
        resume_seg_idx = getattr(ctx, "resume_segment_index", None)
        ctx.resume_beacon_id = None
        ctx.resume_segment_index = None
        anchor_label = resume_beacon or task.route.start_teleport_id
        task._emit("start_align", anchor=anchor_label, region=task.route.region,
                   message=f"直接打开地图传送至 {task.route.region} 起点信标 {anchor_label or ''}".strip())
        handler = task.start_teleport_handler
        if resume_beacon and getattr(task, "beacon_teleport_handler", None) is not None:
            def _resume_handler(pose, _bid=str(resume_beacon)):
                return task.beacon_teleport_handler(_bid, pose)
            handler = _resume_handler
        if handler is not None:
            try:
                outcome = handler(ctx.pose)
                self._apply_teleport_result(ctx, outcome)
                if getattr(outcome, "reason", "") == "dry_run":
                    ctx.teleport_ok = True
                ctx.expected_anchor = getattr(outcome, "beacon", None)
                if ctx.teleport_ok and resume_seg_idx is not None and hasattr(task, "v2") and hasattr(task.v2, "_teleported_segments"):
                    task.v2._teleported_segments.add((task.navigator.rounds_completed, int(resume_seg_idx)))
            except Exception as exc:
                import traceback
                task._emit("start_align", stage="exception", reason=type(exc).__name__,
                           message=str(exc), traceback=traceback.format_exc(limit=10))
                task._blackbox("start_teleport_exception", {"error": str(exc)})
        if ctx.teleport_ok:
            ctx.pose = ctx.teleport_pose
            # Reset any stale flight climb debt / unstick timers carried from before teleporting.
            nav = getattr(task, "navigator", None)
            if nav is not None:
                nav._altitude_debt_sec = 0.0
                nav._descend_until = 0.0
                nav._low_floor_hop_until = 0.0
                nav._fly_clearance_until = 0.0
                nav._fly_backoff_until = 0.0
                nav._fly_tried_clearance = False
                nav._fly_backoff_edge = None
                nav._unplanned_climb_sec = 0.0
            # Always approach waypoint zero, even if a later leg loops near the beacon.
            ctx.rejoin_on_locate = False
            ctx.start_aligned = ctx.expected_anchor is None
            # The shared controller has already seeded and confirmed this locator on
            # two post-load frames. Discard only unverified, pre-teleport tracking.
            measured = isinstance(ctx.expected_anchor, dict) and (
                ctx.expected_anchor.get("landingFrames", 0) >= 2 and
                ctx.expected_anchor.get("actualX") is not None and
                ctx.expected_anchor.get("actualY") is not None)
            if not measured and hasattr(task.locator, "reset"):
                task.locator.reset()
        else:
            ctx.alignment_failed = True
        ctx.escape_done_at = task.clock() + 0.1
        task._emit("start_align", stage="done", ok=ctx.teleport_ok, anchor=task.route.start_teleport_id)

    def start_align_tick(self, ctx: RouteContext) -> str | None:
        return "locate"

    def start_align_timeout(self, ctx: RouteContext) -> str:
        if ctx.teleport_ok:
            return "locate"
        self.task._release_motion(force_all=True)
        ctx.alignment_failed = True
        self.task._emit("start_align", stage="timeout")
        return "locate"

    # -- 3-level stuck escapes -------------------------------------------
    def jump_enter(self, ctx: RouteContext) -> None:
        task = self.task
        task._release_motion()
        stuck = task.nav_cfg["stuck"]
        is_fly = False
        try:
            seg = task.v2.current_segment(ctx)
            is_fly = getattr(seg, "mode", "") == "fly"
        except Exception:
            pass
        hold = float(stuck["jump_hold_sec"])
        action_name = "jump"
        if is_fly:
            mount_cfg = task.nav_cfg.get("mount", {}) if isinstance(task.nav_cfg, dict) else {}
            hold = max(hold, min(1.5, float(mount_cfg.get("ascend_hold_sec", 1.0))))
            action_name = "climb_over"
        task._emit("escape", level=1, action=action_name, round=task.navigator.rounds_completed + 1, hold=round(hold, 2))
        if hasattr(task, "optimizer"):
            task.optimizer.record_escape(action_name, hold_sec=hold, now=task.clock())
        task._save(ctx, "RUNNING", force=True, extra={"escape": action_name, "escapeLevel": 1})
        try:
            task.backend.tap_key(stuck["jump_key"], hold=hold)
        except Exception:
            task.backend.keyguard.release_all()
        ctx.escape_done_at = task.clock() + max(0.25, hold + 0.15)

    def jump_tick(self, ctx: RouteContext) -> str | None:
        if self.task.clock() >= ctx.escape_done_at:
            self.task.navigator.reset_progress(ctx.pose, self.task.clock())
            return "follow"
        return None

    def jump_timeout(self, ctx: RouteContext) -> str:
        self.task._release_motion()
        return "escape_teleport"

    def strafe_enter(self, ctx: RouteContext) -> None:
        task = self.task
        task._release_motion()
        stuck = task.nav_cfg["stuck"]
        key = ctx.strafe_key or stuck["strafe_keys"][0]
        is_fly = False
        try:
            seg = task.v2.current_segment(ctx)
            is_fly = getattr(seg, "mode", "") == "fly"
        except Exception:
            pass
        task._held_strafe = key
        hold_sec = float(stuck["strafe_hold_sec"])
        now = task.clock()
        self._fly_escape_stages = None
        if is_fly:
            # 3-stage flying escape:
            #   Stage 1 (0.55s): pure backoff (S) to pull clear of wall/canopy
            #   Stage 2 (1.30s): solid SPACE hold to climb well above obstacle
            #   Stage 3 (0.80s): side strafe + SPACE + continuous horizontal turn to circle clear
            back_sec, climb_sec, turn_sec = 0.55, 1.30, 0.80
            hold_sec = back_sec + climb_sec + turn_sec
            self._fly_escape_stages = {
                "phase": "back",
                "key": str(key).upper(),
                "back_until": now + back_sec,
                "climb_until": now + back_sec + climb_sec,
                "next_yaw_at": now + back_sec + climb_sec,
            }
            task._emit("escape", level=2, action="backoff_climb_turn", key=key,
                       backSec=back_sec, climbSec=climb_sec, turnSec=turn_sec,
                       round=task.navigator.rounds_completed + 1)
            if hasattr(task, "optimizer"):
                task.optimizer.record_escape("spiral_strafe_climb", hold_sec=climb_sec + 0.3, now=now)
            task._save(ctx, "RUNNING", force=True, extra={"escape": "backoff_climb_turn", "escapeLevel": 2})
            try:
                task.backend.key_down("S")
                task._held_fly_keys.add("S")
                task.navigator._altitude_debt_sec = float(getattr(task.navigator, "_altitude_debt_sec", 0.0)) + climb_sec + 0.3
                task.navigator._no_sprint_until = now + hold_sec + 2.0
            except Exception:
                task._release_motion(force_all=True)
        else:
            task._emit("escape", level=2, action="strafe", round=task.navigator.rounds_completed + 1)
            if hasattr(task, "optimizer"):
                task.optimizer.record_escape("strafe", hold_sec=hold_sec, now=now)
            task._save(ctx, "RUNNING", force=True, extra={"escape": "strafe", "escapeLevel": 2})
            try:
                task.backend.key_down(key)
            except Exception:
                task._release_motion(force_all=True)
        ctx.escape_done_at = now + hold_sec

    def strafe_tick(self, ctx: RouteContext) -> str | None:
        now = self.task.clock()
        if now >= ctx.escape_done_at:
            self._fly_escape_stages = None
            self.task._release_motion()
            self.task.navigator.reset_progress(ctx.pose, now)
            return "follow"
        st = getattr(self, "_fly_escape_stages", None)
        if st is not None:
            task = self.task
            try:
                if st["phase"] == "back" and now >= st["back_until"]:
                    task.backend.key_up("S")
                    task._held_fly_keys.discard("S")
                    task.backend.key_down("SPACE")
                    task._held_fly_keys.add("SPACE")
                    st["phase"] = "climb"
                elif st["phase"] == "climb" and now >= st["climb_until"]:
                    side = st["key"]
                    task.backend.key_down(side)
                    task._held_fly_keys.add(side)
                    st["phase"] = "turn"
                if st["phase"] == "turn" and now >= st["next_yaw_at"]:
                    st["next_yaw_at"] = now + 0.12
                    dx = -30 if st["key"] == "A" else 30
                    task.backend.move_rel(dx, 0)
            except Exception:
                task._release_motion(force_all=True)
        return None

    def strafe_exit(self, ctx: RouteContext) -> None:
        self._fly_escape_stages = None
        self.task._release_motion()

    def strafe_timeout(self, ctx: RouteContext) -> str:
        self.task._release_motion()
        return "escape_teleport"

    # -- teleport (start anchor or nearest beacon) ----------------------
    @staticmethod
    def _apply_teleport_result(ctx: RouteContext, result: Any) -> None:
        if hasattr(result, "ok"):
            ctx.teleport_ok = bool(getattr(result, "ok"))
            outcome_pose = getattr(result, "pose", None)
            if isinstance(outcome_pose, Pose):
                ctx.teleport_pose = outcome_pose
        elif result is True:
            ctx.teleport_ok = True
        elif isinstance(result, Pose):
            ctx.teleport_ok = True
            ctx.teleport_pose = result
        elif isinstance(result, tuple) and result:
            ctx.teleport_ok = bool(result[0])
            if len(result) > 1 and isinstance(result[1], Pose):
                ctx.teleport_pose = result[1]

    def teleport_enter(self, ctx: RouteContext) -> None:
        task = self.task
        if hasattr(task, "optimizer"):
            task.optimizer.record_escape("teleport", now=task.clock())
        task._release_motion()
        task.backend.keyguard.release_all()
        to_start = bool(ctx.teleport_to_start) and getattr(task, "start_teleport_handler", None) is not None
        ctx.teleport_to_start = False
        route = getattr(task, "route", None)
        segments = getattr(route, "segments", ()) if route is not None else ()
        ctx.segment_recovery_target = None
        # Smart local-segment recovery on multi-segment V2 routes:
        # Never discard 10+ minutes of earlier completed segments by jumping back to segment 0!
        # 1st stall on segment P -> teleport to segment P's own starting beacon (keep segments 0..P-1).
        # 2nd stall on segment P -> skip obstacle and advance to segment P+1's starting beacon.
        beacon_tp = getattr(task, "beacon_teleport_handler", None)
        if getattr(route, "is_v2", False) and beacon_tp is not None and len(segments) > 1 and hasattr(task, "v2"):
            ordered = route.ordered_segments()
            offsets = route.segment_offsets()
            pos = task.v2.current_segment_pos(ctx)
            rounds = task.navigator.rounds_completed
            seg_key = (rounds, pos)
            tries = int(ctx.segment_escape_counts.get(seg_key, 0))
            target_info: tuple[int, int, str, int, bool] | None = None
            if tries == 0 and getattr(ordered[pos], "teleport_id", None):
                target_info = (pos, ordered[pos].index, str(ordered[pos].teleport_id), offsets[pos][0], False)
            else:
                for nxt in range(pos + 1, len(ordered)):
                    if getattr(ordered[nxt], "teleport_id", None):
                        target_info = (nxt, ordered[nxt].index, str(ordered[nxt].teleport_id), offsets[nxt][0], True)
                        break
            if target_info is not None:
                t_pos, t_seg_idx, t_beacon, t_start_wp, skipped = target_info
                ctx.segment_escape_counts[seg_key] = tries + 1
                ctx.restart_after_landing = False
                action_label = "teleport_next_segment" if skipped else "teleport_segment"
                msg = (
                    f"第 {pos + 1} 段连续卡顿，自动跳过障碍前往第 {t_pos + 1}/{len(ordered)} 段继续"
                    if skipped
                    else f"第 {t_pos + 1}/{len(ordered)} 段卡顿，传送回本段起点继续（保留前 {t_pos} 段进度）"
                )
                task._emit("escape", level=3, action=action_label, segment=t_seg_idx, beacon=t_beacon,
                           round=rounds + 1, message=msg)
                task._save(ctx, "RUNNING", force=True, extra={"escape": action_label, "escapeLevel": 3, "segment": t_seg_idx})
                ctx.teleport_ok = False
                ctx.teleport_pose = None
                try:
                    outcome = beacon_tp(t_beacon, ctx.pose)
                    self._apply_teleport_result(ctx, outcome)
                    if getattr(outcome, "reason", "") == "dry_run":
                        ctx.teleport_ok = True
                    ctx.expected_anchor = getattr(outcome, "beacon", None)
                    if ctx.teleport_ok:
                        if hasattr(task.locator, "reset"):
                            task.locator.reset()
                        task.navigator.index = t_start_wp
                        task.navigator._escape_level = 0
                        task.navigator._altitude_debt_sec = 0.0
                        task.navigator._descend_until = 0.0
                        task.navigator._low_floor_hop_until = 0.0
                        task.navigator._fly_clearance_until = 0.0
                        task.navigator._fly_backoff_until = 0.0
                        task.navigator._fly_tried_clearance = False
                        task.navigator._fly_backoff_edge = None
                        task.navigator._unplanned_climb_sec = 0.0
                        if hasattr(task.navigator, "stuck_detector"):
                            task.navigator.stuck_detector.reset()
                        progress = getattr(task.navigator, "progress", None)
                        if getattr(task, "control_v2", False) and progress is not None:
                            try:
                                progress.set_global_edge(t_start_wp)
                            except Exception:
                                pass
                        task.v2.cancel_altitude("segment_escape_teleport")
                        task.v2.flight = None
                        task.v2._flight_plan_key = None
                        task.v2._prepare_attempts.clear()
                        task.v2._teleported_segments.add((rounds, t_seg_idx))
                        ctx.segment_recovery_target = (t_pos, t_start_wp)
                        ctx.active_segment_pos = t_pos
                        ctx.prepared_segment_key = None
                        ctx.pending_segment_action = None
                        if hasattr(task.v2, "rewind_completed_actions"):
                            task.v2.rewind_completed_actions(ctx, t_pos)
                    else:
                        task._emit("escape", level=3, action="teleport_failed", segment=t_seg_idx, beacon=t_beacon)
                except Exception as exc:
                    task._emit("start_align", stage="exception", reason=str(exc))
                    if getattr(task.backend, "focus_lost", False):
                        ctx.retry_teleport_on_focus = True
                    task._blackbox("teleport_exception", {"error": str(exc)})
                ctx.escape_done_at = task.clock() + 0.25
                return
        ctx.restart_after_landing = bool(to_start and getattr(task, "control_v2", False) and getattr(route, "is_v2", False))
        unsafe_action = any(s.action not in ("move", "scan_and_fight", "scan_only") for s in segments)
        is_shiny_clear = any(s.action in ("scan_and_fight", "scan_only") for s in segments)
        max_restarts = 3 if is_shiny_clear else 1
        restart_count = int(getattr(ctx, "restart_count_in_round", 0) if ctx.restart_round == task.navigator.rounds_completed else 0)
        if ctx.restart_after_landing and (unsafe_action or restart_count >= max_restarts):
            task.control_failure = "restart_unsafe_or_exhausted"
            task._emit("recovery_stopped", reason=task.control_failure)
            return
        if ctx.restart_after_landing:
            ctx.restart_count_in_round = restart_count + 1
        handler = task.start_teleport_handler if to_start else task.teleport_handler
        task._emit("escape", level=3, action="teleport_start" if to_start else "teleport", round=task.navigator.rounds_completed + 1)
        task._save(ctx, "RUNNING", force=True, extra={"escape": "teleport_start" if to_start else "teleport", "escapeLevel": 3})
        ctx.teleport_ok = False
        ctx.teleport_pose = None
        if handler is not None:
            try:
                outcome = handler(ctx.pose)
                self._apply_teleport_result(ctx, outcome)
                ctx.expected_anchor = getattr(outcome, "beacon", None)
                if ctx.teleport_ok and hasattr(task.locator, "reset"):
                    task.locator.reset()
                if not ctx.teleport_ok:
                    task._emit("escape", level=3, action="teleport_failed")
            except Exception as exc:
                task._emit("start_align", stage="exception", reason=str(exc))
                if getattr(task.backend, "focus_lost", False):
                    ctx.retry_teleport_on_focus = True
                    ctx.teleport_to_start = to_start
                task._blackbox("teleport_exception", {"error": str(exc)})
        ctx.escape_done_at = task.clock() + 0.25

    def _retry_focus(self, ctx: RouteContext) -> None:
        # The task loop checks foreground and interrupts before dispatching this state.
        if ctx.retry_teleport_on_focus:
            self.teleport_enter(ctx)
            ctx.retry_teleport_on_focus = False
            ctx.teleport_to_start = False

    def teleport_tick(self, ctx: RouteContext) -> str | None:
        self._retry_focus(ctx)
        task = self.task
        if task.clock() < ctx.escape_done_at:
            return None
        if ctx.teleport_ok:
            if ctx.segment_recovery_target is not None:
                ctx.segment_recovery_target = None
                ctx.rejoin_on_locate = False
                ctx.pose = None
                ctx.start_aligned = True
            elif ctx.restart_after_landing:
                # Verify a fresh post-load observation before resetting the lap.
                ctx.rejoin_on_locate = False
                ctx.pose = None
                ctx.start_aligned = False
                if not ctx.expected_anchor:
                    task.control_failure = "unverified_restart_anchor"
                    return None
            elif ctx.teleport_pose is not None:
                ctx.pose = ctx.teleport_pose
                task.navigator.notify_relocated(ctx.pose)
                rewound = getattr(task.navigator, "_last_rewound_actions", None)
                if rewound and getattr(task.v2, "flight", None) is not None:
                    task.navigator._last_rewound_actions = []
                    task.v2.flight.rewind_actions(rewound, reason="teleport_rollback")
                progress = getattr(task.navigator, "progress", None)
                if getattr(task.route, "is_v2", False) and progress is not None and hasattr(task.v2, "rewind_completed_actions"):
                    task.v2.rewind_completed_actions(ctx, progress.leg_pos)
            else:
                ctx.pose = None
                ctx.rejoin_on_locate = True
            ctx.prepared_segment_key = None
            task._emit("locating", message="正在确认传送落点", round=task.navigator.rounds_completed + 1)
            return "locate"
        if task.teleport_handler is not None or task.start_teleport_handler is not None:
            ctx.alignment_failed = True
            task._emit("start_align", stage="recovery_failed")
            return None
        task.navigator.reset_progress(ctx.pose, task.clock())
        return "follow"

    def teleport_timeout(self, ctx: RouteContext) -> str:
        self._retry_focus(ctx)
        if ctx.teleport_ok:
            ctx.escape_done_at = self.task.clock()
            return self.teleport_tick(ctx) or "locate"
        task = self.task
        task._release_motion(force_all=True)
        task.navigator.reset_progress(ctx.pose, task.clock())
        if task.teleport_handler is not None or task.start_teleport_handler is not None:
            ctx.alignment_failed = True
            task._emit("start_align", stage="timeout")
            return "locate"
        task.navigator._escape_level = 0
        task.navigator._next_escape_at = task.clock() + 8.0
        return "follow"

    # -- lost lock (>3s keys released; wait cutscene; else re-lock/teleport start) --
    def lost_lock_enter(self, ctx: RouteContext) -> None:
        task = self.task
        task._release_motion(force_all=True)
        now = task.clock()
        if hasattr(task, "dump_lock_loss"):
            task.dump_lock_loss(ctx)
        self._relock_sample = None
        ctx.lost_started_at = now
        ctx.relock_started_at = None
        ctx.cutscene_waiting = False
        if hasattr(task.locator, "reset"):
            try:
                task.locator.reset()
            except Exception:
                pass
        task._emit("lost_lock", stage="enter", reason=getattr(ctx, "lock_reason", "unknown"),
                   gapSec=round(now - ctx.last_fix_wall, 3), seq=ctx.last_seq, round=task.navigator.rounds_completed + 1, message="定位丢失，已松开全部移动键")

    def _confirm_rejoin(self, fix, frame, now):
        task = self.task
        progress = getattr(task.navigator, "progress", None)
        if not getattr(task, "control_v2", False) or progress is None:
            return True
        if fix.confidence < .4 or fix.region != task.route.region:
            self._relock_sample = None
            return False
        world = progress.canvas_to_world((fix.x, fix.y))
        previous = self._relock_sample
        self._relock_sample = (frame.seq, now, world)
        if previous is None or frame.seq <= previous[0] or not 0 < now - previous[1] <= .6:
            return False
        if math.dist(previous[2], world) > 2.0 + 12 * (now - previous[1]):
            return False
        before = progress.s
        is_shiny_clear = any(s.action in ("scan_and_fight", "scan_only") for s in task.route.segments)
        # Combat lunges on clear-mob shiny routes can displace the player 10-20 world units off-line.
        if is_shiny_clear:
            hit = progress.rejoin(world, max_cross=25.0, window_before=18.0, window_after=25.0)
        else:
            hit = progress.rejoin(world, max_cross=4.5, window_before=6., window_after=14.)
        if hit is None:
            return False
        task.navigator.index = progress.global_edge + 1
        task._emit("route_rejoin", fromS=before, toS=progress.s, edge=progress.global_edge)
        return True

    def lost_lock_tick(self, ctx: RouteContext) -> str | None:
        task = self.task
        now = task.clock()
        frame = task._latest_frame(ctx, timeout=0.025)
        if frame is None:
            return None
        token = task.frame_gate.begin_recognition()
        waiting, fix = task._route_observation(frame)
        now = task.clock()
        if waiting:
            task._release_motion(force_all=True)
            self._relock_sample = None
            ctx.relock_started_at = None
            if not ctx.cutscene_waiting or now - ctx.last_cutscene_emit >= 8.0:
                ctx.cutscene_waiting = True
                ctx.last_cutscene_emit = now
                task._emit("lost_lock", stage="waiting_cutscene", round=task.navigator.rounds_completed + 1,
                           reason=task._scene_hint, skipRatio=task._skip_ratio,
                           message="小地图暂不可用，已松键并持续检查定位")
            if now - ctx.lost_started_at >= float(task.nav_cfg["locator"].get("cutscene_wait_timeout_sec", 45.0)):
                ctx.teleport_to_start = True
                return "escape_teleport"
            return None
        ctx.cutscene_waiting = False
        if fix is None:
            self._relock_sample = None
        if (fix is not None and (not fix.region or fix.region == task.route.region)
                and task.frame_gate.accept_recognition(token, frame, now)[0]
                and isinstance(getattr(fix, "confidence", None), (int, float))
                and math.isfinite(fix.confidence) and fix.confidence > 0
                and self._confirm_rejoin(fix, frame, now)):
            ctx.pose = Pose(float(fix.x), float(fix.y), fix.heading, now, fix.confidence)
            ctx.last_fix_wall = now
            task.navigator.reset_progress(ctx.pose, now)
            task._emit("relocked", round=task.navigator.rounds_completed + 1,
                       pose=[round(ctx.pose.x, 1), round(ctx.pose.y, 1)])
            return "follow"
        if ctx.relock_started_at is None:
            ctx.relock_started_at = now
        if now - ctx.relock_started_at >= float(task.nav_cfg["locator"].get("relock_timeout_sec", 3.0)):
            ctx.teleport_to_start = True
            task._emit("lost_lock", stage="relock_failed", round=task.navigator.rounds_completed + 1,
                       message="重新定位失败，回起点传送重试")
            return "escape_teleport"
        return None

    def lost_lock_timeout(self, ctx: RouteContext) -> str:
        task = self.task
        task._release_motion(force_all=True)
        ctx.teleport_to_start = True
        task._emit("lost_lock", stage="timeout", round=task.navigator.rounds_completed + 1)
        return "escape_teleport"
