"""Small launcher for the local challenge profile."""

from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Event, Thread
import tkinter as tk
from tkinter import messagebox, ttk

from checkpoint import Checkpoint, RATING_ORDER, RATINGS, exclusive_progress
from kibo import KiboGame, Playbook
from loop import AfterInputTimeout, BeforeInputTimeout, FocusInterrupted, PauseRequested, RunStopped
from loop import run_challenge, run_inventory
from roster import Inventory
from windows_game import Desktop, USER, focus_single_game, wait_for_game, watch_f8


def profile_directory(directory):
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle is not None:
        resources = Path(bundle) / "识别资源"
        if (resources / "日渡尘影.json").is_file():
            return resources
    return directory


def launch(*, verify_once=False):
    USER.SetProcessDpiAwarenessContext(-4)
    directory = Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent
    resources = profile_directory(directory)
    checkpoint_path = directory / "奇波进度.json"
    try:
        saved_target = Checkpoint(25, checkpoint_path).saved_target
    except (OSError, RunStopped):
        saved_target = 25
    messages = SimpleQueue()
    window = tk.Tk()
    window.title("日渡尘影 · 自动换批验证" if verify_once else "日渡尘影 · 奇波循环")
    window.geometry("570x290")
    window.minsize(530, 272)
    panel = ttk.Frame(window, padding=18)
    panel.pack(fill="both", expand=True)
    heading = ttk.Frame(panel)
    heading.pack(fill="x")
    ttk.Label(heading, text="日渡尘影 · 奇波循环", font=("Microsoft YaHei UI", 15)).pack(side="left")
    topmost = tk.BooleanVar(value=False)
    active = False
    closing = False
    restart_target = None
    game_bounds = None
    cancelled = Event()
    hotkey_shutdown = Event()

    def place_topmost():
        window.attributes("-topmost", topmost.get())
        if topmost.get() and active and game_bounds is not None:
            left, top, right, _ = game_bounds
            offset_x = left + (right - left) * 55 // 100
            window.geometry(f"570x290{offset_x:+d}{top + 12:+d}")

    ttk.Checkbutton(heading, text="窗口置顶", variable=topmost, command=place_topmost).pack(side="right")
    ttk.Label(panel, text=RATING_ORDER, padding=(0, 7)).pack(anchor="w")
    settings = ttk.Frame(panel)
    settings.pack(fill="x")
    ttk.Label(settings, text="每只施放").pack(side="left")
    target_text = tk.StringVar(value=str(saved_target))
    target_entry = ttk.Entry(settings, textvariable=target_text, width=7)
    target_entry.pack(side="left", padx=(7, 5))
    ttk.Label(settings, text="次").pack(side="left")
    log = tk.Text(panel, height=6, wrap="word", state="disabled", font=("Microsoft YaHei UI", 10))
    log.pack(fill="both", expand=True, pady=(6, 0))
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=(11, 0))
    command_buttons = []

    def record(message):
        messages.put(message)
        try:
            with (directory / "试跑日志.txt").open("a", encoding="utf-8") as stream:
                stream.write(f"{datetime.now():%H:%M:%S}  {message}\n")
        except OSError:
            pass

    def await_foreground(desktop):
        bounds = desktop.wait_until_foreground()
        acknowledged = Event()
        messages.put(("position", bounds, acknowledged))
        while not acknowledged.wait(0.06):
            if cancelled.is_set():
                raise PauseRequested("已手动暂停")
        return bounds

    def confirm_pending(game, progress):
        slot = progress.pending_cast
        if slot is None:
            return
        try:
            game.confirm_cast(slot)
        except AfterInputTimeout as error:
            raise RunStopped(f"第 {slot + 1} 槽最后一次施放待核对，点「开始 / 继续」确认") from error
        progress.resolve_cast(applied=True)
        record(f"已核对第 {slot + 1} 槽中断前的施放")

    def run_resumable(game, inventory, progress, report, limit):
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
                run_inventory(game, inventory, progress.target, report,
                              limit_batches=remaining, checkpoint=progress)
                return
            except FocusInterrupted as error:
                record(f"已暂停 · {error}")
                await_foreground(desktop)
                record("已切回游戏，正在识别画面并恢复进度")
                retries = 0
            except (BeforeInputTimeout, AfterInputTimeout) as error:
                current = (progress.rank, progress.progress.batch, tuple(progress.progress.counts),
                           len(progress.equipped), progress.ready)
                if current != retry_at:
                    retry_at = current
                    retries = 0
                if retries >= 2:
                    raise
                retries += 1
                record(f"{error}。正在重新识别关卡画面并恢复进度")

    def recover_saved_cast(progress):
        slot = progress.pending_cast
        if slot is None:
            return
        answer = SimpleQueue()
        messages.put(("verify", slot, progress.progress.counts[slot], answer))
        result = answer.get()
        if result is None:
            raise PauseRequested("已保留待核对的施放")
        progress.resolve_cast(applied=result)

    def perform(mode, target, restart):
        try:
            book = Playbook(resources / "日渡尘影.json")
            if mode != "probe":
                book.validate_run()
            path = checkpoint_path if mode == "run" else None
            with exclusive_progress(path) if path is not None else nullcontext():
                progress = None
                if mode in ("run", "swap"):
                    fresh_checkpoint = path is not None and not path.exists()
                    if restart:
                        if cancelled.is_set():
                            raise PauseRequested("已手动暂停")
                        progress, backup = Checkpoint.restart(target, path)
                        if backup is not None:
                            record(f"原进度已备份到 {backup.name}")
                        record(f"从 F 级开始新一轮 · 每只 {target} 次")
                    else:
                        progress = Checkpoint(target if mode == "run" else 1, path)
                    if mode == "run" and not restart:
                        archived = progress.archive_completed()
                        finished = progress.rank == len(RATINGS) and not progress.equipped
                        if finished or (fresh_checkpoint and archived):
                            progress.begin_rescan(archived)
                            record(f"从 F 级开始补查 · 跳过 {len(archived)} 条已刷记录")
                    recover_saved_cast(progress)
                    if mode == "run" and not restart:
                        if progress.migrated:
                            record("已沿用旧版施放进度，从 F 开始补查全评分候选")
                        progress.save()
                record("等待游戏窗口 · 请切回汐变圜影 III")
                if verify_once:
                    focus_single_game()
                game_window = wait_for_game(timeout=None, cancelled=cancelled)
                desktop = Desktop(book.size, game_window, cancelled)
                left, top, right, bottom = await_foreground(desktop)
                record(f"已识别游戏窗口 · {right - left}×{bottom - top}")
                record(f"输入权限检查通过 · 工具 {desktop.script_integrity}，游戏 {desktop.game_integrity}")
                game = KiboGame(desktop, book)
                if mode == "probe":
                    game.probe_input()
                    record("游戏已收到点击，画面切换通过")
                else:
                    def report(batch, status):
                        counts = " / ".join(map(str, batch.counts))
                        record(f"第 {batch.batch + 1} 批 · {counts} · {status}")

                    if mode == "trial":
                        run_challenge(game, 1, 2, report, trial=True)
                    else:
                        for label in ("formation", "open_candidates", "enter_prepared"):
                            book.validate_steps(label, book.data["steps"][label])
                        inventory = Inventory(game, resources, record, progress)
                        run_resumable(game, inventory, progress, report, 2 if mode == "swap" else None)
                        if mode == "run" and progress.rank == len(RATINGS) and not progress.equipped:
                            record(f"全评分扫描结束 · 已刷名单 {len(progress.archive_completed())} 条")
        except PauseRequested as error:
            suffix = "，下次可从断点继续" if mode == "run" else ""
            record(f"暂停 · {error}{suffix}")
        except (OSError, RunStopped, ValueError, KeyError, TypeError) as error:
            suffix = "。进度保留，可点「开始 / 继续」" if mode == "run" else ""
            record(f"停止 · {error}{suffix}")
        finally:
            messages.put(None)

    def read_target():
        try:
            target = int(target_text.get())
            if target > 0:
                return target
        except ValueError:
            pass
        record("每只施放次数请输入大于 0 的整数")
        return None

    def start(mode, *, target=None, restart=False):
        nonlocal active, game_bounds
        if active or closing:
            return
        if mode == "run" and target is None:
            target = read_target()
            if target is None:
                return
        active = True
        game_bounds = None
        cancelled.clear()
        for button in command_buttons:
            button.state(["disabled"])
        target_entry.state(["disabled"])
        pause_button.state(["!disabled"])
        Thread(target=perform, args=(mode, target, restart), daemon=True).start()

    def request_restart():
        nonlocal restart_target
        if closing or restart_target is not None:
            return
        target = read_target()
        if target is None or not messagebox.askyesno(
            "从头开始",
            f"要从 F 级重新刷，每只施放 {target} 次吗？\n\n"
            "本轮会重新刷已完成的奇波。原进度会备份到程序目录。",
            parent=window,
        ):
            return
        if active:
            restart_target = target
            restart_button.state(["disabled"])
            cancelled.set()
        else:
            start("run", target=target, restart=True)

    def update_log():
        nonlocal active, game_bounds, restart_target
        try:
            while True:
                message = messages.get_nowait()
                if message is None:
                    active = False
                    if closing:
                        window.destroy()
                        return
                    if restart_target is not None:
                        target, restart_target = restart_target, None
                        restart_button.state(["!disabled"])
                        start("run", target=target, restart=True)
                        continue
                    pause_button.state(["disabled"])
                    target_entry.state(["!disabled"])
                    for button in command_buttons:
                        button.state(["!disabled"])
                    continue
                if isinstance(message, tuple):
                    kind, *args = message
                    if kind == "position":
                        game_bounds, acknowledged = args
                        try:
                            place_topmost()
                        finally:
                            acknowledged.set()
                    elif kind == "hotkey":
                        if not closing:
                            if active:
                                cancelled.set()
                            else:
                                start("run")
                    else:
                        slot, count, answer = args
                        result = None if closing or restart_target is not None else messagebox.askyesnocancel(
                            "核对上次施放",
                            f"第 {slot + 1} 槽已确认 {count} 次。上一次中断前的技能实际放出去了吗？\n\n"
                            "是＝记 1 次　否＝继续补放　取消＝保留断点",
                            parent=window,
                        )
                        answer.put(result)
                    continue
                log.configure(state="normal")
                log.insert("end", message + "\n")
                log.see("end")
                log.configure(state="disabled")
        except Empty:
            pass
        window.after(100, update_log)

    for text, mode in [("测试一次点击", "probe"), ("试跑两场", "trial"),
                       ("试跑换批", "swap"), ("开始 / 继续", "run")]:
        button = ttk.Button(buttons, text=text, command=lambda mode=mode: start(mode))
        button.pack(side="left", padx=(0, 10))
        command_buttons.append(button)

    pause_button = ttk.Button(buttons, text="暂停", command=cancelled.set, state="disabled")
    pause_button.pack(side="left")
    restart_button = ttk.Button(settings, text="从头开始", command=request_restart)
    restart_button.pack(side="right")
    ttk.Label(settings, text="F8 开始或暂停 · F12 暂停").pack(side="right", padx=(0, 12))

    def close():
        nonlocal closing
        closing = True
        cancelled.set()
        hotkey_shutdown.set()
        if active:
            window.withdraw()
        else:
            window.destroy()

    window.protocol("WM_DELETE_WINDOW", close)
    update_log()
    if verify_once:
        topmost.set(True)
        place_topmost()
        window.after(900, lambda: start("swap"))
    listener = Thread(target=watch_f8, args=(hotkey_shutdown, lambda: messages.put(("hotkey",)), record),
                      daemon=True)
    listener.start()
    try:
        window.mainloop()
    finally:
        hotkey_shutdown.set()
        listener.join()


if __name__ == "__main__":
    launch()
