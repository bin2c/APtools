"""Shared-frame wrapper around the proven ``engine/geo_locator.py`` tracker.

The service never captures or injects input; it consumes a frame already
obtained from CaptureHub and returns a 8192-space position fix.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
from pathlib import Path
import sys
import threading
from typing import Callable

import cv2
import numpy as np

_ENGINE_DIR = Path(__file__).resolve().parents[2]
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))

from geo_locator import TRACK_SCORE, TerrainMatch, TerrainTracker  # noqa: E402

REGIONS = ("xysg", "fls", "xll")


@dataclass(frozen=True)
class LocatorFix:
    region: str
    x: float
    y: float
    confidence: float
    heading: float | None = None
    ts: float = 0.0
    detailed: bool = False


_DIRECTIONS = np.deg2rad(np.arange(0, 360, 2))
_BODY_ROTATIONS = np.exp(-1j * _DIRECTIONS[:, None])


def minimap_heading(crop: np.ndarray) -> float | None:
    """Fit the centre arrow as a notched chevron. A hull loses the tail and can reverse yaw."""
    if crop is None or not crop.size:
        return None
    if crop.shape[:2] == (290, 310):
        patch = crop[122:167, 131:176]
    else:
        h, w = crop.shape[:2]
        r = max(1, int(min(h, w) * .08))
        patch = cv2.resize(crop[h//2-r:h//2+r, w//2-r:w//2+r], (45, 45))
    gold = cv2.inRange(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV), (8, 78, 203), (30, 255, 255))
    count, labels, stats, centers = cv2.connectedComponentsWithStats(gold)
    candidates = [k for k in range(1, count) if 42 <= stats[k, 4] <= 200
                  and math.dist(centers[k], (22, 22)) < 6]
    if len(candidates) != 1:
        return None
    i = candidates[0]
    x, y = centers[i]
    yy, xx = np.where(labels == i)
    rotated = _BODY_ROTATIONS * ((xx - x) + 1j * (yy - y))
    side = np.abs(rotated.imag)
    inside = (rotated.real <= 10.7 - 2.2 * side) & (rotated.real >= -1.5 - .75 * side)
    votes = inside.sum(axis=1).astype(float)
    for k in range(1, count):
        if stats[k, 4] <= 12 and 4 <= math.dist(centers[k], centers[i]) <= 10:
            dx, dy = centers[i] - centers[k]
            votes += 7 * np.cos(_DIRECTIONS - math.atan2(dy, dx))
    winner = int(votes.argmax())
    if inside[winner].mean() < .56 or votes[winner] - np.roll(votes, -winner)[15:-14].max() < 3:
        return None
    return float(2 * winner)


class LocatorService:
    """20 Hz-style frame-driven locator (search runs on a single worker)."""

    tracking_min_score = TRACK_SCORE

    def __init__(
        self,
        maps: dict[str, np.ndarray] | None = None,
        *,
        maps_dir: Path | str | None = None,
        tracker: TerrainTracker | None = None,
        clock: Callable[[], float] = __import__("time").monotonic,
        search_retry_sec: float = 0.15,
        hold_grace_sec: float = 1.2,
    ):
        self.clock = clock
        self.search_retry_sec = float(search_retry_sec)
        self.hold_grace_sec = float(hold_grace_sec)
        self.maps_dir = Path(maps_dir) if maps_dir else _ENGINE_DIR / "maps_cache"
        if tracker is None:
            if maps is None:
                maps = load_tracking_maps(self.maps_dir)
            if not maps:
                raise FileNotFoundError(f"未找到离线定位缓存: {self.maps_dir}")
            tracker = TerrainTracker(maps, self.maps_dir)
        self.tracker = tracker
        self.future = None
        self.next_search = 0.0
        self.circle: tuple[int, int, int] | None = None
        self.context = None
        self._last_fix: LocatorFix | None = None
        self._last_fix_at = float("-inf")
        self._last_good_heading: float | None = None
        self._last_heading_at = float("-inf")
        self._pending_jump_heading: float | None = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="auto-locator")
        self._closed = False
        self._scan_hint = None
        self._landing_hint = None
        self._overview_pending = None

    def _to_fix(self, hit: TerrainMatch | tuple, ts: float, crop: np.ndarray | None) -> LocatorFix:
        raw_heading = minimap_heading(crop) if crop is not None else None
        heading = raw_heading
        if raw_heading is not None:
            if self._last_good_heading is not None and (ts - self._last_heading_at) <= 0.45:
                diff = abs(((raw_heading - self._last_good_heading + 180.0) % 360.0) - 180.0)
                if diff > 65.0:
                    # Reject single-frame gold-arrow glitch; accept only if confirmed on 2 consecutive frames.
                    if self._pending_jump_heading is not None:
                        pdiff = abs(((raw_heading - self._pending_jump_heading + 180.0) % 360.0) - 180.0)
                        if pdiff <= 35.0:
                            self._last_good_heading = raw_heading
                            self._last_heading_at = ts
                            self._pending_jump_heading = None
                            heading = raw_heading
                        else:
                            self._pending_jump_heading = raw_heading
                            heading = self._last_good_heading
                    else:
                        self._pending_jump_heading = raw_heading
                        heading = self._last_good_heading
                else:
                    self._last_good_heading = raw_heading
                    self._last_heading_at = ts
                    self._pending_jump_heading = None
            else:
                self._last_good_heading = raw_heading
                self._last_heading_at = ts
                self._pending_jump_heading = None
        elif self._last_good_heading is not None and ts - self._last_heading_at <= 3.0:
            heading = self._last_good_heading
        if isinstance(hit, tuple):
            # TerrainTracker.accept() returns ((region, x, y), score)
            pos, score = hit
            region, x, y = pos
            detailed = bool(getattr(getattr(self.tracker, "last", None), "detailed", False))
        else:
            region, x, y = hit.position
            score = hit.score
            detailed = bool(getattr(hit, "detailed", False))
        fix = LocatorFix(str(region), float(x), float(y), float(score), heading, ts, detailed)
        self._last_fix = fix
        self._last_fix_at = ts
        self._scan_hint = None
        self._landing_hint = None
        return fix

    def expect_landing(self, region, x, y):
        # A pre-teleport search must not seed the new position or direction.
        self.reset()
        self._landing_hint = (region, x / 8., y / 8.)
        self._next_hint_at = float("-inf")

    def _find_landing(self, crop):
        region, x, y = self._landing_hint
        tracker = self.tracker
        if region not in tracker.fine_detail and region not in tracker.images:
            return None
        image, clean, _, fogged = tracker._prepare(crop)
        if fogged:
            return None
        scales = (1.70, 1.74, 1.78, 1.62, 1.86, 1.94, 2.00)
        best = None
        if region in tracker.fine_detail:
            for scale in scales:
                hint = TerrainMatch(0., region, x, y, scale, detailed=True)
                hit = tracker._local(image, clean, hint, 21)
                if hit and hit.score >= .55 and (best is None or hit.score > best.score):
                    best = hit
                    if hit.score >= .67:
                        break
        # Fallback to d8 overview map when fine_detail tile differs from live minimap (e.g. tp_xysg_07 lake island).
        if best is None and region in tracker.images:
            for scale in scales:
                hint = TerrainMatch(0., region, x, y, scale, detailed=False)
                hit = tracker._local(image, clean, hint, 21)
                if hit and hit.score >= .54 and (best is None or hit.score > best.score):
                    best = hit
                    if hit.score >= .67:
                        break
        return best

    def _nearby_proposal(self, crop, now):
        """Reacquire a recent detailed lock locally, then require another live frame."""
        tracker = self.tracker
        last = getattr(tracker, "last", None)
        if not getattr(last, "detailed", False) or self._landing_hint is not None:
            return None
        age = now - tracker.last_at
        if not tracker.HOLD_SECONDS < age <= tracker.NEARBY_RECOVERY_SECONDS:
            return None
        if now < getattr(self, "_next_nearby_at", 0.):
            return None
        self._next_nearby_at = now + .35
        image, mask, _, fogged = tracker._prepare(crop)
        if fogged:
            return None
        hit = tracker._local(image, mask, last, 21.)
        if (hit is not None and hit.region == last.region and hit.score >= .55
                and (hit.x - last.x)**2 + (hit.y - last.y)**2 <= 21.**2):
            return hit
        return None

    def hint_after_scan(self, region, x, y, now):
        # Search origin only. Never publish the old pre-combat pose as a new fix.
        self._scan_hint = (TerrainMatch(0., region, x / 8., y / 8., 1.70), now)

    def _recover_overview(self, crop, now, previous):
        """Require two strong, distinct local observations before switching map layers."""
        tracker = self.tracker
        anchor = getattr(tracker, "last", None)
        scan = self._scan_hint
        if scan and 0 <= now - scan[1] <= 3.0:
            anchor = scan[0]
        elif not getattr(anchor, "detailed", False) or not 0 < now - tracker.last_at <= tracker.HOLD_SECONDS:
            return None
        if self._landing_hint is not None or anchor.region not in getattr(tracker, "images", {}):
            return None
        image, clean, _, fogged = tracker._prepare(crop)
        if fogged:
            return None
        template = tracker._template(image, clean, anchor.scale)
        hits = tracker._peaks(anchor.region, anchor.scale, *template,
                              around=(anchor.x, anchor.y, 16), count=2, distinct=8)
        if not hits:
            return None
        hit = hits[0]
        if (not hit.score >= .70 or (len(hits) > 1 and hit.score - hits[1].score < .10)
                or math.hypot(hit.x - anchor.x, hit.y - anchor.y) > 10):
            return None
        if previous:
            old, sampled = previous
            if (old.region == hit.region and 0 < now - sampled <= .35
                    and math.hypot(old.x - hit.x, old.y - hit.y) <= 4):
                return tracker.accept(hit, now)
        self._overview_pending = (hit, now)
        return None

    def locate(self, frame: np.ndarray, ts: float | None = None) -> LocatorFix | None:
        previous, self._overview_pending = self._overview_pending, None
        if frame is None or frame.size == 0 or self._closed:
            return None
        now = self.clock() if ts is None else float(ts)
        tracker = self.tracker
        context = (frame.shape[1], frame.shape[0])
        if context != self.context:
            if self.context is not None:
                self._scan_hint = None
            previous = None
            self.context = context
            tracker.reset()
            self.circle = tracker.minimap_circle_prior(*context)
            self.next_search = 0.0
            if self.future is not None:
                self.future[0].cancel()
                self.future = None
        self.last_miss = "minimap_crop_unavailable"
        crop = tracker.minimap(frame, self.circle)
        if crop is None:
            return None
        fix = tracker.track(crop, now)
        if not tracker.visible:
            self.last_miss = "minimap_hidden"
            tracker.candidate = None
            return None
        self.last_miss = "terrain_unmatched"
        if fix is None:
            fix = self._recover_overview(crop, now, previous)
        if fix is None and tracker.candidate is not None:
            proposal, sampled = tracker.candidate
            if now - sampled > tracker.HOLD_SECONDS:
                tracker.candidate = None
            else:
                fix = tracker.confirm(proposal, crop, sampled, now)
        if fix is None and tracker.candidate is None:
            proposal = self._nearby_proposal(crop, now)
            if proposal is not None:
                tracker.candidate = (proposal, now)
                self.last_miss = "nearby_confirming"
                return None
        if (fix is None and tracker.candidate is None and getattr(self,"_landing_hint",None)
                and now >= self._next_hint_at):
            self._next_hint_at = now + .65
            proposal = self._find_landing(crop)
            if proposal is not None:
                # Confirm on a second live frame. Never treat an expected spawn as a measured position.
                tracker.candidate = (proposal, now)
                return None
        if self.future is not None and self.future[0].done():
            task, sampled = self.future
            self.future = None
            if fix is None and tracker.candidate is None and sampled is not None:
                try:
                    fix = tracker.confirm(task.result(), crop, sampled, now)
                except Exception:
                    fix = None
        if fix is None and tracker.candidate is None and self.future is None and now >= self.next_search:
            self.future = (self._pool.submit(tracker.find, crop.copy()), now)
            self.next_search = now + self.search_retry_sec
        if fix is not None:
            self._overview_pending = None
            self.last_miss = ""
            return self._to_fix(fix, now, crop)
        return None

    def last_fix(self) -> LocatorFix | None:
        return self._last_fix

    def reset(self) -> None:
        self.tracker.reset()
        self._overview_pending = None
        self._next_nearby_at = 0.
        self._scan_hint = None
        self._landing_hint = None
        if self.future is not None:
            self.future[0].cancel()
        self.context = None
        self.future = None
        self._last_fix = None
        self._last_good_heading = None
        self._pending_jump_heading = None
        self._last_heading_at = float("-inf")
        self.next_search = 0.0

    def close(self) -> None:
        self._closed = True
        if self.future is not None:
            self.future[0].cancel()
            self.future = None
        self._pool.shutdown(wait=False, cancel_futures=True)


def load_tracking_maps(maps_dir: Path) -> dict[str, np.ndarray]:
    loaded: dict[str, np.ndarray] = {}
    for region in REGIONS:
        path = Path(maps_dir) / f"{region}_z7_d8.png"
        if path.is_file():
            image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
            if image is not None:
                loaded[region] = image
    return loaded
