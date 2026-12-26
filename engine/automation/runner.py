"""CLI/service entry point for the automation engine sidecar.

Run from the repository root::

    python -X utf8 -m engine.automation.runner --task shiny --route-id xysg_min_01 \\
        --hwnd 123456 --pipe aptools-auto-xxx --db-path <data>/aptools.db
The host launches it on the selected background level; the same process also
works for foreground manually-started tasks and offline dry runs.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.automation.backends.capture_hub import CaptureHub, ReplayFrameSource, WgcFrameSource  # noqa: E402
from engine.automation.backends.input_backend import (  # noqa: E402
    BackgroundInputBackend, ForegroundInputBackend, InputBackend, InputBackendError,
)
from engine.automation.backends.session_bridge import SessionBridge  # noqa: E402
from engine.automation.core.checkpoint import CheckpointStore  # noqa: E402
from engine.automation.core.config_schema import ConfigStore, load_routes  # noqa: E402
from engine.automation.core.interrupts import InterruptManager, InterruptPriority  # noqa: E402
from engine.automation.core.exploration_session import ExplorationSession, WindowBusyError  # noqa: E402
from engine.automation.core.frame_guard import validate_frame  # noqa: E402
from engine.automation.core.map_teleport import MapTeleportService, TeleportOutcome  # noqa: E402
from engine.automation.core.teleport_v2 import TeleportController  # noqa: E402
from engine.automation.core.anchor_catalog import default_anchor_catalog  # noqa: E402
from engine.automation.core.mount_controller import MountController  # noqa: E402
from engine.automation.core.navigator import Route  # noqa: E402
from engine.automation.core.star_markers import append_map_coverage_stroke, settle_route, StarRunSession, prepare_star_payload, resolve_star_pose  # noqa: E402
from engine.automation.core.star_snapshot import default_snapshot_dir, save_run_snapshot, save_shiny_capture_screenshot  # noqa: E402
from engine.automation.core.runtime_guard import FailureScreenshotStore, cleanup_runtime_storage  # noqa: E402
from engine.automation.core.teleport_macro import replay_teleport_steps  # noqa: E402
from engine.automation.runner_record import run_record_session  # noqa: E402
from engine.automation.runner_support import find_game_window  # noqa: E402,F401
from engine.automation.tasks.auto_boss import AutoBossTask, parse_boss_queue  # noqa: E402
from engine.automation.tasks.auto_route import AutoRouteTask  # noqa: E402
from engine.automation.tasks.auto_shiny import AutoShinyTask  # noqa: E402


def resolve_route_by_id(
    route_id: str,
    routes_file: Path,
    fallback_routes_file: Path | None = None,
) -> Route | None:
    """Resolve a single route ID or comma-separated multi-sub-route IDs into a Route.

    User ``routes_file`` entries override ``fallback_routes_file`` entries of the same ID,
    while newly bundled built-in sub-routes remain available even before user routes sync.
    """
    catalog: dict[str, dict] = {}
    if fallback_routes_file is not None and fallback_routes_file.is_file():
        try:
            for item in load_routes(fallback_routes_file).get("routes", []):
                if isinstance(item, dict) and item.get("id"):
                    catalog[str(item["id"])] = item
        except Exception:
            pass
    if routes_file.is_file():
        for item in load_routes(routes_file).get("routes", []):
            if isinstance(item, dict) and item.get("id"):
                catalog[str(item["id"])] = item

    parts = [p.strip() for p in str(route_id or "").split(",") if p.strip()]
    if not parts:
        return None
    if len(parts) == 1:
        item = catalog.get(parts[0])
        return Route.from_dict(item) if item is not None else None

    found = [catalog.get(pid) for pid in parts]
    if any(item is None for item in found):
        return None
    first = found[0]
    assert first is not None
    region = str(first.get("region", ""))
    combined_segments: list[dict] = []
    combined_waypoints: list[dict] = []
    names: list[str] = []
    for item in found:
        assert item is not None
        names.append(str(item.get("name") or item.get("id")))
        sub_segs = item.get("segments")
        sub_tp = item.get("startTeleportId")
        if isinstance(sub_segs, list) and sub_segs:
            for local_pos, seg in enumerate(sub_segs):
                seg_copy = copy.deepcopy(seg)
                seg_copy["index"] = len(combined_segments)
                if local_pos == 0 and not seg_copy.get("teleportId") and sub_tp:
                    seg_copy["teleportId"] = sub_tp
                combined_segments.append(seg_copy)
                for wp in seg_copy.get("waypoints", []):
                    if isinstance(wp, dict):
                        combined_waypoints.append({"x": wp["x"], "y": wp["y"]})
                    elif isinstance(wp, (list, tuple)) and len(wp) >= 2:
                        combined_waypoints.append({"x": wp[0], "y": wp[1]})
        else:
            raw_wps = item.get("waypoints") or item.get("points") or []
            norm_wps = [
                ({"x": wp["x"], "y": wp["y"]} if isinstance(wp, dict) else {"x": wp[0], "y": wp[1]})
                for wp in raw_wps
            ]
            combined_segments.append({
                "index": len(combined_segments),
                "mode": "fly",
                "action": "move",
                "teleportId": sub_tp,
                "waypoints": norm_wps,
                "altitudeEvents": [],
            })
            combined_waypoints.extend(norm_wps)

    if not combined_segments or not combined_waypoints:
        return None
    region_cn = {"xysg": "新芽山谷", "fls": "弗利斯", "xll": "夏露露村"}.get(region, region)
    combined_name = (
        f"{region_cn} · 全部 {len(parts)} 条子路线"
        if len(parts) >= 3
        else " + ".join(names)
    )
    first_tp = combined_segments[0].get("teleportId") or first.get("startTeleportId")
    composite = {
        "id": ",".join(parts),
        "name": combined_name,
        "region": region,
        "type": str(first.get("type") or "route"),
        "loop": False,
        "startTeleportId": first_tp,
        "waypoints": combined_waypoints,
        "segments": combined_segments,
    }
    return Route.from_dict(composite)


class DryRunInputBackend(InputBackend):
    """Records inputs without touching the OS (offline smoke tests)."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ops: list[tuple] = []
    def _key_down_raw(self, name, vk):
        self.ops.append(("down", name))
    def _key_up_raw(self, name, vk):
        self.ops.append(("up", name))
    def _mouse_button_raw(self, button, down):
        self.ops.append(("mouse", button, down))
    def _click_norm_raw(self, x, y, button, hold):
        self.ops.append(("click_norm", round(x, 4), round(y, 4), button))
        self._mouse_button_raw(button, True)
        self.keyguard.record_button(button)
        self._mouse_button_raw(button, False)
        self.keyguard.release_button(button)
    def _mouse_move_rel_raw(self, dx, dy):
        self.ops.append(("move_rel", dx, dy))
    def _mouse_move_abs_raw(self, x, y):
        self.ops.append(("move_abs", x, y))
    def _release_key_raw(self, name):
        self.ops.append(("up", name))
    def _release_button_raw(self, button):
        self.ops.append(("mouse", button, False))

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="APtools 自动化引擎")
    parser.add_argument("--task", choices=["route", "boss", "shiny", "record"], default="route")
    parser.add_argument("--route-id", default="")
    parser.add_argument("--route-name", default="")
    parser.add_argument("--route-type", default="")
    parser.add_argument("--shiny-mode", choices=["fast", "clear"], default="")
    parser.add_argument("--mount-mode", choices=["walk", "mount", "fly"], default="")
    parser.add_argument("--start-teleport-id", default="")
    parser.add_argument("--auto-switch-team", action="store_true")
    parser.add_argument("--fresh-start", action="store_true")
    parser.add_argument("--routes-file", default="")
    parser.add_argument("--seed-routes-file", default="")
    parser.add_argument("--region", default="")
    parser.add_argument("--queue", default="", help="Boss 队列，例如 怯影之翼×2,柯瑞夏×1")
    parser.add_argument("--hwnd", type=int, default=0)
    parser.add_argument("--input-backend", choices=["foreground", "background"], default="foreground")
    parser.add_argument("--send-message", action="store_true")
    parser.add_argument("--pipe", default="", help="宿主命名管道名称")
    parser.add_argument("--session-id", default="")
    parser.add_argument("--db-path", default="")
    parser.add_argument("--max-rounds", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=0.0)
    parser.add_argument("--class-slots", default="")
    parser.add_argument("--replay-dir", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--maps-dir", default="")
    parser.add_argument("--config-dir", default="")
    parser.add_argument("--log-file", default="")
    parser.add_argument("--control-mode", choices=["auto", "round005", "legacy"], default="auto",
                        help="默认走新版探索控制；legacy 仅用于离线对照/快速回退")
    return parser

def _emit_stdout(payload: dict) -> None:
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    except Exception:
        pass

def _beep(repeat: int = 3) -> None:
    try:
        import winsound  # type: ignore
        for _ in range(max(1, min(10, repeat))):
            winsound.Beep(1200, 220)
            time.sleep(0.12)
    except Exception:
        pass

def _star_payload(detection, frame, clock):
    return {"score": detection.score, "x": detection.full_x, "y": detection.full_y, "frameSeq": frame.seq,
            "detectionLatencyMs": detection.latency_ms, "reason": detection.reason, "frameTs": frame.ts,
            "detectedAt": clock(), "message": "发现星彩，已停止并释放按键"}

def _mount_star_hook(star, interrupts, clock, notify, *, locator=None, route_ref=None, db_path=None):
    """Scan blocking mount transitions and attach the current 8192-space position."""
    def hook(frame) -> None:
        if frame is None:
            return
        ok, _reason = validate_frame(frame, clock())
        if not ok:
            return
        try:
            detection = star.scan(frame.image, ts=clock(), seq=frame.seq, frame_ts=frame.ts)
        except Exception:
            return
        if detection.triggered and interrupts.triggering_now() is None:
            ref = route_ref or {}
            pose = resolve_star_pose(None, locator, ref.get("region", ""))
            payload = prepare_star_payload(_star_payload(detection, frame, clock), pose=pose,
                                           route_id=ref.get("id", ""), route_name=ref.get("name", ""),
                                           db_path=db_path, frame=getattr(frame, "image", None))
            if not ref.get("silent"):
                interrupts.request(InterruptPriority.SHINY_FOUND, "星彩出现", payload)
            notify(payload)
    return hook

def _star_hook(hub, star, interrupts, clock, notify, *, locator=None, route_ref=None, db_path=None, egg=None):
    """Global shiny guard for route/boss tasks; records the current map position & coverage."""
    last_seq = -1
    pending_eggs = None
    last_cov_at = float("-inf")
    last_cov_pose: tuple[str, float, float] | None = None

    def hook(ctx, *, frame=None) -> None:
        nonlocal last_seq, pending_eggs, last_cov_at, last_cov_pose
        frame = frame if frame is not None else hub.latest()
        now = clock()
        fresh = frame is not None and frame.seq > last_seq and validate_frame(frame, now)[0]
        if fresh:
            last_seq = frame.seq
        # Auto-record exploration coverage onto map_coverage whenever running route/shiny
        if db_path and now - last_cov_at >= 2.0:
            ref = route_ref or {}
            cov_pose = resolve_star_pose(ctx, locator, ref.get("region", ""))
            if cov_pose and cov_pose[0] in ("xysg", "fls", "xll"):
                if (
                    last_cov_pose is None
                    or cov_pose[0] != last_cov_pose[0]
                    or math.hypot(cov_pose[1] - last_cov_pose[1], cov_pose[2] - last_cov_pose[2]) >= 45.0
                ):
                    last_cov_at = now
                    if append_map_coverage_stroke(db_path, cov_pose[0], cov_pose[1], cov_pose[2]):
                        last_cov_pose = cov_pose
        if egg is not None:
            scores = egg.scan_all(frame.image, now) if fresh else []
            if scores:
                pending_eggs = (now, time.time(), scores)
            if pending_eggs is not None:
                seen_at, detected_at, scores = pending_eggs
                if now - seen_at > 2.0:
                    pending_eggs = None
                else:
                    ref = route_ref or {}
                    pose = resolve_star_pose(ctx, locator, ref.get("region", ""))
                    if pose and pose[0] != "unknown":
                        pending_eggs = None
                        for slot, score in enumerate(scores, 1):
                            prefix = "egg:" if slot == 1 else f"egg:{slot}:"
                            payload = prepare_star_payload(
                                {"kind": "egg", "score": score, "screenCount": len(scores)}, pose=pose,
                                route_id=prefix + ref.get("id", ""), route_name=ref.get("name", ""),
                                db_path=db_path, detected_at=detected_at)
                            if payload.get("duplicate"):
                                continue
                            notify(payload)
        if not fresh:
            return
        if star is None:
            return
        ref = route_ref or {}
        pose = resolve_star_pose(ctx, locator, ref.get("region", ""))
        try:
            detection = star.scan(frame.image, ts=clock(), seq=frame.seq, frame_ts=frame.ts, pose=pose)
        except TypeError:
            detection = star.scan(frame.image, ts=clock(), seq=frame.seq, frame_ts=frame.ts)
        except Exception:
            return
        if detection.triggered and interrupts.triggering_now() is None:
            peaks = list(getattr(detection, "peaks", ()) or ()) or [(detection.score or 0.0, detection.full_x, detection.full_y)]
            for slot_i, (p_score, px, py) in enumerate(peaks, 1):
                rid = ref.get("id", "") if slot_i == 1 else f"shiny:{slot_i}:{ref.get('id', '')}"
                base = _star_payload(detection, frame, clock)
                base.update(score=p_score, x=px, y=py, screenCount=len(peaks))
                payload = prepare_star_payload(
                    base, pose=pose, route_id=rid, route_name=ref.get("name", ""),
                    db_path=db_path, frame=getattr(frame, "image", None),
                )
                if payload.get("duplicate"):
                    continue
                if slot_i == 1 and not ref.get("silent"):
                    interrupts.request(InterruptPriority.SHINY_FOUND, "星彩出现", payload)
                try:
                    notify(payload)
                except Exception:
                    pass
    return hook

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    clock = time.monotonic
    legacy_control = (args.control_mode == "legacy" or os.getenv("APTOOLS_LEGACY_ROUND005") == "1")
    use_round005 = not legacy_control
    algorithm = "round005-v2.0" if use_round005 else "legacy-pre-round005"
    store = ConfigStore(args.config_dir) if args.config_dir else ConfigStore()
    core_cfg = store.load("core")
    tasks_cfg = store.load("tasks")
    nav_cfg = store.load("navigation")
    combat_cfg = store.load("combat")
    star_cfg = store.load("star")
    session_cfg = core_cfg["session"]
    task_ref: list = []
    star_run = StarRunSession()
    route_ref = {"silent": args.task == "route", "id": "", "name": "", "region": args.region or ""}
    stop_event = threading.Event()
    bridge: SessionBridge | None = None
    backend: InputBackend | None = None
    raw_backend: InputBackend | None = None
    hub: CaptureHub | None = None
    locator = None
    checkpoints: CheckpointStore | None = None
    session: ExplorationSession | None = None
    session_id = args.session_id or f"{args.task}-{int(time.time() * 1000)}"
    heartbeat_done = threading.Event()
    log_file = Path(args.log_file) if args.log_file else None
    def log(level: str, message: str, /, **fields) -> None:
        # Route events also carry their own message and escape level.
        if "level" in fields:
            fields["escapeLevel"] = fields.pop("level")
        if "message" in fields:
            message = str(fields.pop("message") or message)
        fields.setdefault("sessionId", session_id)
        fields.setdefault("algorithm", algorithm)
        if "ev" in fields and "phase" not in fields:
            fields["phase"] = fields.get("ev")
        record = {"type": "log", "level": level, "message": message, "ts": time.time(), **fields}
        if log_file is not None:
            try:
                log_file.parent.mkdir(parents=True, exist_ok=True)
                with log_file.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            except Exception:
                pass
        if bridge is not None:
            bridge.send(record)
    alerts_enabled = bool(tasks_cfg["shiny"].get("alert_sound", True))
    def notify(payload: dict) -> None:
        if payload.get("kind") == "egg":
            log("info", "已记录奇波蛋发现位置", ev="map_marker", marker=payload)
            return
        if payload.get("duplicate"):
            return
        recorded = star_run.record(payload)
        payload["taskType"] = args.task
        base_rname = str(payload.get("routeName") or route_ref.get("name") or "自动任务").strip()
        source_tag = "[刷闪完成]" if args.task == "shiny" else "[扫图]"
        tagged_rname = base_rname if base_rname.startswith(("[刷闪完成]", "[扫图]")) else f"{source_tag} {base_rname}"
        if args.task in ("route", "shiny") and payload.get("evidencePath"):
            try:
                cap = {
                    "filePath": payload["evidencePath"],
                    "gameDay": payload.get("gameDay") or "",
                    "region": str(payload.get("region") or route_ref.get("region") or "xysg"),
                    "markerCount": 1,
                    "routeName": f"{tagged_rname} · 星彩证据截图",
                    "createdAt": payload.get("detectedAt") or "",
                }
                log("info", "已截取星彩局部证据小图并写入星彩日历", snapshot=cap)
                if bridge is not None:
                    bridge.send({"type": "star_snapshot", **cap})
            except Exception as exc:
                log("warn", f"星彩证据事件发送失败 {exc}")
        if args.task == "route":
            if recorded:
                log("info", f"发现星彩并已标记 ({payload['mapX']:.0f}, {payload['mapY']:.0f})，继续跑图", ev="map_marker", marker=payload)
            return
        _emit_stdout({"type": "alert", "kind": "shiny_found", **payload})
        log("warn", str(payload.get("message", "发现星彩")), payload=payload)
        if bridge is not None and not (task_ref and isinstance(task_ref[0], AutoShinyTask)):
            bridge.send_alert("shiny_found", **{k: v for k, v in payload.items() if k != "kind"})
        if alerts_enabled:
            threading.Thread(target=_beep, args=(int(tasks_cfg["shiny"].get("alert_repeat", 3)),), daemon=True).start()
    try:
        if args.pipe:
            bridge = SessionBridge(pipe_name=args.pipe, config=core_cfg)
            try:
                bridge.connect()
            except Exception as exc:
                sys.stderr.write(f"无法连接宿主通道: {exc}\n")
                return 4
        hwnd = args.hwnd or (0 if args.replay_dir else (find_game_window() or 0))
        if use_round005:
            data_root = (Path(args.db_path).parent if args.db_path else (ROOT / "logs"))
            try:
                cleanup_runtime_storage(data_root)
            except Exception:
                pass
            evidence_path = log_file.with_suffix(".events.jsonl") if log_file is not None else (data_root / "automation_logs" / f"{session_id}.events.jsonl")
            budget_path = data_root / "automation" / "round005_retry_budget.json"
            try:
                session = ExplorationSession(session_id, args.task, window_id=hwnd or None, clock=clock,
                                             evidence_path=evidence_path, budget_path=budget_path)
            except WindowBusyError as exc:
                sys.stderr.write(f"{exc}\n")
                return 6
        keymap = {str(k): int(v) for k, v in combat_cfg["keymap"].items()}
        if args.dry_run:
            backend = DryRunInputBackend(keymap, tap_hold=core_cfg["keyguard"]["default_tap_hold_ms"] / 1000.0,
                                         max_pressed=core_cfg["keyguard"]["max_pressed_keys"])
        elif args.input_backend == "background":
            if not hwnd:
                sys.stderr.write("窗口级软后台需要有效的游戏窗口\n")
                return 4
            backend = BackgroundInputBackend(hwnd, keymap, send_message=args.send_message,
                                             tap_hold=core_cfg["keyguard"]["default_tap_hold_ms"] / 1000.0,
                                             max_pressed=core_cfg["keyguard"]["max_pressed_keys"])
        else:
            backend = ForegroundInputBackend(keymap, tap_hold=core_cfg["keyguard"]["default_tap_hold_ms"] / 1000.0,
                                             max_pressed=core_cfg["keyguard"]["max_pressed_keys"])
        if not args.replay_dir and not hwnd and not args.dry_run:
            sys.stderr.write("未找到游戏窗口，可使用 --hwnd 指定\n")
            return 4
        if hwnd:
            backend.set_target_hwnd(hwnd)
        raw_backend = backend
        if session is not None:
            backend = session.bind_input(raw_backend, owner="task", priority=0)
        interrupts = InterruptManager(clock=clock)
        interrupts.add_listener(InterruptPriority.EMERGENCY_STOP, lambda _req: backend.emergency_stop())
        interrupts.add_listener(InterruptPriority.SHINY_FOUND, lambda _req: backend.emergency_stop())
        if args.replay_dir:
            source = ReplayFrameSource(Path(args.replay_dir), clock=clock)
        else:
            source = WgcFrameSource(hwnd, clock=clock)
        blackbox_dir = (Path(args.db_path).parent if args.db_path else (ROOT / "logs")) / "automation_blackbox"
        hub = CaptureHub(source, config=core_cfg, blackbox_dir=blackbox_dir, clock=clock,
                         state_provider=lambda: task_ref[0].hfsm.stack() if task_ref else [])
        checkpoints = CheckpointStore(args.db_path or None)
        star = None
        try:
            from engine.automation.perception.star_service import StarService
            prod_star_cfg = {**star_cfg, "structure_review": True, "party_number_exclusion": True}
            star = StarService(prod_star_cfg, clock=clock)
        except Exception as exc:
            log("warn", f"星彩识别暂不可用: {exc}")
        ocr = None
        try:
            from engine.automation.perception.ocr_service import OcrService
            ocr = OcrService()
        except Exception:
            ocr = None
        maps_dir = Path(args.maps_dir) if args.maps_dir else (ROOT / "engine" / "maps_cache")
        locator = None
        try:
            from engine.automation.perception.locator_service import LocatorService
            locator = LocatorService(maps_dir=maps_dir, clock=clock)
        except Exception as exc:
            log("warn", f"定位服务暂不可用: {exc}")
        if args.task == "record":
            if bridge is None:
                sys.stderr.write("分段录制需要宿主控制通道\n")
                return 4
            if locator is None:
                sys.stderr.write("定位服务不可用，无法录制路线\n")
                return 5
            bridge.on("stop", lambda _msg: stop_event.set())
            bridge.on("emergency_stop", lambda _msg: (stop_event.set(), backend.emergency_stop()))
            dest = Path(args.routes_file) if args.routes_file else ((Path(args.db_path).parent if args.db_path else ROOT / "logs") / "automation" / "routes.json")
            seed = Path(args.seed_routes_file) if args.seed_routes_file else store.config_dir / "routes.json"
            hub.start()
            bridge.send_status("recording", task="record", routeId=args.route_id, heartbeat=True, sessionId=args.session_id)
            def record_heartbeat() -> None:
                interval = float(session_cfg["heartbeat_interval_sec"])
                while not heartbeat_done.wait(interval):
                    if bridge is not None and bridge.connected:
                        bridge.send_status("recording", task="record", heartbeat=True, fps=hub.stats()["fps"], sessionId=args.session_id)
                        try:
                            jpeg = hub.latest_jpeg(max_long_side=640, quality=int(session_cfg["pip_jpeg_quality"]))
                            if jpeg:
                                bridge.send_pip(jpeg)
                        except Exception:
                            pass
            threading.Thread(target=record_heartbeat, name="record-heartbeat", daemon=True).start()
            code = run_record_session(
                hub=hub, locator=locator, bridge=bridge, tasks_cfg=tasks_cfg, nav_cfg=nav_cfg,
                route_id=args.route_id or f"route_{int(time.time())}", route_name=args.route_name,
                route_type=args.route_type or "route", region=args.region or None, routes_path=dest, seed_path=seed,
                stop_event=stop_event, hwnd=int(hwnd or 0), timeout_sec=(args.timeout or 28800.0), log=log,
            )
            _emit_stdout({"type": "result", "task": "record", "status": "finished" if code == 0 else "error"})
            return code
        mount_controller = MountController(
            hub, backend, interrupts=interrupts, nav_config=nav_cfg, clock=clock, sleep=time.sleep,
            on_event=lambda ev, fields: log("info", f"坐骑:{ev}", ev=ev, **fields),
        )
        if star is not None:
            mount_controller.frame_hook = _mount_star_hook(
                star, interrupts, clock, notify, locator=locator, route_ref=route_ref, db_path=args.db_path or None)
        teleport_service = None
        refresh_legacy_service = None
        if not args.dry_run and not args.replay_dir:
            if use_round005:
                teleport_service = TeleportController(
                    hub=hub, backend=backend, ocr=ocr, config=tasks_cfg, interrupts=interrupts, clock=clock,
                    sleep=time.sleep, locator=locator, session=session,
                    on_event=lambda stage, fields: log("info", f"起点传送：{fields.get('phaseText', stage)}",
                                                       stage=stage, fields=fields,
                                                       reason=fields.get("reason", ""),
                                                       nextStep=fields.get("nextStep", "")),
                )
                # Line-refresh is a separate UI action; it shares the same backend/KeyGuard and hub.
                refresh_legacy_service = MapTeleportService(
                    hub=hub, backend=backend, ocr=ocr, config=tasks_cfg, interrupts=interrupts, clock=clock,
                    sleep=time.sleep)
            else:
                teleport_service = MapTeleportService(
                    hub=hub, backend=backend, ocr=ocr, config=tasks_cfg, interrupts=interrupts, clock=clock,
                    sleep=time.sleep, on_event=lambda stage, fields: log("info", f"地图传送：{stage}", stage=stage, fields=fields),
                )
                refresh_legacy_service = teleport_service
        def make_beacon_handler(region: str, beacon_id: str | None = None, choice: str | None = None):
            def handler(pose):
                if teleport_service is None:
                    log("info", "演练模式：跳过信标传送", region=region, beaconId=beacon_id)
                    return TeleportOutcome(False, "dry_run", "dry_run")
                if use_round005:
                    return teleport_service.teleport(region, choice=choice if choice is not None else (beacon_id or "route"),
                                                     default_id=beacon_id, pose=pose)
                return teleport_service.teleport_to_nearest_beacon(pose, region, beacon_id=beacon_id)
            return handler
        def boss_start_handler(pose, route):
            if teleport_service is None:
                log("info", "演练模式：跳过起始信标传送", anchor=route.start_teleport_id)
                return TeleportOutcome(False, "dry_run", "dry_run")
            if use_round005:
                return teleport_service.teleport(route.region, choice=getattr(route, "start_choice", "route") or "route",
                                                 default_id=route.start_teleport_id, pose=pose)
            return teleport_service.teleport_to_nearest_beacon(pose, route.region, beacon_id=route.start_teleport_id)
        def boss_transport_handler(boss_name: str):
            if teleport_service is None:
                log("info", "演练模式：跳过首领追踪传送", boss=boss_name)
                return TeleportOutcome(False, "dry_run", "dry_run")
            if use_round005:
                catalog = default_anchor_catalog()
                for candidate_region in ("xysg", "fls", "xll"):
                    if catalog.lookup(candidate_region, boss_name) is not None:
                        return teleport_service.teleport(candidate_region, choice=boss_name, default_id=boss_name)
                return TeleportOutcome(False, "beacon_missing", "select_boss", detail=boss_name)
            return teleport_service.track_and_teleport_boss(boss_name)
        def refresh_handler() -> bool:
            if refresh_legacy_service is None:
                log("info", "演练模式：跳过切线刷新")
                return False
            return refresh_legacy_service.refresh_line()
        user_routes = Path(args.routes_file) if args.routes_file else ((Path(args.db_path).parent / "automation" / "routes.json") if args.db_path else None)
        packaged_routes = store.config_dir / "routes.json"
        routes_file = user_routes if (user_routes is not None and user_routes.is_file()) else packaged_routes
        route_id = args.route_id
        if args.task == "shiny":
            route_id = route_id or tasks_cfg["shiny"]["default_route_id"]
        if args.task in ("route", "shiny"):
            if not route_id:
                route_id = load_routes(routes_file)["routes"][0]["id"]
            route = resolve_route_by_id(
                route_id,
                routes_file,
                fallback_routes_file=packaged_routes if routes_file != packaged_routes else None,
            )
            if route is None:
                sys.stderr.write(f"路线不存在: {route_id}\n")
                return 4
            if args.mount_mode:
                for seg in route.segments:
                    seg.mode = args.mount_mode
                log("info", f"已强制设置移动方式：{args.mount_mode}")
            start_arg = (args.start_teleport_id or "").strip()
            start_choice = "route"
            if start_arg and start_arg.lower() not in ("route", "default"):
                if start_arg.lower() == "none":
                    route.start_teleport_id = None
                    route.start_teleport_steps = []
                    start_choice = "none"
                    log("info", "已设置为不传送，原地直接开跑")
                else:
                    route.start_teleport_id = start_arg
                    route.is_v2 = True
                    start_choice = start_arg
                    log("info", f"已指定起始传送点：{start_arg}")
            if start_choice != "none" and not route.start_teleport_id and not route.start_teleport_steps:
                seg0_tp = getattr(route.segments[0], "teleport_id", None) if route.segments else None
                if seg0_tp:
                    route.start_teleport_id = str(seg0_tp)
                elif teleport_service is not None and route.region:
                    from engine.automation.core.teleport_support import pick_region_entry_beacon
                    first_xy = (route.waypoints[0].x, route.waypoints[0].y) if route.waypoints else None
                    picked_id = pick_region_entry_beacon(route.region, first_xy)
                    if picked_id:
                        route.start_teleport_id = str(picked_id)
                        start_choice = str(picked_id)
            route.start_choice = start_choice
            if locator is None and not args.replay_dir:
                sys.stderr.write("定位服务不可用，无法跟随路线\n")
                return 5
            route_ref.update({"id": route.id, "name": route.name, "region": route.region,
                              "algorithm": algorithm, "startChoice": start_choice})
            beacon_handler = (make_beacon_handler(route.region, route.start_teleport_id, route.start_choice)
                              if (route.start_teleport_id and start_choice != "none") else None)
            if route.start_teleport_id and teleport_service is not None and start_choice != "none":
                start_handler = make_beacon_handler(route.region, route.start_teleport_id, start_choice)
            elif route.start_teleport_steps and start_choice != "none":
                def start_handler(_pose, _steps=list(route.start_teleport_steps)):
                    if args.dry_run or args.replay_dir:
                        log("info", f"演练模式：跳过录制传送回放（{len(_steps)} 步）")
                        return TeleportOutcome(False, "dry_run", "recorded_macro")
                    outcome = replay_teleport_steps(
                        _steps, backend=backend, hub=hub, interrupts=interrupts,
                        clock=clock, sleep=time.sleep,
                        on_event=lambda ev, fields: log("info", f"回放起始传送：第 {fields.get('index')}/{fields.get('total')} 步（{fields.get('kind')}）", ev=ev, **fields),
                    )
                    if use_round005 and outcome.ok:
                        first = route.waypoints[0]
                        outcome.beacon = {"x": first.x, "y": first.y, "name": "录制起点", "region": route.region}
                        log("info", "录制传送已回放，正在核对实际落点")
                    return outcome
            else:
                from engine.automation.core.teleport_support import pick_region_entry_beacon
                fallback_id = None
                if teleport_service is not None and route.region:
                    first_xy = (route.waypoints[0].x, route.waypoints[0].y) if route.waypoints else None
                    fallback_id = pick_region_entry_beacon(route.region, first_xy)
                start_handler = (
                    make_beacon_handler(route.region, fallback_id, fallback_id)
                    if fallback_id
                    else None
                )
            def segment_beacon_handler(beacon_id: str, pose):
                if teleport_service is None:
                    log("info", "演练模式：跳过分段传送", region=route.region, beaconId=beacon_id)
                    return TeleportOutcome(False, "dry_run", "dry_run")
                if use_round005:
                    return teleport_service.teleport(route.region, choice=beacon_id, default_id=beacon_id, pose=pose)
                return teleport_service.teleport_to_nearest_beacon(pose, route.region, beacon_id=beacon_id)
            from engine.automation.perception.egg_marker import EggMarker
            try:
                egg = EggMarker()
            except Exception as exc:
                egg = None
                log("warn", f"奇波蛋标记检测暂不可用：{exc}")
            egg_hook = _star_hook(hub, None, interrupts, clock, notify, locator=locator,
                                  route_ref=route_ref, db_path=args.db_path or None, egg=egg)
            bg_marker_hooks: list = [egg_hook]
            if args.task == "shiny":
                def shiny_refresh_handler() -> bool:
                    if (args.shiny_mode == "clear" or any(getattr(s, "action", "") == "scan_and_fight" for s in (route.segments or ()))) and start_handler is not None:
                        log("info", "本轮清图完成，正在传送回起点信标刷新怪物并开始下一轮", beaconId=route.start_teleport_id)
                        outcome = start_handler(None)
                        return bool(getattr(outcome, "ok", outcome))
                    return refresh_handler()

                task_ref.append(AutoShinyTask(hub=hub, locator=locator, backend=backend, route=route, star=star,
                                              notify=notify, config=tasks_cfg, nav_config=nav_cfg,
                                              pre_tick_hook=None,
                                              checkpoints=checkpoints, bridge=bridge, interrupts=interrupts,
                                              clock=clock, sleep=time.sleep, teleport_handler=beacon_handler,
                                              start_teleport_handler=start_handler,
                                              beacon_teleport_handler=segment_beacon_handler,
                                              mount_controller=mount_controller,
                                              refresh_handler=shiny_refresh_handler, mode=args.shiny_mode or None,
                                              finish_on_shiny=bool(tasks_cfg["shiny"].get("finish_on_shiny", True)),
                                              class_slots_raw=args.class_slots or "auto,auto,auto",
                                              ocr=ocr, session=session,
                                              control_v2=use_round005,
                                              on_event=lambda ev, fields: log("info", str(fields.get("message") or f"刷闪:{ev}"), ev=ev, **fields)))
            else:
                from engine.automation.core.route_combat import RouteCombatHandler
                star_hook = _star_hook(hub, star, interrupts, clock, notify, locator=locator,
                                       route_ref=route_ref, db_path=args.db_path or None)
                bg_marker_hooks.append(star_hook)
                route_combat = RouteCombatHandler(
                    hub=hub, backend=backend, ocr=ocr,
                    class_slots_raw=args.class_slots or "auto,auto,auto",
                    clock=clock, sleep=time.sleep, session=session,
                    on_event=lambda ev, fields: log("info", f"跑图战斗:{ev}", ev=ev, **fields),
                )

                from engine.automation.tasks.explorer_route import ExplorerRouteTask, is_explorer_fly_route
                use_explorer_fly = (
                    args.task == "route"
                    and use_round005
                    and os.getenv("APTOOLS_LEGACY_ROUTE_FOLLOW") != "1"
                    and is_explorer_fly_route(route, mount_mode=args.mount_mode or "")
                )
                if use_explorer_fly:
                    task_ref.append(ExplorerRouteTask(
                        hub=hub, locator=locator, backend=backend, route=route, config=tasks_cfg,
                        nav_config=nav_cfg, checkpoints=checkpoints, bridge=bridge,
                        interrupts=interrupts, clock=clock, sleep=time.sleep,
                        hold_on_interrupt=True, pre_tick_hook=None,
                        teleport_handler=beacon_handler, start_teleport_handler=start_handler,
                        beacon_teleport_handler=segment_beacon_handler,
                        mount_controller=mount_controller,
                        route_combat_handler=route_combat,
                        routes_path=str(routes_file),
                        on_event=lambda ev, fields: log("info", str(fields.get("message") or f"跑图:{ev}"), ev=ev, **fields),
                        task_name="自动跑图",
                    ))
                else:
                    task_ref.append(AutoRouteTask(hub=hub, locator=locator, backend=backend, route=route, config=tasks_cfg,
                                                  nav_config=nav_cfg, checkpoints=checkpoints, bridge=bridge,
                                                  interrupts=interrupts, clock=clock, sleep=time.sleep,
                                                  hold_on_interrupt=True, pre_tick_hook=None,
                                                  teleport_handler=beacon_handler, start_teleport_handler=start_handler,
                                                  beacon_teleport_handler=segment_beacon_handler,
                                                  mount_controller=mount_controller, control_v2=use_round005,
                                                  route_combat_handler=route_combat,
                                                  routes_path=str(routes_file),
                                                  on_event=lambda ev, fields: log("info", str(fields.get("message") or f"跑图:{ev}"), ev=ev, **fields),
                                                  task_name="自动跑图" if args.task == "route" else "自动刷闪"))
            mount_star_hook = mount_controller.frame_hook

            def mount_marker_hook(frame):
                egg_hook(None, frame=frame)
                if mount_star_hook is not None:
                    mount_star_hook(frame)

            mount_controller.frame_hook = mount_marker_hook
        else:
            queue = None
            if args.queue:
                queue = parse_boss_queue(args.queue)
            hook = _star_hook(hub, star, interrupts, clock, notify, locator=locator, route_ref=route_ref, db_path=args.db_path or None) if star is not None else None
            slots = [s.strip() for s in args.class_slots.split(",") if s.strip()] if args.class_slots else None
            task_ref.append(AutoBossTask(hub=hub, backend=backend, locator=locator if locator is not None else None,
                                         ocr=ocr, config=tasks_cfg, nav_config=nav_cfg, routes_path=str(routes_file),
                                         checkpoints=checkpoints, bridge=bridge, interrupts=interrupts,
                                         queue=queue, class_slots=slots, clock=clock, sleep=time.sleep,
                                         hold_on_interrupt=True, pre_tick_hook=hook,
                                         boss_teleport=boss_transport_handler, mount_controller=mount_controller,
                                         start_teleport_handler=boss_start_handler, control_v2=use_round005,
                                         on_event=lambda ev, fields: log("info", f"Boss:{ev}", ev=ev, **fields)))
        task = task_ref[0]
        if session is not None:
            try:
                task.lease_touch = session.touch
            except Exception:
                pass
        if bridge is not None:
            def on_takeover(_msg):
                if hasattr(task, "takeover"):
                    task.takeover()
                else:
                    backend.emergency_stop()
            def on_resume(_msg):
                if hasattr(task, "resume"):
                    task.resume()
                else:
                    interrupts.clear(InterruptPriority.SHINY_FOUND)
                    if star is not None:
                        star.clear_alert()
            bridge.on("takeover", on_takeover)
            bridge.on("resume", on_resume)
            bridge.on("set_fps", lambda msg: hub.set_target_fps(float(msg.get("fps", core_cfg["capture"]["background_fps"]))))
            bridge.on("stop", lambda _msg: (interrupts.request(InterruptPriority.EMERGENCY_STOP, "宿主停止"), stop_event.set()))
            bridge.on("emergency_stop", lambda _msg: (interrupts.request(InterruptPriority.EMERGENCY_STOP, "宿主急停"), stop_event.set()))
        def heartbeat() -> None:
            interval = float(session_cfg["heartbeat_interval_sec"])
            while not heartbeat_done.wait(interval):
                if bridge is not None and bridge.connected:
                    stack = task.hfsm.stack()
                    progress = {}
                    navigator = getattr(task, "navigator", None)
                    if navigator is not None and getattr(task, "route", None) is not None:
                        progress = {"round": navigator.rounds_completed + 1, "waypoint": navigator.index,
                                    "totalWaypoints": len(task.route.waypoints)}
                    bridge.send_status(stack[-1] if stack else "starting", task=args.task, heartbeat=True,
                                       stateStack=stack, fps=hub.stats()["fps"], sessionId=args.session_id, **progress)
                    try:
                        jpeg = hub.latest_jpeg(max_long_side=640, quality=int(session_cfg["pip_jpeg_quality"]))
                        if jpeg:
                            bridge.send_pip(jpeg)
                    except Exception:
                        pass
        heartbeat_thread = threading.Thread(target=heartbeat, name="automation-heartbeat", daemon=True)
        heartbeat_thread.start()
        hub.start()
        if args.task == "route" and os.getenv("APTOOLS_ROUTE_PREVIEW") == "1":
            log("info", "跑图预览：已启用贴线跟随" if task.navigator._recorded_walk else "跑图预览：当前路线使用常规跟随")
        log("info", "新版探索控制已启用" if use_round005 else "旧版对照控制已启用",
            controlMode="round005" if use_round005 else "legacy", algorithm=algorithm, sessionId=session_id)
        log("info", f"任务启动: task={args.task} route={route_id} routesFile={routes_file} hwnd={hwnd}")
        if not args.dry_run and not args.replay_dir and args.input_backend != "background" and hwnd and sys.platform == "win32":
            try:
                import ctypes as _ct
                _u32 = _ct.WinDLL("user32", use_last_error=True)
                _k32 = _ct.WinDLL("kernel32", use_last_error=True)
                if _u32.IsIconic(hwnd):
                    _u32.ShowWindow(hwnd, 9)
                fg = _u32.GetForegroundWindow()
                fg_tid = _u32.GetWindowThreadProcessId(fg, None) if fg else 0
                cur_tid = _k32.GetCurrentThreadId()
                attached = bool(fg_tid and fg_tid != cur_tid and _u32.AttachThreadInput(cur_tid, fg_tid, True))
                try:
                    _u32.BringWindowToTop(hwnd)
                    _u32.SetForegroundWindow(hwnd)
                finally:
                    if attached:
                        _u32.AttachThreadInput(cur_tid, fg_tid, False)
                time.sleep(0.20)
            except Exception as exc:
                log("warn", f"切前台失败: {exc}")
        if args.fresh_start and checkpoints is not None and hasattr(task, "task_id"):
            try:
                checkpoints.clear(task.task_id)
                log("info", "已清除旧断点，将从第 1 个路点重新开始")
            except Exception:
                pass
        if bridge is not None:
            bridge.send_status("starting", task=args.task, sessionId=args.session_id, routeId=route_id, queue=getattr(task, "queue", None))
        team_stop = threading.Event()
        if args.task in ("route", "shiny"):
            def _bg_marker_loop() -> None:
                while not team_stop.wait(0.08):
                    if stop_event.is_set():
                        break
                    ctx_now = getattr(task, "_current_ctx", None)
                    for fn in bg_marker_hooks:
                        try:
                            fn(ctx_now)
                        except Exception:
                            pass
            threading.Thread(target=_bg_marker_loop, name="bg-marker-scan", daemon=True).start()
        if args.auto_switch_team and backend is not None:
            log("info", "已开启自动切人（每秒按 1→2→3 循环）")
            def _team_switch_loop() -> None:
                slots = ("1", "2", "3")
                idx = 0
                active_states = {"follow", "combat", "segment_action", "approach", "loot"}
                while not team_stop.wait(1.0):
                    if stop_event.is_set() or interrupts.triggering_now() is not None:
                        continue
                    hfsm = getattr(task, "hfsm", None)
                    cur_state = getattr(hfsm, "current_state", None) or getattr(hfsm, "current", None)
                    if cur_state not in active_states:
                        continue
                    try:
                        backend.tap_key(slots[idx])
                        idx = (idx + 1) % len(slots)
                    except Exception:
                        pass
            threading.Thread(target=_team_switch_loop, name="auto-switch-team", daemon=True).start()
        try:
            if args.task == "boss":
                result = task.run(timeout_sec=(args.timeout or None), stop_event=stop_event)
            else:
                result = task.run(max_rounds=args.max_rounds or None, timeout_sec=(args.timeout or None), stop_event=stop_event)
        finally:
            team_stop.set()
        if args.task in ("route", "shiny") and star_run.markers:
            try:
                count = settle_route(args.db_path, args.session_id or result.task_id, star_run.markers)
                if count:
                    log("info", f"已计入星彩日历 {count} 次")
            except Exception as exc:
                log("warn", f"星彩日历写入失败 {exc}")
        if args.task in ("route", "shiny", "boss"):
            try:
                snapshot_cfg = tasks_cfg.get("star_snapshot") or {}
                snap_dir = (Path(args.db_path).parent / "star_snapshots") if args.db_path else default_snapshot_dir()
                raw_snap_route = str(route_ref.get("name", "") or "").strip()
                snap_tag = "[刷闪完成]" if args.task == "shiny" else ("[扫图]" if args.task == "route" else "")
                snap_route_label = (
                    raw_snap_route
                    if (not snap_tag or raw_snap_route.startswith(("[刷闪完成]", "[扫图]")))
                    else f"{snap_tag} {raw_snap_route or '自动任务'}".strip()
                )
                snap = save_run_snapshot(star_run, task, auto_save=bool(snapshot_cfg.get("auto_save", False)),
                                         finished=(result.status == "finished"), output_dir=snap_dir,
                                         route_name=snap_route_label, region=route_ref.get("region", ""))
                if snap:
                    log("info", "星彩地图快照已保存", snapshot=snap)
                    if bridge is not None:
                        bridge.send({"type": "star_snapshot", **snap})
            except Exception as exc:
                log("warn", f"保存星彩地图快照失败: {exc}")
        if result.status not in ("finished", "stopped", "emergency_stop", "interrupted") and hub is not None:
            try:
                latest_f = hub.latest()
                fail_root = (Path(args.db_path).parent / "failure_snapshots") if args.db_path else None
                snap_p = FailureScreenshotStore(fail_root).save(
                    getattr(latest_f, "image", None), args.task, result.status, detail=str(result.detail or ""),
                )
                if snap_p is not None:
                    log("warn", f"已自动留存失败现场截图: {snap_p.name}", failureSnapshot=str(snap_p))
            except Exception:
                pass
        output = {"type": "result", "task": args.task, "status": result.status, "roundsCompleted": result.rounds_completed,
                  "ticks": result.ticks, "elapsedSec": result.elapsed_sec, "taskId": result.task_id, "detail": result.detail,
                  "stats": hub.stats()}
        _emit_stdout(output)
        log("info", f"任务结束: {result.status}", result=output)
        if bridge is not None:
            bridge.send({"type": "result", **output})
        return 0 if result.status == "finished" else (2 if result.status in ("emergency_stop", "stopped", "interrupted") else 3)
    except Exception as exc:
        if hub is not None:
            try:
                latest_f = hub.latest()
                fail_root = (Path(args.db_path).parent / "failure_snapshots") if args.db_path else None
                FailureScreenshotStore(fail_root).save(
                    getattr(latest_f, "image", None), args.task, type(exc).__name__, detail=str(exc),
                )
            except Exception:
                pass
        import traceback
        traceback.print_exc(file=sys.stderr)
        _emit_stdout({"type": "error", "message": str(exc)})
        if bridge is not None:
            bridge.send({"type": "error", "message": str(exc)})
        return 1
    finally:
        heartbeat_done.set()
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        if backend is not None:
            try:
                backend.close()
            except Exception:
                pass
        if hub is not None:
            try:
                hub.stop()
            except Exception:
                pass
        if locator is not None:
            try:
                locator.close()
            except Exception:
                pass
        if bridge is not None:
            try:
                bridge.close()
            except Exception:
                pass
        if checkpoints is not None:
            try:
                checkpoints.close()
            except Exception:
                pass
if __name__ == "__main__":
    raise SystemExit(main())
