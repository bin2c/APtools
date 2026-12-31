"""Single-point capture frame bus with a five-second compressed black-box ring.

One capture produces one immutable :class:`Frame` shared by every perception
consumer (locator, star marker, combat HUD, OCR).  The latest frame lives in
memory; the black-box ring stores JPEG thumbnails so a five-second window does
not consume gigabytes of RAM.  On a task exception or stall the ring and the
state stack are written to disk for offline replay.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Protocol

import cv2
import numpy as np

from ..core.config_schema import default_store


@dataclass(frozen=True)
class Frame:
    seq: int
    ts: float
    wall: float
    image: np.ndarray
    source: str = "capture"
    capture_ms: float = 0.0

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])


def freeze_frame(image: np.ndarray) -> np.ndarray:
    """Mark a freshly copied image read-only so consumers cannot corrupt sharing."""
    if image.flags.writeable:
        image.setflags(write=False)
    return image


class FrameSource(Protocol):
    def start(self) -> None: ...
    def grab(self, timeout: float = 1.0) -> Frame | None: ...
    def close(self) -> None: ...


@dataclass
class _RingEntry:
    seq: int
    ts: float
    wall: float
    jpeg: bytes
    width: int
    height: int


class RingBuffer:
    """Time + size bounded ring of compressed frames (default 5 seconds)."""

    def __init__(
        self,
        *,
        window_seconds: float = 5.0,
        max_fps: float = 10.0,
        max_long_side: int = 960,
        jpeg_quality: int = 70,
        max_bytes: int = 64 * 1024 * 1024,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.window_seconds = float(window_seconds)
        self.max_fps = float(max_fps)
        self.max_long_side = int(max_long_side)
        self.jpeg_quality = int(jpeg_quality)
        self.max_bytes = int(max_bytes)
        self.clock = clock
        self._entries: deque[_RingEntry] = deque()
        self._bytes = 0
        self._last_encode_ts = float("-inf")
        self._lock = threading.Lock()
        self.dropped = 0

    def _encode(self, frame: Frame) -> _RingEntry | None:
        image = frame.image
        h, w = image.shape[:2]
        long_side = max(h, w)
        if long_side > self.max_long_side:
            scale = self.max_long_side / float(long_side)
            image = cv2.resize(image, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality])
        if not ok:
            return None
        return _RingEntry(frame.seq, frame.ts, frame.wall, encoded.tobytes(), int(image.shape[1]), int(image.shape[0]))

    def append(self, frame: Frame) -> bool:
        now = self.clock()
        with self._lock:
            if self.max_fps > 0 and now - self._last_encode_ts < 1.0 / self.max_fps:
                return False
            self._last_encode_ts = now
            entry = self._encode(frame)
            if entry is None:
                return False
            self._entries.append(entry)
            self._bytes += len(entry.jpeg)
            cutoff = now - self.window_seconds
            while self._entries and (self._entries[0].ts < cutoff or self._bytes > self.max_bytes):
                old = self._entries.popleft()
                self._bytes -= len(old.jpeg)
                if old.ts >= cutoff:
                    self.dropped += 1
            return True

    def entries(self, start_ts: float | None = None, end_ts: float | None = None) -> list[_RingEntry]:
        with self._lock:
            out = []
            for entry in self._entries:
                if start_ts is not None and entry.ts < start_ts:
                    continue
                if end_ts is not None and entry.ts > end_ts:
                    continue
                out.append(entry)
            return out

    def prune(self, now: float | None = None) -> None:
        cutoff = (self.clock() if now is None else now) - self.window_seconds
        with self._lock:
            while self._entries and self._entries[0].ts < cutoff:
                old = self._entries.popleft()
                self._bytes -= len(old.jpeg)

    @property
    def bytes_used(self) -> int:
        with self._lock:
            return self._bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0


def decode_entry(entry: _RingEntry) -> np.ndarray | None:
    return cv2.imdecode(np.frombuffer(entry.jpeg, np.uint8), cv2.IMREAD_COLOR)


class BlackBox:
    """Writes ring frames + post-trigger frames + state stack to a folder."""

    def __init__(self, ring: RingBuffer, dump_root: Path | str, *, after_seconds: float = 0.5, clock: Callable[[], float] = time.monotonic, state_provider: Callable[[], list[str]] | None = None):
        self.ring = ring
        self.dump_root = Path(dump_root)
        self.after_seconds = max(0.0, float(after_seconds))
        self.clock = clock
        self.state_provider = state_provider
        self._lock = threading.Lock()
        self._pending: dict | None = None
        self._after: list[_RingEntry] = []
        self._last_after_ts = float("-inf")
        self.dumps: list[Path] = []

    def _state_stack(self) -> list[str]:
        if self.state_provider is None:
            return []
        try:
            return list(self.state_provider())
        except Exception:
            return []

    def on_frame(self, frame: Frame) -> None:
        finalize: dict | None = None
        with self._lock:
            pending = self._pending
            if pending is None:
                return
            if frame.ts - pending["trigger_ts"] < 0 and pending.get("immediate"):
                return
            if frame.ts - pending["trigger_ts"] > self.after_seconds:
                finalize = pending
                self._pending = None
            elif pending and not pending.get("immediate"):
                entry = self.ring._encode(frame)
                if entry is not None:
                    self._after.append(entry)
                if frame.ts - pending["trigger_ts"] >= self.after_seconds:
                    finalize = pending
                    self._pending = None
        if finalize is not None:
            self._write(finalize, list(self._after))
            self._after.clear()

    def trigger(self, reason: str, extra: dict[str, Any] | None = None, *, immediate: bool = False) -> None:
        """Start a black-box capture: ring + next ``after_seconds`` frames."""
        with self._lock:
            existing = self._pending
            if existing is not None:
                if not existing.get("immediate") and immediate and existing["trigger_ts"] != self.clock():
                    # An earlier delayed dump is still flushed immediately before replacing it.
                    self._write(existing, list(self._after))
                elif existing.get("immediate"):
                    return
            self._after.clear()
            self._pending = {
                "reason": str(reason)[:120],
                "extra": dict(extra or {}),
                "trigger_ts": self.clock(),
                "immediate": immediate,
            }
            pending = dict(self._pending)
        if immediate or self.after_seconds <= 0:
            with self._lock:
                current = self._pending
                if current is not None and current["trigger_ts"] == pending["trigger_ts"]:
                    self._pending = None
                    after = list(self._after)
                    self._after.clear()
                else:
                    after = []
            self._write(pending, after)

    def flush(self) -> None:
        with self._lock:
            pending, self._pending = self._pending, None
            after = list(self._after)
            self._after.clear()
        if pending is not None:
            self._write(pending, after)

    def _write(self, pending: dict, after: list[_RingEntry]) -> Path | None:
        try:
            now = self.clock()
            trigger_ts = pending["trigger_ts"]
            ring_entries = self.ring.entries(start_ts=now - self.ring.window_seconds - max(0.0, now - trigger_ts), end_ts=trigger_ts + 1e-6)
            if not ring_entries:
                ring_entries = self.ring.entries()
            safe_reason = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in pending["reason"])[:40] or "dump"
            folder = self.dump_root / f"{time.strftime('%Y%m%d_%H%M%S')}_{safe_reason}_{int(time.time() * 1000) % 1000:03d}"
            folder.mkdir(parents=True, exist_ok=True)
            frames_meta = []
            for prefix, entries in (("ring", ring_entries), ("after", after)):
                for index, entry in enumerate(entries):
                    name = f"{prefix}_{index:04d}.jpg"
                    (folder / name).write_bytes(entry.jpeg)
                    frames_meta.append({"file": name, "seq": entry.seq, "ts": round(entry.ts, 3), "wall": round(entry.wall, 3), "width": entry.width, "height": entry.height})
            manifest = {
                "reason": pending["reason"],
                "createdAt": time.time(),
                "triggerTs": trigger_ts,
                "durationBeforeSec": round(trigger_ts - ring_entries[0].ts, 3) if ring_entries else 0.0,
                "frames": frames_meta,
                "stateStack": self._state_stack(),
                "extra": pending.get("extra", {}),
            }
            (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            self.dumps.append(folder)
            if len(self.dumps) > 50:
                del self.dumps[: len(self.dumps) - 50]
            try:
                from ..core.runtime_guard import enforce_folder_retention
                enforce_folder_retention(self.dump_root, max_age_days=3, max_bytes=60 * 1024 * 1024, max_folders=20)
            except Exception:
                pass
            return folder
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Frame sources
# ---------------------------------------------------------------------------
class SyntheticFrameSource:
    """Deterministic source used by offline tests and replay."""

    def __init__(self, frames: list[np.ndarray] | Callable[[int], np.ndarray | None], *, interval: float = 0.0, clock: Callable[[], float] = time.monotonic):
        self._frames = frames if callable(frames) else list(frames)
        self._index = 0
        self.interval = interval
        self.clock = clock
        self._last = float("-inf")

    def start(self) -> None:
        return None

    def grab(self, timeout: float = 1.0) -> Frame | None:
        if self.interval > 0:
            wait = self._last + self.interval - self.clock()
            if wait > 0:
                time.sleep(min(wait, max(0.0, timeout)))
        self._last = self.clock()
        if callable(self._frames):
            image = self._frames(self._index)
        else:
            image = self._frames[self._index % len(self._frames)] if self._frames else None
        self._index += 1
        if image is None:
            return None
        return Frame(seq=self._index - 1, ts=self.clock(), wall=time.time(), image=image, source="synthetic")

    def close(self) -> None:
        return None


class ReplayFrameSource:
    """Replays offline frames/screenshots in lexical order for deterministic tests."""

    def __init__(self, frames: list[np.ndarray] | Path | str, *, loop: bool = True, clock: Callable[[], float] = time.monotonic):
        loaded = []
        if isinstance(frames, (str, Path)):
            folder = Path(frames)
            frames = sorted([p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")])
        if frames and isinstance(frames[0], (str, Path)):
            for path in frames:
                image = cv2.imdecode(np.frombuffer(Path(path).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                if image is not None:
                    loaded.append(image)
            frames = loaded
        self.frames = list(frames)
        self.loop = loop
        self.clock = clock
        self._index = 0
        self._exhausted = False

    def start(self) -> None:
        return None

    def grab(self, timeout: float = 1.0) -> Frame | None:
        if not self.frames or (self._exhausted and not self.loop):
            return None
        if self._index >= len(self.frames):
            if self.loop:
                self._index = 0
            else:
                self._exhausted = True
                return None
        image = self.frames[self._index].copy()
        self._index += 1
        freeze_frame(image)
        return Frame(seq=self._index, ts=self.clock(), wall=time.time(), image=image, source="replay")

    def close(self) -> None:
        return None


class WgcFrameSource:
    """Windows Graphics Capture source (works for occluded windows in most cases)."""

    def __init__(self, hwnd: int, *, clock: Callable[[], float] = time.monotonic, max_fps: float = 60.0):
        self.hwnd = int(hwnd)
        self.clock = clock
        self.max_fps = max_fps
        try:
            from engine.game_view import GameLayout
        except ImportError:
            from game_view import GameLayout
        self.layout = GameLayout()
        self._frame: Frame | None = None
        self._cond = threading.Condition()
        self._control = None
        self._seq = 0
        self._started = False
        self.error: str | None = None
        self._last_emit = float("-inf")

    def start(self) -> None:
        if self._started:
            return
        try:
            from wgc_compat import crop_client_area, start_wgc_capture
        except ImportError:  # imported as engine.automation.* with the repo root on sys.path
            from engine.wgc_compat import crop_client_area, start_wgc_capture

        source = self

        def on_frame_arrived(frame, control):
            started = time.perf_counter()
            now = source.clock()
            if now - source._last_emit < 1.0 / max(1.0, source.max_fps):
                return
            source._last_emit = now
            raw = frame.frame_buffer
            if raw is None or raw.size == 0:
                return
            bgr = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR) if raw.shape[2] == 4 else raw.copy()
            cropped = crop_client_area(source.hwnd, bgr)
            if cropped is not None:
                bgr = cropped
            bgr = source.layout.crop(bgr)
            freeze_frame(bgr)
            source._seq += 1
            item = Frame(seq=source._seq, ts=source.clock(), wall=time.time(), image=bgr, source=getattr(source._control, "capture_method", "WGC").lower(), capture_ms=(time.perf_counter() - started) * 1000.0)
            with source._cond:
                source._frame = item
                source._cond.notify_all()

        def on_closed():
            with source._cond:
                source._cond.notify_all()

        try:
            self._control = start_wgc_capture(
                self.hwnd,
                on_frame_arrived=on_frame_arrived,
                on_closed=on_closed,
                allow_gdi_fallback=True,
                gdi_fps=min(30.0, max(10.0, float(self.max_fps))),
                first_frame_timeout=1.6,
            )
            self._started = True
        except Exception as exc:
            self.error = str(exc)
            raise

    def grab(self, timeout: float = 1.0) -> Frame | None:
        with self._cond:
            if self._frame is None:
                self._cond.wait(max(0.001, timeout))
            return self._frame

    def wait_next(self, after_seq: int, timeout: float = 1.0) -> Frame | None:
        deadline = self.clock() + max(0.0, timeout)
        with self._cond:
            while True:
                frame = self._frame
                if frame is not None and frame.seq > after_seq:
                    return frame
                remaining = deadline - self.clock()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)

    @property
    def latest(self) -> Frame | None:
        return self._frame

    def close(self) -> None:
        control, self._control = self._control, None
        if control is not None:
            try:
                control.stop()
            except Exception:
                pass
        self._started = False

    def rebind_hwnd(self, new_hwnd: int) -> None:
        """Close the current capture session and attach WGC/GDI to a restarted game window."""
        self.close()
        with self._cond:
            self._frame = None
            self._seq = 0
            self._last_emit = float("-inf")
        self.hwnd = int(new_hwnd)
        self.start()


# ---------------------------------------------------------------------------
# CaptureHub
# ---------------------------------------------------------------------------
class CaptureHub:
    """Single capture thread, shared latest frame, black-box ring and stats."""

    def __init__(
        self,
        source: FrameSource,
        *,
        ring: RingBuffer | None = None,
        blackbox_dir: Path | str | None = None,
        config: dict | None = None,
        clock: Callable[[], float] = time.monotonic,
        target_fps: float | None = None,
        state_provider: Callable[[], list[str]] | None = None,
    ):
        core = (config or default_store().load("core"))["capture"]
        self.source = source
        self.clock = clock
        self.ring = ring or RingBuffer(
            window_seconds=core["ring_seconds"],
            max_fps=core["ring_fps"],
            max_long_side=core["ring_max_long_side"],
            jpeg_quality=core["ring_jpeg_quality"],
            max_bytes=core["max_ring_bytes"],
            clock=clock,
        )
        self.blackbox = BlackBox(self.ring, blackbox_dir or (Path.cwd() / "logs" / "blackbox"), after_seconds=core["blackbox_after_sec"], clock=clock, state_provider=state_provider)
        self.target_fps = float(target_fps if target_fps is not None else core["foreground_fps"])
        self.background_fps = int(core["background_fps"])
        self.foreground_fps = int(core["foreground_fps"])
        self.capture_timeout = float(core["capture_timeout_sec"])
        self._latest: Frame | None = None
        self._cond = threading.Condition()
        self._seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._listeners: list[Callable[[Frame], None]] = []
        self._lock = threading.RLock()
        self.total_frames = 0
        self.published_frames = 0
        self.duplicate_grabs = 0
        self._last_source_key: tuple | None = None
        self._last_duplicate = False
        self.grab_ms: deque[float] = deque(maxlen=300)
        self.capture_ms: deque[float] = deque(maxlen=300)
        self.publish_times: deque[float] = deque(maxlen=120)
        self.last_error: str | None = None
        self.stalled_dumps = 0

    # -- lifecycle -------------------------------------------------------
    def add_listener(self, callback: Callable[[Frame], None]) -> None:
        with self._lock:
            self._listeners.append(callback)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self.source.start()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="automation-capture", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            began = self.clock()
            try:
                frame = self.capture_once()
            except Exception as exc:
                self.last_error = str(exc)
                self.trigger_blackbox("capture_exception", {"error": self.last_error})
                self._stop.wait(0.2)
                continue
            interval = 1.0 / max(1.0, self.target_fps)
            elapsed = self.clock() - began
            if frame is None and not self._last_duplicate:
                # A dead/stalled capture is a black-box event; avoid flooding dumps.
                # Repeated pulls of the same push-source frame are not a stall.
                if self.clock() - getattr(self, "_last_stall_dump", float("-inf")) > 5.0:
                    self._last_stall_dump = self.clock()
                    self.stalled_dumps += 1
                    self.trigger_blackbox("capture_stalled", {"timeout_sec": self.capture_timeout})
            self._stop.wait(max(0.001, interval - elapsed))

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=2.0)
        try:
            self.source.close()
        finally:
            self.blackbox.flush()
            with self._cond:
                self._cond.notify_all()

    close = stop

    def set_target_fps(self, fps: float) -> None:
        self.target_fps = max(1.0, min(120.0, float(fps)))

    def set_background_energy_mode(self, enabled: bool) -> None:
        """Dynamic frame limiting: 15 fps in background, up to 30 fps on demand."""
        self.set_target_fps(self.background_fps if enabled else self.foreground_fps)

    def rebind_hwnd(self, new_hwnd: int) -> bool:
        """Hot-rebind the underlying frame source to a newly launched game HWND."""
        rebind = getattr(self.source, "rebind_hwnd", None)
        if not callable(rebind):
            return False
        with self._lock:
            self._last_source_key = None
            self._latest = None
        rebind(int(new_hwnd))
        with self._cond:
            self._cond.notify_all()
        return True

    # -- capture ---------------------------------------------------------
    def capture_once(self) -> Frame | None:
        began = time.perf_counter()
        raw = self.source.grab(timeout=self.capture_timeout)
        elapsed_ms = (time.perf_counter() - began) * 1000.0
        self.grab_ms.append(elapsed_ms)
        self._last_duplicate = False
        if raw is None:
            return None
        if raw.image.flags.writeable:
            freeze_frame(raw.image)
        with self._lock:
            source_key = (raw.source, raw.seq, raw.ts)
            if source_key == self._last_source_key:
                # WGC push sources keep returning the same frame object between callbacks.
                # Never re-publish it as a new sequence: two-frame star confirmation must see
                # two genuinely captured frames, not the same stalled frame twice.
                self._last_duplicate = True
                self.duplicate_grabs += 1
                return None
            self._last_source_key = source_key
            self._seq += 1
            frame = Frame(seq=self._seq, ts=raw.ts if raw.ts else self.clock(), wall=raw.wall or time.time(), image=raw.image, source=raw.source, capture_ms=raw.capture_ms or elapsed_ms)
            self.published_frames += 1
            self.total_frames += 1
            self.capture_ms.append(frame.capture_ms)
            self._latest = frame
            self.publish_times.append(self.clock())
            listeners = list(self._listeners)
        self.ring.append(frame)
        self.blackbox.on_frame(frame)
        with self._cond:
            self._cond.notify_all()
        for listener in listeners:
            try:
                listener(frame)
            except Exception as exc:
                self.trigger_blackbox("listener_exception", {"error": str(exc)})
        return frame

    def latest(self) -> Frame | None:
        with self._lock:
            return self._latest

    @property
    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def wait_next(self, after_seq: int, timeout: float | None = None) -> Frame | None:
        deadline = self.clock() + (self.capture_timeout if timeout is None else timeout)
        with self._cond:
            while True:
                frame = self._latest
                if frame is not None and frame.seq > after_seq:
                    return frame
                remaining = deadline - self.clock()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)

    # -- metrics ---------------------------------------------------------
    def _percentile(self, values: deque[float], q: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * q))))
        return ordered[index]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            times = list(self.publish_times)
            grabs = list(self.grab_ms)
            caps = list(self.capture_ms)
        fps = 0.0
        if len(times) >= 2 and times[-1] > times[0]:
            fps = (len(times) - 1) / (times[-1] - times[0])
        return {
            "frames": self.published_frames,
            "fps": round(fps, 2),
            "grab_ms_p50": round(self._percentile(deque(grabs), 0.5), 3),
            "grab_ms_p95": round(self._percentile(deque(grabs), 0.95), 3),
            "grab_ms_max": round(max(grabs), 3) if grabs else 0.0,
            "capture_ms_p50": round(self._percentile(deque(caps), 0.5), 3),
            "capture_ms_p95": round(self._percentile(deque(caps), 0.95), 3),
            "target_fps": self.target_fps,
            "ring_frames": len(self.ring),
            "ring_bytes": self.ring.bytes_used,
            "stalled_dumps": self.stalled_dumps,
            "last_error": self.last_error,
        }

    def latest_jpeg(self, *, max_long_side: int = 640, quality: int = 60) -> bytes | None:
        frame = self.latest()
        if frame is None:
            return None
        image = frame.image
        h, w = image.shape[:2]
        if max(h, w) > max_long_side:
            scale = max_long_side / float(max(h, w))
            image = cv2.resize(image, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        return encoded.tobytes() if ok else None

    # -- black box -------------------------------------------------------
    def trigger_blackbox(self, reason: str, extra: dict[str, Any] | None = None, *, immediate: bool = False) -> None:
        self.blackbox.trigger(reason, extra, immediate=immediate)

    def dump_blackbox(self, reason: str, extra: dict[str, Any] | None = None) -> None:
        self.blackbox.trigger(reason, extra, immediate=True)

    def guard(self, reason: str, extra: dict[str, Any] | None = None):
        hub = self

        class _Guard:
            def __enter__(self):
                return hub

            def __exit__(self, exc_type, exc, tb):
                if exc is not None:
                    hub.dump_blackbox(reason, {"error": str(exc), **(extra or {})})
                return False

        return _Guard()
