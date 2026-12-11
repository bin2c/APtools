import { VolumeX } from "lucide-react";
import { useAppStore } from "@/stores/useAppStore";

const REGION_NAMES: Record<string, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯城邦",
  xll: "夏露露村",
};

export function StarAlertBanner() {
  const starMonitor = useAppStore((s) => s.starMonitor);
  const acknowledgeStarAlert = useAppStore((s) => s.acknowledgeStarAlert);

  if (!starMonitor.alertActive) return null;

  const regionLabel = starMonitor.lastRegion
    ? REGION_NAMES[starMonitor.lastRegion] ?? starMonitor.lastRegion
    : "未知区域";
  const confPct = starMonitor.lastConfidence
    ? `${(starMonitor.lastConfidence * 100).toFixed(1)}%`
    : "--";

  return (
    <div
      role="alert"
      className="shrink-0 px-5 py-2.5 border-b flex items-center justify-between gap-4"
      style={{
        backgroundColor: "var(--star-soft)",
        borderColor: "var(--star-border)",
      }}
    >
      <div className="flex items-center gap-3 min-w-0">
        <img
          src="/icons/starcolor-marker.png"
          alt="特殊奇波标志"
          className="w-6 h-6 object-contain shrink-0"
        />
        <span className="text-[14px] font-semibold" style={{ color: "var(--star)" }}>
          特殊奇波监控 · 发现目标特征
        </span>
        <span className="text-[13px] text-[var(--text-primary)] truncate tabular">
          区域：{regionLabel} · 置信度：{confPct} · 今日累计：{starMonitor.todayCount}
        </span>
      </div>
      <button
        type="button"
        onClick={() => void acknowledgeStarAlert()}
        className="h-8 px-3.5 rounded-lg text-[13px] font-semibold flex items-center gap-1.5 shrink-0 cursor-pointer"
        style={{
          backgroundColor: "var(--star)",
          color: "#FFFFFF",
        }}
      >
        <VolumeX className="w-4 h-4" />
        <span>确认并静音</span>
      </button>
    </div>
  );
}
