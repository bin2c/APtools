import { describe, expect, it } from "vitest";
import {
  createDefaultKiboRanchConfig,
  evaluateKiboDecision,
  getMaxStatRank,
  parseKiboRanchConfig,
  type KiboInspectSample,
} from "./kiboRanchRules";

function makeStats(
  hp: KiboInspectSample["stats"]["hp"],
  atk: KiboInspectSample["stats"]["atk"] = "B",
  def: KiboInspectSample["stats"]["def"] = "B",
  matk: KiboInspectSample["stats"]["matk"] = "B",
  mdef: KiboInspectSample["stats"]["mdef"] = "B",
  spd: KiboInspectSample["stats"]["spd"] = "B"
): KiboInspectSample["stats"] {
  return { hp, atk, def, matk, mdef, spd };
}

describe("kiboRanchRules", () => {
  it("computes max stat rank", () => {
    const stats = makeStats("A", "B", "C", "A", "D", "B");
    expect(getMaxStatRank(stats)).toBe("A");
    expect(getMaxStatRank(makeStats("S", "C", "C", "C", "C", "C"))).toBe("S");
  });

  it("keeps normal Kibo in place when no sort rule matches", () => {
    const config = createDefaultKiboRanchConfig();
    const normalKibo: KiboInspectSample = {
      name: "普通波",
      stats: makeStats("A", "B", "B", "C", "A", "B"),
      crown: "无冠",
      variant: "普通",
    };
    const res = evaluateKiboDecision(normalKibo, config);
    expect(res.action).toBe("keep");
    expect(res.maxRank).toBe("A");
  });

  it("sorts special variants into designated cabins", () => {
    const config = createDefaultKiboRanchConfig();
    const starKibo: KiboInspectSample = {
      name: "星彩波",
      stats: makeStats("C", "D", "D", "C", "D", "C"),
      crown: "无冠",
      variant: "星彩",
    };
    const decision = evaluateKiboDecision(starKibo, config);
    expect(decision.action).toBe("sort");
    expect(decision.targetCabin).toBe(1);
    expect(decision.targetCabinName).toBe("1号小屋");

    const shinyChromatic: KiboInspectSample = {
      name: "闪光异色波",
      stats: makeStats("A", "B", "C", "C", "C", "C"),
      crown: "银冠",
      variant: "闪光异色",
    };
    const decision2 = evaluateKiboDecision(shinyChromatic, config);
    expect(decision2.action).toBe("sort");
    expect(decision2.targetCabin).toBe(2);
  });

  it("parses persisted JSON safely and ignores legacy release fields", () => {
    const fallback = parseKiboRanchConfig("{broken-json");
    expect(fallback.sortRules.length).toBe(2);

    const parsed = parseKiboRanchConfig(
      JSON.stringify({
        priorityMode: "release_first",
        release: {
          enabled: true,
          statThreshold: "SS",
        },
        sortRules: [
          {
            id: "r1",
            enabled: true,
            variants: ["闪光星彩"],
            targetCabin: 99, // clamped to 80
          },
          {
            id: "r2",
            enabled: true,
            variants: ["闪光"],
            targetCabin: 45,
          },
        ],
        cabinNames: { "10": "VIP星彩屋", "80": "80号仓库" },
      })
    );
    expect(parsed.sortRules[0].targetCabin).toBe(80);
    expect(parsed.sortRules[1].targetCabin).toBe(45);
    expect(parsed.cabinNames[10]).toBe("VIP星彩屋");
    expect(parsed.cabinNames[80]).toBe("80号仓库");
  });

  it("treats 闪光 as strictly excluding 闪光星彩 and 闪光异色", () => {
    const config = {
      version: 1 as const,
      sortRules: [
        {
          id: "only-shiny",
          enabled: true,
          variants: ["闪光" as const],
          targetCabin: 12,
        },
      ],
      cabinNames: { 12: "12号小屋" },
    };

    const shinyOnly: KiboInspectSample = {
      name: "闪光菜鸡",
      stats: makeStats("B"),
      crown: "无冠",
      variant: "闪光",
    };
    const shinyStar: KiboInspectSample = {
      name: "闪光星彩木兜兜",
      stats: makeStats("C"),
      crown: "无冠",
      variant: "闪光星彩",
    };
    const shinyAlt: KiboInspectSample = {
      name: "闪光异色怯影之翼",
      stats: makeStats("S"),
      crown: "彩冠",
      variant: "闪光异色",
    };

    expect(evaluateKiboDecision(shinyOnly, config).action).toBe("sort");
    expect(evaluateKiboDecision(shinyOnly, config).targetCabin).toBe(12);
    expect(evaluateKiboDecision(shinyStar, config).action).toBe("keep");
    expect(evaluateKiboDecision(shinyAlt, config).action).toBe("keep");
  });
});
