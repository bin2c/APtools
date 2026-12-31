import type {
  AltitudeEvent,
  AltitudeKind,
  AutomationRegion,
  AutomationRoute,
  RouteAction,
  RouteKind,
  RouteMode,
  RouteSegment,
  RouteWaypoint,
  RoutesFile,
} from "@/types/automation";

export const CANVAS = 8192;
export const ROUTE_MODES: RouteMode[] = ["walk", "mount", "fly"];
export const ROUTE_ACTIONS: RouteAction[] = ["move", "scan_only", "scan_and_fight", "collect", "boss_engage"];
export const ALTITUDE_KINDS: AltitudeKind[] = ["takeoff", "climb", "descend", "land"];
export const ROUTE_KINDS: RouteKind[] = ["shiny", "boss", "route"];
export const REGION_IDS: AutomationRegion[] = ["xysg", "fls", "xll"];
const ID_PATTERN = /^[a-zA-Z0-9_-]{1,64}$/;

export const MODE_LABELS: Record<RouteMode, string> = { walk: "步行", mount: "坐骑", fly: "飞行" };
export const ACTION_LABELS: Record<RouteAction, string> = {
  move: "移动",
  scan_only: "只环视",
  scan_and_fight: "环视并清怪",
  collect: "采集",
  boss_engage: "首领开战",
};
export const KIND_LABELS: Record<RouteKind, string> = { shiny: "刷闪", boss: "刷首领", route: "普通跑图" };
export const ALTITUDE_LABELS: Record<AltitudeKind, string> = { takeoff: "起飞", climb: "爬升", descend: "下降", land: "落地" };

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function parsePoint(raw: unknown): RouteWaypoint | null {
  let x: unknown;
  let y: unknown;
  if (Array.isArray(raw) && raw.length >= 2) {
    [x, y] = raw;
  } else if (raw && typeof raw === "object") {
    const record = raw as Record<string, unknown>;
    x = record.x;
    y = record.y;
  } else {
    return null;
  }
  if (typeof x !== "number" || typeof y !== "number" || !Number.isFinite(x) || !Number.isFinite(y)) return null;
  if (x < 0 || x > CANVAS || y < 0 || y > CANVAS) return null;
  return { x: round2(x), y: round2(y) };
}

function parsePointList(raw: unknown, minLength: number, label: string, field = "waypoints"): { points?: RouteWaypoint[]; error?: string } {
  if (!Array.isArray(raw)) return { error: `${label}的 ${field} 必须是数组` };
  if (raw.length < minLength) return { error: `${label}的 ${field} 至少需要 ${minLength} 个路点` };
  const points: RouteWaypoint[] = [];
  for (let i = 0; i < raw.length; i += 1) {
    const point = parsePoint(raw[i]);
    if (!point) return { error: `${label}的 ${field} 第 ${i + 1} 个路点无效或超出 8192 画布` };
    points.push(point);
  }
  return { points };
}

function parseAltitudeEvent(raw: unknown, label: string, position: number): { event?: AltitudeEvent; error?: string } {
  if (!raw || typeof raw !== "object") return { error: `${label}的高度事件 ${position} 不是对象` };
  const record = raw as Record<string, unknown>;
  const kind = record.kind;
  if (typeof kind !== "string" || !ALTITUDE_KINDS.includes(kind as AltitudeKind)) {
    return { error: `${label}的高度事件 ${position} 类型不合法` };
  }
  const point = parsePoint(record);
  if (!point) return { error: `${label}的高度事件 ${position} 坐标超出 8192 画布` };
  const event: AltitudeEvent = { kind: kind as AltitudeKind, x: point.x, y: point.y };
  if (record.endScene !== undefined) {
    if (typeof record.endScene !== "string" || !/^[a-f0-9]{64}$/.test(record.endScene)) {
      return { error: "升降场景编号无效" };
    }
    event.endScene = record.endScene;
  }
  if (record.atWaypoint !== undefined) {
    if (typeof record.atWaypoint !== "number" || !Number.isInteger(record.atWaypoint) || record.atWaypoint < 0) {
      return { error: `${label}的高度事件 ${position} 路点序号不合法` };
    }
    event.atWaypoint = record.atWaypoint;
    if (record.endWaypoint !== undefined) {
      if (typeof record.endWaypoint !== "number" || !Number.isInteger(record.endWaypoint) || record.endWaypoint < record.atWaypoint) {
        return { error: "升降结束航点不能早于起点" };
      }
      event.endWaypoint = record.endWaypoint;
    }
  }
  if (record.duration !== undefined) {
    if (typeof record.duration !== "number" || !Number.isFinite(record.duration) || record.duration <= 0 || record.duration > 10) {
      return { error: `${label}的高度事件 ${position} 时长必须在 0 到 10 秒之间` };
    }
    event.duration = record.duration;
  }
  return { event };
}

export function parseSegment(raw: unknown, fallbackIndex: number, label: string): { segment?: RouteSegment; error?: string } {
  if (!raw || typeof raw !== "object") return { error: `${label}不是对象` };
  const record = raw as Record<string, unknown>;
  if (typeof record.index !== "number" || !Number.isInteger(record.index) || record.index < 0) {
    return { error: `${label}缺少有效的整数序号` };
  }
  if (typeof record.mode !== "string" || !ROUTE_MODES.includes(record.mode as RouteMode)) {
    return { error: `${label}的移动方式不合法` };
  }
  if (typeof record.action !== "string" || !ROUTE_ACTIONS.includes(record.action as RouteAction)) {
    return { error: `${label}的动作不合法` };
  }
  const parsedPoints = parsePointList(record.waypoints, 1, label);
  if (parsedPoints.error) return { error: parsedPoints.error };
  const events: AltitudeEvent[] = [];
  if (record.altitudeEvents !== undefined) {
    if (!Array.isArray(record.altitudeEvents)) return { error: `${label}的高度事件必须是数组` };
    for (let i = 0; i < record.altitudeEvents.length; i += 1) {
      const parsed = parseAltitudeEvent(record.altitudeEvents[i], label, i + 1);
      if (parsed.error) return { error: parsed.error };
      if (parsed.event) events.push(parsed.event);
    }
  }
  const segment: RouteSegment = {
    index: record.index ?? fallbackIndex,
    mode: record.mode as RouteMode,
    action: record.action as RouteAction,
    waypoints: parsedPoints.points ?? [],
    altitudeEvents: events,
  };
  if (record.scanDirs !== undefined) {
    if (typeof record.scanDirs !== "number" || !Number.isInteger(record.scanDirs) || record.scanDirs < 1 || record.scanDirs > 12) {
      return { error: `${label}的环视方向数必须在 1 到 12 之间` };
    }
    segment.scanDirs = record.scanDirs;
  }
  if (record.timeoutSec !== undefined) {
    if (typeof record.timeoutSec !== "number" || !Number.isFinite(record.timeoutSec) || record.timeoutSec < 0.1 || record.timeoutSec > 3600) {
      return { error: `${label}的限时必须在 0.1 到 3600 秒之间` };
    }
    segment.timeoutSec = record.timeoutSec;
  }
  if (record.teleportId !== undefined && record.teleportId !== null) {
    if (typeof record.teleportId !== "string" || record.teleportId.length > 80) {
      return { error: `${label}的起始传送点不合法` };
    }
    const trimmed = record.teleportId.trim();
    if (trimmed) segment.teleportId = trimmed;
  }
  if (record.jumpWaypoints !== undefined) {
    if (!Array.isArray(record.jumpWaypoints)) {
      return { error: `${label}的跳跃路点必须是数组` };
    }
    const jumps = record.jumpWaypoints
      .filter((n): n is number => typeof n === "number" && Number.isInteger(n) && n >= 0);
    if (jumps.length > 0) segment.jumpWaypoints = Array.from(new Set(jumps)).sort((a, b) => a - b);
  }
  return { segment };
}

/** Validate and normalize one route (segmented or legacy flat) from unknown JSON. */
export function routeFromRaw(raw: unknown): { route?: AutomationRoute; error?: string } {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return { error: "路线必须是对象" };
  const record = raw as Record<string, unknown>;
  const id = record.id;
  if (typeof id !== "string" || !ID_PATTERN.test(id)) return { error: "路线编号只能包含字母、数字、短横线和下划线，且不超过 64 位" };
  const name = typeof record.name === "string" ? record.name.trim() : "";
  if (!name || name.length > 80) return { error: `路线 ${id} 的名称不能为空或超过 80 个字` };
  if (typeof record.region !== "string" || !REGION_IDS.includes(record.region as AutomationRegion)) {
    return { error: `路线 ${id} 的地图区域不合法` };
  }
  const label = `路线 ${id}`;
  let kind: RouteKind = "route";
  if (record.type !== undefined && record.type !== null) {
    if (typeof record.type !== "string" || !ROUTE_KINDS.includes(record.type as RouteKind)) {
      return { error: `${label}的路线类型不合法` };
    }
    kind = record.type as RouteKind;
  }
  let startTeleportId: string | null = null;
  if (record.startTeleportId !== undefined && record.startTeleportId !== null) {
    if (typeof record.startTeleportId !== "string" || record.startTeleportId.length > 80) {
      return { error: `${label}的起始信标不合法` };
    }
    startTeleportId = record.startTeleportId || null;
  }
  const hasSegments = record.segments !== undefined;
  const hasLegacy = record.waypoints !== undefined || record.points !== undefined;
  if (!hasSegments && !hasLegacy) return { error: `${label}缺少分段或路点` };
  let segments: RouteSegment[] | undefined;
  let waypoints: RouteWaypoint[] = [];
  if (hasSegments) {
    if (!Array.isArray(record.segments) || record.segments.length === 0) return { error: `${label}的分段不能为空` };
    const parsed: RouteSegment[] = [];
    const seen = new Set<number>();
    for (let i = 0; i < record.segments.length; i += 1) {
      const item = parseSegment(record.segments[i], i, `${label}第 ${i + 1} 段`);
      if (item.error || !item.segment) return { error: item.error ?? `${label}第 ${i + 1} 段无效` };
      if (seen.has(item.segment.index)) return { error: `${label}的分段序号 ${item.segment.index} 重复` };
      seen.add(item.segment.index);
      parsed.push(item.segment);
    }
    segments = parsed.sort((a, b) => a.index - b.index);
    waypoints = segments.flatMap((segment) => segment.waypoints);
    if (waypoints.length < 2) return { error: `${label}至少需要 2 个路点` };
  } else {
    const source = record.waypoints !== undefined ? record.waypoints : record.points;
    const parsedPoints = parsePointList(source, 2, label, "waypoints");
    if (parsedPoints.error) return { error: parsedPoints.error };
    waypoints = parsedPoints.points ?? [];
  }
  if (record.loop !== undefined && typeof record.loop !== "boolean") return { error: `${label}的循环设置不合法` };
  const route: AutomationRoute = {
    id,
    name,
    region: record.region as AutomationRegion,
    loop: Boolean(record.loop),
    type: kind,
    startTeleportId,
    waypoints,
  };
  if (Array.isArray(record.startTeleportSteps) && record.startTeleportSteps.length > 0) {
    route.startTeleportSteps = record.startTeleportSteps as AutomationRoute["startTeleportSteps"];
  }
  if (segments) route.segments = segments;
  return { route };
}

export function normalizeRoutesFile(raw: unknown): RoutesFile {
  const empty: RoutesFile = { version: 1, canvas: 8192, routes: [] };
  if (!raw || typeof raw !== "object") return empty;
  const record = raw as Record<string, unknown>;
  if (record.version !== 1 || record.canvas !== 8192 || !Array.isArray(record.routes)) return empty;
  const routes: AutomationRoute[] = [];
  for (const item of record.routes) {
    const parsed = routeFromRaw(item);
    if (parsed.route) routes.push(parsed.route);
  }
  return { version: 1, canvas: 8192, routes };
}

/** Legacy flat routes are treated as one walk/move segment; export always uses the segmented standard. */
export function routeSegments(route: AutomationRoute): RouteSegment[] {
  if (route.segments && route.segments.length > 0) return [...route.segments].sort((a, b) => a.index - b.index);
  return [{
    index: 0, mode: "walk", action: "move", waypoints: route.waypoints,
    altitudeEvents: [], scanDirs: 4, timeoutSec: 120,
  }];
}

export function toStandardRoute(route: AutomationRoute): Record<string, unknown> {
  return {
    id: route.id,
    name: route.name,
    region: route.region,
    type: route.type ?? "route",
    loop: Boolean(route.loop),
    startTeleportId: route.startTeleportId ?? null,
    ...(route.startTeleportSteps && route.startTeleportSteps.length > 0 ? { startTeleportSteps: route.startTeleportSteps } : {}),
    segments: routeSegments(route).map((segment) => ({
      index: segment.index,
      mode: segment.mode,
      action: segment.action,
      waypoints: segment.waypoints.map((point) => ({ x: round2(point.x), y: round2(point.y) })),
      altitudeEvents: (segment.altitudeEvents ?? []).map((event) => ({
        kind: event.kind, x: round2(event.x), y: round2(event.y),
        ...(event.atWaypoint !== undefined ? { atWaypoint: event.atWaypoint } : {}),
        ...(event.endScene ? { endScene: event.endScene } : {}),
        ...(event.endWaypoint !== undefined ? { endWaypoint: event.endWaypoint } : {}),
        ...(event.duration !== undefined && event.duration > 0 ? { duration: round2(event.duration) } : {}),
      })),
      scanDirs: Math.max(1, Math.min(12, Math.round(segment.scanDirs ?? 4))),
      timeoutSec: segment.timeoutSec ?? 120,
      ...(segment.teleportId ? { teleportId: segment.teleportId } : {}),
      ...(segment.jumpWaypoints && segment.jumpWaypoints.length > 0 ? { jumpWaypoints: segment.jumpWaypoints } : {}),
    })),
  };
}

export function exportRoutesFile(file: RoutesFile): string {
  return JSON.stringify({ version: 1, canvas: 8192, routes: file.routes.map(toStandardRoute) }, null, 2);
}

export interface RouteImportResult {
  routes?: AutomationRoute[];
  error?: string;
}

/** Accept a full routes file, an array of routes, or a single shared route file. */
export function parseRouteImport(text: string): RouteImportResult {
  if (!text || !text.trim()) return { error: "导入的文件内容为空" };
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return { error: "导入的文件不是有效的路线文件" };
  }
  let list: unknown[];
  if (Array.isArray(raw)) {
    list = raw;
  } else if (raw && typeof raw === "object" && Array.isArray((raw as Record<string, unknown>).routes)) {
    const record = raw as Record<string, unknown>;
    if (record.version !== 1 || record.canvas !== 8192) return { error: "路线文件格式或地图画布不受支持" };
    list = record.routes as unknown[];
  } else {
    list = [raw];
  }
  if (list.length === 0) return { error: "路线文件里没有路线" };
  const routes: AutomationRoute[] = [];
  const ids = new Set<string>();
  for (let i = 0; i < list.length; i += 1) {
    const parsed = routeFromRaw(list[i]);
    if (parsed.error || !parsed.route) return { error: parsed.error ?? `第 ${i + 1} 条路线无效` };
    if (ids.has(parsed.route.id)) return { error: `路线编号重复：${parsed.route.id}` };
    ids.add(parsed.route.id);
    routes.push(parsed.route);
  }
  return { routes };
}

export function segmentOffsets(route: AutomationRoute): Array<{ start: number; end: number; segment: RouteSegment }> {
  let cursor = 0;
  return routeSegments(route).map((segment) => {
    const start = cursor;
    cursor += segment.waypoints.length;
    return { start, end: cursor - 1, segment };
  });
}

function distanceToSegment(px: number, py: number, a: RouteWaypoint, b: RouteWaypoint): number {
  const vx = b.x - a.x;
  const vy = b.y - a.y;
  const lengthSq = vx * vx + vy * vy;
  if (lengthSq <= 1e-9) return Math.hypot(px - a.x, py - a.y);
  const t = Math.max(0, Math.min(1, ((px - a.x) * vx + (py - a.y) * vy) / lengthSq));
  return Math.hypot(px - (a.x + t * vx), py - (a.y + t * vy));
}

/** Return the segment.index whose polyline is nearest to the map point within threshold, else -1. */
export function hitTestSegment(route: AutomationRoute, x: number, y: number, threshold: number): number {
  let bestIndex = -1;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const segment of routeSegments(route)) {
    const points = segment.waypoints;
    for (let i = 0; i < Math.max(1, points.length - 1); i += 1) {
      const a = points[i];
      const b = points[Math.min(points.length - 1, i + 1)];
      const distance = points.length === 1 ? Math.hypot(x - a.x, y - a.y) : distanceToSegment(x, y, a, b);
      if (distance <= threshold && distance < bestDistance) {
        bestDistance = distance;
        bestIndex = segment.index;
      }
    }
  }
  return bestIndex;
}

export function findSegment(route: AutomationRoute, index: number): RouteSegment | null {
  return routeSegments(route).find((segment) => segment.index === index) ?? null;
}
