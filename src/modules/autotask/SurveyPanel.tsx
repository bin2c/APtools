import { useCallback, useEffect, useRef, useState } from "react";
import { Play, Radar, Square, Terminal, Trash2 } from "lucide-react";
import { sendSingleIfConnected } from "@/modules/autotask/childQueueStart";
import { automationBridge } from "@/services/automationBridge";
import type { AutomationSessionInfo } from "@/types/automation";

interface SurveyLogEntry {
  id: number;
  time: string;
  level: "info" | "warn" | "error";
  text: string;
}

let persistedSurveyLogs: SurveyLogEntry[] = [];
let surveyLogSeq = 1;

function nowTimeStr(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

const REGIONS = [
  { id: "xysg", name: "新芽山谷" },
  { id: "fls", name: "弗利斯城邦" },
] as const;

export function SurveyPanel() {
  const [sessions, setSessions] = useState<AutomationSessionInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [logs, setLogs] = useState<SurveyLogEntry[]>(() => persistedSurveyLogs);
  const logBoxRef = useRef<HTMLDivElement | null>(null);
  const surveyIdsRef = useRef<Set<string>>(new Set());
  const lastMsgRef = useRef<string>("");

  const pushLog = useCallback((text: string, level: "info" | "warn" | "error" = "info") => {
    const clean = text.trim();
    if (!clean) return;
    const last = persistedSurveyLogs[persistedSurveyLogs.length - 1];
    if (last && last.text === clean && last.level === level) return;
    persistedSurveyLogs = [
      ...persistedSurveyLogs.slice(-999),
      { id: surveyLogSeq++, time: nowTimeStr(), level, text: clean },
    ];
    setLogs(persistedSurveyLogs);
  }, []);

  const clearLogs = () => {
    persistedSurveyLogs = [];
    lastMsgRef.current = "";
    setLogs([]);
  };

  useEffect(() => {
    const el = logBoxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [logs.length]);

  useEffect(() => {
    let live = true;
    const refresh = async () => {
      try {
        const rows = await automationBridge.listSessions();
        if (!live) return;
        const sorted = rows.sort((a, b) => b.createdAtMs - a.createdAtMs);
        for (const r of sorted) {
          if (r.task === "survey") surveyIdsRef.current.add(r.id);
        }
        setSessions(sorted);
        const cur = sorted.find((s) => s.task === "survey");
        const msg = typeof cur?.lastStatus?.surveyMessage === "string" ? cur.lastStatus.surveyMessage : "";
        if (msg && msg !== lastMsgRef.current) {
          lastMsgRef.current = msg;
          pushLog(msg, "info");
        }
      } catch (e) {
        if (live) setError(String(e));
      }
    };
    void refresh();
    const timer = setInterval(refresh, 900);

    let unlisten: (() => void) | undefined;
    void automationBridge
      .subscribe((payload) => {
        if (!live) return;
        if (payload.type === "session" && payload.session?.task === "survey") {
          const sess = payload.session;
          surveyIdsRef.current.add(sess.id);
          setSessions((old) => [sess, ...old.filter((r) => r.id !== sess.id)]);
          if (sess.error) pushLog(`异常：${sess.error}`, "error");
          return;
        }
        if (payload.type === "message" && payload.message) {
          const msgObj = payload.message as Record<string, unknown>;
          const isSurvey =
            (payload.sessionId && surveyIdsRef.current.has(payload.sessionId)) ||
            msgObj.task === "survey" ||
            typeof msgObj.surveyMessage === "string";
          if (!isSurvey) return;
          if (payload.messageType === "log") {
            const text = String(msgObj.message ?? "").trim();
            if (text) {
              const lvl =
                msgObj.level === "error" ? "error" : msgObj.level === "warn" ? "warn" : "info";
              pushLog(text, lvl);
            }
          } else if (payload.messageType === "status" && typeof msgObj.surveyMessage === "string") {
            lastMsgRef.current = msgObj.surveyMessage;
            pushLog(msgObj.surveyMessage, "info");
          }
        }
      })
      .then((fn) => {
        unlisten = fn;
      })
      .catch(() => {});

    return () => {
      live = false;
      clearInterval(timer);
      if (unlisten) unlisten();
    };
  }, [pushLog]);

  const current = sessions.find((s) => s.task === "survey");
  const active = sessions.find((s) =>
    ["starting", "running", "paused", "manual", "stopping", "recovering"].includes(s.state),
  );
  const running = active?.task === "survey";
  const status = current?.lastStatus as Record<string, unknown> | undefined;
  const circles = (status?.surveyCenters ?? {}) as Record<string, number[][]>;
  const totalPoints =
    (circles.xysg?.length ?? 0) + (circles.fls?.length ?? 0);

  async function toggle() {
    setBusy(true);
    setError("");
    try {
      if (!running) {
        pushLog("启动一键探测全图奇波", "info");
        if (
          await sendSingleIfConnected({
            section: "survey",
            request: { task: "survey", classSlots: "disabled" },
          })
        ) {
          pushLog("已在后台子会话启动全图探测", "info");
          return;
        }
      } else {
        pushLog("正在停止探测…", "warn");
      }
      const row =
        running && active
          ? await automationBridge.stop(active.id)
          : await automationBridge.start({
              task: "survey",
              level: "auto",
              inputBackend: "foreground",
              classSlots: "disabled",
            });
      surveyIdsRef.current.add(row.id);
      setSessions((old) => [row, ...old.filter((r) => r.id !== row.id)]);
    } catch (e) {
      const msg = String(e);
      setError(msg);
      pushLog(`启动失败：${msg}`, "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-4 overflow-hidden text-[var(--text-primary)]">
      {/* Header (matches MapBossPanel / SilverFarmPanel / EggPanel) */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <Radar className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-[-0.015em]">
            一键探测全图奇波
          </h1>
          <span className="h-6.5 px-2.5 rounded-md bg-[var(--bg-active)] text-[var(--accent)] text-[12.5px] font-semibold inline-flex items-center tabular">
            已探测 {totalPoints} 处
          </span>
          <span className="h-6.5 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] text-[12.5px] font-medium inline-flex items-center gap-1.5">
            <span
              className={`w-2 h-2 rounded-full ${
                running ? "bg-emerald-500 animate-pulse" : "bg-slate-400"
              }`}
            />
            <span aria-live="polite">
              {String(status?.surveyMessage ?? (running ? "正在探测…" : "等待启动"))}
            </span>
          </span>
        </div>

        <button
          type="button"
          onClick={toggle}
          disabled={busy || (!!active && !running)}
          className={`h-9 px-4 rounded-xl text-[13.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40 transition ${
            running ? "bg-rose-600 text-white hover:bg-rose-500" : ""
          }`}
          style={
            running
              ? undefined
              : { backgroundColor: "var(--accent)", color: "var(--accent-fg)" }
          }
        >
          {running ? <Square className="w-3.5 h-3.5 fill-current" /> : <Play className="w-3.5 h-3.5" />}
          <span>{running ? "停止探测" : active ? "其他任务运行中" : "开始探测"}</span>
        </button>
      </div>

      {/* Main Layout: 8 cols Maps + 4 cols Live Log */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        <div className="lg:col-span-8 min-h-0 grid grid-cols-1 md:grid-cols-2 gap-4 overflow-hidden">
          {REGIONS.map((reg) => {
            const pts = circles[reg.id] ?? [];
            const regionText = String(status?.[reg.id] ?? "等待探测");
            return (
              <section
                key={reg.id}
                className="min-h-0 az-card p-4 flex flex-col gap-3 overflow-hidden"
              >
                <div className="shrink-0 flex items-center justify-between gap-2 pb-2.5 border-b border-[var(--border-subtle)]">
                  <h3 className="text-[15.5px] font-bold text-[var(--text-primary)]">
                    {reg.name}
                  </h3>
                  <span className="h-6 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] font-semibold text-[var(--text-secondary)] inline-flex items-center tabular">
                    {pts.length} 点
                  </span>
                </div>

                <div className="flex-1 min-h-[240px] rounded-xl border border-[var(--border-subtle)] bg-slate-900 overflow-hidden flex items-center justify-center">
                  <svg
                    viewBox="0 0 8192 8192"
                    className="w-full h-full"
                    aria-label={`${reg.name}已探测范围`}
                  >
                    <image
                      href={`/map-assets/overview/${reg.id}.webp`}
                      width="8192"
                      height="8192"
                      opacity="0.78"
                    />
                    {pts.map(([x, y, radius], j) => (
                      <g key={j}>
                        <circle
                          cx={x}
                          cy={y}
                          r={radius}
                          fill="#34d399"
                          fillOpacity="0.24"
                          stroke="#6ee7b7"
                          strokeWidth="38"
                        />
                        <circle
                          cx={x}
                          cy={y}
                          r="94"
                          fill="#ffffff"
                          stroke="#047857"
                          strokeWidth="42"
                        />
                      </g>
                    ))}
                  </svg>
                </div>

                <div className="shrink-0 text-[13px] font-medium text-[var(--text-secondary)] truncate">
                  {regionText}
                </div>
              </section>
            );
          })}
        </div>

        {/* Right: Real-Time Survey Log */}
        <section className="lg:col-span-4 min-h-0 az-card p-4 flex flex-col gap-3 overflow-hidden">
          <div className="shrink-0 flex items-center justify-between gap-2 pb-2.5 border-b border-[var(--border-subtle)]">
            <div className="flex items-center gap-2">
              <Terminal className="w-4 h-4 text-[var(--accent)]" />
              <h3 className="text-[15.5px] font-bold text-[var(--text-primary)]">运行日志</h3>
              <span className="text-[12.5px] text-[var(--text-secondary)] tabular">
                ({logs.length})
              </span>
            </div>
            <button
              type="button"
              onClick={clearLogs}
              disabled={logs.length === 0}
              className="h-7 px-2.5 inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-40"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>清空</span>
            </button>
          </div>

          <div
            ref={logBoxRef}
            className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 font-mono text-[12.5px] leading-5 space-y-1"
          >
            {logs.length === 0 ? (
              <div className="h-full flex items-center justify-center text-[var(--text-muted)] font-sans text-[13px]">
                等待启动
              </div>
            ) : (
              logs.map((entry) => (
                <div
                  key={entry.id}
                  className={
                    entry.level === "error"
                      ? "text-rose-500"
                      : entry.level === "warn"
                      ? "text-amber-600 dark:text-amber-400"
                      : "text-[var(--text-primary)]"
                  }
                >
                  <span className="text-[var(--text-muted)] mr-1.5">[{entry.time}]</span>
                  <span>{entry.text}</span>
                </div>
              ))
            )}
          </div>

          {(error || current?.error) && (
            <p role="alert" className="shrink-0 text-[12.5px] text-rose-500">
              {error || current?.error}
            </p>
          )}
        </section>
      </div>
    </div>
  );
}
