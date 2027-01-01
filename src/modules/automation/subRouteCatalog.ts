import type { AutomationRegion, AutomationRoute } from "@/types/automation";

export type SplitMapRegion = "xysg" | "fls";

export interface SubRoutePreset {
  id: string;
  region: SplitMapRegion;
  partNumber: 1 | 2 | 3 | 4;
  shortLabel: string;
  areaHint: string;
  color: string;
}

export const SPLIT_MAP_REGIONS: Array<{ id: SplitMapRegion; label: string }> = [
  { id: "xysg", label: "新芽山谷" },
  { id: "fls", label: "弗利斯" },
];

export const REGION_NAME_MAP: Record<AutomationRegion, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯",
  xll: "夏露露村",
};

export const SUB_ROUTE_PRESETS: Record<SplitMapRegion, SubRoutePreset[]> = {
  xysg: [
    {
      id: "hzr_xysg_part1",
      region: "xysg",
      partNumber: 1,
      shortLabel: "路线 1 · 西区",
      areaHint: "灰石遗迹 → 雾叶密林",
      color: "#ffd166",
    },
    {
      id: "hzr_xysg_part2",
      region: "xysg",
      partNumber: 2,
      shortLabel: "路线 2 · 北东区",
      areaHint: "幽湾白陵 → 唤雷遗迹 → 迹影崖谷 → 风障山坞",
      color: "#5ad1ff",
    },
    {
      id: "hzr_xysg_part3",
      region: "xysg",
      partNumber: 3,
      shortLabel: "路线 3 · 南东区",
      areaHint: "残迹深涧 → 沐风小径 → 缘岩山地",
      color: "#ff8f6b",
    },
    {
      id: "hzr_xysg_part4",
      region: "xysg",
      partNumber: 4,
      shortLabel: "路线 4 · 蛋点补漏",
      areaHint: "补齐全部 26 处边缘/遗漏蛋点（100% 覆盖 67 蛋）",
      color: "#4ade80",
    },
  ],
  fls: [
    {
      id: "hzr_fls_part1",
      region: "fls",
      partNumber: 1,
      shortLabel: "路线 1 · 南区",
      areaHint: "终战之痕 → 瀑布湖 → 贡多洛镇 → 迷迹森林",
      color: "#ffd166",
    },
    {
      id: "hzr_fls_part2",
      region: "fls",
      partNumber: 2,
      shortLabel: "路线 2 · 西区",
      areaHint: "缤纷巡游团 → 丰饶谷地",
      color: "#5ad1ff",
    },
    {
      id: "hzr_fls_part3",
      region: "fls",
      partNumber: 3,
      shortLabel: "路线 3 · 北区",
      areaHint: "融冬飞瀑 → 执言者祭坛（中北线 + 东北线）",
      color: "#ff8f6b",
    },
    {
      id: "hzr_fls_part4",
      region: "fls",
      partNumber: 4,
      shortLabel: "路线 4 · 蛋点补漏",
      areaHint: "补齐全部 18 处边缘/遗漏蛋点（100% 覆盖 53 蛋）",
      color: "#4ade80",
    },
  ],
};

export const ALL_SPLIT_SUB_ROUTE_IDS = new Set<string>([
  ...SUB_ROUTE_PRESETS.xysg.map((item) => item.id),
  ...SUB_ROUTE_PRESETS.fls.map((item) => item.id),
]);

export interface ChestRoutePreset {
  id: string;
  region: SplitMapRegion;
  label: string;
  chestCount: number;
}

export const CHEST_ROUTE_PRESETS: ReadonlyArray<ChestRoutePreset> = [
  {
    id: "chest_xysg_122",
    region: "xysg",
    label: "新芽山谷 · 每日随机宝箱",
    chestCount: 41,
  },
  {
    id: "chest_fls_123",
    region: "fls",
    label: "弗利斯城邦 · 每日随机宝箱",
    chestCount: 51,
  },
];

export const CHEST_ROUTE_IDS = new Set<string>(CHEST_ROUTE_PRESETS.map((item) => item.id));

export function chestRouteIdForRegion(region: SplitMapRegion): string {
  return region === "fls" ? "chest_fls_123" : "chest_xysg_122";
}

export function defaultChestRegions(): SplitMapRegion[] {
  return CHEST_ROUTE_PRESETS.map((item) => item.region);
}

export function normalizeChestRegions(regions: SplitMapRegion[]): SplitMapRegion[] {
  const chosen = new Set(regions);
  return CHEST_ROUTE_PRESETS.map((item) => item.region).filter((r) => chosen.has(r));
}

export function formatChestRouteIds(regions: SplitMapRegion[]): string {
  return normalizeChestRegions(regions)
    .map((region) => chestRouteIdForRegion(region))
    .join(",");
}

export function getSubRoutePresets(region: SplitMapRegion): SubRoutePreset[] {
  return SUB_ROUTE_PRESETS[region];
}

export function defaultSubRouteIds(region: SplitMapRegion): string[] {
  return SUB_ROUTE_PRESETS[region].map((item) => item.id);
}

/** Upgrade a legacy 3-part full-map selection (part1+2+3) so part4 egg coverage is auto-included. */
export function upgradeLegacyFullSubRoutes(region: SplitMapRegion, selectedIds: string[]): string[] {
  const norm = normalizeSubRouteSelection(region, selectedIds);
  const legacyFull = [`hzr_${region}_part1`, `hzr_${region}_part2`, `hzr_${region}_part3`];
  if (norm.length === 3 && legacyFull.every((id, idx) => norm[idx] === id)) {
    return defaultSubRouteIds(region);
  }
  return norm;
}

/** Sort selected sub-route IDs into canonical 1 -> 2 -> 3 -> 4 order and filter to valid IDs of `region`. */
export function normalizeSubRouteSelection(region: SplitMapRegion, selectedIds: string[]): string[] {
  const chosen = new Set(selectedIds);
  return SUB_ROUTE_PRESETS[region]
    .map((item) => item.id)
    .filter((id) => chosen.has(id));
}

export function formatCompositeRouteId(ids: string[]): string {
  return ids.filter(Boolean).join(",");
}

export function splitRouteRegionFromId(routeId: string | null | undefined): SplitMapRegion | null {
  if (!routeId) return null;
  const first = routeId.split(",")[0]?.trim() ?? "";
  if (first.startsWith("hzr_fls_")) return "fls";
  if (first.startsWith("hzr_xysg_")) return "xysg";
  return null;
}

export function countRouteWaypoints(route: Pick<AutomationRoute, "waypoints" | "segments"> | null | undefined): number {
  if (!route) return 0;
  if (route.segments && route.segments.length > 0) {
    return route.segments.reduce((sum, seg) => sum + seg.waypoints.length, 0);
  }
  return route.waypoints.length;
}
