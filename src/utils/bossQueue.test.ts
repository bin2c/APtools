import { describe, expect, it } from "vitest";
import {
  applyBossBatchSelection,
  extractBossCatalog,
  mapBossCatalog,
  mapBossQueue,
  moveBossQueueItem,
  reconcileBossQueue,
  resolveActiveBossQueue,
  setBossQueueEntryRounds,
  toggleBossQueueEntry,
} from "./bossQueue";

const SAMPLE_RAW = [
  { id: "100", name: "普通奇波", isBoss: false, regions: ["xysg"], spawnCount: 10 },
  {
    id: "500042",
    name: "角斗蜥",
    elements: ["地"],
    isBoss: true,
    regions: [],
    spawnCount: 0,
    conditions: ["地区首领"],
  },
  {
    id: "500024",
    name: "菜鸡",
    elements: ["木"],
    isBoss: true,
    regions: ["fls", "xysg"],
    spawnCount: 31,
    conditions: ["地区首领"],
  },
  {
    id: "500212",
    name: "火岩卫",
    elements: ["火"],
    isBoss: true,
    regions: ["xysg"],
    spawnCount: 4,
    conditions: ["地区首领"],
  },
];

describe("bossQueue utilities", () => {
  it("extracts only isBoss items and puts mapped open-world bosses first", () => {
    const catalog = extractBossCatalog(SAMPLE_RAW);
    expect(catalog.map((b) => b.id)).toEqual(["500024", "500212", "500042"]);
    expect(catalog[0].name).toBe("菜鸡");
  });

  it("reconciles saved order while preserving enabled flags and adding missing items", () => {
    const catalog = extractBossCatalog(SAMPLE_RAW);
    const queue = reconcileBossQueue(
      catalog,
      [
        { id: "500212", enabled: false, rounds: 3 },
        { id: "999999", enabled: true, rounds: 5 },
      ],
      5,
    );
    expect(queue).toEqual([
      { id: "500212", enabled: false, rounds: 3 },
      { id: "500024", enabled: true, rounds: 5 },
      { id: "500042", enabled: false, rounds: 5 },
    ]);
  });

  it("moves, toggles, updates rounds, and resolves ordered execution steps", () => {
    const catalog = extractBossCatalog(SAMPLE_RAW);
    let queue = reconcileBossQueue(catalog, [], 5);

    // Initially enabled: 500024 (菜鸡), 500212 (火岩卫)
    expect(resolveActiveBossQueue(catalog, queue).map((s) => s.boss.id)).toEqual([
      "500024",
      "500212",
    ]);

    // Move 火岩卫 up to #1
    queue = moveBossQueueItem(queue, "500212", "up");
    expect(resolveActiveBossQueue(catalog, queue).map((s) => s.boss.id)).toEqual([
      "500212",
      "500024",
    ]);

    // Enable 角斗蜥 and pin to top (max 5 rounds enforced)
    queue = toggleBossQueueEntry(queue, "500042");
    queue = moveBossQueueItem(queue, "500042", "top");
    queue = setBossQueueEntryRounds(queue, "500042", 8);

    const active = resolveActiveBossQueue(catalog, queue);
    expect(active.map((s) => `${s.order}:${s.boss.name}:${s.rounds}`)).toEqual([
      "1:角斗蜥:5",
      "2:火岩卫:5",
      "3:菜鸡:5",
    ]);
  });

  it("supports region batch selection", () => {
    const catalog = extractBossCatalog(SAMPLE_RAW);
    const queue = reconcileBossQueue(catalog, [], 5);
    const onlyXysg = applyBossBatchSelection(queue, catalog, "xysg");
    expect(resolveActiveBossQueue(catalog, onlyXysg).map((s) => s.boss.id)).toEqual([
      "500024",
      "500212",
    ]);

    const onlyFls = applyBossBatchSelection(queue, catalog, "fls");
    expect(resolveActiveBossQueue(catalog, onlyFls).map((s) => s.boss.id)).toEqual(["500024"]);

    const cleared = applyBossBatchSelection(queue, catalog, "none");
    expect(resolveActiveBossQueue(catalog, cleared)).toEqual([]);
  });
});

it("地图首领和幻域兽均可选，按新芽山谷在前、弗利斯在后排序，并修正首领真实地区", () => {
  const names = ["柯瑞夏", "阿玛尔蒂亚", "怯影之翼", "森彩灵蝶", "铁鬃霸主"];
  const catalog = mapBossCatalog([
    { id: "old", name: "雷雷云", isBoss: true, regions: ["xysg"], spawnCount: 4 },
    { id: "gululu", name: "菇噜噜", isBoss: true, regions: ["fls", "xysg"], spawnCount: 10 },
    { id: "yjj", name: "炎晶甲", isBoss: true, regions: ["fls"], spawnCount: 1 },
    { id: "other", name: "普通奇波", isBoss: false },
    ...names.map((name, i) => ({ id: String(i), name, isBoss: i >= 2 })),
  ]);
  // All xysg bosses first, all fls bosses second!
  expect(catalog.map((c) => c.name)).toEqual([
    "怯影之翼",
    "森彩灵蝶",
    "铁鬃霸主",
    "巨刺凶鸟",
    "菇噜噜",
    "雷雷云",
    "炎晶甲",
    "柯瑞夏",
    "阿玛尔蒂亚",
  ]);
  // Boss spawn region uses true Boss spawn (never wild Kibo's fls/multi-region list)
  expect(catalog.find((c) => c.name === "菇噜噜")?.regions).toEqual(["xysg"]);
  expect(catalog.find((c) => c.name === "炎晶甲")?.regions).toEqual(["xysg"]);
  expect(catalog.find((c) => c.name === "柯瑞夏")?.regions).toEqual(["fls"]);
  expect(catalog.find((c) => c.name === "菇噜噜")?.spawnCount).toBe(1);

  const all = applyBossBatchSelection(reconcileBossQueue(catalog), catalog, "all");
  expect(resolveActiveBossQueue(catalog, all).map((step) => step.boss.name)).toContain("巨刺凶鸟");
  const config = {
    regionFilter: "all" as const,
    autoLoot: true,
    continuousLoop: false,
    defaultRounds: 5,
    queue: [{ id: "old", enabled: true, rounds: 2 }],
  };
  const queue = mapBossQueue(catalog, config);
  expect(resolveActiveBossQueue(catalog, queue).map((s) => s.boss.name)).toEqual(["雷雷云"]);
  expect(queue.find((q) => q.id === "old")?.rounds).toBe(2);
  expect(resolveActiveBossQueue(catalog, applyBossBatchSelection(queue, catalog, "all"))).toHaveLength(9);
  expect(
    mapBossQueue(catalog, { ...config, queue: queue.map((q) => ({ ...q, enabled: false })) }).some(
      (q) => q.enabled,
    ),
  ).toBe(false);
});
