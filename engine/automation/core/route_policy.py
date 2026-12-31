"""Unified route capability policy — single source of truth for route behaviors.

Any newly added or user-recorded route inherits its full framework behavior strictly
from declarative route metadata (`type`, segment `action` / `mode`), never from
hardcoded route IDs.
"""

from __future__ import annotations

from typing import Any


SHINY_ACTIONS = frozenset({"scan_and_fight", "scan_only"})
GROUND_MODES = frozenset({"walk", "mount"})


def is_shiny_route(route: Any) -> bool:
    """Return True for any shiny farming route (built-in or user-recorded)."""
    if route is None:
        return False
    if str(getattr(route, "type", "") or "").lower() == "shiny":
        return True
    if str(getattr(route, "id", "") or "").lower().endswith("_shiny"):
        return True
    segments = getattr(route, "segments", None) or ()
    return any(str(getattr(seg, "action", "") or "") in SHINY_ACTIONS for seg in segments)


def is_shiny_clear_route(route: Any, mode: str | None = None) -> bool:
    """Return True when a route performs shiny scan/clear actions."""
    if route is None:
        return False
    segments = getattr(route, "segments", None) or ()
    has_scan = any(str(getattr(seg, "action", "") or "") in SHINY_ACTIONS for seg in segments)
    if not has_scan:
        return False
    return str(getattr(route, "type", "") or "").lower() == "shiny" or str(mode or "").lower() in ("fast", "clear")


def is_chest_route(route: Any) -> bool:
    """Return True for any daily random chest / user-recorded chest exploration route."""
    if route is None or is_shiny_route(route):
        return False
    if str(getattr(route, "type", "") or "").lower() == "chest":
        return True
    rid = str(getattr(route, "id", "") or "").lower()
    if rid.startswith("chest_") or "_chest_" in rid:
        return True
    name = str(getattr(route, "name", "") or "")
    return "宝箱" in name


def is_egg_route(route: Any) -> bool:
    """Return True for any user-recorded or built-in Kibo egg collection route."""
    if route is None or is_shiny_route(route):
        return False
    if str(getattr(route, "type", "") or "").lower() == "egg":
        return True
    rid = str(getattr(route, "id", "") or "").lower()
    if "_egg_" in rid or rid.startswith("egg_"):
        return True
    name = str(getattr(route, "name", "") or "")
    return any(kw in name for kw in ("奇波蛋", "捡蛋", "孵蛋"))


def is_goal_node_leg(route: Any, leg_mode: str | None, *, pending_event: Any = None) -> bool:
    """Walk/mount legs of any shiny route use goal-directed target-node navigation."""
    return (
        pending_event is None
        and is_shiny_route(route)
        and str(leg_mode or "") in GROUND_MODES
    )
