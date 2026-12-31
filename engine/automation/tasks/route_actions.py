"""Reusable route segment actions (collect F-spam) and prompt detection glue."""

from __future__ import annotations

import math
from .pickup_loop import f_glyph, PICKUP_SPIRAL, PICKUP_STEPS, STEP_HOLD, STEP_SETTLE, use_pickup_loop
import re
from typing import Any

from ..core.contracts import map_transform, wrap_deg
from ..core.ground_approach import SECTORS_8, proportional_pulse, sector_index
from ..core.route_calibrate import calibrate_collect_endpoint
from ..core.route_policy import is_chest_route, is_egg_route
from ..perception.dark_mimic import has_dark_mimic, has_mimic_or_enemy
from ..perception.heading import camera_from_frame
from ..perception.nav_vision import InteractDetector
from ..perception.popup_guard import (
    SAFE_BLANK_CLICK,
    _get_shared_ocr,
    _is_blurred_modal_backdrop,
    detect_daily_reward_popup,
)

_CHEST_INTERACT_KEYWORDS = (
    "开启", "宝箱", "打开", "精致", "普通宝箱", "珍贵", "华丽", "神秘宝箱", "遗失宝箱", "封存", "星晶",
)
_EGG_INTERACT_KEYWORDS = (
    "神秘的蛋", "奇波蛋", "的蛋", "神秘的", "神密的", "秘的蛋",
)
_FORBIDDEN_F_KEYWORDS = (
    "对话", "交谈", "聊天", "传送", "激活", "锚点", "信标", "进入", "离开",
    "烹饪", "制作", "合成", "查看", "阅读", "告示", "石碑", "休息", "坐下",
    "商店", "购买", "委托", "挑战", "副本", "秘境", "孵化", "升级", "培养",
)
_REWARD_POPUP_KEYWORDS = ("点击下方空白处关闭", "点击界面任意处关闭", "界面任意处关闭", "点击任意位置", "奇波蛋", "获得")


def _chunk_spiral_steps(
    spiral: tuple[tuple[str, float], ...],
    max_step_sec: float = 0.18,
) -> tuple[tuple[str, float, int], ...]:
    """Break the compact 2-ring spiral into short walk steps (`<= 0.18s`) with ring index
    so the character walks one tight step, stops completely to check [F], then takes the next step."""
    out: list[tuple[str, float, int]] = []
    for leg_idx, (key, dur) in enumerate(spiral):
        ring = 1 if leg_idx < 5 else 2
        chunks = max(1, int(math.ceil(dur / max_step_sec)))
        sub_dur = round(dur / chunks, 3)
        for _ in range(chunks):
            out.append((key, sub_dur, ring))
    return tuple(out)


_STEP_STOP_SPIRAL: tuple[tuple[str, float, int], ...] = _chunk_spiral_steps(PICKUP_SPIRAL, max_step_sec=0.18)
_STEP_STOP_PAUSE_SEC: float = 0.24


def classify_f_label(
    text: str | None,
    *,
    is_egg: bool,
    is_chest: bool,
    after_first_tap: bool = False,
) -> str:
    """Classify an OCR-read [F] prompt label as 'match', 'forbidden', or 'wrong'.

    Prevents pressing [F] (and calibrating coordinates) on nearby NPCs, flowers,
    teleports, signboards, or other unrelated interactables during spiral search.
    """
    clean = re.sub(r"[\s?？!！·。.@]+", "", str(text or ""))
    if not clean:
        return "wrong"
    if any(kw in clean for kw in _FORBIDDEN_F_KEYWORDS):
        return "forbidden"
    if is_egg:
        if "宝箱" in clean:
            return "wrong"
        if any(kw in clean for kw in _EGG_INTERACT_KEYWORDS):
            return "match"
        if len(clean) >= 2 and clean.endswith("蛋"):
            return "match"
        # Common PaddleOCR misreads of "神秘的蛋？？" at small UI font sizes (蛋 -> 量/重/茧/蚕/蜚/蛮)
        raw_str = str(text or "")
        if ("?" in raw_str or "？" in raw_str) and ("的" in clean or "神秘" in clean or "奇波" in clean):
            return "match"
        return "wrong"
    if is_chest:
        if any(kw in clean for kw in _CHEST_INTERACT_KEYWORDS):
            return "match"
        if after_first_tap and ("拾取" in clean or "采集" not in clean):
            return "match"
        return "wrong"
    return "match"


class CollectAction:
    """Dismount once, then tap F until all interact prompts disappear or timeout.

    On daily random chest routes (``route.id`` starting with ``chest_``):
    - Starts timing AFTER dismount completes + short settle so landing animation never eats the budget;
    - Scans the full multi-row [F] interact column (y=0.50..0.82) via visual [F] keycap + fast ROI OCR;
    - Takes one short forward micro-step (0.32s W) if stopped slightly short of the chest interact radius;
    - Keeps pressing F until prompts stay gone for 3 frames / 0.75s (collecting spilled drops & dismissing
      reward banners), then watches up to ``mimic_wait_sec`` (3.0s) for a dark-element mimic chest.
    """

    def __init__(self, task: Any):
        self.task = task
        cfg = task.nav_cfg.get("collect", {})
        self.cfg = cfg
        self.key = str(cfg.get("key", "F"))
        self.hold = float(cfg.get("hold_sec", 0.06))
        self.interval = float(cfg.get("interval_sec", 0.24))
        self.timeout = float(cfg.get("timeout_sec", 12.0))
        self.min_taps = int(cfg.get("min_taps", 2))
        self.stop_when_gone = bool(cfg.get("stop_when_prompt_gone", True))
        self.mimic_wait_sec = float(cfg.get("mimic_wait_sec", 3.0))
        self.chest_empty_timeout_sec = float(cfg.get("chest_empty_timeout_sec", 4.2))
        self.chest_clear_sec = float(cfg.get("chest_clear_sec", 0.85))
        # Daily random chest mode: press ANY detected [F] glyph immediately without slow OCR filtering,
        # clearing every stacked [F] item at the spot before moving on.
        self.chest_press_any_f = bool(cfg.get("chest_press_any_f", True))
        self.max_chest_f_taps = int(cfg.get("max_chest_f_taps", 12))
        self.detector = InteractDetector({
            "roi": cfg.get("prompt_roi", [0.588, 0.495, 0.752, 0.552]),
            "key_roi": cfg.get("key_roi"),
            "white_s_max": cfg.get("white_s_max", 60), "white_v_min": cfg.get("white_v_min", 185),
            "min_white_ratio": cfg.get("min_white_ratio", 0.25),
            "max_white_ratio": cfg.get("max_white_ratio", 1.0),
            "key_white_min": cfg.get("key_white_min", 0.0),
            "key_white_max": cfg.get("key_white_max", 0.85),
            "template": cfg.get("template"),
        })
        self.started_at = 0.0
        self.deadline = 0.0
        self.next_tap_at = 0.0
        self.taps = 0
        self.saw_prompt = False
        self.aborted = False
        self.finished = False
        self.is_chest_route = False
        self.is_egg_route = False
        self.egg_reward_confirmed = False
        self.phase = "interact"  # "interact" | "mimic_watch"
        self.mimic_deadline = 0.0
        self.next_mimic_check = 0.0
        self._clear_since: float | None = None
        self._clear_frames: int = 0
        self._reward_seen = False
        self._f_candidate = None
        self._loop_enabled = False
        self._micro_step_done: bool = False
        self._micro_step_count: int = 0
        self._target_xy: tuple[float, float] | None = None
        self._segment_index: int | None = None
        self._spiral_key: str | None = None
        self._spiral_keys: tuple[str, ...] = ()
        self._spiral_until: float = 0.0
        self._pickup_xy: tuple[float, float] | None = None
        self._calibrated: bool = False
        self._last_skipped_label: str | None = None
        self._last_verified_label: str | None = None
        self._inspect_until: float = 0.0
        self._skip_cooldown_until: float = 0.0
        self._next_ocr_at: float = 0.0
        self._last_ocr_prompt: bool = False
        # Closed-loop 2D GPS ground positioning state (daily random chests & recorded routes)
        self._tune_done: bool = False
        self._tune_steps: int = 0
        self._tune_correction: int = 0
        self._tune_corrected: bool = False
        self._tune_reverse_slot: int | None = None
        self._tune_last_pos: tuple[float, float] | None = None
        self._tune_last_slot: int | None = None
        self._tune_last_bearing: float | None = None
        self._tune_stalled: int = 0
        self._tune_rim_hops: int = 0
        self._tune_wiggle_step: int = 0
        self._tune_budget_ext: float = 0.0
        self._tune_in_flight: bool = False
        self._brake_keys: tuple[str, ...] = ()
        self._mimic_streak: int = 0
        self._mimic_engaged: bool = False
        self._segment_calibrated: bool = False
        self._segment_ref: Any = None

    def start(self, ctx: Any, segment: Any) -> str:
        route_obj = getattr(self.task, "route", None)
        self.is_chest_route = is_chest_route(route_obj)
        self.is_egg_route = is_egg_route(route_obj)
        self.egg_reward_confirmed = False
        smart_collect = self.is_chest_route or self.is_egg_route
        self.taps = 0
        self.saw_prompt = False
        self.aborted = False
        self.finished = False
        self.phase = "interact"
        self.mimic_deadline = 0.0
        self.next_mimic_check = 0.0
        self._clear_since = None
        self._clear_frames = 0
        self._micro_step_done = False
        self._micro_step_count = 0
        self._target_xy = None
        self._segment_index = getattr(segment, "index", None)
        self._spiral_key = None
        self._spiral_keys = ()
        self._spiral_until = 0.0
        self._pickup_xy = None
        self._calibrated = False
        self._last_skipped_label = None
        self._last_verified_label = None
        self._inspect_until = 0.0
        self._skip_cooldown_until = 0.0
        self._ocr_budget_ext = 0.0
        self._brake_key = None
        self._brake_keys = ()
        self._brake_rebound_used = False
        self._chest_counted = False
        self._egg_counted = False
        self._tune_done = False
        self._tune_steps = 0
        self._tune_correction = 0
        self._tune_corrected = False
        self._tune_reverse_slot = None
        self._tune_last_pos = None
        self._tune_last_slot = None
        self._tune_last_bearing = None
        self._tune_stalled = 0
        self._tune_rim_hops = 0
        self._tune_wiggle_step = 0
        self._tune_budget_ext = 0.0
        self._tune_in_flight = False
        self._mimic_streak = 0
        self._mimic_engaged = False
        self._segment_calibrated = bool(getattr(segment, "calibrated", False))
        self._segment_ref = segment
        wps = getattr(segment, "waypoints", None) or []
        if wps:
            last_wp = wps[-1]
            if hasattr(last_wp, "x") and hasattr(last_wp, "y"):
                self._target_xy = (float(last_wp.x), float(last_wp.y))
        self._next_ocr_at = 0.0
        self._last_ocr_prompt = False
        self.task._release_motion()
        controller = getattr(self.task, "mount_controller", None)
        dismounted = False
        if controller is not None:
            from_fly = getattr(segment, "mode", None) == "fly"
            try:
                if from_fly:
                    try:
                        result = controller.ensure_mode("walk", from_fly=True)
                    except TypeError:
                        result = controller.ensure_mode("walk")
                else:
                    result = controller.ensure_mode("walk")
            except Exception as exc:
                self.task._emit("collect", stage="dismount", ok=False, reason=str(exc))
                return "failed"
            ok = bool(getattr(result, "ok", result is True))
            reason = str(getattr(result, "reason", "") or "")
            state = str(getattr(result, "state", "") or "")
            dismounted = ok and reason not in ("already_walk", "unchanged", "already")
            self.task._emit("collect", stage="dismount", ok=ok, reason=reason, mountState=state,
                            action=getattr(segment, "action", "collect"))
            if not ok and (reason.startswith("emergency") or reason.startswith("interrupted")):
                self.aborted = True
                return "aborted"
            # If ensure_mode timed out while still visibly mounted/flying, force one clean dismount tap
            # so we never stand at a chest/egg spamming F on top of a mount!
            if smart_collect and not ok and state in ("mount", "fly"):
                try:
                    tkey = str(getattr(controller, "toggle_key", "T") or "T")
                    self.task.backend.tap_key(tkey, hold=0.07)
                    if hasattr(self.task, "sleep"):
                        self.task.sleep(0.55)
                    dismounted = True
                except Exception:
                    pass
        # Start timing AFTER dismount finishes so landing animation never eats chest_empty_timeout_sec!
        now = self.task.clock()
        settle = 0.35 if (smart_collect and dismounted) else (0.12 if smart_collect else 0.0)
        self.started_at = now + settle
        self._reward_seen = False
        self._f_candidate = None
        self._loop_enabled = self.is_chest_route or use_pickup_loop(route_obj, self.is_chest_route, self.is_egg_route)
        self.deadline = self.started_at + (max(self.timeout, 26.0) if self._loop_enabled else (min(self.timeout, 12.0) if smart_collect else self.timeout))
        self._step_after = self.started_at + .35
        self.next_tap_at = self.started_at
        self._next_ocr_at = self.started_at
        return "started"

    def _press_motion_keys(self, keys: tuple[str, ...]) -> bool:
        pressed: list[str] = []
        try:
            for k in keys:
                self.task.backend.key_down(k)
                pressed.append(k)
        except Exception:
            for k in reversed(pressed):
                try:
                    self.task.backend.key_up(k)
                except Exception:
                    pass
            try:
                self.task.backend.keyguard.release_all()
            except Exception:
                pass
            return False
        self._spiral_keys = tuple(pressed)
        self._spiral_key = pressed[0] if pressed else None
        return True

    def _release_spiral_key(self) -> None:
        keys = self._spiral_keys or ((self._spiral_key,) if self._spiral_key is not None else ())
        if not keys:
            return
        self._spiral_key = None
        self._spiral_keys = ()
        self._spiral_until = 0.0
        for key in reversed(keys):
            try:
                if hasattr(self.task.backend, "key_up"):
                    self.task.backend.key_up(key)
            except Exception:
                try:
                    self.task.backend.keyguard.release_all()
                except Exception:
                    pass

    def _locate_canvas_pose(self, ctx: Any, frame: Any) -> tuple[float, float] | None:
        locator = getattr(self.task, "locator", None)
        if frame is not None and locator is not None and hasattr(locator, "locate"):
            try:
                img = getattr(frame, "image", None)
                fix = locator.locate(img) if img is not None else None
                if fix is not None and getattr(fix, "x", None) is not None and getattr(fix, "y", None) is not None:
                    return (float(fix.x), float(fix.y))
            except Exception:
                pass
        pose = getattr(ctx, "pose", None) if ctx is not None else None
        if pose is not None and getattr(pose, "x", None) is not None and getattr(pose, "y", None) is not None:
            return (float(pose.x), float(pose.y))
        return None

    def _execute_rim_hop(self, keys: tuple[str, ...], follow: float) -> bool:
        """Forward jump over a terrain curb or obstacle lip (`keys+SPACE -> keys`)."""
        backend = self.task.backend
        sleep_fn = getattr(self.task, "sleep", None)
        if not (hasattr(backend, "key_down") and hasattr(backend, "key_up")):
            return False
        chords = (
            ((*keys, "SPACE"), 0.14),
            (keys, follow),
        )
        held: list[str] = []
        try:
            for chord, dur in chords:
                for k in list(held):
                    if k not in chord:
                        backend.key_up(k)
                        held.remove(k)
                for k in chord:
                    if k not in held:
                        backend.key_down(k)
                        held.append(k)
                if callable(sleep_fn):
                    sleep_fn(dur)
            return True
        except Exception:
            return False
        finally:
            for k in reversed(held):
                try:
                    backend.key_up(k)
                except Exception:
                    pass

    def _tick_precision_tune(self, ctx: Any, frame: Any, now: float) -> str | None:
        """Closed-loop 2D GPS proportional stepping toward the target coordinate
        before falling back to the 3-ring vortex spiral.

        Returns:
        - `"step"` if a positioning step / obstacle hop / micro-probe was triggered
        - `"aborted"` if backend key press failed
        - `None` when positioning is complete or unavailable (caller runs vortex spiral)
        """
        if self._tune_done or self._target_xy is None:
            return None
        task = self.task
        locator = getattr(task, "locator", None)
        if locator is None or frame is None:
            self._tune_done = True
            return None
        try:
            cam_deg, cam_q, _ = camera_from_frame(frame, locator)
        except Exception:
            cam_deg, cam_q = None, 0.0
        if cam_deg is None or cam_q < 0.25:
            # No reliable camera heading -> hand off cleanly to vortex spiral
            self._tune_done = True
            return None
        pose_xy = self._locate_canvas_pose(ctx, frame)
        if pose_xy is None:
            self._tune_done = True
            return None

        region = str(getattr(getattr(task, "route", None), "region", "") or "xysg")
        scale = max(1e-6, map_transform(region).scale)
        tx, ty = self._target_xy
        px, py = pose_xy
        dist_m = math.hypot(tx - px, ty - py) / scale

        # Closed-loop feedback from the just-completed positioning step
        if self._tune_last_pos is not None:
            lpx, lpy = self._tune_last_pos
            old_dist_m = math.hypot(tx - lpx, ty - lpy) / scale
            moved_m = math.hypot(px - lpx, py - lpy) / scale
            self._tune_last_pos = None

            # 1) Online displacement-vector yaw-bias self-calibration
            if (
                not self._tune_corrected
                and self._tune_last_slot is not None
                and self._tune_last_bearing is not None
                and moved_m >= 0.18
            ):
                actual_bearing = math.degrees(math.atan2(py - lpy, px - lpx)) % 360.0
                off_course = moved_m >= 0.35 and abs(wrap_deg(actual_bearing - self._tune_last_bearing)) >= 60.0
                if dist_m > old_dist_m + 0.25 or off_course:
                    actual_slot = sector_index(actual_bearing, cam_deg)
                    self._tune_correction = (self._tune_last_slot - actual_slot) % 8
                    self._tune_reverse_slot = (self._tune_last_slot + 4) % 8
                    self._tune_corrected = True
                    self._tune_stalled = 0
                    task._emit(
                        "collect",
                        stage="chest_tune_reverse",
                        beforeM=round(old_dist_m, 2),
                        afterM=round(dist_m, 2),
                        correction=self._tune_correction,
                        message=f"宝箱闭环微调检测到方向偏移（{old_dist_m:.2f}m→{dist_m:.2f}m），自动回退一步并校正朝向偏置",
                    )

            # 2) Generic obstacle clearance hop when stalled near the target
            if self._tune_reverse_slot is None:
                self._tune_stalled = self._tune_stalled + 1 if (old_dist_m - dist_m) < 0.12 else 0
                if 0.40 <= dist_m <= 3.0 and (self._tune_stalled >= 2 or moved_m < 0.10) and self._tune_rim_hops < 2:
                    bearing = math.degrees(math.atan2(ty - py, tx - px)) % 360.0
                    slot = (sector_index(bearing, cam_deg) + self._tune_correction) % 8
                    hop_keys = SECTORS_8[slot]
                    follow = min(0.18, max(0.06, dist_m * 0.08))
                    self._tune_rim_hops += 1
                    self._tune_stalled = 0
                    task._emit(
                        "collect",
                        stage="chest_rim_jump",
                        hop=self._tune_rim_hops,
                        keys="+".join(hop_keys),
                        distM=round(dist_m, 2),
                        message=f"宝箱点位疑似被地形台阶阻挡（距点位 {dist_m:.2f}m），短跳越障 {'+'.join(hop_keys)}+SPACE",
                    )
                    self._execute_rim_hop(hop_keys, follow)
                    self._inspect_until = task.clock() + 0.35
                    if self._tune_budget_ext < 6.0:
                        add = min(0.70, 6.0 - self._tune_budget_ext)
                        self._tune_budget_ext += add
                        self.deadline += add
                    return "step"

        # If too far (> 16m bad fix) or max GPS steps reached -> hand off to spiral
        if dist_m > 16.0 or self._tune_steps >= 6:
            self._tune_done = True
            return None

        # Centered on target (<= 0.45m) -> symmetric short lateral probe before spiral
        if dist_m <= 0.45 and self._tune_reverse_slot is None:
            wiggle_plan = ((("A",), 0.08), (("D",), 0.14))
            if self._tune_wiggle_step >= len(wiggle_plan):
                self._tune_done = True
                return None
            keys, dur = wiggle_plan[self._tune_wiggle_step]
            self._tune_wiggle_step += 1
            if not self._press_motion_keys(keys):
                return "aborted"
            self._spiral_until = now + dur
            self._tune_in_flight = True
            if self._tune_budget_ext < 6.0:
                add = min(dur + 0.16, 6.0 - self._tune_budget_ext)
                self._tune_budget_ext += add
                self.deadline += add
            task._emit(
                "collect",
                stage="chest_nearby_wiggle",
                step=self._tune_wiggle_step,
                keys="+".join(keys),
                holdSec=dur,
                distM=round(dist_m, 2),
                message=f"已对准宝箱坐标（{dist_m:.2f}m），左右轻探寻 F（{keys[0]} {dur:.2f}s）",
            )
            return "step"

        # Proportional 8-direction WASD micro-step toward exact chest coordinate
        bearing = math.degrees(math.atan2(ty - py, tx - px)) % 360.0
        if self._tune_reverse_slot is not None:
            key_index = self._tune_reverse_slot
            self._tune_reverse_slot = None
            dur = 0.09
            record_feedback = False
        else:
            key_index = (sector_index(bearing, cam_deg) + self._tune_correction) % 8
            dur = proportional_pulse(dist_m, max_sec=0.26 if dist_m > 3.5 else 0.16)
            record_feedback = True

        keys = SECTORS_8[key_index]
        if not self._press_motion_keys(keys):
            return "aborted"
        self._spiral_until = now + dur
        self._tune_in_flight = True
        self._tune_steps += 1
        if record_feedback:
            self._tune_last_pos = (px, py)
            self._tune_last_slot = key_index
            self._tune_last_bearing = bearing
        if self._tune_budget_ext < 6.0:
            add = min(dur + 0.22, 6.0 - self._tune_budget_ext)
            self._tune_budget_ext += add
            self.deadline += add
        task._emit(
            "collect",
            stage="chest_fine_tune",
            step=self._tune_steps,
            keys="+".join(keys),
            holdSec=round(dur, 2),
            distM=round(dist_m, 2),
            message=f"宝箱闭环微调（第 {self._tune_steps} 步 {'+'.join(keys)} {dur:.2f}s · 距点位 {dist_m:.2f}m）",
        )
        return "step"

    def _capture_pickup_pose(self, ctx: Any, frame: Any) -> None:
        if self._pickup_xy is not None:
            return
        pose = getattr(ctx, "pose", None) if ctx is not None else None
        locator = getattr(self.task, "locator", None)
        if frame is not None and locator is not None and hasattr(locator, "locate"):
            try:
                fix = locator.locate(getattr(frame, "image", None))
                if fix is not None and getattr(fix, "x", None) is not None and getattr(fix, "y", None) is not None:
                    pose = fix
            except Exception:
                pass
        if pose is not None and getattr(pose, "x", None) is not None and getattr(pose, "y", None) is not None:
            self._pickup_xy = (float(pose.x), float(pose.y))

    def _maybe_calibrate_endpoint(self) -> None:
        if self._calibrated or not self.saw_prompt or self.taps < 1 or self._pickup_xy is None:
            return
        self._calibrated = True
        cal = calibrate_collect_endpoint(
            getattr(self.task, "routes_path", None),
            getattr(self.task, "route", None),
            self._target_xy,
            self._pickup_xy,
            segment_index=self._segment_index,
        )
        if cal:
            self._segment_calibrated = True
            if self._segment_ref is not None:
                try:
                    setattr(self._segment_ref, "calibrated", True)
                except Exception:
                    pass
            offset_m = float(cal.get("offsetM", 0.0) or 0.0)
            msg = (
                f"🎯 稳定坐标已更新并锁定：修正至真实出 F 点（偏移 {offset_m:.2f}m），下次落地直检不再转圈！"
                if offset_m >= 0.25
                else "🎯 稳定坐标已确认锁定，下次来到该点位直接检查无需转圈！"
            )
            self.task._emit(
                "collect",
                stage="coord_calibrated",
                **cal,
                message=msg,
            )

    def _enter_mimic_watch(self, now: float) -> None:
        self._release_spiral_key()
        self._maybe_calibrate_endpoint()
        self.phase = "mimic_watch"
        self.mimic_deadline = now + self.mimic_wait_sec
        self._mimic_streak = 0
        # Press mouse middle button once right after opening chest to attempt target lock-on
        # so any spawned mimic chest immediately snaps into view and exposes its lock reticle/HP bar!
        lock_probed = False
        if hasattr(self.task.backend, "click"):
            try:
                self.task.backend.click("middle", hold=0.04)
                lock_probed = True
            except Exception:
                pass
        self.next_mimic_check = now + (0.15 if lock_probed else 0.0)
        self.task._emit(
            "collect",
            stage="mimic_watch",
            taps=self.taps,
            middleLockProbed=lock_probed,
            message=f"已交互宝箱，按一次鼠标中键锁定排查宝箱怪（观察 {self.mimic_wait_sec:.1f}s）",
        )

    def _record_chest_opened(self) -> int:
        if getattr(self, "_chest_counted", False):
            return int(getattr(self.task, "_chests_opened_count", 0) or 0)
        self._chest_counted = True
        count = int(getattr(self.task, "_chests_opened_count", 0) or 0) + 1
        setattr(self.task, "_chests_opened_count", count)
        return count

    def _finish_chest(self):
        self._release_spiral_key()
        self._maybe_calibrate_endpoint()
        if not self.is_chest_route:
            self.task._emit("collect", stage="finished", taps=self.taps, reason="prompt_gone")
            return
        confirmed = bool(self.taps and self.saw_prompt and self._reward_seen)
        opened = bool(self.taps and self.saw_prompt)
        chests_cnt = self._record_chest_opened() if opened else int(getattr(self.task, "_chests_opened_count", 0) or 0)
        if confirmed:
            msg = f"已开箱并确认奖励 · 本轮累计收集宝箱 {chests_cnt} 个"
        elif opened:
            msg = f"已完成宝箱交互 · 本轮累计收集宝箱 {chests_cnt} 个（继续下一点）"
        else:
            msg = f"未确认开箱奖励 · 本轮累计收集宝箱 {chests_cnt} 个（继续下一点）"
        if opened and hasattr(self.task, "record_chest_segment_done"):
            self.task.record_chest_segment_done(self._segment_index, outcome="opened")
        self.task._emit("collect", stage="finished", taps=self.taps, rewardConfirmed=confirmed,
                        chestsOpened=chests_cnt,
                        reason="reward_confirmed" if confirmed else "interaction_unconfirmed",
                        message=msg)

    def _resolve_ocr(self, img: Any = None, hint: Any = None) -> Any:
        ocr = getattr(self.task, "ocr", None)
        if ocr is None:
            tp = getattr(self.task, "teleport", None)
            ocr = getattr(tp, "ocr", None)
        if ocr is not None and hasattr(ocr, "recognize_region"):
            return ocr
        # Only fall back to shared OCR on real game frames whose [F] pill visibly contains text
        # (so synthetic blank-rectangle unit-test arrays never trigger PaddleOCR cold-start).
        if img is not None and hint is not None and hasattr(img, "shape") and len(img.shape) >= 2:
            try:
                h, w = img.shape[:2]
                x, y = float(hint.norm_x), float(hint.norm_y)
                x1, x2 = int(min(w - 1, (x + 0.03) * w)), int(min(w, (x + 0.25) * w))
                y1, y2 = int(max(0, (y - 0.022) * h)), int(min(h, (y + 0.022) * h))
                patch = img[y1:y2, x1:x2]
                if patch.size > 0 and float(patch.std()) >= 18.0:
                    shared = _get_shared_ocr()
                    if shared is not None and hasattr(shared, "recognize_region"):
                        return shared
            except Exception:
                pass
        return None

    def _verify_f_label(self, img: Any, hint: Any) -> tuple[bool, str]:
        """OCR the exact [F] capsule next to `hint` to verify it is really an egg or chest."""
        ocr = self._resolve_ocr(img, hint)
        if ocr is None:
            return True, ""
        x, y = float(hint.norm_x), float(hint.norm_y)
        roi = (min(0.95, x + 0.020), max(0.0, y - 0.042), min(0.99, x + 0.30), min(1.0, y + 0.042))
        try:
            try:
                res = ocr.recognize_region(img, roi, scale=2.0, fallback=False)
            except TypeError:
                res = ocr.recognize_region(img, roi, scale=2.0)
            lines = list(getattr(res, "lines", None) or [])
            good = [ln for ln in lines if float(ln.get("score", 0.0)) >= 0.50]
            texts = [str(ln.get("text", "")).strip() for ln in good if str(ln.get("text", "")).strip()]
            label_text = "".join(texts) if texts else str(getattr(res, "compact", lambda: "")() or "")
        except Exception:
            return False, ""
        verdict = classify_f_label(
            label_text,
            is_egg=self.is_egg_route,
            is_chest=self.is_chest_route,
            after_first_tap=(self.taps > 0 and self.saw_prompt),
        )
        if verdict == "match":
            clean_lbl = re.sub(r"[\s@]+", "", label_text).strip("?？!！")
            if clean_lbl and clean_lbl != self._last_verified_label:
                self._last_verified_label = clean_lbl
                self.task._emit("collect", stage="f_label_verified", label=clean_lbl,
                                message=f"✅ 已确认目标 F 项：「{clean_lbl}」")
            return True, clean_lbl
        skip_lbl = re.sub(r"[\s@]+", "", label_text).strip() or "未识别项"
        # Use post-OCR clock so a 1.5~2.5s PaddleOCR call never leaves the skip cooldown in the past.
        self._skip_cooldown_until = self.task.clock() + 0.85
        if skip_lbl != self._last_skipped_label:
            self._last_skipped_label = skip_lbl
            want = "奇波蛋" if self.is_egg_route else "宝箱"
            self.task._emit("collect", stage="f_label_skipped", label=skip_lbl, verdict=verdict,
                            message=f"⚠️ 跳过非目标 F 项：「{skip_lbl}」，继续漩涡寻找真正的{want}")
        return False, skip_lbl

    def _detect_prompt(self, img: Any, now: float) -> bool | None:
        if img is None:
            return False
        if not (self.is_chest_route or self.is_egg_route):
            return bool(self.detector.detect(img).present)
        # On chest/egg routes, detect [F] keycap + verify the capsule label via OCR so we
        # NEVER press [F] (or calibrate coordinates) on nearby NPCs, flowers, or signboards.
        if hasattr(self.detector, "detect_multi_row_f_prompt"):
            hint = self.detector.detect_multi_row_f_prompt(img)
            if hint.present:
                has_coords = getattr(hint, "norm_x", None) is not None and getattr(hint, "norm_y", None) is not None
                if has_coords:
                    glyph_ok = f_glyph(img, hint) if self.is_chest_route else True
                    if glyph_ok:
                        prev = self._f_candidate
                        same_spot = bool(
                            prev
                            and 0 < now - prev[0] <= 1.50
                            and abs(prev[1] - hint.norm_x) < 0.014
                            and abs(prev[2] - hint.norm_y) < 0.020
                        )
                        # Daily random chest instant-interact mode ("看到 F 就直接交互，有几个按几个，清完就走"):
                        # Skip slow PaddleOCR label verification completely so we never miss or walk past a chest!
                        if self.is_chest_route and self.chest_press_any_f:
                            self._f_candidate = (self.task.clock(), hint.norm_x, hint.norm_y)
                            if self.saw_prompt or same_spot:
                                return True
                            return None
                        verified_lbl = ""
                        if not (same_spot and self._last_verified_label):
                            label_ok, verified_lbl = self._verify_f_label(img, hint)
                            if not label_ok:
                                self._f_candidate = None
                                return False
                        # Once real OCR explicitly confirms the target text (e.g. "宝箱" / "神秘的蛋")
                        # right next to a verified (F) glyph, press F immediately on this exact frame!
                        # Never discard a confirmed chest to wait for a second slow OCR frame.
                        if not self.is_chest_route or verified_lbl or self._last_verified_label:
                            self._f_candidate = (self.task.clock(), hint.norm_x, hint.norm_y)
                            return True
                        self._f_candidate = (self.task.clock(), hint.norm_x, hint.norm_y)
                        if same_spot:
                            return True
                        return None
                elif not self.is_chest_route:
                    return True
            self._f_candidate = None
        if getattr(self, "_loop_enabled", False):
            # A label alone (e.g. exploration HUD) does not prove F is in range.
            return False
        if now >= self._next_ocr_at:
            self._next_ocr_at = now + 0.35
            ocr = getattr(self.task, "ocr", None)
            if ocr is None:
                tp = getattr(self.task, "teleport", None)
                ocr = getattr(tp, "ocr", None)
            if ocr is not None and hasattr(ocr, "recognize_region"):
                try:
                    try:
                        res = ocr.recognize_region(img, (0.545, 0.440, 0.920, 0.840), scale=1.2, fallback=False)
                    except TypeError:
                        res = ocr.recognize_region(img, (0.545, 0.440, 0.920, 0.840), scale=1.2)
                    lines = getattr(res, "lines", []) or []
                    joined = re.sub(r"\s+", "", "".join(str(ln.get("text", "")) for ln in lines))
                    self._last_ocr_prompt = any(kw in joined for kw in _CHEST_INTERACT_KEYWORDS)
                except Exception:
                    self._last_ocr_prompt = False
        return bool(self._last_ocr_prompt)

    def _close_in_toward_chest(self, ctx: Any, frame: Any, step_idx: int) -> None:
        """Turn accurately toward the chest waypoint (8192 canvas coords) and step/nudge into [F] range."""
        task = self.task
        hold_w = 0.34 if step_idx == 1 else 0.28
        pose = getattr(ctx, "pose", None) if ctx is not None else None
        locator = getattr(task, "locator", None)
        if frame is not None and locator is not None and hasattr(locator, "locate"):
            try:
                fix = locator.locate(getattr(frame, "image", None))
                if fix is not None and getattr(fix, "x", None) is not None and getattr(fix, "y", None) is not None:
                    pose = fix
            except Exception:
                pass
        dist_px: float | None = None
        aligned_cam = False
        if pose is not None and self._target_xy is not None:
            dx_c = self._target_xy[0] - float(pose.x)
            dy_c = self._target_xy[1] - float(pose.y)
            dist_px = math.hypot(dx_c, dy_c)
            if dist_px > 2.0:
                if self.is_egg_route:
                    hold_w = min(0.24, max(0.10, (dist_px - 3.0) / 36.0))
                else:
                    hold_w = min(0.36, max(0.16, (dist_px - 2.0) / 28.0))
                try:
                    # Both pose and _target_xy are in 8192 canvas pixels (east=0 deg, south=90 deg, north=270 deg).
                    # NEVER pass canvas coords to map_transform.bearing_deg() (which expects Y-up world coords and flips N/S!).
                    bearing = math.degrees(math.atan2(dy_c, dx_c)) % 360.0
                    cam_deg, cam_q, _ = camera_from_frame(frame, locator) if (frame is not None and locator is not None) else (None, 0.0, False)
                    if cam_deg is not None and cam_q >= 0.25 and hasattr(task.backend, "move_rel"):
                        aligned_cam = True
                        err = wrap_deg(bearing - cam_deg)
                        if abs(err) > 8.0:
                            dx = int(max(-520, min(520, round(err / 0.08))))
                            task.backend.move_rel(dx, 0)
                            if hasattr(task, "sleep"):
                                task.sleep(0.08)
                except Exception:
                    pass
        try:
            if self.is_egg_route:
                # On egg routes, NEVER march 10m away from the nest! Only tiny <= 0.14s nudges
                # around the recorded egg spot (or a short camera-aligned step if > 2m away).
                if dist_px is not None and dist_px > 8.0 and aligned_cam:
                    task.backend.tap_key("W", hold=hold_w)
                elif step_idx == 1:
                    task.backend.tap_key("W", hold=0.12)
                elif step_idx == 2:
                    task.backend.tap_key("A", hold=0.14)
                else:
                    task.backend.tap_key("D", hold=0.16)
            # If already right on top of the recorded chest coordinate (<=2.5 px ≈ 0.6m) yet [F] hasn't appeared,
            # perform a gentle back/lateral micro-nudge instead of marching past the chest.
            elif step_idx == 2 and dist_px is not None and dist_px <= 2.5:
                task.backend.tap_key("S", hold=0.18)
                if hasattr(task, "sleep"):
                    task.sleep(0.06)
                task.backend.tap_key("A", hold=0.22)
            elif step_idx >= 3:
                if dist_px is not None and dist_px > 3.0:
                    task.backend.tap_key("W", hold=hold_w)
                else:
                    task.backend.tap_key("D", hold=0.30)
            else:
                task.backend.tap_key("W", hold=hold_w)
        except Exception:
            pass

    def _dismiss_reward_banner_if_shown(self, img: Any) -> bool:
        """Detect & close the fullscreen '获得 / 点击下方空白处关闭' egg/chest reward screen.

        Works even when `AutoRouteTask` has no attached `task.ocr` by using the fast
        blurred-backdrop pre-check + shared popup_guard OCR detector, so every real egg
        pickup is confirmed (`self.egg_reward_confirmed = True`) and dismissed in ~0.5s.
        """
        if img is None or not (self.is_chest_route or self.is_egg_route):
            return False
        ocr = getattr(self.task, "ocr", None) or getattr(getattr(self.task, "teleport", None), "ocr", None)
        matched = False
        click_xy = SAFE_BLANK_CLICK
        if ocr is not None and hasattr(ocr, "recognize_region"):
            try:
                try:
                    res = ocr.recognize_region(img, (0.32, 0.18, 0.68, 0.92), scale=0.8, fallback=False)
                except TypeError:
                    res = ocr.recognize_region(img, (0.32, 0.18, 0.68, 0.92), scale=0.8)
                joined = re.sub(r"\s+", "", "".join(str(ln.get("text", "")) for ln in (getattr(res, "lines", []) or [])))
                if any(kw in joined for kw in _REWARD_POPUP_KEYWORDS):
                    if self.is_chest_route and self.taps and re.search(r"获得(?:道具|奖励|物品|物资)|采集成功", joined):
                        self._reward_seen = True
                    matched = True
                    click_xy = (0.50, 0.94)
            except Exception:
                matched = False
        if not matched:
            # Fast zero-overhead fallback when `task.ocr` is None (standard AutoRouteTask):
            # only invoke shared OCR when the fullscreen modal backdrop is blurred (or after F taps on egg routes).
            try:
                if _is_blurred_modal_backdrop(img):
                    hit = detect_daily_reward_popup(img, ocr=ocr)
                    if hit is not None and (
                        hit.kind in ("reward_header", "blank_dismiss")
                        or any(kw in hit.label for kw in _REWARD_POPUP_KEYWORDS)
                    ):
                        matched = True
                        if self.is_chest_route and self.taps and hit.kind == "reward_header":
                            self._reward_seen = True
                        click_xy = hit.click_norm
            except Exception:
                matched = False
        if not matched:
            return False
        if self.is_egg_route:
            self.egg_reward_confirmed = True
        if hasattr(self.task.backend, "click_normalized"):
            try:
                self.task.backend.click_normalized(click_xy[0], click_xy[1], button="left", hold=0.05)
                if hasattr(self.task, "sleep"):
                    self.task.sleep(0.45)
                # Confirm the reward screen actually closed; if still blurred, tap once more.
                if hasattr(self.task, "_latest_frame"):
                    post = self.task._latest_frame(None, timeout=0.05)
                    post_img = getattr(post, "image", None) if post is not None else None
                    if post_img is not None and _is_blurred_modal_backdrop(post_img):
                        self.task.backend.click_normalized(0.50, 0.90, button="left", hold=0.05)
                        if hasattr(self.task, "sleep"):
                            self.task.sleep(0.35)
            except Exception:
                pass
        self.task._emit("collect", stage="dismiss_reward", ok=True, eggConfirmed=self.egg_reward_confirmed)
        return True

    def _record_egg_picked(self) -> int:
        if getattr(self, "_egg_counted", False):
            return int(getattr(self.task, "_eggs_picked_count", 0) or 0)
        self._egg_counted = True
        count = int(getattr(self.task, "_eggs_picked_count", 0) or 0) + 1
        setattr(self.task, "_eggs_picked_count", count)
        return count

    def _click_exit_egg_screen(self) -> bool:
        """Entering the egg acquisition screen requires a left click to claim/dismiss it;
        otherwise the game stays stuck on that screen indefinitely."""
        if not hasattr(self.task.backend, "click_normalized"):
            return False
        try:
            if hasattr(self.task, "sleep"):
                self.task.sleep(0.35)
            self.task.backend.click_normalized(0.50, 0.86, button="left", hold=0.06)
            if hasattr(self.task, "sleep"):
                self.task.sleep(0.45)
            # If the screen still looks like a fullscreen modal (blurred backdrop), send one more click.
            if hasattr(self.task, "_latest_frame"):
                post = self.task._latest_frame(None, timeout=0.05)
                post_img = getattr(post, "image", None) if post is not None else None
                if post_img is not None and _is_blurred_modal_backdrop(post_img):
                    self.task.backend.click_normalized(0.50, 0.90, button="left", hold=0.06)
                    if hasattr(self.task, "sleep"):
                        self.task.sleep(0.35)
            return True
        except Exception:
            return False

    def _detect_mimic_trigger(self, img: Any, *, check_lock: bool = False) -> tuple[bool, str]:
        """Multi-signal mimic chest detector: immediate on exact dark mimic badge,
        2-frame confirmed on general crimson enemy HP bar, combat HUD, or middle-click target lock."""
        if img is None:
            self._mimic_streak = 0
            return False, ""
        mc = getattr(self.task, "mount_controller", None)
        mount_vis = getattr(mc, "vision", None) if mc is not None else None
        combat_hud = getattr(self.task, "combat_hud", None)
        encounter = getattr(self.task, "encounter", None) if check_lock else None
        detected, reason = has_mimic_or_enemy(
            img,
            mount_vision=mount_vis,
            combat_hud=combat_hud,
            encounter=encounter,
        )
        if not detected:
            self._mimic_streak = 0
            return False, ""
        if reason == "dark_mimic":
            self._mimic_streak = 2
            return True, reason
        self._mimic_streak += 1
        return (self._mimic_streak >= 2), reason

    def _engage_mimic_and_loot(self, ctx: Any, reason: str) -> None:
        """Fight and kill a spawned mimic chest, loot dropped rewards, and record chest done."""
        task = self.task
        self._release_spiral_key()
        self._mimic_engaged = True
        mc = getattr(task, "mount_controller", None)
        mount_vis = getattr(mc, "vision", None) if mc is not None else None
        encounter = getattr(task, "encounter", None)
        combat = getattr(task, "route_combat_handler", None)
        if combat is not None and hasattr(combat, "engage_mimic"):
            try:
                res = combat.engage_mimic(
                    stop_event=getattr(task, "_active_stop_event", None),
                    max_duration_sec=22.0,
                    vanish_sec=1.2,
                    force_engage=True,
                    mount_vision=mount_vis,
                    encounter=encounter,
                )
            except TypeError:
                res = combat.engage_mimic(
                    stop_event=getattr(task, "_active_stop_event", None),
                    max_duration_sec=35.0,
                )
            task._emit("collect", stage="mimic_combat", detectReason=reason, **res)
        else:
            task._emit("collect", stage="mimic_detected", detectReason=reason, message="发现宝箱怪")
        # After killing the mimic, tap F briefly to loot any dropped chest items & dismiss banner
        if hasattr(task.backend, "tap_key"):
            sleep_fn = getattr(task, "sleep", None)
            for _ in range(3):
                post_f = task._latest_frame(ctx, timeout=0.05) if hasattr(task, "_latest_frame") else None
                post_img = getattr(post_f, "image", None) if post_f is not None else None
                if post_img is not None:
                    self._dismiss_reward_banner_if_shown(post_img)
                    hint = self.detector.detect_multi_row_f_prompt(post_img) if hasattr(self.detector, "detect_multi_row_f_prompt") else None
                    if hint is not None and not hint.present:
                        break
                try:
                    task.backend.tap_key(self.key, hold=0.08)
                    self.taps += 1
                except Exception:
                    break
                if callable(sleep_fn):
                    sleep_fn(0.22)
        self.saw_prompt = True
        self._finish_chest()

    def tick(self, ctx: Any) -> str | None:
        task = self.task
        if self.aborted:
            return "aborted"
        if self.finished:
            return "done"
        now = task.clock()
        frame = task._latest_frame(ctx, timeout=0.025)
        if self.phase == "mimic_watch":
            if frame is not None and now >= self.next_mimic_check:
                self.next_mimic_check = now + 0.18
                hit_mimic, m_reason = self._detect_mimic_trigger(getattr(frame, "image", None), check_lock=True)
                if hit_mimic:
                    self._engage_mimic_and_loot(ctx, m_reason)
                    self.finished = True
                    return "done"
            if now >= self.mimic_deadline:
                self.finished = True
                self._finish_chest()
                return "done"
            return None

        if now < self.started_at:
            return None

        img = getattr(frame, "image", None) if frame is not None else None
        smart_collect = self.is_chest_route or self.is_egg_route
        # If opening a chest immediately spawned a mimic while we are still in interact phase,
        # engage & kill it right away instead of standing idle taking hits!
        if self.is_chest_route and self.taps >= 1 and not self._mimic_engaged and img is not None:
            hit_mimic, m_reason = self._detect_mimic_trigger(img)
            if hit_mimic:
                self._engage_mimic_and_loot(ctx, m_reason)
                self.finished = True
                return "done"
        # On egg/chest routes, picking up an egg or opening a chest can immediately open the
        # fullscreen "获得" reward screen. Detecting it promptly confirms collection AND closes it
        # in ~0.5s instead of waiting for popup_guard.
        if smart_collect and self.taps >= 1 and img is not None and now >= self._next_ocr_at:
            dismissed_now = self._dismiss_reward_banner_if_shown(img)
            self._next_ocr_at = task.clock() + 0.65
            if dismissed_now:
                self._release_spiral_key()
                self.saw_prompt = True
                self._maybe_calibrate_endpoint()
                if self.is_egg_route:
                    self.finished = True
                    picked_cnt = self._record_egg_picked()
                    task._emit(
                        "collect",
                        stage="finished",
                        taps=self.taps,
                        eggConfirmed=True,
                        eggsPicked=picked_cnt,
                        reason="egg_collected",
                        message=f"已成功领蛋（识别到获得奖励画面，本轮累计捡蛋 {picked_cnt} 个），已自动关闭领蛋画面",
                    )
                    return "done"
                if self.is_chest_route and self.mimic_wait_sec > 0.0:
                    self._enter_mimic_watch(task.clock())
                    return None
                self.finished = True
                self._finish_chest()
                return "done"
        if self._loop_enabled and now < self.deadline and not self.saw_prompt:
            # 1) Currently stopped for full deceleration settle before sharp stationary OCR check:
            if now < self._inspect_until:
                return None
            # 2) Currently moving along a spiral leg -> the instant ANY [F] appears,
            #    BRAKE IMMEDIATELY and wait 0.32s for a full stop before running OCR!
            if (
                self._spiral_key is not None
                and now >= self._skip_cooldown_until
                and img is not None
                and hasattr(self.detector, "detect_multi_row_f_prompt")
            ):
                fast_hint = self.detector.detect_multi_row_f_prompt(img)
                if fast_hint.present:
                    has_coords = getattr(fast_hint, "norm_x", None) is not None and getattr(fast_hint, "norm_y", None) is not None
                    if not self.is_chest_route or (has_coords and f_glyph(img, fast_hint)):
                        self._brake_key = self._spiral_key
                        self._brake_keys = self._spiral_keys or ((self._spiral_key,) if self._spiral_key else ())
                        self._brake_rebound_used = False
                        self._release_spiral_key()
                        self._tune_in_flight = False
                        if self.is_chest_route and self.chest_press_any_f:
                            self._f_candidate = (now, float(fast_hint.norm_x), float(fast_hint.norm_y))
                            self._inspect_until = now + 0.12
                            task._emit("collect", stage="f_brake_inspect", step=self._micro_step_count,
                                       message="检测到 F 提示，立即刹停直接交互...")
                        else:
                            self._inspect_until = now + 0.32
                            task._emit("collect", stage="f_brake_inspect", step=self._micro_step_count,
                                       message="检测到 F 提示，立即停步核查文字内容...")
                        return None
        frame_stale = frame is not None and (now - getattr(frame, "ts", now)) > 0.65
        ocr_dt = 0.0
        # While walking away from a skipped non-target [F] (e.g. 岚灵花) during skip cooldown,
        # do NOT run blocking PaddleOCR on the same item while holding a movement key!
        if self._loop_enabled and not self.saw_prompt and self._spiral_key is not None and now < self._skip_cooldown_until:
            prompt = False
        else:
            t_before = now
            prompt = self._detect_prompt(img, now) if img is not None else None
            # Refresh `now` after OCR so spiral leg timers & cooldowns never expire immediately.
            now = task.clock()
            ocr_dt = max(0.0, now - t_before)
            if ocr_dt > 0.15 and self._ocr_budget_ext < 12.0:
                add = min(ocr_dt, 12.0 - self._ocr_budget_ext)
                self._ocr_budget_ext += add
                self.deadline += add
        # Live-frame pre-press guard: if slow PaddleOCR (>0.25s) confirmed a target [F] on an
        # older frame, verify [F] is STILL live RIGHT NOW before pressing F! Otherwise, if the
        # character slid out of range during OCR, pressing F into thin air would falsely mark
        # the chest as opened on the next tick.
        if (
            self._loop_enabled
            and not self.saw_prompt
            and prompt is True
            and ocr_dt > 0.25
            and hasattr(self.detector, "detect_multi_row_f_prompt")
            and hasattr(task, "_latest_frame")
        ):
            live_frame = task._latest_frame(ctx, timeout=0.05)
            live_img = getattr(live_frame, "image", None) if live_frame is not None else None
            if live_img is not None:
                live_hint = self.detector.detect_multi_row_f_prompt(live_img)
                if not live_hint.present:
                    prompt = False
                    self._f_candidate = None
                    task._emit("collect", stage="f_lost_after_ocr",
                               message="OCR 确认期间角色惯性滑出 F 范围，反向回撤重新对齐交互...")
        if self._loop_enabled and now >= self.deadline and not self.saw_prompt:
            self._release_spiral_key()
            self.finished = True
            task._emit("collect", stage="timeout", taps=0, sawPrompt=False)
            return "timeout"
        if self._loop_enabled and now < self.deadline:
            if prompt is None or frame_stale:
                # Candidate [F] spotted on frame 1 -> brake immediately while verifying frame 2!
                if prompt is None:
                    self._release_spiral_key()
                return None
            if not self.saw_prompt and prompt is False:
                # Overshoot rebound: if we just braked on a real [F] (NOT skipped as NPC/flower)
                # and momentum carried us just past the [F] zone, step back once in the opposite
                # direction so we pull right back into the chest/egg interaction radius!
                if (
                    self._brake_key is not None
                    and not self._brake_rebound_used
                    and self._spiral_key is None
                    and now >= self._skip_cooldown_until
                    and hasattr(task.backend, "tap_key")
                ):
                    opp_map = {"W": "S", "S": "W", "A": "D", "D": "A"}
                    bkeys = self._brake_keys or (self._brake_key,)
                    opp_keys = tuple(opp_map[k] for k in bkeys if k in opp_map)
                    self._brake_rebound_used = True
                    self._brake_key = None
                    self._brake_keys = ()
                    if opp_keys:
                        try:
                            if len(opp_keys) == 1:
                                task.backend.tap_key(opp_keys[0], hold=0.22)
                            else:
                                for ok in opp_keys:
                                    task.backend.key_down(ok)
                                if hasattr(task, "sleep"):
                                    task.sleep(0.22)
                                for ok in reversed(opp_keys):
                                    task.backend.key_up(ok)
                        except Exception:
                            pass
                        self._inspect_until = task.clock() + 0.28
                        label_opp = "+".join(opp_keys)
                        task._emit("collect", stage="f_brake_rebound", key=label_opp,
                                   message=f"刹车惯性滑过 F 点，反向回撤 {label_opp} 0.22s 找回交互提示")
                        return None
                self._brake_key = None
                self._brake_keys = ()
                has_continuous_keys = hasattr(task.backend, "key_down") and hasattr(task.backend, "key_up")
                if has_continuous_keys:
                    # Active motion step (either precision fine-tuning or step-stop-check spiral)
                    if self._spiral_key is not None:
                        if now < self._spiral_until:
                            return None
                        self._tune_in_flight = False
                        self._release_spiral_key()
                        # Step-stop-check cadence: ALWAYS pause completely still (~0.26s) after
                        # EVERY single step so the [F] prompt fades in cleanly and gets clicked
                        # instead of walking right past a visible chest!
                        self._step_after = now + _STEP_STOP_PAUSE_SEC
                        return None
                    elif now < self._step_after:
                        return None
                    # Phase 1: Closed-loop 2D GPS proportional positioning straight onto the target coordinate
                    if not self._tune_done and self._micro_step_count == 0:
                        tune_status = self._tick_precision_tune(ctx, frame, now)
                        if tune_status == "aborted":
                            return "aborted"
                        if tune_status == "step":
                            return None
                    # Phase 2: Skip spiral completely when this chest spot already has a locked stable coordinate!
                    if self.is_chest_route and self._segment_calibrated:
                        self.finished = True
                        if hasattr(task, "record_chest_segment_done"):
                            task.record_chest_segment_done(self._segment_index, outcome="empty")
                        task._emit("collect", stage="finished", taps=0, sawPrompt=False,
                                   reason="no_chest_today", calibratedSkipSpiral=True,
                                   message="该宝箱点已锁定稳定精准坐标，对准落点未发现今日宝箱，跳过转圈直接前往下一点")
                        return "done"
                    # Otherwise run the compact 2-ring step-stop-check spiral (walk 1 tiny step -> stop & check [F])
                    if self._micro_step_count >= len(_STEP_STOP_SPIRAL):
                        self.finished = True
                        if self.is_chest_route and hasattr(task, "record_chest_segment_done"):
                            task.record_chest_segment_done(self._segment_index, outcome="empty")
                        task._emit("collect", stage="finished", taps=0, sawPrompt=False,
                                   reason="no_egg_today" if self.is_egg_route else "no_chest_today",
                                   message="已完成走停微调与 2 圈紧缩搜索，未发现交互提示，继续下一点")
                        return "done"
                    key, dur, ring = _STEP_STOP_SPIRAL[self._micro_step_count]
                    if not self._press_motion_keys((key,)):
                        return "aborted"
                    self._spiral_until = now + dur
                    self._micro_step_count += 1
                    task._emit("collect", stage="pickup_search", step=self._micro_step_count, ring=ring,
                               key=key, holdSec=dur,
                               message=f"走停紧缩寻 F · 第 {ring}/2 圈（{self._micro_step_count}/{len(_STEP_STOP_SPIRAL)} 方向 {key} {dur:.2f}s）")
                    return None
                # Fallback for tap-only backends/mocks
                if now < self._step_after:
                    return None
                if self._micro_step_count == len(PICKUP_STEPS):
                    self.finished = True
                    task._emit("collect", stage="finished", taps=0, sawPrompt=False,
                               reason="no_egg_today" if self.is_egg_route else "no_chest_today",
                               message="已绕行一圈，未发现交互提示，继续下一点")
                    return "done"
                key = PICKUP_STEPS[self._micro_step_count]
                try:
                    task.backend.tap_key(key, hold=STEP_HOLD)
                except Exception:
                    task.backend.keyguard.release_all()
                    return "aborted"
                self._micro_step_count += 1
                self._step_after = task.clock() + STEP_SETTLE
                task._emit("collect", stage="pickup_search", step=self._micro_step_count, key=key,
                           message=f"附近寻找 F · 第 {self._micro_step_count}/{len(PICKUP_STEPS)} 步（{key}）")
                return None
            if prompt and not self.saw_prompt:
                self._release_spiral_key()
                self._capture_pickup_pose(ctx, frame)
                task._emit("collect", stage="pickup_found", step=self._micro_step_count,
                           message="已识别 F 提示，立即刹停交互")
        if prompt is True:
            self.saw_prompt = True
            self._clear_since = None
            self._clear_frames = 0
        elif prompt is False and self.saw_prompt:
            if self._clear_since is None:
                self._clear_since = now
            self._clear_frames += 1

        if prompt is False and self.saw_prompt and self.taps >= (1 if self._loop_enabled else self.min_taps) and self.stop_when_gone:
            if not smart_collect:
                self.finished = True
                task._emit("collect", stage="finished", taps=self.taps, reason="prompt_gone")
                return "done"
            # On chest/egg routes, wait 3 frames + clear window so reward banner/drops settle cleanly.
            if self._clear_frames >= 3 and self._clear_since is not None and (now - self._clear_since) >= self.chest_clear_sec:
                dismissed = self._dismiss_reward_banner_if_shown(img)
                if self.is_chest_route and self.mimic_wait_sec > 0.0:
                    self._enter_mimic_watch(task.clock())
                    return None
                self.finished = True
                if self.is_egg_route:
                    self._maybe_calibrate_endpoint()
                    clicked_egg_ui = False
                    if not (dismissed or self.egg_reward_confirmed):
                        clicked_egg_ui = self._click_exit_egg_screen()
                    picked_cnt = self._record_egg_picked()
                    if dismissed or self.egg_reward_confirmed:
                        task._emit(
                            "collect",
                            stage="finished",
                            taps=self.taps,
                            eggConfirmed=True,
                            eggsPicked=picked_cnt,
                            reason="egg_collected",
                            message=f"已成功领蛋（左键关闭蛋界面，本轮累计收集奇波蛋 {picked_cnt} 个）",
                        )
                    else:
                        task._emit(
                            "collect",
                            stage="finished",
                            taps=self.taps,
                            eggConfirmed=bool(clicked_egg_ui),
                            eggsPicked=picked_cnt,
                            reason="egg_collected" if clicked_egg_ui else "prompt_gone_unconfirmed",
                            message=f"已进入蛋界面并左键点击领取退出（本轮累计收集奇波蛋 {picked_cnt} 个）"
                            if clicked_egg_ui
                            else f"交互提示已消失（本轮累计收集奇波蛋 {picked_cnt} 个），前往下一个蛋位",
                        )
                else:
                    self._finish_chest()
                return "done"

        # If stopped slightly short of a chest/egg, take up to 3 coordinate-guided close-in / micro-nudge steps to enter [F] range!
        if (
            smart_collect
            and not self.saw_prompt
            and (
                (self._micro_step_count == 0 and self.taps >= 2 and (now - self.started_at) >= 0.55)
                or (self._micro_step_count == 1 and self.taps >= 4 and (now - self.started_at) >= 1.35)
                or (self._micro_step_count == 2 and self.taps >= 6 and (now - self.started_at) >= 2.25)
            )
        ):
            self._micro_step_count += 1
            self._micro_step_done = True
            self._close_in_toward_chest(ctx, frame, self._micro_step_count)
            self.next_tap_at = now + 0.08
            return None

        empty_timeout = 2.8 if self.is_egg_route else self.chest_empty_timeout_sec
        min_empty_taps = max(self.min_taps, 6) if self.is_egg_route else max(self.min_taps, 8)
        if (
            smart_collect
            and not self.saw_prompt
            and self._micro_step_count >= 3
            and self.taps >= min_empty_taps
            and (now - self.started_at) >= empty_timeout
        ):
            self._dismiss_reward_banner_if_shown(img)
            self.finished = True
            if self.is_chest_route and hasattr(task, "record_chest_segment_done"):
                task.record_chest_segment_done(self._segment_index, outcome="empty")
            empty_msg = "当前点位今日未刷新奇波蛋，前往下一个蛋位" if self.is_egg_route else "当前点位今日未刷新宝箱，前往下一个宝箱点"
            task._emit("collect", stage="finished", taps=self.taps, sawPrompt=False,
                       reason="no_egg_today" if self.is_egg_route else "no_chest_today",
                       message=empty_msg)
            return "done"

        if now >= self.deadline:
            self._release_spiral_key()
            if smart_collect and self.saw_prompt:
                self._dismiss_reward_banner_if_shown(img)
                self._maybe_calibrate_endpoint()
                if self.is_chest_route and self.mimic_wait_sec > 0.0:
                    self._enter_mimic_watch(now)
                    return None
            self.finished = True
            task._emit("collect", stage="timeout", taps=self.taps, sawPrompt=self.saw_prompt)
            return "timeout"

        if now >= self.next_tap_at and (not self._loop_enabled or prompt is True):
            # Cap repeated F taps on chest routes so a persistent signpost/NPC prompt never stalls forever
            if self.is_chest_route and self.chest_press_any_f and self.saw_prompt and self.taps >= self.max_chest_f_taps:
                self._dismiss_reward_banner_if_shown(img)
                if self.mimic_wait_sec > 0.0:
                    self._enter_mimic_watch(now)
                    return None
                self.finished = True
                self._finish_chest()
                return "done"
            tap_hold = max(self.hold, 0.10) if smart_collect else self.hold
            tap_interval = min(self.interval, 0.20 if (self.is_chest_route and self.chest_press_any_f) else 0.22) if smart_collect else self.interval
            try:
                task.backend.tap_key(self.key, hold=tap_hold)
            except Exception:
                task.backend.keyguard.release_all()
                return "aborted"
            self.taps += 1
            self.next_tap_at = now + tap_interval
        return None
