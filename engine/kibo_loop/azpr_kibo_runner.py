"""Headless JSON-Lines bridge for the integrated 奇波循环 (KiboLoop) project."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sys
from threading import Event
from typing import Callable


def _resolve_writable_state_dir(kibo_dir: Path, diag_dir: Path | None) -> Path:
    if diag_dir is not None:
        target = Path(diag_dir).resolve().parent / "kibo_loop"
    elif os.environ.get("APTOOLS_DATA_DIR") or os.environ.get("AZPR_DATA_DIR"):
        env_dir = os.environ.get("APTOOLS_DATA_DIR") or os.environ.get("AZPR_DATA_DIR", "")
        target = Path(env_dir).resolve() / "kibo_loop"
    else:
        local_app = os.environ.get("LOCALAPPDATA")
        target = (Path(local_app) / "APtools" / "kibo_loop") if local_app else kibo_dir
    target.mkdir(parents=True, exist_ok=True)
    # Migrate existing dev-folder or legacy AzPrTools checkpoint/archived list once so users keep progress.
    legacy_dirs = [kibo_dir]
    if os.environ.get("LOCALAPPDATA"):
        legacy_dirs.append(Path(os.environ["LOCALAPPDATA"]) / "AzPrTools" / "kibo_loop")
    for src_dir in legacy_dirs:
        for filename in ("奇波进度.json", "已刷奇波.json"):
            src = src_dir / filename
            dst = target / filename
            if src.is_file() and not dst.exists():
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
    return target


def run_kibo_loop(
    *,
    mode: str,
    target: int,
    restart: bool,
    stop_event: Event,
    emit_state: Callable[[str, int, int, str, bool], None],
    diag_dir: Path | None = None,
    codex_targets_path: Path | None = None,
    hwnd: int = 0,
    slot_range: tuple[int, int] | None = None,
) -> None:
    """
    Execute the user's integrated 奇波循环-评分续刷版 engine.
    mode: "run" | "probe" | "trial" | "swap"
    """
    kibo_dir = Path(__file__).resolve().parent
    if str(kibo_dir) not in sys.path:
        sys.path.insert(0, str(kibo_dir))

    from checkpoint import Checkpoint, RATINGS, exclusive_progress  # type: ignore
    from kibo import KiboGame, Playbook  # type: ignore
    from loop import (  # type: ignore
        AfterInputTimeout,
        BeforeInputTimeout,
        FocusInterrupted,
        PauseRequested,
        RunStopped,
        run_challenge,
        run_inventory,
    )
    from roster import Inventory  # type: ignore
    from windows_game import Desktop, USER, wait_for_game  # type: ignore

    try:
        USER.SetProcessDpiAwarenessContext(-4)
    except Exception:
        pass

    state_dir = _resolve_writable_state_dir(kibo_dir, diag_dir)
    checkpoint_path = state_dir / "奇波进度.json"
    log_path = state_dir / "运行日志.txt"
    total_steps = 5

    def record(message: str, fsm: str = "RUNNING", step_idx: int = 2, save_cp: bool = False) -> None:
        emit_state(fsm, step_idx, total_steps, message, save_cp)
        try:
            with log_path.open("a", encoding="utf-8") as stream:
                stream.write(f"{datetime.now():%H:%M:%S}  {message}\n")
        except OSError:
            pass

    def confirm_pending(game, progress) -> None:
        slot = progress.pending_cast
        if slot is None:
            return
        try:
            game.confirm_cast(slot)
        except AfterInputTimeout as error:
            raise RunStopped(f"第 {slot + 1} 槽最后一次施放待核对，请确认后继续") from error
        progress.resolve_cast(applied=True)
        record(f"已核对第 {slot + 1} 槽中断前的施放", "RUNNING", 2)


    def sync_skill_counts(batch_progress, actual_target: int, *, equipped_names: list[str] | None = None, equipped_items: list | None = None) -> None:
        """本批完成后，把本批奇波的技能次数写回图鉴（失败不影响刷取）。"""
        try:
            import numpy as np

            engine_root = Path(__file__).resolve().parent.parent
            if str(engine_root) not in sys.path:
                sys.path.insert(0, str(engine_root))
            import skill_sync
            from resource_updater import BoxOcrWorker

            names: list[str] = []
            preset_names = list(equipped_names or [])
            items = list(equipped_items if equipped_items is not None else (getattr(batch_progress, "equipped", []) or []))
            slot_count = max(len(preset_names), len(items))
            ocr = None
            rapid_rec = None
            try:
                from region_ocr import RapidOCR  # type: ignore

                rapid_rec = getattr(RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1), "text_recognizer", None)
            except Exception:
                rapid_rec = None
            try:
                for idx in range(slot_count):
                    known = (preset_names[idx] if idx < len(preset_names) else "").strip()
                    if known:
                        names.append(known)
                        continue
                    if idx < len(items) and getattr(items[idx], "name", None) is not None:
                        mask = items[idx].name.convert("L")
                        canvas = mask.point(lambda value: 0 if value > 128 else 255).convert("RGB")
                        arr = np.pad(np.asarray(canvas)[:, :, ::-1], ((8, 8), (12, 12), (0, 0)), constant_values=255)
                        text = ""
                        if rapid_rec is not None:
                            try:
                                r_out, _ = rapid_rec([arr])
                                if r_out:
                                    text = skill_sync.clean_kibo_name(str(r_out[0][0] or ""))
                            except Exception:
                                text = ""
                        if not text:
                            if ocr is None:
                                ocr = BoxOcrWorker()
                            text = skill_sync.clean_kibo_name(ocr.recognize(arr, scale=2.5).get("text", ""))
                        if text:
                            names.append(text)
            finally:
                if ocr is not None:
                    ocr.close()
            if not names:
                record("技能回写：没读到奇波名字，跳过")
                return
            db_candidate = (Path(diag_dir).resolve().parent / "aptools.db") if diag_dir is not None else None
            db_arg = str(db_candidate) if (db_candidate and db_candidate.is_file()) else None
            rows = skill_sync.add_casts(names, int(actual_target), db_path=db_arg)
            summary = "、".join(
                f"{row['name']} {row['before']}->{row['after']}" for row in rows if row.get("found")
            ) or "无匹配记录"
            record(f"技能回写 +{actual_target}：{summary}")
        except Exception as error:  # noqa: BLE001
            record(f"技能回写失败（不影响刷取）：{error}")

    def run_resumable(game, inventory, progress, report_cb, limit) -> None:
        desktop = game.desktop
        end_batch = None if limit is None else progress.progress.batch + limit
        retries = 0
        retry_at = None
        while True:
            try:
                confirm_pending(game, progress)
                remaining = None if end_batch is None else end_batch - progress.progress.batch
                if remaining is not None and remaining <= 0:
                    return
                run_inventory(
                    game,
                    inventory,
                    progress.target,
                    report_cb,
                    limit_batches=remaining,
                    checkpoint=progress,
                    on_batch=lambda bp, bt: sync_skill_counts(
                        bp,
                        bt,
                        equipped_names=list(getattr(inventory, "equipped_names", []) or []),
                        equipped_items=list(getattr(progress, "equipped", []) or []),
                    ),
                )
                return
            except FocusInterrupted as error:
                record(f"已暂停：{error}，切回游戏后自动恢复", "L1_RETRY", 2)
                desktop.wait_until_foreground()
                if stop_event.is_set():
                    raise PauseRequested("已手动停止")
                record("已切回游戏，正在识别画面并恢复进度", "RUNNING", 2)
                retries = 0
            except (BeforeInputTimeout, AfterInputTimeout) as error:
                current = (
                    progress.rank,
                    progress.progress.batch,
                    tuple(progress.progress.counts),
                    len(progress.equipped),
                    progress.ready,
                )
                if current != retry_at:
                    retry_at = current
                    retries = 0
                if retries >= 4:
                    raise
                retries += 1
                record(f"{error}，正在重新识别画面并恢复进度", "L2_RECOVER", 2)

    try:
        book = Playbook(kibo_dir / "日渡尘影.json")
        if mode != "probe":
            book.validate_run()

        reselect = mode == "reselect"
        if reselect:
            mode = "run"
        path = checkpoint_path if mode == "run" else None
        with exclusive_progress(path) if path is not None else nullcontext():
            progress = None
            if mode in ("run", "swap"):
                fresh_checkpoint = path is not None and not path.exists()
                if restart:
                    if stop_event.is_set():
                        raise PauseRequested("已手动停止")
                    progress, backup = Checkpoint.restart(target, path)
                    if backup is not None:
                        record(f"原进度已备份到 {backup.name}", "PREFLIGHT", 0)
                    record(f"从 F 级重新开始，每只施放 {target} 次", "PREFLIGHT", 0)
                else:
                    progress = Checkpoint(target if mode == "run" else 1, path)

                if mode == "run" and not restart and not reselect:
                    archived = progress.archive_completed()
                    finished = progress.rank == len(RATINGS) and not progress.equipped
                    if finished or (fresh_checkpoint and archived):
                        progress.begin_rescan(archived)
                        record(f"从 F 级补查，跳过 {len(archived)} 条已刷记录", "PREFLIGHT", 0)
                    if progress.pending_cast is not None:
                        # Conservative default on headless resume: do not skip a potentially unapplied cast
                        progress.resolve_cast(applied=False)
                    progress.save()

            record("等待游戏窗口，请切回「塑流圆影 III」", "PREFLIGHT", 0)
            if hwnd and USER.IsWindow(hwnd):
                game_window = hwnd
                desktop = Desktop(book.size, game_window, stop_event, allow_any_window=True)
            else:
                game_window = wait_for_game(timeout=None, cancelled=stop_event)
                desktop = Desktop(book.size, game_window, stop_event)
            left, top, right, bottom = desktop.wait_until_foreground()
            record(f"已连接游戏窗口 ({right - left}×{bottom - top})", "RUNNING", 1)

            game = KiboGame(desktop, book)
            if mode == "probe":
                game.probe_input()
                record("点击测试通过", "DONE", total_steps)
                return

            def report_cb(batch, status_msg: str) -> None:
                counts = " / ".join(map(str, batch.counts))
                step_idx = 3 if "完成" in status_msg else 2
                record(f"第 {batch.batch + 1} 批 · {counts} · {status_msg}", "RUNNING", step_idx)

            if mode == "trial":
                run_challenge(game, 1, 2, report_cb, trial=True)
                record("试跑两场完成", "DONE", total_steps)
                return

            for label in ("formation", "open_candidates", "enter_prepared"):
                book.validate_steps(label, book.data["steps"][label])

            codex_targets = None
            if codex_targets_path is not None and codex_targets_path.is_file():
                try:
                    raw_targets = json.loads(codex_targets_path.read_text(encoding="utf-8"))
                    if isinstance(raw_targets, dict) and raw_targets.get("enabled"):
                        codex_targets = raw_targets
                except Exception:
                    codex_targets = None
            if codex_targets is None:
                try:
                    engine_root = Path(__file__).resolve().parent.parent
                    if str(engine_root) not in sys.path:
                        sys.path.insert(0, str(engine_root))
                    import skill_sync  # type: ignore

                    db_candidate = (Path(diag_dir).resolve().parent / "aptools.db") if diag_dir is not None else None
                    codex_targets = skill_sync.load_codex_targets(
                        db_path=str(db_candidate) if (db_candidate and db_candidate.is_file()) else None,
                    )
                except Exception:
                    codex_targets = None
            if codex_targets and codex_targets.get("enabled"):
                pending_cnt = len(codex_targets.get("pendingNames") or [])
                done_cnt = len(codex_targets.get("completedNames") or [])
                record(
                    f"已联动奇波图鉴：优先挑选未满技能奇波并按剩余次数动态缩减轮数（待刷 {pending_cnt} 只，自动跳过已满 {done_cnt} 只）",
                    "PREFLIGHT",
                    1,
                )

            if slot_range is not None:
                record(
                    f"已启用当前小屋区间自动换批：第 {slot_range[0]} 位 → 第 {slot_range[1]} 位（请确认候选栏顶部已切到目标小屋）",
                    "PREFLIGHT",
                    1,
                )
            if reselect:
                if stop_event.is_set():
                    raise PauseRequested("已手动停止")
                backup = progress.reselect_batch()
                record(f"已备份 {backup.name}，保留已刷名单，重新选取第 {progress.progress.batch + 1} 批", "RUNNING", 2)
            inventory = Inventory(
                game,
                kibo_dir,
                lambda m: record(m, "RUNNING", 2),
                progress,
                codex_targets=codex_targets,
                slot_range=slot_range,
            )
            try:
                run_resumable(game, inventory, progress, report_cb, 2 if mode == "swap" else None)
            finally:
                inventory.close()

            if mode == "run" and progress is not None and progress.rank == len(RATINGS) and not progress.equipped:
                record(f"全评分奇波循环完成，已刷 {len(progress.archive_completed())} 条", "DONE", total_steps)
            else:
                record("奇波循环已结束", "DONE", total_steps)

    except PauseRequested as error:
        record(f"已暂停：{error}，断点已保存", "SUSPENDED_CHECKPOINT", 2, save_cp=True)
    except (OSError, RunStopped, ValueError, KeyError, TypeError) as error:
        record(f"已停止：{error}，断点已保留", "SUSPENDED_CHECKPOINT", 2, save_cp=True)
