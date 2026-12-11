"""自动磨坊：按顺序把七种产物各生产一轮（数量取 MAX）。

流程（对应录像）：
    磨坊面板 → 点产物卡 → 点 MAX → 点「开始生产」→ 下一个

用法：
    python engine\\mill_runner.py                 # 真跑（前台点击）
    python engine\\mill_runner.py --dry-run       # 只报告，不点击
    python engine\\mill_runner.py --verify x.png  # 用截图校验坐标与 OCR
    python engine\\mill_runner.py --order 盐,金麦面粉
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

# 产物卡中心（按 2560x1440 量出，存成比例，换分辨率也能用）
PRODUCT_POS = {
    "盐": (0.2344, 0.2014),
    "金麦面粉": (0.3516, 0.2014),
    "新月薯泥": (0.2344, 0.2951),
    "狼椒粉": (0.3516, 0.2951),
    "红茄酱": (0.2344, 0.3889),
    "玉米粉": (0.3516, 0.3889),
    "派派粉": (0.2344, 0.4826),
}
DEFAULT_ORDER = ("新月薯泥", "红茄酱", "玉米粉", "派派粉", "金麦面粉", "狼椒粉", "盐")
MAX_POS = (0.8656, 0.7646)          # 数量条最右的 MAX
START_POS = (0.8195, 0.8326)        # 开始生产
FINISHED_POS = (0.1668, 0.5361)     # 左侧「制作完成！」卡


def at(image: np.ndarray, pos: tuple[float, float]) -> tuple[int, int]:
    h, w = image.shape[:2]
    return int(w * pos[0]), int(h * pos[1])


def verify(image: np.ndarray) -> int:
    from resource_updater import BoxOcrWorker

    ocr = BoxOcrWorker()
    try:
        data = ocr.recognize(image)
        boxes = [(str(ln.get("text", "")).replace(" ", ""),
                  int(ln["x"] + ln["w"] / 2), int(ln["y"] + ln["h"] / 2))
                 for ln in data.get("lines", [])]
        h, w = image.shape[:2]
        for name, pos in PRODUCT_POS.items():
            x, y = at(image, pos)
            near = min(boxes, key=lambda b: (b[1] - x) ** 2 + (b[2] - y) ** 2, default=None)
            dist = -1 if near is None else int(((near[1] - x) ** 2 + (near[2] - y) ** 2) ** 0.5)
            print(f"  {name:6s} 卡片点=({x},{y})  最近文字={near[0] if near else '-'} "
                  f"距离={dist}px")
        for label, pos in (("MAX", MAX_POS), ("开始生产", START_POS), ("制作完成", FINISHED_POS)):
            x, y = at(image, pos)
            near = min(boxes, key=lambda b: (b[1] - x) ** 2 + (b[2] - y) ** 2, default=None)
            print(f"  {label:6s} 点=({x},{y})  最近文字={near[0] if near else '-'}")
        print("  画面尺寸:", w, "x", h)
        return 0
    finally:
        ocr.close()


def run(dry_run: bool, order: tuple[str, ...], hwnd: int | None, collect_first: bool,
        verify_title: bool = True) -> int:
    hwnd = hwnd or hr.find_game_window()
    if not hwnd:
        hr.report("init", "没有找到游戏窗口")
        return 1
    previous = hr.bring_to_front(hwnd) if not dry_run else 0
    try:
        frame = hr.grab(hwnd)
        if frame is None:
            hr.report("init", "抓不到画面")
            return 1
        h, w = frame.shape[:2]
        hr.report("init", f"窗口 {hwnd} 画面 {w}x{h}")

        from resource_updater import BoxOcrWorker
        ocr = BoxOcrWorker()
        try:
            text = ocr.recognize(frame).get("text", "").replace(" ", "")
        finally:
            ocr.close()
        if "磨坊" not in text or "开始生产" not in text:
            hr.report("open", "当前不在磨坊面板，请先点开磨坊再运行")
            return 2

        if collect_first:
            x, y = at(frame, FINISHED_POS)
            hr.report("collect", f"先收取已完成产物 ({x},{y})")
            if not dry_run:
                hr.focus_click(hwnd, x, y)
                time.sleep(0.8)

        done = []
        for name in order:
            pos = PRODUCT_POS.get(name)
            if pos is None:
                hr.report("skip", f"未知产物：{name}")
                continue
            x, y = at(frame, pos)
            hr.report("select", f"选择「{name}」 ({x},{y})")
            if dry_run:
                done.append(name)
                continue
            hr.focus_click(hwnd, x, y)
            time.sleep(0.45)
            # 用右侧大标题确认选中的确实是这个产物，避免点错卡片
            if verify_title:
                shot = hr.grab(hwnd)
                if shot is not None:
                    hh, ww = shot.shape[:2]
                    panel = shot[int(hh * 0.09):int(hh * 0.16), int(ww * 0.63):int(ww * 0.86)]
                    panel = cv2.resize(panel, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
                    with_ocr = BoxOcrWorker()
                    try:
                        got = with_ocr.recognize(panel).get("text", "").replace(" ", "")
                    finally:
                        with_ocr.close()
                    if name not in got:
                        hr.report("skip", f"选中校验失败：期望「{name}」实际「{got[:12]}」，跳过")
                        continue
            mx, my = at(frame, MAX_POS)
            hr.focus_click(hwnd, mx, my)
            time.sleep(0.25)
            sx, sy = at(frame, START_POS)
            hr.focus_click(hwnd, sx, sy)
            time.sleep(0.7)
            done.append(name)

        hr.report("done", f"磨坊完成 {len(done)} 种：{done}")
        return 0
    finally:
        if previous:
            hr.restore_foreground(previous)


def main() -> None:
    parser = argparse.ArgumentParser(description="自动磨坊")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify", default="", help="用截图校验坐标")
    parser.add_argument("--order", default="", help="逗号分隔的产物顺序")
    parser.add_argument("--no-collect", action="store_true", help="不先收取已完成产物")
    parser.add_argument("--no-verify", action="store_true", help="跳过选中标题校验")
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args()

    if args.verify:
        image = cv2.imread(args.verify, cv2.IMREAD_COLOR)
        if image is None:
            print("读不到图片")
            return
        sys.exit(verify(image))

    order = tuple(p.strip() for p in args.order.split(",") if p.strip()) or DEFAULT_ORDER
    sys.exit(run(args.dry_run, order, args.hwnd or None, not args.no_collect,
                 not args.no_verify))


if __name__ == "__main__":
    main()
