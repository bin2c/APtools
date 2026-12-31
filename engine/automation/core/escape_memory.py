"""Self-iterating adaptive escape memory for shiny and route navigation.

When a route stalls at an obstacle and an escape action succeeds (verified by real
forward progress toward the next target node / effective arc distance), EscapeMemory:

1. Shortens the stall wait threshold for that spot on future passes (iterative
   advancement down to a safe floor of 1.8 s so brief normal turning never false-triggers);
2. Remembers which escape action actually broke through (e.g. ``walk_spiral_climb``
   at a cliff drop, or ``backoff_detour`` right at a tree) and jumps straight to it
   on the next pass instead of wasting time retrying actions that already failed;
3. Gently tightens the route-level baseline stall timer for shiny walk/mount legs
   when long waits repeatedly require escapes, while auto-demoting any preferred
   shortcut that stops working and gently relaxing thresholds after consecutive
   smooth passes;
4. Persists atomically to JSON so learned improvements survive across rounds and
   application restarts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import time
from typing import Any, Callable


MIN_SPOT_STALL_SEC = 1.8
MIN_FLY_SPOT_STALL_SEC = 5.0
MIN_ROUTE_STALL_SEC = 3.5
SHINY_DEFAULT_BASE_STALL_SEC = 6.5
ESCALATION_MAX_STALL_SEC = 3.5
FLY_ESCALATION_MAX_STALL_SEC = 7.0
STALL_SHRINK_FACTOR = 0.65
SPOT_MATCH_RADIUS = 14.0
SPOT_SAME_WP_RADIUS = 24.0
FAST_PASS_RELAX_STREAK = 3
FAST_PASS_RELAX_STEP_SEC = 0.5
EPISODE_MAX_IDLE_SEC = 25.0
MAX_SPOTS_PER_ROUTE = 120


_ACTION_LABELS = {
    "jump": "跳跃脱困",
    "climb_over": "飞行爬升越障",
    "backoff_detour": "后退绕行",
    "walk_spiral_climb": "飞行螺旋上升",
    "backoff_climb_turn": "飞行后退螺旋爬升",
    "strafe": "侧移绕障",
}


def _action_label(action: str, side: str | None = None) -> str:
    base = _ACTION_LABELS.get(action, action)
    if action in ("backoff_detour", "strafe", "backoff_climb_turn") and side:
        side_txt = "左侧" if str(side).upper() == "A" else ("右侧" if str(side).upper() == "D" else str(side))
        return f"{base}({side_txt})"
    return base


@dataclass(frozen=True)
class EscapeHint:
    spot_id: str | None
    stall_sec: float
    preferred_action: str | None = None
    preferred_side: str | None = None
    success_count: int = 0
    is_learned: bool = False


@dataclass
class _EscapeSpot:
    spot_id: str
    route_id: str
    region: str
    segment_index: int
    waypoint_index: int
    mode: str
    world_x: float
    world_y: float
    stall_threshold_sec: float
    preferred_action: str | None = None
    preferred_side: str | None = None
    success_count: int = 0
    fast_pass_streak: int = 0
    last_wait_sec: float = 0.0
    last_action: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "spot_id": self.spot_id,
            "route_id": self.route_id,
            "region": self.region,
            "segment_index": int(self.segment_index),
            "waypoint_index": int(self.waypoint_index),
            "mode": self.mode,
            "world_x": round(float(self.world_x), 2),
            "world_y": round(float(self.world_y), 2),
            "stall_threshold_sec": round(float(self.stall_threshold_sec), 2),
            "preferred_action": self.preferred_action,
            "preferred_side": self.preferred_side,
            "success_count": int(self.success_count),
            "fast_pass_streak": int(self.fast_pass_streak),
            "last_wait_sec": round(float(self.last_wait_sec), 2),
            "last_action": self.last_action,
            "updated_at": round(float(self.updated_at), 3),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "_EscapeSpot | None":
        try:
            return cls(
                spot_id=str(data["spot_id"]),
                route_id=str(data["route_id"]),
                region=str(data.get("region", "")),
                segment_index=int(data.get("segment_index", 0)),
                waypoint_index=int(data.get("waypoint_index", 0)),
                mode=str(data.get("mode", "walk")),
                world_x=float(data["world_x"]),
                world_y=float(data["world_y"]),
                stall_threshold_sec=max(MIN_SPOT_STALL_SEC, float(data.get("stall_threshold_sec", SHINY_DEFAULT_BASE_STALL_SEC))),
                preferred_action=str(data["preferred_action"]) if data.get("preferred_action") else None,
                preferred_side=str(data["preferred_side"]) if data.get("preferred_side") else None,
                success_count=max(0, int(data.get("success_count", 0))),
                fast_pass_streak=max(0, int(data.get("fast_pass_streak", 0))),
                last_wait_sec=max(0.0, float(data.get("last_wait_sec", 0.0))),
                last_action=str(data.get("last_action", "")),
                updated_at=float(data.get("updated_at", 0.0)),
            )
        except Exception:
            return None


@dataclass
class _ActiveEpisode:
    route_id: str
    region: str
    segment_index: int
    waypoint_index: int
    mode: str
    world: tuple[float, float]
    started_at: float
    last_action_at: float
    waited_sec: float
    threshold_used: float
    base_stall_sec: float
    is_shiny_walk: bool
    goal_key: tuple[int, int] | None = None
    goal_dist: float | None = None
    effective_s: float = 0.0
    matched_spot_id: str | None = None
    preferred_tried: str | None = None
    actions_tried: list[tuple[str, str | None]] = field(default_factory=list)


class EscapeMemory:
    """Learns per-spot & per-route unstuck timings and winning actions over repeated runs."""

    def __init__(
        self,
        store_path: str | Path | None = None,
        *,
        enabled: bool = True,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        wall_clock: Callable[[], float] = time.time,
    ):
        self.store_path = Path(store_path) if store_path else None
        self.enabled = bool(enabled)
        self.on_event = on_event
        self._wall_clock = wall_clock
        self._spots: dict[str, list[_EscapeSpot]] = {}
        self._route_stall: dict[str, float] = {}
        self._active: _ActiveEpisode | None = None
        self._passed_spots_round: set[tuple[int, str]] = set()
        self._learned_updates: int = 0
        if self.enabled and self.store_path is not None:
            self._load()

    @property
    def active_episode(self) -> _ActiveEpisode | None:
        return self._active

    @property
    def learned_updates(self) -> int:
        return self._learned_updates

    def _load(self) -> None:
        if self.store_path is None or not self.store_path.exists():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        routes_meta = raw.get("routes")
        if isinstance(routes_meta, dict):
            for rid, meta in routes_meta.items():
                if isinstance(meta, dict) and meta.get("route_stall_sec") is not None:
                    try:
                        val = float(meta["route_stall_sec"])
                        if math.isfinite(val) and val >= MIN_ROUTE_STALL_SEC:
                            self._route_stall[str(rid)] = val
                    except (TypeError, ValueError):
                        pass
        spots_raw = raw.get("spots")
        if isinstance(spots_raw, list):
            for item in spots_raw:
                if not isinstance(item, dict):
                    continue
                spot = _EscapeSpot.from_dict(item)
                if spot is not None:
                    self._spots.setdefault(spot.route_id, []).append(spot)

    def save(self) -> bool:
        if not self.enabled or self.store_path is None:
            return False
        payload = {
            "version": 1,
            "updated_at": round(float(self._wall_clock()), 3),
            "routes": {
                rid: {"route_stall_sec": round(float(val), 2)}
                for rid, val in sorted(self._route_stall.items())
            },
            "spots": [
                spot.to_dict()
                for rid in sorted(self._spots.keys())
                for spot in self._spots[rid][-MAX_SPOTS_PER_ROUTE:]
            ],
        }
        tmp_path = self.store_path.with_suffix(".json.tmp")
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_path, self.store_path)
            return True
        except OSError:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def _find_spot(
        self,
        route_id: str,
        segment_index: int,
        waypoint_index: int,
        mode: str,
        world: tuple[float, float],
    ) -> _EscapeSpot | None:
        candidates = self._spots.get(route_id)
        if not candidates:
            return None
        best: _EscapeSpot | None = None
        best_dist = float("inf")
        wx, wy = float(world[0]), float(world[1])
        for spot in candidates:
            if spot.mode != mode:
                continue
            d = math.hypot(wx - spot.world_x, wy - spot.world_y)
            same_seg_wp = (spot.segment_index == segment_index and abs(spot.waypoint_index - waypoint_index) <= 2)
            radius = SPOT_SAME_WP_RADIUS if same_seg_wp else SPOT_MATCH_RADIUS
            if spot.segment_index != segment_index and d > SPOT_MATCH_RADIUS * 0.75:
                continue
            if d <= radius and d < best_dist:
                best = spot
                best_dist = d
        return best

    def _find_spot_by_id(self, route_id: str, spot_id: str | None) -> _EscapeSpot | None:
        if not spot_id:
            return None
        for spot in self._spots.get(route_id, ()):
            if spot.spot_id == spot_id:
                return spot
        return None

    def _route_key(self, route_id: str, mode: str) -> str:
        bucket = "fly" if str(mode or "") == "fly" else "ground"
        return f"{route_id}:{bucket}"

    def _effective_base_stall(self, route_id: str, base_stall_sec: float, is_shiny_walk: bool, mode: str = "walk") -> float:
        is_fly = str(mode or "") == "fly"
        min_floor = MIN_FLY_SPOT_STALL_SEC if is_fly else MIN_SPOT_STALL_SEC
        base = max(min_floor, float(base_stall_sec))
        if is_shiny_walk and not is_fly:
            base = min(base, SHINY_DEFAULT_BASE_STALL_SEC)
        # Never let ground/walk learned route stall shrink a flying leg's stall timer!
        rkey = self._route_key(route_id, mode)
        learned_route = self._route_stall.get(rkey)
        if learned_route is None and not is_fly:
            # Backwards compatibility with v1.0.7 plain route_id key (walk-only)
            learned_route = self._route_stall.get(route_id)
        if learned_route is not None:
            route_floor = MIN_FLY_SPOT_STALL_SEC if is_fly else MIN_ROUTE_STALL_SEC
            base = min(base, max(route_floor, learned_route))
        return base

    def query_hint(
        self,
        *,
        route_id: str,
        region: str,
        segment_index: int,
        waypoint_index: int,
        mode: str,
        world: tuple[float, float],
        base_stall_sec: float,
        is_shiny_walk: bool = False,
        escape_level: int = 0,
    ) -> EscapeHint:
        is_fly = str(mode or "") == "fly"
        min_floor = MIN_FLY_SPOT_STALL_SEC if is_fly else MIN_SPOT_STALL_SEC
        esc_cap = FLY_ESCALATION_MAX_STALL_SEC if is_fly else ESCALATION_MAX_STALL_SEC
        base = self._effective_base_stall(route_id, base_stall_sec, is_shiny_walk, mode=mode)
        if not self.enabled:
            return EscapeHint(spot_id=None, stall_sec=float(base_stall_sec))
        spot = self._find_spot(route_id, segment_index, waypoint_index, mode, world)
        if spot is not None:
            stall = max(min_floor, min(base, spot.stall_threshold_sec))
            if escape_level >= 1:
                stall = max(min_floor, min(stall, esc_cap))
            # Never re-suggest preferred_action if an active episode already tried it and is escalating.
            use_pref = self._active is None and escape_level == 0 and spot.preferred_action is not None
            return EscapeHint(
                spot_id=spot.spot_id,
                stall_sec=round(stall, 2),
                preferred_action=spot.preferred_action if use_pref else None,
                preferred_side=spot.preferred_side if use_pref else None,
                success_count=spot.success_count,
                is_learned=True,
            )
        stall = max(min_floor, min(base, esc_cap)) if escape_level >= 1 else base
        return EscapeHint(
            spot_id=None,
            stall_sec=round(stall, 2),
            preferred_action=None,
            preferred_side=None,
            success_count=0,
            is_learned=self._route_key(route_id, mode) in self._route_stall,
        )

    def begin_episode(
        self,
        *,
        route_id: str,
        region: str,
        segment_index: int,
        waypoint_index: int,
        mode: str,
        world: tuple[float, float],
        now: float,
        waited_sec: float,
        threshold_used: float,
        base_stall_sec: float,
        is_shiny_walk: bool = False,
        goal_key: tuple[int, int] | None = None,
        goal_dist: float | None = None,
        effective_s: float = 0.0,
        matched_spot_id: str | None = None,
        preferred_tried: str | None = None,
    ) -> None:
        if not self.enabled:
            return
        if self._active is not None:
            # Already tracking this stuck episode; update heartbeat and keep original wait/anchor.
            self._active.last_action_at = float(now)
            return
        self._active = _ActiveEpisode(
            route_id=route_id,
            region=region,
            segment_index=int(segment_index),
            waypoint_index=int(waypoint_index),
            mode=mode,
            world=(float(world[0]), float(world[1])),
            started_at=float(now),
            last_action_at=float(now),
            waited_sec=max(0.0, float(waited_sec)),
            threshold_used=max(MIN_SPOT_STALL_SEC, float(threshold_used)),
            base_stall_sec=max(MIN_SPOT_STALL_SEC, float(base_stall_sec)),
            is_shiny_walk=bool(is_shiny_walk),
            goal_key=goal_key,
            goal_dist=float(goal_dist) if goal_dist is not None else None,
            effective_s=float(effective_s),
            matched_spot_id=matched_spot_id,
            preferred_tried=preferred_tried,
        )

    def record_action(self, action: str, *, side: str | None = None, now: float | None = None) -> None:
        if not self.enabled or self._active is None:
            return
        clean_side = str(side).upper() if side else None
        self._active.actions_tried.append((str(action), clean_side))
        if now is not None:
            self._active.last_action_at = float(now)

    def record_failure(self, reason: str, *, now: float | None = None) -> None:
        """Called when local unstuck gives up (teleport / node skip / segment skip)."""
        ep, self._active = self._active, None
        if not self.enabled or ep is None:
            return
        if ep.preferred_tried and ep.matched_spot_id:
            spot = self._find_spot_by_id(ep.route_id, ep.matched_spot_id)
            if spot is not None and spot.preferred_action == ep.preferred_tried:
                spot.preferred_action = None
                spot.preferred_side = None
                spot.updated_at = float(self._wall_clock())
                self.save()

    def cancel_episode(self, reason: str = "") -> None:
        """Cancel active episode cleanly on combat/pause/relocate without touching learned memory."""
        self._active = None

    def observe_progress(
        self,
        *,
        route_id: str,
        region: str,
        segment_index: int,
        waypoint_index: int,
        mode: str,
        world: tuple[float, float],
        now: float,
        stalled_sec: float,
        goal_key: tuple[int, int] | None = None,
        goal_dist: float | None = None,
        effective_s: float = 0.0,
        round_idx: int = 0,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        ep = self._active
        if ep is not None:
            if ep.route_id != route_id or (float(now) - ep.last_action_at) > EPISODE_MAX_IDLE_SEC:
                self._active = None
                return None
            if not ep.actions_tried:
                return None
            if ep.goal_key is not None and goal_key is not None:
                broke_through = (
                    goal_key != ep.goal_key
                    or (
                        goal_dist is not None
                        and ep.goal_dist is not None
                        and float(goal_dist) <= ep.goal_dist - 2.0
                    )
                )
            else:
                broke_through = float(effective_s) >= ep.effective_s + 2.0
            if not broke_through:
                return None
            self._active = None
            return self._commit_success(ep, now=float(now))

        # Smooth-pass auto-relaxation: if a learned spot passes cleanly 3 consecutive rounds,
        # gently nudge its stall threshold back up slightly so stale spots self-heal.
        if float(stalled_sec) < 1.0:
            spot = self._find_spot(route_id, segment_index, waypoint_index, mode, world)
            if spot is not None:
                pass_key = (int(round_idx), spot.spot_id)
                if pass_key not in self._passed_spots_round:
                    self._passed_spots_round.add(pass_key)
                    if len(self._passed_spots_round) > 512:
                        self._passed_spots_round.clear()
                    spot.fast_pass_streak += 1
                    if spot.fast_pass_streak >= FAST_PASS_RELAX_STREAK:
                        spot.fast_pass_streak = 0
                        cap = self._effective_base_stall(route_id, SHINY_DEFAULT_BASE_STALL_SEC, mode in ("walk", "mount"))
                        if spot.stall_threshold_sec < cap:
                            spot.stall_threshold_sec = round(min(cap, spot.stall_threshold_sec + FAST_PASS_RELAX_STEP_SEC), 2)
                            spot.updated_at = float(self._wall_clock())
                            self.save()
        return None

    def _commit_success(self, ep: _ActiveEpisode, *, now: float) -> dict[str, Any]:
        winning_action, winning_side = ep.actions_tried[-1]
        total_episode_sec = max(ep.waited_sec, float(now) - ep.started_at + ep.waited_sec)
        spot = self._find_spot_by_id(ep.route_id, ep.matched_spot_id)
        if spot is None:
            spot = self._find_spot(ep.route_id, ep.segment_index, ep.waypoint_index, ep.mode, ep.world)

        prev_threshold = spot.stall_threshold_sec if spot is not None else ep.threshold_used
        # Iteratively advance (shorten) the stall trigger time based on how long we actually waited.
        anchor_wait = min(prev_threshold, max(ep.waited_sec, ep.threshold_used))
        new_threshold = round(max(MIN_SPOT_STALL_SEC, anchor_wait * STALL_SHRINK_FACTOR), 2)
        # Ensure strict monotonic tightening until reaching MIN_SPOT_STALL_SEC.
        if prev_threshold > MIN_SPOT_STALL_SEC and new_threshold >= prev_threshold - 0.15:
            new_threshold = round(max(MIN_SPOT_STALL_SEC, prev_threshold - 0.6), 2)

        now_wall = float(self._wall_clock())
        if spot is None:
            bucket = self._spots.setdefault(ep.route_id, [])
            spot = _EscapeSpot(
                spot_id=f"seg{ep.segment_index}_wp{ep.waypoint_index}_{len(bucket) + 1}",
                route_id=ep.route_id,
                region=ep.region,
                segment_index=ep.segment_index,
                waypoint_index=ep.waypoint_index,
                mode=ep.mode,
                world_x=ep.world[0],
                world_y=ep.world[1],
                stall_threshold_sec=new_threshold,
                preferred_action=winning_action,
                preferred_side=winning_side,
                success_count=1,
                fast_pass_streak=0,
                last_wait_sec=round(total_episode_sec, 2),
                last_action=winning_action,
                updated_at=now_wall,
            )
            bucket.append(spot)
            if len(bucket) > MAX_SPOTS_PER_ROUTE:
                del bucket[:-MAX_SPOTS_PER_ROUTE]
        else:
            # Smooth spot coordinates gently toward observed stuck site.
            spot.world_x = 0.7 * spot.world_x + 0.3 * ep.world[0]
            spot.world_y = 0.7 * spot.world_y + 0.3 * ep.world[1]
            spot.stall_threshold_sec = new_threshold
            spot.preferred_action = winning_action
            spot.preferred_side = winning_side
            spot.success_count += 1
            spot.fast_pass_streak = 0
            spot.last_wait_sec = round(total_episode_sec, 2)
            spot.last_action = winning_action
            spot.updated_at = now_wall

        # Also gently tighten route-level baseline for shiny walk/mount when long waits succeed.
        route_stall_before = self._effective_base_stall(ep.route_id, ep.base_stall_sec, ep.is_shiny_walk, mode=ep.mode)
        route_stall_after = route_stall_before
        if ep.is_shiny_walk and str(ep.mode) != "fly" and ep.waited_sec >= 4.0 and route_stall_before > MIN_ROUTE_STALL_SEC:
            route_stall_after = round(max(MIN_ROUTE_STALL_SEC, route_stall_before - 0.6), 2)
            self._route_stall[self._route_key(ep.route_id, ep.mode)] = route_stall_after

        self._learned_updates += 1
        self.save()

        action_txt = _action_label(winning_action, winning_side)
        summary = {
            "spotId": spot.spot_id,
            "routeId": ep.route_id,
            "segmentIndex": ep.segment_index,
            "waypointIndex": ep.waypoint_index,
            "mode": ep.mode,
            "winningAction": winning_action,
            "winningSide": winning_side,
            "actionsTried": [a for a, _ in ep.actions_tried],
            "waitedSec": round(ep.waited_sec, 1),
            "episodeSec": round(total_episode_sec, 1),
            "prevStallSec": round(prev_threshold, 2),
            "nextStallSec": round(new_threshold, 2),
            "routeStallSec": round(route_stall_after, 2),
            "successCount": spot.success_count,
            "message": (
                f"脱困自我优化：路点 {ep.waypoint_index} 脱困成功（方式：{action_txt}，"
                f"本次等待 {ep.waited_sec:.1f}s → 下次提前至 {new_threshold:.1f}s 并优先直接执行{action_txt}）"
            ),
        }
        if self.on_event is not None:
            try:
                self.on_event("escape_memory_learned", summary)
            except Exception:
                pass
        return summary
