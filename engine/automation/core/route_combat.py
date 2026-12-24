"""Forced-combat handler for AutoRouteTask reusing the unified Boss combat runtime.

When a flying/riding player is forced off their mount into Boss combat during
auto-route, this handler detects the encounter, rotates 360° to lock the Boss,
kills it using the shared AutoCombat settings (1/2/3 slot classes/characters),
and hands control back to AutoRouteTask to re-mount and resume the route.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .boss_combat_runtime import run_combat_round
from .boss_engagement import BossTarget, EngagementTracker
from .config_schema import default_store
from ..perception.combat_hud import CombatHud
from ..perception.encounter_vision import EncounterVision


class RouteCombatHandler:
    def __init__(
        self,
        *,
        hub: Any,
        backend: Any,
        combat_hud: CombatHud | None = None,
        encounter: EncounterVision | None = None,
        ocr: Any = None,
        class_slots_raw: str = "auto,auto,auto",
        max_duration_sec: float = 180.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        session: Any = None,
        cooldown_sec: float = 6.0,
        confirm_frames: int = 2,
    ):
        self.hub = hub
        self.backend = backend
        self.combat_hud = combat_hud or CombatHud(clock=clock)
        self.encounter = encounter or EncounterVision(default_store().load("navigation"))
        self.ocr = ocr
        raw = str(class_slots_raw or "auto,auto,auto").strip()
        self.enabled = raw.lower() != "disabled"
        self.class_slots_raw = "auto,auto,auto" if not self.enabled else raw
        self.max_duration_sec = max(30.0, float(max_duration_sec))
        self.clock = clock
        self.sleep = sleep
        self.on_event = on_event
        self.session = session
        self.cooldown_sec = float(cooldown_sec)
        self.confirm_frames = max(1, int(confirm_frames))

        self._detect_streak = 0
        self._last_exit_at = float("-inf")
        self.encounters_fought = 0
        self.encounters_won = 0

    def detect_forced_combat(
        self,
        frame: Any,
        *,
        expected_mode: str = "fly",
        mount_vision: Any = None,
    ) -> bool:
        """Require consecutive frames of Boss HP bar (or forced dismount + combat target)."""
        if not self.enabled or frame is None or getattr(frame, "image", None) is None:
            self._detect_streak = 0
            return False
        now = self.clock()
        if now - self._last_exit_at < self.cooldown_sec:
            self._detect_streak = 0
            return False
        try:
            snap = self.combat_hud.detect(frame.image, ts=now, update_streak=False)
        except Exception:
            self._detect_streak = 0
            return False
        if getattr(snap, "loading", False):
            self._detect_streak = 0
            return False

        boss = getattr(snap, "boss", {}) or {}
        boss_visible = bool(boss.get("visible")) and float(boss.get("hp_ratio") or 0.0) > 0.01
        forced_dismount_combat = False
        if not boss_visible and expected_mode == "fly" and mount_vision is not None:
            try:
                if mount_vision.detect(frame.image) == "walk":
                    if hasattr(self.combat_hud, "detect_combat_target") and self.combat_hud.detect_combat_target(frame.image):
                        forced_dismount_combat = True
            except Exception:
                pass

        if boss_visible or forced_dismount_combat:
            self._detect_streak += 1
        else:
            self._detect_streak = 0
        return self._detect_streak >= self.confirm_frames

    def engage_and_kill(self, *, stop_event: Any | None = None, region: str = "") -> dict[str, Any]:
        """Run unified Boss combat (360° scan-lock + configured party combos) until kill/exit."""
        self._detect_streak = 0
        self.encounters_fought += 1
        ev = stop_event if stop_event is not None else threading.Event()
        target = BossTarget(
            name="遭遇首领",
            region=str(region or ""),
            anchor_id="",
            spawn_xy=(0.0, 0.0),
        )
        tracker = EngagementTracker(
            backend=self.backend,
            hud=self.combat_hud,
            clock=self.clock,
        )
        report = self.on_event if self.on_event is not None else (lambda _ev, _d: None)
        result = run_combat_round(
            bus=self.hub,
            backend=self.backend,
            hud=self.combat_hud,
            encounter=self.encounter,
            tracker=tracker,
            target=target,
            ocr=self.ocr,
            class_slots_raw=self.class_slots_raw,
            stop_event=ev,
            clock=self.clock,
            sleep=self.sleep,
            report=report,
            session=self.session,
            max_duration_sec=self.max_duration_sec,
            auto_loot=False,
        )
        self._last_exit_at = self.clock()
        if result.get("victory"):
            self.encounters_won += 1
        return result
