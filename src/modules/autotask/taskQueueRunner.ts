/** Singleton sequential task-queue runner (persists across tab navigation inside AutoTaskView). */

import { connectedChild, receiveQueue, sendQueue, type ChildJob } from "./childQueueStart";
import { isTauriRuntime } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";
import { invoke } from "@tauri-apps/api/core";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { automationBridge } from "@/services/automationBridge";
import { loadKiboCatalog } from "@/services/wikiData";
import { loadSavedBossQueueConfig, mapBossCatalog, mapBossQueue, resolveActiveBossQueue } from "@/utils/bossQueue";
import { combatSlots, buildMapBossPayload, loadAutoCombatConfig, loadBossCombatConfig, loadShinyCombatConfig, resolveEffectiveBossCombat, resolveEffectiveShinyCombat } from "./autoCombatConfig";
import {
  compareAndRecordRouteDuration,
  finalizeTaskRunAndMaybeExitChildSession,
  formatDurationZh,
  formatRouteOptimizationSummary,
  type RouteOptimizationPatchInfo,
} from "./childSessionAutoExit";
import {
  QUEUE_MODULE_MAP,
  describeQueueItemSummary,
  evaluateSchedule,
  formatCountdown,
  loadTaskQueueConfig,
  saveTaskQueueConfig,
  type TaskQueueConfig,
  type TaskQueueItem,
} from "./taskQueueConfig";

export interface QueueLogEntry {
  id: number;
  time: string;
  level: "info" | "warn" | "error" | "ok";
  text: string;
}

export interface QueueRunReport {
  id: string;
  startedAt: string;
  endedAt: string;
  elapsedText: string;
  status: "finished" | "shiny_paused" | "stopped" | "partial_error";
  plannedCount: number;
  executedCount: number;
  completedCount: number;
  steps: string[];
  incompleteItems: string[];
  summaryText: string;
  /** Complete per-run queue log lines captured from start to end of this run */
  runLogs?: QueueLogEntry[];
}

const QUEUE_LOGS_STORAGE_KEY = "aptools_queue_logs_v1";
const QUEUE_REPORTS_STORAGE_KEY = "aptools_queue_run_reports_v1";
const queueReportListeners = new Set<() => void>();

export function loadQueueRunReports(): QueueRunReport[] {
  try {
    if (typeof window === "undefined") return [];
    const raw = window.localStorage.getItem(QUEUE_REPORTS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as QueueRunReport[]) : [];
  } catch {
    return [];
  }
}

export function subscribeQueueRunReports(fn: () => void): () => void {
  queueReportListeners.add(fn);
  return () => queueReportListeners.delete(fn);
}

function saveQueueRunReport(report: QueueRunReport): void {
  try {
    if (typeof window === "undefined") return;
    const prev = loadQueueRunReports();
    const next = [report, ...prev].slice(0, 30);
    window.localStorage.setItem(QUEUE_REPORTS_STORAGE_KEY, JSON.stringify(next));
    for (const fn of queueReportListeners) fn();
  } catch {
    // ignore storage errors
  }
}

function loadPersistedQueueLogs(): QueueLogEntry[] {
  try {
    if (typeof window === "undefined") return [];
    const raw = window.localStorage.getItem(QUEUE_LOGS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as QueueLogEntry[]).slice(-300) : [];
  } catch {
    return [];
  }
}

function formatDateTimeShort(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export interface QueueShinyPauseState {
  sessionId?: string;
  round: number;
  waypoint: number;
  reason?: string;
  nextItemIndex?: number;
  remainingCount?: number;
  queuePaused?: boolean;
}

export interface TaskQueueRunnerState {
  remoteConfig?: TaskQueueConfig;
  inChild: boolean;
  childStage: string;
  shinyPause?: QueueShinyPauseState;
  running: boolean;
  currentUid: string | null;
  currentLabel: string;
  completedCount: number;
  totalCount: number;
  shutdownScheduled: boolean;
  scheduleActive: boolean;
  scheduleNextText: string;
  logs: QueueLogEntry[];
}

type Listener = (state: TaskQueueRunnerState) => void;

class TaskQueueRunner {
  private pausedQueueContext: {
    config: TaskQueueConfig;
    job?: ChildJob;
    nextIndex: number;
  } | null = null;
  private state: TaskQueueRunnerState = {
    inChild: false,
    childStage: "",
    running: false,
    currentUid: null,
    currentLabel: "",
    completedCount: 0,
    totalCount: 0,
    shutdownScheduled: false,
    scheduleActive: false,
    scheduleNextText: "",
    logs: loadPersistedQueueLogs(),
  };
  private listeners = new Set<Listener>();
  private abortRequested = false;
  private logSeq = loadPersistedQueueLogs().reduce((m, e) => Math.max(m, e.id || 0), 0) + 1;
  private currentRunLogs: QueueLogEntry[] = [];
  private schedulerTimer: number | null = null;

  private childAbort?: AbortController;
  private listening = false;

  private showStage = (childStage: string) => {
    if (this.state.childStage === childStage) return;
    this.emit({ childStage });
    if (childStage) this.pushLog(childStage);
  };

  async listenForChildQueue() {
    if (!isTauriRuntime() || this.listening) return;
    this.listening = true;
    if (!await invoke<boolean>("child_queue_role")) return;
    this.emit({ inChild: true });
    const poll = async () => {
      try {
        await receiveQueue(() => this.state.running, this.showStage, (job) => {
          void this.start(job.config, job);
        });
      } catch (err) {
        this.pushLog(String(err), "error");
      } finally {
        window.setTimeout(poll, 1500);
      }
    };
    await poll();
  }

  cancelChildStart() {
    this.childAbort?.abort();
  }

  async startInChild(config: TaskQueueConfig, expectedSid?: number) {
    if (this.state.running || this.state.inChild || this.childAbort || !config.items.some((i) => i.enabled)) return;
    this.childAbort = new AbortController();
    try {
      const text = await sendQueue(config, this.showStage, this.childAbort.signal, expectedSid);
      this.pushLog(text, "ok");
      useAppStore.getState().notify(text);
    } catch (err) {
      this.pushLog(String(err), "warn");
      useAppStore.getState().notify(String(err));
    } finally {
      this.childAbort = undefined;
      this.showStage("");
    }
  }

  startScheduler() {
    if (typeof window === "undefined" || this.schedulerTimer !== null) return;
    this.tickSchedule();
    this.schedulerTimer = window.setInterval(() => this.tickSchedule(), 10_000);
  }

  refreshScheduleStatus() {
    this.tickSchedule();
  }

  private tickSchedule() {
    const cfg = loadTaskQueueConfig();
    if (!cfg.scheduleEnabled || !cfg.items.some((item) => item.enabled)) {
      if (this.state.scheduleActive || this.state.scheduleNextText) {
        this.emit({ scheduleActive: false, scheduleNextText: "" });
      }
      return;
    }
    const now = new Date();
    const res = evaluateSchedule(cfg.scheduleTime, now, cfg.scheduleLastTriggeredDate);
    if (res.shouldTriggerNow && !this.state.running && !this.state.childStage) {
      const updated: TaskQueueConfig = {
        ...cfg,
        scheduleLastTriggeredDate: res.todayKey,
        scheduleEnabled: cfg.scheduleDaily ? cfg.scheduleEnabled : false,
      };
      saveTaskQueueConfig(updated);
      this.pushLog(`⏰ 到达定时触发时间 ${cfg.scheduleTime}，自动启动任务队列…`, "info");
      void this.start(updated);
      const next = evaluateSchedule(updated.scheduleTime, now, updated.scheduleLastTriggeredDate);
      this.emit({
        scheduleActive: updated.scheduleEnabled,
        scheduleNextText: updated.scheduleEnabled
          ? `${updated.scheduleTime}（剩余 ${formatCountdown(next.nextRunAt, now)}）`
          : "",
      });
      return;
    }
    const nextText = `${cfg.scheduleTime}（剩余 ${formatCountdown(res.nextRunAt, now)}）`;
    if (!this.state.scheduleActive || this.state.scheduleNextText !== nextText) {
      this.emit({ scheduleActive: true, scheduleNextText: nextText });
    }
  }

  getState(): TaskQueueRunnerState {
    return this.state;
  }

  subscribe(fn: Listener): () => void {
    this.listeners.add(fn);
    fn(this.state);
    return () => {
      this.listeners.delete(fn);
    };
  }

  private emit(patch: Partial<TaskQueueRunnerState>) {
    this.state = { ...this.state, ...patch };
    for (const fn of this.listeners) {
      fn(this.state);
    }
  }

  private pushLog(text: string, level: QueueLogEntry["level"] = "info") {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    const entry: QueueLogEntry = { id: this.logSeq++, time: `${hh}:${mm}:${ss}`, level, text };
    if (this.state.running) {
      this.currentRunLogs.push(entry);
    }
    const nextLogs = [...this.state.logs.slice(-1999), entry];
    this.emit({ logs: nextLogs });
    try {
      if (typeof window !== "undefined") {
        window.localStorage.setItem(QUEUE_LOGS_STORAGE_KEY, JSON.stringify(nextLogs.slice(-600)));
      }
    } catch {
      // ignore storage errors
    }
    const appLevel = level === "error" ? "error" : level === "warn" ? "warn" : "info";
    useAppStore.getState().appendLog("autotask", `[任务队列] ${text}`, appLevel);
  }

  clearLogs() {
    this.emit({ logs: [] });
    try {
      if (typeof window !== "undefined") {
        window.localStorage.removeItem(QUEUE_LOGS_STORAGE_KEY);
      }
    } catch {
      // ignore
    }
  }

  async resumeShiny() {
    const pause = this.state.shinyPause;
    if (!pause) return;
    if (pause.queuePaused) {
      const ctx = this.pausedQueueContext;
      this.pausedQueueContext = null;
      this.emit({ shinyPause: undefined });
      if (!ctx) return;
      const enabledCount = ctx.config.items.filter(
        (i) => i.enabled && Object.hasOwn(QUEUE_MODULE_MAP, i.moduleId),
      ).length;
      if (ctx.nextIndex >= enabledCount) {
        this.pushLog("星彩已确认处理完成，队列剩余项已全部结束。", "ok");
        return;
      }
      this.pushLog(`已手动继续队列，从第 ${ctx.nextIndex + 1}/${enabledCount} 项断点续跑…`, "info");
      void this.start(ctx.config, ctx.job, ctx.nextIndex);
      return;
    }
    if (this.abortRequested || !pause.sessionId) return;
    try {
      await automationBridge.resume(pause.sessionId);
      this.pushLog("已请求从当前刷闪断点继续，等待游戏恢复前台。");
    } catch (err) {
      this.pushLog("继续失败，队列仍保持暂停 " + String(err), "error");
    }
  }

  dismissShinyPause() {
    this.pausedQueueContext = null;
    this.emit({ shinyPause: undefined });
    this.pushLog("已手动结束暂停的队列断点。", "warn");
  }

  async stop() {
    if (!this.state.running) return;
    this.abortRequested = true;
    this.pushLog("收到停止指令，正在停止当前运行模块…", "warn");
    try {
      await autoTaskBridge.emergencyStop();
    } catch {
      // ignore
    }
    try {
      await automationBridge.emergencyStop();
    } catch {
      // ignore
    }
  }

  async sendTestNotification(config: TaskQueueConfig): Promise<string> {
    return invoke<string>("send_queue_notification", {
      channel: config.notifyChannel,
      target: config.notifyTarget,
      title: "APtools 任务队列测试通知",
      content: "这是一条来自 APtools 自动任务队列的测试消息，通知通道配置正常。",
    });
  }

  async cancelShutdown(): Promise<string> {
    const res = await invoke<string>("execute_post_queue_action", { action: "cancel_shutdown" });
    this.emit({ shutdownScheduled: false });
    this.pushLog(res, "info");
    return res;
  }

  async start(config: TaskQueueConfig, job?: ChildJob, startIndex = 0) {
    if (this.state.childStage && !job) return;
    if (this.state.running) return;
    const enabledItems = config.items.filter((i) => i.enabled && Object.hasOwn(QUEUE_MODULE_MAP, i.moduleId));
    if (enabledItems.length === 0) {
      this.pushLog("队列中没有已启用的模块，请先添加并勾选至少一个模块。", "warn");
      return;
    }

    if (!job && !this.state.inChild && isTauriRuntime()) {
      try {
        const sid = await connectedChild();
        if (sid) return this.startInChild(config, sid);
      } catch (err) {
        this.pushLog(String(err), "warn");
        useAppStore.getState().notify(String(err));
        return;
      }
      if (this.state.running || this.childAbort) return;
    }
    const safeStart = Math.max(0, Math.min(startIndex, enabledItems.length));
    this.abortRequested = false;
    this.pausedQueueContext = null;
    this.currentRunLogs = [];
    const startedAt = Date.now();
    this.emit({
      remoteConfig: job?.config,
      shinyPause: undefined,
      running: true,
      currentUid: null,
      currentLabel: "",
      completedCount: safeStart,
      totalCount: enabledItems.length,
    });
    this.pushLog(
      safeStart > 0
        ? `从断点继续任务队列（第 ${safeStart + 1}/${enabledItems.length} 项起）。`
        : `开始执行任务队列，共 ${enabledItems.length} 个模块。`,
      "info",
    );

    const stepSummaries: string[] = [];
    const completedNames: string[] = [];
    const incompleteItems: string[] = [];
    const routePatches: RouteOptimizationPatchInfo[] = [];
    const routeCompareNotes: string[] = [];
    let executed = 0;
    let completed = safeStart;
    let pausedForShiny: QueueShinyPauseState | null = null;
    const shinySignalBox: {
      current: { round: number; waypoint: number; message: string } | null;
    } = { current: null };
    const activeSessionCollectCounts: Record<string, { chests: number; eggs: number }> = {};

    // Subscribe to automation events (route self-optimization + shiny discovery alert + collection counts)
    let unsubAuto: (() => void) | null = null;
    try {
      unsubAuto = await automationBridge.subscribe((payload) => {
        if (payload.type !== "message" || !payload.message) return;
        const msg = payload.message as Record<string, unknown>;
        const messageType = payload.messageType ?? "";
        const kind = typeof msg.kind === "string" ? msg.kind : "";
        const ev = String(msg.ev ?? "");
        if (payload.sessionId) {
          const bucket = (activeSessionCollectCounts[payload.sessionId] ??= { chests: 0, eggs: 0 });
          if (typeof msg.chestsOpened === "number" && msg.chestsOpened > bucket.chests) {
            bucket.chests = msg.chestsOpened;
          }
          if (typeof msg.eggsPicked === "number" && msg.eggsPicked > bucket.eggs) {
            bucket.eggs = msg.eggsPicked;
          }
        }
        if (
          (messageType === "alert" && (kind === "shiny_found" || kind === "shiny")) ||
          ev === "shiny_found" ||
          msg.shinyFound === true
        ) {
          shinySignalBox.current = {
            round: typeof msg.round === "number" ? msg.round : 1,
            waypoint: typeof msg.waypoint === "number" ? msg.waypoint + 1 : 0,
            message: String(msg.message ?? "发现星彩，已暂停整个队列并保留断点"),
          };
        }
        if (ev === "route_optimized") {
          const rname = String(msg.routeName ?? "");
          const patches = Array.isArray(msg.patches) ? msg.patches : [];
          for (const raw of patches) {
            if (raw && typeof raw === "object") {
              const p = raw as Record<string, unknown>;
              routePatches.push({
                routeName: rname || undefined,
                segmentPos: typeof p.segmentPos === "number" ? p.segmentPos : undefined,
                entryLocal: typeof p.entryLocal === "number" ? p.entryLocal : undefined,
                exitLocal: typeof p.exitLocal === "number" ? p.exitLocal : undefined,
                loopsRemoved: typeof p.loopsRemoved === "number" ? p.loopsRemoved : undefined,
                climbSec: typeof p.climbSec === "number" ? p.climbSec : undefined,
                escapeCount: typeof p.escapeCount === "number" ? p.escapeCount : undefined,
              });
            }
          }
          if (typeof msg.message === "string" && msg.message) {
            this.pushLog(`✨ ${msg.message}`, "ok");
          }
        }
      });
    } catch {
      // ignore if bridge unavailable
    }

    try {
      for (let i = safeStart; i < enabledItems.length; i++) {
        if (this.abortRequested) {
          for (let j = i; j < enabledItems.length; j++) {
            const restMeta = QUEUE_MODULE_MAP[enabledItems[j].moduleId];
            incompleteItems.push(`${restMeta.label}（未执行）`);
          }
          break;
        }
        const item = enabledItems[i];
        const meta = QUEUE_MODULE_MAP[item.moduleId];
        const itemDesc = describeQueueItemSummary(item);
        const itemLabel = itemDesc ? `${meta.label}（${itemDesc}）` : meta.label;
        const itemStartedAt = Date.now();
        shinySignalBox.current = null;
        executed += 1;
        this.emit({ currentUid: item.uid, currentLabel: `${i + 1}/${enabledItems.length} ${meta.label}` });
        this.pushLog(`▶ [${i + 1}/${enabledItems.length}] 开始执行：${itemLabel}`, "info");
        try {
          const outcome = await this.runSingleModule(item, job, activeSessionCollectCounts);
          const itemElapsed = Date.now() - itemStartedAt;
          if (this.abortRequested) {
            stepSummaries.push(`${itemLabel}：已手动停止`);
            incompleteItems.push(`${itemLabel}（手动停止）`);
            for (let j = i + 1; j < enabledItems.length; j++) {
              const restMeta = QUEUE_MODULE_MAP[enabledItems[j].moduleId];
              incompleteItems.push(`${restMeta.label}（未执行）`);
            }
            break;
          }
          const isFailureOutcome =
            outcome.includes("error") || outcome.includes("crashed") || outcome.includes("失败") || outcome.includes("异常");
          const shinySignal = shinySignalBox.current as {
            round: number;
            waypoint: number;
            message: string;
          } | null;
          // Only pause the queue for shiny on an actual shiny module (passive starcolor sightings during chest/route should NEVER halt subsequent tasks!)
          const shouldPauseForShiny =
            item.moduleId === "shiny" && (
              Boolean(shinySignal) ||
              outcome === "shiny_found" ||
              outcome.includes("发现星彩")
            );
          if (shouldPauseForShiny) {
            completed += 1;
            this.emit({ completedCount: completed });
            const remainingCount = Math.max(0, enabledItems.length - (i + 1));
            const reasonText =
              shinySignal?.message ||
              "发现星彩！整个队列已暂停并保留断点，请抓完后手动继续";
            pausedForShiny = {
              round: shinySignal?.round ?? 1,
              waypoint: shinySignal?.waypoint ?? 0,
              reason: reasonText,
              nextItemIndex: i + 1,
              remainingCount,
              queuePaused: true,
            };
            this.pausedQueueContext = { config, job, nextIndex: i + 1 };
            stepSummaries.push(`${itemLabel}：${reasonText}（耗时 ${formatDurationZh(itemElapsed)}）`);
            completedNames.push(itemLabel);
            for (let j = i + 1; j < enabledItems.length; j++) {
              const restMeta = QUEUE_MODULE_MAP[enabledItems[j].moduleId];
              incompleteItems.push(`${restMeta.label}（已保留断点待继续）`);
            }
            this.pushLog(
              `✨ [${i + 1}/${enabledItems.length}] ${reasonText}${remainingCount > 0 ? `（剩余 ${remainingCount} 项待手动继续）` : ""}`,
              "warn",
            );
            break;
          }
          if (isFailureOutcome) {
            stepSummaries.push(`${itemLabel}：未完成（${outcome}）`);
            incompleteItems.push(`${itemLabel}（${outcome}）`);
            this.pushLog(`⚠ [${i + 1}/${enabledItems.length}] ${meta.label} 未完成（${outcome}）`, "warn");
          } else {
            completed += 1;
            this.emit({ completedCount: completed });
            let durationNote = "";
            if (item.moduleId === "route") {
              const rKey = `route:${String(item.params?.routeId ?? "default")}`;
              const cmp = compareAndRecordRouteDuration(rKey, itemElapsed, true);
              if (cmp.summaryText) {
                durationNote = ` · ${cmp.summaryText}`;
                routeCompareNotes.push(`${itemDesc || meta.label}：${cmp.summaryText}`);
              }
            }
            stepSummaries.push(`${itemLabel}：${outcome}（${formatDurationZh(itemElapsed)}${durationNote}）`);
            completedNames.push(itemLabel);
            this.pushLog(
              `✓ [${i + 1}/${enabledItems.length}] ${meta.label} 完成（${outcome}，耗时 ${formatDurationZh(itemElapsed)}${durationNote}）`,
              "ok",
            );
          }
        } catch (err) {
          const msg = err instanceof Error ? err.message : String(err);
          stepSummaries.push(`${itemLabel}：异常跳过（${msg}）`);
          incompleteItems.push(`${itemLabel}（${msg}）`);
          this.pushLog(`⚠ [${i + 1}/${enabledItems.length}] ${meta.label} 执行异常：${msg}，自动跳到下一个模块`, "error");
        }
      }
    } finally {
      if (unsubAuto) unsubAuto();
    }

    const stopped = this.abortRequested;
    const totalElapsedMs = Date.now() - startedAt;
    const elapsedText = formatDurationZh(totalElapsedMs);
    this.emit({
      running: false,
      shinyPause: pausedForShiny ?? undefined,
      remoteConfig: undefined,
      currentUid: null,
      currentLabel: "",
    });

    const hasRouteItem = enabledItems.some((item) => item.moduleId === "route");
    const routeOptText =
      routePatches.length > 0
        ? formatRouteOptimizationSummary(routePatches)
        : hasRouteItem
          ? "本次跑图未触发新增卡点优化"
          : undefined;
    const durationCompareText =
      routeCompareNotes.length > 0 ? routeCompareNotes.join("；") : undefined;

    // 1) Post-completion notification (also alert on shiny pause!)
    const shouldNotifyEvent = pausedForShiny
      ? config.notifyOnShiny !== false
      : config.notifyOnComplete !== false;
    if (!stopped && config.notifyEnabled && shouldNotifyEvent && config.notifyTarget.trim()) {
      const summaryText = [
        ...(pausedForShiny ? [`⚠ ${pausedForShiny.reason}`] : []),
        `实际运行：${executed}/${enabledItems.length} 项 · 已完成 ${completed} 项（总用时 ${elapsedText}）`,
        ...(durationCompareText ? [`跑图耗时对比：${durationCompareText}`] : []),
        ...(routeOptText ? [`路线优化：${routeOptText}`] : []),
        ...stepSummaries.map((s, idx) => `${idx + 1}. ${s}`),
      ].join("\n");
      try {
        await invoke<string>("send_queue_notification", {
          channel: config.notifyChannel,
          target: config.notifyTarget,
          title: pausedForShiny ? "APtools 发现星彩！队列已暂停等待捕捉" : "APtools 自动任务队列已完成",
          content: summaryText,
        });
        this.pushLog("已发送任务通知。", "ok");
      } catch (err) {
        this.pushLog(`发送通知失败：${String(err)}`, "error");
      }
    }

    // 2) Post-completion system action (NEVER exit game / shutdown when paused for shiny!)
    if (!stopped && !pausedForShiny && config.postAction !== "none") {
      try {
        const res = await invoke<string>("execute_post_queue_action", { action: config.postAction });
        if (config.postAction === "shutdown") {
          this.emit({ shutdownScheduled: true });
        }
        this.pushLog(res, "warn");
      } catch (err) {
        this.pushLog(`执行完成后系统操作失败：${String(err)}`, "error");
      }
    }

    // 3) Persist complete summary report into logs AND optionally auto-exit Child Session (blocked when paused for shiny!)
    const finalized = await finalizeTaskRunAndMaybeExitChildSession({
      taskName: pausedForShiny
        ? "自动任务队列（发现星彩已暂停）"
        : stopped
          ? "自动任务队列（已手动停止）"
          : "自动任务队列",
      actualRun: `计划 ${enabledItems.length} 项，实际运行 ${executed} 项，完成 ${completed} 项`,
      completedItems: completedNames,
      incompleteItems,
      elapsedMs: totalElapsedMs,
      durationCompareText,
      routeOptimizationText: routeOptText,
      level: stopped || pausedForShiny || incompleteItems.length > 0 ? "warn" : "info",
      autoExitChildSession: config.autoExitChildSession,
      allowExit: !stopped && !pausedForShiny,
    });
    this.pushLog(finalized.summaryText, stopped || pausedForShiny ? "warn" : "ok");
    if (finalized.exitMessage) {
      this.pushLog(finalized.exitMessage, finalized.loggedOff ? "ok" : "info");
    }
    const capturedRunLogs = [...this.currentRunLogs];
    this.currentRunLogs = [];
    saveQueueRunReport({
      id: `qr-${startedAt}`,
      startedAt: formatDateTimeShort(startedAt),
      endedAt: formatDateTimeShort(Date.now()),
      elapsedText,
      status: pausedForShiny
        ? "shiny_paused"
        : stopped
          ? "stopped"
          : incompleteItems.length > 0
            ? "partial_error"
            : "finished",
      plannedCount: enabledItems.length,
      executedCount: executed,
      completedCount: completed,
      steps: stepSummaries,
      incompleteItems,
      summaryText: finalized.summaryText,
      runLogs: capturedRunLogs.slice(-600),
    });
  }

  private async sleep(ms: number) {
    await new Promise((resolve) => setTimeout(resolve, ms));
  }

  private async waitForAutoTaskFinish(): Promise<string> {
    await this.sleep(600);
    while (!this.abortRequested) {
      const st = await autoTaskBridge.getStatus();
      if (!st.running) {
        return st.message || st.fsmState || "已完成";
      }
      await this.sleep(1000);
    }
    return "已停止";
  }

  private async waitForAutomationSession(sessionId: string, shiny = false): Promise<string> {
    await this.sleep(600);
    while (!this.abortRequested) {
      let sessions;
      try {
        sessions = await automationBridge.listSessions();
      } catch (error) {
        if (!shiny) throw error;
        // Never advance to the next item while the shiny session is unobservable.
        await this.sleep(1000);
        continue;
      }
      const s = sessions.find((item) => item.id === sessionId);
      if (shiny) {
        const status = s?.lastStatus;
        const shinyPausedSignal =
          status?.queueShinyPaused === true ||
          status?.state === "awaiting_takeover" ||
          status?.state === "shiny_found";
        if (shinyPausedSignal && !this.state.shinyPause) {
          const round = Number(status?.round ?? 1);
          const waypoint = Number(status?.waypoint ?? 0) + 1;
          this.emit({ shinyPause: { sessionId, round, waypoint } });
          this.pushLog("发现星彩，队列已暂停并保留断点。第 " + round + " 轮，第 " + waypoint + " 点，捕捉后请手动继续。", "warn");
        }
        if (this.state.shinyPause && status?.queueShinyPaused === false && status.state !== "paused") {
          this.emit({ shinyPause: undefined });
          this.pushLog("已从刷闪断点继续。", "ok");
        }
        if (this.state.shinyPause && (!s || ["finished", "stopped", "error"].includes(s.state))) {
          return "shiny_found";
        }
      }
      if (!s) return "会话已结束";
      if (s.state === "finished" || s.state === "error" || s.state === "stopped" || s.state === "crashed") {
        const lastSt = s.lastStatus;
        if (
          shiny &&
          (lastSt?.queueShinyPaused === true ||
            lastSt?.state === "shiny_found" ||
            lastSt?.state === "awaiting_takeover")
        ) {
          return "shiny_found";
        }
        if (s.state === "finished") return "已完成";
        const errTail = s.error ? `（${s.error}）` : "";
        return `结束状态：${s.state}${errTail}`;
      }
      await this.sleep(1000);
    }
    return "已停止";
  }

  private async runSingleModule(
    item: TaskQueueItem,
    job?: ChildJob,
    collectCounts?: Record<string, { chests: number; eggs: number }>,
  ): Promise<string> {
    const { moduleId, params } = item;
    if (moduleId === "boss") {
      const globalCombat = job?.combat ?? loadAutoCombatConfig();
      const combatCfg = resolveEffectiveBossCombat(globalCombat, job?.bossCombat ?? loadBossCombatConfig());
      if (!combatCfg.enabled) {
        throw new Error("「自动刷 Boss 策略」中的自动战斗开关已关闭");
      }
      const catalogRaw = (await loadKiboCatalog()) as { items?: unknown[] };
      const catalog = mapBossCatalog(Array.isArray(catalogRaw.items) ? catalogRaw.items : []);
      const saved = job?.bosses ?? loadSavedBossQueueConfig();
      const queue = mapBossQueue(catalog, saved);
      const active = resolveActiveBossQueue(catalog, queue);
      if (!active.length) {
        throw new Error("未勾选任何地图 Boss");
      }
      const queueSummary = active.map((s) => `${s.order}.${s.boss.name}×${s.rounds}`).join(" → ");
      const payload = buildMapBossPayload(queueSummary, combatCfg);
      await autoTaskBridge.startTask(payload, 0, false);
      return this.waitForAutoTaskFinish();
    }


    if (moduleId === "dispatch") {
      await autoTaskBridge.startTask("homestead_dispatch", 0, false);
      return this.waitForAutoTaskFinish();
    }

    if (moduleId === "silver") {
      const casts = Math.max(1, Math.min(100, Math.round(params?.silverCasts ?? 25)));
      await autoTaskBridge.startTask(`silver_farm:run:${casts}`, 0, false);
      return this.waitForAutoTaskFinish();
    }

    // route / shiny via automationBridge
    const routesFile = await automationBridge.getRoutes();
    const rawSel = job?.selection ?? localStorage.getItem("aptools_automation_selection_v1");
    const sel = rawSel ? (JSON.parse(rawSel) as Record<string, unknown>) : {};
    const combatCfg = job?.combat ?? loadAutoCombatConfig();

    if (moduleId === "chest") {
      const region = params?.chestRegion ?? "all";
      const routeIds =
        region === "xysg"
          ? ["chest_xysg_122"]
          : region === "fls"
            ? ["chest_fls_123"]
            : ["chest_xysg_122", "chest_fls_123"];
      const outcomes: string[] = [];
      let totalChests = 0;
      for (const rid of routeIds) {
        if (this.abortRequested) return "已停止";
        const found = routesFile.routes.find((r) => r.id === rid);
        if (!found) {
          outcomes.push(`${rid}缺失`);
          continue;
        }
        const rName = found.region === "fls" ? "弗利斯" : "新芽山谷";
        this.pushLog(`  ↳ 开始每日宝箱：${rName}…`, "info");
        const info = await automationBridge.start({
          task: "route",
          routeId: rid,
          maxRounds: 1,
          level: "auto",
          freshStart: true,
          classSlots: combatCfg.enabled ? combatSlots(combatCfg) : "disabled",
        });
        const res = await this.waitForAutomationSession(info.id);
        const cnt = collectCounts?.[info.id]?.chests ?? 0;
        totalChests += cnt;
        this.pushLog(`  ↳ ${rName}宝箱结束（${res}，成功收集 ${cnt} 个）`, res === "已完成" ? "ok" : "warn");
        outcomes.push(`${rName}:${res}(${cnt}个)`);
      }
      return `${outcomes.join(" / ")} · 共收集宝箱 ${totalChests} 个`;
    }

    if (moduleId === "route") {
      const normalRoutes = routesFile.routes.filter(
        (r) => r.type !== "shiny",
      );
      const validIds = new Set(normalRoutes.map((r) => r.id));
      const rawRouteId = String(params?.routeId ?? sel.routeId ?? "");
      const savedParts = rawRouteId
        .split(",")
        .map((s) => s.trim())
        .filter((id) => validIds.has(id));
      const effectiveRouteId =
        savedParts.length > 0
          ? savedParts.join(",")
          : (normalRoutes.find((r) => r.id === "hzr_xysg_part1")?.id
            ?? normalRoutes.find((r) => r.region === "xysg")?.id
            ?? normalRoutes[0]?.id);
      if (!effectiveRouteId) throw new Error("未找到可用的自动跑图路线");
      const maxRounds = Math.max(1, Number(params?.rounds ?? sel.maxRounds ?? 1));
      const info = await automationBridge.start({
        task: "route",
        routeId: effectiveRouteId,
        maxRounds,
        level: "auto",
        freshStart: true,
        classSlots:
          combatCfg.enabled && combatCfg.enableInAutoRoute
            ? combatSlots(combatCfg)
            : "disabled",
      });
      return this.waitForAutomationSession(info.id);
    }

    // shiny
    const shinyRoutes = routesFile.routes.filter(
      (r) => r.type === "shiny",
    );
    const desiredShinyId = params?.shinyRouteId ?? sel.shinyRouteId;
    if (params?.shinyRouteId !== undefined && !shinyRoutes.some(r => r.id === desiredShinyId)) {
      throw new Error("刷闪路线已删除或未选择，请重新选择");
    }
    const chosen =
      shinyRoutes.find((r) => r.id === desiredShinyId) ??
      shinyRoutes.find((r) => r.id === "xysg_butterfly_10m_shiny") ??
      shinyRoutes.find((r) => r.id === "xysg_butterfly_bat_15m_shiny") ??
      shinyRoutes[0];
    if (!chosen) throw new Error("未找到可用的自动刷闪路线");
    const desiredMode = params?.shinyMode ?? sel.shinyMode;
    const shinyMode =
      desiredMode === "fast" || desiredMode === "clear"
        ? desiredMode
        : chosen.segments?.some((s) => s.action === "scan_and_fight")
          ? "clear"
          : "fast";
    const shinyCombatCfg = resolveEffectiveShinyCombat(combatCfg, job?.shinyCombat ?? loadShinyCombatConfig());
    if (shinyMode === "clear" && !shinyCombatCfg.enabled) {
      throw new Error("清怪刷闪需要开启「自动刷闪策略」中的刷闪自动战斗开关");
    }
    const infinite =
      params?.shinyInfinite !== undefined
        ? Boolean(params.shinyInfinite)
        : sel.shinyInfinite !== false;
    const rounds = Math.max(1, Number(params?.rounds ?? sel.shinyRounds ?? 20));
    const info = await automationBridge.start({
      task: "shiny",
      pauseQueueOnShiny: true,
      routeId: chosen.id,
      shinyMode,
      maxRounds: infinite ? 99999 : rounds,
      level: "auto",
      freshStart: false,
      classSlots: shinyCombatCfg.enabled ? combatSlots(shinyCombatCfg) : "disabled",
    });
    return this.waitForAutomationSession(info.id, true);
  }
}

export const taskQueueRunner = new TaskQueueRunner();
