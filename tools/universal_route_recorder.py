"""Universal Autonomous & Copilot Route V2 Recorder (Walk / Mount / Fly + Combat / Collect / Scan).

Drives ANY route plan JSON or existing built-in route ID live in-game, fights/clears
or collects along the way with full shiny-protection, captures verification snapshots,
and writes clean Route V2 segments ready for APtools.

Examples (run as Administrator when the game runs elevated):
  # Record from a custom plan JSON (e.g., optimized Butterfly V2):
  python tools/universal_route_recorder.py --plan tools/route_plans/xysg_butterfly_v2.json --import-to-library

  # Re-record ANY existing route from engine/automation/config/routes.json (e.g., Bat 112):
  python tools/universal_route_recorder.py --from-route xysg_bat_112_shiny --import-to-library

  # Resume from leg 5, or re-record only leg 8 in place:
  python tools/universal_route_recorder.py --plan tools/route_plans/xysg_butterfly_v2.json --start-leg 5
  python tools/universal_route_recorder.py --plan tools/route_plans/xysg_butterfly_v2.json --only-leg 8

Hotkeys while running:
  - F8 : Toggle manual copilot takeover (you walk/fly/dodge while recording continues)
  - F10: Immediate emergency stop and key release
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.auto_record_segments import (
    RecordingHudOverlay,
    _ensure_game_focus,
    _f8_pressed,
    _f10_pressed,
    _run_with_focus_resume,
    upsert_route_to_library,
)


def _normalize_xy(pt: Any) -> tuple[float, float]:
    if isinstance(pt, dict):
        return float(pt["x"]), float(pt["y"])
    return float(pt[0]), float(pt[1])


def load_recording_plan(
    *,
    plan_path: Path | None = None,
    from_route_id: str | None = None,
    routes_file: Path | None = None,
) -> dict[str, Any]:
    """Load a universal recording plan from either a plan JSON or an existing Route V2 ID."""
    if plan_path is not None:
        raw = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        legs_src = raw.get("legs") or raw.get("segments") or []
        if not legs_src:
            raise ValueError(f"计划文件缺少 legs/segments: {plan_path}")
        legs = []
        for idx, item in enumerate(legs_src):
            wps = [_normalize_xy(p) for p in (item.get("waypoints") or [])]
            if not wps:
                raise ValueError(f"计划第 {idx + 1} 段缺少 waypoints")
            legs.append({
                "label": str(item.get("label") or f"第 {idx + 1} 段"),
                "teleportId": item.get("teleportId") or item.get("teleport_id"),
                "mode": str(item.get("mode") or "walk"),
                "action": str(item.get("action") or "move"),
                "scanDirs": int(item.get("scanDirs") or item.get("scan_dirs") or 4),
                "timeoutSec": float(item.get("timeoutSec") or item.get("timeout_sec") or 150.0),
                "waypoints": wps,
            })
        return {
            "id": str(raw.get("id") or plan_path.stem),
            "name": str(raw.get("name") or plan_path.stem),
            "region": str(raw.get("region") or "xysg"),
            "type": str(raw.get("type") or "route"),
            "loop": bool(raw.get("loop", False)),
            "startTeleportId": raw.get("startTeleportId") or legs[0].get("teleportId"),
            "legs": legs,
        }

    if from_route_id:
        rf = routes_file or (ROOT / "engine" / "automation" / "config" / "routes.json")
        data = json.loads(rf.read_text(encoding="utf-8-sig"))
        match = next((r for r in data.get("routes", []) if r.get("id") == from_route_id), None)
        if match is None:
            raise ValueError(f"在 {rf} 中找不到路线 ID: {from_route_id}")
        segs = match.get("segments") or [{
            "index": 0, "mode": "walk", "action": "move",
            "waypoints": match.get("waypoints") or match.get("points") or [],
        }]
        legs = []
        for idx, seg in enumerate(segs):
            wps = [_normalize_xy(p) for p in (seg.get("waypoints") or [])]
            if not wps:
                continue
            tp_id = seg.get("teleportId") or (match.get("startTeleportId") if idx == 0 else None)
            legs.append({
                "label": f"{match.get('name', from_route_id)} · 第 {idx + 1} 段",
                "teleportId": tp_id,
                "mode": str(seg.get("mode") or "walk"),
                "action": str(seg.get("action") or "move"),
                "scanDirs": int(seg.get("scanDirs") or 4),
                "timeoutSec": float(seg.get("timeoutSec") or 150.0),
                "waypoints": wps,
            })
        return {
            "id": str(match["id"]),
            "name": str(match.get("name") or match["id"]),
            "region": str(match.get("region") or "xysg"),
            "type": str(match.get("type") or "route"),
            "loop": bool(match.get("loop", False)),
            "startTeleportId": match.get("startTeleportId"),
            "legs": legs,
        }

    raise ValueError("必须指定 --plan <计划JSON> 或 --from-route <路线ID>")


STOP_FLAG_PATH = ROOT / "logs" / "recorder_stop.flag"


def _stop_requested() -> bool:
    return _f10_pressed() or STOP_FLAG_PATH.exists()


def _check_shiny_abort(star_service: Any, frame: Any) -> bool:
    if star_service is None or frame is None:
        return False
    try:
        res = star_service.scan(frame.image, ts=getattr(frame, "ts", None), seq=getattr(frame, "seq", None))
        return bool(res is not None and getattr(res, "triggered", False))
    except Exception:
        return False


def _wait_fix(hub: Any, locator: Any, *, timeout_sec: float = 8.0):
    deadline = time.monotonic() + timeout_sec
    last_seq = -1
    while time.monotonic() < deadline:
        if _stop_requested():
            return None, None
        fr = hub.wait_next(last_seq, timeout=0.15)
        if fr is None:
            continue
        last_seq = fr.seq
        fix = locator.locate(fr.image, ts=fr.ts)
        if fix is not None:
            return fix, fr
    return None, None


def _heading_to_target(cur_xy: tuple[float, float], dst_xy: tuple[float, float]) -> float:
    """Canvas polar bearing matching APtools map_transform.bearing_deg (0=East, 90=South, 270=North)."""
    dx = dst_xy[0] - cur_xy[0]
    dy = dst_xy[1] - cur_xy[1]
    return math.degrees(math.atan2(dy, dx)) % 360.0


def _record_ground_leg(
    *,
    region: str,
    leg_idx: int,
    total_legs: int,
    leg: dict[str, Any],
    hub: Any,
    locator: Any,
    backend: Any,
    recorder: Any,
    star_service: Any,
    hwnd: int,
    hud: RecordingHudOverlay,
    log_fn,
) -> tuple[bool, str, dict[str, Any] | None]:
    from engine.automation.core.contracts import map_transform
    from engine.automation.core.steering import SteeringController
    from engine.automation.perception.heading import HeadingEstimator, camera_from_frame

    tf = map_transform(region)
    targets = [(float(p[0]), float(p[1])) for p in leg["waypoints"]]
    mode = leg["mode"]
    action = leg["action"]
    min_dist = 22.0 if (mode == "walk" and action in ("scan_and_fight", "collect", "boss_engage")) else (36.0 if mode == "mount" else 30.0)
    steering = SteeringController()
    heading_est = HeadingEstimator()

    recorder.start_segment(
        mode,
        action,
        scan_dirs=leg.get("scanDirs", 4),
        timeout_sec=leg.get("timeoutSec", 150.0),
        teleport_id=leg.get("teleportId") if leg_idx > 0 else None,
        min_distance=min_dist,
    )

    node_i = 0
    w_down = False
    shift_down = False
    copilot = False
    f8_was_down = False
    last_seq = -1
    leg_start = time.monotonic()
    last_progress_at = leg_start
    last_progress_xy: tuple[float, float] | None = None
    prev_speed_xy: tuple[float, float] | None = None
    prev_speed_ts: float | None = None
    unstuck_count = 0

    def _release() -> None:
        nonlocal w_down, shift_down
        if shift_down:
            try:
                backend.key_up("SHIFT")
            except Exception:
                pass
            shift_down = False
        if w_down:
            try:
                backend.key_up("W")
            except Exception:
                pass
            w_down = False

    try:
        while node_i < len(targets):
            now = time.monotonic()
            if _stop_requested():
                _release()
                recorder.cancel_segment()
                return False, "emergency_stop", None
            if now - leg_start > max(45.0, float(leg.get("timeoutSec", 150.0))):
                _release()
                log_fn(f"[leg {leg_idx + 1}] timeout at node {node_i + 1}/{len(targets)}")
                break

            f8_now = _f8_pressed()
            if f8_now and not f8_was_down:
                copilot = not copilot
                if copilot:
                    _release()
                    hud.update(
                        f"🟡 人工接管录制 · 第 {leg_idx + 1}/{total_legs} 段 ({leg['label']})",
                        "手动走到目标点后按 F8 交还 AI（持续采样中） · F10 急停",
                        bg="#b45309",
                    )
                    log_fn(f"[leg {leg_idx + 1}] copilot ON")
                else:
                    steering.reset(keep_gain=True, reason="copilot_exit")
                    last_progress_at = now
                    hud.update(
                        f"🟢 AI 地面录制 · 第 {leg_idx + 1}/{total_legs} 段 ({leg['label']})",
                        f"目标节点 {node_i + 1}/{len(targets)} · F8 人工接管 · F10 急停",
                        bg="#065f46",
                    )
                    log_fn(f"[leg {leg_idx + 1}] copilot OFF")
            f8_was_down = f8_now

            if not copilot and not backend.is_foreground():
                _release()
                hud.update(
                    f"⚪ 已暂停（失焦）· 第 {leg_idx + 1}/{total_legs} 段",
                    "点回游戏窗口自动续录 · F10 急停",
                    bg="#475569",
                )
                if not _ensure_game_focus(hwnd, log_fn):
                    recorder.cancel_segment()
                    return False, "emergency_stop", None
                steering.reset(keep_gain=True, reason="focus_resume")
                last_progress_at = time.monotonic()
                continue

            fr = hub.wait_next(last_seq, timeout=0.08)
            if fr is None:
                continue
            last_seq = fr.seq

            if _check_shiny_abort(star_service, fr):
                _release()
                recorder.cancel_segment()
                hud.update("✨ 发现星彩！已立即停机保护！", "请手动捕捉星彩！", bg="#6d28d9")
                log_fn(f"[SHINY] Confirmed shiny during leg {leg_idx + 1}! Stopping immediately!")
                return False, "shiny_found", None

            fix = locator.locate(fr.image, ts=fr.ts)
            if fix is None:
                _release()
                continue

            recorder._live_sample(fix, fr)

            cur_c = (float(fix.x), float(fix.y))
            cur_w = tf.canvas_to_world(*cur_c)
            dst_c = targets[node_i]
            dst_w = tf.canvas_to_world(*dst_c)
            dist_m = math.hypot(dst_w[0] - cur_w[0], dst_w[1] - cur_w[1])
            is_last = node_i == len(targets) - 1
            arrive_m = (1.8 if action == "collect" else 2.8) if is_last else 6.0

            if dist_m <= arrive_m:
                log_fn(f"[leg {leg_idx + 1}] reached {node_i + 1}/{len(targets)} ({dst_c[0]:.0f},{dst_c[1]:.0f}) err={dist_m:.1f}m")
                node_i += 1
                last_progress_at = now
                last_progress_xy = cur_w
                unstuck_count = 0
                if node_i < len(targets):
                    hud.update(
                        f"🟢 AI 地面录制 · 第 {leg_idx + 1}/{total_legs} 段 ({leg['label']})",
                        f"已达节点 {node_i}/{len(targets)} · F8 人工接管 · F10 急停",
                        bg="#065f46",
                    )
                continue

            if copilot:
                continue

            if last_progress_xy is None or math.hypot(cur_w[0] - last_progress_xy[0], cur_w[1] - last_progress_xy[1]) >= 2.2:
                last_progress_xy = cur_w
                last_progress_at = now
            elif now - last_progress_at >= 2.8:
                unstuck_count += 1
                _release()
                log_fn(f"[leg {leg_idx + 1}] stuck #{unstuck_count} at ({cur_c[0]:.0f},{cur_c[1]:.0f}), jumping + sidestepping")
                try:
                    side = "D" if (unstuck_count % 2 == 1) else "A"
                    backend.key_down(side)
                    backend.key_down("W")
                    backend.tap("SPACE", hold=0.08)
                    time.sleep(0.45)
                    backend.key_up(side)
                    backend.key_up("W")
                except Exception:
                    pass
                steering.reset(keep_gain=True, reason="unstuck")
                last_progress_at = time.monotonic()
                if unstuck_count >= 5:
                    if not is_last and dist_m < 18.0:
                        node_i += 1
                        unstuck_count = 0
                    else:
                        break
                continue

            speed_mps = 0.0
            if prev_speed_xy is not None and prev_speed_ts is not None and fr.ts > prev_speed_ts:
                speed_mps = math.hypot(cur_w[0] - prev_speed_xy[0], cur_w[1] - prev_speed_xy[1]) / max(0.02, fr.ts - prev_speed_ts)
            prev_speed_xy = cur_w
            prev_speed_ts = fr.ts

            cam_deg, cam_q, cam_edges = camera_from_frame(fr, locator)
            est = heading_est.update(
                fr.seq,
                now,
                body_deg=getattr(fix, "heading", None),
                camera_deg=cam_deg,
                camera_quality=cam_q,
                camera_edges_supported=cam_edges,
                point_world=cur_w,
                pose_quality=float(getattr(fix, "confidence", 0.8) or 0.8),
            )
            heading_deg = est.heading_deg if est.heading_deg is not None else (cam_deg if cam_deg is not None else getattr(fix, "heading", None))
            source_name = est.source if est.heading_deg is not None else ("camera" if cam_deg is not None else "fixed_pose")
            target_deg = tf.bearing_deg(cur_w, dst_w)
            dec = steering.decide(
                seq=fr.seq,
                target_deg=target_deg,
                heading_deg=heading_deg,
                now=now,
                mode=mode,
                moving=w_down,
                wanted_forward=True,
                speed=speed_mps,
                pose_quality=float(getattr(fix, "confidence", 0.8) or 0.8),
                source=source_name,
            )
            if dec.dx:
                backend.mouse_move_rel(int(dec.dx), 0)
            if dec.forward:
                if not w_down:
                    backend.key_down("W")
                    w_down = True
                want_sprint = dist_m > 12.0 and abs(dec.error_deg or 0.0) < 20.0
                if want_sprint and not shift_down:
                    backend.key_down("SHIFT")
                    shift_down = True
                elif not want_sprint and shift_down:
                    backend.key_up("SHIFT")
                    shift_down = False
            else:
                _release()

        _release()
        time.sleep(0.25)
        fr_end = hub.latest()
        if fr_end is not None:
            fix_end = locator.locate(fr_end.image, ts=fr_end.ts)
            if fix_end is not None:
                recorder._live_sample(fix_end, fr_end)
        seg = recorder.finish_segment()
        return True, "ok", seg
    finally:
        _release()


def _record_fly_leg(
    *,
    region: str,
    route_id: str,
    route_name: str,
    leg_idx: int,
    total_legs: int,
    leg: dict[str, Any],
    hub: Any,
    locator: Any,
    backend: Any,
    recorder: Any,
    star_service: Any,
    mount_vision: Any,
    hud: RecordingHudOverlay,
    log_fn,
) -> tuple[bool, str, dict[str, Any] | None]:
    from engine.automation.core.auto_explorer import AutoSegmentExplorer, split_polyline_into_nodes

    fix0, _ = _wait_fix(hub, locator, timeout_sec=3.0)
    pts = list(leg["waypoints"])
    if fix0 is not None:
        pts = [(float(fix0.x), float(fix0.y))] + pts
    nodes = split_polyline_into_nodes(region, pts, max_step_world=65.0)
    hud.update(
        f"🛫 AI 飞行录制 · 第 {leg_idx + 1}/{total_legs} 段 ({leg['label']})",
        f"共 {len(nodes) - 1} 航点 · F8 人工接管 · F10 急停",
        bg="#065f46",
    )
    explorer = AutoSegmentExplorer(
        region=region,
        hub=hub,
        locator=locator,
        backend=backend,
        recorder=recorder,
        star_service=star_service,
        route_id=route_id,
        route_name=route_name,
        mount_vision=mount_vision,
        should_stop=_stop_requested,
        is_takeover_pressed=_f8_pressed,
        on_event=lambda ev, f: log_fn(f"[fly leg {leg_idx + 1}:{ev}] {json.dumps(f, ensure_ascii=False)}"),
    )
    res = explorer.explore_nodes(nodes)
    if res.segment is None:
        return False, res.reason, None
    seg = dict(res.segment)
    seg["action"] = leg["action"]
    seg["scanDirs"] = int(leg.get("scanDirs", 4))
    if leg_idx > 0 and leg.get("teleportId"):
        seg["teleportId"] = leg["teleportId"]
    return bool(res.ok), str(res.reason), seg


def _run_end_action(
    *,
    region: str,
    leg_idx: int,
    total_legs: int,
    leg: dict[str, Any],
    hub: Any,
    locator: Any,
    backend: Any,
    encounter: Any,
    combat: Any,
    star_service: Any,
    shot_dir: Path,
    hud: RecordingHudOverlay,
    log_fn,
) -> tuple[bool, str]:
    from engine.automation.core.contracts import map_transform
    from engine.automation.perception.nav_vision import InteractDetector

    action = leg["action"]
    fr0 = hub.latest()
    if fr0 is not None:
        cv2.imwrite(str(shot_dir / f"leg_{leg_idx + 1:02d}_arrive.jpg"), fr0.image)
    if action == "move":
        return True, "ok"

    scan_dirs = max(2, int(leg.get("scanDirs", 4)))
    turn_dx = int(round(360.0 / scan_dirs / 0.08))

    if action == "scan_only":
        hud.update(f"👀 环视扫闪 · 第 {leg_idx + 1}/{total_legs} 段", "F10 急停", bg="#1e3a8a")
        for _ in range(scan_dirs):
            if _stop_requested():
                return False, "emergency_stop"
            fr = hub.latest()
            if _check_shiny_abort(star_service, fr):
                backend.emergency_stop()
                return False, "shiny_found"
            backend.mouse_move_rel(turn_dx, 0)
            time.sleep(0.32)
        return True, "ok"

    if action == "collect":
        hud.update(f"📦 开箱/采集 · 第 {leg_idx + 1}/{total_legs} 段 ({leg['label']})", "自动检测 [F] 交互 · F10 急停", bg="#0f766e")
        interact = InteractDetector()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if _stop_requested():
                return False, "emergency_stop"
            fr = hub.latest()
            if fr is None:
                time.sleep(0.1)
                continue
            hint = interact.detect(fr.image)
            if hint is not None and hint.visible:
                backend.tap("F", hold=0.06)
                time.sleep(0.45)
            else:
                backend.key_down("W")
                time.sleep(0.25)
                backend.key_up("W")
                time.sleep(0.25)
                fr2 = hub.latest()
                hint2 = interact.detect(fr2.image) if fr2 is not None else None
                if hint2 is not None and hint2.visible:
                    backend.tap("F", hold=0.06)
                    time.sleep(0.45)
                else:
                    break
        return True, "ok"

    # scan_and_fight / boss_engage
    tf = map_transform(region)
    hud.update(
        f"⚔️ 自动打怪清点 · 第 {leg_idx + 1}/{total_legs} 段 ({leg['label']})",
        "中央锥锁怪 + 自动保护星彩 + 15m 防偏离 · F10 急停",
        bg="#7c2d12",
    )
    anchor_fix, _ = _wait_fix(hub, locator, timeout_sec=2.0)
    anchor_w = tf.canvas_to_world(anchor_fix.x, anchor_fix.y) if anchor_fix is not None else None

    for wave in range(3):
        if _stop_requested():
            return False, "emergency_stop"
        locked_central = False
        for d_idx in range(scan_dirs):
            if _stop_requested():
                return False, "emergency_stop"
            fr = hub.latest()
            if _check_shiny_abort(star_service, fr):
                backend.emergency_stop()
                hud.update("✨ 发现星彩！已立即停机保护！", "请手动捕捉星彩！", bg="#6d28d9")
                return False, "shiny_found"
            backend.click("middle", hold=0.05)
            time.sleep(0.28)
            fr = hub.latest()
            if fr is None:
                continue
            ok_lock, _cnt, pos = encounter.locate_lock_marker(fr.image)
            if ok_lock:
                if pos is not None and not (0.24 <= pos[0] <= 0.76 and 0.14 <= pos[1] <= 0.80):
                    log_fn(f"[leg {leg_idx + 1}] rejected peripheral lock {pos}, unlocking")
                    backend.click("middle", hold=0.05)
                    time.sleep(0.18)
                else:
                    locked_central = True
                    log_fn(f"[leg {leg_idx + 1}] wave {wave + 1} locked at {pos} (dir {d_idx + 1}/{scan_dirs})")
                    cv2.imwrite(str(shot_dir / f"leg_{leg_idx + 1:02d}_w{wave + 1}_lock.jpg"), fr.image)
                    break
            backend.mouse_move_rel(turn_dx, 0)
            time.sleep(0.25)

        if not locked_central:
            break

        combat.begin_encounter(time.monotonic())
        fight_deadline = time.monotonic() + 28.0
        last_seq = -1
        while time.monotonic() < fight_deadline:
            if _stop_requested():
                backend.emergency_stop()
                return False, "emergency_stop"
            fr = hub.wait_next(last_seq, timeout=0.08)
            if fr is None:
                continue
            last_seq = fr.seq
            if _check_shiny_abort(star_service, fr):
                backend.emergency_stop()
                hud.update("✨ 发现星彩！已立即停机保护！", "请手动捕捉星彩！", bg="#6d28d9")
                return False, "shiny_found"
            if anchor_w is not None:
                fx = locator.locate(fr.image, ts=fr.ts)
                if fx is not None:
                    cur_w = tf.canvas_to_world(fx.x, fx.y)
                    if math.hypot(cur_w[0] - anchor_w[0], cur_w[1] - anchor_w[1]) > 15.0:
                        log_fn(f"[leg {leg_idx + 1}] leash > 15m, releasing lock")
                        backend.emergency_stop()
                        backend.click("middle", hold=0.05)
                        time.sleep(0.2)
                        break
            locked_now, _ = encounter.detect_lock_marker(fr.image)
            status = combat.step(fr, time.monotonic(), locked=locked_now)
            if status in ("killed", "timeout", "wiped"):
                log_fn(f"[leg {leg_idx + 1}] wave {wave + 1} combat result={status}")
                break
        backend.emergency_stop()
        time.sleep(0.25)
        fr_post = hub.latest()
        if fr_post is not None and encounter.detect_lock_marker(fr_post.image)[0]:
            backend.click("middle", hold=0.05)
            time.sleep(0.2)

    fr_done = hub.latest()
    if fr_done is not None:
        cv2.imwrite(str(shot_dir / f"leg_{leg_idx + 1:02d}_done.jpg"), fr_done.image)
    return True, "ok"


def main(argv: list[str] | None = None) -> int:
    from engine.automation.backends.capture_hub import CaptureHub, WgcFrameSource
    from engine.automation.backends.input_backend import ForegroundInputBackend
    from engine.automation.core.config_schema import default_store
    from engine.automation.core.mount_controller import MountController
    from engine.automation.core.route_recorder import RouteRecorder
    from engine.automation.core.shiny_combat import ShinyMobCombatEngine
    from engine.automation.core.teleport_v2 import TeleportController
    from engine.automation.perception.encounter_vision import EncounterVision
    from engine.automation.perception.locator_service import LocatorService
    from engine.automation.perception.star_service import StarService
    from engine.automation.runner_support import find_game_window

    parser = argparse.ArgumentParser(description="APTools 通用自动/人机协同路线录制引擎")
    parser.add_argument("--plan", type=str, default="", help="录制计划 JSON 文件路径")
    parser.add_argument("--from-route", type=str, default="", help="直接从 routes.json 按路线 ID 实机重录")
    parser.add_argument("--routes-file", type=str, default="", help="配合 --from-route 使用的源 routes.json")
    parser.add_argument("--output", type=str, default="", help="输出 Route V2 JSON 路径")
    parser.add_argument("--log-file", type=str, default="", help="日志输出路径")
    parser.add_argument("--shots-dir", type=str, default="", help="站点验证截图目录")
    parser.add_argument("--no-action", action="store_true", help="只走/飞录制，跳过清怪/开箱动作")
    parser.add_argument("--start-leg", type=int, default=1, help="从第几段开始断点续录（1-based）")
    parser.add_argument("--only-leg", type=int, default=0, help="仅原地重录第 N 段（1-based）")
    parser.add_argument("--import-to-library", action="store_true", help="录完自动导入 APtools 路线库")
    parser.add_argument("--apply-builtin", action="store_true", help="录完后替换内置 engine/automation/config/routes.json 对应 ID")
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args(argv)

    plan = load_recording_plan(
        plan_path=Path(args.plan) if args.plan else None,
        from_route_id=args.from_route or None,
        routes_file=Path(args.routes_file) if args.routes_file else None,
    )
    route_id = plan["id"]
    route_name = plan["name"]
    region = plan["region"]
    legs = plan["legs"]

    out_path = Path(args.output) if args.output else (ROOT / "engine" / f"recorded_{route_id}.json")
    log_path = Path(args.log_file) if args.log_file else (ROOT / "logs" / f"record_{route_id}.log")
    shot_dir = Path(args.shots_dir) if args.shots_dir else (ROOT / "logs" / f"record_shots_{route_id}")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    shot_dir.mkdir(parents=True, exist_ok=True)
    log_fp = log_path.open("w", encoding="utf-8", buffering=1)

    def _log(msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        log_fp.write(line + "\n")
        log_fp.flush()

    if sys.platform == "win32" and not bool(ctypes.windll.shell32.IsUserAnAdmin()):
        _log("[warn] 当前未以管理员权限运行；若游戏为管理员权限，输入会被 Windows UIPI 拦截！")

    hwnd = args.hwnd or (find_game_window() or 0)
    if not hwnd:
        _log("[error] 未找到运行中的蓝色星原游戏窗口")
        return 2

    store = default_store()
    core_cfg = store.load("core")
    tasks_cfg = store.load("tasks")
    nav_cfg = store.load("navigation")
    combat_cfg = store.load("combat")
    star_cfg = store.load("star")
    try:
        from engine.automation.perception.ocr_service import OcrService
        ocr = OcrService()
    except Exception:
        ocr = None

    source = WgcFrameSource(hwnd)
    hub = CaptureHub(source, target_fps=30.0)
    hub.start()
    hud = RecordingHudOverlay(f"🧭 通用录制引擎 · {route_name}（共 {len(legs)} 段）")
    hud.start()

    keymap = {str(k): int(v) for k, v in combat_cfg["keymap"].items()}
    backend = ForegroundInputBackend(
        keymap,
        tap_hold=core_cfg["keyguard"]["default_tap_hold_ms"] / 1000.0,
        max_pressed=core_cfg["keyguard"]["max_pressed_keys"],
    )
    backend.set_target_hwnd(hwnd)
    locator = LocatorService(maps_dir=ROOT / "engine" / "maps_cache")
    encounter = EncounterVision(nav_cfg)
    star_service = StarService({**star_cfg, "structure_review": True, "party_number_exclusion": True})
    combat = ShinyMobCombatEngine(
        hub=hub,
        backend=backend,
        ocr=ocr,
        class_slots_raw="auto,auto,auto",
        fight_timeout_sec=28.0,
        report=lambda msg, _f: _log(f"[combat] {msg}"),
    )
    mount = MountController(
        hub, backend, nav_config=nav_cfg,
        on_event=lambda ev, f: _log(f"[mount] {ev}: {json.dumps(f, ensure_ascii=False)}"),
    )

    collected_segments: list[dict[str, Any]] = []
    if (args.start_leg > 1 or args.only_leg > 0) and out_path.is_file():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8-sig"))
            prev_segs = list(prev.get("segments") or [])
            collected_segments = prev_segs if args.only_leg > 0 else prev_segs[: args.start_leg - 1]
            _log(f"[resume] loaded {len(collected_segments)} existing segment(s) from {out_path}")
        except Exception as exc:
            _log(f"[resume] failed: {exc}")

    def _save_payload() -> dict[str, Any]:
        payload = {
            "id": route_id,
            "name": route_name,
            "region": region,
            "type": plan["type"],
            "loop": plan["loop"],
            "startTeleportId": plan.get("startTeleportId"),
            "segments": collected_segments,
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    all_ok = True
    try:
        try:
            STOP_FLAG_PATH.unlink(missing_ok=True)
        except Exception:
            pass
        if not _ensure_game_focus(hwnd, _log):
            return 1
        init_fix, _ = _wait_fix(hub, locator, timeout_sec=8.0)
        _log(f"[init] route={route_id} region={region} legs={len(legs)} init_fix={init_fix}")

        for idx, leg in enumerate(legs):
            if args.only_leg > 0:
                if idx + 1 != args.only_leg:
                    continue
            elif idx + 1 < max(1, int(args.start_leg)):
                continue
            if _stop_requested():
                all_ok = False
                break

            tp_id = leg.get("teleportId")
            if tp_id:
                skip_first_tp = False
                if idx == 0 and init_fix is not None and init_fix.region == region:
                    first_wp = leg["waypoints"][0]
                    if math.hypot(float(init_fix.x) - float(first_wp[0]), float(init_fix.y) - float(first_wp[1])) <= 70.0:
                        skip_first_tp = True
                        _log(f"[leg 1] already near start ({init_fix.x:.0f},{init_fix.y:.0f}), skipping redundant initial teleport")
                if not skip_first_tp:
                    hud.update(
                        f"🔵 第 {idx + 1}/{len(legs)} 段 · 传送至 {tp_id}",
                        f"{leg['label']} · F10 急停",
                        bg="#1e3a8a",
                    )
                    tp = TeleportController(
                        hub=hub, locator=locator, backend=backend, ocr=ocr, config=tasks_cfg,
                        on_event=lambda ev, f: _log(f"[tp] {ev}: {json.dumps(f, ensure_ascii=False)}"),
                    )
                    res = _run_with_focus_resume(hwnd, backend, _log, f"第{idx + 1}段传送", lambda: tp.teleport(region, tp_id))
                    if res is None or not getattr(res, "ok", False):
                        _log(f"[error] 第 {idx + 1} 段传送失败: {res}")
                        all_ok = False
                        break
                    locator.reset()
                    _wait_fix(hub, locator, timeout_sec=6.0)

            try:
                _run_with_focus_resume(hwnd, backend, _log, f"切换{leg['mode']}", lambda: mount.ensure_mode(leg["mode"]))
            except Exception as exc:
                _log(f"[warn] ensure_mode({leg['mode']}): {exc}")

            recorder = RouteRecorder(
                hub, locator,
                route_id=route_id, name=route_name, region=region,
                route_type=plan["type"], loop=plan["loop"],
                start_teleport_id=plan.get("startTeleportId"),
                use_thread=False,
            )

            if leg["mode"] == "fly":
                ok, reason, seg = _record_fly_leg(
                    region=region, route_id=route_id, route_name=route_name,
                    leg_idx=idx, total_legs=len(legs), leg=leg,
                    hub=hub, locator=locator, backend=backend,
                    recorder=recorder, star_service=star_service,
                    mount_vision=getattr(mount, "vision", None),
                    hud=hud, log_fn=_log,
                )
            else:
                ok, reason, seg = _record_ground_leg(
                    region=region, leg_idx=idx, total_legs=len(legs), leg=leg,
                    hub=hub, locator=locator, backend=backend,
                    recorder=recorder, star_service=star_service,
                    hwnd=hwnd, hud=hud, log_fn=_log,
                )

            if not ok or seg is None:
                _log(f"[stop] leg {idx + 1} aborted: {reason}")
                all_ok = False
                break

            seg_dict = dict(seg)
            if args.only_leg > 0 and 0 <= idx < len(collected_segments):
                seg_dict["index"] = idx
                collected_segments[idx] = seg_dict
            else:
                seg_dict["index"] = len(collected_segments)
                collected_segments.append(seg_dict)

            if not args.no_action:
                ok_a, reason_a = _run_end_action(
                    region=region, leg_idx=idx, total_legs=len(legs), leg=leg,
                    hub=hub, locator=locator, backend=backend,
                    encounter=encounter, combat=combat, star_service=star_service,
                    shot_dir=shot_dir, hud=hud, log_fn=_log,
                )
                _log(f"[leg {idx + 1}] action={leg['action']} ok={ok_a} reason={reason_a}")
                if not ok_a:
                    all_ok = False
                    break

            _save_payload()
            _log(f"[checkpoint] saved {len(collected_segments)}/{len(legs)} segment(s) -> {out_path}")

        if all_ok and collected_segments:
            payload = _save_payload()
            if args.import_to_library:
                lib = upsert_route_to_library(payload)
                _log(f"[library] upserted '{route_name}' ({route_id}) -> {lib}")
            if args.apply_builtin and len(collected_segments) == len(legs):
                builtin_path = ROOT / "engine" / "automation" / "config" / "routes.json"
                data = json.loads(builtin_path.read_text(encoding="utf-8"))
                replaced = False
                new_routes = []
                for r in data.get("routes", []):
                    if r.get("id") == route_id:
                        new_routes.append(payload)
                        replaced = True
                    else:
                        new_routes.append(r)
                if not replaced:
                    new_routes.append(payload)
                data["routes"] = new_routes
                builtin_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                _log(f"[builtin] updated '{route_id}' in {builtin_path}")
            hud.update(f"🎉 录制完成 · {route_name}", f"共 {len(collected_segments)} 段已保存", bg="#065f46")
            time.sleep(2.0)
            return 0
        return 1
    except Exception as exc:
        import traceback
        _log(f"[exception] {exc}\n{traceback.format_exc()}")
        return 9
    finally:
        try:
            backend.emergency_stop()
        except Exception:
            pass
        locator.close()
        hub.stop()
        hud.close()
        log_fp.close()


if __name__ == "__main__":
    raise SystemExit(main())
