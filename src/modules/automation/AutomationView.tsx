import { MapBossPanel } from "../autotask/MapBossPanel";
import { loadAutoCombatConfig } from "../autotask/autoCombatConfig";
import {
  compareAndRecordRouteDuration,
  finalizeTaskRunAndMaybeExitChildSession,
  formatRouteOptimizationSummary,
  getAutoExitChildSession,
  type RouteOptimizationPatchInfo,
} from "../autotask/childSessionAutoExit";
import { taskQueueRunner } from "../autotask/taskQueueRunner";
import { useTaskPanel } from "../autotask/useTaskPanel";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { isTauriRuntime } from "@/services/nativeBridge";
import { RefreshCw, Sparkles } from "lucide-react";
import { automationBridge } from "@/services/automationBridge";
import { useAppStore } from "@/stores/useAppStore";
import type {
  AutomationCapabilities,
  AutomationEventPayload,
  AutomationRegion,
  AutomationRoute,
  AutomationSessionInfo,
  AutomationStartRequest,
  RouteWaypoint,
  RoutesFile,
} from "@/types/automation";
import { AiRouteModal } from "./AiRouteModal";
import { RouteEditor } from "./RouteEditor";
import { SessionPreviewPanel } from "./SessionPreviewPanel";
import { TaskConfigPanel, type LiveLogEntry, type LiveTelemetry } from "./TaskConfigPanel";
import { useRouteRecorder } from "./useRouteRecorder";
import { errorText } from "./automationUi";
import { isActiveSession, levelLabel, taskLabel, validateRoutesFile } from "./routeEditorMath";
import {
  ALL_SPLIT_SUB_ROUTE_IDS,
  type SplitMapRegion,
  countRouteWaypoints,
  defaultSubRouteIds,
  formatCompositeRouteId,
  normalizeSubRouteSelection,
  splitRouteRegionFromId,
} from "./subRouteCatalog";

type PanelTab = "route" | "boss" | "shiny" | "editor";

const AUTOMATION_SELECTION_KEY = "aptools_automation_selection_v1";

interface SavedAutomationSelection {
  routeId?: string;
  selectedMapRegion?: SplitMapRegion;
  selectedSubRoutes?: Partial<Record<SplitMapRegion, string[]>>;
  useCustomRoute?: boolean;
  customRouteId?: string;
  shinyRouteId?: string;
  shinyMode?: "fast" | "clear";
  maxRounds?: number;
  shinyRounds?: number;
  shinyInfinite?: boolean;
  autoSwitchTeam?: boolean;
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
  const [caps, setCaps] = useState<AutomationCapabilities | null>(null);
  const [routesFile, setRoutesFile] = useState<RoutesFile | null>(null);
  const [routesDirty, setRoutesDirty] = useState(false);
  const [savingRoutes, setSavingRoutes] = useState(false);
  const [aiModalOpen, setAiModalOpen] = useState(false);
  const [sessions, setSessions] = useState<AutomationSessionInfo[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState("");
  const [shinyAlert, setShinyAlert] = useState<{ sessionId: string; message: string } | null>(null);
  const [liveLogsByTab, setLiveLogsByTab] = useState<Record<"route" | "shiny", LiveLogEntry[]>>({
    route: [],
    shiny: [],
  });
  const [liveTelemetryByTab, setLiveTelemetryByTab] = useState<Record<"route" | "shiny", LiveTelemetry>>({
    route: { coord: "待定位", teleport: "未指定", moveMode: "待检测", progress: "-" },
    shiny: { coord: "待定位", teleport: "未指定", moveMode: "待检测", progress: "-" },
  });
  const [livePoseByTab, setLivePoseByTab] = useState<Record<"route" | "shiny", RouteWaypoint | null>>({
    route: null,
    shiny: null,
  });
  const activeLogTab: "route" | "shiny" = tab === "shiny" ? "shiny" : "route";
  const liveLogs = liveLogsByTab[activeLogTab];
  const liveTelemetry = liveTelemetryByTab[activeLogTab];
  const livePose = livePoseByTab[activeLogTab];
  const logSeqRef = useRef(1);
  const runMetaRef = useRef<
    Record<
      string,
      {
        task: "route" | "shiny";
        routeId: string;
        displayName: string;
        plannedRounds: number;
        totalWaypoints: number;
        startedAt: number;
        lastProgress: string;
        roundsCompleted: number;
        shinyFound: boolean;
        optPatches: RouteOptimizationPatchInfo[];
        finalized: boolean;
      }
    >
  >({});

  const pushLiveLog = useCallback(
    (
      text: string,
      level: "info" | "warn" | "error" = "info",
      targetTab?: "route" | "shiny",
    ) => {
      const bucket = targetTab ?? activeLogTab;
      const now = new Date();
      const hh = String(now.getHours()).padStart(2, "0");
      const mm = String(now.getMinutes()).padStart(2, "0");
      const ss = String(now.getSeconds()).padStart(2, "0");
      const id = logSeqRef.current++;
      setLiveLogsByTab((prev) => ({
        ...prev,
        [bucket]: [...prev[bucket].slice(-119), { id, time: `${hh}:${mm}:${ss}`, level, text }],
      }));
    },
    [activeLogTab],
  );

  const updateTabTelemetry = useCallback(
    (bucket: "route" | "shiny", updater: (prev: LiveTelemetry) => LiveTelemetry) => {
      setLiveTelemetryByTab((prev) => ({ ...prev, [bucket]: updater(prev[bucket]) }));
    },
    [],
  );

  const updateTabPose = useCallback((bucket: "route" | "shiny", next: RouteWaypoint | null) => {
    setLivePoseByTab((prev) => ({ ...prev, [bucket]: next }));
  }, []);
  const [levelChoice, setLevelChoice] = useState("auto");
  const initialSel = useMemo(() => loadSavedSelection(), []);
  const [selectedMapRegion, setSelectedMapRegion] = useState<SplitMapRegion>(
    () => initialSel.selectedMapRegion ?? splitRouteRegionFromId(initialSel.routeId) ?? "xysg",
  );
  const [selectedSubRoutes, setSelectedSubRoutes] = useState<Record<SplitMapRegion, string[]>>(() => ({
    xysg:
      initialSel.selectedSubRoutes?.xysg !== undefined
        ? normalizeSubRouteSelection("xysg", initialSel.selectedSubRoutes.xysg)
        : defaultSubRouteIds("xysg"),
    fls:
      initialSel.selectedSubRoutes?.fls !== undefined
        ? normalizeSubRouteSelection("fls", initialSel.selectedSubRoutes.fls)
        : defaultSubRouteIds("fls"),
  }));
  const [useCustomRoute, setUseCustomRoute] = useState(() => Boolean(initialSel.useCustomRoute));
  const [customRouteId, setCustomRouteId] = useState(() => initialSel.customRouteId ?? "");
  const [shinyRouteId, setShinyRouteId] = useState(() => initialSel.shinyRouteId ?? "");
  const [maxRounds, setMaxRounds] = useState(() => initialSel.maxRounds ?? 1);
  const [shinyRounds, setShinyRounds] = useState(() => initialSel.shinyRounds ?? 20);
  const [shinyInfinite, setShinyInfinite] = useState(() => initialSel.shinyInfinite ?? true);
  const [shinyMode, setShinyMode] = useState<"fast" | "clear">(() => initialSel.shinyMode ?? "clear");

  const activeSubRouteIds = selectedSubRoutes[selectedMapRegion] ?? [];
  const effectiveRouteId = useMemo(
    () => (useCustomRoute ? customRouteId : formatCompositeRouteId(activeSubRouteIds)),
    [activeSubRouteIds, customRouteId, useCustomRoute],
  );

  const [autoSwitchTeam, setAutoSwitchTeam] = useState(() => Boolean(initialSel.autoSwitchTeam));
  useEffect(() => {
    saveSelection({
      routeId: effectiveRouteId,
      selectedMapRegion,
      selectedSubRoutes,
      useCustomRoute,
      customRouteId,
      shinyRouteId,
      shinyMode,
      maxRounds,
      shinyRounds,
      shinyInfinite,
      autoSwitchTeam,
    });
  }, [
    effectiveRouteId, selectedMapRegion, selectedSubRoutes, useCustomRoute, customRouteId,
    shinyRouteId, shinyMode, maxRounds, shinyRounds, shinyInfinite, autoSwitchTeam,
  ]);
  const [startTeleportChoice, setStartTeleportChoice] = useState("route");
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
        const normalRoutes = file.routes.filter(
          (item) => item.type !== "shiny" && item.id !== "xysg_butterfly_shiny" && !ALL_SPLIT_SUB_ROUTE_IDS.has(item.id),
        );
        const shinyRoutes = file.routes.filter((item) => item.type === "shiny" || item.id === "xysg_butterfly_shiny");
        const savedSel = loadSavedSelection();
        const savedCustom = savedSel.customRouteId ? normalRoutes.find((item) => item.id === savedSel.customRouteId) : undefined;
        const fallbackCustom = savedCustom ?? normalRoutes.find((item) => item.region === "xysg") ?? normalRoutes[0];
        setCustomRouteId(fallbackCustom?.id ?? "");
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
          const sess = payload.session;
          const meta = runMetaRef.current[sess.id];
          if (
            meta &&
            !meta.finalized &&
            (sess.state === "finished" || sess.state === "error" || sess.state === "stopped")
          ) {
            meta.finalized = true;
            if (!taskQueueRunner.getState().running) {
              const elapsedMs = Math.max(1000, Date.now() - meta.startedAt);
              const isFinished = sess.state === "finished" || meta.shinyFound;
              const cmp =
                meta.task === "route"
                  ? compareAndRecordRouteDuration(`route:${meta.routeId}`, elapsedMs, sess.state === "finished")
                  : { previousElapsedMs: null, deltaMs: null, summaryText: "" };
              const routeOptText =
                meta.task === "route" || meta.optPatches.length > 0
                  ? formatRouteOptimizationSummary(meta.optPatches)
                  : undefined;
              const actualRun = meta.shinyFound
                ? `第 ${Math.max(1, meta.roundsCompleted)} 轮 · 发现星彩（刷闪完成）`
                : meta.lastProgress
                  ? `${meta.lastProgress}（完成 ${meta.roundsCompleted}/${meta.plannedRounds} 轮）`
                  : `完成 ${meta.roundsCompleted}/${meta.plannedRounds} 轮`;
              const completedItems = isFinished
                ? [meta.shinyFound ? `${meta.displayName}（刷闪完成）` : meta.displayName]
                : [];
              const incompleteItems = isFinished
                ? []
                : [
                    `${meta.displayName}（${
                      sess.state === "stopped"
                        ? "手动停止"
                        : sess.error || `状态：${sess.state}`
                    }）`,
                  ];
              void finalizeTaskRunAndMaybeExitChildSession({
                taskName: `${taskLabel(meta.task)} · ${meta.displayName}`,
                actualRun,
                completedItems,
                incompleteItems,
                elapsedMs,
                durationCompareText: cmp.summaryText || undefined,
                routeOptimizationText: routeOptText,
                level: isFinished ? "info" : "warn",
                autoExitChildSession: getAutoExitChildSession(),
                allowExit: isFinished,
              }).then((res) => {
                pushLiveLog(res.summaryText, isFinished ? "info" : "warn", meta.task);
                if (res.exitMessage) {
                  pushLiveLog(res.exitMessage, res.loggedOff ? "info" : "warn", meta.task);
                }
              });
            }
          }
        } else if (payload.type === "message" && payload.message) {
          const messageType = payload.messageType ?? "";
          const kind = typeof payload.message.kind === "string" ? payload.message.kind : "";
          const msgObj = payload.message as Record<string, unknown>;
          const metaForMsg = payload.sessionId ? runMetaRef.current[payload.sessionId] : undefined;
          const msgBucket: "route" | "shiny" =
            metaForMsg?.task
            ?? (String(msgObj.task ?? msgObj.routeId ?? "").includes("shiny") ? "shiny" : "route");
          if (messageType === "status" && typeof msgObj.waypoint === "number"
              && typeof msgObj.totalWaypoints === "number") {
            const wp = Math.min(msgObj.waypoint + 1, msgObj.totalWaypoints);
            const progress = "第 " + String(msgObj.round ?? 1) + " 轮 · " + wp + "/" + msgObj.totalWaypoints;
            if (metaForMsg) metaForMsg.lastProgress = progress;
            updateTabTelemetry(msgBucket, (previous) => ({ ...previous, progress }));
          }
          if (messageType === "log" && String(msgObj.ev ?? "") === "route_optimized") {
            if (metaForMsg && Array.isArray(msgObj.patches)) {
              const rname = String(msgObj.routeName ?? "");
              for (const raw of msgObj.patches) {
                if (raw && typeof raw === "object") {
                  const p = raw as Record<string, unknown>;
                  metaForMsg.optPatches.push({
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
            }
            if (typeof msgObj.message === "string" && msgObj.message) {
              pushLiveLog(`✨ ${msgObj.message}`, "info", msgBucket);
            }
          }
          if (messageType === "result" && metaForMsg) {
            if (typeof msgObj.roundsCompleted === "number") {
              metaForMsg.roundsCompleted = msgObj.roundsCompleted;
            }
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
              if (pose && pose.length >= 2 && Number.isFinite(Number(pose[0])) && Number.isFinite(Number(pose[1]))) {
                updateTabPose(msgBucket, { x: Number(pose[0]), y: Number(pose[1]) });
              }
              updateTabTelemetry(msgBucket, (prev) => ({ ...prev, coord: coordStr, progress: `${wp}/${totalWp} · ${fwd} ${hErr}` }));
              pushLiveLog(`坐标 ${coordStr} · 路点 ${wp}/${totalWp} · 偏差 ${hErr} · ${fwd}`, "info", msgBucket);
            } else if (ev === "mount_ready" || ev === "segment_ready") {
              const modeKey = String(msgObj.mode ?? msgObj.mountState ?? "");
              const modeCn = modeLabels[modeKey] ?? (modeKey || "待检测");
              updateTabTelemetry(msgBucket, (prev) => ({ ...prev, moveMode: modeCn }));
              pushLiveLog(`切换移动方式：${modeCn}${msgObj.reason ? `（${String(msgObj.reason)}）` : ""}`, "info", msgBucket);
            } else if (ev === "start_align") {
              const anchor = String(msgObj.anchor ?? "");
              if (anchor) updateTabTelemetry(msgBucket, (prev) => ({ ...prev, teleport: anchor }));
              const stage = String(msgObj.stage ?? "");
              if (stage === "done") {
                pushLiveLog(msgObj.ok ? "传送操作完成，正在确认位置" : "起点传送失败，已停止跑图", msgObj.ok ? "info" : "warn", msgBucket);
              } else if (stage === "verified") {
                pushLiveLog("已确认到达指定信标，开始跑图", "info", msgBucket);
              } else if (["unverified", "timeout", "recovery_failed"].includes(stage)) {
                const next = msgObj.nextStep ? `（下一步：${String(msgObj.nextStep)}）` : "";
                pushLiveLog(`未能确认传送到达，已停止跑图${next}`, "warn", msgBucket);
              } else {
                pushLiveLog(`正在传送至起始点 ${anchor || "默认起点"}${msgObj.nextStep ? `（下一步：${String(msgObj.nextStep)}）` : ""}`, "info", msgBucket);
              }
            } else if (ev === "escape") {
              pushLiveLog(`检测到卡点，执行脱困动作：${String(msgObj.action ?? "")}`, "warn", msgBucket);
            } else if (ev === "mount_failed") {
              pushLiveLog(`切换坐骑失败（${String(msgObj.reason ?? "超时")}），将保持当前方式继续`, "warn", msgBucket);
            } else if (ev === "altitude_start") {
              const dir = String(msgObj.direction ?? "") === "down" ? "下降" : "升高";
              pushLiveLog(`正在按录制时长${dir}（${Number(msgObj.duration ?? 0).toFixed(2)} 秒）`, "info", msgBucket);
            } else if (ev === "altitude_done") {
              const verified = String(msgObj.status) === "verified";
              const evidence = String(msgObj.evidence ?? "");
              const limitation = evidence === "scene_assets_unavailable" ? "（缺少本地场景图，仅按录制时长执行，高度待核验）" : "";
              pushLiveLog(verified ? "升降动作已通过场景核验" : `升降动作已按实际时钟执行${limitation}`, verified ? "info" : "warn", msgBucket);
            } else if (ev === "altitude_failed") {
              pushLiveLog(`关键升降动作未完成：${String(msgObj.reason ?? "请检查高度证据")}（下一步：${String(msgObj.nextStep ?? "已停止推进")}）`, "warn", msgBucket);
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
              pushLiveLog(`${labels[stage] ?? "扫视进度"}${gap}${tail}`, stage === "incomplete" ? "warn" : "info", msgBucket);
            } else if (ev === "altitude_pause") {
              pushLiveLog("已释放升降按键并暂停计时", "info", msgBucket);
            } else if (ev === "altitude_release") {
              pushLiveLog("已释放升降按键", "info", msgBucket);
            } else if (ev === "relocked") {
              const pose = Array.isArray(msgObj.pose) ? msgObj.pose : null;
              pushLiveLog(`已重新定位${pose && pose.length >= 2 ? ` (${pose[0]}, ${pose[1]})` : ""}`, "info", msgBucket);
            } else if (ev === "starting") {
              pushLiveLog(`开始执行路线：${String(msgObj.routeName ?? "")}`, "info", msgBucket);
            } else if (ev === "locating") {
              pushLiveLog(msgObj.message ? String(msgObj.message) : "正在定位当前位置…", "info", msgBucket);
            } else if (ev === "paused" || ev === "emergency_stop") {
              pushLiveLog(ev === "paused" ? `已暂停：${String(msgObj.reason ?? "")}` : "已急停并释放所有按键", "warn", msgBucket);
            } else if (msgObj.stage === "beacon_selected") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              const bName = String(fields.beacon ?? "");
              if (bName) updateTabTelemetry(msgBucket, (prev) => ({ ...prev, teleport: bName }));
              pushLiveLog(`准备传送至信标：${bName || "最近信标"}`, "info", msgBucket);
            } else if (msgObj.stage === "bigmap_retry") {
              pushLiveLog("等待大地图加载，重新查找信标…", "info", msgBucket);
            } else if (msgObj.stage === "bigmap_drag") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              pushLiveLog(`大地图自动拖图定位「${String(fields.beacon ?? "")}」（第 ${String(fields.step ?? 1)} 次）`, "info", msgBucket);
            } else if (msgObj.stage === "bigmap_locked") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              pushLiveLog(`已在大地图精准锁定「${String(fields.beacon ?? "")}」，准备点击传送`, "info", msgBucket);
            } else if (msgObj.stage === "teleport_failed") {
              const fields = (msgObj.fields ?? {}) as Record<string, unknown>;
              const reasons: Record<string, string> = {
                beacon_not_found: "大地图上未找到指定信标", unknown_beacon: "所选信标不属于当前区域",
                transport_button_not_found: "未找到传送按钮", loading_timeout: "传送加载超时",
                map_open_timeout: "打开大地图超时", dialog_timeout: "未看到传送确认框",
              };
              pushLiveLog(reasons[String(fields.reason)] ?? "传送操作未完成", "warn", msgBucket);
            } else if (text) {
              const next = typeof msgObj.nextStep === "string" && msgObj.nextStep ? `（下一步：${msgObj.nextStep}）` : "";
              pushLiveLog(`${text}${next}`, lvl, msgBucket);
            }
          } else if (messageType === "result") {
            pushLiveLog(msgObj.status === "teleport_failed" ? "任务结束，未能传送到指定位置" : `任务结束：${String(msgObj.status ?? "finished")}`, "info", msgBucket);
          } else if (messageType === "error") {
            pushLiveLog(`异常：${String(msgObj.message ?? "未知错误")}`, "error", msgBucket);
          }
          if (messageType === "alert" && (kind === "shiny_found" || kind === "shiny")) {
            const sessionId = payload.sessionId ?? "";
            if (sessionId && runMetaRef.current[sessionId]) {
              runMetaRef.current[sessionId].shinyFound = true;
            }
            setShinyAlert({ sessionId, message: String(payload.message.message ?? "发现星彩，已停止并松开按键") });
            pushLiveLog(String(payload.message.message ?? "发现星彩，已停止并松开按键"), "warn", msgBucket);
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
      const targetId = task === "route" ? effectiveRouteId : shinyRouteId;
      const targetIds = targetId.split(",").map((s) => s.trim()).filter(Boolean);
      const matchedRoutes = targetIds
        .map((id) => routesFile?.routes.find((r) => r.id === id))
        .filter((r): r is AutomationRoute => Boolean(r));
      const activeRoute = matchedRoutes[0];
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
        if (!effectiveRouteId) throw new Error("请先勾选至少一条子路线，或选择一条自定义路线");
        request.routeId = effectiveRouteId;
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
        const totalPts = matchedRoutes.reduce((sum, r) => sum + countRouteWaypoints(r), 0);
        const displayName =
          matchedRoutes.length > 1
            ? `${selectedMapRegion === "fls" ? "弗利斯" : "新芽山谷"} · 已选 ${matchedRoutes.length} 条子路线`
            : (activeRoute?.name ?? request.routeId ?? "");
        updateTabPose(task, null);
        updateTabTelemetry(task, () => ({
          coord: startTeleportChoice === "none" ? "定位中…" : "准备打开地图传送…",
          teleport: effectiveTp,
          moveMode: moveLabel,
          progress: `0/${totalPts}`,
        }));
        pushLiveLog(`启动${taskLabel(task)}：${displayName}`, "info", task);
      }
      const info = await automationBridge.start(request);
      const totalPts = matchedRoutes.reduce((sum, r) => sum + countRouteWaypoints(r), 0);
      const displayName =
        matchedRoutes.length > 1
          ? `${selectedMapRegion === "fls" ? "弗利斯" : "新芽山谷"} · 已选 ${matchedRoutes.length} 条子路线`
          : (activeRoute?.name ?? request.routeId ?? taskLabel(task));
      runMetaRef.current[info.id] = {
        task,
        routeId: request.routeId ?? "",
        displayName,
        plannedRounds: request.maxRounds ?? 1,
        totalWaypoints: totalPts,
        startedAt: Date.now(),
        lastProgress: `0/${totalPts}`,
        roundsCompleted: 0,
        shinyFound: false,
        optPatches: [],
        finalized: false,
      };
      upsertSession(info);
      setSelectedSessionId(info.id);
      const mode = levelLabel(info.level, caps);
      const reason = info.fallbackReason;
      pushLiveLog("实际运行方式为" + mode + (reason ? "，回退原因为" + reason : ""), reason ? "warn" : "info", task);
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
  const handleToggleSubRoute = useCallback((id: string) => {
    setSelectedSubRoutes((prev) => {
      const current = prev[selectedMapRegion] ?? [];
      const exists = current.includes(id);
      const next = exists ? current.filter((item) => item !== id) : [...current, id];
      return {
        ...prev,
        [selectedMapRegion]: normalizeSubRouteSelection(selectedMapRegion, next),
      };
    });
    setStartTeleportChoice("route");
  }, [selectedMapRegion]);

  const handleSelectOnlySubRoute = useCallback((id: string) => {
    setSelectedSubRoutes((prev) => ({
      ...prev,
      [selectedMapRegion]: normalizeSubRouteSelection(selectedMapRegion, [id]),
    }));
    setStartTeleportChoice("route");
  }, [selectedMapRegion]);

  const handleSelectAllSubRoutes = useCallback(() => {
    setSelectedSubRoutes((prev) => ({
      ...prev,
      [selectedMapRegion]: defaultSubRouteIds(selectedMapRegion),
    }));
    setStartTeleportChoice("route");
  }, [selectedMapRegion]);

  const previewSingleRoute = useMemo(() => {
    if (tab === "shiny") {
      return routesFile?.routes.find((r) => r.id === shinyRouteId) ?? null;
    }
    if (useCustomRoute) {
      return routesFile?.routes.find((r) => r.id === customRouteId) ?? null;
    }
    return null;
  }, [customRouteId, routesFile, shinyRouteId, tab, useCustomRoute]);

  const previewRegion: AutomationRegion = useMemo(() => {
    if (tab === "shiny") return previewSingleRoute?.region ?? "xysg";
    if (useCustomRoute) return previewSingleRoute?.region ?? selectedMapRegion;
    return selectedMapRegion;
  }, [previewSingleRoute, selectedMapRegion, tab, useCustomRoute]);

  const handleImportAiRoutes = useCallback(async (incoming: AutomationRoute[]) => {
    if (incoming.length === 0) return;
    const baseFile: RoutesFile = routesFile ?? { version: 1, canvas: 8192, routes: [] };
    const nextFile: RoutesFile = {
      ...baseFile,
      routes: [...baseFile.routes, ...incoming],
    };
    const err = validateRoutesFile(nextFile);
    if (err) {
      setMessage(err);
      return;
    }
    try {
      await automationBridge.saveRoutes(nextFile);
      setRoutesFile(nextFile);
      setRoutesDirty(false);
      const first = incoming[0];
      if (first.type === "shiny") {
        setShinyRouteId(first.id);
        if (first.segments?.some((seg) => seg.action === "scan_and_fight")) {
          setShinyMode("clear");
        }
      } else {
        setUseCustomRoute(true);
        setCustomRouteId(first.id);
      }
      setStartTeleportChoice("route");
      notify(
        incoming.length === 1
          ? `已保存 AI 自定义路线「${first.name}」并自动选中，点击开始即可运行`
          : `已保存 ${incoming.length} 条 AI 自定义路线并选中「${first.name}」`,
      );
    } catch (error) {
      setMessage(errorText(error));
    }
  }, [notify, routesFile]);

  const alertSessionActive = shinyAlert ? shinyAlert.sessionId : "";
  const alertSessionState = sessions.find((item) => item.id === alertSessionActive)?.state ?? "paused";

  if (tab === "boss") {
    return (
      <div className="flex-1 min-w-0 h-full flex flex-col overflow-hidden">
        <MapBossPanel {...bossPanel} />
      </div>
    );
  }

  return (
    <div className="flex-1 min-w-0 h-full flex flex-col overflow-hidden gap-3">
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[12.5px] text-[var(--text-muted)] tabular">
          <span className="font-semibold text-[var(--text-primary)]">{recommendedLabel}</span>
          <span>·</span>
          <span>{caps?.env.screenWidth ?? "-"}×{caps?.env.screenHeight ?? "-"}</span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setAiModalOpen(true)}
            className="h-8 px-3 rounded-lg border border-[var(--accent)]/60 bg-[var(--bg-active)] text-[var(--accent)] text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer hover:border-[var(--accent)]"
          >
            <Sparkles className="w-3.5 h-3.5" /> AI 自定义路线
          </button>
          <button type="button" onClick={() => void refreshCapabilities()} disabled={refreshing}
            className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12.5px] font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50 hover:border-[var(--accent)]">
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} /> 重测环境
          </button>
        </div>
      </div>

      {message ? (
        <div role="alert" className="shrink-0 rounded-xl border border-[var(--danger)] px-4 py-2 text-[12.5px] text-[var(--danger)] flex items-center justify-between gap-3">
          <span>{message}</span>
          <button type="button" className="cursor-pointer underline" onClick={() => setMessage(null)}>关闭</button>
        </div>
      ) : null}

      <div className="flex-1 min-h-0 flex gap-4 overflow-hidden">
        {tab === "editor" ? (
          <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-2">
            {routesDirty ? <div className="shrink-0 text-[12px] text-[var(--warning)]">路线有未保存的修改，请点击“保存路线”。</div> : null}
            <div className="flex-1 min-h-0">
              <RouteEditor routesFile={routesFile}
                onChange={(next) => {
                  setRoutesFile(next);
                  setRoutesDirty(true);
                  const first = next.routes.find((item) => item.region === "xysg") ?? next.routes[0];
                  if (!next.routes.some((item) => item.id === customRouteId)) setCustomRouteId(first?.id ?? "");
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
            <TaskConfigPanel
              tab={tab}
              caps={caps}
              routesFile={routesFile}
              levelChoice={levelChoice}
              setLevelChoice={setLevelChoice}
              selectedMapRegion={selectedMapRegion}
              setSelectedMapRegion={(region) => { setSelectedMapRegion(region); setStartTeleportChoice("route"); }}
              selectedSubRouteIds={activeSubRouteIds}
              onToggleSubRoute={handleToggleSubRoute}
              onSelectOnlySubRoute={handleSelectOnlySubRoute}
              onSelectAllSubRoutes={handleSelectAllSubRoutes}
              useCustomRoute={useCustomRoute}
              setUseCustomRoute={(val) => { setUseCustomRoute(val); setStartTeleportChoice("route"); }}
              customRouteId={customRouteId}
              setCustomRouteId={(id) => { setCustomRouteId(id); setStartTeleportChoice("route"); }}
              effectiveRouteId={effectiveRouteId}
              shinyRouteId={shinyRouteId}
              setShinyRouteId={(id) => { setShinyRouteId(id); setStartTeleportChoice("route"); }}
              maxRounds={maxRounds}
              setMaxRounds={setMaxRounds}
              shinyRounds={shinyRounds}
              setShinyRounds={setShinyRounds}
              shinyInfinite={shinyInfinite}
              setShinyInfinite={setShinyInfinite}
              shinyMode={shinyMode}
              setShinyMode={setShinyMode}
              startTeleportChoice={startTeleportChoice}
              setStartTeleportChoice={setStartTeleportChoice}
              autoSwitchTeam={autoSwitchTeam}
              setAutoSwitchTeam={setAutoSwitchTeam}
              starting={starting}
              recommendedLabel={recommendedLabel}
              activeSession={activeTabSession}
              onStart={(task) => void handleStart(task)}
              onStop={(id) => void handleStop(id)}
              onRestart={(task) => void handleRestartFromStart(task)}
            />
            <SessionPreviewPanel
              selectedSession={selectedSession}
              caps={caps}
              telemetry={liveTelemetry}
              liveLogs={liveLogs}
              onClearLogs={() =>
                setLiveLogsByTab((prev) => ({ ...prev, [activeLogTab]: [] }))
              }
              shinyAlert={shinyAlert}
              alertSessionState={String(alertSessionState)}
              sessions={sessions}
              onTakeover={(id) => void handleTakeover(id)}
              onResume={(id) => void handleResume(id)}
              onStop={(id) => void handleStop(id)}
              onSelectSession={setSelectedSessionId}
              mapRegion={previewRegion}
              mapSplitMode={tab === "route" && !useCustomRoute}
              selectedSubRouteIds={activeSubRouteIds}
              onToggleSubRoute={tab === "route" && !useCustomRoute ? handleToggleSubRoute : undefined}
              routes={routesFile?.routes ?? []}
              singlePreviewRoute={previewSingleRoute}
              livePose={livePose}
            />
          </div>
        )}
      </div>

      <AiRouteModal
        open={aiModalOpen}
        defaultRegion={previewRegion}
        defaultKind={tab === "shiny" ? "shiny" : "route"}
        existingRoutes={routesFile?.routes ?? []}
        onClose={() => setAiModalOpen(false)}
        onImportRoutes={handleImportAiRoutes}
        notify={notify}
      />
    </div>
  );
}
