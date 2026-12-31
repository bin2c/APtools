"""Strict map-tracking teleport path for bosses without a recorded preset route."""

from __future__ import annotations

import math
import re
from typing import Any

from .contracts import map_transform
from .map_teleport import TeleportAborted, TeleportOutcome, _StageFail
from .interrupts import InterruptPriority
from ..perception.map_icon import marker_editor


def _compact(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _edit_distance_le1(a: str, b: str) -> bool:
    """Return True iff Levenshtein edit distance between a and b is <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    # Ensure a is the shorter string.
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    i = j = 0
    skipped = False
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


def _dedup_consecutive(text: str) -> str:
    if not text:
        return ""
    out = [text[0]]
    for ch in text[1:]:
        if ch != out[-1]:
            out.append(ch)
    return "".join(out)


def _is_subsequence(short: str, long: str) -> bool:
    it = iter(long)
    return all(ch in it for ch in short)


def _is_full_name(compact: str, name: str) -> bool:
    target = _compact(name)
    if not target or not compact:
        return False
    if compact == target:
        return True
    # OCR may merge a level label with the exact name (case-insensitive).
    if re.fullmatch(r"(?:lv\.?\d+|等级\d+)?%s" % re.escape(target), compact, flags=re.IGNORECASE):
        return True
    has_level_prefix = bool(re.match(r"^(?:lv|l|v|等级)[\.,，、:：\s]*\d+", compact, flags=re.IGNORECASE))
    # Allow decorative punctuation/OCR noise around CJK Boss names on the big map.
    obs_cjk = re.sub(r"[^\u4e00-\u9fff]", "", compact)
    tgt_cjk = re.sub(r"[^\u4e00-\u9fff]", "", target)
    if not obs_cjk or not tgt_cjk:
        return False
    if obs_cjk == tgt_cjk or (len(tgt_cjk) >= 2 and tgt_cjk in obs_cjk):
        return True
    if len(tgt_cjk) >= 3 and len(obs_cjk) == len(tgt_cjk):
        # Allow 1-char substitution for 3+ char names (e.g. "森彩灵碟" -> "森彩灵蝶").
        if sum(1 for a, b in zip(obs_cjk, tgt_cjk) if a != b) <= 1:
            return True
        # Handle stylized repeated-char names where both repeated glyphs garble identically
        # (e.g. "0品品萤" -> "晶晶萤", "田田云" -> "雷雷云").
        if len(tgt_cjk) == 3:
            if tgt_cjk[0] == tgt_cjk[1] and obs_cjk[0] == obs_cjk[1] and obs_cjk[2] == tgt_cjk[2]:
                return True
            if tgt_cjk[1] == tgt_cjk[2] and obs_cjk[1] == obs_cjk[2] and obs_cjk[0] == tgt_cjk[0]:
                return True
    # Handle OCR collapsing/dropping 1 char on Boss map labels carrying a level prefix
    # (e.g. "Lv.36雷云" or "Lv.36雷雷" for "雷雷云", "Lv.38菇噜" for "菇噜噜").
    if has_level_prefix and len(tgt_cjk) >= 3 and len(obs_cjk) == len(tgt_cjk) - 1:
        tgt_dedup = _dedup_consecutive(tgt_cjk)
        if len(tgt_dedup) < len(tgt_cjk):
            if obs_cjk == tgt_dedup or _is_subsequence(obs_cjk, tgt_cjk):
                return True
    if len(tgt_cjk) >= 4 and abs(len(obs_cjk) - len(tgt_cjk)) == 1:
        # Only allow 1-char deletion/insertion for 4+ char names (e.g. "Lv、45怯“之翼" -> "怯影之翼").
        # Avoids 2-char noise like "岩卫" matching 3-char "火岩卫" and clicking ruins/domain icons.
        if _edit_distance_le1(obs_cjk, tgt_cjk):
            return True
    return False


def _find_name(controller, frame: Any, roi: tuple | list, name: str, scale: float):
    lines = controller._ocr_lines(frame, roi, scale)
    for line in lines:
        if _is_full_name(line["compact"], name):
            return line
    return None


def _find_name_with_samples(controller, frame: Any, roi: tuple | list, name: str, scale: float) -> tuple[dict | None, list[str]]:
    lines = controller._ocr_lines(frame, roi, scale)
    for line in lines:
        if _is_full_name(line["compact"], name):
            return line, []
    samples = [str(item.get("compact", "")) for item in lines if item.get("compact")][:12]
    return None, samples


_RATIO_RE = re.compile(r"([0Oo]|\d{1,2})\s*[/／|\\]\s*(\d{1,2})")
_LABEL_RATIO_RE = re.compile(r"([0Oo]|\d{1,2})\s*[/／|\\\-—–]\s*(\d{1,2})")
_REMAINING_LABEL_RE = re.compile(r"(?:本日)?剩余(?:挑战)?(?:次数)?|挑战次数")
_STANDALONE_RATIO_RE = re.compile(r"^\s*([0Oo]|\d{1,2})\s*[/／|\\]\s*(\d{1,2})\s*[?？]?\s*$")
_DAILY_RESET_COUNTDOWN_RE = re.compile(r"(?:距离)?刷新还有\s*(\d{1,2})\s*[:：]\s*(\d{2})\s*[:：]\s*(\d{2})")
_NON_BOSS_CARD_KEYWORDS = ("星脉节点", "简易节点", "传送点", "秘境", "委托", "汐变", "园影", "日渡塔", "标记点", "新建标记")


def parse_daily_reset_countdown(lines: list[dict[str, Any]]) -> bool:
    """Return True if a Boss card displays the daily-reset countdown ('距离刷新还有 H:MM:SS' >= 2 min),
    which Azur Promilia shows ONLY when all daily challenges (0/5) for that Boss are exhausted."""
    for line in lines:
        compact = _compact(line.get("compact") or line.get("text"))
        if not compact:
            continue
        m = _DAILY_RESET_COUNTDOWN_RE.search(compact)
        if not m:
            continue
        hours, mins, secs = int(m.group(1)), int(m.group(2)), int(m.group(3))
        total_sec = hours * 3600 + mins * 60 + secs
        if total_sec >= 120:
            return True
    return False


def is_confirmed_boss_card_fallback(controller, panel: Any, expected_name: str, header_lines: list[dict[str, Any]]) -> bool:
    """Accept an already-clicked Boss card whose stylized title OCR garbled (e.g. '雷雷云' -> '田田·厶')
    ONLY when header has no non-Boss/other-Boss identity AND card shows daily reset countdown or X/5 count."""
    if panel is None:
        return False
    other_bosses: set[str] = set()
    catalog = getattr(controller, "catalog", None)
    if catalog is not None and isinstance(getattr(catalog, "boss_avatars", None), dict):
        for bucket in catalog.boss_avatars.values():
            for name in bucket.keys():
                cname = _compact(name)
                if cname and not _is_full_name(cname, expected_name):
                    other_bosses.add(cname)

    def _has_conflict(lines: list[dict[str, Any]]) -> bool:
        for line in lines:
            compact = _compact(line.get("compact") or line.get("text"))
            if not compact:
                continue
            if any(kw in compact for kw in _NON_BOSS_CARD_KEYWORDS):
                return True
            if any(_is_full_name(compact, ob) for ob in other_bosses):
                return True
        return False

    if _has_conflict(header_lines):
        return False
    if parse_daily_reset_countdown(header_lines):
        return True
    # Check upper header zone for daily reset countdown if header_lines was tightly cropped.
    try:
        upper = controller._ocr_lines(panel, [0.70, 0.02, 0.995, 0.28], float(controller.tp.get("track_ocr_scale", 1.5)))
    except Exception:
        upper = []
    if _has_conflict(upper):
        return False
    if parse_daily_reset_countdown(upper):
        return True
    rem, limit = read_daily_remaining(controller, panel)
    return rem is not None and limit is not None and 1 <= int(limit) <= 10


def _to_count_int(token: str) -> int:
    return 0 if token in ("O", "o") else int(token)


def parse_daily_remaining(lines: list[dict[str, Any]]) -> tuple[int, int] | None:
    """Parse (remaining, limit) from OCR lines on the Boss teleport card panel."""
    label_ys: list[float] = []
    for line in lines:
        compact = _compact(line.get("compact") or line.get("text"))
        if not compact:
            continue
        if _REMAINING_LABEL_RE.search(compact):
            match = _LABEL_RATIO_RE.search(compact)
            if match:
                rem, limit = _to_count_int(match.group(1)), int(match.group(2))
                if 1 <= limit <= 20 and 0 <= rem <= limit:
                    return rem, limit
            if "y" in line:
                try:
                    label_ys.append(float(line["y"]))
                except (TypeError, ValueError):
                    pass
    if label_ys:
        for line in lines:
            compact = _compact(line.get("compact") or line.get("text"))
            match = _LABEL_RATIO_RE.search(compact)
            if not match:
                continue
            try:
                ly = float(line.get("y", -999.0))
            except (TypeError, ValueError):
                continue
            if any(abs(ly - ref_y) <= 0.055 for ref_y in label_ys):
                rem, limit = _to_count_int(match.group(1)), int(match.group(2))
                if 1 <= limit <= 20 and 0 <= rem <= limit:
                    return rem, limit
    # Fallback when label OCR is dropped: only accept clean standalone ratios like "3/5" / "0/5?".
    for line in lines:
        compact = _compact(line.get("compact") or line.get("text"))
        match = _STANDALONE_RATIO_RE.match(compact)
        if match:
            rem, limit = _to_count_int(match.group(1)), int(match.group(2))
            if 1 <= limit <= 20 and 0 <= rem <= limit:
                return rem, limit
    # Daily reset countdown ('距离刷新还有 2:10:20') only appears when Boss challenges are 0/5.
    if parse_daily_reset_countdown(lines):
        return 0, 5
    return None


def read_daily_remaining(controller, panel: Any) -> tuple[int | None, int | None]:
    """Read '本日剩余挑战次数 X/Y' from an open Boss card panel without extra clicks."""
    roi = controller.tp.get("daily_count_roi", [0.73, 0.36, 0.995, 0.56])
    scale = float(controller.tp.get("track_ocr_scale", 1.5))
    try:
        lines = controller._ocr_lines(panel, roi, scale)
    except Exception:
        return None, None
    parsed = parse_daily_remaining(lines)
    if parsed is not None:
        return parsed[0], parsed[1]
    # Tight fallback crop around the right-edge "X/5" ratio beside the "?" icon
    # (wide crops occasionally drop tiny 3-char numbers next to the dark icon).
    tight_roi = controller.tp.get("daily_count_number_roi", [0.87, 0.40, 0.985, 0.515])
    try:
        tight_lines = controller._ocr_lines(panel, tight_roi, 2.5)
    except Exception:
        tight_lines = []
    parsed = parse_daily_remaining(tight_lines)
    if parsed is not None:
        return parsed[0], parsed[1]
    # Wider right-card fallback for Mythical Bosses or cards with taller/shorter descriptions.
    wide_card_roi = controller.tp.get("daily_count_wide_roi", [0.70, 0.24, 0.995, 0.72])
    try:
        try:
            wide_lines = controller._ocr_lines(panel, wide_card_roi, scale, fallback=False)
        except TypeError:
            wide_lines = controller._ocr_lines(panel, wide_card_roi, scale)
    except Exception:
        wide_lines = []
    parsed = parse_daily_remaining(wide_lines)
    if parsed is not None:
        return parsed[0], parsed[1]
    # Header countdown check ('距离刷新还有 H:MM:SS' sits right below the Boss title at y=0.05..0.24 when 0/5).
    try:
        header_lines = controller._ocr_lines(panel, [0.70, 0.02, 0.995, 0.28], scale)
    except Exception:
        header_lines = []
    if parse_daily_reset_countdown(header_lines):
        return 0, 5
    return None, None


def _find_boss_anchor(controller, region: str | None, boss_name: str):
    """Locate a Boss's own map avatar anchor dynamically through AnchorCatalog.

    Automatically works for every current and future Boss registered in `boss_presets/`
    or `teleports.json` (both direct-teleport Bosses and nearby-beacon Bosses).
    """
    catalog = getattr(controller, "catalog", None)
    clean = _compact(boss_name)
    if not clean:
        return None
    if catalog is not None and hasattr(catalog, "find_boss_avatar"):
        found = catalog.find_boss_avatar(boss_name, region=region)
        if found is not None:
            return found
    by_region = getattr(catalog, "by_region", None)
    if isinstance(by_region, dict):
        regions = [region] if region and region in by_region else list(by_region.keys())
        for rg in regions:
            for anchor in by_region.get(rg, {}).values():
                aname = _compact(getattr(anchor, "name", ""))
                if aname and (aname == clean or clean in aname):
                    return anchor
    # Fallback when controller uses a lightweight mock catalog without boss_avatars.
    try:
        from .anchor_catalog import default_anchor_catalog
        found = default_anchor_catalog().find_boss_avatar(boss_name, region=region)
        if found is not None:
            return found
    except Exception:
        pass
    return None


def probe_boss_daily_remaining(
    controller, boss_name: str, *, region_hint: str | None = None, previous_remaining: int | None = None,
    keep_map_open: bool = False, open_frame: Any = None,
) -> tuple[int | None, int | None]:
    """Read the verified Boss card and give unchanged post-fight counts one fresh frame."""
    clean = _compact(boss_name)
    if not clean:
        return None, None
    map_open_here = False
    card_clicked = False
    try:
        controller._check_abort()
        if open_frame is not None:
            frame, region = open_frame, region_hint
        else:
            frame = controller._fresh_frame(controller._interval("map_open_timeout_sec", 6.0))
            if frame is None:
                controller._emit("daily_probe", boss=boss_name, status="no_frame")
                return None, None
            frame, _state, region = _open_map_any(controller, frame, region_hint)
        map_open_here = True
        boss_scale = float(controller.tp.get("boss_ocr_scale", 1.35))
        # Center-first scan: right after killing the Boss, player stands on top of its icon,
        # so the center crop is much sharper for OCR at 2K/4K than scanning the entire screen.
        center_roi = controller.tp.get("daily_probe_center_roi", [0.30, 0.25, 0.70, 0.75])
        line, center_samples = _find_name_with_samples(controller, frame, center_roi, clean, boss_scale)
        scan_used = "center"
        wide_samples: list[str] = []
        if line is None:
            scan_roi = controller.tp.get("scan_area", [0.06, 0.06, 0.92, 0.90])
            line, wide_samples = _find_name_with_samples(controller, frame, scan_roi, clean, boss_scale)
            scan_used = "wide"
        panel = None
        if line is None:
            anchor = _find_boss_anchor(controller, region, clean)
            if (
                anchor is not None
                and hasattr(controller, "_bring_clickable")
                and hasattr(controller, "_select_target_panel")
            ):
                try:
                    rg = region or anchor.region
                    frame, viewport, (ax, ay) = controller._bring_clickable(frame, rg, anchor)
                    # After dragging the Boss avatar into view, check local OCR around (ax, ay) first
                    # so nearby-beacon Bosses whose preset endpoint is 10-50px from icon center still click dead-center.
                    local_roi = [
                        max(0.05, ax - 0.18),
                        max(0.05, ay - 0.16),
                        min(0.95, ax + 0.18),
                        min(0.92, ay + 0.18),
                    ]
                    line, _ = _find_name_with_samples(controller, frame, local_roi, clean, boss_scale)
                    if line is None:
                        controller._emit("daily_probe", boss=boss_name, region=rg, status="click_anchor",
                                         anchor=anchor.name, x=round(ax, 4), y=round(ay, 4))
                        panel = controller._select_target_panel(anchor, rg, viewport, frame=frame, retry_overlap=True)
                        card_clicked = True
                except Exception:
                    panel = None
            if panel is None and line is None:
                controller._emit("daily_probe", boss=boss_name, region=region, status="name_not_found",
                                 centerSamples=center_samples, wideSamples=wide_samples)
                return None, None
        if panel is None and line is not None:
            offset = float(controller.tp.get("boss_icon_offset_y", 0.024))
            click_x, click_y = line["x"], max(0.04, line["y"] - offset)
            anchor = _find_boss_anchor(controller, region, clean)
            try:
                click_x, click_y = controller._verified_icon(frame, click_x, click_y, boss=True, expected_name=clean)
            except _StageFail as exc:
                if (
                    exc.reason == "icon_not_confirmed"
                    and anchor is not None
                    and getattr(anchor, "category", "") == "mythical_boss"
                ):
                    click_x, click_y = _confirm_named_label_two_frame(
                        controller, frame, line, clean, offset, boss_scale
                    )
                else:
                    raise
            controller._emit("daily_probe", boss=boss_name, region=region, status="click_icon",
                             scan=scan_used, matched=line.get("compact", ""), x=round(click_x, 4), y=round(click_y, 4))
            controller.backend.click_normalized(click_x, click_y, button="left", hold=float(controller.tp.get("click_hold_sec", 0.045)))
            card_clicked = True
            controller._sleep_checked(float(controller.tp.get("select_wait_sec", 0.45)))
            panel = controller._wait_nonloading(controller._interval("panel_timeout_sec", 1.5))
            if panel is None:
                controller._emit("daily_probe", boss=boss_name, region=region, status="panel_timeout")
                return None, None
            if marker_editor(getattr(panel, "image", None)):
                raise _StageFail("marker_editor")
            header_roi = controller.tp.get("target_header_roi", [0.74, 0.0, 1.0, 0.13])
            title, header_samples = _find_name_with_samples(controller, panel, header_roi, clean, float(controller.tp.get("track_ocr_scale", 1.5)))
            if title is None:
                title, wide_header = _find_name_with_samples(controller, panel, [0.68, 0.0, 1.0, 0.35], clean, float(controller.tp.get("track_ocr_scale", 1.5)))
                header_samples = header_samples or wide_header
            if title is None:
                sample_dicts = [{"compact": s, "text": s} for s in header_samples]
                if not is_confirmed_boss_card_fallback(controller, panel, clean, sample_dicts):
                    controller._emit("daily_probe", boss=boss_name, region=region, status="card_mismatch",
                                     headerSamples=header_samples)
                    return None, None
        rem, limit = read_daily_remaining(controller, panel)
        if rem is None:
            # Retry with a slightly wider card ROI in case aspect ratio shifts the row.
            wide_roi = [0.68, 0.30, 1.0, 0.65]
            wide_lines = controller._ocr_lines(panel, wide_roi, float(controller.tp.get("track_ocr_scale", 1.5)))
            parsed = parse_daily_remaining(wide_lines)
            if parsed is not None:
                rem, limit = parsed[0], parsed[1]
            else:
                card_samples = [str(item.get("compact", "")) for item in wide_lines if item.get("compact")][:12]
                controller._emit("daily_probe", boss=boss_name, region=region, status="count_not_found",
                                 cardSamples=card_samples)
                return None, None
        if previous_remaining is not None and rem == previous_remaining:
            controller._sleep_checked(0.6)
            refreshed = controller._wait_nonloading(controller._interval("panel_timeout_sec", 1.5))
            if refreshed is not None:
                title, _ = _find_name_with_samples(
                    controller, refreshed, [0.68, 0.0, 1.0, 0.35], clean,
                    float(controller.tp.get("track_ocr_scale", 1.5)),
                )
                if title is not None:
                    updated_rem, updated_limit = read_daily_remaining(controller, refreshed)
                    if updated_rem is not None and updated_limit == limit:
                        rem = updated_rem
        controller.last_remaining_challenges = rem
        controller.last_daily_limit = limit
        controller._emit("daily_challenges", boss=boss_name, region=region, remaining=rem, limit=limit)
        return rem, limit
    except Exception as exc:
        controller._emit("daily_probe", boss=boss_name, status="error", error=str(exc))
        return None, None
    finally:
        if map_open_here and (card_clicked or not keep_map_open):
            _close_visible_map(controller, region_hint, steps=1 if keep_map_open else 2)


def _close_visible_map(controller, region_hint, *, steps=2):
    """A card may need its own ESC. Check the current frame before each key."""
    try:
        for _ in range(steps):
            frame = controller._fresh_frame(0.5)
            if frame is None or controller._detect_ui(frame, region_hint or "xysg") not in ("open_region", "open_other"):
                return
            controller._mark_baseline()
            controller.backend.tap_key("ESC", hold=float(controller.tp.get("map_key_hold_sec", 0.06)))
            controller._sleep_checked(0.35)
    except Exception as exc:
        controller._emit("dismiss_skipped", reason=str(exc))


def _open_map_any(controller, frame: Any, region_hint: str | None):
    """Return (frame, state, detected_region); never presses M when a map is already open."""
    regions = [region_hint] if region_hint else ["xysg", "fls", "xll"]
    state = controller._detect_ui(frame, region_hint or "xysg")
    if state == "loading":
        frame = controller._wait_nonloading(controller._interval("loading_timeout_sec", 18.0)) or frame
        state = controller._detect_ui(frame, region_hint or "xysg")
    def open_region_for(candidate: Any) -> tuple[str, str | None]:
        if region_hint:
            st = controller._detect_ui(candidate, region_hint)
            return st, region_hint if st == "open_region" else None
        for rg in regions:
            st = controller._detect_ui(candidate, rg)
            if st == "open_region":
                return st, rg
        # If every known region says open_other, report that rather than pressing M to close it.
        first = controller._detect_ui(candidate, regions[0])
        return first, None
    state, detected = open_region_for(frame)
    # Map is already open on a DIFFERENT region (e.g. xysg -> fls): switch via world map, NEVER press M!
    if state == "open_other" and region_hint and hasattr(controller, "_switch_region_via_world_map"):
        switched = controller._switch_region_via_world_map(frame, region_hint)
        if switched is not None:
            return switched, "open_region", region_hint
        raise _StageFail("region_mismatch")
    if state != "open_region":
        controller._mark_baseline()
        controller.backend.tap_key(str(controller.tp.get("map_key", "M")), hold=float(controller.tp.get("map_key_hold_sec", 0.06)))
        controller._sleep_checked(float(controller.tp.get("map_open_delay_sec", 1.1)))
        deadline = controller.clock() + float(controller.tp.get("map_open_timeout_sec", 6.0))
        opened = False
        while controller.clock() < deadline:
            candidate = controller._wait_nonloading(max(0.05, deadline - controller.clock()))
            if candidate is None:
                break
            state, detected = open_region_for(candidate)
            if state == "open_region":
                frame, opened = candidate, True
                break
            if state == "open_other" and region_hint and hasattr(controller, "_switch_region_via_world_map"):
                switched = controller._switch_region_via_world_map(candidate, region_hint)
                if switched is not None:
                    frame, detected, opened = switched, region_hint, True
                    break
        if not opened:
            raise _StageFail("region_mismatch" if state == "open_other" else "map_open_timeout")
    return frame, "open_region", detected or region_hint or "xysg"


def _wait_main_stable(controller, timeout: float, region: str = "xysg") -> bool:
    """Require two new, time-increasing, confirmed gameplay frames after transport/tracking."""
    deadline = controller.clock() + max(0.1, float(timeout))
    seen: list[tuple[int, float]] = []
    while controller.clock() < deadline:
        frame = controller._next_fresh(deadline)
        if frame is None:
            break
        if controller._is_main_gameplay_hud(frame, region) is not True:
            seen.clear()
            continue
        ts = float(getattr(frame, "ts", controller.clock()))
        if seen and int(frame.seq) <= seen[-1][0]:
            continue
        if seen and ts <= seen[-1][1]:
            continue
        seen.append((int(frame.seq), ts))
        if len(seen) >= 2:
            return True
    return False


def _confirm_named_label_two_frame(
    controller,
    frame: Any,
    line: dict[str, Any],
    clean: str,
    offset: float,
    scale: float,
) -> tuple[float, float]:
    """Confirm an already-OCR'd mythical boss label across two distinct fresh frames."""
    if frame is None or marker_editor(getattr(frame, "image", None)):
        raise _StageFail("marker_editor" if frame is not None else "icon_not_confirmed")
    h, w = frame.image.shape[:2]
    lx, ly = float(line["x"]), float(line["y"])
    roi = (
        max(0.04, lx - 0.12),
        max(0.06, ly - 0.08),
        min(0.94, lx + 0.12),
        min(0.90, ly + 0.08),
    )
    controller._sleep_checked(0.075)
    controller._mark_baseline()
    fresh = controller._wait_nonloading(controller._interval("map_frame_timeout_sec", 2.5))
    if (
        fresh is None
        or fresh.seq <= frame.seq
        or not fresh.ts > frame.ts
        or fresh.image.shape != frame.image.shape
        or not 0 <= controller.clock() - fresh.ts <= 0.35
    ):
        raise _StageFail("icon_not_confirmed")
    if marker_editor(fresh.image):
        raise _StageFail("marker_editor")
    second = _find_name(controller, fresh, roi, clean, scale)
    if second is None:
        raise _StageFail("icon_not_confirmed")
    if math.hypot((float(second["x"]) - lx) * w, (float(second["y"]) - ly) * h) > max(6.0, h * 0.015):
        raise _StageFail("icon_not_confirmed")
    return float(second["x"]), max(0.04, float(second["y"]) - offset)


def track_and_teleport_named(
    controller,
    boss_name: str,
    *,
    region_hint: str | None = None,
    skip_if_zero: bool = True,
) -> TeleportOutcome:
    stage = "release_input"
    map_open_here = False
    aborted = False
    clean = _compact(boss_name)
    controller.last_remaining_challenges = None
    controller.last_daily_limit = None
    if not clean:
        return TeleportOutcome(False, "invalid_target", stage)
    try:
        controller._check_abort()
        try:
            controller.backend.keyguard.release_all()
        except Exception:
            controller.backend.emergency_stop()
        controller._emit("track_teleport", stage="release_input", boss=boss_name)
        stage = "inspect_ui"
        frame = controller._fresh_frame(controller._interval("map_open_timeout_sec", 6.0))
        if frame is None:
            raise _StageFail("map_open_timeout")
        stage = "open_map"
        frame, _state, region = _open_map_any(controller, frame, region_hint)
        map_open_here = True
        controller._emit("track_map_open", region=region, boss=boss_name, already_open=True)
        stage = "find_boss"
        scan_roi = controller.tp.get("scan_area", [0.06, 0.06, 0.92, 0.90])
        boss_scale = float(controller.tp.get("boss_ocr_scale", 1.35))
        offset = float(controller.tp.get("boss_icon_offset_y", 0.024))
        anchor = _find_boss_anchor(controller, region, clean)
        is_mythical = bool(anchor is not None and getattr(anchor, "category", "") == "mythical_boss")
        viewport = None
        anchor_xy = None
        line = _find_name(controller, frame, scan_roi, clean, boss_scale)
        if line is None and anchor is not None and hasattr(controller, "_bring_clickable"):
            rg = region or anchor.region
            frame, viewport, anchor_xy = controller._bring_clickable(frame, rg, anchor)
            line = _find_name(controller, frame, scan_roi, clean, boss_scale)
        stage = "select_boss"
        if line is not None:
            click_x, click_y = line["x"], max(0.04, line["y"] - offset)
            try:
                click_x, click_y = controller._verified_icon(frame, click_x, click_y, boss=True, expected_name=clean)
            except _StageFail as exc:
                if exc.reason == "icon_not_confirmed" and is_mythical:
                    click_x, click_y = _confirm_named_label_two_frame(
                        controller, frame, line, clean, offset, boss_scale
                    )
                else:
                    raise
        elif is_mythical and viewport is not None and anchor_xy is not None and hasattr(controller, "_verified_mythical_icon"):
            rg = region or anchor.region
            icon_canvas = map_transform(rg).world_to_canvas(*anchor.icon_xy)
            click_x, click_y = controller._verified_mythical_icon(
                frame, rg, anchor, viewport, icon_canvas, anchor_xy[0], anchor_xy[1]
            )
        else:
            raise _StageFail("beacon_missing")
        controller._emit("track_select", boss=boss_name, region=region, x=round(click_x, 4), y=round(click_y, 4))
        controller._mark_baseline()
        controller.backend.click_normalized(click_x, click_y, button="left", hold=float(controller.tp.get("click_hold_sec", 0.045)))
        controller._sleep_checked(float(controller.tp.get("select_wait_sec", 0.75)))
        stage = "verify_card"
        panel = controller._wait_nonloading(controller._interval("panel_timeout_sec", 1.5))
        if panel is None:
            raise _StageFail("panel_timeout")
        if marker_editor(getattr(panel, "image", None)):
            raise _StageFail("marker_editor")
        header_roi = controller.tp.get("target_header_roi", [0.74, 0.0, 1.0, 0.13])
        title = _find_name(controller, panel, header_roi, clean, float(controller.tp.get("track_ocr_scale", 1.5)))
        if title is None:
            title = _find_name(controller, panel, [0.68, 0.0, 1.0, 0.35], clean, float(controller.tp.get("track_ocr_scale", 1.5)))
        if title is None:
            raise _StageFail("card_mismatch")
        rem, limit = read_daily_remaining(controller, panel)
        controller.last_remaining_challenges = rem
        controller.last_daily_limit = limit
        if rem is not None:
            controller._emit("daily_challenges", boss=boss_name, region=region, remaining=rem, limit=limit)
            if skip_if_zero and rem == 0:
                controller._emit("daily_limit_reached", boss=boss_name, region=region, remaining=0, limit=limit)
                map_open_here = False
                _close_visible_map(controller, region_hint)
                return TeleportOutcome(True, "daily_limit_reached", "daily_limit", detail=boss_name)
        button_roi = controller.tp.get("track_button_roi", [0.755, 0.895, 0.985, 0.955])
        lines = controller._ocr_lines(panel, button_roi, float(controller.tp.get("track_ocr_scale", 1.5)))
        buttons = {item["compact"]: item for item in lines}
        if any("未解锁" in key or "尚未解锁" in key for key in buttons):
            raise _StageFail("unlocked")
        if "取消追踪" in buttons or "停止追踪" in buttons:
            controller._emit("track_already", boss=boss_name, region=region, nextStep="保留已有追踪并开始确认目标")
            map_open_here = False
            _close_visible_map(controller, region_hint)
            if not _wait_main_stable(controller, float(controller.tp.get("loading_timeout_sec", 18.0)), region or "xysg"):
                raise _StageFail("landing_unconfirmed")
            return TeleportOutcome(True, "already_tracked", "tracked", detail=boss_name)
        transport_line = buttons.get("传送") or buttons.get("传送至附近") or buttons.get("立即传送")
        track_line = buttons.get("追踪")
        if transport_line is None and track_line is None:
            raise _StageFail("button_not_confirmed")
        chosen = transport_line or track_line
        mode = "transport" if transport_line is not None else "track"
        stage = "click_transport" if mode == "transport" else "click_track"
        controller._mark_baseline()
        controller._emit(stage, boss=boss_name, region=region, x=round(chosen["x"], 4), y=round(chosen["y"], 4))
        controller.backend.click_normalized(chosen["x"], chosen["y"], button="left",
                                            hold=float(controller.tp.get("confirm_hold_sec", 0.055)))
        controller._sleep_checked(float(controller.tp.get("confirm_click_wait_sec", 0.4)))
        stage = "wait_dialog"
        dialog = controller._wait_nonloading(controller._interval("dialog_timeout_sec", 1.5))
        if dialog is not None:
            dialog_roi = controller.tp.get("dialog_roi", [0.30, 0.35, 0.72, 0.75])
            hit = None
            for item in controller._ocr_lines(dialog, dialog_roi, float(controller.tp.get("dialog_ocr_scale", 1.4))):
                if any(k in item["compact"] for k in ("是否传送", "目标附近", "传送至", "是否追踪")):
                    hit = item
                    break
            if hit is not None:
                confirm = None
                confirm_roi = controller.tp.get("confirm_roi", [0.48, 0.56, 0.68, 0.72])
                for item in controller._ocr_lines(dialog, confirm_roi, float(controller.tp.get("dialog_ocr_scale", 1.4))):
                    if item["compact"] in ("确认", "确定", "确认传送", "传送"):
                        confirm = item
                        break
                if confirm is None:
                    raise _StageFail("dialog_confirm_not_found")
                stage = "click_confirm"
                controller._mark_baseline()
                controller._emit("confirm_click", boss=boss_name, region=region, x=round(confirm["x"], 4), y=round(confirm["y"], 4))
                controller.backend.click_normalized(confirm["x"], confirm["y"], button="left",
                                                    hold=float(controller.tp.get("confirm_hold_sec", 0.055)))
                controller._sleep_checked(float(controller.tp.get("confirm_click_wait_sec", 0.4)))
        stage = "wait_loading"
        controller._mark_baseline()
        if not _wait_main_stable(controller, float(controller.tp.get("loading_timeout_sec", 18.0)), region or "xysg"):
            raise _StageFail("loading_timeout")
        map_open_here = False
        controller._emit("track_ready", boss=boss_name, region=region, mode=mode, nextStep="确认距离标记或目标身份")
        return TeleportOutcome(True, "ok", "tracked" if mode == "track" else "tracked_transport", detail=boss_name)
    except TeleportAborted as exc:
        aborted = True
        reason = "emergency_stop" if exc.priority >= InterruptPriority.EMERGENCY_STOP else f"interrupted:{exc.name}"
        controller._emit("teleport_failed", stage=stage, reason=reason, boss=boss_name)
        return TeleportOutcome(False, reason, stage)
    except _StageFail as exc:
        if map_open_here:
            _close_visible_map(controller, region_hint)
        controller._emit("teleport_failed", stage=stage, reason=exc.reason, boss=boss_name)
        return TeleportOutcome(False, exc.reason, stage)
    finally:
        if aborted or not controller.backend.keyguard.empty:
            try:
                controller.backend.emergency_stop()
            except Exception:
                pass
