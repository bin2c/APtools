"""Auto map-boss task: approach by map route / distance marker, class-aware combat, loot, revive, queue.

Combat HUD detection and class profiles come from ``perception.combat_hud`` and
``config/combat.json``; input goes exclusively through ``InputBackend`` (KeyGuard).
Anti-false-disengage: a boss HP bar that disappears briefly (fly-up/phase)
is only treated as defeated after ``disengage_grace_sec`` (default 6 s).
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable

from ..backends.session_bridge import SessionBridge
from ..core.checkpoint import CheckpointStore
from ..core.config_schema import default_store, get_path
from ..core.hfsm import Hfsm, StateSpec
from ..core.interrupts import InterruptManager, InterruptPriority, InterruptRequest
from ..core.navigator import Navigator, Pose, Route, load_route
from ..perception.combat_hud import CombatHud
from ..perception.nav_vision import DistanceMarkerReader
from .auto_route import TaskResult
from .boss_approach import BossApproachController
from .boss_combat import BossCombatController


def parse_boss_queue(raw: str) -> list[tuple[str, int]]:
    """Parse ``1.怯影之翼×2 → 2.柯瑞夏×1`` or ``怯影之翼x2,柯瑞夏x1``."""
    out: list[tuple[str, int]] = []
    for chunk in re.split(r"(?:→|->|[,，;；])+", raw or ""):
        part = re.sub(r"^\s*\d+\.\s*", "", chunk).strip()
        if not part:
            continue
        match = re.match(r"^(.*?)[x×*]\s*(\d+)$", part)
        if match:
            name, rounds = match.group(1).strip(), max(1, min(99, int(match.group(2))))
        else:
            name, rounds = part, 1
        if name:
            out.append((name, rounds))
    return out


def flatten_queue(queue: list[tuple[str, int]]) -> list[dict]:
    return [{"name": name, "round": r} for name, rounds in queue for r in range(1, rounds + 1)]


# BossContext lives in boss_context.py (re-exported here for existing imports).
from .boss_context import BossContext  # noqa: E402, F401


class AutoBossTask:
    def __init__(
        self,
        *,
        hub: Any,
        backend: Any,
        locator: Any | None = None,
        ocr: Any | None = None,
        hud: CombatHud | None = None,
        config: dict | None = None,
        nav_config: dict | None = None,
        routes_path: str | None = None,
        checkpoints: CheckpointStore | None = None,
        bridge: SessionBridge | None = None,
        interrupts: InterruptManager | None = None,
        queue: list | None = None,
        class_slots: list[str] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        marker_provider: Callable[[Any, float], DistanceMarker | None] | None = None,
        task_id: str | None = None,
        task_name: str = "自动刷地图Boss",
        on_event: Callable[[str, dict], None] | None = None,
        hold_on_interrupt: bool = True,
        pre_tick_hook: Callable[[BossContext], None] | None = None,
        boss_teleport: Callable[[str], Any] | None = None,
        mount_controller: Any | None = None,
        start_teleport_handler: Callable[[Any], Any] | None = None,
        control_v2: bool = False,
    ):
        self.hub = hub
        self.backend = backend
        self.control_v2 = bool(control_v2)
        self.control_failure: str | None = None
        self.lease_touch: Callable[[], None] | None = None
        self.locator = locator
        self.ocr = ocr
        self.hud = hud or CombatHud()
        self.cfg = config or default_store().load("tasks")
        self.boss_cfg = self.cfg["boss"]
        self.nav_cfg = nav_config or default_store().load("navigation")
        self.routes_path = routes_path
        self.checkpoints = checkpoints
        self.bridge = bridge
        self.interrupts = interrupts or InterruptManager(clock=clock)
        self.clock = clock
        self.sleep = sleep
        self.marker_provider = marker_provider
        self.marker_reader = DistanceMarkerReader(self.boss_cfg)
        self.task_id = task_id or f"{self.cfg['checkpoint']['task_prefix']}:boss"
        self.task_name = task_name
        self.on_event = on_event
        self.hold_on_interrupt = bool(hold_on_interrupt)
        self.pre_tick_hook = pre_tick_hook
        self.boss_teleport = boss_teleport
        self.mount_controller = mount_controller
        self.start_teleport_handler = start_teleport_handler
        raw_queue = queue if queue is not None else self.boss_cfg["queue"]
        queue_pairs: list[tuple[str, int]] = []
        for item in raw_queue:
            if isinstance(item, str):
                queue_pairs.extend(parse_boss_queue(item))
            elif isinstance(item, dict):
                queue_pairs.append((str(item["name"]), max(1, int(item.get("rounds", 1)))))
            else:
                queue_pairs.append((str(item[0]), max(1, int(item[1]))))
        if not queue_pairs:
            raise ValueError("Boss 队列不能为空")
        self.queue = queue_pairs
        self.steps = flatten_queue(queue_pairs)
        self.class_slots = self.hud.parse_slot_classes(class_slots if class_slots is not None else self.boss_cfg.get("class_slots", ["auto"] * 3))
        self.combat = BossCombatController(self)
        self.approach = BossApproachController(self)
        self.hfsm = self._build_hfsm()
        self._last_emit = float("-inf")
        self._last_save = float("-inf")
        self.last_result: TaskResult | None = None

    # -- infrastructure --------------------------------------------------
    def _emit(self, state: str, **fields: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(state, fields)
            except Exception:
                pass
        if self.bridge is not None:
            try:
                self.bridge.send_status(state, task="auto_boss", taskId=self.task_id, **fields)
            except Exception:
                pass

    def _blackbox(self, reason: str, extra: dict | None = None) -> None:
        try:
            if hasattr(self.hub, "trigger_blackbox"):
                self.hub.trigger_blackbox(reason, {"task": self.task_name, "stateStack": self.hfsm.stack(), **(extra or {})})
        except Exception:
            pass

    def _save(self, ctx: BossContext, state: str, *, force: bool = False, extra: dict | None = None) -> None:
        now = self.clock()
        if not force and now - self._last_save < float(self.cfg["telemetry"]["checkpoint_every_progress_sec"]):
            return
        self._last_save = now
        step = ctx.steps[ctx.step_index] if ctx.step_index < len(ctx.steps) else None
        detail = {
            "queueIndex": ctx.step_index, "totalSteps": len(ctx.steps), "boss": step["name"] if step else None,
            "bossRound": step["round"] if step else None, "wipes": ctx.wipes, "stats": ctx.stats,
            "pose": {"x": round(ctx.pose.x, 2), "y": round(ctx.pose.y, 2)} if ctx.pose else None, **(extra or {}),
        }
        if self.checkpoints is not None:
            try:
                self.checkpoints.save(self.task_id, self.task_name, ctx.step_index, len(ctx.steps), state, detail,
                                      detail_max_chars=int(self.cfg["checkpoint"]["detail_max_chars"]))
            except Exception:
                pass
        if self.bridge is not None:
            try:
                self.bridge.send_checkpoint(self.task_id, self.task_name, ctx.step_index, len(ctx.steps), state, "")
            except Exception:
                pass

    def _latest_frame(self, ctx: BossContext, timeout: float = 0.025):
        frame = self.hub.latest()
        if frame is None or frame.seq <= ctx.last_seq:
            frame = self.hub.wait_next(ctx.last_seq, timeout=timeout)
        if frame is None or frame.seq <= ctx.last_seq:
            return None
        ctx.last_seq = frame.seq
        ctx.frame = frame
        return frame

    def _release_keys(self, *, force_all: bool = False) -> None:
        try:
            if getattr(self, "_sprint_down", False):
                self.backend.key_up(self.nav_cfg["follow"]["sprint_key"])
                self._sprint_down = False
            if getattr(self, "_forward_down", False):
                self.backend.key_up(self.nav_cfg["follow"]["forward_key"])
                self._forward_down = False
            if force_all:
                self.backend.keyguard.release_all()
        except Exception:
            self._sprint_down = False
            self._forward_down = False
            try:
                self.backend.keyguard.release_all()
            except Exception:
                pass

    def _forward_held(self) -> bool:
        return getattr(self, "_forward_down", False)

    def _sprint_held(self) -> bool:
        return getattr(self, "_sprint_down", False)

    def _set_held(self, forward: bool, sprint: bool) -> None:
        follow = self.nav_cfg["follow"]
        try:
            if sprint != getattr(self, "_sprint_down", False):
                if sprint:
                    self.backend.key_down(follow["sprint_key"])
                else:
                    self.backend.key_up(follow["sprint_key"])
                self._sprint_down = sprint
            if forward != getattr(self, "_forward_down", False):
                if forward:
                    self.backend.key_down(follow["forward_key"])
                else:
                    self.backend.key_up(follow["forward_key"])
                self._forward_down = forward
        except Exception:
            self._forward_down = False
            self._sprint_down = False
            self.backend.keyguard.release_all()

    def _tap(self, key: str, hold: float | None = None) -> None:
        try:
            self.backend.tap_key(key, hold=hold)
        except Exception:
            self.backend.keyguard.release_all()

    def _click(self, button: str, hold: float | None = None) -> None:
        try:
            self.backend.click(button, hold=hold)
        except Exception:
            self.backend.keyguard.release_all()

    def _current(self, ctx: BossContext) -> dict:
        return ctx.steps[ctx.step_index] if ctx.step_index < len(ctx.steps) else {"name": "", "round": 0}

    # -- approach --------------------------------------------------------
    def _state_loot_enter(self, ctx: BossContext) -> None:
        self._release_keys()
        ctx.step_completed = True
        ctx.stats["victories"] += 1

    def _state_loot_tick(self, ctx: BossContext) -> str:
        return "queue_next"

    def _state_loot_timeout(self, ctx: BossContext) -> str:
        self._release_keys(force_all=True)
        return "queue_next"

    def _state_revive_enter(self, ctx: BossContext) -> None:
        self._release_keys(force_all=True)
        now = self.clock()
        ctx.wipes += 1
        ctx.stats["wipes"] += 1
        ctx.revive_started = now
        self.hud._dead_frames = 0
        confirm = self.boss_cfg["revive"].get("confirm_key")
        if confirm:
            self._tap(str(confirm))
        self._emit("reviving", boss=self._current(ctx)["name"], round=self._current(ctx)["round"], wipes=ctx.wipes, queueIndex=ctx.step_index)
        self._save(ctx, "RUNNING", force=True, extra={"reviving": True, "wipes": ctx.wipes})

    def _state_revive_tick(self, ctx: BossContext) -> str | None:
        frame = self._latest_frame(ctx)
        if frame is None:
            return None
        now = self.clock()
        snap = self.hud.detect(frame.image, ts=now)
        if not snap.loading and not snap.death:
            if ctx.wipes >= int(self.boss_cfg.get("max_revives_per_boss", 3)):
                self._emit("recovering", message="复活次数已达上限，转到下一条", boss=self._current(ctx)["name"], queueIndex=ctx.step_index)
                return "queue_next"
            ctx.approach_retries = 0
            ctx.boss_teleport_attempted = False
            return "approach"
        if now - ctx.revive_started >= float(self.boss_cfg["revive"]["wait_sec"]):
            return "queue_next"
        return None

    def _state_revive_timeout(self, ctx: BossContext) -> str:
        self._release_keys(force_all=True)
        return "queue_next"

    def _state_queue_next_enter(self, ctx: BossContext) -> None:
        self._release_keys(force_all=True)
        now = self.clock()
        if ctx.step_completed:
            if ctx.victory:
                self._emit("boss_defeated", boss=self._current(ctx)["name"], round=self._current(ctx)["round"], queueIndex=ctx.step_index, stats=dict(ctx.stats))
            ctx.step_index += 1
        else:
            ctx.stats["failures"] += 1
            self._emit("recovering", message="本轮未完成，转到下一条", boss=self._current(ctx)["name"], round=self._current(ctx)["round"], queueIndex=ctx.step_index, stats=dict(ctx.stats))
            ctx.step_index += 1
        ctx.step_completed = False
        ctx.victory = False
        ctx.wipes = 0
        ctx.approach_retries = 0
        ctx.boss_teleport_attempted = False
        ctx.boss_teleport_reason = None
        ctx.next_step_at = now + 0.1
        if ctx.step_index >= len(ctx.steps):
            ctx.done = True
            self._save(ctx, "DONE", force=True, extra={"stats": ctx.stats})
            self._emit("finished", stats=dict(ctx.stats), queueIndex=ctx.step_index)
            self.hfsm.finish(ctx)
            return
        self._save(ctx, "RUNNING", force=True, extra={"stats": ctx.stats})

    def _state_queue_next_tick(self, ctx: BossContext) -> str | None:
        if self.clock() >= ctx.next_step_at:
            return "approach"
        return None

    def _state_queue_next_timeout(self, ctx: BossContext) -> str:
        return "approach"

    def _state_paused_enter(self, ctx: BossContext) -> None:
        self._release_keys(force_all=True)
        self._emit("paused", boss=self._current(ctx)["name"], queueIndex=ctx.step_index)

    def _state_paused_tick(self, ctx: BossContext) -> str | None:
        if self.interrupts.triggering_now() is not None:
            return None
        return "approach"

    def _state_paused_timeout(self, ctx: BossContext) -> str:
        self._release_keys(force_all=True)
        self._emit("paused", heartbeat=True, queueIndex=ctx.step_index)
        return "paused"

    def _build_hfsm(self) -> Hfsm:
        t = self.boss_cfg["state_timeouts"]
        states = [
            StateSpec("approach", self.approach.tick, t["approach"], self.approach.timeout, on_enter=self.approach.enter),
            StateSpec("combat", self.combat.tick, t["combat"], self.combat.timeout, on_enter=self.combat.enter, on_exit=self.combat.exit),
            StateSpec("loot", self._state_loot_tick, t["loot"], self._state_loot_timeout, on_enter=self._state_loot_enter),
            StateSpec("revive", self._state_revive_tick, t["revive"], self._state_revive_timeout, on_enter=self._state_revive_enter),
            StateSpec("queue_next", self._state_queue_next_tick, t["queue_next"], self._state_queue_next_timeout, on_enter=self._state_queue_next_enter),
            StateSpec("paused", self._state_paused_tick, t["paused"], self._state_paused_timeout, on_enter=self._state_paused_enter),
        ]
        return Hfsm("auto_boss", states, "approach", clock=self.clock)

    # -- run -------------------------------------------------------------
    def _handle_high_interrupt(self, request: InterruptRequest, ctx: BossContext) -> str:
        self._release_keys(force_all=True)
        self._emit("paused", reason=request.name, priority=int(request.priority), queueIndex=ctx.step_index)
        self._save(ctx, "SUSPENDED_CHECKPOINT", force=True, extra={"interrupt": request.name, "priority": int(request.priority), "payload": request.payload})
        if request.priority >= InterruptPriority.EMERGENCY_STOP:
            return "break"
        return "hold" if self.hold_on_interrupt else "break"

    def _restore(self, ctx: BossContext) -> None:
        if self.checkpoints is None:
            return
        try:
            record = self.checkpoints.load(self.task_id)
        except Exception:
            return
        if not record or record.get("state") == "DONE":
            return
        detail = record.get("detailParsed") or {}
        idx = int(detail.get("queueIndex", record.get("step_index", 0)))
        if 0 <= idx < len(ctx.steps):
            ctx.step_index = idx

    def run(
        self,
        *,
        timeout_sec: float | None = None,
        stop_event: Any | None = None,
        resume: bool = True,
        max_ticks: int = 500_000,
    ) -> TaskResult:
        if timeout_sec is None:
            t = self.boss_cfg["state_timeouts"]
            per_steps = len(self.steps) * (float(t["approach"]) * (int(self.boss_cfg.get("approach_retries", 1)) + 1) + float(t["combat"]) + float(t["revive"]) * int(self.boss_cfg.get("max_revives_per_boss", 3)))
            timeout_sec = max(60.0, per_steps + 30.0)
        started = self.clock()
        deadline = started + float(timeout_sec)
        ctx = BossContext(last_seq=-1, steps=self.steps, pose=None)
        if resume:
            self._restore(ctx)
        self.hfsm.reset()
        self._emit("starting", queue=[{"name": n, "rounds": r} for n, r in self.queue], totalSteps=len(self.steps), queueIndex=ctx.step_index)
        result_status = "deadline"
        ticks = 0
        exc_to_raise: BaseException | None = None
        try:
            while ticks < max_ticks:
                now = self.clock()
                if stop_event is not None and stop_event.is_set():
                    result_status = "stopped"
                    break
                if now >= deadline:
                    result_status = "deadline"
                    break
                if self.lease_touch is not None:
                    try:
                        self.lease_touch()
                    except Exception:
                        pass
                if self.pre_tick_hook is not None:
                    self.pre_tick_hook(ctx)
                request = self.interrupts.triggering_now()
                if request is not None:
                    was_paused = self.hfsm.current == "paused"
                    action = self._handle_high_interrupt(request, ctx) if not was_paused else "hold"
                    if was_paused and request.priority >= InterruptPriority.EMERGENCY_STOP:
                        action = "break"
                    if action == "break":
                        result_status = "emergency_stop" if request.priority >= InterruptPriority.EMERGENCY_STOP else "interrupted"
                        break
                    if self.hfsm.current != "paused":
                        if self.hfsm.current is not None:
                            self.hfsm.transition("paused", ctx, event="interrupt")
                        else:
                            self.hfsm.tick(ctx)
                self.hfsm.tick(ctx)
                ticks += 1
                if ctx.done:
                    result_status = "finished"
                    break
                self._save(ctx, "RUNNING")
                if self.bridge is not None:
                    try:
                        jpeg = self.hub.latest_jpeg(max_long_side=640, quality=60)
                        if jpeg:
                            self.bridge.send_pip(jpeg)
                    except Exception:
                        pass
                remaining = deadline - self.clock()
                if remaining > 0:
                    self.sleep(min(0.05, remaining))
        except BaseException as exc:
            exc_to_raise = exc
            result_status = "error"
            self._blackbox("task_exception", {"error": str(exc)})
        finally:
            self._release_keys(force_all=True)
            if result_status == "finished":
                self._save(ctx, "DONE", force=True, extra={"stats": ctx.stats})
            else:
                self._save(ctx, "SUSPENDED_CHECKPOINT", force=True, extra={"status": result_status, "stats": ctx.stats})
                try:
                    self.backend.emergency_stop()
                except Exception:
                    pass
            self._emit(result_status, queueIndex=ctx.step_index, totalSteps=len(self.steps), stats=dict(ctx.stats), elapsedSec=round(self.clock() - started, 2))
            self.last_result = TaskResult(result_status, ctx.step_index, ticks, round(self.clock() - started, 3), self.task_id,
                                          {"steps": len(self.steps), "stats": dict(ctx.stats)})
        if exc_to_raise is not None:
            raise exc_to_raise
        return self.last_result
