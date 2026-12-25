"""把星原档案室互动地图的「可捕捉奇波」POI 点位合并进 kibo-catalog.json。

只补 regions / spawnCount / spawns 三个字段，其余字段（codexNo、elements、
conditions、maxStarLevel、version）原样保留，避免覆盖图鉴编号等信息。

用法：
    python tools\\merge_kibo_spawns.py --dry-run   # 只看匹配情况
    python tools\\merge_kibo_spawns.py             # 写回文件
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CATALOG = PROJECT_ROOT / "public" / "kibo-assets" / "kibo-catalog.json"

CANVAS_SIZE = 8192
NATIVE_XLL = 2048
REGIONS = (("xysg", "tc-100000.js"), ("fls", "tc-101000.js"), ("xll", "tc-200000.js"))

# 直接从星原档案室互动地图在线拉取并缓存在本地 tools/.cache/promilia/poi
POI_CACHE_DIR = PROJECT_ROOT / "tools" / ".cache" / "promilia" / "poi"


def find_poi_dir() -> Path | None:
    if not (POI_CACHE_DIR / "tc-100000.js").is_file():
        from import_offline_maps import fetch_regional_registry, sync_poi_files
        sync_poi_files(fetch_regional_registry(), refresh=True)
    return POI_CACHE_DIR if (POI_CACHE_DIR / "tc-100000.js").is_file() else None


def split_names(raw: str) -> list[str]:
    return [part.strip() for part in re.split(r"[、,，/]+", raw) if part.strip()]


def extract_spawns(poi_dir: Path) -> dict[str, dict]:
    species: dict[str, dict] = {}
    for region, filename in REGIONS:
        path = poi_dir / filename
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        match = re.search(r'"(H4sI[A-Za-z0-9+/=]+)"', text)
        if not match:
            continue
        payload = json.loads(gzip.decompress(base64.b64decode(match.group(1))))
        height = NATIVE_XLL if region == "xll" else CANVAS_SIZE
        offset = (CANVAS_SIZE - height) // 2
        for point in payload.get("points", []):
            if point.get("categoryLabel") != "可捕捉奇波":
                continue
            raw_name = str(point.get("displayName", "")).strip()
            location = point.get("map") or {}
            lng, lat = location.get("lng"), location.get("lat")
            if not raw_name or not isinstance(lng, (int, float)) or not isinstance(lat, (int, float)):
                continue
            x, y = round(lng + offset, 1), round(height - lat + offset, 1)
            if not (0 <= x < CANVAS_SIZE and 0 <= y < CANVAS_SIZE):
                continue
            for name in split_names(raw_name):
                entry = species.setdefault(name, {"regions": set(), "spawns": []})
                entry["regions"].add(region)
                entry["spawns"].append({"region": region, "x": x, "y": y})
    return species


def dedupe(spawns: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for spawn in spawns:
        key = (spawn["region"], round(spawn["x"] / 2), round(spawn["y"] / 2))
        if key in seen:
            continue
        seen.add(key)
        result.append(spawn)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    poi_dir = find_poi_dir()
    if poi_dir is None:
        raise SystemExit("找不到星原档案室 POI 缓存目录（tc-100000.js），请检查网络后重试")
    print(f"[POI] {poi_dir}")

    poi = extract_spawns(poi_dir)
    total_points = sum(len(v["spawns"]) for v in poi.values())
    print(f"[POI] {len(poi)} 个奇波名，{total_points} 个点位")

    payload = json.loads(CATALOG.read_text(encoding="utf-8"))
    items = payload.get("items", [])
    print(f"[目录] {len(items)} 条，version={payload.get('version')}")

    matched = 0
    unmatched: list[str] = []
    for item in items:
        name = str(item.get("name", "")).strip()
        entry = poi.get(name)
        if entry is None:
            unmatched.append(name)
            item["regions"] = []
            item["spawnCount"] = 0
            item["spawns"] = []
            continue
        spawns = dedupe(entry["spawns"])
        item["regions"] = sorted(entry["regions"])
        item["spawnCount"] = len(spawns)
        item["spawns"] = spawns
        matched += 1

    print(f"[匹配] {matched}/{len(items)} 条有出没点")
    if unmatched:
        print(f"[未匹配] {len(unmatched)} 条：{', '.join(unmatched[:12])}"
              f"{' ...' if len(unmatched) > 12 else ''}")

    if args.dry_run:
        sample = next((i for i in items if i.get("spawnCount")), None)
        if sample:
            print(f"[样例] {sample['name']} {sample['regions']} {sample['spawnCount']} 点 "
                  f"{sample['spawns'][0]}")
        return

    payload["updatedAt"] = "2026-12-11"
    CATALOG.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
    print(f"[写入] {CATALOG}  {CATALOG.stat().st_size:,} 字节")


if __name__ == "__main__":
    main()
