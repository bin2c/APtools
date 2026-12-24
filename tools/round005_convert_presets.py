"""Safe, repeatable AP-108/109 JSON-only preset audit converter.

Never executes meta.py/scripts, never extracts archives to disk.  It reads only
bounded JSON/JSONL members from the local source ZIPs, verifies projection
against the existing normalized presets and writes an independent manifest.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PRESET_DIR = ROOT / "engine" / "boss_presets"
CANVAS = 8192.0
TRANSFORMS = {
    "AP-108-1.0.0.zip": {"region": "xysg", "span": 2100.0, "offset": [11.0, -44.0], "rotation": 0.0},
    "AP-109-1.0.0.zip": {"region": "fls", "span": 2500.0, "offset": [600.0, 600.0], "rotation": 0.0},
}
ALLOWED = re.compile(r"^(manifest\.json|route\.json|subroutes/\d{4}/\d{4}\.jsonl)$")
MAX_MEMBERS = 2000
MAX_TOTAL_UNCOMPRESSED = 256 * 1024 * 1024
MAX_MEMBER_BYTES = 64 * 1024 * 1024


def project(world: list[float], meta: dict) -> tuple[float, float]:
    scale = CANVAS / meta["span"]
    theta = math.radians(meta["rotation"])
    dx, dz = float(world[0]) - meta["offset"][0], float(world[1]) - meta["offset"][1]
    return (CANVAS / 2 + scale * (math.cos(theta) * dx + math.sin(theta) * dz),
            CANVAS / 2 - scale * (math.cos(theta) * dz - math.sin(theta) * dx))


def safe_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    infos = archive.infolist()
    if len(infos) > MAX_MEMBERS:
        raise ValueError("压缩包成员数超过安全上限")
    total = 0
    allowed: dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        name = info.filename.replace("\\", "/")
        if info.is_dir() or not ALLOWED.match(name):
            continue
        if name.startswith("/") or ".." in name.split("/"):
            raise ValueError(f"非法压缩包路径: {name}")
        if info.file_size > MAX_MEMBER_BYTES:
            raise ValueError(f"压缩包成员大小超过上限: {name}")
        total += info.file_size
        if total > MAX_TOTAL_UNCOMPRESSED:
            raise ValueError("压缩包解压总大小超过安全上限")
        allowed[name] = info
    return allowed


def read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int = MAX_MEMBER_BYTES) -> bytes:
    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"成员读取超过上限: {info.filename}")
    return data


def load_existing_presets() -> dict[tuple[str, str], dict]:
    index = json.loads((PRESET_DIR / "index.json").read_text(encoding="utf-8-sig"))
    result: dict[tuple[str, str], dict] = {}
    for _name, key in index.items():
        data = json.loads((PRESET_DIR / f"{key}.json").read_text(encoding="utf-8-sig"))
        zip_name = Path(str(data.get("source", "")).replace("\\", "/")).name
        result[(zip_name, str(data.get("original", "")))] = {"key": key, **data}
    return result


def group_actions(key: str, rows: list[dict], land: int, region: str, transforms: dict) -> list[dict]:
    lifts: list[dict] = []
    for index, row in enumerate(rows):
        if len(row) >= 6 and row[5] not in (None, 0, "", False):
            duration = float(row[5])
            if duration <= 0:
                continue
            world = row[0]
            leg = 0 if land and index < land else (1 if land else 0)
            lifts.append({
                "index": index, "world": world, "duration": duration, "direction": "up" if int(row[4]) == 1 else "down",
                "leg": leg, "flying": bool(row[1]), "scene_index": index if bool(row[1]) and str(row[3] or "") else None,
            })
    groups: list[list[dict]] = []
    for item in lifts:
        if groups:
            prev = groups[-1][-1]
            same_dir = prev["direction"] == item["direction"] and prev["leg"] == item["leg"]
            contiguous = item["index"] <= prev["index"] + 2
            small_move = math.hypot(item["world"][0] - groups[-1][0]["world"][0],
                                    item["world"][1] - groups[-1][0]["world"][1]) <= 0.45
            if same_dir and contiguous and small_move:
                groups[-1].append(item)
                continue
        groups.append([item])
    actions: list[dict] = []
    for group in groups:
        first, last = group[0], group[-1]
        world_span = math.hypot(last["world"][0] - first["world"][0], last["world"][1] - first["world"][1])
        start_sample, end_sample = first["index"], last["index"]
        leg = int(first["leg"])
        after = min(end_sample + 1, land - 1 if land and leg == 0 else len(rows) - 1)
        duration = round(sum(item["duration"] for item in group), 4)
        drift = math.dist(rows[after][0][:2], first["world"][:2])
        stationary = world_span <= .45 and drift <= max(.45, .25 * duration)
        direction = first["direction"]
        actions.append({
            "action_id": f"{key}:r1:vround005-preset:leg{leg}:s{start_sample}_{end_sample}:{direction}:climb",
            "kind": "climb" if direction == "up" else "descend", "direction": direction,
            "duration": duration, "leg": leg,
            "sample_start": start_sample, "sample_end": end_sample, "mode": "hover" if stationary else "move",
            "key": "SPACE" if direction == "up" else "CTRL",
            "original_indices": [int(item["index"]) for item in group],
            "scene_indices": [int(item["scene_index"]) for item in group if item.get("scene_index") is not None],
            "scene_id": f"{key}:scene:{after}" if stationary else None,
            "verify": "scene" if stationary else "timer", "required": True,
        })
    return actions


def convert(source_dir: Path, output: Path, report: Path) -> dict:
    existing = load_existing_presets()
    manifest_routes: dict[str, dict] = {}
    report_rows: list[dict] = []
    total_samples = total_flying = total_scenes = total_lifts = 0
    total_duration = 0.0
    max_error = 0.0
    missing: list[dict] = []
    for zip_name, meta in TRANSFORMS.items():
        zip_path = source_dir / zip_name
        if not zip_path.is_file():
            raise FileNotFoundError(f"缺少源包: {zip_path}")
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        with zipfile.ZipFile(zip_path) as archive:
            members = safe_members(archive)
            route = json.loads(read_member(archive, members["route.json"]).decode("utf-8-sig"))
            for subroute in route.get("subroutes", []):
                sub_id = str(subroute.get("id", ""))
                original = str(subroute.get("name", ""))
                preset = existing.get((zip_name, original))
                if preset is None:
                    missing.append({"source_zip": zip_name, "subroute": sub_id, "name": original, "reason": "no_existing_preset"})
                    continue
                name_jsonl = next((n for n in members if n.startswith(f"subroutes/{sub_id}/") and n.endswith(".jsonl")), None)
                if name_jsonl is None:
                    missing.append({"source_zip": zip_name, "subroute": sub_id, "name": original, "reason": "missing_jsonl"})
                    continue
                lines = [line for line in read_member(archive, members[name_jsonl]).decode("utf-8-sig").splitlines() if line.strip()]
                if not lines:
                    continue
                header = json.loads(lines[0])
                rows = [json.loads(line) for line in lines[1:]]
                key = str(preset["key"])
                points = [list(project(row[0], meta)) for row in rows]
                expected_points = preset.get("points", [])
                errors = [math.hypot(a[0] - float(b[0]), a[1] - float(b[1])) for a, b in zip(points, expected_points)]
                route_error = max(errors) if errors and len(points) == len(expected_points) else 999.0
                max_error = max(max_error, route_error)
                flying_flags = [bool(row[1]) for row in rows]
                scene_count = sum(1 for row in rows if bool(row[1]) and len(row) >= 4 and bool(row[3]))
                lift_rows = [row for row in rows if len(row) >= 6 and row[5] not in (None, 0, "", False)]
                duration = sum(float(row[5]) for row in lift_rows)
                land = int(preset.get("land") or 0)
                actions = group_actions(key, rows, land, meta["region"], TRANSFORMS)
                manifest_routes[key] = {
                    "env": "round005-preset", "version": "round005-preset",
                    "route_id": f"boss_{key}", "preset_key": key, "name": str(preset.get("name", "")),
                    "original": original, "region": meta["region"], "source_zip": zip_name,
                    "source_sha256": digest, "source_member": name_jsonl,
                    "source_projection": {"span_world": meta["span"], "offset": meta["offset"],
                                          "rotation_deg": meta["rotation"], "canvas": 8192,
                                          "scale": CANVAS / meta["span"]},
                    "anchor": preset.get("anchor"), "land": land, "samples": len(rows),
                    "flying_samples": sum(flying_flags), "flight_scene_images": scene_count,
                    "scene_indices": [i for i, row in enumerate(rows) if bool(row[1]) and len(row) >= 4 and bool(row[3])],
                    "jump_records": sum(1 for row in rows if len(row) >= 3 and bool(row[2])),
                    "lift_records": len(lift_rows), "lift_duration_sec": round(duration, 6),
                    "max_projection_error_canvas": round(route_error, 6),
                    "actions": actions,
                    "missing": [] if scene_count else ["flight_scene_images_absent"],
                    "source_file_missing": False,
                }
                if not scene_count:
                    missing.append({"preset_key": key, "reason": "flight_scene_images_absent"})
                total_samples += len(rows); total_flying += sum(flying_flags); total_scenes += scene_count
                total_lifts += len(lift_rows); total_duration += duration
                report_rows.append({
                    "preset_key": key, "name": preset.get("name"), "original": original,
                    "source_zip": zip_name, "subroute": sub_id, "region": meta["region"],
                    "samples": len(rows), "flying_samples": sum(flying_flags),
                    "flight_scene_images": scene_count, "lift_records": len(lift_rows),
                    "lift_duration_sec": round(duration, 6), "action_groups": len(actions),
                    "max_projection_error_canvas": round(route_error, 6),
                    "anchor_id": str((preset.get("anchor") or {}).get("id", "")),
                    "start_name": str((preset.get("anchor") or {}).get("name", "")),
                })
    # Preserve existing non-source routes without overwriting the original preset files.
    for key in sorted(p for p in PRESET_DIR.glob("ap*.json")):
        key_str = key.stem
        if key_str not in manifest_routes:
            missing.append({"preset_key": key_str, "reason": "not_in_source_packages"})
    report_data = {
        "schema_version": 1, "source": "local AP-108/AP-109 JSON/JSONL only (no script execution)",
        "routes_count": len(manifest_routes), "samples": total_samples, "flying_samples": total_flying,
        "flight_scene_images": total_scenes, "lift_records": total_lifts,
        "lift_duration_sec": round(total_duration, 6), "max_projection_error_canvas": round(max_error, 6),
        "missing": missing, "rows": report_rows,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema_version": 1, "generated_by": "tools/round005_convert_presets.py",
               "source_is_local_only": True, "routes": manifest_routes}
    output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")
    csv_path = report.with_suffix(".csv")
    if report_rows:
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(report_rows[0].keys()))
            writer.writeheader(); writer.writerows(report_rows)
    if report_data["routes_count"] != 19 or total_samples != 1893 or total_lifts != 635 or abs(total_duration - 126.639) > 1e-3:
        raise ValueError(f"转换核对不通过: routes={report_data['routes_count']} samples={total_samples} lifts={total_lifts} duration={total_duration}")
    if max_error > 0.1:
        raise ValueError(f"投影误差超过 0.1: {max_error}")
    return report_data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="安全转换 AP-108/109 路线清单")
    parser.add_argument("--source-dir", required=True)
    parser.add_argument("--output", default=str(PRESET_DIR / "round005_actions.json"))
    parser.add_argument("--report", default=str(ROOT / ".ai_bridge/ROUND-005/evidence/phase-c/conversion_report.json"))
    args = parser.parse_args(argv)
    data = convert(Path(args.source_dir), Path(args.output), Path(args.report))
    print(json.dumps({k: data[k] for k in ("routes_count", "samples", "flying_samples", "flight_scene_images",
                                           "lift_records", "lift_duration_sec", "max_projection_error_canvas")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
