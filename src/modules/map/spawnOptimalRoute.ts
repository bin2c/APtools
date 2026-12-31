import type {
  KiboSpawnMarker,
  RegionId,
  RouteLine,
  TeleportBeacon,
} from "@/types/map";

const OPTIMAL_ROUTE_PALETTE = [
  "#34D399",
  "#38D9F5",
  "#FBBF24",
  "#A78BFA",
  "#F472B6",
  "#FB923C",
  "#2DD4BF",
  "#60A5FA",
  "#A3E635",
  "#FB7185",
];

/** Exact Held-Karp bitmask DP ceiling (`n <= 14`: 14 * 16384 = 229k states, < 8ms in JS). */
const EXACT_DP_MAX_N = 14;
/** Equivalent travel cost (in 8192 canvas px, ~100m) of doing an extra teleport + takeoff. */
const TELEPORT_PENALTY_PX = 380;

function shortBeaconLabel(name: string): string {
  return name.replace(/·(星脉节点|简易节点)$/, "").trim();
}

function dist2D(ax: number, ay: number, bx: number, by: number): number {
  return Math.hypot(ax - bx, ay - by);
}

/**
 * Deduplicate near-identical coordinates (e.g. multiple collectibles/Kibos sharing the
 * same spot within `mergePx` canvas pixels ≈ 1.5m) while preserving deterministic order.
 */
function deduplicateSpawns(
  spawns: readonly KiboSpawnMarker[],
  mergePx = 6,
): KiboSpawnMarker[] {
  const unique: KiboSpawnMarker[] = [];
  for (const sp of spawns) {
    if (!Number.isFinite(sp.x) || !Number.isFinite(sp.y)) continue;
    const dup = unique.some((u) => dist2D(u.x, u.y, sp.x, sp.y) <= mergePx);
    if (!dup) unique.push(sp);
  }
  return unique;
}

/**
 * Exact Held-Karp Bitmask Dynamic Programming for the Shortest Hamiltonian Open Path
 * starting from a fixed anchor `(anchorX, anchorY)` (or free start if `anchor` is null)
 * and visiting every point in `spots` exactly once.
 *
 * State: `dp[mask * n + last]` = minimum total distance visiting subset `mask` ending at `last`.
 * Guaranteed mathematically optimal for `n <= EXACT_DP_MAX_N`.
 */
export function solveHeldKarpOpenPath(
  spots: readonly KiboSpawnMarker[],
  anchor: { x: number; y: number } | null,
): KiboSpawnMarker[] {
  const n = spots.length;
  if (n <= 1) return spots.slice();

  // Precompute pairwise distance matrix + anchor distance vector
  const pairDist = new Float64Array(n * n);
  for (let i = 0; i < n; i += 1) {
    for (let j = i + 1; j < n; j += 1) {
      const d = dist2D(spots[i].x, spots[i].y, spots[j].x, spots[j].y);
      pairDist[i * n + j] = d;
      pairDist[j * n + i] = d;
    }
  }
  const startDist = new Float64Array(n);
  if (anchor) {
    for (let i = 0; i < n; i += 1) {
      startDist[i] = dist2D(anchor.x, anchor.y, spots[i].x, spots[i].y);
    }
  }

  const totalMasks = 1 << n;
  const dp = new Float64Array(totalMasks * n);
  dp.fill(Infinity);
  const parent = new Int16Array(totalMasks * n);
  parent.fill(-1);

  for (let i = 0; i < n; i += 1) {
    dp[(1 << i) * n + i] = startDist[i];
  }

  for (let mask = 1; mask < totalMasks; mask += 1) {
    // Skip single-bit base cases (already initialized)
    if ((mask & (mask - 1)) === 0) continue;
    const baseOffset = mask * n;
    let sub = mask;
    while (sub !== 0) {
      const lsb = sub & -sub;
      const last = Math.clz32(lsb) ^ 31;
      sub ^= lsb;

      const prevMask = mask ^ lsb;
      const prevBase = prevMask * n;
      let bestCost = Infinity;
      let bestPrev = -1;

      let pSub = prevMask;
      while (pSub !== 0) {
        const pLsb = pSub & -pSub;
        const prev = Math.clz32(pLsb) ^ 31;
        pSub ^= pLsb;
        const cand = dp[prevBase + prev] + pairDist[prev * n + last];
        if (cand < bestCost) {
          bestCost = cand;
          bestPrev = prev;
        }
      }

      dp[baseOffset + last] = bestCost;
      parent[baseOffset + last] = bestPrev;
    }
  }

  const fullMask = totalMasks - 1;
  const fullBase = fullMask * n;
  let bestEnd = 0;
  let bestTotal = dp[fullBase];
  for (let i = 1; i < n; i += 1) {
    if (dp[fullBase + i] < bestTotal) {
      bestTotal = dp[fullBase + i];
      bestEnd = i;
    }
  }

  const orderIndices = new Array<number>(n);
  let curMask = fullMask;
  let curNode = bestEnd;
  for (let step = n - 1; step >= 0; step -= 1) {
    orderIndices[step] = curNode;
    const prevNode = parent[curMask * n + curNode];
    curMask ^= 1 << curNode;
    curNode = prevNode;
  }

  return orderIndices.map((idx) => spots[idx]);
}

/**
 * Exact Held-Karp DP for a fixed-endpoint sub-window `[startAnchor -> window... -> endAnchor]`
 * used to polish large paths (`n > EXACT_DP_MAX_N`) to provable local DP optimality.
 */
function refineWindowHeldKarp(
  windowSpots: readonly KiboSpawnMarker[],
  startAnchor: { x: number; y: number } | null,
  endAnchor: { x: number; y: number } | null,
): KiboSpawnMarker[] {
  const n = windowSpots.length;
  if (n <= 1) return windowSpots.slice();
  if (!endAnchor) return solveHeldKarpOpenPath(windowSpots, startAnchor);

  const pairDist = new Float64Array(n * n);
  for (let i = 0; i < n; i += 1) {
    for (let j = i + 1; j < n; j += 1) {
      const d = dist2D(windowSpots[i].x, windowSpots[i].y, windowSpots[j].x, windowSpots[j].y);
      pairDist[i * n + j] = d;
      pairDist[j * n + i] = d;
    }
  }
  const startDist = new Float64Array(n);
  if (startAnchor) {
    for (let i = 0; i < n; i += 1) {
      startDist[i] = dist2D(startAnchor.x, startAnchor.y, windowSpots[i].x, windowSpots[i].y);
    }
  }

  const totalMasks = 1 << n;
  const dp = new Float64Array(totalMasks * n);
  dp.fill(Infinity);
  const parent = new Int16Array(totalMasks * n);
  parent.fill(-1);

  for (let i = 0; i < n; i += 1) {
    dp[(1 << i) * n + i] = startDist[i];
  }

  for (let mask = 1; mask < totalMasks; mask += 1) {
    if ((mask & (mask - 1)) === 0) continue;
    const baseOffset = mask * n;
    let sub = mask;
    while (sub !== 0) {
      const lsb = sub & -sub;
      const last = Math.clz32(lsb) ^ 31;
      sub ^= lsb;

      const prevMask = mask ^ lsb;
      const prevBase = prevMask * n;
      let bestCost = Infinity;
      let bestPrev = -1;

      let pSub = prevMask;
      while (pSub !== 0) {
        const pLsb = pSub & -pSub;
        const prev = Math.clz32(pLsb) ^ 31;
        pSub ^= pLsb;
        const cand = dp[prevBase + prev] + pairDist[prev * n + last];
        if (cand < bestCost) {
          bestCost = cand;
          bestPrev = prev;
        }
      }

      dp[baseOffset + last] = bestCost;
      parent[baseOffset + last] = bestPrev;
    }
  }

  const fullMask = totalMasks - 1;
  const fullBase = fullMask * n;
  let bestEnd = 0;
  let bestTotal = Infinity;
  for (let i = 0; i < n; i += 1) {
    const cost = dp[fullBase + i] + dist2D(windowSpots[i].x, windowSpots[i].y, endAnchor.x, endAnchor.y);
    if (cost < bestTotal) {
      bestTotal = cost;
      bestEnd = i;
    }
  }

  const orderIndices = new Array<number>(n);
  let curMask = fullMask;
  let curNode = bestEnd;
  for (let step = n - 1; step >= 0; step -= 1) {
    orderIndices[step] = curNode;
    const prevNode = parent[curMask * n + curNode];
    curMask ^= 1 << curNode;
    curNode = prevNode;
  }

  return orderIndices.map((idx) => windowSpots[idx]);
}

/**
 * Large-group solver (`n > EXACT_DP_MAX_N`):
 * Nearest-Neighbor seed -> 2-Opt uncrossing -> Or-Opt node relocation ->
 * sliding-window Exact Held-Karp DP (`window = 9`) so every local segment is provably optimal.
 */
function solveLargeOpenPath(
  spots: readonly KiboSpawnMarker[],
  anchor: { x: number; y: number } | null,
): KiboSpawnMarker[] {
  const remaining = spots.slice();
  const pts: KiboSpawnMarker[] = [];

  if (anchor) {
    let curX = anchor.x;
    let curY = anchor.y;
    while (remaining.length > 0) {
      let bestIdx = 0;
      let bestD = Infinity;
      for (let i = 0; i < remaining.length; i += 1) {
        const d = dist2D(curX, curY, remaining[i].x, remaining[i].y);
        if (d < bestD) {
          bestD = d;
          bestIdx = i;
        }
      }
      const next = remaining.splice(bestIdx, 1)[0];
      pts.push(next);
      curX = next.x;
      curY = next.y;
    }
  } else {
    const startIdx = remaining.reduce(
      (best, sp, i) => (sp.x < remaining[best].x ? i : best),
      0,
    );
    const first = remaining.splice(startIdx, 1)[0];
    pts.push(first);
    let curX = first.x;
    let curY = first.y;
    while (remaining.length > 0) {
      let bestIdx = 0;
      let bestD = Infinity;
      for (let i = 0; i < remaining.length; i += 1) {
        const d = dist2D(curX, curY, remaining[i].x, remaining[i].y);
        if (d < bestD) {
          bestD = d;
          bestIdx = i;
        }
      }
      const next = remaining.splice(bestIdx, 1)[0];
      pts.push(next);
      curX = next.x;
      curY = next.y;
    }
  }

  const n = pts.length;
  const edgeDist = (idxA: number, idxB: number): number => {
    if (idxA < 0) {
      return anchor ? dist2D(anchor.x, anchor.y, pts[idxB].x, pts[idxB].y) : 0;
    }
    return dist2D(pts[idxA].x, pts[idxA].y, pts[idxB].x, pts[idxB].y);
  };

  // Phase 1: 2-Opt uncrossing + Or-Opt single-node relocation
  let improved = true;
  let guard = 0;
  while (improved && guard < 120) {
    improved = false;
    guard += 1;
    // 2-Opt
    for (let i = 0; i < n - 1; i += 1) {
      for (let j = i + 1; j < n; j += 1) {
        const before = edgeDist(i - 1, i) + (j + 1 < n ? edgeDist(j, j + 1) : 0);
        const after = edgeDist(i - 1, j) + (j + 1 < n ? edgeDist(i, j + 1) : 0);
        if (after + 1e-3 < before) {
          let l = i;
          let r = j;
          while (l < r) {
            const tmp = pts[l];
            pts[l] = pts[r];
            pts[r] = tmp;
            l += 1;
            r -= 1;
          }
          improved = true;
        }
      }
    }
    // Or-Opt (move 1 node to a better insertion slot)
    for (let i = 0; i < n; i += 1) {
      const removeBefore = edgeDist(i - 1, i) + (i + 1 < n ? edgeDist(i, i + 1) : 0);
      const removeAfter = i + 1 < n ? edgeDist(i - 1, i + 1) : 0;
      const removeGain = removeBefore - removeAfter;
      let bestPos = -1;
      let bestGain = 1e-3;
      for (let j = 0; j < n; j += 1) {
        if (j === i || j === i - 1) continue;
        const insBefore = j + 1 < n ? edgeDist(j, j + 1) : 0;
        const insAfter =
          dist2D(pts[j].x, pts[j].y, pts[i].x, pts[i].y) +
          (j + 1 < n ? dist2D(pts[i].x, pts[i].y, pts[j + 1].x, pts[j + 1].y) : 0);
        const gain = removeGain - (insAfter - insBefore);
        if (gain > bestGain) {
          bestGain = gain;
          bestPos = j;
        }
      }
      if (bestPos >= 0) {
        const [moved] = pts.splice(i, 1);
        const targetIdx = bestPos > i ? bestPos : bestPos + 1;
        pts.splice(targetIdx, 0, moved);
        improved = true;
      }
    }
  }

  // Phase 2: Sliding-window Exact Held-Karp DP refinement (window = 9, stride = 4)
  const WIN = 9;
  for (let start = 0; start < n; start += 4) {
    const end = Math.min(n, start + WIN);
    if (end - start < 3) break;
    const wStartAnchor = start === 0 ? anchor : { x: pts[start - 1].x, y: pts[start - 1].y };
    const wEndAnchor = end < n ? { x: pts[end].x, y: pts[end].y } : null;
    const polished = refineWindowHeldKarp(pts.slice(start, end), wStartAnchor, wEndAnchor);
    for (let k = 0; k < polished.length; k += 1) {
      pts[start + k] = polished[k];
    }
  }

  return pts;
}

function solveOptimalGroupOrder(
  spots: readonly KiboSpawnMarker[],
  anchor: { x: number; y: number } | null,
): KiboSpawnMarker[] {
  if (spots.length <= EXACT_DP_MAX_N) {
    return solveHeldKarpOpenPath(spots, anchor);
  }
  return solveLargeOpenPath(spots, anchor);
}

/**
 * Plan optimal connected routes across all displayed Kibo & Encyclopedia collectible markers
 * in a region (strictly excluding star/egg discovery markers).
 *
 * Uses **Held-Karp Bitmask Dynamic Programming** (`dp[mask][last]`) for exact global
 * optimality on beacon clusters (`n <= 14`) and sliding-window Held-Karp DP + 2-Opt/Or-Opt
 * on larger clusters, with teleport-cost-aware merging so stray points near an active
 * path are absorbed instead of wasting an extra teleport.
 */
export interface OptimalRouteOptions {
  idPrefix?: string;
  endLabelPrefix?: string;
  palette?: readonly string[];
}

export const EGG_ROUTE_PALETTE: readonly string[] = [
  "#F59E0B",
  "#FB923C",
  "#FACC15",
  "#FBBF24",
  "#F97316",
  "#EAB308",
];

export function buildOptimalSpawnRoutes(
  spawns: readonly KiboSpawnMarker[],
  teleports: readonly TeleportBeacon[],
  region: RegionId,
  options?: OptimalRouteOptions,
): RouteLine[] {
  const unique = deduplicateSpawns(spawns);
  if (unique.length === 0) return [];

  const validBeacons = teleports.filter(
    (b) => Number.isFinite(b.x) && Number.isFinite(b.y),
  );

  interface BeaconGroup {
    key: string;
    beacon: TeleportBeacon | null;
    label: string;
    anchorX: number;
    anchorY: number;
    spots: KiboSpawnMarker[];
  }

  const groupMap = new Map<string, BeaconGroup>();
  for (const sp of unique) {
    let nearest: TeleportBeacon | null = null;
    let bestD = Infinity;
    for (const b of validBeacons) {
      const d = dist2D(b.x, b.y, sp.x, sp.y);
      if (d < bestD) {
        bestD = d;
        nearest = b;
      }
    }
    const key = nearest
      ? `${nearest.name}:${Math.round(nearest.x)}:${Math.round(nearest.y)}`
      : `region:${region}`;
    let grp = groupMap.get(key);
    if (!grp) {
      grp = {
        key,
        beacon: nearest,
        label: nearest ? shortBeaconLabel(nearest.name) : "最优起点",
        anchorX: nearest ? nearest.x : sp.x,
        anchorY: nearest ? nearest.y : sp.y,
        spots: [],
      };
      groupMap.set(key, grp);
    }
    grp.spots.push(sp);
  }

  // Teleport-cost-aware merge: if a single-point beacon group is closer to another group's
  // point than `(TELEPORT_PENALTY_PX + distance from its own beacon)`, absorb it into that
  // group so players don't waste an extra teleport for 1 nearby point.
  const groupList = Array.from(groupMap.values());
  let mergedAny = true;
  while (mergedAny && groupList.length > 1) {
    mergedAny = false;
    for (let i = groupList.length - 1; i >= 0; i -= 1) {
      const g = groupList[i];
      if (!g.beacon || g.spots.length !== 1) continue;
      const sp = g.spots[0];
      const ownCost = TELEPORT_PENALTY_PX + dist2D(g.beacon.x, g.beacon.y, sp.x, sp.y);
      let bestTarget = -1;
      let bestWalk = ownCost;
      for (let j = 0; j < groupList.length; j += 1) {
        if (i === j) continue;
        for (const other of groupList[j].spots) {
          const d = dist2D(other.x, other.y, sp.x, sp.y);
          if (d < bestWalk) {
            bestWalk = d;
            bestTarget = j;
          }
        }
      }
      if (bestTarget >= 0) {
        groupList[bestTarget].spots.push(sp);
        groupList.splice(i, 1);
        mergedAny = true;
      }
    }
  }

  // Order groups serpentine (top-to-bottom bands, alternating left-to-right)
  const groups = groupList.sort((a, b) => {
    const bandA = Math.floor(a.anchorY / 1600);
    const bandB = Math.floor(b.anchorY / 1600);
    if (bandA !== bandB) return bandA - bandB;
    return bandA % 2 === 0 ? a.anchorX - b.anchorX : b.anchorX - a.anchorX;
  });

  const lines: RouteLine[] = [];

  groups.forEach((grp, idx) => {
    const anchor = grp.beacon ? { x: grp.beacon.x, y: grp.beacon.y } : null;
    const ordered = solveOptimalGroupOrder(grp.spots, anchor);

    const points: [number, number][] = [];
    if (grp.beacon) {
      const first = ordered[0];
      if (!first || dist2D(grp.beacon.x, grp.beacon.y, first.x, first.y) > 25) {
        points.push([
          Math.round(grp.beacon.x * 10) / 10,
          Math.round(grp.beacon.y * 10) / 10,
        ]);
      }
    }
    for (const sp of ordered) {
      points.push([
        Math.round(sp.x * 10) / 10,
        Math.round(sp.y * 10) / 10,
      ]);
    }
    if (points.length < 2) {
      return;
    }

    const groupNum = lines.length + 1;
    const palette = options?.palette?.length ? options.palette : OPTIMAL_ROUTE_PALETTE;
    const idPrefix = options?.idPrefix || "optimal-spawn";
    const endLabelPrefix = options?.endLabelPrefix || "DP最优";
    const color = palette[(groupNum - 1) % palette.length];
    lines.push({
      id: `${idPrefix}-${region}-${idx + 1}`,
      color,
      points,
      startInfo: {
        kind: grp.beacon ? "teleport" : undefined,
        badge: `${groupNum}起`,
        label: grp.label,
      },
      endInfo: {
        badge: `${groupNum}终`,
        label: `${endLabelPrefix}·${ordered.length}点`,
      },
    });
  });

  return lines;
}

export function buildOptimalSpawnRoutesByRegion(
  spawnsByRegion: Partial<Record<RegionId, KiboSpawnMarker[]>>,
  teleportsByRegion?: Partial<Record<RegionId, TeleportBeacon[]>>,
  options?: OptimalRouteOptions,
): Partial<Record<RegionId, RouteLine[]>> {
  const result: Partial<Record<RegionId, RouteLine[]>> = {};
  for (const regionKey of Object.keys(spawnsByRegion) as RegionId[]) {
    const spawns = spawnsByRegion[regionKey] ?? [];
    if (spawns.length === 0) continue;
    const beacons = teleportsByRegion?.[regionKey] ?? [];
    const routes = buildOptimalSpawnRoutes(spawns, beacons, regionKey, options);
    if (routes.length > 0) {
      result[regionKey] = routes;
    }
  }
  return result;
}
