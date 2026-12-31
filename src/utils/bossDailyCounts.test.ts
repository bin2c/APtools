import { describe, expect, it } from "vitest";
import {
  getBossGameDay,
  resolveBossDailyCount,
  resolveVerifiedBossDailyCount,
  summarizeVerifiedBossDailyCounts,
} from "./bossDailyCounts";

describe("bossDailyCounts", () => {
  it("computes game day with 04:00 reset boundary", () => {
    expect(getBossGameDay(new Date(2026, 11, 30, 3, 59, 0))).toBe("2026-12-29");
    expect(getBossGameDay(new Date(2026, 11, 30, 4, 0, 0))).toBe("2026-12-30");
  });

  it("defaults every Boss to 5/5 when no record or stale gameDay", () => {
    const now = new Date(2026, 11, 30, 10, 0, 0);
    expect(resolveBossDailyCount(null, "阿玛尔蒂亚", now)).toEqual({
      remaining: 5,
      limit: 5,
      verified: false,
    });
    expect(
      resolveBossDailyCount(
        {
          gameDay: "2026-12-29",
          bosses: { 阿玛尔蒂亚: { remaining: 0, limit: 5, verified: true } },
        },
        "阿玛尔蒂亚",
        now,
      ),
    ).toEqual({
      remaining: 5,
      limit: 5,
      verified: false,
    });
  });

  it("resolves verified counts and mythical boss aliases for current game day", () => {
    const now = new Date(2026, 11, 30, 10, 0, 0);
    const payload = {
      gameDay: "2026-12-30",
      bosses: {
        阿玛尔蒂亚: { remaining: 1, limit: 5, verified: true, updatedAt: "2026-12-30T09:15:00" },
        "幻域兽·柯瑞夏": { remaining: 0, limit: 5, verified: true },
      },
    };
    expect(resolveBossDailyCount(payload, "阿玛尔蒂亚", now)).toMatchObject({
      remaining: 1,
      limit: 5,
      verified: true,
    });
    expect(resolveBossDailyCount(payload, "柯瑞夏", now)).toMatchObject({
      remaining: 0,
      limit: 5,
      verified: true,
    });
  });

  it("hides unverified entries (missing, stale, or estimate-only) and only summarizes verified bosses", () => {
    const now = new Date(2026, 11, 30, 10, 0, 0);
    expect(resolveVerifiedBossDailyCount(null, "阿玛尔蒂亚", now)).toBeNull();

    const payload = {
      gameDay: "2026-12-30",
      bosses: {
        阿玛尔蒂亚: { remaining: 2, limit: 5, verified: true, source: "pre_fight" },
        柯瑞夏: { remaining: 3, limit: 5, verified: false, source: "kill_estimate" },
        雷冠牦: { remaining: 5, limit: 5, verified: true, source: "pre_fight" },
      },
    };
    expect(resolveVerifiedBossDailyCount(payload, "阿玛尔蒂亚", now)).toMatchObject({
      remaining: 2,
      limit: 5,
      verified: true,
    });
    expect(resolveVerifiedBossDailyCount(payload, "柯瑞夏", now)).toBeNull();
    expect(resolveVerifiedBossDailyCount(payload, "钻山蜥", now)).toBeNull();

    expect(
      summarizeVerifiedBossDailyCounts(payload, ["阿玛尔蒂亚", "柯瑞夏", "雷冠牦", "钻山蜥"], now),
    ).toEqual({
      verifiedCount: 2,
      totalCount: 4,
      remaining: 7,
      limit: 10,
    });

    expect(
      summarizeVerifiedBossDailyCounts(null, ["阿玛尔蒂亚", "柯瑞夏"], now),
    ).toEqual({
      verifiedCount: 0,
      totalCount: 2,
      remaining: 0,
      limit: 0,
    });
  });
});
