import { describe, expect, it } from "vitest";
import {
  formatDurationHms,
  getGameDayBjt,
  getGameWeekBjt,
  getMsUntilNextDailyResetBjt,
  isWithinQuietHours,
  projectStamina,
  tileIndexToCanvasOrigin,
} from "./gameTime";

describe("gameTime & domain coordinate helpers", () => {
  it("uses 04:00 UTC+8 as daily reset boundary", () => {
    // 2026-12-09 03:59:00 UTC+8 => still 2026-12-08 game day
    const beforeReset = Date.parse("2026-12-09T03:59:00+08:00");
    expect(getGameDayBjt(beforeReset)).toBe("2026-12-08");
    expect(getMsUntilNextDailyResetBjt(beforeReset)).toBe(60 * 1000);

    // 2026-12-09 04:00:00 UTC+8 => switches to 2026-12-09
    const atReset = Date.parse("2026-12-09T04:00:00+08:00");
    expect(getGameDayBjt(atReset)).toBe("2026-12-09");
  });

  it("projects stamina recovery accurately without drift", () => {
    const anchor = Date.parse("2026-12-09T10:00:00Z");
    const later = anchor + 19 * 60 * 1000; // +19 min, regen=6 min -> +3 pts, 5 min to next
    const res = projectStamina(100, 240, 360, anchor, later);
    expect(res.current).toBe(103);
    expect(res.isFull).toBe(false);
    expect(res.secondsToNextPoint).toBe(300);
    expect(res.secondsToFull).toBe(300 + 136 * 360);
  });

  it("caps stamina at max value", () => {
    const anchor = Date.parse("2026-12-09T10:00:00Z");
    const later = anchor + 48 * 3600 * 1000;
    const res = projectStamina(120, 240, 360, anchor, later);
    expect(res.current).toBe(240);
    expect(res.isFull).toBe(true);
    expect(res.secondsToFull).toBe(0);
  });

  it("maps tile indices to 8192x8192 canvas coordinates matching ShinyHelper", () => {
    expect(tileIndexToCanvasOrigin(-16, -16)).toEqual({ x: 0, y: 0 });
    expect(tileIndexToCanvasOrigin(0, 0)).toEqual({ x: 4096, y: 4096 });
    expect(tileIndexToCanvasOrigin(15, 15)).toEqual({ x: 7936, y: 7936 });
  });

  it("formats durations in HH:MM:SS", () => {
    expect(formatDurationHms(3661)).toBe("01:01:01");
    expect(formatDurationHms(0)).toBe("00:00:00");
  });

  it("computes weekly reset keys at Monday 04:00 UTC+8 and quiet hours across midnight", () => {
    const sundayNight = Date.parse("2026-12-07T03:30:00+08:00"); // Monday 03:30 -> still previous week
    const mondayMorning = Date.parse("2026-12-07T04:05:00+08:00"); // Monday 04:05 -> new week
    expect(getGameWeekBjt(sundayNight)).not.toBe(getGameWeekBjt(mondayMorning));

    // Regression: 2027-01-01 is Friday; Monday 2027-01-04 04:00:01+08:00 must be 2027-W01, not W02
    expect(getGameWeekBjt(Date.parse("2027-01-04T04:00:01+08:00"))).toBe("2027-W01");
    expect(getGameWeekBjt(Date.parse("2027-01-11T04:00:01+08:00"))).toBe("2027-W02");

    expect(isWithinQuietHours(new Date(2026, 11, 9, 2, 30), "23:00", "07:00")).toBe(true);
    expect(isWithinQuietHours(new Date(2026, 11, 9, 14, 0), "23:00", "07:00")).toBe(false);
  });
});
