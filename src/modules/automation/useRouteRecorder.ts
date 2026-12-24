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

export interface RecorderViewState {
  sessionId: string;
  ready: boolean;
  activeSegment: { mode: RouteMode; action: RouteAction; rerecord: boolean } | null;
  recordingTeleport: boolean;
  recordedTeleportSteps: TeleportMacroStep[];
  liveTrail: RouteWaypoint[];
  notice: string | null;
  error: string | null;
  existing: boolean;
}

export interface RouteRecorderController {
  state: RecorderViewState;
  startSession: (route: AutomationRoute, level?: string) => Promise<void>;
  stopSession: () => Promise<void>;
  startSegment: (mode: RouteMode, action: RouteAction, options?: { scanDirs?: number; timeoutSec?: number }) => Promise<void>;
  finishSegment: () => Promise<void>;
  rerecordSegment: (segment: RouteSegment) => Promise<void>;
  cancelSegment: () => Promise<void>;
  recordAltitude: (kind: AltitudeKind) => Promise<void>;
  startTeleport: () => Promise<void>;
  finishTeleport: () => Promise<void>;
  clearTeleport: () => Promise<void>;
  clearNotice: () => void;
}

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
    sessionId: "", ready: false, activeSegment: null, recordingTeleport: false, recordedTeleportSteps: [], liveTrail: [], notice: null, error: null, existing: false,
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
        update({ ready: true, existing: Boolean(payload.existing), notice: "分段录制通道已就绪，选择方式与动作后开始录制本段。", error: null });
        break;
      case "sample":
        if (typeof payload.x === "number" && typeof payload.y === "number") {
          setState((previous) => previous.activeSegment
            ? { ...previous, liveTrail: [...previous.liveTrail.slice(-399), { x: payload.x as number, y: payload.y as number }] }
            : previous);
        }
        break;
      case "segment_started": {
        const mode = (payload.mode === "mount" || payload.mode === "fly") ? payload.mode : "walk";
        const action = payload.action ?? "move";
        update({ activeSegment: { mode, action: action as RouteAction, rerecord: Boolean(payload.rerecord) }, liveTrail: [], error: null,
          notice: payload.rerecord ? "正在重录本段，录完后会覆盖原来的这一段。" : "正在录制本段，按结束后保存。" });
        break;
      }
      case "segment_finished": {
        const q = payload.quality;
        let message = payload.segment ? `已保存第 ${payload.segment.index + 1} 段。` : "已保存本段。";
        if (q) {
          message += ` 有效采样 ${q.accepted} 次，剔除 ${q.rejected} 次。`;
          if (q.lostCount) message += ` 定位中断 ${q.lostCount} 次，最长 ${q.maxLostSec} 秒，请检查本段或重录。`;
        }
        update({ activeSegment: null, liveTrail: [], notice: message, error: null });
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
        update({ activeSegment: null, liveTrail: [], notice: "已取消本段录制，原有路线未改变。", error: null });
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
      case "error":
        update({ error: payload.message ?? "录制指令未执行", notice: null });
        break;
      case "stop":
        update({ ready: false, activeSegment: null, liveTrail: [], notice: "录制会话已结束。" });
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
          update({ sessionId: "", ready: false, activeSegment: null, liveTrail: [], notice: "录制会话已结束。" });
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
      update({ error: null, notice: "正在启动分段录制，请稍候…", ready: false, existing: false, activeSegment: null, liveTrail: [] });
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
      update({ sessionId: "", ready: false, activeSegment: null, liveTrail: [], notice: "录制会话已结束。" });
    }
  }, [update]);

  const startSegment = useCallback(async (mode: RouteMode, action: RouteAction, options?: { scanDirs?: number; timeoutSec?: number }) => {
    await send("start_segment", { mode, action, ...options });
  }, [send]);

  const finishSegment = useCallback(async () => {
    await send("finish_segment");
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

  const clearNotice = useCallback(() => update({ notice: null, error: null }), [update]);

  return useMemo(() => ({
    state, startSession, stopSession, startSegment, finishSegment, rerecordSegment, cancelSegment, recordAltitude,
    startTeleport, finishTeleport, clearTeleport, clearNotice,
  }), [state, startSession, stopSession, startSegment, finishSegment, rerecordSegment, cancelSegment, recordAltitude,
    startTeleport, finishTeleport, clearTeleport, clearNotice]);
}
