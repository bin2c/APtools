"""Pure visual locator for the big-map right detail-panel transport button.

Read-only OpenCV helper: no input backend, capture hub or window-message imports.
All regions and thresholds are read from ``config/tasks.json`` under
``boss.teleport``; the defaults mirror that calibrated configuration.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np

from .combat_hud import crop_norm

DEFAULT_ROI = [0.752, 0.892, 0.986, 0.952]
DEFAULT_PANEL_ROI = [0.76, 0.83, 0.985, 0.89]
DEFAULT_POS = [0.869, 0.923]


def detect_transport_button(frame: np.ndarray | None, cfg: dict | None = None) -> dict[str, Any]:
    """Locate the dark pill-shaped transport button with blue emblem + white label."""
    cfg = cfg or {}
    th = cfg.get("transport_button_thresholds", {}) or {}
    roi = cfg.get("transport_button_roi", DEFAULT_ROI)
    panel_roi = cfg.get("transport_panel_roi", DEFAULT_PANEL_ROI)
    default_pos = list(cfg.get("default_transport_pos", DEFAULT_POS))
    result: dict[str, Any] = {
        "found": False, "roi": list(roi), "panel_roi": list(panel_roi), "bbox": None,
        "bbox_center": None, "center": None, "default_pos": default_pos, "metrics": {},
    }
    if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
        return result
    crop = crop_norm(frame, roi)
    panel = crop_norm(frame, panel_roi)
    if crop.size == 0 or panel.size == 0:
        return result
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    dark_max = int(th.get("dark_max", 95))
    dark_ratio = float((gray < dark_max).mean())
    white_s_max, white_v_min = float(th.get("white_s_max", 65)), float(th.get("white_v_min", 185))
    white_ratio = float(((hsv[:, :, 1] <= white_s_max) & (hsv[:, :, 2] >= white_v_min)).mean())
    blue_hue_low, blue_hue_high = int(th.get("blue_hue_low", 85)), int(th.get("blue_hue_high", 120))
    blue_mask = ((hsv[:, :, 0] >= blue_hue_low) & (hsv[:, :, 0] <= blue_hue_high)
                 & (hsv[:, :, 1] >= int(th.get("blue_sat_min", 55)))
                 & (hsv[:, :, 2] >= int(th.get("blue_val_min", 60))))
    blue_ratio = float(blue_mask.mean())
    panel_hsv = cv2.cvtColor(panel, cv2.COLOR_BGR2HSV)
    panel_white = float(((panel_hsv[:, :, 1] <= float(th.get("panel_white_s_max", 70)))
                         & (panel_hsv[:, :, 2] >= float(th.get("panel_white_v_min", 160)))).mean())
    found = (float(th.get("panel_white_min", 0.5)) <= panel_white
             and float(th.get("dark_min", 0.3)) <= dark_ratio <= float(th.get("dark_max_ratio", 0.82))
             and white_ratio >= float(th.get("white_min", 0.08))
             and blue_ratio >= float(th.get("blue_min", 0.02)))
    result["found"] = bool(found)
    result["metrics"] = {
        "dark_ratio": round(dark_ratio, 4), "white_ratio": round(white_ratio, 4),
        "blue_ratio": round(blue_ratio, 4), "panel_white_ratio": round(panel_white, 4),
    }
    if not found:
        return result
    h, w = frame.shape[:2]
    mask = gray < dark_max
    rows, cols = mask.mean(axis=1), mask.mean(axis=0)
    ys = np.where(rows >= float(th.get("bbox_row_min", 0.25)))[0]
    xs = np.where(cols >= float(th.get("bbox_col_min", 0.25)))[0]
    x0 = max(0, min(w - 1, int(round(roi[0] * w))))
    y0 = max(0, min(h - 1, int(round(roi[1] * h))))
    if len(xs) >= 2 and len(ys) >= 2:
        bbox = [round((x0 + int(xs[0])) / w, 4), round((y0 + int(ys[0])) / h, 4),
                round((x0 + int(xs[-1])) / w, 4), round((y0 + int(ys[-1])) / h, 4)]
        bbox_center = [round((bbox[0] + bbox[2]) / 2, 4), round((bbox[1] + bbox[3]) / 2, 4)]
        result["bbox"] = bbox
        result["bbox_center"] = bbox_center
    center = list(default_pos)
    bbox = result["bbox"]
    if bbox and not (bbox[0] <= center[0] <= bbox[2] and bbox[1] <= center[1] <= bbox[3]):
        center = list(result["bbox_center"])
    result["center"] = center
    return result
