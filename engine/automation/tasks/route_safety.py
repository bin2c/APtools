"""Auto-route safety controllers: start alignment, lost-lock protection and 3-level stuck escapes."""

from __future__ import annotations

import math
from typing import Any

from ..core.navigator import Pose
from ..core.route_policy import is_chest_route, is_egg_route, is_shiny_route, is_shiny_clear_route
from .route_context import RouteContext


class RouteSafetyController:
    def __init__(self, task: Any):
        self.task = task
        self._detour = None
        self._retry_side = None
        self._spiral_tried_site = None
        self._spiral_attempt_count = 0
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
    def _walk_site(self, ctx):
        task = self.task
        try:
            seg = task.v2.current_segment(ctx)
        except (AttributeError, IndexError, TypeError):
            return None
        if getattr(seg, "mode", "") not in ("walk", "mount") or ctx.pose is None:
            return None
        return (task.navigator.rounds_completed, getattr(seg, "index", 0), task.navigator.index)

    def retry_other_side(self, ctx):
        retry, self._retry_side = self._retry_side, None
        if retry is None or retry[0] != self._walk_site(ctx):
            return False
        ctx.strafe_key = retry[1]
        return True

    def prefer_lateral(self, ctx):
        task = self.task
        nav = task.navigator
        if ctx.pose is None:
            return False
        site = (nav.rounds_completed, nav.index)
        if getattr(nav, "_side_probe_site", None) != site:
            nav._side_probe_site, nav._side_probe_count = site, 0
        if nav._side_probe_count >= 2:
            return self.first_spiral(ctx)
        self._pending_side = ("A", "D")[nav._side_probe_count]
        nav._side_probe_count += 1
        ctx.strafe_key = self._pending_side
        return True

    def first_spiral(self, ctx):
        site = self._walk_site(ctx)
        if site is None or self._spiral_tried_site == site:
            return False
        return self.try_spiral_climb_escape(ctx)

    def try_spiral_climb_escape(self, ctx) -> bool:
        """On walk/mount segments, when blocked (e.g. fell off a cliff
        after combat), summon the flying mount and execute a full multi-stage spiral climb
        (allowing up to 2 attempts: standard spiral, then opposite-side higher spiral)."""
        site = self._walk_site(ctx)
        if site is None:
            return False
        if getattr(self.task, "mount_controller", None) is None:
            return False
        if self._spiral_tried_site != site:
            self._spiral_tried_site = site
            self._spiral_attempt_count = 0
        if self._spiral_attempt_count >= 2:
            return False
        self._spiral_attempt_count += 1
        ctx.force_spiral_climb = True
        if self._spiral_attempt_count >= 2:
            keys = self.task.nav_cfg["stuck"]["strafe_keys"]
            cur = str(ctx.strafe_key or keys[0]).upper()
            ctx.strafe_key = keys[-1] if cur == str(keys[0]).upper() else keys[0]
        return True

    def jump_enter(self, ctx: RouteContext) -> None:
        self._retry_side = None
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
        if hasattr(task, "escape_memory"):
            task.escape_memory.record_action(action_name, now=task.clock())
        task._save(ctx, "RUNNING", force=True, extra={"escape": action_name, "escapeLevel": 1})
        try:
            task.backend.tap_key(stuck["jump_key"], hold=hold)
        except Exception:
            task.backend.keyguard.release_all()
        ctx.escape_done_at = task.clock() + max(0.25, hold + 0.15)

    def jump_tick(self, ctx: RouteContext) -> str | None:
        touch = getattr(self.task, "lease_touch", None)
        if callable(touch):
            try:
                touch()
            except Exception:
                pass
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
        self._detour = None
        side = getattr(self, "_pending_side", None)
        self._pending_side = None
        if side:
            # Release on timer, interruption or state exit, then let navigation retry the target.
            self._retry_side = None
            task._held_strafe = side
            duration = ((.22, .39) if is_fly else (.38, .66))[side == "D"]
            ctx.escape_done_at = now + duration
            task._emit("escape", action="lateral_probe", key=side,
                       waypoint=task.navigator.index, holdSec=duration,
                       message="受阻，向左试走后重试当前目标" if side == "A" else "仍受阻，向右试走后重试当前目标")
            try:
                task.backend.key_down(side)
            except Exception:
                task._release_motion(force_all=True)
                ctx.escape_done_at = now
            return
        force_spiral = bool(getattr(ctx, "force_spiral_climb", False))
        if force_spiral:
            ctx.force_spiral_climb = False
            task._held_strafe = None
            mc = getattr(task, "mount_controller", None)
            mounted_fly = False
            if mc is not None:
                try:
                    res = mc.ensure_mode("fly")
                    mounted_fly = bool(getattr(res, "ok", res is True))
                except Exception:
                    mounted_fly = False
                # If trapped under a cave/bridge/tree roof where flying mount can't be summoned in place,
                # run out in all 4 directions (back -> forward -> left -> right) and retry takeoff!
                if not mounted_fly and hasattr(task, "backend") and hasattr(task.backend, "key_down"):
                    from ..core.boss_io import is_breakpoint_paused
                    for esc_key, esc_dur in (("S", 1.4), ("W", 1.6), ("A", 1.5), ("D", 1.6)):
                        stop_ev = getattr(task, "_active_stop_event", None)
                        if (stop_ev is not None and stop_ev.is_set()) or is_breakpoint_paused(task.backend):
                            break
                        task._emit(
                            "escape",
                            level=2,
                            action="walk_out_for_takeoff",
                            key=esc_key,
                            holdSec=esc_dur,
                            round=task.navigator.rounds_completed + 1,
                            message=f"底层脱困无法原地起飞，先向 {esc_key} 跑出 {esc_dur:.1f}s 再尝试起飞",
                        )
                        try:
                            task.backend.key_down(esc_key)
                            try:
                                rem = esc_dur
                                while rem > 0.0:
                                    step_s = min(0.10, rem)
                                    if hasattr(task, "sleep"):
                                        task.sleep(step_s)
                                    rem -= step_s
                                    if (stop_ev is not None and stop_ev.is_set()) or is_breakpoint_paused(task.backend):
                                        break
                            finally:
                                task.backend.key_up(esc_key)
                            if hasattr(task, "sleep"):
                                task.sleep(0.18)
                            res_retry = mc.ensure_mode("fly")
                            mounted_fly = bool(getattr(res_retry, "ok", res_retry is True))
                            if mounted_fly:
                                break
                        except Exception:
                            try:
                                task.backend.keyguard.release_all()
                            except Exception:
                                pass
                            break
            if not mounted_fly:
                self._fly_escape_stages = {"dismount_after": True, "unverified_takeoff": True}
                task._emit(
                    "escape",
                    level=2,
                    action="walk_spiral_climb_mount_failed",
                    round=task.navigator.rounds_completed + 1,
                    message="尝试召唤飞行坐骑螺旋上升失败，继续后续脱困",
                )
                ctx.escape_done_at = task.clock()
                return
            now = task.clock()
            attempt_no = max(1, int(getattr(self, "_spiral_attempt_count", 1) or 1))
            if attempt_no >= 2:
                back_sec, climb_sec, turn_sec, glide_sec = 0.60, 2.35, 1.55, 1.05
            else:
                back_sec, climb_sec, turn_sec, glide_sec = 0.55, 1.85, 1.45, 0.95
            hold_sec = back_sec + climb_sec + turn_sec + glide_sec
            self._fly_escape_stages = {
                "phase": "back",
                "key": str(key).upper(),
                "back_until": now + back_sec,
                "climb_until": now + back_sec + climb_sec,
                "turn_until": now + back_sec + climb_sec + turn_sec,
                "next_yaw_at": now + back_sec + climb_sec,
                "yaw_step": 36,
                "yaw_interval": 0.10,
                "dismount_after": True,
                "attempt": attempt_no,
            }
            touch = getattr(task, "lease_touch", None)
            if callable(touch):
                try:
                    touch()
                except Exception:
                    pass
            task._emit(
                "escape",
                level=2,
                action="walk_spiral_climb",
                key=key,
                attempt=attempt_no,
                backSec=back_sec,
                climbSec=climb_sec,
                turnSec=turn_sec,
                glideSec=glide_sec,
                round=task.navigator.rounds_completed + 1,
                message=(
                    f"疑似掉落崖下/地形受阻，自动召唤飞行坐骑螺旋上升脱困"
                    + (f"（第 {attempt_no} 次加高反方向）" if attempt_no >= 2 else "")
                ),
            )
            if hasattr(task, "escape_memory"):
                task.escape_memory.record_action("walk_spiral_climb", side=str(key).upper(), now=now)
            task._save(ctx, "RUNNING", force=True, extra={"escape": "walk_spiral_climb", "escapeLevel": 2})
            try:
                task.backend.key_down("S")
                task._held_fly_keys.add("S")
            except Exception:
                task._release_motion(force_all=True)
                ctx.escape_done_at = now
                return
            ctx.escape_done_at = now + hold_sec
            return
        site = self._walk_site(ctx)
        if site is not None:
            second = task.navigator._escape_level >= 3
            keys = stuck["strafe_keys"]
            self._retry_side = None if second else (site, keys[-1] if key == keys[0] else keys[0])
            task._held_strafe = None
            task._emit("escape", level=2, action="backoff_detour", key=key,
                       waypoint=site[2], attempt=2 if second else 1, round=site[0]+1)
            if hasattr(task, "escape_memory"):
                task.escape_memory.record_action("backoff_detour", side=str(key).upper(), now=task.clock())
            task._save(ctx, "RUNNING", force=True, extra={"escape": "backoff_detour", "escapeLevel": 2})
            now = task.clock()
            self._detour = ("back", now + 0.32, key, second)
            ctx.escape_done_at = now + 2.1
            try:
                task._held_strafe = "S"
                task.backend.key_down("S")
            except Exception:
                task._release_motion(force_all=True)
                ctx.escape_done_at = now
            return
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
            if hasattr(task, "escape_memory"):
                task.escape_memory.record_action("backoff_climb_turn", side=str(key).upper(), now=now)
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
            if hasattr(task, "escape_memory"):
                task.escape_memory.record_action("strafe", side=str(key).upper(), now=now)
            task._save(ctx, "RUNNING", force=True, extra={"escape": "strafe", "escapeLevel": 2})
            try:
                task.backend.key_down(key)
            except Exception:
                task._release_motion(force_all=True)
        ctx.escape_done_at = now + hold_sec

    def strafe_tick(self, ctx: RouteContext) -> str | None:
        now = self.task.clock()
        touch = getattr(self.task, "lease_touch", None)
        if callable(touch):
            try:
                touch()
            except Exception:
                pass
        if now >= ctx.escape_done_at:
            st = getattr(self, "_fly_escape_stages", None)
            dismount_after = bool(isinstance(st, dict) and st.get("dismount_after"))
            self._fly_escape_stages = None
            self.task._release_motion()
            if dismount_after:
                if not self._finish_spiral(ctx, confirmed=not st.get("unverified_takeoff")):
                    return "escape_teleport"
                self.task.navigator._escape_level = 0
                self.task.navigator._escape_anchor = None
                self.task.navigator._next_escape_at = float("-inf")
                if hasattr(self.task, "frame_gate") and self.task.frame_gate is not None:
                    self.task.frame_gate.bump("spiral_climb_done", at_seq=ctx.last_seq)
                now = self.task.clock()
            self.task.navigator.reset_progress(ctx.pose, now)
            return "follow"
        if self._detour is not None:
            phase, until, side, second = self._detour
            if now < until:
                return None
            task = self.task
            try:
                if phase == "back":
                    task._release_motion()
                    task._held_strafe = side
                    task.backend.key_down(side)
                    self._detour = ("side", now + (0.88 if second else 0.60), side, second)
                elif phase == "side":
                    task._held_forward = True
                    task.backend.key_down(task.nav_cfg["follow"]["forward_key"])
                    self._detour = ("diagonal", now + 0.38, side, second)
                    ctx.escape_done_at = min(ctx.escape_done_at, now + 0.38)
            except Exception:
                task._release_motion(force_all=True)
                ctx.escape_done_at = now
            return None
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
                elif st["phase"] == "turn" and st.get("turn_until") is not None and now >= st["turn_until"]:
                    side = st["key"]
                    task.backend.key_up(side)
                    task._held_fly_keys.discard(side)
                    fwd = task.nav_cfg["follow"]["forward_key"]
                    task.backend.key_down(fwd)
                    task._held_fly_keys.add(fwd)
                    st["phase"] = "glide"
                if st["phase"] == "turn" and now >= st["next_yaw_at"]:
                    st["next_yaw_at"] = now + float(st.get("yaw_interval", 0.12))
                    step = int(st.get("yaw_step", 30))
                    dx = -step if st["key"] == "A" else step
                    task.backend.move_rel(dx, 0)
            except Exception:
                task._release_motion(force_all=True)
        return None

    def strafe_exit(self, ctx: RouteContext) -> None:
        self._detour = None
        self._fly_escape_stages = None
        self.task._release_motion()

    def _finish_spiral(self, ctx, *, confirmed=True):
        task = self.task
        ctx.prepared_segment_key = None
        if hasattr(task, "v2"):
            task.v2._walk_verified_round = None
        mc = getattr(task, "mount_controller", None)
        try:
            if confirmed and hasattr(mc, "finish_escape_flight"):
                result = mc.finish_escape_flight()
            else:
                result = mc.ensure_mode("walk")
            ok = bool(getattr(result, "ok", result is True))
            reason = getattr(result, "reason", "")
        except Exception as exc:
            ok, reason = False, str(exc)
        task._emit("escape_dismount", ok=ok, reason=reason,
                   message="脱困后已确认下坐骑，继续路线" if ok else "脱困后未确认下坐骑，暂停推进并重新定位")
        if not ok:
            ctx.teleport_to_start = True
        else:
            # Flight and dismount time is not a tracking outage. Reacquire on fresh frames.
            ctx.last_fix_wall = task.clock()
            locator = getattr(task, "locator", None)
            if (hasattr(locator, "hint_after_scan") and hasattr(ctx.pose, "x")
                    and hasattr(task.route, "region")):
                locator.reset()
                locator.hint_after_scan(task.route.region, ctx.pose.x, ctx.pose.y, ctx.last_fix_wall)
        return ok

    def strafe_timeout(self, ctx: RouteContext) -> str:
        st = getattr(self, "_fly_escape_stages", None)
        dismount_after = bool(isinstance(st, dict) and st.get("dismount_after"))
        self._detour = None
        self._fly_escape_stages = None
        self.task._release_motion()
        if dismount_after:
            if not self._finish_spiral(ctx, confirmed=not st.get("unverified_takeoff")):
                return "escape_teleport"
            self.task.navigator.reset_progress(ctx.pose, self.task.clock())
            return "follow"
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

    @staticmethod
    def _is_measured_landing(beacon: Any) -> bool:
        return (
            isinstance(beacon, dict)
            and beacon.get("landingFrames", 0) >= 2
            and beacon.get("actualX") is not None
            and beacon.get("actualY") is not None
        )

    def teleport_enter(self, ctx: RouteContext) -> None:
        self._retry_side = None
        task = self.task
        if hasattr(task, "optimizer"):
            task.optimizer.record_escape("teleport", now=task.clock())
        if hasattr(task, "escape_memory"):
            task.escape_memory.record_failure("teleport", now=task.clock())
        task._release_motion()
        task.backend.keyguard.release_all()
        to_start = bool(ctx.teleport_to_start) and getattr(task, "start_teleport_handler", None) is not None
        ctx.teleport_to_start = False
        route = getattr(task, "route", None)
        segments = getattr(route, "segments", ()) if route is not None else ()
        is_chest = is_chest_route(route) or is_egg_route(route)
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
            if tries == 0:
                if getattr(ordered[pos], "teleport_id", None):
                    target_info = (pos, ordered[pos].index, str(ordered[pos].teleport_id), offsets[pos][0], False)
                elif is_chest:
                    # On multi-chest subroutes, walk back to the current subroute's anchor segment.
                    for prev in range(pos - 1, -1, -1):
                        if getattr(ordered[prev], "teleport_id", None):
                            target_info = (prev, ordered[prev].index, str(ordered[prev].teleport_id), offsets[prev][0], False)
                            break
            # A route-level beacon also anchors the first leg. Retry it before skipping a group.
            if (tries == 0 and target_info is None and getattr(route, "start_teleport_id", None)
                    and (pos == 0 or (is_chest and not any(getattr(seg, "teleport_id", None) for seg in ordered[:pos+1])))):
                target_info = (0, ordered[0].index, str(route.start_teleport_id), offsets[0][0], False)
            if target_info is None:
                cur_beacon = str(getattr(ordered[pos], "teleport_id", "") or "")
                for nxt in range(pos + 1, len(ordered)):
                    nxt_beacon = str(getattr(ordered[nxt], "teleport_id", "") or "")
                    if nxt_beacon and (not is_chest or nxt_beacon != cur_beacon or tries >= 1):
                        target_info = (nxt, ordered[nxt].index, nxt_beacon, offsets[nxt][0], True)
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
                        # Keep the warm post-teleport minimap seed verified by TeleportController!
                        # Resetting locator here forces a slow global search that stalls near water/rifts.
                        measured = self._is_measured_landing(ctx.expected_anchor)
                        if measured:
                            ctx.teleport_pose = Pose(
                                float(ctx.expected_anchor["actualX"]),
                                float(ctx.expected_anchor["actualY"]),
                                None,
                                task.clock(),
                                0.9,
                            )
                        elif hasattr(task.locator, "reset"):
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
                        if is_chest:
                            # Chest route resilience: jump to the next subroute beacon instead of aborting the run.
                            next_sub = None
                            for nxt in range(t_pos + 1, len(ordered)):
                                nxt_b = str(getattr(ordered[nxt], "teleport_id", "") or "")
                                if nxt_b and nxt_b != t_beacon:
                                    next_sub = (nxt, ordered[nxt].index, nxt_b, offsets[nxt][0])
                                    break
                            if next_sub is not None:
                                n_pos, n_seg_idx, n_beacon, n_start_wp = next_sub
                                task.navigator.index = n_start_wp
                                progress = getattr(task.navigator, "progress", None)
                                if getattr(task, "control_v2", False) and progress is not None:
                                    try:
                                        progress.set_global_edge(n_start_wp)
                                        progress.pending_event = None
                                    except Exception:
                                        pass
                                task.v2.cancel_altitude("chest_escape_skip")
                                task.v2.flight = None
                                task.v2._flight_plan_key = None
                                task.v2._prepare_attempts.clear()
                                ctx.active_segment_pos = n_pos
                                ctx.prepared_segment_key = None
                                ctx.pending_segment_action = None
                                ctx.expected_anchor = None
                                ctx.teleport_ok = True
                                ctx.segment_recovery_target = (n_pos, n_start_wp)
                                task._emit(
                                    "segment_teleport_skipped",
                                    segment=t_seg_idx,
                                    beacon=t_beacon,
                                    nextSegment=n_seg_idx,
                                    nextBeacon=n_beacon,
                                    message=f"信标 {t_beacon} 脱困传送失败，已跳过该子路线继续后续宝箱",
                                )
                            else:
                                ctx.done = True
                                task.hfsm.finish(ctx)
                except Exception as exc:
                    task._emit("start_align", stage="exception", reason=str(exc))
                    if getattr(task.backend, "focus_lost", False):
                        ctx.retry_teleport_on_focus = True
                    task._blackbox("teleport_exception", {"error": str(exc)})
                ctx.escape_done_at = task.clock() + 0.25
                return
            if is_chest:
                # Reached the final subroute of a daily chest run with no further beacons left.
                ctx.done = True
                task.hfsm.finish(ctx)
                return
        ctx.restart_after_landing = bool(to_start and getattr(task, "control_v2", False) and getattr(route, "is_v2", False))
        if ctx.restart_after_landing:
            ctx.begin_restart_round(task.navigator.rounds_completed)
            clear = is_shiny_clear_route(route, getattr(task, "mode", None))
            allowed = ("move", "scan_and_fight", "scan_only") if clear else ("move",)
            if (any(s.action not in allowed for s in segments)
                    or ctx.restart_count_in_round >= (8 if clear else 2)
                    or ctx.verified_restart_count >= (3 if clear else 1)):
                task.control_failure = "restart_unsafe_or_exhausted"
                task._emit("recovery_stopped", reason=task.control_failure,
                           attempts=ctx.restart_count_in_round, verified=ctx.verified_restart_count,
                           message="本轮重试次数已用完或路线动作不支持从起点重跑")
                return
            ctx.restart_count_in_round += 1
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
                if ctx.teleport_ok and not self._is_measured_landing(ctx.expected_anchor) and hasattr(task.locator, "reset"):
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
                ctx.start_aligned = True
                ctx.prepared_segment_key = None
                if self._is_measured_landing(ctx.expected_anchor) and ctx.teleport_pose is not None:
                    # TeleportController already verified 2 post-load landing frames on this beacon.
                    ctx.pose = ctx.teleport_pose
                    ctx.expected_anchor = None
                    ctx.last_fix_wall = task.clock()
                    ctx.locate_timeouts = 0
                    task.frame_gate.bump("teleport", at_seq=ctx.last_seq)
                    task._emit("following", round=task.navigator.rounds_completed + 1, waypoint=task.navigator.index,
                               message="脱困传送落地已确认，继续沿路线移动")
                    return "follow"
                ctx.pose = None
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
        self._relock_reset_done = False
        ctx.lost_started_at = now
        ctx.relock_started_at = None
        ctx.cutscene_waiting = False
        # Do NOT reset task.locator immediately: preserve nearby_confirming / local search
        # for the first 2.5s so brief flying/combat drops reacquire cleanly without full-map latency.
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
        # Combat lunges and flying unstick maneuvers (e.g. bat/butterfly clear routes) can
        # displace the player 25-55 world meters off-line; allow smooth rejoin instead of
        # discarding progress and teleporting all the way back to start.
        if is_shiny_clear:
            hit = progress.rejoin(world, max_cross=60.0, window_before=45.0, window_after=80.0)
            if (
                hit is None
                and progress.current_leg().mode in ("walk", "mount")
                and hasattr(progress, "snap_goal_node")
            ):
                leg_pts = progress.current_leg().points_world
                if leg_pts and min(math.hypot(world[0] - px, world[1] - py) for px, py in leg_pts) <= 180.0:
                    progress.snap_goal_node(world, now=now)
                    leg_now = progress.current_leg()
                    task.navigator.index = min(
                        len(task.route.waypoints) - 1,
                        leg_now.start_waypoint_index + progress.goal_node_index,
                    )
                    task._emit(
                        "route_rejoin",
                        fromS=before,
                        toS=progress.s,
                        edge=progress.global_edge,
                        goalSnap=True,
                    )
                    return True
        else:
            hit = progress.rejoin(world, max_cross=8.0, window_before=8.0, window_after=18.0)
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
            if (
                hasattr(task, "_try_dismiss_daily_popup")
                and now - ctx.lost_started_at >= 0.6
                and task._try_dismiss_daily_popup(ctx, initial_image=getattr(frame, "image", None))
            ):
                return None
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
            if (
                hasattr(task, "_try_dismiss_daily_popup")
                and now - ctx.lost_started_at >= 0.8
                and task._try_dismiss_daily_popup(ctx, initial_image=getattr(frame, "image", None))
            ):
                return None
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
        elapsed_relock = now - ctx.relock_started_at
        if not getattr(self, "_relock_reset_done", False) and elapsed_relock >= 2.2:
            self._relock_reset_done = True
            if hasattr(task.locator, "reset"):
                try:
                    task.locator.reset()
                except Exception:
                    pass
        base_timeout = float(task.nav_cfg["locator"].get("relock_timeout_sec", 3.0))
        is_shiny_clear = any(s.action in ("scan_and_fight", "scan_only") for s in task.route.segments)
        effective_timeout = max(base_timeout, 8.0) if is_shiny_clear else base_timeout
        if elapsed_relock >= effective_timeout:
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
