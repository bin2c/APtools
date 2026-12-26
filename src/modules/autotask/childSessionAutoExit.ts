/**
 * Shared child-session auto-exit preference, route timing benchmark,
 * route self-optimization summary formatting, and unified task completion report persistence.
 */

import { useEffect, useState } from "react";
import { childSessionBridge } from "@/services/childSessionBridge";
import { useAppStore } from "@/stores/useAppStore";

const AUTO_EXIT_STORAGE_KEY = "aptools_auto_exit_child_session_v1";
const ROUTE_DURATION_HISTORY_KEY = "aptools_route_run_history_v1";

type BoolListener = (val: boolean) => void;
const listeners = new Set<BoolListener>();

export function getAutoExitChildSession(): boolean {
  try {
    return localStorage.getItem(AUTO_EXIT_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function setAutoExitChildSession(enabled: boolean): void {
  try {
    localStorage.setItem(AUTO_EXIT_STORAGE_KEY, enabled ? "1" : "0");
  } catch {
    // ignore storage errors
  }
  for (const fn of listeners) {
    fn(enabled);
  }
}

export function useAutoExitChildSession(): [boolean, (enabled: boolean) => void] {
  const [enabled, setEnabled] = useState<boolean>(() => getAutoExitChildSession());
  useEffect(() => {
    const onChange: BoolListener = (next) => setEnabled(next);
    listeners.add(onChange);
    return () => {
      listeners.delete(onChange);
    };
  }, []);
  return [enabled, setAutoExitChildSession];
}

export function formatDurationZh(elapsedMs: number): string {
  const totalSec = Math.max(0, Math.round(elapsedMs / 1000));
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}小时${m}分${s}秒`;
  if (m > 0) return `${m}分${s}秒`;
  return `${s}秒`;
}

export interface RouteDurationHistoryEntry {
  lastElapsedMs: number;
  bestElapsedMs: number;
  runCount: number;
  updatedAt: string;
}

export interface RouteDurationComparison {
  previousElapsedMs: number | null;
  deltaMs: number | null; // positive = faster (shortened), negative = slower
  summaryText: string;
}

function loadRouteDurationHistory(): Record<string, RouteDurationHistoryEntry> {
  try {
    const raw = localStorage.getItem(ROUTE_DURATION_HISTORY_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Record<string, RouteDurationHistoryEntry>;
      if (parsed && typeof parsed === "object") return parsed;
    }
  } catch {
    // ignore corrupted storage
  }
  return {};
}

function saveRouteDurationHistory(map: Record<string, RouteDurationHistoryEntry>): void {
  try {
    localStorage.setItem(ROUTE_DURATION_HISTORY_KEY, JSON.stringify(map));
  } catch {
    // ignore quota errors
  }
}

/**
 * Compare current route run time against the previous completed run for the same route key.
 * Only updates stored benchmark when `recordBenchmark` is true (i.e. completed normally).
 */
export function compareAndRecordRouteDuration(
  routeKey: string,
  elapsedMs: number,
  recordBenchmark: boolean,
): RouteDurationComparison {
  const key = routeKey.trim();
  const safeMs = Math.max(1000, Math.round(elapsedMs));
  if (!key) {
    return { previousElapsedMs: null, deltaMs: null, summaryText: "" };
  }
  const history = loadRouteDurationHistory();
  const prev = history[key];
  let result: RouteDurationComparison;

  if (prev && Number.isFinite(prev.lastElapsedMs) && prev.lastElapsedMs > 0) {
    const deltaMs = prev.lastElapsedMs - safeMs;
    const prevStr = formatDurationZh(prev.lastElapsedMs);
    if (deltaMs >= 1000) {
      result = {
        previousElapsedMs: prev.lastElapsedMs,
        deltaMs,
        summaryText: `比上次缩短 ${formatDurationZh(deltaMs)}（上次 ${prevStr}）`,
      };
    } else if (deltaMs <= -1000) {
      result = {
        previousElapsedMs: prev.lastElapsedMs,
        deltaMs,
        summaryText: `比上次多用 ${formatDurationZh(-deltaMs)}（上次 ${prevStr}）`,
      };
    } else {
      result = {
        previousElapsedMs: prev.lastElapsedMs,
        deltaMs: 0,
        summaryText: `与上次基本持平（上次 ${prevStr}）`,
      };
    }
  } else {
    result = {
      previousElapsedMs: null,
      deltaMs: null,
      summaryText: "首次记录耗时基准，下次跑图将自动对比提速",
    };
  }

  if (recordBenchmark) {
    history[key] = {
      lastElapsedMs: safeMs,
      bestElapsedMs: prev?.bestElapsedMs ? Math.min(prev.bestElapsedMs, safeMs) : safeMs,
      runCount: (prev?.runCount ?? 0) + 1,
      updatedAt: new Date().toISOString(),
    };
    saveRouteDurationHistory(history);
  }

  return result;
}

export interface RouteOptimizationPatchInfo {
  routeName?: string;
  segmentPos?: number;
  entryLocal?: number;
  exitLocal?: number;
  loopsRemoved?: number;
  climbSec?: number;
  escapeCount?: number;
}

export function formatRouteOptimizationPatch(patch: RouteOptimizationPatchInfo): string {
  const segText = typeof patch.segmentPos === "number" ? `第${patch.segmentPos + 1}段` : "路线";
  const wpText =
    typeof patch.entryLocal === "number" && typeof patch.exitLocal === "number"
      ? `路点${patch.entryLocal}→${patch.exitLocal}`
      : "";
  const details: string[] = [];
  if (patch.loopsRemoved && patch.loopsRemoved > 0) {
    details.push(`消除${patch.loopsRemoved}处绕圈`);
  }
  if (patch.climbSec && patch.climbSec >= 0.45) {
    details.push(`补充预爬升${patch.climbSec.toFixed(1)}s`);
  }
  if (details.length === 0 && patch.escapeCount && patch.escapeCount > 0) {
    details.push(`优化${patch.escapeCount}次卡点脱困`);
  }
  const prefix = patch.routeName ? `${patch.routeName} ` : "";
  const detailStr = details.length > 0 ? `（${details.join("、")}）` : "（平滑绕障）";
  return `${prefix}${segText}${wpText}${detailStr}`;
}

export function formatRouteOptimizationSummary(
  patches: ReadonlyArray<RouteOptimizationPatchInfo>,
): string {
  if (!patches.length) return "本次未触发新增优化点";
  const items = patches.slice(0, 6).map(formatRouteOptimizationPatch);
  const extra = patches.length > 6 ? ` 等共 ${patches.length} 处` : "";
  return `共优化 ${patches.length} 处：${items.join("；")}${extra}`;
}

export interface TaskRunSummaryInput {
  taskName: string;
  actualRun: string;
  completedItems: string[];
  incompleteItems: string[];
  elapsedMs: number;
  durationCompareText?: string;
  routeOptimizationText?: string;
  level?: "info" | "warn" | "error";
}

export function buildTaskSummaryReport(
  input: TaskRunSummaryInput,
  sessionTag?: string,
): string {
  const durationText = formatDurationZh(input.elapsedMs);
  const timeLine = input.durationCompareText
    ? `${durationText}（${input.durationCompareText}）`
    : durationText;
  const doneText = input.completedItems.length > 0 ? input.completedItems.join("、") : "无";
  const undoneText = input.incompleteItems.length > 0 ? input.incompleteItems.join("、") : "无";
  const lines = [
    `【任务完成总结】${input.taskName}${sessionTag ? `（${sessionTag}）` : ""}`,
    `实际运行：${input.actualRun}`,
    `已完成：${doneText}`,
    `未完成：${undoneText}`,
    `总用时：${timeLine}`,
  ];
  if (input.routeOptimizationText) {
    lines.push(`路线优化：${input.routeOptimizationText}`);
  }
  return lines.join(" | ");
}

export interface FinalizeTaskResult {
  summaryText: string;
  inChildSession: boolean;
  loggedOff: boolean;
  exitMessage?: string;
}

export async function finalizeTaskRunAndMaybeExitChildSession(
  input: TaskRunSummaryInput & {
    autoExitChildSession: boolean;
    allowExit?: boolean;
  },
): Promise<FinalizeTaskResult> {
  let inChildSession = false;
  let sessionId = 0;
  try {
    const st = await childSessionBridge.getStatus();
    inChildSession = Boolean(st.runningInChildSession);
    sessionId = st.currentSessionId || st.activeChildSessionId || 0;
  } catch {
    // non-tauri preview or query failure
  }

  const sessionTag = inChildSession && sessionId > 0 ? `子会话 #${sessionId}` : undefined;
  const summaryText = buildTaskSummaryReport(input, sessionTag);
  const logLevel = input.level ?? (input.incompleteItems.length > 0 ? "warn" : "info");

  if (inChildSession) {
    // 后台子会话内运行的任务：总结报告写入后台子会话日志（供主桌面「后台子会话 → 子会话日志」查看）
    try {
      await childSessionBridge.appendLog(summaryText, logLevel, "总结报告");
    } catch {
      // ignore if child session helper unavailable
    }
  } else {
    // 主桌面运行的任务：总结报告写入首页与侧边栏「运行日志」，不串进子会话日志
    useAppStore.getState().appendLog("autotask", summaryText, logLevel);
  }

  if (input.autoExitChildSession && input.allowExit !== false) {
    try {
      const exitRes = await childSessionBridge.exitIfInChildSession();
      if (exitRes.inChildSession && exitRes.loggedOff) {
        useAppStore.getState().appendLog("autotask", exitRes.message, "info");
        useAppStore.getState().notify(exitRes.message);
        return {
          summaryText,
          inChildSession: true,
          loggedOff: true,
          exitMessage: exitRes.message,
        };
      }
      return {
        summaryText,
        inChildSession: exitRes.inChildSession,
        loggedOff: false,
        exitMessage: exitRes.message,
      };
    } catch (err) {
      const errMsg = `自动退出子会话失败：${String(err)}`;
      useAppStore.getState().appendLog("autotask", errMsg, "error");
      return {
        summaryText,
        inChildSession,
        loggedOff: false,
        exitMessage: errMsg,
      };
    }
  }

  return {
    summaryText,
    inChildSession,
    loggedOff: false,
  };
}
