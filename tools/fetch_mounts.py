# -*- coding: utf-8 -*-
"""从已抓好的官方概率公示数据里抽出「坐骑奇波速度」两块表，生成 public/mounts.json。

来源：azurpromilia.nexon.com/support/probability 的「탈것 키보 속도 확률」明细页（7969/7970），
      已由 tools/fetch_probability.py 转成 public/probability.json。
产物：
  1. speedTiers —— 30 档「速度修正区间 → 抽取概率」+ 基础速度 800 的计算区间；
  2. mounts     —— 各奇波基础速度（移动方式 / 奔跑 / 飞行 / 游泳）。
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "public" / "probability.json"
OUT = ROOT / "public" / "mounts.json"

NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")
CATALOG_NAMES: list[str] = []


def to_number(text: str | None) -> float | None:
    if not text:
        return None
    m = NUM_RE.search(text.replace(",", ""))
    return float(m.group(1)) if m else None


def load_catalog_names() -> list[str]:
    """用奇波图鉴名做切分词典（官方名单里有名字不带逗号，靠最长匹配才切得开）。"""
    path = ROOT / "public" / "kibo-assets" / "kibo-catalog.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    names = {str(item.get("name", "")).strip() for item in data.get("items", [])}
    return sorted((n for n in names if n), key=len, reverse=True)


OPEN_CLOSE = {"（": "）", "(": ")", "[": "]", "【": "】"}
PREFIX_RE = re.compile(r"的$")


def split_names(cell: str, catalog: list[str]) -> list[dict]:
    """把「恶喙龙 , 加杜（普通获取）, 浮浮丁 加杜（旅程任务）[固定] 星光的 加杜（初始场景）[固定]」

    这类合并格拆成单只：名字用图鉴名表最长匹配，括号是备注、方括号是固定获取，
    「星光的」「闪耀的」这类前缀并到后一只名字里。
    """
    out: list[dict] = []
    text = cell.replace("，", "，")
    i = 0
    prefix = ""
    while i < len(text):
        ch = text[i]
        if ch in " ,，、;；":
            i += 1
            continue
        if ch in OPEN_CLOSE:
            close = OPEN_CLOSE[ch]
            j = text.find(close, i + 1)
            ann = text[i + 1 : j].strip() if j > 0 else ""
            if out:
                if ch in "[【":
                    out[-1]["fixed"] = True
                    if ann and not out[-1].get("note"):
                        out[-1]["note"] = ann
                elif ann:
                    out[-1]["note"] = ann
            i = (j + 1) if j > 0 else len(text)
            continue
        hit = next((name for name in catalog if text.startswith(name, i)), None)
        if hit:
            out.append({"name": prefix + hit, "fixed": False, "note": None})
            prefix = ""
            i += len(hit)
            continue
        j = i
        while j < len(text) and text[j] not in " ,，、;；（([【":
            j += 1
        chunk = text[i:j].strip()
        i = j
        if not chunk:
            continue
        if PREFIX_RE.search(chunk):
            prefix = chunk
        else:
            out.append({"name": chunk, "fixed": False, "note": None})
    return out


def main() -> int:
    catalog = load_catalog_names()
    global CATALOG_NAMES
    CATALOG_NAMES = catalog
    data = json.loads(SRC.read_text(encoding="utf-8"))
    section = next((s for s in data["sections"] if s["id"] == "stats"), None)
    if section is None:
        raise SystemExit("probability.json 里找不到 stats 板块")
    page = next((p for p in section["pages"] if "속도" in p["titleKo"] or "速度" in (p["titleZh"] or "")), None)
    if page is None:
        page = next((p for p in section["pages"] if p["id"] == "7970"), None)
    if page is None:
        raise SystemExit("找不到坐骑速度明细页")

    # 拆分后一页可能有多张表：拼起来找「速度档位」与「各奇波基础速度」两段
    rows = [row for table in page["tables"] for row in table["rows"]]

    # ① 速度档位：表头是「速度修正范围 / 区间抽取概率 / 基础速度 800 的计算区间」
    tiers = []
    for row in rows:
        cells = [c.strip() for c in row]
        if not cells or "~" not in cells[0] or "%" not in ",".join(cells):
            continue
        range_text = cells[0]
        prob_text = next((c for c in cells[1:] if "%" in c), None)
        speed_text = next((c for c in cells[1:] if c != prob_text and "~" in c), None)
        lo, hi = (to_number(x) for x in range_text.split("~")[:2]) if "~" in range_text else (None, None)
        if lo is None or hi is None:
            continue
        if "倍" in range_text or "배" in range_text:  # 「0.920~0.926 倍」：倍率区间
            mult = (lo, hi)
            speed_lo, speed_hi = (to_number(x) for x in speed_text.split("~")[:2]) if speed_text else (None, None)
        else:
            mult = (None, None)
            speed_lo, speed_hi = lo, hi
        tiers.append(
            {
                "multLow": mult[0],
                "multHigh": mult[1],
                "speedLow": speed_lo,
                "speedHigh": speed_hi,
                "prob": to_number(prob_text),
            }
        )

    # ② 各奇波基础速度：表头「奇波 / 移动方式 / 奔跑速度 / 飞行速度 / 游泳速度」
    header_index = None
    for i, row in enumerate(rows):
        cells = [c.strip() for c in row]
        if cells and cells[0] == "奇波" and any("奔跑" in c for c in cells):
            header_index = i
            break
    mounts = []
    if header_index is not None:
        columns = [c.replace(" ", "").strip() for c in rows[header_index]]
        for row in rows[header_index + 1 :]:
            cells = [c.strip() for c in row]
            if not cells or not cells[0]:
                continue
            get = lambda key: (  # noqa: E731
                cells[columns.index(key)] if key in columns and columns.index(key) < len(cells) else ""
            )
            moves = [m.strip() for m in re.split(r"[,，/、]", get("移动方式")) if m.strip()]
            run, fly, swim = to_number(get("奔跑速度")), to_number(get("飞行速度")), to_number(get("游泳速度"))
            for entry in split_names(cells[0], CATALOG_NAMES):
                mounts.append(
                    {
                        **entry,
                        "moves": moves,
                        "run": run,
                        "fly": fly,
                        "swim": swim,
                    }
                )

    # 去重（同名的「陆行 / 飞行」重复行只留一条）
    seen = set()
    unique = []
    for m in mounts:
        key = (m["name"], tuple(m["moves"]), m["run"], m["fly"], m["swim"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(m)
    mounts = unique

    payload = {
        "generatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "source": "官方概率公示 · 坐骑奇波速度",
        "pageTitle": page["titleZh"] or page["titleKo"],
        "pageUrl": page["url"],
        "baseSpeed": 800,
        "speedTiers": tiers,
        "mounts": mounts,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    speeds = [m for m in mounts if m["run"] or m["fly"] or m["swim"]]
    print(f"速度档位 {len(tiers)} 档（概率合计 {sum(t['prob'] or 0 for t in tiers):.2f}%）")
    print(f"奇波 {len(mounts)} 只（其中 {len(speeds)} 只有速度数值）")
    runs = sorted({m['run'] for m in mounts if m['run']})
    flies = sorted({m['fly'] for m in mounts if m['fly']})
    swims = sorted({m['swim'] for m in mounts if m['swim']})
    print("奔跑速度档:", runs)
    print("飞行速度档:", flies)
    print("游泳速度档:", swims)
    print(f"✓ 写出 {OUT.relative_to(ROOT)}（{OUT.stat().st_size // 1024} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
