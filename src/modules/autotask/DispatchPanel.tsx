import { sendSingleIfConnected } from "@/modules/autotask/childQueueStart";
import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Home, Play, RefreshCw, Search, Square, Trash2 } from "lucide-react";
import {
  autoTaskBridge,
  DEFAULT_AUTO_TASK_STATUS,
  type AutoTaskStatus,
  type HomesteadDispatchPlan,
} from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import { SwitchRow, TaskLogPanel, TaskStatusBar } from "./autoTaskShared";

const SLOTS = [
  ["采矿", 5],
  ["照料", 5],
  ["耕作", 2],
  ["伐木", 1],
  ["浇水", 1],
  ["元素", 1],
  ["锻造", 1],
] as const;

export function DispatchPanel({
  status,
  onStatus,
}: {
  status: AutoTaskStatus;
  onStatus: (status: AutoTaskStatus) => void;
}) {
  const [fast, setFast] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [plan, setPlan] = useState<HomesteadDispatchPlan | null>(null);
  const pauseKey = useAppStore((s) => s.settings.hotkeyEmergencyStop);
  const bound = useAppStore((s) => s.boundWindow.bound);
  const own = status.activeTaskId?.startsWith("homestead_") ?? false;
  const displayStatus = own ? status : DEFAULT_AUTO_TASK_STATUS;

  const refreshPlan = useCallback(async () => {
    try {
      const next = await autoTaskBridge.getHomesteadPlan();
      setPlan(next);
    } catch {
      // ignore read errors
    }
  }, []);

  useEffect(() => {
    void refreshPlan();
    let active = true;
    let unsub: (() => void) | null = null;
    void autoTaskBridge
      .subscribeHomesteadPlanUpdated(() => {
        if (active) void refreshPlan();
      })
      .then((fn) => {
        if (active) unsub = fn;
        else fn();
      })
      .catch(() => {});
    return () => {
      active = false;
      if (unsub) unsub();
    };
  }, [refreshPlan]);

  useEffect(() => {
    if (own && !status.running && (status.fsmState === "DONE" || status.fsmState === "ERROR")) {
      void refreshPlan();
    }
  }, [own, status.running, status.fsmState, refreshPlan]);

  async function run(action: "select" | "apply" | "stop") {
    setBusy(true);
    setError("");
    try {
      const taskId =
        action === "select"
          ? "homestead_preview" + (fast ? "" : "_full")
          : "homestead_apply";
      if (action !== "stop" && await sendSingleIfConnected({section:"dispatch",taskId})) return;
      const next =
        action === "stop"
          ? await autoTaskBridge.emergencyStop()
          : await autoTaskBridge.startTask(taskId);
      onStatus(next);
      if (next.fsmState === "ERROR") setError(next.message);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function discardPlan() {
    await autoTaskBridge.clearHomesteadPlan();
    setPlan(null);
  }

  const hasReadyPlan = Boolean(plan && plan.items.length > 0);
  const canApply = Boolean(plan && plan.selectedCount > 0 && !status.running && bound && !busy);

  return (
    <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-4 overflow-hidden">
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="text-[19px] font-bold tracking-[-0.015em] flex items-center gap-2">
            <Home className="w-5 h-5 text-[var(--accent)]" />
            <span>家园奇波派驻</span>
          </h1>
        </div>
        <TaskStatusBar
          status={displayStatus}
          onStop={() => void run("stop")}
          emergencyHotkey={pauseKey}
        />
      </header>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        <section className="lg:col-span-7 min-h-0 flex flex-col gap-3 overflow-y-auto pr-1">
          <div className="az-card p-4 space-y-4 shrink-0">
            <div className="grid grid-cols-3 sm:grid-cols-7 gap-2">
              {SLOTS.map(([job, count]) => (
                <div
                  key={job}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-2 flex items-center justify-between text-[13px] font-semibold"
                >
                  <span>{job}</span>
                  <span className="text-[var(--accent)] tabular">{count}</span>
                </div>
              ))}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-[var(--border-subtle)]">
              <div className="min-w-[140px]">
                <SwitchRow
                  label="快速优选"
                  checked={fast}
                  onChange={(v) => !(busy || status.running) && setFast(v)}
                />
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {own && status.running ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void run("stop")}
                    className="h-9.5 px-4 rounded-lg text-[13px] font-semibold inline-flex items-center justify-center gap-2 cursor-pointer"
                    style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
                  >
                    <Square className="w-4 h-4" />
                    <span>停止任务 ({pauseKey})</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={busy || !bound || status.running}
                    onClick={() => void run("select")}
                    className="h-9.5 px-4 rounded-lg text-[13px] font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-45"
                    style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                  >
                    <Search className="w-4 h-4" />
                    <span>{hasReadyPlan ? "重新扫描选出" : "先选出最优奇波"}</span>
                  </button>
                )}
              </div>
            </div>

            {!bound && (
              <div className="text-[12px] text-[var(--text-muted)]">请先在顶部绑定游戏窗口</div>
            )}
            {error && (
              <div role="alert" className="text-[12.5px] text-[var(--danger)]">
                {error}
              </div>
            )}
          </div>

          {/* 已选出的全部奇波清单 + 是否一键派入确认栏 */}
          {hasReadyPlan && plan && (
            <div className="az-card p-4 flex flex-col gap-3 min-h-0">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-[var(--border-subtle)]">
                <div className="flex items-center gap-2">
                  <CheckCircle2
                    className="w-4.5 h-4.5 shrink-0"
                    style={{ color: plan.applied ? "var(--success)" : "var(--accent)" }}
                  />
                  <span className="text-[14.5px] font-bold text-[var(--text-primary)]">
                    {plan.applied
                      ? `已按以下清单完成派入（${plan.selectedCount}/${plan.totalSlots} 只）`
                      : `已选出最优奇波（共 ${plan.selectedCount}/${plan.totalSlots} 只，尚未改动当前派驻）`}
                  </span>
                </div>
                <div className="flex items-center gap-2 text-[11.5px] text-[var(--text-muted)] tabular">
                  <span>{plan.generatedAt}</span>
                  <button
                    type="button"
                    disabled={status.running}
                    onClick={() => void discardPlan()}
                    title="清空当前清单"
                    className="h-7 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--danger)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>清空</span>
                  </button>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-[12.5px]">
                  <thead>
                    <tr className="border-b border-[var(--border-subtle)] text-[var(--text-muted)] text-[11.5px]">
                      <th className="py-1.5 pr-2 font-medium w-8">#</th>
                      <th className="py-1.5 pr-3 font-medium">岗位</th>
                      <th className="py-1.5 pr-3 font-medium">品种 / 等级</th>
                      <th className="py-1.5 pr-3 font-medium">评分</th>
                      <th className="py-1.5 pr-3 font-medium">技能</th>
                      <th className="py-1.5 font-medium text-right">效率</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]/60">
                    {plan.items.map((item) => (
                      <tr key={`${item.index}-${item.role}`}>
                        <td className="py-2 pr-2 text-[var(--text-muted)] tabular">
                          {item.index}
                        </td>
                        <td className="py-2 pr-3 font-medium text-[var(--text-secondary)] whitespace-nowrap">
                          {item.label}
                        </td>
                        <td className="py-2 pr-3 whitespace-nowrap">
                          {item.missing ? (
                            <span className="text-[var(--warning)]">缺符合条件的个体</span>
                          ) : (
                            <span className="font-semibold text-[var(--text-primary)]">
                              {item.name}
                              <span className="ml-1.5 text-[11.5px] font-medium text-[var(--text-muted)] tabular">
                                Lv.{item.level}
                              </span>
                            </span>
                          )}
                        </td>
                        <td className="py-2 pr-3 whitespace-nowrap tabular">
                          {item.missing ? (
                            <span className="text-[var(--text-muted)]">--</span>
                          ) : (
                            <span className="px-2 py-0.5 rounded-md bg-[var(--bg-active)] text-[var(--accent)] font-bold">
                              {item.score} 分
                            </span>
                          )}
                        </td>
                        <td className="py-2 pr-3 text-[var(--text-primary)]">
                          {item.missing ? (
                            <span className="text-[var(--text-muted)]">--</span>
                          ) : (
                            <span
                              className={
                                item.skillName
                                  ? "font-medium text-[var(--text-primary)]"
                                  : "text-[var(--text-muted)]"
                              }
                            >
                              {item.skillText}
                            </span>
                          )}
                        </td>
                        <td className="py-2 text-right whitespace-nowrap tabular font-semibold text-[var(--text-secondary)]">
                          {item.missing || !item.rate ? "--" : `${item.rate.toFixed(2)}×`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* 确认是否一键派入栏 */}
              <div
                className="rounded-xl border px-3.5 py-3 flex flex-wrap items-center justify-between gap-3"
                style={{
                  backgroundColor: plan.applied ? "var(--success-soft)" : "var(--bg-active)",
                  borderColor: plan.applied ? "var(--success)" : "var(--accent)",
                }}
              >
                <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                  {plan.applied
                    ? "该方案已派入完成，如需调整可重新扫描选出。"
                    : "以上为已选出的全部奇波，是否立即一键派入？"}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={!canApply}
                    onClick={() => void run("apply")}
                    className="h-9 px-4 rounded-lg text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
                    style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                  >
                    <Play className="w-3.5 h-3.5" />
                    <span>{plan.applied ? "再次一键派入" : "确认一键派入"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={busy || !bound || status.running}
                    onClick={() => void run("select")}
                    className="h-9 px-3 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[12.5px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-45"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>重新选出</span>
                  </button>
                </div>
              </div>
            </div>
          )}
        </section>

        <div className="lg:col-span-5 min-h-64 flex flex-col">
          <TaskLogPanel status={displayStatus} />
        </div>
      </div>
    </div>
  );
}
