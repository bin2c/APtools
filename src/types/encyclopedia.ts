import type { RegionId } from "./map";

export type EncyclopediaGroupId =
  | "collect"
  | "treasure"
  | "facility";

export interface EncyclopediaItem {
  id: string;
  name: string;
  group: EncyclopediaGroupId;
  subCategory: string;
  rawCategory: string;
  subtitle: string;
  summary: string;
  wikiUrl: string;
  icon: string;
  color: string;
  totalPoints: number;
  regions: Partial<Record<RegionId, [number, number][]>>;
}

export interface EncyclopediaCatalogFile {
  version: number;
  generatedAt: string;
  source: string;
  totalEntries: number;
  totalPoints: number;
  items: EncyclopediaItem[];
}
