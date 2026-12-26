"""Shared-input Boss combat loop with identity lock and kill evidence gates."""

from __future__ import annotations

import math
import re
from typing import Any, Callable

from .boss_engagement import BossTarget, EngagementTracker, canonical_name
from .boss_io import is_backend_foreground, wait_for_focus
from .contracts import wrap_deg
from .config_schema import default_store
from ..backends.input_backend import InputBackendError
from ..perception.combat_flash import read_combat_flash
from ..perception.combat_hud import DEFAULT_WIPE_REVIVE_POS
from ..perception.popup_guard import try_dismiss_popup_on_bus
from ..perception.team_portraits import detect_slot_character
from ..perception.xiaoyu_fan import read_xiaoyu_fan

NAME_ROI = (0.30, 0.015, 0.70, 0.115)
NAME_FALLBACK_ROI = (0.38, 0.14, 0.66, 0.30)


def _compact(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _strip_level(text: str) -> str:
    return re.sub(r"^(?:Lv\.?|等级)\d+", "", _compact(text), flags=re.IGNORECASE)


def _read_name(frame: Any, ocr: Any, target: BossTarget, known_names: tuple[str, ...]) -> str | None:
    if ocr is None or frame is None:
        return None
    img = getattr(frame, "image", None)
    if img is None:
        return None
    img_w = int(getattr(frame, "width", img.shape[1] if hasattr(img, "shape") else 0))
    scale = 1.0 if img_w >= 1920 else 1.4
    for roi in (NAME_ROI, NAME_FALLBACK_ROI):
        try:
            result = ocr.recognize_region(img, roi, scale=scale)
        except Exception:
            continue
        for raw in getattr(result, "lines", []) or []:
            clean = _strip_level(str(raw.get("text", "")))
            if not clean:
                continue
            if target.matches_name(clean):
                return target.name
            for known in known_names:
                k_norm = canonical_name(known)
                if k_norm and (clean == k_norm or k_norm in clean or clean.endswith(k_norm)):
                    return k_norm
    return None


def _click_revive_and_wait(*, bus: Any, backend: Any, hud: Any, ocr: Any, revive_pos: tuple[float, float],
                           last_seq: int, stop_event: Any, session: Any,
                           clock: Callable[[], float], sleep: Callable[[float], None],
                           report: Callable[[str, dict], None]) -> tuple[bool, int]:
    """Click the normalized '复苏' capsule button on the CHALLENGE FAILED screen and wait for revival."""
    rx, ry = float(revive_pos[0]), float(revive_pos[1])
    backend.emergency_stop()
    report(
        f"检测到全灭（CHALLENGE FAILED），点击「复苏」({rx:.3f}, {ry:.3f}) 并等待复活加载",
        {"state": "party_wiped", "revivePos": [round(rx, 4), round(ry, 4)]},
    )
    clicked = False
    for attempt in range(2):
        if stop_event.is_set() or (session is not None and session.cancelled):
            break
        wait_for_focus(backend, stop_event=stop_event, session=session, clock=clock, sleep=sleep)
        if stop_event.is_set() or (session is not None and session.cancelled):
            break
        try:
            backend.click_normalized(rx, ry, button="left", hold=0.06)
            clicked = True
        except InputBackendError:
            wait_for_focus(backend, stop_event=stop_event, session=session, clock=clock, sleep=sleep)
            continue
        except Exception:
            break
        # Give UI a moment to respond; if wipe screen is still visible after 1.4s, click once more.
        settle_until = clock() + (1.4 if attempt == 0 else 10.0)
        still_wiped = False
        while clock() < settle_until:
            if stop_event.is_set() or (session is not None and session.cancelled):
                return clicked, last_seq
            paused = wait_for_focus(backend, stop_event=stop_event, session=session, clock=clock, sleep=sleep)
            if paused > 0:
                settle_until += paused
                continue
            frame = bus.wait_next(last_seq, timeout=0.1)
            if frame is None:
                sleep(0.05)
                continue
            last_seq = int(frame.seq)
            if hud.is_loading_or_transition(frame.image):
                still_wiped = False
                # Loading started: extend wait briefly for loading to finish
                if attempt == 0:
                    settle_until = max(settle_until, clock() + 8.0)
                continue
            wipe_check = hud.detect_wipe_screen(frame.image, ocr=ocr) if hasattr(hud, "detect_wipe_screen") else {"wiped": False}
            if wipe_check.get("wiped"):
                still_wiped = True
                continue
            # Neither loading nor wipe screen: revival completed!
            return clicked, last_seq
        if not still_wiped:
            return clicked, last_seq
    return clicked, last_seq


def run_combat_round(*, bus: Any, backend: Any, hud: Any, encounter: Any, tracker: EngagementTracker,
                     target: BossTarget, ocr: Any = None, class_slots_raw: str = "auto,auto,auto",
                     stop_event: Any, clock: Callable[[], float], sleep: Callable[[float], None],
                     report: Callable[[str, dict], None], session: Any = None,
                     known_names: tuple[str, ...] = (), max_duration_sec: float = 240.0,
                     name_provider: Callable[[Any], str | None] | None = None,
                     auto_loot: bool = False, boss_config: dict | None = None) -> dict:
    boss_cfg = boss_config if boss_config is not None else default_store().load("tasks")["boss"]
    rotation = hud.rotation_cfg
    raw_specs = [part.strip().lower() for part in str(class_slots_raw or "auto,auto,auto").split(",")]
    while len(raw_specs) < 3:
        raw_specs.append("auto")
    slot_specs = raw_specs[:3]
    classes = hud.parse_slot_classes(class_slots_raw)
    use_simple_rotation = all(spec == "auto" or spec.startswith("char:") for spec in slot_specs)
    started = clock()
    last_seq = int(getattr(bus, "last_seq", 0) or 0)
    last_name_at = float("-inf")
    target_name: str | None = None
    last_lock_at = float("-inf")
    last_dodge_at = started
    next_action_at = started
    next_switch_at = started
    current_slot = 1
    requested_slot: int | None = None
    slot_entered_at = started
    used: set[str] = set()
    last_e = {1: started - 10.0, 2: started - 10.0, 3: started - 10.0}
    last_r = {1: started - 10.0, 2: started - 10.0, 3: started - 10.0}
    last_q = started - 10.0
    last_r_any = started - 10.0
    vanished_since: float | None = None
    last_boss_bar_at = started
    switch_retries = 0
    slot_attacks = 0
    simple_idx = 0
    rotation_number = 1
    second_rotation_f_presses = 0
    use_second_rotation_f = target.name in ("森彩灵蝶", "怯影之翼")
    seen_alive_slots: set[int] = set()
    simple_order = [3, 2, 1]
    combo = 0
    casts = {"ult": 0, "skill": 0, "kibo": 0}
    last_flash_at = started - 2.0
    next_step_in_at = started + 1.5
    step_in_count = 0
    next_sweep_at = started
    sweep_steps = 0
    xiaoyu_burst_until = float("-inf")
    xiaoyu_next_heavy = started
    xiaoyu_saw_bond = False
    xiaoyu_bond_end = float("-inf")
    xiaoyu_empty_frames = 0
    portrait_checked = [spec != "auto" for spec in slot_specs]
    portrait_attempts = [0, 0, 0]
    portrait_next_at = started
    missing_since: float | None = None
    identity_unknown_since: float | None = None
    not_spawned_since: float | None = None
    last_wipe_ocr_at = started - 2.0
    last_esc_check_at = started - 3.0
    no_party_since: float | None = None
    revive_clicked = False
    killed = False
    reason = "timeout"

    def _shift_timers(paused_sec: float) -> None:
        nonlocal started, last_name_at, last_lock_at, last_dodge_at, next_action_at, next_switch_at
        nonlocal slot_entered_at, last_q, last_r_any, vanished_since, last_boss_bar_at, last_flash_at
        nonlocal next_step_in_at, next_sweep_at, xiaoyu_burst_until, xiaoyu_next_heavy, xiaoyu_bond_end
        nonlocal portrait_next_at, missing_since, identity_unknown_since, not_spawned_since, last_wipe_ocr_at, last_esc_check_at, no_party_since
        started += paused_sec
        last_name_at += paused_sec
        last_lock_at += paused_sec
        last_dodge_at += paused_sec
        next_action_at += paused_sec
        next_switch_at += paused_sec
        slot_entered_at += paused_sec
        last_q += paused_sec
        last_r_any += paused_sec
        last_boss_bar_at += paused_sec
        last_flash_at += paused_sec
        next_step_in_at += paused_sec
        next_sweep_at += paused_sec
        xiaoyu_next_heavy += paused_sec
        portrait_next_at += paused_sec
        last_wipe_ocr_at += paused_sec
        last_esc_check_at += paused_sec
        for k in last_e:
            last_e[k] += paused_sec
        for k in last_r:
            last_r[k] += paused_sec
        if vanished_since is not None:
            vanished_since += paused_sec
        if missing_since is not None:
            missing_since += paused_sec
        if identity_unknown_since is not None:
            identity_unknown_since += paused_sec
        if not_spawned_since is not None:
            not_spawned_since += paused_sec
        if no_party_since is not None:
            no_party_since += paused_sec
        if math.isfinite(xiaoyu_burst_until):
            xiaoyu_burst_until += paused_sec
        if math.isfinite(xiaoyu_bond_end):
            xiaoyu_bond_end += paused_sec
        if getattr(tracker, "state", None) is not None and getattr(tracker.state, "last_progress_at", None) is not None:
            tracker.state.last_progress_at += paused_sec

    while not stop_event.is_set() and clock() - started < max_duration_sec:
        if session is not None and session.cancelled:
            break
        paused_sec = wait_for_focus(
            backend,
            stop_event=stop_event,
            session=session,
            clock=clock,
            sleep=sleep,
            on_pause=lambda: report("游戏窗口失焦，战斗已自动暂停，切回窗口后将无缝继续", {"focusLost": True}),
            on_resume=lambda dt: report(f"游戏窗口已切回前台，恢复自动战斗（暂停 {dt:.1f}s）", {"focusResumed": True, "pausedSec": round(dt, 2)}),
        )
        if paused_sec > 0.0:
            _shift_timers(paused_sec)
            continue
        frame = bus.wait_next(last_seq, timeout=0.08)
        if frame is None:
            sleep(0.01)
            continue
        last_seq = int(frame.seq)
        now = float(frame.ts) if getattr(frame, "ts", 0) else clock()
        if session is not None:
            session.touch()
        snap = hud.detect(frame.image, ts=now)
        if snap.loading:
            backend.emergency_stop()
            missing_since = None
            vanished_since = None
            no_party_since = None
            last_boss_bar_at = now
            continue
        alive_raw = snap.party.get("alive_slots_raw", ())
        seen_alive_slots.update(alive_raw)
        boss_present_fast = bool(snap.boss.get("present"))
        if alive_raw or boss_present_fast:
            no_party_since = None
        elif no_party_since is None:
            no_party_since = now
        wipe_info = getattr(snap, "wipe", None) or {}
        should_ocr_wipe = (
            not wipe_info.get("wiped")
            and ocr is not None
            and hasattr(hud, "detect_wipe_screen")
            and (
                snap.death
                or (
                    bool(seen_alive_slots)
                    and no_party_since is not None
                    and now - no_party_since >= 1.5
                    and now - last_r_any >= 2.5
                    and now - last_wipe_ocr_at >= 1.2
                )
            )
        )
        if should_ocr_wipe:
            last_wipe_ocr_at = now
            wipe_info = hud.detect_wipe_screen(frame.image, ocr=ocr, party=snap.party, boss=snap.boss)
        elif wipe_info.get("wiped") and ocr is not None and hasattr(hud, "detect_wipe_screen") and now - last_wipe_ocr_at >= 0.8:
            last_wipe_ocr_at = now
            ocr_wipe = hud.detect_wipe_screen(frame.image, ocr=ocr, party=snap.party, boss=snap.boss)
            if ocr_wipe.get("wiped"):
                wipe_info = ocr_wipe
        if wipe_info.get("wiped"):
            revive_pos = wipe_info.get("revive_pos") or DEFAULT_WIPE_REVIVE_POS
            revive_clicked, last_seq = _click_revive_and_wait(
                bus=bus, backend=backend, hud=hud, ocr=ocr, revive_pos=revive_pos,
                last_seq=last_seq, stop_event=stop_event, session=session,
                clock=clock, sleep=sleep, report=report,
            )
            reason = "party_wiped"
            break
        if snap.death:
            backend.emergency_stop()
            reason = "player_dead"
            break
        # Auto-dismiss 04:00 monthly-card / daily-reward popups if HUD disappeared without wipe/loading.
        if (
            not alive_raw
            and not boss_present_fast
            and not wipe_info.get("wiped")
            and no_party_since is not None
            and now - no_party_since >= 1.2
            and now - last_r_any >= 2.0
            and now - last_esc_check_at >= 1.8
            and getattr(frame, "image", None) is not None
        ):
            pop = try_dismiss_popup_on_bus(
                bus=bus, backend=backend, clock=clock, sleep=sleep,
                stop_check=lambda: bool(stop_event.is_set() or (session is not None and session.cancelled)),
                report=report, ocr=ocr, initial_image=frame.image,
            )
            if pop.dismissed:
                _shift_timers(pop.elapsed_sec)
                no_party_since = None
                last_esc_check_at = clock()
                last_seq = max(last_seq, int(getattr(bus, "last_seq", last_seq)))
                continue
        # Auto-dismiss accidental ESC pause menu if party HUD disappeared without wipe/loading/ult.
        if (
            not alive_raw
            and not boss_present_fast
            and not wipe_info.get("wiped")
            and ocr is not None
            and no_party_since is not None
            and now - no_party_since >= 2.5
            and now - last_r_any >= 3.0
            and now - last_esc_check_at >= 2.0
            and getattr(frame, "image", None) is not None
            and float(frame.image.std()) >= 8.0
        ):
            last_esc_check_at = now
            try:
                esc_res = ocr.recognize_region(frame.image, (0.02, 0.05, 0.98, 0.95), scale=1.0)
                esc_texts = [re.sub(r"\s+", "", str(it.get("text", ""))) for it in (esc_res.get("lines") or [])]
                esc_joined = " ".join(esc_texts)
                strong_esc = any(k in esc_joined for k in ("退出游戏", "退出登录", "返回登录", "系统设置"))
                menu_hits = sum(1 for k in ("编队", "背包", "角色", "设置", "图鉴", "邮件", "公告", "拍照") if k in esc_joined)
                if strong_esc or menu_hits >= 3:
                    report("检测到游戏打开了 ESC 菜单，自动按 ESC 关闭并继续任务", {"escMenuDismissed": True})
                    backend.tap_key("ESC", hold=0.06)
                    sleep(0.45)
                    no_party_since = None
                    continue
            except Exception:
                pass
        try:
            locked, _ratio = encounter.detect_lock_marker(frame.image)
        except Exception:
            locked = False
        boss_present = bool(snap.boss.get("present"))
        if boss_present:
            last_boss_bar_at = now
        name_interval = 0.35 if (boss_present or locked) else (0.6 if tracker.state.target_seen else 2.0)
        if now - last_name_at >= name_interval:
            last_name_at = now
            if name_provider is not None:
                try:
                    target_name = name_provider(frame)
                except Exception:
                    target_name = None
            elif boss_present or locked or tracker.state.target_seen:
                target_name = _read_name(frame, ocr, target, known_names)
            else:
                target_name = None
        hp = float(snap.boss.get("hp_ratio")) if boss_present and snap.boss.get("hp_ratio") is not None else None
        target_name_alive = bool(target_name and target.matches_name(target_name))
        target_still_alive = boss_present or target_name_alive or locked
        boss_visible_for_attack = boss_present or target_name_alive
        death_evidence = False
        if not target_still_alive and tracker.state.target_seen and tracker.state.min_hp is not None \
                and tracker.state.last_progress_at is not None:
            # Guard against ult/flight/occlusion hiding the HP bar at low HP
            # (real log showed 4.7% HP hidden for 3.01s with Boss still alive at 5/5,
            # and Kereixia at 2.6% HP still had nameplate + lock visible while HP bar fell below threshold).
            missing_dur = 0.0 if missing_since is None else (now - missing_since)
            if missing_since is None:
                missing_since = now
            elif tracker.state.min_hp <= 0.08 and missing_dur >= 5.5:
                death_evidence = True
            elif tracker.state.min_hp <= 0.25 and missing_dur >= 8.0:
                death_evidence = True
        elif target_still_alive:
            missing_since = None
        obs = {
            "target_name": target_name, "target_present": boss_present, "boss_hp": hp,
            "lock_state": "locked" if locked else "unlocked", "death_evidence": death_evidence,
            "switch_unconfirmed": False,
        }
        event = tracker.observe(obs, now)
        if session is not None:
            session.record_event(event.state, "combat_observe", seq=frame.seq, observation=obs,
                                 decision=event.to_dict(), outcome=event.reason)
            session.trace_decision({"ts": now, "seq": frame.seq, "state": event.state,
                                    "hp": hp, "locked": locked, "target": target_name})
        if event.kill_confirmed:
            backend.emergency_stop()
            report("已确认首领击败", {"state": "dead", "reason": event.reason})
            killed = True
            reason = "boss_defeated"
            break
        if event.state == "target_mismatch":
            backend.emergency_stop()
            reason = "target_mismatch"
            break
        if event.state == "not_spawned":
            if not_spawned_since is None:
                not_spawned_since = now
            if not locked and sweep_steps < 12 and now >= next_sweep_at:
                sweep_steps += 1
                next_sweep_at = now + 0.45
                try:
                    backend.move_rel(360, 0)
                    backend.click("middle", hold=float(boss_cfg.get("engage", {}).get("lock_click_hold_sec", 0.04)))
                    tracker.notify_lock_clicked(now)
                except Exception:
                    backend.emergency_stop()
                if sweep_steps == 1:
                    report(f"未见 {target.name} 血条，正在旋转 360° 搜寻并锁定目标…",
                           {"state": "not_spawned", "sweep": sweep_steps})
            elif not locked and step_in_count < 4 and now >= next_step_in_at:
                step_in_count += 1
                next_step_in_at = now + 2.0
                try:
                    backend.tap_key("W", hold=0.55)
                    backend.click("middle", hold=float(boss_cfg.get("engage", {}).get("lock_click_hold_sec", 0.04)))
                    tracker.notify_lock_clicked(now)
                except Exception:
                    backend.emergency_stop()
            engage_timeout = max(12.0, min(20.0, float(boss_cfg.get("engage_grace_sec", 15.0))))
            if now - not_spawned_since >= engage_timeout:
                backend.emergency_stop()
                report(f"搜寻 {engage_timeout:.0f} 秒未发现 {target.name}，退出本轮避免卡死",
                       {"state": "not_spawned", "elapsed": round(now - not_spawned_since, 1)})
                reason = "not_spawned"
                break
            continue
        else:
            not_spawned_since = None
        if event.state == "identity_unknown":
            if identity_unknown_since is None:
                identity_unknown_since = now
            # If unlocked while HP bar is visible, perform a 360-degree camera sweep clicking
            # middle-mouse lock after each turn (breaks the deadlock where continue skipped locking).
            if not locked and sweep_steps < 10 and now >= next_sweep_at:
                sweep_steps += 1
                next_sweep_at = now + 0.40
                try:
                    backend.move_rel(360, 0)
                    backend.click("middle", hold=float(boss_cfg.get("engage", {}).get("lock_click_hold_sec", 0.04)))
                    tracker.notify_lock_clicked(now)
                except Exception:
                    backend.emergency_stop()
                if sweep_steps == 1:
                    report("正在旋转 360° 搜索并锁定目标", {"state": "identity_unknown", "sweep": sweep_steps})
            # On a calibrated preset route with visible HP bar (and no target_mismatch),
            # fall through and fight once locked OR after giving the 360° sweep a moment.
            if (
                getattr(target, "calibration", "") == "calibrated"
                and boss_present
                and (locked or sweep_steps >= 10)
                and now - identity_unknown_since >= 1.5
            ):
                pass
            else:
                if now - identity_unknown_since >= 8.0:
                    backend.emergency_stop()
                    reason = "identity_unconfirmed"
                    break
                continue
        else:
            identity_unknown_since = None
        if event.state == "target_vanished":
            # As in OK-AP, allow the scene and party HUD to return before starting
            # the exit timer. The hide grace is bounded even if all slots stay hidden.
            if now - last_r_any < 4.0 or (
                not snap.party.get("alive_slots_raw") and now - last_boss_bar_at < 6.0
            ):
                vanished_since = None
                continue
            if vanished_since is None:
                vanished_since = now
                backend.emergency_stop()
                report("目标暂时消失，正在重新锁定并检查血条", {"state": "target_vanished"})
            vanish_timeout = 6.0 if (
                tracker.state.target_seen
                and tracker.state.min_hp is not None
                and tracker.state.min_hp <= 0.08
            ) else 4.0
            if now - vanished_since < vanish_timeout:
                if not locked and tracker.request_lock(now):
                    backend.click("middle", hold=float(boss_cfg.get("engage", {}).get("lock_click_hold_sec", 0.04)))
                    tracker.notify_lock_clicked(now)
                continue
            backend.emergency_stop()
            reason = "target_vanished"
            break
        vanished_since = None
        if event.state == "lock_lost" and not boss_visible_for_attack:
            backend.emergency_stop()
            continue
        if event.reposition_requested:
            backend.emergency_stop()
            report("长时间未确认掉血，进行有限换位", {"state": "reposition_needed", "reason": event.reason})
            try:
                # Only tap S briefly when the Boss is actually visible; otherwise step forward/sideways
                # so we never back out of aggro/lock range.
                if boss_present and locked:
                    backend.tap_key("S", hold=0.25)
                    sleep(0.10)
                side = "A" if tracker.state.reposition_requests % 2 else "D"
                backend.tap_key(side, hold=0.40)
                backend.tap_key("W", hold=0.45)
            except Exception:
                backend.emergency_stop()
            tracker.notify_repositioned(now)
            next_action_at = now + 0.2
            continue
        # Auto-detect Ruby / Minamoto Chiyo / Tushan Xiaoyu from HUD portraits for any 'auto' slot.
        if boss_present and use_simple_rotation and now >= portrait_next_at and any(
            not portrait_checked[i] and portrait_attempts[i] < 4 for i in range(3)
        ):
            portrait_next_at = now + 0.6
            img_for_portrait = getattr(frame, "image", None)
            used_chars = {s for s in slot_specs if s.startswith("char:")}
            for i in range(3):
                if portrait_checked[i] or portrait_attempts[i] >= 4:
                    continue
                portrait_attempts[i] += 1
                spec_hit, label_hit, score_hit = detect_slot_character(
                    img_for_portrait, i, exclude_specs=used_chars
                )
                if spec_hit is not None:
                    slot_specs[i] = spec_hit
                    portrait_checked[i] = True
                    used_chars.add(spec_hit)
                    report(
                        f"已自动识别 {i + 1} 号位角色：{label_hit}（匹配度 {score_hit:.2f}）",
                        {"slot": i + 1, "character": label_hit, "spec": spec_hit, "score": round(score_hit, 3)},
                    )
        if not locked:
            backend.key_up("W"); backend.key_up("SHIFT")
            if tracker.request_lock(now):
                backend.click("middle", hold=float(boss_cfg.get("engage", {}).get("lock_click_hold_sec", 0.04)))
                tracker.notify_lock_clicked(now)
            # If the preset ended just shy of aggro range, gently walk forward to pull the Boss
            # (never back up or dash away before locking).
            if not boss_present and not tracker.state.target_seen and step_in_count < 4 and now >= next_step_in_at:
                step_in_count += 1
                next_step_in_at = now + 2.5
                try:
                    backend.tap_key("W", hold=0.55)
                    backend.click("middle", hold=float(boss_cfg.get("engage", {}).get("lock_click_hold_sec", 0.04)))
                    tracker.notify_lock_clicked(now)
                except Exception:
                    backend.emergency_stop()
            if not boss_visible_for_attack:
                continue
        # OK-AP-style red/yellow flash defense: only preempt when actively locked on the Boss.
        if locked and boss_present and now - last_flash_at >= 0.55:
            flash = read_combat_flash(getattr(frame, "image", None))
            if flash == "red":
                backend.tap_key("SHIFT", hold=0.07)
                last_flash_at = now
                last_dodge_at = now
                next_action_at = max(next_action_at, now + 0.25)
                continue
            if flash == "yellow":
                backend.click("right", hold=0.07)
                last_flash_at = now
                next_action_at = max(next_action_at, now + 0.25)
                continue
        if now < next_action_at:
            continue
        party = snap.party
        alive = party.get("alive_slots") or [1, 2, 3]
        if use_simple_rotation:
            # 3 -> 2 -> 1 rotation with optional character-specific combos:
            # - char:ruby: charged heavy attack FIRST on entry -> R/E/Q -> basic attacks.
            # - char:minamoto_chiyo: R/E/Q -> ONE charged heavy attack -> sustained basic attacks.
            # - char:tushan_xiaoyu: ported OK-AP fan combo (heavy charge while unbonded, rapid normals while bonded).
            # - auto: R/E/Q -> basic attacks (slot 1 gets 2x field time: 8 vs 4 clicks).
            active_cycle = [s for s in simple_order if s in alive] or simple_order
            current_slot = active_cycle[simple_idx % len(active_cycle)]
            spec = slot_specs[current_slot - 1]
            heavy_hold = float(rotation.get("heavy_hold_sec", 0.65))
            if "switched" not in used:
                backend.tap_key(str(current_slot), hold=float(rotation.get("default_tap_hold_sec", 0.05)))
                used.add("switched")
                slot_entered_at = now
                slot_attacks = 0
                xiaoyu_saw_bond = False
                xiaoyu_bond_end = float("-inf")
                xiaoyu_empty_frames = 0
                xiaoyu_next_heavy = now + 0.45
                next_action_at = now + 0.18
                continue
            if (use_second_rotation_f and rotation_number == 2
                    and current_slot == active_cycle[-1] and second_rotation_f_presses < 3):
                backend.tap_key("F", hold=0.06)
                second_rotation_f_presses += 1
                next_action_at = now + 0.25
                continue
            # 红宝石：入场先重击，之后再放技能（E 优先于 R，避免大招动画吞 E）
            if spec == "char:ruby" and "entry_heavy" not in used:
                backend.click("left", hold=heavy_hold)
                used.add("entry_heavy")
                combo += 1
                next_action_at = now + 0.45
                continue
            # 米蒂（移植 OK-AP）：E -> Q -> 长按重击 1.4s 叠雷印记 -> R 全队超限会心 -> 立刻切主 C
            if spec == "char:mitty":
                if "E" not in used and now - last_e[current_slot] >= 3.0:
                    backend.tap_key("E", hold=0.08)
                    last_e[current_slot] = now; used.add("E"); casts["skill"] += 1
                    next_action_at = now + 0.35
                    continue
                if "Q" not in used and now - last_q >= 4.0:
                    backend.tap_key("Q", hold=0.08)
                    last_q = now; used.add("Q"); casts["kibo"] += 1
                    next_action_at = now + 0.25
                    continue
                if "mitty_heavy" not in used:
                    backend.click("left", hold=1.40)
                    used.add("mitty_heavy")
                    combo += 1
                    next_action_at = now + 0.30
                    continue
                if "R" not in used and now - last_r[current_slot] >= 8.0:
                    backend.tap_key("R", hold=0.08)
                    last_r[current_slot] = now; last_r_any = now; used.add("R"); casts["ult"] += 1
                    next_action_at = now + 0.85
                    continue
                simple_idx = (simple_idx + 1) % len(active_cycle)
                if simple_idx == 0:
                    rotation_number += 1
                used.clear(); slot_attacks = 0; next_action_at = now + 0.12
                continue
            # 末音（移植 OK-AP）：Q -> A*3 -> E -> A*3 -> R(重置E) -> E -> A*3；无大招时多打一轮 E -> A*5
            if spec == "char:morwyn":
                if "Q" not in used and now - last_q >= 4.0:
                    backend.tap_key("Q", hold=0.08)
                    last_q = now; used.add("Q"); casts["kibo"] += 1
                    next_action_at = now + 0.25
                    continue
                if slot_attacks < 3:
                    backend.click("left", hold=float(rotation.get("light_hold_sec", 0.06)))
                    slot_attacks += 1; combo += 1; next_action_at = now + 0.18
                    continue
                if "E1" not in used and now - last_e[current_slot] >= 2.5:
                    backend.tap_key("E", hold=0.08)
                    last_e[current_slot] = now; used.add("E1"); casts["skill"] += 1
                    next_action_at = now + 0.35
                    continue
                if slot_attacks < 6:
                    backend.click("left", hold=float(rotation.get("light_hold_sec", 0.06)))
                    slot_attacks += 1; combo += 1; next_action_at = now + 0.18
                    continue
                if "R" not in used and now - last_r[current_slot] >= 8.0:
                    backend.tap_key("R", hold=0.08)
                    last_r[current_slot] = now; last_r_any = now; used.add("R"); casts["ult"] += 1
                    next_action_at = now + 0.55
                    continue
                if "E2" not in used:
                    backend.tap_key("E", hold=0.08)
                    last_e[current_slot] = now; used.add("E2"); casts["skill"] += 1
                    next_action_at = now + 0.35
                    continue
                if slot_attacks < (10 if "R" in used else 11):
                    backend.click("left", hold=float(rotation.get("light_hold_sec", 0.06)))
                    slot_attacks += 1; combo += 1; next_action_at = now + 0.18
                    continue
                simple_idx = (simple_idx + 1) % len(active_cycle)
                if simple_idx == 0:
                    rotation_number += 1
                used.clear(); slot_attacks = 0; next_action_at = now + 0.12
                continue
            if "E" not in used and now - last_e[current_slot] >= 3.0:
                backend.tap_key("E", hold=0.08)
                last_e[current_slot] = now; used.add("E"); casts["skill"] += 1
                next_action_at = now + 0.35
                continue
            if "R" not in used and now - last_r[current_slot] >= 8.0:
                backend.tap_key("R", hold=0.08)
                last_r[current_slot] = now; last_r_any = now; used.add("R"); casts["ult"] += 1
                if spec == "char:tushan_xiaoyu":
                    xiaoyu_burst_until = now + 6.0
                next_action_at = now + 0.90
                continue
            if "Q" not in used and now - last_q >= 4.0:
                backend.tap_key("Q", hold=0.08)
                last_q = now; used.add("Q"); casts["kibo"] += 1
                next_action_at = now + 0.25
                continue
            # 米砂（移植 OK-AP）：放完 E/R/Q 后长按重击 0.65s 聚怪挂风印记后立刻切人
            if spec == "char:metsa":
                if "metsa_heavy" not in used:
                    backend.click("left", hold=0.65)
                    used.add("metsa_heavy"); combo += 1; next_action_at = now + 0.35
                    continue
                simple_idx = (simple_idx + 1) % len(active_cycle)
                if simple_idx == 0:
                    rotation_number += 1
                used.clear(); slot_attacks = 0; next_action_at = now + 0.12
                continue
            # 寒悠悠：放完技能后长按重击 0.8s 挂火印记聚怪后立刻切主 C
            if spec == "char:han_youyou":
                if "hyy_heavy" not in used:
                    backend.click("left", hold=0.80)
                    used.add("hyy_heavy"); combo += 1; next_action_at = now + 0.30
                    continue
                simple_idx = (simple_idx + 1) % len(active_cycle)
                if simple_idx == 0:
                    rotation_number += 1
                used.clear(); slot_attacks = 0; next_action_at = now + 0.12
                continue
            # 源千代 / 夏儿 / 忒拉拉 / 破防位：放完技能后补一次重击再打普攻
            if spec in ("char:minamoto_chiyo", "char:shalle", "char:terara", "char:abby", "char:lan_xiangzi", "char:faridah", "char:peipei") and "post_skill_heavy" not in used:
                backend.click("left", hold=heavy_hold)
                used.add("post_skill_heavy")
                combo += 1
                next_action_at = now + 0.25
                continue
            # 涂山小玉：移植 OK-AP 折扇判定（未结缘每隔 1.6s 重击攒缘结，结缘后连点普攻至折扇复位）
            if spec == "char:tushan_xiaoyu":
                fan = read_xiaoyu_fan(getattr(frame, "image", None))
                bonded = fan is not None and (fan.bonded or (now < xiaoyu_burst_until and fan.lit))
                if bonded:
                    if not xiaoyu_saw_bond:
                        xiaoyu_saw_bond = True
                        xiaoyu_bond_end = now + 10.0 * (fan.angle / 60.0)
                    else:
                        xiaoyu_bond_end = max(xiaoyu_bond_end, now + 10.0 * (fan.angle / 60.0))
                    xiaoyu_empty_frames = 0
                elif xiaoyu_saw_bond:
                    empty = fan is not None and not fan.lit and fan.angle >= 58
                    xiaoyu_empty_frames = xiaoyu_empty_frames + 1 if empty else 0
                    if now >= xiaoyu_bond_end and (xiaoyu_empty_frames >= 2 or now - slot_entered_at >= 12.0):
                        simple_idx = (simple_idx + 1) % len(active_cycle)
                        if simple_idx == 0:
                            rotation_number += 1
                        used.clear()
                        slot_attacks = 0
                        next_action_at = now + 0.12
                        continue
                # Hard cap so a fully occluded fan never stalls on Xiaoyu forever.
                if now - slot_entered_at >= 12.0 and not bonded:
                    simple_idx = (simple_idx + 1) % len(active_cycle)
                    if simple_idx == 0:
                        rotation_number += 1
                    used.clear()
                    slot_attacks = 0
                    next_action_at = now + 0.12
                    continue
                if not bonded and now >= xiaoyu_burst_until and now >= xiaoyu_next_heavy:
                    backend.click("left", hold=heavy_hold)
                    xiaoyu_next_heavy = now + 1.6
                    combo += 1
                    next_action_at = now + 0.20
                    continue
                backend.click("left", hold=float(rotation.get("light_hold_sec", 0.06)))
                slot_attacks += 1
                combo += 1
                next_action_at = now + 0.15
                continue
            if spec == "char:minamoto_chiyo":
                target_attacks = 32 if current_slot == 1 else 24
                if slot_attacks == 16 and now - last_e[current_slot] >= 3.0:
                    backend.tap_key("E", hold=0.08)
                    last_e[current_slot] = now; casts["skill"] += 1
                    next_action_at = now + 0.30
                    slot_attacks += 1
                    continue
            elif spec in ("char:maple", "char:starborn", "char:cathbelle", "char:luruka", "char:anais",
                          "char:katalua", "char:lily", "char:nono", "char:pengpeng", "char:symphoria"):
                # 速切增幅/辅助位：技能放完只补 2 下普攻立刻把站场时间让给主 C
                target_attacks = 2
            else:
                target_attacks = 8 if current_slot == 1 else 4
            if slot_attacks < target_attacks:
                backend.click("left", hold=float(rotation.get("light_hold_sec", 0.06)))
                slot_attacks += 1
                combo += 1
                next_action_at = now + 0.20
                continue
            simple_idx = (simple_idx + 1) % len(active_cycle)
            if simple_idx == 0:
                rotation_number += 1
            used.clear()
            slot_attacks = 0
            next_action_at = now + 0.12
            continue
        # Class switching with bounded confirmation (explicit role configs).
        order = hud.rotation_order(classes, alive)
        observed = snap.active_slot
        if requested_slot is None and not used and observed is None and any(role != "auto" for role in classes):
            requested_slot = order[0]
        if requested_slot is not None:
            if observed == requested_slot:
                current_slot = requested_slot
                requested_slot = None
                switch_retries = 0
                slot_entered_at = now
                used.clear()
            elif now >= next_switch_at:
                if switch_retries >= 3:
                    reason = "switch_unconfirmed"
                    backend.emergency_stop()
                    break
                backend.tap_key(str(requested_slot), hold=float(rotation["default_tap_hold_sec"]))
                switch_retries += 1
                next_switch_at = now + float(rotation["switch_confirm_sec"])
            continue
        if observed and observed != current_slot:
            current_slot = observed
            slot_entered_at = now
            used.clear()
        profile = hud.classes[classes[current_slot - 1]]
        setup = profile["role"] in rotation["setup_roles"]
        elapsed = now - slot_entered_at
        if setup and "E" not in used and elapsed >= float(rotation["setup_first_sec"]) \
                and now - last_e[current_slot] >= float(rotation["setup_e_cooldown_sec"]):
            backend.tap_key("E", hold=0.06)
            last_e[current_slot] = now; used.add("E"); casts["skill"] += 1
            next_action_at = now + float(rotation["e_cast_wait_sec"])
            continue
        if setup and elapsed < float(rotation["setup_first_sec"]):
            continue
        skills = snap.skills
        used_r = "R" in used
        if skills.get("r_ready") and now - last_r[current_slot] >= float(rotation["r_cooldown_sec"]) and not used_r:
            backend.tap_key("R", hold=0.06)
            last_r[current_slot] = now; last_r_any = now; used.add("R"); casts["ult"] += 1
            next_action_at = now + float(rotation["r_cast_wait_sec"])
            continue
        if not setup and skills.get("q_ready") and now - last_q >= float(rotation["q_cooldown_sec"]):
            backend.tap_key("Q", hold=0.06)
            last_q = now; casts["kibo"] += 1
            next_action_at = now + 0.22
        if not setup and skills.get("e_ready") and now - last_e[current_slot] >= float(rotation["e_cooldown_sec"]):
            backend.tap_key("E", hold=0.06)
            last_e[current_slot] = now; casts["skill"] += 1
            next_action_at = now + float(rotation["e_cast_wait_sec"])
            continue
        if combo >= 3 and now - last_dodge_at >= float(profile["dodge_interval"]):
            if combo % 2 == 0:
                backend.tap_key("SHIFT", hold=0.05)
            else:
                backend.click("right", hold=0.06)
            last_dodge_at = now
            next_action_at = now + 0.16
            combo += 1
            continue
        # Bounded rotation limits and switch selection mirror the legacy class profiles.
        limit = float(profile.get("field_seconds", 5.0))
        if any(role != "auto" for role in classes):
            if setup:
                limit = float(rotation["setup_limit_used_sec"] if used_r else rotation["setup_limit_idle_sec"])
            if profile["role"] == "break" and not snap.boss.get("toughness_up"):
                limit = float(rotation["break_released_limit_sec"])
            if elapsed >= limit:
                nxt = order[(order.index(current_slot) + 1) % len(order)] if current_slot in order else order[0]
                if nxt != current_slot:
                    requested_slot = nxt
                    continue
                slot_entered_at = now; used.clear()
        elif elapsed >= limit or (elapsed >= 1.8 and any(s != current_slot for s in (party.get("qte_ready_slots") or []))):
            nxt = hud.choose_next_slot(current_slot, alive, party.get("qte_ready_slots") or [], classes,
                                       bool(snap.boss.get("toughness_up")))
            if nxt != current_slot:
                requested_slot = nxt
                continue
        combo += 1
        heavy_every = 4 if profile["heavy_attack_ratio"] >= 0.45 else 7
        if combo % heavy_every == 0:
            backend.click("left", hold=float(rotation["heavy_hold_sec"]))
            next_action_at = now + float(rotation["heavy_gap_sec"])
        else:
            backend.click("left", hold=float(rotation["light_hold_sec"]))
            next_action_at = now + float(rotation["light_gap_sec"])
        last_lock_at = now
        if now - last_lock_at > 9.0 and not locked:
            tracker.request_lock(now)
    if stop_event.is_set() or (session is not None and session.cancelled):
        reason = "stopped"
    backend.emergency_stop()
    dead_slots: set[int] = set()
    if seen_alive_slots and reason not in ("stopped", "party_wiped", "player_dead"):
        # Only check slots previously seen alive, so unused slots do not trigger recovery.
        sample_at = clock()
        samples = 0
        deadline = sample_at + 1.2
        while clock() < deadline and not stop_event.is_set() and not (session and session.cancelled):
            paused_sec = wait_for_focus(backend, stop_event=stop_event, session=session, clock=clock, sleep=sleep)
            if paused_sec > 0.0:
                deadline += paused_sec
                sample_at += paused_sec
                continue
            frame = bus.wait_next(last_seq, timeout=0.08)
            if frame is None:
                sleep(0.01)
                continue
            last_seq = int(frame.seq)
            if clock() < sample_at:
                continue
            snap = hud.detect(frame.image, ts=clock(), update_streak=False)
            if snap.loading:
                samples = 0
                continue
            wipe_after = getattr(snap, "wipe", None) or {}
            if not wipe_after.get("wiped") and not snap.party.get("alive_slots_raw") and ocr is not None and hasattr(hud, "detect_wipe_screen"):
                wipe_after = hud.detect_wipe_screen(frame.image, ocr=ocr, party=snap.party, boss=snap.boss)
            if wipe_after.get("wiped"):
                revive_pos = wipe_after.get("revive_pos") or DEFAULT_WIPE_REVIVE_POS
                revive_clicked, last_seq = _click_revive_and_wait(
                    bus=bus, backend=backend, hud=hud, ocr=ocr, revive_pos=revive_pos,
                    last_seq=last_seq, stop_event=stop_event, session=session,
                    clock=clock, sleep=sleep, report=report,
                )
                reason = "party_wiped"
                killed = False
                dead_slots.clear()
                break
            alive_now = set(snap.party.get("alive_slots_raw", ()))
            if not alive_now:
                # Transient full HUD hide (e.g. kill cam / cutscene); wait for HUD to return.
                samples = 0
                continue
            missing = seen_alive_slots - alive_now
            dead_slots = missing if samples == 0 else dead_slots & missing
            samples += 1
            sample_at = clock() + 0.18
            if samples >= 3:
                break
        if samples < 3:
            dead_slots.clear()
    return {"dead_slots": sorted(dead_slots), "victory": bool(killed), "reason": reason,
            "wiped": reason == "party_wiped", "revive_clicked": bool(revive_clicked),
            "duration": round(clock() - started, 2), **casts,
            "tracker_state": tracker.state.state, "kill_confirmed": killed}
