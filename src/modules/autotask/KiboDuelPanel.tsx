import { useEffect, useState } from "react";
import { Compass, MapPin, Play, Square, Swords } from "lucide-react";
import { autoTaskBridge, DEFAULT_AUTO_TASK_STATUS, type AutoTaskStatus } from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import { SwitchRow, TaskLogPanel, TaskStatusBar } from "./autoTaskShared";

interface Props {
  status: AutoTaskStatus;
  onStatus: (status: AutoTaskStatus) => void;
  onStop: () => void;
  emergencyHotkey: string;
}

const STORAGE_KEY = "aptools.kibo_duel.prefs.v2";

type DuelRegion = "fls" | "xysg" | "xll" | "current";

interface KiboDuelPrefs {
  region: DuelRegion;
  moveMode: "fly" | "ground";
  arrivalMode: "duel" | "interact" | "stop";
  continuous: boolean;
  autoPickNpc: boolean;
}

const REGION_OPTIONS: ReadonlyArray<{ id: DuelRegion; title: string }> = [
  { id: "fls", title: "弗利斯城邦" },
  { id: "xysg", title: "新芽山谷" },
  { id: "xll", title: "夏露露村" },
  { id: "current", title: "当前地图" },
];

function loadPrefs(): KiboDuelPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    const region: DuelRegion =
      raw.region === "xysg" || raw.region === "xll" || raw.region === "current"
        ? raw.region
        : "fls";
    return {
      region,
      moveMode: raw.moveMode === "ground" ? "ground" : "fly",
      arrivalMode:
        raw.arrivalMode === "interact" || raw.arrivalMode === "stop"
          ? raw.arrivalMode
          : "duel",
      continuous: raw.continuous !== false,
      autoPickNpc: raw.autoPickNpc !== false,
    };
  } catch {
    return { region: "fls", moveMode: "fly", arrivalMode: "duel", continuous: true, autoPickNpc: true };
  }
}

export function KiboDuelPanel({ status, onStatus, onStop, emergencyHotkey }: Props) {
  const notify = useAppStore((s) => s.notify);
  const [prefs, setPrefs] = useState<KiboDuelPrefs>(() => loadPrefs());
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
    } catch {
      // ignore quota errors
    }
  }, [prefs]);

  const ownTask = status.activeTaskId?.startsWith("kibo_duel") ?? false;
  const displayStatus = ownTask ? status : DEFAULT_AUTO_TASK_STATUS;
  const isRunning = ownTask && status.running;

  const handleStart = async () => {
    setStarting(true);
    try {
      const taskId = `kibo_duel:region=${prefs.region}:move=${prefs.moveMode}:arrival=${prefs.arrivalMode}:continuous=${prefs.continuous ? 1 : 0}:autopick=${prefs.autoPickNpc ? 1 : 0}`;
      const next = await autoTaskBridge.startTask(taskId);
      onStatus(next);
    } catch (err) {
      notify(`启动自动奇波对决失败：${String(err)}`);
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-4 overflow-hidden">
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[20px] font-bold tracking-[-0.015em] flex items-center gap-2">
          <Swords className="w-5 h-5 text-[var(--accent)]" />
          <span>自动奇波对决</span>
        </h1>
        <TaskStatusBar status={displayStatus} onStop={onStop} emergencyHotkey={emergencyHotkey} />
      </header>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-auto">
        <section className="lg:col-span-7">
          <div className="az-card p-5 space-y-5">
            {/* 目标地图 */}
            <div className="space-y-2">
              <div className="text-[12.5px] font-semibold text-[var(--text-secondary)] flex items-center gap-1.5">
                <MapPin className="w-3.5 h-3.5 text-[var(--accent)]" />
                <span>目标地图</span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                {REGION_OPTIONS.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    disabled={isRunning}
                    onClick={() => setPrefs((p) => ({ ...p, region: opt.id }))}
                    className={`h-10 rounded-xl border text-[14px] font-medium cursor-pointer disabled:opacity-50 ${
                      prefs.region === opt.id
                        ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-semibold"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)] hover:border-[var(--border-strong)]"
                    }`}
                  >
                    {opt.title}
                  </button>
                ))}
              </div>
            </div>

            {/* 赶路方式 */}
            <div className="space-y-2">
              <div className="text-[12.5px] font-semibold text-[var(--text-secondary)] flex items-center gap-1.5">
                <Compass className="w-3.5 h-3.5 text-[var(--accent)]" />
                <span>赶路方式</span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                {(
                  [
                    { id: "fly", title: "飞行直达" },
                    { id: "ground", title: "纯地面跑路" },
                  ] as const
                ).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    disabled={isRunning}
                    onClick={() => setPrefs((p) => ({ ...p, moveMode: m.id }))}
                    className={`h-10 rounded-xl border text-[14px] font-medium cursor-pointer disabled:opacity-50 ${
                      prefs.moveMode === m.id
                        ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-semibold"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)] hover:border-[var(--border-strong)]"
                    }`}
                  >
                    {m.title}
                  </button>
                ))}
              </div>
            </div>

            {/* 到点动作 */}
            <div className="space-y-2">
              <div className="text-[12.5px] font-semibold text-[var(--text-secondary)]">到达后动作</div>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: "duel", title: "自动对决" },
                    { id: "interact", title: "仅按 F 对话" },
                    { id: "stop", title: "到点停稳" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    disabled={isRunning}
                    onClick={() => setPrefs((p) => ({ ...p, arrivalMode: opt.id }))}
                    className={`h-10 rounded-xl border text-[14px] font-medium cursor-pointer disabled:opacity-50 ${
                      prefs.arrivalMode === opt.id
                        ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-semibold"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)] hover:border-[var(--border-strong)]"
                    }`}
                  >
                    {opt.title}
                  </button>
                ))}
              </div>
            </div>

            {/* 开关项 */}
            <div className="pt-2 border-t border-[var(--border-subtle)] space-y-3">
              <SwitchRow
                label="自动选未打勾 NPC"
                checked={prefs.autoPickNpc}
                onChange={(v) => !isRunning && setPrefs((p) => ({ ...p, autoPickNpc: v }))}
              />
              <SwitchRow
                label="连续清图"
                checked={prefs.continuous}
                onChange={(v) => !isRunning && setPrefs((p) => ({ ...p, continuous: v }))}
              />
            </div>

            {/* 启动 / 停止 */}
            <div className="pt-1">
              {isRunning ? (
                <button
                  type="button"
                  onClick={onStop}
                  className="w-full h-10 rounded-lg text-[13.5px] font-semibold flex items-center justify-center gap-2 cursor-pointer"
                  style={{ backgroundColor: "var(--danger)", color: "#fff" }}
                >
                  <Square className="w-4 h-4" />
                  停止自动奇波对决 ({emergencyHotkey})
                </button>
              ) : (
                <button
                  type="button"
                  disabled={status.running || starting}
                  onClick={() => void handleStart()}
                  className="w-full h-10 rounded-lg text-[13.5px] font-semibold flex items-center justify-center gap-2 cursor-pointer disabled:opacity-40"
                  style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                >
                  <Play className="w-4 h-4" />
                  {starting ? "正在启动..." : "开始自动奇波对决"}
                </button>
              )}
            </div>
          </div>
        </section>

        <div className="lg:col-span-5 min-h-64 flex flex-col">
          <TaskLogPanel status={displayStatus} />
        </div>
      </div>
    </div>
  );
}
