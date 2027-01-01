"""Tests for full-frame shiny evidence, custom snapshot folder, and zero-pitch AutoSegmentExplorer."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from engine.automation.core.auto_explorer import (
    AutoSegmentExplorer,
    split_polyline_into_nodes,
    split_route_by_beacons,
)
from engine.automation.core.contracts import map_transform
from engine.automation.core.route_recorder import RouteRecorder, load_beacons_with_ids
from engine.automation.core.star_markers import prepare_star_payload
from engine.automation.core.star_snapshot import default_snapshot_dir, save_shiny_evidence_crop
from tools.auto_record_segments import load_hzr_preset


def test_shiny_evidence_frame_uses_custom_dir_and_persists_to_db(tmp_path):
    db_path = tmp_path / "aptools.db"
    custom_dir = tmp_path / "my_custom_snapshots"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE kv_settings (key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT)")
    conn.execute(
        "INSERT INTO kv_settings VALUES ('star_snapshot_dir', ?, '2026-12-23')",
        (json.dumps({"path": str(custom_dir)}),),
    )
    conn.commit()
    conn.close()

    assert default_snapshot_dir(db_path) == custom_dir

    # Full 1080p frame with a shiny marker near (820, 460)
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frame[440:480, 800:840] = (255, 200, 180)
    frame[0, 0] = (1, 2, 3)
    frame[-1, -1] = (111, 112, 113)

    payload = prepare_star_payload(
        {"score": 0.93, "x": 820, "y": 460, "reason": "matched"},
        pose=("fls", 4256.0, 5766.0),
        route_id="fls_auto_0",
        route_name="弗利斯自动探索·第1段",
        db_path=db_path,
        frame=frame,
    )
    ev_path = payload.get("evidencePath")
    assert ev_path and custom_dir in (tmp_path / ev_path).parents
    with Image.open(ev_path) as im:
        assert im.size == (1920, 1080)
        assert im.getpixel((0, 0)) == (3, 2, 1)
        assert im.getpixel((1919, 1079)) == (113, 112, 111)
        assert im.getpixel((848, 460)) == (255, 224, 138)
    with Image.open(Path(ev_path).with_suffix(".thumb.png")) as preview:
        assert preview.size == (512, 288)

    conn = sqlite3.connect(str(db_path))
    row = conn.execute("SELECT evidence_path FROM star_map_markers").fetchone()
    snap = conn.execute("SELECT file_path, marker_count FROM star_calendar_snapshots").fetchone()
    conn.close()
    assert row is not None and row[0] == ev_path
    assert snap is not None and snap[0] == ev_path and snap[1] == 1


def test_load_hzr_presets_and_split_nodes():
    for region in ("fls", "xysg"):
        for seg in (0, 1, 2):
            pts, label = load_hzr_preset(region, seg)
            assert len(pts) >= 5 and label
            nodes = split_polyline_into_nodes(region, pts, max_step_world=45.0)
            assert len(nodes) >= len(pts)


def test_auto_segment_explorer_zero_pitch_and_clean_record(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    tf = map_transform("fls")
    p0 = tf.world_to_canvas(0.0, 0.0)
    p1 = tf.world_to_canvas(20.0, 0.0)
    p2 = tf.world_to_canvas(40.0, 0.0)

    now = [100.0]
    pos_w = [0.0, 0.0]
    seq = [0]
    moves: list[tuple[int, int]] = []
    keys_down: set[str] = set()

    class _Hub:
        last_seq = 0
        def wait_next(self, last, timeout=0.05):
            now[0] += 0.2
            if "W" in keys_down:
                pos_w[0] += 4.5
            seq[0] += 1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=np.zeros((270, 480, 3), dtype=np.uint8))

    class _Loc:
        def locate(self, image, ts=0.0):
            cx, cy = tf.world_to_canvas(pos_w[0], pos_w[1])
            return SimpleNamespace(x=cx, y=cy, heading=0.0, region="fls", confidence=0.95)

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: keys_down.clear())
        def key_down(self, k): keys_down.add(k)
        def key_up(self, k): keys_down.discard(k)
        def move_rel(self, dx, dy): moves.append((dx, dy))

    hub, loc, backend = _Hub(), _Loc(), _Backend()
    rec = RouteRecorder(hub, loc, route_id="auto_fls", region="fls", use_thread=False, clock=lambda: now[0])
    explorer = AutoSegmentExplorer(
        region="fls", hub=hub, locator=loc, backend=backend, recorder=rec,
        clock=lambda: now[0], sleep=lambda _s: None,
    )
    res = explorer.explore_nodes([p0, p1, p2])
    assert res.ok is True
    assert res.nodes_reached == 2
    assert res.segment is not None and len(res.segment["waypoints"]) >= 2
    # Strictly zero vertical camera pitch!
    assert all(dy == 0 for _dx, dy in moves)


def test_split_route_by_beacons_breaks_fls_seg0_into_short_micro_segments():
    beacons = load_beacons_with_ids().get("fls", [])
    pts, _ = load_hzr_preset("fls", 0)
    parts = split_route_by_beacons("fls", pts, beacons)
    # 31-corner FLS segment 0 passes multiple beacons -> must split into >= 3 short micro-segments!
    assert len(parts) >= 3
    assert all(bid and len(sub) >= 2 for bid, _name, sub in parts)


def test_f8_copilot_takeover_records_human_path_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    tf = map_transform("fls")
    p0 = tf.world_to_canvas(0.0, 0.0)
    p1 = tf.world_to_canvas(20.0, 0.0)
    p2 = tf.world_to_canvas(40.0, 0.0)
    p3 = tf.world_to_canvas(60.0, 0.0)

    now = [100.0]
    pos_w = [0.0, 0.0]
    seq = [0]
    keys_down: set[str] = set()
    f8_state = [False]
    human_space = [False]
    events: list[tuple[str, dict]] = []

    class _Hub:
        last_seq = 0
        def wait_next(self, last, timeout=0.05):
            now[0] += 0.25
            seq[0] += 1
            # Tick 2: press F8 to take over; ticks 3-5: human flies manually past p1 with SPACE held; tick 6: press F8 to hand back!
            f8_state[0] = seq[0] in (2, 6)
            if 2 <= seq[0] <= 5:
                pos_w[0] += 8.0
                human_space[0] = seq[0] in (3, 4)
            else:
                human_space[0] = False
                if "W" in keys_down:
                    pos_w[0] += 6.0
            return SimpleNamespace(seq=seq[0], ts=now[0], image=np.zeros((270, 480, 3), dtype=np.uint8))

    class _Loc:
        def locate(self, image, ts=0.0):
            cx, cy = tf.world_to_canvas(pos_w[0], pos_w[1])
            return SimpleNamespace(x=cx, y=cy, heading=0.0, region="fls", confidence=0.95)

    class _Backend:
        keyguard = SimpleNamespace(release_all=lambda: keys_down.clear())
        def key_down(self, k): keys_down.add(k)
        def key_up(self, k): keys_down.discard(k)
        def move_rel(self, dx, dy): pass

    hub, loc, backend = _Hub(), _Loc(), _Backend()
    rec = RouteRecorder(hub, loc, route_id="copilot_fls", region="fls", use_thread=False, clock=lambda: now[0])
    explorer = AutoSegmentExplorer(
        region="fls", hub=hub, locator=loc, backend=backend, recorder=rec,
        clock=lambda: now[0], sleep=lambda _s: None,
        is_takeover_pressed=lambda: f8_state[0],
        poll_human_lift=lambda: (human_space[0], False),
        on_event=lambda ev, d: events.append((ev, d)),
    )
    res = explorer.explore_nodes([p0, p1, p2, p3])
    assert res.ok is True
    assert any(ev == "copilot_takeover" and d.get("active") is True for ev, d in events)
    assert any(ev == "copilot_takeover" and d.get("active") is False for ev, d in events)
    # Human SPACE obstacle-clearing climb must be recorded into the same continuous segment!
    assert res.segment is not None
    assert any(a["kind"] == "climb" for a in res.segment["altitudeEvents"])


def test_shiny_dedup_prevents_same_kibo_61m_88m_duplicate_but_allows_dual_onscreen(tmp_path):
    db_path = tmp_path / "aptools.db"
    custom_dir = tmp_path / "snaps"
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

    # 1) First sighting at (5006, 6138) -> saved!
    p1 = prepare_star_payload(
        {"score": 0.93, "x": 1257, "y": 1080, "reason": "immediate", "screenCount": 1},
        pose=("xysg", 5006.0, 6138.0), route_id="hzr_xysg_full3", route_name="新芽山谷",
        db_path=db_path, frame=frame, snapshot_dir=custom_dir, detected_at="2026-12-23T15:31:51.000Z",
    )
    assert not p1.get("duplicate") and p1.get("evidencePath")

    # 2) 15s later, same single shiny still visible while flying past at (4908, 5558) -> MUST BE DEDUPED!
    p2 = prepare_star_payload(
        {"score": 0.92, "x": 1639, "y": 1145, "reason": "two_frame", "screenCount": 1},
        pose=("xysg", 4908.0, 5558.0), route_id="hzr_xysg_full3", route_name="新芽山谷",
        db_path=db_path, frame=frame, snapshot_dir=custom_dir, detected_at="2026-12-23T15:32:06.000Z",
    )
    assert p2.get("duplicate") is True
    assert not p2.get("evidencePath")

    # 3) Simultaneous 2nd shiny on the same screen (slot 2 -> "shiny:2:", screenCount=2) -> MUST BE SAVED!
    p3 = prepare_star_payload(
        {"score": 0.91, "x": 600, "y": 500, "reason": "immediate", "screenCount": 2},
        pose=("xysg", 5006.0, 6138.0), route_id="shiny:2:hzr_xysg_full3", route_name="新芽山谷",
        db_path=db_path, frame=frame, snapshot_dir=custom_dir, detected_at="2026-12-23T15:31:52.000Z",
    )
    assert not p3.get("duplicate") and p3.get("evidencePath")

    pngs = list(custom_dir.rglob("*_evidence.png"))
    assert len(pngs) == 2  # Only p1 and p3, NEVER duplicate p2!


def test_shiny_same_day_cross_task_dedup_covers_chest_and_sweep_opposite_sides(tmp_path):
    """Regression for 2026-12-29:
    1) chest_fls_123 spots shiny at (3416.1, 4695.6) 130m ahead at 05:07;
    2) hzr_fls sweep spots the SAME shiny from the opposite side at (3607.4, 4167.8) 129m away (561.4u apart) at 09:30.
    Must deduplicate into ONE marker!
    """
    db_path = tmp_path / "aptools.db"
    custom_dir = tmp_path / "snaps"
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

    p1 = prepare_star_payload(
        {"score": 0.9424, "x": 1768, "y": 648, "reason": "immediate", "screenCount": 1},
        pose=("fls", 3416.1, 4695.6), route_id="chest_fls_123", route_name="每日随机宝箱 · 弗利斯城邦（51点）",
        db_path=db_path, frame=frame, snapshot_dir=custom_dir, detected_at="2026-12-28T21:07:55.611Z",
    )
    assert not p1.get("duplicate")

    p2 = prepare_star_payload(
        {"score": 0.9103, "x": 466, "y": 812, "reason": "immediate", "screenCount": 1},
        pose=("fls", 3607.4, 4167.8), route_id="hzr_fls_part1,hzr_fls_part2,hzr_fls_part3", route_name="弗利斯 · 全部 3 条子路线",
        db_path=db_path, frame=frame, snapshot_dir=custom_dir, detected_at="2026-12-29T01:30:49.707Z",
    )
    assert p2.get("duplicate") is True
    assert not p2.get("evidencePath")
    assert len(list(custom_dir.rglob("*_evidence.png"))) == 1


def test_egg_dedup_prevents_single_egg_flyby_spam_but_allows_dual_onscreen(tmp_path):
    import sqlite3
    db_path = tmp_path / "aptools.db"

    # 0) Empty ground far from any known fixed nest -> strictly dropped!
    empty = prepare_star_payload(
        {"kind": "egg", "score": 0.93, "screenCount": 1},
        pose=("fls", 2000.0, 4000.0), route_id="egg:hzr_fls_full3", route_name="弗利斯",
        db_path=db_path, detected_at="2026-12-24T14:18:55.000Z",
    )
    assert empty.get("duplicate") is True and empty.get("dropped") is True

    # 1) Fly past ONE real fixed egg nest 150209 (3233.4, 2208.1) over 12s:
    #    ONLY the first must be saved (snapped to exact nest coords); remaining must be duplicate=True!
    first = prepare_star_payload(
        {"kind": "egg", "score": 0.93, "screenCount": 1},
        pose=("fls", 3150.0, 2208.0), route_id="egg:hzr_fls_full3", route_name="弗利斯",
        db_path=db_path, detected_at="2026-12-24T14:19:00.000Z",
    )
    assert not first.get("duplicate")
    assert first["routeId"] == "egg:nest:150209"

    for dt_s, px in [(4, 3220.0), (8, 3290.0), (12, 3360.0)]:
        dup = prepare_star_payload(
            {"kind": "egg", "score": 0.92, "screenCount": 1},
            pose=("fls", px, 2208.0), route_id="egg:hzr_fls_full3", route_name="弗利斯",
            db_path=db_path, detected_at=f"2026-12-24T14:19:{dt_s:02d}.000Z",
        )
        assert dup.get("duplicate") is True

    # 2) Two eggs genuinely visible simultaneously near adjacent pair 1301247 & video_114: BOTH saved once!
    reserved = set()
    p1 = prepare_star_payload(
        {"kind": "egg", "score": 0.93, "screenCount": 2},
        pose=("fls", 3200.0, 6440.0), route_id="egg:hzr_fls_full3", route_name="弗利斯",
        db_path=db_path, detected_at="2026-12-24T14:19:25.000Z", egg_reserved=reserved,
    )
    p2 = prepare_star_payload(
        {"kind": "egg", "score": 0.91, "screenCount": 2},
        pose=("fls", 3200.0, 6440.0), route_id="egg:2:hzr_fls_full3", route_name="弗利斯",
        db_path=db_path, detected_at="2026-12-24T14:19:25.000Z", egg_reserved=reserved,
    )
    assert not p1.get("duplicate") and not p2.get("duplicate")
    assert {p1["routeId"], p2["routeId"]} == {"egg:nest:1301247", "egg:nest:video_114"}

    # 3) Revisit the same dual nest 5 minutes later -> both locked & deduped!
    revisit_res = set()
    r1 = prepare_star_payload(
        {"kind": "egg", "score": 0.94, "screenCount": 2},
        pose=("fls", 3210.0, 6450.0), route_id="egg:hzr_fls_full3", route_name="弗利斯",
        db_path=db_path, detected_at="2026-12-24T14:25:00.000Z", egg_reserved=revisit_res,
    )
    r2 = prepare_star_payload(
        {"kind": "egg", "score": 0.92, "screenCount": 2},
        pose=("fls", 3210.0, 6450.0), route_id="egg:2:hzr_fls_full3", route_name="弗利斯",
        db_path=db_path, detected_at="2026-12-24T14:25:00.000Z", egg_reserved=revisit_res,
    )
    assert r1.get("duplicate") is True and r2.get("duplicate") is True

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT route_id, x FROM star_map_markers ORDER BY id").fetchall()
    finally:
        conn.close()
    assert len(rows) == 3




