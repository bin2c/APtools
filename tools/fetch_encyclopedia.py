"""Build the bundled 万物图鉴 (All-Things Collectible & POI Encyclopedia).

Sources:
  1. 星原档案室 (promilia.wiki) — official interactive map coordinates + items/food/pet catalogs & icons
  2. promilia.gg — fallback official kit icons for map systems when primary catalog has no direct match
  3. Local calibrated APtools nodes — 每日随机宝箱 (chest_nodes.json) & 每日奇波蛋 (egg_nodes.json)

Outputs:
  - public/encyclopedia-catalog.json
  - public/encyclopedia-icons/*
"""
from __future__ import annotations

import base64
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
from hashlib import sha1
import io
import json
import math
from pathlib import Path
import re
from urllib.parse import urljoin
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "https://promilia.wiki"
FALLBACK_SITE = "https://promilia.gg"
OUT_JSON = ROOT / "public" / "encyclopedia-catalog.json"
OUT_ICONS = ROOT / "public" / "encyclopedia-icons"
CHEST_NODES_PATH = ROOT / "engine" / "automation" / "config" / "chest_nodes.json"
EGG_NODES_PATH = ROOT / "engine" / "automation" / "config" / "egg_nodes.json"

TC_TO_REGION = {
    "tc-100000": "xysg",
    "tc-101000": "fls",
    "tc-200000": "xll",
}

# World->Canvas 8192 transform matching engine/automation/core/contracts.py
WORLD_TRANSFORMS = {
    "xysg": (2100.0, 11.0, -44.0),
    "fls": (2500.0, 600.0, 600.0),
    "xll": (2100.0, 0.0, 0.0),
}

# Exclude creatures/bosses and explore puzzles/collectibles (keep collect, treasure, facility)
CATEGORY_GROUP_MAP = {
    "采集物": "collect",
    "宝箱": "treasure",
    "宝箱刷新候选": "treasure",
    "奇波蛋": "treasure",
    "奇波蛋刷新候选": "treasure",
    "装饰蛋": "treasure",
    "传送设施": "facility",
    "传送点": "facility",
    "星脉节点": "facility",
    "采矿场": "facility",
    "伐木场": "facility",
    "采石场": "facility",
    "采集小屋": "facility",
    "采集建筑": "facility",
    "商店": "facility",
    "建筑修复点": "facility",
    "奇波对决中心": "facility",
    "飞空艇": "facility",
}

GROUP_COLORS = {
    "collect": ["#10b981", "#059669", "#22c55e", "#14b8a6", "#84cc16", "#f59e0b", "#0ea5e9", "#8b5cf6"],
    "treasure": ["#f59e0b", "#ea580c", "#eab308", "#d97706", "#f97316"],
    "facility": ["#0284c7", "#2563eb", "#0d9488", "#64748b"],
}

# Check 果蔬与菌菇 BEFORE 矿石与岩石 so 晶幽莓 is properly categorized as 果蔬与菌菇
COLLECT_SUBTYPE_RULES = [
    ("果蔬与菌菇", ("果", "瓜", "菇", "蕈", "莓", "麦", "菜", "豆", "椒", "荔", "莲子", "南瓜", "玉米", "稻", "薯", "萝", "茄", "苹果", "梨", "桃")),
    ("矿石与岩石", ("矿", "石", "岩", "晶", "砂", "铁", "铜", "锡", "煤")),
    ("木材与灌木", ("树", "木", "灌木", "枝", "竹", "藤")),
    ("花草与纤维", ("花", "草", "莲", "麻", "棉", "茅", "叶", "苔", "蕨", "蕊", "兰", "菊", "蒲", "绒")),
]

# Explicit multi-source icon aliases -> promilia.wiki catalog item/pet title
WIKI_ICON_ALIASES: dict[str, str] = {
    # Collectibles (trees, ores, stones, fibers, special crops)
    "巨大金麦": "耀目的金麦",
    "派派树": "普通派派",
    "悠荡树": "悠荡树原木",
    "欣叶树": "星引树木材",
    "薰风树": "软木",
    "秋橡树": "硬木",
    "灌木": "清草",
    "焰光石矿": "焰光石原石",
    "星辉矿": "秘虹晶",
    "白英石": "晶钥石",
    "巨石": "坚岩",
    "香蒲绒": "细密软绒",
    # Treasures & Eggs
    "金质宝箱": "地底的宝物",
    "神圣宝箱": "星虹",
    "铁质宝箱": "宝箱怪",
    "木质宝箱": "宝箱怪的回响",
    "宝箱刷新候选": "地底的宝物",
    "奇波蛋": "普通的恩赞奇波蛋",
    "奇波蛋刷新候选": "星彩的恩赞奇波蛋",
    "装饰蛋": "恒光之蛋·自选",
    # Exploration POIs
    "星律": "星律·新芽山谷",
    "闪光调查点": "无形的星尘",
    "拍照点": "玻璃镜片",
    "观景点": "玻璃镜片",
    "乌咪": "喵喵风铃",
    "深藏器中·乌咪": "喵喵风铃",
    "传送石门": "纯粹的星脉结晶",
    "菜鸡喷泉": "菜鸡",
    "变身菜鸡": "菜鸡",
    "嘟噜回巢": "嘟噜",
    "数浮云": "浮云",
    "守护稻草人": "跳跳稻草人",
    "烛台景观": "美颜烛台",
    "花苞": "木灵苞",
    "风属性灌木": "风元素微粒",
    "地属性机关": "地元素微粒",
    "地解谜 · 碎裂岩石": "地元素微粒",
    "流水神龛": "水元素微粒",
    "许愿池": "水元素微粒",
    "蒙尘石像": "水元素微粒",
    "祭火之坛": "火元素微粒",
    "乌云息灵": "雷元素微粒",
    "指路草引路": "木元素微粒",
    "石壶嫩苗": "木元素微粒",
    "木桩息灵": "木元素微粒",
    "石堆息灵": "地元素微粒",
    "息灵的游戏": "原初水滴",
    "涌现的息灵": "原初水滴",
    "坐骑挑战": "菜鸡鞍具",
    "净化苏亚化污染源": "纯澈的星脉结晶",
    "解救奇波": "星彩的恩赞奇波蛋",
    "奇波群落": "普通的恩赞奇波蛋",
    "奇波好伙伴": "星彩的恩赞奇波蛋",
    "空洞石碑": "信赖的石标",
    "缠绕石碑": "信赖的石标",
    "遗碑方阵": "信赖的石标",
    "列序石柱": "信赖的石标",
    "石柱顺序解谜": "信赖的石标",
    "碎裂雕像": "信赖的石标",
    "缺损壁画": "破旧的古书",
    "辉印祭坛": "恩赞星律罗盘",
    "祖赞卡之梯": "风元素微粒",
    "巡灵踏板": "风元素微粒",
    "锁芯校准": "机关卷轴",
    "寻觅潜影": "机关卷轴",
    "探索挑战": "恩赞星律罗盘",
    "保龄球小游戏": "绒绒球",
    "叠叠乐": "绒绒球",
    "金币树": "闪亮的硬币",
    "元素祭坛": "恩赞星律罗盘",
    "投食点": "新鲜的草料",
    "阅读物与典籍": "书本",
    "信件": "信封（密封）",
    # Facilities
    "传送点与星脉节点": "世界树圣楔",
    "采矿场": "镜铁镐",
    "伐木场": "镜铁斧",
    "采石场": "尘石镐",
    "采集小屋": "风铜斧",
    "商店": "闪亮的硬币",
    "建筑修复点": "软木板",
    "奇波对决中心": "奇波对决棋盘",
    "飞空艇": "飞空艇货运清单",
}

# Secondary fallback icons from promilia.gg official kit (used only if primary wiki lookup misses)
PROMILIA_GG_FALLBACKS: dict[str, str] = {
    "奇波对决中心": "/kit/sys-duel.webp",
    "信件": "/kit/sys-mail.webp",
    "传送点与星脉节点": "/kit/nav-map.webp",
    "采集小屋": "/kit/sys-farm.webp",
    "乌咪": "/kit/sys-anima.webp",
}

# Direct local APtools curated artwork for local calibrated routes
LOCAL_CURATED_ICONS: dict[str, str] = {
    "每日随机宝箱（校对版）": "/home-ruby/chest.png?v=17",
    "每日奇波蛋（120点校对版）": "/icons/egg-marker.png",
}

EXACT_JUNK_NAMES = {
    "树根障碍",
    "元素小鸟-测试玩法",
    "挑战",
    "修复",
}

JUNK_NAME_RE = re.compile(
    r"(?:^(?:采集物|玩法|任务|挑战|实体|场景玩法|解谜(?:\([^)]+\))?|物件|道具|点位)\s*\d+$)"
    r"|(?:测试玩法|TODO|DEBUG|TMP)"
    r"|(?:^[0-9_.\-]+$)"
    r"|(?:^[A-Za-z0-9_.\- ]{1,24}$)",
    re.IGNORECASE,
)


def fetch_bytes(url: str, timeout: int = 20) -> bytes:
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (APtools Encyclopedia Builder)"})
    with urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if data.startswith(b"\x1f\x8b"):
        data = gzip.GzipFile(fileobj=io.BytesIO(data)).read()
    return data


def fetch_json(url: str) -> dict:
    return json.loads(fetch_bytes(url).decode("utf-8", "ignore"))


def world_to_canvas(region: str, wx: float, wz: float) -> tuple[int, int] | None:
    tf = WORLD_TRANSFORMS.get(region)
    if not tf:
        return None
    span, ox, oz = tf
    scale = 8192.0 / span
    px = int(round(4096.0 + scale * (float(wx) - ox)))
    py = int(round(4096.0 - scale * (float(wz) - oz)))
    if 0 <= px < 8192 and 0 <= py < 8192:
        return px, py
    return None


def classify_collect_subtype(name: str, tags: list[str]) -> str:
    for label, keywords in COLLECT_SUBTYPE_RULES:
        if any(k in name for k in keywords):
            return label
    joined = " ".join(tags)
    for label, keywords in COLLECT_SUBTYPE_RULES:
        if any(k in joined for k in keywords):
            return label
    return "其他采集物"


def is_junk_name(name: str) -> bool:
    s = name.strip()
    if not s or len(s) > 40:
        return True
    if s in EXACT_JUNK_NAMES:
        return True
    if JUNK_NAME_RE.search(s):
        return True
    return False


def download_icon(full_url: str, slug_hint: str) -> str | None:
    if not full_url:
        return None
    ext = ".webp" if ".webp" in full_url.lower() else ".png"
    h = sha1(full_url.encode("utf-8")).hexdigest()[:12]
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", slug_hint)[:24] or "item"
    fname = f"{safe}_{h}{ext}"
    dest = OUT_ICONS / fname
    if dest.is_file() and dest.stat().st_size > 100:
        return f"/encyclopedia-icons/{fname}"
    try:
        blob = fetch_bytes(full_url, timeout=15)
        if len(blob) < 100:
            return None
        dest.write_bytes(blob)
        return f"/encyclopedia-icons/{fname}"
    except Exception:
        return None


def main() -> None:
    OUT_ICONS.mkdir(parents=True, exist_ok=True)
    # Remove old creature and explore icons left over from earlier versions
    removed_old = 0
    for pattern in ("creature_*", "explore_*"):
        for old_file in OUT_ICONS.glob(pattern):
            try:
                old_file.unlink()
                removed_old += 1
            except Exception:
                pass
    if removed_old:
        print(f"[cleanup] removed {removed_old} obsolete icon files")

    # 1. Load promilia.wiki items / food / pet catalogs for official artwork & real Wiki flavor text
    wiki_items_by_name: dict[str, dict] = {}
    for mod in ("items", "food", "pet"):
        try:
            cat_data = fetch_json(f"{ARCHIVE}/content/v2/catalogs/{mod}.json.gz")
            rows = cat_data.get("items") or []
            print(f"[catalog] {mod}: {len(rows)} entries")
            for row in rows:
                title = str(row.get("title") or "").strip()
                if not title:
                    continue
                has_img = isinstance(row.get("image"), dict) and bool(row["image"].get("url"))
                prev = wiki_items_by_name.get(title)
                prev_has_img = bool(prev and isinstance(prev.get("image"), dict) and prev["image"].get("url"))
                if title not in wiki_items_by_name or (has_img and not prev_has_img) or (mod == "items" and has_img):
                    wiki_items_by_name[title] = {**row, "_module": mod}
        except Exception as exc:
            print(f"[catalog] skip {mod}: {exc}")

    # 2. Fetch interactive-map registry + link data
    html = fetch_bytes(f"{ARCHIVE}/interactive-map/index.html").decode("utf-8", "ignore")
    m_reg = re.search(r'src="(js/regional-map-registry[^"]+\.js)"', html)
    if not m_reg:
        raise RuntimeError("Could not locate regional-map-registry JS")
    reg_js = fetch_bytes(urljoin(f"{ARCHIVE}/interactive-map/", m_reg.group(1))).decode("utf-8", "ignore")
    jm = re.search(r"window\.PromiliaRegionalRegistry\s*=\s*(\{.*\})", reg_js, re.S)
    registry = json.loads(jm.group(1).rstrip().rstrip(";"))

    link_by_name: dict[str, dict] = {}
    m_link = re.search(r'src="(js/map-resource-link-data[^"]+\.js)"', html)
    if m_link:
        try:
            link_js = fetch_bytes(urljoin(f"{ARCHIVE}/interactive-map/", m_link.group(1))).decode("utf-8", "ignore")
            link_obj = json.loads(link_js.split("=", 1)[1].strip().rstrip(";"))
            link_by_name = link_obj.get("byName") or {}
        except Exception:
            pass

    # 3. Aggregate clean map points by (group, displayName)
    grouped: dict[tuple[str, str], dict] = {}

    def ensure_entry(group: str, raw_cat: str, name: str) -> dict:
        key = (group, name)
        if key not in grouped:
            grouped[key] = {
                "group": group,
                "rawCategories": set(),
                "name": name,
                "regions": defaultdict(list),
            }
        grouped[key]["rawCategories"].add(raw_cat)
        return grouped[key]

    for tc_key, meta in (registry.get("maps") or {}).items():
        if not isinstance(meta, dict):
            continue
        region = TC_TO_REGION.get(tc_key)
        if not region:
            continue
        poi_url = (meta.get("officialData") or {}).get("url")
        if not poi_url:
            continue
        poi_txt = fetch_bytes(poi_url).decode("utf-8", "ignore")
        gm = re.search(r'"(H4sI[A-Za-z0-9+/=]+)"', poi_txt)
        if not gm:
            continue
        payload = json.loads(gzip.decompress(base64.b64decode(gm.group(1))))
        height = int(meta.get("height") or 8192)
        offset = (8192 - height) // 2
        pts = payload.get("points") or []
        print(f"[map] {region} ({meta.get('name')}): {len(pts)} raw points")

        for pt in pts:
            if not isinstance(pt, dict):
                continue
            raw_cat = str(pt.get("categoryLabel") or "").strip()
            group = CATEGORY_GROUP_MAP.get(raw_cat)
            if not group:
                continue
            name = str(pt.get("displayName") or raw_cat).strip()

            # Re-route leaked chests from 采集物 into treasure
            if group == "collect" and name == "金质宝箱":
                group = "treasure"
                raw_cat = "宝箱"
            # Merge 派派树杆 into 派派树
            if name == "派派树杆":
                name = "派派树"

            # Consolidate category-level POIs so we never dump 1-point noise/duplicate titles
            if raw_cat in ("拍照点", "闪光调查点", "装饰蛋", "星律", "乌咪", "宝箱刷新候选", "奇波蛋刷新候选", "奇波蛋", "观景点", "元素祭坛", "投食点"):
                name = raw_cat
            elif raw_cat in ("阅读物", "精装典籍"):
                name = "阅读物与典籍"
            elif raw_cat == "信件":
                name = "信件"
            elif raw_cat in ("传送设施", "传送点", "星脉节点"):
                name = "传送点与星脉节点"
            elif raw_cat in ("采矿场", "伐木场", "采石场", "商店", "奇波对决中心", "飞空艇"):
                name = raw_cat
            elif raw_cat in ("采集小屋", "采集建筑"):
                name = "采集小屋"
            elif raw_cat == "建筑修复点":
                name = "建筑修复点"
            elif is_junk_name(name):
                continue

            loc = pt.get("map")
            if not isinstance(loc, dict):
                continue
            lng, lat = loc.get("lng"), loc.get("lat")
            if not isinstance(lng, (int, float)) or not isinstance(lat, (int, float)):
                continue
            x = int(round(float(lng) + offset))
            y = int(round(height - float(lat) + offset))
            if not (0 <= x < 8192 and 0 <= y < 8192):
                continue
            entry = ensure_entry(group, raw_cat, name)
            entry["regions"][region].append((x, y))

    # 4. Merge local calibrated 每日随机宝箱 (92 pts) and 每日奇波蛋 (120 pts)
    if CHEST_NODES_PATH.is_file():
        try:
            cn = json.loads(CHEST_NODES_PATH.read_text(encoding="utf-8"))
            e = ensure_entry("treasure", "每日随机宝箱", "每日随机宝箱（校对版）")
            for node in cn.get("nodes") or []:
                reg = str(node.get("region") or "")
                px = node.get("x") if node.get("x") is not None else node.get("cx")
                py = node.get("y") if node.get("y") is not None else node.get("cy")
                if reg in ("xysg", "fls", "xll") and isinstance(px, (int, float)) and isinstance(py, (int, float)):
                    ix, iy = int(round(px)), int(round(py))
                    if 0 <= ix < 8192 and 0 <= iy < 8192:
                        e["regions"][reg].append((ix, iy))
        except Exception as exc:
            print(f"[local] chest_nodes skip: {exc}")

    if EGG_NODES_PATH.is_file():
        try:
            en = json.loads(EGG_NODES_PATH.read_text(encoding="utf-8"))
            e_all = ensure_entry("treasure", "每日奇波蛋", "每日奇波蛋（120点校对版）")
            for node in en.get("nodes") or []:
                reg = str(node.get("region") or "")
                wx, wz = node.get("x"), node.get("z")
                if reg in ("xysg", "fls", "xll") and isinstance(wx, (int, float)) and isinstance(wz, (int, float)):
                    pt_xy = world_to_canvas(reg, wx, wz)
                    if pt_xy:
                        e_all["regions"][reg].append(pt_xy)
        except Exception as exc:
            print(f"[local] egg_nodes skip: {exc}")

    # 5. Deduplicate close duplicate coords (within 2px) per item/region
    def dedupe_pts(pts: list[tuple[int, int]]) -> list[list[int]]:
        seen: set[tuple[int, int]] = set()
        out: list[list[int]] = []
        for x, y in pts:
            key = (x // 2, y // 2)
            if key in seen:
                continue
            seen.add(key)
            out.append([x, y])
        return out

    def find_wiki_entry(name: str) -> tuple[dict | None, dict | None]:
        """Return (exact_or_crop_metadata_hit, icon_hit) from promilia.wiki."""
        stem = re.sub(r"(?:杆|株|丛|堆|树杆)$", "", name)
        candidates = [
            name,
            f"普通{name}",
            stem,
            f"普通{stem}",
            f"{name}原木",
            f"{name}原石",
            f"{name}·新芽山谷",
            name.replace("矿", "矿石"),
        ]
        meta_hit = None
        for cand in candidates:
            hit = wiki_items_by_name.get(cand)
            if hit:
                meta_hit = hit
                break

        icon_hit = meta_hit if (meta_hit and isinstance(meta_hit.get("image"), dict) and meta_hit["image"].get("url")) else None
        if not icon_hit:
            alias = WIKI_ICON_ALIASES.get(name)
            if alias:
                ah = wiki_items_by_name.get(alias)
                if ah and isinstance(ah.get("image"), dict) and ah["image"].get("url"):
                    icon_hit = ah
        return meta_hit, icon_hit

    records: list[dict] = []
    icon_jobs: list[tuple[int, str, str]] = []

    for (group, name), data in grouped.items():
        regions_clean: dict[str, list[list[int]]] = {}
        total_cnt = 0
        for reg in ("xysg", "fls", "xll"):
            pts = dedupe_pts(data["regions"].get(reg, []))
            if pts:
                regions_clean[reg] = pts
                total_cnt += len(pts)
        if total_cnt == 0:
            continue

        raw_cats = sorted(data["rawCategories"])
        primary_cat = raw_cats[0] if raw_cats else group

        meta_hit, icon_hit = find_wiki_entry(name)
        link_hit = link_by_name.get(name) or link_by_name.get(re.sub(r"(?:杆|株|丛|堆|树杆)$", "", name))

        tags: list[str] = []
        subtitle = ""
        summary = ""
        wiki_url = ""
        remote_icon_url = ""

        if meta_hit:
            tags = [str(t) for t in (meta_hit.get("tags") or []) if isinstance(t, str)]
            subtitle = str(meta_hit.get("subtitle") or "").strip()
            summary = str(meta_hit.get("summary") or meta_hit.get("body") or "").strip()
            mod = str(meta_hit.get("_module") or "items")
            wid = str(meta_hit.get("id") or "")
            if wid:
                wiki_url = f"{ARCHIVE}/{mod}/{wid}"

        if not wiki_url and isinstance(link_hit, dict) and link_hit.get("href"):
            wiki_url = urljoin(ARCHIVE, str(link_hit["href"]))

        local_icon = LOCAL_CURATED_ICONS.get(name, "")
        if not local_icon and icon_hit:
            img = icon_hit.get("image")
            if isinstance(img, dict) and img.get("url"):
                remote_icon_url = urljoin(ARCHIVE, str(img["url"]))
        if not local_icon and not remote_icon_url and name in PROMILIA_GG_FALLBACKS:
            remote_icon_url = urljoin(FALLBACK_SITE, PROMILIA_GG_FALLBACKS[name])

        if group == "collect":
            sub_cat = classify_collect_subtype(name, tags)
        elif group == "treasure":
            sub_cat = "奇波蛋" if "蛋" in name else "宝箱"
        elif group == "explore":
            sub_cat = "解谜与挑战" if ("解谜" in primary_cat or "挑战" in primary_cat or "玩法" in primary_cat) else (
                "阅读与拍照" if primary_cat in ("阅读物", "精装典籍", "信件", "拍照点", "观景点") else "探索收集"
            )
        else:
            sub_cat = primary_cat

        palette = GROUP_COLORS.get(group, GROUP_COLORS["collect"])
        color = palette[len(records) % len(palette)]
        item_id = f"{group}_{sha1(f'{group}:{name}'.encode('utf-8')).hexdigest()[:10]}"

        rec_idx = len(records)
        records.append({
            "id": item_id,
            "name": name,
            "group": group,
            "subCategory": sub_cat,
            "rawCategory": primary_cat,
            "subtitle": subtitle or sub_cat,
            "summary": summary[:160],
            "wikiUrl": wiki_url,
            "icon": local_icon,
            "color": color,
            "totalPoints": total_cnt,
            "regions": regions_clean,
        })
        if not local_icon and remote_icon_url:
            icon_jobs.append((rec_idx, remote_icon_url, item_id))

    # 6. Download official item thumbnails in parallel
    print(f"[icons] caching {len(icon_jobs)} icons from promilia.wiki / promilia.gg...")
    downloaded = 0
    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = [(idx, pool.submit(download_icon, url, hint)) for idx, url, hint in icon_jobs]
        for idx, fut in futs:
            res = fut.result()
            if res:
                records[idx]["icon"] = res
                downloaded += 1
    print(f"[icons] cached {downloaded}/{len(icon_jobs)} icons")

    # Sort: collect -> treasure -> facility, then totalPoints desc
    group_rank = {"collect": 0, "treasure": 1, "facility": 2}
    records.sort(key=lambda r: (group_rank.get(r["group"], 9), -r["totalPoints"], r["name"]))

    missing_icons = [f"{r['group']}:{r['name']}" for r in records if not r.get("icon")]
    print(f"[audit] total={len(records)}, with_icon={len(records) - len(missing_icons)}, missing_icon={len(missing_icons)}")
    if missing_icons:
        print("[audit] missing_icon list:", missing_icons)

    output = {
        "version": 2,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "星原档案室 (promilia.wiki) + promilia.gg + 本地校对点位",
        "totalEntries": len(records),
        "totalPoints": sum(r["totalPoints"] for r in records),
        "items": records,
    }
    OUT_JSON.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    size_kb = OUT_JSON.stat().st_size / 1024
    print(f"[done] wrote {OUT_JSON} ({size_kb:.1f} KB): {len(records)} entries, {output['totalPoints']} total points")
    by_g = defaultdict(int)
    for r in records:
        by_g[r["group"]] += 1
    print("[summary by group]", dict(by_g))


if __name__ == "__main__":
    main()
