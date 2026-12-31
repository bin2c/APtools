export interface StaminaProfile {
  currentValue: number;
  maxValue: number;
  regenSeconds: number;
  anchorUtcMs: number;
  alertThreshold: number;
  leadMinutes: number;
  alertEnabled: boolean;
}

export interface StaminaSyncStatus {
  running: boolean;
  state: "idle" | "waiting" | "watching" | "calibrated" | "error" | string;
  message: string;
  captureMode: string;
  lastDetectedValue: number | null;
  maxValue: number;
  lastRawText: string | null;
  calibratedAtMs: number | null;
}

export interface WeeklyResourceSnapshot {
  weekKey: string;
  remnantRemaining: number;
  remnantTotal: number;
  blueKeystones: number;
  goldKeystones: number;
  commissionHotkey: string;
  updatedAtMs: number;
  lastNote: string;
  accountName?: string | null;
  accountLevel?: number | null;
  accountExp?: number | null;
  accountExpMax?: number | null;
  homeLevel?: number | null;
}

export interface ResourceUpdateProgress {
  step: number;
  total: number;
  message: string;
}

export interface ResourceUpdateResult {
  ok: boolean;
  message: string;
  staminaProfile: StaminaProfile;
  weeklyResources: WeeklyResourceSnapshot;
}

export interface GameEventItem {
  id: string;
  name: string;
  tag: "卡池" | "版本活动" | "限时活动";
  startIso: string; // e.g. "2026-11-26T10:00"
  endIso: string; // e.g. "2026-12-17T03:59"
  sourceLabel?: string;
}

export interface VersionScheduleData {
  currentVersionName: string;
  currentVersionStartIso: string;
  currentVersionEndIso: string;
  nextVersionName: string;
  nextVersionStartIso: string;
  events: GameEventItem[];
  fetchedAt?: string;
}

export interface ScheduleTask {
  id: string;
  title: string;
  cadence: "daily" | "weekly";
  completedPeriod: string | null;
  sortOrder: number;
}
