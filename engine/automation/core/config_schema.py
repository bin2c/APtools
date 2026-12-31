"""External JSON configuration loading and dependency-free JSON Schema checks.

All ROI coordinates, detection thresholds, class profiles and route data live in
``engine/automation/config``.  This module validates them before any task uses
them, so a broken user edit fails fast with a readable path instead of failing
somewhere deep in a state machine.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Iterable

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
SCHEMA_DIR = CONFIG_DIR / "schemas"


class ConfigError(ValueError):
    """Raised when a JSON configuration file is missing, malformed or invalid."""


def json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return json_type(value) == expected


def validate(instance: Any, schema: dict, path: str = "$") -> list[str]:
    """Validate ``instance`` against a practical JSON Schema subset.

    Supported keywords: type (string or list), enum, required, properties,
    additionalProperties (bool), items, minItems, maxItems, minimum, maximum,
    minLength, pattern.  Returns a list of human-readable error strings.
    """
    errors: list[str] = []
    expected = schema.get("type")
    if expected is not None:
        options = expected if isinstance(expected, list) else [expected]
        if not any(_matches_type(instance, option) for option in options):
            errors.append(f"{path}: expected {'/'.join(options)}, got {json_type(instance)}")
            return errors
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value {instance!r} not in {schema['enum']!r}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} > maximum {schema['maximum']}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: string shorter than {schema['minLength']}")
        if "pattern" in schema:
            import re

            if re.search(schema["pattern"], instance) is None:
                errors.append(f"{path}: does not match pattern {schema['pattern']!r}")
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required property {key!r}")
        props: dict[str, dict] = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                errors.extend(validate(value, props[key], f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {key!r}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: expected at least {schema['minItems']} items")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: expected at most {schema['maxItems']} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(instance):
                errors.extend(validate(item, item_schema, f"{path}[{index}]"))
    if "allOf" in schema:
        for sub in schema["allOf"]:
            errors.extend(validate(instance, sub, path))
    if "anyOf" in schema:
        if not any(not validate(instance, sub, path) for sub in schema["anyOf"]):
            errors.append(f"{path}: does not match any allowed shape")
    if "oneOf" in schema:
        matches = sum(1 for sub in schema["oneOf"] if not validate(instance, sub, path))
        if matches != 1:
            errors.append(f"{path}: expected exactly one allowed shape, matched {matches}")
    return errors


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ConfigError(f"配置文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件不是合法 JSON: {path}: {exc}") from exc


def validate_file(data_path: Path, schema_path: Path) -> dict:
    data = load_json(data_path)
    schema = load_json(schema_path)
    errors = validate(data, schema)
    if errors:
        raise ConfigError("配置校验失败:\n" + "\n".join(errors[:20]))
    return data


class ConfigStore:
    """Lazy cached access to validated configs in ``engine/automation/config``."""

    def __init__(self, config_dir: Path | str | None = None):
        self.config_dir = Path(config_dir) if config_dir else CONFIG_DIR
        self.schema_dir = self.config_dir / "schemas" if config_dir else SCHEMA_DIR
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    def load(self, name: str) -> dict:
        with self._lock:
            cached = self._cache.get(name)
            if cached is not None:
                return cached
            data_path = self.config_dir / f"{name}.json"
            schema_path = self.schema_dir / f"{name}.schema.json"
            data = validate_file(data_path, schema_path)
            self._cache[name] = data
            return data

    def reload(self, name: str | None = None) -> None:
        with self._lock:
            if name is None:
                self._cache.clear()
            else:
                self._cache.pop(name, None)


_DEFAULT_STORE: ConfigStore | None = None


def default_store() -> ConfigStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = ConfigStore()
    return _DEFAULT_STORE


def load_routes(path: Path | str | None = None) -> dict:
    routes_path = Path(path) if path else CONFIG_DIR / "routes.json"
    schema_path = SCHEMA_DIR / "routes.schema.json"
    if not schema_path.is_file():
        schema_path = CONFIG_DIR / "schemas" / "routes.schema.json"
    return validate_file(routes_path, schema_path)


def get_path(data: dict, dotted: str, default: Any = None) -> Any:
    """Small safe dotted-path reader used by callers that need optional fields."""
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def first_error(data: Any, schema: dict) -> str | None:
    errors: Iterable[str] = validate(data, schema)
    return next(iter(errors), None)
