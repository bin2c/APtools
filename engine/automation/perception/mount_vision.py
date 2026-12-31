"""Read-only mount / flight / walking HUD perception (all thresholds config-driven).

Real 1920x1080 HUD calibration:
- Right shortcut column: the top row only exists while flying (altitude controls);
  the first row text is wider for dismounting ("退出骑乘") than walking ("骑乘").
- Bottom-right skill bar: walking exposes the leftmost normal-attack slot; a ground
  mount has a mount-only slot and no leftmost normal-attack icon.
Every crop is normalized and every ratio comes from ``navigation.json``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from ..core.config_schema import default_store
from .combat_hud import CombatHud, crop_norm


@dataclass
class MountSnapshot:
    mounted_hint: bool
    flying_hint: bool
    walk_attack_icon: bool
    boss_hp: bool
    combat_screen: bool
    state: str
    walk_confirmed: bool = False
    combat_target: bool = False
    flight_keycaps: bool = False


class MountVision:
    def __init__(self, nav_config: dict | None = None, *, combat_hud: CombatHud | None = None):
        nav = nav_config or default_store().load("navigation")
        cfg = nav.get("mount", {})
        self.rois: dict = cfg.get("rois", {})
        self.th: dict = cfg.get("thresholds", {})
        self.combat = combat_hud or CombatHud()
        self.last_ratios: dict[str, float] = {}

    @staticmethod
    def _white_ratio(crop: np.ndarray, s_max: float, v_min: float) -> float:
        if crop.size == 0:
            return 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = (hsv[:, :, 1] <= s_max) & (hsv[:, :, 2] >= v_min)
        return float(mask.mean())

    def _ratio(self, frame: np.ndarray, key: str, default: list[float]) -> float:
        crop = crop_norm(frame, self.rois.get(key, default))
        return self._white_ratio(crop, float(self.th["white_s_max"]), float(self.th["white_v_min"]))

    @staticmethod
    def _flight_keycaps(frame):
        # Separate stacked Space/Ctrl badges from bright scenery in the text ROIs.
        h, w = frame.shape[:2]
        if w < 640 or h < 360 or abs(w / h - 16 / 9) > .04:
            return False
        def bright(x, y, bottom):
            roi = frame[round(y*h/540):round(bottom*h/540), round(x*w/960):round(929*w/960)]
            return float((roi[:, :, :3].min(axis=2) > 200).mean())
        return (.50 <= bright(897, 302, 312) <= .94 and .50 <= bright(906, 320, 330) <= .94
                and bright(897, 313, 319) < .20 and bright(906, 332, 338) < .20)

    @staticmethod
    def _has_flight_keycap_contrast(frame) -> bool:
        """True when stacked Space + Ctrl flight badges stand out sharply above their gaps.

        Tolerates brighter background sky than strict ``_flight_keycaps`` while still
        rejecting uniform bright sky/clouds behind a grounded mount's right HUD column.
        """
        if MountVision._flight_keycaps(frame):
            return True
        h, w = frame.shape[:2]
        if w < 640 or h < 360 or abs(w / h - 16 / 9) > .04:
            return False
        def bright(x, y, bottom):
            roi = frame[round(y*h/540):round(bottom*h/540), round(x*w/960):round(929*w/960)]
            return float((roi[:, :, :3].min(axis=2) > 195).mean())
        space_b = bright(897, 302, 312)
        space_gap = bright(897, 313, 319)
        ctrl_b = bright(906, 320, 330)
        ctrl_gap = bright(906, 332, 338)
        return (
            space_b >= 0.42
            and ctrl_b >= 0.42
            and (space_b - space_gap) >= 0.25
            and (ctrl_b - ctrl_gap) >= 0.25
        )

    def inspect(self, frame: np.ndarray | None) -> MountSnapshot:
        if frame is None or frame.size == 0:
            return MountSnapshot(False, False, False, False, False, "unknown", False, False)
        fly_ratio = self._ratio(frame, "flying_hint", [0.87, 0.55, 0.985, 0.585])
        exit_ratio = self._ratio(frame, "exit_text", [0.895, 0.588, 0.923, 0.616])
        walk_ratio = self._ratio(frame, "walk_attack_icon", [0.725, 0.86, 0.78, 0.965])
        mount_icon_ratio = self._ratio(frame, "ground_mount_icon", [0.835, 0.86, 0.888, 0.965])
        self.last_ratios = {
            "fly": round(fly_ratio, 4),
            "exit": round(exit_ratio, 4),
            "walk": round(walk_ratio, 4),
            "gmount": round(mount_icon_ratio, 4),
        }
        fly_box = bool(float(self.th["flying_hint_ratio"]) <= fly_ratio <= float(self.th["flying_hint_ratio_max"]))
        exit_text = bool(float(self.th["exit_text_ratio"]) <= exit_ratio <= float(self.th["exit_text_ratio_max"]))
        ground_icon = mount_icon_ratio >= float(self.th["ground_mount_ratio"])
        walk_attack = bool(float(self.th["walk_attack_ratio"]) <= walk_ratio <= float(self.th["walk_attack_ratio_max"]))
        # Both flying and ground mounts hide the normal-attack mouse icon (walk_attack).
        # Requiring `not walk_attack` prevents bright sky/terrain passing behind `exit_text`
        # from falsely flipping a walking character into "fly" or "mount".
        flight_keycaps = self._flight_keycaps(frame)
        flight_keycap_ok = self._has_flight_keycap_contrast(frame)
        # Both flying and ground mounts hide the normal-attack mouse icon (walk_attack).
        # Requiring `not walk_attack` prevents bright sky/terrain passing behind `exit_text`
        # from falsely flipping a walking character into "fly" or "mount".
        flying_hint = bool(fly_box and exit_text and not walk_attack)
        mounted_hint = bool(exit_text and ground_icon and not walk_attack and not flying_hint)
        combat = self.combat.detect_combat_target(frame)
        boss_hp = bool(combat.get("hp_bar"))
        combat_target = bool(combat.get("present"))
        combat_screen = combat_target
        # Strict Space+Ctrl flight keycaps unambiguously prove airborne flight even when
        # sunlit rocks/sand behind `walk_attack_icon` push `walk_ratio` into [0.015, 0.15].
        if not flying_hint and not combat_target and (
            flight_keycaps or (not walk_attack and fly_ratio >= .05 and flight_keycap_ok)
        ):
            flying_hint, mounted_hint = True, False
        # Character-independent on-foot confirmation:
        # Different characters have different normal-attack weapon icons (sometimes thin/colored/dimmed
        # below walk_attack_ratio, or washed out >0.15 by bright pale grass/fog), whereas the right-side
        # party HP bars are identical for ALL characters and "退出骑乘" (exit_text) is ALWAYS present
        # while mounted or flying. When exit_ratio < 0.015 (zero "退出骑乘" pixels) and no Space+Ctrl
        # flight keycaps are present, live overworld party HUD guarantees on-foot regardless of bright
        # fog/sky pushing fly_ratio >= 0.25 (regression: shiny_restart_unsafe_or_exhausted_103942.jpg).
        party_on_foot = False
        if (not flying_hint and not mounted_hint and not walk_attack
                and not flight_keycaps and not flight_keycap_ok
                and exit_ratio < 0.015):
            try:
                party = self.combat.detect_party_slots(frame)
                if party.get("alive_slots_raw"):
                    party_on_foot = True
            except Exception:
                party_on_foot = False
        if flying_hint:
            state = "fly"
        elif mounted_hint:
            state = "mount"
        elif (walk_attack or party_on_foot) and combat_target:
            # Combat hides the mount HUD; the same-frame attack icon or party HUD + target confirms grounded.
            state = "combat_grounded"
        elif walk_attack or party_on_foot:
            state = "walk"
        else:
            state = "unknown"
        confirmed = bool(state in ("walk", "combat_grounded") or (walk_attack and combat_target))
        return MountSnapshot(mounted_hint, flying_hint, walk_attack or party_on_foot, boss_hp, combat_screen,
                             state, confirmed, combat_target, flight_keycap_ok)

    def detect(self, frame: np.ndarray | None) -> MountSnapshot:
        return self.inspect(frame)

    @staticmethod
    def walk_confirmed(snapshot: MountSnapshot | None) -> bool:
        if snapshot is None:
            return False
        if snapshot.state == "walk":
            return True
        return bool(snapshot.walk_attack_icon and (snapshot.boss_hp or snapshot.combat_screen))
