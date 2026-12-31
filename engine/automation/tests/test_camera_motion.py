from types import SimpleNamespace
import cv2
import numpy as np
import pytest
from engine.automation.perception.camera_motion import CameraProbe, estimate_motion, observed_locator


def scene(yaw=2, pitch=-1):
    src = np.random.default_rng(11).uniform([5,5],[379,211],(140,2))
    k = np.array([[381.36,0,192],[0,381.36,108],[0,0,1]])
    rotation = cv2.Rodrigues(np.radians([pitch,yaw,0.]))[0]
    dst = cv2.perspectiveTransform(src[None], k@rotation@np.linalg.inv(k))[0]
    return src,dst


@pytest.mark.parametrize("yaw,pitch", [(2,-1),(-4,3),(0,0),(8,-3)])
def test_rotation(yaw,pitch):
    src,dst = scene(yaw,pitch)
    dst[:14] += 40
    r = estimate_motion(src,dst,(384,216),80)
    assert r["yawDeg"] == pytest.approx(yaw,abs=.03)
    assert r["pitchDeg"] == pytest.approx(pitch,abs=.03)


def test_lower_foreground():
    src,dst = scene()
    dst[src[:,1]>160,1] += 6
    r = estimate_motion(src,dst,(384,216),80)
    assert r["zones"]["lower"]["verticalPx"] > 5
    assert r["zones"]["upper"]["medianPx"] < .2


def test_bad_matches():
    src,dst = scene()
    assert estimate_motion(src,dst[::-1],(384,216),80)["state"] == "uncertain"
    assert estimate_motion(src[:8],dst[:8],(384,216),80)["state"] == "lost"


def fix(ts, x=0, region="a"):
    return SimpleNamespace(ts=ts,x=x,y=0,confidence=.95,region=region)


def test_pairing():
    im = np.random.default_rng(19).integers(0,256,(540,960,3),dtype=np.uint8)
    p = CameraProbe()
    assert p.observe(im,1,fix(1))["state"] == "reset"
    assert p.observe(im,1.1,fix(1.1,1))["evidence"] == "map_motion"
    assert p.observe(im,1.2,fix(1.1))["state"] == "unpaired"
    for t,region in [(1.3,"a"),(1.4,"b"),(2,"b")]:
        assert p.observe(im,t,fix(t,region=region))["state"] == "reset"
    assert p.observe(im,2.1,(2,fix(2.1,region="b")))["state"] == "reset"
    assert p.observe(im,2.2,fix(2.2,float("nan")))["state"] == "unpaired"


def test_locator_keeps_result():
    class Locator:
        def locate(self, frame, ts=None):
            return frame
        def reset(self):
            return 3
    captured = []
    obj = observed_locator(Locator,SimpleNamespace(submit=captured.append))()
    f = fix(1)
    assert obj.locate(f,1) is f
    assert captured[-1].source == (0,f)
    assert obj.reset() == 3
    obj.locate(None,2)
    assert captured[-1].source == (2,None)
    obj = observed_locator(Locator,None)()
    assert obj.locate(f,1) is f

@pytest.mark.parametrize("xs,expected", [([0,2,0,2,0],"unresolved"),([0,0,2,2,2],"moving"),([0,20,0,0,0],"jump"),([0,5,10,15,20],"moving"),([0,10,-10,0,0],"jump")])
def test_window_net_distance(xs,expected):
    p = CameraProbe()
    im = np.random.default_rng(19).integers(0,256,(360,640,3),dtype=np.uint8)
    for i,x in enumerate(xs):
        r = p.observe(im,i*.1,fix(i*.1,x))
    assert r["windowEvidence"] == expected
    assert "windowEvidence" not in p.observe(im,.5,fix(.5,region="b"))
