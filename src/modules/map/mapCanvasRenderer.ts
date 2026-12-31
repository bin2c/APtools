import {
  MAP_SCALE,
  MAP_SIZE,
  TILE_GRID_COUNT,
  TILE_MAP_SPAN,
  type CoverageStroke,
  type KiboSpawnMarker,
  type LivePositionSnapshot,
  type PresetMapImage,
  type RegionId,
  type RouteLine,
  type TeleportBeacon,
} from "@/types/map";
import type { StarMapMarker } from "@/types/app";

export interface ViewportTransform {
  /** Map-space X coordinate centered in the canvas */
  cx: number;
  /** Map-space Y coordinate centered in the canvas */
  cy: number;
  /** Screen CSS pixels per 1 map pixel (in 8192 space) */
  scale: number;
}

export interface TileCache {
  overviews: Map<RegionId, HTMLImageElement>;
  tiles: Map<string, HTMLImageElement | "loading" | "missing">;
  overlays: Map<string, HTMLImageElement>;
  pointerSprite: HTMLImageElement | "loading" | "missing" | null;
  kiboIcons: Map<string, HTMLImageElement | "loading" | "missing">;
  eggMarkerIcon: HTMLImageElement | "loading" | "missing" | null;
  starMarkerIcon: HTMLImageElement | "loading" | "missing" | null;
}

export function createTileCache(): TileCache {
  return {
    overviews: new Map(),
    tiles: new Map(),
    overlays: new Map(),
    pointerSprite: null,
    kiboIcons: new Map(),
    starMarkerIcon: null,
    eggMarkerIcon: null,
  };
}

export function ensureStarMarkerIcon(cache: TileCache, onLoad: () => void, egg = false): HTMLImageElement | null {
  const key = egg ? "eggMarkerIcon" : "starMarkerIcon";
  const existing = cache[key];
  if (existing === "loading" || existing === "missing") return null;
  if (existing) return existing.complete && existing.naturalWidth > 0 ? existing : null;
  cache[key] = "loading";
  const img = new Image();
  img.decoding = "async";
  img.onload = () => {
    cache[key] = img;
    onLoad();
  };
  img.onerror = () => {
    cache[key] = "missing";
  };
  img.src = egg ? "/icons/egg-marker.png" : "/icons/starcolor-marker.png";
  return null;
}

function drawStarMapMarker(
  ctx: CanvasRenderingContext2D,
  cache: TileCache,
  onLoad: () => void,
  sx: number,
  sy: number,
  highlighted: boolean,
  isCaught = false,
  historicalLabel: string | null = null,
): void {
  const isHistorical = Boolean(historicalLabel);
  const radius = highlighted ? 23 : isHistorical ? 16 : 19;
  const halo = ctx.createRadialGradient(sx, sy, 2, sx, sy, radius * 2.1);
  if (isCaught) {
    halo.addColorStop(0, "rgba(74, 222, 128, 0.55)");
    halo.addColorStop(0.5, "rgba(16, 185, 129, 0.25)");
    halo.addColorStop(1, "rgba(16, 185, 129, 0)");
  } else if (isHistorical) {
    halo.addColorStop(0, "rgba(148, 163, 184, 0.42)");
    halo.addColorStop(0.5, "rgba(100, 116, 139, 0.18)");
    halo.addColorStop(1, "rgba(100, 116, 139, 0)");
  } else {
    halo.addColorStop(0, "rgba(255, 224, 130, 0.72)");
    halo.addColorStop(0.45, "rgba(183, 132, 255, 0.42)");
    halo.addColorStop(1, "rgba(183, 132, 255, 0)");
  }
  ctx.save();
  if (isHistorical && !highlighted) {
    ctx.globalAlpha = 0.74;
  }
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(sx, sy, radius * 2.1, 0, Math.PI * 2);
  ctx.fill();

  ctx.beginPath();
  ctx.arc(sx, sy, radius + 5, 0, Math.PI * 2);
  ctx.strokeStyle = isCaught
    ? "rgba(74, 222, 128, 0.85)"
    : isHistorical
      ? "rgba(148, 163, 184, 0.78)"
      : "rgba(196, 164, 255, 0.9)";
  ctx.lineWidth = highlighted ? 3 : 2;
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(sx, sy, radius + 1, 0, Math.PI * 2);
  ctx.fillStyle = isCaught
    ? "rgba(16, 44, 30, 0.92)"
    : isHistorical
      ? "rgba(30, 41, 59, 0.92)"
      : "rgba(38, 22, 68, 0.94)";
  ctx.fill();
  ctx.strokeStyle = isCaught
    ? "#4ADE80"
    : highlighted
      ? "#FFF3B0"
      : isHistorical
        ? "#94A3B8"
        : "#F5C451";
  ctx.lineWidth = highlighted ? 3.4 : 2.4;
  ctx.stroke();

  const icon = ensureStarMarkerIcon(cache, onLoad);
  if (icon) {
    ctx.save();
    if (isCaught) ctx.globalAlpha = 0.45;
    ctx.drawImage(icon, sx - radius, sy - radius, radius * 2, radius * 2);
    ctx.restore();
  } else {
    ctx.save();
    if (isCaught) ctx.globalAlpha = 0.45;
    ctx.translate(sx, sy);
    ctx.beginPath();
    for (let i = 0; i < 10; i += 1) {
      const r = i % 2 === 0 ? radius - 3 : (radius - 3) * 0.44;
      const angle = -Math.PI / 2 + (i * Math.PI) / 5;
      const px = Math.cos(angle) * r;
      const py = Math.sin(angle) * r;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.fillStyle = "#FFE08A";
    ctx.fill();
    ctx.restore();
  }
  if (isCaught) {
    ctx.save();
    ctx.beginPath();
    ctx.arc(sx, sy, radius, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(16, 185, 129, 0.28)";
    ctx.fill();
    const r = radius * 0.68;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(sx - r * 0.85, sy + r * 0.05);
    ctx.lineTo(sx - r * 0.15, sy + r * 0.78);
    ctx.lineTo(sx + r * 0.95, sy - r * 0.68);
    ctx.strokeStyle = "#052E16";
    ctx.lineWidth = Math.max(5.5, radius * 0.36);
    ctx.stroke();
    ctx.strokeStyle = "#4ADE80";
    ctx.lineWidth = Math.max(3.2, radius * 0.22);
    ctx.stroke();
    ctx.restore();
  }
  if (historicalLabel) {
    ctx.save();
    ctx.globalAlpha = 1;
    ctx.font = "600 10px 'Segoe UI', 'Microsoft YaHei', sans-serif";
    const textW = ctx.measureText(historicalLabel).width;
    const pillW = textW + 8;
    const pillH = 14;
    const px = sx - pillW / 2;
    const py = sy + radius + 5;
    ctx.fillStyle = "rgba(15, 23, 42, 0.92)";
    ctx.beginPath();
    ctx.roundRect(px, py, pillW, pillH, 4);
    ctx.fill();
    ctx.strokeStyle = "rgba(148, 163, 184, 0.7)";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = "#CBD5E1";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(historicalLabel, sx, py + pillH / 2 + 0.5);
    ctx.restore();
  }
  ctx.restore();
}

function ensureKiboIcon(
  cache: TileCache,
  kiboId: string,
  onLoad: () => void,
  iconSrc?: string,
): HTMLImageElement | null {
  const src = iconSrc ?? (kiboId.startsWith("encyc:") ? "" : `/kibo-assets/icons/${kiboId}.png`);
  if (!src) return null;
  const cacheKey = iconSrc ? `src:${src}` : kiboId;
  const existing = cache.kiboIcons.get(cacheKey);
  if (existing === "loading" || existing === "missing") return null;
  if (existing) {
    return existing.complete && existing.naturalWidth > 0 ? existing : null;
  }
  cache.kiboIcons.set(cacheKey, "loading");
  const img = new Image();
  img.decoding = "async";
  img.onload = () => {
    cache.kiboIcons.set(cacheKey, img);
    onLoad();
  };
  img.onerror = () => {
    cache.kiboIcons.set(cacheKey, "missing");
  };
  img.src = src;
  return null;
}

export function drawKiboSpawnMarker(
  ctx: CanvasRenderingContext2D,
  cache: TileCache,
  kiboId: string,
  sx: number,
  sy: number,
  onAssetReady: () => void,
  iconSize = 26,
  iconSrc?: string,
  accentColor?: string,
): void {
  const radius = iconSize / 2;
  const ringColor = accentColor || "#F5C451";
  const icon = ensureKiboIcon(cache, kiboId, onAssetReady, iconSrc);

  ctx.save();
  // 外圈柔光，避免图标压在底图上看不清
  ctx.beginPath();
  ctx.arc(sx, sy, radius + 4, 0, Math.PI * 2);
  ctx.fillStyle = accentColor ? `${accentColor}38` : "rgba(245, 196, 81, 0.22)";
  ctx.fill();

  ctx.beginPath();
  ctx.arc(sx, sy, radius + 1, 0, Math.PI * 2);
  ctx.fillStyle = "rgba(10, 15, 24, 0.92)";
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = ringColor;
  ctx.stroke();

  if (icon) {
    ctx.save();
    ctx.beginPath();
    ctx.arc(sx, sy, radius - 1, 0, Math.PI * 2);
    ctx.clip();
    ctx.drawImage(icon, sx - radius, sy - radius, iconSize, iconSize);
    ctx.restore();
  } else {
    // 图标还没加载完 / 无单独贴图时画高对比菱形/圆点
    ctx.beginPath();
    ctx.arc(sx, sy, Math.max(4.5, radius * 0.42), 0, Math.PI * 2);
    ctx.fillStyle = ringColor;
    ctx.fill();
  }
  ctx.restore();
}

function ensurePointerSprite(cache: TileCache, onLoad: () => void): HTMLImageElement | null {
  if (cache.pointerSprite === "loading" || cache.pointerSprite === "missing") return null;
  if (cache.pointerSprite) {
    return cache.pointerSprite.complete && cache.pointerSprite.naturalWidth > 0
      ? cache.pointerSprite
      : null;
  }
  cache.pointerSprite = "loading";
  const img = new Image();
  img.decoding = "async";
  img.onload = () => {
    cache.pointerSprite = img;
    onLoad();
  };
  img.onerror = () => {
    cache.pointerSprite = "missing";
  };
  img.src = "/map-assets/player-pointer.png";
  return null;
}

export function mapToScreen(
  mx: number,
  my: number,
  vp: ViewportTransform,
  width: number,
  height: number,
): [number, number] {
  return [(mx - vp.cx) * vp.scale + width / 2, (my - vp.cy) * vp.scale + height / 2];
}

// Fan out simultaneous discoveries in screen pixels without altering stored map coordinates.
export function markerToScreen(marker: StarMapMarker, vp: ViewportTransform, width: number, height: number): [number, number] {
  const [x, y] = mapToScreen(marker.x, marker.y, vp, width, height);
  if (!marker.routeId.startsWith("egg:")) return [x, y];
  const slot = Number(/^egg:([2-9]):/.exec(marker.routeId)?.[1] ?? 1);
  return [x + (slot % 2 ? -1 : 1) * 21, y - 40 - Math.floor((slot - 1) / 2) * 44];
}

export function screenToMap(
  sx: number,
  sy: number,
  vp: ViewportTransform,
  width: number,
  height: number,
): [number, number] {
  return [(sx - width / 2) / vp.scale + vp.cx, (sy - height / 2) / vp.scale + vp.cy];
}

export function ensureOverviewImage(
  cache: TileCache,
  region: RegionId,
  onLoad: () => void,
): HTMLImageElement | null {
  const existing = cache.overviews.get(region);
  if (existing) return existing.complete && existing.naturalWidth > 0 ? existing : null;

  const img = new Image();
  img.decoding = "async";
  img.onload = onLoad;
  img.src = `/map-assets/overview/${region}.webp`;
  cache.overviews.set(region, img);
  return null;
}

export function ensureOverlayImage(
  cache: TileCache,
  id: string,
  src: string,
  onLoad: () => void,
): HTMLImageElement | null {
  const existing = cache.overlays.get(id);
  if (existing) return existing.complete && existing.naturalWidth > 0 ? existing : null;

  const img = new Image();
  img.decoding = "async";
  img.onload = onLoad;
  img.src = src;
  cache.overlays.set(id, img);
  return null;
}

function overlayPngSource(png: string): string {
  return png.startsWith("data:") ? png : `data:image/png;base64,${png}`;
}

function drawPresetMapImage(
  ctx: CanvasRenderingContext2D,
  img: HTMLImageElement,
  preset: PresetMapImage,
  mapLeft: number,
  mapTop: number,
  scale: number,
) {
  const [x, y, width, height] = preset.bounds;
  ctx.save();
  ctx.beginPath();
  ctx.rect(mapLeft, mapTop, MAP_SIZE * scale, MAP_SIZE * scale);
  ctx.clip();
  ctx.drawImage(img, ...preset.crop, mapLeft + x * scale, mapTop + y * scale, width * scale, height * scale);
  ctx.restore();
}

export function getTileImage(
  cache: TileCache,
  region: RegionId,
  tx: number,
  ty: number,
  onLoad: () => void,
): HTMLImageElement | null {
  const key = `${region}:${tx}_${ty}`;
  const entry = cache.tiles.get(key);
  if (entry === "missing" || entry === "loading") return null;
  if (entry) return entry.complete && entry.naturalWidth > 0 ? entry : null;

  cache.tiles.set(key, "loading");
  const img = new Image();
  img.decoding = "async";
  img.onload = () => {
    cache.tiles.set(key, img);
    onLoad();
  };
  img.onerror = () => {
    cache.tiles.set(key, "missing");
  };
  img.src = `/map-assets/tiles/${region}/${tx}_${ty}.webp`;
  return null;
}

export interface RenderSceneParams {
  ctx: CanvasRenderingContext2D;
  width: number;
  height: number;
  region: RegionId;
  vp: ViewportTransform;
  cache: TileCache;
  onAssetReady: () => void;
  teleports: TeleportBeacon[];
  showTeleports: boolean;
  hoveredBeaconName: string | null;
  presetRoutes: RouteLine[];
  showPresetRoutes: boolean;
  presetOverlays: Array<{ id: string; png: string }>;
  presetMapImage?: PresetMapImage;
  customRoutes: RouteLine[];
  activeDraftStroke: RouteLine | null;
  routeWidth: number;
  showBadges: boolean;
  showCoverage: boolean;
  coverageStrokes: CoverageStroke[];
  livePos: LivePositionSnapshot | null;
  highlightedSpawns: KiboSpawnMarker[];
  coverageBuffer: HTMLCanvasElement;
  starMarkers: StarMapMarker[];
  showStarMarkers: boolean;
  hoveredStarMarkerId?: number | null;
  pickedEggIds?: ReadonlySet<number>;
  caughtStarIds?: ReadonlySet<number>;
  todayGameDay?: string;

}

function drawCampIcon(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  r: number,
  accent: string,
) {
  ctx.save();
  ctx.translate(x, y);
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, Math.PI * 2);
  ctx.fillStyle = "#141A24";
  ctx.fill();
  ctx.lineWidth = Math.max(1.8, r * 0.14);
  ctx.strokeStyle = accent;
  ctx.stroke();

  // Crisp vector house / camp silhouette
  const s = r * 0.56;
  ctx.beginPath();
  ctx.moveTo(0, -s * 0.95);
  ctx.lineTo(s, -s * 0.05);
  ctx.lineTo(s * 0.72, -s * 0.05);
  ctx.lineTo(s * 0.72, s * 0.85);
  ctx.lineTo(-s * 0.72, s * 0.85);
  ctx.lineTo(-s * 0.72, -s * 0.05);
  ctx.lineTo(-s, -s * 0.05);
  ctx.closePath();
  ctx.fillStyle = "#FDE68A";
  ctx.fill();

  ctx.fillStyle = "#141A24";
  ctx.fillRect(-s * 0.22, s * 0.18, s * 0.44, s * 0.67);
  ctx.restore();
}

function drawTeleportHighlightIcon(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  r: number,
  accent: string,
) {
  ctx.save();
  ctx.translate(x, y);
  ctx.beginPath();
  ctx.arc(0, 0, r * 1.05, 0, Math.PI * 2);
  ctx.fillStyle = "rgba(15, 23, 42, 0.92)";
  ctx.fill();
  ctx.lineWidth = Math.max(1.8, r * 0.15);
  ctx.strokeStyle = accent;
  ctx.stroke();

  const d = r * 0.72;
  ctx.beginPath();
  ctx.moveTo(0, -d);
  ctx.lineTo(d * 0.72, 0);
  ctx.lineTo(0, d);
  ctx.lineTo(-d * 0.72, 0);
  ctx.closePath();
  ctx.fillStyle = "#38BDF8";
  ctx.fill();
  ctx.lineWidth = Math.max(1.2, r * 0.1);
  ctx.strokeStyle = "#E0F2FE";
  ctx.stroke();
  ctx.restore();
}

function drawKiboPortraitIcon(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  r: number,
  accent: string,
  img: HTMLImageElement | null,
) {
  ctx.save();
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fillStyle = "#101826";
  ctx.fill();

  if (img && img.complete && img.naturalWidth > 0) {
    ctx.save();
    ctx.beginPath();
    ctx.arc(x, y, r - 1.5, 0, Math.PI * 2);
    ctx.clip();
    ctx.drawImage(img, x - r, y - r, r * 2, r * 2);
    ctx.restore();
  }

  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.lineWidth = Math.max(2, r * 0.15);
  ctx.strokeStyle = "#080D16";
  ctx.stroke();

  ctx.beginPath();
  ctx.arc(x, y, r - Math.max(1, r * 0.07), 0, Math.PI * 2);
  ctx.lineWidth = Math.max(1.6, r * 0.11);
  ctx.strokeStyle = accent;
  ctx.stroke();
  ctx.restore();
}

function drawEndpointTag(
  ctx: CanvasRenderingContext2D,
  sx: number,
  sy: number,
  mapX: number,
  mapY: number,
  isStart: boolean,
  badgeText: string,
  accent: string,
  info: RouteLine["startInfo"],
  uiScale: number,
  showDetailText: boolean,
  iconImg: HTMLImageElement | null,
) {
  const iconR = Math.round((info?.kind === "kibo" ? 15 : 11) * uiScale);
  const iconOffsetY = isStart ? -iconR * 0.2 : -iconR * 0.2;
  const iconX = sx;
  const iconY = sy + iconOffsetY;

  if (info?.kind === "kibo") {
    drawKiboPortraitIcon(ctx, iconX, iconY, iconR, accent, iconImg);
  } else if (info?.kind === "camp") {
    drawCampIcon(ctx, iconX, iconY, iconR, accent);
  } else if (info?.kind === "teleport") {
    drawTeleportHighlightIcon(ctx, iconX, iconY, iconR, accent);
  } else {
    ctx.save();
    ctx.beginPath();
    ctx.arc(sx, sy, Math.round(6 * uiScale), 0, Math.PI * 2);
    ctx.fillStyle = isStart ? accent : "#0C1512";
    ctx.fill();
    ctx.lineWidth = Math.max(1.8, 2 * uiScale);
    ctx.strokeStyle = isStart ? "#0C1512" : accent;
    ctx.stroke();
    ctx.restore();
  }

  // Pill label above (start) or below (end) icon
  const coordStr = `(${Math.round(mapX)}, ${Math.round(mapY)})`;
  const detailText =
    showDetailText && info?.label ? `${info.label} ${coordStr}` : coordStr;

  ctx.save();
  const badgeFontPx = Math.round(11.5 * uiScale);
  const detailFontPx = Math.round(10 * uiScale);
  ctx.font = `700 ${badgeFontPx}px "Segoe UI", "Microsoft YaHei", sans-serif`;
  const badgeW = ctx.measureText(badgeText).width + Math.round(11 * uiScale);
  const badgeH = Math.round(19 * uiScale);

  ctx.font = `600 ${detailFontPx}px "Segoe UI", "Microsoft YaHei", sans-serif`;
  const detailW = ctx.measureText(detailText).width + Math.round(10 * uiScale);
  const detailH = Math.round(16 * uiScale);

  const gapY = Math.round(5 * uiScale);
  const pillCenterX = sx;
  const badgeY = isStart
    ? iconY - iconR - gapY - badgeH
    : iconY + iconR + gapY;
  const detailY = isStart
    ? badgeY - detailH - Math.round(2 * uiScale)
    : badgeY + badgeH + Math.round(2 * uiScale);

  // Leader tick
  ctx.beginPath();
  ctx.moveTo(sx, isStart ? iconY - iconR : iconY + iconR);
  ctx.lineTo(sx, isStart ? badgeY + badgeH : badgeY);
  ctx.strokeStyle = accent;
  ctx.lineWidth = Math.max(1.5, 1.8 * uiScale);
  ctx.stroke();

  // Start / End badge pill
  const bx = pillCenterX - badgeW / 2;
  ctx.beginPath();
  ctx.roundRect(bx, badgeY, badgeW, badgeH, Math.round(5 * uiScale));
  ctx.fillStyle = isStart ? accent : "rgba(12, 19, 30, 0.94)";
  ctx.fill();
  ctx.lineWidth = Math.max(1.5, 1.6 * uiScale);
  ctx.strokeStyle = isStart ? "#0B111C" : accent;
  ctx.stroke();

  ctx.font = `700 ${badgeFontPx}px "Segoe UI", "Microsoft YaHei", sans-serif`;
  ctx.fillStyle = isStart ? "#0B111C" : "#F8FAFC";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(badgeText, pillCenterX, badgeY + badgeH / 2 + 0.5);

  // Coordinate (+ landmark/Kibo name) pill
  const dx = pillCenterX - detailW / 2;
  ctx.beginPath();
  ctx.roundRect(dx, detailY, detailW, detailH, Math.round(4 * uiScale));
  ctx.fillStyle = "rgba(8, 13, 22, 0.86)";
  ctx.fill();
  ctx.lineWidth = Math.max(1, 1.1 * uiScale);
  ctx.strokeStyle = "rgba(255, 255, 255, 0.22)";
  ctx.stroke();

  ctx.font = `600 ${detailFontPx}px "Segoe UI", "Microsoft YaHei", sans-serif`;
  ctx.fillStyle = "#E2E8F0";
  ctx.fillText(detailText, pillCenterX, detailY + detailH / 2 + 0.5);
  ctx.restore();
}

function drawRouteList(
  ctx: CanvasRenderingContext2D,
  routes: RouteLine[],
  vp: ViewportTransform,
  width: number,
  height: number,
  routeWidth: number,
  showBadges: boolean,
  badgeStartIndex: number,
  options?: {
    cache?: TileCache;
    onAssetReady?: () => void;
    preloadedIcons?: Map<string, HTMLImageElement>;
    uiScale?: number;
  },
): number {
  let badgeNum = badgeStartIndex;
  const strokePx = Math.max(2, routeWidth);
  const uiScale = options?.uiScale ?? 1;
  const resolveIcon = (src?: string): HTMLImageElement | null => {
    if (!src) return null;
    if (options?.preloadedIcons) return options.preloadedIcons.get(src) ?? null;
    if (options?.cache && options?.onAssetReady) {
      return ensureOverlayImage(options.cache, `icon:${src}`, src, options.onAssetReady);
    }
    return null;
  };
  const showDetailText = uiScale > 1.1 || vp.scale >= 0.14;

  for (const route of routes) {
    if (route.points.length < 2) continue;

    // Dark outer casing for high contrast over bright terrain
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    ctx.beginPath();
    route.points.forEach(([mx, my], idx) => {
      const [sx, sy] = mapToScreen(mx, my, vp, width, height);
      if (idx === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    });
    ctx.strokeStyle = "rgba(8, 13, 22, 0.82)";
    ctx.lineWidth = strokePx + 3;
    ctx.stroke();

    ctx.strokeStyle = route.color;
    ctx.lineWidth = strokePx;
    ctx.stroke();

    // Directional arrowheads along longer segments
    ctx.fillStyle = route.color;
    ctx.strokeStyle = "rgba(8, 13, 22, 0.85)";
    ctx.lineWidth = 1.5;
    for (let i = 1; i < route.points.length; i++) {
      const [x1, y1] = mapToScreen(route.points[i - 1][0], route.points[i - 1][1], vp, width, height);
      const [x2, y2] = mapToScreen(route.points[i][0], route.points[i][1], vp, width, height);
      const segLen = Math.hypot(x2 - x1, y2 - y1);
      if (segLen < 42) continue;
      const mx = (x1 + x2) / 2;
      const my = (y1 + y2) / 2;
      const angle = Math.atan2(y2 - y1, x2 - x1);
      const arrowSize = Math.min(9 * uiScale, Math.max(5, strokePx * 1.9));

      ctx.save();
      ctx.translate(mx, my);
      ctx.rotate(angle);
      ctx.beginPath();
      ctx.moveTo(arrowSize * 0.65, 0);
      ctx.lineTo(-arrowSize * 0.55, -arrowSize * 0.48);
      ctx.lineTo(-arrowSize * 0.25, 0);
      ctx.lineTo(-arrowSize * 0.55, arrowSize * 0.48);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    }

    // Mid-route callout notes (e.g. 潮汐豹·从下方绕行入洞)
    if (showBadges && route.notes && route.notes.length > 0) {
      for (const note of route.notes) {
        const [nx, ny] = mapToScreen(note.x, note.y, vp, width, height);
        const fontPx = Math.round(10.5 * uiScale);
        ctx.save();
        ctx.font = `600 ${fontPx}px "Segoe UI", "Microsoft YaHei", sans-serif`;
        const tw = ctx.measureText(note.text).width + Math.round(12 * uiScale);
        const th = Math.round(19 * uiScale);
        const bx = nx - tw / 2;
        const by = ny + Math.round(10 * uiScale);

        ctx.beginPath();
        ctx.moveTo(nx, ny);
        ctx.lineTo(nx, by);
        ctx.strokeStyle = route.color;
        ctx.lineWidth = Math.max(1.3, 1.5 * uiScale);
        ctx.stroke();

        ctx.beginPath();
        ctx.roundRect(bx, by, tw, th, Math.round(5 * uiScale));
        ctx.fillStyle = "rgba(10, 16, 26, 0.9)";
        ctx.fill();
        ctx.strokeStyle = route.color;
        ctx.lineWidth = Math.max(1.2, 1.3 * uiScale);
        ctx.stroke();

        ctx.fillStyle = "#F8FAFC";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(note.text, nx, by + th / 2 + 0.5);
        ctx.restore();
      }
    }

    // Start & End markers
    if (showBadges) {
      const startPt = route.points[0];
      const endPt = route.points[route.points.length - 1];
      const [sx, sy] = mapToScreen(startPt[0], startPt[1], vp, width, height);
      const [ex, ey] = mapToScreen(endPt[0], endPt[1], vp, width, height);

      if (route.startInfo || route.endInfo) {
        drawEndpointTag(
          ctx,
          sx,
          sy,
          startPt[0],
          startPt[1],
          true,
          route.startInfo?.badge ?? `${badgeNum}起`,
          route.color,
          route.startInfo,
          uiScale,
          showDetailText,
          resolveIcon(route.startInfo?.iconSrc),
        );
        drawEndpointTag(
          ctx,
          ex,
          ey,
          endPt[0],
          endPt[1],
          false,
          route.endInfo?.badge ?? `${badgeNum}终`,
          route.color,
          route.endInfo,
          uiScale,
          showDetailText,
          resolveIcon(route.endInfo?.iconSrc),
        );
      } else {
        // Default compact start badge + subtle end target dot
        const r = Math.max(8, Math.min(13, strokePx * 2.2 + 2));
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fillStyle = "#0C1512";
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = "#FFFFFF";
        ctx.stroke();

        ctx.fillStyle = "#FFFFFF";
        ctx.font = `700 ${Math.round(r * 1.1)}px "Segoe UI", sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(badgeNum), sx, sy + 0.5);

        ctx.beginPath();
        ctx.arc(ex, ey, Math.max(4.5, r * 0.55), 0, Math.PI * 2);
        ctx.fillStyle = "#0C1512";
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = route.color;
        ctx.stroke();
      }
    }

    ctx.restore();
    badgeNum += 1;
  }

  return badgeNum;
}

export function renderMapScene(params: RenderSceneParams): void {
  const {
    ctx,
    width,
    height,
    region,
    vp,
    cache,
    onAssetReady,
    teleports,
    showTeleports,
    hoveredBeaconName,
    presetRoutes,
    showPresetRoutes,
    presetOverlays,
    presetMapImage,
    customRoutes,
    activeDraftStroke,
    routeWidth,
    showBadges,
    showCoverage,
    coverageStrokes,
    livePos,
    highlightedSpawns,
    coverageBuffer,
    starMarkers,
    showStarMarkers,
    hoveredStarMarkerId,
    pickedEggIds,
    caughtStarIds,
  } = params;

  // Background fill
  ctx.fillStyle = "#101622";
  ctx.fillRect(0, 0, width, height);

  // Layer 1A: Fast 1024 overview always underneath so panning/zooming never flashes black
  const [mapLeft, mapTop] = mapToScreen(0, 0, vp, width, height);
  const mapDrawSize = MAP_SIZE * vp.scale;
  const overview = ensureOverviewImage(cache, region, onAssetReady);
  if (overview) {
    ctx.drawImage(overview, mapLeft, mapTop, mapDrawSize, mapDrawSize);
  }

  // Layer 1B: Viewport-only HD WebP tiles when zoomed in enough to benefit
  if (vp.scale >= 0.14) {
    const [visLeft, visTop] = screenToMap(0, 0, vp, width, height);
    const [visRight, visBottom] = screenToMap(width, height, vp, width, height);
    const minTx = Math.max(0, Math.floor(visLeft / TILE_MAP_SPAN));
    const maxTx = Math.min(TILE_GRID_COUNT - 1, Math.floor(visRight / TILE_MAP_SPAN));
    const minTy = Math.max(0, Math.floor(visTop / TILE_MAP_SPAN));
    const maxTy = Math.min(TILE_GRID_COUNT - 1, Math.floor(visBottom / TILE_MAP_SPAN));

    const tileScreenSpan = TILE_MAP_SPAN * vp.scale;
    for (let ty = minTy; ty <= maxTy; ty++) {
      for (let tx = minTx; tx <= maxTx; tx++) {
        const tileImg = getTileImage(cache, region, tx, ty, onAssetReady);
        if (tileImg) {
          const [sx, sy] = mapToScreen(tx * TILE_MAP_SPAN, ty * TILE_MAP_SPAN, vp, width, height);
          ctx.drawImage(tileImg, sx, sy, tileScreenSpan + 0.5, tileScreenSpan + 0.5);
        }
      }
    }
  }

  if (showPresetRoutes && presetMapImage) {
    const image = ensureOverlayImage(cache, presetMapImage.src, presetMapImage.src, onAssetReady);
    if (image) drawPresetMapImage(ctx, image, presetMapImage, mapLeft, mapTop, vp.scale);
  }

  // Layer 2: Kibo Coverage Layer (composited at uniform opacity so circles merge cleanly)
  if (showCoverage && coverageStrokes.length > 0) {
    if (coverageBuffer.width !== width || coverageBuffer.height !== height) {
      coverageBuffer.width = Math.max(1, Math.round(width));
      coverageBuffer.height = Math.max(1, Math.round(height));
    }
    const cctx = coverageBuffer.getContext("2d");
    if (cctx) {
      cctx.clearRect(0, 0, coverageBuffer.width, coverageBuffer.height);
      const scaleM = MAP_SCALE[region];

      // Subtle outer halo
      cctx.fillStyle = "#164E63";
      for (const stroke of coverageStrokes) {
        const [sx, sy] = mapToScreen(stroke.x, stroke.y, vp, width, height);
        const r = (stroke.radiusM / scaleM) * vp.scale;
        if (sx + r < -4 || sy + r < -4 || sx - r > width + 4 || sy - r > height + 4) continue;
        cctx.beginPath();
        cctx.arc(sx, sy, Math.max(2, r + 2), 0, Math.PI * 2);
        cctx.fill();
      }

      // Uniform cyan interior fill for explored coverage tint
      cctx.fillStyle = "#4FE6DF";
      for (const stroke of coverageStrokes) {
        const [sx, sy] = mapToScreen(stroke.x, stroke.y, vp, width, height);
        const r = (stroke.radiusM / scaleM) * vp.scale;
        if (sx + r < -4 || sy + r < -4 || sx - r > width + 4 || sy - r > height + 4) continue;
        cctx.beginPath();
        cctx.arc(sx, sy, Math.max(1.5, r), 0, Math.PI * 2);
        cctx.fill();
      }

      ctx.save();
      ctx.globalAlpha = 0.36;
      ctx.drawImage(coverageBuffer, 0, 0, width, height);
      ctx.restore();
    }
  }

  // Layer 3: Preset transparent PNG overlays (e.g. 幻蝶与影蝠目标窝点)
  if (showPresetRoutes) {
    for (const ov of presetOverlays) {
      const ovImg = ensureOverlayImage(cache, ov.id, overlayPngSource(ov.png), onAssetReady);
      if (ovImg) {
        ctx.drawImage(ovImg, mapLeft, mapTop, mapDrawSize, mapDrawSize);
      }
    }
  }

  // Layer 4: Teleport Beacons (26 calibrated beacons)
  if (showTeleports) {
    for (const beacon of teleports) {
      const [sx, sy] = mapToScreen(beacon.x, beacon.y, vp, width, height);
      if (sx < -24 || sy < -24 || sx > width + 24 || sy > height + 24) continue;
      const isHovered = hoveredBeaconName === beacon.name;
      const r = isHovered ? 8.5 : 6.5;

      ctx.save();
      ctx.translate(sx, sy);
      ctx.beginPath();
      ctx.moveTo(0, -r);
      ctx.lineTo(r * 0.78, 0);
      ctx.lineTo(0, r);
      ctx.lineTo(-r * 0.78, 0);
      ctx.closePath();
      ctx.fillStyle = isHovered ? "#38BDF8" : "#0F172A";
      ctx.fill();
      ctx.lineWidth = isHovered ? 2.2 : 1.8;
      ctx.strokeStyle = "#E2F4FF";
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(0, 0, isHovered ? 2.6 : 2.1, 0, Math.PI * 2);
      ctx.fillStyle = isHovered ? "#FFFFFF" : "#38BDF8";
      ctx.fill();
      ctx.restore();
    }
  }

  // Layer 5: Preset Routes + Custom Saved Routes + Active Freehand Draft
  let nextBadge = 1;
  const routeDrawOpts = { cache, onAssetReady, uiScale: 1 };
  if (showPresetRoutes && presetRoutes.length > 0) {
    nextBadge = drawRouteList(ctx, presetRoutes, vp, width, height, routeWidth, showBadges, nextBadge, routeDrawOpts);
  }
  if (customRoutes.length > 0) {
    nextBadge = drawRouteList(ctx, customRoutes, vp, width, height, routeWidth, showBadges, nextBadge, routeDrawOpts);
  }
  if (activeDraftStroke && activeDraftStroke.points.length >= 2) {
    drawRouteList(ctx, [activeDraftStroke], vp, width, height, routeWidth, false, nextBadge);
  }

  // Layer 5B: Highlighted Kibo & Encyclopedia Collectible Points (multi-select; each item uses its own icon & accent)
  for (const sp of highlightedSpawns) {
    const [sx, sy] = mapToScreen(sp.x, sp.y, vp, width, height);
    if (sx < -36 || sy < -36 || sx > width + 36 || sy > height + 36) continue;
    drawKiboSpawnMarker(ctx, cache, sp.kiboId, sx, sy, onAssetReady, 26, sp.iconSrc, sp.color);
  }

  // Layer 5C: Star-color discovery markers (dated, region-scoped).
  if (showStarMarkers && starMarkers.length > 0) {
    for (const marker of starMarkers) {
      if (marker.region !== region) continue;
      const [sx, sy] = markerToScreen(marker, vp, width, height);
      if (sx < -54 || sy < -54 || sx > width + 54 || sy > height + 54) continue;
      if (marker.routeId.startsWith("egg:")) {
        const icon = ensureStarMarkerIcon(cache, onAssetReady, true);
        const size = hoveredStarMarkerId === marker.id ? 46 : 38;
        const isPicked = Boolean(pickedEggIds?.has(marker.id));
        const [px, py] = mapToScreen(marker.x, marker.y, vp, width, height);
        ctx.save();
        ctx.strokeStyle = isPicked ? "#22C55E" : "#FFD572";
        ctx.lineWidth = 2;
        ctx.shadowColor = isPicked ? "#052E16" : "#281C0F";
        ctx.shadowBlur = 5;
        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(sx, sy);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(sx, sy, size / 2 + 1, 0, 2 * Math.PI);
        ctx.fillStyle = isPicked ? "#143022" : "#362716";
        ctx.fill();
        ctx.stroke();
        if (icon) {
          ctx.save();
          if (isPicked) ctx.globalAlpha = 0.45;
          ctx.drawImage(icon, sx - size * 0.42, sy - size / 2, size * 0.84, size);
          ctx.restore();
        }
        if (isPicked) {
          ctx.save();
          ctx.beginPath();
          ctx.arc(sx, sy, size / 2, 0, 2 * Math.PI);
          ctx.fillStyle = "rgba(16, 185, 129, 0.28)";
          ctx.fill();
          const r = size * 0.34;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          // Dark outer stroke for crisp contrast over the egg icon
          ctx.beginPath();
          ctx.moveTo(sx - r * 0.85, sy + r * 0.05);
          ctx.lineTo(sx - r * 0.15, sy + r * 0.78);
          ctx.lineTo(sx + r * 0.95, sy - r * 0.68);
          ctx.strokeStyle = "#052E16";
          ctx.lineWidth = Math.max(5.5, size * 0.18);
          ctx.stroke();
          // Bright emerald/white checkmark across the whole egg icon
          ctx.strokeStyle = "#4ADE80";
          ctx.lineWidth = Math.max(3.2, size * 0.11);
          ctx.stroke();
          ctx.restore();
        }
        ctx.restore();
      } else {
        const historicalLabel =
          params.todayGameDay && marker.gameDay && marker.gameDay !== params.todayGameDay
            ? marker.gameDay.slice(5)
            : null;
        drawStarMapMarker(
          ctx,
          cache,
          onAssetReady,
          sx,
          sy,
          hoveredStarMarkerId === marker.id,
          Boolean(caughtStarIds?.has(marker.id)),
          historicalLabel,
        );
      }
    }
  }

  // Layer 6: Live Player Pointer
  if (livePos && livePos.region === region && livePos.x !== null && livePos.y !== null) {
    const [px, py] = mapToScreen(livePos.x, livePos.y, vp, width, height);
    const isFresh = livePos.state === "tracking";

    const hasHeading = livePos.heading !== null;
    const angleRad = ((livePos.heading ?? 0) * Math.PI) / 180;
    const pointerImg = ensurePointerSprite(cache, onAssetReady);

    ctx.save();
    ctx.translate(px, py);
    if (hasHeading) {
      ctx.rotate(angleRad);
    }
    if (!isFresh) {
      ctx.filter = "grayscale(45%) opacity(0.76)";
    }

    if (pointerImg && pointerImg.naturalWidth === pointerImg.naturalHeight * 2) {
      const frameSize = pointerImg.naturalHeight;
      const sx = hasHeading ? 0 : frameSize;
      const drawSize = 48;
      ctx.drawImage(
        pointerImg,
        sx,
        0,
        frameSize,
        frameSize,
        -drawSize / 2,
        -drawSize / 2,
        drawSize,
        drawSize,
      );
    } else {
      // Fallback directional vector arrow
      ctx.beginPath();
      ctx.moveTo(0, -14);
      ctx.lineTo(9.5, 10);
      ctx.lineTo(0, 5);
      ctx.lineTo(-9.5, 10);
      ctx.closePath();
      ctx.fillStyle = isFresh ? "#F5C451" : "rgba(148, 163, 184, 0.72)";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#0B101B";
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(0, 0, 2.5, 0, Math.PI * 2);
      ctx.fillStyle = "#FFFFFF";
      ctx.fill();
    }
    ctx.restore();
  }
}

function loadImageAsync(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

/**
 * Renders a full-resolution composite PNG (base map tiles + beacons + optional coverage +
 * preset/custom routes + numbered badges + overlays) on an offscreen canvas.
 */
export async function renderCompositeMapPng(options: {
  resolution: 2048 | 4096;
  region: RegionId;
  teleports: TeleportBeacon[];
  includeTeleports: boolean;
  presetRoutes: RouteLine[];
  includePresetRoutes: boolean;
  presetOverlays: Array<{ id: string; png: string }>;
  presetMapImage?: PresetMapImage;
  customRoutes: RouteLine[];
  routeWidth: number;
  showBadges: boolean;
  includeCoverage: boolean;
  coverageStrokes: CoverageStroke[];
}): Promise<string> {
  const size = options.resolution;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("无法创建离屏导出画布");

  ctx.fillStyle = "#101622";
  ctx.fillRect(0, 0, size, size);

  // Load overview first as fallback background
  const overview = await loadImageAsync(`/map-assets/overview/${options.region}.webp`);
  if (overview) {
    ctx.drawImage(overview, 0, 0, size, size);
  }

  // Composite all existing HD tiles
  const tileSpan = size / TILE_GRID_COUNT;
  const tilePromises: Promise<void>[] = [];
  for (let ty = 0; ty < TILE_GRID_COUNT; ty++) {
    for (let tx = 0; tx < TILE_GRID_COUNT; tx++) {
      tilePromises.push(
        loadImageAsync(`/map-assets/tiles/${options.region}/${tx}_${ty}.webp`).then((img) => {
          if (img) {
            ctx.drawImage(img, tx * tileSpan, ty * tileSpan, tileSpan + 0.5, tileSpan + 0.5);
          }
        }),
      );
    }
  }
  await Promise.all(tilePromises);

  const exportVp: ViewportTransform = {
    cx: MAP_SIZE / 2,
    cy: MAP_SIZE / 2,
    scale: size / MAP_SIZE,
  };

  if (options.includePresetRoutes && options.presetMapImage) {
    const image = await loadImageAsync(options.presetMapImage.src);
    if (!image) throw new Error("无法加载扫图路线图");
    drawPresetMapImage(ctx, image, options.presetMapImage, 0, 0, exportVp.scale);
  }

  // Optional coverage layer
  if (options.includeCoverage && options.coverageStrokes.length > 0) {
    const covCanvas = document.createElement("canvas");
    covCanvas.width = size;
    covCanvas.height = size;
    const cctx = covCanvas.getContext("2d");
    if (cctx) {
      const scaleM = MAP_SCALE[options.region];
      cctx.fillStyle = "#4FE6DF";
      for (const s of options.coverageStrokes) {
        const [sx, sy] = mapToScreen(s.x, s.y, exportVp, size, size);
        const r = (s.radiusM / scaleM) * exportVp.scale;
        cctx.beginPath();
        cctx.arc(sx, sy, Math.max(2, r), 0, Math.PI * 2);
        cctx.fill();
      }
      ctx.save();
      ctx.globalAlpha = 0.36;
      ctx.drawImage(covCanvas, 0, 0);
      ctx.restore();
    }
  }

  // Preset transparent overlays
  if (options.includePresetRoutes) {
    for (const ov of options.presetOverlays) {
      const img = await loadImageAsync(overlayPngSource(ov.png));
      if (img) {
        ctx.drawImage(img, 0, 0, size, size);
      }
    }
  }

  // Teleports
  if (options.includeTeleports) {
    const r = size >= 4096 ? 12 : 7;
    for (const b of options.teleports) {
      const [sx, sy] = mapToScreen(b.x, b.y, exportVp, size, size);
      ctx.save();
      ctx.translate(sx, sy);
      ctx.beginPath();
      ctx.moveTo(0, -r);
      ctx.lineTo(r * 0.78, 0);
      ctx.lineTo(0, r);
      ctx.lineTo(-r * 0.78, 0);
      ctx.closePath();
      ctx.fillStyle = "#0F172A";
      ctx.fill();
      ctx.lineWidth = size >= 4096 ? 3 : 2;
      ctx.strokeStyle = "#E2F4FF";
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(0, 0, r * 0.35, 0, Math.PI * 2);
      ctx.fillStyle = "#38BDF8";
      ctx.fill();
      ctx.restore();
    }
  }

  // Preload endpoint icons for exported routes
  const preloadedIcons = new Map<string, HTMLImageElement>();
  const iconUrls = new Set<string>();
  const allExportRoutes = [
    ...(options.includePresetRoutes ? options.presetRoutes : []),
    ...options.customRoutes,
  ];
  for (const r of allExportRoutes) {
    if (r.startInfo?.iconSrc) iconUrls.add(r.startInfo.iconSrc);
    if (r.endInfo?.iconSrc) iconUrls.add(r.endInfo.iconSrc);
    for (const n of r.notes ?? []) {
      if (n.iconSrc) iconUrls.add(n.iconSrc);
    }
  }
  await Promise.all(
    Array.from(iconUrls).map(async (src) => {
      const img = await loadImageAsync(src);
      if (img) preloadedIcons.set(src, img);
    }),
  );

  // Routes scaled proportionally to export resolution
  const exportWidth = options.routeWidth * (size >= 4096 ? 2.2 : 1.3);
  const exportUiScale = size >= 4096 ? 2.2 : 1.35;
  let nextBadge = 1;
  if (options.includePresetRoutes && options.presetRoutes.length > 0) {
    nextBadge = drawRouteList(
      ctx,
      options.presetRoutes,
      exportVp,
      size,
      size,
      exportWidth,
      options.showBadges,
      nextBadge,
      { preloadedIcons, uiScale: exportUiScale },
    );
  }
  if (options.customRoutes.length > 0) {
    drawRouteList(
      ctx,
      options.customRoutes,
      exportVp,
      size,
      size,
      exportWidth,
      options.showBadges,
      nextBadge,
      { preloadedIcons, uiScale: exportUiScale },
    );
  }

  return canvas.toDataURL("image/png");
}
