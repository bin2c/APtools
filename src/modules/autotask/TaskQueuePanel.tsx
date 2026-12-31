import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  ArrowDown,
  ArrowUp,
  Bell,
  Check,
  Clock,
  GripVertical,
  ListOrdered,
  MonitorPlay,
  Play,
  Plus,
  Power,
  Send,
  Settings2,
  Square,
  Trash2,
} from "lucide-react";
import { automationBridge } from "@/services/automationBridge";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import {
  summarizeVerifiedBossDailyCounts,
  type BossDailyCountsPayload,
} from "@/utils/bossDailyCounts";
import { FLS_BOSS_ORDER, XYSG_BOSS_ORDER } from "@/utils/bossQueue";
import {
  CHEST_REGION_LABELS,
  QUEUE_MODULES,
  QUEUE_MODULE_MAP,
  ROUTE_QUEUE_PRESETS,
  createQueueItem,
  describeQueueItemSummary,
  loadTaskQueueConfig,
  normalizeScheduleTime,
  saveTaskQueueConfig,
  type ChestQueueRegion,
  type NotifyChannel,
  type PostQueueAction,
  type QueueItemParams,
  type QueueModuleId,
  type TaskQueueConfig,
} from "./taskQueueConfig";
import { CHEST_ROUTE_IDS } from "../automation/subRouteCatalog";
import { taskQueueRunner, type TaskQueueRunnerState } from "./taskQueueRunner";
import { ChannelTutorialBadge } from "@/modules/notifications/NotificationSettingsModal";
import {
  NOTIFY_CHANNEL_ORDER,
  NOTIFY_CONFIG_CHANGED_EVENT,
  emitNotifyConfigChanged,
} from "@/modules/notifications/notifyChannels";

interface TaskQueuePanelProps {
  visible: boolean;
  onNavigateModule: (target: "boss" | "route" | "chest" | "shiny" | "dispatch" | "silver") => void;
}

const NOTIFY_CHANNEL_META: Record<
  NotifyChannel,
  { label: string; placeholder: string; hint: string }
> = {
  serverchan: {
    label: "Server酱",
    placeholder: "填写 SendKey（如 SCT12345...）或完整 URL",
    hint: "填 SendKey 自动推送至 sctapi.ftqq.com",
  },
  feishu: {
    label: "飞书机器人",
    placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/...",
    hint: "填写飞书群自定义机器人 Webhook",
  },
  wecom: {
    label: "企业微信",
    placeholder: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...",
    hint: "填写企业微信群机器人 Webhook",
  },
};

export const QUEUE_SHINY_WARN_SUPPRESS_KEY = "aptools.queue_shiny_warn_suppress.v1";

export function isQueueShinyWarnSuppressed(storage?: Pick<Storage, "getItem"> | null): boolean {
  try {
    const store = storage ?? (typeof window !== "undefined" ? window.localStorage : null);
    return store?.getItem(QUEUE_SHINY_WARN_SUPPRESS_KEY) === "1";
  } catch {
    return false;
  }
}

export function setQueueShinyWarnSuppressed(
  suppress: boolean,
  storage?: Pick<Storage, "setItem" | "removeItem"> | null,
): void {
  try {
    const store = storage ?? (typeof window !== "undefined" ? window.localStorage : null);
    if (!store) return;
    if (suppress) {
      store.setItem(QUEUE_SHINY_WARN_SUPPRESS_KEY, "1");
    } else {
      store.removeItem(QUEUE_SHINY_WARN_SUPPRESS_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function TaskQueuePanel({ visible, onNavigateModule }: TaskQueuePanelProps) {
  const notify = useAppStore((s) => s.notify);
  const [localConfig, setConfig] = useState<TaskQueueConfig>(() => loadTaskQueueConfig());
  const [runnerState, setRunnerState] = useState<TaskQueueRunnerState>(() =>
    taskQueueRunner.getState(),
  );
  const config = runnerState.remoteConfig ?? localConfig;
  const [testingNotify, setTestingNotify] = useState(false);
  const [customRouteOptions, setCustomRouteOptions] = useState<Array<{ id: string; label: string }>>([]);
  const [shinyRouteOptions, setShinyRouteOptions] = useState<Array<{ id: string; label: string }>>([

  ]);
  const [shinyWarnModalOpen, setShinyWarnModalOpen] = useState(false);
  const [shinyWarnChoice, setShinyWarnChoice] = useState<"always" | "never">("always");
  const [bossDailyCounts, setBossDailyCounts] = useState<BossDailyCountsPayload | null>(null);
  const [dragItem, setDragItem] = useState<{
    uid: string;
    label: string;
    summary: string;
    index: number;
    x: number;
    y: number;
    offsetX: number;
    offsetY: number;
    width: number;
  } | null>(null);
  const [dragOverTarget, setDragOverTarget] = useState<{ uid: string; after: boolean } | null>(null);
  const dragOverRef = useRef<{ uid: string; after: boolean } | null>(null);
  const pendingDragRef = useRef<{
    uid: string;
    label: string;
    summary: string;
    index: number;
    pointerId: number;
    startX: number;
    startY: number;
    offsetX: number;
    offsetY: number;
    width: number;
    active: boolean;
  } | null>(null);

  useEffect(() => taskQueueRunner.subscribe(setRunnerState), []);

  useEffect(() => {
    if (!visible) return;
    let active = true;
    const load = () => {
      void autoTaskBridge.getBossDailyCounts().then((data) => {
        if (active) setBossDailyCounts(data);
      }).catch(() => {});
    };
    load();
    let unlisten: (() => void) | null = null;
    void autoTaskBridge.subscribeBossDailyCountsUpdated(load).then((fn) => {
      unlisten = fn;
    });
    const timer = window.setInterval(load, 4000);
    return () => {
      active = false;
      unlisten?.();
      window.clearInterval(timer);
    };
  }, [visible]);

  useEffect(() => {
    if (!visible) return;
    void automationBridge
      .getRoutes()
      .then((file) => {
        const presetIds = new Set(ROUTE_QUEUE_PRESETS.map((p) => p.id));
        const extraNormal = file.routes
          .filter(
            (r) =>
              r.type !== "shiny" &&
              !presetIds.has(r.id) &&
              !CHEST_ROUTE_IDS.has(r.id) &&
              !/^hzr_(?:xysg|fls)_part[123]$/.test(r.id),
          )
          .map((r) => ({ id: r.id, label: `自定义 · ${r.name || r.id}` }));
        setCustomRouteOptions(extraNormal);

        const shinyList = file.routes
          .filter((r) => r.type === "shiny")
          .map((r) => ({
            id: r.id,
            label: r.name || r.id,
          }));
        setShinyRouteOptions(shinyList);
      })
      .catch(() => {
        // offline preview fallback
      });
  }, [visible]);

  const updateConfig = (updater: (prev: TaskQueueConfig) => TaskQueueConfig) => {
    if (runnerState.remoteConfig) return;
    setConfig((prev) => {
      const saved = saveTaskQueueConfig(updater(prev));
      taskQueueRunner.refreshScheduleStatus();
      emitNotifyConfigChanged();
      return saved;
    });
  };

  useEffect(() => {
    const sync = () => {
      if (!runnerState.remoteConfig) setConfig(loadTaskQueueConfig());
    };
    window.addEventListener(NOTIFY_CONFIG_CHANGED_EVENT, sync);
    return () => window.removeEventListener(NOTIFY_CONFIG_CHANGED_EVENT, sync);
  }, [runnerState.remoteConfig]);

  const addModule = (moduleId: QueueModuleId) => {
    updateConfig((prev) => {
      const item = createQueueItem(moduleId, prev.items);
      if (moduleId === "shiny") item.params = {...item.params, shinyRouteId: shinyRouteOptions[0]?.id ?? ""};
      return {...prev, items: [...prev.items, item]};
    });
    if (moduleId === "shiny" && !isQueueShinyWarnSuppressed()) {
      setShinyWarnChoice("always");
      setShinyWarnModalOpen(true);
    }
  };

  const confirmShinyWarnModal = (moveToEnd = false) => {
    setQueueShinyWarnSuppressed(shinyWarnChoice === "never");
    if (moveToEnd) {
      updateConfig((prev) => {
        const nonShiny = prev.items.filter((it) => it.moduleId !== "shiny");
        const shinyOnly = prev.items.filter((it) => it.moduleId === "shiny");
        return { ...prev, items: [...nonShiny, ...shinyOnly] };
      });
      notify("已将刷闪任务移至队列末尾");
    }
    setShinyWarnModalOpen(false);
  };

  const toggleItem = (uid: string) => {
    updateConfig((prev) => ({
      ...prev,
      items: prev.items.map((item) =>
        item.uid === uid ? { ...item, enabled: !item.enabled } : item,
      ),
    }));
  };

  const updateItemParams = (uid: string, patch: Partial<QueueItemParams>) => {
    updateConfig((prev) => ({
      ...prev,
      items: prev.items.map((item) =>
        item.uid === uid ? { ...item, params: { ...(item.params ?? {}), ...patch } } : item,
      ),
    }));
  };

  const removeItem = (uid: string) => {
    updateConfig((prev) => ({
      ...prev,
      items: prev.items.filter((item) => item.uid !== uid),
    }));
  };

  const moveItem = (index: number, delta: -1 | 1) => {
    updateConfig((prev) => {
      const next = [...prev.items];
      const target = index + delta;
      if (target < 0 || target >= next.length) return prev;
      [next[index], next[target]] = [next[target], next[index]];
      return { ...prev, items: next };
    });
  };

  const reorderItemToTarget = useCallback(
    (sourceUid: string, targetUid: string, after: boolean) => {
      if (runnerState.running || runnerState.remoteConfig) return;
      if (!sourceUid || !targetUid || sourceUid === targetUid) return;
      setConfig((prev) => {
        const fromIdx = prev.items.findIndex((it) => it.uid === sourceUid);
        if (fromIdx < 0) return prev;
        const next = [...prev.items];
        const [moved] = next.splice(fromIdx, 1);
        const toIdx = next.findIndex((it) => it.uid === targetUid);
        if (toIdx < 0) return prev;
        next.splice(after ? toIdx + 1 : toIdx, 0, moved);
        const saved = saveTaskQueueConfig({ ...prev, items: next });
        taskQueueRunner.refreshScheduleStatus();
        emitNotifyConfigChanged();
        return saved;
      });
    },
    [runnerState.remoteConfig, runnerState.running],
  );

  useEffect(() => {
    const resolveQueueTarget = (clientX: number, clientY: number, sourceUid: string) => {
      const stack = document.elementsFromPoint(clientX, clientY);
      for (const el of stack) {
        if (!(el instanceof HTMLElement)) continue;
        const card = el.closest<HTMLElement>("[data-queue-uid]");
        const uid = card?.dataset.queueUid;
        if (card && uid && uid !== sourceUid) {
          const rect = card.getBoundingClientRect();
          const after = clientY > rect.top + rect.height * 0.5;
          return { uid, after };
        }
      }
      return null;
    };

    const handlePointerMove = (e: PointerEvent) => {
      const pending = pendingDragRef.current;
      if (!pending || e.pointerId !== pending.pointerId) return;
      const dist = Math.hypot(e.clientX - pending.startX, e.clientY - pending.startY);
      if (!pending.active) {
        if (dist < 6) return;
        pending.active = true;
      }
      e.preventDefault();
      setDragItem({
        uid: pending.uid,
        label: pending.label,
        summary: pending.summary,
        index: pending.index,
        x: e.clientX,
        y: e.clientY,
        offsetX: pending.offsetX,
        offsetY: pending.offsetY,
        width: pending.width,
      });
      const hit = resolveQueueTarget(e.clientX, e.clientY, pending.uid);
      const prevHit = dragOverRef.current;
      if (prevHit?.uid !== hit?.uid || prevHit?.after !== hit?.after) {
        dragOverRef.current = hit;
        setDragOverTarget(hit);
      }
    };

    const finishDrag = (e: PointerEvent, commit: boolean) => {
      const pending = pendingDragRef.current;
      if (!pending || e.pointerId !== pending.pointerId) return;
      const wasActive = pending.active;
      const sourceUid = pending.uid;
      pendingDragRef.current = null;
      if (wasActive && commit) {
        const hit = resolveQueueTarget(e.clientX, e.clientY, sourceUid) ?? dragOverRef.current;
        if (hit) {
          reorderItemToTarget(sourceUid, hit.uid, hit.after);
        }
      }
      dragOverRef.current = null;
      setDragItem(null);
      setDragOverTarget(null);
    };

    const handlePointerUp = (e: PointerEvent) => finishDrag(e, true);
    const handlePointerCancel = (e: PointerEvent) => finishDrag(e, false);

    window.addEventListener("pointermove", handlePointerMove, { passive: false });
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", handlePointerCancel);
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", handlePointerCancel);
    };
  }, [reorderItemToTarget]);

  const handleQueueRowPointerDown = (
    uid: string,
    label: string,
    summary: string,
    index: number,
    e: ReactPointerEvent<HTMLElement>,
  ) => {
    if (runnerState.running || runnerState.remoteConfig || e.button !== 0) return;
    const target = e.target as HTMLElement | null;
    if (target?.closest("button, select, input, textarea, label, a") && !target.closest("[data-drag-handle]")) {
      return;
    }
    const card = (e.currentTarget.closest<HTMLElement>("[data-queue-uid]") ?? e.currentTarget);
    const rect = card.getBoundingClientRect();
    pendingDragRef.current = {
      uid,
      label,
      summary,
      index,
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      offsetX: e.clientX - rect.left,
      offsetY: e.clientY - rect.top,
      width: rect.width,
      active: false,
    };
  };

  const allRouteOptions = [...ROUTE_QUEUE_PRESETS, ...customRouteOptions];
  const enabledCount = config.items.filter((i) => i.enabled).length;
  const channelMeta = NOTIFY_CHANNEL_META[config.notifyChannel];

  const handleTestNotify = async () => {
    if (!config.notifyTarget.trim()) {
      notify("请先填写通知地址（SendKey 或 Webhook URL）");
      return;
    }
    setTestingNotify(true);
    try {
      await taskQueueRunner.sendTestNotification(config);
      notify("测试通知发送成功，请在对应客户端查收");
    } catch (err) {
      notify(`发送失败：${String(err)}`);
    } finally {
      setTestingNotify(false);
    }
  };

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-4 overflow-hidden">
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <ListOrdered className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-[-0.015em]">
            任务队列
          </h1>
          {runnerState.scheduleActive && runnerState.scheduleNextText && (
            <span
              className="h-7 px-3 rounded-full border text-[12.5px] font-semibold inline-flex items-center gap-1.5 tabular"
              style={{
                backgroundColor: "var(--bg-active)",
                borderColor: "var(--accent)",
                color: "var(--accent)",
              }}
            >
              <Clock className="w-3.5 h-3.5" />
              <span>定时待命 · {runnerState.scheduleNextText}</span>
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {runnerState.shutdownScheduled && (
            <button
              type="button"
              onClick={() => void taskQueueRunner.cancelShutdown().then((m) => notify(m))}
              className="h-9 px-3.5 rounded-xl border border-amber-500/50 bg-amber-500/15 text-[13.5px] font-semibold text-amber-600 dark:text-amber-400 cursor-pointer"
            >
              取消计划关机
            </button>
          )}
          {!runnerState.running && !runnerState.inChild && (
            <button
              type="button"
              disabled={enabledCount === 0 && !runnerState.childStage}
              onClick={() => runnerState.childStage
                ? taskQueueRunner.cancelChildStart()
                : void taskQueueRunner.startInChild(config)}
              className="h-9 px-3 rounded-xl border border-[var(--accent)] text-[var(--accent)] text-[14px] font-semibold inline-flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
            >
              {runnerState.childStage ? <Square className="w-4 h-4" /> : <MonitorPlay className="w-4 h-4" />}
              {runnerState.childStage ? "取消启动" : "以子会话启动队列"}
            </button>
          )}
          {runnerState.running ? (
            <button
              type="button"
              onClick={() => void taskQueueRunner.stop()}
              className="h-9 px-4 rounded-xl text-[14px] font-semibold flex items-center gap-1.5 cursor-pointer"
              style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
            >
              <Square className="w-4 h-4" />
              <span>停止队列</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={enabledCount === 0 || !!runnerState.childStage}
              onClick={() => void taskQueueRunner.start(config)}
              className="h-9 px-4 rounded-xl text-[14px] font-semibold flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <Play className="w-4 h-4" />
              <span>立即执行（{enabledCount} 项）</span>
            </button>
          )}
        </div>
      </header>
      {runnerState.childStage && (
        <div role="status" className="text-sm text-[var(--accent)]">{runnerState.childStage}</div>
      )}

      {runnerState.shinyPause && (
        <div
          role="alert"
          className="shrink-0 rounded-xl border border-amber-500/50 bg-amber-500/12 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-[13.5px]"
        >
          <div className="min-w-0 flex-1">
            <div className="font-bold text-amber-700 dark:text-amber-300">
              {runnerState.shinyPause.reason || "发现星彩，整个队列已暂停并保留断点"}
            </div>
            <div className="text-xs text-[var(--text-secondary)] mt-0.5">
              已保护现场并阻止关机/退出子会话；抓完星彩后可点击右侧按钮从断点继续剩余队列。
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => taskQueueRunner.dismissShinyPause()}
              className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-xs font-medium text-[var(--text-secondary)] cursor-pointer"
            >
              结束队列
            </button>
            <button
              type="button"
              onClick={() => void taskQueueRunner.resumeShiny()}
              className="h-8 px-3.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 cursor-pointer"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <Play className="w-3.5 h-3.5" />
              <span>
                {(runnerState.shinyPause.remainingCount ?? 0) > 0
                  ? `抓完了，继续剩余 ${runnerState.shinyPause.remainingCount} 项`
                  : "我已抓完，关闭提示"}
              </span>
            </button>
          </div>
        </div>
      )}

      {/* Main 2-column full-bleed content */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        {/* Left: Add Modules + Ordered Queue with Per-Item Config */}
        <section className="lg:col-span-7 min-h-0 min-w-0 az-card p-5 flex flex-col gap-4 overflow-y-auto">
          <div>
            <div className="text-[14px] font-bold text-[var(--text-primary)] mb-2.5">
              添加任务
            </div>
            <div className="flex flex-wrap gap-2">
              {QUEUE_MODULES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  disabled={runnerState.running}
                  onClick={() => addModule(m.id)}
                  className="h-9 px-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[13.5px] font-medium text-[var(--text-primary)] flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
                >
                  <Plus className="w-4 h-4 text-[var(--accent)]" />
                  <span>{m.label}</span>
                </button>
              ))}
            </div>
          </div>

          {(() => {
            const enabledList = config.items.filter((it) => it.enabled);
            const hasShinyBeforeEnd = enabledList.some(
              (it, i) => it.moduleId === "shiny" && i < enabledList.length - 1,
            );
            return (
              <div className="rounded-xl border border-amber-500/35 bg-amber-500/8 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-[12.5px] text-amber-800 dark:text-amber-200">
                <span>
                  提示：刷闪任务刷出星彩（闪光）时会导致整个队列暂停并保留断点（防止跑丢星彩），未刷出星彩则自动继续后续任务；<strong>建议把刷闪任务后置</strong>。
                </span>
                {hasShinyBeforeEnd && !runnerState.running && (
                  <button
                    type="button"
                    onClick={() => {
                      const nonShiny = config.items.filter((it) => it.moduleId !== "shiny");
                      const shinyOnly = config.items.filter((it) => it.moduleId === "shiny");
                      updateConfig((prev) => ({ ...prev, items: [...nonShiny, ...shinyOnly] }));
                      notify("已将刷闪任务移至队列末尾");
                    }}
                    className="h-7 px-2.5 rounded-lg border border-amber-500/50 bg-amber-500/15 text-xs font-semibold cursor-pointer hover:bg-amber-500/25 shrink-0"
                  >
                    一键后置刷闪
                  </button>
                )}
              </div>
            );
          })()}

          <div className="flex-1 min-h-0 flex flex-col gap-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <span className="text-[14px] font-bold text-[var(--text-primary)]">
                  执行顺序（共 {config.items.length} 项 · 已启用 {enabledCount} 项）
                </span>
                {!runnerState.running && config.items.length > 1 && (
                  <span className="text-[11.5px] text-[var(--text-muted)] hidden sm:inline">
                    按住拖拽可自由换序
                  </span>
                )}
              </div>
              {runnerState.running && runnerState.currentLabel && (
                <span className="text-[13px] font-semibold text-[var(--accent)]">
                  正在执行：{runnerState.currentLabel}
                </span>
              )}
            </div>

            {config.items.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[var(--border-strong)] p-8 text-center text-[14px] text-[var(--text-muted)]">
                队列为空
              </div>
            ) : (
              <div className="space-y-2.5">
                {config.items.map((item, idx) => {
                  const meta = QUEUE_MODULE_MAP[item.moduleId];
                  const isActive = runnerState.running && runnerState.currentUid === item.uid;
                  const p = item.params ?? {};
                  const summaryText = item.moduleId === "shiny"
                    ? [shinyRouteOptions.find((o) => o.id === p.shinyRouteId)?.label ?? "请选择刷闪路线", ...describeQueueItemSummary(item).split(" · ").slice(1)].join(" · ")
                    : describeQueueItemSummary(item);
                  const isDraggingThis = dragItem?.uid === item.uid;
                  const isDropBefore = Boolean(dragItem && dragOverTarget?.uid === item.uid && !dragOverTarget.after);
                  const isDropAfter = Boolean(dragItem && dragOverTarget?.uid === item.uid && dragOverTarget.after);

                  return (
                    <div
                      key={item.uid}
                      data-queue-uid={item.uid}
                      onPointerDown={(e) => handleQueueRowPointerDown(item.uid, meta.label, summaryText, idx, e)}
                      className={`relative rounded-xl border p-3.5 transition-all space-y-2.5 select-none ${
                        isDraggingThis
                          ? "opacity-35 scale-[0.99] border-[var(--accent)] bg-[var(--bg-active)]"
                          : isActive
                            ? "border-[var(--accent)] bg-[var(--bg-active)]"
                            : item.enabled
                              ? "border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
                              : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] opacity-55"
                      } ${
                        !runnerState.running && !runnerState.remoteConfig ? "cursor-grab active:cursor-grabbing" : ""
                      } ${
                        isDropBefore ? "border-t-2 border-t-[var(--accent)] ring-1 ring-[var(--accent)]/40" : ""
                      } ${
                        isDropAfter ? "border-b-2 border-b-[var(--accent)] ring-1 ring-[var(--accent)]/40" : ""
                      }`}
                    >
                      {/* Row Top: Drag Grip + Check + Title + Move/Delete */}
                      <div className="flex items-center gap-2.5">
                        {!runnerState.running && !runnerState.remoteConfig && (
                          <span
                            data-drag-handle="1"
                            title="按住拖动调整执行顺序"
                            className="text-[var(--text-muted)] hover:text-[var(--accent)] cursor-grab active:cursor-grabbing shrink-0 -ml-1"
                          >
                            <GripVertical className="w-4 h-4" />
                          </span>
                        )}
                        <button
                          type="button"
                          disabled={runnerState.running}
                          onClick={() => toggleItem(item.uid)}
                          className={`w-5 h-5 rounded-md border flex items-center justify-center shrink-0 cursor-pointer ${
                            item.enabled
                              ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                              : "border-[var(--border-strong)] bg-transparent"
                          }`}
                          title={item.enabled ? "禁用此项" : "启用此项"}
                        >
                          {item.enabled && <Check className="w-3.5 h-3.5" />}
                        </button>

                        <span className="w-6 h-6 rounded-full bg-[var(--bg-panel)] border border-[var(--border-subtle)] text-[12px] font-bold text-[var(--text-secondary)] flex items-center justify-center shrink-0 tabular">
                          {idx + 1}
                        </span>

                        <div className="flex-1 min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="text-[14.5px] font-bold text-[var(--text-primary)]">
                              {meta.label}
                            </span>
                            {isActive && (
                              <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[var(--accent)] text-white">
                                运行中
                              </span>
                            )}
                          </div>
                          <div className="text-[12.5px] text-[var(--text-secondary)] truncate">
                            {summaryText}
                          </div>
                        </div>

                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() => onNavigateModule(meta.navTarget)}
                            title="跳转到模块详情页"
                            className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--accent)] hover:border-[var(--accent)] flex items-center gap-1 cursor-pointer"
                          >
                            <Settings2 className="w-3.5 h-3.5" />
                            <span>详情</span>
                          </button>
                          <button
                            type="button"
                            disabled={runnerState.running || idx === 0}
                            onClick={() => moveItem(idx, -1)}
                            title="上移"
                            className="w-7.5 h-7.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                          >
                            <ArrowUp className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={runnerState.running || idx === config.items.length - 1}
                            onClick={() => moveItem(idx, 1)}
                            title="下移"
                            className="w-7.5 h-7.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                          >
                            <ArrowDown className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={runnerState.running}
                            onClick={() => removeItem(item.uid)}
                            title="移除"
                            className="w-7.5 h-7.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--danger)] disabled:opacity-30 cursor-pointer"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>

                      {/* Inline Per-Item Independent Config Row */}
                      {item.moduleId === "route" && (
                        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border-subtle)]">
                          <select
                            disabled={runnerState.running}
                            value={p.routeId || ROUTE_QUEUE_PRESETS[0].id}
                            onChange={(e) => {
                              const nextId = e.target.value;
                              const found = allRouteOptions.find((o) => o.id === nextId);
                              updateItemParams(item.uid, {
                                routeId: nextId,
                                routeLabel: found?.label,
                              });
                            }}
                            className="flex-1 min-w-[200px] h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                          >
                            {allRouteOptions.map((opt) => (
                              <option key={opt.id} value={opt.id}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                          <label className="inline-flex items-center gap-1.5 text-[13px] text-[var(--text-secondary)] shrink-0">
                            <span>轮数</span>
                            <input
                              type="number"
                              min={1}
                              max={99}
                              disabled={runnerState.running}
                              value={p.rounds ?? 1}
                              onChange={(e) =>
                                updateItemParams(item.uid, {
                                  rounds: Math.max(1, Math.min(99, Number(e.target.value) || 1)),
                                })
                              }
                              className="w-16 h-8.5 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-center text-[13px] font-semibold tabular text-[var(--text-primary)] disabled:opacity-50"
                            />
                          </label>
                        </div>
                      )}

                      {item.moduleId === "chest" && (
                        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border-subtle)]">
                          <select
                            disabled={runnerState.running}
                            value={p.chestRegion ?? "all"}
                            onChange={(e) =>
                              updateItemParams(item.uid, {
                                chestRegion: e.target.value as ChestQueueRegion,
                              })
                            }
                            className="flex-1 min-w-[200px] h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                          >
                            {(Object.keys(CHEST_REGION_LABELS) as ChestQueueRegion[]).map((reg) => (
                              <option key={reg} value={reg}>
                                {CHEST_REGION_LABELS[reg]}
                              </option>
                            ))}
                          </select>
                        </div>
                      )}

                      {item.moduleId === "shiny" && (
                        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border-subtle)]">
                          <select
                            disabled={runnerState.running}
                            value={shinyRouteOptions.some(o=>o.id===p.shinyRouteId) ? p.shinyRouteId : ""}
                            onChange={(e) =>
                              updateItemParams(item.uid, { shinyRouteId: e.target.value })
                            }
                            className="flex-1 min-w-[150px] h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                          >
                            {!shinyRouteOptions.some(o=>o.id===p.shinyRouteId) && <option value="" disabled>请选择刷闪路线</option>}
                            {shinyRouteOptions.map((opt) => (
                              <option key={opt.id} value={opt.id}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                          <select
                            disabled={runnerState.running}
                            value={p.shinyMode ?? "clear"}
                            onChange={(e) =>
                              updateItemParams(item.uid, {
                                shinyMode: e.target.value === "fast" ? "fast" : "clear",
                              })
                            }
                            className="h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                          >
                            <option value="clear">清怪刷闪</option>
                            <option value="fast">极速扫闪</option>
                          </select>
                          <label className="inline-flex items-center gap-1.5 text-[13px] text-[var(--text-secondary)] cursor-pointer">
                            <input
                              type="checkbox"
                              disabled={runnerState.running}
                              checked={Boolean(p.shinyInfinite)}
                              onChange={(e) =>
                                updateItemParams(item.uid, { shinyInfinite: e.target.checked })
                              }
                              className="w-3.5 h-3.5 accent-[var(--accent)]"
                            />
                            <span>一直</span>
                          </label>
                          {!p.shinyInfinite && (
                            <input
                              type="number"
                              min={1}
                              max={999}
                              disabled={runnerState.running}
                              value={p.rounds ?? 20}
                              onChange={(e) =>
                                updateItemParams(item.uid, {
                                  rounds: Math.max(1, Math.min(999, Number(e.target.value) || 20)),
                                })
                              }
                              className="w-16 h-8.5 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-center text-[13px] font-semibold tabular text-[var(--text-primary)] disabled:opacity-50"
                            />
                          )}
                        </div>
                      )}

                      {item.moduleId === "boss" && (() => {
                        const allNames = [...XYSG_BOSS_ORDER, ...FLS_BOSS_ORDER];
                        const summary = summarizeVerifiedBossDailyCounts(bossDailyCounts, allNames);
                        return (
                          <div className="flex items-center justify-between gap-2 pt-2 border-t border-[var(--border-subtle)] text-[12.5px]">
                            {summary.verifiedCount > 0 ? (
                              <span
                                title="仅统计今日已点开地图首领头像查证过剩余次数的首领"
                                className="px-2 py-0.5 rounded-md border border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-400 font-semibold tabular"
                              >
                                {summary.verifiedCount === summary.totalCount
                                  ? `今日总剩 ${summary.remaining}/${summary.limit}`
                                  : `已查证 ${summary.verifiedCount}/${summary.totalCount} · 剩 ${summary.remaining}/${summary.limit}`}
                              </span>
                            ) : (
                              <span />
                            )}
                            <button
                              type="button"
                              onClick={() => onNavigateModule("boss")}
                              className="text-[12px] text-[var(--accent)] hover:underline cursor-pointer"
                            >
                              去选首领 / 策略
                            </button>
                          </div>
                        );
                      })()}

                      {item.moduleId === "silver" && (
                        <div className="flex items-center gap-2 pt-2 border-t border-[var(--border-subtle)] text-[13px] text-[var(--text-secondary)]">
                          <span>每只施放次数</span>
                          <input
                            type="number"
                            min={1}
                            max={100}
                            disabled={runnerState.running}
                            value={p.silverCasts ?? 25}
                            onChange={(e) =>
                              updateItemParams(item.uid, {
                                silverCasts: Math.max(1, Math.min(100, Number(e.target.value) || 25)),
                              })
                            }
                            className="w-20 h-8.5 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-center text-[13px] font-semibold tabular text-[var(--text-primary)] disabled:opacity-50"
                          />
                          <span>次</span>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </section>

        {/* Right: 04:00 Schedule + Notify + Post-Action + Logs */}
        <div className="lg:col-span-5 min-w-0 min-h-0 flex flex-col gap-3.5 overflow-y-auto">
          {/* 04:00+ Daily Reset Schedule */}
          <section className="shrink-0 az-card p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Clock className="w-4 h-4 text-[var(--accent)]" />
                <span className="text-[14.5px] font-bold text-[var(--text-primary)]">
                  定时触发
                </span>
              </div>
              <label className="inline-flex items-center gap-1.5 text-[13px] text-[var(--text-secondary)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={config.scheduleEnabled}
                  onChange={(e) =>
                    updateConfig((prev) => ({
                      ...prev,
                      scheduleEnabled: e.target.checked,
                    }))
                  }
                  className="w-4 h-4 accent-[var(--accent)] cursor-pointer"
                />
                <span>开启定时</span>
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <input
                type="time"
                value={config.scheduleTime}
                onChange={(e) =>
                  updateConfig((prev) => ({
                    ...prev,
                    scheduleTime: normalizeScheduleTime(e.target.value),
                    scheduleLastTriggeredDate: "",
                  }))
                }
                className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[14px] font-semibold tabular text-[var(--text-primary)]"
              />
              {(["04:05", "04:15", "04:30"] as const).map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() =>
                    updateConfig((prev) => ({
                      ...prev,
                      scheduleTime: preset,
                      scheduleEnabled: true,
                      scheduleLastTriggeredDate: "",
                    }))
                  }
                  className={`h-9 px-2.5 rounded-lg border text-[12.5px] font-semibold tabular cursor-pointer ${
                    config.scheduleTime === preset && config.scheduleEnabled
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {preset}
                </button>
              ))}
              <label className="ml-auto inline-flex items-center gap-1.5 text-[12.5px] text-[var(--text-secondary)] cursor-pointer">
                <input
                  type="checkbox"
                  checked={config.scheduleDaily}
                  onChange={(e) =>
                    updateConfig((prev) => ({ ...prev, scheduleDaily: e.target.checked }))
                  }
                  className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
                />
                <span>每天循环</span>
              </label>
            </div>

            {runnerState.scheduleActive && runnerState.scheduleNextText && (
              <div className="text-[12.5px] font-medium text-[var(--accent)] tabular">
                下次执行：{runnerState.scheduleNextText}
              </div>
            )}
          </section>

          {/* Post-completion Notification */}
          <section className="shrink-0 az-card p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Bell className="w-4 h-4 text-[var(--accent)]" />
                <span className="text-[14.5px] font-bold text-[var(--text-primary)]">
                  完成后通知
                </span>
              </div>
              <label className="inline-flex items-center gap-1.5 text-[13px] text-[var(--text-secondary)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={config.notifyEnabled}
                  onChange={(e) =>
                    updateConfig((prev) => ({ ...prev, notifyEnabled: e.target.checked }))
                  }
                  className="w-4 h-4 accent-[var(--accent)] cursor-pointer"
                />
                <span>开启通知</span>
              </label>
            </div>

            <div className="grid grid-cols-3 gap-1.5">
              {NOTIFY_CHANNEL_ORDER.map((ch, idx) => {
                const align = idx === 0 ? "left" : idx === 2 ? "right" : "center";
                return (
                  <div
                    key={ch}
                    onClick={() => updateConfig((prev) => ({ ...prev, notifyChannel: ch }))}
                    className={`h-8.5 px-2 rounded-lg border text-[12.5px] font-medium flex items-center justify-between gap-1 cursor-pointer select-none ${
                      config.notifyChannel === ch
                        ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                    }`}
                  >
                    <span className="truncate">{NOTIFY_CHANNEL_META[ch].label}</span>
                    <ChannelTutorialBadge channel={ch} align={align} />
                  </div>
                );
              })}
            </div>

            <div className="flex items-center gap-2">
              <input
                type="text"
                value={config.notifyTarget}
                onChange={(e) =>
                  updateConfig((prev) => ({ ...prev, notifyTarget: e.target.value }))
                }
                placeholder={channelMeta.placeholder}
                className="h-9 flex-1 min-w-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 text-[13px] text-[var(--text-primary)]"
              />
              <button
                type="button"
                disabled={testingNotify || !config.notifyTarget.trim()}
                onClick={() => void handleTestNotify()}
                className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] font-medium text-[var(--accent)] flex items-center gap-1 shrink-0 cursor-pointer disabled:opacity-40"
              >
                <Send className="w-3.5 h-3.5" />
                <span>{testingNotify ? "发送中" : "测试"}</span>
              </button>
            </div>
          </section>

          {/* Post-completion System Action */}
          <section className="shrink-0 az-card p-4 space-y-2.5">
            <div className="flex items-center gap-2">
              <Power className="w-4 h-4 text-[var(--accent)]" />
              <span className="text-[14.5px] font-bold text-[var(--text-primary)]">
                完成后操作
              </span>
            </div>
            <div className="grid grid-cols-3 gap-1.5">
              {(
                [
                  { id: "none", label: "无操作" },
                  { id: "exit_game", label: "退出游戏" },
                  { id: "shutdown", label: "完成后关机" },
                ] as Array<{ id: PostQueueAction; label: string }>
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => updateConfig((prev) => ({ ...prev, postAction: opt.id }))}
                  className={`h-8.5 rounded-lg border text-[13px] font-medium cursor-pointer ${
                    config.postAction === opt.id
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <label className="pt-1 inline-flex items-center gap-2 text-[13px] text-[var(--text-primary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={config.autoExitChildSession}
                onChange={(e) =>
                  updateConfig((prev) => ({
                    ...prev,
                    autoExitChildSession: e.target.checked,
                  }))
                }
                className="w-4 h-4 accent-[var(--accent)] cursor-pointer"
              />
              <span>如果在子会话中运行，完成后自动退出子会话</span>
            </label>
          </section>

          {/* Live Execution Logs */}
          <section className="flex-1 min-h-44 az-card p-4 flex flex-col gap-2 overflow-hidden">
            <div className="shrink-0 flex items-center justify-between">
              <span className="text-[14px] font-bold text-[var(--text-primary)]">
                队列执行日志
              </span>
              {runnerState.logs.length > 0 && (
                <button
                  type="button"
                  onClick={() => taskQueueRunner.clearLogs()}
                  className="text-[12px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  清空
                </button>
              )}
            </div>
            <div className="flex-1 min-h-0 overflow-y-auto space-y-1 text-[12.5px] font-mono pr-1">
              {runnerState.logs.length === 0 ? (
                <div className="text-[var(--text-muted)] py-4 text-center font-sans text-[13px]">
                  暂无日志
                </div>
              ) : (
                runnerState.logs.map((entry) => (
                  <div
                    key={entry.id}
                    className={`leading-snug ${
                      entry.level === "error"
                        ? "text-[var(--danger)]"
                        : entry.level === "warn"
                          ? "text-amber-500"
                          : entry.level === "ok"
                            ? "text-emerald-600 dark:text-emerald-400"
                            : "text-[var(--text-secondary)]"
                    }`}
                  >
                    <span className="text-[var(--text-muted)] mr-1.5">[{entry.time}]</span>
                    <span>{entry.text}</span>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>
      </div>

      {shinyWarnModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="queue-shiny-warn-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
        >
          <div className="w-full max-w-md rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-5 shadow-2xl space-y-4">
            <div className="space-y-1.5">
              <h2
                id="queue-shiny-warn-title"
                className="text-[16px] font-bold text-[var(--text-primary)]"
              >
                加入「自动刷闪」提示
              </h2>
              <p className="text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
                自动刷闪在刷出闪光（星彩）后会<strong className="text-[var(--text-primary)]">强制停手</strong>，并直接把<strong className="text-[var(--text-primary)]">整个自动队列暂停并保留断点</strong>，避免继续跑后续任务把星彩跑丢。
              </p>
              <p className="text-[13px] font-medium text-amber-600 dark:text-amber-400">
                推荐将「自动刷闪」任务后置到队列末尾执行。
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-4 pt-1">
              <label className="inline-flex items-center gap-2 text-[13.5px] text-[var(--text-primary)] cursor-pointer select-none">
                <input
                  type="radio"
                  name="queue-shiny-warn-choice"
                  checked={shinyWarnChoice === "always"}
                  onChange={() => setShinyWarnChoice("always")}
                  className="accent-[var(--accent)]"
                />
                <span>每次都提醒</span>
              </label>
              <label className="inline-flex items-center gap-2 text-[13.5px] text-[var(--text-primary)] cursor-pointer select-none">
                <input
                  type="radio"
                  name="queue-shiny-warn-choice"
                  checked={shinyWarnChoice === "never"}
                  onChange={() => setShinyWarnChoice("never")}
                  className="accent-[var(--accent)]"
                />
                <span>不再提醒</span>
              </label>
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => confirmShinyWarnModal(true)}
                className="h-9 px-3.5 rounded-xl border border-amber-500/50 bg-amber-500/12 text-[13.5px] font-semibold text-amber-700 dark:text-amber-300 cursor-pointer hover:bg-amber-500/20"
              >
                一键后置刷闪
              </button>
              <button
                type="button"
                onClick={() => confirmShinyWarnModal(false)}
                className="h-9 px-4 rounded-xl text-[13.5px] font-semibold cursor-pointer"
                style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
              >
                我知道了
              </button>
            </div>
          </div>
        </div>
      )}

      {dragItem && (
        <div
          aria-hidden="true"
          className="ruby-drag-ghost fixed z-50 pointer-events-none px-3.5 py-3 flex items-center gap-2.5"
          style={{
            left: dragItem.x - dragItem.offsetX,
            top: dragItem.y - dragItem.offsetY,
            width: Math.max(260, Math.min(560, dragItem.width)),
          }}
        >
          <GripVertical className="w-4 h-4 text-[var(--accent)] shrink-0" />
          <span className="w-6 h-6 rounded-full bg-[var(--accent)] text-white text-[12px] font-bold flex items-center justify-center shrink-0 tabular">
            {dragItem.index + 1}
          </span>
          <div className="min-w-0 flex-1">
            <div className="text-[14px] font-bold text-[var(--text-primary)] truncate">
              {dragItem.label}
            </div>
            <div className="text-[12px] text-[var(--text-secondary)] truncate">
              {dragItem.summary}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
