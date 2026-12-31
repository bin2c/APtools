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
        self.boss_avatars: dict[str, dict[str, Anchor]] = {}
        self._load()

    def _register_boss_avatar(self, anchor: Anchor, aliases: tuple[str, ...] = ()) -> None:
        bucket = self.boss_avatars.setdefault(anchor.region, {})
        names = [anchor.name, *aliases]
        for raw in names:
            key = str(raw or "").strip()
            if not key:
                continue
            bucket.setdefault(key, anchor)
            if "·" in key:
                short = key.split("·", 1)[-1].strip()
                if short:
                    bucket.setdefault(short, anchor)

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
            pts = data.get("points")
            boss_icon = data.get("boss_icon")
            if not (isinstance(boss_icon, (list, tuple)) and len(boss_icon) >= 2):
                boss_icon = pts[-1] if isinstance(pts, list) and pts and isinstance(pts[-1], (list, tuple)) and len(pts[-1]) >= 2 else None
            aliases = tuple(str(a).strip() for a in (data.get("aliases") or ()) if str(a).strip())
            out.append({
                "key": key, "target_name": data.get("name", name), "region": data.get("region", "xysg"),
                "anchor": anchor, "landing": anchor.get("landing") or [anchor.get("x", 0), anchor.get("y", 0)],
                "boss_icon": boss_icon, "aliases": aliases,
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
                category = str(item.get("category", "boss" if item.get("isBoss") is True else "传送设施"))
                anchor = Anchor(region=region, local_id=local_id, source_id="", category=category,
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
                extra_aliases = tuple(str(a).strip() for a in (item.get("aliases") or ()) if str(a).strip())
                self._register(anchor, (str(item.get("name", "")), *extra_aliases))
                if anchor.category in ("boss", "mythical_boss"):
                    self._register_boss_avatar(anchor, extra_aliases)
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
            for alias in preset.get("aliases") or ():
                self.alias_ids[(region, alias)] = anchor.local_id
            # Automatically register every preset Boss's own big-map avatar coordinate
            # (explicit `boss_icon` or route endpoint `points[-1]`) so any future Boss
            # immediately inherits pre-teleport daily challenge count probing.
            boss_icon = preset.get("boss_icon")
            tname = str(preset.get("target_name") or "").strip()
            if tname and boss_icon is not None:
                boss_world = tf.canvas_to_world(float(boss_icon[0]), float(boss_icon[1]))
                avatar_anchor = Anchor(
                    region=region,
                    local_id=f"boss_card:{tname}",
                    source_id=str(preset["key"]),
                    category="boss",
                    icon_xy=boss_world,
                    spawn_xy=boss_world,
                    name=tname,
                    scene_id=str(preset["key"]),
                )
                self._register_boss_avatar(avatar_anchor, tuple(preset.get("aliases") or ()))
        # Register calibrated world waypoints, bosses, and mythical beasts by numeric beacon ID.
        calibrated_waypoints = (
            ("xysg", "1000001", "狼嚎平原·星脉节点", "transfer_node", (3166.32, 6275.93), (3194.81, 6311.21), ()),
            ("xysg", "1000002", "倚风林地·星脉节点", "transfer_node", (5202.86, 5281.73), (5198.18, 5243.19), ()),
            ("xysg", "1000003", "雾叶密林·星脉节点", "transfer_node", (2508.16, 4147.14), (2554.42, 4160.05), ()),
            ("xysg", "1000004", "缘岩山地·星脉节点", "transfer_node", (5782.94, 4341.18), (5759.87, 4376.4), ()),
            ("xysg", "1000005", "迹影崖谷·星脉节点", "transfer_node", (3783.45, 2143.57), (3750.73, 2175.37), ()),
            ("xysg", "1000011", "灰石遗迹·简易节点", "sub_transfer_node", (2664.51, 5254.0), (2699.24, 5263.67), ()),
            ("xysg", "1000012", "残迹深涧·简易节点", "sub_transfer_node", (3978.7, 6229.9), (3927.54, 6203.15), ()),
            ("xysg", "1000013", "沐风小径·简易节点", "sub_transfer_node", (4455.55, 5230.02), (4408.37, 5212.3), ()),
            ("xysg", "1000014", "风障山坞·简易节点", "sub_transfer_node", (5444.95, 3820.44), (5434.14, 3807.1), ()),
            ("xysg", "1000015", "唤雷遗迹·简易节点", "sub_transfer_node", (4532.71, 1915.21), (4535.72, 1881.18), ()),
            ("xysg", "1000016", "帝那图姆·简易节点", "sub_transfer_node", (2455.18, 2437.47), (2462.91, 2484.63), ()),
            ("xysg", "1000017", "幽湾白陵·简易节点", "sub_transfer_node", (3866.12, 1064.65), (3858.04, 1037.65), ()),
            ("xysg", "100101", "日渡尘影·日渡塔遗迹", "abyss_tower", (6318.72, 3876.53), (6279.24, 3869.09), ()),
            ("xysg", "1001001", "巨刺凶鸟", "boss", (4861.37, 3266.66), (5102.79, 3331.29), ()),
            ("xysg", "1001002", "铁鬃霸主", "boss", (3451.91, 5198.18), (3422.38, 5359.81), ()),
            ("xysg", "1001003", "角斗蜥", "boss", (4413.09, 5788.01), (4321.29, 5729.15), ()),
            ("xysg", "1001004", "森彩灵蝶", "boss", (2876.87, 3271.57), (2877.52, 3546.18), ()),
            ("xysg", "1001005", "怯影之翼", "boss", (1322.42, 3159.77), (1297.96, 3360.13), ()),
            ("fls", "1010002", "融冬湖·星脉节点", "transfer_node", (3541.57, 2062.05), (3529.46, 2102.44), ()),
            ("fls", "1010003", "弗利斯城·星脉节点", "transfer_node", (2918.91, 3401.55), (2876.68, 3386.51), ()),
            ("fls", "1010004", "迷迹森林·星脉节点", "transfer_node", (2449.83, 5034.08), (2415.0, 5024.02), ()),
            ("fls", "1010005", "终战之痕·星脉节点", "transfer_node", (4255.91, 5765.82), (4230.28, 5797.45), ()),
            ("fls", "1010001", "贡多洛镇·简易节点", "sub_transfer_node", (4256.33, 4179.23), (4286.05, 4172.91), ()),
            ("fls", "1010006", "护林员之家·简易节点", "sub_transfer_node", (2195.11, 2041.26), (2182.53, 2045.89), ()),
            ("fls", "1010007", "缤纷巡游团·简易节点", "sub_transfer_node", (2018.92, 3995.27), (2003.63, 3997.24), ()),
            ("fls", "1010008", "花林幽境·简易节点", "sub_transfer_node", (1657.6, 5770.14), (1670.29, 5771.04), ()),
            ("fls", "1010009", "壬阳关·简易节点", "sub_transfer_node", (5134.07, 6441.7), (5130.33, 6433.42), ()),
            ("fls", "1010010", "执言者祭坛·简易节点", "sub_transfer_node", (4346.69, 2482.64), (4346.88, 2468.32), ()),
            ("fls", "1010011", "融冬飞瀑·简易节点", "sub_transfer_node", (3426.42, 1295.02), (3437.04, 1299.22), ()),
            ("fls", "1010012", "瀑布湖·简易节点", "sub_transfer_node", (3338.21, 6573.2), (3327.75, 6557.96), ()),
            ("fls", "1010014", "丰饶谷地·简易节点", "sub_transfer_node", (1691.52, 2532.25), (1691.94, 2539.98), ()),
            ("fls", "1010013", "委托·弗利斯城邦", "commission", (2981.13, 3510.69), (2994.93, 3504.97), ()),
            ("fls", "1011001", "雷冠牦", "boss", (5343.43, 832.67), (5284.17, 965.54), ()),
            ("fls", "1011004", "炎鬃霸主", "boss", (3937.73, 5684.92), (3858.12, 5784.67), ()),
            ("fls", "1011002", "幻域兽·柯瑞夏", "mythical_boss", (3268.28, 4636.38), (3277.06, 4552.07), ("柯瑞夏",)),
            ("fls", "1011003", "幻域兽·阿玛尔蒂亚", "mythical_boss", (6534.59, 1423.77), (6371.5, 1526.07), ("阿玛尔蒂亚",)),
        )
        for region, local_id, full_name, category, icon_canvas, spawn_canvas, extra_aliases in calibrated_waypoints:
            bucket = self.by_region.setdefault(region, {})
            if local_id in bucket or (region, local_id) in self.alias_ids:
                continue
            existing = next((item for item in bucket.values() if item.name == full_name), None)
            tf = map_transform(region)
            if existing is not None:
                # Keep existing tp_* identity and spawn calibration if preset already set it;
                # otherwise adopt calibrated spawn_xy & category from the waypoint catalog.
                if not existing.source_id:
                    updated = Anchor(
                        region=region,
                        local_id=existing.local_id,
                        source_id=local_id,
                        category=category,
                        icon_xy=existing.icon_xy,
                        spawn_xy=tf.canvas_to_world(*spawn_canvas),
                        name=existing.name,
                        scene_id=existing.scene_id,
                    )
                    bucket[existing.local_id] = updated
                self.alias_ids[(region, local_id)] = existing.local_id
                for alias in extra_aliases:
                    if alias:
                        self.alias_ids[(region, alias)] = existing.local_id
                if category in ("boss", "mythical_boss"):
                    self._register_boss_avatar(bucket[existing.local_id], extra_aliases)
                continue
            anchor = Anchor(
                region=region,
                local_id=local_id,
                source_id=local_id,
                category=category,
                icon_xy=tf.canvas_to_world(*icon_canvas),
                spawn_xy=tf.canvas_to_world(*spawn_canvas),
                name=full_name,
            )
            self._register(anchor, (full_name, *extra_aliases))
            if category in ("boss", "mythical_boss"):
                self._register_boss_avatar(anchor, extra_aliases)

    def iter_boss_anchors(self, region: str | None = None) -> list[Anchor]:
        """Return all direct-teleport boss / mythical_boss anchors across loaded regions."""
        regions = [region] if region and region in self.by_region else list(self.by_region.keys())
        out: list[Anchor] = []
        for rg in regions:
            for anchor in self.by_region.get(rg, {}).values():
                if anchor.category in ("boss", "mythical_boss"):
                    out.append(anchor)
        return out

    def find_boss_avatar(self, boss_name: str, region: str | None = None) -> Anchor | None:
        """Locate a Boss's own big-map avatar anchor across all loaded regions (presets + direct bosses)."""
        clean = "".join(str(boss_name or "").split())
        if not clean:
            return None
        regions = [region] if region and region in self.boss_avatars else list(self.boss_avatars.keys())
        # Pass 1: exact match on boss avatar registry
        for rg in regions:
            for key, anchor in self.boss_avatars.get(rg, {}).items():
                if "".join(key.split()) == clean:
                    return anchor
        # Pass 2: substring match on boss avatar registry (e.g. "幻域兽·柯瑞夏" vs "柯瑞夏")
        for rg in regions:
            for key, anchor in self.boss_avatars.get(rg, {}).items():
                ckey = "".join(key.split())
                if ckey and (clean in ckey or ckey in clean):
                    return anchor
        # Pass 3: fallback to direct boss anchors in by_region
        for anchor in self.iter_boss_anchors(region=region):
            aname = "".join(anchor.name.split())
            if aname and (aname == clean or clean in aname or aname in clean):
                return anchor
        return None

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
