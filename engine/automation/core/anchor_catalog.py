"""Local anchor registry separating icon, teleport spawn and task identity."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from .contracts import Anchor, map_transform

ROOT = Path(__file__).resolve().parents[3]
TELEPORTS = ROOT / "public" / "map-assets" / "teleports.json"
PRESET_DIR = ROOT / "engine" / "boss_presets"


@dataclass(frozen=True)
class TeleportChoice:
    mode: str  # "none" | "default" | "explicit"
    anchor: Anchor | None = None
    reason: str = "ok"
    raw: str = ""


class AnchorCatalog:
    def __init__(self, teleports_path: Path | str | None = None, preset_dir: Path | str | None = None):
        self.teleports_path = Path(teleports_path) if teleports_path else TELEPORTS
        self.preset_dir = Path(preset_dir) if preset_dir else PRESET_DIR
        self.by_region: dict[str, dict[str, Anchor]] = {}
        self.alias_ids: dict[tuple[str, str], str] = {}
        self._load()

    def _register(self, anchor: Anchor, aliases: tuple[str, ...] = ()) -> None:
        bucket = self.by_region.setdefault(anchor.region, {})
        bucket[anchor.local_id] = anchor
        for alias in aliases:
            if alias:
                self.alias_ids[(anchor.region, alias)] = anchor.local_id

    def _facility_anchors(self) -> dict[str, list[dict[str, Any]]]:
        try:
            data = json.loads(self.teleports_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        regions = data.get("regions", data) if isinstance(data, dict) else {}
        result: dict[str, list[dict[str, Any]]] = {}
        for region, items in regions.items():
            if not isinstance(items, list):
                continue
            entries: list[dict[str, Any]] = []
            for index, item in enumerate(items, 1):
                if not isinstance(item, dict):
                    continue
                entry = dict(item)
                entry.setdefault("id", f"tp_{region}_{index:02d}")
                entries.append(entry)
            result[str(region)] = entries
        return result

    def _preset_anchors(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        try:
            index = json.loads((self.preset_dir / "index.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return out
        for name, key in index.items():
            path = self.preset_dir / f"{key}.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            anchor = data.get("anchor") or {}
            if not isinstance(anchor, dict):
                continue
            out.append({
                "key": key, "target_name": data.get("name", name), "region": data.get("region", "xysg"),
                "anchor": anchor, "landing": anchor.get("landing") or [anchor.get("x", 0), anchor.get("y", 0)],
            })
        return out

    def _load(self) -> None:
        facilities = self._facility_anchors()
        presets = self._preset_anchors()
        for region, entries in facilities.items():
            tf = map_transform(region)
            for item in entries:
                local_id = str(item.get("id"))
                icon_canvas = (float(item.get("x", 0.0)), float(item.get("y", 0.0)))
                icon_world = tf.canvas_to_world(*icon_canvas)
                # Icon selects the map marker; landing and post-load localization use spawn.
                spawn_world = icon_world
                if item.get("spawnX") is not None and item.get("spawnY") is not None:
                    spawn_world = tf.canvas_to_world(float(item["spawnX"]), float(item["spawnY"]))
                anchor = Anchor(region=region, local_id=local_id, source_id="", category=str(item.get("category", "传送设施")),
                                icon_xy=icon_world, spawn_xy=spawn_world, name=str(item.get("name", "")))
                # Preset anchors sharing the same icon provide the calibrated spawn without replacing identity.
                for preset in presets:
                    if preset["region"] != region:
                        continue
                    pa = preset["anchor"]
                    if abs(float(pa.get("x", -9999)) - icon_canvas[0]) > 5.0 or abs(float(pa.get("y", -9999)) - icon_canvas[1]) > 5.0:
                        continue
                    spawn_canvas = preset["landing"]
                    anchor = Anchor(region=region, local_id=local_id, source_id=str(pa.get("id", "")),
                                    category=str(pa.get("category", anchor.category)), icon_xy=icon_world,
                                    spawn_xy=tf.canvas_to_world(float(spawn_canvas[0]), float(spawn_canvas[1])),
                                    name=str(item.get("name", anchor.name)))
                    break
                self._register(anchor, (str(item.get("name", "")),))
        for preset in presets:
            pa = preset["anchor"]
            region = str(preset["region"])
            tf = map_transform(region)
            icon_canvas = (float(pa.get("x", 0.0)), float(pa.get("y", 0.0)))
            spawn_canvas = preset["landing"]
            icon_world = tf.canvas_to_world(*icon_canvas)
            spawn_world = tf.canvas_to_world(float(spawn_canvas[0]), float(spawn_canvas[1]))
            source_id = str(pa.get("id", ""))
            bucket = self.by_region.get(region, {})
            existing = bucket.get(source_id) if source_id else None
            if existing is None and source_id:
                existing = next((item for item in bucket.values() if item.source_id == source_id), None)
            if existing is not None:
                # Same source anchor can be shared by several boss routes; keep spawn/icon but add exact names.
                anchor = Anchor(region=region, local_id=existing.local_id, source_id=source_id or existing.source_id,
                                category=str(pa.get("category", existing.category)), icon_xy=existing.icon_xy,
                                spawn_xy=spawn_world, name=existing.name, scene_id=str(preset["key"]))
                bucket[anchor.local_id] = anchor
            else:
                local_id = source_id or str(preset["key"])
                anchor = Anchor(region=region, local_id=local_id, source_id=str(preset["key"]),
                                category=str(pa.get("category", "transfer_node")), icon_xy=icon_world,
                                spawn_xy=spawn_world, name=str(pa.get("name", "")), scene_id=str(preset["key"]))
                self._register(anchor, (str(pa.get("name", "")), str(preset["target_name"])))
            # Exact task names, teleport numbers and source ids resolve to this anchor.
            if source_id:
                self.alias_ids[(region, source_id)] = anchor.local_id
            if str(preset["target_name"]):
                self.alias_ids[(region, str(preset["target_name"]))] = anchor.local_id
        # Register direct-teleport mythical beasts whose coordinates come from OK-AP map.json.
        mythical_bosses = (
            ("fls", "1011002", "幻域兽·柯瑞夏", "柯瑞夏", (3268.28, 4636.38), (3277.06, 4552.07)),
            ("fls", "1011003", "幻域兽·阿玛尔蒂亚", "阿玛尔蒂亚", (6534.59, 1423.77), (6371.5, 1526.07)),
        )
        for region, local_id, full_name, short_name, icon_canvas, spawn_canvas in mythical_bosses:
            if local_id in self.by_region.get(region, {}):
                continue
            tf = map_transform(region)
            anchor = Anchor(
                region=region,
                local_id=local_id,
                source_id=local_id,
                category="mythical_boss",
                icon_xy=tf.canvas_to_world(*icon_canvas),
                spawn_xy=tf.canvas_to_world(*spawn_canvas),
                name=full_name,
            )
            self._register(anchor, (full_name, short_name))

    def lookup(self, region: str, identifier: str) -> Anchor | None:
        token = str(identifier or "").strip()
        if not token:
            return None
        bucket = self.by_region.get(region, {})
        if token in bucket:
            return bucket[token]
        local = self.alias_ids.get((region, token))
        return bucket.get(local) if local else None

    def list_region(self, region: str) -> list[Anchor]:
        return list(self.by_region.get(region, {}).values())

    def resolve(self, region: str, choice: str | None = None, default_id: str | None = None) -> TeleportChoice:
        raw = "" if choice is None else str(choice).strip()
        lowered = raw.lower()
        if lowered in ("none", "off", "不传送", "原地开跑"):
            return TeleportChoice("none", None, "explicit_no_teleport", raw)
        explicit = lowered not in ("", "route", "default", "按路线默认")
        token = raw if explicit else str(default_id or "").strip()
        if not token:
            return TeleportChoice("none", None, "no_route_default", raw)
        if token.startswith("tp_") and not token.startswith(f"tp_{region}_"):
            return TeleportChoice("none", None, "region_mismatch", token)
        anchor = self.lookup(region, token)
        if anchor is None:
            return TeleportChoice("none", None, "unknown_beacon", token)
        return TeleportChoice("explicit" if explicit else "default", anchor, "ok", raw)


_DEFAULT_CATALOG: AnchorCatalog | None = None


def default_anchor_catalog() -> AnchorCatalog:
    global _DEFAULT_CATALOG
    if _DEFAULT_CATALOG is None:
        _DEFAULT_CATALOG = AnchorCatalog()
    return _DEFAULT_CATALOG
