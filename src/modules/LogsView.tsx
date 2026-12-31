import { useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  ClipboardList,
  Clock,
  Copy,
  FileDown,
  ScrollText,
  Search,
  Trash2,
} from "lucide-react";
import { nativeBridge } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";
import type { AppLogCategory, AppLogLevel } from "@/types/app";
import {
  loadQueueRunReports,
  subscribeQueueRunReports,
  type QueueRunReport,
} from "@/modules/autotask/taskQueueRunner";

const CATEGORY_LABELS: Record<AppLogCategory | "all", string> = {
  all: "全部模块",
  window: "窗口",
  map: "外置地图",
  gacha: "抽卡分析",
  kibo: "奇波图鉴助手",
  stamina: "体力日程",
  monitor: "特殊奇波监控",
  autotask: "自动任务",
  system: "系统",
};

const LEVEL_STYLES: Record<AppLogLevel, { label: string; bg: string; fg: string }> = {
  info: { label: "信息", bg: "var(--bg-elevated)", fg: "var(--text-secondary)" },
  warn: { label: "警告", bg: "var(--warning-soft)", fg: "var(--warning)" },
  error: { label: "错误", bg: "var(--danger-soft)", fg: "var(--danger)" },
};

export function LogsView() {
  const logs = useAppStore((s) => s.appLogs);
  const clearLogs = useAppStore((s) => s.clearLogs);
  const notify = useAppStore((s) => s.notify);

  const [viewTab, setViewTab] = useState<"stream" | "reports">("stream");
  const [reports, setReports] = useState<QueueRunReport[]>(() => loadQueueRunReports());
  const [expandedReportId, setExpandedReportId] = useState<string | null>(null);
  const [levelFilter, setLevelFilter] = useState<AppLogLevel | "all">("all");
  const [categoryFilter, setCategoryFilter] = useState<AppLogCategory | "all">("all");
  const [keyword, setKeyword] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const [copied, setCopied] = useState(false);

  useEffect(() => subscribeQueueRunReports(() => setReports(loadQueueRunReports())), []);

  const listRef = useRef<HTMLDivElement>(null);

  const filteredLogs = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return logs.filter((item) => {
      if (levelFilter !== "all" && item.level !== levelFilter) return false;
      if (categoryFilter !== "all" && item.category !== categoryFilter) return false;
      if (kw && !item.message.toLowerCase().includes(kw)) return false;
      return true;
    });
  }, [logs, levelFilter, categoryFilter, keyword]);

  const counts = useMemo(() => {
    let warn = 0;
    let error = 0;
    for (const item of logs) {
      if (item.level === "warn") warn += 1;
      else if (item.level === "error") error += 1;
    }
    return { total: logs.length, warn, error };
  }, [logs]);

  useEffect(() => {
    if (!autoScroll) return;
    const el = listRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [filteredLogs.length, autoScroll]);

  const handleCopyAll = async () => {
    const text = filteredLogs
      .map(
        (l) =>
          `[${l.timestamp}] [${LEVEL_STYLES[l.level].label}] [${CATEGORY_LABELS[l.category]}] ${l.message}`,
      )
      .join("\n");
    try {
      await navigator.clipboard.writeText(text || "暂无日志");
      setCopied(true);
      notify(`已复制 ${filteredLogs.length} 条日志`);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      notify("复制日志失败");
    }
  };

  const handleExportDiagnostic = async () => {
    try {
      const res = await nativeBridge.exportDiagnosticBundle();
      notify(`诊断包已导出：${res.filePath}`);
    } catch (err) {
      notify(`导出诊断包失败：${String(err)}`);
    }
  };

  return (
    <div className="h-full w-full flex flex-col overflow-hidden px-6 py-5 gap-4">
      {/* Header */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-4">
        <div className="flex items-baseline gap-3">
          <h1 className="text-[22px] font-bold text-[var(--text-primary)] tracking-tight flex items-center gap-2">
            <ScrollText className="w-5 h-5 text-[var(--accent)]" />
            <span>运行日志</span>
          </h1>
          <span className="text-[13px] text-[var(--text-muted)] tabular">
            共 {counts.total} 条 · 警告 {counts.warn} · 错误 {counts.error}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleCopyAll()}
            className="h-9 px-3.5 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[13px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] flex items-center gap-1.5 cursor-pointer"
          >
            {copied ? <Check className="w-4 h-4 text-[var(--success)]" /> : <Copy className="w-4 h-4" />}
            <span>{copied ? "已复制" : "复制日志"}</span>
          </button>

          <button
            type="button"
            onClick={() => void handleExportDiagnostic()}
            className="h-9 px-3.5 rounded-lg text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
          >
            <FileDown className="w-4 h-4" />
            <span>导出诊断包</span>
          </button>

          <button
            type="button"
            onClick={clearLogs}
            disabled={logs.length === 0}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] text-[13px] text-[var(--text-secondary)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] disabled:opacity-40 flex items-center gap-1.5 cursor-pointer"
          >
            <Trash2 className="w-4 h-4" />
            <span>清空</span>
          </button>
        </div>
      </div>

      {/* Filter Bar + View Switcher */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1 p-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)]">
            <button
              type="button"
              onClick={() => setViewTab("stream")}
              className="h-7 px-3 rounded-lg text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition-colors"
              style={{
                backgroundColor: viewTab === "stream" ? "var(--bg-active)" : "transparent",
                color: viewTab === "stream" ? "var(--accent)" : "var(--text-secondary)",
              }}
            >
              <ScrollText className="w-3.5 h-3.5" />
              <span>运行日志流</span>
            </button>
            <button
              type="button"
              onClick={() => setViewTab("reports")}
              className="h-7 px-3 rounded-lg text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition-colors"
              style={{
                backgroundColor: viewTab === "reports" ? "var(--bg-active)" : "transparent",
                color: viewTab === "reports" ? "var(--accent)" : "var(--text-secondary)",
              }}
            >
              <ClipboardList className="w-3.5 h-3.5" />
              <span>队列结果汇总 ({reports.length})</span>
            </button>
          </div>
          {viewTab === "stream" && (
            <>
              <div className="inline-flex items-center gap-1 p-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)]">
            {(
              [
                { id: "all", label: "全部" },
                { id: "info", label: "信息" },
                { id: "warn", label: "警告" },
                { id: "error", label: "错误" },
              ] as const
            ).map((opt) => {
              const active = levelFilter === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setLevelFilter(opt.id)}
                  className="h-7 px-3 rounded-lg text-[13px] font-medium transition-colors cursor-pointer"
                  style={{
                    backgroundColor: active ? "var(--bg-active)" : "transparent",
                    color: active ? "var(--accent)" : "var(--text-secondary)",
                  }}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

          <select
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value as AppLogCategory | "all")}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)]"
          >
            {(Object.keys(CATEGORY_LABELS) as Array<AppLogCategory | "all">).map((key) => (
              <option key={key} value={key}>
                {CATEGORY_LABELS[key]}
              </option>
            ))}
          </select>

          <div className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="text"
              placeholder="搜索日志关键词..."
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              className="h-9 pl-9 pr-3 w-64 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>
            </>
          )}
        </div>

        {viewTab === "stream" && (
          <label className="flex items-center gap-2 text-[13px] text-[var(--text-secondary)] cursor-pointer">
            <input
              type="checkbox"
              checked={autoScroll}
              onChange={(e) => setAutoScroll(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            <span>自动滚动到最新</span>
          </label>
        )}
      </div>

      {/* Main Content: Live Log Stream OR Persisted Queue Run Results */}
      {viewTab === "reports" ? (
        <section className="flex-1 min-h-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-y-auto p-4 space-y-3">
          {reports.length === 0 ? (
            <div className="h-full flex items-center justify-center text-[13.5px] text-[var(--text-muted)]">
              暂无已保存的队列执行结果；下次启动自动任务队列后，每一步的耗时、宝箱数量与异常原因会自动永久记录在这里。
            </div>
          ) : (
            reports.map((rep) => {
              const statusMeta =
                rep.status === "finished"
                  ? { label: "全部完成", bg: "rgba(16,185,129,0.14)", fg: "var(--success)" }
                  : rep.status === "shiny_paused"
                    ? { label: "发现星彩暂停", bg: "var(--warning-soft)", fg: "var(--warning)" }
                    : rep.status === "stopped"
                      ? { label: "手动停止", bg: "var(--bg-elevated)", fg: "var(--text-secondary)" }
                      : { label: "部分未完成", bg: "var(--danger-soft)", fg: "var(--danger)" };
              return (
                <article
                  key={rep.id}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4 space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="px-2 py-0.5 rounded-md text-[12px] font-bold"
                        style={{ backgroundColor: statusMeta.bg, color: statusMeta.fg }}
                      >
                        {statusMeta.label}
                      </span>
                      <span className="text-[13px] font-semibold text-[var(--text-primary)] tabular">
                        完成 {rep.completedCount}/{rep.plannedCount} 项（执行 {rep.executedCount} 项）
                      </span>
                    </div>
                    <span className="text-[12px] text-[var(--text-muted)] inline-flex items-center gap-1.5 tabular">
                      <Clock className="w-3.5 h-3.5" />
                      <span>{rep.startedAt} → {rep.endedAt} · 总用时 {rep.elapsedText}</span>
                    </span>
                  </div>
                  {rep.steps.length > 0 && (
                    <ol className="m-0 pl-5 space-y-1 text-[13px] text-[var(--text-primary)]">
                      {rep.steps.map((s, idx) => (
                        <li key={idx} className="leading-relaxed">{s}</li>
                      ))}
                    </ol>
                  )}
                  {rep.incompleteItems.length > 0 && (
                    <div className="text-[12.5px] text-[var(--warning)] pt-1 border-t border-[var(--border-subtle)]">
                      未完成项：{rep.incompleteItems.join("；")}
                    </div>
                  )}
                  {rep.runLogs && rep.runLogs.length > 0 && (
                    <div className="pt-2 border-t border-[var(--border-subtle)] space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => setExpandedReportId((cur) => (cur === rep.id ? null : rep.id))}
                          className="text-[12.5px] font-semibold text-[var(--accent)] hover:underline cursor-pointer"
                        >
                          {expandedReportId === rep.id
                            ? `收起本次完整运行日志（共 ${rep.runLogs.length} 条）`
                            : `展开本次完整运行日志（共 ${rep.runLogs.length} 条）`}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const txt = [
                              `APtools 任务队列执行报告 (${rep.startedAt} → ${rep.endedAt} · 用时 ${rep.elapsedText})`,
                              ...rep.steps.map((s, i) => `${i + 1}. ${s}`),
                              "--- 完整过程日志 ---",
                              ...(rep.runLogs ?? []).map((l) => `[${l.time}] ${l.text}`),
                            ].join("\n");
                            void navigator.clipboard.writeText(txt).then(() => notify("已复制本次完整运行日志"));
                          }}
                          className="text-[12px] text-[var(--text-secondary)] hover:text-[var(--accent)] inline-flex items-center gap-1 cursor-pointer"
                        >
                          <Copy className="w-3.5 h-3.5" />
                          <span>复制本次日志</span>
                        </button>
                      </div>
                      {expandedReportId === rep.id && (
                        <div className="max-h-[320px] overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2.5 font-mono text-[12px] space-y-1">
                          {rep.runLogs.map((l) => (
                            <div
                              key={l.id}
                              className={
                                l.level === "error"
                                  ? "text-[var(--danger)]"
                                  : l.level === "warn"
                                    ? "text-[var(--warning)]"
                                    : l.level === "ok"
                                      ? "text-[var(--success)]"
                                      : "text-[var(--text-secondary)]"
                              }
                            >
                              <span className="text-[var(--text-muted)] mr-1.5">[{l.time}]</span>
                              <span className="break-all select-text">{l.text}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </article>
              );
            })
          )}
        </section>
      ) : (
        <section className="flex-1 min-h-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden flex flex-col">
          <div
            ref={listRef}
            className="flex-1 overflow-y-auto p-3.5 font-mono text-[13px] divide-y divide-[var(--border-subtle)]/60"
          >
            {filteredLogs.length === 0 ? (
              <div className="h-full flex items-center justify-center text-[13.5px] font-sans text-[var(--text-muted)]">
                暂无符合条件的日志记录
              </div>
            ) : (
              filteredLogs.map((entry) => {
                const lv = LEVEL_STYLES[entry.level];
                return (
                  <div
                    key={entry.id}
                    className="py-2 px-2 flex items-start gap-2.5 hover:bg-[var(--bg-hover)] rounded-md"
                  >
                    <span className="text-[12px] text-[var(--text-muted)] tabular shrink-0 pt-0.5">
                      {entry.timestamp}
                    </span>
                    <span
                      className="px-1.5 py-0.5 rounded text-[11.5px] font-sans font-semibold shrink-0"
                      style={{ backgroundColor: lv.bg, color: lv.fg }}
                    >
                      {lv.label}
                    </span>
                    <span className="px-2 py-0.5 rounded text-[11.5px] font-sans bg-[var(--bg-elevated)] text-[var(--text-secondary)] shrink-0">
                      {CATEGORY_LABELS[entry.category]}
                    </span>
                    <span className="text-[var(--text-primary)] break-all leading-relaxed select-text">
                      {entry.message}
                    </span>
                  </div>
                );
              })
            )}
          </div>
        </section>
      )}
    </div>
  );
}
