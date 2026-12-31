"""One task's exclusive window lock, input arbitration, leases, retries and evidence."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable

ALGORITHM_VERSION = "round005-v2.0"
DETERMINISTIC_FAILURES = frozenset({
    "unknown_beacon", "region_mismatch", "unlocked", "not_unlocked", "invalid_target",
    "user_cancel", "target_mismatch", "button_tracking_only", "card_mismatch", "beacon_missing",
})


class WindowBusyError(RuntimeError):
    """Another task already owns this game window."""


class InputBlocked(RuntimeError):
    """An input arrived after pause/stop or from a non-owner."""


@dataclass(frozen=True)
class SessionStatus:
    session_id: str
    state: str
    reason: str
    next_step: str
    retry_count: int
    cancellation: bool


class ExplorationSession:
    _window_owners: dict[int, str] = {}
    _window_lock = threading.Lock()

    def __init__(self, session_id: str, task: str, *, window_id: int | None = None,
                 clock: Callable[[], float] = time.monotonic, evidence_path: Path | str | None = None,
                 budget_path: Path | str | None = None, lease_timeout_sec: float = 0.65,
                 start_watchdog: bool = True):
        self.session_id = str(session_id or f"{task}-session")
        self.task = str(task)
        self.window_id = int(window_id or 0)
        self.clock = clock
        self.algorithm = ALGORITHM_VERSION
        self.evidence_path = Path(evidence_path) if evidence_path else None
        self.budget_path = Path(budget_path) if budget_path else None
        self.lease_timeout_sec = float(lease_timeout_sec)
        self._raw_backend: Any | None = None
        self._owned_backend: SessionInputBackend | None = None
        self._owner: str | None = None
        self._priority = 0
        self._paused = False
        self._cancel = False
        self._state = "created"
        self._reason = ""
        self._next_step = ""
        self._attempt = 0
        self._last_touch = self.clock()
        self._last_release_at: float | None = None
        self._lock = threading.RLock()
        self._evidence_lock = threading.Lock()
        self.events: list[dict[str, Any]] = []
        self.trace: list[dict[str, Any]] = []
        self.budget: dict[str, int] = {}
        self.terminal = False
        self._stop_watchdog = threading.Event()
        self._watchdog: threading.Thread | None = None
        if self.budget_path is not None:
            self._load_budget()
        if self.window_id:
            with self._window_lock:
                holder = self._window_owners.get(self.window_id)
                if holder is not None and holder != self.session_id:
                    raise WindowBusyError("同一游戏窗口已有任务在运行，请先停止原任务")
                self._window_owners[self.window_id] = self.session_id
        self._watchdog_enabled = bool(start_watchdog)

    # -- window / ownership ---------------------------------------------
    def bind_input(self, backend: Any, *, owner: str = "task", priority: int = 0) -> "SessionInputBackend":
        with self._lock:
            if self._raw_backend is not None and self._raw_backend is not backend:
                raise InputBlocked("每个任务只能绑定一个输入控制者")
            self._raw_backend = backend
            self._owner = owner
            self._priority = int(priority)
            if self._owned_backend is None:
                self._owned_backend = SessionInputBackend(self, backend)
            self._last_touch = self.clock()
            if self._watchdog_enabled and self._watchdog is None:
                self._watchdog = threading.Thread(target=self._lease_loop, name="input-lease", daemon=True)
                self._watchdog.start()
            return self._owned_backend

    @property
    def backend(self) -> "SessionInputBackend | None":
        return self._owned_backend

    def claim_owner(self, owner: str, priority: int) -> bool:
        with self._lock:
            if self._owner is None or int(priority) > self._priority:
                self._owner, self._priority = owner, int(priority)
                return True
            return owner == self._owner

    def release_owner(self, owner: str) -> None:
        with self._lock:
            if self._owner == owner:
                self._owner = None
                self._priority = 0

    def before_input(self, operation: str, *, release: bool = False, owner: str | None = None) -> None:
        with self._lock:
            if release:
                return
            if self._cancel:
                raise InputBlocked("任务已停止，禁止输入")
            if self._paused:
                raise InputBlocked("任务已暂停，禁止输入")
            if owner is not None and self._owner is not None and owner != self._owner:
                raise InputBlocked("输入控制权已转移")
            self._last_touch = self.clock()

    def touch(self) -> None:
        self._last_touch = self.clock()

    def _lease_loop(self) -> None:
        # Independent of capture/positioning: a stuck frame source still expires movement keys.
        while not self._stop_watchdog.wait(0.045):
            try:
                self.check_lease(self.clock())
            except Exception:
                pass

    def check_lease(self, now: float | None = None) -> bool:
        now = self.clock() if now is None else float(now)
        with self._lock:
            backend = self._raw_backend
            if backend is None or self._cancel or self._paused:
                return False
            guard = getattr(backend, "keyguard", None)
            if guard is None or guard.empty:
                return False
            if now - self._last_touch > self.lease_timeout_sec:
                self._release_locked("lease_timeout")
                return True
            return False

    def _release_locked(self, reason: str) -> int:
        released = 0
        if self._raw_backend is not None:
            try:
                released = int(self._raw_backend.emergency_stop())
            except Exception:
                released = 0
        self._last_release_at = self.clock()
        self.record_event(self._state, "input_release", outcome=reason, decision={"released": released})
        return released

    def release_all(self, reason: str = "manual") -> int:
        with self._lock:
            return self._release_locked(reason)

    def pause(self, reason: str = "paused") -> int:
        with self._lock:
            self._paused = True
            self._set_status("paused", reason, "确认现场后再继续")
            released = self._release_locked(reason)
            self._clear_pending()
            return released

    def resume(self) -> None:
        with self._lock:
            if self._cancel:
                raise InputBlocked("任务已停止，不能继续")
            self._paused = False
            self._last_touch = self.clock()
            self._set_status("running", "", "")

    def fail(self, reason: str, next_step: str = "请检查游戏窗口与所选起点") -> None:
        with self._lock:
            self._cancel = True
            self.terminal = True
            self._set_status("failed", reason, next_step)
            self._release_locked(reason)
            self._clear_pending()

    def cancel(self, reason: str = "user_stop") -> int:
        with self._lock:
            self._cancel = True
            self.terminal = True
            self._set_status("cancelled", reason, "已释放按键，可重新开始任务")
            return self._release_locked(reason)

    def _clear_pending(self) -> None:
        # Subclasses/tasks can clear their own observation caches; incrementing attempt invalidates old results.
        self._attempt += 1

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def cancelled(self) -> bool:
        return self._cancel

    @property
    def last_release_at(self) -> float | None:
        return self._last_release_at

    def status(self) -> SessionStatus:
        return SessionStatus(self.session_id, self._state, self._reason, self._next_step,
                             self.retry_count(), self._cancel)

    def retry_count(self) -> int:
        return sum(self.budget.values())

    # -- retry budget (persisted across states / host restart) -----------
    def _load_budget(self) -> None:
        if self.budget_path is None:
            return
        try:
            data = json.loads(self.budget_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.budget = {str(k): int(v) for k, v in data.items()}
        except (OSError, ValueError, TypeError):
            self.budget = {}

    def _save_budget(self) -> None:
        if self.budget_path is None:
            return
        try:
            self.budget_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.budget_path.with_suffix(self.budget_path.suffix + ".tmp")
            tmp.write_text(json.dumps(self.budget, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            tmp.replace(self.budget_path)
        except OSError:
            pass

    def consume_retry(self, key: str, limit: int, *, deterministic: bool = False) -> bool:
        with self._lock:
            if deterministic:
                self.terminal = True
                return False
            used = int(self.budget.get(key, 0))
            if used >= max(0, int(limit)):
                self.terminal = True
                return False
            self.budget[key] = used + 1
            self._save_budget()
            return True

    def reset_retry(self, key: str) -> None:
        """A successful attempt ends the current failed-retry sequence for this key."""
        with self._lock:
            if self.budget.get(key, 0):
                self.budget[key] = 0
                self._save_budget()

    def is_deterministic_failure(self, reason: str) -> bool:
        return reason in DETERMINISTIC_FAILURES

    # -- evidence / status ----------------------------------------------
    def _set_status(self, state: str, reason: str, next_step: str) -> None:
        self._state, self._reason, self._next_step = state, reason, next_step
        self.record_event(state, "state", outcome=reason, decision={"next_step": next_step})

    def record_event(self, state: str, event: str, *, seq: int | None = None, observation: dict | None = None,
                     decision: dict | None = None, outcome: str = "") -> dict[str, Any]:
        record = {
            "session_id": self.session_id, "task": self.task, "algorithm": self.algorithm,
            "attempt": self._attempt, "seq": seq, "state": state, "event": event,
            "observation": dict(observation or {}), "decision": dict(decision or {}),
            "outcome": str(outcome), "ts": self.clock(),
        }
        with self._evidence_lock:
            self.events.append(record)
            self.events = self.events[-2000:]
            if self.evidence_path is not None:
                try:
                    self.evidence_path.parent.mkdir(parents=True, exist_ok=True)
                    with self.evidence_path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                except OSError:
                    pass
        return record

    def trace_decision(self, record: dict[str, Any]) -> None:
        with self._lock:
            self.trace.append(dict(record))
            self.trace = self.trace[-5000:]

    @staticmethod
    def is_fresh_frame(frame: Any, now: float, *, last_seq: int = -1, max_age_sec: float = 0.13) -> bool:
        if frame is None:
            return False
        seq = int(getattr(frame, "seq", -1))
        if seq <= int(last_seq):
            return False
        ts = float(getattr(frame, "ts", float("-inf")))
        if ts <= 0 or ts > now + 0.05:
            return False
        return now - ts <= float(max_age_sec)

    def close(self) -> None:
        with self._lock:
            self._release_locked("session_close")
            self._stop_watchdog.set()
            if self._owned_backend is not None:
                try:
                    self._owned_backend.close()
                except Exception:
                    pass
            if self.window_id:
                with self._window_lock:
                    if self._window_owners.get(self.window_id) == self.session_id:
                        self._window_owners.pop(self.window_id, None)
            self._owner = None
            self._state = "closed"


class SessionInputBackend:
    """Guarded facade: all task/controller input passes through one session owner."""

    def __init__(self, session: ExplorationSession, backend: Any):
        self.session = session
        self.raw = backend

    @property
    def keyguard(self) -> Any:
        return self.raw.keyguard

    def set_target_hwnd(self, hwnd: int | None) -> None:
        self.raw.set_target_hwnd(hwnd)

    def key_down(self, name: str) -> None:
        self.session.before_input("key_down")
        self.raw.key_down(name)
        self.session.touch()

    def key_up(self, name: str) -> None:
        self.session.before_input("key_up", release=True)
        self.raw.key_up(name)
        self.session.touch()

    def tap_key(self, name: str, hold: float | None = None) -> None:
        self.session.before_input("tap_key")
        self.raw.tap_key(name, hold=hold)
        self.session.touch()

    def mouse_down(self, button: str = "left") -> None:
        self.session.before_input("mouse_down")
        self.raw.mouse_down(button)
        self.session.touch()

    def mouse_up(self, button: str = "left") -> None:
        self.session.before_input("mouse_up", release=True)
        self.raw.mouse_up(button)
        self.session.touch()

    def click(self, button: str = "left", hold: float | None = None, x: int | None = None, y: int | None = None) -> None:
        self.session.before_input("click")
        self.raw.click(button, hold=hold, x=x, y=y)
        self.session.touch()

    def click_normalized(self, x: float, y: float, button: str = "left", hold: float | None = None) -> None:
        self.session.before_input("click_normalized")
        self.raw.click_normalized(x, y, button=button, hold=hold)
        self.session.touch()

    def move_rel(self, dx: float, dy: float = 0.0) -> None:
        self.session.before_input("move_rel")
        self.raw.move_rel(dx, dy)
        self.session.touch()

    def mouse_wheel(self, delta: int) -> None:
        self.session.before_input("mouse_wheel")
        self.raw.mouse_wheel(delta)
        self.session.touch()

    mouse_move_rel = move_rel

    def mouse_move_abs(self, x: int, y: int) -> None:
        self.session.before_input("mouse_move_abs")
        self.raw.mouse_move_abs(x, y)
        self.session.touch()

    def touch_lease(self) -> None:
        self.session.touch()

    def release_os_modifiers(self) -> int:
        fn = getattr(self.raw, "release_os_modifiers", None)
        if callable(fn):
            return int(fn() or 0)
        return 0

    def reactivate_window(self) -> bool:
        fn = getattr(self.raw, "reactivate_window", None)
        if callable(fn):
            return bool(fn())
        return True

    def emergency_stop(self) -> int:
        return self.session.release_all("emergency_stop")

    release_all = emergency_stop

    def close(self) -> None:
        try:
            self.session.release_all("close")
        finally:
            self.raw.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.raw, name)
