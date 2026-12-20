"""Auto-route safety controllers: start alignment, lost-lock protection and 3-level stuck escapes."""

from __future__ import annotations

import math
from typing import Any

from ..core.navigator import Pose
from .route_context import RouteContext


class RouteSafetyController:
    def __init__(self, task: Any):
        self.task = task

    def __getattr__(self, name: str) -> Any:
        return getattr(self.task, name)

    # -- start teleport anchor ------------------------------------------
    def start_align_enter(self, ctx: RouteContext) -> None:
        task = self.task
        task._release_motion(force_all=True)
        ctx.teleport_ok = False
        ctx.teleport_pose = None
        ctx.start_aligned = False
        handler = task.start_teleport_handler
        task._emit("start_align", anchor=task.route.start_teleport_id, region=task.route.region)
        if handler is not None:
            try:
                outcome = handler(ctx.pose)
                self._apply_teleport_result(ctx, outcome)
                if getattr(outcome, "reason", "") == "dry_run":
                    ctx.teleport_ok = True
                ctx.expected_anchor = getattr(outcome, "beacon", None)
            except Exception as exc:
                import traceback
                task._emit("start_align", stage="exception", reason=type(exc).__name__,
                           message=str(exc), traceback=traceback.format_exc(limit=10))
                task._blackbox("start_teleport_exception", {"error": str(exc)})
        if ctx.teleport_ok:
            ctx.pose = ctx.teleport_pose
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
        task._held_strafe = key
        task._emit("escape", level=2, action="strafe", round=task.navigator.rounds_completed + 1)
        task._save(ctx, "RUNNING", force=True, extra={"escape": "strafe", "escapeLevel": 2})
        try:
            task.backend.key_down(key)
        except Exception:
            task._release_motion(force_all=True)
        ctx.escape_done_at = task.clock() + float(stuck["strafe_hold_sec"])

    def strafe_tick(self, ctx: RouteContext) -> str | None:
        if self.task.clock() >= ctx.escape_done_at:
            self.task._release_motion()
            self.task.navigator.reset_progress(ctx.pose, self.task.clock())
            return "follow"
        return None

    def strafe_exit(self, ctx: RouteContext) -> None:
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
        task._release_motion()
        task.backend.keyguard.release_all()
        to_start = bool(ctx.teleport_to_start) and getattr(task, "start_teleport_handler", None) is not None
        ctx.teleport_to_start = False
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
            if ctx.teleport_pose is not None:
                ctx.pose = ctx.teleport_pose
                task.navigator.notify_relocated(ctx.pose)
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
        ctx.lost_started_at = now
        ctx.relock_started_at = None
        ctx.cutscene_waiting = False
        task._emit("lost_lock", stage="enter", round=task.navigator.rounds_completed + 1, message="定位丢失，已松开全部移动键")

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
        if (fix is not None and (not fix.region or fix.region == task.route.region)
                and task.frame_gate.accept_recognition(token, frame, now)[0]
                and isinstance(getattr(fix, "confidence", None), (int, float))
                and math.isfinite(fix.confidence) and fix.confidence > 0):
            ctx.pose = Pose(float(fix.x), float(fix.y), fix.heading, now, fix.confidence)
            ctx.last_fix_wall = now
            progress = getattr(task.navigator, "progress", None)
            if progress is not None and hasattr(progress, "rejoin"):
                try:
                    world = progress.canvas_to_world((ctx.pose.x, ctx.pose.y))
                    progress.rejoin(world, max_cross=4.5, window_before=4.0, window_after=14.0)
                except Exception:
                    pass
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
