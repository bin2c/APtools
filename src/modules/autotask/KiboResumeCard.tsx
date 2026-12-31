import { useEffect, useRef } from "react";
import type { KiboResume } from "@/services/autoTaskBridge";
import type { KiboCatalogItem } from "@/types/kibo";

// Old v1/v2 saves contain one 122×24 bit mask per name. PIL pads each row to 16 bytes.
function SavedName({ mask }: { mask: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const ctx = ref.current?.getContext("2d");
    if (!ctx) return;
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, 122, 24);
    ctx.fillStyle = "#172033";
    for (let i = 0; i < 384; i++) {
      const byte = parseInt(mask.slice(2 * i, 2 * i + 2), 16);
      for (let bit = 0; bit < 8; bit++) {
        if (byte & (128 >> bit)) ctx.fillRect((i % 16) * 8 + bit, Math.floor(i / 16), 1, 1);
      }
    }
  }, [mask]);
  return <canvas ref={ref} width={122} height={24} className="max-w-full rounded" aria-label="断点中保存的奇波名字" />;
}

export function KiboResumeCard({ save, catalog }: {
  save: KiboResume;
  catalog: KiboCatalogItem[];
}) {
  const unknown = save.slots.some((slot) => !slot.name);
  return (
    <section className="az-card p-4 shrink-0 space-y-2 text-[13px] text-[var(--text-primary)]">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <h3 className="text-[15px] font-bold">第 {save.batch} 批 · 断点阵容</h3>
        <span className="text-[12px] text-[var(--text-secondary)]">
          {save.fromLog && "名称来自本批上阵日志 · "}每只上限 {save.target} 次
        </span>
      </div>
      <div className="divide-y divide-[var(--border-subtle)]">
        {save.slots.map((slot, i) => {
          const item = slot.name ? catalog.find((k) => k.name === slot.name) : undefined;
          return (
            <div key={i} className="flex items-center gap-3 py-1.5">
              <span className="shrink-0 text-[var(--text-secondary)]">第 {i + 1} 槽</span>
              {item && <img key={item.id} src={`/kibo-assets/icons/${item.id}.png`} alt=""
                className="w-9 h-9 object-contain rounded-lg bg-[var(--bg-elevated)]"
                onError={(e) => { e.currentTarget.hidden = true; }} />}
              <div className="flex-1 min-w-0 flex items-center flex-wrap gap-x-2">
                {slot.name ? <strong>{slot.name}</strong> : <SavedName mask={slot.nameMask} />}
                {slot.rating && <span className="text-[var(--accent)] font-medium">{slot.rating} 级</span>}
                {item?.codexNo && <span className="text-[12px] text-[var(--text-muted)]">{item.codexNo}</span>}
              </div>
              <span className="tabular shrink-0">已施放 {slot.casts} 次</span>
            </div>
          );
        })}
      </div>
      {save.pendingSwap && <p>第 {save.slots.length + 1} 槽上次换装未确认，继续后自动核对。</p>}
      {save.pendingCast != null && <p>第 {save.pendingCast} 槽有一次施放未确认，未计入上方次数。</p>}
      {unknown && <p>未识别出文字的位置显示当时保存的名字图。</p>}
      <p className="leading-relaxed text-[var(--text-secondary)]">
        在「日渡尘影 → 塑流圆影 III」按槽位放回以上奇波，回到能看到「开始挑战」的页面，再点「开始 / 继续」。
      </p>
    </section>
  );
}
