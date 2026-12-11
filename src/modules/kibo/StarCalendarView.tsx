import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  CalendarDays,
  Download,
  Minus,
  Plus,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import type { StarCalendarDayEntry } from "@/types/app";
import { nativeBridge } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";
import { getGameDayBjt } from "@/utils/gameTime";
import {
  buildStarCalendarCsv,
  extractAvailableMonths,
  formatWeekdayZh,
  sortStarCalendarDays,
  summarizeStarCalendar,
  type StarCalendarSortKey,
} from "@/utils/starCalendar";

const SORT_OPTIONS: Array<{ key: StarCalendarSortKey; label: string }> = [
  { key: "date_desc", label: "日期倒序" },
  { key: "date_asc", label: "日期正序" },
  { key: "count_desc", label: "次数从多到少" },
  { key: "count_asc", label: "次数从少到多" },
];

export function StarCalendarView() {
  const starMonitor = useAppStore((s) => s.starMonitor);
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";
  const appendLog = useAppStore((s) => s.appendLog);
  const notify = useAppStore((s) => s.notify);

  const [todayGameDay, setTodayGameDay] = useState<string>(() => getGameDayBjt(Date.now()));

  useEffect(() => {
    const timer = window.setInterval(() => {
      const next = getGameDayBjt(Date.now());
      setTodayGameDay((prev) => (prev === next ? prev : next));
    }, 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const [days, setDays] = useState<StarCalendarDayEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [savingDay, setSavingDay] = useState<string | null>(null);
  const [sortBy, setSortBy] = useState<StarCalendarSortKey>("date_desc");
  const [monthFilter, setMonthFilter] = useState<string>("all");

  // 补录 / 快速修改栏状态（自动同步所选日期的当前已记次数，避免误点把已有次数覆写成 1）
  const [draftDate, setDraftDate] = useState<string>(todayGameDay);
  const [draftCount, setDraftCount] = useState<string>(String(starMonitor.todayCount || 0));

  useEffect(() => {
    const matched = days.find((d) => d.gameDay === draftDate);
    if (matched) {
      setDraftCount(String(matched.count));
    } else if (draftDate === todayGameDay) {
      setDraftCount(String(starMonitor.todayCount));
    } else {
      setDraftCount("0");
    }
  }, [draftDate, days, todayGameDay, starMonitor.todayCount]);

  const loadDays = useCallback(async () => {
    setLoading(true);
    try {
      const list = await nativeBridge.listStarCalendarDays();
      setDays(list);
    } catch (error) {
      appendLog("monitor", `读取星彩日历失败：${String(error)}`, "error");
    } finally {
      setLoading(false);
    }
  }, [appendLog]);

  useEffect(() => {
    void loadDays();
  }, [loadDays, starMonitor.todayCount, activeUid]);

  const handleSaveDayCount = async (gameDay: string, nextCount: number) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(gameDay)) {
      notify("请输入有效的日期（YYYY-MM-DD）");
      return;
    }
    const clamped = Math.max(0, Math.min(999, Math.round(nextCount)));
    setSavingDay(gameDay);
    try {
      const updated = await nativeBridge.setStarDayCount(gameDay, clamped);
      setDays(updated);
      if (gameDay === todayGameDay) {
        useAppStore.setState((state) => ({
          starMonitor: { ...state.starMonitor, todayCount: clamped },
        }));
      }
      appendLog("monitor", `星彩日历已更新 ${gameDay} 为 ${clamped} 次`, "info");
      notify(`${gameDay} 星彩记录已更新为 ${clamped} 次`);
    } catch (error) {
      notify(`更新失败：${String(error)}`);
    } finally {
      setSavingDay(null);
    }
  };

  const handleHeaderSortToggle = (field: "date" | "count") => {
    if (field === "date") {
      setSortBy((prev) => (prev === "date_desc" ? "date_asc" : "date_desc"));
    } else {
      setSortBy((prev) => (prev === "count_desc" ? "count_asc" : "count_desc"));
    }
  };

  const availableMonths = useMemo(() => extractAvailableMonths(days), [days]);

  const filteredAndSorted = useMemo(() => {
    const filtered =
      monthFilter === "all"
        ? days
        : days.filter((d) => d.gameDay.startsWith(monthFilter));
    return sortStarCalendarDays(filtered, sortBy);
  }, [days, monthFilter, sortBy]);

  const summary = useMemo(
    () => summarizeStarCalendar(days, todayGameDay),
    [days, todayGameDay]
  );

  const maxCountInView = useMemo(
    () => Math.max(1, ...filteredAndSorted.map((d) => d.count)),
    [filteredAndSorted]
  );

  const handleExportCsv = () => {
    if (filteredAndSorted.length === 0) {
      notify("当前列表暂无可导出的数据");
      return;
    }
    const csv = buildStarCalendarCsv(filteredAndSorted);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `星彩日历_${todayGameDay}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    notify("已导出星彩日历 CSV 文件");
  };

  const todayEntry = days.find((d) => d.gameDay === todayGameDay);

  return (
    <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)] px-6 py-5 gap-4">
      {/* 顶部标题与总览区 */}
      <div className="flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--star-soft)] border border-[var(--star-border)] flex items-center justify-center text-[var(--star)]">
            <CalendarDays size={20} />
          </div>
          <div>
            <h1 className="text-[20px] font-bold text-[var(--text-primary)] leading-tight">
              星彩日历
            </h1>
            <p className="text-[13px] text-[var(--text-secondary)] mt-0.5">
              按游戏日（每日 04:00 跨日）统计特殊奇波发现次数，与顶部「今日」计数实时双向同步
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadDays()}
            disabled={loading}
            className="h-9 px-3.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-60"
          >
            <RefreshCw size={14} className={loading ? "animate-spin" : ""} />
            刷新数据
          </button>
          <button
            type="button"
            onClick={handleExportCsv}
            className="h-9 px-3.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <Download size={14} />
            导出表格
          </button>
        </div>
      </div>

      {/* 统计摘要卡片 */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 shrink-0">
        <div className="rounded-xl border border-[var(--star-border)] bg-[var(--bg-panel)] px-4 py-3.5 shadow-[var(--shadow-card)] flex items-center justify-between">
          <div>
            <div className="text-[12px] text-[var(--text-secondary)]">
              今日发现（{todayGameDay}）
            </div>
            <div className="text-[24px] font-bold text-[var(--star)] tabular-nums mt-0.5">
              {todayEntry ? todayEntry.count : starMonitor.todayCount} 次
            </div>
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              title="今日减 1"
              onClick={() =>
                void handleSaveDayCount(
                  todayGameDay,
                  Math.max(0, (todayEntry?.count ?? starMonitor.todayCount) - 1)
                )
              }
              className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-primary)] cursor-pointer"
            >
              <Minus size={14} />
            </button>
            <button
              type="button"
              title="今日加 1"
              onClick={() =>
                void handleSaveDayCount(
                  todayGameDay,
                  (todayEntry?.count ?? starMonitor.todayCount) + 1
                )
              }
              className="w-8 h-8 rounded-lg border border-[var(--star-border)] bg-[var(--star-soft)] hover:brightness-95 flex items-center justify-center text-[var(--star)] cursor-pointer"
            >
              <Plus size={14} />
            </button>
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3.5 shadow-[var(--shadow-card)]">
          <div className="text-[12px] text-[var(--text-secondary)]">近 7 天发现</div>
          <div className="text-[24px] font-bold text-[var(--text-primary)] tabular-nums mt-0.5">
            {summary.last7DaysCount} 次
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3.5 shadow-[var(--shadow-card)]">
          <div className="text-[12px] text-[var(--text-secondary)]">
            本月累计（{todayGameDay.slice(0, 7)}）
          </div>
          <div className="text-[24px] font-bold text-[var(--text-primary)] tabular-nums mt-0.5">
            {summary.thisMonthCount} 次
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3.5 shadow-[var(--shadow-card)]">
          <div className="text-[12px] text-[var(--text-secondary)]">
            历史总计 / 单日峰值
          </div>
          <div className="flex items-baseline gap-2 mt-0.5">
            <span className="text-[24px] font-bold text-[var(--text-primary)] tabular-nums">
              {summary.totalCount} 次
            </span>
            <span className="text-[12px] text-[var(--text-muted)]">
              {summary.bestDay
                ? `最高 ${summary.bestDay.count} 次 (${summary.bestDay.gameDay.slice(5)})`
                : `共 ${summary.recordedDays} 天`}
            </span>
          </div>
        </div>
      </div>

      {/* 排序筛选 + 手动补录工具栏 */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3 shadow-[var(--shadow-card)] flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13px] font-semibold text-[var(--text-secondary)] mr-1">
            排序方式：
          </span>
          {SORT_OPTIONS.map((opt) => {
            const active = sortBy === opt.key;
            return (
              <button
                key={opt.key}
                type="button"
                onClick={() => setSortBy(opt.key)}
                className={`h-8 px-3 rounded-lg text-[13px] font-medium border transition-colors cursor-pointer ${
                  active
                    ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                    : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)] hover:text-[var(--text-primary)]"
                }`}
              >
                {opt.label}
              </button>
            );
          })}

          <div className="h-5 w-px bg-[var(--border-subtle)] mx-1 hidden sm:block" />

          <label className="inline-flex items-center gap-2 text-[13px] text-[var(--text-secondary)]">
            <span>月份：</span>
            <select
              value={monthFilter}
              onChange={(e) => setMonthFilter(e.target.value)}
              className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)]"
            >
              <option value="all">全部日期（{days.length} 天）</option>
              {availableMonths.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </label>
        </div>

        {/* 补录历史某一天 */}
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            const parsed = Number.parseInt(draftCount, 10);
            if (!Number.isFinite(parsed) || parsed < 0) {
              notify("请输入有效次数（0 ~ 999）");
              return;
            }
            void handleSaveDayCount(draftDate, parsed);
          }}
        >
          <span className="text-[13px] font-medium text-[var(--text-secondary)]">
            修改该日次数：
          </span>
          <input
            type="date"
            value={draftDate}
            onChange={(e) => setDraftDate(e.target.value)}
            className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)]"
          />
          <input
            type="number"
            min={0}
            max={999}
            value={draftCount}
            onChange={(e) => setDraftCount(e.target.value)}
            aria-label="补录次数"
            className="w-20 h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)] tabular-nums"
          />
          <button
            type="submit"
            disabled={savingDay === draftDate}
            className="h-8 px-3.5 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-strong)] text-[var(--accent-fg)] text-[13px] font-semibold cursor-pointer disabled:opacity-60"
          >
            保存当日次数
          </button>
        </form>
      </div>

      {/* 主表格区 */}
      <div className="flex-1 min-h-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] shadow-[var(--shadow-card)] flex flex-col overflow-hidden">
        <div className="flex-1 overflow-auto">
          <table className="w-full border-collapse text-left">
            <thead className="sticky top-0 z-10 bg-[var(--bg-elevated)] border-b border-[var(--border-subtle)] text-[13px] font-semibold text-[var(--text-secondary)]">
              <tr>
                <th className="py-3 px-4 w-[210px]">
                  <button
                    type="button"
                    onClick={() => handleHeaderSortToggle("date")}
                    className="inline-flex items-center gap-1.5 hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <span>游戏日期</span>
                    {sortBy === "date_desc" ? (
                      <ArrowDown size={14} className="text-[var(--accent)]" />
                    ) : sortBy === "date_asc" ? (
                      <ArrowUp size={14} className="text-[var(--accent)]" />
                    ) : (
                      <ArrowUpDown size={14} className="opacity-50" />
                    )}
                  </button>
                </th>
                <th className="py-3 px-4 w-[240px]">
                  <button
                    type="button"
                    onClick={() => handleHeaderSortToggle("count")}
                    className="inline-flex items-center gap-1.5 hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <span>发现特殊奇波次数</span>
                    {sortBy === "count_desc" ? (
                      <ArrowDown size={14} className="text-[var(--accent)]" />
                    ) : sortBy === "count_asc" ? (
                      <ArrowUp size={14} className="text-[var(--accent)]" />
                    ) : (
                      <ArrowUpDown size={14} className="opacity-50" />
                    )}
                  </button>
                </th>
                <th className="py-3 px-4 min-w-[200px]">分布占比</th>
                <th className="py-3 px-4 w-[200px]">来源构成</th>
                <th className="py-3 px-4 w-[200px]">最近记录时刻</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)] text-[14px]">
              {filteredAndSorted.length === 0 ? (
                <tr>
                  <td
                    colSpan={5}
                    className="py-16 text-center text-[var(--text-muted)] text-[14px]"
                  >
                    <div className="flex flex-col items-center gap-2">
                      <Sparkles size={26} className="text-[var(--star)] opacity-70" />
                      <span>暂无特殊奇波发现记录</span>
                      <span className="text-[12px]">
                        开启顶部「特殊奇波监控」自动记录，或使用上方「日期补录」录入历史次数
                      </span>
                    </div>
                  </td>
                </tr>
              ) : (
                filteredAndSorted.map((entry) => {
                  const isToday = entry.gameDay === todayGameDay;
                  const weekday = formatWeekdayZh(entry.gameDay);
                  const ratioPct = Math.max(
                    6,
                    Math.round((entry.count / maxCountInView) * 100)
                  );
                  const busy = savingDay === entry.gameDay;
                  return (
                    <tr
                      key={entry.gameDay}
                      className={`hover:bg-[var(--bg-hover)] transition-colors ${
                        isToday ? "bg-[var(--star-soft)]/35" : ""
                      }`}
                    >
                      <td className="py-3 px-4 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-[var(--text-primary)] tabular-nums">
                            {entry.gameDay}
                          </span>
                          <span className="text-[12px] px-1.5 py-0.5 rounded bg-[var(--bg-elevated)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
                            {weekday}
                          </span>
                          {isToday && (
                            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-[var(--star-soft)] text-[var(--star)] border border-[var(--star-border)]">
                              今日
                            </span>
                          )}
                        </div>
                      </td>

                      <td className="py-3 px-4 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={busy || entry.count <= 0}
                            onClick={() =>
                              void handleSaveDayCount(
                                entry.gameDay,
                                Math.max(0, entry.count - 1)
                              )
                            }
                            title="减 1 次"
                            className="w-7 h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer disabled:opacity-40"
                          >
                            <Minus size={13} />
                          </button>

                          <span className="min-w-[54px] text-center font-bold text-[15px] text-[var(--star)] tabular-nums">
                            {entry.count} 次
                          </span>

                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              void handleSaveDayCount(entry.gameDay, entry.count + 1)
                            }
                            title="加 1 次"
                            className="w-7 h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer disabled:opacity-40"
                          >
                            <Plus size={13} />
                          </button>
                        </div>
                      </td>

                      <td className="py-3 px-4">
                        <div className="w-full max-w-[300px] h-2.5 rounded-full bg-[var(--bg-elevated)] overflow-hidden">
                          <div
                            className="h-full rounded-full bg-[var(--star)] transition-all"
                            style={{ width: `${ratioPct}%` }}
                          />
                        </div>
                      </td>

                      <td className="py-3 px-4 whitespace-nowrap text-[13px] text-[var(--text-secondary)]">
                        监控 {entry.autoCount} · 手动 {entry.manualCount}
                      </td>

                      <td className="py-3 px-4 whitespace-nowrap text-[13px] text-[var(--text-muted)] tabular-nums">
                        {entry.lastDetectedAt
                          ? entry.lastDetectedAt.replace("T", " ").slice(0, 19)
                          : "—"}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
