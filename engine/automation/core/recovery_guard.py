"""Bounded failure classification and circuit breaker for automation tasks.

Prevents retry storms (e.g. repeatedly reopening the map thousands of times on
the same broken state) while allowing limited recovery back to a known safe
anchor for transient UI / navigation glitches.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DETERMINISTIC_REASONS = frozenset({
    "unknown_beacon",
    "region_mismatch",
    "unlocked",
    "not_unlocked",
    "invalid_target",
    "user_cancel",
    "stopped",
    "emergency_stop",
    "target_mismatch",
    "button_tracking_only",
    "card_mismatch",
    "beacon_missing",
    "landing_region_mismatch",
    "invalid_queue",
})

RECOVERABLE_UI_REASONS = frozenset({
    "map_open_timeout",
    "map_transform_low_confidence",
    "drag_ineffective",
    "panel_timeout",
    "button_not_confirmed",
    "dialog_confirm_not_found",
    "loading_timeout",
    "landing_timeout",
    "landing_unconfirmed",
    "beacon_not_found",
    "icon_not_confirmed",
    "marker_editor",
})

RECOVERABLE_NAV_REASONS = frozenset({
    "no_progress",
    "locator_lost",
    "stale_frame",
    "landing_too_far",
    "leg_timeout",
    "mount_not_confirmed",
    "dismount_not_confirmed",
})


@dataclass(frozen=True)
class RecoveryDecision:
    action: str          # "retry" | "stop" | "trip"
    category: str        # "deterministic" | "recoverable_ui" | "recoverable_nav" | "unknown"
    reason: str
    attempt: int
    max_attempts: int
    consecutive_failures: int
    reset_ui: bool
    return_to_anchor: bool
    message: str


def classify_failure(reason: str) -> str:
    key = str(reason or "").strip()
    if key in DETERMINISTIC_REASONS or key.startswith("interrupted:"):
        return "deterministic"
    if key in RECOVERABLE_UI_REASONS:
        return "recoverable_ui"
    if key in RECOVERABLE_NAV_REASONS:
        return "recoverable_nav"
    return "unknown"


class RecoveryGuard:
    """Tracks per-key retries and consecutive global failures to stop storms."""

    def __init__(self, *, max_per_key: int = 2, max_consecutive_global: int = 3):
        self.max_per_key = max(1, int(max_per_key))
        self.max_consecutive_global = max(1, int(max_consecutive_global))
        self._attempts: dict[str, int] = {}
        self._consecutive_failures = 0
        self._last_reason = ""
        self.tripped = False
        self.history: list[dict[str, Any]] = []

    def begin_operation(self, key: str) -> None:
        # A new UI operation gets its own attempts. Keep the global circuit breaker.
        self._attempts.pop(str(key), None)

    def record_success(self, key: str | None = None) -> None:
        if key:
            self._attempts.pop(str(key), None)
        self._consecutive_failures = 0
        self._last_reason = ""
        self.tripped = False

    def record_failure(self, key: str, reason: str, *, max_attempts: int | None = None) -> RecoveryDecision:
        category = classify_failure(reason)
        limit = max(1, int(max_attempts if max_attempts is not None else self.max_per_key))
        used = self._attempts.get(str(key), 0) + 1
        self._attempts[str(key)] = used
        self._consecutive_failures += 1
        self._last_reason = str(reason or "")

        if category == "deterministic":
            decision = RecoveryDecision(
                action="stop", category=category, reason=self._last_reason,
                attempt=used, max_attempts=limit, consecutive_failures=self._consecutive_failures,
                reset_ui=False, return_to_anchor=False,
                message="确定性失败，已停止重试以避免反复操作",
            )
        elif self._consecutive_failures >= self.max_consecutive_global:
            self.tripped = True
            decision = RecoveryDecision(
                action="trip", category=category, reason=self._last_reason,
                attempt=used, max_attempts=limit, consecutive_failures=self._consecutive_failures,
                reset_ui=True, return_to_anchor=False,
                message=f"连续失败 {self._consecutive_failures} 次，已触发熔断停止任务",
            )
        elif category in ("recoverable_ui", "recoverable_nav") and used < limit:
            decision = RecoveryDecision(
                action="retry", category=category, reason=self._last_reason,
                attempt=used, max_attempts=limit, consecutive_failures=self._consecutive_failures,
                reset_ui=(category == "recoverable_ui"),
                return_to_anchor=(category == "recoverable_nav"),
                message=f"临时异常，复位后重试（第 {used}/{limit} 次）",
            )
        else:
            decision = RecoveryDecision(
                action="stop", category=category, reason=self._last_reason,
                attempt=used, max_attempts=limit, consecutive_failures=self._consecutive_failures,
                reset_ui=(category == "recoverable_ui"), return_to_anchor=False,
                message=f"重试已达上限（{used}/{limit}），已停止任务",
            )
        self.history.append({
            "key": str(key), "reason": self._last_reason, "category": category,
            "action": decision.action, "attempt": used, "consecutive": self._consecutive_failures,
        })
        return decision
