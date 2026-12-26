"""System-wide daily-reset / monthly-card / reward popup detector & multi-click dismisser.

Handles full-screen modal popups that can interrupt any automated task (especially at 04:00 daily
reset: Monthly Card claim -> Reward 「获得」 -> 「点击下方空白处关闭」 -> chained daily login /
event / confirm dialogs). Designed to add zero overhead on normal frames and zero false positives
in regular gameplay menus.
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any, Callable

import cv2
import numpy as np

# Safe blank click coordinate below reward items & "点击下方空白处关闭" (y≈0.75) and above UID (y≈0.98).
SAFE_BLANK_CLICK = (0.50, 0.86)

# Explicit bottom-bar dismiss prompts (very high specificity even without blur check).
_BOTTOM_DISMISS_KEYWORDS = (
    "点击下方空白处关闭",
    "点击空白处关闭",
    "点击空白处继续",
    "点击任意位置关闭",
    "点击任意位置继续",
    "点击任意处关闭",
    "点击任意处继续",
    "点击屏幕继续",
    "点击屏幕关闭",
    "点击空白处",
    "下方空白处",
    "轻触屏幕继续",
    "轻触继续",
)

_CLAIM_KEYWORDS = (
    "立即领取",
    "点击领取",
    "一键领取",
    "每日领取",
    "领取今日",
)

_REWARD_HEADER_KEYWORDS = (
    "获得",
    "恭喜获得",
    "领取成功",
    "每日补给",
    "每日签到",
    "星愿祝福",
    "月卡",
)

_MODAL_CONFIRM_KEYWORDS = (
    "我知道了",
    "知道了",
    "确认",
    "确定",
    "领取",
)

_SHARED_OCR_LOCK = threading.Lock()
_SHARED_OCR: Any = None


@dataclass(frozen=True)
class PopupMatch:
    kind: str
    label: str
    click_norm: tuple[float, float]
    confidence: float = 0.0


@dataclass(frozen=True)
class DismissResult:
    dismissed: bool
    clicks: int = 0
    elapsed_sec: float = 0.0
    labels: tuple[str, ...] = ()


def _get_shared_ocr() -> Any:
    global _SHARED_OCR
    if _SHARED_OCR is not None:
        return _SHARED_OCR
    with _SHARED_OCR_LOCK:
        if _SHARED_OCR is None:
            from rapidocr_onnxruntime import RapidOCR
            _SHARED_OCR = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    return _SHARED_OCR


def _is_blurred_modal_backdrop(image_bgr: np.ndarray) -> bool:
    """Modal reward/monthly-card overlays blur the entire world including the top-left minimap."""
    if image_bgr is None or not isinstance(image_bgr, np.ndarray) or image_bgr.ndim < 3:
        return False
    h, w = image_bgr.shape[:2]
    if min(h, w) < 120:
        return False
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    mm = gray[int(h * 0.05):int(h * 0.18), int(w * 0.04):int(w * 0.11)]
    if mm.size < 100:
        return False
    blur_var = float(cv2.Laplacian(mm, cv2.CV_64F).var())
    # Real 4AM modal minimap laplacian variance is ~0.6; normal live minimap is >120.
    return blur_var < 35.0


def _ocr_roi_lines(image_bgr: np.ndarray, roi_norm: tuple[float, float, float, float], ocr: Any = None) -> list[dict]:
    """Run OCR on a normalized ROI `(x1, y1, x2, y2)` using OcrService, RapidOCR, or lazy shared RapidOCR."""
    h, w = image_bgr.shape[:2]
    x1 = max(0, min(w - 1, int(round(roi_norm[0] * w))))
    y1 = max(0, min(h - 1, int(round(roi_norm[1] * h))))
    x2 = max(x1 + 2, min(w, int(round(roi_norm[2] * w))))
    y2 = max(y1 + 2, min(h, int(round(roi_norm[3] * h))))

    if ocr is not None and hasattr(ocr, "recognize_region"):
        try:
            res = ocr.recognize_region(image_bgr, roi_norm, scale=1.0)
            lines = getattr(res, "lines", None) or []
            out = []
            for ln in lines:
                txt = str(ln.get("text", "")).replace(" ", "").strip()
                if not txt:
                    continue
                lx = float(ln.get("x", 0.0))
                ly = float(ln.get("y", 0.0))
                lw = float(ln.get("w", 0.0))
                lh = float(ln.get("h", 0.0))
                out.append({
                    "text": txt,
                    "score": float(ln.get("score", 0.0)),
                    "cx": max(0.0, min(1.0, (lx + lw * 0.5) / max(1, w))),
                    "cy": max(0.0, min(1.0, (ly + lh * 0.5) / max(1, h))),
                })
            return out
        except Exception:
            pass

    engine = ocr if callable(ocr) else _get_shared_ocr()
    crop = np.ascontiguousarray(image_bgr[y1:y2, x1:x2])
    if crop.size == 0:
        return []
    try:
        rows, _ = engine(crop)
    except Exception:
        return []
    out = []
    for pts, txt, sc in rows or []:
        clean = str(txt or "").replace(" ", "").strip()
        if not clean:
            continue
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        cx = (x1 + (min(xs) + max(xs)) * 0.5) / max(1, w)
        cy = (y1 + (min(ys) + max(ys)) * 0.5) / max(1, h)
        out.append({"text": clean, "score": float(sc), "cx": cx, "cy": cy})
    return out


def detect_daily_reward_popup(image_bgr: np.ndarray | None, ocr: Any = None) -> PopupMatch | None:
    """Detect 04:00 monthly-card / daily-reward / blurred modal popups on a BGR game frame."""
    if image_bgr is None or not isinstance(image_bgr, np.ndarray) or image_bgr.ndim < 3:
        return None
    h, w = image_bgr.shape[:2]
    if min(h, w) < 120:
        return None
    # Skip pure black/white loading screens.
    sample_mean = float(image_bgr[::8, ::8].mean())
    if sample_mean < 10.0 or sample_mean > 246.0:
        return None

    # 1. Bottom-center dismiss / claim prompt band (fast, high precision).
    bottom_lines = _ocr_roi_lines(image_bgr, (0.30, 0.70, 0.70, 0.94), ocr=ocr)
    for ln in bottom_lines:
        if ln["score"] < 0.52:
            continue
        txt = ln["text"]
        for kw in _BOTTOM_DISMISS_KEYWORDS:
            if kw in txt:
                return PopupMatch("blank_dismiss", kw, SAFE_BLANK_CLICK, ln["score"])
        for kw in _CLAIM_KEYWORDS:
            if kw in txt:
                return PopupMatch("claim_button", kw, (ln["cx"], ln["cy"]), ln["score"])

    # 2. Only check header / center buttons when backdrop is genuinely blurred (prevents false clicks on normal UI).
    if not _is_blurred_modal_backdrop(image_bgr):
        return None

    header_lines = _ocr_roi_lines(image_bgr, (0.36, 0.22, 0.64, 0.40), ocr=ocr)
    for ln in header_lines:
        if ln["score"] < 0.52:
            continue
        txt = ln["text"]
        for kw in _REWARD_HEADER_KEYWORDS:
            if kw in txt:
                return PopupMatch("reward_header", kw, SAFE_BLANK_CLICK, ln["score"])

    # Monthly-card splash / daily check-in / confirm button on blurred backdrop.
    mid_lines = _ocr_roi_lines(image_bgr, (0.28, 0.48, 0.72, 0.76), ocr=ocr)
    joined_mid = "".join(ln["text"] for ln in mid_lines if ln["score"] >= 0.50)
    if ("月卡" in joined_mid or "星愿" in joined_mid or "每日补给" in joined_mid or ("剩余" in joined_mid and "天" in joined_mid)):
        return PopupMatch("monthly_card", "月卡弹窗", SAFE_BLANK_CLICK, 0.8)
    for ln in mid_lines:
        if ln["score"] < 0.58:
            continue
        txt = ln["text"]
        for kw in _CLAIM_KEYWORDS:
            if kw in txt:
                return PopupMatch("claim_button", kw, (ln["cx"], ln["cy"]), ln["score"])
        for kw in _MODAL_CONFIRM_KEYWORDS:
            if txt == kw:
                return PopupMatch("modal_confirm", kw, (ln["cx"], ln["cy"]), ln["score"])
    return None


def dismiss_daily_popups(
    *,
    grab_frame: Callable[[], np.ndarray | None],
    click_norm: Callable[[float, float], Any],
    release_fn: Callable[[], Any] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    stop_check: Callable[[], bool] | None = None,
    report: Callable[[str, dict], None] | None = None,
    ocr: Any = None,
    max_clicks: int = 8,
    max_sec: float = 12.0,
    settle_sec: float = 0.75,
) -> DismissResult:
    """Repeatedly click away chained monthly-card / reward popups until the live game screen returns."""
    t0 = clock()
    clicks = 0
    labels: list[str] = []
    released = False
    grace_checked = False

    while clicks < max_clicks and (clock() - t0) < max_sec:
        if stop_check is not None and stop_check():
            break
        img = grab_frame()
        if img is None:
            break
        hit = detect_daily_reward_popup(img, ocr=ocr)
        if hit is None:
            # After clicking a monthly-card splash, the follow-up 「获得」 screen can take ~0.5s to fade in.
            if clicks > 0 and not grace_checked and (clock() - t0) + 0.55 < max_sec:
                grace_checked = True
                sleep(0.55)
                continue
            break
        grace_checked = False
        if not released and release_fn is not None:
            released = True
            try:
                release_fn()
            except Exception:
                pass
        clicks += 1
        labels.append(hit.label)
        if report is not None:
            try:
                report(
                    f"检测到月卡/领奖弹窗（{hit.label}），自动点击关闭（第 {clicks} 次）",
                    {"popupDismissed": True, "label": hit.label, "kind": hit.kind, "clicks": clicks},
                )
            except Exception:
                pass
        try:
            click_norm(hit.click_norm[0], hit.click_norm[1])
        except Exception:
            break
        sleep(settle_sec)

    elapsed = max(0.0, clock() - t0)
    if clicks > 0 and report is not None:
        try:
            report(
                f"已自动关闭月卡/领奖弹窗（共点 {clicks} 次，耗时 {elapsed:.1f}s），继续原任务",
                {"popupCleared": True, "clicks": clicks, "elapsedSec": round(elapsed, 2)},
            )
        except Exception:
            pass
    return DismissResult(dismissed=clicks > 0, clicks=clicks, elapsed_sec=elapsed, labels=tuple(labels))


def try_dismiss_popup_on_bus(
    *,
    bus: Any,
    backend: Any,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    stop_check: Callable[[], bool] | None = None,
    report: Callable[[str, dict], None] | None = None,
    release_fn: Callable[[], Any] | None = None,
    ocr: Any = None,
    initial_image: np.ndarray | None = None,
) -> DismissResult:
    """Adapter for CaptureFrameBus + InputBackend tasks (Boss, Shiny, Route, Teleport)."""
    if backend is None or not hasattr(backend, "click_norm"):
        return DismissResult(dismissed=False)
    first_holder = [initial_image]

    def _grab() -> np.ndarray | None:
        if first_holder[0] is not None:
            img = first_holder[0]
            first_holder[0] = None
            return img
        if bus is None:
            return None
        try:
            f = bus.latest() if hasattr(bus, "latest") else None
            if f is None and hasattr(bus, "wait_next"):
                f = bus.wait_next(int(getattr(bus, "last_seq", 0)), 0.15)
            return getattr(f, "image", None)
        except Exception:
            return None

    def _release() -> None:
        if release_fn is not None:
            release_fn()
        elif hasattr(backend, "keyguard"):
            try:
                backend.keyguard.release_all()
            except Exception:
                pass

    return dismiss_daily_popups(
        grab_frame=_grab,
        click_norm=lambda nx, ny: backend.click_norm(nx, ny),
        release_fn=_release,
        clock=clock,
        sleep=sleep,
        stop_check=stop_check,
        report=report,
        ocr=ocr,
    )
