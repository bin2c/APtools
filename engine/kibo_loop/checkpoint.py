"""Keep the confirmed roster and casts across interruptions."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path

from PIL import Image

from loop import Progress, RunStopped


RATINGS = ("F", "E", "D", "C", "B", "A", "S", "SS", "SSS")
LEGACY_RATINGS = ("F", "A", "B", "C", "D")
RATING_ORDER = " → ".join(RATINGS)
NAME_SIZE = (122, 24)
SLOT_SAMPLE_SIZE = (24, 18)


@dataclass
class Equipped:
    name: Image.Image
    sample: Image.Image
    label: str = ""
    rating: str = ""

    def info(self):
        return {"name": self.label, "rating": self.rating}


def write_progress(path, data):
    import time

    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream)
        stream.flush()
        os.fsync(stream.fileno())
    for attempt in range(5):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


@contextmanager
def exclusive_progress(path):
    import msvcrt

    with path.with_suffix(".lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RunStopped("已有另一个工具窗口在使用这份进度") from error
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class Checkpoint:
    def __init__(self, target, path=None):
        self.target = target
        self.saved_target = target
        self.migrated = False
        self.path = Path(path) if path is not None else None
        self.rank = 0
        self.progress = Progress()
        self.completed = []
        self.equipped = []
        self.ready = False
        self.pending_cast = None
        self.pending_swap = None
        if self.path is not None and self.path.exists():
            try:
                self.load(json.loads(self.path.read_text(encoding="utf-8")))
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                raise RunStopped("无法读取奇波进度文件，已保留原文件") from error

    @classmethod
    def restart(cls, target, path):
        """Back up the previous file and start at F while the progress lock is held."""
        progress = cls(target)
        progress.path = Path(path)
        backup = None
        try:
            previous = progress.path.read_bytes()
        except FileNotFoundError:
            pass
        else:
            try:
                old = cls(target, progress.path)
            except RunStopped:
                old = None
            if old is not None:
                old.archive_completed()
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            backup = progress.path.with_name(f"{progress.path.stem}-备份-{stamp}.json")
            temporary = backup.with_suffix(".tmp")
            with temporary.open("xb") as stream:
                stream.write(previous)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(backup)
        progress.save()
        return progress, backup

    def reselect_batch(self):
        """Caller holds exclusive_progress. Never transfer casts to a different roster."""
        if self.path is None or not self.path.is_file():
            raise RunStopped("没有可重选的断点，请直接开始")
        archived = self.archive_completed()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = self.path.with_name(f"{self.path.stem}-重选前-{stamp}.json")
        with backup.open("xb") as stream:
            stream.write(self.path.read_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        self.progress = Progress(self.progress.batch)
        self.equipped.clear()
        self.pending_cast = self.pending_swap = None
        self.ready = False
        self.begin_rescan(archived)
        return backup

    def archive_completed(self):
        if self.path is None:
            return self.completed.copy()
        path = self.path.with_name("已刷奇波.json")
        stored = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                names = data["completed"]
                if data["version"] != 1 or not isinstance(names, list):
                    raise ValueError("名单格式无效")
                for name in names:
                    raw = bytes.fromhex(name)
                    if len(raw) != (NAME_SIZE[0] + 7) // 8 * NAME_SIZE[1]:
                        raise ValueError("名单含无效名字")
                    stored[name] = Image.frombytes("1", NAME_SIZE, raw)
            except (ValueError, KeyError, TypeError) as error:
                raise RunStopped("无法读取已刷奇波名单，已保留原文件") from error
        combined = stored | {mask.tobytes().hex(): mask for mask in self.completed}
        if len(combined) != len(stored):
            write_progress(path, {"version": 1, "completed": list(combined)})
        return list(combined.values())

    def begin_rescan(self, archived):
        self.rank = 0
        self.completed = archived
        self.save()

    def load(self, data):
        version = data["version"]
        legacy = version == 1 and data["ratings"] == list(LEGACY_RATINGS)
        saved_ratings = LEGACY_RATINGS if legacy else RATINGS
        target = data["target"]
        if (not (legacy or version == 2 and data["ratings"] == list(RATINGS)) or
                type(target) is not int or target < 1):
            raise ValueError("进度格式或施放目标无效")
        rank, batch = data["rank"], data["batch"]
        counts, pending, ready = data["counts"], data["pending_cast"], data["ready"]
        equipped, pending_swap = data["equipped"], data.get("pending_swap")
        if (type(rank) is not int or not 0 <= rank <= len(saved_ratings) or
                type(batch) is not int or batch < 0 or type(ready) is not bool or
                len(counts) != 3 or any(type(value) is not int or value < 0 or legacy and value > target
                                        for value in counts) or
                not 0 <= len(equipped) <= 3 or (ready and not equipped) or
                (legacy and rank == len(saved_ratings) and equipped) or (not ready and any(counts)) or
                any(counts[len(equipped):]) or
                (pending_swap is not None and (legacy and ready or len(equipped) == 3 or
                                               rank == len(saved_ratings) or pending is not None)) or
                (pending is not None and (type(pending) is not int or not ready or
                                          not 0 <= pending < len(equipped) or
                                          counts[pending] >= target))):
            raise ValueError("进度记录超出范围")
        self.saved_target = target
        self.migrated = legacy
        self.rank = 0 if legacy else rank
        self.progress = Progress(batch, counts)
        self.completed = [Image.frombytes("1", NAME_SIZE, bytes.fromhex(mask))
                          for mask in data["completed"]]
        info = data.get("equipped_info")
        if not isinstance(info, list) or len(info) != len(equipped):
            info = [None] * len(equipped)
        self.equipped = [self.decode_equipped(item, meta) for item, meta in zip(equipped, info)]
        self.ready = ready
        self.pending_cast = pending
        self.pending_swap = (self.decode_equipped(pending_swap, data.get("pending_info"))
                             if pending_swap is not None and not legacy else None)

    @staticmethod
    def decode_equipped(item, info=None):
        name, sample = item
        info = info if isinstance(info, dict) else {}
        label = info.get("name")
        rating = info.get("rating")
        return Equipped(Image.frombytes("1", NAME_SIZE, bytes.fromhex(name)),
                        Image.frombytes("RGB", SLOT_SAMPLE_SIZE, bytes.fromhex(sample)),
                        label.strip() if isinstance(label, str) else "",
                        rating if rating in RATINGS else "")

    @staticmethod
    def encode_equipped(item):
        return item.name.tobytes().hex(), item.sample.tobytes().hex()

    def save(self):
        if self.path is None:
            return
        data = {
            "version": 2, "ratings": RATINGS, "target": self.target,
            "rank": self.rank, "batch": self.progress.batch, "counts": self.progress.counts,
            "completed": [mask.tobytes().hex() for mask in self.completed],
            "equipped": [self.encode_equipped(item) for item in self.equipped],
            "ready": self.ready, "pending_cast": self.pending_cast,
            "pending_swap": self.encode_equipped(self.pending_swap) if self.pending_swap else None,
        }
        # Keep the v2 image pairs intact. Old readers ignore these optional labels.
        if any(item.label or item.rating for item in self.equipped):
            data["equipped_info"] = [item.info() for item in self.equipped]
        if self.pending_swap:
            data["pending_info"] = self.pending_swap.info()
        write_progress(self.path, data)

    def begin_cast(self, slot):
        if self.pending_cast is not None:
            raise RunStopped("上一发奇波技能仍待确认")
        self.pending_cast = slot
        self.save()

    def resolve_cast(self, *, applied):
        if self.pending_cast is None:
            raise RunStopped("没有待确认的施放")
        if applied:
            self.progress.counts[self.pending_cast] += 1
        self.pending_cast = None
        self.save()

    def finish_batch(self):
        self.completed.extend(item.name for item in self.equipped)
        self.progress = Progress(self.progress.batch + 1)
        self.equipped.clear()
        self.ready = False
        self.save()
        self.archive_completed()

    def finish_swap(self, sample):
        if sample is not None:
            pending = self.pending_swap
            self.equipped.append(Equipped(pending.name, sample, pending.label, pending.rating))
        self.pending_swap = None
        self.save()
