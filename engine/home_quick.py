"""APtools home actions. Input coordinates are normalized to the recorded client."""
import argparse
import os
import threading
import numpy as np
import re
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import home_runner as hr
from game_view import GameView
import homestead_buildings as grid
from resource_updater import BoxOcrWorker, send_key

SEEDS = [("脆心红萝", 30), ("红茄", 80), ("糖心包菜", 60), ("狼椒", 60),
         ("水灵瓜", 160), ("金沙南瓜", 160), ("派派", 60), ("月麻", 20), ("云棉", 40)]
cancelled = threading.Event()


def watch_stop():
    os.read(sys.stdin.fileno(), 1)
    cancelled.set()


def log(message):
    print(message, flush=True)


class StopQueue(RuntimeError):
    pass


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def match(frame, template, rect, threshold):
    x, y, r, b = rect
    require(template is not None, "缺少家园识别模板")
    score, cx, cy = hr.locate(template, frame[y:b, x:r])
    return (cx + x, cy + y) if score >= threshold else None


def hub(frame):
    return match(frame, hr.load("home_title.png"), (0, 0, 480, 180), .76)


def basket(frame, index):
    # Match the basket interior, not the grass behind the left icon.
    icon = hr.load("basket.png")
    require(icon is not None, "缺少篮子模板")
    # Search at half size, then refine only the matching area at native scale.
    x0 = 1280*index
    tile = icon[23:85, 19:86]
    small = cv2.resize(frame[550:1430,x0:x0+1280], (640,440))
    scores = cv2.matchTemplate(small, cv2.resize(tile,(34,31)), cv2.TM_CCOEFF_NORMED)
    _, peak, _, (x,y) = cv2.minMaxLoc(scores)
    if peak >= .55:
        x, y = x0+2*x, 550+2*y
        return match(frame, tile, (max(0,x-15), y-15, x+85, y+80), .76)


def orders(spec):
    fields = spec.split(",")
    require(len(fields) == len(SEEDS) and all(v.isdigit() for v in fields), "无效的购买清单")
    numbers = list(map(int, fields))
    require(all(0 <= n <= 15 for n in numbers) and any(numbers), "每种种子选择 0 至 15 包")
    return [(name, price, n) for (name, price), n in zip(SEEDS, numbers) if n]


def hatch_hits(f, name, box, threshold=.78):
    if not hasattr(hatch_hits, "data"):
        with np.load(hr.TEMPLATE_DIR / "hatch.npz") as archive:
            hatch_hits.data = dict(archive)
    ref = hatch_hits.data[name]
    x,y,r,b = box
    scores = cv2.matchTemplate(f[y:b,x:r], ref, cv2.TM_CCOEFF_NORMED)
    peaks = cv2.dilate(scores, np.ones((65,85), np.uint8))
    return [(x+int(dx)+ref.shape[1]//2, y+int(dy)+ref.shape[0]//2)
            for dy,dx in zip(*np.where((scores == peaks) & (scores >= threshold)))]


def hatch_popup(f):
    return bool(hatch_hits(f, "orb", (0,1080,750,1370), .72)
                or hatch_hits(f, "result", (675,1160,1180,1320), .85))


def egg_points(f):
    # The lower edge of the nest is common to all egg colours and status badges.
    hits = hatch_hits(f, "rim", (680,270,1550,1225), .83)
    points = [(x,y-66) for x,y in hits]
    return sorted(points, key=lambda p: (round((p[1]-322)/198),p[0]))


def busy_egg(f,x,y):
    strip = cv2.cvtColor(f[y+31:y+55,x-44:x+44], cv2.COLOR_BGR2HSV)
    green = cv2.inRange(strip,(32,60,45),(90,255,255)).mean()
    orange = cv2.inRange(strip,(10,105,170),(26,255,255)).mean()
    return green > 45 or orange > 150


class EggCursor:
    """One forward-only inventory pass shared by every incubator in this run."""
    def __init__(self):
        self.points = None
        self.scrolls = 0
        self.station = None
        self.uncertain = False

    def scroll(self, home, delta):
        home.wheel(1090,760,delta)
        time.sleep(.45)
        f = home.frame()
        require(home.incubator(f), "滚动蛋列表时已离开孵化桩")
        return f

    def choose(self, home, f, station):
        if self.station != station:
            if self.scrolls:
                # Opening a new station can reset the panel to its first row.
                f = self.scroll(home, self.scrolls+2)
                f = self.scroll(home, -self.scrolls)
            self.station = station
        if self.points is None:
            # The game can remember a scrolled inventory. Align only once.
            for _ in range(25):
                top = self.scroll(home,4)
                diff = cv2.absdiff(f[250:1200:4,700:1530:4],top[250:1200:4,700:1530:4])
                f = top
                if diff.mean() < 4:
                    break
            else:
                raise RuntimeError("未确认蛋列表顶部")
            self.points = egg_points(f)
        still = 0
        while True:
            while self.points:
                x,y = self.points.pop(0)
                # Recheck just the next slot. Never enumerate the page after a placement.
                local = hatch_hits(f, "rim", (x-80,y+40,x+80,y+92), .80)
                if not local:
                    self.uncertain = True
                    continue
                x,base = local[0]
                y = base-66
                if busy_egg(f,x,y):
                    continue
                home.click((x,y))
                f = home.frame()
                require(home.incubator(f), "选蛋后未识别到孵化桩")
                button = home.button(f)
                if button == "开始":
                    return True
                if button != "取消":
                    self.uncertain = True
            require(self.scrolls < 100, "未确认蛋列表底部")
            after = self.scroll(home,-1)
            a,b = (cv2.cvtColor(img[240:1210,700:1530],cv2.COLOR_BGR2GRAY)
                   for img in (f,after))
            f = after
            if cv2.absdiff(a,b).mean() < 4:
                still += 1
                if still >= 2:
                    require(not self.uncertain, "已遍历蛋列表，部分蛋状态未确认")
                    return False
                continue
            still = 0
            # Measure overlap instead of assuming one wheel notch equals one row.
            scores = cv2.matchTemplate(b,a[-290:],cv2.TM_CCOEFF_NORMED)[:,0]
            shift = len(scores)-1-int(scores.argmax())
            require(scores.max() >= .65 and 5 < shift < 650, "蛋列表滚动距离未确认")
            self.scrolls += 1
            self.points = [(x,y) for x,y in egg_points(f) if y+75 > 1225-shift]


class Home:
    def __init__(self, hwnd, ocr):
        self.hwnd = hwnd
        self.ocr = ocr
        self.egg_cursor = EggCursor()

    def guard(self):
        if cancelled.is_set():
            raise StopQueue("已暂停一键家园")
        if hr.USER32.GetForegroundWindow() != self.hwnd:
            raise StopQueue("游戏已离开前台，停止操作")

    def frame(self, shop=False):
        self.guard()
        image = hr.grab(self.hwnd)
        require(image is not None, "未捕获到游戏画面")
        self.size = hr.client_size(self.hwnd)
        w, h = self.size
        require(h and image.shape[1::-1] == self.size, "游戏客户区尺寸不一致，停止操作")
        self.view = GameView.detect(image)
        self.canvas = (1920, 1080) if shop else (2560, 1440)
        return cv2.resize(self.view.crop(image), self.canvas)

    def click(self, pos, wait=.55):
        self.guard()
        require(self.size == hr.client_size(self.hwnd), "游戏窗口尺寸发生变化")
        hr.focus_click(self.hwnd, *self.view.client(*pos, self.canvas))
        time.sleep(wait)

    def wheel(self, x, y, delta):
        self.guard()
        require(self.size == hr.client_size(self.hwnd), "游戏窗口尺寸发生变化")
        point = hr.wt.POINT(*self.view.client(x, y, self.canvas))
        require(hr.USER32.ClientToScreen(self.hwnd, hr.ct.byref(point)), "无法定位列表")
        hr.USER32.SetCursorPos(point.x, point.y)
        time.sleep(.09)
        for _ in range(abs(delta)):
            self.guard()
            mouse = hr.wt.POINT()
            hr.USER32.GetCursorPos(hr.ct.byref(mouse))
            require(abs(mouse.x-point.x)+abs(mouse.y-point.y) <= 6, "鼠标已离开列表")
            event = hr.INPUT(type=hr.INPUT_MOUSE)
            event.mi = hr.MOUSEINPUT(0, 0, 120 if delta > 0 else -120, 0x0800, 0, None)
            require(hr.USER32.SendInput(1, hr.ct.byref(event), hr.ct.sizeof(event)), "滚动列表失败")
            time.sleep(.045)

    def search_list(self, f, rect, find, validate, shop=False):
        """Search both directions from a remembered scroll position."""
        x,y,r,b = rect
        for delta in (2,-2):
            still = 0
            for _ in range(80):
                self.wheel((x+r)//2, (y+b)//2, delta)
                time.sleep(.45)
                after = self.frame(shop)
                validate(after)
                point = find(after)
                if point:
                    return point
                diff = cv2.absdiff(f[y:b:4,x:r:4], after[y:b:4,x:r:4]).mean()
                still = still + 1 if diff < 4 else 0
                f = after
                if still >= 2:
                    break
            else:
                raise RuntimeError("列表长时间未到边界，已停止查找")
        return None

    def esc(self):
        self.guard()
        send_key("ESC")
        time.sleep(1)

    def text(self, f, rect, scale=2):
        x, y, r, b = rect
        return re.sub(r"\s+", "", self.ocr.recognize(f[y:b, x:r], scale=scale).get("text", ""))

    def building_title(self, f):
        return not hub(f) and "建筑管理" in self.text(f, (40,10,390,120))

    def buildings(self, f):
        if not self.building_title(f):
            return False
        # Require the selected production tab, including its illustrated border.
        tab = hr.load("production_tab.png")
        require(tab is not None, "缺少生产建筑页签模板")
        score = cv2.matchTemplate(f[150:410,1990:2500], tab, cv2.TM_CCOEFF_NORMED)
        return score.max() >= .82 and "生产建筑" in self.text(f, (2020,180,2460,375))

    def navigate(self, egg=False, mill=False):
        escaped = entered = switched = False
        opening = egg or mill
        attempts = 0
        prior = None
        for _ in range(20):
            f = self.frame()
            if hub(f):
                if not opening:
                    return f
                entered = True
                prior = None
                if "建筑管理" in self.text(f, (200,895,410,1015)) and attempts < 3:
                    attempts += 1
                    log(f"家园中枢 · 点击建筑管理（第 {attempts} 次）")
                    self.click((300,964), 1.3)
                else:
                    time.sleep(.35)
                continue
            if opening and self.building_title(f):
                entered = True
                if self.buildings(f):
                    region = grid.small(f)[125:560,180:990]
                    if prior is not None and cv2.absdiff(prior,region).mean() < 3:
                        log("已进入建筑管理，生产建筑列表已稳定")
                        return f
                    prior = region
                elif not switched and "生产建筑" in self.text(f,(2000,170,2520,420)):
                    log("切换到生产建筑")
                    self.click((2180,280), .7)
                    switched = True
                    prior = None
                time.sleep(.35)
                continue
            prior = None
            if not entered:
                target = match(f, hr.load("home_hub.png"), (0, 0, 2560, 1440), .75)
                if target:
                    log("进入家园中枢")
                    self.click(target, 1.7)
                    entered = True
                    continue
                if not escaped:
                    log("按 Esc 返回上级或打开菜单")
                    self.esc()
                    escaped = True
                    continue
            time.sleep(.4)
        if opening:
            raise RuntimeError("未确认建筑管理的生产建筑列表，未开始扫描")
        raise RuntimeError("未识别到家园中枢，请从大世界或家园中枢重试")

    def collect(self):
        f = self.navigate()
        ranch_seen = bool(basket(f, 1))
        pending = []
        for i, label in enumerate(("建筑管理", "奇波牧场")):
            log("正在定位" + label + "篮子")
            # The hub title can reappear before the reward animation releases input.
            stable = 0
            for attempt in range(14):
                if i or attempt:
                    time.sleep(.3)
                    f = self.frame()
                if not hub(f):
                    stable = 0
                    continue
                ranch_seen |= bool(basket(f, 1))
                target = basket(f, i)
                stable = stable + 1 if target else 0
                if stable >= 2:
                    break
            else:
                require(hub(f), "等待家园中枢恢复超时，未点击" + label)
                if stable or (i and ranch_seen):
                    pending.append(label)
                    log(label + "篮子未稳定显示")
                else:
                    log(label + "旁未检测到可收取的篮子")
                continue
            if not self.collect_basket(i, label, target):
                pending.append(label)
        require(not pending, "、".join(pending) + "收取未确认，请检查篮子")

    def collect_basket(self, i, label, target):
        for attempt in range(3):
            log(f"点击{label}篮子（第 {attempt + 1} 次）")
            self.click(target, .65)
            missing = visible = 0
            responded = False
            for _ in range(18):
                f = self.frame()
                if "收获物品" in self.text(f, (1070,419,1470,511)):
                    log("关闭" + label + "收获物品窗口")
                    self.click((2475,352), 1)
                    responded = True
                    missing = visible = 0
                    continue
                if hub(f):
                    target = basket(f, i)
                    missing = 0 if target else missing + 1
                    visible = visible + 1 if target else 0
                    if missing >= 2:
                        log(label + "篮子已收取")
                        return True
                    if visible >= 5 and not responded:
                        # Retry only the freshly matched icon, never a fixed position.
                        break
                else:
                    missing = visible = 0
                    reward = hr._find(hr._ocr_lines(self.ocr, f), "获得", "一键收取")
                    if reward and "一键收取" in reward[2]:
                        self.click(reward[:2], 1)
                        responded = True
                    elif reward and 800 < reward[0] < 1760 and 300 < reward[1] < 960:
                        self.click((1280, 1100))
                        responded = True
                time.sleep(.3)
            else:
                require(hub(f), label + "收取后未返回中枢")
                break
        log(label + "收取未确认")
        return False

    def incubator(self, f):
        return "孵化" in self.text(f, (65, 160, 390, 330)) and not self.building_title(f)

    def button(self, f):
        text = self.text(f, (1630, 1140, 2250, 1250))
        for word in ("取消", "完成", "开始"):
            if word in text:
                return word
        return ""

    def slots(self, f):
        return tuple(len(hatch_hits(f,k,(380,730,587,1280))) for k in ("ready","free"))

    def finish_egg(self, ready):
        self.click((1955,1205), .5)
        skipped = False
        for _ in range(35):
            f = self.frame()
            if hatch_popup(f):
                if not skipped:
                    log("孵化动画 · 按 Esc 跳过")
                    self.esc()
                    skipped = True
            elif self.incubator(f):
                remaining, free = self.slots(f)
                if remaining < ready and free:
                    return
            time.sleep(.12)
        raise RuntimeError("收蛋后未确认返回孵化桩，未重复按 Esc")

    def hatch(self, index):
        for _ in range(9):
            f = self.frame()
            require(self.incubator(f), "孵化桩界面已变化")
            ready, free = self.slots(f)
            if ready:
                if self.button(f) != "完成":
                    target = hatch_hits(f,"ready",(380,730,587,1280))[0]
                    self.click(target)
                    f = self.frame()
                    require(self.button(f) == "完成", "未找到完成孵化按钮")
                self.finish_egg(ready)
                log(f"孵化桩 {index} 已收蛋")
            elif free:
                if not hasattr(self, "egg_cursor"):
                    self.egg_cursor = EggCursor()
                if not self.egg_cursor.choose(self, f, index):
                    log("已检查全部蛋，没有可孵化的蛋，停止补蛋")
                    return False
                self.click((2106, 1204), .8)
                f = self.frame()
                if not self.incubator(f):
                    prompt = self.text(f, (720, 620, 1850, 740))
                    require("确认孵化" in prompt and "确认" in self.text(f, (1490, 811, 1860, 910)),
                            "未识别到孵化确认框，停止操作")
                    self.click((1670, 880), .9)
                    f = self.frame()
                for _ in range(10):
                    if self.incubator(f) and self.slots(f) == (0,free-1) and (
                            free > 1 or self.button(f) == "取消" or
                            "等待" in self.text(f,(240,750,650,1290))):
                        break
                    time.sleep(.25)
                    f = self.frame()
                else:
                    raise RuntimeError("未确认孵化队列变化")
                log(f"孵化桩 {index} 已新增孵化")
                if free == 1:
                    log(f"孵化桩 {index} 已补满")
                    return
            else:
                log(f"孵化桩 {index} 未识别到已完成或空闲位置")
                return
        raise RuntimeError("孵化队列变化超出预期")

    def eggs(self):
        self.egg_cursor = EggCursor()
        f = self.navigate(True)
        self.visit(f, "孵化", grid.buildings, self.hatch)

    def mills(self, pending=None, collect=True):
        import mill_runner as mill
        if pending is None:
            pending = list(mill.DEFAULT_ORDER)
        if mill.opened(self, self.frame()):
            self.esc()
        f = self.navigate(mill=True)
        self.visit(f, "磨坊", mill.mills, lambda i: mill.produce(self, pending, collect))
        require(not pending, "未提交的磨坊产物 · " + "、".join(pending))

    def visit(self, f, role, detector, action):
        require(self.buildings(f), "尚未进入生产建筑列表，不扫描")
        scan = BuildingScan(self)
        log("建筑管理 · 查找" + role)
        count = 0
        current = scan.top(f)
        # walk detects each page once and deduplicates overlapping pages.
        for kind,col,pos,y,page in grid.walk(scan,current,detector=detector):
            if kind != role:
                continue
            x = 404+464*col
            if count:
                # Check just this tile after returning, without rerunning discovery.
                frame = scan.frame(.1)
                require(self.buildings(frame), "已离开建筑管理")
                tile = page[y-38:y+38,x-70:x+70]
                local = frame[y-65:y+65,x-85:x+85]
                _,score,_,(dx,dy) = cv2.minMaxLoc(cv2.matchTemplate(local,tile,cv2.TM_CCOEFF_NORMED))
                require(score >= .65, "建筑列表位置已变化，停止点击")
                x,y = x+dx-15,y+dy-27
            count += 1
            log(f"进入第 {count} 个{role}")
            self.click((x,y), 1.1)
            exhausted = action(count) is False
            self.esc()
            for _ in range(10):
                if self.buildings(scan.frame(.2)):
                    break
            else:
                raise RuntimeError("未返回建筑管理")
            if exhausted:
                break
        require(count, "未找到" + role)
        log(f"已检查 {count} 个{role}")

    def shop_open(self, f):
        return "栗栗花小铺" in self.text(f, (50, 123, 800, 230), 2)

    def product(self, f):
        return self.text(f, (1215, 726, 1540, 774), 3)

    def cost(self, f):
        for x in (1106, 1086):
            text = self.text(f, (x, 983, 1220, 1032), 3)
            found = re.fullmatch(r"\D*(\d+)", text)
            if found:
                return int(found[1])
        return None

    def buy(self, items):
        log("请在 120 秒内打开栗栗花小铺，购买期间请勿移动鼠标")
        for _ in range(120):
            f = self.frame(True)
            if self.shop_open(f):
                break
            time.sleep(.8)
        else:
            raise RuntimeError("未识别到栗栗花小铺")
        for name, price, count in items:
            f = self.frame(True)
            require(self.shop_open(f), "已离开小铺")
            require(not self.product(f) and "购买" not in self.text(f, (1520, 978, 1808, 1038)),
                    "请先清空已选商品，避免多买")
            def verify_shelf(image):
                require(self.shop_open(image) and not self.product(image)
                        and "购买" not in self.text(image, (1520,978,1808,1038)), "小铺状态变化，停止选择")
            point = seed_point(f, name) or self.search_list(
                f, (96,285,801,888), lambda image: seed_point(image,name), verify_shelf, shop=True)
            if not point:
                log(name + "缺货或未识别，跳过")
                continue
            self.click(point)
            f = self.frame(True)
            require(name+"种子" in self.product(f) and self.cost(f) == price,
                    name+"名称或单价不匹配，未付款")
            for _ in range(count-1):
                self.click((1686, 916), .16)
            time.sleep(.4)
            f = self.frame(True)
            require(self.shop_open(f) and name+"种子" in self.product(f)
                    and self.cost(f) == price*count
                    and any("全部购买" in self.text(f, (1520, 978, 1808, 1038), scale)
                            for scale in (1.5, 2, 3)),
                    "商品、总价或购买按钮未核对通过，未付款")
            self.click((1660, 1005), .65)
            for _ in range(10):
                f = self.frame(True)
                if any("获得" in self.text(f, (755, 376, 1200, 616), s) for s in (1, 2)):
                    log(f"已购买 {name}种子 × {count} 包")
                    self.click((960, 820), 1)
                    break
                time.sleep(.3)
            else:
                raise RuntimeError("未识别到获得提示，请检查背包，不自动重试")


def features():
    if not hasattr(features, "data"):
        with np.load(hr.TEMPLATE_DIR / "quick.npz") as data:
            features.data = dict(data)
    return features.data


def incubators(f, reader=None):
    return [(404 + 464*col, y) for y, col, role in grid.buildings(f, reader) if role == "孵化"]


class BuildingScan:
    """Adapt the dispatch grid walker to one-shot home captures."""
    def __init__(self, home):
        self.home = home
        self.reader = self

    def title(self, f):
        return "建筑管理" if self.home.buildings(f) else ""

    def texts(self, f, boxes):
        return [self.home.text(f, (x,y,x+w,y+h), 3) for x,y,w,h in boxes]

    def frame(self, delay):
        time.sleep(delay)
        return self.home.frame()

    def input(self, x, y, delta):
        self.home.wheel(x,y,delta)

    def top(self, f):
        for _ in range(12):
            require(self.home.buildings(f), "未进入建筑管理")
            self.input(964, 705, 8)
            after = self.frame(.8)
            if cv2.absdiff(grid.small(after)[125:560,180:990], grid.small(f)[125:560,180:990]).mean() < 2:
                require(self.home.buildings(after), "建筑管理画面已变化")
                return after
            f = after
        raise RuntimeError("建筑列表未稳定")


def seed_point(f, name):
    icon = features()[name]
    scores = cv2.matchTemplate(f[285:888, 96:801], icon, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score >= .82:
        return x+96+icon.shape[1]//2, y+285+icon.shape[0]//2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("collect", "egg", "shop", "sell", "mill"))
    parser.add_argument("--items", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if os.getenv("APTOOLS_HOME_PIPE"):
        threading.Thread(target=watch_stop, daemon=True).start()
    hwnd = hr.find_game_window()
    require(hwnd, "未找到游戏窗口")
    if args.dry_run:
        log("演练模式不进行点击")
        return
    prev = hr.bring_to_front(hwnd)
    ocr = BoxOcrWorker()
    try:
        home = Home(hwnd, ocr)
        if args.action == "collect":
            home.collect()
        elif args.action == "sell":
            from sell_runner import sell_home
            sell_home(home)
        elif args.action == "egg":
            home.eggs()
        elif args.action == "mill":
            home.mills()
        else:
            home.buy(orders(args.items))
    finally:
        ocr.close()
        if hr.USER32.GetForegroundWindow() == hwnd:
            hr.restore_foreground(prev)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        log(str(exc))
        sys.exit(3 if isinstance(exc, StopQueue) else 2)
