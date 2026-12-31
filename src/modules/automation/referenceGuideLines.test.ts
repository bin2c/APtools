import { describe, expect, it } from "vitest";
import { buildReferenceGuideLines } from "./referenceGuideLines";
import type { ReferenceSpotPoint } from "./routeV2Canvas";
import type { TeleportBeaconOption } from "./teleportCatalog";

describe("buildReferenceGuideLines", () => {
  it("groups spots by nearest teleport beacon and connects them in greedy nearest-neighbor order", () => {
    const beacons: TeleportBeaconOption[] = [
      { id: "b1", number: 1, name: "狼嚎平原·星脉节点", label: "1. 狼嚎平原·星脉节点", category: "node", region: "xysg", x: 1000, y: 1000 },
      { id: "b2", number: 2, name: "风障山坞·简易节点", label: "2. 风障山坞·简易节点", category: "node", region: "xysg", x: 5000, y: 5000 },
    ];
    const spots: ReferenceSpotPoint[] = [
      { id: "c1", index: 1, kind: "chest", x: 1600, y: 1000, label: "c1", beaconId: "b1", beaconName: "狼嚎平原·星脉节点", covered: false },
      { id: "c2", index: 2, kind: "chest", x: 1200, y: 1000, label: "c2", beaconId: "b1", beaconName: "狼嚎平原·星脉节点", covered: false },
      { id: "c3", index: 3, kind: "chest", x: 5300, y: 5100, label: "c3", beaconId: "b2", beaconName: "风障山坞·简易节点", covered: true },
    ];

    const lines = buildReferenceGuideLines(spots, beacons, "xysg", "chest");
    expect(lines).toHaveLength(2);
    expect(lines[0].id).toBe("ref-guide-chest-xysg-1");
    expect(lines[0].startInfo?.label).toBe("狼嚎平原");
    // Starts at beacon b1 (1000,1000), visits nearer c2 (1200,1000) before farther c1 (1600,1000)
    expect(lines[0].points).toEqual([
      [1000, 1000],
      [1200, 1000],
      [1600, 1000],
    ]);
    expect(lines[1].startInfo?.label).toBe("风障山坞");
    expect(lines[1].points).toEqual([
      [5000, 5000],
      [5300, 5100],
    ]);
  });

  it("returns empty array when no reference spots exist", () => {
    expect(buildReferenceGuideLines([], [], "fls", "egg")).toEqual([]);
  });
});
