import { CombatPresetSelect } from "@/modules/autotask/CombatPresetSelect";
import { sendSingleIfConnected } from "@/modules/autotask/childQueueStart";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpToLine,
  Check,
  Play,
  RotateCcw,
  Swords,
} from "lucide-react";
import {
  autoTaskBridge,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
} from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import {
  BOSS_REGION_ORDER_VERSION,
  applyBossBatchSelection,
  clampBossRounds,
  mapBossCatalog,
  mapBossQueue,
  loadSavedBossQueueConfig,
  moveBossQueueItem,
  resolveActiveBossQueue,
  saveBossQueueConfig,
  setBossQueueEntryRounds,
  sortBossQueueByRegion,
  toggleBossQueueEntry,
  type BossCatalogEntry,
  type BossQueueConfig,
} from "@/utils/bossQueue";
import {
  resolveVerifiedBossDailyCount,
  summarizeVerifiedBossDailyCounts,
  type BossDailyCountsPayload,
} from "@/utils/bossDailyCounts";
import { LogActionButton, TaskLogPanel, TaskStatusBar } from "./autoTaskShared";
import { loadKiboCatalog } from "@/services/wikiData";

const ELEMENT_CHIP: Record<string, { bg: string; fg: string }> = {
  火: { bg: "rgba(239, 68, 68, 0.12)", fg: "#dc2626" },
  水: { bg: "rgba(59, 130, 246, 0.12)", fg: "#2563eb" },
  木: { bg: "rgba(22, 163, 74, 0.12)", fg: "#15803d" },
  地: { bg: "rgba(180, 83, 9, 0.12)", fg: "#b45309" },
  雷: { bg: "rgba(139, 92, 246, 0.12)", fg: "#7c3aed" },
  风: { bg: "rgba(13, 148, 136, 0.12)", fg: "#0f766e" },
  光: { bg: "rgba(217, 119, 6, 0.14)", fg: "#b45309" },
  暗: { bg: "rgba(71, 85, 105, 0.14)", fg: "#475569" },
};

const REGION_LABEL: Record<string, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯城邦",
};

import {
  COMBAT_CLASS_OPTIONS,
  DEFAULT_BOSS_COMBAT_CONFIG,
  FIRST_SLOT_MODES,
  buildMapBossPayload,
  loadAutoCombatConfig,
  loadBossCombatConfig,
  resolveEffectiveBossCombat,
  saveBossCombatConfig,
  type AutoCombatConfig,
  type BossCombatConfig,
} from "./autoCombatConfig";

interface MapBossPanelProps {
  status: AutoTaskStatus;
  onStatus: (next: AutoTaskStatus) => void;
  onStop: () => void;
  checkpoints: AutoTaskCheckpoint[];
  onRefreshCheckpoints: () => Promise<void>;
  emergencyHotkey: string;
}

/** 地图 Boss：独立页面（选怪队列、职业策略和任务日志） */
export function MapBossPanel({
  status,
  onStatus,
  onStop,
  checkpoints,
  onRefreshCheckpoints,
  emergencyHotkey,
}: MapBossPanelProps) {
  const notify = useAppStore((s) => s.notify);

  const [bossCatalog, setBossCatalog] = useState<BossCatalogEntry[]>([]);
  const [bossConfig, setBossConfig] = useState<BossQueueConfig>(() => loadSavedBossQueueConfig());
  const [globalCombat, setGlobalCombat] = useState<AutoCombatConfig>(() => loadAutoCombatConfig());
  const [bossCombat, setBossCombat] = useState<BossCombatConfig>(() => loadBossCombatConfig());
  const [catalogLoaded, setCatalogLoaded] = useState(false);
  const [dailyCounts, setDailyCounts] = useState<BossDailyCountsPayload | null>(null);

  const effectiveBossCombat = useMemo(
    () => resolveEffectiveBossCombat(globalCombat, bossCombat),
    [globalCombat, bossCombat],
  );

  const updateBossCombat = (patch: Partial<BossCombatConfig>) => {
    setBossCombat((prev) => {
      const base: BossCombatConfig = prev.useGlobalDefault
        ? {
            useGlobalDefault: false,
            enabled: globalCombat.enabled,
            firstSlotOnly: globalCombat.firstSlotOnly,
            firstSlotMode: globalCombat.firstSlotMode,
            slotClasses: [...globalCombat.slotClasses],
            autoDodgeFlash: globalCombat.autoDodgeFlash,
          }
        : { ...prev, useGlobalDefault: false, slotClasses: [...prev.slotClasses] };
      const next = saveBossCombatConfig({ ...base, ...patch, useGlobalDefault: false });
      return next;
    });
  };

  const resetBossCombatToGlobal = () => {
    const next = saveBossCombatConfig({
      ...DEFAULT_BOSS_COMBAT_CONFIG,
      slotClasses: [...DEFAULT_BOSS_COMBAT_CONFIG.slotClasses],
      useGlobalDefault: true,
    });
    setBossCombat(next);
  };

  const refreshDailyCounts = useCallback(async () => {
    try {
      const data = await autoTaskBridge.getBossDailyCounts();
      setDailyCounts(data);
    } catch {
      // Ignore transient read errors while writer replaces file.
    }
  }, []);

  useEffect(() => {
    let unlisten: (() => void) | null = null;
    void refreshDailyCounts();
    void autoTaskBridge.subscribeBossDailyCountsUpdated(() => {
      void refreshDailyCounts();
    }).then((fn) => {
      unlisten = fn;
    });
    const onFocus = () => void refreshDailyCounts();
    window.addEventListener("focus", onFocus);
    // Light poll so background child-session runs also reflect updated counts live.
    const timer = window.setInterval(() => {
      void refreshDailyCounts();
    }, 3500);
    return () => {
      unlisten?.();
      window.removeEventListener("focus", onFocus);
      window.clearInterval(timer);
    };
  }, [refreshDailyCounts]);

  useEffect(() => {
    const syncCombatCfg = () => {
      setGlobalCombat(loadAutoCombatConfig());
      setBossCombat(loadBossCombatConfig());
    };
    window.addEventListener("focus", syncCombatCfg);
    window.addEventListener("storage", syncCombatCfg);
    return () => {
      window.removeEventListener("focus", syncCombatCfg);
      window.removeEventListener("storage", syncCombatCfg);
    };
  }, []);

  const bossCheckpoint = checkpoints.find((c) => c.taskId === "map_boss");

  // Load official Boss list from kibo-catalog.json and reconcile persisted order
  useEffect(() => {
    let cancelled = false;
    void loadKiboCatalog()
      .then((data: { items?: unknown[] }) => {
        if (cancelled) return;
        const catalog = mapBossCatalog(Array.isArray(data.items) ? data.items : []);
        setBossCatalog(catalog);
        setBossConfig((prev) => {
          const next = {
            ...prev,
            regionFilter: "all" as const,
            regionOrderVersion: BOSS_REGION_ORDER_VERSION,
            queue: mapBossQueue(catalog, prev),
          };
          saveBossQueueConfig(next);
          return next;
        });
        setCatalogLoaded(true);
      })
      .catch(() => {
        if (!cancelled) setCatalogLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const updateBossConfig = (updater: (prev: BossQueueConfig) => BossQueueConfig) => {
    setBossConfig((prev) => {
      const next = updater(prev);
      saveBossQueueConfig(next);
      return next;
    });
  };

  const bossMap = useMemo(() => new Map(bossCatalog.map((b) => [b.id, b])), [bossCatalog]);

  const activeQueue = useMemo(
    () => resolveActiveBossQueue(bossCatalog, bossConfig.queue),
    [bossCatalog, bossConfig.queue],
  );

  const orderByBossId = useMemo(() => {
    const map = new Map<string, number>();
    for (const step of activeQueue) {
      map.set(step.boss.id, step.order);
    }
    return map;
  }, [activeQueue]);

  const visibleEntries = bossConfig.queue.filter(entry => bossMap.has(entry.id));

  const totalPlannedKills = useMemo(
    () => activeQueue.reduce((sum, s) => sum + s.rounds, 0),
    [activeQueue],
  );

  const dailySummary = useMemo(
    () =>
      summarizeVerifiedBossDailyCounts(
        dailyCounts,
        bossCatalog.map((b) => b.name),
      ),
    [bossCatalog, dailyCounts],
  );

  const startBoss = async (startStep = 0) => {
    const latestGlobal = loadAutoCombatConfig();
    const latestBoss = loadBossCombatConfig();
    setGlobalCombat(latestGlobal);
    setBossCombat(latestBoss);
    const combatCfg = resolveEffectiveBossCombat(latestGlobal, latestBoss);
    if (!combatCfg.enabled) {
      notify("请先在右侧「自动刷 Boss 策略」中开启刷 Boss 自动战斗开关");
      return;
    }
    if (!activeQueue.length) {
      notify("请先选择要刷的地图Boss");
      return;
    }
    const queueSummary = activeQueue.map(s => `${s.order}.${s.boss.name}×${s.rounds}`).join(" → ");
    const payload = buildMapBossPayload(queueSummary, combatCfg);
    try {
      if (await sendSingleIfConnected({section:"boss",taskId:payload,startStep})) return;
      const next = await autoTaskBridge.startTask(payload, startStep, false);
      onStatus(next);
    } catch (err) {
      notify(String(err));
    }
  };

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-4 overflow-hidden">
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Swords className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-[-0.015em]">
            刷地图 Boss
          </h1>
          <span className="h-6.5 px-2.5 rounded-md bg-[var(--bg-active)] text-[var(--accent)] text-[12.5px] font-semibold inline-flex items-center tabular">
            {activeQueue.length}/{bossCatalog.length} · 计划 {totalPlannedKills} 次
          </span>
          {dailySummary.verifiedCount > 0 && (
            <span
              title="仅统计今日已点开地图首领头像查证过剩余次数的首领"
              className="h-6.5 px-2.5 rounded-md border border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-400 text-[12.5px] font-semibold inline-flex items-center tabular"
            >
              {dailySummary.verifiedCount === dailySummary.totalCount
                ? `今日总剩 ${dailySummary.remaining}/${dailySummary.limit}`
                : `已查证 ${dailySummary.verifiedCount}/${dailySummary.totalCount} · 剩 ${dailySummary.remaining}/${dailySummary.limit}`}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {bossCheckpoint && (
            <button
              type="button"
              disabled={status.running || !activeQueue.length}
              onClick={() => void startBoss(bossCheckpoint.stepIndex)}
              className="h-9 px-3 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] disabled:opacity-40 flex items-center gap-1 cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>继续</span>
            </button>
          )}
          <button
            type="button"
            disabled={status.running || !activeQueue.length}
            onClick={() => void startBoss(0)}
            className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
          >
            <Play className="w-3.5 h-3.5" />
            <span>启动队列</span>
            <span className="px-1.5 py-0.2 rounded bg-black/15 text-[11px] font-semibold">
              {emergencyHotkey} 暂停
            </span>
          </button>
          <TaskStatusBar status={status} onStop={onStop} emergencyHotkey={emergencyHotkey} />
        </div>
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-1 grid-rows-2 lg:grid-rows-1 lg:grid-cols-12 gap-4 overflow-hidden">
        {/* 左：选怪与执行顺序 */}
        <section className="lg:col-span-7 min-h-0 min-w-0 az-card p-4 flex flex-col gap-3 overflow-y-auto">
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
            <h3 className="text-[15.5px] font-bold text-[var(--text-primary)]">
              可选首领 · {visibleEntries.length}
            </h3>

            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() =>
                  updateBossConfig((prev) => ({
                    ...prev,
                    queue: applyBossBatchSelection(prev.queue, bossCatalog, "all"),
                  }))
                }
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                全选
              </button>
              <button
                type="button"
                onClick={() =>
                  updateBossConfig((prev) => ({
                    ...prev,
                    queue: applyBossBatchSelection(prev.queue, bossCatalog, "none"),
                  }))
                }
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--danger)] cursor-pointer"
              >
                清空
              </button>
              <button
                type="button"
                onClick={() =>
                  updateBossConfig((prev) => ({
                    ...prev,
                    regionOrderVersion: BOSS_REGION_ORDER_VERSION,
                    queue: sortBossQueueByRegion(prev.queue, bossCatalog),
                  }))
                }
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                按地区排序
              </button>
              <button
                type="button"
                onClick={async () => {
                  await autoTaskBridge.resetBossDailyCounts();
                  setDailyCounts(null);
                  notify("已清空今日首领查证记录（默认隐藏，查证后显示）");
                }}
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                清空今日查证
              </button>
            </div>
          </div>

          {/* Filter + Global Options */}
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-3 text-[13px]">
            <div className="flex items-center gap-4">
              <div className="flex items-center gap-1.5">
                <span className="text-[var(--text-secondary)] text-[12.5px]">默认次数</span>
                <input
                  type="text"
                  inputMode="numeric"
                  maxLength={1}
                  value={String(bossConfig.defaultRounds)}
                  onChange={(e) => {
                    const digits = e.target.value.replace(/\D/g, "");
                    if (!digits) return;
                    const nextDefault = clampBossRounds(Number(digits), 5);
                    updateBossConfig((prev) => ({ ...prev, defaultRounds: nextDefault }));
                  }}
                  className="w-12 h-7.5 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-center tabular text-[13px] font-semibold text-[var(--text-primary)]"
                />
                <button
                  type="button"
                  onClick={() =>
                    updateBossConfig((prev) => ({
                      ...prev,
                      queue: prev.queue.map((item) => ({
                        ...item,
                        rounds: prev.defaultRounds,
                      })),
                    }))
                  }
                  className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  应用全部
                </button>
              </div>
            </div>
          </div>

          {/* Scrollable Ordered Queue List */}
          <div role="region" aria-label="可选首领" tabIndex={0}
            className="flex-1 min-h-40 overflow-y-scroll overscroll-contain pr-2 space-y-1.5 rounded-lg focus-visible:outline-[var(--accent)]"
            style={{ scrollbarGutter: "stable" }}>
            {!catalogLoaded ? (
              <div className="py-10 text-center text-[13px] text-[var(--text-muted)]">
                正在读取首领目录...
              </div>
            ) : visibleEntries.length === 0 ? (
              <div className="py-10 text-center text-[13px] text-[var(--text-muted)]">
                当前筛选下暂无首领
              </div>
            ) : (
              visibleEntries.map((entry) => {
                const boss = bossMap.get(entry.id);
                if (!boss) return null;
                const queueIdx = bossConfig.queue.findIndex((q) => q.id === entry.id);
                const execOrder = orderByBossId.get(entry.id);
                const elem = boss.elements[0] ?? "";
                const elemStyle = ELEMENT_CHIP[elem] ?? {
                  bg: "var(--bg-elevated)",
                  fg: "var(--text-secondary)",
                };
                const daily = resolveVerifiedBossDailyCount(dailyCounts, boss.name);
                const dailyTone =
                  daily && daily.remaining <= 0
                    ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400 border-emerald-500/25"
                    : daily && daily.remaining < daily.limit
                      ? "bg-blue-500/12 text-blue-600 dark:text-blue-400 border-blue-500/25"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]";
                const dailyTime = daily?.updatedAt ? daily.updatedAt.slice(11, 16) : "";
                const dailyTitle = daily
                  ? `已核对今日剩余 ${daily.remaining}/${daily.limit}${dailyTime ? `（${dailyTime}）` : ""}`
                  : "";

                return (
                  <div
                    key={boss.id}
                    className="rounded-xl border px-3 py-2 flex items-center justify-between gap-2.5"
                    style={{
                      backgroundColor: entry.enabled ? "var(--bg-panel)" : "var(--bg-elevated)",
                      borderColor: entry.enabled ? "var(--border-strong)" : "var(--border-subtle)",
                      opacity: entry.enabled ? 1 : 0.72,
                    }}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span
                        className="w-7 h-7 rounded-lg text-[12px] font-bold tabular flex items-center justify-center shrink-0"
                        style={{
                          backgroundColor: entry.enabled ? "var(--bg-active)" : "var(--bg-panel)",
                          color: entry.enabled ? "var(--accent)" : "var(--text-muted)",
                        }}
                      >
                        {execOrder ? `#${execOrder}` : "--"}
                      </span>

                      <button
                        type="button"
                        role="checkbox"
                        aria-label={boss.name}
                        aria-checked={entry.enabled}
                        onClick={() =>
                          updateBossConfig((prev) => ({
                            ...prev,
                            queue: toggleBossQueueEntry(prev.queue, boss.id),
                          }))
                        }
                        className="w-5 h-5 rounded-md border flex items-center justify-center shrink-0 cursor-pointer"
                        style={{
                          backgroundColor: entry.enabled ? "var(--accent)" : "var(--bg-panel)",
                          borderColor: entry.enabled ? "var(--accent)" : "var(--border-strong)",
                          color: "#FFFFFF",
                        }}
                        title={entry.enabled ? "点击跳过此 Boss" : "点击加入刷取队列"}
                      >
                        {entry.enabled && <Check className="w-3.5 h-3.5" />}
                      </button>

                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="text-[14px] font-semibold text-[var(--text-primary)] truncate">
                            {boss.name}
                          </span>
                          {["柯瑞夏", "阿玛尔蒂亚"].includes(boss.name) && (
                            <span className="text-[11.5px] text-[var(--accent)]">幻域兽</span>
                          )}
                          {elem && (
                            <span
                              className="px-1.5 py-0.2 rounded text-[11px] font-semibold"
                              style={{ backgroundColor: elemStyle.bg, color: elemStyle.fg }}
                            >
                              {elem}
                            </span>
                          )}
                          {boss.regions.map((r) => (
                            <span
                              key={r}
                              className="px-1.5 py-0.2 rounded bg-[var(--bg-elevated)] text-[11px] text-[var(--text-secondary)]"
                            >
                              {REGION_LABEL[r] ?? r}
                            </span>
                          ))}
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      {daily && (
                        <span
                          title={dailyTitle}
                          className={`h-7 px-2 rounded-lg border text-[11.5px] font-semibold tabular inline-flex items-center gap-1 shrink-0 ${dailyTone}`}
                        >
                          <span>
                            今日剩 {daily.remaining}/{daily.limit}
                          </span>
                          <Check className="w-3 h-3 shrink-0" />
                        </span>
                      )}
                      <div className="flex items-center gap-1">
                        <input
                          type="text"
                          inputMode="numeric"
                          maxLength={1}
                          aria-label={`${boss.name}刷取次数`}
                          value={String(entry.rounds)}
                          onChange={(e) => {
                            const digits = e.target.value.replace(/\D/g, "");
                            if (!digits) return;
                            updateBossConfig((prev) => ({
                              ...prev,
                              queue: setBossQueueEntryRounds(
                                prev.queue,
                                boss.id,
                                Number(digits),
                              ),
                            }));
                          }}
                          className="w-11 h-7 px-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-center tabular text-[13px] font-semibold text-[var(--text-primary)]"
                        />
                        <span className="text-[12px] text-[var(--text-muted)]">次</span>
                      </div>

                      <div className="flex items-center border border-[var(--border-subtle)] rounded-lg bg-[var(--bg-elevated)] p-0.5">
                        <button
                          type="button"
                          disabled={queueIdx <= 0}
                          onClick={() =>
                            updateBossConfig((prev) => ({
                              ...prev,
                              queue: moveBossQueueItem(prev.queue, boss.id, "top"),
                            }))
                          }
                          title="移到队列最前"
                          className="w-6 h-6 rounded flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                        >
                          <ArrowUpToLine className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={queueIdx <= 0}
                          onClick={() =>
                            updateBossConfig((prev) => ({
                              ...prev,
                              queue: moveBossQueueItem(prev.queue, boss.id, "up"),
                            }))
                          }
                          title="上移一位"
                          className="w-6 h-6 rounded flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                        >
                          <ArrowUp className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={queueIdx < 0 || queueIdx >= bossConfig.queue.length - 1}
                          onClick={() =>
                            updateBossConfig((prev) => ({
                              ...prev,
                              queue: moveBossQueueItem(prev.queue, boss.id, "down"),
                            }))
                          }
                          title="下移一位"
                          className="w-6 h-6 rounded flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                        >
                          <ArrowDown className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>

        </section>

        {/* 右：自动刷 Boss 策略 + 运行日志 */}
        <div className="lg:col-span-5 min-w-0 min-h-0 flex flex-col gap-3 overflow-y-auto [&>section]:flex-1 [&>section]:min-h-72">
          {/* 自动刷 Boss 策略（与自动刷闪策略保持一致，仅作用于刷地图 Boss，不影响全局默认设置） */}
          <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Swords className="w-4 h-4 text-[var(--accent)]" />
                <h3 className="text-[13px] font-semibold text-[var(--text-primary)]">自动刷 Boss 策略</h3>
                <span
                  className={`px-1.5 py-0.5 rounded-full text-[10.5px] font-semibold ${
                    bossCombat.useGlobalDefault
                      ? "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border border-[var(--border-subtle)]"
                      : "bg-[var(--accent)]/15 text-[var(--accent)] border border-[var(--accent)]/30"
                  }`}
                >
                  {bossCombat.useGlobalDefault ? "跟随全局默认" : "刷 Boss 独立设置"}
                </span>
              </div>
              {!bossCombat.useGlobalDefault && (
                <button
                  type="button"
                  disabled={status.running}
                  onClick={resetBossCombatToGlobal}
                  title="恢复为跟随「自动战斗」页的全局默认配置"
                  className="text-[11px] text-[var(--text-secondary)] hover:text-[var(--accent)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
                >
                  <RotateCcw className="w-3 h-3" />
                  跟随全局
                </button>
              )}
            </div>

            {/* 刷 Boss 自动战斗开关 */}
            <label className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 cursor-pointer">
              <span className="text-[12.5px] font-medium text-[var(--text-primary)]">启用刷 Boss 自动战斗</span>
              <input
                type="checkbox"
                disabled={status.running}
                checked={effectiveBossCombat.enabled}
                onChange={(e) => updateBossCombat({ enabled: e.target.checked })}
                className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
              />
            </label>

            {/* 只用一号位 */}
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 space-y-2">
              <label className="flex items-center gap-2 text-[12.5px] font-semibold text-[var(--text-primary)] cursor-pointer">
                <input
                  type="checkbox"
                  disabled={status.running}
                  checked={effectiveBossCombat.firstSlotOnly}
                  aria-expanded={effectiveBossCombat.firstSlotOnly}
                  onChange={(e) => updateBossCombat({ firstSlotOnly: e.target.checked })}
                  className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
                />
                <span>只用一号位</span>
              </label>
              {effectiveBossCombat.firstSlotOnly && (
                <div role="radiogroup" aria-label="刷 Boss 一号位攻击方式" className="flex flex-col gap-1.5 pl-1">
                  {FIRST_SLOT_MODES.map(({ value, label }) => (
                    <label
                      key={value}
                      className={`flex items-center gap-2 cursor-pointer rounded-lg border px-2.5 py-1.5 text-[12px] ${
                        effectiveBossCombat.firstSlotMode === value
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-medium"
                          : "border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-primary)]"
                      }`}
                    >
                      <input
                        type="radio"
                        disabled={status.running}
                        name="boss-first-slot-mode"
                        value={value}
                        checked={effectiveBossCombat.firstSlotMode === value}
                        className="accent-[var(--accent)]"
                        onChange={() => updateBossCombat({ firstSlotMode: value })}
                      />
                      <span>{label}</span>
                    </label>
                  ))}
                </div>
              )}
            </div>

            {/* 3人配队与角色设置 */}
            {!effectiveBossCombat.firstSlotOnly && (
              <div className="space-y-1.5">
                <span className="text-[11.5px] font-medium text-[var(--text-secondary)]">
                  刷 Boss 出战队伍（1 / 2 / 3 号位）
                </span>
                <CombatPresetSelect slots={effectiveBossCombat.slotClasses} onPick={slotClasses => updateBossCombat({ slotClasses })} disabled={status.running} />
                {([0, 1, 2] as const).map((idx) => (
                  <div key={idx} className="flex items-center gap-2">
                    <span className="w-11 shrink-0 text-[11.5px] font-semibold text-[var(--text-secondary)]">
                      {idx + 1} 号位
                    </span>
                    <select
                      disabled={status.running}
                      aria-label={`刷 Boss ${idx + 1} 号位角色`}
                      value={effectiveBossCombat.slotClasses[idx]}
                      onChange={(e) => {
                        const nextSlots: [string, string, string] = [...effectiveBossCombat.slotClasses];
                        nextSlots[idx] = e.target.value;
                        updateBossCombat({ slotClasses: nextSlots });
                      }}
                      className="flex-1 min-w-0 h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)] disabled:opacity-50"
                    >
                      {COMBAT_CLASS_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            )}

            {/* 红光闪避 / 黄光弹反 */}
            <label className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 cursor-pointer">
              <span className="text-[12px] font-medium text-[var(--text-primary)]">自动红光闪避与黄光弹反</span>
              <input
                type="checkbox"
                disabled={status.running || !effectiveBossCombat.enabled}
                checked={effectiveBossCombat.autoDodgeFlash}
                onChange={(e) => updateBossCombat({ autoDodgeFlash: e.target.checked })}
                className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
              />
            </label>
          </div>

          <TaskLogPanel
            status={status}
            headerExtra={
              <>
                {bossCheckpoint && (
                  <LogActionButton
                    icon="trash"
                    label="清除断点"
                    danger
                    onClick={() =>
                      void autoTaskBridge
                        .clearCheckpoint(bossCheckpoint.taskId)
                        .then(() => onRefreshCheckpoints())
                    }
                  />
                )}
                <LogActionButton
                  icon="refresh"
                  label="刷新"
                  onClick={() => void onRefreshCheckpoints()}
                />
              </>
            }
          />
        </div>
      </div>
    </div>
  );
}
