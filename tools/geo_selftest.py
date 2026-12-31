"""定位器离线自测（不需要游戏窗口）。

用法：
    python tools\\geo_selftest.py

做四件事：
  1. 合成帧定位：从底图取一小块放大成小地图，看能否回到原坐标；
  2. 连续跟踪：把窗口平移 4/8/12 像素，看输出是否等量移动；
  3. 负样本：纯色 / 噪声 / 整片雾区，必须全部拒绝；
  4. 真实截图（存在时）：验证真实小地图能否定位。
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "engine"))

from geo_locator import (CENTER, FRAME_SIZE, RADIUS, TEMPLATE_RADIUS, TerrainMatch,
                         TerrainTracker, base_mask, fog_mask)

import os
MAPS = PROJECT / "engine" / "maps_cache"
SAMPLES = Path(os.environ.get("APTOOLS_GEO_SAMPLES_DIR", str(PROJECT / "tests_benchmark" / "geo_samples")))
REAL_SAMPLES = [
    ("current-locator/minimap.png", "xysg", 201, 507),
    ("mount-run-search-final/search-final-minimap.png", "fls", 553, 312),
    ("mount-run-calibration-final/flying-minimap.png", "fls", 541, 307),
    ("mount-run-flying-final/search-minimap.png", "fls", 553, 312),
]


def load_maps() -> dict[str, np.ndarray]:
    maps = {}
    for name in ("xysg", "fls", "xll"):
        image = cv2.imread(str(MAPS / f"{name}_z7_d8.png"), cv2.IMREAD_COLOR)
        if image is None:
            raise SystemExit(f"缺少底图缓存：{MAPS / (name + '_z7_d8.png')}")
        maps[name] = image
    return maps


def synthetic(img: np.ndarray, cx: int, cy: int, scale: float = 1.70) -> np.ndarray:
    half = round(TEMPLATE_RADIUS * scale / 8)
    patch = img[cy - half:cy + half + 1, cx - half:cx + half + 1]
    patch = cv2.resize(patch, (2 * RADIUS, 2 * RADIUS), interpolation=cv2.INTER_LINEAR)
    patch = cv2.GaussianBlur(patch, (3, 3), 0.6)
    canvas = np.zeros((FRAME_SIZE[1], FRAME_SIZE[0], 3), np.uint8)
    top, left = CENTER[1] - RADIUS, CENTER[0] - RADIUS
    canvas[top:top + 2 * RADIUS, left:left + 2 * RADIUS] = patch
    # 游戏里小地图外圈有一条亮边，可见性检测依赖它
    cv2.circle(canvas, CENTER, RADIUS - 1, (210, 210, 215), 2)
    return canvas


def disc_to_roi(disc: np.ndarray) -> np.ndarray:
    canvas = np.zeros((FRAME_SIZE[1], FRAME_SIZE[0], 3), np.uint8)
    size = disc.shape[0]
    half = size // 2
    top, left = CENTER[1] - half, CENTER[0] - half
    canvas[top:top + size, left:left + size] = disc
    return canvas


def main() -> None:
    maps = load_maps()
    tracker = TerrainTracker(maps)
    failures = 0

    print("[1/4] 合成帧定位")
    for region, cx, cy in (("xysg", 500, 500), ("xysg", 700, 300), ("fls", 420, 610)):
        started = time.time()
        hit = tracker.find(synthetic(maps[region], cx, cy))
        cost = (time.time() - started) * 1000
        if hit is None:
            print(f"      [FAIL] {region} ({cx},{cy}) 未定位  {cost:.0f}ms")
            failures += 1
            continue
        error = math.hypot(hit.x - cx, hit.y - cy)
        ok = hit.region == region and error <= 3
        failures += 0 if ok else 1
        print(f"      [{'PASS' if ok else 'FAIL'}] {region} ({cx},{cy}) -> "
              f"{hit.region} ({hit.x:.1f},{hit.y:.1f}) err={error:.1f} "
              f"score={hit.score:.3f} {cost:.0f}ms")

    print("[2/4] 连续跟踪")
    tracker.reset()
    hit = tracker.find(synthetic(maps["xysg"], 500, 500))
    if hit is None:
        print("      [FAIL] 无法获得初始定位")
        failures += 1
    else:
        tracker.accept(hit, 0.0)
        for step in (4, 8, 12):
            result = tracker.track(synthetic(maps["xysg"], 500 + step, 500 + step // 2), step * 0.05)
            expected = (500 + step) * 8
            actual = result[0][1] if result else None
            ok = actual is not None and abs(actual - expected) <= 12
            failures += 0 if ok else 1
            print(f"      [{'PASS' if ok else 'FAIL'}] +{step}px -> {actual} (期望 {expected})")

    print("[3/4] 负样本")
    empty = np.full((FRAME_SIZE[1], FRAME_SIZE[0], 3), 128, np.uint8)
    rng = np.random.default_rng(0)
    noise = rng.integers(0, 255, (FRAME_SIZE[1], FRAME_SIZE[0], 3), dtype=np.uint8)
    fog = np.full((FRAME_SIZE[1], FRAME_SIZE[0], 3), 24, np.uint8)
    cv2.circle(fog, CENTER, RADIUS, (30, 30, 30), -1)
    for label, image in (("纯色", empty), ("噪声", noise), ("雾区", fog)):
        result = tracker.find(image)
        ok = result is None
        failures += 0 if ok else 1
        print(f"      [{'PASS' if ok else 'FAIL'}] {label} -> {result}")

    print("[4/4] 真实截图")
    for sample, region, x, y in REAL_SAMPLES:
        path = SAMPLES / sample
        if not path.is_file():
            print(f"      [SKIP] {path} 不存在")
            continue
        disc = cv2.imread(str(path), cv2.IMREAD_COLOR)
        started = time.time()
        hit = tracker.find(disc_to_roi(disc))
        cost = (time.time() - started) * 1000
        if hit is None or hit.region != region or math.hypot(hit.x - x, hit.y - y) > 3:
            print(f"      [FAIL] {path.name} -> {hit}")
            failures += 1
            continue
        tracker.reset()
        tracker.accept(hit, 0.0)
        if tracker.track(empty, 0.05) is not None or tracker.track(disc_to_roi(disc), 0.5) is None:
            print(f"      [FAIL] {path.name} 遮挡后恢复失败")
            failures += 1
            continue
        print(f"      [PASS] {path.name} -> {hit.region} "
              f"({hit.x:.1f},{hit.y:.1f}) score={hit.score:.3f} {cost:.0f}ms")

    print()
    print("全部通过" if failures == 0 else f"有 {failures} 项失败")
    sys.exit(0 if failures == 0 else 1)


if __name__ == "__main__":
    main()
