"""Match a dish title and its own upward 35% tag. No colour-only fallback."""
from functools import lru_cache
from pathlib import Path
import argparse
import time
import home_quick as q
import re
import unicodedata

import cv2
import numpy as np

TARGETS = ("腿扒千层", "暖洋洋炖菜")


def clean(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def eligible_name(text):
    return any(word in clean(text) for word in TARGETS)


@lru_cache(maxsize=1)
def reference():
    return np.load(Path(__file__).parent / "home_loop" / "price35.npy", allow_pickle=False)


def straighten(bgr):
    return cv2.warpAffine(bgr, cv2.getRotationMatrix2D((37, 22), 30, 1), (75, 45))


def price_up(patch, ocr):
    """Check arrow and both digits separately, then read the deskewed percentage."""
    ref = reference()
    if patch.shape != ref.shape:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    if cv2.inRange(hsv, (65, 40, 60), (105, 255, 255)).mean() < 65:
        return False
    img, sample = straighten(patch), straighten(ref)
    for left, right, threshold in [(8, 21, .76), (22, 36, .81), (36, 50, .81), (50, 65, .55)]:
        area = np.s_[12:34, left:right]
        score = cv2.matchTemplate(img[area], sample[area], cv2.TM_CCOEFF_NORMED)[0, 0]
        if not score >= threshold:
            return False
    for scale in (5, 4, 6, 3):
        text = clean(ocr.recognize(img, scale=scale).get("text", ""))
        if re.fullmatch(r"[^0-9%+\-]*35%[^0-9%]*", text):
            return True
    return False


def inspect_card(card, ocr):
    """Accept only one tightly bounded card. Keep neighbouring prices out."""
    if not card.size:
        return "", False
    normalized = cv2.resize(card, (427, 157))
    title = clean(ocr.recognize(normalized[6:60, 9:337], scale=2).get("text", ""))
    if not eligible_name(title):
        return title, False
    corner = normalized[65:, 310:]
    candidates = []
    for s in (1., .98, 1.02, .96, 1.04, .92, 1.08):
        ref = cv2.resize(reference(), None, fx=s, fy=s)
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(corner, ref, cv2.TM_CCOEFF_NORMED))
        if score > .8:
            h, w = ref.shape[:2]
            candidates.append((score, cv2.resize(corner[y:y+h, x:x+w], (75, 45))))
    return title, any(price_up(img, ocr) for _, img in sorted(candidates, key=lambda item: -item[0]))




def cards(frame, ocr):
    for y in range(349, 857, 169):
        for x in (875, 1315):
            card = frame[y:y+157, x:x+427]
            name, ok = inspect_card(card, ocr)
            if eligible_name(name):
                yield dict(text=name, x=x+213, y=y+78, sell=ok), card


def find_target_cards(image, ocr):
    if 2.5 < image.shape[1]/image.shape[0] < 2.95:
        name, ok = inspect_card(image, ocr)
        return [dict(text=name, sell=ok)] if eligible_name(name) else []
    return [item for item, _ in cards(cv2.resize(image, (2560, 1440)), ocr)]


@lru_cache(maxsize=1)
def button_label():
    return np.load(Path(__file__).parent / "home_loop" / "sell_button.npy", allow_pickle=False)


def sell_button(f):
    # The two headers can be obscured while inventory cards move.
    region = cv2.cvtColor(f[1110:1225,2010:2250], cv2.COLOR_BGR2GRAY)
    match = cv2.matchTemplate(region, button_label(), cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(match)
    if score < .80:
        return None
    x, y = 2045 + dx, 1131 + dy
    for offset in (-160, 160):
        patch = f[y-12:y+12, x+offset-24:x+offset+24]
        yellow = cv2.inRange(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV),
                             (15, 65, 175), (35, 255, 255))
        if yellow.mean() < 180:
            return None
    return x, y


def sale_frame(home):
    for _ in range(8):
        f = home.frame()
        button = sell_button(f)
        if button:
            return f, button
        time.sleep(.2)
    raise RuntimeError("未找到右下角黄色出售按钮，已停止")


def check_selection(home, f, count):
    # The dark quantity bands follow the slight tilt of the sales sheet.
    for i in range(16):
        row, col = divmod(i, 4)
        x = 1885 + 145*col - 6*row
        y = 570 + 157*row + 5*col
        dark = (f[y:y+14, x:x+80].mean(2) < 125).mean()
        q.require(dark > .45 if i < count else dark < .15, "出售栏与本轮选择不符，停止出售")


def marked_card(f, ocr):
    # A scrolled row can start between grid lines. Anchor to the card's badge.
    scores = cv2.matchTemplate(f[340:1160,860:1755], reference(), cv2.TM_CCOEFF_NORMED)
    peaks = cv2.dilate(scores, np.ones((55,85),np.uint8))
    for dy,dx in zip(*np.where((scores == peaks) & (scores > .8))):
        x,y = 860+int(dx)-346, 340+int(dy)-94
        if not (858 <= x <= 1330 and 338 <= y <= 1010):
            continue
        name, ok = inspect_card(f[y:y+157,x:x+427], ocr)
        if ok:
            return dict(text=name, x=x+213, y=y+78)


def sell_home(home):
    q.log("检查涨价料理，仅出售 ↑35%")
    f = home.frame()
    if not sell_button(f):
        f = home.navigate()
        q.require("货品出售" in home.text(f, (219,1010,550,1200)), "未找到货品出售入口")
        home.click((410,1120), 1.6)
    count = 0
    sorted_once = False
    while True:
        f, _ = sale_frame(home)
        check_selection(home, f, count)
        # Each selection compacts the inventory. Never reuse a previous coordinate.
        target = marked_card(f, home.ocr)
        if target is None:
            # Bring marked items below the fold into view once.
            if (not sorted_once and "按涨幅进行排序" in home.text(f, (1280,1184,1510,1260))
                    and f[1215:1225,1638:1650].mean() - f[1215:1225,1528:1545].mean() > 45):
                sorted_once = True
                home.click((1565,1221), 1)
                continue
            def validate(image):
                q.require(sell_button(image), "背包滚动时出售面板发生变化")
                check_selection(home,image,count)
            q.log("扫描背包其他行")
            target = home.search_list(f, (880,350,1730,1120),
                                      lambda image: marked_card(image,home.ocr), validate)
            if not target:
                break
        item = target
        x, y = item["x"], item["y"]
        fresh = home.frame()
        current = fresh[y-78:y+79, x-213:x+214]
        title, marked = inspect_card(current, home.ocr)
        q.require(marked and re.sub(r"\W","",title) == re.sub(r"\W","",item["text"]),
                  "卡片已变化，取消出售")
        q.require(count < 16, "出售栏已满")
        q.log(f"选择 {item['text']} ↑35% · 默认全卖")
        home.click((x,y), 1)
        count += 1
    if count:
        f, button = sale_frame(home)
        check_selection(home, f, count)
        q.log("点击右下角出售")
        home.click(button, .8)
        prompt = home.frame()
        q.require("是否确认出售选中的货品" in home.text(prompt, (900,635,1670,747))
                  and "确认" in home.text(prompt, (1480,820,1810,915)), "未确认出售弹窗，停止")
        home.click((1670,880), 1)
        q.require("获得" in home.text(home.frame(), (1070,419,1470,511)), "出售结果未知，请手动核对")
        q.log(f"已出售 {count} 组")
        home.click((1280,1070), 1)
    else:
        q.log("扫描背包未找到符合 ↑35% 的指定料理")
    sale_frame(home)
    home.esc()
    q.require(q.hub(home.frame()), "未返回家园中枢")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--image", default="")
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args()
    ocr = q.BoxOcrWorker()
    try:
        if args.image:
            image = cv2.imdecode(np.fromfile(args.image, dtype=np.uint8), cv2.IMREAD_COLOR)
            print(find_target_cards(image, ocr))
            return
        home = q.Home(args.hwnd or q.hr.find_game_window(), ocr)
        if args.dry_run:
            print(find_target_cards(home.frame(), ocr))
        else:
            sell_home(home)
    finally:
        ocr.close()


if __name__ == "__main__":
    main()
