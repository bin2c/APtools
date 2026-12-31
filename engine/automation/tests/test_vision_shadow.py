from threading import Event
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from engine.automation.perception.vision_shadow import MotionProbe, ShadowWorker


def texture(seed=1):
    return np.random.default_rng(seed).integers(0, 256, (540, 960, 3), dtype=np.uint8)


def test_translation_and_resets():
    p = MotionProbe()
    a = texture()
    a.flags.writeable = False
    b = cv2.warpAffine(a, np.float32([[1, 0, 9], [0, 1, -6]]), (960, 540))
    assert p.observe(a, 1, "a")["state"] == "reset"
    r = p.observe(b, 1.1, "a")
    assert (r["dxPx"], r["dyPx"]) == pytest.approx((9, -6), abs=.6)
    for t, source, img in [(2,"a",a), (2,"a",a), (2.1,"b",a), (2.2,"b",a[:400])]:
        assert p.observe(img, t, source) == {"state":"reset"}


def test_cut_and_blank():
    p = MotionProbe()
    p.observe(texture(), 1, "a")
    assert "dxPx" not in p.observe(texture(2), 1.1, "a")
    blank = np.zeros_like(texture())
    p.observe(blank, 2, "a")
    assert p.observe(blank, 2.1, "a") == {"state":"sparse"}


def test_overload_and_error_isolation():
    w = ShadowWorker()
    entered, resume = Event(), Event()
    seen = []
    def observe(image, ts, source):
        seen.append(ts)
        if ts == 1:
            entered.set()
            resume.wait(2)
            raise ValueError()
    w.probe.observe = observe
    for ts in (1, 2, 3):
        w.submit(SimpleNamespace(ts=ts, image=None, source="test"))
        assert entered.wait(1)
    resume.set()
    result = w.close()
    assert seen == [1, 3]
    assert result["errors"] == result["skipped"] == 1
    assert not w.thread.is_alive()
