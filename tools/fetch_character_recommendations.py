# -*- coding: utf-8 -*-
"""把角色页「推荐奇波」同步成 azurpromiliawiki 的最新列表。

只改 src/data/characterRecommendations.ts 里的 kibos 字段，队伍 / 灵子 / 定弦等
其余字段保持原样（用户要求：UI 与其它数据不动，只把毕业奇波换成 wiki 的推荐）。

角色清单取自 src/data/characterGuides.ts 的 22 个可用角色。
洛卿（未实装）、源千代（2026-12-17 实装，页面还没有推荐奇波）不在列。

用法：python tools/fetch_character_recommendations.py [--refresh]
"""

from __future__ import annotations

import argparse
import html as html_mod
import re
import sys
import time
import urllib.request
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "tools" / ".cache" / "apwiki" / "characters"
OUT = ROOT / "src" / "data" / "characterRecommendations.ts"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

STOP = (
    "推荐灵子",
    "定弦推荐",
    "紫装・中期推荐",
    "金装・后期推荐",
    "星赐升阶",
    "推荐奇波",
)


def fetch(cid: str, refresh: bool = False) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{cid}.html"
    if not refresh and path.is_file() and path.stat().st_size > 20_000:
        return path.read_text(encoding="utf-8", errors="replace")
    req = urllib.request.Request(f"https://azurpromiliawiki.net/zh-cn/c/{cid}/", headers={"User-Agent": UA})
    html = urllib.request.urlopen(req, timeout=45).read().decode("utf-8", errors="replace")
    path.write_text(html, encoding="utf-8")
    time.sleep(0.25)
    return html


def text_lines(html: str) -> list[str]:
    t = re.sub(r"(?s)<script.*?</script>", "", html)
    t = re.sub(r"(?s)<style.*?</style>", "", t)
    t = re.sub(r"<[^>]+>", "\n", t)
    t = html_mod.unescape(t)
    return [x.strip() for x in t.split("\n") if x.strip()]


def parse_kibos(lines: list[str]) -> list[str]:
    try:
        i = lines.index("推荐奇波")
    except ValueError:
        return []
    end = len(lines)
    for stop in ("推荐灵子", "定弦推荐", "紫装・中期推荐", "金装・后期推荐", "星赐升阶"):
        try:
            end = min(end, lines.index(stop, i + 1))
        except ValueError:
            continue
    out: list[str] = []
    seen = set()
    for line in lines[i + 1 : end]:
        if not line or line.startswith("★") or line.startswith("【"):
            continue
        if line in ("推荐奇波", "推荐灵子", "奇波"):
            continue
        if line in seen:
            continue
        seen.add(line)
        out.append(line)
    return out


def load_characters() -> list[tuple[str, str]]:
    src = (ROOT / "src" / "data" / "characterGuides.ts").read_text(encoding="utf-8")
    return [
        (m.group(1), m.group(2))
        for m in re.finditer(r'(?s)id: "(\d+)",\s*\n\s*name: "([^"]+)"', src)
    ]


def ts_list(items: list[str]) -> str:
    return ", ".join('"' + x.replace("\\", "\\\\").replace('"', '\\"') + '"' for x in items)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true", help="忽略缓存重新抓取")
    args = parser.parse_args()

    text = OUT.read_text(encoding="utf-8")
    changed = 0
    for cid, name in load_characters():
        try:
            kibos = parse_kibos(text_lines(fetch(cid, args.refresh)))
        except Exception as exc:  # noqa: BLE001
            print(f"跳过 {name} ({cid}): {exc}")
            continue
        if not kibos:
            print(f"跳过 {name} ({cid}): 页面没有「推荐奇波」")
            continue

        block = re.compile(r'(\n  "' + re.escape(cid) + r'": \{\n)(.*?)(\n  \},)', re.S)
        m = block.search(text)
        if not m:
            print(f"跳过 {name} ({cid}): TS 里找不到这个角色")
            continue
        body = m.group(2)
        new_line = "    kibos: [" + ts_list(kibos) + "],"
        body2, n = re.subn(r"    kibos: \[[^\]]*\],", new_line, body, count=1)
        if n == 0:
            print(f"跳过 {name} ({cid}): 没有 kibos 行")
            continue
        text = text[: m.start(2)] + body2 + text[m.end(2) :]
        changed += 1
        print(f"{name:<6} {' / '.join(kibos)}")

    OUT.write_text(text, encoding="utf-8")
    print(f"更新 {OUT.relative_to(ROOT)}：{changed} 个角色")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
