"""Extract complete Kibo catalog (elements, official IDs, conditions, and 8192x8192 spawn coordinates)
by fusing local APBetterMap POI data with Codex 奇波属性路线图.html metadata."""

import base64
import gzip
import json
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = PROJECT_ROOT / "public" / "kibo-assets" / "kibo-catalog.json"

POI_CANDIDATES = (
    Path(r"D:\APbetterMap-v1.7.0-win64-full\APbetterMap\maps\poi"),
    Path(r"G:\codex\ShinyHelper-public\dist\mount-run-trial\mapdesk_data"
         r"\dependencies\APbetterMap-v1.7.0\maps\poi"),
)
ATTR_HTML = Path(r"G:\codex\奇波属性路线图.html")


def find_poi_dir() -> Path:
    for path in POI_CANDIDATES:
        if (path / "tc-100000.js").is_file():
            return path
    raise SystemExit("找不到 APbetterMap 的 maps/poi 目录（tc-100000.js）；"
                     "拒绝在缺少点位数据的情况下覆盖图鉴，请先确认素材路径。")


CANVAS_SIZE = 8192
NATIVE_XLL = 2048
REGIONS = (("xysg", "tc-100000.js"), ("fls", "tc-101000.js"), ("xll", "tc-200000.js"))


def parse_attr_html_metadata() -> dict[str, dict]:
    meta: dict[str, dict] = {}
    if not ATTR_HTML.is_file():
        return meta
    text = ATTR_HTML.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r'<script id="map-data" type="application/json">(.*?)</script>', text, re.S)
    if not m:
        return meta
    maps_arr = json.loads(m.group(1))
    for map_obj in maps_arr:
        for spawn in map_obj.get("spawns", []):
            if not isinstance(spawn, list) or len(spawn) < 3:
                continue
            entries = spawn[2]
            for item in entries:
                if not isinstance(item, list) or len(item) < 4:
                    continue
                name, elem_str, cond, kibo_id = (
                    str(item[0]).strip(),
                    str(item[1]).strip(),
                    str(item[2]).strip(),
                    str(item[3]).strip(),
                )
                if not name:
                    continue
                rec = meta.setdefault(
                    name,
                    {
                        "kiboId": kibo_id or name,
                        "elements": list(elem_str) if elem_str else [],
                        "isBoss": False,
                        "conditions": set(),
                    },
                )
                if kibo_id and rec["kiboId"] == name:
                    rec["kiboId"] = kibo_id
                if elem_str and not rec["elements"]:
                    rec["elements"] = list(elem_str)
                if "首领" in cond:
                    rec["isBoss"] = True
                if cond:
                    for part in cond.split("·"):
                        p = part.strip()
                        if p:
                            rec["conditions"].add(p)
    for rec in meta.values():
        rec["conditions"] = sorted(rec["conditions"])
    return meta


def extract_poi_spawns(poi_dir: Path) -> dict[str, dict]:
    species: dict[str, dict] = {}
    for region, fn in REGIONS:
        poi_path = poi_dir / fn
        if not poi_path.is_file():
            continue
        height = NATIVE_XLL if region == "xll" else CANVAS_SIZE
        offset = (CANVAS_SIZE - height) // 2
        text = poi_path.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'"(H4sI[A-Za-z0-9+/=]+)"', text)
        if not m:
            continue
        payload = json.loads(gzip.decompress(base64.b64decode(m.group(1))))
        for pt in payload.get("points", []):
            if pt.get("categoryLabel") != "可捕捉奇波":
                continue
            raw_name = str(pt.get("displayName", "")).strip()
            loc = pt.get("map") or {}
            lng, lat = loc.get("lng"), loc.get("lat")
            if not raw_name or not isinstance(lng, (int, float)) or not isinstance(lat, (int, float)):
                continue
            x, y = round(lng + offset, 1), round(height - lat + offset, 1)
            if not (0 <= x < CANVAS_SIZE and 0 <= y < CANVAS_SIZE):
                continue
            for name in re.split(r"[、,，/]+", raw_name):
                name = name.strip()
                if not name:
                    continue
                entry = species.setdefault(name, {"regions": set(), "spawns": []})
                entry["regions"].add(region)
                entry["spawns"].append({"region": region, "x": x, "y": y})
    return species


def main() -> None:
    attr_meta = parse_attr_html_metadata()
    if not attr_meta:
        raise SystemExit("找不到奇波属性路线图.html，拒绝覆盖图鉴。")
    poi_data = extract_poi_spawns(find_poi_dir())

    all_names = sorted(set(attr_meta.keys()) | set(poi_data.keys()))
    catalog = []
    for idx, name in enumerate(all_names, start=1):
        meta = attr_meta.get(name, {})
        poi = poi_data.get(name, {})
        kibo_id = str(meta.get("kiboId") or f"kibo-{idx:03d}")
        regions = sorted(poi.get("regions", set()))
        spawns = poi.get("spawns", [])
        # Deduplicate nearly identical spawn coordinates within 2px
        dedup_spawns = []
        seen = set()
        for sp in spawns:
            key = (sp["region"], round(sp["x"] / 2), round(sp["y"] / 2))
            if key in seen:
                continue
            seen.add(key)
            dedup_spawns.append(sp)

        catalog.append({
            "id": kibo_id,
            "name": name,
            "elements": meta.get("elements", []),
            "isBoss": bool(meta.get("isBoss", False)),
            "conditions": meta.get("conditions", []),
            "regions": regions,
            "spawnCount": len(dedup_spawns),
            "spawns": dedup_spawns,
            "maxStarLevel": 3,
        })

    if not any(item["spawnCount"] for item in catalog):
        raise SystemExit("没有解析到任何出没点位，拒绝覆盖现有图鉴。")

    # Sort by official numeric ID where available, then by name
    def sort_key(item: dict):
        cid = item["id"]
        return (0, int(cid), item["name"]) if cid.isdigit() else (1, 0, item["name"])

    catalog.sort(key=sort_key)

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "updatedAt": "2026-12-09",
        "totalSpecies": len(catalog),
        "items": catalog,
    }
    OUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    with_elem = sum(1 for c in catalog if c["elements"])
    with_spawns = sum(1 for c in catalog if c["spawnCount"] > 0)
    print(f"[OK] Generated {OUT_FILE}: {len(catalog)} Kibo species ({with_elem} with elements, {with_spawns} with map spawns)")


if __name__ == "__main__":
    main()
