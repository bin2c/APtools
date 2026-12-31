import { useEffect, useRef, useState } from "react";
import { Bell, Hand } from "lucide-react";
import type {
  AutomationCapabilities,
  AutomationRegion,
  AutomationRoute,
  AutomationSessionInfo,
  RouteWaypoint,
} from "@/types/automation";
import { levelLabel, sessionStateLabel, taskLabel, isActiveSession } from "./routeEditorMath";
import { checkpointText, sessionStatusText } from "./automationUi";
import { RouteMapPreview } from "./RouteMapPreview";
import type { LiveLogEntry, LiveTelemetry } from "./TaskConfigPanel";

export interface SessionPreviewPanelProps {
  selectedSession: AutomationSessionInfo | null;
  caps: AutomationCapabilities | null;
  telemetry: LiveTelemetry;
  liveLogs: LiveLogEntry[];
  onClearLogs: () => void;
  shinyAlert: { sessionId: string; message: string } | null;
  alertSessionState: string;
  sessions: AutomationSessionInfo[];
  onTakeover: (id: string) => void;
  onResume: (id: string) => void;
  onStop: (id: string) => void;
  onSelectSession: (id: string) => void;
  /** Map preview props (displayed at the top where logs used to be) */
  mapRegion: AutomationRegion;
  mapSplitMode: boolean;
  selectedSubRouteIds: string[];
  onToggleSubRoute?: (id: string) => void;
  routes: AutomationRoute[];
  singlePreviewRoute: AutomationRoute | null;
  livePose?: RouteWaypoint | null;
}

export function SessionPreviewPanel(props: SessionPreviewPanelProps) {
  const {
    selectedSession, caps, telemetry, liveLogs, onClearLogs, shinyAlert, alertSessionState,
    sessions, onTakeover, onResume, onStop, onSelectSession,
    mapRegion, mapSplitMode, selectedSubRouteIds, onToggleSubRoute, routes, singlePreviewRoute, livePose,
  } = props;

  const [bottomTab, setBottomTab] = useState<"logs" | "sessions">("logs");
  const [nowMs, setNowMs] = useState(() => Date.now());
  const logBoxRef = useRef<HTMLDivElement | null>(null);
  const lastLogId = liveLogs[liveLogs.length - 1]?.id ?? -1;

  const isTimerRunning = Boolean(telemetry.startedAtMs && !telemetry.endedAtMs);
  useEffect(() => {
    if (!isTimerRunning) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [isTimerRunning]);

  const elapsedLabel = (() => {
    if (!telemetry.startedAtMs) return "00:00";
    const end = telemetry.endedAtMs ?? nowMs;
    const totalSec = Math.max(0, Math.floor((end - telemetry.startedAtMs) / 1000));
    const h = Math.floor(totalSec / 3600);
    const m = Math.floor((totalSec % 3600) / 60);
    const s = totalSec % 60;
    const pad = (n: number) => String(n).padStart(2, "0");
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  })();

  useEffect(() => {
    if (bottomTab !== "logs") return;
    const el = logBoxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lastLogId, bottomTab]);

  return (
    <section className="flex-1 min-w-0 min-h-0 flex flex-col gap-3.5 overflow-hidden">
      {/* 上半区：原“运行日志”位置替换为直观的路线地图展示 */}
      <RouteMapPreview
        region={mapRegion}
        splitMode={mapSplitMode}
        selectedSubRouteIds={selectedSubRouteIds}
        onToggleSubRoute={onToggleSubRoute}
        routes={routes}
        singleRoute={singlePreviewRoute}
        livePose={livePose}
      />

      {/* 下半区：下移后的“运行日志”与会话列表 */}
      <div className="flex-[0.92] min-h-[220px] az-card p-3.5 flex flex-col gap-2.5 overflow-hidden">
        <div className="shrink-0 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setBottomTab("logs")}
              className={`h-7 px-3 rounded-lg text-[13px] font-semibold cursor-pointer transition-colors ${
                bottomTab === "logs"
                  ? "bg-[var(--bg-active)] text-[var(--accent)] border border-[var(--accent)]"
                  : "text-[var(--text-secondary)] border border-transparent hover:text-[var(--text-primary)]"
              }`}
            >
              运行日志
            </button>
            <button
              type="button"
              onClick={() => setBottomTab("sessions")}
              className={`h-7 px-3 rounded-lg text-[13px] font-semibold cursor-pointer transition-colors ${
                bottomTab === "sessions"
                  ? "bg-[var(--bg-active)] text-[var(--accent)] border border-[var(--accent)]"
                  : "text-[var(--text-secondary)] border border-transparent hover:text-[var(--text-primary)]"
              }`}
            >
              任务列表 ({sessions.length})
            </button>
          </div>

          <div className="flex items-center gap-2 text-[12px] text-[var(--text-secondary)]">
            <span className="hidden sm:inline">
              {selectedSession ? `${taskLabel(selectedSession.task)} · ${sessionStateLabel(selectedSession.state)}` : "暂无任务"}
            </span>
            {bottomTab === "logs" ? (
              <button
                type="button"
                onClick={onClearLogs}
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[11.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                清空
              </button>
            ) : null}
            {selectedSession ? (
              <button
                type="button"
                onClick={() => onTakeover(selectedSession.id)}
                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[11.5px] font-medium flex items-center gap-1 cursor-pointer hover:border-[var(--accent)]"
              >
                <Hand className="w-3.5 h-3.5" /> 一键接管
              </button>
            ) : null}
          </div>
        </div>

        {shinyAlert ? (
          <div
            role="alert"
            className="shrink-0 rounded-xl border-2 px-3.5 py-2.5 flex flex-wrap items-center gap-3"
            style={{ borderColor: "var(--danger)", backgroundColor: "var(--bg-active)" }}
          >
            <Bell className="w-5 h-5 text-[var(--danger)] shrink-0" />
            <div className="flex-1 min-w-[180px]">
              <div className="text-[14px] font-bold text-[var(--danger)]">发现星彩！</div>
              <div className="text-[12px] text-[var(--text-secondary)]">
                {shinyAlert.message} · {sessionStateLabel(alertSessionState)}
              </div>
            </div>
            <button
              type="button"
              onClick={() => onTakeover(shinyAlert.sessionId)}
              className="h-8 px-3.5 rounded-xl text-[12.5px] font-bold cursor-pointer"
              style={{ backgroundColor: "var(--danger)", color: "#fff" }}
            >
              一键接管
            </button>
            <button
              type="button"
              onClick={() => onResume(shinyAlert.sessionId)}
              className="h-8 px-3.5 rounded-xl border border-[var(--accent)] text-[12.5px] font-semibold cursor-pointer text-[var(--accent)]"
            >
              继续自动
            </button>
          </div>
        ) : null}

        {bottomTab === "logs" ? (
          <>
            <div className="shrink-0 grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-1.5 text-[11.5px]">
              <div className="truncate"><span className="text-[var(--text-muted)]">坐标：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.coord}</span></div>
              <div className="truncate"><span className="text-[var(--text-muted)]">传送点：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.teleport}</span></div>
              <div className="truncate"><span className="text-[var(--text-muted)]">方式：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.moveMode}</span></div>
              <div className="truncate"><span className="text-[var(--text-muted)]">进度：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.progress}</span></div>
              <div className="truncate tabular">
                <span className="text-[var(--text-muted)]">{telemetry.endedAtMs ? "总用时：" : "已用时："}</span>
                <span className="font-semibold text-[var(--accent)]">{elapsedLabel}</span>
              </div>
              <div className="truncate tabular">
                <span className="text-[var(--text-muted)]">{telemetry.collectedLabel ? `已收集${telemetry.collectedLabel}：` : "已收集："}</span>
                <span className="font-semibold text-[var(--success)]">
                  {telemetry.collectedCount !== null && telemetry.collectedCount !== undefined
                    ? `${telemetry.collectedCount} 个`
                    : "-"}
                </span>
              </div>
            </div>

            <div
              ref={logBoxRef}
              className="flex-1 min-h-0 overflow-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5 space-y-1 font-mono text-[11.5px] leading-relaxed"
            >
              {liveLogs.length === 0 ? (
                <div className="text-[var(--text-muted)]">暂无运行日志</div>
              ) : (
                liveLogs.map((entry) => {
                  const isHighlight =
                    entry.text.includes("本轮累计收集")
                    || entry.text.includes("收集汇总")
                    || entry.text.includes("全部完成")
                    || entry.text.includes("轮完成");
                  return (
                    <div
                      key={entry.id}
                      className={
                        entry.level === "error"
                          ? "text-[var(--danger)]"
                          : entry.level === "warn"
                            ? "text-[var(--warning)]"
                            : isHighlight
                              ? "text-[var(--success)] font-semibold"
                              : "text-[var(--text-secondary)]"
                      }
                    >
                      <span className="text-[var(--text-muted)] mr-1.5">[{entry.time}]</span>
                      <span>{entry.text}</span>
                    </div>
                  );
                })
              )}
            </div>

            {selectedSession ? (
              <div className="shrink-0 flex flex-wrap items-center gap-1.5 text-[11.5px] text-[var(--text-secondary)]">
                <span className="rounded-md border border-[var(--border-subtle)] px-2 py-0.5">{sessionStatusText(selectedSession)}</span>
                {checkpointText(selectedSession) ? <span className="rounded-md border border-[var(--border-subtle)] px-2 py-0.5">{checkpointText(selectedSession)}</span> : null}
                {selectedSession.restartCount > 0 ? <span className="rounded-md border border-[var(--warning)] px-2 py-0.5 text-[var(--warning)]">已自动恢复 {selectedSession.restartCount} 次</span> : null}
                {selectedSession.fallbackReason ? <span className="rounded-md border border-[var(--border-subtle)] px-2 py-0.5">{selectedSession.fallbackReason}</span> : null}
                {selectedSession.error ? <span className="w-full text-[var(--warning)]">{selectedSession.error}</span> : null}
              </div>
            ) : null}
          </>
        ) : (
          <div className="flex-1 min-h-0 overflow-auto space-y-2">
            {sessions.length === 0 ? (
              <div className="text-[12.5px] text-[var(--text-muted)] py-6 text-center">还没有启动过任务。</div>
            ) : (
              sessions.map((session) => {
                const active = session.id === selectedSession?.id;
                return (
                  <div
                    key={session.id}
                    onClick={() => onSelectSession(session.id)}
                    className={`rounded-xl border px-3 py-2 flex flex-wrap items-center gap-3 cursor-pointer ${
                      active ? "border-[var(--accent)] bg-[var(--bg-active)]" : "border-[var(--border-subtle)] bg-[var(--bg-canvas)]"
                    }`}
                  >
                    <div className="min-w-[120px]">
                      <div className="text-[12.5px] font-semibold">{taskLabel(session.task)}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">{levelLabel(session.level, caps)} · {sessionStatusText(session)}</div>
                    </div>
                    <div className="flex-1" />
                    <span className={`text-[11.5px] font-medium ${session.state === "error" ? "text-[var(--danger)]" : session.state === "paused" || session.state === "manual" ? "text-[var(--warning)]" : "text-[var(--text-secondary)]"}`}>
                      {sessionStateLabel(session.state)}
                    </span>
                    {isActiveSession(session) ? (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={(event) => {
                            event.stopPropagation();
                            onTakeover(session.id);
                          }}
                          className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[11px] cursor-pointer hover:border-[var(--accent)]"
                        >
                          接管
                        </button>
                        {session.state === "paused" || session.state === "manual" ? (
                          <button
                            type="button"
                            onClick={(event) => {
                              event.stopPropagation();
                              onResume(session.id);
                            }}
                            className="h-7 px-2.5 rounded-lg border border-[var(--accent)] text-[11px] text-[var(--accent)] cursor-pointer"
                          >
                            继续
                          </button>
                        ) : null}
                        <button
                          type="button"
                          onClick={(event) => {
                            event.stopPropagation();
                            onStop(session.id);
                          }}
                          className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[11px] cursor-pointer hover:border-[var(--danger)]"
                        >
                          停止
                        </button>
                      </div>
                    ) : null}
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>
    </section>
  );
}
