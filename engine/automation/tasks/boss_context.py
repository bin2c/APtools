"""Shared context for the auto-boss approach/combat controllers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.navigator import Pose, Route, Navigator


@dataclass
class BossContext:
    pose: Pose | None = None
    frame: Any = None
    last_seq: int = -1
    step_index: int = 0
    steps: list[dict] = field(default_factory=list)
    step_completed: bool = False
    victory: bool = False
    wipes: int = 0
    approach_started: float = 0.0
    approach_retries: int = 0
    marker_missing_since: float | None = None
    approach_nav: Navigator | None = None
    approach_route: Route | None = None
    forward_held: bool = False
    sprint_held: bool = False
    combat_started: float = 0.0
    entered: bool = False
    requested_slot: int | None = None
    current_slot: int = 1
    slot_entered_at: float = 0.0
    last_switch: float = float("-inf")
    retries: int = 0
    used: set = field(default_factory=set)
    last_e: dict = field(default_factory=dict)
    last_r: dict = field(default_factory=dict)
    last_q: float = float("-inf")
    last_dodge: float = 0.0
    last_lock: float = float("-inf")
    combo_step: int = 0
    boss_seen_ever: bool = False
    boss_missing_since: float | None = None
    disengage_step_done: bool = False
    busy_until: float = 0.0
    loot_taps: int = 0
    loot_next_at: float = 0.0
    revive_started: float = 0.0
    next_step_at: float = 0.0
    boss_teleport_attempted: bool = False
    boss_teleport_reason: str | None = None
    route_aligned: bool = False
    route_arrived: bool = False
    route_prepared_key: tuple | None = None
    route_altitude_done: set = field(default_factory=set)
    engage_ready: bool = False
    stats: dict = field(default_factory=lambda: {"victories": 0, "wipes": 0, "failures": 0, "ultCasts": 0, "skillCasts": 0, "kiboCasts": 0})
    done: bool = False

