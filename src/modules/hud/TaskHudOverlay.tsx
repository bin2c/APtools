import { subscribePauseKey } from "@/utils/pauseKey";
import { subscribeSnapshot } from "@/utils/subscribeSnapshot";
import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { AlertTriangle, Check, Loader2, PauseCircle, Sparkles } from "lucide-react";

interface TaskHudPayload {
  visible: boolean;
  taskKey: string;
  title: string;
  detail: string;
}

type HudVisualTone = "star" | "paused" | "warning" | "running";

export function classifyHudTone(hud: TaskHudPayload): HudVisualTone {
  if (hud.taskKey === "star_alert") return "star";
  const text = `${hud.title || ""} ${hud.detail || ""}`;
  if (/暂停|失焦|已停止/.test(text)) return "paused";
  if (/异常|失败|超时|重试|恢复|脱困|复核|熔断/.test(text)) return "warning";
  return "running";
}

const TONE_STYLES: Record<
  HudVisualTone,
  {
    bg: string;
    border: string;
    shadow: string;
    bar: string;
    dot: string;
    badgeBg: string;
    badgeText: string;
    label: string;
  }
> = {
  star: {
    bg: "linear-gradient(135deg, rgba(44, 24, 12, 0.94), rgba(26, 20, 40, 0.92))",
    border: "rgba(251, 191, 36, 0.85)",
    shadow: "0 8px 28px rgba(245, 158, 11, 0.42), inset 0 2px 0 rgba(251, 191, 36, 0.9)",
    bar: "#F59E0B",
    dot: "bg-amber-400",
    badgeBg: "rgba(245, 158, 11, 0.22)",
    badgeText: "#FDE68A",
    label: "发现星彩",
  },
  running: {
    bg: "linear-gradient(135deg, rgba(14, 24, 42, 0.90), rgba(20, 36, 62, 0.86))",
    border: "rgba(56, 189, 248, 0.72)",
    shadow: "0 8px 24px rgba(14, 165, 233, 0.28), inset 0 2px 0 rgba(56, 189, 248, 0.92)",
    bar: "#38BDF8",
    dot: "bg-sky-400",
    badgeBg: "rgba(56, 189, 248, 0.16)",
    badgeText: "#BAE6FD",
    label: "运行中",
  },
  paused: {
    bg: "linear-gradient(135deg, rgba(46, 16, 22, 0.92), rgba(34, 15, 24, 0.90))",
    border: "rgba(239, 68, 68, 0.82)",
    shadow: "0 8px 24px rgba(239, 68, 68, 0.34), inset 0 2px 0 rgba(239, 68, 68, 0.95)",
    bar: "#EF4444",
    dot: "bg-red-500",
    badgeBg: "rgba(239, 68, 68, 0.22)",
    badgeText: "#FECACA",
    label: "已暂停",
  },
  warning: {
    bg: "linear-gradient(135deg, rgba(44, 30, 10, 0.92), rgba(34, 24, 12, 0.90))",
    border: "rgba(245, 158, 11, 0.82)",
    shadow: "0 8px 24px rgba(245, 158, 11, 0.32), inset 0 2px 0 rgba(245, 158, 11, 0.95)",
    bar: "#F59E0B",
    dot: "bg-amber-400",
    badgeBg: "rgba(245, 158, 11, 0.20)",
    badgeText: "#FDE68A",
    label: "恢复中",
  },
};

export function TaskHudOverlay() {
  const [pauseKey, setPauseKey] = useState("");
  useEffect(() => subscribePauseKey(setPauseKey), []);
  const [hud, setHud] = useState<TaskHudPayload>({
    visible: true,
    taskKey: "",
    title: "任务正在执行中",
    detail: "",
  });

  useEffect(() => {
    // Ensure root HTML container stays completely transparent inside the HUD window
    document.documentElement.style.background = "transparent";
    document.body.style.background = "transparent";
    const rootEl = document.getElementById("root");
    if (rootEl) rootEl.style.background = "transparent";

    const eventName = window.location.hash === "#/task-hud/star" ? "star-hud-update" : "task-hud-update";
    return subscribeSnapshot<TaskHudPayload>(
      receive => listen<TaskHudPayload>(eventName, ev => receive(ev.payload)),
      async () => {
        const snap = await invoke<TaskHudPayload>("get_task_hud_state");
        return snap?.title ? snap : undefined;
      },
      setHud,
    );
  }, []);

  const tone = classifyHudTone(hud);
  const style = TONE_STYLES[tone];
  const isStarAlert = tone === "star";

  const handleConfirmStarAlert = () => {
    void invoke("acknowledge_star_alert").catch(() => {});
  };

  return (
    <div
      className={`w-full h-full flex items-start justify-center pt-1.5 bg-transparent select-none ${
        isStarAlert ? "pointer-events-auto" : "pointer-events-none"
      }`}
    >
      <div
        className="max-w-[504px] px-4 py-1.5 rounded-full border-2 flex items-center gap-2.5 transition-colors duration-200"
        style={{
          background: style.bg,
          borderColor: style.border,
          boxShadow: style.shadow,
          backdropFilter: "blur(18px) saturate(160%)",
          color: "#F3F6FB",
        }}
      >
        <span className="relative flex h-2.5 w-2.5 shrink-0">
          {tone !== "paused" && (
            <span className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${style.dot}`} />
          )}
          <span className={`relative inline-flex rounded-full h-2.5 w-2.5 ${style.dot}`} />
        </span>
        {tone === "star" ? (
          <Sparkles className="w-3.5 h-3.5 text-amber-300 shrink-0" />
        ) : tone === "paused" ? (
          <PauseCircle className="w-3.5 h-3.5 text-red-400 shrink-0" />
        ) : tone === "warning" ? (
          <AlertTriangle className="w-3.5 h-3.5 text-amber-300 shrink-0" />
        ) : (
          <Loader2 className="w-3.5 h-3.5 text-sky-300 animate-spin shrink-0" />
        )}
        <span
          className="px-1.5 py-0.5 rounded text-[10.5px] font-bold shrink-0"
          style={{ backgroundColor: style.badgeBg, color: style.badgeText }}
        >
          {style.label}
        </span>
        <span className="text-[13px] font-bold tracking-tight truncate min-w-0 text-white">
          {hud.title || "任务正在执行中"}
        </span>
        {hud.detail && (
          <span className="text-[12px] text-slate-200 truncate max-w-[175px]">
            {hud.detail}
          </span>
        )}
        {isStarAlert ? (
          <button
            type="button"
            onClick={handleConfirmStarAlert}
            className="px-3 py-0.5 rounded-full text-[12px] font-bold shrink-0 flex items-center gap-1 cursor-pointer transition-transform active:scale-95"
            style={{
              backgroundColor: "#F59E0B",
              color: "#111827",
              boxShadow: "0 2px 8px rgba(245, 158, 11, 0.45)",
            }}
          >
            <Check className="w-3.5 h-3.5 stroke-[2.5]" />
            确定
          </button>
        ) : (
          <span
            className="px-2 py-0.5 rounded-full text-[11px] font-semibold shrink-0"
            style={{
              backgroundColor: "rgba(255, 255, 255, 0.12)",
              color: "#FDE68A",
            }}
          >
            全局暂停 <kbd className="ml-1 font-bold">{pauseKey || "…"}</kbd>
          </span>
        )}
      </div>
    </div>
  );
}
