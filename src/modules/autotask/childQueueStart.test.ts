import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { invoke } from "@tauri-apps/api/core";
import { childSessionBridge } from "@/services/childSessionBridge";
import { nativeBridge } from "@/services/nativeBridge";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import { automationBridge } from "@/services/automationBridge";
import { receiveQueue, sendQueue, sendSingleIfConnected, connectedChild } from "./childQueueStart";
import { loadTaskQueueConfig, createQueueItem } from "./taskQueueConfig";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));
vi.mock("@/services/automationBridge", () => ({ automationBridge: { start: vi.fn(), listSessions: async () => [] } }));
vi.mock("@/services/autoTaskBridge", () => ({ autoTaskBridge: { startTask: vi.fn(), getStatus: vi.fn() } }));
vi.mock("@/services/nativeBridge", () => ({ nativeBridge: {
  listGameWindows: vi.fn(), focusGameWindow: vi.fn(), launchGame: vi.fn(),
  getBoundWindowStatus: async () => ({ hwnd: 9, isAlive: true }),
} }));
vi.mock("@/services/childSessionBridge", () => ({ childSessionBridge: {
  getStatus: vi.fn(), start: vi.fn(), launchApp: vi.fn(),
} }));
vi.mock("@/stores/useAppStore", () => {
  const store = { bindWindow: vi.fn(), openAutoTask: vi.fn(), notify: vi.fn() };
  return { useAppStore: { getState: () => store } };
});

const config = { ...loadTaskQueueConfig(), items: [createQueueItem("dispatch")] };
const game = { hwnd: 9, processName: "AzurPromilia.exe" };
const ticket = { id: "one", payload: { config }, expires: Date.now() / 1000 + 300 };
const status = { supportedEdition: true, connected: true, activeChildSessionId: 7, aptoolsRunningInChild: true };

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("localStorage", { getItem: () => null });
  vi.mocked(invoke).mockResolvedValue(ticket);
  vi.mocked(nativeBridge.listGameWindows).mockResolvedValue([game] as never);
  vi.mocked(autoTaskBridge.getStatus).mockResolvedValue({ running: false } as never);
  vi.mocked(childSessionBridge.getStatus).mockResolvedValue(status as never);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

it("opens the session and sends the current queue exactly once", async () => {
  vi.mocked(childSessionBridge.getStatus).mockResolvedValueOnce({ ...status, connected: false } as never);
  vi.mocked(childSessionBridge.start).mockResolvedValue(status as never);
  vi.mocked(invoke).mockResolvedValueOnce({ phase: "pending" }).mockResolvedValueOnce({ phase: "started", message: "ok" });
  const promise = sendQueue(config, vi.fn(), new AbortController().signal);
  await vi.advanceTimersByTimeAsync(1200);
  expect(await promise).toBe("ok");
  expect(childSessionBridge.start).toHaveBeenCalledWith(1920,1080,true,true);
  expect(invoke).toHaveBeenCalledWith("child_queue_exchange", expect.objectContaining({
    action: "submit", sid: 7, payload: expect.objectContaining({ config }),
  }));
  expect(childSessionBridge.launchApp).not.toHaveBeenCalled();
});

it("reuses an open desktop and opens missing APtools", async () => {
  vi.mocked(childSessionBridge.getStatus).mockResolvedValueOnce({ ...status, aptoolsRunningInChild:false } as never);
  vi.mocked(childSessionBridge.launchApp).mockResolvedValue(status as never);
  vi.mocked(invoke).mockResolvedValueOnce({phase:"started", message:"ok"});
  await sendQueue(config,vi.fn(),new AbortController().signal);
  expect(childSessionBridge.start).not.toHaveBeenCalled();
  expect(childSessionBridge.launchApp).toHaveBeenCalledWith("aptools");
});

it("launches once, waits through loading and binds before starting", async () => {
  vi.mocked(nativeBridge.listGameWindows).mockResolvedValueOnce([]).mockResolvedValueOnce([]);
  let ready = false;
  vi.mocked(invoke).mockImplementation(async (cmd) => cmd === "child_queue_ready" ? (ready ? "ready" : "waiting") : ticket);
  const run = vi.fn();
  const done = receiveQueue(() => false, vi.fn(), run);
  await vi.advanceTimersByTimeAsync(4100);
  expect(run).not.toHaveBeenCalled();
  ready = true;
  await vi.advanceTimersByTimeAsync(900);
  await done;
  expect(nativeBridge.launchGame).toHaveBeenCalledTimes(1);
  expect(useAppStore.getState().bindWindow).toHaveBeenCalledWith(9);
  expect(run).toHaveBeenCalledWith(ticket.payload);
});

it("never runs if cancelled at the last step", async () => {
  vi.mocked(invoke).mockImplementation(async (_, args) => {
    if ((args as {action:string}).action === "started") throw new Error("cancelled");
    return (args as {hwnd:number}).hwnd ? "ready" : ticket;
  });
  const run = vi.fn();
  await receiveQueue(() => false, vi.fn(), run);
  expect(nativeBridge.launchGame).not.toHaveBeenCalled();
  expect(run).not.toHaveBeenCalled();
});

it("declines a busy queue without opening the game", async () => {
  const run = vi.fn();
  await receiveQueue(() => true, vi.fn(), run);
  expect(nativeBridge.listGameWindows).not.toHaveBeenCalled();
  expect(run).not.toHaveBeenCalled();
});

it("keeps disconnected and child-local starts local", async () => {
  vi.mocked(childSessionBridge.getStatus).mockResolvedValueOnce({...status,connected:false} as never)
    .mockResolvedValueOnce({...status,runningInChildSession:true} as never);
  expect(await connectedChild()).toBeUndefined();
  expect(await connectedChild()).toBeUndefined();
});

it("refuses a changed child without a primary desktop fallback", async () => {
  vi.mocked(childSessionBridge.getStatus).mockResolvedValueOnce(status as never)
    .mockResolvedValueOnce({...status,activeChildSessionId:8} as never);
  await expect(sendSingleIfConnected({section:"survey",request:{task:"survey"}})).rejects.toThrow("更换");
});

it("sends the selected route and rounds only to a connected session", async () => {
  vi.mocked(invoke).mockResolvedValue({...ticket,phase:"started",message:"ok"});
  const single = {section:"shiny",request:{task:"shiny",routeId:"butterfly",maxRounds:90}} as const;
  expect(await sendSingleIfConnected(single)).toBe(true);
  expect(invoke).toHaveBeenCalledWith("child_queue_exchange",expect.objectContaining({
    action:"submit",sid:7,payload:expect.objectContaining({single,config:expect.objectContaining({items:[]})})
  }));
});

it("binds the child window instead of using the parent HWND", async () => {
  const single = {section:"shiny",request:{task:"shiny",routeId:"butterfly",maxRounds:90,hwnd:888}};
  vi.mocked(invoke).mockResolvedValue({...ticket,payload:{config,single}});
  vi.mocked(automationBridge.start).mockResolvedValue({state:"running"} as never);
  const run = vi.fn();
  await receiveQueue(() => false, vi.fn(), run);
  expect(run).not.toHaveBeenCalled();
  expect(automationBridge.start).toHaveBeenCalledWith(expect.objectContaining({hwnd:9,routeId:"butterfly",maxRounds:90}));
});

it("preserves an already prepared skill screen and checkpoint", async () => {
  const single = {section:"silver",taskId:"silver_farm:run:25",startStep:3};
  vi.mocked(invoke).mockResolvedValue({...ticket,payload:{config,single}});
  vi.mocked(autoTaskBridge.startTask).mockResolvedValue({running:true} as never);
  await receiveQueue(() => false, vi.fn(), vi.fn());
  expect(autoTaskBridge.startTask).toHaveBeenCalledWith(single.taskId,3,false);
  expect(invoke).not.toHaveBeenCalledWith("child_queue_ready",expect.anything());
});

it("passes egg progress and account to the child game window", async () => {
  const eggOptions = JSON.stringify({uid:"abc",picked:[3]});
  const single = {section:"eggs",request:{task:"eggs",eggOptions}};
  vi.mocked(invoke).mockResolvedValue({...ticket,payload:{config,single}});
  vi.mocked(automationBridge.start).mockResolvedValue({state:"running"} as never);
  await receiveQueue(() => false, vi.fn(), vi.fn());
  expect(automationBridge.start).toHaveBeenCalledWith(expect.objectContaining({hwnd:9,task:"eggs",eggOptions}));
});
