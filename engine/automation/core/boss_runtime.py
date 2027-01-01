"""ROUND-005 Boss runtime shared by the map-boss UI bridge (auto_task runner)."""

from __future__ import annotations

from pathlib import Path
import json
import time
from typing import Any, Callable

from ..backends.input_backend import ForegroundInputBackend
from ..perception.combat_hud import CombatHud
from ..perception.encounter_vision import EncounterVision
from ..perception.locator_service import LocatorService
from ..perception.popup_guard import try_dismiss_popup_on_bus
from .boss_checkpoint import make_checkpoint_detail, queue_signature, validate_checkpoint
from .boss_combat_runtime import run_combat_round
from .boss_daily_store import record_boss_daily_count
from .boss_engagement import BossTargetCatalog, EngagementTracker
from .boss_follow import approach_tracked as _approach_tracked
from .boss_follow import follow_plan as _follow_plan
from .boss_follow import recenter_to_boss_spot as _recenter_to_boss_spot
from .boss_io import (
    CaptureFrameBus,
    LegacyBoxOcrAdapter,
    load_preset_for,
    reactivate_backend_window,
    set_breakpoint_paused,
    wait_for_focus,
)
from .config_schema import ConfigStore, default_store
from .exploration_session import ExplorationSession, WindowBusyError
from .game_recovery import GameRecoveryController, find_fallback_game_exe
from .interrupts import InterruptManager, InterruptPriority
from .mount_controller import MountController
from .route_plan import from_preset
from .teleport_track import probe_boss_daily_remaining, track_and_teleport_named
from .teleport_v2 import TeleportController


RETRYABLE_APPROACH = frozenset({
    "map_transform_low_confidence", "map_open_timeout", "map_frame_timeout",
    "region_mismatch", "beacon_missing", "beacon_not_found", "panel_timeout",
    "card_mismatch", "button_not_confirmed", "landing_timeout", "landing_too_far",
    "landing_unconfirmed", "landing_region_mismatch", "locator_lost",
    "target_marker_missing", "no_progress", "approach_timeout", "leg_timeout",
    "mount_not_confirmed", "dismount_not_confirmed", "mount_failed",
    "dismount_failed", "height_action_failed", "height_unverified",
    "steering_calibration_failed", "input_failed", "drag_ineffective",
    "loading_timeout", "loading_frozen", "retry_budget_exhausted", "icon_not_confirmed",
    "marker_editor", "dialog_confirm_not_found", "locator_unavailable",
})


def run_boss_queue_round005(*, hwnd: int, queue: list[tuple[str, int]], slot_classes_raw: str,
                            stop_event: Any, emit_state: Callable[..., None],
                            cap: Any, ocr_worker: Any, start_step: int = 0, diag_dir: Path | str | None = None,
                            clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                            config: dict | None = None, nav_config: dict | None = None,
                            backend_factory: Callable[[], Any] | None = None,
                            locator: Any | None = None, auto_loot: bool = False,
                            auto_dodge_flash: bool = True, scan_on_engage: bool = True,
                            continuous_loop: bool = False, account: str = "default",
                            checkpoint_detail: Any = None, expected_signature: str | None = None,
                            pause_event: Any = None) -> dict:
    """Run Boss queue using only ExplorationSession/InputBackend/TeleportController/shared route modules."""
    tasks_cfg = config or default_store().load("tasks")
    nav_cfg = nav_config or default_store().load("navigation")
    store = ConfigStore()
    core_cfg = store.load("core")
    catalog = BossTargetCatalog()
    account = str(account or "default")
    queue_list = [(str(name), int(rounds)) for name, rounds in queue]
    total = sum(rounds for _name, rounds in queue_list)
    session_id = f"boss-ui-{int(time.time() * 1000)}"
    data_root = Path(diag_dir).parent if diag_dir else (Path.home() / ".aptools_round005")
    session = None
    backend = None
    completed = 0
    current_sig = queue_signature(queue_list, account, catalog)
    decision = validate_checkpoint(checkpoint_detail, queue=queue_list, account=account,
                                   start_step=start_step, catalog=catalog)
    if expected_signature and str(expected_signature) != current_sig["signature"]:
        decision = {"ok": False, "from": 0, "reason": "ui_queue_signature_mismatch",
                    "total": total, "signature": current_sig, "checkpoint": None}
    if not decision["ok"]:
        resume_from, checkpoint_reason = 0, str(decision["reason"])
    else:
        resume_from, checkpoint_reason = int(decision["from"]), str(decision["reason"])
    completed = resume_from
    result_summary = {"victory": False, "completed": completed, "total": total, "reason": "not_started",
                      "signature": current_sig["signature"], "account": account,
                      "checkpoint_reason": checkpoint_reason}

    def emit(state: str, step: int, total_rounds: int, message: str, checkpoint: bool = False,
             detail: dict | None = None) -> None:
        try:
            if detail is not None:
                emit_state(state, int(step), int(total_rounds), message, bool(checkpoint), checkpoint=detail)
            else:
                emit_state(state, int(step), int(total_rounds), message, bool(checkpoint))
        except TypeError:
            emit_state(state, int(step), int(total_rounds), message, bool(checkpoint))

    order = list(range(total))
    deferred = set()
    saved = decision.get("checkpoint") if checkpoint_reason == "resume" else None
    if saved:
        indices = saved.get("bossOrder")
        retries = saved.get("bossRetries", [])
        if (isinstance(indices, list) and all(type(i) is int for i in indices)
                and sorted(indices) == order and isinstance(retries, list)
                and all(type(i) is int and 0 <= i < total for i in retries)):
            order = indices
            deferred = set(retries)

    def detail_for(progress: int, cycle: int = 0) -> dict:
        detail = make_checkpoint_detail(queue_list, account, catalog, completed=progress, total=total, cycle=cycle)
        if deferred and not cycle:
            detail.update(bossOrder=order.copy(), bossRetries=sorted(deferred))
        return detail

    if not decision["ok"]:
        emit("ERROR", 0, total,
             f"无法继续：{_checkpoint_reason_cn(checkpoint_reason)}，请从头开始", False)
        result_summary.update(reason=checkpoint_reason)
        return result_summary
    owned_locator = locator is None
    try:
        session = ExplorationSession(
            session_id, "boss", window_id=hwnd, clock=clock,
            evidence_path=data_root / "automation_logs" / f"{session_id}.events.jsonl",
            budget_path=data_root / "automation" / "round005_retry_budget.json",
        )
        keymap = {str(k): int(v) for k, v in store.load("combat")["keymap"].items()}
        if backend_factory is not None:
            raw_backend = backend_factory()
        else:
            raw_backend = ForegroundInputBackend(keymap, tap_hold=core_cfg["keyguard"]["default_tap_hold_ms"] / 1000.0,
                                                 max_pressed=core_cfg["keyguard"]["max_pressed_keys"])
            raw_backend.set_target_hwnd(hwnd)
            raw_backend.game_layout = getattr(cap, "game_layout", None)
        backend = session.bind_input(raw_backend, owner="boss", priority=0)
        interrupts = InterruptManager(clock=clock)
        interrupts.add_listener(InterruptPriority.EMERGENCY_STOP, lambda _req: backend.emergency_stop())
        interrupts.add_listener(InterruptPriority.SHINY_FOUND, lambda _req: backend.emergency_stop())
        import threading
        watcher_done = threading.Event()

        def _watch_stop() -> None:
            last_paused = False
            while not watcher_done.wait(0.03):
                if stop_event.is_set() or session.cancelled:
                    set_breakpoint_paused(backend, False)
                    interrupts.request(InterruptPriority.EMERGENCY_STOP, "用户停止")
                    session.cancel("user_stop")
                    break
                if pause_event is not None:
                    now_paused = bool(pause_event.is_set())
                    if now_paused != last_paused:
                        last_paused = now_paused
                        set_breakpoint_paused(backend, now_paused)
                        if now_paused:
                            try:
                                backend.emergency_stop()
                            except Exception:
                                pass
                            emit("PAUSED", completed, total, "已断点暂停（按 F8 继续，此时可自由切窗口）", False, detail_for(completed))
                        else:
                            reactivate_backend_window(backend)
                            emit("RUNNING", completed, total, "已从断点恢复，继续执行", False, detail_for(completed))
        threading.Thread(target=_watch_stop, name="boss-stop-watch", daemon=True).start()
        bus = CaptureFrameBus(cap, clock=clock, max_age_sec=float(nav_cfg.get("round005", {}).get("frame_max_age_sec", .13)))
        bus.hud = CombatHud(clock=clock)
        ocr = LegacyBoxOcrAdapter(ocr_worker)
        if locator is None:
            try:
                locator = LocatorService(clock=clock)
            except Exception:
                locator = None
        mount = MountController(bus, backend, interrupts=interrupts, nav_config=nav_cfg, clock=clock, sleep=sleep)
        recovery_cfg = tasks_cfg.get("recovery", {}) if isinstance(tasks_cfg, dict) else {}
        game_recovery = GameRecoveryController(
            hub=bus,
            backend=backend,
            locator=locator,
            ocr=ocr,
            hud=bus.hud,
            interrupts=interrupts,
            session=session,
            clock=clock,
            sleep=sleep,
            max_restarts=int(recovery_cfg.get("max_restarts", 3)),
            cooldown_sec=float(recovery_cfg.get("cooldown_sec", 120.0)),
            window_wait_sec=float(recovery_cfg.get("window_wait_sec", 90.0)),
            enter_world_timeout_sec=float(recovery_cfg.get("enter_world_timeout_sec", 150.0)),
            fallback_exe_finder=lambda: find_fallback_game_exe(data_root / "aptools.db"),
            on_event=lambda stage, fields: (
                persist_log(f"game_recovery:{stage}", fields),
                emit("RUNNING", completed, total, str(fields.get("message") or f"游戏恢复中({stage})"), False, detail_for(completed)),
            ),
        )
        tp_kwargs: dict[str, Any] = dict(
            hub=bus, backend=backend, ocr=ocr, config=tasks_cfg, interrupts=interrupts,
            clock=clock, sleep=sleep, locator=locator, session=session,
            on_event=lambda event, fields: _on_teleport_event(persist_log, event, fields),
        )
        if recovery_cfg.get("auto_restart_frozen_game", True):
            tp_kwargs["game_recovery"] = game_recovery
        teleport = TeleportController(**tp_kwargs)

        def persist_log(event: str, fields: dict) -> None:
            try:
                log_dir = data_root / "automation_logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                with (log_dir / "boss_round005_events.jsonl").open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"sessionId": session_id, "algorithm": session.algorithm,
                                             "event": event, **fields}, ensure_ascii=False, default=str) + "\n")
            except OSError:
                pass
            session.record_event("teleport" if event.startswith(("map", "bigmap", "start", "region", "select", "verify", "confirm", "wait", "landing", "teleport", "click_", "track_")) else "approach",
                                 event, decision={"stage": fields.get("stage")}, outcome=str(fields.get("reason", "")))

        known_names = catalog.all_known_names()
        if not queue_list or total <= 0:
            emit("SUSPENDED_CHECKPOINT", 0, max(0, total), "Boss 队列为空或次数无效，请重新选择目标", True, detail_for(0))
            result_summary.update(reason="invalid_queue"); return result_summary
        if checkpoint_reason not in ("fresh_start", "resume", "already_completed"):
            emit("RUNNING", 0, total, f"旧断点不可用（{_checkpoint_reason_cn(checkpoint_reason)}），已从第 1 轮重新开始", False,
                 detail_for(0))
        elif checkpoint_reason == "resume":
            emit("RUNNING", resumed_step(resume_from, total), total,
                 f"已校验断点，从第 {resume_from + 1}/{total} 轮继续", False, detail_for(resume_from))
        if checkpoint_reason == "already_completed":
            counts = f"已处理 {completed}/{total} 轮"
            if continuous_loop and not stop_event.is_set():
                emit("RUNNING", 0, total, f"队列已完成（{counts}），开始下一轮", True, detail_for(0))
                result_summary.update(victory=True, completed=completed, reason="cycle_complete")
                return result_summary
            emit("DONE", total, total, f"自动刷地图Boss 队列全部完成（{counts}）", False)
            result_summary.update(victory=True, completed=completed, reason="finished"); return result_summary
        # Sequential per-Boss queue order: finish all target rounds of one Boss
        # (waiting in place for respawn) before moving to the next Boss.
        steps = [
            (name, r)
            for name, rounds in queue_list
            for r in range(1, rounds + 1)
        ]
        respawn_wait_sec = max(0.0, float(tasks_cfg.get("boss", {}).get("respawn_wait_sec", 60.0)))
        verify_daily_count = bool(tasks_cfg.get("boss", {}).get("verify_daily_count", False))
        verify_on_boss_finish = bool(tasks_cfg.get("boss", {}).get("verify_on_boss_finish", True))
        in_place_target: str | None = None
        in_place_spot: tuple[str, tuple[float, float]] | None = None
        in_place_wait_retries: dict[str, int] = {}
        confirmed = unconfirmed = 0
        daily_remaining: dict[str, int] = {}
        daily_limits: dict[str, int] = {}
        block_start_idx: dict[str, int] = {}
        block_initial_remaining: dict[str, int] = {}
        block_target_remaining: dict[str, int] = {}
        post_verify_retries: dict[str, int] = {}
        wiped_targets: set[str] = set()
        dark_death_retries: dict[str, int] = {}
        visit_combat_fails: dict[str, int] = {}
        pending_unconfirmed_rem: dict[str, int] = {}
        consecutive_map_open_fails = 0
        last_map_open_fail_boss: str | None = None
        steps = [steps[i] for i in order]
        failed = []

        def _persist_daily_count(boss_name: str, remaining: int, limit_val: int | None = None, *,
                                 verified: bool = True, source: str = "map_probe") -> None:
            record_boss_daily_count(
                data_root,
                boss_name,
                int(remaining),
                int(limit_val or daily_limits.get(boss_name) or 5),
                verified=verified,
                source=source,
            )

        def _clear_block_tracking(boss_name: str) -> None:
            block_start_idx.pop(boss_name, None)
            block_initial_remaining.pop(boss_name, None)
            block_target_remaining.pop(boss_name, None)
            post_verify_retries.pop(boss_name, None)

        def _boss_block_end(start_idx: int, boss_name: str) -> int:
            end_idx = start_idx + 1
            while end_idx < len(steps) and catalog.resolve(steps[end_idx][0]).name == boss_name:
                end_idx += 1
            return end_idx

        def _defer_boss_block(start_idx: int, boss_name: str) -> tuple[bool, int]:
            """Move all remaining contiguous rounds of boss_name to queue tail once."""
            block_end = _boss_block_end(start_idx, boss_name)
            block_len = block_end - start_idx
            if block_end >= len(steps):
                return False, block_len
            if any(order[idx] in deferred for idx in range(start_idx, block_end)):
                return False, block_len
            moved_order = order[start_idx:block_end]
            moved_steps = steps[start_idx:block_end]
            del order[start_idx:block_end]
            del steps[start_idx:block_end]
            order.extend(moved_order)
            steps.extend(moved_steps)
            deferred.update(moved_order)
            visit_combat_fails.pop(boss_name, None)
            _clear_block_tracking(boss_name)
            return True, block_len

        def _reset_teleport_breaker() -> None:
            """Never let failures on one Boss trip the global teleport breaker for subsequent Bosses."""
            rec = getattr(teleport, "recovery", None)
            if rec is not None and hasattr(rec, "record_success"):
                try:
                    rec.record_success()
                except Exception:
                    pass

        while completed < total:
            step_index = completed
            raw_name, round_no = steps[step_index]
            if stop_event.is_set() or session.cancelled:
                emit("SUSPENDED_CHECKPOINT", completed, total,
                     f"已手动暂停（已完成 {completed}/{total} 轮）", True, detail_for(completed))
                result_summary.update(reason="stopped", completed=completed); return result_summary
            wait_for_focus(
                backend,
                stop_event=stop_event,
                session=session,
                clock=clock,
                sleep=sleep,
                on_pause=lambda: emit("RUNNING", completed, total, "游戏窗口失焦，已自动暂停，切回游戏窗口后将无缝继续", False, detail_for(completed)),
                on_resume=lambda dt: emit("RUNNING", completed, total, f"游戏窗口已切回前台，继续执行队列（暂停 {dt:.1f}s）", False, detail_for(completed)),
            )
            if stop_event.is_set() or session.cancelled:
                emit("SUSPENDED_CHECKPOINT", completed, total,
                     f"已手动暂停（已完成 {completed}/{total} 轮）", True, detail_for(completed))
                result_summary.update(reason="stopped", completed=completed); return result_summary
            target = catalog.resolve(raw_name)
            prefix = f"[{step_index + 1}/{total} {raw_name} 第{round_no}轮]"
            block_start_idx.setdefault(target.name, step_index)
            if target.name in wiped_targets:
                in_place_target = None
                in_place_spot = None
                completed = step_index + 1
                emit("RUNNING", completed, total,
                     f"{prefix} {target.name} 本轮已全灭跳过，直接前往下一个 Boss",
                     True, detail_for(completed))
                continue
            if target.name in daily_remaining and daily_remaining[target.name] <= 0:
                in_place_target = None
                in_place_spot = None
                completed = step_index + 1
                emit("RUNNING", completed, total,
                     f"{prefix} {target.name} 今日剩余挑战次数已为 0，跳过等待与战斗",
                     True, detail_for(completed))
                continue
            branch = "预设路线" if target.preset_key else ("直传首领" if target.anchor_id else "自动追踪")
            emit("RUNNING", completed, total, f"{prefix} 开始执行 · {target.name}（{branch}）", False, detail_for(completed))

            def report(msg: str, fields: dict | None = None) -> None:
                emit("RUNNING", completed, total, f"{prefix} {msg}", False, detail_for(completed))
                session.record_event("boss", "progress", observation={"target": target.name, "branch": branch},
                                     decision=dict(fields or {}), outcome=msg)
            try:
                count_from_target_card = False
                if in_place_target == target.name:
                    ok, reason = True, "in_place_respawn"
                    report("原地等待刷新完成，直接接战下一轮")
                else:
                    data, key = load_preset_for(target)
                    ok, reason = False, "preset_missing"
                    if data is not None:
                        plan = from_preset(data, key=key, region=target.region)
                        probe_before_tp = bool(
                            verify_daily_count
                            or visit_combat_fails.get(target.name, 0) > 0
                            or (
                                target.name not in daily_remaining
                                and bool(tasks_cfg.get("boss", {}).get("probe_daily_before_teleport", True))
                            )
                        )
                        ok, reason = _follow_plan(plan=plan, target=target, bus=bus, backend=backend, locator=locator,
                                                  mount=mount, session=session, teleport=teleport, stop_event=stop_event,
                                                  clock=clock, sleep=sleep, report=report, on_event=persist_log,
                                                  task_cfg=tasks_cfg, nav_cfg=nav_cfg,
                                                  probe_separate_card=probe_before_tp)
                        # Persist any Boss daily count that teleport already verified even if walking failed.
                        if not ok and getattr(teleport, "last_count_boss", None) == target.name:
                            probed_pre = getattr(teleport, "last_remaining_challenges", None)
                            if probed_pre is not None:
                                daily_remaining[target.name] = int(probed_pre)
                                daily_limits[target.name] = int(getattr(teleport, "last_daily_limit", None) or daily_limits.get(target.name) or 5)
                                _persist_daily_count(target.name, daily_remaining[target.name], daily_limits[target.name], verified=True, source="pre_fight")
                        # Fallback channel for direct-teleport Bosses (e.g. 巨刺凶鸟 / 炎鬃霸主 / 阿玛尔蒂亚):
                        # if preset icon/card/landing failed, try tracked Boss approach before giving up or deferring.
                        shark_blocked = target.name == "猎燃狂鲨" and reason == "no_progress"
                        if not ok and not (stop_event.is_set() or session.cancelled) and (shark_blocked or reason in (
                            "icon_not_confirmed", "card_mismatch", "beacon_missing", "beacon_not_found",
                            "button_not_confirmed", "landing_timeout", "landing_too_far",
                        )):
                            try:
                                from .anchor_catalog import default_anchor_catalog
                                anc_chk = default_anchor_catalog().lookup(target.region, target.anchor_id) if (target.region and target.anchor_id) else None
                            except Exception:
                                anc_chk = None
                            if shark_blocked or (anc_chk is not None and getattr(anc_chk, "category", "") in ("boss", "mythical_boss")):
                                report(
                                    f"预设路线起点未完成（{_reason_cn(reason)}），自动改用首领名追踪传送接近 {target.name}",
                                    {"fallbackFrom": reason},
                                )
                                _reset_teleport_breaker()
                                count_from_target_card = True
                                ok, reason = _approach_tracked(
                                    target=target, teleport=teleport, bus=bus, backend=backend,
                                    ocr=ocr, locator=locator, session=session, stop_event=stop_event,
                                    clock=clock, sleep=sleep, report=report, nav_cfg=nav_cfg,
                                    task_cfg=tasks_cfg, held=set(),
                                )
                                if ok:
                                    in_place_spot = None
                        ordered_legs = getattr(plan, "ordered_legs", None)
                        plan_region = getattr(plan, "region", None) or target.region
                        if ok and not count_from_target_card and ordered_legs and getattr(ordered_legs[-1], "points_world", None):
                            in_place_spot = (plan_region, ordered_legs[-1].points_world[-1])
                    else:
                        count_from_target_card = True
                        ok, reason = _approach_tracked(target=target, teleport=teleport, bus=bus, backend=backend,
                                                       ocr=ocr, locator=locator, session=session, stop_event=stop_event,
                                                       clock=clock, sleep=sleep, report=report, nav_cfg=nav_cfg,
                                                       task_cfg=tasks_cfg, held=set())
                        if ok:
                            in_place_spot = None
                            if target.region and locator is not None:
                                try:
                                    latest_f = bus.latest()
                                    if latest_f is not None:
                                        fix_now = locator.locate(latest_f.image, ts=latest_f.ts)
                                        if fix_now is not None and str(getattr(fix_now, "region", "")) == target.region:
                                            from .contracts import map_transform
                                            tf_spot = map_transform(target.region)
                                            in_place_spot = (target.region, tf_spot.canvas_to_world(float(fix_now.x), float(fix_now.y)))
                                except Exception:
                                    pass
                            if in_place_spot is None and target.region and target.anchor_id:
                                try:
                                    from .anchor_catalog import default_anchor_catalog
                                    anc = default_anchor_catalog().lookup(target.region, target.anchor_id)
                                    if anc is not None:
                                        in_place_spot = (target.region, anc.spawn_xy)
                                except Exception:
                                    pass
            except Exception as step_exc:
                try:
                    backend.emergency_stop()
                except Exception:
                    pass
                in_place_target = None
                in_place_spot = None
                _reset_teleport_breaker()
                if stop_event.is_set() or session.cancelled:
                    emit("SUSPENDED_CHECKPOINT", completed, total, "已停止并保存进度", True, detail_for(completed))
                    result_summary.update(reason="stopped", completed=completed)
                    return result_summary
                moved, block_len = _defer_boss_block(step_index, target.name)
                persist_log(
                    "boss_approach_exception",
                    {
                        "target": target.name,
                        "errorType": type(step_exc).__name__,
                        "error": str(step_exc),
                        "deferred": moved,
                        "blockLen": block_len,
                    },
                )
                if moved:
                    emit("RUNNING", completed, total,
                         f"{prefix} 接近阶段异常（{type(step_exc).__name__}: {step_exc}），已将 {target.name} 剩余 {block_len} 次排到队尾，先打下一个 Boss",
                         True, detail_for(completed))
                    continue
                block_end = _boss_block_end(step_index, target.name)
                for skip_idx in range(step_index, block_end):
                    failed.append({"target": target.name, "round": steps[skip_idx][1], "reason": f"exception:{type(step_exc).__name__}"})
                completed = block_end
                emit("RUNNING", completed, total,
                     f"{prefix} 接近阶段异常（{type(step_exc).__name__}: {step_exc}），已跳过 {target.name} 并继续队列剩余 Boss",
                     True, detail_for(completed))
                continue
            if stop_event.is_set() or session.cancelled:
                emit("SUSPENDED_CHECKPOINT", completed, total, "已停止并保存进度", True, detail_for(completed))
                result_summary.update(reason="stopped", completed=completed)
                return result_summary
            if not ok:
                in_place_target = None
                in_place_spot = None
                _reset_teleport_breaker()
                if reason == "map_open_timeout":
                    if target.name != last_map_open_fail_boss:
                        consecutive_map_open_fails += 1
                        last_map_open_fail_boss = target.name
                    if consecutive_map_open_fails == 2:
                        if hasattr(backend, "release_os_modifiers"):
                            try:
                                backend.release_os_modifiers()
                            except Exception:
                                pass
                        if hasattr(backend, "reactivate_window"):
                            try:
                                backend.reactivate_window()
                            except Exception:
                                pass
                        emit("RUNNING", completed, total,
                             f"{prefix} 连续 2 个首领无法按 M 打开地图，已自动释放修饰键并重新聚焦游戏窗口",
                             False, detail_for(completed))
                    elif consecutive_map_open_fails >= 3:
                        backend.keyguard.release_all()
                        emit("SUSPENDED_CHECKPOINT", completed, total,
                             f"{prefix} 连续 {consecutive_map_open_fails} 个首领均无法按 M 打开地图（子会话可能卡住修饰键或游戏失去键盘焦点），已暂停队列避免空跑跳过后续首领；请点一下游戏画面后继续",
                             True, detail_for(completed))
                        result_summary.update(reason="input_unresponsive", completed=completed, failed=failed)
                        return result_summary
                else:
                    consecutive_map_open_fails = 0
                    last_map_open_fail_boss = None
                if reason in RETRYABLE_APPROACH:
                    backend.keyguard.release_all()
                    if target.region and target.anchor_id:
                        from .anchor_catalog import default_anchor_catalog
                        anchor = default_anchor_catalog().lookup(target.region, target.anchor_id)
                        if anchor is not None:
                            session.reset_retry(f"teleport:{target.region}:{anchor.local_id}")
                    moved, block_len = _defer_boss_block(step_index, target.name)
                    persist_log("boss_approach_failed", {"target": target.name, "reason": reason, "deferred": moved, "blockLen": block_len})
                    if moved:
                        emit("RUNNING", completed, total,
                             f"{prefix} {_reason_cn(reason)}，已将 {target.name} 剩余 {block_len} 次整体排到队尾，先打下一个 Boss",
                             True, detail_for(completed))
                        continue
                    block_end = _boss_block_end(step_index, target.name)
                    for skip_idx in range(step_index, block_end):
                        failed.append({"target": target.name, "round": steps[skip_idx][1], "reason": reason})
                    completed = block_end
                    visit_combat_fails.pop(target.name, None)
                    pending_unconfirmed_rem.pop(target.name, None)
                    emit("RUNNING", completed, total,
                         f"{prefix} 补试仍失败：{_reason_cn(reason)}，跳过 {target.name} 剩余 {block_len} 次并继续下一个 Boss",
                         True, detail_for(completed))
                    continue
                if reason in ("stopped", "emergency_stop") or str(reason).startswith("interrupted:"):
                    emit("SUSPENDED_CHECKPOINT", completed, total,
                         f"{prefix} 已停止：{_reason_cn(reason)}", True, detail_for(completed))
                    result_summary.update(reason=reason, completed=completed); return result_summary
                block_end = _boss_block_end(step_index, target.name)
                block_len = block_end - step_index
                for skip_idx in range(step_index, block_end):
                    failed.append({"target": target.name, "round": steps[skip_idx][1], "reason": reason})
                completed = block_end
                visit_combat_fails.pop(target.name, None)
                pending_unconfirmed_rem.pop(target.name, None)
                emit("RUNNING", completed, total,
                     f"{prefix} 跳过：{target.name} 剩余 {block_len} 次（{_reason_cn(reason)}），继续执行队列剩余目标",
                     True, detail_for(completed))
                continue
            consecutive_map_open_fails = 0
            last_map_open_fail_boss = None
            prev_rem = daily_remaining.get(target.name)
            if reason == "daily_limit_reached":
                prev_rem = 0
                daily_remaining[target.name] = 0
                _persist_daily_count(target.name, 0, daily_limits.get(target.name, 5), verified=True, source="pre_fight")
            elif in_place_target != target.name or prev_rem is None:
                pre_limit = None
                if count_from_target_card or getattr(teleport, "last_count_boss", None) == target.name:
                    fresh = getattr(teleport, "last_remaining_challenges", None)
                    if fresh is not None:
                        prev_rem = int(fresh)
                        pre_limit = getattr(teleport, "last_daily_limit", None)
                if prev_rem is None and verify_daily_count:
                    prev_rem, pre_limit = probe_boss_daily_remaining(
                        teleport, target.name, region_hint=target.region
                    )
                if prev_rem is not None:
                    daily_remaining[target.name] = prev_rem
                    daily_limits[target.name] = int(pre_limit or daily_limits.get(target.name) or 5)
                    _persist_daily_count(target.name, prev_rem, daily_limits[target.name], verified=True, source="pre_fight")
                    planned_left = _boss_block_end(step_index, target.name) - step_index
                    if target.name not in block_target_remaining:
                        block_initial_remaining[target.name] = prev_rem
                        block_target_remaining[target.name] = max(0, prev_rem - planned_left)
                    expected_after = block_target_remaining[target.name]
                    if 0 < prev_rem < planned_left:
                        report(
                            f"战前核对：{target.name} 剩余挑战次数 {prev_rem}/{daily_limits[target.name]}（队列设定剩余 {planned_left} 次，将自动钳制为 {prev_rem} 次，打到 0/{daily_limits[target.name]} 后切下一个）",
                            {"remainingBefore": prev_rem, "plannedLeft": planned_left, "targetRemaining": expected_after, "clamped": True},
                        )
                    else:
                        report(
                            f"战前核对：{target.name} 剩余挑战次数 {prev_rem}/{daily_limits[target.name]}（目标打 {planned_left} 次，预期打完剩 {expected_after}/{daily_limits[target.name]}）",
                            {"remainingBefore": prev_rem, "plannedLeft": planned_left, "targetRemaining": expected_after},
                        )
            if stop_event.is_set() or session.cancelled:
                emit("SUSPENDED_CHECKPOINT", completed, total, "已停止并保存进度", True, detail_for(completed))
                result_summary.update(reason="stopped", completed=completed)
                return result_summary
            if verify_daily_count and prev_rem is not None:
                prev_pending = pending_unconfirmed_rem.pop(target.name, None)
                if prev_pending is not None and prev_rem < prev_pending:
                    block_end = _boss_block_end(step_index, target.name)
                    credited = min(prev_pending - prev_rem, block_end - step_index)
                    if credited > 0:
                        confirmed += credited
                        completed += credited
                        visit_combat_fails[target.name] = 0
                        report(
                            f"战前次数核对发现上一轮已击杀（{prev_pending} → {prev_rem}/{daily_limits.get(target.name, 5)}），已补记 {credited} 次",
                            {"creditedKills": credited, "remainingBefore": prev_rem},
                        )
                        if completed >= block_end:
                            in_place_target = None
                            continue
                        step_index = completed
                        raw_name, round_no = steps[step_index]
                        prefix = f"[{step_index + 1}/{total} {raw_name} 第{round_no}轮]"
            if prev_rem == 0:
                daily_remaining[target.name] = 0
                _persist_daily_count(target.name, 0, daily_limits.get(target.name, 5), verified=True, source="pre_fight")
                _clear_block_tracking(target.name)
                in_place_target = None
                in_place_spot = None
                block_end = _boss_block_end(step_index, target.name)
                completed = block_end
                visit_combat_fails.pop(target.name, None)
                pending_unconfirmed_rem.pop(target.name, None)
                emit("RUNNING", completed, total,
                     f"{prefix} {target.name} 今日剩余挑战次数已为 0，直接切换队列中的下一个 Boss",
                     True, detail_for(completed))
                continue
            was_in_place = in_place_target == target.name
            # Keep one proven contact point for the entire consecutive block.
            # Re-sampling after each fight would accumulate drift.
            contact_attempts = 0
            def remember_contact(frame):
                nonlocal contact_attempts, in_place_spot
                contact_attempts += 1
                try:
                    fix = locator.locate(frame.image, ts=frame.ts)
                    expected = target.region or (in_place_spot and in_place_spot[0])
                    if (fix is not None and (not expected or fix.region == expected)
                            and float(fix.confidence) >= 0.4 and 0 <= fix.x <= 8192 and 0 <= fix.y <= 8192):
                        from .contracts import map_transform
                        point = map_transform(fix.region).canvas_to_world(float(fix.x), float(fix.y))
                        in_place_spot = (fix.region, point)
                        report(f"已记录 {target.name} 实际接战位置，战后回到这里")
                        return True
                except Exception as exc:
                    if contact_attempts == 1:
                        report(f"读取接战位置失败：{exc}")
                if contact_attempts >= 3:
                    report("接战定位不稳定，保留原路线归位点")
                    return True
                return False

            tracker = EngagementTracker(
                target,
                kill_hp_ratio=float(tasks_cfg.get("boss", {}).get("kill_hp_ratio", 0.004)),
            )
            try:
                combat = run_combat_round(bus=bus, backend=backend, hud=bus.hud, encounter=EncounterVision(nav_cfg),
                                          tracker=tracker, target=target, ocr=ocr, class_slots_raw=slot_classes_raw,
                                          stop_event=stop_event, clock=clock, sleep=sleep,
                                          report=lambda m, f=None: report(m, f), session=session,
                                          on_contact=remember_contact if locator is not None and (not was_in_place or in_place_spot is None) else None,
                                          known_names=known_names,
                                          max_duration_sec=float(tasks_cfg["boss"].get("max_combat_sec", 240.0)),
                                          auto_loot=False, boss_config={**tasks_cfg["boss"], "auto_dodge_flash": auto_dodge_flash,
                                                                         "scan_on_engage": scan_on_engage})
            except Exception as combat_exc:
                try:
                    backend.emergency_stop()
                except Exception:
                    pass
                in_place_target = None
                if stop_event.is_set() or session.cancelled:
                    emit("SUSPENDED_CHECKPOINT", completed, total, "已停止并保存进度", True, detail_for(completed))
                    result_summary.update(reason="stopped", completed=completed)
                    return result_summary
                unconfirmed += 1
                completed = step_index + 1
                emit("RUNNING", completed, total,
                     f"{prefix} 战斗阶段异常（{type(combat_exc).__name__}: {combat_exc}），已松键跳过并继续队列下一个目标",
                     True, detail_for(completed))
                continue
            victory = bool(combat.get("victory"))
            combat_reason = str(combat.get("reason", "kill_unconfirmed"))
            report(f"战斗结果 {combat_reason}，持续 {combat.get('duration', 0)} 秒，倒地栏位 {combat.get('dead_slots', [])}，闪反开关 {auto_dodge_flash}")
            if combat_reason in ("party_wiped", "player_dead"):
                in_place_target = None
                in_place_spot = None
                death_kind = "全队倒地" if combat_reason == "party_wiped" else "画面变暗且未识别到存活角色，疑似倒地"
                recovery_status = "复苏界面已退出" if combat.get("revive_clicked") else "复活未确认"
                if not combat.get("revive_clicked") and not (stop_event.is_set() or session.cancelled):
                    report(f"{death_kind}，尝试传送复活", {"reason": combat_reason})
                    if _revive_via_waypoint(teleport, backend, target, session, sleep):
                        recovery_status = "复活传送完成"
                if combat_reason == "player_dead":
                    # Unconfirmed dark-screen death (no CHALLENGE FAILED wipe UI): retry/defer once
                    # before skipping remaining rounds so Boss phase cutscenes never leave 1/5 or 3/5 unfinished.
                    retries = dark_death_retries.get(target.name, 0)
                    if retries < 1:
                        dark_death_retries[target.name] = retries + 1
                        moved, block_len = _defer_boss_block(step_index, target.name)
                        if moved:
                            emit("RUNNING", completed, total,
                                 f"{prefix} {death_kind}，{recovery_status}，已将 {target.name} 剩余 {block_len} 次排到队尾补打，先打下一个 Boss",
                                 True, detail_for(completed))
                            continue
                        emit("RUNNING", completed, total,
                             f"{prefix} {death_kind}，{recovery_status}，不跳过并重新定位补打 {target.name}（1/1）",
                             False, detail_for(completed))
                        continue
                wiped_targets.add(target.name)
                unconfirmed += 1
                completed = step_index + 1
                emit("RUNNING", completed, total,
                     f"{prefix} {death_kind}，{recovery_status}，跳过 {target.name} 剩余轮次，前往下一个 Boss",
                     True, detail_for(completed))
                continue
            should_probe_map = verify_daily_count and (
                victory or combat_reason in (
                    "target_vanished", "kill_unconfirmed", "timeout", "target_mismatch",
                    "identity_unconfirmed", "lock_lost", "attack_unconfirmed")
            )
            if not verify_daily_count and not victory:
                # 固定次数原地连刷模式：只要实际交战打出了技能/持续输出且目标血条消失，视为击杀完成；
                # 绝不中途开大地图误判或切去别的 Boss。
                total_casts = int(combat.get("ult", 0)) + int(combat.get("skill", 0)) + int(combat.get("kibo", 0))
                combat_dur = float(combat.get("duration", 0.0) or 0.0)
                if combat_reason in ("target_vanished", "kill_unconfirmed") and (
                    (total_casts >= 2 and combat_dur >= 8.0)
                    or total_casts >= 3
                    or combat_dur >= 18.0
                ):
                    victory = True
                    report(
                        f"已交战 {combat_dur:.1f} 秒（技能 {total_casts} 次）且目标消失，判定本轮击杀完成，准备原地等待刷新",
                        {"reason": combat_reason, "casts": total_casts, "duration": combat_dur},
                    )
            if should_probe_map and not (stop_event.is_set() or session.cancelled):
                pending = (catalog.resolve(raw).name for raw, _ in steps[step_index + 1:])
                next_target = next((name for name in pending if daily_remaining.get(name, 1) > 0 and name not in wiped_targets), None)
                reuse_map = next_target is not None and next_target != target.name
                probed_rem, probed_limit = probe_boss_daily_remaining(
                    teleport, target.name, region_hint=target.region, previous_remaining=prev_rem,
                    keep_map_open=reuse_map,
                )
                if probed_rem is not None:
                    probed_rem = int(probed_rem)
                    limit_val = int(probed_limit or daily_limits.get(target.name) or 5)
                    daily_limits_before = daily_limits.get(target.name, limit_val)
                    daily_limits[target.name] = limit_val
                    _persist_daily_count(target.name, probed_rem, limit_val, verified=True, source="post_fight")
                    if prev_rem is not None:
                        if probed_rem == prev_rem - 1 and limit_val == daily_limits_before:
                            # Proven kill: daily challenge count actually decreased!
                            victory = True
                            daily_remaining[target.name] = probed_rem
                            report(f"地图次数校验通过：{target.name} 剩余次数 {prev_rem} → {probed_rem}/{limit_val}（确认已击杀）")
                        else:
                            # A different change cannot verify a single kill.
                            victory = False
                            if combat_reason not in ("target_mismatch", "identity_unconfirmed"):
                                combat_reason = "daily_count_not_decreased"
                            daily_remaining[target.name] = probed_rem
                            report(f"地图次数未确认击杀：{target.name} 剩余次数 {prev_rem} → {probed_rem}/{limit_val}（预期减少 1）")
                    else:
                        daily_remaining[target.name] = probed_rem
                        report(f"战后读到 {target.name} 剩余次数 {probed_rem}/{limit_val}，缺少战前读数")
                else:
                    daily_remaining.pop(target.name, None)
                    report(f"地图未读到 {target.name} 的战后次数，不推算剩余次数")
            if stop_event.is_set() or session.cancelled:
                emit("SUSPENDED_CHECKPOINT", completed, total, "已手动暂停", True, detail_for(completed))
                result_summary.update(reason="stopped", completed=completed)
                return result_summary
            dead_slots = combat.get("dead_slots", [])
            if dead_slots:
                report(f"战后检查：队伍 {', '.join(map(str, dead_slots))} 号位疑似阵亡",
                       {"dead_slots": dead_slots})
            revived_after_combat = False
            if dead_slots and not (stop_event.is_set() or session.cancelled):
                report("检测到战后角色阵亡，正在传送到任意传送点复活后再继续",
                       {"reason": combat_reason, "dead_slots": dead_slots})
                revived_after_combat = _revive_via_waypoint(teleport, backend, target, session, sleep)
                in_place_target = None
                report("复活传送已完成，继续执行队列" if revived_after_combat else "复活传送未完全确认，仍继续尝试后续队列",
                       {"revived": revived_after_combat})
            if not verify_daily_count and not victory:
                if combat_reason in ("stopped", "emergency_stop") or str(combat_reason).startswith("interrupted:"):
                    emit("SUSPENDED_CHECKPOINT", completed, total,
                         f"{prefix} 已停止：{_reason_cn(combat_reason)}", True, detail_for(completed))
                    result_summary.update(reason=combat_reason, completed=completed); return result_summary
                # 原地还没刷新出 Boss（如等 60 秒后仍差几秒刷新）：若未偏离过远则原地归位补等 1 次；
                # 若已偏离点位（>20m / 遇阻 / 偏离方向），立即放弃原地死等并重新传送定位补打！
                retries_here = in_place_wait_retries.get(target.name, 0)
                retry_identity = was_in_place and combat_reason == "identity_unconfirmed"
                if not dead_slots and not revived_after_combat and retries_here < 1 and (retry_identity or combat_reason in (
                    "not_spawned", "lock_lost", "attack_unconfirmed", "target_vanished", "kill_unconfirmed", "timeout"
                )):
                    in_place_wait_retries[target.name] = retries_here + 1
                    extra_wait = min(15.0, respawn_wait_sec) if respawn_wait_sec > 0 else 0.0
                    emit("RUNNING", completed, total,
                         f"{prefix} 原地暂未锁到 {target.name}（{_reason_cn(combat_reason)}），正在归位并补等 {int(round(extra_wait))} 秒后重试（1/1）",
                         False, detail_for(completed))
                    wait_until = clock() + extra_wait
                    if in_place_spot is not None:
                        rc_status, _rc_dist = _recenter_to_boss_spot(
                            region=in_place_spot[0],
                            spot_world=in_place_spot[1],
                            bus=bus,
                            backend=backend,
                            locator=locator,
                            session=session,
                            stop_event=stop_event,
                            clock=clock,
                            sleep=sleep,
                            report=report,
                            nav_cfg=nav_cfg,
                            max_sec=min(12.0, max(6.0, extra_wait)),
                        )
                        if rc_status in ("too_far", "diverged") or (
                            rc_status in ("stalled", "timeout") and _rc_dist is not None and _rc_dist > 20.0
                        ):
                            in_place_target = None
                            in_place_spot = None
                            in_place_wait_retries[target.name] = 0
                            emit("RUNNING", completed, total,
                                 f"{prefix} 已偏离 {target.name} 点位过远（{_rc_dist if _rc_dist is not None else '?'}m），改为重新传送定位补打",
                                 False, detail_for(completed))
                            continue
                    if extra_wait > 0:
                        waited_fallback = 0.0
                        while clock() < wait_until and waited_fallback < extra_wait:
                            if stop_event.is_set() or session.cancelled:
                                emit("SUSPENDED_CHECKPOINT", completed, total,
                                     f"等待刷新时已手动暂停（已完成 {completed}/{total} 轮）", True, detail_for(completed))
                                result_summary.update(reason="stopped", completed=completed)
                                return result_summary
                            paused_sec = wait_for_focus(
                                backend,
                                stop_event=stop_event,
                                session=session,
                                clock=clock,
                                sleep=sleep,
                                on_pause=lambda: emit("RUNNING", completed, total,
                                                      f"{prefix} 游戏窗口失焦，暂停等待 {target.name} 刷新，切回窗口后自动继续",
                                                      False, detail_for(completed)),
                                on_resume=lambda dt: emit("RUNNING", completed, total,
                                                          f"{prefix} 窗口已切回前台，继续等待 {target.name} 刷新（暂停 {dt:.1f}s）",
                                                          False, detail_for(completed)),
                            )
                            if paused_sec > 0.0:
                                wait_until += paused_sec
                                continue
                            step_sleep = min(0.5, max(0.0, wait_until - clock()))
                            before_t = clock()
                            sleep(step_sleep)
                            if clock() <= before_t:
                                waited_fallback += step_sleep
                    in_place_target = target.name
                    continue
                # 原地补等仍未锁到：禁止继续原地死循环刷空！清空原地标记，优先重新传送补打 1 次，仍失败则排到队尾或跳过
                in_place_wait_retries[target.name] = 0
                in_place_target = None
                in_place_spot = None
                visit_combat_fails[target.name] = visit_combat_fails.get(target.name, 0) + 1
                if visit_combat_fails[target.name] == 1 and was_in_place:
                    emit("RUNNING", completed, total,
                         f"{prefix} 原地多次未发现 {target.name}（{_reason_cn(combat_reason)}），重新传送定位补打本轮",
                         False, detail_for(completed))
                    continue
                moved, block_len = _defer_boss_block(step_index, target.name)
                if moved:
                    emit("RUNNING", completed, total,
                         f"{prefix} 连续未确认击杀（{_reason_cn(combat_reason)}），已将 {target.name} 剩余 {block_len} 次整体排到队尾，先打下一个 Boss",
                         True, detail_for(completed))
                    continue
                unconfirmed += 1
                completed = step_index + 1
                visit_combat_fails[target.name] = 0
                emit("RUNNING", completed, total,
                     f"{prefix} 本轮未确认击杀（{_reason_cn(combat_reason)}），继续队列剩余目标",
                     True, detail_for(completed))
                continue
            if should_probe_map and not victory:
                in_place_target = None
                visit_combat_fails[target.name] = visit_combat_fails.get(target.name, 0) + 1
                if prev_rem is not None:
                    pending_unconfirmed_rem[target.name] = prev_rem
                if visit_combat_fails[target.name] == 1 and was_in_place:
                    emit("RUNNING", completed, total,
                         f"{prefix} 原地连刷未确认击杀（{_reason_cn(combat_reason)}），不消耗目标次数，重新定位补打 {target.name}",
                         False, detail_for(completed))
                    continue
                moved, block_len = _defer_boss_block(step_index, target.name)
                if moved:
                    emit("RUNNING", completed, total,
                         f"{prefix} 未确认击杀（{_reason_cn(combat_reason)}），已将 {target.name} 剩余 {block_len} 次整体排到队尾，先打下一个 Boss",
                         True, detail_for(completed))
                    continue
                unconfirmed += 1
                completed = step_index + 1
                visit_combat_fails[target.name] = 0
                pending_unconfirmed_rem.pop(target.name, None)
                emit("RUNNING", completed, total,
                     f"{prefix} 未确认击杀（{_reason_cn(combat_reason)}），不计击杀，继续队列",
                     True, detail_for(completed))
                continue
            if victory:
                visit_combat_fails[target.name] = 0
                in_place_wait_retries[target.name] = 0
                pending_unconfirmed_rem.pop(target.name, None)
                confirmed += 1
                completed = step_index + 1
                if not verify_daily_count and target.name in daily_remaining:
                    daily_remaining[target.name] = max(0, int(daily_remaining[target.name]) - 1)
                    _persist_daily_count(
                        target.name,
                        daily_remaining[target.name],
                        daily_limits.get(target.name, 5),
                        verified=False,
                        source="kill_estimate",
                    )
                # Persist the confirmed kill immediately (checkpoint event, state still RUNNING).
                emit("RUNNING", completed, total,
                     f"{prefix} 已确认击杀（耗时 {combat['duration']} 秒，大招 {combat['ult']} / 战技 {combat['skill']} / 奇波 {combat['kibo']}）",
                     True, detail_for(completed))
                # Find the next unexhausted step in the queue.
                block_end = _boss_block_end(step_index, target.name)
                next_same_boss = (
                    step_index + 1 < len(steps)
                    and catalog.resolve(steps[step_index + 1][0]).name == target.name
                )
                exhausted = target.name in daily_remaining and daily_remaining[target.name] <= 0
                block_finishing = (not next_same_boss) or exhausted
                if (
                    not verify_daily_count
                    and verify_on_boss_finish
                    and block_finishing
                    and not (stop_event.is_set() or session.cancelled)
                ):
                    pending_after = (catalog.resolve(raw).name for raw, _ in steps[block_end:])
                    next_target = next(
                        (name for name in pending_after if daily_remaining.get(name, 1) > 0 and name not in wiped_targets),
                        None,
                    )
                    reuse_map = next_target is not None and next_target != target.name
                    probed_rem, probed_limit = probe_boss_daily_remaining(
                        teleport,
                        target.name,
                        region_hint=target.region,
                        previous_remaining=daily_remaining.get(target.name),
                        keep_map_open=reuse_map,
                    )
                    if probed_rem is not None:
                        probed_rem = int(probed_rem)
                        limit_val = int(probed_limit or daily_limits.get(target.name) or 5)
                        daily_remaining[target.name] = probed_rem
                        daily_limits[target.name] = limit_val
                        _persist_daily_count(target.name, probed_rem, limit_val, verified=True, source="post_block_verify")
                        expected_rem = block_target_remaining.get(target.name)
                        if expected_rem is not None and probed_rem > expected_rem:
                            shortfall = probed_rem - expected_rem
                            retries = post_verify_retries.get(target.name, 0)
                            if retries < 2:
                                post_verify_retries[target.name] = retries + 1
                                in_place_target = None
                                in_place_spot = None
                                if not next_same_boss or (block_end - completed) < shortfall:
                                    completed = max(block_start_idx.get(target.name, step_index), block_end - shortfall)
                                emit(
                                    "RUNNING",
                                    completed,
                                    total,
                                    f"{prefix} 结案核对发现 {target.name} 今日仍剩 {probed_rem}/{limit_val}（目标剩余 {expected_rem}/{limit_val}，还差 {shortfall} 次），自动补打后再切换下一个 Boss",
                                    False,
                                    detail_for(completed),
                                )
                                continue
                            emit(
                                "RUNNING",
                                completed,
                                total,
                                f"{prefix} 结案核对：{target.name} 今日剩余 {probed_rem}/{limit_val}（已达补打上限，更新数据并切换下一个 Boss）",
                                True,
                                detail_for(completed),
                            )
                        elif expected_rem is not None:
                            emit(
                                "RUNNING",
                                completed,
                                total,
                                f"{prefix} 结案核对合规：{target.name} 今日剩余 {probed_rem}/{limit_val}（目标剩余 {expected_rem}/{limit_val}），已更新数据并准备切换下一个 Boss",
                                False,
                                detail_for(completed),
                            )
                        else:
                            emit(
                                "RUNNING",
                                completed,
                                total,
                                f"{prefix} 结案核对：{target.name} 今日剩余 {probed_rem}/{limit_val}，已更新数据",
                                False,
                                detail_for(completed),
                            )
                        exhausted = probed_rem <= 0
                    else:
                        report(f"结案核对未读到 {target.name} 今日剩余次数，按本地计数继续")
                    _clear_block_tracking(target.name)
                elif block_finishing:
                    _clear_block_tracking(target.name)
                if next_same_boss and exhausted:
                    in_place_target = None
                    in_place_spot = None
                    completed = block_end
                    emit("RUNNING", completed, total,
                         f"{prefix} {target.name} 今日剩余挑战次数已用完（0），跳过后续轮次直接切换下一个 Boss",
                         True, detail_for(completed))
                elif next_same_boss and not dead_slots and not revived_after_combat:
                    wait_until = clock() + respawn_wait_sec

                    def return_to_contact(stage, budget):
                        nonlocal wait_until
                        if not in_place_spot or stop_event.is_set() or session.cancelled:
                            return "unavailable", None
                        def extend_wait(seconds):
                            nonlocal wait_until
                            wait_until += seconds
                        try:
                            status, distance = _recenter_to_boss_spot(
                                region=in_place_spot[0], spot_world=in_place_spot[1],
                                bus=bus, backend=backend, locator=locator, session=session,
                                stop_event=stop_event, clock=clock, sleep=sleep, report=report,
                                nav_cfg=nav_cfg, max_sec=budget, arrive_tol=2.5,
                                max_walk_dist=75.0, on_pause_elapsed=extend_wait,
                            )
                        except Exception as exc:
                            backend.emergency_stop()
                            report(f"{stage}归位异常，已松键：{exc}")
                            return "error", None
                        remaining = f"，剩余 {distance:.1f} 米" if distance is not None else ""
                        report(f"{stage}归位检查：{status}{remaining}")
                        return status, distance

                    if in_place_spot is None:
                        report("缺少接战坐标，刷新后就地搜寻首领")
                    rc_status, _rc_dist = return_to_contact("战后", 18.0)
                    if rc_status in ("stalled", "locator_unavailable", "diverged", "timeout") and clock() + 4 < wait_until:
                        report("战后归位未到位，等待动作结束后重新测向")
                        for _ in range(15):
                            if stop_event.is_set() or session.cancelled:
                                break
                            sleep(.1)
                        rc_status, _rc_dist = return_to_contact("战后重试", 12.0)
                    if rc_status == "too_far":
                        in_place_target = None
                        in_place_spot = None
                    else:
                        if respawn_wait_sec > 0 and clock() < wait_until:
                            waited_fallback = 0.0
                            last_announced = -1
                            rem_now = max(0.0, wait_until - clock())
                            emit("RUNNING", completed, total,
                                 f"{prefix} 原地等待 {int(round(rem_now))} 秒等待 {target.name} 刷新…",
                                 False, detail_for(completed))
                            while clock() < wait_until and waited_fallback < respawn_wait_sec:
                                if stop_event.is_set() or session.cancelled:
                                    emit("SUSPENDED_CHECKPOINT", completed, total,
                                         f"等待刷新时已手动暂停（已完成 {completed}/{total} 轮）", True, detail_for(completed))
                                    result_summary.update(reason="stopped", completed=completed)
                                    return result_summary
                                paused_sec = wait_for_focus(
                                    backend,
                                    stop_event=stop_event,
                                    session=session,
                                    clock=clock,
                                    sleep=sleep,
                                    on_pause=lambda: emit("RUNNING", completed, total,
                                                          f"{prefix} 游戏窗口失焦，暂停等待 {target.name} 刷新，切回窗口后自动继续",
                                                          False, detail_for(completed)),
                                    on_resume=lambda dt: emit("RUNNING", completed, total,
                                                              f"{prefix} 窗口已切回前台，继续等待 {target.name} 刷新（暂停 {dt:.1f}s）",
                                                              False, detail_for(completed)),
                                )
                                if paused_sec > 0.0:
                                    wait_until += paused_sec
                                    continue
                                remaining = max(0.0, wait_until - clock())
                                rem_bucket = int(remaining // 10) * 10
                                if rem_bucket > 0 and rem_bucket != last_announced and remaining < respawn_wait_sec - 1.0:
                                    last_announced = rem_bucket
                                    emit("RUNNING", completed, total,
                                         f"{prefix} 等待 {target.name} 刷新中，剩余约 {rem_bucket} 秒…",
                                         False, detail_for(completed))
                                step_sleep = min(0.5, remaining)
                                before_t = clock()
                                sleep(step_sleep)
                                if clock() <= before_t:
                                    waited_fallback += step_sleep
                                if int(clock() * 0.5) != int(before_t * 0.5) and hasattr(bus, "latest"):
                                    try:
                                        peek = bus.latest()
                                        if peek is not None and getattr(peek, "image", None) is not None:
                                            try_dismiss_popup_on_bus(
                                                bus=bus, backend=backend, clock=clock, sleep=sleep,
                                                stop_check=lambda: bool(stop_event.is_set() or session.cancelled),
                                                report=report, ocr=ocr, initial_image=peek.image,
                                            )
                                    except Exception:
                                        pass
                        # Retry after reward animations, knockback and transient minimap loss.
                        if respawn_wait_sec > 0 or rc_status not in ("already_close", "recentered"):
                            rc_status, _rc_dist = return_to_contact("刷新前", 10.0)
                        if rc_status == "too_far":
                            in_place_target = None
                            in_place_spot = None
                        else:
                            in_place_target = target.name
                else:
                    in_place_target = None
                    in_place_spot = None
                continue
            if combat_reason in ("stopped", "emergency_stop") or str(combat_reason).startswith("interrupted:"):
                emit("SUSPENDED_CHECKPOINT", completed, total,
                     f"{prefix} 已停止：{_reason_cn(combat_reason)}", True, detail_for(completed))
                result_summary.update(reason=combat_reason, completed=completed); return result_summary
            in_place_target = None
            visit_combat_fails[target.name] = visit_combat_fails.get(target.name, 0) + 1
            if prev_rem is not None:
                pending_unconfirmed_rem[target.name] = prev_rem
            if visit_combat_fails[target.name] == 1 and (was_in_place or combat_reason == "not_spawned"):
                emit("RUNNING", completed, total,
                     f"{prefix} 本轮未确认击杀（{_reason_cn(combat_reason)}），不消耗目标次数，重新定位补打 {target.name}",
                     False, detail_for(completed))
                continue
            moved, block_len = _defer_boss_block(step_index, target.name)
            if moved:
                emit("RUNNING", completed, total,
                     f"{prefix} 连续未确认击杀（{_reason_cn(combat_reason)}），已将 {target.name} 剩余 {block_len} 次整体排到队尾，先打下一个 Boss",
                     True, detail_for(completed))
                continue
            unconfirmed += 1
            completed = step_index + 1
            visit_combat_fails[target.name] = 0
            pending_unconfirmed_rem.pop(target.name, None)
            emit("RUNNING", completed, total,
                 f"{prefix} 未确认击杀（{_reason_cn(combat_reason)}），记录后继续队列剩余目标",
                 True, detail_for(completed))
            continue
        result_summary.update(confirmed=confirmed, unconfirmed=unconfirmed, approach_failed=failed)
        counts = f"本次确认击杀 {confirmed}，未确认 {unconfirmed}，跳过 {total - resume_from - confirmed - unconfirmed - len(failed)}"
        if failed:
            counts += f"，接近失败 {len(failed)}（" + "、".join(item["target"] for item in failed) + "）"
        if continuous_loop and not stop_event.is_set():
            # Never emit the host-terminal DONE between loop cycles.
            emit("RUNNING", 0, total, f"队列本轮完成（{counts}），继续下一轮", True, detail_for(0, cycle=1))
            result_summary.update(victory=True, completed=completed, reason="cycle_complete"); return result_summary
        emit("DONE", total, total, f"自动刷地图Boss 队列全部完成（{counts}）", False)
        result_summary.update(victory=True, completed=completed, reason="finished"); return result_summary
    except WindowBusyError as exc:
        emit("SUSPENDED_CHECKPOINT", completed, total, f"启动失败：{exc}", True, detail_for(completed))
        result_summary.update(reason="window_busy", completed=completed); return result_summary
    except Exception as exc:
        import traceback
        result_summary.update(error_type=type(exc).__name__, error=str(exc),
                              traceback=traceback.format_exc(limit=12))
        emit("SUSPENDED_CHECKPOINT", completed, total, f"自动打 Boss 异常：{exc}", True, detail_for(completed))
        result_summary.update(reason="exception", completed=completed); return result_summary
    finally:
        try:
            watcher_done.set()
        except Exception:
            pass
        if owned_locator and locator is not None:
            locator.close()
        if session is not None:
            session.close()
        elif backend is not None:
            try:
                backend.close()
            except Exception:
                pass


def resumed_step(resume_from: int, total: int) -> int:
    return min(max(0, resume_from), max(0, total))


def _on_teleport_event(sink: Callable[[str, dict], None], event: str, fields: dict) -> None:
    try:
        sink(event, fields)
    except Exception:
        pass


_CHECKPOINT_REASON_CN = {
    "legacy_checkpoint_without_signature": "旧断点缺少队列签名",
    "checkpoint_version_mismatch": "断点版本不同",
    "queue_signature_mismatch": "队列目标、顺序、次数或账号已变化",
    "ui_queue_signature_mismatch": "界面队列与执行队列不一致",
    "invalid_checkpoint_progress": "断点进度无效",
    "negative_checkpoint_progress": "断点进度为负数",
    "negative_start_step": "起始步数为负数",
    "checkpoint_out_of_range": "断点超出当前队列范围",
    "checkpoint_total_mismatch": "断点轮数与当前队列不符",
    "checkpoint_step_mismatch": "断点步数与已确认进度不一致",
}


def _checkpoint_reason_cn(reason: str) -> str:
    return _CHECKPOINT_REASON_CN.get(reason, reason or "未知原因")


_REASON_CN = {
    "unknown_beacon": "所选起点无效或不属于当前区域", "region_mismatch": "当前地图区域不符",
    "unlocked": "该信标尚未解锁", "card_mismatch": "选中卡片目标不符", "button_tracking_only": "该目标目前只能追踪",
    "map_open_timeout": "未确认打开地图", "beacon_missing": "未找到目标或图标", "landing_timeout": "未确认落地位置",
    "landing_too_far": "实际落点偏离预期起点", "landing_region_mismatch": "落地区域不符",
    "landing_unconfirmed": "落地位置只确认了一帧", "locator_lost": "小地图定位丢失", "locator_unavailable": "定位资料不可用",
    "no_progress": "连续六秒没有沿线有效进展", "height_action_failed": "关键升降动作未完成",
    "height_unverified": "高度证据不足", "mount_failed": "未确认切换坐骑", "mount_not_confirmed": "未确认起飞或落地",
    "dismount_failed": "未确认下坐骑", "dismount_not_confirmed": "未确认下坐骑",
    "leg_timeout": "路线分段超时", "target_marker_missing": "未找到目标距离标记",
    "daily_count_not_decreased": "地图剩余挑战次数未能确认减少 1",
    "target_mismatch": "目标名称与队列不符", "identity_unconfirmed": "未能确认目标身份",
    "target_vanished": "目标消失，未确认击杀", "lock_lost": "锁定丢失，未确认击杀",
    "switch_unconfirmed": "未能确认切换角色", "player_dead": "角色倒地", "party_wiped": "队伍全灭",
    "not_spawned": "未发现首领目标（可能尚未刷新或位置偏移）", "stopped": "任务已停止",
    "no_teleport": "已选择不传送", "attack_unconfirmed": "攻击未确认", "kill_unconfirmed": "未确认击杀",
    "approach_timeout": "接近目标超时", "timeout": "超时未完成",
}
_NEXT_CN = {
    "target_mismatch": "已停止攻击，请核对队列名称与游戏目标",
    "target_vanished": "已停止本轮，请检查目标是否刷新或走远",
    "lock_lost": "已停止本轮，请检查锁定与目标位置",
    "switch_unconfirmed": "已暂停，请检查角色状态后继续",
    "height_action_failed": "已停止推进，请检查高度场景证据",
    "height_unverified": "已停止推进，未取得可靠高度证据，请提供本地场景图后重试",
    "locator_lost": "已松开移动，请检查小地图是否被遮挡",
    "no_progress": "已松开移动，请检查障碍或重新选择起点",
    "landing_too_far": "已停止移动，请检查起点样本或重新选择信标",
    "unlocked": "请先在游戏内解锁该信标",
    "region_mismatch": "请切换到对应区域地图",
    "card_mismatch": "已停止点击，请核对目标名称",
    "player_dead": "正在传送到任意传送点复活并继续任务",
}


def _revive_via_waypoint(teleport: Any, backend: Any, target: Any, session: Any,
                         sleep: Callable[[float], None]) -> bool:
    """Best-effort revive: teleport to any reachable waypoint without blindly pressing ESC on main HUD."""
    try:
        backend.keyguard.release_all()
    except Exception:
        pass
    candidates: list[tuple[str, str]] = []
    if getattr(target, "region", None) and getattr(target, "anchor_id", None):
        candidates.append((str(target.region), str(target.anchor_id)))
    for fallback in (("xysg", "1001001"), ("fls", "1011001")):
        if fallback not in candidates:
            candidates.append(fallback)
    for region, beacon_id in candidates:
        try:
            if session is not None:
                session.reset_retry(f"teleport:{region}:{beacon_id}")
            outcome = teleport.teleport(region, choice=beacon_id, default_id=beacon_id)
            if getattr(outcome, "ok", False):
                return True
        except Exception:
            continue
    return False


def _reason_cn(reason: str) -> str:
    return _REASON_CN.get(reason, reason or "未知原因")


def _next_step_cn(reason: str) -> str:
    return _NEXT_CN.get(reason, "已松开按键并保留进度，请检查现场后继续")
