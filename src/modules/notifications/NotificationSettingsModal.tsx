import { useEffect, useState } from "react";
import { Bell, CheckCircle2, HelpCircle, Loader2, Send, Sparkles, X } from "lucide-react";
import {
  loadTaskQueueConfig,
  saveTaskQueueConfig,
  type NotifyChannel,
  type TaskQueueConfig,
} from "@/modules/autotask/taskQueueConfig";
import {
  NOTIFY_CHANNEL_ORDER,
  NOTIFY_CHANNEL_TUTORIALS,
  NOTIFY_CONFIG_CHANGED_EVENT,
  emitNotifyConfigChanged,
  sendTestNotification,
} from "./notifyChannels";

export interface NotificationSettingsModalProps {
  open: boolean;
  onClose: () => void;
  notify: (msg: string) => void;
}

export function ChannelTutorialBadge({
  channel,
  align = "center",
}: {
  channel: NotifyChannel;
  align?: "left" | "center" | "right";
}) {
  const info = NOTIFY_CHANNEL_TUTORIALS[channel];
  const posClass =
    align === "left"
      ? "left-0"
      : align === "right"
        ? "right-0"
        : "left-1/2 -translate-x-1/2";
  return (
    <span
      className="relative inline-flex items-center group/help"
      onClick={(e) => e.stopPropagation()}
    >
      <span
        tabIndex={0}
        role="button"
        aria-label={`${info.label}配置教程`}
        className="w-4.5 h-4.5 rounded-full inline-flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--accent)] hover:bg-[var(--bg-active)] transition-colors cursor-help"
      >
        <HelpCircle className="w-3.5 h-3.5" />
      </span>
      <div
        role="tooltip"
        className={`pointer-events-none opacity-0 group-hover/help:opacity-100 group-focus-within/help:opacity-100 transition-opacity duration-150 absolute ${posClass} top-full mt-2 z-50 w-76 rounded-xl border border-[var(--border-strong,var(--border-subtle))] bg-[#0f172a] text-[#f1f5f9] shadow-2xl p-3 text-left`}
      >
        <div className="text-[12.5px] font-bold text-[#93c5fd] mb-1.5 flex items-center gap-1.5">
          <HelpCircle className="w-3.5 h-3.5 shrink-0" />
          <span>{info.tutorialTitle}</span>
        </div>
        <ol className="space-y-1 text-[11.5px] leading-relaxed text-[#e2e8f0]">
          {info.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        {info.tip && (
          <div className="mt-2 pt-1.5 border-t border-white/10 text-[11px] leading-relaxed text-[#fde68a]">
            提示：{info.tip}
          </div>
        )}
      </div>
    </span>
  );
}

export function NotificationSettingsModal({
  open,
  onClose,
  notify,
}: NotificationSettingsModalProps) {
  const [config, setConfig] = useState<TaskQueueConfig>(() => loadTaskQueueConfig());
  const [testing, setTesting] = useState(false);

  useEffect(() => {
    if (open) {
      setConfig(loadTaskQueueConfig());
    }
  }, [open]);

  useEffect(() => {
    const sync = () => setConfig(loadTaskQueueConfig());
    window.addEventListener(NOTIFY_CONFIG_CHANGED_EVENT, sync);
    return () => window.removeEventListener(NOTIFY_CONFIG_CHANGED_EVENT, sync);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const update = (updater: (prev: TaskQueueConfig) => TaskQueueConfig) => {
    setConfig((prev) => {
      const next = saveTaskQueueConfig(updater(prev));
      emitNotifyConfigChanged();
      return next;
    });
  };

  const activeMeta = NOTIFY_CHANNEL_TUTORIALS[config.notifyChannel];

  const handleTest = async () => {
    if (!config.notifyTarget.trim()) {
      notify("请先填写 Webhook 地址或 Server酱 SendKey");
      return;
    }
    setTesting(true);
    try {
      await sendTestNotification(config.notifyChannel, config.notifyTarget);
      notify(`已向 ${activeMeta.label} 发送测试通知，请查看手机/群消息`);
    } catch (err) {
      notify(`发送测试通知失败：${String(err)}`);
    } finally {
      setTesting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="通知设置"
      onClick={onClose}
      className="fixed inset-0 z-50 bg-black/55 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[540px] rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] shadow-2xl overflow-visible"
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-[var(--bg-active)] border border-[var(--accent)]/40 flex items-center justify-center text-[var(--accent)] shrink-0">
              <Bell className="w-4.5 h-4.5" />
            </div>
            <div className="min-w-0">
              <h2 className="text-[16px] font-bold text-[var(--text-primary)] leading-tight">
                通知设置
              </h2>
              <p className="text-[12px] text-[var(--text-muted)] mt-0.5">
                刷到闪光奇波或任务完成时，自动推送到飞书 / 企业微信 / Server酱
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭通知设置"
            className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] flex items-center justify-center cursor-pointer shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-4">
          {/* Master toggle + trigger conditions */}
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-3.5 space-y-3">
            <label className="flex items-center justify-between gap-3 cursor-pointer select-none">
              <div>
                <div className="text-[13.5px] font-semibold text-[var(--text-primary)]">
                  开启远程推送通知
                </div>
                <div className="text-[11.5px] text-[var(--text-muted)]">
                  与「自动任务队列」共用同一套通知配置，修改后立即保存生效
                </div>
              </div>
              <input
                type="checkbox"
                checked={config.notifyEnabled}
                onChange={(e) =>
                  update((prev) => ({ ...prev, notifyEnabled: e.target.checked }))
                }
                className="w-4.5 h-4.5 accent-[var(--accent)] cursor-pointer shrink-0"
              />
            </label>

            <div className="pt-2.5 border-t border-[var(--border-subtle)] flex flex-wrap items-center gap-4">
              <label className="inline-flex items-center gap-2 text-[12.5px] font-medium text-[var(--text-primary)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={config.notifyOnShiny !== false}
                  onChange={(e) =>
                    update((prev) => ({ ...prev, notifyOnShiny: e.target.checked }))
                  }
                  className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
                />
                <Sparkles className="w-3.5 h-3.5 text-[#f59e0b]" />
                <span>刷到闪光奇波时通知</span>
              </label>

              <label className="inline-flex items-center gap-2 text-[12.5px] font-medium text-[var(--text-primary)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={config.notifyOnComplete !== false}
                  onChange={(e) =>
                    update((prev) => ({ ...prev, notifyOnComplete: e.target.checked }))
                  }
                  className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
                />
                <CheckCircle2 className="w-3.5 h-3.5 text-[var(--success)]" />
                <span>任务完成时通知</span>
              </label>
            </div>
          </div>

          {/* Channel selection with 3 question-mark hover tutorial tooltips */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                通知渠道
              </span>
              <span className="text-[11.5px] text-[var(--text-muted)]">
                鼠标移到各渠道「?」上查看配置教程
              </span>
            </div>
            <div className="grid grid-cols-3 gap-2">
              {NOTIFY_CHANNEL_ORDER.map((ch, idx) => {
                const active = config.notifyChannel === ch;
                const align = idx === 0 ? "left" : idx === 2 ? "right" : "center";
                return (
                  <div
                    key={ch}
                    onClick={() => update((prev) => ({ ...prev, notifyChannel: ch }))}
                    className={`h-10 px-2.5 rounded-xl border text-[13px] font-medium flex items-center justify-between gap-1 cursor-pointer select-none transition-colors ${
                      active
                        ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--border-strong,var(--accent))]"
                    }`}
                  >
                    <span className="truncate">{NOTIFY_CHANNEL_TUTORIALS[ch].label}</span>
                    <ChannelTutorialBadge channel={ch} align={align} />
                  </div>
                );
              })}
            </div>
          </div>

          {/* Webhook / SendKey input */}
          <div className="space-y-1.5">
            <label className="text-[12.5px] font-semibold text-[var(--text-primary)] block">
              {activeMeta.label}地址 / 密钥
            </label>
            <input
              type="text"
              value={config.notifyTarget}
              onChange={(e) =>
                update((prev) => ({ ...prev, notifyTarget: e.target.value }))
              }
              placeholder={activeMeta.placeholder}
              className="w-full h-10 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 text-[13px] text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent)]"
            />
            <div className="text-[11.5px] text-[var(--text-muted)]">
              {activeMeta.hint}
            </div>
          </div>
        </div>

        {/* Footer */}
        <div className="px-5 py-3.5 border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 rounded-b-2xl flex items-center justify-between gap-2">
          <button
            type="button"
            disabled={testing || !config.notifyTarget.trim()}
            onClick={() => void handleTest()}
            className="h-9 px-3.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            {testing ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Send className="w-3.5 h-3.5 text-[var(--accent)]" />
            )}
            <span>{testing ? "发送中..." : "发送测试通知"}</span>
          </button>

          <button
            type="button"
            onClick={onClose}
            className="h-9 px-5 rounded-lg text-[13px] font-semibold cursor-pointer"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
          >
            完成
          </button>
        </div>
      </div>
    </div>
  );
}
