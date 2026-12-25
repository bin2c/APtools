import { useEffect, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Bell,
  Check,
  Clock,
  ListOrdered,
  Play,
  Plus,
  Power,
  Send,
  Settings2,
  Square,
  Trash2,
} from "lucide-react";
import { automationBridge } from "@/services/automationBridge";
import { useAppStore } from "@/stores/useAppStore";
import {
  DUEL_REGION_LABELS,
  QUEUE_MODULES,
  QUEUE_MODULE_MAP,
  ROUTE_QUEUE_PRESETS,
  createQueueItem,
  describeQueueItemSummary,
  loadTaskQueueConfig,
  normalizeScheduleTime,
  saveTaskQueueConfig,
  type DuelQueueRegion,
  type NotifyChannel,
  type PostQueueAction,
  type QueueItemParams,
  type QueueModuleId,
  type TaskQueueConfig,
} from "./taskQueueConfig";
import { taskQueueRunner, type TaskQueueRunnerState } from "./taskQueueRunner";

interface TaskQueuePanelProps {
  onNavigateModule: (target: "boss" | "route" | "shiny" | "duel" | "dispatch" | "silver") => void;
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

export function TaskQueuePanel({ onNavigateModule }: TaskQueuePanelProps) {
  const notify = useAppStore((s) => s.notify);
  const [config, setConfig] = useState<TaskQueueConfig>(() => loadTaskQueueConfig());
  const [runnerState, setRunnerState] = useState<TaskQueueRunnerState>(() =>
    taskQueueRunner.getState(),
  );
  const [testingNotify, setTestingNotify] = useState(false);
  const [customRouteOptions, setCustomRouteOptions] = useState<Array<{ id: string; label: string }>>([]);
  const [shinyRouteOptions, setShinyRouteOptions] = useState<Array<{ id: string; label: string }>>([
    { id: "xysg_butterfly_shiny", label: "蝴蝶灭族路线" },
  ]);

  useEffect(() => taskQueueRunner.subscribe(setRunnerState), []);

  useEffect(() => {
    void automationBridge
      .getRoutes()
      .then((file) => {
        const presetIds = new Set(ROUTE_QUEUE_PRESETS.map((p) => p.id));
        const extraNormal = file.routes
          .filter(
            (r) =>
              r.type !== "shiny" &&
              r.id !== "xysg_butterfly_shiny" &&
              !presetIds.has(r.id) &&
              !/^hzr_(?:xysg|fls)_part[123]$/.test(r.id),
          )
          .map((r) => ({ id: r.id, label: `自定义 · ${r.name || r.id}` }));
        setCustomRouteOptions(extraNormal);

        const shinyList = file.routes
          .filter((r) => r.type === "shiny" || r.id === "xysg_butterfly_shiny")
          .map((r) => ({
            id: r.id,
            label: r.id === "xysg_butterfly_shiny" ? "蝴蝶灭族路线" : r.name || r.id,
          }));
        if (shinyList.length > 0) setShinyRouteOptions(shinyList);
      })
      .catch(() => {
        // offline preview fallback
      });
  }, []);

  const updateConfig = (updater: (prev: TaskQueueConfig) => TaskQueueConfig) => {
    setConfig((prev) => {
      const saved = saveTaskQueueConfig(updater(prev));
      taskQueueRunner.refreshScheduleStatus();
      return saved;
    });
  };

  const addModule = (moduleId: QueueModuleId) => {
    updateConfig((prev) => ({
      ...prev,
      items: [...prev.items, createQueueItem(moduleId, prev.items)],
    }));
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

        <div className="flex items-center gap-2.5">
          {runnerState.shutdownScheduled && (
            <button
              type="button"
              onClick={() => void taskQueueRunner.cancelShutdown().then((m) => notify(m))}
              className="h-9 px-3.5 rounded-xl border border-amber-500/50 bg-amber-500/15 text-[13.5px] font-semibold text-amber-600 dark:text-amber-400 cursor-pointer"
            >
              取消计划关机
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
              disabled={enabledCount === 0}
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

          <div className="flex-1 min-h-0 flex flex-col gap-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[14px] font-bold text-[var(--text-primary)]">
                执行顺序（共 {config.items.length} 项 · 已启用 {enabledCount} 项）
              </span>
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

                  return (
                    <div
                      key={item.uid}
                      className={`rounded-xl border p-3.5 transition-colors space-y-2.5 ${
                        isActive
                          ? "border-[var(--accent)] bg-[var(--bg-active)]"
                          : item.enabled
                            ? "border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] opacity-55"
                      }`}
                    >
                      {/* Row Top: Check + Title + Move/Delete */}
                      <div className="flex items-center gap-2.5">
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
                            {describeQueueItemSummary(item)}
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

                      {item.moduleId === "duel" && (
                        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border-subtle)]">
                          <select
                            disabled={runnerState.running}
                            value={p.duelRegion ?? "fls"}
                            onChange={(e) =>
                              updateItemParams(item.uid, {
                                duelRegion: e.target.value as DuelQueueRegion,
                              })
                            }
                            className="flex-1 min-w-[150px] h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                          >
                            {(Object.keys(DUEL_REGION_LABELS) as DuelQueueRegion[]).map((reg) => (
                              <option key={reg} value={reg}>
                                {DUEL_REGION_LABELS[reg]}
                              </option>
                            ))}
                          </select>
                          <select
                            disabled={runnerState.running}
                            value={p.duelMoveMode ?? "fly"}
                            onChange={(e) =>
                              updateItemParams(item.uid, {
                                duelMoveMode: e.target.value === "ground" ? "ground" : "fly",
                              })
                            }
                            className="h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                          >
                            <option value="fly">飞行直达</option>
                            <option value="ground">纯地面跑路</option>
                          </select>
                        </div>
                      )}

                      {item.moduleId === "shiny" && (
                        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--border-subtle)]">
                          <select
                            disabled={runnerState.running}
                            value={p.shinyRouteId || "xysg_butterfly_shiny"}
                            onChange={(e) =>
                              updateItemParams(item.uid, { shinyRouteId: e.target.value })
                            }
                            className="flex-1 min-w-[150px] h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                          >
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
              {(["serverchan", "feishu", "wecom"] as NotifyChannel[]).map((ch) => (
                <button
                  key={ch}
                  type="button"
                  onClick={() => updateConfig((prev) => ({ ...prev, notifyChannel: ch }))}
                  className={`h-8.5 rounded-lg border text-[13px] font-medium cursor-pointer ${
                    config.notifyChannel === ch
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                  }`}
                >
                  {NOTIFY_CHANNEL_META[ch].label}
                </button>
              ))}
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
    </div>
  );
}
