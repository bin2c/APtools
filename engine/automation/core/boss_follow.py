"""Formal Boss follow/approach loops (shared by ROUND-005 queue runtime).

Split from boss_runtime to keep each module <= 500 lines.  All motion decisions
validate the real frame metadata (source/seq/timestamp/age) before touching the
lease, progress or altitude clock, and always release held inputs on exit.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from .anchor_catalog import default_anchor_catalog
from .boss_io import held_apply, release_held, wait_for_focus
from .contracts import map_transform
from .flight_control import FlightController
from .flight_safety import FlightClearanceGuard, filter_flight_camera, upcoming_curve_deg
from .frame_guard import DEFAULT_MAX_AGE_SEC, validate_frame
from .route_progress import RouteProgress
from .scene_verify import build_scene_verifier
from .steering import SteeringController
from .teleport_v2 import TeleportController
from ..perception.combat_hud import CombatHud
from ..perception.heading import HeadingEstimator, detect_camera_fan
from ..perception.nav_vision import DistanceMarkerReader
from ..perception.popup_guard import try_dismiss_popup_on_bus


def _fix_quality(fix: Any) -> float | None:
    """Read LocatorFix.confidence strictly; never fall back to a missing attribute."""
    value = getattr(fix, "confidence", None)
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return max(0.0, min(1.0, value))


def camera_evidence(frame: Any, locator: Any) -> tuple[float | None, float, bool]:
    """Measure the minimap camera fan from the same fresh frame (optional)."""
    tracker = getattr(locator, "tracker", None)
    image = getattr(frame, "image", None)
    if image is None or tracker is None or not hasattr(tracker, "minimap"):
        return None, 0.0, False
    try:
        crop = tracker.minimap(image, getattr(locator, "circle", None))
        return detect_camera_fan(crop)
    except Exception:
        return None, 0.0, False


def _is_loading(image: Any, nav_cfg: dict, hud: Any = None) -> bool:
    detector = hud or CombatHud()
    return detector.is_loading_or_transition(image)


def _nearby_climb(progress, world):
    """Only advance the next recorded short moving lift, never a scene barrier."""
    if progress.pending_event or progress.current_leg().mode != "fly":
        return None
    actions = progress.pending_actions_for_current_leg()
    if not actions:
        return None
    a = actions[0]
    if (a.kind != "climb" or a.direction != "up" or a.mode != "move"
            or a.verify != "timer" or a.duration > .6):
        return None
    leg = progress.current_leg()
    local = a.sample_start - leg.start_waypoint_index
    gap = progress.leg_start_s[progress.leg_pos] + a.arc_s - progress.s
    if (0 <= local < len(leg.points_world) and 0 <= gap <= 2.0
            and math.dist(world, leg.points_world[local]) <= 2.5):
        return a.action_id
    return None


def follow_plan(*, plan: Any, target: Any, bus: Any, backend: Any, locator: Any, mount: Any,
                session: Any, teleport: TeleportController, stop_event: Any, clock: Callable[[], float],
                sleep: Callable[[float], None], report: Callable[[str, dict], None],
                on_event: Callable[[str, dict], None] | None, task_cfg: dict, nav_cfg: dict) -> tuple[bool, str]:
    region = plan.region
    tf = map_transform(region)
    anchor_choice = target.anchor_id or target.name
    round_cfg = nav_cfg.get("round005", {}) if isinstance(nav_cfg, dict) else {}
    max_age = float(round_cfg.get("frame_max_age_sec", DEFAULT_MAX_AGE_SEC))
    held: set[str] = set()
    flight: FlightController | None = None
    try:
        if target.calibration == "pending_two_point":
            report("正在校验两点接近方案（非完整蝶族清图）", {"calibration": "pending_two_point", "target": target.name})
        verify_daily_count = bool(task_cfg.get("boss", {}).get("verify_daily_count", False)) if isinstance(task_cfg, dict) else False
        report(f"准备前往起始信标 {anchor_choice}", {"target": target.name, "branch": "preset" if target.preset_key else "challenge"})
        outcome = teleport.teleport(
            region,
            choice=anchor_choice,
            default_id=anchor_choice,
            boss_name=target.name if verify_daily_count else None,
        )
        if outcome.ok and getattr(outcome, "reason", "") == "daily_limit_reached":
            return True, outcome.reason
        if not outcome.ok:
            report(f"起点传送未完成：{outcome.reason}", {"reason": outcome.reason, "stage": outcome.stage,
                                                        "nextStep": "已停止移动，请检查信标与地图状态"})
            return False, outcome.reason
        anchor = default_anchor_catalog().lookup(region, anchor_choice) or default_anchor_catalog().lookup(region, target.name)
        if anchor is None:
            return False, "beacon_missing"
        if locator is None:
            return False, "locator_unavailable"
        report("已确认起点，正在沿路线移动", {"target": target.name, "anchor": anchor.name, "spawn": list(anchor.spawn_xy)})
        progress = RouteProgress(plan, progress_epsilon=float(round_cfg.get("progress_epsilon", 0.55)),
                                 stall_sec=float(round_cfg.get("no_progress_sec", 6.0)))
        steering = SteeringController(round_cfg.get("steering", {}))
        heading_est = HeadingEstimator(region)
        def flight_event(event, fields):
            if on_event:
                on_event(event, fields)
            if event == "altitude_start" and fields.get("mode") == "hover":
                report(f"按路线原地升降 {fields['duration']:.1f} 秒", {"action": fields["action_id"]})
            if event == "altitude_done" and fields.get("evidence") == "timed_climb_near_route":
                if str(fields.get("reason", "")).startswith("scene_mismatch_fallback:"):
                    report("爬升计时完成，画面视角与参考图有偏差，按校准路线继续前往目标", {"heightVerified": False, "reason": fields.get("reason")})
                else:
                    report("爬升计时完成，画面未核实高度，当前位置靠近路线，继续跟随", {"heightVerified": False})

        flight = FlightController(plan, backend=backend, clock=clock, lap=progress.lap, preset_recheck=True,
                                  accept_timed_preset_mismatch=True,
                                  config=round_cfg, scene_verifier=build_scene_verifier(nav_cfg),
                                  horizontal_release=lambda: release_held(backend, held, ("W", "SHIFT", "S", "A", "D")),
                                  on_event=flight_event)
        # Landing pose must be measured on a fresh frame, never copied from the expected spawn.
        pose = None
        last_seq = int(bus.last_seq)
        wait_deadline = clock() + 8.0
        while clock() < wait_deadline and not stop_event.is_set() and not session.cancelled:
            paused_sec = wait_for_focus(backend, stop_event=stop_event, session=session, clock=clock, sleep=sleep)
            if paused_sec > 0.0:
                wait_deadline += paused_sec
                continue
            frame = bus.wait_next(last_seq, 0.1)
            if frame is None:
                continue
            last_seq = max(last_seq, int(getattr(frame, "seq", last_seq)))
            ok, _why = validate_frame(frame, clock(), max_age_sec=max_age)
            if not ok:
                continue
            fix = locator.locate(frame.image, ts=frame.ts)
            if fix is None or not validate_frame(frame, clock(), max_age_sec=max_age)[0]:
                continue
            quality = _fix_quality(fix)
            if quality is None or str(fix.region) != region:
                continue
            session.touch()
            wx, wz = tf.canvas_to_world(float(fix.x), float(fix.y))
            if math.hypot(wx - anchor.spawn_xy[0], wz - anchor.spawn_xy[1]) <= 3.0:
                pose = (wx, wz, float(fix.heading) if fix.heading is not None else None, quality)
                break
        if pose is None:
            return False, "landing_timeout"
        progress.update(pose[:2], clock(), requested_motion=False, frame_seq=None)
        last_forward = False
        speed = 0.0
        last_world = pose[:2]
        last_t = clock()
        lost_since: float | None = None
        hovering = False
        for leg_pos, leg in enumerate(plan.ordered_legs):
            if stop_event.is_set() or session.cancelled:
                return False, "stopped"
            try:
                mode_result = mount.ensure_mode(leg.mode)
                ok = bool(getattr(mode_result, "ok", mode_result is True))
                reason = str(getattr(mode_result, "reason", "") or "")
                state = str(getattr(mode_result, "state", "") or "")
                label = {"fly":"飞行", "walk":"步行", "mount":"骑乘"}.get(leg.mode, leg.mode)
                report(("已确认" if ok else "未确认") + label, {"mode": leg.mode, "segment": leg.index, "ok": ok,
                                                              "reason": reason, "state": state})
                if not ok:
                    return False, ("dismount_not_confirmed" if leg.mode == "walk" else "mount_not_confirmed")
            except Exception:
                return False, "mount_failed"
            last_seq = max(last_seq, int(bus.last_seq))
            progress.set_global_edge(leg.start_waypoint_index)
            progress.pending_event = None
            progress._progress_at = clock()
            progress.stalled_sec = 0.0
            steering.reset(keep_gain=True, reason="leg_start")
            heading_est.reset("leg_start")
            last_forward = False
            leg_deadline = clock() + max(30.0, float(leg.timeout_sec) + 10.0)
            rejoin_attempts = 0
            last_trace = last_good_frame = -math.inf
            drive_since = None
            assisted_at = -math.inf
            steering_retries = 0
            camera_suppress_until = -math.inf
            clearance = FlightClearanceGuard()
            last_popup_check = -math.inf
            while clock() < leg_deadline and not stop_event.is_set() and not session.cancelled:
                paused_sec = wait_for_focus(
                    backend,
                    stop_event=stop_event,
                    session=session,
                    clock=clock,
                    sleep=sleep,
                    release_fn=lambda: (release_held(backend, held), flight.pause("focus_lost")),
                    on_pause=lambda: report("游戏窗口失焦，跑向目标已自动暂停，切回窗口后将无缝继续", {"focusLost": True}),
                    on_resume=lambda dt: report(f"游戏窗口已切回前台，恢复接近目标（暂停 {dt:.1f}s）", {"focusResumed": True}),
                )
                if paused_sec > 0.0:
                    leg_deadline += paused_sec
                    last_t += paused_sec
                    if getattr(progress, "_progress_at", None) is not None:
                        progress._progress_at += paused_sec
                    if lost_since is not None:
                        lost_since += paused_sec
                    if drive_since is not None:
                        drive_since += paused_sec
                    clearance.shift_time(paused_sec)
                    continue
                frame = bus.wait_next(last_seq, 0.06)
                if frame is None:
                    # A 60ms poll timeout is shorter than a frame on a busy client.
                    # Never renew the lease or issue input without a new observation.
                    if (clock() - last_good_frame < min(.16, max_age) and not session.paused
                            and not session.cancelled and not stop_event.is_set()):
                        continue
                    drive_since = None
                    release_held(backend, held)
                    flight.pause("stale_frame")
                    continue
                last_seq = max(last_seq, int(getattr(frame, "seq", last_seq)))
                ok, _why = validate_frame(frame, clock(), max_age_sec=max_age)
                if not ok:
                    # Late frames never renew the lease or advance altitude timers.
                    release_held(backend, held)
                    flight.pause("stale_frame")
                    continue
                if stop_event.is_set() or session.cancelled:
                    return False, "stopped"
                if _is_loading(frame.image, nav_cfg, getattr(bus, "hud", None)):
                    release_held(backend, held, ("W", "SHIFT", "S", "A", "D"))
                    flight.pause("loading")
                    backend.emergency_stop()
                    continue
                fix = locator.locate(frame.image, ts=frame.ts)
                now = clock()
                ok, _why = validate_frame(frame, now, max_age_sec=max_age)
                if not ok:
                    release_held(backend, held)
                    flight.pause("stale_frame")
                    continue
                quality = _fix_quality(fix) if fix is not None else None
                if fix is None or str(fix.region) != region or quality is None:
                    release_held(backend, held, ("W", "SHIFT", "S", "A", "D", "SPACE"))
                    flight.pause("locator_lost")
                    if lost_since is None:
                        lost_since = now
                        steering.reset(keep_gain=True, reason="locator_lost")
                        heading_est.reset("locator_lost")
                    if now - lost_since >= 0.9 and now - last_popup_check >= 1.5:
                        last_popup_check = now
                        pop = try_dismiss_popup_on_bus(
                            bus=bus, backend=backend, clock=clock, sleep=sleep,
                            stop_check=lambda: bool(stop_event.is_set() or session.cancelled),
                            report=report,
                            release_fn=lambda: (release_held(backend, held), flight.pause("daily_popup")),
                            initial_image=frame.image,
                        )
                        if pop.dismissed:
                            leg_deadline += pop.elapsed_sec
                            last_t += pop.elapsed_sec
                            if getattr(progress, "_progress_at", None) is not None:
                                progress._progress_at += pop.elapsed_sec
                            clearance.shift_time(pop.elapsed_sec)
                            lost_since = None
                            last_seq = max(last_seq, int(getattr(bus, "last_seq", last_seq)))
                            continue
                    if now - lost_since >= float(nav_cfg.get("locator", {}).get("lock_loss_timeout_sec", 3.0)):
                        return False, "locator_lost"
                    continue
                lost_since = None
                session.touch()
                world = tf.canvas_to_world(float(fix.x), float(fix.y))
                dt = max(1e-3, now - last_t)
                inst = math.hypot(world[0] - last_world[0], world[1] - last_world[1]) / dt
                if inst < 60.0:
                    speed = 0.5 * speed + 0.5 * inst
                last_world, last_t = world, now
                progress.update(world, now, requested_motion=True, active=True, frame_seq=frame.seq)
                if (drive_since is not None and now - drive_since >= 1.5
                        and progress.stalled_sec >= 1.5 and progress.s - assisted_at >= .55
                        and "W" in held and not session.paused and not session.cancelled
                        and not stop_event.is_set()):
                    climb = _nearby_climb(progress, world)
                    if climb:
                        progress.pending_event = climb
                        assisted_at = progress.s
                        report("前方受阻，提前执行相邻的录制爬升", {"action": climb, "s": progress.s})
                flight.tick(now, frame, progress, active=True, seq=frame.seq)
                if flight.failures():
                    failed = flight.failures()[-1]
                    return False, ("height_unverified" if failed.status == "insufficient_evidence"
                                   else "height_action_failed")
                # Universal OK-AP style 2-stage flight obstacle clearance before giving up with no_progress.
                if leg.mode == "fly" and not session.paused and not stop_event.is_set() and not session.cancelled:
                    busy_vert = (progress.pending_event is not None) or (flight._active is not None)
                    maneuver = clearance.observe(
                        now=now,
                        edge=progress.local_edge,
                        stalled_sec=progress.stalled_sec,
                        speed=speed,
                        cross_track=progress.cross_track,
                        driving_forward=last_forward,
                        busy_vertical=busy_vert,
                    )
                    if maneuver is not None:
                        stage_name, mkeys = maneuver
                        if stage_name == "cliff_backoff_reverse" and progress.stalled_sec >= 3.2:
                            progress._progress_at = now
                            progress.stalled_sec = 0.0
                            report("前方遇岩壁/障碍，正在后退拉高越障", {"edge": progress.local_edge, "stage": stage_name})
                        elif stage_name == "obstacle_lift" and progress.stalled_sec >= 1.2:
                            report("飞行受阻，正在短按拉高越过障碍", {"edge": progress.local_edge, "stage": stage_name})
                        held_apply(backend, held, "SHIFT", False)
                        held_apply(backend, held, "W", "W" in mkeys)
                        held_apply(backend, held, "S", "S" in mkeys)
                        held_apply(backend, held, "SPACE", "SPACE" in mkeys)
                        last_good_frame = frame.ts
                        continue
                    elif "SPACE" in held and flight._held_key != "SPACE":
                        held_apply(backend, held, "SPACE", False)
                if progress.stalled():
                    release_held(backend, held)
                    flight.pause("no_progress")
                    clearance.reset()
                    steering.reset(keep_gain=True, reason="no_progress")
                    heading_est.reset("no_progress")
                    report("路线推进受阻，核对当前位置和方向", {"segment": leg.index, "edge": progress.local_edge,
                           "s": progress.s, "cross": progress.cross_track, "point": world, "attempt": rejoin_attempts})
                    drive_since = None
                    rejoin_cross = 5.0 if leg.mode == "fly" else 2.5
                    rejoin_after = 12.0 if leg.mode == "fly" else 8.0
                    if rejoin_attempts >= 2 or progress.rejoin(world, max_cross=rejoin_cross, window_before=0.0, window_after=rejoin_after,
                                                                 allow_leg_change=False) is None:
                        return False, "no_progress"
                    rejoin_attempts += 1
                    progress._progress_at = now
                    progress.stalled_sec = 0.0
                    continue
                pending = progress.pending_event is not None and not flight.moving_lift
                if pending:
                    if not hovering:
                        steering.reset(keep_gain=True, reason="hover")
                        heading_est.reset("hover")
                    hovering = True
                    release_held(backend, held)
                    continue
                hovering = False
                lookahead = max(3.2, min(8.5, speed * (1.0 if leg.mode == "fly" else 0.78)))
                if lookahead <= 3.21:
                    lookahead = float(round_cfg.get("lookahead_world", 4.2))
                cross_limit = max(4.0, 0.65 * lookahead)
                if progress.cross_track > cross_limit:
                    over = progress.cross_track - cross_limit
                    lookahead *= max(0.25, 1.0 - 0.75 * (over / max(1.0, 2.0 * cross_limit)))
                target_world = progress.lookahead_world(lookahead)
                target_canvas = progress.project_to_canvas(target_world)
                pose_canvas = progress.project_to_canvas(world)
                bearing = math.degrees(math.atan2(target_canvas[1] - pose_canvas[1],
                                                  target_canvas[0] - pose_canvas[0])) % 360.0
                raw_cam_deg, raw_cam_q, raw_cam_edges = camera_evidence(frame, locator)
                prev_course = getattr(heading_est, "_course", None)
                camera_deg, camera_quality, camera_edges = filter_flight_camera(
                    now=now,
                    suppress_until=camera_suppress_until,
                    camera_deg=raw_cam_deg,
                    camera_quality=raw_cam_q,
                    camera_edges=raw_cam_edges,
                    body_deg=fix.heading,
                    course_deg=prev_course,
                    speed=speed,
                    mode=leg.mode,
                )
                est = heading_est.update(frame.seq, now, body_deg=fix.heading, camera_deg=camera_deg,
                                         camera_quality=camera_quality, camera_edges_supported=camera_edges,
                                         point_world=world, pose_quality=quality)
                decision = steering.decide(seq=frame.seq, target_deg=bearing, heading_deg=est.heading_deg, now=now,
                                           mode=leg.mode, moving=speed > 0.5, wanted_forward=not pending and not session.paused,
                                           speed=speed, pose_quality=quality, source=est.source)
                if stop_event.is_set() or session.cancelled:
                    return False, "stopped"
                if not validate_frame(frame, clock(), max_age_sec=max_age)[0]:
                    release_held(backend, held)
                    flight.pause("stale_frame")
                    continue
                last_good_frame = frame.ts
                if decision.reason == "steering_calibration_failed" and steering_retries < 4:
                    release_held(backend, held)
                    steering.reset(keep_gain=False, reason="stationary_recalibrate")
                    heading_est.reset("stationary_recalibrate")
                    steering_retries += 1
                    drive_since = None
                    if est.source == "camera" and fix.heading is not None:
                        # Static bright minimap terrain/roads can freeze detect_camera_fan on a false angle
                        # (e.g. 环影猴 edge 69 locked at 8°); temporarily fall back to minimap arrow / course.
                        camera_suppress_until = now + 4.5
                        report(f"小地图视角扇区疑似受地形干扰，改用箭头方向恢复前进（第 {steering_retries}/4 次）",
                               {"edge": progress.local_edge, "cameraSuppressedSec": 4.5})
                    else:
                        report(f"转向没有响应，已松键并重新测量视角（第 {steering_retries}/4 次）", {"edge": progress.local_edge})
                    continue
                if decision.dx:
                    try:
                        backend.move_rel(decision.dx, 0)
                    except Exception:
                        backend.emergency_stop()
                        return False, "input_failed"
                held_apply(backend, held, str(nav_cfg["follow"].get("forward_key", "W")), bool(decision.forward and not session.paused))
                # Avoid sprinting right after teleport before movement confirms true heading,
                # and avoid flight boost when approaching a hover climb, off-track, or landing.
                near_hover = (
                    leg.mode == "fly"
                    and any(
                        a.mode == "hover" and a.action_id not in progress.resolved
                        and 0.0 <= (progress._global_start() + a.arc_s - progress.s) <= 18.0
                        for a in progress.actions_for_leg()
                    )
                )
                near_end = leg.mode == "fly" and progress.leg_remaining_s <= 18.0
                sharp_ahead = (
                    leg.mode == "fly"
                    and (abs(decision.error_deg or 0.0) > 20.0 or upcoming_curve_deg(progress, 15.0) >= 35.0)
                )
                allow_sprint = (
                    (
                        leg.mode == "fly"
                        and not near_hover
                        and not near_end
                        and not sharp_ahead
                        and progress.cross_track <= 2.5
                        and progress.stalled_sec <= 0.3
                    )
                    or (leg.mode != "fly" and progress.s >= 2.5)
                )
                held_apply(backend, held, str(nav_cfg["follow"].get("sprint_key", "SHIFT")), bool(decision.forward and not decision.probe and allow_sprint and not session.paused))
                held_apply(backend, held, "S", bool(decision.brake and not session.paused))
                last_forward = bool(decision.forward and not session.paused)
                if not last_forward:
                    drive_since = None
                elif drive_since is None:
                    drive_since = now
                if speed > 1.0 and last_forward:
                    steering_retries = 0
                if on_event and now - last_trace >= 1.0:
                    last_trace = now
                    on_event("boss_follow", {"route": plan.route_id, "leg": leg.index,
                        "edge": progress.local_edge, "s": round(progress.s, 2),
                        "cross": round(progress.cross_track, 2), "world": world,
                        "heading": est.heading_deg, "source": est.source, "target": bearing,
                        "reason": decision.reason, "forward": last_forward, "yaw": decision.dx,
                        "keys": sorted(held), "stalled": round(progress.stalled_sec, 2),
                        "ageMs": round((clock()-frame.ts)*1000)})

                stopped = not last_forward or speed <= 0.8
                if progress.segment_complete(world, tail_tol=float(round_cfg.get("segment_tail_tol_world", 1.2)),
                                             cross_tol=float(round_cfg.get("segment_cross_tol_world", 1.8)),
                                             stopped=stopped, speed=speed, stop_speed=0.8):
                    release_held(backend, held)
                    flight.release_vertical("leg_complete")
                    report(f"路线分段 {leg.index + 1}/{len(plan.ordered_legs)} 已确认到达", {"segment": leg.index, "mode": leg.mode})
                    break
            else:
                if stop_event.is_set() or session.cancelled:
                    return False, "stopped"
                return False, "leg_timeout"
            if clock() >= leg_deadline:
                return False, "leg_timeout"
            if progress.leg_pos != leg_pos:
                return False, "unexpected_leg_jump"
        release_held(backend, held)
        try:
            walk = mount.ensure_mode("walk")
            if not bool(getattr(walk, "ok", walk is True)):
                return False, "dismount_not_confirmed"
        except Exception:
            return False, "dismount_failed"
        if stop_event.is_set() or session.cancelled:
            return False, "stopped"
        report("已到观察点，核对目标后准备接战", {"target": target.name})
        return True, "ok"
    finally:
        try:
            release_held(backend, held, ("W", "SHIFT", "S", "A", "D", "SPACE"))
        except Exception:
            pass
        if flight is not None:
            try:
                flight.cancel("follow_exit")
            except Exception:
                pass


def approach_tracked(*, target: Any, teleport: TeleportController, bus: Any, backend: Any, ocr: Any,
                      locator: Any, session: Any, stop_event: Any, clock: Callable[[], float],
                      sleep: Callable[[float], None], report: Callable[[str, dict], None],
                      nav_cfg: dict, task_cfg: dict, held: set[str]) -> tuple[bool, str]:
    round_cfg = nav_cfg.get("round005", {}) if isinstance(nav_cfg, dict) else {}
    max_age = float(round_cfg.get("frame_max_age_sec", DEFAULT_MAX_AGE_SEC))
    try:
        return _approach_body(target=target, teleport=teleport, bus=bus, backend=backend, ocr=ocr,
                              locator=locator, session=session, stop_event=stop_event, clock=clock,
                              sleep=sleep, report=report, nav_cfg=nav_cfg, task_cfg=task_cfg, held=held,
                              max_age=max_age)
    finally:
        release_held(backend, held)


def _approach_body(*, target: Any, teleport: TeleportController, bus: Any, backend: Any, ocr: Any,
                   locator: Any, session: Any, stop_event: Any, clock: Callable[[], float],
                   sleep: Callable[[float], None], report: Callable[[str, dict], None],
                   nav_cfg: dict, task_cfg: dict, held: set[str], max_age: float) -> tuple[bool, str]:
    # Imported lazily to avoid a cycle with boss_runtime's named teleport helper.
    from .boss_runtime import track_and_teleport_named
    anchor = (default_anchor_catalog().lookup(target.region, target.anchor_id)
              if target.region and target.anchor_id else None)
    direct = anchor is not None and anchor.category == "mythical_boss"
    verify_daily_count = bool(task_cfg.get("boss", {}).get("verify_daily_count", False)) if isinstance(task_cfg, dict) else False
    if direct:
        report(f"按传送点 ID 前往 {anchor.name}", {"target": target.name, "anchor": anchor.local_id})
        teleport.last_remaining_challenges = None
        teleport.last_daily_limit = None
        outcome = teleport.teleport(
            target.region,
            choice=anchor.local_id,
            boss_name=target.name if verify_daily_count else None,
        )
    else:
        outcome = track_and_teleport_named(
            teleport,
            target.name,
            region_hint=target.region,
            skip_if_zero=verify_daily_count,
        )
    if not outcome.ok:
        report(f"追踪目标未完成：{outcome.reason}", {"reason": outcome.reason, "stage": outcome.stage})
        return False, outcome.reason
    if verify_daily_count and outcome.reason == "daily_limit_reached":
        report("今日剩余挑战次数已为 0，跳过该 Boss", {"target": target.name, "remaining": 0})
        return True, "daily_limit_reached"
    if direct and verify_daily_count and teleport.last_remaining_challenges == 0:
        return True, "daily_limit_reached"
    if direct and locator is None:
        return False, "locator_unavailable"
    if direct:
        report("已核验落地，正在按地图坐标接近目标", {"target": target.name})
    else:
        report("已确认目标追踪入口，正在按距离标记接近", {"target": target.name})
    round_cfg = nav_cfg.get("round005", {})
    transform = map_transform(target.region) if direct else None
    heading_est = HeadingEstimator(target.region) if direct else None
    reader = DistanceMarkerReader(task_cfg.get("boss", {}))
    steering = SteeringController(round_cfg.get("steering", {}))
    hud = CombatHud(clock=clock)
    last_seq = int(bus.last_seq)
    started = clock()
    missing_since: float | None = None
    last_distance: float | None = None
    progress_at = started
    while clock() - started < 70.0 and not stop_event.is_set() and not session.cancelled:
        paused_sec = wait_for_focus(
            backend,
            stop_event=stop_event,
            session=session,
            clock=clock,
            sleep=sleep,
            release_fn=lambda: release_held(backend, held),
            on_pause=lambda: report("游戏窗口失焦，追踪接近已自动暂停，切回窗口后将无缝继续", {"focusLost": True}),
            on_resume=lambda dt: report(f"游戏窗口已切回前台，恢复接近目标（暂停 {dt:.1f}s）", {"focusResumed": True}),
        )
        if paused_sec > 0.0:
            started += paused_sec
            progress_at += paused_sec
            if missing_since is not None:
                missing_since += paused_sec
            continue
        frame = bus.wait_next(last_seq, 0.12)
        if frame is None:
            release_held(backend, held)
            continue
        last_seq = max(last_seq, int(getattr(frame, "seq", last_seq)))
        ok, _why = validate_frame(frame, clock(), max_age_sec=max_age)
        if not ok:
            release_held(backend, held)
            continue
        if hud.is_loading_or_transition(frame.image):
            backend.emergency_stop(); held.clear()
            continue
        snap = hud.detect(frame.image, ts=frame.ts)
        if not direct and snap.boss.get("present"):
            release_held(backend, held)
            report("已看到目标血条，交给目标身份复核", {"target": target.name})
            return True, "ok"
        marker = reader.read(frame.image, ocr) if not direct and ocr is not None else None
        fix = locator.locate(frame.image, ts=frame.ts) if direct else None
        now = clock()
        ok, _why = validate_frame(frame, now, max_age_sec=max_age)
        if not ok:
            release_held(backend, held)
            continue
        quality = _fix_quality(fix) if fix is not None else None
        if direct and quality is not None:
            world = transform.canvas_to_world(float(fix.x), float(fix.y))
            distance = math.dist(world, anchor.icon_xy)
            if distance <= 5.0:
                release_held(backend, held)
                return True, "ok"
            goal_x, goal_y = transform.world_to_canvas(*anchor.icon_xy)
            camera_deg, camera_quality, camera_edges = camera_evidence(frame, locator)
            estimate = heading_est.update(frame.seq, now, body_deg=fix.heading, camera_deg=camera_deg,
                                          camera_quality=camera_quality, camera_edges_supported=camera_edges,
                                          point_world=world, pose_quality=quality)
            heading = estimate.heading_deg
            if heading is None:
                release_held(backend, held)
                continue
            target_deg = math.degrees(math.atan2(goal_y - fix.y, goal_x - fix.x)) % 360.0
            forward = abs((target_deg - heading + 180.0) % 360.0 - 180.0) < 45.0
            source = "direct_boss_anchor"
        elif marker is not None:
            distance = marker.meters
            heading = 0.0
            target_deg = max(-70.0, min(70.0, (marker.norm_x - 0.5) * 110.0))
            forward = abs(marker.norm_x - 0.5) < 0.30
            source = "distance_marker"
        else:
            release_held(backend, held)
            if missing_since is None:
                missing_since = now
            if now - missing_since >= 1.2:
                pop = try_dismiss_popup_on_bus(
                    bus=bus, backend=backend, clock=clock, sleep=sleep,
                    stop_check=lambda: bool(stop_event.is_set() or session.cancelled),
                    report=report, release_fn=lambda: release_held(backend, held),
                    ocr=ocr, initial_image=frame.image,
                )
                if pop.dismissed:
                    started += pop.elapsed_sec
                    progress_at += pop.elapsed_sec
                    missing_since = None
                    last_seq = max(last_seq, int(getattr(bus, "last_seq", last_seq)))
                    continue
            if now - missing_since >= 4.0:
                report("未能确认目标距离标记，已停止移动", {"reason": "target_marker_missing", "nextStep": "请确认目标仍在追踪范围内"})
                return False, "locator_lost" if direct else "target_marker_missing"
            continue
        missing_since = None
        session.touch()
        if last_distance is None or distance <= last_distance - 1:
            last_distance = distance
            progress_at = now
        if now - progress_at >= 6.0:
            release_held(backend, held)
            report("接近目标时没有有效进展，已松开移动键", {"reason": "no_progress", "nextStep": "请检查障碍或重新追踪"})
            return False, "no_progress"
        decision = steering.decide(seq=frame.seq, target_deg=target_deg, heading_deg=heading, now=now,
                                   mode="walk", moving=True, wanted_forward=forward,
                                   speed=2.0, pose_quality=1.0, source=source)
        if decision.dx:
            backend.move_rel(decision.dx, 0)
        held_apply(backend, held, "W", bool(decision.forward and not session.paused))
        held_apply(backend, held, "SHIFT", bool(decision.forward and distance > 45 and not session.paused))
        if not direct and distance <= 16:
            release_held(backend, held)
            return True, "ok"
    release_held(backend, held)
    return False, "approach_timeout"


def recenter_to_boss_spot(
    *,
    region: str | None,
    spot_world: tuple[float, float] | None,
    bus: Any,
    backend: Any,
    locator: Any,
    session: Any,
    stop_event: Any,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    report: Callable[[str, dict], None],
    nav_cfg: dict,
    max_sec: float = 14.0,
    arrive_tol: float = 3.0,
    max_walk_dist: float = 50.0,
) -> tuple[str, float | None]:
    """Walk back to the Boss observation/spawn coordinate between respawn rounds.

    Prevents combat dodges/lunges/ultimates from drifting the player out of lock-on range
    across multi-round in-place Boss farming. Works universally for all preset & tracked Bosses.
    Returns (status, final_dist_or_none) where status is one of:
    'already_close' | 'recentered' | 'too_far' | 'stalled' | 'timeout' | 'locator_unavailable' | 'stopped'.
    """
    if (
        not region
        or spot_world is None
        or locator is None
        or bus is None
        or not hasattr(locator, "locate")
        or not hasattr(bus, "wait_next")
    ):
        return "locator_unavailable", None
    round_cfg = nav_cfg.get("round005", {}) if isinstance(nav_cfg, dict) else {}
    max_age = float(round_cfg.get("frame_max_age_sec", DEFAULT_MAX_AGE_SEC))
    tf = map_transform(region)
    goal_canvas = tf.world_to_canvas(float(spot_world[0]), float(spot_world[1]))
    heading_est = HeadingEstimator(region)
    steering = SteeringController(round_cfg.get("steering", {}))
    held: set[str] = set()
    _WALK_DIRS = (("W",), ("W", "D"), ("D",), ("S", "D"), ("S",), ("S", "A"), ("A",), ("W", "A"))

    def _read_pose(wait_sec: float = 0.8) -> tuple[Any, Any, tuple[float, float], float] | None:
        deadline = clock() + wait_sec
        last_seq = int(getattr(bus, "last_seq", 0))
        while clock() < deadline and not stop_event.is_set() and not session.cancelled:
            frame = bus.wait_next(last_seq, 0.08)
            if frame is None:
                continue
            last_seq = max(last_seq, int(getattr(frame, "seq", last_seq)))
            ok, _ = validate_frame(frame, clock(), max_age_sec=max_age)
            if not ok:
                continue
            fix = locator.locate(frame.image, ts=frame.ts)
            if fix is None or str(getattr(fix, "region", "")) != region:
                continue
            q = _fix_quality(fix)
            if q is None:
                continue
            world = tf.canvas_to_world(float(fix.x), float(fix.y))
            return frame, fix, world, q
        return None

    try:
        initial = _read_pose(wait_sec=0.8)
        if initial is None:
            return "locator_unavailable", None
        _f0, _fix0, start_world, _q0 = initial
        start_dist = math.hypot(spot_world[0] - start_world[0], spot_world[1] - start_world[1])
        if start_dist <= arrive_tol:
            return "already_close", round(start_dist, 2)
        if start_dist > max_walk_dist:
            report(
                f"战后偏离首领点位过远（{start_dist:.1f}m > {max_walk_dist:.0f}m），下轮将重新传送归位",
                {"recenter": "too_far", "distance": round(start_dist, 2)},
            )
            return "too_far", round(start_dist, 2)

        report(
            f"战后偏移 {start_dist:.1f}m，正在走回首领点位防走歪…",
            {"recenter": "start", "distance": round(start_dist, 2)},
        )
        last_seq = int(getattr(bus, "last_seq", 0))
        started = clock()
        deadline = started + max_sec
        best_dist = start_dist
        progress_at = started
        jumped_once = False
        camera_suppress_until = -math.inf
        last_dist = start_dist
        last_world = start_world
        last_t = started
        speed = 0.0

        while clock() < deadline and not stop_event.is_set() and not session.cancelled:
            paused_sec = wait_for_focus(
                backend,
                stop_event=stop_event,
                session=session,
                clock=clock,
                sleep=sleep,
                release_fn=lambda: release_held(backend, held),
            )
            if paused_sec > 0.0:
                deadline += paused_sec
                progress_at += paused_sec
                last_t += paused_sec
                continue
            frame = bus.wait_next(last_seq, 0.08)
            if frame is None:
                release_held(backend, held)
                continue
            last_seq = max(last_seq, int(getattr(frame, "seq", last_seq)))
            ok, _ = validate_frame(frame, clock(), max_age_sec=max_age)
            if not ok:
                release_held(backend, held)
                continue
            if _is_loading(frame.image, nav_cfg, getattr(bus, "hud", None)):
                release_held(backend, held)
                continue
            fix = locator.locate(frame.image, ts=frame.ts)
            now = clock()
            if fix is None or str(getattr(fix, "region", "")) != region:
                release_held(backend, held)
                continue
            q = _fix_quality(fix)
            if q is None:
                release_held(backend, held)
                continue
            session.touch()
            world = tf.canvas_to_world(float(fix.x), float(fix.y))
            dt = max(1e-3, now - last_t)
            inst = math.hypot(world[0] - last_world[0], world[1] - last_world[1]) / dt
            if inst < 40.0:
                speed = 0.5 * speed + 0.5 * inst
            last_world, last_t = world, now
            dist = math.hypot(spot_world[0] - world[0], spot_world[1] - world[1])
            last_dist = dist
            if dist <= arrive_tol:
                release_held(backend, held)
                report(
                    f"已走回首领点位（{start_dist:.1f}m → {dist:.1f}m），等待刷新",
                    {"recenter": "arrived", "startDist": round(start_dist, 2), "endDist": round(dist, 2)},
                )
                return "recentered", round(dist, 2)
            if dist <= best_dist - 0.6:
                best_dist = dist
                progress_at = now
                jumped_once = False
            stalled_for = now - progress_at
            if stalled_for >= 2.6 and not jumped_once:
                jumped_once = True
                try:
                    backend.tap_key("SPACE", hold=0.08)
                except Exception:
                    pass
            elif stalled_for >= 4.8:
                release_held(backend, held)
                report(
                    f"走回首领点位遇阻（剩余 {dist:.1f}m），原地继续等待刷新",
                    {"recenter": "stalled", "distance": round(dist, 2)},
                )
                return "stalled", round(dist, 2)

            bearing = math.degrees(math.atan2(goal_canvas[1] - fix.y, goal_canvas[0] - fix.x)) % 360.0
            raw_cam_deg, raw_cam_q, raw_cam_edges = camera_evidence(frame, locator)
            cam_deg, cam_q, cam_edges = filter_flight_camera(
                now=now,
                suppress_until=camera_suppress_until,
                camera_deg=raw_cam_deg,
                camera_quality=raw_cam_q,
                camera_edges=raw_cam_edges,
                body_deg=fix.heading,
                course_deg=getattr(heading_est, "_course", None),
                speed=speed,
                mode="walk",
            )
            est = heading_est.update(
                frame.seq, now, body_deg=fix.heading, camera_deg=cam_deg,
                camera_quality=cam_q, camera_edges_supported=cam_edges,
                point_world=world, pose_quality=q,
            )
            decision = steering.decide(
                seq=frame.seq, target_deg=bearing, heading_deg=est.heading_deg, now=now,
                mode="walk", moving=speed > 0.5, wanted_forward=True, speed=speed,
                pose_quality=q, source=est.source,
            )
            if decision.reason == "steering_calibration_failed":
                release_held(backend, held)
                if est.source == "camera" and fix.heading is not None:
                    camera_suppress_until = now + 4.0
                steering.reset(keep_gain=False, reason="recenter_recalibrate")
                heading_est.reset("recenter_recalibrate")
                continue
            if decision.dx:
                try:
                    backend.move_rel(decision.dx, 0)
                except Exception:
                    pass
            # If stationary on foot and camera fan is available, translate smoothly with camera-relative WASD
            if not decision.forward and cam_deg is not None and cam_q >= 0.25:
                rel = (bearing - float(cam_deg) + 180.0) % 360.0 - 180.0
                sector = int(round(rel / 45.0)) % 8
                wanted_keys = set(_WALK_DIRS[sector])
                for k in ("W", "A", "S", "D"):
                    held_apply(backend, held, k, k in wanted_keys and not session.paused)
                held_apply(backend, held, "SHIFT", False)
            else:
                for k in ("A", "S", "D"):
                    held_apply(backend, held, k, False)
                fwd = bool(decision.forward and not session.paused)
                held_apply(backend, held, "W", fwd)
                sprint = bool(fwd and dist > 10.0 and abs(decision.error_deg or 0.0) <= 25.0)
                held_apply(backend, held, "SHIFT", sprint)
        release_held(backend, held)
        if stop_event.is_set() or session.cancelled:
            return "stopped", round(last_dist, 2)
        return "timeout", round(last_dist, 2)
    finally:
        release_held(backend, held, ("W", "A", "S", "D", "SHIFT", "SPACE"))
