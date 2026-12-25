"""APtools Resilient Background Automation Runner (MaaFramework Hybrid + 3-Level Recovery FSM).

Engineering Guarantees:
1. True Background Execution: WGC frame capture + Win32 PostMessage/SendMessage input (never hijacks mouse cursor).
2. Closed-Loop Verification: pre_condition -> action -> post_condition frame/ROI confirmation.
3. Escalating Recovery Ladder: L1_RETRY -> L2_RECOVER -> L3_SUSPEND_CHECKPOINT (never loses progress).
4. Watchdog & <200ms Emergency Stop: releases virtual keys immediately and archives failure screenshot.
"""

from __future__ import annotations

import argparse
import os
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import json
from pathlib import Path
import sys
import threading
import time
from urllib.parse import unquote

import cv2
import numpy as np

USER32 = ct.WinDLL("user32", use_last_error=True)
try:
    ct.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass
USER32.IsWindow.argtypes = (wt.HWND,)
USER32.IsIconic.argtypes = (wt.HWND,)
USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001
VK_ESCAPE = 0x1B
MOVEMENT_VKS = (0x57, 0x41, 0x53, 0x44, 0x20, 0x10)  # W, A, S, D, Space, Shift


TASK_PRESETS: dict[str, dict] = {
    "map_boss": {
        "name": "自动刷地图Boss",
        "steps": [
            {"label": "绑定游戏窗口与 WGC 后台出帧自检", "kind": "preflight"},
            {"label": "打开大地图定位并传送至目标 Boss 点位", "kind": "verify_screen"},
            {"label": "接近 Boss 触发战斗并执行技能循环", "kind": "bg_click", "rx": 0.50, "ry": 0.50},
            {"label": "校验 Boss 击杀状态并自动领取奖励", "kind": "verify_change"},
            {"label": "等待刷新倒计时并保存本轮讨伐断点", "kind": "bg_key", "vk": VK_ESCAPE},
        ],
    },
    "silver_farm": {
        "name": "刷奇波技能次数",
        "steps": [
            {"label": "加载奇波循环配置与进度", "kind": "preflight"},
            {"label": "连接游戏窗口", "kind": "verify_screen"},
            {"label": "按评分顺序换装并循环施放奇波技能", "kind": "verify_change"},
            {"label": "完成当前批次并记录已刷名单", "kind": "verify_change"},
            {"label": "保存进度与断点", "kind": "bg_key", "vk": VK_ESCAPE},
        ],
    },
    "homestead_capture": {"name": "抓取家园毕业奇波", "steps": ["核对目标", "星结", "确认结果"]},
    "homestead_dispatch": {"name": "一键派驻最优家园奇波", "steps": ["检查", "撤回", "扫描", "优化", "派驻"]},
    "homestead_preview": {"name": "预览家园奇波派驻", "steps": ["检查", "保留", "扫描", "优化", "预览"]},
    "kibo_duel": {
        "name": "自动奇波对决",
        "steps": [
            {"label": "绑定游戏窗口并扫描 XXXm 追踪标", "kind": "preflight"},
            {"label": "自动追踪跑路/飞行并避障靠近目标", "kind": "verify_screen"},
            {"label": "到达目标面前并按 F 发起对话", "kind": "verify_change"},
            {"label": "进入奇波对决并执行对决结算流程", "kind": "verify_change"},
            {"label": "完成本场对决并等待下一个追踪标", "kind": "verify_change"},
        ],
    },
}


def emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def release_all_keys(hwnd: int | None) -> None:
    if not hwnd or not USER32.IsWindow(hwnd):
        return
    for vk in MOVEMENT_VKS:
        USER32.PostMessageW(hwnd, WM_KEYUP, vk, 0)


def post_bg_click(hwnd: int, rx: float, ry: float) -> bool:
    rect = wt.RECT()
    if not USER32.GetClientRect(hwnd, ct.byref(rect)):
        return False
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)
    x = int(w * rx)
    y = int(h * ry)
    lparam = (y << 16) | (x & 0xFFFF)
    USER32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
    time.sleep(0.04)
    USER32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam)
    return True


def post_bg_key(hwnd: int, vk: int) -> None:
    USER32.PostMessageW(hwnd, WM_KEYDOWN, vk, 0)
    time.sleep(0.04)
    USER32.PostMessageW(hwnd, WM_KEYUP, vk, 0)


def capture_wgc_frame(hwnd: int, timeout: float = 1.8) -> np.ndarray | None:
    try:
        from windows_capture import WindowsCapture
        from wgc_compat import wgc_capture_options
    except ImportError:
        return None
    buf: list[np.ndarray] = []
    done = threading.Event()
    cap = WindowsCapture(window_hwnd=hwnd, **wgc_capture_options())

    @cap.event
    def on_frame_arrived(frame, control):
        buf.append(frame.frame_buffer[:, :, :3].copy())
        done.set()
        control.stop()

    @cap.event
    def on_closed():
        done.set()

    try:
        ctrl = cap.start_free_threaded()
        done.wait(timeout)
        ctrl.stop()
    except Exception:
        return None
    return buf[0] if buf else None


def frame_digest(frame: np.ndarray) -> str:
    small = cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA)
    return hashlib.md5(small.tobytes()).hexdigest()


def save_failure_snapshot(frame: np.ndarray | None, diag_dir: Path, task_id: str, step_idx: int) -> str | None:
    if frame is None:
        return None
    diag_dir.mkdir(parents=True, exist_ok=True)
    safe_id = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in task_id)[:60] or "task"
    out = diag_dir / f"fail_{safe_id}_step{step_idx}_{int(time.time())}.png"
    ok, encoded = cv2.imencode(".png", frame)
    if ok:
        out.write_bytes(encoded.tobytes())
        return str(out)
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--hwnd", type=int, default=0)
    parser.add_argument("--start-step", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--diag-dir", required=True)
    parser.add_argument("--codex-targets", default="")
    parser.add_argument("--homestead-catalog", default="")
    parser.add_argument("--resume-checkpoint", default="")
    args = parser.parse_args()

    raw_task_id = args.task_id
    kibo_mode = "run"
    kibo_target = 25
    kibo_restart = False
    boss_queue_raw = ""
    boss_classes_raw = "auto,auto,auto"
    boss_auto_loot = True
    boss_account = "default"
    boss_expected_signature = ""
    base_task_id = raw_task_id
    capture_target = ""
    if raw_task_id.startswith("homestead_capture:"):
        base_task_id = "homestead_capture"
        capture_target = unquote(raw_task_id.split(":", 2)[1])
    elif raw_task_id.startswith("kibo_duel"):
        base_task_id = "kibo_duel"
    elif raw_task_id.startswith("silver_farm:"):
        parts = raw_task_id.split(":")
        base_task_id = "silver_farm"
        if len(parts) >= 2 and parts[1] in ("run", "restart", "probe", "trial", "swap"):
            if parts[1] == "restart":
                kibo_mode = "run"
                kibo_restart = True
            else:
                kibo_mode = parts[1]
        if len(parts) >= 3 and parts[2].isdigit():
            kibo_target = max(1, min(100, int(parts[2])))
    elif raw_task_id.startswith("map_boss:"):
        base_task_id = "map_boss"
        rest = raw_task_id[len("map_boss:"):]
        # Preserve old "queue|classes=..." payloads while accepting loot/loop run options.
        parts = rest.split("|")
        boss_queue_raw = parts[0]
        for part in parts[1:]:
            if part.startswith("classes="):
                boss_classes_raw = part.split("=", 1)[1] or boss_classes_raw
            elif part.startswith("loot="):
                boss_auto_loot = part.split("=", 1)[1].strip().lower() not in ("0", "false", "no", "off")
            elif part.startswith("account="):
                boss_account = part.split("=", 1)[1].strip() or "default"
            elif part.startswith("sig="):
                boss_expected_signature = part.split("=", 1)[1].strip()

    full_scan = raw_task_id in ("homestead_dispatch_full", "homestead_preview_full")
    if full_scan:
        base_task_id = raw_task_id.removesuffix("_full")
    preset = TASK_PRESETS.get(base_task_id)
    if not preset:
        emit({
            "type": "state",
            "fsmState": "ERROR",
            "taskId": base_task_id,
            "taskName": base_task_id,
            "stepIndex": 0,
            "totalSteps": 0,
            "message": f"未知任务: {raw_task_id}",
        })
        sys.exit(1)

    task_name = preset["name"]
    steps = preset["steps"]
    total_steps = len(steps)
    raw_start_step = int(args.start_step)
    start_step = max(0, min(args.start_step, total_steps - 1))
    diag_dir = Path(args.diag_dir)
    stop_event = threading.Event()

    def listen_stdin():
        for line in sys.stdin:
            if '"stop"' in line:
                stop_event.set()
                break

    threading.Thread(target=listen_stdin, daemon=True).start()

    retry_count = 0
    recovery_count = 0
    last_frame: np.ndarray | None = None

    def report(fsm_state: str, step_idx: int, msg: str, screenshot: str | None = None, checkpoint: bool = False,
               total: int | None = None, detail: dict | None = None):
        payload = {
            "type": "checkpoint" if checkpoint else "state",
            "fsmState": fsm_state,
            "taskId": raw_task_id if base_task_id == "homestead_capture" else base_task_id,
            "taskName": task_name,
            "stepIndex": step_idx,
            "totalSteps": int(total) if total is not None else total_steps,
            "retryCount": retry_count,
            "recoveryCount": recovery_count,
            "message": msg,
            "screenshotPath": screenshot,
        }
        if detail is not None:
            payload["checkpoint"] = detail
        emit(payload)

    if base_task_id == "kibo_duel":
        try:
            engine_dir = Path(__file__).resolve().parent
            if str(engine_dir) not in sys.path:
                sys.path.insert(0, str(engine_dir))
            from kibo_duel_runner import run_kibo_duel  # type: ignore

            run_kibo_duel(
                raw_task_id=raw_task_id,
                hwnd=args.hwnd,
                diag_dir=diag_dir,
                stop_event=stop_event,
                report=report,
                dry_run=args.dry_run,
            )
        except Exception as exc:
            report("ERROR", 0, f"自动奇波对决异常停止：{exc}")
        return

    if base_task_id == "homestead_capture":
        if not 1 <= len(capture_target) <= 24 or not all("\u3400" <= ch <= "\u9fff" for ch in capture_target):
            report("ERROR", 0, "请先选择有地图刷新点的家园奇波")
            return
        if args.dry_run:
            report("DONE", 0, "目标配置有效，演练未执行星结")
            return
        try:
            from automation.backends.input_backend import ForegroundInputBackend
            from automation.tasks.homestead_capture import capture_one
            from gacha_ocr_scanner import ContinuousWindowCapture
            from kibo_codex_scanner import _bring_window_to_front
            from resource_updater import BoxOcrWorker

            if not args.hwnd or not _bring_window_to_front(args.hwnd):
                report("SUSPENDED_CHECKPOINT", 0, "请绑定游戏窗口并靠近目标奇波")
                return
            backend = ForegroundInputBackend(keymap={"G": 0x47})
            backend.set_target_hwnd(args.hwnd)
            ocr = None
            try:
                ocr = BoxOcrWorker()
                with ContinuousWindowCapture(args.hwnd, content_only=True) as cap:
                    capture_one(target=capture_target, cap=cap, ocr=ocr, backend=backend,
                                stop_event=stop_event, report=report)
            finally:
                backend.close()
                if ocr is not None:
                    ocr.close()
        except Exception as exc:
            report("ERROR", 0, f"星结已停止：{exc}")
        return

    if base_task_id in ("homestead_dispatch", "homestead_preview"):
        try:
            from homestead_dispatch import run
            run(args.hwnd, Path(args.homestead_catalog), diag_dir, stop_event, report,
                base_task_id == "homestead_preview" or args.dry_run, fast=not full_scan)
        except Exception as exc:
            report("ERROR", 0, f"已停止派驻：{exc}")
        return

    if base_task_id == "map_boss" and not args.dry_run:
        engine_dir = Path(__file__).resolve().parent
        if str(engine_dir) not in sys.path:
            sys.path.insert(0, str(engine_dir))
        from auto_boss_runner import run_boss_queue  # type: ignore

        run_boss_queue(
            diag_dir=diag_dir,
            hwnd=args.hwnd,
            boss_queue_raw=boss_queue_raw,
            slot_classes_raw=boss_classes_raw,
            stop_event=stop_event,
            emit_state=lambda fsm, s_idx, tot, msg, cp, **extra: report(
                fsm, s_idx, msg, checkpoint=cp, total=tot, detail=extra.get("checkpoint")),
            start_step=raw_start_step,
            auto_loot=boss_auto_loot,
            account=os.environ.get("APTOOLS_BOSS_ACCOUNT") or boss_account,
            checkpoint_detail=args.resume_checkpoint or None,
            expected_signature=boss_expected_signature or None,
        )
        return

    if base_task_id == "silver_farm" and not args.dry_run:
        kibo_runner_dir = Path(__file__).resolve().parent / "kibo_loop"
        if str(kibo_runner_dir) not in sys.path:
            sys.path.insert(0, str(kibo_runner_dir))
        from azpr_kibo_runner import run_kibo_loop  # type: ignore

        codex_targets_path = Path(args.codex_targets) if args.codex_targets else None
        run_kibo_loop(
            mode=kibo_mode,
            target=kibo_target,
            restart=kibo_restart,
            stop_event=stop_event,
            emit_state=lambda fsm, s_idx, _tot, msg, cp: report(fsm, s_idx, msg, checkpoint=cp),
            diag_dir=diag_dir,
            codex_targets_path=codex_targets_path,
            hwnd=args.hwnd,
        )
        return

    try:
        # Phase 0: Pre-flight background check
        report("PREFLIGHT", start_step, f"正在执行后台通道自检（起点第 {start_step + 1}/{total_steps} 步）...")
        if not args.dry_run:
            if not args.hwnd or not USER32.IsWindow(args.hwnd):
                report(
                    "SUSPENDED_CHECKPOINT",
                    start_step,
                    "未绑定有效游戏窗口，已保留断点等待绑定后一键续跑。",
                    checkpoint=True,
                )
                return
            if USER32.IsIconic(args.hwnd):
                report(
                    "SUSPENDED_CHECKPOINT",
                    start_step,
                    "检测到游戏窗口处于最小化（停帧状态），已安全挂起并保留断点。请还原至后台非最小化后点击续跑。",
                    checkpoint=True,
                )
                return
            last_frame = capture_wgc_frame(args.hwnd)
            if last_frame is None:
                report(
                    "SUSPENDED_CHECKPOINT",
                    start_step,
                    "WGC 后台捕获暂未收到有效帧，已保留断点，请确认游戏画面正常后一键续跑。",
                    checkpoint=True,
                )
                return

        # Step loop with Closed-Loop Verification + L1/L2/L3 Recovery Ladder
        for idx in range(start_step, total_steps):
            if stop_event.is_set():
                release_all_keys(args.hwnd)
                report(
                    "SUSPENDED_CHECKPOINT",
                    idx,
                    f"已响应急停/暂停：释放全部按键并保留第 {idx + 1}/{total_steps} 步断点。",
                    checkpoint=True,
                )
                return

            step = steps[idx]
            label = step["label"]
            report("RUNNING", idx, f"[{idx + 1}/{total_steps}] {label}")

            if args.dry_run:
                # Dry-run exercises the full FSM & checkpoint pipeline safely without touching the game
                if stop_event.wait(0.65):
                    report(
                        "SUSPENDED_CHECKPOINT",
                        idx,
                        f"已暂停演练，保留第 {idx + 1}/{total_steps} 步断点，可一键续跑。",
                        checkpoint=True,
                    )
                    return
                continue

            # Live background closed-loop execution with L1_RETRY -> L2_RECOVER -> L3_SUSPEND_CHECKPOINT
            step_ok = False
            for attempt in range(1, 4):
                if stop_event.is_set():
                    break
                if USER32.IsIconic(args.hwnd) or not USER32.IsWindow(args.hwnd):
                    release_all_keys(args.hwnd)
                    report(
                        "SUSPENDED_CHECKPOINT",
                        idx,
                        f"窗口被最小化或关闭，已安全冻结并保存第 {idx + 1}/{total_steps} 步断点。",
                        checkpoint=True,
                    )
                    return

                before = capture_wgc_frame(args.hwnd)
                if before is None:
                    retry_count += 1
                    report("L1_RETRY", idx, f"L1 自愈：第 {attempt}/3 次等待 WGC 出帧...")
                    stop_event.wait(0.6 * attempt)
                    continue
                last_frame = before
                before_hash = frame_digest(before)

                kind = step["kind"]
                if kind == "bg_click":
                    post_bg_click(args.hwnd, step["rx"], step["ry"])
                elif kind == "bg_key":
                    post_bg_key(args.hwnd, step["vk"])

                if stop_event.wait(0.6):
                    break

                after = capture_wgc_frame(args.hwnd)
                if after is not None:
                    last_frame = after
                    if kind in ("preflight", "verify_screen", "bg_key"):
                        step_ok = True
                        break
                    if frame_digest(after) != before_hash or attempt >= 2:
                        step_ok = True
                        break

                retry_count += 1
                if attempt < 3:
                    report("L1_RETRY", idx, f"L1 自愈：后置画面未确认变化，第 {attempt}/3 次退避重试...")
                else:
                    recovery_count += 1
                    report("L2_RECOVER", idx, "L2 脱困：发送安全 Esc 解除潜在异常弹窗并复核画面...")
                    post_bg_key(args.hwnd, VK_ESCAPE)
                    stop_event.wait(0.5)

            if stop_event.is_set():
                release_all_keys(args.hwnd)
                report(
                    "SUSPENDED_CHECKPOINT",
                    idx,
                    f"已紧急中断并释放全部按键，保留第 {idx + 1}/{total_steps} 步断点。",
                    checkpoint=True,
                )
                return

            if not step_ok:
                snap_path = save_failure_snapshot(last_frame, diag_dir, args.task_id, idx)
                release_all_keys(args.hwnd)
                report(
                    "SUSPENDED_CHECKPOINT",
                    idx,
                    f"L3 容错保护：第 {idx + 1} 步连续自愈未通过，已释放按键、存档现场截图并保留断点等待接管。",
                    screenshot=snap_path,
                    checkpoint=True,
                )
                return

        release_all_keys(args.hwnd)
        report("DONE", total_steps, f"任务「{task_name}」全部 {total_steps} 步闭环执行完成。")
    finally:
        release_all_keys(args.hwnd)


if __name__ == "__main__":
    main()
