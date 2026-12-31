"""Unified wild-mob / butterfly clear combat engine for AutoShinyTask.

Reuses the shared Auto-Combat configuration (slot_classes_raw, 23-character
exclusive combos, HUD portrait auto-detection with cross-site caching, red/yellow
flash defense, full-party wipe detection & '复苏' click, and focus-lost pause)
in a non-blocking tick-driven state machine so AutoShinyTask can scan EVERY frame
for shiny/starcolor markers and abort instantaneously before landing a killing blow.
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable

from ..backends.input_backend import InputBackendError
from ..perception.combat_flash import read_combat_flash
from ..perception.combat_hud import CombatHud, DEFAULT_WIPE_REVIVE_POS
from ..perception.team_portraits import detect_slot_character
from ..perception.xiaoyu_fan import read_xiaoyu_fan
from .boss_combat_runtime import _click_revive_and_wait
from .first_slot import FirstSlot
from .character_rotation import PLANS, generic_step, next_action
from .boss_io import is_backend_foreground, is_breakpoint_paused, wait_for_focus


class ShinyMobCombatEngine:
    """Tick-driven combat controller for clearing wild mobs (e.g. 蝶族清图 12点刷闪)."""

    def __init__(
        self,
        *,
        hub: Any,
        backend: Any,
        hud: CombatHud | None = None,
        ocr: Any = None,
        class_slots_raw: str = "auto,auto,auto",
        auto_dodge_flash: bool = True,
        fight_timeout_sec: float = 45.0,
        lock_lost_confirm_sec: float = 1.6,
        hud_hide_timeout_sec: float = 6.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        report: Callable[[str, dict[str, Any]], None] | None = None,
        session: Any = None,
        stop_event: Any = None,
    ):
        self.hub = hub
        self.backend = backend
        self.hud = hud or CombatHud(clock=clock)
        self.ocr = ocr
        self.auto_dodge_flash = bool(auto_dodge_flash)
        self.fight_timeout_sec = max(5.0, float(fight_timeout_sec))
        self.lock_lost_confirm_sec = max(0.3, float(lock_lost_confirm_sec))
        self.hud_hide_timeout_sec = max(2.0, float(hud_hide_timeout_sec))
        self.clock = clock
        self.sleep = sleep
        self.report = report or (lambda _msg, _fields: None)
        self.session = session
        self.stop_event = stop_event

        raw = str(class_slots_raw or "auto,auto,auto").strip()
        self.enabled = raw.lower() != "disabled"
        parts = [p.strip().lower() for p in (raw if self.enabled else "auto,auto,auto").split(",")]
        while len(parts) < 3:
            parts.append("auto")
        self.solo = FirstSlot(raw.lower())
        self.slot_specs: list[str] = self.solo.specs() if self.solo.mode else parts[:3]
        self.portrait_checked: list[bool] = [spec != "auto" for spec in self.slot_specs]
        self.portrait_attempts: list[int] = [0, 0, 0]
        self.portrait_next_at: float = float("-inf")
        self.rotation = self.hud.rotation_cfg
        self.simple_order = [1] if self.solo.mode else [3, 2, 1]

        # Per-encounter state
        self.fight_started: float = 0.0
        self.next_action_at: float = 0.0
        self.slot_entered_at: float = 0.0
        self.fight_lost_since: float | None = None
        self.last_battle_hud: float = float("-inf")
        self.last_upper_lock: float = float("-inf")
        self._relock_tried: bool = False
        self.unlocked_since: float | None = None
        self._relock_attempts: int = 0
        self.no_party_since: float | None = None
        self.last_wipe_ocr_at: float = float("-inf")
        self.last_flash_at: float = float("-inf")
        self.last_chase_step_at: float = float("-inf")
        self.last_e: dict[int, float] = {1: -10.0, 2: -10.0, 3: -10.0}
        self.last_r: dict[int, float] = {1: -10.0, 2: -10.0, 3: -10.0}
        self.last_q: float = -10.0
        self.last_r_any: float = -10.0
        self.used: set[str] = set()
        self.simple_idx: int = 0
        self.slot_attacks: int = 0
        self.actions: int = 0
        self.casts: dict[str, int] = {"ult": 0, "skill": 0, "kibo": 0}
        self.seen_alive_slots: set[int] = set()
        self.last_dead_slots: list[int] = []
        self.revive_clicked: bool = False
        self.xiaoyu_burst_until: float = float("-inf")
        self.xiaoyu_next_heavy: float = 0.0
        self.xiaoyu_saw_bond: bool = False
        self.xiaoyu_bond_end: float = float("-inf")
        self.xiaoyu_empty_frames: int = 0

    def begin_encounter(self, now: float) -> None:
        """Start a fresh mob encounter while preserving cached HUD portrait detections."""
        self.fight_started = now
        self.next_action_at = now
        self.slot_entered_at = now
        self.fight_lost_since = None
        self.last_battle_hud = now
        self.last_upper_lock = float("-inf")
        self._relock_tried = False
        self.unlocked_since = None
        self._relock_attempts = 0
        self.no_party_since = None
        self.last_wipe_ocr_at = now - 2.0
        self.last_flash_at = now - 2.0
        self.last_chase_step_at = now
        self.used.clear()
        self.simple_idx = 0
        self.slot_attacks = 0
        self.actions = 0
        self.casts = {"ult": 0, "skill": 0, "kibo": 0}
        self.last_dead_slots = []
        self.revive_clicked = False
        self.xiaoyu_burst_until = float("-inf")
        self.xiaoyu_next_heavy = now
        self.xiaoyu_saw_bond = False
        self.xiaoyu_bond_end = float("-inf")
        self.xiaoyu_empty_frames = 0
        self.solo.reset()

    def _shift_timers(self, paused_sec: float) -> None:
        self.fight_started += paused_sec
        self.next_action_at += paused_sec
        self.slot_entered_at += paused_sec
        self.last_wipe_ocr_at += paused_sec
        self.last_flash_at += paused_sec
        if math.isfinite(self.last_chase_step_at):
            self.last_chase_step_at += paused_sec
        self.last_q += paused_sec
        self.last_r_any += paused_sec
        self.xiaoyu_next_heavy += paused_sec
        for k in self.last_e:
            self.last_e[k] += paused_sec
        for k in self.last_r:
            self.last_r[k] += paused_sec
        if self.fight_lost_since is not None:
            self.fight_lost_since += paused_sec
        if self.unlocked_since is not None:
            self.unlocked_since += paused_sec
        if math.isfinite(self.last_battle_hud):
            self.last_battle_hud += paused_sec
        if math.isfinite(self.last_upper_lock):
            self.last_upper_lock += paused_sec
        if self.no_party_since is not None:
            self.no_party_since += paused_sec
        if math.isfinite(self.portrait_next_at):
            self.portrait_next_at += paused_sec
        if math.isfinite(self.xiaoyu_burst_until):
            self.xiaoyu_burst_until += paused_sec
        if math.isfinite(self.xiaoyu_bond_end):
            self.xiaoyu_bond_end += paused_sec
        self.solo.shift_timers(paused_sec)

    def _advance_slot(self, active_cycle: list[int], now: float) -> None:
        self.simple_idx = (self.simple_idx + 1) % len(active_cycle)
        self.used.clear()
        self.slot_attacks = 0
        self.next_action_at = now + 0.12

    def _detect_portraits_if_needed(self, img: Any, now: float) -> None:
        if img is None or now < self.portrait_next_at:
            return
        if not any(not self.portrait_checked[i] and self.portrait_attempts[i] < 4 for i in range(3)):
            return
        self.portrait_next_at = now + 0.6
        used_chars = {s for s in self.slot_specs if s.startswith("char:")}
        for i in range(3):
            if self.portrait_checked[i] or self.portrait_attempts[i] >= 4:
                continue
            self.portrait_attempts[i] += 1
            try:
                spec_hit, label_hit, score_hit = detect_slot_character(img, i, exclude_specs=used_chars)
            except Exception:
                continue
            if spec_hit is not None:
                self.slot_specs[i] = spec_hit
                self.portrait_checked[i] = True
                used_chars.add(spec_hit)
                self.report(
                    f"刷闪战斗自动识别 {i + 1} 号位角色：{label_hit}（匹配度 {score_hit:.2f}）",
                    {"slot": i + 1, "character": label_hit, "spec": spec_hit, "score": round(score_hit, 3)},
                )

    def step(self, frame: Any, now: float, *, locked: bool, upper_locked: bool = False) -> str:
        """Advance one combat tick.

        Returns one of: ``'fighting'``, ``'killed'``, ``'timeout'``, ``'wiped'``, ``'paused'``.
        """
        paused = wait_for_focus(
            self.backend,
            stop_event=self.stop_event,
            session=self.session,
            clock=self.clock,
            sleep=self.sleep,
            on_pause=lambda: self.report("游戏窗口失焦，清怪战斗已自动暂停，切回窗口后无缝继续", {"focusLost": True}),
            on_resume=lambda dt: self.report(f"窗口已切回前台，恢复清怪战斗（暂停 {dt:.1f}s）", {"focusResumed": True}),
        )
        if paused > 0.0:
            self._shift_timers(paused)
            return "paused"

        img = getattr(frame, "image", None) if frame is not None else None
        snap = self.hud.detect(img, ts=now) if img is not None else None
        if snap is not None and snap.loading:
            self.backend.emergency_stop()
            self.fight_lost_since = None
            return "fighting"

        # Ignore mid-screen _detect_elite_bar heuristic so fiery red skill VFX (e.g. 源千代)
        # cannot self-sustain phantom combat on empty air.
        boss_present = bool(
            snap.boss.get("present") and snap.boss.get("source") != "elite_bar"
        ) if snap is not None else False
        alive_raw = list(snap.party.get("alive_slots_raw", ())) if snap is not None else []
        if alive_raw:
            self.seen_alive_slots.update(alive_raw)
            self.no_party_since = None
        elif not boss_present and not locked:
            if self.no_party_since is None:
                self.no_party_since = now

        # Full-party wipe check (CHALLENGE FAILED + '复苏' button).
        wipe_info = (getattr(snap, "wipe", None) or {}) if snap is not None else {}
        if (
            not wipe_info.get("wiped")
            and img is not None
            and self.ocr is not None
            and hasattr(self.hud, "detect_wipe_screen")
            and (
                (snap is not None and snap.death)
                or (
                    self.no_party_since is not None
                    and now - self.no_party_since >= 1.5
                    and now - self.last_r_any >= 2.5
                    and now - self.last_wipe_ocr_at >= 1.2
                )
            )
        ):
            self.last_wipe_ocr_at = now
            wipe_info = self.hud.detect_wipe_screen(img, ocr=self.ocr, party=snap.party, boss=snap.boss)
        if wipe_info.get("wiped"):
            revive_pos = wipe_info.get("revive_pos") or DEFAULT_WIPE_REVIVE_POS
            ev = self.stop_event if self.stop_event is not None else _NullEvent()
            last_seq = int(getattr(frame, "seq", getattr(self.hub, "last_seq", 0)) or 0)
            self.revive_clicked, _ = _click_revive_and_wait(
                bus=self.hub,
                backend=self.backend,
                hud=self.hud,
                ocr=self.ocr,
                revive_pos=revive_pos,
                last_seq=last_seq,
                stop_event=ev,
                session=self.session,
                clock=self.clock,
                sleep=self.sleep,
                report=self.report,
            )
            return "wiped"
        if snap is not None and snap.death:
            self.backend.emergency_stop()
            return "wiped"

        # True kill confirmation:
        # 1) Check lock star, upper-edge flying lock (+0.8s hold), real top-HUD Boss HP bar,
        #    AND strict wild mob overhead HP bar (red gradient + circular element badge).
        # 2) Never use noisy mid-screen elite_bar or target_nameplate heuristics in wild mob combat.
        # 3) Separate HUD-hide grace (6.0s during ult/cutscenes) from clean-field kill confirmation (1.6s).
        if upper_locked:
            self.last_upper_lock = now
        upper_active = upper_locked or (now - self.last_upper_lock < 0.8)
        wild_bar = False
        if img is not None and not locked and not upper_active and not boss_present:
            if hasattr(self.hud, "detect_wild_enemy_bar"):
                try:
                    wild_bar = bool(self.hud.detect_wild_enemy_bar(img))
                except Exception:
                    wild_bar = False
        # If target lock dropped mid-fight while a real wild mob HP bar is still visible,
        # re-lock once instead of swinging blindly at thin air; bail out cleanly if unreachable.
        if locked or upper_active or boss_present:
            self.unlocked_since = None
            self._relock_attempts = 0
            self._relock_tried = False
        elif wild_bar and alive_raw:
            if self.unlocked_since is None:
                self.unlocked_since = now
            unlocked_for = now - self.unlocked_since
            if self._relock_attempts == 0 and unlocked_for >= 1.2:
                self._relock_attempts = 1
                self._relock_tried = True
                try:
                    self._safe_click("middle", hold=0.05)
                except Exception:
                    pass
                self.next_action_at = max(self.next_action_at, now + 0.22)
                return "fighting"
            if self._relock_attempts == 1 and unlocked_for >= 4.2:
                self._relock_attempts = 2
                try:
                    self._safe_tap("W", hold=0.25)
                    self._safe_click("middle", hold=0.05)
                except Exception:
                    pass
                self.next_action_at = max(self.next_action_at, now + 0.25)
                return "fighting"
            if unlocked_for >= 8.0:
                self._record_dead_slots(alive_raw)
                self.backend.emergency_stop()
                return "killed"
        target_alive = bool(locked or upper_active or boss_present or wild_bar)
        if target_alive:
            self.last_battle_hud = now
            self.fight_lost_since = None
        elif not alive_raw:
            # Party HUD is hidden (ult cutscene / switch animation): wait up to HUD_HIDE_TIMEOUT
            # without counting cutscene time toward clean-field kill confirmation.
            if self.fight_lost_since == self.last_battle_hud:
                self.fight_lost_since = None
            if now - self.last_battle_hud >= self.hud_hide_timeout_sec:
                self._record_dead_slots(alive_raw)
                self.backend.emergency_stop()
                return "killed"
        else:
            if self.fight_lost_since is None:
                self.fight_lost_since = now
            if now - self.fight_lost_since >= self.lock_lost_confirm_sec:
                self._record_dead_slots(alive_raw)
                self.backend.emergency_stop()
                return "killed"

        if now - self.fight_started >= self.fight_timeout_sec:
            self._record_dead_slots(alive_raw)
            self.backend.emergency_stop()
            return "timeout"

        # Health bars and grace timers keep the encounter alive, never authorize attacks.
        if img is None or not (locked or upper_locked):
            return "fighting"

        self._detect_portraits_if_needed(img, now)

        # Red / yellow flash defense (SHIFT dodge / right-click parry).
        if self.auto_dodge_flash and locked and img is not None and now - self.last_flash_at >= 0.55:
            flash = read_combat_flash(img)
            if flash == "red":
                self._safe_tap("SHIFT", hold=0.07)
                self.last_flash_at = now
                self.next_action_at = max(self.next_action_at, now + 0.25)
                return "fighting"
            if flash == "yellow":
                self._safe_click("right", hold=0.07)
                self.last_flash_at = now
                self.next_action_at = max(self.next_action_at, now + 0.25)
                return "fighting"

        if now < self.next_action_at:
            return "fighting"

        # Periodic forward micro-step toward locked target (including hovering bats/butterflies)
        # so wandering/airborne mobs don't cause whiffed melee attacks.
        # In solo-slot mode, never spam W while still waiting to confirm slot 1.
        if (
            (locked or upper_active)
            and (not self.solo.mode or self.solo.last_ready)
            and "plan" not in self.used and "handoff" not in self.used
            and now - self.fight_started >= 1.4
            and now - self.last_chase_step_at >= 2.0
            and now >= self.xiaoyu_burst_until
        ):
            self.last_chase_step_at = now
            try:
                self._safe_tap("W", hold=0.26)
                self.next_action_at = now + 0.08
                return "fighting"
            except Exception:
                pass

        alive = (snap.party.get("alive_slots") if snap is not None else None) or [1, 2, 3]
        active_cycle = [s for s in self.simple_order if s in alive] or self.simple_order
        if "handoff" in self.used and len(active_cycle) > 1:
            self._advance_slot(active_cycle, now)
        current_slot = active_cycle[self.simple_idx % len(active_cycle)]
        spec = self.slot_specs[current_slot - 1]
        heavy_hold = float(self.rotation.get("heavy_hold_sec", 0.65))
        light_hold = float(self.rotation.get("light_hold_sec", 0.06))

        try:
            if self.solo.mode:
                self.first_slot_step(snap, img, now)
            else:
                self._dispatch_rotation(current_slot, spec, active_cycle, img, now, heavy_hold, light_hold, snap)
        except InputBackendError:
            if is_breakpoint_paused(self.backend) or not is_backend_foreground(self.backend):
                self.backend.emergency_stop()
                return "paused"
            self.backend.emergency_stop()
        except Exception:
            self.backend.emergency_stop()
        return "fighting"

    def first_slot_step(self, snap, img, now):
        if now < self.next_action_at or not self.solo.ready(snap, now, self._safe_tap):
            return
        heavy = float(self.rotation.get("heavy_hold_sec", .65))
        light = float(self.rotation.get("light_hold_sec", .06))
        if self.solo.mode in ("basic", "heavy"):
            hold = heavy if self.solo.mode=="heavy" else light
            self._safe_click("left", hold=hold)
            self.next_action_at = now+hold+.1
            return
        self.used.add("switched")
        self._dispatch_rotation(1, self.slot_specs[0], [1], img, now, heavy, light, snap)

    def _record_dead_slots(self, alive_raw: list[int]) -> None:
        if self.seen_alive_slots and alive_raw:
            self.last_dead_slots = sorted(self.seen_alive_slots - set(alive_raw))
        else:
            self.last_dead_slots = []

    def _safe_tap(self, key: str, hold: float = 0.06) -> None:
        self.backend.tap_key(key, hold=hold)
        self.actions += 1

    def _safe_click(self, button: str, hold: float = 0.06) -> None:
        self.backend.click(button, hold=hold)
        self.actions += 1

    def _dispatch_rotation(
        self,
        current_slot: int,
        spec: str,
        active_cycle: list[int],
        img: Any,
        now: float,
        heavy_hold: float,
        light_hold: float,
        snap=None,
    ) -> None:
        if "plan" in self.used and f"owner{current_slot}" not in self.used:
            self.used.clear()
        self.used.add(f"owner{current_slot}")
        if "switched" not in self.used:
            self._safe_tap(str(current_slot), hold=float(self.rotation.get("default_tap_hold_sec", 0.05)))
            self.used.add("switched")
            self.slot_entered_at = now
            self.slot_attacks = 0
            self.xiaoyu_saw_bond = False
            self.xiaoyu_bond_end = float("-inf")
            self.xiaoyu_empty_frames = 0
            self.xiaoyu_next_heavy = now + 0.45
            self.next_action_at = now + 0.18
            return

        known = spec.startswith("char:") and spec[5:] in PLANS
        fast = not known and len(active_cycle) > 1
        if known or fast:
            active = getattr(snap, "active_slot", None)
            if active in (1, 2, 3) and active != current_slot:
                retries = sum(flag.startswith("retry") for flag in self.used)
                self.used.clear()
                if retries >= 2:
                    self._advance_slot(active_cycle, now)
                else:
                    self.used.update(f"retry{i}" for i in range(retries + 1))
                self.next_action_at = now + .45
                return
            last = False
            if fast:
                result = generic_step(self.used, getattr(snap, "skills", {}) or {},
                                      now - self.last_e[current_slot] >= 3, now - self.last_r[current_slot] >= 8,
                                      now - self.last_q >= .3, light_hold, slot=current_slot)
                step = result[:2] if result else None
                last = result is None or result[2]
            else:
                step = next_action(spec, self.slot_specs, self.used, getattr(snap, "skills", {}) or {},
                                   now - self.last_r[current_slot] >= 8, now - self.last_q >= .3, light_hold)
            if step:
                mark, action = step
                key = action.key
                if key in ("A", "H"):
                    self._safe_click("left", hold=action.hold)
                else:
                    self._safe_tap(key, hold=action.hold)
                    self.casts[{"R": "ult", "E": "skill", "Q": "kibo"}[key]] += 1
                    self.used.add(key)
                    if key == "R":
                        self.last_r[current_slot] = self.last_r_any = self.clock()
                        if spec == "char:tushan_xiaoyu":
                            self.xiaoyu_burst_until = now + 6
                    elif key == "E":
                        self.last_e[current_slot] = self.clock()
                    else:
                        self.last_q = self.clock()
                self.used.add(mark)
                if last:
                    self.used.add("handoff")
                self.next_action_at = max(now, self.clock()) + action.gap
                return
            if fast:
                self.used.add("handoff")
                self.next_action_at = now
                return
        else:
            if "E" not in self.used and now - self.last_e[current_slot] >= 3.0:
                self._safe_tap("E", hold=0.08)
                self.last_e[current_slot] = now
                self.used.add("E")
                self.casts["skill"] += 1
                self.next_action_at = now + 0.35
                return
            if "R" not in self.used and now - self.last_r[current_slot] >= 8.0:
                self._safe_tap("R", hold=0.08)
                self.last_r[current_slot] = now
                self.last_r_any = now
                self.used.add("R")
                self.casts["ult"] += 1
                if spec == "char:tushan_xiaoyu":
                    self.xiaoyu_burst_until = now + 6.0
                self.next_action_at = now + 0.85
                return
            if "Q" not in self.used and now - self.last_q >= 4.0:
                self._safe_tap("Q", hold=0.08)
                self.last_q = now
                self.used.add("Q")
                self.casts["kibo"] += 1
                self.next_action_at = now + 0.25
                return

        # 涂山小玉：折扇结缘连招
        if spec == "char:tushan_xiaoyu":
            fan = read_xiaoyu_fan(img)
            bonded = fan is not None and (fan.bonded or (now < self.xiaoyu_burst_until and fan.lit))
            if bonded:
                if not self.xiaoyu_saw_bond:
                    self.xiaoyu_saw_bond = True
                    self.xiaoyu_bond_end = now + 10.0 * (fan.angle / 60.0)
                else:
                    self.xiaoyu_bond_end = max(self.xiaoyu_bond_end, now + 10.0 * (fan.angle / 60.0))
                self.xiaoyu_empty_frames = 0
            elif self.xiaoyu_saw_bond:
                empty = fan is not None and not fan.lit and fan.angle >= 58
                self.xiaoyu_empty_frames = self.xiaoyu_empty_frames + 1 if empty else 0
                if now >= self.xiaoyu_bond_end and (self.xiaoyu_empty_frames >= 2 or now - self.slot_entered_at >= 10.0):
                    self._advance_slot(active_cycle, now)
                    return
            if now - self.slot_entered_at >= 10.0 and not bonded:
                self._advance_slot(active_cycle, now)
                return
            if not bonded and now >= self.xiaoyu_burst_until and now >= self.xiaoyu_next_heavy:
                self._safe_click("left", hold=heavy_hold)
                self.xiaoyu_next_heavy = now + 1.6
                self.next_action_at = now + 0.20
                return
            self._safe_click("left", hold=light_hold)
            self.slot_attacks += 1
            self.next_action_at = now + 0.15
            return

        target_attacks = 0 if known else (8 if current_slot == 1 else 4)
        if self.slot_attacks < target_attacks:
            self._safe_click("left", hold=light_hold)
            self.slot_attacks += 1
            self.next_action_at = now + 0.18
            return
        self._advance_slot(active_cycle, now)


class _NullEvent:
    @staticmethod
    def is_set() -> bool:
        return False
