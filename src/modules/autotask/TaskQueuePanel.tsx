import { useEffect, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Bell,
  Check,
  ListOrdered,
  Play,
  Plus,
  Power,
  Send,
  Settings2,
  Square,
  Trash2,
} from "lucide-react";
import { useAppStore } from "@/stores/useAppStore";
import {
  QUEUE_MODULES,
  QUEUE_MODULE_MAP,
  createQueueItem,
  describeModuleSummary,
  loadTaskQueueConfig,
  saveTaskQueueConfig,
  type NotifyChannel,
  type PostQueueAction,
  type QueueModuleId,
  type TaskQueueConfig,
} from "./taskQueueConfig";
import { taskQueueRunner, type TaskQueueRunnerState } from "./taskQueueRunner";

interface TaskQueuePanelProps {
  onNavigateModule: (target: "boss" | "route" | "shiny" | "dispatch" | "silver") => void;
}

const NOTIFY_CHANNEL_META: Record<
  NotifyChannel,
  { label: string; placeholder: string; hint: string }
> = {
  serverchan: {
    label: "Server酱",
    placeholder: "填写 SendKey（如 SCT12345...）或完整请求 URL",
    hint: "填 SendKey 自动发送至 sctapi.ftqq.com/{SendKey}.send",
  },
  feishu: {
    label: "飞书机器人",
    placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/...",
    hint: "填写飞书群自定义机器人 Webhook 地址",
  },
  wecom: {
    label: "企业微信机器人",
    placeholder: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...",
    hint: "填写企业微信群机器人 Webhook 地址",
  },
};

export function TaskQueuePanel({ onNavigateModule }: TaskQueuePanelProps) {
  const notify = useAppStore((s) => s.notify);
  const [config, setConfig] = useState<TaskQueueConfig>(() => loadTaskQueueConfig());
  const [runnerState, setRunnerState] = useState<TaskQueueRunnerState>(() =>
    taskQueueRunner.getState(),
  );
  const [testingNotify, setTestingNotify] = useState(false);

  useEffect(() => taskQueueRunner.subscribe(setRunnerState), []);

  const updateConfig = (updater: (prev: TaskQueueConfig) => TaskQueueConfig) => {
    setConfig((prev) => saveTaskQueueConfig(updater(prev)));
  };

  const addModule = (moduleId: QueueModuleId) => {
    updateConfig((prev) => ({
      ...prev,
      items: [...prev.items, createQueueItem(moduleId)],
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
      {/* Header */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-3.5">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <ListOrdered size={20} />
          </div>
          <div>
            <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">
              任务队列
            </h1>
            <p className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">
              按顺序串联多个自动模块执行；点击队列中的任意模块即可跳转配置参数
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          {runnerState.shutdownScheduled && (
            <button
              type="button"
              onClick={() => void taskQueueRunner.cancelShutdown().then((m) => notify(m))}
              className="h-9 px-3 rounded-xl border border-amber-500/50 bg-amber-500/15 text-[13px] font-semibold text-amber-600 dark:text-amber-400 cursor-pointer"
            >
              取消计划关机
            </button>
          )}
          {runnerState.running ? (
            <button
              type="button"
              onClick={() => void taskQueueRunner.stop()}
              className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 cursor-pointer"
              style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
            >
              <Square className="w-3.5 h-3.5" />
              <span>停止队列</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={enabledCount === 0}
              onClick={() => void taskQueueRunner.start(config)}
              className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <Play className="w-3.5 h-3.5" />
              <span>启动队列（{enabledCount} 项）</span>
            </button>
          )}
        </div>
      </div>

      {/* Main 2-column content */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        {/* Left: Add Modules + Ordered Queue */}
        <section className="lg:col-span-7 min-h-0 min-w-0 az-card p-4 flex flex-col gap-4 overflow-y-auto">
          <div>
            <div className="text-[13px] font-bold text-[var(--text-primary)] mb-2">
              添加模块到队列
            </div>
            <div className="flex flex-wrap gap-2">
              {QUEUE_MODULES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  disabled={runnerState.running}
                  onClick={() => addModule(m.id)}
                  className="h-8 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[12.5px] font-medium text-[var(--text-primary)] flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
                >
                  <Plus className="w-3.5 h-3.5 text-[var(--accent)]" />
                  <span>{m.label}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="flex-1 min-h-0 flex flex-col gap-2">
            <div className="flex items-center justify-between">
              <span className="text-[13.5px] font-bold text-[var(--text-primary)]">
                执行顺序（共 {config.items.length} 项 · 已启用 {enabledCount} 项）
              </span>
              {runnerState.running && runnerState.currentLabel && (
                <span className="text-[12px] font-medium text-[var(--accent)]">
                  正在执行：{runnerState.currentLabel}
                </span>
              )}
            </div>

            {config.items.length === 0 ? (
              <div className="py-12 text-center text-[13px] text-[var(--text-muted)] rounded-xl border border-dashed border-[var(--border-subtle)]">
                队列为空，请从上方添加需要依次执行的自动模块
              </div>
            ) : (
              <div className="space-y-2">
                {config.items.map((item, idx) => {
                  const meta = QUEUE_MODULE_MAP[item.moduleId];
                  const isCurrent = runnerState.currentUid === item.uid;
                  return (
                    <div
                      key={item.uid}
                      className="rounded-xl border px-3 py-2.5 flex items-center justify-between gap-3 transition-colors"
                      style={{
                        backgroundColor: isCurrent
                          ? "var(--bg-active)"
                          : item.enabled
                            ? "var(--bg-panel)"
                            : "var(--bg-elevated)",
                        borderColor: isCurrent
                          ? "var(--accent)"
                          : item.enabled
                            ? "var(--border-strong)"
                            : "var(--border-subtle)",
                        opacity: item.enabled ? 1 : 0.65,
                      }}
                    >
                      <div className="flex items-center gap-2.5 min-w-0 flex-1">
                        <span className="w-7 h-7 rounded-lg bg-[var(--bg-elevated)] text-[12px] font-bold text-[var(--accent)] flex items-center justify-center shrink-0 tabular">
                          #{idx + 1}
                        </span>

                        <button
                          type="button"
                          role="checkbox"
                          aria-checked={item.enabled}
                          disabled={runnerState.running}
                          onClick={() => toggleItem(item.uid)}
                          className="w-5 h-5 rounded-md border flex items-center justify-center shrink-0 cursor-pointer disabled:opacity-40"
                          style={{
                            backgroundColor: item.enabled ? "var(--accent)" : "var(--bg-panel)",
                            borderColor: item.enabled ? "var(--accent)" : "var(--border-strong)",
                            color: "#FFFFFF",
                          }}
                        >
                          {item.enabled && <Check className="w-3.5 h-3.5" />}
                        </button>

                        {/* Clickable body jumps straight to that module's settings page */}
                        <button
                          type="button"
                          onClick={() => onNavigateModule(meta.navTarget)}
                          className="min-w-0 flex-1 text-left cursor-pointer group"
                          title={`点击进入「${meta.label}」页面进行设置`}
                        >
                          <div className="flex items-center gap-1.5">
                            <span className="text-[14px] font-semibold text-[var(--text-primary)] group-hover:text-[var(--accent)] transition-colors">
                              {meta.label}
                            </span>
                            {isCurrent && (
                              <span className="px-1.5 py-0.5 rounded bg-[var(--accent)] text-white text-[10.5px] font-semibold">
                                执行中
                              </span>
                            )}
                          </div>
                          <div className="text-[11.5px] text-[var(--text-muted)] truncate mt-0.5">
                            {describeModuleSummary(item.moduleId)}
                          </div>
                        </button>
                      </div>

                      <div className="flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          onClick={() => onNavigateModule(meta.navTarget)}
                          className="h-7 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11.5px] text-[var(--text-secondary)] hover:text-[var(--accent)] flex items-center gap-1 cursor-pointer"
                        >
                          <Settings2 className="w-3 h-3" />
                          <span>去设置</span>
                        </button>
                        <button
                          type="button"
                          disabled={runnerState.running || idx === 0}
                          onClick={() => moveItem(idx, -1)}
                          title="上移"
                          className="w-7 h-7 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                        >
                          <ArrowUp className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={runnerState.running || idx === config.items.length - 1}
                          onClick={() => moveItem(idx, 1)}
                          title="下移"
                          className="w-7 h-7 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-30 cursor-pointer"
                        >
                          <ArrowDown className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={runnerState.running}
                          onClick={() => removeItem(item.uid)}
                          title="移除"
                          className="w-7 h-7 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--danger)] disabled:opacity-30 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </section>

        {/* Right: Post-Completion Actions + Live Queue Logs */}
        <div className="lg:col-span-5 min-w-0 min-h-0 flex flex-col gap-3 overflow-y-auto">
          {/* Post-completion Notification */}
          <section className="shrink-0 az-card p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Bell className="w-4 h-4 text-[var(--accent)]" />
                <span className="text-[14px] font-bold text-[var(--text-primary)]">
                  完成后通知
                </span>
              </div>
              <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={config.notifyEnabled}
                  onChange={(e) =>
                    updateConfig((prev) => ({ ...prev, notifyEnabled: e.target.checked }))
                  }
                  className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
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
                  className={`h-8 rounded-lg border text-[12px] font-medium cursor-pointer ${
                    config.notifyChannel === ch
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                  }`}
                >
                  {NOTIFY_CHANNEL_META[ch].label}
                </button>
              ))}
            </div>

            <div className="space-y-1.5">
              <input
                type="text"
                value={config.notifyTarget}
                onChange={(e) =>
                  updateConfig((prev) => ({ ...prev, notifyTarget: e.target.value }))
                }
                placeholder={channelMeta.placeholder}
                className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[12.5px] text-[var(--text-primary)]"
              />
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] text-[var(--text-muted)]">{channelMeta.hint}</span>
                <button
                  type="button"
                  disabled={testingNotify || !config.notifyTarget.trim()}
                  onClick={() => void handleTestNotify()}
                  className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11.5px] font-medium text-[var(--accent)] flex items-center gap-1 shrink-0 cursor-pointer disabled:opacity-40"
                >
                  <Send className="w-3 h-3" />
                  <span>{testingNotify ? "发送中…" : "测试通知"}</span>
                </button>
              </div>
            </div>
          </section>

          {/* Post-completion System Action */}
          <section className="shrink-0 az-card p-4 space-y-2.5">
            <div className="flex items-center gap-2">
              <Power className="w-4 h-4 text-[var(--accent)]" />
              <span className="text-[14px] font-bold text-[var(--text-primary)]">
                完成后系统操作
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
                  className={`h-8 rounded-lg border text-[12px] font-medium cursor-pointer ${
                    config.postAction === opt.id
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            {config.postAction === "shutdown" && (
              <p className="text-[11px] text-amber-600 dark:text-amber-400">
                队列全部完成后将发起 60 秒关机倒计时（仅在自然完成时触发，手动停止不会关机）。
              </p>
            )}
          </section>

          {/* Live Execution Logs */}
          <section className="flex-1 min-h-48 az-card p-4 flex flex-col gap-2 overflow-hidden">
            <div className="shrink-0 flex items-center justify-between">
              <span className="text-[13px] font-bold text-[var(--text-primary)]">
                队列执行日志
              </span>
              {runnerState.logs.length > 0 && (
                <button
                  type="button"
                  onClick={() => taskQueueRunner.clearLogs()}
                  className="text-[11.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  清空
                </button>
              )}
            </div>
            <div className="flex-1 min-h-0 overflow-y-auto space-y-1 text-[12px] font-mono pr-1">
              {runnerState.logs.length === 0 ? (
                <div className="text-[var(--text-muted)] py-4 text-center font-sans">
                  点击右上角「启动队列」开始按顺序执行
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
