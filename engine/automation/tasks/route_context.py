"""Shared context/result dataclasses for the auto-route task and its controllers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core.navigator import DriveCommand, Pose


@dataclass
class TaskResult:
    status: str
    rounds_completed: int
    ticks: int
    elapsed_sec: float
    task_id: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class RouteContext:
    pose: Pose | None = None
    frame: Any = None
    last_seq: int = -1
    last_fix_wall: float = float("-inf")
    last_cmd: DriveCommand | None = None
    done: bool = False
    strafe_key: str | None = None
    escape_done_at: float = 0.0
    teleport_ok: bool = False
    retry_teleport_on_focus: bool = False
    expected_anchor: dict | None = None
    alignment_failed: bool = False
    teleport_pose: Pose | None = None
    locate_timeouts: int = 0
    follow_errors: int = 0
    error: Exception | None = None
    frame_attempts: int = 0
    rejoin_on_locate: bool = False
    # Route V2 / safety additions
    locate_started_at: float = 0.0
    start_aligned: bool = False
    teleport_to_start: bool = False
    restart_after_landing: bool = False
    restart_round: int = -1
    restart_count_in_round: int = 0
    verified_restart_count: int = 0
    prepared_segment_key: tuple | None = None
    pending_segment_action: tuple | None = None
    completed_action_keys: set = field(default_factory=set)
    altitude_done: set = field(default_factory=set)
    active_segment_pos: int = 0
    segment_escape_counts: dict = field(default_factory=dict)
    segment_recovery_target: tuple | None = None
    resume_beacon_id: str | None = None
    resume_segment_index: int | None = None
    action_controller: str = "none"
    action_started_at: float = 0.0
    action_result: str = ""
    lost_started_at: float = 0.0
    relock_started_at: float | None = None
    cutscene_waiting: bool = False
    last_cutscene_emit: float = float("-inf")
    # Post-combat rejoin & recorded jump playback state
    post_action_rejoin: bool = False
    rejoin_detour_index: int = 0
    rejoin_last_stall_at: float = float("-inf")
    jumped_waypoints: set = field(default_factory=set)
    # In-transit stray-mob lock kill tracking
    stray_lock_hits: int = 0
    stray_lock_last_check: float = float("-inf")
    stray_lock_cooldown_until: float = float("-inf")
    # Goal-directed shiny node navigation consecutive skipped segments
    goal_segment_skips: int = 0
    # One-shot walk-cliff spiral-climb escape trigger (reuses flight unstick)
    force_spiral_climb: bool = False
    # Consecutive segment action failures (for bounded shiny recovery)
    consecutive_action_failures: int = 0
    # Round / total elapsed timing (monotonic clock)
    task_started_at: float = 0.0
    round_started_at: float = 0.0

    def begin_restart_round(self, completed: int) -> None:
        """Attempts and confirmed landings share one lap, never the previous lap's counts."""
        if self.restart_round != completed:
            self.restart_count_in_round = 0
            self.verified_restart_count = 0
            self.restart_round = completed
