import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Expand, ImageOff, RefreshCw, X } from "lucide-react";

/** 用户自备的属性克制图：放到 public/game-data/ 下，按顺序探测，命中哪张用哪张。 */
export const ATTRIBUTE_CHART_DIR = "public/game-data/";
export const ATTRIBUTE_CHART_CANDIDATES = [
  "/game-data/attribute-chart.png",
  "/game-data/attribute-chart.jpg",
  "/game-data/attribute-chart.jpeg",
  "/game-data/attribute-chart.webp",
  "/game-data/attribute-chart.svg",
] as const;

function probeImage(src: string): Promise<boolean> {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve(img.naturalWidth > 0);
    img.onerror = () => resolve(false);
    img.src = src;
  });
}

async function findAttributeChart(): Promise<string | null> {
  for (const candidate of ATTRIBUTE_CHART_CANDIDATES) {
    if (await probeImage(candidate)) return candidate;
  }
  return null;
}

export function AttributeChartPanel() {
  const [chartSrc, setChartSrc] = useState<string | null>(null);
  const [probing, setProbing] = useState(true);
  const [lightboxOpen, setLightboxOpen] = useState(false);

  const detect = useCallback(async () => {
    setProbing(true);
    const found = await findAttributeChart();
    setChartSrc(found);
    setProbing(false);
  }, []);

  useEffect(() => {
    void detect();
  }, [detect]);

  useEffect(() => {
    if (!lightboxOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setLightboxOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightboxOpen]);

  return (
    <div className="flex-1 min-h-0 flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h2 className="text-[15px] font-bold text-[var(--text-primary)]">属性克制关系图</h2>
          <p className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">
            官方/自制克制图直接放在 public/game-data/ 下即可，界面按文件名自动识别
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void detect()}
            disabled={probing}
            className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[12.5px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-60"
          >
            <RefreshCw size={13} className={probing ? "animate-spin" : ""} />
            重新检测
          </button>
          {chartSrc && (
            <button
              type="button"
              onClick={() => setLightboxOpen(true)}
              className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[12.5px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Expand size={13} />
              放大查看
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 min-h-0 az-card overflow-hidden flex items-center justify-center p-3">
        {chartSrc ? (
          <button
            type="button"
            onClick={() => setLightboxOpen(true)}
            className="max-w-full max-h-full cursor-zoom-in flex items-center justify-center"
            title="点击放大"
          >
            <img
              src={chartSrc}
              alt="属性克制关系图"
              className="max-w-full max-h-full object-contain rounded-lg"
            />
          </button>
        ) : (
          <div
            className="w-full h-full rounded-xl border-2 border-dashed flex flex-col items-center justify-center gap-3 text-center px-6"
            style={{ borderColor: "var(--border-strong)" }}
          >
            <div className="w-12 h-12 rounded-2xl bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-muted)]">
              <ImageOff size={22} />
            </div>
            <div className="text-[14px] font-semibold text-[var(--text-primary)]">
              属性克制图还没有放进来
            </div>
            <div className="text-[12.5px] text-[var(--text-secondary)] leading-relaxed max-w-[520px]">
              把图保存成
              <code className="mx-1 px-1.5 py-0.5 rounded bg-[var(--bg-elevated)] text-[12px]">
                public/game-data/attribute-chart.png
              </code>
              （png / jpg / webp / svg 均可，文件名固定），然后点右上角「重新检测」或刷新界面。
            </div>
            <div className="text-[11.5px] text-[var(--text-muted)]">
              {probing ? "正在检测图片…" : `已尝试：${ATTRIBUTE_CHART_CANDIDATES.map((p) => p.split("/").pop()).join(" / ")}`}
            </div>
          </div>
        )}
      </div>

      {lightboxOpen &&
        chartSrc &&
        createPortal(
          <div
            role="dialog"
            aria-modal="true"
            aria-label="属性克制关系图"
            onClick={() => setLightboxOpen(false)}
            className="fixed inset-0 z-[80] flex items-center justify-center p-6 cursor-zoom-out"
            style={{ backgroundColor: "rgba(4, 8, 16, 0.86)" }}
          >
            <button
              type="button"
              onClick={() => setLightboxOpen(false)}
              className="absolute top-4 right-4 w-9 h-9 rounded-lg border border-white/25 text-white/85 hover:text-white hover:bg-white/10 flex items-center justify-center cursor-pointer"
              aria-label="关闭"
            >
              <X size={18} />
            </button>
            <img
              src={chartSrc}
              alt="属性克制关系图"
              className="max-w-full max-h-full object-contain rounded-xl shadow-2xl"
              onClick={(event) => event.stopPropagation()}
            />
          </div>,
          document.body,
        )}
    </div>
  );
}
