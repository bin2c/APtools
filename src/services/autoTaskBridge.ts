import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { isTauriRuntime } from "@/services/nativeBridge";
import type { BossDailyCountsPayload } from "@/utils/bossDailyCounts";

export interface AutoTaskCheckpoint {
  taskId: string;
  taskName: string;
  stepIndex: number;
  totalSteps: number;
  state: string;
  detail: string;
  updatedAt: string;
}

export interface KiboResume {
  batch: number;
  target: number;
  pendingSwap: boolean;
  pendingCast: number | null;
  fromLog: boolean;
  slots: Array<{ name: string; rating: string; nameMask: string; casts: number }>;
}

export interface HomesteadPlanItem {
  index: number;
  job: string;
  role: string;
  label: string;
  missing: boolean;
  name: string;
  level: number;
  score: number;
  skillName: string;
  skillValue: number;
  skillText: string;
  rate: number;
  size: string;
}

export interface HomesteadDispatchPlan {
  generatedAt: string;
  fast: boolean;
  applied: boolean;
  totalSlots: number;
  selectedCount: number;
  diagFile: string;
  items: HomesteadPlanItem[];
}

export interface AutoTaskStatus {
  running: boolean;
  fsmState:
    | "IDLE"
    | "PREFLIGHT"
    | "RUNNING"
    | "L1_RETRY"
    | "L2_RECOVER"
    | "SUSPENDED_CHECKPOINT"
    | "DONE"
    | "ERROR";
  activeTaskId: string | null;
  activeTaskName: string | null;
  stepIndex: number;
  totalSteps: number;
  retryCount: number;
  recoveryCount: number;
  backgroundMode: boolean;
  message: string;
  lastScreenshotPath: string | null;
  logs: string[];
}

export const DEFAULT_AUTO_TASK_STATUS: AutoTaskStatus = {
  running: false,
  fsmState: "IDLE",
  activeTaskId: null,
  activeTaskName: null,
  stepIndex: 0,
  totalSteps: 0,
  retryCount: 0,
  recoveryCount: 0,
  backgroundMode: true,
  message: "就绪",
  lastScreenshotPath: null,
  logs: [],
};

export const autoTaskBridge = {
  async getStatus(): Promise<AutoTaskStatus> {
    if (isTauriRuntime()) {
      return invoke<AutoTaskStatus>("get_auto_task_status");
    }
    return DEFAULT_AUTO_TASK_STATUS;
  },

  async startTask(
    taskId: string,
    startStep = 0,
    dryRun = false,
  ): Promise<AutoTaskStatus> {
    if (isTauriRuntime()) {
      if (typeof sessionStorage !== "undefined" && sessionStorage.getItem("aptools.cloud.enabled") === "1") {
        throw new Error("此任务尚未适配云游戏，已阻止本地输入。请先在云游戏页恢复本地任务。");
      }
      return invoke<AutoTaskStatus>("start_auto_task", { taskId, startStep, dryRun });
    }
    return {
      ...DEFAULT_AUTO_TASK_STATUS,
      fsmState: "ERROR",
      message: "请在 Tauri 桌面端启动真实后台自动化引擎",
    };
  },

  async emergencyStop(): Promise<AutoTaskStatus> {
    if (isTauriRuntime()) {
      return invoke<AutoTaskStatus>("emergency_stop_auto_task");
    }
    return DEFAULT_AUTO_TASK_STATUS;
  },

  async getKiboResume(): Promise<KiboResume | null> {
    return isTauriRuntime() ? invoke<KiboResume | null>("get_kibo_resume") : null;
  },

  async listCheckpoints(): Promise<AutoTaskCheckpoint[]> {
    if (isTauriRuntime()) {
      return invoke<AutoTaskCheckpoint[]>("list_auto_task_checkpoints");
    }
    return [];
  },

  async clearCheckpoint(taskId: string): Promise<AutoTaskCheckpoint[]> {
    if (isTauriRuntime()) {
      return invoke<AutoTaskCheckpoint[]>("clear_auto_task_checkpoint", { taskId });
    }
    return [];
  },

  async getHomesteadPlan(): Promise<HomesteadDispatchPlan | null> {
    if (isTauriRuntime()) {
      return invoke<HomesteadDispatchPlan | null>("get_homestead_dispatch_plan");
    }
    return null;
  },

  async clearHomesteadPlan(): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("clear_homestead_dispatch_plan");
    }
  },

  async subscribeHomesteadPlanUpdated(handler: () => void): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen("homestead-plan-updated", () => handler());
    }
    return () => {};
  },

  async getBossDailyCounts(): Promise<BossDailyCountsPayload | null> {
    if (isTauriRuntime()) {
      return invoke<BossDailyCountsPayload | null>("get_boss_daily_counts");
    }
    return null;
  },

  async resetBossDailyCounts(): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("reset_boss_daily_counts");
    }
  },

  async subscribeBossDailyCountsUpdated(handler: () => void): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen("boss-daily-counts-updated", () => handler());
    }
    return () => {};
  },

  async subscribeUpdates(handler: (status: AutoTaskStatus) => void): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<AutoTaskStatus>("auto-task-update", (e) => handler(e.payload));
    }
    return () => {};
  },
};
