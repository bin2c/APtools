"""Strict, bounded start-teleport state chain for ROUND-005.

Sequence: release old input -> inspect current UI -> open only if needed ->
confirm region -> verified viewport -> bring icon clickable -> verify card and
button -> confirm -> loading/settle -> two-frame landing verification.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import time
from typing import Any, Callable

from ..perception.bigmap_locator import BigMapLocator
from ..perception.map_icon import locate_icon, marker_editor, popup_row_changed
from ..perception.bigmap_features import viewport_from_registration
from ..perception.combat_hud import CombatHud
from ..perception.map_button_vision import detect_transport_button
from ..perception.popup_guard import try_dismiss_popup_on_bus
from .anchor_catalog import AnchorCatalog, TeleportChoice, default_anchor_catalog
from .boss_io import wait_for_focus
from .config_schema import default_store
from .contracts import map_transform
from .interrupts import InterruptManager, InterruptPriority
from .map_teleport import TeleportAborted, TeleportOutcome, _StageFail
from .recovery_guard import RecoveryGuard
from .runtime_guard import FailureScreenshotStore
from .teleport_support import LandingResult, TeleportSupportMixin, drag_executor_disabled

REASON_TEXT = {
    "icon_not_confirmed": ("未确认稳定的传送图标，已取消点击", "请检查地图图标筛选和缩放"),
    "marker_editor": ("发现标记点编辑框，未创建标记", "正在重新确认地图"),
    "map_open_timeout": ("未确认打开地图", "请确认游戏在主界面后重试"),
    "region_mismatch": ("当前地图区域不符", "请切换到所选路线所在区域"),
    "beacon_missing": ("地图上未找到指定信标", "请调整地图视野或确认该信标已解锁"),
    "map_open": ("检查大地图是否打开", ""),
    "region_confirmed": ("已确认地图区域", ""),
    "bigmap_locked": ("已定位传送点", ""),
    "select_marker": ("从重叠图标中选择传送点", ""),
    "transport_click": ("已确认传送按钮", ""),
    "wait_landing": ("正在确认落地位置", ""),
    "map_geometry": ("正在核对大地图地标", ""),
    "retry_budget_exhausted": ("本次传送重试次数已用完", "请重新启动任务"),
    "map_transform_low_confidence": ("地图定位结果不可信", "请扩大地图视野后重试"),
    "card_mismatch": ("选中的目标卡片不符", "已停止点击，请核对信标名称"),
    "unlocked": ("该信标尚未解锁", "请先在游戏内解锁该点位"),
    "button_tracking_only": ("该目标目前只能追踪、不能传送", "请选择可传送的起始点"),
    "beacon_not_found": ("未找到目标图标", "请重新打开地图后重试"),
    "landing_timeout": ("传送后未确认落地位置", "请确认网络与画面后重试"),
    "landing_too_far": ("实际落点与预期起点偏差过大", "已停止移动，请检查地图样本或重新选择起点"),
    "landing_region_mismatch": ("传送后区域不符", "请检查所选信标与路线区域"),
    "landing_unconfirmed": ("落点只确认了一帧", "请等待画面稳定后重试"),
    "drag_ineffective": ("拖动地图后位置没有变化", "请手动调整地图视角后重试"),
    "loading_timeout": ("等待传送加载超时", "请检查游戏画面并重试"),
    "loading_frozen": ("游戏读条长时间卡死", "正在自动重启游戏并恢复任务"),
    "unknown_beacon": ("所选传送点无效或不属于当前区域", "请重新选择路线默认或编号传送点"),
    "user_cancel": ("用户已停止", "已释放按键"),
}


class TeleportController(TeleportSupportMixin):
    def __init__(self, *, hub: Any, backend: Any, ocr: Any = None, config: dict | None = None,
                 interrupts: InterruptManager | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, catalog: AnchorCatalog | None = None,
                 bigmap: BigMapLocator | None = None, locator: Any = None, session: Any = None,
                 on_event: Callable[[str, dict], None] | None = None,
                 ui_detector: Callable[[Any, str], str] | None = None,
                 viewport_locator: Callable[[Any, str], Any] | None = None,
                 landing_verifier: Callable[[Any, str, float], Any] | None = None,
                 drag_executor: Callable[[float, float, float, float], None] | None = None,
                 game_recovery: Any = None):
        self.tasks_cfg = config or default_store().load("tasks")
        self.tp = self.tasks_cfg.get("boss", {}).get("teleport", {}) or {}
        self.hub, self.backend, self.ocr = hub, backend, ocr
        self.interrupts = interrupts or InterruptManager(clock=clock)
        self.clock, self.sleep = clock, sleep
        self.catalog = catalog or default_anchor_catalog()
        self.bigmap = bigmap or BigMapLocator()
        self.locator = locator
        self.session = session
        self.recovery = RecoveryGuard(max_per_key=2, max_consecutive_global=3)
        self.failure_store = FailureScreenshotStore()
        self.on_event = on_event
        self.hud = CombatHud(clock=clock)
        self.ui_detector = ui_detector
        self.viewport_locator = viewport_locator
        self.landing_verifier = landing_verifier
        self.drag_executor = drag_executor
        self.game_recovery = game_recovery
        self._last_seq = -1
        self._last_frame: Any | None = None
        self.last_landing: LandingResult | None = None
        self.last_remaining_challenges: int | None = None
        self.last_daily_limit: int | None = None
        self.stage = "idle"
        self._landing_reason = "landing_timeout"

    # -- events/timing ---------------------------------------------------
    def _emit(self, event: str, **fields: Any) -> None:
        self.stage = event
        stage = str(fields.pop("stage", event))
        reason = str(fields.get("reason", ""))
        title, next_text = REASON_TEXT.get(reason or event, (event, ""))
        payload = {"event": event, "stage": stage, "phaseText": title, "nextStep": next_text, **fields}
        if self.on_event is not None:
            try:
                self.on_event(stage, payload)
            except Exception:
                pass

    def _check_abort(self) -> None:
        request = self.interrupts.triggering_now()
        if request is not None:
            raise TeleportAborted(request.priority, request.name)
        if self.session is not None and getattr(self.session, "cancelled", False):
            raise TeleportAborted(InterruptPriority.EMERGENCY_STOP, "任务已停止")

    def _wait_focus(self) -> float:
        return wait_for_focus(
            self.backend,
            session=self.session,
            clock=self.clock,
            sleep=self.sleep,
            on_pause=lambda: self._emit("focus_paused", reason="游戏窗口失焦，传送已自动暂停，切回窗口后继续"),
            on_resume=lambda dt: self._emit("focus_resumed", pausedSec=round(dt, 2)),
        )

    def _sleep_checked(self, seconds: float) -> None:
        deadline = self.clock() + max(0.0, float(seconds))
        while True:
            self._check_abort()
            paused = self._wait_focus()
            if paused > 0.0:
                deadline += paused
                continue
            remaining = deadline - self.clock()
            if remaining <= 0:
                return
            self.sleep(min(0.04, remaining))

    def _interval(self, key: str, default: float) -> float:
        return float(self.tp.get(key, default))

    def _mark_baseline(self) -> None:
        self._last_seq = max(self._last_seq, int(getattr(self.hub, "last_seq", self._last_seq)))

    def _next_fresh(self, deadline: float):
        while True:
            self._check_abort()
            paused = self._wait_focus()
            if paused > 0.0:
                deadline += paused
                continue
            remaining = deadline - self.clock()
            if remaining <= 0:
                return None
            started = self.clock()
            frame = self.hub.latest()
            if frame is None or int(getattr(frame, "seq", 0)) <= self._last_seq:
                frame = self.hub.wait_next(self._last_seq, timeout=min(0.05, remaining))
            if frame is not None and int(getattr(frame, "seq", 0)) > self._last_seq:
                self._last_seq = int(frame.seq)
                self._last_frame = frame
                now = self.clock()
                frame_ts = float(getattr(frame, "ts", now))
                max_age = float(self.tp.get("frame_max_age_sec", 0.35))
                if not math.isfinite(frame_ts) or frame_ts > now + 0.1 or now - frame_ts > max_age:
                    self._emit("stale_frame", seq=int(frame.seq), age_ms=round((now - frame_ts) * 1000.0, 1))
                    self.sleep(min(0.01, max(0.001, deadline - self.clock())))
                    continue
                if self.clock() - started < 0.001:
                    # Scripted hubs return instantly; pace polling on the session clock.
                    self.sleep(min(0.01, max(0.001, deadline - self.clock())))
                return frame
            self.sleep(min(0.01, max(0.001, deadline - self.clock())))

    def _fresh_frame(self, timeout: float):
        return self._next_fresh(self.clock() + max(0.01, float(timeout)))

    def _wait_nonloading(self, timeout: float):
        deadline = self.clock() + max(0.0, timeout)
        while self.clock() < deadline:
            frame = self._next_fresh(deadline)
            if frame is None:
                return None
            if not self.hud.is_loading_or_transition(frame.image):
                return frame
        return None

    # -- UI state --------------------------------------------------------
    def _detect_ui(self, frame: Any, region: str) -> str:
        if frame is None:
            return "unknown"
        if self.hud.is_loading_or_transition(frame.image):
            return "loading"
        if self.ui_detector is not None:
            try:
                return str(self.ui_detector(frame, region))
            except Exception:
                return "unknown"
        cached, match = getattr(self, "_map_match", (None, None))
        if cached is frame:
            if match is None:
                return "world"
            return "open_region" if match.region == region else "open_other"
        regions = [path.stem for path in sorted(Path(self.bigmap.overview_dir).glob("*.webp"))]
        viewport = self.bigmap.identify(frame.image, regions)
        self._map_match = (frame, viewport)
        self._emit("map_geometry", expected=region, detected=viewport.region if viewport else None,
                   votes=self.bigmap.region_votes, seq=getattr(frame, "seq", None),
                   size=list(frame.image.shape[:2]))
        if viewport is None:
            return "world"
        return "open_region" if viewport.region == region else "open_other"

    # -- OCR helpers -----------------------------------------------------
    @staticmethod
    def _compact(text: Any) -> str:
        return re.sub(r"\s+", "", str(text or ""))

    def _ocr_lines(self, frame: Any, roi: tuple | list, scale: float = 1.4, *, fallback: bool | None = None) -> list[dict]:
        if self.ocr is None or frame is None:
            return []
        img = frame.image
        img_w = int(getattr(frame, "width", img.shape[1] if img is not None else 0))
        roi_area = max(0.0, float(roi[2]) - float(roi[0])) * max(0.0, float(roi[3]) - float(roi[1]))
        small_roi = roi_area <= 0.11
        wide_roi = roi_area >= 0.35
        if wide_roi and img_w > 1280:
            # Cap wide-canvas OCR input width (~1280px) so 1440p/4K World Map scans finish in ~0.25s instead of 4-12s.
            effective_scale = min(float(scale), 1280.0 / float(img_w))
        elif img_w >= 1920 and not small_roi:
            effective_scale = min(float(scale), 1.0)
        else:
            effective_scale = float(scale)
        use_fallback = False if (fallback is False or wide_roi) else fallback
        try:
            if use_fallback is not None:
                try:
                    result = self.ocr.recognize_region(img, tuple(roi), scale=effective_scale, fallback=use_fallback)
                except TypeError:
                    result = self.ocr.recognize_region(img, tuple(roi), scale=effective_scale)
            else:
                result = self.ocr.recognize_region(img, tuple(roi), scale=effective_scale)
        except Exception:
            return []
        width, height = max(1, int(getattr(frame, "width", frame.image.shape[1]))), max(1, int(getattr(frame, "height", frame.image.shape[0])))
        lines: list[dict] = []
        for raw in getattr(result, "lines", []) or []:
            if float(raw.get("score", 1.0)) < 0.55:
                continue
            cx = (float(raw.get("x", 0)) + float(raw.get("w", 0)) * 0.5) / width
            cy = (float(raw.get("y", 0)) + float(raw.get("h", 0)) * 0.5) / height
            if not (roi[0] - 0.01 <= cx <= roi[2] + 0.01 and roi[1] - 0.01 <= cy <= roi[3] + 0.01):
                continue
            lines.append({"text": str(raw.get("text", "")), "compact": self._compact(raw.get("text", "")),
                          "x": cx, "y": cy, "score": float(raw.get("score", 1.0))})
        return lines

    def _find_exact(self, frame: Any, roi: tuple | list, targets: tuple[str, ...], scale: float) -> tuple[float, float] | None:
        names = {self._compact(item) for item in targets if self._compact(item)}
        for line in self._ocr_lines(frame, roi, scale):
            if line["compact"] in names:
                return line["x"], line["y"]
        return None

    @staticmethod
    def _label(text: str) -> str:
        import unicodedata
        return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())

    @classmethod
    def _title_matches(cls, raw_text: str, target_label: str) -> bool:
        """Match target card title tolerating level prefix, middot suffix, or 1-char OCR typo."""
        stripped = re.sub(r"^(?:lv\.?|等级)\s*\d+\s*", "", str(raw_text or "").strip(), flags=re.IGNORECASE)
        cand = cls._label(stripped)
        if not cand or not target_label:
            return False
        if cand == target_label:
            return True
        # OCR can include a numbered badge separated by a middot from the exact title.
        badge_title = re.fullmatch(r"[0-9０-９]{1,2}\s*[·•.]\s*(.+)", stripped)
        if badge_title and cls._label(badge_title[1]) == target_label:
            return True
        # RapidOCR occasionally garbles the "Lv.30/40" badge in front of a Boss card title
        # (e.g. "； 《 0 角 斗 蜥" -> "0角斗蜥", "； 0 雷 冠 牦" -> "0雷冠牦", "不 雷 冠 牦" -> "不雷冠牦").
        cjk_tail = cls._label(re.sub(r"^[^\u4e00-\u9fff]{1,8}", "", stripped))
        if len(target_label) >= 2 and cjk_tail == target_label:
            return True
        if len(target_label) >= 3 and len(cjk_tail) == len(target_label) + 1 and cjk_tail.endswith(target_label):
            return True
        # Mythical beast titles like "幻域兽·柯瑞夏" may show either full name or short suffix "柯瑞夏"
        # depending on client/UI state.
        if target_label.startswith("幻域兽") and len(target_label) >= 6:
            short_lbl = target_label[3:]
            if cand == short_lbl or (short_lbl in cand and len(cand) <= len(short_lbl) + 2):
                return True
            if len(cand) == len(short_lbl) and sum(1 for a, b in zip(cand, short_lbl) if a == b) >= len(short_lbl) - 1:
                return True
        # Single-char CJK OCR tolerance for 3-char Boss/beacon titles (e.g. "0炎品甲" -> "炎晶甲",
        # "森镜鹿" -> "森境鹿", "雷冠毛" -> "雷冠牦").
        if len(target_label) == 3 and len(cjk_tail) == 3:
            if sum(1 for a, b in zip(cjk_tail, target_label) if a == b) >= 2:
                return True
        if len(target_label) >= 4:
            # Exact substring only when candidate has at most 2 extra fused icon/noise chars.
            if target_label in cand and len(cand) <= len(target_label) + 2:
                return True
            # Slide window of target length across candidate (handles 1 leading icon char like "各炎素霸主").
            tlen = len(target_label)
            if abs(len(cand) - tlen) <= 1:
                for start in range(max(1, len(cand) - tlen + 1)):
                    sub = cand[start:start + tlen]
                    if len(sub) == tlen:
                        matches = sum(1 for a, b in zip(sub, target_label) if a == b)
                        if matches >= tlen - 1:
                            return True
            # Also handle equal-length single OCR substitution (e.g. "炎素霸主" vs "炎鬃霸主").
            if len(cand) == tlen and sum(1 for a, b in zip(cand, target_label) if a == b) >= tlen - 1:
                return True
        return False

    @classmethod
    def select_overlap_row(
        cls,
        options: list[dict],
        target_label: str,
        known_beacon_labels: set[str] | None = None,
    ) -> tuple[dict | None, str]:
        """Choose the target entry from an overlapping map-marker popup list.

        Absorbed from AzurAssistant's ``TeleportOverlap``:
        1. Prefer an unambiguous match to ``target_label``;
        2. Otherwise, if the list contains exactly one selectable teleport beacon row
           (matched by known region beacon names or teleport keywords, excluding non-beacon
           quest/mob rows), return it as ``unique_substitute``.
        """
        if not options:
            return None, "empty"
        exact = [row for row in options if cls._title_matches(row.get("text", ""), target_label)]
        if len(exact) == 1:
            return exact[0], "exact"
        if len(exact) > 1:
            # Disambiguate by highest OCR score
            exact.sort(key=lambda r: float(r.get("score", 0.0)), reverse=True)
            return exact[0], "exact_best"

        non_beacon_kw = ("任务", "委托", "宝箱", "奇波", "挑战", "秘境", "追踪")
        beacon_kw = ("信标", "传送", "锚点", "遗迹", "城邦", "祭坛", "营地", "渡口", "山谷", "白陵", "深涧")
        known = known_beacon_labels or set()
        substitutes = []
        for row in options:
            raw = str(row.get("text", "") or "").strip()
            lbl = cls._label(raw)
            if not lbl or any(k in raw for k in non_beacon_kw):
                continue
            if (known and any(cls._title_matches(raw, kb) for kb in known)) or any(k in raw for k in beacon_kw):
                substitutes.append(row)
        if len(substitutes) == 1:
            return substitutes[0], "unique_substitute"
        return None, "no_match"

    def _read_target_panel(self, anchor, region, click_xy: tuple[float, float] | None = None, *, before=None):
        scale = float(self.tp.get("track_ocr_scale", 1.5))
        target = self._label(anchor.name)
        if not target:
            raise _StageFail("card_mismatch")
        selected = False
        for attempt in range(3):
            panel = self._wait_nonloading(self._interval("panel_timeout_sec", 1.0))
            if panel is None:
                raise _StageFail("panel_timeout")
            # Check full title (exact or single-char OCR tolerant) in the header, never body text.
            roi = self.tp.get("target_header_roi", [0.74, 0, 1, .13])
            lines = self._ocr_lines(panel, roi, scale)
            if marker_editor(panel.image) or any(
                any(word in line.get("compact", line.get("text", "")) for word in ("标记点", "创建标注", "新建标记", "建立标记"))
                for line in lines
            ):
                raise _StageFail("marker_editor")
            if any(self._title_matches(line["text"], target) for line in lines):
                return panel
            tight = self._ocr_lines(panel, (.78, .026, .995, .101), 2.0)
            if any(self._title_matches(line["text"], target) for line in tight):
                return panel
            category = str(getattr(anchor, "category", "") or "")
            if category in ("boss", "mythical_boss"):
                from .teleport_track import is_confirmed_boss_card_fallback
                if is_confirmed_boss_card_fallback(self, panel, anchor.name, lines + tight):
                    return panel
            self._emit("card_read", expected=anchor.name, attempt=attempt + 1,
                       titles=[line["text"] for line in lines + tight][:6])
            if not selected and attempt < 2:
                # Inspect both standard right-side overlap popup AND a dynamic ROI around the click point.
                overlap_rois: list[tuple[float, float, float, float]] = [(.595, .475, .805, .765)]
                if click_xy is not None:
                    cx, cy = float(click_xy[0]), float(click_xy[1])
                    dyn = (
                        max(0.05, cx - 0.04),
                        max(0.08, cy - 0.16),
                        min(0.95, cx + 0.24),
                        min(0.92, cy + 0.22),
                    )
                    overlap_rois.append(dyn)
                picked = None
                pick_mode = "no_match"
                for ov_roi in overlap_rois:
                    options = self._ocr_lines(panel, ov_roi, scale)
                    picked, pick_mode = self.select_overlap_row(options, target)
                    if picked is None:
                        continue
                    if pick_mode != "exact" or (click_xy is not None and not popup_row_changed(
                            before, panel.image, picked["x"], picked["y"])):
                        picked = None
                        continue
                    break
                if picked is not None:
                    selected = True
                    self._check_abort()
                    self._mark_baseline()
                    self._emit("select_marker", beacon=anchor.name, region=region,
                               matchMode=pick_mode, selectedText=picked.get("text", ""))
                    self.backend.click_normalized(picked["x"], picked["y"], button="left", hold=.045)
                    self._sleep_checked(.4)
                    continue
            if attempt < 2:
                self._sleep_checked(.15)
        raise _StageFail("card_mismatch")

    def _verified_icon(self, frame, nx, ny, *, boss, expected_name=None):
        """Never click the prediction alone. Require a stable icon in two distinct observations."""
        self._last_icon_conflict = False
        if frame is None or marker_editor(frame.image):
            raise _StageFail("marker_editor" if frame is not None else "icon_not_confirmed")
        first = locate_icon(frame.image, nx, ny, boss=boss)
        if first is None:
            raise _StageFail("icon_not_confirmed")
        if boss and expected_name:
            from .teleport_track import _is_full_name
            x, y = first
            roi = (max(0, x-.069), y+.022, min(1, x+.069), min(1, y+.073))
            for label in self._ocr_lines(frame, roi, 2.0):
                text = label.get("compact", "")
                if abs(label["x"] - x) > .032 or label.get("score", 1.) < .75:
                    continue
                if ("未知气息" in text or re.search(r"(?:lv\.?|等级)\d+[一-鿿]{2,}", text, re.I)):
                    if not _is_full_name(text, expected_name):
                        self._last_icon_conflict = True
                        self._emit("icon_name_conflict", expected=expected_name, observed=text)
                        raise _StageFail("icon_not_confirmed")
        self._sleep_checked(.075)
        self._mark_baseline()
        fresh = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.5))
        if (fresh is None or fresh.seq <= frame.seq or not fresh.ts > frame.ts
                or fresh.image.shape != frame.image.shape):
            raise _StageFail("icon_not_confirmed")
        if marker_editor(fresh.image):
            raise _StageFail("marker_editor")
        second = locate_icon(fresh.image, nx, ny, boss=boss)
        h, w = frame.image.shape[:2]
        if (second is None or math.hypot((first[0]-second[0])*w, (first[1]-second[1])*h) > max(4, h*.009)
                or not 0 <= self.clock() - fresh.ts <= .35):
            raise _StageFail("icon_not_confirmed")
        self._check_abort()
        self._emit("icon_confirmed", predicted=[round(nx, 4), round(ny, 4)],
                   observed=[round(t, 4) for t in second], frameSize=[w,h])
        return second

    def _verified_projected_icon(self, frame, region, anchor, viewport, icon_canvas, nx, ny):
        """Verify a map anchor whose icon was not matched by the strict HSV ring detector.

        Used for mythical beasts (e.g. 幻域兽·柯瑞夏) and zoomed-in sub-transfer/facility nodes
        (e.g. 花林幽境·简易节点 for 森境鹿). Requires either two fresh frames confirming the local
        OCR label near (nx, ny) or two fresh frames with a high-confidence, spatially stable
        big-map viewport projection. The subsequent card-header OCR strictly confirms target
        identity and aborts immediately if a marker editor opens instead.
        """
        if frame is None or marker_editor(getattr(frame, "image", None)):
            raise _StageFail("marker_editor" if frame is not None else "icon_not_confirmed")
        h, w = frame.image.shape[:2]
        target_label = self._label(getattr(anchor, "name", ""))
        scale = float(self.tp.get("boss_ocr_scale", 1.5))
        offset = float(self.tp.get("boss_icon_offset_y", 0.024))
        local_roi = (
            max(0.04, float(nx) - 0.16),
            max(0.06, float(ny) - 0.10),
            min(0.94, float(nx) + 0.16),
            min(0.90, float(ny) + 0.16),
        )
        matched_line = None
        if target_label and self.ocr is not None:
            for line in self._ocr_lines(frame, local_roi, scale):
                if self._title_matches(line.get("text", ""), target_label):
                    matched_line = line
                    break
        if matched_line is not None:
            cand_x = float(matched_line["x"])
            cand_y = max(0.05, float(matched_line["y"]) - offset)
            self._sleep_checked(0.075)
            self._mark_baseline()
            fresh = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.5))
            if (
                fresh is None
                or fresh.seq <= frame.seq
                or not fresh.ts > frame.ts
                or fresh.image.shape != frame.image.shape
                or not 0 <= self.clock() - fresh.ts <= 0.35
            ):
                raise _StageFail("icon_not_confirmed")
            if marker_editor(fresh.image):
                raise _StageFail("marker_editor")
            second_line = None
            for line in self._ocr_lines(fresh, local_roi, scale):
                if self._title_matches(line.get("text", ""), target_label):
                    second_line = line
                    break
            if second_line is not None:
                cand2_x = float(second_line["x"])
                cand2_y = max(0.05, float(second_line["y"]) - offset)
                if math.hypot((cand_x - cand2_x) * w, (cand_y - cand2_y) * h) <= max(6.0, h * 0.015):
                    self._check_abort()
                    self._emit(
                        "icon_confirmed",
                        predicted=[round(float(nx), 4), round(float(ny), 4)],
                        observed=[round(cand2_x, 4), round(cand2_y, 4)],
                        frameSize=[w, h],
                        method="projected_ocr",
                    )
                    return cand2_x, cand2_y

        vp_score = float(getattr(viewport, "score", 0.0) or 0.0) if viewport is not None else 0.0
        if viewport is None or vp_score < 0.70 or not (0.10 <= float(nx) <= 0.80 and 0.08 <= float(ny) <= 0.88):
            raise _StageFail("icon_not_confirmed")
        self._sleep_checked(0.075)
        self._mark_baseline()
        fresh = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.5))
        if (
            fresh is None
            or fresh.seq <= frame.seq
            or not fresh.ts > frame.ts
            or fresh.image.shape != frame.image.shape
            or not 0 <= self.clock() - fresh.ts <= 0.35
        ):
            raise _StageFail("icon_not_confirmed")
        if marker_editor(fresh.image):
            raise _StageFail("marker_editor")
        vp2 = self._locate_viewport(fresh, region)
        vp2_score = float(getattr(vp2, "score", 0.0) or 0.0) if vp2 is not None else 0.0
        if vp2 is None or vp2_score < 0.70:
            raise _StageFail("icon_not_confirmed")
        nx2, ny2 = vp2.world_to_screen(*icon_canvas)
        if not (0.10 <= float(nx2) <= 0.80 and 0.08 <= float(ny2) <= 0.88):
            raise _StageFail("icon_not_confirmed")
        if math.hypot((float(nx2) - float(nx)) * w, (float(ny2) - float(ny)) * h) > max(6.0, h * 0.012):
            raise _StageFail("icon_not_confirmed")
        self._check_abort()
        self._emit(
            "icon_confirmed",
            predicted=[round(float(nx), 4), round(float(ny), 4)],
            observed=[round(float(nx2), 4), round(float(ny2), 4)],
            frameSize=[w, h],
            method="mythical_viewport" if getattr(anchor, "category", "") == "mythical_boss" else "projected_viewport",
            confidence=round(vp2_score, 4),
        )
        return float(nx2), float(ny2)

    _verified_mythical_icon = _verified_projected_icon

    def _select_target_panel(self, anchor, region, viewport, *, frame, retry_overlap=False):
        icon_canvas = map_transform(region).world_to_canvas(*anchor.icon_xy)
        category = str(getattr(anchor, "category", "") or "")
        is_mythical = category == "mythical_boss"
        for attempt in range(2):
            self._check_abort()
            nx, ny = viewport.world_to_screen(*icon_canvas)
            try:
                nx, ny = self._verified_icon(
                    frame, nx, ny, boss=category in ("boss", "mythical_boss"), expected_name=anchor.name
                )
            except _StageFail as exc:
                allow_projected = bool(
                    exc.reason == "icon_not_confirmed"
                    and not getattr(self, "_last_icon_conflict", False)
                    and (is_mythical or attempt > 0)
                )
                if allow_projected:
                    try:
                        nx, ny = self._verified_projected_icon(frame, region, anchor, viewport, icon_canvas, nx, ny)
                    except _StageFail as proj_exc:
                        exc = proj_exc
                    else:
                        exc = None
                if exc is not None:
                    if attempt or exc.reason != "icon_not_confirmed":
                        raise exc
                    # Zoomed-out maps hide icons. Never click bare terrain to test a hypothesis.
                    self._emit("bigmap_retry", beacon=anchor.name, region=region, reason=exc.reason)
                    current = self._fresh_frame(1.)
                    if current is None or self._detect_ui(current, region) != "open_region":
                        raise _StageFail("map_open_timeout")
                    if marker_editor(current.image):
                        raise _StageFail("marker_editor")
                    if not self._zoom_map(out=False, ticks=2):
                        if category != "boss":
                            nx, ny = self._verified_projected_icon(
                                frame, region, anchor, viewport, icon_canvas, nx, ny
                            )
                        else:
                            raise exc
                    else:
                        self._sleep_checked(.45)
                        self._mark_baseline()
                        current = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.5))
                        if current is None or self._detect_ui(current, region) != "open_region":
                            raise _StageFail("map_open_timeout")
                        frame, viewport, _ = self._bring_clickable(current, region, anchor)
                        continue
            self._emit("bigmap_locked", beacon=anchor.name, region=region, x=round(nx, 4), y=round(ny, 4),
                       confidence=round(float(viewport.score), 4))
            self._mark_baseline()
            self.backend.click_normalized(float(nx), float(ny), button="left",
                                          hold=float(self.tp.get("click_hold_sec", 0.045)))
            self._sleep_checked(float(self.tp.get("select_wait_sec", 0.25)))
            retry_reason = "overlapping_card_zoom_in"
            try:
                return self._read_target_panel(anchor, region, click_xy=(float(nx), float(ny)),
                                               before=getattr(frame, "image", None))
            except _StageFail as exc:
                can_retry_marker = bool(is_mythical and exc.reason == "marker_editor")
                can_retry_card = bool(retry_overlap and exc.reason == "card_mismatch")
                if attempt or not (can_retry_card or can_retry_marker):
                    raise
                retry_reason = "mythical_marker_editor_zoom_in" if can_retry_marker else "overlapping_card_zoom_in"
            self._check_abort()
            self._emit("bigmap_retry", beacon=anchor.name, region=region, reason=retry_reason)
            current = self._fresh_frame(1.)
            if current is None or self._detect_ui(current, region) != "open_region":
                raise _StageFail("marker_editor" if retry_reason == "mythical_marker_editor_zoom_in" else "card_mismatch")
            if retry_reason != "mythical_marker_editor_zoom_in" and marker_editor(getattr(current, "image", None)):
                raise _StageFail("marker_editor")
            self._mark_baseline()
            self.backend.tap_key("ESC", hold=float(self.tp.get("map_key_hold_sec", 0.06)))
            self._sleep_checked(0.35)
            frame = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.5))
            if frame is None or self._detect_ui(frame, region) != "open_region" or marker_editor(getattr(frame, "image", None)):
                break
            if not self._zoom_map(out=False, ticks=2):
                break
            self._mark_baseline()
            frame = self._wait_nonloading(self._interval("map_frame_timeout_sec", 2.5))
            if frame is None:
                raise _StageFail("map_frame_timeout")
            frame, viewport, _ = self._bring_clickable(frame, region, anchor)
        raise _StageFail("card_mismatch")

    # -- main transport --------------------------------------------------
    def teleport(self, region: str, choice: str | None = "route", default_id: str | None = None,
                 pose: Any = None, *,
                 landing_timeout: float | None = None, boss_name: str | None = None,
                 probe_separate_card: bool = True) -> TeleportOutcome:
        resolved = self.catalog.resolve(region, choice, default_id)
        if resolved.mode == "none":
            if resolved.reason in ("explicit_no_teleport", "no_route_default"):
                if self.ocr is not None:
                    try:
                        self._ensure_main_hud(region, max_esc=4)
                    except Exception:
                        pass
                self._emit("start_teleport", stage="skipped", reason=resolved.reason, nextStep="按要求原地开始")
                return TeleportOutcome(True, "no_teleport", "none", detail=resolved.reason)
            self._emit("teleport_failed", reason=resolved.reason)
            return TeleportOutcome(False, resolved.reason, "select_beacon", detail=resolved.reason)
        if resolved.anchor is None:
            self._emit("teleport_failed", reason=resolved.reason)
            return TeleportOutcome(False, resolved.reason, "select_beacon", detail=resolved.reason)
        anchor = resolved.anchor
        if resolved.reason == "region_mismatch":
            self._emit("teleport_failed", reason="region_mismatch")
            return TeleportOutcome(False, "region_mismatch", "select_beacon")
        attempts = 2
        budget_key = f"teleport:{region}:{anchor.local_id}"
        self.recovery.begin_operation(budget_key)
        last = TeleportOutcome(False, "map_open_timeout", "select_beacon")
        restarted_for_freeze = False
        attempt = 0
        while attempt < attempts:
            attempt += 1
            if self.session is not None:
                if not self.session.consume_retry(budget_key, attempts):
                    self._emit("teleport_failed", reason="retry_budget_exhausted", attempt=attempt)
                    return TeleportOutcome(False, "retry_budget_exhausted", "start_teleport", beacon=self._beacon_payload(anchor, region))
            outcome = self._attempt(anchor, region, attempt, landing_timeout, boss_name,
                                    probe_separate_card=probe_separate_card)
            if outcome.ok:
                self.recovery.record_success(budget_key)
                if self.session is not None:
                    self.session.reset_retry(budget_key)
                return outcome
            if not outcome.ok:
                last_img = getattr(self._last_frame, "image", None)
                snap_path = self.failure_store.save(last_img, "teleport", outcome.reason, detail=f"{region}:{anchor.name}")
                if snap_path is not None:
                    self._emit("failure_snapshot", path=str(snap_path), reason=outcome.reason, beacon=anchor.name)
            last = outcome
            # Part B: True loading freeze -> restart game client, rebind HWND, enter world, retry cleanly!
            if outcome.reason == "loading_frozen" and self.game_recovery is not None and not restarted_for_freeze:
                restarted_for_freeze = True
                rec = self.game_recovery.restart_and_enter_world(reason="loading_frozen")
                if rec.ok:
                    self._last_seq = int(getattr(self.hub, "last_seq", -1))
                    self._last_frame = None
                    self.recovery.begin_operation(budget_key)
                    if self.session is not None:
                        self.session.reset_retry(budget_key)
                    attempt = 0
                    self._emit(
                        "bigmap_retry",
                        reason="loading_frozen_restarted",
                        attempt=1,
                        next=1,
                        beacon=anchor.name,
                        phaseText="游戏已重启并回到大世界，重新执行起点传送",
                    )
                    continue
                last = TeleportOutcome(False, f"loading_frozen:{rec.reason}", outcome.stage, detail=rec.reason)
                break
            decision = self.recovery.record_failure(budget_key, outcome.reason, max_attempts=attempts)
            if self.session is not None and self.session.is_deterministic_failure(outcome.reason):
                break
            if decision.action != "retry":
                if decision.action == "trip":
                    self._emit("circuit_breaker", reason=outcome.reason, message=decision.message,
                               consecutive=decision.consecutive_failures)
                break
            if decision.reset_ui:
                try:
                    self.backend.keyguard.release_all()
                    self._ensure_main_hud(region, max_esc=2, known_open=False)
                except Exception:
                    pass
            self._emit("bigmap_retry", reason=outcome.reason, attempt=attempt, next=attempt + 1,
                       category=decision.category, resetUi=decision.reset_ui)
        # Leave the file intact on a process crash, but a completed operation
        # must never spend the next lap's attempts.
        if self.session is not None:
            self.session.reset_retry(budget_key)
        return last

    def _beacon_payload(self, anchor: Any, region: str) -> dict:
        tf = map_transform(region)
        x, y = tf.world_to_canvas(*anchor.spawn_xy)
        ix, iy = tf.world_to_canvas(*anchor.icon_xy)
        return {"id": anchor.local_id, "sourceId": anchor.source_id, "name": anchor.name, "region": region,
                "category": anchor.category, "x": round(x, 2), "y": round(y, 2),
                "iconX": round(ix, 2), "iconY": round(iy, 2), "spawnX": round(x, 2), "spawnY": round(y, 2)}

    def _attempt(self, anchor: Any, region: str, attempt: int, landing_timeout: float | None,
                 boss_name: str | None = None, *, probe_separate_card: bool = True) -> TeleportOutcome:
        stage = "release_input"
        map_open_here = False
        aborted = False
        self.last_count_boss = boss_name
        self.last_remaining_challenges = None
        self.last_daily_limit = None
        try:
            self._check_abort()
            try:
                self.backend.keyguard.release_all()
            except Exception:
                self.backend.emergency_stop()
            self._emit("start_teleport", stage="release_input", attempt=attempt, region=region, anchor=anchor.name,
                       beaconId=anchor.local_id)
            stage = "inspect_ui"
            frame = self._fresh_frame(self._interval("map_open_timeout_sec", 6.0))
            if frame is None:
                raise _StageFail("map_open_timeout")
            state = self._detect_ui(frame, region)
            if state == "loading":
                load_wait = max(self._interval("loading_timeout_sec", 18.0), float(self.tp.get("loading_max_wait_sec", 90.0)))
                self._emit("wait_landing", stage="loading_wait", beacon=anchor.name, region=region,
                           phaseText=f"检测到游戏正在读条加载，最长等待 {load_wait:.0f}s")
                nonload = self._wait_nonloading(load_wait)
                if nonload is None:
                    raise _StageFail("loading_frozen")
                frame = nonload
                state = self._detect_ui(frame, region)
            if state == "open_other":
                map_open_here = True
                switched = self._switch_region_via_world_map(frame, region)
                if switched is None:
                    map_open_here = False
                    raise _StageFail("region_mismatch")
                frame, state = switched, "open_region"
            if state in ("open_region",):
                map_open_here = True
                self._emit("map_open", already_open=True, region=region)
            else:
                stage = "open_map"
                # Dismiss verified reward popups or positively-confirmed sub-menus (背包/角色/活动/设置/ESC)
                # before pressing M; NEVER press ESC blindly when on normal overworld HUD.
                if self._is_main_gameplay_hud(frame, region) is False:
                    pop = try_dismiss_popup_on_bus(
                        bus=self.hub, backend=self.backend, clock=self.clock, sleep=self.sleep,
                        stop_check=lambda: bool(self.interrupts and self.interrupts.triggering_now()),
                        report=lambda msg, fields: self._emit("popup_dismiss", message=msg, **fields),
                        ocr=self.ocr, initial_image=getattr(frame, "image", None),
                    )
                    if pop.dismissed:
                        frame = self._fresh_frame(2.0) or frame
                    elif self.ocr is not None:
                        # If player started the task from inside a sub-menu (e.g. 背包/角色/活动/世界地图),
                        # smartly ESC back to overworld HUD before opening the big map.
                        if self._ensure_main_hud(region, max_esc=4):
                            frame = self._fresh_frame(1.5) or frame
                self._emit("map_open", already_open=False, region=region)
                frame = None
                for open_try in range(2):
                    self._mark_baseline()
                    m_hold = float(self.tp.get("map_key_hold_sec", 0.06))
                    if open_try > 0:
                        m_hold = max(0.09, m_hold)
                    self.backend.tap_key(str(self.tp.get("map_key", "M")), hold=m_hold)
                    self._sleep_checked(float(self.tp.get("map_open_delay_sec", 0.45)))
                    deadline = self.clock() + float(self.tp.get("map_open_timeout_sec", 6.0))
                    last_candidate = None
                    while self.clock() < deadline:
                        candidate = self._wait_nonloading(max(0.05, deadline - self.clock()))
                        if candidate is None:
                            break
                        last_candidate = candidate
                        detected = self._detect_ui(candidate, region)
                        if detected == "open_other" and state != "open_other":
                            # Opening animation may momentarily resemble another map.
                            state = detected
                            continue
                        if detected in ("open_region", "open_other"):
                            frame, state = candidate, detected
                            break
                    if frame is not None and state in ("open_region", "open_other"):
                        break
                    if open_try == 0:
                        if self._is_main_gameplay_hud(last_candidate, region) is False:
                            # ESC menu / World Map / sub-menu / popup genuinely swallowed M; clear it and retry M once.
                            pop2 = try_dismiss_popup_on_bus(
                                bus=self.hub, backend=self.backend, clock=self.clock, sleep=self.sleep,
                                stop_check=lambda: bool(self.interrupts and self.interrupts.triggering_now()),
                                report=lambda msg, fields: self._emit("popup_dismiss", message=msg, **fields),
                                ocr=self.ocr, initial_image=getattr(last_candidate, "image", None),
                            )
                            if not pop2.dismissed and not self._ensure_main_hud(region, max_esc=4):
                                break
                            continue
                        # On normal overworld HUD yet M had no effect: clear stuck RDP/OS modifiers
                        # (e.g. Alt/Ctrl stuck down after switching out of child session) and re-focus HWND.
                        self._emit(
                            "input_recover",
                            region=region,
                            reason="map_open_no_response",
                            message="主界面按 M 无响应，正在释放卡住的修饰键并重新激活游戏窗口后重试",
                        )
                        if hasattr(self.backend, "release_os_modifiers"):
                            try:
                                self.backend.release_os_modifiers()
                            except Exception:
                                pass
                        if hasattr(self.backend, "reactivate_window"):
                            try:
                                self.backend.reactivate_window()
                            except Exception:
                                pass
                        self._sleep_checked(0.25)
                        continue
                    break
                if frame is None or state not in ("open_region", "open_other"):
                    raise _StageFail("map_open_timeout")
                if state == "open_other":
                    switched = self._switch_region_via_world_map(frame, region)
                    if switched is None:
                        map_open_here = False
                        raise _StageFail("region_mismatch")
                    frame, state = switched, "open_region"
                map_open_here = True
            stage = "confirm_region"
            self._emit("region_confirmed", region=region, anchor=anchor.name)
            stage = "find_beacon"
            if frame is None:
                frame = self._fresh_frame(self._interval("map_frame_timeout_sec", 2.5))
            if frame is None:
                raise _StageFail("beacon_not_found")
            # The route may start at a village beacon or a different boss; mythical beasts
            # like "幻域兽·柯瑞夏" share their own teleport card with boss_name "柯瑞夏".
            same_boss_anchor = bool(
                boss_name
                and (
                    anchor.name == boss_name
                    or boss_name in anchor.name
                    or TeleportController._title_matches(anchor.name, TeleportController._label(boss_name))
                )
            )
            separate_card = bool(boss_name and not same_boss_anchor)
            if separate_card and probe_separate_card:
                # Check the Boss's own avatar card FIRST (before even dragging to the nearby beacon!)
                # so 0/5 Bosses exit immediately without wasting a drag or teleport.
                from .teleport_track import probe_boss_daily_remaining
                rem, limit = probe_boss_daily_remaining(
                    self, boss_name, region_hint=region, open_frame=frame, keep_map_open=True)
                self.last_remaining_challenges, self.last_daily_limit = rem, limit
                self._check_abort()
                frame = self._fresh_frame(self._interval("map_frame_timeout_sec", 2.5))
                if frame is None or self._detect_ui(frame, region) != "open_region":
                    raise _StageFail("map_open_timeout")
                if rem == 0:
                    # We just confirmed open_region two lines above, so a single ESC cleanly closes the map.
                    self.backend.tap_key("ESC", hold=float(self.tp.get("map_key_hold_sec", 0.06)))
                    self._sleep_checked(0.35)
                    return TeleportOutcome(True, "daily_limit_reached", "daily_limit")
            frame, viewport, (nx, ny) = self._bring_clickable(frame, region, anchor)
            tf = map_transform(region)
            stage = "verify_card"
            panel = self._select_target_panel(anchor, region, viewport, frame=frame,
                                              retry_overlap=anchor.category in ("boss", "mythical_boss"))
            if not separate_card and boss_name:
                try:
                    from .teleport_track import read_daily_remaining
                    rem, limit = read_daily_remaining(self, panel)
                    self.last_remaining_challenges = rem
                    self.last_daily_limit = limit
                    if rem is not None:
                        self._emit("daily_challenges", beacon=anchor.name, region=region, remaining=rem, limit=limit)
                except Exception:
                    pass
            if boss_name and self.last_remaining_challenges == 0:
                self._ensure_main_hud(region, max_esc=2, known_open=True)
                return TeleportOutcome(True, "daily_limit_reached", "daily_limit")
            button_roi = self.tp.get("track_button_roi", [0.755, 0.895, 0.985, 0.955])
            transport_pos = None
            visual_btn = detect_transport_button(getattr(panel, "image", None), self.tp)
            if visual_btn.get("found") and visual_btn.get("center"):
                transport_pos = (float(visual_btn["center"][0]), float(visual_btn["center"][1]))
                self._emit("card_actions", beacon=anchor.name, labels=["传送"], visualButton=True)
            else:
                lines = self._ocr_lines(panel, button_roi, float(self.tp.get("track_ocr_scale", 1.5)))
                buttons = {line["compact"]: line for line in lines}
                if any("未解锁" in key or "尚未解锁" in key for key in buttons):
                    self._emit("card_actions", beacon=anchor.name, labels=list(buttons)[:6])
                    raise _StageFail("unlocked")
                for key in ("传送", "传送至该点", "传送至附近", "立即传送"):
                    if key in buttons:
                        transport_pos = (buttons[key]["x"], buttons[key]["y"])
                        break
                if transport_pos is None:
                    lines += self._ocr_lines(panel, (.754, .835, .991, .976), 1.4)
                    buttons = {line["compact"]: line for line in lines}
                    if any("未解锁" in key or "尚未解锁" in key for key in buttons):
                        self._emit("card_actions", beacon=anchor.name, labels=list(buttons)[:6])
                        raise _StageFail("unlocked")
                    for key in ("传送", "传送至该点", "传送至附近", "立即传送"):
                        if key in buttons:
                            transport_pos = (buttons[key]["x"], buttons[key]["y"])
                            break
                    self._emit("card_actions", beacon=anchor.name, labels=list(buttons)[:6])
                    if transport_pos is None:
                        if any(key in buttons for key in ("追踪", "取消追踪", "停止追踪")):
                            raise _StageFail("button_tracking_only")
                        raise _StageFail("button_not_confirmed")
                else:
                    self._emit("card_actions", beacon=anchor.name, labels=list(buttons)[:6])
            self._check_abort()
            stage = "confirm_transport"
            self._mark_baseline()
            self._emit("transport_click", beacon=anchor.name, direct=True, x=round(transport_pos[0], 4), y=round(transport_pos[1], 4))
            self.backend.click_normalized(transport_pos[0], transport_pos[1], button="left",
                                          hold=float(self.tp.get("confirm_hold_sec", 0.055)))
            self._sleep_checked(float(self.tp.get("confirm_click_wait_sec", 0.18)))
            stage = "wait_dialog"
            dialog = self._wait_nonloading(self._interval("dialog_timeout_sec", 0.8))
            dialog_hit = None
            if dialog is not None:
                dialog_roi = self.tp.get("dialog_roi", [0.30, 0.35, 0.72, 0.75])
                for line in self._ocr_lines(dialog, dialog_roi, float(self.tp.get("dialog_ocr_scale", 1.4))):
                    if any(k in line["compact"] for k in ("是否传送", "目标附近", "传送至")):
                        dialog_hit = line
                        break
            if dialog_hit is not None:
                confirm_roi = self.tp.get("confirm_roi", [0.48, 0.56, 0.68, 0.72])
                confirm_pos = None
                for line in self._ocr_lines(dialog, confirm_roi, float(self.tp.get("dialog_ocr_scale", 1.4))):
                    if line["compact"] in ("确认", "确定", "确认传送", "传送"):
                        confirm_pos = (line["x"], line["y"])
                        break
                if confirm_pos is None:
                    raise _StageFail("dialog_confirm_not_found")
                stage = "click_confirm"
                self._mark_baseline()
                self._emit("confirm_click", beacon=anchor.name, x=round(confirm_pos[0], 4), y=round(confirm_pos[1], 4))
                self.backend.click_normalized(confirm_pos[0], confirm_pos[1], button="left",
                                              hold=float(self.tp.get("confirm_hold_sec", 0.055)))
                self._sleep_checked(float(self.tp.get("confirm_click_wait_sec", 0.4)))
            stage = "wait_landing"
            self._mark_baseline()
            self._emit("wait_landing", beacon=anchor.name, region=region, nextStep="等待两帧不同且时间递增的落地位置")
            timeout = landing_timeout if landing_timeout is not None else self._interval("loading_timeout_sec", 18.0)
            landing = self._verify_landing(anchor, region, timeout)
            if (not landing.ok and landing.reason in ("landing_timeout", "landing_unconfirmed")
                    and self.landing_verifier is None and self.locator is not None):
                # A slow load may have ended just as the first observation window expired.
                # Reacquire fresh minimap frames; the HUD alone never proves arrival.
                self._check_abort()
                self._emit("landing_recheck", phaseText="落地未确认，重新检查游戏画面和小地图",
                           lastMiss=getattr(self.locator, "last_miss", ""))
                landing = self._verify_landing(anchor, region, min(6.0, timeout))
            self.last_landing = landing
            if not landing.ok:
                raise _StageFail(landing.reason)
            self._emit("landing_verified", beacon=anchor.name, region=region, frames=landing.frames,
                       distance=round(self._landing_distance(anchor, region, landing.fix_world), 2))
            map_open_here = False
            payload = self._beacon_payload(anchor, region)
            payload["landingFrames"] = landing.frames
            if landing.fix_world is not None:
                wx, wz = tf.world_to_canvas(*landing.fix_world)
                payload["actualX"] = round(wx, 2)
                payload["actualY"] = round(wz, 2)
            return TeleportOutcome(True, "ok", "beacon_transport", beacon=payload,
                                   distance=round(self._landing_distance(anchor, region, landing.fix_world), 2),
                                   detail=f"{anchor.local_id}:{anchor.name}")
        except TeleportAborted as exc:
            aborted = True
            reason = "emergency_stop" if exc.priority >= InterruptPriority.EMERGENCY_STOP else f"interrupted:{exc.name}"
            self._emit("teleport_failed", stage=stage, reason=reason)
            return TeleportOutcome(False, reason, stage)
        except _StageFail as exc:
            reason = exc.reason
            if hasattr(self.hub, "dump_blackbox") and reason in (
                "map_open_timeout", "map_transform_low_confidence", "region_mismatch",
                "button_not_confirmed", "card_mismatch", "landing_timeout", "landing_too_far",
                "marker_editor", "icon_not_confirmed"
            ):
                try:
                    self.hub.dump_blackbox("teleport_" + reason, {"stage": stage, "anchor": anchor.local_id})
                except Exception:
                    pass
            if map_open_here and stage not in ("wait_landing", "wait_dialog", "click_confirm") and reason not in ("card_mismatch", "unlocked", "button_tracking_only"):
                try:
                    self._ensure_main_hud(region, max_esc=2, known_open=True)
                except Exception:
                    pass
            self._emit("teleport_failed", stage=stage, reason=reason, beacon=anchor.name, region=region)
            return TeleportOutcome(False, reason, stage)
        finally:
            if aborted or self.backend.keyguard.empty is False:
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass


