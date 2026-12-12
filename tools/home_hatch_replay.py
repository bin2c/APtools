"""Replay 18-40-51 with simulated actions, no live input."""
from pathlib import Path
import sys
from unittest.mock import patch
import cv2
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
import home_quick as q

class Replay(q.Home):
    def frame(self):
        return next(self.frames)
    def click(self, point, wait=.55):
        self.actions.append(point)
    def wheel(self, x, y, delta):
        assert delta > 0
    def esc(self):
        self.actions.append("esc")

cap = cv2.VideoCapture(sys.argv[1])
def shot(t):
    cap.set(cv2.CAP_PROP_POS_MSEC, t*1000)
    ok, image = cap.read()
    assert ok
    return cv2.resize(image,(2560,1440))

ocr = q.BoxOcrWorker()
try:
    h = Replay(0,ocr)
    h.actions = []
    # The recording stops with two vacancies. End at the next choice rather
    # than inventing confirmation frames. Duplicate popup frames test debounce.
    times = [2.5,4,4.4,6.3,8.8,8.8,9.8,10.2,12,12,13,15,15,16,17.5,
             17.5,17.5,18.8,20,23.5,23.5,25,26.3,28.8,28.8]
    h.frames = (shot(t) for t in times)
    with patch.object(q.time,'sleep'):
        try:
            h.hatch(1)
        except StopIteration:
            pass
    assert h.actions[:8] == [(1955,1205),"esc"]*4, h.actions
    assert len(h.actions)==15, h.actions
    for i,expected in enumerate((779,948,1117)):
        x,y = h.actions[8+3*i]
        assert abs(x-expected)<5 and abs(y-323)<5
        if i<2:
            assert h.actions[9+3*i:11+3*i] == [(2106,1204),(1670,880)]
    print("PASS",h.actions)

    # Ten eggs, three stations, four slots apiece. Keep the same inventory
    # visible to catch accidental retries even if status labels are delayed.
    inventory, buildings = shot(17.5), shot(1.3)
    points = q.egg_points(inventory)
    assert len(points) == 10
    class Chain(q.Home):
        def __init__(self):
            super().__init__(0,None)
            self.inside = False
            self.placed = []
            self.turns = []
            self.scrolled = 0
        def text(self,*args):
            return ""
        def frame(self):
            return inventory if self.inside else buildings
        def buildings(self,f):
            return not self.inside
        def incubator(self,f):
            return self.inside
        def click(self,point,wait=.5):
            if not self.inside:
                self.inside = True
                self.free = 4
                self.turns.append(len(self.placed))
            elif point == (2106,1204):
                self.free -= 1
            else:
                self.placed.append(point)
        def slots(self,f):
            return 0,self.free
        def button(self,f):
            return "开始" if self.free else "取消"
        def esc(self):
            self.inside = False
        def wheel(self,x,y,d):
            if self.inside and d>0:
                assert not self.placed
            elif self.inside:
                assert len(self.placed)==10
                self.scrolled += 1
    chain = Chain()
    with patch.object(q.time,"sleep"), patch.object(q,"egg_points",wraps=q.egg_points) as scan:
        chain.visit(buildings,"孵化",q.grid.buildings,chain.hatch)
        assert scan.call_count==1, scan.call_count
    assert chain.turns == [0,4,8], chain.turns
    assert chain.placed==points and chain.scrolled==2
    print("three stations PASS",chain.turns,chain.placed)

finally:
    cap.release()
    ocr.close()
