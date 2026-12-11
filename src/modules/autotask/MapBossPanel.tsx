import { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpToLine,
  Check,
  HelpCircle,
  Play,
  RotateCcw,
  Swords,
  Video,
} from "lucide-react";
import {
  autoTaskBridge,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
} from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import {
  applyBossBatchSelection,
  clampBossRounds,
  extractBossCatalog,
  loadSavedBossQueueConfig,
  matchesBossRegionFilter,
  moveBossQueueItem,
  reconcileBossQueue,
  resolveActiveBossQueue,
  saveBossQueueConfig,
  setBossQueueEntryRounds,
  toggleBossQueueEntry,
  type BossCatalogEntry,
  type BossQueueConfig,
  type BossRegionFilter,
} from "@/utils/bossQueue";
import { LogActionButton, SwitchRow, TaskLogPanel, TaskStatusBar } from "./autoTaskShared";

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

const BOSS_CLASSES_STORAGE_KEY = "aptools_boss_slot_classes_v1";
const BOSS_CLASS_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "auto", label: "通用自动（免配队）" },
  { value: "onslaught", label: "猛攻（主C长站场）" },
  { value: "break", label: "破坏（重击破防）" },
  { value: "burst", label: "爆发（速切爆发）" },
  { value: "amplify", label: "增幅（挂印增伤）" },
  { value: "support", label: "辅助（治疗护盾）" },
];

function loadSavedSlotClasses(): [string, string, string] {
  try {
    const raw = localStorage.getItem(BOSS_CLASSES_STORAGE_KEY);
    if (raw) {
      const arr = JSON.parse(raw);
      if (Array.isArray(arr) && arr.length === 3) {
        return [String(arr[0] || "auto"), String(arr[1] || "auto"), String(arr[2] || "auto")];
      }
    }
  } catch {
    // ignore
  }
  return ["auto", "auto", "auto"];
}

interface MapBossPanelProps {
  status: AutoTaskStatus;
  onStatus: (next: AutoTaskStatus) => void;
  onStop: () => void;
  checkpoints: AutoTaskCheckpoint[];
  onRefreshCheckpoints: () => Promise<void>;
  emergencyHotkey: string;
}

/** 地图 Boss：独立页面（选怪队列 + 职业策略 + 标定清单 + 自己的日志） */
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
  const [slotClasses, setSlotClasses] = useState<[string, string, string]>(() =>
    loadSavedSlotClasses(),
  );
  const [catalogLoaded, setCatalogLoaded] = useState(false);

  const bossCheckpoint = checkpoints.find((c) => c.taskId === "map_boss");

  const updateSlotClass = (idx: 0 | 1 | 2, val: string) => {
    setSlotClasses((prev) => {
      const next: [string, string, string] = [...prev] as [string, string, string];
      next[idx] = val;
      try {
        localStorage.setItem(BOSS_CLASSES_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // ignore
      }
      return next;
    });
  };

  // Load official Boss list from kibo-catalog.json and reconcile persisted order
  useEffect(() => {
    let cancelled = false;
    fetch("/kibo-assets/kibo-catalog.json")
      .then((res) => res.json())
      .then((data: { items?: unknown[] }) => {
        if (cancelled) return;
        const catalog = extractBossCatalog(Array.isArray(data.items) ? data.items : []);
        setBossCatalog(catalog);
        setBossConfig((prev) => {
          const next = {
            ...prev,
            queue: reconcileBossQueue(catalog, prev.queue, prev.defaultRounds),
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

  const visibleEntries = useMemo(
    () =>
      bossConfig.queue.filter((entry) => {
        const meta = bossMap.get(entry.id);
        return meta ? matchesBossRegionFilter(meta, bossConfig.regionFilter) : false;
      }),
    [bossConfig.queue, bossConfig.regionFilter, bossMap],
  );

  const totalPlannedKills = useMemo(
    () => activeQueue.reduce((sum, s) => sum + s.rounds, 0),
    [activeQueue],
  );

  const startBoss = async (startStep = 0) => {
    const queueSummary =
      activeQueue.length > 0
        ? activeQueue.map((s) => `${s.order}.${s.boss.name}×${s.rounds}`).join(" → ")
        : "当前追踪目标×1";
    const payload = `map_boss:${queueSummary}|classes=${slotClasses.join(",")}`;
    try {
      const next = await autoTaskBridge.startTask(payload, startStep, false);
      onStatus(next);
    } catch (err) {
      notify(String(err));
    }
  };

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-4 overflow-hidden">
      {/* 本任务自己的头部 */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-3.5">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <Swords size={20} />
          </div>
          <div>
            <div className="flex items-center gap-1.5">
              <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">
                地图 Boss 队列
              </h1>
              <span className="relative inline-flex items-center group/help shrink-0">
                <HelpCircle className="w-4 h-4 text-[var(--text-muted)] group-hover/help:text-[var(--accent)] transition-colors" />
                <span
                  role="tooltip"
                  className="pointer-events-none opacity-0 group-hover/help:opacity-100 transition-opacity duration-150 absolute left-1/2 -translate-x-1/2 top-full mt-2 z-50 w-56 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] px-3 py-2 shadow-lg text-left"
                >
                  <span className="block text-[12.5px] font-bold text-[var(--text-primary)]">
                    自动 Boss
                  </span>
                  <span className="block text-[12px] text-[var(--text-secondary)] mt-0.5 leading-snug">
                    获取奇波经验、材料和元素微粒
                  </span>
                </span>
              </span>
            </div>
            <p className="text-[12.5px] text-[var(--text-secondary)] tabular mt-0.5">
              已选 {activeQueue.length} / {bossCatalog.length} 个首领 · 共 {totalPlannedKills} 次
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {bossCheckpoint && (
            <button
              type="button"
              disabled={status.running}
              onClick={() => void startBoss(bossCheckpoint.stepIndex)}
              className="h-9 px-3 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] disabled:opacity-40 flex items-center gap-1 cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>继续</span>
            </button>
          )}
          <button
            type="button"
            disabled={status.running}
            onClick={() => void startBoss(0)}
            className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
          >
            <Play className="w-3.5 h-3.5" />
            <span>启动队列</span>
            <span className="px-1.5 py-0.2 rounded bg-black/15 text-[11px] font-semibold">
              F12 暂停
            </span>
          </button>
          <TaskStatusBar status={status} onStop={onStop} emergencyHotkey={emergencyHotkey} />
        </div>
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        {/* 左：选怪与执行顺序 */}
        <section className="lg:col-span-7 az-card p-5 flex flex-col gap-3.5 overflow-hidden">
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
            <h3 className="text-[15.5px] font-bold text-[var(--text-primary)]">
              Boss 刷取选择与执行顺序
            </h3>

            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() =>
                  updateBossConfig((prev) => ({
                    ...prev,
                    queue: applyBossBatchSelection(prev.queue, bossCatalog, "open_world"),
                  }))
                }
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                仅有地图点位
              </button>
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
            </div>
          </div>

          {/* Filter + Global Options */}
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-3 text-[13px]">
            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  { id: "all", label: "全部" },
                  { id: "xysg", label: "新芽山谷" },
                  { id: "fls", label: "弗利斯城邦" },
                  { id: "unmapped", label: "待标定点位" },
                ] as Array<{ id: BossRegionFilter; label: string }>
              ).map((tab) => {
                const active = bossConfig.regionFilter === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => updateBossConfig((prev) => ({ ...prev, regionFilter: tab.id }))}
                    className="h-7.5 px-3 rounded-lg border text-[12.5px] font-medium cursor-pointer"
                    style={{
                      backgroundColor: active ? "var(--bg-active)" : "var(--bg-elevated)",
                      borderColor: active ? "var(--accent)" : "var(--border-subtle)",
                      color: active ? "var(--accent)" : "var(--text-secondary)",
                    }}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-4">
              <div className="flex items-center gap-1.5">
                <span className="text-[var(--text-secondary)] text-[12.5px]">默认次数</span>
                <input
                  type="number"
                  min={1}
                  max={99}
                  value={bossConfig.defaultRounds}
                  onChange={(e) => {
                    const nextDefault = clampBossRounds(Number(e.target.value), 5);
                    updateBossConfig((prev) => ({ ...prev, defaultRounds: nextDefault }));
                  }}
                  className="w-14 h-7.5 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-center tabular text-[13px] font-semibold text-[var(--text-primary)]"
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

          <div className="shrink-0 grid grid-cols-2 gap-3 px-3.5 py-2.5 az-subpanel">
            <SwitchRow
              label="击败后自动拾取"
              checked={bossConfig.autoLoot}
              onChange={(v) => updateBossConfig((prev) => ({ ...prev, autoLoot: v }))}
            />
            <SwitchRow
              label="队列完成后循环"
              checked={bossConfig.continuousLoop}
              onChange={(v) => updateBossConfig((prev) => ({ ...prev, continuousLoop: v }))}
            />
          </div>

          {/* Scrollable Ordered Queue List */}
          <div className="flex-1 min-h-0 overflow-y-auto pr-1 space-y-1.5">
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
                          {boss.spawnCount > 0 ? (
                            <span className="text-[11.5px] text-[var(--text-muted)] tabular">
                              {boss.spawnCount} 点位
                            </span>
                          ) : (
                            <span className="text-[11.5px] text-[var(--warning)]">待标定位置</span>
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <div className="flex items-center gap-1">
                        <input
                          type="number"
                          min={1}
                          max={99}
                          aria-label={`${boss.name}刷取次数`}
                          value={entry.rounds}
                          onChange={(e) =>
                            updateBossConfig((prev) => ({
                              ...prev,
                              queue: setBossQueueEntryRounds(
                                prev.queue,
                                boss.id,
                                Number(e.target.value),
                              ),
                            }))
                          }
                          className="w-13 h-7 px-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-center tabular text-[13px] font-semibold text-[var(--text-primary)]"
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

          {/* 出战队伍职业策略（可选，默认全通用） */}
          <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 space-y-2">
            <div className="flex items-center justify-between gap-2 text-[12px]">
              <span className="font-semibold text-[var(--text-primary)]">
                战斗职业策略（不配队也可直接用「通用自动」）
              </span>
              <button
                type="button"
                disabled={status.running}
                onClick={() => {
                  const reset: [string, string, string] = ["auto", "auto", "auto"];
                  setSlotClasses(reset);
                  try {
                    localStorage.setItem(BOSS_CLASSES_STORAGE_KEY, JSON.stringify(reset));
                  } catch {
                    // ignore
                  }
                }}
                className="text-[11.5px] text-[var(--accent)] hover:underline cursor-pointer disabled:opacity-40"
              >
                重置为全通用
              </button>
            </div>
            <div className="grid grid-cols-3 gap-2">
              {([0, 1, 2] as const).map((idx) => (
                <label
                  key={idx}
                  className="flex flex-col gap-1 text-[11.5px] text-[var(--text-secondary)]"
                >
                  <span>{idx + 1} 号位职业</span>
                  <select
                    disabled={status.running}
                    value={slotClasses[idx]}
                    onChange={(e) => updateSlotClass(idx, e.target.value)}
                    className="h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                  >
                    {BOSS_CLASS_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
          </div>

          {/* Execution Order Preview Strip */}
          <div className="shrink-0 pt-2 border-t border-[var(--border-subtle)]">
            <div className="text-[12px] font-medium text-[var(--text-secondary)] mb-1.5">
              执行顺序预览：
            </div>
            {activeQueue.length === 0 ? (
              <div className="text-[12.5px] text-[var(--text-muted)]">
                未选择任何 Boss，请在上方勾选至少一项。
              </div>
            ) : (
              <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                {activeQueue.map((step, i) => (
                  <span
                    key={step.boss.id}
                    className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-primary)] tabular"
                  >
                    <span className="font-bold text-[var(--accent)]">#{step.order}</span>
                    <span>{step.boss.name}</span>
                    <span className="text-[var(--text-muted)]">×{step.rounds}</span>
                    {i < activeQueue.length - 1 && (
                      <span className="ml-1 text-[var(--text-muted)]">→</span>
                    )}
                  </span>
                ))}
              </div>
            )}
          </div>
        </section>

        {/* 右：本任务的日志 + 标定清单 */}
        <div className="lg:col-span-5 min-h-0 flex flex-col">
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
          >
            <div className="shrink-0 az-subpanel p-3.5 space-y-1.5 text-[12.5px]">
              <div className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                <Video className="w-4 h-4 text-[var(--accent)]" />
                <span>录屏标定接入清单</span>
              </div>
              <p className="text-[var(--text-secondary)] leading-relaxed">
                当前已完成选怪开关与顺序队列编排；请录制一段从「打开图鉴/地图追踪 → 传送最近锚点
                → 接近触发战斗 → 技能循环击杀与重生等待」的视频，后续将直接按您的实机画面标定后台脚本。
              </p>
            </div>
          </TaskLogPanel>
        </div>
      </div>
    </div>
  );
}
