#!/usr/bin/env python3
"""
APtools 奇波小屋助手自动化引擎（一键整理 / 一键放生独立执行）

坐标均由 2560×1440 实机录屏标定，按窗口客户区宽高归一化自适应任意 16:9 分辨率。
核心安全防线：
  1. 整理与放生完全分离；
  2. 一键放生强制在游戏筛选器中勾选「未锁定」，并在详情页二次校验锁定图标、特殊品种（闪光/异色/星彩）与六维评级；
  3. 任意一步检测到游戏离开前台或按下 F12 急停，立即中止并释放鼠标。
"""

from __future__ import annotations

import ctypes as ct
import json
import os
import re
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from resource_updater import (
    USER32,
    BoxOcrWorker,
    ContinuousWindowCapture,
    _Input,
    _InputUnion,
    _MouseInput,
    click_client,
    send_input,
    send_key,
    visible_client,
)

# ---------------------------------------------------------------------------
# Calibrated normalized coordinates (from 2560x1440 live recording)
# ---------------------------------------------------------------------------
# Bottom toolbar
BTN_CLEAR_FILTER = (0.044, 0.931)
BTN_FILTER = (0.276, 0.931)
BTN_RELEASE_BAR = (0.438, 0.931)
BTN_ORGANIZE_BAR = (0.531, 0.931)

# Right-side Filter Panel (before scrolling)
FILTER_CUR_CABIN = (0.724, 0.174)
FILTER_ALL_CABINS = (0.863, 0.174)
FILTER_CROWN_POS: dict[str, tuple[float, float]] = {
    "无冠": (0.703, 0.274),
    "铜冠": (0.793, 0.274),
    "银冠": (0.883, 0.274),
    "金冠": (0.703, 0.331),
    "彩冠": (0.793, 0.331),
}
FILTER_SCROLL_POS = (0.790, 0.550)
# Right-side Filter Panel (after scrolling down to bottom)
FILTER_VARIANT_POS: dict[str, tuple[float, float]] = {
    "异色": (0.692, 0.635),
    "星彩": (0.761, 0.635),
    "闪光": (0.863, 0.635),
}
FILTER_LOCKED = (0.724, 0.835)
FILTER_UNLOCKED = (0.863, 0.835)
FILTER_RESET = (0.770, 0.908)
FILTER_CONFIRM = (0.859, 0.908)

# 6 x 5 Kibo Grid centers
GRID_COLS = (0.088, 0.172, 0.256, 0.340, 0.424, 0.508)
GRID_ROWS = (0.140, 0.294, 0.448, 0.602, 0.756)
GRID_SCROLL_POS = (0.300, 0.500)

# Bottom Drag-Dock (appears while long-pressing & dragging a Kibo; 10 visible slots per page, up to 80 cabins)
MAX_CABIN_COUNT = 80
DOCK_RELEASE_POS = (0.050, 0.930)
DOCK_NEXT_ARROW = (0.962, 0.930)
DOCK_ROI_BAR = (0.10, 0.89, 0.91, 0.98)
DOCK_CABIN_POS: dict[int, tuple[float, float]] = {
    1: (0.132, 0.930),
    2: (0.214, 0.930),
    3: (0.297, 0.930),
    4: (0.380, 0.930),
    5: (0.462, 0.930),
    6: (0.545, 0.930),
    7: (0.628, 0.930),
    8: (0.710, 0.930),
    9: (0.793, 0.930),
    10: (0.876, 0.930),
}

# Right-side Detail Panel ROIs
ROI_TITLE = (0.042, 0.022, 0.135, 0.068)
ROI_DETAIL_NAME = (0.655, 0.135, 0.795, 0.175)
ROI_SHINY_STAR = (0.784, 0.106, 0.799, 0.129)
ROI_VARIANT_ICON_2 = (0.803, 0.106, 0.821, 0.129)
ROI_LOCK_ICON = (0.806, 0.142, 0.824, 0.168)
ROI_RADAR_FULL = (0.590, 0.235, 0.795, 0.545)
STAT_BADGE_BOXES: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    ("hp", (0.686, 0.266, 0.704, 0.296)),
    ("atk", (0.744, 0.344, 0.762, 0.374)),
    ("def", (0.731, 0.456, 0.749, 0.486)),
    ("spd", (0.663, 0.503, 0.681, 0.533)),
    ("crit", (0.600, 0.427, 0.618, 0.457)),
    ("matk", (0.616, 0.324, 0.634, 0.354)),
)

RANK_ORDER = {"F": 0, "E": 1, "D": 2, "C": 3, "B": 4, "A": 5, "S": 6, "SS": 7, "SSS": 8}

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_WHEEL = 0x0800


def _write_log(msg: str) -> None:
    try:
        base = Path(os.environ.get("APPDATA") or Path.home()) / "com.aptools.desktop"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "kibo_ranch.log").open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _crop(frame: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = box
    return frame[max(0, int(h * y1)) : min(h, int(h * y2)), max(0, int(w * x1)) : min(w, int(w * x2))]


def _scroll_at(rect: tuple[int, int, int, int], rx: float, ry: float, clicks: int) -> None:
    left, top, width, height = rect
    sx = round(left + rx * width)
    sy = round(top + ry * height)
    USER32.SetCursorPos(sx, sy)
    time.sleep(0.05)
    delta = int(clicks * 120)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, ct.c_uint32(delta).value, MOUSEEVENTF_WHEEL, 0, 0))))
    time.sleep(0.08)


def _drag_kibo(
    rect: tuple[int, int, int, int],
    src_rx: float,
    src_ry: float,
    dst_rx: float,
    dst_ry: float,
    stop_event: threading.Event,
    hold_before: float = 0.55,
    steps: int = 16,
) -> bool:
    """Long-press a Kibo in the grid so the bottom dock appears, then smoothly drag & drop it."""
    left, top, width, height = rect
    x1, y1 = round(left + src_rx * width), round(top + src_ry * height)
    x2, y2 = round(left + dst_rx * width), round(top + dst_ry * height)

    USER32.SetCursorPos(x1, y1)
    time.sleep(0.06)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0))))
    try:
        # Hold until bottom cabin/release dock slides up
        t_end = time.monotonic() + hold_before
        while time.monotonic() < t_end:
            if stop_event.is_set():
                return False
            time.sleep(0.04)

        for i in range(1, steps + 1):
            if stop_event.is_set():
                return False
            frac = i / steps
            cx = round(x1 + (x2 - x1) * frac)
            cy = round(y1 + (y2 - y1) * frac)
            USER32.SetCursorPos(cx, cy)
            time.sleep(0.018)

        time.sleep(0.14)
        return True
    finally:
        send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0))))
        time.sleep(0.12)


def _drag_kibo_to_cabin(
    rect: tuple[int, int, int, int],
    src_rx: float,
    src_ry: float,
    target_cabin: int,
    cap: ContinuousWindowCapture,
    stop_event: threading.Event,
    hold_before: float = 0.55,
) -> tuple[bool, int]:
    """Long-press a Kibo, page the bottom dock if target_cabin > 10, and drop into the target slot.
    Returns (success, dock_slot_index_1_to_10).
    """
    page_idx = (target_cabin - 1) // 10
    slot_idx = ((target_cabin - 1) % 10) + 1
    dst_rx, dst_ry = DOCK_CABIN_POS[slot_idx]

    left, top, width, height = rect
    x1, y1 = round(left + src_rx * width), round(top + src_ry * height)
    x2, y2 = round(left + dst_rx * width), round(top + dst_ry * height)

    USER32.SetCursorPos(x1, y1)
    time.sleep(0.06)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0))))
    try:
        t_end = time.monotonic() + hold_before
        while time.monotonic() < t_end:
            if stop_event.is_set():
                return False, slot_idx
            time.sleep(0.04)

        if page_idx > 0:
            # Move cursor onto the dock's right '>' arrow to advance dock pages (10 cabins per page)
            ax = round(left + DOCK_NEXT_ARROW[0] * width)
            ay = round(top + DOCK_NEXT_ARROW[1] * height)
            for p in range(page_idx):
                if stop_event.is_set():
                    return False, slot_idx
                before = cap.wait_frame(timeout=0.8)
                before_bar = _crop(before, DOCK_ROI_BAR) if before is not None else None
                USER32.SetCursorPos(ax, ay)
                time.sleep(0.55)
                # Also try wheel scroll over dock if hover alone did not shift the dock bar
                after = cap.wait_frame(timeout=0.8)
                after_bar = _crop(after, DOCK_ROI_BAR) if after is not None else None
                changed = (
                    before_bar is not None
                    and after_bar is not None
                    and before_bar.shape == after_bar.shape
                    and float(np.abs(after_bar.astype(np.int16) - before_bar.astype(np.int16)).mean()) > 4.0
                )
                if not changed:
                    USER32.SetCursorPos(round(left + 0.50 * width), ay)
                    time.sleep(0.05)
                    delta = int(-8 * 120)
                    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, ct.c_uint32(delta).value, MOUSEEVENTF_WHEEL, 0, 0))))
                    time.sleep(0.45)
                    after2 = cap.wait_frame(timeout=0.8)
                    after2_bar = _crop(after2, DOCK_ROI_BAR) if after2 is not None else None
                    changed = (
                        before_bar is not None
                        and after2_bar is not None
                        and before_bar.shape == after2_bar.shape
                        and float(np.abs(after2_bar.astype(np.int16) - before_bar.astype(np.int16)).mean()) > 4.0
                    )
                if not changed:
                    raise RuntimeError(
                        f"未能翻页到第 {target_cabin} 号小屋（当前账号可能尚未开放这么多小屋）。"
                    )
                # Move cursor slightly off arrow between pages so hover re-triggers cleanly
                if p + 1 < page_idx:
                    USER32.SetCursorPos(round(left + 0.88 * width), ay)
                    time.sleep(0.18)

        cur_pt = (DOCK_NEXT_ARROW[0], DOCK_NEXT_ARROW[1]) if page_idx > 0 else (src_rx, src_ry)
        sx, sy = round(left + cur_pt[0] * width), round(top + cur_pt[1] * height)
        steps = 16
        for i in range(1, steps + 1):
            if stop_event.is_set():
                return False, slot_idx
            frac = i / steps
            cx = round(sx + (x2 - sx) * frac)
            cy = round(sy + (y2 - sy) * frac)
            USER32.SetCursorPos(cx, cy)
            time.sleep(0.018)

        time.sleep(0.14)
        return True, slot_idx
    finally:
        send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0))))
        time.sleep(0.12)


def is_slot_occupied(frame: np.ndarray, col_rx: float, row_ry: float) -> bool:
    """Check whether a Kibo grid slot contains a Kibo (non-empty pedestal has dark rating pill below it)."""
    h, w = frame.shape[:2]
    # Rating pill sits right below the sprite center (e.g. 'C 7101', 'S 19044')
    px1 = max(0, int(w * (col_rx - 0.028)))
    px2 = min(w, int(w * (col_rx + 0.028)))
    py1 = max(0, int(h * (row_ry + 0.036)))
    py2 = min(h, int(h * (row_ry + 0.062)))
    pill = frame[py1:py2, px1:px2]
    if pill.size == 0:
        return False
    gray = cv2.cvtColor(pill, cv2.COLOR_BGR2GRAY)
    # Occupied slots have a dark rounded pill (many pixels < 115); empty slots are pale green-beige (> 165)
    dark_ratio = float((gray < 115).mean())
    return dark_ratio >= 0.22


def is_cabin_full_on_dock(frame: np.ndarray, cabin_num: int) -> bool:
    """Detect the red '满' badge on the top-right of a cabin circle on the bottom dock."""
    pos = DOCK_CABIN_POS.get(cabin_num)
    if not pos:
        return False
    cx, cy = pos
    h, w = frame.shape[:2]
    roi = frame[
        max(0, int(h * (cy - 0.048))) : min(h, int(h * (cy - 0.010))),
        max(0, int(w * (cx + 0.005))) : min(w, int(w * (cx + 0.038))),
    ]
    if roi.size == 0:
        return False
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    red = ((hsv[:, :, 0] <= 18) | (hsv[:, :, 0] >= 162)) & (hsv[:, :, 1] >= 80) & (hsv[:, :, 2] >= 120)
    return float(red.mean()) >= 0.08


def inspect_detail_panel(frame: np.ndarray, ocr: BoxOcrWorker) -> dict:
    """Inspect the right-side detail panel for name, lock state, special variant, and max 6-stat rank."""
    # 1. Name & variant prefix
    name_crop = _crop(frame, ROI_DETAIL_NAME)
    raw_name = str(ocr.recognize(name_crop, scale=2.4).get("text", "")).strip()
    compact_name = re.sub(r"\s+", "", raw_name)

    # 2. Variant icons & name check (mutually exclusive 6 categories; '闪光' NEVER includes '闪光星彩')
    shiny_roi = _crop(frame, ROI_SHINY_STAR)
    shiny_hsv = cv2.cvtColor(shiny_roi, cv2.COLOR_BGR2HSV)
    shiny_gold = float(
        (
            (shiny_hsv[:, :, 0] >= 12)
            & (shiny_hsv[:, :, 0] <= 38)
            & (shiny_hsv[:, :, 1] >= 80)
            & (shiny_hsv[:, :, 2] >= 140)
        ).mean()
    )
    icon2_roi = _crop(frame, ROI_VARIANT_ICON_2)
    icon2_hsv = cv2.cvtColor(icon2_roi, cv2.COLOR_BGR2HSV)
    # Rainbow palette icon (星彩) has cyan/teal paint spot; alt-color bunny icon (异色) is solid lavender-purple
    cyan_spot = float(
        ((icon2_hsv[:, :, 0] >= 80) & (icon2_hsv[:, :, 0] <= 105) & (icon2_hsv[:, :, 1] >= 60)).mean()
    )
    purple_bunny = float(
        (
            (icon2_hsv[:, :, 0] >= 105)
            & (icon2_hsv[:, :, 0] <= 135)
            & (icon2_hsv[:, :, 1] >= 60)
            & (icon2_hsv[:, :, 2] >= 140)
        ).mean()
    )

    is_shiny = shiny_gold >= 0.15 or ("闪光" in compact_name)
    is_starcolor = ("星彩" in compact_name) or (cyan_spot >= 0.06)
    is_altcolor = ("异色" in compact_name) or (purple_bunny >= 0.22 and cyan_spot < 0.04)

    if is_shiny and is_starcolor:
        variant = "闪光星彩"
    elif is_shiny and is_altcolor:
        variant = "闪光异色"
    elif is_starcolor:
        variant = "星彩"
    elif is_altcolor:
        variant = "异色"
    elif is_shiny:
        variant = "闪光"
    else:
        variant = "普通"

    # 3. Lock icon check (gold lock = locked)
    lock_roi = _crop(frame, ROI_LOCK_ICON)
    lock_hsv = cv2.cvtColor(lock_roi, cv2.COLOR_BGR2HSV)
    lock_gold = float(
        (
            (lock_hsv[:, :, 0] >= 14)
            & (lock_hsv[:, :, 0] <= 38)
            & (lock_hsv[:, :, 1] >= 90)
            & (lock_hsv[:, :, 2] >= 150)
        ).mean()
    )
    is_locked = lock_gold >= 0.14

    # 4. Six-stat radar ranks (HSV gold = S + OCR fallback for A/B/C/D)
    max_rank = "D"
    has_gold_s = False
    for _stat_key, box in STAT_BADGE_BOXES:
        patch = _crop(frame, box)
        if patch.size == 0:
            continue
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        gold = float(
            (
                (hsv[:, :, 0] >= 12)
                & (hsv[:, :, 0] <= 36)
                & (hsv[:, :, 1] >= 110)
                & (hsv[:, :, 2] >= 140)
            ).mean()
        )
        if gold >= 0.055:
            has_gold_s = True
            max_rank = "S"
            break

    if not has_gold_s:
        radar_crop = _crop(frame, ROI_RADAR_FULL)
        radar_txt = str(ocr.recognize(radar_crop, scale=2.5).get("text", "")).upper()
        for tok in re.findall(r"(?:SSS|SS|[SABCDEF])(?=\s*\d)", radar_txt):
            if RANK_ORDER.get(tok, 0) > RANK_ORDER.get(max_rank, 0):
                max_rank = tok

    return {
        "name": compact_name or "未知奇波",
        "variant": variant,
        "is_locked": is_locked,
        "max_rank": max_rank,
    }


def _ensure_on_ranch_screen(
    hwnd: int,
    cap: ContinuousWindowCapture,
    ocr: BoxOcrWorker,
    stop_event: threading.Event,
) -> np.ndarray:
    frame = cap.wait_frame(timeout=3.0)
    if frame is None:
        raise RuntimeError("未能捕获游戏画面，请确认游戏窗口未最小化。")
    title = re.sub(r"\s+", "", str(ocr.recognize(_crop(frame, ROI_TITLE), scale=2.4).get("text", "")))
    if "奇波小屋" in title:
        return frame

    # Try pressing P from open world to enter 奇波小屋
    send_key("P")
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if stop_event.is_set():
            raise RuntimeError("已手动停止")
        time.sleep(0.5)
        frame = cap.wait_frame(timeout=1.5)
        if frame is None:
            continue
        title = re.sub(r"\s+", "", str(ocr.recognize(_crop(frame, ROI_TITLE), scale=2.4).get("text", "")))
        if "奇波小屋" in title:
            return frame
    raise RuntimeError("未检测到「奇波小屋」界面，请先在游戏中按 P 打开奇波小屋后重试。")


def _apply_filter(
    hwnd: int,
    rect: tuple[int, int, int, int],
    *,
    crowns: list[str] | None = None,
    variants: list[str] | None = None,
    only_unlocked: bool = False,
) -> None:
    def click(pt: tuple[float, float], wait_s: float = 0.28) -> None:
        if USER32.GetForegroundWindow() != hwnd:
            raise RuntimeError("游戏窗口已离开前台，任务已安全停止。")
        click_client(rect, pt[0] * rect[2], pt[1] * rect[3])
        time.sleep(wait_s)

    click(BTN_FILTER, 0.40)
    click(FILTER_RESET, 0.25)
    click(FILTER_ALL_CABINS, 0.25)

    if crowns:
        for c in crowns:
            pt = FILTER_CROWN_POS.get(c)
            if pt:
                click(pt, 0.18)

    if variants or only_unlocked:
        # Scroll right filter drawer down to expose 特殊奇波类型 & 锁定状态
        for _ in range(5):
            _scroll_at(rect, FILTER_SCROLL_POS[0], FILTER_SCROLL_POS[1], -3)
        time.sleep(0.25)

        if variants:
            # Game filter supports single-select on 特殊奇波类型; select first requested variant
            for v in variants:
                key = "异色" if "异色" in v else "星彩" if "星彩" in v else "闪光" if "闪光" in v else ""
                pt = FILTER_VARIANT_POS.get(key)
                if pt:
                    click(pt, 0.20)
                    break

        if only_unlocked:
            click(FILTER_UNLOCKED, 0.20)

    click(FILTER_CONFIRM, 0.65)


def run_kibo_ranch_task(
    *,
    mode: str,  # "sort" | "release"
    hwnd: int,
    config: dict,
    stop_event: threading.Event,
    emit_state: Callable[[str, int, int, str, bool], None],
) -> None:
    total_steps = 3
    mode_label = "一键整理" if mode == "sort" else "一键放生"
    _write_log(f"=== Start Kibo Ranch mode={mode} hwnd={hwnd} ===")

    if not hwnd or not USER32.IsWindow(hwnd):
        emit_state("SUSPENDED_CHECKPOINT", 0, total_steps, "未绑定有效游戏窗口，请先绑定《蓝色星原》窗口。", True)
        return

    USER32.ShowWindow(hwnd, 9)
    USER32.SetForegroundWindow(hwnd)
    time.sleep(0.35)
    rect = visible_client(hwnd)
    if not rect:
        emit_state("SUSPENDED_CHECKPOINT", 0, total_steps, "无法获取游戏客户区，请取消游戏最小化。", True)
        return

    ocr: BoxOcrWorker | None = None
    try:
        ocr = BoxOcrWorker()
        with ContinuousWindowCapture(hwnd) as cap:
            emit_state("PREFLIGHT", 0, total_steps, f"正在确认「奇波小屋」界面（{mode_label}）...", False)
            frame = _ensure_on_ranch_screen(hwnd, cap, ocr, stop_event)

            if mode == "sort":
                rules = [r for r in config.get("sortRules", []) if r.get("enabled") and r.get("variants")]
                if not rules:
                    emit_state("SUSPENDED_CHECKPOINT", 0, total_steps, "未启用任何整理规则，请先开启至少一条规则。", True)
                    return

                moved_total = 0
                skipped_total = 0
                for rule_idx, rule in enumerate(rules, start=1):
                    if stop_event.is_set():
                        emit_state("SUSPENDED_CHECKPOINT", 2, total_steps, f"已暂停整理（已移入 {moved_total} 只）", True)
                        return
                    variants: list[str] = list(rule.get("variants") or [])
                    target_variants = set(variants)
                    target_cabin = int(rule.get("targetCabin", 1))
                    if not (1 <= target_cabin <= MAX_CABIN_COUNT):
                        emit_state("RUNNING", 1, total_steps, f"跳过 {target_cabin} 号小屋（仅支持 1~{MAX_CABIN_COUNT} 号小屋）", False)
                        continue

                    # Map each exact variant to the narrowest in-game filter pass, then verify each Kibo
                    # on the detail panel so '闪光' NEVER drags '闪光星彩' or '闪光异色'.
                    filter_passes: list[str] = []
                    for v in variants:
                        if "星彩" in v:
                            fk = "星彩"
                        elif "异色" in v:
                            fk = "异色"
                        elif "闪光" in v:
                            fk = "闪光"
                        else:
                            continue
                        if fk not in filter_passes:
                            filter_passes.append(fk)

                    cabin_full = False
                    for filter_key in filter_passes:
                        if stop_event.is_set() or cabin_full:
                            break
                        emit_state(
                            "RUNNING",
                            1,
                            total_steps,
                            f"规则 {rule_idx}/{len(rules)}：筛选「{filter_key}」并精确匹配 {variants} → {target_cabin} 号小屋...",
                            False,
                        )
                        _apply_filter(hwnd, rect, variants=[filter_key], only_unlocked=False)
                        time.sleep(0.45)

                        for page_idx in range(10):
                            if stop_event.is_set() or cabin_full:
                                break
                            frame = cap.wait_frame(timeout=2.0)
                            if frame is None:
                                break

                            occupied_in_page = 0
                            for r_idx, ry in enumerate(GRID_ROWS):
                                for c_idx, rx in enumerate(GRID_COLS):
                                    if stop_event.is_set() or cabin_full:
                                        break
                                    frame = cap.wait_frame(timeout=1.5)
                                    if frame is None or not is_slot_occupied(frame, rx, ry):
                                        continue
                                    occupied_in_page += 1
                                    if USER32.GetForegroundWindow() != hwnd:
                                        raise RuntimeError("游戏已离开前台，整理已安全停止。")

                                    # Click slot to inspect exact variant on right detail panel before dragging
                                    click_client(rect, rx * rect[2], ry * rect[3])
                                    time.sleep(0.26)
                                    detail_frame = cap.wait_frame(timeout=1.5)
                                    if detail_frame is None:
                                        skipped_total += 1
                                        continue
                                    info = inspect_detail_panel(detail_frame, ocr)
                                    if info["variant"] not in target_variants:
                                        skipped_total += 1
                                        _write_log(
                                            f"SKIP variant={info['variant']} (wanted {sorted(target_variants)}): {info['name']}"
                                        )
                                        continue

                                    ok_drag, dock_slot = _drag_kibo_to_cabin(
                                        rect, rx, ry, target_cabin, cap, stop_event
                                    )
                                    if not ok_drag:
                                        break
                                    time.sleep(0.35)
                                    after_frame = cap.wait_frame(timeout=1.5)
                                    if after_frame is not None and is_cabin_full_on_dock(after_frame, dock_slot):
                                        cabin_full = True
                                        emit_state(
                                            "RUNNING",
                                            2,
                                            total_steps,
                                            f"{target_cabin} 号小屋已满 (30/30)，停止向该小屋移入",
                                            False,
                                        )
                                        break
                                    moved_total += 1
                                    emit_state(
                                        "RUNNING",
                                        2,
                                        total_steps,
                                        f"已将「{info['variant']} · {info['name']}」移入 {target_cabin} 号小屋（累计 {moved_total} 只 · 跳过 {skipped_total} 只）",
                                        False,
                                    )
                            if occupied_in_page < 30:
                                break
                            # Scroll grid down for next batch
                            for _ in range(4):
                                _scroll_at(rect, GRID_SCROLL_POS[0], GRID_SCROLL_POS[1], -3)
                            time.sleep(0.35)

                # Clear filter back to default view
                click_client(rect, BTN_CLEAR_FILTER[0] * rect[2], BTN_CLEAR_FILTER[1] * rect[3])
                emit_state(
                    "DONE",
                    total_steps,
                    total_steps,
                    f"奇波小屋一键整理完成，共移入 {moved_total} 只（精确过滤跳过 {skipped_total} 只）",
                    False,
                )
                return

            # ── Mode B: Safe One-Click Release (一键放生) ──
            rel = config.get("release", {})
            if not rel.get("enabled", False):
                emit_state("SUSPENDED_CHECKPOINT", 0, total_steps, "一键放生规则未启用，请先勾选「启用一键放生筛选」。", True)
                return

            allowed_crowns: list[str] = list(rel.get("allowedCrowns") or [])
            allowed_variants: list[str] = list(rel.get("allowedVariants") or ["普通"])
            stat_threshold: str = str(rel.get("statThreshold") or "S")
            if not allowed_crowns:
                emit_state("SUSPENDED_CHECKPOINT", 0, total_steps, "未勾选任何允许放生的资质皇冠，已安全取消。", True)
                return

            emit_state("RUNNING", 1, total_steps, "正在按放生条件筛选未锁定奇波...", False)
            _apply_filter(hwnd, rect, crowns=allowed_crowns, only_unlocked=True)
            time.sleep(0.45)

            released_count = 0
            skipped_count = 0
            max_pages = 8
            for page_idx in range(max_pages):
                if stop_event.is_set():
                    emit_state(
                        "SUSPENDED_CHECKPOINT",
                        2,
                        total_steps,
                        f"已暂停放生（已放生 {released_count} 只，保护跳过 {skipped_count} 只）",
                        True,
                    )
                    return

                frame = cap.wait_frame(timeout=2.0)
                if frame is None:
                    break

                # Scan from bottom-right to top-left so removing a Kibo doesn't shift unvisited slots!
                found_any = False
                for ry in reversed(GRID_ROWS):
                    for rx in reversed(GRID_COLS):
                        if stop_event.is_set():
                            break
                        frame = cap.wait_frame(timeout=1.5)
                        if frame is None or not is_slot_occupied(frame, rx, ry):
                            continue
                        found_any = True
                        if USER32.GetForegroundWindow() != hwnd:
                            raise RuntimeError("游戏已离开前台，放生已安全停止。")

                        # Click to open detail panel and verify safety rules
                        click_client(rect, rx * rect[2], ry * rect[3])
                        time.sleep(0.32)
                        detail_frame = cap.wait_frame(timeout=1.5)
                        if detail_frame is None:
                            skipped_count += 1
                            continue

                        info = inspect_detail_panel(detail_frame, ocr)
                        if info["is_locked"]:
                            skipped_count += 1
                            continue
                        if info["variant"] not in allowed_variants:
                            skipped_count += 1
                            _write_log(f"PROTECT variant: {info}")
                            continue
                        if stat_threshold != "none":
                            th_ord = RANK_ORDER.get(stat_threshold, 6)
                            if RANK_ORDER.get(info["max_rank"], 0) >= th_ord:
                                skipped_count += 1
                                _write_log(f"PROTECT stat>={stat_threshold}: {info}")
                                continue

                        # All safety checks passed -> drag to bottom-left 放生 circle
                        ok_drag = _drag_kibo(rect, rx, ry, DOCK_RELEASE_POS[0], DOCK_RELEASE_POS[1], stop_event)
                        if not ok_drag:
                            break
                        time.sleep(0.40)

                        # Check if a confirmation popup appeared and click 确认
                        pop_frame = cap.wait_frame(timeout=1.2)
                        if pop_frame is not None:
                            pop_crop = _crop(pop_frame, (0.35, 0.50, 0.70, 0.72))
                            pop_res = ocr.recognize(pop_crop, scale=2.2)
                            for ln in pop_res.get("lines") or []:
                                t = re.sub(r"\s+", "", str(ln.get("text", "")))
                                if t in ("确认", "确定", "放生"):
                                    px = 0.35 + ((ln["x"] + ln["w"] * 0.5) / max(1, pop_crop.shape[1])) * 0.35
                                    py = 0.50 + ((ln["y"] + ln["h"] * 0.5) / max(1, pop_crop.shape[0])) * 0.22
                                    click_client(rect, px * rect[2], py * rect[3])
                                    time.sleep(0.35)
                                    break

                        released_count += 1
                        emit_state(
                            "RUNNING",
                            2,
                            total_steps,
                            f"已安全放生「{info['name']}」（累计放生 {released_count} 只 · 保护跳过 {skipped_count} 只）",
                            False,
                        )
                if not found_any:
                    break
                for _ in range(4):
                    _scroll_at(rect, GRID_SCROLL_POS[0], GRID_SCROLL_POS[1], -3)
                time.sleep(0.35)

            click_client(rect, BTN_CLEAR_FILTER[0] * rect[2], BTN_CLEAR_FILTER[1] * rect[3])
            emit_state(
                "DONE",
                total_steps,
                total_steps,
                f"奇波小屋一键放生完成（已放生 {released_count} 只 · 保护跳过 {skipped_count} 只）",
                False,
            )
    except Exception as exc:
        _write_log("EXCEPTION:\n" + traceback.format_exc())
        emit_state("SUSPENDED_CHECKPOINT", 1, total_steps, f"奇波小屋{mode_label}中止：{exc}", True)
    finally:
        if ocr is not None:
            ocr.close()
