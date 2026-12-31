import { Minus, Plus } from "lucide-react";
import type { StarCalendarDayEntry } from "@/types/app";
import type { StarCalendarSummary } from "@/utils/starCalendar";

interface StarCalendarSummaryCardsProps {
  todayGameDay: string;
  todayCount: number;
  todayEntry?: StarCalendarDayEntry;
  summary: StarCalendarSummary;
  onSaveCount: (gameDay: string, count: number) => void;
}

export function StarCalendarSummaryCards({
  todayGameDay,
  todayCount,
  todayEntry,
  summary,
  onSaveCount,
}: StarCalendarSummaryCardsProps) {
  const currentTodayCount = todayEntry ? todayEntry.count : todayCount;
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 shrink-0">
      <div className="rounded-xl border border-[var(--star-border)] bg-[var(--bg-panel)] px-4 py-3.5 shadow-[var(--shadow-card)] flex items-center justify-between">
        <div>
          <div className="text-[12px] text-[var(--text-secondary)]">
            今日发现（{todayGameDay}）
          </div>
          <div className="text-[24px] font-bold text-[var(--star)] tabular-nums mt-0.5">
            {currentTodayCount} 次
          </div>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            title="今日减 1"
            onClick={() => onSaveCount(todayGameDay, Math.max(0, currentTodayCount - 1))}
            className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-primary)] cursor-pointer"
          >
            <Minus size={14} />
          </button>
          <button
            type="button"
            title="今日加 1"
            onClick={() => onSaveCount(todayGameDay, currentTodayCount + 1)}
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
  );
}
