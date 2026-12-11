#!/usr/bin/env python3
"""
APtools 「星临图志」自动扫描采集器（奇波图鉴助手）
基于游戏界面（2560x1440 录制标定，归一化自适应 1920x1080 等任意 16:9 分辨率）：
  1. 支持自动按 ESC -> 点击「星临图志」-> 点击「NO.1」进入详情页，或从当前图志页面直接开始扫描；
  2. 逐张识别左侧编号/名称（NO.x 名称）及未解锁状态；
  3. 识别右侧面板「生态记录」中的主动战斗技能释放次数（如 0/3、3/10、25/50、50次已完成）
     与底部「星结奖励」完成次数（星结奖励已全部领取完成 => 5/5；还可获取 X 次数奖励 => 5-X / 5）；
  4. 自动点击下方横排图鉴条或滚轮/拖拽向右翻页，逐条实时通过 stdout JSON 回传结果并支持随时停止。
"""

from __future__ import annotations

import argparse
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
STRIP_HOVER_POS = (0.5200, 0.8820)   # 详情页底部奇波卡片条中心
STRIP_CARD_Y = 0.8820
STRIP_CARD_STEP_X = 221.0 / 2560.0   # 底部每张卡片固定间距 (~0.08633)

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
BOX_GRID_CHECK = (0.080, 0.870, 0.260, 0.945)        # 网格界面底栏「显示奇波加成」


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


def _mouse_wheel_at(rect: tuple[int, int, int, int], norm_x: float, norm_y: float, delta: int) -> None:
    left, top, w, h = rect
    sx = int(round(left + norm_x * w))
    sy = int(round(top + norm_y * h))
    vx = USER32.GetSystemMetrics(76)
    vy = USER32.GetSystemMetrics(77)
    vw = max(1, USER32.GetSystemMetrics(78))
    vh = max(1, USER32.GetSystemMetrics(79))
    nx = int(round((sx - vx) * 65535 / max(1, vw - 1)))
    ny = int(round((sy - vy) * 65535 / max(1, vh - 1)))
    move = _Input(0, _InputUnion(mi=_MouseInput(nx, ny, 0, 0xC001, 0, 0)))
    wheel = _Input(0, _InputUnion(mi=_MouseInput(0, 0, wt.DWORD(delta & 0xFFFFFFFF), 0x0800, 0, 0)))
    send_input(move)
    time.sleep(0.05)
    send_input(wheel)


def _drag_horizontal(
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
    time.sleep(0.05)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0002, 0, 0))))  # LEFTDOWN
    time.sleep(0.03)
    for i in range(1, steps + 1):
        t = i / steps
        ax, ay = to_abs(x_from + (x_to - x_from) * t, norm_y)
        send_input(_Input(0, _InputUnion(mi=_MouseInput(ax, ay, 0, 0xC001, 0, 0))))
        time.sleep(0.020)
    # Pause before releasing mouse button to kill UI scroll-view inertia/momentum
    if hold_before_release > 0:
        time.sleep(hold_before_release)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0004, 0, 0))))  # LEFTUP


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
    m = re.search(r"NO[.\-·\s]*(\d+[A-Z]?)", s)
    if m:
        return f"NO.{m.group(1)}"
    # Fallback when 'NO' prefix got clipped (e.g., '. 1 小芽狐' or '9 河狸大师')
    m2 = re.match(r"^[.\-·,，]*(\d{1,3}[A-Z]?)(?=[\u4e00-\u9fff])", s)
    if m2:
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


def parse_star_bond_bar(text: str, crop_bgr: np.ndarray) -> tuple[int, int, bool]:
    """
    解析底部星结状态条：
      - 「星结奖励已全部领取完成」 / 绿底 => 5 / 5 (completed=True)
      - 「还可获取 X 次数奖励」 => max(0, 5 - X) / 5
    """
    compact = re.sub(r"\s+", "", text or "")
    if "全部领取" in compact or "领取完成" in compact or "已全部" in compact:
        return 5, 5, True

    m_rem = re.search(r"还可获取[^\d]*(\d+)", compact)
    if m_rem:
        rem = max(0, min(5, int(m_rem.group(1))))
        done = max(0, 5 - rem)
        return done, 5, done >= 5

    m_ratio = re.search(r"(\d+)\s*[/／|]\s*5", compact)
    if m_ratio:
        done = max(0, min(5, int(m_ratio.group(1))))
        return done, 5, done >= 5

    # Pixel hue fallback on the pill body (green ~75 vs amber ~22 in OpenCV HSV)
    hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
    green_mask = (hsv[:, :, 0] >= 55) & (hsv[:, :, 0] <= 95) & (hsv[:, :, 1] >= 40)
    amber_mask = (hsv[:, :, 0] >= 12) & (hsv[:, :, 0] <= 34) & (hsv[:, :, 1] >= 55)
    if int(green_mask.sum()) > int(amber_mask.sum()) * 2 and int(green_mask.sum()) > 800:
        return 5, 5, True
    return 0, 5, False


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
) -> tuple[int, int, int]:
    """
    解析「生态记录」中的主动战斗技能任务：
    返回 (skill_casts, mission_stage_target, final_goal=50)
    """
    # Prefer high-res Row 1 crop, fallback to full missions box
    for src in (row1_text, full_missions_text):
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
                return 0, 50, 50
            # For lower stage (e.g. 3次 / 10次) where OCR missed `0/3`, assume 0 of stage_target
            return 0, stage_target, 50
    return 0, 50, 50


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


def inspect_detail_frame(
    frame: np.ndarray,
    ocr: BoxOcrWorker,
    fallback_code: str | None = None,
) -> dict:
    title_crop = _crop_norm(frame, BOX_DETAIL_TITLE)
    title_res = ocr.recognize(title_crop, scale=1.5)
    codex_no, name = parse_title_text(title_res.get("text", ""), fallback_code=fallback_code)

    lock_crop = _crop_norm(frame, BOX_LOCK_HINT)
    lock_txt = re.sub(r"\s+", "", ocr.recognize(lock_crop, scale=1.4).get("text", ""))
    is_locked = "解锁该条目" in lock_txt or "相遇解锁" in lock_txt

    if is_locked and not name:
        return {
            "codexNo": codex_no or "",
            "name": name,
            "unlocked": False,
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

    rank_txt = ocr.recognize(_crop_norm(frame, BOX_RANK_HEADER), scale=1.4).get("text", "")
    rank_label = parse_rank_label(rank_txt)

    res_factor = max(1.0, 2560.0 / max(960, frame.shape[1]))
    row1_bgr = _crop_norm(frame, BOX_SKILL_ROW1)
    row1_txt = ocr.recognize(row1_bgr, scale=2.0 * res_factor).get("text", "")
    full_eco_txt = ocr.recognize(_crop_norm(frame, BOX_ECO_MISSIONS), scale=1.5 * res_factor).get("text", "")
    skill_casts, skill_stage_target, goal_casts = parse_skill_mission(row1_txt, full_eco_txt, row1_bgr)

    row2_bgr = _crop_norm(frame, BOX_LEVEL_ROW2)
    row2_txt = ocr.recognize(row2_bgr, scale=2.4 * res_factor).get("text", "")
    row2_num = ocr.recognize(_crop_norm(frame, BOX_LEVEL_NUM), scale=3.0 * res_factor).get("text", "")
    level_cur, level_target = parse_level_mission(row2_txt, row2_num, row2_bgr)

    row3_bgr = _crop_norm(frame, BOX_POTENTIAL_ROW3)
    row3_txt = ocr.recognize(row3_bgr, scale=2.4 * res_factor).get("text", "")
    row3_num = ocr.recognize(_crop_norm(frame, BOX_POTENTIAL_NUM), scale=3.0 * res_factor).get("text", "")
    pot_cur, pot_target, pot_rank = parse_potential_mission(row3_txt, row3_num, row3_bgr)

    bond_bgr = _crop_norm(frame, BOX_STAR_BOND_BAR)
    bond_txt = ocr.recognize(bond_bgr, scale=1.8 * res_factor).get("text", "")
    star_done, star_target, _ = parse_star_bond_bar(bond_txt, bond_bgr)

    unlocked = bool(name) and not is_locked
    return {
        "codexNo": codex_no or "",
        "name": name,
        "unlocked": unlocked,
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


def _find_active_card_x(
    frame: np.ndarray,
    cards: list[tuple[str, float]],
    current_code: str | None,
    hint_x: float | None = None,
) -> float | None:
    # 1. Exact codexNo match in OCR strip cards (most accurate when visible)
    if current_code:
        for code, cx_norm in cards:
            if code == current_code and 0.175 <= cx_norm <= 0.850:
                return cx_norm

    # 2. Rim-only gold selection border detection (top 26% + bottom 26% of strip,
    #    avoiding portraits in the middle while tolerating vertical padding) with a 1-card-wide matched filter.
    strip_crop = _crop_norm(frame, BOX_BOTTOM_STRIP)
    sh, sw = strip_crop.shape[:2]
    if sh >= 12 and sw >= 40:
        hsv = cv2.cvtColor(strip_crop, cv2.COLOR_BGR2HSV)
        rim_h = max(6, int(round(sh * 0.26)))
        rim_top = hsv[:rim_h, :]
        rim_bot = hsv[sh - rim_h:, :]
        gold_top = (
            (rim_top[:, :, 0] >= 12)
            & (rim_top[:, :, 0] <= 34)
            & (rim_top[:, :, 1] >= 70)
            & (rim_top[:, :, 2] >= 155)
        )
        gold_bot = (
            (rim_bot[:, :, 0] >= 12)
            & (rim_bot[:, :, 0] <= 34)
            & (rim_bot[:, :, 1] >= 70)
            & (rim_bot[:, :, 2] >= 155)
        )
        col_signal = (gold_top.sum(axis=0) + gold_bot.sum(axis=0)).astype(np.float32)
        w_span = BOX_BOTTOM_STRIP[2] - BOX_BOTTOM_STRIP[0]
        win = max(12, int(round((STRIP_CARD_STEP_X * 0.82 / w_span) * sw)))
        if win < sw:
            kernel = np.ones(win, dtype=np.float32)
            conv = np.convolve(col_signal, kernel, mode="valid")
            best_idx = int(np.argmax(conv))
            best_val = float(conv[best_idx])
            if best_val >= max(12.0, win * 0.18):
                center_in_crop = best_idx + win * 0.5
                return BOX_BOTTOM_STRIP[0] + (center_in_crop / float(sw)) * w_span

    # 3. Fallback to last known clicked x position when strip has not scrolled
    if hint_x is not None and 0.175 <= hint_x <= 0.850:
        return hint_x
    # 4. At the very beginning (NO.1), the first card sits at the left edge of the strip
    if current_code == "NO.1":
        return 0.215
    return None


def _crop_active_card_template(strip_crop: np.ndarray, cur_cx_norm: float) -> np.ndarray | None:
    """截取当前选中卡片的模板，用于翻页后通过模板匹配精确定位其新位置（避免漏扫）。"""
    sh, sw = strip_crop.shape[:2]
    w_span = BOX_BOTTOM_STRIP[2] - BOX_BOTTOM_STRIP[0]
    rel_cx = (cur_cx_norm - BOX_BOTTOM_STRIP[0]) / max(1e-6, w_span)
    cx_px = int(round(rel_cx * sw))
    half_w = max(14, int(round((STRIP_CARD_STEP_X * 0.40 / w_span) * sw)))
    x1 = max(0, cx_px - half_w)
    x2 = min(sw, cx_px + half_w)
    if x2 - x1 < 20 or sh < 20:
        return None
    # Trim 8% top/bottom margin so slight vertical jitter won't hurt template score
    y1 = max(0, int(round(sh * 0.06)))
    y2 = min(sh, int(round(sh * 0.94)))
    return strip_crop[y1:y2, x1:x2].copy()


def _locate_template_x(strip_after: np.ndarray, template: np.ndarray | None) -> tuple[float | None, float]:
    if template is None:
        return None, 0.0
    sh, sw = strip_after.shape[:2]
    th, tw = template.shape[:2]
    if th >= sh or tw >= sw or tw < 16:
        return None, 0.0
    res = cv2.matchTemplate(strip_after, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if max_val < 0.70:
        return None, float(max_val)
    center_px = float(max_loc[0]) + tw * 0.5
    w_span = BOX_BOTTOM_STRIP[2] - BOX_BOTTOM_STRIP[0]
    cx_norm = BOX_BOTTOM_STRIP[0] + (center_px / max(1.0, float(sw))) * w_span
    return cx_norm, float(max_val)


def _detail_page_changed(
    prev_frame: np.ndarray,
    next_frame: np.ndarray,
    prev_code: str | None,
    next_code: str | None,
) -> bool:
    # When both OCR codes are available, trust them directly (3D background motion can skew pixel diff)
    if prev_code and next_code:
        return next_code != prev_code
    prev_title = _crop_norm(prev_frame, BOX_DETAIL_TITLE)
    next_title = _crop_norm(next_frame, BOX_DETAIL_TITLE)
    if prev_title.shape == next_title.shape:
        diff = float(np.mean(cv2.absdiff(prev_title, next_title)))
        if diff >= 8.0:
            return True
    return False


def _click_and_verify_step(
    cap: ContinuousWindowCapture,
    ocr: BoxOcrWorker,
    hwnd: int,
    rect: tuple[int, int, int, int],
    click_x_norm: float,
    prev_frame: np.ndarray,
    prev_code: str | None,
    allow_nudge_retry: bool = True,
) -> tuple[bool, np.ndarray | None, str | None, float]:
    """点击指定横坐标的卡片，验证详情页确实切换；若未切换（例如未解锁卡片不可点）最多微调重试一次，绝不原地死循环。"""
    click_x = max(0.180, min(0.848, click_x_norm))
    cur_rect = visible_client(hwnd) or rect
    click_client(cur_rect, click_x * cur_rect[2], STRIP_CARD_Y * cur_rect[3])
    cand_frame = _grab_settled_frame(cap, wait_s=0.68)
    if cand_frame is None:
        return False, None, None, click_x
    cand_code = normalize_codex_code(
        ocr.recognize(_crop_norm(cand_frame, BOX_DETAIL_TITLE), scale=1.6).get("text", "")
    )
    if _detail_page_changed(prev_frame, cand_frame, prev_code, cand_code):
        return True, cand_frame, cand_code, click_x

    if not allow_nudge_retry:
        return False, cand_frame, cand_code, click_x

    # Retry once slightly to the right/lower in case first click landed on card gap
    retry_x = min(0.848, click_x + STRIP_CARD_STEP_X * 0.20)
    cur_rect = visible_client(hwnd) or rect
    click_client(cur_rect, retry_x * cur_rect[2], (STRIP_CARD_Y + 0.012) * cur_rect[3])
    cand_frame2 = _grab_settled_frame(cap, wait_s=0.68)
    if cand_frame2 is None:
        return False, cand_frame, cand_code, retry_x
    cand_code2 = normalize_codex_code(
        ocr.recognize(_crop_norm(cand_frame2, BOX_DETAIL_TITLE), scale=1.6).get("text", "")
    )
    if _detail_page_changed(prev_frame, cand_frame2, prev_code, cand_code2):
        return True, cand_frame2, cand_code2, retry_x
    return False, cand_frame2, cand_code2, retry_x


def _strip_moved(prev_strip: np.ndarray, next_strip: np.ndarray) -> bool:
    if prev_strip.shape != next_strip.shape:
        return True
    diff = cv2.absdiff(prev_strip, next_strip)
    return float(np.mean(diff)) >= 2.8


def run_scan(hwnd: int, mode: str, max_cards: int, skip_codes: set[str] | None = None) -> None:
    _log_init()
    skip_set: set[str] = {c.strip().upper() for c in (skip_codes or set()) if c.strip()}
    _log(f"start hwnd={hwnd} mode={mode} max_cards={max_cards} skip_count={len(skip_set)}")
    stop_flag = threading.Event()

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
    visited_codes: set[str] = set()

    try:
        ocr = BoxOcrWorker()
        with ContinuousWindowCapture(hwnd) as cap:
            frame = _grab_settled_frame(cap, wait_s=0.35)
            if frame is None:
                emit({"type": "error", "message": "未能捕获游戏画面，请检查游戏窗口是否处于可见状态。"})
                return

            detected_uid = detect_hud_uid(frame, ocr)
            if detected_uid:
                emit({"type": "uid", "uid": detected_uid})

            screen_kind, codex_pos = _detect_codex_screen(frame, ocr)

            if mode in ("enter_and_scan", "update_scan"):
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
                            emit({"type": "uid", "uid": detected_uid})
                    emit({"type": "status", "message": "正在点击「星临图志」入口..."})
                    for click_try in range(2):
                        if stop_flag.is_set():
                            return
                        rect = visible_client(hwnd) or rect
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
                    rect = visible_client(hwnd) or rect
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
                    rect = visible_client(hwnd) or rect
                    click_client(rect, GRID_FIRST_CARD[0] * rect[2], GRID_FIRST_CARD[1] * rect[3])
                    frame = _grab_settled_frame(cap, wait_s=1.2)
                    if frame is None:
                        emit({"type": "error", "message": "打开图志详情页超时。"})
                        return

            visited_order: list[str] = []
            pending_code: str | None = None
            last_active_x: float | None = None
            consecutive_already_visited = 0

            for idx in range(max_cards):
                if stop_flag.is_set():
                    emit({"type": "status", "message": f"已暂停扫描，已保存 {len(scanned)} 条图鉴数据"})
                    break

                if frame is None:
                    break

                item = inspect_detail_frame(frame, ocr, fallback_code=pending_code)
                current_code = item.get("codexNo") or ""
                code_key = current_code or f"IDX-{idx + 1}"

                already_seen = bool(current_code and current_code in visited_codes)
                if already_seen:
                    consecutive_already_visited += 1
                    if consecutive_already_visited >= 6:
                        emit({"type": "status", "message": f"底部奇波条已无更多未扫描条目，共采集 {len(scanned)} 条"})
                        break
                else:
                    consecutive_already_visited = 0
                    if current_code:
                        visited_codes.add(current_code)
                        visited_order.append(current_code)
                    scanned.append(item)
                    emit({
                        "type": "item",
                        "index": len(scanned),
                        "item": item,
                        "message": (
                            f"已扫描 {code_key} {item['name'] or '未解锁'} · "
                            f"技能 {item['skillCasts']}/{item['targetCasts']} · "
                            f"星结 {item['starBondCount']}/{item['starBondTarget']}"
                            + (
                                f" · 等级 {item['levelCurrent']}/{item['levelTarget']}"
                                if item.get("levelTarget", 0) > 0
                                else ""
                            )
                            + (
                                f" · 潜能 {item['potentialCount']}/{item['potentialTarget']}"
                                if item.get("potentialTarget", 0) > 0
                                else ""
                            )
                        ),
                    })

                if stop_flag.is_set():
                    emit({"type": "status", "message": f"已暂停扫描，已保存 {len(scanned)} 条图鉴数据"})
                    break

                # Locate current active card on bottom strip
                strip_crop = _crop_norm(frame, BOX_BOTTOM_STRIP)
                strip_res = ocr.recognize(strip_crop, scale=1.5)
                cards = parse_bottom_strip_cards(strip_res.get("lines", []), strip_crop.shape[1])
                cur_cx = _find_active_card_x(frame, cards, current_code or None, hint_x=last_active_x)
                _log(
                    f"idx={idx} code={current_code} cur_cx={cur_cx} hint={last_active_x} "
                    f"cards={[(c, round(x, 3)) for c, x in cards]}"
                )

                # Step 1: Strictly advance slot-by-slot (+1, +2, +3...) to skip locked/unclickable cards
                # without jumping over unlocked cards or triggering unnecessary drags.
                stepped_in_view = False
                if cur_cx is not None:
                    slot_offset = 1
                    while (cur_cx + slot_offset * STRIP_CARD_STEP_X) <= 0.835 and slot_offset <= 6:
                        if stop_flag.is_set():
                            break
                        slot_x = cur_cx + slot_offset * STRIP_CARD_STEP_X
                        # Only snap to an OCR card if it sits right at this exact slot (within ±0.024)
                        expected_next_code: str | None = None
                        for code, cx_norm in cards:
                            if abs(cx_norm - slot_x) <= 0.024 and code != current_code:
                                slot_x = cx_norm
                                expected_next_code = code
                                break

                        if expected_next_code and expected_next_code.upper() in skip_set:
                            _log(f"  skip completed {expected_next_code} at slot +{slot_offset} (x={slot_x:.3f})")
                            visited_codes.add(expected_next_code)
                            slot_offset += 1
                            continue

                        ok, cand_frame, cand_code, clicked_x = _click_and_verify_step(
                            cap,
                            ocr,
                            hwnd,
                            rect,
                            slot_x,
                            frame,
                            current_code or None,
                            allow_nudge_retry=(slot_offset == 1),
                        )
                        if ok and cand_frame is not None:
                            pending_code = cand_code or expected_next_code
                            last_active_x = clicked_x
                            frame = cand_frame
                            stepped_in_view = True
                            break
                        _log(f"  slot +{slot_offset} at x={slot_x:.3f} did not switch (likely locked), probing next slot")
                        slot_offset += 1

                if stepped_in_view:
                    continue

                # Step 2: Controlled zero-inertia scroll left (~3.5 cards) + template/anchor alignment.
                # Supports up to 6 scroll pages so even long stretches of locked cards won't prematurely stop the scan.
                active_tpl = _crop_active_card_template(strip_crop, cur_cx) if cur_cx is not None else None
                prev_strip_for_scroll = strip_crop
                advanced = False
                stalled_scrolls = 0

                for scroll_try in range(6):
                    if stop_flag.is_set():
                        break
                    rect = visible_client(hwnd) or rect
                    if scroll_try < 4:
                        _drag_horizontal(rect, 0.68, 0.36, STRIP_CARD_Y, steps=18, hold_before_release=0.18)
                    elif scroll_try == 4:
                        _drag_horizontal(rect, 0.72, 0.34, STRIP_CARD_Y, steps=18, hold_before_release=0.18)
                    else:
                        _mouse_wheel_at(rect, STRIP_HOVER_POS[0], STRIP_HOVER_POS[1], -240)

                    time.sleep(0.45)
                    after_scroll = cap.wait_frame(timeout=2.0)
                    if after_scroll is None:
                        continue

                    strip_after = _crop_norm(after_scroll, BOX_BOTTOM_STRIP)
                    moved = _strip_moved(prev_strip_for_scroll, strip_after)

                    if not moved:
                        stalled_scrolls += 1
                        # Strip hit the right boundary; probe any remaining right-edge slots once before stopping
                        if cur_cx is not None and stalled_scrolls == 1:
                            edge_offset = 1
                            while (cur_cx + edge_offset * STRIP_CARD_STEP_X) <= 0.855 and edge_offset <= 4:
                                ok, cand_frame, cand_code, clicked_x = _click_and_verify_step(
                                    cap,
                                    ocr,
                                    hwnd,
                                    rect,
                                    cur_cx + edge_offset * STRIP_CARD_STEP_X,
                                    frame,
                                    current_code or None,
                                    allow_nudge_retry=False,
                                )
                                if ok and cand_frame is not None:
                                    pending_code = cand_code
                                    last_active_x = clicked_x
                                    frame = cand_frame
                                    advanced = True
                                    break
                                edge_offset += 1
                            if advanced:
                                break
                        if stalled_scrolls >= 2:
                            _log("  strip stopped moving twice -> reached true end of codex")
                            break
                        continue

                    stalled_scrolls = 0
                    prev_strip_for_scroll = strip_after
                    cards_after = parse_bottom_strip_cards(
                        ocr.recognize(strip_after, scale=1.5).get("lines", []),
                        strip_after.shape[1],
                    )

                    # Anchor A: Template-match our previously active card to find its exact new x
                    anchor_x, tpl_score = _locate_template_x(strip_after, active_tpl)
                    anchor_offset_slots = 1

                    # Anchor B: OCR match of current_code or recent visited codes
                    if anchor_x is None and visited_order:
                        recent_tail = visited_order[-3:]
                        for dist_from_last, vcode in enumerate(reversed(recent_tail), start=1):
                            for code, cx_norm in cards_after:
                                if code == vcode and 0.170 <= cx_norm <= 0.840:
                                    anchor_x = cx_norm
                                    anchor_offset_slots = dist_from_last
                                    break
                            if anchor_x is not None:
                                break

                    # Anchor C: Overshoot protection — only on first scroll_try if anchor scrolled off left edge
                    if anchor_x is None and active_tpl is not None and scroll_try == 0:
                        _drag_horizontal(rect, 0.34, 0.56, STRIP_CARD_Y, steps=14, hold_before_release=0.18)
                        time.sleep(0.42)
                        back_frame = cap.wait_frame(timeout=2.0)
                        if back_frame is not None:
                            strip_back = _crop_norm(back_frame, BOX_BOTTOM_STRIP)
                            anchor_x, tpl_score = _locate_template_x(strip_back, active_tpl)
                            anchor_offset_slots = 1
                            cards_after = parse_bottom_strip_cards(
                                ocr.recognize(strip_back, scale=1.5).get("lines", []),
                                strip_back.shape[1],
                            )
                            if anchor_x is None and visited_order:
                                for dist_from_last, vcode in enumerate(reversed(visited_order[-3:]), start=1):
                                    for code, cx_norm in cards_after:
                                        if code == vcode and 0.170 <= cx_norm <= 0.840:
                                            anchor_x = cx_norm
                                            anchor_offset_slots = dist_from_last
                                            break
                                    if anchor_x is not None:
                                        break
                            prev_strip_for_scroll = strip_back

                    # Probe slots strictly rightward from anchor (+0, +1, +2...) to skip any locked cards cleanly
                    probe_xs: list[tuple[float, str | None]] = []
                    if anchor_x is not None:
                        extra = 0
                        while True:
                            cand_x = anchor_x + (anchor_offset_slots + extra) * STRIP_CARD_STEP_X
                            if cand_x > 0.848 or extra > 6:
                                break
                            if cand_x >= 0.180:
                                snapped_x = cand_x
                                snapped_code: str | None = None
                                for code, cx_norm in cards_after:
                                    if abs(cx_norm - cand_x) <= 0.024 and code != current_code:
                                        snapped_x = cx_norm
                                        snapped_code = code
                                        break
                                probe_xs.append((snapped_x, snapped_code))
                            extra += 1
                    else:
                        # No anchor visible (e.g. scrolled past a long block of locked cards):
                        # scan visible slots from left to right (preferring unvisited OCR cards first)
                        for code, cx_norm in cards_after:
                            if code not in visited_codes and 0.180 <= cx_norm <= 0.840:
                                probe_xs.append((cx_norm, code))
                        if not probe_xs:
                            # Fallback fixed grid sweep across the visible strip
                            x_scan = 0.260
                            while x_scan <= 0.835:
                                probe_xs.append((x_scan, None))
                                x_scan += STRIP_CARD_STEP_X

                    for p_idx, (px, pcode) in enumerate(probe_xs):
                        if stop_flag.is_set():
                            break
                        if pcode and pcode.upper() in skip_set:
                            _log(f"  skip completed {pcode} after scroll (x={px:.3f})")
                            visited_codes.add(pcode)
                            continue
                        ok, cand_frame, cand_code, clicked_x = _click_and_verify_step(
                            cap,
                            ocr,
                            hwnd,
                            rect,
                            px,
                            frame,
                            current_code or None,
                            allow_nudge_retry=(p_idx == 0),
                        )
                        if ok and cand_frame is not None:
                            pending_code = cand_code or pcode
                            last_active_x = clicked_x
                            frame = cand_frame
                            advanced = True
                            break
                    if advanced:
                        break
                    _log(f"  scroll_try={scroll_try} had no clickable unlocked card (anchor_x={anchor_x}), scrolling further")

                if not advanced:
                    if stop_flag.is_set():
                        emit({"type": "status", "message": f"已暂停扫描，已保存 {len(scanned)} 条图鉴数据"})
                    else:
                        emit({"type": "status", "message": f"已到达图志末尾，共采集 {len(scanned)} 条奇波记录"})
                    break

            emit({
                "type": "complete",
                "totalScanned": len(scanned),
                "items": scanned,
                "message": f"星临图志扫描完成，共读取 {len(scanned)} 条奇波记录",
            })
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
        choices=["enter_and_scan", "current_view", "update_scan", "self_test"],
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
