"""Minimum teleport cover over the reachable map grid and known spawn records."""
from itertools import combinations
from pathlib import Path
import json
import math
import numpy as np
from .contracts import map_transform
from .anchor_catalog import default_anchor_catalog

REGIONS = {"xysg": ("新芽山谷", 2100), "fls": ("弗利斯城邦", 2500)}
SIDE = 128
RADIUS = 1000


def union(bits):
    result = 0
    for b in bits:
        result |= b
    return result


def shortest(options, missing):
    """Exhaustively minimize stops. Prefer the largest immediate gain on ties."""
    useful = {k: v & missing for k, v in options.items() if v & missing}
    target = union(useful.values())
    order = sorted(useful, key=lambda k: -useful[k].bit_count())
    for size in range(1, len(order) + 1):
        for group in combinations(order, size):
            if union(useful[k] for k in group) == target:
                return group
    return ()


class Coverage:
    def __init__(self, region):
        self.name, span = REGIONS[region]
        self.scale = span / 8192
        path = Path(__file__).resolve().parents[3] / "public/kibo-assets/kibo-catalog.json"
        items = json.loads(path.read_text(encoding="utf-8-sig"))["items"]
        self.points = [(p["x"], p["y"]) for item in items for p in item["spawns"] if p["region"] == region]
        if not self.points:
            raise ValueError(f"{region} 缺少图鉴点位")
        step = 8192 / SIDE
        grid = (np.indices((SIDE, SIDE))[::-1].reshape(2, -1).T + .5) * step
        self.xy = np.vstack((self.points, grid))
        # Cover a cell only if even its farthest corner is in range.
        self.offset = np.zeros_like(self.xy)
        self.offset[len(self.points):] = step / 2
        self.known = (1 << len(self.points)) - 1
        tf = map_transform(region)
        self.stations = {a.local_id: tf.world_to_canvas(*a.spawn_xy)
                         for a in default_anchor_catalog().list_region(region)
                         if a.local_id.startswith("tp_")}
        self.options = {k: self.mask(p) for k, p in self.stations.items()}
        self.target = union(self.options.values()) | self.known
        self.seen = 0
        self.visits = []

    def mask(self, pos):
        if len(pos) != 2 or not all(math.isfinite(v) and 0 <= v <= 8192 for v in pos):
            raise ValueError("落点坐标不可用")
        delta = (np.abs(self.xy - pos) + self.offset) * self.scale
        hits = (delta**2).sum(axis=1) <= RADIUS**2
        return int.from_bytes(np.packbits(hits, bitorder="little").tobytes(), "little")

    def plan(self):
        return shortest(self.options, self.target & ~self.seen)

    def summary(self):
        pct = (self.seen >> len(self.points)).bit_count() * 100 / SIDE**2
        return f"图鉴 {(self.known & self.seen).bit_count()}/{len(self.points)} · 画布 {pct:.2f}%"

    def report(self):
        # Each row lists inclusive column ranges, from top-left, including ocean.
        gaps = []
        bits = self.seen >> len(self.points)
        for y in range(SIDE):
            start = None
            for x in range(SIDE + 1):
                if x < SIDE and not bits & (1 << (y * SIDE + x)):
                    if start is None:
                        start = x
                elif start is not None:
                    gaps.append([y, start, x-1])
                    start = None
        return dict(summary=self.summary(), visits=self.visits, gridSize=SIDE, gaps=gaps,
                    missingSpawns=[p for i,p in enumerate(self.points) if not self.seen & (1 << i)])
