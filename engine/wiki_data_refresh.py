"""Refresh public wiki data into the per-user cache. Never overwrite bundled or account data."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import html as html_lib
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ARCHIVE = "https://promilia.wiki"
BWIKI = "https://wiki.biligame.com/ap/api.php"
REGIONS = {"新芽山谷": "xysg", "弗利斯城邦": "fls", "弗利斯": "fls", "夏露露村": "xll"}
SCOPES = {
    "character": ("hero", "soulessence"),
    "equipment": ("equipment",),
    "kibo": ("pet",),
    "mount": ("pet",),
    "map": ("map",),
    "events": ("events",),
}
MOUNT_MODE_NAMES = ("陆行", "飞行", "游泳")
SIZE_NORMALIZE = {"小": "小型", "中": "中型", "大": "大型", "超大": "超大型"}
MOUNT_EXTRA_ALIASES = {
    "500185": ["圣彩灵蝶"],
    "500360": ["夜幕"],
}


def allowed_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    return (parsed.scheme == "https" and parsed.port in (None, 443)
            and parsed.username is None and parsed.password is None
            and (host in ("promilia.wiki", "static.promilia.wiki", "wiki.biligame.com", "patchwiki.biligame.com")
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
        **({"equipmentDungeons": item["equipmentDungeons"]}
           if module == "equipment" and isinstance(item.get("equipmentDungeons"), list) else {}),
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


def _split_cn_list(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"[、,，/]", text or "") if x.strip()]


def _is_rideable_pet(item: dict) -> bool:
    ride = (item.get("facets") or {}).get("骑乘类型") or []
    if not ride:
        return False
    return any(str(r).strip() not in ("", "不可骑乘", "无") for r in ride)


def build_mount_entry(pet: dict, detail: dict) -> dict | None:
    """Extract a MountEntry compatible with public/mounts.json from promilia.wiki pet detail."""
    ecology = detail.get("petEcology") or {}
    mount = ecology.get("mount") or {}
    if not mount:
        return None
    attrs = {a.get("label"): a.get("value") for a in (detail.get("attributes") or []) if isinstance(a, dict)}
    acquisition = detail.get("petAcquisition") or {}
    display = mount.get("displaySpeed") or {}
    by_mode = display.get("byMode") or {}
    base_attr = display.get("baseAttribute")
    fallback_base = round(float(base_attr) / 100.0, 2) if base_attr else None

    modes: dict[str, dict] = {}
    for mode, value in by_mode.items():
        if not isinstance(value, dict):
            continue
        cruise = value.get("cruise")
        base = round(float(cruise) * 100.0, 2) if cruise is not None else fallback_base
        modes[mode] = {"min": value.get("min"), "max": value.get("max"), "base": base}
    if not modes and (display.get("min") is not None or display.get("max") is not None or fallback_base is not None):
        modes["滑翔"] = {"min": display.get("min"), "max": display.get("max"), "base": fallback_base}
    if not modes:
        return None

    run_s = modes.get("陆行", {}).get("base")
    fly_s = modes.get("飞行", {}).get("base")
    swim_s = modes.get("游泳", {}).get("base")
    glide_s = modes.get("滑翔", {}).get("base")
    moves = [m for m in MOUNT_MODE_NAMES if m in modes] or list(modes.keys())
    if glide_s is not None and fly_s is None:
        fly_s = glide_s

    evo_nodes = [
        {"id": n.get("id"), "name": n.get("name"), "stage": n.get("stage")}
        for n in ((acquisition.get("evolution") or {}).get("nodes") or [])
        if isinstance(n, dict)
    ]
    evolves_from = [
        {"name": x.get("name"), "level": x.get("requiredLevel")}
        for x in ((acquisition.get("evolvesFrom")) or (ecology.get("acquisition") or {}).get("evolvesFrom") or [])
        if isinstance(x, dict)
    ]
    if not evolves_from and evo_nodes:
        idx = next((i for i, n in enumerate(evo_nodes) if n.get("id") == detail.get("id")), None)
        if idx is not None and idx > 0:
            evolves_from = [{"name": evo_nodes[idx - 1].get("name"), "level": None}]

    sources = [
        {"kind": s.get("kind"), "title": s.get("title")}
        for s in (acquisition.get("sources") or [])
        if isinstance(s, dict) and s.get("kind")
    ]
    maps = list(dict.fromkeys(
        loc.get("mapName") for loc in (acquisition.get("locations") or [])
        if isinstance(loc, dict) and loc.get("mapName")
    ))
    traits = [
        {"name": t.get("title"), "desc": t.get("body")}
        for t in (detail.get("petTraits") or [])
        if isinstance(t, dict) and t.get("title")
    ]
    skill = None
    if isinstance(mount.get("skill"), dict) and mount["skill"].get("name"):
        skill = {"name": mount["skill"].get("name"), "desc": mount["skill"].get("description") or ""}

    speed_values = [
        v[k] for v in modes.values() for k in ("min", "max") if v.get(k) is not None
    ]
    pid = str(detail.get("id") or pet.get("id") or "")
    title = str(detail.get("title") or pet.get("title") or "")
    aliases = [n["name"] for n in evo_nodes if n.get("name") and n["name"] != title]
    aliases.extend(MOUNT_EXTRA_ALIASES.get(pid, []))

    no_text = str(attrs.get("图鉴编号") or pet.get("iconographyNumber") or "").replace("NO.", "").strip()
    m_no = re.match(r"(\d+)", no_text)
    no_val = int(m_no.group(1)) if m_no else None
    elems = (pet.get("facets") or {}).get("元素") or _split_cn_list(str(attrs.get("元素") or ""))

    return {
        "id": pid,
        "name": title,
        "no": no_val,
        "element": elems,
        "race": str(attrs.get("种族") or ""),
        "stage": str(attrs.get("阶段") or ""),
        "size": str(attrs.get("体型") or ""),
        "role": str(attrs.get("标签") or ""),
        "height": str(attrs.get("身高") or ""),
        "homestead": _split_cn_list(str(attrs.get("家园工种") or "")),
        "traits": traits,
        "moves": moves,
        "modes": modes,
        "run": run_s,
        "fly": fly_s,
        "swim": swim_s,
        "glide": glide_s,
        "speedMin": min(speed_values) if speed_values else None,
        "speedMax": max(speed_values) if speed_values else None,
        "fixed": bool(mount.get("fixedSpeed")),
        "skill": skill,
        "acquisition": {
            "catchable": bool((ecology.get("acquisition") or {}).get("catchable")),
            "maps": maps,
            "sources": sources,
            "evolvesFrom": evolves_from,
        },
        "evolution": evo_nodes,
        "aliases": list(dict.fromkeys(aliases)),
    }


def merge_mounts(baseline: dict, primary: list[dict], details_by_id: dict[str, dict], today: str) -> dict | None:
    mounts: list[dict] = []
    seen_ids: set[str] = set()
    for pet in primary:
        pid = str(pet.get("id") or "")
        detail = details_by_id.get(pid)
        if not detail:
            continue
        entry = build_mount_entry(pet, detail)
        if entry is not None:
            mounts.append(entry)
            seen_ids.add(pid)
    # Preserve any baseline mounts whose detail temporarily failed to fetch
    for old in baseline.get("mounts", []) if isinstance(baseline, dict) else []:
        if isinstance(old, dict) and str(old.get("id") or "") not in seen_ids:
            mounts.append(old)
    if not mounts:
        return None
    mounts.sort(key=lambda m: (-(m.get("speedMax") or 0), m.get("no") or 9999, m.get("name") or ""))
    return {
        "generatedAt": today,
        "source": "promilia.wiki（星原档案室 · 客户端详情实时同步）",
        "sourceUrl": f"{ARCHIVE}/pet",
        "clientVersion": str(baseline.get("clientVersion") or "live"),
        "speedNote": str(baseline.get("speedNote") or "Lv.1 / 饱腹充足面板值；野生抓捕随机 ×0.92~1.10（30 档）"),
        "ratioMin": baseline.get("ratioMin", 0.92),
        "ratioMax": baseline.get("ratioMax", 1.1),
        "bands": baseline.get("bands", 30),
        "baseSpeed": baseline.get("baseSpeed", 650),
        "mounts": mounts,
    }


def merge_homestead(baseline: dict, primary: list[dict], details_by_id: dict[str, dict], today: str) -> dict | None:
    """Merge live promilia.wiki petEcology (labor/talents/ranch) into homestead-kibos.json while keeping curves."""
    old_kibos = baseline.get("kibos", []) if isinstance(baseline, dict) else []
    by_id: dict[str, dict] = {}
    by_codex: dict[str, str] = {}
    for row in old_kibos:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or "")
        if rid:
            by_id[rid] = dict(row)
            cno = codex_number(row.get("codex", ""))
            if cno:
                by_codex[cno] = rid

    updated_any = False
    for pet in primary:
        pid = str(pet.get("id") or "")
        detail = details_by_id.get(pid)
        if not detail:
            continue
        ecology = detail.get("petEcology") or {}
        attrs = {a.get("label"): a.get("value") for a in (detail.get("attributes") or []) if isinstance(a, dict)}
        cno_norm = codex_number(pet.get("iconographyNumber") or attrs.get("图鉴编号") or "")
        key = pid if pid in by_id else by_codex.get(cno_norm, pid)
        prev = by_id.get(key) or {}

        scores: dict[str, int] = {}
        for lb in ecology.get("labor") or []:
            if isinstance(lb, dict) and lb.get("name") and lb.get("max") is not None:
                try:
                    scores[str(lb["name"])] = int(round(float(lb["max"])))
                except (TypeError, ValueError):
                    pass
        if not scores and prev.get("scores"):
            scores = dict(prev["scores"])

        talent_names = [
            str(t["name"]).strip()
            for t in (ecology.get("talentPools") or [])
            if isinstance(t, dict) and t.get("name")
        ]
        talents_str = " / ".join(dict.fromkeys(talent_names)) if talent_names else prev.get("talents")

        ranch_parts = []
        for r in ecology.get("ranch") or []:
            if isinstance(r, dict) and r.get("name"):
                sec = r.get("intervalSeconds")
                ranch_parts.append(f"{r['name']}({int(sec)}s)" if sec else str(r["name"]))
        product_str = " / ".join(ranch_parts) if ranch_parts else prev.get("product")

        raw_size = str(attrs.get("体型") or "").strip()
        norm_size = SIZE_NORMALIZE.get(raw_size, raw_size or prev.get("size"))
        elems = (pet.get("facets") or {}).get("元素") or _split_cn_list(str(attrs.get("元素") or ""))
        elem_str = "/".join(elems) if elems else prev.get("element")
        codex_plain = cno_norm.replace("NO.", "") if cno_norm else str(prev.get("codex") or "")

        by_id[key] = {
            "codex": codex_plain,
            "id": key,
            "name": str(detail.get("title") or pet.get("title") or prev.get("name") or ""),
            "element": elem_str,
            "race": str(attrs.get("种族") or prev.get("race") or ""),
            "stage": str(attrs.get("阶段") or prev.get("stage") or ""),
            "tier": prev.get("tier"),
            "evo": prev.get("evo"),
            "size": norm_size,
            "jobCount": len(scores),
            "jobSummary": " / ".join(f"{k} {v}" for k, v in scores.items()) if scores else prev.get("jobSummary"),
            "scores": scores,
            "talentCount": len(talent_names) if talent_names else prev.get("talentCount"),
            "talents": talents_str,
            "customNote": prev.get("customNote"),
            "product": product_str,
            "appetite": prev.get("appetite"),
            "speed": prev.get("speed"),
            "official": prev.get("official"),
        }
        updated_any = True

    if not updated_any or not by_id:
        return None
    kibos_sorted = sorted(
        by_id.values(),
        key=lambda r: (
            int(re.match(r"(\d+)", str(r.get("codex") or "9999")).group(1))
            if re.match(r"(\d+)", str(r.get("codex") or "")) else 9999,
            str(r.get("codex") or ""),
            str(r.get("name") or ""),
        ),
    )
    return {
        **baseline,
        "generatedAt": today,
        "source": "promilia.wiki（星原档案室实时同步）+ NGA bbs.nga.cn/read.php?tid=48013187 曲线",
        "kibos": kibos_sorted,
    }


def sync_map_registry(out: Path, today: str) -> dict:
    """Directly read promilia.wiki interactive-map registry & teleports (zero third-party map tool dependency)."""
    import base64
    index_url = f"{ARCHIVE}/interactive-map/index.html"
    html = read_url(index_url).decode("utf-8", "ignore")
    m = re.search(r'src="(js/regional-map-registry[^"]+\.js)"', html)
    if not m:
        raise RuntimeError("未找到星原档案室地图注册表")
    reg_js = read_url(urljoin(f"{ARCHIVE}/interactive-map/", m.group(1))).decode("utf-8", "ignore")
    jm = re.search(r"window\.PromiliaRegionalRegistry\s*=\s*(\{.*\})", reg_js, re.S)
    if not jm:
        raise RuntimeError("解析星原档案室地图注册表失败")
    registry = json.loads(jm.group(1).rstrip().rstrip(";"))
    tc_map = {"tc-100000": "xysg", "tc-101000": "fls", "tc-200000": "xll"}
    regions_out: dict[str, list[dict]] = {}
    map_list: list[dict] = []
    warnings: list[str] = []
    total_teleports = 0

    for tc_key, meta in (registry.get("maps") or {}).items():
        if not isinstance(meta, dict):
            continue
        region = tc_map.get(tc_key, tc_key)
        map_list.append({
            "id": tc_key,
            "region": region,
            "name": str(meta.get("name") or region),
            "width": int(meta.get("width") or 8192),
            "height": int(meta.get("height") or 8192),
            "sourcePackageVersion": str(meta.get("sourcePackageVersion") or ""),
            "tileVersion": str((meta.get("bwiki") or {}).get("tileVersion") or ""),
        })
        poi_url = (meta.get("officialData") or {}).get("url")
        if not poi_url or not allowed_url(poi_url):
            continue
        try:
            poi_txt = read_url(poi_url).decode("utf-8", "ignore")
            gm = re.search(r'"(H4sI[A-Za-z0-9+/=]+)"', poi_txt)
            if not gm:
                continue
            payload = json.loads(gzip.decompress(base64.b64decode(gm.group(1))))
            height = int(meta.get("height") or 8192)
            offset = (8192 - height) // 2
            pts = []
            for pt in payload.get("points", []):
                if not isinstance(pt, dict) or pt.get("categoryLabel") not in ("传送设施", "星脉节点"):
                    continue
                raw = pt.get("raw")
                loc = pt.get("map")
                if not isinstance(raw, dict) or not raw.get("expandId") or not isinstance(loc, dict):
                    continue
                lng, lat = loc.get("lng"), loc.get("lat")
                if not isinstance(lng, (int, float)) or not isinstance(lat, (int, float)):
                    continue
                x, y = round(lng + offset, 1), round(height - lat + offset, 1)
                if 0 <= x < 8192 and 0 <= y < 8192:
                    pts.append({"name": pt.get("displayName") or "传送点", "category": pt.get("categoryLabel"), "x": x, "y": y})
            regions_out[region] = pts
            total_teleports += len(pts)
        except (OSError, ValueError) as exc:
            warnings.append(f"{meta.get('name', tc_key)} 传送点同步失败：{exc}")

    write_json(out / "teleports.json", {
        "version": 1,
        "coordinate_space": "map_pixels",
        "canvas_size": 8192,
        "origin": "top_left",
        "updatedAt": today,
        "regions": regions_out,
    })
    write_json(out / "map.json", {
        "updatedAt": today,
        "maps": map_list,
        "teleportCount": total_teleports,
        "sections": {},
    })
    return {
        "modules": ["map"],
        "entries": len(map_list),
        "teleportEntries": total_teleports,
        "images": 0,
        "fallbackImages": 0,
        "missingImages": 0,
        "warnings": warnings,
    }


def _strip_html(raw: str) -> str:
    text = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def _normalize_event_iso(raw: str, *, is_end: bool = False) -> str:
    val = raw.strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})", val)
    if m:
        return f"{m.group(1)}T{m.group(2)}"
    m = re.match(r"^(\d{4}-\d{2}-\d{2})$", val)
    if m:
        return f"{m.group(1)}T{'03:59' if is_end else '00:00'}"
    return ""


def parse_events_page(page: str, today: str = "") -> dict:
    """Parse structured timed events & version metadata from promilia.wiki/events."""
    ver_num = "1.0"
    ver_name = "1.0 公测版本"
    m_ver = re.search(r"国服\s*(\d+\.\d+)\s*(公测|版本)", page)
    if m_ver:
        ver_num = m_ver.group(1)
        ver_name = f"{ver_num} {'公测版本' if m_ver.group(2) == '公测' else '版本'}"
    else:
        m_vol = re.search(r"VOL\.\s*(?:<!--.*?-->)?\s*(\d+\.\d+)", page)
        if m_vol:
            ver_num = m_vol.group(1)
            ver_name = f"{ver_num} 版本"

    events: list[dict] = []
    seen_ids: set[str] = set()
    for sec_m in re.finditer(r"<section[^>]*>(.*?)</section>", page, re.S):
        sec = sec_m.group(1)
        h2_m = re.search(r"<h2[^>]*>(.*?)</h2>", sec, re.S)
        h2 = _strip_html(h2_m.group(1)) if h2_m else ""
        if "观测" in h2:
            tag = "卡池"
        elif "限时玩法" in h2 or "版本" in h2:
            tag = "版本活动"
        else:
            tag = "限时活动"
        for art_m in re.finditer(r'<article[^>]*id="([^"]+)"[^>]*>(.*?)</article>', sec, re.S):
            aid, body = art_m.group(1).strip(), art_m.group(2)
            if not aid or aid in seen_ids:
                continue
            st_m = re.search(r'data-status="([^"]+)"', body)
            status = st_m.group(1) if st_m else ""
            if status in ("permanent", "teaser", "undated"):
                continue
            t_m = re.search(r"<h3[^>]*>(.*?)</h3>", body, re.S)
            name = _strip_html(t_m.group(1)) if t_m else ""
            if not name:
                continue
            times = re.findall(r'<time[^>]*dateTime="([^"]+)"', body)
            if len(times) < 2:
                continue
            start_iso = _normalize_event_iso(times[0], is_end=False)
            end_iso = _normalize_event_iso(times[1], is_end=True)
            if not start_iso or not end_iso:
                continue
            seen_ids.add(aid)
            events.append({
                "id": f"promilia-{aid}",
                "name": name,
                "tag": tag,
                "startIso": start_iso,
                "endIso": end_iso,
                "sourceLabel": "星原档案室 · 官方公告",
            })

    if not events:
        raise ValueError("未从星原档案室解析到有效活动列表")

    events.sort(key=lambda e: (e["endIso"], e["startIso"], e["name"]))

    # Infer version start/end from version/banner events
    version_events = [e for e in events if e["tag"] in ("版本活动", "卡池")]
    pool = version_events or events
    current_start = min(e["startIso"] for e in pool)
    current_end = max(e["endIso"] for e in pool)
    try:
        major, minor = (int(p) for p in ver_num.split(".")[:2])
        next_ver_name = f"{major}.{minor + 1} 版本"
    except ValueError:
        next_ver_name = "下一版本"
    next_start = f"{current_end[:10]}T10:00" if len(current_end) >= 10 else ""

    return {
        "currentVersionName": ver_name,
        "currentVersionStartIso": current_start,
        "currentVersionEndIso": current_end,
        "nextVersionName": next_ver_name,
        "nextVersionStartIso": next_start,
        "events": events,
        "fetchedAt": today or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def sync_game_events(out: Path, today: str) -> dict:
    page = read_url(f"{ARCHIVE}/events", limit=4_000_000).decode("utf-8", "replace")
    schedule = parse_events_page(page, today=today)
    write_json(out / "events.json", schedule)
    return schedule


def run(
    scope: str,
    out: Path,
    bundled_kibo: Path | None = None,
    bundled_homestead: Path | None = None,
    bundled_mounts: Path | None = None,
) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    root = out / "images"
    root.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if scope == "map":
        return sync_map_registry(out, today)
    if scope == "events":
        return sync_game_events(out, today)
    previous = local_json(out / f"{scope}.json")
    data = {**previous.get("sections", {})}
    warnings = []
    updated = []
    counts = {"images": 0, "fallbackImages": 0, "missingImages": 0}
    pet_catalog = None
    homestead_data = None
    mounts_data = None

    for module in SCOPES[scope]:
        try:
            primary = catalog(module)
        except (OSError, ValueError) as exc:
            warnings.append(f"{module} 目录读取失败：{exc}")
            continue
        old_rows = {row["id"]: row for row in data.get(module, [])}
        target_items = [it for it in primary if _is_rideable_pet(it)] if scope == "mount" else primary
        pet_details: dict[str, dict] = {}

        def enrich(item: dict) -> tuple[dict, str | None, bool, dict | None]:
            row = {**old_rows.get(item["id"], {}), **compact_row(item, module)}
            detail_failed = False
            pet_det = None
            if module == "hero":
                try:
                    row["guide"] = guide_details(item)
                except (OSError, ValueError):
                    detail_failed = True
            elif module == "pet":
                try:
                    pet_det = read_json(f"{ARCHIVE}/content/v2/details/pet/{item['id']}.json.gz")
                except (OSError, ValueError):
                    try:
                        pet_det = read_json(f"{ARCHIVE}/content/v2/details/pet/{item['id']}.json")
                    except (OSError, ValueError):
                        detail_failed = True
            if scope == "mount":
                return row, None, detail_failed, pet_det
            image, source = cache_image(root, module, item)
            if image:
                row.update(image=image, imageSource=source)
            return row, source, detail_failed, pet_det

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(enrich, target_items))
        details_failed = 0
        for row, source, detail_failed, pet_det in results:
            old_rows[row["id"]] = row
            if pet_det is not None:
                pet_details[row["id"]] = pet_det
            counts["images"] += int(bool(source))
            counts["fallbackImages"] += int(source == "bwiki")
            counts["missingImages"] += int(scope != "mount" and not row.get("image"))
            details_failed += int(detail_failed)
        if details_failed:
            label = "角色攻略" if module == "hero" else "奇波家园/坐骑详情"
            warnings.append(f"{details_failed} 条{label}保留旧资料")
        data[module] = list(old_rows.values())
        if module == "pet":
            if scope == "kibo":
                baseline = kibo_baseline(local_json(bundled_kibo), local_json(out / "kibo-catalog.json"))
                pet_catalog = merge_kibos(baseline, primary, data[module], today)
                home_base = local_json(out / "homestead-kibos.json") or local_json(bundled_homestead)
                if home_base:
                    homestead_data = merge_homestead(home_base, primary, pet_details, today)
            mount_base = local_json(out / "mounts.json") or local_json(bundled_mounts)
            mounts_data = merge_mounts(mount_base or {}, primary, pet_details, today)
        updated.append(module)

    if not updated:
        raise RuntimeError("；".join(warnings) or "没有可更新的目录")
    if pet_catalog is not None:
        write_json(out / "kibo-catalog.json", pet_catalog)
    if homestead_data is not None:
        write_json(out / "homestead-kibos.json", homestead_data)
    if mounts_data is not None:
        write_json(out / "mounts.json", mounts_data)
    write_json(out / f"{scope}.json", {"updatedAt": today, "sections": data})
    entry_count = (
        len(mounts_data["mounts"])
        if (scope == "mount" and mounts_data is not None)
        else sum(len(data[m]) for m in updated)
    )
    return {
        "modules": updated,
        "entries": entry_count,
        "homesteadEntries": len(homestead_data["kibos"]) if homestead_data else 0,
        "mountEntries": len(mounts_data["mounts"]) if mounts_data else 0,
        **counts,
        "warnings": warnings,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", required=True, choices=SCOPES)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--bundled-kibo", type=Path)
    parser.add_argument("--bundled-homestead", type=Path)
    parser.add_argument("--bundled-mounts", type=Path)
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                run(args.scope, args.out, args.bundled_kibo, args.bundled_homestead, args.bundled_mounts),
                ensure_ascii=False,
            )
        )
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
