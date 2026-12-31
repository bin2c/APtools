"""Bounded vertical correction experiment for a stationary flying mount.

Only relative image alignment is estimated. No altitude or ground clearance
is inferred. The caller owns focus checks, capture and key release.
"""
from dataclasses import dataclass
import math
import numpy as np


@dataclass(frozen=True)
class Correction:
    status: str
    direction: str = ""
    seconds: float = 0.
    detail: str = ""
    common: int = 0


def correction(before, after, direction, pulse):
    if direction not in ("up","down") or not .06 <= pulse <= .30:
        return Correction("stop",detail="invalid_probe")
    if (before.status!="matched" or after.status!="matched" or
            not before.reference_id or before.reference_id != after.reference_id):
        return Correction("stop",detail="missing_reference")
    first, last = dict(before.landmarks),dict(after.landmarks)
    ids = sorted(first.keys() & last.keys())
    n = len(ids)
    if n < 18:
        return Correction("stop",detail="few_landmarks",common=n)
    goal = np.asarray(ids,dtype=float)
    a = np.asarray([first[k] for k in ids])
    b = np.asarray([last[k] for k in ids])
    if not np.isfinite([goal,a,b]).all() or np.any(np.ptp(goal,axis=0)<[140,50]):
        return Correction("stop",detail="poor_coverage",common=n)
    if any(m.rotation_deg is None or not math.isfinite(m.rotation_deg) or
           abs(m.rotation_deg)>2.5 for m in (before,after)):
        return Correction("stop",detail="unstable_camera",common=n)
    drift = b-a
    remaining = goal-b
    if np.percentile(abs(drift[:,0]),75)>3 or np.percentile(abs(remaining[:,0]),75)>5:
        return Correction("stop",detail="horizontal_motion",common=n)
    error = np.percentile(abs(remaining[:,1]),75)
    if error <= 2:
        if np.percentile(abs((goal-a)[:,1]),75) <= 2:
            return Correction("stop",detail="no_measurable_response",common=n)
        return Correction("aligned",detail="small_residual",common=n)
    step = drift[:,1]
    typical = np.median(step)
    useful = (np.abs(step)>=1.5) & (step*typical>0)
    if useful.sum()<max(14,.65*n):
        return Correction("stop",detail="inconsistent_probe",common=n)
    ratios = remaining[useful,1]/step[useful]
    fraction = float(np.median(ratios))
    if (not math.isfinite(fraction) or abs(fraction)>4 or
            np.mean(np.sign(ratios)==np.sign(fraction))<.8 or
            np.median(abs(ratios-fraction))>max(.3,abs(fraction)*.35)):
        return Correction("stop",detail="unstable_ratio",common=n)
    seconds = min(.18, abs(fraction)*pulse*.90)
    if seconds < .06:
        return Correction("stop",detail="below_resolution",common=n)
    target = direction if fraction>0 else ("up" if direction=="down" else "down")
    return Correction("adjust",target,round(seconds,3),"relative_vertical",n)


class HoverTrial:
    """At most two correction pulses; never continue after loss or divergence."""
    def __init__(self, anchor):
        self.anchor = anchor
        self.previous = None
        self.count = 0
        self.stopped = False

    def decide(self, before, after, direction, seconds, *, safe, map_delta):
        if (self.stopped or not safe or not 0<=map_delta<=2 or
                not self.anchor or self.anchor!=after.reference_id):
            self.stopped=True
            return Correction("stop",detail="guard")
        decision=correction(before,after,direction,seconds)
        if decision.status!="adjust":
            self.stopped=True
            return decision
        error=abs(after.shift_y) if after.shift_y is not None else math.inf
        if (not math.isfinite(error) or self.count>=2 or
                (self.previous is not None and error>=self.previous*.9)):
            self.stopped=True
            return Correction("stop",detail="limit_or_divergence")
        self.count+=1
        self.previous=error
        return decision
