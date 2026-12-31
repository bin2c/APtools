import { useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Crosshair,
  LocateFixed,
  Play,
  Settings2,
  Square,
  Trash2,
} from "lucide-react";
import { isTauriRuntime } from "@/services/nativeBridge";
import type { AutomationRoute, RouteAction, RouteKind, RouteMode, RouteSegment } from "@/types/automation";
import type { RouteRecorderController } from "./useRouteRecorder";
import {
  ACTION_LABELS,
  MODE_LABELS,
  ROUTE_ACTIONS,
  ROUTE_MODES,
  routeSegments,
} from "./routeV2Codec";
import { FLS_BOSS_ORDER, XYSG_BOSS_ORDER } from "@/utils/bossQueue";
import { useTeleportCatalog } from "./teleportCatalog";

interface RouteV2PanelProps {
  route: AutomationRoute | null;
  purpose?: PurposeId;
  selectedSegment: number;
  onSelectSegment: (index: number) => void;
  onFocusSegment?: (segment: RouteSegment) => void;
  updateRoute: (
    mutate: (current: AutomationRoute) => AutomationRoute,
    options?: { persist?: boolean; toast?: string },
  ) => void;
  onBeforeStartRecord?: () => Promise<void>;
  recorder: RouteRecorderController;
}

export type PurposeId = "shiny_clear" | "map_boss" | "kibo_egg" | "random_chest" | "plain_move";

export const PURPOSES: Array<{
  id: PurposeId;
  label: string;
  shortLabel: string;
  defaultPrefix: string;
  desc: string;
  routeType: RouteKind;
  defaultAction: RouteAction;
  loop: boolean;
}> = [
  { id: "shiny_clear", label: "刷闪清怪", shortLabel: "刷闪", defaultPrefix: "刷闪路线", desc: "到点自动清怪，遇真星彩立即停机保护", routeType: "shiny", defaultAction: "scan_and_fight", loop: true },
  { id: "map_boss", label: "地图 Boss", shortLabel: "Boss", defaultPrefix: "Boss路线", desc: "录制传送点（或 Boss 头像直传）→ 首领路线，保存后直接替换「刷地图 Boss」预设", routeType: "boss", defaultAction: "boss_engage", loop: false },
  { id: "kibo_egg", label: "奇波蛋", shortLabel: "奇波蛋", defaultPrefix: "奇波蛋路线", desc: "内置全图奇波蛋参考坐标点，按点位自录专属捡蛋路线（无第三方轨迹）", routeType: "route", defaultAction: "collect", loop: false },
  { id: "random_chest", label: "随机宝箱", shortLabel: "宝箱", defaultPrefix: "随机宝箱路线", desc: "内置新芽 41 / 弗利斯 51 随机宝箱参考坐标点，按点位自录专属开箱路线（无第三方轨迹）", routeType: "route", defaultAction: "collect", loop: false },
  { id: "plain_move", label: "普通跑图", shortLabel: "跑图", defaultPrefix: "跑图路线", desc: "沿途顺滑扫星彩，不停下清怪", routeType: "route", defaultAction: "move", loop: false },
];

const inputClass = "h-7 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 text-[11.5px] text-[var(--text-primary)]";

export function inferPurpose(route: AutomationRoute | null): PurposeId {
  if (!route) return "shiny_clear";
  if (route.type === "boss") return "map_boss";
  if (route.type === "shiny") return "shiny_clear";
  const segs = route.segments ?? [];
  if (segs.some((s) => s.action === "boss_engage")) return "map_boss";
  if (route.id.includes("_egg_") || /奇波蛋|捡蛋|蛋位/.test(route.name)) return "kibo_egg";
  if (route.id.includes("_chest_") || route.id.includes("_collect_") || /宝箱|开箱|采集/.test(route.name)) return "random_chest";
  if (segs.some((s) => s.action === "collect")) return "random_chest";
  if (segs.some((s) => s.action === "scan_and_fight")) return "shiny_clear";
  return "plain_move";
}

function bossesForRegion(region: AutomationRoute["region"] | undefined): readonly string[] {
  if (region === "fls") return FLS_BOSS_ORDER;
  if (region === "xysg") return XYSG_BOSS_ORDER;
  return [];
}

function matchBossName(routeName: string | undefined, candidates: readonly string[]): string {
  const raw = String(routeName ?? "").trim();
  const exact = candidates.find((b) => raw === b || raw.includes(b));
  return exact ?? candidates[0] ?? "";
}

function segDist(a: { x: number; y: number }, b: { x: number; y: number }): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function segmentQuality(segment: RouteSegment, prev: RouteSegment | null): {
  length: number;
  badge: string;
  tone: "ok" | "warn";
  tip: string;
} {
  const pts = segment.waypoints;
  let length = 0;
  for (let i = 1; i < pts.length; i += 1) {
    length += segDist(pts[i - 1], pts[i]);
  }
  const prevEnd = prev?.waypoints[prev.waypoints.length - 1] ?? null;
  const curStart = pts[0] ?? null;
  const gap = prevEnd && curStart ? segDist(prevEnd, curStart) : null;

  if (segment.teleportId) {
    return { length, badge: "传送衔接", tone: "ok", tip: "本段前会先传送到指定信标，清零偏移" };
  }
  if (pts.length < 2 || (length < 25 && segment.action === "move")) {
    return { length, badge: "过短", tone: "warn", tip: "位移过短，建议重录或删除" };
  }
  if (gap !== null && gap > 280) {
    return { length, badge: "断层", tone: "warn", tip: `距上段终点 ${Math.round(gap)}，可在编辑里设段前传送` };
  }
  return { length, badge: "正常", tone: "ok", tip: "轨迹完整、衔接正常" };
}

export function RouteV2Panel({
  route,
  purpose: controlledPurpose,
  selectedSegment,
  onSelectSegment,
  onFocusSegment,
  updateRoute,
  onBeforeStartRecord,
  recorder,
}: RouteV2PanelProps) {
  const purpose: PurposeId = controlledPurpose ?? inferPurpose(route);
  const [targetBossName, setTargetBossName] = useState<string>(() =>
    matchBossName(route?.name, bossesForRegion(route?.region)),
  );
  const [expandedSeg, setExpandedSeg] = useState<number | null>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [scanDirs, setScanDirs] = useState(4);
  const [timeoutSec, setTimeoutSec] = useState(120);
  const teleportCatalog = useTeleportCatalog();
  const regionBeacons = route ? (teleportCatalog[route.region] ?? []) : [];
  const bossBeacons = regionBeacons.filter((b) => b.category === "boss");
  const nodeBeacons = regionBeacons.filter((b) => b.category !== "boss");
  const regionBossList = bossesForRegion(route?.region);
  const directBossBeacon = bossBeacons.find((b) => b.name === targetBossName || b.name.endsWith(`·${targetBossName}`)) ?? null;
  const autoDetectedSessionRef = useRef<string>("");

  const { state } = recorder;
  const segments = route ? routeSegments(route) : [];
  const hasSegments = Boolean(route?.segments && route.segments.length > 0);
  const recording = Boolean(state.activeSegment);
  const previewing = state.previewingIndex !== null;
  const teleportStepCount = route?.startTeleportSteps?.length || state.recordedTeleportSteps.length;

  const currentPurpose = PURPOSES.find((p) => p.id === purpose) ?? PURPOSES[0];
  const segmentAction: RouteAction = currentPurpose.defaultAction;

  useEffect(() => {
    setTargetBossName(matchBossName(route?.name, bossesForRegion(route?.region)));
    setExpandedSeg(null);
  }, [route?.id, route?.region]);

  useEffect(() => {
    if (state.ready) {
      void recorder.setPreview("walk", currentPurpose.defaultAction);
    }
  }, [currentPurpose.defaultAction, recorder, state.ready]);

  // Sync current UI segments & auto-detect starting teleport once when recorder session becomes ready
  useEffect(() => {
    if (!state.ready || !state.sessionId || !route) return;
    if (autoDetectedSessionRef.current === state.sessionId) return;
    autoDetectedSessionRef.current = state.sessionId;
    const currentSegments = (route.segments && route.segments.length > 0)
      ? routeSegments(route).filter((s) => s.waypoints.length > 0)
      : (route.waypoints.length >= 2 ? routeSegments(route) : []);
    void recorder.syncSegments(currentSegments);
    if (!route.startTeleportId) {
      void recorder.detectOrigin();
    }
  }, [recorder, route, state.ready, state.sessionId]);

  useEffect(() => {
    if (state.detectedOrigin && route && route.startTeleportId !== state.detectedOrigin.teleportId) {
      updateRoute((current) => ({ ...current, startTeleportId: state.detectedOrigin!.teleportId }));
    }
  }, [route, state.detectedOrigin, updateRoute]);

  useEffect(() => {
    if (!state.recordingTeleport && state.recordedTeleportSteps.length > 0 && route) {
      if ((route.startTeleportSteps?.length ?? 0) !== state.recordedTeleportSteps.length) {
        updateRoute((current) => ({ ...current, startTeleportSteps: state.recordedTeleportSteps }));
      }
    }
  }, [route, state.recordedTeleportSteps, state.recordingTeleport, updateRoute]);

  const hotkeyRef = useRef({
    ready: state.ready,
    recording,
    action: segmentAction,
    scanDirs,
    timeoutSec,
    startTeleportId: route?.startTeleportId ?? null,
    detectedTeleport: state.detectedTeleport,
    recorder,
  });
  hotkeyRef.current = {
    ready: state.ready,
    recording,
    action: segmentAction,
    scanDirs,
    timeoutSec,
    startTeleportId: route?.startTeleportId ?? null,
    detectedTeleport: state.detectedTeleport,
    recorder,
  };

  useEffect(() => {
    if (!isTauriRuntime()) return;
    let alive = true;
    const unlisteners: Array<() => void> = [];
    const bind = async () => {
      const u7 = await listen("automation-f7-hotkey", () => {
        if (!alive) return;
        const cur = hotkeyRef.current;
        if (!cur.ready) return;
        if (cur.recording) {
          void cur.recorder.finishSegment();
        } else {
          void cur.recorder.startSegment("walk", cur.action, {
            scanDirs: cur.scanDirs,
            timeoutSec: cur.timeoutSec,
            teleportId: cur.detectedTeleport?.id ?? null,
            startTeleportId: cur.startTeleportId,
            autoMode: true,
            strictGuard: true,
          });
        }
      });
      const u8 = await listen("automation-f8-hotkey", () => {
        if (!alive) return;
        const cur = hotkeyRef.current;
        if (!cur.ready) return;
        if (cur.recording) {
          void cur.recorder.splitSegment("walk", cur.action, {
            scanDirs: cur.scanDirs,
            timeoutSec: cur.timeoutSec,
            teleportId: cur.detectedTeleport?.id ?? null,
            startTeleportId: cur.startTeleportId,
            autoMode: true,
            strictGuard: true,
          });
        } else {
          void cur.recorder.startSegment("walk", cur.action, {
            scanDirs: cur.scanDirs,
            timeoutSec: cur.timeoutSec,
            teleportId: cur.detectedTeleport?.id ?? null,
            startTeleportId: cur.startTeleportId,
            autoMode: true,
            strictGuard: true,
          });
        }
      });
      if (alive) unlisteners.push(u7, u8);
      else { u7(); u8(); }
    };
    void bind();
    return () => {
      alive = false;
      for (const fn of unlisteners) fn();
    };
  }, []);

  const handleFinishAllRecording = async () => {
    if (recording) {
      await recorder.finishSegment();
      // Give the runner a short moment to flush the final saved segment before stopping session
      await new Promise((resolve) => window.setTimeout(resolve, 250));
    }
    await recorder.stopSession();
  };

  const handleStartRecordingSession = async () => {
    if (!route) return;
    if (onBeforeStartRecord) {
      await onBeforeStartRecord();
    }
    await recorder.startSession(route);
  };

  const commitSegments = (nextSegments: RouteSegment[]) => {
    const normalized = nextSegments.map((seg, idx) => ({ ...seg, index: idx }));
    updateRoute(
      (current) => {
        const flat = normalized.flatMap((seg) => seg.waypoints);
        return {
          ...current,
          segments: normalized.length > 0 ? normalized : undefined,
          waypoints: flat,
        };
      },
      { persist: true },
    );
    if (state.ready && !recording) {
      void recorder.syncSegments(normalized);
    }
  };

  const handleDeleteSegment = (targetIndex: number) => {
    commitSegments(segments.filter((seg) => seg.index !== targetIndex));
    if (selectedSegment === targetIndex) {
      onSelectSegment(Math.max(0, targetIndex - 1));
    }
  };

  const handleMoveSegment = (position: number, delta: -1 | 1) => {
    const target = position + delta;
    if (target < 0 || target >= segments.length) return;
    const copy = [...segments];
    const [moved] = copy.splice(position, 1);
    copy.splice(target, 0, moved);
    commitSegments(copy);
    onSelectSegment(target);
  };

  const handlePatchSegment = (targetIndex: number, patch: Partial<RouteSegment>) => {
    commitSegments(segments.map((item) => (item.index === targetIndex ? { ...item, ...patch } : item)));
  };

  if (!route) {
    return (
      <div className="h-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col items-center justify-center text-center gap-2 text-[var(--text-muted)]">
        <div className="text-[13px] font-medium text-[var(--text-primary)]">尚未选择{currentPurpose.label}路线</div>
        <div className="text-[12px]">点击左侧「+ 新建{currentPurpose.shortLabel}路线」即可直接开始录制</div>
      </div>
    );
  }

  const startBeaconLabel =
    regionBeacons.find((b) => b.id === route.startTeleportId)?.label ||
    (route.startTeleportId ? route.startTeleportId : "点击地图传送点或自动识别");

  return (
    <div className="h-full flex flex-col gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 min-h-0">
      {/* Dedicated Page Header & Boss Selector */}
      <div className="shrink-0 space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-[var(--bg-active)] border border-[var(--accent)]/40 text-[11.5px] font-semibold text-[var(--accent)]">
            {currentPurpose.label}专属工作台
          </span>
          <span className="text-[10.5px] text-[var(--text-muted)]">默认动作：{ACTION_LABELS[segmentAction]}</span>
        </div>
        <div className="text-[11px] text-[var(--text-muted)]">{currentPurpose.desc}</div>
        {purpose === "map_boss" && regionBossList.length > 0 ? (
          <div className="rounded-lg border border-amber-500/35 bg-amber-500/8 p-2 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <label className="text-[11px] font-semibold text-[var(--text-primary)] shrink-0">目标地图 Boss</label>
              <select
                disabled={recording}
                value={targetBossName}
                onChange={(e) => {
                  const chosen = e.target.value;
                  setTargetBossName(chosen);
                  const matchedBeacon = bossBeacons.find((b) => b.name === chosen || b.name.endsWith(`·${chosen}`));
                  updateRoute((current) => ({
                    ...current,
                    type: "boss",
                    loop: false,
                    name: chosen,
                    ...(matchedBeacon ? { startTeleportId: matchedBeacon.id } : {}),
                  }));
                }}
                className="h-7 flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 text-[11.5px] font-medium text-[var(--text-primary)]"
              >
                {regionBossList.map((boss) => (
                  <option key={boss} value={boss}>{boss}</option>
                ))}
              </select>
            </div>
            <div className="flex items-center justify-between gap-1.5 text-[10.5px] text-[var(--text-muted)]">
              <span>提示：Boss 本身头像也是传送点（下方可选 Boss 头像直传或普通信标）</span>
              {directBossBeacon && route.startTeleportId !== directBossBeacon.id ? (
                <button
                  type="button"
                  disabled={recording}
                  className="shrink-0 px-1.5 py-0.5 rounded border border-amber-500/50 bg-amber-500/15 text-amber-700 dark:text-amber-300 font-medium cursor-pointer"
                  onClick={() => updateRoute((current) => ({ ...current, startTeleportId: directBossBeacon.id }))}
                >
                  设为该 Boss 头像直传
                </button>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>

      {/* Step 2: Start Teleport & Recorder Control */}
      <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="text-[10.5px] text-[var(--text-muted)]">起始传送点（支持 Boss 头像直传 / 普通信标 / 地图点击）</div>
            <select
              disabled={recording}
              value={route.startTeleportId ?? ""}
              onChange={(e) => updateRoute((current) => ({ ...current, startTeleportId: e.target.value || null }))}
              title={startBeaconLabel}
              className="mt-1 h-7 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 text-[11.5px] font-medium text-[var(--text-primary)]"
            >
              <option value="">自动识别 / 点击地图选择传送点</option>
              {bossBeacons.length > 0 ? (
                <optgroup label="Boss 头像直传（Boss 本身头像即传送点）">
                  {bossBeacons.map((b) => (
                    <option key={b.id} value={b.id}>{b.label}</option>
                  ))}
                </optgroup>
              ) : null}
              {nodeBeacons.length > 0 ? (
                <optgroup label="常规传送点 / 简易节点">
                  {nodeBeacons.map((b) => (
                    <option key={b.id} value={b.id}>{b.label}</option>
                  ))}
                </optgroup>
              ) : null}
            </select>
          </div>
          {state.ready ? (
            <button
              type="button"
              disabled={recording || previewing}
              title="按游戏内当前站位自动识别最近传送点（含 Boss 头像传送点）"
              className="h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11px] text-[var(--text-secondary)] flex items-center gap-1 cursor-pointer disabled:opacity-40 hover:border-[var(--accent)] shrink-0 self-end"
              onClick={() => void recorder.detectOrigin()}
            >
              <Crosshair className="w-3.5 h-3.5" /> 识别起点
            </button>
          ) : null}
        </div>

        {!state.sessionId ? (
          <div className="space-y-2 pt-1 border-t border-[var(--border-subtle)]/60">
            <div className="text-[11.5px] text-[var(--text-secondary)] leading-relaxed">
              ② 游戏里站到起点传送点（如 <b>森彩灵蝶</b>）旁，点下方按钮开启录制通道：
            </div>
            <button
              type="button"
              className="w-full h-9 rounded-lg text-[13px] font-semibold cursor-pointer shadow-sm"
              style={{ backgroundColor: "var(--accent)", color: "#fff" }}
              onClick={() => void handleStartRecordingSession()}
            >
              开始录制
            </button>
          </div>
        ) : !state.ready ? (
          <div className="flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-subtle)]/60 text-[12px] text-[var(--text-muted)]">
            <span>正在连接游戏画面…</span>
            <button type="button" className="h-7 px-2.5 rounded-md border border-[var(--danger)] text-[11.5px] text-[var(--danger)] cursor-pointer" onClick={() => void recorder.stopSession()}>
              取消
            </button>
          </div>
        ) : (
          <div className="space-y-2 pt-1 border-t border-[var(--border-subtle)]/60">
            {state.detectedTeleport ? (
              <div className="flex items-center justify-between gap-2 rounded-md border border-purple-500/40 bg-purple-500/10 px-2.5 py-1.5 text-[11px] text-purple-300">
                <span>检测到传送：{state.detectedTeleport.name}</span>
                <button type="button" className="underline cursor-pointer" onClick={() => recorder.clearDetectedTeleport()}>忽略</button>
              </div>
            ) : null}

            {recording && state.activeSegment ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between text-[12px]">
                  <span className="font-semibold text-emerald-500 flex items-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
                    录制第 {segments.length + 1} 段 · {MODE_LABELS[state.activeSegment.mode]}
                  </span>
                  <span className={state.liveStats.lostCount > 0 ? "text-[var(--danger)] font-semibold" : "text-[var(--text-muted)] tabular-nums"}>
                    {state.liveStats.points} 点{state.liveStats.lostCount > 0 ? ` · 中断${state.liveStats.lostCount}` : ""}
                  </span>
                </div>
                <div className="text-[11px] text-[var(--text-muted)] leading-relaxed">
                  ③ 直接按平时习惯走/跳/按 <b>T</b> 起飞降落（自动识别拆段），到停靠点按 <b>F8</b> 打点切段，全部录完按 <b>F7</b> 结束。
                </div>
                <button
                  type="button"
                  className="w-full h-9 rounded-lg text-[12.5px] font-semibold cursor-pointer"
                  style={{ backgroundColor: "var(--accent)", color: "#fff" }}
                  onClick={() => void recorder.splitSegment("walk", segmentAction, { scanDirs, timeoutSec, teleportId: state.detectedTeleport?.id ?? null, startTeleportId: route.startTeleportId ?? null, autoMode: true, strictGuard: true })}
                >
                  到达点位 · 打点切段 (F8)
                </button>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    className="flex-1 h-7 rounded-md border border-[var(--accent)] text-[11.5px] font-medium text-[var(--accent)] cursor-pointer"
                    onClick={() => void recorder.finishSegment()}
                  >
                    仅结束本段 (F7)
                  </button>
                  <button
                    type="button"
                    className="h-7 px-2.5 rounded-md border border-emerald-500/60 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 text-[11.5px] font-semibold flex items-center gap-1 cursor-pointer hover:bg-emerald-500/25"
                    onClick={() => void handleFinishAllRecording()}
                  >
                    <CheckCircle2 className="w-3.5 h-3.5" /> 完成录制
                  </button>
                  <button
                    type="button"
                    className="h-7 px-2 rounded-md border border-[var(--border-subtle)] text-[11px] cursor-pointer hover:border-[var(--danger)] hover:text-[var(--danger)]"
                    onClick={() => void recorder.cancelSegment()}
                  >
                    放弃
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                <div className="text-[11px] text-[var(--text-muted)] leading-relaxed">
                  {hasSegments
                    ? `已录 ${segments.length} 段。继续录下段请按 F7，全部录完点右侧「完成路线」。`
                    : `③ 切回游戏按 F7 开始录制（走、跳、按 T 飞全部自动识别并拆段，无需选模式）。`}
                </div>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    disabled={previewing}
                    className="flex-1 h-9 rounded-lg text-[12.5px] font-semibold cursor-pointer disabled:opacity-40"
                    style={{ backgroundColor: "var(--accent)", color: "#fff" }}
                    onClick={() => void recorder.startSegment("walk", segmentAction, { scanDirs, timeoutSec, teleportId: state.detectedTeleport?.id ?? null, startTeleportId: route.startTeleportId ?? null, autoMode: true, strictGuard: true })}
                  >
                    {hasSegments ? `录第 ${segments.length + 1} 段 (F7)` : `开始录第 1 段 (F7)`}
                  </button>
                  {hasSegments ? (
                    <button
                      type="button"
                      disabled={previewing}
                      className="h-9 px-3 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[12px] font-semibold flex items-center gap-1 cursor-pointer disabled:opacity-40 shrink-0"
                      onClick={() => void handleFinishAllRecording()}
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" /> 完成路线
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] text-[12px] text-[var(--text-muted)] hover:text-[var(--danger)] hover:border-[var(--danger)] cursor-pointer shrink-0"
                      onClick={() => void recorder.stopSession()}
                    >
                      退出
                    </button>
                  )}
                </div>
                {purpose === "map_boss" && hasSegments && targetBossName ? (
                  <button
                    type="button"
                    disabled={previewing}
                    className="w-full h-8 rounded-lg border border-amber-500/60 bg-amber-500/15 hover:bg-amber-500/25 text-amber-700 dark:text-amber-300 text-[12px] font-semibold cursor-pointer disabled:opacity-40"
                    onClick={() =>
                      void recorder.exportBossPreset(targetBossName, {
                        startTeleportId: route.startTeleportId ?? null,
                        registerIndex: true,
                      })
                    }
                  >
                    保存并替换「{targetBossName}」地图 Boss 预设
                  </button>
                ) : null}
              </div>
            )}
          </div>
        )}

        {state.error ? <div role="alert" className="text-[11px] text-[var(--danger)] leading-snug">{state.error}</div> : null}
        {state.notice ? <div role="status" className="text-[11px] text-[var(--text-secondary)] leading-snug">{state.notice}</div> : null}
      </div>

      {/* Step 3: Recorded Segments List (fills remaining vertical space cleanly!) */}
      <div className="flex-1 min-h-0 flex flex-col gap-1.5">
        <div className="shrink-0 flex items-center justify-between text-[11.5px] font-semibold text-[var(--text-secondary)]">
          <span>已录途径点（{hasSegments ? segments.length : 0} 段）</span>
          {hasSegments ? <span className="text-[10.5px] font-normal text-[var(--text-muted)]">点「回放」原地实测</span> : null}
        </div>
        <div className="flex-1 min-h-0 overflow-auto space-y-1.5 pr-0.5">
          {!hasSegments ? (
            <div className="h-full min-h-[96px] rounded-lg border border-dashed border-[var(--border-subtle)] flex items-center justify-center p-4 text-center text-[11.5px] text-[var(--text-muted)]">
              还没有录制分段。点击上方「开始录制」后，在游戏里按 F7 开跑即可。
            </div>
          ) : (
            segments.map((segment, position) => {
              const active = segment.index === selectedSegment;
              const expanded = expandedSeg === segment.index;
              const prev = position > 0 ? segments[position - 1] : null;
              const quality = segmentQuality(segment, prev);
              return (
                <div
                  key={segment.index}
                  role="button"
                  tabIndex={0}
                  title={quality.tip}
                  onClick={() => onSelectSegment(segment.index)}
                  onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") onSelectSegment(segment.index); }}
                  className={`rounded-lg border px-2.5 py-2 cursor-pointer space-y-1.5 transition-colors ${
                    active ? "border-[var(--accent)] bg-[var(--bg-active)]" : "border-[var(--border-subtle)]/60 bg-[var(--bg-canvas)]/50 hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <div className="min-w-0 flex items-center gap-1.5 text-[12px]">
                      <span className="font-semibold shrink-0">#{position + 1}</span>
                      <span className="text-[11px] text-[var(--text-secondary)] truncate">
                        {MODE_LABELS[segment.mode]}·{ACTION_LABELS[segment.action]}
                      </span>
                      <span
                        className={`shrink-0 px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                          quality.tone === "ok"
                            ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                            : "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                        }`}
                      >
                        {quality.badge}
                      </span>
                    </div>
                    <div className="shrink-0 flex items-center gap-1" onClick={(event) => event.stopPropagation()}>
                      <button
                        type="button"
                        title="地图聚焦到本段"
                        className="h-6 w-6 rounded border border-[var(--border-subtle)] text-[var(--text-muted)] flex items-center justify-center cursor-pointer hover:border-[var(--accent)] hover:text-[var(--accent)]"
                        onClick={() => { onSelectSegment(segment.index); onFocusSegment?.(segment); }}
                      >
                        <LocateFixed className="w-3 h-3" />
                      </button>
                      {state.previewingIndex === segment.index ? (
                        <button
                          type="button"
                          className="h-6 px-1.5 rounded border border-[var(--danger)] text-[10.5px] text-[var(--danger)] flex items-center gap-0.5 cursor-pointer"
                          onClick={() => void recorder.cancelPreview()}
                        >
                          <Square className="w-2.5 h-2.5" /> 停
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={recording || previewing || !state.ready}
                          title={!state.ready ? "需先点上方「开始录制」连接游戏" : "原地回放实测这一段"}
                          className="h-6 px-1.5 rounded border border-[var(--border-subtle)] text-[10.5px] flex items-center gap-0.5 cursor-pointer disabled:opacity-40 hover:border-[var(--accent)]"
                          onClick={() => { onSelectSegment(segment.index); void recorder.previewSegment(segment.index); }}
                        >
                          <Play className="w-2.5 h-2.5" /> 回放
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={recording || previewing || !state.ready}
                        title={!state.ready ? "需先点上方「开始录制」" : "重录这一段"}
                        className="h-6 px-1.5 rounded border border-[var(--border-subtle)] text-[10.5px] cursor-pointer disabled:opacity-40 hover:border-[var(--accent)]"
                        onClick={() => { onSelectSegment(segment.index); void recorder.rerecordSegment(segment); }}
                      >
                        重录
                      </button>
                      <button
                        type="button"
                        title="调整本段方式/动作/段前传送"
                        className={`h-6 w-6 rounded border flex items-center justify-center cursor-pointer ${
                          expanded ? "border-[var(--accent)] text-[var(--accent)]" : "border-[var(--border-subtle)] text-[var(--text-muted)] hover:border-[var(--accent)]"
                        }`}
                        onClick={() => setExpandedSeg(expanded ? null : segment.index)}
                      >
                        <Settings2 className="w-3 h-3" />
                      </button>
                      <button
                        type="button"
                        disabled={recording}
                        aria-label={`删除第 ${position + 1} 段`}
                        className="h-6 w-6 rounded border border-[var(--border-subtle)] text-[var(--text-muted)] flex items-center justify-center cursor-pointer disabled:opacity-40 hover:border-[var(--danger)] hover:text-[var(--danger)]"
                        onClick={() => handleDeleteSegment(segment.index)}
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>

                  {expanded ? (
                    <div className="pt-1.5 space-y-1.5 border-t border-[var(--border-subtle)]/50" onClick={(event) => event.stopPropagation()}>
                      <div className="flex items-center gap-1">
                        <select
                          value={segment.mode}
                          disabled={recording}
                          onChange={(event) => handlePatchSegment(segment.index, { mode: event.target.value as RouteMode })}
                          className="h-6 flex-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-1.5 text-[11px]"
                        >
                          {ROUTE_MODES.map((m) => <option key={m} value={m}>{MODE_LABELS[m]}</option>)}
                        </select>
                        <select
                          value={segment.action}
                          disabled={recording}
                          onChange={(event) => handlePatchSegment(segment.index, { action: event.target.value as RouteAction })}
                          className="h-6 flex-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-1.5 text-[11px]"
                        >
                          {ROUTE_ACTIONS.map((a) => <option key={a} value={a}>{ACTION_LABELS[a]}</option>)}
                        </select>
                        <button type="button" disabled={recording || position === 0} title="上移" onClick={() => handleMoveSegment(position, -1)} className="h-6 w-6 rounded border border-[var(--border-subtle)] flex items-center justify-center disabled:opacity-30 cursor-pointer"><ArrowUp className="w-3 h-3" /></button>
                        <button type="button" disabled={recording || position === segments.length - 1} title="下移" onClick={() => handleMoveSegment(position, 1)} className="h-6 w-6 rounded border border-[var(--border-subtle)] flex items-center justify-center disabled:opacity-30 cursor-pointer"><ArrowDown className="w-3 h-3" /></button>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <span className="text-[10.5px] text-[var(--text-muted)] shrink-0">段前传送:</span>
                        <select
                          value={segment.teleportId ?? ""}
                          disabled={recording}
                          onChange={(event) => handlePatchSegment(segment.index, { teleportId: event.target.value || null })}
                          className="h-6 min-w-0 flex-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-1.5 text-[11px]"
                        >
                          <option value="">不传送（接着跑）</option>
                          {regionBeacons.map((beacon) => (
                            <option key={beacon.id} value={beacon.id}>{beacon.label}</option>
                          ))}
                        </select>
                      </div>
                    </div>
                  ) : null}
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Collapsible Advanced Drawer */}
      <div className="shrink-0 border-t border-[var(--border-subtle)]/60 pt-2">
        <button
          type="button"
          onClick={() => setShowAdvanced((v) => !v)}
          className="flex items-center gap-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
        >
          {showAdvanced ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
          <span>高级设置（手动选起点 / 环视次数 / 传送宏）</span>
        </button>
        {showAdvanced ? (
          <div className="mt-2 space-y-2">
            <label className="block text-[11px] text-[var(--text-muted)] space-y-1">
              手动指定起始传送点
              <select
                className={inputClass}
                value={route.startTeleportId ?? ""}
                onChange={(event) => updateRoute((current) => ({ ...current, startTeleportId: event.target.value || null }))}
              >
                <option value="">自动（最近传送点）</option>
                {regionBeacons.map((beacon) => (
                  <option key={beacon.id} value={beacon.id}>{beacon.label}</option>
                ))}
              </select>
            </label>
            {state.ready ? (
              <div className="flex items-center gap-1.5">
                {state.recordingTeleport ? (
                  <button
                    type="button"
                    className="flex-1 h-7 rounded-md text-[11px] font-semibold cursor-pointer"
                    style={{ backgroundColor: "var(--warning)", color: "#fff" }}
                    onClick={() => void recorder.finishTeleport()}
                  >
                    完成传送录制（已录 {state.recordedTeleportSteps.length} 步）
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={recording}
                    className="flex-1 h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[11px] cursor-pointer disabled:opacity-40"
                    onClick={() => void recorder.startTeleport()}
                  >
                    {teleportStepCount > 0 ? `重录开图传送（已录 ${teleportStepCount} 步）` : "自定义录制开图传送"}
                  </button>
                )}
                {teleportStepCount > 0 && !state.recordingTeleport ? (
                  <button
                    type="button"
                    className="h-7 px-2 rounded-md border border-[var(--border-subtle)] text-[11px] text-[var(--text-muted)] cursor-pointer"
                    onClick={() => {
                      void recorder.clearTeleport();
                      updateRoute((current) => ({ ...current, startTeleportSteps: undefined }));
                    }}
                  >
                    清除
                  </button>
                ) : null}
              </div>
            ) : null}
            <div className="grid grid-cols-2 gap-1.5">
              <label className="text-[11px] text-[var(--text-muted)] space-y-1">
                环视方向数
                <input type="number" min={1} max={12} className={inputClass} value={scanDirs} disabled={recording}
                  onChange={(event) => setScanDirs(Math.max(1, Math.min(12, Math.round(Number(event.target.value) || 4))))} />
              </label>
              <label className="text-[11px] text-[var(--text-muted)] space-y-1">
                单段限时（秒）
                <input type="number" min={0.1} max={3600} className={inputClass} value={timeoutSec} disabled={recording}
                  onChange={(event) => setTimeoutSec(Math.max(0.1, Math.min(3600, Number(event.target.value) || 120)))} />
              </label>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
