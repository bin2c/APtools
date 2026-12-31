import { beforeEach, describe, expect, it } from "vitest";
import {
  buildTaskSummaryReport,
  compareAndRecordRouteDuration,
  formatDurationZh,
  formatRouteOptimizationSummary,
} from "./childSessionAutoExit";

const memoryStorage = new Map<string, string>();
Object.defineProperty(globalThis, "localStorage", {
  value: {
    getItem: (k: string) => memoryStorage.get(k) ?? null,
    setItem: (k: string, v: string) => {
      memoryStorage.set(k, String(v));
    },
    removeItem: (k: string) => {
      memoryStorage.delete(k);
    },
    clear: () => {
      memoryStorage.clear();
    },
  },
  configurable: true,
});

describe("childSessionAutoExit & route summary reporting", () => {
  beforeEach(() => {
    memoryStorage.clear();
  });

  it("formats durations cleanly in Chinese", () => {
    expect(formatDurationZh(42_000)).toBe("42秒");
    expect(formatDurationZh(195_000)).toBe("3分15秒");
    expect(formatDurationZh(3_725_000)).toBe("1小时2分5秒");
  });

  it("compares route run durations against previous completed run and reports time saved", () => {
    const first = compareAndRecordRouteDuration("route:hzr_xysg", 900_000, true);
    expect(first.previousElapsedMs).toBeNull();
    expect(first.summaryText).toContain("首次记录耗时基准");

    const faster = compareAndRecordRouteDuration("route:hzr_xysg", 828_000, true);
    expect(faster.deltaMs).toBe(72_000);
    expect(faster.summaryText).toContain("比上次缩短 1分12秒");
    expect(faster.summaryText).toContain("上次 15分0秒");

    const slower = compareAndRecordRouteDuration("route:hzr_xysg", 853_000, false);
    expect(slower.deltaMs).toBe(-25_000);
    expect(slower.summaryText).toContain("比上次多用 25秒");
  });

  it("formats route optimization patches and complete summary report", () => {
    const opt = formatRouteOptimizationSummary([
      {
        routeName: "新芽山谷路线1",
        segmentPos: 0,
        entryLocal: 34,
        exitLocal: 41,
        loopsRemoved: 2,
        climbSec: 0.9,
      },
      {
        routeName: "新芽山谷路线3",
        segmentPos: 2,
        entryLocal: 12,
        exitLocal: 17,
        loopsRemoved: 1,
      },
    ]);
    expect(opt).toContain("共优化 2 处");
    expect(opt).toContain("第1段路点34→41");
    expect(opt).toContain("消除2处绕圈");
    expect(opt).toContain("补充预爬升0.9s");

    const report = buildTaskSummaryReport(
      {
        taskName: "自动任务队列",
        actualRun: "计划 3 项，实际运行 3 项，完成 2 项",
        completedItems: ["自动跑图", "刷地图 Boss"],
        incompleteItems: ["奇波对决（超时）"],
        elapsedMs: 754_000,
        durationCompareText: "比上次缩短 1分12秒",
        routeOptimizationText: opt,
      },
      "子会话 #14",
    );
    expect(report).toContain("【任务完成总结】自动任务队列（子会话 #14）");
    expect(report).toContain("实际运行：计划 3 项，实际运行 3 项，完成 2 项");
    expect(report).toContain("已完成：自动跑图、刷地图 Boss");
    expect(report).toContain("未完成：奇波对决（超时）");
    expect(report).toContain("总用时：12分34秒（比上次缩短 1分12秒）");
    expect(report).toContain("路线优化：共优化 2 处");
  });
});
