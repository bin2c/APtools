import { useEffect, useMemo, useState } from "react";
import { Coins, HelpCircle, Play } from "lucide-react";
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
      {/* 本任务自己的头部 */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-3.5">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <Coins size={20} />
          </div>
          <div>
            <div className="flex items-center gap-1.5">
              <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">
                刷奇波技能次数
              </h1>
              <span className="relative inline-flex items-center group/help shrink-0">
                <HelpCircle className="w-4 h-4 text-[var(--text-muted)] group-hover/help:text-[var(--accent)] transition-colors" />
                <span
                  role="tooltip"
                  className="pointer-events-none opacity-0 group-hover/help:opacity-100 transition-opacity duration-150 absolute left-1/2 -translate-x-1/2 top-full mt-2 z-50 w-56 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] px-3 py-2 shadow-lg text-left"
                >
                  <span className="block text-[12.5px] font-bold text-[var(--text-primary)]">
                    奇波图鉴进度
                  </span>
                  <span className="block text-[12px] text-[var(--text-secondary)] mt-0.5 leading-snug">
                    自动施放奇波技能，累计图鉴所需的技能使用次数。
                  </span>
                </span>
              </span>
            </div>
            <p className="text-[12.5px] text-[var(--text-secondary)] tabular mt-0.5">
              请先打开深渊「日渡尘影」，选好三人队伍，点开奇波栏，看到可筛选的奇波列表后再开启任务。<br />
              每只默认施放 {kiboTargetCasts} 次 · 自动换批衔接 · 不可与「自动刷地图Boss」同时运行
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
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
      </div>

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
              <div className="text-[12px] text-[var(--text-muted)]">
                尚未扫描奇波图鉴；开启后将自动按图鉴未满 50
                次技能的奇波优先挑选，未扫时按原版评分顺序执行。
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
              <div className="shrink-0 az-subpanel p-3.5 space-y-1 text-[12.5px]">
                <div className="font-semibold text-[var(--text-primary)]">
                  有未跑完的进度（第 {silverCheckpoint.stepIndex + 1} / {silverCheckpoint.totalSteps} 步）
                </div>
                <p className="text-[var(--text-secondary)] leading-relaxed">
                  点上方「开始 / 继续」接着上次的批次跑；想重新来一遍就用「从头开始」。
                  {silverCheckpoint.detail ? ` 上次：${silverCheckpoint.detail}` : ""}
                </p>
              </div>
            )}
          </TaskLogPanel>
        </div>
      </div>
    </div>
  );
}
