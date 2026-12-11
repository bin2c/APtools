import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Coins, Egg, PackageOpen, Play, Wheat, Home } from "lucide-react";

type ActionId = "collect" | "egg" | "mill" | "sell";

const ACTIONS: Array<{ id: ActionId; label: string; hint: string; icon: typeof Egg }> = [
  { id: "collect", label: "收菜", hint: "家园中枢「一键收取」", icon: PackageOpen },
  { id: "egg", label: "收蛋孵蛋", hint: "占满空闲孵化桩", icon: Egg },
  { id: "mill", label: "自动磨坊", hint: "七种产物各生产一次", icon: Wheat },
  { id: "sell", label: "出售涨价", hint: "35% 的金麦腿扒千层 / 暖洋洋炖菜", icon: Coins },
];

const STORAGE_KEY = "aptools.home_quick.v1";

function loadEnabled(): Record<ActionId, boolean> {
  const fallback = { collect: true, egg: true, mill: true, sell: true } as Record<ActionId, boolean>;
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<Record<ActionId, boolean>>;
    return { ...fallback, ...parsed };
  } catch {
    return fallback;
  }
}

export function HomeQuickSection() {
  const [enabled, setEnabled] = useState<Record<ActionId, boolean>>(loadEnabled);
  const [running, setRunning] = useState<ActionId | null>(null);
  const [logs, setLogs] = useState<string[]>([]);
  const doneRef = useRef<(() => void) | null>(null);
  const stopRef = useRef(false);

  useEffect(() => {
    const offLog = listen<{ line: string; error: boolean }>("home-task-log", (event) => {
      setLogs((prev) => [...prev.slice(-300), event.payload.line]);
    });
    const offDone = listen<{ success: boolean }>("home-task-done", (event) => {
      setLogs((prev) => [...prev, event.payload.success ? "— 完成 —" : "— 失败 —"]);
      doneRef.current?.();
      doneRef.current = null;
    });
    return () => {
      stopRef.current = true;
      void offLog.then((fn) => fn());
      void offDone.then((fn) => fn());
    };
  }, []);

  const toggle = (id: ActionId) => {
    if (running) return;
    setEnabled((prev) => {
      const next = { ...prev, [id]: !prev[id] };
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      return next;
    });
  };

  const waitDone = () =>
    new Promise<void>((resolve) => {
      doneRef.current = resolve;
    });

  const runOne = async (id: ActionId) => {
    setRunning(id);
    setLogs((prev) => [...prev, `▶ ${ACTIONS.find((a) => a.id === id)?.label}`]);
    const done = waitDone();
    try {
      await invoke("start_home_task", { action: id, dryRun: false });
    } catch (error) {
      setLogs((prev) => [...prev, `启动失败：${String(error)}`]);
      doneRef.current = null;
      setRunning(null);
      return;
    }
    await done;
    setRunning(null);
  };

  const runAll = async () => {
    stopRef.current = false;
    for (const action of ACTIONS) {
      if (stopRef.current) return;
      if (!enabled[action.id]) continue;
      await runOne(action.id);
    }
  };

  const picked = ACTIONS.filter((a) => enabled[a.id]);
  const runningLabel = running ? ACTIONS.find((a) => a.id === running)?.label : "";

  return (
    <section className="shrink-0 space-y-2.5">
      <div className="p-4.5 flex items-center justify-between gap-3 az-card">
        <div className="flex items-center gap-3.5 min-w-0">
          <span className="w-11 h-11 rounded-xl bg-[var(--bg-active)] text-[var(--accent)] flex items-center justify-center shrink-0">
            <Home size={20} />
          </span>
          <div className="min-w-0">
            <div className="text-[15px] font-semibold text-[var(--text-primary)]">一键家园</div>
            <div className="text-[11.5px] text-[var(--text-muted)] truncate">
              已选 {picked.length} / {ACTIONS.length} 项 · 顺序：收菜 → 孵蛋 → 磨坊 → 出售
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {running && (
            <span className="h-9 px-3 rounded-xl border border-[var(--accent)] text-[12.5px] font-semibold text-[var(--accent)] inline-flex items-center">
              正在执行：{runningLabel}
            </span>
          )}
          <button
            type="button"
            disabled={Boolean(running) || picked.length === 0}
            onClick={() => void runAll()}
            className="h-9 px-4 rounded-xl bg-[var(--accent)] text-[var(--accent-fg)] text-[13.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <Play size={15} />
            {running ? "运行中…" : "执行已开启"}
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        {ACTIONS.map((action) => {
          const Icon = action.icon;
          const on = enabled[action.id];
          const busy = running === action.id;
          return (
            <button
              key={action.id}
              type="button"
              disabled={Boolean(running)}
              onClick={() => toggle(action.id)}
              className={`rounded-xl border px-3 py-2.5 text-left transition-colors cursor-pointer disabled:cursor-not-allowed ${
                on
                  ? "border-[var(--accent)] bg-[var(--bg-active)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] opacity-70"
              }`}
            >
              <div className="flex items-center gap-1.5">
                <Icon size={13.5} className={on ? "text-[var(--accent)]" : "text-[var(--text-muted)]"} />
                <span className={`text-[12.5px] font-semibold ${on ? "text-[var(--accent)]" : "text-[var(--text-secondary)]"}`}>
                  {action.label}
                </span>
                {busy && <span className="text-[10.5px] text-[var(--accent)]">运行中</span>}
              </div>
              <div className="text-[10.5px] text-[var(--text-muted)] truncate mt-0.5">{action.hint}</div>
            </button>
          );
        })}
      </div>

      <div className="h-40 overflow-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 font-mono text-[11.5px] leading-5 text-[var(--text-secondary)] whitespace-pre-wrap">
        {logs.length === 0 ? (
          <span className="text-[var(--text-muted)]">运行日志会显示在这里。先在游戏里打开对应界面再执行。</span>
        ) : (
          logs.map((line, index) => <div key={index}>{line}</div>)
        )}
      </div>
    </section>
  );
}
