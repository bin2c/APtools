# -*- coding: utf-8 -*-
"""抓 promilia.wiki（星原档案室）的角色攻略数据。

数据源：https://promilia.wiki/hero 与 /content/v2/details/hero/{id}.json.gz
产出：public/character-guides.json
口径：角色攻略（技能、推荐奇波、配队、灵子、三阶段装备）**全权以 promilia.wiki 为准**。
"""

from __future__ import annotations

import gzip
import json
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
OUT = ROOT / "public" / "character-guides.json"
CACHE = ROOT / "tools" / ".cache" / "promilia" / "heroes"

BASE = "https://promilia.wiki"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return resp.read()


def fetch_json(url: str):
    raw = fetch(url)
    try:
        return json.loads(gzip.decompress(raw).decode("utf-8"))
    except Exception:  # noqa: BLE001
        return json.loads(raw.decode("utf-8", "replace"))


def hero_ids() -> list[str]:
    html = fetch(f"{BASE}/hero").decode("utf-8", "replace")
    import re

    ids = re.findall(r"/content/v2/details/hero/(\d+)\.json\.gz", html)
    seen: list[str] = []
    for i in ids:
        if i not in seen:
            seen.append(i)
    return seen


def pick_pet(entry: dict | None) -> dict | None:
    if not entry:
        return None
    return {"id": entry.get("id"), "name": entry.get("name"), "href": entry.get("href")}


def parse_hero(hero_id: str) -> dict:
    data = fetch_json(f"{BASE}/content/v2/details/hero/{hero_id}.json.gz")
    attrs = {a.get("label"): a.get("value") for a in data.get("attributes", []) if a.get("label")}
    rec = data.get("recommendations") or {}

    skills = [
        {
            "title": s.get("title"),
            "body": s.get("body"),
        }
        for s in data.get("skills", [])
        if s.get("title")
    ]

    souls = rec.get("souls") or {}
    return {
        "id": hero_id,
        "name": data.get("title") or hero_id,
        "subtitle": data.get("subtitle"),
        "summary": data.get("summary"),
        "tags": data.get("tags") or [],
        "rarity": attrs.get("稀有度"),
        "profession": attrs.get("职业"),
        "elementMain": attrs.get("主属性"),
        "elementSub": attrs.get("副属性"),
        "faction": attrs.get("阵营"),
        "race": attrs.get("种族"),
        "attrs": [{"label": k, "value": v} for k, v in attrs.items()],
        "skills": skills,
        "fixedPet": pick_pet(rec.get("fixedPet")),
        "formation": [
            {
                "slot": f.get("slot"),
                "label": f.get("label"),
                "name": f.get("name"),
                "id": f.get("id"),
                "href": f.get("href"),
            }
            for f in rec.get("formation") or []
        ],
        "souls": {
            "core": [
                {"name": s.get("name"), "subtitle": s.get("subtitle")}
                for s in souls.get("core") or []
            ],
            "alternatives": [
                {"name": s.get("name"), "subtitle": s.get("subtitle")}
                for s in souls.get("alternatives") or []
            ],
        },
        "gear": [
            {
                "name": case.get("name"),
                "recommendedLevel": case.get("recommendedLevel"),
                "items": [
                    {"slot": item.get("slot"), "name": item.get("name")}
                    for item in case.get("items") or []
                ],
            }
            for case in rec.get("gear") or []
        ],
        "rarityRanges": rec.get("rarityRanges") or [],
    }


def main() -> int:
    CACHE.mkdir(parents=True, exist_ok=True)
    ids = hero_ids()
    print(f"角色 {len(ids)} 个：{', '.join(ids[:6])}…")

    heroes = []
    for index, hero_id in enumerate(ids, start=1):
        cache_file = CACHE / f"{hero_id}.json"
        try:
            if cache_file.exists():
                hero = json.loads(cache_file.read_text(encoding="utf-8"))
            else:
                hero = parse_hero(hero_id)
                cache_file.write_text(json.dumps(hero, ensure_ascii=False), encoding="utf-8")
                time.sleep(0.3)
        except Exception as exc:  # noqa: BLE001
            print(f"  ✗ {hero_id} 失败：{exc}")
            continue
        heroes.append(hero)
        print(
            f"  {index:2d}/{len(ids)} {hero['name']}（{hero.get('profession')}/"
            f"{hero.get('rarity')}）技能 {len(hero['skills'])} · 配队 {len(hero['formation'])} · "
            f"灵子 {len(hero['souls']['core'])} · 装备 {len(hero['gear'])}"
        )

    payload = {
        "generatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "source": "promilia.wiki（星原档案室）",
        "sourceUrl": f"{BASE}/hero",
        "note": "角色攻略（技能 / 推荐奇波 / 配队 / 灵子 / 三阶段装备 / 词条区间）以 promilia.wiki 为准。",
        "heroes": heroes,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✓ 写出 {OUT.relative_to(ROOT)}（{OUT.stat().st_size // 1024} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
