import sqlite3
from types import SimpleNamespace as Obj
import pytest

from engine.automation.core.egg_fixes import project_eggs
from engine.automation.core.star_markers import prepare_star_payload


def save(path, point, used, slot=1, uid="one", dt=1798525102, region="xll", player=1000, py=2000):
    return prepare_star_payload(
        {"uid": uid, "score": 0.93, "kind": "egg"},
        pose=(region, player, py),
        route_id="egg:test" if slot == 1 else f"egg:{slot}:test",
        db_path=path,
        detected_at=dt,
        egg_reserved=used,
        egg_point=None if point is None else (region, point, py),
    )


def test_uncataloged_reversed_slots_keep_identity_after_120s(tmp_path):
    db = tmp_path / "test.db"
    seen = set()
    a, b = save(db, 1020, seen), save(db, 1045, seen, 2)
    assert a["markerId"] != b["markerId"]
    seen = set()
    c, d = save(db, 1043, seen, dt=1798525602), save(db, 1024, seen, 2, dt=1798525602)
    assert c["markerId"] == b["markerId"] and d["markerId"] == a["markerId"]
    assert d["mapX"] == 1022 and c["mapX"] == 1044
    assert c["duplicate"] and d["duplicate"]
    with sqlite3.connect(db) as con:
        assert con.execute("select count(*) from star_map_markers").fetchone()[0] == 2


def test_uncataloged_fallback_promotes_once_and_does_not_move_back(tmp_path):
    db = tmp_path / "test.db"
    a = save(db, None, set())
    b = save(db, 1170, set(), dt=1798525602)
    c = save(db, None, set(), player=1340)
    assert a["markerId"] == b["markerId"] == c["markerId"]
    assert b["mapX"] == c["mapX"] == 1170
    assert save(db, 1250, set())["markerId"] != a["markerId"]


def test_uid_region_day_never_mix(tmp_path):
    db = tmp_path / "test.db"
    ids = {
        save(db, 3165, set(), region="xysg", player=3165, py=6105)["markerId"],
        save(db, 3235, set(), region="fls", player=3235, py=2208)["markerId"],
        save(db, 3165, set(), region="xysg", player=3165, py=6105, dt=1798611502)["markerId"],
        save(db, 3165, set(), region="xysg", player=3165, py=6105, uid="two")["markerId"],
    }
    assert len(ids) == 4


def test_cataloged_egg_snaps_locks_and_drops_false_positives(tmp_path):
    db = tmp_path / "test.db"
    # 1) Far from any known nest in fls -> strictly dropped (0 false positives)
    fp = save(db, 1000, set(), region="fls", player=1000, py=2000)
    assert fp["duplicate"] is True and fp["dropped"] is True
    assert "markerId" not in fp

    # 2) Sighting near real nest 150209 (3233.4, 2208.1) with jitter -> snaps to exact nest coords
    first = save(db, 3260, set(), region="fls", player=3260, py=2230)
    assert not first.get("duplicate")
    assert first["routeId"] == "egg:nest:150209"
    assert first["mapX"] == 3233.4 and first["mapY"] == 2208.1

    # 3) Later revisit from another side (drifted 40m / world HUD fallback) -> locked, no duplicate!
    revisit = save(db, None, set(), region="fls", player=3150, py=2150, dt=1798525802)
    assert revisit["duplicate"] is True
    assert revisit["markerId"] == first["markerId"]
    assert revisit["mapX"] == 3233.4 and revisit["mapY"] == 2208.1

    # 4) Simultaneous dual sighting near adjacent pair 1301247 (3224.0, 6447.6) & video_114 (3175.0, 6429.0)
    seen = set()
    s1 = save(db, 3220, seen, slot=1, region="fls", player=3200, py=6440)
    s2 = save(db, 3180, seen, slot=2, region="fls", player=3200, py=6440)
    assert not s1.get("duplicate") and not s2.get("duplicate")
    assert {s1["routeId"], s2["routeId"]} == {"egg:nest:1301247", "egg:nest:video_114"}

    with sqlite3.connect(db) as con:
        assert con.execute("select count(*) from star_map_markers").fetchone()[0] == 3


@pytest.mark.parametrize("factor", [1, 1.5, 2])
def test_project_minimap_only_with_fresh_match(factor):
    loc = Obj(
        circle=(96 * factor, 82 * factor, 62 * factor),
        tracker=Obj(last=Obj(scale=2, region="xysg")),
        last_fix=lambda: Obj(ts=15, region="xysg", x=1000, y=2000),
    )
    egg = Obj(minimap_hits=[(127, 51), (154, 82), None])
    img = Obj(shape=(720 * factor, 1280 * factor, 3))
    assert project_eggs(egg, loc, img, 15) == (("xysg", 1123, 1877), None, None)
    assert project_eggs(egg, loc, img, 16) == ()
