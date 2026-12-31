from threading import Event
from types import SimpleNamespace
import json

import numpy as np
import pytest
from engine.automation.core import route_anchor
from engine.automation.perception import flight_shadow as fs
from engine.automation.tests.test_route_anchor import test_reference_roundtrip_and_release as roundtrip


@pytest.mark.parametrize("up", [False, True])
def test_end_to_end(up, tmp_path, monkeypatch, clock):
    monkeypatch.setenv("APTOOLS_VISION_FLIGHT_SHADOW","1")
    done = Event()
    write = fs.write_result
    def record(*args):
        write(*args)
        done.set()
    monkeypatch.setattr(fs,"write_result",record)
    roundtrip(tmp_path,monkeypatch,clock,up)
    assert done.wait(5)
    row = json.loads(next(tmp_path.rglob("flight-shadow-*.jsonl")).read_text())
    assert row["frameSeq"] == 3 and row["nearHits"] == 2
    assert row["direction"] == ("up" if up else "down")
    assert row["common"] >= 8 and row["comparison"] == "agree"


def test_failed_submission(tmp_path, monkeypatch, clock):
    monkeypatch.setenv("APTOOLS_VISION_FLIGHT_SHADOW","1")
    def fail(*args):
        raise RuntimeError()
    monkeypatch.setattr(fs,"submit_pair",fail)
    roundtrip(tmp_path,monkeypatch,clock,True)


def test_disabled(tmp_path, monkeypatch, clock):
    monkeypatch.delenv("APTOOLS_VISION_FLIGHT_SHADOW",raising=False)
    calls=[]
    monkeypatch.setattr(fs,"submit_pair",lambda *args:calls.append(args))
    roundtrip(tmp_path,monkeypatch,clock,False)
    assert not calls


def test_reject_changed_scene():
    rng = np.random.default_rng(22)
    def texture():
        return rng.integers(0,256,(270,480),np.uint8)
    ref=texture()
    pair=(ref,SimpleNamespace(image=texture()),SimpleNamespace(image=ref),9,2)
    result=fs.evaluate_pair(pair,"up","scene_proximity")
    assert result["comparison"]=="inconclusive"
    assert result["common"]==0
