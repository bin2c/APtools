"""Refresh public wiki data into the per-user cache. Never overwrite bundled or account data."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ARCHIVE = "https://promilia.wiki"
BWIKI = "https://wiki.biligame.com/ap/api.php"
REGIONS = {"新芽山谷": "xysg", "弗利斯城邦": "fls", "弗利斯": "fls", "夏露露村": "xll"}
SCOPES = {"character": ("hero", "soulessence"), "equipment": ("equipment",), "kibo": ("pet",)}


def allowed_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    return (parsed.scheme == "https" and parsed.port in (None, 443)
            and parsed.username is None and parsed.password is None
            and (host in ("promilia.wiki", "wiki.biligame.com", "patchwiki.biligame.com")
                 or host.endswith(".hdslb.com")))


class WikiRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise ValueError("资料站重定向至未配置的网址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_url(url: str, limit: int = 18_000_000) -> bytes:
    if not allowed_url(url):
        raise ValueError("无效资料站网址")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (APtools Wiki Data)", "Accept": "*/*"})
    with build_opener(WikiRedirect()).open(request, timeout=12) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("资料文件超过大小限制")
    return data


def read_json(url: str) -> dict:
    raw = read_url(url)
    if raw.startswith(b"\x1f\x8b"):
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(18_000_001)
        if len(raw) > 18_000_000:
            raise ValueError("解压后的资料文件超过大小限制")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("资料格式无效")
    return data


def catalog(module: str) -> list[dict]:
    def checked(url: str) -> list[dict]:
        data = read_json(url)
        rows = data.get("items")
        if data.get("module") != module or not isinstance(rows, list) or not rows:
            raise ValueError(f"{module} 目录无有效条目")
        return [x for x in rows if isinstance(x, dict) and
                re.fullmatch(r"\d{4,12}", str(x.get("id", ""))) and x.get("title")]
    try:
        rows = checked(f"{ARCHIVE}/content/v2/catalogs/{module}.json.gz")
        if not rows:
            raise ValueError(f"{module} 目录无有效条目")
        return rows
    except (OSError, ValueError):
        page = read_url(f"{ARCHIVE}/{module}").decode("utf-8", "replace")
        match = re.search(r"/assets/json/[a-f0-9]+\.json\.gz", page)
        if not match:
            raise
        rows = checked(urljoin(ARCHIVE, match.group()))
        if not rows:
            raise ValueError(f"{module} 目录无有效条目")
        return rows


def local_json(path: Path | None) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, value: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def raster_ext(blob: bytes) -> str:
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if blob.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if blob.startswith(b"RIFF") and blob[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("远端资源不是受支持的图片")


def bwiki_image(module: str, item: dict) -> str | None:
    item_id = item["id"]
    alt = str((item.get("image") or {}).get("alt", "")).strip()
    variants = {
        "hero": f"Tex icon hero l {item_id}.png",
        "pet": f"Tex icon pet {item_id}.png",
    }
    exact_name = variants.get(module)
    if not exact_name and re.fullmatch(r"tex_icon_(?:equipment_item|soulessence|soul)_[A-Za-z0-9_]+\.png", alt, re.I):
        exact_name = alt.replace("_", " ")
    if not exact_name:
        return None
    params = urlencode({"action": "query", "prop": "imageinfo", "iiprop": "url",
                        "iiurlwidth": 360, "redirects": 1, "format": "json", "titles": "File:" + exact_name})
    pages = read_json(f"{BWIKI}?{params}").get("query", {}).get("pages", {})
    for page in pages.values():
        for info in page.get("imageinfo", []):
            url = info.get("thumburl") or info.get("url")
            if url and allowed_url(url):
                return url
    return None


def store_image(root: Path, url: str, version: str = "") -> str:
    import tempfile
    key = sha256(f"{url}|{version}".encode()).hexdigest()
    for ext in (".png", ".webp", ".jpg"):
        name = key + ext
        if (root / name).is_file():
            return name
    blob = read_url(url, 5_000_000)
    name = key + raster_ext(blob)
    # Several equipment rows can share an icon.
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as temp:
        temp.write(blob)
        temp_path = Path(temp.name)
    try:
        temp_path.replace(root / name)
    finally:
        temp_path.unlink(missing_ok=True)
    return name


def cache_image(root: Path, module: str, item: dict) -> tuple[str | None, str | None]:
    def archive_image(image: dict) -> str | None:
        if not image.get("url"):
            return None
        version = str(image.get("sha256") or image.get("sourcePackageVersion") or image.get("source") or "")
        return store_image(root, urljoin(ARCHIVE, image["url"]), version)

    try:
        if cached := archive_image(item.get("image") or {}):
            return cached, "archive"
    except (OSError, ValueError):
        pass
    try:
        detail = read_json(f"{ARCHIVE}/content/v2/details/{module}/{item['id']}.json.gz")
        if cached := archive_image(detail.get("image") or {}):
            return cached, "archive"
    except (OSError, ValueError):
        pass
    try:
        if url := bwiki_image(module, item):
            return store_image(root, url), "bwiki"
    except (OSError, ValueError):
        pass
    return None, None

def guide_details(item: dict) -> dict:
    url = f"{ARCHIVE}/content/v2/details/hero/{item['id']}.json.gz"
    data = read_json(url)
    rec = data.get("recommendations") or {}
    souls = rec.get("souls") or {}
    return {
        "skills": [s["title"] for s in data.get("skills", []) if s.get("title")],
        "fixedPet": (rec.get("fixedPet") or {}).get("name"),
        "team": [f["name"] for f in rec.get("formation") or [] if f.get("name")],
        "souls": [s["name"] for group in ("core", "alternatives") for s in souls.get(group) or [] if s.get("name")],
        "gear": [{"name": case.get("name") or "", "items": [
            {"slot": i.get("slot") or "", "name": i["name"]}
            for i in case.get("items") or [] if i.get("name")
        ]} for case in rec.get("gear") or []],
    }


def compact_row(item: dict, module: str) -> dict:
    return {
        "id": item["id"], "name": item["title"], "category": item.get("category", ""),
        "subtitle": item.get("subtitle") or "",
        "url": f"{ARCHIVE}/{module}/{item['id']}",
        "facets": item.get("facets") or {},
    }


def codex_number(raw: str) -> str:
    compact = re.sub(r"^NO\.?\s*", "", str(raw).strip(), flags=re.I).upper()
    match = re.fullmatch(r"0*(\d+)([A-Z]?)", compact)
    return f"NO.{int(match[1])}{match[2]}" if match else ""


def kibo_baseline(bundled: dict, cached: dict) -> dict:
    previous = {item["id"]: item for item in cached.get("items", [])}
    aliases = {codex_number(item.get("codexNo", "")): item["id"] for item in previous.values()
               if codex_number(item.get("codexNo", ""))}
    for item in bundled.get("items", []):
        key = item["id"] if item["id"] in previous else aliases.get(
            codex_number(item.get("codexNo", "")), item["id"]
        )
        previous[key] = {**previous.get(key, {}), **item, "id": key}
    return {**cached, **bundled, "items": list(previous.values())}


def merge_kibos(old: dict, primary: list[dict], rows: list[dict], today: str) -> dict:
    by_id = {item["id"]: dict(item) for item in old.get("items", [])}
    by_code = {codex_number(item.get("codexNo", "")): item["id"] for item in by_id.values()
               if codex_number(item.get("codexNo", ""))}
    images = {row["id"]: row for row in rows}
    for item in primary:
        code = codex_number(item.get("iconographyNumber", ""))
        key = item["id"] if item["id"] in by_id else by_code.get(code, item["id"])
        previous = by_id.get(key) or {}
        facets = item.get("facets") or {}
        regions = list(dict.fromkeys([*previous.get("regions", []),
                                     *(REGIONS[r] for r in facets.get("捕捉地图", []) if r in REGIONS)]))
        spawns = previous.get("spawns", [])
        entry = {
            **previous, "id": key, "name": item["title"], "elements": facets.get("元素") or previous.get("elements", []),
            "isBoss": previous.get("isBoss", False), "conditions": previous.get("conditions", []),
            "regions": regions, "spawns": spawns, "spawnCount": len(spawns),
            "maxStarLevel": previous.get("maxStarLevel", 5),
            "wikiUrl": f"{ARCHIVE}/pet/{item['id']}",
        }
        if code:
            entry["codexNo"] = previous.get("codexNo") or code
        if image := images.get(item["id"], {}).get("image"):
            entry["wikiImage"] = image
        by_id[key] = entry
        if code:
            by_code[code] = key
    return {**old, "updatedAt": today, "totalSpecies": len(by_id), "items": list(by_id.values())}


def run(scope: str, out: Path, bundled_kibo: Path | None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    root = out / "images"
    root.mkdir(exist_ok=True)
    previous = local_json(out / f"{scope}.json")
    data = {**previous.get("sections", {})}
    warnings = []
    today = datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated = []
    counts = {"images": 0, "fallbackImages": 0, "missingImages": 0}
    pet_catalog = None
    for module in SCOPES[scope]:
        try:
            primary = catalog(module)
        except (OSError, ValueError) as exc:
            warnings.append(f"{module} 目录读取失败：{exc}")
            continue
        old_rows = {row["id"]: row for row in data.get(module, [])}

        def enrich(item: dict) -> tuple[dict, str | None, bool]:
            row = {**old_rows.get(item["id"], {}), **compact_row(item, module)}
            detail_failed = False
            if module == "hero":
                try:
                    row["guide"] = guide_details(item)
                except (OSError, ValueError):
                    detail_failed = True
            image, source = cache_image(root, module, item)
            if image:
                row.update(image=image, imageSource=source)
            return row, source, detail_failed

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(enrich, primary))
        details_failed = 0
        for row, source, detail_failed in results:
            old_rows[row["id"]] = row
            counts["images"] += int(bool(source))
            counts["fallbackImages"] += int(source == "bwiki")
            counts["missingImages"] += int(not row.get("image"))
            details_failed += int(detail_failed)
        if details_failed:
            warnings.append(f"{details_failed} 个角色攻略保留旧资料")
        data[module] = list(old_rows.values())
        if module == "pet":
            baseline = kibo_baseline(local_json(bundled_kibo), local_json(out / "kibo-catalog.json"))
            pet_catalog = merge_kibos(baseline, primary, data[module], today)
        updated.append(module)

    if not updated:
        raise RuntimeError("；".join(warnings) or "没有可更新的目录")
    if pet_catalog is not None:
        write_json(out / "kibo-catalog.json", pet_catalog)
    write_json(out / f"{scope}.json", {"updatedAt": today, "sections": data})
    return {"modules": updated, "entries": sum(len(data[m]) for m in updated), **counts, "warnings": warnings}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", required=True, choices=SCOPES)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--bundled-kibo", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.scope, args.out, args.bundled_kibo), ensure_ascii=False))
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
