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

# Safe blank click coordinates below reward items & "点击下方空白处关闭" (y≈0.75) and above UID (y≈0.98).
SAFE_BLANK_CLICK = (0.50, 0.86)
_BLANK_CLICK_CYCLE = (
    (0.50, 0.86),
    (0.50, 0.82),
    (0.50, 0.90),
    (0.50, 0.76),
)

# Explicit bottom-bar dismiss prompts (very high specificity even without blur check).
_BOTTOM_DISMISS_KEYWORDS = (
    "点击下方空白处关闭",
    "点击界面任意处关闭",
    "界面任意处关闭",
    "点击界面任意处",
    "点击空白处关闭",
    "点击空白处继续",
    "点击任意位置关闭",
    "点击任意位置继续",
    "点击任意处关闭",
    "点击任意处继续",
    "点击屏幕继续",
    "点击屏幕关闭",
    "点击空白处",
    "点击任意处",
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
    "重新连接",
    "重新登录",
    "重连",
    "重试",
    "我知道了",
    "知道了",
    "确认",
    "确定",
    "领取",
)

_CONFIRM_EXCLUDE_WORDS = ("取消", "返回", "放弃", "退出", "分解", "删除", "重置", "购买")

_OPAQUE_MODAL_ANCHOR_KEYWORDS = (
    "月卡",
    "星愿祝福",
    "星愿",
    "每日补给",
    "每日签到",
    "恭喜获得",
    "领取成功",
    "网络异常",
    "网络波动",
    "连接断开",
    "断开连接",
    "连接超时",
    "连接失败",
    "重新连接",
    "断线",
    "服务器",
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
            from engine.region_ocr import RapidOCR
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


def _match_confirm_line(ln: dict) -> str | None:
    if ln.get("score", 0.0) < 0.56:
        return None
    txt = str(ln.get("text", "") or "")
    if not txt or any(bad in txt for bad in _CONFIRM_EXCLUDE_WORDS):
        return None
    for kw in _MODAL_CONFIRM_KEYWORDS:
        if txt == kw:
            return kw
    if len(txt) <= 6:
        for kw in _MODAL_CONFIRM_KEYWORDS:
            if kw in txt:
                return kw
    return None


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

    # 1. Bottom-center dismiss / claim prompt band (fast, high precision, covers y=0.95..0.99 bottom hints).
    bottom_lines = _ocr_roi_lines(image_bgr, (0.24, 0.66, 0.76, 0.995), ocr=ocr)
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

    blurred = _is_blurred_modal_backdrop(image_bgr)

    # 2. On blurred modal backdrops, prioritize explicit confirm/claim buttons (e.g. Monthly Card 「确定」)
    #    before falling back to header/blank clicks so multi-step 04:00 chains click exact buttons first.
    if blurred:
        for ln in bottom_lines:
            kw = _match_confirm_line(ln)
            if kw is not None:
                return PopupMatch("modal_confirm", kw, (ln["cx"], ln["cy"]), ln["score"])

        mid_lines = _ocr_roi_lines(image_bgr, (0.26, 0.46, 0.74, 0.78), ocr=ocr)
        for ln in mid_lines:
            if ln["score"] >= 0.54:
                txt = ln["text"]
                for kw in _CLAIM_KEYWORDS:
                    if kw in txt:
                        return PopupMatch("claim_button", kw, (ln["cx"], ln["cy"]), ln["score"])
            kw = _match_confirm_line(ln)
            if kw is not None:
                return PopupMatch("modal_confirm", kw, (ln["cx"], ln["cy"]), ln["score"])

        header_lines = _ocr_roi_lines(image_bgr, (0.30, 0.16, 0.70, 0.42), ocr=ocr)
        for ln in header_lines:
            if ln["score"] < 0.52:
                continue
            txt = ln["text"]
            for kw in _REWARD_HEADER_KEYWORDS:
                if kw in txt:
                    return PopupMatch("reward_header", kw, SAFE_BLANK_CLICK, ln["score"])

        joined_mid = "".join(ln["text"] for ln in mid_lines if ln["score"] >= 0.50)
        if "奇波蛋" in joined_mid or joined_mid.endswith("的蛋"):
            return PopupMatch("reward_header", "奇波蛋获得", SAFE_BLANK_CLICK, 0.85)
        if ("月卡" in joined_mid or "星愿" in joined_mid or "每日补给" in joined_mid or ("剩余" in joined_mid and "天" in joined_mid)):
            return PopupMatch("monthly_card", "月卡弹窗", SAFE_BLANK_CLICK, 0.8)
        return None

    # 3. Opaque (non-blurred) full-screen monthly-card / daily-reward splash:
    #    only match if a bottom confirm button co-occurs with unmistakable monthly-card/reward text.
    bottom_confirm: tuple[str, dict] | None = None
    for ln in bottom_lines:
        kw = _match_confirm_line(ln)
        if kw is not None:
            bottom_confirm = (kw, ln)
            break
    if bottom_confirm is not None:
        header_lines = _ocr_roi_lines(image_bgr, (0.28, 0.18, 0.72, 0.44), ocr=ocr)
        mid_lines = _ocr_roi_lines(image_bgr, (0.24, 0.44, 0.76, 0.74), ocr=ocr)
        joined = "".join(ln["text"] for ln in (header_lines + mid_lines) if ln["score"] >= 0.50)
        if any(anchor in joined for anchor in _OPAQUE_MODAL_ANCHOR_KEYWORDS) or ("剩余" in joined and "天" in joined):
            kw, ln = bottom_confirm
            return PopupMatch("modal_confirm", kw, (ln["cx"], ln["cy"]), ln["score"])
    return None


def _popup_display_name(hit: PopupMatch) -> str:
    label = str(hit.label or "")
    if any(kw in label for kw in ("月卡", "星愿", "每日签到", "每日补给")):
        return "月卡/签到弹窗"
    if hit.kind in ("reward_header", "blank_dismiss") or any(kw in label for kw in ("获得", "领取成功")):
        return "获得物品/领蛋画面"
    return "全屏弹窗"


def dismiss_daily_popups(
    *,
    grab_frame: Callable[[], np.ndarray | None],
    click_norm: Callable[[float, float], Any],
    release_fn: Callable[[], Any] | None = None,
    touch_fn: Callable[[], Any] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    stop_check: Callable[[], bool] | None = None,
    report: Callable[[str, dict], None] | None = None,
    ocr: Any = None,
    max_clicks: int = 10,
    max_sec: float = 18.0,
    settle_sec: float = 0.70,
    blur_wait_sec: float = 3.0,
) -> DismissResult:
    """Repeatedly click away chained monthly-card / reward popups until the live game screen returns."""
    t0 = clock()
    clicks = 0
    labels: list[str] = []
    released = False
    grace_checks = 0
    blur_wait_started: float | None = None
    last_hit_key: tuple[str, str] | None = None
    same_hit_streak = 0

    while clicks < max_clicks and (clock() - t0) < max_sec:
        if touch_fn is not None:
            try:
                touch_fn()
            except Exception:
                pass
        if stop_check is not None and stop_check():
            break
        img = grab_frame()
        if img is None:
            break
        hit = detect_daily_reward_popup(img, ocr=ocr)
        if hit is None:
            if clicks > 0:
                now = clock()
                # After clicking a monthly-card 「确定」 button, the follow-up 「获得 / 点击下方空白处关闭」
                # screen can take 0.6-2.5s to fade in while the backdrop stays blurred. Keep polling across it!
                if _is_blurred_modal_backdrop(img):
                    if blur_wait_started is None:
                        blur_wait_started = now
                    if (now - blur_wait_started) < blur_wait_sec and (now - t0) + 0.35 < max_sec:
                        sleep(0.35)
                        continue
                else:
                    blur_wait_started = None
                    if grace_checks < 2:
                        wait_s = 0.50 if grace_checks == 0 else 0.60
                        if (now - t0) + wait_s < max_sec:
                            grace_checks += 1
                            sleep(wait_s)
                            continue
            break
        grace_checks = 0
        blur_wait_started = None
        if not released and release_fn is not None:
            released = True
            try:
                release_fn()
            except Exception:
                pass
        hit_key = (hit.kind, hit.label)
        if hit_key == last_hit_key:
            same_hit_streak += 1
        else:
            last_hit_key = hit_key
            same_hit_streak = 0
        if hit.kind in ("blank_dismiss", "reward_header", "monthly_card"):
            click_xy = _BLANK_CLICK_CYCLE[same_hit_streak % len(_BLANK_CLICK_CYCLE)]
        else:
            click_xy = hit.click_norm if same_hit_streak < 2 else (
                SAFE_BLANK_CLICK if same_hit_streak % 2 == 0 else hit.click_norm
            )
        clicks += 1
        labels.append(hit.label)
        popup_name = _popup_display_name(hit)
        last_popup_name = popup_name
        if report is not None:
            try:
                report(
                    f"检测到{popup_name}（{hit.label}），自动点击关闭（第 {clicks} 次）",
                    {
                        "popupDismissed": True,
                        "label": hit.label,
                        "kind": hit.kind,
                        "popupType": popup_name,
                        "clicks": clicks,
                    },
                )
            except Exception:
                pass
        try:
            click_norm(click_xy[0], click_xy[1])
        except Exception:
            break
        sleep(settle_sec)

    elapsed = max(0.0, clock() - t0)
    if clicks > 0 and report is not None:
        try:
            close_name = locals().get("last_popup_name", "全屏弹窗")
            report(
                f"已自动关闭{close_name}（共点 {clicks} 次，耗时 {elapsed:.1f}s），继续原任务",
                {"popupCleared": True, "popupType": close_name, "clicks": clicks, "elapsedSec": round(elapsed, 2)},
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
    touch_fn: Callable[[], Any] | None = None,
    ocr: Any = None,
    initial_image: np.ndarray | None = None,
) -> DismissResult:
    """Adapter for CaptureFrameBus / CaptureHub + InputBackend tasks (Boss, Shiny, Route, Teleport)."""
    if backend is None:
        return DismissResult(dismissed=False)
    click_fn = getattr(backend, "click_normalized", None) or getattr(backend, "click_norm", None)
    if not callable(click_fn):
        return DismissResult(dismissed=False)
    first_holder = [initial_image]
    last_seq_holder = [int(getattr(bus, "last_seq", 0) or 0) if bus is not None else 0]

    def _grab() -> np.ndarray | None:
        if first_holder[0] is not None:
            img = first_holder[0]
            first_holder[0] = None
            return img
        if bus is None:
            return None
        try:
            f = None
            if hasattr(bus, "wait_next"):
                f = bus.wait_next(last_seq_holder[0], 0.20)
            if f is None and hasattr(bus, "latest"):
                f = bus.latest()
            if f is not None:
                seq = getattr(f, "seq", None)
                if isinstance(seq, int):
                    last_seq_holder[0] = max(last_seq_holder[0], seq)
                return getattr(f, "image", None)
            return None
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

    def _touch() -> None:
        if touch_fn is not None:
            try:
                touch_fn()
            except Exception:
                pass
        kg = getattr(backend, "keyguard", None)
        if kg is not None and hasattr(kg, "touch"):
            try:
                kg.touch()
            except Exception:
                pass

    return dismiss_daily_popups(
        grab_frame=_grab,
        click_norm=lambda nx, ny: click_fn(nx, ny),
        release_fn=_release,
        touch_fn=_touch,
        clock=clock,
        sleep=sleep,
        stop_check=stop_check,
        report=report,
        ocr=ocr,
    )
