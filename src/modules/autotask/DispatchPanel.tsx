import { useState } from "react";
import { Home, Play, Search, Square } from "lucide-react";
import { autoTaskBridge, DEFAULT_AUTO_TASK_STATUS, type AutoTaskStatus } from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import { SwitchRow, TaskLogPanel, TaskStatusBar } from "./autoTaskShared";

const SLOTS = [
  ["采矿", 5],
  ["照料", 5],
  ["耕作", 2],
  ["伐木", 1],
  ["浇水", 1],
  ["元素", 1],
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
  const pauseKey = useAppStore((s) => s.settings.hotkeyEmergencyStop);
  const bound = useAppStore((s) => s.boundWindow.bound);
  const own = status.activeTaskId?.startsWith("homestead_") ?? false;
  const displayStatus = own ? status : DEFAULT_AUTO_TASK_STATUS;

  async function run(action: "preview" | "dispatch" | "stop") {
    setBusy(true);
    setError("");
    try {
      const next =
        action === "stop"
          ? await autoTaskBridge.emergencyStop()
          : await autoTaskBridge.startTask("homestead_" + action + (fast ? "" : "_full"));
      onStatus(next);
      if (next.fsmState === "ERROR") setError(next.message);
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-4 overflow-hidden">
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[19px] font-bold tracking-[-0.015em] flex items-center gap-2">
          <Home className="w-5 h-5 text-[var(--accent)]" />
          <span>家园奇波派驻</span>
        </h1>
        <TaskStatusBar
          status={displayStatus}
          onStop={() => void run("stop")}
          emergencyHotkey={pauseKey}
        />
      </header>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-auto">
        <section className="lg:col-span-7">
          <div className="az-card p-5 space-y-5">
            <div className="space-y-2">
              <div className="text-[13.5px] font-semibold text-[var(--text-secondary)]">
                岗位配额
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {SLOTS.map(([job, count]) => (
                  <div
                    key={job}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 flex items-center justify-between text-[14px] font-semibold"
                  >
                    <span>{job}</span>
                    <span className="text-[var(--accent)] tabular">{count} 只</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="pt-2 border-t border-[var(--border-subtle)]">
              <SwitchRow
                label="快速优选"
                checked={fast}
                onChange={(v) => !(busy || status.running) && setFast(v)}
              />
            </div>

            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              {own && status.running ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void run("stop")}
                  className="flex-1 h-10 rounded-lg text-[13.5px] font-semibold inline-flex items-center justify-center gap-2 cursor-pointer"
                  style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
                >
                  <Square className="w-4 h-4" />
                  <span>停止任务 ({pauseKey})</span>
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    disabled={busy || !bound || status.running}
                    onClick={() => void run("dispatch")}
                    className="flex-1 h-10 rounded-lg text-[13.5px] font-semibold inline-flex items-center justify-center gap-2 cursor-pointer disabled:opacity-45"
                    style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                  >
                    <Play className="w-4 h-4" />
                    <span>一键最优派驻</span>
                  </button>
                  <button
                    type="button"
                    disabled={busy || !bound || status.running}
                    onClick={() => void run("preview")}
                    className="h-10 px-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)] text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
                  >
                    <Search className="w-3.5 h-3.5" />
                    <span>仅扫描预览</span>
                  </button>
                </>
              )}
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
        </section>

        <div className="lg:col-span-5 min-h-64 flex flex-col">
          <TaskLogPanel status={displayStatus} />
        </div>
      </div>
    </div>
  );
}
