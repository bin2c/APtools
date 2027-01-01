"""Scan the current game frame for the egg icon at resolution-relative scales."""
from pathlib import Path

import cv2
import numpy as np


class EggMarker:
    def __init__(self):
        path = Path(__file__).resolve().parents[2] / "markers" / "egg-marker.png"
        icon = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        self.icon = icon
        self.cache = {}
        self.templates = [self._template(h) for h in (27, 32, 38)]
        self.reset()

    def reset(self):
        self.next_scan = 0.0
        self.previous = None
        self.minimap_hits = ()
        self.last_reported_at = float("-inf")
        self.last_reported_count = 0

    def _template(self, height):
        if height not in self.cache:
            width = round(height * self.icon.shape[1] / self.icon.shape[0])
            scaled = cv2.resize(self.icon, (width, height), interpolation=cv2.INTER_AREA)
            self.cache[height] = (scaled[:, :, :3], scaled[:, :, 3])
        return self.cache[height]

    def scan(self, image, now):
        return max(self.scan_all(image, now), default=None)

    def scan_all(self, image, now):
        if now < self.next_scan:
            return []
        self.next_scan = now + 0.20
        h, w = image.shape[:2]
        frame = cv2.resize(image[:, :, :3], (round(w * 720 / h), 720), interpolation=cv2.INTER_AREA)
        # Estimate the icon size from the pale shell, independent of HUD scaling.
        pale = cv2.inRange(frame, (158, 171, 185), (255, 255, 255))
        contours = cv2.findContours(pale, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
        candidates = []
        for contour in contours:
            x, y, width, height = cv2.boundingRect(contour)
            if not (12 <= height <= 64 and .63 * height <= width <= 1.05 * height):
                continue
            if cv2.contourArea(contour) < .45 * width * height:
                continue
            candidates.append((x, y, width, height))
        # A wing or bright ground can connect to the shell. Locate the gold core too.
        gold_mask = cv2.inRange(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV), (12, 55, 150), (26, 175, 255))
        for contour in cv2.findContours(gold_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, w, h = cv2.boundingRect(contour)
            if not (7 <= h <= 38 and .48*h <= w <= 1.05*h and cv2.contourArea(contour) > .35*w*h):
                continue
            height = round(h * 1.73)
            width = round(height * .84)
            left, top = x + (w-width)//2, y - round(.24*height)
            if left < 0 or top < 0 or top+height > 720 or left+width > frame.shape[1]:
                continue
            if np.mean(pale[top:top+height, left:left+width]) > 85:
                candidates.append((left, top, width, height))
        hits = []
        for x, y, width, height in candidates:
            best = 0.0
            left, top = max(0, x - 4), max(0, y - 4)
            roi = frame[top:y + height + 4, left:x + width + 4]
            center = frame[y + height//3:y + 5*height//6, x + width//4:x + 3*width//4]
            gold = center[:, :, 2].astype(np.int16) - center[:, :, 0]
            if np.mean(gold > 35) < .22:
                continue
            for size in (height, height + 1, height - 1, height + 2):
                icon, mask = self._template(size)
                if roi.shape[0] < size or roi.shape[1] < icon.shape[1]:
                    continue
                scores = cv2.matchTemplate(roi, icon, cv2.TM_CCOEFF_NORMED, mask=mask)
                score = float(np.max(scores, where=np.isfinite(scores), initial=0))
                if best < score <= 1.001:
                    best = score
            if best >= .86 or (height <= 17 and best >= .84):
                hits.append((best, x+width/2, y+height/2, height))
        unique = []
        for hit in sorted(hits, reverse=True):
            if hit[0] < .84 and not any(p[0] >= .88 and np.hypot(hit[1]-p[1], hit[2]-p[2]) < 3*hit[3] for p in unique):
                continue
            if all(np.hypot(hit[1]-p[1], hit[2]-p[2]) > .45*max(hit[3],p[3]) for p in unique):
                unique.append(hit)
        # The minimap may mirror the world HUD; use the larger set, never their sum.
        mini = [p for p in unique if p[1] < 165 and p[2] < 165 and p[3] <= 22]
        world = [p for p in unique if p not in mini]
        current = mini if len(mini) >= len(world) else world
        previous = self.previous
        self.previous = (now, current)
        confirmed = []
        unused = previous[1].copy() if previous and now - previous[0] < 1.6 else []
        for hit in current:
            matched = False
            if unused:
                distance, index = min(
                    (np.hypot(hit[1] - p[1], hit[2] - p[2]), i) for i, p in enumerate(unused)
                )
                if distance < 160:
                    unused.pop(index)
                    matched = True
            if hit[0] >= .975 or matched:
                confirmed.append(hit)
        if not confirmed:
            return []
        result = confirmed[:9]
        # A second egg can enter view while the first one is still on screen.
        if now - self.last_reported_at < 4.0 and len(result) <= self.last_reported_count:
            return []
        self.last_reported_at = now
        self.last_reported_count = len(result)
        self.minimap_hits = tuple((hit[1],hit[2]) if current is mini else None for hit in result)
        return [hit[0] for hit in result]
