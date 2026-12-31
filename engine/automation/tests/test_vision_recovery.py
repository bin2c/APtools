from types import SimpleNamespace
import numpy as np
import pytest
from engine.automation.perception.map_prediction import MapPredictor
from engine.automation.perception.camera_motion import CameraProbe


def fix(i, region="a"):
    return SimpleNamespace(ts=i/20, x=2*i, y=2, confidence=.88, region=region)


def test_dropout_and_jump():
    p=MapPredictor()
    for i in range(20):
        p.update(i/20, fix(i))
    assert p.update(1,None)["x"] == pytest.approx(40,abs=.3)
    assert p.update(1.05,None)["mode"]=="predicted"
    assert "x" not in p.update(1.2,None)
    assert p.update(1.4,None)=={"mode":"lost"}
    assert p.update(1.5,fix(30))["mode"]=="reset"
    f=fix(31)
    f.x=500
    assert p.update(f.ts,f)["mode"]=="rejected"
    assert p.update(1.6,fix(32,"b"))["mode"]=="reset"


def test_camera_loss():
    p=CameraProbe()
    img=np.zeros((270,480,3),np.uint8)
    for i in range(8):
        p.observe(img,i/20,(0,fix(i)))
    assert p.observe(img,.4,(1,None))["prediction"]["mode"]=="predicted"
    assert p.observe(img,.45,((0,1),fix(9)))["prediction"]["mode"]=="filtered"
    assert p.observe(img,.5,((1,2),fix(10)))["prediction"]["mode"]=="reset"


def test_optional_model(monkeypatch):
    from engine.automation.perception.xfeat_locator import recover
    monkeypatch.delenv("APTOOLS_XFEAT_MODEL",raising=False)
    assert recover(None,None,None,"up") is None
