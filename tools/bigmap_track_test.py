"""Offline regression for the M-map 3-DOF tracker and pose stabilizer.

Synthesizes viewport frames from the real offline d8 map (no game required), then
checks that pan+zoom are recovered continuously and that a stationary pose is
frozen while real motion passes through.
"""
import math
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from live_tracker import BigMapAligner, BigMapStabilizer  # noqa: E402

W, H = 1280, 720
FULL = 8192.0
REF_PX = 1024.0
WORLD_PER_D8 = FULL / REF_PX


def load_reference():
    path = ROOT / "engine" / "maps_cache" / "xysg_z7_d8.png"
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise SystemExit(f"missing reference map: {path}")
    return image


def render(ref, cx, cy, span, rng, noise=0.8):
    k = span / W
    sw = W * k / WORLD_PER_D8
    sh = H * k / WORLD_PER_D8
    patch = cv2.getRectSubPix(ref, (max(8, int(round(sw))), max(8, int(round(sh)))),
                              (cx / WORLD_PER_D8, cy / WORLD_PER_D8))
    frame = cv2.resize(patch, (W, H), interpolation=cv2.INTER_LINEAR)
    if noise:
        frame = np.clip(frame.astype(np.float32) + rng.normal(0, noise, frame.shape), 0, 255).astype(np.uint8)
    return frame


def truth_state(cx, cy, span):
    return {
        "open": True,
        "region": "xysg",
        "centerX": round(cx, 1),
        "centerY": round(cy, 1),
        "worldSpanX": round(span, 1),
        "worldSpanY": round(span * H / W, 1),
        "inliers": 24,
    }


def test_tracking(aligner, ref):
    rng = np.random.default_rng(7)
    cx, cy, span = 4200.0, 3800.0, 3000.0
    state = truth_state(cx, cy, span)
    assert aligner.track_motion(render(ref, cx, cy, span, rng), state) is None  # first frame primes history

    script = [(40.0, 18.0, 0.0)] * 12 + [(0.0, 0.0, -38.0)] * 10 + [(-55.0, 12.0, 22.0)] * 12
    ok = 0
    for dx, dy, dz in script:
        cx += dx
        cy += dy
        span += dz
        frame = render(ref, cx, cy, span, rng)
        moved = aligner.track_motion(frame, state)
        if moved is None:
            continue
        ok += 1
        state = moved
    span_err = abs(state["worldSpanX"] - span) / span
    center_err = math.hypot(state["centerX"] - cx, state["centerY"] - cy) / span
    print(f"tracking: frames_ok={ok}/{len(script)} span_err={span_err:.4%} center_err={center_err:.4%}")
    assert ok >= 0.9 * len(script), "3-DOF tracking failed too often"
    assert span_err < 0.012, "scale drifted"
    assert center_err < 0.012, "center drifted"


def test_stabilizer(aligner, ref):
    rng = np.random.default_rng(3)
    cx, cy, span = 4200.0, 3800.0, 3000.0
    stab = BigMapStabilizer()
    base = truth_state(cx, cy, span)
    k = span / W
    outputs = []
    for i in range(24):
        raw = dict(base,
                   centerX=base["centerX"] + float(rng.normal(0, 0.12)) * k,
                   centerY=base["centerY"] + float(rng.normal(0, 0.12)) * k,
                   worldSpanX=base["worldSpanX"] * (1 + float(rng.normal(0, 0.0003))))
        outputs.append(stab.update(raw, W, H))
    frozen = {(o["centerX"], o["centerY"], o["worldSpanX"]) for o in outputs[2:]}
    assert len(frozen) == 1, f"stationary pose not locked: {len(frozen)} variants"
    print("stabilizer: stationary locked -> 1 pose")

    moved_ok = 0
    for step in range(1, 13):
        raw = truth_state(cx + step * 6.0, cy, span)
        out = stab.update(raw, W, H)
        if abs(out["centerX"] - raw["centerX"]) < 1e-6:
            moved_ok += 1
    assert moved_ok >= 10, f"real pan did not pass through: {moved_ok}/12"
    print(f"stabilizer: moving pass-through {moved_ok}/12")

    still = truth_state(cx + 72.0, cy, span)
    for _ in range(12):
        out = stab.update(still, W, H)
    assert out["centerX"] == still["centerX"], "did not relatch after stopping"
    print("stabilizer: relatched after stop")


def main():
    ref = load_reference()
    aligner = BigMapAligner({"xysg": ref})
    test_tracking(aligner, ref)
    test_stabilizer(aligner, ref)
    print("BIGMAP_TRACK_OK")


if __name__ == "__main__":
    main()
