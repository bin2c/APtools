import { useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  ChevronRight,
  Coins,
  Compass,
  Gift,
  Home,
  ListOrdered,
  Search,
  Egg,
  Radar,
  Sparkles,
  Target,
  Wand2,
} from "lucide-react";
import { useAppStore, type AutoTaskSectionId } from "@/stores/useAppStore";
import { FEATURE_FLAGS } from "@/config/featureFlags";
import { AutomationView } from "../automation/AutomationView";
import { EggPanel } from "./EggPanel";
import { SurveyPanel } from "./SurveyPanel";
import { AutoCombatPanel } from "./AutoCombatPanel";
import { useAutoExitChildSession } from "./childSessionAutoExit";
import { DispatchPanel } from "./DispatchPanel";
import { SilverFarmPanel } from "./SilverFarmPanel";
import { TaskQueuePanel } from "./TaskQueuePanel";
import { useGlobalAutoTaskState, useTaskPanel } from "./useTaskPanel";

type LeafTaskId = Exclude<AutoTaskSectionId, "hub">;

interface TaskTileDef {
  id: LeafTaskId;
  label: string;
  tag: string;
  keywords: string;
  icon: typeof Compass;
}

const RAW_TASK_GROUPS: ReadonlyArray<{
  id: "explore" | "homestead" | "orchestrate";
  label: string;
  items: ReadonlyArray<TaskTileDef>;
}> = [
  {
    id: "explore",
    label: "探索与讨伐",
    items: [
      { id: "route", label: "自动跑图", tag: "分段路线循环", keywords: "paotu route tansuo", icon: Compass },
      { id: "eggs", label: "智能捡蛋", tag: "自动飞行 · 实时拾取", keywords: "eggs jian dan qibo", icon: Egg },
      { id: "survey", label: "一键探测全图奇波", tag: "1000 米 · 星彩记录", keywords: "survey tance xingcai qibo", icon: Radar },
      { id: "chest", label: "每日随机宝箱", tag: "新芽+弗利斯开箱", keywords: "chest baoxiang xiangzi 122 123 宝箱", icon: Gift },
      { id: "boss", label: "刷地图 Boss", tag: "次数优先讨伐", keywords: "boss shouling", icon: Target },
      { id: "shiny", label: "自动刷闪", tag: "见星彩即停", keywords: "shiny shan xingcai", icon: Sparkles },
    ],
  },
  {
    id: "homestead",
    label: "家园与育成",
    items: [
      { id: "dispatch", label: "家园奇波派驻", tag: "16 只自动配岗", keywords: "dispatch jiayuan paizhu", icon: Home },
      { id: "silver", label: "刷奇波技能", tag: "日渡尘影 50 次", keywords: "silver skill jineng", icon: Coins },
    ],
  },
  {
    id: "orchestrate",
    label: "编排与配置",
    items: [
      { id: "queue", label: "任务队列", tag: "串联执行与完结动作", keywords: "queue duilie", icon: ListOrdered },
      { id: "combat", label: "自动战斗", tag: "全局开关与配队手法", keywords: "combat zhandou", icon: Wand2 },
    ],
  },
];

const TASK_GROUPS = RAW_TASK_GROUPS.map((g) => ({
  ...g,
  items: g.items.filter((t) => {
    if (t.id === "eggs" && !FEATURE_FLAGS.enableAutoEggHunt) return false;
    if (t.id === "survey" && !FEATURE_FLAGS.enableFullMapKiboSurvey) return false;
    return true;
  }),
})).filter((g) => g.items.length > 0);

const ALL_TILES = TASK_GROUPS.flatMap((g) => g.items);

function activeSectionFromTaskId(taskId: string | null): LeafTaskId | null {
  if (!taskId) return null;
  if (taskId.startsWith("map_boss")) return "boss";
  if (taskId.startsWith("silver_farm")) return "silver";
  if (taskId.startsWith("homestead_")) return "dispatch";
  return "route";
}

export function AutoTaskView() {
  const section = useAppStore((s) => s.autoTaskSection);
  const setSection = useAppStore((s) => s.setAutoTaskSection);
  const globalTask = useGlobalAutoTaskState();
  const dispatchPanel = useTaskPanel("homestead_dispatch");
  const silverPanel = useTaskPanel("silver_farm");
  const [autoExitChildSession, setAutoExitChildSession] = useAutoExitChildSession();
  const [fromQueue, setFromQueue] = useState(false);
  useEffect(() => {
    if (section === "queue" || section === "hub") setFromQueue(false);
  }, [section]);
  const [filter, setFilter] = useState("");

  useEffect(() => {
    if (
      (section === "eggs" && !FEATURE_FLAGS.enableAutoEggHunt) ||
      (section === "survey" && !FEATURE_FLAGS.enableFullMapKiboSurvey)
    ) {
      setSection("hub");
    }
  }, [section, setSection]);

  const runningId = globalTask.running ? globalTask.activeTaskId : null;
  const runningSection = activeSectionFromTaskId(runningId);
  const runningTile = ALL_TILES.find((t) => t.id === runningSection);

  useEffect(() => {
    if (runningSection && section === "hub") {
      // Keep hub accessible when user explicitly goes back, only highlight running state
    }
  }, [runningSection, section]);

  const filteredGroups = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return TASK_GROUPS;
    return TASK_GROUPS.map((g) => ({
      ...g,
      items: g.items.filter((t) =>
        `${t.label} ${t.tag} ${t.keywords} ${g.label}`.toLowerCase().includes(q),
      ),
    })).filter((g) => g.items.length > 0);
  }, [filter]);

  // Default: Full-bleed Frosted Glass 3-Group Task Hub
  if (section === "hub") {
    return (
      <div className="h-full w-full flex flex-col overflow-y-auto px-6 py-5 gap-6">
        <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <h1 className="text-[22px] font-bold tracking-[-0.02em] text-[var(--text-primary)]">
              自动任务
            </h1>
            {runningTile && (
              <button
                type="button"
                onClick={() => setSection(runningTile.id)}
                className="h-8 px-3 rounded-full border text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                style={{
                  backgroundColor: "var(--success-soft)",
                  borderColor: "var(--success)",
                  color: "var(--success)",
                }}
              >
                <span
                  className="w-2 h-2 rounded-full animate-pulse"
                  style={{ backgroundColor: "var(--success)" }}
                />
                <span>运行中 · {runningTile.label}</span>
                <ChevronRight className="w-4 h-4" />
              </button>
            )}
          </div>

          <div className="relative w-full sm:w-[280px]">
            <Search className="w-4 h-4 text-[var(--text-muted)] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="筛选自动任务..."
              className="w-full h-9.5 pl-10 pr-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--glass-panel)] text-[14px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>
        </header>

        {filteredGroups.length === 0 ? (
          <div className="py-16 text-center text-[14.5px] text-[var(--text-muted)]">
            无匹配任务
          </div>
        ) : (
          <div className="space-y-6">
            {filteredGroups.map((group) => (
              <section key={group.id} className="space-y-3">
                <h2 className="text-[13.5px] font-semibold tracking-wide text-[var(--text-secondary)]">
                  {group.label}
                </h2>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
                  {group.items.map((item) => {
                    const Icon = item.icon;
                    const isRunning = runningSection === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => setSection(item.id)}
                        className="az-hub-tile group px-4 py-3.5 text-left flex items-center gap-3.5 cursor-pointer"
                        style={isRunning ? { borderColor: "var(--success)" } : undefined}
                      >
                        <span
                          className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
                          style={{
                            backgroundColor: isRunning
                              ? "var(--success-soft)"
                              : "var(--bg-active)",
                            color: isRunning ? "var(--success)" : "var(--accent)",
                          }}
                        >
                          <Icon className="w-5 h-5" />
                        </span>
                        <div className="min-w-0 flex-1 flex items-center gap-2">
                          <span className="text-[15px] font-semibold text-[var(--text-primary)] truncate">
                            {item.label}
                          </span>
                          {isRunning && (
                            <span
                              className="w-2 h-2 rounded-full shrink-0"
                              style={{ backgroundColor: "var(--success)" }}
                            />
                          )}
                        </div>
                        <ChevronRight className="w-4 h-4 text-[var(--text-muted)] opacity-0 group-hover:opacity-100 transition-opacity shrink-0" />
                      </button>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>
    );
  }

  // Focused Full-Width Task Mode: frosted top group switcher + 100% workspace width
  const currentGroup =
    TASK_GROUPS.find((g) => g.items.some((i) => i.id === section)) ?? TASK_GROUPS[0];

  return (
    <div className="h-full w-full flex flex-col overflow-hidden">
      <div className="az-glass-bar shrink-0 h-11 px-6 border-b border-[var(--border-subtle)] flex items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0 overflow-x-auto">
          <button
            type="button"
            onClick={() => setSection(fromQueue ? "queue" : "hub")}
            className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)] text-[13px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer shrink-0"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            <span>{fromQueue ? "返回队列" : "全部任务"}</span>
          </button>

          <span className="text-[var(--border-strong)] select-none">/</span>

          <div className="flex items-center gap-1.5">
            {currentGroup.items.map((item) => {
              const active = section === item.id;
              const isRunning = runningSection === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSection(item.id)}
                  className="h-8.5 px-3.5 rounded-xl text-[13.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer shrink-0"
                  style={{
                    backgroundColor: active ? "var(--bg-active)" : "transparent",
                    color: active ? "var(--accent)" : "var(--text-secondary)",
                    fontWeight: active ? 600 : 500,
                  }}
                >
                  {isRunning && (
                    <span
                      className="w-2 h-2 rounded-full"
                      style={{ backgroundColor: "var(--success)" }}
                    />
                  )}
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
          {section !== "queue" && section !== "editor" && section !== "eggs" && section !== "survey" && section !== "combat" && (
            <label className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[var(--text-primary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={autoExitChildSession}
                onChange={(e) => setAutoExitChildSession(e.target.checked)}
                className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
              />
              <span>子会话完成后自动退出</span>
            </label>
          )}

          {runningTile && runningTile.id !== section && (
            <button
              type="button"
              onClick={() => setSection(runningTile.id)}
              className="h-7 px-2.5 rounded-full text-[12px] font-semibold inline-flex items-center gap-1.5 cursor-pointer shrink-0"
              style={{
                backgroundColor: "var(--success-soft)",
                color: "var(--success)",
              }}
            >
              <span
                className="w-1.5 h-1.5 rounded-full animate-pulse"
                style={{ backgroundColor: "var(--success)" }}
              />
              <span>正在运行：{runningTile.label}</span>
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 min-h-0 flex overflow-hidden px-6 py-4">
        {(section === "queue" || fromQueue) && (
          <div className={section === "queue" ? "contents" : "hidden"}>
            <TaskQueuePanel visible={section === "queue"} onNavigateModule={(target) => {
              setFromQueue(true);
              setSection(target);
            }} />
          </div>
        )}
        {section === "queue" ? null : section === "eggs" ? <EggPanel /> : section === "survey" ? <SurveyPanel /> : section === "combat" ? (
          <AutoCombatPanel />
        ) : section === "dispatch" ? (
          <DispatchPanel status={dispatchPanel.status} onStatus={dispatchPanel.onStatus} />
        ) : section === "silver" ? (
          <SilverFarmPanel {...silverPanel} />
        ) : (
          <AutomationView tab={section} />
        )}
      </div>
    </div>
  );
}
