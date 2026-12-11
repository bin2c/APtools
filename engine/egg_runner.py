"""孵化桩助手：把空闲的孵化桩用蛋填满。

规则（按用户要求）：
  - 逐个点左边 4 个孵化桩；
  - 右侧按钮显示「取消孵化」= 这个桩正在孵，直接跳过；
  - 显示「开始孵化」= 空闲，选一颗蛋（有蛋就选）→ 点开始孵化 → 有确认框就点确定。

用法：
    python engine\\egg_runner.py                # 真跑
    python engine\\egg_runner.py --dry-run      # 只报告每个桩的状态，不点击
    python engine\\egg_runner.py --verify x.png # 用截图校验坐标/OCR
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import home_runner as hr  # noqa: E402

# 4 个孵化桩在左侧列表里的位置（2560x1440 量出，存比例）
SLOT_POS = [
    (0.1621, 0.5674),
    (0.1621, 0.6326),
    (0.1621, 0.6993),
    (0.1621, 0.7646),
]
FIRST_EGG = (0.3016, 0.1979)      # 蛋格第一格
START_BTN = (0.7875, 0.8326)      # 开始孵化 / 取消孵化
BUTTON_CROP = (0.63, 0.78, 0.90, 0.88)   # 右侧按钮区域 x1,y1,x2,y2


def at(image: np.ndarray, pos: tuple[float, float]) -> tuple[int, int]:
    h, w = image.shape[:2]
    return int(w * pos[0]), int(h * pos[1])


def crop(image: np.ndarray, box) -> np.ndarray:
    h, w = image.shape[:2]
    x1, y1, x2, y2 = box
    return image[int(h * y1):int(h * y2), int(w * x1):int(w * x2)]


def read_button(ocr, image: np.ndarray) -> str:
    panel = crop(image, BUTTON_CROP)
    panel = cv2.resize(panel, None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
    return ocr.recognize(panel).get("text", "").replace(" ", "")


def find_confirm(ocr, image: np.ndarray) -> tuple[int, int] | None:
    """确认弹窗里的「确定」按钮。"""
    data = ocr.recognize(image)
    for line in data.get("lines", []):
        if "确定" in str(line.get("text", "")).replace(" ", ""):
            return int(line["x"] + line["w"] / 2), int(line["y"] + line["h"] / 2)
    return None


def verify(image_path: str) -> None:
    from resource_updater import BoxOcrWorker

    image = cv2.imread(image_path, cv2.IMREAD_COLOR)
    if image is None:
        print("读不到图片")
        return
    ocr = BoxOcrWorker()
    try:
        print("标题区域:", ocr.recognize(crop(image, (0.02, 0.10, 0.26, 0.21))).get("text", ""))
        print("右侧按钮:", read_button(ocr, image))
        print("确认框:", find_confirm(ocr, image))
    finally:
        ocr.close()


def run(dry_run: bool, hwnd: int | None, confirm: bool) -> int:
    from resource_updater import BoxOcrWorker

    hwnd = hwnd or hr.find_game_window()
    if not hwnd:
        hr.report("init", "没有找到游戏窗口")
        return 1
    previous = hr.bring_to_front(hwnd) if not dry_run else 0
    ocr = BoxOcrWorker()
    started = 0
    try:
        frame = hr.grab(hwnd)
        if frame is None:
            hr.report("init", "抓不到画面")
            return 1
        title = ocr.recognize(crop(frame, (0.02, 0.10, 0.26, 0.21))).get("text", "")
        if "孵化" not in title:
            hr.report("open", f"当前不是孵化桩界面（标题读到「{title[:12]}」），请先点开孵化桩")
            return 2

        for index, pos in enumerate(SLOT_POS, start=1):
            x, y = at(frame, pos)
            hr.report("slot", f"第 {index} 个孵化桩 ({x},{y})")
            if dry_run:
                continue
            hr.focus_click(hwnd, x, y)
            time.sleep(0.5)
            shot = hr.grab(hwnd)
            if shot is None:
                break
            button = read_button(ocr, shot)
            hr.report("slot", f"第 {index} 个：按钮读到「{button[:10]}」")
            if "取消孵化" in button:
                continue
            if "开始孵化" not in button:
                hr.report("slot", f"第 {index} 个：按钮状态不明，跳过")
                continue
            ex, ey = at(shot, FIRST_EGG)
            hr.focus_click(hwnd, ex, ey)
            time.sleep(0.4)
            bx, by = at(shot, START_BTN)
            hr.focus_click(hwnd, bx, by)
            time.sleep(0.7)
            started += 1
            if confirm:
                after = hr.grab(hwnd)
                target = find_confirm(ocr, after) if after is not None else None
                if target:
                    hr.report("confirm", f"确认弹窗，点确定 {target}")
                    hr.focus_click(hwnd, target[0], target[1])
                    time.sleep(0.8)

        hr.report("done", f"完成：新开 {started} 个孵化桩")
        return 0
    finally:
        ocr.close()
        if previous:
            hr.restore_foreground(previous)


def main() -> None:
    parser = argparse.ArgumentParser(description="自动孵化")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify", default="")
    parser.add_argument("--no-confirm", action="store_true", help="不自动点确定")
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args()

    if args.verify:
        verify(args.verify)
        return
    sys.exit(run(args.dry_run, args.hwnd or None, not args.no_confirm))


if __name__ == "__main__":
    main()
