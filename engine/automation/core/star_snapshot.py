"""Compose a dated star-discovery map snapshot with Pillow (offline)."""

from __future__ import annotations

from datetime import datetime, timedelta
import math
import os
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont

from .star_markers import game_day_for, is_minimap_copy, parse_wall_time, wall_iso, wall_now

REPO_ROOT = Path(__file__).resolve().parents[3]
REGION_LABELS = {"xysg": "新芽山谷", "fls": "弗利斯城邦", "xll": "夏露露村"}
REGION_LABELS_EN = {"xysg": "Xinyagu Valley", "fls": "Flis City-State", "xll": "Xialulu Village"}
FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    Path(r"C:\Windows\Fonts\msyhbd.ttc"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
)


def _custom_snapshot_dir_from_db(db_path: Path | str | None = None) -> Path | None:
    import sqlite3
    candidates: list[Path] = []
    if db_path:
        candidates.append(Path(db_path))
    base = os.environ.get("APPDATA") or str(Path.home())
    candidates.append(Path(base) / "com.aptools.desktop" / "aptools.db")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            conn = sqlite3.connect(str(path), timeout=2.0)
            try:
                row = conn.execute("SELECT value_json FROM kv_settings WHERE key = 'star_snapshot_dir'").fetchone()
            finally:
                conn.close()
            if row and row[0]:
                import json
                raw = json.loads(row[0])
                text = raw.get("path") if isinstance(raw, dict) else (raw if isinstance(raw, str) else "")
                if isinstance(text, str) and text.strip():
                    return Path(text.strip())
        except Exception:
            continue
    return None


def default_snapshot_dir(db_path: Path | str | None = None) -> Path:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        if db_path:
            custom = _custom_snapshot_dir_from_db(db_path)
            if custom is not None:
                return custom
        import tempfile
        return Path(tempfile.gettempdir()) / "aptools_pytest_snapshots"
    custom = _custom_snapshot_dir_from_db(db_path)
    if custom is not None:
        return custom
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "com.aptools.desktop" / "star_snapshots"


def _load_font(size: int) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, bool]:
    for path in FONT_CANDIDATES:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size), True
            except Exception:
                continue
    try:
        return ImageFont.truetype("arial.ttf", size=size), False
    except Exception:
        return ImageFont.load_default(), False


def _load_base_map(region: str, size: int) -> Image.Image:
    candidates = (
        REPO_ROOT / "public" / "map-assets" / "overview" / f"{region}.webp",
        REPO_ROOT / "engine" / "maps_cache" / f"{region}_z7_d8.png",
    )
    for path in candidates:
        if not path.is_file():
            continue
        try:
            with Image.open(path) as src:
                return src.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            continue
    # Missing base map must not crash a long run: fall back to a readable grid canvas.
    fallback = Image.new("RGB", (size, size), (16, 22, 34))
    draw = ImageDraw.Draw(fallback)
    step = size // 8
    for i in range(1, 8):
        draw.line([(i * step, 0), (i * step, size)], fill=(34, 46, 66), width=2)
        draw.line([(0, i * step), (size, i * step)], fill=(34, 46, 66), width=2)
    return fallback


def _valid_points(points: Iterable[Any] | None) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for point in points or []:
        try:
            if isinstance(point, dict):
                x, y = float(point.get("x")), float(point.get("y"))
            else:
                x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            out.append((x, y))
    return out


def _draw_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, outer: float, fill: tuple[int, ...]) -> None:
    inner = outer * 0.44
    pts: list[tuple[float, float]] = []
    for i in range(10):
        radius = outer if i % 2 == 0 else inner
        angle = -math.pi / 2 + i * math.pi / 5
        pts.append((cx + math.cos(angle) * radius, cy + math.sin(angle) * radius))
    draw.polygon(pts, fill=fill)


def _draw_marker(overlay: ImageDraw.ImageDraw, icon: Image.Image | None, x: float, y: float, size: int) -> None:
    cx = max(0.0, min(float(size), x))
    cy = max(0.0, min(float(size), y))
    overlay.ellipse((cx - 58, cy - 58, cx + 58, cy + 58), fill=(176, 132, 255, 70))
    overlay.ellipse((cx - 38, cy - 38, cx + 38, cy + 38), fill=(245, 196, 81, 55), outline=(245, 196, 81, 235), width=5)
    overlay.ellipse((cx - 26, cy - 26, cx + 26, cy + 26), fill=(42, 26, 74, 225), outline=(202, 166, 255, 255), width=3)
    if icon is not None:
        return
    _draw_star(overlay, cx, cy, 21, (252, 214, 112, 255))


def _load_marker_icon() -> Image.Image | None:
    path = REPO_ROOT / "engine" / "markers" / "rare-starcolor-lavender.png"
    if not path.is_file():
        return None
    try:
        with Image.open(path) as src:
            icon = src.convert("RGBA")
            icon.thumbnail((48, 48), Image.Resampling.LANCZOS)
            return icon
    except Exception:
        return None


def _draw_banner(draw: ImageDraw.ImageDraw, font: ImageFont.ImageFont, text: str, x: int, y: int, color: tuple[int, int, int]) -> None:
    box = draw.textbbox((0, 0), text, font=font)
    width, height = max(1, box[2] - box[0]), max(1, box[3] - box[1])
    draw.rounded_rectangle((x - 16, y - 12, x + width + 16, y + height + 16), radius=10, fill=(10, 14, 26, 196))
    draw.text((x, y), text, font=font, fill=color)


def create_star_snapshot(
    region: str,
    markers: Iterable[dict[str, Any]] | None = None,
    *,
    track: Iterable[Any] | None = None,
    game_day: str | None = None,
    route_name: str = "",
    output_dir: Path | str | None = None,
    now: datetime | None = None,
    size: int = 2048,
) -> dict[str, Any]:
    """Render the dated snapshot PNG and return camelCase metadata for the host."""
    region = str(region or "unknown")
    when = parse_wall_time(now) if now is not None else wall_now()
    local_when = when.astimezone() if now is not None and when.tzinfo else datetime.now()
    day = game_day or game_day_for(when)
    normalized: list[dict[str, Any]] = []
    for marker in markers or []:
        mx = marker.get("mapX", marker.get("x"))
        my = marker.get("mapY", marker.get("y"))
        try:
            fx, fy = float(mx), float(my)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fx) and math.isfinite(fy):
            normalized.append({**marker, "x": fx, "y": fy})
    base = _load_base_map(region, size)
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    scale = size / 8192.0

    points = [(x * scale, y * scale) for x, y in _valid_points(track)]
    if len(points) >= 2:
        odraw.line(points, fill=(96, 165, 250, 185), width=6, joint="curve")
        odraw.line(points, fill=(224, 242, 254, 210), width=2, joint="curve")

    icon = _load_marker_icon()
    for marker in normalized:
        _draw_marker(odraw, icon, marker["x"] * scale, marker["y"] * scale, size)
    composed = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    if icon is not None:
        for marker in normalized:
            cx, cy = marker["x"] * scale, marker["y"] * scale
            composed.paste(icon, (int(cx - icon.width / 2), int(cy - icon.height / 2)), icon)

    font_title, has_cjk = _load_font(44)
    font_sub, _ = _load_font(26)
    draw = ImageDraw.Draw(composed, "RGBA")
    region_label = REGION_LABELS.get(region, region) if has_cjk else REGION_LABELS_EN.get(region, region)
    if has_cjk:
        title = f"{day} · {region_label} · 发现 {len(normalized)} 处星彩"
        sub = f"生成时间 {local_when.strftime('%Y-%m-%d %H:%M:%S')}"
        if route_name:
            sub += f" · 路线 {route_name}"
    else:
        title = f"{day} · {region_label} · {len(normalized)} star find(s)"
        sub = f"Generated {local_when.strftime('%Y-%m-%d %H:%M:%S')}"
        if route_name:
            sub += f" · Route {route_name}"
    _draw_banner(draw, font_title, title, 34, 34, (255, 241, 196))
    _draw_banner(draw, font_sub, sub, 34, size - 78, (226, 232, 240))

    out_dir = Path(output_dir) if output_dir else default_snapshot_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    target: Path | None = None
    for offset in range(120):
        stamp = (local_when + timedelta(seconds=offset)).strftime("%H%M%S")
        candidate = out_dir / f"{day}_{region}_{stamp}.png"
        if not candidate.exists():
            target = candidate
            break
    if target is None:
        target = out_dir / f"{day}_{region}_{local_when.strftime('%H%M%S')}_{local_when.microsecond}.png"
    composed.save(target, format="PNG", optimize=True)
    return {
        "filePath": str(target),
        "gameDay": day,
        "region": region,
        "markerCount": len(normalized),
        "routeName": route_name,
        "createdAt": wall_iso(when),
    }


def save_run_snapshot(
    session: Any,
    task: Any = None,
    *,
    auto_save: bool = False,
    finished: bool = False,
    output_dir: Path | str | None = None,
    route_name: str = "",
    region: str = "",
) -> dict[str, Any] | None:
    """End-of-run helper used by the runner: save when markers exist or auto-save is on."""
    markers = list(getattr(session, "markers", []) or [])
    if not markers and not (finished and auto_save):
        return None
    route = getattr(task, "route", None)
    target_region = (getattr(session, "region", "") or getattr(route, "region", "") or region or "xysg")
    target_name = (getattr(session, "route_name", "") or getattr(route, "name", "") or route_name)
    day = markers[-1].get("gameDay") if markers else None
    day = day or game_day_for(wall_now())
    track: list[tuple[float, float]] = []
    for waypoint in getattr(route, "waypoints", None) or []:
        x, y = getattr(waypoint, "x", None), getattr(waypoint, "y", None)
        if isinstance(waypoint, (tuple, list)) and len(waypoint) >= 2:
            x, y = waypoint[0], waypoint[1]
        if x is not None and y is not None:
            track.append((float(x), float(y)))
    return create_star_snapshot(
        target_region, markers, track=track, game_day=day, route_name=target_name,
        output_dir=output_dir,
    )


def save_shiny_capture_screenshot(
    frame_bgr: Any,
    *,
    region: str = "",
    route_name: str = "",
    game_day: str | None = None,
    output_dir: Path | str | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Save the full-resolution game frame when a shiny marker appears for the star calendar."""
    if frame_bgr is None or not hasattr(frame_bgr, "shape") or getattr(frame_bgr, "size", 0) == 0:
        return None
    region = str(region or "xysg")
    when = parse_wall_time(now) if now is not None else wall_now()
    local_when = when.astimezone() if now is not None and when.tzinfo else datetime.now()
    day = game_day or game_day_for(when)
    arr = frame_bgr[:, :, :3] if frame_bgr.ndim == 3 and frame_bgr.shape[2] >= 3 else frame_bgr
    if arr.ndim != 3 or arr.shape[2] < 3:
        return None
    # Convert OpenCV BGR to RGB without mutating the shared frame buffer.
    rgb = arr[:, :, ::-1].copy()
    image = Image.fromarray(rgb, mode="RGB")
    out_dir = Path(output_dir) if output_dir else default_snapshot_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    target: Path | None = None
    for offset in range(120):
        stamp = (local_when + timedelta(seconds=offset)).strftime("%H%M%S")
        candidate = out_dir / f"{day}_{region}_{stamp}_shiny.png"
        if not candidate.exists():
            target = candidate
            break
    if target is None:
        target = out_dir / f"{day}_{region}_{local_when.strftime('%H%M%S')}_{local_when.microsecond}_shiny.png"
    image.save(target, format="PNG", optimize=True)
    label = f"{route_name} · 闪光实机全图" if route_name else "闪光实机全图"
    return {
        "filePath": str(target),
        "gameDay": day,
        "region": region,
        "markerCount": 1,
        "routeName": label,
        "createdAt": wall_iso(when),
    }


def save_shiny_evidence_crop(
    frame_bgr: Any,
    cx: float | None = None,
    cy: float | None = None,
    *,
    region: str = "",
    route_name: str = "",
    game_day: str | None = None,
    output_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    now: datetime | None = None,
    map_x: float | None = None,
    map_y: float | None = None,
) -> dict[str, Any] | None:
    """Keep the full game frame. Only the calendar preview and feedback sample are small."""
    if getattr(frame_bgr, "ndim", 0) != 3 or frame_bgr.shape[2] < 3 or not frame_bgr.size:
        return None
    arr = frame_bgr[:, :, :3]
    h, w = arr.shape[:2]
    has_point = (cx is not None and cy is not None and math.isfinite(float(cx))
                 and math.isfinite(float(cy)) and 0 <= float(cx) < w and 0 <= float(cy) < h)
    if has_point and is_minimap_copy(arr, cx, cy):
        return None
    center_x = min(w-1, round(float(cx))) if has_point else w // 2
    center_y = min(h-1, round(float(cy))) if has_point else h // 2
    import cv2
    image = Image.fromarray(cv2.cvtColor(arr, cv2.COLOR_BGR2RGB))
    if has_point:
        draw = ImageDraw.Draw(image)
        r = max(18, round(h * .026))
        pen = max(2, round(h * .0035))
        for radius, color, width in ((r+2, (52,36,9), pen+4), (r, (255,224,138), pen)):
            draw.ellipse((center_x-radius, center_y-radius, center_x+radius, center_y+radius),
                         outline=color, width=width)

    region = str(region or "xysg")
    when = parse_wall_time(now) if now is not None else wall_now()
    local_when = when.astimezone() if now is not None and when.tzinfo else datetime.now()
    day = game_day or game_day_for(when)
    root_dir = Path(output_dir) if output_dir else default_snapshot_dir(db_path)
    day_dir = root_dir / day
    day_dir.mkdir(parents=True, exist_ok=True)
    target: Path | None = None
    for offset in range(120):
        stamp = (local_when + timedelta(seconds=offset)).strftime("%H%M%S")
        candidate = day_dir / f"{day}_{region}_{stamp}_evidence.png"
        if not candidate.exists():
            target = candidate
            break
    if target is None:
        target = day_dir / f"{day}_{region}_{local_when.strftime('%H%M%S')}_{local_when.microsecond}_evidence.png"
    image.save(target, format="PNG", compress_level=1)
    try:
        image.thumbnail((512, 320), Image.Resampling.BILINEAR)
        image.save(target.with_suffix(".thumb.png"), format="PNG", compress_level=1)
    except OSError:
        pass  # Old snapshots and missing previews fall back to the full image.
    # Also persist a clean un-ringed 64x64 target patch + normalized screen/map metadata
    # so marking this snapshot as a false positive gives the reinforcement guard exact data.
    try:
        import json as _json
        if not has_point:
            raise ValueError("no target to sample")
        p_half = 32
        px0 = max(0, min(w - 2 * p_half, center_x - p_half))
        py0 = max(0, min(h - 2 * p_half, center_y - p_half))
        px1 = min(w, px0 + 2 * p_half)
        py1 = min(h, py0 + 2 * p_half)
        raw_patch = Image.fromarray(arr[py0:py1, px0:px1, ::-1].copy(), mode="RGB")
        raw_patch.save(target.with_suffix(".raw.png"), format="PNG", optimize=True)
        meta = {
            "cx": center_x,
            "cy": center_y,
            "frameW": w,
            "frameH": h,
            "nx": round(center_x / max(1.0, float(w)), 4),
            "ny": round(center_y / max(1.0, float(h)), 4),
            "region": region,
            "mapX": float(map_x) if map_x is not None and math.isfinite(float(map_x)) else None,
            "mapY": float(map_y) if map_y is not None and math.isfinite(float(map_y)) else None,
        }
        target.with_suffix(".meta.json").write_text(_json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    label = f"{route_name} · 星彩证据截图" if route_name else "星彩证据截图"
    return {
        "filePath": str(target),
        "gameDay": day,
        "region": region,
        "markerCount": 1,
        "routeName": label,
        "createdAt": wall_iso(when),
    }
