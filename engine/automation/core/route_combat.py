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

    def engage_mimic(
        self,
        *,
        stop_event: Any | None = None,
        max_duration_sec: float = 22.0,
        vanish_sec: float = 1.2,
        force_engage: bool = False,
        mount_vision: Any = None,
        encounter: Any = None,
    ) -> dict[str, Any]:
        """Fight a mimic chest (宝箱怪) until confirmed dead using multi-signal combat detection.

        Immediately holds fire whenever no enemy signal is visible (`lost_for >= 0.25s`) so the
        character never swings into thin air after the mimic dies or on a brief false trigger.
        """
        from ..perception.dark_mimic import has_mimic_or_enemy

        started = self.clock()
        if not self.enabled and not force_engage:
            if self.on_event:
                self.on_event("mimic_skipped", {"reason": "auto_combat_disabled", "message": "检测到宝箱怪，但自动战斗未开启，跳过并继续路线"})
            return {"engaged": False, "victory": False, "reason": "disabled", "duration": 0.0}
        self.encounters_fought += 1
        if self.on_event:
            self.on_event("mimic_engage", {"message": "发现宝箱怪！立即锁定目标并启动自动战斗击杀"})
        try:
            self.backend.click("middle", hold=0.04)
        except Exception:
            pass
        deadline = started + max(6.0, float(max_duration_sec))
        no_target_since: float | None = None
        relocked_while_lost = False
        next_skill = started
        next_switch = started + 3.2
        next_relock = started + 3.2
        next_chase = started + 3.8
        slot_idx = 0
        slots = ("1", "2", "3")
        solo_engine = None
        if self.class_slots_raw.startswith("solo:"):
            from .shiny_combat import ShinyMobCombatEngine
            solo_engine = ShinyMobCombatEngine(
                hub=self.hub,
                backend=self.backend,
                hud=self.combat_hud,
                class_slots_raw=self.class_slots_raw,
                clock=self.clock,
                sleep=self.sleep,
                report=self.on_event,
            )
            solo_engine.begin_encounter(started)
        victory = False
        enc = encounter if encounter is not None else self.encounter
        try:
            while self.clock() < deadline:
                if stop_event is not None and stop_event.is_set():
                    break
                if self.session is not None and getattr(self.session, "cancelled", False):
                    break
                now = self.clock()
                frame = self.hub.latest() if hasattr(self.hub, "latest") else None
                image = getattr(frame, "image", None) if frame is not None else None
                enemy_alive = False
                if image is not None:
                    enemy_alive, _reason = has_mimic_or_enemy(
                        image,
                        mount_vision=mount_vision,
                        combat_hud=self.combat_hud,
                        encounter=enc,
                    )
                    if enemy_alive:
                        no_target_since = None
                        relocked_while_lost = False
                    else:
                        if no_target_since is None:
                            no_target_since = now
                        lost_for = now - no_target_since
                        if lost_for >= vanish_sec:
                            victory = True
                            break
                        # Hold fire cleanly once target disappears (>= 0.25s) to prevent air-swinging!
                        if lost_for >= 0.25:
                            if not relocked_while_lost and lost_for >= 0.45:
                                relocked_while_lost = True
                                try:
                                    self.backend.click("middle", hold=0.04)
                                except Exception:
                                    pass
                            self.sleep(0.14)
                            continue
                try:
                    if now >= next_relock:
                        try:
                            self.backend.click("middle", hold=0.04)
                        except Exception:
                            pass
                        next_relock = now + 3.2
                    if now >= next_chase and hasattr(self.backend, "tap_key"):
                        try:
                            self.backend.tap_key("W", hold=0.16)
                        except Exception:
                            pass
                        next_chase = now + 3.8
                    if solo_engine is not None and image is not None:
                        snap = self.combat_hud.detect(image, ts=now)
                        solo_engine._detect_portraits_if_needed(image, now)
                        solo_engine.first_slot_step(snap, image, now)
                        self.sleep(0.10)
                        continue
                    self.backend.click("left", hold=0.05)
                    if now >= next_skill:
                        self.backend.tap_key("E", hold=0.05)
                        self.backend.tap_key("Q", hold=0.05)
                        self.backend.tap_key("R", hold=0.05)
                        next_skill = now + 1.0
                    if now >= next_switch:
                        slot_idx = (slot_idx + 1) % len(slots)
                        self.backend.tap_key(slots[slot_idx], hold=0.05)
                        next_switch = now + 3.2
                except Exception:
                    break
                self.sleep(0.16)
        finally:
            try:
                self.backend.keyguard.release_all()
            except Exception:
                pass
        elapsed = round(max(0.0, self.clock() - started), 2)
        self._last_exit_at = self.clock()
        if victory:
            self.encounters_won += 1
        if self.on_event:
            self.on_event(
                "mimic_done",
                {
                    "victory": victory,
                    "duration": elapsed,
                    "message": f"宝箱怪战斗结束（{'已击杀' if victory else '超时继续路线'}，耗时 {elapsed}s）",
                },
            )
        return {"engaged": True, "victory": victory, "reason": "killed" if victory else "timeout", "duration": elapsed}
