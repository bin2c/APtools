"""仅回放指定录像。模拟点击和篮子消失，不发送游戏输入。"""
import sys, cv2, numpy as np
from pathlib import Path
import argparse
parser = argparse.ArgumentParser(description='离线回放家园截图、孵化录像和栗栗花小铺录像，不发出游戏输入')
parser.add_argument('hub')
parser.add_argument('egg')
parser.add_argument('shop')
args = parser.parse_args()
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engine'))
import home_quick as q
files = [args.egg, None, args.shop]

def get(i, t):
    v = cv2.VideoCapture(files[i])
    v.set(0, t * 1000)
    ok, f = v.read()
    v.release()
    assert ok
    return f
o = q.BoxOcrWorker()

class Replay(q.Home):

    def __init__(self, frames):
        self.frames = iter(frames)
        self.clicked = []
        self.ocr = o

    def frame(self, shop=False):
        return next(self.frames)

    def click(self, pos, wait=0.5):
        self.clicked.append(pos)

    def wheel(self, x, y, delta):
        assert delta > 0

    def esc(self):
        self.clicked.append('esc')
s = cv2.imdecode(np.fromfile(args.hub, dtype=np.uint8), cv2.IMREAD_COLOR)
f = cv2.resize(s, (2560, 1440))
print(q.hub(f), q.basket(f, 0), q.basket(f, 1))
g = f.copy()
g[850:1070, 390:640] = 0
j = g.copy()
j[1050:1260, 2100:2340] = 0
h = Replay([f, f, g, g, g, g, j, j])
h.collect()
assert len(h.clicked) == 2
print(h.clicked)
assert len(q.incubators(get(0, 1.05))) == 3
h = Replay([get(0, t) for t in [2.2, 6, 6, 6, 8.8, 10, 15, 15]])
h.hatch(1)
assert len(h.clicked) == 4
print(h.clicked)
h = Replay([get(2, t) for t in [7.8, 7.8, 15.5, 16.6, 18]])
h.buy([('金沙南瓜', 160, 10)])
assert (1660, 1005) in h.clicked
for qty in (1, 5):
    h = Replay([get(2, t) for t in [7.8, 7.8, 15.5, 16.6]])
    try:
        h.buy([('金沙南瓜', 160, qty)])
    except RuntimeError as e:
        print('guard:', e)
    else:
        raise AssertionError('wrong cost')
    assert (1660, 1005) not in h.clicked
for n in (1.55, 5.85, 7.8, 15.5, 29.8):
    f = get(2, n)
    assert len([name for name, _ in q.SEEDS if q.seed_point(f, name)]) == {1.55: 9, 5.85: 8, 7.8: 7, 15.5: 4, 29.8: 1}[n]
assert q.orders('1,0,0,0,0,0,0,0,2') == [('脆心红萝', 30, 1), ('云棉', 40, 2)]
print('offline replay passed')
o.close()
