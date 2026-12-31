"""APtools 全自动奇波对决 & 万能 XXXm 追踪跑路引擎（实录 1080p 精校版）。

基于实录完整闭环（任意 16:9 分辨率归一化自适应，无需为每个 NPC 录路线）：
  1. AUTO_PICK_NPC（可选，默认开启）：大世界按 M 打开冒险地图 → 点左下角「奇波对决」(0.059, 0.804)
     → 自动扫描当前段位左侧 NPC 列表，跳过已有绿色对勾 ✓ 的已通关 NPC，点选未通关 NPC 并点击「传送」(0.871, 0.926)
     （传送后游戏会自动把该 NPC 设为追踪目标）；若当前段位全绿勾，自动切下一段位标签；
  2. TRACK_APPROACH：落地后识别画面中的「XXXm」追踪标（或靠近提示「[F] 奇波对决·xxx」），
     远距离（>35m）自动上飞行坐骑转向+升降直奔目标，≤18m 自动落地靠近，停滞 2.6s 自动后退+爬升绕障；
     若传送落地即在 NPC 附近（游戏自动停止追踪、不显示米数），原地 360° 环视寻找头顶「对决」图标并径直走近按 F；
  3. DIALOGUE_AND_SETUP：按 F 进入奇波对决 → 难度页自动勾选未通关难度（跳过绿勾）并点「确认」(0.500, 0.912)
     → 阵容 VS 页点「开始对决」(0.500, 0.943) → 首发页点「选择首发奇波」(0.500, 0.930)；
  4. DUEL_ARENA：进入对决竞技场后（顶部蓝/红血条 + 倒计时），进场立即并在之后每隔 5 秒自动识别并点击
     底部手牌上的「👍 推荐」卡片，随后按下数字键 1；
  5. SETTLEMENT：识别「再次挑战 / 退出挑战」结算页后点击「退出挑战」(0.892, 0.941)，
     连续模式下返回大世界立刻自动开地图找下一位未通关 NPC！
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Callable

import cv2
import numpy as np

_ENGINE_DIR = Path(__file__).resolve().parent
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))
_ROOT_DIR = _ENGINE_DIR.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from engine.automation.core.duel_roster import COUNTS, valid_slot
from engine.automation.core.runtime_guard import FailureScreenshotStore, ForegroundInterruptionGuard
from engine.automation.core.turn_calibration import TurnCalibrationStore
from engine.automation.perception.nav_vision import DistanceMarker, DistanceMarkerReader, InteractDetector

# Calibrated normalized coordinates (1920x1080 real recording -> resolution-independent 0..1)
ADV_MAP_DUEL_ICON = (114.0 / 1920.0, 868.0 / 1080.0)    # 冒险地图左下角「奇波对决」圆标
ADV_MAP_WORLD_BTN = (0.942, 0.942)                       # 冒险地图右下角「世界地图」按钮
DUEL_MAP_TELEPORT_BTN = (0.871, 0.926)                   # 奇波对决地图右下角「传送」按钮
DUEL_MAP_NPC_X = 0.125                                   # 左侧 NPC 列表点击 X
DUEL_MAP_NPC_Y0 = 0.155                                  # 第 1 个 NPC 中心 Y
DUEL_MAP_NPC_STEP_Y = 0.0668                             # 相邻 NPC 行间距
DUEL_MAP_TIER_X = 0.036                                  # 最左侧段位标签 X
DUEL_MAP_TIER_YS = tuple(0.1551 + i * 0.0745 for i in range(9))  # 1080p 实测 9 档位精准间距

REGION_LABELS: dict[str, str] = {
    "fls": "弗利斯城邦",
    "xysg": "新芽山谷",
    "xll": "夏露露村",
    "current": "当前地图",
}
REGION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "fls": ("弗利斯城邦", "弗利斯", "城邦"),
    "xysg": ("新芽山谷", "新芽", "山谷"),
    "xll": ("夏露露村", "夏露露"),
}
WORLD_MAP_FALLBACK_POS: dict[str, tuple[float, float]] = {
    "xysg": (0.493, 0.466),
    "fls": (0.600, 0.674),
    "xll": (0.380, 0.420),
}

DIFF_EASY_POS = (0.431, 0.500)                           # I 简单难度卡片
DIFF_NORMAL_POS = (0.567, 0.500)                         # II 普通难度卡片
DIFF_CONFIRM_BTN = (0.500, 0.912)                        # 难度页底部黄色「确认」

VS_START_BTN = (0.500, 0.943)                            # VS 阵容页底部黄色「开始对决」
STARTER_CARD1_POS = (0.207, 0.765)                       # 首发选择第 1 张卡
STARTER_CONFIRM_BTN = (0.500, 0.930)                     # 底部「选择首发奇波」

ARENA_HAND_XS = (0.68, 0.60, 0.52, 0.44, 0.36, 0.30)
ARENA_HAND_Y = 0.885
ARENA_RECOMMEND_INTERVAL_SEC = 5.0                      # 每隔 5 秒点推荐卡 + 按数字键 1

SETTLEMENT_EXIT_BTN = (0.892, 0.941)                     # 结算页右下角「退出挑战」

# Normalized OCR ROIs
ROI_TOP_LEFT_TITLE = (0.01, 0.01, 0.16, 0.08)
ROI_MAP_REGION_TITLE = (0.38, 0.01, 0.62, 0.085)         # 地图顶部居中区域名（弗利斯城邦 / 新芽山谷 / 夏露露村）
ROI_WORLD_MAP_BTN = (0.85, 0.85, 0.995, 0.995)           # 冒险地图右下角「世界地图」
ROI_DUEL_MAP_TELEPORT = (0.75, 0.88, 0.99, 0.97)
ROI_DIFF_CONFIRM = (0.36, 0.87, 0.64, 0.96)
ROI_DIFF_CARDS = (0.35, 0.42, 0.66, 0.60)
ROI_VS_START = (0.36, 0.90, 0.64, 0.98)
ROI_STARTER_BTN = (0.36, 0.89, 0.64, 0.97)
ROI_ARENA_TIMER = (0.45, 0.01, 0.55, 0.09)
ROI_ARENA_RECOMMEND = (0.18, 0.71, 0.84, 0.88)           # 底部手牌上方「👍 推荐」胶囊区域
ROI_SETTLEMENT_BTNS = (0.68, 0.90, 0.97, 0.98)
ROI_NPC_PROMPT = (0.55, 0.49, 0.78, 0.57)
HEAD_BADGE_TEMPLATE_PATH = _ENGINE_DIR / "markers" / "kibo-duel-head-badge.png"
RECOMMEND_PILL_TEMPLATE_PATH = _ENGINE_DIR / "markers" / "kibo-duel-recommend-pill.png"


@dataclass(frozen=True)
class KiboDuelOptions:
    region: str = "fls"         # "fls" | "xysg" | "xll" | "current"
    use_fly: bool = True
    arrival_mode: str = "duel"  # "duel" | "interact" | "stop"
    continuous: bool = True
    auto_pick_npc: bool = True


@dataclass(frozen=True)
class MarkerSteering:
    dx: int
    hold_w: bool
    sprint: bool
    hold_space: bool
    hold_ctrl: bool
    want_fly: bool
    arrived: bool


def parse_kibo_duel_options(raw_task_id: str) -> KiboDuelOptions:
    """Parse ``kibo_duel:region=fls:move=fly:arrival=duel:continuous=1:autopick=1`` into options."""
    region = "fls"
    use_fly = True
    arrival_mode = "duel"
    continuous = True
    auto_pick_npc = True
    parts = str(raw_task_id or "").split(":")[1:]
    for part in parts:
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip().lower()
        v = v.strip().lower()
        if k in ("region", "map"):
            if v in ("fls", "弗利斯", "弗里斯", "弗利斯城邦", "弗里斯城堡"):
                region = "fls"
            elif v in ("xysg", "新芽", "新芽山谷"):
                region = "xysg"
            elif v in ("xll", "夏露露", "夏露露村"):
                region = "xll"
            elif v in ("current", "auto", "cur", "当前"):
                region = "current"
        elif k == "move":
            use_fly = v != "ground"
        elif k == "arrival" and v in ("duel", "interact", "stop"):
            arrival_mode = v
        elif k == "continuous":
            continuous = v not in ("0", "false", "no", "off")
        elif k in ("autopick", "auto_pick"):
            auto_pick_npc = v not in ("0", "false", "no", "off")
    return KiboDuelOptions(
        region=region,
        use_fly=use_fly,
        arrival_mode=arrival_mode,
        continuous=continuous,
        auto_pick_npc=auto_pick_npc,
    )


def _crop_norm(frame: np.ndarray, roi: tuple[float, float, float, float]) -> np.ndarray:
    h, w = frame.shape[:2]
    x0 = max(0, min(w - 1, int(round(roi[0] * w))))
    y0 = max(0, min(h - 1, int(round(roi[1] * h))))
    x1 = max(x0 + 1, min(w, int(round(roi[2] * w))))
    y1 = max(y0 + 1, min(h, int(round(roi[3] * h))))
    return frame[y0:y1, x0:x1]


_HEAD_BADGE_CACHE: tuple[np.ndarray, np.ndarray] | None = None


def _load_head_badge_template() -> tuple[np.ndarray, np.ndarray] | None:
    global _HEAD_BADGE_CACHE
    if _HEAD_BADGE_CACHE is not None:
        return _HEAD_BADGE_CACHE
    if not HEAD_BADGE_TEMPLATE_PATH.is_file():
        return None
    buf = np.fromfile(str(HEAD_BADGE_TEMPLATE_PATH), dtype=np.uint8)
    bgra = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
    if bgra is None or bgra.ndim != 3 or bgra.shape[2] < 4:
        return None
    _HEAD_BADGE_CACHE = (bgra[:, :, :3].copy(), bgra[:, :, 3].copy())
    return _HEAD_BADGE_CACHE


def detect_duel_head_badge(
    frame: np.ndarray,
    *,
    threshold: float = 0.66,
) -> tuple[float, float, float] | None:
    """Detect the floating circular duel-cards icon above a nearby unbeaten NPC.

    Returns ``(score, norm_x, norm_y)`` or ``None``.
    """
    tmpl = _load_head_badge_template()
    if tmpl is None or frame is None or frame.ndim != 3 or frame.shape[0] < 180:
        return None
    t_bgr_raw, t_msk_raw = tmpl
    h, w = frame.shape[:2]
    # Normalize scale against 1080p template height so it matches at 720p/1080p/1440p/4K
    res_scale = h / 1080.0
    x0, y0 = int(0.10 * w), int(0.14 * h)
    x1, y1 = int(0.90 * w), int(0.62 * h)
    search = frame[y0:y1, x0:x1]
    if search.size == 0:
        return None
    ph, pw = t_bgr_raw.shape[:2]
    best: tuple[float, float, float] | None = None
    for sc in (0.50, 0.65, 0.82, 1.00, 1.22, 1.50, 1.85):
        eff = sc * res_scale
        tw = max(14, int(round(pw * eff)))
        th = max(14, int(round(ph * eff)))
        if th >= search.shape[0] or tw >= search.shape[1]:
            continue
        interp = cv2.INTER_AREA if eff < 1.0 else cv2.INTER_LINEAR
        t_bgr = cv2.resize(t_bgr_raw, (tw, th), interpolation=interp)
        t_msk = cv2.resize(t_msk_raw, (tw, th), interpolation=cv2.INTER_NEAREST)
        res = cv2.matchTemplate(search, t_bgr, cv2.TM_CCOEFF_NORMED, mask=t_msk)
        res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
        _, mx, _, loc = cv2.minMaxLoc(res)
        score = float(mx)
        if best is None or score > best[0]:
            cx = (x0 + loc[0] + tw * 0.5) / w
            cy = (y0 + loc[1] + th * 0.5) / h
            best = (score, cx, cy)
    if best is None or best[0] < threshold:
        return None
    return best


_RECOMMEND_PILL_CACHE: tuple[np.ndarray, np.ndarray] | None = None
_RECOMMEND_ROTATED_CACHE: dict[int, list[tuple[float, np.ndarray, np.ndarray]]] = {}


def _load_recommend_pill_template() -> tuple[np.ndarray, np.ndarray] | None:
    global _RECOMMEND_PILL_CACHE
    if _RECOMMEND_PILL_CACHE is not None:
        return _RECOMMEND_PILL_CACHE
    if not RECOMMEND_PILL_TEMPLATE_PATH.is_file():
        return None
    buf = np.fromfile(str(RECOMMEND_PILL_TEMPLATE_PATH), dtype=np.uint8)
    bgra = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
    if bgra is None or bgra.ndim != 3 or bgra.shape[2] < 4:
        return None
    _RECOMMEND_PILL_CACHE = (bgra[:, :, :3].copy(), bgra[:, :, 3].copy())
    return _RECOMMEND_PILL_CACHE


def _rotated_recommend_templates(frame_h: int) -> list[tuple[float, np.ndarray, np.ndarray]]:
    cached = _RECOMMEND_ROTATED_CACHE.get(frame_h)
    if cached is not None:
        return cached
    tmpl = _load_recommend_pill_template()
    if tmpl is None:
        return []
    t_bgr_raw, t_msk_raw = tmpl
    res_scale = frame_h / 1080.0
    tw = max(24, int(round(t_bgr_raw.shape[1] * res_scale)))
    th = max(10, int(round(t_bgr_raw.shape[0] * res_scale)))
    interp = cv2.INTER_AREA if res_scale < 1.0 else cv2.INTER_LINEAR
    core = cv2.resize(t_bgr_raw, (tw, th), interpolation=interp)
    mask = cv2.resize(t_msk_raw, (tw, th), interpolation=cv2.INTER_NEAREST)
    pad = max(8, int(round(12 * res_scale)))
    b_pad = cv2.copyMakeBorder(core, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    m_pad = cv2.copyMakeBorder(mask, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)
    out: list[tuple[float, np.ndarray, np.ndarray]] = []
    for ang in (-16.0, -8.0, 0.0, 8.0, 16.0):
        M = cv2.getRotationMatrix2D((b_pad.shape[1] * 0.5, b_pad.shape[0] * 0.5), ang, 1.0)
        tb = cv2.warpAffine(b_pad, M, (b_pad.shape[1], b_pad.shape[0]), flags=cv2.INTER_LINEAR)
        tm = cv2.warpAffine(m_pad, M, (m_pad.shape[1], m_pad.shape[0]), flags=cv2.INTER_NEAREST)
        ys_m, xs_m = np.where(tm > 0)
        if ys_m.size == 0 or xs_m.size == 0:
            continue
        out.append((
            ang,
            tb[int(ys_m.min()):int(ys_m.max()) + 1, int(xs_m.min()):int(xs_m.max()) + 1].copy(),
            tm[int(ys_m.min()):int(ys_m.max()) + 1, int(xs_m.min()):int(xs_m.max()) + 1].copy(),
        ))
    if len(_RECOMMEND_ROTATED_CACHE) > 4:
        _RECOMMEND_ROTATED_CACHE.clear()
    _RECOMMEND_ROTATED_CACHE[frame_h] = out
    return out


def find_recommended_card(
    frame: np.ndarray,
    ocr: Any | None = None,
    *,
    threshold: float = 0.62,
) -> tuple[float, float, str] | None:
    """Locate the recommended Kibo card in the duel arena via the ``👍 推荐`` pill above the hand.

    Primary: resolution-normalized multi-angle masked template match (handles tilted fanned cards
    across left/center/right slots in ~5 ms). Secondary: OCR fallback if ``ocr`` is provided.
    Returns ``(click_norm_x, click_norm_y, source)`` pointing directly onto the card below the pill.
    """
    if frame is None or frame.ndim != 3 or frame.shape[0] < 180:
        return None
    h, w = frame.shape[:2]
    x0 = max(0, int(round(ROI_ARENA_RECOMMEND[0] * w)))
    y0 = max(0, int(round(ROI_ARENA_RECOMMEND[1] * h)))
    x1 = min(w, int(round(ROI_ARENA_RECOMMEND[2] * w)))
    y1 = min(h, int(round(ROI_ARENA_RECOMMEND[3] * h)))
    roi = frame[y0:y1, x0:x1]
    if roi.size == 0:
        return None

    best: tuple[float, float, float, float] | None = None
    for ang, tb, tm in _rotated_recommend_templates(h):
        if tb.shape[0] >= roi.shape[0] or tb.shape[1] >= roi.shape[1]:
            continue
        res = cv2.matchTemplate(roi, tb, cv2.TM_CCOEFF_NORMED, mask=tm)
        res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
        _, mx, _, loc = cv2.minMaxLoc(res)
        score = float(mx)
        if best is None or score > best[0]:
            cx = (x0 + loc[0] + tb.shape[1] * 0.5) / w
            cy = (y0 + loc[1] + tb.shape[0] * 0.5) / h
            best = (score, cx, cy, ang)
    if best is not None and best[0] >= threshold:
        score, cx, cy, ang = best
        # Pill tilts along the card fan; follow its downward normal onto the card body below
        card_x = min(0.78, max(0.22, cx + 0.08 * math.sin(math.radians(ang))))
        card_y = min(0.93, max(0.84, cy + 0.115))
        return card_x, card_y, f"pill({score:.2f})"

    if ocr is not None:
        ch, cw = roi.shape[:2]
        res = ocr.recognize(roi, scale=1.6)
        for ln in res.get("lines") or []:
            txt = re.sub(r"\s+", "", str(ln.get("text") or ""))
            if "推荐" in txt:
                lx = (float(ln.get("x", 0)) + float(ln.get("w", 0)) * 0.5) / max(1, cw)
                cx = ROI_ARENA_RECOMMEND[0] + lx * (ROI_ARENA_RECOMMEND[2] - ROI_ARENA_RECOMMEND[0])
                card_x = min(0.78, max(0.22, cx - 0.015))
                return card_x, ARENA_HAND_Y, "ocr_recommend"
    return None


def _green_check_ratio(patch_bgr: np.ndarray) -> float:
    if patch_bgr is None or patch_bgr.size == 0:
        return 0.0
    hsv = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 0] >= 42) & (hsv[:, :, 0] <= 98)
        & (hsv[:, :, 1] >= 70)
        & (hsv[:, :, 2] >= 75)
    )
    return float(mask.mean())


def detect_map_region(frame: np.ndarray, ocr: Any) -> str | None:
    """Read the top-center map title (``弗利斯城邦`` / ``新芽山谷`` / ``夏露露村``)."""
    if frame is None or frame.ndim != 3 or ocr is None:
        return None
    txt = re.sub(r"\s+", "", str(ocr.recognize(_crop_norm(frame, ROI_MAP_REGION_TITLE), scale=1.4).get("text") or ""))
    for reg, kws in REGION_KEYWORDS.items():
        if any(k in txt for k in kws):
            return reg
    return None


def find_world_map_region_click(
    frame: np.ndarray,
    ocr: Any,
    target_region: str,
) -> tuple[float, float, str] | None:
    """Locate ``target_region`` on the World Map via OCR, with calibrated fallback when World Map is confirmed."""
    if frame is None or frame.ndim != 3 or ocr is None:
        return None
    kws = REGION_KEYWORDS.get(target_region)
    if not kws:
        return None
    roi = (0.05, 0.10, 0.95, 0.90)
    crop = _crop_norm(frame, roi)
    if crop.size == 0:
        return None
    ch, cw = crop.shape[:2]
    res = ocr.recognize(crop, scale=1.15)
    lines = res.get("lines") or []
    other_kws = [kw for reg, ks in REGION_KEYWORDS.items() if reg != target_region for kw in ks]
    saw_other = False
    for ln in lines:
        txt = re.sub(r"\s+", "", str(ln.get("text") or ""))
        if any(k in txt for k in kws):
            lx = (float(ln.get("x", 0)) + float(ln.get("w", 0)) * 0.5) / max(1, cw)
            ly = (float(ln.get("y", 0)) + float(ln.get("h", 0)) * 0.5) / max(1, ch)
            return (
                roi[0] + lx * (roi[2] - roi[0]),
                roi[1] + ly * (roi[3] - roi[1]),
                f"ocr:{txt}",
            )
        if any(k in txt for k in other_kws):
            saw_other = True
    if saw_other and target_region in WORLD_MAP_FALLBACK_POS:
        fx, fy = WORLD_MAP_FALLBACK_POS[target_region]
        return fx, fy, "world_fallback"
    return None


def detect_duel_map_tiers(frame: np.ndarray) -> list[dict[str, Any]]:
    """Inspect the 9 left-rail tier icons on the Kibo Duel map (selected orange glow vs locked 🔒)."""
    if frame is None or frame.ndim != 3 or frame.shape[0] < 180:
        return []
    h, w = frame.shape[:2]
    tiers: list[dict[str, Any]] = []
    x0, x1 = int(0.014 * w), int(0.058 * w)
    for idx, ny in enumerate(DUEL_MAP_TIER_YS):
        y0, y1 = max(0, int((ny - 0.028) * h)), min(h, int((ny + 0.028) * h))
        patch = frame[y0:y1, x0:x1]
        if patch.size == 0:
            break
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        orange_r = float(((hsv[:, :, 0] >= 8) & (hsv[:, :, 0] <= 26) & (hsv[:, :, 1] >= 100) & (hsv[:, :, 2] >= 160)).mean())
        bright_r = float(((hsv[:, :, 2] >= 210) & (hsv[:, :, 1] <= 50)).mean())
        selected = orange_r >= 0.12
        locked = (not selected) and (bright_r < 0.042)
        tiers.append({
            "tier": idx,
            "x": DUEL_MAP_TIER_X,
            "y": round(ny, 4),
            "selected": selected,
            "locked": locked,
            "orangeRatio": round(orange_r, 4),
            "brightWhite": round(bright_r, 4),
        })
    return tiers


def detect_duel_map_npcs(frame: np.ndarray) -> list[dict[str, Any]]:
    """Detect visible NPC rows on the Kibo Duel map sidebar and whether each has a green ✓.

    Calibrated on 1920x1080 real recording:
    - Existing cards have warm paper ratio ~0.86 (empty slots ~0.02);
    - Beaten NPCs have top-right green checkmark ratio >= 0.014 (unbeaten <= 0.0007).
    """
    if frame is None or frame.ndim != 3 or frame.shape[0] < 180:
        return []
    h, w = frame.shape[:2]
    rows: list[dict[str, Any]] = []
    for idx in range(7):
        ny = DUEL_MAP_NPC_Y0 + idx * DUEL_MAP_NPC_STEP_Y
        if ny + 0.025 > 0.95:
            break
        bg = frame[int((ny - 0.020) * h):int((ny + 0.020) * h), int(0.115 * w):int(0.172 * w)]
        if bg.size == 0:
            break
        hsv_bg = cv2.cvtColor(bg, cv2.COLOR_BGR2HSV)
        paper_ratio = float(((hsv_bg[:, :, 2] >= 175) & (hsv_bg[:, :, 1] <= 65)).mean())
        if paper_ratio < 0.35:
            break
        chk = frame[int((ny - 0.022) * h):int((ny - 0.002) * h), int(0.157 * w):int(0.171 * w)]
        green_ratio = _green_check_ratio(chk)
        rows.append({
            "slot": idx,
            "x": DUEL_MAP_NPC_X,
            "y": round(ny, 4),
            "paperRatio": round(paper_ratio, 4),
            "greenRatio": round(green_ratio, 4),
            "beaten": green_ratio >= 0.015,
        })
    return rows


def pick_difficulty_card(frame: np.ndarray) -> tuple[float, float, str]:
    """Choose the unbeaten difficulty card on the I/II selection screen (prefers unbeaten II)."""
    if frame is None or frame.ndim != 3:
        return DIFF_NORMAL_POS[0], DIFF_NORMAL_POS[1], "II 普通难度"
    h, w = frame.shape[:2]
    y0, y1 = int(0.65 * h), int(0.71 * h)
    easy_chk = frame[y0:y1, int((DIFF_EASY_POS[0] - 0.025) * w):int((DIFF_EASY_POS[0] + 0.025) * w)]
    norm_chk = frame[y0:y1, int((DIFF_NORMAL_POS[0] - 0.025) * w):int((DIFF_NORMAL_POS[0] + 0.025) * w)]
    easy_beaten = _green_check_ratio(easy_chk) >= 0.006
    norm_beaten = _green_check_ratio(norm_chk) >= 0.006
    if not norm_beaten and easy_beaten:
        return DIFF_NORMAL_POS[0], DIFF_NORMAL_POS[1], "II 普通难度"
    if not easy_beaten:
        return DIFF_EASY_POS[0], DIFF_EASY_POS[1], "I 简单难度"
    return DIFF_NORMAL_POS[0], DIFF_NORMAL_POS[1], "II 普通难度"


def is_duel_arena_frame(frame: np.ndarray, ocr: Any | None = None) -> tuple[bool, int | None]:
    """Detect live Kibo Duel arena via top blue/red team HP bars + center countdown timer."""
    if frame is None or frame.ndim != 3 or frame.shape[0] < 180:
        return False, None
    h, w = frame.shape[:2]
    left_bar = cv2.cvtColor(frame[int(0.022 * h):int(0.042 * h), int(0.18 * w):int(0.42 * w)], cv2.COLOR_BGR2HSV)
    right_bar = cv2.cvtColor(frame[int(0.022 * h):int(0.042 * h), int(0.58 * w):int(0.82 * w)], cv2.COLOR_BGR2HSV)
    blue_r = float(((left_bar[:, :, 0] >= 95) & (left_bar[:, :, 0] <= 125) & (left_bar[:, :, 1] >= 120) & (left_bar[:, :, 2] >= 120)).mean())
    red_r = float((((right_bar[:, :, 0] <= 16) | (right_bar[:, :, 0] >= 165)) & (right_bar[:, :, 1] >= 120) & (right_bar[:, :, 2] >= 120)).mean())
    if blue_r < 0.06 or red_r < 0.04:
        return False, None
    if ocr is None:
        return True, None
    txt = re.sub(r"\s+", "", ocr.recognize(_crop_norm(frame, ROI_ARENA_TIMER), scale=1.4).get("text", ""))
    m = re.search(r"(\d{1,3})", txt)
    if m and 1 <= int(m.group(1)) <= 300:
        return True, int(m.group(1))
    # Even if timer momentarily animates, strong blue+red top bars confirm arena
    return (blue_r >= 0.10 and red_r >= 0.06), None


def classify_duel_screen(frame: np.ndarray, ocr: Any) -> tuple[str, dict[str, Any]]:
    """Classify the exact Kibo Duel workflow screen using pixel checks + targeted ROI OCR.

    Returns ``(screen_kind, info)`` where ``screen_kind`` is one of:
    ``"duel_arena"`` | ``"settlement"`` | ``"starter_select"`` | ``"vs_lineup"`` |
    ``"difficulty_select"`` | ``"duel_map"`` | ``"adventure_map"`` | ``"npc_prompt"`` |
    ``"loading"`` | ``"overworld"``.
    """
    if frame is None or frame.size == 0:
        return "loading", {}
    h, w = frame.shape[:2]
    center = frame[int(h * 0.2):int(h * 0.8), int(w * 0.2):int(w * 0.8)]
    if float(center.mean()) < 16.0:
        return "loading", {}

    # 1. Fast pixel-first check for live duel arena (zero extra OCR when not in arena)
    in_arena, timer = is_duel_arena_frame(frame, ocr)
    if in_arena:
        return "duel_arena", {"timer": timer}

    def ocr_compact(roi: tuple[float, float, float, float]) -> str:
        return re.sub(r"\s+", "", ocr.recognize(_crop_norm(frame, roi), scale=1.4).get("text", ""))

    # 2. Settlement screen (退出挑战 / 再次挑战)
    settle_txt = ocr_compact(ROI_SETTLEMENT_BTNS)
    if "退出挑战" in settle_txt or "再次挑战" in settle_txt:
        return "settlement", {"text": settle_txt}

    # 3. Bottom-center action buttons: starter select / VS lineup / difficulty confirm
    starter_txt = ocr_compact(ROI_STARTER_BTN)
    if "首发" in starter_txt or "选择首" in starter_txt:
        return "starter_select", {"text": starter_txt}
    if "对决" in starter_txt or "开始对" in starter_txt:
        return "vs_lineup", {"text": starter_txt}
    diff_btn_txt = ocr_compact(ROI_DIFF_CONFIRM)
    if "确认" in diff_btn_txt:
        diff_cards_txt = ocr_compact(ROI_DIFF_CARDS)
        if any(k in diff_cards_txt for k in ("简单", "普通", "困难", "难度")):
            return "difficulty_select", {"text": diff_cards_txt}

    # 4. Top-left title: 奇波对决 map vs 冒险地图 (also confirm duel_map via sidebar NPC cards + 传送)
    tl_txt = ocr_compact(ROI_TOP_LEFT_TITLE)
    if "冒险地图" in tl_txt or "地图" in tl_txt:
        return "adventure_map", {"title": tl_txt}
    tp_txt = ocr_compact(ROI_DUEL_MAP_TELEPORT)
    if "奇波" in tl_txt or "对决" in tl_txt or ("传送" in tp_txt and len(detect_duel_map_npcs(frame)) >= 1):
        return "duel_map", {"hasTeleport": "传送" in tp_txt, "title": tl_txt}

    # 5. Overworld [F] NPC prompt (奇波对决·xxx)
    prompt_txt = ocr_compact(ROI_NPC_PROMPT)
    if "奇波对决" in prompt_txt or "对决" in prompt_txt:
        return "npc_prompt", {"text": prompt_txt}

    return "overworld", {}


def compute_marker_steering(
    marker: DistanceMarker,
    *,
    use_fly: bool,
    currently_flying: bool,
    arrive_meters: int = 7,
    fly_engage_meters: int = 35,
    fly_land_meters: int = 18,
) -> MarkerSteering:
    """Pure closed-loop visual servoing controller from a floating ``XXXm`` marker."""
    if marker.meters <= arrive_meters:
        return MarkerSteering(
            dx=0, hold_w=False, sprint=False,
            hold_space=False, hold_ctrl=False,
            want_fly=False, arrived=True,
        )

    err_x = float(marker.norm_x) - 0.50
    if abs(err_x) <= 0.045:
        dx = 0
    else:
        dx = int(round(err_x * 640.0))
        dx = max(-260, min(260, dx))

    if not use_fly:
        want_fly = False
    elif currently_flying:
        want_fly = marker.meters > fly_land_meters
    else:
        want_fly = marker.meters > fly_engage_meters

    hold_space = bool(currently_flying and marker.norm_y < 0.34)
    hold_ctrl = bool(currently_flying and marker.norm_y > 0.62)
    hold_w = abs(err_x) < 0.34
    sprint = bool(hold_w and marker.meters > 16 and abs(err_x) < 0.18)
    return MarkerSteering(
        dx=dx,
        hold_w=hold_w,
        sprint=sprint,
        hold_space=hold_space,
        hold_ctrl=hold_ctrl,
        want_fly=want_fly,
        arrived=False,
    )


def _read_distance_marker(frame: np.ndarray, ocr: Any, reader: DistanceMarkerReader) -> DistanceMarker | None:
    """Read floating XXXm marker via BoxOcrWorker."""
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = reader.roi
    rx0, ry0 = max(0, int(x0 * w)), max(0, int(y0 * h))
    rx1, ry1 = min(w, int(x1 * w)), min(h, int(y1 * h))
    crop = frame[ry0:ry1, rx0:rx1]
    if crop.size == 0:
        return None
    scale = 1.0 if w >= 1920 else 1.35
    res = ocr.recognize(crop, scale=scale)
    lines = res.get("lines") or []
    return reader.from_lines(lines, crop.shape[1], crop.shape[0])


def _drag_norm(rect: tuple[int, int, int, int], x0: float, y0: float, x1: float, y1: float, steps: int = 12) -> None:
    """Drag a Kibo card smoothly from bottom hand up into the blue summoning zone."""
    from engine.resource_updater import USER32, _Input, _InputUnion, _MouseInput, send_input

    left, top, w, h = rect
    vx = USER32.GetSystemMetrics(76)
    vy = USER32.GetSystemMetrics(77)
    vw = max(1, USER32.GetSystemMetrics(78))
    vh = max(1, USER32.GetSystemMetrics(79))

    def to_abs(nx: float, ny: float) -> tuple[int, int]:
        sx = int(round(left + nx * w))
        sy = int(round(top + ny * h))
        return (
            int(round((sx - vx) * 65535 / max(1, vw - 1))),
            int(round((sy - vy) * 65535 / max(1, vh - 1))),
        )

    ax0, ay0 = to_abs(x0, y0)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(ax0, ay0, 0, 0xC001, 0, 0))))
    time.sleep(0.05)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0002, 0, 0))))  # LEFTDOWN
    try:
        time.sleep(0.04)
        for i in range(1, steps + 1):
            t = i / steps
            ax, ay = to_abs(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            send_input(_Input(0, _InputUnion(mi=_MouseInput(ax, ay, 0, 0xC001, 0, 0))))
            time.sleep(0.016)
        time.sleep(0.05)
    finally:
        send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0004, 0, 0))))  # LEFTUP


def stable_duel_rows(first, second, tier, region=None):
    """Require the same selected tier and the same nonempty row states twice."""
    snapshots = []
    for image in (first, second):
        counts = COUNTS.get(region)
        limit = len(counts) if counts else 9
        if tier >= limit or [t["tier"] for t in detect_duel_map_tiers(image)[:limit] if t["selected"]] != [tier]:
            return None
        rows = detect_duel_map_npcs(image)
        if counts and counts[tier] is not None and len(rows) != counts[tier]:
            return None
        if not rows or any(.006 < r["greenRatio"] < .025 for r in rows):
            return None
        snapshots.append([(r["slot"], r["beaten"]) for r in rows])
    return rows if snapshots[0] == snapshots[1] else None


def duel_route_for(data_dir, region, tier, slot):
    import json
    if not valid_slot(region,tier,slot):
        return None
    rid = f"duel_{region}_{tier+1}_{slot+1}"
    path = data_dir / "automation" / "duel_routes" / (rid + ".json")
    if not path.is_file():
        return None
    route = next((r for r in json.loads(path.read_text(encoding="utf8"))["routes"] if r["id"] == rid), None)
    if not route or route.get("region") != region or not route.get("startTeleportId") or not route.get("segments"):
        raise ValueError(f"对决路线 {tier+1}-{slot+1} 缺少起点或路段，请重录")
    return rid, path, route["startTeleportId"]


def follow_duel_route(record, data_dir, hwnd, stop_event):
    from engine.automation.runner import main
    rid, path, beacon = record
    if stop_event.is_set():
        return False
    return main(["--task","route","--route-id",rid,"--routes-file",str(path),
                 "--db-path",str(data_dir / "aptools.db"),"--hwnd",str(hwnd),
                 "--max-rounds","1","--fresh-start","--timeout","360",
                 "--start-teleport-id",str(beacon)], external_stop=stop_event) == 0


def run_kibo_duel(
    *,
    raw_task_id: str,
    hwnd: int,
    diag_dir: Path,
    stop_event: threading.Event,
    report: Callable[..., None],
    dry_run: bool = False,
) -> None:
    """Execute the calibrated end-to-end Kibo Duel state machine."""
    opts = parse_kibo_duel_options(raw_task_id)
    if dry_run:
        report(
            "DONE",
            4,
            f"演练校验通过：目标地图={REGION_LABELS.get(opts.region, opts.region)} / 自动选NPC={opts.auto_pick_npc} "
            f"/ 赶路={'飞行优先' if opts.use_fly else '纯地面'} / 到点={opts.arrival_mode} / 连续={opts.continuous}",
        )
        return

    from engine.automation.backends.input_backend import ForegroundInputBackend
    from engine.gacha_ocr_scanner import ContinuousWindowCapture
    from engine.kibo_codex_scanner import _bring_window_to_front
    from engine.resource_updater import BoxOcrWorker, click_client, visible_client

    if not hwnd or not _bring_window_to_front(hwnd):
        report("SUSPENDED_CHECKPOINT", 0, "请先绑定《蓝色星原》游戏窗口并确保窗口未最小化")
        return

    keymap = {
        "W": 0x57, "A": 0x41, "S": 0x53, "D": 0x44,
        "F": 0x46, "M": 0x4D, "T": 0x54, "1": 0x31,
        "SPACE": 0x20, "CTRL": 0x11, "SHIFT": 0x10, "ESC": 0x1B,
    }
    backend = ForegroundInputBackend(keymap=keymap)
    backend.set_target_hwnd(hwnd)
    ocr = BoxOcrWorker()
    reader = DistanceMarkerReader()
    interact = InteractDetector()
    focus_guard = ForegroundInterruptionGuard()
    turn_cal = TurnCalibrationStore()
    fail_store = FailureScreenshotStore(diag_dir.parent / "failure_snapshots")

    mounted_fly = False
    completed_duels = 0
    hand_cursor = 0
    scan_tier_idx = 0
    uncertain_count = 0
    tier_click_retries = 0
    need_map_pick = opts.auto_pick_npc
    switching_world_map = False
    world_map_retries = 0
    region_teleport_tried = False
    best_meters: int | None = None
    saw_head_badge = False
    last_progress_at = time.monotonic()
    search_turns = 0
    last_deploy_at = 0.0
    target_region_label = REGION_LABELS.get(opts.region, opts.region)

    def _teleport_into_target_region() -> bool:
        """Fallback physical teleport into opts.region via global TeleportController when duel map snaps back."""
        if opts.region == "current":
            return True
        try:
            from engine.automation.backends.capture_hub import CaptureHub
            from engine.automation.core.teleport_support import pick_region_entry_beacon
            from engine.automation.core.teleport_v2 import TeleportController
            from engine.automation.perception.ocr_service import OcrService

            beacon_id = pick_region_entry_beacon(opts.region)
            if not beacon_id:
                return False
            report("RUNNING", 0, f"先通过跨地图传送进入「{target_region_label}」（信标 {beacon_id}）...")
            hub = CaptureHub(hwnd=hwnd)
            ocr_svc = OcrService()
            try:
                hub.start()
                ctrl = TeleportController(hub=hub, backend=backend, ocr=ocr_svc)
                outcome = ctrl.teleport_to_beacon(opts.region, beacon_id)
                return bool(getattr(outcome, "ok", False))
            finally:
                try:
                    hub.stop()
                except Exception:
                    pass
                try:
                    ocr_svc.close()
                except Exception:
                    pass
        except Exception:
            return False

    def release_move() -> None:
        for k in ("W", "S", "SPACE", "CTRL", "SHIFT"):
            try:
                backend.key_up(k)
            except Exception:
                pass

    def toggle_fly(want: bool) -> None:
        nonlocal mounted_fly
        if want == mounted_fly:
            return
        release_move()
        backend.tap_key("T", hold=0.06)
        time.sleep(0.38)
        if want:
            backend.key_down("SPACE")
            time.sleep(0.45)
            backend.key_up("SPACE")
        mounted_fly = want

    def click_norm(nx: float, ny: float) -> bool:
        rect = visible_client(hwnd)
        if not rect:
            return False
        click_client(rect, nx * rect[2], ny * rect[3])
        return True

    try:
        report(
            "RUNNING",
            0,
            f"已启动全自动奇波对决（地图={target_region_label} · "
            f"{'按档位自动选未打勾NPC' if opts.auto_pick_npc else '追踪当前标'} · "
            f"{'飞行优先' if opts.use_fly else '纯地面'} · {'连续清全图' if opts.continuous else '单场'}）",
        )
        with ContinuousWindowCapture(hwnd, content_only=True) as cap:
            while not stop_event.is_set():
                gs = focus_guard.check(
                    backend,
                    is_stopped=stop_event.is_set,
                    on_pause=lambda _r: (release_move(), report("L1_RETRY", 1, "游戏窗口失焦，奇波对决已暂停，切回窗口后继续")),
                    on_resume=lambda dt, _r: report("RUNNING", 1, f"已切回游戏窗口（暂停 {dt:.1f}s），重新识别画面"),
                )
                if stop_event.is_set():
                    break
                if gs.reobserve_required:
                    time.sleep(0.15)
                    continue

                frame = cap.wait_frame(timeout=0.9)
                if frame is None:
                    continue

                try:
                    from automation.perception.popup_guard import _is_blurred_modal_backdrop, dismiss_daily_popups
                    if _is_blurred_modal_backdrop(frame):
                        _first_frame = [frame]
                        pop = dismiss_daily_popups(
                            grab_frame=lambda: (_first_frame.pop(0) if _first_frame else cap.wait_frame(timeout=0.35)),
                            click_norm=click_norm,
                            release_fn=release_move,
                            stop_check=stop_event.is_set,
                            report=lambda msg, _f: report("RUNNING", 1, msg),
                            ocr=ocr,
                        )
                        if pop.dismissed:
                            mounted_fly = False
                            continue
                except Exception:
                    pass

                screen, info = classify_duel_screen(frame, ocr)

                if screen == "loading":
                    release_move()
                    mounted_fly = False
                    time.sleep(0.35)
                    continue

                if screen == "settlement":
                    release_move()
                    mounted_fly = False
                    completed_duels += 1
                    report("RUNNING", 4, f"奇波对决结算完成（累计 {completed_duels} 场），正在点击「退出挑战」...")
                    click_norm(*SETTLEMENT_EXIT_BTN)
                    best_meters = None
                    saw_head_badge = False
                    search_turns = 0
                    need_map_pick = opts.auto_pick_npc
                    time.sleep(1.5)
                    if not opts.continuous:
                        report("DONE", 4, f"已完成 {completed_duels} 场奇波对决并退出挑战")
                        return
                    continue

                if screen == "duel_arena":
                    release_move()
                    mounted_fly = False
                    now = time.monotonic()
                    timer_val = info.get("timer")
                    # 每隔 5 秒点击推荐卡片并按数字键 1（首轮进场立即执行一次）
                    if last_deploy_at <= 0.0 or (now - last_deploy_at >= ARENA_RECOMMEND_INTERVAL_SEC):
                        rec = find_recommended_card(frame, ocr)
                        if rec is not None:
                            cx, cy, src = rec
                            click_norm(cx, cy)
                            if stop_event.wait(0.085): break
                            click_norm(cx, cy)
                            time.sleep(0.18)
                            backend.tap_key("1", hold=0.06)
                            report(
                                "RUNNING",
                                3,
                                f"对决战斗中（剩余 {timer_val or '--'}s）：双击「推荐」卡片 ({cx:.2f}) 并按 1",
                            )
                        else:
                            # Fallback when 推荐 pill momentarily hidden: click active hand slot then press 1
                            cx = ARENA_HAND_XS[hand_cursor % len(ARENA_HAND_XS)]
                            hand_cursor += 1
                            click_norm(cx, ARENA_HAND_Y)
                            if stop_event.wait(0.085): break
                            click_norm(cx, ARENA_HAND_Y)
                            time.sleep(0.18)
                            backend.tap_key("1", hold=0.06)
                            report(
                                "RUNNING",
                                3,
                                f"对决战斗中（剩余 {timer_val or '--'}s）：双击手牌 ({cx:.2f}) 并按 1",
                            )
                        last_deploy_at = now
                    time.sleep(0.30)
                    continue

                if screen == "starter_select":
                    release_move()
                    report("RUNNING", 3, "首发选择界面：选定首发奇波并进入对决...")
                    click_norm(*STARTER_CARD1_POS)
                    time.sleep(0.22)
                    click_norm(*STARTER_CONFIRM_BTN)
                    hand_cursor = 0
                    last_deploy_at = 0.0
                    time.sleep(1.2)
                    continue

                if screen == "vs_lineup":
                    release_move()
                    report("RUNNING", 3, "阵容 VS 界面：点击「开始对决」...")
                    click_norm(*VS_START_BTN)
                    time.sleep(1.2)
                    continue

                if screen == "difficulty_select":
                    release_move()
                    dx, dy, dlabel = pick_difficulty_card(frame)
                    report("RUNNING", 2, f"难度选择界面：选中未通关「{dlabel}」并点击「确认」...")
                    click_norm(dx, dy)
                    time.sleep(0.30)
                    click_norm(*DIFF_CONFIRM_BTN)
                    time.sleep(1.0)
                    continue

                if screen == "adventure_map":
                    release_move()
                    switching_world_map = False
                    world_map_retries = 0
                    if opts.region != "current":
                        cur_reg = detect_map_region(frame, ocr)
                        if cur_reg != opts.region:
                            # 先切到目标地图（如弗利斯城邦）再点左下角「奇波对决」
                            wb_x, wb_y = ADV_MAP_WORLD_BTN
                            wb_crop = _crop_norm(frame, ROI_WORLD_MAP_BTN)
                            wb_res = ocr.recognize(wb_crop, scale=1.4)
                            for ln in wb_res.get("lines") or []:
                                if "世界" in re.sub(r"\s+", "", str(ln.get("text") or "")):
                                    wb_x = ROI_WORLD_MAP_BTN[0] + ((float(ln.get("x", 0)) + float(ln.get("w", 0)) * 0.5) / max(1, wb_crop.shape[1])) * (ROI_WORLD_MAP_BTN[2] - ROI_WORLD_MAP_BTN[0])
                                    wb_y = ROI_WORLD_MAP_BTN[1] + ((float(ln.get("y", 0)) + float(ln.get("h", 0)) * 0.5) / max(1, wb_crop.shape[0])) * (ROI_WORLD_MAP_BTN[3] - ROI_WORLD_MAP_BTN[1])
                                    break
                            cur_label = REGION_LABELS.get(cur_reg or "", cur_reg or "其他区域")
                            report("RUNNING", 0, f"当前地图为「{cur_label}」，点击「世界地图」切换到「{target_region_label}」...")
                            click_norm(wb_x, wb_y)
                            switching_world_map = True
                            time.sleep(0.85)
                            continue
                    report("RUNNING", 0, f"已在「{target_region_label}」冒险地图，点击左下角「奇波对决」入口...")
                    click_norm(*ADV_MAP_DUEL_ICON)
                    time.sleep(0.75)
                    continue

                if switching_world_map and opts.region != "current":
                    hit = find_world_map_region_click(frame, ocr, opts.region)
                    if hit is not None:
                        wx, wy, wsrc = hit
                        report("RUNNING", 0, f"世界地图定位到「{target_region_label}」（{wsrc}），正在进入该地图...")
                        click_norm(wx, wy)
                        switching_world_map = False
                        world_map_retries = 0
                        time.sleep(1.0)
                        continue
                    world_map_retries += 1
                    if world_map_retries <= 5:
                        time.sleep(0.45)
                        continue
                    switching_world_map = False
                    world_map_retries = 0

                if screen == "duel_map":
                    release_move()
                    switching_world_map = False
                    if opts.region != "current":
                        cur_reg = detect_map_region(frame, ocr)
                        if cur_reg is not None and cur_reg != opts.region:
                            if not region_teleport_tried:
                                region_teleport_tried = True
                                backend.tap_key("ESC", hold=0.06)
                                time.sleep(0.55)
                                backend.tap_key("ESC", hold=0.06)
                                time.sleep(0.55)
                                _teleport_into_target_region()
                                need_map_pick = True
                                time.sleep(1.0)
                                continue
                            report("RUNNING", 0, f"奇波对决页当前显示「{REGION_LABELS.get(cur_reg, cur_reg)}」，退回大地图切到「{target_region_label}」...")
                            backend.tap_key("ESC", hold=0.06)
                            time.sleep(0.65)
                            continue

                    selected_region = opts.region if opts.region != "current" else detect_map_region(frame, ocr)
                    limit = len(COUNTS.get(selected_region) or []) or 9
                    if scan_tier_idx >= limit:
                        report("DONE", 4, f"已检查全部 {limit} 关，共完成 {completed_duels} 场")
                        return
                    tiers = detect_duel_map_tiers(frame)[:limit]
                    if len(tiers) != limit or sum(t["selected"] for t in tiers) != 1:
                        uncertain_count += 1
                        if uncertain_count >= 8:
                            report("ERROR", 0, "无法确认当前对决档位，未跳档")
                            return
                        continue
                    if tiers[scan_tier_idx]["locked"]:
                        if stop_event.wait(.23):
                            break
                        check = detect_duel_map_tiers(cap.wait_frame(timeout=.9))[:limit]
                        if len(check) != limit or not any(t["selected"] for t in check) or not check[scan_tier_idx]["locked"]:
                            continue
                        report(
                            "DONE",
                            4,
                            f"「{target_region_label}」全部已解锁档位（共 {scan_tier_idx} 档）均已打勾通关，本次共打完 {completed_duels} 场",
                        )
                        return

                    selected_tier = next((t["tier"] for t in tiers if t["selected"]), None)
                    if selected_tier != scan_tier_idx:
                        if tier_click_retries >= 2:
                            report(
                                "ERROR", 0, f"第 {scan_tier_idx + 1} 档未确认选中，暂停检查",
                            )
                            return
                        tier_click_retries += 1
                        t_row = tiers[scan_tier_idx]
                        report(
                            "RUNNING",
                            0,
                            f"「{target_region_label}」奇波对决：按顺序点击第 {scan_tier_idx + 1} 档检查未打勾 NPC...",
                        )
                        click_norm(t_row["x"], t_row["y"])
                        time.sleep(0.60)
                        continue

                    tier_click_retries = 0
                    if stop_event.wait(.22):
                        break
                    npcs = stable_duel_rows(frame, cap.wait_frame(timeout=.9), scan_tier_idx, selected_region)
                    if not npcs:
                        uncertain_count += 1
                        if uncertain_count >= 8:
                            report("ERROR", 0, f"第 {scan_tier_idx+1} 档列表或勾选不稳定，未跳档")
                            return
                        continue
                    uncertain_count = 0
                    unbeaten = [r for r in npcs if not r["beaten"]]
                    if unbeaten:
                        target_row = unbeaten[0]
                        code = f"{scan_tier_idx+1}-{target_row['slot']+1}"
                        record = duel_route_for(diag_dir.parent, selected_region, scan_tier_idx, target_row["slot"])
                        if record:
                            release_move()
                            report("RUNNING", 1, f"{code} 未打勾，按录制路线从信标 {record[2]} 出发")
                            for _ in range(3):
                                backend.tap_key("ESC", hold=.06)
                                if stop_event.wait(.65):
                                    return
                                current = cap.wait_frame(timeout=.9)
                                if current is None:
                                    break
                                scene, _info = classify_duel_screen(current, ocr)
                                if scene not in ("duel_map", "adventure_map", "world_map"):
                                    break
                            if current is None or scene not in ("overworld", "npc_prompt"):
                                report("ERROR", 1, "地图未关闭，未启动路线")
                                return
                            ok = follow_duel_route(record, diag_dir.parent, hwnd, stop_event)
                            if stop_event.is_set():
                                return
                            if not ok:
                                report("ERROR", 1, f"{code} 录制路线未能到达，未盲按 F")
                                return
                            need_map_pick = mounted_fly = False
                            best_meters = None
                            saw_head_badge = False
                            search_turns = 0
                            last_progress_at = time.monotonic()
                            report("RUNNING", 1, f"{code} 路线完成，确认奇波对决交互提示")
                            continue
                        report(
                            "RUNNING",
                            0,
                            f"「{target_region_label}」第 {scan_tier_idx + 1} 档：选中第 {target_row['slot'] + 1} 位未打勾 NPC 并点击「传送」...",
                        )
                        click_norm(target_row["x"], target_row["y"])
                        time.sleep(0.45)
                        click_norm(*DUEL_MAP_TELEPORT_BTN)
                        best_meters = None
                        saw_head_badge = False
                        search_turns = 0
                        need_map_pick = False
                        mounted_fly = False
                        time.sleep(1.8)
                        continue

                    # 当前档位所有 NPC 均已打绿勾 ✓，顺序切下一档位
                    scan_tier_idx += 1
                    tier_click_retries = 0
                    report(
                        "RUNNING",
                        0,
                        f"「{target_region_label}」第 {scan_tier_idx} 档全部已打勾 ✓，切换第 {scan_tier_idx + 1} 档继续查找...",
                    )
                    continue

                if screen == "npc_prompt" and not need_map_pick:
                    release_move()
                    if mounted_fly:
                        toggle_fly(False)
                    if opts.arrival_mode == "stop":
                        report("DONE", 4, "已自动到达奇波对决 NPC 面前并停稳")
                        if not opts.continuous:
                            return
                        time.sleep(2.5)
                        continue
                    report("RUNNING", 2, f"已到达 NPC 面前（{info.get('text', '奇波对决')}），按 F 进入对决...")
                    backend.tap_key("F", hold=0.06)
                    time.sleep(0.85)
                    if opts.arrival_mode == "interact":
                        report("DONE", 4, "已按 F 发起奇波对决对话，交由你手动操作")
                        if not opts.continuous:
                            return
                        time.sleep(3.0)
                    continue

                # Overworld: if starting fresh or just finished a duel with auto_pick_npc, open map immediately
                if need_map_pick:
                    release_move()
                    need_map_pick = False
                    report("RUNNING", 0, f"按 M 打开地图，准备在「{target_region_label}」挑选第一个未打勾的对决 NPC...")
                    backend.tap_key("M", hold=0.06)
                    time.sleep(0.85)
                    continue

                # Overworld: check [F] prompt or XXXm tracking marker
                hint = interact.detect(frame)
                if hint.present and ((best_meters is not None and best_meters <= 25) or saw_head_badge):
                    release_move()
                    if mounted_fly:
                        toggle_fly(False)
                    saw_head_badge = False
                    if opts.arrival_mode == "stop":
                        report("DONE", 4, "已自动跑路到达目标面前并停稳")
                        if not opts.continuous:
                            return
                        time.sleep(2.5)
                        continue
                    report("RUNNING", 2, "检测到 [F] 交互提示，按 F 发起对话...")
                    backend.tap_key("F", hold=0.06)
                    time.sleep(0.85)
                    continue

                marker = _read_distance_marker(frame, ocr, reader)
                if marker is None:
                    # 传送到 NPC 身边时游戏会自动停止追踪（无 XXXm 米数），直接找头上带「对决」圆形图标的 NPC！
                    badge = detect_duel_head_badge(frame)
                    if badge is not None:
                        b_score, bx, by = badge
                        saw_head_badge = True
                        search_turns = 0
                        if mounted_fly:
                            toggle_fly(False)
                        err_x = bx - 0.50
                        if abs(err_x) > 0.045:
                            dx = max(-240, min(240, int(round(err_x * 620.0))))
                            backend.move_rel(dx, 0)
                        if abs(err_x) < 0.28:
                            backend.key_down("W")
                        else:
                            backend.key_up("W")
                        report(
                            "RUNNING",
                            1,
                            f"NPC 就在附近：锁定头上「对决」图标 (x={bx:.2f}, score={b_score:.2f})，步行靠近中...",
                        )
                        time.sleep(0.14)
                        continue

                    release_move()
                    search_turns += 1
                    # 完整 360 度旋转查找（6 × 60° = 360°），兼顾找 XXXm 标与近身「对决」头顶图标
                    if search_turns <= 6:
                        gain = turn_cal.load()
                        dx_turn = int(round(60.0 / max(0.03, gain)))
                        backend.move_rel(dx_turn, 0)
                        report("RUNNING", 1, f"360° 环视寻找追踪标或头顶「对决」图标（{search_turns}/6）...")
                        time.sleep(0.32)
                        continue
                    if opts.auto_pick_npc:
                        search_turns = 0
                        report("RUNNING", 0, "360° 未发现目标，自动按 M 打开地图挑选下一位未通关 NPC...")
                        backend.tap_key("M", hold=0.06)
                        time.sleep(0.85)
                        continue
                    if opts.continuous and completed_duels > 0:
                        search_turns = 0
                        report("RUNNING", 1, f"已完成 {completed_duels} 场对决，等待新的追踪标...")
                        time.sleep(0.8)
                        continue
                    fail_store.save(frame, "kibo_duel", "marker_not_found")
                    report("SUSPENDED_CHECKPOINT", 1, "360° 未找到追踪标或对决 NPC，请开启「自动挑选未通关 NPC」")
                    return

                search_turns = 0
                now = time.monotonic()
                if best_meters is None or marker.meters <= best_meters - 3:
                    best_meters = marker.meters
                    last_progress_at = now
                elif now - last_progress_at >= 2.6:
                    release_move()
                    report("L1_RETRY", 1, f"距目标 {marker.meters}m 停滞，执行后退+爬升绕障脱困...")
                    backend.key_down("S")
                    time.sleep(0.55)
                    backend.key_up("S")
                    backend.key_down("SPACE")
                    time.sleep(0.65)
                    backend.key_up("SPACE")
                    last_progress_at = time.monotonic()
                    continue

                cmd = compute_marker_steering(
                    marker,
                    use_fly=opts.use_fly,
                    currently_flying=mounted_fly,
                )
                if cmd.arrived:
                    release_move()
                    if mounted_fly:
                        toggle_fly(False)
                    if opts.arrival_mode == "stop":
                        report("DONE", 4, f"已自动到达目标面前（剩余 {marker.meters}m）并停稳")
                        if not opts.continuous:
                            return
                        time.sleep(2.5)
                        continue
                    report("RUNNING", 2, f"已抵达 NPC 面前（{marker.meters}m），按 F 发起对决...")
                    backend.tap_key("F", hold=0.06)
                    time.sleep(0.85)
                    continue

                if cmd.want_fly != mounted_fly:
                    toggle_fly(cmd.want_fly)
                if cmd.dx != 0:
                    backend.move_rel(cmd.dx, 0)
                (backend.key_down if cmd.hold_w else backend.key_up)("W")
                (backend.key_down if cmd.sprint else backend.key_up)("SHIFT")
                (backend.key_down if cmd.hold_space else backend.key_up)("SPACE")
                (backend.key_down if cmd.hold_ctrl else backend.key_up)("CTRL")
                report(
                    "RUNNING",
                    1,
                    f"追踪赶路：距 NPC {marker.meters}m · {'飞行' if mounted_fly else '步行'} · x={marker.norm_x:.2f}",
                )
                time.sleep(0.12)
    finally:
        release_move()
        try:
            backend.close()
        except Exception:
            pass
        try:
            ocr.close()
        except Exception:
            pass
