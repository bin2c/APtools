# -*- coding: utf-8 -*-
"""把 NGA《蓝原数据机制导论》里的坐骑 / 移速机制蒸馏成游戏数据模块的底座数据。

来源：https://bbs.nga.cn/read.php?tid=47985685（v2.17，作者 666bj / Gemini）
      §6.6.2 移动速度双端同构数学模型、§6.6.3 冲刺动力学、§6.6.4 饱腹值惩罚
产出：public/mechanics-core.json
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
MOUNTS = ROOT / "public" / "mounts.json"
OUT = ROOT / "public" / "mechanics-core.json"

SOURCE = "https://bbs.nga.cn/read.php?tid=47985685"

PAYLOAD = {
    "source": SOURCE,
    "sourceTitle": "蓝原数据机制导论 v2.17（§6.6.2 / §6.6.3 / §6.6.4）",
    "unit": {"pointsPerMps": 100, "note": "游戏内 100 点速度 = 底层物理速度 1 m/s"},
    "formula": {
        "panel": "面板移速 = ⌊物种基础 × K_个体 × (1 + B_骑术) × K_饱腹⌋",
        "sprint": "冲刺峰值 = 1200（全游统一疾跑基准） × 冲刺爆发倍率 × K_个体 × K_饱腹",
    },
    "rideBonus": {
        "steps": [
            {"name": "骑术训练 I", "value": 0.05},
            {"name": "骑术训练 II", "value": 0.05},
        ],
        "max": 0.1,
        "note": "家园冒险科技，满级累计 +10%",
    },
    "individualRoll": {
        "min": 0.92,
        "max": 1.1,
        "tiers": [
            {"label": "慢速", "range": [0.92, 0.95], "share": 2.76},
            {"label": "标准主流", "range": [0.95, 1.016], "share": 68.37},
            {"label": "卓越极速", "range": [1.016, 1.076], "share": 24.7},
            {"label": "极限神速", "range": [1.076, 1.1], "share": 4.17},
        ],
        "fixedCount": 6,
        "note": "6 只剧情 / 专属坐骑固定 1.00×，不参与随机浮动",
    },
    "satiety": [
        {"min": 30, "factor": 1.0, "label": "饱腹 ≥ 30%", "note": "移速无损"},
        {"min": 10, "factor": 0.8, "label": "饱腹 10~29%", "note": "轻度饥饿，衰减 20%"},
        {"min": 0, "factor": 0.5, "label": "饱腹 < 10%", "note": "极度饥荒，腰斩 50%"},
    ],
    "sprint": {
        "base": 1200,
        "cooldownDefault": 5.5,
        "cooldownRange": [5.5, 6.0],
        "note": "面板只展示常态巡航速度，不显示 1200 疾跑基准",
    },
    # 只对帖子里点名的坐骑做覆盖，其余按全游统一值处理
    "overrides": {
        "霆羽兽": {
            "burst": 3.02,
            "cooldown": 4.0,
            "note": "全游最短冲刺冷却 + 3.02× 瞬态爆发，跑图天花板",
        }
    },
    "highlights": [
        "基础巡航 350~900：烈豹 / 霆羽兽 900、霜刃狼 800",
        "野生浮动坐骑面板区间 414~990；叠满 +10% 骑术后面板上限 ⌊900×1.10×1.10⌋ = 1089",
        "冲刺基准全游统一 1200（12.0 m/s），霆羽兽峰值 1200 × 3.02 = 3624（36.24 m/s）",
        "冲刺冷却：绝大多数 5.5s，霆羽兽独享 4.0s",
    ],
}


def main() -> int:
    mounts = json.loads(MOUNTS.read_text(encoding="utf-8")) if MOUNTS.exists() else {"mounts": []}
    ride = PAYLOAD["rideBonus"]["max"]
    k_max = PAYLOAD["individualRoll"]["max"]
    sprint_base = PAYLOAD["sprint"]["base"]
    cooldown_default = PAYLOAD["sprint"]["cooldownDefault"]
    overrides = PAYLOAD["overrides"]

    ranked = []
    for mount in mounts.get("mounts", []):
        base = mount.get("run") or mount.get("fly") or mount.get("swim")
        if not base:
            continue
        override = overrides.get(mount["name"], {})
        burst = override.get("burst", 1.0)
        cooldown = override.get("cooldown", cooldown_default)
        panel_max = math.floor(base * k_max * (1 + ride))
        sprint_peak = math.floor(sprint_base * burst)
        ranked.append(
            {
                "name": mount["name"],
                "moves": mount.get("moves", []),
                "base": base,
                "panelMax": panel_max,
                "sprintPeak": sprint_peak,
                "burst": burst,
                "cooldown": cooldown,
                "note": override.get("note"),
            }
        )

    # 理论跑图排序：面板极速 → 冲刺峰值 → 冲刺冷却（越短越前）
    ranked.sort(key=lambda r: (-r["panelMax"], -r["sprintPeak"], r["cooldown"], r["name"]))
    for index, row in enumerate(ranked, start=1):
        row["rank"] = index

    PAYLOAD["generatedAt"] = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    PAYLOAD["ranking"] = ranked
    OUT.write_text(json.dumps(PAYLOAD, ensure_ascii=False, indent=1), encoding="utf-8")

    top = ranked[0] if ranked else None
    print(f"坐骑 {len(ranked)} 只参与排序")
    if top:
        print(
            f"理论第一：{top['name']} 基础 {top['base']} → 面板极速 {top['panelMax']}"
            f"（冲刺峰值 {top['sprintPeak']}，冷却 {top['cooldown']}s）"
        )
    print("前 5：", " / ".join(f"{r['rank']}.{r['name']} {r['panelMax']}" for r in ranked[:5]))
    print(f"✓ 写出 {OUT.relative_to(ROOT)}（{OUT.stat().st_size // 1024} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
