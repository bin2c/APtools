#!/usr/bin/env python3
"""
APtools 通用 + 分职业大世界 Boss 自动战斗引擎（纯视觉 + 模拟键鼠，不碰内存）

参考 ok-ap 的 CombatState / BaseChar / Scheduler 思路，结合《蓝色星原》五大职业机制：
  - auto      (通用/零配置): 任意队伍/单人/残队通用，纯 HUD 驱动（R大招 > Q奇波 > E战技 > 亮蓝QTE切人 > 普攻+闪避轮切）
  - onslaught (猛攻/主C):   长站场输出，Boss 失衡/破韧时延长爆发窗口
  - break     (破坏/破防):   Boss 架势条存在时高频重击 + 战技削韧，破韧后切主C爆发
  - burst     (爆发/速切):   入场即倾泻 R + E + Q + 速打连段，快速轮转
  - amplify   (增幅/挂印):   快速放 E + R + Q 挂增益/印记后切人
  - support   (辅助/治疗):   快速放 E/R 维持续航与护盾后切人

所有 HUD ROI 坐标均由 2560x1440 实机录屏标定，归一化自适应 1920x1080 等任意 16:9 分辨率。
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Callable

import cv2
import numpy as np

from resource_updater import (
    USER32,
    _Input,
    _InputUnion,
    _KeyInput,
    _MouseInput,
    send_input,
    send_key,
)

# ---------------------------------------------------------------------------
# Calibrated normalized ROIs (from 2560x1440 Bandicam recording)
# ---------------------------------------------------------------------------
# Top-center Boss HP red bar & toughness/stagger bar right underneath
BOX_BOSS_HP_BAR = (0.335, 0.055, 0.665, 0.096)
BOX_BOSS_STAGGER_BAR = (0.335, 0.092, 0.665, 0.118)

# Bottom-right skill icon centers (Q=奇波技能, E=角色战技, R=终结技/星鸣技)
SKILL_Q_BOX = (0.832, 0.875, 0.880, 0.950)
SKILL_E_BOX = (0.883, 0.875, 0.931, 0.950)
SKILL_R_BOX = (0.934, 0.875, 0.984, 0.955)

# Right-side 3 party slots: white HP bar + cyan QTE switch bar + active slot badge
PARTY_SLOTS_ROI = (
    # (slot_index, hp_box, qte_cyan_box, badge_box)
    (1, (0.875, 0.236, 0.924, 0.252), (0.892, 0.249, 0.926, 0.264), (0.958, 0.198, 0.985, 0.232)),
    (2, (0.875, 0.312, 0.924, 0.328), (0.892, 0.324, 0.926, 0.340), (0.958, 0.274, 0.985, 0.308)),
    (3, (0.875, 0.388, 0.924, 0.404), (0.892, 0.400, 0.926, 0.416), (0.958, 0.350, 0.985, 0.384)),
)

# Virtual key codes
VK_MAP = {
    "1": 0x31,
    "2": 0x32,
    "3": 0x33,
    "W": 0x57,
    "A": 0x41,
    "S": 0x53,
    "D": 0x44,
    "E": 0x45,
    "F": 0x46,
    "M": 0x4D,
    "Q": 0x51,
    "R": 0x52,
    "T": 0x54,
    "SHIFT": 0x10,
    "SPACE": 0x20,
    "ESC": 0x1B,
}

VALID_CLASSES = ("auto", "onslaught", "break", "burst", "amplify", "support")


@dataclass(frozen=True)
class ClassCombatProfile:
    role: str
    label: str
    field_seconds: float          # Target on-field duration before rotating
    heavy_attack_ratio: float     # Probability/frequency of weaving charged heavy attack
    prefer_when_staggered: bool   # Stay longer / prioritize switch-in when boss is staggered
    prefer_when_tough: bool       # Prioritize switch-in while boss toughness bar is up
    dodge_interval: float         # Seconds between defensive dodge/parry checks


CLASS_PROFILES: dict[str, ClassCombatProfile] = {
    "auto": ClassCombatProfile("auto", "通用自动", 5.0, 0.25, False, False, 3.4),
    "onslaught": ClassCombatProfile("onslaught", "猛攻主C", 7.2, 0.20, True, False, 3.6),
    "break": ClassCombatProfile("break", "破坏破防", 4.8, 0.65, False, True, 3.2),
    "burst": ClassCombatProfile("burst", "爆发速切", 3.6, 0.30, True, False, 3.8),
    "amplify": ClassCombatProfile("amplify", "增幅挂印", 3.0, 0.15, False, False, 4.0),
    "support": ClassCombatProfile("support", "辅助续航", 2.6, 0.10, False, False, 4.0),
}


def _crop_norm(frame: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, int(round(box[0] * w))))
    y1 = max(0, min(h - 1, int(round(box[1] * h))))
    x2 = max(x1 + 1, min(w, int(round(box[2] * w))))
    y2 = max(y1 + 1, min(h, int(round(box[3] * h))))
    return frame[y1:y2, x1:x2]


# ---------------------------------------------------------------------------
# Low-level hardware-friendly SendInput helpers (for foreground combat)
# ---------------------------------------------------------------------------
def _key_scan_flags(vk: int, key_up_flag: bool = False) -> tuple[int, int]:
    scan = int(USER32.MapVirtualKeyW(vk, 0))
    flags = 0x0008 if scan else 0  # KEYEVENTF_SCANCODE
    if key_up_flag:
        flags |= 0x0002  # KEYEVENTF_KEYUP
    return scan, flags


def key_down(name: str) -> None:
    vk = VK_MAP.get(name.upper())
    if vk:
        scan, flags = _key_scan_flags(vk, key_up_flag=False)
        send_input(_Input(1, _InputUnion(ki=_KeyInput(vk, scan, flags, 0, 0))))


def key_up(name: str) -> None:
    vk = VK_MAP.get(name.upper())
    if vk:
        scan, flags = _key_scan_flags(vk, key_up_flag=True)
        send_input(_Input(1, _InputUnion(ki=_KeyInput(vk, scan, flags, 0, 0))))


def tap_key(name: str, hold: float = 0.045) -> None:
    vk = VK_MAP.get(name.upper())
    if not vk:
        send_key(name)
        return
    scan_d, flags_d = _key_scan_flags(vk, key_up_flag=False)
    scan_u, flags_u = _key_scan_flags(vk, key_up_flag=True)
    send_input(_Input(1, _InputUnion(ki=_KeyInput(vk, scan_d, flags_d, 0, 0))))
    time.sleep(hold)
    send_input(_Input(1, _InputUnion(ki=_KeyInput(vk, scan_u, flags_u, 0, 0))))


def mouse_left_click(hold: float = 0.045) -> None:
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0002, 0, 0))))
    time.sleep(hold)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0004, 0, 0))))


def mouse_right_click(hold: float = 0.055) -> None:
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0008, 0, 0))))
    time.sleep(hold)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0010, 0, 0))))


def mouse_middle_click(hold: float = 0.04) -> None:
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0020, 0, 0))))
    time.sleep(hold)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0040, 0, 0))))


def mouse_move_rel(dx: int, dy: int = 0) -> None:
    if dx == 0 and dy == 0:
        return
    send_input(_Input(0, _InputUnion(mi=_MouseInput(int(dx), int(dy), 0, 0x0001, 0, 0))))


def release_combat_keys() -> None:
    for k in ("W", "A", "S", "D", "SHIFT", "SPACE"):
        key_up(k)
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0004, 0, 0))))
    send_input(_Input(0, _InputUnion(mi=_MouseInput(0, 0, 0, 0x0010, 0, 0))))


# ---------------------------------------------------------------------------
# Visual HUD State Detectors (100% pure OpenCV, ~1.5ms per frame)
# ---------------------------------------------------------------------------
def is_loading_or_transition(frame: np.ndarray | None) -> bool:
    if frame is None:
        return True
    h, w = frame.shape[:2]
    center = frame[int(h * 0.2):int(h * 0.8), int(w * 0.2):int(w * 0.8)]
    mean_v = float(np.mean(center))
    if mean_v < 16.0:
        return True
    # White loading bar at bottom (as seen in t=83s, t=136s)
    bottom_bar = frame[int(h * 0.82):int(h * 0.96), int(w * 0.15):int(w * 0.85)]
    if float(np.mean(bottom_bar)) > 225.0 and float(np.std(bottom_bar)) < 25.0:
        return True
    return False


def detect_boss_hp_bar(frame: np.ndarray) -> dict:
    """Detect top-center Boss coral-red HP bar & underlying amber toughness bar."""
    hp_crop = _crop_norm(frame, BOX_BOSS_HP_BAR)
    hsv = cv2.cvtColor(hp_crop, cv2.COLOR_BGR2HSV)
    # Boss HP bar is saturated coral-red (H <= 14 or >= 166, S >= 105, V >= 145)
    red_mask = (
        ((hsv[:, :, 0] <= 14) | (hsv[:, :, 0] >= 166))
        & (hsv[:, :, 1] >= 105)
        & (hsv[:, :, 2] >= 145)
    )
    red_ratio = float(red_mask.mean())
    # Also verify horizontal span (a real HP bar spans >= 12% of the crop width on a tight row band)
    col_hits = red_mask.any(axis=0)
    span_ratio = float(col_hits.mean())
    present = red_ratio >= 0.025 and span_ratio >= 0.08

    # Stagger/toughness bar right below HP bar (bright gold/amber/white thin bar)
    stagger_crop = _crop_norm(frame, BOX_BOSS_STAGGER_BAR)
    shsv = cv2.cvtColor(stagger_crop, cv2.COLOR_BGR2HSV)
    amber_mask = (
        (shsv[:, :, 0] >= 14)
        & (shsv[:, :, 0] <= 38)
        & (shsv[:, :, 1] >= 75)
        & (shsv[:, :, 2] >= 150)
    )
    stagger_ratio = float(amber_mask.any(axis=0).mean())
    return {
        "present": present,
        "hp_ratio": round(span_ratio if present else 0.0, 3),
        "red_density": round(red_ratio, 4),
        "toughness_up": present and stagger_ratio >= 0.10,
    }


def detect_skill_states(frame: np.ndarray) -> dict:
    """Detect Q (Kibo skill), E (Character skill), and R (Ultimate) readiness from bottom-right HUD."""
    q_crop = _crop_norm(frame, SKILL_Q_BOX)
    e_crop = _crop_norm(frame, SKILL_E_BOX)
    r_crop = _crop_norm(frame, SKILL_R_BOX)

    q_hsv = cv2.cvtColor(q_crop, cv2.COLOR_BGR2HSV)
    e_hsv = cv2.cvtColor(e_crop, cv2.COLOR_BGR2HSV)
    r_hsv = cv2.cvtColor(r_crop, cv2.COLOR_BGR2HSV)

    # R (Ultimate) ready has a super bright white/cyan outer halo ring (V >= 220)
    r_bright = float((r_hsv[:, :, 2] >= 220).mean())
    r_cyan_ring = float(
        ((r_hsv[:, :, 0] >= 80) & (r_hsv[:, :, 0] <= 118) & (r_hsv[:, :, 2] >= 180)).mean()
    )
    r_ready = r_bright >= 0.18 or (r_bright >= 0.11 and r_cyan_ring >= 0.10)

    # Q (Kibo skill) ready has bright white icon + cyan progress ring
    q_white = float(((q_hsv[:, :, 1] <= 55) & (q_hsv[:, :, 2] >= 210)).mean())
    q_cyan = float(
        ((q_hsv[:, :, 0] >= 80) & (q_hsv[:, :, 0] <= 118) & (q_hsv[:, :, 1] >= 80) & (q_hsv[:, :, 2] >= 150)).mean()
    )
    q_ready = q_white >= 0.06 and q_cyan >= 0.05

    # E (Character skill) ready has crisp bright white glyph (darkened when on CD)
    e_white = float(((e_hsv[:, :, 1] <= 60) & (e_hsv[:, :, 2] >= 215)).mean())
    e_ready = e_white >= 0.055

    return {
        "q_ready": q_ready,
        "e_ready": e_ready,
        "r_ready": r_ready,
        "r_bright": round(r_bright, 3),
    }


def detect_party_slots(frame: np.ndarray) -> dict:
    """Detect alive party slots (1..3) and glowing cyan QTE switch-ready slots."""
    alive_slots: list[int] = []
    qte_ready_slots: list[int] = []

    for slot_idx, hp_box, qte_box, _badge_box in PARTY_SLOTS_ROI:
        hp_crop = _crop_norm(frame, hp_box)
        hp_hsv = cv2.cvtColor(hp_crop, cv2.COLOR_BGR2HSV)
        # Alive HP bar is bright white/pale-green bar
        hp_bright = float(((hp_hsv[:, :, 1] <= 75) & (hp_hsv[:, :, 2] >= 185)).mean())
        if hp_bright >= 0.12:
            alive_slots.append(slot_idx)

        qte_crop = _crop_norm(frame, qte_box)
        qte_hsv = cv2.cvtColor(qte_crop, cv2.COLOR_BGR2HSV)
        # Glowing full QTE switch bar (cyan-blue bright glow under HP bar, like Slot 2 in hi_016s)
        cyan_glow = float(
            (
                (qte_hsv[:, :, 0] >= 82)
                & (qte_hsv[:, :, 0] <= 115)
                & (qte_hsv[:, :, 1] >= 110)
                & (qte_hsv[:, :, 2] >= 195)
            ).mean()
        )
        if cyan_glow >= 0.16:
            qte_ready_slots.append(slot_idx)

    if not alive_slots:
        alive_slots = [1]

    return {
        "alive_slots": alive_slots,
        "qte_ready_slots": qte_ready_slots,
    }


# ---------------------------------------------------------------------------
# Class-Based + Zero-Config Universal Combat Loop
# ---------------------------------------------------------------------------
def parse_slot_classes(raw: str | list[str] | None) -> list[str]:
    """Parse 3-slot class configuration like 'onslaught,break,amplify' or default ['auto','auto','auto']."""
    if isinstance(raw, str):
        parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    elif isinstance(raw, list):
        parts = [str(p).strip().lower() for p in raw if str(p).strip()]
    else:
        parts = []
    out = [p if p in VALID_CLASSES else "auto" for p in parts[:3]]
    while len(out) < 3:
        out.append("auto")
    return out


def _choose_next_slot(
    current_slot: int,
    alive_slots: list[int],
    qte_ready_slots: list[int],
    slot_classes: list[str],
    toughness_up: bool,
) -> int:
    candidates = [s for s in alive_slots if s != current_slot]
    if not candidates:
        return current_slot

    # 1. Always prioritize glowing QTE switch-ready off-field teammate
    for s in candidates:
        if s in qte_ready_slots:
            return s

    # 2. If Boss toughness bar is up, prefer a Break (破坏) character
    if toughness_up:
        for s in candidates:
            if CLASS_PROFILES[slot_classes[s - 1]].prefer_when_tough:
                return s
    else:
        # Boss is staggered/broken -> prioritize Main DPS (猛攻) or Burst (爆发)
        for s in candidates:
            if CLASS_PROFILES[slot_classes[s - 1]].prefer_when_staggered:
                return s

    # 3. Clean round-robin across alive slots
    for offset in (1, 2):
        nxt = ((current_slot - 1 + offset) % 3) + 1
        if nxt in candidates:
            return nxt
    return candidates[0]


def run_boss_combat(
    *,
    get_frame: Callable[[], np.ndarray | None],
    stop_event: threading.Event,
    slot_classes: list[str] | None = None,
    report: Callable[[str], None] | None = None,
    max_duration_sec: float = 240.0,
    disengage_grace_sec: float = 6.0,
) -> dict:
    """
    Execute class-aware / zero-config Boss combat until the Boss HP bar disappears
    for `disengage_grace_sec` consecutive seconds (preventing false disengage on boss fly-up).
    """
    classes = parse_slot_classes(slot_classes)
    emit_msg = report or (lambda _m: None)

    started = time.monotonic()
    current_slot = 1
    slot_entered_at = started
    last_dodge_at = started
    last_e_at = 0.0
    last_q_at = 0.0
    last_r_at = 0.0
    last_lock_at = 0.0
    boss_seen_ever = False
    boss_missing_since: float | None = None
    combo_step = 0
    ult_casts = 0
    skill_casts = 0
    kibo_casts = 0

    emit_msg(
        f"进入自动战斗（阵容职业：1:{CLASS_PROFILES[classes[0]].label} / "
        f"2:{CLASS_PROFILES[classes[1]].label} / 3:{CLASS_PROFILES[classes[2]].label}）"
    )

    try:
        # Initial lock-on so attacks track the Boss immediately
        mouse_middle_click()
        last_lock_at = time.monotonic()

        while not stop_event.is_set():
            now = time.monotonic()
            if now - started >= max_duration_sec:
                emit_msg("战斗达到单轮最长保护时间，安全结束本轮")
                return {
                    "victory": False,
                    "reason": "timeout",
                    "duration": round(now - started, 1),
                    "ult_casts": ult_casts,
                    "skill_casts": skill_casts,
                    "kibo_casts": kibo_casts,
                }

            frame = get_frame()
            if frame is None or is_loading_or_transition(frame):
                time.sleep(0.15)
                continue

            boss = detect_boss_hp_bar(frame)
            if boss["present"]:
                boss_seen_ever = True
                boss_missing_since = None
            else:
                if boss_missing_since is None:
                    boss_missing_since = now
                elapsed_missing = now - boss_missing_since
                # While waiting during grace window, step forward slightly once to re-engage if Boss dashed away
                if 2.0 <= elapsed_missing <= 2.4:
                    tap_key("W", hold=0.35)
                    mouse_middle_click()
                if elapsed_missing >= disengage_grace_sec:
                    if boss_seen_ever:
                        emit_msg(f"Boss 血条已清空并确认脱战（耗时 {now - started:.1f}s），自动拾取掉落...")
                        release_combat_keys()
                        for _ in range(3):
                            if stop_event.is_set():
                                break
                            tap_key("F", hold=0.05)
                            time.sleep(0.28)
                        return {
                            "victory": True,
                            "reason": "boss_defeated",
                            "duration": round(now - started, 1),
                            "ult_casts": ult_casts,
                            "skill_casts": skill_casts,
                            "kibo_casts": kibo_casts,
                        }
                    # Never saw Boss HP bar -> wait up to 12s before reporting not engaged
                    if now - started >= 12.0:
                        return {
                            "victory": False,
                            "reason": "boss_not_engaged",
                            "duration": round(now - started, 1),
                            "ult_casts": ult_casts,
                            "skill_casts": skill_casts,
                            "kibo_casts": kibo_casts,
                        }

            skills = detect_skill_states(frame)
            party = detect_party_slots(frame)
            alive_slots = party["alive_slots"]
            qte_ready = party["qte_ready_slots"]
            profile = CLASS_PROFILES[classes[current_slot - 1]]

            # Re-lock camera every ~9s in case Boss dashed behind player
            if now - last_lock_at >= 9.0:
                mouse_middle_click()
                last_lock_at = now

            # Priority 1: Ultimate (R) whenever glowing ring is ready
            if skills["r_ready"] and (now - last_r_at >= 1.8):
                tap_key("R", hold=0.06)
                last_r_at = now
                ult_casts += 1
                time.sleep(0.45)
                continue

            # Priority 2: Kibo Active Skill (Q) whenever ready
            if skills["q_ready"] and (now - last_q_at >= 1.5):
                tap_key("Q", hold=0.06)
                last_q_at = now
                kibo_casts += 1
                time.sleep(0.22)

            # Priority 3: Character Skill (E) whenever ready
            if skills["e_ready"] and (now - last_e_at >= 1.2):
                tap_key("E", hold=0.06)
                last_e_at = now
                skill_casts += 1
                time.sleep(0.25)

            # Priority 4: Defensive dodge / parry cadence
            if now - last_dodge_at >= profile.dodge_interval:
                if combo_step % 2 == 0:
                    tap_key("SHIFT", hold=0.05)
                else:
                    mouse_right_click(hold=0.06)
                last_dodge_at = now
                time.sleep(0.16)

            # Priority 5: Switch teammate on glowing QTE OR when class field-time expires
            on_field_sec = now - slot_entered_at
            effective_field_limit = profile.field_seconds + (2.0 if (profile.prefer_when_staggered and not boss["toughness_up"]) else 0.0)
            wants_qte_switch = len(alive_slots) > 1 and any(s != current_slot for s in qte_ready) and on_field_sec >= 1.8
            wants_rotate = len(alive_slots) > 1 and on_field_sec >= effective_field_limit

            if wants_qte_switch or wants_rotate:
                next_slot = _choose_next_slot(
                    current_slot,
                    alive_slots,
                    qte_ready,
                    classes,
                    boss["toughness_up"],
                )
                if next_slot != current_slot:
                    tap_key(str(next_slot), hold=0.05)
                    current_slot = next_slot
                    slot_entered_at = now
                    time.sleep(0.22)
                    continue

            # Priority 6: Class-weighted Basic / Heavy attack string
            combo_step += 1
            use_heavy = (combo_step % 4 == 0) if profile.heavy_attack_ratio >= 0.45 else (combo_step % 7 == 0)
            if use_heavy:
                mouse_left_click(hold=0.42)
                time.sleep(0.12)
            else:
                for _ in range(3):
                    if stop_event.is_set():
                        break
                    mouse_left_click(hold=0.04)
                    time.sleep(0.11)
    finally:
        release_combat_keys()

    return {
        "victory": False,
        "reason": "stopped",
        "duration": round(time.monotonic() - started, 1),
        "ult_casts": ult_casts,
        "skill_casts": skill_casts,
        "kibo_casts": kibo_casts,
    }
