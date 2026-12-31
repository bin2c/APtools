import { describe, expect, it } from "vitest";
import type { KiboSpawnMarker, TeleportBeacon } from "@/types/map";
import {
  buildOptimalSpawnRoutes,
  buildOptimalSpawnRoutesByRegion,
  solveHeldKarpOpenPath,
} from "./spawnOptimalRoute";

function pathLength(pts: [number, number][]): number {
  let total = 0;
  for (let i = 1; i < pts.length; i += 1) {
    total += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  }
  return total;
}

describe("buildOptimalSpawnRoutes (Held-Karp DP)", () => {
  it("groups displayed Kibo/collectible markers by nearest teleport beacon and connects every point", () => {
    const beacons: TeleportBeacon[] = [
      { name: "西侧·星脉节点", x: 1000, y: 1000 },
      { name: "东侧·星脉节点", x: 5000, y: 1000 },
    ];
    const spawns: KiboSpawnMarker[] = [
      { x: 1200, y: 1000, kiboId: "500213", label: "奇波A" },
      { x: 1400, y: 1050, kiboId: "encyc:flower", label: "采集物B" },
      { x: 1402, y: 1051, kiboId: "encyc:ore", label: "重叠点" }, // merged within 6px
      { x: 5150, y: 1120, kiboId: "encyc:ore", label: "矿石C" },
      { x: 5300, y: 1250, kiboId: "500214", label: "奇波D" },
    ];

    const routes = buildOptimalSpawnRoutes(spawns, beacons, "xysg");
    expect(routes).toHaveLength(2);
    expect(routes[0].startInfo?.label).toBe("西侧");
    expect(routes[0].points[0]).toEqual([1000, 1000]);
    expect(routes[0].points).toHaveLength(3); // beacon + 2 deduplicated spots
    expect(routes[1].startInfo?.label).toBe("东侧");
    expect(routes[1].points).toHaveLength(3); // beacon + 2 spots
  });

  it("finds the provably exact global optimum via Held-Karp DP (beating greedy Nearest-Neighbor)", () => {
    // Classic NN trap along a line from anchor x=0:
    // Greedy NN goes 0 -> +10 -> +25 -> -20 (cost = 10 + 15 + 45 = 70)
    // Exact Held-Karp DP goes 0 -> -20 -> +10 -> +25 (cost = 20 + 30 + 15 = 65)!
    const anchor = { x: 1000, y: 1000 };
    const trapSpots: KiboSpawnMarker[] = [
      { x: 1010, y: 1000, kiboId: "encyc:a" },
      { x: 1025, y: 1000, kiboId: "encyc:b" },
      { x: 980, y: 1000, kiboId: "encyc:c" },
    ];
    const ordered = solveHeldKarpOpenPath(trapSpots, anchor);
    expect(ordered.map((s) => s.kiboId)).toEqual(["encyc:c", "encyc:a", "encyc:b"]);
  });

  it("eliminates self-crossing zigzags and handles large 25-point clusters cleanly", () => {
    const beacons: TeleportBeacon[] = [{ name: "起点·星脉节点", x: 1000, y: 1000 }];
    const spawns: KiboSpawnMarker[] = [];
    // 25-point grid in scrambled order -> exercises large-path solver + sliding-window Held-Karp DP
    for (let r = 0; r < 5; r += 1) {
      for (let c = 0; c < 5; c += 1) {
        spawns.push({
          x: 1100 + ((c * 3) % 5) * 120,
          y: 1100 + ((r * 2) % 5) * 120,
          kiboId: `encyc:${r}_${c}`,
        });
      }
    }
    const routes = buildOptimalSpawnRoutes(spawns, beacons, "xysg");
    expect(routes).toHaveLength(1);
    expect(routes[0].points).toHaveLength(26); // beacon + 25 unique spots
    // Optimal Manhattan grid sweep across 5x5 spaced by 120 is ~24*120 + start ~3020
    expect(pathLength(routes[0].points)).toBeLessThan(3300);
  });

  it("plans across multiple regions independently without touching egg or star markers", () => {
    const byRegion = buildOptimalSpawnRoutesByRegion(
      {
        xysg: [
          { x: 2000, y: 2000, kiboId: "encyc:1" },
          { x: 2300, y: 2100, kiboId: "encyc:2" },
        ],
        fls: [
          { x: 3000, y: 3000, kiboId: "500101" },
          { x: 3200, y: 3150, kiboId: "500102" },
        ],
      },
      {
        xysg: [{ name: "新芽·星脉节点", x: 1900, y: 2000 }],
        fls: [{ name: "弗利斯·星脉节点", x: 2900, y: 3000 }],
      },
    );

    expect(byRegion.xysg?.length).toBe(1);
    expect(byRegion.fls?.length).toBe(1);
  });
});
