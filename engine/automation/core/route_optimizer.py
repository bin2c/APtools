"""Self-iterating route optimizer: turns stuck/circling escapes into smooth bypass patches.

When AutoRouteTask struggles at an obstacle (spinning circles, repeated wall-stalls,
or firing jump/strafe/spiral-climb escapes) and then physically breaks through to
later waypoints in the same segment, RouteSelfOptimizer:

1. Records the actual breakthrough pose trace and any vertical climb hold used;
2. Removes wasted circles via greedy loop erasure (`erase_loops`) + RDP smoothing;
3. Synthesizes a preventive `climb` (and optional compensating `descend`) altitude
   event on `fly` segments when climbing was what cleared the obstacle;
4. Remaps all existing `altitudeEvents` safely, validates the patched route strictly
   against `routes.schema.json`, saves a one-time `.orig.json` backup, and atomically
   updates the user's `routes.json` so the very next lap/run sails straight through.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import copy
import json
import math
import os
from pathlib import Path
import time
from typing import Any, Callable

from .config_schema import ConfigStore, validate
from .navigator import Route


Point = tuple[float, float]


def _dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def path_length(points: list[Point]) -> float:
    if len(points) < 2:
        return 0.0
    return sum(_dist(a, b) for a, b in zip(points, points[1:]))


def erase_loops(points: list[Point], *, merge_radius: float = 14.0, passes: int = 2) -> tuple[list[Point], int]:
    """Remove circling/backtracking loops by jumping to the furthest nearby revisit."""
    if len(points) <= 3:
        return list(points), 0
    cur = list(points)
    total_removed = 0
    for _ in range(max(1, passes)):
        out: list[Point] = []
        i = 0
        n = len(cur)
        removed_this_pass = 0
        while i < n:
            out.append(cur[i])
            if i >= n - 2:
                i += 1
                continue
            jump_to = -1
            for j in range(n - 1, i + 2, -1):
                if _dist(cur[i], cur[j]) <= merge_radius:
                    # Only treat as a real loop if the skipped detour actually circled/traveled far enough,
                    # preventing dense slow straight-line samples from being miscounted as loops.
                    if path_length(cur[i:j + 1]) >= max(merge_radius * 2.5, 35.0):
                        jump_to = j
                        break
            if jump_to > i + 2:
                removed_this_pass += 1
                # Continue from jump_to (skipping the entire intermediate circle).
                i = jump_to
            else:
                i += 1
        total_removed += removed_this_pass
        cur = out
        if removed_this_pass == 0 or len(cur) <= 3:
            break
    return cur, total_removed


def _point_line_distance(pt: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    denom = dx * dx + dy * dy
    if denom <= 1e-9:
        return _dist(pt, a)
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / denom))
    proj = (a[0] + t * dx, a[1] + t * dy)
    return _dist(pt, proj)


def simplify_rdp(points: list[Point], epsilon: float = 6.5) -> list[Point]:
    """Ramer-Douglas-Peucker polyline simplification preserving exact endpoints."""
    if len(points) <= 2:
        return list(points)
    start, end = points[0], points[-1]
    max_d = -1.0
    split_idx = 0
    for idx in range(1, len(points) - 1):
        d = _point_line_distance(points[idx], start, end)
        if d > max_d:
            max_d = d
            split_idx = idx
    if max_d > epsilon:
        left = simplify_rdp(points[:split_idx + 1], epsilon)
        right = simplify_rdp(points[split_idx:], epsilon)
        return left[:-1] + right
    return [start, end]


def resample_spacing(points: list[Point], *, min_step: float = 9.0, max_step: float = 42.0) -> list[Point]:
    """Keep endpoints exact while removing micro-jitter and subdividing overly long hops."""
    if len(points) <= 2:
        return list(points)
    # 1. Drop overly dense intermediate points.
    filtered: list[Point] = [points[0]]
    for pt in points[1:-1]:
        if _dist(filtered[-1], pt) >= min_step:
            filtered.append(pt)
    if _dist(filtered[-1], points[-1]) < min_step * 0.5 and len(filtered) > 1:
        filtered[-1] = points[-1]
    else:
        filtered.append(points[-1])
    # 2. Subdivide any hop longer than max_step.
    out: list[Point] = [filtered[0]]
    for nxt in filtered[1:]:
        prev = out[-1]
        d = _dist(prev, nxt)
        if d > max_step:
            steps = max(2, int(math.ceil(d / max_step)))
            for k in range(1, steps):
                ratio = k / steps
                out.append((prev[0] + (nxt[0] - prev[0]) * ratio, prev[1] + (nxt[1] - prev[1]) * ratio))
        out.append(nxt)
    return out


def _max_polyline_deviation(candidate: list[Point], reference: list[Point]) -> float:
    if not candidate or not reference:
        return 0.0
    if len(reference) == 1:
        return max(_dist(pt, reference[0]) for pt in candidate)
    worst = 0.0
    for pt in candidate:
        best = min(_point_line_distance(pt, a, b) for a, b in zip(reference, reference[1:]))
        if best > worst:
            worst = best
    return worst


@dataclass
class TraceSample:
    x: float
    y: float
    ts: float
    global_wp: int
    seg_pos: int
    seg_index: int
    local_wp: int
    mode: str
    action: str
    fly_action: str = ""
    stalled_sec: float = 0.0


@dataclass
class _StruggleEpisode:
    seg_pos: int
    seg_index: int
    mode: str
    entry_local: int
    entry_point: Point
    started_at: float
    max_stuck_local: int
    samples: list[Point] = field(default_factory=list)
    escape_count: int = 0
    climb_sec: float = 0.0
    clean_since: float | None = None
    last_ts: float = 0.0


@dataclass
class RoutePatch:
    segment_pos: int
    segment_index: int
    mode: str
    entry_local: int
    exit_local: int
    new_mid_waypoints: list[Point]
    climb_sec: float
    descend_sec: float
    duration_sec: float
    escape_count: int
    loops_removed: int
    raw_path_len: float
    opt_path_len: float

    def to_summary(self) -> dict[str, Any]:
        return {
            "segmentPos": self.segment_pos,
            "segmentIndex": self.segment_index,
            "mode": self.mode,
            "entryLocal": self.entry_local,
            "exitLocal": self.exit_local,
            "oldMidCount": max(0, self.exit_local - self.entry_local - 1),
            "newMidCount": len(self.new_mid_waypoints),
            "climbSec": round(self.climb_sec, 2),
            "descendSec": round(self.descend_sec, 2),
            "durationSec": round(self.duration_sec, 1),
            "escapeCount": self.escape_count,
            "loopsRemoved": self.loops_removed,
            "rawPathLen": round(self.raw_path_len, 1),
            "optPathLen": round(self.opt_path_len, 1),
        }


class RouteSelfOptimizer:
    """Observes live route following and distills difficult escapes into cleaner route patches."""

    def __init__(
        self,
        route: Route,
        *,
        routes_path: str | Path | None = None,
        enabled: bool = True,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        min_struggle_sec: float = 4.5,
        min_clean_confirm_sec: float = 1.2,
        loop_merge_radius: float = 14.0,
        rdp_epsilon: float = 6.5,
    ):
        self.route = route
        self.routes_path = Path(routes_path) if routes_path else None
        self.enabled = bool(enabled)
        self.on_event = on_event
        self.min_struggle_sec = float(min_struggle_sec)
        self.min_clean_confirm_sec = float(min_clean_confirm_sec)
        self.loop_merge_radius = float(loop_merge_radius)
        self.rdp_epsilon = float(rdp_epsilon)
        self._recent: deque[TraceSample] = deque(maxlen=40)
        self._episode: _StruggleEpisode | None = None
        self._pending_patches: list[RoutePatch] = []
        self._committed_count: int = 0
        self._last_sample_pt: Point | None = None
        self._last_fly_action: str = ""

    @property
    def pending_patches(self) -> list[RoutePatch]:
        return list(self._pending_patches)

    def set_route(self, route: Route) -> None:
        self.route = route
        self.reset_episode("route_updated")
        self._recent.clear()
        self._pending_patches.clear()

    def reset_episode(self, reason: str = "") -> None:
        self._episode = None
        self._last_sample_pt = None
        self._last_fly_action = ""

    def _segment_info(self, global_wp: int) -> tuple[int, int, int, int, str, str, list[Point]] | None:
        if not self.route.is_v2 or not self.route.segments:
            pts = [(float(w.x), float(w.y)) for w in self.route.waypoints]
            if len(pts) < 3:
                return None
            local_wp = max(0, min(len(pts) - 1, int(global_wp)))
            return (0, 0, local_wp, len(pts), "walk", "move", pts)
        ordered = self.route.ordered_segments()
        offsets = self.route.segment_offsets()
        idx = max(0, min(len(self.route.waypoints) - 1, int(global_wp)))
        for pos, (seg, (start_i, end_i)) in enumerate(zip(ordered, offsets)):
            if start_i <= idx <= end_i:
                pts = [(float(w.x), float(w.y)) for w in seg.waypoints]
                return (pos, seg.index, idx - start_i, len(pts), seg.mode, seg.action, pts)
        return None

    def record_escape(self, action: str, *, hold_sec: float = 0.0, now: float | None = None) -> None:
        """Notify optimizer when HFSM level-1/2 escape executes (jump/climb_over/strafe/spiral)."""
        if not self.enabled:
            return
        if action in ("teleport", "teleport_segment", "teleport_next_segment"):
            self.reset_episode("teleport")
            return
        if self._episode is None and self._recent:
            self._start_episode_from_recent(now if now is not None else self._recent[-1].ts)
        if self._episode is None:
            return
        self._episode.escape_count += 1
        self._episode.clean_since = None
        if action in ("climb_over", "spiral_strafe_climb", "spiral_unstick", "low_floor_hop") and self._episode.mode == "fly":
            self._episode.climb_sec = min(2.2, self._episode.climb_sec + max(0.35, float(hold_sec)))

    def _start_episode_from_recent(self, now: float) -> None:
        if not self._recent:
            return
        latest = self._recent[-1]
        if latest.action != "move":
            return
        seg_info = self._segment_info(latest.global_wp)
        if seg_info is None:
            return
        seg_pos, seg_idx, local_wp, seg_len, mode, action, pts = seg_info
        if action != "move" or seg_len < 4:
            return
        # Anchor entry 1–2 waypoints BEFORE the stall inside the same segment (never past seg_len - 2).
        entry_local = max(0, min(local_wp - 1, seg_len - 3))
        for sample in reversed(self._recent):
            if sample.seg_pos != seg_pos:
                break
            if sample.stalled_sec < 0.8 and not sample.fly_action.startswith(("spiral", "escape")):
                entry_local = max(0, min(sample.local_wp, local_wp - 1 if local_wp > 0 else 0))
                if local_wp - entry_local >= 1:
                    break
        ep = _StruggleEpisode(
            seg_pos=seg_pos,
            seg_index=seg_idx,
            mode=mode,
            entry_local=entry_local,
            entry_point=pts[entry_local],
            started_at=now,
            max_stuck_local=local_wp,
            samples=[pts[entry_local]],
            last_ts=now,
        )
        # Seed trace with recent poses after entry_local in the same segment.
        for sample in self._recent:
            if sample.seg_pos == seg_pos and sample.local_wp >= entry_local:
                pt = (sample.x, sample.y)
                if _dist(ep.samples[-1], pt) >= 2.0:
                    ep.samples.append(pt)
        self._episode = ep

    def observe(
        self,
        *,
        pose: Any,
        global_wp: int,
        now: float,
        fly_action: str = "",
        stalled_sec: float = 0.0,
        escaping: bool = False,
    ) -> RoutePatch | None:
        """Feed one live navigation tick. Returns a RoutePatch if a breakthrough just completed."""
        if not self.enabled or pose is None:
            return None
        seg_info = self._segment_info(global_wp)
        if seg_info is None:
            self.reset_episode("invalid_seg")
            return None
        seg_pos, seg_idx, local_wp, seg_len, mode, action, pts = seg_info
        px, py = float(pose.x), float(pose.y)
        if not (math.isfinite(px) and math.isfinite(py)):
            return None
        cur_pt = (px, py)
        # Reject locator glitch jumps (> 140 canvas units in a single tick).
        if self._last_sample_pt is not None and _dist(self._last_sample_pt, cur_pt) > 140.0:
            self.reset_episode("locator_jump")
            self._last_sample_pt = cur_pt
            return None
        self._last_sample_pt = cur_pt

        sample = TraceSample(
            x=px, y=py, ts=float(now), global_wp=int(global_wp),
            seg_pos=seg_pos, seg_index=seg_idx, local_wp=local_wp,
            mode=mode, action=action, fly_action=str(fly_action or ""),
            stalled_sec=float(stalled_sec or 0.0),
        )
        self._recent.append(sample)

        if action != "move":
            self.reset_episode("non_move_segment")
            return None

        unstick_active = escaping or str(fly_action or "") in (
            "unstick_backoff", "unstick_climb", "spiral_unstick", "spiral_backoff",
            "clearance_lift", "backoff",
        )

        # Detect start of a struggle episode.
        if self._episode is None:
            circling = self._detect_recent_circling(seg_pos, now)
            if unstick_active or stalled_sec >= 3.0 or circling:
                self._start_episode_from_recent(now)
                if self._episode is not None and unstick_active:
                    self._episode.escape_count += 1
                    if str(fly_action or "") in ("unstick_climb", "spiral_unstick", "clearance_lift") and mode == "fly":
                        self._episode.climb_sec = min(2.2, self._episode.climb_sec + 0.45)
            self._last_fly_action = str(fly_action or "")
            return None

        ep = self._episode
        # Abort if we crossed into a different segment or exceeded safe episode bounds.
        if seg_pos != ep.seg_pos:
            self.reset_episode("segment_changed")
            return None
        dt = max(0.0, float(now) - ep.last_ts)
        ep.last_ts = float(now)
        if float(now) - ep.started_at > 90.0 or len(ep.samples) > 1200 or (local_wp - ep.entry_local) > 22:
            self.reset_episode("episode_too_large")
            return None

        if _dist(ep.samples[-1], cur_pt) >= 2.0:
            ep.samples.append(cur_pt)

        if unstick_active or stalled_sec >= 1.5:
            ep.clean_since = None
            ep.max_stuck_local = max(ep.max_stuck_local, local_wp)
            if unstick_active and str(fly_action or "") != self._last_fly_action:
                ep.escape_count += 1
            if str(fly_action or "") in ("unstick_climb", "spiral_unstick", "clearance_lift") and mode == "fly":
                ep.climb_sec = min(2.2, ep.climb_sec + min(dt, 0.5))
            self._last_fly_action = str(fly_action or "")
            return None

        self._last_fly_action = str(fly_action or "")
        # Breakthrough check: advanced cleanly past the stuck zone and cruising smoothly.
        target_clear_wp = min(seg_len - 1, ep.max_stuck_local + 2)
        if local_wp >= target_clear_wp and local_wp > ep.entry_local + 1:
            if ep.clean_since is None:
                ep.clean_since = float(now)
            elif float(now) - ep.clean_since >= self.min_clean_confirm_sec:
                patch = self._finalize_episode(ep, local_wp, pts, now)
                self._episode = None
                if patch is not None:
                    self._add_patch(patch)
                    if self.on_event is not None:
                        try:
                            self.on_event("route_patch_learned", {
                                **patch.to_summary(),
                                "message": (
                                    f"已记录避障优化经验：第 {patch.segment_pos + 1} 段路点 "
                                    f"{patch.entry_local}–{patch.exit_local}（耗时 {patch.duration_sec:.1f}s，"
                                    f"消除 {patch.loops_removed} 个绕圈"
                                    + (f"，预爬升 +{patch.climb_sec:.1f}s" if patch.climb_sec >= 0.45 else "")
                                    + "）"
                                ),
                            })
                        except Exception:
                            pass
                return patch
        else:
            ep.clean_since = None
        return None

    def _detect_recent_circling(self, seg_pos: int, now: float) -> bool:
        same_seg = [s for s in self._recent if s.seg_pos == seg_pos and now - s.ts <= 12.0]
        if len(same_seg) < 8:
            return False
        dur = same_seg[-1].ts - same_seg[0].ts
        if dur < self.min_struggle_sec:
            return False
        wp_span = max(s.local_wp for s in same_seg) - min(s.local_wp for s in same_seg)
        if wp_span > 2:
            return False
        pts = [(s.x, s.y) for s in same_seg]
        plen = path_length(pts)
        chord = _dist(pts[0], pts[-1])
        return plen >= 45.0 and plen / max(8.0, chord) >= 2.1

    def _finalize_episode(
        self,
        ep: _StruggleEpisode,
        exit_local: int,
        seg_pts: list[Point],
        now: float,
    ) -> RoutePatch | None:
        duration = max(0.0, float(now) - ep.started_at)
        exit_local = max(ep.entry_local + 2, min(len(seg_pts) - 1, int(exit_local)))
        exit_pt = seg_pts[exit_local]
        raw_trace = list(ep.samples)
        if _dist(raw_trace[-1], exit_pt) >= 2.0:
            raw_trace.append(exit_pt)
        raw_len = path_length(raw_trace)
        erased, loops_removed = erase_loops(raw_trace, merge_radius=self.loop_merge_radius)
        simplified = simplify_rdp(erased, epsilon=self.rdp_epsilon)
        smoothed = resample_spacing(simplified, min_step=9.0, max_step=42.0)
        opt_len = path_length(smoothed)
        chord = _dist(ep.entry_point, exit_pt)

        # Require genuine struggle evidence.
        significant = (
            ep.escape_count >= 1
            or loops_removed >= 1
            or (duration >= self.min_struggle_sec and raw_len / max(1.0, opt_len) >= 1.45)
        )
        if not significant:
            return None

        # Geometric sanity: reject teleport/glitch jumps or absurdly long detours.
        if opt_len > max(chord * 2.8, 160.0) and opt_len > raw_len * 0.95:
            return None
        if any(_dist(a, b) > 160.0 for a, b in zip(smoothed, smoothed[1:])):
            return None

        # Keep exact segment anchors at smoothed[0] (entry) and smoothed[-1] (exit);
        # new_mid_waypoints are strictly the interior bypass waypoints.
        new_mid = [(round(x, 1), round(y, 1)) for x, y in smoothed[1:-1]]
        old_slice = seg_pts[ep.entry_local:exit_local + 1]
        max_dev = _max_polyline_deviation(smoothed, old_slice)
        climb_sec = round(max(0.0, min(1.8, ep.climb_sec)), 2) if (ep.mode == "fly" and ep.climb_sec >= 0.45) else 0.0
        descend_sec = round(min(1.0, climb_sec * 0.65), 2) if climb_sec >= 0.70 else 0.0

        # Ensure the patch actually improves either path geometry or altitude clearance.
        if loops_removed == 0 and climb_sec == 0.0 and max_dev < 6.0 and len(new_mid) >= len(old_slice) - 2:
            return None

        return RoutePatch(
            segment_pos=ep.seg_pos,
            segment_index=ep.seg_index,
            mode=ep.mode,
            entry_local=ep.entry_local,
            exit_local=exit_local,
            new_mid_waypoints=new_mid,
            climb_sec=climb_sec,
            descend_sec=descend_sec,
            duration_sec=duration,
            escape_count=ep.escape_count,
            loops_removed=loops_removed,
            raw_path_len=raw_len,
            opt_path_len=opt_len,
        )

    def _add_patch(self, patch: RoutePatch) -> None:
        # Avoid overlapping patches on the same segment; keep the latest breakthrough for an overlapped span.
        kept: list[RoutePatch] = []
        for existing in self._pending_patches:
            if existing.segment_index == patch.segment_index:
                overlaps = not (patch.exit_local <= existing.entry_local or patch.entry_local >= existing.exit_local)
                if overlaps:
                    continue
            kept.append(existing)
        kept.append(patch)
        self._pending_patches = kept

    def commit(self) -> tuple[Route | None, dict[str, Any] | None]:
        """Persist all pending patches safely to `routes_path` and return (new_route, summary)."""
        if not self.enabled or not self._pending_patches or self.routes_path is None:
            return None, None
        if not self.routes_path.exists():
            return None, None
        patches = list(self._pending_patches)
        try:
            raw_doc = json.loads(self.routes_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return None, None
        routes_list = raw_doc.get("routes") if isinstance(raw_doc, dict) else None
        if not isinstance(routes_list, list):
            return None, None
        target_idx = next(
            (i for i, item in enumerate(routes_list) if isinstance(item, dict) and item.get("id") == self.route.id),
            None,
        )
        if target_idx is None:
            return None, None

        orig_route_dict = copy.deepcopy(routes_list[target_idx])
        patched_route_dict, applied = apply_patches_to_route_dict(orig_route_dict, patches)
        if not applied:
            self._pending_patches.clear()
            return None, None

        candidate_doc = copy.deepcopy(raw_doc)
        candidate_doc["routes"][target_idx] = patched_route_dict

        # Strictly validate against routes.schema.json BEFORE writing!
        try:
            schema_path = ConfigStore().schema_dir / "routes.schema.json"
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            errors = validate(candidate_doc, schema)
            if errors:
                if self.on_event is not None:
                    self.on_event("route_optimize_skipped", {"reason": "schema_invalid", "errors": errors[:5]})
                return None, None
            new_route = Route.from_dict(patched_route_dict)
        except Exception as exc:
            if self.on_event is not None:
                self.on_event("route_optimize_skipped", {"reason": str(exc)})
            return None, None

        # Save one-time untouched original backup before first optimization.
        backup_dir = self.routes_path.parent / "route_opt_backups"
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
            orig_backup = backup_dir / f"{self.route.id}.orig.json"
            if not orig_backup.exists():
                orig_backup.write_text(json.dumps(orig_route_dict, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

        # Atomic replace of routes.json.
        tmp_path = self.routes_path.with_suffix(".json.opt.tmp")
        try:
            tmp_path.write_text(json.dumps(candidate_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_path, self.routes_path)
        except OSError as exc:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            if self.on_event is not None:
                self.on_event("route_optimize_skipped", {"reason": f"write_failed:{exc}"})
            return None, None

        self._committed_count += len(applied)
        self._pending_patches.clear()
        summary = {
            "routeId": self.route.id,
            "routeName": self.route.name,
            "patchCount": len(applied),
            "patches": [p.to_summary() for p in applied],
            "backupPath": str(backup_dir / f"{self.route.id}.orig.json"),
            "ts": time.time(),
        }
        try:
            hist_path = self.routes_path.parent / "route_opt_history.jsonl"
            with hist_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(summary, ensure_ascii=False) + "\n")
        except OSError:
            pass

        if self.on_event is not None:
            try:
                total_loops = sum(p.loops_removed for p in applied)
                climbs = sum(1 for p in applied if p.climb_sec >= 0.45)
                self.on_event("route_optimized", {
                    **summary,
                    "message": (
                        f"路线自我优化已保存：{self.route.name} 优化了 {len(applied)} 处卡顿点"
                        f"（消除 {total_loops} 处绕圈"
                        + (f"、补充 {climbs} 处预爬升" if climbs else "")
                        + "），下一圈/下次跑图将自动生效"
                    ),
                })
            except Exception:
                pass

        self.route = new_route
        return new_route, summary


def _fmt_wp(pt: Point, template: Any) -> Any:
    x = round(max(0.0, min(8192.0, float(pt[0]))), 1)
    y = round(max(0.0, min(8192.0, float(pt[1]))), 1)
    if isinstance(template, (list, tuple)):
        return [x, y]
    return {"x": x, "y": y}


def _wp_xy(item: Any) -> Point:
    if isinstance(item, dict):
        return (float(item.get("x", 0.0)), float(item.get("y", 0.0)))
    return (float(item[0]), float(item[1]))


def apply_patches_to_route_dict(route_dict: dict[str, Any], patches: list[RoutePatch]) -> tuple[dict[str, Any], list[RoutePatch]]:
    """Pure function: splice verified patches into a route JSON dict and remap altitudeEvents."""
    out = copy.deepcopy(route_dict)
    applied: list[RoutePatch] = []
    if not patches:
        return out, applied

    # Group by segment_index and apply highest entry_local first so lower indices stay intact.
    by_seg: dict[int, list[RoutePatch]] = {}
    for p in patches:
        by_seg.setdefault(int(p.segment_index), []).append(p)

    segments = out.get("segments")
    if isinstance(segments, list) and segments:
        seg_by_index = {int(seg.get("index", i)): seg for i, seg in enumerate(segments) if isinstance(seg, dict)}
        for seg_idx, seg_patches in by_seg.items():
            seg = seg_by_index.get(seg_idx)
            if seg is None or str(seg.get("action", "move")) != "move":
                continue
            wps = seg.get("waypoints")
            if not isinstance(wps, list) or len(wps) < 4:
                continue
            template = wps[0]
            seg_patches_sorted = sorted(seg_patches, key=lambda p: p.entry_local, reverse=True)
            for patch in seg_patches_sorted:
                if not (0 <= patch.entry_local < patch.exit_local < len(wps)):
                    continue
                old_mid_len = patch.exit_local - patch.entry_local - 1
                new_mid_items = [_fmt_wp(pt, template) for pt in patch.new_mid_waypoints]
                delta = len(new_mid_items) - old_mid_len
                new_exit = patch.exit_local + delta
                wps = wps[:patch.entry_local + 1] + new_mid_items + wps[patch.exit_local:]
                seg["waypoints"] = wps
                _remap_and_inject_altitude_events(seg, wps, patch, delta, new_exit)
                applied.append(patch)
    else:
        # Legacy flat route (waypoints or points)
        key = "waypoints" if isinstance(out.get("waypoints"), list) else ("points" if isinstance(out.get("points"), list) else None)
        if key is not None:
            wps = out[key]
            if len(wps) >= 4:
                template = wps[0]
                for patch in sorted(by_seg.get(0, []), key=lambda p: p.entry_local, reverse=True):
                    if not (0 <= patch.entry_local < patch.exit_local < len(wps)):
                        continue
                    new_mid_items = [_fmt_wp(pt, template) for pt in patch.new_mid_waypoints]
                    wps = wps[:patch.entry_local + 1] + new_mid_items + wps[patch.exit_local:]
                    out[key] = wps
                    applied.append(patch)

    return out, applied


OPT_CLIMB_SENTINEL = "0" * 60 + "c11b"


def _remap_and_inject_altitude_events(
    seg: dict[str, Any],
    wps: list[Any],
    patch: RoutePatch,
    delta: int,
    new_exit: int,
) -> None:
    n_wps = len(wps)
    events = seg.get("altitudeEvents")
    remapped: list[dict[str, Any]] = []
    if isinstance(events, list):
        for raw in events:
            if not isinstance(raw, dict):
                continue
            ev = copy.deepcopy(raw)
            old_at = ev.get("atWaypoint")
            if old_at is not None:
                old_at = int(old_at)
                if old_at > patch.exit_local:
                    new_at = old_at + delta
                elif old_at >= patch.entry_local:
                    # Map interior event to nearest waypoint in the new spliced span.
                    ev_xy = (float(ev.get("x", 0.0)), float(ev.get("y", 0.0)))
                    span = range(patch.entry_local, min(n_wps, new_exit + 1))
                    new_at = min(span, key=lambda idx: _dist(_wp_xy(wps[idx]), ev_xy))
                    if _dist(_wp_xy(wps[new_at]), ev_xy) > 20.0:
                        ev.pop("endScene", None)
                else:
                    new_at = old_at
                new_at = max(0, min(n_wps - 1, new_at))
                ev["atWaypoint"] = new_at
                nx, ny = _wp_xy(wps[new_at])
                ev["x"] = round(nx, 1)
                ev["y"] = round(ny, 1)
                if "endWaypoint" in ev and ev["endWaypoint"] is not None:
                    old_end = int(ev["endWaypoint"])
                    if old_end > patch.exit_local:
                        new_end = old_end + delta
                    elif old_end >= patch.entry_local:
                        new_end = min(new_exit, max(new_at, old_end + delta))
                    else:
                        new_end = old_end
                    ev["endWaypoint"] = max(new_at, min(n_wps - 1, new_end))
            remapped.append(ev)

    # Inject or boost preventive climb event on fly segments if climbing cleared the obstacle.
    if str(seg.get("mode", "")) == "fly" and patch.climb_sec >= 0.45:
        nearby_climb = next(
            (
                ev for ev in remapped
                if str(ev.get("kind", "")) == "climb"
                and abs(int(ev.get("atWaypoint", -999)) - patch.entry_local) <= 2
            ),
            None,
        )
        if nearby_climb is not None:
            old_dur = float(nearby_climb.get("duration", 0.55) or 0.55)
            nearby_climb["duration"] = round(min(2.5, old_dur + patch.climb_sec * 0.6), 2)
            nearby_climb["endScene"] = OPT_CLIMB_SENTINEL
        else:
            cx, cy = _wp_xy(wps[patch.entry_local])
            remapped.append({
                "kind": "climb",
                "x": round(cx, 1),
                "y": round(cy, 1),
                "atWaypoint": patch.entry_local,
                "duration": round(max(0.45, min(2.0, patch.climb_sec)), 2),
                "endScene": OPT_CLIMB_SENTINEL,
            })
        if patch.descend_sec >= 0.45:
            desc_wp = min(n_wps - 1, new_exit)
            has_nearby_desc = any(
                str(ev.get("kind", "")) in ("descend", "land")
                and abs(int(ev.get("atWaypoint", -999)) - desc_wp) <= 4
                for ev in remapped
            )
            if not has_nearby_desc and desc_wp > patch.entry_local:
                dx, dy = _wp_xy(wps[desc_wp])
                remapped.append({
                    "kind": "descend",
                    "x": round(dx, 1),
                    "y": round(dy, 1),
                    "atWaypoint": desc_wp,
                    "duration": round(max(0.45, min(1.5, patch.descend_sec)), 2),
                })

    if remapped:
        remapped.sort(key=lambda e: int(e.get("atWaypoint", 0)))
        seg["altitudeEvents"] = remapped
