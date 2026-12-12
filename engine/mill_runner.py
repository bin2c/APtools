"""Locate mills, product cards and controls by their visible artwork."""
import argparse
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np

PRODUCTS = ("盐", "金麦面粉", "新月薯泥", "狼椒粉", "红茄酱", "玉米粉", "派派粉")
DEFAULT_ORDER = ("新月薯泥", "红茄酱", "玉米粉", "派派粉", "金麦面粉", "狼椒粉", "盐")


@lru_cache(maxsize=1)
def marks():
    with np.load(Path(__file__).parent / "home_loop" / "mill.npz") as archive:
        return dict(archive)


def mills(f, reader=None):
    tile = marks()["mill"]
    scores = cv2.matchTemplate(f[205:1210,180:2060], tile, cv2.TM_CCOEFF_NORMED)
    peaks = cv2.dilate(scores, np.ones((101,101),np.uint8))
    found = []
    for y, x in zip(*np.where((scores == peaks) & (scores >= .76))):
        cx = int(x) + 180 + tile.shape[1]//2
        col = round((cx-404)/464)
        if 0 <= col < 4 and abs(cx-404-464*col) < 100:
            found.append((int(y)+205+tile.shape[0]//2, col, "磨坊"))
    return found


def locate(f, key):
    item = key in PRODUCTS
    mark = marks()["item"+str(PRODUCTS.index(key)) if item else key]
    x, y, r, b = (640,305,1610,1270) if item else (1580,940,2380,1320)
    scores = cv2.matchTemplate(f[y:b,x:r], mark, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx,dy) = cv2.minMaxLoc(scores)
    if score >= .82:
        return x+dx+mark.shape[1]//2, y+dy+mark.shape[0]//2


def opened(home, f):
    return "磨坊" in home.text(f, (60,160,420,340))


def selected(home, f, name):
    if name == "盐":
        scores = cv2.matchTemplate(f[260:335,1650:1820], marks()["salt_title"], cv2.TM_CCOEFF_NORMED)
        return scores.max() > .88
    return name in home.text(f,(1610,266,2130,333),3)


def produce(home, pending, collect=True):
    import home_runner as hr
    f = home.frame()
    if not opened(home, f):
        raise RuntimeError("未确认磨坊，未生产")
    if collect:
        for _ in range(8):
            done = hr._find(hr._ocr_lines(home.ocr, f[690:1290,200:660], 2), "制作完成")
            if not done:
                break
            home.click((200+done[0],690+done[1]), .9)
            f = home.frame()
            if not opened(home, f):
                raise RuntimeError("领取后未返回磨坊")
    for name in pending.copy():
        f = home.frame()
        if not opened(home, f):
            raise RuntimeError("已离开磨坊")
        if "空闲" not in home.text(f, (200,690,660,1290)):
            break
        card = locate(f, name)
        if not card:
            continue
        home.click(card)
        f = home.frame()
        maximum = locate(f, "maximum")
        if not maximum or not opened(home, f) or not selected(home, f, name):
            continue
        home.click(maximum, .4)
        f = home.frame()
        start = locate(f, "start")
        if not start or not opened(home, f) or not selected(home, f, name):
            continue
        # Never submit the same recipe twice across different mills.
        home.click(start, .9)
        pending.remove(name)
        print(f"磨坊已点击生产 · {name}", flush=True)


def main():
    from home_quick import Home, BoxOcrWorker, hr
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify")
    parser.add_argument("--order", default="")
    parser.add_argument("--no-collect", action="store_true")
    parser.add_argument("--hwnd", type=int)
    args = parser.parse_args()
    if args.verify or args.dry_run:
        f = cv2.imread(args.verify) if args.verify else hr.grab(args.hwnd or hr.find_game_window())
        f = cv2.resize(f, (2560,1440))
        print(mills(f), {k: locate(f,k) for k in (*PRODUCTS,"maximum","start")})
        return
    pending = [p.strip() for p in args.order.split(",") if p.strip()] or list(DEFAULT_ORDER)
    if not all(p in PRODUCTS for p in pending):
        parser.error("未知产物")
    hwnd = args.hwnd or hr.find_game_window()
    if not hwnd:
        parser.error("未找到游戏窗口")
    previous = hr.bring_to_front(hwnd)
    ocr = BoxOcrWorker()
    try:
        Home(hwnd, ocr).mills(pending, not args.no_collect)
    finally:
        ocr.close()
        if hr.USER32.GetForegroundWindow() == hwnd:
            hr.restore_foreground(previous)


if __name__ == "__main__":
    main()
