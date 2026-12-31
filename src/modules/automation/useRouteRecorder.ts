import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { automationBridge } from "@/services/automationBridge";
import type {
  AltitudeKind,
  AutomationEventPayload,
  AutomationRoute,
  RecorderAction,
  RecorderEventPayload,
  RouteAction,
  RouteMode,
  RouteSegment,
  RouteWaypoint,
  TeleportMacroStep,
} from "@/types/automation";
import { ALTITUDE_LABELS, routeFromRaw } from "./routeV2Codec";

export interface RecorderLiveStats {
  points: number;
  distance: number;
  lostCount: number;
}

export interface RecorderViewState {
  sessionId: string;
  ready: boolean;
  activeSegment: { mode: RouteMode; action: RouteAction; rerecord: boolean } | null;
  previewingIndex: number | null;
  recordingTeleport: boolean;
  recordedTeleportSteps: TeleportMacroStep[];
  detectedTeleport: { id: string; name: string } | null;
  detectedOrigin: { region: string; teleportId: string; teleportName: string; distanceWorld: number } | null;
  liveStats: RecorderLiveStats;
  liveTrail: RouteWaypoint[];
  notice: string | null;
  error: string | null;
  existing: boolean;
}

export interface SegmentOptions {
  scanDirs?: number;
  timeoutSec?: number;
  teleportId?: string | null;
  startTeleportId?: string | null;
  minDistance?: number;
  autoMode?: boolean;
  strictGuard?: boolean;
}

export interface RouteRecorderController {
  state: RecorderViewState;
  startSession: (route: AutomationRoute, level?: string) => Promise<void>;
  stopSession: () => Promise<void>;
  startSegment: (mode: RouteMode, action: RouteAction, options?: SegmentOptions) => Promise<void>;
  finishSegment: () => Promise<void>;
  splitSegment: (nextMode: RouteMode, nextAction: RouteAction, options?: SegmentOptions) => Promise<void>;
  setPreview: (mode: RouteMode, action: RouteAction) => Promise<void>;
  syncSegments: (segments: RouteSegment[]) => Promise<void>;
  detectOrigin: () => Promise<void>;
  previewSegment: (index: number) => Promise<void>;
  cancelPreview: () => Promise<void>;
  rerecordSegment: (segment: RouteSegment) => Promise<void>;
  cancelSegment: () => Promise<void>;
  recordAltitude: (kind: AltitudeKind) => Promise<void>;
  startTeleport: () => Promise<void>;
  finishTeleport: () => Promise<void>;
  clearTeleport: () => Promise<void>;
  exportBossPreset: (
    bossName: string,
    options?: { startTeleportId?: string | null; registerIndex?: boolean },
  ) => Promise<void>;
  clearDetectedTeleport: () => void;
  clearNotice: () => void;
}

const INITIAL_STATS: RecorderLiveStats = { points: 0, distance: 0, lostCount: 0 };

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/**
 * Drives the in-game segmented route recorder running in a background task.
 * The runner samples through the shared capture pipeline; this hook only sends
 * control commands and merges the returned route + live trail into the editor.
 */
export function useRouteRecorder(onRoute: (route: AutomationRoute) => void): RouteRecorderController {
  const [state, setState] = useState<RecorderViewState>({
    sessionId: "",
    ready: false,
    activeSegment: null,
    previewingIndex: null,
    recordingTeleport: false,
    recordedTeleportSteps: [],
    detectedTeleport: null,
    detectedOrigin: null,
    liveStats: INITIAL_STATS,
    liveTrail: [],
    notice: null,
    error: null,
    existing: false,
  });
  const sessionRef = useRef("");
  const onRouteRef = useRef(onRoute);
  onRouteRef.current = onRoute;

  const update = useCallback((patch: Partial<RecorderViewState>) => {
    setState((previous) => ({ ...previous, ...patch }));
  }, []);

  const handleRecorderEvent = useCallback((payload: RecorderEventPayload, event: string) => {
    const activeSession = sessionRef.current;
    if (!activeSession) return;
    switch (event) {
      case "ready":
        update({
          ready: true,
          existing: Boolean(payload.existing),
          detectedTeleport: null,
          liveStats: INITIAL_STATS,
          notice: "录制通道已就绪：在游戏内按 F7 开始/结束分段，按 F8 无缝打点切段，按 F6 切换预设。",
          error: null,
        });
        break;
      case "sample":
        if (typeof payload.x === "number" && typeof payload.y === "number") {
          setState((previous) => previous.activeSegment
            ? {
                ...previous,
                liveTrail: [...previous.liveTrail.slice(-399), { x: payload.x as number, y: payload.y as number }],
                liveStats: {
                  points: typeof payload.points === "number" ? payload.points : previous.liveStats.points + 1,
                  distance: typeof payload.distance === "number" ? payload.distance : previous.liveStats.distance,
                  lostCount: typeof payload.lostCount === "number" ? payload.lostCount : previous.liveStats.lostCount,
                },
              }
            : previous);
        }
        break;
      case "teleport_detected": {
        const tpId = String(payload.teleportId ?? "").trim();
        const tpName = String(payload.teleportName ?? tpId).trim();
        const autoRebased = Boolean((payload as Record<string, unknown>).autoRebased);
        if (autoRebased) {
          update({
            detectedTeleport: null,
            notice: `已自动衔接传送点「${tpName || "新起点"}」：无需按 F7，直接跑去下个点按 F8 即可。`,
          });
        } else if (tpId) {
          update({
            detectedTeleport: { id: tpId, name: tpName || tpId },
            notice: `检测到传送至「${tpName || tpId}」：已自动续录，到下个点按 F8 切段即可。`,
          });
        }
        break;
      }
      case "origin_detected": {
        const origin = (payload as Record<string, unknown>).origin as
          | { region?: string; teleportId?: string; teleportName?: string; distanceWorld?: number }
          | undefined;
        if (origin?.teleportId) {
          update({
            detectedOrigin: {
              region: String(origin.region ?? "xysg"),
              teleportId: String(origin.teleportId),
              teleportName: String(origin.teleportName ?? origin.teleportId),
              distanceWorld: Number(origin.distanceWorld ?? 0),
            },
            notice: `已自动识别起点传送点：${origin.teleportName ?? origin.teleportId}（距信标 ${Number(origin.distanceWorld ?? 0).toFixed(1)}m）`,
            error: null,
          });
        }
        if (payload.route) {
          const parsed = routeFromRaw(payload.route);
          if (parsed.route) onRouteRef.current(parsed.route);
        }
        break;
      }
      case "mode_changed": {
        const mode = (payload.mode === "mount" || payload.mode === "fly") ? payload.mode : "walk";
        setState((previous) => previous.activeSegment
          ? { ...previous, activeSegment: { ...previous.activeSegment, mode }, notice: `已自动识别切换为「${mode === "fly" ? "飞行" : mode === "mount" ? "坐骑" : "步行"}」（结束本段时自动拆段）。` }
          : previous);
        break;
      }
      case "preview_started": {
        const idx = typeof (payload as Record<string, unknown>).index === "number" ? Number((payload as Record<string, unknown>).index) : 0;
        update({ previewingIndex: idx, notice: `正在游戏内回放验证第 ${idx + 1} 段…`, error: null });
        break;
      }
      case "preview_finished": {
        const ok = Boolean(payload.ok);
        const msg = payload.message ?? (ok ? "单段回放完成。" : "单段回放未完成。");
        update({ previewingIndex: null, notice: ok ? msg : null, error: ok ? null : msg });
        break;
      }
      case "segment_started": {
        const mode = (payload.mode === "mount" || payload.mode === "fly") ? payload.mode : "walk";
        const action = payload.action ?? "move";
        update({
          activeSegment: { mode, action: action as RouteAction, rerecord: Boolean(payload.rerecord) },
          liveTrail: [],
          liveStats: INITIAL_STATS,
          detectedTeleport: null,
          error: null,
          notice: payload.rerecord
            ? "正在重录本段，按 F7 结束后会覆盖原段。"
            : "正在录制本段：按 F7 结束本段，或按 F8 无缝打点并直接开始下一段。",
        });
        break;
      }
      case "segment_finished": {
        const q = payload.quality;
        let message = payload.segment ? `已保存第 ${payload.segment.index + 1} 段。` : "已保存本段。";
        if (q) {
          message += ` 有效采样 ${q.accepted} 次，剔除 ${q.rejected} 次。`;
          if (q.lostCount) message += ` 定位中断 ${q.lostCount} 次，最长 ${q.maxLostSec} 秒，请检查本段或重录。`;
        }
        update({ activeSegment: null, liveTrail: [], liveStats: INITIAL_STATS, notice: message, error: null });
        if (payload.route) {
          const parsed = routeFromRaw(payload.route);
          if (parsed.route) onRouteRef.current(parsed.route);
        }
        break;
      }
      case "route": {
        if (payload.route) {
          const parsed = routeFromRaw(payload.route);
          if (parsed.route) {
            onRouteRef.current(parsed.route);
            update({ notice: `路线「${parsed.route.name}」已生成并保存。`, error: null });
          }
        }
        break;
      }
      case "segment_cancelled":
        update({ activeSegment: null, liveTrail: [], liveStats: INITIAL_STATS, notice: "已取消本段录制，原有路线未改变。", error: null });
        break;
      case "altitude_recorded": {
        const altitude = (payload as Record<string, unknown>).altitude as { kind?: string; x?: number; y?: number } | undefined;
        const kind = altitude?.kind ?? (typeof payload.action === "string" ? payload.action : "");
        const label = ALTITUDE_LABELS[kind as AltitudeKind] ?? "高度";
        update({ notice: `已记录${label}提示${altitude?.x !== undefined ? `（${Math.round(altitude.x)}, ${Math.round(altitude.y ?? 0)}）` : ""}。`, error: null });
        break;
      }
      case "teleport_started":
        update({ recordingTeleport: true, recordedTeleportSteps: [], error: null, notice: "正在录制传送操作：请在游戏里按 M 开图、点击信标并点击传送，完成后点“完成传送录制”。" });
        break;
      case "teleport_step": {
        const step = (payload as Record<string, unknown>).step as TeleportMacroStep | undefined;
        if (step) {
          setState((previous) => {
            const nextSteps = [...previous.recordedTeleportSteps, step];
            return { ...previous, recordedTeleportSteps: nextSteps, notice: `已记录传送第 ${nextSteps.length} 步（${step.kind === "key" ? `按键 ${step.key}` : step.kind === "drag" ? "拖动地图" : "点击"}）` };
          });
        }
        break;
      }
      case "teleport_finished": {
        const steps = ((payload as Record<string, unknown>).steps as TeleportMacroStep[] | undefined) ?? [];
        update({ recordingTeleport: false, recordedTeleportSteps: steps, error: null, notice: `已保存起始传送操作（共 ${steps.length} 步），跑图时会先自动回放传送！` });
        if (payload.route) {
          const parsed = routeFromRaw(payload.route);
          if (parsed.route) onRouteRef.current(parsed.route);
        }
        break;
      }
      case "teleport_cleared":
        update({ recordingTeleport: false, recordedTeleportSteps: [], error: null, notice: "已清除录制的起始传送操作。" });
        break;
      case "boss_preset_exported": {
        const bName = String(payload.bossName ?? "").trim() || "地图 Boss";
        const pKey = String(payload.presetKey ?? "").trim();
        update({
          error: null,
          notice: `已保存地图 Boss「${bName}」路线预设${pKey ? `（${pKey}）` : ""}，「刷地图 Boss」下次启动立即生效！`,
        });
        break;
      }
      case "error": {
        const stillActive = (payload as Record<string, unknown>).active;
        update({
          ...(stillActive === false ? { activeSegment: null, liveTrail: [], liveStats: INITIAL_STATS } : {}),
          error: payload.message ?? "录制指令未执行",
          notice: null,
        });
        break;
      }
      case "stop":
        update({ ready: false, activeSegment: null, liveTrail: [], liveStats: INITIAL_STATS, detectedTeleport: null, notice: "录制会话已结束。" });
        sessionRef.current = "";
        update({ sessionId: "" });
        break;
      default:
        break;
    }
  }, [update]);

  useEffect(() => {
    let alive = true;
    let unlisten: (() => void) | null = null;
    void automationBridge.subscribe((payload: AutomationEventPayload) => {
      if (!alive) return;
      if (payload.type === "message" && payload.messageType === "recorder" && payload.message) {
        const message = payload.message as RecorderEventPayload;
        handleRecorderEvent(message, String(message.event ?? ""));
        return;
      }
      if (payload.type === "session" && payload.session && sessionRef.current && payload.session.id === sessionRef.current) {
        const sessionState = payload.session.state;
        if (["stopped", "finished", "error", "crashed"].includes(String(sessionState))) {
          sessionRef.current = "";
          update({ sessionId: "", ready: false, activeSegment: null, liveTrail: [], liveStats: INITIAL_STATS, detectedTeleport: null, notice: "录制会话已结束。" });
        }
      }
    }).then((fn) => {
      if (alive) unlisten = fn;
      else fn();
    }).catch(() => undefined);
    return () => {
      alive = false;
      if (unlisten) unlisten();
    };
  }, [handleRecorderEvent, update]);

  const send = useCallback(async (action: RecorderAction, payload?: Record<string, unknown>): Promise<boolean> => {
    const id = sessionRef.current;
    if (!id) {
      update({ error: "还没有开始分段录制，请先点击“开始分段录制”。" });
      return false;
    }
    try {
      const ok = await automationBridge.recordCommand(id, action, payload);
      if (!ok) update({ error: "录制指令未送达，请确认录制仍在进行。" });
      return ok;
    } catch (error) {
      update({ error: `录制指令失败：${errorText(error)}` });
      return false;
    }
  }, [update]);

  const startSession = useCallback(async (route: AutomationRoute, level?: string) => {
    try {
      update({ detectedOrigin: null, error: null, notice: "正在启动分段录制，请稍候…", ready: false, existing: false, activeSegment: null, liveTrail: [], liveStats: INITIAL_STATS, detectedTeleport: null });
      const info = await automationBridge.start({
        task: "record", routeId: route.id, routeName: route.name,
        routeType: route.type ?? "route", region: route.region, level,
      });
      sessionRef.current = info.id;
      update({ sessionId: info.id });
    } catch (error) {
      update({ error: `启动分段录制失败：${errorText(error)}`, notice: null });
    }
  }, [update]);

  const stopSession = useCallback(async () => {
    const id = sessionRef.current;
    if (!id) return;
    try {
      await automationBridge.stop(id);
    } catch (error) {
      update({ error: `结束分段录制失败：${errorText(error)}` });
    } finally {
      sessionRef.current = "";
      update({ sessionId: "", ready: false, activeSegment: null, liveTrail: [], liveStats: INITIAL_STATS, detectedTeleport: null, notice: "录制会话已结束。" });
    }
  }, [update]);

  const startSegment = useCallback(async (mode: RouteMode, action: RouteAction, options?: SegmentOptions) => {
    await send("start_segment", { mode, action, ...options });
  }, [send]);

  const finishSegment = useCallback(async () => {
    await send("finish_segment");
  }, [send]);

  const splitSegment = useCallback(async (nextMode: RouteMode, nextAction: RouteAction, options?: SegmentOptions) => {
    await send("split_segment", { mode: nextMode, action: nextAction, ...options });
  }, [send]);

  const setPreview = useCallback(async (mode: RouteMode, action: RouteAction) => {
    if (!sessionRef.current) return;
    await send("set_preview", { mode, action });
  }, [send]);

  const syncSegments = useCallback(async (segments: RouteSegment[]) => {
    if (!sessionRef.current) return;
    await send("sync_segments", { segments });
  }, [send]);

  const detectOrigin = useCallback(async () => {
    await send("detect_origin");
  }, [send]);

  const previewSegment = useCallback(async (index: number) => {
    await send("preview_segment", { index });
  }, [send]);

  const cancelPreview = useCallback(async () => {
    await send("cancel_preview");
  }, [send]);

  const rerecordSegment = useCallback(async (segment: RouteSegment) => {
    await send("rerecord_segment", { index: segment.index, mode: segment.mode, action: segment.action });
  }, [send]);

  const cancelSegment = useCallback(async () => {
    await send("cancel_segment");
  }, [send]);

  const recordAltitude = useCallback(async (kind: AltitudeKind) => {
    await send("record_altitude", { kind });
  }, [send]);

  const startTeleport = useCallback(async () => {
    await send("start_teleport");
  }, [send]);

  const finishTeleport = useCallback(async () => {
    await send("finish_teleport");
  }, [send]);

  const clearTeleport = useCallback(async () => {
    await send("clear_teleport");
  }, [send]);

  const exportBossPreset = useCallback(
    async (bossName: string, options?: { startTeleportId?: string | null; registerIndex?: boolean }) => {
      await send("export_boss_preset", {
        bossName,
        startTeleportId: options?.startTeleportId ?? null,
        registerIndex: options?.registerIndex ?? true,
        save: true,
      });
    },
    [send],
  );

  const clearDetectedTeleport = useCallback(() => update({ detectedTeleport: null }), [update]);
  const clearNotice = useCallback(() => update({ notice: null, error: null }), [update]);

  return useMemo(() => ({
    state,
    startSession,
    stopSession,
    startSegment,
    finishSegment,
    splitSegment,
    setPreview,
    syncSegments,
    detectOrigin,
    previewSegment,
    cancelPreview,
    rerecordSegment,
    cancelSegment,
    recordAltitude,
    startTeleport,
    finishTeleport,
    clearTeleport,
    exportBossPreset,
    clearDetectedTeleport,
    clearNotice,
  }), [
    state,
    startSession,
    stopSession,
    startSegment,
    finishSegment,
    splitSegment,
    setPreview,
    syncSegments,
    detectOrigin,
    previewSegment,
    cancelPreview,
    rerecordSegment,
    cancelSegment,
    recordAltitude,
    startTeleport,
    finishTeleport,
    clearTeleport,
    exportBossPreset,
    clearDetectedTeleport,
    clearNotice,
  ]);
}
