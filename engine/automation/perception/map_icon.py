"""Local verification of a projected target. Work only in a small screen-space neighborhood."""
from __future__ import annotations

from itertools import product
import math

import cv2
import numpy as np


_Y, _X = np.ogrid[-30:31, -30:31]
_DIST = np.hypot(_X, _Y)
_CORE = _DIST <= 15
_RIM = (_DIST >= 20) & (_DIST <= 30)
_INTERIOR = _DIST <= 19


def marker_editor(image) -> bool:
    """Right-side marker form: six tool tiles, name input and two action buttons."""
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] < 3 or image.size == 0:
        return False
    h, w = image.shape[:2]
    if min(h,w) < 100:
        return False
    panel = cv2.resize(image[:, round(w*.75):, :3], (240, 540), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(panel, cv2.COLOR_BGR2GRAY)
    if np.mean(gray[212:430, 20:210] > 205) < .78:
        return False
    buttons = gray[494:510]
    if (np.mean(buttons[:, 23:86] < 135) < .55 or np.mean(buttons[:, 133:211] < 135) < .55
            or np.mean(buttons[:, 114:119] > 185) < .6):
        return False
    tiles = [(39,109), (90,109), (142,109), (194,109), (39,158), (90,158)]
    return sum(float(np.mean(gray[y-17:y+17, x-17:x+17] < 217)) > .35 for x,y in tiles) >= 5


def popup_row_changed(before, after, nx, ny):
    """Reject map labels that were already printed at this position before selection."""
    if (not isinstance(before, np.ndarray) or not isinstance(after, np.ndarray)
            or before.shape != after.shape or not (.05 < nx < .95 and .08 < ny < .92)):
        return False
    h, w = before.shape[:2]
    x, y = round(w * nx), round(h * ny)
    dx, dy = max(1, round(h * .065)), max(1, round(h * .017))
    area = np.s_[y-dy:y+dy, x-dx:x+dx, :3]
    diff = cv2.absdiff(before[area], after[area])
    # The popup must replace the surrounding map, not just the label strokes.
    return bool(np.mean(diff.max(axis=2) > 32) >= .50)


def _ring_centers(mask, gray, radius, target, limit, boss):
    """Compare a colored annulus with its immediate surroundings, not a single color pixel."""
    pad = int(radius*1.37)
    yy, xx = np.ogrid[-pad:pad+1, -pad:pad+1]
    dist = np.hypot(xx, yy) / radius
    ring = ((dist >= .8) & (dist <= 1.12)).astype(np.float32)
    outside = (dist > 1.18).astype(np.float32)
    kernel = ring / ring.sum() - .86 * outside / outside.sum()
    scores = cv2.matchTemplate(mask, kernel, cv2.TM_CCORR)
    peaks = (scores >= (.22 if boss else .12)) & (scores == cv2.dilate(scores, np.ones((7,7), np.uint8)))
    ys, xs = np.where(peaks)
    for j in np.argsort(-scores[ys, xs])[:12]:
        x, y = int(xs[j]) + pad, int(ys[j]) + pad
        delta = math.hypot(x - target[0], y - target[1])
        if delta > limit:
            continue
        box = gray[y-pad:y+pad+1, x-pad:x+pad+1]
        core = box[dist <= .82]
        if core.std() < 24 or np.mean(core < 115) < .09:
            continue
        # Discard isolated straight strokes such as region outlines and text.
        angles = np.arange(16) * (math.pi / 8)
        r = np.arange(round(radius*.77), round(radius*1.14)+1)[:,None]
        around = mask[np.rint(y + np.sin(angles)*r).astype(int), np.rint(x + np.cos(angles)*r).astype(int)]
        if np.count_nonzero(around.max(axis=0)) < (10 if boss else 7):
            continue
        yield float(scores[ys[j], xs[j]]) - .12 * delta/limit, x, y


def locate_icon(image, nx, ny, *, boss):
    """Return a corrected normalized click inside the unique icon or None."""
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] < 3 or not image.size:
        return None
    h, w = image.shape[:2]
    scale = h / 1080.
    if not (0.035 < nx < .95 and .04 <= ny <= .91) or h < 300:
        return None
    # Beacons are always projected via BigMapViewport.is_clickable. Ignore the outer
    # HUD even if a region label or filter contains a matching blue-and-white circle.
    if not boss and not (.12 <= nx <= .72 and .12 <= ny <= .84):
        return None
    size = round(112*scale)
    left, top = round(nx*w)-size, round(ny*h)-size
    roi = image[max(0,top):top+2*size, max(0,left):left+2*size, :3]
    if roi.size == 0:
        return None
    # Normalize just the search area, not a full 4K screenshot.
    roi = cv2.resize(roi, None, fx=1/scale, fy=1/scale, interpolation=cv2.INTER_LINEAR)
    target = ((nx*w-max(0,left))/scale, (ny*h-max(0,top))/scale)
    hue, sat, val = cv2.split(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV))
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    if boss:
        color = ((hue <= 34) | (hue >= 156)) & (sat >= 65) & (val >= 138)
        radii, limit = (23, 27, 31, 35, 40), 54
    else:
        color = (sat < 75) & (val > 180)
        radii, limit = (20, 24, 27, 30), 42
    masks = [color.astype(np.float32)]
    if boss:
        # Isolate the red ring against orange terrain. Keep the wider mask for gold icons.
        red = color & ((hue <= 10) | (hue >= 156))
        if red.sum() >= 80:
            masks.append(red.astype(np.float32))
    points = []
    for mask, radius in product(masks, radii):
        for score, x, y in _ring_centers(mask, gray, radius, target, limit, boss):
            if boss:
                # The pale question mark for an unknown encounter also has a gold outline.
                portrait = gray[y-16:y+16, x-16:x+16]
                if np.mean(portrait < 95) < .025:
                    continue
            else:
                # Beacon blue is concentrated in the center. Water and labels are not.
                patch = np.s_[y-30:y+31, x-30:x+31]
                cyan = ((hue[patch] >= 82) & (hue[patch] <= 123)
                        & (sat[patch] > 70) & (val[patch] > 135))
                if cyan.shape != _CORE.shape:
                    continue
                if (cyan[_CORE].mean() < .17 or cyan[_RIM].mean() > .135
                        or cyan[_CORE].mean() - cyan[_RIM].mean() < .14
                        or color[patch][_INTERIOR].mean() < .11):
                    continue
            points.append((score, x, y))
    if not points:
        return None
    best, x, y = max(points)
    if best < (.35 if boss else .09):
        return None
    if any(math.hypot(px-x, py-y) > 30 and score >= best-.055 for score, px, py in points):
        return None
    cx, cy = (max(left, 0) + x*scale)/w, (max(top, 0) + y*scale)/h
    if not (.10 <= cx <= .90 and .05 <= cy <= .875):
        return None
    if (cx < .18 and cy < .20) or (.397 < cx < .60 and cy < .105):
        return None
    return cx, cy
