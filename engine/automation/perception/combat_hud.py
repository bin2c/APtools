"""Boss combat HUD perception (pure OpenCV, shared frame, no input imports).

Migrated from ``engine/auto_boss_combat.py``: all normalized ROIs, colour
thresholds, class profiles and rotation timings come from ``config/combat.json``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any

import cv2
import numpy as np

from ..core.config_schema import default_store


def crop_norm(frame: np.ndarray, box) -> np.ndarray:
    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, int(round(box[0] * w))))
    y1 = max(0, min(h - 1, int(round(box[1] * h))))
    x2 = max(x1 + 1, min(w, int(round(box[2] * w))))
    y2 = max(y1 + 1, min(h, int(round(box[3] * h))))
    return frame[y1:y2, x1:x2]


@dataclass
class HudSnapshot:
    loading: bool = True
    boss: dict[str, Any] = field(default_factory=dict)
    skills: dict[str, Any] = field(default_factory=dict)
    party: dict[str, Any] = field(default_factory=dict)
    active_slot: int | None = None
    death: bool = False
    dead_frames: int = 0
    ts: float = 0.0
    wipe: dict[str, Any] = field(default_factory=dict)


DEFAULT_WIPE_REVIVE_POS = (0.492, 0.742)


class CombatHud:
    def __init__(self, config: dict | None = None, *, clock=time.monotonic):
        self.cfg = config or default_store().load("combat")
        self.rois = self.cfg["rois"]
        self.th = self.cfg["thresholds"]
        self.classes: dict[str, dict] = self.cfg["classes"]
        self.rotation_cfg: dict = self.cfg["rotation"]
        self.clock = clock
        self._dead_frames = 0

    # -- pure detectors --------------------------------------------------
    @staticmethod
    def _white_ratio(crop: np.ndarray, s_max: float, v_min: float) -> float:
        if crop.size == 0:
            return 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        return float(((hsv[:, :, 1] <= s_max) & (hsv[:, :, 2] >= v_min)).mean())

    def _real_loading_banner(self, frame: np.ndarray) -> bool:
        th = self.th["loading"]
        left = crop_norm(frame, self.rois.get("loading_teal_left", [0.02, 0.80, 0.36, 0.95]))
        right = crop_norm(frame, self.rois.get("loading_teal_right", [0.64, 0.80, 0.98, 0.95]))
        if left.size == 0 or right.size == 0:
            return False
        pixels = np.concatenate([left.reshape(-1, 3), right.reshape(-1, 3)], axis=0)
        if float(pixels.std()) > float(th.get("teal_std_max", 16.0)):
            return False
        hsv = cv2.cvtColor(pixels.reshape(1, -1, 3), cv2.COLOR_BGR2HSV).reshape(-1, 3)
        hue, sat, val = (float(x) for x in hsv.mean(axis=0))
        if not (float(th.get("teal_hue_low", 88)) <= hue <= float(th.get("teal_hue_high", 108))):
            return False
        if sat < float(th.get("teal_sat_min", 125)) or val > float(th.get("teal_value_max", 50)):
            return False
        s_max, v_min = float(th.get("white_s_max", 70)), float(th.get("white_v_min", 190))
        top_right = crop_norm(frame, self.rois.get("loading_top_right_icons", [0.66, 0.015, 0.985, 0.09]))
        bottom_left = crop_norm(frame, self.rois.get("loading_bottom_left_hud", [0.01, 0.08, 0.14, 0.25]))
        return (self._white_ratio(top_right, s_max, v_min) <= float(th.get("top_right_white_max", 0.03))
                and self._white_ratio(bottom_left, s_max, v_min) <= float(th.get("bottom_left_white_max", 0.018)))

    def loading_reason(self, frame: np.ndarray | None) -> str:
        if frame is None or frame.size == 0:
            return "empty_frame"
        th = self.th["loading"]
        center = crop_norm(frame, self.rois["loading_center"])
        if float(np.mean(center)) < float(th["center_mean_max"]):
            return "dark_center"
        bottom = crop_norm(frame, self.rois["loading_bottom_bar"])
        if float(np.mean(bottom)) > float(th["bar_mean_min"]) and float(np.std(bottom)) < float(th["bar_std_max"]):
            if not self._looks_like_wipe_capsule(frame)["matched"]:
                return "bright_bar"
        return "loading_banner" if self._real_loading_banner(frame) else ""

    def is_loading_or_transition(self, frame: np.ndarray | None) -> bool:
        return bool(self.loading_reason(frame))

    def is_loading(self, frame: np.ndarray | None) -> bool:
        return self.is_loading_or_transition(frame)

    def _detect_elite_bar(self, frame: np.ndarray) -> dict:
        th = self.th["boss"]
        crop = crop_norm(frame, self.rois.get("elite_hp_search", [0.30, 0.20, 0.70, 0.42]))
        if crop.size == 0:
            return {"present": False, "hp_ratio": 0.0, "red_density": 0.0, "toughness_up": False, "source": "elite_bar"}
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        red = (((hsv[:, :, 0] <= int(th.get("elite_hue_low_max", 12)))
                | (hsv[:, :, 0] >= int(th.get("elite_hue_high_min", 168))))
               & (hsv[:, :, 1] >= int(th.get("elite_sat_min", 110)))
               & (hsv[:, :, 2] >= int(th.get("elite_val_min", 150))))
        best = 0
        for row in red:
            padded = np.concatenate(([False], row, [False]))
            changes = np.flatnonzero(padded[1:] != padded[:-1])
            if changes.size >= 2:
                best = max(best, int((changes[1::2] - changes[::2]).max()))
        ratio = best / float(max(1, frame.shape[1]))
        present = best >= int(th.get("elite_min_width_px", 100)) and ratio >= float(th.get("elite_min_run_ratio", 0.08))
        return {"present": bool(present), "hp_ratio": round(ratio, 3), "red_density": round(float(red.mean()), 4),
                "toughness_up": False, "source": "elite_bar"}

    def detect_boss_hp_bar(self, frame: np.ndarray) -> dict:
        th = self.th["boss"]
        hp_crop = crop_norm(frame, self.rois["boss_hp_bar"])
        hsv = cv2.cvtColor(hp_crop, cv2.COLOR_BGR2HSV)
        red_mask = (((hsv[:, :, 0] <= 14) | (hsv[:, :, 0] >= 166)) & (hsv[:, :, 1] >= 105) & (hsv[:, :, 2] >= 145))
        red_ratio = float(red_mask.mean())
        center = round(red_mask.shape[0] * float(th["row_center"]))
        half = int(th["row_band"]) // 2
        band = red_mask[max(0, center - half):center + half + 1]
        col_hits = band.mean(axis=0) >= float(th["row_hit_min"]) if band.size else np.zeros(0, dtype=bool)
        span_ratio = float(col_hits.mean()) if col_hits.size else 0.0
        left = col_hits[:max(1, len(col_hits) // 14)]
        present = red_ratio >= float(th["red_ratio_min"]) and span_ratio >= float(th["span_ratio_min"]) and float(left.mean()) > float(th["left_ratio_min"])
        if not present and col_hits.size:
            # Low-HP sliver guard (0.6%–2.5% HP, e.g. Kereixia right before death):
            # require a crisp red segment anchored right at the left edge of the HP bar.
            left_edge = col_hits[:max(2, len(col_hits) // 35)]
            sliver_span_min = float(th.get("sliver_span_ratio_min", 0.006))
            sliver_red_min = float(th.get("sliver_red_ratio_min", 0.001))
            if span_ratio >= sliver_span_min and red_ratio >= sliver_red_min and float(left_edge.mean()) >= 0.25:
                present = True
        stagger_crop = crop_norm(frame, self.rois["boss_stagger_bar"])
        shsv = cv2.cvtColor(stagger_crop, cv2.COLOR_BGR2HSV)
        amber = (shsv[:, :, 0] >= 14) & (shsv[:, :, 0] <= 38) & (shsv[:, :, 1] >= 75) & (shsv[:, :, 2] >= 150)
        white = (shsv[:, :, 1] < 55) & (shsv[:, :, 2] > 210)
        stagger_ratio = float((amber | white).mean(axis=1).max()) if amber.size else 0.0
        result = {"present": bool(present), "hp_ratio": round(span_ratio if present else 0.0, 3), "red_density": round(red_ratio, 4),
                  "toughness_up": bool(present and stagger_ratio >= float(th["stagger_ratio_min"])), "source": "legacy"}
        if result["present"]:
            return result
        elite = self._detect_elite_bar(frame)
        return elite if elite["present"] else result

    def detect_target_nameplate(self, frame: np.ndarray) -> dict:
        th = self.th.get("combat_target", {})
        crop = crop_norm(frame, self.rois.get("target_nameplate", [0.493, 0.215, 0.526, 0.258]))
        if crop.size == 0:
            return {"present": False, "white_ratio": 0.0, "dark_ratio": 0.0, "edge_ratio": 0.0}
        white = self._white_ratio(crop, float(th.get("nameplate_white_s_max", 70)), float(th.get("nameplate_white_v_min", 190)))
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        dark = float((gray <= float(th.get("nameplate_dark_max", 80))).mean())
        edge_ratio = float((cv2.Canny(gray, 70, 160) > 0).mean())
        present = (float(th.get("nameplate_white_min", 0.05)) <= white <= float(th.get("nameplate_white_max", 0.2))
                   and dark >= float(th.get("nameplate_dark_min", 0.4))
                   and edge_ratio >= float(th.get("nameplate_edge_min", 0.08)))
        return {"present": bool(present), "white_ratio": round(white, 4), "dark_ratio": round(dark, 4), "edge_ratio": round(edge_ratio, 4)}

    def detect_combat_target(self, frame: np.ndarray | None) -> dict:
        if frame is None or frame.size == 0:
            return {"present": False, "hp_bar": False, "nameplate": False, "wild_bar": False, "boss": {}, "nameplate_detail": {}}
        boss = self.detect_boss_hp_bar(frame)
        plate = self.detect_target_nameplate(frame)
        wild_bar = self.detect_wild_enemy_bar(frame)
        return {
            "present": bool(boss.get("present") or plate.get("present") or wild_bar),
            "hp_bar": bool(boss.get("present")),
            "nameplate": bool(plate.get("present")),
            "wild_bar": bool(wild_bar),
            "boss": boss,
            "nameplate_detail": plate,
        }

    # -- wild mob overhead HP bar (OK-AP gradient + low-HP track + element badge) --
    _WILD_ELEMENT_COLORS = (
        (0, 8, 145), (8, 36, 145), (38, 50, 145), (63, 86, 145), (82, 108, 145),
        (106, 142, 145), (170, 179, 145), (8, 36, 205), (91, 106, 215),
    )

    @staticmethod
    def _hud_crop_1080(frame: np.ndarray, left: int, top: int, right: int, bottom: int) -> np.ndarray:
        h, w = frame.shape[:2]
        y1, y2 = max(0, round(top * h / 1080)), min(h, round(bottom * h / 1080))
        x1, x2 = max(0, round(left * w / 1920)), min(w, round(right * w / 1920))
        region = frame[y1:y2, x1:x2, :3]
        size = (max(1, right - left), max(1, bottom - top))
        if region.size == 0:
            return np.zeros((size[1], size[0], 3), dtype=np.uint8)
        if region.shape[:2] == size[::-1]:
            return region
        return cv2.resize(region, size, interpolation=cv2.INTER_LINEAR)

    @staticmethod
    def _has_wild_health_gradient(strip: np.ndarray, threshold: float = 0.55) -> bool:
        if strip.size == 0 or strip.shape[0] < 2 or strip.shape[1] < 2:
            return False
        b, g, r = cv2.split(strip.astype(np.int16))
        red = (np.abs(g - b) < 25) & (r - g > 65)
        light = red & (r > 214) & (g >= 105)
        dark = red & (r > 182) & (g < 105) & (r - g > 116)
        light_rows = np.flatnonzero(light.mean(axis=1) > threshold)
        dark_rows = np.flatnonzero(dark.mean(axis=1) > threshold)
        if light_rows.size and dark_rows.size and light_rows[0] < dark_rows[-1]:
            return True
        paired = np.logical_or.accumulate(light, axis=0) & dark
        return bool(paired.any(axis=0).mean() > 0.90)

    @staticmethod
    def _wild_bar_end(region: np.ndarray, right: int, top: int, bottom: int) -> int:
        track_end = right + 52
        if track_end > region.shape[1] or bottom + 4 <= max(0, top - 2) + 3:
            return right
        track = region[max(0, top - 2):bottom + 4, right:track_end]
        if track.shape[0] <= 3 or track.shape[1] < 8:
            return right
        neutral = track.min(axis=2).astype(np.int16)
        bright, dark = neutral[:-3], neutral[3:]
        edge = (bright >= 112) & (bright - dark >= 32)
        if np.any(edge[:, :4].all(axis=1) & (edge[:, 4:].mean(axis=1) >= 0.80)):
            return track_end
        return right

    @classmethod
    def _has_wild_enemy_element(cls, frame: np.ndarray, left: int, top: int, right: int) -> bool:
        search_left = max(0, left - 18)
        search_top = max(0, top - 60)
        search_right = min(right + 8, left + 60)
        if top - search_top < 8 or search_right - search_left < 8:
            return False
        badge_row = cls._hud_crop_1080(frame, search_left, search_top, search_right, top)
        hue, sat, val = cv2.split(cv2.cvtColor(badge_row, cv2.COLOR_BGR2HSV))
        saturated = sat >= 58
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        for low, high, min_val in cls._WILD_ELEMENT_COLORS:
            mask = (saturated & (val >= min_val) & (low <= hue) & (hue <= high)).astype(np.uint8)
            closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for contour in contours:
                x, y, cw, ch = cv2.boundingRect(contour)
                diameter = max(cw, ch)
                if not (8 <= diameter <= 46 and min(cw, ch) >= 0.68 * diameter):
                    continue
                if not (0.49 <= cv2.contourArea(contour) / max(1, cw * ch) <= 0.91):
                    continue
                gap = badge_row.shape[0] - (y + ch)
                if not (1 <= gap <= 1.15 * diameter):
                    continue
                center = np.s_[y + ch // 4:y + ch - ch // 4, x + cw // 4:x + cw - cw // 4]
                glyph = (val[center] >= 174) & (sat[center] < 85)
                if glyph.size and float(glyph.mean()) >= 0.16:
                    return True
        return False

    def detect_wild_enemy_bar(self, frame: np.ndarray | None) -> bool:
        """Detect any wild mob overhead red HP bar (including low-HP slivers) across the full field."""
        if frame is None or frame.size == 0 or getattr(frame, "ndim", 0) < 3:
            return False
        if frame.shape[0] < 180 or frame.shape[1] < 320:
            return False
        origin_x, origin_y = 120, 50
        region = self._hud_crop_1080(frame, origin_x, origin_y, 1800, 900)
        small = cv2.resize(region, (840, 425), interpolation=cv2.INTER_AREA)
        b, g, r = cv2.split(small.astype(np.int16))
        red = ((r > 177) & (r - g > 98) & (r - b > 95) & (np.abs(g - b) < 34)).astype(np.uint8)
        bars = cv2.morphologyEx(red, cv2.MORPH_OPEN, np.ones((1, 3), np.uint8))
        stats = cv2.connectedComponentsWithStats(bars)[2][1:]
        for x, y, bw, bh, _ in stats:
            short = bw < max(24, 5 * bh)
            if short and (bw < 4 or bh > 5 or bw < bh):
                continue
            left, top, right, bottom = int(2 * x), int(2 * y), int(2 * (x + bw)), int(2 * (y + bh))
            if not short and 90 <= origin_y + top <= 108 and 640 <= origin_x + left <= 1265:
                tint = g[y:y + bh, x:x + bw] - b[y:y + bh, x:x + bw]
                if tint.size and float(np.median(tint)) > 10.0:
                    return True
            strip = region[max(0, top - 2):bottom + 2, left:right]
            if not self._has_wild_health_gradient(strip):
                continue
            badge_right = self._wild_bar_end(region, right, top, bottom) if short else right
            if short and badge_right == right:
                continue
            if self._has_wild_enemy_element(frame, origin_x + left, origin_y + top, origin_x + badge_right):
                return True
        return False

    def battle_visible(self, frame: np.ndarray | None) -> bool:
        if frame is None or frame.size == 0:
            return False
        return bool(self.detect_boss_hp_bar(frame).get("present") or self.detect_wild_enemy_bar(frame))

    def detect_skill_states(self, frame: np.ndarray) -> dict:
        th = self.th["skills"]
        q_hsv = cv2.cvtColor(crop_norm(frame, self.rois["skill_q"]), cv2.COLOR_BGR2HSV)
        e_hsv = cv2.cvtColor(crop_norm(frame, self.rois["skill_e"]), cv2.COLOR_BGR2HSV)
        r_hsv = cv2.cvtColor(crop_norm(frame, self.rois["skill_r"]), cv2.COLOR_BGR2HSV)
        r_bright = float((r_hsv[:, :, 2] >= 220).mean())
        r_cyan = float(((r_hsv[:, :, 0] >= 80) & (r_hsv[:, :, 0] <= 118) & (r_hsv[:, :, 2] >= 180)).mean())
        r_ready = r_bright >= float(th["r_bright_min"]) or (r_bright >= float(th["r_alt_bright_min"]) and r_cyan >= float(th["r_alt_cyan_min"]))
        q_white = float(((q_hsv[:, :, 1] <= 55) & (q_hsv[:, :, 2] >= 210)).mean())
        q_cyan = float(((q_hsv[:, :, 0] >= 80) & (q_hsv[:, :, 0] <= 118) & (q_hsv[:, :, 1] >= 80) & (q_hsv[:, :, 2] >= 150)).mean())
        q_ready = q_white >= float(th["q_white_min"]) and q_cyan >= float(th["q_cyan_min"])
        e_white = float(((e_hsv[:, :, 1] <= 60) & (e_hsv[:, :, 2] >= 215)).mean())
        e_ready = e_white >= float(th["e_white_min"])
        return {"q_ready": bool(q_ready), "e_ready": bool(e_ready), "r_ready": bool(r_ready), "r_bright": round(r_bright, 3)}

    def detect_party_slots(self, frame: np.ndarray) -> dict:
        th = self.th["party"]
        alive_raw: list[int] = []
        qte_ready: list[int] = []
        for slot in self.rois["party_slots"]:
            hp_hsv = cv2.cvtColor(crop_norm(frame, slot["hp"]), cv2.COLOR_BGR2HSV)
            hp_bright = float(((hp_hsv[:, :, 1] <= 75) & (hp_hsv[:, :, 2] >= 185)).mean())
            if hp_bright >= float(th["hp_bright_min"]):
                alive_raw.append(int(slot["slot"]))
            qte_hsv = cv2.cvtColor(crop_norm(frame, slot["qte"]), cv2.COLOR_BGR2HSV)
            cyan_glow = float(((qte_hsv[:, :, 0] >= 82) & (qte_hsv[:, :, 0] <= 115) & (qte_hsv[:, :, 1] >= 110) & (qte_hsv[:, :, 2] >= 195)).mean())
            if cyan_glow >= float(th["qte_cyan_min"]):
                qte_ready.append(int(slot["slot"]))
        return {"alive_slots": alive_raw or [1], "alive_slots_raw": alive_raw, "qte_ready_slots": qte_ready}

    def active_badge(self, frame: np.ndarray) -> int | None:
        roi = self.rois["active_badge"]
        levels = []
        for i in range(3):
            y = roi["y_start"] + roi["y_step"] * i
            box = (roi["x_center"] - roi["half_w"], y - roi["half_h"], roi["x_center"] + roi["half_w"], y + roi["half_h"])
            digit = crop_norm(frame, box)
            levels.append((float(np.percentile(cv2.cvtColor(digit, cv2.COLOR_BGR2GRAY), 95)), i + 1))
        levels.sort()
        return levels[0][1] if levels[1][0] > 175 and levels[1][0] - levels[0][0] > 35 else None

    def detect_dark_hud(self, frame: np.ndarray) -> bool:
        th = self.th["death"]
        hud = crop_norm(frame, self.rois["death_hud"])
        gray = cv2.cvtColor(hud, cv2.COLOR_BGR2GRAY)
        return float(gray.mean()) <= float(th["hud_mean_max"]) and float(gray.std()) <= float(th["hud_std_max"])

    def _looks_like_wipe_capsule(self, frame: np.ndarray | None) -> dict[str, Any]:
        """Resolution-independent visual detector for the 'CHALLENGE FAILED' white '复苏' capsule."""
        if frame is None or frame.size == 0:
            return {"matched": False, "capsule_white": 0.0, "contrast": 0.0, "text_dark": 0.0, "top_mean": 255.0}
        capsule = crop_norm(frame, self.rois.get("wipe_revive_inner", [0.412, 0.725, 0.572, 0.760]))
        text_box = crop_norm(frame, self.rois.get("wipe_revive_text", [0.465, 0.724, 0.519, 0.760]))
        above = crop_norm(frame, self.rois.get("wipe_surround_above", [0.412, 0.655, 0.572, 0.700]))
        left = crop_norm(frame, self.rois.get("wipe_surround_left", [0.280, 0.720, 0.385, 0.765]))
        right = crop_norm(frame, self.rois.get("wipe_surround_right", [0.600, 0.720, 0.705, 0.765]))
        top_dark = crop_norm(frame, self.rois.get("wipe_top_dark", [0.15, 0.04, 0.85, 0.20]))
        if any(c.size == 0 for c in (capsule, text_box, above, left, right, top_dark)):
            return {"matched": False, "capsule_white": 0.0, "contrast": 0.0, "text_dark": 0.0, "top_mean": 255.0}
        capsule_white = self._white_ratio(capsule, 45, 215)
        capsule_mean = float(cv2.cvtColor(capsule, cv2.COLOR_BGR2GRAY).mean())
        text_gray = cv2.cvtColor(text_box, cv2.COLOR_BGR2GRAY)
        text_dark = float((text_gray <= 150).mean())
        surround_means = []
        surround_stds = []
        surround_whites = []
        for crop in (above, left, right):
            g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            surround_means.append(float(g.mean()))
            surround_stds.append(float(g.std()))
            surround_whites.append(self._white_ratio(crop, 45, 215))
        contrast = capsule_mean - max(surround_means)
        top_gray = cv2.cvtColor(top_dark, cv2.COLOR_BGR2GRAY)
        top_mean = float(top_gray.mean())
        top_std = float(top_gray.std())
        matched = (
            capsule_white >= 0.72
            and capsule_mean >= 200.0
            and text_dark >= 0.02
            and max(surround_whites) <= 0.20
            and max(surround_stds) <= 32.0
            and contrast >= 22.0
            and top_mean <= 60.0
            and top_std <= 30.0
        )
        return {
            "matched": bool(matched),
            "capsule_white": round(capsule_white, 3),
            "contrast": round(contrast, 1),
            "text_dark": round(text_dark, 3),
            "top_mean": round(top_mean, 1),
        }

    def detect_wipe_screen(self, frame: np.ndarray | None, *, ocr: Any = None,
                           party: dict[str, Any] | None = None,
                           boss: dict[str, Any] | None = None) -> dict[str, Any]:
        """Detect the full-party wipe screen ('CHALLENGE FAILED' + bottom-center '复苏' button).

        Combines OCR ('复苏' / 'CHALLENGE FAILED') when available with a resolution-independent
        visual white-capsule + dark-gradient fallback.
        """
        if frame is None or frame.size == 0:
            return {"wiped": False, "source": "", "revive_pos": None, "confidence": 0.0}
        visual = self._looks_like_wipe_capsule(frame)
        h, w = frame.shape[:2]
        if ocr is not None and w > 0 and h > 0:
            scale = 1.0 if w >= 1920 else 1.4
            btn_roi = tuple(self.rois.get("wipe_revive_btn", [0.38, 0.70, 0.61, 0.79]))
            try:
                res = ocr.recognize_region(frame, btn_roi, scale=scale)
                for raw in getattr(res, "lines", []) or []:
                    txt = "".join(str(raw.get("text", "")).split())
                    if any(k in txt for k in ("复苏", "复活")):
                        cx = (float(raw.get("x", 0.0)) + float(raw.get("w", 0.0)) * 0.5) / float(w)
                        cy = (float(raw.get("y", 0.0)) + float(raw.get("h", 0.0)) * 0.5) / float(h)
                        if not (0.38 <= cx <= 0.61 and 0.70 <= cy <= 0.79):
                            cx, cy = DEFAULT_WIPE_REVIVE_POS
                        return {
                            "wiped": True,
                            "source": "visual+ocr" if visual["matched"] else "ocr_revive",
                            "revive_pos": (round(cx, 4), round(cy, 4)),
                            "confidence": 0.99,
                            "visual": visual,
                        }
            except Exception:
                pass
            if not visual["matched"]:
                title_roi = tuple(self.rois.get("wipe_title", [0.28, 0.20, 0.72, 0.36]))
                try:
                    tres = ocr.recognize_region(frame, title_roi, scale=scale)
                    joined = "".join(str(r.get("text", "")) for r in (getattr(tres, "lines", []) or [])).upper()
                    joined = "".join(joined.split())
                    if "CHALLENGEFAILED" in joined or ("CHALLENGE" in joined and "FAILED" in joined):
                        return {
                            "wiped": True,
                            "source": "ocr_title",
                            "revive_pos": DEFAULT_WIPE_REVIVE_POS,
                            "confidence": 0.95,
                            "visual": visual,
                        }
                except Exception:
                    pass
        if visual["matched"]:
            party_info = party if party is not None else self.detect_party_slots(frame)
            boss_info = boss if boss is not None else self.detect_boss_hp_bar(frame)
            if not party_info.get("alive_slots_raw") and not boss_info.get("present"):
                return {
                    "wiped": True,
                    "source": "visual_capsule",
                    "revive_pos": DEFAULT_WIPE_REVIVE_POS,
                    "confidence": 0.90,
                    "visual": visual,
                }
        return {"wiped": False, "source": "", "revive_pos": None, "confidence": 0.0, "visual": visual}

    def detect(self, frame: np.ndarray | None, *, ts: float | None = None, update_streak: bool = True) -> HudSnapshot:
        now = self.clock() if ts is None else float(ts)
        if frame is None or self.is_loading_or_transition(frame):
            if update_streak:
                self._dead_frames = 0
            return HudSnapshot(loading=True, ts=now, dead_frames=self._dead_frames)
        boss = self.detect_boss_hp_bar(frame)
        skills = self.detect_skill_states(frame)
        party = self.detect_party_slots(frame)
        active = self.active_badge(frame)
        dark = self.detect_dark_hud(frame)
        wipe = self.detect_wipe_screen(frame, party=party, boss=boss)
        dead_now = (dark and not party["alive_slots_raw"]) or bool(wipe.get("wiped"))
        if update_streak:
            self._dead_frames = self._dead_frames + 1 if dead_now else 0
        confirm = int(self.th["death"]["confirm_frames"])
        needed = min(2, confirm) if wipe.get("wiped") else confirm
        return HudSnapshot(loading=False, boss=boss, skills=skills, party=party, active_slot=active,
                           death=self._dead_frames >= needed, dead_frames=self._dead_frames, ts=now, wipe=wipe)

    # -- rotation helpers ------------------------------------------------
    def parse_slot_classes(self, raw) -> list[str]:
        if isinstance(raw, str):
            parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
        elif isinstance(raw, list):
            parts = [str(p).strip().lower() for p in raw if str(p).strip()]
        else:
            parts = []
        out = [p if p in self.classes else "auto" for p in parts[:3]]
        while len(out) < 3:
            out.append("auto")
        return out

    def rotation_order(self, classes: list[str], alive_slots: list[int]) -> list[int]:
        priority = list(self.rotation_cfg["priority"])
        return sorted(alive_slots, key=lambda slot: priority.index(classes[slot - 1]))

    def choose_next_slot(self, current_slot: int, alive_slots: list[int], qte_ready: list[int], classes: list[str], toughness_up: bool) -> int:
        candidates = [s for s in alive_slots if s != current_slot]
        if not candidates:
            return current_slot
        for slot in candidates:
            if slot in qte_ready:
                return slot
        if toughness_up:
            for slot in candidates:
                if self.classes[classes[slot - 1]]["prefer_when_tough"]:
                    return slot
        else:
            for slot in candidates:
                if self.classes[classes[slot - 1]]["prefer_when_staggered"]:
                    return slot
        for offset in (1, 2):
            nxt = ((current_slot - 1 + offset) % 3) + 1
            if nxt in candidates:
                return nxt
        return candidates[0]
