import cv2
import numpy as np
import pytest

from engine.automation.perception.vision_shadow import MotionProbe, RegionalProbe, ShadowWorker


@pytest.mark.parametrize("angle,scale", [(2,1),(0,1.04),(4,1),(0,1.08)])
def test_known_transform(angle, scale):
    a = np.random.default_rng(1).integers(0,256,(540,960,3),dtype=np.uint8)
    m = cv2.getRotationMatrix2D((480,270), angle, scale)
    m[:,2] += [6,-3]
    b = cv2.warpAffine(a,m,(960,540))
    probe = RegionalProbe()
    probe.observe(a,1,"game")
    result = probe.observe(b,1.1,"game")
    assert result["method"] == "regional"
    assert (result["dxPx"],result["dyPx"]) == pytest.approx((6,-3),abs=.5)
    assert result["scale"] == pytest.approx(scale,abs=.01)
    assert result["rotationDeg"] == pytest.approx(-angle,abs=.2)


def test_reject_cut():
    rng = np.random.default_rng(34)
    probe = RegionalProbe()
    for i in range(10):
        r = probe.observe(rng.integers(0,256,(360,640,3),dtype=np.uint8),i*.1,"game")
        assert "dxPx" not in r


@pytest.mark.parametrize("enabled", [False,True])
def test_opt_in(monkeypatch,enabled):
    monkeypatch.setenv("APTOOLS_VISION_REGIONAL", str(int(enabled)))
    worker = ShadowWorker()
    worker.close()
    assert type(worker.probe) is (RegionalProbe if enabled else MotionProbe)
