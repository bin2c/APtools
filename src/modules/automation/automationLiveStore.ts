import { useSyncExternalStore } from "react";
import type { RouteWaypoint } from "@/types/automation";
import type { LiveLogEntry, LiveTelemetry } from "./TaskConfigPanel";
import type { RouteOptimizationPatchInfo } from "../autotask/childSessionAutoExit";

export type LogTabBucket = "route" | "shiny" | "chest";

export interface RunSessionMeta {
  task: LogTabBucket;
  routeId: string;
  displayName: string;
  plannedRounds: number;
  totalWaypoints: number;
  startedAt: number;
  lastProgress: string;
  roundsCompleted: number;
  shinyFound: boolean;
  collectedChests: number;
  collectedEggs: number;
  optPatches: RouteOptimizationPatchInfo[];
  finalized: boolean;
}

export interface AutomationLiveSnapshot {
  logs: Record<LogTabBucket, LiveLogEntry[]>;
  telemetry: Record<LogTabBucket, LiveTelemetry>;
  pose: Record<LogTabBucket, RouteWaypoint | null>;
}

const DEFAULT_TELEMETRY: LiveTelemetry = {
  coord: "待定位",
  teleport: "未指定",
  moveMode: "待检测",
  progress: "-",
  startedAtMs: null,
  endedAtMs: null,
  collectedCount: null,
  collectedLabel: null,
};

let snapshot: AutomationLiveSnapshot = {
  logs: { route: [], shiny: [], chest: [] },
  telemetry: {
    route: { ...DEFAULT_TELEMETRY },
    shiny: { ...DEFAULT_TELEMETRY },
    chest: { ...DEFAULT_TELEMETRY, collectedCount: 0, collectedLabel: "宝箱" },
  },
  pose: { route: null, shiny: null, chest: null },
};

let logSeq = 1;
const roundByTab: Record<LogTabBucket, number> = { route: 0, shiny: 0, chest: 0 };
const runMetaBySession: Record<string, RunSessionMeta> = {};
const listeners = new Set<() => void>();

function notifyListeners(): void {
  for (const fn of listeners) fn();
}

export function subscribeAutomationLive(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getAutomationLiveSnapshot(): AutomationLiveSnapshot {
  return snapshot;
}

export function useAutomationLiveSnapshot(): AutomationLiveSnapshot {
  return useSyncExternalStore(subscribeAutomationLive, getAutomationLiveSnapshot);
}

export function getRunMeta(sessionId: string | undefined): RunSessionMeta | undefined {
  if (!sessionId) return undefined;
  return runMetaBySession[sessionId];
}

export function setRunMeta(sessionId: string, meta: RunSessionMeta): void {
  runMetaBySession[sessionId] = meta;
}

export function setTabRound(bucket: LogTabBucket, round: number): void {
  roundByTab[bucket] = round;
}

export function getTabRound(bucket: LogTabBucket): number {
  return roundByTab[bucket] ?? 0;
}

export function inferBucketFromMessage(
  sessionId: string | undefined,
  msgObj: Record<string, unknown>,
  fallback: LogTabBucket = "route",
): LogTabBucket {
  const meta = getRunMeta(sessionId);
  if (meta) return meta.task;
  const routeId = String(msgObj.routeId ?? "").trim();
  const routeName = String(msgObj.routeName ?? "").trim();
  const message = String(msgObj.message ?? "");
  const taskHint = String(msgObj.task ?? "").trim();
  if (
    routeId.startsWith("chest_")
    || routeName.includes("宝箱")
    || typeof msgObj.chestsOpened === "number"
    || message.includes("宝箱")
  ) {
    return "chest";
  }
  if (taskHint.includes("shiny") || routeId.includes("shiny")) {
    return "shiny";
  }
  return fallback;
}

export function pushAutomationLiveLog(
  text: string,
  level: "info" | "warn" | "error" = "info",
  bucket: LogTabBucket = "route",
  dedupeKey?: string,
): void {
  let formatted = text;
  const curRound = roundByTab[bucket] ?? 0;
  if ((bucket === "shiny" || bucket === "route") && curRound > 0 && !/^(?:【)?第\s*\d+(?:\/\d+)?\s*轮/.test(formatted)) {
    formatted = `第 ${curRound} 轮 · ${formatted}`;
  }
  const prevList = snapshot.logs[bucket];
  if (dedupeKey && prevList.length > 0) {
    const tail = prevList[prevList.length - 1];
    if (tail && tail.text === formatted) return;
  }
  const now = new Date();
  const hh = String(now.getHours()).padStart(2, "0");
  const mm = String(now.getMinutes()).padStart(2, "0");
  const ss = String(now.getSeconds()).padStart(2, "0");
  const entry: LiveLogEntry = {
    id: logSeq++,
    time: `${hh}:${mm}:${ss}`,
    level,
    text: formatted,
  };
  snapshot = {
    ...snapshot,
    logs: {
      ...snapshot.logs,
      [bucket]: [...prevList.slice(-1999), entry],
    },
  };
  notifyListeners();
}

export function clearAutomationLiveLogs(bucket: LogTabBucket): void {
  snapshot = {
    ...snapshot,
    logs: {
      ...snapshot.logs,
      [bucket]: [],
    },
  };
  notifyListeners();
}

export function updateAutomationTelemetry(
  bucket: LogTabBucket,
  updater: (prev: LiveTelemetry) => LiveTelemetry,
): void {
  snapshot = {
    ...snapshot,
    telemetry: {
      ...snapshot.telemetry,
      [bucket]: updater(snapshot.telemetry[bucket]),
    },
  };
  notifyListeners();
}

export function updateAutomationPose(bucket: LogTabBucket, next: RouteWaypoint | null): void {
  snapshot = {
    ...snapshot,
    pose: {
      ...snapshot.pose,
      [bucket]: next,
    },
  };
  notifyListeners();
}
