import { useEffect, useState } from "react";
import type { AutomationRegion } from "@/types/automation";
import { MAP_SCALE } from "@/types/map";

export interface TeleportBeaconOption {
  id: string;
  number: number;
  name: string;
  label: string;
  region: AutomationRegion;
  x: number;
  y: number;
  spawnX?: number;
  spawnY?: number;
  category?: "node" | "boss";
}

export interface NearestTeleportMatch {
  beacon: TeleportBeaconOption;
  distanceCanvas: number;
  distanceMeters: number;
  bearingDeg: number;
  directionLabel: string;
  landingX: number;
  landingY: number;
}

type CatalogMap = Record<AutomationRegion, TeleportBeaconOption[]>;

/** Direct-teleport Boss & Mythical Beast map-avatar anchors (icon x/y + landing spawnX/spawnY in 8192 canvas). */
const BOSS_TELEPORT_ANCHORS: Record<
  AutomationRegion,
  Array<{ id: string; name: string; x: number; y: number; spawnX: number; spawnY: number }>
> = {
  xysg: [
    { id: "1001004", name: "森彩灵蝶", x: 2876.9, y: 3271.6, spawnX: 2877.5, spawnY: 3546.2 },
    { id: "1001005", name: "怯影之翼", x: 1322.4, y: 3159.8, spawnX: 1298.0, spawnY: 3360.1 },
    { id: "1001001", name: "巨刺凶鸟", x: 4861.4, y: 3266.7, spawnX: 5102.8, spawnY: 3331.3 },
    { id: "1001002", name: "铁鬃霸主", x: 3451.9, y: 5198.2, spawnX: 3422.4, spawnY: 5359.8 },
    { id: "1001003", name: "角斗蜥", x: 4413.1, y: 5788.0, spawnX: 4321.3, spawnY: 5729.1 },
  ],
  fls: [
    { id: "1011001", name: "雷冠牦", x: 5343.4, y: 832.7, spawnX: 5284.2, spawnY: 965.5 },
    { id: "1011004", name: "炎鬃霸主", x: 3937.7, y: 5684.9, spawnX: 3858.1, spawnY: 5784.7 },
    { id: "1011002", name: "幻域兽·柯瑞夏", x: 3268.3, y: 4636.4, spawnX: 3277.1, spawnY: 4552.1 },
    { id: "1011003", name: "幻域兽·阿玛尔蒂亚", x: 6534.6, y: 1423.8, spawnX: 6371.5, spawnY: 1526.1 },
  ],
  xll: [],
};

function bossOptionsFor(region: AutomationRegion, startNum = 1): TeleportBeaconOption[] {
  return (BOSS_TELEPORT_ANCHORS[region] ?? []).map((b, idx) => ({
    id: b.id,
    number: startNum + idx,
    name: b.name,
    label: `Boss头像直传 · ${b.name} (${b.id})`,
    region,
    x: b.x,
    y: b.y,
    spawnX: b.spawnX,
    spawnY: b.spawnY,
    category: "boss",
  }));
}

const FALLBACK_CATALOG: CatalogMap = {
  xysg: bossOptionsFor("xysg"),
  fls: bossOptionsFor("fls"),
  xll: bossOptionsFor("xll"),
};

let cachedCatalog: CatalogMap | null = null;
let inflight: Promise<CatalogMap> | null = null;

export async function loadTeleportCatalog(): Promise<CatalogMap> {
  if (cachedCatalog) return cachedCatalog;
  if (inflight) return inflight;
  inflight = fetch("/map-assets/teleports.json")
    .then((res) => (res.ok ? res.json() : null))
    .then((raw) => {
      const next: CatalogMap = { xysg: [], fls: [], xll: [] };
      const regions = (raw && typeof raw === "object" ? (raw as Record<string, unknown>).regions : null) as
        | Record<string, Array<{ name?: string; x?: number; y?: number; spawnX?: number; spawnY?: number; id?: string }>>
        | null;
      (["xysg", "fls", "xll"] as AutomationRegion[]).forEach((region) => {
        const items = regions && Array.isArray(regions[region]) ? regions[region] : [];
        const nodes: TeleportBeaconOption[] = items.map((item, idx) => {
          const num = idx + 1;
          const id = item.id || `tp_${region}_${String(num).padStart(2, "0")}`;
          const name = String(item.name || `传送点 ${num}`);
          const x = Number(item.x ?? 0);
          const y = Number(item.y ?? 0);
          return {
            id,
            number: num,
            name,
            label: `${num}号 · ${name}`,
            region,
            x,
            y,
            spawnX: typeof item.spawnX === "number" ? item.spawnX : x,
            spawnY: typeof item.spawnY === "number" ? item.spawnY : y,
            category: "node",
          };
        });
        const existingIds = new Set(nodes.map((n) => n.id));
        const bosses = bossOptionsFor(region, nodes.length + 1).filter((b) => !existingIds.has(b.id));
        next[region] = [...bosses, ...nodes];
      });
      cachedCatalog = next;
      return next;
    })
    .catch(() => FALLBACK_CATALOG);
  return inflight;
}

export function useTeleportCatalog(): CatalogMap {
  const [catalog, setCatalog] = useState<CatalogMap>(cachedCatalog ?? FALLBACK_CATALOG);
  useEffect(() => {
    let alive = true;
    void loadTeleportCatalog().then((data) => {
      if (alive) setCatalog(data);
    });
    return () => {
      alive = false;
    };
  }, []);
  return catalog;
}

export function findBeaconLabel(catalog: CatalogMap, region: AutomationRegion, beaconId: string | null | undefined): string {
  if (!beaconId) return "";
  const hit = (catalog[region] ?? []).find((b) => b.id === beaconId);
  return hit ? hit.label : beaconId;
}

const COMPASS_8 = ["正东", "东南", "正南", "西南", "正西", "西北", "正北", "东北"] as const;

export function formatCompassDirection(dx: number, dy: number): string {
  if (Math.hypot(dx, dy) < 1e-3) return "原地";
  // Canvas space: +x = East (0 deg), +y = South (90 deg)
  const deg = ((Math.atan2(dy, dx) * 180) / Math.PI + 360) % 360;
  const idx = Math.round(deg / 45) % 8;
  return COMPASS_8[idx];
}

/** Find the closest teleport anchor (including Boss direct-teleports) by actual landing coordinates. */
export function findNearestTeleport(
  catalog: CatalogMap,
  region: AutomationRegion,
  targetX: number,
  targetY: number,
): NearestTeleportMatch | null {
  const list = catalog[region] ?? [];
  if (list.length === 0 || !Number.isFinite(targetX) || !Number.isFinite(targetY)) {
    return null;
  }
  let best: TeleportBeaconOption | null = null;
  let bestDist = Infinity;
  let bestLx = 0;
  let bestLy = 0;
  for (const beacon of list) {
    const lx = typeof beacon.spawnX === "number" ? beacon.spawnX : beacon.x;
    const ly = typeof beacon.spawnY === "number" ? beacon.spawnY : beacon.y;
    const d = Math.hypot(targetX - lx, targetY - ly);
    if (d < bestDist) {
      bestDist = d;
      best = beacon;
      bestLx = lx;
      bestLy = ly;
    }
  }
  if (!best) return null;
  const dx = targetX - bestLx;
  const dy = targetY - bestLy;
  const scale = MAP_SCALE[region] ?? 0.25;
  return {
    beacon: best,
    distanceCanvas: bestDist,
    distanceMeters: Math.max(1, Math.round(bestDist * scale)),
    bearingDeg: ((Math.atan2(dy, dx) * 180) / Math.PI + 360) % 360,
    directionLabel: formatCompassDirection(dx, dy),
    landingX: bestLx,
    landingY: bestLy,
  };
}
