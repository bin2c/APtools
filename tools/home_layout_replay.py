"""Offline only. Pass the egg recording and mill recording in that order."""
from pathlib import Path
from unittest.mock import patch
import sys
import cv2
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"engine"))
import home_quick as q
import mill_runner as mill


def shot(path, t):
    video = cv2.VideoCapture(path)
    video.set(0, t*1000)
    ok, f = video.read()
    video.release()
    assert ok
    return f


class Sim(q.Home):
    def __init__(self, top, lower):
        self.top, self.lower = top, lower
        self.page = lower
        self.clicked = []
    def frame(self):
        return self.page
    def click(self, pt, wait):
        self.clicked.append(pt)
    def esc(self):
        pass
    def buildings(self, f):
        return True
    def text(self, *args):
        return ""


def scroll(scan, x, y, delta):
    scan.home.page = scan.home.top if delta > 0 else scan.home.lower


egg = shot(sys.argv[1], 1.05)
a = egg.copy()
a[640:1040,240:2050] = egg[230:630,240:2050]
b = a.copy()
b[210:1170,230:2040] = a[410:1370,230:2040]
with patch.object(q.BuildingScan, "input", scroll), patch.object(q.time, "sleep"):
    sim = Sim(a,b)
    sim.visit(b, "孵化", q.grid.buildings, lambda i: None)
    assert sim.clicked == q.incubators(a) and len(sim.clicked)==6
    moved = egg.copy()
    moved[340:500,315:505] = egg[750:910,1707:1897]
    sim = Sim(moved,moved)
    sim.visit(moved,"磨坊",mill.mills,lambda i: None)
    assert len(sim.clicked)==2 and [p[0] for p in sim.clicked]==[404,1796]

assert len(q.grid.quotas({"孵化":6,"采矿":7},False,False))==13
assert len(q.grid.quotas({"孵化":20},False,False))==15
f = shot(sys.argv[2], 5)
assert len(mill.mills(shot(sys.argv[2],1)))==1
assert all(mill.locate(f,p) for p in (*mill.PRODUCTS,"start","maximum"))
assert mill.selected(sim,f,"盐") and not mill.selected(sim,shot(sys.argv[2],10),"盐")
print("PASS")


# Optional third recording starts in the world and opens the hub.
if len(sys.argv) > 3:
    hub = shot(sys.argv[3], 3)
    menu = shot(sys.argv[3], 1)
    idle = shot(sys.argv[2], 1)
    class Navigation(q.Home):
        def frame(self):
            return next(self.frames)
        def click(self, pt, wait):
            self.actions.append(pt)
        def esc(self):
            self.actions.append("esc")
        def visit(self, f, role, detector, action):
            assert self.buildings(f)
            self.actions.append(role)
    ocr = q.BoxOcrWorker()
    try:
        nav = Navigation(0,ocr)
        assert not nav.buildings(hub)
        assert not nav.incubator(idle)
        assert nav.incubator(shot(sys.argv[1],2.2))
        with patch.object(q.time, "sleep"):
            for frames, expected in [
                ([menu,hub,egg,egg],[(770,1322),(300,964),"孵化"]),
                ([hub,idle,idle],[(300,964),"孵化"]),
                ([idle,idle],["孵化"]),
                ([hub,hub,egg,egg],[(300,964),(300,964),"孵化"]),
            ]:
                nav.frames,nav.actions = iter(frames),[]
                nav.eggs()
                assert nav.actions == expected, nav.actions
            nav.frames,nav.actions = iter([hub]*20),[]
            try:
                nav.eggs()
            except RuntimeError as exc:
                assert "未开始扫描" in str(exc)
            else:
                raise AssertionError("scanned without opening building management")
            assert nav.actions == [(300,964)]*3
        print("navigation PASS")
    finally:
        ocr.close()
