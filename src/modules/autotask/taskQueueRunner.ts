/** Singleton sequential task-queue runner (persists across tab navigation inside AutoTaskView). */

import { invoke } from "@tauri-apps/api/core";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { automationBridge } from "@/services/automationBridge";
import { loadKiboCatalog } from "@/services/wikiData";
import { loadSavedBossQueueConfig, mapBossCatalog, mapBossQueue, resolveActiveBossQueue } from "@/utils/bossQueue";
import { loadAutoCombatConfig } from "./autoCombatConfig";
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

export interface TaskQueueRunnerState {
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
  private state: TaskQueueRunnerState = {
    running: false,
    currentUid: null,
    currentLabel: "",
    completedCount: 0,
    totalCount: 0,
    shutdownScheduled: false,
    scheduleActive: false,
    scheduleNextText: "",
    logs: [],
  };
  private listeners = new Set<Listener>();
  private abortRequested = false;
  private logSeq = 1;
  private schedulerTimer: number | null = null;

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
    if (!cfg.scheduleEnabled) {
      if (this.state.scheduleActive || this.state.scheduleNextText) {
        this.emit({ scheduleActive: false, scheduleNextText: "" });
      }
      return;
    }
    const now = new Date();
    const res = evaluateSchedule(cfg.scheduleTime, now, cfg.scheduleLastTriggeredDate);
    if (res.shouldTriggerNow && !this.state.running) {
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
    this.emit({ logs: [...this.state.logs.slice(-149), entry] });
  }

  clearLogs() {
    this.emit({ logs: [] });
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

  async start(config: TaskQueueConfig) {
    if (this.state.running) return;
    const enabledItems = config.items.filter((i) => i.enabled);
    if (enabledItems.length === 0) {
      this.pushLog("队列中没有已启用的模块，请先添加并勾选至少一个模块。", "warn");
      return;
    }

    this.abortRequested = false;
    const startedAt = Date.now();
    this.emit({
      running: true,
      currentUid: null,
      currentLabel: "",
      completedCount: 0,
      totalCount: enabledItems.length,
    });
    this.pushLog(`开始执行任务队列，共 ${enabledItems.length} 个模块。`, "info");

    const stepSummaries: string[] = [];
    const completedNames: string[] = [];
    const incompleteItems: string[] = [];
    const routePatches: RouteOptimizationPatchInfo[] = [];
    const routeCompareNotes: string[] = [];
    let executed = 0;
    let completed = 0;

    // Subscribe to automation route self-optimization events while queue runs
    let unsubAuto: (() => void) | null = null;
    try {
      unsubAuto = await automationBridge.subscribe((payload) => {
        if (payload.type !== "message" || !payload.message) return;
        const msg = payload.message as Record<string, unknown>;
        if (String(msg.ev ?? "") === "route_optimized") {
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
      for (let i = 0; i < enabledItems.length; i++) {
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
        executed += 1;
        this.emit({ currentUid: item.uid, currentLabel: `${i + 1}/${enabledItems.length} ${meta.label}` });
        this.pushLog(`▶ [${i + 1}/${enabledItems.length}] 开始执行：${itemLabel}`, "info");
        try {
          const outcome = await this.runSingleModule(item);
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
            outcome.includes("error") || outcome.includes("失败") || outcome.includes("异常");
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
    this.emit({ running: false, currentUid: null, currentLabel: "" });

    const hasRouteItem = enabledItems.some((item) => item.moduleId === "route");
    const routeOptText =
      routePatches.length > 0
        ? formatRouteOptimizationSummary(routePatches)
        : hasRouteItem
          ? "本次跑图未触发新增卡点优化"
          : undefined;
    const durationCompareText =
      routeCompareNotes.length > 0 ? routeCompareNotes.join("；") : undefined;

    // 1) Post-completion notification (sent BEFORE optional child-session logoff)
    if (!stopped && config.notifyEnabled && config.notifyTarget.trim()) {
      const summaryText = [
        `实际运行：${executed}/${enabledItems.length} 项 · 已完成 ${completed} 项（总用时 ${elapsedText}）`,
        ...(durationCompareText ? [`跑图耗时对比：${durationCompareText}`] : []),
        ...(routeOptText ? [`路线优化：${routeOptText}`] : []),
        ...stepSummaries.map((s, idx) => `${idx + 1}. ${s}`),
      ].join("\n");
      try {
        await invoke<string>("send_queue_notification", {
          channel: config.notifyChannel,
          target: config.notifyTarget,
          title: "APtools 自动任务队列已完成",
          content: summaryText,
        });
        this.pushLog("已发送任务完成通知。", "ok");
      } catch (err) {
        this.pushLog(`发送完成通知失败：${String(err)}`, "error");
      }
    }

    // 2) Post-completion system action (exit game / shutdown)
    if (!stopped && config.postAction !== "none") {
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

    // 3) Persist complete summary report into logs AND optionally auto-exit Child Session
    const finalized = await finalizeTaskRunAndMaybeExitChildSession({
      taskName: stopped ? "自动任务队列（已手动停止）" : "自动任务队列",
      actualRun: `计划 ${enabledItems.length} 项，实际运行 ${executed} 项，完成 ${completed} 项`,
      completedItems: completedNames,
      incompleteItems,
      elapsedMs: totalElapsedMs,
      durationCompareText,
      routeOptimizationText: routeOptText,
      level: stopped || incompleteItems.length > 0 ? "warn" : "info",
      autoExitChildSession: config.autoExitChildSession,
      allowExit: !stopped,
    });
    this.pushLog(finalized.summaryText, stopped ? "warn" : "ok");
    if (finalized.exitMessage) {
      this.pushLog(finalized.exitMessage, finalized.loggedOff ? "ok" : "info");
    }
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

  private async waitForAutomationSession(sessionId: string): Promise<string> {
    await this.sleep(600);
    while (!this.abortRequested) {
      const sessions = await automationBridge.listSessions();
      const s = sessions.find((item) => item.id === sessionId);
      if (!s) return "会话已结束";
      if (s.state === "finished" || s.state === "error" || s.state === "stopped") {
        return s.state === "finished" ? "已完成" : `结束状态：${s.state}`;
      }
      await this.sleep(1000);
    }
    return "已停止";
  }

  private async runSingleModule(item: TaskQueueItem): Promise<string> {
    const { moduleId, params } = item;
    if (moduleId === "boss") {
      const combatCfg = loadAutoCombatConfig();
      if (!combatCfg.enabled) {
        throw new Error("「自动战斗」全局总开关已关闭");
      }
      const catalogRaw = (await loadKiboCatalog()) as { items?: unknown[] };
      const catalog = mapBossCatalog(Array.isArray(catalogRaw.items) ? catalogRaw.items : []);
      const saved = loadSavedBossQueueConfig();
      const queue = mapBossQueue(catalog, saved);
      const active = resolveActiveBossQueue(catalog, queue);
      if (!active.length) {
        throw new Error("未勾选任何地图 Boss");
      }
      const queueSummary = active.map((s) => `${s.order}.${s.boss.name}×${s.rounds}`).join(" → ");
      const payload = `map_boss:${queueSummary}|classes=${combatCfg.slotClasses.join(",")}|loot=0`;
      await autoTaskBridge.startTask(payload, 0, false);
      return this.waitForAutoTaskFinish();
    }

    if (moduleId === "duel") {
      const region = params?.duelRegion ?? "fls";
      const move = params?.duelMoveMode === "ground" ? "ground" : "fly";
      const taskId = `kibo_duel:region=${region}:move=${move}:arrival=duel:continuous=1:autopick=1`;
      await autoTaskBridge.startTask(taskId, 0, false);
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
    const rawSel = localStorage.getItem("aptools_automation_selection_v1");
    const sel = rawSel ? (JSON.parse(rawSel) as Record<string, unknown>) : {};
    const combatCfg = loadAutoCombatConfig();

    if (moduleId === "route") {
      const normalRoutes = routesFile.routes.filter(
        (r) => r.type !== "shiny" && r.id !== "xysg_butterfly_shiny",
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
            ? combatCfg.slotClasses.join(",")
            : "disabled",
      });
      return this.waitForAutomationSession(info.id);
    }

    // shiny
    const shinyRoutes = routesFile.routes.filter(
      (r) => r.type === "shiny" || r.id === "xysg_butterfly_shiny",
    );
    const desiredShinyId = params?.shinyRouteId ?? sel.shinyRouteId;
    const chosen =
      shinyRoutes.find((r) => r.id === desiredShinyId) ??
      shinyRoutes.find((r) => r.id === "xysg_butterfly_shiny") ??
      shinyRoutes[0];
    if (!chosen) throw new Error("未找到可用的自动刷闪路线");
    const desiredMode = params?.shinyMode ?? sel.shinyMode;
    const shinyMode =
      desiredMode === "fast" || desiredMode === "clear"
        ? desiredMode
        : chosen.segments?.some((s) => s.action === "scan_and_fight")
          ? "clear"
          : "fast";
    if (shinyMode === "clear" && !combatCfg.enabled) {
      throw new Error("清怪刷闪需要开启「自动战斗」全局总开关");
    }
    const infinite =
      params?.shinyInfinite !== undefined
        ? Boolean(params.shinyInfinite)
        : sel.shinyInfinite !== false;
    const rounds = Math.max(1, Number(params?.rounds ?? sel.shinyRounds ?? 20));
    const info = await automationBridge.start({
      task: "shiny",
      routeId: chosen.id,
      shinyMode,
      maxRounds: infinite ? 99999 : rounds,
      level: "auto",
      freshStart: true,
      classSlots: combatCfg.enabled ? combatCfg.slotClasses.join(",") : "disabled",
    });
    return this.waitForAutomationSession(info.id);
  }
}

export const taskQueueRunner = new TaskQueueRunner();
