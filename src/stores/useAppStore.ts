import { singleFlight } from "@/utils/singleFlight";
import { create } from "zustand";
import { playBuiltinSound, stopAlarmSound } from "@/services/audioAlert";
import { DEFAULT_SETTINGS, nativeBridge } from "@/services/nativeBridge";
import {
  DEFAULT_STAMINA_PROFILE,
  DEFAULT_STAMINA_SYNC_STATUS,
  staminaBridge,
} from "@/services/staminaBridge";
import type {
  AccountProfileSummary,
  AccountSyncState,
  AlarmRule,
  AppLogCategory,
  AppLogEntry,
  AppLogLevel,
  AppSettings,
  GameLauncherOption,
  GameWindowInfo,
  NavModuleId,
  StarMonitorState,
  UpdateCheckResult,
  WindowStatusSnapshot,
} from "@/types/app";
import type { MapKiboHighlight } from "@/types/kibo";
import type { StaminaProfile, StaminaSyncStatus } from "@/types/stamina";

export type AutoTaskSectionId =
  | "hub"
  | "eggs"
  | "survey"
  | "queue"
  | "route"
  | "chest"
  | "boss"
  | "shiny"
  | "editor"
  | "dispatch"
  | "silver"
  | "combat";

interface AppStoreState {
  initialized: boolean;
  activeModule: NavModuleId;
  autoTaskSection: AutoTaskSectionId;
  commandPaletteOpen: boolean;
  sidebarCollapsed: boolean;
  settings: AppSettings;
  alarmRules: AlarmRule[];
  availableWindows: GameWindowInfo[];
  loadingWindows: boolean;
  boundWindow: WindowStatusSnapshot;
  availableLaunchers: GameLauncherOption[];
  loadingLaunchers: boolean;
  accounts: AccountProfileSummary[];
  loadingAccounts: boolean;
  accountSync: AccountSyncState;
  starMonitor: StarMonitorState;
  staminaProfile: StaminaProfile;
  staminaSync: StaminaSyncStatus;
  updatingResources: boolean;
  updateResult: UpdateCheckResult | null;
  checkingUpdate: boolean;
  dataDirPath: string;
  toastMessage: string | null;
  mapHighlightKibo: MapKiboHighlight | null;
  /** 地图上同时高亮的奇波（可多选，各自带点位与图标） */
  mapHighlightKibos: MapKiboHighlight[];
  appLogs: AppLogEntry[];
  unreadErrorCount: number;

  initialize: () => Promise<void>;
  setActiveModule: (module: NavModuleId) => void;
  setAutoTaskSection: (section: AutoTaskSectionId) => void;
  openAutoTask: (section: AutoTaskSectionId) => void;
  setCommandPaletteOpen: (open: boolean) => void;
  appendLog: (category: AppLogCategory, message: string, level?: AppLogLevel) => void;
  clearLogs: () => void;
  focusKiboOnMap: (target: MapKiboHighlight) => void;
  toggleKiboOnMap: (target: MapKiboHighlight) => void;
  /** 跳到奇波图鉴并定位到某只奇波 */
  kiboCodexFocus: { id: string; name: string } | null;
  focusKiboInCodex: (target: { id: string; name: string }) => void;
  clearKiboCodexFocus: () => void;
  clearMapHighlightKibo: () => void;
  removeMapHighlightKibo: (kiboId: string) => void;
  toggleSidebar: () => void;
  updateSettings: (patch: Partial<AppSettings>) => Promise<void>;
  refreshWindows: (includeAll?: boolean) => Promise<void>;
  bindWindow: (hwnd: number | null) => Promise<void>;
  pollBoundWindow: () => Promise<void>;
  refreshLaunchers: () => Promise<void>;
  launchGame: (target?: string) => Promise<void>;
  focusGameWindow: () => Promise<void>;
  browseCustomLauncher: () => Promise<string | null>;
  refreshAccounts: () => Promise<void>;
  switchAccount: (uid: string, label?: string) => Promise<void>;
  renameAccount: (uid: string, label: string) => Promise<void>;
  deleteAccount: (uid: string) => Promise<void>;
  applyActiveAccountChange: (settings: AppSettings) => Promise<void>;
  runFullAccountSync: () => Promise<void>;
  cancelFullAccountSync: () => Promise<void>;
  pauseAllTasks: (backendPaused?: string[]) => Promise<string[]>;
  setStaminaProfile: (profile: StaminaProfile) => void;
  saveStaminaProfile: (profile: StaminaProfile, toast?: string) => Promise<void>;
  setStaminaSync: (sync: StaminaSyncStatus) => void;
  toggleStaminaAutoSync: (enabled?: boolean) => Promise<void>;
  triggerStaminaScanNow: () => Promise<void>;
  runResourceAutoUpdate: (hotkey?: string) => Promise<void>;
  toggleStarMonitor: (enabled?: boolean) => Promise<void>;
  triggerStarTestAlert: () => Promise<void>;
  acknowledgeStarAlert: () => Promise<void>;
  updateStarTodayCount: (count: number) => Promise<void>;
  saveAlarmRule: (rule: AlarmRule) => Promise<void>;
  removeAlarmRule: (id: string) => Promise<void>;
  checkUpdates: (silent?: boolean) => Promise<void>;
  notify: (message: string) => void;
}

const EMPTY_WINDOW: WindowStatusSnapshot = {
  bound: false,
  hwnd: null,
  title: null,
  processName: null,
  width: 0,
  height: 0,
  isAlive: false,
  isMinimized: false,
};

let toastTimer: number | null = null;
let bindingRevision = 0;
let binding = false;
let manualUnbind = false;
let logSeq = 1;

const APP_LOGS_STORAGE_KEY = "aptools_app_logs_v1";
const MAX_RAM_APP_LOGS = 5000;
const MAX_PERSISTED_APP_LOGS = 2500;
let persistLogsTimer: number | null = null;

function loadPersistedAppLogs(): AppLogEntry[] {
  try {
    if (typeof window === "undefined") return [];
    const raw = window.localStorage.getItem(APP_LOGS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const valid = parsed
      .filter(
        (x): x is AppLogEntry =>
          Boolean(x && typeof x === "object" && typeof x.message === "string" && typeof x.timestamp === "string"),
      )
      .slice(-MAX_PERSISTED_APP_LOGS);
    const maxId = valid.reduce((m, e) => (typeof e.id === "number" && e.id > m ? e.id : m), 0);
    if (maxId >= logSeq) logSeq = maxId + 1;
    return valid;
  } catch {
    return [];
  }
}

function schedulePersistAppLogs(logs: AppLogEntry[], immediate = false): void {
  if (typeof window === "undefined") return;
  const flush = () => {
    persistLogsTimer = null;
    try {
      window.localStorage.setItem(
        APP_LOGS_STORAGE_KEY,
        JSON.stringify(logs.slice(-MAX_PERSISTED_APP_LOGS)),
      );
    } catch {
      // ignore quota errors
    }
  };
  if (immediate) {
    if (persistLogsTimer !== null) {
      window.clearTimeout(persistLogsTimer);
      persistLogsTimer = null;
    }
    flush();
    return;
  }
  if (persistLogsTimer !== null) return;
  persistLogsTimer = window.setTimeout(flush, 1000);
}

function formatLogTime(): string {
  const d = new Date();
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}

function applyThemeToDom(settings: AppSettings): void {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = settings.theme;
  document.documentElement.classList.toggle("low-power", settings.lowPowerMode);
}

const MODULE_SESSION_KEY = "aptools:activeModule";
const VALID_MODULES: ReadonlySet<NavModuleId> = new Set([
  "home",
  "map",
  "gacha",
  "kibo",
  "encyclopedia",
  "star_calendar",
  "character",
  "equipment",
  "autotask",
  "gamedata",
  "route_editor",
  "logs",
  "settings",
  "about",
]);

const DEFAULT_ACCOUNT_SYNC: AccountSyncState = {
  running: false,
  phase: "idle",
  message: "尚未开始一键录入",
  detail: "",
  startedAtMs: null,
  finishedAtMs: null,
  codexScanned: 0,
};

let accountSyncCancelRequested = false;

function readInitialModule(): NavModuleId {
  try {
    if (typeof sessionStorage !== "undefined") {
      const saved = sessionStorage.getItem(MODULE_SESSION_KEY) as NavModuleId | "automation" | null;
      if (saved === "automation") return "autotask";
      if (saved && VALID_MODULES.has(saved)) return saved;
    }
  } catch {
    // ignore storage failures
  }
  return "home";
}

function persistSessionModule(module: NavModuleId): void {
  try {
    if (typeof sessionStorage !== "undefined") {
      sessionStorage.setItem(MODULE_SESSION_KEY, module);
    }
  } catch {
    // ignore storage failures
  }
}

export const useAppStore = create<AppStoreState>((set, get) => ({
  initialized: false,
  activeModule: readInitialModule(),
  autoTaskSection: "hub",
  commandPaletteOpen: false,
  sidebarCollapsed: true,
  settings: DEFAULT_SETTINGS,
  alarmRules: [],
  availableWindows: [],
  loadingWindows: false,
  boundWindow: EMPTY_WINDOW,
  availableLaunchers: [],
  loadingLaunchers: false,
  accounts: [],
  loadingAccounts: false,
  accountSync: DEFAULT_ACCOUNT_SYNC,
  starMonitor: {
    enabled: false,
    alertActive: false,
    todayCount: 0,
    lastDetectedAt: null,
    lastConfidence: null,
    lastRegion: null,
  },
  staminaProfile: DEFAULT_STAMINA_PROFILE,
  staminaSync: DEFAULT_STAMINA_SYNC_STATUS,
  updatingResources: false,
  updateResult: null,
  checkingUpdate: false,
  dataDirPath: "",
  toastMessage: null,
  mapHighlightKibo: null,
  mapHighlightKibos: [],
  appLogs: loadPersistedAppLogs(),
  unreadErrorCount: 0,

  initialize: singleFlight(async () => {
    if (get().initialized) return;
    try {
      const [
        settings,
        alarmRules,
        starMonitor,
        windows,
        dataDirPath,
        staminaProfile,
        staminaSync,
        accounts,
      ] = await Promise.all([
        nativeBridge.loadSettings(),
        nativeBridge.listAlarmRules(),
        nativeBridge.getStarMonitorState(),
        nativeBridge.listGameWindows(),
        nativeBridge.getDataDirPath(),
        staminaBridge.loadProfile(),
        staminaBridge.getSyncStatus(),
        nativeBridge.listAccounts(),
      ]);
      applyThemeToDom(settings);
      set({
        initialized: true,
        settings,
        alarmRules,
        starMonitor,
        availableWindows: windows,
        dataDirPath,
        staminaProfile,
        staminaSync,
        accounts,
      });

      if (settings.autoCheckUpdate || settings.autoUpdate) {
        window.setTimeout(() => {
          void get().checkUpdates(true);
        }, 2000);
      }

      // 每次启动自动拉取一次最新首页活动提醒，不阻塞启动也不弹干扰错误
      void staminaBridge
        .fetchLiveVersionSchedule()
        .then((schedule) => {
          const now = Date.now();
          const liveCount = schedule.events.filter((ev) => {
            const s = Date.parse(ev.startIso.includes("+") || ev.startIso.endsWith("Z") ? ev.startIso : `${ev.startIso}:00+08:00`);
            const e = Date.parse(ev.endIso.includes("+") || ev.endIso.endsWith("Z") ? ev.endIso : `${ev.endIso}:00+08:00`);
            return (!Number.isFinite(s) || now >= s) && (!Number.isFinite(e) || now <= e);
          }).length;
          get().appendLog("system", `已自动更新活动提醒（当前进行中 ${liveCount} 项）`, "info");
        })
        .catch((err) => {
          get().appendLog("system", `活动提醒自动更新跳过：${String(err)}`, "warn");
        });

      // Scan launchers only when the launcher menu opens.
      get().appendLog("system", `应用已初始化，检测到 ${windows.length} 个游戏窗口`, "info");
      const gameWin = windows.find((w) => w.isRecommended);
      if (gameWin && bindingRevision === 0) {
        void get().bindWindow(gameWin.hwnd).catch((err) => {
          get().appendLog("window", `自动绑定失败：${String(err)}`, "warn");
        });
      }
    } catch (err) {
      set({ initialized: true });
      get().appendLog("system", `应用初始化部分失败：${String(err)}`, "error");
      get().notify(`应用初始化异常：${String(err)}`);
    }
  }),

  setActiveModule(module) {
    persistSessionModule(module);
    set((s) => ({
      activeModule: module,
      sidebarCollapsed: module === "home" ? s.sidebarCollapsed : false,
      unreadErrorCount: module === "logs" ? 0 : s.unreadErrorCount,
    }));
  },

  setAutoTaskSection(section) {
    set({ autoTaskSection: section });
  },

  openAutoTask(section) {
    if (section === "editor") {
      persistSessionModule("route_editor");
      set({ activeModule: "route_editor", sidebarCollapsed: false });
      return;
    }
    persistSessionModule("autotask");
    set({ activeModule: "autotask", autoTaskSection: section, sidebarCollapsed: false });
  },

  setCommandPaletteOpen(open) {
    set({ commandPaletteOpen: open });
  },

  appendLog(category, message, level = "info") {
    const clean = message.trim();
    if (!clean) return;
    set((s) => {
      const last = s.appLogs[s.appLogs.length - 1];
      if (last && last.category === category && last.message === clean && last.level === level) {
        return s;
      }
      const nextEntry: AppLogEntry = {
        id: logSeq++,
        timestamp: formatLogTime(),
        level,
        category,
        message: clean,
      };
      const trimmed = s.appLogs.length >= MAX_RAM_APP_LOGS ? s.appLogs.slice(-(MAX_RAM_APP_LOGS - 1)) : s.appLogs;
      const nextLogs = [...trimmed, nextEntry];
      schedulePersistAppLogs(nextLogs, category === "autotask" || level !== "info");
      return {
        appLogs: nextLogs,
        unreadErrorCount:
          level === "error" && s.activeModule !== "logs"
            ? s.unreadErrorCount + 1
            : s.unreadErrorCount,
      };
    });
  },

  clearLogs() {
    schedulePersistAppLogs([], true);
    set({ appLogs: [], unreadErrorCount: 0 });
  },

  kiboCodexFocus: null,
  focusKiboInCodex(target) {
    set({ kiboCodexFocus: target, activeModule: "kibo" });
  },
  clearKiboCodexFocus() {
    set({ kiboCodexFocus: null });
  },
  focusKiboOnMap(target) {
    set((state) => {
      const others = state.mapHighlightKibos.filter((k) => k.kiboId !== target.kiboId);
      return {
        mapHighlightKibos: [...others, target],
        mapHighlightKibo: target,
        activeModule: "map" as const,
        sidebarCollapsed: false,
      };
    });
    const total = get().mapHighlightKibos.length;
    const unitLabel = target.kind === "encyclopedia" ? "点位" : "刷新点";
    get().notify(
      total > 1
        ? `已在地图上叠加「${target.name}」的 ${target.spawns.length} 个${unitLabel}（共 ${total} 项）`
        : `已在地图高亮「${target.name}」的 ${target.spawns.length} 个${unitLabel}`,
    );
  },

  toggleKiboOnMap(target) {
    const exists = get().mapHighlightKibos.some((k) => k.kiboId === target.kiboId);
    if (exists) {
      get().removeMapHighlightKibo(target.kiboId);
      const remain = get().mapHighlightKibos.length;
      get().notify(
        remain > 0
          ? `已将「${target.name}」移出地图（地图剩余 ${remain} 项）`
          : `已将「${target.name}」移出地图`,
      );
      return;
    }
    set((state) => {
      const others = state.mapHighlightKibos.filter((k) => k.kiboId !== target.kiboId);
      return {
        mapHighlightKibos: [...others, target],
        mapHighlightKibo: target,
      };
    });
    const total = get().mapHighlightKibos.length;
    get().notify(
      `已将「${target.name}」加入地图（${target.spawns.length} 点 · 当前地图共 ${total} 项）`,
    );
  },

  clearMapHighlightKibo() {
    set({ mapHighlightKibo: null, mapHighlightKibos: [] });
  },

  removeMapHighlightKibo(kiboId) {
    set((state) => {
      const next = state.mapHighlightKibos.filter((k) => k.kiboId !== kiboId);
      const primary =
        state.mapHighlightKibo?.kiboId === kiboId
          ? next[next.length - 1] ?? null
          : state.mapHighlightKibo;
      return { mapHighlightKibos: next, mapHighlightKibo: primary };
    });
  },

  toggleSidebar() {
    set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed }));
  },

  async updateSettings(patch) {
    const previous = get().settings;
    const next: AppSettings = { ...previous, ...patch };
    applyThemeToDom(next);
    set({ settings: next });
    try {
      const saved = await nativeBridge.saveSettings(next);
      set({ settings: saved });
    } catch (err) {
      if (get().settings === next) set({ settings: previous });
      get().notify(`保存设置失败：${String(err)}`);
    }
  },

  async refreshWindows(includeAll = false) {
    set({ loadingWindows: true });
    try {
      const windows = await nativeBridge.listGameWindows(includeAll);
      set({ availableWindows: windows });
    } finally {
      set({ loadingWindows: false });
    }
  },

  async bindWindow(hwnd) {
    const revision = ++bindingRevision;
    binding = true;
    try {
      const snapshot = await nativeBridge.bindGameWindow(hwnd);
      if (revision !== bindingRevision) return;
      manualUnbind = hwnd === null && !snapshot.bound;
      set({ boundWindow: snapshot });
      if (snapshot.bound && snapshot.title) {
        const sync = await staminaBridge.getSyncStatus();
        if (revision !== bindingRevision) return;
        set({ staminaSync: sync });
        get().notify(`已绑定游戏窗口：${snapshot.title}`);
      } else if (hwnd === null) {
        get().notify("已解除游戏窗口绑定");
      }
    } finally {
      if (revision === bindingRevision) binding = false;
    }
  },

  pollBoundWindow: singleFlight(async () => {
    if (!get().initialized || binding || manualUnbind) return;
    const current = get().boundWindow;
    const revision = bindingRevision;
    try {
      if (!current.bound) {
        const windows = await nativeBridge.listGameWindows();
        if (revision !== bindingRevision) return;
        const gameWin = windows.find((w) => w.isRecommended);
        if (gameWin) {
          set({ availableWindows: windows });
          await get().bindWindow(gameWin.hwnd);
        }
        return;
      }
      const snapshot = await nativeBridge.getBoundWindowStatus();
      if (revision !== bindingRevision) return;
      const keys = Object.keys(snapshot) as (keyof WindowStatusSnapshot)[];
      if (keys.some((key) => snapshot[key] !== current[key])) {
        set({ boundWindow: snapshot });
      }
    } catch (err) {
      get().appendLog("window", `窗口状态检测失败：${String(err)}`, "warn");
    }
  }),

  async refreshLaunchers() {
    set({ loadingLaunchers: true });
    try {
      const launchers = await nativeBridge.detectGameLaunchers();
      set({ availableLaunchers: launchers });
    } finally {
      set({ loadingLaunchers: false });
    }
  },

  async launchGame(target) {
    try {
      const chosen = await nativeBridge.launchGame(target);
      const isDirect = chosen.toLowerCase().endsWith("azurpromilia.exe");
      get().appendLog(
        "window",
        isDirect ? `已直接启动游戏客户端：${chosen}` : `已调用启动器：${chosen}`,
        "info",
      );
      get().notify(
        isDirect
          ? "正在直接启动游戏客户端，启动后将自动绑定窗口..."
          : "正在打开启动器...",
      );
    } catch (err) {
      get().notify(`启动游戏失败：${String(err)}`);
    }
  },

  async focusGameWindow() {
    try {
      const hwnd = get().boundWindow.hwnd;
      await nativeBridge.focusGameWindow(hwnd);
    } catch (err) {
      get().notify(`切换游戏窗口失败：${String(err)}`);
    }
  },

  async browseCustomLauncher() {
    const picked = await nativeBridge.browseLauncherFile();
    if (!picked) return null;
    await get().updateSettings({ customLauncherPath: picked });
    await get().refreshLaunchers();
    get().notify("已保存自定义启动器路径");
    return picked;
  },

  async refreshAccounts() {
    set({ loadingAccounts: true });
    try {
      const accounts = await nativeBridge.listAccounts();
      set({ accounts });
    } finally {
      set({ loadingAccounts: false });
    }
  },

  async switchAccount(uid, label) {
    const cleanUid = uid.trim() || "default";
    try {
      const nextSettings = await nativeBridge.switchActiveAccount(cleanUid, label);
      await get().applyActiveAccountChange(nextSettings);
      const acct = get().accounts.find((a) => a.uid === nextSettings.activeUid);
      const title = acct?.label || (nextSettings.activeUid === "default" ? "默认账号" : `UID ${nextSettings.activeUid}`);
      get().notify(`已切换本地数据账号：${title}`);
    } catch (err) {
      get().notify(`切换账号失败：${String(err)}`);
    }
  },

  async renameAccount(uid, label) {
    try {
      const accounts = await nativeBridge.renameAccount(uid, label);
      set({ accounts });
      get().notify("已更新账号备注名称");
    } catch (err) {
      get().notify(`修改账号备注失败：${String(err)}`);
    }
  },

  async deleteAccount(uid) {
    try {
      const nextSettings = await nativeBridge.deleteAccount(uid);
      await get().applyActiveAccountChange(nextSettings);
      get().notify(`已清理账号 UID ${uid} 的独立数据`);
    } catch (err) {
      get().notify(`删除账号失败：${String(err)}`);
    }
  },

  async applyActiveAccountChange(nextSettings) {
    const [accounts, staminaProfile, starMonitor] = await Promise.all([
      nativeBridge.listAccounts(),
      staminaBridge.loadProfile(),
      nativeBridge.getStarMonitorState(),
    ]);
    set({
      settings: nextSettings,
      accounts,
      staminaProfile,
      starMonitor,
    });
    const uidLabel = nextSettings.activeUid === "default" ? "默认账号" : `UID ${nextSettings.activeUid}`;
    get().appendLog("system", `已激活本地账号数据隔离：${uidLabel}`, "info");
  },

  async pauseAllTasks(backendPaused) {
    const paused = backendPaused ?? (await nativeBridge.pauseAllRunningTasks());
    const hadSync = get().accountSync.running;
    const hadResource = get().updatingResources;
    if (hadSync) {
      accountSyncCancelRequested = true;
      set((s) => ({
        accountSync: {
          ...s.accountSync,
          running: false,
          phase: "error",
          message: "已暂停账号数据录入",
          detail: "已保存停止前已获取的记录。",
          finishedAtMs: Date.now(),
        },
      }));
    }
    if (hadResource) {
      set({ updatingResources: false });
    }
    const labels = [...paused];
    if (hadSync && !labels.includes("一键录入账号数据")) {
      labels.push("一键录入账号数据");
    }
    if (hadResource && !labels.includes("体力与周常更新")) {
      labels.push("体力与周常更新");
    }
    if (labels.length > 0) {
      const msg = `已暂停：${labels.join("、")}`;
      get().appendLog("system", msg, "warn");
      get().notify(msg);
    }
    return labels;
  },

  async cancelFullAccountSync() {
    accountSyncCancelRequested = true;
    try {
      await nativeBridge.pauseAllRunningTasks();
    } catch {
      // ignore if already stopped
    }
    set((s) => ({
      updatingResources: false,
      accountSync: {
        ...s.accountSync,
        running: false,
        phase: "error",
        message: "已手动停止账号数据录入",
        detail: "已保存停止前已读取的等级经验、体力或周常记录。",
        finishedAtMs: Date.now(),
      },
    }));
    get().notify("已停止一键录入账号数据");
  },

  async runFullAccountSync() {
    if (get().accountSync.running || get().updatingResources) return;

    // 1. Ensure AzurPromilia game window is running & bound
    let bound = get().boundWindow;
    if (!bound.bound || !bound.isAlive) {
      await get().refreshWindows();
      const found = get().availableWindows.find((w) => w.isRecommended) ?? get().availableWindows[0];
      if (found) {
        await get().bindWindow(found.hwnd);
        bound = get().boundWindow;
      }
    }
    if (!bound.bound || !bound.isAlive || !bound.hwnd) {
      get().notify("未检测到《蓝色星原》游戏窗口，请先点击右上角「启动游戏」");
      return;
    }

    accountSyncCancelRequested = false;
    const startedAtMs = Date.now();

    set({
      updatingResources: true,
      accountSync: {
        running: true,
        phase: "resources",
        message: "正在录入账号数据，请耐心等待…",
        detail: "正在读取账号等级经验、当前体力、恢复计时与本周周常委托（往厄残影 / 晶钥石）…",
        startedAtMs,
        finishedAtMs: null,
        codexScanned: 0,
      },
    });
    get().notify("正在录入等级经验、体力与周常数据（期间会自动操作游戏并临时最小化助手窗口）");
    get().appendLog("system", "开始执行一键录入账号数据（等级经验 + 体力与本周周常）", "info");

    try {
      const weekly = await staminaBridge.loadWeeklyResources();
      const chosenHotkey = weekly.commissionHotkey || "F1";
      const res = await staminaBridge.runResourceAutoUpdate(chosenHotkey);
      set({ staminaProfile: res.staminaProfile });
      if (accountSyncCancelRequested) return;

      const summary = res.message || "等级经验、体力与周常已读取";
      set({
        accountSync: {
          running: false,
          phase: res.ok ? "done" : "error",
          message: res.ok ? "账号数据一键录入完成" : "账号数据录入未完全成功",
          detail: summary,
          startedAtMs,
          finishedAtMs: Date.now(),
          codexScanned: 0,
        },
      });
      get().notify(res.ok ? `一键录入完成：${summary}` : `录入提示：${summary}`);
    } catch (err) {
      if (accountSyncCancelRequested) return;
      const errText = String(err);
      get().appendLog("stamina", `一键录入账号数据异常：${errText}`, "warn");
      set({
        accountSync: {
          running: false,
          phase: "error",
          message: "一键录入账号数据未完成",
          detail: errText,
          startedAtMs,
          finishedAtMs: Date.now(),
          codexScanned: 0,
        },
      });
      get().notify(`录入异常：${errText}`);
    } finally {
      set({ updatingResources: false });
    }
  },

  setStaminaProfile(profile) {
    set({ staminaProfile: profile });
  },

  async saveStaminaProfile(profile, toast) {
    set({ staminaProfile: profile });
    const saved = await staminaBridge.saveProfile(profile);
    set({ staminaProfile: saved });
    if (toast) get().notify(toast);
  },

  setStaminaSync(sync) {
    set({ staminaSync: sync });
  },

  async toggleStaminaAutoSync(enabled) {
    const nextEnabled = enabled ?? !get().staminaSync.running;
    try {
      const sync = nextEnabled
        ? await staminaBridge.startAutoSync()
        : await staminaBridge.stopAutoSync();
      set({ staminaSync: sync });
      get().notify(nextEnabled ? "已开启自动体力识别" : "已暂停自动体力识别");
    } catch (err) {
      get().notify(`自动体力识别切换失败：${String(err)}`);
    }
  },

  async triggerStaminaScanNow() {
    try {
      const sync = await staminaBridge.triggerScanNow();
      set({ staminaSync: sync });
      get().notify("已触发立即扫描当前窗口体力（xxx/300）");
    } catch (err) {
      get().notify(`触发扫描失败：${String(err)}`);
    }
  },

  async runResourceAutoUpdate(hotkey) {
    if (get().updatingResources) return;
    set({ updatingResources: true });
    try {
      let chosenHotkey = hotkey;
      if (!chosenHotkey) {
        const weekly = await staminaBridge.loadWeeklyResources();
        chosenHotkey = weekly.commissionHotkey || "F1";
      }
      const res = await staminaBridge.runResourceAutoUpdate(chosenHotkey);
      set({ staminaProfile: res.staminaProfile });
      get().notify(res.message);
    } catch (err) {
      get().notify(`更新失败：${String(err)}`);
    } finally {
      set({ updatingResources: false });
    }
  },

  async toggleStarMonitor(enabled) {
    const nextEnabled = enabled ?? !get().starMonitor.enabled;
    const state = await nativeBridge.setStarMonitorEnabled(nextEnabled).catch(err => {
      get().notify(`切换特殊奇波监控失败：${String(err)}`);
      return null;
    });
    if (!state) return;
    if (!nextEnabled) {
      stopAlarmSound();
    }
    set({ starMonitor: state });
    get().notify(nextEnabled ? "特殊奇波监控已开启" : "特殊奇波监控已暂停");
  },

  async triggerStarTestAlert() {
    const state = await nativeBridge.triggerTestStarAlert("xysg", 0.94);
    set({ starMonitor: state });
    const rule = get().alarmRules.find((r) => r.category === "star_monitor");
    const volume = rule?.volume ?? get().settings.alarmVolume;
    const repeat = rule?.repeatCount ?? 2;
    playBuiltinSound(rule?.soundFile ?? "builtin:rare-alert", volume, repeat);
  },

  async acknowledgeStarAlert() {
    stopAlarmSound();
    const state = await nativeBridge.acknowledgeStarAlert();
    set({ starMonitor: state });
  },

  async updateStarTodayCount(count) {
    const safe = Math.max(0, Math.min(999, Math.round(count)));
    const state = await nativeBridge.setStarTodayCount(safe);
    set({ starMonitor: state });
    get().notify(`已更新今日特殊奇波数量为 ${state.todayCount}`);
  },

  async saveAlarmRule(rule) {
    const rules = await nativeBridge.upsertAlarmRule(rule);
    set({ alarmRules: rules });
    get().notify(`已更新闹钟规则：${rule.name}`);
  },

  async removeAlarmRule(id) {
    const rules = await nativeBridge.deleteAlarmRule(id);
    set({ alarmRules: rules });
    get().notify("已删除闹钟规则");
  },

  async checkUpdates(silent = false) {
    set({ checkingUpdate: true });
    try {
      const result = await nativeBridge.checkForUpdates();
      if (result.source.startsWith("检查失败")) {
        if (!get().updateResult?.hasUpdate) set({ updateResult: result });
        if (!silent) get().notify(result.source);
        return;
      }
      set({ updateResult: result });
      if (!silent) {
        get().notify(
          result.hasUpdate
            ? `发现新版本 v${result.latestVersion}`
            : `当前 v${result.currentVersion} 已是最新`,
        );
      }
    } catch (err) {
      if (!silent) get().notify(`检查更新失败：${String(err)}`);
    } finally {
      set({ checkingUpdate: false });
    }
  },

  notify(message) {
    if (toastTimer !== null) {
      window.clearTimeout(toastTimer);
    }
    const level: AppLogLevel =
      message.includes("失败") || message.includes("异常") || message.includes("错误")
        ? "error"
        : message.includes("暂停") || message.includes("停止") || message.includes("未找到")
          ? "warn"
          : "info";
    get().appendLog("system", message, level);
    set({ toastMessage: message });
    toastTimer = window.setTimeout(() => {
      set({ toastMessage: null });
      toastTimer = null;
    }, 2800);
  },
}));
