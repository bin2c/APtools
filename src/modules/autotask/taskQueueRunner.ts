/** Singleton sequential task-queue runner (persists across tab navigation inside AutoTaskView). */

import { invoke } from "@tauri-apps/api/core";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { automationBridge } from "@/services/automationBridge";
import { loadKiboCatalog } from "@/services/wikiData";
import { loadSavedBossQueueConfig, mapBossCatalog, mapBossQueue, resolveActiveBossQueue } from "@/utils/bossQueue";
import { loadAutoCombatConfig } from "./autoCombatConfig";
import {
  QUEUE_MODULE_MAP,
  type QueueModuleId,
  type TaskQueueConfig,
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
    logs: [],
  };
  private listeners = new Set<Listener>();
  private abortRequested = false;
  private logSeq = 1;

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
    let completed = 0;

    for (let i = 0; i < enabledItems.length; i++) {
      if (this.abortRequested) break;
      const item = enabledItems[i];
      const meta = QUEUE_MODULE_MAP[item.moduleId];
      this.emit({ currentUid: item.uid, currentLabel: `${i + 1}/${enabledItems.length} ${meta.label}` });
      this.pushLog(`▶ [${i + 1}/${enabledItems.length}] 开始执行：${meta.label}`, "info");
      try {
        const outcome = await this.runSingleModule(item.moduleId);
        if (this.abortRequested) {
          stepSummaries.push(`${meta.label}：已手动停止`);
          break;
        }
        completed += 1;
        this.emit({ completedCount: completed });
        stepSummaries.push(`${meta.label}：${outcome}`);
        this.pushLog(`✓ [${i + 1}/${enabledItems.length}] ${meta.label} 完成（${outcome}）`, "ok");
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        stepSummaries.push(`${meta.label}：异常跳过（${msg}）`);
        this.pushLog(`⚠ [${i + 1}/${enabledItems.length}] ${meta.label} 执行异常：${msg}，自动跳到下一个模块`, "error");
      }
    }

    const stopped = this.abortRequested;
    const elapsedMin = ((Date.now() - startedAt) / 60000).toFixed(1);
    this.emit({ running: false, currentUid: null, currentLabel: "" });

    if (stopped) {
      this.pushLog(`任务队列已手动停止（已完成 ${completed}/${enabledItems.length}，耗时 ${elapsedMin} 分钟）。`, "warn");
      return;
    }

    this.pushLog(`🎉 任务队列全部执行完毕（${completed}/${enabledItems.length}，耗时 ${elapsedMin} 分钟）。`, "ok");

    // 1) Post-completion notification
    if (config.notifyEnabled && config.notifyTarget.trim()) {
      const summaryText = [
        `执行结果：${completed}/${enabledItems.length} 个模块已完成（总耗时 ${elapsedMin} 分钟）`,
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
    if (config.postAction !== "none") {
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

  private async runSingleModule(moduleId: QueueModuleId): Promise<string> {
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

    if (moduleId === "dispatch") {
      await autoTaskBridge.startTask("homestead_dispatch", 0, false);
      return this.waitForAutoTaskFinish();
    }

    if (moduleId === "silver") {
      await autoTaskBridge.startTask("silver_farm", 0, false);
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
      const chosen =
        normalRoutes.find((r) => r.id === sel.routeId) ??
        normalRoutes.find((r) => r.region === "xysg") ??
        normalRoutes[0];
      if (!chosen) throw new Error("未找到可用的自动跑图路线");
      const info = await automationBridge.start({
        task: "route",
        routeId: chosen.id,
        maxRounds: Math.max(1, Number(sel.maxRounds || 1)),
        level: "auto",
        freshStart: false,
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
    const chosen =
      shinyRoutes.find((r) => r.id === sel.shinyRouteId) ??
      shinyRoutes.find((r) => r.id === "xysg_butterfly_shiny") ??
      shinyRoutes[0];
    if (!chosen) throw new Error("未找到可用的自动刷闪路线");
    const shinyMode =
      sel.shinyMode === "fast" || sel.shinyMode === "clear"
        ? sel.shinyMode
        : chosen.segments?.some((s) => s.action === "scan_and_fight")
          ? "clear"
          : "fast";
    if (shinyMode === "clear" && !combatCfg.enabled) {
      throw new Error("清怪刷闪需要开启「自动战斗」全局总开关");
    }
    const infinite = sel.shinyInfinite !== false;
    const info = await automationBridge.start({
      task: "shiny",
      routeId: chosen.id,
      shinyMode,
      maxRounds: infinite ? 99999 : Math.max(1, Number(sel.shinyRounds || 20)),
      level: "auto",
      freshStart: true,
      classSlots: combatCfg.enabled ? combatCfg.slotClasses.join(",") : "disabled",
    });
    return this.waitForAutomationSession(info.id);
  }
}

export const taskQueueRunner = new TaskQueueRunner();
