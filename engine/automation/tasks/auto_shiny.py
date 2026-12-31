"""Auto shiny (星彩) task — first version: detect, stop immediately, alert, wait for takeover.

It reuses the auto-route follower to cycle high-density spawn routes.  Every
shared frame is scanned by ``StarService`` (641p algorithm + two-frame confirm)
before the route state machine ticks.  On detection a ``SHINY_FOUND`` interrupt
is requested; its synchronous listener releases all inputs, the route pauses,
a popup/bell alert is sent and the engine keeps the frame paused until the user
takes over manually (one click) and optionally resumes (one click).  Auto
capture is intentionally not implemented in this version.
"""

from __future__ import annotations

from typing import Any, Callable

from ..backends.session_bridge import SessionBridge
from ..core.checkpoint import CheckpointStore
from ..core.config_schema import default_store
from ..core.frame_guard import validate_frame
from ..core.interrupts import InterruptManager, InterruptPriority, InterruptRequest
from ..core.navigator import Route
from ..core.recovery_guard import classify_failure
from ..core.shiny_combat import ShinyMobCombatEngine
from ..core.star_markers import prepare_star_payload, resolve_star_pose
from ..perception.star_service import StarDetection, StarService
from .auto_route import AutoRouteTask, RouteContext, TaskResult
from .shiny_modes import ShinyModeController


class AutoShinyTask(AutoRouteTask):
    def __init__(
        self,
        *,
        hub: Any,
        locator: Any,
        backend: Any,
        route: Route,
        star: StarService | None = None,
        notify: Callable[[dict], None] | None = None,
        refresh_handler: Callable[[], Any] | None = None,
        config: dict | None = None,
        nav_config: dict | None = None,
        checkpoints: CheckpointStore | None = None,
        bridge: SessionBridge | None = None,
        interrupts: InterruptManager | None = None,
        clock: Callable[[], float] = __import__("time").monotonic,
        sleep: Callable[[float], None] = __import__("time").sleep,
        teleport_handler: Callable[[Any], Any] | None = None,
        on_event: Callable[[str, dict], None] | None = None,
        task_id: str | None = None,
        task_name: str = "自动刷闪",
        mode: str | None = None,
        finish_on_shiny: bool = False,
        ignore_shiny: bool = False,
        class_slots_raw: str = "auto,auto,auto",
        ocr: Any = None,
        session: Any = None,
        auto_dodge_flash: bool = True,
        **kwargs: Any,
    ):
        cfg = config or default_store().load("tasks")
        self.shiny_cfg = cfg["shiny"]
        self.finish_on_shiny = bool(finish_on_shiny)
        self.ignore_shiny = bool(ignore_shiny)
        self._last_ignored_star_log_at = float("-inf")
        chosen_mode = str(mode or self.shiny_cfg.get("mode", "fast")).lower()
        if chosen_mode not in ("fast", "clear"):
            raise ValueError(f"未知刷闪模式: {chosen_mode}")
        self.mode = chosen_mode
        self.star = star or StarService(default_store().load("star"), clock=clock)
        self.notify_callback = notify
        self.refresh_handler = refresh_handler
        self._refresh_at = None
        self._refresh_failures = 0
        self.last_detection: StarDetection | None = None
        self.last_shiny_frame: Any = None
        self._star_last_seq = -1
        self._alerted_seq: int | None = None
        self._current_ctx: RouteContext | None = None
        self.last_alert: dict | None = None
        self.manual_takeover = False
        self.alert_count = 0
        # The scan loop blocks on wait_next for new frames; keep the residual pacing tiny.
        self._tick_sec = 0.005
        interrupts = interrupts or InterruptManager(clock=clock)

        super().__init__(
            hub=hub, locator=locator, backend=backend, route=route, config=cfg, nav_config=nav_config,
            checkpoints=checkpoints, bridge=bridge, interrupts=interrupts, clock=clock, sleep=sleep,
            teleport_handler=teleport_handler, task_name=task_name,
            task_id=task_id or f"{cfg['checkpoint']['task_prefix']}:shiny:{route.id}",
            on_event=on_event, hold_on_interrupt=(not self.finish_on_shiny), **kwargs,
        )
        # Synchronous emergency listeners: release keys before the task loop wakes up.
        self.interrupts.add_listener(InterruptPriority.SHINY_FOUND, self._emergency_listener)
        self.interrupts.add_listener(InterruptPriority.EMERGENCY_STOP, self._emergency_listener)
        self.class_slots_raw = str(class_slots_raw or "auto,auto,auto")
        self.ocr = ocr
        self.session = session
        scan_cfg = self.shiny_cfg.get("scan", {}) if isinstance(self.shiny_cfg, dict) else {}
        self.mob_combat: ShinyMobCombatEngine | None = (
            ShinyMobCombatEngine(
                hub=hub,
                backend=backend,
                hud=self.combat_hud,
                ocr=ocr,
                class_slots_raw=self.class_slots_raw,
                auto_dodge_flash=auto_dodge_flash,
                fight_timeout_sec=float(scan_cfg.get("fight_timeout_sec", 35.0)),
                lock_lost_confirm_sec=max(2.4, float(scan_cfg.get("lock_lost_confirm_sec", 2.4))),
                clock=clock,
                sleep=sleep,
                report=lambda msg, fields=None: self._emit("shiny_combat", message=msg, **(fields or {})),
                session=session,
            )
            if self.mode == "clear"
            else None
        )
        self.mode_controller = ShinyModeController(self)
        if self.mount_controller is not None and hasattr(self.mount_controller, "frame_hook"):
            # Blocking mount transitions also feed the same high-priority star sentinel.
            self.mount_controller.frame_hook = self._star_frame_hook

    def _emit(self, state: str, **fields: Any) -> None:
        super()._emit(state, **fields)
        if state != "round_complete" or self.refresh_handler is None:
            return
        self._refresh_failures = 0
        if hasattr(self, "_max_rounds") and self.navigator.rounds_completed >= self._max_rounds:
            # Preserve the final fast-mode line refresh, without starting another lap.
            if self.mode == "fast":
                self._refresh_once(final=True)
            return
        self._refresh_once()

    def _refresh_once(self, *, final=False):
        self._release_motion(force_all=True)
        try:
            outcome = self.refresh_handler()
            # Legacy callbacks were void. A boolean or TeleportOutcome is authoritative.
            ok = outcome is None or bool(getattr(outcome, "ok", outcome))
            reason = str(getattr(outcome, "reason", "") or "refresh_failed")
        except Exception as exc:
            ok, reason = False, f"{type(exc).__name__}: {exc}"
        if final:
            return
        if ok or reason == "dry_run":
            self._refresh_at = None
            self._refresh_failures = 0
            next_round = int(self.navigator.rounds_completed) + 1
            total = int(getattr(self, "_max_rounds", 0) or 0)
            round_tag = f"第 {next_round}/{total} 轮" if 0 < total < 9999 else f"第 {next_round} 轮"
            self._emit("round_ready", round=next_round, totalRounds=total,
                       message=f"【{round_tag}开始】刷新完成，开始刷{round_tag}路线")
            return
        self._refresh_failures += 1
        if (self._refresh_failures >= 4 or reason == "retry_budget_exhausted"
                or (classify_failure(reason) == "deterministic" and not reason.startswith("interrupted:"))):
            self.control_failure = "teleport_failed"
            self._refresh_at = None
            self._emit("refresh_stopped", reason=reason, message=f"刷新失败，已停止并保留进度（{reason}）")
            return
        delay = (5, 15, 30)[self._refresh_failures - 1]
        self._refresh_at = self.clock() + delay
        self._emit("refresh_wait", reason=reason,
                   message=f"未确认刷新（{reason}），已松键，{delay} 秒后重试 {self._refresh_failures}/3")

    def _waiting_for_refresh(self, ctx: RouteContext) -> bool:
        if self._refresh_at is None:
            return False
        remaining = self._refresh_at - self.clock()
        if remaining > 0:
            self.sleep(min(0.15, remaining))
            return True
        self._refresh_once()
        if self._refresh_at is None and not self.control_failure:
            self.frame_gate.bump("round_refresh", at_seq=ctx.last_seq)
            ctx.pose = None
            ctx.last_fix_wall = self.clock()
            self.hfsm.transition("locate", ctx, event="round_refresh")
        return True

    def _emergency_listener(self, _request: InterruptRequest) -> None:
        self._release_motion(force_all=True)
        try:
            self.backend.emergency_stop()
        except Exception:
            pass
        if self.bridge is not None:
            try:
                self.bridge.send_status("emergency_released", task="auto_shiny", taskId=self.task_id, ts_latency=True)
            except Exception:
                pass

    def _scan_star_frame(self, frame: Any) -> bool:
        if frame is None or frame.seq <= self._star_last_seq:
            return False
        self._star_last_seq = frame.seq
        pose = resolve_star_pose(self._current_ctx, self.locator, self.route.region)
        try:
            detection = self.star.scan(frame.image, ts=self.clock(), seq=frame.seq, frame_ts=frame.ts, pose=pose)
        except TypeError:
            detection = self.star.scan(frame.image, ts=self.clock(), seq=frame.seq, frame_ts=frame.ts)
        except Exception:
            return False
        self.last_detection = detection
        if detection.triggered and self.interrupts.triggering_now() is None:
            try:
                self.last_shiny_frame = frame.image.copy() if getattr(frame, "image", None) is not None else None
            except Exception:
                self.last_shiny_frame = getattr(frame, "image", None)
            base = {
                "score": detection.score,
                "x": detection.full_x,
                "y": detection.full_y,
                "scanX": detection.x,
                "scanY": detection.y,
                "frameSeq": frame.seq,
                "detectionLatencyMs": detection.latency_ms,
                "reason": detection.reason,
                "frameTs": frame.ts, "detectedAt": self.clock(), "mode": self.mode,
            }
            pose = resolve_star_pose(self._current_ctx, self.locator, self.route.region)
            db_path = getattr(self.checkpoints, "db_path", None)
            payload = prepare_star_payload(
                base, pose=pose, route_id=self.route.id, route_name=self.route.name, db_path=db_path,
                frame=getattr(frame, "image", None),
            )
            if payload.get("minimapExcluded"):
                return False
            if self.ignore_shiny:
                now_ts = self.clock()
                if not payload.get("duplicate") or (now_ts - self._last_ignored_star_log_at) >= 10.0:
                    self._last_ignored_star_log_at = now_ts
                    self._emit(
                        "shiny_ignored_clear_mode",
                        **{k: v for k, v in payload.items() if k != "kind"},
                        message="清怪模式（出闪不停）：检测到星彩，已记录星彩日历并继续清怪",
                    )
                return False
            self.interrupts.request(InterruptPriority.SHINY_FOUND, "发现闪光奇波", payload)
            return True
        return False

    def _star_frame_hook(self, frame: Any) -> None:
        self._scan_star_frame(frame)

    def _pre_tick(self, ctx: RouteContext) -> None:
        self._current_ctx = ctx
        super()._pre_tick(ctx)
        frame = self.hub.latest()
        if frame is None or frame.seq <= self._star_last_seq:
            frame = self.hub.wait_next(self._star_last_seq, timeout=0.03)
        if frame is None or frame.seq <= self._star_last_seq:
            return
        ok, reason = validate_frame(frame, self.clock(), max_age_sec=self.frame_max_age_sec)
        if not ok:
            self._emit("frame_rejected", reason=reason, seq=int(getattr(frame, "seq", -1)),
                       source=str(getattr(frame, "source", "")), scope="shiny_scan")
            return
        self._scan_star_frame(frame)

    # -- dual-mode segment hooks (fast lap vs clear-mob scan/fight) --------
    def _start_segment_action(self, ctx: RouteContext, segment) -> str:
        if segment.action == "collect":
            return super()._start_segment_action(ctx, segment)
        if not self.route.is_v2:
            return "done"
        # Bat shiny route transit legs separate takeoff and landing from the six scan sites.
        if self.route.id == "xysg_bat_112_shiny" and segment.action == "move":
            ctx.action_controller = "none"
            return "done"
        if self.mode == "fast" or segment.action in ("scan_and_fight", "scan_only"):
            fight = self.mode == "clear" and segment.action == "scan_and_fight"
            ctx.action_controller = "shiny_scan"
            self._save(ctx, "SCANNING", force=True)
            return self.mode_controller.start_scan(ctx, segment, fight=fight)
        ctx.action_controller = "none"
        return "done"

    def _tick_segment_action(self, ctx: RouteContext) -> str | None:
        if ctx.action_controller == "shiny_scan":
            return self.mode_controller.tick(ctx)
        return super()._tick_segment_action(ctx)

    def _on_interrupt(self, request: InterruptRequest, ctx: RouteContext, action: str) -> None:
        if request.priority != InterruptPriority.SHINY_FOUND or action not in ("hold", "break"):
            return
        if self._alerted_seq == request.seq:
            return
        self._alerted_seq = request.seq
        self.alert_count += 1
        self.manual_takeover = False
        payload = dict(request.payload)
        if self.finish_on_shiny and action == "break":
            payload.update({"seq": request.seq, "message": "发现闪光奇波（星彩），已停手并直接完成任务"})
            self.last_alert = payload
            self._save(ctx, "SHINY_FOUND", force=True, extra={"alert": payload})
            self._emit("shiny_found", **payload)
            self._blackbox("shiny_found", payload)
        else:
            payload.update({"seq": request.seq, "message": "发现闪光奇波（星彩），已停止并释放按键，请一键接管手动捕捉"})
            self.last_alert = payload
            self._save(ctx, "AWAITING_TAKEOVER", force=True, extra={"alert": payload})
            self._emit("awaiting_takeover", **payload)
            self._blackbox("shiny_found", payload)
        if self.bridge is not None:
            try:
                self.bridge.send_alert("shiny_found", **{k: v for k, v in payload.items() if k != "kind"})
            except Exception:
                pass
        if self.notify_callback is not None:
            try:
                self.notify_callback(payload)
            except Exception:
                pass

    def _state_paused_tick(self, ctx: RouteContext) -> str | None:
        if self.interrupts.triggering_now() is not None:
            return None
        self.manual_takeover = False
        self.star.clear_alert()
        self._star_last_seq = max(self._star_last_seq, getattr(self.hub, "last_seq", self._star_last_seq))
        self._emit("following", resumed=True, round=self.navigator.rounds_completed + 1)
        if self.route.is_v2: ctx.completed_action_keys.clear(); ctx.prepared_segment_key = None
        return "locate" if ctx.pose is None else "follow"

    def takeover(self) -> None:
        """One-click manual takeover: release everything and hold the paused state."""
        self.manual_takeover = True
        self._release_motion(force_all=True)
        try:
            self.backend.emergency_stop()
        except Exception:
            pass
        self._emit("manual_takeover", message="已接管，可手动捕捉", round=self.navigator.rounds_completed + 1)

    def resume(self) -> None:
        """Resume background automation after manual capture."""
        self.manual_takeover = False
        self.interrupts.clear(InterruptPriority.SHINY_FOUND)
        self.star.clear_alert()
        self.star.reset()
        self.mode_controller.phase = "idle"
        self._star_last_seq = getattr(self.hub, "last_seq", self._star_last_seq)
        self._emit("resuming", message="继续自动路线", round=self.navigator.rounds_completed + 1)

    def run(
        self,
        *,
        max_rounds: int | None = None,
        timeout_sec: float | None = None,
        stop_event: Any | None = None,
        resume: bool = True,
        max_ticks: int = 2_000_000,
    ) -> TaskResult:
        # Waiting for a human takeover is bounded by a finite 24 h session budget; the host
        # watchdog recreates the session if it dies, so no unbounded loop exists.
        wait_budget = float(self.shiny_cfg.get("takeover_wait_sec", 0.0)) or 86400.0
        if timeout_sec is None:
            timeout_sec = max(wait_budget, 60.0)
        return super().run(max_rounds=max_rounds, timeout_sec=timeout_sec, stop_event=stop_event, resume=resume, max_ticks=max_ticks)
