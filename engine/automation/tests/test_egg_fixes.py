import sqlite3
from types import SimpleNamespace as Obj
import pytest

from engine.automation.core.egg_fixes import project_eggs
from engine.automation.core.star_markers import prepare_star_payload


def save(path, point, used, slot=1, uid="one", dt=1798525102, region="xysg", player=1000):
    return prepare_star_payload(
        {"uid":uid,"score":.93,"kind":"egg"}, pose=(region,player,2000),
        route_id="egg:test" if slot==1 else "egg:2:test", db_path=path,
        detected_at=dt, egg_reserved=used,
        egg_point=None if point is None else (region,point,2000))


def test_reversed_slots_keep_identity_after_120s(tmp_path):
    db=tmp_path/"test.db"
    seen=set()
    a,b=save(db,1020,seen),save(db,1045,seen,2)
    assert a["markerId"]!=b["markerId"]
    seen=set()
    c,d=save(db,1043,seen,dt=1798525602),save(db,1024,seen,2,dt=1798525602)
    assert c["markerId"]==b["markerId"] and d["markerId"]==a["markerId"]
    assert d["mapX"]==1022 and c["mapX"]==1044
    assert c["duplicate"] and d["duplicate"]
    with sqlite3.connect(db) as con:
        assert con.execute("select count(*) from star_map_markers").fetchone()[0]==2


def test_fallback_promotes_once_and_does_not_move_back(tmp_path):
    db=tmp_path/"test.db"
    a=save(db,None,set())
    b=save(db,1170,set(),dt=1798525602)
    c=save(db,None,set(),player=1340)
    assert a["markerId"]==b["markerId"]==c["markerId"]
    assert b["mapX"]==c["mapX"]==1170
    assert save(db,1250,set())["markerId"]!=a["markerId"]


def test_uid_region_day_never_mix(tmp_path):
    db=tmp_path/"test.db"
    assert len({save(db,1120,set(),**k)["markerId"] for k in (
        {},{"region":"fls"},{"dt":1798611502},{"uid":"two"})})==4


@pytest.mark.parametrize("factor",[1,1.5,2])
def test_project_minimap_only_with_fresh_match(factor):
    loc=Obj(circle=(96*factor,82*factor,62*factor),
            tracker=Obj(last=Obj(scale=2,region="xysg")),
            last_fix=lambda:Obj(ts=15,region="xysg",x=1000,y=2000))
    egg=Obj(minimap_hits=[(127,51),(154,82),None])
    img=Obj(shape=(720*factor,1280*factor,3))
    assert project_eggs(egg,loc,img,15)==(("xysg",1123,1877),None,None)
    assert project_eggs(egg,loc,img,16)==()
