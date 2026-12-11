import {
  MAP_SCALE,
  MAP_SIZE,
  ROUTE_PALETTE,
  type RegionId,
  type RouteLine,
} from "@/types/map";

const VALID_REGIONS = new Set<RegionId>(["xysg", "fls", "xll"]);
const HEX_RE = /^#[0-9a-fA-F]{6}$/;

function isRegionId(val: string): val is RegionId {
  return VALID_REGIONS.has(val as RegionId);
}

function normalizePoints(rawPoints: unknown): [number, number][] {
  if (!Array.isArray(rawPoints)) return [];
  const out: [number, number][] = [];
  for (const pt of rawPoints) {
    if (!Array.isArray(pt) || pt.length < 2) continue;
    const x = Number(pt[0]);
    const y = Number(pt[1]);
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    if (x < 0 || x >= MAP_SIZE || y < 0 || y >= MAP_SIZE) continue;
    out.push([Math.round(x * 10) / 10, Math.round(y * 10) / 10]);
  }
  return out;
}

export interface ImportedRouteSet {
  routesByRegion: Partial<Record<RegionId, RouteLine[]>>;
  totalLines: number;
}

/**
 * Parses APBetterMap / ShinyHelper JSON, trajectory CSV (`time,region,x,y`),
 * or plain coordinate TXT (`x,y`) into normalized map-space routes.
 */
export function parseImportedRoutes(
  filename: string,
  content: string,
  fallbackRegion: RegionId,
): ImportedRouteSet {
  const clean = content.replace(/^\uFEFF/, "").trim();
  if (!clean) {
    throw new Error("导入的文件内容为空。");
  }

  const lower = filename.toLowerCase();
  const routesByRegion: Partial<Record<RegionId, RouteLine[]>> = {};

  if (lower.endsWith(".json") || clean.startsWith("{") || clean.startsWith("[")) {
    const parsed = JSON.parse(clean) as unknown;
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      const obj = parsed as Record<string, unknown>;
      if (obj.drawings && typeof obj.drawings === "object" && !Array.isArray(obj.drawings)) {
        for (const [regionKey, rawList] of Object.entries(obj.drawings as Record<string, unknown>)) {
          if (!isRegionId(regionKey) || !Array.isArray(rawList)) continue;
          const lines: RouteLine[] = [];
          rawList.forEach((entry, idx) => {
            if (!entry || typeof entry !== "object") return;
            const rec = entry as Record<string, unknown>;
            const pts = normalizePoints(rec.points);
            if (pts.length < 2) return;
            const color =
              typeof rec.color === "string" && HEX_RE.test(rec.color)
                ? rec.color.toUpperCase()
                : ROUTE_PALETTE[idx % ROUTE_PALETTE.length];
            lines.push({
              id: typeof rec.id === "string" && rec.id ? rec.id : `imp-${regionKey}-${Date.now()}-${idx}`,
              color,
              points: pts,
              recorded: Boolean(rec.recorded),
            });
          });
          if (lines.length > 0) {
            routesByRegion[regionKey] = lines;
          }
        }
      } else if (Array.isArray(obj.points)) {
        const pts = normalizePoints(obj.points);
        if (pts.length >= 2) {
          routesByRegion[fallbackRegion] = [
            { id: `imp-${Date.now()}`, color: ROUTE_PALETTE[0], points: pts },
          ];
        }
      }
    } else if (Array.isArray(parsed)) {
      const pts = normalizePoints(parsed);
      if (pts.length >= 2) {
        routesByRegion[fallbackRegion] = [
          { id: `imp-${Date.now()}`, color: ROUTE_PALETTE[0], points: pts },
        ];
      }
    }
  } else {
    const lines = clean.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    if (lines[0]?.toLowerCase() === "time,region,x,y") {
      let currentRegion: RegionId | null = null;
      let lastTimeMs: number | null = null;
      let segment: [number, number][] = [];

      const flushSegment = () => {
        if (currentRegion && segment.length >= 2) {
          const list = routesByRegion[currentRegion] ?? [];
          list.push({
            id: `csv-${currentRegion}-${Date.now()}-${list.length}`,
            color: ROUTE_PALETTE[list.length % ROUTE_PALETTE.length],
            points: segment,
            recorded: true,
          });
          routesByRegion[currentRegion] = list;
        }
        segment = [];
      };

      for (let i = 1; i < lines.length; i++) {
        const [timeStr, regionStr, xStr, yStr] = lines[i].split(",");
        if (!regionStr || !isRegionId(regionStr.trim())) continue;
        const reg = regionStr.trim() as RegionId;
        const x = Number(xStr);
        const y = Number(yStr);
        const ts = Date.parse(timeStr);
        if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
        if (reg !== currentRegion || (lastTimeMs !== null && Number.isFinite(ts) && ts - lastTimeMs > 5000)) {
          flushSegment();
        }
        currentRegion = reg;
        lastTimeMs = Number.isFinite(ts) ? ts : lastTimeMs;
        segment.push([Math.round(x * 10) / 10, Math.round(y * 10) / 10]);
      }
      flushSegment();
    } else {
      const pts: [number, number][] = [];
      for (const line of lines) {
        if (/^x[,;\s]+y$/i.test(line)) continue;
        const parts = line.split(/[,;\s]+/);
        if (parts.length < 2) continue;
        const x = Number(parts[0]);
        const y = Number(parts[1]);
        if (Number.isFinite(x) && Number.isFinite(y) && x >= 0 && x < MAP_SIZE && y >= 0 && y < MAP_SIZE) {
          pts.push([Math.round(x * 10) / 10, Math.round(y * 10) / 10]);
        }
      }
      if (pts.length >= 2) {
        routesByRegion[fallbackRegion] = [
          { id: `txt-${Date.now()}`, color: ROUTE_PALETTE[0], points: pts },
        ];
      }
    }
  }

  const totalLines = Object.values(routesByRegion).reduce((acc, arr) => acc + (arr?.length ?? 0), 0);
  if (totalLines === 0) {
    throw new Error("未能在文件中解析出有效路线（每条路线至少需要 2 个地图坐标）。");
  }
  return { routesByRegion, totalLines };
}

/**
 * Serializes routes to APBetterMap / ShinyHelper compatible JSON format.
 */
export function exportApBetterMapJson(region: RegionId, routes: RouteLine[]): string {
  return JSON.stringify(
    {
      version: 1,
      done: {},
      markers: {},
      drawings: {
        [region]: routes.map((r) => ({
          id: r.id,
          color: r.color,
          points: r.points.map(([x, y]) => [Math.round(x * 10) / 10, Math.round(y * 10) / 10]),
          ...(r.recorded ? { recorded: true } : {}),
        })),
      },
    },
    null,
    2,
  );
}

/**
 * Calculates total distance in metres for a list of route lines in the given region.
 */
export function calculateRoutesDistanceMetres(region: RegionId, routes: RouteLine[]): number {
  const scale = MAP_SCALE[region];
  let totalPx = 0;
  for (const line of routes) {
    for (let i = 1; i < line.points.length; i++) {
      const dx = line.points[i][0] - line.points[i - 1][0];
      const dy = line.points[i][1] - line.points[i - 1][1];
      totalPx += Math.hypot(dx, dy);
    }
  }
  return totalPx * scale;
}
