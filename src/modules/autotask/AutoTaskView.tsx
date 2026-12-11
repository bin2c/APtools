import { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpToLine,
  Check,
  Coins,
  HelpCircle,
  OctagonAlert,
  Play,
  RefreshCw,
  RotateCcw,
  Swords,
  Terminal,
  Trash2,
  Video,
} from "lucide-react";
import {
  autoTaskBridge,
  DEFAULT_AUTO_TASK_STATUS,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
} from "@/services/autoTaskBridge";
import { kiboBridge } from "@/services/kiboBridge";
import { useAppStore } from "@/stores/useAppStore";
import type { KiboProgressEntry } from "@/types/kibo";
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
import { HomeQuickSection } from "./HomeQuickSection";

const STATE_BADGE: Record<string, { label: string; bg: string; fg: string }> = {
  IDLE: { label: "待机", bg: "var(--bg-elevated)", fg: "var(--text-secondary)" },
  PREFLIGHT: { label: "准备中", bg: "var(--bg-active)", fg: "var(--accent)" },
  RUNNING: { label: "运行中", bg: "var(--success-soft)", fg: "var(--success)" },
  L1_RETRY: { label: "重试中", bg: "var(--warning-soft)", fg: "var(--warning)" },
  L2_RECOVER: { label: "恢复中", bg: "var(--star-soft)", fg: "var(--star)" },
  SUSPENDED_CHECKPOINT: { label: "已暂停", bg: "var(--warning-soft)", fg: "var(--warning)" },
  DONE: { label: "已完成", bg: "var(--success-soft)", fg: "var(--success)" },
  ERROR: { label: "异常", bg: "var(--danger-soft)", fg: "var(--danger)" },
};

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

const TASK_NAV: Array<{ id: "home" | "map_boss" | "silver"; label: string; hint: string }> = [
  { id: "home", label: "一键家园", hint: "收菜 / 孵蛋 / 磨坊 / 出售" },
  { id: "map_boss", label: "地图 Boss", hint: "挑选首领" },
  { id: "silver", label: "刷银币", hint: "奇波循环" },
];

export function AutoTaskView() {
  const [navSection, setNavSection] = useState<"home" | "map_boss" | "silver">("map_boss");
  const notify = useAppStore((s) => s.notify);
  const emergencyHotkey = useAppStore((s) => s.settings.hotkeyEmergencyStop);

  const [selectedTaskId, setSelectedTaskId] = useState<"map_boss" | "silver_farm">("map_boss");
  const [status, setStatus] = useState<AutoTaskStatus>(DEFAULT_AUTO_TASK_STATUS);
  const [checkpoints, setCheckpoints] = useState<AutoTaskCheckpoint[]>([]);

  // 任务 1：地图 Boss 自定义选怪与顺序队列
  const [bossCatalog, setBossCatalog] = useState<BossCatalogEntry[]>([]);
  const [bossConfig, setBossConfig] = useState<BossQueueConfig>(() => loadSavedBossQueueConfig());
  const [slotClasses, setSlotClasses] = useState<[string, string, string]>(() =>
    loadSavedSlotClasses(),
  );
  const [catalogLoaded, setCatalogLoaded] = useState(false);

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

  // 任务 2：刷银币（集成奇波循环）
  const [kiboTargetCasts, setKiboTargetCasts] = useState(25);
  const [useCodexSkillFilter, setUseCodexSkillFilter] = useState(true);
  const [kiboProgress, setKiboProgress] = useState<KiboProgressEntry[]>([]);
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";

  useEffect(() => {
    void kiboBridge.listProgress().then(setKiboProgress).catch(() => setKiboProgress([]));
  }, [activeUid]);

  const codexSkillSummary = useMemo(() => {
    const pending: KiboProgressEntry[] = [];
    let completed = 0;
    for (const e of kiboProgress) {
      if (!e.unlocked || !e.name) continue;
      const target = Math.max(50, e.targetCasts || 50);
      if (e.skillCasts >= target) {
        completed += 1;
      } else {
        pending.push(e);
      }
    }
    return { pending, completed };
  }, [kiboProgress]);

  const refreshCheckpoints = async () => {
    const cps = await autoTaskBridge.listCheckpoints();
    setCheckpoints(cps.filter((c) => c.taskId === "map_boss" || c.taskId === "silver_farm"));
  };

  useEffect(() => {
    let active = true;
    void autoTaskBridge.getStatus().then((st) => {
      if (active) setStatus(st);
    });
    void refreshCheckpoints();

    let unlisten: (() => void) | null = null;
    void autoTaskBridge
      .subscribeUpdates((next) => {
        if (!active) return;
        setStatus(next);
        if (next.fsmState === "SUSPENDED_CHECKPOINT" || next.fsmState === "DONE") {
          void refreshCheckpoints();
        }
      })
      .then((fn) => {
        if (!active) fn();
        else unlisten = fn;
      });
    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, []);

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

  const bossMap = useMemo(
    () => new Map(bossCatalog.map((b) => [b.id, b])),
    [bossCatalog],
  );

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

  const badge = STATE_BADGE[status.fsmState] ?? STATE_BADGE.IDLE;
  const bossCheckpoint = checkpoints.find((c) => c.taskId === "map_boss");

  const startBoss = async (startStep = 0) => {
    setSelectedTaskId("map_boss");
    const queueSummary =
      activeQueue.length > 0
        ? activeQueue.map((s) => `${s.order}.${s.boss.name}×${s.rounds}`).join(" → ")
        : "当前追踪目标×1";
    const payload = `map_boss:${queueSummary}|classes=${slotClasses.join(",")}`;
    try {
      const next = await autoTaskBridge.startTask(payload, startStep, false);
      setStatus(next);
    } catch (err) {
      notify(String(err));
    }
  };

  const startKiboLoop = async (mode: "run" | "restart" | "probe" | "trial" | "swap") => {
    setSelectedTaskId("silver_farm");
    const safeTarget = Math.max(1, Math.min(100, Math.round(kiboTargetCasts) || 25));
    const suffix = useCodexSkillFilter ? "" : ":nocodex";
    try {
      const next = await autoTaskBridge.startTask(
        `silver_farm:${mode}:${safeTarget}${suffix}`,
        0,
        false,
      );
      setStatus(next);
    } catch (err) {
      notify(String(err));
    }
  };

  const handleStop = async () => {
    const next = await autoTaskBridge.emergencyStop();
    setStatus(next);
    await refreshCheckpoints();
    notify("已停止并保存进度");
  };

  return (
    <div className="h-full w-full flex gap-4 overflow-hidden px-6 py-5">
      <aside className="w-44 shrink-0 flex flex-col gap-1.5 overflow-auto">
        {TASK_NAV.map((item) => {
          const active = navSection === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setNavSection(item.id);
                if (item.id === "map_boss") setSelectedTaskId("map_boss");
                if (item.id === "silver") setSelectedTaskId("silver_farm");
              }}
              className={`text-left rounded-xl border px-3 py-2.5 cursor-pointer transition-colors ${
                active
                  ? "border-[var(--accent)] bg-[var(--bg-active)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]"
              }`}
            >
              <div className={`text-[13px] font-semibold ${active ? "text-[var(--accent)]" : "text-[var(--text-primary)]"}`}>
                {item.label}
              </div>
              <div className="text-[10.5px] text-[var(--text-muted)] truncate mt-0.5">{item.hint}</div>
            </button>
          );
        })}
      </aside>

      {navSection === "home" ? (
        <div className="flex-1 min-w-0 overflow-auto">
          <HomeQuickSection />
        </div>
      ) : null}

      <div className={`flex-1 min-w-0 flex flex-col gap-4 overflow-hidden ${navSection === "home" ? "hidden" : ""}`}>
      {/* Header */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-3.5">
        <h1 className="text-[22px] font-bold text-[var(--text-primary)] tracking-tight">
          自动任务
        </h1>

        <div className="flex items-center gap-2.5">
          <span
            className="h-9 px-3.5 rounded-xl border border-[var(--border-subtle)] text-[13.5px] font-semibold flex items-center gap-2 tabular"
            style={{ backgroundColor: badge.bg, color: badge.fg }}
          >
            <span>{badge.label}</span>
          </span>

          {status.running && (
            <button
              type="button"
              onClick={() => void handleStop()}
              className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 cursor-pointer"
              style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
            >
              <OctagonAlert className="w-4 h-4" />
              <span>暂停 ({emergencyHotkey || "F12"})</span>
            </button>
          )}
        </div>
      </div>

      {/* Two Core Tasks */}
      <div className="shrink-0 grid grid-cols-1 md:grid-cols-2 gap-4">
        {/* Task 1: Map Boss */}
        <div
          onClick={() => setSelectedTaskId("map_boss")}
          className={`p-4.5 cursor-pointer flex items-center justify-between gap-3 ${
            selectedTaskId === "map_boss" ? "az-card-active" : "az-card hover:border-[var(--border-strong)]"
          }`}
        >
          <div className="flex items-center gap-3.5 min-w-0">
            <span
              className="w-11 h-11 rounded-xl flex items-center justify-center shrink-0"
              style={{
                backgroundColor:
                  selectedTaskId === "map_boss" ? "var(--bg-active)" : "var(--bg-elevated)",
                color:
                  selectedTaskId === "map_boss" ? "var(--accent)" : "var(--text-secondary)",
              }}
            >
              <Swords className="w-5 h-5" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <h2 className="text-[16.5px] font-bold text-[var(--text-primary)]">
                  地图 Boss 队列
                </h2>
                <span
                  className="relative inline-flex items-center group/help shrink-0"
                  onClick={(e) => e.stopPropagation()}
                >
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
              <p className="text-[12.5px] text-[var(--text-secondary)] tabular truncate">
                已选 {activeQueue.length} / {bossCatalog.length} 个首领 · 共 {totalPlannedKills} 次
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {bossCheckpoint && (
              <button
                type="button"
                disabled={status.running}
                onClick={(e) => {
                  e.stopPropagation();
                  void startBoss(bossCheckpoint.stepIndex);
                }}
                className="h-9 px-3 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] disabled:opacity-40 flex items-center gap-1 cursor-pointer"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                <span>继续</span>
              </button>
            )}
            <button
              type="button"
              disabled={status.running}
              onClick={(e) => {
                e.stopPropagation();
                void startBoss(0);
              }}
              className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <Play className="w-3.5 h-3.5" />
              <span>启动队列</span>
              <span className="px-1.5 py-0.2 rounded bg-black/15 text-[11px] font-semibold">
                F12 暂停
              </span>
            </button>
          </div>
        </div>

        {/* Task 2: Silver Farm (Integrated 奇波循环) */}
        <div
          onClick={() => setSelectedTaskId("silver_farm")}
          className={`p-4.5 cursor-pointer flex items-center justify-between gap-3 ${
            selectedTaskId === "silver_farm" ? "az-card-active" : "az-card hover:border-[var(--border-strong)]"
          }`}
        >
          <div className="flex items-center gap-3.5 min-w-0">
            <span
              className="w-11 h-11 rounded-xl flex items-center justify-center shrink-0"
              style={{
                backgroundColor:
                  selectedTaskId === "silver_farm" ? "var(--bg-active)" : "var(--bg-elevated)",
                color:
                  selectedTaskId === "silver_farm" ? "var(--accent)" : "var(--text-secondary)",
              }}
            >
              <Coins className="w-5 h-5" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <h2 className="text-[16.5px] font-bold text-[var(--text-primary)]">
                  刷银币（奇波循环）
                </h2>
                <span
                  className="relative inline-flex items-center group/help shrink-0"
                  onClick={(e) => e.stopPropagation()}
                >
                  <HelpCircle className="w-4 h-4 text-[var(--text-muted)] group-hover/help:text-[var(--accent)] transition-colors" />
                  <span
                    role="tooltip"
                    className="pointer-events-none opacity-0 group-hover/help:opacity-100 transition-opacity duration-150 absolute left-1/2 -translate-x-1/2 top-full mt-2 z-50 w-56 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] px-3 py-2 shadow-lg text-left"
                  >
                    <span className="block text-[12.5px] font-bold text-[var(--text-primary)]">
                      自动获取奇波银币
                    </span>
                    <span className="block text-[12px] text-[var(--text-secondary)] mt-0.5 leading-snug">
                      通过完成图鉴任务大量获取银币
                    </span>
                  </span>
                </span>
              </div>
              <p className="text-[12.5px] text-[var(--text-secondary)] tabular truncate">
                每只默认施放 {kiboTargetCasts} 次 · 自动换批衔接
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={status.running}
            onClick={(e) => {
              e.stopPropagation();
              void startKiboLoop("run");
            }}
            className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 disabled:opacity-40 cursor-pointer shrink-0"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
          >
            <Play className="w-3.5 h-3.5" />
            <span>开始 / 继续</span>
            <span className="px-1.5 py-0.2 rounded bg-black/15 text-[11px] font-semibold">
              F12 暂停
            </span>
          </button>
        </div>
      </div>

      {/* Lower Cockpit */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        {/* Left: Task Controls / Ordered Boss Queue */}
        <section
          className={`${
            selectedTaskId === "map_boss" ? "lg:col-span-7" : "lg:col-span-5"
          } az-card p-5 flex flex-col gap-3.5 overflow-hidden`}
        >
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
            <h3 className="text-[15.5px] font-bold text-[var(--text-primary)]">
              {selectedTaskId === "map_boss" ? "Boss 刷取选择与执行顺序" : "奇波循环设置"}
            </h3>

            {selectedTaskId === "map_boss" && (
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
            )}
          </div>

          {selectedTaskId === "map_boss" ? (
            <>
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
                        onClick={() =>
                          updateBossConfig((prev) => ({ ...prev, regionFilter: tab.id }))
                        }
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
                  onChange={(v) =>
                    updateBossConfig((prev) => ({ ...prev, continuousLoop: v }))
                  }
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
                          backgroundColor: entry.enabled
                            ? "var(--bg-panel)"
                            : "var(--bg-elevated)",
                          borderColor: entry.enabled
                            ? "var(--border-strong)"
                            : "var(--border-subtle)",
                          opacity: entry.enabled ? 1 : 0.72,
                        }}
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span
                            className="w-7 h-7 rounded-lg text-[12px] font-bold tabular flex items-center justify-center shrink-0"
                            style={{
                              backgroundColor: entry.enabled
                                ? "var(--bg-active)"
                                : "var(--bg-panel)",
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
                              borderColor: entry.enabled
                                ? "var(--accent)"
                                : "var(--border-strong)",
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
                                <span className="text-[11.5px] text-[var(--warning)]">
                                  待标定位置
                                </span>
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
                    <label key={idx} className="flex flex-col gap-1 text-[11.5px] text-[var(--text-secondary)]">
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
            </>
          ) : (
            <div className="space-y-4 text-[13.5px]">
              <div className="flex items-center justify-between gap-3">
                <span className="text-[var(--text-primary)] font-medium">每只施放次数</span>
                <div className="flex items-center gap-2">
                  <input
                    type="number"
                    min={1}
                    max={100}
                    disabled={status.running}
                    value={kiboTargetCasts}
                    onChange={(e) =>
                      setKiboTargetCasts(Math.max(1, Math.min(100, Number(e.target.value) || 25)))
                    }
                    className="w-24 h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] tabular text-[var(--text-primary)] text-center font-semibold disabled:opacity-50"
                  />
                  <span className="text-[var(--text-secondary)]">次</span>
                </div>
              </div>

              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 space-y-2">
                <label className="flex items-center justify-between gap-2 cursor-pointer">
                  <span className="font-semibold text-[var(--text-primary)]">
                    按图鉴未满技能自动选奇波
                  </span>
                  <input
                    type="checkbox"
                    disabled={status.running}
                    checked={useCodexSkillFilter}
                    onChange={(e) => setUseCodexSkillFilter(e.target.checked)}
                    className="w-4 h-4 accent-[var(--accent)] cursor-pointer"
                  />
                </label>
                {kiboProgress.length > 0 ? (
                  <div className="text-[12px] text-[var(--text-secondary)] space-y-1">
                    <div className="tabular">
                      当前图鉴：待刷技能{" "}
                      <strong className="text-[var(--accent)]">
                        {codexSkillSummary.pending.length}
                      </strong>{" "}
                      只 · 自动跳过已满 50 次{" "}
                      <strong className="text-[var(--success)]">
                        {codexSkillSummary.completed}
                      </strong>{" "}
                      只
                    </div>
                    {codexSkillSummary.pending.length > 0 && (
                      <div className="text-[11.5px] text-[var(--text-muted)] truncate">
                        待刷示例：
                        {codexSkillSummary.pending
                          .slice(0, 6)
                          .map((k) => `${k.name}(${k.skillCasts}/${Math.max(50, k.targetCasts || 50)})`)
                          .join("、")}
                        {codexSkillSummary.pending.length > 6 ? "…" : ""}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="text-[12px] text-[var(--text-muted)]">
                    尚未扫描奇波图鉴；开启后将自动按图鉴未满 50 次技能的奇波优先挑选，未扫时按原版评分顺序执行。
                  </div>
                )}
              </div>

              <div className="pt-2 border-t border-[var(--border-subtle)] grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={status.running}
                  onClick={() => void startKiboLoop("run")}
                  className="h-9 px-3 rounded-xl text-[13.5px] font-semibold disabled:opacity-40 cursor-pointer"
                  style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                >
                  开始 / 继续 (F12 暂停)
                </button>
                <button
                  type="button"
                  disabled={status.running}
                  onClick={() => void startKiboLoop("restart")}
                  className="h-9 px-3 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[13.5px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] disabled:opacity-40 cursor-pointer"
                >
                  从头开始
                </button>
                <button
                  type="button"
                  disabled={status.running}
                  onClick={() => void startKiboLoop("probe")}
                  className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer"
                >
                  测试点击
                </button>
                <button
                  type="button"
                  disabled={status.running}
                  onClick={() => void startKiboLoop("trial")}
                  className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer"
                >
                  试跑两场
                </button>
                <button
                  type="button"
                  disabled={status.running}
                  onClick={() => void startKiboLoop("swap")}
                  className="col-span-2 h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer"
                >
                  试跑换批
                </button>
              </div>
            </div>
          )}
        </section>

        {/* Right: Calibration Guide (for Map Boss) + Live Log */}
        <section
          className={`${
            selectedTaskId === "map_boss" ? "lg:col-span-5" : "lg:col-span-7"
          } min-h-0 az-card p-5 flex flex-col gap-3 overflow-hidden`}
        >
          <div className="shrink-0 flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
            <div className="flex items-center gap-2 text-[15.5px] font-bold text-[var(--text-primary)]">
              <Terminal className="w-4 h-4 text-[var(--accent)]" />
              <span>运行日志</span>
            </div>

            <div className="flex items-center gap-2">
              {bossCheckpoint && selectedTaskId === "map_boss" && (
                <button
                  type="button"
                  onClick={() =>
                    void autoTaskBridge
                      .clearCheckpoint(bossCheckpoint.taskId)
                      .then(refreshCheckpoints)
                  }
                  className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--danger)] flex items-center gap-1 cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>清除断点</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => void refreshCheckpoints()}
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] flex items-center gap-1 cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                <span>刷新</span>
              </button>
            </div>
          </div>

          {selectedTaskId === "map_boss" && (
            <div className="shrink-0 az-subpanel p-3.5 space-y-1.5 text-[12.5px]">
              <div className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                <Video className="w-4 h-4 text-[var(--accent)]" />
                <span>录屏标定接入清单</span>
              </div>
              <p className="text-[var(--text-secondary)] leading-relaxed">
                当前已完成选怪开关与顺序队列编排；请录制一段从「打开图鉴/地图追踪 → 传送最近锚点 → 接近触发战斗 → 技能循环击杀与重生等待」的视频，后续将直接按您的实机画面标定后台脚本。
              </p>
            </div>
          )}

          <div className="shrink-0 text-[13px] text-[var(--text-secondary)]">{status.message}</div>

          <div className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 font-mono text-[12.5px] space-y-1.5 text-[var(--text-secondary)]">
            {status.logs.length === 0 ? (
              <div className="text-[var(--text-muted)]">等待启动...</div>
            ) : (
              status.logs.map((line, i) => (
                <div key={`${i}-${line.slice(0, 12)}`} className="leading-relaxed">
                  {line}
                </div>
              ))
            )}
          </div>
        </section>
      </div>
      </div>
    </div>
  );
}

function SwitchRow({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <label className="flex items-center justify-between gap-2.5 cursor-pointer">
      <span className="text-[13px] font-medium text-[var(--text-primary)]">{label}</span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className="w-10 h-5.5 rounded-full p-0.5 transition-colors shrink-0 cursor-pointer"
        style={{ backgroundColor: checked ? "var(--accent)" : "var(--border-strong)" }}
      >
        <span
          className="block w-4.5 h-4.5 rounded-full bg-white transition-transform"
          style={{ transform: checked ? "translateX(18px)" : "translateX(0px)" }}
        />
      </button>
    </label>
  );
}
