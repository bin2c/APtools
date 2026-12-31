"""Opt-in screen motion diagnostics. Never emits game inputs or world coordinates."""
from collections import Counter, deque
import json
from pathlib import Path
from threading import Condition, Thread
from time import perf_counter

import cv2
import numpy as np


class MotionProbe:
    def __init__(self):
        self.previous = None
        self.counts = Counter()
        self.costs = deque(maxlen=600)
        self.last = {}

    def observe(self, image, ts, source):
        start = perf_counter()
        # Exclude HUD margins and cap optical flow work on high resolution frames.
        h, w = image.shape[:2]
        crop = image[h//5:h*4//5, w//5:w*4//5, :3]
        scale = min(1., 384 / crop.shape[1])
        small = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        key = (source, h, w)
        old = self.previous
        self.previous = (key, ts, gray)
        if old is None or old[0] != key or not 0 < ts-old[1] <= .35:
            result = dict(state="reset")
        else:
            result = self._compare(old[2], gray, crop.shape)
        self.costs.append((perf_counter()-start)*1000)
        self.counts[result["state"]] += 1
        self.last = result
        return result

    @staticmethod
    def _compare(a, b, shape):
        p = cv2.goodFeaturesToTrack(a, 120, .015, 7)
        if p is None or len(p) < 12:
            return dict(state="sparse")
        q, ok, err = cv2.calcOpticalFlowPyrLK(a, b, p, None, maxLevel=2)
        back, valid, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, maxLevel=2)
        good = (ok & valid).ravel().astype(bool) & (err.ravel() < 22)
        good &= np.linalg.norm((back-p).reshape(-1, 2), axis=1) < 1.25
        delta = (q-p).reshape(-1, 2)[good]
        if len(delta) < 12:
            return dict(state="lost")
        move = np.median(delta, axis=0)
        support = int((np.linalg.norm(delta-move, axis=1) < 2).sum())
        ratio = support/len(p)
        if support < 12 or ratio < .55 or np.linalg.norm(move) > min(a.shape)*.2:
            return dict(state="uncertain")
        return dict(state="tracked", dxPx=round(float(move[0])*shape[1]/a.shape[1], 2),
                    dyPx=round(float(move[1])*shape[0]/a.shape[0], 2), support=round(ratio, 3))

    def report(self):
        return dict(counts=dict(self.counts), last=self.last,
                    processingP95Ms=round(float(np.percentile(self.costs, 95)), 3) if self.costs else None)



def regional_tracks(a, b):
    h, w = a.shape
    points = []
    for row in range(3):
        for col in range(4):
            # Avoid the character in the lower central area.
            if row and col in (1, 2):
                continue
            x, y = col*w//4, row*h//3
            tile = a[y:(row+1)*h//3, x:(col+1)*w//4]
            pts = cv2.goodFeaturesToTrack(tile, 18, .018, 6)
            if pts is not None:
                points.append(pts + np.float32([x, y]))
    if not points or sum(map(len, points)) < 18:
        return None
    p = np.concatenate(points).reshape(-1, 2)
    q, ok, err = cv2.calcOpticalFlowPyrLK(a, b, p, None, winSize=(25,25), maxLevel=3)
    back, rev, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, winSize=(25,25), maxLevel=3)
    valid = (ok & rev).ravel().astype(bool) & (err.ravel() < 26)
    valid &= np.linalg.norm(back-p, axis=1) < 1.5
    valid &= ((q >= 0) & (q < [w,h])).all(axis=1)
    src, dst = p[valid], q[valid]
    return src, dst, len(p)


class RegionalProbe(MotionProbe):
    """Retain baseline translations. Recover rejected pairs using distributed background tracks."""

    @staticmethod
    def _compare(a, b, shape):
        old = MotionProbe._compare(a, b, shape)
        if old["state"] == "tracked":
            return dict(old, method="median")
        h, w = a.shape
        tracks = regional_tracks(a, b)
        if tracks is None:
            return dict(old, reason="texture")
        src, dst, total = tracks
        diag = dict(old, candidates=total, reliable=len(src))
        if len(src) < 18:
            return dict(diag, reason="flow")
        mat, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC,
                                               ransacReprojThreshold=2.2, maxIters=500)
        if mat is None or not np.isfinite(mat).all():
            return dict(diag, reason="fit")
        inliers = src[mask.ravel() != 0]
        count = len(inliers)
        diag.update(inliers=count)
        if count < max(18, .32*total, .65*len(src)):
            return dict(diag, reason="consensus")
        span = np.ptp(inliers, axis=0)
        if span[0] < w*.45 or span[1] < h*.25:
            return dict(diag, reason="coverage")
        scale = float(np.linalg.norm(mat[:,0]))
        angle = float(np.degrees(np.arctan2(mat[1,0],mat[0,0])))
        center = np.array([w/2,h/2])
        move = mat[:,:2] @ center + mat[:,2] - center
        if not .87 <= scale <= 1.15 or abs(angle)>15 or np.linalg.norm(move) > .2*min(w,h):
            return dict(diag, reason="jump")
        return dict(diag, state="tracked", method="regional", scale=round(scale,4),
                    rotationDeg=round(angle,3), support=round(count/total,3),
                    dxPx=round(float(move[0])*shape[1]/w,2),
                    dyPx=round(float(move[1])*shape[0]/h,2))


class ShadowWorker:
    def __init__(self, probe=None):
        self.cv = Condition()
        self.pending = None
        self.closed = False
        self.skipped = 0
        self.errors = 0
        import os
        self.probe = probe or (RegionalProbe() if os.getenv("APTOOLS_VISION_REGIONAL") == "1" else MotionProbe())
        self.thread = Thread(target=self._run, name="vision-v2-shadow", daemon=True)
        self.thread.start()

    def submit(self, frame):
        with self.cv:
            if not self.closed:
                self.skipped += int(self.pending is not None)
                self.pending = frame
                self.cv.notify()

    def _run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.closed or self.pending is not None)
                if self.pending is None:
                    return
                frame, self.pending = self.pending, None
            try:
                self.probe.observe(frame.image, frame.ts, frame.source)
            except Exception:
                self.errors += 1
                self.probe.previous = None

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify()
        self.thread.join(timeout=1)
        if self.thread.is_alive():
            return {"timeout": True}
        return dict(self.probe.report(), skipped=self.skipped, errors=self.errors)


def replay(folder):
    probe = MotionProbe()
    for item in json.loads((folder/"manifest.json").read_text(encoding="utf-8-sig"))["frames"]:
        image = cv2.imdecode(np.fromfile(folder/item["file"], np.uint8), cv2.IMREAD_COLOR)
        probe.observe(image, item["ts"], "replay")
    return probe.report()


if __name__ == "__main__":
    import sys
    for name in sys.argv[1:]:
        print(json.dumps(dict(folder=name, **replay(Path(name)))))
