"""Shared runtime safety primitives absorbed from AzurAssistant's Runtime architecture:

1. ``ForegroundInterruptionGuard``: unified focus-loss + temporary UI occlusion pause/resume
   coordinator that releases held inputs, enforces bounded recovery budgets, and requires a
   fresh post-recovery frame observation before resuming inputs.
2. ``FailureScreenshotStore`` + ``enforce_retention``: automatic failure-scene JPEG capture
   on task/teleport/recognition errors plus 7-day / 128 MiB automatic log & snapshot cleanup.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any, Callable

import cv2
import numpy as np

DEFAULT_RETENTION_DAYS = 7
DEFAULT_RETENTION_BYTES = 128 * 1024 * 1024  # 128 MiB


def default_app_data_dir() -> Path:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        import tempfile
        return Path(tempfile.gettempdir()) / "aptools_pytest_runtime"
    env = os.environ.get("APTOOLS_DATA_DIR")
    if env:
        return Path(env)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "com.aptools.desktop"


@dataclass(frozen=True)
class GuardStatus:
    state: str  # "running" | "paused" | "warning"
    paused_sec: float = 0.0
    reason: str = ""
    reobserve_required: bool = False


class ForegroundInterruptionGuard:
    """Unified pause/resume coordinator for focus loss and transient UI occlusions.

    Callers invoke ``check(...)`` at the top of a control tick.  When focus is lost or an
    unexpected overlay/loading occlusion is detected:
    - All held keys/mouse buttons are released immediately via ``backend.keyguard.release_all()``;
    - The guard waits until foreground focus is restored AND occlusion clears;
    - Returns ``reobserve_required=True`` on resume so the caller MUST fetch a brand-new frame
      before sending any input (never acting on stale pre-interruption frames).
    """

    def __init__(
        self,
        *,
        max_recoveries: int = 8,
        poll_sec: float = 0.08,
        clear_confirm_frames: int = 2,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.max_recoveries = max(1, int(max_recoveries))
        self.poll_sec = max(0.01, float(poll_sec))
        self.clear_confirm_frames = max(1, int(clear_confirm_frames))
        self.clock = clock
        self.sleep = sleep
        self.recovery_count = 0
        self.state = "running"
        self.last_reason = ""

    @staticmethod
    def _release_inputs(backend: Any) -> None:
        if backend is None:
            return
        kg = getattr(backend, "keyguard", None)
        if kg is not None and hasattr(kg, "release_all"):
            try:
                kg.release_all()
                return
            except Exception:
                pass
        if hasattr(backend, "emergency_stop"):
            try:
                backend.emergency_stop()
            except Exception:
                pass

    @staticmethod
    def _is_focused(backend: Any) -> bool:
        if backend is None:
            return True
        fn = getattr(backend, "is_foreground", None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return False
        return True

    def check(
        self,
        backend: Any,
        *,
        get_frame: Callable[[], Any] | None = None,
        is_occluded: Callable[[Any], str | None] | None = None,
        is_stopped: Callable[[], bool] | None = None,
        on_pause: Callable[[str], None] | None = None,
        on_resume: Callable[[float, str], None] | None = None,
        max_wait_sec: float | None = None,
    ) -> GuardStatus:
        """Check focus & optional transient occlusion; blocks until clear or stopped."""
        focus_ok = self._is_focused(backend)
        frame = get_frame() if (focus_ok and get_frame is not None and is_occluded is not None) else None
        occ_reason = is_occluded(frame) if (focus_ok and is_occluded is not None and frame is not None) else None
        if focus_ok and not occ_reason:
            self.state = "running"
            self.last_reason = ""
            return GuardStatus("running", 0.0, "", False)

        reason = "window_unfocused" if not focus_ok else str(occ_reason)
        self._release_inputs(backend)
        self.state = "paused" if not focus_ok else "warning"
        self.last_reason = reason
        if on_pause is not None:
            try:
                on_pause(reason)
            except Exception:
                pass

        started = self.clock()
        clear_streak = 0
        while True:
            if is_stopped is not None and is_stopped():
                return GuardStatus("paused", max(0.0, self.clock() - started), "stopped", True)
            if max_wait_sec is not None and (self.clock() - started) >= float(max_wait_sec):
                self.state = "warning"
                return GuardStatus("warning", max(0.0, self.clock() - started), f"timeout:{reason}", True)
            f_ok = self._is_focused(backend)
            o_reason = None
            if f_ok and get_frame is not None and is_occluded is not None:
                cur_frame = get_frame()
                if cur_frame is not None:
                    o_reason = is_occluded(cur_frame)
            if f_ok and not o_reason:
                clear_streak += 1
                if clear_streak >= self.clear_confirm_frames:
                    break
            else:
                clear_streak = 0
                self.state = "paused" if not f_ok else "warning"
            self.sleep(self.poll_sec)

        elapsed = max(0.0, self.clock() - started)
        self.recovery_count += 1
        self.state = "running"
        self.last_reason = ""
        if on_resume is not None:
            try:
                on_resume(elapsed, reason)
            except Exception:
                pass
        return GuardStatus("running", elapsed, reason, True)


def enforce_retention(
    directory: Path | str,
    *,
    max_age_days: int = DEFAULT_RETENTION_DAYS,
    max_bytes: int = DEFAULT_RETENTION_BYTES,
    extensions: tuple[str, ...] | None = None,
    protect_recent_sec: float = 0.0,
    min_keep_files: int = 0,
    now_ts: float | None = None,
) -> dict[str, int]:
    """Delete files older than ``max_age_days`` or exceeding ``max_bytes`` (oldest first).

    Never touches database files (``.db``, ``.sqlite*``), files within ``protect_recent_sec``,
    or the newest ``min_keep_files`` files so the latest full run logs are always 100% intact.
    """
    root = Path(directory)
    if not root.is_dir():
        return {"deleted": 0, "freed_bytes": 0}
    now = time.time() if now_ts is None else float(now_ts)
    cutoff = now - max(1, int(max_age_days)) * 86400.0
    recent_floor = now - max(0.0, float(protect_recent_sec)) if protect_recent_sec > 0 else float("inf")
    ext_set = {e.lower() for e in extensions} if extensions else None
    protected = {".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3"}

    entries: list[tuple[float, int, Path]] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        suf = path.suffix.lower()
        if suf in protected:
            continue
        if ext_set is not None and suf not in ext_set:
            continue
        try:
            st = path.stat()
            entries.append((st.st_mtime, st.st_size, path))
        except OSError:
            continue

    # Always protect the newest `min_keep_files` files (e.g. latest full run session logs)
    entries.sort(key=lambda item: item[0])
    protected_paths: set[Path] = set()
    if min_keep_files > 0 and entries:
        for _mt, _sz, p in entries[-int(min_keep_files):]:
            protected_paths.add(p)

    deleted = 0
    freed = 0
    kept: list[tuple[float, int, Path]] = []
    # Phase 1: age-based cleanup
    for mtime, size, path in entries:
        if path in protected_paths or (protect_recent_sec > 0 and mtime >= recent_floor):
            kept.append((mtime, size, path))
            continue
        if mtime < cutoff:
            try:
                path.unlink()
                deleted += 1
                freed += size
                continue
            except OSError:
                pass
        kept.append((mtime, size, path))

    # Phase 2: size-cap cleanup (oldest first, still respecting protected recent/min_keep files)
    kept.sort(key=lambda item: item[0])
    total_bytes = sum(item[1] for item in kept)
    for mtime, size, path in kept:
        if total_bytes <= max_bytes:
            break
        if path in protected_paths or (protect_recent_sec > 0 and mtime >= recent_floor):
            continue
        try:
            path.unlink()
            total_bytes -= size
            deleted += 1
            freed += size
        except OSError:
            continue

    # Prune empty date subdirectories
    for sub in sorted(root.rglob("*"), reverse=True):
        if sub.is_dir():
            try:
                if not any(sub.iterdir()):
                    sub.rmdir()
            except OSError:
                pass
    return {"deleted": deleted, "freed_bytes": freed}


def enforce_folder_retention(
    directory: Path | str,
    *,
    max_age_days: int = 3,
    max_bytes: int = 60 * 1024 * 1024,
    max_folders: int = 20,
    now_ts: float | None = None,
) -> dict[str, int]:
    """Delete whole oldest dump subfolders (e.g. automation_blackbox) by age, count, and total size."""
    root = Path(directory)
    if not root.is_dir():
        return {"deleted": 0, "freed_bytes": 0}
    now = time.time() if now_ts is None else float(now_ts)
    cutoff = now - max(1, int(max_age_days)) * 86400.0
    folders: list[tuple[float, int, Path]] = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            mtime = child.stat().st_mtime
            size = sum(f.stat().st_size for f in child.rglob("*") if f.is_file())
            folders.append((mtime, size, child))
        except OSError:
            continue

    deleted = 0
    freed = 0
    kept: list[tuple[float, int, Path]] = []
    for mtime, size, folder in folders:
        if mtime < cutoff:
            try:
                shutil.rmtree(folder, ignore_errors=True)
                deleted += 1
                freed += size
                continue
            except OSError:
                pass
        kept.append((mtime, size, folder))

    kept.sort(key=lambda item: item[0])
    total_bytes = sum(item[1] for item in kept)
    remaining = len(kept)
    for mtime, size, folder in kept:
        if remaining <= max_folders and total_bytes <= max_bytes:
            break
        try:
            shutil.rmtree(folder, ignore_errors=True)
            total_bytes -= size
            remaining -= 1
            deleted += 1
            freed += size
        except OSError:
            continue
    return {"deleted": deleted, "freed_bytes": freed}


class FailureScreenshotStore:
    """Captures annotated failure-scene JPEGs with automatic 7-day / 128 MiB retention."""

    def __init__(
        self,
        root_dir: Path | str | None = None,
        *,
        max_age_days: int = DEFAULT_RETENTION_DAYS,
        max_bytes: int = DEFAULT_RETENTION_BYTES,
        max_long_side: int = 1280,
        jpeg_quality: int = 82,
    ):
        self.root_dir = Path(root_dir) if root_dir is not None else (default_app_data_dir() / "failure_snapshots")
        self.max_age_days = max(1, int(max_age_days))
        self.max_bytes = max(1024 * 1024, int(max_bytes))
        self.max_long_side = max(480, int(max_long_side))
        self.jpeg_quality = max(50, min(95, int(jpeg_quality)))

    @staticmethod
    def _slug(text: str) -> str:
        clean = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(text or "unknown")).strip("_")
        return clean[:48] or "unknown"

    def save(
        self,
        frame_bgr: np.ndarray | None,
        task: str,
        reason: str,
        *,
        detail: str = "",
    ) -> Path | None:
        if frame_bgr is None or not isinstance(frame_bgr, np.ndarray) or frame_bgr.size == 0:
            return None
        try:
            img = frame_bgr
            h, w = img.shape[:2]
            long_side = max(h, w)
            if long_side > self.max_long_side:
                scale = self.max_long_side / float(long_side)
                img = cv2.resize(img, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                                 interpolation=cv2.INTER_AREA)
            else:
                img = img.copy()

            now = datetime.now()
            day_dir = self.root_dir / now.strftime("%Y-%m-%d")
            day_dir.mkdir(parents=True, exist_ok=True)
            stamp = now.strftime("%H%M%S")
            fname = f"{self._slug(task)}_{self._slug(reason)}_{stamp}.jpg"
            out_path = day_dir / fname
            if out_path.exists():
                out_path = day_dir / f"{self._slug(task)}_{self._slug(reason)}_{stamp}_{now.microsecond // 1000:03d}.jpg"

            # Add compact top-left ASCII diagnostic banner so screenshots are self-describing.
            banner = f"APtools FAIL | {self._slug(task)} | {self._slug(reason)} | {now:%Y-%m-%d %H:%M:%S}"
            if detail:
                banner += f" | {str(detail)[:60]}"
            cv2.rectangle(img, (0, 0), (min(img.shape[1], 760), 26), (18, 22, 32), -1)
            cv2.putText(img, banner.encode("ascii", "ignore").decode("ascii"), (8, 18),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.48, (90, 210, 255), 1, cv2.LINE_AA)

            ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality])
            if not ok:
                return None
            out_path.write_bytes(buf.tobytes())
            self.cleanup()
            return out_path
        except Exception:
            return None

    def cleanup(self) -> dict[str, int]:
        return enforce_retention(
            self.root_dir,
            max_age_days=self.max_age_days,
            max_bytes=self.max_bytes,
            extensions=(".jpg", ".jpeg", ".png"),
        )


def cleanup_runtime_storage(data_dir: Path | str | None = None) -> dict[str, dict[str, int]]:
    """Run startup & periodic retention cleanup across blackbox, screenshots, logs, diagnostics, and update caches."""
    root = Path(data_dir) if data_dir is not None else default_app_data_dir()
    return {
        "automation_blackbox": enforce_folder_retention(
            root / "automation_blackbox",
            max_age_days=3,
            max_bytes=60 * 1024 * 1024,
            max_folders=20,
        ),
        "failure_snapshots": enforce_retention(
            root / "failure_snapshots",
            max_age_days=DEFAULT_RETENTION_DAYS,
            max_bytes=64 * 1024 * 1024,
            extensions=(".jpg", ".jpeg", ".png"),
        ),
        "automation_logs": enforce_retention(
            root / "automation_logs",
            max_age_days=DEFAULT_RETENTION_DAYS,
            max_bytes=100 * 1024 * 1024,
            extensions=(".log", ".jsonl", ".txt"),
            protect_recent_sec=24 * 3600,
            min_keep_files=12,
        ),
        "diagnostics": enforce_retention(
            root / "diagnostics",
            max_age_days=DEFAULT_RETENTION_DAYS,
            max_bytes=50 * 1024 * 1024,
            extensions=(".zip", ".log", ".json", ".txt"),
        ),
        "updates": enforce_retention(
            root / "updates",
            max_age_days=3,
            max_bytes=120 * 1024 * 1024,
            extensions=(".zip", ".exe", ".msi", ".part", ".tmp"),
        ),
    }
