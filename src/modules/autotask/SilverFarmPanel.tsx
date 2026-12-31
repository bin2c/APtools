import { sendSingleIfConnected } from "@/modules/autotask/childQueueStart";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { Coins, Play } from "lucide-react";
import {
  autoTaskBridge,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
  type KiboResume,
} from "@/services/autoTaskBridge";
import { kiboBridge } from "@/services/kiboBridge";
import { useAppStore } from "@/stores/useAppStore";
import { loadKiboCatalog } from "@/services/wikiData";
import { KiboResumeCard } from "./KiboResumeCard";
import type { KiboCatalogItem, KiboProgressEntry } from "@/types/kibo";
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
  const [useHutRangeMode, setUseHutRangeMode] = useState(false);
  const [hutStartPos, setHutStartPos] = useState(1);
  const [hutEndPos, setHutEndPos] = useState(18);
  const [kiboProgress, setKiboProgress] = useState<KiboProgressEntry[]>([]);

  const silverCheckpoint = checkpoints.find((c) => c.taskId === "silver_farm");
  const [resume, setResume] = useState<KiboResume | null>(null);
  const [resumeError, setResumeError] = useState("");
  const [catalog, setCatalog] = useState<KiboCatalogItem[]>([]);
  const changedTarget = useRef(false);

  useEffect(() => {
    void loadKiboCatalog().then((data) => setCatalog(data.items)).catch(() => {});
  }, []);

  // SQLite stores the last notice only. The runner resumes from 奇波进度.json
  // even after a notice was cleared or the previous process exited unexpectedly.
  useEffect(() => {
    if (status.running) return;
    let seq = 0;
    const refresh = () => {
      const request = ++seq;
      void autoTaskBridge.getKiboResume().then((saved) => {
        if (request !== seq) return;
        setResume(saved);
        setResumeError("");
        if (saved && !changedTarget.current) setKiboTargetCasts(Math.min(100, saved.target));
      }).catch((error) => {
        if (request !== seq) return;
        setResume(null);
        setResumeError(String(error));
      });
    };
    refresh();
    window.addEventListener("focus", refresh);
    return () => {
      seq++;
      window.removeEventListener("focus", refresh);
    };
  }, [status.running, status.fsmState, silverCheckpoint?.updatedAt]);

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

  const startKiboLoop = async (mode: "run" | "restart" | "reselect" | "probe" | "trial" | "swap") => {
    if (mode === "reselect" && !window.confirm(
      "重选会先备份进度并保留已刷名单，但本批次数会归零。若要保留次数，请按原槽位放回奇波，点「开始 / 继续」。确定重选？"
    )) return;
    if (mode === "restart" && !window.confirm(
      "将备份原进度并从第 1 批 F 级重新开始。确定从头开始？"
    )) return;
    const safeTarget = Math.max(1, Math.min(100, Math.round(kiboTargetCasts) || 25));
    const suffix = useCodexSkillFilter ? "" : ":nocodex";
    const safeStart = Math.max(1, Math.min(500, Math.round(hutStartPos) || 1));
    const safeEnd = Math.max(safeStart, Math.min(500, Math.round(hutEndPos) || safeStart));
    const rangeSuffix = useHutRangeMode ? `:range=${safeStart}-${safeEnd}` : "";
    try {
      const taskId = `silver_farm:${mode}:${safeTarget}${suffix}${rangeSuffix}`;
      if (await sendSingleIfConnected({section:"silver",taskId})) return;
      const next = await autoTaskBridge.startTask(taskId, 0, false);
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
          <button type="button" disabled={status.running} onClick={() => void startKiboLoop("reselect")}
            title="原阵容已更换时使用。备份进度，保留已刷名单，重置本批次数并重新选取。"
            className="h-9 rounded-xl border border-[var(--border-strong)] px-3 text-[13px] text-[var(--accent)] disabled:opacity-40 cursor-pointer">
            重选本批并继续
          </button>
          <TaskStatusBar status={status} onStop={onStop} emergencyHotkey={emergencyHotkey} />
        </div>
      </header>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-y-auto">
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
                onChange={(e) => {
                  changedTarget.current = true;
                  setKiboTargetCasts(Math.max(1, Math.min(100, Number(e.target.value) || 25)));
                }}
                className="w-24 h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] tabular text-[var(--text-primary)] text-center font-semibold disabled:opacity-50"
              />
              <span className="text-[13.5px] text-[var(--text-secondary)]">次</span>
            </div>
          </div>

          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[13.5px] font-semibold text-[var(--text-primary)]">
                自动换批方式
              </span>
              <span className="text-[11.5px] text-[var(--success)] font-medium">
                每批 3 只自动连续换批
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                disabled={status.running}
                onClick={() => setUseHutRangeMode(false)}
                className="h-8 px-2.5 rounded-lg text-[12.5px] font-medium border transition-colors cursor-pointer disabled:opacity-50"
                style={{
                  backgroundColor: !useHutRangeMode ? "var(--bg-active)" : "var(--bg-panel)",
                  borderColor: !useHutRangeMode ? "var(--accent)" : "var(--border-subtle)",
                  color: !useHutRangeMode ? "var(--accent)" : "var(--text-secondary)",
                }}
              >
                按评分全自动 (F→SSS)
              </button>
              <button
                type="button"
                disabled={status.running}
                onClick={() => setUseHutRangeMode(true)}
                className="h-8 px-2.5 rounded-lg text-[12.5px] font-medium border transition-colors cursor-pointer disabled:opacity-50"
                style={{
                  backgroundColor: useHutRangeMode ? "var(--bg-active)" : "var(--bg-panel)",
                  borderColor: useHutRangeMode ? "var(--accent)" : "var(--border-subtle)",
                  color: useHutRangeMode ? "var(--accent)" : "var(--text-secondary)",
                }}
              >
                当前小屋位次区间
              </button>
            </div>
            {useHutRangeMode ? (
              <div className="space-y-1.5 pt-0.5">
                <div className="flex items-center gap-2 text-[12.5px] text-[var(--text-primary)]">
                  <span className="text-[var(--text-secondary)]">从第</span>
                  <input
                    type="number"
                    min={1}
                    max={500}
                    disabled={status.running}
                    value={hutStartPos}
                    onChange={(e) => {
                      const v = Math.max(1, Math.min(500, Number(e.target.value) || 1));
                      setHutStartPos(v);
                      if (v > hutEndPos) setHutEndPos(v);
                    }}
                    className="w-18 h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] tabular text-center font-semibold disabled:opacity-50"
                  />
                  <span className="text-[var(--text-secondary)]">位 刷到第</span>
                  <input
                    type="number"
                    min={1}
                    max={500}
                    disabled={status.running}
                    value={hutEndPos}
                    onChange={(e) =>
                      setHutEndPos(Math.max(hutStartPos, Math.min(500, Number(e.target.value) || hutStartPos)))
                    }
                    className="w-18 h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] tabular text-center font-semibold disabled:opacity-50"
                  />
                  <span className="text-[var(--text-secondary)]">位</span>
                </div>
              </div>
            ) : null}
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
        <div className="lg:col-span-7 min-h-0 flex flex-col gap-3 max-lg:row-start-1">
          {!status.running && resume && <KiboResumeCard save={resume} catalog={catalog} />}
          {!status.running && resumeError && (
            <div className="az-subpanel p-3 text-[13px] text-[var(--danger)]">{resumeError}</div>
          )}
          <div className="flex flex-col min-h-44 flex-1">
          <TaskLogPanel
            status={status}
            headerExtra={
              silverCheckpoint ? (
                <LogActionButton
                  icon="trash"
                  label="清除提示"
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
            {!status.running && silverCheckpoint?.detail && (
              <div className="shrink-0 az-subpanel p-3 text-[13px] text-[var(--text-primary)]">
                上次停止原因　{silverCheckpoint.detail}
              </div>
            )}
          </TaskLogPanel>
          </div>
        </div>
      </div>
    </div>
  );
}
