"""自研小地图定位器：几何标定 + 掩膜归一化相关 + 多级校验。

设计目标（不依赖任何第三方引擎）：
  1. 几何固定：小地图 ROI 310x290、圆心 (153,145)、半径 123，按分辨率等比缩放；
  2. 匹配用 TM_CCOEFF_NORMED + 圆形掩膜，分数对亮度/对比度不敏感，跨场景可比；
  3. 先把"画面里有没有小地图""是不是雾区"判断清楚，再谈匹配，避免硬匹配出假坐标；
  4. 接受一个坐标要过三道门：分数、峰唯一性、时间一致性；
  5. 丢锁后先按"扩大半径 + 多尺度"重找，而不是直接全局重搜。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
import math
from pathlib import Path

import cv2
import numpy as np

# ── 几何常量（游戏 HUD 的固定布局，按 2560x1440 实测） ────────────────────
CENTER = (153, 145)
RADIUS = 123
FRAME_SIZE = (310, 290)          # (宽, 高)
RING_RADIUS = 113                # 参与匹配的圆环外半径
ARROW_RADIUS = 39                # 中心玩家箭头的排除半径
TEMPLATE_RADIUS = 114            # 模板覆盖半径（略大于 RING_RADIUS）
D8_FACTOR = 8                    # d8 缓存：1 像素 = 8 画布单位

# ── 搜索尺度：模板半径 / 小地图半径，横向 1.70 约等于屏幕 1px -> d8 0.2125px ──
SCALES = (1.70, 1.74, 1.78)
WIDE_SCALES = (1.50, 1.56, 1.62, 1.68, 1.74, 1.80, 1.86, 1.92, 1.98, 2.00)

# ── 门槛（归一化相关下的经验值，配合多级校验使用） ────────────────────────
GLOBAL_SCORE = 0.52
GLOBAL_MARGIN = 0.055
STRONG_SCORE = 0.62
STRONG_MARGIN = 0.10
TRACK_SCORE = 0.47
WEAK_TRACK_SCORE = 0.40
TEMPORAL_SCORE = 0.58
TEMPORAL_MARGIN = 0.02
TEMPORAL_SAMPLES = 3
TEMPORAL_SPAN = 2.0
TEMPORAL_MOTION_PAD = 30.0

MAX_SPEED = 70.0                 # d8 像素/秒，移动门限
HOLD_SECONDS = 1.2
NEARBY_RECOVERY_SECONDS = 8.0
SEARCH_RESULT_SECONDS = 8.0
RELOCK_BASE_RADIUS = 90.0
RELOCK_MAX_RADIUS = 700.0
RELOCK_SAMPLES = 3
RELOCK_MAX_AGE = 60.0

# ── 掩膜/雾区 ─────────────────────────────────────────────────────────────
FOG_VALUE = 60
FOG_SPREAD = 24
FOG_MIN_PATCH = 800
FOG_LIMIT = 0.60
MIN_USABLE_FRACTION = 0.30
COVERAGE_MIN = 0.90


@dataclass(frozen=True)
class TerrainMatch:
    """score / region / x,y（d8 空间）/ scale（模板对应的小地图缩放因子）。"""

    score: float
    region: str
    x: float
    y: float
    scale: float
    detailed: bool = False

    @property
    def position(self) -> tuple[str, float, float]:
        return self.region, float(self.x * 8.0), float(self.y * 8.0)


@lru_cache(maxsize=2)
def base_mask(radius: int = RING_RADIUS) -> np.ndarray:
    """小地图圆环：挖掉中心箭头、左上罗盘、左下任务标记。"""
    y, x = np.ogrid[:FRAME_SIZE[1], :FRAME_SIZE[0]]
    r = (x - CENTER[0]) ** 2 + (y - CENTER[1]) ** 2
    mask = (r <= radius ** 2) & (r >= ARROW_RADIUS ** 2)
    mask &= ~((x < 61) & (y < 112))
    mask &= ~((x < 63) & (y > 216))
    return mask.astype(np.uint8)


def fog_mask(frame: np.ndarray) -> np.ndarray:
    """未探索区域：又暗又平的大块区域。返回 0/1 掩膜。"""
    disc = base_mask().astype(bool)
    b, g, r = cv2.split(frame)
    value = cv2.max(cv2.max(b, g), r)
    spread = value - cv2.min(cv2.min(b, g), r)
    dark = (value < FOG_VALUE) & (spread <= FOG_SPREAD) & disc
    if np.count_nonzero(dark) < FOG_MIN_PATCH:
        return np.zeros_like(dark, dtype=np.uint8)
    pixels = frame.astype(np.float32)
    mean = cv2.blur(pixels, (7, 7))
    variance = cv2.blur(pixels * pixels, (7, 7)) - mean * mean
    tolerance = 0.5 + 0.025 * mean.max(axis=2)
    flat = dark & (variance.max(axis=2) <= tolerance ** 2)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(flat.astype(np.uint8))
    large = stats[:, cv2.CC_STAT_AREA] >= FOG_MIN_PATCH
    large[0] = False
    if not large.any():
        return np.zeros_like(dark, dtype=np.uint8)
    grown = cv2.dilate(large[labels].astype(np.uint8), np.ones((7, 7), np.uint8))
    return (grown & disc).astype(np.uint8)


def clean_mask(frame: np.ndarray, fog: np.ndarray) -> np.ndarray:
    """排除高亮 HUD 字形与金色任务点，返回可参与匹配的像素。"""
    b, g, r = cv2.split(frame)
    glyphs = ((np.minimum(np.minimum(b, g), r) > 210)
              | ((r > 215) & (g > 160) & (b < 140))).astype(np.uint8)
    glyphs = cv2.dilate(glyphs, np.ones((7, 7), np.uint8))
    clean = base_mask() & (1 - glyphs) & (1 - fog)
    return clean.astype(np.uint8)


_ANGLES = np.arange(240, dtype=np.float32) * (2 * np.pi / 240)
_COS, _SIN = np.cos(_ANGLES), np.sin(_ANGLES)


def visibility_quadrants(frame: np.ndarray) -> tuple[float, float, float, float]:
    """沿圆环取脊线：小地图外圈有一条连续的亮边，没有就是界面里没有小地图。"""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    samples = []
    for offset in (-4, -1, 0, 3):
        radius = RADIUS + offset
        samples.append(cv2.remap(gray,
                                 np.float32([CENTER[0] + radius * _COS]),
                                 np.float32([CENTER[1] + radius * _SIN]),
                                 cv2.INTER_LINEAR))
    outer_left, ridge_left, ridge_right, outer_right = samples
    ridge = np.maximum(ridge_left, ridge_right) - (outer_left + outer_right) * 0.5
    return tuple(float(v) for v in (ridge.reshape(4, -1) > 3).mean(axis=1))


def minimap_visible(frame: np.ndarray) -> bool:
    if frame is None or frame.shape[:2] != (FRAME_SIZE[1], FRAME_SIZE[0]):
        return False
    return sum(v >= 0.35 for v in visibility_quadrants(frame)) >= 3


def _norm(frame: np.ndarray) -> np.ndarray:
    if frame.shape[1::-1] == FRAME_SIZE:
        return frame
    return cv2.resize(frame, FRAME_SIZE, interpolation=cv2.INTER_AREA)


def _ring_score(frame: np.ndarray) -> float:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    profile = []
    for offset in (-1, 0, 1):
        radius = RADIUS + offset
        profile.append(cv2.remap(gray,
                                 np.float32([CENTER[0] + radius * _COS]),
                                 np.float32([CENTER[1] + radius * _SIN]),
                                 cv2.INTER_LINEAR))
    ridge = profile[1] - 0.5 * (profile[0] + profile[2])
    return float(np.clip(ridge, -8, 18).mean())


def prior_circle(width: int, height: int) -> tuple[int, int, int]:
    """16:9 基准下的等比公式；带鱼屏/窗口化按较短边折算。"""
    base = min(height, width * 9 / 16)
    return (round(0.1338 * base), round(0.1144 * base), round(0.0855 * base))


def hide_star_minimap(scan: np.ndarray, *, copy: bool) -> np.ndarray:
    """Suppress the HUD copy before peak ranking, never modify a shared game frame."""
    view = scan.copy() if copy else scan
    x, y, radius = prior_circle(view.shape[1], view.shape[0])
    cv2.circle(view, (x, y), round(radius * 1.08), (0, 0, 0), -1)
    return view


def roi_bounds(circle: tuple[float, float, float]) -> tuple[int, int, int, int]:
    cx, cy, radius = circle
    scale = radius / RADIUS
    x, y = CENTER
    width, height = FRAME_SIZE
    return (round(cx - x * scale), round(cy - y * scale),
            round(cx + (width - x) * scale), round(cy + (height - y) * scale))


def crop_minimap(frame: np.ndarray, circle: tuple[float, float, float]) -> np.ndarray | None:
    """按圆心/半径裁出 310x290 的小地图；越界时补黑边，保证尺寸固定。"""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = roi_bounds(circle)
    if x2 - x1 < 40 or y2 - y1 < 40:
        return None
    left, top, right, bottom = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if left >= right or top >= bottom:
        return None
    patch = frame[top:bottom, left:right]
    pad = (top - y1, y2 - bottom, left - x1, x2 - right)
    if any(pad):
        patch = cv2.copyMakeBorder(patch, *pad, cv2.BORDER_CONSTANT, value=(0, 0, 0))
    if patch.shape[1::-1] != FRAME_SIZE:
        patch = cv2.resize(patch, FRAME_SIZE, interpolation=cv2.INTER_AREA)
    return patch


def terrain_detail(gray: np.ndarray) -> np.ndarray:
    """去掉大范围明暗变化，保留等高线、河岸和道路。"""
    return cv2.addWeighted(gray, 1, cv2.GaussianBlur(gray, (0, 0), 2.5), -1, 128)


def detail_mask(crop: np.ndarray, clean: np.ndarray) -> np.ndarray:
    # 飞行光晕、蓝色坐标标记和暖色任务图标会盖住等高线。
    blue, _, red = cv2.split(crop)
    overlay = ((blue > 155) | (red > 165)).astype(np.uint8)
    return clean & (1 - cv2.dilate(overlay, np.ones((9, 9), np.uint8)))


class TerrainTracker:
    """对外接口与旧实现保持一致：minimap / track / confirm / find / candidate / last。"""

    HOLD_SECONDS = HOLD_SECONDS
    NEARBY_RECOVERY_SECONDS = NEARBY_RECOVERY_SECONDS
    SEARCH_RESULT_SECONDS = SEARCH_RESULT_SECONDS

    def __init__(self, maps: dict[str, np.ndarray], maps_dir: Path | None = None):
        self.images: dict[str, np.ndarray] = {}
        self.coarse_detail = {}
        self.fine_detail = {}
        directory = maps_dir or Path(__file__).with_name("maps_cache")
        self.integrals: dict[str, np.ndarray] = {}
        for region, bgr in maps.items():
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            valid = self._coverage(bgr)
            self.images[region] = gray
            path = directory / f"{region}_z7_d2.jpg"
            if path.is_file() and path.stat().st_size:
                fine = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
                if fine is not None and fine.shape == (gray.shape[0] * 4, gray.shape[1] * 4):
                    self.fine_detail[region] = terrain_detail(fine)
                    self.coarse_detail[region] = terrain_detail(gray)
            self.integrals[region] = cv2.integral((valid > 0).astype(np.float32))
        self.reset()

    @staticmethod
    def _coverage(bgr: np.ndarray) -> np.ndarray:
        """底图的留白区域（深灰纯色）不参与匹配。"""
        padding = cv2.inRange(bgr, (28, 34, 30), (38, 44, 40))
        dark = bgr.max(axis=2) < 12
        return np.where((padding > 0) | dark, 0, 255).astype(np.uint8)

    def reset(self) -> None:
        self.last: TerrainMatch | None = None
        self.last_at = float("-inf")
        self.candidate: tuple[TerrainMatch, float] | None = None
        self.temporal: tuple[TerrainMatch, float] | None = None
        self.visible: bool | None = None

    # ── 几何 ────────────────────────────────────────────────────────────
    @staticmethod
    def minimap_circle_prior(width: int, height: int) -> tuple[int, int, int]:
        return prior_circle(width, height)

    @classmethod
    def detect_minimap_circle(cls, frame: np.ndarray) -> tuple[int, int, int]:
        """在先验位置附近沿圆环做小范围搜索，避免霍夫圆的随机抖动。"""
        h, w = frame.shape[:2]
        px, py, pr = prior_circle(w, h)
        if pr < 12:
            return px, py, pr
        best_score, best = -1e9, (px, py, pr)
        for dx in (-6, 0, 6):
            for dy in (-6, 0, 6):
                for ratio in (0.97, 1.0, 1.03):
                    circle = (px + dx, py + dy, pr * ratio)
                    patch = crop_minimap(frame, circle)
                    if patch is None:
                        continue
                    score = _ring_score(patch)
                    if score > best_score:
                        best_score, best = score, circle
        if best_score < 4:
            return px, py, pr
        return (int(round(best[0])), int(round(best[1])), int(round(best[2])))

    @staticmethod
    def minimap(frame: np.ndarray, circle: tuple[float, float, float] | None = None) -> np.ndarray | None:
        h, w = frame.shape[:2]
        return crop_minimap(frame, circle or prior_circle(w, h))

    # ── 模板 ────────────────────────────────────────────────────────────
    def _prepare(self, crop: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
        """返回 (彩色, 掩膜, 雾掩膜, 是否雾区)。"""
        crop = _norm(crop)
        fog = fog_mask(crop)
        fogged = np.count_nonzero(fog) >= FOG_LIMIT * np.count_nonzero(base_mask())
        clean = clean_mask(crop, fog)
        if np.count_nonzero(clean) < MIN_USABLE_FRACTION * np.count_nonzero(base_mask()):
            clean = clean.copy()
        return crop, clean, fog, fogged

    @staticmethod
    def _template(crop: np.ndarray, clean: np.ndarray, scale: float):
        """把小地图按 scale/8 缩成 d8 模板，圆心对齐到模板中心。"""
        ratio = scale / D8_FACTOR
        half = max(3, round(TEMPLATE_RADIUS * ratio))
        size = 2 * half + 1
        matrix = np.float32([[ratio, 0, half - CENTER[0] * ratio],
                             [0, ratio, half - CENTER[1] * ratio]])
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if ratio < 1:
            gray = cv2.GaussianBlur(gray, (0, 0), max(0.35, 0.45 / ratio))
        template = cv2.warpAffine(gray, matrix, (size, size), flags=cv2.INTER_LINEAR)
        mask = cv2.warpAffine(clean, matrix, (size, size), flags=cv2.INTER_NEAREST)
        return template, mask, half

    def _peaks(self, region: str, scale: float, template, mask, half,
               around: tuple[float, float, float] | None = None,
               count: int = 1, distinct: float = 44.0, detail=False) -> list[TerrainMatch]:
        image = self.coarse_detail[region] if detail else self.images[region]
        height, width = image.shape
        left = top = 0
        if around is not None:
            x, y, radius = around
            pad = int(math.ceil(radius)) + half
            left, top = max(0, int(x) - pad), max(0, int(y) - pad)
            width = min(width, int(x) + pad + 1)
            height = min(height, int(y) + pad + 1)
        source = image[top:height, left:width]
        th, tw = template.shape[:2]
        if source.shape[0] < th or source.shape[1] < tw or not mask.any():
            return []
        score = cv2.matchTemplate(source, template, cv2.TM_CCOEFF_NORMED, mask=mask)
        # 覆盖不足的窗口（底图留白）直接判负
        integral = self.integrals[region][top:height + 1, left:width + 1]
        total = float(cv2.countNonZero(mask))
        area = integral[th:, tw:] - integral[:-th, tw:] - integral[th:, :-tw] + integral[:-th, :-tw]
        usable = area >= (COVERAGE_MIN * total)
        if usable.shape == score.shape:
            score = np.where(usable, score, -np.inf)
        score[~np.isfinite(score) | (score > 1.001)] = -np.inf
        if around is not None:
            x, y, radius = around
            yy, xx = np.ogrid[:score.shape[0], :score.shape[1]]
            score[(xx + left + half - x) ** 2 + (yy + top + half - y) ** 2 > radius ** 2] = -np.inf

        hits: list[TerrainMatch] = []
        for _ in range(count):
            _, value, _, (px, py) = cv2.minMaxLoc(score)
            if not np.isfinite(value) or value < -1.0:
                break
            sub_dx = sub_dy = 0.0
            sh, sw = score.shape[:2]
            if 1 <= px < sw - 1 and 1 <= py < sh - 1:
                xm, x0, xp = float(score[py, px - 1]), float(score[py, px]), float(score[py, px + 1])
                ym, yp = float(score[py - 1, px]), float(score[py + 1, px])
                if np.isfinite(xm) and np.isfinite(xp):
                    denom = 2.0 * (xm - 2.0 * x0 + xp)
                    if abs(denom) > 1e-5:
                        sub_dx = max(-0.5, min(0.5, (xm - xp) / denom))
                if np.isfinite(ym) and np.isfinite(yp):
                    denom = 2.0 * (ym - 2.0 * x0 + yp)
                    if abs(denom) > 1e-5:
                        sub_dy = max(-0.5, min(0.5, (ym - yp) / denom))
            hits.append(TerrainMatch(float(value), region,
                                     float(px + sub_dx + half + left),
                                     float(py + sub_dy + half + top), scale))
            cv2.circle(score, (px, py), max(1, round(distinct)), -np.inf, -1)
        return hits

    @staticmethod
    def _distinct(hits: list[TerrainMatch], count: int, radius: float = 44.0) -> list[TerrainMatch]:
        unique: list[TerrainMatch] = []
        for hit in sorted(hits, key=lambda item: item.score, reverse=True):
            if all(hit.region != old.region or math.hypot(hit.x - old.x, hit.y - old.y) > radius
                   for old in unique):
                unique.append(hit)
                if len(unique) == count:
                    break
        return unique

    def _best(self, hits: list[TerrainMatch]) -> TerrainMatch | None:
        ranked = self._distinct(hits, 2)
        if not ranked:
            return None
        if len(ranked) == 1:
            return replace(ranked[0], score=ranked[0].score)
        return replace(ranked[0], score=ranked[0].score)

    def _fine_match(self, anchor, template, mask, half, radius):
        # 对外始终使用 d8 坐标，只有此处在 d2 像素上搜索。
        image = self.fine_detail[anchor.region]
        cx, cy = round(anchor.x * 4), round(anchor.y * 4)
        pad = half + math.ceil(radius * 4)
        left, top = max(0, cx - pad), max(0, cy - pad)
        source = image[top:cy + pad + 1, left:cx + pad + 1]
        if min(source.shape) < template.shape[0]:
            return None
        scores = cv2.matchTemplate(source, template, cv2.TM_CCOEFF_NORMED, mask=mask)
        scores[~np.isfinite(scores) | (scores > 1.001)] = -np.inf
        _, score, _, (px, py) = cv2.minMaxLoc(scores)
        x, y = (left + px + half) / 4, (top + py + half) / 4
        if not math.isfinite(score) or math.hypot(x - anchor.x, y - anchor.y) > radius:
            return None
        return TerrainMatch(score, anchor.region, x, y, anchor.scale, detailed=True)

    def _detail_search(self, crop, clean, scale):
        mask = detail_mask(crop, clean)
        if np.count_nonzero(mask) < MIN_USABLE_FRACTION * np.count_nonzero(base_mask()):
            return None
        small, small_mask, half = self._template(crop, mask, scale)
        small = terrain_detail(small)
        candidates = []
        for region in self.coarse_detail:
            candidates.extend(self._peaks(region, scale, small, small_mask, half,
                                          count=3, distinct=12, detail=True))
        fine, fine_mask, half = self._template(crop, mask, scale * 4)
        fine = terrain_detail(fine)
        verified = []
        for candidate in self._distinct(candidates, 6, radius=12):
            hit = self._fine_match(candidate, fine, fine_mask, half, 4)
            if hit is not None:
                verified.append(hit)
        verified.sort(key=lambda hit: hit.score, reverse=True)
        if not verified or verified[0].score < GLOBAL_SCORE:
            return None
        if len(verified) > 1 and verified[0].score - verified[1].score < GLOBAL_MARGIN:
            return None
        return verified[0]

    # ── 全局搜索 ────────────────────────────────────────────────────────
    def find(self, crop: np.ndarray) -> TerrainMatch | None:
        if not minimap_visible(crop):
            return None
        crop, clean, _, fogged = self._prepare(crop)
        if fogged:
            return None
        if self.fine_detail and len(self.fine_detail) == len(self.images):
            best = self._detail_search(crop, clean, SCALES[0])
            if best is not None:
                return best
        best = self._rank(crop, clean, SCALES)
        if best is not None:
            return best
        # 飞行/坐骑会把小地图缩小，固定尺度搜不到时扩大搜索范围再试一次
        return self._rank(crop, clean, WIDE_SCALES[::2], minimum=GLOBAL_SCORE + 0.04)

    def _rank(self, crop: np.ndarray, clean: np.ndarray, scales, *,
              minimum: float = GLOBAL_SCORE) -> TerrainMatch | None:
        hits: list[TerrainMatch] = []
        for scale in scales:
            template, mask, half = self._template(crop, clean, scale)
            if not mask.any():
                continue
            for region in self.images:
                hits.extend(self._peaks(region, scale, template, mask, half, count=3))
        ranked = self._distinct(hits, 6)
        refined: list[TerrainMatch] = []
        for hit in ranked:
            template, mask, half = self._template(crop, clean, hit.scale)
            refined.extend(self._peaks(hit.region, hit.scale, template, mask, half,
                                       around=(hit.x, hit.y, 24.0)))
        if not refined:
            return None
        ranked = self._distinct(refined, 2)
        best = ranked[0]
        margin = best.score - ranked[1].score if len(ranked) > 1 else None
        if best.score < minimum:
            return None
        if margin is not None and margin < GLOBAL_MARGIN:
            return None
        return best

    # ── 局部跟踪 ────────────────────────────────────────────────────────
    def _local(self, crop: np.ndarray, clean: np.ndarray, anchor: TerrainMatch,
               radius: float) -> TerrainMatch | None:
        if anchor.detailed:
            usable = detail_mask(crop, clean)
            if np.count_nonzero(usable) < MIN_USABLE_FRACTION * np.count_nonzero(base_mask()):
                return None
            # 长时间丢失交给异步全图搜索，避免前台逐帧扫描超大窗口。
            fine, mask, half = self._template(crop, usable, anchor.scale * 4)
            return self._fine_match(anchor, terrain_detail(fine), mask, half, min(radius, 48))
        template, mask, half = self._template(crop, clean, anchor.scale)
        hits = self._peaks(anchor.region, anchor.scale, template, mask, half,
                           around=(anchor.x, anchor.y, radius), count=2)
        if not hits:
            return None
        return hits[0]

    def accept(self, hit: TerrainMatch, now: float):
        self.last, self.last_at = hit, now
        self.candidate = None
        return hit.position, hit.score

    def track(self, crop: np.ndarray, now: float):
        self.visible = minimap_visible(crop)
        if self.last is None or not self.visible:
            return None
        age = now - self.last_at
        if age > self.NEARBY_RECOVERY_SECONDS or (self.last.detailed and age > HOLD_SECONDS):
            return None
        anchor = self.last
        dt = max(0.0, age)
        radius = 10.0 + MAX_SPEED * dt
        crop, clean, _, fogged = self._prepare(crop)
        if fogged:
            return None
        hit = self._local(crop, clean, anchor, radius)
        if hit is None:
            return None
        distance = math.hypot(hit.x - anchor.x, hit.y - anchor.y)
        minimum = GLOBAL_SCORE if age > 0.5 else TRACK_SCORE
        if hit.score < minimum or distance > radius:
            return None
        return self.accept(hit, now)

    def confirm(self, proposal: TerrainMatch | None, crop: np.ndarray, sampled: float, now: float):
        if proposal is None or not minimap_visible(crop) or now - sampled > self.SEARCH_RESULT_SECONDS:
            self.candidate = None
            return None
        crop, clean, _, fogged = self._prepare(crop)
        if fogged:
            self.candidate = None
            return None
        radius = 10.0 + MAX_SPEED * (now - sampled)
        hit = self._local(crop, clean, proposal, radius)
        if hit is None or hit.score < TRACK_SCORE:
            self.candidate = None
            return None
        previous = self.candidate
        self.candidate = hit, now
        if previous:
            old, stamp = previous
            gap = now - stamp
            if (old.region == hit.region and 0 < gap <= HOLD_SECONDS
                    and math.hypot(old.x - hit.x, old.y - hit.y) <= 10 + MAX_SPEED * gap):
                return self.accept(hit, now)
        return None
