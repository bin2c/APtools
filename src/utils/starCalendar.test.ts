import { describe, expect, it } from "vitest";
import type { StarCalendarDayEntry } from "@/types/app";
import {
  buildStarCalendarCsv,
  extractAvailableMonths,
  formatWeekdayZh,
  sortStarCalendarDays,
  summarizeStarCalendar,
} from "./starCalendar";

const SAMPLE_DAYS: StarCalendarDayEntry[] = [
  {
    gameDay: "2026-12-08",
    count: 2,
    autoCount: 1,
    manualCount: 1,
    lastRegion: "xysg",
    lastDetectedAt: "2026-12-08T15:20:00",
  },
  {
    gameDay: "2026-12-10",
    count: 5,
    autoCount: 5,
    manualCount: 0,
    lastRegion: "fls",
    lastDetectedAt: "2026-12-10T21:10:00",
  },
  {
    gameDay: "2026-11-30",
    count: 5,
    autoCount: 0,
    manualCount: 5,
    lastRegion: "manual",
    lastDetectedAt: "2026-11-30T19:00:00",
  },
  {
    gameDay: "2026-12-01",
    count: 1,
    autoCount: 1,
    manualCount: 0,
    lastRegion: "xysg",
    lastDetectedAt: "2026-12-01T10:00:00",
  },
];

describe("starCalendar helpers", () => {
  it("sorts by date descending and ascending", () => {
    expect(
      sortStarCalendarDays(SAMPLE_DAYS, "date_desc").map((d) => d.gameDay)
    ).toEqual(["2026-12-10", "2026-12-08", "2026-12-01", "2026-11-30"]);

    expect(
      sortStarCalendarDays(SAMPLE_DAYS, "date_asc").map((d) => d.gameDay)
    ).toEqual(["2026-11-30", "2026-12-01", "2026-12-08", "2026-12-10"]);
  });

  it("sorts by discovery count descending and ascending with date tiebreaker", () => {
    const desc = sortStarCalendarDays(SAMPLE_DAYS, "count_desc");
    expect(desc.map((d) => `${d.gameDay}:${d.count}`)).toEqual([
      "2026-12-10:5",
      "2026-11-30:5",
      "2026-12-08:2",
      "2026-12-01:1",
    ]);

    const asc = sortStarCalendarDays(SAMPLE_DAYS, "count_asc");
    expect(asc.map((d) => `${d.gameDay}:${d.count}`)).toEqual([
      "2026-12-01:1",
      "2026-12-08:2",
      "2026-12-10:5",
      "2026-11-30:5",
    ]);
  });

  it("summarizes today, 7d, current month, total, and peak day", () => {
    const summary = summarizeStarCalendar(SAMPLE_DAYS, "2026-12-10");
    expect(summary.todayCount).toBe(5);
    expect(summary.last7DaysCount).toBe(7); // 12-08 (2) + 12-10 (5)
    expect(summary.thisMonthCount).toBe(8); // 12-01 (1) + 12-08 (2) + 12-10 (5)
    expect(summary.totalCount).toBe(13);
    expect(summary.recordedDays).toBe(4);
    expect(summary.bestDay).toEqual({ gameDay: "2026-12-10", count: 5 });
  });

  it("extracts months, formats weekdays, and builds CSV", () => {
    expect(extractAvailableMonths(SAMPLE_DAYS)).toEqual(["2026-12", "2026-11"]);
    expect(formatWeekdayZh("2026-12-10")).toBe("周四");
    const csv = buildStarCalendarCsv(sortStarCalendarDays(SAMPLE_DAYS, "date_desc"));
    expect(csv).toContain("游戏日,星期,发现总数");
    expect(csv).toContain("2026-12-10,周四,5,5,0,fls");
  });
});
