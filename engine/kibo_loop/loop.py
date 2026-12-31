"""Run the configured three-slot challenge loop using visible game states."""

from dataclasses import dataclass, field
from typing import Protocol


class RunStopped(RuntimeError):
    """The latest game action could not be confirmed."""


class BeforeInputTimeout(RunStopped):
    """The input was withheld because its required screen did not appear."""


class AfterInputTimeout(RunStopped):
    """An input was sent and its expected screen has not been seen."""


class FocusInterrupted(RunStopped):
    """The bound game is still open, but it is off the foreground."""


class PauseRequested(RunStopped):
    """The user asked to pause and leave the checkpoint on disk."""


class GameControls(Protocol):
    def enter(self): ...
    def enter_trial(self): ...
    def cast(self, slot: int): ...
    def recover_cast(self): ...
    def restart(self): ...
    def leave(self): ...
    def equip(self, batch: int): ...


@dataclass
class Progress:
    batch: int = 0
    counts: list[int] = field(default_factory=lambda: [0, 0, 0])


def cast_rounds(game: GameControls, target: int, slots: int, progress: Progress, report, *, checkpoint=None):
    for attempt in range(min(progress.counts[:slots]), target):
        for slot in range(slots):
            if progress.counts[slot] > attempt:
                continue
            report(progress, f"等待 {slot + 1} 号角色施放")
            for retry in range(3):
                try:
                    if checkpoint is None:
                        game.cast(slot)
                    else:
                        game.cast(slot, before_cast=lambda: checkpoint.begin_cast(slot))
                    break
                except BeforeInputTimeout as error:
                    if retry == 2 or (checkpoint is not None and checkpoint.pending_cast is not None):
                        raise
                    report(progress, f"{error}，重开后补第 {slot + 1} 槽")
                    game.recover_cast()
            if checkpoint is None:
                progress.counts[slot] += 1
            else:
                checkpoint.resolve_cast(applied=True)
            report(progress, f"{slot + 1} 号角色已施放")
        if attempt + 1 < target:
            report(progress, "重新挑战")
            game.restart()


def run_challenge(game: GameControls, batches: int, target: int, report, *, trial=False):
    """Count each visually confirmed cast once, stopping on uncertain input."""
    if not 1 <= batches <= 100 or not 1 <= target <= 100:
        raise ValueError("批数和目标次数必须为 1–100")

    progress = Progress()
    report(progress, "开始挑战")
    if trial:
        game.enter_trial()
    else:
        game.enter()

    for batch in range(batches):
        cast_rounds(game, target, 3, progress, report)
        if batch + 1 < batches:
            report(progress, "换下一批奇波")
            game.equip(batch + 1)
            progress = Progress(batch + 1)
            report(progress, "下一批已就绪")
            game.enter()

    report(progress, "最后一批完成，暂停挑战")
    game.leave()
    report(progress, "全部完成")


def run_inventory(game, inventory, target, report, *, limit_batches=None, checkpoint=None,
                  on_batch=None):
    batch = 0 if checkpoint is None else checkpoint.progress.batch
    stop_after = None if limit_batches is None else batch + limit_batches
    while True:
        progress = Progress(batch) if checkpoint is None else checkpoint.progress
        resumed_in_chamber = False
        slots = 0
        if (
            checkpoint is not None
            and checkpoint.ready
            and checkpoint.equipped
            and hasattr(game, "in_chamber")
            and hasattr(game, "desktop")
        ):
            try:
                cur_frame = game.desktop.capture()
                if game.in_chamber(cur_frame):
                    slots = len(checkpoint.equipped)
                    resumed_in_chamber = True
                    report(progress, "已在副本内，直接续接本批挑战")
            except Exception:
                resumed_in_chamber = False

        if not resumed_in_chamber:
            report(progress, "按评分和列表顺序挑选奇波")
            slots = inventory.prepare()
            if slots == 0:
                report(progress, "当前候选列表已刷完")
                return

        batch_target = target
        if hasattr(inventory, "effective_batch_target"):
            try:
                batch_target, reason = inventory.effective_batch_target(target, slots)
                if reason:
                    report(progress, reason)
            except Exception:
                batch_target = target

        if min(progress.counts[:slots]) < batch_target:
            if resumed_in_chamber:
                cur_frame = game.desktop.capture()
                if not game.start_in_chamber(cur_frame):
                    game.enter_prepared()
            else:
                game.enter_prepared()
            cast_rounds(game, batch_target, slots, progress, report, checkpoint=checkpoint)
        report(progress, "本批完成")
        if on_batch is not None:
            try:
                on_batch(progress, batch_target)
            except Exception:
                pass
        if hasattr(inventory, "record_batch_casts"):
            try:
                inventory.record_batch_casts(batch_target)
            except Exception:
                pass
        inventory.complete()
        batch += 1
        if stop_after is not None and batch >= stop_after:
            game.leave()
            report(progress, "试跑换批完成，已停在暂停菜单")
            return
