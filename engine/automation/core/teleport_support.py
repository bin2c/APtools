"""Viewport/drag/landing helpers mixed into TeleportController (kept separate for file size)."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from ..backends.input_backend import InputBackendError
from .anchor_catalog import default_anchor_catalog
from .contracts import map_transform
from .map_teleport import _StageFail
from ..perception.map_icon import marker_editor

# Global automation invariant: every task (route / shiny / boss / queue) automatically switches
# regions via World Map whenever the player is currently in a different region than the target.
GLOBAL_AUTO_SWITCH_REGION = True

_DEFAULT_REGION_BEACON = {
    "xysg": "1001001",
    "fls": "1011001",
}


def pick_region_entry_beacon(region: str, target_canvas_xy: tuple[float, float] | None = None) -> str | None:
    """Pick the nearest teleportable beacon in `region` to `target_canvas_xy` (or a default beacon)."""
    region_key = str(region or "").strip().lower()
    if not region_key:
        return None
    catalog = default_anchor_catalog()
    raw_anchors = (
        catalog.list_region(region_key)
        if hasattr(catalog, "list_region")
        else list((getattr(catalog, "by_region", {}) or {}).get(region_key, {}).values())
    )
    anchors = [
        a for a in raw_anchors
        if getattr(a, "region", "") == region_key and getattr(a, "local_id", "")
    ]
    if anchors and target_canvas_xy is not None:
        try:
            tf = map_transform(region_key)
            tx, tz = tf.canvas_to_world(float(target_canvas_xy[0]), float(target_canvas_xy[1]))
            best = min(
                anchors,
                key=lambda a: math.hypot(a.spawn_xy[0] - tx, a.spawn_xy[1] - tz),
            )
            return str(best.local_id)
        except Exception:
            pass
    if anchors:
        return str(anchors[0].local_id)
    return _DEFAULT_REGION_BEACON.get(region_key)


@dataclass(frozen=True)
class LandingResult:
    ok: bool
    reason: str = "ok"
    frames: int = 0
    fix_world: tuple[float, float] | None = None
    detail: str = ""


REGION_WORLD_NAMES: dict[str, tuple[str, ...]] = {
    "xysg": ("新芽山谷", "新芽"),
    "fls": ("弗利斯城邦", "弗利斯"),
    "xll": ("夏露露村", "夏露露"),
}
# Calibrated World Map region badge positions (normalized screen coordinates).
# Used ONLY as a verified fallback after World Map screen itself is positively confirmed via OCR.
WORLD_BADGES: dict[str, tuple[float, float]] = {
    "xysg": (0.47, 0.47),
    "fls": (0.585, 0.67),
    "xll": (0.418, 0.70),
}
WORLD_TITLE_KEYWORDS = ("大世界", "世界地图", "阿克索拉", "星原", "区域")
WORLD_LOCK_KEYWORDS = ("未解锁", "暂未开放", "尚未解锁")


def drag_executor_disabled(executor: Any) -> bool:
    return executor is None


class TeleportSupportMixin:
    def _is_main_gameplay_hud(self, frame: Any, region: str) -> bool | None:
        """Return True on normal main HUD (never press ESC!), False on blocking UI (map/ESC menu), None on mock/blank frames."""
        if frame is None:
            return None
        img = getattr(frame, "image", None)
        if img is None or not hasattr(img, "shape") or getattr(img, "ndim", 0) < 3:
            return None
        if int(img.shape[0]) < 180 or int(img.shape[1]) < 320:
            return None
        try:
            if float(img.std()) < 3.0:
                return None
        except Exception:
            return None
        try:
            if self.hud.is_loading_or_transition(img):
                return False
        except Exception:
            pass
        try:
            if self._detect_ui(frame, region) in ("open_region", "open_other"):
                return False
        except Exception:
            pass
        try:
            party = self.hud.detect_party_slots(img)
            if party and party.get("alive_slots_raw"):
                return True
        except Exception:
            pass
        if getattr(self, "locator", None) is not None and hasattr(self.locator, "locate"):
            try:
                fix = self.locator.locate(img)
                if fix is not None and float(getattr(fix, "confidence", 0.0) or 0.0) >= 0.45:
                    return True
            except Exception:
                pass
        return False

    def _ensure_main_hud(self, region: str, *, max_esc: int = 2, known_open: bool = False) -> bool:
        """Smartly return to the overworld main HUD from blocking maps, ESC menu, or sub-menus.

        NEVER presses ESC when `_is_main_gameplay_hud` is True (or None/unconfirmed with no menu OCR).
        """
        from .menu_detection import is_blocking_submenu, is_escape_menu
        previous = None
        same_kind_streak = 0
        for step in range(max(0, int(max_esc)) + 1):
            try:
                frame = self._fresh_frame(0.5)
                state = self._is_main_gameplay_hud(frame, region)
                if state is True:
                    return True
                if state is None or step >= max_esc:
                    return False
                ui = self._detect_ui(frame, region)
                if ui == "loading":
                    return False
                if marker_editor(getattr(frame, "image", None)):
                    kind = "marker_editor"
                elif ui in ("open_region", "open_other"):
                    kind = "map"
                else:
                    ocr_lines = self._ocr_lines(frame, (0.02, 0.02, 0.98, 0.96), 1.0)
                    if is_escape_menu(ocr_lines):
                        kind = "menu"
                    elif is_blocking_submenu(ocr_lines):
                        kind = "submenu"
                    else:
                        self._emit("dismiss_skipped", region=region, reason="ui_unconfirmed")
                        return False
                if previous == kind:
                    same_kind_streak += 1
                    # Nested sub-menus (e.g. 角色 -> 装备 -> 详情 -> 大世界) may need 2-3 ESC taps;
                    # top-level map/ESC menu repeating means ESC had no effect.
                    if kind != "submenu" or same_kind_streak >= 3:
                        return False
                else:
                    previous = kind
                    same_kind_streak = 0
                self._emit("dismiss_blocking_ui", region=region, step=step + 1, maxSteps=max_esc, ui=kind)
                self._mark_baseline()
                self.backend.tap_key("ESC", hold=float(self.tp.get("map_key_hold_sec", 0.06)))
                self._sleep_checked(0.42)
            except Exception:
                return False
        return False

    def _locate_viewport(self, frame: Any, region: str):
        if marker_editor(getattr(frame, 'image', None)):
            raise _StageFail('marker_editor')
        if self.viewport_locator is not None:
            try:
                return self.viewport_locator(frame, region)
            except Exception:
                return None
        cached_frame, viewport = getattr(self, "_map_match", (None, None))
        if cached_frame is frame and viewport is not None and viewport.region == region:
            return viewport
        return self.bigmap.locate_verified(getattr(frame, "image", frame), region)

    def _drag(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if self.drag_executor is not None:
            self.drag_executor(x1, y1, x2, y2)
            return
        hwnd = int(getattr(self.backend, "_target_hwnd", 0) or 0)
        if hwnd == 0 and getattr(self.backend, "cloud_surface", False) is not True:
            return
        from .teleport_macro import _norm_to_screen
        point = getattr(self.backend, "normalized_point", None)
        if callable(point):
            p1, p2 = point(x1, y1), point(x2, y2)
        else:
            p1, p2 = _norm_to_screen(hwnd, x1, y1), _norm_to_screen(hwnd, x2, y2)
        if p1 is None or p2 is None:
            return
        self.backend.mouse_move_abs(p1[0], p1[1])
        self._sleep_checked(0.04)
        self.backend.mouse_down("left")
        try:
            for i in range(1, 9):
                t = i / 8.0
                self.backend.mouse_move_abs(int(round(p1[0] + (p2[0] - p1[0]) * t)),
                                           int(round(p1[1] + (p2[1] - p1[1]) * t)))
                self._sleep_checked(0.025)
        finally:
            self.backend.mouse_up("left")

    def _zoom_map(self, *, out: bool = True, ticks: int = 2) -> bool:
        """Scroll mouse wheel over the central map canvas to zoom out/in via InputBackend."""
        wheel = getattr(self.backend, "mouse_wheel", None)
        if not callable(wheel):
            return False
        hwnd = int(getattr(self.backend, "_target_hwnd", 0) or 0)
        if hwnd or getattr(self.backend, "cloud_surface", False) is True:
            try:
                from .teleport_macro import _norm_to_screen
                point = getattr(self.backend, "normalized_point", None)
                pt = point(.42, .49) if callable(point) else _norm_to_screen(hwnd, .42, .49)
                if pt is not None:
                    self.backend.mouse_move_abs(pt[0], pt[1])
                    self._sleep_checked(0.03)
            except Exception:
                return False
        step = -120 if out else 120
        sent = False
        for _ in range(max(1, int(ticks))):
            try:
                wheel(step)
                sent = True
                self._sleep_checked(0.08)
            except Exception:
                break
        if sent:
            self._sleep_checked(0.25)
        return sent

    def _switch_region_via_world_map(self, frame: Any, target_region: str) -> Any | None:
        """Switch from an opened wrong-region map to `target_region` via the World Map.

        Returns the verified target-region big-map frame, or ``None`` if unavailable.
        Raises ``_StageFail("unlocked")`` when the target region entry is visibly locked.
        """
        names = REGION_WORLD_NAMES.get(target_region)
        if not names or self.ocr is None or frame is None:
            return None
        # Also match 2-char distinctive fragments when OCR drops a single character.
        short_keys: dict[str, tuple[str, ...]] = {
            "xysg": ("新芽山谷", "新芽", "山谷"),
            "fls": ("弗利斯城邦", "弗利斯", "城邦"),
            "xll": ("夏露露村", "夏露露"),
        }
        match_names = short_keys.get(target_region, names)

        def _find_entry_btn(src_frame: Any, wide: bool = False) -> tuple[tuple[float, float] | None, list[str]]:
            if marker_editor(getattr(src_frame, "image", None)):
                raise _StageFail("marker_editor")
            roi = (0.76, 0.78, 1.0, 1.0) if wide else (0.83, 0.84, 0.995, 0.995)
            btn_lines = self._ocr_lines(src_frame, roi, 1.9 if wide else 1.4)
            samples = [str(line.get("compact", "")) for line in btn_lines if line.get("compact")][:6]
            for line in btn_lines:
                compact = line.get("compact", "")
                if compact == "世界":
                    for tail in btn_lines:
                        dx = tail["x"] - line["x"]
                        if tail.get("compact") == "地图" and 0 < dx < 0.08 and abs(tail["y"] - line["y"]) < 0.015:
                            return (line["x"] + dx / 2, line["y"]), samples
                if "世界地图" in compact:
                    return (line["x"], line["y"]), samples
            return None, samples

        def _dismiss_right_card(src_frame: Any, labels: list[str]) -> Any:
            """If a Boss/beacon detail card covers the bottom-right 世界地图 button, clear it first."""
            if self._detect_ui(src_frame, target_region) != "open_other":
                return None
            # Empty terrain opens the marker editor. Only close a recognized card.
            if any(label in ("传送", "追踪", "取消追踪", "停止追踪", "传送至附近", "立即传送") for label in labels):
                self._emit("world_map_dismiss_card", targetRegion=target_region)
                self._mark_baseline()
                self.backend.tap_key("ESC", hold=float(self.tp.get("map_key_hold_sec", 0.06)))
            self._sleep_checked(0.35)
            self._mark_baseline()
            nxt = self._wait_nonloading(1.2)
            if nxt is None or self._detect_ui(nxt, target_region) != "open_other":
                return None
            return nxt

        def _close_to_hud() -> None:
            self._ensure_main_hud(target_region, max_esc=2, known_open=True)

        # Step 1: ensure the bottom-right "世界地图" button is visible (dismiss any right-side Boss card).
        entry_btn, btn_samples = _find_entry_btn(frame)
        if entry_btn is None:
            frame = _dismiss_right_card(frame, btn_samples)
            if frame is not None:
                entry_btn, btn_samples = _find_entry_btn(frame)
        # Slow capture and map animations may hide the control for several frames.
        for retry in range(3):
            if entry_btn is not None or frame is None:
                break
            self._mark_baseline()
            candidate = self._wait_nonloading(1.5)
            if candidate is None:
                continue
            ui = self._detect_ui(candidate, target_region)
            if ui == "open_region":
                return candidate
            if ui != "open_other":
                break
            frame = candidate
            entry_btn, btn_samples = _find_entry_btn(frame, wide=retry != 1)
            self._emit("world_map_entry_retry", targetRegion=target_region, attempt=retry+1, samples=btn_samples)
            if entry_btn is None:
                self._sleep_checked(0.25)
        if entry_btn is None:
            self._emit("world_map_failed", targetRegion=target_region, reason="entry_not_confirmed", samples=btn_samples)
            return None
        self._emit("world_map_open", targetRegion=target_region, x=round(entry_btn[0], 4), y=round(entry_btn[1], 4))
        self._mark_baseline()
        try:
            self.backend.click_normalized(entry_btn[0], entry_btn[1], button="left", hold=float(self.tp.get("click_hold_sec", 0.045)))
        except InputBackendError:
            # First frame after pressing M may still have cursor locked at screen center; settle briefly and retry once.
            self._sleep_checked(0.28)
            self.backend.click_normalized(entry_btn[0], entry_btn[1], button="left", hold=float(self.tp.get("click_hold_sec", 0.045)))
        self._sleep_checked(0.95)
        # Step 2: find target region label on the World Map canvas (retry entry click once if still on wrong map).
        deadline = self.clock() + float(self.tp.get("world_map_timeout_sec", 12.0))
        opened_at = self.clock()
        reclicked_entry = False
        scan_attempt = 0
        last_samples: list[str] = []
        target_pos = None
        used_badge_fallback = False
        # Use calibrated rectangles for OCR only, never as click positions.
        region_rois = {
            "xysg": (0.32, 0.30, 0.68, 0.62),
            "fls": (0.45, 0.55, 0.78, 0.80),
        }
        other_region_labels = [
            name
            for reg, reg_names in REGION_WORLD_NAMES.items()
            if reg != target_region
            for name in reg_names
        ]
        saw_world_map = False
        while self.clock() < deadline:
            world_frame = self._wait_nonloading(max(0.1, deadline - self.clock()))
            if world_frame is None:
                break
            if marker_editor(getattr(world_frame, "image", None)):
                raise _StageFail("marker_editor")
            cur_ui = self._detect_ui(world_frame, target_region)
            if cur_ui == "open_region":
                self._emit("world_map_switched", targetRegion=target_region)
                return world_frame
            if cur_ui == "open_other":
                # Still on the other region's big map (NOT World Map!). Never let right-side card text
                # fool `saw_world_map`; dismiss any blocking card and re-click 世界地图.
                if not reclicked_entry and (self.clock() - opened_at) >= 1.2:
                    reclicked_entry = True
                    retry_btn, labels = _find_entry_btn(world_frame)
                    if retry_btn is None:
                        cleaned = _dismiss_right_card(world_frame, labels)
                        if cleaned is None:
                            return None
                        retry_btn, _ = _find_entry_btn(cleaned)
                    if retry_btn is None:
                        return None
                    self._emit("world_map_open", targetRegion=target_region, x=round(retry_btn[0], 4), y=round(retry_btn[1], 4), retry=True)
                    self._mark_baseline()
                    try:
                        self.backend.click_normalized(retry_btn[0], retry_btn[1], button="left", hold=float(self.tp.get("click_hold_sec", 0.045)))
                    except InputBackendError:
                        self._sleep_checked(0.28)
                        self.backend.click_normalized(retry_btn[0], retry_btn[1], button="left", hold=float(self.tp.get("click_hold_sec", 0.045)))
                    self._sleep_checked(0.95)
                continue
            scan_scale = 1.0 if scan_attempt % 2 == 0 else 1.25
            scan_attempt += 1
            # Single fast wide-canvas scan covering BOTH top-left World Map header (y>=0.01) AND region badges,
            # with fallback=False so mid-fade frames return in ~0.25s instead of burning 12s on full-screen retries!
            try:
                labels = self._ocr_lines(world_frame, (0.02, 0.01, 0.98, 0.92), scan_scale, fallback=False)
            except TypeError:
                labels = self._ocr_lines(world_frame, (0.02, 0.01, 0.98, 0.92), scan_scale)
            last_samples = [str(item.get("compact", "")) for item in labels if item.get("compact")][:12]
            if any(any(on in str(item.get("compact", "")) for on in other_region_labels) for item in labels):
                saw_world_map = True
            if not saw_world_map and any(
                float(item.get("y", 1.0)) <= 0.12
                and any(kw in str(item.get("compact", "")) for kw in WORLD_TITLE_KEYWORDS)
                for item in labels
            ):
                saw_world_map = True
            hit = None
            used_badge_fallback = False
            for line in labels:
                compact = line.get("compact", "")
                if any(n in compact for n in names):
                    hit = line
                    break
            if hit is None:
                for line in labels:
                    compact = line.get("compact", "")
                    if any(n in compact for n in match_names):
                        hit = line
                        break
            if hit is None and target_region in region_rois and (saw_world_map or scan_attempt >= 2):
                tight_roi = region_rois[target_region]
                try:
                    tight_labels = self._ocr_lines(world_frame, tight_roi, 1.35, fallback=False)
                except TypeError:
                    tight_labels = self._ocr_lines(world_frame, tight_roi, 1.35)
                for line in tight_labels:
                    compact = line.get("compact", "")
                    if any(n in compact for n in (match_names if saw_world_map else names)):
                        hit = line
                        labels = labels + tight_labels
                        break
            if hit is None and saw_world_map and scan_attempt >= 2 and target_region in WORLD_BADGES:
                bx, by = WORLD_BADGES[target_region]
                hit = {"x": bx, "y": by, "compact": names[0]}
                used_badge_fallback = True
            if hit is None:
                self._sleep_checked(0.25)
                continue
            for other in labels:
                if any(k in other.get("compact", "") for k in WORLD_LOCK_KEYWORDS):
                    if abs(other["x"] - hit["x"]) < 0.08 and -0.10 <= (other["y"] - hit["y"]) <= 0.07:
                        _close_to_hud()
                        raise _StageFail("unlocked")
            target_pos = (hit["x"], hit["y"])
            break
        if target_pos is None:
            self._emit("world_map_failed", targetRegion=target_region, reason="region_label_not_found", samples=last_samples)
            _close_to_hud()
            return None
        self._emit(
            "world_map_select_region",
            targetRegion=target_region,
            x=round(target_pos[0], 4),
            y=round(target_pos[1], 4),
            fallback="world_badge" if used_badge_fallback else "",
        )
        self._mark_baseline()
        self.backend.click_normalized(target_pos[0], target_pos[1], button="left", hold=float(self.tp.get("click_hold_sec", 0.045)))
        self._sleep_checked(0.85)
        # Step 3: verify the newly loaded map actually matches `target_region`.
        confirm_started = self.clock()
        confirm_deadline = confirm_started + float(self.tp.get("map_open_timeout_sec", 7.0))
        reclicked_region = False
        while self.clock() < confirm_deadline:
            candidate = self._wait_nonloading(max(0.1, confirm_deadline - self.clock()))
            if candidate is None:
                break
            if marker_editor(getattr(candidate, "image", None)):
                raise _StageFail("marker_editor")
            st = self._detect_ui(candidate, target_region)
            if st == "open_region":
                self._emit("world_map_switched", targetRegion=target_region)
                return candidate
            if not reclicked_region and st != "open_other" and (self.clock() - confirm_started) >= 2.2:
                reclicked_region = True
                try:
                    fresh = self._ocr_lines(candidate, (0.02, 0.01, 0.98, 0.92), 1.0, fallback=False)
                except TypeError:
                    fresh = self._ocr_lines(candidate, (0.02, 0.01, 0.98, 0.92), 1.0)
                if any(any(word in line.get("compact", "") for word in WORLD_LOCK_KEYWORDS) for line in fresh):
                    continue
                verified = next((line for line in fresh if any(n in line.get("compact", "") for n in match_names)
                                 and abs(line["x"] - target_pos[0]) < 0.06
                                 and abs(line["y"] - target_pos[1]) < 0.06), None)
                if verified is not None:
                    target_pos = (verified["x"], verified["y"])
                else:
                    still_world = any(any(on in str(line.get("compact", "")) for on in other_region_labels) for line in fresh) or any(
                        float(line.get("y", 1.0)) <= 0.12
                        and any(kw in str(line.get("compact", "")) for kw in WORLD_TITLE_KEYWORDS)
                        for line in fresh
                    )
                    if not (still_world and target_region in WORLD_BADGES):
                        continue
                    target_pos = WORLD_BADGES[target_region]
                self._emit("world_map_select_region", targetRegion=target_region, x=round(target_pos[0], 4), y=round(target_pos[1], 4), retry=True)
                self._mark_baseline()
                self.backend.click_normalized(target_pos[0], target_pos[1], button="left", hold=float(self.tp.get("click_hold_sec", 0.045)))
                self._sleep_checked(0.75)
        self._emit("world_map_failed", targetRegion=target_region, reason="switch_confirm_timeout")
        _close_to_hud()
        return None

    def _recover_pan(self, region, anchor, step):
        """Only called after dragging a verified map. Never extrapolate a click."""
        for attempt in range(4):
            self._check_abort()
            self._mark_baseline()
            if attempt >= 2:
                if not self._zoom_map(out=True, ticks=1):
                    break
                self._mark_baseline()
            self._sleep_checked(0.25)
            frame = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.0))
            view = self._locate_viewport(frame, region) if frame is not None else None
            self._emit("bigmap_recover", region=region, beacon=anchor.name, step=step,
                       attempt=attempt + 1, action="refresh" if attempt < 2 else "zoom_out",
                       recovered=view is not None)
            if view is not None:
                return frame, view
        raise _StageFail("map_transform_low_confidence")

    def _bring_clickable(self, frame: Any, region: str, anchor: Any, max_drags: int = 24):
        tf = map_transform(region)
        icon_canvas = tf.world_to_canvas(*anchor.icon_xy)
        current = frame
        viewport = self._locate_viewport(current, region)
        def distance_to_clickable(view):
            x, y = view.world_to_screen(*icon_canvas)
            return math.hypot(max(0.12 - x, x - 0.72, 0.0), max(0.12 - y, y - 0.84, 0.0))

        drags = 0
        stale_drags = 0
        if viewport is None:
            raise _StageFail("map_transform_low_confidence")
        best_gap = distance_to_clickable(viewport)
        started = last_gain = self.clock()
        zooms = 0
        while not viewport.is_clickable(*icon_canvas):
            self._check_abort()
            now = self.clock()
            if drags >= max_drags or now - started >= 40 or now - last_gain >= 12:
                self._emit("bigmap_search_limit", steps=drags, bestGap=round(best_gap, 4),
                           elapsed=round(now-started, 2), idle=round(now-last_gain, 2))
                raise _StageFail("beacon_missing")
            # Keep an already aligned axis stationary instead of alternating destinations.
            sx, sy = viewport.world_to_screen(*icon_canvas)
            nx = sx if 0.2 <= sx <= 0.64 else 0.42
            ny = sy if 0.2 <= sy <= 0.76 else 0.50
            before = distance_to_clickable(viewport)
            x1, y1, x2, y2 = viewport.drag_to_bring(*icon_canvas, target_nx=nx, target_ny=ny)
            if stale_drags:
                # Shift both endpoints together to avoid pressing the same marker twice.
                shift = 0.12 if abs(x2-x1) < 0.18 else 0.055
                if (stale_drags + zooms) % 2 == 0:
                    shift = -shift
                shift = max(0.16-min(x1,x2), min(0.68-max(x1,x2), shift))
                x1, x2 = x1 + shift, x2 + shift
                dy = max(0.18-min(y1,y2), min(0.80-max(y1,y2), -0.06))
                y1, y2 = y1 + dy, y2 + dy
            if (drag_executor_disabled(self.drag_executor) and not int(getattr(self.backend, "_target_hwnd", 0) or 0)
                    and getattr(self.backend, "cloud_surface", False) is not True):
                raise _StageFail("beacon_missing")
            self._emit("bigmap_drag", step=drags + 1, max=max_drags, beacon=anchor.name, region=region,
                       x1=round(x1, 4), y1=round(y1, 4), x2=round(x2, 4), y2=round(y2, 4))
            self._mark_baseline()
            self._drag(x1, y1, x2, y2)
            self._mark_baseline()
            drags += 1
            self._sleep_checked(self._interval("drag_settle_sec", 0.35))
            current = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.5))
            if current is None:
                raise _StageFail("beacon_not_found")
            new_viewport = self._locate_viewport(current, region)
            if new_viewport is None:
                current, new_viewport = self._recover_pan(region, anchor, drags)
            viewport = new_viewport
            after = distance_to_clickable(viewport)
            if best_gap - after >= 0.01:
                best_gap, last_gain, stale_drags = after, self.clock(), 0
            else:
                stale_drags += 1
            self._emit("bigmap_progress", step=drags, before=round(before, 4),
                       after=round(after, 4), stalled=stale_drags)
            if viewport.is_clickable(*icon_canvas):
                break
            # A long successful pan needs no zoom. Only intervene when progress stops.
            if stale_drags >= 2 and zooms < 3 and drags < max_drags:
                zooms += 1
                self._mark_baseline()
                zoomed = self._zoom_map(out=True, ticks=2)
                self._emit("bigmap_retry", reason="zoom_out_after_stale_drag" if zoomed else "drag_start_changed",
                           beacon=anchor.name)
                if zoomed:
                    stale_drags = 0
                    refreshed = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.0))
                    if refreshed is None:
                        raise _StageFail("beacon_not_found")
                    zv = self._locate_viewport(refreshed, region)
                    if zv is None:
                        refreshed, zv = self._recover_pan(region, anchor, drags)
                    current, viewport = refreshed, zv
                    gap = distance_to_clickable(zv)
                    if best_gap - gap >= 0.01:
                        best_gap, last_gain = gap, self.clock()
        return current, viewport, viewport.world_to_screen(*icon_canvas)

    def _verify_landing(self, anchor: Any, region: str, timeout: float) -> LandingResult:
        if self.landing_verifier is not None:
            try:
                result = self.landing_verifier(anchor, region, timeout)
            except Exception as exc:
                return LandingResult(False, "landing_timeout", detail=str(exc))
            if isinstance(result, LandingResult):
                return result
            if isinstance(result, tuple):
                ok = bool(result[0])
                reason = str(result[1]) if len(result) > 1 else ("ok" if ok else "landing_timeout")
                fix = result[2] if len(result) > 2 else None
                return LandingResult(ok, reason, 2 if ok else 0, fix)
            return LandingResult(bool(result), "ok" if result else "landing_timeout", 2 if result else 0)
        if self.locator is None:
            return LandingResult(False, "landing_timeout", detail="landing_locator_unavailable")
        tf = map_transform(region)
        px, py = tf.world_to_canvas(*anchor.spawn_xy)
        try:
            self.locator.expect_landing(region, px, py)
        except Exception:
            pass
        base_timeout = max(0.1, float(timeout))
        # Smart loading wait (Part A): if the game is genuinely on a Loading screen, extend
        # waiting up to loading_max_wait_sec (default 90s) instead of aborting early at 18s.
        loading_max_wait = max(base_timeout, float(self.tp.get("loading_max_wait_sec", 90.0)))
        post_load_grace = min(12.0, max(6.0, base_timeout))
        started = self.clock()
        deadline = started + base_timeout
        accepted: list[tuple[int, float, tuple[float, float]]] = []
        last_seq = self._last_seq
        nearest_gap = float("inf")
        saw_wrong_region = saw_too_far = saw_fix = False
        loading_since: float | None = None
        last_loading_log = started
        non_loading_no_fix_since: float | None = None
        last_popup_check = started
        while self.clock() < deadline:
            frame = self._next_fresh(deadline)
            if frame is None:
                break
            seq = int(frame.seq)
            if seq <= last_seq:
                continue
            last_seq = seq
            now = self.clock()
            if self.hud.is_loading_or_transition(frame.image):
                non_loading_no_fix_since = None
                if loading_since is None:
                    loading_since = now
                    last_loading_log = now
                loading_elapsed = now - loading_since
                if loading_elapsed >= loading_max_wait:
                    return LandingResult(
                        False,
                        "loading_frozen",
                        0,
                        None,
                        detail=f"loading_stuck_{loading_elapsed:.1f}s",
                    )
                # Dynamically keep extending deadline while genuinely on a loading screen,
                # plus post-load grace once loading clears.
                hard_cap = loading_since + loading_max_wait + 1.0
                target_deadline = min(hard_cap, now + post_load_grace)
                if target_deadline > deadline:
                    deadline = target_deadline
                if now - last_loading_log >= 15.0:
                    last_loading_log = now
                    self._emit(
                        "wait_landing",
                        stage="loading_wait",
                        beacon=anchor.name,
                        region=region,
                        loadingElapsedSec=round(loading_elapsed, 1),
                        loadingMaxSec=round(loading_max_wait, 1),
                        phaseText=f"正在等待游戏读条加载（已等待 {loading_elapsed:.0f}s / 最长 {loading_max_wait:.0f}s）",
                    )
                continue
            if loading_since is not None:
                # Loading just cleared: ensure enough settling time to verify 2 minimap frames.
                loading_since = None
                if deadline < now + post_load_grace:
                    deadline = now + post_load_grace
            try:
                fix = self.locator.locate(frame.image, ts=float(frame.ts))
            except Exception:
                fix = None
            if fix is None:
                if non_loading_no_fix_since is None:
                    non_loading_no_fix_since = now
                elif (now - non_loading_no_fix_since >= 4.0) and (now - last_popup_check >= 5.0):
                    last_popup_check = now
                    try:
                        from ..perception.popup_guard import try_dismiss_popup_on_bus
                        pop = try_dismiss_popup_on_bus(
                            bus=self.hub,
                            backend=self.backend,
                            clock=self.clock,
                            sleep=self.sleep,
                            stop_check=lambda: bool(self.interrupts and self.interrupts.triggering_now()),
                            report=lambda msg, fields: self._emit("popup_dismiss", message=msg, **fields),
                            ocr=self.ocr,
                            initial_image=frame.image,
                        )
                        if pop.dismissed:
                            non_loading_no_fix_since = None
                            deadline = max(deadline, self.clock() + post_load_grace)
                    except Exception:
                        pass
                continue
            non_loading_no_fix_since = None
            fix_ts = float(getattr(fix, "ts", frame.ts))
            if fix_ts < (accepted[-1][1] if accepted else float("-inf")):
                continue
            if str(getattr(fix, "region", "")) != region:
                saw_wrong_region = True
                accepted.clear()
                continue
            sx, sz = tf.canvas_to_world(float(fix.x), float(fix.y))
            gap = math.hypot(sx - anchor.spawn_xy[0], sz - anchor.spawn_xy[1])
            max_gap = 12.0 if getattr(anchor, "category", "") == "mythical_boss" else 3.0
            if gap > max_gap:
                if gap < nearest_gap:
                    nearest_gap = gap
                    self._emit("wait_landing", expectedCanvas=[round(px, 2), round(py, 2)],
                               observedCanvas=[round(fix.x, 2), round(fix.y, 2)], distanceWorld=round(gap, 2))
                saw_too_far = True
                accepted.clear()
                continue
            saw_fix = True
            if accepted and seq <= accepted[-1][0]:
                continue
            accepted.append((seq, fix_ts, (sx, sz)))
            if len(accepted) >= 2 and accepted[-1][1] > accepted[-2][1]:
                return LandingResult(True, "ok", len(accepted), accepted[-1][2])
        if loading_since is not None and (self.clock() - loading_since) >= loading_max_wait:
            return LandingResult(
                False,
                "loading_frozen",
                0,
                None,
                detail=f"loading_stuck_{self.clock() - loading_since:.1f}s",
            )
        if saw_wrong_region and not saw_fix:
            reason = "landing_region_mismatch"
        elif saw_too_far:
            reason = "landing_too_far"
        elif accepted:
            reason = "landing_unconfirmed"
        else:
            reason = "landing_timeout"
        return LandingResult(False, reason, len(accepted), accepted[-1][2] if accepted else None)

    def _landing_distance(self, anchor: Any, region: str, fix_world) -> float:
        if fix_world is None:
            return 0.0
        return math.hypot(fix_world[0] - anchor.spawn_xy[0], fix_world[1] - anchor.spawn_xy[1])
