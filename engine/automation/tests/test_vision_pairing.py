from types import SimpleNamespace
from dataclasses import replace
import numpy as np
import pytest
from engine.automation.perception.camera_motion import summarize_window
from engine.automation.perception.scene_match import SceneMatcher, compare_altitude


def path(xs):
    return [(SimpleNamespace(x=x,y=0,ts=i/20),0,0) for i,x in enumerate(xs)]


@pytest.mark.parametrize("speed",[0,10,35,70])
def test_same_path(speed):
    rows = path([i*speed/20 for i in range(11)])
    for short in (False,True):
        r = summarize_window(rows,short)
        assert r["speedD8"] == speed
        assert r["windowMs"] == (250 if short else 500)
        assert r["windowEvidence"] == ("moving" if speed else "unresolved")


def test_window_missing():
    assert summarize_window(path([1]*5),True) == {}
    for short in (True,False):
        assert summarize_window(path([0]*10+[30]),short)["windowEvidence"]=="jump"


def test_altitude_shared():
    m=SceneMatcher()
    a=np.random.default_rng(77).integers(0,256,(270,480,3),dtype=np.uint8)
    same=m.match_for_altitude(a,a)
    assert compare_altitude(same,same).status=="verified"
    assert compare_altitude(same,replace(same,reference_id="other")).status=="unknown"
    before=replace(same,landmarks=same.landmarks[:10])
    after=replace(same,landmarks=same.landmarks[10:20])
    assert compare_altitude(before,after).common_inliers==0
    assert compare_altitude(before,after).status=="unknown"
    assert compare_altitude(same,m.match_for_altitude(a,np.roll(a,20,axis=0))).status=="unknown"
    assert compare_altitude(same,m.match(a,a)).status=="unknown"
