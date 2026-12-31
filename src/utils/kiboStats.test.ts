import { describe, expect, it } from "vitest";
import type { KiboCatalogItem, KiboProgressEntry } from "@/types/kibo";
import {
  computeKiboStats,
  mergeCatalogWithProgress,
  parseCodexOrder,
  parseKiboProgressImport,
} from "./kiboStats";

const MOCK_CATALOG: KiboCatalogItem[] = [
  {
    id: "500024",
    name: "菜鸡",
    elements: ["木"],
    isBoss: false,
    conditions: [],
    regions: ["xysg"],
    spawnCount: 10,
    spawns: [],
    maxStarLevel: 3,
  },
  {
    id: "500045",
    name: "幻蝶",
    elements: ["风", "光"],
    isBoss: false,
    conditions: [],
    regions: ["xysg"],
    spawnCount: 4,
    spawns: [],
    maxStarLevel: 3,
  },
  {
    id: "500220",
    name: "星云伊欧",
    elements: ["暗", "雷"],
    isBoss: false,
    conditions: ["多个候选点随机刷新"],
    regions: ["xysg", "fls"],
    spawnCount: 12,
    spawns: [],
    maxStarLevel: 3,
  },
];

describe("kiboStats (星结5次与技能50次双进度统计)", () => {
  it("computes skill 50-cast and star-bond 5-count completion accurately", () => {
    const progress = new Map<string, KiboProgressEntry>([
      [
        "500024",
        {
          kiboId: "500024",
          skillCasts: 50,
          targetCasts: 50,
          shinyOwned: true,
          pinned: false,
          starBondCount: 5,
          starBondTarget: 5,
          updatedAt: "",
        },
      ],
      [
        "500045",
        {
          kiboId: "500045",
          skillCasts: 25,
          targetCasts: 50,
          shinyOwned: false,
          pinned: true,
          starBondCount: 4,
          starBondTarget: 5,
          updatedAt: "",
        },
      ],
    ]);

    const stats = computeKiboStats(MOCK_CATALOG, progress, 50);
    expect(stats.totalSpecies).toBe(3);
    expect(stats.completedCount).toBe(1);
    expect(stats.skillPendingCount).toBe(2);
    expect(stats.starBondCompletedCount).toBe(1);
    expect(stats.starBondPendingCount).toBe(2);
    expect(stats.bothCompletedCount).toBe(1);
    expect(stats.inProgressCount).toBe(1);
    expect(stats.notStartedCount).toBe(1);
    expect(stats.totalCastsCompleted).toBe(75);
    expect(stats.totalCastsTarget).toBe(150);
    expect(stats.completionPct).toBe(50);
  });

  it("merges codex-exclusive scanned Kibos and parses codex order cleanly", () => {
    const merged = mergeCatalogWithProgress(MOCK_CATALOG, [
      {
        kiboId: "codex:NO.1",
        codexNo: "NO.1",
        name: "小芽狐",
        skillCasts: 0,
        targetCasts: 50,
        starBondCount: 5,
        starBondTarget: 5,
        shinyOwned: false,
        pinned: false,
        updatedAt: "",
      },
    ]);
    expect(merged.map((m) => m.name)).toContain("小芽狐");
    expect(parseCodexOrder("NO.13")).toEqual([13, ""]);
    expect(parseCodexOrder("NO.13A")).toEqual([13, "A"]);

    const mergedWithCodexConflict = mergeCatalogWithProgress(
      [{ ...MOCK_CATALOG[0], codexNo: "NO.13" }],
      [
        {
          kiboId: "500298",
          codexNo: "NO.13A",
          name: "菜鸡",
          skillCasts: 0,
          targetCasts: 50,
          starBondCount: 0,
          starBondTarget: 5,
          shinyOwned: false,
          pinned: false,
          updatedAt: "",
        },
      ],
    );
    expect(mergedWithCodexConflict.map((m) => m.id)).toEqual(["500298", "500024"]);
  });

  it("parses exported skill & star-bond backup JSON cleanly", () => {
    const raw = JSON.stringify({
      version: 3,
      entries: [
        {
          kiboId: "500024",
          skillCasts: 50,
          targetCasts: 50,
          starBondCount: 5,
          starBondTarget: 5,
          shinyOwned: true,
          pinned: false,
        },
        {
          kiboId: "500045",
          skillCasts: 12,
          targetCasts: 50,
          starBondCount: 3,
          starBondTarget: 5,
          shinyOwned: false,
          pinned: true,
        },
      ],
    });
    const parsed = parseKiboProgressImport(raw);
    expect(parsed).toHaveLength(2);
    expect(parsed[1].skillCasts).toBe(12);
    expect(parsed[1].starBondCount).toBe(3);
  });
});
