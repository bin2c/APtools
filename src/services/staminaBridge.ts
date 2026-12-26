import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import {
  isTauriRuntime,
  readBrowserUidItem,
  writeBrowserUidItem,
} from "@/services/nativeBridge";
import type {
  ResourceUpdateProgress,
  ResourceUpdateResult,
  ScheduleTask,
  StaminaProfile,
  StaminaSyncStatus,
  VersionScheduleData,
  WeeklyResourceSnapshot,
} from "@/types/stamina";
import { getGameWeekBjt } from "@/utils/gameTime";

const PROFILE_KEY = "aptools.stamina_profile.v3";
const WEEKLY_RES_KEY = "aptools.weekly_resources.v1";
const VERSION_SCHEDULE_KEY = "aptools.version_schedule.v5";
const TASKS_KEY = "aptools.schedule_tasks.v2";
const VERSION_SCHEDULE_EVENT = "aptools-events-updated";

export const DEFAULT_VERSION_SCHEDULE: VersionScheduleData = {
  currentVersionName: "1.0 公测版本",
  currentVersionStartIso: "2026-11-26T10:00",
  currentVersionEndIso: "2027-01-05T03:59",
  nextVersionName: "1.1 版本",
  nextVersionStartIso: "2027-01-05T10:00",
  events: [
    {
      id: "promilia-nest",
      name: "集结，勇闯奇波巢穴",
      tag: "限时活动",
      startIso: "2026-11-20T00:00",
      endIso: "2026-12-31T12:00",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-camp",
      name: "奇波营地大作战",
      tag: "限时活动",
      startIso: "2026-10-23T11:00",
      endIso: "2026-12-31T23:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-hanahui",
      name: "花会缘结之约",
      tag: "版本活动",
      startIso: "2026-11-26T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-renming",
      name: "刃鸣！狩猎盛典！",
      tag: "版本活动",
      startIso: "2026-12-17T00:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-zuling",
      name: "祖灵战歌",
      tag: "版本活动",
      startIso: "2026-12-17T00:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-lilihua",
      name: "栗栗花的大计划",
      tag: "版本活动",
      startIso: "2026-12-24T04:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-lunyue",
      name: "弦定 · 胧月绮影",
      tag: "卡池",
      startIso: "2026-12-17T00:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-yiren",
      name: "羁点 · 一刃入鞘",
      tag: "卡池",
      startIso: "2026-12-17T00:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-xinlu-gift",
      name: "新露的赠礼",
      tag: "限时活动",
      startIso: "2026-12-14T04:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-thank-mail",
      name: "感谢礼 · 限定十连",
      tag: "限时活动",
      startIso: "2026-11-27T20:30",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
    {
      id: "promilia-choice-mail",
      name: "问题修复补偿 · 常驻五星自选",
      tag: "限时活动",
      startIso: "2026-12-11T18:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "星原档案室 · 官方公告",
    },
  ],
};

export const DEFAULT_STAMINA_PROFILE: StaminaProfile = {
  currentValue: 150,
  maxValue: 300,
  regenSeconds: 360, // 10 点 / 小时 = 6 分钟 / 点
  anchorUtcMs: Date.now(),
  alertThreshold: 280,
  leadMinutes: 30,
  alertEnabled: true,
};

export const DEFAULT_STAMINA_SYNC_STATUS: StaminaSyncStatus = {
  running: false,
  state: "idle",
  message: "等待同步",
  captureMode: "",
  lastDetectedValue: null,
  maxValue: 300,
  lastRawText: null,
  calibratedAtMs: null,
};

export function createDefaultWeeklyResources(): WeeklyResourceSnapshot {
  return {
    weekKey: getGameWeekBjt(Date.now()),
    remnantRemaining: 3,
    remnantTotal: 3,
    blueKeystones: 0,
    goldKeystones: 0,
    commissionHotkey: "F1",
    updatedAtMs: 0,
    lastNote: "",
    accountLevel: null,
    accountExp: null,
    accountExpMax: null,
    homeLevel: null,
  };
}

export const staminaBridge = {
  async loadProfile(): Promise<StaminaProfile> {
    if (isTauriRuntime()) {
      return invoke<StaminaProfile>("load_stamina_profile");
    }
    try {
      const raw = readBrowserUidItem(PROFILE_KEY);
      return raw ? { ...DEFAULT_STAMINA_PROFILE, ...JSON.parse(raw) } : DEFAULT_STAMINA_PROFILE;
    } catch {
      return DEFAULT_STAMINA_PROFILE;
    }
  },

  async saveProfile(profile: StaminaProfile): Promise<StaminaProfile> {
    if (isTauriRuntime()) {
      return invoke<StaminaProfile>("save_stamina_profile", { profile });
    }
    writeBrowserUidItem(PROFILE_KEY, JSON.stringify(profile));
    return profile;
  },

  async loadWeeklyResources(): Promise<WeeklyResourceSnapshot> {
    if (isTauriRuntime()) {
      return invoke<WeeklyResourceSnapshot>("load_weekly_resources");
    }
    const def = createDefaultWeeklyResources();
    try {
      const raw = readBrowserUidItem(WEEKLY_RES_KEY);
      if (!raw) return def;
      const parsed = JSON.parse(raw) as WeeklyResourceSnapshot;
      if (parsed.weekKey !== def.weekKey) {
        return { ...parsed, weekKey: def.weekKey, remnantRemaining: parsed.remnantTotal || 3 };
      }
      return { ...def, ...parsed };
    } catch {
      return def;
    }
  },

  async saveWeeklyResources(snapshot: WeeklyResourceSnapshot): Promise<WeeklyResourceSnapshot> {
    if (isTauriRuntime()) {
      return invoke<WeeklyResourceSnapshot>("save_weekly_resources", { snapshot });
    }
    writeBrowserUidItem(WEEKLY_RES_KEY, JSON.stringify(snapshot));
    return snapshot;
  },

  async runResourceAutoUpdate(hotkey: string): Promise<ResourceUpdateResult> {
    if (isTauriRuntime()) {
      return invoke<ResourceUpdateResult>("run_resource_auto_update", { hotkey });
    }
    const profile = await this.loadProfile();
    const weekly = await this.loadWeeklyResources();
    return {
      ok: false,
      message: "请在桌面端打开游戏窗口后点击更新数据",
      staminaProfile: profile,
      weeklyResources: weekly,
    };
  },

  async subscribeResourceUpdateProgress(
    onProgress: (p: ResourceUpdateProgress) => void,
  ): Promise<() => void> {
    if (!isTauriRuntime()) return () => {};
    return listen<ResourceUpdateProgress>("resource-update-progress", (ev) =>
      onProgress(ev.payload),
    );
  },

  async subscribeWeeklyResourcesUpdated(
    onUpdate: (snap: WeeklyResourceSnapshot) => void,
  ): Promise<() => void> {
    if (!isTauriRuntime()) return () => {};
    return listen<WeeklyResourceSnapshot>("weekly-resources-updated", (ev) =>
      onUpdate(ev.payload),
    );
  },

  async startAutoSync(): Promise<StaminaSyncStatus> {
    if (isTauriRuntime()) {
      return invoke<StaminaSyncStatus>("start_stamina_auto_sync");
    }
    return DEFAULT_STAMINA_SYNC_STATUS;
  },

  async stopAutoSync(): Promise<StaminaSyncStatus> {
    if (isTauriRuntime()) {
      return invoke<StaminaSyncStatus>("stop_stamina_auto_sync");
    }
    return DEFAULT_STAMINA_SYNC_STATUS;
  },

  async getSyncStatus(): Promise<StaminaSyncStatus> {
    if (isTauriRuntime()) {
      return invoke<StaminaSyncStatus>("get_stamina_sync_status");
    }
    return DEFAULT_STAMINA_SYNC_STATUS;
  },

  async triggerScanNow(): Promise<StaminaSyncStatus> {
    if (isTauriRuntime()) {
      return invoke<StaminaSyncStatus>("trigger_stamina_scan_now");
    }
    return DEFAULT_STAMINA_SYNC_STATUS;
  },

  async subscribeSyncStatus(onUpdate: (status: StaminaSyncStatus) => void): Promise<() => void> {
    if (!isTauriRuntime()) return () => {};
    return listen<StaminaSyncStatus>("stamina-sync-status", (ev) => onUpdate(ev.payload));
  },

  async subscribeProfileUpdated(onUpdate: (profile: StaminaProfile) => void): Promise<() => void> {
    if (!isTauriRuntime()) return () => {};
    return listen<StaminaProfile>("stamina-profile-updated", (ev) => onUpdate(ev.payload));
  },

  loadVersionSchedule(): VersionScheduleData {
    try {
      const raw = localStorage.getItem(VERSION_SCHEDULE_KEY);
      if (!raw) return DEFAULT_VERSION_SCHEDULE;
      const parsed = JSON.parse(raw) as Partial<VersionScheduleData>;
      return {
        ...DEFAULT_VERSION_SCHEDULE,
        ...parsed,
        events: Array.isArray(parsed.events) ? parsed.events : DEFAULT_VERSION_SCHEDULE.events,
      };
    } catch {
      return DEFAULT_VERSION_SCHEDULE;
    }
  },

  saveVersionSchedule(data: VersionScheduleData): VersionScheduleData {
    localStorage.setItem(VERSION_SCHEDULE_KEY, JSON.stringify(data));
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent<VersionScheduleData>(VERSION_SCHEDULE_EVENT, { detail: data }));
    }
    return data;
  },

  subscribeVersionScheduleUpdated(onUpdate: (data: VersionScheduleData) => void): () => void {
    if (typeof window === "undefined") return () => {};
    const handler = (ev: Event) => {
      const detail = (ev as CustomEvent<VersionScheduleData>).detail;
      if (detail && Array.isArray(detail.events)) {
        onUpdate(detail);
      }
    };
    window.addEventListener(VERSION_SCHEDULE_EVENT, handler);
    return () => window.removeEventListener(VERSION_SCHEDULE_EVENT, handler);
  },

  async fetchLiveVersionSchedule(): Promise<VersionScheduleData> {
    if (!isTauriRuntime()) {
      return this.loadVersionSchedule();
    }
    const raw = await invoke<Partial<VersionScheduleData>>("refresh_game_events");
    if (!raw || !Array.isArray(raw.events) || raw.events.length === 0) {
      return this.loadVersionSchedule();
    }
    const merged: VersionScheduleData = {
      ...DEFAULT_VERSION_SCHEDULE,
      ...raw,
      events: raw.events,
    };
    return this.saveVersionSchedule(merged);
  },

  async listTasks(): Promise<ScheduleTask[]> {
    if (isTauriRuntime()) {
      return invoke<ScheduleTask[]>("list_schedule_tasks");
    }
    try {
      const raw = readBrowserUidItem(TASKS_KEY);
      return raw ? (JSON.parse(raw) as ScheduleTask[]) : [];
    } catch {
      return [];
    }
  },
};
