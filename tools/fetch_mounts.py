# -*- coding: utf-8 -*-
"""生成 public/mounts.json（坐骑大全）。

数据来源：promilia.wiki（星原档案室）奇波图鉴 + 每只奇波的详情 JSON。
  - 图鉴页 https://promilia.wiki/pet 的 RSC 载荷里带每只奇波的「骑乘类型」，
    直接筛出全部可骑乘形态（当前客户端 3217420：50 个形态 / 48 只奇波）。
  - 详情 https://promilia.wiki/content/v2/details/pet/{id}.json 的
    petEcology.mount 给出骑乘方式、固定速度标记、各模式速度区间与骑乘技能；
    petAcquisition 给出进化链与获取方式；attributes / petTraits 给出图鉴资料。

为什么不再用官方概率公示的「坐骑奇波速度」名单：
  那份韩服公示只有 52 行且名称是旧译名（炎豹 / 野猪王 / 风暴鹰 / 夜幕…），
  既漏了森彩灵蝶等客户端可骑乘形态，也有把非坐骑写进表里的情况。
  客户端详情里的骑乘类型才是完整名单；速度也与公示数值一致（星鳐游泳 872.7、
  洛伊莱 850/750.04 等）。

产物结构：
  mounts[] 每项含：图鉴编号 / 属性 / 阶段 / 体型 / 定位 / 身高 / 特性 /
  骑乘方式 / 各模式速度区间 / 固定速度 / 骑乘技能 / 进化链 / 获取方式；
  另保留 run/fly/swim 基础速度给 tools/fetch_mechanics.py 继续算理论极速。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "tools" / ".cache" / "promilia"
PET_CACHE = CACHE / "pets"
INDEX_CACHE = CACHE / "pet-index.html"
OUT = ROOT / "public" / "mounts.json"
PET_PAGE = "https://promilia.wiki/pet"
DETAIL = "https://promilia.wiki/content/v2/details/pet/{}.json"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

MODE_NAMES = ("陆行", "飞行", "游泳")

# 官方概率公示 / 社区沿用的旧称，补进搜索别名（不改变客户端骑乘形态名）
EXTRA_ALIASES = {
    "500185": ["圣彩灵蝶"],  # 森彩灵蝶的社区写法
    "500360": ["夜幕"],  # 官方概率公示对这只蝠的旧称
}


def http_get(url: str, timeout: int = 45) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def load_pet_index(refresh: bool = False) -> list[dict]:
    """从奇波图鉴页的 Next.js RSC 载荷里抽出 215 只奇波（含骑乘类型）。"""
    if refresh or not INDEX_CACHE.is_file() or INDEX_CACHE.stat().st_size < 50_000:
        html = http_get(PET_PAGE)
        INDEX_CACHE.parent.mkdir(parents=True, exist_ok=True)
        INDEX_CACHE.write_text(html, encoding="utf-8")
    else:
        html = INDEX_CACHE.read_text(encoding="utf-8")
    # RSC 载荷里的引号是 \" 转义
    html = html.replace(chr(92) + chr(34), chr(34))

    pets: list[dict] = []
    for block in re.split(r'(?=\{"id":"500\d{3}",)', html):
        m = re.match(r'\{"id":"(500\d{3})",', block)
        if not m:
            continue
        end = block.find('{"id":"', 10)
        body = block[:end] if end > 0 else block

        def first(key: str) -> str:
            mm = re.search(r'"%s":"([^"]*)"' % key, body)
            return mm.group(1) if mm else ""

        def facet(key: str) -> list[str]:
            mm = re.search(r'"%s":\[(.*?)\]' % re.escape(key), body)
            if not mm:
                return []
            return re.findall(r'"([^"]*)"', mm.group(1))

        pets.append(
            {
                "id": m.group(1),
                "name": first("title"),
                "no": first("iconographyNumber"),
                "element": facet("元素"),
                "ride": facet("骑乘类型"),
            }
        )

    unique: dict[str, dict] = {}
    for p in pets:
        unique.setdefault(p["id"], p)
    return list(unique.values())


def load_detail(pid: str, refresh: bool = False) -> dict:
    PET_CACHE.mkdir(parents=True, exist_ok=True)
    path = PET_CACHE / f"{pid}.json"
    if not refresh and path.is_file() and path.stat().st_size > 2_000:
        return json.loads(path.read_text(encoding="utf-8"))
    last: Exception | None = None
    for _ in range(3):
        try:
            data = json.loads(http_get(DETAIL.format(pid)))
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            time.sleep(0.12)
            return data
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.2)
    raise RuntimeError(f"抓取 {pid} 失败: {last}")


def split_list(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"[、,，/]", text or "") if x.strip()]


def build_mount(pet: dict, detail: dict) -> dict:
    ecology = detail.get("petEcology") or {}
    mount = ecology.get("mount") or {}
    attrs = {a.get("label"): a.get("value") for a in detail.get("attributes") or []}
    acquisition = detail.get("petAcquisition") or {}

    display = mount.get("displaySpeed") or {}
    by_mode = display.get("byMode") or {}
    base_attr = display.get("baseAttribute")
    fallback_base = round(float(base_attr) / 100.0, 2) if base_attr else None

    modes: dict[str, dict] = {}
    for mode, value in by_mode.items():
        cruise = value.get("cruise")
        base = round(float(cruise) * 100.0, 2) if cruise is not None else fallback_base
        modes[mode] = {
            "min": value.get("min"),
            "max": value.get("max"),
            "base": base,
        }
    if not modes:
        # 滑翔伞（苗鸡 / 菜鸡）没有分模式数据，用整体区间
        base = fallback_base
        modes["滑翔"] = {
            "min": display.get("min"),
            "max": display.get("max"),
            "base": base,
        }

    run = modes.get("陆行", {}).get("base")
    fly = modes.get("飞行", {}).get("base")
    swim = modes.get("游泳", {}).get("base")
    glide = modes.get("滑翔", {}).get("base")
    moves = [m for m in MODE_NAMES if m in modes] or [m for m in modes]
    if glide is not None:
        # 给力学排行一个可比的基础值；界面仍按「滑翔」显示
        fly = fly if fly is not None else glide

    evo_nodes = [
        {"id": n.get("id"), "name": n.get("name"), "stage": n.get("stage")}
        for n in ((acquisition.get("evolution") or {}).get("nodes") or [])
    ]
    evolves_from = [
        {"name": x.get("name"), "level": x.get("requiredLevel")}
        for x in ((acquisition.get("evolvesFrom")) or (ecology.get("acquisition") or {}).get("evolvesFrom") or [])
    ]
    if not evolves_from and evo_nodes:
        idx = next((i for i, n in enumerate(evo_nodes) if n.get("id") == detail.get("id")), None)
        if idx is not None and idx > 0:
            prev = evo_nodes[idx - 1]
            evolves_from = [{"name": prev.get("name"), "level": None}]

    sources = [
        {"kind": s.get("kind"), "title": s.get("title")}
        for s in (acquisition.get("sources") or [])
        if s.get("kind")
    ]
    maps = [loc.get("mapName") for loc in (acquisition.get("locations") or []) if loc.get("mapName")]
    maps = list(dict.fromkeys(maps))

    traits = [
        {"name": t.get("title"), "desc": t.get("body")}
        for t in (detail.get("petTraits") or [])
        if t.get("title")
    ]

    skill = None
    if mount.get("skill"):
        skill = {
            "name": mount["skill"].get("name"),
            "desc": mount["skill"].get("description"),
        }

    speed_values = [v.get("min") for v in modes.values() if v.get("min") is not None] + [
        v.get("max") for v in modes.values() if v.get("max") is not None
    ]
    aliases = [n["name"] for n in evo_nodes if n.get("name") and n["name"] != detail.get("title")]
    aliases += EXTRA_ALIASES.get(detail.get("id") or "", [])

    no_text = (attrs.get("图鉴编号") or "").replace("NO.", "").strip()
    try:
        no = int(no_text)
    except ValueError:
        no = None

    return {
        "id": detail.get("id") or pet["id"],
        "name": detail.get("title") or pet["name"],
        "no": no,
        "element": pet.get("element") or split_list(attrs.get("元素", "")),
        "race": attrs.get("种族") or "",
        "stage": attrs.get("阶段") or "",
        "size": attrs.get("体型") or "",
        "role": attrs.get("标签") or "",
        "height": attrs.get("身高") or "",
        "homestead": split_list(attrs.get("家园工种", "")),
        "traits": traits,
        "moves": moves,
        "modes": modes,
        "run": run,
        "fly": fly,
        "swim": swim,
        "glide": glide,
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true", help="重新抓图鉴页与全部详情")
    args = parser.parse_args()

    index = load_pet_index(refresh=args.refresh)
    rideable = [p for p in index if p["ride"] and p["ride"] != ["不可骑乘"]]
    print(f"图鉴 {len(index)} 只 → 可骑乘形态 {len(rideable)} 个")

    mounts = []
    for p in rideable:
        try:
            detail = load_detail(p["id"], refresh=args.refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"跳过 {p['name']} ({p['id']}): {exc}")
            continue
        mounts.append(build_mount(p, detail))

    mounts.sort(key=lambda m: (-(m["speedMax"] or 0), m["no"] or 9999, m["name"]))
    names = {m["name"] for m in mounts}
    fixed = sum(1 for m in mounts if m["fixed"])
    moves_count: dict[str, int] = {}
    for m in mounts:
        for mode in m["moves"]:
            moves_count[mode] = moves_count.get(mode, 0) + 1

    payload = {
        "generatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "source": "promilia.wiki 星原档案室 · 奇波详情（客户端 3217420）",
        "sourceUrl": PET_PAGE,
        "clientVersion": "3217420",
        "speedNote": "速度取 Lv.1 / 饱腹充足的面板值；抓到后 = 基准 × 0.92~1.10（30 档），未计骑术加成",
        "ratioMin": 0.92,
        "ratioMax": 1.10,
        "bands": 30,
        "baseSpeed": 800,
        "mounts": mounts,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"可骑乘 {len(mounts)} 个形态 / {len(names)} 只奇波（固定速度 {fixed} 个）")
    print("移动方式:", ", ".join(f"{k} {v}" for k, v in sorted(moves_count.items())))
    print(
        "速度峰值:",
        sorted({m["speedMax"] for m in mounts if m["speedMax"]}),
    )
    print(f"写出 {OUT.relative_to(ROOT)}（{OUT.stat().st_size / 1024:.1f} KB）")
    for m in mounts[:5]:
        print(" ", m["no"], m["name"], m["moves"], m["speedMin"], "~", m["speedMax"], m["skill"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
