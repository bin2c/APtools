from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import sqlite3

from PIL import Image

from engine.automation.core.star_markers import (
    StarRunSession,
    game_day_for,
    persist_star_marker,
    prepare_star_payload,
)
from engine.automation.core.star_snapshot import create_star_snapshot, save_run_snapshot


def _marker(x: float, y: float, when: str = "2026-12-18T12:00:00+08:00") -> dict:
    return {
        "region": "xysg", "mapX": x, "mapY": y, "score": 0.97,
        "routeId": "xysg_scan_01", "routeName": "新芽山谷扫图",
        "detectedAt": when, "gameDay": "2026-12-18",
    }


def test_snapshot_uses_real_base_map_and_writes_dated_png(tmp_path):
    now = datetime(2026, 12, 18, 12, 34, 56, tzinfo=timezone(timedelta(hours=8)))
    markers = [_marker(1200, 2400), _marker(4200, 3100), _marker(7000, 6500)]
    metadata = create_star_snapshot(
        "xysg", markers, track=[(1000, 2000), (3000, 3000), (6000, 5000)],
        game_day="2026-12-18", route_name="新芽山谷扫图", output_dir=tmp_path, now=now,
    )
    output = Path(metadata["filePath"])
    assert output.is_file()
    assert output.parent == tmp_path
    assert output.name.startswith("2026-12-18_xysg_") and output.suffix == ".png"
    assert output.stat().st_size > 10_000
    with Image.open(output) as image:
        assert image.size == (2048, 2048)
        assert image.mode == "RGB"
        # The real map is composited underneath, not a flat blank canvas.
        assert len(image.resize((64, 64)).getcolors(maxcolors=4096) or []) > 50
    assert metadata["markerCount"] == 3
    assert metadata["gameDay"] == "2026-12-18"


def test_snapshot_zero_markers_and_missing_map_fallback_do_not_crash(tmp_path, monkeypatch):
    import engine.automation.core.star_snapshot as snapshot_mod

    monkeypatch.setattr(snapshot_mod, "_load_base_map", lambda region, size: Image.new("RGB", (size, size), (20, 26, 40)))
    metadata = create_star_snapshot(
        "fls", [], game_day="2026-12-18", output_dir=tmp_path,
        now=datetime(2026, 12, 18, 12, 0, tzinfo=timezone(timedelta(hours=8))),
    )
    output = Path(metadata["filePath"])
    assert metadata["markerCount"] == 0
    assert output.is_file() and output.stat().st_size > 0
    with Image.open(output) as image:
        assert image.size == (2048, 2048)


def test_snapshot_empty_markers_on_real_map_and_multiple_markers(tmp_path):
    zero = create_star_snapshot("fls", [], game_day="2026-12-18", output_dir=tmp_path)
    assert Path(zero["filePath"]).is_file() and Path(zero["filePath"]).stat().st_size > 5_000
    many = [_marker(x, (x * 37) % 8192) for x in range(200, 8000, 400)]
    out = create_star_snapshot("xysg", many, game_day="2026-12-18", output_dir=tmp_path)
    assert out["markerCount"] == len(many)
    assert Path(out["filePath"]).is_file()


def test_game_day_resets_at_0400_bjt():
    assert game_day_for("2026-12-18T19:30:00Z") == "2026-12-18"  # 03:30 BJT next date
    assert game_day_for("2026-12-18T20:30:00Z") == "2026-12-19"  # 04:30 BJT


def test_marker_payload_persists_and_dedups_nearby_points(tmp_path):
    db_path = tmp_path / "aptools.db"
    base = {"score": 0.95, "x": 100.0, "y": 80.0}
    first = prepare_star_payload(
        base, pose=("xysg", 1234.5, 2345.5), route_id="r1", route_name="测试路线",
        db_path=db_path, detected_at="2026-12-18T19:30:00Z",
    )
    assert first["mapX"] == 1234.5 and first["mapY"] == 2345.5
    assert first["region"] == "xysg" and first["routeId"] == "r1"
    assert first["detectedAt"] == "2026-12-18T19:30:00.000Z"
    assert first["gameDay"] == "2026-12-18"
    assert first["x"] == 100.0 and first["y"] == 80.0  # detection screen coords are preserved
    duplicate = {**first, "mapX": 1300.0, "mapY": 2400.0, "detectedAt": "2026-12-18T19:30:30.000Z"}
    assert persist_star_marker(db_path, duplicate) is False
    far = {**first, "mapX": 1800.0, "mapY": 2400.0, "detectedAt": "2026-12-18T19:30:45.000Z"}
    assert persist_star_marker(db_path, far) is True
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT game_day, region, x, y, route_id, route_name FROM star_map_markers").fetchall()
    assert len(rows) == 2
    assert rows[0][0] == "2026-12-18" and rows[0][1] == "xysg"


def test_run_session_dedups_and_save_run_snapshot(tmp_path):
    session = StarRunSession()
    base = _marker(1000, 1000)
    assert session.record(base) is True
    assert session.record({**base, "mapX": 1050, "mapY": 1020}) is False
    assert session.record({**base, "mapX": 1400, "mapY": 1000}) is True
    assert len(session.markers) == 2
    out = save_run_snapshot(session, auto_save=False, finished=True, output_dir=tmp_path, region="xysg")
    assert out is not None and out["markerCount"] == 2 and Path(out["filePath"]).is_file()

    empty = StarRunSession()
    assert save_run_snapshot(empty, auto_save=False, finished=True, output_dir=tmp_path, region="xysg") is None
    auto = save_run_snapshot(empty, auto_save=True, finished=True, output_dir=tmp_path, region="xysg")
    assert auto is not None and auto["markerCount"] == 0 and Path(auto["filePath"]).is_file()
    assert save_run_snapshot(session, auto_save=True, finished=False, output_dir=tmp_path) is not None


def test_runner_star_hooks_attach_position_and_persist(tmp_path):
    from engine.automation.core.interrupts import InterruptManager
    from engine.automation.runner import _mount_star_hook, _star_hook

    now = [10.0]
    db_path = tmp_path / "aptools.db"
    detection = SimpleNamespace(triggered=True, score=0.93, full_x=12.0, full_y=34.0,
                                latency_ms=5.0, reason="immediate")
    star = SimpleNamespace(scan=lambda *args, **kwargs: detection)
    frame = SimpleNamespace(seq=7, ts=now[0], source="wgc", image=b"frame")
    hub = SimpleNamespace(latest=lambda: frame)
    locator = SimpleNamespace(last_fix=lambda: SimpleNamespace(region="xysg", x=2048.0, y=3072.0))
    ref = {"id": "r-hook", "name": "钩子测试", "region": "xysg"}

    from engine.automation.core.star_markers import StarRunSession, settle_route
    import sqlite3
    run = StarRunSession()
    quiet = InterruptManager(clock=lambda: now[0])
    for factory, args in [(_star_hook, (hub,)), (_mount_star_hook, ())]:
        hook = factory(*args, star, quiet, lambda: now[0], run.record,
                       locator=locator, route_ref={**ref, "silent": True})
        hook(frame if not args else SimpleNamespace(pose=None))
    assert quiet.triggering_now() is None and len(run.markers) == 1
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE star_detections(uid,region,pos_x,pos_y,confidence,game_day,detected_at)")
        assert settle_route(db_path, "s", run.markers) == 1
        assert settle_route(db_path, "s", run.markers) == 0
        assert conn.execute("SELECT count(*) FROM star_detections").fetchone()[0] == 1

    captured: list[dict] = []
    interrupts = InterruptManager(clock=lambda: now[0])
    hook = _star_hook(hub, star, interrupts, lambda: now[0], captured.append,
                      locator=locator, route_ref=ref, db_path=db_path)
    hook(SimpleNamespace(pose=None))
    request = interrupts.triggering_now()
    assert request is not None
    payload = request.payload
    assert payload["region"] == "xysg" and payload["mapX"] == 2048.0 and payload["mapY"] == 3072.0
    assert payload["routeId"] == "r-hook" and payload["routeName"] == "钩子测试"
    assert payload["detectedAt"] and payload["x"] == 12.0 and captured == [payload]

    interrupts2 = InterruptManager(clock=lambda: now[0])
    mount_captured: list[dict] = []
    mount_hook = _mount_star_hook(star, interrupts2, lambda: now[0], mount_captured.append,
                                  locator=locator, route_ref=ref, db_path=db_path)
    mount_hook(SimpleNamespace(seq=8, ts=now[0], source="wgc", image=b"frame2"))
    assert interrupts2.triggering_now() is not None
    assert mount_captured[0]["mapX"] == 2048.0
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT region, x, y, route_id FROM star_map_markers").fetchall()
    assert len(rows) == 1 and rows[0] == ("xysg", 2048.0, 3072.0, "r-hook")


def test_egg_and_star_deduplicate_independently_across_reset(tmp_path):
    db = tmp_path / "markers.db"
    for stamp in ("2026-12-19T03:59:59+08:00", "2026-12-19T04:00:00+08:00"):
        for prefix in ("", "egg:", "egg:2:"):
            marker = _marker(420, 860, stamp)
            marker.update(routeId=prefix + marker["routeId"], gameDay=game_day_for(stamp))
            assert persist_star_marker(db, marker, uid="test")
            assert not persist_star_marker(db, marker, uid="test")


def test_egg_confirmation_at_multiple_resolutions():
    import cv2
    import numpy as np
    from engine.automation.perception.egg_marker import EggMarker

    for height in (720, 1080, 1440):
        detector = EggMarker()
        frame = np.full((height, height * 16 // 9, 3), 110, dtype=np.uint8)
        assert detector.scan(frame, 0) is None
        icon, mask = detector.templates[1]
        alpha = mask[..., None] / 255
        patch = (icon * alpha + 110 * (1 - alpha)).astype(np.uint8)
        patch = cv2.resize(patch, None, fx=height / 720, fy=height / 720)
        frame[100:100 + patch.shape[0], 100:100 + patch.shape[1]] = patch
        first = detector.scan(frame, 1)
        second = detector.scan(frame, 1.5)
        assert max((score for score in (first, second) if score is not None)) > 0.82

        # A second egg can appear within the reporting cooldown of the first.
        frame[100:100 + patch.shape[0], 180:180 + patch.shape[1]] = patch
        counts = [len(detector.scan_all(frame, t)) for t in (2, 2.3)]
        assert max(counts) == 2


def test_egg_waits_briefly_for_position_and_persists_each_icon(tmp_path):
    from engine.automation.runner import _star_hook

    now = [10.0]
    frame = SimpleNamespace(seq=1, ts=10.0, source="wgc", image=b"frame")
    db_path = tmp_path / "aptools.db"
    captures = []
    hook = _star_hook(SimpleNamespace(latest=lambda: frame), None, None, lambda: now[0],
                      captures.append, route_ref={"id": "test", "region": "fls"},
                      db_path=db_path, egg=SimpleNamespace(scan_all=lambda *_: [.94, .93]))
    hook(SimpleNamespace(pose=None))
    assert captures == []
    now[0] = 10.5
    # Position beside adjacent real fls nests 1301247 (3224, 6447.6) & video_114 (3175, 6429.0)
    hook(SimpleNamespace(pose=SimpleNamespace(x=3200., y=6440.)))
    assert {m["routeId"] for m in captures} == {"egg:nest:1301247", "egg:nest:video_114"}
    assert captures[0]["detectedAt"] == captures[1]["detectedAt"]
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT count(*) FROM star_map_markers").fetchone() == (2,)


def test_append_map_coverage_stroke_records_auto_route_trail(tmp_path):
    import json
    from engine.automation.core.star_markers import append_map_coverage_stroke

    db_path = tmp_path / "aptools.db"
    # First point is recorded
    assert append_map_coverage_stroke(db_path, "fls", 2000.0, 3000.0, when="2026-12-25T05:00:00+08:00") is True
    # Too close (<45 canvas units) is skipped
    assert append_map_coverage_stroke(db_path, "fls", 2015.0, 3010.0, when="2026-12-25T05:00:03+08:00") is False
    # Moved >45 canvas units -> appended
    assert append_map_coverage_stroke(db_path, "fls", 2080.0, 3040.0, when="2026-12-25T05:00:06+08:00") is True
    with sqlite3.connect(db_path) as conn:
        day, radius, raw = conn.execute("SELECT game_day, mount_radius, strokes_json FROM map_coverage WHERE region='fls'").fetchone()
    strokes = json.loads(raw)
    assert day == "2026-12-25" and radius == 55.0
    assert len(strokes) == 2 and strokes[0]["radiusM"] == 55.0 and strokes[1]["x"] == 2080.0
