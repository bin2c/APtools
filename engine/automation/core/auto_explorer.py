"""Autonomous zero-pitch micro-segment flight explorer and recorder.

Flies a target polyline node-by-node using ONLY horizontal yaw + W + SPACE/CTRL
(strictly zero vertical camera pitch), recording clean Route V2 segments with
exact altitude holds and periodic masked views. Uses RouteRollbackController
when blocked and gently probes low altitude on smooth straight stretches.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Callable

from .contracts import map_transform, wrap_deg
from .rollback import RouteRollbackController
from .boss_io import is_breakpoint_paused, reactivate_backend_window, should_auto_refocus
from .route_recorder import RouteRecorder
from .star_markers import prepare_star_payload
from .steering import SteeringController
from ..perception.heading import HeadingEstimator, camera_from_frame


def split_route_by_beacons(
    region: str,
    points_canvas: list[tuple[float, float]],
    beacons: list[dict[str, Any]],
    *,
    min_seg_world: float = 140.0,
    beacon_snap_world: float = 110.0,
) -> list[tuple[str, str, list[tuple[float, float]]]]:
    """Split a long polyline into short micro-segments starting at nearby teleport beacons.

    Each returned item is (beacon_id, beacon_name, sub_polyline_canvas).
    Teleporting to each beacon resets altitude to ground level so drift never accumulates.
    """
    if len(points_canvas) < 2 or not beacons:
        return [("", "", list(points_canvas))]
    tf = map_transform(region)
    pts_w = [tf.canvas_to_world(float(p[0]), float(p[1])) for p in points_canvas]
    beacon_pts = []
    for idx, b in enumerate(beacons):
        bid = str(b.get("id") or f"tp_{region}_{idx + 1:02d}")
        bname = str(b.get("name") or bid)
        bx = float(b.get("spawnX", b.get("x", 0.0)))
        by = float(b.get("spawnY", b.get("y", 0.0)))
        beacon_pts.append((bid, bname, (bx, by), tf.canvas_to_world(bx, by)))

    def _nearest(pw: tuple[float, float]) -> tuple[float, str, str, tuple[float, float]]:
        best = min(beacon_pts, key=lambda item: math.dist(item[3], pw))
        return math.dist(best[3], pw), best[0], best[1], best[2]

    _, cur_bid, cur_bname, _ = _nearest(pts_w[0])
    used_beacons = {cur_bid}
    out: list[tuple[str, str, list[tuple[float, float]]]] = []
    seg_start = 0
    acc_dist = 0.0

    for i in range(1, len(points_canvas) - 1):
        acc_dist += math.dist(pts_w[i - 1], pts_w[i])
        if acc_dist < min_seg_world:
            continue
        dist_b, bid, bname, b_canvas = _nearest(pts_w[i])
        if dist_b <= beacon_snap_world and bid not in used_beacons:
            out.append((cur_bid, cur_bname, list(points_canvas[seg_start : i + 1])))
            used_beacons.add(bid)
            cur_bid, cur_bname = bid, bname
            # Start next micro-segment from the beacon's actual canvas position.
            seg_start = i
            acc_dist = 0.0
    tail = list(points_canvas[seg_start:])
    if len(tail) >= 2:
        out.append((cur_bid, cur_bname, tail))
    return out or [("", "", list(points_canvas))]


def split_polyline_into_nodes(
    region: str,
    points_canvas: list[tuple[float, float]],
    *,
    max_step_world: float = 45.0,
) -> list[tuple[float, float]]:
    """Subdivide a canvas polyline so consecutive target nodes stay within max_step_world."""
    if len(points_canvas) <= 1:
        return list(points_canvas)
    tf = map_transform(region)
    out: list[tuple[float, float]] = [(float(points_canvas[0][0]), float(points_canvas[0][1]))]
    for a, b in zip(points_canvas, points_canvas[1:]):
        aw = tf.canvas_to_world(float(a[0]), float(a[1]))
        bw = tf.canvas_to_world(float(b[0]), float(b[1]))
        dist = math.hypot(bw[0] - aw[0], bw[1] - aw[1])
        steps = max(1, int(math.ceil(dist / max(5.0, float(max_step_world)))))
        for k in range(1, steps + 1):
            t = k / steps
            wx = aw[0] + (bw[0] - aw[0]) * t
            wy = aw[1] + (bw[1] - aw[1]) * t
            cx, cy = tf.world_to_canvas(wx, wy)
            out.append((round(cx, 2), round(cy, 2)))
    return out


@dataclass
class ExploreResult:
    ok: bool
    nodes_reached: int
    total_nodes: int
    reason: str
    elapsed_sec: float
    segment: dict[str, Any] | None = None
    quality: dict[str, Any] | None = None
    shiny_count: int = 0


class AutoSegmentExplorer:
    """Flies short micro-segments with zero camera pitch and records them via RouteRecorder."""

    def __init__(
        self,
        *,
        region: str,
        hub: Any,
        locator: Any,
        backend: Any,
        recorder: RouteRecorder,
        star_service: Any | None = None,
        egg_marker: Any | None = None,
        db_path: Any | None = None,
        route_id: str = "",
        route_name: str = "",
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        should_stop: Callable[[], bool] | None = None,
        is_takeover_pressed: Callable[[], bool] | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        node_arrive_world: float = 10.0,
        node_timeout_sec: float = 28.0,
        low_probe_interval_world: float = 32.0,
        low_probe_ctrl_sec: float = 0.35,
        max_unplanned_climb_sec: float = 1.65,
        max_skipped_nodes: int = 4,
        mount_vision: Any | None = None,
        poll_human_lift: Callable[[], tuple[bool, bool]] | None = None,
    ):
        self.region = str(region)
        self.tf = map_transform(self.region)
        self.hub = hub
        self.locator = locator
        self.backend = backend
        self.recorder = recorder
        self.star_service = star_service
        self.egg_marker = egg_marker
        self.db_path = db_path
        self.route_id = route_id
        self.route_name = route_name
        self.clock = clock
        self.sleep = sleep
        self.should_stop = should_stop or (lambda: False)
        self.is_takeover_pressed = is_takeover_pressed or (lambda: False)
        self.poll_human_lift = poll_human_lift
        self.on_event = on_event
        self.node_arrive_world = float(node_arrive_world)
        self.node_timeout_sec = float(node_timeout_sec)
        self.low_probe_interval_world = float(low_probe_interval_world)
        self.low_probe_ctrl_sec = float(low_probe_ctrl_sec)
        self.max_unplanned_climb_sec = float(max_unplanned_climb_sec)
        self.max_skipped_nodes = int(max_skipped_nodes)
        self.mount_vision = mount_vision

        self.heading_est = HeadingEstimator(self.region)
        self.steering = SteeringController({})
        self.rollback = RouteRollbackController(min_backtrack=4.0, max_backtrack=9.0)
        self._held: set[str] = set()
        self._last_seq = -1

    def _emit(self, ev: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(ev, fields)
            except Exception:
                pass

    def _set_keys(self, wanted: set[str]) -> None:
        for k in list(self._held - wanted):
            try:
                self.backend.key_up(k)
            except Exception:
                pass
            self._held.discard(k)
        for k in wanted:
            if k not in self._held:
                try:
                    self.backend.key_down(k)
                    self._held.add(k)
                except Exception:
                    pass

    def _release_all(self) -> None:
        self._set_keys(set())
        try:
            self.backend.keyguard.release_all()
        except Exception:
            pass

    def explore_nodes(self, nodes_canvas: list[tuple[float, float]]) -> ExploreResult:
        started = self.clock()
        if len(nodes_canvas) < 2:
            return ExploreResult(False, 0, len(nodes_canvas), "too_few_nodes", 0.0)

        self.recorder.start_segment("fly", "move")
        node_idx = 1  # node 0 is the start beacon
        node_started = started
        last_world: tuple[float, float] | None = None
        last_t: float | None = None
        speed = 0.0
        travel_s = 0.0
        since_low_probe = 0.0
        stalled_since: float | None = None
        climb_until = 0.0
        descend_until = 0.0
        spiral_until = 0.0
        spiral_dir = "A"
        unplanned_climb = 0.0
        altitude_debt_sec = 0.0
        clear_cruise_sec = 0.0
        skipped_nodes = 0
        shiny_count = 0
        last_fix_wall = started
        focus_paused = False
        human_takeover = False
        prev_f8 = False
        last_f8_toggle = -1e9
        reason = "completed"

        nodes_world = [self.tf.canvas_to_world(*pt) for pt in nodes_canvas]

        def _poll_real_lift() -> tuple[bool, bool]:
            if self.poll_human_lift is not None:
                return self.poll_human_lift()
            import sys
            if sys.platform != "win32":
                return False, False
            try:
                import ctypes
                u32 = ctypes.windll.user32
                return bool(u32.GetAsyncKeyState(0x20) & 0x8000), bool(u32.GetAsyncKeyState(0x11) & 0x8000)
            except Exception:
                return False, False

        def _beep_async(freq: int, dur_ms: int, double: bool = False) -> None:
            import sys, threading
            if sys.platform != "win32":
                return
            def _run():
                try:
                    import winsound
                    winsound.Beep(freq, dur_ms)
                    if double:
                        time.sleep(0.06)
                        winsound.Beep(int(freq * 1.25), dur_ms)
                except Exception:
                    pass
            threading.Thread(target=_run, daemon=True).start()

        try:
            while node_idx < len(nodes_canvas):
                if self.should_stop():
                    reason = "emergency_stop"
                    break
                now = self.clock()
                # Rising-edge F8 co-pilot toggle: seamlessly hand off obstacle clearing
                # to the user while continuing to record their real path + SPACE/CTRL!
                f8_now = bool(self.is_takeover_pressed())
                if f8_now and not prev_f8 and (now - last_f8_toggle >= 0.45):
                    last_f8_toggle = now
                    human_takeover = not human_takeover
                    if human_takeover:
                        self._release_all()
                        self.rollback.reset(keep_history=True)
                        _beep_async(880, 140, double=False)
                        self._emit("copilot_takeover", active=True, node=node_idx, message="人工接管中：请手动飞过障碍，录屏持续记录你的脱困轨迹与升降，过完再按 F8 交还 AI")
                    else:
                        # Advance node_idx past any bypassed nodes near/behind current position!
                        if last_world is not None and node_idx < len(nodes_world):
                            window_end = min(len(nodes_world), node_idx + 8)
                            nearest_i = min(range(node_idx, window_end), key=lambda k: math.dist(last_world, nodes_world[k]))
                            if math.dist(last_world, nodes_world[nearest_i]) <= self.node_arrive_world * 1.6 and nearest_i + 1 < len(nodes_world):
                                node_idx = nearest_i + 1
                            else:
                                node_idx = nearest_i
                        node_started = now
                        stalled_since = None
                        unplanned_climb = 0.0
                        altitude_debt_sec = 0.0
                        climb_until = 0.0
                        descend_until = 0.0
                        spiral_until = 0.0
                        skipped_nodes = 0
                        self.steering.reset(keep_gain=True, reason="copilot_resume")
                        self.heading_est.reset("copilot_resume")
                        self.rollback.reset(keep_history=False)
                        _beep_async(1200, 100, double=True)
                        self._emit("copilot_takeover", active=False, node=node_idx, message="已交还 AI 继续自动录制")
                prev_f8 = f8_now

                frame = self.hub.wait_next(self._last_seq, timeout=0.06)
                if frame is None:
                    if now - last_fix_wall > 3.5:
                        self._release_all()
                        reason = "lost_frame"
                        break
                    continue
                self._last_seq = max(self._last_seq, int(getattr(frame, "seq", self._last_seq)))
                now = self.clock()

                fix = self.locator.locate(frame.image, ts=getattr(frame, "ts", now))
                if fix is None or (fix.region and fix.region != self.region):
                    if now - last_fix_wall > 3.5:
                        self._release_all()
                        reason = "lost_lock"
                        break
                    continue
                last_fix_wall = now

                # Feed verified fix into RouteRecorder (never touches vertical mouse).
                self.recorder._live_sample(fix, frame)
                world = self.tf.canvas_to_world(float(fix.x), float(fix.y))

                # If user pressed F8 to take over obstacle clearing: do NOT send any AI input,
                # just keep recording the user's real trajectory and real SPACE/CTRL holds!
                if human_takeover:
                    up_k, down_k = _poll_real_lift()
                    self.recorder._observe_lift(up_k, down_k, frame.image)
                    last_world, last_t = world, now
                    node_started = now
                    continue

                # Egg marker check -> record every detected Kibo egg onto the map!
                if self.egg_marker is not None:
                    try:
                        egg_scores = self.egg_marker.scan_all(frame.image, now)
                        from .egg_fixes import project_eggs
                        points = project_eggs(self.egg_marker,self.locator,frame.image,getattr(frame,"ts",now)) if egg_scores else ()
                        reserved = set()
                        for slot_i, e_score in enumerate(egg_scores, 1):
                            prefix = "egg:" if slot_i == 1 else f"egg:{slot_i}:"
                            ep = prepare_star_payload(
                                {"kind": "egg", "score": float(e_score), "screenCount": len(egg_scores)},
                                pose=(self.region, round(float(fix.x), 1), round(float(fix.y), 1)),
                                route_id=prefix + self.route_id, route_name=self.route_name,
                                egg_reserved=reserved, egg_point=points[slot_i-1] if slot_i<=len(points) else None,
                                db_path=self.db_path,
                            )
                            if not ep.get("duplicate"):
                                self._emit("egg_marker_saved", **ep)
                    except Exception:
                        pass
                # Star / shiny check -> support simultaneous multi-shiny peaks and radar dedup!
                if self.star_service is not None:
                    try:
                        det = self.star_service.scan(frame.image, ts=now, seq=frame.seq, frame_ts=getattr(frame, "ts", now))
                        if det.triggered:
                            peaks = list(getattr(det, "peaks", ()) or ()) or [(det.score or 0.0, det.full_x, det.full_y)]
                            for slot_i, (p_score, px, py) in enumerate(peaks, 1):
                                rid = self.route_id if slot_i == 1 else f"shiny:{slot_i}:{self.route_id}"
                                payload = prepare_star_payload(
                                    {"score": p_score, "x": px, "y": py, "reason": det.reason, "screenCount": len(peaks)},
                                    pose=(self.region, round(float(fix.x), 1), round(float(fix.y), 1)),
                                    route_id=rid, route_name=self.route_name,
                                    db_path=self.db_path, frame=frame.image,
                                )
                                if not payload.get("duplicate"):
                                    shiny_count += 1
                                    self._emit("shiny_evidence_saved", **payload)
                    except Exception:
                        pass

                dt = 0.0 if last_t is None else max(0.0, now - last_t)
                if last_world is not None and dt > 0.01:
                    step_d = math.dist(last_world, world)
                    inst = step_d / dt
                    if inst < 60.0:
                        speed = 0.5 * speed + 0.5 * inst
                        travel_s += step_d
                        since_low_probe += step_d
                last_world, last_t = world, now

                target_w = self.tf.canvas_to_world(*nodes_canvas[node_idx])
                dist_to_node = math.dist(world, target_w)
                if dist_to_node <= self.node_arrive_world:
                    self._emit("node_reached", node=node_idx, total=len(nodes_canvas) - 1, dist=round(dist_to_node, 2))
                    node_idx += 1
                    node_started = now
                    stalled_since = None
                    unplanned_climb = 0.0
                    continue

                if now - node_started > self.node_timeout_sec:
                    skipped_nodes += 1
                    self._emit("node_timeout", node=node_idx, dist=round(dist_to_node, 2), skipped=skipped_nodes)
                    if skipped_nodes <= self.max_skipped_nodes and node_idx + 1 < len(nodes_canvas):
                        node_idx += 1
                        node_started = now
                        stalled_since = None
                        unplanned_climb = 0.0
                        continue
                    reason = f"node_{node_idx}_timeout"
                    break

                # Record free-flight breadcrumbs for safe rollback.
                stalled_sec = 0.0 if stalled_since is None else max(0.0, now - stalled_since)
                self.rollback.record(
                    world, s=travel_s, leg_pos=0, local_edge=node_idx,
                    cross_track=0.0, speed=speed, stalled_sec=stalled_sec, now=now,
                )

                camera_deg, camera_q, camera_edges = camera_from_frame(frame, self.locator)
                heading = self.heading_est.update(
                    frame.seq, now, body_deg=fix.heading, camera_deg=camera_deg,
                    camera_quality=camera_q, camera_edges_supported=camera_edges,
                    point_world=world, pose_quality=float(getattr(fix, "confidence", 1.0) or 1.0),
                )
                heading_deg = heading.heading_deg if heading is not None else fix.heading
                bearing = self.tf.bearing_deg(world, target_w)

                # Stall detection & climb-debt repayment tracking
                if speed < 1.2:
                    stalled_since = stalled_since or now
                    clear_cruise_sec = 0.0
                else:
                    stalled_since = None
                    if speed >= 2.5:
                        clear_cruise_sec += dt
                stalled_sec = 0.0 if stalled_since is None else max(0.0, now - stalled_since)

                # Anti-landing guard: if CTRL pushed the mount onto the ground (not flying),
                # immediately stop descending and give a brief 0.35s SPACE hop back into low hover.
                if self.mount_vision is not None and now < descend_until:
                    try:
                        mstate = self.mount_vision.detect(frame.image)
                        if mstate in ("walk", "ride"):
                            descend_until = 0.0
                            altitude_debt_sec = 0.0
                            climb_until = max(climb_until, now + 0.50)
                            self._emit("low_floor_hop", node=node_idx, state=mstate)
                    except Exception:
                        pass

                wanted_keys: set[str] = set()
                yaw_dx = 0

                handled_stall = False
                if now < spiral_until:
                    # Spiral back-up ascent: S + A/D + horizontal yaw + SPACE
                    # Pulls out from under cliff overhangs/trees while spiraling clear.
                    wanted_keys.update({"S", spiral_dir, "SPACE"})
                    yaw_dx = -20 if spiral_dir == "A" else 20
                    handled_stall = True
                elif self.rollback.active:
                    rb = self.rollback.tick(
                        world, bearing_fn=self.tf.bearing_deg, heading_deg=heading_deg,
                        camera_deg=camera_deg, camera_quality=camera_q, now=now,
                    )
                    if rb.status == "retracing" and rb.keys:
                        wanted_keys.update(rb.keys)
                        handled_stall = True
                    elif rb.status in ("arrived", "aborted"):
                        self._emit(f"explorer_rollback_{rb.status}", node=node_idx, reason=rb.reason)
                        if unplanned_climb + 0.55 <= self.max_unplanned_climb_sec + 1e-6:
                            # Spiral back-up ascent out of the pocket; SPACE is 100% tracked in altitude_debt_sec.
                            spiral_until = now + 0.55
                            unplanned_climb += 0.55
                            altitude_debt_sec += 0.55
                            spiral_dir = "D" if spiral_dir == "A" else "A"
                            self._emit("explorer_spiral_unstick", node=node_idx, side=spiral_dir, dur=0.55)
                            handled_stall = True
                        stalled_since = None
                elif stalled_sec > 1.4:
                    if self.rollback.can_start(leg_pos=0, local_edge=node_idx, now=now):
                        self.rollback.begin(
                            world, leg_pos=0, local_edge=node_idx, current_s=travel_s,
                            camera_deg=camera_deg if (camera_deg is not None and camera_q >= 0.25) else heading_deg,
                            now=now,
                        )
                        self._emit("explorer_rollback_start", node=node_idx)
                        handled_stall = True
                    elif unplanned_climb + 0.55 <= self.max_unplanned_climb_sec + 1e-6 and now >= climb_until:
                        spiral_until = now + 0.55
                        unplanned_climb += 0.55
                        altitude_debt_sec += 0.55
                        spiral_dir = "D" if spiral_dir == "A" else "A"
                        stalled_since = now
                        self._emit("explorer_spiral_unstick", node=node_idx, side=spiral_dir, dur=0.55, totalClimb=round(unplanned_climb, 2))
                        handled_stall = True
                if not handled_stall:
                    decision = self.steering.decide(
                        seq=frame.seq, target_deg=bearing, heading_deg=heading_deg, now=now,
                        mode="fly", moving=speed > 0.5, wanted_forward=True, speed=speed,
                        pose_quality=float(getattr(fix, "confidence", 1.0) or 1.0),
                        source=heading.source if heading else "fixed_pose",
                    )
                    yaw_dx = int(decision.dx)
                    if decision.forward:
                        wanted_keys.add("W")
                        if abs(decision.error_deg or 0.0) <= 15.0 and dist_to_node > 18.0:
                            wanted_keys.add("SHIFT")
                    # 1) Mandatory climb-debt repayment: after clearing an obstacle, immediately
                    #    descend with CTRL to pay back 100% of unplanned SPACE climbs so we never ratchet high.
                    if (
                        "W" in wanted_keys
                        and altitude_debt_sec >= 0.25
                        and clear_cruise_sec >= 0.6
                        and now >= climb_until
                        and now >= descend_until
                    ):
                        repay = min(1.2, altitude_debt_sec)
                        descend_until = now + repay
                        altitude_debt_sec = max(0.0, altitude_debt_sec - repay)
                        since_low_probe = 0.0
                        self._emit("altitude_debt_repay", node=node_idx, ctrlSec=round(repay, 2), remaining=round(altitude_debt_sec, 2))
                    # 2) Active ground-hug low-altitude probe on smooth cruise (handles downhill valleys).
                    elif (
                        "W" in wanted_keys
                        and abs(decision.error_deg or 0.0) <= 18.0
                        and speed >= 2.5
                        and since_low_probe >= self.low_probe_interval_world
                        and now >= climb_until
                        and now >= descend_until
                    ):
                        since_low_probe = 0.0
                        descend_until = now + self.low_probe_ctrl_sec

                if now < climb_until:
                    wanted_keys.add("SPACE")
                elif now < descend_until:
                    wanted_keys.add("CTRL")

                # Record SPACE / CTRL intervals into RouteRecorder directly!
                self.recorder._observe_lift("SPACE" in wanted_keys, "CTRL" in wanted_keys, frame.image)
                if is_breakpoint_paused(self.backend):
                    self._release_all()
                    if not focus_paused:
                        focus_paused = True
                        self._emit("focus_paused", node=node_idx, message="已按 F8 断点暂停，按 F8 继续")
                    node_started += dt
                    self.sleep(0.15)
                    continue
                try:
                    self._set_keys(wanted_keys)
                    if yaw_dx:
                        # Strictly horizontal yaw (dy == 0): zero camera pitch!
                        self.backend.move_rel(int(yaw_dx), 0)
                    if focus_paused:
                        focus_paused = False
                        self._emit("focus_resumed", node=node_idx)
                except Exception as exc:
                    if "焦点" in str(exc) or "断点暂停" in str(exc) or getattr(self.backend, "focus_lost", False):
                        self._release_all()
                        if is_breakpoint_paused(self.backend):
                            if not focus_paused:
                                focus_paused = True
                                self._emit("focus_paused", node=node_idx, message="已按 F8 断点暂停，按 F8 继续")
                            node_started += dt
                            self.sleep(0.15)
                            continue
                        if should_auto_refocus(self.backend) and reactivate_backend_window(self.backend):
                            self.sleep(0.12)
                            node_started += dt
                            continue
                        if not focus_paused:
                            focus_paused = True
                            self._emit("focus_paused", node=node_idx, message="窗口失焦，正在自动找回前台...")
                        node_started += dt
                        self.sleep(0.4)
                        continue
                    raise
        finally:
            self._release_all()

        elapsed = round(self.clock() - started, 2)
        reached = max(0, node_idx - 1)
        seg = None
        quality = None
        try:
            seg = self.recorder.finish_segment()
            quality = self.recorder.segment_quality(int(seg["index"]))
        except Exception:
            try:
                self.recorder.cancel_segment()
            except Exception:
                pass
        return ExploreResult(
            ok=(node_idx >= len(nodes_canvas)),
            nodes_reached=reached,
            total_nodes=len(nodes_canvas) - 1,
            reason=reason,
            elapsed_sec=elapsed,
            segment=seg,
            quality=quality,
            shiny_count=shiny_count,
        )
