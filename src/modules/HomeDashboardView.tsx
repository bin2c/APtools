import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Bot,
  CheckCircle2,
  DatabaseZap,
  Gamepad2,
  Gem,
  Heart,
  Loader2,
  Map as MapIcon,
  RefreshCw,
  ScrollText,
  Sparkles,
  Square,
  Users,
  Zap,
} from "lucide-react";
import { AccountLevelBanner } from "@/components/AccountLevelBanner";
import { autoTaskBridge, DEFAULT_AUTO_TASK_STATUS, type AutoTaskStatus } from "@/services/autoTaskBridge";
import { gachaBridge } from "@/services/gachaBridge";
import { kiboBridge } from "@/services/kiboBridge";
import { DEFAULT_VERSION_SCHEDULE, staminaBridge } from "@/services/staminaBridge";
import { useAppStore } from "@/stores/useAppStore";
import type { NavModuleId } from "@/types/app";
import type { GachaOverviewAnalysis } from "@/types/gacha";
import type { KiboCatalogFile, KiboCatalogItem, KiboProgressEntry } from "@/types/kibo";
import type { VersionScheduleData, WeeklyResourceSnapshot } from "@/types/stamina";
import { analyzeGachaRecords } from "@/utils/gachaAnalyzer";
import { formatDurationHms, projectStamina } from "@/utils/gameTime";
import { computeKiboStats, mergeCatalogWithProgress } from "@/utils/kiboStats";
import { resolveEventArtwork } from "@/utils/artworkResolver";

function CardBackdropArt({
  src,
  accent,
  widthClass = "w-[48%]",
  opacityClass = "opacity-[0.52] group-hover:opacity-[0.68]",
  objectPosition = "center 20%",
  fit = "cover",
}: {
  src: string;
  accent?: string;
  widthClass?: string;
  opacityClass?: string;
  objectPosition?: string;
  fit?: "cover" | "contain";
}) {
  return (
    <div
      aria-hidden
      className={`pointer-events-none select-none absolute inset-y-0 right-0 ${widthClass} overflow-hidden rounded-r-[inherit]`}
      style={{
        WebkitMaskImage:
          "linear-gradient(to left, rgba(0,0,0,1) 0%, rgba(0,0,0,0.88) 58%, rgba(0,0,0,0) 100%)",
        maskImage:
          "linear-gradient(to left, rgba(0,0,0,1) 0%, rgba(0,0,0,0.88) 58%, rgba(0,0,0,0) 100%)",
      }}
    >
      {accent && (
        <div
          className="absolute inset-0"
          style={{
            background: `radial-gradient(circle at 78% 48%, ${accent}30, transparent 74%)`,
          }}
        />
      )}
      <img
        src={src}
        alt=""
        loading="lazy"
        onError={(e) => {
          e.currentTarget.style.display = "none";
        }}
        className={`w-full h-full ${
          fit === "contain" ? "object-contain p-1 object-right" : "object-cover"
        } transition-all duration-300 group-hover:scale-105 ${opacityClass}`}
        style={fit === "contain" ? undefined : { objectPosition }}
      />
    </div>
  );
}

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
  if (days > 0) return `剩 ${days} 天 ${hours} 小时`;
  return `剩 ${hours} 小时`;
}

export function HomeDashboardView() {
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const boundWindow = useAppStore((s) => s.boundWindow);
  const starMonitor = useAppStore((s) => s.starMonitor);
  const staminaProfile = useAppStore((s) => s.staminaProfile);
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";
  const accounts = useAppStore((s) => s.accounts);
  const accountSync = useAppStore((s) => s.accountSync);
  const runFullAccountSync = useAppStore((s) => s.runFullAccountSync);
  const cancelFullAccountSync = useAppStore((s) => s.cancelFullAccountSync);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const appLogs = useAppStore((s) => s.appLogs);

  const [nowMs, setNowMs] = useState(() => Date.now());
  const [refreshing, setRefreshing] = useState(false);

  const [weekly, setWeekly] = useState<WeeklyResourceSnapshot | null>(null);
  const [versionSchedule, setVersionSchedule] = useState<VersionScheduleData>(
    DEFAULT_VERSION_SCHEDULE,
  );
  const [catalog, setCatalog] = useState<KiboCatalogItem[]>([]);
  const [kiboProgress, setKiboProgress] = useState<KiboProgressEntry[]>([]);
  const [gachaUid, setGachaUid] = useState<string | null>(null);
  const [gachaSummary, setGachaSummary] = useState<GachaOverviewAnalysis | null>(null);
  const [autoTask, setAutoTask] = useState<AutoTaskStatus>(DEFAULT_AUTO_TASK_STATUS);

  const loadDashboardData = useCallback(async () => {
    setRefreshing(true);
    try {
      const [weeklyRes, catalogRes, kiboRes, gachaAccounts, taskStatus] =
        await Promise.all([
          staminaBridge.loadWeeklyResources().catch(() => null),
          fetch("/kibo-assets/kibo-catalog.json")
            .then((r) => r.json() as Promise<KiboCatalogFile>)
            .catch(() => null),
          kiboBridge.listProgress().catch(() => [] as KiboProgressEntry[]),
          gachaBridge.listAccounts().catch(() => []),
          autoTaskBridge.getStatus().catch(() => DEFAULT_AUTO_TASK_STATUS),
        ]);

      if (weeklyRes) setWeekly(weeklyRes);
      setVersionSchedule(staminaBridge.loadVersionSchedule());
      if (catalogRes?.items) setCatalog(catalogRes.items);
      setKiboProgress(kiboRes);
      setAutoTask(taskStatus);

      if (gachaAccounts.length > 0) {
        const primary =
          gachaAccounts.find((a) => a.uid === activeUid) ?? gachaAccounts[0];
        setGachaUid(primary.uid);
        const recs = await gachaBridge.loadRecords(primary.uid).catch(() => []);
        setGachaSummary(analyzeGachaRecords(recs));
      } else {
        setGachaUid(null);
        setGachaSummary(null);
      }
    } finally {
      setRefreshing(false);
    }
  }, [activeUid]);

  useEffect(() => {
    void loadDashboardData();
  }, [loadDashboardData, activeUid]);

  // Reload snapshot automatically whenever one-click sync finishes
  useEffect(() => {
    if (!accountSync.running && accountSync.finishedAtMs) {
      void loadDashboardData();
    }
  }, [accountSync.running, accountSync.finishedAtMs, loadDashboardData]);

  // Live 15s tick for stamina projection & countdown
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 15_000);
    return () => window.clearInterval(id);
  }, []);

  const staminaProj = useMemo(
    () =>
      projectStamina(
        staminaProfile.currentValue,
        staminaProfile.maxValue,
        staminaProfile.regenSeconds,
        staminaProfile.anchorUtcMs,
        nowMs,
      ),
    [staminaProfile, nowMs],
  );
  const staminaPct = Math.min(
    100,
    Math.round((staminaProj.current / Math.max(1, staminaProj.max)) * 100),
  );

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
      versionSchedule.events.filter((ev) => {
        const start = parseIsoMs(ev.startIso);
        const end = parseIsoMs(ev.endIso);
        return (!Number.isFinite(start) || nowMs >= start) && (!Number.isFinite(end) || nowMs <= end);
      }),
    [versionSchedule.events, nowMs],
  );

  const pinnedOrActiveKibos = useMemo(() => {
    return mergedKiboCatalog
      .filter((item) => {
        const p = kiboMap.get(item.id);
        if (!p) return false;
        const done =
          (p.skillCasts ?? 0) >= (p.targetCasts ?? 50) &&
          (p.starBondCount ?? 0) >= (p.starBondTarget ?? 5);
        return !done && (p.pinned || (p.skillCasts ?? 0) > 0 || (p.starBondCount ?? 0) > 0);
      })
      .sort((a, b) => Number(Boolean(kiboMap.get(b.id)?.pinned)) - Number(Boolean(kiboMap.get(a.id)?.pinned)))
      .slice(0, 3);
  }, [mergedKiboCatalog, kiboMap]);

  const versionEndMs = parseIsoMs(versionSchedule.currentVersionEndIso);
  const syncElapsedSec =
    accountSync.startedAtMs && accountSync.running
      ? Math.max(0, Math.floor((nowMs - accountSync.startedAtMs) / 1000))
      : null;

  const QUICK_MODULES: Array<{
    id: NavModuleId;
    title: string;
    desc: string;
    icon: typeof MapIcon;
  }> = [
    { id: "map", title: "外置地图助手", desc: "坐标同步与路线导出", icon: MapIcon },
    { id: "kibo", title: "奇波图鉴助手", desc: "星结 5 次与技能 50 次", icon: BookOpen },
    { id: "character", title: "角色养成", desc: "套装副本与毕业奇波", icon: Users },
    { id: "autotask", title: "自动任务", desc: "自动刷地图Boss 与刷奇波技能次数", icon: Bot },
  ];

  const recentLogs = appLogs.slice(-3).reverse();

  return (
    <div className="h-full w-full flex flex-col overflow-y-auto px-6 py-5 gap-4">
      {/* Header Row with Prominent One-Click Account Sync CTA */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-4">
        <div className="flex items-center gap-3">
          <h1 className="text-[22px] font-bold text-[var(--text-primary)] tracking-tight">
            账号总览
          </h1>
          <span
            className="h-7 px-3 rounded-full border text-[12.5px] font-semibold inline-flex items-center gap-1.5 tabular"
            style={{
              backgroundColor: "var(--bg-active)",
              borderColor: "var(--accent)",
              color: "var(--accent)",
            }}
          >
            <span>
              {(() => {
                const found = accounts.find((a) => a.uid === activeUid);
                if (found?.label && found.label !== `UID ${activeUid}`) {
                  return `${found.label}${activeUid !== "default" ? ` · ${activeUid}` : ""}`;
                }
                return activeUid === "default" ? "默认账号" : `UID ${activeUid}`;
              })()}
            </span>
          </span>
          <span
            className="h-7 px-3 rounded-full border text-[12.5px] font-medium inline-flex items-center gap-1.5"
            style={{
              backgroundColor:
                boundWindow.bound && boundWindow.isAlive
                  ? "var(--success-soft)"
                  : "var(--bg-elevated)",
              borderColor:
                boundWindow.bound && boundWindow.isAlive
                  ? "rgba(21, 128, 61, 0.25)"
                  : "var(--border-subtle)",
              color:
                boundWindow.bound && boundWindow.isAlive
                  ? "var(--success)"
                  : "var(--text-secondary)",
            }}
          >
            <Gamepad2 className="w-3.5 h-3.5" />
            <span>
              {boundWindow.bound && boundWindow.isAlive
                ? `已连接游戏 (${boundWindow.width}×${boundWindow.height})`
                : "未连接游戏窗口（可点右上角启动游戏）"}
            </span>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={refreshing}
            onClick={() => void loadDashboardData()}
            className="h-10 px-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-hover)] text-[13.5px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${refreshing ? "animate-spin" : ""}`} />
            <span>刷新面板</span>
          </button>

          {accountSync.running ? (
            <button
              type="button"
              onClick={() => void cancelFullAccountSync()}
              className="h-10 px-4 rounded-xl text-[13.5px] font-semibold inline-flex items-center gap-2 cursor-pointer"
              style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
            >
              <Square className="w-3.5 h-3.5" />
              <span>暂停录入 ({pauseKey})</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void runFullAccountSync()}
              className="h-10 px-4.5 rounded-xl text-[14px] font-semibold inline-flex items-center gap-2 cursor-pointer"
              style={{
                backgroundColor: "var(--accent)",
                color: "var(--accent-fg)",
                boxShadow: "var(--shadow-card)",
              }}
            >
              <DatabaseZap className="w-4 h-4" />
              <span>一键录入账号数据</span>
              <span className="px-1.5 py-0.5 rounded bg-black/15 text-[11px] font-semibold">
                {pauseKey} 暂停
              </span>
            </button>
          )}
        </div>
      </div>

      {/* Prominent Waiting Prompt Banner During or Right After Account Sync */}
      {(accountSync.running || accountSync.phase === "done" || accountSync.phase === "error") && (
        <div
          className="rounded-xl border px-4 py-3.5 flex flex-wrap items-center justify-between gap-4"
          style={{
            backgroundColor: accountSync.running
              ? "var(--bg-active)"
              : accountSync.phase === "done"
                ? "var(--success-soft)"
                : "var(--warning-soft)",
            borderColor: accountSync.running
              ? "var(--accent)"
              : accountSync.phase === "done"
                ? "rgba(21, 128, 61, 0.3)"
                : "var(--warning)",
          }}
        >
          <div className="flex items-start gap-3 min-w-0">
            {accountSync.running ? (
              <Loader2 className="w-5 h-5 text-[var(--accent)] animate-spin shrink-0 mt-0.5" />
            ) : (
              <CheckCircle2
                className="w-5 h-5 shrink-0 mt-0.5"
                style={{
                  color: accountSync.phase === "done" ? "var(--success)" : "var(--warning)",
                }}
              />
            )}
            <div className="space-y-0.5 min-w-0">
              <div className="text-[14.5px] font-bold text-[var(--text-primary)] flex items-center gap-2">
                <span>{accountSync.message}</span>
                {syncElapsedSec !== null && (
                  <span className="text-[12px] font-medium text-[var(--text-secondary)] tabular">
                    已耗时 {syncElapsedSec} 秒
                  </span>
                )}
              </div>
              <div className="text-[13px] text-[var(--text-secondary)]">
                {accountSync.detail}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2 text-[12px] font-medium shrink-0">
            <span
              className="px-2.5 py-1 rounded-lg border"
              style={{
                backgroundColor:
                  accountSync.phase === "resources" ? "var(--accent)" : "var(--bg-panel)",
                borderColor: "var(--border-subtle)",
                color:
                  accountSync.phase === "resources"
                    ? "var(--accent-fg)"
                    : "var(--text-secondary)",
              }}
            >
              等级经验 · 体力与周常
            </span>
          </div>
        </div>
      )}

      {/* 玩家名片风格：账号等级 / 经验 / 家园等级 */}
      <AccountLevelBanner
        weekly={weekly}
        uid={activeUid}
        onClick={() => setActiveModule("stamina")}
      />

      {/* Row 1: 4 Real Data Summary Cards */}
      <div className="shrink-0 grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3.5">
        {/* Card 1: Stamina + Weekly Resources */}
        <button
          type="button"
          onClick={() => setActiveModule("stamina")}
          className="az-card p-5 text-left hover:border-[var(--border-strong)] cursor-pointer flex flex-col justify-between gap-3.5"
        >
          <div className="flex items-center justify-between">
            <span className="text-[14.5px] font-semibold text-[var(--text-secondary)] flex items-center gap-1.5">
              <Zap className="w-4 h-4 text-[var(--accent)]" />
              <span>体力与周常情况</span>
            </span>
            <ArrowRight className="w-4 h-4 text-[var(--text-muted)]" />
          </div>

          <div className="space-y-2.5">
            <div className="flex items-baseline justify-between tabular">
              <span className="text-[28px] font-bold text-[var(--text-primary)] leading-none">
                {staminaProj.current}
                <span className="text-[15px] font-normal text-[var(--text-muted)]">
                  {" "}
                  / {staminaProj.max}
                </span>
              </span>
              <span className="text-[13px] text-[var(--text-secondary)]">
                {staminaProj.isFull
                  ? "体力已满"
                  : `${formatDurationHms(staminaProj.secondsToFull)} 后回满`}
              </span>
            </div>

            <div className="h-2 w-full rounded-full bg-[var(--bg-elevated)] overflow-hidden">
              <div
                className="h-full rounded-full"
                style={{
                  width: `${staminaPct}%`,
                  backgroundColor: staminaProj.isFull ? "var(--danger)" : "var(--accent)",
                }}
              />
            </div>

            <div className="pt-0.5 flex flex-wrap items-center gap-2 text-[13px] text-[var(--text-secondary)] tabular">
              <span className="px-2.5 py-0.5 rounded-md bg-[var(--bg-elevated)]">
                往厄残影还差 {weekly?.remnantRemaining ?? "--"}/{weekly?.remnantTotal ?? 3}
              </span>
              <span className="px-2.5 py-0.5 rounded-md bg-[var(--bg-elevated)] flex items-center gap-1">
                <Gem className="w-3.5 h-3.5 text-[var(--accent)]" />
                蓝 {weekly?.blueKeystones ?? "--"} · 金 {weekly?.goldKeystones ?? "--"}
              </span>
            </div>
          </div>
        </button>

        {/* Card 2: Kibo Codex Progress */}
        <button
          type="button"
          onClick={() => setActiveModule("kibo")}
          className="az-card p-5 text-left hover:border-[var(--border-strong)] cursor-pointer flex flex-col justify-between gap-3.5"
        >
          <div className="flex items-center justify-between">
            <span className="text-[14.5px] font-semibold text-[var(--text-secondary)] flex items-center gap-1.5">
              <BookOpen className="w-4 h-4 text-[var(--accent)]" />
              <span>奇波图鉴进度</span>
            </span>
            <ArrowRight className="w-4 h-4 text-[var(--text-muted)]" />
          </div>

          <div className="space-y-2.5">
            <div className="flex items-baseline justify-between tabular">
              <span className="text-[28px] font-bold text-[var(--text-primary)] leading-none">
                {kiboStats.bothCompletedCount}
                <span className="text-[15px] font-normal text-[var(--text-muted)]">
                  {" "}
                  / {kiboStats.totalSpecies} 双满
                </span>
              </span>
              <span className="text-[13.5px] font-semibold text-[var(--accent)]">
                {kiboStats.completionPct}%
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2 text-[13px] tabular">
              <div className="px-2.5 py-1 rounded-md bg-[var(--bg-elevated)] text-[var(--text-secondary)] flex items-center justify-between">
                <span className="flex items-center gap-1">
                  <Heart className="w-3.5 h-3.5 text-[var(--warning)]" />
                  星结未满
                </span>
                <span className="font-bold text-[var(--warning)]">
                  {kiboStats.starBondPendingCount}
                </span>
              </div>
              <div className="px-2.5 py-1 rounded-md bg-[var(--bg-elevated)] text-[var(--text-secondary)] flex items-center justify-between">
                <span>技能未满</span>
                <span className="font-bold text-[var(--accent)]">
                  {kiboStats.skillPendingCount}
                </span>
              </div>
            </div>

            <div className="text-[13px] text-[var(--text-muted)] tabular">
              {kiboProgress.length > 0
                ? `已录入 ${kiboProgress.length} 只图鉴档案`
                : "暂未录入实机图鉴，前往图鉴助手扫描"}
            </div>
          </div>
        </button>

        {/* Card 3: Gacha Overview */}
        <button
          type="button"
          onClick={() => setActiveModule("gacha")}
          className="az-card p-5 text-left hover:border-[var(--border-strong)] cursor-pointer flex flex-col justify-between gap-3.5"
        >
          <div className="flex items-center justify-between">
            <span className="text-[14.5px] font-semibold text-[var(--text-secondary)] flex items-center gap-1.5">
              <Sparkles className="w-4 h-4 text-[var(--star)]" />
              <span>抽卡记录统计</span>
            </span>
            <ArrowRight className="w-4 h-4 text-[var(--text-muted)]" />
          </div>

          {gachaSummary && gachaSummary.totalPulls > 0 ? (
            <div className="space-y-2.5">
              <div className="flex items-baseline justify-between tabular">
                <span className="text-[28px] font-bold text-[var(--text-primary)] leading-none">
                  {gachaSummary.totalPulls}
                  <span className="text-[15px] font-normal text-[var(--text-muted)]"> 抽</span>
                </span>
                <span
                  className="px-2.5 py-0.5 rounded-full text-[12.5px] font-semibold border"
                  style={{
                    backgroundColor: gachaSummary.overallLuckTitle.bg,
                    borderColor: gachaSummary.overallLuckTitle.border,
                    color: gachaSummary.overallLuckTitle.color,
                  }}
                >
                  {gachaSummary.overallLuckTitle.title}
                </span>
              </div>

              <div className="flex items-center justify-between text-[13px] text-[var(--text-secondary)] tabular">
                <span>五星总计：{gachaSummary.fiveStarCount} 个</span>
                <span>
                  平均出金：
                  {gachaSummary.overallAvgFiveStarPity !== null
                    ? `${gachaSummary.overallAvgFiveStarPity.toFixed(1)} 抽`
                    : "--"}
                </span>
              </div>
              <div className="text-[13px] text-[var(--text-muted)] truncate tabular">
                当前 UID：{gachaUid}
              </div>
            </div>
          ) : (
            <div className="space-y-1.5 py-2">
              <div className="text-[17px] font-semibold text-[var(--text-primary)]">
                暂无本地抽卡记录
              </div>
              <div className="text-[13.5px] text-[var(--text-muted)]">
                支持小助手抓包导入或游戏内全池采集
              </div>
            </div>
          )}
        </button>

        {/* Card 4: Star Monitor & Background Auto-Task */}
        <button
          type="button"
          onClick={() => setActiveModule(autoTask.running ? "autotask" : "star_calendar")}
          className="az-card p-5 text-left hover:border-[var(--border-strong)] cursor-pointer flex flex-col justify-between gap-3.5"
        >
          <div className="flex items-center justify-between">
            <span className="text-[14.5px] font-semibold text-[var(--text-secondary)] flex items-center gap-1.5">
              <Activity className="w-4 h-4 text-[var(--success)]" />
              <span>监控与自动任务</span>
            </span>
            <ArrowRight className="w-4 h-4 text-[var(--text-muted)]" />
          </div>

          <div className="space-y-2.5">
            <div className="flex items-baseline justify-between tabular">
              <span className="text-[28px] font-bold text-[var(--text-primary)] leading-none">
                {starMonitor.todayCount}
                <span className="text-[15px] font-normal text-[var(--text-muted)]"> 只今日星彩</span>
              </span>
              <span
                className="text-[13px] font-semibold"
                style={{ color: starMonitor.enabled ? "var(--success)" : "var(--text-muted)" }}
              >
                {starMonitor.enabled ? "监控开启中" : "监控未开启"}
              </span>
            </div>

            <div className="px-3 py-1.5 rounded-lg bg-[var(--bg-elevated)] text-[13px] text-[var(--text-secondary)] flex items-center justify-between gap-2">
              <span className="truncate">
                自动任务：{autoTask.running ? autoTask.activeTaskName || "执行中" : "待机"}
              </span>
              <span className="font-semibold text-[var(--text-primary)] shrink-0">
                {autoTask.running ? "运行中" : "就绪"}
              </span>
            </div>

            <div className="text-[13px] text-[var(--text-muted)] tabular truncate">
              版本 {versionSchedule.currentVersionName}
              {Number.isFinite(versionEndMs) ? ` · ${formatRemainDays(versionEndMs - nowMs)}` : ""}
            </div>
          </div>
        </button>
      </div>

      {/* Row 2: Stretches to Fill Full Remaining Window Height with Larger, Airy Typography */}
      <div className="flex-1 min-h-[340px] grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Left 7 cols */}
        <section className="lg:col-span-7 az-card p-5 flex flex-col gap-4">
          <div className="shrink-0 flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
            <h2 className="text-[17px] font-bold text-[var(--text-primary)]">
              当前周常与版本活动动态
            </h2>
            <button
              type="button"
              onClick={() => setActiveModule("stamina")}
              className="text-[13.5px] font-medium text-[var(--accent)] hover:underline cursor-pointer"
            >
              查看完整日程 →
            </button>
          </div>

          <div className="flex-1 grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Ongoing Events (Fewer, larger cards) */}
            <div className="az-subpanel p-4 flex flex-col gap-3">
              <div className="text-[15px] font-bold text-[var(--text-primary)]">
                进行中版本活动 ({ongoingEvents.length})
              </div>
              {ongoingEvents.length === 0 ? (
                <div className="flex-1 flex items-center text-[14px] text-[var(--text-muted)]">
                  暂无进行中活动
                </div>
              ) : (
                <div className="flex-1 flex flex-col justify-between gap-2.5">
                  {ongoingEvents.slice(0, 3).map((ev) => {
                    const endMs = parseIsoMs(ev.endIso);
                    const isBanner = ev.tag === "卡池";
                    const art = isBanner ? resolveEventArtwork(ev) : null;
                    return (
                      <div
                        key={ev.id}
                        className="group relative overflow-hidden flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3 flex flex-col justify-center gap-1 transition-colors hover:border-[var(--border-strong)]"
                      >
                        {art && (
                          <CardBackdropArt
                            src={art.src}
                            accent={art.accent}
                            widthClass="w-[50%]"
                            opacityClass="opacity-[0.52] group-hover:opacity-[0.68]"
                          />
                        )}
                        <div className="relative z-10 text-[14.5px] font-semibold text-[var(--text-primary)] truncate pr-6">
                          {ev.name}
                        </div>
                        <div className="relative z-10 flex items-center justify-between text-[13px] tabular">
                          <span className="text-[var(--text-muted)]">{ev.tag}</span>
                          <span className="font-semibold text-[var(--accent)]">
                            {Number.isFinite(endMs) ? formatRemainDays(endMs - nowMs) : "--"}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Active Kibo Todo (Fewer, larger cards) */}
            <div className="az-subpanel p-4 flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <span className="text-[15px] font-bold text-[var(--text-primary)]">
                  本周周常与图鉴待办
                </span>
                <button
                  type="button"
                  onClick={() => setActiveModule("kibo")}
                  className="text-[13.5px] font-medium text-[var(--accent)] hover:underline cursor-pointer"
                >
                  去图鉴 →
                </button>
              </div>

              <div className="flex-1 flex flex-col justify-between gap-2.5">
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3 flex items-center justify-between gap-3">
                  <span className="text-[14.5px] font-semibold text-[var(--text-primary)]">
                    往厄残影周常
                  </span>
                  <span className="text-[13.5px] font-semibold text-[var(--accent)] tabular">
                    还差 {weekly?.remnantRemaining ?? "--"} / {weekly?.remnantTotal ?? 3} 次
                  </span>
                </div>

                {pinnedOrActiveKibos.length === 0 ? (
                  <div className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-4 flex flex-col justify-center gap-1.5">
                    <div className="text-[14.5px] font-semibold text-[var(--text-primary)]">
                      暂未录入星临图志记录
                    </div>
                    <div className="text-[13.5px] text-[var(--text-secondary)] leading-relaxed">
                      前往「奇波图鉴助手」执行扫描或增量更新后，会自动展示待刷星结与技能的奇波。
                    </div>
                  </div>
                ) : (
                  pinnedOrActiveKibos.slice(0, 2).map((item) => {
                    const p = kiboMap.get(item.id);
                    const codexLabel = p?.codexNo || item.codexNo || "";
                    return (
                      <div
                        key={item.id}
                        className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3 flex flex-col justify-center gap-1 tabular"
                      >
                        <div className="text-[14.5px] font-semibold text-[var(--text-primary)] truncate">
                          {codexLabel ? `${codexLabel} ` : ""}
                          {item.name}
                        </div>
                        <div className="text-[13px] text-[var(--text-secondary)]">
                          星结 {p?.starBondCount ?? 0} / 5 次 · 主动技能 {p?.skillCasts ?? 0} / 50 次
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          </div>
        </section>

        {/* Right 5 cols: 4 Larger Quick Cards + Spacious Recent Logs */}
        <section className="lg:col-span-5 az-card p-5 flex flex-col justify-between gap-4">
          <div className="shrink-0 flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
            <h2 className="text-[17px] font-bold text-[var(--text-primary)]">
              快捷入口与最近动态
            </h2>
            <button
              type="button"
              onClick={() => setActiveModule("logs")}
              className="text-[13.5px] font-medium text-[var(--accent)] hover:underline inline-flex items-center gap-1 cursor-pointer"
            >
              <ScrollText className="w-4 h-4" />
              <span>完整日志</span>
            </button>
          </div>

          <div className="grid grid-cols-2 gap-3">
            {QUICK_MODULES.map((m) => {
              const Icon = m.icon;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setActiveModule(m.id)}
                  className="p-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-left flex items-center gap-3 cursor-pointer"
                >
                  <span className="w-10 h-10 rounded-xl bg-[var(--bg-panel)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)] shrink-0">
                    <Icon className="w-5 h-5" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[14.5px] font-bold text-[var(--text-primary)] truncate">
                      {m.title}
                    </div>
                    <div className="text-[12.5px] text-[var(--text-muted)] truncate mt-0.5">
                      {m.desc}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>

          <div className="flex-1 az-subpanel p-4 flex flex-col justify-center gap-2.5">
            <div className="text-[14px] font-bold text-[var(--text-secondary)]">
              最近运行记录
            </div>
            {recentLogs.length === 0 ? (
              <div className="text-[13.5px] text-[var(--text-muted)]">暂无最近操作记录</div>
            ) : (
              recentLogs.map((log) => (
                <div
                  key={log.id}
                  className="text-[13.5px] flex items-baseline gap-2.5 leading-snug"
                >
                  <span className="text-[12.5px] text-[var(--text-muted)] tabular shrink-0">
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
