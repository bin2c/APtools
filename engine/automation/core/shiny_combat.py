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
from .boss_io import is_backend_foreground, wait_for_focus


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
        self.slot_specs: list[str] = parts[:3]
        self.portrait_checked: list[bool] = [spec != "auto" for spec in self.slot_specs]
        self.portrait_attempts: list[int] = [0, 0, 0]
        self.portrait_next_at: float = float("-inf")
        self.rotation = self.hud.rotation_cfg
        self.simple_order = [3, 2, 1]

        # Per-encounter state
        self.fight_started: float = 0.0
        self.next_action_at: float = 0.0
        self.slot_entered_at: float = 0.0
        self.fight_lost_since: float | None = None
        self.last_battle_hud: float = float("-inf")
        self.last_upper_lock: float = float("-inf")
        self._relock_tried: bool = False
        self.no_party_since: float | None = None
        self.last_wipe_ocr_at: float = float("-inf")
        self.last_flash_at: float = float("-inf")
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
        self.no_party_since = None
        self.last_wipe_ocr_at = now - 2.0
        self.last_flash_at = now - 2.0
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

    def _shift_timers(self, paused_sec: float) -> None:
        self.fight_started += paused_sec
        self.next_action_at += paused_sec
        self.slot_entered_at += paused_sec
        self.last_wipe_ocr_at += paused_sec
        self.last_flash_at += paused_sec
        self.last_q += paused_sec
        self.last_r_any += paused_sec
        self.xiaoyu_next_heavy += paused_sec
        for k in self.last_e:
            self.last_e[k] += paused_sec
        for k in self.last_r:
            self.last_r[k] += paused_sec
        if self.fight_lost_since is not None:
            self.fight_lost_since += paused_sec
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

        boss_present = bool(snap.boss.get("present")) if snap is not None else False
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

        # True kill confirmation (OK-AP style):
        # 1) Check lock star, upper-edge flying lock (+0.8s hold), Boss HP bar, AND full-field wild mob HP bars.
        # 2) NEVER blindly click middle-mouse during combat (toggling middle-click unlocks a live mob!).
        # 3) Separate HUD-hide grace (6.0s during ult/cutscenes) from clean-field kill confirmation (1.6s).
        if upper_locked:
            self.last_upper_lock = now
        upper_active = upper_locked or (now - self.last_upper_lock < 0.8)
        wild_bar = False
        combat_target = False
        if img is not None and not locked and not upper_active and not boss_present:
            if hasattr(self.hud, "detect_wild_enemy_bar"):
                try:
                    wild_bar = bool(self.hud.detect_wild_enemy_bar(img))
                except Exception:
                    wild_bar = False
            if not wild_bar and hasattr(self.hud, "detect_combat_target"):
                try:
                    combat_target = bool(self.hud.detect_combat_target(img).get("present"))
                except Exception:
                    combat_target = False
        target_alive = bool(locked or upper_active or boss_present or wild_bar or combat_target)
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

        alive = (snap.party.get("alive_slots") if snap is not None else None) or [1, 2, 3]
        active_cycle = [s for s in self.simple_order if s in alive] or self.simple_order
        current_slot = active_cycle[self.simple_idx % len(active_cycle)]
        spec = self.slot_specs[current_slot - 1]
        heavy_hold = float(self.rotation.get("heavy_hold_sec", 0.65))
        light_hold = float(self.rotation.get("light_hold_sec", 0.06))

        try:
            self._dispatch_rotation(current_slot, spec, active_cycle, img, now, heavy_hold, light_hold)
        except InputBackendError:
            if not is_backend_foreground(self.backend):
                self.backend.emergency_stop()
                return "paused"
            self.backend.emergency_stop()
        except Exception:
            self.backend.emergency_stop()
        return "fighting"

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
    ) -> None:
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

        # 红宝石：入场先重击再放技能
        if spec == "char:ruby" and "entry_heavy" not in self.used:
            self._safe_click("left", hold=heavy_hold)
            self.used.add("entry_heavy")
            self.next_action_at = now + 0.45
            return

        # 米蒂：E -> Q -> 长按重击 1.4s -> R -> 切主 C
        if spec == "char:mitty":
            if "E" not in self.used and now - self.last_e[current_slot] >= 3.0:
                self._safe_tap("E", hold=0.08)
                self.last_e[current_slot] = now
                self.used.add("E")
                self.casts["skill"] += 1
                self.next_action_at = now + 0.35
                return
            if "Q" not in self.used and now - self.last_q >= 4.0:
                self._safe_tap("Q", hold=0.08)
                self.last_q = now
                self.used.add("Q")
                self.casts["kibo"] += 1
                self.next_action_at = now + 0.25
                return
            if "mitty_heavy" not in self.used:
                self._safe_click("left", hold=1.40)
                self.used.add("mitty_heavy")
                self.next_action_at = now + 0.30
                return
            if "R" not in self.used and now - self.last_r[current_slot] >= 8.0:
                self._safe_tap("R", hold=0.08)
                self.last_r[current_slot] = now
                self.last_r_any = now
                self.used.add("R")
                self.casts["ult"] += 1
                self.next_action_at = now + 0.85
                return
            self._advance_slot(active_cycle, now)
            return

        # 末音：Q -> A*3 -> E -> A*3 -> R -> E -> A*3
        if spec == "char:morwyn":
            if "Q" not in self.used and now - self.last_q >= 4.0:
                self._safe_tap("Q", hold=0.08)
                self.last_q = now
                self.used.add("Q")
                self.casts["kibo"] += 1
                self.next_action_at = now + 0.25
                return
            if self.slot_attacks < 3:
                self._safe_click("left", hold=light_hold)
                self.slot_attacks += 1
                self.next_action_at = now + 0.18
                return
            if "E1" not in self.used and now - self.last_e[current_slot] >= 2.5:
                self._safe_tap("E", hold=0.08)
                self.last_e[current_slot] = now
                self.used.add("E1")
                self.casts["skill"] += 1
                self.next_action_at = now + 0.35
                return
            if self.slot_attacks < 6:
                self._safe_click("left", hold=light_hold)
                self.slot_attacks += 1
                self.next_action_at = now + 0.18
                return
            if "R" not in self.used and now - self.last_r[current_slot] >= 8.0:
                self._safe_tap("R", hold=0.08)
                self.last_r[current_slot] = now
                self.last_r_any = now
                self.used.add("R")
                self.casts["ult"] += 1
                self.next_action_at = now + 0.55
                return
            if "E2" not in self.used:
                self._safe_tap("E", hold=0.08)
                self.last_e[current_slot] = now
                self.used.add("E2")
                self.casts["skill"] += 1
                self.next_action_at = now + 0.35
                return
            if self.slot_attacks < (10 if "R" in self.used else 11):
                self._safe_click("left", hold=light_hold)
                self.slot_attacks += 1
                self.next_action_at = now + 0.18
                return
            self._advance_slot(active_cycle, now)
            return

        # 通用技能轴：E -> R -> Q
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

        # 米砂：技能后重击 0.65s 聚怪挂风印记
        if spec == "char:metsa":
            if "metsa_heavy" not in self.used:
                self._safe_click("left", hold=0.65)
                self.used.add("metsa_heavy")
                self.next_action_at = now + 0.35
                return
            self._advance_slot(active_cycle, now)
            return

        # 寒悠悠：技能后重击 0.80s 挂火聚怪
        if spec == "char:han_youyou":
            if "hyy_heavy" not in self.used:
                self._safe_click("left", hold=0.80)
                self.used.add("hyy_heavy")
                self.next_action_at = now + 0.30
                return
            self._advance_slot(active_cycle, now)
            return

        # 源千代 / 夏儿 / 忒拉拉 / 破防位：技能后补重击
        if spec in (
            "char:minamoto_chiyo", "char:shalle", "char:terara",
            "char:abby", "char:lan_xiangzi", "char:faridah", "char:peipei",
        ) and "post_skill_heavy" not in self.used:
            self._safe_click("left", hold=heavy_hold)
            self.used.add("post_skill_heavy")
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

        # 源千代：持续普攻，第 16 下补 E
        if spec == "char:minamoto_chiyo":
            target_attacks = 24 if current_slot == 1 else 16
            if self.slot_attacks == 16 and now - self.last_e[current_slot] >= 3.0:
                self._safe_tap("E", hold=0.08)
                self.last_e[current_slot] = now
                self.casts["skill"] += 1
                self.slot_attacks += 1
                self.next_action_at = now + 0.30
                return
        elif spec in (
            "char:maple", "char:starborn", "char:cathbelle", "char:luruka", "char:anais",
            "char:katalua", "char:lily", "char:nono", "char:pengpeng", "char:symphoria",
        ):
            target_attacks = 2
        else:
            target_attacks = 8 if current_slot == 1 else 4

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
