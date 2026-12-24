"""Runtime host for the in-game segmented route recorder (started via `--task record`)."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Callable

from .core.navigator import Route
from .core.route_recorder import RouteRecorder
from .core.teleport_macro import TeleportMacroRecorder


def _load_routes_file(path: Path, seed_path: Path) -> dict:
    target = path if path.is_file() else seed_path
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("routes"), list):
            data.setdefault("version", 1)
            data["canvas"] = 8192
            return data
    except Exception:
        pass
    return {"version": 1, "canvas": 8192, "routes": []}


def save_route_record(routes_path: Path, seed_path: Path, route: dict) -> dict:
    data = _load_routes_file(routes_path, seed_path)
    routes = [item for item in data["routes"] if item.get("id") != route.get("id")]
    routes.append(route)
    data["routes"] = routes
    data["version"] = 1
    data["canvas"] = 8192
    routes_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = routes_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(routes_path)
    return data


def run_record_session(
    *,
    hub: Any,
    locator: Any,
    bridge: Any,
    tasks_cfg: dict,
    nav_cfg: dict,
    route_id: str,
    route_name: str,
    route_type: str,
    region: str | None,
    routes_path: Path,
    seed_path: Path,
    stop_event: Any,
    hwnd: int = 0,
    timeout_sec: float = 28800.0,
    log: Callable[..., None] | None = None,
) -> int:
    if bridge is None:
        if log:
            log("error", "分段录制需要宿主控制通道")
        return 4
    existing = None
    data = _load_routes_file(routes_path, seed_path)
    for item in data["routes"]:
        if item.get("id") == route_id:
            try:
                existing = Route.from_dict(item)
            except Exception:
                existing = None
            break
    def _forward_recorder_event(event: str, fields: dict) -> None:
        # Only the throttled live trail goes out here; command replies use send_recorder().
        if event == "sample":
            bridge.send({"type": "recorder", "event": "sample", "task": "record", **fields})

    recorder = RouteRecorder(
        hub, locator, route_id=route_id, name=route_name or (existing.name if existing else "录制路线"),
        region=region or (existing.region if existing else None), route_type=route_type or (existing.type if existing else "route"),
        route=existing, nav_config=nav_cfg, config=nav_cfg.get("recorder", {}), use_thread=True,
        on_event=_forward_recorder_event,
    )
    import threading

    lock = threading.RLock()

    def send_recorder(event: str, **fields: Any) -> None:
        bridge.send({"type": "recorder", "event": event, "task": "record", **fields})

    tp_recorder = TeleportMacroRecorder(
        hwnd,
        on_step=lambda step: send_recorder("teleport_step", step=step),
    )

    def handle_command(message: dict) -> None:
        if message.get("cmd") != "record":
            return
        action = str(message.get("action", ""))
        payload = message.get("payload") or {}
        try:
            with lock:
                if action == "start_segment":
                    result = recorder.start_segment(str(payload.get("mode", "walk")), str(payload.get("action", "move")),
                                                    scan_dirs=payload.get("scanDirs"), timeout_sec=payload.get("timeoutSec"))
                    send_recorder("segment_started", **result)
                elif action == "finish_segment":
                    segment = recorder.finish_segment()
                    route = recorder.build_route()
                    updated = save_route_record(routes_path, seed_path, route)
                    send_recorder("segment_finished", segment=segment, route=route, routesFile=updated,
                                  quality=recorder.segment_quality(segment["index"]))
                elif action == "rerecord_segment":
                    if "index" not in payload:
                        raise ValueError("缺少要重录的分段序号")
                    result = recorder.rerecord_segment(int(payload["index"]), payload.get("mode"), payload.get("action"))
                    send_recorder("segment_started", rerecord=True, **result)
                elif action == "cancel_segment":
                    recorder.cancel_segment()
                    send_recorder("segment_cancelled")
                elif action == "record_altitude":
                    event = recorder.record_altitude_event(str(payload.get("kind", "climb")))
                    send_recorder("altitude_recorded", altitude=event)
                elif action == "start_teleport":
                    tp_recorder.start()
                    send_recorder("teleport_started")
                elif action == "finish_teleport":
                    steps = tp_recorder.stop()
                    if not steps:
                        raise ValueError("还没录到地图传送操作，请在游戏里按 M 打开地图、点击信标并点传送后再结束")
                    recorder.start_teleport_steps = steps
                    route_obj = None
                    if recorder._segments and recorder._active is None:
                        route_obj = recorder.build_route()
                        save_route_record(routes_path, seed_path, route_obj)
                    send_recorder("teleport_finished", steps=steps, route=route_obj)
                elif action == "clear_teleport":
                    if tp_recorder.active:
                        tp_recorder.stop()
                    recorder.start_teleport_steps = []
                    send_recorder("teleport_cleared")
                elif action == "build_route":
                    route = recorder.build_route()
                    updated = save_route_record(routes_path, seed_path, route)
                    send_recorder("route", route=route, routesFile=updated)
                elif action == "export_boss_preset":
                    boss_name = str(payload.get("bossName") or recorder.name)
                    preset = recorder.export_boss_preset(
                        boss_name=boss_name,
                        anchor=payload.get("anchor") if isinstance(payload.get("anchor"), dict) else None,
                    )
                    preset_path: str | None = None
                    if payload.get("save", True):
                        out_dir = Path(__file__).resolve().parents[1] / "boss_presets"
                        out_dir.mkdir(parents=True, exist_ok=True)
                        slug = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in str(payload.get("presetKey") or recorder.route_id))
                        target_file = out_dir / f"custom_{slug}.json"
                        tmp_file = target_file.with_suffix(".json.tmp")
                        tmp_file.write_text(json.dumps(preset, ensure_ascii=False, indent=2), encoding="utf-8")
                        tmp_file.replace(target_file)
                        preset_path = str(target_file)
                    send_recorder("boss_preset_exported", preset=preset, path=preset_path)
                elif action == "get_state":
                    send_recorder("state", segments=recorder.segments(), active=recorder._active is not None)
                else:
                    raise ValueError(f"未知录制指令: {action}")
        except Exception as exc:
            send_recorder("error", action=action, message=str(exc))

    bridge.on("record", handle_command)
    bridge.on("emergency_stop", lambda _msg: recorder.cancel_segment())
    bridge.on("stop", lambda _msg: recorder.cancel_segment())
    send_recorder("ready", routeId=route_id, routeName=recorder.name, existing=existing is not None)
    started = time.monotonic()
    try:
        while not stop_event.wait(0.1):
            if time.monotonic() - started >= float(timeout_sec):
                break
        return 0
    finally:
        try:
            if tp_recorder.active:
                tp_recorder.stop()
            if recorder._active is not None:
                recorder.cancel_segment()
        except Exception:
            pass
        send_recorder("stop", routeId=route_id)
