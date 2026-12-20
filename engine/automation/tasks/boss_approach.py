"""Boss approach sub-flow: map tracking teleport, route following and distance-marker steering."""

from __future__ import annotations

from typing import Any, Callable

from ..core.config_schema import get_path
from ..core.navigator import Navigator, Pose, load_route
from ..perception.nav_vision import DistanceMarker
from .boss_context import BossContext


class BossApproachController:
    """Delegates keys/capture/events to the owning AutoBossTask and drives the approach state."""

    def __init__(self, task: Any):
        self.task = task
        self._last_emit = float("-inf")

    def __getattr__(self, name: str) -> Any:
        return getattr(self.task, name)

    def enter(self, ctx: BossContext) -> None:
        self._release_keys()
        now = self.clock()
        ctx.approach_started = now
        ctx.marker_missing_since = None
        ctx.approach_nav = None
        ctx.approach_route = None
        ctx.route_aligned = False
        ctx.route_arrived = False
        ctx.route_prepared_key = None
        ctx.route_altitude_done = set()
        ctx.engage_ready = False
        route_id = get_path(self.boss_cfg, f"approach_routes.{self._current(ctx)['name']}")
        if route_id:
            try:
                route = load_route(route_id, self.routes_path)
                nav = Navigator(self.nav_cfg, clock=self.clock, control_v2=bool(getattr(self.task, "control_v2", False)))
                nav.set_route(route)
                ctx.approach_nav = nav
                ctx.approach_route = route
            except Exception:
                ctx.approach_nav = None
                ctx.approach_route = None
        self._emit("approaching", boss=self._current(ctx)["name"], round=self._current(ctx)["round"], queueIndex=ctx.step_index,
                   channel="segments" if ctx.approach_route is not None else "tracking")
        # Dual channel: configured segment approach route takes priority; otherwise fall back to ROUND-001 M-map OCR teleport.
        if ctx.approach_route is None and self.boss_teleport is not None and not ctx.boss_teleport_attempted:
            ctx.boss_teleport_attempted = True
            boss_name = self._current(ctx)["name"]
            ok = False
            reason = ""
            try:
                outcome = self.boss_teleport(boss_name)
                if hasattr(outcome, "ok"):
                    ok = bool(getattr(outcome, "ok"))
                    reason = str(getattr(outcome, "reason", "") or "")
                else:
                    ok = bool(outcome)
            except Exception as exc:  # teleport failure must not break the HFSM loop
                reason = f"exception:{exc}"
            ctx.boss_teleport_reason = reason or ("ok" if ok else "failed")
            self._emit("boss_teleport", boss=boss_name, round=self._current(ctx)["round"], ok=ok, reason=ctx.boss_teleport_reason)
            if ok:
                # Map teleport finished loading: reset marker waiting window and approach by distance marker.
                ctx.marker_missing_since = None
                ctx.approach_started = self.clock()

    def _engage(self, ctx: BossContext) -> bool:
        """Dismount with cross-check, middle-click lock, then light attack to start combat."""
        if ctx.engage_ready:
            return True
        self._release_keys()
        engage_cfg = self.boss_cfg.get("engage", {})
        controller = getattr(self.task, "mount_controller", None)
        if controller is not None:
            try:
                result = controller.ensure_mode("walk")
            except Exception as exc:
                result = None
                self._emit("boss_engage", stage="dismount", ok=False, reason=str(exc))
            if result is not None:
                ok = bool(getattr(result, "ok", result is True))
                reason = str(getattr(result, "reason", "") or "")
                self._emit("boss_engage", stage="dismount", ok=ok, reason=reason, mountState=str(getattr(result, "state", "")))
                if not ok and (reason.startswith("emergency") or reason.startswith("interrupted")):
                    return False
        lock_key = str(engage_cfg.get("lock_key", "middle"))
        hold = float(engage_cfg.get("lock_click_hold_sec", 0.04))
        try:
            self.backend.click(lock_key, hold=hold)
            self._click("left", hold=0.05)
        except Exception:
            self.backend.keyguard.release_all()
        ctx.engage_ready = True
        self._emit("boss_engage", stage="lock", ok=True, key=lock_key)
        return True

    def approach_via_route(self, ctx: BossContext, frame: Any, now: float) -> bool:
        nav, route = ctx.approach_nav, ctx.approach_route
        if nav is None or route is None:
            return False
        if route.is_v2 and route.start_teleport_id and not ctx.route_aligned:
            ctx.route_aligned = True
            handler = getattr(self.task, "start_teleport_handler", None)
            if handler is not None:
                self._release_keys()
                try:
                    outcome = handler(ctx.pose)
                    ok = bool(getattr(outcome, "ok", outcome is True))
                    reason = str(getattr(outcome, "reason", "") or "")
                except Exception as exc:
                    ok, reason = False, str(exc)
                self._emit("boss_route_start", anchor=route.start_teleport_id, ok=ok, reason=reason)
                if ok:
                    ctx.pose = None
                    nav.index = 0
                    nav.pid.reset()
                    nav.stuck_detector.reset()
                return True
        if self.locator is None:
            return False
        fix = self.locator.locate(frame.image, ts=frame.ts)
        if fix is not None:
            ctx.pose = Pose(float(fix.x), float(fix.y), fix.heading, now)
        if ctx.pose is None:
            return True
        index = min(nav.index, len(route.waypoints) - 1)
        segment = route.segment_for_waypoint(index)
        key = (segment.index,)
        if ctx.route_prepared_key != key:
            controller = getattr(self.task, "mount_controller", None)
            if controller is not None:
                try:
                    result = controller.ensure_mode(segment.mode)
                    ok = bool(getattr(result, "ok", result is True))
                    reason = str(getattr(result, "reason", "") or "")
                except Exception as exc:
                    ok, reason = False, str(exc)
                self._emit("boss_route_mode", mode=segment.mode, segment=segment.index, ok=ok, reason=reason)
                if not ok and (reason.startswith("emergency") or reason.startswith("interrupted")):
                    return True
            ctx.route_prepared_key = key
        if route.is_v2:
            offsets = route.segment_offsets()
            pos = route.segment_index_for_waypoint(index)
            seg_start, seg_end = offsets[pos]
            end_wp = route.waypoints[seg_end]
            arrival = max(float(self.nav_cfg["follow"]["arrival_radius"]), float(self.nav_cfg["follow"]["waypoint_accept_radius"]))
            if segment.altitude_events:
                local = max(0, index - seg_start)
                for ev_index, event in enumerate(segment.altitude_events):
                    akey = (segment.index, ev_index)
                    if akey in ctx.route_altitude_done:
                        continue
                    near = ((ctx.pose.x - event.x) ** 2 + (ctx.pose.y - event.y) ** 2) ** 0.5 <= 70.0
                    if near or (event.at_waypoint is not None and local >= int(event.at_waypoint)):
                        ctx.route_altitude_done.add(akey)
                        mc = self.nav_cfg.get("mount", {})
                        up = event.kind in ("takeoff", "climb")
                        kname = str(mc.get("ascend_key", "SPACE")) if up else str(mc.get("descend_key", "CTRL"))
                        hold = float(mc.get("ascend_hold_sec", 0.55)) if up else float(mc.get("descend_hold_sec", 0.55))
                        self._tap(kname, hold=hold)
            if ((ctx.pose.x - end_wp.x) ** 2 + (ctx.pose.y - end_wp.y) ** 2) ** 0.5 <= arrival:
                if seg_end < len(route.waypoints) - 1 and segment.action != "boss_engage":
                    nav.index = seg_end + 1
                    nav.reset_progress(ctx.pose, now)
                    ctx.route_prepared_key = None
                    return True
                ctx.route_arrived = True
                ctx.approach_nav = None
                ctx.approach_route = None
                self._release_keys()
                self._emit("boss_route_arrived", segment=segment.index, action=segment.action, round=self._current(ctx)["round"])
                return False
        cmd = nav.update(ctx.pose, frame.image, now)
        if cmd.finished:
            ctx.approach_nav = None
            ctx.approach_route = None
            ctx.route_arrived = True
            self._release_keys()
            self._emit("boss_route_arrived", segment=segment.index, action=segment.action, round=self._current(ctx)["round"])
            return False
        if cmd.escape == "jump":
            self._tap(self.nav_cfg["stuck"]["jump_key"], hold=float(self.nav_cfg["stuck"]["jump_hold_sec"]))
            nav.reset_progress(ctx.pose, now)
        elif cmd.escape in ("strafe_left", "strafe_right"):
            key = self.nav_cfg["stuck"]["strafe_keys"][0 if cmd.escape == "strafe_left" else -1]
            self._tap(key, hold=float(self.nav_cfg["stuck"]["strafe_hold_sec"]))
            nav.reset_progress(ctx.pose, now)
        elif cmd.escape == "teleport":
            ctx.approach_nav = None
            ctx.approach_route = None
            self._release_keys()
            return False
        else:
            self._set_held(bool(cmd.forward), bool(cmd.forward and cmd.sprint))
            if cmd.yaw_delta:
                try:
                    self.backend.move_rel(cmd.yaw_delta, 0)
                except Exception:
                    self.backend.keyguard.release_all()
        return True

    def read_marker(self, frame: Any, now: float) -> DistanceMarker | None:
        if self.marker_provider is not None:
            return self.marker_provider(frame, now)
        if self.ocr is None:
            return None
        try:
            return self.marker_reader.read(frame.image, self.ocr)
        except Exception:
            return None

    def tick(self, ctx: BossContext) -> str | None:
        interrupts = getattr(self.task, "interrupts", None)
        if interrupts is not None and interrupts.triggering_now() is not None:
            self._release_keys(force_all=True)
            return None
        frame = self._latest_frame(ctx)
        if frame is None:
            return None
        now = self.clock()
        snap = self.hud.detect(frame.image, ts=now)
        if snap.loading:
            self._release_keys()
            return None
        if snap.death:
            return "revive"
        if snap.boss.get("present"):
            if not self._engage(ctx):
                return None
            return "combat"
        if self.approach_via_route(ctx, frame, now):
            return None
        if ctx.route_arrived:
            if not self._engage(ctx):
                return None
            if ctx.marker_missing_since is None:
                ctx.marker_missing_since = now
        marker = self.read_marker(frame, now)
        cfg = self.boss_cfg
        if marker is not None:
            ctx.marker_missing_since = None
            dx = float(marker.norm_x) - 0.5
            yaw = 0
            if abs(dx) > 0.02:
                yaw = int(max(-float(cfg.get("approach_max_mouse_delta", 220)),
                              min(float(cfg.get("approach_max_mouse_delta", 220)), round(dx * float(cfg.get("approach_yaw_gain", 420.0))))))
                try:
                    self.backend.move_rel(yaw, 0)
                except Exception:
                    self.backend.keyguard.release_all()
            forward = abs(dx) <= float(cfg.get("approach_forward_x_band", 0.30))
            sprint = forward and marker.meters > float(cfg.get("approach_sprint_beyond", 60))
            self._set_held(forward, sprint)
            if now - self._last_emit >= 0.5:
                self._last_emit = now
                self._emit("approaching", boss=self._current(ctx)["name"], round=self._current(ctx)["round"],
                           meters=marker.meters, markerX=round(marker.norm_x, 3), queueIndex=ctx.step_index)
            return None
        self._release_keys()
        if ctx.marker_missing_since is None:
            ctx.marker_missing_since = now
        lost_for = now - ctx.marker_missing_since
        if lost_for >= float(cfg.get("marker_lost_timeout_sec", 4.0)):
            ctx.approach_retries += 1
            if ctx.approach_retries <= int(cfg.get("approach_retries", 1)):
                ctx.approach_started = now
                ctx.marker_missing_since = None
                self._emit("approaching", message="重新寻找目标", boss=self._current(ctx)["name"], queueIndex=ctx.step_index)
                return None
            self._emit("approaching", message="未能接近目标，转到下一条", boss=self._current(ctx)["name"], queueIndex=ctx.step_index)
            return "queue_next"
        return None

    def timeout(self, ctx: BossContext) -> str:
        self._release_keys(force_all=True)
        ctx.approach_retries += 1
        if ctx.approach_retries <= int(self.boss_cfg.get("approach_retries", 1)):
            return "approach"
        return "queue_next"

