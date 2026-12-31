import { useEffect, useMemo, useState } from "react";
import {
  Check,
  ExternalLink,
  Gem,
  Info,
  Landmark,
  Leaf,
  Map as MapIcon,
  MapPin,
  Package,
  Plus,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useAppStore } from "@/stores/useAppStore";
import type {
  EncyclopediaCatalogFile,
  EncyclopediaGroupId,
  EncyclopediaItem,
} from "@/types/encyclopedia";
import type { MapKiboHighlight } from "@/types/kibo";
import { REGION_LABELS, type RegionId } from "@/types/map";

const GROUP_TABS: Array<{
  id: "all" | EncyclopediaGroupId;
  label: string;
  icon: typeof Leaf;
}> = [
  { id: "all", label: "全部", icon: Sparkles },
  { id: "collect", label: "采集资源", icon: Leaf },
  { id: "treasure", label: "宝箱与奇波蛋", icon: Package },
  { id: "facility", label: "设施与传送", icon: Landmark },
];

const REGION_FILTERS: Array<{ id: "all" | RegionId; label: string }> = [
  { id: "all", label: "全部区域" },
  { id: "xysg", label: "新芽山谷" },
  { id: "fls", label: "弗利斯城邦" },
  { id: "xll", label: "夏露露村" },
];

const PAGE_SIZE = 60;

function pickPrimaryRegion(item: EncyclopediaItem, preferred?: "all" | RegionId): RegionId {
  if (preferred && preferred !== "all" && (item.regions[preferred]?.length ?? 0) > 0) {
    return preferred;
  }
  const order: RegionId[] = ["xysg", "fls", "xll"];
  let best: RegionId = "xysg";
  let bestCount = -1;
  for (const reg of order) {
    const cnt = item.regions[reg]?.length ?? 0;
    if (cnt > bestCount) {
      bestCount = cnt;
      best = reg;
    }
  }
  return best;
}

function toMapHighlight(item: EncyclopediaItem, preferredRegion?: "all" | RegionId): MapKiboHighlight {
  const spawns: MapKiboHighlight["spawns"] = [];
  for (const reg of ["xysg", "fls", "xll"] as RegionId[]) {
    const pts = item.regions[reg];
    if (!pts) continue;
    for (const [x, y] of pts) {
      spawns.push({ region: reg, x, y });
    }
  }
  return {
    kiboId: `encyc:${item.id}`,
    name: item.name,
    elements: [],
    primaryRegion: pickPrimaryRegion(item, preferredRegion),
    spawns,
    iconSrc: item.icon || undefined,
    color: item.color,
    kind: "encyclopedia",
    subtitle: item.subCategory,
  };
}

function fallbackIconForGroup(group: EncyclopediaGroupId) {
  switch (group) {
    case "collect":
      return Leaf;
    case "treasure":
      return Package;
    case "facility":
      return Landmark;
    default:
      return Gem;
  }
}

export function AllThingsCodexView() {
  const mapHighlightKibos = useAppStore((s) => s.mapHighlightKibos);
  const focusKiboOnMap = useAppStore((s) => s.focusKiboOnMap);
  const toggleKiboOnMap = useAppStore((s) => s.toggleKiboOnMap);
  const removeMapHighlightKibo = useAppStore((s) => s.removeMapHighlightKibo);
  const clearMapHighlightKibo = useAppStore((s) => s.clearMapHighlightKibo);
  const setActiveModule = useAppStore((s) => s.setActiveModule);

  const [catalog, setCatalog] = useState<EncyclopediaCatalogFile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [groupFilter, setGroupFilter] = useState<"all" | EncyclopediaGroupId>("collect");
  const [subCategoryFilter, setSubCategoryFilter] = useState<string>("all");
  const [regionFilter, setRegionFilter] = useState<"all" | RegionId>("all");
  const [keyword, setKeyword] = useState("");
  const [onlySelected, setOnlySelected] = useState(false);
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const [detailItem, setDetailItem] = useState<EncyclopediaItem | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    fetch("/encyclopedia-catalog.json")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<EncyclopediaCatalogFile>;
      })
      .then((data) => {
        if (alive) {
          setCatalog(data);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (alive) {
          setError(`加载万物图鉴失败：${String(err)}`);
          setLoading(false);
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  const selectedIdSet = useMemo(() => {
    const set = new Set<string>();
    for (const h of mapHighlightKibos) {
      if (h.kiboId.startsWith("encyc:")) {
        set.add(h.kiboId.slice("encyc:".length));
      }
    }
    return set;
  }, [mapHighlightKibos]);

  const groupCounts = useMemo(() => {
    const counts: Record<string, number> = { all: 0, collect: 0, treasure: 0, facility: 0 };
    if (!catalog) return counts;
    for (const item of catalog.items) {
      if (regionFilter !== "all" && !(item.regions[regionFilter]?.length)) continue;
      counts.all += 1;
      counts[item.group] = (counts[item.group] ?? 0) + 1;
    }
    return counts;
  }, [catalog, regionFilter]);

  const subCategories = useMemo(() => {
    if (!catalog || groupFilter === "all") return [];
    const map = new Map<string, number>();
    for (const item of catalog.items) {
      if (item.group !== groupFilter) continue;
      if (regionFilter !== "all" && !(item.regions[regionFilter]?.length)) continue;
      map.set(item.subCategory, (map.get(item.subCategory) ?? 0) + 1);
    }
    return [...map.entries()].sort((a, b) => b[1] - a[1]);
  }, [catalog, groupFilter, regionFilter]);

  const filteredItems = useMemo(() => {
    if (!catalog) return [];
    const kw = keyword.trim().toLowerCase();
    return catalog.items.filter((item) => {
      if (onlySelected && !selectedIdSet.has(item.id)) return false;
      if (groupFilter !== "all" && item.group !== groupFilter) return false;
      if (subCategoryFilter !== "all" && item.subCategory !== subCategoryFilter) return false;
      if (regionFilter !== "all" && !(item.regions[regionFilter]?.length)) return false;
      if (kw) {
        const hay = `${item.name} ${item.subCategory} ${item.rawCategory} ${item.subtitle} ${item.summary}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });
  }, [catalog, groupFilter, subCategoryFilter, regionFilter, keyword, onlySelected, selectedIdSet]);

  useEffect(() => {
    setVisibleCount(PAGE_SIZE);
  }, [groupFilter, subCategoryFilter, regionFilter, keyword, onlySelected]);

  const shownItems = useMemo(
    () => filteredItems.slice(0, visibleCount),
    [filteredItems, visibleCount],
  );

  const selectedTotalPoints = useMemo(
    () => mapHighlightKibos.reduce((sum, item) => sum + item.spawns.length, 0),
    [mapHighlightKibos],
  );

  const handleOpenItemOnMap = (item: EncyclopediaItem, targetRegion?: RegionId) => {
    const highlight = toMapHighlight(item, targetRegion ?? regionFilter);
    focusKiboOnMap(highlight);
  };

  const handleToggleItemOnMap = (item: EncyclopediaItem) => {
    const highlight = toMapHighlight(item, regionFilter);
    toggleKiboOnMap(highlight);
  };

  const regionCountLabel = (item: EncyclopediaItem) => {
    const parts: string[] = [];
    if (item.regions.xysg?.length) parts.push(`新芽 ${item.regions.xysg.length}`);
    if (item.regions.fls?.length) parts.push(`弗利斯 ${item.regions.fls.length}`);
    if (item.regions.xll?.length) parts.push(`夏露露 ${item.regions.xll.length}`);
    return parts.join(" · ");
  };

  return (
    <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)]">
      {/* Top Wiki Header */}
      <header className="shrink-0 px-6 pt-5 pb-3.5 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <h1 className="text-[22px] font-extrabold text-[var(--text-primary)] tracking-[-0.02em] m-0 flex items-center gap-2">
              <Leaf className="w-5 h-5 text-[var(--accent)] shrink-0" />
              <span>万物图鉴</span>
            </h1>
            {catalog && (
              <span className="px-2 py-0.5 rounded-full bg-[var(--bg-elevated)] text-[12px] font-semibold text-[var(--text-secondary)] tabular">
                {catalog.totalEntries}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Search input */}
            <label className="relative flex items-center">
              <Search className="w-4 h-4 text-[var(--text-muted)] absolute left-3 pointer-events-none" />
              <input
                type="text"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="搜索采集物、宝箱、奇波蛋、设施…"
                className="h-9 w-[230px] sm:w-[270px] pl-9 pr-8 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
              />
              {keyword && (
                <button
                  type="button"
                  onClick={() => setKeyword("")}
                  aria-label="清空搜索"
                  className="absolute right-2.5 text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </label>

            <button
              type="button"
              onClick={() => setActiveModule("map")}
              className="h-9 px-3.5 rounded-xl text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition-colors"
              style={{
                backgroundColor: mapHighlightKibos.length > 0 ? "var(--accent)" : "var(--bg-elevated)",
                color: mapHighlightKibos.length > 0 ? "var(--accent-fg)" : "var(--text-primary)",
                border: mapHighlightKibos.length > 0 ? "1px solid transparent" : "1px solid var(--border-subtle)",
              }}
            >
              <MapIcon className="w-4 h-4" />
              <span>
                {mapHighlightKibos.length > 0
                  ? `进入外置地图（${mapHighlightKibos.length} 项）`
                  : "打开外置地图"}
              </span>
            </button>
          </div>
        </div>

        {/* Category Tabs + Region Filter */}
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {GROUP_TABS.map((tab) => {
              const Icon = tab.icon;
              const active = groupFilter === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => {
                    setGroupFilter(tab.id);
                    setSubCategoryFilter("all");
                  }}
                  className={`h-8.5 px-3 rounded-lg border text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer transition-colors ${
                    active
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-semibold"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  <span>{tab.label}</span>
                  <span className="text-[11px] opacity-75 tabular">
                    {groupCounts[tab.id] ?? 0}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {REGION_FILTERS.map((rf) => {
              const active = regionFilter === rf.id;
              return (
                <button
                  key={rf.id}
                  type="button"
                  onClick={() => setRegionFilter(rf.id)}
                  className={`h-8 px-2.5 rounded-lg text-[12px] font-medium cursor-pointer transition-colors ${
                    active
                      ? "bg-[var(--accent)] text-white"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {rf.label}
                </button>
              );
            })}
            {selectedIdSet.size > 0 && (
              <button
                type="button"
                onClick={() => setOnlySelected((v) => !v)}
                className={`h-8 px-2.5 rounded-lg border text-[12px] font-medium cursor-pointer transition-colors ${
                  onlySelected
                    ? "border-[var(--success)] bg-[var(--success)]/15 text-[var(--success)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                仅看已加入地图 ({selectedIdSet.size})
              </button>
            )}
          </div>
        </div>

        {/* Sub-category Wiki filter strip */}
        {subCategories.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            <button
              type="button"
              onClick={() => setSubCategoryFilter("all")}
              className={`h-7 px-2.5 rounded-full text-[12px] cursor-pointer transition-colors ${
                subCategoryFilter === "all"
                  ? "bg-[var(--text-primary)] text-[var(--bg-panel)] font-semibold"
                  : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              全部细分
            </button>
            {subCategories.map(([sub, cnt]) => {
              const active = subCategoryFilter === sub;
              return (
                <button
                  key={sub}
                  type="button"
                  onClick={() => setSubCategoryFilter(sub)}
                  className={`h-7 px-2.5 rounded-full text-[12px] cursor-pointer transition-colors tabular ${
                    active
                      ? "bg-[var(--text-primary)] text-[var(--bg-panel)] font-semibold"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {sub} ({cnt})
                </button>
              );
            })}
          </div>
        )}
      </header>

      {/* Main Wiki Grid */}
      <main className="flex-1 min-h-0 overflow-y-auto px-6 py-5">
        {loading ? (
          <div className="py-16 text-center text-[14px] text-[var(--text-muted)]">
            正在加载万物图鉴词条与大世界坐标…
          </div>
        ) : error ? (
          <div className="py-16 text-center text-[14px] text-[var(--danger)]">{error}</div>
        ) : filteredItems.length === 0 ? (
          <div className="py-16 text-center text-[14px] text-[var(--text-muted)]">
            没有匹配的采集物或点位，试试切换分类或清空搜索词。
          </div>
        ) : (
          <div className="max-w-[1440px] mx-auto space-y-5 pb-16">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3.5">
              {shownItems.map((item) => {
                const added = selectedIdSet.has(item.id);
                const FallbackIcon = fallbackIconForGroup(item.group);
                const activePts =
                  regionFilter !== "all"
                    ? (item.regions[regionFilter]?.length ?? 0)
                    : item.totalPoints;

                return (
                  <article
                    key={item.id}
                    className={`rounded-2xl border p-3.5 flex flex-col gap-3 transition-all ${
                      added
                        ? "border-[var(--accent)] bg-[var(--bg-active)] shadow-sm"
                        : "border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--border-strong)]"
                    }`}
                  >
                    {/* Clickable Main Info Area -> Direct Jump to Map */}
                    <button
                      type="button"
                      onClick={() => handleOpenItemOnMap(item)}
                      className="flex items-center gap-3 text-left cursor-pointer group/card w-full"
                    >
                      <div
                        className="w-14 h-14 rounded-xl border shrink-0 flex items-center justify-center overflow-hidden bg-[var(--bg-canvas)]"
                        style={{ borderColor: `${item.color}55` }}
                      >
                        {item.icon ? (
                          <img
                            src={item.icon}
                            alt={item.name}
                            loading="lazy"
                            className="w-12 h-12 object-contain transition-transform duration-200 group-hover/card:scale-108"
                          />
                        ) : (
                          <FallbackIcon className="w-6 h-6" style={{ color: item.color }} />
                        )}
                      </div>

                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between gap-2">
                          <h3 className="text-[15.5px] font-bold text-[var(--text-primary)] group-hover/card:text-[var(--accent)] transition-colors truncate m-0">
                            {item.name}
                          </h3>
                          <span
                            className="px-2 py-0.5 rounded-full text-[11.5px] font-bold tabular shrink-0"
                            style={{
                              backgroundColor: `${item.color}1c`,
                              color: item.color,
                            }}
                          >
                            {activePts} 点
                          </span>
                        </div>
                        <div className="mt-1 text-[12px] text-[var(--text-muted)] truncate tabular">
                          {regionCountLabel(item)}
                        </div>
                      </div>
                    </button>

                    {/* Action Footer */}
                    <div className="mt-auto pt-2 border-t border-[var(--border-subtle)] flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => handleOpenItemOnMap(item)}
                        className="h-7.5 px-2.5 rounded-lg bg-[var(--bg-elevated)] hover:bg-[var(--bg-hover)] text-[12px] font-semibold text-[var(--accent)] inline-flex items-center gap-1 cursor-pointer"
                      >
                        <MapPin className="w-3.5 h-3.5" />
                        <span>定位地图</span>
                      </button>

                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setDetailItem(item)}
                          title="查看词条详情与分区域跳转"
                          className="h-7.5 w-7.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-muted)] hover:text-[var(--text-primary)] flex items-center justify-center cursor-pointer"
                        >
                          <Info className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleToggleItemOnMap(item)}
                          className={`h-7.5 px-2.5 rounded-lg border text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer transition-colors ${
                            added
                              ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                              : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-primary)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                          }`}
                        >
                          {added ? <Check className="w-3.5 h-3.5" /> : <Plus className="w-3.5 h-3.5" />}
                          <span>{added ? "已加入地图" : "加入地图"}</span>
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>

            {visibleCount < filteredItems.length && (
              <div className="flex justify-center pt-2">
                <button
                  type="button"
                  onClick={() => setVisibleCount((c) => c + PAGE_SIZE)}
                  className="h-9 px-6 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[13px] font-semibold text-[var(--text-primary)] cursor-pointer"
                >
                  加载更多（剩余 {filteredItems.length - visibleCount} 项）
                </button>
              </div>
            )}
          </div>
        )}
      </main>

      {/* Sticky Bottom Multi-Item Collection Bar */}
      {mapHighlightKibos.length > 0 && (
        <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--bg-panel)]/95 backdrop-blur-md px-6 py-3 flex flex-wrap items-center justify-between gap-3 shadow-lg">
          <div className="flex-1 min-w-0 flex items-center gap-2 overflow-x-auto pb-0.5">
            <span className="text-[12.5px] font-bold text-[var(--text-primary)] shrink-0">
              已加入地图 ({mapHighlightKibos.length})：
            </span>
            {mapHighlightKibos.map((entry) => (
              <span
                key={entry.kiboId}
                className="inline-flex items-center gap-1.5 pl-1.5 pr-1.5 py-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12px] shrink-0"
              >
                {entry.iconSrc || !entry.kiboId.startsWith("encyc:") ? (
                  <img
                    src={entry.iconSrc || `/kibo-assets/icons/${entry.kiboId}.png`}
                    alt=""
                    className="w-4 h-4 rounded-full object-contain"
                    onError={(e) => {
                      e.currentTarget.style.display = "none";
                    }}
                  />
                ) : (
                  <span
                    className="w-2.5 h-2.5 rounded-full"
                    style={{ backgroundColor: entry.color || "#F5C451" }}
                  />
                )}
                <span className="font-medium text-[var(--text-primary)]">{entry.name}</span>
                <span className="text-[11px] text-[var(--text-muted)] tabular">{entry.spawns.length}</span>
                <button
                  type="button"
                  onClick={() => removeMapHighlightKibo(entry.kiboId)}
                  aria-label={`移除 ${entry.name}`}
                  className="text-[var(--text-muted)] hover:text-[var(--danger)] cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </span>
            ))}
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={clearMapHighlightKibo}
              className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--danger)] inline-flex items-center gap-1 cursor-pointer"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>清空</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveModule("map")}
              className="h-9 px-4 rounded-xl text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <MapIcon className="w-4 h-4" />
              <span>进入外置地图收集（共 {selectedTotalPoints} 点）</span>
            </button>
          </div>
        </div>
      )}

      {/* Wiki Entry Detail Modal */}
      {detailItem && (
        <div
          className="fixed inset-0 z-50 bg-black/45 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setDetailItem(null)}
        >
          <div
            className="w-full max-w-[520px] rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-5 shadow-2xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                <div
                  className="w-14 h-14 rounded-xl border flex items-center justify-center bg-[var(--bg-canvas)] shrink-0"
                  style={{ borderColor: `${detailItem.color}66` }}
                >
                  {detailItem.icon ? (
                    <img src={detailItem.icon} alt={detailItem.name} className="w-12 h-12 object-contain" />
                  ) : (
                    <MapPin className="w-6 h-6" style={{ color: detailItem.color }} />
                  )}
                </div>
                <div className="min-w-0">
                  <h2 className="text-[18px] font-extrabold text-[var(--text-primary)] m-0 truncate">
                    {detailItem.name}
                  </h2>
                  <div className="mt-0.5 text-[12.5px] text-[var(--text-muted)]">
                    {detailItem.subtitle} · 共 {detailItem.totalPoints} 处大世界点位
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setDetailItem(null)}
                aria-label="关闭详情"
                className="w-8 h-8 rounded-lg hover:bg-[var(--bg-hover)] flex items-center justify-center text-[var(--text-muted)] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {detailItem.summary && (
              <p className="text-[13.5px] leading-relaxed text-[var(--text-secondary)] bg-[var(--bg-canvas)] rounded-xl p-3.5 border border-[var(--border-subtle)] m-0">
                {detailItem.summary}
              </p>
            )}

            <div className="space-y-2">
              <div className="text-[12.5px] font-semibold text-[var(--text-secondary)]">
                按区域直达外置地图
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                {(["xysg", "fls", "xll"] as RegionId[]).map((reg) => {
                  const cnt = detailItem.regions[reg]?.length ?? 0;
                  return (
                    <button
                      key={reg}
                      type="button"
                      disabled={cnt === 0}
                      onClick={() => {
                        handleOpenItemOnMap(detailItem, reg);
                        setDetailItem(null);
                      }}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] px-3 py-2 text-left cursor-pointer disabled:opacity-35 disabled:cursor-not-allowed transition-colors"
                    >
                      <div className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                        {REGION_LABELS[reg]}
                      </div>
                      <div className="text-[11.5px] text-[var(--accent)] font-medium tabular">
                        {cnt > 0 ? `${cnt} 处点位 →` : "暂无分布"}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--border-subtle)]">
              {detailItem.wikiUrl ? (
                <a
                  href={detailItem.wikiUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="text-[12.5px] text-[var(--accent)] hover:underline inline-flex items-center gap-1"
                >
                  <ExternalLink className="w-3.5 h-3.5" />
                  <span>星原档案室原词条</span>
                </a>
              ) : (
                <span />
              )}

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleToggleItemOnMap(detailItem)}
                  className="h-9 px-3.5 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-canvas)] text-[13px] font-semibold text-[var(--text-primary)] hover:border-[var(--accent)] cursor-pointer"
                >
                  {selectedIdSet.has(detailItem.id) ? "移出地图" : "+ 加入地图合集"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    handleOpenItemOnMap(detailItem);
                    setDetailItem(null);
                  }}
                  className="h-9 px-4 rounded-xl text-[13px] font-semibold cursor-pointer"
                  style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                >
                  立即前往收集
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
