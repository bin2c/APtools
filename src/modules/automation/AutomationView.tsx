import { MapBossPanel } from "../autotask/MapBossPanel";
import { loadAutoCombatConfig } from "../autotask/autoCombatConfig";
import { useTaskPanel } from "../autotask/useTaskPanel";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { isTauriRuntime } from "@/services/nativeBridge";
import { RefreshCw, Route as RouteIcon, Square } from "lucide-react";
import { automationBridge } from "@/services/automationBridge";
import { useAppStore } from "@/stores/useAppStore";
import type {
  AutomationCapabilities,
  AutomationEventPayload,
  AutomationRoute,
  AutomationSessionInfo,
  AutomationStartRequest,
  RoutesFile,
} from "@/types/automation";
import { RouteEditor } from "./RouteEditor";
import { SessionPreviewPanel } from "./SessionPreviewPanel";
import { TaskConfigPanel, type LiveLogEntry, type LiveTelemetry } from "./TaskConfigPanel";
import { useRouteRecorder } from "./useRouteRecorder";
import { errorText } from "./automationUi";
import { isActiveSession, levelLabel, taskLabel, validateRoutesFile } from "./routeEditorMath";

type PanelTab = "route" | "boss" | "shiny" | "editor";

const AUTOMATION_SELECTION_KEY = "aptools_automation_selection_v1";

interface SavedAutomationSelection {
  routeId?: string;
  shinyRouteId?: string;
  shinyMode?: "fast" | "clear";
  maxRounds?: number;
  shinyRounds?: number;
  shinyInfinite?: boolean;
}

function loadSavedSelection(): SavedAutomationSelection {
  try {
    const raw = localStorage.getItem(AUTOMATION_SELECTION_KEY);
    if (raw) return JSON.parse(raw) as SavedAutomationSelection;
  } catch {
    // ignore corrupted storage
  }
  return {};
}

function saveSelection(patch: SavedAutomationSelection): void {
  try {
    const prev = loadSavedSelection();
    localStorage.setItem(AUTOMATION_SELECTION_KEY, JSON.stringify({ ...prev, ...patch }));
  } catch {
    // ignore storage quota errors
  }
}

export function AutomationView({ tab }: { tab: PanelTab }) {
  const notify = useAppStore((state) => state.notify);
  const bossPanel = useTaskPanel("map_boss");
  const bossRunning = bossPanel.status.running && !!bossPanel.status.activeTaskId?.startsWith("map_boss");
  const [caps, setCaps] = useState<AutomationCapabilities | null>(null);
  const [routesFile, setRoutesFile] = useState<RoutesFile | null>(null);
  const [routesDirty, setRoutesDirty] = useState(false);
  const [savingRoutes, setSavingRoutes] = useState(false);
  const [sessions, setSessions] = useState<AutomationSessionInfo[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState("");
  const [shinyAlert, setShinyAlert] = useState<{ sessionId: string; message: string } | null>(null);
  const [liveLogs, setLiveLogs] = useState<LiveLogEntry[]>([]);
  const [liveTelemetry, setLiveTelemetry] = useState<LiveTelemetry>({
    coord: "待定位",
    teleport: "未指定",
    moveMode: "待检测",
    progress: "-",
  });
  const logSeqRef = useRef(1);

  const pushLiveLog = useCallback((text: string, level: "info" | "warn" | "error" = "info") => {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    const id = logSeqRef.current++;
    setLiveLogs((prev) => [...prev.slice(-119), { id, time: `${hh}:${mm}:${ss}`, level, text }]);
  }, []);
  const [levelChoice, setLevelChoice] = useState("auto");
  const initialSel = useMemo(() => loadSavedSelection(), []);
  const [routeId, setRouteId] = useState(() => initialSel.routeId ?? "");
  const [shinyRouteId, setShinyRouteId] = useState(() => initialSel.shinyRouteId ?? "");
  const [maxRounds, setMaxRounds] = useState(() => initialSel.maxRounds ?? 1);
  const [shinyRounds, setShinyRounds] = useState(() => initialSel.shinyRounds ?? 20);
  const [shinyInfinite, setShinyInfinite] = useState(() => initialSel.shinyInfinite ?? true);
  const [shinyMode, setShinyMode] = useState<"fast" | "clear">(() => initialSel.shinyMode ?? "clear");

  useEffect(() => {
    saveSelection({ routeId, shinyRouteId, shinyMode, maxRounds, shinyRounds, shinyInfinite });
  }, [routeId, shinyRouteId, shinyMode, maxRounds, shinyRounds, shinyInfinite]);
  const [startTeleportChoice, setStartTeleportChoice] = useState("route");
  const [autoSwitchTeam, setAutoSwitchTeam] = useState(false);
  const [starting, setStarting] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const applyRecordedRoute = useCallback((incoming: AutomationRoute) => {
    setRoutesFile((previous) => {
      if (!previous) return { version: 1, canvas: 8192, routes: [incoming] };
      const exists = previous.routes.some((item) => item.id === incoming.id);
      return {
        ...previous,
        routes: exists ? previous.routes.map((item) => (item.id === incoming.id ? incoming : item)) : [...previous.routes, incoming],
      };
    });
    setRoutesDirty(true);
  }, []);
  const recorder = useRouteRecorder(applyRecordedRoute);

  const upsertSession = useCallback((session: AutomationSessionInfo) => {
    setSessions((previous) => {
      const exists = previous.some((item) => item.id === session.id);
      const next = exists ? previous.map((item) => (item.id === session.id ? session : item)) : [session, ...previous];
      return next.sort((a, b) => b.createdAtMs - a.createdAtMs);
    });
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const list = await automationBridge.listSessions();
      setSessions(list);
    } catch (error) {
      setMessage(errorText(error));
    }
  }, []);

  const refreshCapabilities = useCallback(async () => {
    setRefreshing(true);
    try {
      const next = await automationBridge.refreshCapabilities();
      setCaps(next);
      notify("运行方式已重新检测");
    } catch (error) {
      setMessage(errorText(error));
    } finally {
      setRefreshing(false);
    }
  }, [notify]);

  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const [capabilities, file, list] = await Promise.all([
          automationBridge.getCapabilities(),
          automationBridge.getRoutes(),
          automationBridge.listSessions(),
        ]);
        if (!alive) return;
        setCaps(capabilities);
        setRoutesFile(file);
        const normalRoutes = file.routes.filter((item) => item.type !== "shiny" && item.id !== "xysg_butterfly_shiny");
        const shinyRoutes = file.routes.filter((item) => item.type === "shiny" || item.id === "xysg_butterfly_shiny");
        const savedSel = loadSavedSelection();
        const savedRoute = savedSel.routeId ? normalRoutes.find((item) => item.id === savedSel.routeId) : undefined;
        const first = savedRoute ?? normalRoutes.find((item) => item.region === "xysg") ?? normalRoutes[0];
        setRouteId(first?.id ?? "");
        const savedShiny = savedSel.shinyRouteId ? shinyRoutes.find((item) => item.id === savedSel.shinyRouteId) : undefined;
        const shinyDefault =
          savedShiny
          ?? shinyRoutes.find((item) => item.id === "xysg_butterfly_shiny")
          ?? shinyRoutes[0];
        setShinyRouteId(shinyDefault?.id ?? "");
        if (!savedSel.shinyMode && shinyDefault?.segments?.some((seg) => seg.action === "scan_and_fight")) {
          setShinyMode("clear");
        }
        setSessions(list);
        if (list[0]) setSelectedSessionId(list[0].id);
      } catch (error) {
        if (alive) setMessage(errorText(error));
      }
    })();
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    let alive = true;
    let unlisten: (() => void) | null = null;
    void automationBridge
      .subscribe((payload: AutomationEventPayload) => {
        if (!alive) return;
        if (payload.type === "session" && payload.session) {
          upsertSession(payload.session);
        } else if (payload.type === "message" && payload.message) {
          const messageType = payload.messageType ?? "";
          const kind = typeof payload.message.kind === "string" ? payload.message.kind : "";
          const msgObj = payload.message as Record<string, unknown>;
          if (messageType === "status" && typeof msgObj.waypoint === "number"
              && typeof msgObj.totalWaypoints === "number") {
            const wp = Math.min(msgObj.waypoint + 1, msgObj.totalWaypoints);
            const progress = "第 " + String(msgObj.round ?? 1) + " 轮 · " + wp + "/" + msgObj.totalWaypoints;
            setLiveTelemetry((previous) => ({ ...previous, progress }));
          }
          if (messageType === "log") {
            const text = String(msgObj.message ?? "");
            const ev = String(msgObj.ev ?? "");
            const lvl = msgObj.level === "error" ? "error" : msgObj.level === "warn" ? "warn" : "info";
            const modeLabels: Record<string, string> = { walk: "步行", mount: "地面坐骑", fly: "飞行坐骑", combat_grounded: "战斗步行" };
            if (ev === "following") {
              const pose = Array.isArray(msgObj.pose) ? msgObj.pose : null;
              const wp = typeof msgObj.waypoint === "number" ? msgObj.waypoint + 1 : "-";
              const totalWp = msgObj.totalWaypoints ?? "-";
              const hErr = typeof msgObj.headingError === "number" ? `${msgObj.headingError >= 0 ? "+" : ""}${Math.round(msgObj.headingError)}°` : "-";
              const fwd = msgObj.forward ? "前进" : "转向";
              const coordStr = pose && pose.length >= 2 ? `(${pose[0]}, ${pose[1]})` : "定位中";
              setLiveTelemetry((prev) => ({ ...prev, coord: coordStr, progress: `${wp}/${totalWp} · ${fwd} ${hErr}` }));
              pushLiveLog(`坐标 ${coordStr} · 路点 ${wp}/${totalWp} · 偏差 ${hErr} · ${fwd}`);
            } else if (ev === "mount_ready" || ev === "segment_ready") {
              const modeKey = String(msgObj.mode ?? msgObj.mountState ?? "");
              const modeCn = modeLabels[modeKey] ?? (modeKey || "待检测");
              setLiveTelemetry((prev) => ({ ...prev, moveMode: modeCn }));
              pushLiveLog(`切换移动方式：${modeCn}${msgObj.reason ? `（${String(msgObj.reason)}）` : ""}`);
            } else if (ev === "start_align") {
              const anchor = String(msgObj.anchor ?? "");
              if (anchor) setLiveTelemetry((prev) => ({ ...prev, teleport: anchor }));
              const stage = String(msgObj.stage ?? "");
              if (stage === "done") {
                pushLiveLog(msgObj.ok ? "传送操作完成，正在确认位置" : "起点传送失败，已停止跑图", msgObj.ok ? "info" : "warn");
              } else if (stage === "verified") {
                pushLiveLog("已确认到达指定信标，开始跑图");
              } else if (["unverified", "timeout", "recovery_failed"].includes(stage)) {
                const next = msgObj.nextStep ? `（下一步：${String(msgObj.nextStep)}）` : "";
                pushLiveLog(`未能确认传送到达，已停止跑图${next}`, "warn");
              } else {
                pushLiveLog(`正在传送至起始点 ${anchor || "默认起点"}${msgObj.nextStep ? `（下一步：${String(msgObj.nextStep)}）` : ""}`);
              }
            } else if (ev === "escape") {
              pushLiveLog(`检测到卡点，执行脱困动作：${String(msgObj.action ?? "")}`, "warn");
            } else if (ev === "mount_failed") {
              pushLiveLog(`切换坐骑失败（${String(msgObj.reason ?? "超时")}），将保持当前方式继续`, "warn");
            } else if (ev === "altitude_start") {
              const dir = String(msgObj.direction ?? "") === "down" ? "下降" : "升高";
              pushLiveLog(`正在按录制时长${dir}（${Number(msgObj.duration ?? 0).toFixed(2)} 秒）`);
            } else if (ev === "altitude_done") {
              const verified = String(msgObj.status) === "verified";
              const evidence = String(msgObj.evidence ?? "");
              const limitation = evidence === "scene_assets_unavailable" ? "（缺少本地场景图，仅按录制时长执行，高度待核验）" : "";
              pushLiveLog(verified ? "升降动作已通过场景核验" : `升降动作已按实际时钟执行${limitation}`, verified ? "info" : "warn");
            } else if (ev === "altitude_failed") {
              pushLiveLog(`关键升降动作未完成：${String(msgObj.reason ?? "请检查高度证据")}（下一步：${String(msgObj.nextStep ?? "已停止推进")}）`, "warn");
            } else if (ev === "shiny_scan") {
              const stage = String(msgObj.stage ?? "");
              const labels: Record<string, string> = {
                start: "开始按实测方向覆盖扫视", turn: "正在补看最大遗漏方向", observe: "已确认一个有效观察方向",
                lock_request: "正在确认目标锁定", fight_start: "开始清场战斗", fight_done: "清场战斗结束，正在重新观察",
                done: "方向覆盖已达到要求", incomplete: "方向覆盖未达到要求", dismount: "正在准备下坐骑",
              };
              const gap = typeof msgObj.largestGap === "number" ? `，当前最大缺口 ${Math.round(msgObj.largestGap)}°` : "";
              const reasonMap: Record<string, string> = {
                coverage_gap_remaining: "仍存在未覆盖方向", budget_exhausted: "本点动作次数用完",
                time_budget_exhausted: "本点观察时间用完", no_valid_observation: "还没有测得有效方向",
                turn_not_confirmed: "转向后画面未确认生效",
              };
              const reasonKey = String(msgObj.reason ?? "");
              const tail = reasonKey ? `：${reasonMap[reasonKey] ?? reasonKey}` : "";
              pushLiveLog(`${labels[stage] ?? "扫视进度"}${gap}${tail}`, stage === "incomplete" ? "warn" : "info");
            } else if (ev === "altitude_pause") {
              pushLiveLog("已释放升降按键并暂停计时");
            } else if (ev === "altitude_release") {
              pushLiveLog("已释放升降按键");
            } else if (ev === "relocked") {
              const pose = Array.isArray(msgObj.pose) ? msgObj.pose : null;
              pushLiveLog(`已重新定位${pose && pose.length >= 2 ? ` (${pose[0]}, ${pose[1]})` : ""}`);
            } else if (ev === "starting") {
              pushLiveLog(`开始执行路线：${String(msgObj.routeName ?? "")}`);
            } else if (ev === "locating") {
              pushLiveLog(msgObj.message ? String(msgObj.message) : "正在定位当前位置…");
            } else if (ev === "paused" || ev === "emergency_stop") {
              pushLiveLog(ev === "paused" ? `已暂停：${String(msgObj.reason ?? "")}` : "已急停并释放所有按键", "warn");
            } else if (msgObj.stage === "beacon_selected") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              const bName = String(fields.beacon ?? "");
              if (bName) setLiveTelemetry((prev) => ({ ...prev, teleport: bName }));
              pushLiveLog(`准备传送至信标：${bName || "最近信标"}`);
            } else if (msgObj.stage === "bigmap_retry") {
              pushLiveLog("等待大地图加载，重新查找信标…");
            } else if (msgObj.stage === "bigmap_drag") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              pushLiveLog(`大地图自动拖图定位「${String(fields.beacon ?? "")}」（第 ${String(fields.step ?? 1)} 次）`);
            } else if (msgObj.stage === "bigmap_locked") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              pushLiveLog(`已在大地图精准锁定「${String(fields.beacon ?? "")}」，准备点击传送`);
            } else if (msgObj.stage === "teleport_failed") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              const reasons: Record<string, string> = {
                beacon_not_found: "大地图上未找到指定信标", unknown_beacon: "所选信标不属于当前区域",
                transport_button_not_found: "未找到传送按钮", loading_timeout: "传送加载超时",
                map_open_timeout: "打开大地图超时", dialog_timeout: "未看到传送确认框",
              };
              pushLiveLog(reasons[String(fields.reason)] ?? "传送操作未完成", "warn");
            } else if (text) {
              const next = typeof msgObj.nextStep === "string" && msgObj.nextStep ? `（下一步：${msgObj.nextStep}）` : "";
              pushLiveLog(`${text}${next}`, lvl);
            }
          } else if (messageType === "result") {
            pushLiveLog(msgObj.status === "teleport_failed" ? "任务结束，未能传送到指定位置" : `任务结束：${String(msgObj.status ?? "finished")}`);
          } else if (messageType === "error") {
            pushLiveLog(`异常：${String(msgObj.message ?? "未知错误")}`, "error");
          }
          if (messageType === "alert" && (kind === "shiny_found" || kind === "shiny")) {
            const sessionId = payload.sessionId ?? "";
            setShinyAlert({ sessionId, message: String(payload.message.message ?? "发现星彩，已停止并松开按键") });
            pushLiveLog(String(payload.message.message ?? "发现星彩，已停止并松开按键"), "warn");
            if (sessionId) setSelectedSessionId(sessionId);
            void refreshSessions();
          }
        }
      })
      .then((fn) => {
        if (alive) unlisten = fn;
        else fn();
      });
    return () => {
      alive = false;
      if (unlisten) unlisten();
    };
  }, [refreshSessions, upsertSession]);

  useEffect(() => {
    const timer = window.setInterval(() => void refreshSessions(), 1200);
    return () => window.clearInterval(timer);
  }, [refreshSessions]);

  const selectedSession = useMemo(() => sessions.find((item) => item.id === selectedSessionId) ?? sessions.find(isActiveSession) ?? sessions[0] ?? null, [selectedSessionId, sessions]);

  useEffect(() => {
    if (!selectedSessionId && sessions[0]) setSelectedSessionId(sessions[0].id);
  }, [sessions, selectedSessionId]);

  const handleSaveRoutes = async () => {
    if (!routesFile) return;
    const error = validateRoutesFile(routesFile);
    if (error) { notify(error); return; }
    setSavingRoutes(true);
    try {
      await automationBridge.saveRoutes(routesFile);
      setRoutesDirty(false);
      notify("路线方案已保存");
    } catch (err) {
      notify(`保存失败：${errorText(err)}`);
      setMessage(errorText(err));
    } finally { setSavingRoutes(false); }
  };

  const handleStart = async (task: "route" | "shiny", freshStart = false) => {
    setStarting(true);
    setMessage(null);
    try {
      const combatCfg = loadAutoCombatConfig();
      const activeRoute = routesFile?.routes.find((r) => r.id === (task === "route" ? routeId : shinyRouteId));
      const effectiveShinyMode: "fast" | "clear" =
        task === "shiny" && activeRoute?.segments?.some((seg) => seg.action === "scan_and_fight") && shinyMode === "clear"
          ? "clear"
          : shinyMode;
      if (task === "shiny" && effectiveShinyMode === "clear" && !combatCfg.enabled) {
        throw new Error("清怪刷闪需要开启「自动战斗」全局总开关，请先在侧栏最下方「自动战斗」页开启");
      }
      const classSlotsForTask =
        task === "shiny"
          ? (combatCfg.enabled ? combatCfg.slotClasses.join(",") : "disabled")
          : (combatCfg.enabled && combatCfg.enableInAutoRoute ? combatCfg.slotClasses.join(",") : "disabled");
      const request: AutomationStartRequest = {
        task,
        level: levelChoice,
        autoSwitchTeam,
        freshStart,
        classSlots: classSlotsForTask,
      };
      const hasExplicitSegments = Boolean(activeRoute?.segments?.length);
      const firstSegMode = activeRoute?.segments?.[0]?.mode;
      if (task === "route") {
        if (!routeId) throw new Error("请先选择或新建一条路线");
        request.routeId = routeId;
        request.maxRounds = Math.max(1, Math.floor(maxRounds));
        if (!hasExplicitSegments) request.mountMode = "fly";
        if (startTeleportChoice !== "route") request.startTeleportId = startTeleportChoice;
      } else if (task === "shiny") {
        if (!shinyRouteId) throw new Error("请先选择或新建一条路线");
        request.routeId = shinyRouteId;
        request.maxRounds = shinyInfinite ? 99999 : Math.max(1, Math.floor(shinyRounds));
        request.shinyMode = shinyMode;
        if (!hasExplicitSegments) request.mountMode = "fly";
      }
      {
        const effectiveTp = startTeleportChoice === "none" ? "原地开跑" : (startTeleportChoice !== "route" ? startTeleportChoice : (activeRoute?.startTeleportId || "无固定信标"));
        const moveLabel = hasExplicitSegments
          ? (firstSegMode === "walk" ? "步行" : firstSegMode === "mount" ? "坐骑" : "飞行坐骑")
          : "飞行坐骑";
        setLiveTelemetry({
          coord: "定位中…",
          teleport: effectiveTp,
          moveMode: moveLabel,
          progress: `0/${activeRoute?.segments?.length ? activeRoute.segments.reduce((s, seg) => s + seg.waypoints.length, 0) : (activeRoute?.waypoints.length ?? 0)}`,
        });
        pushLiveLog(`启动${taskLabel(task)}：${activeRoute?.name ?? request.routeId ?? ""}`);
      }
      const info = await automationBridge.start(request);
      upsertSession(info);
      setSelectedSessionId(info.id);
      const mode = levelLabel(info.level, caps);
      const reason = info.fallbackReason;
      pushLiveLog("实际运行方式为" + mode + (reason ? "，回退原因为" + reason : ""), reason ? "warn" : "info");
      notify(taskLabel(task) + (reason ? "已回退到" : "已启动于") + mode);
    } catch (err) {
      const text = errorText(err);
      setMessage(text);
      notify(`启动失败：${text}`);
    } finally { setStarting(false); }
  };

  const handleStop = async (id: string) => {
    try {
      const info = await automationBridge.stop(id);
      upsertSession(info);
      notify("任务已停止，按键已释放");
      if (shinyAlert?.sessionId === id) setShinyAlert(null);
    } catch (err) { notify(`停止失败：${errorText(err)}`); }
  };

  const handleEmergencyStop = async () => {
    try {
      const [stopped] = await Promise.all([
        automationBridge.emergencyStop(),
        bossRunning ? autoTaskBridge.emergencyStop().then(bossPanel.onStatus) : Promise.resolve(),
      ]);
      const count = stopped + (bossRunning ? 1 : 0);
      notify(count > 0 ? `已发送急停，共 ${count} 个任务` : "当前没有运行中的任务");
      setShinyAlert(null);
      await refreshSessions();
    } catch (err) { notify(`急停失败：${errorText(err)}`); }
  };

  const handleTakeover = async (id: string) => {
    try {
      upsertSession(await automationBridge.takeover(id));
      notify("已切到游戏窗口，可手动捕捉");
    } catch (err) { notify(`接管失败：${errorText(err)}`); }
  };

  const handleResume = async (id: string) => {
    try {
      upsertSession(await automationBridge.resume(id));
      setShinyAlert(null);
      notify("已继续自动任务");
    } catch (err) { notify(`继续失败：${errorText(err)}`); }
  };

  const handleRestartFromStart = async (task: "route" | "shiny") => {
    const running = sessions.filter((item) => item.task === task && isActiveSession(item));
    for (const item of running) {
      try {
        const stopped = await automationBridge.stop(item.id);
        upsertSession(stopped);
      } catch {
        // Ignore stop race before fresh start.
      }
    }
    await handleStart(task, true);
  };

  const recommendedLabel = caps ? levelLabel(caps.recommendedLevel, caps) : "正在检测";
  const activeTabSession = useMemo(
    () => (tab === "editor" ? null : sessions.find((item) => item.task === tab && isActiveSession(item)) ?? null),
    [sessions, tab],
  );

  const f7StateRef = useRef({ tab, activeTabSession, starting, handleStart, handleStop });
  f7StateRef.current = { tab, activeTabSession, starting, handleStart, handleStop };

  useEffect(() => {
    if (!isTauriRuntime()) return;
    let alive = true;
    let unlisten: (() => void) | null = null;
    void listen("automation-f7-hotkey", () => {
      if (!alive) return;
      const cur = f7StateRef.current;
      if (cur.tab === "editor" || cur.tab === "boss" || cur.starting) return;
      if (cur.activeTabSession) {
        void cur.handleStop(cur.activeTabSession.id);
      } else {
        void cur.handleStart(cur.tab);
      }
    }).then((fn) => {
      if (alive) unlisten = fn;
      else fn();
    });
    return () => {
      alive = false;
      if (unlisten) unlisten();
    };
  }, []);
  const alertSessionActive = shinyAlert ? shinyAlert.sessionId : "";
  const alertSessionState = sessions.find((item) => item.id === alertSessionActive)?.state ?? "paused";

  return (
    <div className="flex-1 min-w-0 h-full flex flex-col overflow-hidden gap-4">
      <header className="shrink-0 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <RouteIcon className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[21px] font-bold">自动探索</h1>
        </div>
        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-[12px] text-[var(--text-secondary)]">
          {caps?.env.osLabel ?? "正在读取设备信息"} · {caps?.env.screenWidth ?? "-"} × {caps?.env.screenHeight ?? "-"}
        </div>
        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-[12px] text-[var(--text-secondary)]">
          推荐方式：<span className="font-semibold text-[var(--text-primary)]">{recommendedLabel}</span>
        </div>
        <div className="flex-1" />
        <button type="button" onClick={() => void refreshCapabilities()} disabled={refreshing}
          className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50 hover:border-[var(--accent)]">
          <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} /> 重新检测
        </button>
        <button type="button" onClick={() => void handleEmergencyStop()}
          className="h-9 px-4 rounded-xl text-[13px] font-bold flex items-center gap-1.5 cursor-pointer"
          style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}>
          <Square className="w-3.5 h-3.5" /> 立即急停
        </button>
      </header>

      {message ? (
        <div role="alert" className="shrink-0 rounded-xl border border-[var(--danger)] px-4 py-2.5 text-[12.5px] text-[var(--danger)] flex items-center justify-between gap-3">
          <span>{message}</span>
          <button type="button" className="cursor-pointer underline" onClick={() => setMessage(null)}>知道了</button>
        </div>
      ) : null}

      <div className="flex-1 min-h-0 flex gap-4 overflow-hidden">
        {tab === "boss" ? (
          <MapBossPanel {...bossPanel} />
        ) : tab === "editor" ? (
          <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-2">
            {routesDirty ? <div className="shrink-0 text-[12px] text-[var(--warning)]">路线有未保存的修改，请点击“保存路线”。</div> : null}
            <div className="flex-1 min-h-0">
              <RouteEditor routesFile={routesFile}
                onChange={(next) => {
                  setRoutesFile(next);
                  setRoutesDirty(true);
                  const first = next.routes.find((item) => item.region === "xysg") ?? next.routes[0];
                  if (!next.routes.some((item) => item.id === routeId)) setRouteId(first?.id ?? "");
                  if (!next.routes.some((item) => item.id === shinyRouteId)) setShinyRouteId(first?.id ?? "");
                }}
                onSave={() => void handleSaveRoutes()}
                onSaveImmediate={(next) => {
                  const err = validateRoutesFile(next);
                  if (err) return;
                  void automationBridge.saveRoutes(next).then(() => {
                    setRoutesDirty(false);
                    notify("路线已删除并保存");
                  }).catch(() => {});
                }}
                saving={savingRoutes} recorder={recorder} />
            </div>
          </div>
        ) : (
          <div className="flex-1 min-w-0 min-h-0 flex gap-4 overflow-hidden">
            <TaskConfigPanel tab={tab} caps={caps} routesFile={routesFile} levelChoice={levelChoice} setLevelChoice={setLevelChoice}
              routeId={routeId} setRouteId={(id) => { setRouteId(id); setStartTeleportChoice("route"); }}
              shinyRouteId={shinyRouteId} setShinyRouteId={(id) => { setShinyRouteId(id); setStartTeleportChoice("route"); }}
              maxRounds={maxRounds} setMaxRounds={setMaxRounds} shinyRounds={shinyRounds} setShinyRounds={setShinyRounds}
              shinyInfinite={shinyInfinite} setShinyInfinite={setShinyInfinite}
              shinyMode={shinyMode} setShinyMode={setShinyMode}
              startTeleportChoice={startTeleportChoice} setStartTeleportChoice={setStartTeleportChoice}
              autoSwitchTeam={autoSwitchTeam} setAutoSwitchTeam={setAutoSwitchTeam}
              starting={starting} recommendedLabel={recommendedLabel} activeSession={activeTabSession}
              onStart={(task) => void handleStart(task)} onStop={(id) => void handleStop(id)}
              onRestart={(task) => void handleRestartFromStart(task)} />
            <SessionPreviewPanel selectedSession={selectedSession} caps={caps}
              telemetry={liveTelemetry} liveLogs={liveLogs} onClearLogs={() => setLiveLogs([])}
              shinyAlert={shinyAlert}
              alertSessionState={String(alertSessionState)} sessions={sessions}
              onTakeover={(id) => void handleTakeover(id)} onResume={(id) => void handleResume(id)}
              onStop={(id) => void handleStop(id)} onSelectSession={setSelectedSessionId} />
          </div>
        )}
      </div>
    </div>
  );
}
