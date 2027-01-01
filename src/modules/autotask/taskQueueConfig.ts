/** Modular Task Queue configuration, per-item independent params, & 04:00+ scheduler persistence. */

import { loadSavedBossQueueConfig } from "@/utils/bossQueue";
import { loadAutoCombatConfig } from "./autoCombatConfig";

export type QueueModuleId = "boss" | "route" | "chest" | "shiny" | "dispatch" | "silver";

export type NotifyChannel = "serverchan" | "feishu" | "wecom";

export type PostQueueAction = "none" | "exit_game" | "shutdown";


export type ChestQueueRegion = "all" | "xysg" | "fls";

export interface QueueItemParams {
  /** 自动跑图：独立指定地图/分段路线 ID（支持逗号分隔多段或自定义路线 ID） */
  routeId?: string;
  routeLabel?: string;
  rounds?: number;
  /** 每日随机宝箱：指定全图 / 新芽山谷 / 弗利斯城邦 */
  chestRegion?: ChestQueueRegion;
  /** 自动刷闪：独立指定路线、模式与轮数 */
  shinyRouteId?: string;
  shinyMode?: "clear" | "fast";
  shinyInfinite?: boolean;
  /** 刷奇波技能：独立指定每只施放次数 */
  silverCasts?: number;
}

export interface TaskQueueItem {
  uid: string;
  moduleId: QueueModuleId;
  enabled: boolean;
  params?: QueueItemParams;
}

export interface TaskQueueConfig {
  items: TaskQueueItem[];
  scheduleEnabled: boolean;
  /** HH:MM local time, e.g. "04:05" (after 04:00 daily reset) */
  scheduleTime: string;
  /** true = repeat every day; false = trigger once and turn off */
  scheduleDaily: boolean;
  /** YYYY-MM-DD local date when the scheduler last fired */
  scheduleLastTriggeredDate: string;
  notifyEnabled: boolean;
  notifyChannel: NotifyChannel;
  notifyTarget: string;
  /** 刷到闪光奇波时推送通知（默认开启） */
  notifyOnShiny?: boolean;
  /** 任务完成时推送通知（默认开启） */
  notifyOnComplete?: boolean;
  postAction: PostQueueAction;
  /** 若在后台子会话中运行，队列完成后自动退出子会话 */
  autoExitChildSession: boolean;
}

export interface QueueModuleMeta {
  id: QueueModuleId;
  label: string;
  description: string;
  navTarget: "boss" | "route" | "chest" | "shiny" | "dispatch" | "silver";
}

export const ROUTE_QUEUE_PRESETS: ReadonlyArray<{ id: string; label: string }> = [
  { id: "hzr_xysg_part1,hzr_xysg_part2,hzr_xysg_part3,hzr_xysg_part4", label: "新芽山谷 · 全图（4段·全蛋覆盖）" },
  { id: "hzr_xysg_part1", label: "新芽山谷 · 路线1" },
  { id: "hzr_xysg_part2", label: "新芽山谷 · 路线2" },
  { id: "hzr_xysg_part3", label: "新芽山谷 · 路线3" },
  { id: "hzr_xysg_part4", label: "新芽山谷 · 路线4（蛋点补漏）" },
  { id: "hzr_fls_part1,hzr_fls_part2,hzr_fls_part3,hzr_fls_part4", label: "弗利斯城邦 · 全图（4段·全蛋覆盖）" },
  { id: "hzr_fls_part1", label: "弗利斯城邦 · 路线1" },
  { id: "hzr_fls_part2", label: "弗利斯城邦 · 路线2" },
  { id: "hzr_fls_part3", label: "弗利斯城邦 · 路线3" },
  { id: "hzr_fls_part4", label: "弗利斯城邦 · 路线4（蛋点补漏）" },
];


export const CHEST_REGION_LABELS: Record<ChestQueueRegion, string> = {
  all: "全图（新芽 + 弗利斯）",
  xysg: "新芽山谷",
  fls: "弗利斯城邦",
};

export const QUEUE_MODULES: QueueModuleMeta[] = [
  {
    id: "route",
    label: "自动跑图",
    description: "独立选择地图路线与轮数",
    navTarget: "route",
  },
  {
    id: "chest",
    label: "每日随机宝箱",
    description: "自动开启每日随机宝箱",
    navTarget: "chest",
  },
  {
    id: "boss",
    label: "刷地图 Boss",
    description: "按已选首领队列打满次数",
    navTarget: "boss",
  },
  {
    id: "shiny",
    label: "自动刷闪",
    description: "独立选择刷闪路线、模式与轮数",
    navTarget: "shiny",
  },
  {
    id: "dispatch",
    label: "家园派驻",
    description: "需先打开家园中枢，一键最优分配 16 只家园奇波",
    navTarget: "dispatch",
  },
  {
    id: "silver",
    label: "刷奇波技能",
    description: "需先打开日度幻影III并选好三名角色后再启动",
    navTarget: "silver",
  },
];

export const QUEUE_MODULE_MAP: Record<QueueModuleId, QueueModuleMeta> = Object.fromEntries(
  QUEUE_MODULES.map((m) => [m.id, m]),
) as Record<QueueModuleId, QueueModuleMeta>;

export const TASK_QUEUE_STORAGE_KEY = "aptools_task_queue_config_v1";

const DEFAULT_CONFIG: TaskQueueConfig = {
  items: [],
  scheduleEnabled: false,
  scheduleTime: "04:05",
  scheduleDaily: true,
  scheduleLastTriggeredDate: "",
  notifyEnabled: false,
  notifyChannel: "serverchan",
  notifyTarget: "",
  notifyOnShiny: true,
  notifyOnComplete: true,
  postAction: "none",
  autoExitChildSession: false,
};

export function normalizeScheduleTime(raw: string): string {
  const m = /^(\d{1,2}):(\d{1,2})$/.exec(String(raw || "").trim());
  if (!m) return "04:05";
  const hh = Math.max(0, Math.min(23, Number(m[1])));
  const mm = Math.max(0, Math.min(59, Number(m[2])));
  return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

export function formatLocalDateKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/**
 * Determine whether the scheduler should fire right now, and compute the next scheduled run Date.
 * Uses a 15-minute catch-up window after scheduleTime so enabling "04:05" at 11:00 schedules tomorrow 04:05
 * rather than firing immediately in the middle of the day.
 */
export function evaluateSchedule(
  timeHHMM: string,
  now: Date,
  lastTriggeredDate: string,
): { shouldTriggerNow: boolean; nextRunAt: Date; todayKey: string } {
  const norm = normalizeScheduleTime(timeHHMM);
  const [hh, mm] = norm.split(":").map(Number);
  const todayKey = formatLocalDateKey(now);

  const todayTarget = new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate(),
    hh,
    mm,
    0,
    0,
  );
  const diffMs = now.getTime() - todayTarget.getTime();
  const catchUpWindowMs = 15 * 60 * 1000;
  const alreadyFiredToday = lastTriggeredDate === todayKey;

  if (!alreadyFiredToday && diffMs >= 0 && diffMs < catchUpWindowMs) {
    return { shouldTriggerNow: true, nextRunAt: todayTarget, todayKey };
  }

  if (diffMs < 0 && !alreadyFiredToday) {
    return { shouldTriggerNow: false, nextRunAt: todayTarget, todayKey };
  }

  const tomorrow = new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate() + 1,
    hh,
    mm,
    0,
    0,
  );
  return { shouldTriggerNow: false, nextRunAt: tomorrow, todayKey };
}

export function formatCountdown(target: Date, now: Date): string {
  const ms = Math.max(0, target.getTime() - now.getTime());
  const totalMin = Math.ceil(ms / 60_000);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  if (h > 0) return `${h} 小时 ${m} 分钟`;
  return `${Math.max(1, m)} 分钟`;
}

function upgradeLegacyFullRouteParams(params?: QueueItemParams): QueueItemParams | undefined {
  if (!params || !params.routeId) return params;
  if (params.routeId === "hzr_xysg_part1,hzr_xysg_part2,hzr_xysg_part3") {
    return {
      ...params,
      routeId: ROUTE_QUEUE_PRESETS[0].id,
      routeLabel: ROUTE_QUEUE_PRESETS[0].label,
    };
  }
  if (params.routeId === "hzr_fls_part1,hzr_fls_part2,hzr_fls_part3") {
    return {
      ...params,
      routeId: ROUTE_QUEUE_PRESETS[5].id,
      routeLabel: ROUTE_QUEUE_PRESETS[5].label,
    };
  }
  return params;
}

// Only the original, unedited pair carried these fixed IDs. User-added routes have unique IDs.
function isLegacyDefaultQueue(items: TaskQueueItem[]): boolean {
  return items.length === 2 && items.every((item, index) => {
    const preset = ROUTE_QUEUE_PRESETS[index === 0 ? 0 : 5];
    return item.uid === (index === 0 ? "init-route-xysg" : "init-route-fls")
      && item.moduleId === "route" && item.enabled
      && item.params?.routeId === preset.id && item.params.routeLabel === preset.label
      && item.params.rounds === 1 && Object.keys(item.params).length === 3;
  });
}

export function loadTaskQueueConfig(): TaskQueueConfig {
  try {
    const raw = localStorage.getItem(TASK_QUEUE_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<TaskQueueConfig>;
      const items = Array.isArray(parsed.items)
        ? parsed.items
            .filter(
              (x): x is TaskQueueItem =>
                Boolean(x) &&
                typeof x.uid === "string" &&
                typeof x.moduleId === "string" &&
                x.moduleId in QUEUE_MODULE_MAP,
            )
            .map((x) => ({
              uid: x.uid,
              moduleId: x.moduleId,
              enabled: x.enabled !== false,
              params:
                x.params && typeof x.params === "object"
                  ? x.moduleId === "route"
                    ? upgradeLegacyFullRouteParams({ ...x.params })
                    : { ...x.params }
                  : undefined,
            }))
        : [];
      const channel =
        parsed.notifyChannel === "feishu" || parsed.notifyChannel === "wecom"
          ? parsed.notifyChannel
          : "serverchan";
      const postAction =
        parsed.postAction === "exit_game" || parsed.postAction === "shutdown"
          ? parsed.postAction
          : "none";
      return {
        items: isLegacyDefaultQueue(items) ? [] : items,
        scheduleEnabled: Boolean(parsed.scheduleEnabled),
        scheduleTime: normalizeScheduleTime(String(parsed.scheduleTime ?? "04:05")),
        scheduleDaily: parsed.scheduleDaily !== false,
        scheduleLastTriggeredDate: String(parsed.scheduleLastTriggeredDate ?? ""),
        notifyEnabled: Boolean(parsed.notifyEnabled),
        notifyChannel: channel,
        notifyTarget: String(parsed.notifyTarget ?? ""),
        notifyOnShiny: parsed.notifyOnShiny !== false,
        notifyOnComplete: parsed.notifyOnComplete !== false,
        postAction,
        autoExitChildSession: Boolean(parsed.autoExitChildSession),
      };
    }
  } catch {
    // ignore corrupted storage
  }
  return {
    ...DEFAULT_CONFIG,
    items: [],
  };
}

export function saveTaskQueueConfig(next: TaskQueueConfig): TaskQueueConfig {
  try {
    localStorage.setItem(TASK_QUEUE_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore quota errors
  }
  return next;
}

export function defaultParamsForModule(
  moduleId: QueueModuleId,
  existingItems: ReadonlyArray<TaskQueueItem> = [],
): QueueItemParams | undefined {
  if (moduleId === "route") {
    const usedRoutes = new Set(
      existingItems
        .filter((i) => i.moduleId === "route")
        .map((i) => i.params?.routeId)
        .filter(Boolean),
    );
    const xysgFull = ROUTE_QUEUE_PRESETS[0];
    const flsFull = ROUTE_QUEUE_PRESETS[5];
    const picked = !usedRoutes.has(xysgFull.id)
      ? xysgFull
      : !usedRoutes.has(flsFull.id)
        ? flsFull
        : ROUTE_QUEUE_PRESETS.find((p) => !usedRoutes.has(p.id)) ?? xysgFull;
    return { routeId: picked.id, routeLabel: picked.label, rounds: 1 };
  }
  if (moduleId === "chest") {
    return { chestRegion: "all" };
  }
  if (moduleId === "shiny") {
    return {
      shinyRouteId: "xysg_butterfly_10m_shiny",
      shinyMode: "clear",
      shinyInfinite: false,
      rounds: 20,
    };
  }
  if (moduleId === "silver") {
    return { silverCasts: 25 };
  }
  return undefined;
}

export function createQueueItem(
  moduleId: QueueModuleId,
  existingItems: ReadonlyArray<TaskQueueItem> = [],
): TaskQueueItem {
  return {
    uid: `${moduleId}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    moduleId,
    enabled: true,
    params: defaultParamsForModule(moduleId, existingItems),
  };
}

export function formatRouteIdLabel(routeId: string, customLabel?: string): string {
  if (customLabel) return customLabel;
  const preset = ROUTE_QUEUE_PRESETS.find((p) => p.id === routeId);
  if (preset) return preset.label;
  const parts = routeId.split(",").map((s) => s.trim()).filter(Boolean);
  if (parts.length > 0 && parts.every((p) => p.startsWith("hzr_xysg_part"))) {
    return parts.length === 4
      ? "新芽山谷 · 全图（4段·全蛋覆盖）"
      : `新芽山谷 · ${parts.map((p) => p.replace(/^hzr_xysg_part/, "路线")).join("+")}`;
  }
  if (parts.length > 0 && parts.every((p) => p.startsWith("hzr_fls_part"))) {
    return parts.length === 4
      ? "弗利斯城邦 · 全图（4段·全蛋覆盖）"
      : `弗利斯城邦 · ${parts.map((p) => p.replace(/^hzr_fls_part/, "路线")).join("+")}`;
  }
  return routeId || "未指定路线";
}

/** Summarize an individual queue item's effective configuration. */
export function describeQueueItemSummary(item: TaskQueueItem): string {
  const p = item.params;
  try {
    if (item.moduleId === "route") {
      if (p?.routeId) {
        const rounds = Math.max(1, Number(p.rounds || 1));
        return `${formatRouteIdLabel(p.routeId, p.routeLabel)} · ${rounds} 轮`;
      }
    }
    if (item.moduleId === "chest") {
      const reg = p?.chestRegion ?? "all";
      return CHEST_REGION_LABELS[reg];
    }
    if (item.moduleId === "shiny") {
      if (p?.shinyRouteId || p?.shinyMode !== undefined) {
        const rid = p.shinyRouteId || "xysg_butterfly_10m_shiny";
        const mode = p.shinyMode === "fast" ? "极速扫闪" : "清怪刷闪";
        const inf = Boolean(p.shinyInfinite);
        const rounds = Math.max(1, Number(p.rounds || 20));
        const label =
          rid === "xysg_bat_5m_shiny"
            ? "5分钟蝙蝠"
            : rid === "xysg_butterfly_10m_shiny"
              ? "10分钟蝴蝶"
              : rid === "xysg_butterfly_bat_15m_shiny"
                ? "蝴蝶蝙蝠15分钟"
                : rid;
        return `${label} · ${mode} · ${inf ? "一直" : `${rounds} 轮`}`;
      }
    }
    if (item.moduleId === "silver") {
      const casts = Math.max(1, Number(p?.silverCasts || 25));
      return `塑流圆影 III · 每只 ${casts} 次`;
    }
  } catch {
    // fallback below
  }
  return describeModuleSummary(item.moduleId);
}

/** Summarize global saved settings of a module (fallback for legacy items without params). */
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
        if (!rid) return "使用当前已选跑图路线";
        return `${formatRouteIdLabel(rid)} · ${rounds} 轮`;
      }
      const rid = String(sel.shinyRouteId || "xysg_butterfly_10m_shiny");
      const mode = sel.shinyMode === "fast" ? "极速扫闪" : "清怪刷闪";
      const inf = sel.shinyInfinite !== false;
      const rounds = Number(sel.shinyRounds || 20);
      const label =
        rid === "xysg_bat_5m_shiny"
          ? "5分钟蝙蝠"
          : rid === "xysg_butterfly_10m_shiny"
            ? "10分钟蝴蝶"
            : rid === "xysg_butterfly_bat_15m_shiny"
              ? "蝴蝶蝙蝠15分钟"
              : rid;
      return `${label} · ${mode} · ${inf ? "一直" : `${rounds} 轮`}`;
    }
    if (moduleId === "chest") {
      return CHEST_REGION_LABELS.all;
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
