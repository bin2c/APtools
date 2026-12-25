import { describe, expect, it } from "vitest";
import {
  createQueueItem,
  describeQueueItemSummary,
  evaluateSchedule,
  normalizeScheduleTime,
} from "./taskQueueConfig";

describe("taskQueueConfig per-item independent params & 04:00 scheduler", () => {
  it("defaults successive route items to distinct maps (xysg then fls)", () => {
    const first = createQueueItem("route", []);
    const second = createQueueItem("route", [first]);

    expect(first.params?.routeId).toBe("hzr_xysg_part1,hzr_xysg_part2,hzr_xysg_part3");
    expect(second.params?.routeId).toBe("hzr_fls_part1,hzr_fls_part2,hzr_fls_part3");
    expect(describeQueueItemSummary(first)).toContain("新芽山谷");
    expect(describeQueueItemSummary(second)).toContain("弗利斯城邦");
  });

  it("defaults successive duel items to distinct regions (fls then xysg)", () => {
    const d1 = createQueueItem("duel", []);
    const d2 = createQueueItem("duel", [d1]);

    expect(d1.params?.duelRegion).toBe("fls");
    expect(d2.params?.duelRegion).toBe("xysg");
    expect(describeQueueItemSummary(d1)).toContain("弗利斯城邦");
    expect(describeQueueItemSummary(d2)).toContain("新芽山谷");
  });

  it("evaluates 04:05 daily schedule without misfiring midday or twice in one day", () => {
    expect(normalizeScheduleTime("4:5")).toBe("04:05");

    // 02:05 -> wait for today 04:05
    const before = evaluateSchedule("04:05", new Date(2026, 11, 25, 2, 5, 0), "");
    expect(before.shouldTriggerNow).toBe(false);
    expect(before.nextRunAt.getDate()).toBe(25);
    expect(before.nextRunAt.getHours()).toBe(4);
    expect(before.nextRunAt.getMinutes()).toBe(5);

    // 04:06 not yet triggered today -> fire now
    const onTime = evaluateSchedule("04:05", new Date(2026, 11, 25, 4, 6, 0), "");
    expect(onTime.shouldTriggerNow).toBe(true);
    expect(onTime.todayKey).toBe("2026-12-25");

    // 04:08 already triggered today -> schedule tomorrow 04:05
    const doneToday = evaluateSchedule("04:05", new Date(2026, 11, 25, 4, 8, 0), "2026-12-25");
    expect(doneToday.shouldTriggerNow).toBe(false);
    expect(doneToday.nextRunAt.getDate()).toBe(26);

    // 11:17 enabling schedule -> wait for tomorrow 04:05 (never misfire at noon)
    const midday = evaluateSchedule("04:05", new Date(2026, 11, 25, 11, 17, 0), "");
    expect(midday.shouldTriggerNow).toBe(false);
    expect(midday.nextRunAt.getDate()).toBe(26);
  });
});
