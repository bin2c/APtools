import { DispatchPanel } from "./DispatchPanel";
import { useEffect, useState } from "react";
import { useTaskPanel } from "./useTaskPanel";
import { AutomationView } from "../automation/AutomationView";
import { SilverFarmPanel } from "./SilverFarmPanel";
import { HomesteadCapturePanel } from "./HomesteadCapturePanel";
import { AutoCombatPanel } from "./AutoCombatPanel";
import { TaskQueuePanel } from "./TaskQueuePanel";

const TASK_NAV = [
  { id: "queue", label: "任务队列", hint: "串联多模块依次执行与完结操作" },
  { id: "route", label: "自动跑图", hint: "沿路线循环探索" },
  { id: "boss", label: "刷地图 Boss", hint: "选择首领、顺序和挑战次数" },
  { id: "shiny", label: "自动刷闪", hint: "发现星彩立即停下提醒你接管" },
  { id: "editor", label: "路线编辑", hint: "在地图上增删、拖动路点" },
  { id: "dispatch", label: "家园奇波派驻", hint: "按建筑分配 · 最多 15 只" },
  { id: "capture", label: "抓取家园毕业奇波", hint: "按家族各抓一只" },
  { id: "silver", label: "刷奇波技能次数", hint: "日渡尘影 · 三人队伍" },
  { id: "combat", label: "自动战斗", hint: "全局总开关、全角色手法与配队" },
] as const;

function activeSection(taskId: string | null) {
  if (taskId?.startsWith("map_boss")) return "boss";
  if (taskId?.startsWith("silver_farm")) return "silver";
  if (taskId?.startsWith("homestead_capture")) return "capture";
  if (taskId?.startsWith("homestead_")) return "dispatch";
  return "route";
}

/**
 * 自动任务壳：只负责左侧任务列表 + 运行状态订阅。
 * 每个任务是一个独立页面（各自的参数、启动按钮、日志），互不共用面板。
 */
export function AutoTaskView() {
  const [selection, setNavSection] = useState<(typeof TASK_NAV)[number]["id"] | null>(null);
  const panel = useTaskPanel("silver_farm");
  const runningId = panel.status.running ? panel.status.activeTaskId : null;
  useEffect(() => {
    if (runningId) setNavSection((current) => current ?? activeSection(runningId));
  }, [runningId]);
  const navSection = selection ?? "route";

  return (
    <div className="h-full w-full flex gap-4 overflow-hidden px-6 py-5">
      <aside aria-label="自动任务列表" className="w-44 shrink-0 flex flex-col gap-1.5 overflow-auto">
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
              <div className="text-[10.5px] text-[var(--text-muted)] leading-snug mt-0.5">
                {item.hint}
              </div>
            </button>
          );
        })}
      </aside>

      {navSection === "queue" ? (
        <TaskQueuePanel onNavigateModule={(target) => setNavSection(target)} />
      ) : navSection === "combat" ? (
        <AutoCombatPanel />
      ) : navSection === "dispatch" ? (
        <DispatchPanel status={panel.status} onStatus={panel.onStatus} />
      ) : navSection === "capture" ? (
        <HomesteadCapturePanel {...panel} />
      ) : navSection === "silver" ? (
        <SilverFarmPanel {...panel} />
      ) : (
        <AutomationView tab={navSection} />
      )}
    </div>
  );
}
