"""Signed map-boss queue progress (account + ordered target ids + rounds + version).

The signature is a platform-stable FNV-1a 64 digest over a canonical UTF-8
string; Python, Rust and TypeScript implement the exact same formula so the
UI, host checkpoint and engine validation agree without trusting plain text.
"""

from __future__ import annotations

import json
from typing import Any, Iterable

QUEUE_VERSION = "bossq-v1"
OFFSET_64 = 0xCBF29CE484222325
PRIME_64 = 0x100000001B3
MASK_64 = 0xFFFFFFFFFFFFFFFF


def fnv1a64(text: str) -> str:
    value = OFFSET_64
    for byte in str(text).encode("utf-8"):
        value ^= byte
        value = (value * PRIME_64) & MASK_64
    return f"{value:016x}"


def canonical_targets(queue: Iterable[Any], catalog: Any) -> str:
    parts: list[str] = []
    for item in queue:
        if isinstance(item, dict):
            raw_name, rounds = item.get("name"), item.get("rounds")
        else:
            raw_name, rounds = item[0], item[1]
        target = catalog.resolve(str(raw_name))
        parts.append(f"{target.target_id}:{int(rounds)}")
    return ";".join(parts)


def queue_signature(queue: Iterable[Any], account: str, catalog: Any,
                    version: str = QUEUE_VERSION) -> dict[str, Any]:
    account_text = str(account or "default")
    targets = canonical_targets(queue, catalog)
    canonical = f"{version}|{account_text}|{targets}"
    return {
        "version": version,
        "account": account_text,
        "targets": targets,
        "signature": fnv1a64(canonical),
    }


def make_checkpoint_detail(queue: Iterable[Any], account: str, catalog: Any, *,
                           completed: int, total: int, cycle: int = 0,
                           version: str = QUEUE_VERSION) -> dict[str, Any]:
    info = queue_signature(queue, account, catalog, version)
    info.update({"completed": int(completed), "total": int(total), "cycle": int(cycle)})
    return info


def parse_checkpoint_detail(detail: Any) -> dict[str, Any] | None:
    if isinstance(detail, dict):
        return dict(detail)
    if isinstance(detail, (bytes, bytearray)):
        try:
            detail = detail.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(detail, str) and detail.strip():
        try:
            parsed = json.loads(detail)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def validate_checkpoint(detail: Any, *, queue: Iterable[Any], account: str, start_step: Any,
                        catalog: Any, version: str = QUEUE_VERSION) -> dict[str, Any]:
    """Return a structured decision for a requested checkpoint resume.

    ``ok`` is True only for a fresh start, a signature-verified resume, or a
    signature-verified already-completed queue.  Every other case restarts from
    zero with an explicit reason; a stale checkpoint can never skip targets.
    """
    queue_list = list(queue)
    total = sum(int(item[1]) for item in queue_list)
    current = queue_signature(queue_list, account, catalog, version)
    step = start_step
    if isinstance(step, bool) or not isinstance(step, int):
        try:
            step = int(step)
        except (TypeError, ValueError):
            step = -1
    if step < 0:
        return {"ok": False, "from": 0, "reason": "negative_start_step", "total": total,
                "signature": current, "checkpoint": None}
    if step == 0:
        return {"ok": True, "from": 0, "reason": "fresh_start", "total": total,
                "signature": current, "checkpoint": None}
    parsed = parse_checkpoint_detail(detail)
    if parsed is None:
        return {"ok": False, "from": 0, "reason": "legacy_checkpoint_without_signature", "total": total,
                "signature": current, "checkpoint": None}
    if str(parsed.get("version", "")) != version:
        return {"ok": False, "from": 0, "reason": "checkpoint_version_mismatch", "total": total,
                "signature": current, "checkpoint": parsed}
    if str(parsed.get("signature", "")) != current["signature"]:
        return {"ok": False, "from": 0, "reason": "queue_signature_mismatch", "total": total,
                "signature": current, "checkpoint": parsed}
    completed = parsed.get("completed")
    if isinstance(completed, bool) or not isinstance(completed, int):
        return {"ok": False, "from": 0, "reason": "invalid_checkpoint_progress", "total": total,
                "signature": current, "checkpoint": parsed}
    if completed < 0:
        return {"ok": False, "from": 0, "reason": "negative_checkpoint_progress", "total": total,
                "signature": current, "checkpoint": parsed}
    if completed > total:
        return {"ok": False, "from": 0, "reason": "checkpoint_out_of_range", "total": total,
                "signature": current, "checkpoint": parsed}
    try:
        saved_total = int(parsed.get("total", -1))
    except (TypeError, ValueError):
        saved_total = -1
    if saved_total != total:
        return {"ok": False, "from": 0, "reason": "checkpoint_total_mismatch", "total": total,
                "signature": current, "checkpoint": parsed}
    if step != completed:
        return {"ok": False, "from": 0, "reason": "checkpoint_step_mismatch", "total": total,
                "signature": current, "checkpoint": parsed}
    if completed == total:
        return {"ok": True, "from": completed, "reason": "already_completed", "total": total,
                "signature": current, "checkpoint": parsed}
    return {"ok": True, "from": completed, "reason": "resume", "total": total,
            "signature": current, "checkpoint": parsed}
