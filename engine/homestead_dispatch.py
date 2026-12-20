"""Foreground labour management. Frame coordinates normalized to 2560x1440."""
import json
import os
import re
import time
from dataclasses import asdict, dataclass

import cv2
import numpy as np

from game_view import GameView
from homestead_plan import PIONEER, PIONEER_PRIORITY, SLOTS, JOBS, Pet, normalize_job, plan, Shortlist

FILTER = {"伐木": (950, 600), "元素": (1610, 600), "耕作": (950, 686),
          "浇水": (1610, 686), "采矿": (950, 773), "照料": (1610, 773)}
COLUMNS = (142, 334, 527, 720)
STEP = 196.4
FIRST_Y = 270
LAST_Y = 1210


def more_rows(frame, offset, next_row):
    """Look for a clipped sprite BELOW the last row already visited."""
    y = round(FIRST_Y + STEP*next_row - offset)
    top = max(1160, y-68)
    if top >= 1255:
        return False
    for x in COLUMNS:
        strip = frame[top:1272, x-68:x+68]
        edges = cv2.Canny(strip, 55, 115)
        if cv2.countNonZero(edges) > max(105, strip.shape[0]*3):
            return True
    return False



def minus_buttons(frame):
    """Match a dark horizontal bar surrounded by the circular cream button."""
    result = []
    for x in (1769, 1957, 2145):
        strip = cv2.cvtColor(frame[445:1178, x-18:x+18], cv2.COLOR_BGR2GRAY)
        ink = (strip[:, 11:25] < 100).all(axis=1)
        for start in np.where(ink & ~np.roll(ink, 1))[0]:
            if start < 11 or start+16 >= len(strip):
                continue
            block = strip[start-10:start+15]
            if (block[:6, 6:30].mean() > 207 and block[-5:, 6:30].mean() > 207
                    and block[10:13, 10:26].mean() < 110
                    and block[:, :4].mean() > 180 and block[:, -4:].mean() > 180):
                result.append((x, int(start+447)))
    return result


def filter_state(f):
    boxes = [(x, y) for x in (950, 1610) for y in (514, 600, 686, 773, 858)
             if (x, y) != (1610, 858)]
    if f[391:456, 920:1780].mean() < 202 or f[75:174, 995:1190].mean() > 134:
        return None
    values = [f[y-14:y+14, x-28:x+28].mean() for x,y in boxes]
    if sum(value > 205 for value in values) < 5:
        return None
    return {pt for pt, value in zip(boxes, values) if value < 135}


class Reader:
    def __init__(self, data):
        from rapidocr_onnxruntime import RapidOCR
        engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        self.rec = getattr(engine, "text_rec", None) or getattr(engine, "text_recognizer", None)
        if not callable(self.rec):
            raise RuntimeError("当前 RapidOCR 缺少批量文字识别接口，请检查运行包")
        self.engine = engine
        self.catalog = data["kibos"]

    def texts(self, f, boxes):
        from ocr_core import batch_texts
        return batch_texts(self.rec, f, boxes)

    def title(self, f):
        return self.texts(f, [(117,39,151,47)])[0]

    def lines(self, f, box):
        """OCR one region and return lines with frame-global coordinates."""
        x, y, w, h = box
        crop = np.ascontiguousarray(f[y:y+h, x:x+w])
        rows, _ = self.engine(crop)
        found = []
        for points, text, score in rows or []:
            if not text.strip():
                continue
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            found.append({
                "text": text.strip(),
                "score": float(score),
                "x": x + min(xs),
                "y": y + min(ys),
                "w": max(xs) - min(xs),
                "h": max(ys) - min(ys),
            })
        return found

    def find_text(self, f, target, box, min_score=.55):
        for line in self.lines(f, box):
            if target in line["text"] and line["score"] >= min_score:
                return line
        return None

    def count(self, f):
        # The numerator is right aligned. A fixed crop loses the narrow 1
        # in the dotted leader, especially when 11 turns into a single 1.
        gray=cv2.cvtColor(f[368:390,2226:2254],cv2.COLOR_BGR2GRAY)
        stats=cv2.connectedComponentsWithStats((gray>180).astype(np.uint8))[2][1:]
        glyphs=sorted((int(x),int(w)) for x,y,w,h,area in stats
                      if 12<=h<=21 and 3<=w<=15 and area>=24)
        boxes=[(117,39,151,47),(2225,366,66,26),(2215,365,79,28)]
        if len(glyphs) in (1,2):
            left=2226+glyphs[0][0]
            boxes.extend((left-pad,365,2297-left+pad,28) for pad in (3,6,9))
        title,*readings=self.texts(f,boxes)
        if "劳作管理" not in title:
            return None
        votes=[]
        capacities=[]
        for raw in readings:
            match=re.search(r"(\d{0,2})/(\d{1,2})$",raw.replace(" ","").replace("／","/"))
            if not match:
                continue
            digits,cap=match.groups()
            cap=int(cap)
            if cap<1:
                continue
            capacities.append(cap)
            if digits and int(digits)<=cap and (not glyphs or len(digits)==len(glyphs)):
                votes.append((int(digits),cap))
        if len(glyphs) in (1,2) and all(w<=8 for _,w in glyphs):
            # Require independent capacity agreement before restoring lost ones.
            ones=1 if len(glyphs)==1 else 11
            for cap in capacities:
                if capacities.count(cap)>=2 and cap>=ones and not any(a!=ones for a,_ in votes):
                    return ones,cap
        if not votes:
            return None
        best=max(votes,key=votes.count)
        if votes.count(best)>=2 and votes.count(best)*2>len(votes):
            return best
        return None

    def detail(self, f, wanted):
        dark = (f[450:1130,1020:1600].mean(2) < 146).mean(1) > .72
        idx = np.where(dark)[0]
        rows = [int(np.mean(g))+450 for g in np.split(idx, np.where(np.diff(idx)>1)[0]+1)
                if 28 <= len(g) <= 53]
        if not rows or len(rows)>3:
            return None
        boxes = [(1200,333,260,51), (1535,338,89,42)]
        for y in rows:
            boxes.extend([(1145,y-20,64,40), (1538,y-20,56,40), (1535,y-21,62,42)])
        name, lv, *parts = self.texts(f, boxes)
        name = re.sub(r"[^一-鿿]", "", name)
        level = re.search(r"\d{1,3}", lv)
        scores = {}
        talents = {}
        if not level:
            return None
        if not any(a["name"] == name and wanted in a["scores"] for a in self.catalog):
            names = self.texts(f, [(1203,334,w,48) for w in (154,193,225)])
            valid = {a["name"] for a in self.catalog if wanted in a["scores"]}
            matches = {re.sub(r"[^一-鿿]", "", v) for v in names} & valid
            if not matches and name:
                # OCR sometimes collapses adjacent repeated characters, e.g. 驮驮龙.
                matches={n for n in valid if re.sub(r"(.)\1",r"\1",n)==name}
            if not matches and "驮驮龙" in valid and name in {"驶龙","驶驮龙","驶驶龙"}:
                if any("驮龙" in v for v in names):
                    matches={"驮驮龙"}
            if len(matches) != 1:
                return None
            name = matches.pop()
        for i,y in enumerate(rows):
            job, score, check = parts[3*i:3*i+3]
            job = normalize_job(job)
            if score != check or not score.isdigit():
                readings = [score, check] + self.texts(f, [(1533,y-22,65,44),(1540,y-19,54,38),(1536,y-18,59,36)])
                valid = [v for v in readings if v.isdecimal() and readings.count(v)>=3]
                if not valid:
                    return None
                score = valid[0]
            if not score.isdecimal() or not 1 <= int(score) <= 100:
                return None
            scores[job] = int(score)
            # Each description line moves the talent panel down ~38px.
            lines={"照料":3,"耕作":2,"元素":2}.get(job,1)
            start=y+100+38*(lines-1)
            if i+1<len(rows) and rows[i+1]<start+90:
                continue
            title,alternate,line,extra=self.texts(f,[(1154,start,150,45),(1154,start,124,45),
                (1154,start+48,452,42),(1154,start+88,452,42)])
            titles=[re.sub(r"[^一-鿿]","",v) for v in (title,alternate)]
            known={"促进孵化","狩猎先锋","狩猎直觉","种植先锋","采伐先锋","采伐直觉","浇水先锋","采矿先锋","采矿直觉"}
            title=next((v for v in titles if v in known or v.endswith("元素能手")),titles[0])
            if job=="照料" and title not in known:
                # Rescue the title from a second crop before rejecting a skill.
                more=self.texts(f,[(1154,start+dy,160,44) for dy in (-5,5)])
                title=next((k for k in ("狩猎先锋","狩猎直觉","促进孵化")
                            if any(k in v.replace("特猎","狩猎") for v in more)),title)
            if title.startswith("小胃口"):
                title="小胃口的好帮手"
            desc=(line+extra).replace(" ","")
            if job=="照料":
                title=title.replace("特猎","狩猎")
                if "投食" in desc and "间隔" in desc:
                    title="狩猎先锋"
                elif "孵化时间" in desc and "秒" in desc:
                    title="促进孵化"
            if title!="小胃口的好帮手" and not re.fullmatch(r"[一-鿿]{4,6}",title):
                continue
            pct=re.search(r"(\d{1,2}(?:\.\d+)?)[%％]",desc)
            amount=float(pct[1]) if pct else 0
            if title=="促进孵化":
                seconds=re.search(r"(900|1350|1800)秒",desc)
                amount=float(seconds[1]) if seconds else 0
            talents[job]=(title,amount if title=="促进孵化" or 0<amount<=50 else 0)
        if wanted not in scores:
            return None
        candidates = [a for a in self.catalog if a["name"]==name and scores.keys()<=a["scores"].keys()]
        if not candidates:
            return None
        sizes = {row["size"] for row in candidates}
        return Pet(name, int(level[0]), scores, talents, sizes.pop() if len(sizes)==1 else "未知")


def shifted(old, new):
    # Track several overlapping strips. Hover animation or an empty last row
    # must not make a moving list appear stationary.
    a,b = [cv2.cvtColor(f[188:1240,35:796],cv2.COLOR_BGR2GRAY) for f in (old,new)]
    votes = []
    for start in (850, 790, 715, 641, 490, 330):
        patch = a[start:start+190]
        if patch.std() < 13:
            continue
        score, _, pos, _ = cv2.minMaxLoc(cv2.matchTemplate(
            b[:start+190], patch, cv2.TM_SQDIFF_NORMED))
        if score < .12:
            votes.append((start-pos[1],score))
    if not votes:
        if cv2.absdiff(a,b).mean() < 4:
            return 0
        raise RuntimeError("无法确认滚动距离，已停止以免漏扫")
    def support(v):
        return sum(abs(v[0]-d)<=5 for d,_ in votes)
    best = min(votes, key=lambda v: (-support(v), v[1]))
    if len(votes)>1 and support(best)==1 and best[1]>.045:
        raise RuntimeError("列表定位不一致，未将当前页当作末页")
    return best[0] if best[0] >= 12 else 0


def summary(r):
    pet = r["pet"]
    job, role = r["job"], r["role"]
    label = job if role == job else job+"·"+role
    if not pet:
        return label+" 缺符合条件的个体"
    skill, pct = pet.talents.get(job, ("", 0))
    return f"{label} {pet.name} Lv.{pet.level} {pet.scores[job]}分 {skill}"+(
        f" {pct:g}秒" if skill=="促进孵化" and pct>50 else f" {pct:g}%" if pct else "")+f" ≈{r['rate']:.3f}倍"




class FocusLost(RuntimeError):
    pass


class CountUnconfirmed(RuntimeError):
    pass


class CountUnchanged(RuntimeError):
    pass


class Session:
    slots = SLOTS
    def __init__(self, hwnd, capture, reader, stop, report):
        import resource_updater as win
        self.w = win
        self.hwnd, self.cap, self.reader = hwnd, capture, reader
        self.stop, self.report = stop, report
        self.rect = win.visible_client(hwnd)
        if not self.rect:
            raise RuntimeError("未找到可见的游戏窗口")
        self.view=None
        self.expected = None

    def guard(self):
        w = self.w
        if self.stop.is_set() or (not os.getenv("APTOOLS_MANAGED_HOTKEY") and w.USER32.GetAsyncKeyState(0x7B) & 0x8000):
            raise RuntimeError("已急停")
        if w.visible_client(self.hwnd)!=self.rect:
            raise RuntimeError("游戏窗口位置或大小改变，已停止")
        if w.USER32.GetForegroundWindow()!=self.hwnd:
            raise FocusLost("游戏失去焦点，已停止，请保持游戏在前台")

    def frame(self, delay=.16):
        deadline = time.monotonic()+max(delay, .12)
        while time.monotonic()<deadline+2:
            self.guard()
            if self.cap.latest and self.cap.latest[0]>=deadline:
                f = self.cap.wait_frame()
                if f is not None:
                    if f.shape[:2]!=self.rect[2:][::-1]:
                        raise RuntimeError("截图尺寸与游戏客户区不一致，已暂停以免误点")
                    if self.view is None:
                        self.view=GameView.detect(f)
                        self.report("RUNNING",0,f"窗口 {self.rect[2]}×{self.rect[3]} · 游戏画面 {self.view.width}×{self.view.height}")
                    return self.view.normalize(f)
            self.stop.wait(.035)
        raise RuntimeError("游戏画面没有刷新")

    def move(self,x,y):
        self.guard()
        if self.view is None:
            raise RuntimeError("尚未定位游戏画面")
        pt=self.view.point(self.rect,x,y)
        self.w.USER32.SetCursorPos(*pt)
        return pt

    def input(self, x, y, delta=0):
        import ctypes as ct
        from ctypes import wintypes
        w=self.w
        pt=self.move(x,y)
        self.stop.wait(.09)
        self.guard()
        p=wintypes.POINT()
        if not w.USER32.GetCursorPos(ct.byref(p)) or abs(pt[0]-p.x)+abs(pt[1]-p.y)>6:
            raise RuntimeError("鼠标已移开")
        def mouse(flag,d=0):
            w.send_input(w._Input(0,w._InputUnion(mi=w._MouseInput(0,0,d&0xffffffff,flag,0,0))))
        if delta:
            # Some clients clamp one high-delta event to one notch. Send a
            # short burst, with only one settle/registration pass per page.
            if (x,y) in ((334,760),(527,553),(964,705)):
                for i in range(abs(delta)):
                    if i:
                        self.stop.wait(.045)
                    self.guard()
                    mouse(0x0800,120 if delta>0 else -120)
            else:
                mouse(0x0800,delta*120)
        else:
            mouse(2)
            try:
                self.stop.wait(.075)
            finally:
                mouse(4)

    def verify(self,f):
        count=self.reader.count(f)
        if count is None:
            current=self.reader.title(f) or "未识别"
            raise CountUnconfirmed(
                f"没有读到劳作管理人数（当前界面：{current}）。"
                "请先回到家园中枢并打开奇波管理后重试"
            )
        if self.expected is not None and count!=self.expected:
            raise CountUnconfirmed(f"劳作管理人数校验失败（预期 {self.expected}，读到 {count}）")
        return count

    def transition(self, change):
        a,b=self.expected
        recent=[]
        for attempt in range(10):
            f=self.frame(.24 if attempt<4 else .4)
            value=self.reader.count(f)
            recent.append(value)
            if value==(a+change,b):
                self.expected=value
                return f
            # A delayed update can skip an intermediate count during withdrawal.
            # Never infer a successful addition, or accept a changed capacity.
            if (change==-1 and value and value[1]==b and 0<=value[0]<a
                    and recent[-2:]==[value,value] and (value[0] or not minus_buttons(f))):
                self.expected=value
                return f
            if attempt==4 and change==-1 and hasattr(self,"report"):
                self.report("RUNNING",1,f"正在复核撤回人数，上次确认 {a}/{b}")
        if change==-1 and recent[-3:]==[self.expected]*3:
            raise CountUnchanged(f"撤回后人数仍为 {a}/{b}")
        raise CountUnconfirmed(f"人数未确认，预期 {a+change}/{b}，最近读数 {recent[-3:]}")

    def enter(self):
        f=self.frame(.5)
        def find_entry(img):
            hit=self.reader.find_text(img,"奇波管理",(2100,1180,460,260))
            if hit is None:
                # UI 改版时入口可能不在右下角，退回全屏查找一次。
                hit=self.reader.find_text(img,"奇波管理",(0,0,2560,1440))
            return hit
        # 用「奇波管理」入口本身判断是否已在家园中枢，避免只靠左上角标题 OCR。
        entry=find_entry(f)
        if entry is None:
            # 允许从 Esc 主菜单直接启动：先点底部「家园中枢」，再等入口出现。
            for attempt in range(2):
                nav=self.reader.find_text(f,"家园中枢",(0,1230,2560,210))
                if nav is None:
                    break
                if attempt==0:
                    self.report("RUNNING",0,"从主菜单进入家园中枢")
                self.input(int(nav["x"]+nav["w"]/2), max(0,int(nav["y"]-32)))
                f=self.frame(1.0)
                for _ in range(15):
                    entry=find_entry(f)
                    if entry is not None:
                        break
                    f=self.frame(.3)
                if entry is not None:
                    break
        if entry is None:
            raise RuntimeError(
                f"当前不在家园中枢（当前界面：{self.reader.title(f) or '未识别'}），"
                "或找不到「奇波管理」入口。请先回到游戏主界面或手动打开家园中枢再启动"
            )
        self.input(int(entry["x"]+entry["w"]/2), max(0,int(entry["y"]-32)))
        f=self.frame(1.5)
        # 承认页面加载时间：最多再等约 3 秒，超时给出可读的当前界面。
        for _ in range(10):
            if self.reader.count(f) is not None:
                break
            f=self.frame(.3)
        if self.reader.count(f) is None:
            raise RuntimeError(
                f"未进入「劳作管理」（当前界面：{self.reader.title(f) or '未识别'}）。"
                "请从家园中枢进入奇波管理后重试"
            )
        self.expected=self.verify(f)
        if self.expected[1]<len(self.slots):
            raise RuntimeError(f"小屋总容量不足 {len(self.slots)}")
        return f

    def withdraw_one(self,x,y):
        a,b=self.expected
        for attempt in range(3):
            if attempt:
                f=self.frame(.25)
                if self.reader.count(f)==(a-1,b):
                    self.expected=(a-1,b)
                    return f
                self.verify(f)
                if not any(abs(px-x)<5 and abs(py-y)<5 for px,py in minus_buttons(f)):
                    raise RuntimeError(f"撤回按钮已变化但人数仍为 {a}/{b}，停止重试")
                self.report("RUNNING",1,f"人数仍为 {a}/{b}，重试撤回 {attempt}/2")
                self.move(x,y)
                self.stop.wait(.22)
            self.input(x,y)
            # Keep the cursor over the button until the game consumes mouse-up.
            self.stop.wait(.22)
            self.move(2010,410)
            try:
                return self.transition(-1)
            except CountUnchanged:
                if attempt==2:
                    raise RuntimeError(f"重复确认后仍为 {a}/{b}，减号未生效，未开始选人")

    def clear(self,f):
        # Empty slots stay in place. Sweep the right-hand list, never the roster.
        direction=-1
        unchanged=turns=scrolls=0
        while True:
            self.verify(f)
            remaining,capacity=self.expected
            points=minus_buttons(f)
            if not remaining:
                if points:
                    raise RuntimeError("人数显示 0 但仍有撤回按钮，停止并保留现场")
                return
            if not points:
                if scrolls>=40 or turns>=3:
                    raise RuntimeError(f"已上下查找，仍有 {remaining}/{capacity} 只未找到减号，未进入选人")
                if scrolls%4==0:
                    self.report("RUNNING",1,f"还剩 {remaining}/{capacity}，正在翻动右侧手册寻找减号")
                self.input(2010,760,direction*2)
                after=self.frame(.55)
                self.verify(after)
                old=f[435:1178,1720:2310]
                new=after[435:1178,1720:2310]
                unchanged=unchanged+1 if cv2.absdiff(old,new).mean()<1.2 else 0
                if unchanged>=2:
                    direction=-direction
                    turns+=1
                    unchanged=0
                scrolls+=1
                f=after
                continue
            x,y=min(points,key=lambda p:(p[1],p[0]))
            f=self.withdraw_one(x,y)
            scrolls=turns=unchanged=0
            self.report("RUNNING",1,f"撤回原派驻，剩余 {self.expected[0]}/{capacity}")

    def select(self,job):
        self.verify(self.frame())
        self.input(777,1363)
        f=self.frame(.45)
        if filter_state(f) is None or "筛选" not in self.reader.texts(f,[(295,330,195,62)])[0]:
            raise RuntimeError("未进入工种筛选")
        self.input(1512,1165)
        if filter_state(self.frame(.3))!=set():
            raise RuntimeError("筛选未重置")
        self.input(*FILTER[job])
        if filter_state(self.frame(.3))!={FILTER[job]}:
            raise RuntimeError("工种选择校验失败："+job)
        self.input(1910,1168)
        f=self.frame(.6)
        self.verify(f)
        # Re-selecting a filter can restore its previous scroll position.
        # Keep the cursor inside the grid until the game consumes the wheel.
        for _ in range(100):
            self.input(334,750,8)
            after = self.settled()
            diff = cv2.absdiff(f[195:1230,35:795],after[195:1230,35:795])
            if diff.mean() < 6:
                # A client that ignores the wheel may also retain a previous offset.
                self.drag_grid(up=False)
                top = self.settled()
                if not shifted(top, after):
                    return top
                after = top
            f = after
        raise RuntimeError("无法确认列表已回到顶部")

    def settled(self):
        self.stop.wait(.18)
        self.move(875,1090)
        prior = self.frame(.15)
        for _ in range(8):
            current = self.frame(.12)
            diff = cv2.absdiff(current[195:1230,35:795],prior[195:1230,35:795])
            if diff.mean() < 6:
                self.verify(current)
                return current
            prior = current
        raise RuntimeError("奇波列表仍在滑动，请停止手动操作后重试")

    def drag_grid(self, up=True):
        # Drag vertically in the gap between columns, never on a card or minus.
        w = self.w
        start,delta = (1020,-20) if up else (530,20)
        self.move(238,start)
        self.stop.wait(.12)
        self.guard()
        def button(flag):
            w.send_input(w._Input(0,w._InputUnion(mi=w._MouseInput(0,0,0,flag,0,0))))
        button(2)
        try:
            for step in range(1,21):
                self.move(238,start+delta*step)
                self.stop.wait(.025)
            self.stop.wait(.18)
        finally:
            button(4)

    def advance(self, before, offset, next_row):
        ticks=getattr(self,"pet_ticks",6)
        for x,y in ((334,760),(527,553),(None,None)):
            if x is None:
                self.drag_grid()
            else:
                self.input(x,y,-ticks)
            after = self.settled()
            try:
                dy = shifted(before,after)
                if dy>828:
                    raise RuntimeError("滚动过快")
            except RuntimeError:
                if x is None or ticks<=1:
                    raise
                # Recover overlap on clients with high wheel sensitivity.
                self.input(x,y,ticks//2)
                after=self.settled()
                ticks-=ticks//2
                dy=shifted(before,after)
            if dy:
                if dy>828:
                    raise RuntimeError("列表滚动过快，未能确认相邻行")
                if x is not None:
                    self.pet_ticks=max(1,min(10,ticks+2,round(770*ticks/dy)))
                return dy
        if more_rows(after,offset,next_row):
            raise RuntimeError("下方还有奇波但列表未滚动，本次扫描不完整，停止派驻")
        return 0

    def pages(self,job):
        self.select(job)
        offset = next_row = page = 0
        while next_row < 2000:
            yield page,offset,next_row
            next_row = int((LAST_Y+offset-FIRST_Y)//STEP)+1
            self.move(875,1090)
            before=self.frame(.19)
            self.verify(before)
            dy=self.advance(before,offset,next_row)
            if not dy:
                self.report("RUNNING",2,f"{job} · 已到底，检查至第 {next_row} 行")
                return
            offset+=dy
            page+=1
            self.report("RUNNING",2,f"{job} · 已下滑 {dy} 像素，继续第 {next_row+1} 行")
        raise RuntimeError("列表超出扫描行数限制")

    def hover(self,job,x,y):
        self.move(x,y)
        f=self.frame(.35)
        pet=self.reader.detail(f,job)
        if not pet or ((job=="照料" or job in PIONEER) and job not in pet.talents):
            f=self.frame(.21)
            second=self.reader.detail(f,job)
            if second is not None and (not pet or second.name == pet.name):
                pet=second
        return pet,f

    def scan(self,job,data=None,resume=()):
        cached={(r["row"],r["x"]):r for r in resume}
        shortlist = Shortlist(data,job,self.slots) if data else None
        results=[]
        misses=0
        for page,offset,row in self.pages(job):
            while (y:=round(FIRST_Y+row*STEP-offset))<=LAST_Y:
                for x in COLUMNS:
                    if (row,x) in cached:
                        results.append(cached[row,x])
                        continue
                    pet,f=self.hover(job,x,y)
                    if not pet:
                        # A missed earlier card invalidates the sorted-score bound.
                        shortlist = None
                        misses+=1
                        continue
                    results.append(dict(pet=pet,row=row,x=x))
                    if shortlist is not None:
                        if shortlist.add(pet):
                            if not hasattr(self,"bounds"):
                                self.bounds={}
                            for role in shortlist.roles:
                                self.bounds[job,role]=shortlist.ceiling[role,shortlist.previous]
                            note=""
                            if shortlist.best:
                                floor=shortlist.best[-1]-1000000
                                limit=self.bounds[job,shortlist.roles[0]]-1000000
                                if job in PIONEER and floor>=PIONEER_PRIORITY:
                                    floor-=PIONEER_PRIORITY
                                    limit-=PIONEER_PRIORITY
                                note=f" · 入选下限 {floor:.4f} ≥ 后排上限 {limit:.4f}"
                            self.report("RUNNING",2,
                                f"{job} · 已读 {len(results)} 只，{len(shortlist.roles)} 个岗位已满足，跳过后续{note}")
                            return results,misses
                        if shortlist.fallback:
                            self.report("RUNNING",2,f"{job} · {shortlist.fallback}，继续完整扫描")
                            shortlist = None
                row+=1
            self.report("RUNNING",2,f"{job} · 第 {page+1} 屏，扫描至第 {row} 行，已记录 {len(results)} 只")
        return results,misses

    def apply(self,job,targets):
        pending=list(targets)
        for page,offset,row in self.pages(job):
            for rec in list(pending):
                y=round(FIRST_Y+rec["row"]*STEP-offset)
                if y>LAST_Y:
                    continue
                if y<225:
                    raise RuntimeError("重定位时列表偏移")
                x=rec["x"]
                pet,f=self.hover(job,x,y)
                self.verify(f)
                if not pet or pet.key()!=rec["pet"].key() or pet.talents.get(job)!=rec["pet"].talents.get(job):
                    raise RuntimeError(f"{job} 的 {rec['pet'].name} 详情已变化，停止以免误选")
                # Selected cards carry a cream minus badge near their top left.
                # Refuse to toggle an already-used multi-job individual.
                badge = f[y-87:y-39,x-102:x-53]
                gray = cv2.cvtColor(badge,cv2.COLOR_BGR2GRAY)
                for line in range(10, gray.shape[0]-10):
                    if (gray[line,16:32].mean()<105 and gray[line-8,16:32].mean()>210
                            and gray[line+8,16:32].mean()>210):
                        raise RuntimeError(f"{pet.name} 已有派驻标记，停止以免重复")
                self.input(x,y)
                self.transition(1)
                pending.remove(rec)
                self.report("RUNNING",4,f"已派驻 {self.expected[0]} · "+summary(rec))
            if not pending:
                return
        raise RuntimeError(f"{job} 未重新找到全部目标")


def clear_verified(s,f):
    # Only resume withdrawal on a fresh labor screen. Never replay a stale click.
    for recovery in range(4):
        try:
            s.clear(f)
            return s.verify(s.frame(.5))
        except (FocusLost,CountUnconfirmed) as exc:
            if recovery==3:
                raise
            a,b=s.expected
            s.report("RUNNING",1,f"暂停撤回，等待劳作管理恢复（上次 {a}/{b}）")
            previous=None
            for _ in range(45):
                try:
                    fresh=s.frame(.3)
                except FocusLost:
                    s.stop.wait(.35)
                    previous=None
                    continue
                current=s.reader.count(fresh)
                if current and current==previous and current[1]==b and 0<=current[0]<=a:
                    if current[0]==0 and minus_buttons(fresh):
                        continue
                    s.expected=current
                    f=fresh
                    s.report("RUNNING",1,f"已重新核对，继续撤回剩余 {current[0]} 只")
                    break
                previous=current
            else:
                raise RuntimeError(f"未恢复到原劳作管理页，最后确认 {a}/{b}，{exc}") from exc


def prepare(s,preview,log,save):
    from homestead_buildings import discover
    if not preview:
        s.slots=[]
        f=s.enter()
        log["initial"]=s.expected
        save()
        try:
            count=clear_verified(s,f)
        except RuntimeError as exc:
            log.update(last_count=s.expected,withdraw_error=str(exc))
            save()
            raise
        if count[0]!=0:
            raise RuntimeError("小屋未清空，停止扫描")
        log["cleared"]=count
        save()
        s.report("RUNNING",1,f"小屋已清空 0/{count[1]}，开始盘点建筑")
    s.slots,places=discover(s)
    log.update(slots=s.slots, buildings=places, precise=[])
    save()
    s.enter()
    log.setdefault("initial",s.expected)
    save()


def run(hwnd,catalog,diag,stop,report,preview,fast=True):
    from resource_updater import ContinuousWindowCapture, USER32, _proc_name, GAME_EXES
    if not hwnd or _proc_name(hwnd) not in GAME_EXES:
        raise RuntimeError("请先绑定蓝色星原游戏窗口")
    cv2.setNumThreads(2)
    data=json.loads(catalog.read_text(encoding="utf-8-sig"))
    report("PREFLIGHT",0,"加载家园工种表与本地 OCR")
    reader=Reader(data)
    diag.mkdir(exist_ok=True,parents=True)
    path=diag/("homestead-"+str(time.time_ns())+".json")
    log={"fast":fast,"preview":preview,"records":{},"plan":[]}
    def save():
        path.write_text(json.dumps(log,ensure_ascii=False,indent=2,default=asdict),encoding="utf8")
    save()
    USER32.SetForegroundWindow(hwnd)
    with ContinuousWindowCapture(hwnd) as cap:
        s=Session(hwnd,cap,reader,stop,report)
        s.audit=log.setdefault("station_checks",[])
        s.trace=log.setdefault("station_events",[])
        s.persist=save
        prepare(s,preview,log,save)
        from homestead_buildings import place
        places=log["buildings"]
        jobs=[j for j in JOBS if any(job==j for job,_ in s.slots)]
        misses=0
        for job in jobs:
            records,skipped=s.scan(job,data if fast else None)
            misses+=skipped
            log["records"][job]=records
            save()
        while getattr(s,"bounds",None):
            needed=plan(data,log["records"],s.slots,s.bounds)
            if not needed:
                break
            for job in sorted(needed):
                report("RUNNING",2,f"{job} · 跨工种冲突影响最优分配，从上次停止处补扫")
                records,_=s.scan(job,resume=log["records"][job])
                log["records"][job]=records
                s.bounds={key:v for key,v in s.bounds.items() if key[0]!=job}
                save()
        chosen=plan(data,log["records"],s.slots)
        care=[r for r in chosen if r["job"]=="照料"]
        if care:
            log["care"]={role:[r["pet"].name if r["pet"] else None
                                for r in care if r["role"]==role]
                         for role in ("牧场","投食点","孵化")}
            report("RUNNING",3,"照料选人 · "+" · ".join(
                f"{role} {sum(bool(v) for v in names)}/{len(names)}"
                for role,names in log["care"].items() if names))
        log["plan"]=chosen
        save()
        for item in chosen:
            report("RUNNING",3,summary(item))
        ready=[r for r in chosen if r["pet"]]
        if not preview:
            for job in jobs:
                targets=[r for r in ready if r["job"]==job]
                if targets:
                    s.apply(job,targets)
            s.verify(s.frame())
            if ready:
                try:
                    for role in place(s,places,ready):
                        log["precise"].append(role)
                        save()
                except RuntimeError as exc:
                    log["station_error"]=str(exc)
                    save()
                    raise
        result="预览完成，未改派驻" if preview else "精确派驻完成"
        from collections import Counter
        missing=Counter(r["role"] for r in chosen if not r["pet"])
        if not preview:
            missing+=Counter(r["role"] for r in ready)-Counter(log["precise"])
            result=f"已入屋 {len(ready)} 只 · 精确派驻 {len(log['precise'])} 只"
        absent="、".join(missing.elements())
        if absent:
            result+=f" · 缺 {absent}"
        report("DONE" if not absent else "ERROR",4,
               f"{result} · {len(chosen)-sum(missing.values())}/{len(chosen)} · 空格或未识别 {misses} · 记录 {path.name}")
