"""Auto-detect party characters (Ruby / Minamoto Chiyo / Tushan Xiaoyu) from HUD portraits.

Slot geometry and normalized cross-correlation scoring match OK-AP team_portraits.py
(1920x1080 reference, scaled cleanly to any resolution).
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

PORTRAIT_SIZE = 56
SLOT_COUNT = 3
_SLOT_STEP = 85
_AVATAR_DIR = Path(__file__).resolve().parents[3] / "public" / "gacha-assets" / "avatars"

TRACKED_CHARACTERS: tuple[tuple[str, str, str], ...] = (
    ("char:ruby", "红宝石", "hud-Ruby.png"),
    ("char:minamoto_chiyo", "源千代", "hud-MinamotoChiyo.png"),
    ("char:tushan_xiaoyu", "涂山小玉", "hud-TushanXiaoyu.png"),
    ("char:morwyn", "末音", "hud-Morwyn.png"),
    ("char:shalle", "夏儿", "hud-Shalle.png"),
    ("char:terara", "忒拉拉", "hud-Terara.png"),
    ("char:mitty", "米蒂", "hud-Mitty.png"),
    ("char:metsa", "米砂", "hud-Metsa.png"),
    ("char:han_youyou", "寒悠悠", "hud-HanYouyou.png"),
    ("char:maple", "枫糖", "hud-Maple.png"),
    ("char:starborn", "星临者", "hud-Starborn.png"),
    ("char:cathbelle", "姬瑟贝露", "hud-Cathbelle.png"),
    ("char:lan_xiangzi", "兰香子", "hud-LanXiangzi.png"),
    ("char:abby", "阿比", "hud-Abby.png"),
    ("char:luruka", "璐璐卡", "hud-Luruka.png"),
    ("char:anais", "艾妮丝", "hud-Anais.png"),
    ("char:faridah", "法兰塔", "hud-Faridah.png"),
    ("char:katalua", "卡塔露", "hud-Katalua.png"),
    ("char:lily", "莉莉", "hud-Lily.png"),
    ("char:nono", "诺诺", "hud-Nono.png"),
    ("char:peipei", "佩佩", "hud-Peipei.png"),
    ("char:pengpeng", "芃芃", "hud-Pengpeng.png"),
    ("char:symphoria", "西芙莉雅", "hud-Symphoria.png"),
)

_TEMPLATE_CACHE: dict[str, tuple[str, np.ndarray]] | None = None


def _valid_frame(frame: object) -> bool:
    return (
        isinstance(frame, np.ndarray)
        and frame.ndim == 3
        and frame.shape[0] >= 90
        and frame.shape[1] >= 160
        and frame.shape[2] >= 3
    )


def _slot_crop(frame: np.ndarray, index: int, left: int = 1768, top: int = 215, size: int = PORTRAIT_SIZE) -> np.ndarray:
    h, w = frame.shape[:2]
    t = top + index * _SLOT_STEP
    y1, y2 = round(t * h / 1080), round((t + size) * h / 1080)
    x1, x2 = round(left * w / 1920), round((left + size) * w / 1920)
    crop = frame[max(0, y1):min(h, y2), max(0, x1):min(w, x2), :3]
    if crop.size == 0:
        return np.zeros((size, size, 3), dtype=np.uint8)
    return cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA if crop.shape[1] > size else cv2.INTER_LINEAR)


def _load_avatar_bgr(path: Path) -> np.ndarray | None:
    if not path.is_file():
        return None
    raw = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
    if img is None or img.ndim != 3:
        return None
    if img.shape[2] == 4:
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        bg = np.full_like(img[:, :, :3], 32, dtype=np.float32)
        bgr = (img[:, :, :3].astype(np.float32) * alpha + bg * (1.0 - alpha)).astype(np.uint8)
    else:
        bgr = img[:, :, :3]
    return cv2.resize(bgr, (PORTRAIT_SIZE, PORTRAIT_SIZE), interpolation=cv2.INTER_AREA)


def load_templates() -> dict[str, tuple[str, np.ndarray]]:
    global _TEMPLATE_CACHE
    if _TEMPLATE_CACHE is not None:
        return _TEMPLATE_CACHE
    out: dict[str, tuple[str, np.ndarray]] = {}
    for spec, label, filename in TRACKED_CHARACTERS:
        img = _load_avatar_bgr(_AVATAR_DIR / filename)
        if img is not None:
            out[spec] = (label, img)
    _TEMPLATE_CACHE = out
    return out


def portrait_score(portrait: np.ndarray, template: np.ndarray) -> float:
    """Compare a HUD portrait against an avatar template across slight scale variance."""
    blurred_portrait = cv2.GaussianBlur(portrait, (0, 0), 1.1)
    best = 0.0
    for scale in (0.88, 1.0, 1.12):
        if scale == 1.0:
            tpl = template
        else:
            ns = max(32, int(round(PORTRAIT_SIZE * scale)))
            resized = cv2.resize(template, (ns, ns), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR)
            if ns > PORTRAIT_SIZE:
                off = (ns - PORTRAIT_SIZE) // 2
                tpl = resized[off:off + PORTRAIT_SIZE, off:off + PORTRAIT_SIZE]
            else:
                pad = (PORTRAIT_SIZE - ns) // 2
                tpl = cv2.copyMakeBorder(resized, pad, PORTRAIT_SIZE - ns - pad, pad, PORTRAIT_SIZE - ns - pad, cv2.BORDER_REPLICATE)
        center = cv2.GaussianBlur(tpl, (0, 0), 1.1)[7:-7, 7:-7]
        if center.size == 0 or float(center.std(axis=(0, 1)).max()) < 3.0:
            continue
        scores = cv2.matchTemplate(blurred_portrait, center, cv2.TM_CCOEFF_NORMED)
        best = max(best, float(scores.max()))
    return max(0.0, best)


def detect_slot_character(
    frame: np.ndarray | None,
    slot_index: int,
    *,
    min_score: float = 0.60,
    exclude_specs: set[str] | None = None,
    templates: dict[str, tuple[str, np.ndarray]] | None = None,
) -> tuple[str | None, str | None, float]:
    """Return (spec, zh_label, score) for slot_index (0-based) or (None, None, best_score)."""
    if not _valid_frame(frame) or not (0 <= slot_index < SLOT_COUNT):
        return None, None, 0.0
    tpls = templates if templates is not None else load_templates()
    if not tpls:
        return None, None, 0.0
    portrait = _slot_crop(frame, slot_index)
    best_spec: str | None = None
    best_label: str | None = None
    best_score = 0.0
    runner_up_score = 0.0
    for spec, (label, tpl) in tpls.items():
        score = portrait_score(portrait, tpl)
        if score > best_score:
            runner_up_score = best_score
            best_score = score
            best_spec = spec
            best_label = label
        else:
            runner_up_score = max(runner_up_score, score)
    # A claimed character may still be the strongest visual match. Never promote a weaker one.
    if (
        best_spec is not None
        and best_score >= min_score
        and best_score - runner_up_score >= 0.05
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
