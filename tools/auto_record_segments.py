"""CLI tool: Autonomous zero-pitch micro-segment flight recorder for preset sweep routes.

Usage examples (from repo root, Administrator PowerShell):
    python tools/auto_record_segments.py --region fls --all-segments --import-to-library
    python tools/auto_record_segments.py --region xysg --all-segments --import-to-library
Press F10 at any time for immediate emergency stop and key release.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class RecordingHudOverlay:
    """Lightweight click-through, non-activating topmost status pill at top-center of screen."""

    def __init__(self, initial_title: str = "APTools 自动录制准备中...") -> None:
        self._state = {"bg": "#1e3a8a", "title": initial_title, "sub": "F8 接管/交还 AI  ·  F10 随时急停"}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if sys.platform != "win32":
            return
        self._thread = threading.Thread(target=self._run, name="recording-hud", daemon=True)
        self._thread.start()

    def update(self, title: str, sub: str | None = None, *, bg: str | None = None) -> None:
        with self._lock:
            self._state["title"] = title
            if sub is not None:
                self._state["sub"] = sub
            if bg is not None:
                self._state["bg"] = bg

    def close(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            import tkinter as tk
            root = tk.Tk()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.attributes("-alpha", 0.90)
            root.configure(bg="#1e3a8a")
            w, h = 520, 56
            sw = root.winfo_screenwidth()
            x = max(0, (sw - w) // 2)
            root.geometry(f"{w}x{h}+{x}+14")

            lbl_title = tk.Label(
                root, text=self._state["title"], fg="#ffffff", bg="#1e3a8a",
                font=("Microsoft YaHei UI", 11, "bold"), anchor="center",
            )
            lbl_title.pack(fill="x", padx=12, pady=(6, 0))
            lbl_sub = tk.Label(
                root, text=self._state["sub"], fg="#e2e8f0", bg="#1e3a8a",
                font=("Microsoft YaHei UI", 9), anchor="center",
            )
            lbl_sub.pack(fill="x", padx=12, pady=(0, 6))

            root.update_idletasks()
            try:
                hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
                gwl_exstyle = -20
                ex = ctypes.windll.user32.GetWindowLongW(hwnd, gwl_exstyle)
                # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
                ctypes.windll.user32.SetWindowLongW(
                    hwnd, gwl_exstyle, ex | 0x00080000 | 0x00000020 | 0x00000008 | 0x08000000 | 0x00000080
                )
            except Exception:
                pass

            def _poll() -> None:
                if self._stop.is_set():
                    try:
                        root.destroy()
                    except Exception:
                        pass
                    return
                with self._lock:
                    bg = self._state["bg"]
                    t = self._state["title"]
                    s = self._state["sub"]
                root.configure(bg=bg)
                lbl_title.configure(text=t, bg=bg)
                lbl_sub.configure(text=s, bg=bg)
                root.after(150, _poll)

            root.after(150, _poll)
            root.mainloop()
        except Exception:
            pass


def _f10_pressed() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x79) & 0x8000)
    except Exception:
        return False


def _f8_pressed() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000)
    except Exception:
        return False


def _ensure_game_focus(hwnd: int, log_fn, *, timeout_sec: float = 0.0) -> bool:
    """Wait until the game window is foreground (timeout_sec<=0 waits indefinitely until F10)."""
    if sys.platform != "win32" or not hwnd:
        return True
    user32 = ctypes.windll.user32
    try:
        user32.ShowWindow(int(hwnd), 9)
        user32.SetForegroundWindow(int(hwnd))
    except Exception:
        pass
    deadline = (time.monotonic() + float(timeout_sec)) if timeout_sec > 0 else float("inf")
    warned = False
    while time.monotonic() < deadline:
        if _f10_pressed():
            return False
        if int(user32.GetForegroundWindow()) == int(hwnd):
            time.sleep(0.2)
            return True
        if not warned:
            warned = True
            log_fn("[focus] 游戏窗口未在前台，已松键暂停；切回游戏后自动续跑（按 F10 急停）...")
        time.sleep(0.3)
    return int(user32.GetForegroundWindow()) == int(hwnd)


def _run_with_focus_resume(hwnd: int, backend: Any, log_fn, label: str, fn):
    """Execute a step (teleport/mount) with automatic pause-and-resume on focus loss."""
    while True:
        if _f10_pressed():
            return None
        if not _ensure_game_focus(hwnd, log_fn):
            return None
        try:
            return fn()
        except Exception as exc:
            if "焦点" in str(exc) or getattr(backend, "focus_lost", False):
                try:
                    backend.keyguard.release_all()
                except Exception:
                    pass
                log_fn(f"[focus] {label} 期间窗口失焦，已松键暂停，切回游戏自动续跑...")
                time.sleep(0.3)
                continue
            raise


def load_hzr_preset(region: str, segment_index: int) -> tuple[list[tuple[float, float]], str]:
    """Load the redrawn 故障杭州人 3-segment preset coordinates directly from efficiencyPresets.ts."""
    ts_path = ROOT / "src" / "modules" / "map" / "efficiencyPresets.ts"
    text = ts_path.read_text(encoding="utf-8")
    target_id = f"hzr-{region}-split3-{segment_index}"
    pattern = rf'"id":\s*"{re.escape(target_id)}"[\s\S]*?"points":\s*(\[\s*\[[\s\S]*?\]\s*\])\s*,\s*"startInfo":\s*\{{[\s\S]*?"label":\s*"([^"]+)"'
    match = re.search(pattern, text)
    if not match:
        raise ValueError(f"未找到预设分段 {target_id}")
    raw_pts = json.loads(match.group(1))
    start_label = match.group(2)
    return [(float(p[0]), float(p[1])) for p in raw_pts], start_label


def upsert_route_to_library(route_dict: dict[str, Any]) -> Path:
    """Safely upsert a recorded Route V2 into the user's automation/routes.json."""
    base = Path(os.environ.get("APPDATA") or str(Path.home())) / "com.aptools.desktop" / "automation"
    base.mkdir(parents=True, exist_ok=True)
    lib_path = base / "routes.json"
    if lib_path.is_file():
        data = json.loads(lib_path.read_text(encoding="utf-8-sig"))
    else:
        data = {"version": 2, "routes": []}
    routes = data.get("routes") if isinstance(data, dict) else []
    if not isinstance(routes, list):
        routes = []
    rid = route_dict.get("id")
    replaced = False
    for idx, item in enumerate(routes):
        if isinstance(item, dict) and item.get("id") == rid:
            routes[idx] = route_dict
            replaced = True
            break
    if not replaced:
        routes.append(route_dict)
    data["routes"] = routes
    lib_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return lib_path


def main(argv: list[str] | None = None) -> int:
    from engine.automation.backends.capture_hub import CaptureHub, WgcFrameSource
    from engine.automation.backends.input_backend import ForegroundInputBackend
    from engine.automation.core.auto_explorer import (
        AutoSegmentExplorer,
        split_polyline_into_nodes,
        split_route_by_beacons,
    )
    from engine.automation.core.config_schema import default_store
    from engine.automation.core.mount_controller import MountController
    from engine.automation.core.route_recorder import RouteRecorder, load_beacons_with_ids
    from engine.automation.core.teleport_v2 import TeleportController
    from engine.automation.perception.locator_service import LocatorService
    from engine.automation.perception.star_service import StarService
    from engine.automation.runner_support import find_game_window

    parser = argparse.ArgumentParser(description="APTools 通用零俯仰自动分段探索录制器")
    parser.add_argument("--region", choices=("fls", "xysg"), default="fls")
    parser.add_argument("--segment", type=int, default=0, help="预设分段序号 (0/1/2)")
    parser.add_argument("--all-segments", action="store_true", help="连续录制该地区全部 3 个分段")
    parser.add_argument("--start-micro", type=int, default=1, help="从第几个小段开始（1-based，配合 --resume 续录）")
    parser.add_argument("--only-micro", type=int, default=0, help="仅单独补录第 N 个小段并原地替换（1-based）")
    parser.add_argument("--resume", action="store_true", help="加载已有输出文件中的已完成小段并续录")
    parser.add_argument("--max-nodes", type=int, default=0, help="每段最多推进的目标节点数（0=整段）")
    parser.add_argument("--step-world", type=float, default=75.0, help="子目标节点最大世界距离")
    parser.add_argument("--save-name", type=str, default="", help="保存路线名称")
    parser.add_argument("--route-id", type=str, default="", help="指定保存的路线 ID")
    parser.add_argument("--output", type=str, default="", help="输出 Route V2 JSON 路径")
    parser.add_argument("--import-to-library", action="store_true", help="录完自动导入到 APtools 路线库")
    parser.add_argument("--no-teleport", action="store_true", help="跳过首段起点传送")
    parser.add_argument("--hwnd", type=int, default=0, help="指定游戏窗口句柄")
    parser.add_argument("--log-file", type=str, default="", help="实时日志输出文件路径")
    args = parser.parse_args(argv)

    log_fp = None
    if args.log_file:
        lp = Path(args.log_file)
        lp.parent.mkdir(parents=True, exist_ok=True)
        log_fp = lp.open("w", encoding="utf-8", buffering=1)

    def _log(msg: str) -> None:
        print(msg, flush=True)
        if log_fp is not None:
            log_fp.write(msg + "\n")
            log_fp.flush()

    seg_indices = [0, 1, 2] if args.all_segments else [args.segment]
    region_zh = "弗利斯" if args.region == "fls" else "新芽山谷"
    route_id = args.route_id or (f"hzr_{args.region}_full3" if args.all_segments else f"auto_{args.region}_seg{args.segment}_{int(time.time())}")
    route_name = args.save_name or (f"{region_zh}·骑乘扫图（自动录）" if args.all_segments else f"{region_zh}自动探索·第{args.segment + 1}段")
    out_path = Path(args.output) if args.output else (ROOT / "engine" / f"{route_id}.json")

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

    hwnd = args.hwnd or (find_game_window() or 0)
    if not hwnd:
        _log("[error] 未找到运行中的 AzurPromilia 游戏窗口")
        return 2
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.ShowWindow(int(hwnd), 9)
            ctypes.windll.user32.SetForegroundWindow(int(hwnd))
            time.sleep(0.5)
        except Exception:
            pass

    source = WgcFrameSource(hwnd)
    hub = CaptureHub(source, target_fps=30.0)
    hub.start()
    hud = RecordingHudOverlay(f"🔵 {region_zh} · 准备开始自动录制...")
    hud.start()
    keymap = {str(k): int(v) for k, v in combat_cfg["keymap"].items()}
    backend = ForegroundInputBackend(
        keymap,
        tap_hold=core_cfg["keyguard"]["default_tap_hold_ms"] / 1000.0,
        max_pressed=core_cfg["keyguard"]["max_pressed_keys"],
    )
    backend.set_target_hwnd(hwnd)
    locator = LocatorService()
    star_service = StarService(star_cfg)
    try:
        from engine.automation.perception.egg_marker import EggMarker
        egg_marker = EggMarker()
    except Exception:
        egg_marker = None
    db_path = Path(os.environ.get("APPDATA") or str(Path.home())) / "com.aptools.desktop" / "aptools.db"

    collected_segments: list[dict[str, Any]] = []
    start_tp_id: str | None = None
    if (args.resume or args.only_micro > 0) and out_path.is_file():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8-sig"))
            prev_segs = prev.get("segments") if isinstance(prev, dict) else None
            if isinstance(prev_segs, list) and prev_segs:
                if args.only_micro > 0:
                    collected_segments = list(prev_segs)
                else:
                    keep_count = max(0, int(args.start_micro) - 1)
                    collected_segments = list(prev_segs[:keep_count]) if keep_count > 0 else list(prev_segs)
                start_tp_id = prev.get("startTeleportId")
                _log(f"[resume] loaded {len(collected_segments)} existing segment(s) from {out_path}")
        except Exception as exc:
            _log(f"[resume] failed to load previous file: {exc}")
    all_ok = True
    region_beacons = load_beacons_with_ids().get(args.region, [])

    # Build micro-segment worklist: each original route is auto-split at nearby
    # teleport beacons so every micro-segment starts fresh from ground level!
    worklist: list[tuple[str, str, list[tuple[float, float]]]] = []
    for seg_idx in seg_indices:
        pts, start_label = load_hzr_preset(args.region, seg_idx)
        parts = split_route_by_beacons(args.region, pts, region_beacons)
        for bid, bname, sub_pts in parts:
            worklist.append((bid, bname or start_label, sub_pts))
    _log(f"[plan] {region_zh} total micro-segments = {len(worklist)} (starting at #{max(1, args.start_micro)})")

    try:
        for order_idx, (tp_id_hint, start_label, sub_pts) in enumerate(worklist):
            if args.only_micro > 0:
                if order_idx + 1 != int(args.only_micro):
                    continue
            elif order_idx + 1 < max(1, int(args.start_micro)):
                continue
            if _f10_pressed():
                _log("[stop] F10 pressed before segment start")
                all_ok = False
                break
            nodes = split_polyline_into_nodes(args.region, sub_pts, max_step_world=args.step_world)
            if args.max_nodes > 0:
                nodes = nodes[: args.max_nodes + 1]
            _log(f"[micro {order_idx + 1}/{len(worklist)}] start={start_label} nodes={len(nodes) - 1}")

            recorder = RouteRecorder(
                hub, locator, route_id=route_id, name=route_name, region=args.region,
                route_type="route", loop=False, use_thread=False,
            )
            tp_id = tp_id_hint or recorder._nearest_beacon_id(args.region, nodes[0])
            if start_tp_id is None:
                start_tp_id = tp_id

            if not (args.no_teleport and order_idx == 0):
                hud.update(
                    f"🔵 {region_zh} 小段 {order_idx + 1}/{len(worklist)} · 正在传送至 {start_label}",
                    "请保持游戏前台  ·  F8 接管/交还  ·  F10 急停",
                    bg="#1e3a8a",
                )
                _log(f"[micro {order_idx + 1}] teleporting to {tp_id} ({start_label})...")
                tp = TeleportController(
                    hub=hub, locator=locator, backend=backend, ocr=ocr, config=tasks_cfg,
                    on_event=lambda ev, f: _log(f"[tp] {ev}: {json.dumps(f, ensure_ascii=False)}"),
                )
                res = _run_with_focus_resume(hwnd, backend, _log, f"第{order_idx + 1}小段传送", lambda: tp.teleport(args.region, tp_id))
                if res is None:
                    all_ok = False
                    break
                if not getattr(res, "ok", False):
                    _log(f"[error] 第 {order_idx + 1} 小段起点传送失败: {getattr(res, 'reason', res)}")
                    all_ok = False
                    continue

            hud.update(
                f"🔵 {region_zh} 小段 {order_idx + 1}/{len(worklist)} · 正在切飞行坐骑 ({start_label})",
                "即将开始自动录制  ·  F8 接管/交还  ·  F10 急停",
                bg="#1e3a8a",
            )
            mount = MountController(
                hub, backend, nav_config=nav_cfg,
                on_event=lambda ev, f: _log(f"[mount] {ev}: {json.dumps(f, ensure_ascii=False)}"),
            )
            mres = _run_with_focus_resume(hwnd, backend, _log, f"第{order_idx + 1}小段切坐骑", lambda: mount.ensure_mode("fly"))
            if mres is None:
                all_ok = False
                break
            if not getattr(mres, "ok", False):
                _log(f"[error] 第 {order_idx + 1} 小段切换飞行坐骑失败: {getattr(mres, 'reason', mres)}")
                all_ok = False
                continue

            total_n = len(nodes) - 1
            hud.update(
                f"🟢 正在录制 · {region_zh} 小段 {order_idx + 1}/{len(worklist)} ({start_label})",
                f"AI 自动飞行 0/{total_n} 节点  ·  按 F8 接管绕障  ·  按 F10 急停",
                bg="#065f46",
            )

            def _on_explore_event(ev: str, f: dict[str, Any], _idx=order_idx + 1, _tot=len(worklist), _lbl=start_label, _tn=total_n) -> None:
                _log(f"[m{_idx}:{ev}] {json.dumps(f, ensure_ascii=False)}")
                if ev == "node_reached":
                    hud.update(
                        f"🟢 正在录制 · {region_zh} 小段 {_idx}/{_tot} ({_lbl})",
                        f"AI 自动飞行 {f.get('node', 0)}/{_tn} 节点  ·  按 F8 接管绕障  ·  按 F10 急停",
                        bg="#065f46",
                    )
                elif ev == "copilot_takeover":
                    if f.get("active"):
                        hud.update(
                            f"🟡 人工接管录制中 · {region_zh} 小段 {_idx}/{_tot} (节点 {f.get('node', 0)}/{_tn})",
                            "请手动飞过障碍（持续录制你的轨迹与升降） · 过完按 F8 交还 AI",
                            bg="#b45309",
                        )
                    else:
                        hud.update(
                            f"🟢 正在录制 · {region_zh} 小段 {_idx}/{_tot} ({_lbl})",
                            f"已交还 AI 继续飞往节点 {f.get('node', 0)}/{_tn}  ·  按 F8 接管  ·  按 F10 急停",
                            bg="#065f46",
                        )
                elif ev == "focus_paused":
                    hud.update(
                        f"⚪ 已暂停（窗口失焦）· {region_zh} 小段 {_idx}/{_tot}",
                        "点击游戏窗口切回前台即自动续录  ·  按 F10 急停",
                        bg="#475569",
                    )
                elif ev == "focus_resumed":
                    hud.update(
                        f"🟢 正在录制 · {region_zh} 小段 {_idx}/{_tot} ({_lbl})",
                        f"已恢复前台续录（节点 {f.get('node', 0)}/{_tn}） · 按 F8 接管 · 按 F10 急停",
                        bg="#065f46",
                    )
                elif ev == "shiny_evidence_saved":
                    hud.update(
                        f"✨ 发现星彩！已保存证据小图 · {region_zh} 小段 {_idx}/{_tot}",
                        "已标记地图并存入星彩日历快照目录",
                        bg="#6d28d9",
                    )

            explorer = AutoSegmentExplorer(
                region=args.region, hub=hub, locator=locator, backend=backend,
                recorder=recorder, star_service=star_service, egg_marker=egg_marker, db_path=db_path,
                route_id=route_id, route_name=route_name,
                mount_vision=getattr(mount, "vision", None),
                should_stop=_f10_pressed,
                is_takeover_pressed=_f8_pressed,
                on_event=_on_explore_event,
            )
            result = explorer.explore_nodes(nodes)
            _log(f"[m{order_idx + 1}:result] ok={result.ok} reached={result.nodes_reached}/{result.total_nodes} "
                 f"reason={result.reason} elapsed={result.elapsed_sec}s shiny={result.shiny_count}")
            if result.segment:
                seg_dict = dict(result.segment)
                if tp_id:
                    seg_dict["teleportId"] = tp_id
                if args.only_micro > 0 and 0 <= order_idx < len(collected_segments):
                    seg_dict["index"] = order_idx
                    collected_segments[order_idx] = seg_dict
                else:
                    seg_dict["index"] = len(collected_segments)
                    collected_segments.append(seg_dict)
                # Checkpoint save after every segment!
                route_payload = {
                    "id": route_id,
                    "name": route_name,
                    "region": args.region,
                    "type": "route",
                    "loop": False,
                    "startTeleportId": start_tp_id,
                    "segments": collected_segments,
                }
                out_path.write_text(json.dumps(route_payload, ensure_ascii=False, indent=2), encoding="utf-8")
                _log(f"[checkpoint] saved {len(collected_segments)} segment(s) -> {out_path}")
                if args.import_to_library:
                    lib = upsert_route_to_library(route_payload)
                    _log(f"[library] upserted '{route_name}' ({route_id}) -> {lib}")
            if not result.ok:
                all_ok = False
                if result.reason == "emergency_stop":
                    break
        return 0 if (all_ok and collected_segments) else 1
    except Exception as exc:
        import traceback
        _log(f"[exception] {exc}\n{traceback.format_exc()}")
        return 9
    finally:
        try:
            backend.keyguard.release_all()
        except Exception:
            pass
        hub.stop()
        hud.close()
        if log_fp is not None:
            log_fp.close()


if __name__ == "__main__":
    raise SystemExit(main())
