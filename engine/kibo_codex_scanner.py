#!/usr/bin/env python3
"""
APtools 「星临图志」自动扫描采集器（奇波图鉴助手）
基于游戏界面（2560x1440 录制标定，归一化自适应 1920x1080 等任意 16:9 分辨率）：
  1. 支持自动按 ESC -> 点击「星临图志」-> 点击「NO.1」进入详情页，或从当前图志页面直接开始扫描；
  2. 逐张识别左侧编号/名称（NO.x 名称）及未解锁状态；
  3. 识别右侧面板「生态记录」中的主动战斗技能释放次数（如 0/3、3/10、25/50、50次已完成）
     与底部「星结奖励」完成次数（星结奖励已全部领取完成 => 5/5；还可获取 X 次数奖励 => 5-X / 5）；
  4. 按第 1、3、2 行扫描，展开图鉴选择后拖到下一页，逐条实时通过 stdout JSON 回传结果并支持随时停止。
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

import cv2
import numpy as np

_ENGINE_DIR = str(Path(__file__).resolve().parent)
if _ENGINE_DIR not in sys.path:
    sys.path.insert(0, _ENGINE_DIR)

from gacha_ocr_scanner import ContinuousWindowCapture
from resource_updater import (
    KERNEL32,
    USER32,
    BoxOcrWorker,
    _Input,
    _InputUnion,
    _MouseInput,
    click_client,
    detect_hud_uid,
    emit,
    find_game_window,
    identify_resource_page,
    send_input,
    send_key,
    visible_client,
)

# Normalized anchor coordinates (calibrated from 2560x1440 Bandicam recording)
ESC_CODEX_BTN = (0.6992, 0.8998)     # ESC 菜单底栏「星临图志」图标
GRID_FIRST_CARD = (0.1056, 0.2088)   # 图志网格首张卡片「NO.1」
STRIP_CARD_Y = 0.8820
STRIP_CARD_STEP_X = 221.0 / 2560.0   # 底部每张卡片固定间距 (~0.08633)
FIRST_CARD_X = 0.211

# Normalized crop boxes: (x1, y1, x2, y2)
BOX_TOP_TITLE = (0.030, 0.018, 0.145, 0.068)         # 左上「星临图志」页标题
BOX_ESC_CODEX_AREA = (0.620, 0.850, 0.785, 0.960)    # Esc 菜单底栏「星临图志」区域
BOX_DETAIL_TITLE = (0.025, 0.185, 0.250, 0.275)      # 左上「NO.1 小芽狐」
BOX_LOCK_HINT = (0.340, 0.630, 0.660, 0.725)         # 中间「在世界中与奇波相遇解锁该条目」
BOX_RANK_HEADER = (0.655, 0.125, 0.890, 0.275)       # 右上「合星II / 伴星I / 下一等级」
BOX_ECO_MISSIONS = (0.710, 0.385, 0.945, 0.675)      # 右侧「生态记录」3行任务
BOX_SKILL_ROW1 = (0.715, 0.390, 0.940, 0.495)        # 第1行主动战斗技能卡片（高倍精扫）
BOX_LEVEL_ROW2 = (0.715, 0.480, 0.940, 0.580)        # 第2行等级进度卡片
BOX_LEVEL_NUM = (0.745, 0.500, 0.855, 0.555)         # 第2行右侧进度数字 a/b
BOX_POTENTIAL_ROW3 = (0.715, 0.570, 0.945, 0.675)    # 第3行六维潜能进度卡片
BOX_POTENTIAL_NUM = (0.745, 0.600, 0.855, 0.642)     # 第3行右侧进度数字 a/b
BOX_STAR_BOND_BAR = (0.690, 0.680, 0.940, 0.742)     # 底部「星结奖励」状态条
BOX_BOTTOM_STRIP = (0.170, 0.805, 0.855, 0.960)      # 底部横向奇波索引卡片条
BOX_BOTTOM_STRIP_NO = (342.0 / 1920.0, 880.0 / 1080.0, 1602.0 / 1920.0, 916.0 / 1080.0)  # 底栏编号行
BOX_GRID_CHECK = (0.080, 0.870, 0.260, 0.945)        # 网格界面底栏「显示奇波加成」

# Normalized bottom-strip geometry (calibrated from 1920x1080 & 2560x1440 detail view)
STRIP_VIEWPORT_LEFT = 348.0 / 1920.0
STRIP_VIEWPORT_RIGHT = 1595.0 / 1920.0
STRIP_TOP_Y = 881.0 / 1080.0
STRIP_CARD_WIDTH = 122.0 / 1920.0
STRIP_MIN_RUN_WIDTH = 78.0 / 1920.0
STRIP_PAPER_TOP_Y = 883.0 / 1080.0
STRIP_PAPER_BOTTOM_Y = 888.0 / 1080.0
STRIP_BADGE_W = 40.0 / 1920.0
STRIP_BADGE_H = 38.0 / 1080.0
STRIP_DRAG_FROM_X = 1350.0 / 1920.0
STRIP_DRAG_TO_X = 680.0 / 1920.0
STRIP_DRAG_Y = 955.0 / 1080.0
BADGE_CYAN_UNLOCKED = 0.15
BADGE_CYAN_LOCKED = 0.06


# Diagnostic log path (%APPDATA%\com.aptools.desktop\codex_scan.log)
def _get_log_path() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home()) / "com.aptools.desktop"
    base.mkdir(parents=True, exist_ok=True)
    return base / "codex_scan.log"


_LOG_FILE: Path | None = None


def _log_init() -> None:
    global _LOG_FILE
    try:
        _LOG_FILE = _get_log_path()
        _LOG_FILE.write_text(
            f"=== APtools Kibo Codex Scan Log ({time.strftime('%Y-%m-%d %H:%M:%S')}) ===\n",
            encoding="utf-8",
        )
    except Exception:
        _LOG_FILE = None


def _log(msg: str) -> None:
    if _LOG_FILE is None:
        return
    try:
        with _LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _crop_norm(frame: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, int(round(box[0] * w))))
    y1 = max(0, min(h - 1, int(round(box[1] * h))))
    x2 = max(x1 + 1, min(w, int(round(box[2] * w))))
    y2 = max(y1 + 1, min(h, int(round(box[3] * h))))
    return frame[y1:y2, x1:x2]


def _pointer_gesture(
    rect: tuple[int, int, int, int],
    x_from: float,
    x_to: float,
    norm_y: float,
    steps: int = 18,
    hold_before_release: float = 0.18,
) -> None:
    left, top, w, h = rect
    vx = USER32.GetSystemMetrics(76)
    vy = USER32.GetSystemMetrics(77)
    vw = max(1, USER32.GetSystemMetrics(78))
    vh = max(1, USER32.GetSystemMetrics(79))

    def to_abs(nx_f: float, ny_f: float) -> tuple[int, int]:
        sx = int(round(left + nx_f * w))
        sy = int(round(top + ny_f * h))
        return (
            int(round((sx - vx) * 65535 / max(1, vw - 1))),
            int(round((sy - vy) * 65535 / max(1, vh - 1))),
        )

    ax0, ay0 = to_abs(x_from, norm_y)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(ax0, ay0, 0, 0xC001, 0, 0))))
    time.sleep(0.07 if steps == 0 else 0.05)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0002, 0, 0))))  # LEFTDOWN
    try:
        time.sleep(0.03)
        for i in range(1, steps + 1):
            t = i / steps
            ax, ay = to_abs(x_from + (x_to - x_from) * t, norm_y)
            send_input(_Input(0, _InputUnion(mi=_MouseInput(ax, ay, 0, 0xC001, 0, 0))))
            time.sleep(0.020)
        # Pause before releasing mouse button to kill UI scroll-view inertia/momentum
        if hold_before_release > 0:
            time.sleep(hold_before_release)
    finally:
        send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0004, 0, 0))))  # LEFTUP


def _wheel_scroll_at(rect: tuple[int, int, int, int], norm_x: float, norm_y: float, notches: int = 8) -> None:
    """Scroll wheel fallback for bottom strip when drag produces no displacement."""
    left, top, w, h = rect
    vx = USER32.GetSystemMetrics(76)
    vy = USER32.GetSystemMetrics(77)
    vw = max(1, USER32.GetSystemMetrics(78))
    vh = max(1, USER32.GetSystemMetrics(79))
    sx = int(round(left + norm_x * w))
    sy = int(round(top + norm_y * h))
    ax = int(round((sx - vx) * 65535 / max(1, vw - 1)))
    ay = int(round((sy - vy) * 65535 / max(1, vh - 1)))
    send_input(_Input(0, _InputUnion(mi=_MouseInput(ax, ay, 0, 0xC001, 0, 0))))
    time.sleep(0.05)
    for _ in range(max(1, int(notches))):
        # MOUSEEVENTF_WHEEL = 0x0800, +120 = scroll up/forward on bottom strip
        send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 120, 0x0800, 0, 0))))
        time.sleep(0.035)


def normalize_codex_code(raw: str) -> str | None:
    if not raw:
        return None
    s = re.sub(r"\s+", "", raw).upper()
    s = (
        s.replace("N()", "NO.")
        .replace("N0", "NO")
        .replace("NO．", "NO.")
        .replace("NO，", "NO.")
        .replace("NO·", "NO.")
        .replace("NO：", "NO.")
        .replace("NO,", "NO.")
        .replace("．", ".")
        .replace("，", ".")
        .replace("·", ".")
    )
    m = re.search(r"NO[.\-·\s]*(\d{1,3}[A-Z]?)", s)
    if m:
        num = int(re.match(r"\d+", m.group(1)).group(0))
        if 1 <= num <= 350:
            return f"NO.{m.group(1)}"
    # Fallback when 'NO' prefix got clipped (e.g., '. 1 小芽狐' or '9 河狸大师')
    m2 = re.match(r"^[.\-·,，]*(\d{1,3}[A-Z]?)(?=[\u4e00-\u9fff?？])", s)
    if m2:
        num = int(re.match(r"\d+", m2.group(1)).group(0))
        if 1 <= num <= 350:
            return f"NO.{m2.group(1)}"
    return None


def parse_title_text(raw: str, fallback_code: str | None = None) -> tuple[str | None, str]:
    cleaned = re.sub(r"\s+", "", raw or "")
    code = normalize_codex_code(cleaned) or fallback_code
    # Extract trailing Chinese name (1..8 CJK chars)
    m_name = re.search(r"([\u4e00-\u9fff·]{1,10})$", cleaned)
    name = m_name.group(1).replace("·", "") if m_name else ""
    return code, name


def parse_rank_label(raw: str) -> str:
    s = re.sub(r"[\s、·.\-]+", "", raw or "")
    s = s.replace("1", "I")
    m = re.search(r"(初星|伴星|合星|满星)[IⅠⅡⅢ]*", s)
    if not m:
        return ""
    val = m.group(0).replace("Ⅲ", "III").replace("Ⅱ", "II").replace("Ⅰ", "I")
    return val


def parse_star_bond_bar(text: str, crop_bgr: np.ndarray) -> tuple[int | None, int, bool]:
    """Only accept explicit reward evidence. Green alone also occurs in artwork."""
    import unicodedata
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))
    votes: set[tuple[int, int]] = set()
    if "全部领取完成" in compact or "已全部领取" in compact:
        votes.add((5, 5))
    for digits in re.findall(r"还可获取[^\d]{0,5}(\d+)(?=次|$)", compact):
        rem = int(digits)
        if 0 <= rem <= 5:
            votes.add((5 - rem, 5))
    for cur_s, tgt_s in re.findall(r"(?<!\d)(\d+)[/|]([1-5])(?!\d)", compact):
        cur, tgt = int(cur_s), int(tgt_s)
        if 0 <= cur <= tgt:
            votes.add((cur, tgt))
    if len(votes) == 1:
        done, target = votes.pop()
        return done, target, done == target
    return None, 5, False


def read_star_bond(ocr, crop, scale, *, initial_text: str = "", initial_score: float = 0.0):
    from ocr_core import enhance
    votes: list[tuple[int, int]] = []
    if initial_text:
        count, target, _ = parse_star_bond_bar(initial_text, crop)
        if count is not None:
            # High-confidence RapidOCR explicit phrase ("全部领取完成" / "还可获取X次") needs no redundant re-scans!
            if initial_score >= 0.88:
                return count, target
            votes.append((count, target))
    for factor in (1.8, 2.4, 3.0):
        image = enhance(crop) if factor == 2.4 else crop
        text = ocr.recognize(image, scale=factor * scale).get("text", "")
        count, target, _ = parse_star_bond_bar(text, image)
        if count is not None:
            pair = (count, target)
            if pair in votes:
                return count, target
            votes.append(pair)
    return votes[0] if len(votes) == 1 and initial_score >= 0.82 else (None, 5)


def _extract_ratio_pair(text: str) -> tuple[int, int] | None:
    norm = (
        (text or "")
        .replace("／", "/")
        .replace("｜", "/")
        .replace("|", "/")
        .replace("\\", "/")
    )
    m = re.search(r"(\d{1,3})\s*/\s*(\d{1,3})", norm)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None


def parse_skill_mission(
    row1_text: str,
    full_missions_text: str,
    row1_bgr: np.ndarray,
) -> tuple[int | None, int, int]:
    """
    解析「生态记录」中的主动战斗技能任务：
    返回 (skill_casts, mission_stage_target, final_goal=50)
    """
    # Prefer high-res Row 1 crop, fallback to full missions box
    # Never borrow level or potential ratios from the next mission.
    skill_lines = [line for line in full_missions_text.splitlines() if "技能" in line]
    for src in (row1_text, *skill_lines):
        compact = re.sub(r"\s+", "", src or "")
        # Look for skill task milestone number (3 / 10 / 20 / 25 / 30 / 50)
        m_stage = re.search(r"(?:主动战斗技能|战斗技能|释放.{0,12}技能)[^\d]{0,4}(\d{1,3})\s*次", compact)
        if not m_stage:
            m_stage = re.search(r"(\d{1,3})\s*次", compact)
        stage_target = int(m_stage.group(1)) if m_stage else 50
        ratio = _extract_ratio_pair(src)
        if ratio:
            cur, denom = ratio
            if denom in (3, 5, 10, 15, 20, 25, 30, 50) and cur <= denom:
                return cur, denom, 50
        if m_stage:
            # If target is 50 and no ratio a/50 exists, check completed cream-gold bar
            if stage_target == 50:
                hsv = cv2.cvtColor(row1_bgr, cv2.COLOR_BGR2HSV)
                # Right 20% of mission card is pale cream (not grey/white) when full
                right_slice = hsv[:, int(hsv.shape[1] * 0.72):]
                gold_fill = (right_slice[:, :, 0] >= 14) & (right_slice[:, :, 0] <= 32) & (right_slice[:, :, 1] >= 18)
                if float(gold_fill.mean()) > 0.20:
                    return 50, 50, 50
                continue
            continue
    return None, 50, 50


def parse_bottom_strip_cards(ocr_lines: list[dict], strip_width: int) -> list[tuple[str, float]]:
    """从底部卡片条 OCR 行中按从左到右提取 [(NO.x, center_x_norm_on_screen), ...]"""
    x_offset = BOX_BOTTOM_STRIP[0]
    w_span = BOX_BOTTOM_STRIP[2] - BOX_BOTTOM_STRIP[0]
    # Resolution-independent card pitch in strip-crop pixels
    card_pitch_px = (STRIP_CARD_STEP_X / max(1e-6, w_span)) * max(1.0, float(strip_width))
    cards: list[tuple[str, float]] = []
    seen_codes: set[str] = set()
    for ln in sorted(ocr_lines, key=lambda z: z.get("x", 0)):
        txt = ln.get("text", "")
        code = normalize_codex_code(txt)
        if not code:
            # Handle OCR drop of 'NO' like '12A' or '9' inside strip top label
            compact = re.sub(r"[^0-9A-Za-z]", "", txt).upper()
            m_bare = re.match(r"^(\d{1,3}[A-Z]?)$", compact)
            if m_bare and int(re.match(r"\d+", m_bare.group(1)).group(0)) <= 300:
                code = f"NO.{m_bare.group(1)}"
        if not code or code in seen_codes:
            continue
        seen_codes.add(code)
        # NO.x label is top-left aligned inside each card; offset by ~38% of card pitch
        label_cx_in_crop = float(ln.get("x", 0)) + max(card_pitch_px * 0.36, float(ln.get("w", 0)) * 0.55)
        screen_cx_norm = x_offset + (label_cx_in_crop / max(1.0, float(strip_width))) * w_span
        cards.append((code, screen_cx_norm))
    cards.sort(key=lambda item: item[1])
    return cards


def detect_bottom_strip_cards(frame: np.ndarray) -> list[dict]:
    """Dynamically locate every fully visible card on the detail bottom strip and
    classify unlocked/locked status from the top-right cyan badge pixel ratio (<0.3ms).

    Resolution-independent NumPy adaptation of AzurAssistant's DetectBottomStripCards.
    """
    if frame is None or frame.ndim != 3 or frame.shape[0] < 180 or frame.shape[1] < 320:
        return []
    fh, fw = frame.shape[:2]
    vp_left = int(round(STRIP_VIEWPORT_LEFT * fw))
    vp_right = int(round(STRIP_VIEWPORT_RIGHT * fw))
    scan_min_x = max(0, vp_left - max(4, int(round(12.0 * fw / 1920.0))))
    scan_max_x = min(fw - 1, vp_right + max(4, int(round(10.0 * fw / 1920.0))))
    top_y = max(0, min(fh - 1, int(round(STRIP_TOP_Y * fh))))
    paper_y0 = max(0, min(fh - 1, int(round(STRIP_PAPER_TOP_Y * fh))))
    paper_y1 = max(paper_y0 + 1, min(fh, int(round(STRIP_PAPER_BOTTOM_Y * fh)) + 1))
    card_w = max(12, int(round(STRIP_CARD_WIDTH * fw)))
    min_run_w = max(8, int(round(STRIP_MIN_RUN_WIDTH * fw)))
    badge_w = max(6, int(round(STRIP_BADGE_W * fw)))
    badge_h = max(6, int(round(STRIP_BADGE_H * fh)))
    if scan_max_x <= scan_min_x or paper_y1 <= paper_y0:
        return []

    band = frame[paper_y0:paper_y1, scan_min_x:scan_max_x + 1]
    b = band[:, :, 0].astype(np.int16)
    g = band[:, :, 1].astype(np.int16)
    r = band[:, :, 2].astype(np.int16)
    # Warm paper header and selected golden card border both match this band mask.
    paper_px = (r >= 220) & (g >= 185) & (b >= 100) & (r >= g - 6)
    band_rows = paper_px.shape[0]
    is_paper_col = (paper_px.sum(axis=0) * 10) >= (band_rows * 6)

    cards: list[dict] = []
    n_cols = len(is_paper_col)
    i = 0
    while i < n_cols:
        if not is_paper_col[i]:
            i += 1
            continue
        start = i
        while i < n_cols and is_paper_col[i]:
            i += 1
        if (i - start) < min_run_w:
            continue
        left = scan_min_x + start
        right = left + card_w
        if left < vp_left - 2 or right > vp_right + 2:
            continue
        bx0 = max(0, min(fw - 1, right - badge_w + 2))
        bx1 = min(fw, bx0 + badge_w)
        by0 = top_y
        by1 = min(fh, by0 + badge_h)
        badge = frame[by0:by1, bx0:bx1]
        if badge.size == 0:
            cyan_ratio = 0.0
        else:
            bb = badge[:, :, 0].astype(np.int16)
            bg = badge[:, :, 1].astype(np.int16)
            br = badge[:, :, 2].astype(np.int16)
            cyan_ratio = float(((bb - br > 20) & (bg - br > 15)).mean())
        unlocked = True if cyan_ratio >= BADGE_CYAN_UNLOCKED else (False if cyan_ratio <= BADGE_CYAN_LOCKED else None)
        cards.append({
            "left": left / fw,
            "right": right / fw,
            "centerX": (left + right) / (2.0 * fw),
            "cyanRatio": round(cyan_ratio, 4),
            "unlocked": unlocked,
            "code": None,
        })
    return cards


def read_visible_strip_cards(frame: np.ndarray, ocr: BoxOcrWorker) -> list[dict]:
    """Detect visible bottom-strip cards and map NO.x labels via one fast header OCR call."""
    cards = detect_bottom_strip_cards(frame)
    if not cards:
        return []
    header_crop = _crop_norm(frame, BOX_BOTTOM_STRIP_NO)
    if header_crop.size == 0:
        return cards
    res_factor = max(1.0, 2560.0 / max(960, frame.shape[1]))
    res = ocr.recognize(header_crop, scale=1.6 * res_factor)
    lines = res.get("lines", [])
    cw = max(1.0, float(header_crop.shape[1]))
    x0_norm = BOX_BOTTOM_STRIP_NO[0]
    w_span = BOX_BOTTOM_STRIP_NO[2] - BOX_BOTTOM_STRIP_NO[0]

    # Map each recognized NO.x token to the strip card containing its horizontal span.
    tokens: list[tuple[str, float]] = []
    for ln in lines:
        txt = str(ln.get("text") or "")
        lx = float(ln.get("x", 0))
        lw = float(ln.get("w", 0))
        # A single OCR line can span multiple adjacent cards; split on NO. boundaries when needed.
        matches = list(re.finditer(r"(?:NO|N0|N\(\))[.\-·,，:\s]*(\d{1,3}[A-Z]?)", txt, re.I))
        if len(matches) >= 2:
            tlen = max(1, len(txt))
            for m in matches:
                code = normalize_codex_code(m.group(0))
                if not code:
                    continue
                frac = (m.start() + m.end()) / (2.0 * tlen)
                cx_norm = x0_norm + ((lx + lw * frac) / cw) * w_span
                tokens.append((code, cx_norm))
        else:
            code = normalize_codex_code(txt)
            if not code:
                compact = re.sub(r"[^0-9A-Za-z]", "", txt).upper()
                m_bare = re.match(r"^(\d{1,3}[A-Z]?)$", compact)
                if m_bare and int(re.match(r"\d+", m_bare.group(1)).group(0)) <= 350:
                    code = f"NO.{m_bare.group(1)}"
            if code:
                cx_norm = x0_norm + ((lx + lw * 0.5) / cw) * w_span
                tokens.append((code, cx_norm))

    for card in cards:
        c_left = card["left"] - 0.008
        c_right = card["right"] + 0.008
        best_code = None
        best_dist = 999.0
        for code, tx in tokens:
            if c_left <= tx <= c_right:
                dist = abs(tx - card["centerX"])
                if dist < best_dist:
                    best_dist = dist
                    best_code = code
        card["code"] = best_code
    return cards


def _is_safe_zero_click_code(
    code: str | None,
    catalog_set: set[str],
    seen: set[str],
    skip_set: set[str],
) -> bool:
    """Only allow zero-click skip when code is unambiguous and cannot be a clipped A/B variant."""
    if not code or code in seen:
        return False
    if catalog_set and code not in catalog_set:
        return False
    # Guard against clipped strip OCR turning 'NO.12A' into 'NO.12'.
    if code[-1].isdigit() and catalog_set:
        for suffix in ("A", "B"):
            variant = f"{code}{suffix}"
            if variant in catalog_set and variant not in seen and variant not in skip_set:
                return False
    return True


def _make_locked_item(codex_no: str) -> dict:
    return {
        "codexNo": codex_no,
        "name": "",
        "unlocked": False,
        "lockedConfirmed": True,
        "rankLabel": "",
        "skillCasts": 0,
        "skillMissionTarget": 50,
        "targetCasts": 50,
        "starBondCount": 0,
        "starBondTarget": 5,
        "levelCurrent": 0,
        "levelTarget": 0,
        "potentialCount": 0,
        "potentialTarget": 0,
        "potentialRank": "",
    }


def _strip_visual_sig(frame: np.ndarray) -> np.ndarray:
    crop = _crop_norm(frame, BOX_BOTTOM_STRIP)
    return cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (240, 36), interpolation=cv2.INTER_AREA)


def _advance_bottom_strip(
    cap,
    ocr: BoxOcrWorker,
    hwnd: int,
    frame: np.ndarray,
    stop_flag: threading.Event,
) -> tuple[bool, np.ndarray]:
    """Drag the detail bottom strip left (with wheel fallback) and wait for it to settle."""
    before_sig = _strip_visual_sig(frame)
    before_codes = tuple(c.get("code") for c in read_visible_strip_cards(frame, ocr))

    def wait_settled(after_ts: float) -> np.ndarray:
        deadline = time.monotonic() + 1.15
        prev = None
        latest = frame
        since = after_ts
        while not stop_flag.is_set() and time.monotonic() < deadline:
            f = _fresh_frame(cap, since, deadline, stop_flag)
            if f is None:
                break
            since = time.monotonic()
            latest = f
            sig = _strip_visual_sig(f)
            if prev is not None and cv2.absdiff(prev, sig).mean() < 2.2:
                return f
            prev = sig
        return latest

    rect = _check_focus(cap, hwnd, stop_flag)
    _pointer_gesture(rect, STRIP_DRAG_FROM_X, STRIP_DRAG_TO_X, STRIP_DRAG_Y, steps=14, hold_before_release=0.14)
    stop_flag.wait(0.14)
    settled = wait_settled(time.monotonic() - 0.02)
    after_sig = _strip_visual_sig(settled)
    after_codes = tuple(c.get("code") for c in read_visible_strip_cards(settled, ocr))
    if cv2.absdiff(before_sig, after_sig).mean() >= 6.0 or (after_codes and after_codes != before_codes):
        return True, settled

    # Drag produced no displacement — wheel scroll fallback (AzurAssistant strategy).
    _log("strip drag static, trying wheel scroll fallback")
    rect = _check_focus(cap, hwnd, stop_flag)
    _wheel_scroll_at(rect, 0.50, STRIP_DRAG_Y, notches=8)
    stop_flag.wait(0.18)
    settled2 = wait_settled(time.monotonic() - 0.02)
    after_sig2 = _strip_visual_sig(settled2)
    after_codes2 = tuple(c.get("code") for c in read_visible_strip_cards(settled2, ocr))
    moved = cv2.absdiff(before_sig, after_sig2).mean() >= 6.0 or (after_codes2 and after_codes2 != before_codes)
    return moved, settled2


def _is_card_gold_completed(row_bgr: np.ndarray) -> bool:
    hsv = cv2.cvtColor(row_bgr, cv2.COLOR_BGR2HSV)
    right_slice = hsv[:, int(hsv.shape[1] * 0.72):]
    gold_fill = (right_slice[:, :, 0] >= 14) & (right_slice[:, :, 0] <= 34) & (right_slice[:, :, 1] >= 18)
    return float(gold_fill.mean()) > 0.20


def parse_level_mission(
    row2_text: str,
    num_text: str,
    row2_bgr: np.ndarray,
) -> tuple[int, int]:
    """解析「生态记录」第2行等级进度（如 将xx的等级提升至30级 25/30） -> (level_cur, level_target)"""
    compact = re.sub(r"\s+", "", row2_text or "")
    m_target = re.search(r"提升至(\d{1,3})级|(\d{1,3})级", compact)
    target_lvl = 0
    if m_target:
        raw_t = m_target.group(1) or m_target.group(2)
        if raw_t and 5 <= int(raw_t) <= 120:
            target_lvl = int(raw_t)

    ratio = _extract_ratio_pair(num_text) or _extract_ratio_pair(row2_text)
    if ratio:
        cur, denom = ratio
        if target_lvl > 0 and cur <= target_lvl and denom != target_lvl:
            # Guard OCR confusion like 25/50 when mission clearly states 提升至 30 级
            return cur, target_lvl
        final_denom = denom if denom > 0 else target_lvl
        return min(cur, final_denom or cur), final_denom

    if _is_card_gold_completed(row2_bgr) and target_lvl > 0:
        return target_lvl, target_lvl
    return 0, target_lvl


def parse_potential_mission(
    row3_text: str,
    num_text: str,
    row3_bgr: np.ndarray,
) -> tuple[int, int, str]:
    """解析「生态记录」第3行六维潜能进度（如 将xx的六维潜能全部提升至C级 3/4） -> (cur, target, rank)"""
    compact = re.sub(r"\s+", "", row3_text or "")
    m_rank = re.search(r"([SABC])[级級]", compact, re.I)
    pot_rank = f"{m_rank.group(1).upper()}级" if m_rank else ""

    ratio = _extract_ratio_pair(num_text) or _extract_ratio_pair(row3_text)
    if ratio:
        cur, denom = ratio
        if 1 <= denom <= 12 and cur <= denom:
            return cur, denom, pot_rank

    if _is_card_gold_completed(row3_bgr):
        return 6, 6, pot_rank
    return 0, 0, pot_rank


def _is_locked_hint_text(raw: str) -> bool:
    txt = re.sub(r"\s+", "", raw or "")
    return any(k in txt for k in ("解锁该条目", "相遇解锁", "与奇波相遇", "未解锁", "解锁"))


_CATALOG_NAME_CACHE: dict[str, str] | None = None


def _catalog_name_map() -> dict[str, str]:
    global _CATALOG_NAME_CACHE
    if _CATALOG_NAME_CACHE is not None:
        return _CATALOG_NAME_CACHE
    default = Path(_ENGINE_DIR).parent / "public/kibo-assets/kibo-catalog.json"
    path = Path(os.environ.get("APTOOLS_CODEX_CATALOG", default))
    mapping: dict[str, str] = {}
    if path.is_file():
        try:
            items = json.loads(path.read_text(encoding="utf-8-sig")).get("items", [])
            for item in items:
                cno = str(item.get("codexNo") or "").strip().upper()
                cname = str(item.get("name") or "").strip()
                if cno and cname:
                    mapping[cno] = cname
        except Exception:
            pass
    _CATALOG_NAME_CACHE = mapping
    return mapping


def inspect_detail_frame(
    frame: np.ndarray,
    ocr: BoxOcrWorker,
    fallback_code: str | None = None,
    title_text: str | None = None,
) -> dict:
    from ocr_core import enhance
    res_factor = max(1.0, 2560.0 / max(960, frame.shape[1]))

    lock_crop = _crop_norm(frame, BOX_LOCK_HINT)
    rank_crop = _crop_norm(frame, BOX_RANK_HEADER)
    row1_bgr = _crop_norm(frame, BOX_SKILL_ROW1)
    row2_bgr = _crop_norm(frame, BOX_LEVEL_ROW2)
    row2_num_bgr = _crop_norm(frame, BOX_LEVEL_NUM)
    row3_bgr = _crop_norm(frame, BOX_POTENTIAL_ROW3)
    row3_num_bgr = _crop_norm(frame, BOX_POTENTIAL_NUM)
    bond_bgr = _crop_norm(frame, BOX_STAR_BOND_BAR)

    # Single batched rec-only pass for all single-line fixed UI boxes (~35ms total vs ~1200ms serial WinRT!)
    use_batch = hasattr(ocr, "recognize_batch") and getattr(ocr, "has_batch_rec", False)
    if use_batch:
        batch_inputs = [lock_crop, rank_crop, row2_num_bgr, row3_num_bgr, bond_bgr]
        if title_text is None:
            batch_inputs.append(_crop_norm(frame, BOX_DETAIL_TITLE))
        batch_out = ocr.recognize_batch(batch_inputs)
        lock_txt, _lock_sc = batch_out[0]
        rank_txt, _rank_sc = batch_out[1]
        row2_num_txt, _r2_sc = batch_out[2]
        row3_num_txt, _r3_sc = batch_out[3]
        bond_txt, bond_sc = batch_out[4]
        if title_text is None:
            title_text = batch_out[5][0] or ocr.recognize(_crop_norm(frame, BOX_DETAIL_TITLE), scale=1.5).get("text", "")
    else:
        if title_text is None:
            title_text = ocr.recognize(_crop_norm(frame, BOX_DETAIL_TITLE), scale=1.5).get("text", "")
        lock_txt = ocr.recognize(lock_crop, scale=1.5).get("text", "")
        rank_txt, row2_num_txt, row3_num_txt, bond_txt, bond_sc = "", "", "", "", 0.0

    codex_no, name = parse_title_text(title_text, fallback_code=fallback_code)
    # Canonical catalog name correction: once NO.x is locked and unlocked, snap minor OCR typos to catalog name.
    if codex_no and name:
        canonical = _catalog_name_map().get(codex_no.upper())
        if canonical and name != canonical and len(name) <= len(canonical) + 2:
            name = canonical

    is_locked = _is_locked_hint_text(lock_txt) or ("?" in (title_text or "") or "？" in (title_text or ""))
    if not is_locked and not name:
        lock_txt_enh = ocr.recognize(enhance(lock_crop), scale=2.2).get("text", "")
        is_locked = _is_locked_hint_text(lock_txt_enh)

    if is_locked:
        return {
            "codexNo": codex_no or "",
            "name": name,
            "unlocked": False,
            "lockedConfirmed": True,
            "rankLabel": "",
            "skillCasts": 0,
            "skillMissionTarget": 50,
            "targetCasts": 50,
            "starBondCount": 0,
            "starBondTarget": 5,
            "levelCurrent": 0,
            "levelTarget": 0,
            "potentialCount": 0,
            "potentialTarget": 0,
            "potentialRank": "",
        }

    rank_label = parse_rank_label(rank_txt)
    if not rank_label:
        rank_txt = ocr.recognize(rank_crop, scale=1.4).get("text", "")
        rank_label = parse_rank_label(rank_txt)

    # Row 1 (Skill casts): try fast single crop first; only read full eco box / enhanced retry if unresolved!
    row1_txt = ocr.recognize(row1_bgr, scale=1.8 * res_factor).get("text", "")
    skill_casts, skill_stage_target, goal_casts = parse_skill_mission(row1_txt, "", row1_bgr)
    if skill_casts is None:
        full_eco_txt = ocr.recognize(_crop_norm(frame, BOX_ECO_MISSIONS), scale=1.5 * res_factor).get("text", "")
        skill_casts, skill_stage_target, goal_casts = parse_skill_mission(row1_txt, full_eco_txt, row1_bgr)
    if skill_casts is None:
        retry = ocr.recognize(enhance(row1_bgr), scale=2.6 * res_factor).get("text", "")
        skill_casts, skill_stage_target, goal_casts = parse_skill_mission(retry, "", row1_bgr)

    # Row 2 (Level): if batch number already parsed cleanly, skip full row2 OCR!
    level_cur, level_target = parse_level_mission("", row2_num_txt, row2_bgr)
    if level_target == 0 and not _is_card_gold_completed(row2_bgr):
        row2_txt = ocr.recognize(row2_bgr, scale=2.2 * res_factor).get("text", "")
        if not row2_num_txt:
            row2_num_txt = ocr.recognize(row2_num_bgr, scale=2.8 * res_factor).get("text", "")
        level_cur, level_target = parse_level_mission(row2_txt, row2_num_txt, row2_bgr)

    # Row 3 (Potential): read row3 text once for rank letter (S/A/B/C), reuse batch number if valid!
    row3_txt = ocr.recognize(row3_bgr, scale=2.0 * res_factor).get("text", "")
    pot_cur, pot_target, pot_rank = parse_potential_mission(row3_txt, row3_num_txt, row3_bgr)
    if pot_target == 0 and not _is_card_gold_completed(row3_bgr):
        row3_num_retry = ocr.recognize(row3_num_bgr, scale=2.8 * res_factor).get("text", "")
        pot_cur, pot_target, pot_rank = parse_potential_mission(row3_txt, row3_num_retry, row3_bgr)

    star_done, star_target = read_star_bond(
        ocr, bond_bgr, res_factor, initial_text=bond_txt, initial_score=bond_sc,
    )

    unlocked = bool(name) and not is_locked
    return {
        "codexNo": codex_no or "",
        "name": name,
        "unlocked": unlocked,
        "lockedConfirmed": is_locked,
        "rankLabel": rank_label,
        "skillCasts": skill_casts,
        "skillMissionTarget": skill_stage_target,
        "targetCasts": goal_casts,
        "starBondCount": star_done,
        "starBondTarget": star_target,
        "levelCurrent": level_cur,
        "levelTarget": level_target,
        "potentialCount": pot_cur,
        "potentialTarget": pot_target,
        "potentialRank": pot_rank,
    }


def _bring_window_to_front(hwnd: int) -> bool:
    if not hwnd or not USER32.IsWindow(hwnd):
        return False
    if USER32.IsIconic(hwnd):
        USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.25)

    if USER32.GetForegroundWindow() == hwnd:
        return True

    fg_hwnd = USER32.GetForegroundWindow()
    fg_tid = USER32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    tgt_tid = USER32.GetWindowThreadProcessId(hwnd, None)
    KERNEL32.GetCurrentThreadId.restype = wt.DWORD
    USER32.AttachThreadInput.argtypes = (wt.DWORD, wt.DWORD, wt.BOOL)
    USER32.AttachThreadInput.restype = wt.BOOL
    cur_tid = KERNEL32.GetCurrentThreadId()

    attached_fg = False
    attached_tgt = False
    try:
        if cur_tid and fg_tid and fg_tid != cur_tid:
            attached_fg = bool(USER32.AttachThreadInput(cur_tid, fg_tid, True))
        if cur_tid and tgt_tid and tgt_tid != cur_tid:
            attached_tgt = bool(USER32.AttachThreadInput(cur_tid, tgt_tid, True))
        USER32.ShowWindow(hwnd, 5)  # SW_SHOW
        USER32.SetForegroundWindow(hwnd)
    finally:
        if attached_fg:
            USER32.AttachThreadInput(cur_tid, fg_tid, False)
        if attached_tgt:
            USER32.AttachThreadInput(cur_tid, tgt_tid, False)

    time.sleep(0.22)
    return USER32.GetForegroundWindow() == hwnd


def _is_dark_transition(frame: np.ndarray | None) -> bool:
    if frame is None:
        return True
    # Sample center area so corner overlays don't skew black transition detection
    h, w = frame.shape[:2]
    center = frame[int(h * 0.15):int(h * 0.85), int(w * 0.15):int(w * 0.85)]
    return float(np.mean(center)) < 18.0


def _locate_esc_codex_button(frame: np.ndarray, ocr: BoxOcrWorker) -> tuple[bool, float, float]:
    crop = _crop_norm(frame, BOX_ESC_CODEX_AREA)
    res_factor = max(1.0, 2560.0 / max(960, frame.shape[1]))
    res = ocr.recognize(crop, scale=1.8 * res_factor)
    cw = max(1.0, float(crop.shape[1]))
    ch = max(1.0, float(crop.shape[0]))
    for ln in res.get("lines", []):
        txt = re.sub(r"[\s·.。]", "", ln.get("text", ""))
        if "星临" in txt or "图志" in txt:
            lx = float(ln.get("x", 0)) + float(ln.get("w", 0)) * 0.5
            ly = float(ln.get("y", 0)) + float(ln.get("h", 0)) * 0.5
            cx = BOX_ESC_CODEX_AREA[0] + (lx / cw) * (BOX_ESC_CODEX_AREA[2] - BOX_ESC_CODEX_AREA[0])
            cy = BOX_ESC_CODEX_AREA[1] + (ly / ch) * (BOX_ESC_CODEX_AREA[3] - BOX_ESC_CODEX_AREA[1])
            # Text label sits ~0.025 below the book icon center
            return True, cx, max(0.86, cy - 0.026)
    return False, ESC_CODEX_BTN[0], ESC_CODEX_BTN[1]


def _detect_codex_screen(frame: np.ndarray, ocr: BoxOcrWorker) -> tuple[str, tuple[float, float]]:
    """识别当前处于：detail（详情页）/ grid（星临图志列表）/ menu（Esc菜单）/ world（大世界或其它）。"""
    if _is_dark_transition(frame):
        return "transition", ESC_CODEX_BTN

    res_factor = max(1.0, 2560.0 / max(960, frame.shape[1]))
    title_txt = re.sub(
        r"\s+",
        "",
        ocr.recognize(_crop_norm(frame, BOX_TOP_TITLE), scale=1.8 * res_factor).get("text", ""),
    )
    if "星临" in title_txt or "图志" in title_txt:
        grid_txt = re.sub(
            r"\s+",
            "",
            ocr.recognize(_crop_norm(frame, BOX_GRID_CHECK), scale=1.6 * res_factor).get("text", ""),
        )
        if "奇波加成" in grid_txt or "显示" in grid_txt:
            return "grid", GRID_FIRST_CARD
        detail_txt = ocr.recognize(_crop_norm(frame, BOX_DETAIL_TITLE), scale=1.6 * res_factor).get("text", "")
        if normalize_codex_code(detail_txt):
            return "detail", GRID_FIRST_CARD
        eco_txt = re.sub(
            r"\s+",
            "",
            ocr.recognize(_crop_norm(frame, BOX_ECO_MISSIONS), scale=1.4 * res_factor).get("text", ""),
        )
        if "生态记录" in eco_txt or "主动" in eco_txt or "技能" in eco_txt:
            return "detail", GRID_FIRST_CARD
        return "grid", GRID_FIRST_CARD

    found_codex_btn, cx, cy = _locate_esc_codex_button(frame, ocr)
    if found_codex_btn:
        return "menu", (cx, cy)

    page = identify_resource_page(frame, ocr)
    if page == "menu":
        return "menu", (cx, cy)
    if page in ("region", "daily", "star", "crisis"):
        return "subpage", ESC_CODEX_BTN

    return "world", ESC_CODEX_BTN


def _grab_settled_frame(cap: ContinuousWindowCapture, wait_s: float = 0.85) -> np.ndarray | None:
    time.sleep(wait_s)
    deadline = time.monotonic() + 3.5
    last = None
    while time.monotonic() < deadline:
        f = cap.wait_frame(timeout=1.2)
        if f is not None:
            last = f
            if not _is_dark_transition(f):
                time.sleep(0.14)
                f2 = cap.wait_frame(timeout=1.0)
                return f2 if (f2 is not None and not _is_dark_transition(f2)) else f
        time.sleep(0.15)
    return last


def _catalog_codes() -> list[str]:
    default = Path(_ENGINE_DIR).parent / "public/kibo-assets/kibo-catalog.json"
    path = Path(os.environ.get("APTOOLS_CODEX_CATALOG", default))
    if not path.is_file():
        return []
    items = json.loads(path.read_text(encoding="utf-8-sig"))["items"]
    return list(dict.fromkeys(item["codexNo"] for item in items if item.get("codexNo")))


def _fresh_frame(cap, since, deadline, stop_flag):
    while not stop_flag.is_set() and time.monotonic() < deadline:
        sample = cap.latest
        if sample is not None and sample[0] > since:
            frame = cap.wait_frame(timeout=0.1)
            if frame is not None and not _is_dark_transition(frame):
                return frame
            since = sample[0]
        stop_flag.wait(0.025)
    return None


def _read_changed_card(cap, ocr, previous, stop_flag, timeout=1.15):
    """Require two settled frames with the new card; skip redundant 2nd title OCR when pixels are identical."""
    started = time.monotonic()
    deadline = started + timeout
    hard_limit = deadline + 1.4
    since = started + 0.06
    candidate = None
    while not stop_flag.is_set():
        frame = _fresh_frame(cap, since, deadline, stop_flag)
        if frame is None:
            return None
        since = time.monotonic()
        if _panel_page(frame) is not None:
            candidate = None
            continue
        crop = _crop_norm(frame, BOX_DETAIL_TITLE)
        title_thumb = cv2.resize(crop, (120, 32))
        panel = cv2.resize(_crop_norm(frame, BOX_ECO_MISSIONS), (150, 96))
        bond = cv2.resize(_crop_norm(frame, BOX_STAR_BOND_BAR), (130, 24))

        # Fast settle confirmation: if frame 1 already read the new title via WinRT (~12ms) and
        # frame 2's title + mission + bond pixels match identically, return immediately with zero 2nd OCR!
        if candidate is not None:
            old_code, old_name, old_title, old_thumb, old_panel, old_bond = candidate
            if (cv2.absdiff(title_thumb, old_thumb).mean() < 2.2
                    and cv2.absdiff(panel, old_panel).mean() < 5.0
                    and cv2.absdiff(bond, old_bond).mean() < 4.5):
                if old_name or "?" in old_title or "？" in old_title:
                    return frame, old_title
                lock_crop = _crop_norm(frame, BOX_LOCK_HINT)
                lock_txt = ocr.recognize(lock_crop, scale=1.6).get("text", "")
                if _is_locked_hint_text(lock_txt):
                    return frame, old_title
                from ocr_core import enhance
                lock_txt_enh = ocr.recognize(enhance(lock_crop), scale=2.2).get("text", "")
                if _is_locked_hint_text(lock_txt_enh):
                    return frame, old_title

        read_crop_img = crop
        if candidate is None and since - started > 0.45:
            read_crop_img = cv2.convertScaleAbs(crop, alpha=1.35, beta=-40)
        title = ocr.recognize(read_crop_img, scale=1.6 if candidate is None else 1.9).get("text", "")
        code, name = parse_title_text(title)
        if not code or code == previous:
            candidate = None
            continue
        deadline = min(hard_limit, max(deadline, time.monotonic() + 0.80))
        candidate = code, name, title, title_thumb, panel, bond
    return None


# The expandable 图鉴选择 panel has its own grid, distinct from the initial 图志 list.
PANEL_PAGES = 9  # Default page count; dynamically extended if more page dots are detected.
_DETECTED_PANEL_PAGES = PANEL_PAGES
ROW_ORDER = (0, 2, 1)
ROW_Y = (494, 724, 954)
EXPAND_BUTTON = (2218 / 2560, 1275 / 1440)


def _panel_page(frame):
    """Read the white active-page pill only when the panel header is visible.

    Supports both the classic 9-page dot bar and dynamically expanded page counts
    (e.g. 10+ pages as the game adds more Kibos).
    """
    global _DETECTED_PANEL_PAGES
    title = _crop_norm(frame, (1200/2560, 229/1440, 1360/2560, 260/1440))
    if cv2.cvtColor(title, cv2.COLOR_BGR2GRAY).std() < 20:
        return None
    bar = _crop_norm(frame, (1080/2560, 1220/1440, 1480/2560, 1254/1440))
    gray = cv2.resize(cv2.cvtColor(bar, cv2.COLOR_BGR2GRAY), (400, 34))
    # Find bright active pill
    pill_stats = cv2.connectedComponentsWithStats((gray > 232).astype(np.uint8))[2]
    pill = None
    for x, y, width, height, _ in pill_stats[1:]:
        if 36 <= width <= 60 and 4 <= height <= 14 and abs(y + height / 2 - 16) <= 5:
            pill = (x, y, width, height)
            break
    if pill is None:
        return None
    px, py, pw, ph = pill
    pill_cx = px + pw / 2.0
    # Try counting all indicator elements (inactive dots + active pill) for dynamic page count
    all_stats = cv2.connectedComponentsWithStats((gray > 145).astype(np.uint8))[2]
    markers: list[tuple[float, bool]] = []
    for x, y, width, height, area in all_stats[1:]:
        if 4 <= height <= 14 and abs(y + height / 2 - 16) <= 5 and 4 <= width <= 60 and area >= 16:
            cx = x + width / 2.0
            is_pill = abs(cx - pill_cx) <= 12 and width >= 30
            markers.append((cx, is_pill))
    markers.sort(key=lambda m: m[0])
    if 6 <= len(markers) <= 20 and sum(1 for _, flag in markers if flag) == 1:
        _DETECTED_PANEL_PAGES = max(PANEL_PAGES, len(markers))
        for idx, (_, flag) in enumerate(markers):
            if flag:
                return idx
    # Fallback to calibrated 9-page coordinate formula (shifted +50px because crop starts at x=1080 vs 1130)
    index = (pill_cx - 105.5) / 15.35
    if abs(index - round(index)) < 0.35 and 0 <= round(index) < _DETECTED_PANEL_PAGES:
        return round(index)
    return None


def _panel_gray(frame):
    area = _crop_norm(frame, (0, 360/1440, 1, 1080/1440))
    return cv2.resize(cv2.cvtColor(area, cv2.COLOR_BGR2GRAY), (1280, 360), interpolation=cv2.INTER_AREA)


def _row_size(panel, row):
    cy = (ROW_Y[row] - 360) // 2
    for col in reversed(range(8)):
        cx = 264 + 106 * col
        if panel[cy-42:cy+42, cx-33:cx+33].std() >= 25:
            return col + 1
    return 0


def _wait_panel(cap, stop_flag, expected=None):
    deadline = time.monotonic() + 3.5
    since = time.monotonic()
    previous = None
    while not stop_flag.is_set():
        frame = _fresh_frame(cap, since, deadline, stop_flag)
        if frame is None:
            break
        since = time.monotonic()
        page = _panel_page(frame)
        if page is None or (expected is not None and page != expected):
            previous = None
            continue
        gray = _panel_gray(frame)
        if (previous is not None and previous[0] == page
                and cv2.absdiff(previous[1], gray).mean() < 3 and _row_size(gray, 0)):
            return page, gray
        previous = page, gray
    if stop_flag.is_set():
        raise InterruptedError
    target = "图鉴选择" if expected is None else f"图鉴选择第 {expected + 1} 页"
    raise RuntimeError(f"{target} 未停稳或页码未确认，已停止点击")


def _check_focus(cap, hwnd, stop_flag):
    if stop_flag.is_set():
        raise InterruptedError
    rect = visible_client(hwnd)
    if not rect or USER32.GetForegroundWindow() != hwnd:
        raise RuntimeError("游戏窗口失去焦点，已停止图鉴扫描")
    return cap.input_rect(rect)


def _tap_card(rect, x, y):
    _pointer_gesture(rect, x, x, y, steps=0, hold_before_release=0.05)


def _open_panel(cap, hwnd, stop_flag):
    rect = _check_focus(cap, hwnd, stop_flag)
    x, y = EXPAND_BUTTON
    _tap_card(rect, x, y)
    try:
        return _wait_panel(cap, stop_flag)
    except RuntimeError:
        latest = cap.wait_frame(timeout=0.5)
        if latest is None or _panel_page(latest) is not None:
            raise
        rect = _check_focus(cap, hwnd, stop_flag)
        click_client(rect, x * rect[2], y * rect[3])
        return _wait_panel(cap, stop_flag)


def _change_panel_page(cap, hwnd, stop_flag, page, direction):
    rect = _check_focus(cap, hwnd, stop_flag)
    start, end = (0.75, 0.25) if direction > 0 else (0.25, 0.75)
    _pointer_gesture(rect, start, end, 0.50, steps=14, hold_before_release=0.10)
    try:
        return _wait_panel(cap, stop_flag, page + direction)
    except RuntimeError:
        actual, panel = _wait_panel(cap, stop_flag)
        if actual == page + direction:
            return actual, panel
        # A missed gesture and an overshoot need opposite corrections.
        rect = _check_focus(cap, hwnd, stop_flag)
        delta = page + direction - actual
        if abs(delta) != 1:
            raise
        _pointer_gesture(rect, 0.5 + 0.22 * delta, 0.5 - 0.22 * delta, 0.50,
                         steps=18, hold_before_release=0.14)
        return _wait_panel(cap, stop_flag, page + direction)


def _row_origin(panel, row, count, frame):
    """Check selected portraits and determine where the row starts in the detail strip."""
    strip = _crop_norm(frame, BOX_BOTTOM_STRIP)
    gray = cv2.resize(cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY), (877, 112), interpolation=cv2.INTER_AREA)
    y = (ROW_Y[row] - 360) // 2
    offsets = []
    for col in range(min(count, 5)):
        x = 264 + 106 * col
        portrait = panel[y-20:y+36, x-28:x+28]
        if portrait.std() < 18:
            continue
        scores = cv2.matchTemplate(gray, portrait, cv2.TM_CCOEFF_NORMED)
        _, score, _, (left, _) = cv2.minMaxLoc(scores)
        if score >= 0.69:
            offset = (435 + 2 * (left + 28) - 221 * col) / 2560
            if 0.18 <= offset <= (0.245 if count == 8 else 0.85):
                offsets.append(offset)
    if not offsets:
        return None
    origin = float(np.median(offsets))
    if sum(abs(x - origin) < 0.012 for x in offsets) < min(3, count):
        return None
    return origin


def _select_row(cap, ocr, hwnd, stop_flag, panel, row, count, page):
    rect = _check_focus(cap, hwnd, stop_flag)
    _tap_card(rect, 528 / 2560, ROW_Y[row] / 1440)
    result = _read_changed_card(cap, ocr, None, stop_flag, 1.1)
    if result is None and not stop_flag.is_set():
        latest = cap.wait_frame(timeout=0.5)
        if latest is not None and _panel_page(latest) == page:
            _wait_panel(cap, stop_flag, page)
            rect = _check_focus(cap, hwnd, stop_flag)
            click_client(rect, 528 / 2560 * rect[2], ROW_Y[row] / 1440 * rect[3])
        result = _read_changed_card(cap, ocr, None, stop_flag, 2.2)
    if stop_flag.is_set():
        raise InterruptedError
    if result is not None:
        frame, title = result
        origin = _row_origin(panel, row, count, frame)
        if origin is not None:
            return (frame, title, origin), None

    # A slow title and an ignored tap look identical to the OCR reader.
    latest = cap.wait_frame(timeout=0.6)
    if latest is None:
        raise RuntimeError("未收到图鉴画面，已保留断点")
    if _panel_page(latest) is not None:
        _, stable = _wait_panel(cap, stop_flag, page)
        _log(f"panel still open page={page+1} row={row+1}")
        return None, stable
    origin = _row_origin(panel, row, count, latest)
    if origin is not None:
        if result is None:
            _log(f"retry strip first page={page+1} row={row+1} origin={origin:.3f}")
            rect = _check_focus(cap, hwnd, stop_flag)
            click_client(rect, origin * rect[2], STRIP_CARD_Y * rect[3])
        retry = _read_changed_card(cap, ocr, None, stop_flag, 1.4)
        if retry is not None:
            frame, title = retry
            origin = _row_origin(panel, row, count, frame)
            if origin is not None:
                return (frame, title, origin), None
    if stop_flag.is_set():
        raise InterruptedError
    latest = cap.wait_frame(timeout=0.6)
    if latest is None:
        raise RuntimeError("详情画面中断，已保留断点")
    if _panel_page(latest) is not None:
        _, stable = _wait_panel(cap, stop_flag, page)
    else:
        matched = _row_origin(panel, row, count, latest) is not None
        if not matched and _detect_codex_screen(latest, ocr)[0] != "detail":
            raise RuntimeError(f"第 {page+1} 页第 {row+1} 行画面无法定位，已保留断点")
        _log(f"row unconfirmed page={page+1} row={row+1} portraits={matched}")
        opened, stable = _open_panel(cap, hwnd, stop_flag)
        if opened != page:
            raise RuntimeError("重新展开后页码变化，已保留断点")
    return None, stable


def _scan_details(cap, ocr, hwnd, frame, mode, max_cards, skip_set, stop_flag, scanned):
    # Each OCR worker owns its own pipe. Only one detail image can be pending.
    detail_ocr = BoxOcrWorker()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            _walk_strip(cap, ocr, hwnd, frame, mode, max_cards, skip_set, stop_flag,
                        scanned, pool, detail_ocr)
    finally:
        detail_ocr.close()


def _walk_strip(cap, ocr, hwnd, frame, mode, max_cards, skip_set, stop_flag,
                scanned, pool, detail_ocr):
    catalog = _catalog_codes()
    snapshot = json.loads(os.environ["APTOOLS_SCAN_CHECKPOINT"]) if mode == "resume" else {}
    done = {int(slot): code for slot, code in snapshot.get("slots", {}).items()}
    seen = set(done.values())
    restored = len(seen)
    start_page = snapshot.get("startPage", 0)
    target_page = start_page
    if done:
        # Earlier OCR gaps should not send an interrupted scan back to page one.
        target_page = max(start_page, max(done) // 24)
        if target_page >= _DETECTED_PANEL_PAGES:
            target_page = max(0, _DETECTED_PANEL_PAGES - 1)
        if target_page < _DETECTED_PANEL_PAGES - 1 and all(
            slot in done for slot in range(target_page * 24, (target_page + 1) * 24)
        ):
            target_page += 1
        emit({"type": "status", "message": f"已恢复 {restored} 条，从第 {target_page+1} 页继续核对"})
    expanded = _panel_page(frame) is not None
    first = None
    initial = ""
    if not expanded:
        initial = ocr.recognize(_crop_norm(frame, BOX_DETAIL_TITLE), scale=1.6).get("text", "")
        first, first_name = parse_title_text(initial)
        if not first or not first_name:
            result = _read_changed_card(cap, ocr, None, stop_flag, 1.6)
            if result:
                frame, initial = result
                first, _ = parse_title_text(initial)
            elif not stop_flag.is_set():
                latest = cap.wait_frame(timeout=0.6)
                if latest is None:
                    raise RuntimeError("首张画面未加载，已保留上次断点")
                expanded = _panel_page(latest) is not None
                if not expanded:
                    kind, _ = _detect_codex_screen(latest, ocr)
                    if kind == "grid":
                        rect = _check_focus(cap, hwnd, stop_flag)
                        click_client(rect, GRID_FIRST_CARD[0] * rect[2], GRID_FIRST_CARD[1] * rect[3])
                        result = _read_changed_card(cap, ocr, None, stop_flag, 2.3)
                        if not result:
                            raise RuntimeError("首张二次打开失败，已保留上次断点")
                        frame, initial = result
                        first, _ = parse_title_text(initial)
                    elif kind == "detail":
                        # Re-enter through the verified panel if the title was unreadable.
                        first = None
                    else:
                        raise RuntimeError("未确认图鉴页面，已保留上次断点")

    pending = None
    unresolved = {}
    skipped_slots = set()
    skipped_codes: set[str] = set()
    catalog_set = set(catalog)

    def flush():
        nonlocal pending
        if pending is None:
            return
        code, name, position, future = pending
        pending = None
        item = future.result()
        if not item["unlocked"] and not item["lockedConfirmed"]:
            _log(f"unconfirmed title {code}")
            seen.discard(code)
            return
        item.pop("lockedConfirmed", None)
        u_key = position if position is not None else code
        if item["unlocked"] and (item["starBondCount"] is None or item["skillCasts"] is None):
            unresolved[u_key] = item
            seen.discard(code)
            _log(f"unresolved slot={position} code={code} skill={item['skillCasts']} bond={item['starBondCount']}")
            emit({"type": "status", "message": f"{code} 技能或星结未读清，待回查"})
            return
        unresolved.pop(u_key, None)
        if position is not None:
            done[position] = code
        scanned.append(item)
        payload = {
            "type": "item",
            "index": restored + len(scanned),
            "startPage": start_page,
            "item": item,
            "message": f"已扫描 {code} {name or '未解锁'} · 技能 {item['skillCasts']}/{item['targetCasts']} · "
                       + ("星结待复核" if item["starBondCount"] is None else f"星结 {item['starBondCount']}/{item['starBondTarget']}")
                       + (f" · 等级 {item['levelCurrent']}/{item['levelTarget']}" if item.get("levelTarget") else "")
                       + (f" · 潜能 {item['potentialCount']}/{item['potentialTarget']}" if item.get("potentialTarget") else ""),
        }
        if position is not None:
            payload["slot"] = position
        emit(payload)

    def record(image, title, position):
        nonlocal pending
        code, name = parse_title_text(title)
        if code in skip_set:
            if position is not None:
                skipped_slots.add(position)
            skipped_codes.add(code)
            return
        if not code or code in seen:
            return
        flush()
        seen.add(code)
        pending = code, name, position, pool.submit(inspect_detail_frame, image.copy(), detail_ocr, title_text=title)

    def record_locked_direct(code: str, position: int | None = None) -> None:
        """Zero-click record for a card proven locked via bottom-strip cyan badge ratio."""
        flush()
        if not code or code in seen:
            return
        seen.add(code)
        if position is not None:
            done[position] = code
        item = _make_locked_item(code)
        item.pop("lockedConfirmed", None)
        scanned.append(item)
        payload = {
            "type": "item",
            "index": restored + len(scanned),
            "startPage": start_page,
            "item": item,
            "message": f"已记录 {code}（底栏直判未解锁，免点击跳过）",
        }
        if position is not None:
            payload["slot"] = position
        emit(payload)
        _log(f"zero-click locked code={code} slot={position}")

    def confirm_row_first(cur_frame, cur_title, position):
        """Immediately record & flush the first card of each row while it is still on screen.

        Prevents 1-card HUD lag on row switches and retries in-place if the right-side
        mission/bond panel was still fading in after entering detail view or closing the row picker.
        """
        nonlocal frame, title
        record(cur_frame, cur_title, position)
        flush()
        if position in done or position in skipped_slots:
            return
        expected_code, _ = parse_title_text(cur_title)
        if not expected_code or expected_code in skip_set or expected_code in seen:
            return
        for wait_s in (0.28, 0.45):
            if stop_flag.is_set():
                return
            stop_flag.wait(wait_s)
            if stop_flag.is_set():
                return
            fresh = _fresh_frame(cap, time.monotonic() - 0.05, time.monotonic() + 0.9, stop_flag)
            if fresh is None:
                fresh = cap.wait_frame(timeout=0.5)
            if fresh is None or _panel_page(fresh) is not None:
                continue
            fresh_title = ocr.recognize(_crop_norm(fresh, BOX_DETAIL_TITLE), scale=1.7).get("text", "")
            fresh_code, fresh_name = parse_title_text(fresh_title)
            if fresh_code == expected_code and fresh_name:
                use_title = fresh_title
            elif not fresh_code:
                use_title = cur_title
            else:
                # Another card is already on screen; do not overwrite the row-first slot.
                if fresh_code != expected_code:
                    break
                use_title = cur_title
            _log(f"retry row-first slot={position} code={expected_code} wait={wait_s:.2f}s")
            record(fresh, use_title, position)
            flush()
            if position in done or position in skipped_slots:
                frame, title = fresh, use_title
                return

    if stop_flag.is_set():
        return
    reached_end = False
    page = 0
    panel = None
    try:
        expected_codes = catalog[start_page * 24:]
        # Fast Detail-Strip Continuous Sweep (absorbed from AzurAssistant):
        # Stay on detail view, drag bottom strip directly without 27x panel open/close animations,
        # zero-click skip locked & already-graduated cards, and fall back to panel only if anything is missed!
        if (
            not expanded
            and not done
            and mode != "resume"
            and first == "NO.1"
            and len(detect_bottom_strip_cards(frame)) >= 2
        ):
            title = initial
            confirm_row_first(frame, initial, 0)
            current, _ = parse_title_text(title)
            _log(f"fast-strip start first={current} recorded={0 in done}")
            no_progress_advances = 0
            consecutive_anomalies = 0
            strip_reached_end = False
            while not stop_flag.is_set() and len(seen) < max_cards:
                if _panel_page(frame) is not None:
                    break
                visible = read_visible_strip_cards(frame, ocr)
                if not visible:
                    consecutive_anomalies += 1
                    if consecutive_anomalies >= 2:
                        break
                    stop_flag.wait(0.18)
                    fresh = cap.wait_frame(timeout=0.5)
                    if fresh is not None:
                        frame = fresh
                    continue
                before_progress = len(seen) + len(skipped_codes)
                for card in visible:
                    if stop_flag.is_set() or len(seen) >= max_cards:
                        break
                    c_code = card.get("code")
                    if c_code and (c_code in seen or c_code in skipped_codes):
                        continue
                    if card["unlocked"] is False and _is_safe_zero_click_code(c_code, catalog_set, seen, skip_set):
                        record_locked_direct(c_code)
                        consecutive_anomalies = 0
                        continue
                    if (
                        c_code in skip_set
                        and card["unlocked"] is True
                        and _is_safe_zero_click_code(c_code, catalog_set, seen, skip_set)
                    ):
                        skipped_codes.add(c_code)
                        _log(f"zero-click skip graduated code={c_code}")
                        consecutive_anomalies = 0
                        continue
                    cx = min(max(card["centerX"], 0.185), 0.818)
                    clicked_ok = False
                    for attempt, timeout in enumerate((1.10, 2.40)):
                        rect = _check_focus(cap, hwnd, stop_flag)
                        if attempt:
                            click_client(rect, cx * rect[2], STRIP_CARD_Y * rect[3])
                        else:
                            _tap_card(rect, cx, STRIP_CARD_Y)
                        result = _read_changed_card(cap, ocr, current, stop_flag, timeout)
                        if result is None:
                            continue
                        frame, title = result
                        current, _ = parse_title_text(title)
                        if current in seen or current in skipped_codes:
                            clicked_ok = True
                            break
                        _log(f"fast-strip code={current} cx={cx:.3f} retry={attempt}")
                        record(frame, title, None)
                        clicked_ok = True
                        break
                    if clicked_ok:
                        consecutive_anomalies = 0
                    else:
                        consecutive_anomalies += 1
                        _log(f"fast-strip unconfirmed cx={cx:.3f} code_hint={c_code} anomalies={consecutive_anomalies}")
                        if consecutive_anomalies >= 2:
                            break
                flush()
                if consecutive_anomalies >= 2 or stop_flag.is_set() or len(seen) >= max_cards:
                    break
                if len(seen) + len(skipped_codes) > before_progress:
                    no_progress_advances = 0
                else:
                    no_progress_advances += 1
                    if no_progress_advances >= 2:
                        strip_reached_end = True
                        break
                moved, frame = _advance_bottom_strip(cap, ocr, hwnd, frame, stop_flag)
                if not moved:
                    no_progress_advances += 1
                    if no_progress_advances >= 2:
                        strip_reached_end = True
                        break
            missing_after_strip = [c for c in expected_codes if c not in seen and c not in skip_set]
            _log(
                f"fast-strip finished end={strip_reached_end} seen={len(seen)} "
                f"skipped={len(skipped_codes)} missing={len(missing_after_strip)} anomalies={consecutive_anomalies}"
            )
            if (
                stop_flag.is_set()
                or len(seen) >= max_cards
                or (strip_reached_end and not missing_after_strip and not unresolved)
            ):
                reached_end = strip_reached_end or (not missing_after_strip and bool(catalog))
                # Done without opening the panel at all!
                panel = None
                expected_codes = catalog[start_page * 24:]
                # Skip panel loop cleanly
                page = _DETECTED_PANEL_PAGES
            else:
                emit({"type": "status", "message": f"底栏直扫已核实 {len(seen)} 条，正在展开图鉴复核剩余缺漏..."})
                page, panel = _open_panel(cap, hwnd, stop_flag)

        if page < _DETECTED_PANEL_PAGES:
            if expanded:
                page, panel = _wait_panel(cap, stop_flag)
            elif panel is None and (first != "NO.1" or done):
                page, panel = _open_panel(cap, hwnd, stop_flag)
            if mode == "current_view":
                start_page = target_page = page
            expected_codes = catalog[start_page * 24:]
            deferred = {p for p in range(start_page, target_page)
                        if any(i not in done for i in range(p * 24, (p + 1) * 24))}
            def accounted(slot):
                return slot in done or slot in skipped_slots

            def destinations():
                p = target_page
                while p < _DETECTED_PANEL_PAGES:
                    yield p
                    p += 1
                if deferred:
                    emit({"type": "status", "message": "已到末页，回查未核实的卡位"})
                    yield from sorted(deferred, reverse=True)

            for destination in destinations():
                if len(seen) >= max_cards or stop_flag.is_set():
                    break
                if page != destination and panel is None:
                    opened, panel = _open_panel(cap, hwnd, stop_flag)
                    if opened != page:
                        raise RuntimeError("图鉴页码变化，已停止翻页")
                while page != destination:
                    direction = 1 if page < destination else -1
                    page, panel = _change_panel_page(cap, hwnd, stop_flag, page, direction)
                for row in ROW_ORDER:
                    if len(seen) >= max_cards or stop_flag.is_set():
                        break
                    base = page * 24 + row * 8
                    if all(accounted(base + slot) for slot in range(8)):
                        continue
                    if panel is None and page == 0 and row == 0 and not done and page not in deferred:
                        title, origin, count = initial, FIRST_CARD_X, 8
                    else:
                        if panel is None:
                            opened, panel = _open_panel(cap, hwnd, stop_flag)
                            if opened != page:
                                raise RuntimeError(f"展开后页码变化，预期第 {page+1} 页，实际第 {opened+1} 页")
                        count = _row_size(panel, row)
                        if not count:
                            _log(f"empty page={page+1} row={row+1}")
                            continue
                        if all(accounted(base + slot) for slot in range(count)):
                            continue
                        selected, panel = _select_row(cap, ocr, hwnd, stop_flag, panel, row, count, page)
                        if selected is None:
                            deferred.add(page)
                            emit({"type": "status", "message": f"第 {page+1} 页第 {row+1} 行未核实，先扫其他行"})
                            continue
                        frame, title, origin = selected
                    current, _ = parse_title_text(title)
                    if mode == "resume" and base in done and current != done[base]:
                        raise RuntimeError("当前行首张与保存的断点不符，请检查图鉴筛选后继续")
                    confirm_row_first(frame, title, base)
                    _log(f"page={page+1} row={row+1} count={count} first={current} origin={origin:.3f} recorded={base in done}")
                    row_strip_cards = read_visible_strip_cards(frame, ocr)
                    for slot in range(1, count):
                        if stop_flag.is_set() or len(seen) >= max_cards:
                            break
                        if accounted(base + slot):
                            continue
                        x_est = origin + slot * STRIP_CARD_STEP_X
                        if x_est > 0.85:
                            raise RuntimeError("卡片超出详情条，已停止点击")
                        matched_card = None
                        for sc in row_strip_cards:
                            if abs(sc["centerX"] - x_est) <= 0.032:
                                matched_card = sc
                                break
                        if matched_card is not None:
                            m_code = matched_card.get("code")
                            if m_code and m_code in seen:
                                done[base + slot] = m_code
                                continue
                            if (
                                matched_card["unlocked"] is False
                                and _is_safe_zero_click_code(m_code, catalog_set, seen, skip_set)
                            ):
                                record_locked_direct(m_code, base + slot)
                                continue
                            if (
                                m_code in skip_set
                                and matched_card["unlocked"] is True
                                and _is_safe_zero_click_code(m_code, catalog_set, seen, skip_set)
                            ):
                                skipped_slots.add(base + slot)
                                skipped_codes.add(m_code)
                                _log(f"zero-click skip graduated page={page+1} row={row+1} slot={slot+1} code={m_code}")
                                continue
                            x = min(max(matched_card["centerX"], 0.185), 0.818)
                        else:
                            x = min(x_est, 0.814)
                        for attempt, timeout in enumerate((1.10, 2.50)):
                            rect = _check_focus(cap, hwnd, stop_flag)
                            if attempt:
                                click_client(rect, x * rect[2], STRIP_CARD_Y * rect[3])
                            else:
                                _tap_card(rect, x, STRIP_CARD_Y)
                            result = _read_changed_card(cap, ocr, current, stop_flag, timeout)
                            if result is None:
                                continue
                            frame, title = result
                            current, _ = parse_title_text(title)
                            if current in seen:
                                _log(f"duplicate code={current} at slot={slot+1}, retry={attempt}")
                                continue
                            _log(f"page={page+1} row={row+1} slot={slot+1} code={current} retry={attempt}")
                            record(frame, title, base + slot)
                            break
                        else:
                            _log(f"unconfirmed page={page+1} row={row+1} slot={slot+1}")
                    flush()
                    if any(not accounted(base + slot) for slot in range(count)):
                        deferred.add(page)
                if reached_end or len(seen) >= max_cards or stop_flag.is_set():
                    break
            else:
                reached_end = True
    except InterruptedError:
        if not stop_flag.is_set():
            raise
    finally:
        flush()

    if stop_flag.is_set():
        emit({"type": "complete", "message": f"已暂停，已核实 {len(seen)} 条，可断点继续"})
        return
    # Save other fields without committing a slot checkpoint on an ambiguous bond.
    for item in unresolved.values():
        if item["codexNo"] not in seen:
            emit({"type": "item", "item": item, "startPage": start_page,
                  "message": f"{item['codexNo']} 部分字段待复核，已保留其他识别结果"})
    missing = [code for code in expected_codes if code not in seen and code not in skip_set]
    _log(f"end={reached_end} unverified={missing}")
    message = f"已核实 {len(seen)} 条奇波记录"
    if unresolved:
        message += f"，{len(unresolved)} 个卡位待复核"
    if missing:
        message += "，可断点继续"
        message += f"，{len(missing)} 个编号未核实（含可能未解锁）：" + "、".join(missing[:8])
        if len(missing) > 8:
            message += "等，详见 codex_scan.log"
    if not reached_end and (missing or not catalog):
        message += "，未确认到达末尾"
    if not catalog:
        message += "，缺少图鉴目录，无法核对完整性"
    emit({"type": "complete", "verified": bool(catalog and reached_end and not missing and not unresolved), "totalScanned": len(seen), "items": scanned, "message": message})


def run_scan(hwnd: int, mode: str, max_cards: int, skip_codes: set[str] | None = None) -> None:
    _log_init()
    skip_set: set[str] = {c.strip().upper() for c in (skip_codes or set()) if c.strip()}
    _log(f"start hwnd={hwnd} mode={mode} max_cards={max_cards} skip_count={len(skip_set)}")
    stop_flag = threading.Event()

    def report_uid(uid):
        expected = os.environ.get("APTOOLS_SCAN_UID")
        if expected and uid != expected:
            if mode == "resume":
                raise RuntimeError("当前游戏账号与断点账号不同，请切换到对应账号")
            skip_set.clear()
        emit({"type": "uid", "uid": uid})

    def stdin_watcher() -> None:
        try:
            for line in sys.stdin:
                if line.strip().upper() in ("STOP", "QUIT", "EXIT"):
                    stop_flag.set()
                    break
        except Exception:
            pass

    threading.Thread(target=stdin_watcher, daemon=True).start()

    rect = visible_client(hwnd)
    if not rect:
        emit({"type": "error", "message": "未找到可操作的游戏客户区，请先解除游戏最小化。"})
        return

    emit({"type": "status", "message": "正在聚焦《蓝色星原》游戏窗口..."})
    if not _bring_window_to_front(hwnd):
        emit({
            "type": "error",
            "message": "无法将游戏窗口切换到前台。若游戏以管理员权限运行，请确认 APtools 也以管理员身份启动。",
        })
        return

    ocr: BoxOcrWorker | None = None
    scanned: list[dict] = []

    try:
        ocr = BoxOcrWorker()
        with ContinuousWindowCapture(hwnd, content_only=True) as cap:
            frame = _grab_settled_frame(cap, wait_s=0.35)
            if frame is None:
                emit({"type": "error", "message": "未能捕获游戏画面，请检查游戏窗口是否处于可见状态。"})
                return

            detected_uid = detect_hud_uid(frame, ocr)
            if detected_uid:
                report_uid(detected_uid)

            if _panel_page(frame) is not None:
                screen_kind, codex_pos = "detail", ESC_CODEX_BTN
            else:
                screen_kind, codex_pos = _detect_codex_screen(frame, ocr)

            if mode in ("enter_and_scan", "update_scan", "resume"):
                # Step 0: If currently left inside 委托 sub-page (e.g. right after resource updater), back out first
                if screen_kind == "subpage":
                    emit({"type": "status", "message": "检测到当前处于其他系统子界面，正在返回主菜单..."})
                    for _ in range(3):
                        if stop_flag.is_set():
                            return
                        if USER32.GetForegroundWindow() != hwnd:
                            _bring_window_to_front(hwnd)
                        send_key("ESC")
                        time.sleep(0.9)
                        f = _grab_settled_frame(cap, wait_s=0.3)
                        if f is not None:
                            kind, pos = _detect_codex_screen(f, ocr)
                            frame = f
                            screen_kind, codex_pos = kind, pos
                            if screen_kind != "subpage":
                                break

                # Step A: If currently in open world, press ESC and wait until ESC menu is actually visible
                if screen_kind in ("world", "transition"):
                    emit({"type": "status", "message": "正在打开游戏 Esc 菜单..."})
                    for esc_try in range(2):
                        if stop_flag.is_set():
                            return
                        if USER32.GetForegroundWindow() != hwnd:
                            _bring_window_to_front(hwnd)
                        send_key("ESC")
                        deadline = time.monotonic() + 4.5
                        while time.monotonic() < deadline:
                            time.sleep(0.45)
                            f = cap.wait_frame(timeout=1.2)
                            if f is None:
                                continue
                            kind, pos = _detect_codex_screen(f, ocr)
                            if kind in ("menu", "grid", "detail"):
                                frame = f
                                screen_kind, codex_pos = kind, pos
                                break
                        if screen_kind in ("menu", "grid", "detail"):
                            break

                    if screen_kind not in ("menu", "grid", "detail"):
                        emit({
                            "type": "error",
                            "message": "未能打开游戏 Esc 菜单（可能处于剧情/加载界面，或游戏不响应后台按键）。请先手动打开 Esc 菜单或「星临图志」后再试。",
                        })
                        return

                # Step B: If on ESC menu, click「星临图志」and wait for grid view (non-black transition)
                if screen_kind == "menu":
                    if not detected_uid:
                        detected_uid = detect_hud_uid(frame, ocr)
                        if detected_uid:
                            report_uid(detected_uid)
                    emit({"type": "status", "message": "正在点击「星临图志」入口..."})
                    for click_try in range(2):
                        if stop_flag.is_set():
                            return
                        rect = _check_focus(cap, hwnd, stop_flag)
                        click_client(rect, codex_pos[0] * rect[2], codex_pos[1] * rect[3])
                        deadline = time.monotonic() + 5.5
                        while time.monotonic() < deadline:
                            time.sleep(0.50)
                            f = cap.wait_frame(timeout=1.2)
                            if f is None or _is_dark_transition(f):
                                continue
                            kind, pos = _detect_codex_screen(f, ocr)
                            if kind in ("grid", "detail"):
                                frame = f
                                screen_kind = kind
                                break
                        if screen_kind in ("grid", "detail"):
                            break
                        codex_pos = ESC_CODEX_BTN

                    if screen_kind not in ("grid", "detail"):
                        emit({
                            "type": "error",
                            "message": "点击「星临图志」后未检测到图志页面加载，请选择「我已打开星临图志，直接开始扫」后重试。",
                        })
                        return

                # Step C: On Grid view, wait for cards to fade in (~1.2s) then click NO.1 card
                if screen_kind == "grid":
                    emit({"type": "status", "message": "已进入「星临图志」，等待卡片渲染并打开 NO.1 详情..."})
                    time.sleep(1.0)
                    rect = _check_focus(cap, hwnd, stop_flag)
                    click_client(rect, GRID_FIRST_CARD[0] * rect[2], GRID_FIRST_CARD[1] * rect[3])
                    deadline = time.monotonic() + 5.5
                    entered_detail = False
                    while time.monotonic() < deadline:
                        time.sleep(0.45)
                        f = cap.wait_frame(timeout=1.2)
                        if f is None or _is_dark_transition(f):
                            continue
                        kind, _ = _detect_codex_screen(f, ocr)
                        if kind == "detail":
                            frame = f
                            entered_detail = True
                            break
                    if not entered_detail:
                        frame = _grab_settled_frame(cap, wait_s=0.6)
                        if frame is None or _is_dark_transition(frame):
                            emit({"type": "error", "message": "打开图志 NO.1 详情页超时。"})
                            return
            else:
                if screen_kind == "grid":
                    emit({"type": "status", "message": "当前处于图志列表，正在打开 NO.1 详情..."})
                    rect = _check_focus(cap, hwnd, stop_flag)
                    click_client(rect, GRID_FIRST_CARD[0] * rect[2], GRID_FIRST_CARD[1] * rect[3])
                    frame = _grab_settled_frame(cap, wait_s=1.2)
                    if frame is None:
                        emit({"type": "error", "message": "打开图志详情页超时。"})
                        return

            _scan_details(cap, ocr, hwnd, frame, mode, max_cards, skip_set, stop_flag, scanned)
    except InterruptedError:
        emit({"type": "complete", "message": "已暂停，可断点继续"})
    except Exception as exc:
        _log("EXCEPTION:\n" + traceback.format_exc())
        emit({"type": "error", "message": f"图志扫描异常：{exc}"})
    finally:
        _log(f"finish total_scanned={len(scanned)}")
        if ocr is not None:
            ocr.close()


def self_test_frames(frames_dir: Path) -> None:
    """Offline verification against recorded video frames."""
    ocr = BoxOcrWorker()
    targets = [
        "f_00175_005.8s.jpg",  # NO.1 小芽狐: skill 0/3, bond 5/5
        "f_00248_008.3s.jpg",  # NO.6 烈焰角牛: skill 0/3, bond 4/5 (还可获取1次数奖励)
        "f_00455_015.2s.jpg",  # NO.13 菜鸡: skill 25/50, bond 5/5
        "f_00490_016.4s.jpg",  # NO.13A 未解锁
        "f_00525_017.5s.jpg",  # NO.14 椒鸡: skill 3/10, bond 5/5
        "f_00735_024.5s.jpg",  # NO.21 火灵偶: skill 50/50, bond 5/5
    ]
    try:
        for fn in targets:
            p = frames_dir / fn
            if not p.is_file():
                continue
            frame = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                continue
            item = inspect_detail_frame(frame, ocr)
            print(fn, "->", json.dumps(item, ensure_ascii=False))
    finally:
        ocr.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hwnd", type=int, default=0)
    parser.add_argument(
        "--mode",
        choices=["enter_and_scan", "current_view", "update_scan", "resume", "self_test"],
        default="enter_and_scan",
    )
    parser.add_argument("--max-cards", type=int, default=260)
    parser.add_argument("--skip-codes", type=str, default="")
    parser.add_argument("--frames-dir", type=str, default="")
    args = parser.parse_args()

    if args.mode == "self_test":
        self_test_frames(Path(args.frames_dir))
        return

    hwnd = args.hwnd or find_game_window()
    if not hwnd:
        emit({"type": "error", "message": "未检测到游戏窗口（AzurPromilia），请先打开游戏并绑定窗口。"})
        return

    skip_codes = {c.strip().upper() for c in args.skip_codes.split(",") if c.strip()}
    run_scan(hwnd, args.mode, args.max_cards, skip_codes=skip_codes)


if __name__ == "__main__":
    main()
