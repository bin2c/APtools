import json
import sqlite3
import threading
from types import SimpleNamespace as Obj

import numpy as np
from engine.automation.core.survey_plan import Coverage, REGIONS, shortest, union
from engine.automation.tasks.survey import SurveyTask


def test_plans():
    assert shortest({"a":3,"b":5,"c":10},15) == ("b","c")
    assert list(REGIONS) == ["xysg", "fls"]
    for r,n in zip(REGIONS,[4,5]):
        c = Coverage(r)
        assert len(c.plan()) == n
        assert union(c.options[k] for k in c.plan()) == c.target
        c.seen = c.mask((4096,4096))
        assert not c.seen & c.known == 0
        assert c.report()["gaps"]


def run_sim(tmp_path, mode):
    clock = [0.]
    stop = threading.Event()
    if mode == "stop":
        stop.set()
    stations = {r:Coverage(r).stations for r in REGIONS}
    calls = []
    def tp(r, choice, default_id):
        calls.append(choice)
        x,y = stations[r][choice]
        if mode == "fail" and len(calls)==1:
            raise RuntimeError("test")
        if mode == "drift" and len(calls)==1:
            x,y = 4096,4096
        return Obj(ok=True,beacon=dict(actualX=x, actualY=y))
    image = np.random.default_rng(1).integers(0,255,(360,640,3),dtype=np.uint8)
    def frame(seq,timeout):
        clock[0] += .2
        if mode != "frozen":
            image[0,0,0] = seq % 255
        return Obj(seq=seq+1,ts=0 if mode=="stale" else clock[0],image=image)
    hits = []
    session = Obj(cancelled=False,touch=lambda:None,release_all=lambda reason:None)
    star = Obj(ready=True,reset=lambda:None,scan=lambda *a,**k: Obj(triggered=mode=="hits",peaks=[(.99,300,180)]))
    task = SurveyTask(Obj(teleport=tp), Obj(latest=lambda:None,wait_next=frame), Obj(),session,
                      star,lambda:clock[0],lambda *a:None,None,tmp_path/"demo.db",hits.append)
    result = task.run(stop_event=stop)
    report = json.loads((tmp_path/"automation_logs/survey-latest.json").read_text("utf8"))
    assert len(set(calls)) == len(calls)
    return result,report,calls,hits


def test_nominal_and_duplicate(tmp_path):
    result, report, calls, hits = run_sim(tmp_path,"hits")
    assert result.status=="finished" and len(calls)==9 and len(hits)==9
    assert all(not info["missingSpawns"] for info in report.values())
    assert not run_sim(tmp_path,"hits")[3]
    with sqlite3.connect(tmp_path/"demo.db") as db:
        assert db.execute("select count(*) from star_map_markers").fetchone()[0]==9


def test_no_false_success(tmp_path):
    assert run_sim(tmp_path,"stop")[2]==[]
    result,report,_,_ = run_sim(tmp_path,"stale")
    assert result.status=="partial" and len(report["fls"]["missingSpawns"])==814
    assert run_sim(tmp_path,"frozen")[0].status == "partial"
    for mode in ("fail","drift"):
        result,report,calls,_ = run_sim(tmp_path,mode)
        assert calls[-1].startswith("tp_fls_") and len(calls)>9
        assert not report["fls"]["missingSpawns"]
