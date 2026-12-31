import { invoke } from "@tauri-apps/api/core";
import { isTauriRuntime } from "./nativeBridge";

export interface ChildSessionStatus {
  osLabel: string;
  edition: string;
  supportedEdition: boolean;
  isAdmin: boolean;
  childSessionsEnabled: boolean;
  mstscaxAvailable: boolean;
  cscAvailable: boolean;
  activeChildSessionId: number;
  currentSessionId?: number;
  runningInChildSession?: boolean;
  hostRunning: boolean;
  connected: boolean;
  hostPid: number;
  hostHwnd: number;
  width: number;
  height: number;
  pip: boolean;
  topmost: boolean;
  readonly: boolean;
  fullscreen: boolean;
  background?: boolean;
  aptoolsRunningInChild: boolean;
  state: string;
  error: string;
}

export interface ChildSessionDiagCheck {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
  fixable: boolean;
}

export interface ChildSessionAccountInfo {
  username: string;
  domain: string;
  accountType: "microsoft" | "azuread" | "domain" | "local" | string;
  accountLabel: string;
  loginHint: string;
  blankPasswordRestricted: boolean;
  passwordlessHelloOnly?: boolean;
  savedLocalhostCred?: boolean;
}

export interface ChildSessionDiagReport {
  ok: boolean;
  passed: number;
  total: number;
  fixableCount: number;
  checks: ChildSessionDiagCheck[];
  status: ChildSessionStatus;
  repairedActions: string[];
  rebootRecommended?: boolean;
  rebootReasons?: string[];
  accountInfo?: ChildSessionAccountInfo | null;
}

export interface ChildSessionLogEntry {
  ts: number;
  time: string;
  source: string;
  level: string;
  message: string;
}

export interface ChildSessionExitResult {
  loggedOff: boolean;
  inChildSession: boolean;
  sessionId: number;
  message: string;
}

export interface ChildSessionLogFeed {
  sessionId: number;
  hostRunning: boolean;
  connected: boolean;
  gameRunningInChild: boolean;
  aptoolsRunningInChild: boolean;
  activePythonWorkers: number;
  lastActivitySecondsAgo: number;
  entries: ChildSessionLogEntry[];
}

export type ChildSessionCommand =
  | "focus"
  | "pip"
  | "pip_on"
  | "pip_off"
  | "topmost"
  | "topmost_on"
  | "topmost_off"
  | "readonly"
  | "readonly_on"
  | "readonly_off"
  | "fullscreen"
  | "fullscreen_on"
  | "fullscreen_off"
  | "background"
  | "background_on"
  | "background_off"
  | "show_cursor"
  | "stop_tasks"
  | "pop_aptools"
  | "logoff"
  | "stop";

const PREVIEW_STATUS: ChildSessionStatus = {
  osLabel: "Windows 11",
  edition: "Professional",
  supportedEdition: true,
  isAdmin: false,
  childSessionsEnabled: true,
  mstscaxAvailable: true,
  cscAvailable: true,
  activeChildSessionId: 0,
  hostRunning: false,
  connected: false,
  hostPid: 0,
  hostHwnd: 0,
  width: 1920,
  height: 1080,
  pip: false,
  topmost: false,
  readonly: false,
  fullscreen: false,
  background: false,
  aptoolsRunningInChild: false,
  state: "未启动",
  error: "",
};

const PREVIEW_DIAG: ChildSessionDiagReport = {
  ok: true,
  passed: 9,
  total: 9,
  fixableCount: 0,
  checks: [
    { id: "edition", label: "系统版本", ok: true, detail: "Professional", fixable: false },
    { id: "admin", label: "管理员权限", ok: true, detail: "已提权", fixable: false },
    { id: "child_enabled", label: "子会话权限", ok: true, detail: "已启用", fixable: false },
    { id: "rdp_policy", label: "RDP 通道监听", ok: true, detail: "已开启", fixable: false },
    { id: "hw_gpu", label: "远程桌面硬件 GPU", ok: true, detail: "已启用（硬件加速）", fixable: false },
    { id: "termservice", label: "远程桌面服务", ok: true, detail: "运行中", fixable: false },
    { id: "schedule", label: "计划任务服务", ok: true, detail: "运行中", fixable: false },
    { id: "rdp_components", label: "RDP 与宿主组件", ok: true, detail: "就绪", fixable: false },
    { id: "rdp_wrapper", label: "RDP 冲突检测", ok: true, detail: "无冲突", fixable: false },
  ],
  status: PREVIEW_STATUS,
  repairedActions: [],
  rebootRecommended: false,
  rebootReasons: [],
  accountInfo: {
    username: "admin",
    domain: "DESKTOP",
    accountType: "local",
    accountLabel: "本地账户",
    loginHint: "admin",
    blankPasswordRestricted: true,
  },
};

const PREVIEW_LOGS: ChildSessionLogFeed = {
  sessionId: 0,
  hostRunning: false,
  connected: false,
  gameRunningInChild: false,
  aptoolsRunningInChild: false,
  activePythonWorkers: 0,
  lastActivitySecondsAgo: -1,
  entries: [],
};

export const childSessionBridge = {
  async getStatus(): Promise<ChildSessionStatus> {
    if (!isTauriRuntime()) return PREVIEW_STATUS;
    return invoke<ChildSessionStatus>("child_session_status");
  },

  async diagnose(): Promise<ChildSessionDiagReport> {
    if (!isTauriRuntime()) return PREVIEW_DIAG;
    return invoke<ChildSessionDiagReport>("child_session_diagnose");
  },

  async repair(): Promise<ChildSessionDiagReport> {
    if (!isTauriRuntime()) return PREVIEW_DIAG;
    return invoke<ChildSessionDiagReport>("child_session_repair");
  },

  async restoreDefaults(): Promise<ChildSessionDiagReport> {
    if (!isTauriRuntime()) {
      return {
        ...PREVIEW_DIAG,
        repairedActions: ["预览模式已模拟恢复子会话默认设置"],
      };
    }
    return invoke<ChildSessionDiagReport>("child_session_restore_defaults");
  },

  async getLogs(limit = 80): Promise<ChildSessionLogFeed> {
    if (!isTauriRuntime()) return PREVIEW_LOGS;
    return invoke<ChildSessionLogFeed>("child_session_logs", { limit });
  },

  async enable(): Promise<ChildSessionStatus> {
    if (!isTauriRuntime()) return { ...PREVIEW_STATUS, childSessionsEnabled: true };
    return invoke<ChildSessionStatus>("child_session_enable");
  },

  async start(
    width = 1920,
    height = 1080,
    autoLaunchAptools = true,
    muteAudio = true,
  ): Promise<ChildSessionStatus> {
    if (!isTauriRuntime()) {
      return {
        ...PREVIEW_STATUS,
        hostRunning: true,
        connected: true,
        activeChildSessionId: 2,
        width,
        height,
        aptoolsRunningInChild: autoLaunchAptools,
        state: "运行中",
      };
    }
    return invoke<ChildSessionStatus>("child_session_start", {
      width,
      height,
      autoLaunchAptools,
      muteAudio,
    });
  },

  async stop(): Promise<ChildSessionStatus> {
    if (!isTauriRuntime()) return PREVIEW_STATUS;
    return invoke<ChildSessionStatus>("child_session_stop");
  },

  async sendCommand(command: ChildSessionCommand): Promise<ChildSessionStatus> {
    if (!isTauriRuntime()) return PREVIEW_STATUS;
    return invoke<ChildSessionStatus>("child_session_command", { command });
  },

  async launchApp(
    kind: "game" | "aptools" | "custom",
    customExe?: string,
  ): Promise<ChildSessionStatus> {
    if (!isTauriRuntime()) return PREVIEW_STATUS;
    return invoke<ChildSessionStatus>("child_session_launch_app", { kind, customExe });
  },

  async appendLog(
    message: string,
    level: "info" | "warn" | "error" = "info",
    source = "总结报告",
  ): Promise<void> {
    if (!isTauriRuntime()) return;
    await invoke<void>("child_session_append_log", { message, level, source });
  },

  async exitIfInChildSession(): Promise<ChildSessionExitResult> {
    if (!isTauriRuntime()) {
      return {
        loggedOff: false,
        inChildSession: false,
        sessionId: 0,
        message: "预览模式不支持退出子会话",
      };
    }
    return invoke<ChildSessionExitResult>("child_session_exit_if_child");
  },

  async setBlankPasswordPolicy(allow: boolean): Promise<ChildSessionDiagReport> {
    if (!isTauriRuntime()) {
      return {
        ...PREVIEW_DIAG,
        accountInfo: PREVIEW_DIAG.accountInfo
          ? { ...PREVIEW_DIAG.accountInfo, blankPasswordRestricted: !allow }
          : null,
        repairedActions: [
          allow ? "已允许无密码本地账户连接子会话" : "已恢复禁止无密码远程登录安全策略",
        ],
      };
    }
    return invoke<ChildSessionDiagReport>("child_session_set_blank_password", { allow });
  },

  async clearSavedCredentials(): Promise<ChildSessionDiagReport> {
    if (!isTauriRuntime()) {
      return { ...PREVIEW_DIAG, repairedActions: ["预览模式已模拟清除旧凭据"] };
    }
    return invoke<ChildSessionDiagReport>("child_session_clear_credentials");
  },

  async primeMsaPasswordCache(): Promise<ChildSessionDiagReport> {
    if (!isTauriRuntime()) {
      return { ...PREVIEW_DIAG, repairedActions: ["预览模式已模拟同步微软密码缓存"] };
    }
    return invoke<ChildSessionDiagReport>("child_session_prime_msa_cache");
  },

  async openWindowsSettings(page: "signin" | "activation" | "rdp"): Promise<void> {
    if (!isTauriRuntime()) return;
    await invoke<void>("child_session_open_settings", { page });
  },

  async rebootSystem(): Promise<void> {
    if (!isTauriRuntime()) return;
    await invoke<void>("child_session_reboot");
  },
};
