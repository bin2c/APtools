"""Generic closed-loop 2D ground positioning controller for interactive world targets.

Used by both egg collection and daily random chest collection to converge accurately
onto a target coordinate after landing:
- 8-direction camera-relative WASD proportional stepping
- Online displacement-vector yaw-bias self-calibration when camera heading drifts
- Generic forward-jump obstacle clearance when stalled against terrain lips/curbs
- Short local lateral probe once centered on target coordinates
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from .contracts import wrap_deg

SECTORS_8: tuple[tuple[str, ...], ...] = (
    ("W",),
    ("W", "D"),
    ("D",),
    ("S", "D"),
    ("S",),
    ("S", "A"),
    ("A",),
    ("W", "A"),
)


@dataclass
class ApproachOutcome:
    found: bool
    pos: tuple[float, float] | None = None
    prompt_text: str | None = None
    other_prompt: bool = False
    steps_taken: int = 0
    yaw_corrected: bool = False
    jumped: bool = False


def sector_index(bearing_deg: float, camera_deg: float) -> int:
    """Quantize relative target bearing into 8 camera-relative WASD sectors."""
    return int(round((bearing_deg - camera_deg) / 45.0)) % 8


def sector_keys(bearing_deg: float, camera_deg: float, bias: int = 0) -> tuple[str, ...]:
    """Return WASD chord for a bearing, camera yaw, and optional integer sector bias."""
    return SECTORS_8[(sector_index(bearing_deg, camera_deg) + bias) % 8]


def proportional_pulse(
    distance_m: float,
    *,
    stop_tol_m: float = 0.25,
    walk_speed_mps: float = 6.2,
    min_sec: float = 0.06,
    max_sec: float = 0.22,
) -> float:
    """Compute bounded proportional hold time from remaining distance to target."""
    if distance_m <= stop_tol_m:
        return min_sec
    return max(min_sec, min(max_sec, (distance_m - stop_tol_m) / max(1.0, walk_speed_mps)))


def _is_safe_on_foot(task: Any, image: Any) -> bool:
    snap = task.mount.vision.detect(image)
    if snap.state == "unknown" and hasattr(task.mount, "_apply_walk_fallback"):
        snap = task.mount._apply_walk_fallback(snap) or snap
    return snap.state == "walk" and not snap.combat_screen and not snap.boss_hp


def _confirm_target_prompt(
    task: Any,
    after: float,
    match_fn: Callable[[str | None], bool],
    *,
    checks: int = 2,
) -> tuple[bool, tuple[float, float] | None, str | None, bool]:
    """Confirm target interaction prompt on consecutive fresh frames."""
    hits = 0
    last_pos: tuple[float, float] | None = None
    last_label: str | None = None
    saw_other = False
    t_after = after
    for _ in range(max(2, checks)):
        frame, pos, _ = task.pose(t_after, steering=False)
        last_pos = pos
        if not _is_safe_on_foot(task, frame.image):
            raise RuntimeError("落地微调期间脱离安全步行状态")
        label = task.prompt(frame.image)
        if label:
            last_label = label
            if match_fn(label):
                hits += 1
                if hits >= 2:
                    return True, pos, label, False
                t_after = task.clock() + 0.08
                continue
            saw_other = True
        break
    return False, last_pos, last_label, saw_other


def steer_to_interact(
    task: Any,
    target_xz: tuple[float, float],
    match_fn: Callable[[str | None], bool],
    *,
    label_id: str = "",
    after: float | None = None,
    max_radius_m: float = 12.0,
    stop_tol_m: float = 0.35,
    max_steps: int = 7,
    max_jumps: int = 2,
) -> ApproachOutcome:
    """Closed-loop GPS proportional walk-in toward `target_xz` until prompt matches or centered.

    Stops immediately on a confirmed target prompt or an unrelated interaction prompt.
    """
    t_after = after if after is not None else task.clock() + 0.30
    ok, pos, text, other = _confirm_target_prompt(task, t_after, match_fn, checks=2)
    if ok:
        return ApproachOutcome(True, pos, text, False, steps_taken=0)
    if other:
        return ApproachOutcome(False, pos, text, True, steps_taken=0)

    yaw_bias = 0
    yaw_corrected = False
    reverse_sector: int | None = None
    stall_count = 0
    jumps_used = 0
    steps = 0

    for _ in range(max_steps):
        frame, cur_pos, cam = task.pose(task.clock(), steering=True)
        if not _is_safe_on_foot(task, frame.image):
            raise RuntimeError("落地微调期间脱离安全步行状态")
        dist = math.dist(cur_pos, target_xz)
        if dist > max_radius_m:
            return ApproachOutcome(False, cur_pos, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=jumps_used > 0)
        if dist <= stop_tol_m and reverse_sector is None:
            break
        if cam is None:
            return ApproachOutcome(False, cur_pos, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=jumps_used > 0)

        want_bearing = task.tf.bearing_deg(cur_pos, target_xz)
        if reverse_sector is not None:
            cmd_sector = reverse_sector
            reverse_sector = None
            hold_s = 0.09
            check_drift = False
        else:
            cmd_sector = (sector_index(want_bearing, cam) + yaw_bias) % 8
            learned_spd = float(getattr(task, "_learned_walk_speed", 6.2) or 6.2)
            hold_s = proportional_pulse(
                dist,
                stop_tol_m=stop_tol_m * 0.6,
                walk_speed_mps=learned_spd,
                max_sec=0.34 if dist > 3.5 else 0.18,
            )
            check_drift = True

        keys = SECTORS_8[cmd_sector]
        task.log(
            "info",
            f"目标 {label_id} 闭环微调（第 {steps + 1} 步 {'+'.join(keys)} {hold_s:.2f}s · 距点位 {dist:.2f}m）",
            ev="ground_approach_step",
        )
        task.pulse(list(keys), hold_s)
        steps += 1
        if task.stop.wait(0.12):
            raise InterruptedError()

        ok, next_pos, text, other = _confirm_target_prompt(task, task.clock(), match_fn, checks=2)
        if ok:
            return ApproachOutcome(True, next_pos, text, False, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=jumps_used > 0)
        if other:
            return ApproachOutcome(False, next_pos, text, True, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=jumps_used > 0)
        if next_pos is None:
            break

        moved = math.dist(cur_pos, next_pos)
        new_dist = math.dist(next_pos, target_xz)

        # Online ground walk-speed refinement so proportional step sizes get sharper every step
        if moved >= 0.22 and hold_s >= 0.05 and new_dist < dist:
            obs_spd = max(2.5, min(12.0, moved / hold_s))
            prev_spd = float(getattr(task, "_learned_walk_speed", 6.2) or 6.2)
            try:
                setattr(task, "_learned_walk_speed", round(prev_spd * 0.65 + obs_spd * 0.35, 2))
            except Exception:
                pass

        # Online yaw-bias self-calibration when observed motion diverges from commanded direction
        if check_drift and not yaw_corrected and moved >= 0.18:
            obs_bearing = task.tf.bearing_deg(cur_pos, next_pos)
            ang_err = abs(wrap_deg(obs_bearing - want_bearing))
            if new_dist > dist + 0.25 or (moved >= 0.35 and ang_err >= 60.0):
                obs_sector = sector_index(obs_bearing, cam)
                yaw_bias = (cmd_sector - obs_sector) % 8
                reverse_sector = (cmd_sector + 4) % 8
                yaw_corrected = True
                stall_count = 0
                task.log(
                    "info",
                    f"目标 {label_id} 检测到移动偏角（{dist:.2f}m→{new_dist:.2f}m），自动回退一步并修正朝向偏置",
                    ev="ground_approach_yaw_fix",
                )
                continue

        # Generic obstacle clearance jump when stalled near the target lip/curb
        stall_count = stall_count + 1 if (dist - new_dist) < 0.12 else 0
        if 0.40 <= new_dist <= 3.0 and (stall_count >= 2 or moved < 0.10) and jumps_used < max_jumps:
            jumps_used += 1
            stall_count = 0
            hop_keys = SECTORS_8[(sector_index(task.tf.bearing_deg(next_pos, target_xz), cam) + yaw_bias) % 8]
            task.log(
                "info",
                f"目标 {label_id} 疑似被地形台阶阻挡（距点位 {new_dist:.2f}m），执行短跳越障 {'+'.join(hop_keys)}+SPACE",
                ev="ground_approach_hop",
            )
            task.pulse([*hop_keys, "SPACE"], 0.14)
            task.pulse(list(hop_keys), 0.12)
            if task.stop.wait(0.35):
                raise InterruptedError()
            ok, hop_pos, text, other = _confirm_target_prompt(task, task.clock(), match_fn, checks=2)
            if ok:
                return ApproachOutcome(True, hop_pos, text, False, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=True)
            if other:
                return ApproachOutcome(False, hop_pos, text, True, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=True)
            continue

        if moved < 0.08:
            break

    # Symmetric micro-probe when already centered on target without triggering prompt
    frame_end, pos_end, _ = task.pose(task.clock(), steering=False)
    if _is_safe_on_foot(task, frame_end.image) and math.dist(pos_end, target_xz) <= 1.2:
        for probe_key, probe_s in (("A", 0.08), ("D", 0.14)):
            task.pulse([probe_key], probe_s)
            if task.stop.wait(0.10):
                raise InterruptedError()
            ok, p_pos, text, other = _confirm_target_prompt(task, task.clock(), match_fn, checks=2)
            if ok:
                return ApproachOutcome(True, p_pos, text, False, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=jumps_used > 0)
            if other:
                return ApproachOutcome(False, p_pos, text, True, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=jumps_used > 0)
            if p_pos is not None and math.dist(p_pos, pos_end) < 0.04:
                break

    return ApproachOutcome(False, pos_end, steps_taken=steps, yaw_corrected=yaw_corrected, jumped=jumps_used > 0)
