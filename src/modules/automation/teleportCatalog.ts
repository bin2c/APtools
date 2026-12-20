import { useEffect, useState } from "react";
import type { AutomationRegion } from "@/types/automation";

export interface TeleportBeaconOption {
  id: string;
  number: number;
  name: string;
  label: string;
  region: AutomationRegion;
  x: number;
  y: number;
}

type CatalogMap = Record<AutomationRegion, TeleportBeaconOption[]>;

const EMPTY_CATALOG: CatalogMap = { xysg: [], fls: [], xll: [] };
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
        | Record<string, Array<{ name?: string; x?: number; y?: number; id?: string }>>
        | null;
      if (regions) {
        (["xysg", "fls", "xll"] as AutomationRegion[]).forEach((region) => {
          const items = Array.isArray(regions[region]) ? regions[region] : [];
          next[region] = items.map((item, idx) => {
            const num = idx + 1;
            const id = item.id || `tp_${region}_${String(num).padStart(2, "0")}`;
            const name = String(item.name || `传送点 ${num}`);
            return {
              id,
              number: num,
              name,
              label: `${num}号 · ${name}`,
              region,
              x: Number(item.x ?? 0),
              y: Number(item.y ?? 0),
            };
          });
        });
      }
      cachedCatalog = next;
      return next;
    })
    .catch(() => EMPTY_CATALOG);
  return inflight;
}

export function useTeleportCatalog(): CatalogMap {
  const [catalog, setCatalog] = useState<CatalogMap>(cachedCatalog ?? EMPTY_CATALOG);
  useEffect(() => {
    if (cachedCatalog) {
      setCatalog(cachedCatalog);
      return;
    }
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
