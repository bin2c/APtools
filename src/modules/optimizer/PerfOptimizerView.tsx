import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import {
  CheckCircle2,
  ExternalLink,
  Gauge,
  Info,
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
}

interface PerfActionResult {
  ok: boolean;
  message: string;
  status: PerfStatus;
}

interface ManualTip {
  id: string;
  title: string;
  tag: string;
  why: string;
  steps: string;
  actionLabel?: string;
  actionKey?: string;
}

const MANUAL_TIPS: ManualTip[] = [
  {
    id: "ingame",
    title: "游戏内画质与超采样设置",
    tag: "无法自动修改",
    why: "游戏配置文件采用内部格式/云端同步，外部工具无法安全改写，避免损坏存档或触发风控。",
    steps:
      "① 部分设备开启内置 DLSS/FSR 反而引起间歇性掉帧，建议先关闭改用原生分辨率 + TAA；② 关闭动态分辨率与游戏内垂直同步；③ 材质建议设「高」避免显存频繁调度抖动。",
  },
  {
    id: "smooth_motion",
    title: "NVIDIA AI 插帧 · Smooth Motion",
    tag: "RTX 40 / 50 系",
    why: "适合基础帧率稳定、转动镜头时仍觉得画面不够流畅的情况。驱动在两帧之间补出一帧。",
    steps: "更新 NVIDIA App 和 Game Ready 驱动，在「图形 → 程序设置」选游戏主程序，在「驱动程序设置」开启平滑运动并应用。仅在该游戏配置中提供此选项时可用。先关闭游戏内帧生成，在同一路线对比转向拖影和操作延迟。",
  },
  {
    id: "reflex",
    title: "降低战斗操作延迟 · NVIDIA Reflex",
    tag: "游戏支持时",
    why: "当显卡满载、闪避或转向跟手性变差时，可以尝试缩短渲染队列。",
    steps: "如果游戏内有 NVIDIA Reflex，先设为「开启」。若没有该选项，可在 NVIDIA 控制面板的程序设置中为 DX11 游戏单独试用「低延迟模式 → 超高」。在同一场景比较操作响应。",
  },
  {
    id: "gsync",
    title: "缓解横向转镜撕裂 · G-SYNC",
    tag: "可变刷新率显示器",
    why: "可变刷新率让显示器随游戏出帧节奏刷新。适合帧率波动时横向画面出现断层的情况。",
    steps: "在显示器菜单开启自适应同步，再到 NVIDIA 控制面板设置 G-SYNC，按游戏窗口模式选择适用范围。优先消除撕裂时，可在游戏程序配置开启垂直同步，搭配 Reflex 或超低延迟模式。",
  },
  {
    id: "memory_leak",
    title: "长时间游玩「越玩越卡」（内存/显存堆积）",
    tag: "游戏机制限制",
    why: "属于游戏客户端本身的资源释放问题，系统或外部软件无法在不影响稳定性的前提下强行回收。",
    steps:
      "连续游玩（尤其逛完家园或频繁切图）后若出现 UI 卡顿和帧率阶梯下降，直接大退重启游戏即可瞬间恢复。",
  },
  {
    id: "launcher_overlay",
    title: "关闭游戏启动器与悬浮窗（Overlay）",
    tag: "建议手动处理",
    why: "直接强杀启动器可能影响平台登录状态或计时，因此只做检测提醒、不代为强关。",
    steps:
      "游戏进入主界面后，可手动退出 WeGame 等启动器窗口，并关闭 Discord / 显卡录像等悬浮窗叠加层，可显著减少偶发顿挫。",
    actionLabel: "打开任务管理器",
    actionKey: "open_task_manager",
  },
  {
    id: "hags",
    title: "硬件加速 GPU 计划（HAGS）",
    tag: "需重启生效",
    why: "修改该项必须重启电脑，且不同显卡/驱动版本效果相反，不适合一键静默切换。",
    steps:
      "使用 DLSS 帧生成或插帧时建议开启；若出现规律性 1 秒微卡，可尝试关闭并重启电脑对比。",
    actionLabel: "打开图形设置",
    actionKey: "open_graphics_settings",
  },
  {
    id: "network_shader",
    title: "新场景首帧微卡 / 双屏混刷 / 网络假性卡顿",
    tag: "无法本地消除",
    why: "首次进入新地图或释放新技能时的瞬卡属引擎着色器编译；技能延迟/怪瞬移属网络波动。",
    steps:
      "确认游戏安装在固态硬盘（SSD）；网络丢包可开启专线加速器；双屏用户避免副屏同时播放高码率视频。",
  },
];

export function PerfOptimizerView() {
  const notify = useAppStore((s) => s.notify);
  const [status, setStatus] = useState<PerfStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; tone: "ok" | "err" } | null>(null);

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

  const optimItems = [
    {
      key: "power_high",
      undoKey: "power_balanced",
      title: "高性能电源计划",
      desc: "防止 CPU 在跑图/战斗切换时频繁降频，减少帧时间波动与瞬时掉帧。",
      done: isHighPower,
      statusText: status ? `当前：${status.powerPlanLabel}` : "检测中",
      btnText: "一键优化",
      undoText: "恢复平衡",
      disabled: false,
    },
    {
      key: "game_mode_on",
      undoKey: "game_mode_off",
      title: "开启系统游戏模式",
      desc: "让系统优先把 CPU 资源分配给《蓝色星原：旅谣》，减少后台更新和杂项抢占。",
      done: Boolean(status?.gameModeEnabled),
      statusText: status?.gameModeEnabled ? "已开启" : "未开启",
      btnText: "一键开启",
      undoText: "恢复关闭",
      disabled: false,
    },
    {
      key: "game_dvr_off",
      undoKey: "game_dvr_on",
      title: "关闭后台录屏与游戏栏捕获",
      desc: "关闭系统自带后台持续录制，消除常见的高负载微卡顿与显存额外开销。",
      done: Boolean(status?.gameDvrDisabled),
      statusText: status?.gameDvrDisabled ? "已关闭（推荐）" : "当前开启",
      btnText: "一键关闭",
      undoText: "恢复开启",
      disabled: false,
    },
    {
      key: "gpu_high_perf",
      undoKey: "gpu_default",
      title: "强制游戏使用独立显卡",
      desc: "避免双显卡机型误用核显渲染导致低帧率（修改后重启游戏生效）。",
      done: Boolean(status?.gpuHighPerf),
      statusText: !hasGame ? "未检测到游戏" : status?.gpuHighPerf ? "已设为独显优先" : "默认自动",
      btnText: "一键绑定",
      undoText: "恢复默认",
      disabled: !hasGame,
    },
    {
      key: "disable_fso",
      undoKey: "enable_fso",
      title: "禁用游戏全屏优化",
      desc: "减少无边框窗口模式下系统合成层介入引发的偶发掉帧与切屏顿挫（重启游戏生效）。",
      done: Boolean(status?.fullscreenOptDisabled),
      statusText: !hasGame ? "未检测到游戏" : status?.fullscreenOptDisabled ? "已禁用（推荐）" : "默认开启",
      btnText: "一键禁用",
      undoText: "恢复默认",
      disabled: !hasGame,
    },
    {
      key: "clear_shader_cache",
      undoKey: null,
      title: "清理着色器临时缓存",
      desc: "删除过期或损坏的显卡着色器缓存（占用中文件会自动跳过）；下次进游戏首次加载会短暂重建。",
      done: false,
      statusText: status ? `当前约 ${status.dxCacheMb} MB` : "检测中",
      btnText: "一键清理",
      undoText: "",
      disabled: false,
      isCleanup: true,
    },
  ];

  const doneCount = optimItems.filter((i) => !i.isCleanup && i.done).length;

  return (
    <div className="h-full w-full overflow-auto bg-[var(--bg-canvas)] px-6 py-5">
      <div className="max-w-5xl mx-auto space-y-5">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="w-9 h-9 rounded-xl flex items-center justify-center bg-[var(--bg-active)] text-[var(--accent)]">
              <Gauge className="w-5 h-5" />
            </span>
            <div>
              <h1 className="text-[20px] font-bold text-[var(--text-primary)]">卡顿优化</h1>
              <p className="text-[12px] text-[var(--text-muted)]">
                结合《蓝色星原：旅谣》运行特性与系统调优，所有一键项均安全可逆，不改游戏文件。
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={loading || busyKey !== null}
              onClick={() => void refresh()}
              className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50 hover:border-[var(--accent)]"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              重新检测
            </button>
            <button
              type="button"
              disabled={busyKey !== null || !isTauriRuntime()}
              onClick={() => void runAction("apply_all_safe")}
              className="h-9 px-4 rounded-xl text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              style={{ backgroundColor: "var(--accent)", color: "#fff" }}
            >
              <Sparkles className="w-4 h-4" />
              {busyKey === "apply_all_safe" ? "正在优化..." : "一键全部优化"}
            </button>
          </div>
        </header>

        <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 grid grid-cols-1 md:grid-cols-4 gap-3">
          <div className="space-y-0.5">
            <div className="text-[11px] text-[var(--text-muted)]">系统环境</div>
            <div className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
              {status?.osLabel ?? "正在检测…"}
            </div>
          </div>
          <div className="space-y-0.5">
            <div className="text-[11px] text-[var(--text-muted)]">一键优化进度</div>
            <div className="text-[13.5px] font-semibold text-[var(--accent)]">{doneCount} / 5 项已就绪</div>
          </div>
          <div className="space-y-0.5">
            <div className="text-[11px] text-[var(--text-muted)]">硬件加速 GPU 计划</div>
            <div className="text-[13.5px] font-semibold text-[var(--text-primary)]">
              {status?.hagsEnabled === true ? "已开启" : status?.hagsEnabled === false ? "未开启" : "未读取"}
            </div>
          </div>
          <div className="space-y-0.5">
            <div className="text-[11px] text-[var(--text-muted)]">游戏程序识别</div>
            <div className="text-[12.5px] font-medium text-[var(--text-primary)] truncate" title={status?.gameExePath ?? ""}>
              {status?.gameExePath ? "已识别" : "未检测到（可先启动一次游戏）"}
            </div>
          </div>
        </section>

        {status && status.launcherRunning.length > 0 ? (
          <div className="rounded-xl border border-[var(--warning)] bg-[var(--bg-elevated)] px-4 py-2.5 text-[12.5px] text-[var(--text-primary)] flex items-center justify-between gap-3">
            <span>
              检测到后台正在运行：<strong>{status.launcherRunning.join("、")}</strong>。进入游戏主界面后手动退出可减少跑图顿挫。
            </span>
            <button
              type="button"
              onClick={() => void runAction("open_task_manager")}
              className="shrink-0 h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[11.5px] font-medium hover:border-[var(--accent)] cursor-pointer"
            >
              打开任务管理器
            </button>
          </div>
        ) : null}

        {feedback ? (
          <div
            role="status"
            className={`rounded-xl border px-4 py-2.5 text-[12.5px] ${
              feedback.tone === "ok"
                ? "border-[var(--accent)] text-[var(--text-primary)] bg-[var(--bg-active)]"
                : "border-[var(--danger)] text-[var(--danger)] bg-[var(--bg-elevated)]"
            }`}
          >
            {feedback.text}
          </div>
        ) : null}

        <section className="space-y-3">
          <div className="flex items-center gap-2 text-[14px] font-semibold text-[var(--text-primary)]">
            <Zap className="w-4 h-4 text-[var(--accent)]" />
            可一键优化项（即时生效或重启游戏生效）
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {optimItems.map((item) => {
              const working = busyKey === item.key || (item.undoKey !== null && busyKey === item.undoKey);
              return (
                <div
                  key={item.key}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col justify-between gap-3"
                >
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[14px] font-semibold text-[var(--text-primary)]">{item.title}</span>
                      <span
                        className={`text-[11px] font-medium px-2 py-0.5 rounded-full ${
                          item.done
                            ? "bg-[var(--bg-active)] text-[var(--accent)]"
                            : "bg-[var(--bg-canvas)] text-[var(--text-muted)]"
                        }`}
                      >
                        {item.done ? "已优化" : item.statusText}
                      </span>
                    </div>
                    <p className="text-[12px] text-[var(--text-secondary)] leading-relaxed">{item.desc}</p>
                  </div>
                  <div className="flex items-center justify-between gap-2 pt-1">
                    <span className="text-[11px] text-[var(--text-muted)]">{item.statusText}</span>
                    <div className="flex items-center gap-1.5">
                      {item.done && item.undoKey ? (
                        <button
                          type="button"
                          disabled={working}
                          onClick={() => void runAction(item.undoKey!)}
                          className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[12px] text-[var(--text-secondary)] hover:border-[var(--accent)] flex items-center gap-1 cursor-pointer disabled:opacity-40"
                        >
                          <RotateCcw className="w-3 h-3" /> {item.undoText}
                        </button>
                      ) : null}
                      {item.done && !item.isCleanup ? (
                        <span className="h-8 px-3 rounded-lg bg-[var(--bg-active)] text-[var(--accent)] text-[12px] font-semibold flex items-center gap-1">
                          <CheckCircle2 className="w-3.5 h-3.5" /> 已生效
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={working || item.disabled || !isTauriRuntime()}
                          onClick={() => void runAction(item.key)}
                          className="h-8 px-3 rounded-lg text-[12px] font-semibold flex items-center gap-1 cursor-pointer disabled:opacity-40"
                          style={{ backgroundColor: "var(--accent)", color: "#fff" }}
                        >
                          {item.isCleanup ? <Trash2 className="w-3.5 h-3.5" /> : <Zap className="w-3.5 h-3.5" />}
                          {working ? "处理中..." : item.btnText}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        <section className="space-y-3 pb-4">
          <div className="flex items-center gap-2 text-[14px] font-semibold text-[var(--text-primary)]">
            <Info className="w-4 h-4 text-[var(--warning)]" />
            需手动调整 / 无法自动修改项说明
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {MANUAL_TIPS.map((tip) => (
              <div
                key={tip.id}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13.5px] font-semibold text-[var(--text-primary)]">{tip.title}</span>
                  <span className="shrink-0 text-[10.5px] font-medium px-2 py-0.5 rounded-full bg-[var(--bg-canvas)] text-[var(--warning)]">
                    {tip.tag}
                  </span>
                </div>
                <p className="text-[11.5px] text-[var(--text-muted)] leading-relaxed">
                  <strong>为什么无法一键修改：</strong>
                  {tip.why}
                </p>
                <p className="text-[12px] text-[var(--text-secondary)] leading-relaxed">{tip.steps}</p>
                {tip.actionKey && tip.actionLabel ? (
                  <button
                    type="button"
                    onClick={() => void runAction(tip.actionKey!)}
                    className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[11.5px] font-medium text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1 cursor-pointer"
                  >
                    <ExternalLink className="w-3 h-3" /> {tip.actionLabel}
                  </button>
                ) : null}
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
