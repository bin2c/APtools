"""Capture one selected homestead Kibo when its in-game capture prompt is visible."""

from __future__ import annotations

import re
import time
from typing import Any, Callable

_TARGET_AREA = (0.30, 0.015, 0.70, 0.40)
_PROMPT_AREA = (0.58, 0.23, 1.0, 0.98)
_RESULT_AREA = (0.12, 0.10, 0.97, 0.86)


def _read(ocr: Any, frame: Any, area: tuple[float, float, float, float]) -> list[str]:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = area
    crop = frame[round(y1 * h):round(y2 * h), round(x1 * w):round(x2 * w)]
    result = ocr.recognize(crop, scale=1.0 if w >= 1920 else 1.4)
    return [re.sub(r"\s+", "", str(row.get("text", ""))) for row in result.get("lines", [])]


def capture_prompt_matches(target: str, names: list[str], prompts: list[str]) -> bool:
    if not any(re.sub(r"[^\u3400-\u9fff]", "", line) == target for line in names):
        return False
    text = "".join(prompts).upper()
    return ("星结奇波" in text or "奇波星结" in text) and "G" in text


def capture_outcome(lines: list[str]) -> str | None:
    if any("星结失败" in line or "星结卡不足" in line for line in lines):
        return "failed"
    if any(re.fullmatch(r"[【〔\[（(]?星结成功[】〕\]）)！!。]?", line) for line in lines):
        return "success"
    return None


def capture_one(*, target: str, cap: Any, ocr: Any, backend: Any, stop_event: Any,
                report: Callable[..., None], clock: Callable[[], float] = time.monotonic) -> None:
    report("PREFLIGHT", 0, f"正在核对目标 {target} 与星结提示")
    confirmed = 0
    deadline = clock() + 8.0
    after = clock()
    while clock() < deadline and not stop_event.is_set():
        frame = cap.wait_frame(timeout=0.8, after=after, stop=stop_event)
        after = clock()
        if frame is None:
            confirmed = 0
            continue
        names = _read(ocr, frame, _TARGET_AREA)
        prompts = _read(ocr, frame, _PROMPT_AREA)
        confirmed = confirmed + 1 if capture_prompt_matches(target, names, prompts) else 0
        if confirmed >= 2:
            if capture_outcome(_read(ocr, frame, _RESULT_AREA)) is None:
                break
            confirmed = 0
    if stop_event.is_set():
        report("SUSPENDED_CHECKPOINT", 0, "已暂停星结")
        return
    if confirmed < 2:
        report("SUSPENDED_CHECKPOINT", 0, f"未同时识别到 {target} 和 G 星结提示，请靠近并锁定目标")
        return

    report("RUNNING", 1, f"已核对 {target}，尝试星结一次")
    backend.tap_key("G", hold=0.08)
    after = clock()
    deadline = after + 18.0
    while clock() < deadline and not stop_event.is_set():
        frame = cap.wait_frame(timeout=0.8, after=after, stop=stop_event)
        after = clock()
        if frame is None:
            continue
        outcome = capture_outcome(_read(ocr, frame, _RESULT_AREA))
        if outcome == "success":
            report("DONE", 3, f"{target} 星结成功")
            return
        if outcome == "failed":
            report("SUSPENDED_CHECKPOINT", 2, f"{target} 星结失败或星结卡不足")
            return
    report("SUSPENDED_CHECKPOINT", 2, f"未读到 {target} 的星结结果，请查看游戏画面")
