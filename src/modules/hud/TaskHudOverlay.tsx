import { subscribePauseKey } from "@/utils/pauseKey";
import { subscribeSnapshot } from "@/utils/subscribeSnapshot";
import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Check, Loader2, Sparkles } from "lucide-react";

interface TaskHudPayload {
  visible: boolean;
  taskKey: string;
  title: string;
  detail: string;
}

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

  const isStarAlert = hud.taskKey === "star_alert";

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
        className="max-w-[504px] px-4 py-1.5 rounded-full border flex items-center gap-2.5"
        style={{
          background: isStarAlert
            ? "linear-gradient(135deg, rgba(44, 24, 12, 0.92), rgba(26, 20, 40, 0.90))"
            : "linear-gradient(135deg, rgba(16, 23, 36, 0.86), rgba(26, 36, 54, 0.82))",
          borderColor: isStarAlert
            ? "rgba(251, 191, 36, 0.72)"
            : "rgba(110, 168, 254, 0.45)",
          boxShadow: isStarAlert
            ? "0 8px 28px rgba(245, 158, 11, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.22)"
            : "0 8px 24px rgba(2, 6, 23, 0.42), inset 0 1px 0 rgba(255, 255, 255, 0.16)",
          backdropFilter: "blur(18px) saturate(160%)",
          color: "#F3F6FB",
        }}
      >
        <span className="relative flex h-2.5 w-2.5 shrink-0">
          <span
            className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${
              isStarAlert ? "bg-amber-400" : "bg-sky-400"
            }`}
          />
          <span
            className={`relative inline-flex rounded-full h-2.5 w-2.5 ${
              isStarAlert ? "bg-amber-400" : "bg-sky-400"
            }`}
          />
        </span>
        {isStarAlert ? (
          <Sparkles className="w-3.5 h-3.5 text-amber-300 shrink-0" />
        ) : (
          <Loader2 className="w-3.5 h-3.5 text-sky-300 animate-spin shrink-0" />
        )}
        <span className="text-[13px] font-bold tracking-tight truncate min-w-0 text-white">
          {hud.title || "任务正在执行中"}
        </span>
        {hud.detail && (
          <span className="text-[12px] text-slate-200 truncate max-w-[195px]">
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
