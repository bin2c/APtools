import { useState } from "react";
import { autoTaskBridge, type AutoTaskStatus } from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";

const slots = [
  ["采矿", 5, "采矿先锋 III 优先，同级按效率"],
  ["照料", 5, "牧场、投食点和孵化桩按实际数量分配"],
  ["伐木", 1, "林果园 · 采伐先锋 III 优先"],
  ["耕作", 2, "播种用种植先锋 · 收获取最高分"],
  ["浇水", 1, "浇水效率"],
  ["元素", 1, "仅元素祭场，不含元素石炉"],
] as const;

export function DispatchPanel({ status, onStatus }: {
  status: AutoTaskStatus;
  onStatus: (status: AutoTaskStatus) => void;
}) {
  const [fast, setFast] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const bound = useAppStore(s => s.boundWindow.bound);
  const own = status.activeTaskId?.startsWith("homestead_");
  async function run(action: "preview" | "dispatch" | "stop") {
    setBusy(true);
    setError("");
    try {
      const next = action === "stop" ? await autoTaskBridge.emergencyStop()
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
    <section className="flex-1 min-w-0 overflow-y-auto space-y-4 pr-2 text-[var(--text-primary)]">
      <header>
        <h2 className="text-lg font-bold">一键派驻最优家园奇波</h2>
        <p className="mt-1 text-[13px] text-[var(--text-secondary)]">
          停在游戏主菜单或家园中枢即可启动，任务会自动进入奇波管理；它会移动鼠标，逐只读取工种分数和天赋。按 {pauseKey} 急停。
        </p>
      </header>
      <div className="grid grid-cols-2 xl:grid-cols-3 gap-2">
        {slots.map(([job, count, note]) => (
          <div key={job} className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3">
            <div className="flex items-center justify-between font-semibold text-sm">
              {job}<span className="text-[var(--accent)]">优先分配 {count} 只</span>
            </div>
            <div className="mt-1 text-xs text-[var(--text-secondary)]">{note}</div>
          </div>
        ))}
      </div>
      <div className="space-y-2 text-[13px] leading-6">
        <p>最多 15 只，按建筑管理实际数量分配，缺少的建筑跳过，剩余名额按上方顺序补给其他已扫描的岗位，每只只占一个岗位。按游戏数据中的家园效率表换算，牧场取照料最高分，投食点比较狩猎先锋与狩猎直觉的预计收益，孵化限带促进孵化的中小型奇波。矿场和林果园的三级先锋不足时按效率补位，专用照料和播种技能缺失时留空并报告。</p>
        <label className="flex flex-wrap items-center gap-2">
          <input type="checkbox" checked={fast} disabled={busy || status.running}
            onChange={event => setFast(event.target.checked)} />
          <strong>快速优选</strong>
          <span className="text-[var(--text-secondary)]">
            按评分降序、天赋最高 10% 估算，后排无法反超时跳过。取消勾选可完整扫描。
          </span>
        </label>
        <p className="text-[var(--warning)]">正式派驻先撤回全部，确认小屋人数为 0 后再盘点建筑、选入奇波，最后依次精确派驻到生产建筑、牧场和耕作小屋。中途停止不会自动复原。预览只切换页面、筛选和读取详情。</p>
        <div className="flex items-center gap-3 flex-wrap">
          {own && status.running ? (
            <button disabled={busy} onClick={() => void run("stop")} className="rounded-lg px-4 py-2 text-white bg-[var(--danger)] cursor-pointer">停止任务 · {pauseKey}</button>
          ) : (
            <>
              <button disabled={busy || !bound || status.running} onClick={() => void run("preview")}
                className="rounded-lg border border-[var(--border-subtle)] px-4 py-2 cursor-pointer disabled:opacity-50">仅扫描预览</button>
              <button disabled={busy || !bound || status.running} onClick={() => void run("dispatch")}
                className="rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] px-4 py-2 font-semibold cursor-pointer disabled:opacity-50">撤回全部并一键派驻</button>
            </>
          )}
          {!bound && <span>请先绑定游戏窗口</span>}
          {!own && status.running && <span>请先停止其他自动任务</span>}
        </div>
        {error && <p role="alert" className="text-[var(--danger)]">{error}</p>}
      </div>
      {own && (
        <div className="rounded-xl border border-[var(--border-subtle)] p-3 space-y-2">
          <p role="status" className="text-sm font-semibold">{status.message}</p>
          <div className="text-xs leading-6 text-[var(--text-secondary)] select-text">
            {status.logs.slice().reverse().map((line, i) => <div key={i}>{line}</div>)}
          </div>
        </div>
      )}
    </section>
  );
}
