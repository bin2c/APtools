"""Boss identity, lock state, two-frame HP evidence, phase shifts and kill classification."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
PRESET_DIR = ROOT / "engine" / "boss_presets"

ALIASES: dict[str, str] = {
    "鹿": "森境鹿", "森镜鹿": "森境鹿", "鲨鱼": "猎燃狂鲨", "晶晶莹": "晶晶萤",
    "角斗蜥（红）": "角斗蜥", "角斗蜥(红)": "角斗蜥",
    "蓝羽西格尼": "蓝羽西格尼", "森境鹿": "森境鹿", "猎燃狂鲨": "猎燃狂鲨",
    "晶晶萤": "晶晶萤", "角斗蜥": "角斗蜥",
    "幻域兽·柯瑞夏": "柯瑞夏", "幻域兽柯瑞夏": "柯瑞夏", "柯瑞亚": "柯瑞夏",
    "幻域兽·阿玛尔蒂亚": "阿玛尔蒂亚", "幻域兽阿玛尔蒂亚": "阿玛尔蒂亚",
}


def canonical_name(name: str | None) -> str:
    clean = re.sub(r"\s+", "", str(name or ""))
    return ALIASES.get(clean, clean)


@dataclass(frozen=True)
class BossTarget:
    target_id: str
    name: str
    region: str | None
    route_id: str | None
    anchor_id: str | None
    start_anchor_id: str | None
    preset_key: str | None
    calibration: str = "calibrated"  # calibrated | untracked | pending_two_point

    def matches_name(self, observed: str | None) -> bool:
        if not observed:
            return False
        obs = canonical_name(observed)
        tgt = canonical_name(self.name)
        if not obs or not tgt:
            return False
        if obs == tgt or tgt in obs:
            return True
        # Strip decorative UI/OCR noise (e.g. "@．0森彩《灵蝶" -> "森彩灵蝶")
        obs_cjk = re.sub(r"[^\u4e00-\u9fff]", "", obs)
        tgt_cjk = re.sub(r"[^\u4e00-\u9fff]", "", tgt)
        if not obs_cjk or not tgt_cjk:
            return False
        if obs_cjk == tgt_cjk or tgt_cjk in obs_cjk:
            return True
        if len(tgt_cjk) >= 3 and len(obs_cjk) == len(tgt_cjk):
            diff = sum(1 for a, b in zip(obs_cjk, tgt_cjk) if a != b)
            return diff <= 1
        return False


class BossTargetCatalog:
    def __init__(self, preset_dir: Path | str | None = None, anchor_catalog: Any | None = None):
        self.preset_dir = Path(preset_dir) if preset_dir else PRESET_DIR
        self._anchor_catalog = anchor_catalog
        self._presets: dict[str, dict[str, Any]] = {}
        self._local_aliases: dict[str, str] = {}
        try:
            index = json.loads((self.preset_dir / "index.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            index = {}
        for name, key in index.items():
            try:
                data = json.loads((self.preset_dir / f"{key}.json").read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            canon = canonical_name(data.get("name") or name)
            aliases = [str(a).strip() for a in (data.get("aliases") or ()) if str(a).strip()]
            self._presets[canon] = {
                "name": canon, "key": key, "region": data.get("region", "xysg"),
                "anchor": data.get("anchor") or {}, "aliases": aliases,
            }
            for raw_alias in (name, *aliases):
                c_alias = canonical_name(raw_alias)
                if c_alias and c_alias != canon:
                    self._local_aliases[c_alias] = canon

    def _get_anchor_catalog(self):
        if self._anchor_catalog is not None:
            return self._anchor_catalog
        from .anchor_catalog import AnchorCatalog, default_anchor_catalog
        if self.preset_dir == PRESET_DIR:
            self._anchor_catalog = default_anchor_catalog()
        else:
            self._anchor_catalog = AnchorCatalog(preset_dir=self.preset_dir)
        return self._anchor_catalog

    def _dynamic_direct_bosses(self) -> dict[str, tuple[str, str]]:
        """Discover all direct-teleport Boss / Mythical Boss anchors dynamically from AnchorCatalog."""
        out: dict[str, tuple[str, str]] = {}
        try:
            ac = self._get_anchor_catalog()
            for anchor in ac.iter_boss_anchors():
                full = canonical_name(anchor.name)
                if full:
                    out.setdefault(full, (anchor.region, anchor.local_id))
                if "·" in anchor.name:
                    short = canonical_name(anchor.name.split("·", 1)[-1])
                    if short:
                        out.setdefault(short, (anchor.region, anchor.local_id))
        except Exception:
            pass
        return out

    def resolve(self, raw_name: str) -> BossTarget:
        name = canonical_name(raw_name)
        name = self._local_aliases.get(name, name)
        if "·" in name and name not in self._presets:
            short = canonical_name(name.split("·", 1)[-1])
            if short in self._presets:
                name = short
        item = self._presets.get(name)
        if item:
            anchor = item["anchor"]
            anchor_id = str(anchor.get("id", "")) or None
            return BossTarget(f"boss:{name}", name, str(item["region"]), str(item["key"]), anchor_id,
                              anchor_id, str(item["key"]), "calibrated")
        # Any direct-teleport Boss / Mythical Boss registered in AnchorCatalog / teleports.json
        # automatically resolves without requiring hardcoded Python entries.
        direct_bosses = self._dynamic_direct_bosses()
        if name in direct_bosses:
            region, anchor_id = direct_bosses[name]
            short_name = canonical_name(name.split("·", 1)[-1]) if "·" in name else name
            return BossTarget(f"boss:{short_name}", short_name, region, None, anchor_id, anchor_id, None, "calibrated")
        if "·" in name:
            short = canonical_name(name.split("·", 1)[-1])
            if short in direct_bosses:
                region, anchor_id = direct_bosses[short]
                return BossTarget(f"boss:{short}", short, region, None, anchor_id, anchor_id, None, "calibrated")
        return BossTarget(f"boss:{name}", str(raw_name).strip() or name, None, None, None, None, None, "untracked")

    def all_known_names(self) -> tuple[str, ...]:
        """Return every known Boss name and alias dynamically (presets + direct bosses + aliases)."""
        names: list[str] = []
        seen: set[str] = set()
        def _add(val: str) -> None:
            clean = str(val or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                names.append(clean)
        for key, item in self._presets.items():
            _add(key)
            for alias in item.get("aliases") or ():
                _add(alias)
        for key in self._dynamic_direct_bosses().keys():
            _add(key)
        for alias in ALIASES.keys():
            _add(alias)
        return tuple(names)

    def all_targets(self) -> list[BossTarget]:
        """Return deduplicated calibrated BossTarget objects for all registered Bosses."""
        out: list[BossTarget] = []
        seen: set[str] = set()
        for name in list(self._presets.keys()) + list(self._dynamic_direct_bosses().keys()):
            target = self.resolve(name)
            if target.name not in seen:
                seen.add(target.name)
                out.append(target)
        return out


@dataclass
class EngagementEvent:
    state: str
    reason: str = ""
    kill_confirmed: bool = False
    damage_confirmed: bool = False
    reposition_requested: bool = False
    lock_requested: bool = False
    completed_count_delta: int = 0
    ts: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class EngagementState:
    state: str = "idle"
    last_hp: float | None = None
    min_hp: float | None = None
    damage_frames: int = 0
    low_hp_frames: int = 0
    kill_confirmed: bool = False
    lock_state: str = "unknown"
    target_seen: bool = False
    last_progress_at: float | None = None
    lock_lost_since: float | None = None
    lock_requests: int = 0
    reposition_requests: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)


class EngagementTracker:
    def __init__(self, target: BossTarget, *, hp_drop_threshold: float = 0.01, no_progress_sec: float = 45.0,
                 lock_loss_grace_sec: float = 1.5, lock_request_cooldown_sec: float = 1.5,
                 kill_hp_ratio: float = 0.02):
        self.target = target
        self.hp_drop_threshold = float(hp_drop_threshold)
        self.no_progress_sec = float(no_progress_sec)
        self.lock_loss_grace_sec = float(lock_loss_grace_sec)
        self.lock_request_cooldown = float(lock_request_cooldown_sec)
        self.kill_hp_ratio = float(kill_hp_ratio)
        self.state = EngagementState()
        self._pending_lock_at: float | None = None
        self._last_reposition_emit: float | None = None

    @staticmethod
    def _get(obs: Any, key: str, default: Any = None) -> Any:
        if isinstance(obs, dict):
            return obs.get(key, default)
        return getattr(obs, key, default)

    def request_lock(self, now: float) -> bool:
        """Request at most one lock confirmation when not already locked/locked-pending."""
        if self.state.lock_state == "locked":
            return False
        if self._pending_lock_at is not None and now - self._pending_lock_at < 1.0:
            return False
        if self._pending_lock_at is not None and now - self._pending_lock_at < self.lock_request_cooldown:
            return False
        self._pending_lock_at = float(now)
        self.state.lock_requests += 1
        return True

    def notify_lock_clicked(self, now: float) -> None:
        self._pending_lock_at = float(now)

    def _record(self, event: EngagementEvent, now: float) -> EngagementEvent:
        self.state.history.append({"ts": now, "state": event.state, "reason": event.reason,
                                   "hp": self.state.last_hp, "kill": event.kill_confirmed,
                                   "damage": event.damage_confirmed})
        self.state.history = self.state.history[-300:]
        event.ts = now
        return event

    def observe(self, obs: Any, now: float) -> EngagementEvent:
        now = float(now)
        prev_state = self.state.state
        name = self._get(obs, "target_name")
        target_present = self._get(obs, "target_present", None)
        if target_present is None:
            target_present = name is not None or self._get(obs, "boss_hp") is not None or self.state.target_seen
        lock_raw = self._get(obs, "lock_state", "unknown")
        if isinstance(lock_raw, bool):
            lock_raw = "locked" if lock_raw else "unlocked"
        lock_state = str(lock_raw or "unknown").lower()
        hp_value = self._get(obs, "boss_hp", None)
        try:
            hp = None if hp_value is None else float(hp_value)
        except (TypeError, ValueError):
            hp = None
        if hp is not None and hp > 1.5:  # also accept raw pixel width when caller supplies pixels
            hp = None  # unnormalised pixels are not comparable without a bar width
        death_signal = bool(self._get(obs, "death_evidence", False) or self._get(obs, "target_defeated", False))
        switch_failed = bool(self._get(obs, "switch_unconfirmed", False))
        if switch_failed:
            self.state.state = "switch_unconfirmed"
            return self._record(EngagementEvent("switch_unconfirmed", "team_switch_unconfirmed"), now)
        if self.state.kill_confirmed:
            return self._record(EngagementEvent("dead", "kill_already_confirmed", kill_confirmed=False), now)
        if death_signal and self.state.target_seen:
            # Kill evidence must still be confirmed on two frames, but it may arrive after the
            # target nameplate has faded with the emptied HP bar.
            self.state.low_hp_frames += 1
            if self.state.low_hp_frames >= 2:
                self.state.kill_confirmed = True
                self.state.state = "dead"
                return self._record(EngagementEvent("dead", "kill_evidence_confirmed", kill_confirmed=True,
                                                    completed_count_delta=1), now)
            self.state.state = "death_pending_confirmation"
            return self._record(EngagementEvent("death_pending_confirmation", "one_frame_death_evidence"), now)
        if not target_present and name is None and hp is None:
            if self.state.lock_state == "locked":
                if self.state.lock_lost_since is None:
                    self.state.lock_lost_since = now
                elapsed = now - self.state.lock_lost_since
                if elapsed < self.lock_loss_grace_sec:
                    self.state.state = "lock_lost"
                    return self._record(EngagementEvent("lock_lost", "brief_occlusion_or_lock_loss"), now)
                self.state.lock_state = "lost"
                self.state.state = "target_vanished"
                return self._record(EngagementEvent("target_vanished", "target_or_lock_missing_not_kill"), now)
            if self.state.target_seen:
                self.state.state = "target_vanished"
                return self._record(EngagementEvent("target_vanished", "target_not_visible_not_kill"), now)
            if lock_state == "unlocked":
                self.state.state = "not_spawned"
                return self._record(EngagementEvent("not_spawned", "no_target_evidence"), now)
            self.state.state = "waiting_target"
            return self._record(EngagementEvent("waiting_target", "identity_not_confirmed"), now)

        # Identity gate: generic HP from another enemy must never enter this target's ledger.
        if name is not None and not self.target.matches_name(name):
            self.state.state = "target_mismatch"
            return self._record(EngagementEvent("target_mismatch", f"observed:{canonical_name(name)}"), now)
        identity_ok = bool(name is not None and self.target.matches_name(name))
        if not identity_ok and hp is not None and not self.state.target_seen:
            self.state.state = "identity_unknown"
            return self._record(EngagementEvent("identity_unknown", "hp_without_target_identity"), now)
        if identity_ok:
            self.state.target_seen = True
        if lock_state == "locked" or lock_state in ("true", "yes"):
            self.state.lock_state = "locked"
            self.state.lock_lost_since = None
            self._pending_lock_at = None
        elif lock_state in ("unlocked", "lost") and self.state.lock_state == "locked":
            self.state.lock_state = "lost"
            self.state.lock_lost_since = self.state.lock_lost_since or now
        # Explicit death signal / near-zero HP must be observed on matching identity for two frames.
        death_here = identity_ok and (death_signal or (hp is not None and hp <= self.kill_hp_ratio))
        if death_here:
            self.state.low_hp_frames += 1
            if self.state.low_hp_frames >= 2:
                self.state.kill_confirmed = True
                self.state.state = "dead"
                return self._record(EngagementEvent("dead", "kill_evidence_confirmed", kill_confirmed=True,
                                                    completed_count_delta=1), now)
            self.state.state = "death_pending_confirmation"
            return self._record(EngagementEvent("death_pending_confirmation", "one_frame_death_or_zero_hp"), now)
        else:
            self.state.low_hp_frames = 0
        if hp is not None:
            previous = self.state.last_hp
            if previous is not None and hp > previous + max(0.2, 0.5 * max(previous, 0.1)) and hp >= 0.45:
                # Two consecutive large recoveries are a phase heal, not a fresh target.
                self.state.state = "phase_shift"
                self.state.last_hp = hp
                self.state.damage_frames = 0
                self.state.last_progress_at = self.state.last_progress_at or now
                return self._record(EngagementEvent("phase_shift", "bar_recovered_phase"), now)
            drop = None if previous is None else previous - hp
            if drop is not None and drop >= self.hp_drop_threshold:
                self.state.damage_frames += 1
                self.state.last_hp = hp
                self.state.min_hp = hp if self.state.min_hp is None else min(self.state.min_hp, hp)
                if self.state.damage_frames >= 2:
                    if self.state.last_progress_at is None or hp < (self.state.min_hp or 1.0) + 0.02:
                        self.state.last_progress_at = now
                    self._last_reposition_emit = None
                    self.state.state = "fighting"
                    return self._record(EngagementEvent("fighting", "hp_drop_confirmed",
                                                        damage_confirmed=True), now)
                self.state.state = "damage_pending_confirmation"
                return self._record(EngagementEvent("damage_pending_confirmation", "one_frame_drop"), now)
            if drop is not None and drop < 0 and hp <= previous + 0.2:
                self.state.damage_frames = 0
            if drop is not None:
                self.state.last_hp = hp
            else:
                self.state.last_hp = hp
            if self.state.last_progress_at is None:
                self.state.last_progress_at = now
        else:
            self.state.state = "hp_occluded"
        if self.state.lock_state == "lost":
            self.state.state = "lock_lost"
            return self._record(EngagementEvent("lock_lost", "lock_marker_lost_not_kill"), now)
        if self.state.last_progress_at is not None and now - self.state.last_progress_at >= self.no_progress_sec:
            if self._last_reposition_emit is None or now - self._last_reposition_emit >= self.no_progress_sec:
                self._last_reposition_emit = now
                self.state.reposition_requests += 1
                self.state.state = "reposition_needed"
                return self._record(EngagementEvent("reposition_needed", "45s_no_damage_progress",
                                                    reposition_requested=True), now)
        if self.state.state in ("idle", "not_spawned", "waiting_target", "identity_unknown", "target_mismatch"):
            self.state.state = "engaged" if lock_state != "unknown" else "approached"
            if lock_state == "unlocked":
                self.state.state = "lock_required"
        elif prev_state in ("reposition_needed", "target_vanished", "lock_lost", "death_pending_confirmation"):
            self.state.state = "fighting"
        return self._record(EngagementEvent(self.state.state, "observation"), now)

    def notify_repositioned(self, now: float) -> None:
        self.state.last_progress_at = float(now)
        self._last_reposition_emit = None
        if self.state.state == "reposition_needed":
            self.state.state = "fighting"
