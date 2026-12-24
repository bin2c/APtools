/** Modular Task Queue configuration & persistence for AutoTaskView. */

import { loadSavedBossQueueConfig } from "@/utils/bossQueue";
import { loadAutoCombatConfig } from "./autoCombatConfig";

export type QueueModuleId = "boss" | "route" | "shiny" | "dispatch" | "silver";

export type NotifyChannel = "serverchan" | "feishu" | "wecom";

export type PostQueueAction = "none" | "exit_game" | "shutdown";

export interface TaskQueueItem {
  uid: string;
  moduleId: QueueModuleId;
  enabled: boolean;
}

export interface TaskQueueConfig {
  items: TaskQueueItem[];
  notifyEnabled: boolean;
  notifyChannel: NotifyChannel;
  notifyTarget: string;
  postAction: PostQueueAction;
}

export interface QueueModuleMeta {
  id: QueueModuleId;
  label: string;
  description: string;
  navTarget: "boss" | "route" | "shiny" | "dispatch" | "silver";
}

export const QUEUE_MODULES: QueueModuleMeta[] = [
  {
    id: "boss",
    label: "刷地图 Boss",
    description: "按已选 Boss 队列依次打满目标次数",
    navTarget: "boss",
  },
  {
    id: "route",
    label: "自动跑图",
    description: "按已选跑图路线与循环轮数巡游探索",
    navTarget: "route",
  },
  {
    id: "shiny",
    label: "自动刷闪",
    description: "按已选刷闪路线（如蝴蝶灭族路线）循环刷闪",
    navTarget: "shiny",
  },
  {
    id: "dispatch",
    label: "家园奇波派驻",
    description: "按家园配置自动完成奇波派驻",
    navTarget: "dispatch",
  },
  {
    id: "silver",
    label: "刷奇波技能次数",
    description: "日渡尘影三人队伍自动刷技能次数",
    navTarget: "silver",
  },
];

export const QUEUE_MODULE_MAP: Record<QueueModuleId, QueueModuleMeta> = Object.fromEntries(
  QUEUE_MODULES.map((m) => [m.id, m]),
) as Record<QueueModuleId, QueueModuleMeta>;

export const TASK_QUEUE_STORAGE_KEY = "aptools_task_queue_config_v1";

const DEFAULT_CONFIG: TaskQueueConfig = {
  items: [
    { uid: "init-boss", moduleId: "boss", enabled: true },
    { uid: "init-shiny", moduleId: "shiny", enabled: true },
  ],
  notifyEnabled: false,
  notifyChannel: "serverchan",
  notifyTarget: "",
  postAction: "none",
};

export function loadTaskQueueConfig(): TaskQueueConfig {
  try {
    const raw = localStorage.getItem(TASK_QUEUE_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<TaskQueueConfig>;
      const items = Array.isArray(parsed.items)
        ? parsed.items.filter(
            (x): x is TaskQueueItem =>
              Boolean(x) &&
              typeof x.uid === "string" &&
              typeof x.moduleId === "string" &&
              x.moduleId in QUEUE_MODULE_MAP,
          )
        : DEFAULT_CONFIG.items;
      const channel =
        parsed.notifyChannel === "feishu" || parsed.notifyChannel === "wecom"
          ? parsed.notifyChannel
          : "serverchan";
      const postAction =
        parsed.postAction === "exit_game" || parsed.postAction === "shutdown"
          ? parsed.postAction
          : "none";
      return {
        items,
        notifyEnabled: Boolean(parsed.notifyEnabled),
        notifyChannel: channel,
        notifyTarget: String(parsed.notifyTarget ?? ""),
        postAction,
      };
    }
  } catch {
    // ignore corrupted storage
  }
  return { ...DEFAULT_CONFIG, items: DEFAULT_CONFIG.items.map((x) => ({ ...x })) };
}

export function saveTaskQueueConfig(next: TaskQueueConfig): TaskQueueConfig {
  try {
    localStorage.setItem(TASK_QUEUE_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore quota errors
  }
  return next;
}

export function createQueueItem(moduleId: QueueModuleId): TaskQueueItem {
  return {
    uid: `${moduleId}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    moduleId,
    enabled: true,
  };
}

/** Summarize the saved settings of a module for display inside the Task Queue card. */
export function describeModuleSummary(moduleId: QueueModuleId): string {
  try {
    if (moduleId === "boss") {
      const cfg = loadSavedBossQueueConfig();
      const active = cfg.queue.filter((q) => q.enabled);
      const total = active.reduce((s, q) => s + q.rounds, 0);
      if (active.length === 0) return "尚未勾选 Boss（点击去设置）";
      return `已选 ${active.length} 个首领 · 共 ${total} 次`;
    }
    if (moduleId === "route" || moduleId === "shiny") {
      const raw = localStorage.getItem("aptools_automation_selection_v1");
      const sel = raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
      if (moduleId === "route") {
        const rid = String(sel.routeId || "");
        const rounds = Number(sel.maxRounds || 1);
        return rid ? `路线 ${rid} · ${rounds} 轮` : "使用当前已选跑图路线";
      }
      const rid = String(sel.shinyRouteId || "xysg_butterfly_shiny");
      const mode = sel.shinyMode === "fast" ? "极速扫闪" : "清怪刷闪";
      const inf = sel.shinyInfinite !== false;
      const rounds = Number(sel.shinyRounds || 20);
      return `${rid === "xysg_butterfly_shiny" ? "蝴蝶灭族路线" : rid} · ${mode} · ${inf ? "一直" : `${rounds} 轮`}`;
    }
    if (moduleId === "dispatch") {
      return "按当前家园奇波派驻方案执行";
    }
    if (moduleId === "silver") {
      const combat = loadAutoCombatConfig();
      return combat.enabled ? "自动战斗已开启 · 日渡尘影" : "自动战斗总开关已关闭";
    }
  } catch {
    // fallback
  }
  return QUEUE_MODULE_MAP[moduleId].description;
}
