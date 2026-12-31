export type RegionId = "xysg" | "fls" | "xll";

export const MAP_SIZE = 8192;
export const TILE_GRID_COUNT = 8; // 8x8 tiles across 8192 => 1024 map px per tile
export const TILE_MAP_SPAN = MAP_SIZE / TILE_GRID_COUNT;

export const REGION_LABELS: Record<RegionId, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯城邦",
  xll: "夏露露村",
};

/** Calibrated metres per pixel in 8192x8192 canvas space. */
export const MAP_SCALE: Record<RegionId, number> = {
  xysg: 0.25634765625,
  fls: 0.30517578125,
  xll: 0.1708984375,
};

export const ROUTE_PALETTE = [
  "#FF5A5F",
  "#F2C46D",
  "#38D9F5",
  "#AD8BFF",
  "#7CFC8A",
  "#FFFFFF",
] as const;

export interface TeleportBeacon {
  name: string;
  category?: string;
  x: number;
  y: number;
}

export interface TeleportsFile {
  version: number;
  canvas_size: number;
  regions: Record<RegionId, TeleportBeacon[]>;
}

export interface RouteEndpointInfo {
  /** Short badge label, e.g. "1起" or "1终" */
  badge?: string;
  /** Semantic endpoint kind */
  kind?: "teleport" | "camp" | "kibo";
  /** Human-readable landmark / beacon / Kibo name */
  label?: string;
  /** Optional relative icon asset path, e.g. "/kibo-assets/icons/500213.png" */
  iconSrc?: string;
}

export interface RouteNoteMarker {
  x: number;
  y: number;
  text: string;
  iconSrc?: string;
  iconX?: number;
  iconY?: number;
}

export interface RouteLine {
  id: string;
  color: string;
  points: [number, number][];
  recorded?: boolean;
  startInfo?: RouteEndpointInfo;
  endInfo?: RouteEndpointInfo;
  notes?: RouteNoteMarker[];
}

export interface PresetOverlay {
  id: string;
  name: string;
  png: string;
}

export interface PresetMapImage {
  src: string;
  crop: [number, number, number, number];
  bounds: [number, number, number, number];
}

export interface PresetDefinition {
  region: RegionId;
  drawings: RouteLine[];
  overlays?: PresetOverlay[];
  mapImage?: PresetMapImage;
}

export interface ScanRoutesFile {
  version: number;
  drawings: Partial<Record<RegionId, RouteLine[]>>;
  presets: Record<string, PresetDefinition>;
}

export interface CustomRouteMap {
  id: string;
  name: string;
  region: RegionId;
  routes: RouteLine[];
  updatedAt: string;
}

export interface CoverageStroke {
  x: number;
  y: number;
  radiusM: number;
}

export interface MapCoverageData {
  region: RegionId;
  gameDay: string;
  mountRadius: number;
  strokes: CoverageStroke[];
}

export interface MinimapCircleInfo {
  cxNorm: number;
  cyNorm: number;
  rNormX: number;
  rNormY: number;
  worldRadius: number;
}

export interface BigMapViewInfo {
  open: boolean;
  region?: RegionId | null;
  centerX?: number | null;
  centerY?: number | null;
  worldSpanX?: number | null;
  worldSpanY?: number | null;
  inliers?: number | null;
}

export interface LivePositionSnapshot {
  running: boolean;
  state: string;
  message: string;
  captureMode: string;
  region: RegionId | null;
  x: number | null;
  y: number | null;
  heading: number | null;
  confidence: number | null;
  sampledAt: number | null;
  minimap?: MinimapCircleInfo | null;
  bigMap?: BigMapViewInfo | null;
}

export interface KiboSpawnMarker {
  x: number;
  y: number;
  kiboId: string;
  iconSrc?: string;
  color?: string;
  label?: string;
}

export interface MapOverlayPayload {
  radarEnabled?: boolean;
  discoveryKeys?: { stars: string; eggs: string };
  discoveries?: Array<{ id: number; region: string; x: number; y: number; egg: boolean; slot: number; done: boolean }>;
  region: RegionId;
  sourceLabel: string;
  routes: RouteLine[];
  routesByRegion?: Partial<Record<RegionId, RouteLine[]>>;
  showWaypointNumbers?: boolean;
  showCoverage?: boolean;
  coverageStrokes?: CoverageStroke[];
  kiboSpawnsByRegion?: Partial<Record<RegionId, KiboSpawnMarker[]>>;
}

export interface MapOverlayState {
  enabled: boolean;
  data: MapOverlayPayload | Record<string, never>;
}

export interface ExportMapResult {
  pngPath: string;
  jsonPath: string | null;
  exportDir: string;
}

export type MapSourceKind = "base" | "builtin_scan" | "builtin_preset" | "custom";

export interface MapSourceDescriptor {
  id: string;
  label: string;
  region: RegionId;
  kind: MapSourceKind;
  presetKey?: string;
  customMapId?: string;
}
