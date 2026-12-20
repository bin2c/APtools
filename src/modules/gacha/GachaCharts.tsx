import { useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts/core";
import { PieChart } from "echarts/charts";
import { LegendComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { ArrowDownUp, Crown, Sparkles } from "lucide-react";
import { useWikiData, wikiAvatarUrl } from "@/services/wikiData";
import {
  CATEGORY_NAME_MAP,
  type FiveStarPull,
  type LuckTitleBadge,
  type PoolAnalysis,
} from "@/types/gacha";

echarts.use([PieChart, LegendComponent, TooltipComponent, CanvasRenderer]);

/** Complete name -> official item_id lookup for all 23 heroes + 21 5★ spirits */
export const NAME_TO_AVATAR_ID: Record<string, number> = {
  寒悠悠: 101003,
  芃芃: 101007,
  佩佩: 101008,
  涂山小玉: 101010,
  兰香子: 101014,
  莉莉: 102001,
  红宝石: 103002,
  西芙莉雅: 107001,
  米砂: 107002,
  阿比: 107003,
  忒拉拉: 108001,
  璐璐卡: 108002,
  米蒂: 108003,
  卡塔露: 108005,
  末音: 109001,
  夏儿: 109002,
  法兰塔: 111001,
  姬瑟贝露: 112001,
  艾妮丝: 112002,
  星临者: 199001,
  诺诺: 199003,
  枫糖: 199008,
  源千代: 104001,
  斩尽妖影: 10164,
  修行中: 10021,
  唤灵: 10032,
  厨房的秘密: 10037,
  羽夜的思念: 10071,
  碧空之下: 10076,
  一梦千约: 10083,
  花之舞: 10122,
  新生: 10146,
  充能时间: 10147,
  月下秘仪: 10154,
  热火朝天: 10196,
  点滴积累: 10218,
  迫不及待: 10219,
  "捕捉「闪亮」": 10220,
  利箭锋芒: 10221,
  碧水激浪: 10237,
  破坏大王: 10238,
  猛攻对决: 10239,
  林间舞会: 10240,
  夜栖鸮语: 10241,
  "彻底清理！": 10255,
};

export function resolveAvatarUrl(itemId: number, itemName: string): string | null {
  const mappedId = itemId > 0 ? itemId : NAME_TO_AVATAR_ID[itemName.trim()];
  if (!mappedId) return null;
  return `/gacha-assets/avatars/${mappedId}.png`;
}

export function pityColor(pity: number): string {
  if (pity <= 35) return "#16A34A"; // 欧皇绿
  if (pity <= 60) return "#0EA5E9"; // 常规天青
  if (pity <= 72) return "#D97706"; // 警戒琥珀
  return "#DC2626"; // 高保底红
}

function pityBarGradient(pity: number): string {
  if (pity <= 35) return "linear-gradient(90deg, #22C55E 0%, #4ADE80 100%)";
  if (pity <= 60) return "linear-gradient(90deg, #0284C7 0%, #38BDF8 100%)";
  if (pity <= 72) return "linear-gradient(90deg, #D97706 0%, #FBBF24 100%)";
  return "linear-gradient(90deg, #DC2626 0%, #F87171 100%)";
}

function pityLuckTag(pity: number): { text: string; color: string; bg: string } | null {
  if (pity <= 25) return { text: "欧皇", color: "#15803D", bg: "rgba(34, 197, 94, 0.14)" };
  if (pity >= 74) return { text: "吃满", color: "#B91C1C", bg: "rgba(239, 68, 68, 0.14)" };
  return null;
}

export function CharacterAvatar({
  itemId,
  itemName,
  itemType,
  size = "md",
}: {
  itemId: number;
  itemName: string;
  itemType: number;
  size?: "sm" | "md";
}) {
  const wiki = useWikiData();
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const sharedAvatar = wikiAvatarUrl(wiki, itemType === 1 ? "hero" : "soulessence", itemId, itemName);
  const avatarUrl = sharedAvatar && failedUrl !== sharedAvatar
    ? sharedAvatar : resolveAvatarUrl(itemId, itemName);
  const dim = size === "sm" ? "w-7 h-7" : "w-12 h-12";

  return (
    <div
      className={`relative ${dim} rounded-full shrink-0 p-[2px] shadow-xs`}
      style={{
        background:
          itemType === 1
            ? "linear-gradient(135deg, #F59E0B, #FDE047)"
            : "linear-gradient(135deg, #8B5CF6, #F59E0B)",
      }}
      title={`${itemName}（${itemType === 1 ? "角色" : "灵子"}）`}
    >
      {avatarUrl && avatarUrl !== failedUrl ? (
        <img
          src={avatarUrl}
          alt={itemName}
          loading="lazy"
          onError={() => setFailedUrl(avatarUrl)}
          className="w-full h-full rounded-full object-cover object-top bg-[#182032]"
        />
      ) : (
        <div className="w-full h-full rounded-full flex items-center justify-center bg-[#1E293B] text-white/90">
          <Sparkles className={size === "sm" ? "w-3.5 h-3.5" : "w-5 h-5"} />
        </div>
      )}
      {size === "md" && (
        <span
          className="absolute -bottom-0.5 -right-0.5 px-1 rounded-full text-[9.5px] font-bold leading-tight border border-white/85"
          style={{
            backgroundColor: itemType === 1 ? "#D97706" : "#7C3AED",
            color: "#FFFFFF",
          }}
        >
          {itemType === 1 ? "角" : "灵"}
        </span>
      )}
    </div>
  );
}

export function GachaCharts({
  fiveStarHistory,
  avgPity,
  expectedPity,
  luckTitle,
  currentPity,
  pityLimit,
  activePoolLabel,
  pools,
  isDark,
}: {
  fiveStarHistory: FiveStarPull[];
  avgPity: number | null;
  expectedPity: number;
  luckTitle: LuckTitleBadge;
  currentPity: number | null;
  pityLimit: number;
  activePoolLabel: string;
  pools: PoolAnalysis[];
  isDark: boolean;
}) {
  const poolChartRef = useRef<HTMLDivElement>(null);
  const [newestFirst, setNewestFirst] = useState(true);

  const orderedHistory = useMemo(() => {
    return newestFirst ? [...fiveStarHistory].reverse() : fiveStarHistory;
  }, [fiveStarHistory, newestFirst]);

  const maxScale = Math.max(
    pityLimit,
    currentPity ?? 0,
    expectedPity,
    ...fiveStarHistory.map((f) => f.pityUsed),
    80,
  );
  const avgPct = avgPity !== null ? Math.min(100, (avgPity / maxScale) * 100) : null;
  const expectedPct = Math.min(100, (expectedPity / maxScale) * 100);

  useEffect(() => {
    const el = poolChartRef.current;
    if (!el) return;
    const chart = echarts.init(el);
    const textColor = isDark ? "#A8B8CF" : "#555A64";
    const activePools = pools.filter((p) => p.totalPulls > 0);
    const palette = ["#2563EB", "#F59E0B", "#7C3AED", "#16A34A", "#EC4899"];

    chart.setOption({
      animationDuration: 240,
      tooltip: {
        trigger: "item",
        backgroundColor: isDark ? "#131A26" : "#FFFFFF",
        borderColor: isDark ? "rgba(148,163,184,0.28)" : "rgba(15,23,42,0.12)",
        textStyle: { color: isDark ? "#EEF2F7" : "#1D2025", fontSize: 13 },
        formatter: "{b}: {c} 抽 ({d}%)",
      },
      legend: {
        bottom: 4,
        textStyle: { color: textColor, fontSize: 12 },
        itemWidth: 10,
        itemHeight: 10,
      },
      series: [
        {
          type: "pie",
          radius: ["48%", "72%"],
          center: ["50%", "42%"],
          label: { show: false },
          data: activePools.map((p, idx) => ({
            name: p.category.name,
            value: p.totalPulls,
            itemStyle: { color: palette[idx % palette.length] },
          })),
        },
      ],
    });

    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(el);
    return () => {
      ro.disconnect();
      chart.dispose();
    };
  }, [pools, isDark]);

  return (
    <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
      {/* Horizontal 5★ Avatar Pity Bar Chart */}
      <div className="xl:col-span-8 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-[16px] font-bold text-[var(--text-primary)] flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-[var(--warning)]" />
              <span>{activePoolLabel} · 五星出货记录</span>
            </h2>
            <div className="mt-1 flex flex-wrap items-center gap-3 text-[12px] text-[var(--text-secondary)]">
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-2.5 rounded-full bg-[#22C55E]" />
                ≤35 欧皇
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-2.5 rounded-full bg-[#0EA5E9]" />
                36~60 正常
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-2.5 rounded-full bg-[#F59E0B]" />
                61~72 偏非
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="w-2.5 h-2.5 rounded-full bg-[#EF4444]" />
                ≥73 高保底
              </span>
              <span className="inline-flex items-center gap-1 text-[var(--accent)] font-medium">
                <span className="w-3 border-t-2 border-dotted border-[var(--accent)]" />
                期望线 {expectedPity} 抽
              </span>
              {avgPity !== null && (
                <span className="inline-flex items-center gap-1 text-[var(--warning)] font-medium">
                  <span className="w-3 border-t-2 border-dashed border-[var(--warning)]" />
                  均值线 {avgPity} 抽
                </span>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span
              className="px-2.5 py-1 rounded-lg text-[12.5px] font-bold flex items-center gap-1 border tabular"
              style={{
                backgroundColor: luckTitle.bg,
                color: luckTitle.color,
                borderColor: luckTitle.border,
              }}
              title={luckTitle.subtitle}
            >
              <Crown className="w-3.5 h-3.5" />
              <span>{luckTitle.title}</span>
            </span>
            <span
              className="px-2.5 py-1 rounded-lg text-[12.5px] font-medium tabular"
              style={{
                backgroundColor: "var(--bg-active)",
                color: "var(--accent)",
              }}
            >
              出金期望 {expectedPity} 抽
            </span>
            {avgPity !== null && (
              <span
                className="px-2.5 py-1 rounded-lg text-[12.5px] font-semibold tabular"
                style={{
                  backgroundColor: "var(--warning-soft)",
                  color: "var(--warning)",
                }}
              >
                均值 {avgPity} 抽 · 共 {fiveStarHistory.length} 金
              </span>
            )}
            <button
              type="button"
              onClick={() => setNewestFirst((v) => !v)}
              className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] flex items-center gap-1.5 cursor-pointer"
            >
              <ArrowDownUp className="w-3.5 h-3.5" />
              <span>{newestFirst ? "最新在前" : "时间正序"}</span>
            </button>
          </div>
        </div>

        {/* Horizontal Bars Container */}
        {orderedHistory.length === 0 && (currentPity === null || currentPity === 0) ? (
          <div className="h-[220px] flex items-center justify-center text-[13.5px] text-[var(--text-muted)]">
            该卡池暂无五星出金记录
          </div>
        ) : (
          <div className="relative space-y-2.5 max-h-[420px] overflow-y-auto pr-1">
            {/* Current Pity Row */}
            {currentPity !== null && currentPity > 0 && (
              <div className="flex items-center gap-3.5 py-1.5 px-2 rounded-xl bg-[var(--bg-elevated)]/70 border border-dashed border-[var(--border-strong)]">
                <div className="w-12 h-12 rounded-full shrink-0 flex items-center justify-center bg-[var(--bg-panel)] border border-dashed border-[var(--border-strong)] text-[16px] font-bold text-[var(--text-muted)]">
                  ?
                </div>
                <div className="w-[108px] shrink-0 min-w-0">
                  <div className="text-[14px] font-semibold text-[var(--text-primary)] truncate">
                    当前已垫
                  </div>
                  <div className="text-[12px] text-[var(--text-muted)] truncate">
                    距保底 {Math.max(0, pityLimit - currentPity)} 抽
                  </div>
                </div>
                <div className="flex-1 min-w-0">
                  <div className="relative h-7 rounded-lg bg-[var(--bg-panel)] overflow-hidden">
                    <div
                      className="absolute top-0 bottom-0 w-px border-l-2 border-dotted border-[var(--accent)] opacity-70 pointer-events-none z-10"
                      style={{ left: `${expectedPct}%` }}
                      title={`理论出金期望 ${expectedPity} 抽`}
                    />
                    {avgPct !== null && (
                      <div
                        className="absolute top-0 bottom-0 w-px border-l border-dashed border-[var(--warning)] opacity-60 pointer-events-none z-10"
                        style={{ left: `${avgPct}%` }}
                        title={`当前均值 ${avgPity} 抽`}
                      />
                    )}
                    <div
                      className="h-full rounded-lg flex items-center justify-end pr-2.5 transition-[width] duration-300"
                      style={{
                        width: `${Math.max(8, Math.min(100, (currentPity / maxScale) * 100))}%`,
                        background:
                          "repeating-linear-gradient(45deg, rgba(100,116,139,0.28), rgba(100,116,139,0.28) 8px, rgba(100,116,139,0.16) 8px, rgba(100,116,139,0.16) 16px)",
                      }}
                    >
                      <span className="text-[12.5px] font-bold text-[var(--text-primary)] tabular">
                        {currentPity} 抽
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* Each 5★ Pull Horizontal Bar Row */}
            {orderedHistory.map((item) => {
              const barPct = Math.max(7, Math.min(100, (item.pityUsed / maxScale) * 100));
              const luck = pityLuckTag(item.pityUsed);
              const shortTime = item.displayTimeUtc8
                .replace("T", " ")
                .replace("+08:00", "")
                .slice(5, 16);
              const poolShort = CATEGORY_NAME_MAP[item.gachaType] ?? item.poolName;

              return (
                <div
                  key={`${item.recordId}:${item.rewardIndex}`}
                  title={`${item.itemName} · 第 ${item.pityUsed} 抽出金 · ${item.poolName} · ${item.displayTimeUtc8.replace("T", " ").replace("+08:00", "")}`}
                  className="flex items-center gap-3.5 py-1.5 px-2 rounded-xl hover:bg-[var(--bg-hover)] transition-colors"
                >
                  <CharacterAvatar
                    itemId={item.itemId}
                    itemName={item.itemName}
                    itemType={item.itemType}
                  />

                  <div className="w-[108px] shrink-0 min-w-0">
                    <div className="text-[14px] font-semibold text-[var(--text-primary)] truncate">
                      {item.itemName}
                    </div>
                    <div className="text-[11.5px] text-[var(--text-muted)] truncate tabular">
                      {poolShort} · {shortTime}
                    </div>
                  </div>

                  <div className="flex-1 min-w-0 flex items-center gap-2.5">
                    <div className="relative flex-1 h-7 rounded-lg bg-[var(--bg-elevated)] overflow-hidden">
                      <div
                        className="absolute top-0 bottom-0 w-px border-l-2 border-dotted border-[var(--accent)] opacity-70 pointer-events-none z-10"
                        style={{ left: `${expectedPct}%` }}
                        title={`理论出金期望 ${expectedPity} 抽`}
                      />
                      {avgPct !== null && (
                        <div
                          className="absolute top-0 bottom-0 w-px border-l border-dashed border-[var(--warning)] opacity-65 pointer-events-none z-10"
                          style={{ left: `${avgPct}%` }}
                          title={`当前均值 ${avgPity} 抽`}
                        />
                      )}

                      <div
                        className="h-full rounded-lg flex items-center justify-end pr-2.5 transition-[width] duration-300"
                        style={{
                          width: `${barPct}%`,
                          background: pityBarGradient(item.pityUsed),
                        }}
                      >
                        {barPct >= 18 && (
                          <span className="text-[13px] font-bold text-white drop-shadow-xs tabular">
                            {item.pityUsed}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="w-[78px] shrink-0 flex items-center justify-end gap-1.5 tabular">
                      <span
                        className="text-[14px] font-bold"
                        style={{ color: pityColor(item.pityUsed) }}
                      >
                        {item.pityUsed} 抽
                      </span>
                      {luck && (
                        <span
                          className="px-1.5 py-0.5 rounded text-[10.5px] font-semibold"
                          style={{ backgroundColor: luck.bg, color: luck.color }}
                        >
                          {luck.text}
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Right Column: Pool Distribution Donut */}
      <div className="xl:col-span-4 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 flex flex-col">
        <div className="flex items-center justify-between mb-2">
          <h2 className="text-[16px] font-bold text-[var(--text-primary)]">各卡池投入占比</h2>
          <span className="text-[12.5px] text-[var(--text-muted)] tabular">
            {pools.filter((p) => p.totalPulls > 0).length} 个卡池
          </span>
        </div>
        <div ref={poolChartRef} className="flex-1 min-h-[260px] w-full" />
      </div>
    </div>
  );
}
