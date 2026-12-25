export type NavModuleId =
  | "home"
  | "map"
  | "gacha"
  | "kibo"
  | "star_calendar"
  | "character"
  | "equipment"
  | "autotask"
  | "child_session"
  | "optimizer"
  | "gamedata"
  | "logs"
  | "settings"
  | "about";

export interface GameLauncherOption {
  id: string;
  name: string;
  kind: "direct" | "official" | "platform" | "shortcut" | "custom" | string;
  target: string;
  source: string;
  exists: boolean;
}

export interface AccountSyncState {
  running: boolean;
  phase: "idle" | "resources" | "codex" | "done" | "error";
  message: string;
  detail: string;
  startedAtMs: number | null;
  finishedAtMs: number | null;
  codexScanned: number;
}

export interface StarCalendarDayEntry {
  gameDay: string;
  count: number;
  autoCount: number;
  manualCount: number;
  lastRegion: string | null;
  lastDetectedAt: string | null;
}

export interface StarMapMarker {
  id: number;
  uid: string;
  gameDay: string;
  region: string;
  x: number;
  y: number;
  score: number;
  routeId: string;
  routeName: string;
  detectedAt: string;
  evidencePath?: string;
}

export interface StarSnapshotDirInfo {
  path: string;
  defaultPath: string;
  isCustom: boolean;
}

export interface StarCalendarSnapshot {
  id: number;
  uid: string;
  gameDay: string;
  region: string;
  markerCount: number;
  filePath: string;
  routeName: string;
  createdAt: string;
}

export type AppLogLevel = "info" | "warn" | "error";
export type AppLogCategory =
  | "window"
  | "map"
  | "gacha"
  | "kibo"
  | "stamina"
  | "monitor"
  | "autotask"
  | "system";

export interface AppLogEntry {
  id: number;
  timestamp: string;
  level: AppLogLevel;
  category: AppLogCategory;
  message: string;
}

export interface GameWindowInfo {
  hwnd: number;
  title: string;
  processName: string;
  pid: number;
  width: number;
  height: number;
  isMinimized: boolean;
  isRecommended: boolean;
}

export interface WindowStatusSnapshot {
  bound: boolean;
  hwnd: number | null;
  title: string | null;
  processName: string | null;
  width: number;
  height: number;
  isAlive: boolean;
  isMinimized: boolean;
}

export interface AppSettings {
  theme: "dark" | "light";
  alwaysOnTop: boolean;
  windowOpacity: number;
  clickThrough: boolean;
  lowPowerMode: boolean;
  closeToTray: boolean;
  rememberCloseChoice: boolean;
  /** 启动 APtools 时自动检查本体更新（静默，有新版本才提示） */
  autoCheckUpdate: boolean;
  updateChannel: "stable" | "beta";
  /** auto = CNB → GitHub 自动容灾；custom 使用 giteeMirrorUrl 作为清单直链 */
  updateMirror: "auto" | "github" | "cnb" | "custom" | "gitee";
  giteeMirrorUrl: string;
  captureBackend: "wgc" | "gdi";
  starMonitorThreshold: number;
  starMonitorCooldownSec: number;
  alarmVolume: number;
  quietHoursEnabled: boolean;
  quietHoursStart: string;
  quietHoursEnd: string;
  hotkeyOverlay: string;
  hotkeyFollow: string;
  hotkeyEmergencyStop: string;
  customLauncherPath?: string;
  activeUid: string;
}

export interface AccountProfileSummary {
  uid: string;
  label: string;
  isActive: boolean;
  kiboCount: number;
  gachaCount: number;
  starCount: number;
  staminaValue: number | null;
  updatedAt: string;
}

export interface AlarmRule {
  id: string;
  name: string;
  category: "stamina" | "star_monitor" | "schedule";
  enabled: boolean;
  triggerValue: string;
  soundFile: string;
  repeatCount: number;
  volume: number;
}

export interface StarMonitorState {
  enabled: boolean;
  alertActive: boolean;
  todayCount: number;
  lastDetectedAt: string | null;
  lastConfidence: number | null;
  lastRegion: string | null;
}

export interface UpdateCheckResult {
  currentVersion: string;
  latestVersion: string;
  hasUpdate: boolean;
  source: string;
  dataPackVersion: string;
  checkedAt: string;
  notes: string;
  channel: string;
  downloadUrl: string;
  downloadSize: number;
  sha256: string;
  publishedAt: string;
  minVersion: string;
  /** 是否提供从当前版本出发的增量补丁 */
  patchAvailable: boolean;
  patchFromVersion: string;
  patchUrl: string;
  patchSize: number;
  patchSha256: string;
}

export interface UpdateDownloadResult {
  path: string;
  bytes: number;
  sha256: string;
  verified: boolean;
}

export interface UpdateDownloadProgress {
  downloaded: number;
  total: number;
  percent: number;
}
