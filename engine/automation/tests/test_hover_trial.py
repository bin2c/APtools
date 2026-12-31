from dataclasses import replace
import numpy as np
import pytest
from engine.automation.perception.scene_match import SceneMatchResult
from engine.automation.core.hover_trial import HoverTrial,correction


def obs(y=0,x=0):
    pts=tuple(((u,v),(u+x,v+y)) for u in range(40,440,40) for v in (45,95,145,195))
    return SceneMatchResult("matched",landmarks=pts,reference_id="reference",rotation_deg=0.,shift_y=y)


@pytest.mark.parametrize("direction,y,expected",[("up",10,"down"),("down",-10,"up"),("up",-10,"up")])
def test_control(direction,y,expected):
    start=y-10 if direction=="up" else y+10
    result=correction(obs(start),obs(y),direction,.16)
    assert result.direction==expected and result.seconds==.144


def test_trial():
    t=HoverTrial("reference")
    def decision(a,b):
        return t.decide(obs(a),obs(b),"up",.16,safe=True,map_delta=0)
    assert decision(0,12).direction=="down"
    assert decision(12,15).status=="stop"
    assert decision(0,12).status=="stop"


@pytest.mark.parametrize("sample",[obs(10,6),obs(10),replace(obs(8),rotation_deg=8),
    replace(obs(5),reference_id="other"),replace(obs(9),landmarks=())])
def test_refuse(sample):
    assert correction(obs(10),sample,"up",.12).status=="stop"


def test_aligned():
    assert correction(obs(10),obs(1),"down",.1).status=="aligned"


@pytest.mark.parametrize("safe,distance",[(False,0),(True,5),(True,float('nan'))])
def test_guards(safe,distance):
    assert HoverTrial("reference").decide(obs(),obs(8),"up",.1,safe=safe,map_delta=distance).status=="stop"


def test_no_motion_is_not_recovery():
    result=correction(obs(),obs(.03),"up",.16)
    assert result.status=="stop" and result.detail=="no_measurable_response"
