"""APtools native Starcolor (星彩/闪) badge detector on the shared frame bus.

Independent two-stage CIE Lab computer-vision pipeline:
1. Scale-free dual-blob & violet-gold seam region proposal in perceptual CIE Lab
   space (compact lavender body paired with lower gold rim, plus gold-rim and
   boundary-seam paths so icons over solid purple or yellow terrain are retained).
2. Coarse-to-fine local masked Lab alignment (12x14 -> 24x28) followed by
   eroded-core perceptual Lab correlation, chromatic polarity verification,
   luminance structure NCC, Sobel edge sharpness, and user false-positive guard.

This module has no input code path and is evaluated at highest interrupt priority.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
import time
from typing import Callable

import cv2
import numpy as np

from ..core.config_schema import default_store
from .star_feedback import StarFalsePositiveGuard

try:
    from engine.geo_locator import hide_star_minimap, prior_circle
except ImportError:
    from geo_locator import hide_star_minimap, prior_circle

ROOT = Path(__file__).resolve().parents[3]

DEFAULT_LAB_RANGES: dict[str, tuple[int, int, int]] = {
    "lavender_low": (90, 134, 0),
    "lavender_high": (255, 255, 119),
    "gold_low": (96, 112, 138),
    "gold_high": (255, 158, 255),
}


@dataclass(frozen=True)
class StarDetection:
    triggered: bool
    score: float | None
    x: float | None
    y: float | None
    full_x: float | None
    full_y: float | None
    scan_width: int
    scan_height: int
    reason: str | None
    latency_ms: float
    ts: float
    peaks: tuple[tuple[float, float, float], ...] = ()


class StarcolorMarker:
    """APtools CIE Lab dual-blob proposal + coarse-to-fine structural badge detector."""

    def __init__(
        self,
        source_bgra: np.ndarray,
        *,
        min_icon_height: int | None = None,
        max_icon_height: int | None = None,
        lab: dict | None = None,
        feedback_guard: StarFalsePositiveGuard | None = None,
        # Optional legacy kwargs accepted silently for config compatibility
        icon_heights=None,
        sample_points: int = 96,
        hsv: dict | None = None,
    ):
        del sample_points, hsv
        if source_bgra is None or source_bgra.ndim != 3 or source_bgra.shape[2] < 4:
            raise ValueError("星彩模板需要带透明通道的 RGBA PNG")

        if min_icon_height is None and icon_heights:
            min_icon_height = max(8, min(int(v) for v in icon_heights))
        if max_icon_height is None and icon_heights:
            max_icon_height = min(96, max(int(v) for v in icon_heights))
        self.min_icon_height = max(8, int(min_icon_height if min_icon_height is not None else 9))
        self.max_icon_height = max(self.min_icon_height + 4, int(max_icon_height if max_icon_height is not None else 84))
        self.feedback_guard = feedback_guard if feedback_guard is not None else StarFalsePositiveGuard()

        lab_cfg = lab or {}
        self.lab_lavender_low = np.array(lab_cfg.get("lavender_low", DEFAULT_LAB_RANGES["lavender_low"]), dtype=np.uint8)
        self.lab_lavender_high = np.array(lab_cfg.get("lavender_high", DEFAULT_LAB_RANGES["lavender_high"]), dtype=np.uint8)
        self.lab_gold_low = np.array(lab_cfg.get("gold_low", DEFAULT_LAB_RANGES["gold_low"]), dtype=np.uint8)
        self.lab_gold_high = np.array(lab_cfg.get("gold_high", DEFAULT_LAB_RANGES["gold_high"]), dtype=np.uint8)

        src_h, src_w = source_bgra.shape[:2]
        self._aspect = float(src_w) / max(1.0, float(src_h))

        # Coarse 12x14 CIE Lab template for fast local proposal alignment
        self._coarse_w = 12
        self._coarse_h = 14
        coarse_bgra = cv2.resize(source_bgra, (self._coarse_w, self._coarse_h), interpolation=cv2.INTER_AREA)
        self._coarse_mask = (coarse_bgra[:, :, 3] >= 220).astype(np.uint8) * 255
        self._coarse_tpl_lab = cv2.cvtColor(coarse_bgra[:, :, :3], cv2.COLOR_BGR2LAB)

        # Fine 24x28 canonical template for perceptual Lab correlation & structural verification
        self._canon_w = 24
        self._canon_h = 28
        fine_bgra = cv2.resize(source_bgra, (self._canon_w, self._canon_h), interpolation=cv2.INTER_AREA)
        raw_core = (fine_bgra[:, :, 3] >= 230).astype(np.uint8)
        cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
        eroded = cv2.erode(raw_core, cross, iterations=1)
        self._alpha_core = (eroded > 0) if int(eroded.sum()) >= 72 else (raw_core > 0)
        self._canon_alpha = fine_bgra[:, :, 3] >= 200
        self._fine_mask = (self._alpha_core.astype(np.uint8) * 255)

        fine_bgr = fine_bgra[:, :, :3]
        self._fine_tpl_lab_u8 = cv2.cvtColor(fine_bgr, cv2.COLOR_BGR2LAB)
        fine_lab = self._fine_tpl_lab_u8.astype(np.float32)
        fine_gray = cv2.cvtColor(fine_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)

        # Weighted perceptual CIE Lab vector (emphasizes a*/b* chromatic opposition over L*)
        self._lab_weights = np.array([0.55, 1.35, 1.35], dtype=np.float32)
        t_lab = fine_lab[self._alpha_core] * self._lab_weights
        t_lab = t_lab - t_lab.mean(axis=0, keepdims=True)
        self._canon_lab_unit = t_lab / (float(np.linalg.norm(t_lab)) + 1e-6)

        # Canonical BGR core vector (guards against cool-over-warm Lab b*-only false positives in FLS)
        t_bgr = fine_bgr.astype(np.float32)[self._alpha_core]
        t_bgr = t_bgr - t_bgr.mean(axis=0, keepdims=True)
        self._canon_bgr_unit = t_bgr / (float(np.linalg.norm(t_bgr)) + 1e-6)

        # Canonical luminance vector for structural verification
        tg = fine_gray[self._canon_alpha] - float(fine_gray[self._canon_alpha].mean())
        self._canon_gray_unit = tg / (float(np.linalg.norm(tg)) + 1e-6)

        # Template chromatic sub-regions for verifying violet-over-gold polarity & HSV purity
        self._tpl_lav_mask = self._alpha_core & (fine_lab[:, :, 1] >= 134.0) & (fine_lab[:, :, 2] <= 118.0)
        self._tpl_gld_mask = self._canon_alpha & (fine_lab[:, :, 2] >= 138.0) & (fine_lab[:, :, 0] >= 95.0)

        self.min_gray_ncc = 0.40
        self.min_grad_p90 = 98.0
        self.min_v_span = 36.0
        self.min_bgr_corr = 0.74
        self.min_lav_a = 135.0
        self.max_lav_b = 118.0
        self.min_gold_lav_db = 32.0
        self.min_lav_hsv_frac = 0.42
        self.min_gld_hsv_frac = 0.40
        self._seam_kernel = np.ones((3, 3), dtype=np.uint8)

    def _propose_regions(self, frame_lab: np.ndarray, *, max_proposals: int = 72) -> list[tuple[float, float, float]]:
        """Propose scale-free candidate badge centers and heights ``(cx, cy, h_est)``."""
        lav = cv2.inRange(frame_lab, self.lab_lavender_low, self.lab_lavender_high)
        gld = cv2.inRange(frame_lab, self.lab_gold_low, self.lab_gold_high)
        if not cv2.countNonZero(lav) or not cv2.countNonZero(gld):
            return []

        fh, fw = frame_lab.shape[:2]
        min_h = float(self.min_icon_height)
        max_h = float(self.max_icon_height)
        max_dim = int(round(max_h * 1.25))
        props: list[tuple[float, float, float]] = []

        def _register(cx: float, cy: float, h_est: float) -> None:
            if len(props) >= max_proposals:
                return
            h_clamped = max(min_h, min(max_h, float(h_est)))
            for px, py, ph in props:
                tol = max(6.0, ph * 0.40)
                if abs(cx - px) <= tol and abs(cy - py) <= tol and abs(h_clamped - ph) <= ph * 0.40:
                    return
            props.append((cx, cy, h_clamped))

        # Path A: Compact lavender body blobs paired with lower-adjacent gold rim
        n_l, _lbl_l, stats_l, _ = cv2.connectedComponentsWithStats(lav, connectivity=8)
        for i in range(1, n_l):
            vx, vy, vw, vh, area = (int(stats_l[i, k]) for k in range(5))
            if area < 6 or area > 4800 or vw > max_dim or vh > max_dim or vh < 3 or vw < 3:
                continue
            gx0 = max(0, vx - max(2, int(round(vw * 0.30))))
            gx1 = min(fw, vx + vw + max(2, int(round(vw * 0.45))))
            gy0 = max(0, vy + int(round(vh * 0.38)))
            gy1 = min(fh, vy + vh + max(3, int(round(vh * 0.80))))
            if not cv2.countNonZero(gld[gy0:gy1, gx0:gx1]):
                continue
            h_est = max(vh / 0.65, vw / (0.62 * self._aspect))
            _register(vx + vw * 0.52, vy + h_est * 0.44, h_est)

        # Path B: Compact gold rim blobs paired with upper lavender body (resilient on purple backgrounds)
        n_g, _lbl_g, stats_g, _ = cv2.connectedComponentsWithStats(gld, connectivity=8)
        for i in range(1, n_g):
            gx, gy, gw, gh, area = (int(stats_g[i, k]) for k in range(5))
            if area < 4 or area > 3800 or gw > max_dim or gh > max_dim or gw < 3 or gh < 2:
                continue
            lx0 = max(0, gx - max(2, int(round(gw * 0.35))))
            lx1 = min(fw, gx + gw + max(2, int(round(gw * 0.35))))
            ly0 = max(0, gy - max(4, int(round(max(gw, gh * 1.6) * 1.25))))
            ly1 = min(fh, gy + max(2, int(round(gh * 0.55))))
            if not cv2.countNonZero(lav[ly0:ly1, lx0:lx1]):
                continue
            h_est = max(gw / (0.82 * self._aspect), gh / 0.44)
            _register(gx + gw * 0.48, gy + gh * 0.5 - h_est * 0.28, h_est)

        # Path C: Violet-gold seam components (resilient when both backgrounds merge with large blobs)
        if len(props) < max_proposals // 2:
            seam = cv2.bitwise_and(cv2.dilate(lav, self._seam_kernel), cv2.dilate(gld, self._seam_kernel))
            n_s, _lbl_s, stats_s, _ = cv2.connectedComponentsWithStats(seam, connectivity=8)
            for i in range(1, n_s):
                sx, sy, sw, sh, area = (int(stats_s[i, k]) for k in range(5))
                if area < 5 or area > 2600 or sw > max_dim or sh > max_dim:
                    continue
                h_est = max(sw / (0.78 * self._aspect), sh * 1.35)
                _register(sx + sw * 0.5, sy + sh * 0.5 - h_est * 0.12, h_est)

        return props

    def _align_in_roi(self, roi_lab: np.ndarray, cand_h: int, *, coarse: bool) -> tuple[float, int, int, int, int] | None:
        cand_w = max(8, int(round(cand_h * self._aspect)))
        if cand_h > roi_lab.shape[0] or cand_w > roi_lab.shape[1]:
            return None
        tw, th = (self._coarse_w, self._coarse_h) if coarse else (self._canon_w, self._canon_h)
        tpl = self._coarse_tpl_lab if coarse else self._fine_tpl_lab_u8
        msk = self._coarse_mask if coarse else self._fine_mask
        sx = tw / float(cand_w)
        sy = th / float(cand_h)
        rw = max(tw, int(round(roi_lab.shape[1] * sx)))
        rh = max(th, int(round(roi_lab.shape[0] * sy)))
        interp = cv2.INTER_AREA if sy < 1.0 else cv2.INTER_LINEAR
        roi_scaled = cv2.resize(roi_lab, (rw, rh), interpolation=interp)
        res = cv2.matchTemplate(roi_scaled, tpl, cv2.TM_CCOEFF_NORMED, mask=msk)
        res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        return float(max_val), int(round(max_loc[0] / sx)), int(round(max_loc[1] / sy)), cand_w, cand_h

    def _score_lab_patch(self, patch_bgr: np.ndarray) -> float:
        """Compute eroded-core dual-space Lab+BGR correlation with chromatic polarity & HSV purity gates.

        Calibrated across real XYSG & FLS starcolor captures (9px distant to 36px close) to reject
        FLS false positives (cool sky/slate roofs/shadows over golden wheat/brick/flowers) while
        keeping 100% recall on genuine lavender-over-gold starcolor icons.
        """
        p = cv2.resize(patch_bgr, (self._canon_w, self._canon_h), interpolation=cv2.INTER_LINEAR)
        p_lab = cv2.cvtColor(p, cv2.COLOR_BGR2LAB).astype(np.float32)

        if np.any(self._tpl_lav_mask) and np.any(self._tpl_gld_mask):
            lav_a = float(p_lab[:, :, 1][self._tpl_lav_mask].mean())
            lav_b = float(p_lab[:, :, 2][self._tpl_lav_mask].mean())
            gld_b = float(p_lab[:, :, 2][self._tpl_gld_mask].mean())
            if lav_a < self.min_lav_a or lav_b > self.max_lav_b or (gld_b - lav_b) < self.min_gold_lav_db:
                return 0.0
            # Verify genuine lavender hue/saturation in body and gold hue/saturation in rim
            p_hsv = cv2.cvtColor(p, cv2.COLOR_BGR2HSV)
            lh = p_hsv[:, :, 0][self._tpl_lav_mask]
            ls = p_hsv[:, :, 1][self._tpl_lav_mask]
            lv = p_hsv[:, :, 2][self._tpl_lav_mask]
            lav_hsv_frac = float(((lh >= 102) & (lh <= 158) & (ls >= 32) & (lv >= 100)).mean())
            if lav_hsv_frac < self.min_lav_hsv_frac:
                return 0.0
            gh = p_hsv[:, :, 0][self._tpl_gld_mask]
            gs = p_hsv[:, :, 1][self._tpl_gld_mask]
            gv = p_hsv[:, :, 2][self._tpl_gld_mask]
            gld_hsv_frac = float(((gh >= 10) & (gh <= 42) & (gs >= 38) & (gv >= 110)).mean())
            if gld_hsv_frac < self.min_gld_hsv_frac:
                return 0.0

        pl = p_lab[self._alpha_core] * self._lab_weights
        pl = pl - pl.mean(axis=0, keepdims=True)
        pl_norm = float(np.linalg.norm(pl))
        if pl_norm <= 1e-5:
            return 0.0
        s_lab = float(np.sum(pl * self._canon_lab_unit) / pl_norm)

        pb = p.astype(np.float32)[self._alpha_core]
        pb = pb - pb.mean(axis=0, keepdims=True)
        pb_norm = float(np.linalg.norm(pb))
        if pb_norm <= 1e-5:
            return 0.0
        s_bgr = float(np.sum(pb * self._canon_bgr_unit) / pb_norm)
        if s_bgr < self.min_bgr_corr:
            return 0.0

        return float(min(s_lab, 0.55 * s_lab + 0.45 * s_bgr))

    def verify_patch(self, frame_bgr: np.ndarray, x0: int, y0: int, w: int, h: int, *, strict: bool = False) -> bool:
        """Verify matched box has real 2D starcolor icon luminance structure, sharpness, and passes FP guard."""
        fh, fw = frame_bgr.shape[:2]
        x0_c = max(0, int(x0))
        y0_c = max(0, int(y0))
        x1_c = min(fw, x0_c + int(w))
        y1_c = min(fh, y0_c + int(h))
        patch = frame_bgr[y0_c:y1_c, x0_c:x1_c]
        if patch.shape[0] < 6 or patch.shape[1] < 6:
            return False
        min_v = 45.0 if strict else self.min_v_span
        min_ncc = 0.48 if strict else self.min_gray_ncc
        min_grad = 120.0 if strict else self.min_grad_p90
        p_canon = cv2.resize(patch, (self._canon_w, self._canon_h), interpolation=cv2.INTER_LINEAR)
        p_gray = cv2.cvtColor(p_canon, cv2.COLOR_BGR2GRAY).astype(np.float32)
        vals = p_gray[self._canon_alpha]
        v_span = float(np.percentile(vals, 95) - np.percentile(vals, 15))
        if v_span < min_v:
            return False
        pg = vals - float(vals.mean())
        pg_norm = float(np.linalg.norm(pg))
        if pg_norm <= 1e-5:
            return False
        gray_ncc = float(np.dot(self._canon_gray_unit, pg) / pg_norm)
        if gray_ncc < min_ncc:
            return False
        gx = cv2.Sobel(p_gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(p_gray, cv2.CV_32F, 0, 1, ksize=3)
        grad_p90 = float(np.percentile(np.hypot(gx, gy)[2:-2, 2:-2], 90))
        if grad_p90 < min_grad:
            return False
        if self.feedback_guard is not None:
            neg_hit, _rule_id = self.feedback_guard.matches_negative_patch(patch, pos_gray_ncc=gray_ncc)
            if neg_hit:
                return False
        return True

    def _evaluate_proposals(
        self,
        frame_bgr: np.ndarray,
        *,
        verify_threshold: float,
        strict: bool,
        budget_ms: float,
    ) -> list[tuple[float, float, float, int, int, int, int]]:
        if frame_bgr is None or frame_bgr.size == 0:
            return []
        deadline = time.perf_counter() + max(0.05, float(budget_ms) / 1000.0) if budget_ms > 0 else float("inf")
        fh, fw = frame_bgr.shape[:2]
        frame_lab = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2LAB)
        proposals = self._propose_regions(frame_lab)
        if not proposals:
            return []

        hits: list[tuple[float, float, float, int, int, int, int]] = []
        min_h, max_h = self.min_icon_height, self.max_icon_height
        for cx, cy, h_est in proposals:
            if time.perf_counter() > deadline:
                break
            w_est = h_est * self._aspect
            pad = max(10, int(round(h_est * 0.85)))
            rx0 = max(0, int(round(cx - w_est * 0.5)) - pad)
            ry0 = max(0, int(round(cy - h_est * 0.5)) - pad)
            rx1 = min(fw, int(round(cx + w_est * 0.5)) + pad)
            ry1 = min(fh, int(round(cy + h_est * 0.5)) + pad)
            roi_lab = frame_lab[ry0:ry1, rx0:rx1]
            if roi_lab.shape[0] < 8 or roi_lab.shape[1] < 8:
                continue

            coarse_best = None
            tested_h: set[int] = set()
            for mult in (0.65, 0.82, 1.00, 1.24, 1.54):
                cand_h = max(min_h, min(max_h, int(round(h_est * mult))))
                if cand_h in tested_h:
                    continue
                tested_h.add(cand_h)
                res = self._align_in_roi(roi_lab, cand_h, coarse=True)
                if res is not None and (coarse_best is None or res[0] > coarse_best[0]):
                    coarse_best = res
            if coarse_best is None or coarse_best[0] < 0.58:
                continue

            win_h = coarse_best[4]
            step = max(1, int(round(win_h * 0.08)))
            prop_best = None
            for fine_h in sorted({max(min_h, min(max_h, win_h + d)) for d in (-step, 0, step)}):
                fres = self._align_in_roi(roi_lab, fine_h, coarse=False)
                if fres is None or fres[0] < 0.60:
                    continue
                _, ox, oy, cw, ch = fres
                x0 = max(0, rx0 + ox)
                y0 = max(0, ry0 + oy)
                x1 = min(fw, x0 + cw)
                y1 = min(fh, y0 + ch)
                patch = frame_bgr[y0:y1, x0:x1]
                if patch.shape[0] < 6 or patch.shape[1] < 6:
                    continue
                sc = self._score_lab_patch(patch)
                if sc < verify_threshold:
                    continue
                if prop_best is None or sc > prop_best[0]:
                    prop_best = (sc, x0 + (x1 - x0) / 2.0, y0 + (y1 - y0) / 2.0, x0, y0, x1 - x0, y1 - y0)

            if prop_best is not None:
                sc, pcx, pcy, x0, y0, bw, bh = prop_best
                if self.verify_patch(frame_bgr, x0, y0, bw, bh, strict=strict):
                    hits.append((sc, pcx, pcy, x0, y0, bw, bh))
        return hits

    def best(
        self,
        frame_bgr: np.ndarray,
        *,
        max_candidates_per_scale: int = 8192,
        budget_ms: float = 220.0,
        verify_threshold: float = 0.78,
        strict: bool = False,
    ):
        """Return ``(score, cx, cy)`` in the supplied frame or ``None``."""
        del max_candidates_per_scale
        hits = self._evaluate_proposals(
            frame_bgr,
            verify_threshold=verify_threshold,
            strict=strict,
            budget_ms=budget_ms,
        )
        if not hits:
            return None
        top = max(hits, key=lambda item: item[0])
        return (float(top[0]), float(top[1]), float(top[2]))

    def all_peaks(
        self,
        frame_bgr: np.ndarray,
        *,
        threshold: float = 0.84,
        min_sep: float = 48.0,
        max_candidates_per_scale: int = 8192,
        budget_ms: float = 220.0,
    ) -> list[tuple[float, float, float]]:
        """Return all spatially distinct verified shiny peaks ``(score, cx, cy)`` above threshold via NMS."""
        del max_candidates_per_scale
        hits = self._evaluate_proposals(
            frame_bgr,
            verify_threshold=threshold,
            strict=False,
            budget_ms=budget_ms,
        )
        hits.sort(key=lambda item: item[0], reverse=True)
        kept: list[tuple[float, float, float]] = []
        sep2 = float(min_sep) ** 2
        for sc, cx, cy, _x0, _y0, _bw, _bh in hits:
            if all((cx - kx) ** 2 + (cy - ky) ** 2 >= sep2 for _, kx, ky in kept):
                kept.append((float(sc), float(cx), float(cy)))
                if len(kept) >= 4:
                    break
        return kept


def load_marker(path: Path | str, config: dict) -> StarcolorMarker:
    marker_path = Path(path)
    if not marker_path.is_absolute():
        marker_path = ROOT / marker_path
    buffer = np.fromfile(str(marker_path), dtype=np.uint8)
    template = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
    if template is None or template.ndim != 3 or template.shape[2] < 4:
        raise ValueError(f"无法读取星彩模板: {marker_path}")
    return StarcolorMarker(
        template,
        min_icon_height=config.get("min_icon_height"),
        max_icon_height=config.get("max_icon_height"),
        lab=config.get("lab"),
        icon_heights=config.get("icon_heights"),
    )


class StarService:
    """Stateful two-frame confirmation + cooldown around StarcolorMarker."""

    def __init__(
        self,
        config: dict | None = None,
        *,
        marker: StarcolorMarker | None = None,
        marker_path: Path | str | None = None,
        clock: Callable[[], float] = time.monotonic,
        feedback_guard: StarFalsePositiveGuard | None = None,
    ):
        cfg = config or default_store().load("star")
        self.cfg = cfg
        self.clock = clock
        self.scan_height = int(cfg["scan_height"])
        self.threshold = min(max(float(cfg["threshold"]), float(cfg["min_threshold"])), float(cfg["max_threshold"]))
        self.immediate = max(self.threshold, float(cfg["immediate_score"]))
        self.confirm_distance = float(cfg["confirm_distance"])
        self.confirm_frames = max(1, int(cfg["confirm_frames"]))
        self.cooldown = float(cfg["cooldown_sec"])
        self.detect_budget_ms = float(cfg.get("detect_budget_ms", 220.0))
        self.structure_review = bool(cfg.get("structure_review", False))
        self.party_exclusion = bool(cfg.get("party_number_exclusion", False))
        self.party_roi = tuple(cfg.get("party_roi", [0.0, 0.70, 0.26, 1.0]))
        self._marker = marker
        self._marker_path = marker_path or cfg.get("marker_path")
        self.feedback_guard = feedback_guard if feedback_guard is not None else StarFalsePositiveGuard()
        self._lock = threading.RLock()
        self._previous: tuple[float, float, float] | None = None
        self._streak = 0
        self._last_alert_ts = float("-inf")
        self._last_seq: int | None = None
        self._last_frame_ts: float | None = None
        self.last_latency_ms = 0.0
        lab_cfg = cfg.get("lab") or {}
        self._lab_lav_low = np.array(lab_cfg.get("lavender_low", DEFAULT_LAB_RANGES["lavender_low"]), dtype=np.uint8)
        self._lab_lav_high = np.array(lab_cfg.get("lavender_high", DEFAULT_LAB_RANGES["lavender_high"]), dtype=np.uint8)
        self._lab_gld_low = np.array(lab_cfg.get("gold_low", DEFAULT_LAB_RANGES["gold_low"]), dtype=np.uint8)
        self._lab_gld_high = np.array(lab_cfg.get("gold_high", DEFAULT_LAB_RANGES["gold_high"]), dtype=np.uint8)

    def _ensure_marker(self) -> StarcolorMarker:
        if self._marker is None:
            self._marker = load_marker(self._marker_path, self.cfg)
            if self.feedback_guard is not None:
                self._marker.feedback_guard = self.feedback_guard
        return self._marker

    @property
    def ready(self) -> bool:
        try:
            self._ensure_marker()
            return True
        except Exception:
            return False

    def _review_candidate(self, frame: np.ndarray, full_x: float, full_y: float) -> tuple[bool, str | None]:
        """Structural re-check and party-number exclusion for a score candidate."""
        fh, fw = frame.shape[:2]
        nx, ny = full_x / max(1.0, fw), full_y / max(1.0, fh)
        mx, my, radius = prior_circle(fw, fh)
        if (full_x - mx) ** 2 + (full_y - my) ** 2 <= (radius * 1.08) ** 2:
            return False, "minimap_excluded"
        if self.party_exclusion and self.party_roi[0] <= nx <= self.party_roi[2] and self.party_roi[1] <= ny <= self.party_roi[3]:
            return False, "team_number_excluded"
        if not self.structure_review:
            return True, None
        radius = max(8, min(34, int(round(min(fw, fh) * 0.028))))
        cx, cy = int(round(full_x)), int(round(full_y))
        patch = frame[max(0, cy - radius):cy + radius, max(0, cx - radius):cx + radius]
        if patch.size == 0:
            return False, "structure_review_rejected"
        lab = cv2.cvtColor(patch, cv2.COLOR_BGR2LAB)
        purple = cv2.inRange(lab, self._lab_lav_low, self._lab_lav_high)
        gold = cv2.inRange(lab, self._lab_gld_low, self._lab_gld_high)
        purple_pixels = int(cv2.countNonZero(purple))
        gold_pixels = int(cv2.countNonZero(gold))
        if purple_pixels < 4 or gold_pixels < 3:
            return False, "structure_review_rejected"
        contours, _ = cv2.findContours(purple, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return False, "structure_review_rejected"
        largest = max(cv2.contourArea(c) for c in contours)
        area = float(purple_pixels)
        # A visible badge is a compact connected body with a gold base, not a screen-sized flash.
        if largest < area * 0.35 or area > patch.shape[0] * patch.shape[1] * 0.55:
            return False, "structure_review_rejected"
        return True, None

    def reset(self) -> None:
        with self._lock:
            self._previous = None
            self._streak = 0
            self._last_seq = None
            self._last_frame_ts = None

    def clear_alert(self) -> None:
        with self._lock:
            self._previous = None
            self._streak = 0

    def scan(
        self,
        frame: np.ndarray,
        *,
        ts: float | None = None,
        seq: int | None = None,
        frame_ts: float | None = None,
        pose: tuple[str, float, float] | None = None,
    ) -> StarDetection:
        """Scan one shared frame; returns trigger decision and end-to-end latency."""
        started = time.perf_counter()
        now = self.clock() if ts is None else float(ts)
        if frame is None or frame.size == 0:
            return StarDetection(False, None, None, None, None, None, 0, 0, None, 0.0, now)
        fh, fw = frame.shape[:2]
        if fh > self.scan_height:
            sw = max(1, round(self.scan_height * fw / fh))
            scan = cv2.resize(frame, (sw, self.scan_height), interpolation=cv2.INTER_AREA)
        else:
            scan = frame
        # Ignore minimap icons before best() so a stronger HUD match cannot hide a scene match.
        scan = hide_star_minimap(scan, copy=scan is frame)
        sh, sw = scan.shape[:2]
        marker = self._ensure_marker()
        reinforced_map = False
        if self.feedback_guard is not None and pose is not None:
            reinforced_map, _ = self.feedback_guard.is_reinforced_zone(
                region=str(pose[0] or ""), map_x=pose[1], map_y=pose[2],
            )
        try:
            hit = marker.best(scan, budget_ms=self.detect_budget_ms, strict=False)
        except TypeError:
            hit = marker.best(scan)
        detect_done = time.perf_counter()
        with self._lock:
            if seq is not None and seq == self._last_seq:
                # A stalled capture must never confirm a weak candidate with the same frame.
                return StarDetection(False, float(hit[0]) if hit else None, float(hit[1]) if hit else None, float(hit[2]) if hit else None,
                                     float(hit[1] * fw / sw) if hit else None, float(hit[2] * fh / sh) if hit else None, sw, sh, "duplicate_frame", 0.0, now)
            self._last_seq = seq if seq is not None else self._last_seq
            triggered = False
            reason: str | None = None
            candidate_ok = True
            reinforced = reinforced_map
            eff_threshold = self.threshold
            eff_confirm = self.confirm_frames
            if hit is not None and hit[0] >= self.threshold:
                score, cx, cy = hit
                full_x_review, full_y_review = cx * fw / sw, cy * fh / sh
                if self.feedback_guard is not None:
                    screen_reinforced, _ = self.feedback_guard.is_reinforced_zone(
                        nx=full_x_review / max(1.0, fw),
                        ny=full_y_review / max(1.0, fh),
                    )
                    if screen_reinforced:
                        reinforced = True
                if reinforced:
                    eff_confirm = max(self.confirm_frames, 2)
                if candidate_ok:
                    candidate_ok, reject_reason = self._review_candidate(frame, full_x_review, full_y_review)
                    if not candidate_ok:
                        reason = reject_reason
                if not candidate_ok:
                    self._previous = None
                    self._streak = 0
            if hit is not None and hit[0] >= eff_threshold and candidate_ok:
                score, cx, cy = hit
                close = False
                if self._previous is not None:
                    dx = cx - self._previous[1]
                    dy = cy - self._previous[2]
                    close = (dx * dx + dy * dy) ** 0.5 <= self.confirm_distance
                self._streak = self._streak + 1 if close else 1
                if not reinforced and score >= self.immediate:
                    triggered, reason = True, "immediate"
                elif self._streak >= eff_confirm:
                    triggered, reason = True, ("reinforced_confirm" if reinforced else "two_frame")
                self._previous = (score, cx, cy)
            else:
                self._previous = None
                self._streak = 0
            if triggered and now - self._last_alert_ts >= self.cooldown:
                self._last_alert_ts = now
            elif triggered:
                triggered, reason = False, "cooldown"
        if frame_ts is not None:
            latency_ms = max(0.0, now - float(frame_ts)) * 1000.0
        else:
            latency_ms = (detect_done - started) * 1000.0
        if hit is None:
            return StarDetection(False, None, None, None, None, None, sw, sh, reason, round(latency_ms, 2), now)
        score, cx, cy = hit
        self.last_latency_ms = latency_ms
        peaks_full: list[tuple[float, float, float]] = []
        if triggered:
            try:
                raw_peaks = marker.all_peaks(scan, threshold=self.threshold, budget_ms=self.detect_budget_ms)
            except Exception:
                raw_peaks = []
            for p_sc, p_cx, p_cy in raw_peaks:
                fx, fy = p_cx * fw / sw, p_cy * fh / sh
                ok_p, _ = self._review_candidate(frame, fx, fy)
                if ok_p:
                    peaks_full.append((round(float(p_sc), 4), round(float(fx), 1), round(float(fy), 1)))
            if not peaks_full:
                peaks_full.append((round(float(score), 4), round(float(cx * fw / sw), 1), round(float(cy * fh / sh), 1)))
        return StarDetection(
            triggered=triggered,
            score=round(float(score), 4),
            x=round(float(cx), 1),
            y=round(float(cy), 1),
            full_x=round(float(cx * fw / sw), 1),
            full_y=round(float(cy * fh / sh), 1),
            scan_width=sw,
            scan_height=sh,
            reason=reason,
            latency_ms=round(latency_ms, 2),
            ts=now,
            peaks=tuple(peaks_full),
        )
