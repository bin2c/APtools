import type { RegionId } from "@/types/map";

export interface KiboSpawnPoint {
  region: RegionId;
  x: number;
  y: number;
}

export interface KiboCatalogItem {
  id: string;
  name: string;
  codexNo?: string;
  partnerRole?: string;
  elements: string[];
  isBoss: boolean;
  conditions: string[];
  regions: RegionId[];
  spawnCount: number;
  spawns: KiboSpawnPoint[];
  maxStarLevel: number;
  wikiImage?: string;
  wikiUrl?: string;
}

export interface KiboCatalogFile {
  version: number;
  updatedAt: string;
  totalSpecies: number;
  items: KiboCatalogItem[];
}

export const DEFAULT_SKILL_CAST_TARGET = 50;
export const DEFAULT_STAR_BOND_TARGET = 5;

export interface KiboProgressEntry {
  kiboId: string;
  skillCasts: number;
  targetCasts: number;
  shinyOwned: boolean;
  pinned: boolean;
  codexNo?: string;
  name?: string;
  rankLabel?: string;
  unlocked?: boolean;
  skillMissionTarget?: number;
  starBondCount?: number;
  starBondTarget?: number;
  levelCurrent?: number;
  levelTarget?: number;
  potentialCount?: number;
  potentialTarget?: number;
  potentialRank?: string;
  updatedAt: string;
}

export interface KiboCodexScanStatus {
  running: boolean;
  state: string;
  scanned: number;
  message: string;
}

export interface MapKiboHighlight {
  kiboId: string;
  name: string;
  elements: string[];
  primaryRegion: RegionId;
  spawns: KiboSpawnPoint[];
  /** Custom icon URL (used by 万物图鉴 collectibles; falls back to /kibo-assets/icons/{kiboId}.png) */
  iconSrc?: string;
  /** Custom accent color for ring/dot on the map */
  color?: string;
  kind?: "kibo" | "encyclopedia";
  subtitle?: string;
}

export const ALL_ELEMENTS = ["木", "火", "水", "光", "暗", "风", "冰", "地", "雷"] as const;

export const ELEMENT_COLORS: Record<string, { bg: string; fg: string }> = {
  木: { bg: "rgba(52, 211, 153, 0.16)", fg: "#34D399" },
  火: { bg: "rgba(248, 113, 113, 0.16)", fg: "#F87171" },
  水: { bg: "rgba(56, 189, 248, 0.16)", fg: "#38BDF8" },
  光: { bg: "rgba(245, 196, 81, 0.18)", fg: "#F5C451" },
  暗: { bg: "rgba(167, 139, 250, 0.18)", fg: "#C084FC" },
  风: { bg: "rgba(94, 234, 212, 0.16)", fg: "#5EEAD4" },
  冰: { bg: "rgba(147, 197, 253, 0.18)", fg: "#93C5FD" },
  地: { bg: "rgba(217, 119, 6, 0.18)", fg: "#FBBF24" },
  雷: { bg: "rgba(192, 132, 252, 0.18)", fg: "#E879F9" },
};
