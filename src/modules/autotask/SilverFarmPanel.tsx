import { useCallback, useEffect, useMemo, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { Coins, Play } from "lucide-react";
import {
  autoTaskBridge,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
} from "@/services/autoTaskBridge";
import { kiboBridge } from "@/services/kiboBridge";
import { useAppStore } from "@/stores/useAppStore";
import type { KiboProgressEntry } from "@/types/kibo";
import { LogActionButton, TaskLogPanel, TaskStatusBar } from "./autoTaskShared";

interface SilverFarmPanelProps {
  status: AutoTaskStatus;
  onStatus: (next: AutoTaskStatus) => void;
  onStop: () => void;
  checkpoints: AutoTaskCheckpoint[];
  onRefreshCheckpoints: () => Promise<void>;
  emergencyHotkey: string;
}

/** 刷奇波技能次数：独立页面（循环参数 + 图鉴进度 + 自己的日志） */
export function SilverFarmPanel({
  status,
  onStatus,
  onStop,
  checkpoints,
  onRefreshCheckpoints,
  emergencyHotkey,
}: SilverFarmPanelProps) {
  const notify = useAppStore((s) => s.notify);
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";

  const [kiboTargetCasts, setKiboTargetCasts] = useState(25);
  const [useCodexSkillFilter, setUseCodexSkillFilter] = useState(true);
  const [kiboProgress, setKiboProgress] = useState<KiboProgressEntry[]>([]);

  const silverCheckpoint = checkpoints.find((c) => c.taskId === "silver_farm");

  const refreshKiboProgress = useCallback(() => {
    void kiboBridge.listProgress().then(setKiboProgress).catch(() => setKiboProgress([]));
  }, []);

  useEffect(() => {
    refreshKiboProgress();
  }, [activeUid, refreshKiboProgress]);

  useEffect(() => {
    let active = true;
    let unlisten: (() => void) | null = null;
    void listen("kibo-progress-updated", () => {
      if (active) refreshKiboProgress();
    })
      .then((fn) => {
        if (!active) fn();
        else unlisten = fn;
      })
      .catch(() => {});
    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, [refreshKiboProgress]);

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

  const startKiboLoop = async (mode: "run" | "restart" | "probe" | "trial" | "swap") => {
    const safeTarget = Math.max(1, Math.min(100, Math.round(kiboTargetCasts) || 25));
    const suffix = useCodexSkillFilter ? "" : ":nocodex";
    try {
      const next = await autoTaskBridge.startTask(
        `silver_farm:${mode}:${safeTarget}${suffix}`,
        0,
        false,
      );
      onStatus(next);
    } catch (err) {
      notify(String(err));
    }
  };

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-4 overflow-hidden">
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Coins className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-[-0.015em]">
            刷奇波技能次数
          </h1>
          <span className="h-6.5 px-2.5 rounded-md bg-[var(--bg-active)] text-[var(--accent)] text-[12px] font-semibold inline-flex items-center">
            塑流圆影 III
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={status.running}
            onClick={() => void startKiboLoop("run")}
            className="h-9 px-4 rounded-xl text-[13.5px] font-semibold flex items-center gap-1.5 disabled:opacity-40 cursor-pointer"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
          >
            <Play className="w-3.5 h-3.5" />
            <span>开始 / 继续</span>
            <span className="px-1.5 py-0.2 rounded bg-black/15 text-[11px] font-semibold">
              {emergencyHotkey} 暂停
            </span>
          </button>
          <TaskStatusBar status={status} onStop={onStop} emergencyHotkey={emergencyHotkey} />
        </div>
      </header>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        {/* 左：循环参数 */}
        <section className="lg:col-span-5 self-start az-card p-5 flex flex-col gap-3.5">
          <h3 className="shrink-0 text-[15.5px] font-bold text-[var(--text-primary)] border-b border-[var(--border-subtle)] pb-3">
            奇波循环设置
          </h3>

          <div className="flex items-center justify-between gap-3">
            <span className="text-[13.5px] text-[var(--text-primary)] font-medium">每只施放次数</span>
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
              <span className="text-[13.5px] text-[var(--text-secondary)]">次</span>
            </div>
          </div>

          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 space-y-2">
            <label className="flex items-center justify-between gap-2 cursor-pointer">
              <span className="text-[13.5px] font-semibold text-[var(--text-primary)]">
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
                  <strong className="text-[var(--success)]">{codexSkillSummary.completed}</strong> 只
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
              <div className="text-[12.5px] text-[var(--text-muted)]">尚未扫描图鉴</div>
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
              开始 / 继续 ({emergencyHotkey} 暂停)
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
        </section>

        {/* 右：本任务的断点提示 + 日志 */}
        <div className="lg:col-span-7 min-h-0 flex flex-col">
          <TaskLogPanel
            status={status}
            headerExtra={
              silverCheckpoint ? (
                <LogActionButton
                  icon="trash"
                  label="清除断点"
                  danger
                  onClick={() =>
                    void autoTaskBridge
                      .clearCheckpoint(silverCheckpoint.taskId)
                      .then(() => onRefreshCheckpoints())
                  }
                />
              ) : undefined
            }
          >
            {silverCheckpoint && (
              <div className="shrink-0 az-subpanel p-3 text-[13px] font-medium text-[var(--text-primary)]">
                断点进度：{silverCheckpoint.stepIndex + 1} / {silverCheckpoint.totalSteps}
                {silverCheckpoint.detail ? ` · ${silverCheckpoint.detail}` : ""}
              </div>
            )}
          </TaskLogPanel>
        </div>
      </div>
    </div>
  );
}
