import type { StarCalendarDayEntry, StarCalendarSnapshot } from "@/types/app";

export type StarSnapshotSourceKind = "shiny" | "route" | "other";

export interface StarDaySnapshotBreakdown {
  total: number;
  routeCount: number;
  shinyCount: number;
  otherCount: number;
}

export function classifyStarSnapshotSource(routeName: string): StarSnapshotSourceKind {
  const raw = String(routeName || "").trim();
  const low = raw.toLowerCase();
  if (
    raw.includes("刷闪") ||
    raw.includes("灭族") ||
    low.includes("shiny")
  ) {
    return "shiny";
  }
  if (
    raw.includes("扫图") ||
    raw.includes("跑图") ||
    raw.includes("路线") ||
    raw.includes("全图") ||
    raw.includes("新芽") ||
    raw.includes("弗利斯") ||
    low.includes("route") ||
    low.includes("hzr_")
  ) {
    return "route";
  }
  return "other";
}

export function formatStarSnapshotNote(routeName: string): {
  kind: StarSnapshotSourceKind;
  badge: string;
  note: string;
} {
  const kind = classifyStarSnapshotSource(routeName);
  const cleaned = String(routeName || "")
    .replace(/^\[(?:刷闪完成|扫图)\]\s*/g, "")
    .trim();
  if (kind === "shiny") {
    return {
      kind,
      badge: "刷闪完成",
      note: cleaned ? `刷闪完成 · ${cleaned}` : "刷闪完成",
    };
  }
  if (kind === "route") {
    return {
      kind,
      badge: "扫图",
      note: cleaned ? `扫图 · ${cleaned}` : "扫图发现",
    };
  }
  return {
    kind,
    badge: "自动记录",
    note: cleaned || "自动任务",
  };
}

export function summarizeSnapshotsByDay(
  snapshots: readonly StarCalendarSnapshot[],
): Record<string, StarDaySnapshotBreakdown> {
  const map: Record<string, StarDaySnapshotBreakdown> = {};
  for (const snap of snapshots) {
    const cur = map[snap.gameDay] ?? {
      total: 0,
      routeCount: 0,
      shinyCount: 0,
      otherCount: 0,
    };
    cur.total += 1;
    const kind = classifyStarSnapshotSource(snap.routeName);
    if (kind === "shiny") cur.shinyCount += 1;
    else if (kind === "route") cur.routeCount += 1;
    else cur.otherCount += 1;
    map[snap.gameDay] = cur;
  }
  return map;
}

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

const REGION_NAME_ZH: Record<string, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯",
  xll: "夏露露村",
  manual: "手动记录",
};

function csvCell(value: string | number): string {
  const text = String(value ?? "");
  if (/[",\r\n]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

/** 导出 CSV 文本（含 UTF-8 BOM，方便 Excel 直接打开查看每日抓取次数与汇总） */
export function buildStarCalendarCsv(
  entries: readonly StarCalendarDayEntry[],
  snapshotCountByDay?: Record<string, number>,
): string {
  const header = "游戏日,星期,抓取/发现总数,监控自动计数,手动记录数,星彩快照数,最近发现区域,最近更新时间";
  let sumTotal = 0;
  let sumAuto = 0;
  let sumManual = 0;
  let sumSnaps = 0;

  const rows = entries.map((e) => {
    const weekday = formatWeekdayZh(e.gameDay);
    const snapCount = snapshotCountByDay?.[e.gameDay] ?? 0;
    const rawRegion = (e.lastRegion ?? "").trim();
    const region = REGION_NAME_ZH[rawRegion] ?? rawRegion;
    const updated = (e.lastDetectedAt ?? "").replace("T", " ").replace(/Z$/, "");
    sumTotal += e.count;
    sumAuto += e.autoCount;
    sumManual += e.manualCount;
    sumSnaps += snapCount;
    return [
      e.gameDay,
      weekday,
      e.count,
      e.autoCount,
      e.manualCount,
      snapCount,
      region,
      updated,
    ]
      .map(csvCell)
      .join(",");
  });

  if (entries.length > 0) {
    rows.push(
      ["合计", `共 ${entries.length} 天`, sumTotal, sumAuto, sumManual, sumSnaps, "", ""]
        .map(csvCell)
        .join(","),
    );
  }
  return "\uFEFF" + [header, ...rows].join("\r\n");
}
