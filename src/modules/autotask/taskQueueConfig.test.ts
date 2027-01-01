import { QUEUE_MODULE_MAP } from "./taskQueueConfig";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  createQueueItem,
  loadTaskQueueConfig,
  saveTaskQueueConfig,
  TASK_QUEUE_STORAGE_KEY,
  describeQueueItemSummary,
  evaluateSchedule,
  normalizeScheduleTime,
} from "./taskQueueConfig";

describe("taskQueueConfig per-item independent params & 04:00 scheduler", () => {
  it("defaults successive route items to distinct maps (xysg then fls)", () => {
    const first = createQueueItem("route", []);
    const second = createQueueItem("route", [first]);

    expect(first.params?.routeId).toBe("hzr_xysg_part1,hzr_xysg_part2,hzr_xysg_part3,hzr_xysg_part4");
    expect(second.params?.routeId).toBe("hzr_fls_part1,hzr_fls_part2,hzr_fls_part3,hzr_fls_part4");
    expect(describeQueueItemSummary(first)).toContain("新芽山谷");
    expect(describeQueueItemSummary(second)).toContain("弗利斯城邦");
  });

  it("excludes retired duel items from the queue registry", () => {
    expect("duel" in QUEUE_MODULE_MAP).toBe(false);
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

describe("empty queue persistence", () => {
  beforeEach(() => {
    const data = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => data.get(key) ?? null,
      setItem: (key: string, value: string) => data.set(key, value),
    });
  });
  afterEach(() => { vi.unstubAllGlobals(); });

  function routes() {
    const first = createQueueItem("route");
    return [first, createQueueItem("route", [first])];
  }

  it("starts empty and never seeds routes on missing or invalid data", () => {
    expect(loadTaskQueueConfig().items).toEqual([]);
    for (const raw of ["{", "{}", '{"items":null}']) {
      localStorage.setItem(TASK_QUEUE_STORAGE_KEY, raw);
      expect(loadTaskQueueConfig().items).toEqual([]);
    }
  });

  it("keeps manual routes on reload and stays empty after removing the last item", () => {
    const items = routes();
    saveTaskQueueConfig({ ...loadTaskQueueConfig(), items });
    expect(loadTaskQueueConfig().items).toEqual(items);
    saveTaskQueueConfig({ ...loadTaskQueueConfig(), items: [] });
    expect(loadTaskQueueConfig().items).toEqual([]);
    expect(loadTaskQueueConfig().items).toEqual([]);
  });

  it("recognizes only the untouched legacy pair and preserves unrelated settings", () => {
    const items = routes();
    items[0].uid = "init-route-xysg";
    items[1].uid = "init-route-fls";
    const cfg = { ...loadTaskQueueConfig(), items, scheduleTime: "07:30" };
    saveTaskQueueConfig(cfg);
    expect(loadTaskQueueConfig()).toEqual({ ...cfg, items: [] });
    for (const custom of [[...items].reverse(), [...items, createQueueItem("dispatch")],
      [{ ...items[0], params: { ...items[0].params, rounds: 2 } }, items[1]]]) {
      saveTaskQueueConfig({ ...cfg, items: custom });
      expect(loadTaskQueueConfig().items).toEqual(custom);
    }
  });
});
