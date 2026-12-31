import { describe, expect, it } from "vitest";
import {
  EQUIPMENT_DUNGEONS,
  EQUIPMENT_PAIRS,
  EQUIPMENT_SETS,
  EQUIPMENT_WEAPONS,
  pairOfDungeon,
  setIconPath,
  setsDroppingFrom,
  weaponIconPath,
  weaponsOfDungeon,
} from "./equipmentCodex";

describe("equipment codex data", () => {
  it("contains the full 10 dungeons / 20 weapons / 10 sets / 5 pairs", () => {
    expect(EQUIPMENT_DUNGEONS).toHaveLength(10);
    expect(EQUIPMENT_WEAPONS).toHaveLength(20);
    expect(EQUIPMENT_SETS).toHaveLength(10);
    expect(EQUIPMENT_PAIRS).toHaveLength(5);
  });

  it("gives every dungeon exactly two weapons and two set parts (one top, one bottom)", () => {
    for (const dungeon of EQUIPMENT_DUNGEONS) {
      expect(weaponsOfDungeon(dungeon.name), dungeon.name).toHaveLength(2);
      const drops = setsDroppingFrom(dungeon.name);
      expect(drops, dungeon.name).toHaveLength(2);
      expect(drops.filter((d) => d.slot === "上装"), dungeon.name).toHaveLength(1);
      expect(drops.filter((d) => d.slot === "下装"), dungeon.name).toHaveLength(1);
    }
  });

  it("keeps every pair self-contained: 4 weapons and 2 sets across its two dungeons", () => {
    for (const pair of EQUIPMENT_PAIRS) {
      const weapons = pair.dungeons.flatMap((d) => weaponsOfDungeon(d));
      expect(weapons, pair.id).toHaveLength(4);
      const setNames = new Set<string>();
      for (const dungeon of pair.dungeons) {
        for (const drop of setsDroppingFrom(dungeon)) setNames.add(drop.set.name);
      }
      expect([...setNames].sort(), pair.id).toEqual([...pair.setNames].sort());
    }
  });

  it("matches the author-provided pair mapping", () => {
    const mapping = EQUIPMENT_PAIRS.map((pair) => ({
      dungeons: pair.dungeons.join("+"),
      sets: pair.setNames.join("+"),
    }));
    expect(mapping).toEqual([
      { dungeons: "苍雷之卫+常青之庇", sets: "摧锋+藏锋破势" },
      { dungeons: "烈炎之佑+厚岩之盾", sets: "长空协奏+愈伤的慈悲" },
      { dungeons: "长风之护+日月之捍", sets: "昂扬巡礼+隙间锐影" },
      { dungeons: "湍流之守+严寒之屏", sets: "星月齐音+复奏之章" },
      { dungeons: "急炽之御+丘薮之陲", sets: "陷阵勇志+行旅磨锋" },
    ]);
  });

  it("keeps each set's top and bottom dungeon inside the same pair", () => {
    for (const set of EQUIPMENT_SETS) {
      const topPair = pairOfDungeon(set.topDungeon);
      const bottomPair = pairOfDungeon(set.bottomDungeon);
      expect(topPair, set.name).toBeTruthy();
      expect(bottomPair, set.name).toBeTruthy();
      expect(topPair?.id, set.name).toBe(bottomPair?.id);
      expect(set.topDungeon, set.name).not.toBe(set.bottomDungeon);
    }
  });

  it("gives every dungeon a unique in-game alias and a pair", () => {
    const aliases = EQUIPMENT_DUNGEONS.map((d) => d.alias);
    expect(new Set(aliases).size).toBe(aliases.length);
    for (const dungeon of EQUIPMENT_DUNGEONS) {
      expect(dungeon.alias.trim().length, dungeon.name).toBeGreaterThan(0);
      expect(pairOfDungeon(dungeon.name)?.dungeons, dungeon.name).toContain(dungeon.name);
    }
  });

  it("maps every weapon and every set to a packaged icon", () => {
    for (const weapon of EQUIPMENT_WEAPONS) {
      expect(weaponIconPath(weapon)).toMatch(
        /^\/equipment-assets\/weapons\/[a-z0-9_-]+\.png$/,
      );
    }
    for (const set of EQUIPMENT_SETS) {
      expect(setIconPath(set)).toMatch(/^\/equipment-assets\/sets\/[a-z0-9_-]+\.png$/);
    }
    // 16 把去重武器各自有图（同名武器跨副本复用同一张图）
    expect(new Set(EQUIPMENT_WEAPONS.map(weaponIconPath)).size).toBe(16);
    expect(new Set(EQUIPMENT_SETS.map(setIconPath)).size).toBe(EQUIPMENT_SETS.length);
  });

  it("keeps weapon stats and skill columns well formed", () => {
    const allowedElements = new Set([
      "地",
      "水",
      "火",
      "风",
      "冰",
      "雷",
      "木",
      "光",
      "暗",
      "无",
    ]);
    const allowedSubStats = new Set(["超限强度", "攻击", "能量回复增幅"]);
    for (const weapon of EQUIPMENT_WEAPONS) {
      expect(allowedElements.has(weapon.element), weapon.name).toBe(true);
      expect(allowedSubStats.has(weapon.subStat), weapon.name).toBe(true);
      expect(weapon.skills.length, weapon.name).toBeGreaterThanOrEqual(2);
      expect(weapon.skills.length, weapon.name).toBeLessThanOrEqual(5);
    }
  });
});

import { equipmentIndex, slots } from "./equipmentIndex";

describe("equipment lookup", () => {
  const items = equipmentIndex();
  it("keeps all distinct equipment and known sources offline", () => {
    expect(new Set(items.map(i=>i.name)).size).toBe(96);
    expect(slots.map(s=>items.filter(i=>i.category===s).length)).toEqual([16,10,10,30,30]);
    expect(items.every(i=>i.rarity==="5星" && i.dungeons.length>0)).toBe(true);
    expect(equipmentIndex([{...items[0],id:"low",facets:{"稀有度":["4星"]}}])).toHaveLength(96);
    for (const i of items) {
      for (const d of i.dungeons) expect(EQUIPMENT_DUNGEONS.some(v=>v.name===d),d).toBe(true);
      for (const s of i.sets) expect(EQUIPMENT_SETS.some(v=>v.name===s),s).toBe(true);
    }
  });
  it("keeps individual ring drops and multiple sources on old cache rows",()=>{
    const row = items.find(i=>i.name==="乘风长行")!;
    const merged = equipmentIndex([{...row,equipmentDungeons:undefined}]).find(i=>i.id===row.id)!;
    expect(merged.sets).toEqual(["摧锋"]);
    expect(merged.dungeons).toEqual(["常青之庇"]);
    expect(merged.search).toContain("顺便采点草");
    expect(items.find(i=>i.name==="旷野烈阳")?.dungeons).toEqual(["苍雷之卫","湍流之守"]);
  });
  it("matches five-star armor and weapon tables",()=>{
    for(const s of EQUIPMENT_SETS) for (const [part,d] of [["上装",s.topDungeon],["下装",s.bottomDungeon]]) {
      expect(items.find(i=>i.category===part && i.rarity==="5星" && i.sets.includes(s.name))?.dungeons).toEqual([d]);
    }
    for(const w of EQUIPMENT_WEAPONS) expect(items.find(i=>i.name===w.name)?.dungeons,w.name).toContain(w.dungeon);
  });
});
