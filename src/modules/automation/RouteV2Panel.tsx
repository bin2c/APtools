import { useEffect, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { Download, Trash2, Upload } from "lucide-react";
import { isTauriRuntime } from "@/services/nativeBridge";
import type { AltitudeKind, AutomationRoute, RouteAction, RouteKind, RouteMode, RouteSegment } from "@/types/automation";
import type { RouteRecorderController } from "./useRouteRecorder";
import {
  ACTION_LABELS,
  ALTITUDE_KINDS,
  ALTITUDE_LABELS,
  KIND_LABELS,
  MODE_LABELS,
  ROUTE_ACTIONS,
  ROUTE_KINDS,
  routeSegments,
} from "./routeV2Codec";
import { useTeleportCatalog } from "./teleportCatalog";

interface RouteV2PanelProps {
  route: AutomationRoute | null;
  selectedSegment: number;
  onSelectSegment: (index: number) => void;
  updateRoute: (mutate: (current: AutomationRoute) => AutomationRoute) => void;
  recorder: RouteRecorderController;
  onExport: () => void;
  onImportText: (text: string) => void;
}

const inputClass = "h-7 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 text-[12px] text-[var(--text-primary)]";
const smallButton = "h-7 px-2 rounded-md border border-[var(--border-subtle)] text-[11.5px] font-medium cursor-pointer disabled:opacity-40 hover:border-[var(--accent)]";

function segDist(a: { x: number; y: number }, b: { x: number; y: number }): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function segmentQuality(segment: RouteSegment, prev: RouteSegment | null): {
  length: number;
  gap: number | null;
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
  const prevStart = prev?.waypoints[0] ?? null;
  const curStart = pts[0] ?? null;
  const curEnd = pts[pts.length - 1] ?? null;
  const gap = prevEnd && curStart ? segDist(prevEnd, curStart) : null;

  if (pts.length < 2 || length < 50) {
    return { length, gap, badge: "过短", tone: "warn", tip: "位移太短或路点过少，建议删除或重录" };
  }
  if (
    prevStart && prevEnd && curStart && curEnd &&
    ((segDist(prevStart, curStart) < 120 && segDist(prevEnd, curEnd) < 120) ||
      (segDist(prevStart, curEnd) < 120 && segDist(prevEnd, curStart) < 120))
  ) {
    return { length, gap, badge: "疑似重叠", tone: "warn", tip: "与上一段高度重合，可删除多余段" };
  }
  if (gap !== null && gap > 280) {
    return { length, gap, badge: "衔接较远", tone: "warn", tip: `距上段终点 ${Math.round(gap)}，中间存在断层` };
  }
  return { length, gap, badge: "良好", tone: "ok", tip: "轨迹完整、衔接正常" };
}

export function RouteV2Panel({ route, selectedSegment, onSelectSegment, updateRoute, recorder, onExport, onImportText }: RouteV2PanelProps) {
  const mode: RouteMode = "fly";
  const [action, setAction] = useState<RouteAction>("move");
  const [scanDirs, setScanDirs] = useState(4);
  const [timeoutSec, setTimeoutSec] = useState(120);
  const teleportCatalog = useTeleportCatalog();
  const regionBeacons = route ? (teleportCatalog[route.region] ?? []) : [];
  const fileRef = useRef<HTMLInputElement | null>(null);
  const { state } = recorder;
  const segments = route ? routeSegments(route) : [];
  const hasSegments = Boolean(route?.segments && route.segments.length > 0);
  const recording = Boolean(state.activeSegment);
  const teleportStepCount = route?.startTeleportSteps?.length || state.recordedTeleportSteps.length;

  useEffect(() => {
    if (!state.recordingTeleport && state.recordedTeleportSteps.length > 0 && route) {
      if ((route.startTeleportSteps?.length ?? 0) !== state.recordedTeleportSteps.length) {
        updateRoute((current) => ({ ...current, startTeleportSteps: state.recordedTeleportSteps }));
      }
    }
  }, [route, state.recordedTeleportSteps, state.recordingTeleport, updateRoute]);

  const f7RecRef = useRef({ ready: state.ready, recording, mode, action, scanDirs, timeoutSec, recorder });
  f7RecRef.current = { ready: state.ready, recording, mode, action, scanDirs, timeoutSec, recorder };

  useEffect(() => {
    if (!isTauriRuntime()) return;
    let alive = true;
    let unlisten: (() => void) | null = null;
    void listen("automation-f7-hotkey", () => {
      if (!alive) return;
      const cur = f7RecRef.current;
      if (!cur.ready) return;
      if (cur.recording) {
        void cur.recorder.finishSegment();
      } else {
        void cur.recorder.startSegment(cur.mode, cur.action, { scanDirs: cur.scanDirs, timeoutSec: cur.timeoutSec });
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

  const handleDeleteSegment = (targetIndex: number) => {
    updateRoute((current) => {
      const remaining = routeSegments(current)
        .filter((seg) => seg.index !== targetIndex)
        .map((seg, idx) => ({ ...seg, index: idx }));
      const flat = remaining.flatMap((seg) => seg.waypoints);
      return {
        ...current,
        segments: remaining.length > 0 ? remaining : undefined,
        waypoints: flat.length > 0 ? flat : current.waypoints.slice(0, 2),
      };
    });
    if (selectedSegment === targetIndex) {
      onSelectSegment(Math.max(0, targetIndex - 1));
    }
  };

  const handleFile = async (file: File | undefined) => {
    if (!file) return;
    try {
      onImportText(await file.text());
    } catch {
      onImportText("");
    }
  };

  return (
    <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="text-[12px] font-semibold text-[var(--text-secondary)]">分段录制与路线文件</div>
        <div className="flex gap-1">
          <button type="button" className={`${smallButton} flex items-center gap-1`} onClick={() => fileRef.current?.click()}>
            <Upload className="w-3 h-3" /> 导入
          </button>
          <button type="button" className={`${smallButton} flex items-center gap-1`} disabled={!route} onClick={onExport}>
            <Download className="w-3 h-3" /> 导出
          </button>
        </div>
        <input
          ref={fileRef}
          type="file"
          accept=".json,application/json"
          className="hidden"
          aria-label="选择要导入的路线文件"
          onChange={(event) => {
            void handleFile(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
      </div>

      {route ? (
        <>
          <div className="grid grid-cols-2 gap-1.5">
            <label className="text-[11px] text-[var(--text-muted)] space-y-1">
              路线类型
              <select
                className={inputClass}
                value={route.type ?? "route"}
                onChange={(event) => updateRoute((current) => ({ ...current, type: event.target.value as RouteKind }))}
              >
                {ROUTE_KINDS.map((kind) => <option key={kind} value={kind}>{KIND_LABELS[kind]}</option>)}
              </select>
            </label>
            <label className="text-[11px] text-[var(--text-muted)] space-y-1">
              起始传送点（编号）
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
          </div>

          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2 space-y-1.5">
            {!state.sessionId ? (
              <button
                type="button"
                className="w-full h-7 rounded-md text-[12px] font-semibold cursor-pointer"
                style={{ backgroundColor: "var(--accent)", color: "#fff" }}
                onClick={() => void recorder.startSession(route)}
              >
                开始分段录制
              </button>
            ) : (
              <div className="flex items-center gap-1.5">
                <span className={`flex-1 text-[11.5px] ${state.ready ? "text-[var(--accent)]" : "text-[var(--text-muted)]"}`}>
                  {state.ready ? "录制通道已就绪" : "正在连接录制通道…"}
                </span>
                <button type="button" className="h-7 px-2 rounded-md border border-[var(--danger)] text-[11.5px] text-[var(--danger)] cursor-pointer" onClick={() => void recorder.stopSession()}>
                  结束录制
                </button>
              </div>
            )}

            {state.ready ? (
              <>
                <div className="flex items-center gap-1.5">
                  {state.recordingTeleport ? (
                    <button
                      type="button"
                      className="flex-1 h-7 rounded-md text-[11.5px] font-semibold cursor-pointer"
                      style={{ backgroundColor: "var(--warning)", color: "#fff" }}
                      onClick={() => void recorder.finishTeleport()}
                    >
                      完成传送录制（已录 {state.recordedTeleportSteps.length} 步）
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={recording}
                      className="flex-1 h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11.5px] font-medium text-[var(--text-primary)] cursor-pointer disabled:opacity-40 hover:border-[var(--accent)]"
                      onClick={() => void recorder.startTeleport()}
                    >
                      {teleportStepCount > 0 ? `重录起始传送（已录 ${teleportStepCount} 步）` : "录制起始传送（开图→点传送）"}
                    </button>
                  )}
                  {teleportStepCount > 0 && !state.recordingTeleport ? (
                    <button
                      type="button"
                      className="h-7 px-2 rounded-md border border-[var(--border-subtle)] text-[11px] text-[var(--text-muted)] hover:text-[var(--danger)] cursor-pointer"
                      onClick={() => {
                        void recorder.clearTeleport();
                        updateRoute((current) => ({ ...current, startTeleportSteps: undefined }));
                      }}
                    >
                      清除
                    </button>
                  ) : null}
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  <label className="text-[11px] text-[var(--text-muted)] space-y-1">
                    本段动作
                    <select className={inputClass} value={action} disabled={recording} onChange={(event) => setAction(event.target.value as RouteAction)}>
                      {ROUTE_ACTIONS.map((item) => <option key={item} value={item}>{ACTION_LABELS[item]}</option>)}
                    </select>
                  </label>
                  <label className="text-[11px] text-[var(--text-muted)] space-y-1">
                    环视方向数
                    <input type="number" min={1} max={12} className={inputClass} value={scanDirs} disabled={recording}
                      onChange={(event) => setScanDirs(Math.max(1, Math.min(12, Math.round(Number(event.target.value) || 4))))} />
                  </label>
                  <label className="text-[11px] text-[var(--text-muted)] space-y-1">
                    本段限时（秒）
                    <input type="number" min={0.1} max={3600} className={inputClass} value={timeoutSec} disabled={recording}
                      onChange={(event) => setTimeoutSec(Math.max(0.1, Math.min(3600, Number(event.target.value) || 120)))} />
                  </label>
                </div>
                {recording && state.activeSegment ? (
                  <div className="space-y-1.5">
                    <div className="text-[11.5px] text-[var(--text-secondary)]">
                      正在录制：{MODE_LABELS[state.activeSegment.mode]} · {ACTION_LABELS[state.activeSegment.action]}
                      {state.activeSegment.rerecord ? "（重录中）" : ""}
                    </div>
                    <div className="flex gap-1.5">
                      <button type="button" className="flex-1 h-7 rounded-md text-[12px] font-semibold cursor-pointer"
                        style={{ backgroundColor: "var(--accent)", color: "#fff" }} onClick={() => void recorder.finishSegment()}>
                        结束本段 (F7)
                      </button>
                      <button type="button" className="h-7 px-2 rounded-md border border-[var(--border-subtle)] text-[11.5px] cursor-pointer" onClick={() => void recorder.cancelSegment()}>
                        取消本段
                      </button>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {ALTITUDE_KINDS.map((kind: AltitudeKind) => (
                        <button key={kind} type="button" className={smallButton} onClick={() => void recorder.recordAltitude(kind)}>
                          {ALTITUDE_LABELS[kind]}提示
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  <button
                    type="button"
                    className="w-full h-7 rounded-md border border-[var(--accent)] text-[12px] font-medium text-[var(--accent)] cursor-pointer"
                    onClick={() => void recorder.startSegment(mode, action, { scanDirs, timeoutSec })}
                  >
                    开始录制本段 (F7)
                  </button>
                )}
              </>
            ) : null}

            {state.error ? <div role="alert" className="text-[11.5px] text-[var(--danger)]">{state.error}</div> : null}
            {state.notice ? <div role="status" className="text-[11.5px] text-[var(--text-secondary)]">{state.notice}</div> : null}
          </div>

          {hasSegments ? (
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                <span>分段列表（共 {segments.length} 段 · 点击可在地图高亮）</span>
              </div>
              <div className="max-h-52 overflow-auto space-y-1 pr-0.5">
                {segments.map((segment, position) => {
                  const active = segment.index === selectedSegment;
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
                      className={`flex items-center justify-between gap-1.5 rounded-md border px-2 py-1.5 cursor-pointer ${
                        active ? "border-[var(--accent)] bg-[var(--bg-active)]" : "border-transparent hover:bg-[var(--bg-hover)]"
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 text-[11.5px] font-medium">
                          <span className="truncate">
                            第 {position + 1} 段 · {MODE_LABELS[segment.mode]} · {ACTION_LABELS[segment.action]}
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
                        <div className="text-[10.5px] text-[var(--text-muted)]">
                          路程 {Math.round(quality.length)} · {segment.waypoints.length} 点
                          {quality.gap !== null ? ` · 衔接 ${Math.round(quality.gap)}` : ""}
                        </div>
                        <div className="mt-1 flex items-center gap-1" onClick={(event) => event.stopPropagation()}>
                          <span className="text-[10px] text-[var(--text-muted)] shrink-0">段前传送:</span>
                          <select
                            value={segment.teleportId ?? ""}
                            disabled={recording}
                            onChange={(event) => {
                              const nextTp = event.target.value || null;
                              updateRoute((current) => ({
                                ...current,
                                segments: routeSegments(current).map((item) =>
                                  item.index === segment.index ? { ...item, teleportId: nextTp } : item),
                              }));
                            }}
                            className="h-5 min-w-0 flex-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-1 text-[10.5px] text-[var(--text-primary)]"
                          >
                            <option value="">不传送（接着飞）</option>
                            {regionBeacons.map((beacon) => (
                              <option key={beacon.id} value={beacon.id}>{beacon.label}</option>
                            ))}
                          </select>
                        </div>
                      </div>
                      <div className="shrink-0 flex items-center gap-1">
                        <button
                          type="button"
                          disabled={recording || !state.ready}
                          title={!state.ready ? "先开始分段录制" : "重录这一段"}
                          className="h-6 px-2 rounded-md border border-[var(--border-subtle)] text-[11px] cursor-pointer disabled:opacity-40 hover:border-[var(--accent)]"
                          onClick={(event) => { event.stopPropagation(); onSelectSegment(segment.index); void recorder.rerecordSegment(segment); }}
                        >
                          重录
                        </button>
                        <button
                          type="button"
                          disabled={recording}
                          title="删除这一段"
                          aria-label={`删除第 ${position + 1} 段`}
                          className="h-6 w-6 rounded-md border border-[var(--border-subtle)] text-[var(--text-muted)] flex items-center justify-center cursor-pointer disabled:opacity-40 hover:border-[var(--danger)] hover:text-[var(--danger)]"
                          onClick={(event) => { event.stopPropagation(); handleDeleteSegment(segment.index); }}
                        >
                          <Trash2 className="w-3 h-3" />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="text-[11px] text-[var(--text-muted)] leading-relaxed">
              这是一条旧式直线路点路线，会按步行移动正常运行。开车内分段录制后会自动替换为分段路线。
            </div>
          )}
        </>
      ) : (
        <div className="text-[11.5px] text-[var(--text-muted)]">先在左侧选择或新建一条路线。</div>
      )}
    </div>
  );
}
