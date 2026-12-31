"""Real map-transport actions on the shared frame/input bus.

No direct SendInput, no private capture thread: every key/click goes through the
injected ``InputBackend`` (KeyGuard protects releases) and every observation is
a frame from ``CaptureHub`` analyzed by ``OcrService``.  Normalized UI regions
are externalized in ``config/tasks.json`` under ``boss.teleport`` / ``shiny.refresh``.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import time
from typing import Any, Callable

from ..backends.session_bridge import SessionBridge  # noqa: F401  (typing convenience)
from ..perception.bigmap_locator import BigMapLocator
from ..perception.combat_hud import CombatHud
from ..perception.map_button_vision import detect_transport_button
from ..perception.ocr_service import OcrRegionResult
from .config_schema import ConfigStore, default_store
from .interrupts import InterruptManager, InterruptPriority
from .navigator import Pose

ROOT = Path(__file__).resolve().parents[3]

@dataclass
class TeleportOutcome:
    ok: bool
    reason: str = "ok"
    stage: str = ""
    beacon: dict | None = None
    distance: float | None = None
    detail: str = ""

class TeleportAborted(Exception):
    def __init__(self, priority: InterruptPriority, name: str):
        super().__init__(name)
        self.priority = priority
        self.name = name

class _StageFail(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

def _cfg_get(cfg: dict, key: str, default: Any) -> Any:
    value = cfg.get(key, default)
    return default if value is None else value

def _pose_xy(pose: Any) -> tuple[float, float] | None:
    if pose is None:
        return None
    if isinstance(pose, (tuple, list)) and len(pose) >= 2:
        return float(pose[0]), float(pose[1])
    x, y = getattr(pose, "x", None), getattr(pose, "y", None)
    if x is None or y is None:
        return None
    return float(x), float(y)

class MapTeleportService:
    def __init__(
        self,
        *,
        hub: Any,
        backend: Any,
        ocr: Any,
        config: dict | None = None,
        interrupts: InterruptManager | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        on_event: Callable[[str, dict], None] | None = None,
        beacons: dict[str, list[dict]] | None = None,
    ):
        self.cfg_store = ConfigStore() if config is None else None
        self.tasks_cfg = config or default_store().load("tasks")
        self.tp: dict = self.tasks_cfg.get("boss", {}).get("teleport", {}) or {}
        self.refresh_cfg: dict = self.tasks_cfg.get("shiny", {}).get("refresh", {}) or {}
        self.hub = hub
        self.backend = backend
        self.ocr = ocr
        self.interrupts = interrupts or InterruptManager(clock=clock)
        self.clock = clock
        self.sleep = sleep
        self.on_event = on_event
        self.hud = CombatHud(clock=clock)
        self.bigmap = BigMapLocator()
        self._last_seq = -1
        self.beacons = beacons if beacons is not None else self._load_beacons(_cfg_get(self.tp, "beacons_path", "public/map-assets/teleports.json"))
    # -- config / data ---------------------------------------------------
    def _load_beacons(self, path_text: str) -> dict[str, list[dict]]:
        path = Path(path_text)
        if not path.is_absolute():
            path = ROOT / path
        try:
            import json
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            regions = data.get("regions", {})
            result = {}
            for region, items in regions.items():
                entries = []
                for index, item in enumerate(items or []):
                    if isinstance(item, dict):
                        entry = dict(item)
                        entry.setdefault("id", f"tp_{region}_{index + 1:02d}")
                        entries.append(entry)
                result[str(region)] = entries
            return result
        except Exception:
            return {}
    def _emit(self, event: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(event, fields)
            except Exception:
                pass
    # -- interrupt / timing primitives -----------------------------------
    def _check_abort(self) -> None:
        if self.interrupts is None:
            return
        request = self.interrupts.triggering_now()
        if request is not None:
            raise TeleportAborted(request.priority, request.name)
    def _sleep(self, seconds: float) -> None:
        deadline = self.clock() + max(0.0, float(seconds))
        while True:
            self._check_abort()
            remaining = deadline - self.clock()
            if remaining <= 0:
                return
            self.sleep(min(0.05, remaining))
    def _mark_baseline(self) -> None:
        try:
            self._last_seq = max(self._last_seq, int(getattr(self.hub, "last_seq", self._last_seq)))
        except Exception:
            pass
    def _next_frame(self, deadline: float, predicate: Callable[[Any], bool] | None = None):
        while True:
            self._check_abort()
            remaining = deadline - self.clock()
            if remaining <= 0:
                return None
            started = self.clock()
            frame = self.hub.latest()
            if frame is None or frame.seq <= self._last_seq:
                frame = self.hub.wait_next(self._last_seq, timeout=min(0.05, remaining))
            if frame is not None and frame.seq > self._last_seq:
                self._last_seq = frame.seq
                if predicate is None or predicate(frame):
                    if self.clock() - started < 0.002:
                        # Offline/scripted hubs return instantly; pace the loop on the task clock.
                        self.sleep(min(0.01, max(0.0, deadline - self.clock())))
                    return frame
            if self.clock() - started < 0.002:
                self.sleep(min(0.01, max(0.0, deadline - self.clock())))
    def _wait_non_loading(self, timeout: float):
        deadline = self.clock() + max(0.0, float(timeout))
        return self._next_frame(deadline, lambda frame: not self.hud.is_loading_or_transition(frame.image))
    def _find_text(self, frame: Any, roi: list[float] | tuple, keywords: tuple[str, ...] | list[str], scale: float) -> tuple[float, float] | None:
        if not keywords or frame is None or self.ocr is None:
            return None
        result: OcrRegionResult = self.ocr.recognize_region(frame.image, tuple(roi), scale=float(scale))
        width, height = max(1, frame.width), max(1, frame.height)
        for line in result.lines:
            if float(line.get("score", 1.0)) < 0.55:
                continue
            cx = (float(line.get("x", 0)) + float(line.get("w", 0)) * 0.5) / width
            cy = (float(line.get("y", 0)) + float(line.get("h", 0)) * 0.5) / height
            if not (roi[0] - 0.005 <= cx <= roi[2] + 0.005 and roi[1] - 0.005 <= cy <= roi[3] + 0.005):
                continue
            compact = "".join(str(line.get("text", "")).split())
            if any(keyword and keyword in compact for keyword in keywords):
                return cx, cy
        return None
    def _find_text_in_roi(self, frame: Any, roi: list[float] | tuple, keywords: tuple[str, ...] | list[str], scale: float) -> tuple[float, float] | None:
        """Find OCR text and require its center to lie inside the target ROI."""
        return self._find_text(frame, roi, keywords, scale)
    def _recover_escape(self, close_wait: float) -> None:
        try:
            self.backend.tap_key("ESC", hold=float(_cfg_get(self.tp, "map_key_hold_sec", 0.06)))
        except Exception:
            pass
        try:
            self._sleep(close_wait)
        except TeleportAborted:
            pass
    # -- loading ---------------------------------------------------------
    def _wait_loading_finish(self) -> bool:
        enter_wait = float(_cfg_get(self.tp, "loading_enter_wait_sec", 2.5))
        settle = float(_cfg_get(self.tp, "loading_settle_sec", 0.6))
        poll = float(_cfg_get(self.tp, "loading_poll_sec", 0.12))
        timeout = float(_cfg_get(self.tp, "loading_timeout_sec", 18.0))
        enter_deadline = self.clock() + enter_wait
        last_frame = None
        loading_seen = False
        while self.clock() < enter_deadline:
            frame = self._next_frame(min(self.clock() + poll, enter_deadline))
            if frame is not None:
                last_frame = frame
                if self.hud.is_loading_or_transition(frame.image):
                    loading_seen = True
                    break
        if not loading_seen:
            return last_frame is not None and not self.hud.is_loading_or_transition(last_frame.image)
        deadline = self.clock() + timeout
        clear_since: float | None = None
        while self.clock() < deadline:
            frame = self._next_frame(min(self.clock() + poll, deadline))
            if frame is None:
                continue
            if self.hud.is_loading_or_transition(frame.image):
                clear_since = None
                continue
            if clear_since is None:
                clear_since = self.clock()
            if self.clock() - clear_since >= settle:
                return True
        return False
    # -- common map opening ---------------------------------------------
    def _open_map(self) -> Any:
        self._check_abort()
        self._mark_baseline()
        self.backend.tap_key(str(_cfg_get(self.tp, "map_key", "M")), hold=float(_cfg_get(self.tp, "map_key_hold_sec", 0.06)))
        self._sleep(float(_cfg_get(self.tp, "map_open_delay_sec", 1.1)))
        frame = self._wait_non_loading(float(_cfg_get(self.tp, "map_open_timeout_sec", 6.0)))
        if frame is None:
            raise _StageFail("map_open_timeout")
        return frame
    def _wait_panel(self, timeout_key: str) -> Any:
        frame = self._wait_non_loading(float(_cfg_get(self.tp, timeout_key, 1.5)))
        if frame is None:
            raise _StageFail("panel_timeout")
        return frame
    def _click(self, pos: tuple[float, float], hold_key: str) -> None:
        self._check_abort()
        self.backend.click_normalized(float(pos[0]), float(pos[1]), button="left", hold=float(_cfg_get(self.tp, hold_key, 0.045)))
    def locate_transport_button(self, frame: Any) -> dict:
        return detect_transport_button(getattr(frame, "image", frame), self.tp)
    # -- boss tracking + teleport ---------------------------------------
    def track_and_teleport_boss(self, boss_name: str) -> TeleportOutcome:
        stage = "open_map"
        map_open = False
        aborted = False
        try:
            if not bool(_cfg_get(self.tp, "enabled", True)):
                return TeleportOutcome(False, "disabled", stage)
            clean_boss = re.sub(r"\s+", "", boss_name or "")
            if not clean_boss:
                return TeleportOutcome(False, "invalid_boss", stage)
            self._emit("map_open", boss=boss_name)
            frame = self._open_map()
            map_open = True
            stage = "find_boss"
            min_chars = int(_cfg_get(self.tp, "boss_keyword_min_chars", 2))
            keywords = [clean_boss]
            if len(clean_boss) > min_chars:
                keywords.extend([clean_boss[:min_chars], clean_boss[-min_chars:]])
            pos = self._find_text_in_roi(frame, self.tp["scan_area"], tuple(keywords), float(_cfg_get(self.tp, "boss_ocr_scale", 1.35)))
            if pos is None:
                raise _StageFail("boss_not_found")
            offset = float(_cfg_get(self.tp, "boss_icon_offset_y", 0.024))
            click_pos = (pos[0], max(0.08, pos[1] - offset))
            stage = "select_boss"
            self._mark_baseline()
            self._click(click_pos, "click_hold_sec")
            self._mark_baseline()
            self._sleep(float(_cfg_get(self.tp, "select_wait_sec", 0.75)))
            panel = self._wait_panel("panel_timeout_sec")
            self._emit("boss_selected", boss=boss_name, x=round(click_pos[0], 4), y=round(click_pos[1], 4))
            track_scale = float(_cfg_get(self.tp, "track_ocr_scale", 1.5))
            direct_keywords = tuple(_cfg_get(self.tp, "direct_transport_keywords", ["传送"]))
            direct = self._find_text_in_roi(panel, self.tp["track_button_roi"], direct_keywords, track_scale)
            if direct is None:
                visual = self.locate_transport_button(panel)
                if visual.get("found"):
                    direct = tuple(visual["center"])
            if direct is not None:
                header = self._find_text_in_roi(panel, self.tp.get("target_header_roi", [0.74, 0.0, 1.0, 0.13]), (clean_boss,), track_scale)
                if header is None:
                    raise _StageFail("target_mismatch")
                stage = "confirm_transport"
                self._emit("transport_click", boss=boss_name, direct=True)
                self._mark_baseline()
                self._click(direct, "confirm_hold_sec")
                self._mark_baseline()
                self._sleep(float(_cfg_get(self.tp, "confirm_click_wait_sec", 0.4)))
                if not self._wait_loading_finish():
                    raise _StageFail("loading_timeout")
                map_open = False
                return TeleportOutcome(True, "ok", "direct_transport", detail=boss_name)
            track_pos = self._find_text_in_roi(panel, self.tp["track_button_roi"], tuple(_cfg_get(self.tp, "track_keywords", ["追踪", "取消追踪"])), track_scale)
            if track_pos is None:
                track_pos = tuple(self.tp.get("default_track_pos", [0.855, 0.928]))
            stage = "click_track"
            self._emit("track_click", boss=boss_name, x=round(track_pos[0], 4), y=round(track_pos[1], 4))
            self._mark_baseline()
            self._click(track_pos, "click_hold_sec")
            self._mark_baseline()
            self._sleep(float(_cfg_get(self.tp, "track_click_wait_sec", 0.75)))
            stage = "wait_dialog"
            dialog = self._wait_non_loading(float(_cfg_get(self.tp, "dialog_timeout_sec", 1.5)))
            dialog_hit = None
            if dialog is not None:
                dialog_hit = self._find_text_in_roi(dialog, self.tp["dialog_roi"], tuple(_cfg_get(self.tp, "dialog_keywords", ["是否传送", "目标附近", "传送至"])), float(_cfg_get(self.tp, "dialog_ocr_scale", 1.4)))
            if dialog is None or dialog_hit is None:
                if bool(_cfg_get(self.tp, "no_dialog_closes_map", True)):
                    self._recover_escape(float(_cfg_get(self.tp, "close_map_wait_sec", 0.7)))
                    map_open = False
                    return TeleportOutcome(True, "no_dialog", "tracked_no_dialog", detail=boss_name)
                raise _StageFail("dialog_timeout")
            stage = "click_confirm"
            confirm = self._find_text_in_roi(dialog, self.tp.get("confirm_roi", [0.48, 0.56, 0.68, 0.72]), tuple(_cfg_get(self.tp, "confirm_keywords", ["确认", "确定", "传送"])), float(_cfg_get(self.tp, "dialog_ocr_scale", 1.4)))
            if confirm is None:
                confirm = tuple(self.tp.get("default_confirm_pos", [0.583, 0.669]))
            self._emit("confirm_click", boss=boss_name, x=round(confirm[0], 4), y=round(confirm[1], 4))
            self._mark_baseline()
            self._click(confirm, "confirm_hold_sec")
            self._mark_baseline()
            self._sleep(float(_cfg_get(self.tp, "confirm_click_wait_sec", 0.4)))
            stage = "wait_loading"
            if not self._wait_loading_finish():
                raise _StageFail("loading_timeout")
            map_open = False
            return TeleportOutcome(True, "ok", "confirmed_transport", detail=boss_name)
        except TeleportAborted as exc:
            aborted = True
            reason = "emergency_stop" if exc.priority >= InterruptPriority.EMERGENCY_STOP else f"interrupted:{exc.name}"
            return TeleportOutcome(False, reason, stage)
        except _StageFail as exc:
            reason = exc.reason
            if map_open:
                self._recover_escape(float(_cfg_get(self.tp, "close_map_wait_sec", 0.7)))
            self._emit("teleport_failed", stage=stage, reason=reason, boss=boss_name)
            return TeleportOutcome(False, reason, stage, detail=boss_name)
        finally:
            if aborted or not self.backend.keyguard.empty:
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
    # -- nearest beacon teleport ----------------------------------------
    def _beacon_keywords(self, beacon: dict) -> tuple[str, ...]:
        name = re.sub(r"\s+", "", str(beacon.get("name", "")))
        values = [name, name.replace("·", "")]
        if "·" in name:
            prefix, suffix = name.split("·", 1)
            if prefix:
                values.append(prefix)
            if bool(_cfg_get(self.tp, "beacon_keywords_use_suffix", False)) and suffix:
                values.append(suffix)
        return tuple(dict.fromkeys(item for item in values if item))
    def _beacon_click_pos(self, frame: Any, beacon: dict) -> tuple[float, float] | None:
        mapping = self.tp.get("beacon_screen_map", {}) or {}
        if mapping.get("enabled"):
            xr = mapping.get("x_range", [0.06, 0.92])
            yr = mapping.get("y_range", [0.06, 0.90])
            bx = float(beacon.get("x", 0)) / 8192.0
            by = float(beacon.get("y", 0)) / 8192.0
            return xr[0] + bx * (xr[1] - xr[0]), yr[0] + by * (yr[1] - yr[0])
        pos = self._find_text_in_roi(frame, self.tp["scan_area"], self._beacon_keywords(beacon), float(_cfg_get(self.tp, "boss_ocr_scale", 1.35)))
        if pos is None:
            return None
        offset = float(_cfg_get(self.tp, "beacon_icon_offset_y", 0.024))
        return pos[0], max(0.08, pos[1] - offset)
    def teleport_to_nearest_beacon(self, pose: Any = None, region: str = "xysg", beacon_id: str | None = None) -> TeleportOutcome:
        stage = "select_beacon"
        map_open = False
        aborted = False
        try:
            xy = _pose_xy(pose)
            candidates = self.beacons.get(region, [])
            if xy is None and beacon_id is None:
                return TeleportOutcome(False, "no_pose", stage)
            if not candidates:
                return TeleportOutcome(False, "no_beacon", stage)
            pose_obj = Pose(xy[0] if xy else 0.0, xy[1] if xy else 0.0)
            named = [item for item in candidates if str(item.get("id", "")) == beacon_id] if beacon_id else []
            if beacon_id and not named:
                raise _StageFail("unknown_beacon")
            pool = named or candidates
            beacon = min(pool, key=lambda item: math.hypot(float(item.get("x", 0)) - pose_obj.x, float(item.get("y", 0)) - pose_obj.y))
            distance = math.hypot(float(beacon.get("x", 0)) - pose_obj.x, float(beacon.get("y", 0)) - pose_obj.y) if xy else 0.0
            self._emit("beacon_selected", beacon=beacon.get("name"), distance=round(distance, 1), region=region)
            frame = self._open_map()
            map_open = True
            stage = "find_beacon"
            click_pos = None
            bigmap_used = False
            if not (self.tp.get("beacon_screen_map") or {}).get("enabled"):
                from .teleport_macro import locate_and_drag_beacon_on_bigmap
                click_pos = locate_and_drag_beacon_on_bigmap(
                    frame=frame, region=region, beacon=beacon, bigmap=self.bigmap, backend=self.backend,
                    next_frame=lambda: self._wait_non_loading(1.5), sleep=self._sleep,
                    on_event=lambda ev, f: self._emit(ev, **f),
                )
                bigmap_used = click_pos is not None
            if click_pos is None:
                # A drag or map animation invalidates the original screen coordinates.
                self._mark_baseline()
                fresh = self._wait_non_loading(1.5)
                if fresh is not None:
                    click_pos = self._beacon_click_pos(fresh, beacon)
            if click_pos is None:
                raise _StageFail("beacon_not_found")
            stage = "select_beacon_click"
            self._mark_baseline()
            self._click(click_pos, "click_hold_sec")
            self._mark_baseline()
            self._sleep(float(_cfg_get(self.tp, "select_wait_sec", 0.75)))
            panel = self._wait_panel("panel_timeout_sec")
            track_scale = float(_cfg_get(self.tp, "track_ocr_scale", 1.5))
            direct = self._find_text_in_roi(panel, self.tp["track_button_roi"], tuple(_cfg_get(self.tp, "direct_transport_keywords", ["传送"])), track_scale)
            if direct is None:
                visual = self.locate_transport_button(panel)
                if visual.get("found"):
                    direct = tuple(visual["center"])
            if direct is None:
                self._sleep(0.35)
                self._mark_baseline()
                panel = self._wait_panel("panel_timeout_sec")
                visual = self.locate_transport_button(panel)
                if visual.get("found"):
                    direct = tuple(visual["center"])
                else:
                    direct = self._find_text_in_roi(panel, self.tp["track_button_roi"], tuple(_cfg_get(self.tp, "direct_transport_keywords", ["传送"])), track_scale)
            if direct is None:
                raise _StageFail("transport_button_not_found")
            stage = "click_transport"
            self._emit("transport_click", beacon=beacon.get("name"), direct=True)
            self._mark_baseline()
            self._click(direct, "confirm_hold_sec")
            self._mark_baseline()
            self._sleep(float(_cfg_get(self.tp, "confirm_click_wait_sec", 0.4)))
            stage = "wait_dialog"
            dialog = self._wait_non_loading(float(_cfg_get(self.tp, "dialog_timeout_sec", 1.5)))
            dialog_hit = (
                self._find_text_in_roi(dialog, self.tp["dialog_roi"], tuple(_cfg_get(self.tp, "dialog_keywords", ["是否传送", "目标附近", "传送至"])), float(_cfg_get(self.tp, "dialog_ocr_scale", 1.4)))
                if dialog is not None else None
            )
            if dialog_hit is None and not (bigmap_used or beacon_id):
                raise _StageFail("dialog_timeout")
            if dialog_hit is not None:
                confirm = self._find_text_in_roi(dialog, self.tp.get("confirm_roi", [0.48, 0.56, 0.68, 0.72]), tuple(_cfg_get(self.tp, "confirm_keywords", ["确认", "确定", "传送"])), float(_cfg_get(self.tp, "dialog_ocr_scale", 1.4)))
                if confirm is None:
                    confirm = tuple(self.tp.get("default_confirm_pos", [0.583, 0.669]))
                stage = "click_confirm"
                self._emit("confirm_click", beacon=beacon.get("name"), x=round(confirm[0], 4), y=round(confirm[1], 4))
                self._mark_baseline()
                self._click(confirm, "confirm_hold_sec")
                self._mark_baseline()
                self._sleep(float(_cfg_get(self.tp, "confirm_click_wait_sec", 0.4)))
            self._mark_baseline()
            self._sleep(float(_cfg_get(self.tp, "confirm_click_wait_sec", 0.4)))
            stage = "wait_loading"
            if not self._wait_loading_finish():
                raise _StageFail("loading_timeout")
            map_open = False
            return TeleportOutcome(True, "ok", "beacon_transport", beacon=dict(beacon), distance=round(distance, 2))
        except TeleportAborted as exc:
            aborted = True
            reason = "emergency_stop" if exc.priority >= InterruptPriority.EMERGENCY_STOP else f"interrupted:{exc.name}"
            return TeleportOutcome(False, reason, stage)
        except _StageFail as exc:
            if map_open:
                self._recover_escape(float(_cfg_get(self.tp, "close_map_wait_sec", 0.7)))
            self._emit("teleport_failed", stage=stage, reason=exc.reason, region=region)
            return TeleportOutcome(False, exc.reason, stage)
        finally:
            if aborted or not self.backend.keyguard.empty:
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
    # -- shiny route/line refresh ---------------------------------------
    def refresh_line(self) -> bool:
        cfg = self.refresh_cfg
        if not bool(cfg.get("enabled", True)):
            return False
        map_open = False
        aborted = False
        try:
            self._check_abort()
            self._mark_baseline()
            self.backend.tap_key(str(cfg.get("map_key", _cfg_get(self.tp, "map_key", "M"))), hold=float(_cfg_get(self.tp, "map_key_hold_sec", 0.06)))
            self._sleep(float(_cfg_get(self.tp, "map_open_delay_sec", 1.1)))
            map_open = True
            frame = self._wait_non_loading(float(_cfg_get(self.tp, "map_open_timeout_sec", 6.0)))
            if frame is None:
                raise _StageFail("map_open_timeout")
            pos = self._find_text_in_roi(frame, cfg.get("scan_roi", [0.06, 0.06, 0.92, 0.90]), tuple(cfg.get("keywords", ["切线", "换线"])), float(cfg.get("ocr_scale", 1.3)))
            if pos is None:
                raise _StageFail("refresh_button_not_found")
            self._emit("refresh_click", x=round(pos[0], 4), y=round(pos[1], 4))
            self._mark_baseline()
            self._click(pos, "click_hold_sec")
            self._mark_baseline()
            self._sleep(float(_cfg_get(self.tp, "select_wait_sec", 0.75)))
            dialog = self._wait_non_loading(float(cfg.get("dialog_timeout_sec", 2.0)))
            if dialog is not None:
                confirm = self._find_text_in_roi(dialog, cfg.get("confirm_roi", [0.30, 0.35, 0.72, 0.75]), tuple(cfg.get("header_keywords", ["确认", "确定", "切换"])), 1.4)
                if confirm is None:
                    raise _StageFail("refresh_confirm_not_found")
                self._mark_baseline()
                self._click(confirm, "confirm_hold_sec")
                self._mark_baseline()
                self._sleep(float(_cfg_get(self.tp, "confirm_click_wait_sec", 0.4)))
                settled = self._wait_loading_finish()
                map_open = False
                return settled
            raise _StageFail("refresh_dialog_not_found")
        except TeleportAborted:
            aborted = True
            return False
        except _StageFail:
            if map_open:
                self._recover_escape(float(_cfg_get(self.tp, "close_map_wait_sec", 0.7)))
            return False
        finally:
            if aborted or not self.backend.keyguard.empty:
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
