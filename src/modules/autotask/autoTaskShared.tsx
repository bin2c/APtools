import { useEffect, useRef, type ReactNode } from "react";
import { OctagonAlert, RefreshCw, Terminal, Trash2 } from "lucide-react";
import type { AutoTaskStatus } from "@/services/autoTaskBridge";

export const STATE_BADGE: Record<string, { label: string; bg: string; fg: string }> = {
  IDLE: { label: "待机", bg: "var(--bg-elevated)", fg: "var(--text-secondary)" },
  PREFLIGHT: { label: "准备中", bg: "var(--bg-active)", fg: "var(--accent)" },
  RUNNING: { label: "运行中", bg: "var(--success-soft)", fg: "var(--success)" },
  L1_RETRY: { label: "重试中", bg: "var(--warning-soft)", fg: "var(--warning)" },
  L2_RECOVER: { label: "恢复中", bg: "var(--star-soft)", fg: "var(--star)" },
  SUSPENDED_CHECKPOINT: { label: "已暂停", bg: "var(--warning-soft)", fg: "var(--warning)" },
  DONE: { label: "已完成", bg: "var(--success-soft)", fg: "var(--success)" },
  ERROR: { label: "异常", bg: "var(--danger-soft)", fg: "var(--danger)" },
};

/** 任务页公共头部右侧：状态徽章 + 暂停按钮 */
export function TaskStatusBar({
  status,
  onStop,
  emergencyHotkey,
}: {
  status: AutoTaskStatus;
  onStop: () => void;
  emergencyHotkey: string;
}) {
  const badge = STATE_BADGE[status.fsmState] ?? STATE_BADGE.IDLE;
  return (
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
          onClick={onStop}
          className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 cursor-pointer"
          style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
        >
          <OctagonAlert className="w-4 h-4" />
          <span>暂停 ({emergencyHotkey || "F12"})</span>
        </button>
      )}
    </div>
  );
}

/** 每个任务页各自的运行日志（含状态消息与断点操作） */
export function TaskLogPanel({
  status,
  headerExtra,
  children,
}: {
  status: AutoTaskStatus;
  headerExtra?: ReactNode;
  children?: ReactNode;
}) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const lastLine = status.logs[status.logs.length - 1] ?? "";
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [status.logs.length, lastLine]);
  return (
    <section className="min-h-0 az-card p-5 flex flex-col gap-3 overflow-hidden">
      <div className="shrink-0 flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
        <div className="flex items-center gap-2 text-[15.5px] font-bold text-[var(--text-primary)]">
          <Terminal className="w-4 h-4 text-[var(--accent)]" />
          <span>运行日志</span>
        </div>
        <div className="flex items-center gap-2">{headerExtra}</div>
      </div>

      {children}

      <div className="shrink-0 text-[13px] text-[var(--text-secondary)]">{status.message}</div>

      <div ref={scrollRef} className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 font-mono text-[12.5px] space-y-1.5 text-[var(--text-secondary)]">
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
  );
}

/** 日志面板头部的通用小按钮 */
export function LogActionButton({
  onClick,
  icon,
  label,
  danger,
}: {
  onClick: () => void;
  icon: "refresh" | "trash";
  label: string;
  danger?: boolean;
}) {
  const Icon = icon === "trash" ? Trash2 : RefreshCw;
  return (
    <button
      type="button"
      onClick={onClick}
      className={`h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[12px] flex items-center gap-1 cursor-pointer ${
        danger
          ? "text-[var(--text-secondary)] hover:text-[var(--danger)]"
          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
      }`}
    >
      <Icon className="w-3.5 h-3.5" />
      <span>{label}</span>
    </button>
  );
}

export function SwitchRow({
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
