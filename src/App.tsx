import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Loader2, Square } from "lucide-react";
import { GlobalTopBar } from "@/components/GlobalTopBar";
import { Sidebar } from "@/components/Sidebar";
import { StarAlertBanner } from "@/components/StarAlertBanner";
import { HomeDashboardView } from "@/modules/HomeDashboardView";
import { playBuiltinSound, stopAlarmSound } from "@/services/audioAlert";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { gachaBridge } from "@/services/gachaBridge";
import { kiboBridge } from "@/services/kiboBridge";
import { mapBridge } from "@/services/mapBridge";
import { nativeBridge } from "@/services/nativeBridge";
import { staminaBridge } from "@/services/staminaBridge";
import { matchesKey } from "@/utils/hotkeys";
import { useAppStore } from "@/stores/useAppStore";
import { isWithinQuietHours, projectStamina } from "@/utils/gameTime";

const AutoTaskView = lazy(() =>
  import("@/modules/autotask/AutoTaskView").then((m) => ({ default: m.AutoTaskView })),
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
const KiboCodexView = lazy(() =>
  import("@/modules/kibo/KiboCodexView").then((m) => ({ default: m.KiboCodexView })),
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
const StaminaScheduleView = lazy(() =>
  import("@/modules/stamina/StaminaScheduleView").then((m) => ({ default: m.StaminaScheduleView })),
);
const GachaAnalyzerView = lazy(() =>
  import("@/modules/gacha/GachaAnalyzerView").then((m) => ({ default: m.GachaAnalyzerView })),
);

export function App() {
  const initialize = useAppStore((s) => s.initialize);
  const pollBoundWindow = useAppStore((s) => s.pollBoundWindow);
  const activeModule = useAppStore((s) => s.activeModule);
  const toastMessage = useAppStore((s) => s.toastMessage);
  const accountSync = useAppStore((s) => s.accountSync);
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const pauseAllTasks = useAppStore((s) => s.pauseAllTasks);
  const [compactFloatingMap, setCompactFloatingMap] = useState(false);
  const staminaAlertFiredAnchorRef = useRef<number | null>(null);

  useEffect(() => {
    void initialize();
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

    void staminaBridge
      .subscribeSyncStatus((sync) => {
        const store = useAppStore.getState();
        store.setStaminaSync(sync);
        if (sync.message) {
          store.appendLog(
            "stamina",
            sync.message,
            sync.state === "error" ? "error" : "info",
          );
        }
      })
      .then(registerUnlisten);

    void staminaBridge
      .subscribeProfileUpdated((profile) => {
        const store = useAppStore.getState();
        store.setStaminaProfile(profile);
        store.appendLog("stamina", `体力已自动校准：${profile.currentValue} / ${profile.maxValue}`, "info");
        store.notify(`已自动校准当前体力：${profile.currentValue} / ${profile.maxValue}`);
      })
      .then(registerUnlisten);

    void staminaBridge
      .subscribeResourceUpdateProgress((p) => {
        useAppStore
          .getState()
          .appendLog("stamina", `更新数据 [${p.step}/${p.total}] ${p.message}`, "info");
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

  // Background stamina threshold alarm checker (runs every 60s across all tabs)
  useEffect(() => {
    const checkStaminaAlarm = async () => {
      const { settings, alarmRules, notify } = useAppStore.getState();
      const profile = await staminaBridge.loadProfile();
      if (!profile.alertEnabled) return;
      const proj = projectStamina(
        profile.currentValue,
        profile.maxValue,
        profile.regenSeconds,
        profile.anchorUtcMs,
        Date.now(),
      );
      if (
        proj.current >= profile.alertThreshold &&
        staminaAlertFiredAnchorRef.current !== profile.anchorUtcMs
      ) {
        staminaAlertFiredAnchorRef.current = profile.anchorUtcMs;
        const quiet =
          settings.quietHoursEnabled &&
          isWithinQuietHours(new Date(), settings.quietHoursStart, settings.quietHoursEnd);
        if (!quiet) {
          const rule = alarmRules.find((r) => r.category === "stamina");
          if (!rule || rule.enabled) {
            playBuiltinSound(
              rule?.soundFile ?? "builtin:chime",
              rule?.volume ?? settings.alarmVolume,
              rule?.repeatCount ?? 2,
            );
          }
        }
        notify(`体力提醒：当前推算体力已达 ${proj.current} / ${profile.maxValue}`);
      }
    };
    const id = window.setInterval(() => void checkStaminaAlarm(), 60_000);
    return () => window.clearInterval(id);
  }, []);

  const hideShellChrome = compactFloatingMap && activeModule === "map";

  return (
    <div className="az-shell-bg h-full w-full flex flex-col text-[var(--text-primary)]">
      {!hideShellChrome && <GlobalTopBar />}
      <StarAlertBanner />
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
            ) : activeModule === "star_calendar" ? (
              <StarCalendarView />
            ) : activeModule === "character" ? (
              <CharacterGuideView />
            ) : activeModule === "equipment" ? (
              <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)] px-6 py-5">
                <EquipmentCodexView />
              </div>
            ) : activeModule === "stamina" ? (
              <StaminaScheduleView />
            ) : activeModule === "autotask" ? (
              <AutoTaskView />
            ) : activeModule === "gamedata" ? (
              <GameDataView />
            ) : activeModule === "logs" ? (
              <LogsView />
            ) : activeModule === "about" ? (
              <AboutView />
            ) : (
              <SettingsView />
            )}
          </Suspense>
        </main>
      </div>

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
