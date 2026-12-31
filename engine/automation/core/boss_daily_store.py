"""Persistent daily remaining challenge counts for Map Bosses (auto-resets at 04:00 local time)."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from typing import Any

from .boss_engagement import canonical_name

DEFAULT_DAILY_LIMIT = 5
RESET_HOUR = 4
FILENAME = "boss_daily_counts.json"


def current_game_day(now: datetime | None = None) -> str:
    """Game daily reset is 04:00 local time; times before 04:00 belong to the previous game day."""
    dt = now if now is not None else datetime.now()
    shifted = dt - timedelta(hours=RESET_HOUR)
    return shifted.strftime("%Y-%m-%d")


def store_path(data_root: Path | str | None) -> Path:
    if data_root is not None:
        base = Path(data_root)
    else:
        base = Path(os.environ.get("APPDATA") or Path.home()) / "com.aptools.desktop"
    return base / FILENAME


def _empty_payload(game_day: str, now: datetime) -> dict[str, Any]:
    return {
        "gameDay": game_day,
        "updatedAt": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "bosses": {},
    }


def load_daily_counts(data_root: Path | str | None, *, now: datetime | None = None) -> dict[str, Any]:
    """Load today's persisted Boss remaining counts; auto-resets when gameDay rolls past 04:00."""
    dt = now if now is not None else datetime.now()
    day = current_game_day(dt)
    path = store_path(data_root)
    if not path.is_file():
        return _empty_payload(day, dt)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return _empty_payload(day, dt)
    if not isinstance(raw, dict) or str(raw.get("gameDay") or "") != day:
        return _empty_payload(day, dt)
    bosses_raw = raw.get("bosses")
    bosses: dict[str, dict[str, Any]] = {}
    if isinstance(bosses_raw, dict):
        for k, v in bosses_raw.items():
            if not isinstance(v, dict):
                continue
            cname = canonical_name(str(k))
            if not cname:
                continue
            try:
                limit_val = max(1, int(v.get("limit", DEFAULT_DAILY_LIMIT)))
                rem_val = max(0, min(limit_val, int(v.get("remaining", limit_val))))
            except (TypeError, ValueError):
                continue
            bosses[cname] = {
                "remaining": rem_val,
                "limit": limit_val,
                "verified": bool(v.get("verified", False)),
                "source": str(v.get("source") or ""),
                "updatedAt": str(v.get("updatedAt") or ""),
            }
    return {
        "gameDay": day,
        "updatedAt": str(raw.get("updatedAt") or dt.strftime("%Y-%m-%dT%H:%M:%S")),
        "bosses": bosses,
    }


def record_boss_daily_count(
    data_root: Path | str | None,
    boss_name: str,
    remaining: int,
    limit: int = DEFAULT_DAILY_LIMIT,
    *,
    verified: bool = True,
    source: str = "map_probe",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist one Boss's remaining daily challenge count atomically."""
    dt = now if now is not None else datetime.now()
    data = load_daily_counts(data_root, now=dt)
    cname = canonical_name(boss_name)
    if not cname:
        return data
    limit_val = max(1, int(limit or DEFAULT_DAILY_LIMIT))
    rem_val = max(0, min(limit_val, int(remaining)))
    stamp = dt.strftime("%Y-%m-%dT%H:%M:%S")
    data["updatedAt"] = stamp
    data["bosses"][cname] = {
        "remaining": rem_val,
        "limit": limit_val,
        "verified": bool(verified),
        "source": str(source or "map_probe"),
        "updatedAt": stamp,
    }
    path = store_path(data_root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass
    return data
