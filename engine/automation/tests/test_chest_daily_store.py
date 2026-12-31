"""Tests for daily random chest progress persistence and auto-skip on restart."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from engine.automation.core.chest_daily_store import (
    clear_chest_daily_progress,
    filter_unvisited_chest_route,
    get_visited_chest_ordinals,
    record_chest_point_done,
)
from engine.automation.core.navigator import Route
from engine.automation.tasks.auto_route import AutoRouteTask


def _sample_chest_route() -> Route:
    return Route.from_dict({
        "id": "chest_xysg_122",
        "name": "每日随机宝箱 · 新芽山谷（测试4点）",
        "region": "xysg",
        "type": "route",
        "loop": False,
        "startTeleportId": "tp_xysg_01",
        "segments": [
            # Beacon 1 -> Chest #1
            {"index": 0, "mode": "fly", "action": "move", "teleportId": "tp_xysg_01",
             "waypoints": [{"x": 3000.0, "y": 3000.0}, {"x": 3100.0, "y": 3000.0}], "altitudeEvents": []},
            {"index": 1, "mode": "walk", "action": "collect",
             "waypoints": [{"x": 3100.0, "y": 3000.0}, {"x": 3100.0, "y": 3000.0}], "altitudeEvents": []},
            # Beacon 2 -> Chest #2 (has teleportId) and Chest #3 (inherits tp_xysg_07!)
            {"index": 2, "mode": "fly", "action": "move", "teleportId": "tp_xysg_07",
             "waypoints": [{"x": 4000.0, "y": 4000.0}, {"x": 4100.0, "y": 4000.0}], "altitudeEvents": []},
            {"index": 3, "mode": "walk", "action": "collect",
             "waypoints": [{"x": 4100.0, "y": 4000.0}, {"x": 4100.0, "y": 4000.0}], "altitudeEvents": []},
            {"index": 4, "mode": "fly", "action": "move",
             "waypoints": [{"x": 4100.0, "y": 4000.0}, {"x": 4250.0, "y": 4100.0}], "altitudeEvents": []},
            {"index": 5, "mode": "walk", "action": "collect",
             "waypoints": [{"x": 4250.0, "y": 4100.0}, {"x": 4250.0, "y": 4100.0}], "altitudeEvents": []},
            # Beacon 3 -> Chest #4
            {"index": 6, "mode": "fly", "action": "move", "teleportId": "tp_xysg_09",
             "waypoints": [{"x": 5000.0, "y": 5000.0}, {"x": 5100.0, "y": 5000.0}], "altitudeEvents": []},
            {"index": 7, "mode": "walk", "action": "collect",
             "waypoints": [{"x": 5100.0, "y": 5000.0}, {"x": 5100.0, "y": 5000.0}], "altitudeEvents": []},
        ],
    })


def test_filter_skips_completed_chests_and_inherits_beacon_teleport():
    route = _sample_chest_route()
    # Suppose Chest #1 and Chest #2 were already completed today -> must skip straight to Chest #3
    # AND inherit `tp_xysg_07` onto Chest #3's first segment!
    filtered, seg_to_ord, stats = filter_unvisited_chest_route(route, {1: "opened", 2: "empty"})
    assert filtered is not None
    assert stats == {"total": 4, "skipped": 2, "remaining": 2}
    segs = filtered.ordered_segments()
    assert len(segs) == 4  # [fly->#3, collect #3, fly->#4, collect #4]
    assert filtered.start_teleport_id == "tp_xysg_07"
    assert segs[0].teleport_id == "tp_xysg_07"
    assert segs[1].action == "collect" and seg_to_ord[segs[1].index] == 3
    assert segs[2].teleport_id == "tp_xysg_09"
    assert segs[3].action == "collect" and seg_to_ord[segs[3].index] == 4


def test_daily_store_persists_per_game_day_and_auto_resets_next_day(tmp_path):
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps({"routes": []}), encoding="utf-8")

    r1 = record_chest_point_done(routes_file, "chest_xysg_122", 1, outcome="opened", total_points=4, day="2026-12-31")
    r2 = record_chest_point_done(routes_file, "chest_xysg_122", 2, outcome="empty", total_points=4, day="2026-12-31")
    assert r1 is not None and r1["openedCount"] == 1
    assert r2 is not None and r2["visitedCount"] == 2 and r2["emptyCount"] == 1

    # Same game day reads both visited ordinals
    assert get_visited_chest_ordinals(routes_file, "chest_xysg_122", day="2026-12-31") == {1: "opened", 2: "empty"}
    # Next game day (after 04:00 BJT reset) starts completely fresh!
    assert get_visited_chest_ordinals(routes_file, "chest_xysg_122", day="2027-01-01") == {}

    assert clear_chest_daily_progress(routes_file, "chest_xysg_122", day="2026-12-31") is True
    assert get_visited_chest_ordinals(routes_file, "chest_xysg_122", day="2026-12-31") == {}


def test_auto_route_task_skips_completed_chests_and_short_circuits_when_all_done(tmp_path):
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps({"routes": []}), encoding="utf-8")
    route = _sample_chest_route()

    # Mark chests #1 and #2 done today
    record_chest_point_done(routes_file, route.id, 1, outcome="opened", total_points=4)
    record_chest_point_done(routes_file, route.id, 2, outcome="empty", total_points=4)

    events = []
    task = AutoRouteTask(
        hub=NS(latest=lambda: None),
        locator=NS(locate=lambda im: None),
        backend=NS(emergency_stop=lambda: None, keyguard=NS(release_all=lambda: None)),
        route=route,
        routes_path=str(routes_file),
        on_event=lambda ev, fields: events.append((ev, fields)),
        auto_optimize=False,
    )
    assert task._chest_skipped_today == 2
    assert task._chest_all_done_today is False
    # Filtered route starts directly at Chest #3 (original ordinal 3) using tp_xysg_07
    assert task.route.start_teleport_id == "tp_xysg_07"
    collect_segs = [s for s in task.route.ordered_segments() if s.action == "collect"]
    assert len(collect_segs) == 2
    assert task._chest_seg_to_ordinal[collect_segs[0].index] == 3
    assert task._chest_seg_to_ordinal[collect_segs[1].index] == 4

    # Completing those 2 remaining segments records ordinals 3 & 4
    task.record_chest_segment_done(collect_segs[0].index, outcome="opened")
    task.record_chest_segment_done(collect_segs[1].index, outcome="empty")
    assert set(get_visited_chest_ordinals(routes_file, route.id).keys()) == {1, 2, 3, 4}

    # Clicking "立即启动" again when all 4/4 are done today -> finishes immediately in 0 ticks!
    events2 = []
    task2 = AutoRouteTask(
        hub=NS(latest=lambda: None),
        locator=NS(locate=lambda im: None),
        backend=NS(emergency_stop=lambda: None, keyguard=NS(release_all=lambda: None)),
        route=route,
        routes_path=str(routes_file),
        on_event=lambda ev, fields: events2.append((ev, fields)),
        auto_optimize=False,
    )
    assert task2._chest_all_done_today is True
    res = task2.run(max_rounds=1)
    assert res.status == "finished"
    assert res.ticks == 0
    assert any(ev == "chest_daily_skip_all" for ev, _ in events2)
