#!/usr/bin/env python3
"""
APtools 大世界 Boss 全自动讨伐引擎（追踪 → 自动传送 → 3D 寻路接近 → 分职业/通用自动战斗 → 拾取循环）

基于 2560x1440 实机录屏标定（自适应 16:9 任意分辨率）：
  1. 追踪与传送：打开大地图 (M) -> OCR 定位目标 Boss -> 点击「追踪」-> 确认「是否传送至目标附近？」-> 等待加载完成；
  2. 3D 寻路：识别屏幕上的 Boss 追踪距离标（如 108m）动态水平转向 + W 冲刺 + 卡障碍自动跳跃绕行，直至 Boss 血条出现；
  3. 自动战斗：调用 auto_boss_combat（支持 5 大职业分配与零配置通用模式），防飞天误判脱战 + 击杀自动按 F 拾取；
  4. F12 急停随时中断并立即释放全部键鼠按键。
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import traceback
from typing import Callable

import cv2
import numpy as np

_ENGINE_DIR = str(Path(__file__).resolve().parent)
if _ENGINE_DIR not in sys.path:
    sys.path.insert(0, _ENGINE_DIR)

from auto_boss_combat import (
    _crop_norm,
    detect_boss_hp_bar,
    is_loading_or_transition,
    key_down,
    key_up,
    mouse_left_click,
    mouse_move_rel,
    parse_slot_classes,
    release_combat_keys,
    run_boss_combat,
    recognize_team,
    CLASS_PROFILES,
    tap_key,
)
from gacha_ocr_scanner import ContinuousWindowCapture
from kibo_codex_scanner import _bring_window_to_front
from resource_updater import (
    BoxOcrWorker,
    USER32,
    click_client,
    visible_client,
)

# Calibrated normalized UI coordinates (2560x1440 Bandicam recording)
BOX_MAP_SCAN_AREA = (0.06, 0.06, 0.92, 0.90)
BOX_MAP_TRACK_BTN = (0.74, 0.90, 1.00, 1.00)
DEFAULT_MAP_TRACK_POS = (0.855, 0.928)
BOX_TELEPORT_DIALOG = (0.30, 0.35, 0.72, 0.75)
DEFAULT_TELEPORT_CONFIRM_POS = (0.583, 0.669)
BOX_NAV_MARKER_AREA = (0.08, 0.12, 0.92, 0.78)


def _log_path() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home()) / "com.aptools.desktop"
    base.mkdir(parents=True, exist_ok=True)
    return base / "auto_boss.log"


def _write_log(msg: str) -> None:
    try:
        path = _log_path()
        # Keep auto_boss.log bounded (~4 MB) by keeping the most recent half when overflowing.
        if path.is_file() and path.stat().st_size > 4 * 1024 * 1024:
            tail = path.read_bytes()[-(2 * 1024 * 1024):]
            nl = tail.find(b"\n")
            path.write_bytes(tail[nl + 1:] if nl >= 0 else tail)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")
    except OSError:
        pass


MAP_BOSSES = {"星鳐", "柯瑞夏", "阿玛尔蒂亚", "怯影之翼", "森彩灵蝶", "铁鬃霸主"}


def available_map_bosses() -> set[str]:
    names = MAP_BOSSES.copy()
    engine_dir = Path(_ENGINE_DIR)
    try:
        presets = json.loads((engine_dir / "boss_presets/index.json").read_text(encoding="utf-8-sig"))
        if isinstance(presets, dict):
            names.update(presets)
    except (OSError, ValueError):
        pass
    catalog = engine_dir.parent / "public/kibo-assets/kibo-catalog.json"
    try:
        items = json.loads(catalog.read_text(encoding="utf-8-sig"))["items"]
        names.update(item["name"].strip() for item in items
                     if item.get("isBoss") is True and item.get("name"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return names


def parse_boss_queue(raw: str) -> list[tuple[str, int]]:
    """Parse queue string like '1.怯影之翼×2 → 2.柯瑞夏×1' or '怯影之翼x2,柯瑞夏x1' into [(name, rounds), ...]."""
    out: list[tuple[str, int]] = []
    for chunk in re.split(r"(?:→|->|[,，;；])+", raw or ""):
        part = re.sub(r"^\s*\d+\.\s*", "", chunk).strip()
        if not part:
            continue
        m = re.match(r"^(.*?)[x×\*]\s*(\d+)$", part)
        if m:
            name = m.group(1).strip()
            rounds = max(1, min(99, int(m.group(2))))
        else:
            name = part
            rounds = 1
        if name:
            out.append((name, rounds))
    return out


def find_onscreen_distance_marker(
    frame: np.ndarray,
    ocr: BoxOcrWorker,
) -> tuple[float, float, int] | None:
    """
    Locate the Boss tracking distance label (e.g. '108m', '27m') on the open-world HUD.
    Returns (norm_x, norm_y, meters) or None.
    """
    crop = _crop_norm(frame, BOX_NAV_MARKER_AREA)
    res = ocr.recognize(crop, scale=1.25)
    ch, cw = crop.shape[:2]
    span_x = BOX_NAV_MARKER_AREA[2] - BOX_NAV_MARKER_AREA[0]
    span_y = BOX_NAV_MARKER_AREA[3] - BOX_NAV_MARKER_AREA[1]

    candidates: list[tuple[int, float, float]] = []
    for ln in res.get("lines", []):
        txt = re.sub(r"\s+", "", ln.get("text", ""))
        m = re.search(r"(\d{1,4})[mM米]$", txt)
        if not m:
            continue
        dist = int(m.group(1))
        if not (1 <= dist <= 2500):
            continue
        cx = BOX_NAV_MARKER_AREA[0] + ((float(ln.get("x", 0)) + float(ln.get("w", 0)) * 0.5) / max(1, cw)) * span_x
        cy = BOX_NAV_MARKER_AREA[1] + ((float(ln.get("y", 0)) + float(ln.get("h", 0)) * 0.5) / max(1, ch)) * span_y
        # Ignore left quest tracker text area (x < 0.24 and y < 0.45)
        if cx < 0.24 and cy < 0.45:
            continue
        candidates.append((dist, cx, cy))

    if not candidates:
        return None
    # Prefer the marker closest to center horizontally if multiple markers appear
    candidates.sort(key=lambda item: abs(item[1] - 0.50))
    dist, cx, cy = candidates[0]
    return cx, cy, dist


def _find_text_pos_in_box(
    frame: np.ndarray,
    ocr: BoxOcrWorker,
    box: tuple[float, float, float, float],
    keywords: tuple[str, ...],
    scale: float = 1.4,
) -> tuple[float, float] | None:
    crop = _crop_norm(frame, box)
    res = ocr.recognize(crop, scale=scale)
    ch, cw = crop.shape[:2]
    span_x = box[2] - box[0]
    span_y = box[3] - box[1]
    for ln in res.get("lines", []):
        compact = re.sub(r"\s+", "", ln.get("text", ""))
        if any(kw in compact for kw in keywords):
            cx = box[0] + ((float(ln.get("x", 0)) + float(ln.get("w", 0)) * 0.5) / max(1, cw)) * span_x
            cy = box[1] + ((float(ln.get("y", 0)) + float(ln.get("h", 0)) * 0.5) / max(1, ch)) * span_y
            return cx, cy
    return None


def _wait_loading_finish(
    cap: ContinuousWindowCapture,
    stop_event: threading.Event,
    max_wait_sec: float = 16.0,
) -> np.ndarray | None:
    # Give game up to 2.5s to enter loading screen
    enter_deadline = time.monotonic() + 2.5
    while time.monotonic() < enter_deadline and not stop_event.is_set():
        f = cap.wait_frame(timeout=0.5)
        if f is not None and is_loading_or_transition(f):
            break
        time.sleep(0.15)

    # Now wait until loading screen clears and open-world frame settles
    deadline = time.monotonic() + max_wait_sec
    last = None
    while time.monotonic() < deadline and not stop_event.is_set():
        f = cap.wait_frame(timeout=0.8)
        if f is not None:
            last = f
            if not is_loading_or_transition(f):
                time.sleep(0.6)
                f2 = cap.wait_frame(timeout=0.8)
                return f2 if (f2 is not None and not is_loading_or_transition(f2)) else f
        time.sleep(0.2)
    return last


def track_and_teleport_boss(
    *,
    hwnd: int,
    cap: ContinuousWindowCapture,
    ocr: BoxOcrWorker,
    boss_name: str,
    stop_event: threading.Event,
    report: Callable[[str], None],
) -> bool:
    """
    Open big map (M), locate `boss_name` via OCR, click it, click「追踪」,
    confirm「是否传送至目标附近？」, and wait for teleport loading to finish.
    """
    report(f"正在打开大地图定位目标 Boss「{boss_name}」...")
    tap_key("M", hold=0.06)
    time.sleep(1.1)

    map_frame = None
    for _ in range(6):
        if stop_event.is_set():
            return False
        f = cap.wait_frame(timeout=1.0)
        if f is not None and not is_loading_or_transition(f):
            map_frame = f
            break
        time.sleep(0.3)

    if map_frame is None:
        return False

    rect = visible_client(hwnd)
    if not rect:
        return False

    # Shared name fragments can select a different boss.
    clean_boss = re.sub(r"\s+", "", boss_name)
    keywords = (clean_boss,)

    boss_pos = _find_text_pos_in_box(map_frame, ocr, BOX_MAP_SCAN_AREA, keywords, scale=1.35)
    if boss_pos is None:
        # Do not follow an unrelated pre-existing marker.
        _write_log(f"Map OCR did not see '{boss_name}' on current map view")
        tap_key("ESC", hold=0.06)
        time.sleep(0.8)
        report(f"大地图未找到「{boss_name}」，请调整地图视野再试")
        return False

    # Click Boss icon slightly above its text label (icon sits ~0.024 above 'Lv.xx BossName')
    bx, by = boss_pos[0], max(0.08, boss_pos[1] - 0.024)
    _write_log(f"Found boss '{boss_name}' on map at ({bx:.4f}, {by:.4f})")
    click_client(rect, bx * rect[2], by * rect[3])
    time.sleep(0.75)

    track_pos = None
    for _ in range(3):
        if stop_event.is_set():
            return False
        panel_frame = cap.wait_frame(timeout=1.5)
        if panel_frame is None:
            continue
        if not _find_text_pos_in_box(panel_frame, ocr, (0.69, 0, 1, 0.27), (clean_boss,), scale=1.5):
            stop_event.wait(.3)
            continue
        if _find_text_pos_in_box(panel_frame, ocr, BOX_MAP_TRACK_BTN, ("取消追踪","停止追踪"), scale=1.5):
            if stop_event.is_set():
                return False
            report("目标已经在追踪中，保留追踪并关闭地图")
            tap_key("ESC", hold=.06)
            return not stop_event.wait(.75)
        direct = _find_text_pos_in_box(panel_frame, ocr, BOX_MAP_TRACK_BTN, ("传送",), scale=1.5)
        track_pos = direct or _find_text_pos_in_box(panel_frame, ocr, BOX_MAP_TRACK_BTN, ("追踪",), scale=1.5)
        if track_pos:
            break
        stop_event.wait(.3)
    if stop_event.is_set():
        return False
    if not track_pos:
        report("未确认目标面板或追踪按钮，已停止点击")
        tap_key("ESC", hold=.06)
        return False

    report(f"已选中「{boss_name}」，点击「追踪」并触发就近传送...")
    click_client(rect, track_pos[0] * rect[2], track_pos[1] * rect[3])
    time.sleep(0.75)

    if stop_event.is_set():
        return False
    dialog_frame = cap.wait_frame(timeout=1.5)
    if direct and (dialog_frame is None or is_loading_or_transition(dialog_frame)):
        settled = _wait_loading_finish(cap, stop_event, max_wait_sec=18)
        return settled is not None and not is_loading_or_transition(settled)
    if dialog_frame is not None:
        has_tp_dialog = _find_text_pos_in_box(
            dialog_frame,
            ocr,
            BOX_TELEPORT_DIALOG,
            ("是否传送", "目标附近", "传送至"),
            scale=1.4,
        )
        if has_tp_dialog is not None:
            confirm_pos = (
                _find_text_pos_in_box(
                    dialog_frame,
                    ocr,
                    (0.48, 0.56, 0.68, 0.72),
                    ("确认", "确定", "传送"),
                    scale=1.4,
                )
                or DEFAULT_TELEPORT_CONFIRM_POS
            )
            if stop_event.is_set():
                return False
            click_client(rect, confirm_pos[0] * rect[2], confirm_pos[1] * rect[3])
            report("已确认就近传送，等待场景加载完成...")
            settled = _wait_loading_finish(cap, stop_event, max_wait_sec=18.0)
            return settled is not None and not is_loading_or_transition(settled)

    if direct:
        settled = _wait_loading_finish(cap, stop_event, max_wait_sec=18)
        return settled is not None and not is_loading_or_transition(settled)
    # If no teleport dialog popped up (already close to Boss), close map and walk over
    tap_key("ESC", hold=0.06)
    time.sleep(0.7)
    return True


def navigate_to_tracked_boss(
    *,
    cap: ContinuousWindowCapture,
    ocr: BoxOcrWorker,
    stop_event: threading.Event,
    report: Callable[[str], None],
    max_nav_sec: float = 70.0,
) -> bool:
    """
    3D open-world pathfinding toward the tracked Boss marker ('XXm') until Boss HP bar appears.
    Handles horizontal steering, mount speed-up, sprint, camera sweep if behind, and jump-over obstacle recovery.
    """
    started = time.monotonic()
    mounted = False
    moving_forward = False
    last_sprint_at = 0.0
    last_stuck_check_at = started
    prev_center_gray: np.ndarray | None = None
    stuck_streak = 0
    miss_marker_streak = 0

    report("正在朝 Boss 追踪标记自动寻路...")
    try:
        while not stop_event.is_set():
            now = time.monotonic()
            if now - started >= max_nav_sec:
                report("寻路超过 70 秒未进入 Boss 战，停止本段寻路")
                return False

            frame = cap.wait_frame(timeout=1.0)
            if frame is None or is_loading_or_transition(frame):
                time.sleep(0.15)
                continue

            if detect_boss_hp_bar(frame)["present"]:
                if moving_forward:
                    key_up("W")
                    moving_forward = False
                if mounted:
                    tap_key("T", hold=0.05)
                    mounted = False
                report("已抵达 Boss 区域并触发 Boss 血条！")
                return True

            marker = find_onscreen_distance_marker(frame, ocr)
            if marker is not None:
                miss_marker_streak = 0
                mx, _my, dist_m = marker
                err_x = mx - 0.50

                # Mount Kibo for faster travel when > 45m away
                if dist_m >= 45 and not mounted and (now - started) >= 1.0:
                    tap_key("T", hold=0.06)
                    mounted = True
                    time.sleep(0.35)

                # Proportional horizontal camera turn to center the Boss marker
                if abs(err_x) > 0.032:
                    dx = int(max(-320, min(320, err_x * 480)))
                    mouse_move_rel(dx, 0)

                if not moving_forward:
                    key_down("W")
                    moving_forward = True

                # Periodic sprint while approaching
                if dist_m > 22 and (now - last_sprint_at >= 2.4):
                    tap_key("SHIFT", hold=0.05)
                    last_sprint_at = now

                # Close range aggro trigger
                if dist_m <= 16:
                    if mounted:
                        tap_key("T", hold=0.05)
                        mounted = False
                        time.sleep(0.25)
                    mouse_left_click(hold=0.05)

                # Obstacle / stuck recovery check every 1.8s
                if now - last_stuck_check_at >= 1.8:
                    last_stuck_check_at = now
                    h, w = frame.shape[:2]
                    center_gray = cv2.cvtColor(
                        cv2.resize(frame[int(h * 0.25):int(h * 0.75), int(w * 0.25):int(w * 0.75)], (96, 54)),
                        cv2.COLOR_BGR2GRAY,
                    )
                    if prev_center_gray is not None:
                        motion = float(np.mean(cv2.absdiff(prev_center_gray, center_gray)))
                        if motion < 2.2:
                            stuck_streak += 1
                            tap_key("SPACE", hold=0.08)
                            strafe_key = "D" if (stuck_streak % 2 == 1) else "A"
                            tap_key(strafe_key, hold=0.32)
                        else:
                            stuck_streak = 0
                    prev_center_gray = center_gray
            else:
                miss_marker_streak += 1
                if moving_forward:
                    key_up("W")
                    moving_forward = False
                if miss_marker_streak == 3:
                    report("正在重新查找目标距离标记")
                if miss_marker_streak in (3, 6, 9):
                    mouse_move_rel(110 if miss_marker_streak != 6 else -220, 0)
                if miss_marker_streak >= 14:
                    report("未能确认追踪标记，已停止移动")
                    return False

            time.sleep(0.14)
    finally:
        release_combat_keys()
        if mounted:
            tap_key("T", hold=0.05)

    return False


def run_boss_queue(
    *,
    hwnd: int,
    boss_queue_raw: str,
    slot_classes_raw: str,
    stop_event: threading.Event,
    pause_event: threading.Event | None = None,
    emit_state: Callable[..., None],
    start_step: int = 0,
    auto_loot: bool = True,
    auto_dodge_flash: bool = True,
    scan_on_engage: bool = True,
    continuous_loop: bool = False,
    account: str = "default",
    checkpoint_detail: str | dict | None = None,
    expected_signature: str | None = None,
    diag_dir: Path | None = None,
) -> None:
    """Production entry: default to ROUND-005 shared control; env switch is debug-only rollback."""
    if os.getenv("APTOOLS_LEGACY_ROUND005") == "1":
        return _run_boss_queue_legacy(hwnd=hwnd, boss_queue_raw=boss_queue_raw,
                                      slot_classes_raw=slot_classes_raw, stop_event=stop_event,
                                      emit_state=emit_state)
    queue = parse_boss_queue(boss_queue_raw)
    available = available_map_bosses()
    try:
        from automation.core.boss_engagement import canonical_name
        available = available | {canonical_name(name) for name in available}
        queue = [(canonical_name(name), rounds) for name, rounds in queue]
    except Exception:
        pass
    total_rounds = sum(int(rounds) for _name, rounds in queue)
    if not queue or any(name not in available for name, _ in queue):
        emit_state("ERROR", 0, total_rounds, "请从地图首领列表中重新选择目标", False)
        return
    if not hwnd or not USER32.IsWindow(hwnd):
        emit_state("SUSPENDED_CHECKPOINT", 0, total_rounds, "未绑定游戏窗口，请先绑定《蓝色星原》窗口。", True)
        return
    if not _bring_window_to_front(hwnd):
        emit_state("SUSPENDED_CHECKPOINT", 0, total_rounds,
                   "无法将游戏窗口切至前台，请确认 APtools 已以管理员身份运行。", True)
        return
    _write_log(f"=== Start ROUND-005 Boss Queue: {queue} | startStep={start_step} | classes={slot_classes_raw} | hwnd={hwnd} | account={account} ===")
    ocr = BoxOcrWorker()
    try:
        from game_view import GameLayout
        with ContinuousWindowCapture(hwnd, game_layout=GameLayout()) as cap:
            try:
                from automation.core.boss_runtime import run_boss_queue_round005
            except Exception:
                import sys as _sys
                _engine = str(Path(__file__).resolve().parent)
                if _engine not in _sys.path:
                    _sys.path.insert(0, _engine)
                from automation.core.boss_runtime import run_boss_queue_round005
            def logged_state(state, step, total, message, *args, **kwargs):
                if state in ("DONE", "ERROR", "SUSPENDED_CHECKPOINT") or any(
                    word in message
                    for word in (
                        "开始执行", "传送", "跳过", "排到队尾", "补试", "失败", "异常",
                        "战前核对", "结案核对", "战斗结果", "已确认击杀", "补打",
                        "倒地", "复活", "复苏", "阵亡", "闪反统计", "未确认", "未发现",
                        "归位", "接战位置", "走回首领", "战后偏移", "偏离", "受阻", "超时", "队列全部完成",
                    )
                ):
                    _write_log(f"[{state} {step}/{total}] {message}")
                emit_state(state, step, total, message, *args, **kwargs)

            first_cycle = True
            cycle = 0
            while True:
                summary = run_boss_queue_round005(
                    diag_dir=diag_dir,
                    hwnd=hwnd, queue=queue, slot_classes_raw=slot_classes_raw,
                    stop_event=stop_event, pause_event=pause_event,
                    emit_state=logged_state, cap=cap,
                    ocr_worker=ocr, start_step=start_step if first_cycle else 0,
                    scan_on_engage=scan_on_engage, auto_dodge_flash=auto_dodge_flash,
                    auto_loot=auto_loot, continuous_loop=continuous_loop, account=account,
                    checkpoint_detail=checkpoint_detail if first_cycle else None,
                    expected_signature=expected_signature if first_cycle else None,
                )
                summary["cycle"] = cycle
                _write_log(f"ROUND-005 boss queue summary: {summary}")
                if not continuous_loop or not summary.get("victory") or stop_event.is_set():
                    break
                first_cycle = False
                cycle += 1
                _write_log("ROUND-005 continuous loop: starting next queue cycle")
    except Exception as exc:
        _write_log("EXCEPTION:\n" + traceback.format_exc())
        emit_state("SUSPENDED_CHECKPOINT", 0, total_rounds, f"自动打 Boss 异常：{exc}", True)
    finally:
        try:
            ocr.close()
        except Exception:
            pass


def _run_boss_queue_legacy(
    *,
    hwnd: int,
    boss_queue_raw: str,
    slot_classes_raw: str,
    stop_event: threading.Event,
    emit_state: Callable[[str, int, int, str, bool], None],
) -> None:
    """Legacy direct-input path kept only behind APTOOLS_LEGACY_ROUND005 for offline comparison."""
    total_steps = 5
    queue = parse_boss_queue(boss_queue_raw)
    available = available_map_bosses()
    if not queue or any(name not in available for name, _ in queue):
        emit_state("ERROR", 0, total_steps, "请从地图首领列表中重新选择目标", False)
        return
    slot_classes = parse_slot_classes(slot_classes_raw)

    send_state = emit_state
    def emit_state(state, step, total, msg, checkpoint):
        _write_log(f"[{state} {step}] {msg}")
        send_state(state, step, total, msg, checkpoint)

    _write_log(f"=== Start Auto Boss Queue: {queue} | classes={slot_classes} | hwnd={hwnd} ===")
    emit_state("PREFLIGHT", 0, total_steps, f"正在聚焦游戏窗口并载入 Boss 队列（{len(queue)} 个目标）...", False)

    if not hwnd or not USER32.IsWindow(hwnd):
        emit_state("SUSPENDED_CHECKPOINT", 0, total_steps, "未绑定游戏窗口，请先绑定《蓝色星原》窗口。", True)
        return

    if not _bring_window_to_front(hwnd):
        emit_state(
            "SUSPENDED_CHECKPOINT",
            0,
            total_steps,
            "无法将游戏窗口切至前台，请确认 APtools 已以管理员身份运行。",
            True,
        )
        return

    ocr = BoxOcrWorker()
    completed_rounds = 0
    total_rounds = sum(r for _, r in queue)

    try:
        with ContinuousWindowCapture(hwnd) as cap:
            if "auto" in slot_classes:
                names = {}
                for _ in range(3):
                    if stop_event.is_set():
                        return
                    frame = cap.wait_frame(timeout=1.0)
                    if frame is not None and not is_loading_or_transition(frame):
                        names.update(recognize_team(frame))
                    if len(names) == 3:
                        break
                    stop_event.wait(0.2)
                team = []
                for idx, role in enumerate(slot_classes, 1):
                    name, detected = names.get(idx, ("未识别", "auto"))
                    if role == "auto":
                        slot_classes[idx-1] = detected
                    team.append(f"{idx}号 {name} · {CLASS_PROFILES[slot_classes[idx-1]].label}")
                summary = " / ".join(team)
                emit_state("RUNNING", 1, total_steps, summary, False)
                _write_log(summary)
            for boss_idx, (boss_name, rounds) in enumerate(queue, start=1):
                for r_idx in range(1, rounds + 1):
                    if stop_event.is_set():
                        emit_state(
                            "SUSPENDED_CHECKPOINT",
                            2,
                            total_steps,
                            f"已手动暂停（已完成 {completed_rounds}/{total_rounds} 轮）",
                            True,
                        )
                        return

                    prefix = f"[{boss_idx}/{len(queue)} {boss_name} 第{r_idx}/{rounds}轮]"
                    from boss_preset import load_preset, follow_preset, challenge_route
                    preset = load_preset(boss_name) or challenge_route(boss_name)
                    if preset is not None:
                        reached = follow_preset(preset, hwnd, cap, stop_event,
                            lambda msg: emit_state("RUNNING", 2, total_steps, f"{prefix} {msg}", False),
                            lambda image: detect_boss_hp_bar(image)["present"])
                        if stop_event.is_set():
                            break
                        if not reached:
                            emit_state("SUSPENDED_CHECKPOINT", 2, total_steps,
                                       f"{prefix} 未确认到达或接战，已暂停", True)
                            return
                    else:
                        emit_state("RUNNING", 1, total_steps, f"{prefix} 正在定位并追踪传送...", False)

                        ok_tp = track_and_teleport_boss(
                            hwnd=hwnd,
                            cap=cap,
                            ocr=ocr,
                            boss_name=boss_name,
                            stop_event=stop_event,
                            report=lambda m, p=prefix: emit_state("RUNNING", 1, total_steps, f"{p} {m}", False),
                        )
                        if stop_event.is_set():
                            break
                        if not ok_tp:
                            emit_state(
                                "SUSPENDED_CHECKPOINT",
                                1,
                                total_steps,
                                f"{prefix} 未能完成追踪传送，已保留断点",
                                True,
                            )
                            return

                        emit_state("RUNNING", 2, total_steps, f"{prefix} 正在自动寻路接近 Boss...", False)
                        ok_nav = navigate_to_tracked_boss(
                            cap=cap,
                            ocr=ocr,
                            stop_event=stop_event,
                            report=lambda m, p=prefix: emit_state("RUNNING", 2, total_steps, f"{p} {m}", False),
                        )
                        if stop_event.is_set():
                            break
                        if not ok_nav:
                            emit_state("SUSPENDED_CHECKPOINT", 2, total_steps,
                                       f"{prefix} 未能确认追踪或接战，已暂停", True)
                            return

                    emit_state("RUNNING", 3, total_steps, f"{prefix} 已接战，执行分职业自动战斗...", False)
                    res = run_boss_combat(
                        get_frame=lambda: cap.wait_frame(timeout=0.5),
                        stop_event=stop_event,
                        slot_classes=slot_classes,
                        report=lambda m, p=prefix: emit_state("RUNNING", 3, total_steps, f"{p} {m}", False),
                    )
                    _write_log(f"{prefix} combat result: {res}")
                    if res.get("victory"):
                        completed_rounds += 1
                        emit_state(
                            "RUNNING",
                            4,
                            total_steps,
                            f"{prefix} 讨伐完成（耗时 {res['duration']}s，大招 {res['ult_casts']} / 战技 {res['skill_casts']} / 奇波 {res['kibo_casts']}）",
                            False,
                        )
                        time.sleep(1.2)
                    elif res.get("reason") == "switch_unconfirmed":
                        emit_state("SUSPENDED_CHECKPOINT", 3, total_steps, f"{prefix} 无法确认切人，已暂停", True)
                        return
                    elif stop_event.is_set():
                        break
                    else:
                        emit_state(
                            "L1_RETRY",
                            3,
                            total_steps,
                            f"{prefix} 本轮未确认击杀（{res.get('reason')}），继续下一轮",
                            False,
                        )

            if stop_event.is_set():
                emit_state(
                    "SUSPENDED_CHECKPOINT",
                    2,
                    total_steps,
                    f"已手动暂停（已完成 {completed_rounds}/{total_rounds} 轮）",
                    True,
                )
            else:
                emit_state(
                    "DONE",
                    total_steps,
                    total_steps,
                    f"自动刷地图Boss 队列全部完成（共击杀 {completed_rounds}/{total_rounds} 轮）",
                    False,
                )
    except Exception as exc:
        _write_log("EXCEPTION:\n" + traceback.format_exc())
        emit_state("SUSPENDED_CHECKPOINT", 2, total_steps, f"自动打 Boss 异常：{exc}", True)
    finally:
        try:
            release_combat_keys()
        except Exception:
            pass
        ocr.close()
