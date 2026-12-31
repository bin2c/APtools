"""Architecture contract tests ensuring any future Boss, Region, or Shiny Route
automatically inherits the full unified automation framework with ZERO Python edits."""

from __future__ import annotations

import json
from types import SimpleNamespace

from engine.automation.core.anchor_catalog import AnchorCatalog
from engine.automation.core.boss_engagement import BossTargetCatalog
from engine.automation.core.navigator import Navigator, Route, RouteSegment, Waypoint
from engine.automation.core.route_policy import is_chest_route, is_goal_node_leg, is_shiny_route
from engine.automation.core import teleport_track
from engine.automation.tasks.auto_shiny import AutoShinyTask
from engine.automation.tasks.route_safety import RouteSafetyController
from engine.automation.tests.helpers import FakeBackend, FakeLocator, Fix, StubHub


def test_adding_new_field_boss_preset_automatically_inherits_full_framework(tmp_path):
    """Adding 1 JSON file + 1 index entry for a brand-new Boss requires ZERO Python changes:
    it automatically gets target resolution, aliases, known_names, and big-map avatar coords
    for pre-teleport daily challenge count (X/5) checking."""
    preset_dir = tmp_path / "boss_presets"
    preset_dir.mkdir()
    (preset_dir / "index.json").write_text(
        json.dumps({"星霜巨熊": "ap999_0001"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (preset_dir / "ap999_0001.json").write_text(
        json.dumps({
            "name": "星霜巨熊",
            "aliases": ["冰熊"],
            "region": "xysg",
            "anchor": {"id": "1000001", "name": "狼嚎平原·星脉节点", "x": 3166.32, "y": 6275.93},
            "points": [[3194.81, 6311.21], [3300.0, 6100.0], [3420.5, 5980.2]],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    tp_file = tmp_path / "teleports.json"
    tp_file.write_text(json.dumps({"regions": {"xysg": []}}, ensure_ascii=False), encoding="utf-8")

    ac = AnchorCatalog(teleports_path=tp_file, preset_dir=preset_dir)
    bc = BossTargetCatalog(preset_dir=preset_dir, anchor_catalog=ac)

    # 1. Resolves by primary name AND preset alias
    target = bc.resolve("星霜巨熊")
    assert target.calibration == "calibrated"
    assert target.region == "xysg"
    assert target.preset_key == "ap999_0001"
    assert bc.resolve("冰熊").name == "星霜巨熊"
    assert "星霜巨熊" in bc.all_known_names()
    assert "冰熊" in bc.all_known_names()

    # 2. Big-map avatar anchor auto-registered from points[-1] (for pre-teleport X/5 check!)
    ctrl = SimpleNamespace(catalog=ac)
    avatar = teleport_track._find_boss_anchor(ctrl, "xysg", "星霜巨熊")
    assert avatar is not None
    assert avatar.name == "星霜巨熊"
    assert avatar.local_id == "boss_card:星霜巨熊"
    assert avatar.icon_xy is not None


def test_adding_new_region_and_mythical_boss_in_teleports_json_needs_zero_python_edits(tmp_path):
    """Adding a brand-new map region + direct-teleport Mythical Boss in teleports.json
    automatically works with AnchorCatalog, BossTargetCatalog, and pre-teleport daily probing."""
    preset_dir = tmp_path / "boss_presets"
    preset_dir.mkdir()
    (preset_dir / "index.json").write_text("{}", encoding="utf-8")
    tp_file = tmp_path / "teleports.json"
    tp_file.write_text(
        json.dumps({
            "regions": {
                "star_sea": [
                    {
                        "id": "1099001",
                        "name": "幻域兽·星穹龙",
                        "aliases": ["星穹龙"],
                        "category": "mythical_boss",
                        "x": 4100.0,
                        "y": 2900.0,
                        "spawnX": 4080.0,
                        "spawnY": 2960.0,
                    }
                ]
            }
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    ac = AnchorCatalog(teleports_path=tp_file, preset_dir=preset_dir)
    bc = BossTargetCatalog(preset_dir=preset_dir, anchor_catalog=ac)

    assert "star_sea" in ac.by_region
    t1 = bc.resolve("星穹龙")
    t2 = bc.resolve("幻域兽·星穹龙")
    assert t1.calibration == "calibrated"
    assert t1.region == "star_sea"
    assert t1.anchor_id == "1099001"
    assert t2.anchor_id == "1099001"
    assert "星穹龙" in bc.all_known_names()

    ctrl = SimpleNamespace(catalog=ac)
    avatar = teleport_track._find_boss_anchor(ctrl, "star_sea", "星穹龙")
    assert avatar is not None
    assert avatar.local_id == "1099001"


def test_any_new_custom_shiny_route_inherits_goal_mode_spiral_and_escape_memory(clock, tmp_path):
    """Any newly recorded shiny route (arbitrary custom ID) automatically gets goal-node mode,
    two-sided detour, spiral climb escape, and self-iterating EscapeMemory."""
    seg = RouteSegment(
        index=0, mode="walk", action="scan_and_fight",
        waypoints=[Waypoint(1000.0, 1000.0), Waypoint(1080.0, 1000.0)],
    )
    route = Route("user_new_region_mob_01", "新图新怪刷闪", "new_region", list(seg.waypoints),
                  loop=True, type="shiny", segments=[seg], is_v2=True)

    assert is_shiny_route(route) is True
    assert is_goal_node_leg(route, "walk") is True
    assert is_chest_route(route) is False

    task = AutoShinyTask(
        hub=StubHub(clock),
        locator=FakeLocator(lambda _c, _ts: Fix(1000.0, 1000.0, 0.0)),
        backend=FakeBackend(),
        route=route,
        clock=clock,
        sleep=clock.sleep,
        mode="clear",
        control_v2=True,
        escape_memory_path=str(tmp_path / "escape_memory.json"),
    )
    assert task.escape_memory.enabled is True
    assert task.navigator.escape_memory is task.escape_memory
    ctx = SimpleNamespace(pose=object())
    assert task.safety._walk_site(ctx) == (0, 0, 0)


def test_all_builtin_bosses_resolve_through_unified_framework():
    bc = BossTargetCatalog()
    ac = AnchorCatalog()
    targets = bc.all_targets()
    assert len(targets) >= 27
    ctrl = SimpleNamespace(catalog=ac)
    for target in targets:
        assert target.calibration == "calibrated", f"{target.name} not calibrated"
        avatar = teleport_track._find_boss_anchor(ctrl, target.region, target.name)
        assert avatar is not None and avatar.icon_xy, f"{target.name} missing big-map avatar"
