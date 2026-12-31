"""Camera-only hypothesis and residual motion, for diagnostics, never navigation."""
import math
from collections import deque
import numpy as np
import cv2

from .vision_shadow import MotionProbe, regional_tracks


def estimate_motion(src, dst, size, hfov):
    """Fit a 3D rotation to unit viewing rays. Residuals are not metric depth."""
    w, h = size
    center = np.array([w/2, h/2])
    # MotionProbe retains the central 60% of the original image.
    focal = w / (1.2 * math.tan(math.radians(hfov)/2))
    def rays(points):
        v = np.column_stack((points-center, np.full(len(points), focal)))
        return v / np.linalg.norm(v, axis=1, keepdims=True)
    if len(src) < 18:
        return dict(state="lost", reason="flow")
    a, b = rays(src), rays(dst)
    def fit(mask):
        u, _, vt = np.linalg.svd(a[mask].T @ b[mask])
        if np.linalg.det(u @ vt) < 0:
            u[:, -1] *= -1
        return u @ vt
    def errors(rot):
        mapped = a @ rot
        return dst - (center + focal*mapped[:,:2]/np.maximum(mapped[:,2:], .01))
    # Deterministic robust trimming. Prefer distributed background support.
    keep = np.ones(len(src), bool)
    for _ in range(4):
        rotation = fit(keep)
        residual = errors(rotation)
        error = np.linalg.norm(residual, axis=1)
        threshold = max(1.25, float(np.quantile(error,.65)))
        keep = error <= threshold
    good = error <= 2.0
    count = int(good.sum())
    details = dict(points=len(src), support=round(count/len(src),3))
    if count < max(14, .42*len(src)):
        return dict(state="uncertain", reason="consensus", **details)
    span = np.ptp(src[good],axis=0)
    if span[0] < .45*w or span[1] < .2*h:
        return dict(state="uncertain", reason="coverage", **details)
    # Components are apparent scene rotation in the camera coordinate system.
    angles = np.degrees(cv2.Rodrigues(rotation.T)[0].ravel())
    if np.linalg.norm(angles)>25:
        return dict(state="uncertain", reason="jump", **details)
    zones = {}
    for label, mask in (("upper",src[:,1]<h/3),("lower",src[:,1]>=2*h/3)):
        if mask.sum() >= 6:
            zones[label] = dict(medianPx=round(float(np.median(error[mask])),3),
                                verticalPx=round(float(np.median(residual[mask,1])),3))
    p80 = float(np.percentile(error,80))
    return dict(state="rotation_fit", yawDeg=round(float(angles[1]),3),
                pitchDeg=round(float(angles[0]),3), rollDeg=round(float(angles[2]),3),
                residualP80Px=round(p80,3), zones=zones, **details)


class CameraProbe(MotionProbe):
    def __init__(self, hfov=80):
        super().__init__()
        if not 35 <= hfov <= 130:
            raise ValueError("Invalid horizontal field of view")
        from .map_prediction import MapPredictor
        self.predictor = MapPredictor()
        self.hfov = hfov
        self.fix = None
        self.example = None
        self.history = deque(maxlen=64)

    def _compare(self, a, b, shape):
        tracks = regional_tracks(a,b)
        if tracks is None:
            return dict(state="sparse")
        src, dst, total = tracks
        if len(src) < .3*total:
            return dict(state="lost", reason="flow")
        return estimate_motion(src,dst,(a.shape[1],a.shape[0]),self.hfov)

    def observe(self, image, ts, source):
        epoch, fix = source if isinstance(source, tuple) else (0, source)
        # A missing fix breaks optical correspondence, but not a short map prediction.
        generation = epoch[0] if isinstance(epoch, tuple) else epoch
        if fix is None:
            generation = getattr(self.predictor, "epoch", generation)
        prediction = self.predictor.update(ts, fix, generation)
        old = self.fix
        if (fix is None or fix.ts != ts or not fix.region or
                not all(map(math.isfinite,(fix.x,fix.y,ts,fix.confidence)))):
            self.history.clear()
            self.previous = self.fix = None
            self.counts["unpaired"] += 1
            self.last = dict(state="unpaired", prediction=prediction)
            return self.last
        self.fix = fix
        result = super().observe(image,ts,(epoch,fix.region))
        if result["state"] == "reset":
            self.history.clear()
        self.history.append((fix, result.get("yawDeg"), result.get("pitchDeg")))
        while self.history and ts - self.history[0][0].ts > .55:
            self.history.popleft()
        result["prediction"] = prediction
        result["shortWindow"] = summarize_window(self.history, short=True)
        result.update(summarize_window(self.history))
        if result["state"] != "reset" and old is not None:
            result.update(mapDistance=round(math.hypot(fix.x-old.x,fix.y-old.y),4),
                          dtMs=round(1000*(ts-old.ts),2),
                          mapScore=round(min(old.confidence,fix.confidence),4))
            if result["state"] == "rotation_fit":
                result["evidence"] = (
                    "map_jump" if result["mapDistance"] > 15 else
                    "map_motion" if result["mapDistance"] >= .5 else
                    "rotation_consistent" if result["residualP80Px"] <= 2 and
                    max(abs(result["pitchDeg"]), abs(result["yawDeg"])) >= .3 else
                    "unresolved"
                )
                self.example = result
        return result

    def report(self):
        return dict(super().report(), assumedHFov=self.hfov, lastFit=self.example)


def observed_locator(base, worker):
    """Only pair frames actually processed by the locator. No extra map search."""
    from types import SimpleNamespace
    class ObservedLocator(base):
        epoch = 0
        reset_id = 0

        def locate(self, frame, ts=None):
            fix = super().locate(frame,ts=ts)
            if fix is None or ts is None:
                self.epoch += 1
            if ts is not None:
                try:
                    token = (self.reset_id, self.epoch) if fix is not None and self.epoch else self.epoch
                    worker.submit(SimpleNamespace(image=frame, ts=ts, source=(token,fix)))
                except Exception:
                    pass
            return fix

        def reset(self, *args, **kwargs):
            self.epoch += 1
            self.reset_id += 1
            result = super().reset(*args, **kwargs)
            try:
                worker.submit(SimpleNamespace(image=None, ts=0, source=None))
            except Exception:
                pass
            return result
    return ObservedLocator

def summarize_window(history, short=False):
    """Compare on the same timestamps, in D8 pixels. Never send control input."""
    rows = list(history)
    if len(rows) < 4:
        return {}
    ts = rows[-1][0].ts
    if short:
        candidates = [i for i,row in enumerate(rows) if .23 <= ts-row[0].ts <= .35]
        if not candidates:
            return {}
        rows = rows[candidates[-1]:]
    elapsed = ts-rows[0][0].ts
    if len(rows)<4 or not (.23 if short else .38) <= elapsed <= .55:
        return {}
    a, b = rows[0][0], rows[-1][0]
    distance = math.hypot(b.x-a.x,b.y-a.y)
    valid = [(y,p) for _,y,p in rows[1:] if y is not None]
    if any(math.hypot(v.x-u.x,v.y-u.y)>15 for (u,_,_), (v,_,_) in zip(rows,rows[1:])):
        state = "jump"
    elif len(valid)<.55*(len(rows)-1):
        state = "insufficient"
    else:
        rotation = max(sum(abs(v[i]) for v in valid) for i in (0,1))
        moving = distance >= 1
        turning = rotation >= 4
        state = ("moving_turn" if moving and turning else "moving" if moving else
                 "turn" if turning else "unresolved")
    return dict(netMapDistance=round(distance,4),windowMs=round(elapsed*1000,1),
                windowEvidence=state, speedD8=round(distance/elapsed,3))
