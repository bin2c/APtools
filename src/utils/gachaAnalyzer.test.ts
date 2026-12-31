import { describe, expect, it } from "vitest";
import {
  analyzeGachaRecords,
  evaluateGachaLuckTitle,
  exportGachaPortableJson,
  parseGachaImportJson,
} from "./gachaAnalyzer";

describe("gachaAnalyzer (lsxy-gacha & UIGF dual compatibility)", () => {
  it("keeps two identical OCR golds at draws 1 and 8 through export and import", () => {
    const records = Array.from({ length: 10 }, (_, i) => {
      const gold = i === 0 || i === 7;
      const itemId = gold ? 104001 : 10000 + i;
      return { uid: "test", recordId: `ocr-1-1797481380-${itemId}`, rewardIndex: i === 7 ? 1 : 0,
        gachaType: 1, poolId: 1001, poolName: "弦定观测", itemType: gold ? 1 : 9,
        itemId, itemName: gold ? "源千代" : "材料", stars: gold ? 5 : 3, source: "ocr-scan",
        pulledAtUnix: 1797481380, displayTimeUtc8: "2026-12-17T12:23:00+08:00" };
    });
    const restored = parseGachaImportJson(exportGachaPortableJson("test", records)).records;
    for (const rows of [records, restored]) {
      const pool = analyzeGachaRecords(rows).pools.find(p => p.category.code === 1)!;
      expect(pool.fiveStarHistory.map(f => f.pityUsed)).toEqual([1, 7]);
      expect(pool.currentPity).toBe(2);
    }
  });

  it("parses lsxy-gacha records, preserves ten-pull order, and computes exact pity", () => {
    const sample = JSON.stringify({
      format: "lsxy-gacha",
      schema_version: 1,
      account: { uid: "14156901709" },
      records: [
        {
          record_id: "100",
          reward_index: 0,
          gacha_type: 1,
          pool_id: 1001,
          pool_name: "桃笺为契",
          item_type: 9,
          item_id: 10034,
          name: "五谷丰登",
          stars: 3,
          gacha_time_raw: "1795711862",
          display_time_utc8: "2026-11-27T00:51:02+08:00",
        },
        {
          record_id: "100",
          reward_index: 1,
          gacha_type: 1,
          pool_id: 1001,
          pool_name: "桃笺为契",
          item_type: 1,
          item_id: 101008,
          name: "佩佩",
          stars: 5,
          gacha_time_raw: "1795711862",
          display_time_utc8: "2026-11-27T00:51:02+08:00",
        },
        {
          record_id: "101",
          reward_index: 0,
          gacha_type: 1,
          pool_id: 1001,
          pool_name: "桃笺为契",
          item_type: 1,
          item_id: 102001,
          name: "莉莉",
          stars: 4,
          gacha_time_raw: "1795712000",
          display_time_utc8: "2026-11-27T00:53:20+08:00",
        },
        {
          record_id: "200",
          reward_index: 0,
          gacha_type: 9,
          pool_id: 9001,
          pool_name: "恒常观测",
          item_type: 1,
          item_id: 103002,
          name: "红宝石",
          stars: 5,
          gacha_time_raw: "1795666139",
          display_time_utc8: "2026-11-26T12:08:59+08:00",
        },
      ],
    });

    const parsed = parseGachaImportJson(sample);
    expect(parsed.uid).toBe("14156901709");
    expect(parsed.records).toHaveLength(4);

    const analysis = analyzeGachaRecords(parsed.records);
    expect(analysis.totalPulls).toBe(4);
    expect(analysis.fiveStarCount).toBe(2);
    expect(analysis.fourStarCount).toBe(1);
    expect(analysis.threeStarCount).toBe(1);

    const cat1 = analysis.pools.find((p) => p.category.code === 1)!;
    expect(cat1.totalPulls).toBe(3);
    expect(cat1.fiveStarHistory[0].itemName).toBe("佩佩");
    expect(cat1.fiveStarHistory[0].pityUsed).toBe(2);
    expect(cat1.currentPity).toBe(1);
    expect(cat1.remainingToHardPity).toBe(89);

    const cat9 = analysis.pools.find((p) => p.category.code === 9)!;
    expect(cat9.fiveStarHistory[0].itemName).toBe("红宝石");
    expect(cat9.fiveStarHistory[0].pityUsed).toBe(1);
    expect(cat9.currentPity).toBe(0);
  });

  it("parses UIGF list format and round-trips portable export", () => {
    const uigf = JSON.stringify({
      info: { uid: "998877" },
      list: [
        {
          id: "90001",
          gacha_type: "2",
          item_type: "灵子",
          item_id: "10021",
          name: "修行中",
          rank_type: "5",
          time: "2026-12-01 12:00:00",
        },
      ],
    });

    const parsed = parseGachaImportJson(uigf);
    expect(parsed.uid).toBe("998877");
    expect(parsed.records[0].stars).toBe(5);
    expect(parsed.records[0].itemType).toBe(9);

    const exported = exportGachaPortableJson(parsed.uid, parsed.records);
    const reparsed = parseGachaImportJson(exported);
    expect(reparsed.records).toHaveLength(1);
    expect(reparsed.records[0].itemName).toBe("修行中");

    // Regression: space-separated timestamp that already includes timezone offset must not double-append +08:00
    const withTz = JSON.stringify({
      info: { uid: "998877" },
      list: [
        {
          id: "90002",
          gacha_type: "2",
          item_type: "灵子",
          item_id: "10021",
          name: "修行中",
          rank_type: "5",
          time: "2026-12-01 12:00:00+08:00",
        },
      ],
    });
    const parsedTz = parseGachaImportJson(withTz);
    expect(parsedTz.records[0].pulledAtUnix).toBe(Math.floor(Date.parse("2026-12-01T12:00:00+08:00") / 1000));
  });

  it("evaluates expected pity and luck titles accurately across tiers", () => {
    const expected = 58.3;
    expect(evaluateGachaLuckTitle(24, expected).title).toBe("究极欧皇");
    expect(evaluateGachaLuckTitle(35, expected).title).toBe("大欧皇");
    expect(evaluateGachaLuckTitle(48, expected).title).toBe("欧皇");
    expect(evaluateGachaLuckTitle(58, expected).title).toBe("稳健旅者");
    expect(evaluateGachaLuckTitle(65, expected).title).toBe("略非旅者");
    expect(evaluateGachaLuckTitle(70, expected).title).toBe("非酋");
    expect(evaluateGachaLuckTitle(78, expected).title).toBe("大非酋");
    expect(evaluateGachaLuckTitle(null, expected, 78, 90).title).toBe("蓄力待爆");
  });

  it("uses 90-pull hard pity and 58.3 expected pity for standard and limited pools", () => {
    const analysis = analyzeGachaRecords([]);
    for (const pool of analysis.pools) {
      if (pool.category.code !== 8) {
        expect(pool.category.pityLimit).toBe(90);
        expect(pool.expectedFiveStarPity).toBe(58.3);
      } else {
        expect(pool.category.pityLimit).toBe(50);
      }
    }
    expect(analysis.overallExpectedFiveStarPity).toBe(58.3);
    expect(analysis.overallExpectedFiveStarCount).toBe(0);
  });

  it("parses UIGF v4 azur_promilia[], sanitizes non-numeric/overflow IDs to valid i32, and maps pool aliases", () => {
    const uigfV4 = JSON.stringify({
      info: { export_app: "ToolX", version: "v4.0" },
      azur_promilia: [
        {
          uid: "14156901709",
          timezone: 8,
          list: [
            {
              id: "1999999999999999",
              uigf_gacha_type: "301",
              pool_id: "9999999999999",
              item_id: "char_peipei",
              item_type: "角色",
              name: "佩佩",
              rank_type: "SSR",
              time: "2026-12-30 18:00:00",
            },
            {
              id: "1999999999999998",
              gacha_type: "灵子常驻",
              item_id: "",
              item_type: "灵子",
              name: "星光回声",
              rank_type: "4星",
              time: "2026-12-30 18:00:01",
            },
          ],
        },
      ],
    });

    const parsed = parseGachaImportJson(uigfV4);
    expect(parsed.uid).toBe("14156901709");
    expect(parsed.records).toHaveLength(2);
    expect(parsed.records[0].gachaType).toBe(1);
    expect(parsed.records[0].stars).toBe(5);
    expect(parsed.records[0].itemId).toBe(0); // Safe i32, never NaN!
    expect(parsed.records[0].poolId).toBeLessThanOrEqual(2147483647);
    expect(parsed.records[1].gachaType).toBe(10);
    expect(parsed.records[1].stars).toBe(4);
    expect(analyzeGachaRecords(parsed.records).totalPulls).toBe(2);

    // Also supports raw top-level array and { data: { list: [...] } } envelope
    const rawArr = parseGachaImportJson(
      JSON.stringify([{ name: "红宝石", stars: 5, poolName: "角色常驻", time: "2026-12-31 10:00:00" }]),
    );
    expect(rawArr.records).toHaveLength(1);
    expect(rawArr.records[0].gachaType).toBe(9);
  });
});
