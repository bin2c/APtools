"""Offline replay of the 17:28:39 recording. No game input."""
import sys
from pathlib import Path
import cv2
import numpy as np
sys.path.insert(0, str(Path.cwd() / "engine"))
import home_quick as q
import sell_runner as sale


class Replay(q.Home):
    def __init__(self, frames, ocr):
        super().__init__(0, ocr)
        self.frames = iter(frames)
        self.actions = []

    def frame(self, shop=False):
        return next(self.frames)

    def click(self, pos, wait=.55):
        self.actions.append(pos)

    def wheel(self, x, y, delta):
        pass

    def esc(self):
        self.actions.append("esc")


video = cv2.VideoCapture(sys.argv[1])
def frame(t):
    video.set(cv2.CAP_PROP_POS_MSEC, t*1000)
    ok, image = video.read()
    assert ok
    return image


ocr = q.BoxOcrWorker()
try:
    hub, reward, after, a, b, c, confirm, done, panel, end = map(
        frame, [3,4.4,5.5,7.9,9.4,10.4,11,12,13,15])
    video.release()
    left = after.copy()
    left[850:1070,390:640] = 0
    start = hub.copy()
    start[850:1070,390:640] = 0
    h = Replay([start]*16+[reward,left,left], ocr)
    h.collect()
    assert len(h.actions)==2 and h.actions[1]==(2475,352)
    # Building disappears, ranch loads late, first ranch click is ignored.
    h = Replay([hub,hub,left,left,left]+[start]*7+[reward,start,left,left],ocr)
    h.collect()
    assert h.actions == [q.basket(hub,0),q.basket(start,1),q.basket(start,1),(2475,352)]
    assert [item["sell"] for item in sale.find_target_cards(a,ocr)] == [False]*3+[True]*2
    # Hide quantity, price, income and mode: selling uses the default card click.
    for f in (a,b,c):
        f[225:315,2090:2375] = 0
        f[277:307,1425:1460] = 0
        for x in (875,1315):
            f[687:727,x+330:x+427] = 0
            f[778:836,x+51:x+220] = 0
    shifted = a.copy()
    shifted[360:1140,860:1755] = a[417:1197,860:1755]
    assert sale.marked_card(shifted,ocr)["y"] in range(705,712)
    selected = c.copy()
    if len(sys.argv) > 2:
        selected = cv2.resize(cv2.imread(sys.argv[2]), (2560,1440))
    selected[:340] = 0
    assert not sale.sell_button(confirm)
    assert not sale.sell_button(hub)
    button = sale.sell_button(selected)
    assert button and 2090 < button[0] < 2140 and 1150 < button[1] < 1180
    h = Replay([after,after,a,a,b,b,c,c,c,c,c,c,hub,selected,confirm,done,panel,end],ocr)
    sale.sell_home(h)
    print(h.actions)
    assert h.actions[0] == (410,1120)
    assert all(abs(x-1088)<=3 and abs(y-765)<=3 for x,y in h.actions[1:3])
    assert h.actions[3:] == [(1565,1221),
                         button,(1670,880),(1280,1070),"esc"]
    try:
        sale.check_selection(h,b,0)
    except RuntimeError as exc:
        assert "出售栏" in str(exc)
    else:
        raise AssertionError("unexpected selection accepted")
    leg = a[518:675,1315:1742].copy()
    leg[65:,310:] = a[752:844,1185:1302]
    assert sale.inspect_card(leg,ocr)[1]
    leg[65:,310:] = (120,170,70)
    assert not sale.inspect_card(leg,ocr)[1]
    print("PASS")
finally:
    ocr.close()
