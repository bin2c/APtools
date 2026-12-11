import { useCallback, useEffect, useState } from "react";
import {
  autoTaskBridge,
  DEFAULT_AUTO_TASK_STATUS,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
} from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import { HomeQuickSection } from "./HomeQuickSection";
import { MapBossPanel } from "./MapBossPanel";
import { SilverFarmPanel } from "./SilverFarmPanel";

const TASK_NAV: Array<{ id: "home" | "map_boss" | "silver"; label: string; hint: string }> = [
  { id: "home", label: "一键家园", hint: "收菜 / 孵蛋 / 磨坊 / 出售" },
  { id: "map_boss", label: "地图 Boss", hint: "挑选首领" },
  { id: "silver", label: "刷银币", hint: "奇波循环" },
];

/**
 * 自动任务壳：只负责左侧任务列表 + 运行状态订阅。
 * 每个任务是一个独立页面（各自的参数、启动按钮、日志），互不共用面板。
 */
export function AutoTaskView() {
  const [navSection, setNavSection] = useState<"home" | "map_boss" | "silver">("map_boss");
  const notify = useAppStore((s) => s.notify);
  const emergencyHotkey = useAppStore((s) => s.settings.hotkeyEmergencyStop);

  const [status, setStatus] = useState<AutoTaskStatus>(DEFAULT_AUTO_TASK_STATUS);
  const [checkpoints, setCheckpoints] = useState<AutoTaskCheckpoint[]>([]);

  const refreshCheckpoints = useCallback(async () => {
    const cps = await autoTaskBridge.listCheckpoints();
    setCheckpoints(cps.filter((c) => c.taskId === "map_boss" || c.taskId === "silver_farm"));
  }, []);

  useEffect(() => {
    let active = true;
    void autoTaskBridge.getStatus().then((st) => {
      if (active) setStatus(st);
    });
    void refreshCheckpoints();

    let unlisten: (() => void) | null = null;
    void autoTaskBridge
      .subscribeUpdates((next) => {
        if (!active) return;
        setStatus(next);
        if (next.fsmState === "SUSPENDED_CHECKPOINT" || next.fsmState === "DONE") {
          void refreshCheckpoints();
        }
      })
      .then((fn) => {
        if (!active) fn();
        else unlisten = fn;
      });
    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, [refreshCheckpoints]);

  const handleStop = async () => {
    const next = await autoTaskBridge.emergencyStop();
    setStatus(next);
    await refreshCheckpoints();
    notify("已停止并保存进度");
  };

  return (
    <div className="h-full w-full flex gap-4 overflow-hidden px-6 py-5">
      <aside className="w-44 shrink-0 flex flex-col gap-1.5 overflow-auto">
        {TASK_NAV.map((item) => {
          const active = navSection === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setNavSection(item.id)}
              className={`text-left rounded-xl border px-3 py-2.5 cursor-pointer transition-colors ${
                active
                  ? "border-[var(--accent)] bg-[var(--bg-active)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]"
              }`}
            >
              <div
                className={`text-[13px] font-semibold ${
                  active ? "text-[var(--accent)]" : "text-[var(--text-primary)]"
                }`}
              >
                {item.label}
              </div>
              <div className="text-[10.5px] text-[var(--text-muted)] truncate mt-0.5">
                {item.hint}
              </div>
            </button>
          );
        })}
      </aside>

      {navSection === "home" ? (
        <div className="flex-1 min-w-0 overflow-auto">
          <HomeQuickSection />
        </div>
      ) : navSection === "map_boss" ? (
        <MapBossPanel
          status={status}
          onStatus={setStatus}
          onStop={() => void handleStop()}
          checkpoints={checkpoints}
          onRefreshCheckpoints={refreshCheckpoints}
          emergencyHotkey={emergencyHotkey}
        />
      ) : (
        <SilverFarmPanel
          status={status}
          onStatus={setStatus}
          onStop={() => void handleStop()}
          checkpoints={checkpoints}
          onRefreshCheckpoints={refreshCheckpoints}
          emergencyHotkey={emergencyHotkey}
        />
      )}
    </div>
  );
}
