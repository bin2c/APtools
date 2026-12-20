"""Local AP-108/109 trajectory adapter. Only normalized JSON is read at runtime."""
from __future__ import annotations

import json
from pathlib import Path
import time
from copy import deepcopy

from automation.backends.capture_hub import Frame
from automation.backends.input_backend import ForegroundInputBackend
from automation.core.config_schema import default_store
from automation.core.interrupts import InterruptManager, InterruptPriority, InterruptRequest
from automation.core.map_teleport import MapTeleportService
from automation.core.mount_controller import MountController
from automation.core.navigator import Route
from automation.perception.locator_service import LocatorService
from automation.perception.ocr_service import OcrService
from automation.tasks.auto_route import AutoRouteTask

ROOT = Path(__file__).resolve().parent / "boss_presets"


def load_preset(name):
    key = json.loads((ROOT / "index.json").read_text("utf8")).get(name)
    if not key:
        return None
    path = (ROOT / (key + ".json")).resolve()
    if path.parent != ROOT.resolve():
        raise ValueError("首领路线目录无效")
    data = json.loads(path.read_text("utf8"))
    if data["name"] != name:
        raise ValueError("首领路线名称不匹配")
    return data


def challenge_route(name):
    # A challenge teleport has a separate fixed spawn and map icon.
    if name != "森彩灵蝶":
        return None
    source = load_preset("雷雷云")
    anchor = source["anchor"]
    if anchor["category"] != "boss" or anchor["name"] != name:
        return None
    return dict(name=name, region=source["region"], anchor=anchor, land=None, lift={},
                points=[anchor["landing"], [anchor["x"], anchor["y"]]])


def build_route(data):
    pts, land = data["points"], data["land"]
    segments = []
    if land:
        segments.append(dict(index=0, mode="fly", action="move", waypoints=pts[:land]))
    segments.append(dict(index=len(segments), mode="walk", action="move", waypoints=pts[land or 0:]))
    return Route.from_dict(dict(id="boss_"+data["anchor"]["id"], name=data["name"],
        region=data["region"], startTeleportId=data["anchor"]["id"], segments=segments))


class SharedFrames:
    """Use the existing Boss window capture, including its client-area crop."""
    def __init__(self, cap, stop):
        self.cap, self.stop = cap, stop
        self.last_seq = 0
        self.frame = None

    def latest(self):
        sample = self.cap.latest
        if self.stop.is_set() or sample is None:
            return None
        stamp = sample[0]
        if time.monotonic() - stamp > .6:
            return None
        if self.frame is None or stamp > self.frame.ts:
            image = self.cap.wait_frame(timeout=.05, stop=self.stop)
            if image is None:
                return None
            self.last_seq += 1
            self.frame = Frame(self.last_seq, stamp, time.time(), image)
        return self.frame

    def wait_next(self, seq, timeout):
        deadline = time.monotonic() + timeout
        while not self.stop.is_set() and time.monotonic() < deadline:
            frame = self.latest()
            if frame is not None and frame.seq > seq:
                return frame
            self.stop.wait(.008)
        return None


class StopAware(InterruptManager):
    def __init__(self, stop):
        super().__init__()
        self.stop = stop

    def triggering_now(self):
        if self.stop.is_set():
            return InterruptRequest(InterruptPriority.EMERGENCY_STOP, "停止")
        return super().triggering_now()


class PresetTask(AutoRouteTask):
    def _blackbox(self, reason, extra=None):
        self._emit("diagnostic", reason=reason, details=extra or {})

    def _state_locate_timeout(self, ctx):
        fix = self.locator.last_fix() if hasattr(self.locator,"last_fix") else None
        self._emit("landing_check", actual=(fix.region, round(fix.x), round(fix.y)) if fix else None)
        if ctx.expected_anchor and fix and hasattr(self.locator,"reset"):
            self.locator.reset()
        return super()._state_locate_timeout(ctx)

    def _state_follow_tick(self, ctx):
        if getattr(self, "hp_visible", None) and ctx.pose and not self.stop.is_set():
            end = self.route.waypoints[-1]
            if (ctx.pose.x-end.x)**2 + (ctx.pose.y-end.y)**2 <= 90**2:
                frame = self.hub.latest()
                if frame is not None and self.hp_visible(frame.image):
                    self._release_motion(force_all=True)
                    ctx.done = True
                    return None
        return super()._state_follow_tick(ctx)


    def _apply_motion(self, cmd):
        if self.stop.is_set():
            self._release_motion(force_all=True)
            return
        super()._apply_motion(cmd)
        # Only replay the lift for the current sample, never a burst of missed inputs.
        idx = cmd.target_index
        if cmd.forward and idx in self.lifts and not self.stop.is_set():
            hold = min(.6, max(.03, self.lifts.pop(idx)))
            self.backend.key_down("SPACE")
            try:
                self.stop.wait(hold)
            finally:
                self.backend.key_up("SPACE")


def follow_preset(data, hwnd, cap, stop, report, hp_visible):
    route = build_route(data)
    anchor = data["anchor"]
    report(f"预设路线 · {route.name}，传送至{anchor['name']}")
    hub = SharedFrames(cap, stop)
    interrupts = StopAware(stop)
    backend = ForegroundInputBackend(default_store().load("combat")["keymap"])
    backend.set_target_hwnd(hwnd)
    locator = None
    try:
        locator = LocatorService()
        def map_event(stage, fields):
            if stage in ("transport_click","confirm_click","bigmap_locked","bigmap_retry","teleport_failed"):
                label = {"transport_click":"点击传送","confirm_click":"确认传送","bigmap_locked":"已定位地图目标",
                         "bigmap_retry":"正在重新查找地图目标","teleport_failed":"传送失败"}[stage]
                report(f"{label} {anchor['name']} " + str(fields.get("reason","")))

        service = MapTeleportService(hub=hub, backend=backend, interrupts=interrupts,
            ocr=OcrService(), on_event=map_event, beacons={route.region:[anchor]})
        mount = MountController(hub, backend, interrupts=interrupts)

        def teleport(_pose):
            outcome = service.teleport_to_nearest_beacon(None, route.region, anchor["id"])
            if outcome.ok:
                # Icon and actual spawn can be hundreds of map units apart.
                x, y = anchor["landing"]
                outcome.beacon = dict(anchor, x=x, y=y)
                locator.expect_landing(route.region, x, y)
                report(f"正在核对落点 ({x:.0f}, {y:.0f})")
            else:
                report(f"未完成传送，请检查{anchor['name']}是否已解锁及当前地图区域")
            return outcome

        def event(kind, fields):
            if kind == "landing_check":
                report(f"落点不符，实际 {fields['actual']}" if fields["actual"] else "暂时未识别到小地图位置")
            elif kind == "diagnostic":
                report(f"路线诊断 {fields['reason']} {fields['details']}")
            elif kind == "start_align" and fields.get("stage") == "verified":
                report(f"传送落点已确认，偏差 {fields['distance']}")
            elif kind == "following" and "pose" in fields:
                report(f"路点 {fields['waypoint']+1}/{len(route.waypoints)} 位置 {fields['pose']} " +
                       ("前进" if fields.get("forward") else "调整方向"))
            elif kind == "following" and "waypoint" in fields:
                report(f"沿预设路线移动 {min(len(route.waypoints), fields['waypoint']+1)}/{len(route.waypoints)}")
            elif kind == "mount_ready" and not fields.get("ok"):
                report("未确认坐骑状态，正在尝试接续路线")
            elif kind == "start_align" and fields.get("stage") == "unverified":
                report("未确认传送落点")

        nav = deepcopy(default_store().load("navigation"))
        cfg = deepcopy(default_store().load("tasks"))
        nav["follow"].update(waypoint_accept_radius=15, arrival_radius=18)
        cfg["route"]["segment_arrival_radius"] = 18
        task = PresetTask(hub=hub, backend=backend, locator=locator, route=route, config=cfg,
            nav_config=nav, interrupts=interrupts, mount_controller=mount,
            start_teleport_handler=teleport, on_event=event)
        task.stop = stop
        task.hp_visible = hp_visible
        task.lifts = {int(i):v for i,v in data["lift"].items()}
        result = task.run(max_rounds=1, timeout_sec=200, stop_event=stop, resume=False)
        if result.status != "finished" or stop.is_set():
            return False
        if data["land"]:
            if not mount.ensure_mode("walk").ok or stop.is_set():
                report("未确认下坐骑，暂停接战")
                return False
        report("已到路线终点，等待首领血条")
        deadline = time.monotonic()+8
        while not stop.is_set() and time.monotonic() < deadline:
            frame = hub.wait_next(hub.last_seq, .3)
            if frame is not None and hp_visible(frame.image):
                return True
        return False
    finally:
        backend.close()
        if locator is not None:
            locator.close()
