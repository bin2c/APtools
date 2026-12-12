"""Build lightweight WebP offline tile pyramids, teleports.json, and tracking caches for APtools."""

import base64
import gzip
import json
import re
import shutil
import sys
from pathlib import Path
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_ASSETS = PROJECT_ROOT / "public" / "map-assets"
ENGINE_MAPS = PROJECT_ROOT / "engine" / "maps_cache"
ENGINE_MARKERS = PROJECT_ROOT / "engine" / "markers"

DEFAULT_SOURCE_MAPS = Path(r"D:\APbetterMap-v1.7.0-win64-full\APbetterMap\maps")
DEFAULT_SHINY_ASSETS = Path(r"G:\codex\ShinyHelper-public\assets")

REGIONS = ("xysg", "fls", "xll")
REGION_POI = {"xysg": "tc-100000.js", "fls": "tc-101000.js", "xll": "tc-200000.js"}
BEACON_LABELS = ("传送设施", "星脉节点")
CANVAS_SIZE = 8192
NATIVE_XLL_SIZE = 2048
GRID_COUNT = 8  # 8x8 tiles over 4096x4096 => 512x512 WebP tiles (each covers 1024x1024 in 8192 space)


def extract_teleports(maps_dir: Path) -> dict:
    regions_out: dict[str, list[dict]] = {}
    for region in REGIONS:
        poi_path = maps_dir / "poi" / REGION_POI[region]
        if not poi_path.is_file():
            regions_out[region] = []
            continue
        height = NATIVE_XLL_SIZE if region == "xll" else CANVAS_SIZE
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


def build_webp_pyramid(maps_dir: Path) -> None:
    overview_dir = PUBLIC_ASSETS / "overview"
    tiles_root = PUBLIC_ASSETS / "tiles"
    overview_dir.mkdir(parents=True, exist_ok=True)
    tiles_root.mkdir(parents=True, exist_ok=True)
    ENGINE_MAPS.mkdir(parents=True, exist_ok=True)

    for region in REGIONS:
        d2_path = maps_dir / "cache" / f"{region}_z7_d2.png"
        d8_path = maps_dir / "cache" / f"{region}_z7_d8.png"
        if not d2_path.is_file():
            print(f"[WARN] missing {d2_path}")
            continue

        # Copy d8 tracking cache for TerrainTracker sidecar
        if d8_path.is_file():
            shutil.copy2(d8_path, ENGINE_MAPS / f"{region}_z7_d8.png")
            with Image.open(d8_path) as ov_img:
                ov_img.convert("RGB").save(overview_dir / f"{region}.webp", "WEBP", quality=86, method=4)

        # Slice 4096x4096 d2 into 8x8 grid of 512x512 WebP tiles (skip pure black empty tiles)
        region_tile_dir = tiles_root / region
        region_tile_dir.mkdir(parents=True, exist_ok=True)
        present_tiles = []
        with Image.open(d2_path) as hd_img:
            hd_img.convert("L").save(ENGINE_MAPS / f"{region}_z7_d2.jpg", quality=96)
            rgb = hd_img.convert("RGB")
            w, h = rgb.size
            tile_w = w // GRID_COUNT
            tile_h = h // GRID_COUNT
            for ty in range(GRID_COUNT):
                for tx in range(GRID_COUNT):
                    crop = rgb.crop((tx * tile_w, ty * tile_h, (tx + 1) * tile_w, (ty + 1) * tile_h))
                    extrema = crop.getextrema()
                    # Skip completely dark empty border tiles
                    if all(hi <= 8 for _, hi in extrema):
                        continue
                    out_path = region_tile_dir / f"{tx}_{ty}.webp"
                    crop.save(out_path, "WEBP", quality=88, method=4)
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
        print(f"[OK] {region}: {len(present_tiles)}/{GRID_COUNT*GRID_COUNT} WebP tiles generated")


def copy_routes_and_markers(shiny_assets: Path) -> None:
    PUBLIC_ASSETS.mkdir(parents=True, exist_ok=True)
    scan_routes = shiny_assets / "scan-routes.json"
    if scan_routes.is_file():
        shutil.copy2(scan_routes, PUBLIC_ASSETS / "scan-routes.json")
        print(f"[OK] Copied scan-routes.json ({scan_routes.stat().st_size} bytes)")

    markers_src = shiny_assets / "markers"
    if markers_src.is_dir():
        ENGINE_MARKERS.mkdir(parents=True, exist_ok=True)
        for png in markers_src.glob("*.png"):
            shutil.copy2(png, ENGINE_MARKERS / png.name)
        print(f"[OK] Copied starcolor markers to {ENGINE_MARKERS}")


def main() -> None:
    maps_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SOURCE_MAPS
    shiny_assets = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_SHINY_ASSETS

    PUBLIC_ASSETS.mkdir(parents=True, exist_ok=True)
    teleports = extract_teleports(maps_dir)
    (PUBLIC_ASSETS / "teleports.json").write_text(
        json.dumps(teleports, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    counts = {r: len(pts) for r, pts in teleports["regions"].items()}
    print(f"[OK] Extracted teleports.json: {counts}")

    build_webp_pyramid(maps_dir)
    copy_routes_and_markers(shiny_assets)


if __name__ == "__main__":
    main()
