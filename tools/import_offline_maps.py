"""Directly sync offline WebP tile pyramids, teleports.json, and tracking caches for APtools
from 星原档案室 (https://promilia.wiki/interactive-map/) + BWIKI OSS tiles — zero external tool dependency.

Usage:
    python tools/import_offline_maps.py              # Sync all maps from promilia.wiki registry
    python tools/import_offline_maps.py --poi-only   # Refresh teleports.json & POI cache only
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import gzip
import io
import json
import re
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_ASSETS = PROJECT_ROOT / "public" / "map-assets"
ENGINE_MAPS = PROJECT_ROOT / "engine" / "maps_cache"
POI_CACHE_DIR = PROJECT_ROOT / "tools" / ".cache" / "promilia" / "poi"

INTERACTIVE_MAP_URL = "https://promilia.wiki/interactive-map/"
UA = "Mozilla/5.0 (APtools Map Sync)"

TC_TO_REGION = {
    "tc-100000": "xysg",
    "tc-101000": "fls",
    "tc-200000": "xll",
}
BEACON_LABELS = ("传送设施", "星脉节点")
CANVAS_SIZE = 8192
GRID_COUNT = 8  # 8x8 tiles over 4096x4096 => 512x512 WebP tiles


def http_get_bytes(url: str, timeout: int = 20) -> bytes:
    req = Request(url, headers={"User-Agent": UA})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_regional_registry() -> dict:
    """Fetch live PromiliaRegionalRegistry from promilia.wiki/interactive-map/."""
    html = http_get_bytes(urljoin(INTERACTIVE_MAP_URL, "index.html")).decode("utf-8", "ignore")
    m = re.search(r'src="(js/regional-map-registry[^"]+\.js)"', html)
    if not m:
        raise RuntimeError("未能在星原档案室互动地图页面找到 regional-map-registry.js")
    reg_js = http_get_bytes(urljoin(INTERACTIVE_MAP_URL, m.group(1))).decode("utf-8", "ignore")
    jm = re.search(r"window\.PromiliaRegionalRegistry\s*=\s*(\{.*\})", reg_js, re.S)
    if not jm:
        raise RuntimeError("解析 PromiliaRegionalRegistry 失败")
    return json.loads(jm.group(1).rstrip().rstrip(";"))


def sync_poi_files(registry: dict, refresh: bool = True) -> dict[str, Path]:
    """Download/cache official POI JS payloads from promilia.wiki for every registered map."""
    POI_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for tc_key, meta in (registry.get("maps") or {}).items():
        url = (meta.get("officialData") or {}).get("url")
        if not url:
            continue
        dest = POI_CACHE_DIR / f"{tc_key}.js"
        if refresh or not dest.is_file():
            dest.write_bytes(http_get_bytes(url, timeout=30))
        out[tc_key] = dest
    return out


def extract_teleports_from_registry(registry: dict, poi_files: dict[str, Path]) -> dict:
    regions_out: dict[str, list[dict]] = {}
    for tc_key, meta in (registry.get("maps") or {}).items():
        region = TC_TO_REGION.get(tc_key, tc_key)
        poi_path = poi_files.get(tc_key)
        if not poi_path or not poi_path.is_file():
            regions_out[region] = []
            continue
        height = int(meta.get("height") or CANVAS_SIZE)
        offset = (CANVAS_SIZE - height) // 2
        text = poi_path.read_text(encoding="utf-8", errors="ignore")
        match = re.search(r'"(H4sI[A-Za-z0-9+/=]+)"', text)
        if not match:
            regions_out[region] = []
            continue
        payload = json.loads(gzip.decompress(base64.b64decode(match.group(1))))
        points = []
        for point in payload.get("points", []):
            if not isinstance(point, dict) or point.get("categoryLabel") not in BEACON_LABELS:
                continue
            raw = point.get("raw")
            loc = point.get("map")
            if not isinstance(raw, dict) or not raw.get("expandId") or not isinstance(loc, dict):
                continue
            lng, lat = loc.get("lng"), loc.get("lat")
            if not isinstance(lng, (int, float)) or not isinstance(lat, (int, float)):
                continue
            x, y = round(lng + offset, 1), round(height - lat + offset, 1)
            if 0 <= x < CANVAS_SIZE and 0 <= y < CANVAS_SIZE:
                points.append({
                    "name": point.get("displayName") or "传送点",
                    "category": point.get("categoryLabel"),
                    "x": x,
                    "y": y,
                })
        regions_out[region] = points
    return {
        "version": 1,
        "coordinate_space": "map_pixels",
        "canvas_size": CANVAS_SIZE,
        "origin": "top_left",
        "regions": regions_out,
    }


def _stitch_bwiki_tiles(tile_url_tpl: str, zoom: int = 6) -> Image.Image:
    """Download BWIKI OSS tiles at zoom=6 (16x16 x 256px = 4096x4096) and stitch into a full canvas."""
    grid = 1 << (zoom - 2)  # zoom=6 -> 16x16 tiles = 4096x4096
    tile_sz = 256
    canvas = Image.new("RGB", (grid * tile_sz, grid * tile_sz), (0, 0, 0))
    coords = [(tx, ty) for ty in range(grid) for tx in range(grid)]

    def _grab(pos: tuple[int, int]):
        tx, ty = pos
        url = tile_url_tpl.replace("{z}", str(zoom)).replace("{x}", str(tx)).replace("{y}", str(ty))
        try:
            blob = http_get_bytes(url, timeout=15)
            return tx, ty, Image.open(io.BytesIO(blob)).convert("RGB")
        except Exception:
            return tx, ty, None

    with ThreadPoolExecutor(max_workers=12) as pool:
        for tx, ty, img in pool.map(_grab, coords):
            if img is not None:
                canvas.paste(img, (tx * tile_sz, ty * tile_sz))
    return canvas


def build_webp_pyramid_online(registry: dict) -> None:
    overview_dir = PUBLIC_ASSETS / "overview"
    tiles_root = PUBLIC_ASSETS / "tiles"
    overview_dir.mkdir(parents=True, exist_ok=True)
    tiles_root.mkdir(parents=True, exist_ok=True)
    ENGINE_MAPS.mkdir(parents=True, exist_ok=True)

    for tc_key, meta in (registry.get("maps") or {}).items():
        region = TC_TO_REGION.get(tc_key, tc_key)
        bwiki = meta.get("bwiki") or {}
        if bwiki.get("tileUrl"):
            print(f"[SYNC] 正在拉取 {meta.get('name', region)} 瓦片底图...")
            hd_img = _stitch_bwiki_tiles(bwiki["tileUrl"], zoom=6)
        elif meta.get("image"):
            print(f"[SYNC] 正在拉取 {meta.get('name', region)} 原生底图...")
            raw = http_get_bytes(urljoin(INTERACTIVE_MAP_URL, meta["image"]), timeout=25)
            native_img = Image.open(io.BytesIO(raw)).convert("RGB")
            hd_img = Image.new("RGB", (4096, 4096), (0, 0, 0))
            scaled = native_img.resize((1024, 1024), Image.Resampling.LANCZOS)
            hd_img.paste(scaled, (1536, 1536))
        else:
            print(f"[WARN] {tc_key} 无可用底图链接，跳过")
            continue

        d8_img = hd_img.resize((1024, 1024), Image.Resampling.LANCZOS)
        d8_img.save(ENGINE_MAPS / f"{region}_z7_d8.png")
        d8_img.save(overview_dir / f"{region}.webp", "WEBP", quality=86, method=4)
        hd_img.convert("L").save(ENGINE_MAPS / f"{region}_z7_d2.jpg", quality=96)

        region_tile_dir = tiles_root / region
        region_tile_dir.mkdir(parents=True, exist_ok=True)
        present_tiles = []
        w, h = hd_img.size
        tile_w, tile_h = w // GRID_COUNT, h // GRID_COUNT
        for ty in range(GRID_COUNT):
            for tx in range(GRID_COUNT):
                crop = hd_img.crop((tx * tile_w, ty * tile_h, (tx + 1) * tile_w, (ty + 1) * tile_h))
                if all(hi <= 8 for _, hi in crop.getextrema()):
                    continue
                crop.save(region_tile_dir / f"{tx}_{ty}.webp", "WEBP", quality=88, method=4)
                present_tiles.append([tx, ty])

        manifest = {
            "region": region,
            "canvasSize": CANVAS_SIZE,
            "gridCount": GRID_COUNT,
            "tilePixelSize": tile_w,
            "presentTiles": present_tiles,
        }
        (region_tile_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )
        print(f"[OK] {region}: {len(present_tiles)}/{GRID_COUNT * GRID_COUNT} WebP tiles generated")


def main() -> None:
    parser = argparse.ArgumentParser(description="从星原档案室同步地图底图与传送点")
    parser.add_argument("--poi-only", action="store_true", help="仅同步传送点 POI，不重新切底图瓦片")
    args = parser.parse_args()

    registry = fetch_regional_registry()
    poi_files = sync_poi_files(registry, refresh=True)
    PUBLIC_ASSETS.mkdir(parents=True, exist_ok=True)
    teleports = extract_teleports_from_registry(registry, poi_files)
    (PUBLIC_ASSETS / "teleports.json").write_text(
        json.dumps(teleports, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("[OK] Extracted teleports.json:", {r: len(pts) for r, pts in teleports["regions"].items()})
    if not args.poi_only:
        build_webp_pyramid_online(registry)


if __name__ == "__main__":
    main()
