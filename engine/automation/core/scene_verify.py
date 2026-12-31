"""Optional local flight-scene index + on-demand verifier used by FlightController.

No third-party scene images are bundled with the repository.  A local index is
opt-in (``APTOOLS_SCENE_INDEX`` or navigation ``round005.scene.index_path``),
is strictly confined to its own directory, and decodes reference images only
when a key altitude action needs verification through a byte-bounded LRU.

Verification outcome categories are explicit:
  verified            live frame matches the recorded scene at the target altitude
  failed              scene has enough landmarks but shows a different height
  insufficient_evidence  no index/asset/frame, occluded/sky, or camera rotation only
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .scene_cache import SceneCache
from ..perception.scene_match import SceneMatchResult, SceneMatcher

ALLOWED_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})
DEFAULT_MAX_INDEX_BYTES = 1024 * 1024
DEFAULT_MAX_IMAGE_BYTES = 8 * 1024 * 1024
DEFAULT_CACHE_BYTES = 32 * 1024 * 1024
DEFAULT_MAX_PARALLAX = 2.2
ROTATION_ONLY_DEG = 1.5
ROTATION_SHIFT_TOL = 3.0


class SceneIndexError(ValueError):
    """Raised when a local scene index violates the confined file rules."""


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


class SceneIndex:
    def __init__(self, index_path: Path, root: Path, entries: dict[str, dict[str, Any]]):
        self.index_path = index_path
        self.root = root
        self.entries = entries

    def resolve(self, scene_id: str) -> Path | None:
        entry = self.entries.get(str(scene_id))
        if entry is None:
            return None
        candidate = (self.root / entry["path"]).resolve()
        if not _inside(candidate, self.root):
            return None
        if candidate.suffix.lower() not in ALLOWED_EXTENSIONS:
            return None
        return candidate


def load_scene_index(index_path: Path | str, *, max_index_bytes: int = DEFAULT_MAX_INDEX_BYTES) -> SceneIndex:
    path = Path(index_path)
    if not path.is_file():
        raise SceneIndexError("index_not_found")
    if path.stat().st_size > int(max_index_bytes):
        raise SceneIndexError("index_too_large")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SceneIndexError(f"invalid_index_json:{type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise SceneIndexError("invalid_index_root")
    base = path.resolve().parent
    root_raw = data.get("root", ".")
    if not isinstance(root_raw, str) or Path(root_raw).is_absolute():
        raise SceneIndexError("invalid_root")
    root = (base / root_raw).resolve()
    if not _inside(root, base):
        raise SceneIndexError("root_escapes_index_directory")
    raw_scenes = data.get("scenes", data)
    if not isinstance(raw_scenes, dict):
        raise SceneIndexError("invalid_scenes")
    entries: dict[str, dict[str, Any]] = {}
    for scene_id, raw in raw_scenes.items():
        if scene_id in ("version", "root"):
            continue
        if isinstance(raw, str):
            entry = {"path": raw}
        elif isinstance(raw, dict):
            entry = dict(raw)
        else:
            raise SceneIndexError(f"invalid_scene_entry:{scene_id}")
        rel = entry.get("path")
        if not isinstance(rel, str) or not rel.strip():
            raise SceneIndexError(f"missing_scene_path:{scene_id}")
        rel_path = Path(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise SceneIndexError(f"scene_path_escapes:{scene_id}")
        if rel_path.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise SceneIndexError(f"scene_type_not_allowed:{scene_id}")
        resolved = (root / rel_path).resolve()
        if not _inside(resolved, root):
            raise SceneIndexError(f"scene_path_escapes:{scene_id}")
        height = entry.get("height")
        if height is not None:
            try:
                height = float(height)
            except (TypeError, ValueError):
                raise SceneIndexError(f"invalid_height:{scene_id}")
            if not math.isfinite(height):
                raise SceneIndexError(f"invalid_height:{scene_id}")
        entries[str(scene_id)] = {"path": str(rel_path), "height": height}
    return SceneIndex(path, root, entries)


class SceneVerifier:
    """Production verifier: local reference index + lazy decode + LRU + matcher."""

    def __init__(self, *, index_path: Path | str | None = None, index: SceneIndex | None = None,
                 matcher: SceneMatcher | None = None, cache: SceneCache | None = None,
                 max_cache_bytes: int = DEFAULT_CACHE_BYTES,
                 max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
                 max_parallax: float = DEFAULT_MAX_PARALLAX):
        self.index_path = Path(index_path) if index_path else None
        self.index_error = ""
        self.index: SceneIndex | None = index
        if self.index is None and self.index_path is not None:
            try:
                self.index = load_scene_index(self.index_path)
            except SceneIndexError as exc:
                self.index_error = str(exc)
            except OSError:
                self.index_error = "index_unreadable"
        self.max_image_bytes = int(max_image_bytes)
        self.max_parallax = float(max_parallax)
        self.matcher = matcher or SceneMatcher()
        self.cache = cache or SceneCache(max_bytes=int(max_cache_bytes), loader=self._load_scene)
        self.decode_attempts = 0
        self.stats = {"requests": 0, "verified": 0, "failed": 0, "insufficient": 0}

    @property
    def available(self) -> bool:
        return self.index is not None

    def _load_scene(self, scene_id: str) -> np.ndarray | None:
        if self.index is None:
            return None
        path = self.index.resolve(scene_id)
        if path is None or not path.is_file():
            return None
        try:
            if path.stat().st_size > self.max_image_bytes:
                return None
            raw = path.read_bytes()
        except OSError:
            return None
        self.decode_attempts += 1
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            return None
        return image

    @staticmethod
    def _image(observation: Any) -> np.ndarray | None:
        if observation is None:
            return None
        image = getattr(observation, "image", observation)
        if not isinstance(image, np.ndarray) or image.size == 0:
            return None
        return image

    def verify(self, rec: Any, *, before: Any = None, after: Any = None) -> tuple[str, str, str]:
        """Return ``(status, evidence, reason)`` for one completed action."""
        self.stats["requests"] += 1
        if getattr(rec, "verify", "") == "mode" and not getattr(rec,"scene_id",None):
            # Legacy recordings carry a mode hint but no reference for absolute altitude.
            return "executed_unverified", "mode_change_requires_confirmation", "legacy_mode_only"
        if self.index is None:
            reason = self.index_error or "scene_assets_unavailable"
            self.stats["insufficient"] += 1
            return "insufficient_evidence", "scene_assets_unavailable", reason
        scene_id = getattr(rec, "scene_id", None)
        if not scene_id:
            self.stats["insufficient"] += 1
            return "insufficient_evidence", "scene_id_missing", "action_without_scene_id"
        reference = self.cache.get(str(scene_id))
        if reference is None:
            self.stats["insufficient"] += 1
            return "insufficient_evidence", "scene_asset_missing", f"missing_or_undecodable:{scene_id}"
        after_img = self._image(after)
        before_img = self._image(before)
        if before_img is None or after_img is None:
            self.stats["insufficient"] += 1
            return "insufficient_evidence", "live_frame_missing", "before_or_after_frame_unavailable"
        if getattr(rec, "mode", "") == "hover" and getattr(rec, "duration", 0) >= .5:
            if np.array_equal(before_img, after_img):
                self.stats["insufficient"] += 1
                return "insufficient_evidence", "unchanged_frame", "no_visible_change"
        after_match: SceneMatchResult = self.matcher.match(reference, after_img)
        if after_match.status != "matched":
            self.stats["insufficient"] += 1
            return ("insufficient_evidence", f"insufficient_landmarks:{after_match.reason}",
                    "live_scene_not_matchable")
        # Pure camera rotation between the start and end frames is not altitude proof.
        between = self.matcher.match(before_img, after_img)
        if between.status == "matched":
            rotation = abs(float(between.rotation_deg or 0.0))
            shift_y = abs(float(between.shift_y or 0.0))
            parallax = float(between.parallax or 0.0)
            if rotation >= ROTATION_ONLY_DEG and shift_y <= ROTATION_SHIFT_TOL and parallax <= self.max_parallax:
                self.stats["insufficient"] += 1
                return ("insufficient_evidence", "camera_rotation_only",
                        f"rotation={rotation:.2f},shift_y={shift_y:.2f},parallax={parallax:.2f}")
        parallax_after = float(after_match.parallax if after_match.parallax is not None else 999.0)
        # Similarity fitting can hide a large vertical translation in an otherwise perfect match.
        from ..perception.scene_match import SCENE_H
        if abs(float(after_match.shift_y or 0.0)) > SCENE_H * 0.05:
            self.stats["failed"] += 1
            return "failed", "altitude_mismatch", f"vertical_offset={after_match.shift_y}"
        if parallax_after > self.max_parallax:
            self.stats["failed"] += 1
            return ("failed", "altitude_mismatch",
                    f"parallax={parallax_after:.2f}>threshold={self.max_parallax:.2f}")
        self.stats["verified"] += 1
        return ("verified", "scene_verified",
                f"inliers={after_match.inliers},parallax={parallax_after:.2f},rotation={after_match.rotation_deg}")


def build_scene_verifier(config: dict | None = None, *, env: dict[str, str] | None = None) -> SceneVerifier:
    """Build the verifier from navigation/task config or the optional local env path."""
    cfg = dict(config or {})
    round_cfg = cfg.get("round005") if isinstance(cfg.get("round005"), dict) else cfg
    scene_cfg = round_cfg.get("scene") if isinstance(round_cfg.get("scene"), dict) else {}
    env_map = os.environ if env is None else env
    index_path = (scene_cfg.get("index_path") or round_cfg.get("scene_index_path")
                  or env_map.get("APTOOLS_SCENE_INDEX") or None)
    if not index_path and env_map.get("APPDATA"):
        local = Path(env_map["APPDATA"]) / "com.aptools.desktop" / "boss-scenes-v1" / "index.json"
        if local.is_file():
            index_path = local
    try:
        max_cache = int(scene_cfg.get("cache_max_bytes") or round_cfg.get("scene_cache_max_bytes")
                        or DEFAULT_CACHE_BYTES)
    except (TypeError, ValueError):
        max_cache = DEFAULT_CACHE_BYTES
    return SceneVerifier(index_path=index_path, max_cache_bytes=max(1, max_cache))
