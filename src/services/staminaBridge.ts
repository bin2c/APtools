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
const VERSION_SCHEDULE_KEY = "aptools.version_schedule.v4";
const TASKS_KEY = "aptools.schedule_tasks.v2";

export const DEFAULT_VERSION_SCHEDULE: VersionScheduleData = {
  currentVersionName: "1.0 公测版本",
  currentVersionStartIso: "2026-11-26T10:00",
  currentVersionEndIso: "2027-01-05T03:59",
  nextVersionName: "1.1 版本",
  nextVersionStartIso: "2027-01-05T10:00",
  events: [
    {
      id: "ev-kibo-recon",
      name: "奇波侦察队（每日星结领曦光之蛋/源脉果）",
      tag: "限时活动",
      startIso: "2026-12-03T04:00",
      endIso: "2026-12-17T03:59",
      sourceLabel: "官方活动公告",
    },
    {
      id: "ev-banner-xiaoyu",
      name: "弦定观测「桃笺为契」· 涂山小玉 UP",
      tag: "卡池",
      startIso: "2026-11-26T10:00",
      endIso: "2026-12-17T03:59",
      sourceLabel: "官方公测公告",
    },
    {
      id: "ev-sigil-feiying",
      name: "羁点观测「绯影入怀」· 花之舞 UP",
      tag: "卡池",
      startIso: "2026-11-26T10:00",
      endIso: "2026-12-17T03:59",
      sourceLabel: "官方公测公告",
    },
    {
      id: "ev-yuanjie",
      name: "花会缘结之约（1.0 版本主题活动）",
      tag: "版本活动",
      startIso: "2026-11-26T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "官方主题活动公告",
    },
    {
      id: "ev-battlepass",
      name: "星之旅录·启程（1.0 版本通行证）",
      tag: "版本活动",
      startIso: "2026-11-26T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "公测版本汇总",
    },
    {
      id: "ev-web-kibo",
      name: "网页活动「集结，勇闯奇波巢穴」",
      tag: "限时活动",
      startIso: "2026-11-20T10:00",
      endIso: "2026-12-31T12:00",
      sourceLabel: "蛮啾官网专题",
    },
    {
      id: "ev-web-coconut",
      name: "官网通行证福利 · 菜鸡装扮「椰香海岸」",
      tag: "限时活动",
      startIso: "2026-11-26T10:00",
      endIso: "2026-12-31T23:59",
      sourceLabel: "游民/官网福利公告",
    },
    {
      id: "ev-xinglin-signin",
      name: "星临旅记（7 日签到领璀璨忆痕×10）",
      tag: "版本活动",
      startIso: "2026-11-26T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "公测签到公告",
    },
    {
      id: "ev-star-sea-gift",
      name: "来自星海的礼赠（领诺诺与纯粹忆痕×10）",
      tag: "版本活动",
      startIso: "2026-11-26T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "公测福利公告",
    },
    {
      id: "ev-peipei-growth",
      name: "小小侠客养成记（完成送五星佩佩与灵子）",
      tag: "版本活动",
      startIso: "2026-11-26T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "公测养成活动",
    },
    {
      id: "ev-skin-iou",
      name: "奇波装扮「星云伊欧·宵火巡游」上架",
      tag: "限时活动",
      startIso: "2026-12-17T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "TapTap 12月官方公告",
    },
    {
      id: "ev-zuling",
      name: "祖灵战歌（下半限时接替活动）",
      tag: "版本活动",
      startIso: "2026-12-17T04:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "巴哈/官方日程预告",
    },
    {
      id: "ev-banner-part2",
      name: "1.0 下半场限时观测（待官方公布详情）",
      tag: "卡池",
      startIso: "2026-12-17T10:00",
      endIso: "2027-01-05T03:59",
      sourceLabel: "版本排期推算",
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
    return data;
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
