import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { Activity, ChevronDown } from "lucide-react";

type Row = { label: string; ok: boolean; detail: string };
let passive: Promise<Row[]> | undefined;

export function GameHealth({ glass = false }: { glass?: boolean } = {}) {
  const [rows, setRows] = useState<Row[]>([]);
  const [copyStatus, setCopyStatus] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const seq = useRef(0);
  async function check(active: boolean) {
    const id = ++seq.current;
    setBusy(active ? "请切回游戏野外，松开按键并保持前台" : "正在检查窗口和画面…");
    setCopyStatus("");
    setError("");
    setRows([]);
    try {
      const run = () => invoke<Row[]>("game_health_check", { active });
      const result = await (active ? run() : (passive ??= run().finally(() => { passive = undefined; })));
      if (seq.current === id) {
        setRows(result);
        setOpen(active || result.some(r => !r.ok));
      }
    } catch (e) {
      if (seq.current === id) setError(String(e));
    } finally {
      if (seq.current === id) setBusy("");
    }
  }
  useEffect(() => { void check(false); return () => { ++seq.current; }; }, []);
  async function copyResult() {
    const version = await invoke<string>("get_app_version").catch(() => "");
    const lines = rows.map(r => (r.ok ? "通过 " : "待检查 ") + r.label + " · " + r.detail);
    try {
      await navigator.clipboard.writeText(["APtools " + version + " 运行环境体检", ...lines].join("\n"));
      setCopyStatus("已复制");
    } catch {
      setOpen(true);
      setCopyStatus("复制失败，可截图");
    }
  }
  const issues = rows.filter(r => !r.ok).length;
  const summary = busy || error || (issues ? issues + " 项需检查" : rows.length + " 项通过");
  return <section className={`${glass ? "ruby-glass-bar" : "az-card"} shrink-0 px-4 py-3 text-[13px]`}>
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" className="flex items-center gap-2 font-semibold cursor-pointer" disabled={!rows.length}
        aria-expanded={open} onClick={() => setOpen(!open)}>
        <Activity size={17} className="text-[var(--accent)]" />运行环境体检
        {!!rows.length && <ChevronDown size={14} className={open ? "rotate-180 transition-transform" : "transition-transform"} />}
      </button>
      <span role="status" className="flex-1 min-w-40 break-words" style={{color: busy ? "var(--text-muted)" : error || issues ? "var(--warning)" : "var(--success)"}}>{summary}</span>
      {!!rows.length && <button type="button" onClick={() => void copyResult()} className="text-[var(--accent)] cursor-pointer hover:underline">{copyStatus || "复制体检结果"}</button>}
      <button type="button" disabled={!!busy} className="disabled:opacity-40 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer" onClick={() => void check(false)}>重新检查</button>
      <button type="button" disabled={!!busy} title="点击后请切回游戏，测试会按 M 打开地图，确认后再按 M 关闭"
        className={`${glass ? "ruby-glass-pill rounded-full px-3.5 py-1.5" : "rounded-lg border border-[var(--border-subtle)] px-3 py-1.5"} text-[var(--accent)] font-medium cursor-pointer disabled:opacity-40`}
        onClick={() => void check(true)}>测试 M 键开关地图</button>
    </div>
    {open && rows.length > 0 && <div className={`mt-3 grid gap-2 md:grid-cols-2 border-t ${glass ? "border-white/40 dark:border-white/10" : "border-[var(--border-subtle)]"} pt-3`}>
      {rows.map(r => <div key={r.label} className="flex gap-2"><strong className="shrink-0">{r.ok ? "✓" : "!"} {r.label}</strong><span className="text-[var(--text-secondary)]">{r.detail}</span></div>)}
    </div>}
  </section>;
}
