from __future__ import annotations

import copy
import json

import pytest

from engine.automation.core.config_schema import ConfigError, ConfigStore, load_routes, validate


def test_all_default_configs_load_and_validate():
    store = ConfigStore()
    for name in ("core", "combat", "navigation", "star", "tasks"):
        data = store.load(name)
        assert data["version"] == 1
    routes = load_routes()
    assert routes["canvas"] == 8192
    assert len(routes["routes"]) >= 1
    for route in routes["routes"]:
        paths = route.get("segments") or [route]
        if "waypoints" in route and "segments" in route:
            paths = [route, *route["segments"]]
        for path in paths:
            points = path["waypoints"]
            assert len(points) >= 2
            for point in points:
                assert 0 <= point["x"] <= 8192 and 0 <= point["y"] <= 8192
            for event in path.get("altitudeEvents", []):
                if "atWaypoint" in event:
                    assert 0 <= event["atWaypoint"] < len(points)


def test_invalid_route_reports_path():
    data = copy.deepcopy(load_routes())
    data["routes"][0]["waypoints"][0]["x"] = 9000
    errors = validate(data, json.loads((ConfigStore().schema_dir / "routes.schema.json").read_text(encoding="utf-8")))
    assert any("$.routes[0].waypoints[0].x" in e for e in errors)


def test_bad_config_fails_fast(tmp_path):
    cfg = tmp_path / "cfg"
    schema_dir = cfg / "schemas"
    schema_dir.mkdir(parents=True)
    (schema_dir / "sample.schema.json").write_text(json.dumps({"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}}}), encoding="utf-8")
    (cfg / "sample.json").write_text(json.dumps({"a": "wrong"}), encoding="utf-8")
    store = ConfigStore(cfg)
    with pytest.raises(ConfigError) as exc:
        store.load("sample")
    assert "$.a" in str(exc.value)
