import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { openPath, openUrl } from "@tauri-apps/plugin-opener";
import type {
  AccountProfileSummary,
  AlarmRule,
  AppSettings,
  GameLauncherOption,
  GameWindowInfo,
  StarCalendarDayEntry,
  StarMonitorState,
  UpdateCheckResult,
  UpdateDownloadProgress,
  UpdateDownloadResult,
  WindowStatusSnapshot,
} from "@/types/app";

export const DEFAULT_SETTINGS: AppSettings = {
  theme: "light",
  alwaysOnTop: false,
  windowOpacity: 1.0,
  clickThrough: false,
  lowPowerMode: false,
  closeToTray: true,
  rememberCloseChoice: false,
  autoCheckUpdate: true,
  autoUpdate: true,
  updateChannel: "stable",
  updateMirror: "auto",
  giteeMirrorUrl: "",
  captureBackend: "wgc",
  starMonitorThreshold: 0.83,
  starMonitorCooldownSec: 15,
  alarmVolume: 80,
  quietHoursEnabled: false,
  quietHoursStart: "00:00",
  quietHoursEnd: "07:00",
  hotkeyOverlay: "F10",
  hotkeyFollow: "F9",
  hotkeyEmergencyStop: "F12",
  customLauncherPath: "",
  activeUid: "default",
};

const DEFAULT_ALARMS: AlarmRule[] = [
  {
    id: "stamina-near-full",
    name: "体力将满预警",
    category: "stamina",
    enabled: true,
    triggerValue: "满体前 30 分钟",
    soundFile: "builtin:chime",
    repeatCount: 2,
    volume: 80,
  },
  {
    id: "star-shiny-alert",
    name: "星彩奇波强警报",
    category: "star_monitor",
    enabled: true,
    triggerValue: "识别置信度 ≥ 0.90",
    soundFile: "builtin:rare-alert",
    repeatCount: 3,
    volume: 95,
  },
  {
    id: "daily-reset-0400",
    name: "每日 04:00 刷新提醒",
    category: "schedule",
    enabled: false,
    triggerValue: "04:00 (UTC+8)",
    soundFile: "builtin:soft-bell",
    repeatCount: 1,
    volume: 65,
  },
];

const MOCK_WINDOWS: GameWindowInfo[] = [
  {
    hwnd: 1048576,
    title: "蓝色星原：旅谣 (预览模拟窗口)",
    processName: "AzurPromilia.exe",
    pid: 18420,
    width: 1920,
    height: 1080,
    isMinimized: false,
    isRecommended: true,
  },
];

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

const STORAGE_SETTINGS_KEY = "aptools.settings.v1";
const STORAGE_ALARMS_KEY = "aptools.alarms.v1";
const STORAGE_ACCOUNTS_KEY = "aptools.accounts.v1";

export function normalizeAccountUid(raw?: string | null): string {
  const trimmed = (raw ?? "").trim();
  return trimmed || "default";
}

export function getBrowserActiveUid(): string {
  try {
    const raw = localStorage.getItem(STORAGE_SETTINGS_KEY);
    if (!raw) return "default";
    const parsed = JSON.parse(raw) as Partial<AppSettings>;
    return normalizeAccountUid(parsed.activeUid);
  } catch {
    return "default";
  }
}

export function readBrowserUidItem(baseKey: string, uid?: string): string | null {
  const active = normalizeAccountUid(uid ?? getBrowserActiveUid());
  const scoped = localStorage.getItem(`${baseKey}:${active}`);
  if (scoped !== null) return scoped;
  if (active === "default") {
    return localStorage.getItem(baseKey);
  }
  return null;
}

export function writeBrowserUidItem(baseKey: string, value: string, uid?: string): void {
  const active = normalizeAccountUid(uid ?? getBrowserActiveUid());
  localStorage.setItem(`${baseKey}:${active}`, value);
}

interface StoredBrowserAccount {
  uid: string;
  label: string;
  updatedAt: string;
}

function readBrowserAccountList(): StoredBrowserAccount[] {
  try {
    const raw = localStorage.getItem(STORAGE_ACCOUNTS_KEY);
    const list: StoredBrowserAccount[] = raw ? (JSON.parse(raw) as StoredBrowserAccount[]) : [];
    if (!list.some((a) => a.uid === "default")) {
      list.unshift({ uid: "default", label: "默认账号", updatedAt: new Date().toISOString() });
    }
    return list;
  } catch {
    return [{ uid: "default", label: "默认账号", updatedAt: new Date().toISOString() }];
  }
}

function writeBrowserAccountList(list: StoredBrowserAccount[]): void {
  localStorage.setItem(STORAGE_ACCOUNTS_KEY, JSON.stringify(list));
}

let mockBoundHwnd: number | null = null;
let mockStarState: StarMonitorState = {
  enabled: false,
  alertActive: false,
  todayCount: 0,
  lastDetectedAt: null,
  lastConfidence: null,
  lastRegion: null,
};

export const nativeBridge = {
  async listGameWindows(includeAll = false): Promise<GameWindowInfo[]> {
    if (isTauriRuntime()) {
      return invoke<GameWindowInfo[]>("list_game_windows", { includeAll });
    }
    return MOCK_WINDOWS;
  },

  async bindGameWindow(hwnd: number | null): Promise<WindowStatusSnapshot> {
    if (isTauriRuntime()) {
      return invoke<WindowStatusSnapshot>("bind_game_window", { hwnd });
    }
    mockBoundHwnd = hwnd;
    if (hwnd === null) {
      return {
        bound: false,
        hwnd: null,
        title: null,
        processName: null,
        width: 0,
        height: 0,
        isAlive: false,
        isMinimized: false,
      };
    }
    const found = MOCK_WINDOWS.find((w) => w.hwnd === hwnd);
    return {
      bound: Boolean(found),
      hwnd: found?.hwnd ?? null,
      title: found?.title ?? null,
      processName: found?.processName ?? null,
      width: found?.width ?? 0,
      height: found?.height ?? 0,
      isAlive: Boolean(found),
      isMinimized: found?.isMinimized ?? false,
    };
  },

  async getBoundWindowStatus(): Promise<WindowStatusSnapshot> {
    if (isTauriRuntime()) {
      return invoke<WindowStatusSnapshot>("get_bound_window_status");
    }
    return this.bindGameWindow(mockBoundHwnd);
  },

  async detectGameLaunchers(): Promise<GameLauncherOption[]> {
    if (isTauriRuntime()) {
      return invoke<GameLauncherOption[]>("detect_game_launchers");
    }
    return [
      {
        id: "direct:preview",
        name: "蓝色星原：旅谣（直连客户端）",
        kind: "direct",
        target: "E:\\AzurPromilia\\AzurPromilia_Game\\AzurPromilia.exe",
        source: "预览模式",
        exists: true,
      },
    ];
  },

  async launchGame(target?: string): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("launch_game", { target: target ?? null });
    }
    return target ?? "preview://azurpromilia";
  },

  async focusGameWindow(hwnd?: number | null): Promise<void> {
    if (isTauriRuntime()) {
      return invoke<void>("focus_game_window", { hwnd: hwnd ?? null });
    }
  },

  async browseLauncherFile(): Promise<string | null> {
    if (isTauriRuntime()) {
      return invoke<string | null>("browse_launcher_file");
    }
    return null;
  },

  async loadSettings(): Promise<AppSettings> {
    const readAutoUpdateFallback = (): boolean | undefined => {
      try {
        const raw = localStorage.getItem("aptools.settings.autoUpdate");
        if (raw === "0" || raw === "false") return false;
        if (raw === "1" || raw === "true") return true;
      } catch {
        // ignore storage errors
      }
      return undefined;
    };
    if (isTauriRuntime()) {
      const loaded = await invoke<Partial<AppSettings>>("load_app_settings");
      const fallbackAutoUpdate = readAutoUpdateFallback();
      return {
        ...DEFAULT_SETTINGS,
        ...loaded,
        autoUpdate:
          typeof loaded.autoUpdate === "boolean"
            ? loaded.autoUpdate
            : (fallbackAutoUpdate ?? true),
      };
    }
    try {
      const raw = localStorage.getItem(STORAGE_SETTINGS_KEY);
      if (!raw) return DEFAULT_SETTINGS;
      const merged = { ...DEFAULT_SETTINGS, ...JSON.parse(raw) } as AppSettings;
      return merged;
    } catch {
      return DEFAULT_SETTINGS;
    }
  },

  async saveSettings(settings: AppSettings): Promise<AppSettings> {
    try {
      localStorage.setItem("aptools.settings.autoUpdate", settings.autoUpdate ? "1" : "0");
    } catch {
      // ignore storage errors
    }
    if (isTauriRuntime()) {
      const saved = await invoke<Partial<AppSettings>>("save_app_settings", { settings });
      return {
        ...DEFAULT_SETTINGS,
        ...saved,
        autoUpdate: typeof saved.autoUpdate === "boolean" ? saved.autoUpdate : settings.autoUpdate,
      };
    }
    localStorage.setItem(STORAGE_SETTINGS_KEY, JSON.stringify(settings));
    return settings;
  },

  async listAccounts(): Promise<AccountProfileSummary[]> {
    if (isTauriRuntime()) {
      return invoke<AccountProfileSummary[]>("list_aptools_accounts");
    }
    const active = getBrowserActiveUid();
    const list = readBrowserAccountList();
    if (!list.some((a) => a.uid === active)) {
      list.push({ uid: active, label: `UID ${active}`, updatedAt: new Date().toISOString() });
    }
    return list.map((a) => {
      let kiboCount = 0;
      let starCount = 0;
      let staminaValue: number | null = null;
      try {
        const kRaw = readBrowserUidItem("aptools.kibo_progress.v3", a.uid);
        if (kRaw) kiboCount = (JSON.parse(kRaw) as Array<{ unlocked?: boolean }>).filter((x) => x.unlocked !== false).length;
        const sRaw = readBrowserUidItem("aptools.star_calendar.v1", a.uid);
        if (sRaw) starCount = (JSON.parse(sRaw) as Array<{ count?: number }>).reduce((acc, x) => acc + (x.count ?? 0), 0);
        const stRaw = readBrowserUidItem("aptools.stamina_profile.v3", a.uid);
        if (stRaw) staminaValue = (JSON.parse(stRaw) as { currentValue?: number }).currentValue ?? null;
      } catch {
        // ignore browser parse issues
      }
      return {
        uid: a.uid,
        label: a.label || (a.uid === "default" ? "默认账号" : `UID ${a.uid}`),
        isActive: a.uid === active,
        kiboCount,
        gachaCount: 0,
        starCount,
        staminaValue,
        updatedAt: a.updatedAt,
      };
    });
  },

  async switchActiveAccount(uid: string, label?: string): Promise<AppSettings> {
    const normalized = normalizeAccountUid(uid);
    if (isTauriRuntime()) {
      return invoke<AppSettings>("switch_active_account", { uid: normalized, label: label ?? null });
    }
    const list = readBrowserAccountList();
    const idx = list.findIndex((a) => a.uid === normalized);
    const now = new Date().toISOString();
    const nextLabel = label?.trim() || (normalized === "default" ? "默认账号" : `UID ${normalized}`);
    if (idx >= 0) {
      if (label?.trim()) list[idx].label = label.trim();
      list[idx].updatedAt = now;
    } else {
      list.push({ uid: normalized, label: nextLabel, updatedAt: now });
    }
    writeBrowserAccountList(list);
    const cur = await this.loadSettings();
    const nextSettings = { ...cur, activeUid: normalized };
    await this.saveSettings(nextSettings);
    return nextSettings;
  },

  async renameAccount(uid: string, label: string): Promise<AccountProfileSummary[]> {
    const normalized = normalizeAccountUid(uid);
    if (isTauriRuntime()) {
      return invoke<AccountProfileSummary[]>("rename_aptools_account", { uid: normalized, label });
    }
    const list = readBrowserAccountList();
    const idx = list.findIndex((a) => a.uid === normalized);
    const trimmed = label.trim() || (normalized === "default" ? "默认账号" : `UID ${normalized}`);
    if (idx >= 0) {
      list[idx].label = trimmed;
    } else {
      list.push({ uid: normalized, label: trimmed, updatedAt: new Date().toISOString() });
    }
    writeBrowserAccountList(list);
    return this.listAccounts();
  },

  async deleteAccount(uid: string): Promise<AppSettings> {
    const normalized = normalizeAccountUid(uid);
    if (isTauriRuntime()) {
      return invoke<AppSettings>("delete_aptools_account", { uid: normalized });
    }
    for (const baseKey of [
      "aptools.star_calendar.v1",
      "aptools.kibo_ranch.v1",
      "aptools.stamina_profile.v3",
      "aptools.weekly_resources.v1",
      "aptools.schedule_tasks.v2",
      "aptools.kibo_progress.v3",
    ]) {
      localStorage.removeItem(`${baseKey}:${normalized}`);
    }
    if (normalized !== "default") {
      writeBrowserAccountList(readBrowserAccountList().filter((a) => a.uid !== normalized));
    }
    const cur = await this.loadSettings();
    if (cur.activeUid === normalized && normalized !== "default") {
      return this.switchActiveAccount("default");
    }
    return cur;
  },

  async subscribeActiveAccountChanged(handler: (settings: AppSettings) => void): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<AppSettings>("active-account-changed", (e) => handler(e.payload));
    }
    return () => {};
  },

  async setWindowOpacity(opacity: number): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("set_main_window_opacity", { opacity });
    }
  },

  async listAlarmRules(): Promise<AlarmRule[]> {
    if (isTauriRuntime()) {
      return invoke<AlarmRule[]>("list_alarm_rules");
    }
    try {
      const raw = localStorage.getItem(STORAGE_ALARMS_KEY);
      return raw ? (JSON.parse(raw) as AlarmRule[]) : DEFAULT_ALARMS;
    } catch {
      return DEFAULT_ALARMS;
    }
  },

  async upsertAlarmRule(rule: AlarmRule): Promise<AlarmRule[]> {
    if (isTauriRuntime()) {
      return invoke<AlarmRule[]>("upsert_alarm_rule", { rule });
    }
    const current = await this.listAlarmRules();
    const idx = current.findIndex((r) => r.id === rule.id);
    const next = idx >= 0 ? current.map((r) => (r.id === rule.id ? rule : r)) : [...current, rule];
    localStorage.setItem(STORAGE_ALARMS_KEY, JSON.stringify(next));
    return next;
  },

  async deleteAlarmRule(id: string): Promise<AlarmRule[]> {
    if (isTauriRuntime()) {
      return invoke<AlarmRule[]>("delete_alarm_rule", { id });
    }
    const current = await this.listAlarmRules();
    const next = current.filter((r) => r.id !== id);
    localStorage.setItem(STORAGE_ALARMS_KEY, JSON.stringify(next));
    return next;
  },

  async getStarMonitorState(): Promise<StarMonitorState> {
    if (isTauriRuntime()) {
      return invoke<StarMonitorState>("get_star_monitor_state");
    }
    return { ...mockStarState };
  },

  async setStarMonitorEnabled(enabled: boolean): Promise<StarMonitorState> {
    if (isTauriRuntime()) {
      return invoke<StarMonitorState>("set_star_monitor_enabled", { enabled });
    }
    mockStarState = {
      ...mockStarState,
      enabled,
      alertActive: enabled ? mockStarState.alertActive : false,
    };
    return { ...mockStarState };
  },

  async triggerTestStarAlert(region = "xysg", confidence = 0.94): Promise<StarMonitorState> {
    if (isTauriRuntime()) {
      return invoke<StarMonitorState>("trigger_test_star_alert", { region, confidence });
    }
    mockStarState = {
      ...mockStarState,
      alertActive: true,
      lastDetectedAt: new Date().toISOString(),
      lastConfidence: confidence,
      lastRegion: region,
    };
    return { ...mockStarState };
  },

  async acknowledgeStarAlert(): Promise<StarMonitorState> {
    if (isTauriRuntime()) {
      return invoke<StarMonitorState>("acknowledge_star_alert");
    }
    mockStarState = { ...mockStarState, alertActive: false };
    return { ...mockStarState };
  },

  async setStarTodayCount(count: number): Promise<StarMonitorState> {
    const safe = Math.max(0, Math.min(999, Math.round(count)));
    if (isTauriRuntime()) {
      return invoke<StarMonitorState>("set_star_today_count", { count: safe });
    }
    mockStarState = { ...mockStarState, todayCount: safe };
    return { ...mockStarState };
  },

  async listStarCalendarDays(): Promise<StarCalendarDayEntry[]> {
    if (isTauriRuntime()) {
      return invoke<StarCalendarDayEntry[]>("list_star_calendar_days");
    }
    try {
      const raw = readBrowserUidItem("aptools.star_calendar.v1");
      if (raw) {
        return JSON.parse(raw) as StarCalendarDayEntry[];
      }
    } catch {
      // ignore storage errors in preview mode
    }
    return [];
  },

  async exportStarCalendarCsv(uid: string, csvContent: string): Promise<string | null> {
    if (isTauriRuntime()) {
      return invoke<string>("export_star_calendar_csv", { uid, csvContent });
    }
    return null;
  },

  async setStarDayCount(
    gameDay: string,
    count: number
  ): Promise<StarCalendarDayEntry[]> {
    const safe = Math.max(0, Math.min(999, Math.round(count)));
    if (isTauriRuntime()) {
      return invoke<StarCalendarDayEntry[]>("set_star_day_count", {
        gameDay,
        count: safe,
      });
    }
    const current = await this.listStarCalendarDays();
    const filtered = current.filter((d) => d.gameDay !== gameDay);
    if (safe > 0) {
      filtered.push({
        gameDay,
        count: safe,
        autoCount: 0,
        manualCount: safe,
        lastRegion: "manual",
        lastDetectedAt: new Date().toISOString(),
      });
    }
    filtered.sort((a, b) => b.gameDay.localeCompare(a.gameDay));
    try {
      writeBrowserUidItem("aptools.star_calendar.v1", JSON.stringify(filtered));
    } catch {
      // ignore storage errors in preview mode
    }
    return filtered;
  },

  async checkForUpdates(): Promise<UpdateCheckResult> {
    if (isTauriRuntime()) {
      return invoke<UpdateCheckResult>("check_for_updates");
    }
    return {
      currentVersion: "0.2.5",
      latestVersion: "0.2.5",
      hasUpdate: false,
      source: "浏览器预览（未连接更新源）",
      dataPackVersion: "内置",
      checkedAt: new Date().toISOString(),
      notes: "当前运行在浏览器预览模式，更新检查与下载安装仅在桌面端可用。",
      channel: "stable",
      downloadUrl: "",
      downloadSize: 0,
      sha256: "",
      publishedAt: "",
      minVersion: "",
      patchAvailable: false,
      patchFromVersion: "",
      patchUrl: "",
      patchSize: 0,
      patchSha256: "",
    };
  },

  async getAppVersion(): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("get_app_version");
    }
    return "0.2.0-preview";
  },

  async downloadUpdate(
    url: string,
    sha256: string,
    size: number,
  ): Promise<UpdateDownloadResult> {
    if (!isTauriRuntime()) {
      throw new Error("浏览器预览模式不支持下载更新包");
    }
    return invoke<UpdateDownloadResult>("download_update", { url, sha256, size });
  },

  async installUpdate(zipPath: string, isPatch = false): Promise<string> {
    if (!isTauriRuntime()) {
      throw new Error("浏览器预览模式不支持安装更新");
    }
    return invoke<string>("install_update", { zipPath, isPatch });
  },

  async openUpdateFolder(): Promise<string> {
    if (!isTauriRuntime()) {
      throw new Error("浏览器预览模式没有更新目录");
    }
    return invoke<string>("open_update_folder");
  },

  async addDefenderExclusion(): Promise<string> {
    if (!isTauriRuntime()) {
      return "浏览器预览模式已模拟加入 Windows Defender 信任区";
    }
    return invoke<string>("add_defender_exclusion");
  },

  async onUpdateDownloadProgress(
    handler: (progress: UpdateDownloadProgress) => void,
  ): Promise<UnlistenFn> {
    if (!isTauriRuntime()) {
      return () => {};
    }
    return listen<UpdateDownloadProgress>("update-download-progress", (event) =>
      handler(event.payload),
    );
  },

  async getDataDirPath(): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("get_data_dir_path");
    }
    return "localStorage (Browser Preview)";
  },

  async backupDatabaseSnapshot(): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("backup_database_snapshot");
    }
    return "Browser Preview (无需 DB 文件备份)";
  },

  async exportDiagnosticBundle(): Promise<{ filePath: string; dirPath: string }> {
    if (isTauriRuntime()) {
      const res = await invoke<{ filePath: string; dirPath: string }>("export_diagnostic_bundle");
      return res;
    }
    return { filePath: "browser-diagnostic.json", dirPath: "" };
  },

  async openLocalPath(path: string): Promise<void> {
    if (isTauriRuntime() && path) {
      await openPath(path);
    }
  },

  async openExternalUrl(url: string): Promise<void> {
    const trimmed = url.trim();
    if (!trimmed) return;
    if (isTauriRuntime()) {
      await openUrl(trimmed);
      return;
    }
    window.open(trimmed, "_blank", "noopener,noreferrer");
  },

  async subscribeStarMonitorCount(handler: (count: number) => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => {};
    return listen<number>("star-monitor-count-updated", (e) => handler(e.payload));
  },

  async subscribeStarAlert(handler: (state: StarMonitorState) => void): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<StarMonitorState>("star-alert-triggered", (e) => handler(e.payload));
    }
    return () => {};
  },

  async pauseAllRunningTasks(): Promise<string[]> {
    if (isTauriRuntime()) {
      return invoke<string[]>("pause_all_running_tasks");
    }
    return [];
  },

  async subscribeGlobalPauseHotkey(
    handler: (payload: { pausedTasks: string[] }) => void,
  ): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<{ pausedTasks: string[] }>("global-pause-hotkey", (e) =>
        handler(e.payload),
      );
    }
    return () => {};
  },

  async minimizeWindow(): Promise<void> {
    if (isTauriRuntime()) {
      await getCurrentWindow().minimize();
    }
  },

  async toggleMaximizeWindow(): Promise<void> {
    if (isTauriRuntime()) {
      await getCurrentWindow().toggleMaximize();
    }
  },

  async chooseClose(toTray: boolean): Promise<void> {
    if (!isTauriRuntime()) return;
    if (toTray) await getCurrentWindow().hide();
    else await invoke("quit_from_titlebar");
  },

  async closeWindow(): Promise<void> {
    if (isTauriRuntime()) {
      await getCurrentWindow().close();
    }
  },
};
