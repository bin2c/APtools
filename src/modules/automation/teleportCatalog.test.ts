import { describe, expect, it } from "vitest";
import { findNearestTeleport, formatCompassDirection, type TeleportBeaconOption } from "./teleportCatalog";

describe("teleportCatalog nearest teleport algorithm", () => {
  const catalog: Record<"xysg" | "fls" | "xll", TeleportBeaconOption[]> = {
    xysg: [
      {
        id: "1001004",
        number: 13,
        name: "森彩灵蝶",
        label: "Boss直传 · 森彩灵蝶 (1001004)",
        region: "xysg",
        x: 2877.5,
        y: 3546.2,
        category: "boss",
      },
      {
        id: "tp_xysg_01",
        number: 1,
        name: "狼嚎平原·星脉节点",
        label: "1号 · 狼嚎平原·星脉节点",
        region: "xysg",
        x: 3166.3,
        y: 6275.9,
        spawnX: 3194.8,
        spawnY: 6311.2,
        category: "node",
      },
    ],
    fls: [
      {
        id: "1011002",
        number: 16,
        name: "幻域兽·柯瑞夏",
        label: "Boss直传 · 幻域兽·柯瑞夏 (1011002)",
        region: "fls",
        x: 3277.1,
        y: 4552.1,
        category: "boss",
      },
    ],
    xll: [],
  };

  it("picks the closest Boss direct-teleport or node by landing coordinates", () => {
    const nearButterfly = findNearestTeleport(catalog, "xysg", 2950, 3620);
    expect(nearButterfly).not.toBeNull();
    expect(nearButterfly!.beacon.id).toBe("1001004");
    expect(nearButterfly!.directionLabel).toBe("东南");
    expect(nearButterfly!.distanceMeters).toBeGreaterThan(0);

    const nearWolf = findNearestTeleport(catalog, "xysg", 3210, 6290);
    expect(nearWolf).not.toBeNull();
    expect(nearWolf!.beacon.id).toBe("tp_xysg_01");
    expect(nearWolf!.landingX).toBe(3194.8);
    expect(nearWolf!.landingY).toBe(6311.2);
  });

  it("formats 8-way Chinese compass directions accurately", () => {
    expect(formatCompassDirection(100, 0)).toBe("正东");
    expect(formatCompassDirection(100, 100)).toBe("东南");
    expect(formatCompassDirection(0, 100)).toBe("正南");
    expect(formatCompassDirection(-100, 100)).toBe("西南");
    expect(formatCompassDirection(-100, 0)).toBe("正西");
    expect(formatCompassDirection(-100, -100)).toBe("西北");
    expect(formatCompassDirection(0, -100)).toBe("正北");
    expect(formatCompassDirection(100, -100)).toBe("东北");
  });
});
