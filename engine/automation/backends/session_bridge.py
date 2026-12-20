"""Cross-session Named Pipe IPC bridge between the Python engine and Rust host.

The Rust ``session_mgr`` owns the pipe server; this client connects, pushes
status/checkpoint/PiP frames, and receives commands (emergency stop, takeover,
resume, FPS).  Emergency stop is dispatched directly on the reader thread so
the registered KeyGuard callback runs immediately (well under 100 ms), without
waiting for a task loop iteration.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import threading
import time
from typing import Any, Callable

PIPE_PREFIX = "\\\\.\\pipe\\"


class TransportError(RuntimeError):
    pass


class NamedPipeTransport:
    def __init__(self, pipe_name: str, *, connect_timeout: float = 5.0):
        self.pipe_name = pipe_name
        self.path = pipe_name if pipe_name.startswith("\\\\.\\pipe\\") else PIPE_PREFIX + pipe_name
        self.connect_timeout = connect_timeout
        self._fd: int | None = None
        self._write_lock = threading.Lock()

    def connect(self) -> None:
        deadline = time.monotonic() + max(0.1, self.connect_timeout)
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                self._fd = os.open(self.path, os.O_RDWR | getattr(os, "O_BINARY", 0))
                return
            except OSError as exc:
                last_error = exc
                time.sleep(0.05)
        raise TransportError(f"无法连接宿主通道: {last_error}")

    def read_chunk(self, timeout: float = 0.2) -> bytes | None:
        if self._fd is None:
            return None
        try:
            return os.read(self._fd, 65536)
        except OSError as exc:
            raise TransportError(str(exc)) from exc

    def write(self, data: bytes) -> None:
        if self._fd is None:
            raise TransportError("通道未连接")
        with self._write_lock:
            view = memoryview(data)
            while view:
                try:
                    written = os.write(self._fd, view)
                except OSError as exc:
                    raise TransportError(str(exc)) from exc
                if written <= 0:
                    raise TransportError("通道写入失败")
                view = view[written:]

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


class DuplexNamedPipeTransport:
    """Two unidirectional named pipes: worker→host events and host→worker commands.

    Windows serializes synchronous I/O on one pipe handle, so blocking reads and
    writes on the *same* handle deadlock (or starve). Separate upstream/downstream
    handles guarantee immediate emergency-stop command delivery.
    """

    def __init__(self, pipe_name: str, *, connect_timeout: float = 5.0):
        base = pipe_name if pipe_name.startswith("\\\\.\\pipe\\") else PIPE_PREFIX + pipe_name
        if base.endswith("-up") or base.endswith("-down"):
            base = base.rsplit("-", 1)[0]
        self.upstream = NamedPipeTransport(base + "-up", connect_timeout=connect_timeout)
        self.downstream = NamedPipeTransport(base + "-down", connect_timeout=connect_timeout)

    def connect(self) -> None:
        self.upstream.connect()
        try:
            self.downstream.connect()
        except Exception:
            self.upstream.close()
            raise

    def read_chunk(self, timeout: float = 0.2) -> bytes | None:
        return self.downstream.read_chunk(timeout)

    def write(self, data: bytes) -> None:
        self.upstream.write(data)

    def close_write(self) -> None:
        """Close only the worker->host write handle (safe while a read is pending)."""
        self.upstream.close()

    def close_read(self) -> None:
        self.downstream.close()

    def close(self) -> None:
        self.close_write()
        self.close_read()


class MemoryTransport:
    """In-process pair of byte queues for offline IPC tests."""

    def __init__(self):
        self.inbound: queue.Queue[bytes] = queue.Queue()
        self.outbound: queue.Queue[bytes] = queue.Queue()
        self.closed = False

    def connect(self) -> None:
        return None

    def read_chunk(self, timeout: float = 0.2) -> bytes | None:
        try:
            return self.inbound.get(timeout=timeout)
        except queue.Empty:
            return None

    def write(self, data: bytes) -> None:
        if self.closed:
            raise TransportError("closed")
        self.outbound.put(bytes(data))

    def close(self) -> None:
        self.closed = True


class SessionBridge:
    def __init__(
        self,
        *,
        pipe_name: str | None = None,
        transport: Any | None = None,
        socket_fd: int | None = None,
        config: dict | None = None,
        on_command: Callable[[dict], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        del socket_fd
        if transport is None:
            if not pipe_name:
                raise ValueError("需要 pipe_name 或 transport")
            connect_timeout = 5.0
            if config:
                connect_timeout = float(config.get("session", {}).get("pipe_connect_timeout_sec", connect_timeout))
                pip_cfg = config.get("session", {})
            else:
                pip_cfg = {}
            transport = DuplexNamedPipeTransport(pipe_name, connect_timeout=connect_timeout)
        else:
            pip_cfg = (config or {}).get("session", {})
        self.transport = transport
        self.config = config or {}
        self.clock = clock
        self._on_command = on_command
        self._callbacks: dict[str, list[Callable[[dict], None]]] = {}
        self._commands: queue.Queue[dict] = queue.Queue()
        self.emergency = threading.Event()
        self._pending: list[dict] = []
        self._reader: threading.Thread | None = None
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self._connected = False
        self._last_pip_ts = float("-inf")
        self.pip_max_fps = float(pip_cfg.get("pip_max_fps", 5.0))
        self.pip_quality = int(pip_cfg.get("pip_jpeg_quality", 60))
        self.command_latency_ms: dict[str, float] = {}
        self.bytes_sent = 0
        self.bytes_received = 0

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        self.transport.connect()
        self._connected = True
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_loop, name="automation-ipc", daemon=True)
        self._reader.start()

    def on(self, command: str, callback: Callable[[dict], None]) -> None:
        self._callbacks.setdefault(command, []).append(callback)

    def _read_loop(self) -> None:
        buffer = b""
        while not self._stop.is_set():
            try:
                chunk = self.transport.read_chunk(0.2)
            except Exception:
                break
            if chunk is None:
                continue
            if chunk == b"":
                break
            self.bytes_received += len(chunk)
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    message = json.loads(line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if isinstance(message, dict):
                    self._receive(message)
        self._connected = False
        if self._stop.is_set():
            close_read = getattr(self.transport, "close_read", None)
            if callable(close_read):
                try:
                    close_read()
                except Exception:
                    pass

    def _receive(self, message: dict) -> None:
        command = str(message.get("cmd") or message.get("command") or message.get("type") or "")
        received_at = self.clock()
        if command in ("emergency_stop", "stop_all", "estop"):
            # Highest priority: set the flag and notify callbacks before queueing/anything else.
            self.emergency.set()
            callbacks = list(self._callbacks.get("emergency_stop", ()))
            for callback in callbacks:
                try:
                    callback(message)
                except Exception:
                    continue
        elif command in ("clear_emergency",):
            self.emergency.clear()
        created = message.get("ts")
        if isinstance(created, (int, float)):
            self.command_latency_ms[command] = max(0.0, (received_at - created) * 1000.0)
        self._pending.append(message)
        self._commands.put(message)
        if self._on_command is not None:
            try:
                self._on_command(message)
            except Exception:
                pass
        for callback in self._callbacks.get(command, ()):
            if command not in ("emergency_stop", "stop_all", "estop"):
                try:
                    callback(message)
                except Exception:
                    pass

    def poll_command(self, timeout: float = 0.0) -> dict | None:
        try:
            return self._commands.get(timeout=max(0.0, timeout)) if timeout > 0 else self._commands.get_nowait()
        except queue.Empty:
            return None

    def wait_emergency(self, timeout: float | None = None) -> bool:
        return self.emergency.wait(timeout)

    def send(self, message: dict) -> bool:
        if not self._connected:
            return False
        payload = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                self.transport.write(payload)
            self.bytes_sent += len(payload)
            return True
        except Exception:
            self._connected = False
            return False

    def send_status(self, state: str, *, task: str = "", **fields: Any) -> bool:
        return self.send({"type": "status", "state": state, "task": task, "ts": time.time(), **fields})

    def send_checkpoint(self, task_id: str, task_name: str, step_index: int, total_steps: int, state: str, detail: str = "") -> bool:
        return self.send({"type": "checkpoint", "taskId": task_id, "taskName": task_name, "stepIndex": int(step_index),
                          "totalSteps": int(total_steps), "state": state, "detail": str(detail)[:4000], "ts": time.time()})

    def send_alert(self, kind: str, message: str = "", **fields: Any) -> bool:
        return self.send({"type": "alert", "kind": kind, "message": message, "ts": time.time(), **fields})

    def send_pip(self, jpeg: bytes | None, *, force: bool = False, width: int | None = None, height: int | None = None) -> bool:
        if not jpeg or not self._connected:
            return False
        now = self.clock()
        if not force and now - self._last_pip_ts < 1.0 / max(0.1, self.pip_max_fps):
            return False
        self._last_pip_ts = now
        return self.send({"type": "pip", "format": "jpeg", "data": base64.b64encode(jpeg).decode("ascii"),
                          "width": width, "height": height, "ts": time.time()})

    def close(self) -> None:
        self._stop.set()
        self._connected = False
        reader = self._reader
        if reader is not None and reader.is_alive() and threading.current_thread() is not reader:
            # Windows serializes synchronous I/O per pipe handle: closing a read handle
            # can block behind the reader thread. Close only the write direction first,
            # give the reader a short grace, and let the daemon thread close its own
            # read handle when the host disconnects (or on process exit).
            try:
                close_write = getattr(self.transport, "close_write", None)
                if callable(close_write):
                    close_write()
                else:
                    self.transport.close()
            except Exception:
                pass
            reader.join(timeout=0.25)
        else:
            try:
                self.transport.close()
            except Exception:
                pass
        self._reader = None
