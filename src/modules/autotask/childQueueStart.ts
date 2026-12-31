import type { AutomationStartRequest } from "@/types/automation";
import { QUEUE_MODULE_MAP, loadTaskQueueConfig } from "./taskQueueConfig";
import { invoke } from "@tauri-apps/api/core";
import { childSessionBridge } from "@/services/childSessionBridge";
import { nativeBridge } from "@/services/nativeBridge";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { automationBridge } from "@/services/automationBridge";
import { useAppStore } from "@/stores/useAppStore";
import { loadSavedBossQueueConfig } from "@/utils/bossQueue";
import { loadAutoCombatConfig, loadBossCombatConfig, loadShinyCombatConfig } from "./autoCombatConfig";
import type { TaskQueueConfig } from "./taskQueueConfig";

export function snapshot(config: TaskQueueConfig) {
  return {
    config,
    combat: loadAutoCombatConfig(),
    shinyCombat: loadShinyCombatConfig(),
    bossCombat: loadBossCombatConfig(),
    bosses: loadSavedBossQueueConfig(),
    selection: localStorage.getItem("aptools_automation_selection_v1") ?? "",
  };
}
type SingleTask =
  | { section: "route" | "chest" | "shiny" | "survey" | "eggs"; request: AutomationStartRequest }
  | { section: "boss" | "dispatch" | "silver"; taskId: string; startStep?: number };
export type ChildJob = ReturnType<typeof snapshot> & { single?: SingleTask };

export async function connectedChild() {
  if (typeof sessionStorage !== "undefined" && sessionStorage.getItem("aptools.cloud.enabled") === "1") return;
  const status = await childSessionBridge.getStatus();
  if (status.runningInChildSession || !status.connected) return;
  if (!status.activeChildSessionId) throw new Error("子会话已连接但尚未就绪，请稍后重试");
  return status.activeChildSessionId;
}

let submitting = false;
export async function sendSingleIfConnected(single: SingleTask): Promise<boolean> {
  if (submitting) throw new Error("已有任务正在启动，请稍候");
  submitting = true;
  try {
    const sid = await connectedChild();
    if (!sid) return false;
    const notify = useAppStore.getState().notify;
    notify("正在子会话中启动任务…");
    // Older receivers see an empty queue and cannot accidentally run a saved queue.
    const config = { ...loadTaskQueueConfig(), items: [] };
    const text = await sendQueue(config, () => {}, new AbortController().signal, sid, single);
    notify(text);
    return true;
  } finally {
    submitting = false;
  }
}
interface Ticket {
  id: string;
  phase: string;
  message: string;
  expires: number;
  payload?: ChildJob;
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const exchange = (action: string, id?: string, message?: string, extra = {}) =>
  invoke<Ticket | null>("child_queue_exchange", { action, id, message, ...extra });

export async function sendQueue(config: TaskQueueConfig, show: (text: string) => void, signal: AbortSignal, expectedSid?: number, single?: SingleTask) {
  const payload: ChildJob = { ...snapshot(config), single };
  const id = crypto.randomUUID();
  const check = () => {
    if (signal.aborted) throw new Error("已取消启动");
  };
  show("正在连接子会话");
  let status = await childSessionBridge.getStatus();
  check();
  if (status.runningInChildSession) throw new Error("请在主桌面使用此入口");
  if (!status.supportedEdition) throw new Error("当前 Windows 版本不支持子会话");
  if (expectedSid && (!status.connected || status.activeChildSessionId !== expectedSid)) {
    throw new Error("子会话已断开或发生更换，任务未在主桌面启动");
  }
  const opening = !status.connected;
  if (opening) {
    status = await childSessionBridge.start(status.width || 1920, status.height || 1080, true, true);
  }
  for (let i = 0; i < 45 && (!status.connected || !status.activeChildSessionId); i++) {
    check();
    if (status.error) throw new Error(status.error);
    await sleep(1000);
    status = await childSessionBridge.getStatus();
  }
  check();
  if (!status.connected || !status.activeChildSessionId) throw new Error(status.error || "连接超时，请检查后台子会话");
  if (opening && !status.aptoolsRunningInChild && !status.error) {
    // An elevated launch can return before the child process becomes visible.
    await sleep(3000);
    check();
    status = await childSessionBridge.getStatus();
  }
  if (!status.connected || !status.activeChildSessionId) throw new Error("子会话连接已断开");
  const sid = status.activeChildSessionId;
  if (!status.aptoolsRunningInChild) {
    if (status.error) throw new Error(status.error);
    show("正在子会话中打开 APtools");
    const launched = await childSessionBridge.launchApp("aptools");
    if (launched.error) throw new Error(launched.error);
  }
  check();
  let ticket = await exchange("submit", id, undefined, { sid, payload });
  let retries = 0;
  while (ticket) {
    if (ticket.phase === "started") return ticket.message;
    if (ticket.phase === "failed" || ticket.phase === "cancelled") throw new Error(ticket.message);
    if (signal.aborted) {
      try {
        await exchange("cancel", id, "已取消启动");
      } catch {
        // The receiver may have claimed the ticket during cancellation.
        if (++retries > 3) throw new Error("取消未确认，请检查子会话");
        ticket = await exchange("status", id);
        continue;
      }
      check();
    }
    show(ticket.message);
    await sleep(1000);
    ticket = await exchange("status", id);
  }
  throw new Error("子会话启动请求已被替换");
}

async function checkIdle() {
  const [task, sessions] = await Promise.all([autoTaskBridge.getStatus(), automationBridge.listSessions()]);
  if (task.running || sessions.some((s) => !["finished", "stopped", "error"].includes(s.state))) {
    throw new Error("子会话已有任务运行，请先停止该任务");
  }
}

export async function prepareGame(progress: (message: string) => Promise<void>, expires: number, id: string, single = false) {
  await checkIdle();
  let launched = false;
  let focused = 0;
  let newClient = false;
  while (Date.now() < expires * 1000 - 1000) {
    const games = (await nativeBridge.listGameWindows()).filter((w) =>
      /^AzurPromilia(?:JP|TW)?\.exe$/i.test(w.processName));
    if (games.length > 1) throw new Error("子会话内有多个游戏窗口，请只保留一个");
    const game = games[0];
    if (!game) {
      await progress("正在启动游戏，等待客户端窗口");
      if (!launched) {
        launched = true;
        await nativeBridge.launchGame();
        newClient = true;
      }
      await sleep(2000);
      continue;
    }
    launched = true;
    await progress("等待进入游戏主界面，如需登录请在子会话完成");
    if (focused !== game.hwnd || game.isMinimized) {
      await nativeBridge.focusGameWindow(game.hwnd);
      focused = game.hwnd;
    }
    // Preserve the current game screen for manual starts (home hub / abyss lineup).
    const result = single && !newClient ? "ready" : await invoke<string>("child_queue_ready", { hwnd: game.hwnd, id, newClient });
    if (result === "entered") newClient = false;
    if (result === "ready") {
      await checkIdle();
      await progress("正在绑定游戏窗口");
      await useAppStore.getState().bindWindow(game.hwnd);
      const bound = await nativeBridge.getBoundWindowStatus();
      if (bound.hwnd !== game.hwnd || !bound.isAlive || bound.isMinimized) throw new Error("游戏窗口绑定失败");
      return game.hwnd;
    }
    await sleep(750);
  }
  throw new Error("进入游戏超时，请在子会话检查登录和游戏主界面");
}

export async function receiveQueue(busy: () => boolean, show: (text: string) => void, run: (job: ChildJob) => void) {
  const ticket = await exchange("claim");
  if (!ticket) return;
  const update = async (action: string, message: string) => {
    if (!await exchange(action, ticket.id, message)) throw new Error("请求已失效");
  };
  try {
    if (busy()) throw new Error("子会话已在运行队列");
    const single = ticket.payload?.single;
    if (single) {
      if (typeof sessionStorage !== "undefined" && sessionStorage.getItem("aptools.cloud.enabled") === "1")
        throw new Error("请先关闭子会话中的云游戏任务模式");
      useAppStore.getState().openAutoTask(single.section);
      const hwnd = await prepareGame(async message => {
        await update("progress", message);
        show(message);
      }, ticket.expires, ticket.id, true);
      await update("progress", "正在子会话中启动任务");
      if ("request" in single) {
        const task = single.section === "chest" ? "route" : single.section;
        if (!["route","shiny","survey","eggs"].includes(task) || single.request.task !== task)
          throw new Error("无效的子会话任务");
        const info = await automationBridge.start({ ...single.request, hwnd, inputBackend:"foreground", level:"auto" });
        if (info.error || ["error","crashed"].includes(info.state)) throw new Error(info.error || "启动失败");
      } else {
        if (!/^(map_boss|homestead_|silver_farm:)/.test(single.taskId)) throw new Error("无效的子会话任务");
        const state = await autoTaskBridge.startTask(single.taskId, single.startStep ?? 0, false);
        if (state.fsmState === "ERROR") throw new Error(state.message);
      }
      await update("started", "任务已在子会话启动，可在子会话查看和停止");
      return;
    }
    if (ticket.payload) ticket.payload.config.items = ticket.payload.config.items.filter((item) => Object.hasOwn(QUEUE_MODULE_MAP, item.moduleId));
    if (!ticket.payload?.config.items.some((item) => item.enabled)) throw new Error("没有启用的任务");
    show("正在检查子会话任务");
    useAppStore.getState().openAutoTask("queue");
    await prepareGame(async (message) => {
      await update("progress", message);
      show(message);
    }, ticket.expires, ticket.id);
    await update("started", "子会话已进入游戏，开始执行队列");
    run(ticket.payload);
  } catch (error) {
    await update("failed", String(error)).catch(() => undefined);
    useAppStore.getState().notify(String(error));
  } finally {
    show("");
  }
}
