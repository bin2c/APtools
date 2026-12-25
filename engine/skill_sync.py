"""把奇波循环刷到的技能次数写回图鉴（kibo_progress_v4.skill_casts）。

奇波循环按「批」运行，每批每只奇波施放 `target` 次主动技能；本工具负责把
这批次数累加进图鉴，上限为各自的 target_casts。

用法：
    python engine\\skill_sync.py --name 小芽狐 --amount 25 --dry-run
    python engine\\skill_sync.py --name 小芽狐 --name 蓬尾狐 --amount 25
    python engine\\skill_sync.py --list            # 看看图鉴里现有进度

也可以作为模块用：add_casts(names, amount, dry_run=False) -> list[dict]
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
import sqlite3
import sys
from pathlib import Path

DB_CANDIDATES = (
    Path(os.environ.get("APPDATA", "")) / "com.aptools.desktop" / "aptools.db",
    Path(os.environ.get("APPDATA", "")) / "com.azprtools.desktop" / "azprtools.db",
)


def resolve_db(explicit: str | None = None) -> Path:
    if explicit:
        path = Path(explicit)
        if path.is_file():
            return path
        raise SystemExit(f"数据库不存在：{path}")
    for path in DB_CANDIDATES:
        if path.is_file():
            return path
    raise SystemExit("找不到 APtools 数据库（aptools.db）")


def active_uid(con: sqlite3.Connection) -> str:
    row = con.execute(
        "SELECT uid FROM kibo_progress_v4 GROUP BY uid ORDER BY COUNT(*) DESC LIMIT 1"
    ).fetchone()
    if not row:
        raise SystemExit("kibo_progress_v4 里没有任何进度记录")
    return str(row[0])


def add_casts(names: list[str], amount: int, *, uid: str | None = None,
              db_path: str | None = None, dry_run: bool = False) -> list[dict]:
    """按名字累加技能次数，返回每条的前后值。名字不匹配则原样跳过。"""
    if amount <= 0:
        return []
    db = resolve_db(db_path)
    con = sqlite3.connect(str(db), timeout=5.0)
    results: list[dict] = []
    try:
        uid = uid or active_uid(con)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for name in names:
            rows = con.execute(
                "SELECT kibo_id, skill_casts, target_casts FROM kibo_progress_v4 "
                "WHERE uid = ? AND name = ?",
                (uid, name),
            ).fetchall()
            if not rows:
                results.append({"name": name, "found": False})
                continue
            for kibo_id, casts, target in rows:
                new_value = min(int(target), int(casts) + int(amount))
                results.append({
                    "name": name, "found": True, "kibo_id": kibo_id,
                    "before": int(casts), "after": new_value, "target": int(target),
                })
                if not dry_run and new_value != casts:
                    con.execute(
                        "UPDATE kibo_progress_v4 SET skill_casts = ?, updated_at = ? "
                        "WHERE uid = ? AND kibo_id = ?",
                        (new_value, stamp, uid, kibo_id),
                    )
        if not dry_run:
            con.commit()
    finally:
        con.close()
    return results


def load_codex_targets(*, uid: str | None = None, db_path: str | None = None) -> dict | None:
    """从 APtools 图鉴进度表（kibo_progress_v4）构建刷技能过滤与动态轮数配置。

    返回:
        {
            "enabled": True,
            "uid": "...",
            "pendingNames": [...],
            "completedNames": [...],
            "remainingCasts": {name: rem, ...},
        }
    若数据库不存在或暂无已解锁记录则返回 None。
    """
    try:
        db = resolve_db(db_path)
    except SystemExit:
        return None
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=3.0)
    try:
        try:
            target_uid = uid or active_uid(con)
        except SystemExit:
            return None
        rows = con.execute(
            "SELECT name, unlocked, skill_casts, target_casts "
            "FROM kibo_progress_v4 WHERE uid = ?",
            (target_uid,),
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        con.close()

    if not rows:
        return None

    # 同名多变体取最大剩余次数（保守不漏刷）；全部达标才归入 completedNames。
    max_remaining: dict[str, int] = {}
    for raw_name, unlocked, casts, target in rows:
        name = str(raw_name or "").replace(" ", "").strip()
        if not name or not int(unlocked or 0):
            continue
        goal = max(1, int(target or 50))
        rem = max(0, goal - int(casts or 0))
        prev = max_remaining.get(name)
        max_remaining[name] = rem if prev is None else max(prev, rem)

    if not max_remaining:
        return None

    pending = sorted(name for name, rem in max_remaining.items() if rem > 0)
    completed = sorted(name for name, rem in max_remaining.items() if rem == 0)
    remaining_casts = {name: rem for name, rem in max_remaining.items() if rem > 0}
    return {
        "enabled": True,
        "uid": target_uid,
        "pendingNames": pending,
        "completedNames": completed,
        "remainingCasts": remaining_casts,
    }


def list_progress(db_path: str | None = None, limit: int = 20) -> None:
    db = resolve_db(db_path)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=3.0)
    try:
        uid = active_uid(con)
        print(f"数据库 {db}\n当前 UID {uid}")
        rows = con.execute(
            "SELECT name, skill_casts, target_casts FROM kibo_progress_v4 "
            "WHERE uid = ? ORDER BY skill_casts DESC LIMIT ?",
            (uid, limit),
        ).fetchall()
        for name, casts, target in rows:
            print(f"  {name:10s} {casts:3d}/{target}")
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="同步奇波循环的技能次数到图鉴")
    parser.add_argument("--name", action="append", default=[], help="奇波名字，可重复")
    parser.add_argument("--amount", type=int, default=0, help="本次增加次数")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--db", default="")
    args = parser.parse_args()

    if args.list:
        list_progress(args.db or None)
        return
    if not args.name or args.amount <= 0:
        parser.print_help()
        return
    for row in add_casts(args.name, args.amount, db_path=args.db or None, dry_run=args.dry_run):
        if not row["found"]:
            print(f"  [跳过] {row['name']}：图鉴里没有这条记录")
        else:
            print(f"  {row['name']:10s} {row['before']:3d} -> {row['after']:3d} "
                  f"(上限 {row['target']})" + ("  [dry-run]" if args.dry_run else ""))


if __name__ == "__main__":
    sys.exit(main())
