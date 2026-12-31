from engine.automation.core.egg_planner import EggPlan, load_nodes, solve_group, classify
from engine.automation.core.contracts import map_transform
from itertools import permutations
import random


def test_dp_matches_exhaustive_tiny_euclidean_graph():
    import math
    rng=random.Random(113)
    for n in range(1,8):
        pts={str(i):(rng.random(),rng.random()) for i in range(n)}
        pts["beacon"]=(0,0)
        cost=lambda a,b: math.dist(pts[a],pts[b])
        edges={a:[(b,cost(a,b)) for b in pts if b!=a] for a in pts}
        targets=set(pts)-{"beacon"}
        path,missing,seconds=solve_group(edges,targets,start="beacon")
        brute=min(sum(cost(a,b) for a,b in zip(("beacon",)+p,p)) for p in permutations(targets))
        assert abs(seconds-brute)<1e-8 and not missing
        assert {k for k,work in path if work}==targets


def test_transit_and_closed_edge():
    edges={"beacon":[("a",1)],"a":[("b",2)],"b":[("c",3)]}
    assert solve_group(edges,{"b"})[0]==[("beacon",False),("a",False),("b",True)]
    assert solve_group(edges,{"b","c"},blocked={("b","c")})[1]==["c"]
    edges["a"].append(("c",1))
    assert solve_group(edges,{"c"},start="a")[0]==[("c",True)]


def test_today_and_incremental_events():
    nodes=load_nodes()
    planner=EggPlan(nodes)
    assert len(nodes)==120 and len(planner.groups)==24
    n=nodes[0]
    key=n["id"]
    x,y=map_transform(n["region"]).world_to_canvas(n["x"],n["z"])
    marker=(1,n["region"],x,y,True,False)
    assert planner.update(searched=[key])["actions"][key]=="skip"
    assert planner.update(marks=[marker])["actions"][key]=="pickup"
    assert planner.update(picked=[key])["actions"][key]=="collected"
    assert planner.update(searched=[v["id"] for v in nodes])["groups"]==[]


def test_ambiguous_does_not_auto_collect():
    n=load_nodes()[0]
    other=dict(n,id="other",x=n["x"]+20)
    x,y=map_transform(n["region"]).world_to_canvas(n["x"],n["z"])
    marker=(1,n["region"],x,y,False,False)
    assert set(classify([n,other],[marker])[0].values())=={"verify"}


def test_silent_track_80m_radius_and_corridor_subtraction_before_dp(tmp_path):
    """Hidden visited trajectory excludes nests within 80m (points + continuous segments),
    does NOT bridge teleport jumps (>140m), and still keeps spotted-unpicked egg markers."""
    from engine.automation.core.egg_planner import read_day
    from engine.automation.core.star_markers import append_silent_egg_track, game_day_for

    nodes = load_nodes()
    # Pick 4 synthetic nodes in xysg to test exact 80m geometry + DP planning
    base = nodes[0]
    reg = base["region"]
    tf = map_transform(reg)
    n_inside = dict(base, id="n_inside", prev="beacon", x=base["x"], z=base["z"])
    n_edge_out = dict(base, id="n_edge_out", prev="n_inside", x=base["x"] + 82.0, z=base["z"])
    n_mid_seg = dict(base, id="n_mid_seg", prev="beacon", x=base["x"] + 50.0, z=base["z"] + 200.0)
    n_tp_gap = dict(base, id="n_tp_gap", prev="beacon", x=base["x"] + 200.0, z=base["z"] + 500.0)

    db_path = tmp_path / "aptools.db"
    # Walk near n_inside (79m away -> excluded) while n_edge_out is 82m away (kept)
    px0, py0 = tf.world_to_canvas(n_inside["x"] - 79.0, n_inside["z"])
    assert append_silent_egg_track(db_path, reg, px0, py0) is True

    # Walk across a continuous 100m leg straddling n_mid_seg (offset 60m sideways -> excluded by 80m corridor)
    ax, ay = tf.world_to_canvas(n_mid_seg["x"] - 50.0, n_mid_seg["z"] - 60.0)
    bx, by = tf.world_to_canvas(n_mid_seg["x"] + 50.0, n_mid_seg["z"] - 60.0)
    assert append_silent_egg_track(db_path, reg, ax, ay) is True
    assert append_silent_egg_track(db_path, reg, bx, by) is True

    # Teleport jump > 140m across n_tp_gap (start 120m left, end 120m right -> 240m jump must NOT exclude n_tp_gap!)
    tx0, ty0 = tf.world_to_canvas(n_tp_gap["x"] - 120.0, n_tp_gap["z"])
    tx1, ty1 = tf.world_to_canvas(n_tp_gap["x"] + 120.0, n_tp_gap["z"])
    assert append_silent_egg_track(db_path, reg, tx0, ty0) is True
    assert append_silent_egg_track(db_path, reg, tx1, ty1) is True

    marks, tracks = read_day(db_path, uid="default", day=game_day_for(), include_silent_tracks=True)
    assert reg in tracks and len(tracks[reg]) == 5

    subset = [n_inside, n_edge_out, n_mid_seg, n_tp_gap]
    planner = EggPlan(subset, marks, tracks=tracks)
    state = planner.update()
    assert state["actions"]["n_inside"] == "skip"
    assert state["actions"]["n_mid_seg"] == "skip"
    assert state["actions"]["n_edge_out"] == "search"
    assert state["actions"]["n_tp_gap"] == "search"
    # DP plan only schedules the 2 unvisited nests (never wastes time on n_inside or n_mid_seg)
    planned_work = {k for g in state["groups"] for k, act in g["steps"] if act not in ("teleport", "transit")}
    assert planned_work == {"n_edge_out", "n_tp_gap"}

    # Spotted unpicked egg marker within the 80m trail still overrides skip -> pickup!
    ix, iy = tf.world_to_canvas(n_inside["x"], n_inside["z"])
    state_with_mark = planner.update(marks=[(99, reg, ix, iy, True, False)])
    assert state_with_mark["actions"]["n_inside"] == "pickup"


def test_egg_hunt_subtracts_silent_tracks_on_start(tmp_path):
    """EggHunt reads silent tracks from DB at startup and excludes covered nests before DP planning."""
    from types import SimpleNamespace as Obj
    from unittest.mock import Mock
    from engine.automation.tasks import egg_hunt as hunt
    from engine.automation.perception.egg_marker import EggMarker
    from engine.automation.core.star_markers import append_silent_egg_track

    all_nodes = load_nodes()
    n0 = all_nodes[0]
    n1 = next(
        n for n in all_nodes
        if n["region"] == n0["region"] and abs(n["x"] - n0["x"]) + abs(n["z"] - n0["z"]) > 300
    )

    db_path = tmp_path / "aptools.db"
    tf = map_transform(n0["region"])
    # Record a hidden footprint 30m away from n0 (well within 80m radius)
    fx, fy = tf.world_to_canvas(n0["x"] + 30.0, n0["z"])
    assert append_silent_egg_track(db_path, n0["region"], fx, fy) is True

    task = hunt.EggHunt(
        Obj(teleport=Mock()),
        Obj(wait_next=Mock()),
        Obj(key_down=Mock(), key_up=Mock(), tap_key=Mock(), click_normalized=Mock()),
        Obj(cancelled=False, release_all=Mock(), touch=lambda: None),
        Obj(locate=Mock()),
        Obj(vision=Mock(), ensure_mode=Mock(), ascend_key="SPACE", descend_key="CTRL"),
        Obj(available=True),
        EggMarker(),
        Mock(),
        lambda: 0.0,
        Mock(),
        None,
        db_path,
        {},
    )
    state = task.plan.update()
    assert state["actions"][n0["id"]] == "skip"
    assert state["actions"][n1["id"]] == "search"
    planned_work = {k for g in state["groups"] for k, act in g["steps"] if act not in ("teleport", "transit")}
    assert n0["id"] not in planned_work
    assert n1["id"] in planned_work

