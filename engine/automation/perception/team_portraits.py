"""Auto-detect party characters from right-side HUD slots using APtools native avatar assets.

Matches cropped HUD party portrait tiles against APtools' own wiki/gacha character avatars
and optional user-captured live slot templates across resolutions.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

PORTRAIT_SIZE = 56
SLOT_COUNT = 3
# Normalized right-side party avatar column geometry (measured on 16:9 client HUD).
_SLOT_X_NORM = 1768.0 / 1920.0
_SLOT_Y0_NORM = 215.0 / 1080.0
_SLOT_DY_NORM = 85.0 / 1080.0
_SLOT_W_NORM = float(PORTRAIT_SIZE) / 1920.0
_SLOT_H_NORM = float(PORTRAIT_SIZE) / 1080.0

_AVATAR_DIR = Path(__file__).resolve().parents[3] / "public" / "gacha-assets" / "avatars"

TRACKED_CHARACTERS: tuple[tuple[str, str, str], ...] = (
    ("char:ruby", "红宝石", "103002.png"),
    ("char:minamoto_chiyo", "源千代", "104001.png"),
    ("char:tushan_xiaoyu", "涂山小玉", "101010.png"),
    ("char:morwyn", "末音", "109001.png"),
    ("char:shalle", "夏儿", "109002.png"),
    ("char:terara", "忒拉拉", "108001.png"),
    ("char:mitty", "米蒂", "108003.png"),
    ("char:metsa", "米砂", "107002.png"),
    ("char:han_youyou", "寒悠悠", "101003.png"),
    ("char:maple", "枫糖", "199008.png"),
    ("char:starborn", "星临者", "199001.png"),
    ("char:cathbelle", "姬瑟贝露", "112001.png"),
    ("char:lan_xiangzi", "兰香子", "101014.png"),
    ("char:abby", "阿比", "107003.png"),
    ("char:luruka", "璐璐卡", "108002.png"),
    ("char:anais", "艾妮丝", "112002.png"),
    ("char:faridah", "法兰塔", "111001.png"),
    ("char:katalua", "卡塔露", "108005.png"),
    ("char:lily", "莉莉", "102001.png"),
    ("char:nono", "诺诺", "199003.png"),
    ("char:peipei", "佩佩", "101008.png"),
    ("char:pengpeng", "芃芃", "101007.png"),
    ("char:symphoria", "西芙莉雅", "107001.png"),
)

# Live in-game HUD portrait captures saved by APtools (scored per-character via max()).
EXTRA_CHARACTER_TEMPLATES: tuple[tuple[str, str], ...] = (
    ("char:ruby", "live-103002.png"),
    ("char:minamoto_chiyo", "live-104001.png"),
    ("char:tushan_xiaoyu", "live-101010.png"),
    ("char:morwyn", "live-109001.png"),
    ("char:shalle", "live-109002.png"),
    ("char:terara", "live-108001.png"),
    ("char:mitty", "live-108003.png"),
    ("char:metsa", "live-107002.png"),
    ("char:han_youyou", "live-101003.png"),
    ("char:maple", "live-199008.png"),
    ("char:cathbelle", "live-112001.png"),
    ("char:lan_xiangzi", "live-101014.png"),
    ("char:luruka", "live-108002.png"),
    ("char:anais", "live-112002.png"),
    ("char:faridah", "live-111001.png"),
    ("char:lily", "live-102001.png"),
    ("char:peipei", "live-101008.png"),
    ("char:pengpeng", "live-101007.png"),
)

_TEMPLATE_CACHE: dict[str, tuple[str, np.ndarray]] | None = None
_VARIANT_CACHE: dict[str, tuple[str, list[np.ndarray]]] | None = None


def _valid_frame(frame: object) -> bool:
    return (
        isinstance(frame, np.ndarray)
        and frame.ndim == 3
        and frame.shape[0] >= 90
        and frame.shape[1] >= 160
        and frame.shape[2] >= 3
    )


def _extract_hud_slot(frame: np.ndarray, slot_idx: int, size: int = PORTRAIT_SIZE) -> np.ndarray:
    fh, fw = frame.shape[:2]
    x0 = max(0, int(round(_SLOT_X_NORM * fw)))
    x1 = min(fw, int(round((_SLOT_X_NORM + _SLOT_W_NORM) * fw)))
    y_norm = _SLOT_Y0_NORM + slot_idx * _SLOT_DY_NORM
    y0 = max(0, int(round(y_norm * fh)))
    y1 = min(fh, int(round((y_norm + _SLOT_H_NORM) * fh)))
    if x1 <= x0 or y1 <= y0:
        return np.zeros((size, size, 3), dtype=np.uint8)
    patch = frame[y0:y1, x0:x1, :3]
    interp = cv2.INTER_AREA if patch.shape[1] > size else cv2.INTER_LINEAR
    return cv2.resize(patch, (size, size), interpolation=interp)


def _read_avatar_tile(path: Path) -> np.ndarray | None:
    if not path.is_file():
        return None
    buf = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
    if img is None or img.ndim != 3:
        return None
    if img.shape[2] == 4:
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        backdrop = np.full_like(img[:, :, :3], 30, dtype=np.float32)
        bgr = (img[:, :, :3].astype(np.float32) * alpha + backdrop * (1.0 - alpha)).astype(np.uint8)
    else:
        bgr = img[:, :, :3]
    # Center-crop non-square wiki portraits to square before resizing to canonical tile size.
    ih, iw = bgr.shape[:2]
    if ih != iw:
        side = min(ih, iw)
        oy = max(0, (ih - side) // 4)
        ox = (iw - side) // 2
        bgr = bgr[oy : oy + side, ox : ox + side]
    return cv2.resize(bgr, (PORTRAIT_SIZE, PORTRAIT_SIZE), interpolation=cv2.INTER_AREA)


def load_templates() -> dict[str, tuple[str, np.ndarray]]:
    global _TEMPLATE_CACHE
    if _TEMPLATE_CACHE is not None:
        return _TEMPLATE_CACHE
    loaded: dict[str, tuple[str, np.ndarray]] = {}
    for spec, zh_name, filename in TRACKED_CHARACTERS:
        tile = _read_avatar_tile(_AVATAR_DIR / filename)
        if tile is not None:
            loaded[spec] = (zh_name, tile)
    _TEMPLATE_CACHE = loaded
    return loaded


def load_template_variants() -> dict[str, tuple[str, list[np.ndarray]]]:
    """Load primary wiki avatars plus live in-game HUD portrait captures per character."""
    global _VARIANT_CACHE
    if _VARIANT_CACHE is not None:
        return _VARIANT_CACHE
    base = load_templates()
    grouped: dict[str, tuple[str, list[np.ndarray]]] = {
        spec: (label, [tile]) for spec, (label, tile) in base.items()
    }
    label_map = {spec: label for spec, label, _ in TRACKED_CHARACTERS}
    for spec, filename in EXTRA_CHARACTER_TEMPLATES:
        tile = _read_avatar_tile(_AVATAR_DIR / filename)
        if tile is None:
            continue
        if spec in grouped:
            grouped[spec][1].append(tile)
        else:
            grouped[spec] = (label_map.get(spec, spec), [tile])
    _VARIANT_CACHE = grouped
    return grouped


def match_portrait_similarity(slot_tile: np.ndarray, ref_tile: np.ndarray) -> float:
    """Multi-scale normalized correlation between a cropped HUD slot and a reference avatar."""
    smooth_slot = cv2.GaussianBlur(slot_tile, (3, 3), 1.0)
    best = 0.0
    margin = 8
    for scale in (0.85, 0.95, 1.0, 1.10, 1.25):
        if scale == 1.0:
            candidate = ref_tile
        else:
            side = max(32, int(round(PORTRAIT_SIZE * scale)))
            scaled = cv2.resize(
                ref_tile,
                (side, side),
                interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR,
            )
            if side > PORTRAIT_SIZE:
                off = (side - PORTRAIT_SIZE) // 2
                candidate = scaled[off : off + PORTRAIT_SIZE, off : off + PORTRAIT_SIZE]
            else:
                pad = (PORTRAIT_SIZE - side) // 2
                candidate = cv2.copyMakeBorder(
                    scaled,
                    pad,
                    PORTRAIT_SIZE - side - pad,
                    pad,
                    PORTRAIT_SIZE - side - pad,
                    cv2.BORDER_REPLICATE,
                )
        core = cv2.GaussianBlur(candidate, (3, 3), 1.0)[margin:-margin, margin:-margin]
        if core.size == 0 or float(core.std(axis=(0, 1)).max()) < 3.0:
            continue
        res = cv2.matchTemplate(smooth_slot, core, cv2.TM_CCOEFF_NORMED)
        best = max(best, float(res.max()))
    return max(0.0, best)


def detect_slot_character(
    frame: np.ndarray | None,
    slot_index: int,
    *,
    min_score: float = 0.56,
    exclude_specs: set[str] | None = None,
    templates: dict[str, tuple[str, np.ndarray]] | None = None,
) -> tuple[str | None, str | None, float]:
    """Return (spec, zh_label, score) for slot_index (0-based) or (None, None, best_score)."""
    if not _valid_frame(frame) or not (0 <= slot_index < SLOT_COUNT):
        return None, None, 0.0
    if templates is not None:
        variants: dict[str, tuple[str, list[np.ndarray]]] = {
            spec: (label, [tpl] if isinstance(tpl, np.ndarray) else list(tpl))
            for spec, (label, tpl) in templates.items()
        }
    else:
        variants = load_template_variants()
    if not variants:
        return None, None, 0.0

    slot_tile = _extract_hud_slot(frame, slot_index)
    best_spec: str | None = None
    best_label: str | None = None
    best_score = 0.0
    runner_up = 0.0
    for spec, (label, ref_list) in variants.items():
        score = max((match_portrait_similarity(slot_tile, ref) for ref in ref_list), default=0.0)
        if score > best_score:
            runner_up = best_score
            best_score = score
            best_spec = spec
            best_label = label
        else:
            runner_up = max(runner_up, score)

    if (
        best_spec is not None
        and best_score >= min_score
        and best_score - runner_up >= 0.05
        and (not exclude_specs or best_spec not in exclude_specs)
    ):
        return best_spec, best_label, best_score
    return None, None, best_score


def detect_party_characters(
    frame: np.ndarray | None,
    *,
    min_score: float = 0.50,
    templates: dict[str, tuple[str, np.ndarray]] | None = None,
) -> list[tuple[str | None, str | None, float]]:
    """Detect characters for all 3 HUD party slots."""
    return [detect_slot_character(frame, i, min_score=min_score, templates=templates) for i in range(SLOT_COUNT)]
