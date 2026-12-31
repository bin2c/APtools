"""User-confirmed false-positive feedback store and visual/spatial reinforcement guard.

When a user marks a Star Calendar evidence screenshot as a false positive ("误报"):
1. Its clean target patch is saved into ``<app_data>/star_false_positives/patches/``.
2. Its map coordinate (region, mapX, mapY) and normalized screen coordinate (nx, ny)
   are recorded in ``<app_data>/star_false_positives/index.json``.
3. Both ``StarService`` (auto-route / auto-shiny) and ``star_watcher.py`` hot-reload
   ``index.json`` automatically whenever it changes:
   - Visual hard-negative rejection: blocks candidate patches that strongly resemble
     a previously reported false-positive object (flowers, VFX, mount wings, UI).
   - Map-zone & screen-zone reinforcement: within the immediate reported map spot
     (90 px) or screen spot, disables 1-frame immediate triggers (requiring 2
     consecutive frames) WITHOUT raising the score threshold or tightening
     luminance/edge gates, so real shinies (e.g. 0.84–0.89) are never missed.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

import cv2
import numpy as np


def default_feedback_dir() -> Path:
    override = os.environ.get("APTOOLS_STAR_FEEDBACK_DIR", "").strip()
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "com.aptools.desktop" / "star_false_positives"


def _extract_clean_inner_patch(img_bgr: np.ndarray) -> np.ndarray | None:
    """Return a clean target patch from either a raw 64x64 patch or a legacy ringed evidence PNG."""
    if img_bgr is None or img_bgr.size == 0 or img_bgr.ndim < 3:
        return None
    bgr = img_bgr[:, :, :3]
    h, w = bgr.shape[:2]
    if h < 12 or w < 12:
        return None
    # Raw clean patches saved alongside evidence crops are <= 96x96 with no yellow ring.
    if max(h, w) <= 96:
        return bgr
    # Legacy _evidence.png (~420x420) has a yellow ring RGB(255,224,138) around the target center.
    # Find the yellow ring centroid if present; otherwise use image center, then crop strictly
    # inside the ring (inner radius <= 18px) so the ring pixels themselves never pollute the descriptor.
    b, g, r = bgr[:, :, 0], bgr[:, :, 1], bgr[:, :, 2]
    ring = (r >= 235) & (g >= 200) & (g <= 242) & (b >= 115) & (b <= 165)
    ys, xs = np.where(ring)
    if len(xs) >= 24:
        cx = int(round(float(xs.mean())))
        cy = int(round(float(ys.mean())))
        # Estimate inner radius safely inside the ring
        dists = np.hypot(xs - cx, ys - cy)
        ring_r = float(np.median(dists)) if dists.size else 24.0
        half = max(10, min(20, int(round(ring_r * 0.68))))
    else:
        cx, cy = w // 2, h // 2
        half = 18
    x0 = max(0, cx - half)
    y0 = max(0, cy - half)
    x1 = min(w, cx + half)
    y1 = min(h, cy + half)
    sub = bgr[y0:y1, x0:x1]
    return sub if sub.shape[0] >= 10 and sub.shape[1] >= 10 else None


def _patch_descriptors(patch_bgr: np.ndarray, canon_w: int = 28, canon_h: int = 32) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    if patch_bgr is None or patch_bgr.size == 0 or patch_bgr.shape[0] < 6 or patch_bgr.shape[1] < 6:
        return None
    p = cv2.resize(patch_bgr[:, :, :3], (canon_w, canon_h), interpolation=cv2.INTER_AREA)
    bgr_f = p.astype(np.float32).reshape(-1)
    bgr_f = bgr_f - float(bgr_f.mean())
    bgr_norm = float(np.linalg.norm(bgr_f))
    if bgr_norm <= 1e-5:
        return None
    bgr_unit = bgr_f / bgr_norm

    gray_f = cv2.cvtColor(p, cv2.COLOR_BGR2GRAY).astype(np.float32).reshape(-1)
    gray_f = gray_f - float(gray_f.mean())
    gray_norm = float(np.linalg.norm(gray_f))
    gray_unit = (gray_f / gray_norm) if gray_norm > 1e-5 else np.zeros_like(gray_f)

    hsv = cv2.cvtColor(p, cv2.COLOR_BGR2HSV)
    hs_hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256]).astype(np.float32)
    cv2.normalize(hs_hist, hs_hist, alpha=0.0, beta=1.0, norm_type=cv2.NORM_L2)
    return bgr_unit, gray_unit, hs_hist


class StarFalsePositiveGuard:
    """Hot-reloading hard-negative visual + spatial/screen zone reinforcement guard."""

    def __init__(
        self,
        feedback_dir: Path | str | None = None,
        *,
        reload_interval_sec: float = 2.0,
        map_radius: float = 90.0,
        screen_radius: float = 0.045,
        canon_w: int = 28,
        canon_h: int = 32,
    ):
        self.feedback_dir = Path(feedback_dir) if feedback_dir else default_feedback_dir()
        self.reload_interval_sec = max(0.2, float(reload_interval_sec))
        self.map_radius = float(map_radius)
        self.screen_radius = float(screen_radius)
        self._canon_w = int(canon_w)
        self._canon_h = int(canon_h)
        self._lock = threading.RLock()
        self._last_check_at = float("-inf")
        self._last_mtime: float | None = None
        self._rules: list[dict[str, Any]] = []
        self._neg_patches: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]] = []

    @property
    def index_path(self) -> Path:
        return self.feedback_dir / "index.json"

    def maybe_reload(self, *, force: bool = False) -> None:
        now = time.monotonic()
        with self._lock:
            if not force and (now - self._last_check_at) < self.reload_interval_sec:
                return
            self._last_check_at = now
            idx = self.index_path
            if not idx.is_file():
                if self._rules or self._neg_patches:
                    self._rules = []
                    self._neg_patches = []
                    self._last_mtime = None
                return
            try:
                mtime = idx.stat().st_mtime
            except OSError:
                return
            if not force and self._last_mtime is not None and mtime == self._last_mtime:
                return
            try:
                raw = json.loads(idx.read_text(encoding="utf-8-sig"))
            except Exception:
                return
            rules = raw.get("rules", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            valid_rules: list[dict[str, Any]] = []
            neg_patches: list[tuple[str, np.ndarray, np.ndarray, np.ndarray]] = []
            for item in rules:
                if not isinstance(item, dict):
                    continue
                valid_rules.append(item)
                pfile = str(item.get("patchFile") or "").strip()
                if not pfile:
                    continue
                ppath = Path(pfile)
                if not ppath.is_absolute():
                    ppath = self.feedback_dir / ppath
                if not ppath.is_file():
                    continue
                try:
                    buf = np.fromfile(str(ppath), dtype=np.uint8)
                    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
                    clean = _extract_clean_inner_patch(img)
                    desc = _patch_descriptors(clean, self._canon_w, self._canon_h) if clean is not None else None
                    if desc is not None:
                        neg_patches.append((str(item.get("id") or ppath.stem), desc[0], desc[1], desc[2]))
                except Exception:
                    continue
            self._rules = valid_rules
            self._neg_patches = neg_patches
            self._last_mtime = mtime

    @property
    def rule_count(self) -> int:
        self.maybe_reload()
        with self._lock:
            return len(self._rules)

    def matches_negative_patch(
        self,
        patch_bgr: np.ndarray,
        *,
        pos_gray_ncc: float = 0.0,
    ) -> tuple[bool, str]:
        """Return (True, rule_id) if patch strongly matches a user-reported false positive."""
        self.maybe_reload()
        with self._lock:
            patches = list(self._neg_patches)
        if not patches:
            return False, ""
        desc = _patch_descriptors(patch_bgr, self._canon_w, self._canon_h)
        if desc is None:
            return False, ""
        cand_bgr, cand_gray, cand_hs = desc
        for rule_id, neg_bgr, neg_gray, neg_hs in patches:
            bgr_ncc = float(np.dot(cand_bgr, neg_bgr))
            gray_ncc = float(np.dot(cand_gray, neg_gray))
            hs_corr = float(cv2.compareHist(cand_hs, neg_hs, cv2.HISTCMP_CORREL))
            # Strong color + texture match to a learned false-positive object
            if bgr_ncc >= 0.72 and hs_corr >= 0.75:
                return True, rule_id
            # Strong structural match that rivals or beats the canonical starcolor template
            if gray_ncc >= 0.76 and gray_ncc >= pos_gray_ncc - 0.05 and hs_corr >= 0.60:
                return True, rule_id
        return False, ""

    def is_reinforced_zone(
        self,
        *,
        region: str = "",
        map_x: float | None = None,
        map_y: float | None = None,
        nx: float | None = None,
        ny: float | None = None,
    ) -> tuple[bool, str]:
        """Check whether the current map neighborhood or screen spot has prior false-positive reports."""
        self.maybe_reload()
        with self._lock:
            rules = list(self._rules)
        if not rules:
            return False, ""
        reg = str(region or "").strip().lower()
        has_map = (
            bool(reg)
            and map_x is not None
            and map_y is not None
            and math.isfinite(float(map_x))
            and math.isfinite(float(map_y))
        )
        has_screen = (
            nx is not None
            and ny is not None
            and math.isfinite(float(nx))
            and math.isfinite(float(ny))
        )
        for item in rules:
            if has_map:
                r_reg = str(item.get("region") or "").strip().lower()
                rx, ry = item.get("mapX"), item.get("mapY")
                if r_reg == reg and rx is not None and ry is not None:
                    try:
                        if math.hypot(float(map_x) - float(rx), float(map_y) - float(ry)) <= self.map_radius:
                            return True, f"map_zone:{item.get('id', '')}"
                    except (TypeError, ValueError):
                        pass
            if has_screen:
                rnx, rny = item.get("nx"), item.get("ny")
                if rnx is not None and rny is not None:
                    try:
                        if (abs(float(nx) - float(rnx)) <= self.screen_radius
                                and abs(float(ny) - float(rny)) <= self.screen_radius):
                            return True, f"screen_zone:{item.get('id', '')}"
                    except (TypeError, ValueError):
                        pass
        return False, ""
