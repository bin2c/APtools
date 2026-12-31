"""Runtime host for the in-game segmented route recorder (started via `--task record`)."""

from __future__ import annotations

import ctypes
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable

from .core.config_schema import default_store
from .core.contracts import map_transform
from .core.navigator import Route
from .core.route_recorder import RouteRecorder
from .core.steering import SteeringController
from .core.teleport_macro import TeleportMacroRecorder
from .perception.heading import HeadingEstimator, camera_from_frame
from .perception.mount_vision import MountVision

_MODE_ZH = {"walk": "步行", "mount": "坐骑", "fly": "飞行"}
_ACTION_ZH = {
    "move": "赶路移动",
    "scan_only": "只环视",
    "scan_and_fight": "环视清怪",
    "collect": "开箱/采集",
    "boss_engage": "首领开战",
}


def _beep_async(freq: int, duration_ms: int = 75) -> None:
    if sys.platform != "win32" or os.environ.get("PYTEST_CURRENT_TEST"):
        return

    def _run() -> None:
        try:
            import winsound
            winsound.Beep(int(freq), int(duration_ms))
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def _chime_chest_valid_async() -> None:
    """Play a crisp ascending double-chime when the player enters [F] interact range of a chest spot."""
    if sys.platform != "win32" or os.environ.get("PYTEST_CURRENT_TEST"):
        return

    def _run() -> None:
        try:
            import winsound
            winsound.Beep(1318, 65)
            time.sleep(0.03)
            winsound.Beep(1760, 115)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def _load_chest_points(region: str | None) -> list[dict[str, Any]]:
    cfg_path = Path(__file__).resolve().parent / "config" / "chest_nodes.json"
    if not cfg_path.is_file():
        return []
    try:
        doc = json.loads(cfg_path.read_text(encoding="utf-8"))
        nodes = doc.get("nodes") or []
        if region:
            return [n for n in nodes if str(n.get("region")) == str(region)]
        return list(nodes)
    except Exception:
        return []


class _RecorderHudOverlay:
    """Crash-free, non-flickering recorder status emitter backed by the native Tauri task-hud.

    Previously spawned a layered tkinter.Tk() window on a background daemon thread, which caused
    fatal `Tcl_AsyncDelete` (`0x80000003` in `tcl86t.dll`) crashes on Windows Python 3.13 and
    DWM screen flickering against DirectX games + `map-overlay` + `task-hud`.
    """

    def __init__(self, route_name: str, bridge: Any = None) -> None:
        self._bridge = bridge
        self._enabled = bridge is not None and not bool(os.environ.get("PYTEST_CURRENT_TEST"))
        self._lock = threading.Lock()
        self._state = {
            "bg": "#1e3a8a",
            "title": f"⚪ 录制就绪 · {route_name}",
            "sub": "F7 开始/结束本段  ·  F8 无缝打点切段  ·  F6 切换预设（自动识别步行/飞行）",
        }
        self._last_sent: tuple[str, str, str] | None = None
        self._last_sent_at: float = 0.0

    def _emit(self, title: str, sub: str, bg: str, *, force: bool = False) -> None:
        if not self._enabled or self._bridge is None:
            return
        key = (title, sub, bg)
        now = time.monotonic()
        if not force and self._last_sent == key:
            return
        # Throttle high-frequency sample sub-text refreshes (~4 Hz), while letting title/color transitions through immediately.
        if (
            not force
            and self._last_sent is not None
            and self._last_sent[0] == title
            and self._last_sent[2] == bg
            and (now - self._last_sent_at) < 0.25
        ):
            return
        self._last_sent = key
        self._last_sent_at = now
        try:
            self._bridge.send({
                "type": "recorder",
                "event": "hud",
                "task": "record",
                "title": title,
                "sub": sub,
                "bg": bg,
            })
        except Exception:
            pass

    def start(self) -> None:
        if not self._enabled:
            return
        with self._lock:
            self._emit(self._state["title"], self._state["sub"], self._state["bg"], force=True)

    def update(self, title: str, sub: str | None = None, *, bg: str | None = None) -> None:
        if not self._enabled:
            return
        with self._lock:
            self._state["title"] = title
            if sub is not None:
                self._state["sub"] = sub
            if bg is not None:
                self._state["bg"] = bg
            self._emit(self._state["title"], self._state["sub"], self._state["bg"])

    def close(self) -> None:
        self._enabled = False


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


def remove_route_record(routes_path: Path, seed_path: Path, route_id: str) -> dict:
    data = _load_routes_file(routes_path, seed_path)
    routes = [item for item in data["routes"] if item.get("id") != route_id]
    data["routes"] = routes
    data["version"] = 1
    data["canvas"] = 8192
    routes_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = routes_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(routes_path)
    return data


def _preset_label(mode: str, action: str) -> str:
    return f"{_MODE_ZH.get(mode, mode)} · {_ACTION_ZH.get(action, action)}"


def _replay_single_segment(
    *,
    segment: dict[str, Any],
    region: str,
    hub: Any,
    locator: Any,
    hwnd: int,
    nav_cfg: dict,
    cancel_event: threading.Event,
    hud: _RecorderHudOverlay,
) -> dict[str, Any]:
    """Live single-segment replay right inside the recorder for immediate verification."""
    from .backends.input_backend import ForegroundInputBackend, InputBackendError
    from .core.mount_controller import MountController

    wps = [(float(p["x"]), float(p["y"])) for p in (segment.get("waypoints") or [])]
    if not wps:
        raise ValueError("该段没有路点，无法回放")
    if not hwnd:
        raise ValueError("未绑定游戏窗口，无法回放本段")

    store = default_store()
    core_cfg = store.load("core")
    combat_cfg = store.load("combat")
    keymap = {str(k): int(v) for k, v in combat_cfg["keymap"].items()}
    backend = ForegroundInputBackend(
        keymap,
        tap_hold=core_cfg["keyguard"]["default_tap_hold_ms"] / 1000.0,
        max_pressed=core_cfg["keyguard"]["max_pressed_keys"],
    )
    backend.set_target_hwnd(hwnd)
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.ShowWindow(int(hwnd), 9)
            ctypes.windll.user32.SetForegroundWindow(int(hwnd))
            time.sleep(0.35)
        except Exception:
            pass

    tf = map_transform(region)
    mode = str(segment.get("mode") or "walk")
    jumps = set(int(j) for j in (segment.get("jumpWaypoints") or []))
    alt_by_wp: dict[int, list[dict]] = {}
    for ev in segment.get("altitudeEvents") or []:
        wp_i = int(ev.get("atWaypoint", -1))
        if wp_i >= 0:
            alt_by_wp.setdefault(wp_i, []).append(ev)

    mount = MountController(hub, backend, nav_config=nav_cfg)
    steering = SteeringController()
    heading_est = HeadingEstimator()
    w_down = False
    shift_down = False
    used_jumps: set[int] = set()
    used_alts: set[int] = set()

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
        hud.update(
            f"▶️ 正在回放第 {int(segment.get('index', 0)) + 1} 段 [{_MODE_ZH.get(mode, mode)}]",
            "自动切换模式并沿录制轨迹实测 · 切出游戏或按停机立即中止",
            bg="#0f766e",
        )
        mres = mount.ensure_mode(mode)
        if not getattr(mres, "ok", False):
            raise RuntimeError(f"切换 {_MODE_ZH.get(mode, mode)} 模式失败: {getattr(mres, 'reason', '')}")

        node_i = 0
        last_seq = -1
        started = time.monotonic()
        timeout = min(90.0, max(25.0, float(segment.get("timeoutSec", 60.0))))
        prev_w: tuple[float, float] | None = None
        prev_ts: float | None = None
        final_err_m = 999.0

        while node_i < len(wps) and not cancel_event.is_set():
            now = time.monotonic()
            if now - started > timeout:
                raise RuntimeError(f"回放超时（停在第 {node_i + 1}/{len(wps)} 点）")
            if not backend.is_foreground():
                raise InputBackendError("游戏窗口已失去焦点，已停止回放")
            fr = hub.wait_next(last_seq, timeout=0.08)
            if fr is None:
                continue
            last_seq = fr.seq
            fix = locator.locate(fr.image, ts=fr.ts)
            if fix is None:
                _release()
                continue

            cur_w = tf.canvas_to_world(float(fix.x), float(fix.y))
            dst_w = tf.canvas_to_world(*wps[node_i])
            dist_m = math.hypot(dst_w[0] - cur_w[0], dst_w[1] - cur_w[1])
            is_last = node_i == len(wps) - 1
            arrive_m = 2.2 if is_last else (5.5 if mode == "fly" else 3.8)
            if is_last:
                final_err_m = dist_m

            if dist_m <= arrive_m:
                if node_i in jumps and node_i not in used_jumps and mode == "walk":
                    used_jumps.add(node_i)
                    backend.tap("SPACE", hold=0.08)
                if node_i in alt_by_wp and node_i not in used_alts and mode == "fly":
                    used_alts.add(node_i)
                    for ev in alt_by_wp[node_i]:
                        dur = float(ev.get("duration") or 0.0)
                        if dur > 0:
                            key = "SPACE" if ev.get("kind") == "climb" else ("CTRL" if ev.get("kind") == "descend" else "")
                            if key:
                                backend.tap(key, hold=min(4.0, dur))
                node_i += 1
                continue

            speed_mps = 0.0
            if prev_w is not None and prev_ts is not None and fr.ts > prev_ts:
                speed_mps = math.hypot(cur_w[0] - prev_w[0], cur_w[1] - prev_w[1]) / max(0.02, fr.ts - prev_ts)
            prev_w, prev_ts = cur_w, fr.ts

            cam_deg, cam_q, cam_edges = camera_from_frame(fr, locator)
            est = heading_est.update(
                fr.seq, now,
                body_deg=getattr(fix, "heading", None),
                camera_deg=cam_deg, camera_quality=cam_q, camera_edges_supported=cam_edges,
                point_world=cur_w, pose_quality=float(getattr(fix, "confidence", 0.8) or 0.8),
            )
            heading_deg = est.heading_deg if est.heading_deg is not None else (cam_deg if cam_deg is not None else getattr(fix, "heading", None))
            source_name = est.source if est.heading_deg is not None else ("camera" if cam_deg is not None else "fixed_pose")
            dec = steering.decide(
                seq=fr.seq,
                target_deg=tf.bearing_deg(cur_w, dst_w),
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
                want_sprint = dist_m > 12.0 and abs(dec.error_deg or 0.0) < 18.0
                if want_sprint and not shift_down:
                    backend.key_down("SHIFT")
                    shift_down = True
                elif not want_sprint and shift_down:
                    backend.key_up("SHIFT")
                    shift_down = False
            else:
                _release()

        _release()
        if cancel_event.is_set():
            return {"ok": False, "cancelled": True, "message": "已取消单段回放"}
        # Final resting verification check
        time.sleep(0.28)
        fr_end = hub.latest()
        if fr_end is not None:
            fix_end = locator.locate(fr_end.image, ts=fr_end.ts)
            if fix_end is not None:
                end_w = tf.canvas_to_world(float(fix_end.x), float(fix_end.y))
                dst_w = tf.canvas_to_world(*wps[-1])
                final_err_m = math.hypot(dst_w[0] - end_w[0], dst_w[1] - end_w[1])
        ok = final_err_m <= 3.5
        return {
            "ok": ok,
            "finalErrorM": round(final_err_m, 2),
            "message": f"单段回放完成（停稳误差 {final_err_m:.1f}m）" if ok else f"单段回放偏差偏大（{final_err_m:.1f}m），建议重录本段",
        }
    finally:
        _release()
        try:
            backend.emergency_stop()
        except Exception:
            pass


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
    import re
    duel_id = re.fullmatch(r"duel_(xysg|fls|xll)_[1-9]_[1-7]", route_id)
    duel = duel_id is not None
    if duel_id and duel_id.group(1) != region:
        raise ValueError("录制编号与所选地图不一致")
    if duel:
        from .core.duel_roster import valid_slot
        if not valid_slot(region, int(route_id[-3])-1, int(route_id[-1])-1):
            raise ValueError("所选地图没有该 NPC 编号")
        routes_path = routes_path.parent / "duel_routes" / (route_id + ".json")
        seed_path = routes_path
    existing = None
    data = {"routes": []} if duel else _load_routes_file(routes_path, seed_path)
    for item in data["routes"]:
        if item.get("id") == route_id:
            try:
                existing = Route.from_dict(item)
            except Exception:
                existing = None
            break

    display_name = route_name or (existing.name if existing else "录制路线")
    hud = _RecorderHudOverlay(display_name, bridge=bridge)
    hud.start()
    default_action = (
        "scan_and_fight" if route_type == "shiny"
        else ("boss_engage" if route_type == "boss" else "move")
    )
    preview_state = {"mode": "walk", "action": default_action, "autoMode": True}
    preview_cancel = threading.Event()
    preview_thread: list[threading.Thread | None] = [None]

    try:
        mount_vision = MountVision(nav_cfg)
    except Exception:
        mount_vision = None

    is_chest_route = "_chest_" in str(route_id or "") or "宝箱" in str(display_name or "")
    chest_points_by_region: dict[str, list[dict[str, Any]]] = {}
    chest_chime_state: dict[str, Any] = {"active_id": None, "chimed_ids": set()}
    CHEST_INTERACT_M = 2.5
    CHEST_APPROACH_M = 18.0

    def _nearest_chest_m(reg_key: str, px: float, py: float) -> tuple[dict[str, Any] | None, float]:
        if reg_key not in chest_points_by_region:
            chest_points_by_region[reg_key] = _load_chest_points(reg_key)
        pts = chest_points_by_region.get(reg_key) or []
        if not pts:
            return None, float("inf")
        scale = map_transform(reg_key).scale
        best_pt = min(pts, key=lambda n: math.hypot(float(n["x"]) - px, float(n["y"]) - py))
        dist_m = math.hypot(float(best_pt["x"]) - px, float(best_pt["y"]) - py) / max(1e-6, scale)
        return best_pt, dist_m

    def _forward_recorder_event(event: str, fields: dict) -> None:
        if event == "sample":
            bridge.send({"type": "recorder", "event": "sample", "task": "record", **fields})
            pts = int(fields.get("points", 0))
            dist = float(fields.get("distance", 0.0))
            lost = int(fields.get("lostCount", 0))
            mode = str(fields.get("mode") or preview_state["mode"])
            act = str(recorder._active.get("action", preview_state["action"])) if recorder._active else preview_state["action"]
            seg_no = len(recorder._segments) + 1
            if (is_chest_route or act == "collect") and not duel and fields.get("x") is not None and fields.get("y") is not None:
                reg_now = str(recorder._region or region or "xysg")
                near_pt, dist_m = _nearest_chest_m(reg_now, float(fields["x"]), float(fields["y"]))
                if near_pt is not None and dist_m <= CHEST_INTERACT_M:
                    cid = str(near_pt.get("id") or near_pt.get("index"))
                    if chest_chime_state["active_id"] != cid:
                        chest_chime_state["active_id"] = cid
                        if cid not in chest_chime_state["chimed_ids"]:
                            chest_chime_state["chimed_ids"].add(cid)
                            _chime_chest_valid_async()
                            bridge.send({
                                "type": "recorder", "event": "chest_in_range", "task": "record",
                                "chestIndex": int(near_pt["index"]), "chestId": cid,
                                "distanceM": round(dist_m, 2),
                            })
                    hud.update(
                        f"✅ 宝箱 #{near_pt['index']} 有效！已进入 [F] 范围（误差 {dist_m:.1f}m）",
                        f"第 {seg_no} 段 · 按 F8 打点去下一个宝箱（定位正常）",
                        bg="#059669",
                    )
                    return
                if chest_chime_state["active_id"] is not None and dist_m > 5.5:
                    chest_chime_state["active_id"] = None
                if near_pt is not None and dist_m <= CHEST_APPROACH_M and not lost:
                    hud.update(
                        f"🎯 靠近宝箱 #{near_pt['index']} · 还差 {dist_m:.1f}m（进 {CHEST_INTERACT_M:.1f}m 亮绿响铃）",
                        f"第 {seg_no} 段 [{_preset_label(mode, act)}] · 已采 {pts} 点 · 到位后按 F8",
                        bg="#b45309",
                    )
                    return
            hud.update(
                f"🔴 录制中 · 第 {seg_no} 段 [{_preset_label(mode, act)}]",
                f"已采 {pts} 点 · 到 NPC 身边按 F 交互并保存" if duel else f"已采 {pts} 点 · 距离 {dist:.0f}  {'· ⚠️ 定位中断 ' + str(lost) + ' 次' if lost else '· 定位正常'}  |  F7 结束 · F8 打点切下段",
                bg="#b91c1c" if lost else "#065f46",
            )
        elif event == "mode_changed":
            new_mode = str(fields.get("mode") or "")
            bridge.send({"type": "recorder", "event": "mode_changed", "task": "record", "mode": new_mode})
            hud.update(
                f"🔄 自动识别切换 → {_MODE_ZH.get(new_mode, new_mode)}（保存时自动拆段）",
                "继续正常跑即可 · F7 结束 · F8 无缝打点切下段",
                bg="#0f766e",
            )
            _beep_async(740, 55)
        elif event == "jump_recorded":
            bridge.send({"type": "recorder", "event": "jump_recorded", "task": "record", **fields})
        elif event == "teleport_detected":
            bridge.send({"type": "recorder", "event": "teleport_detected", "task": "record", **fields})
            tp_name = str(fields.get("teleportName") or fields.get("teleportId") or "传送点")
            if fields.get("autoRebased"):
                hud.update(
                    f"🌀 已自动衔接传送点 · {tp_name}",
                    "无需按 F7，直接跑去下个点按 F8 打点切段即可",
                    bg="#6d28d9",
                )
            else:
                hud.update(
                    f"🌀 检测到传送至 {tp_name}",
                    "已自动继续记录 · 到下个点按 F8 打点切段即可",
                    bg="#6d28d9",
                )
            _beep_async(660, 90)

    recorder = RouteRecorder(
        hub, locator, route_id=route_id, name=display_name,
        region=region or (existing.region if existing else None), route_type=route_type or (existing.type if existing else "route"),
        route=existing, nav_config=nav_cfg, config=nav_cfg.get("recorder", {}), use_thread=True,
        on_event=_forward_recorder_event,
        mount_vision=mount_vision,
    )

    lock = threading.RLock()

    def send_recorder(event: str, **fields: Any) -> None:
        if duel and log and event in ("ready","origin_detected","segment_started","segment_finished","error","stop"):
            label = {"ready":"等待识别信标","origin_detected":"起点已确认","segment_started":"开始录制",
                     "segment_finished":"已保存","error":"录制失败","stop":"会话结束"}[event]
            detail = fields.get("message") or (fields.get("origin") or {}).get("teleportName","")
            log("error" if event=="error" else "info", f"{display_name} · {label} {detail}", routeId=route_id,ev=event)
        bridge.send({"type": "recorder", "event": event, "task": "record", **fields})

    tp_recorder = TeleportMacroRecorder(
        hwnd,
        on_step=lambda step: send_recorder("teleport_step", step=step),
    )

    def _recommended_min_distance(mode: str, action: str, explicit: Any) -> float | None:
        if explicit is not None:
            try:
                val = float(explicit)
                if val > 0:
                    return val
            except Exception:
                pass
        if mode == "walk" and action in ("scan_and_fight", "collect", "boss_engage"):
            return 22.0
        if mode == "mount":
            return 36.0
        return None

    def _stop_preview() -> None:
        preview_cancel.set()
        th = preview_thread[0]
        if th is not None and th.is_alive() and threading.current_thread() is not th:
            th.join(timeout=1.5)
        preview_thread[0] = None

    def detect_start():
        if duel:
            recorder.start_teleport_id = None
        origin = recorder.detect_origin()
        if duel and origin["region"] != region:
            recorder.start_teleport_id = None
            raise ValueError("实际地图与所选地图不一致，请传送到所选地图的起点再识别")
        return origin

    def handle_command(message: dict) -> None:
        if message.get("cmd") != "record":
            return
        action = str(message.get("action", ""))
        payload = message.get("payload") or {}
        try:
            with lock:
                if duel and action not in ("detect_origin", "start_segment", "finish_segment", "cancel_segment", "get_state"):
                    return
                if action == "detect_origin":
                    origin = detect_start()
                    route_obj = None
                    if recorder._segments and recorder._active is None:
                        route_obj = recorder.build_route()
                        save_route_record(routes_path, seed_path, route_obj)
                    hud.update(
                        f"📍 已识别起点：{origin['teleportName']} ({origin['teleportId']})",
                        "点击开始录制，跑到 NPC 旁按 F 保存" if duel else f"距离信标 {origin['distanceWorld']:.1f}m · 按 F7 直接开始录制第 1 段",
                        bg="#1e3a8a",
                    )
                    _beep_async(988, 70)
                    send_recorder("origin_detected", origin=origin, route=route_obj)
                elif action == "preview_segment":
                    if recorder._active is not None:
                        raise RuntimeError("请先结束当前录制再回放")
                    if preview_thread[0] is not None and preview_thread[0].is_alive():
                        raise RuntimeError("已有分段正在回放中")
                    target_idx = int(payload.get("index", -1))
                    seg = next((s for s in recorder.segments() if int(s.get("index", -1)) == target_idx), None)
                    if seg is None:
                        raise KeyError(f"分段不存在: {target_idx}")
                    preview_cancel.clear()
                    reg = recorder._region or "xysg"

                    def _run_preview() -> None:
                        send_recorder("preview_started", index=target_idx)
                        try:
                            res = _replay_single_segment(
                                segment=seg, region=reg, hub=hub, locator=locator,
                                hwnd=hwnd, nav_cfg=nav_cfg, cancel_event=preview_cancel, hud=hud,
                            )
                            _beep_async(1175 if res.get("ok") else 440, 90)
                            hud.update(
                                f"{'✅' if res.get('ok') else '⚠️'} {res.get('message', '回放结束')}",
                                "满意则 F7 录下一段 · 不稳可直接点「重录」",
                                bg="#1e3a8a" if res.get("ok") else "#b45309",
                            )
                            send_recorder("preview_finished", index=target_idx, **res)
                        except Exception as exc:
                            _beep_async(360, 110)
                            hud.update(f"⚠️ 回放中断：{exc}", "回到起点可重试或重录", bg="#b91c1c")
                            send_recorder("preview_finished", index=target_idx, ok=False, message=str(exc))

                    th = threading.Thread(target=_run_preview, name="segment-preview", daemon=True)
                    preview_thread[0] = th
                    th.start()
                elif action == "cancel_preview":
                    _stop_preview()
                    send_recorder("preview_finished", ok=False, cancelled=True, message="已停止单段回放")
                elif action == "start_segment":
                    _stop_preview()
                    seg_mode = str(payload.get("mode", "walk"))
                    seg_action = str(payload.get("action", "move"))
                    auto_mode = bool(payload.get("autoMode", preview_state["autoMode"]))
                    strict_guard = bool(payload.get("strictGuard", True))
                    if duel and not recorder.start_teleport_id:
                        send_recorder("origin_detected", origin=detect_start())
                    if not duel and payload.get("startTeleportId"):
                        recorder.start_teleport_id = str(payload["startTeleportId"]).strip() or recorder.start_teleport_id
                    preview_state["mode"] = seg_mode
                    preview_state["action"] = seg_action
                    preview_state["autoMode"] = auto_mode
                    result = recorder.start_segment(
                        seg_mode,
                        seg_action,
                        scan_dirs=payload.get("scanDirs"),
                        timeout_sec=payload.get("timeoutSec"),
                        teleport_id=payload.get("teleportId"),
                        min_distance=_recommended_min_distance(seg_mode, seg_action, payload.get("minDistance")),
                        auto_mode=auto_mode,
                        strict_guard=strict_guard,
                    )
                    seg_no = len(recorder._segments) + 1
                    hud.update(
                        f"🔴 录制中 · 第 {seg_no} 段 [{_preset_label(seg_mode, seg_action)}]",
                        "到 NPC 旁按 F 交互并保存" if duel else f"{'自动识别步行/飞行与跳跃' if auto_mode else '固定模式'}  ·  F7 结束本段  ·  F8 无缝打点切段",
                        bg="#065f46",
                    )
                    _beep_async(880, 75)
                    send_recorder("segment_started", **result)
                elif action == "finish_segment":
                    if duel and (recorder._active or {}).get("region_hint") not in (None, region):
                        raise ValueError("录制过程中地图发生变化，请取消并重录")
                    segment = recorder.finish_segment()
                    route = recorder.build_route()
                    if duel:
                        if route["region"] != region or not route.get("startTeleportId"):
                            raise ValueError("路线起点无效，未覆盖上次录制")
                        route["loop"] = False
                    updated = save_route_record(routes_path, seed_path, route)
                    split_n = len(recorder._last_finished_segments)
                    extra_tip = f"（已自动拆分为 {split_n} 个步行/飞行子段）" if split_n > 1 else ""
                    hud.update(
                        f"✅ 已保存第 {segment['index'] + 1} 段{extra_tip}",
                        "对决路线已保存" if duel else f"共 {len(route['segments'])} 段  ·  F7 录下一段  ·  F6 切换预设",
                        bg="#1e3a8a",
                    )
                    _beep_async(1175, 85)
                    send_recorder("segment_finished", segment=segment, route=route, routesFile=updated,
                                  quality=recorder.segment_quality(segment["index"]))
                    if duel:
                        stop_event.set()
                elif action == "split_segment":
                    next_mode = str(payload.get("mode", preview_state["mode"]))
                    next_action = str(payload.get("action", preview_state["action"]))
                    auto_mode = bool(payload.get("autoMode", preview_state["autoMode"]))
                    strict_guard = bool(payload.get("strictGuard", True))
                    if payload.get("startTeleportId"):
                        recorder.start_teleport_id = str(payload["startTeleportId"]).strip() or recorder.start_teleport_id
                    preview_state["mode"] = next_mode
                    preview_state["action"] = next_action
                    preview_state["autoMode"] = auto_mode
                    segment, started = recorder.split_segment(
                        next_mode,
                        next_action,
                        scan_dirs=payload.get("scanDirs"),
                        timeout_sec=payload.get("timeoutSec"),
                        teleport_id=payload.get("teleportId"),
                        min_distance=_recommended_min_distance(next_mode, next_action, payload.get("minDistance")),
                        auto_mode=auto_mode,
                        strict_guard=strict_guard,
                    )
                    if segment is None:
                        seg_no = len(recorder._segments) + 1
                        hud.update(
                            f"🔴 录制中 · 第 {seg_no} 段 [{_preset_label(next_mode, next_action)}]",
                            "已自动续录 · 到点按 F8 无缝打点切段",
                            bg="#065f46",
                        )
                        _beep_async(880, 75)
                        send_recorder("segment_started", **started)
                        return
                    built_segments = recorder.segments()
                    reg_key = recorder._region or "xysg"
                    start_tp = recorder.start_teleport_id
                    if not start_tp and built_segments and built_segments[0].get("waypoints"):
                        fw = built_segments[0]["waypoints"][0]
                        start_tp = recorder._nearest_beacon_id(reg_key, (float(fw["x"]), float(fw["y"])))
                        if start_tp:
                            recorder.start_teleport_id = start_tp
                    route_snapshot = {
                        "id": recorder.route_id,
                        "name": recorder.name,
                        "region": reg_key,
                        "type": recorder.route_type,
                        "loop": recorder.loop,
                        "startTeleportId": start_tp,
                        "segments": built_segments,
                    }
                    if recorder.start_teleport_steps:
                        route_snapshot["startTeleportSteps"] = list(recorder.start_teleport_steps)
                    updated = save_route_record(routes_path, seed_path, route_snapshot)
                    seg_no = len(built_segments) + 1
                    hud.update(
                        f"⚡ 已保存第 {segment['index'] + 1} 段 → 录制第 {seg_no} 段 [{_preset_label(next_mode, next_action)}]",
                        "无缝衔接中  ·  F7 结束  ·  F8 继续打点切段",
                        bg="#065f46",
                    )
                    _beep_async(1046, 65)
                    send_recorder("segment_finished", segment=segment, route=route_snapshot, routesFile=updated,
                                  quality=recorder.segment_quality(segment["index"]))
                    send_recorder("segment_started", **started)
                elif action == "set_preview":
                    seg_mode = str(payload.get("mode", preview_state["mode"]))
                    seg_action = str(payload.get("action", preview_state["action"]))
                    preview_state["mode"] = seg_mode
                    preview_state["action"] = seg_action
                    if recorder._active is None:
                        hud.update(
                            f"⚪ 录制就绪 · 下段预设 [{_preset_label(seg_mode, seg_action)}]",
                            f"已录 {len(recorder._segments)} 段  ·  {'直接按 F8 开始并全程 F8 打点（进 2.5m 亮绿响铃）' if is_chest_route else '直接按 F8 开始并全程 F8 打点（或 F7 启停）'}",
                            bg="#1e3a8a",
                        )
                        _beep_async(660, 50)
                    send_recorder("preview_updated", mode=seg_mode, action=seg_action)
                elif action == "sync_segments":
                    segs = payload.get("segments")
                    if not isinstance(segs, list):
                        raise ValueError("segments 必须是数组")
                    recorder.replace_segments(segs)
                    if segs:
                        route_obj = recorder.build_route()
                        save_route_record(routes_path, seed_path, route_obj)
                    else:
                        remove_route_record(routes_path, seed_path, recorder.route_id)
                    send_recorder("segments_synced", count=len(segs))
                elif action == "rerecord_segment":
                    _stop_preview()
                    if "index" not in payload:
                        raise ValueError("缺少要重录的分段序号")
                    result = recorder.rerecord_segment(int(payload["index"]), payload.get("mode"), payload.get("action"))
                    hud.update(
                        f"🔁 重录第 {int(payload['index']) + 1} 段 [{_preset_label(result['mode'], result['action'])}]",
                        "按 F7 结束并覆盖原段",
                        bg="#b45309",
                    )
                    _beep_async(880, 75)
                    send_recorder("segment_started", rerecord=True, **result)
                elif action == "cancel_segment":
                    recorder.cancel_segment()
                    hud.update(
                        f"⚪ 已取消本段 · 下段 [{_preset_label(preview_state['mode'], preview_state['action'])}]",
                        f"已录 {len(recorder._segments)} 段  ·  F7 开始本段  ·  F6 切换预设",
                        bg="#475569",
                    )
                    _beep_async(440, 80)
                    send_recorder("segment_cancelled")
                elif action == "record_altitude":
                    event = recorder.record_altitude_event(str(payload.get("kind", "climb")))
                    send_recorder("altitude_recorded", altitude=event)
                elif action == "start_teleport":
                    tp_recorder.start()
                    hud.update("🧭 正在录制起始传送", "在游戏里按 M 开图 → 点信标 → 点传送，完成后点结束", bg="#6d28d9")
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
                    hud.update(
                        f"✅ 起始传送已保存（{len(steps)} 步）",
                        "F7 开始录制第 1 段  ·  F6 切换预设",
                        bg="#1e3a8a",
                    )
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
                    import hashlib
                    boss_name = str(payload.get("bossName") or recorder.name).strip()
                    if not boss_name:
                        raise ValueError("请先选择目标地图 Boss 名称")
                    start_tp = str(payload.get("startTeleportId") or "").strip() or None
                    if start_tp:
                        recorder.start_teleport_id = start_tp
                    preset = recorder.export_boss_preset(
                        boss_name=boss_name,
                        anchor=payload.get("anchor") if isinstance(payload.get("anchor"), dict) else None,
                        start_teleport_id=start_tp,
                    )
                    preset_path: str | None = None
                    raw_key = str(payload.get("presetKey") or "").strip()
                    if raw_key:
                        preset_key = "".join(ch if ch.isascii() and (ch.isalnum() or ch in ("_", "-")) else "_" for ch in raw_key).strip("_")
                    else:
                        digest = hashlib.sha1(f"{preset['region']}:{boss_name}".encode("utf-8")).hexdigest()[:8]
                        preset_key = f"boss_{preset['region']}_{digest}"
                    registered = False
                    if payload.get("save", True):
                        out_dir = Path(__file__).resolve().parents[1] / "boss_presets"
                        out_dir.mkdir(parents=True, exist_ok=True)
                        target_file = out_dir / f"{preset_key}.json"
                        tmp_file = target_file.with_suffix(".json.tmp")
                        tmp_file.write_text(json.dumps(preset, ensure_ascii=False, indent=2), encoding="utf-8")
                        tmp_file.replace(target_file)
                        preset_path = str(target_file)
                        if payload.get("registerIndex", True):
                            idx_file = out_dir / "index.json"
                            try:
                                idx_map = json.loads(idx_file.read_text(encoding="utf-8-sig")) if idx_file.is_file() else {}
                                if not isinstance(idx_map, dict):
                                    idx_map = {}
                            except Exception:
                                idx_map = {}
                            idx_map[boss_name] = preset_key
                            idx_tmp = idx_file.with_suffix(".json.tmp")
                            idx_tmp.write_text(json.dumps(idx_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                            idx_tmp.replace(idx_file)
                            registered = True
                    hud.update(
                        f"✅ 已保存 Boss 预设：{boss_name}",
                        f"已写入 {preset_key}.json 并同步到「刷地图 Boss」",
                        bg="#047857",
                    )
                    send_recorder(
                        "boss_preset_exported",
                        preset=preset,
                        path=preset_path,
                        presetKey=preset_key,
                        bossName=boss_name,
                        registered=registered,
                    )
                elif action == "get_state":
                    send_recorder("state", segments=recorder.segments(), active=recorder._active is not None)
                else:
                    raise ValueError(f"未知录制指令: {action}")
        except Exception as exc:
            _beep_async(360, 110)
            send_recorder("error", action=action, message=str(exc), active=recorder._active is not None)

    bridge.on("record", handle_command)
    bridge.on("emergency_stop", lambda _msg: (_stop_preview(), recorder.cancel_segment()))
    bridge.on("stop", lambda _msg: (_stop_preview(), recorder.cancel_segment()))
    send_recorder("ready", routeId=route_id, routeName=recorder.name, existing=existing is not None)
    started = time.monotonic()
    try:
        if duel:
            with lock:
                if recorder._active is None and not recorder.start_teleport_id:
                    handle_command({"cmd":"record","action":"detect_origin"})
        was_down = False
        while not stop_event.wait(0.015 if duel else 0.1):
            if duel and hwnd:
                user = ctypes.windll.user32
                down = bool(user.GetAsyncKeyState(0x46) & 0x8000)
                if down and not was_down and user.GetForegroundWindow() == hwnd and recorder._active is not None:
                    handle_command({"cmd":"record","action":"finish_segment"})
                was_down = down
            if time.monotonic() - started >= float(timeout_sec):
                break
        return 0
    finally:
        try:
            _stop_preview()
            hud.close()
            if tp_recorder.active:
                tp_recorder.stop()
            if recorder._active is not None:
                recorder.cancel_segment()
        except Exception:
            pass
        send_recorder("stop", routeId=route_id)
