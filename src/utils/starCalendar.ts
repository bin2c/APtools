import type { StarCalendarDayEntry } from "@/types/app";

export type StarCalendarSortKey =
  | "date_desc"
  | "date_asc"
  | "count_desc"
  | "count_asc";

export interface StarCalendarSummary {
  todayCount: number;
  last7DaysCount: number;
  thisMonthCount: number;
  totalCount: number;
  recordedDays: number;
  bestDay: { gameDay: string; count: number } | null;
}

/**
 * 按用户选择的排序方式对星彩日历记录进行排序：
 * - date_desc / date_asc: 按游戏日（YYYY-MM-DD）倒序或正序
 * - count_desc / count_asc: 按当日发现总数从多到少或从少到多（相同时按日期倒序）
 */
export function sortStarCalendarDays(
  entries: readonly StarCalendarDayEntry[],
  sortBy: StarCalendarSortKey
): StarCalendarDayEntry[] {
  const copy = [...entries];
  copy.sort((a, b) => {
    if (sortBy === "date_desc") {
      return b.gameDay.localeCompare(a.gameDay);
    }
    if (sortBy === "date_asc") {
      return a.gameDay.localeCompare(b.gameDay);
    }
    if (sortBy === "count_desc") {
      if (b.count !== a.count) return b.count - a.count;
      return b.gameDay.localeCompare(a.gameDay);
    }
    // count_asc
    if (a.count !== b.count) return a.count - b.count;
    return b.gameDay.localeCompare(a.gameDay);
  });
  return copy;
}

/** 提取全部出现过的月份（YYYY-MM），按倒序排列 */
export function extractAvailableMonths(
  entries: readonly StarCalendarDayEntry[]
): string[] {
  const months = new Set<string>();
  for (const item of entries) {
    if (item.gameDay.length >= 7) {
      months.add(item.gameDay.slice(0, 7));
    }
  }
  return Array.from(months).sort((a, b) => b.localeCompare(a));
}

/** 计算给定游戏日（YYYY-MM-DD）前后偏移若干天的日期串 */
function shiftYmd(ymd: string, deltaDays: number): string {
  const [y, m, d] = ymd.split("-").map(Number);
  const dt = new Date(Date.UTC(y || 2026, (m || 1) - 1, d || 1));
  dt.setUTCDate(dt.getUTCDate() + deltaDays);
  const yy = dt.getUTCFullYear();
  const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(dt.getUTCDate()).padStart(2, "0");
  return `${yy}-${mm}-${dd}`;
}

/** 汇总今日、近 7 天、本月、历史累计与单日最高记录 */
export function summarizeStarCalendar(
  entries: readonly StarCalendarDayEntry[],
  todayGameDay: string
): StarCalendarSummary {
  const sevenDaysAgo = shiftYmd(todayGameDay, -6);
  const currentMonth = todayGameDay.slice(0, 7);

  let todayCount = 0;
  let last7DaysCount = 0;
  let thisMonthCount = 0;
  let totalCount = 0;
  let bestDay: { gameDay: string; count: number } | null = null;

  for (const item of entries) {
    totalCount += item.count;
    if (item.gameDay === todayGameDay) {
      todayCount = item.count;
    }
    if (item.gameDay >= sevenDaysAgo && item.gameDay <= todayGameDay) {
      last7DaysCount += item.count;
    }
    if (item.gameDay.startsWith(currentMonth)) {
      thisMonthCount += item.count;
    }
    if (
      item.count > 0 &&
      (!bestDay ||
        item.count > bestDay.count ||
        (item.count === bestDay.count && item.gameDay > bestDay.gameDay))
    ) {
      bestDay = { gameDay: item.gameDay, count: item.count };
    }
  }

  return {
    todayCount,
    last7DaysCount,
    thisMonthCount,
    totalCount,
    recordedDays: entries.length,
    bestDay,
  };
}

/** 格式化游戏日为中文星期标签，例如 "周三" */
export function formatWeekdayZh(gameDay: string): string {
  const [y, m, d] = gameDay.split("-").map(Number);
  if (!y || !m || !d) return "";
  const dt = new Date(Date.UTC(y, m - 1, d));
  const names = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  return names[dt.getUTCDay()] ?? "";
}

/** 导出 CSV 文本（含 UTF-8 BOM 方便 Excel 直接打开） */
export function buildStarCalendarCsv(
  entries: readonly StarCalendarDayEntry[]
): string {
  const header = "游戏日,星期,发现总数,监控自动计数,手动记录数,最近发现区域,最近更新时间";
  const rows = entries.map((e) => {
    const weekday = formatWeekdayZh(e.gameDay);
    const region = (e.lastRegion ?? "").replace(/,/g, " ");
    const updated = (e.lastDetectedAt ?? "").replace(/,/g, " ");
    return `${e.gameDay},${weekday},${e.count},${e.autoCount},${e.manualCount},${region},${updated}`;
  });
  return "\uFEFF" + [header, ...rows].join("\n");
}
