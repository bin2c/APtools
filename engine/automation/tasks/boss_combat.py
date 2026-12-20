"""Class-aware boss combat sub-flow (HUD-driven rotation, anti-false-disengage, loot handoff)."""

from __future__ import annotations

from typing import Any

from .boss_context import BossContext


class BossCombatController:
    """Combat state logic; keys/events/HUD are provided by the owning AutoBossTask."""

    def __init__(self, task: Any):
        self.task = task
        self.hud = task.hud
        self.boss_cfg = task.boss_cfg
        self.class_slots = task.class_slots
        self.clock = task.clock

    def __getattr__(self, name: str) -> Any:
        return getattr(self.task, name)

    def _tap(self, key: str, hold: float | None = None) -> None:
        self.task._tap(key, hold)

    def _click(self, button: str, hold: float | None = None) -> None:
        self.task._click(button, hold)

    def _release_keys(self, *, force_all: bool = False) -> None:
        self.task._release_keys(force_all=force_all)

    def _emit(self, state: str, **fields: Any) -> None:
        self.task._emit(state, **fields)

    def reset(self, ctx: BossContext, now: float) -> None:
        ctx.entered = False
        ctx.requested_slot = None
        ctx.current_slot = 1
        ctx.slot_entered_at = now
        ctx.last_switch = now - 10.0
        ctx.retries = 0
        ctx.used = set()
        ctx.last_e = {1: now - 10.0, 2: now - 10.0, 3: now - 10.0}
        ctx.last_r = {1: now - 10.0, 2: now - 10.0, 3: now - 10.0}
        ctx.last_q = now - 10.0
        ctx.last_dodge = now
        ctx.last_lock = now - 10.0
        ctx.combo_step = 0
        ctx.boss_seen_ever = False
        ctx.boss_missing_since = None
        ctx.disengage_step_done = False
        ctx.busy_until = 0.0
        ctx.combat_started = now

    def enter(self, ctx: BossContext) -> None:
        self._release_keys()
        now = self.clock()
        self.reset(ctx, now)
        self._click("middle", hold=0.04)
        ctx.last_lock = now
        self._emit("fighting", boss=self._current(ctx)["name"], round=self._current(ctx)["round"], queueIndex=ctx.step_index)

    def exit(self, ctx: BossContext) -> None:
        self._release_keys()

    def tick(self, ctx: BossContext) -> str | None:
        frame = self._latest_frame(ctx)
        if frame is None:
            return None
        now = self.clock()
        if now < ctx.busy_until:
            return None
        snap = self.hud.detect(frame.image, ts=now)
        if snap.loading:
            return None
        if snap.death:
            self._release_keys()
            return "revive"
        cfg = self.boss_cfg
        if not snap.boss["present"]:
            if not ctx.boss_seen_ever:
                if now - ctx.combat_started >= float(cfg.get("engage_grace_sec", 12.0)):
                    self._emit("approaching", message="未进入战斗，转到下一条", boss=self._current(ctx)["name"], queueIndex=ctx.step_index)
                    return "queue_next"
                return None
            if ctx.boss_missing_since is None:
                ctx.boss_missing_since = now
            missing = now - ctx.boss_missing_since
            step_at = float(cfg.get("disengage_step_forward_at_sec", 2.0))
            if step_at <= missing <= step_at + 0.4 and not ctx.disengage_step_done:
                ctx.disengage_step_done = True
                self._tap(self.nav_cfg["follow"]["forward_key"], hold=float(cfg.get("disengage_step_forward_hold_sec", 0.35)))
                self._click("middle", hold=0.04)
            if missing >= float(cfg.get("disengage_grace_sec", 6.0)):
                ctx.victory = True
                self._release_keys()
                return "loot"
            return None

        ctx.boss_seen_ever = True
        ctx.boss_missing_since = None
        ctx.disengage_step_done = False
        skills = snap.skills
        party = snap.party
        alive_slots = party["alive_slots"]
        qte_ready = party["qte_ready_slots"]
        observed = snap.active_slot
        classes = self.class_slots
        rot = self.hud.rotation_cfg
        profiles = self.hud.classes
        order = self.hud.rotation_order(classes, alive_slots)
        if not ctx.entered:
            ctx.requested_slot = order[0]
            ctx.entered = True
        if ctx.requested_slot is not None:
            if observed == ctx.requested_slot:
                ctx.current_slot = ctx.requested_slot
                ctx.requested_slot = None
                ctx.retries = 0
                ctx.slot_entered_at = now
                ctx.used.clear()
            elif now - ctx.last_switch >= float(rot["switch_confirm_sec"]):
                if ctx.retries >= int(rot["switch_retries"]):
                    self._emit("recovering", message="未能确认切人，暂停本轮", boss=self._current(ctx)["name"], queueIndex=ctx.step_index)
                    return "queue_next"
                self._tap(str(ctx.requested_slot), hold=float(rot["default_tap_hold_sec"]))
                ctx.retries += 1
                ctx.last_switch = now
                ctx.busy_until = now + float(rot["switch_confirm_sec"])
            return None
        if observed and observed != ctx.current_slot:
            ctx.current_slot = observed
            ctx.slot_entered_at = now
            ctx.used.clear()
        profile = profiles[classes[ctx.current_slot - 1]]
        setup = profile["role"] in rot["setup_roles"]
        elapsed = now - ctx.slot_entered_at
        if setup and "E" not in ctx.used and elapsed >= float(rot["setup_first_sec"]) and now - ctx.last_e[ctx.current_slot] >= float(rot["setup_e_cooldown_sec"]):
            self._tap("E", hold=0.06)
            ctx.last_e[ctx.current_slot] = now
            ctx.used.add("E")
            ctx.stats["skillCasts"] += 1
            ctx.busy_until = now + float(rot["e_cast_wait_sec"])
            return None
        if setup and elapsed < float(rot["setup_first_sec"]):
            return None
        if now - ctx.last_lock >= float(rot["lock_interval_sec"]):
            self._click("middle", hold=0.04)
            ctx.last_lock = now
        if skills["r_ready"] and now - ctx.last_r[ctx.current_slot] >= float(rot["r_cooldown_sec"]) and "R" not in ctx.used:
            self._tap("R", hold=0.06)
            ctx.last_r[ctx.current_slot] = now
            ctx.used.add("R")
            ctx.stats["ultCasts"] += 1
            ctx.busy_until = now + float(rot["r_cast_wait_sec"])
            return None
        if not setup and skills["q_ready"] and now - ctx.last_q >= float(rot["q_cooldown_sec"]):
            self._tap("Q", hold=0.06)
            ctx.last_q = now
            ctx.stats["kiboCasts"] += 1
        if not setup and skills["e_ready"] and now - ctx.last_e[ctx.current_slot] >= float(rot["e_cooldown_sec"]):
            self._tap("E", hold=0.06)
            ctx.last_e[ctx.current_slot] = now
            ctx.stats["skillCasts"] += 1
            ctx.busy_until = now + float(rot["e_cast_wait_sec"])
        if now - ctx.last_dodge >= float(profile["dodge_interval"]):
            if ctx.combo_step % 2 == 0:
                self._tap("SHIFT", hold=0.05)
            else:
                self._click("right", hold=0.06)
            ctx.last_dodge = now
        if any(role != "auto" for role in classes):
            limit = (float(rot["setup_limit_used_sec"]) if "R" in ctx.used else float(rot["setup_limit_idle_sec"])) if setup else float(profile["field_seconds"])
            if profile["role"] == "break" and not snap.boss["toughness_up"]:
                limit = float(rot["break_released_limit_sec"])
            if elapsed >= limit:
                nxt = order[(order.index(ctx.current_slot) + 1) % len(order)] if ctx.current_slot in order else order[0]
                if nxt != ctx.current_slot:
                    ctx.requested_slot = nxt
                    return None
                ctx.slot_entered_at = now
                ctx.used.clear()
            if setup and len(order) > 1:
                return None
        elif elapsed >= float(profile["field_seconds"]) or (elapsed >= 1.8 and any(slot != ctx.current_slot for slot in qte_ready)):
            nxt = self.hud.choose_next_slot(ctx.current_slot, alive_slots, qte_ready, classes, snap.boss["toughness_up"])
            if nxt != ctx.current_slot:
                ctx.requested_slot = nxt
                return None
        ctx.combo_step += 1
        heavy = (ctx.combo_step % 4 == 0) if profile["heavy_attack_ratio"] >= 0.45 else (ctx.combo_step % 7 == 0)
        if heavy:
            self._click("left", hold=float(rot["heavy_hold_sec"]))
            ctx.busy_until = now + float(rot["heavy_gap_sec"])
        else:
            for _ in range(3):
                self._click("left", hold=float(rot["light_hold_sec"]))
                ctx.busy_until = now + float(rot["light_gap_sec"])
                break  # one light click per tick; remaining clicks continue on following ticks
        return None

    def timeout(self, ctx: BossContext) -> str:
        self._release_keys(force_all=True)
        self._emit("recovering", message="战斗达到最长保护时间", boss=self._current(ctx)["name"], queueIndex=ctx.step_index)
        return "queue_next"

