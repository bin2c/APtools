import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Compass,
  ListOrdered,
  Map as MapIcon,
  Monitor,
  RefreshCw,
  ScrollText,
  Sparkles,
  Target,
} from "lucide-react";
import { autoTaskBridge, DEFAULT_AUTO_TASK_STATUS, type AutoTaskStatus } from "@/services/autoTaskBridge";
import { gachaBridge } from "@/services/gachaBridge";
import { kiboBridge } from "@/services/kiboBridge";
import { staminaBridge } from "@/services/staminaBridge";
import { loadKiboCatalog } from "@/services/wikiData";
import { useAppStore, type AutoTaskSectionId } from "@/stores/useAppStore";
import type { NavModuleId } from "@/types/app";
import type { GachaOverviewAnalysis } from "@/types/gacha";
import type { KiboCatalogItem, KiboProgressEntry } from "@/types/kibo";
import type { VersionScheduleData } from "@/types/stamina";
import { analyzeGachaRecords } from "@/utils/gachaAnalyzer";
import { computeKiboStats, getStarBondTarget, mergeCatalogWithProgress } from "@/utils/kiboStats";

function parseIsoMs(raw: string): number {
  if (!raw) return NaN;
  const norm = raw.includes("+") || raw.endsWith("Z") ? raw : `${raw}:00+08:00`;
  const ms = Date.parse(norm);
  return Number.isFinite(ms) ? ms : Date.parse(raw);
}

function formatRemainDays(ms: number): string {
  const safe = Math.max(0, ms);
  const days = Math.floor(safe / 86_400_000);
  const hours = Math.floor((safe % 86_400_000) / 3_600_000);
  if (days > 0) return `剩 ${days} 天 ${hours} 时`;
  return `剩 ${hours} 小时`;
}

import { GameHealth } from "./home/GameHealth";
import { RubyGlassOverview } from "./home/RubyGlassOverview";

const HOME_LAYOUT_STORAGE_KEY = "aptools.home.layout";

export function HomeDashboardView() {
  const starMonitor = useAppStore((s) => s.starMonitor);
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";
  const accounts = useAppStore((s) => s.accounts);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const openAutoTask = useAppStore((s) => s.openAutoTask);
  const appLogs = useAppStore((s) => s.appLogs);

  const [nowMs, setNowMs] = useState(() => Date.now());
  const [refreshing, setRefreshing] = useState(false);
  const [layoutMode, setLayoutMode] = useState<"ruby_glass" | "classic">(() => {
    try {
      const saved = window.localStorage.getItem(HOME_LAYOUT_STORAGE_KEY);
      return saved === "classic" ? "classic" : "ruby_glass";
    } catch {
      return "ruby_glass";
    }
  });

  const toggleLayoutMode = useCallback((next: "ruby_glass" | "classic") => {
    setLayoutMode(next);
    try {
      window.localStorage.setItem(HOME_LAYOUT_STORAGE_KEY, next);
    } catch {
      // ignore storage errors
    }
  }, []);

  const [versionSchedule, setVersionSchedule] = useState<VersionScheduleData>(
    () => staminaBridge.loadVersionSchedule(),
  );
  const [catalog, setCatalog] = useState<KiboCatalogItem[]>([]);
  const [kiboProgress, setKiboProgress] = useState<KiboProgressEntry[]>([]);
  const [gachaSummary, setGachaSummary] = useState<GachaOverviewAnalysis | null>(null);
  const [autoTask, setAutoTask] = useState<AutoTaskStatus>(DEFAULT_AUTO_TASK_STATUS);

  const loadDashboardData = useCallback(async (fetchEventsOnline = false) => {
    setRefreshing(true);
    try {
      const [catalogRes, kiboRes, gachaAccounts, taskStatus, liveSchedule] = await Promise.all([
        loadKiboCatalog().catch(() => null),
        kiboBridge.listProgress().catch(() => [] as KiboProgressEntry[]),
        gachaBridge.listAccounts().catch(() => []),
        autoTaskBridge.getStatus().catch(() => DEFAULT_AUTO_TASK_STATUS),
        fetchEventsOnline
          ? staminaBridge.fetchLiveVersionSchedule().catch(() => null)
          : Promise.resolve(null),
      ]);

      setVersionSchedule(liveSchedule ?? staminaBridge.loadVersionSchedule());
      if (catalogRes?.items) setCatalog(catalogRes.items);
      setKiboProgress(kiboRes);
      setAutoTask(taskStatus);

      if (gachaAccounts.length > 0) {
        const primary = gachaAccounts.find((a) => a.uid === activeUid) ?? gachaAccounts[0];
        const recs = await gachaBridge.loadRecords(primary.uid).catch(() => []);
        setGachaSummary(analyzeGachaRecords(recs));
      } else {
        setGachaSummary(null);
      }
    } finally {
      setRefreshing(false);
    }
  }, [activeUid]);

  useEffect(() => {
    void loadDashboardData(false);
  }, [loadDashboardData, activeUid]);

  useEffect(() => {
    return staminaBridge.subscribeVersionScheduleUpdated((updated) => {
      setVersionSchedule(updated);
    });
  }, []);

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 15_000);
    return () => window.clearInterval(id);
  }, []);

  const mergedKiboCatalog = useMemo(
    () => mergeCatalogWithProgress(catalog, kiboProgress),
    [catalog, kiboProgress],
  );
  const kiboMap = useMemo(
    () => new Map(kiboProgress.map((p) => [p.kiboId, p])),
    [kiboProgress],
  );
  const kiboStats = useMemo(
    () => computeKiboStats(mergedKiboCatalog, kiboMap),
    [mergedKiboCatalog, kiboMap],
  );

  const ongoingEvents = useMemo(
    () =>
      versionSchedule.events
        .filter((ev) => {
          const start = parseIsoMs(ev.startIso);
          const end = parseIsoMs(ev.endIso);
          return (!Number.isFinite(start) || nowMs >= start) && (!Number.isFinite(end) || nowMs <= end);
        })
        .sort((a, b) => {
          const ea = parseIsoMs(a.endIso);
          const eb = parseIsoMs(b.endIso);
          return (Number.isFinite(ea) ? ea : Infinity) - (Number.isFinite(eb) ? eb : Infinity);
        }),
    [versionSchedule.events, nowMs],
  );

  const activeKiboTodos = useMemo(() => {
    return mergedKiboCatalog
      .filter((item) => {
        const p = kiboMap.get(item.id);
        if (!p) return false;
        const done =
          (p.skillCasts ?? 0) >= (p.targetCasts ?? 50) &&
          (p.starBondCount ?? 0) >= getStarBondTarget(item, p.starBondTarget);
        return !done && (p.pinned || (p.skillCasts ?? 0) > 0 || (p.starBondCount ?? 0) > 0);
      })
      .sort((a, b) => Number(Boolean(kiboMap.get(b.id)?.pinned)) - Number(Boolean(kiboMap.get(a.id)?.pinned)))
      .slice(0, 4);
  }, [mergedKiboCatalog, kiboMap]);

  const versionEndMs = parseIsoMs(versionSchedule.currentVersionEndIso);
  const recentLogs = appLogs.slice(-4).reverse();

  const accountLabel = (() => {
    const found = accounts.find((a) => a.uid === activeUid);
    if (found?.label && found.label !== `UID ${activeUid}`) return found.label;
    return activeUid === "default" ? "默认账号" : `UID ${activeUid}`;
  })();

  const QUICK_LAUNCH: ReadonlyArray<{
    id: string;
    label: string;
    icon: typeof Compass;
    onClick: () => void;
  }> = [
    { id: "route", label: "自动跑图", icon: Compass, onClick: () => openAutoTask("route" as AutoTaskSectionId) },
    { id: "boss", label: "刷地图 Boss", icon: Target, onClick: () => openAutoTask("boss" as AutoTaskSectionId) },
    { id: "queue", label: "任务队列", icon: ListOrdered, onClick: () => openAutoTask("queue" as AutoTaskSectionId) },
    { id: "child_session", label: "后台子会话", icon: Monitor, onClick: () => setActiveModule("child_session" as NavModuleId) },
    { id: "map", label: "外置地图", icon: MapIcon, onClick: () => setActiveModule("map" as NavModuleId) },
  ];

  if (layoutMode === "ruby_glass") {
    return (
      <RubyGlassOverview
        accountLabel={accountLabel}
        versionName={versionSchedule.currentVersionName}
        versionRemainText={Number.isFinite(versionEndMs) ? formatRemainDays(versionEndMs - nowMs) : ""}
        refreshing={refreshing}
        onRefresh={() => void loadDashboardData(true)}
        onSwitchClassic={() => toggleLayoutMode("classic")}
        openAutoTask={openAutoTask}
        setActiveModule={setActiveModule}
      />
    );
  }

  return (
    <div className="h-full w-full flex flex-col overflow-y-auto px-6 py-5 gap-4">
      <header className="shrink-0 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <h1 className="text-[20px] font-bold tracking-[-0.02em] text-[var(--text-primary)]">
            总览
          </h1>
          <span className="h-6.5 px-2.5 rounded-md bg-[var(--bg-active)] text-[var(--accent)] text-[12.5px] font-semibold inline-flex items-center tabular">
            {accountLabel}
          </span>
          <span className="text-[13px] text-[var(--text-muted)] tabular hidden sm:inline">
            {versionSchedule.currentVersionName}
            {Number.isFinite(versionEndMs) ? ` · ${formatRemainDays(versionEndMs - nowMs)}` : ""}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => toggleLayoutMode("ruby_glass")}
            className="h-8.5 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[13px] font-medium text-[var(--accent)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5" />
            <span>玻璃总览测试版</span>
          </button>
          <button
            type="button"
            disabled={refreshing}
            onClick={() => void loadDashboardData(true)}
            className="h-8.5 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--border-strong)] text-[13px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
            <span>刷新</span>
          </button>
        </div>
      </header>

      <GameHealth />
      {/* Primary Workspace (8 cols) + Live Activity Rail (4 cols) */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-8 flex flex-col gap-4 min-w-0">
          {/* Quick Launch Strip */}
          <div className="shrink-0 grid grid-cols-2 sm:grid-cols-3 gap-2.5">
            {QUICK_LAUNCH.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={item.onClick}
                  className="az-hub-tile h-11 px-3.5 flex items-center gap-2.5 text-left cursor-pointer"
                >
                  <Icon className="w-[17px] h-[17px] text-[var(--accent)] shrink-0" />
                  <span className="text-[14px] font-semibold text-[var(--text-primary)] truncate">
                    {item.label}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Unified 3-Cell Status Strip */}
          <section className="shrink-0 az-card grid grid-cols-1 md:grid-cols-3 divide-y md:divide-y-0 md:divide-x divide-[var(--border-subtle)] overflow-hidden">
            <button
              type="button"
              onClick={() => setActiveModule("kibo")}
              className="p-4 text-left hover:bg-[var(--bg-hover)] cursor-pointer flex flex-col justify-between gap-2.5"
            >
              <div className="flex items-center justify-between text-[13px] font-semibold text-[var(--text-secondary)]">
                <span className="inline-flex items-center gap-1.5">
                  <BookOpen className="w-4 h-4 text-[var(--accent)]" />
                  奇波图鉴
                </span>
                <ArrowRight className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              </div>
              <div className="flex items-baseline justify-between tabular">
                <span className="text-[26px] font-bold leading-none text-[var(--text-primary)]">
                  {kiboStats.bothCompletedCount}
                  <span className="text-[13.5px] font-normal text-[var(--text-muted)]">
                    {" "}/ {kiboStats.totalSpecies}
                  </span>
                </span>
                <span className="text-[13.5px] font-semibold text-[var(--accent)]">
                  {kiboStats.completionPct}%
                </span>
              </div>
              <div className="flex items-center gap-2 text-[12.5px] text-[var(--text-muted)] tabular">
                <span>星结 {kiboStats.starBondPendingCount}</span>
                <span>·</span>
                <span>技能 {kiboStats.skillPendingCount}</span>
              </div>
            </button>

            <button
              type="button"
              onClick={() => setActiveModule("gacha")}
              className="p-4 text-left hover:bg-[var(--bg-hover)] cursor-pointer flex flex-col justify-between gap-2.5"
            >
              <div className="flex items-center justify-between text-[13px] font-semibold text-[var(--text-secondary)]">
                <span className="inline-flex items-center gap-1.5">
                  <Sparkles className="w-4 h-4 text-[var(--star)]" />
                  抽卡记录
                </span>
                <ArrowRight className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              </div>
              {gachaSummary && gachaSummary.totalPulls > 0 ? (
                <>
                  <div className="flex items-baseline justify-between tabular">
                    <span className="text-[26px] font-bold leading-none text-[var(--text-primary)]">
                      {gachaSummary.totalPulls}
                      <span className="text-[13.5px] font-normal text-[var(--text-muted)]"> 抽</span>
                    </span>
                    <span
                      className="px-2 py-0.5 rounded text-[12px] font-semibold"
                      style={{
                        backgroundColor: gachaSummary.overallLuckTitle.bg,
                        color: gachaSummary.overallLuckTitle.color,
                      }}
                    >
                      {gachaSummary.overallLuckTitle.title}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 text-[12.5px] text-[var(--text-muted)] tabular">
                    <span>五星 {gachaSummary.fiveStarCount}</span>
                    <span>·</span>
                    <span>
                      均金{" "}
                      {gachaSummary.overallAvgFiveStarPity !== null
                        ? `${gachaSummary.overallAvgFiveStarPity.toFixed(1)}`
                        : "--"}
                    </span>
                  </div>
                </>
              ) : (
                <div className="text-[13.5px] text-[var(--text-muted)] py-2">暂无记录</div>
              )}
            </button>

            <button
              type="button"
              onClick={() => setActiveModule(autoTask.running ? "autotask" : "star_calendar")}
              className="p-4 text-left hover:bg-[var(--bg-hover)] cursor-pointer flex flex-col justify-between gap-2.5"
            >
              <div className="flex items-center justify-between text-[13px] font-semibold text-[var(--text-secondary)]">
                <span className="inline-flex items-center gap-1.5">
                  <Activity className="w-4 h-4 text-[var(--success)]" />
                  星彩与任务
                </span>
                <ArrowRight className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              </div>
              <div className="flex items-baseline justify-between tabular">
                <span className="text-[26px] font-bold leading-none text-[var(--text-primary)]">
                  {starMonitor.todayCount}
                  <span className="text-[13.5px] font-normal text-[var(--text-muted)]"> 只</span>
                </span>
                <span
                  className="text-[12.5px] font-semibold"
                  style={{ color: starMonitor.enabled ? "var(--success)" : "var(--text-muted)" }}
                >
                  {starMonitor.enabled ? "监控中" : "未开启"}
                </span>
              </div>
              <div className="text-[12.5px] text-[var(--text-muted)] truncate">
                {autoTask.running ? autoTask.activeTaskName || "执行中" : "任务待机"}
              </div>
            </button>
          </section>

          {/* Worklists Card */}
          <section className="flex-1 min-h-[200px] az-card p-5 flex flex-col">
            <div className="flex-1 grid grid-cols-1 md:grid-cols-2 gap-6">
              <div className="flex flex-col gap-3">
                <div className="text-[14.5px] font-bold text-[var(--text-primary)]">
                  进行中活动 ({ongoingEvents.length})
                </div>
                {ongoingEvents.length === 0 ? (
                  <div className="text-[13.5px] text-[var(--text-muted)] py-4">暂无活动</div>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)] max-h-[260px] overflow-y-auto pr-1">
                    {ongoingEvents.map((ev) => {
                      const endMs = parseIsoMs(ev.endIso);
                      return (
                        <div key={ev.id} className="py-2.5 first:pt-0 last:pb-0 flex items-center justify-between gap-2">
                          <span className="text-[13.5px] text-[var(--text-primary)] truncate">
                            {ev.name}
                          </span>
                          <span className="text-[12.5px] font-semibold text-[var(--accent)] tabular shrink-0">
                            {Number.isFinite(endMs) ? formatRemainDays(endMs - nowMs) : "--"}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="flex flex-col gap-3 md:border-l md:border-[var(--border-subtle)] md:pl-6">
                <div className="flex items-center justify-between">
                  <span className="text-[14.5px] font-bold text-[var(--text-primary)]">
                    图鉴待办
                  </span>
                  <button
                    type="button"
                    onClick={() => setActiveModule("kibo")}
                    className="text-[13px] font-medium text-[var(--accent)] hover:underline cursor-pointer"
                  >
                    全部 →
                  </button>
                </div>
                {activeKiboTodos.length === 0 ? (
                  <div className="text-[13.5px] text-[var(--text-muted)] py-4">
                    暂无待刷奇波
                  </div>
                ) : (
                  <div className="divide-y divide-[var(--border-subtle)]">
                    {activeKiboTodos.map((item) => {
                      const p = kiboMap.get(item.id);
                      return (
                        <div key={item.id} className="py-2.5 first:pt-0 last:pb-0 flex items-center justify-between gap-2 tabular">
                          <span className="text-[13.5px] text-[var(--text-primary)] truncate">
                            {item.name}
                          </span>
                          <span className="text-[12.5px] text-[var(--text-muted)] shrink-0">
                            星结 {p?.starBondCount ?? 0}/5 · 技 {p?.skillCasts ?? 0}/50
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          </section>
        </div>

        {/* Full-Height Right Live Activity Rail */}
        <section className="lg:col-span-4 az-card p-5 flex flex-col gap-3 min-h-[240px]">
          <div className="flex items-center justify-between">
            <span className="text-[14.5px] font-bold text-[var(--text-primary)]">
              最近运行记录
            </span>
            <button
              type="button"
              onClick={() => setActiveModule("logs")}
              className="text-[13px] font-medium text-[var(--accent)] hover:underline inline-flex items-center gap-1 cursor-pointer"
            >
              <ScrollText className="w-3.5 h-3.5" />
              <span>完整日志</span>
            </button>
          </div>
          <div className="flex-1 divide-y divide-[var(--border-subtle)] overflow-y-auto">
            {recentLogs.length === 0 ? (
              <div className="text-[13.5px] text-[var(--text-muted)] py-4">暂无记录</div>
            ) : (
              recentLogs.map((log) => (
                <div
                  key={log.id}
                  className="py-2.5 first:pt-0 last:pb-0 text-[13px] flex items-baseline gap-2"
                >
                  <span className="text-[12px] text-[var(--text-muted)] tabular shrink-0">
                    {log.timestamp}
                  </span>
                  <span
                    className="truncate"
                    style={{
                      color:
                        log.level === "error"
                          ? "var(--danger)"
                          : log.level === "warn"
                            ? "var(--warning)"
                            : "var(--text-secondary)",
                    }}
                  >
                    {log.message}
                  </span>
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
