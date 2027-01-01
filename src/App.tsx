import { invoke } from "@tauri-apps/api/core";
import { lazy, Suspense, useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { Loader2, Square } from "lucide-react";
import { CommandPalette } from "@/components/CommandPalette";
import { GlobalTopBar } from "@/components/GlobalTopBar";
import { CloudPlayerView } from "@/modules/CloudPlayerView";
import { Sidebar } from "@/components/Sidebar";
import { QueuePauseNotice, UpdateNotice } from "@/components/RunNotices";
import { StarAlertBanner } from "@/components/StarAlertBanner";
import { HomeDashboardView } from "@/modules/HomeDashboardView";
import {
  formatDurationZh,
  finalizeTaskRunAndMaybeExitChildSession,
  getAutoExitChildSession,
} from "@/modules/autotask/childSessionAutoExit";
import {
  getRunMeta,
  inferBucketFromMessage,
  pushAutomationLiveLog,
  updateAutomationTelemetry,
} from "@/modules/automation/automationLiveStore";
import { taskQueueRunner } from "@/modules/autotask/taskQueueRunner";
import { playBuiltinSound, stopAlarmSound } from "@/services/audioAlert";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { gachaBridge } from "@/services/gachaBridge";
import { kiboBridge } from "@/services/kiboBridge";
import { mapBridge } from "@/services/mapBridge";
import { nativeBridge } from "@/services/nativeBridge";
import { matchesKey } from "@/utils/hotkeys";
import { useAppStore } from "@/stores/useAppStore";

const AutoTaskView = lazy(() =>
  import("@/modules/autotask/AutoTaskView").then((m) => ({ default: m.AutoTaskView })),
);
const ChildSessionView = lazy(() =>
  import("@/modules/childsession/ChildSessionView").then((m) => ({ default: m.ChildSessionView })),
);
const PerfOptimizerView = lazy(() =>
  import("@/modules/optimizer/PerfOptimizerView").then((m) => ({ default: m.PerfOptimizerView })),
);
const AboutView = lazy(() =>
  import("@/modules/AboutView").then((m) => ({ default: m.AboutView })),
);
const EquipmentCodexView = lazy(() =>
  import("@/modules/character/EquipmentCodexView").then((m) => ({ default: m.EquipmentCodexView })),
);
const CharacterGuideView = lazy(() =>
  import("@/modules/character/CharacterGuideView").then((m) => ({ default: m.CharacterGuideView })),
);
const GameDataView = lazy(() =>
  import("@/modules/gamedata/GameDataView").then((m) => ({ default: m.GameDataView })),
);
const AutomationView = lazy(() =>
  import("@/modules/automation/AutomationView").then((m) => ({ default: m.AutomationView })),
);
const KiboCodexView = lazy(() =>
  import("@/modules/kibo/KiboCodexView").then((m) => ({ default: m.KiboCodexView })),
);
const AllThingsCodexView = lazy(() =>
  import("@/modules/encyclopedia/AllThingsCodexView").then((m) => ({ default: m.AllThingsCodexView })),
);
const StarCalendarView = lazy(() =>
  import("@/modules/kibo/StarCalendarView").then((m) => ({ default: m.StarCalendarView })),
);
const LogsView = lazy(() =>
  import("@/modules/LogsView").then((m) => ({ default: m.LogsView })),
);
const MapAssistantView = lazy(() =>
  import("@/modules/map/MapAssistantView").then((m) => ({ default: m.MapAssistantView })),
);
const SettingsView = lazy(() =>
  import("@/modules/SettingsView").then((m) => ({ default: m.SettingsView })),
);
const GachaAnalyzerView = lazy(() =>
  import("@/modules/gacha/GachaAnalyzerView").then((m) => ({ default: m.GachaAnalyzerView })),
);

export function App() {
  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    void listen<{ markerId?: number; discoveryKey?: string }>("egg-auto-picked", (event) => {
      const markerId = Number(event.payload?.markerId);
      const key = String(event.payload?.discoveryKey ?? "");
      if (!Number.isSafeInteger(markerId) || !key.startsWith("aptools_picked_eggs_v1:")) return;
      try {
        const raw = localStorage.getItem(key);
        const parsed: unknown = raw ? JSON.parse(raw) : [];
        const ids = Array.isArray(parsed) ? parsed : [];
        const next = [...new Set<number>([...ids.filter((id: unknown): id is number => Number.isSafeInteger(id)), markerId])];
        localStorage.setItem(key, JSON.stringify(next));
        void invoke("egg_storage_result", { id: markerId, saved: localStorage.getItem(key) === JSON.stringify(next) }).catch(console.warn);
        window.dispatchEvent(new StorageEvent("storage", { key, newValue: JSON.stringify(next) }));
      } catch (e) {
        void invoke("egg_storage_result", { id: markerId, saved: false }).catch(console.warn);
        console.warn("同步已捡地图标记失败", e);
      }
    }).then((fn) => {
      if (disposed) fn();
      else unlisten = fn;
    }).catch(() => {});
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    const off = import("@/services/automationBridge").then(({ automationBridge }) =>
      automationBridge.subscribe((payload) => {
        if (payload.type === "session" && payload.session) {
          const sess = payload.session;
          if (sess.state === "finished" || sess.state === "stopped" || sess.state === "error") {
            const meta = getRunMeta(sess.id);
            const bucket = meta?.task ?? (sess.task === "shiny" ? "shiny" : "route");
            updateAutomationTelemetry(bucket, (prev) => ({
              ...prev,
              endedAtMs: prev.endedAtMs ?? Date.now(),
            }));
          }
          return;
        }
        const message = payload.message as Record<string, unknown> | undefined;
        if (!message) return;
        if (message.ev === "egg_collected") {
          const eventUid = String(message.uid ?? "").trim() || "default";
          const activeUidNow = useAppStore.getState().settings.activeUid?.trim() || "default";
          const uids = Array.from(new Set([eventUid, activeUidNow]));
          const dayStr = String(message.day ?? "").trim();
          if (dayStr && Array.isArray(message.markerIds)) {
            const validMarkerIds = message.markerIds.filter(Number.isSafeInteger);
            for (const targetUid of uids) {
              const key = `aptools_picked_eggs_v1:${targetUid}:${dayStr}`;
              try {
                const ids = JSON.parse(localStorage.getItem(key) || "[]");
                const newValue = JSON.stringify([...new Set([...ids, ...validMarkerIds])]);
                localStorage.setItem(key, newValue);
                window.dispatchEvent(new StorageEvent("storage", { key, newValue }));
              } catch (e) {
                console.warn("同步已捡地图标记失败", e);
              }
            }
          }
          if (dayStr && typeof message.nodeId === "string" && message.nodeId.trim()) {
            const nodeId = message.nodeId.trim();
            for (const targetUid of uids) {
              const nodeKey = `aptools_picked_egg_nodes_v1:${targetUid}:${dayStr}`;
              try {
                const nodeIds = JSON.parse(localStorage.getItem(nodeKey) || "[]");
                const newValue = JSON.stringify([...new Set([...nodeIds, nodeId])]);
                localStorage.setItem(nodeKey, newValue);
                window.dispatchEvent(new StorageEvent("storage", { key: nodeKey, newValue }));
              } catch (e) {
                console.warn("同步已捡蛋窝节点失败", e);
              }
            }
          }
        }
        if (payload.type === "message" && payload.messageType === "log") {
          const ev = String(message.ev ?? "");
          const text = String(message.message ?? "").trim();
          const bucket = inferBucketFromMessage(payload.sessionId, message, "route");
          const meta = getRunMeta(payload.sessionId);
          const chestsOpened = typeof message.chestsOpened === "number" ? message.chestsOpened : null;
          const eggsPicked = typeof message.eggsPicked === "number" ? message.eggsPicked : null;

          if (chestsOpened !== null && chestsOpened >= 0) {
            if (meta) meta.collectedChests = Math.max(meta.collectedChests, chestsOpened);
            updateAutomationTelemetry(bucket, (prev) => ({
              ...prev,
              startedAtMs: prev.startedAtMs ?? Date.now(),
              collectedLabel: "宝箱",
              collectedCount: Math.max(prev.collectedCount ?? 0, chestsOpened),
            }));
          }
          if (eggsPicked !== null && eggsPicked >= 0) {
            if (meta) meta.collectedEggs = Math.max(meta.collectedEggs, eggsPicked);
            updateAutomationTelemetry(bucket, (prev) => ({
              ...prev,
              startedAtMs: prev.startedAtMs ?? Date.now(),
              collectedLabel: "奇波蛋",
              collectedCount: Math.max(prev.collectedCount ?? 0, eggsPicked),
            }));
          }

          if (ev === "collection_summary" && text) {
            const elapsedSec = typeof message.elapsedSec === "number" ? message.elapsedSec : null;
            const summaryLine =
              elapsedSec !== null && !text.includes("用时")
                ? `${text} · 用时 ${formatDurationZh(elapsedSec * 1000)}`
                : text;
            updateAutomationTelemetry(bucket, (prev) => ({
              ...prev,
              endedAtMs: Date.now(),
            }));
            pushAutomationLiveLog(summaryLine, "info", bucket, "summary");
            useAppStore.getState().appendLog("autotask", summaryLine, "info");
          } else if (ev === "collect" && ((chestsOpened !== null && chestsOpened > 0) || (eggsPicked !== null && eggsPicked > 0)) && text) {
            pushAutomationLiveLog(text, "info", bucket, "collect-hit");
            useAppStore.getState().appendLog("autotask", text, "info");
          } else if (ev === "round_complete" && text) {
            useAppStore.getState().appendLog("autotask", text, "info");
          }
        }
      }));
    return () => { void off.then((unlisten) => unlisten()); };
  }, []);
  const initialize = useAppStore((s) => s.initialize);
  const pollBoundWindow = useAppStore((s) => s.pollBoundWindow);
  const [openUpdater, setOpenUpdater] = useState(false);
  const activeModule = useAppStore((s) => s.activeModule);
  const toastMessage = useAppStore((s) => s.toastMessage);
  const accountSync = useAppStore((s) => s.accountSync);
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const pauseAllTasks = useAppStore((s) => s.pauseAllTasks);
  const [compactFloatingMap, setCompactFloatingMap] = useState(false);

  useEffect(() => {
    void initialize().then(() => taskQueueRunner.listenForChildQueue()).catch(console.error);
    taskQueueRunner.startScheduler();
  }, [initialize]);

  // Poll bound game window liveness every 3s
  useEffect(() => {
    const id = window.setInterval(() => {
      void pollBoundWindow();
    }, 3000);
    return () => window.clearInterval(id);
  }, [pollBoundWindow]);

  // Subscribe to real WGC Special Kibo Monitor, Stamina, Map, Gacha, AutoTask & Global Error events for unified diagnostics
  useEffect(() => {
    let disposed = false;
    const unlisteners: Array<() => void> = [];
    const registerUnlisten = (fn: () => void) => {
      if (disposed) {
        fn();
      } else {
        unlisteners.push(fn);
      }
    };
    const lastMapState = { value: "" };

    void nativeBridge
      .subscribeStarMonitorCount((todayCount) => {
        useAppStore.setState(({ starMonitor }) => ({ starMonitor: { ...starMonitor, todayCount } }));
      })
      .then(registerUnlisten);

    void nativeBridge
      .subscribeStarAlert((starState) => {
        useAppStore.setState({ starMonitor: starState });
        if (!starState.alertActive) {
          stopAlarmSound();
          return;
        }
        useAppStore
          .getState()
          .appendLog(
            "monitor",
            `触发特殊奇波提醒（区域：${starState.lastRegion ?? "未知"}，今日累计 ${starState.todayCount}）`,
            "warn",
          );
        const { alarmRules, settings } = useAppStore.getState();
        const rule = alarmRules.find((r) => r.category === "star_monitor");
        playBuiltinSound(
          rule?.soundFile ?? "builtin:rare-alert",
          rule?.volume ?? settings.alarmVolume,
          rule?.repeatCount ?? 3,
        );
      })
      .then(registerUnlisten);

    void mapBridge
      .subscribeLivePosition((snap) => {
        const key = `${snap.state}:${snap.message}`;
        if (key !== lastMapState.value && snap.message) {
          lastMapState.value = key;
          const level =
            snap.state === "error" ? "error" : snap.state === "waiting" ? "warn" : "info";
          const detail =
            snap.state === "tracking" && snap.region && snap.x !== null && snap.y !== null
              ? `${snap.message} (${snap.region}: ${Math.round(snap.x)}, ${Math.round(snap.y)})`
              : snap.message;
          useAppStore.getState().appendLog("map", detail, level);
        }
      })
      .then(registerUnlisten);

    void gachaBridge
      .subscribeOcrProgress((status) => {
        if (status.message) {
          useAppStore
            .getState()
            .appendLog(
              "gacha",
              `[第 ${status.page} 页] ${status.message}`,
              status.state === "error" ? "error" : "info",
            );
        }
      })
      .then(registerUnlisten);

    const lastKiboMsg = { value: "" };
    void kiboBridge
      .subscribeCodexScanProgress((status) => {
        if (status.message && `${status.state}:${status.message}` !== lastKiboMsg.value) {
          lastKiboMsg.value = `${status.state}:${status.message}`;
          const level =
            status.state === "error"
              ? "error"
              : status.state === "stopped"
                ? "warn"
                : "info";
          useAppStore
            .getState()
            .appendLog("kibo", `${status.message}（已采集 ${status.scanned} 条）`, level);
        }
      })
      .then(registerUnlisten);

    const activeStandaloneTask = {
      running: false,
      taskId: "",
      startedAt: 0,
      stepIndex: 0,
      totalSteps: 0,
    };

    const standaloneTaskLabel = (taskId: string): string => {
      if (taskId.startsWith("map_boss")) return "刷地图 Boss";
      if (taskId.startsWith("homestead_capture")) return "抓取毕业奇波";
      if (taskId.startsWith("homestead_dispatch")) return "家园奇波派驻";
      if (taskId.startsWith("silver_farm")) return "刷奇波技能";
      return taskId || "自动任务";
    };

    void autoTaskBridge
      .subscribeUpdates((status) => {
        if (status.message) {
          const level =
            status.fsmState === "ERROR"
              ? "error"
              : status.fsmState === "SUSPENDED_CHECKPOINT" || status.fsmState === "L1_RETRY" || status.fsmState === "L2_RECOVER"
                ? "warn"
                : "info";
          useAppStore.getState().appendLog("autotask", status.message, level);
        }

        if (status.running) {
          if (!activeStandaloneTask.running) {
            activeStandaloneTask.running = true;
            activeStandaloneTask.taskId = status.activeTaskId || "";
            activeStandaloneTask.startedAt = Date.now();
          }
          if (status.activeTaskId) activeStandaloneTask.taskId = status.activeTaskId;
          activeStandaloneTask.stepIndex = status.stepIndex;
          activeStandaloneTask.totalSteps = status.totalSteps;
        } else if (activeStandaloneTask.running) {
          activeStandaloneTask.running = false;
          if (!taskQueueRunner.getState().running) {
            const elapsedMs = Math.max(1000, Date.now() - activeStandaloneTask.startedAt);
            const label = standaloneTaskLabel(activeStandaloneTask.taskId);
            const done = status.fsmState === "DONE";
            const totalSteps = Math.max(activeStandaloneTask.totalSteps, status.totalSteps);
            const curStep = Math.max(activeStandaloneTask.stepIndex, status.stepIndex);
            const actualRun =
              totalSteps > 0
                ? `步骤 ${Math.min(curStep, totalSteps)}/${totalSteps}（${status.message || status.fsmState}）`
                : status.message || status.fsmState;
            void finalizeTaskRunAndMaybeExitChildSession({
              taskName: label,
              actualRun,
              completedItems: done ? [label] : [],
              incompleteItems: done ? [] : [`${label}（${status.message || status.fsmState}）`],
              elapsedMs,
              level: done ? "info" : "warn",
              autoExitChildSession: getAutoExitChildSession(),
              allowExit: done,
            });
          }
        }
      })
      .then(registerUnlisten);

    void nativeBridge
      .subscribeGlobalPauseHotkey((payload) => {
        void useAppStore.getState().pauseAllTasks(payload?.pausedTasks ?? []);
      })
      .then(registerUnlisten);

    void nativeBridge
      .subscribeActiveAccountChanged((nextSettings) => {
        void useAppStore.getState().applyActiveAccountChange(nextSettings);
      })
      .then(registerUnlisten);

    const onKeyDown = (ev: KeyboardEvent) => {
      if (matchesKey(ev, useAppStore.getState().settings.hotkeyEmergencyStop)) {
        ev.preventDefault();
        // Fallback when running in preview mode without Rust global key listener
        if (!("__TAURI_INTERNALS__" in window)) {
          void useAppStore.getState().pauseAllTasks([]);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);

    const onError = (ev: ErrorEvent) => {
      useAppStore.getState().appendLog("system", `界面错误：${ev.message}`, "error");
    };
    const onRejection = (ev: PromiseRejectionEvent) => {
      useAppStore.getState().appendLog("system", `未处理异步异常：${String(ev.reason)}`, "error");
    };
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);

    return () => {
      disposed = true;
      for (const fn of unlisteners) fn();
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
    };
  }, []);

  useEffect(() => {
    if (activeModule !== "settings") setOpenUpdater(false);
  }, [activeModule]);

  const hideShellChrome = compactFloatingMap && activeModule === "map";

  return (
    <div className="az-shell-bg h-full w-full flex flex-col text-[var(--text-primary)]">
      {!hideShellChrome && <GlobalTopBar />}
      <StarAlertBanner />
      {!hideShellChrome && <QueuePauseNotice />}
      {!hideShellChrome && <UpdateNotice open={() => {
        setOpenUpdater(true);
        useAppStore.getState().setActiveModule("settings");
      }} />}
      {accountSync.running && (
        <div
          role="status"
          className="shrink-0 px-4 py-2 border-b flex flex-wrap items-center justify-between gap-3 text-[13px]"
          style={{
            backgroundColor: "var(--bg-active)",
            borderColor: "var(--accent)",
            color: "var(--text-primary)",
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <Loader2 className="w-4 h-4 text-[var(--accent)] animate-spin shrink-0" />
            <span className="font-bold text-[var(--accent)] shrink-0">
              {accountSync.message}
            </span>
            <span className="text-[var(--text-secondary)] truncate">{accountSync.detail}</span>
          </div>
          <button
            type="button"
            onClick={() => void pauseAllTasks()}
            className="h-7 px-2.5 rounded-lg text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer shrink-0"
            style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
          >
            <Square className="w-3 h-3" />
            <span>暂停 ({pauseKey})</span>
          </button>
        </div>
      )}

      <div className="flex-1 min-h-0 flex overflow-hidden">
        {!hideShellChrome && <Sidebar />}
        <main key={activeModule} className="az-view-enter flex-1 min-w-0 h-full overflow-hidden">
          <Suspense fallback={<div role="status" className="p-4 text-sm">正在加载页面…</div>}>
            {activeModule === "home" ? (
              <HomeDashboardView />
            ) : activeModule === "map" ? (
              <MapAssistantView
                compactFloating={compactFloatingMap}
                onToggleCompactFloating={() => setCompactFloatingMap((v) => !v)}
              />
            ) : activeModule === "gacha" ? (
              <Suspense
                fallback={
                  <div className="h-full flex items-center justify-center text-xs text-[var(--text-muted)]">
                    正在加载抽卡分析与可视化图表...
                  </div>
                }
              >
                <GachaAnalyzerView />
              </Suspense>
            ) : activeModule === "kibo" ? (
              <KiboCodexView />
            ) : activeModule === "encyclopedia" ? (
              <AllThingsCodexView />
            ) : activeModule === "star_calendar" ? (
              <StarCalendarView />
            ) : activeModule === "character" ? (
              <CharacterGuideView />
            ) : activeModule === "equipment" ? (
              <div className="h-full w-full flex flex-col overflow-hidden px-6 py-5">
                <EquipmentCodexView />
              </div>
            ) : activeModule === "autotask" ? (
              <AutoTaskView />
            ) : activeModule === "child_session" ? (
              <ChildSessionView />
            ) : activeModule === "cloud_player" ? (
              <CloudPlayerView />
            ) : activeModule === "optimizer" ? (
              <PerfOptimizerView />
            ) : activeModule === "gamedata" ? (
              <GameDataView />
            ) : activeModule === "route_editor" ? (
              <div className="h-full w-full flex flex-col overflow-hidden px-5 py-4">
                <AutomationView tab="editor" />
              </div>
            ) : activeModule === "logs" ? (
              <LogsView />
            ) : activeModule === "about" ? (
              <AboutView />
            ) : (
              <SettingsView openUpdater={openUpdater} onOpened={() => setOpenUpdater(false)} />
            )}
          </Suspense>
        </main>
      </div>

      <CommandPalette />
      {toastMessage && (
        <div
          role="status"
          className="az-glass-popover az-toast-in fixed bottom-4 right-4 z-50 px-4 py-2.5 rounded-xl border text-[13px] font-medium"
          style={{
            borderColor: "var(--border-strong)",
            color: "var(--text-primary)",
          }}
        >
          {toastMessage}
        </div>
      )}
    </div>
  );
}

export default App;
