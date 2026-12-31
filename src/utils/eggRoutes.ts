import type { AutomationRoute, RouteMode } from "@/types/automation";

export interface RecordedEggRoutePolyline {
  key: string;
  mode: RouteMode;
  isCollect: boolean;
  points: string;
  start: [number, number];
  end: [number, number];
}

export interface RecordedEggRouteSummary {
  route: AutomationRoute;
  segmentCount: number;
  waypointCount: number;
  collectCount: number;
  teleportCount: number;
  modes: RouteMode[];
  polylines: RecordedEggRoutePolyline[];
  collectPoints: [number, number][];
  startPoint: [number, number] | null;
  endPoint: [number, number] | null;
  center: [number, number] | null;
}

const EGG_ROUTE_NAME_RE = /(奇波蛋|捡蛋|孵蛋|蛋路线)/;

export function isRecordedEggRoute(route: AutomationRoute): boolean {
  if (!route || !route.id) return false;
  if (route.type === "shiny" || route.type === "boss") return false;
  const idLower = route.id.toLowerCase();
  if (idLower.includes("_egg_") || idLower.startsWith("egg_")) return true;
  return EGG_ROUTE_NAME_RE.test(route.name || "");
}

export function summarizeRecordedEggRoute(route: AutomationRoute): RecordedEggRouteSummary {
  const segs = Array.isArray(route.segments) && route.segments.length > 0 ? route.segments : null;
  const modeSet = new Set<RouteMode>();
  const polylines: RecordedEggRoutePolyline[] = [];
  const collectPoints: [number, number][] = [];
  let waypointCount = 0;
  let collectCount = 0;
  let teleportCount = route.startTeleportId ? 1 : 0;

  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  let startPoint: [number, number] | null = null;
  let endPoint: [number, number] | null = null;

  const trackPt = (x: number, y: number) => {
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
    if (!startPoint) startPoint = [x, y];
    endPoint = [x, y];
  };

  if (segs) {
    segs.forEach((seg, idx) => {
      const mode: RouteMode = seg.mode === "fly" || seg.mode === "mount" ? seg.mode : "walk";
      modeSet.add(mode);
      if (seg.teleportId) teleportCount += 1;
      const isCollect = seg.action === "collect";
      if (isCollect) collectCount += 1;

      const pts = Array.isArray(seg.waypoints) ? seg.waypoints : [];
      waypointCount += pts.length;
      if (pts.length > 0) {
        const coords: [number, number][] = pts.map((p) => [p.x, p.y]);
        for (const [x, y] of coords) trackPt(x, y);
        const first = coords[0];
        const last = coords[coords.length - 1];
        if (isCollect) collectPoints.push(last);
        if (coords.length >= 2) {
          polylines.push({
            key: `${route.id}-seg-${idx}`,
            mode,
            isCollect,
            points: coords.map(([x, y]) => `${x},${y}`).join(" "),
            start: first,
            end: last,
          });
        }
      }
    });
  } else {
    const pts = Array.isArray(route.waypoints) ? route.waypoints : [];
    waypointCount = pts.length;
    modeSet.add("walk");
    if (pts.length > 0) {
      const coords: [number, number][] = pts.map((p) => [p.x, p.y]);
      for (const [x, y] of coords) trackPt(x, y);
      if (coords.length >= 2) {
        polylines.push({
          key: `${route.id}-flat`,
          mode: "walk",
          isCollect: false,
          points: coords.map(([x, y]) => `${x},${y}`).join(" "),
          start: coords[0],
          end: coords[coords.length - 1],
        });
      }
    }
  }

  const center: [number, number] | null =
    Number.isFinite(minX) && Number.isFinite(maxX) && Number.isFinite(minY) && Number.isFinite(maxY)
      ? [(minX + maxX) / 2, (minY + maxY) / 2]
      : null;

  return {
    route,
    segmentCount: segs ? segs.length : waypointCount > 0 ? 1 : 0,
    waypointCount,
    collectCount,
    teleportCount,
    modes: Array.from(modeSet),
    polylines,
    collectPoints,
    startPoint,
    endPoint,
    center,
  };
}
