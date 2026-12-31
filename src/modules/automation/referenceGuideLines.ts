import type { RegionId, RouteLine } from "@/types/map";
import type { ReferenceSpotPoint } from "./routeV2Canvas";
import type { TeleportBeaconOption } from "./teleportCatalog";

const GUIDE_PALETTE = [
  "#38D9F5",
  "#FBBF24",
  "#4ADE80",
  "#F472B6",
  "#A78BFA",
  "#FB923C",
  "#2DD4BF",
  "#60A5FA",
  "#FACC15",
  "#FB7185",
];

function shortBeaconLabel(name: string): string {
  return name.replace(/·(星脉节点|简易节点)$/, "").trim();
}

/**
 * Connect pure egg/chest reference coordinates into followable guide routes grouped by nearest
 * teleport beacon using a greedy nearest-neighbor traversal from each beacon's landing point.
 * Contains zero third-party trajectories; computed purely from point coordinates.
 */
export function buildReferenceGuideLines(
  spots: readonly ReferenceSpotPoint[],
  beacons: readonly TeleportBeaconOption[],
  region: RegionId,
  kind: "egg" | "chest",
): RouteLine[] {
  if (spots.length === 0) return [];

  const beaconById = new Map<string, TeleportBeaconOption>();
  const beaconByName = new Map<string, TeleportBeaconOption>();
  for (const b of beacons) {
    beaconById.set(b.id, b);
    beaconByName.set(b.name, b);
  }

  const resolveBeacon = (spot: ReferenceSpotPoint): TeleportBeaconOption | null => {
    if (spot.beaconId && beaconById.has(spot.beaconId)) {
      return beaconById.get(spot.beaconId)!;
    }
    if (spot.beaconName && beaconByName.has(spot.beaconName)) {
      return beaconByName.get(spot.beaconName)!;
    }
    let best: TeleportBeaconOption | null = null;
    let bestDist = Infinity;
    for (const b of beacons) {
      const d = Math.hypot(b.x - spot.x, b.y - spot.y);
      if (d < bestDist) {
        bestDist = d;
        best = b;
      }
    }
    return best;
  };

  interface SpotGroup {
    key: string;
    beacon: TeleportBeaconOption | null;
    beaconLabel: string;
    anchorX: number;
    anchorY: number;
    spots: ReferenceSpotPoint[];
  }

  const groupMap = new Map<string, SpotGroup>();
  for (const spot of spots) {
    const beacon = resolveBeacon(spot);
    const key = beacon ? beacon.id : (spot.beaconId || spot.beaconName || "misc");
    let grp = groupMap.get(key);
    if (!grp) {
      const label = shortBeaconLabel(beacon?.name || spot.beaconName || "参考起点");
      grp = {
        key,
        beacon,
        beaconLabel: label,
        anchorX: beacon ? beacon.x : spot.x,
        anchorY: beacon ? beacon.y : spot.y,
        spots: [],
      };
      groupMap.set(key, grp);
    }
    grp.spots.push(spot);
  }

  // Order teleport groups cleanly across the map (west->east, north->south serpentine)
  const groups = Array.from(groupMap.values()).sort((a, b) => {
    const bandA = Math.floor(a.anchorY / 1600);
    const bandB = Math.floor(b.anchorY / 1600);
    if (bandA !== bandB) return bandA - bandB;
    return bandA % 2 === 0 ? a.anchorX - b.anchorX : b.anchorX - a.anchorX;
  });

  const lines: RouteLine[] = [];
  const kindLabel = kind === "egg" ? "奇波蛋" : "随机宝箱";

  groups.forEach((grp, idx) => {
    const remaining = grp.spots.slice();
    const ordered: ReferenceSpotPoint[] = [];
    let curX = grp.anchorX;
    let curY = grp.anchorY;
    while (remaining.length > 0) {
      let bestIdx = 0;
      let bestDist = Infinity;
      for (let i = 0; i < remaining.length; i += 1) {
        const d = Math.hypot(remaining[i].x - curX, remaining[i].y - curY);
        if (d < bestDist) {
          bestDist = d;
          bestIdx = i;
        }
      }
      const next = remaining.splice(bestIdx, 1)[0];
      ordered.push(next);
      curX = next.x;
      curY = next.y;
    }

    const points: [number, number][] = [];
    if (grp.beacon) {
      const first = ordered[0];
      if (!first || Math.hypot(grp.beacon.x - first.x, grp.beacon.y - first.y) > 25) {
        points.push([Math.round(grp.beacon.x * 10) / 10, Math.round(grp.beacon.y * 10) / 10]);
      }
    }
    for (const sp of ordered) {
      points.push([Math.round(sp.x * 10) / 10, Math.round(sp.y * 10) / 10]);
    }
    // Single-point isolated spot without a separate beacon still needs >=2 points to render a guide marker
    if (points.length === 1) {
      points.push([points[0][0] + 1, points[0][1] + 1]);
    }

    const color = GUIDE_PALETTE[idx % GUIDE_PALETTE.length];
    const groupNum = idx + 1;
    lines.push({
      id: `ref-guide-${kind}-${region}-${groupNum}`,
      color,
      points,
      startInfo: {
        kind: "teleport",
        badge: `${groupNum}起`,
        label: grp.beaconLabel,
      },
      endInfo: {
        badge: `${groupNum}终`,
        label: `${kindLabel}·共${ordered.length}点`,
      },
    });
  });

  return lines;
}
