# -*- coding: utf-8 -*-
"""把 NGA 帖《公测版本全奇波家园能力值评分与天赋细则》的附件总表转成前端用的 JSON。

数据来源：https://bbs.nga.cn/read.php?tid=48013187
附件：https://img.nga.cn/attachments/mon_202611/30/axyzQ90-1id5K1e.zip
      └ 全奇波家园能力值评分与天赋总表_216只.xlsx（216 只奇波 + 评分曲线）

用法：
    python tools/fetch_homestead_kibos.py            # 用缓存/下载附件并生成 public/homestead-kibos.json
    python tools/fetch_homestead_kibos.py --refresh  # 强制重新下载
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import openpyxl

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "tools" / ".cache" / "nga"
ZIP_PATH = CACHE / "homestead.zip"
OUT = ROOT / "public" / "homestead-kibos.json"

THREAD_URL = "https://bbs.nga.cn/read.php?tid=48013187"
ZIP_URL = "https://img.nga.cn/attachments/mon_202611/30/axyzQ90-1id5K1e.zip"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)

JOBS = ("燃火", "手工", "伐木", "元素", "耕作", "浇水", "采矿", "照料", "锻造")
SIZES = ("小型", "中型", "大型", "超大型")

# 曲线表：评分类别 → (缩短字段, 缩短label, 等效字段)
CURVE_GROUPS = (
    ("加工", "加工缩短_%", "加工效率提升(界面显示)", "加工等效倍率"),
    ("锻造", "锻造缩短_%", "锻造效率提升(界面显示)", "锻造等效倍率"),
    ("采集与牧场", "采集与牧场缩短_%", "采集效率提升(界面显示)", "采集等效倍率"),
    ("浇水", "浇水缩短_%", "作物生长加速(界面显示)", "浇水等效倍率"),
    ("孵化", "孵蛋缩短_%", "孵化效率提升(界面显示)", "孵蛋等效倍率"),
)


def download(refresh: bool = False) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    if ZIP_PATH.exists() and not refresh:
        print(f"复用缓存 {ZIP_PATH.relative_to(ROOT)}")
        return
    req = urllib.request.Request(ZIP_URL, headers={"User-Agent": UA, "Referer": THREAD_URL})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    ZIP_PATH.write_bytes(data)
    print(f"下载附件 {len(data) // 1024} KB")


def find_xlsx() -> bytes:
    with zipfile.ZipFile(ZIP_PATH) as zf:
        for name in zf.namelist():
            if name.lower().endswith(".xlsx"):
                return zf.read(name)
    raise SystemExit("压缩包里没有 xlsx")


def cell(value):
    if value is None:
        return None
    if isinstance(value, str):
        v = value.strip()
        return v or None
    return value


def parse() -> dict:
    wb = openpyxl.load_workbook(io.BytesIO(find_xlsx()), data_only=True)
    sheet = next((ws for ws in wb.worksheets if "总表" in ws.title), wb.worksheets[0])
    rows = list(sheet.iter_rows(values_only=True))
    header = [str(h).strip() if h is not None else "" for h in rows[0]]

    def col(name: str) -> int:
        return header.index(name)

    kibos = []
    for raw in rows[1:]:
        values = [cell(c) for c in raw]
        if not values or not values[col("奇波名称")]:
            continue
        scores = {}
        for job in JOBS:
            v = values[col(f"{job}_最大值")]
            if isinstance(v, (int, float)):
                scores[job] = int(v)
            elif isinstance(v, str) and v.isdigit():
                scores[job] = int(v)
        kibos.append(
            {
                "codex": str(values[col("图鉴编号")] or ""),
                "id": str(values[col("奇波ID")] or ""),
                "name": str(values[col("奇波名称")]),
                "element": values[col("元素")],
                "race": values[col("种族")],
                "stage": values[col("成长阶段")],
                "tier": values[col("阶别")],
                "evo": values[col("进化系")],
                "size": values[col("家园体型")],
                "jobCount": int(values[col("工种数")] or 0),
                "jobSummary": values[col("工种与最高能力值")],
                "scores": scores,
                "talentCount": values[col("可随机天赋池数量")],
                "talents": values[col("可随机家园天赋池(均Lv1~3)")],
                "customNote": values[col("定制奇波覆盖说明")],
                "product": values[col("牧场产物(间隔秒)")],
                "appetite": values[col("饱腹上限")],
                "speed": values[col("家园移速")],
                "official": values[col("官方推荐派驻")],
            }
        )

    curve_sheet = next((ws for ws in wb.worksheets if "曲线" in ws.title), None)
    curve = []
    if curve_sheet is not None:
        crows = list(curve_sheet.iter_rows(values_only=True))
        chead = [str(h).strip() if h is not None else "" for h in crows[0]]
        for raw in crows[1:]:
            values = [cell(c) for c in raw]
            score = values[0]
            if not isinstance(score, (int, float)):
                continue
            entry = {"score": int(score)}
            for label, short_k, ui_k, mult_k in CURVE_GROUPS:
                entry[label] = {
                    "shorten": values[chead.index(short_k)] if short_k in chead else None,
                    "ui": values[chead.index(ui_k)] if ui_k in chead else None,
                    "mult": values[chead.index(mult_k)] if mult_k in chead else None,
                }
            if "耕作双概率_%" in chead:
                entry["耕作"] = {
                    "shorten": None,
                    "ui": values[chead.index("耕作双概率_%")],
                    "mult": None,
                }
            curve.append(entry)

    return {
        "generatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "source": "NGA bbs.nga.cn/read.php?tid=48013187",
        "sourceTitle": "公测版本全奇波家园能力值评分与天赋细则",
        "attachment": ZIP_URL,
        "jobs": list(JOBS),
        "sizes": list(SIZES),
        # 世界等级对奇波工种评分上下限的加成（用户实测 + 客户端配置推断；降级后保留已解锁最大值）
        "scoreCap": 100,
        "baseRange": [10, 70],
        "worldBonus": [
            {"world": "世界 1", "upper": 0, "lower": 0},
            {"world": "世界 2", "upper": 3, "lower": 2},
            {"world": "世界 3", "upper": 11, "lower": 9},
            {"world": "世界 4~7", "upper": 18, "lower": 15},
        ],
        "kibos": kibos,
        "curve": curve,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="强制重新下载附件")
    args = ap.parse_args()

    download(refresh=args.refresh)
    payload = parse()
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    kibos = payload["kibos"]
    print(f"奇波 {len(kibos)} 条 / 曲线 {len(payload['curve'])} 档")
    per_job = {}
    for job in JOBS:
        scored = [(k["scores"][job], k["name"]) for k in kibos if job in k["scores"]]
        if scored:
            per_job[job] = max(s for s, _ in scored)
    print("各工种最高分:", per_job)
    print("世界等级加成:", [(w["world"], w["upper"], w["lower"]) for w in payload["worldBonus"]])
    print(f"✓ 写出 {OUT.relative_to(ROOT)}（{OUT.stat().st_size // 1024} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
