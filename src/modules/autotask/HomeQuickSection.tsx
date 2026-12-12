import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { useAppStore } from "@/stores/useAppStore";
import { ShoppingBasket, Coins, Egg, PackageOpen, Play, Wheat, Home } from "lucide-react";

type ActionId = "collect" | "egg" | "mill" | "sell" | "shop";

const ACTIONS: Array<{ id: ActionId; label: string; hint: string; icon: typeof Egg }> = [
  { id: "collect", label: "收菜", hint: "Esc 进入中枢，分别收取两个篮子", icon: PackageOpen },
  { id: "sell", label: "出售涨价", hint: "仅 ↑35% · 全品质腿扒千层 / 暖洋洋炖菜", icon: Coins },
  { id: "egg", label: "收蛋孵蛋", hint: "领取已完成的蛋，再补空位", icon: Egg },
  { id: "mill", label: "自动磨坊", hint: "七种产物各生产一次", icon: Wheat },
  { id: "shop", label: "栗栗花买材料", hint: "在栗栗花小铺按清单买种子", icon: ShoppingBasket },
];

const seeds = [["脆心红萝", 30], ["红茄", 80], ["糖心包菜", 60], ["狼椒", 60], ["水灵瓜", 160], ["金沙南瓜", 160], ["派派", 60], ["月麻", 20], ["云棉", 40]] as const;
const STORAGE_KEY = "aptools.home_quick.v1";

function loadEnabled(): Record<ActionId, boolean> {
  const fallback = { collect: true, egg: true, shop: false, mill: false, sell: false } as Record<ActionId, boolean>;
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<Record<ActionId, boolean>>;
    return { ...fallback, ...parsed, shop: false };
  } catch {
    return fallback;
  }
}

export function HomeQuickSection() {
  const [enabled, setEnabled] = useState<Record<ActionId, boolean>>(loadEnabled);
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const pause = useAppStore(s => s.pauseAllTasks);
  const [counts, setCounts] = useState(() => seeds.map(() => 0));
  const cost = seeds.reduce((sum, [, price], i) => sum + price * counts[i], 0);
  const [running, setRunning] = useState<ActionId | null>(null);
  const [logs, setLogs] = useState<string[]>([]);
  const doneRef = useRef<((success: boolean) => void) | null>(null);
  const stopRef = useRef(false);

  useEffect(() => {
    const offLog = listen<{ line: string; error: boolean }>("home-task-log", (event) => {
      setLogs((prev) => [...prev.slice(-300), event.payload.line]);
    });
    const offDone = listen<{ success: boolean; unconfirmed?: boolean }>("home-task-done", (event) => {
      const { success, unconfirmed } = event.payload;
      if (!success && !unconfirmed) stopRef.current = true;
      const result = success ? "完成" : unconfirmed ? "未确认，跳过本项" : "队列已停止";
      setLogs((prev) => [...prev, "— " + result + " —"]);
      doneRef.current?.(success);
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
    new Promise<boolean>((resolve) => {
      doneRef.current = resolve;
    });

  const runOne = async (id: ActionId) => {
    setRunning(id);
    setLogs((prev) => [...prev, `▶ ${ACTIONS.find((a) => a.id === id)?.label}`]);
    const done = waitDone();
    try {
      await invoke("start_home_task", { action: id, dryRun: false, items: id === "shop" ? counts.join(",") : undefined });
    } catch (error) {
      stopRef.current = true;
      setLogs((prev) => [...prev, `启动失败：${String(error)}`]);
      doneRef.current = null;
      setRunning(null);
      return;
    }
    const success = await done;
    setRunning(null);
    return success;
  };

  const runAll = async () => {
    if (enabled.shop && (!cost || !window.confirm("确认用游戏内货币购买所选种子？最多消耗 " + cost + "，缺货跳过。"))) return;
    stopRef.current = false;
    const missed: string[] = [];
    for (const action of ACTIONS) {
      if (stopRef.current) break;
      if (!enabled[action.id]) continue;
      const success = await runOne(action.id);
      if (!success && !stopRef.current) missed.push(action.label);
    }
    if (missed.length) {
      setLogs((prev) => [...prev, "未确认项目 · " + missed.join("、")]);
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
              已选 {picked.length} / {ACTIONS.length} 项 · 全局暂停 {pauseKey}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {running && (
            <span className="h-9 px-3 rounded-xl border border-[var(--accent)] text-[12.5px] font-semibold text-[var(--accent)] inline-flex items-center">
              正在执行：{runningLabel}
            </span>
          )}
          {running && <button type="button" className="text-sm text-[var(--danger)] cursor-pointer"
            onClick={() => { stopRef.current = true; void pause(); }}>暂停 ({pauseKey})</button>}
          <button
            type="button"
            disabled={Boolean(running) || picked.length === 0 || (enabled.shop && !cost)}
            onClick={() => void runAll()}
            className="h-9 px-4 rounded-xl bg-[var(--accent)] text-[var(--accent-fg)] text-[13.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <Play size={15} />
            {running ? "运行中…" : "执行已开启"}
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 xl:grid-cols-5 gap-2">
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

      <div className="az-card p-4 space-y-2 text-xs text-[var(--text-secondary)]">
        <p>从大世界或家园中枢启动。收蛋后自动补空位，确认孵化可能消耗星结卡。涨价料理按游戏默认数量整组出售。自动扫描孵化桩和磨坊，所有磨坊共用一份生产清单。</p>
        {enabled.shop && <>
          <div className="flex items-center justify-between">
            <strong className="text-[var(--text-primary)]">栗栗花小铺 · 每包 10 粒</strong>
            <span>预计消耗 {cost} · 0 包跳过</span>
          </div>
          <p>请自行打开栗栗花小铺并清空已选商品。任务会等待约 2 分钟，识别到货架后按清单购买。</p>
          <div className="grid grid-cols-2 xl:grid-cols-3 gap-2">
            {seeds.map(([name, price], i) => <label key={name} className="flex items-center justify-between rounded-lg bg-[var(--bg-elevated)] p-2">
              <span>{name} · {price} / 包</span>
              <select aria-label={name + "购买包数"} disabled={!!running} value={counts[i]}
                className="bg-[var(--bg-panel)] rounded-md border border-[var(--border-subtle)] p-1.5"
                onChange={e => setCounts(counts.map((n, j) => i === j ? Number(e.target.value) : n))}>
                {Array.from({length: [0,7,8].includes(i) ? 16 : 11}, (_, n) => <option key={n} value={n}>{n} 包</option>)}
              </select>
            </label>)}
          </div>
        </>}
      </div>
      <div className="h-40 overflow-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 font-mono text-[11.5px] leading-5 text-[var(--text-secondary)] whitespace-pre-wrap">
        {logs.length === 0 ? (
          <span className="text-[var(--text-muted)]">单项未确认会跳过并继续。切走游戏窗口将中断家园操作。</span>
        ) : (
          logs.map((line, index) => <div key={index}>{line}</div>)
        )}
      </div>
    </section>
  );
}
