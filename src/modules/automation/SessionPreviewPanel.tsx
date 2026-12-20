import { useEffect, useRef } from "react";
import { AlertTriangle, Bell, Hand } from "lucide-react";
import type { AutomationCapabilities, AutomationSessionInfo } from "@/types/automation";
import { levelLabel, sessionStateLabel, taskLabel, isActiveSession } from "./routeEditorMath";
import { checkpointText, sessionStatusText } from "./automationUi";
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
}

export function SessionPreviewPanel(props: SessionPreviewPanelProps) {
  const { selectedSession, caps, telemetry, liveLogs, onClearLogs, shinyAlert, alertSessionState, sessions, onTakeover, onResume, onStop, onSelectSession } = props;
  const logBoxRef = useRef<HTMLDivElement | null>(null);
  const lastLogId = liveLogs[liveLogs.length - 1]?.id ?? -1;
  useEffect(() => {
    const el = logBoxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lastLogId]);
  return (
    <section className="flex-1 min-w-0 min-h-0 flex flex-col gap-4 overflow-auto">
              <div className="flex-1 min-h-[260px] rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col gap-3">
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-[15px] font-semibold">运行日志</h2>
                  <div className="flex items-center gap-2 text-[12px] text-[var(--text-secondary)]">
                    <span>{selectedSession ? `${taskLabel(selectedSession.task)} · ${sessionStateLabel(selectedSession.state)}` : "暂无任务"}</span>
                    <button
                      type="button"
                      onClick={onClearLogs}
                      className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[12px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      清空
                    </button>
                    {selectedSession ? (
                      <button
                        type="button"
                        onClick={() => onTakeover(selectedSession.id)}
                        className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] text-[12px] font-medium flex items-center gap-1.5 cursor-pointer hover:border-[var(--accent)]"
                      >
                        <Hand className="w-3.5 h-3.5" /> 一键接管
                      </button>
                    ) : null}
                  </div>
                </div>

                {shinyAlert ? (
                  <div
                    role="alert"
                    className="rounded-xl border-2 px-4 py-3 flex flex-wrap items-center gap-3"
                    style={{ borderColor: "var(--danger)", backgroundColor: "var(--bg-active)" }}
                  >
                    <Bell className="w-6 h-6 text-[var(--danger)] shrink-0" />
                    <div className="flex-1 min-w-[200px]">
                      <div className="text-[15px] font-bold text-[var(--danger)]">发现星彩！</div>
                      <div className="text-[12.5px] text-[var(--text-secondary)]">{shinyAlert.message} · {sessionStateLabel(alertSessionState)}</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => onTakeover(shinyAlert.sessionId)}
                      className="h-9 px-4 rounded-xl text-[13px] font-bold cursor-pointer"
                      style={{ backgroundColor: "var(--danger)", color: "#fff" }}
                    >
                      一键接管
                    </button>
                    <button
                      type="button"
                      onClick={() => onResume(shinyAlert.sessionId)}
                      className="h-9 px-4 rounded-xl border border-[var(--accent)] text-[13px] font-semibold cursor-pointer text-[var(--accent)]"
                    >
                      继续自动
                    </button>
                  </div>
                ) : null}

                <div className="grid grid-cols-2 md:grid-cols-4 gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-[12px]">
                  <div className="truncate"><span className="text-[var(--text-muted)]">坐标：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.coord}</span></div>
                  <div className="truncate"><span className="text-[var(--text-muted)]">传送点：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.teleport}</span></div>
                  <div className="truncate"><span className="text-[var(--text-muted)]">方式：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.moveMode}</span></div>
                  <div className="truncate"><span className="text-[var(--text-muted)]">进度：</span><span className="font-medium text-[var(--text-primary)]">{telemetry.progress}</span></div>
                </div>

                <div ref={logBoxRef} className="flex-1 min-h-[180px] overflow-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 space-y-1 font-mono text-[12px] leading-relaxed">
                  {liveLogs.length === 0 ? (
                    <div className="text-[var(--text-muted)]">点击开始后，这里会实时显示坐标、传送点、飞行状态和每一步运行日志。</div>
                  ) : (
                    liveLogs.map((entry) => (
                      <div
                        key={entry.id}
                        className={
                          entry.level === "error"
                            ? "text-[var(--danger)]"
                            : entry.level === "warn"
                              ? "text-[var(--warning)]"
                              : "text-[var(--text-secondary)]"
                        }
                      >
                        <span className="text-[var(--text-muted)] mr-1.5">[{entry.time}]</span>
                        <span>{entry.text}</span>
                      </div>
                    ))
                  )}
                </div>

                {selectedSession ? (
                  <div className="flex flex-wrap items-center gap-2 text-[12px] text-[var(--text-secondary)]">
                    <span className="rounded-md border border-[var(--border-subtle)] px-2 py-1">方式：{levelLabel(selectedSession.level, caps)}</span>
                    <span className="rounded-md border border-[var(--border-subtle)] px-2 py-1">{sessionStatusText(selectedSession)}</span>
                    {checkpointText(selectedSession) ? <span className="rounded-md border border-[var(--border-subtle)] px-2 py-1">{checkpointText(selectedSession)}</span> : null}
                    {selectedSession.restartCount > 0 ? <span className="rounded-md border border-[var(--warning)] px-2 py-1 text-[var(--warning)]">已自动恢复 {selectedSession.restartCount} 次</span> : null}
                    {selectedSession.fallbackReason ? <span className="rounded-md border border-[var(--border-subtle)] px-2 py-1">{selectedSession.fallbackReason}</span> : null}
                    {selectedSession.error ? <span className="w-full text-[var(--warning)]">{selectedSession.error}</span> : null}
                  </div>
                ) : null}
              </div>

              <div className="flex-1 min-h-[150px] rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col gap-2 overflow-hidden">
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-[15px] font-semibold">任务列表</h2>
                  <span className="text-[12px] text-[var(--text-muted)]">{sessions.length} 个任务</span>
                </div>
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
                          className={`rounded-xl border px-3 py-2.5 flex flex-wrap items-center gap-3 cursor-pointer ${
                            active ? "border-[var(--accent)] bg-[var(--bg-active)]" : "border-[var(--border-subtle)] bg-[var(--bg-canvas)]"
                          }`}
                        >
                          <div className="min-w-[120px]">
                            <div className="text-[13px] font-semibold">{taskLabel(session.task)}</div>
                            <div className="text-[11.5px] text-[var(--text-muted)]">{levelLabel(session.level, caps)} · {sessionStatusText(session)}</div>
                          </div>
                          <div className="flex-1" />
                          <span className={`text-[12px] font-medium ${session.state === "error" ? "text-[var(--danger)]" : session.state === "paused" || session.state === "manual" ? "text-[var(--warning)]" : "text-[var(--text-secondary)]"}`}>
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
                                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[11.5px] cursor-pointer hover:border-[var(--accent)]"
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
                                  className="h-7 px-2.5 rounded-lg border border-[var(--accent)] text-[11.5px] text-[var(--accent)] cursor-pointer"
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
                                className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[11.5px] cursor-pointer hover:border-[var(--danger)]"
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
              </div>

              <div className="shrink-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4">
                <div className="flex items-center gap-2 mb-2">
                  <AlertTriangle className="w-4 h-4 text-[var(--warning)]" />
                  <h2 className="text-[13.5px] font-semibold">运行方式检测</h2>
                </div>
                <div className="grid grid-cols-2 xl:grid-cols-4 gap-2">
                  {(caps?.levels ?? []).map((item) => (
                    <div key={item.level} className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12.5px] font-semibold">{item.label}</span>
                        <span className={`text-[11px] ${item.available ? "text-[var(--success)]" : "text-[var(--text-muted)]"}`}>{item.available ? "可用" : "不可用"}</span>
                      </div>
                      <div className="text-[11px] text-[var(--text-muted)] mt-1 leading-snug">{item.reason}</div>
                    </div>
                  ))}
                </div>
                <p className="text-[11.5px] text-[var(--text-muted)] mt-2">
                  当前设备：{caps?.env.osLabel ?? "-"}，管理员权限：{caps?.env.isAdmin ? "是" : "否"}，虚拟显示器：{caps?.env.virtualDisplay ? "已检测到" : "未检测到"}。
                </p>
              </div>
    </section>
  );
}
