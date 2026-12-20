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
            return {"present": False, "hp_bar": False, "nameplate": False, "boss": {}, "nameplate_detail": {}}
        boss = self.detect_boss_hp_bar(frame)
        plate = self.detect_target_nameplate(frame)
        return {"present": bool(boss.get("present") or plate.get("present")), "hp_bar": bool(boss.get("present")),
                "nameplate": bool(plate.get("present")), "boss": boss, "nameplate_detail": plate}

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
        dead_now = dark and not party["alive_slots_raw"]
        if update_streak:
            self._dead_frames = self._dead_frames + 1 if dead_now else 0
        confirm = int(self.th["death"]["confirm_frames"])
        return HudSnapshot(loading=False, boss=boss, skills=skills, party=party, active_slot=active,
                           death=self._dead_frames >= confirm, dead_frames=self._dead_frames, ts=now)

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
