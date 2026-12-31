import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import {
  CheckCircle2,
  ChevronDown,
  ExternalLink,
  Gauge,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Trash2,
  Zap,
} from "lucide-react";
import { isTauriRuntime } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";

interface PerfStatus {
  gameExePath: string | null;
  powerPlan: string;
  powerPlanLabel: string;
  gameModeEnabled: boolean;
  gameDvrDisabled: boolean;
  gpuHighPerf: boolean;
  fullscreenOptDisabled: boolean;
  hagsEnabled: boolean | null;
  dxCacheMb: number;
  launcherRunning: string[];
  osLabel: string;
  nvidiaGpuName?: string | null;
  nvidiaDriverVersion?: string | null;
  nvidiaSmoothMotionSupported?: boolean;
  nvidiaSmoothMotionEnabled?: boolean;
  nvidiaSmoothMotionReason?: string | null;
}

interface PerfActionResult {
  ok: boolean;
  message: string;
  status: PerfStatus;
}

interface ManualItem {
  id: string;
  title: string;
  tag: string;
  steps: string;
  actionLabel?: string;
  actionKey?: string;
}

const MANUAL_ITEMS: ManualItem[] = [
  {
    id: "ingame",
    title: "游戏内画质与超采样",
    tag: "游戏内",
    steps: "原生分辨率 + TAA · 关闭动态分辨率与垂直同步 · 材质设高",
  },
  {
    id: "reflex",
    title: "NVIDIA Reflex / 低延迟",
    tag: "降延迟",
    steps: "游戏内开启 Reflex；无选项时在 NVIDIA 控制面板设低延迟模式 → 超高",
  },
  {
    id: "gsync",
    title: "G-SYNC 防撕裂",
    tag: "VRR",
    steps: "显示器开自适应同步 → NVIDIA 控制面板开启 G-SYNC",
  },
  {
    id: "hags",
    title: "硬件加速 GPU 计划 (HAGS)",
    tag: "需重启",
    steps: "插帧/帧生成建议开启；规律微卡可关闭并重启对比",
    actionLabel: "图形设置",
    actionKey: "open_graphics_settings",
  },
  {
    id: "launcher_overlay",
    title: "后台启动器与悬浮窗",
    tag: "手动退出",
    steps: "进游戏后退出 WeGame 与显卡录像/Discord 叠加层",
    actionLabel: "任务管理器",
    actionKey: "open_task_manager",
  },
];

export function PerfOptimizerView() {
  const notify = useAppStore((s) => s.notify);
  const [status, setStatus] = useState<PerfStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; tone: "ok" | "err" } | null>(null);
  const [manualOpen, setManualOpen] = useState(false);

  const refresh = useCallback(async () => {
    if (!isTauriRuntime()) return;
    setLoading(true);
    try {
      const next = await invoke<PerfStatus>("perf_get_status", { gameExePath: null });
      setStatus(next);
    } catch (err) {
      setFeedback({ text: `检测失败：${err instanceof Error ? err.message : String(err)}`, tone: "err" });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const runAction = async (action: string) => {
    if (!isTauriRuntime()) {
      notify("请在桌面客户端中使用系统优化功能");
      return;
    }
    setBusyKey(action);
    setFeedback(null);
    try {
      const res = await invoke<PerfActionResult>("perf_apply_action", {
        action,
        gameExePath: status?.gameExePath ?? null,
      });
      setStatus(res.status);
      setFeedback({ text: res.message, tone: "ok" });
      notify(res.message);
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setFeedback({ text, tone: "err" });
      notify(`操作失败：${text}`);
    } finally {
      setBusyKey(null);
    }
  };

  const hasGame = Boolean(status?.gameExePath);
  const isHighPower = status?.powerPlan === "high" || status?.powerPlan === "ultimate";
  const smSupported = status?.nvidiaSmoothMotionSupported === true;
  const smEnabled = status?.nvidiaSmoothMotionEnabled === true;
  const smGpuBadge = status?.nvidiaGpuName
    ? `${status.nvidiaGpuName.replace(/^NVIDIA\s+GeForce\s+/i, "")}${status.nvidiaDriverVersion ? ` · ${status.nvidiaDriverVersion}` : ""}`
    : "";
  const smStatusText = !status
    ? "检测中"
    : status.nvidiaSmoothMotionSupported === undefined
      ? "需更新桌面客户端后启用"
      : !smSupported
        ? (status.nvidiaSmoothMotionReason || "需 RTX 40/50 系显卡")
        : smEnabled
          ? `已开启${smGpuBadge ? ` · ${smGpuBadge}` : ""}${status.hagsEnabled === false ? "（建议开启 HAGS）" : ""}`
          : `未开启${smGpuBadge ? ` · ${smGpuBadge}` : ""}`;

  const optimItems = [
    {
      key: "smooth_motion_on",
      undoKey: "smooth_motion_off",
      title: "英伟达 AI 插帧 (Smooth Motion)",
      done: smEnabled,
      statusText: smStatusText,
      btnText: "开启",
      undoText: "关闭",
      disabled: !smSupported,
    },
    {
      key: "power_high",
      undoKey: "power_balanced",
      title: "高性能电源计划",
      done: isHighPower,
      statusText: status ? status.powerPlanLabel : "检测中",
      btnText: "开启",
      undoText: "恢复",
      disabled: false,
    },
    {
      key: "game_mode_on",
      undoKey: "game_mode_off",
      title: "系统游戏模式",
      done: Boolean(status?.gameModeEnabled),
      statusText: status?.gameModeEnabled ? "已开启" : "未开启",
      btnText: "开启",
      undoText: "关闭",
      disabled: false,
    },
    {
      key: "game_dvr_off",
      undoKey: "game_dvr_on",
      title: "关闭后台录屏 (Game DVR)",
      done: Boolean(status?.gameDvrDisabled),
      statusText: status?.gameDvrDisabled ? "已关闭" : "开启中",
      btnText: "关闭",
      undoText: "恢复",
      disabled: false,
    },
    {
      key: "gpu_high_perf",
      undoKey: "gpu_default",
      title: "游戏强制独立显卡",
      done: Boolean(status?.gpuHighPerf),
      statusText: !hasGame ? "未识别游戏" : status?.gpuHighPerf ? "独显优先" : "系统默认",
      btnText: "绑定",
      undoText: "恢复",
      disabled: !hasGame,
    },
    {
      key: "disable_fso",
      undoKey: "enable_fso",
      title: "禁用游戏全屏优化",
      done: Boolean(status?.fullscreenOptDisabled),
      statusText: !hasGame ? "未识别游戏" : status?.fullscreenOptDisabled ? "已禁用" : "系统默认",
      btnText: "禁用",
      undoText: "恢复",
      disabled: !hasGame,
    },
    {
      key: "clear_shader_cache",
      undoKey: null,
      title: "清理着色器缓存",
      done: false,
      statusText: status ? `${status.dxCacheMb} MB` : "检测中",
      btnText: "清理",
      undoText: "",
      disabled: false,
      isCleanup: true,
    },
  ];

  const coreItems = optimItems.filter((i) => !i.isCleanup && (i.key !== "smooth_motion_on" || smSupported));
  const doneCount = coreItems.filter((i) => i.done).length;
  const totalCount = coreItems.length;

  return (
    <div className="h-full w-full overflow-auto px-6 py-5">
      <div className="w-full space-y-4">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Gauge className="w-5 h-5 text-[var(--accent)]" />
            <h1 className="text-[20px] font-bold text-[var(--text-primary)]">卡顿优化</h1>
            <span className="h-6.5 px-2.5 rounded-md bg-[var(--bg-active)] text-[var(--accent)] text-[12.5px] font-semibold inline-flex items-center tabular">
              {doneCount} / {totalCount} 就绪
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={loading || busyKey !== null}
              onClick={() => void refresh()}
              className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50 hover:border-[var(--accent)]"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              重新检测
            </button>
            <button
              type="button"
              disabled={busyKey !== null || !isTauriRuntime()}
              onClick={() => void runAction("apply_all_safe")}
              className="h-9 px-4 rounded-lg text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <Sparkles className="w-4 h-4" />
              {busyKey === "apply_all_safe" ? "优化中..." : "一键全部优化"}
            </button>
          </div>
        </header>

        {/* Compact Status Strip */}
        <section className="az-card grid grid-cols-2 md:grid-cols-4 divide-x divide-[var(--border-subtle)] overflow-hidden">
          <div className="px-4 py-3">
            <div className="text-[11.5px] text-[var(--text-muted)]">系统</div>
            <div className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate mt-0.5">
              {status?.osLabel ?? "检测中"}
            </div>
          </div>
          <div className="px-4 py-3">
            <div className="text-[11.5px] text-[var(--text-muted)]">GPU 计划 (HAGS)</div>
            <div className="text-[13.5px] font-semibold text-[var(--text-primary)] mt-0.5">
              {status?.hagsEnabled === true ? "已开启" : status?.hagsEnabled === false ? "未开启" : "—"}
            </div>
          </div>
          <div className="px-4 py-3">
            <div className="text-[11.5px] text-[var(--text-muted)]">游戏程序</div>
            <div className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate mt-0.5" title={status?.gameExePath ?? ""}>
              {status?.gameExePath ? "已识别" : "未检测到"}
            </div>
          </div>
          <div className="px-4 py-3">
            <div className="text-[11.5px] text-[var(--text-muted)]">着色器缓存</div>
            <div className="text-[13.5px] font-semibold text-[var(--text-primary)] tabular mt-0.5">
              {status ? `${status.dxCacheMb} MB` : "—"}
            </div>
          </div>
        </section>

        {status && status.launcherRunning.length > 0 ? (
          <div className="rounded-xl border border-[var(--warning)] bg-[var(--warning-soft)] px-4 py-2.5 text-[13px] text-[var(--text-primary)] flex items-center justify-between gap-3">
            <span>后台启动器：<strong>{status.launcherRunning.join("、")}</strong></span>
            <button
              type="button"
              onClick={() => void runAction("open_task_manager")}
              className="shrink-0 h-7 px-2.5 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[12px] font-medium hover:border-[var(--accent)] cursor-pointer"
            >
              任务管理器
            </button>
          </div>
        ) : null}

        {feedback ? (
          <div
            role="status"
            className={`rounded-xl border px-4 py-2.5 text-[13px] ${
              feedback.tone === "ok"
                ? "border-[var(--accent)] text-[var(--text-primary)] bg-[var(--bg-active)]"
                : "border-[var(--danger)] text-[var(--danger)] bg-[var(--danger-soft)]"
            }`}
          >
            {feedback.text}
          </div>
        ) : null}

        {/* Crisp 2-Column Action Matrix */}
        <section className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {optimItems.map((item) => {
            const working = busyKey === item.key || (item.undoKey !== null && busyKey === item.undoKey);
            return (
              <div
                key={item.key}
                className="az-card px-4 py-3.5 flex items-center justify-between gap-3"
              >
                <div className="min-w-0">
                  <div className="text-[14.5px] font-semibold text-[var(--text-primary)] truncate">
                    {item.title}
                  </div>
                  <div
                    className={`text-[12px] mt-0.5 tabular ${
                      item.done ? "text-[var(--success)] font-medium" : "text-[var(--text-muted)]"
                    }`}
                  >
                    {item.statusText}
                  </div>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {item.done && item.undoKey ? (
                    <button
                      type="button"
                      disabled={working}
                      onClick={() => void runAction(item.undoKey!)}
                      className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:border-[var(--accent)] flex items-center gap-1 cursor-pointer disabled:opacity-40"
                    >
                      <RotateCcw className="w-3 h-3" /> {item.undoText}
                    </button>
                  ) : null}
                  {item.done && !item.isCleanup ? (
                    <span className="h-8 px-2.5 rounded-lg bg-[var(--success-soft)] text-[var(--success)] text-[12px] font-semibold flex items-center gap-1">
                      <CheckCircle2 className="w-3.5 h-3.5" /> 已优化
                    </span>
                  ) : (
                    <button
                      type="button"
                      disabled={working || item.disabled || !isTauriRuntime()}
                      onClick={() => void runAction(item.key)}
                      className="h-8 px-3 rounded-lg text-[12.5px] font-semibold flex items-center gap-1 cursor-pointer disabled:opacity-40"
                      style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                    >
                      {item.isCleanup ? <Trash2 className="w-3.5 h-3.5" /> : <Zap className="w-3.5 h-3.5" />}
                      {working ? "处理中" : item.btnText}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </section>

        {/* Collapsible Manual Reference Drawer */}
        <section className="az-card overflow-hidden">
          <button
            type="button"
            onClick={() => setManualOpen((v) => !v)}
            className="w-full px-4 py-3 flex items-center justify-between text-left hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            <span className="text-[14px] font-semibold text-[var(--text-primary)]">
              手动调优清单 ({MANUAL_ITEMS.length})
            </span>
            <ChevronDown
              className={`w-4 h-4 text-[var(--text-muted)] transition-transform ${
                manualOpen ? "rotate-180" : ""
              }`}
            />
          </button>
          {manualOpen && (
            <div className="border-t border-[var(--border-subtle)] divide-y divide-[var(--border-subtle)]">
              {MANUAL_ITEMS.map((tip) => (
                <div key={tip.id} className="px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-[13.5px] font-semibold text-[var(--text-primary)]">
                        {tip.title}
                      </span>
                      <span className="text-[11px] px-1.5 py-0.5 rounded bg-[var(--bg-elevated)] text-[var(--text-muted)]">
                        {tip.tag}
                      </span>
                    </div>
                    <div className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">
                      {tip.steps}
                    </div>
                  </div>
                  {tip.actionKey && tip.actionLabel ? (
                    <button
                      type="button"
                      onClick={() => void runAction(tip.actionKey!)}
                      className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] font-medium text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1 shrink-0 cursor-pointer"
                    >
                      <ExternalLink className="w-3 h-3" /> {tip.actionLabel}
                    </button>
                  ) : null}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
