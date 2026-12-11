"""自动出售涨价料理（只卖指定菜名，且必须带 35% 涨幅标记）。

规则（按用户要求）：
  - 只认菜名后缀：包含「金麦腿扒千层」或「暖洋洋炖菜」，前面的品质前缀不管；
  - 必须带 35% 涨幅角标；
  - 点卡片选中 → 点「出售」。

用法：
    python engine\\sell_runner.py            # 真卖（前台点击）
    python engine\\sell_runner.py --dry-run  # 只列出会卖哪些，不点击
    python engine\\sell_runner.py --image x.png --dry-run  # 用截图离线验证
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import home_runner as hr  # noqa: E402  复用抓屏/点击/前台切换

TEMPLATE_DIR = HERE / "home_loop"
TARGETS = ("金麦腿扒千层", "暖洋洋炖菜")
BADGE = "badge35.png"
BADGE_SOURCE_WIDTH = 1629        # badge 模板来自这张截图，按比例缩放后再匹配
BADGE_MIN_SCORE = 0.55
TEAL_MIN_RATIO = 0.02   # 35% 角标的青绿占比，和模板分数取或


def find_target_cards(image: np.ndarray, ocr) -> list[dict]:
    """OCR 出所有菜名，挑出目标菜品，并标出各自是否带 35% 角标。"""
    height, width = image.shape[:2]
    # 只识别左侧背包区，省时间也避免右侧“货品出售”字样干扰
    left = image[:, : int(width * 0.62)]
    data = ocr.recognize(left, scale=1.0)
    badge_template = cv2.imread(str(TEMPLATE_DIR / BADGE), cv2.IMREAD_COLOR)
    cards: list[dict] = []
    for line in data.get("lines", []):
        text = str(line.get("text", "")).replace(" ", "")
        if not any(name in text for name in TARGETS):
            continue
        x, y, w, h = line["x"], line["y"], line["w"], line["h"]
        # 角标在卡片右上：以菜名框为基准向右上找
        area = image[max(0, int(y) - 40): int(y) + int(h) + 80,
                     int(x) + int(w) - 20: min(width, int(x) + int(w) + 420)]
        score = 0.0
        teal = 0.0
        if area.size:
            hsv = cv2.cvtColor(area, cv2.COLOR_BGR2HSV)
            teal = float(cv2.inRange(hsv, (70, 60, 60), (105, 255, 255)).mean()) / 255.0
        if badge_template is not None and area.size:
            ratio = width / BADGE_SOURCE_WIDTH
            size = (max(8, int(badge_template.shape[1] * ratio)),
                    max(8, int(badge_template.shape[0] * ratio)))
            tpl = cv2.resize(badge_template, size, interpolation=cv2.INTER_CUBIC)
            if tpl.shape[0] <= area.shape[0] and tpl.shape[1] <= area.shape[1]:
                result = cv2.matchTemplate(area, tpl, cv2.TM_CCOEFF_NORMED)
                _, score, _, _ = cv2.minMaxLoc(result)
        cards.append({
            "text": text,
            "x": int(x + w // 2),
            "y": int(y + h + 45),          # 菜名下方 = 卡片内部，点它即选中
            "badge": round(float(score), 3),
            "teal": round(teal, 3),
            "sell": score >= BADGE_MIN_SCORE or teal >= TEAL_MIN_RATIO,
        })
    return cards


def find_sell_button(image: np.ndarray, ocr) -> tuple[int, int] | None:
    """在右侧面板找「出售」按钮。"""
    height, width = image.shape[:2]
    right = image[int(height * 0.55):, int(width * 0.62):]
    data = ocr.recognize(right, scale=1.0)
    for line in data.get("lines", []):
        if "出售" not in str(line.get("text", "")):
            continue
        x = int(line["x"] + line["w"] / 2 + width * 0.62)
        y = int(line["y"] + line["h"] / 2 + height * 0.55)
        return x, y
    return None


def run(dry_run: bool, image_path: str, hwnd: int | None) -> int:
    from resource_updater import BoxOcrWorker

    ocr = BoxOcrWorker()
    previous = 0
    try:
        if image_path:
            image = cv2.imread(image_path, cv2.IMREAD_COLOR)
            if image is None:
                hr.report("init", f"读不到图片：{image_path}")
                return 1
        else:
            hwnd = hwnd or hr.find_game_window()
            if not hwnd:
                hr.report("init", "没有找到游戏窗口")
                return 1
            if not dry_run:
                previous = hr.bring_to_front(hwnd)
            image = hr.grab(hwnd)
            if image is None:
                hr.report("init", "抓不到画面")
                return 1

        cards = find_target_cards(image, ocr)
        hr.report("scan", f"识别到 {len(cards)} 张目标菜品",
                  cards=[{k: c[k] for k in ("text", "badge", "teal", "sell")} for c in cards])
        targets = [c for c in cards if c["sell"]]
        if not targets:
            hr.report("done", "没有需要出售的涨价料理")
            return 0

        if not dry_run:
            for card in targets:
                hr.focus_click(hwnd, card["x"], card["y"])
                time.sleep(0.45)
            time.sleep(0.4)
            refreshed = hr.grab(hwnd)
            button = find_sell_button(refreshed, ocr) if refreshed is not None else None
            if button is None:
                hr.report("sell", "没找到「出售」按钮，已选中的商品请手动确认")
                return 2
            hr.focus_click(hwnd, button[0], button[1])
            time.sleep(1.2)

        hr.report("done", f"已出售 {len(targets)} 种：{[c['text'] for c in targets]}")
        return 0
    finally:
        ocr.close()
        if previous:
            hr.restore_foreground(previous)


def main() -> None:
    parser = argparse.ArgumentParser(description="自动出售涨价料理")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--image", default="")
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args()
    sys.exit(run(args.dry_run, args.image, args.hwnd or None))


if __name__ == "__main__":
    main()
